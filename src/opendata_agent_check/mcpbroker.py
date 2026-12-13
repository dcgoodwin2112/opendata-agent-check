"""Profiles and the grant: what makes a `tools/call` permissible. No I/O.

A profile is the operator's statement of which tools may be called and how
their arguments are filled. The grant belongs to one fetcher (one endpoint,
one portal origin). It approves a profile tool only when the server lists it
with exactly the schema the profile expects, and it permits one call at a time
as a ticket: the exact `params` it built itself from the profile's bindings.
Nothing else in the package builds arguments.
"""

import copy
import hashlib
from decimal import Decimal
import json
import re
from dataclasses import dataclass, replace
from importlib import resources

from .model import valid_key

FORMAT = "opendata-agent-check/mcp-profile/1"
MAX_PROFILE_BYTES = 256 * 1024
MAX_TOOLS = 100
MAX_CALLS = 40
MAX_ARGUMENT_BYTES = 16 * 1024
MAX_STRING = 2000
CAPABILITIES = ("search", "get_dataset", "get_schema", "query_rows", "sample_rows")
INPUTS = ("keyword", "dataset", "resource", "columns", "limit", "offset")
JOINS = (",", ", ", ";", "|")  # how a list of column names may be written as one string
_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}\Z")
_TOKENS = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")
# A property that says where a server should go. It is filled with the portal origin or the profile is refused.
_DESTINATION_WORDS = frozenset({"url", "uri", "endpoint", "host", "server", "origin", "domain", "site", "portal", "base"})
_DESTINATION_FORMATS = frozenset({"uri", "url", "hostname", "uri-reference", "iri"})
# The keywords this tool can hold an argument to. A bound property that needs another cannot be promised.
_ANNOTATIONS = frozenset({"title", "description", "default"})
_CHECKED = frozenset({"type", "enum", "const", "minimum", "maximum", "minLength", "maxLength", "items", "minItems", "maxItems"})
_OBJECT_KEYWORDS = frozenset({"type", "properties", "required", "additionalProperties", "title", "description", "$schema"})
_JSON_TYPES = ("string", "integer", "number", "boolean", "array", "null")


class ProfileError(ValueError):
    """The profile cannot be used. The message is this tool's own words."""


STATELESS = "2026-07-28"  # the revision with no handshake: every request says who it is
DISCOVER = "server/discover"


def stateless_meta(version) -> dict:
    """What every request of the stateless generation carries under `params._meta`, and all it may carry: the
    revision, this client's capabilities (none), and its name and version."""
    return {"io.modelcontextprotocol/protocolVersion": STATELESS,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "opendata-agent-check", "version": version}}


class Denied(Exception):
    """A call the grant does not permit. `reason` is a fixed word."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Exact(float):
    """A decimal as JSON wrote it. Two are the same only when written the same:
    a float alone cannot tell 0.1 from 0.10000000000000001."""

    def __new__(cls, text):
        value = super().__new__(cls, text)
        if value in (float("inf"), float("-inf")):
            raise ValueError("a number no JSON writer can repeat")
        value.text = text
        return value


def _refuse(token):
    raise ValueError("not JSON")


def _unique(pairs) -> dict:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("a repeated key")
    return document


def loads(data):
    """Strict JSON: UTF-8, no `NaN` or `Infinity`, no repeated key at any depth,
    every decimal kept as written. ValueError or RecursionError otherwise."""
    return json.loads(bytes(data).decode("utf-8"), parse_constant=_refuse, parse_float=Exact, object_pairs_hook=_unique)


def same(a, b) -> bool:
    """Structural, exact equality of two JSON values. Key order is ignored;
    1, 1.0 and true differ; decimals are compared as they were written."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, Exact):
        return a.text == b.text
    return a == b


def _says_it_writes(tool) -> bool:
    notes = tool.get("annotations")
    return isinstance(notes, dict) and (notes.get("readOnlyHint") is False or notes.get("destructiveHint") is True)


def _same_schema(listed, expected) -> bool:
    try:
        return same(listed, expected)
    except RecursionError:
        return False  # nested too deep to compare: equality is not established


_ORIGIN_FORMATS = ("uri", "url")  # formats an origin satisfies; "hostname" is not one


