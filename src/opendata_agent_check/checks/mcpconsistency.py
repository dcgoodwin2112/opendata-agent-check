"""Layer 5, consistency: the walk's answers against the portal API's.

No tool is called here. For each resource the walk asked about, one API query
of the shape of the walk's first-page call is made for the purpose, and totals,
field names and rows are compared in memory. Nothing of either answer is
written but counts and the API's total.
"""

from decimal import Decimal, InvalidOperation

from ..model import Query
from . import Item, add
from .mcpwalk import targets

LAYER = 5
LIMIT = 5  # the walk's first page: `mcp.rows` asks for this many from offset 0
FINDINGS = ("mcp.consistent-total", "mcp.consistent-fields", "mcp.consistent-rows")
_WORDS = {
    "mcp.consistent-total": "sampled resources have the same total from the MCP server and from the portal's API.",
    "mcp.consistent-fields": "sampled resources have the same field names from the MCP server and from the portal's API.",
    "mcp.consistent-rows": "sampled resources returned the same first rows from the MCP server and from the portal's API, "
                           "in the order each returned them.",
}


class _TooDeep(Exception):
    pass


def _number(value):
    """A JSON number as an exact decimal, by how it was written where that is known. None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return Decimal(getattr(value, "text", None) or (value if isinstance(value, int) else repr(value)))
    except (InvalidOperation, ValueError):
        return None


def alike(a, b, loose=False, depth=0) -> bool:
    """Whether two JSON values are the same value. Numbers are compared by value
    (1 and 1.0 are one number; a boolean is not a number); anything else must
    have the same type. `loose` also takes a number or a boolean and the text
    that writes it as the same."""
    if depth > 64:
        raise _TooDeep
    x, y = _number(a), _number(b)
    if x is not None and y is not None:
        return x == y
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(alike(a[key], b[key], loose, depth + 1) for key in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(alike(p, q, loose, depth + 1) for p, q in zip(a, b))
    if loose and isinstance(a, str) != isinstance(b, str):
        return _writes(*((a, b) if isinstance(a, str) else (b, a)))
    return type(a) is type(b) and a == b


def _writes(text, value) -> bool:
    """Whether a text is how a number or a boolean would be written. Exact: no rounding."""
    if isinstance(value, bool):
        return text == ("true" if value else "false")
    number = _number(value)
    try:
        return number is not None and len(text) <= 64 and Decimal(text) == number
    except (InvalidOperation, ValueError):
        return False


def _keys(rows, internal) -> set:
    return {name for row in rows for name in row if isinstance(name, str)} - internal


def _rows_differ(mine, theirs, internal):
    """(how many row pairs differ, how many of those only in type) over the columns both pages hold."""
    ours, others = _keys(mine, set()), _keys(theirs, set())
    shared = ours & others
    if mine and not (shared - internal):
        return None  # no column of the table in common: a platform row number alone, or nothing at all, compares nothing
    differ = typed = 0
    for a, b in zip(mine, theirs):
        # A column both pages hold must be in both rows of a pair, or in neither.
        if all((name in a) == (name in b) and (name not in a or alike(a[name], b[name])) for name in shared):
            continue
        differ += 1
        typed += all((name in a) == (name in b) and (name not in a or alike(a[name], b[name], loose=True)) for name in shared)
    return differ, typed


def _reading(walked, finding_id, target):
    """The walk's answer for a resource under one finding: (outcome, its usable reading or None)."""
    outcome = next((o for o in walked.outcomes if o.step.finding == finding_id and o.step.target == target
                    and o.step.kind == "plain"), None)
    reading = outcome.reading if outcome is not None and outcome.reading is not None and outcome.reading.kind == "ok" else None
    return outcome, reading


