#!/usr/bin/env python3
"""The release check of the task test, on the fixture portals: a model script that makes each condition do
something of its own, and the table of what a run with it came to.

    python tools/tasks_table.py script QUESTIONS_JSON PLATFORM > script.json
    python tools/tasks_table.py table RESULTS_JSON

The script: `alone` declines; `fetch` makes two requests and answers 7; `fetch-guided` makes one and answers
wrongly; `mcp` makes three tool calls and answers 7. A run that mixed two conditions up cannot give the
expected table (`tests/fixtures_expected/tasks-PLATFORM.json`). It shows the plumbing, not a model.
Standard library only: it runs with an installed copy's interpreter.
"""

import json
import sys

QUERY = {"dkan": "/api/1/datastore/query/{}?limit={}", "ckan": "/api/3/action/datastore_search?resource_id={}&limit={}"}
CONDITIONS = ("alone", "fetch", "fetch-guided", "mcp")


def script(questions: dict, platform: str) -> dict:
    trials = {}
    for question in questions["questions"]:
        table = question["inputs"].get("resource")
        if table is None:  # a question over several datasets has no one table: it gets the default, which declines
            continue
        fetch = lambda limit: {"name": "fetch", "arguments": {"url": QUERY[platform].format(table, limit)}}
        trials[question["id"]] = {
            "alone": [{"text": "NO ANSWER"}],
            "fetch": [{"calls": [fetch(1), fetch(2)]}, {"answer": "7"}],
            "fetch-guided": [{"calls": [fetch(1)]}, {"answer": "not the answer"}],
            "mcp": [{"calls": [{"name": "query_rows", "arguments": {"resource": table, "limit": 1}},
                               {"name": "get_schema", "arguments": {"resource": table}},
                               {"name": "sample_rows", "arguments": {"resource": table}}]}, {"answer": "7"}]}
    return {"format": "opendata-agent-check/model-script/1", "default": [{"text": "NO ANSWER"}], "trials": trials}


def table(results: dict) -> dict:
    tasks = results["tasks"]
    # By question: a question's id is made from its template and what it asks about, not from where the portal is.
    rows = {question["id"]: {"template": question["template"]} for question in tasks["questions"]}
    for trial in tasks["trials"]:
        rows[trial["question"]].setdefault(trial["condition"], []).append([trial["outcome"], trial["reason"], trial["tool_calls"]])
    return {"questions": {status: sum(q["status"] == status for q in tasks["questions"]) for status in ("asked", "stale", "ungradable")},
            "conditions": {name: state["available"] for name, state in tasks["conditions"].items()},
            "trials": rows, "skipped": len(tasks["skipped"]), "ended": tasks["ended"],
            "completions": tasks["used"]["completions"], "model_requests_written": tasks["used"]["model_requests_written"],
            "portal_requests": tasks["used"]["portal_requests"], "mcp_calls": tasks["used"]["mcp_calls"],
            "mcp_requests": tasks["used"]["mcp_requests"]}


def main(argv) -> int:
    if len(argv) == 3 and argv[0] == "script" and argv[2] in QUERY:
        json.dump(script(json.load(open(argv[1], encoding="utf-8")), argv[2]), sys.stdout)
        return 0
    if len(argv) == 2 and argv[0] == "table":
        json.dump(table(json.load(open(argv[1], encoding="utf-8"))), sys.stdout, indent=2, sort_keys=True)
        return 0
    print("usage: tasks_table.py script QUESTIONS_JSON dkan|ckan | tasks_table.py table RESULTS_JSON", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
