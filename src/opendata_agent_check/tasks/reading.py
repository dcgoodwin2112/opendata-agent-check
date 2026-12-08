"""Reading one table whole through the adapter, or saying why that could not be established.

A question's answer is only as good as the claim that every row was read, so
that claim is checked here and nowhere assumed.
"""

from dataclasses import dataclass

from ..jsonio import Written
from ..model import Query

PAGE = 100
MAX_ROWS = 2000
MAX_PAGES = 42  # the rows' pages, the one request past the end, and each join between pages asked again

REASONS = ("no-table", "no-total", "estimated-total", "too-large", "bad-page", "truncated", "total-changed",
           "paging-unproven", "error", "refused", "budget", "not-requested")


@dataclass(frozen=True)
class Whole:
    rows: tuple  # every row, the platform's own row keys removed
    fields: tuple
    fields_whole: bool  # the portal described the table's columns and `fields` is all of them


@dataclass(frozen=True)
class Unread:
    reason: str


def failed(got) -> str:
    """Why an adapter's answer gave nothing to read."""
    if got.outcome == "unsupported":
        return "no-table"
    if got.outcome == "refused":
        return "refused"
    if got.outcome == "not-tested":
        return "budget" if got.reason == "budget" else "not-requested"
    return "error"


def exact(value):
    """A cell, row or page as a value that compares the way the portal wrote it: 0.1 is not 0.10000000000000001."""
    if isinstance(value, Written):
        return "written", value.text
    if isinstance(value, dict):
        return tuple(sorted((key, exact(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(exact(item) for item in value)
    return type(value).__name__, value


def read_whole(adapter, ref, *, page=PAGE, max_rows=MAX_ROWS, max_pages=MAX_PAGES):
    """Every row of one table, as a Whole, or an Unread with the reason.

    Established by: a total that is a count, the same on every page; as many rows
    as it says; nothing at the offset past the last row; and pages that moved.
    """
    internal = set(adapter.internal_columns)
    rows, previous, total, first, offset, pages, starts = [], None, None, None, 0, 0, []
    while True:
        if pages >= max_pages:
            return Unread("too-large")
        pages += 1
        got = adapter.query(Query(ref, limit=page, offset=offset, exact=True))
        if not got.ok:
            return Unread(failed(got))
        answer = got.value
        if answer.total is None or answer.total < 0:
            return Unread("no-total")
        if answer.total_estimated:
            return Unread("estimated-total")
        if total is None:
            total, first = answer.total, answer
            if total > max_rows:
                return Unread("too-large")
        elif answer.total != total:
            return Unread("total-changed")
        if answer.returned != len(answer.rows):
            return Unread("bad-page")  # more than was asked for, or entries that are not rows
        if offset >= total:
            if answer.rows:
                return Unread("paging-unproven")  # rows where the total says there are none
            break
        if not answer.rows:
            return Unread("truncated")
        if previous is not None and exact(answer.rows) == previous:
            return Unread("paging-unproven")  # the same page twice: the offset did nothing
        previous = exact(answer.rows)
        starts.append(offset)
        rows.extend(answer.rows)
        if len(rows) > total:
            return Unread("paging-unproven")
        offset += len(answer.rows)
    numbered = False
    for name in adapter.row_numbers:
        marks = [exact(row[name]) for row in rows if name in row]
        if marks and (len(marks) != len(rows) or len(set(marks)) != len(marks)):
            return Unread("paging-unproven")  # a row number seen twice: pages overlapped
        numbered = numbered or bool(marks)
    if not numbered:
        # No row numbers to show that the pages join: each join is asked for again, as two rows across it.
        for start in starts[1:]:
            if pages >= max_pages:
                return Unread("too-large")
            pages += 1
            got = adapter.query(Query(ref, limit=2, offset=start - 1, exact=True))
            if not got.ok:
                return Unread(failed(got))
            if got.value.total != total:
                return Unread("total-changed")
            if exact(got.value.rows) != exact(rows[start - 1:start + 1]):
                return Unread("paging-unproven")
    return Whole(rows=tuple({key: value for key, value in row.items() if key not in internal} for row in rows),
                 fields=tuple(name for name in first.fields if name not in internal), fields_whole=first.fields_whole)
