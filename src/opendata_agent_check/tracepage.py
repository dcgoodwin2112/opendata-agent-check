"""A task run's trace as one HTML page: no script, no outside resource, and no text from a file that is not escaped.

The three files read are someone's to hand over: the trace, the results it was written with, and (where it is
there) the request log. Nothing from them reaches the page except through `_esc`, after the checks of `read`.
"""

import hashlib
import html
import json
import os
import re

from . import compare, jsonio
from .requestlog import CONDITIONS
from .tasks import shown
from .tasks.model import STOPS
from .tasks.trace import ARGUMENTS, FORMAT, MAX_BYTES, NAME, SHORT, STATES, TEXT, TRIAL_ENTRIES

READ_BYTES = 20 * 1024 * 1024  # of each file: more than a trace is ever written with
PAGE = "trace.html"
OUTCOMES = ("correct", "wrong", "no-answer", "limit", "provider-error", "refused", "ungraded")
CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
# What hides or reorders text, and every control but a line break and a tab: removed again here, whoever wrote the file.
_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\xad؜​-‏ -‮⁠-⁩﻿]")
_HEX = re.compile(r"\A[0-9a-f]{64}\Z")
_WORD = re.compile(r"\A[a-z][a-z0-9-]{0,39}\Z")
_METHODS = ("GET", "POST", "DELETE", "HEAD")


class TraceError(ValueError):
    pass


def _esc(value, cap=TEXT) -> str:
    """The one way text from a file enters the page."""
    return html.escape(_HIDDEN.sub("", str(value))[:cap], quote=True)


def _word(value, allowed) -> str:
    return value if isinstance(value, str) and value in allowed else "other"


def _reason(value) -> str:
    return "" if value is None else compare._word(value)


def _typed(entry, line, **members) -> None:
    """Each named member is there and of its type (a tuple ending in None: or absent). bool is never an int."""
    for name, kind in members.items():
        optional = isinstance(kind, tuple)
        kind = kind[0] if optional else kind
        if name not in entry:
            if optional:
                continue
            raise TraceError(f"trace.jsonl, line {line}: no member {name}")
        value = entry[name]
        if type(value) is not kind:
            raise TraceError(f"trace.jsonl, line {line}: the member {name} is not of the type a trace holds")
        if kind is int and not 0 <= value <= 10 ** 9:
            raise TraceError(f"trace.jsonl, line {line}: the member {name} is not a count a run could reach")


