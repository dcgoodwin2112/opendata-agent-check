"""Compare two runs: what changed on the portal, apart from what the runs covered."""

import os
import re

from . import jsonio
from .netpolicy import UrlError, parse_url
from .redact import MARK
from .results import SUPPORTED_SCHEMAS, load_schema, validate
from .run import SAMPLE_FINDINGS

MAX_BYTES = 20 * 1024 * 1024
_UNTESTED = ("refused", "not-tested")
_SAMPLED = frozenset(name for name, _ in SAMPLE_FINDINGS)
# Checks of the page the run was pointed at, not of the portal as a whole.
_OF_TARGET = frozenset({"access.home", "access.api-link", "access.markdown", "access.robots-agents"})


def _waived(run) -> bool:
    """Whether a run made requests its portal's robots.txt disallows: said by the finding that judges the file."""
    made = next((f.get("evidence", {}).get("made_despite_robots") for f in run["findings"] if f["id"] == "access.robots-api"), None)
    return type(made) is int and made > 0


def _same_page(a, b) -> bool:
    """Whether two runs asked for the same page: as requested, so a host given with and without its "/" is one page."""
    def page(run):
        try:
            return parse_url(run["run"]["target"])
        except UrlError:
            return run["run"]["target"]
    return page(a) == page(b)

# The walk's findings are over the run's sample, like those of layers 2 to 4.
_MCP_WALK = frozenset({"mcp.search", "mcp.dataset", "mcp.schema", "mcp.rows", "mcp.sample", "mcp.paging", "mcp.errors",
                       "mcp.error-names-columns", "mcp.consistent-total", "mcp.consistent-fields", "mcp.consistent-rows"})
_MCP_WHOLE = frozenset({"mcp.connect", "mcp.robots"}) | _MCP_WALK  # MCP findings that do not turn on the tool list
_UNMATCHED = "(unmatched)"  # how a results row names a resource that has no identifier


class CompareError(ValueError):
    pass


def load(path, which="a") -> dict:
    """A run's results: the file, or the directory that holds results.json."""
    try:
        return _load(path)
    except CompareError as exc:
        raise CompareError(f"{which}: {exc}") from None


def read_file(path, limit=MAX_BYTES) -> bytes:
    """Up to one byte more than `limit` of a file someone handed over. Opened without waiting, so that a pipe left
    under the name is an error or an empty read and never a wait. Raises OSError."""
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "rb") as handle:
        return handle.read(limit + 1) or b""


def _load(path) -> dict:
    if os.path.isdir(path):
        path = os.path.join(path, "results.json")
    try:
        body = read_file(path)
    except OSError:
        raise CompareError("a results file could not be read") from None
    return parse(body)


def parse(body) -> dict:
    """A results document from the bytes of its file: bounded, of a schema this tool reads, and valid to it."""
    document = jsonio.loads(body, limit=MAX_BYTES)
    version = document.get("schema_version") if isinstance(document, dict) else None
    if not isinstance(version, str) or version not in SUPPORTED_SCHEMAS:
        raise CompareError("a file is not a results.json of a schema version this tool reads (" + ", ".join(SUPPORTED_SCHEMAS) + ")")
    if validate(document, load_schema(version)):
        raise CompareError(f"a file does not match the results schema, version {version}")
    section = document.get("mcp")
    if section and (section.get("endpoint") is None) == (section.get("command") is None):
        # The schema lets either be null; a run names its MCP server in exactly one of the two ways.
        raise CompareError("a file names its MCP server neither by an endpoint nor by a command, or by both")
    return document


def _label(entry) -> str:
    return entry["status"] + (f" ({entry['reason']})" if entry.get("reason") else "")


def _sample(document):
    sample = document.get("sample")
    if not sample:
        return None
    return sorted((d["key"], tuple(sorted(d["distributions"])), d["found"], tuple(sorted(d.get("missing_distributions", []))))
                  for d in sample["datasets"])


