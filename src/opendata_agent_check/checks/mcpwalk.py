"""Layer 5, the behaviour walk: the calls a paired profile lets this run make.

Every call goes through `McpClient.call`: the grant builds it, the gate sends
it. What may flow into a call is a fixed word, an identifier the portal's API
gave for the sample, or a probe this tool chose. Nothing an MCP answer holds is
ever an input to a later call, and nothing of an answer is written but counts.
"""

import re
import statistics
from dataclasses import dataclass, field

from ..mcpbroker import MAX_NAME, MAX_NAMES, read_result, same
from ..model import valid_key
from . import Item, add

LAYER = 5
MAX_PAGES = 10
KEYWORD = "data"
PROBE_COLUMN = "oac_no_such_column"
PROBE_KEY = "oac-no-such-item-0000"
NIL_UUID = "00000000-0000-0000-0000-000000000000"
_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\Z")
FINDINGS = ("mcp.search", "mcp.dataset", "mcp.schema", "mcp.rows", "mcp.sample", "mcp.paging", "mcp.errors",
            "mcp.error-names-columns")
# The grant's word for a call it did not permit -> (status, reason, whether the walk goes on).
# (A lapsed approval is seen before a call is asked for, in the capability's state.)
_DENIED = {"call-budget": ("not-tested", "budget", False),
           # The portal's own request budget is spent, so its origin is not handed to a server: a cap, not an error.
           "portal-budget": ("not-tested", "budget", True),
           # robots.txt keeps this tool from the portal's API, so no server is asked to fetch it on its behalf.
           "portal-robots": ("not-tested", "robots-disallowed", True)}
# A grant's word that is said in a sentence: the word alone would not tell a reader what to change.
_WHY = {"portal-under-path": "the call was not made: the target URL has a path, and a profile hands a server the portal's origin alone"}
# The client's state after a call that got no answer -> (status, reason).
_FAILED = {"refused": ("refused", None), "auth-required": ("refused", "auth-required"), "budget": ("not-tested", "budget")}


@dataclass
class Step:
    finding: str
    key: str  # the row's key: a sampled identifier, or a fixed phrase for a probe
    capability: str
    inputs: dict
    needs: frozenset
    kind: str = "plain"  # plain, paging, probe, column
    target: int = None  # which sampled resource the step is about
    page: bool = False
    unmade: tuple = None  # (status, reason, detail) when the step cannot be made at all


@dataclass
class Outcome:
    step: Step
    status: str = None  # set when the step was not made or got no answer
    reason: str = None
    detail: str = ""
    reading: object = None
    seq: int = None
    members: frozenset = None  # what the capability's result rule reads, or None with no rule
    inputs: dict = None  # the run inputs the call was made with


@dataclass
class Walked:
    outcomes: list = field(default_factory=list)
    tickets: int = 0
    pages: int = 0


def _probe_for(key, known):
    """A key of the same shape as `key` that names nothing, or None when it would name something."""
    probe = NIL_UUID if isinstance(key, str) and _UUID.match(key) else PROBE_KEY
    return None if probe in known else probe


def targets(run) -> list:
    """What the walk asks about: the first two sampled datasets whose metadata was
    read, each with its first sampled distribution that has a usable key, or None."""
    read = [sampled for sampled in run.sampled if sampled.dataset is not None and valid_key(sampled.dataset.ref.key)][:2]
    return [(sampled, next((d for d in sampled.distributions if valid_key(d.ref.key)), None)) for sampled in read]


