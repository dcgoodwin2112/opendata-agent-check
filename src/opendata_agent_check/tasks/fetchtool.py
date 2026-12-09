"""The one tool of the conditions `fetch` and `fetch-guided`: a GET to the portal.

What it can reach is the fetcher's to decide (`Fetcher.fetch(task=True)`: one
request, the portal's own origin, no redirect followed). This module checks the
argument before anything is requested, and turns what came back into a note of
the client's own and, where there is a body to show, one field of data.
"""

import json
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from .. import jsonio
from ..netpolicy import UrlError, parse_url
from .questions import Refused
from .solver import Result, Tools

NAME = "fetch"
MAX_URL = 2000
MAX_BODY = 256 * 1024  # bytes of a response kept
MAX_LOCATION = 2000
MAX_DEPTH = 64  # of a JSON body that is shown
PURPOSE = "task-fetch"
# Media types named to a model. Any other is "other": the header is the portal's text.
MEDIA = ("application/json", "text/html", "text/plain", "text/csv", "text/markdown", "application/xml", "text/xml",
         "application/ld+json", "application/geo+json")
BAD_URL = ("That is not a URL this tool requests. Give one argument, \"url\": a path starting with / or a full URL on the "
           "portal's own address, with no user name and no fragment. Nothing was requested.")
SECRET = "That URL holds a value this tool does not send. Nothing was requested."
SAID = {
    "auth-required": "The portal answered that this resource needs a login.",
    "error": "The request failed. Nothing came back.",
}
NOT_REQUESTED = {
    "robots-disallowed": "The portal's robots.txt disallows this path for this tool. Nothing was requested.",
    "robots-unread": "The portal's robots.txt was not read, so nothing is requested.",
    "off-origin": "That address is not the portal's own. Nothing was requested.",
    "blocked-url": "That URL is not one this tool requests. Nothing was requested.",
    "blocked-address": "The portal's address is not one this tool connects to. Nothing was requested.",
}
# "tool-time": this tool could not make its request before the run's end. The run reads whose time it was.
STOPS = {"budget": ("limit", "portal-requests"), "deadline": ("limit", "tool-time"), "refused": ("refused", "portal"),
         "refused-earlier": ("refused", "portal"), "robots-unreachable": ("refused", "portal")}


@dataclass(frozen=True)
class Guidance:
    kind: str  # "adapter": this tool's own words. "portal": the portal's description of its API.
    text: str = ""  # client text
    data: str = None  # untrusted


def guidance(adapter, kind, redactor, until=None):
    """The guidance of one kind for a run, or None where there is none. The portal's costs one request:
    call it once."""
    if kind == "adapter":
        return Guidance("adapter", text=adapter.api_guide) if adapter.api_guide else None
    got = adapter.api_guidance(until)
    described = as_json(got.value, redactor) if got.ok and isinstance(got.value, str) else None
    return Guidance("portal", data=described) if described is not None else None


def destination(url, origin, redactor):
    """The absolute URL a model's argument names, or a refusal in the client's words."""
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL or "#" in url:
        return None, BAD_URL
    if url.startswith("/"):
        url = f"{origin}{url}"  # "//host/x" becomes a path with an empty segment, which is refused below
    # White space, a control character, a backslash, a dot segment, an empty segment: refused where every URL is parsed.
    try:
        named, target = parse_url(url)
        authority = urlsplit(url).netloc
    except (UrlError, ValueError):
        return None, BAD_URL
    if named != origin or "@" in authority:
        return None, BAD_URL
    # Judged as it will be sent, not only as it was written: the request target the fetcher builds.
    sent = f"{origin}{target}"
    path, _, query = target.partition("?")
    # ... and as the portal will read it: a query's names and values decoded, "+" for a space included.
    read = [unquote(path)] + [part for pair in parse_qsl(query, keep_blank_values=True) for part in pair]
    # By what is held as a secret, and not by the short pieces of an MCP endpoint's address: those are hidden
    # from what a model is shown, so a model cannot have one to send, and one of them can be an ordinary word a
    # portal's own URL needs ("json").
    if any(redactor.secrets(text, also=False) != text for text in (url, *read)) or (query and redactor.closed(path)):
        return None, SECRET  # a model is not a way to send one of this run's secrets to the portal
    return sent, None


def written(document, redactor, depth=MAX_DEPTH) -> str:
    """A decoded JSON document written out again with this run's secrets removed from every string, names
    included, and every decimal as the portal wrote it (0.10000000000000001 is not 0.1 to a question that
    counts different values). Raises ValueError when it nests deeper than this tool walks, or holds a
    number JSON cannot carry."""
    if isinstance(document, str):
        return json.dumps(redactor.secrets(document), ensure_ascii=False)
    if isinstance(document, jsonio.Written):
        return document.text
    if isinstance(document, (dict, list)):
        if depth <= 0:
            raise ValueError("nested too deep")
        if isinstance(document, list):
            return "[" + ", ".join(written(item, redactor, depth - 1) for item in document) + "]"
        return "{" + ", ".join(f"{written(name, redactor)}: {written(item, redactor, depth - 1)}"
                               for name, item in document.items()) + "}"
    return json.dumps(document, allow_nan=False)


