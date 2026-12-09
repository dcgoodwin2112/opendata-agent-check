"""A task run as it is written: counts, fixed words, identifiers and versions. No answer, no prompt, and
nothing a model, a judge, a portal or a server wrote."""

import hashlib
import re
from dataclasses import asdict
from itertools import combinations
from urllib.parse import urlsplit

from .. import __version__
from . import judge as judging, shown

COMPLETED = ("correct", "wrong", "no-answer")  # a trial that ran to an outcome a grader gave
_WORD = re.compile(r"[A-Za-z0-9:._\-]{1,64}\Z")
_TRIAL = ("question", "condition", "attempt", "outcome", "reason", "declined", "judged", "turns", "tool_calls", "requests",
          "tokens_in", "tokens_out", "tokens_estimated", "usage_estimated", "judge_requests", "judge_tokens_in", "judge_tokens_out",
          "judge_tokens_estimated")


def word(value):
    """A fixed word of this tool's, or nothing: what is written is never free text."""
    return value if isinstance(value, str) and _WORD.match(value) else None


_PLAIN_PATHS = ("", "/", "/v1", "/v1/")  # an address path that names an API and nothing else


def identity(provider, name, base_url=None, script=None):
    """What two runs must share to have asked the same model: the provider, the whole name, and the address
    where the operator gave one; for a script, the file itself. A digest: a name cut short for display is
    not what is compared. None where the address has a path of its own: a path can hold an access code,
    and a digest over it would let a reader of the results test guesses at one. Such runs are not compared."""
    if script is not None:
        parts = [b"script", bytes(script)]
    else:
        address = urlsplit(base_url) if base_url is not None else None
        if address is not None and address.path not in _PLAIN_PATHS:
            return None
        parts = [str(provider).encode(), str(name).encode(),
                 b"" if address is None else f"{address.scheme}://{address.netloc}{address.path.rstrip('/')}".lower().encode()]
    return hashlib.sha256(b"\0".join(parts)).hexdigest()


def counts(result) -> dict:
    """Per available condition. A trial that was cut or skipped has its own column and is never a wrong answer."""
    table = {}
    for condition, state in result.conditions.items():
        if not state["available"]:
            continue  # it did not run: it is not counted anywhere as having failed
        trials = [trial for trial in result.trials if trial.condition == condition]
        cut = {}
        for trial in trials:
            if trial.outcome not in COMPLETED and trial.outcome != "ungraded":  # not graded is not cut short: it ran
                name = f"{word(trial.outcome) or 'other'}.{word(trial.reason) or 'none'}"
                cut[name] = cut.get(name, 0) + 1
        table[condition] = {
            "completed": sum(trial.outcome in COMPLETED for trial in trials),
            "correct": sum(trial.outcome == "correct" for trial in trials),
            "wrong": sum(trial.outcome == "wrong" for trial in trials),
            "no_answer": sum(trial.outcome == "no-answer" for trial in trials),
            "judged": sum(trial.judged for trial in trials),
            "ungraded": sum(trial.outcome == "ungraded" for trial in trials), "cut": cut, "skipped": sum(skipped.condition == condition for skipped in result.skipped)}
    return table


def pairs(result) -> list:
    """For each two available conditions: the (question, attempt) pairs completed in both, and how many of
    those each got right. A comparison between conditions is over these and nothing else."""
    done = {}
    for trial in result.trials:
        if trial.outcome in COMPLETED:
            done.setdefault(trial.condition, {})[(trial.question, trial.attempt)] = trial.outcome == "correct"
    available = [condition for condition, state in result.conditions.items() if state["available"]]
    table = []
    for first, second in combinations(available, 2):
        both = sorted(set(done.get(first, {})) & set(done.get(second, {})))
        table.append({"a": first, "b": second, "both": len(both),
                      "a_correct": sum(done[first][pair] for pair in both),
                      "b_correct": sum(done[second][pair] for pair in both)})
    return table


