"""Compare two runs: what changed on the portal, apart from what the runs covered."""

import os

from . import jsonio
from .results import SUPPORTED_SCHEMAS, load_schema, validate
from .run import SAMPLE_FINDINGS

MAX_BYTES = 20 * 1024 * 1024
_UNTESTED = ("refused", "not-tested")
_SAMPLED = frozenset(name for name, _ in SAMPLE_FINDINGS)
# Checks of the page the run was pointed at, not of the portal as a whole.
_OF_TARGET = frozenset({"access.home", "access.api-link", "access.markdown"})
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
    elif a["run"]["target"] != b["run"]["target"]:
        notes.append("the runs requested different target pages")
    if (a.get("platform") or {}).get("name") != (b.get("platform") or {}).get("name"):
        notes.append("the runs detected different platforms")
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


def _tasks(a, b):
    """Two task runs: for each condition, correct of completed over the (question, attempt) pairs that both
    runs completed, or why the two cannot be set side by side. None when neither file is a task run's."""
    first, second = a.get("tasks"), b.get("tasks")
    if not first or not second:
        return None
    why = []
    if a["run"]["origin"] != b["run"]["origin"] or (a.get("platform") or {}).get("name") != (b.get("platform") or {}).get("name"):
        why.append("the portal or its platform")
    why += [name for name, of in _TASK_SETTINGS if of(first) != of(second)]
    # A name is written for a reader and may be cut short; a script has none. Without the digest that says
    # which model or script it was, two runs are not known to have asked the same one.
    if not all(who is None or who["id"] for run in (first, second) for who in (run["model"], run["judge"])):
        why.append("a model that results do not identify")
    if why:
        return {"comparable": False, "why": why, "conditions": [], "coverage": []}
    coverage, rows = [], []
    asked = [{q["id"]: q["fingerprint"] for q in run["questions"] if q["status"] == "asked" and q["id"]} for run in (first, second)]
    common = {name for name in asked[0] if name in asked[1] and asked[0][name] == asked[1][name]}
    # Counted over every question either file records, whatever became of it in each.
    apart = len({q["id"] for run in (first, second) for q in run["questions"]} - common)
    if apart:
        coverage.append(f"{apart} question(s) were asked in one run only, or had another answer in each "
                        "(stale, ungradable, absent or changed): they are left out")
    if first["limits"]["attempts"] != second["limits"]["attempts"]:
        coverage.append("the runs made different numbers of attempts: only the attempts both made are counted")
    unnamed = any(run["profile"] and not run["profile"]["sha256"] for run in (first, second))
    mcp_differs = _mcp_difference(a, b) or (
        "an MCP profile is not identified in the results: the profiles are not known to be the same" if unnamed else
        None if first["profile"] == second["profile"] else "the runs used different MCP profiles")
    for condition in sorted(set(first["conditions"]) | set(second["conditions"])):
        states = [run["conditions"].get(condition) for run in (first, second)]
        if not all(state and state["available"] for state in states):
            if any(state and state["available"] for state in states):
                coverage.append(f"{condition}: available in one run only")
            continue
        if condition == "mcp" and mcp_differs:
            coverage.append(f"mcp: {mcp_differs}")
            continue
        if condition == "fetch-guided" and first["guidance_requested"] != second["guidance_requested"]:
            coverage.append("fetch-guided: the runs asked for different guidance")
            continue
        done = [{(t["question"], t["attempt"]): t["outcome"] == "correct" for t in run["trials"]
                 if t["condition"] == condition and t["outcome"] in _COMPLETED and t["question"] in common} for run in (first, second)]
        both = set(done[0]) & set(done[1])
        left = len(set(done[0]) | set(done[1])) - len(both)
        if left:
            coverage.append(f"{condition}: {left} question-and-attempt pair(s) were completed in one run only")
        rows.append({"condition": condition, "pairs": len(both), "before": sum(done[0][pair] for pair in both),
                     "after": sum(done[1][pair] for pair in both)})
    return {"comparable": True, "why": [], "conditions": rows, "coverage": coverage}


def compare(a: dict, b: dict) -> dict:
    """Findings whose result changed, separated from differences in coverage."""
    same_sample = _sample(a) == _sample(b)
    # 0.4 is 0.3 with a member for task runs: a check's findings mean the same in both.
    findings_of = lambda run: "0.3" if run["schema_version"] == "0.4" else run["schema_version"]
    same_ground = (findings_of(a) == findings_of(b) and a["run"]["origin"] == b["run"]["origin"]
                   and (a.get("platform") or {}).get("name") == (b.get("platform") or {}).get("name"))
    mcp_differs = _mcp_difference(a, b)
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
        elif finding_id in _OF_TARGET and a["run"]["target"] != b["run"]["target"]:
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
    return {"notes": _coverage(a, b), "changed": changed, "coverage": coverage, "unchanged": unchanged, "tasks": _tasks(a, b)}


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

    block("Findings that changed", result["changed"], False)
    block("Not comparable (the runs differ in what they covered, or are of different portals)", result["coverage"], True)
    lines.append(f"Findings with the same result in both runs: {result['unchanged']}")
    tasks = result.get("tasks")
    if tasks is not None and not tasks["comparable"]:
        lines.append("Task results are not comparable: the runs differ in " + ", ".join(tasks["why"]) + ".")
    elif tasks is not None:
        lines.append("Task results, correct of the question-and-attempt pairs both runs completed:")
        lines += [f"  {row['condition']}: {row['before']} of {row['pairs']} -> {row['after']} of {row['pairs']}"
                  for row in tasks["conditions"]]
        lines += [f"  - {note}" for note in tasks["coverage"]]
    return lines