def _steps(run):
    """The schedule, from the run's own sample."""
    chosen = targets(run)
    datasets = [sampled.dataset.ref.key for sampled, _ in chosen]
    resources = [distribution.ref.key for _, distribution in chosen if distribution is not None]
    # Every identifier the run has seen for a sampled item: a tool may take a dataset's name as readily as its id.
    known = {key for sampled in run.sampled for key in
             [sampled.label, sampled.handle] + ([sampled.dataset.ref.name] if sampled.dataset is not None else [])
             + [d.ref.key for d in sampled.distributions] + list(sampled.requested or ())
             # ... and every distribution the dataset's metadata named, sampled or not.
             + ([d.ref.key for d in sampled.dataset.distributions] if sampled.dataset is not None else [])}
    no_sample = ("not-tested", "no-sample", "no sampled item to ask about")
    no_probe = ("not-tested", "error", "no identifier is known to be missing")
    steps = [Step("mcp.search", "search", "search", {"keyword": KEYWORD}, frozenset())]

    def per(items, make, placeholder):
        return [make(index, key) for index, key in enumerate(items)] or [placeholder]

    def probe(finding, key, capability, sample_key, extra):
        missing = _probe_for(sample_key, known) if sample_key is not None else None
        name = "dataset" if capability == "get_dataset" else "resource"
        # The key says which kind of identifier was asked for: another kind is another question.
        key += ", uuid" if missing == NIL_UUID else ", plain key" if missing is not None else ""
        return Step(finding, key, capability, dict({name: missing}, **extra), frozenset({name, *extra}), "probe",
                    page=capability in ("query_rows", "sample_rows"),
                    unmade=no_sample if sample_key is None else no_probe if missing is None else None)

    first_dataset = datasets[0] if datasets else None
    first_resource = resources[0] if resources else None
    steps += per(datasets, lambda i, key: Step("mcp.dataset", key, "get_dataset", {"dataset": key}, frozenset({"dataset"})),
                 Step("mcp.dataset", "dataset", "get_dataset", {}, frozenset({"dataset"}), unmade=no_sample))
    steps.append(probe("mcp.errors", "missing dataset", "get_dataset", first_dataset, {}))
    steps += per(resources, lambda i, key: Step("mcp.schema", key, "get_schema", {"resource": key}, frozenset({"resource"}), target=i),
                 Step("mcp.schema", "resource", "get_schema", {}, frozenset({"resource"}), unmade=no_sample))
    steps.append(probe("mcp.errors", "missing resource (schema)", "get_schema", first_resource, {}))
    rows = frozenset({"resource", "limit"})
    steps += per(resources, lambda i, key: Step("mcp.rows", key, "query_rows", {"resource": key, "limit": 5, "offset": 0}, rows, target=i, page=True),
                 Step("mcp.rows", "resource", "query_rows", {}, rows, unmade=no_sample))
    # Offset 0 is said where the bindings take one: stage 5 compares this page with the API's first.
    steps += per(resources, lambda i, key: Step("mcp.paging", key, "query_rows", {"resource": key, "limit": 2, "offset": 3},
                                                rows | {"offset"}, "paging", target=i, page=True),
                 Step("mcp.paging", "resource", "query_rows", {}, rows | {"offset"}, "paging", unmade=no_sample))
    # Keyed by the resource it asks about: another table is another row.
    steps.append(Step("mcp.error-names-columns", first_resource or "resource", "query_rows",
                      {"resource": first_resource, "limit": 5, "columns": [PROBE_COLUMN]}, rows | {"columns"}, "column",
                      target=0, page=True, unmade=None if first_resource is not None else no_sample))
    steps.append(probe("mcp.errors", "missing resource (rows)", "query_rows", first_resource, {"limit": 5}))
    steps += per(resources, lambda i, key: Step("mcp.sample", key, "sample_rows", {"resource": key, "limit": 5}, rows, target=i, page=True),
                 Step("mcp.sample", "resource", "sample_rows", {}, rows, unmade=no_sample))
    steps.append(probe("mcp.errors", "missing resource (sample)", "sample_rows", first_resource, {"limit": 5}))
    return steps


def _columns(outcomes, target):
    """The columns this walk has seen for a resource: from its schema answer, else from the keys of its rows."""
    for finding in ("mcp.schema", "mcp.rows"):
        for outcome in outcomes:
            reading = outcome.reading
            if outcome.step.finding != finding or outcome.step.target != target or reading is None or reading.kind != "ok":
                continue
            if finding == "mcp.schema" and reading.fields:
                return set(reading.fields)
            if finding == "mcp.rows" and isinstance(reading.rows, list) and reading.rows:
                return {name for row in reading.rows for name in row if isinstance(name, str)}
    return None


def _baseline(outcomes, target):
    """The columns of a resource as far as this walk can say it knows them all, or None. Stricter than `_columns`:
    for judging an error's words, where a column this walk has not seen would pass unnoticed. A schema answer the
    rule reads fields from is the list unless it says it is partial; then, or with no such answer, the keys of
    the first page of rows, which must hold every name a partial schema gave."""
    answered = [o for o in outcomes if o.step.target == target and o.reading is not None and o.reading.kind == "ok"]
    rows = next(({name for row in o.reading.rows for name in row if isinstance(name, str)} for o in answered
                 if o.step.finding == "mcp.rows" and isinstance(o.reading.rows, list) and o.reading.rows
                 and not o.reading.truncated), None)
    for outcome in answered:
        if outcome.step.finding != "mcp.schema" or "fields" not in (outcome.members or ()):
            continue
        fields = outcome.reading.fields
        if not fields:
            return None  # asked for and not read: absent, or more or longer names than are kept
        if not outcome.reading.truncated:
            return set(fields)
        return rows if rows is not None and rows >= set(fields) else None
    return rows


