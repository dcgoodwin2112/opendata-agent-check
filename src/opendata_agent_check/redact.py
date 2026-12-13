"""One redaction policy for everything the tool writes or prints.

Limit: a secret with no marker (not registered, not in a URL query, not beside a
secret-like name, not in an authentication header) cannot be recognised in free
text. That is why evidence fields are short and response bodies are not written
to the results, the request log or the report.
"""

import re
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, urlsplit

MARK = "REDACTED"
MAX_INPUT = 200_000  # characters of one text looked at; a portal's error message is far shorter

# Query parameters whose values are kept by default: paging and shape only.
# Identifiers and search text are free-form, so a caller that built the URL
# itself and knows they are public passes them as `extra_safe`.
SAFE_QUERY = frozenset(
    {
        "limit", "offset", "rows", "start", "page", "sort", "format", "count",
        "schema", "results", "keys", "show-reference-ids",
    }
)

_NAME = re.compile(r"[A-Za-z0-9_.\-\[\]]{1,40}\Z")
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.,:+%\- ]{0,80}\Z")
_MEDIA_TYPE = re.compile(r"\s*([A-Za-z0-9!#$&^_.+\-]{1,60}/[A-Za-z0-9!#$&^_.+\-]{1,60})")
_CONTENT_RANGE = re.compile(r"\s*bytes (\d{1,15})-(\d{1,15})/(\d{1,15}|\*)\s*\Z")
_ENCODINGS = frozenset({"gzip", "deflate", "br", "zstd", "compress", "identity"})
_WAF_ACTIONS = frozenset({"challenge", "captcha", "block", "allow"})

# A bare "pass" counts only before "=" ("db_pass=..."): "pass:" is also this tool's own status word.
_SECRET_WORD = (r"(?:key|token|secret|pass(?:w(?:or)?d|wd|phrase)|pass(?=[\w.\-]{0,40}[\"'\]]?\s*=)|(?<=[\w.\-\"'\[])pass"
                r"|pwd|sess(?:ion)?(?:id)?|jwt|signature|sig|credential|auth)")
# Quantifiers are bounded and matches start at a token boundary, so the work is
# linear in the length of the text.
_AUTH_LINE = re.compile(
    r"(?i)(?<![\w\-])((?:proxy-)?authorization|(?:set-)?cookie|x-(?:ckan-)?api-key|api-key)[\"']?\s*[:=][^\r\n]*"
)
_SCHEME_TOKEN = re.compile(r"(?i)\b(?:(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{4,}|(token)\s+[A-Za-z0-9._~+/=\-]{8,})")
_URL = re.compile(r"(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]{1,20}:[/\\]{2}[^\s\"'<>]+")
_PATH_USERINFO = re.compile(r"(^|/)(?:[^/@\s]{0,500}:[^/@\s]{0,2000}@|(?<=/)/[^/@\s]{0,2000}@)")
# A query string on a relative or bare reference: "/path?a=b", "?a=b".
_QUERY = re.compile(r"\?([^\s\"'<>\\?#]+)")
# name = value, name: value, "name": "value", 'name' => 'value', [name] => value.
# A quoted value may hold escaped quotes.
_PAIR = re.compile(
    r"(?i)(?<![\w.\-])([\"'\[]?)([\w.\-]{0,120}?" + _SECRET_WORD + r"[\w.\-]{0,40})[\"'\]]?\s*(?:=>|[:=])\s*"
    r"(\"(?:[^\"\\]|\\.)*\"?|'(?:[^'\\]|\\.)*'?|[^\s,;&\"'}>][^\s,;&\"'}]*)"
)
# In a path only "name=value" counts: "author:smith" is an ordinary segment.
_PATH_PAIR = re.compile(r"(?i)(?<![\w.\-])([\w.\-]{0,120}?" + _SECRET_WORD + r"[\w.\-]{0,40})(?:=|%3d)[^\s/;&?#]+")
# C0 and C1 controls, and the format characters that reorder or hide text (bidi, zero width).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\xad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_LONG_TOKEN = re.compile(r"\S{2001,}")
# "user:password@" wherever an authority can start, with or without "scheme://":
# "//u:p@host", "https:/u:p@host", "mailto:u:p@host".
_LOOSE_USERINFO = re.compile(r"(?<![^\s/:(\[\"'=,;])(?!mailto:[^\s:@]{1,200}@)[^\s/@:\"'()\[\]]{1,200}:[^\s/@]{1,2000}@(?=[\w\[])")


