"""Layer 2: the catalogue, natively and as a DCAT-US export, and the sampled metadata."""

import re

from .. import dcatus, jsonio, netpolicy
from ..jsonio import as_dict, text
from . import Item, add, from_fetch, from_got, share, unread

# Fields required of every dataset where the catalogue declares no version this tool knows: DCAT-US 1.1's.
# Presence only: without --validate nothing is validated against a schema.
DCAT_US_REQUIRED = dcatus.REQUIRED["1.1"]
DCAT_US_READ = 20  # datasets looked at for required fields


def native(run, got) -> None:
    if not got.ok:
        item = from_got("catalogue", got)
        add(run, "catalogue.native", 2, [item], f"The catalogue could not be listed through the portal's API: {item.detail}")
        return
    listing = got.value
    more = " The portal has more; this run looked at the first ones only." if listing.truncated else ""
    count = len(listing.handles)
    # A count to hold the DCAT-US catalogue's against: only where the listing is whole.
    partial = listing.truncated or listing.skipped or listing.total not in (None, count)
    run.listed = None if partial else count
    add(run, "catalogue.native", 2, [Item("catalogue", "pass" if count else "fail", seqs=got.seqs)],
        f"The portal's API lists {count} dataset(s) without a key.{more}",
        evidence={"listed": count, "total_reported": listing.total, "truncated": listing.truncated,
                  "identifiers_skipped": listing.skipped})


def _looks_like_start(body) -> bool:
    """Whether the start of a JSON text too large to read whole is an object with a member "dataset" that is an
    array, at the top and not inside another member: a catalogue is that, and an answer that wraps one is not."""
    data = body.lstrip()
    if data[:1] != b"{":
        return False
    depth, at, end = 0, 0, len(data)
    while at < end:
        char = data[at:at + 1]
        if char == b'"':
            close = at + 1
            while close < end and data[close:close + 1] != b'"':
                close += 2 if data[close:close + 1] == b"\\" else 1
            if close >= end:
                return False
            if depth == 1 and data[at + 1:close] == b"dataset" and re.match(rb"\s*:\s*\[", data[close + 1:close + 200]):
                return True
            at = close + 1
            continue
        depth += 1 if char in b"{[" else -1 if char in b"}]" else 0
        at += 1
    return False


def _is_catalogue(result) -> bool:
    """Whether a fetch answered with a DCAT-US catalogue, or with the start of one too large to read whole."""
    if result.outcome != "fetched" or not 200 <= result.response.status < 300 or result.response.undecoded:
        return False
    if result.response.truncated:
        return _looks_like_start(result.response.body)
    return isinstance(as_dict(jsonio.loads(result.response.body)).get("dataset"), list)


def dcat_us(run) -> None:
    # A route of the platform, so under the path the portal is installed under; named as it was asked for.
    result = run.fetcher.fetch(run.adapter.url("/data.json"), purpose="dcat-us", accept="application/json")
    if run.adapter.base_path and result.outcome == "fetched" and result.response.status in (404, 410):
        # Absent under the path. Project Open Data puts the file at the root of the host, and a portal under a
        # path may publish it there: asked for once the portal's own checks are done (dcat_us_at_root), so that
        # whatever the root of the host answers cannot cut them short.
        run.dcat_us_first = result
        return
    _dcat_us(run, result, run.adapter.written_path + "/data.json")


def dcat_us_at_root(run) -> None:
    """Finish a catalogue.dcat-us that waited on the root of the host. Its answer is taken only where it is a
    catalogue: any other answer there says nothing of this portal, and the finding is the path's."""
    first = run.dcat_us_first
    if first is None:
        return
    where, origin = run.adapter.written_path + "/data.json", run.fetcher.origin
    if netpolicy.parse_url(first.response.url) == (origin, "/data.json"):
        # The path's own answer was a redirect to the root, and this is the root's: not asked again.
        _dcat_us(run, first, where, f" {where} redirects to /data.json, at the root of the host, which answered that.",
                 {"root": "absent"})
        return
    at_root = run.fetcher.fetch(str(origin) + "/data.json", purpose="dcat-us", accept="application/json")
    seqs = list(first.seqs) + list(at_root.seqs)
    if _is_catalogue(at_root):
        _dcat_us(run, at_root, "/data.json", f" It is at the root of the host: {where} answered {first.response.status}.",
                 {"root": "catalogue"}, seqs)
    elif at_root.outcome != "fetched" or at_root.response.undecoded:
        _dcat_us(run, first, where, " /data.json, at the root of the host, was not read: whether one is served there is not "
                 "known.", {"root": "not-read"}, seqs)
    else:
        absent = at_root.response.status in (404, 410)
        _dcat_us(run, first, where, " Nor is one served at /data.json, at the root of the host.",
                 {"root": "absent" if absent else "not-a-catalogue"}, seqs)


