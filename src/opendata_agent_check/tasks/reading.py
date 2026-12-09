"""Reading one table whole through the adapter, or saying why that could not be established.

A question's answer is only as good as the claim that every row was read, so
that claim is checked here and nowhere assumed.
"""

from dataclasses import dataclass, field

from ..jsonio import Written
from ..model import Query

PAGE = 100
MAX_ROWS = 2000
MAX_DEPTH = 8  # of a page: its rows, their cells, and what a cell nests
MAX_PAGES = 42  # the rows' pages, the one request past the end, and each join between pages asked again

REASONS = ("no-table", "no-total", "estimated-total", "too-large", "bad-page", "truncated", "total-changed",
           "paging-unproven", "error", "refused", "budget", "not-requested", "time")


@dataclass(frozen=True)
class Whole:
    rows: tuple  # every row, the platform's own row keys removed
    fields: tuple
    fields_whole: bool  # the portal described the table's columns and `fields` is all of them


@dataclass(frozen=True)
class Unread:
    reason: str
    fields: tuple = field(default=None, compare=False)  # the columns, where a first page described them all


def failed(got) -> str:
    """Why an adapter's answer gave nothing to read."""
    if got.outcome == "unsupported":
        return "no-table"
    if got.outcome == "refused":
        return "refused"
    if got.outcome == "not-tested":
        return got.reason if got.reason in ("budget", "time") else "not-requested"
    return "error"


def exact(value):
    """A cell, row or page as a value that compares the way the portal wrote it: 0.1 is not 0.10000000000000001."""
    if isinstance(value, Written):
        return "written", value.text
    if isinstance(value, dict):
        return "object", tuple(sorted((key, exact(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return "array", tuple(exact(item) for item in value)
    return type(value).__name__, value


def shallow(value, depth=MAX_DEPTH) -> bool:
    """Whether a page nests no deeper than this module will walk."""
    if isinstance(value, dict):
        value = tuple(value.values())
    if isinstance(value, (list, tuple)):
        return depth > 0 and all(shallow(item, depth - 1) for item in value)
    return True


def _unusable(got, total, first=False):
    """Why an answer cannot be one of a whole table's pages, or None. `total` is the one every page must give."""
    if not got.ok:
        # "Not a table" is an answer to the first request only: after a page was read it is a failure.
        return failed(got) if first or got.outcome != "unsupported" else "error"
    answer = got.value
    if answer.total is None or answer.total < 0:
        return "no-total"
    if answer.total_estimated:
        return "estimated-total"
    if total is not None and answer.total != total:
        return "total-changed"
    if answer.returned != len(answer.rows) or not shallow(answer.rows):
        return "bad-page"  # more than was asked for, entries that are not rows, or cells nested past reading
    return None


def read_whole(adapter, ref, *, page=PAGE, max_rows=MAX_ROWS, max_pages=MAX_PAGES, expired=None):
    """Every row of one table, as a Whole, or an Unread with the reason.

    Established by: a total that is a count, the same on every page; as many rows
    as it says; nothing at the offset past the last row; row numbers, where the
    platform gives them, all different; and each join between two pages asked
    for again as two rows across it, so a table that changed between pages, or
    an offset that did not do what was asked, is seen.
    """
    internal = set(adapter.internal_columns)
    rows, previous, total, first, offset, pages, starts = [], None, None, None, 0, 0, []

    def unread(reason):
        # What the first page said of the columns stands, whatever stopped the reading after it.
        described = first is not None and first.fields_whole
        return Unread(reason, fields=tuple(name for name in first.fields if name not in internal) if described else None)

    while True:
        if pages >= max_pages:
            return unread("too-large")
        if expired is not None and expired():
            return unread("time")  # looked at before every request: a slow portal does not carry the run past its end
        pages += 1
        got = adapter.query(Query(ref, limit=page, offset=offset, exact=True))
        reason = _unusable(got, total, first=total is None)
        if reason is not None:
            return unread(reason)
        answer = got.value
        if total is None:
            total, first = answer.total, answer
            if total > max_rows:
                return unread("too-large")
        if offset >= total:
            if answer.rows:
                return unread("paging-unproven")  # rows where the total says there are none
            break
        if not answer.rows:
            return unread("truncated")
        if previous is not None and exact(answer.rows) == previous:
            return unread("paging-unproven")  # the same page twice: the offset did nothing
        previous = exact(answer.rows)
        starts.append(offset)
        rows.extend(answer.rows)
        if len(rows) > total:
            return unread("paging-unproven")
        offset += len(answer.rows)
    for name in adapter.row_numbers:
        marks = [exact(row[name]) for row in rows if name in row]
        if marks and (len(marks) != len(rows) or len(set(marks)) != len(marks)):
            return unread("paging-unproven")  # a row number seen twice: pages overlapped
    for start in starts[1:]:
        if pages >= max_pages:
            return unread("too-large")
        if expired is not None and expired():
            return unread("time")
        pages += 1
        got = adapter.query(Query(ref, limit=2, offset=start - 1, exact=True))
        reason = _unusable(got, total)
        if reason is not None:
            return unread(reason)
        if exact(got.value.rows) != exact(rows[start - 1:start + 1]):
            return unread("paging-unproven")
    return Whole(rows=tuple({key: value for key, value in row.items() if key not in internal} for row in rows),
                 fields=tuple(name for name in first.fields if name not in internal), fields_whole=first.fields_whole)