def clip_at_token(text: str, bound: int) -> str:
    """At most `bound` characters, ending between tokens. A URL or a credential
    cut in the middle can no longer be recognised, so what remains of it would
    be kept as ordinary text; the token the cut falls in is dropped whole."""
    if len(text) <= bound:
        return text
    cut = text[: bound + 1]
    end = max(cut.rfind(c) for c in " \t\r\n")
    cut = cut[:end].rstrip() if end > 0 else ""
    # A quoted value cut before its closing quote is no longer seen as one value.
    if cut.count('"') % 2:
        cut = cut[: cut.rfind('"')].rstrip()
    return cut


def _pairs_and_userinfo(text: str) -> str:
    """Redact labelled values and loose userinfo together. Each is found in the
    same text, so neither can eat the marker the other needs: "api_key:abc@def"
    is a label and its value, "//u:p=x;token=y@host" is userinfo. Where the two
    overlap, the whole stretch is replaced."""
    spans = [(m.start(), m.end(), f"{m.group(2)}={MARK}") for m in _PAIR.finditer(text)]
    spans += [(m.start(), m.end(), "") for m in _LOOSE_USERINFO.finditer(text)]
    if not spans:
        return text
    spans.sort()
    merged = [list(spans[0])]
    for start, end, replacement in spans[1:]:
        if start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2] = MARK
        else:
            merged.append([start, end, replacement])
    out, position = [], 0
    for start, end, replacement in merged:
        out += [text[position:start], replacement]
        position = end
    return "".join(out) + text[position:]


