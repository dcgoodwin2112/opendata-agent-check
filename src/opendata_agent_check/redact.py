"""One redaction policy for everything the tool writes or prints.

Limit: a secret with no marker (not registered, not in a URL query, not beside a
secret-like name, not in an authentication header) cannot be recognised in free
text. That is why evidence fields are short and response bodies are not written
to the results, the request log or the report.
"""

import re
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

MARK = "REDACTED"

# Query parameters whose values are kept: paging, shape and public identifiers.
SAFE_QUERY = frozenset(
    {
        "limit", "offset", "rows", "start", "page", "sort", "format", "count",
        "schema", "results", "keys", "show-reference-ids", "id", "resource_id", "q",
    }
)

_NAME = re.compile(r"[A-Za-z0-9_.\-\[\]]{1,40}\Z")
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.,:+%\- ]{0,80}\Z")
_MEDIA_TYPE = re.compile(r"\s*([A-Za-z0-9!#$&^_.+\-]{1,60}/[A-Za-z0-9!#$&^_.+\-]{1,60})")
_CONTENT_RANGE = re.compile(r"\s*bytes (\d{1,15})-(\d{1,15})/(\d{1,15}|\*)\s*\Z")
_ENCODINGS = frozenset({"gzip", "deflate", "br", "zstd", "compress", "identity"})
_WAF_ACTIONS = frozenset({"challenge", "captcha", "block", "allow"})

_SECRET_WORD = r"(?:api[_-]?key|access[_-]?key|token|secret|passw(?:or)?d|passwd|session|signature|sig|credential|auth)"
_AUTH_LINE = re.compile(
    r"(?i)\b((?:proxy-)?authorization|(?:set-)?cookie|x-(?:ckan-)?api-key|api-key)\b\s*[:=][^\r\n]*"
)
_SCHEME_TOKEN = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=\-]{8,}")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>\\]+")
_PAIR = re.compile(
    r"(?i)([\"']?)([\w.\-]*" + _SECRET_WORD + r"[\w.\-]*)\1\s*[:=]\s*(\"[^\"]*\"|'[^']*'|[^\s,;&\"'}]+)"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class Redactor:
    def __init__(self, safe_query=SAFE_QUERY):
        self._safe_query = frozenset(name.lower() for name in safe_query)
        self._secrets: list = []

    def register_secret(self, value) -> None:
        """Any later text containing this exact value has it replaced."""
        value = str(value or "")
        if len(value) < 6:
            return
        for form in {value, quote(value, safe="")}:
            if form not in self._secrets:
                self._secrets.append(form)
        self._secrets.sort(key=len, reverse=True)

    def _known(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, MARK)
        return text

    def url(self, value) -> str:
        """Drop userinfo and fragment; redact query values not on the safe list."""
        value = self._known(_CONTROL.sub("", str(value)))[:2000]
        try:
            parts = urlsplit(value)
            host = parts.hostname or ""
            port = parts.port
        except ValueError:
            return "[unparseable-url]"
        if ":" in host:
            host = f"[{host}]"
        netloc = host + (f":{port}" if port is not None else "")
        pairs = []
        for pair in parts.query.split("&") if parts.query else []:
            name, sep, val = pair.partition("=")
            if not sep or not _NAME.match(name):
                pairs.append(MARK)
            elif name.lower() in self._safe_query and _SAFE_VALUE.match(val):
                pairs.append(f"{name}={val}")
            else:
                pairs.append(f"{name}={MARK}")
        out = ""
        if parts.scheme:
            out += parts.scheme.lower() + ":"
        if netloc or parts.scheme in ("http", "https"):
            out += "//" + netloc
        out += parts.path
        if pairs:
            out += "?" + "&".join(pairs)
        return out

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
        return kept

    def text(self, value, limit: int = 300) -> str:
        """Redact free text from a portal, a server or an exception, and bound its length."""
        # Bound the work first; everything past `limit` is dropped below anyway.
        text = self._known(str(value)[:20000])
        text = _AUTH_LINE.sub(lambda m: f"{m.group(1)}: {MARK}", text)
        text = _SCHEME_TOKEN.sub(lambda m: f"{m.group(1)} {MARK}", text)
        text = _URL.sub(lambda m: self.url(m.group(0)), text)
        text = _PAIR.sub(lambda m: f"{m.group(2)}={MARK}", text)
        text = _CONTROL.sub("", text)
        if len(text) > limit:
            text = text[: max(limit - 1, 0)] + "…"
        return text

    def exception(self, exc: BaseException) -> str:
        return f"{type(exc).__name__}: {self.text(exc)}"


def retry_after(value) -> str:
    """Seconds, an ISO date, or "malformed". Never the raw text."""
    value = str(value).strip()
    if re.fullmatch(r"\d{1,9}", value):
        return str(int(value))
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, IndexError, OverflowError):
        return "malformed"