def findings(run, walked, summary, channel) -> None:
    results = run.results
    if walked is None:
        status, reason, why = (("not-applicable", None, "No profile was paired with this endpoint: no tool was called.")
                               if summary is None else
                               ("not-tested", "mcp-not-ready", "Not run: the paired profile could not be judged, so no tool was called."))
        for finding_id in FINDINGS:
            results.add_finding(finding_id, LAYER, status, why, reason=reason)
        return
    rows_shape, schema_shape = channel.capability("query_rows"), channel.capability("get_schema")
    internal = set(run.adapter.internal_columns) if run.adapter is not None else set()
    items = {finding_id: [] for finding_id in FINDINGS}
    queries = compared = 0

    def every(key, status, detail, reason=None, seqs=()):
        for finding_id in FINDINGS:
            items[finding_id].append(Item(key, status, detail, reason, seqs))

    target = -1
    for sampled, distribution in targets(run):
        if distribution is None:
            if sampled.distributions:
                # Neither side can be asked about it by a reference they share.
                every(sampled.distributions[0].ref.label, "not-tested", "the resource has no identifier both sides can be asked by",
                      "unmatched")
            elif sampled.missing_distributions:
                every(sampled.missing_distributions[0], "not-tested", "the distribution saved in the earlier sample was not found",
                      "missing")
            continue
        target += 1
        key = distribution.ref.key
        rows_outcome, rows_read = _reading(walked, "mcp.rows", target)
        schema_outcome, schema_read = _reading(walked, "mcp.schema", target)
        seqs = tuple(o.seq for o in (schema_outcome, rows_outcome) if o is not None and o.seq is not None)
        # Compared only on the operator's word that the call, with what it fixes and what it leaves to the server's
        # defaults, asks what the plain API query asks: this tool cannot know what an argument means.
        rows_ok = rows_read is not None and rows_shape["comparable"]
        schema_ok = schema_read is not None and schema_shape["comparable"]
        # What of the MCP side can be compared at all.
        total = rows_read.total if rows_ok else None
        page = rows_read.rows if rows_ok and isinstance(rows_read.rows, list) and not rows_read.truncated \
            and len(rows_read.rows) <= LIMIT else None
        names = schema_read.fields if schema_ok and not schema_read.truncated else None  # an empty list is an answer
        # A partial answer is not compared as a whole one, but what it did hold must still be the API's: the
        # first rows of the page, and names the table has. A server's word about its answer excuses nothing else.
        some_rows = rows_read.rows if rows_ok and page is None and rows_read.truncated and isinstance(rows_read.rows, list) \
            and 0 < len(rows_read.rows) <= LIMIT else None
        some_names = schema_read.fields if schema_ok and schema_read.truncated and schema_read.fields else None
        if total is None and page is None and names is None and some_rows is None and some_names is None:
            shapeless = (rows_read is not None and not rows_ok) or (schema_read is not None and not schema_ok)
            every(key, "not-tested", "the profile does not state that this tool's call is comparable with the API's plain query "
                  "(`comparable`)" if shapeless else
                  "the MCP server gave nothing that can be compared (no answer, an error, a partial answer, or no rule to read it by)",
                  "error", seqs)
            continue
        if distribution.datastore_hint is False:
            every(key, "not-tested", "the portal's metadata says this resource is not in the datastore: the API was not asked",
                  "error", seqs)
            continue
        got = run.adapter.query(Query(distribution.ref, limit=LIMIT, offset=0, exact=True))
        queries += 1
        seqs += tuple(got.seqs)
        if not got.ok:
            status = "not-tested"
            reason = got.reason if got.outcome == "not-tested" else "refused-earlier" if got.outcome == "refused" else "error"
            every(key, status, f"the API gave nothing to compare with ({got.outcome})", reason, seqs)
            continue
        api = got.value
        answered = [entry["status"] for entry in run.fetcher.log.entries if entry["seq"] in got.seqs]
        if answered != [200]:
            # A redirect or a retry may have answered another question; an error the adapter reads as an empty table is no evidence.
            every(key, "not-tested", "the API's answer is not one plain answer to the query asked (redirected, retried, or an "
                  "error read as an empty table)", "error", seqs)
            continue
        compared += 1
        whole = len(api.rows) == api.returned  # every row sent was kept: no more than asked, and each an object
        # A page shorter than what the API says exists (a cap below the five asked for) is not the first five rows.
        short = (api.total is not None and len(api.rows) < min(LIMIT, api.total)) or (
            api.limit_applied is not None and api.limit_applied < LIMIT)

        # Totals.
        if total is None or api.total is None:
            item = Item(key, "not-tested", "the MCP server gave no total to compare" if total is None else "the API gave no total",
                        "error", seqs)
        elif api.total_estimated:
            item = Item(key, "not-tested", "the API's total is an estimate", "error", seqs)
        elif total == api.total:
            item = Item(key, "pass", f"both give {api.total}", seqs=seqs)
        else:
            # The API's number only: what the MCP server calls a total is its to choose, and is not written.
            item = Item(key, "fail", f"the MCP server's total is {'larger' if total > api.total else 'smaller'} than the API's "
                        f"{api.total}", seqs=seqs)
        items["mcp.consistent-total"].append(item)

        # Field names: the schema's against the API's, and the columns of the two pages.
        parts = []
        if names is not None and api.fields_whole:
            parts.append(("described", set(names) - internal, set(api.fields) - internal))
        # Row keys are set against row keys only over pages of one length, and not over a page the API itself cut
        # short: a column may be in one row alone.
        if page is not None and whole and not short and len(page) == len(api.rows):
            parts.append(("in the rows", _keys(page, internal), _keys(api.rows, internal)))
        faults = [f"{len(theirs - mine)} name(s) {where} only from the API, {len(mine - theirs)} only from the MCP server"
                  for where, mine, theirs in parts if mine != theirs]
        if some_names is not None and api.fields_whole and set(some_names) - set(api.fields) - internal:
            item = Item(key, "fail", "a partial answer names a field the API does not describe", seqs=seqs)
        elif not parts:
            item = Item(key, "not-tested", "neither side's field names could be read whole", "error", seqs)
        else:
            item = Item(key, "fail" if faults else "pass", "; ".join(faults), seqs=seqs)
        items["mcp.consistent-fields"].append(item)

        # Rows.
        prefix_differs = False
        if some_rows is not None and whole and len(api.rows) >= len(some_rows):
            try:
                found = _rows_differ(some_rows, api.rows[:len(some_rows)], internal)
                prefix_differs = found is None or bool(found[0])
            except (_TooDeep, RecursionError):
                prefix_differs = False
        if prefix_differs:
            item = Item(key, "fail", "the rows of a partial answer are not the API's first rows", seqs=seqs)
        elif page is None or not whole or short:
            item = Item(key, "not-tested", "the MCP server's rows are missing, partial or more than were asked for" if page is None
                        else "the API sent more rows than were asked for, or rows that are not objects" if not whole
                        else "the API returned fewer rows than it says exist", "error", seqs)
        elif len(page) != len(api.rows):
            item = Item(key, "fail", f"the MCP server returned {len(page)} row(s) and the API {len(api.rows)}", seqs=seqs)
        else:
            try:
                differ = _rows_differ(page, api.rows, internal)
            except (_TooDeep, RecursionError):
                differ = "deep"
            if differ == "deep":
                item = Item(key, "not-tested", "the rows are nested too deep to compare", "error", seqs)
            elif differ is None:
                item = Item(key, "fail", "the two sides' rows have no column in common", seqs=seqs)
            elif differ[0]:
                only = " in type only (text on one side, a number or a boolean on the other)" if differ[1] == differ[0] else ""
                item = Item(key, "fail", f"{differ[0]} of {len(page)} rows differ{only}", seqs=seqs)
            else:
                item = Item(key, "pass", f"{len(page)} row(s) are the same", seqs=seqs)
        items["mcp.consistent-rows"].append(item)

    evidence = {"api_queries": queries, "resources_compared": compared}
    for finding_id in FINDINGS:
        judged = sum(1 for item in items[finding_id] if item.status in ("pass", "fail"))
        passed = sum(1 for item in items[finding_id] if item.status == "pass")
        add(run, finding_id, LAYER, items[finding_id], f"{passed} of {judged} {_WORDS[finding_id]}", evidence=evidence,
            empty="no sampled resource was asked about on both sides")