def _coverage(a, b) -> list:
    """Ways the two runs differ in what they looked at, not in what they found."""
    notes = []
    if a["schema_version"] != b["schema_version"]:
        notes.append(f"the results use different schema versions ({a['schema_version']} and {b['schema_version']})")
    if a["tool"]["version"] != b["tool"]["version"]:
        # A version is free text in a file someone else may have written: one line of it, bounded.
        notes.append("the runs were made by different tool versions "
                     f"({jsonio.text(a['tool']['version'], 40)} and {jsonio.text(b['tool']['version'], 40)})")
    if a["client"]["user_agent"] != b["client"]["user_agent"]:
        notes.append("the runs identified themselves with different User-Agent values")
    if a["client"]["vantage"] != b["client"]["vantage"]:
        notes.append("the runs were made from different vantage points")
    if a["run"]["origin"] != b["run"]["origin"]:
        notes.append("the runs are of different origins")
    elif not _same_page(a, b):
        notes.append("the runs requested different target pages")
    if _waived(a) != _waived(b):
        notes.append("one run made API requests that robots.txt disallows (--test-disallowed-api) and the other did not")
    if _undetected(a, b):
        notes.append(f"the {_undetected(a, b)} run detected no platform")
    elif (a.get("platform") or {}).get("name") != (b.get("platform") or {}).get("name"):
        notes.append("the runs detected different platforms")
    elif _portal(a) != _portal(b) and a["run"]["origin"] == b["run"]["origin"]:
        notes.append("the runs found the platform under different paths of the host: they are of different portals")
    if _sample(a) != _sample(b):
        notes.append("the runs sampled different datasets or distributions")
    if bool(a.get("tasks")) != bool(b.get("tasks")):
        notes.append("one file is a task run's and the other a check's")
    mcp = _mcp_difference(a, b)
    if mcp:
        notes.append(mcp)
    elif _modes_differ(a, b):
        notes.append("one run only listed the MCP server's tools and the other called them")
    for name, run in (("first", a), ("second", b)):
        if not run["run"]["complete"]:
            notes.append(f"the {name} run is incomplete")
    return notes


def _profile_identity(section):
    profile = section.get("profile")
    return (profile["format"], profile["sha256"]) if profile else None


def _modes_differ(a, b) -> bool:
    return bool(a.get("mcp") and b.get("mcp")) and a["mcp"]["mode"] != b["mcp"]["mode"]  # a file from before the walk is list-only


def _mcp_difference(a, b):
    """How the two runs' MCP checks differ in what they covered, or None. A run
    of an earlier schema has no MCP section."""
    first, second = a.get("mcp"), b.get("mcp")
    if not first and not second:
        return None
    if not first or not second:
        return "only one run checked an MCP server"
    programs = (first.get("command"), second.get("command"))
    if any(programs):
        if not all(programs):
            return "one run reached its MCP server by an endpoint and the other started a program"
        if programs[0]["id"] and programs[1]["id"] and programs[0]["id"] != programs[1]["id"]:
            return "the runs started different MCP programs"
        named = any(program["passed"] for program in programs)  # counted: a name may not have been written
        if not programs[0]["id"] or not programs[1]["id"] or programs[0]["args"] or programs[1]["args"] or named:
            # The id is over the program's path and how many arguments it had: not what they were, nor the
            # value of a variable passed to it by name, either of which can select another server.
            return ("an MCP program was given arguments or environment variables that results do not record: the programs "
                    "are not known to be the same")
    elif first["endpoint"]["origin"] != second["endpoint"]["origin"] or (
            first["endpoint"]["id"] and second["endpoint"]["id"] and first["endpoint"]["id"] != second["endpoint"]["id"]):
        return "the runs checked different MCP endpoints"
    elif not first["endpoint"]["id"] or not second["endpoint"]["id"]:
        return "an MCP endpoint's path was kept out of the results: the endpoints are not known to be the same"
    elif first["endpoint"]["query"] or second["endpoint"]["query"]:
        return "an MCP endpoint was given with a query string, which results do not record: the endpoints may differ"
    # A results file from before generations were recorded says which by its revision: only one has no handshake.
    spoken = lambda client: client.get("generation") or (
        None if not client.get("protocol_version") else "stateless" if client["protocol_version"] == "2026-07-28" else "handshake")
    generations = [spoken(run.get("client") or {}) for run in (first, second)]
    asked = [(run.get("client") or {}).get("asked_generation") for run in (first, second)]
    if all(asked) and asked[0] != asked[1]:
        return "the runs were told to speak different generations of the MCP protocol"
    if all(generations) and generations[0] != generations[1]:
        return "the runs spoke different generations of the MCP protocol to the server"
    # A profile is its file: the name and version in results are for display and may have been withheld.
    if any(run.get("profile") and not run["profile"]["sha256"] for run in (first, second)):
        return "an MCP profile is not identified in the results: the profiles are not known to be the same"
    if _profile_identity(first) != _profile_identity(second):
        return "the runs used different MCP profiles"
    return None