def make_calls(run, client, channel, max_pages=None) -> Walked:
    """Make the calls. Returns what each step came to; judges nothing."""
    max_pages = MAX_PAGES if max_pages is None else max_pages
    walked = Walked()
    stopped = None  # (status, reason, detail) once nothing more may be asked
    # A resource the portal's own API refused to this client is not asked of the server: a server may hold
    # rights this client was not given, and what was refused here is not fetched by another road.
    resources = [distribution for _, distribution in targets(run) if distribution is not None]
    refused = {index for index, distribution in enumerate(resources) if distribution.ref.key in run.refused}
    for step in _steps(run):
        outcome = Outcome(step)
        walked.outcomes.append(outcome)
        shape = channel.capability(step.capability)
        if shape["state"] == "no-capability":
            outcome.status, outcome.detail = "not-applicable", "the profile provides no such capability"
        elif stopped is not None:
            # Said first: once the walk has stopped, the approval has usually lapsed too, and why it stopped is the news.
            outcome.status, outcome.reason, outcome.detail = stopped
        elif shape["state"] != "approved":
            outcome.status, outcome.reason = "not-tested", "mcp-not-ready"
            outcome.detail = f"the pairing does not let this tool be called ({shape['state']})"
        elif step.needs - shape["takes"]:
            # Never sent in a weaker form: a paging step without an offset would be another question.
            outcome.status, outcome.detail = "not-applicable", "the profile's bindings cannot express this step"
        elif step.unmade is not None:
            outcome.status, outcome.reason, outcome.detail = step.unmade
        elif step.target in refused:
            outcome.status, outcome.reason = "not-tested", "refused-earlier"
            outcome.detail = "the portal's API refused this client this resource: the MCP server is not asked for it"
        elif step.kind == "column" and PROBE_COLUMN in (_columns(walked.outcomes, step.target) or ()):
            outcome.status, outcome.reason, outcome.detail = "not-tested", "error", "the probe column exists in this table"
        elif step.page and walked.pages >= max_pages:
            outcome.status, outcome.reason, outcome.detail = "not-tested", "budget", "the walk's page budget was used up"
        else:
            if step.page:
                walked.pages += 1  # charged before the call, whatever comes back
            inputs = {name: value for name, value in step.inputs.items() if name in shape["takes"]}
            result = client.call(step.capability, **inputs)
            if client.denied == "arguments" and inputs.get("offset") == 0 and step.kind == "plain":
                # A tool whose schema does not take 0 as an offset (one that counts from 1): the first page is asked
                # for as before stage 5, without one. No call was sent or charged for the refusal.
                del inputs["offset"]
                result = client.call(step.capability, **inputs)
            outcome.inputs = inputs
            if client.denied is None:
                walked.tickets += 1
                outcome.seq = client.last_seq
            outcome.members = frozenset(shape["rule"][1]) if shape["rule"] is not None else None
            if result is not None:
                # An error's words are kept only where they are what is judged: this step, with no rule for a list.
                outcome.reading = read_result(result, shape["rule"], words=step.kind == "column" and "error_columns" not in (outcome.members or ()))
            elif client.denied is not None:
                status, reason, goes_on = _DENIED.get(client.denied, ("not-tested", "error", True))
                outcome.status, outcome.reason = status, reason
                outcome.detail = _WHY.get(client.denied, f"the call was not permitted ({client.denied})")
                if not goes_on:
                    stopped = (status, reason, f"the walk had stopped ({client.denied})")
            elif client.call_error is not None:
                outcome.reading = read_result({"isError": True}, None)  # a JSON-RPC error answered the call
            elif client.incomplete:
                # Answered, and not finished: the server asked this client for something it does not give.
                # A failure of the step whatever the step expected, an error included; the walk goes on.
                outcome.status = "fail"
                outcome.detail = "the server asked for input before it would finish, which this client does not give"
            else:
                status, reason = _FAILED.get(client.status, ("not-tested", "error"))
                outcome.status, outcome.reason, outcome.detail = status, reason, f"the call got no answer ({client.status})"
                stopped = ("not-tested", "refused-earlier" if status == "refused" else reason or "error",
                           f"the walk had stopped ({client.status})")
    return walked


