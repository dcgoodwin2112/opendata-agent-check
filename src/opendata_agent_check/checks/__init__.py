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


def from_fetch(key, result) -> Item:
    """An item for a fetch that gave no usable response."""
    status, reason = OUTCOME_TO_FINDING[result.outcome]
    return Item(key, status, result.detail, reason, tuple(result.seqs))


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
    seqs = []
    for item in items:
        seqs.extend(seq for seq in item.seqs if seq not in seqs)
    run.results.add_finding(finding_id, layer, status, summary, reason=reason, evidence=evidence, requests=seqs[:200],
                            items=[{"key": item.key, "status": item.status, "reason": item.reason, "detail": item.detail}
                                   for item in items])