_COMPLETED = ("correct", "wrong", "no-answer")
# What must be the same for two task runs' counts to be set side by side at all.
_TASK_SETTINGS = (("the model", lambda t: [t["model"][name] for name in ("id", "provider", "hosted", "local", "max_tokens")]),
                  ("the prompt version", lambda t: t["prompt_version"]),
                  ("the judge", lambda t: t["judge"] and [t["judge"][name] for name in ("id", "version", "max_tokens")]),
                  ("the limits of a trial", lambda t: [t["limits"][name] for name in ("turns", "tool_calls", "data_chars")]))


# Every reason this tool writes on a trial, a skipped trial or a closed condition. A results file is someone's
# to hand over: a reason that is not one of these is printed as `other`, never as the file wrote it.
_REASONS = frozenset((
    "tokens", "time", "tool-time", "tool-calls", "turns", "data", "output-tokens", "refused", "stopped", "budget",
    "portal", "portal-requests", "portal-budget", "portal-refused", "portal-robots", "robots-disallowed",
    "mcp", "mcp-calls", "mcp-requests", "mcp-budget", "mcp-refused", "model-requests", "model-closed",
    "no-judge", "judge-verdict", "judge-error", "redacted",
    "auth", "rate-limit", "overloaded", "bad-request", "network", "timeout", "malformed",
    "gate", "requests", "connects", "messages", "retry-wait", "closed"))
MAX_COUNT = 10 ** 12  # no trial's tokens, calls or requests come near it; a file that says more is not a run's
_OUTCOMES = ("limit", "refused", "provider-error", "ungraded")  # a trial that was cut short, or not graded
MAX_ATTEMPT = 10  # the most the tasks command makes; a file's own number is not a bound
MAX_LABELS = 12
MAX_ALSO = 8  # runs that --common-with may name


def _word(value) -> str:
    """A reason from a results file, as a label to print: one of this tool's own words, or `other`."""
    return value if isinstance(value, str) and value in _REASONS else "other"


def _tally(labels) -> dict:
    """How many of each label, most first; past MAX_LABELS the rest are `other`."""
    counts = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    kept = dict(ordered[:MAX_LABELS])
    if ordered[MAX_LABELS:]:
        kept["other"] = kept.get("other", 0) + sum(count for _, count in ordered[MAX_LABELS:])
    return kept