def section(result, *, model, options, questions_sha256, redactor, judge=None, hosted=None, local=False, profile=None,
            model_id=None, judge_id=None, model_limits=None) -> dict:
    """The `tasks` member of results. `hosted` is "provider" (its own address) or "operator" (a base URL
    the operator gave); a scripted model has neither."""
    scripted = model.provider == "scripted"
    used = dict(result.used)
    if scripted:
        # A script answers without a provider: its turns are completions, and no request was written anywhere.
        used["completions"], used["model_requests_written"] = used.get("model_requests_written", 0), None
    else:
        used["completions"] = None
    conditions = {}
    for condition in options.conditions:
        state = result.conditions.get(condition)  # a run that ended before setup decided none of them
        conditions[condition] = {"available": None, "reason": None, "closed": None} if state is None else {
            "available": bool(state["available"]), "reason": word(state["reason"]), "closed": word(state["closed"])}
    return {
        "model": {"provider": word(model.provider), "name": "scripted" if scripted else redactor.text(str(model.name), limit=100),
                  "id": word(model_id), "hosted": None if scripted else word(hosted), "local": bool(local),
                  "retries": int(getattr(model, "retries", 0)), "sampling": "not set", "max_tokens": options.trial.max_tokens},
        "judge": None if judge is None else {"name": "scripted" if judge.provider == "scripted" else
                                             redactor.text(str(judge.name), limit=100),
                                             "id": word(judge_id), "version": judging.JUDGE_VERSION, "max_tokens": judging.MAX_TOKENS},
        "prompt_version": shown.PROMPT_VERSION, "tool_version": __version__,
        "questions_file": {"sha256": word(questions_sha256), "questions": len(result.questions)},
        # A profile's name and version are plain words by its format; one the redactor would change is not written.
        "profile": None if profile is None else {
            **{name: profile[name] if word(profile[name]) and redactor.text(profile[name]) == profile[name] else "other"
               for name in ("name", "version")}, "sha256": word(profile["sha256"])},  # None where a word was withheld
        "guidance_requested": word(options.guidance), "guidance": word(result.guidance),
        "limits": {"turns": options.trial.turns, "tool_calls": options.trial.tool_calls, "data_chars": options.trial.data_chars,
                   "run_tokens": options.max_tokens, "run_seconds": options.max_seconds, "attempts": options.attempts,
                   # The model path's own caps: every request charged to it, and one request's time. None for a script.
                   "model_requests": None if model_limits is None else model_limits.max_requests,
                   "model_call_seconds": None if model_limits is None else model_limits.call_seconds},
        "bounds": dict(result.bounds), "used": used,
        "conditions": conditions,
        "questions": [{"id": word(a.question), "template": word(a.template), "status": word(a.status), "reason": word(a.reason),
                       "fingerprint": word(a.fingerprint)} for a in result.questions],
        "trials": [{name: (word(value) if isinstance(value, str) else value) for name, value in asdict(trial).items()
                    if name in _TRIAL} for trial in result.trials],
        "skipped": [{"question": word(s.question), "condition": word(s.condition), "attempt": s.attempt, "reason": word(s.reason)}
                    for s in result.skipped],
        "ended": word(result.ended),
        "counts": counts(result), "pairs": pairs(result),
    }


def incomplete(tasks, origins=None) -> list:
    """Why the run is not all that was asked for, in this tool's words; empty when it is."""
    why = []
    if tasks["ended"] is not None:
        why.append(f"the run ended early ({tasks['ended']})")
    if tasks["ended"] is not None and not tasks["trials"]:
        why.append("no question was put to a model")  # whatever status admission gave them
    if tasks["skipped"]:
        why.append(f"{len(tasks['skipped'])} scheduled trial(s) were not run")
    missing = [name for name, state in tasks["conditions"].items() if state["available"] is not True]
    if missing:
        why.append("not every condition asked for could run (" + ", ".join(missing) + ")")
    unasked = sum(question["status"] != "asked" for question in tasks["questions"])
    if unasked:
        why.append(f"{unasked} question(s) of the file were not asked")
    if any(state["stopped"] for state in (origins or {}).values()):
        why.append("an origin stopped answering this client, or was stopped")
    return why


def complete(tasks, origins=None) -> bool:
    """Everything asked for was done: every question of the file asked, in every condition asked for,
    every scheduled trial run, and no origin stopped."""
    return not incomplete(tasks, origins)


def _of(correct, completed) -> str:
    return f"{correct} of {completed}"  # never a bare percentage


