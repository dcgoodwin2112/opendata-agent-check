"""One trial: a model is asked one question under one condition, and its answer is graded.

The model proposes; the client disposes. A tool is run only from the trial's own
table, every limit is counted here, and the expected answer is not in this
module's hands until the last reply has been read.
"""

import json
from dataclasses import dataclass

from . import grader, shown
from .model import Call, ProviderError


@dataclass(frozen=True)
class Limits:
    turns: int = 12  # model replies in one trial
    tool_calls: int = 8
    max_tokens: int = 4096  # of one reply
    data_chars: int = shown.TRIAL_MAX


@dataclass
class Trial:
    """What happened, in counts and fixed words. No text of any kind."""

    question: str
    condition: str
    attempt: int = 1
    outcome: str = None  # correct, wrong, no-answer | limit, provider-error, refused, ungraded
    reason: str = None  # which limit, which error category
    declined: bool = False  # the model said it had no answer
    turns: int = 0
    tool_calls: int = 0
    requests: int = 0  # written to the provider
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_estimated: int = 0  # for requests whose usage the provider did not report
    usage_estimated: bool = False  # a reply came without usable usage
    terminal: bool = False  # the path to the provider closed for good during this trial
    judged: bool = False  # a judge's verdict decided the outcome
    judge_requests: int = 0
    judge_tokens_in: int = 0
    judge_tokens_out: int = 0
    judge_tokens_estimated: int = 0
    run_stop: str = None  # why the run cannot go on, where a judge's request showed that


@dataclass(frozen=True)
class Result:
    """What a tool gave back, as one of three things.

    `refusal`: the client's own words for a call it did not run. Nothing was
    requested, and the call is not sent back to the model.
    `note` and `data`: a call that ran. The note is the client's own words about
    what happened; the data, where there is any, is what came back, untrusted.
    `stop`: the trial ends, ("limit", which) or ("refused", why)."""

    note: str = ""
    data: str = None
    error: bool = False
    refusal: str = None
    stop: tuple = None


class Tools:
    """A trial's tool table. The base has none: the condition `alone`."""

    def definitions(self) -> list:
        return []

    def run(self, name, arguments, until) -> Result:
        raise KeyError(name)


class _Gate:
    """Each request reserved before it is made and settled when it is over."""

    def __init__(self, budget, estimate, trial, role=""):
        self.budget, self.estimate, self.trial, self.role = budget, estimate, trial, role  # role: "" or "judge_"

    def _add(self, name, amount) -> None:
        setattr(self.trial, self.role + name, getattr(self.trial, self.role + name) + amount)

    def before(self) -> bool:
        return self.budget.reserve(self.estimate)

    def after(self, sent, usage) -> None:
        if not sent:
            self.budget.release(self.estimate)
            return
        self._add("requests", 1)
        self.budget.settle(self.estimate, usage)
        if usage is None:
            self._add("tokens_estimated", self.estimate)
            self.trial.usage_estimated = True  # whether or not a reply came of it
        else:
            self._add("tokens_in", usage[0])
            self._add("tokens_out", usage[1])


def _size(history, definitions) -> int:
    """Characters of one request, near enough: what the estimate is made from."""
    size = len(shown.SYSTEM) + len(json.dumps(definitions))
    for message in history:
        size += len(message.get("text") or "")
        size += sum(len(call.name) + len(json.dumps(call.arguments)) + 16 for call in message.get("calls", ()))
    return size


