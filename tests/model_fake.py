"""Models for the solver's tests: driven by a list or a function, and keeping everything they were passed."""

import copy

from opendata_agent_check.tasks.model import Call, Model, ProviderError, Reply


def answer(text, usage=(10, 5), stop="end"):
    return Reply(text=f"ANSWER: {text}", usage=usage, stop=stop)


def calls(*entries, usage=(10, 5), text=""):
    """A reply that calls tools: entries are (name, arguments) or (id, name, arguments)."""
    made = tuple(Call(*((f"p{n}",) + tuple(entry) if len(entry) == 2 else entry)) for n, entry in enumerate(entries, 1))
    return Reply(text=text, calls=made, usage=usage, stop="tool")


class Recording(Model):
    """`replies` is a list taken in turn (the last repeats), or a function of the request number.
    A reply may be a Reply, a ProviderError to raise, or a function of the request."""

    provider, name = "test", "recording"

    def __init__(self, replies, sent=True):
        self.replies, self.sent = replies, sent
        self.requests = []  # (system, messages, tools, max_tokens)
        self.trials = []
        self.untils = []

    def trial(self, ask_id, condition, attempt):
        self.trials.append((ask_id, condition, attempt))

    def complete(self, system, messages, tools, max_tokens, gate=None, until=None):
        if gate is not None and not gate.before():
            raise ProviderError("budget", 0, "gate")
        self.requests.append((system, copy.deepcopy(messages), copy.deepcopy(tools), max_tokens))
        self.untils.append(until)
        number = len(self.requests)
        reply = self.replies(number) if callable(self.replies) else self.replies[min(number, len(self.replies)) - 1]
        if callable(reply):
            reply = reply(self.requests[-1])
        if isinstance(reply, ProviderError):
            if gate is not None:
                gate.after(reply.attempts > 0, None)
            raise reply
        if gate is not None:
            gate.after(self.sent, reply.usage)
        return reply

    def everything(self) -> str:
        """All the text this model was ever passed, as one string."""
        return repr(self.requests) + repr(self.trials)