def is_destination(name, schema) -> bool:
    words = {token.lower() for token in _TOKENS.split(str(name)[:256])}
    return bool(words & _DESTINATION_WORDS) or (
        isinstance(schema, dict) and isinstance(schema.get("format"), str) and schema["format"] in _DESTINATION_FORMATS)


def _supported(schema, depth=0) -> bool:
    """Whether every keyword of a bound property's schema is one this tool enforces."""
    if not isinstance(schema, dict) or depth > 4 or set(schema) - _CHECKED - _ANNOTATIONS:
        return False
    if schema.get("type") not in _JSON_TYPES:
        return False
    if "items" in schema and not _supported(schema["items"], depth + 1):
        return False
    for bound in ("minimum", "maximum"):
        if bound in schema and (isinstance(schema[bound], bool) or not isinstance(schema[bound], (int, float))):
            return False
        try:
            _exact(schema.get(bound, 0))
        except ArithmeticError:
            return False  # written with an exponent no number here can hold
    for bound in ("minLength", "maxLength", "minItems", "maxItems"):
        if bound in schema and (type(schema[bound]) is not int or schema[bound] < 0):
            return False
    return "enum" not in schema or isinstance(schema["enum"], list)


def _exact(number) -> Decimal:
    """A number for comparing with a bound: a decimal as it was written, not as the nearest float."""
    return Decimal(number.text) if isinstance(number, Exact) else Decimal(number)


def _satisfies(value, schema) -> bool:
    """`value` against a schema that `_supported` accepted."""
    kind = schema["type"]
    if kind == "string":
        if not isinstance(value, str):
            return False
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", MAX_STRING):
            return False
    elif kind in ("integer", "number"):
        if isinstance(value, bool) or not isinstance(value, (int, float) if kind == "number" else int):
            return False
        if "minimum" in schema and _exact(value) < _exact(schema["minimum"]) or (
                "maximum" in schema and _exact(value) > _exact(schema["maximum"])):
            return False
    elif kind == "boolean":
        if not isinstance(value, bool):
            return False
    elif kind == "null":
        if value is not None:
            return False
    else:  # array
        if not isinstance(value, list) or len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", 1000):
            return False
        if "items" in schema and not all(_satisfies(item, schema["items"]) for item in value):
            return False
    if "enum" in schema and not any(same(value, option) for option in schema["enum"]):
        return False
    return "const" not in schema or same(value, schema["const"])


@dataclass(frozen=True)
class ToolSpec:
    input_schema: dict
    capabilities: dict  # capability -> {argument: ("const", value) | ("origin",) | ("from", input)}
    results: dict = None  # capability -> its result rule, or None
    comparable: frozenset = frozenset()  # capabilities the profile states have the shape of the plain API query


RESULT_MEMBERS = ("rows", "total", "fields", "error_columns", "truncated")
MAX_RESULT_TEXT = 1024 * 1024
MAX_ROWS = 1000
MAX_NAMES = 500
MAX_NAME = 128
MAX_ERROR_TEXT = 65536
_SEGMENT = re.compile(r"[A-Za-z0-9_\-]{1,64}(\[\])?\Z")


def _rule(detail):
    """A capability's result rule as (source, {member: path segments}), or None
    when it has none. ValueError when it is not one this version reads."""
    if "result" not in detail:
        return None
    rule = detail["result"]
    if not isinstance(rule, dict) or rule.get("source") not in ("structured", "text") or set(rule) - {"source", *RESULT_MEMBERS}:
        raise ValueError("result")
    paths = {}
    for member in RESULT_MEMBERS:
        if member in rule:
            path = rule[member]
            segments = path.split(".") if isinstance(path, str) else []
            if not 1 <= len(segments) <= 6 or not all(_SEGMENT.match(piece) for piece in segments) or path.count("[]") > 1:
                raise ValueError("result")
            paths[member] = tuple(segments)
    return rule["source"], paths