def solve(model, question, key, condition, tools, budget, limits, redactor, attempt=1, guidance=None, judge=None,
          trace=None) -> Trial:
    """`trace`, where one is kept (`tasks.trace.Trace`), is told what was said; it changes nothing here."""
    trial = Trial(question.id, condition, attempt)

    def end(outcome, reason=None):
        trial.outcome, trial.reason = outcome, reason
        return trial

    model.trial(question.ask_id, condition, attempt)
    text, shown_chars = shown.question(question.asked(), redactor, guidance)
    history = [{"role": "user", "text": text}]
    definitions = tools.definitions()
    names = {definition["name"] for definition in definitions}
    issued, pending = 0, []  # pending: the trace's entries for results the model has not yet been sent
    if shown_chars > limits.data_chars:
        return end("limit", "data")  # the question alone is more than a trial may show
    while True:
        if trial.turns >= limits.turns:
            return end("limit", "turns")
        gate = _Gate(budget, _size(history, definitions) // 3 + limits.max_tokens, trial)
        written = trial.requests
        try:
            reply = model.complete(shown.SYSTEM, history, definitions, limits.max_tokens, gate=gate, until=budget.until)
        except ProviderError as error:
            if trace is not None and trial.requests > written:
                trace.shown(pending)  # the request that carried them was written, whatever came of it
            trial.terminal = error.terminal
            if error.category != "budget":
                return end("provider-error", error.category)
            if error.reason == "retry-wait":
                # A wait the path would not make inside one request: the provider's pace, not a cap. Capacity remains.
                return end("provider-error", "rate-limit")
            # Why nothing was sent is carried, not guessed: the caller's own gate, the run's time, a cap of the path.
            return end("limit", budget.why if error.reason == "gate" else "time" if error.reason == "time" else "model-requests")
        trial.turns += 1
        if trace is not None:
            trace.shown(pending)  # the request that carried them was written
            trace.reply(trial.turns, reply)
        pending = []
        if reply.stop == "length":
            return end("limit", "output-tokens")  # cut short: "ANSWER: 7" may have been on its way to "70"
        if not reply.calls:
            break
        if trial.turns >= limits.turns:
            return end("limit", "turns")  # no turn is left to read what these calls would return
        calls, results, refused = [], [], []
        for call in reply.calls:
            if trial.tool_calls >= limits.tool_calls or budget.expired():
                stop = ("limit", "tool-calls" if trial.tool_calls >= limits.tool_calls else "time")
                if trace is not None:
                    trace.not_run(trial.turns, issued + 1, "stopped", stop)
                return end(*stop)
            trial.tool_calls += 1
            issued += 1
            since = trace.mark() if trace is not None else None
            call_id = f"c{issued}"  # the client's own: two calls never share one, and none is a provider's text
            if call.name not in names:
                given = Result(refusal=shown.NO_SUCH_TOOL)
            elif not isinstance(call.arguments, dict):
                given = Result(refusal=shown.BAD_ARGUMENTS)
            else:
                given = tools.run(call.name, call.arguments, budget.until)
                if given.stop is not None:
                    if trace is not None:
                        trace.not_run(trial.turns, issued, "stopped", given.stop, since)
                    return end(*given.stop)
            if given.refusal is not None:
                if trace is not None:
                    trace.not_run(trial.turns, issued, "refused", given.refusal, since)
                # A call the client would not run is not sent back at all: its name and arguments are the
                # model's own text, and can hold portal text copied out of a data field. The client says so.
                refused.append(given.refusal)
                continue
            if trace is not None:
                pending.append(trace.ran(trial.turns, issued, call, given, since))
            message, count = shown.result(call.name, given.note, given.data, redactor)
            shown_chars += count
            if shown_chars > limits.data_chars:
                return end("limit", "data")
            calls.append(Call(call_id, call.name, call.arguments))
            results.append({"role": "tool", "id": call_id, "text": message, "error": bool(given.error)})
        # Nor is the model's own prose on this turn sent back, for the same reason.
        if calls:
            history.append({"role": "assistant", "text": "", "calls": calls})
            history += results
        if refused:
            history.append({"role": "user", "text": shown.refusals(refused)})
    if reply.stop != "end":
        return end("no-answer")  # stopped some other way (filtered, refused): what it holds is not read as an answer
    kind, answer = grader.read(reply.text)
    if kind != "answer":
        trial.declined = kind == "declined"
        return end("no-answer")
    if trace is not None:
        trace.answer(answer)
    outcome = grader.grade(key, answer)  # the first use of the key
    if outcome != "ungraded":
        return end(outcome)
    if judge is None:
        return end("ungraded", "no-judge")
    verdict = judge.verdict(question, key, answer, budget, redactor,
                            lambda estimate: _Gate(budget, estimate, trial, "judge_"), attempt)
    trial.judged = verdict.outcome != "ungraded"
    trial.terminal, trial.run_stop = trial.terminal or verdict.terminal, verdict.run_stop
    return end(verdict.outcome, verdict.reason)
