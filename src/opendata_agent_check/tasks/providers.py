"""The two provider adapters. Each turns the client's own messages into one
provider's request and reads its reply; every request goes through the fetcher's
model channel, which owns the destination, the key, the timing and the budget."""

import json
import math
import re
from dataclasses import replace

from .. import jsonio
from ..fetcher import MODEL_RETRYABLE, ModelTarget
from ..netpolicy import UrlError, parse_url
from .model import MAX_CALLS, MAX_TEXT, Call, Model, ProviderError, Reply

# provider -> (hosted base, the endpoint under it, the environment variable that holds its key)
HOSTED = {"anthropic": ("https://api.anthropic.com/v1", "/messages", "ANTHROPIC_API_KEY"),
          "openai": ("https://api.openai.com/v1", "/chat/completions", "OPENAI_API_KEY")}
ANTHROPIC_VERSION = "2023-06-01"
RETRIES = 2
MAX_DEPTH = 16  # of a tool call's arguments
MAX_RETRIES = 5
_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_ID = re.compile(r"[!-~]{1,128}\Z")
_OVERLOADED = MODEL_RETRYABLE - {429}
# Statuses that say the request was turned away before it was run. A 500, 502 or 504 does not: a gateway
# can send one after the model behind it has answered, and been paid.
_TURNED_AWAY = frozenset({429, 503, 529})
_CLOSED = {"authentication": "auth", "rate-limited": "rate-limit", "redirected": "network"}
_REASONS = {"deadline-before-send": "time", "run-deadline": "time", "request-budget": "requests",
            "connect-budget": "connects", "retry-wait": "retry-wait"}
_TERMINAL = ("auth", "rate-limited", "redirect-refused", "closed")  # outcomes after which the path sends nothing more
_UNSENT = ("connection", "name-resolution")  # failures known to come before the request was written


def credential(provider, base_url, environ, key_env=None):
    """The key this endpoint is sent, or None. A provider's own variable is for
    its own hosted address: a base URL of the operator's gets no key unless the
    operator names the variable that holds one."""
    if provider not in HOSTED:
        raise UrlError("the provider is " + " or ".join(sorted(HOSTED)))
    name = key_env if key_env is not None else HOSTED[provider][2] if base_url is None else None
    if name is None:
        return None
    value = environ.get(name)
    if not value:
        raise UrlError("the environment variable for the model key is not set")
    return value


def target(provider, key=None, base_url=None, local=False) -> ModelTarget:
    """Where this provider's requests go, and the headers they carry."""
    if provider not in HOSTED:
        raise UrlError("the provider is " + " or ".join(sorted(HOSTED)))
    base, endpoint, _ = HOSTED[provider]
    if base_url is not None:
        base = base_url
        if not isinstance(base, str) or any(mark in base for mark in "?#@"):
            raise UrlError("a model base URL takes no user name, query or fragment")
    url = base.rstrip("/") + endpoint  # onto the path: the base holds nothing after it
    parse_url(url)
    if provider == "anthropic":
        headers = (("anthropic-version", ANTHROPIC_VERSION),) + ((("x-api-key", key),) if key else ())
    else:
        headers = (("authorization", f"Bearer {key}"),) if key else ()
    return ModelTarget(url, headers, key=key or None, local=local)


def _category(hop) -> str:
    """The fixed word for a request that gave no reply, from what the path saw."""
    if hop.outcome == "auth":
        return "auth"
    if hop.outcome == "rate-limited":
        return "rate-limit"
    if hop.outcome == "http-status":
        return "rate-limit" if hop.status == 429 else "overloaded" if hop.status in _OVERLOADED else "bad-request"
    if hop.outcome == "deadline":
        return "budget" if hop.detail == "run-deadline" else "timeout"  # the run's time, or this request's own
    if hop.outcome == "closed":
        return _CLOSED.get(hop.detail, "budget")
    if hop.outcome == "budget":
        return "budget"
    if hop.outcome == "too-large" and not hop.sent:
        return "bad-request"  # this client's own request was too large to send
    return "network"