@dataclass(frozen=True)
class Reading:
    """What a tool's answer came to under a result rule. Held in memory only.
    `kind`: ok, error (the tool or the server said so), unreadable. A member is
    None when the rule does not ask for it or the answer does not hold it in the
    expected type; `rows` is the string "too-many" past the cap. `truncated`:
    the answer says, where the rule points, that it is not the whole of what
    was asked for."""

    kind: str
    rows: object = None
    total: int = None
    fields: tuple = None
    error_columns: tuple = None
    truncated: bool = False
    count: int = None  # how many entries the rows list held, whatever they were
    error_text: str = None  # an error's own words (its text content), where it has any within the caps


_ABSENT = object()


def _follow(value, segments, absent=None):
    """The value at a path, or a list of values where the path maps over a list. `absent` when it does not resolve."""
    for index, segment in enumerate(segments):
        mapped = segment.endswith("[]")
        key = segment[:-2] if mapped else segment
        if not isinstance(value, dict) or key not in value:
            return absent
        value = value[key]
        if mapped:
            if not isinstance(value, list) or len(value) > MAX_ROWS:
                return absent
            rest = segments[index + 1:]
            return [_follow(item, rest) if rest else item for item in value]
    return value


def _marked(value) -> bool:
    """Whether the value where a truncation marker would be says the answer is partial. Only its absence and the
    boolean `false` say it is whole: `null`, 0 and "" are something a server put there."""
    return value is not _ABSENT and value is not False


def _names(value):
    if not isinstance(value, list) or len(value) > MAX_NAMES or not all(isinstance(name, str) and 0 < len(name) <= MAX_NAME for name in value):
        return None
    return tuple(value)


def _error_text(result):
    """The words of an answer that says it failed: its text content items, joined. None when there are none to
    read (no list, too many items, no text item, blank) or more than this tool searches."""
    content = result.get("content") if isinstance(result, dict) and result.get("isError") is True else None
    if not isinstance(content, list) or len(content) > 100:
        return None
    texts = [item["text"] for item in content
             if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)]
    text = "\n".join(texts)
    return text if text.strip() and len(text) <= MAX_ERROR_TEXT else None


def read_result(result, rule, words=False) -> Reading:
    """Read a tool's answer. Never raises: anything unexpected is absent or unreadable.
    `words`: keep an error's text too (`error_text`); not kept unless asked for."""
    reading = _read(result, rule)
    if not words:
        return reading
    try:
        words = _error_text(result)
    except (ValueError, RecursionError, UnicodeError, TypeError):
        words = None
    return reading if words is None else replace(reading, error_text=words)


def _read(result, rule) -> Reading:
    # Said by the tool itself, and kept whatever else of the answer can or cannot be read.
    failed = isinstance(result, dict) and result.get("isError") is True
    try:
        if not isinstance(result, dict):
            return Reading("unreadable")
        if rule is None:
            return Reading("error" if failed else "ok")
        source, paths = rule
        if source == "structured":
            document = result.get("structuredContent")
        else:
            content = result.get("content")
            text = next((item.get("text") for item in content if isinstance(item, dict) and item.get("type") == "text"), None) \
                if isinstance(content, list) and len(content) <= 100 else None
            document = loads(text.encode("utf-8")) if isinstance(text, str) and len(text) <= MAX_RESULT_TEXT else None
        if not isinstance(document, dict):
            return Reading("error" if failed else "unreadable")
        rows = _follow(document, paths["rows"]) if "rows" in paths else None
        count = len(rows) if isinstance(rows, list) else None  # kept though an entry that is no object voids the list
        if isinstance(rows, list):
            rows = "too-many" if len(rows) > MAX_ROWS else rows if all(isinstance(row, dict) for row in rows) else None
        else:
            rows = None
        total = _follow(document, paths["total"]) if "total" in paths else None
        total = total if type(total) is int and 0 <= total <= 10 ** 12 else None
        return Reading("error" if failed else "ok", rows, total,
                       _names(_follow(document, paths["fields"])) if "fields" in paths else None,
                       _names(_follow(document, paths["error_columns"])) if "error_columns" in paths else None,
                       "truncated" in paths and _marked(_follow(document, paths["truncated"], _ABSENT)), count)
    except (ValueError, RecursionError, UnicodeError):
        return Reading("error" if failed else "unreadable")