class Redactor:
    def __init__(self, safe_query=SAFE_QUERY):
        self._safe_query = frozenset(name.lower() for name in safe_query)
        self._secrets: list = []
        self._escaped: list = []  # a pattern for each secret with any of its characters as a percent escape
        self._closed: set = set()  # paths whose query is never shown
        self._also: list = []  # what else `secrets` removes: checks only their owner can make

    def close_query(self, path) -> None:
        """A URL with this path is written with no part of its query, on any host."""
        self._closed.add(unquote(str(path)))

    def register_secret(self, value) -> None:
        """Any later text containing this exact value has it replaced."""
        value = str(value or "")
        if len(value) < 6:
            return
        if value not in self._secrets:
            self._secrets.append(value)
            self._secrets.sort(key=len, reverse=True)
            self._escaped.append((len(value), re.compile("".join(
                "(?:" + re.escape(c) + "|" + "".join(f"%(?i:{byte:02x})" for byte in c.encode("utf-8", "replace")) + ")" for c in value))))
            self._escaped.sort(key=lambda entry: entry[0], reverse=True)

    def closed(self, path) -> bool:
        """Whether a URL with this path is one whose query is never shown (an MCP endpoint's)."""
        return unquote(str(path)) in self._closed

    def also(self, clean) -> None:
        """Have `secrets` apply one more cleaning: a function of a text that returns it without what its owner
        knows to hide (the fetcher's short pieces of an MCP endpoint's address, too short to be held here)."""
        self._also.append(clean)

    def secrets(self, text: str, also=True) -> str:
        """The text with this run's own secrets replaced and nothing else touched: for data that is shown
        on, not written. What a portal published is the portal's; what was registered here is not.
        With `also` unset, only what is held here as a secret: not the further cleaning an owner added."""
        text = str(text)
        if self._closed and "?" in text:
            # A URL whose path was closed (an MCP endpoint's) loses its query whole: a credential there can be
            # too short to be held as a secret. Every other URL is left as it came. Done first, on the path as
            # it was written: a path that is itself a secret would not be recognised once it was masked.
            text = _URL.sub(self._closed_in_text, text)
        text = self._known(text)
        for clean in self._also if also else ():
            text = clean(text)
        return text

    def _closed_in_text(self, match) -> str:
        raw = match.group(0)
        try:
            parts = urlsplit(raw.replace("\\", "/"))
        except ValueError:
            return raw
        if not parts.query or (unquote(parts.path) or "/") not in self._closed:
            return raw
        return raw.split("?", 1)[0] + "?" + MARK

    def _known(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, MARK)
        if "%" in text:
            # A secret spelt with percent escapes is the same secret to the server that reads it. Matched
            # in place: decoding the text first would move the boundaries of a URL's parts.
            for _, pattern in self._escaped:
                text = pattern.sub(MARK, text)
        return text

    def _query(self, query: str, safe) -> str:
        pairs = []
        for pair in query.split("&"):
            name, sep, val = pair.partition("=")
            if not sep and name.lower() in safe and _NAME.match(name):
                pairs.append(name)  # a valueless flag such as "show-reference-ids"
            elif not sep or not _NAME.match(name):
                pairs.append(MARK)
            elif name.lower() in safe and _SAFE_VALUE.match(val):
                pairs.append(f"{name}={val}")
            else:
                pairs.append(f"{name}={MARK}")
        return "&".join(pairs)

    def url(self, value, extra_safe=(), _depth=0) -> str:
        """Drop userinfo and fragment; redact query values not on the safe list.

        `extra_safe` names parameters the caller put there itself and knows to be
        public. Never pass it for a URL that came from a portal.
        """
        safe = self._safe_query | {name.lower() for name in extra_safe}
        value = _encodable(str(value))
        if len(value) > 65536:
            return "[url-too-long]"
        closed = False
        if self._closed:
            try:
                # No path at all is the root, as a server reads it.
                closed = (unquote(urlsplit(_CONTROL.sub("", value).replace("\\", "/")).path) or "/") in self._closed
            except ValueError:
                closed = False
        # Parse the whole value: cutting it first could drop the "@" that marks userinfo.
        # Browsers read "\\" as "/", so "https:\\\\user:pw@host" carries userinfo too.
        value = self._known(_CONTROL.sub("", value))
        if "\\" in value:
            if "@" in value:
                # Where the userinfo ends depends on how the reader treats "\\": show nothing.
                return "[url-with-backslash]"
            value = value.replace("\\", "/")
        try:
            parts = urlsplit(value)
            host = parts.hostname or ""
            port = parts.port
        except ValueError:
            return "[unparseable-url]"
        if ":" in host:
            host = f"[{host}]"
        netloc = host + (f":{port}" if port is not None else "")
        out = ""
        if parts.scheme:
            out += parts.scheme.lower() + ":"
        if netloc or parts.scheme in ("http", "https"):
            out += "//" + netloc
        path = parts.path
        if "://" in path and _depth < 3:
            # A path can itself hold a URL (a joined header, a proxy-style link).
            path = _URL.sub(lambda m: self._url_in_text(m, _depth + 1), path)
        elif "://" in path:
            path = MARK
        # An authority-like piece inside a path ("//user:pw@host") loses its userinfo.
        path = _PATH_USERINFO.sub(lambda m: m.group(1) + ("/" if m.group(0).startswith("//") else ""), path)
        # A path is free text when the value was not really a URL.
        path = _SCHEME_TOKEN.sub(_scheme_token, path)
        path = _PATH_PAIR.sub(lambda m: f"{m.group(1)}={MARK}", path)
        out += path
        if parts.query:
            out += "?" + (MARK if closed else self._query(parts.query, safe))
        return out if len(out) <= 2000 else out[:1999] + "\u2026"

    def _url_in_text(self, match, depth=0) -> str:
        # Punctuation that ends a sentence or a list item is not part of the URL.
        raw = match.group(0)
        url = raw.rstrip(".,;:!?)]}")
        # Keep the bracket that closes an IPv6 host.
        url += "]" * min(url.count("[") - url.count("]"), raw[len(url):].count("]"))
        return self.url(url, _depth=depth) + raw[len(url):]

    def _query_in_text(self, match) -> str:
        raw = match.group(1)
        query = raw.rstrip(".,;:!?)]}")
        if not query:
            return match.group(0)
        return "?" + self._query(query, self._safe_query) + raw[len(query):]

    def headers(self, headers) -> dict:
        """Keep an allow-list of response headers, each reduced to a parsed value."""
        kept = {}
        for name, value in dict(headers).items():
            name = str(name).lower()
            value = str(value)
            if name == "content-type":
                m = _MEDIA_TYPE.match(value)
                kept[name] = m.group(1).lower() if m else "other"
            elif name == "content-length":
                kept[name] = value.strip() if re.fullmatch(r"\s*\d{1,15}\s*", value) else "malformed"
            elif name == "content-range":
                m = _CONTENT_RANGE.match(value)
                kept[name] = f"bytes {m.group(1)}-{m.group(2)}/{m.group(3)}" if m else "malformed"
            elif name == "content-encoding":
                kept[name] = value.strip().lower() if value.strip().lower() in _ENCODINGS else "other"
            elif name == "cf-mitigated":
                kept[name] = "challenge" if value.strip().lower() == "challenge" else "other"
            elif name == "x-amzn-waf-action":
                kept[name] = value.strip().lower() if value.strip().lower() in _WAF_ACTIONS else "other"
            elif name == "location":
                kept[name] = self.url(value)
            elif name == "retry-after":
                kept[name] = retry_after(value)
        return {name: self._known(value) for name, value in kept.items()}

    def whole(self, path: str) -> str:
        """A path that says which portal a run was of, as it may be written: the path itself where no rule of
        this redactor changes it, read as written or with its escapes undone; MARK otherwise.
        A path cut or masked could read as another portal's, so one that cannot be written whole is not written."""
        forms = {path, unquote(path)}
        kept = all(self.text(form, limit=len(form) + 1) == form for form in forms)
        return path if kept and len(path) <= 1000 else MARK

    def text(self, value, limit: int = 300) -> str:
        """Redact free text from a portal, a server or an exception, and bound its length."""
        return self._text(value, limit, True)

    def data(self, value, limit: int = 300) -> str:
        """As `text`, for data that is kept to be read as data (a task run's trace): everything `text` removes but
        values labelled as a record labels them. A record's `"keyword": [...]` or `author: ...` is content there,
        and the rule that reads a label as a credential's name would take the value; `name=value` is still taken. This run's own secrets, URL credentials and
        query values, authorization lines, scheme tokens, long tokens and hidden characters still go."""
        return self._text(value, limit, False)

    def _text(self, value, limit, labelled) -> str:
        # Bound the work first; everything past `limit` is dropped below anyway.
        # Characters that hide or reorder text go first: "pass<zero width>word" must read as "password".
        text = _CONTROL.sub("", self._known(_encodable(clip_at_token(str(value), MAX_INPUT))))
        text = _AUTH_LINE.sub(lambda m: f"{m.group(1)}: {MARK}", text)
        text = _SCHEME_TOKEN.sub(_scheme_token, text)
        text = _URL.sub(self._url_in_text, text)
        text = _QUERY.sub(self._query_in_text, text)
        # An unbroken run this long is no evidence anyone reads, and the bounded
        # patterns below cannot see a credential that spans it.
        text = _LONG_TOKEN.sub(MARK, text)
        if labelled:
            text = _pairs_and_userinfo(text)
        else:
            # Of the labelled forms only `name=value`, as in a path or a fragment (`;jsessionid=`, `#access_token=`):
            # not `"name": value`, which is how a record holds its data.
            text = _LOOSE_USERINFO.sub("", _PATH_PAIR.sub(lambda m: f"{m.group(1)}={MARK}", text))
        text = _CONTROL.sub("", text)
        if len(text) > limit:
            text = text[: max(limit - 1, 0)] + "…"
        return text

    def exception(self, exc: BaseException) -> str:
        return f"{type(exc).__name__}: {self.text(exc)}"


def _encodable(text: str) -> str:
    """Arguments can carry bytes that are not text; output must always be writable."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _scheme_token(match) -> str:
    return f"{match.group(1) or match.group(2)} {MARK}"


def retry_after(value) -> str:
    """Seconds, an ISO date, or "malformed". Never the raw text."""
    value = str(value).strip()
    if re.fullmatch(r"\d{1,9}", value):
        return str(int(value))
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, IndexError, OverflowError):
        return "malformed"