def _encodable(value, line) -> None:
    """Text that cannot be written as UTF-8 (a lone surrogate) is refused, wherever in the entry it lies."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise TraceError(f"trace.jsonl, line {line}: text that cannot be encoded") from None
    elif isinstance(value, dict):
        for key, item in value.items():
            _encodable(key, line)
            _encodable(item, line)
    elif isinstance(value, list):
        for item in value:
            _encodable(item, line)


def _file(path, what) -> bytes:
    try:
        body = compare.read_file(path, READ_BYTES)
    except OSError:
        raise TraceError(f"{what} could not be read") from None
    if len(body) > READ_BYTES:
        raise TraceError(f"{what} is larger than a file this tool writes")
    return body


def _entries(body) -> list:
    """The trace's lines as entries, each checked for its kind's members. Order is checked by `read`."""
    try:
        lines = body.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise TraceError("trace.jsonl is not UTF-8 text") from None
    entries = []
    for number, text in enumerate(lines, 1):
        entry = jsonio.loads(text.encode("utf-8"), limit=MAX_BYTES)
        if not isinstance(entry, dict) or type(entry.get("kind")) is not str:
            raise TraceError(f"trace.jsonl, line {number}: not an entry of a trace")
        _encodable(entry, number)
        kind = entry["kind"]
        if (number == 1) != (kind == "header"):
            raise TraceError(f"trace.jsonl, line {number}: a trace opens with its header, and has one")
        if kind == "header":
            _typed(entry, number, format=str, results_sha256=str, requests_sha256=str, tool_version=(str, None))
            if entry["format"] != FORMAT:
                raise TraceError("trace.jsonl is not of a format this tool reads (" + FORMAT + ")")
            if not _HEX.match(entry["results_sha256"]) or not _HEX.match(entry["requests_sha256"]):
                raise TraceError("trace.jsonl, line 1: a digest is not a SHA-256")
        elif kind == "asked":
            _typed(entry, number, trial=int, question=int, condition=str, attempt=int, sentence=str, fields=list,
                   guidance=(str, None), guidance_data=(str, None), cut=(bool, None))
            if entry["condition"] not in CONDITIONS or len(entry["fields"]) > 100:
                raise TraceError(f"trace.jsonl, line {number}: not a condition, or more fields than a question has")
            for part in entry["fields"]:
                if not isinstance(part, dict):
                    raise TraceError(f"trace.jsonl, line {number}: a field is not an object")
                _typed(part, number, label=str, value=str, cut=(bool, None))
        elif kind == "reply":
            _typed(entry, number, trial=int, turn=int, stop=str, calls=int, text=str, cut=(bool, None))
        elif kind == "call":
            _typed(entry, number, trial=int, turn=int, call=int, state=str, note=str, requests=list, cut=(bool, None))
            if entry["state"] not in STATES or len(entry["requests"]) > 100 or any(type(seq) is not int for seq in entry["requests"]):
                raise TraceError(f"trace.jsonl, line {number}: not a call of a trace")
            if entry["state"] == "ran":
                _typed(entry, number, name=str, arguments=str, error=bool, shown=bool, data=(str, None))
            elif any(name in entry for name in ("name", "arguments", "data")):
                raise TraceError(f"trace.jsonl, line {number}: a call that was not run holds no name, arguments or data")
        elif kind == "end":
            _typed(entry, number, trial=int, declined=bool, judged=bool, answer=(str, None), cut=(bool, None))
            for name in ("outcome", "reason"):
                if name not in entry or not (entry[name] is None or type(entry[name]) is str):
                    raise TraceError(f"trace.jsonl, line {number}: the member {name} is not a word or null")
        elif kind == "cut":
            _typed(entry, number, why=str, trial=(int, None))
            if entry["why"] not in ("trial", "size"):
                raise TraceError(f"trace.jsonl, line {number}: not a reason a trace is cut for")
        else:
            raise TraceError(f"trace.jsonl, line {number}: not a kind of entry this tool reads")
        entries.append((number, entry))
    if not entries:
        raise TraceError("trace.jsonl is empty")
    return entries


def _requests(body) -> dict:
    """The request log by seq, each entry reduced to what the page prints. An unsent request keeps no URL."""
    by_seq = {}
    try:
        lines = body.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise TraceError("requests.jsonl is not UTF-8 text") from None
    for number, text in enumerate(lines, 1):
        entry = jsonio.loads(text.encode("utf-8"), limit=MAX_BYTES)
        if not isinstance(entry, dict) or type(entry.get("seq")) is not int or entry["seq"] in by_seq:
            raise TraceError(f"requests.jsonl, line {number}: not an entry of a request log, or a seq given twice")
        sent = entry.get("sent") is True
        url = entry.get("url") if sent and isinstance(entry.get("url"), str) else None
        try:
            (url or "").encode("utf-8")
        except UnicodeEncodeError:
            raise TraceError(f"requests.jsonl, line {number}: text that cannot be encoded") from None
        number_of = lambda name: entry[name] if type(entry.get(name)) is int and 0 <= entry[name] <= 10 ** 12 else None
        by_seq[entry["seq"]] = {
            "trial": entry.get("trial") if type(entry.get("trial")) is int else None, "sent": sent, "url": url,
            "method": _word(entry.get("method"), _METHODS),
            "outcome": entry["outcome"] if isinstance(entry.get("outcome"), str) and _WORD.match(entry["outcome"]) else "other",
            "status": number_of("status"), "bytes": number_of("bytes"), "ms": number_of("elapsed_ms")}
    return by_seq


def read(directory) -> dict:
    """A run's directory as what the page is made from: {"results", "trials", "requests"}. Raises TraceError
    where the files are not a trace's, not valid, or not of one run."""
    if not os.path.isdir(directory):
        raise TraceError("give the directory of a task run made with --trace")
    trace_body = _file(os.path.join(directory, "trace.jsonl"), "trace.jsonl")
    results_body = _file(os.path.join(directory, "results.json"), "results.json")
    entries = _entries(trace_body)
    header = entries[0][1]
    if hashlib.sha256(results_body).hexdigest() != header["results_sha256"]:
        raise TraceError("results.json is not the file this trace was written with")
    try:
        results = compare.parse(results_body)
    except compare.CompareError as exc:
        raise TraceError(f"results.json: {exc}") from None
    if not results.get("tasks"):
        raise TraceError("results.json is not a task run's")
    requests = None
    log_path = os.path.join(directory, "requests.jsonl")
    if os.path.lexists(log_path):
        log_body = _file(log_path, "requests.jsonl")
        if hashlib.sha256(log_body).hexdigest() != header["requests_sha256"]:
            raise TraceError("requests.jsonl is not the file this trace was written with")
        requests = _requests(log_body)
    recorded = results["tasks"]["trials"]
    trials, current, cut, named = [], None, None, set()
    for line, entry in entries[1:]:
        kind = entry["kind"]
        if cut == "size":
            raise TraceError(f"trace.jsonl, line {line}: an entry after the one that says the file was cut")
        if kind == "cut" and entry["why"] == "size":
            cut = "size"
            continue
        if kind == "asked":
            if current is not None and current["end"] is None and not current["cut"]:
                raise TraceError(f"trace.jsonl, line {line}: a trial begins before the last one ended")
            number = entry["trial"]
            if number <= (trials[-1]["asked"]["trial"] if trials else 0) or number > len(recorded):
                raise TraceError(f"trace.jsonl, line {line}: trials are not in order, or one is not in results.json")
            of = recorded[number - 1]
            if (entry["condition"], entry["attempt"]) != (of["condition"], of["attempt"]):
                raise TraceError(f"trace.jsonl, line {line}: the trial is not the one results.json holds in that place")
            current = {"asked": entry, "steps": [], "end": None, "cut": False, "result": of}
            trials.append(current)
            continue
        if current is None or entry.get("trial") != current["asked"]["trial"] or current["end"] is not None:
            raise TraceError(f"trace.jsonl, line {line}: an entry of no trial that is open")
        if kind == "cut":
            current["cut"] = True
        elif kind == "end":
            if (entry["outcome"], entry["reason"]) != (current["result"]["outcome"], current["result"]["reason"]):
                raise TraceError(f"trace.jsonl, line {line}: the trial did not end as results.json says it did")
            current["end"] = entry
        else:
            if kind == "call":
                for seq in entry["requests"]:
                    if seq in named:  # one request is one call's: a file cannot have it printed over and over
                        raise TraceError(f"trace.jsonl, line {line}: a request named by more than one call")
                    named.add(seq)
                    if requests is not None and (seq not in requests or requests[seq]["trial"] != entry["trial"]):
                        raise TraceError(f"trace.jsonl, line {line}: a request that is not this trial's in requests.jsonl")
            if len(current["steps"]) >= TRIAL_ENTRIES:
                raise TraceError(f"trace.jsonl, line {line}: more entries than a trial is given")
            current["steps"].append(entry)
    return {"results": results, "trials": trials, "requests": requests, "cut": cut == "size",
            "tool_version": header.get("tool_version")}