SHIPPED = ("dkan_mcp_server", "ckan-mcp-server")  # the profiles in this package, by name: a fixed list, never a path built from input


def shipped(name) -> bytes:
    """The bytes of a shipped profile. KeyError for any other word."""
    if name not in SHIPPED:
        raise KeyError(name)
    return resources.files("opendata_agent_check").joinpath("profiles", SHIPPED[SHIPPED.index(name)] + ".json").read_bytes()


@dataclass(frozen=True)
class Profile:
    name: str
    version: str
    sha256: str
    tools: dict  # tool name -> ToolSpec
    provides: dict  # capability -> tool name

    @classmethod
    def load(cls, data: bytes) -> "Profile":
        if len(data) > MAX_PROFILE_BYTES:
            raise ProfileError("the profile is larger than 256 KiB")
        try:
            document = loads(data)
        except (ValueError, RecursionError):
            raise ProfileError("the profile is not strict JSON (UTF-8, no repeated key, no NaN)") from None
        if not isinstance(document, dict) or document.get("format") != FORMAT:
            raise ProfileError(f"the profile's format is not {FORMAT}")
        if set(document) - {"format", "name", "version", "tools", "notes"}:
            raise ProfileError("the profile has a member this version does not know")
        name, version, tools = document.get("name"), document.get("version"), document.get("tools")
        if not (isinstance(name, str) and _NAME.match(name) and isinstance(version, str) and _NAME.match(version)):
            raise ProfileError("the profile's name and version must be 1 to 64 letters, digits, '_', '.' or '-'")
        if not isinstance(tools, dict) or not tools or len(tools) > MAX_TOOLS:
            raise ProfileError("the profile must approve between 1 and 100 tools")
        specs, provides = {}, {}
        for number, (tool, entry) in enumerate(tools.items(), 1):
            # Named by position in messages: a profile's text is not echoed to the console.
            where = f"tool {number} of the profile"
            if not _NAME.match(tool):
                raise ProfileError(f"{where}: its name must be 1 to 64 letters, digits, '_', '.' or '-'")
            if not isinstance(entry, dict) or set(entry) - {"input_schema", "capabilities", "notes"}:
                raise ProfileError(f"{where}: expected input_schema and capabilities")
            schema, capabilities = entry.get("input_schema"), entry.get("capabilities")
            if not (isinstance(schema, dict) and schema.get("type") == "object" and isinstance(schema.get("properties"), dict)
                    and isinstance(schema.get("additionalProperties", False), bool)
                    and isinstance(schema.get("required", []), list)
                    and all(isinstance(item, str) for item in schema.get("required", []))):
                raise ProfileError(f"{where}: input_schema must be an object schema with properties")
            if set(schema) - _OBJECT_KEYWORDS:
                # A rule over the arguments as a whole (maxProperties, oneOf): a ticket could break it unseen.
                raise ProfileError(f"{where}: its input schema uses a keyword this tool cannot enforce")
            if not isinstance(capabilities, dict) or not capabilities:
                raise ProfileError(f"{where}: it must provide at least one capability")
            properties = schema["properties"]
            destinations = {prop for prop, sub in properties.items() if is_destination(prop, sub)}
            bound, rules, stated = {}, {}, set()
            for capability, detail in capabilities.items():
                if capability not in CAPABILITIES:
                    raise ProfileError(f"{where}: an unknown capability")
                if capability in provides:
                    raise ProfileError(f"{where}: a capability another tool already provides")
                if not isinstance(detail, dict) or set(detail) - {"arguments", "result", "notes", "comparable"} or not isinstance(detail.get("arguments"), dict):
                    raise ProfileError(f"{where}: a capability needs an arguments object")
                if not isinstance(detail.get("comparable", False), bool):
                    raise ProfileError(f"{where}: comparable must be true or false")
                if detail.get("comparable"):
                    stated.add(capability)
                bindings = {}
                for argument, source in detail["arguments"].items():
                    if argument not in properties:
                        raise ProfileError(f"{where}: an argument that is not a property of its input schema")
                    checked = properties[argument]
                    if source == {"bind": "portal-origin"} and isinstance(checked, dict) and checked.get("format") in _ORIGIN_FORMATS:
                        # The one place `format` is enforced, because the value is this tool's own: an origin
                        # (scheme, host, port) is a URI by construction. Every other keyword is checked as usual.
                        checked = {keyword: value for keyword, value in checked.items() if keyword != "format"}
                    if not _supported(checked):
                        raise ProfileError(f"{where}: a bound argument whose schema uses a keyword this tool cannot enforce")
                    joined = None
                    if isinstance(source, dict) and set(source) == {"from", "join"} and source["from"] == "columns":
                        # A server that takes its column list as one string: "a,b".
                        joined = source["join"]
                        if joined not in JOINS:
                            raise ProfileError(f"{where}: a join this version does not know")
                        source = {"from": "columns"}
                    if not isinstance(source, dict) or len(source) != 1:
                        raise ProfileError(f"{where}: an argument needs exactly one of const, bind and from")
                    (kind, value), = source.items()
                    if kind == "const" and (value is None or type(value) in (str, bool, int)):
                        # No decimal: it would be sent as the nearest float, not as the profile wrote it.
                        if isinstance(value, str) and "://" in value:
                            raise ProfileError(f"{where}: a constant that holds an address")
                        if not _satisfies(value, properties[argument]):
                            raise ProfileError(f"{where}: a constant its own schema does not allow")
                        bindings[argument] = ("const", value)
                    elif kind == "bind" and value == "portal-origin":
                        bindings[argument] = ("origin",)
                    elif kind == "from" and value in INPUTS:
                        bindings[argument] = ("from", value) if joined is None else ("from", value, joined)
                    else:
                        raise ProfileError(f"{where}: an argument source this version does not know")
                if set(schema.get("required", [])) - set(bindings):
                    raise ProfileError(f"{where}: a required property with no source")
                if any(bindings.get(prop) != ("origin",) for prop in destinations):
                    raise ProfileError(f"{where}: a destination property that is not bound to the portal origin")
                try:
                    rules[capability] = _rule(detail)
                except ValueError:
                    raise ProfileError(f"{where}: a result rule this version does not read") from None
                bound[capability] = bindings
                provides[capability] = tool
            specs[tool] = ToolSpec(schema, bound, rules, frozenset(stated))
        return cls(name, version, hashlib.sha256(bytes(data)).hexdigest(), specs, provides)