def as_json(text, redactor):
    """JSON text as it is shown: decoded, cleaned, and written out again, so that no secret survives as
    an escape (a "\\/" for a slash, a "\\u" for a letter). None when it is not JSON that can be shown so."""
    document = jsonio.loads(text.encode("utf-8", "replace"), exact=True)
    if document is jsonio.INVALID:
        return None
    try:
        return written(document, redactor)
    except (ValueError, RecursionError):
        return None


def _is_json(response) -> bool:
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media == "application/json" or media.endswith("+json")


def _text(response):
    """The body as text, or None when it is not text to show."""
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    textual = not media or media in MEDIA or media.startswith("text/") or media.endswith(("+json", "+xml"))
    if response.undecoded or not textual or b"\x00" in response.body:
        return None
    for trim in range(4 if response.truncated else 1):
        # A body cut at the byte cap can end inside a character: that character goes, not the whole preview.
        try:
            return response.body[:len(response.body) - trim].decode("utf-8")
        except UnicodeDecodeError:
            continue
    return None


def _media(response) -> str:
    media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media if media in MEDIA else "other"


class FetchTools(Tools):
    def __init__(self, fetcher, adapter, redactor, refused=None):
        self._fetcher, self._adapter, self._redactor = fetcher, adapter, redactor
        self.refused = Refused() if refused is None else refused  # identifiers this client was refused, shared with the run

    def definitions(self) -> list:
        return [{"name": NAME, "description": (
            "Request a URL on the portal with GET and return what comes back. Only the portal's own address is "
            f"requested: {self._fetcher.origin}. A redirect is not followed: its target is returned."),
            "schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"],
                       "additionalProperties": False}}]

    def _target(self, response):
        """Where a redirect points, as a full URL with this run's secrets removed, then cut: in that order, so a
        secret is never left as a piece at the cut, and a relative target is read as the URL it means."""
        location = response.headers.get("location")
        if not isinstance(location, str) or not location:
            return None
        try:
            full = urljoin(response.url, location)
            parts = urlsplit(full)
        except ValueError:
            return None
        if parts.query and self._redactor.closed(parts.path):
            # Read as a URL, not as text: a quote in a query ends a URL for the redactor and not for a server.
            full = full.split("?", 1)[0] + "?REDACTED"
        return self._redactor.secrets(full)[:MAX_LOCATION]

    def run(self, name, arguments, until) -> Result:
        if name != NAME:
            raise KeyError(name)
        if set(arguments) != {"url"}:
            return Result(refusal=BAD_URL)
        url, refusal = destination(arguments["url"], self._fetcher.origin, self._redactor)
        if refusal is not None:
            return Result(refusal=refusal)
        target = parse_url(url)[1]
        got = self._fetcher.fetch(url, purpose=PURPOSE, max_bytes=MAX_BODY, task=True, until=until,
                                  auth_answer=self._adapter.auth_answer if self._adapter.marked(target) else None)
        if got.outcome == "robots-disallowed" and self._adapter.api_path(target):
            # robots.txt keeps this client from the portal's API: from here on no server is asked to go there for it.
            self._fetcher.portal_api_disallowed = True
        if got.outcome == "auth-required":
            # Nor is a server asked for what this client was refused. Where the refusal cannot be put to one
            # dataset or table (a query that names its table inside itself), every one is held refused.
            names = self._adapter.named(target)
            self.refused.update(names)
            self.refused.everything = self.refused.everything or not names
        if got.outcome in STOPS:
            return Result(stop=STOPS[got.outcome])
        if got.outcome in NOT_REQUESTED:
            return Result(refusal=NOT_REQUESTED[got.outcome])
        if got.outcome != "fetched":
            return Result(note=SAID.get(got.outcome, SAID["error"]), error=True)
        response = got.response
        line = f"HTTP {int(response.status)}, media type {_media(response)}"
        if 300 <= response.status < 400:
            return Result(note=f"{line}. A redirect, not followed. Its target, if it gave one, follows.",
                          data=self._target(response))
        body = _text(response)
        if body is not None and _is_json(response):
            body = as_json(body, self._redactor)
            if body is None:
                # Cut short, or not JSON after all: text that says it is JSON is shown decoded or not at all.
                failed = response.status >= 400
                return Result(error=failed, note=f"{line}. The body is not JSON this tool could read whole "
                              f"({len(response.body)} bytes{', cut' if response.truncated else ''}). Ask for less at a time.")
        if body is None:
            return Result(note=f"{line}. The body is not text this tool shows ({len(response.body)} bytes).")
        return Result(note=f"{line}{', cut to its first bytes' if response.truncated else ''}.", data=body,
                      error=response.status >= 400)