def _side(tasks, condition) -> dict:
    """One run's record for one condition, over ALL its trials, not only those another run also completed:
    what left the comparison, and the work done."""
    trials = [t for t in tasks["trials"] if t["condition"] == condition]
    cut = [t for t in trials if t["outcome"] not in _COMPLETED]
    skipped = [s for s in tasks["skipped"] if s["condition"] == condition]
    def number(t, *names):
        values = [t.get(name) or 0 for name in names]
        if any(type(value) is not int or not 0 <= value <= MAX_COUNT for value in values):
            raise CompareError("a file's count of tokens, tool calls or requests is not one a run could have made")
        return sum(values)

    closed = (tasks["conditions"].get(condition) or {}).get("closed")
    return {"trials": len(trials),
            "cut": _tally(f"{t['outcome'] if t['outcome'] in _OUTCOMES else 'other'}.{_word(t['reason'])}" for t in cut),
            "skipped": _tally(_word(s["reason"]) for s in skipped),
            "closed": None if closed is None else _word(closed),
            # What the run's allowance was charged: reported usage, and this tool's estimate for a request whose
            # usage the provider did not report. The total then holds estimates, and is marked.
            "tokens": sum(number(t, "tokens_in", "tokens_out", "tokens_estimated", "judge_tokens_in", "judge_tokens_out",
                                 "judge_tokens_estimated") for t in trials),
            "estimated": any(t.get("usage_estimated") or number(t, "tokens_estimated", "judge_tokens_estimated") for t in trials),
            "tool_calls": sum(number(t, "tool_calls") for t in trials),
            "model_requests": sum(number(t, "requests", "judge_requests") for t in trials),
            "scripted": tasks["model"]["provider"] == "scripted"}


def _portal(run) -> tuple:
    """Which portal a run was of: its origin, its platform, and the path the platform answered under ("" in a
    file written before that was recorded). A path the run could not write whole is no portal's: it equals nothing."""
    platform = run.get("platform") or {}
    base_path = platform.get("base_path", "")
    return run["run"]["origin"], platform.get("name"), object() if MARK in base_path else base_path


def _undetected(a, b):
    """"first" or "second" where that run alone detected no platform (it stopped before it could: a robots.txt that
    closes the API, a refusal) and both asked for the same page of the same origin; else None. Such a pair is of one
    portal as far as either file can say: what the stopped run could not test is reported as that, check by check."""
    names = [(run.get("platform") or {}).get("name") for run in (a, b)]
    if (names[0] is None) == (names[1] is None) or a["run"]["origin"] != b["run"]["origin"] or not _same_page(a, b):
        return None
    if any(MARK in run["run"]["target"] for run in (a, b)):  # a target not written whole: two pages can read alike
        return None
    return "first" if names[0] is None else "second"


def _kept_out_by_robots(run) -> bool:
    """Whether a run that detected no platform says robots.txt is why. Only then does its `access.robots-api` judge
    what the other run's does: stopped by a budget or a refusal, it judged the probes of every platform, and the
    run that found the platform judged that platform's requests alone."""
    found = next((f for f in run["findings"] if f["id"] == "api.platform"), None)
    return found is not None and found["status"] == "not-tested" and found.get("reason") == "robots-disallowed"


_VERSIONS = ("1.1", "3.0")  # the DCAT-US versions this tool names; any other word in a file is not printed


def _declared(a, b):
    """The DCAT-US versions the two catalogues declared, as words to print, where they differ; else None.
    A file written before the version was recorded has none to compare."""
    found = []
    for run in (a, b):
        evidence = next((f.get("evidence") or {} for f in run["findings"] if f["id"] == "catalogue.dcat-us-fields"), {})
        if "dcat_us_version" not in evidence:
            return None
        found.append(evidence["dcat_us_version"] if evidence["dcat_us_version"] in _VERSIONS else "none this tool knows")
    return None if found[0] == found[1] else found


def _settings_apart(a, b) -> list:
    """Why two task runs cannot be set side by side at all: an empty list when they can."""
    first, second = a["tasks"], b["tasks"]
    why = []
    if _portal(a) != _portal(b):
        why.append("the portal or its platform")
    why += [name for name, of in _TASK_SETTINGS if of(first) != of(second)]
    # A name is written for a reader and may be cut short; a script has none. Without the digest that says
    # which model or script it was, two runs are not known to have asked the same one.
    if not all(who is None or who["id"] for run in (first, second) for who in (run["model"], run["judge"])):
        why.append("a model that results do not identify")
    return why


