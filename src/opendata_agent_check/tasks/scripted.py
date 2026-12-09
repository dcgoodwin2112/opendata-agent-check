"""A model that needs no provider: it replies from a script. The release gate, a dry run and the
wheel check use it. It makes no request, reads no clock and holds no key."""

import re

from .. import jsonio
from .model import CATEGORIES, STOPS, Call, Model, ProviderError, Reply

FORMAT = "opendata-agent-check/model-script/1"
MAX_BYTES = 1024 * 1024
MAX_STEPS = 50
MAX_TRIALS = 2000
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_STEP_KEYS = {"answer", "text", "calls", "error", "usage", "stop"}


class ScriptError(ValueError):
    """A script this tool will not run. The message holds nothing from the file."""


def _steps(value) -> tuple:
    if not isinstance(value, list) or len(value) > MAX_STEPS:
        raise ScriptError(f"steps are a list of at most {MAX_STEPS}")
    for step in value:
        if not isinstance(step, dict) or not set(step) <= _STEP_KEYS or len(set(step) & {"answer", "text", "calls", "error"}) != 1:
            raise ScriptError("a step is one of answer, text, calls or error, with optional usage and stop")
        for name in ("answer", "text"):
            if name in step and not (isinstance(step[name], str) and len(step[name]) <= 10_000):
                raise ScriptError("a step's answer or text is a string of at most 10,000 characters")
        if "error" in step and step["error"] not in CATEGORIES:
            raise ScriptError("a step's error is one of the provider error categories")
        if "stop" in step and step["stop"] not in STOPS:
            raise ScriptError("a step's stop is one of " + ", ".join(STOPS))
        if "calls" in step:
            calls = step["calls"]
            if not isinstance(calls, list) or not 0 < len(calls) <= 16 or not all(
                    isinstance(call, dict) and set(call) <= {"name", "arguments"} and isinstance(call.get("name"), str)
                    and _NAME.match(call["name"]) for call in calls):
                raise ScriptError("a step's calls are 1 to 16 objects with a tool name and arguments")
        usage = step.get("usage")
        if usage is not None and not (isinstance(usage, list) and len(usage) == 2 and all(
                isinstance(count, int) and not isinstance(count, bool) and 0 <= count < 10 ** 9 for count in usage)):
            raise ScriptError("a step's usage is two counts, or null")
    return tuple(value)


class Scripted(Model):
    provider = "scripted"

    def __init__(self, default=(), trials=None, name="script"):
        self.name = name
        self._default, self._trials = tuple(default), dict(trials or {})
        self._left = []

    @classmethod
    def load(cls, data: bytes, name="script") -> "Scripted":
        document = jsonio.loads(data, limit=MAX_BYTES)
        if not isinstance(document, dict) or document.get("format") != FORMAT or not set(document) <= {
                "format", "default", "trials", "notes"}:
            raise ScriptError("not a model script of format " + FORMAT)
        trials, listed = {}, document.get("trials", {})
        if not isinstance(listed, dict) or len(listed) > MAX_TRIALS:
            raise ScriptError("trials are an object keyed by question id")
        for ask_id, conditions in listed.items():
            if not isinstance(conditions, dict):
                raise ScriptError("a question's entry is an object keyed by condition")
            for condition, steps in conditions.items():
                trials[(ask_id, condition)] = _steps(steps)
        return cls(_steps(document.get("default", [])), trials, name)

    def named(self) -> set:
        """The questions the script has steps for, by the name it gives them."""
        return {ask_id for ask_id, _ in self._trials}

    def conditions(self) -> set:
        return {condition for _, condition in self._trials}

    def rename(self, names) -> None:
        """Steps written under one name are found under another: a question's `id`, which is what an
        operator can see, to the name a model is told it by."""
        self._trials = {(names.get(ask_id, ask_id), condition): steps for (ask_id, condition), steps in self._trials.items()}

    def trial(self, ask_id, condition, attempt) -> None:
        self._left = list(self._trials.get((ask_id, condition), self._default))

    def complete(self, system, messages, tools, max_tokens, gate=None, until=None) -> Reply:
        if gate is not None and not gate.before():
            raise ProviderError("budget", 0, "gate")
        step = self._left.pop(0) if self._left else {"text": "NO ANSWER"}
        usage = tuple(step["usage"]) if step.get("usage") is not None else None if "usage" in step else (0, 0)
        if "error" in step:
            if gate is not None:
                gate.after(True, None)
            raise ProviderError(step["error"], 1)
        if gate is not None:
            gate.after(True, usage)
        if "calls" in step:
            calls = tuple(Call(f"s{n}", call["name"], call.get("arguments") if isinstance(call.get("arguments"), dict) else None)
                          for n, call in enumerate(step["calls"], 1))
            return Reply(calls=calls, usage=usage, stop=step.get("stop", "tool"))
        text = f"ANSWER: {step['answer']}" if "answer" in step else step["text"]
        return Reply(text=text, usage=usage, stop=step.get("stop", "end"))
