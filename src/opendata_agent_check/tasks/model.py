"""What a model is to this tool: one call that returns text or tool calls. Nothing here makes a request."""

from dataclasses import dataclass

CATEGORIES = ("auth", "rate-limit", "overloaded", "bad-request", "network", "timeout", "malformed", "budget")
# Why a request was not made, for the category `budget`: the caller's own gate said no; the run's time
# was up; one of the path's caps; the path is closed.
REASONS = ("gate", "time", "requests", "connects", "retry-wait", "closed")
STOPS = ("end", "tool", "length", "other")
MAX_TEXT = 100_000  # characters of one reply
MAX_CALLS = 16  # tool calls in one reply


class ProviderError(Exception):
    """A model call that produced no reply. The category is one of a fixed list
    and is all the text there is: nothing a provider wrote is carried."""

    def __init__(self, category, attempts=0, reason=None, terminal=False):
        if category not in CATEGORIES or (reason is not None and reason not in REASONS):
            raise ValueError("unknown provider error category or reason")
        super().__init__(category)
        self.category = category
        self.attempts = attempts  # requests made for this call, each of which may have been billed
        self.reason = reason
        self.terminal = bool(terminal)  # the path to the provider is closed for good: no later call can succeed


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: dict  # None when the model's arguments were not a JSON object


@dataclass(frozen=True)
class Reply:
    text: str = ""
    calls: tuple = ()
    usage: tuple = None  # (tokens in, tokens out), or None when the provider gave none that can be used
    stop: str = "other"
    attempts: int = 1


class Model:
    """The interface. `messages` is the client's own list:
    {"role": "user", "text"}, {"role": "assistant", "text", "calls": [Call]},
    {"role": "tool", "id", "text", "error"}. `tools` is [{"name", "description", "schema"}].
    `gate`, when given, is asked before every request, a retry included
    (`gate.before() -> bool`: the request is made only on true) and told how each
    attempt ended (`gate.after(sent, usage)`: whether the request was written, and
    the usage reported, if any). `until` is an absolute time no request outlives."""

    provider = ""
    name = ""

    def trial(self, ask_id, condition, attempt) -> None:
        """A new trial begins. A provider has no use for this; a scripted model picks its steps by it."""

    def complete(self, system, messages, tools, max_tokens, gate=None, until=None) -> Reply:
        raise NotImplementedError