def _condition_apart(a, b, condition):
    """Why one condition of two comparable runs cannot be set side by side, or None."""
    first, second = a["tasks"], b["tasks"]
    states = [run["conditions"].get(condition) for run in (first, second)]
    if not all(state and state["available"] for state in states):
        return "available in one run only" if any(state and state["available"] for state in states) else "unavailable"
    if condition == "mcp":
        unnamed = any(run["profile"] and not run["profile"]["sha256"] for run in (first, second))
        differs = _mcp_difference(a, b) or (
            "an MCP profile is not identified in the results: the profiles are not known to be the same" if unnamed else
            None if first["profile"] == second["profile"] else "the runs used different MCP profiles")
        if differs:
            return differs
    if condition == "fetch-guided" and first["guidance_requested"] != second["guidance_requested"]:
        return "the runs asked for different guidance"
    return None


def _asked(tasks) -> dict:
    return {q["id"]: q["fingerprint"] for q in tasks["questions"] if q["status"] == "asked" and q["id"]}


def _done(tasks, condition, common, made) -> dict:
    """(question, attempt) -> was it correct, for the trials of a condition that were completed, among the
    attempts both runs set out to make."""
    return {(t["question"], t["attempt"]): t["outcome"] == "correct" for t in tasks["trials"]
            if t["condition"] == condition and t["outcome"] in _COMPLETED and t["question"] in common
            and type(t["attempt"]) is int and 1 <= t["attempt"] <= made}


def _tasks(a, b, also=()):
    """Two task runs: for each condition, correct of completed over the (question, attempt) pairs that both
    runs completed, or why the two cannot be set side by side. None when neither file is a task run's.
    `also` names further runs: only pairs completed in each of them too are counted (`--common-with`)."""
    first, second = a.get("tasks"), b.get("tasks")
    if not first or not second:
        if also:
            raise CompareError("--common-with is for two task runs")
        return None
    for other in also:
        if not other.get("tasks"):
            raise CompareError("a run named with --common-with is not a task run")
        apart = _settings_apart(a, other)
        if apart:
            raise CompareError("a run named with --common-with is not comparable with the first run: it differs in " + ", ".join(apart))
    why = _settings_apart(a, b)
    if why:
        return {"comparable": False, "why": why, "conditions": [], "coverage": [], "also": len(also)}
    coverage, rows = [], []
    asked = [_asked(run["tasks"]) for run in (a, b, *also)]
    shared = {name for name in asked[0] if name in asked[1] and asked[1][name] == asked[0][name]}
    common = {name for name in shared if all(name in other and other[name] == asked[0][name] for other in asked[2:])}
    # Counted over every question either file records, whatever became of it in each.
    apart = len({q["id"] for run in (first, second) for q in run["questions"]} - shared)
    if apart:
        coverage.append(f"{apart} question(s) were asked in one run only, or had another answer in each "
                        "(stale, ungradable, absent or changed): they are left out")
    if len(shared) != len(common):
        coverage.append(f"{len(shared) - len(common)} question(s) both runs asked were not asked, or had another answer, in a run "
                        "named with --common-with: they are left out")
    if first["limits"]["attempts"] != second["limits"]["attempts"]:
        coverage.append("the runs made different numbers of attempts: only the attempts both made are counted")
    every_run = (a, b, *also)
    # The attempts both runs set out to make: no more are counted or listed, whatever a trial's own number says.
    made = min(MAX_ATTEMPT, *(run["limits"]["attempts"] if type(run["limits"]["attempts"]) is int else 0 for run in (first, second)))
    caps = {(run["tasks"]["bounds"].get("mcp_calls"), run["tasks"]["bounds"].get("mcp_requests")) for run in every_run}
    # What a run was allowed is not what a trial is, and does not make runs incomparable; but a run that could
    # end sooner than another is one the reader must know of. Over every run named, the first two and the rest.
    for name, of in (("token allowances", lambda run: run["tasks"]["limits"]["run_tokens"]),
                     ("time allowances", lambda run: run["tasks"]["limits"]["run_seconds"]),
                     ("portal request budgets", lambda run: run["run"]["limits"]["max_requests_per_origin"])):
        if any(of(run) != of(a) for run in every_run):
            coverage.append(f"the runs had different {name}")
    for condition in sorted(set(first["conditions"]) | set(second["conditions"])):
        reason = _condition_apart(a, b, condition)
        if reason == "unavailable":
            continue
        if reason is None:
            reason = next((f"not comparable with a run named with --common-with ({why})" for why in
                           (_condition_apart(a, other, condition) for other in also) if why), None)
        if reason:
            coverage.append(f"{condition}: {reason}")
            continue
        if condition == "mcp" and len(caps) > 1:
            coverage.append("mcp: the runs had different caps on MCP tool calls or requests")
        done = [_done(run["tasks"], condition, common, made) for run in (a, b, *also)]
        both = set(done[0]) & set(done[1])
        left = len(set(done[0]) | set(done[1])) - len(both)
        if left:
            coverage.append(f"{condition}: {left} question-and-attempt pair(s) were completed in one run only")
        every = both.intersection(*map(set, done[2:]))
        if len(every) != len(both):
            coverage.append(f"{condition}: {len(both) - len(every)} pair(s) both runs completed were not made or not completed in "
                            "a run named with --common-with: they are left out")
        # Every attempt both runs set out to make, one with no pair in common included: an attempt that
        # dropped out is shown as `0 of 0`, not passed over.
        attempts = [{"attempt": n, "pairs": len(pairs), "before": sum(done[0][pair] for pair in pairs),
                     "after": sum(done[1][pair] for pair in pairs)}
                    for n in range(1, made + 1) for pairs in [[pair for pair in every if pair[1] == n]]]
        moved = {"up": 0, "down": 0, "same": 0}
        for question in {pair[0] for pair in every}:
            before = sum(done[0][pair] for pair in every if pair[0] == question)
            after = sum(done[1][pair] for pair in every if pair[0] == question)
            moved["up" if after > before else "down" if after < before else "same"] += 1
        asked_in = [frozenset(pair[0] for pair in every if pair[1] == entry["attempt"]) for entry in attempts]
        # Of every trial both runs set out to make, completed or not: a run that lost trials (a refusal, a limit) and
        # was right in the rest must not read as better than one that completed them all.
        # Of the questions these two asked alike (`shared`): what a run named with --common-with asked changes neither
        # count. A pair is counted once, however many records a file holds for it.
        right = lambda run: len({(t["question"], t["attempt"]) for t in run["tasks"]["trials"]
                                 if t["condition"] == condition and t["outcome"] == "correct"
                                 and t["question"] in shared and type(t["attempt"]) is int and 1 <= t["attempt"] <= made})
        rows.append({"condition": condition, "pairs": len(every), "before": sum(done[0][pair] for pair in every),
                     "scheduled": len(shared) * made, "before_all": right(a), "after_all": right(b),
                     "same_questions": len(set(asked_in)) <= 1,
                     "after": sum(done[1][pair] for pair in every), "attempts": attempts, "moved": moved,
                     "runs": [_side(run["tasks"], condition) for run in every_run]})
    return {"comparable": True, "why": [], "conditions": rows, "coverage": coverage, "also": len(also)}


