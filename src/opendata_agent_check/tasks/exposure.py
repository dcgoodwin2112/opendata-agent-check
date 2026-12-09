"""In how many trials of a task run did the model ask the portal for one path?

    python tools/exposure.py RUN_DIRECTORY /llms.txt     (or: python -m opendata_agent_check.tasks.exposure ...)

Reads the run's requests.jsonl and results.json. A request made during a trial carries its condition and the
trial's ordinal in the log; the path is compared whole, after the query is taken off. Printed per condition:
the trials that asked, of the trials the run made, and how many of those requests the portal answered 200.

A change to a portal that no trial read was available, not used (docs/validation.md).
"""

import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

CONDITIONS = ("alone", "fetch", "fetch-guided", "mcp")
MAX_BYTES = 64 * 1024 * 1024


def count(log_lines, trials, path) -> dict:
    """{condition: {"trials": made, "asked": trials with a request for the path, "requests": n, "ok": answered 200}}.
    Both inputs are files a run wrote, read as untrusted: a line or a field that is not what it should be is skipped."""
    table = {condition: {"trials": 0, "asked": set(), "requests": 0, "ok": 0} for condition in CONDITIONS}
    for trial in trials if isinstance(trials, list) else []:
        if isinstance(trial, dict) and trial.get("condition") in table:
            table[trial["condition"]]["trials"] += 1
    for line in log_lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("purpose") != "task-fetch" or entry.get("condition") not in table:
            continue
        ordinal, url = entry.get("trial"), entry.get("url")
        if type(ordinal) is not int or not isinstance(url, str):
            continue
        try:
            asked = urlsplit(url).path or "/"
        except ValueError:
            continue
        if asked == path:
            row = table[entry["condition"]]
            row["asked"].add(ordinal)
            row["requests"] += 1
            row["ok"] += entry.get("status") == 200
    return {condition: dict(row, asked=len(row["asked"])) for condition, row in table.items()}


def main(argv, say=print) -> int:
    if len(argv) != 2 or not argv[1].startswith("/"):
        say("usage: exposure.py RUN_DIRECTORY /path")
        return 2
    run = Path(argv[0])
    try:
        log, results = run / "requests.jsonl", run / "results.json"
        if log.stat().st_size > MAX_BYTES or results.stat().st_size > MAX_BYTES:
            raise ValueError
        document = json.loads(results.read_text(encoding="utf-8"))
        tasks = document.get("tasks") if isinstance(document, dict) else None
        if not isinstance(tasks, dict):
            raise ValueError
        lines = log.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        say("exposure.py: not a task run's directory (results.json with a tasks record, and requests.jsonl)")
        return 2
    table = count(lines, tasks.get("trials"), argv[1])
    if not any('"trial"' in line for line in lines):
        say("No request in this log says which trial made it: the run was made before the log carried that (0.3.0 or earlier).")
        return 1
    say("Trials that asked the portal for this path, of the trials made:")
    for condition in CONDITIONS:
        row = table[condition]
        if row["trials"]:
            say(f"  {condition}: {row['asked']} of {row['trials']} ({row['requests']} request(s), {row['ok']} answered 200)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
