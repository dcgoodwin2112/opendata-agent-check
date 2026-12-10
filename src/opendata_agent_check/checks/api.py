"""Layer 4: the data API."""

import re

from .. import netpolicy
from ..model import Query
from . import Item, add, from_fetch, from_got, noted, share, unread_distributions

BOGUS_COLUMN = "oac_no_such_column"
DOWNLOAD_BYTES = 1024


def description(run) -> None:
    got = run.adapter.api_description()
    if got.ok:
        add(run, "api.description", 4, [Item("api", "pass", seqs=got.seqs)],
            f"The portal publishes a machine-readable description of its API ({got.value['kind']}).",
            evidence={"description": "advertised", "kind": got.value["kind"], "version": got.value["version"],
                      "paths": got.value["paths"], "url": got.value["url"]})
    else:
        item = from_got("api", got)
        summary = "The portal publishes no machine-readable description of its API."
        add(run, "api.description", 4, [item], summary if got.outcome == "unsupported" else f"{summary[:-1]}: {item.detail}",
            evidence={"description": "none"})


def datastore(run) -> None:
    """Query every sampled distribution once; later checks reuse the answers."""
    items, outside = [], 0
    for sampled in run.sampled:
        items.extend(unread_distributions(sampled))
        for label in sampled.missing_distributions:
            items.append(Item(label, "not-tested", "the distribution saved in the earlier sample was not found", "missing"))
        for distribution in sampled.distributions:
            label = distribution.ref.label
            if distribution.datastore_hint is False:
                # The portal's own metadata says it is not in the datastore: no request.
                items.append(Item(label, "fail", "the portal's metadata says this resource is not in the datastore"))
                outside += 1
                continue
            got = noted(run, distribution.ref, run.adapter.query(Query(distribution.ref, limit=5)))
            run.queries[label] = got
            ok = f"{len(got.value.rows)} row(s) read" + (f" of {got.value.total}" if got.value.total is not None else "") if got.ok else ""
            items.append(from_got(label, got, ok=ok))
    summary = f"{share(items)} sampled distributions can be queried, not only downloaded."
    if outside and outside == sum(1 for item in items if item.status in ("pass", "fail")):
        # One statement about the portal, where every item would say the same: nothing was asked of the datastore.
        summary = (f"0 of {outside} sampled distributions can be queried: the portal's own metadata says none of them is in "
                   "the datastore, so none of the sampled data can be read through the API. None of them was queried.")
    add(run, "api.datastore", 4, items, summary, empty="no distribution was sampled")


def _first_table(run, rows_needed, fields_needed=1):
    """The first sampled distribution whose query worked (and has enough rows and columns)."""
    for sampled in run.sampled:
        for distribution in sampled.distributions:
            got = run.queries.get(distribution.ref.label)
            if got is not None and got.ok and len(got.value.rows) >= rows_needed and len(got.value.fields) >= fields_needed:
                return distribution, got.value
    return None, None


def _no_table(run, finding_id, why, **kwargs) -> None:
    """No table to probe. That is "not applicable" only when the sample was
    read and holds none: when a read was refused or not made, it is untested."""
    answers = [sampled.got for sampled in run.sampled] + list(run.queries.values())
    # A read that failed, of a dataset or of a table, might have been the table.
    cause = next((got for got in answers if got.outcome in ("refused", "not-tested")), None) or next(
        (got for got in answers if got.outcome == "error"), None)
    if cause is None:
        run.results.add_finding(finding_id, 4, "not-applicable", why, **kwargs)
    else:
        reason = cause.reason if cause.outcome == "not-tested" else "error" if cause.outcome == "error" else "refused-earlier"
        run.results.add_finding(finding_id, 4, "not-tested", f"Not run: a table that could have been used was not read "
                                f"({cause.outcome}).", reason=reason, **kwargs)