def compare(a: dict, b: dict, also=()) -> dict:
    """Findings whose result changed, separated from differences in coverage."""
    same_sample = _sample(a) == _sample(b)
    # 0.4 is 0.3 with a member for task runs, and 0.5 is 0.4 with the path a platform answered under: a check's
    # findings mean the same in all three.
    findings_of = lambda run: "0.3" if run["schema_version"] in ("0.4", "0.5") else run["schema_version"]
    same_ground = findings_of(a) == findings_of(b) and (_portal(a) == _portal(b) or _undetected(a, b) is not None)
    mcp_differs = _mcp_difference(a, b)
    stopped = _undetected(a, b)
    first = {finding["id"]: finding for finding in a["findings"]}
    second = {finding["id"]: finding for finding in b["findings"]}
    changed, coverage, unchanged = [], [], 0
    for finding_id in sorted(set(first) | set(second)):
        if finding_id not in first or finding_id not in second:
            coverage.append({"id": finding_id, "before": _label(first[finding_id]) if finding_id in first else "not run",
                             "after": _label(second[finding_id]) if finding_id in second else "not run",
                             "why": "only one run made this check"})
            continue
        before, after = first[finding_id], second[finding_id]
        items_before = {item["key"]: item for item in before.get("items", [])}
        items_after = {item["key"]: item for item in after.get("items", [])}
        # A resource with no identifier is named by its position, which says nothing across runs.
        anonymous = any(key.endswith(_UNMATCHED) for key in list(items_before) + list(items_after))
        moved = [{"key": key, "before": _label(items_before[key]), "after": _label(items_after[key])}
                 for key in sorted(set(items_before) & set(items_after))
                 if not key.endswith(_UNMATCHED) and _label(items_before[key]) != _label(items_after[key])]
        # An MCP finding's rows are the server's tools: another set of them is a change in what it lists
        # (and with more tools than rows are kept, which rows are there says nothing).
        other_items = (finding_id in _MCP_WALK or not finding_id.startswith("mcp.")) and ({k for k in items_before if not k.endswith(_UNMATCHED)}
                                      != {k for k in items_after if not k.endswith(_UNMATCHED)})
        if _label(before) == _label(after) and not moved and not anonymous and not other_items:
            unchanged += 1
            continue
        entry = {"id": finding_id, "before": _label(before), "after": _label(after), "items": moved[:50]}
        untested = (before["status"] in _UNTESTED or after["status"] in _UNTESTED
                    or any(items[move["key"]]["status"] in _UNTESTED for move in moved for items in (items_before, items_after)))
        if not same_ground:
            coverage.append(dict(entry, why="the runs are not of the same portal, platform or results version"))
        elif finding_id.startswith("mcp.") and mcp_differs:
            coverage.append(dict(entry, why=mcp_differs))
        elif finding_id in _MCP_WALK and _modes_differ(a, b):
            # The pairing and the static findings are the same question either way; the walk's are not.
            coverage.append(dict(entry, why="one run only listed the MCP server's tools and the other called them"))
        elif finding_id.startswith("mcp.") and not (a.get("mcp") and b.get("mcp")):
            coverage.append(dict(entry, why="a results file has MCP findings and no MCP section"))
        elif finding_id.startswith("mcp.") and finding_id not in _MCP_WHOLE and not (
                a["mcp"]["tools"]["complete"] and b["mcp"]["tools"]["complete"]):
            # A finding over the tools received: with part of a list unread, a pass is not known to be one.
            coverage.append(dict(entry, why="an MCP tool list was not read to its end"))
        elif untested:
            coverage.append(dict(entry, why="one run could not test this"))
        elif finding_id == "access.robots-api" and stopped and not _kept_out_by_robots(a if stopped == "first" else b):
            coverage.append(dict(entry, why="the run that detected no platform judged other API requests"))
        elif finding_id in _OF_TARGET and not _same_page(a, b):
            coverage.append(dict(entry, why="the runs requested different target pages"))
        elif (finding_id in _SAMPLED or finding_id in _MCP_WALK) and not same_sample:
            coverage.append(dict(entry, why="the runs sampled different datasets"))
        elif other_items:
            coverage.append(dict(entry, why="the runs checked different datasets or distributions"))
        elif anonymous:
            if _label(before) == _label(after) and not moved:
                unchanged += 1
                continue
            coverage.append(dict(entry, why="resources without identifiers cannot be matched across runs"))
        else:
            changed.append(entry)
    return {"notes": _coverage(a, b), "changed": changed, "coverage": coverage, "unchanged": unchanged, "tasks": _tasks(a, b, also),
            "declared": _declared(a, b)}