def _again(hop) -> bool:
    """Whether the same request may be sent once more: the provider said it was
    not run (429, 503, 529), or it was never written. Not when it was written
    and nothing came back: it may have been run, and billed."""
    if hop.outcome == "http-status":
        return hop.status in _TURNED_AWAY
    return hop.outcome == "error" and not hop.sent and hop.detail in _UNSENT


def _strings(value, found, depth=MAX_DEPTH) -> bool:
    """Every string in a decoded value, keys included, added to `found`. False when it nests too deep
    to walk or holds a number JSON cannot carry (NaN, an infinity): it could not be sent back as history."""
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, float) and not math.isfinite(value):
        return False
    elif isinstance(value, (dict, list)):
        if depth <= 0:
            return False
        for item in (value.items() if isinstance(value, dict) else value):
            for part in (item if isinstance(value, dict) else (item,)):
                if not _strings(part, found, depth - 1):
                    return False
    return True


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10 ** 9 else None


class _Http(Model):
    def __init__(self, channel, name, retries=RETRIES):
        if not (isinstance(name, str) and 0 < len(name) <= 200 and name.isprintable()):
            raise UrlError("the model's name is 1 to 200 printable characters")
        if not 0 <= retries <= MAX_RETRIES:
            raise UrlError(f"retries are 0 to {MAX_RETRIES}")
        self._channel, self.name, self.retries = channel, name, retries

    def complete(self, system, messages, tools, max_tokens, gate=None, until=None) -> Reply:
        body = json.dumps(self._request(system, messages, tools, max_tokens), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
        attempts = tries = 0
        while True:
            if gate is not None and not gate.before():
                raise ProviderError("budget", attempts, "gate")
            hop = self._channel.post(body, until)
            attempts += 1 if hop.sent else 0
            # What an answer says it cost is read on its own: a reply that cannot be used was still paid for.
            document = jsonio.loads(hop.body) if hop.outcome == "answered" else None
            usage = self._usage(document) if isinstance(document, dict) else None
            if usage is not None and any(self._channel.holds_key(str(count)) for count in usage):
                usage = None  # a key of digits, sent back as a count: it is not carried into the record
            if gate is not None:  # each attempt is accounted for on its own, before any other is asked for
                gate.after(hop.sent, usage)
            if hop.outcome == "answered":
                return replace(self._read(hop.body, document, attempts), attempts=attempts, usage=usage)
            if not _again(hop) or tries >= self.retries:
                category = _category(hop)
                raise ProviderError(category, attempts, _REASONS.get(hop.detail, "closed") if category == "budget" else None,
                                    terminal=hop.outcome in _TERMINAL)
            tries += 1

    def _read(self, body, document, attempts) -> Reply:
        if not isinstance(document, dict):
            raise ProviderError("malformed", attempts)
        try:
            text, calls, stop = self._reply(document)
        except (LookupError, TypeError, ValueError, AttributeError):
            raise ProviderError("malformed", attempts) from None
        if isinstance(text, str) and stop == "length" and len(text) > MAX_TEXT:
            # The provider ended it at the limit this client set: that is what happened, however long the text
            # that came. None of that text is held: a part of it, cut here, could hold half of something that
            # is only hidden whole (a trace cleans a text before it cuts it).
            text = ""
        if not isinstance(text, str) or len(text) > MAX_TEXT or len(calls) > MAX_CALLS:
            raise ProviderError("malformed", attempts)
        for call in calls:
            if not (isinstance(call.id, str) and _ID.match(call.id) and isinstance(call.name, str) and _NAME.match(call.name)):
                raise ProviderError("malformed", attempts)
        # What will be used is looked at as it will be used: the text as joined, the arguments as decoded.
        strings = [text]
        for call in calls:
            strings += [call.id, call.name]  # sent back as history too
            if not _strings(call.arguments, strings):
                raise ProviderError("malformed", attempts)
        for value in strings:
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:  # half of a surrogate pair: it could not be sent back as history
                raise ProviderError("malformed", attempts) from None
        if self._channel.holds_key(body) or any(self._channel.holds_key(value) for value in strings):
            # A provider, or something in front of it, sent the credential back. None of the reply is used:
            # it must not ride on into a tool call, a log or a report.
            raise ProviderError("malformed", attempts)
        return Reply(text=text, calls=tuple(calls), stop=stop)


class Anthropic(_Http):
    provider = "anthropic"
    _STOPS = {"end_turn": "end", "stop_sequence": "end", "tool_use": "tool", "max_tokens": "length"}

    def _request(self, system, messages, tools, max_tokens) -> dict:
        out = []

        def add(role, blocks):
            if out and out[-1]["role"] == role:
                out[-1]["content"] += blocks  # one message for a turn's results, and for what follows them
            else:
                out.append({"role": role, "content": blocks})

        for message in messages:
            if message["role"] == "user":
                add("user", [{"type": "text", "text": message["text"]}])
            elif message["role"] == "assistant":
                blocks = [{"type": "text", "text": message["text"]}] if message.get("text") else []
                blocks += [{"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments or {}}
                           for call in message.get("calls", ())]
                add("assistant", blocks)
            else:
                result = {"type": "tool_result", "tool_use_id": message["id"], "content": message["text"]}
                if message.get("error"):
                    result["is_error"] = True
                add("user", [result])
        request = {"model": self.name, "max_tokens": max_tokens, "system": system, "messages": out}
        if tools:
            request["tools"] = [{"name": tool["name"], "description": tool["description"], "input_schema": tool["schema"]}
                                for tool in tools]
        return request

    def _reply(self, document):
        text, calls = "", []
        for block in document["content"]:
            if block["type"] == "text":
                text += block["text"]
            elif block["type"] == "tool_use":
                calls.append(Call(block["id"], block["name"], block["input"] if isinstance(block.get("input"), dict) else None))
        return text, calls, self._STOPS.get(document.get("stop_reason"), "other")

    @staticmethod
    def _usage(document):
        usage = jsonio.as_dict(document.get("usage"))
        counts = _count(usage.get("input_tokens")), _count(usage.get("output_tokens"))
        return None if None in counts else counts


class OpenAICompatible(_Http):
    provider = "openai"
    _STOPS = {"stop": "end", "tool_calls": "tool", "length": "length"}

    def _request(self, system, messages, tools, max_tokens) -> dict:
        out = [{"role": "system", "content": system}]
        for message in messages:
            if message["role"] == "user":
                out.append({"role": "user", "content": message["text"]})
            elif message["role"] == "assistant":
                entry = {"role": "assistant", "content": message.get("text") or None}
                if message.get("calls"):
                    entry["tool_calls"] = [{"id": call.id, "type": "function", "function": {
                        "name": call.name, "arguments": json.dumps(call.arguments or {}, ensure_ascii=False)}}
                        for call in message["calls"]]
                out.append(entry)
            else:
                out.append({"role": "tool", "tool_call_id": message["id"], "content": message["text"]})
        request = {"model": self.name, "max_tokens": max_tokens, "messages": out}
        if tools:
            request["tools"] = [{"type": "function", "function": {
                "name": tool["name"], "description": tool["description"], "parameters": tool["schema"]}} for tool in tools]
        return request

    def _reply(self, document):
        choice = document["choices"][0]
        message = choice["message"]
        text = message.get("content")
        calls = []
        for entry in message.get("tool_calls") or ():
            written = entry["function"]["arguments"]
            arguments = jsonio.loads(written.encode("utf-8")) if isinstance(written, str) else None
            calls.append(Call(entry["id"], entry["function"]["name"], arguments if isinstance(arguments, dict) else None))
        return "" if text is None else text, calls, self._STOPS.get(choice.get("finish_reason"), "other")

    @staticmethod
    def _usage(document):
        usage = jsonio.as_dict(document.get("usage"))
        counts = _count(usage.get("prompt_tokens")), _count(usage.get("completion_tokens"))
        return None if None in counts else counts


PROVIDERS = {"anthropic": Anthropic, "openai": OpenAICompatible}
