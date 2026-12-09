"""In how many trials of a task run did the model ask the portal for one path?

    python tools/exposure.py RUN_DIRECTORY /llms.txt     (or: python -m opendata_agent_check.tasks.exposure ...)

Reads the run's requests.jsonl and results.json. A request made during a trial carries its condition and the
trial's ordinal in the log; the path is compared whole, after the query is taken off. Printed per condition:
the trials that asked, of the trials the run made, and how many of those requests the portal answered 200.

A change to a portal that no trial read was available, not used (docs/validation.md).
"""

import io
import os
import sys
from urllib.parse import urlsplit

from .. import compare, jsonio

CONDITIONS = ("alone", "fetch", "fetch-guided", "mcp")
MAX_BYTES = 64 * 1024 * 1024


def count(log_lines, trials, path) -> dict:
    """{condition: {"trials": made, "asked": trials with a request for the path that was sent, "requests": sent,
    "ok": answered 200, "unsent": requests for it that this client did not send}}.
    Both inputs are files a run wrote, read as untrusted: a line or a field that is not what it should be is skipped."""
    table = {condition: {"trials": 0, "asked": set(), "requests": 0, "ok": 0, "unsent": 0} for condition in CONDITIONS}

    def row_of(record):
        name = record.get("condition") if isinstance(record, dict) else None
        return table.get(name) if isinstance(name, str) else None

    trials = trials if isinstance(trials, list) else []
    for trial in trials:
        if row_of(trial) is not None:
            row_of(trial)["trials"] += 1
    for entry in _fetches(log_lines):
        row = row_of(entry)
        if row is None:
            continue
        ordinal, url = entry.get("trial"), entry.get("url")
        # The ordinal is a trial's place in the record, from 1: a line that names a trial the record does not
        # hold, or one of another condition, is not this run's.
        if type(ordinal) is not int or not isinstance(url, str) or not 1 <= ordinal <= len(trials) or row_of(trials[ordinal - 1]) is not row:
            continue
        try:
            asked = urlsplit(url).path or "/"
        except ValueError:
            continue
        if asked != path:
            continue
        if entry.get("sent") is not True:
            row["unsent"] += 1  # this client stopped it (robots.txt, the budget, a stopped portal): the portal was not asked
        else:
            row["asked"].add(ordinal)
            row["requests"] += 1
            row["ok"] += entry.get("status") == 200
    return {condition: dict(row, asked=len(row["asked"])) for condition, row in table.items()}


def _fetches(log_lines):
    """The log's lines that record a model's fetch, one at a time. Only a line that holds the purpose's own word is
    parsed, and none is kept: a log is as long as its run, and most of it is other requests. Never raises on what a
    file holds."""
    for line in log_lines:
        line = line.encode("utf-8", "replace") if isinstance(line, str) else line
        if b"task-fetch" in line:
            entry = jsonio.loads(line, limit=1024 * 1024)
            if isinstance(entry, dict) and entry.get("purpose") == "task-fetch":
                yield entry


def main(argv, say=print) -> int:
    if len(argv) != 2 or not argv[1].startswith("/"):
        say("usage: exposure.py RUN_DIRECTORY /path")
        return 2
    try:
        # Both are read without waiting on a pipe, and no further than a limit; the results are held to their schema.
        tasks = compare.load(os.path.join(argv[0], "results.json")).get("tasks")
        if not tasks:
            raise ValueError("not a task run")
        body = compare.read_file(os.path.join(argv[0], "requests.jsonl"), MAX_BYTES)
        if len(body) > MAX_BYTES:
            raise ValueError("too long")
        if not body.strip():
            raise ValueError("empty")  # no run asks nothing of its portal; a pipe under the name reads as empty
        lines = lambda: io.BytesIO(body)  # read a line at a time, as often as asked: the lines are not all held at once
    except (OSError, ValueError):  # compare.CompareError is a ValueError
        say("exposure.py: not a task run's directory (results.json with a tasks record, and requests.jsonl)")
        return 2
    table = count(lines(), tasks["trials"], argv[1])
    # A model's fetch with no mark on it was logged before the log carried one. A run whose models fetched nothing
    # has no such line, and is counted: nothing was asked for.
    if any("trial" not in entry for entry in _fetches(lines())):
        say("A model's request in this log does not say which trial made it: the run was made before the log carried that.")
        return 1
    say("Trials that asked the portal for this path, of the trials made:")
    for condition in CONDITIONS:
        row = table[condition]
        if row["trials"]:
            unsent = f"; {row['unsent']} more not sent: stopped by this tool, or no connection was made" if row["unsent"] else ""
            say(f"  {condition}: {row['asked']} of {row['trials']} ({row['requests']} request(s), {row['ok']} answered 200{unsent})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