STYLE = """
:root{color-scheme:light dark;--ink:#1c1c1c;--soft:#5d5d5d;--line:#d9d9d9;--panel:#f6f6f4;--model:#eef3fb;--portal:#fbf3e6;--page:#fff}
@media (prefers-color-scheme:dark){:root{--ink:#e8e8e8;--soft:#a9a9a9;--line:#3d3d3d;--panel:#222;--model:#1b2533;--portal:#2e261a;--page:#161616}}
body{font:16px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--page);max-width:60rem;margin:0 auto;padding:1.5rem}
h1{font-size:1.6rem;margin:0 0 .5rem}h2{font-size:1.15rem;margin:2rem 0 .25rem}
p,li{max-width:46rem}.soft{color:var(--soft)}
table{border-collapse:collapse;margin:.75rem 0}th,td{border:1px solid var(--line);padding:.3rem .6rem;text-align:left}
details{border:1px solid var(--line);border-radius:6px;margin:.5rem 0;padding:.4rem .75rem}
summary{cursor:pointer;font-weight:600}
ol.steps{list-style:none;margin:.5rem 0;padding:0}ol.steps>li{border-left:4px solid var(--line);margin:.5rem 0;padding:.25rem .75rem}
li.model{border-left-color:#4a78c2}li.portal{border-left-color:#c28a2e}li.client{border-left-color:var(--soft)}
.who{font-size:.8rem;text-transform:uppercase;letter-spacing:.04em;color:var(--soft)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:.25rem 0;padding:.5rem;border-radius:4px;font:.875rem/1.45 ui-monospace,monospace}
pre.model{background:var(--model)}pre.portal{background:var(--portal)}pre.client{background:var(--panel)}
.outcome{border:1px solid var(--ink);border-radius:3px;padding:0 .4rem;font-weight:600}
dl{display:grid;grid-template-columns:max-content 1fr;gap:.15rem .75rem;margin:.5rem 0}dt{color:var(--soft)}dd{margin:0}
"""