def pagination(run) -> None:
    distribution, first = _first_table(run, rows_needed=2)
    limit = run.adapter.row_limit()
    evidence = {"row_limit": limit.value if limit.ok else None, "row_limit_source": "published by the portal" if limit.ok else None}
    if distribution is None:
        _no_table(run, "api.pagination", "No sampled table has two rows to page through.", evidence=evidence,
                  requests=limit.seqs)
        return
    got = noted(run, distribution.ref, run.adapter.query(Query(distribution.ref, limit=1, offset=1)))
    label = distribution.ref.label
    if not got.ok:
        item = from_got(label, got)
    elif got.value.returned > 1:
        item = Item(label, "fail", f"one row was asked for and {got.value.returned} came back: the limit was ignored", seqs=got.seqs)
    elif len(got.value.rows) != 1 or got.value.rows[0] != first.rows[1] or got.value.rows[0] == first.rows[0]:
        item = Item(label, "fail", "a request for the second row alone did not return it", seqs=got.seqs)
    elif got.value.total is None:
        item = Item(label, "fail", "the second row was returned but the answer gives no total", seqs=got.seqs)
    else:
        item = Item(label, "pass", f"offset works and the total ({got.value.total}) is given", seqs=got.seqs)
    evidence["limit_echoed"] = first.limit_applied
    extra = []
    if limit.outcome in ("refused", "not-tested", "error"):
        # Not read is not the same as not published.
        evidence["row_limit_source"] = f"not read ({limit.outcome})"
        extra = [Item("row-limit", "not-tested", "the portal's row limit was not read",
                      limit.reason if limit.outcome == "not-tested" else "error")]
    add(run, "api.pagination", 4, [Item(item.key, item.status, item.detail, item.reason, tuple(limit.seqs) + tuple(item.seqs))] + extra,
        f"Paging through a table by offset: {item.detail}.", evidence=evidence)


