"""What a model is to this tool: one call that returns text or tool calls. Nothing here makes a request."""

from dataclasses import dataclass

CATEGORIES = ("auth", "rate-limit", "overloaded", "bad-request", "network", "timeout", "malformed", "budget")
STOPS = ("end", "tool", "length", "other")
MAX_TEXT = 100_000  # characters of one reply
MAX_CALLS = 16  # tool calls in one reply


class ProviderError(Exception):
    """A model call that produced no reply. The category is one of a fixed list
    and is all the text there is: nothing a provider wrote is carried."""

    def __init__(self, category, attempts=0):
        if category not in CATEGORIES:
            raise ValueError("unknown provider error category")
        super().__init__(category)
        self.category = category
        self.attempts = attempts  # requests made for this call, each of which may have been billed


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
    `before` is called before every request, a retry included, and the request is
    made only if it returns true. `until` is an absolute time no request outlives."""

    provider = ""
    name = ""

    def complete(self, system, messages, tools, max_tokens, before=None, until=None) -> Reply:
        raise NotImplementedError
