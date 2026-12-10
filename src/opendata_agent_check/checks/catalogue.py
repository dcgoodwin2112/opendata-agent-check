"""Layer 2: the catalogue, natively and as a DCAT-US export, and the sampled metadata."""

import re

from .. import jsonio
from ..jsonio import as_dict, text
from . import Item, add, from_fetch, from_got, share, unread

# DCAT-US 1.1 fields required of every dataset. Presence only: the core does
# not validate against the schema.
DCAT_US_REQUIRED = ("title", "description", "keyword", "modified", "publisher", "contactPoint", "identifier", "accessLevel")
DCAT_US_READ = 20  # datasets looked at for required fields


def native(run, got) -> None:
    if not got.ok:
        item = from_got("catalogue", got)
        add(run, "catalogue.native", 2, [item], f"The catalogue could not be listed through the portal's API: {item.detail}")
        return
    listing = got.value
    more = " The portal has more; this run looked at the first ones only." if listing.truncated else ""
    count = len(listing.handles)
    add(run, "catalogue.native", 2, [Item("catalogue", "pass" if count else "fail", seqs=got.seqs)],
        f"The portal's API lists {count} dataset(s) without a key.{more}",
        evidence={"listed": count, "total_reported": listing.total, "truncated": listing.truncated,
                  "identifiers_skipped": listing.skipped})


def _looks_like_start(body) -> bool:
    return body.lstrip()[:1] == b"{" and re.search(rb'"dataset"\s*:\s*\[', body) is not None


def _is_catalogue(result) -> bool:
    """Whether a fetch answered with a DCAT-US catalogue, or with the start of one too large to read whole."""
    if result.outcome != "fetched" or not 200 <= result.response.status < 300 or result.response.undecoded:
        return False
    if result.response.truncated:
        return _looks_like_start(result.response.body)
    return isinstance(as_dict(jsonio.loads(result.response.body)).get("dataset"), list)


def dcat_us(run) -> None:
    results = run.results
    # A route of the platform, so under the path the portal is installed under; named as it was asked for.
    where = run.adapter.written_path + "/data.json"
    result = run.fetcher.fetch(run.adapter.url("/data.json"), purpose="dcat-us", accept="application/json")
    note, also, earlier = "", {}, []
    if run.adapter.base_path and result.outcome == "fetched" and result.response.status in (404, 410):
        # Project Open Data puts the file at the root of the host, and a portal under a path may publish it there.
        # Asked once, and taken only where the answer is a catalogue: any other answer at the root says nothing
        # of this portal.
        at_root = run.fetcher.fetch(str(run.fetcher.origin) + "/data.json", purpose="dcat-us", accept="application/json")
        also, earlier = {"asked_at_root": True}, list(result.seqs) + list(at_root.seqs)
        if _is_catalogue(at_root):
            note = f" It is at the root of the host: {where} answered {result.response.status}."
            result, where = at_root, "/data.json"
        else:
            note = " Nor is one served at /data.json, at the root of the host."
    if result.outcome != "fetched":
        results.add_fetch_failure("catalogue.dcat-us", 2, result, f"{where} was not read")
        results.add_fetch_failure("catalogue.dcat-us-fields", 2, result, f"{where} was not read")
        return
    response = result.response
    seqs = earlier or result.seqs
    if not 200 <= response.status < 300:
        if response.status in (404, 410) and run.adapter.capabilities().get("dcat_us") == "extension":
            status, summary = "not-applicable", (f"This {run.adapter.platform.upper()} portal has no DCAT-US export at {where} "
                                                 f"(it answered {response.status}); on this platform one comes from an extension.")
        else:
            status, summary = "fail", f"There is no DCAT-US export at {where} (the portal answered {response.status})."
        results.add_finding("catalogue.dcat-us", 2, status, summary + note, evidence={"status": response.status, **also},
                            requests=seqs)
        results.add_finding("catalogue.dcat-us-fields", 2, "not-applicable", "There is no DCAT-US export to read fields from.")
        return
    if response.undecoded:
        for finding_id in ("catalogue.dcat-us", "catalogue.dcat-us-fields"):
            results.add_finding(finding_id, 2, "not-tested", f"{where} came in a content coding this tool does not decode, "
                                "so it was not read.", reason="error", requests=seqs)
        return
    if response.truncated:
        looks = _looks_like_start(response.body)
        results.add_finding(
            "catalogue.dcat-us", 2, "pass" if looks else "fail",
            f"{where} is served; it is larger than this run reads, so only its start was seen.{note}" if looks else
            f"{where} is larger than this run reads and its start is not a DCAT-US catalogue.",
            evidence={"status": response.status, "bytes_read": len(response.body), "truncated": True, **also}, requests=seqs)
        results.add_finding("catalogue.dcat-us-fields", 2, "not-tested", f"{where} was too large to read whole, so its "
                            "fields were not examined.", reason="error", requests=seqs)
        return
    document = jsonio.loads(response.body)
    datasets = as_dict(document).get("dataset")
    if not isinstance(datasets, list):
        if document is jsonio.INVALID and run.adapter.capabilities().get("dcat_us") == "extension":
            # A theme that answers unknown paths with a page and a success status: no export.
            results.add_finding("catalogue.dcat-us", 2, "not-applicable", f"This {run.adapter.platform.upper()} portal has no "
                                f"DCAT-US export at {where} (the answer is not JSON); on this platform one comes from an "
                                "extension.", evidence={"status": response.status}, requests=seqs)
        else:
            results.add_finding("catalogue.dcat-us", 2, "fail", f"{where} is served but is not a DCAT-US catalogue "
                                "(a JSON object with a dataset list).", evidence={"status": response.status}, requests=seqs)
        results.add_finding("catalogue.dcat-us-fields", 2, "not-applicable", "There is no DCAT-US catalogue to read fields from.")
        return
    conforms = text(document.get("conformsTo"), 200)
    results.add_finding("catalogue.dcat-us", 2, "pass", f"{where} is a DCAT-US catalogue of {len(datasets)} dataset(s).{note}",
                        evidence={"status": response.status, "datasets": len(datasets), "conforms_to": conforms or None, **also},
                        requests=seqs)
    read = [as_dict(dataset) for dataset in datasets[:DCAT_US_READ]]
    missing = {name: sum(1 for dataset in read if dataset.get(name) in (None, "", [], {})) for name in DCAT_US_REQUIRED}
    lacking = [f"{name} ({count})" for name, count in missing.items() if count]
    problems = ([] if conforms else ["conformsTo is not declared"]) + (
        [f"some of the first {len(read)} datasets lack: {', '.join(lacking)}"] if lacking else [])
    results.add_finding(
        "catalogue.dcat-us-fields", 2, "fail" if problems or not read else "pass",
        ("Required-field presence only, not schema validation. " +
         ("Problems: " + "; ".join(problems) + "." if problems else
          f"conformsTo is declared and the first {len(read)} datasets carry every required field." if read else
          "The catalogue lists no dataset.")),
        evidence={"conforms_to": conforms or None, "datasets_read": len(read), "validated_against_schema": False},
        requests=seqs)


