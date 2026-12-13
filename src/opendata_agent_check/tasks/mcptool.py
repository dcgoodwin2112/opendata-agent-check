"""The tools of the condition `mcp`: the portal's MCP server, through the layer 5 grant and no other way.

A model is given one tool per capability the pairing approved, written here.
Nothing the server said of itself is in them. A call is the model's arguments,
checked, handed to `McpClient.call`: the grant builds the server's arguments and
the channel sends only what the grant built.
"""

import json
import re

from .. import jsonio, mcpbroker
from ..model import valid_key
from .questions import Refused
from .shown import FIELD_MAX
from .solver import Result, Tools

MAX_DEPTH = 64
MAX_TEXT = 1024 * 1024
_KEYWORD = re.compile(r"[A-Za-z0-9 _.'\-]{1,80}\Z")
_STRING, _INTEGER = {"type": "string"}, {"type": "integer", "minimum": 0}
# capability -> (description, properties, required). The client's own words: a server's are never shown.
TOOLS = {
    "search": ("Search the portal's datasets for one word or short phrase.", {"keyword": _STRING}, ("keyword",)),
    "get_dataset": ("One dataset's metadata, by the dataset's identifier.", {"dataset": _STRING}, ("dataset",)),
    "get_schema": ("The columns of one table, by the table's identifier.", {"resource": _STRING}, ("resource",)),
    "query_rows": ("Rows of one table, by the table's identifier. At most 100 rows a call: use offset for the next.",
                   {"resource": _STRING, "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "offset": _INTEGER,
                    "columns": {"type": "array", "items": _STRING}}, ("resource",)),
    "sample_rows": ("A few rows of one table, by the table's identifier.",
                    {"resource": _STRING, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}, ("resource",)),
}
BAD = "Those arguments are not ones this tool takes, or a value is not of the form it needs. Nothing was sent."
SECRET = "An argument holds a value this tool does not send. Nothing was sent."
LOCKED = "The portal answered this client that this dataset or table needs a login, so the server is not asked for it."
ANSWERED = "The server answered."
FAILED = "The server said the call failed."
RPC_ERROR = "The server refused the call."
INPUT = "The server asked for input, which this tool does not give."
STOPPED = {"time": ("limit", "tool-time"), "requests": ("limit", "mcp-requests"), "lost": ("refused", "mcp")}
# The fetcher's word for why the portal is not requested now. Any other word: ("refused", "portal").
PORTAL = {"portal-budget": ("limit", "portal-requests"), "portal-robots": ("refused", "portal-robots")}


def _valid(name, value) -> bool:
    """Whether a model's value has the form its argument needs. Narrower than the grant's own check:
    what a model writes can be text it read."""
    if name in ("dataset", "resource"):
        return valid_key(value)
    if name == "keyword":
        return isinstance(value, str) and _KEYWORD.match(value) is not None and value == value.strip()
    if name == "columns":
        return (isinstance(value, list) and 0 < len(value) <= 50 and all(
            isinstance(column, str) and 0 < len(column) <= 128 and column.isprintable() and column == column.strip()
            for column in value))
    if name == "limit":
        return type(value) is int and 1 <= value <= 100
    return type(value) is int and 0 <= value <= 1_000_000  # offset


def written(value, clean, depth=MAX_DEPTH) -> str:
    """A server's value as JSON this client wrote: every string and name cleaned, every number as it came
    unless its own digits are something that is not shown (then null). Raises ValueError past the depth walked."""
    if isinstance(value, str):
        return json.dumps(clean(value), ensure_ascii=False)
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, (int, float)):
        text = value.text if isinstance(value, (mcpbroker.Exact, jsonio.Written)) else json.dumps(value, allow_nan=False)
        return text if clean(text) == text else "null"
    if isinstance(value, (dict, list, tuple)):
        if depth <= 0:
            raise ValueError("nested too deep")
        if isinstance(value, dict):
            return "{" + ", ".join(f"{written(str(name), clean)}: {written(item, clean, depth - 1)}"
                                   for name, item in value.items()) + "}"
        return "[" + ", ".join(written(item, clean, depth - 1) for item in value) + "]"
    raise ValueError("not a JSON value")