def _spread(row) -> list:
    """The lines under one condition's row. Every label is a fixed word or one `_word` passed."""
    lines = []
    attempts = row["attempts"]
    if len(attempts) > 1 and row["pairs"]:
        each = lambda side: ", ".join(f"{entry[side]} of {entry['pairs']}" for entry in attempts)
        held = [entry for entry in attempts if entry["pairs"]]  # an attempt with nothing in it has no count to be lowest
        span = lambda side: f"{min(entry[side] for entry in held)} to {max(entry[side] for entry in held)}"
        lines.append(f"      per attempt: {each('before')} -> {each('after')} (lowest to highest{'' if len(held) == len(attempts) else ', of the attempts with a pair'}: {span('before')} -> {span('after')})")
        if not row["same_questions"]:
            lines.append("      the attempts do not hold the same questions: a difference between them is partly which "
                         "questions were completed in each")
    elif row["pairs"]:
        lines.append("      per attempt: one attempt in common, so no spread between attempts")
    else:
        lines.append("      per attempt: no pair in common")
    moved = row["moved"]
    lines.append(f"      questions right more often: {moved['up']}; less often: {moved['down']}; as often: {moved['same']}")
    # After the counts over what both completed: the same two runs over all they set out to do.
    lines.append(f"      correct of all {row['scheduled']} trials both runs set out to make, completed or not: "
                 f"{row['before_all']} -> {row['after_all']}")
    names = ["first run", "second run"] + [f"run {n} named with --common-with" for n in range(1, len(row["runs"]) - 1)]
    for name, side in zip(names, row["runs"]):
        listed = lambda counts: f"{sum(counts.values())}" + (
            " (" + ", ".join(f"{label} {count}" for label, count in counts.items()) + ")" if counts else "")
        closed = f"; the condition closed ({side['closed']})" if side["closed"] else ""
        lines.append(f"      {name}, all {side['trials']} trials: cut short or not graded {listed(side['cut'])}; "
                     f"skipped {listed(side['skipped'])}{closed}; {side['tokens']} tokens"
                     f"{' (some estimated)' if side['estimated'] else ''}, {side['tool_calls']} tool calls attempted, "
                     f"{side['model_requests']} {'scripted completions' if side['scripted'] else 'model requests'}")
    return lines