def metadata(run) -> None:
    """The sampled datasets' metadata: readable without a key, and what it holds."""
    reads, fields = [], {name: [] for name in ("description", "licence", "modified", "dictionary-link", "distribution")}
    has_links = run.adapter.capabilities().get("dictionary") is True
    for sampled in run.sampled:
        key = sampled.label
        if sampled.missing:
            reads.append(Item(key, "not-tested", "the dataset saved in the earlier sample was not found", "missing", sampled.got.seqs))
        else:
            reads.append(from_got(key, sampled.got, ok="metadata read"))
        dataset = sampled.dataset
        for name, items in fields.items():
            if name == "dictionary-link" and not has_links:
                items.append(Item(key, "not-applicable", "this platform keeps data dictionaries in its datastore, not as a link"))
            elif dataset is None:
                items.append(unread(sampled))
            elif name == "dictionary-link":
                linked = sum(1 for d in dataset.distributions if d.dictionary_url)
                items.append(Item(key, "pass" if linked else "fail", f"{linked} of {len(dataset.distributions)} distributions link one"))
            elif name == "distribution":
                usable = sum(1 for d in dataset.distributions if (d.media_type or d.format) and (d.download_url or d.access_url))
                items.append(Item(key, "pass" if usable else "fail",
                                  f"{usable} of {len(dataset.distributions)} distributions have a type and a URL"))
            else:
                value = getattr(dataset, name)
                items.append(Item(key, "pass" if value else "fail", "" if value else "empty"))
    add(run, "api.metadata", 4, reads, f"Dataset metadata was read without a key for {share(reads)} sampled datasets.")
    words = {"description": "a description", "licence": "a licence", "modified": "a modified date",
             "dictionary-link": "a link to a data dictionary",
             "distribution": "a distribution with a media type or format and a URL"}
    for name, items in fields.items():
        summary = f"{share(items)} sampled datasets have {words[name]}."
        if name == "dictionary-link" and not has_links:
            summary = "Not applicable: this platform keeps data dictionaries in its datastore, not as a link in the metadata."
        add(run, f"catalogue.{name}", 2, items, summary)