class McpTools(Tools):
    def __init__(self, client, channel, fetcher, redactor, refused=None):
        self._client, self._channel, self._fetcher, self._redactor = client, channel, fetcher, redactor
        self.refused = Refused() if refused is None else refused  # identifiers this client was refused, shared with the run
        self._defined = {}
        for name, (_, properties, required) in TOOLS.items():
            shape = channel.capability(name)
            if shape["state"] == "approved" and set(required) <= shape["takes"]:
                self._defined[name] = {key: schema for key, schema in properties.items() if key in shape["takes"]}

    def usable(self) -> bool:
        """Whether any tool shown here may still be called: an approval can lapse while the session is open
        (the server says its list changed), and what was shown is then no longer what is offered."""
        return any(self._channel.capability(name)["state"] == "approved" for name in self._defined)

    def never_callable(self) -> bool:
        """Whether every tool shown here takes the portal's address in a run that never hands it over (a target
        with a path): a model would be asked, and each of its calls refused."""
        return bool(self._defined) and self._fetcher.origin_never_sent() and all(
            self._channel.capability(name)["origin"] for name in self._defined)

    def definitions(self) -> list:
        return [{"name": name, "description": TOOLS[name][0], "schema": {
            "type": "object", "properties": properties, "required": list(TOOLS[name][2]), "additionalProperties": False}}
            for name, properties in self._defined.items()]

    def _clean(self, text) -> str:
        """A server's text as it may be shown: without a session's id, this run's secrets, or a piece of the
        endpoint's address standing alone."""
        return self._redactor.secrets(self._client.without_sessions(text))  # the redactor knows the short pieces too

    def _strings(self, value):
        """What of an argument is looked through for a secret: its strings, and a number as its digits."""
        if type(value) is int:
            return [str(value)]
        return [value] if isinstance(value, str) else [item for item in value if isinstance(item, str)] if isinstance(value, list) else []

    def run(self, name, arguments, until) -> Result:
        if name not in self._defined:
            raise KeyError(name)
        # The portal's stops come first, whatever the profile binds: a server answering from its own store is
        # still answering about a portal that told this client to stop.
        stop = self._fetcher.portal_stop()
        if stop is not None:
            return Result(stop=PORTAL.get(stop, ("refused", "portal")))
        if not self._client.ready:
            return Result(stop=STOPPED[self._client.stopped or "lost"])
        # Only the names this tool defines, before they are used as names of anything: a model's own are not
        # this program's keywords. Then the form of each value, more narrowly than the grant checks its own.
        if (not set(arguments) <= set(self._defined[name]) or not set(TOOLS[name][2]) <= set(arguments)
                or not all(_valid(key, value) for key, value in arguments.items())):
            return Result(refusal=BAD)  # what this tool requires is required whatever the server's own schema lets go
        if any(self._clean(text) != text for value in arguments.values() for text in self._strings(value)):
            return Result(refusal=SECRET)
        if any(self.refused.holds(arguments[key]) for key in ("dataset", "resource") if key in arguments):
            return Result(refusal=LOCKED)
        if until is not None:
            self._fetcher.mcp_until = until  # the run's end: nothing is written to the server past it
        rule = self._channel.capability(name)["rule"]
        result = self._client.call(name, **arguments)
        if result is None:
            denied = self._client.denied
            if denied in ("input", "arguments"):
                return Result(refusal=BAD)
            if denied == "call-budget":
                return Result(stop=("limit", "mcp-calls"))
            if denied is not None and denied.startswith("portal-"):
                return Result(stop=PORTAL.get(denied, ("refused", "portal")))
            if denied is None and self._client.call_error is not None:
                return Result(note=RPC_ERROR, error=True)
            if denied is None and self._client.incomplete:
                return Result(note=INPUT, error=True)
            return Result(stop=STOPPED[self._client.stopped or "lost"])
        failed = isinstance(result, dict) and result.get("isError") is True
        note = FAILED if failed else ANSWERED
        reading = mcpbroker.read_result(result, rule)
        rows = reading.rows if isinstance(reading.rows, list) else None
        try:
            if rows is not None or reading.fields is not None:
                data, more = self._reading(rows, reading)
                return Result(note=note + more, data=data, error=failed)
            content = result.get("structuredContent")
            if isinstance(content, dict):
                return Result(note=note, data=written(content, self._clean), error=failed)
        except (ValueError, RecursionError):
            pass  # nested past what is walked: the text item, if there is one, is what is shown
        items = result.get("content")
        text = next((item.get("text") for item in items if isinstance(item, dict) and item.get("type") == "text"), None) \
            if isinstance(items, list) and len(items) <= 100 else None
        if isinstance(text, str) and len(text) <= MAX_TEXT:
            try:
                document = mcpbroker.loads(text.encode("utf-8"))
            except (ValueError, RecursionError):
                if text.lstrip()[:1] in ("{", "["):
                    # Meant as JSON and not JSON this client reads (a name twice, nested without end): as raw
                    # text its escapes would go on unread, so it is not shown.
                    return Result(note=note + " Nothing of its answer could be shown.", error=failed)
                return Result(note=note, data=self._clean(text), error=failed)  # not JSON: shown as the text it is
            try:
                # Text that is JSON is shown decoded and written out again: a secret spelt with escapes is found.
                return Result(note=note, data=written(document, self._clean), error=failed)
            except (ValueError, RecursionError):
                pass  # JSON that cannot be walked to its end is not shown in the form it came in either
        return Result(note=note + " Nothing of its answer could be shown.", error=failed)

    def _reading(self, rows, reading):
        """(JSON text, more of the note) for an answer the profile's rule read: the field names, then as many
        whole rows as fit, so that what is shown is always a document that parses."""
        parts, more, shown = [], "", []
        if reading.fields is not None:
            names, size = [], 16
            for name in reading.fields:
                text = written(name, self._clean)
                if size + len(text) + 2 > FIELD_MAX // 2:
                    break  # names share the field with rows: at most half of it is theirs
                names.append(text)
                size += len(text) + 2
            parts.append('"fields": [' + ", ".join(names) + "]")
            if len(names) < len(reading.fields):
                more += f" {len(names)} of the {len(reading.fields)} column names it returned are shown: the rest did not fit."
        if rows is not None:
            size = sum(len(part) for part in parts) + 16
            for row in rows:
                text = written(row, self._clean)
                if size + len(text) + 2 > FIELD_MAX:
                    break
                shown.append(text)
                size += len(text) + 2
            parts.append('"rows": [' + ", ".join(shown) + "]")
            if len(shown) < len(rows):
                more += f" {len(shown)} of the {len(rows)} rows it returned are shown: the rest did not fit. Ask for fewer."
        if reading.total is not None and self._clean(str(reading.total)) == str(reading.total):
            more += f" It gives a total of {reading.total}."
        if reading.truncated:
            more += " It says its answer is partial."
        return "{" + ", ".join(parts) + "}", more