def _input(name, value) -> bool:
    """Whether a run's own input is one this tool will put in an argument."""
    if name == "keyword":
        return isinstance(value, str) and 0 < len(value) <= 200 and "://" not in value
    if name in ("dataset", "resource"):
        return valid_key(value)
    if name == "columns":
        return (isinstance(value, list) and 0 < len(value) <= 50
                and all(isinstance(column, str) and 0 < len(column) <= 128 for column in value))
    if name == "limit":
        return type(value) is int and 1 <= value <= 100
    return type(value) is int and 0 <= value <= 1_000_000  # offset


class Grant:
    def __init__(self, profile: Profile, portal_origin: str, max_calls: int = MAX_CALLS, portal_requested=None):
        self.profile = profile
        self._origin = portal_origin
        # Says why this tool would not itself request the portal now (a fixed word), or nothing. A call that hands the origin to a server
        # asks the server to fetch it: not where this tool would not.
        self._portal_requested = portal_requested
        self._max_calls = max_calls
        self._decisions = None  # profile tool -> approved | schema-differs | not-listed | listed-twice
        self._lapsed = None
        self._pending = None
        self.calls = 0  # tickets issued
        self.called = {}  # profile tool -> calls the transport sent
        self.unapproved_listed = 0  # tools the server lists that the profile does not approve

    def listed(self, tools) -> None:
        """Take the complete tool list, once. A second list means the first is
        no longer what the server offers."""
        if self._decisions is not None:
            self.lapse("list-changed")
            return
        decisions = {}
        for name, spec in self.profile.tools.items():
            matches = [tool for tool in tools if isinstance(tool, dict) and type(tool.get("name")) is str and tool["name"] == name]
            decisions[name] = ("not-listed" if not matches else "listed-twice" if len(matches) > 1 else
                               "schema-differs" if not _same_schema(matches[0].get("inputSchema"), spec.input_schema) else
                               # The server's own word that the tool changes things outranks the profile's approval.
                               "says-it-writes" if _says_it_writes(matches[0]) else "approved")
        self._decisions = decisions
        approved = {name for name, decision in decisions.items() if decision == "approved"}
        # A name is whatever the server sent: only a plain string is looked up.
        self.unapproved_listed = sum(1 for tool in tools if not (
            isinstance(tool, dict) and type(tool.get("name")) is str and tool["name"] in approved))

    def lapse(self, reason) -> None:
        """No further call is permitted in this run."""
        self._lapsed = self._lapsed or reason
        self._pending = None

    def decisions(self):
        return None if self._decisions is None else dict(self._decisions)

    def capability(self, capability) -> dict:
        """What the pairing came to for a capability, and the shape of call its
        bindings can express: `state` (approved, or why not), the run inputs the
        bindings take, whether the profile states the call has the shape of the
        plain API query, whether it hands over the portal's origin, and its result rule."""
        tool = self.profile.provides.get(capability) if isinstance(capability, str) else None
        if tool is None:
            return {"state": "no-capability", "takes": frozenset(), "rule": None, "comparable": False, "origin": False}
        spec = self.profile.tools[tool]
        state = self._lapsed or ("no-listing" if self._decisions is None else self._decisions[tool])
        return {"state": state, "rule": spec.results[capability], "comparable": capability in spec.comparable,
                # Whether a call for it hands the server the portal's origin: such a call is not always permitted.
                "origin": any(source == ("origin",) for source in spec.capabilities[capability].values()),
                "takes": frozenset(source[1] for source in spec.capabilities[capability].values() if source[0] == "from")}

    def authorise(self, capability, inputs) -> dict:
        """The `params` of the one call now permitted, or Denied."""
        self._pending = None
        if self._lapsed:
            raise Denied(self._lapsed)
        if self._decisions is None:
            raise Denied("no-listing")
        tool = self.profile.provides.get(capability) if isinstance(capability, str) else None
        if tool is None:
            raise Denied("no-capability")
        if self._decisions[tool] != "approved":
            raise Denied(self._decisions[tool])
        spec = self.profile.tools[tool]
        bindings = spec.capabilities[capability]
        used = {source[1] for source in bindings.values() if source[0] == "from"}
        if not isinstance(inputs, dict) or set(inputs) - used or not all(_input(name, value) for name, value in inputs.items()):
            raise Denied("input")  # no pass-through: an input the bindings do not use is refused
        arguments = {}
        for argument, source in bindings.items():
            if source[0] == "const":
                arguments[argument] = copy.deepcopy(source[1])
            elif source[0] == "origin":
                withheld = self._portal_requested() if self._portal_requested is not None else None
                if withheld:
                    raise Denied(withheld)
                arguments[argument] = self._origin
            elif source[1] in inputs and len(source) == 3:
                if any(source[2].strip() in column for column in inputs[source[1]]):
                    raise Denied("input")  # a name that holds the separator would read as two
                arguments[argument] = source[2].join(inputs[source[1]])
            elif source[1] in inputs:
                arguments[argument] = copy.deepcopy(inputs[source[1]])
        schema = spec.input_schema
        if set(schema.get("required", [])) - set(arguments):
            raise Denied("input")
        if not all(_satisfies(value, schema["properties"][argument]) for argument, value in arguments.items()):
            raise Denied("arguments")
        if len(json.dumps(arguments, ensure_ascii=True, allow_nan=False)) > MAX_ARGUMENT_BYTES:
            raise Denied("arguments")
        if self.calls >= self._max_calls:
            raise Denied("call-budget")
        self.calls += 1
        self._pending = {"name": tool, "arguments": arguments}
        return copy.deepcopy(self._pending)

    def redeem(self, params) -> bool:
        """Whether `params` is the pending ticket, member for member. The
        ticket is spent either way."""
        pending, self._pending = self._pending, None
        return pending is not None and same(params, pending)  # a lapse has already taken the ticket

    def sent(self, name) -> None:
        """The transport put a call to this tool on the wire."""
        self.called[name] = self.called.get(name, 0) + 1