def _by_words(step, reading, walked):
    """A wrong-column error the profile gives no rule for, judged on its own words as the API's is
    (checks/api.py, error_names_columns): a list of the valid columns names them all."""
    # An error shows something only beside a success: a tool that answers every query with one has shown nothing.
    if not any(o.step.finding == "mcp.rows" and o.step.kind == "plain" and o.step.target == step.target
               and o.reading is not None and o.reading.kind == "ok" for o in walked.outcomes):
        return "not-tested", "the tool answered no ordinary query for this table, so its error for a wrong column shows nothing"
    known = _baseline(walked.outcomes, step.target)
    if not known or len(known) > MAX_NAMES or any(not 0 < len(name) <= MAX_NAME for name in known):
        return "not-tested", "the table's columns are known only in part, or are too many or too long to search an error for"
    if reading.error_text is None:
        return "not-tested", "the profile gives no rule for the columns an error names, and the error's words could not be read"
    if len(known) < 2:
        return "not-tested", "one column: its name in an error may be an ordinary word of the message"
    named = all(re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", reading.error_text) for name in known)
    return ("pass", "") if named else ("fail", "the error does not list the valid columns")


def _judge(outcome, walked):
    """(status, detail) for a step that was answered."""
    step, reading = outcome.step, outcome.reading
    if step.kind == "probe":
        if reading.kind != "error":
            return "fail", "an identifier that does not exist was answered as a success"
        # An error for a missing item shows something only beside a success for a real one: a tool that
        # answers everything with an error (it cannot reach the portal, say) has shown nothing.
        # (Answered, readably or not: a tool whose answers this profile cannot read still tells a real id from a missing one.)
        worked = any(o.step.capability == step.capability and o.step.kind in ("plain", "paging") and o.reading is not None
                     and o.reading.kind != "error" for o in walked.outcomes)
        return ("pass", "") if worked else ("not-tested", "the tool answered no real identifier, so its error for a missing one shows nothing")
    if step.kind == "column":
        known = _columns(walked.outcomes, step.target)
        if not known:
            # Without them the probe column is not known to be absent: a success could be a right answer.
            return "not-tested", "the table's columns are not known to this walk"
        if reading.kind != "error":
            return "fail", "a column that does not exist was answered as a success"
        if outcome.members is None or "error_columns" not in outcome.members:
            return _by_words(step, reading, walked)
        if reading.error_columns is None:
            return "fail", "the error does not list the valid columns where the profile says it would"
        missing = len(known - set(reading.error_columns))
        return ("pass", "") if not missing else ("fail", f"the error's list lacks {missing} of the table's {len(known)} columns")
    if reading.kind == "error":
        return "fail", "the call was answered with an error"
    if reading.kind == "unreadable":
        return "fail", "the answer could not be read as the profile says it would be"
    members = outcome.members or ()
    if step.finding == "mcp.search":
        wanted = [name for name in ("rows", "total") if name in members]
        if wanted and reading.rows is None and reading.total is None:
            return "fail", "the answer holds neither the rows nor the total the profile points to"
    elif step.finding == "mcp.schema":
        if "fields" in members and not reading.fields:
            return "fail", "the answer names no field"
    elif step.finding in ("mcp.rows", "mcp.sample", "mcp.paging"):
        asked = step.inputs["limit"]
        if "rows" in members and (reading.rows == "too-many" or (reading.count is not None and reading.count > asked)):
            # Before anything the server says of its own answer, and whatever the entries are: more than was
            # asked for is more than was asked for.
            return "fail", f"more rows came back than the {asked} asked for"
        if step.finding == "mcp.rows" and "total" in members and reading.total is None:
            return "fail", "the answer gives no total"  # owed whether or not the rows are all there
        if "rows" in members and reading.rows is None:
            return "fail", "the answer holds no rows where the profile says they would be"  # absent, or not all objects
        if reading.truncated:
            # The server says this is not all it was asked for. Its word excuses only what a whole answer would
            # be needed for. What it did send is still judged: above for its number and shape, and here, for a
            # page asked for by offset, against the rows the first page showed at that place.
            from_zero = any(o.step.finding == "mcp.rows" and o.step.target == step.target and "offset" in (o.inputs or {})
                            for o in walked.outcomes)
            if step.finding == "mcp.paging" and from_zero and isinstance(reading.rows, list) and reading.rows:
                first = next((o.reading for o in walked.outcomes if o.step.finding == "mcp.rows" and o.step.target == step.target
                              and o.reading is not None and o.reading.kind == "ok" and isinstance(o.reading.rows, list)
                              and not o.reading.truncated and len(o.reading.rows) >= 5), None)
                try:
                    if first is not None and not same(reading.rows, first.rows[3:3 + len(reading.rows)]):
                        return "fail", "the rows of a partial answer are not the ones at the offset asked for"
                except RecursionError:
                    pass
            return "not-tested", "the answer says it is partial"
        if "rows" not in members:
            # Nothing says where the rows are: beyond a total, only that the call succeeded can be said.
            if step.finding == "mcp.paging":
                return "not-tested", "the profile gives no rule for reading rows"
        if step.finding == "mcp.paging":
            first = next((o.reading for o in walked.outcomes if o.step.finding == "mcp.rows" and o.step.target == step.target
                          and o.reading is not None and o.reading.kind == "ok" and isinstance(o.reading.rows, list)
                          and not o.reading.truncated), None)
            asked_from_zero = any(o.step.finding == "mcp.rows" and o.step.target == step.target and "offset" in (o.inputs or {})
                                  for o in walked.outcomes)
            if not asked_from_zero:
                # The tool would not take 0 as an offset, so the first page was asked for without one: which
                # row an offset of 3 names (the fourth, or the third) is then not known.
                return "not-tested", "the tool does not take 0 as an offset, so where an offset starts counting is not known"
            try:
                if first is None or len(first.rows) < 5 or same(first.rows[3:5], first.rows[0:2]):
                    return "not-tested", "paging cannot be shown on this table (too few rows, or rows that repeat)"
                if not same(reading.rows, first.rows[3:5]):
                    return "fail", "rows 4 and 5 were asked for and other rows came back: the offset was not applied"
            except RecursionError:
                return "not-tested", "paging cannot be shown on this table (its rows are nested too deep to compare)"
    return "pass", ""


def findings(run, walked, summary) -> dict:
    """Add the walk's findings. Returns the walk's record for results, or None when there was no walk."""
    results, log = run.results, {entry["seq"]: entry for entry in run.fetcher.log.entries}
    if walked is None:
        status, reason, why = (("not-applicable", None, "No profile was paired with this endpoint: no tool was called.")
                               if summary is None else
                               ("not-tested", "mcp-not-ready", "Not run: the paired profile could not be judged, so no tool was called."))
        for finding_id in FINDINGS:
            results.add_finding(finding_id, LAYER, status, why, reason=reason)
        return None
    sent = [outcome for outcome in walked.outcomes if outcome.seq in log and log[outcome.seq]["sent"]]
    for finding_id in FINDINGS:
        items, mine = [], [outcome for outcome in walked.outcomes if outcome.step.finding == finding_id]
        for outcome in mine:
            seqs = (outcome.seq,) if outcome.seq is not None else ()
            if outcome.reading is None:
                items.append(Item(outcome.step.key, outcome.status, outcome.detail, outcome.reason, seqs))
                continue
            status, detail = _judge(outcome, walked)
            # "no-sample" only where the table itself cannot show paging; any other reason is an error's.
            reason = None if status != "not-tested" else "no-sample" if "paging cannot be shown" in detail else "error"
            items.append(Item(outcome.step.key, status, detail, reason, seqs))
        made = [outcome for outcome in mine if outcome in sent]
        times = [log[outcome.seq]["elapsed_ms"] for outcome in made if log[outcome.seq]["elapsed_ms"] is not None]
        evidence = {"calls_sent": len(made), "answers_read": sum(1 for outcome in mine if outcome.reading is not None),
                    "median_latency_ms": int(statistics.median(times)) if times else None,
                    "largest_answer_bytes": max((log[outcome.seq]["bytes"] or 0 for outcome in made), default=None)}
        judged = sum(1 for item in items if item.status in ("pass", "fail"))
        passed = sum(1 for item in items if item.status == "pass")
        add(run, finding_id, LAYER, items, f"{passed} of {judged} {_WORDS[finding_id]}", evidence=evidence)
    return {"tickets": walked.tickets, "calls_sent": len(sent), "pages": walked.pages,
            "answers_read": sum(1 for outcome in walked.outcomes if outcome.reading is not None)}


_WORDS = {
    "mcp.search": "search calls were answered as the profile expects.",
    "mcp.dataset": "sampled datasets were returned by the server's dataset tool.",
    "mcp.schema": "sampled resources had their fields returned.",
    "mcp.rows": "sampled resources returned rows within the limit asked, with a total where the profile expects one.",
    "mcp.sample": "sampled resources returned sample rows within the limit asked.",
    "mcp.paging": "sampled resources returned exactly the rows an offset asked for.",
    "mcp.errors": "requests for an identifier that does not exist were answered with an error.",
    "mcp.error-names-columns": "requests for a column that does not exist were answered with an error that lists the table's columns.",
}