def _dcat_us(run, result, where, note="", also=None, earlier=()) -> None:
    results, also = run.results, also or {}
    if result.outcome != "fetched":
        results.add_fetch_failure("catalogue.dcat-us", 2, result, f"{where} was not read")
        results.add_fetch_failure("catalogue.dcat-us-fields", 2, result, f"{where} was not read")
        return
    response = result.response
    seqs = list(earlier) or result.seqs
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
    conforms, version = dcatus.declared(document.get("conformsTo"))
    # The portal's own words: redacted, then bounded, as any text of its is.
    conforms = run.fetcher.redactor.text(text(conforms, 2000), limit=200)
    listed = getattr(run, "listed", None)
    # A catalogue read from outside the portal's path (the root of the host, or where a redirect led) may be of
    # more than this portal.
    origin, target = netpolicy.parse_url(response.url)
    inside = origin == run.fetcher.origin and netpolicy.under(run.adapter.base_path, target) is not None
    differs = listed is not None and listed != len(datasets) and inside
    counts = f" The portal's API lists {listed}: the two counts differ." if differs else ""
    results.add_finding("catalogue.dcat-us", 2, "pass",
                        f"{where} is a DCAT-US catalogue of {len(datasets)} dataset(s).{counts}{note}",
                        evidence={"status": response.status, "datasets": len(datasets), "conforms_to": conforms or None,
                                  **({"listed_by_api": listed} if differs else {}), **also},
                        requests=seqs)
    read = [as_dict(dataset) for dataset in datasets[:DCAT_US_READ]]
    unknown = ""
    if run.options.validate and version is not None and read:
        _validated(run, read, version, conforms, seqs)
        return
    if run.options.validate and read:
        unknown = (" Nothing was validated: conformsTo names no schema this tool holds (DCAT-US 1.1 or 3.0)." if conforms else
                   " Nothing was validated: with no conformsTo there is no schema to validate against.")
    required = dcatus.REQUIRED.get(version, DCAT_US_REQUIRED)
    missing = {name: sum(1 for dataset in read if dataset.get(name) in (None, "", [], {})) for name in required}
    lacking = [f"{name} ({count})" for name, count in missing.items() if count]
    problems = ([] if conforms else ["conformsTo is not declared"]) + (
        [f"some of the first {len(read)} datasets lack: {', '.join(lacking)}"] if lacking else [])
    results.add_finding(
        "catalogue.dcat-us-fields", 2, "fail" if problems or not read else "pass",
        ("Required-field presence only, not schema validation. " +
         ("Problems: " + "; ".join(problems) + "." if problems else
          f"conformsTo is declared and the first {len(read)} datasets carry every required field." if read else
          "The catalogue lists no dataset.")) + unknown,
        evidence={"conforms_to": conforms or None, "datasets_read": len(read), "validated_against_schema": False,
                  "dcat_us_version": version},
        requests=seqs)


def _validated(run, read, version, conforms, seqs) -> None:
    """`catalogue.dcat-us-fields` with --validate: each of the first datasets against the schema of the version the
    catalogue declares. A dataset's errors are named by field and by the schema's own keyword, never by a value."""
    validators = dcatus.validators(version)
    items, federal = [], 0
    for number, dataset in enumerate(read, 1):
        # DCAT-US 1.1 asks two more fields of a federal agency: a dataset that carries one is held to both.
        owed = version == "1.1" and any(dataset.get(name) not in (None, "", [], {}) for name in dcatus.FEDERAL_ONLY)
        federal += owed
        found = dcatus.errors(validators["dataset" if owed or version != "1.1" else "dataset-non-federal"], dataset)
        if found == ["could not be checked"]:
            items.append(Item(f"dataset {number}", "not-tested", "the dataset could not be checked against the schema", "error", tuple(seqs)))
        else:
            items.append(Item(f"dataset {number}", "fail" if found else "pass", dcatus.phrase(found), seqs=tuple(seqs)))
    valid = sum(1 for item in items if item.status == "pass")
    judged = sum(1 for item in items if item.status in ("pass", "fail"))
    form = "" if version != "1.1" else (f" ({federal} in the federal form, which also requires bureauCode and programCode)" if federal
                                        else " (the non-federal form: bureauCode and programCode are not required)")
    add(run, "catalogue.dcat-us-fields", 2, items,
        f"Validated against the schema of {dcatus.SOURCES[version]}{form}: {valid} of the first {judged} datasets are valid.",
        evidence={"conforms_to": conforms or None, "datasets_read": len(read), "validated_against_schema": True,
                  "dcat_us_version": version, "federal_form": federal if version == "1.1" else None})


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