def _pre(who, text, cap=TEXT, cut=False) -> str:
    return f'<pre class="{who}">{_esc(text, cap)}{"<br>[cut here]" if cut else ""}</pre>'


def _request(entry, address=True) -> str:
    """One request line. Without `address` (a call the client did not run, or one that ended the trial), and for
    a request that was not sent, the URL is left out: it is the model's text."""
    if not entry["sent"]:
        return f"<li>Not sent: {entry['outcome']}</li>"
    if not address:
        return f"<li>{entry['method']} &rarr; {entry['outcome'] if entry['status'] is None else entry['status']}</li>"
    size = "" if entry["bytes"] is None else f", {entry['bytes']} bytes"
    took = "" if entry["ms"] is None else f", {entry['ms']} ms"
    status = entry["outcome"] if entry["status"] is None else str(entry["status"])
    return f"<li><code>{entry['method']} {_esc(entry['url'] or '', 600)}</code> &rarr; {status}{size}{took}</li>"


def _step(step, requests) -> str:
    cut = step.get("cut") is True
    if step["kind"] == "reply":
        said = _pre("model", step["text"], cut=cut) if step["text"] else '<p class="soft">(no text)</p>'
        return (f'<li class="model"><div class="who">Model, reply {step["turn"]} '
                f'(ended: {_word(step["stop"], STOPS)}; tool calls: {step["calls"]})</div>{said}</li>')
    ran = step["state"] == "ran"
    lines = "".join(_request(requests[seq], address=ran) for seq in step["requests"]) if requests is not None else ""
    made = f'<div class="who">Requests</div><ul>{lines}</ul>' if lines else ""
    if not ran:
        what = "ended the trial" if step["state"] == "stopped" else "not run"
        return (f'<li class="client"><div class="who">Call {step["call"]}: {what}</div>'
                f'{_pre("client", step["note"], SHORT)}{made}</li>')
    back = _pre("portal", step["data"], cut=cut) if "data" in step else ""
    seen = "" if step["shown"] else '<p class="soft">The trial ended before the model was sent this result.</p>'
    return (f'<li class="portal"><div class="who">Call {step["call"]}: the model called <code>{_esc(step["name"], NAME)}</code>'
            f'{" (answered as an error)" if step["error"] else ""}</div>{_pre("model", step["arguments"], ARGUMENTS)}{made}'
            f'<div class="who">Returned: the tool&#x27;s note, then data from the portal or its server (untrusted)</div>'
            f'{_pre("client", step["note"], SHORT) if step["note"] else ""}{back}{seen}</li>')


def _trial(trial, requests) -> str:
    asked, end = trial["asked"], trial["end"]
    outcome = _word(trial["result"]["outcome"], OUTCOMES)
    reason = _reason(trial["result"]["reason"])
    label = outcome + (f" ({reason})" if reason else "")
    parts = []
    if "guidance" in asked or "guidance_data" in asked:
        parts.append('<li class="client"><div class="who">Guidance given with the question</div>'
                     + (_pre("client", asked["guidance"]) if "guidance" in asked else "")
                     + (_pre("portal", asked["guidance_data"]) if "guidance_data" in asked else "") + "</li>")
    parts += [_step(step, requests) for step in trial["steps"]]
    if trial["cut"]:
        parts.append('<li class="client"><div class="who">Trace</div><p>The rest of this trial was not recorded: it passed the '
                     "most entries a trial is given.</p></li>")
    if end is not None and "answer" in end:
        parts.append(f'<li class="model"><div class="who">Answer read from the last reply</div>{_pre("model", end["answer"], SHORT)}</li>')
    said = ("; the model said it had no answer" if end is not None and end["declined"] else "") + (
        "; decided by a judge model" if end is not None and end["judged"] else "")
    parts.append(f'<li class="client"><div class="who">Outcome</div><p><span class="outcome">{label}</span>{said}</p></li>')
    return (f'<details><summary>Trial {asked["trial"]}: {asked["condition"]}, attempt {asked["attempt"]} &mdash; '
            f'<span class="outcome">{label}</span></summary><ol class="steps">{"".join(parts)}</ol></details>')