def report(document, cell) -> list:
    """The body of report.md for a task run. `cell` renders untrusted text as a code span."""
    tasks, run = document["tasks"], document["run"]
    model, limits, used, bounds = tasks["model"], tasks["limits"], tasks["used"], tasks["bounds"]
    asked = [question for question in tasks["questions"] if question["status"] == "asked"]
    judged = sum(row["judged"] for row in tasks["counts"].values())
    scripted = model["provider"] == "scripted"
    address = "the provider's own address" if model["hosted"] == "provider" else "an address the operator gave"
    guide = "portal's own API description" if tasks["guidance"] == "portal" else "tool's own note on the platform's API"
    who = ("a **scripted** stand-in for a model (its replies were written in advance: this run shows the plumbing, not a model)"
           if scripted else f"model {cell(model['name'])} ({model['provider']}, "
           f"{address}"
           f"{', local' if model['local'] else ''}; sampling settings not set; at most {model['max_tokens']} tokens a reply)")
    lines = [
        "# opendata-agent-check task report",
        "",
        "## What this run was, and its limits",
        "",
        f"- One portal, one model, one day. Target: {cell(run['target'])}. Started {run['started']}, finished {run['finished']} (UTC). "
        f"Tool version {document['tool']['version']}, prompt version {tasks['prompt_version']}.",
        f"- Asked of {who}.",
        f"- Questions: {len(asked)} asked of {len(tasks['questions'])} in the file (sha256 {cell(tasks['questions_file']['sha256'])}), "
        f"{limits['attempts']} attempt(s) each, in every condition below.",
        "- **These counts describe this model on this portal with these questions.** They are not a score of the portal, "
        "and not a statement about agents or models in general. Results from different models, prompts or question files "
        "are not comparable.",
        "- Answers were scored by exact match: text after trimming, case folding and unquoting, numbers as exact decimals within the "
        "tolerance the question states. " + (
            f"{judged} outcome(s) were decided by a judge model ({cell(tasks['judge']['name'])}, judge prompt version "
            f"{tasks['judge']['version']}, at most {tasks['judge']['max_tokens']} tokens a verdict), for answers no rule can score. "
            "A judge can be talked round by the answer it grades; judged outcomes are counted in their own column."
            if tasks["judge"] else "No judge model was used."),
        "- A trial that was cut short (a limit, a refusal, a provider error), not graded or skipped is counted as that, "
        "never as a wrong answer.",
    ]
    if "mcp" in tasks["conditions"]:
        lines.append("- Through MCP a model could use only the tools the paired profile approves, and no row filter. The MCP "
                     "request count is this client's side only: what the server asked of the portal behind its interface "
                     "was not observed.")
    lines += [
        "- The provider wire formats are checked against a local fake; against a real provider only by a run like this one.",
        "- A question's fingerprint in `results.json` lets a reader test a guess at its answer. Do not share results "
        "from hand-written questions whose answers must stay private.",
    ]
    why = incomplete(tasks, document["origins"])
    if why:
        lines.append("- **The run is incomplete:** " + "; ".join(why) + ". Trials that were scheduled and not run are counted "
                     "as skipped; a run that ended before its first trial scheduled none.")
    lines += ["", "## Conditions", "", "| Condition | Correct of completed | Wrong | No answer | Judged | Not graded | Cut short | Skipped |",
              "|---|---|---|---|---|---|---|---|"]
    for condition, state in tasks["conditions"].items():
        row = tasks["counts"].get(condition)
        if row is None:
            why = "not reached" if state["available"] is None else f"unavailable ({state['reason']})"
            lines.append(f"| {condition} | {why} | | | | | | |")
            continue
        cut = ", ".join(f"{count} {name}" for name, count in sorted(row["cut"].items())) or "0"
        closed = f" (closed: {state['closed']})" if state["closed"] else ""
        lines.append(f"| {condition}{closed} | {_of(row['correct'], row['completed'])} | {row['wrong']} | {row['no_answer']} | "
                     f"{row['judged']} | {row['ungraded']} | {cut} | {row['skipped']} |")
    if tasks["guidance"]:
        lines += ["", f"`fetch-guided` was given the {guide}."]
    if tasks["pairs"]:
        lines += ["", "## Conditions side by side", "",
                  "Over the question-and-attempt pairs that both conditions completed, and no others.", "",
                  "| A | B | Pairs completed in both | A correct | B correct |", "|---|---|---|---|---|"]
        lines += [f"| {pair['a']} | {pair['b']} | {pair['both']} | {_of(pair['a_correct'], pair['both'])} | "
                  f"{_of(pair['b_correct'], pair['both'])} |" for pair in tasks["pairs"]]
    unasked = [question for question in tasks["questions"] if question["status"] != "asked"]
    if unasked:
        lines += ["", "## Questions not asked", "", "| Question | Template | Why |", "|---|---|---|"]
        lines += [f"| {cell(question['id'])} | {cell(question['template'])} | {question['status']}"
                  f"{' (' + question['reason'] + ')' if question['reason'] else ''} |" for question in unasked]
    requests = (f"{used['completions']} scripted completions (no request was written to any provider)" if scripted else
                f"{used['model_requests_written']} written, {used['model_requests_charged']} charged to the cap")
    lines += ["", "## What was used", "", "| | Used | Bound |", "|---|---|---|",
              f"| Trials | {len(tasks['trials'])} | {bounds['trials']} |",
              f"| Model requests | {requests} | {bounds['model_requests']} |",
              f"| Tokens recorded (the allowance can be passed by one request's excess) | {used['tokens_recorded']} | {bounds['tokens_allowance']} |",
              f"| Portal requests | {used['portal_requests']} | {bounds['portal_requests']} |",
              f"| MCP calls | {used['mcp_calls']} | {bounds['mcp_calls']} |",
              f"| MCP requests | {used['mcp_requests']} | {bounds['mcp_requests']} |",
              "", "Every request, sent or blocked, is in `requests.jsonl`.", ""]
    return lines