def render(result: dict, clean=str) -> list:
    """Lines to print. `clean` redacts one piece of text from the files (an id, a
    key); the pieces are cleaned one by one so that a key is never read together
    with the status after it as a "name: value" pair."""
    lines = []
    if result["notes"]:
        lines.append("The runs differ in what they covered:")
        lines += [f"  - {note}" for note in result["notes"]]
    else:
        lines.append("The runs cover the same portal, platform and sample, and both are complete.")

    def block(title, entries, with_why):
        lines.append(f"{title}: {len(entries)}")
        for entry in entries:
            why = f" [{entry['why']}]" if with_why else ""
            lines.append(f"  {clean(entry['id'])}: {entry['before']} -> {entry['after']}{why}")
            for item in entry.get("items", []):
                lines.append(f"      {clean(item['key'])}: {item['before']} -> {item['after']}")

    if result.get("declared"):
        # Said apart from the findings: a check can have the same result under either version's schema.
        before, after = result["declared"]
        lines.append(f"The catalogues declare different DCAT-US versions: {before} in the first run, {after} in the second."
                     + (" catalogue.dcat-us-fields was judged by each version's own rules."
                        if before in _VERSIONS and after in _VERSIONS else ""))
    block("Findings that changed", result["changed"], False)
    block("Not comparable (the runs differ in what they covered, or are of different portals)", result["coverage"], True)
    lines.append(f"Findings with the same result in both runs: {result['unchanged']}")
    tasks = result.get("tasks")
    if tasks is not None and not tasks["comparable"]:
        lines.append("Task results are not comparable: the runs differ in " + ", ".join(tasks["why"]) + ".")
    elif tasks is not None:
        lines.append("Task results, correct of the question-and-attempt pairs " + (
            "every run named completed:" if tasks["also"] else "both runs completed:"))
        for row in tasks["conditions"]:
            lines.append(f"  {row['condition']}: {row['before']} of {row['pairs']} -> {row['after']} of {row['pairs']}")
            lines += _spread(row)
        lines += [f"  - {note}" for note in tasks["coverage"]]
        if any(len(row["attempts"]) > 1 and row["pairs"] for row in tasks["conditions"]):
            lines.append("  Counts, not rates. The attempts ask the same questions again: a spread between attempts is never "
                         "a sample of questions.")
    return lines