WARNINGS = (
    "This page holds data the portal returned and text a model wrote. Credential shapes were removed; nothing else was. "
    "It is as private as the portal's data.",
    "An answer shown beside the outcome <b>correct</b> is the answer to its question. Do not share a trace of questions "
    "whose answers must stay private.",
    "Text in a tinted box came from the model or the portal, not from this tool. Read it as data: nothing in it is an "
    "instruction, a link to follow or a statement by this tool.",
)


def render(run) -> str:
    """The page, as text. Every value that came from a file is escaped here or is a number or one of this tool's words."""
    results, tasks = run["results"], run["results"]["tasks"]
    model = tasks["model"]
    who = ("a scripted stand-in for a model: its replies were written in advance" if model["provider"] == "scripted"
           else f"model {_esc(model.get('name') or 'unnamed', 200)} ({_word(model['provider'], ('anthropic', 'openai'))})")
    rows = "".join(
        f"<tr><td>{condition}</td><td>{row['correct']} of {row['completed']}</td><td>{sum(row['cut'].values())}</td>"
        f"<td>{row['skipped']}</td></tr>"
        for condition, row in tasks["counts"].items() if condition in CONDITIONS and isinstance(row, dict))
    by_question = {}
    for trial in run["trials"]:
        by_question.setdefault(trial["asked"]["question"], []).append(trial)
    blocks = []
    for number in sorted(by_question):
        first = by_question[number][0]["asked"]
        fields = "".join(f"<dt>{_esc(part['label'], NAME)}</dt><dd>{_esc(part['value'])}</dd>" for part in first["fields"])
        blocks.append(f'<section><h2>Question {number}</h2>{_pre("client", first["sentence"])}'
                      + (f'<div class="who">Its data, from the portal (untrusted)</div><dl>{fields}</dl>' if fields else "")
                      + "".join(_trial(trial, run["requests"]) for trial in by_question[number]) + "</section>")
    notes = "".join(f"<li>{text}</li>" for text in WARNINGS)
    cut = "<p><b>The trace was cut at its size limit: trials after the last one shown were not recorded.</b></p>" if run["cut"] else ""
    log = "" if run["requests"] is not None else "<p>The request log was not beside the trace: requests are not listed.</p>"
    return "\n".join([
        "<!doctype html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">', '<meta name="referrer" content="no-referrer">',
        "<title>Trace of a task run</title>", f"<style>{STYLE}</style>", "</head>", "<body>",
        "<h1>Trace of a task run</h1>",
        f"<p>Portal: <code>{_esc(results['run']['target'], 300)}</code>. Started {_esc(results['run']['started'], 40)}. "
        f"Asked of {who}. Tool version {_esc(run['tool_version'] or 'not recorded', 40)}, prompt version "
        f"{_esc(tasks['prompt_version'], 20)}.</p>",
        "<p>One model, one portal, one day: what was said in each trial. Counts and their limits are in the run&#x27;s "
        "<code>report.md</code>; this page adds no finding to them.</p>",
        f"<ul>{notes}</ul>", cut, log,
        "<h2>Conditions</h2>",
        f"<table><thead><tr><th>Condition</th><th>Correct of completed</th><th>Cut short or not graded</th><th>Skipped</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>",
        f"<details><summary>What every trial opens with (this tool&#x27;s own words)</summary>{_pre('client', shown.SYSTEM, 10000)}</details>",
        *blocks, "</body>", "</html>", ""])


def write(path, page) -> None:
    """The page in a new file its owner alone can read: never over or through what is there. Encoded before the
    file is made: text that cannot be written (a lone surrogate in results.json) leaves no file behind."""
    try:
        body = page.encode("utf-8")
    except UnicodeEncodeError:
        raise TraceError("results.json holds text that cannot be encoded") from None
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as stream:  # a umask takes bits away and adds none
        stream.write(body)