def error_names_columns(run) -> None:
    # Two columns: one name inside an error may be an ordinary word of the message.
    distribution, first = _first_table(run, rows_needed=1, fields_needed=2)
    if distribution is None:
        _no_table(run, "api.error-names-columns", "No sampled table with two columns could be queried, so there was "
                  "nothing to ask for a wrong column from.")
        return
    label = distribution.ref.label
    got = noted(run, distribution.ref, run.adapter.query(Query(distribution.ref, columns=(BOGUS_COLUMN,), limit=1)))
    if got.outcome == "error":
        # Judged on the portal's own words, before they are cut for the report.
        named = [name for name in first.fields
                 if re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", got.raw or got.detail)]
        # A list of the valid columns names them all; a word or two may be the message's own.
        lists = len(named) == len(first.fields)
        item = Item(label, "pass" if lists else "fail",
                    "the error lists valid columns" if lists else "the error does not list the valid columns", seqs=got.seqs)
    elif got.ok:
        item = Item(label, "fail", "a column that does not exist was accepted without an error", seqs=got.seqs)
    else:
        item = from_got(label, got)
    add(run, "api.error-names-columns", 4, [item], f"Asking for a column that does not exist: {item.detail}.",
        evidence={"status": got.status})


def sql(run) -> None:
    distribution, _ = _first_table(run, rows_needed=1)
    if distribution is None:
        _no_table(run, "api.sql", "No sampled table with a row could be queried, so the SQL endpoint was not tried.")
        return
    got = noted(run, distribution.ref, run.adapter.sql_probe(distribution.ref))
    item = from_got(distribution.ref.label, got, ok="one row read through SQL")
    if got.ok and got.value["rows"] != 1:
        item = Item(item.key, "fail", f"the SQL endpoint answered with {got.value['rows']} rows where one was asked for",
                    seqs=got.seqs)
    add(run, "api.sql", 4, [item], "The SQL endpoint answers a one-row query." if item.status == "pass" else
        f"The SQL endpoint did not answer a one-row query: {item.detail}.", evidence={"status": got.status})


def dictionary(run) -> None:
    items, seen, outside = [], {}, 0
    from_datastore = run.adapter.capabilities().get("dictionary") == "datastore"
    for sampled in run.sampled:
        items.extend(unread_distributions(sampled))
        for label in sampled.missing_distributions:
            items.append(Item(label, "not-tested", "the distribution saved in the earlier sample was not found", "missing"))
        for distribution in sampled.distributions:
            label = distribution.ref.label
            earlier = run.queries.get(label)
            if from_datastore and distribution.datastore_hint is False:
                # Already said by api.datastore: here there is nothing a dictionary could have been read from.
                items.append(Item(label, "not-applicable", "the portal's metadata says this resource is not in the datastore, "
                                                           "where its data dictionary would be"))
                outside += 1
                continue
            if from_datastore and earlier is not None and earlier.outcome in ("refused", "not-tested"):
                # The dictionary lives in the datastore answer, and there was none.
                items.append(from_got(label, earlier))
                continue
            where = distribution.dictionary_url or label
            if where not in seen:  # one request per dictionary, however many distributions share it
                seen[where] = run.adapter.data_dictionary(distribution, earlier.value if earlier is not None and earlier.ok else None)
            got = noted(run, distribution.ref, seen[where])
            items.append(from_got(label, got, ok=f"{got.value['fields']} field(s) described" if got.ok else ""))
    summary = f"A data dictionary was retrieved for {share(items)} sampled distributions."
    if outside and not any(item.status in ("pass", "fail") for item in items):
        summary = ("No sampled distribution is in the datastore, where this platform keeps its data dictionaries: there was "
                   "none to read.")
    elif outside:
        summary += f" {outside} more are not in the datastore, where this platform keeps them, and are not counted."
    add(run, "api.dictionary", 4, items, summary, empty="no distribution was sampled")


def download(run) -> None:
    items, plain, other = [], 0, 0
    for sampled in run.sampled:
        if sampled.dataset is None:
            items.extend(unread_distributions(sampled)[:1])
            continue
        # The first sampled distribution that has a download URL, on a fresh run and on a replay alike.
        # On a replay, one that is gone and comes before it may have been that one: nothing is tested in its place.
        distribution, gone = None, None
        if sampled.requested is None:
            distribution = next((d for d in sampled.distributions if d.download_url), None)
        else:
            by_key = {d.ref.key: d for d in sampled.distributions}
            for key in sampled.requested:
                if key in sampled.missing_distributions:
                    gone = key
                    break
                if key in by_key and by_key[key].download_url:
                    distribution = by_key[key]
                    break
        if gone is not None:
            items.append(Item(gone, "not-tested", "the distribution saved in the earlier sample was not found", "missing"))
            continue
        if distribution is None:
            items.append(Item(sampled.label, "not-applicable", "no sampled distribution has a download URL"))
            continue
        label = distribution.ref.label
        if distribution.download_url[:7].lower() == "http://" and run.fetcher.origin.scheme == "https":
            # A fact about the portal's metadata, seen without a request: this tool, like many agents, asks for https only.
            items.append(Item(label, "fail", "the download URL in the metadata is plain http on an https portal; it was not requested"))
            plain += 1
            continue
        scheme = netpolicy.other_scheme(distribution.download_url)
        if scheme:
            # As above: a client that speaks only HTTP cannot read it, which the metadata says without a request.
            items.append(Item(label, "fail", f"the download URL in the metadata is not http or https ({scheme}); it was not requested"))
            other += 1
            continue
        result = run.fetcher.fetch(distribution.download_url, purpose="download", ranged=True, max_bytes=DOWNLOAD_BYTES)
        if result.outcome != "fetched":
            items.append(from_fetch(label, result))
        elif 200 <= result.response.status < 300:
            how = "a ranged read was honoured" if result.response.range_honoured else "the server ignored the range; the read was capped"
            items.append(Item(label, "pass", how, seqs=tuple(result.seqs)))
        else:
            items.append(Item(label, "fail", f"the download answered {result.response.status}", seqs=tuple(result.seqs)))
    add(run, "api.download", 4, items, _download_summary(items, plain, other), empty="no distribution was sampled")


def _download_summary(items, plain, other) -> str:
    """Downloads judged by a request are counted apart from those failed on the metadata alone: a link that
    was never asked for did not fail to answer."""
    judged = [item for item in items if item.status in ("pass", "fail")]
    unasked = plain + other
    if not judged:
        return "No sampled dataset has a distribution with a download URL."
    kinds = "; ".join(f"{count} {what}" for count, what in ((plain, "plain http on an https portal"),
                                                             (other, "not http or https")) if count)
    if len(judged) == unasked:
        return f"No sampled download was judged by a request. {unasked} failed on the URL in the metadata alone ({kinds})."
    summary = (f"{sum(1 for item in judged if item.status == 'pass')} of {len(judged) - unasked} sampled downloads answered a "
               "read of their first kilobyte.")
    if unasked:
        summary += f" {unasked} more failed on the URL in the metadata alone ({kinds})."
    return summary
