"""The layer 1 to 4 checks. Each takes the run and adds findings to its results."""

from dataclasses import dataclass

from ..results import OUTCOME_TO_FINDING


@dataclass(frozen=True)
class Item:
    """One sampled dataset's or distribution's part in a finding."""

    key: str
    status: str  # pass, fail, refused, not-applicable, not-tested
    detail: str = ""
    reason: str = None
    seqs: tuple = ()


def from_got(key, got, *, ok="", unsupported=None) -> Item:
    """An item for an adapter call. `unsupported` is (status, detail) for a portal
    that does not offer the thing; by default that is a failure."""
    if got.outcome == "ok":
        return Item(key, "pass", ok, seqs=got.seqs)
    if got.outcome == "unsupported":
        status, detail = unsupported or ("fail", got.detail)
        return Item(key, status, detail or got.detail, seqs=got.seqs)
    if got.outcome == "error":
        return Item(key, "fail", got.detail, seqs=got.seqs)
    return Item(key, got.outcome, got.detail, got.reason, got.seqs)


def noted(run, ref, got):
    """Pass an adapter's answer about a resource through, remembering a refusal: an authorisation error for
    that resource, or a request not made because the portal had already refused this client. The MCP walk
    asks no server for a resource the portal's own API would not give this client."""
    if got.outcome == "refused" or (got.outcome == "not-tested" and got.reason == "refused-earlier"):
        run.refused.add(ref.key)
    return got


def from_fetch(key, result) -> Item:
    """An item for a fetch that gave no usable response."""
    status, reason = OUTCOME_TO_FINDING[result.outcome]
    return Item(key, status, result.detail, reason, tuple(result.seqs))


def unread(sampled, key=None) -> Item:
    """The item every dependent finding reports for a sampled dataset whose
    metadata was not read: untested, for the reason the read gave."""
    key = key or sampled.label
    if sampled.missing:
        return Item(key, "not-tested", "the dataset saved in the earlier sample was not found", "missing")
    got = sampled.got
    reason = got.reason if got.outcome == "not-tested" else "refused-earlier" if got.outcome == "refused" and not got.reason else "error"
    return Item(key, "not-tested", f"the dataset's metadata was not read ({got.outcome}{': ' + got.reason if got.reason else ''})", reason)


def unread_distributions(sampled) -> list:
    """Items for the distributions of an unread dataset: the ones a saved sample
    named, or one row for the dataset when the sample was fresh."""
    if sampled.dataset is not None:
        return []
    return [unread(sampled, key) for key in (sampled.requested or [sampled.label])]


def aggregate(items) -> tuple:
    """(status, reason) of a finding over items: pass when every tested item
    passes, fail when any fails; with nothing tested, what the first untested
    item says; with nothing that applies, not-applicable."""
    tested = [item for item in items if item.status in ("pass", "fail")]
    if tested:
        return ("pass" if all(item.status == "pass" for item in tested) else "fail"), None
    for item in items:
        if item.status != "not-applicable":
            return item.status, item.reason
    return "not-applicable", None


def share(items) -> str:
    tested = [item for item in items if item.status in ("pass", "fail")]
    return f"{sum(1 for item in tested if item.status == 'pass')} of {len(tested)}"


def add(run, finding_id, layer, items, summary, *, evidence=None, empty=None) -> None:
    """Add a finding whose status follows from its items. `empty` says why there
    may be no item at all; the finding is then not-tested for want of a sample."""
    status, reason = aggregate(items)
    if not items and empty:
        status, reason, summary = "not-tested", "no-sample", f"Not run: {empty}."
    elif status in ("refused", "not-tested"):
        # Nothing was judged: a count of passes would read as a measured zero.
        first = next(item for item in items if item.status == status)
        summary = f"Not judged: nothing could be tested ({first.detail or first.reason or status})."
    else:
        untested = sum(1 for item in items if item.status in ("refused", "not-tested"))
        if untested and len(items) > 1:
            summary += f" {untested} more could not be tested and are not counted."
    seqs = []
    for item in items:
        seqs.extend(seq for seq in item.seqs if seq not in seqs)
    run.results.add_finding(finding_id, layer, status, summary, reason=reason, evidence=evidence, requests=seqs[:200],
                            items=[{"key": item.key, "status": item.status, "reason": item.reason, "detail": item.detail}
                                   for item in items])
