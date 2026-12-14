"""The shared fetcher: every HTTP request the tool makes goes through here.

Enforces, per hop: URL and origin policy, the refusal latch, robots rules, the
request budget, pacing, the address policy, connection to a vetted address, a
whole-hop deadline and a size cap. Nothing is retried.
"""

import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import zlib
from html.parser import HTMLParser
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from . import USER_AGENT, __version__, mcpbroker, mcpstdio, netpolicy, robots, sse
from .netpolicy import AddressBlocked, Origin, UrlError
from .redact import Redactor
from .requestlog import RequestLog

REDIRECTS = frozenset({301, 302, 303, 307, 308})
MAX_INTERIM = 5  # 1xx responses skipped before the final one
REFUSAL_STATUSES = frozenset({401, 403, 429})
# Below this interval a run is only paced faster against loopback addresses.
PACING_FLOOR = 1.0
# "Authentication required" answers one origin may give before it is stopped anyway.
MAX_JUDGED = 2000  # robots decisions remembered per origin
CRAWL_DELAY_CAP = 10.0  # the longest robots.txt crawl-delay that is followed in full
MAX_AUTH_ANSWERS = 3
AUTH_STATUSES = frozenset({401, 403})
AUTH_BODY_MAX = 64 * 1024

# The JSON-RPC methods the MCP path sends. `tools/call` is not among them.
# Which generation of the protocol to speak: `auto` asks the server (one discovery request, then the
# handshake if the server is of the older kind); the others speak one generation and never the other.
MCP_GENERATIONS = ("auto", "handshake", "stateless")
MCP_GENERATION = "auto"
MCP_METHODS = frozenset({"initialize", "notifications/initialized", "tools/list", mcpbroker.DISCOVER})
# The methods a request of the stateless generation may be: its `_meta` rides on these and on nothing else.
MCP_STATELESS_METHODS = frozenset({mcpbroker.DISCOVER, "tools/list", "tools/call"})
MCP_BODY_MAX = 64 * 1024  # a message this client sends
MCP_DROPPED_MAX = 4096  # a body that is read only to be dropped
MCP_HEADERS_MAX = 64 * 1024  # the status line and headers of one response
MCP_ECHO = "session-id-repeated"  # not a number, a date or a listed word: the redactor reduces it
_QUERY_WORD = re.compile(r"[A-Za-z0-9_.~/\-]+")  # a run of characters a code is written in ("+" is a space, "=" a divider)
_TOKEN_LIKE = re.compile(r"[^a-z]")  # anything but lower-case letters: not an ordinary word
MCP_TRAILING_MAX = 16  # events after an answer that are kept
MCP_DRAIN_MAX = 64 * 1024  # bytes read after an answer for the stream to end; each read waits at most the I/O timeout
MCP_CALL = "tools/call"  # sent only as a ticket the grant issued
MCP_ENDPOINT_LABEL = "mcp-endpoint"
MCP_ACCEPT = "application/json, text/event-stream"
# Response headers an MCP log entry may show: none that carries a URL or free text.
MCP_LOG_HEADERS = ("content-type", "content-length", "retry-after", "cf-mitigated", "x-amzn-waf-action")
MCP_LOG_MEDIA = ("application/json", "text/event-stream", "text/html", "text/plain")
_MCP_HEADER_VALUE = re.compile(r"[!-~]{1,256}\Z")


def www_authenticate_only(status, document) -> bool:
    """An `auth_answer` that recognises no JSON error body: only a 401 with
    WWW-Authenticate counts."""
    return False

# Vendor interstitial markers, looked for in the first 8 KiB of an HTML body on
# a status that is neither 2xx nor a redirect.
CHALLENGE_MARKERS = (
    b"<title>just a moment",
    b"cdn-cgi/challenge-platform",
    b"_incapsula_resource",
    b"captcha-delivery.com",
    b"px-captcha",
    b"sec-cp-challenge",
)
# On a 2xx only this one counts, and only as a resource a small page loads:
# ordinary pages embed the other vendors' scripts, or mention the name in text.
CHALLENGE_MARKER_2XX = "_incapsula_resource"


class _ResourceFinder(HTMLParser):
    """Finds a script or iframe whose real `src` attribute loads the marker."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = False

    def handle_starttag(self, tag, attrs):
        if tag not in ("script", "iframe"):
            return
        if tag == "iframe" and any(name == "srcdoc" for name, _ in attrs):
            return  # srcdoc is what the frame shows; its src is not loaded
        # The fragment is never sent, so a marker there loads nothing.
        self.found = self.found or any(name == "src" and value and CHALLENGE_MARKER_2XX in value.split("#", 1)[0].lower()
                                       for name, value in attrs)


def _loads_challenge_resource(body: bytes) -> bool:
    finder = _ResourceFinder()
    try:
        finder.feed(body.decode("latin-1"))
        finder.close()
    except Exception:  # the parser's own failure on hostile markup is not a signal
        return finder.found
    return finder.found
CHALLENGE_SCAN = 8192
CHALLENGE_2XX_MAX = 4096


@dataclass(frozen=True)
class Limits:
    max_requests: int = 60  # per origin, every hop counted
    min_interval: float = 1.0  # seconds between requests to one origin
    max_redirects: int = 5
    max_bytes: int = 5 * 1024 * 1024
    hop_timeout: float = 30.0  # resolution, connect, TLS, headers and body together
    io_timeout: float = 10.0  # longest wait for any single socket operation


def _codelike(word) -> bool:
    """Whether a word from a query value reads as a code and not as an ordinary word: digits beside letters,
    a capital, or great length; all digits only when long."""
    if len(word) < 4:
        return False
    if word.isdigit():
        return len(word) >= 8
    return len(word) >= 16 or any(c.isdigit() for c in word) or any(c.isupper() for c in word)


@dataclass(frozen=True)
class McpLimits:
    max_requests: int = 80  # every POST and DELETE: nested replies and the teardown included
    max_connects: int = 100  # dial attempts
    max_messages: int = 200  # JSON bodies and events with data, received
    max_message_bytes: int = 1024 * 1024
    max_stream_bytes: int = 4 * 1024 * 1024  # one response, beneath HTTP framing
    session_seconds: float = 300.0  # from the first request, for everything


MODEL_ENDPOINT_LABEL = "model-endpoint"
MODEL_HEADERS = ("x-api-key", "anthropic-version", "authorization")  # all a target may supply
MODEL_KEY_HEADERS = ("x-api-key", "authorization")
MODEL_LOG_MEDIA = ("application/json", "text/event-stream", "text/html", "text/plain")
MODEL_RETRYABLE = frozenset({429, 500, 502, 503, 504, 529})
MODEL_RETRY_AFTER_MAX = 60  # seconds a provider may ask this client to wait
MODEL_BACKOFF_MAX = 30.0
MODEL_BODY_MAX = 2 * 1024 * 1024  # a request this client sends
MODEL_ERROR_MAX = 64 * 1024  # the body of an answer that is not a success
MODEL_KEY_MIN = 8  # the redactor does not hold a shorter value
MODEL_ADDRESSES = 2  # tried for one request
_MODEL_HEADER_VALUE = re.compile(r"[ -~]{1,4096}\Z")


@dataclass(frozen=True)
class ModelTarget:
    """Where model traffic goes and what it carries: one URL, the provider's own headers, and the key
    inside them. `local` allows a private or loopback address, and plain http to loopback alone."""

    url: str
    headers: tuple = ()  # (name, value) pairs
    key: str = None
    local: bool = False


@dataclass(frozen=True)
class ModelLimits:
    max_requests: int = 400  # every post that reaches the budget, sent or not
    max_connects: int = 800  # dial attempts
    call_seconds: float = 60.0  # one post, once any wait before it (a provider's, or this client's backoff) is over: resolving to reading
    max_response_bytes: int = 4 * 1024 * 1024


@dataclass
class ModelHop:
    """Outcome is one of: answered, http-status, auth, rate-limited, redirect-refused,
    too-large, deadline, error, blocked-address, budget, closed. `detail` is one of a fixed list."""

    outcome: str
    status: int = None
    body: bytes = None  # whole, for `answered` and `http-status`
    detail: str = ""
    seq: int = None
    address: str = None
    size: int = 0
    sent: bool = False  # the request was written whole: a provider may have run it
    logged: dict = field(default_factory=dict)  # what of the response headers is written, derived


@dataclass
class _ModelState:
    origin: Origin
    target: str
    logged_url: str
    headers: tuple
    local: bool
    key: object = None  # a pattern that finds the key, plain or percent-escaped
    ports: frozenset = frozenset()  # of every other origin this run requests
    taken: bool = False
    closed: str = None  # why the channel sends nothing more
    used: int = 0
    connects: int = 0
    failures: int = 0  # in a row
    not_before: float = None  # no request before this time


class ModelChannel:
    """The one way to the model provider. It takes no URL, method or header: a
    body is posted to the target the fetcher was built with, and nowhere else."""

    def __init__(self, fetcher):
        self._post = fetcher._model_post
        self._holds = fetcher._model_holds_key

    def post(self, body, until=None) -> ModelHop:
        """`until` is an absolute time (the fetcher's clock) this request must not outlive."""
        return self._post(body, until)

    def holds_key(self, text) -> bool:
        """Whether a text holds the key this channel sends. The key itself is not given out."""
        return self._holds(text)


def _local_host(host) -> bool:
    return host == "localhost" or (netpolicy._as_ip(host) is not None and netpolicy.is_loopback(host))


@dataclass
class McpHop:
    """Outcome is one of: answered, accepted, ended, http-status, auth-required,
    refused, refused-earlier, redirect-refused, stream-ended, too-large, budget,
    deadline, blocked-address, closed, error. `detail` is one of a fixed list."""

    outcome: str
    status: int = None
    body: bytes = None  # a JSON body, whole and unparsed
    session: str = None  # the Mcp-Session-Id header as it came: a secret, not validated
    detail: str = ""
    seq: int = None
    address: str = None
    size: int = 0
    headers: dict = field(default_factory=dict)
    trailing: list = field(default_factory=list)  # events the stream held after the answer: untrusted
    trailing_cut: bool = False  # the stream was not read to a clean end, or held more events than are kept
    sent: bool = False  # the request was written to the connection
    unread: bool = False  # an error page was longer than the part that was looked at


@dataclass
class _McpState:
    origin: Origin
    target: str
    logged_url: str
    taken: bool = False
    closed: str = None  # why the channel sends nothing more
    used: int = 0
    connects: int = 0
    messages: int = 0
    started: float = None
    pinned: str = None  # the address the session is held with
    outer: list = field(default_factory=list)  # deadlines of the hops a nested request runs inside


class McpChannel:
    """The one way to the MCP endpoint. It takes no URL and sends only the
    methods in MCP_METHODS, a response to a server's request, and a DELETE."""

    def __init__(self, fetcher):
        self._fetcher = fetcher
        self.generation = fetcher.mcp_generation

    def post(self, message, *, protocol_version=None, session=None, sink=None, probe=False) -> McpHop:
        """Send one JSON-RPC message. `sink(data, hop)` gets each message of an
        event-stream answer: True ends the read as answered, False reads on, and
        anything else ends it as stopped by the client."""
        return self._fetcher._mcp_exchange("POST", message, protocol_version, session, sink)

    def end(self, session, protocol_version=None) -> McpHop:
        return self._fetcher._mcp_exchange("DELETE", None, protocol_version, session, None)

    # -- the grant: what a paired profile lets this channel call ---------------

    def listed(self, tools) -> None:
        """Give the complete tool list to the grant, if a profile was paired."""
        if self._fetcher._mcp_grant is not None:
            self._fetcher._mcp_grant.listed(tools)

    def lapse(self, reason) -> None:
        if self._fetcher._mcp_grant is not None:
            self._fetcher._mcp_grant.lapse(reason)

    def capability(self, capability):
        """The grant's account of a capability (`mcpbroker.Grant.capability`), or None with no profile."""
        return None if self._fetcher._mcp_grant is None else self._fetcher._mcp_grant.capability(capability)

    def authorise(self, capability, inputs) -> dict:
        """The `params` of the one `tools/call` the grant now permits, or
        `mcpbroker.Denied`. `post` sends that request and no other call."""
        if self._fetcher._mcp_grant is None:
            raise mcpbroker.Denied("no-profile")
        return self._fetcher._mcp_grant.authorise(capability, inputs)


@dataclass
class Response:
    url: str
    status: int
    headers: dict  # lower-case names; raw values, never written without redaction
    body: bytes
    truncated: bool
    range_honoured: bool = False
    redirects: int = 0
    undecoded: bool = False  # the body has a content coding the fetcher does not decode


@dataclass
class FetchResult:
    """Outcome is one of: fetched, refused, refused-earlier, robots-disallowed,
    robots-unreachable, off-origin, budget, blocked-address, blocked-url,
    too-many-redirects, auth-required, error; and for a task request also
    robots-unread and deadline."""

    outcome: str
    response: Response = None
    detail: str = ""
    seqs: list = field(default_factory=list)
    last_origin: Origin = None  # the origin of the hop that ended the call


@dataclass
class _OriginState:
    used: int = 0
    last_request: float = None
    stopped: tuple = None  # (outcome for later calls, detail)
    rules: robots.Rules = None
    robots_started: bool = False
    robots_status: str = "not-fetched"
    robots_body: bytes = None  # kept to answer what the file says to other agents
    robots_cut: bool = False
    token_rules: dict = field(default_factory=dict)  # named agents' rules, parsed when asked about
    unnamed_rules: robots.Rules = None  # the rules every agent the file does not name shares
    judged: list = field(default_factory=list)  # (purpose, request target, allowed) for each robots decision
    interval: float = None  # the pacing interval last applied, once an address was checked
    floored: bool = False  # an address that is not loopback was seen: the floor holds for the run
    address_refused: bool = False  # the origin's name has resolved to an address this tool does not connect to
    auth_answers: int = 0
    auth_denied: dict = field(default_factory=dict)  # request target -> status that asked for authentication


class _Deadline(Exception):
    pass


class _OverLimit(OSError):
    pass


class _ConnectBudget(OSError):
    pass


class _LimitedReader:
    """Caps the bytes http.client can pull from the socket for one response.

    http.client reads a chunk of any declared size in one call (a negative size
    means "everything"), so the body cap has to be enforced beneath it.
    """

    def __init__(self, fp, limit: int):
        self._fp = fp
        self._left = limit
        self.line_hit_eof = False  # a readline returned nothing: the stream ended mid-structure

    def reset(self, limit: int) -> None:
        """Start a new allowance: the headers are read, the body has its own."""
        self._left = limit

    def _allow(self, n):
        if self._left <= 0:
            raise _OverLimit("the response exceeded the size limit")
        return self._left if n is None or n < 0 or n > self._left else n

    def _took(self, data):
        self._left -= len(data)
        return data

    def read(self, n=-1):
        return self._took(self._fp.read(self._allow(n)))

    def read1(self, n=-1):
        return self._took(self._fp.read1(self._allow(n)))

    def readline(self, n=-1):
        line = self._took(self._fp.readline(self._allow(n)))
        if not line.endswith(b"\n"):
            self.line_hit_eof = True
        return line

    def readinto(self, buffer):
        count = self._fp.readinto(memoryview(buffer)[: self._allow(len(buffer))])
        self._left -= count or 0
        return count

    def peek(self, n=0):
        return self._fp.peek(n)

    def flush(self):
        return self._fp.flush()

    def close(self):
        return self._fp.close()

    @property
    def closed(self):
        return self._fp.closed


class _Response(http.client.HTTPResponse):
    def __init__(self, sock, *, owner, limit, **kwargs):
        super().__init__(sock, **kwargs)
        self.fp = _LimitedReader(self.fp, limit)
        self._owner = owner
        self._last_status = None

    def begin(self):
        try:
            for _ in range(MAX_INTERIM + 1):
                super().begin()
                if self.fp.line_hit_eof:
                    # http.client takes end-of-stream as the end of the headers; it is not.
                    raise http.client.HTTPException("the headers ended without a blank line")
                if not 100 < self.status < 200 or self.status == 101:
                    break
                # An interim response (103 Early Hints): the real one follows.
                self.headers = self.msg = None
        except http.client.HTTPException:
            self._remember("parse")
            raise
        except OSError:
            self._remember("io")
            raise
        if 100 <= self.status < 200:
            raise http.client.HTTPException("no final response")

    def _read_status(self):
        # http.client calls this for every status line, interim ones included.
        result = super()._read_status()
        self._last_status = result[1]
        self._owner.status_read()
        return result

    def _remember(self, kind):
        # A status line was read (possibly an interim one) but its headers, or
        # the final response after it, were not.
        if self._last_status is not None:
            self._owner.header_failure = (self._last_status, kind)


class _PinnedConnection(http.client.HTTPConnection):
    """Connects to a numeric address that was vetted; the host is used only for
    the Host header and, over TLS, for SNI and certificate verification."""

    def __init__(self, host, port, *, addresses, dial, timeout, time_left, read_limit, context=None):
        super().__init__(host, port, timeout=timeout)
        self.response_class = lambda sock, **kwargs: self._made(_Response(sock, owner=self, limit=read_limit, **kwargs))
        self._response = None
        self.header_failure = None  # (status, "parse" or "io") when headers could not be read
        self._addresses = list(addresses)
        self._dial = dial
        self._io_timeout = timeout
        self._after_status = None
        self._time_left = time_left
        self._context = context
        self.address = None
        self.aborted = False
        # Our own references: http.client drops `self.sock` once a response that
        # closes the connection has been started, while the body is still being read.
        self._raw_sock = None
        self._live_sock = None

    def connect(self):
        error = None
        for address in self._addresses:
            remaining = self._time_left()
            if remaining <= 0 or self.aborted:
                raise _Deadline()
            try:
                sock = self._dial(address, self.port, min(self._io_timeout, remaining))
            except OSError as exc:
                error = exc
                continue
            self.address = address
            self._raw_sock = sock
            if self.aborted:
                sock.close()
                raise _Deadline()
            if self._context is not None:
                try:
                    # Publish the TLS socket before the handshake so the watchdog can cut it off.
                    sock = self._context.wrap_socket(sock, server_hostname=self.host, do_handshake_on_connect=False)
                    self._live_sock = sock
                    sock.do_handshake()
                except BaseException:
                    sock.close()
                    raise
            self.sock = self._live_sock = sock
            return
        raise error if error is not None else OSError("no address to connect to")

    def _made(self, response):
        self._response = response
        return response

    def wait(self, seconds, after_status=None) -> None:
        """From here a single read may take this long. For a reply that is silent until it is whole (a model's):
        connecting and writing keep the limit the connection was made with. With `after_status`, that is the
        limit again once a status line is read: the headers follow it at once or not at all."""
        self._after_status = after_status
        if self._live_sock is not None:
            self._live_sock.settimeout(seconds)

    def status_read(self) -> None:
        if self._after_status is not None and self._live_sock is not None:
            self._live_sock.settimeout(self._after_status)

    def finish(self) -> None:
        """Close the connection and the response read from it. http.client keeps no hold on a response that ends
        with its connection, and closing the connection leaves that response's reader, and the socket under it,
        open until the response is read to its end or collected."""
        response, self._response = self._response, None
        try:
            if response is not None:
                response.close()
        finally:
            self.close()

    def abort(self):
        """Called by the watchdog at the deadline: wake any blocked socket call."""
        self.aborted = True
        for sock in (self._live_sock, self._raw_sock):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


WAIVED_DETAIL = "robots.txt disallows this request; it was made as asked with --test-disallowed-api"


class Fetcher:
    def __init__(self, target_url, *, allow_origins=(), allow_private=False, limits=None, redactor=None,
                 log=None, resolver=None, dial=None, sleep=time.sleep, monotonic=time.monotonic, ca_file=None,
                 mcp_endpoint=None, mcp_limits=None, mcp_hide_path=False, mcp_profile=None, mcp_command=None,
                 mcp_generation=None, model=None, model_limits=None, mcp_max_calls=None, robots_waived=()):
        self.origin, _ = netpolicy.portal_url(target_url)  # no query, no credential: refused before anything else
        self.base_path = netpolicy.base_path(target_url)  # of the URL as given: "" for the root of the host
        self.allowed = {self.origin} | {netpolicy.parse_origin(o) for o in allow_origins}
        self.allow_private = bool(allow_private)
        self.limits = limits or Limits()
        self.redactor = redactor or Redactor()
        self.log = log or RequestLog(self.redactor)
        self._resolver = resolver or netpolicy.system_resolver
        self._dial = dial or netpolicy.dial
        self._sleep = sleep
        self._monotonic = monotonic
        self._context = ssl.create_default_context()
        if ca_file:
            # Trusted in addition to the system's authorities (a fixture's test certificate).
            self._context.load_verify_locations(cafile=ca_file)
        self._states: dict = {}
        self._address_last: dict = {}  # address -> when the last request to it ended
        self.mcp_limits = mcp_limits or McpLimits()
        self._mcp = None
        self._mcp_grant = None
        self._mcp_command, self._mcp_stdio = mcp_command, None
        # Purposes whose request robots.txt does not stop (--test-disallowed-api): the operator's word that the
        # portal's API may be tested though the file asks agents not to use it. See `_run` for how little that is.
        self.robots_waived = frozenset(robots_waived)
        self.robots_waived_sent = 0  # requests made that the portal's robots.txt disallows
        self.portal_api_disallowed = False  # set by the run once robots.txt has stopped one of its own API requests
        self.mcp_until = None  # an absolute time, set by a task run: nothing is written to the MCP server past it
        self.run_until = None  # the same for the portal: every request, a check's own included, ends by it
        calls = {} if mcp_max_calls is None else {"max_calls": mcp_max_calls}
        self.mcp_generation = MCP_GENERATION if mcp_generation is None else mcp_generation
        if self.mcp_generation not in MCP_GENERATIONS:
            raise ValueError("the MCP generation is auto, handshake or stateless")
        if mcp_command is not None and mcp_endpoint is not None:
            raise ValueError("an MCP server is reached by an endpoint or by a command, not both")
        if mcp_profile is not None and mcp_endpoint is None and mcp_command is None:
            raise ValueError("a profile is paired with an MCP endpoint or command")
        if mcp_command is not None:
            # What the operator supplied is not written: the arguments, and the values of the variables passed by name.
            supplied = list(mcp_command.argv[1:]) + [mcp_command.env[name] for name in mcp_command.passed]
            # ... and the value of a flag written `--name=value`, which a program may hand back on its own.
            supplied += [arg.split("=", 1)[1] for arg in mcp_command.argv[1:] if "=" in arg]
            for value in supplied:
                self.redactor.register_secret(value)
            # ... nor repeated by the program as a tool's name, however short.
            self._mcp_pieces = frozenset(piece for piece in supplied if piece)
            if mcp_profile is not None:
                self._mcp_grant = mcpbroker.Grant(mcp_profile, portal_origin=str(self.origin), portal_requested=self._origin_bound,
                                                  **calls)
        if mcp_endpoint is not None:
            origin, target = netpolicy.parse_url(mcp_endpoint)
            if origin.scheme != "https" and not self.allow_private:
                raise UrlError("a plain http MCP endpoint is only requested with --allow-private")
            if (origin, target.split("?", 1)[0]) == (self.origin, netpolicy.parse_url(target_url)[1].split("?", 1)[0]):
                # The portal's page is written with its path; the endpoint's may be a credential.
                raise UrlError("the portal URL and the MCP endpoint are the same address")
            parts = urlsplit(mcp_endpoint)
            secrets = [value for _, value in parse_qsl(parts.query, keep_blank_values=True)] + [parts.password]
            path = target.split("?", 1)[0]
            pieces = {form for piece in path.split("/") if piece for form in (piece, unquote(piece))}
            if mcp_hide_path:
                # Wherever else the path turns up (a link, a redirect), it is not written. Of its segments,
                # only those that read as a token: an ordinary word ("server", "tools") is this tool's to use.
                secrets += [path, path.strip("/")] + [piece for piece in pieces if _TOKEN_LIKE.search(piece) or len(piece) >= 16]
            for secret in secrets:
                self.redactor.register_secret(secret)
            # Logged as its origin and a fixed label: an endpoint's path or query can be a credential.
            self._mcp = _McpState(origin, target, f"{origin}/{MCP_ENDPOINT_LABEL}")
            self._mcp_hidden = bool(mcp_hide_path)
            if mcp_profile is not None:
                # Made here, for this endpoint and this portal origin, and never handed in or replaced.
                self._mcp_grant = mcpbroker.Grant(mcp_profile, str(self.origin), portal_requested=self._origin_bound, **calls)
            # What of the address must not come back as a tool's name, however short: the query's values,
            # a query token with no "=", and the segments of a hidden path.
            bare = {form for token in parts.query.split("&") if "=" not in token for form in (token, unquote(token))}
            values = {value for _, value in parse_qsl(parts.query, keep_blank_values=True)}
            # ... and every run of token characters inside a value, read with ";" as a separator too and with
            # escapes undone: "v=1;key=CODE" and "key=CODE%3Bx" both hold CODE, which a server can repeat alone.
            # Only what reads as a code: "open data portal" and "datasets,search" are ordinary words, which a
            # tool may be named with and a report must be free to print. "=" divides too, so the body of a
            # padded code ("c2Vj...NA==") is one of the words.
            words = {word for value in values | bare for word in _QUERY_WORD.findall(unquote(value)) if _codelike(word)}
            for token in bare | {word for word in words if len(word) >= 6}:
                self.redactor.register_secret(token)
            values |= words
            if parts.query:
                # A link or redirect to the endpoint shows none of its query, whatever the parameter is called.
                self.redactor.close_query(path)
            self._mcp_pieces = frozenset(piece for piece in (pieces if mcp_hide_path else set()) | bare | values if piece)

        # Wherever this run's secrets are removed from what is shown on, so are the endpoint's short pieces.
        self.redactor.also(self.mcp_unpieced)
        self.model_limits = model_limits or ModelLimits()
        self._model = self._model_state(model) if model is not None else None

    def _model_state(self, model) -> _ModelState:
        """The model target, checked whole before anything is requested of anyone."""
        url = model.url
        origin, target = netpolicy.parse_url(url)
        if "@" in url or "?" in url or "#" in url:
            raise UrlError("the model endpoint takes no user name, query or fragment")
        if origin.scheme != "https" and not (model.local and (not origin.is_ip or netpolicy.is_loopback(origin.host))):
            raise UrlError("a plain http model endpoint is only requested on this machine, and only when it was "
                           "said to be local")
        others = list(self.allowed) + ([self._mcp.origin] if self._mcp is not None else [])
        for other in others:
            # A key is not sent to a host this run also treats as untrusted, whatever the scheme or port.
            # Two services on this machine are told apart by their ports.
            # "localhost", 127.0.0.1 and ::1 are one machine under three names.
            local = _local_host(origin.host) and _local_host(other.host)
            if (other.host == origin.host or local) and not (local and other.port != origin.port):
                raise UrlError("the model endpoint is on a host this run also requests as a portal or an MCP server")
        names = [name.lower() if isinstance(name, str) else None for name, _ in model.headers]
        if len(set(names)) != len(names) or any(name not in MODEL_HEADERS for name in names):
            raise UrlError("a model endpoint takes x-api-key, anthropic-version and authorization, each once")
        if any(not (isinstance(value, str) and _MODEL_HEADER_VALUE.match(value)) for _, value in model.headers):
            raise UrlError("a model endpoint's header holds a character that cannot be sent")
        keyed = [value for name, value in model.headers if name.lower() in MODEL_KEY_HEADERS]
        if model.key is None:
            if keyed:
                raise UrlError("a model endpoint's credential header needs its key named beside it")
        elif not (isinstance(model.key, str) and len(model.key) >= MODEL_KEY_MIN and not any(c.isspace() for c in model.key)
                  and keyed
                  and all(model.key in value for value in keyed)):
            raise UrlError(f"a model key is at least {MODEL_KEY_MIN} characters with no space among them, and is carried "
                           "in a credential header")
        self.redactor.register_secret(model.key)  # alone: "Bearer <key>" is then covered wherever the key turns up
        # The key as it may come back: as it is, or with any of its characters written as a percent escape.
        pattern = None if model.key is None else re.compile("".join(
            "(?:" + re.escape(c) + "|" + "".join(f"%(?i:{byte:02x})" for byte in c.encode("utf-8")) + ")" for c in model.key))
        return _ModelState(origin, target, f"{origin}/{MODEL_ENDPOINT_LABEL}",
                           tuple((name.lower(), value) for name, value in model.headers), bool(model.local), pattern,
                           ports=frozenset(other.port for other in others))

    # -- public -----------------------------------------------------------

    def model_channel(self):
        """The channel to the model provider, given out once."""
        if self._model is None or self._model.taken:
            raise RuntimeError("there is no model endpoint, or its channel was already taken")
        self._model.taken = True
        return ModelChannel(self)

    def fetch(self, url, *, purpose, accept=None, max_bytes=None, ranged=False, method="GET",
              extra_safe=(), auth_answer=None, task=False, until=None) -> FetchResult:
        """Request a URL. GET and HEAD only; nothing is retried.

        `extra_safe` names query parameters of `url` that the caller built and
        knows to be public, so the log may show them; it is not applied to
        redirect targets.

        `task` is a request a model asked for. It is one request: to the portal's
        own origin and no other, with no redirect followed and no robots.txt
        fetched for it (the rules the run already read are applied; with none
        read, nothing is sent). What stops every request is reported before what
        is true of this URL alone. `until` is an absolute time it must not outlive.

        `auth_answer` marks a request where the application may answer that
        authentication is required (an API endpoint). It is called with the
        status and the parsed JSON body and says whether that body is the
        platform's own authorisation error. Such an answer gives the outcome
        `auth-required` and does not stop the origin, within the limits in
        `_auth_candidate` and `_is_auth_answer`. The marking covers `url`
        itself, not a redirect target. A URL that gave that answer is not
        requested again in the run, by any caller.
        """
        if method not in ("GET", "HEAD"):
            raise ValueError("the fetcher only sends GET and HEAD")
        if task and method != "GET":
            raise ValueError("a task request is a GET")
        if accept is not None and not (0 < len(accept) <= 200 and all(" " <= c <= "~" for c in accept)):
            raise ValueError("invalid Accept value")
        cap = self.limits.max_bytes if max_bytes is None else max(0, min(int(max_bytes), self.limits.max_bytes))
        if auth_answer is not None and not callable(auth_answer):
            raise ValueError("auth_answer must be callable")
        return self._run(url, purpose, accept or "*/*", cap, bool(ranged), method, tuple(extra_safe), discovery_for=None,
                         auth_answer=auth_answer, task=bool(task),
                         until=until if task and until is not None else self.run_until)

    def upper_bound(self) -> int:
        """The most requests this run can send."""
        return self.limits.max_requests * len(self.allowed) + (
            self.mcp_limits.max_requests if self._mcp or self._mcp_command is not None else 0)

    def mcp_channel(self):
        """The channel to the MCP endpoint or program, given out once."""
        if self._mcp_command is not None:
            if self._mcp_stdio is not None:
                raise ValueError("the MCP channel was already taken")
            self._mcp_stdio = mcpstdio.StdioChannel(self, self._mcp_command)
            return self._mcp_stdio
        if self._mcp is None:
            raise ValueError("no MCP endpoint was given")
        if self._mcp.taken:
            raise ValueError("the MCP channel was already taken")
        self._mcp.taken = True
        return McpChannel(self)

    def model_summary(self):
        """How much of the model path's caps was used: every request charged, written or not. None without one."""
        m = self._model
        return None if m is None else {"requests": m.used, "connects": m.connects, "closed": m.closed}

    def _portal_requested(self, api=True):
        """Why this tool would not request the portal's origin now, as a fixed word, or None when it would: its
        scheme is one it sends to, nothing (a refusal, robots.txt out of reach) has stopped requests to it, its
        name has not been seen to resolve to an address this tool refuses, and its request budget is not spent.
        The server resolves the name for itself: that much cannot be held to here."""
        state = self._states.get(self.origin)
        if api and self.portal_api_disallowed:
            return "portal-robots"  # robots.txt keeps this tool from the portal's API: no server is asked to go there for it
        if not (self.origin.scheme == "https" or self.allow_private):
            return "portal-not-requested"
        if state is not None and (state.stopped is not None or state.address_refused):
            return "portal-not-requested"
        if state is not None and state.used >= self.limits.max_requests:
            return "portal-budget"  # a cap, and said as one
        return None

    def _origin_bound(self):
        """Why a tool that takes the portal's address is not called now, or None. A grant hands such a tool the
        portal's origin and nothing more. For a portal under a path that is another address: a server given it
        would ask the root of the host, which may be another installation and is judged by other robots.txt
        rules than the requests this run made. So no such call is made where the target had a path, wherever
        the platform was then found."""
        if self.origin_never_sent():
            return "portal-under-path"  # its own word, before any other: the report then says the path is why
        return self._portal_requested()

    def origin_never_sent(self) -> bool:
        """Whether no call of this run hands a server the portal's origin: the target URL had a path
        (`_origin_bound`). Known before any request, and it does not change."""
        return bool(self.base_path)

    def portal_stop(self, api=True):
        """As `_portal_requested`, for a call a model asked for: and a robots.txt that was never read for the
        portal is no permission either. With `api` unset, what robots.txt says of the API is left out: the
        question is then whether any path of the portal may be asked for."""
        state = self._states.get(self.origin)
        if state is None or not state.robots_started:
            return "portal-robots"
        return self._portal_requested(api)

    def mcp_room(self):
        """Why no further tool call can be made of the MCP server, as a fixed word, or None when one can."""
        grant, summary = self._mcp_grant, self.mcp_summary()
        if grant is not None and grant.calls >= grant._max_calls:
            return "mcp-calls"
        if summary is not None and (summary["requests"] >= self.mcp_limits.max_requests
                                    or summary["messages"] >= self.mcp_limits.max_messages
                                    or summary["connects"] >= self.mcp_limits.max_connects):
            return "mcp-requests"  # any cap of the path: the next call would be refused before it was written
        m = self._mcp
        if m is not None and m.started is not None and self._monotonic() >= m.started + self.mcp_limits.session_seconds:
            return "mcp-requests"  # and so would one after the session's own time
        return None

    def mcp_unpieced(self, text) -> str:
        """A text with every run of token characters that is, alone, a piece of the MCP endpoint's address
        replaced: a query value of three characters is too short to be held as a secret, and a server can
        send it back on its own. Shorter pieces are left: they are in too much ordinary text."""
        pieces = getattr(self, "_mcp_pieces", frozenset())
        if not pieces:
            return text
        if len(text.strip()) >= 2 and text.strip() in pieces:
            return "REDACTED"  # a value that is nothing but a piece. One character is left: it is in every table
        def hidden(match):
            # A piece at the end of a sentence is the piece: the full stop is not part of it.
            word = match.group(0)
            core = word.strip(".")
            return word.replace(core, "REDACTED", 1) if len(core) >= 3 and core in pieces else word

        return _QUERY_WORD.sub(hidden, text)

    def mcp_stop(self):
        """Stop the program a command started, if any: its teardown outcome, or None. Safe to call again."""
        return None if self._mcp_stdio is None else self._mcp_stdio.stop()

    def mcp_summary(self):
        m = self._mcp
        if self._mcp_command is not None:
            channel = self._mcp_stdio
            return {"endpoint": mcpstdio.LABEL, "kind": "stdio", "requests": channel.written if channel else 0,
                    "connects": channel.spawned if channel else 0, "messages": channel.received if channel else 0,
                    "closed": channel.closed if channel else None, "address": None,
                    "stderr_bytes": channel.stderr_bytes if channel else 0}
        if m is None:
            return None
        return {"endpoint": self.redactor.url(m.logged_url), "requests": m.used, "connects": m.connects,
                "messages": m.messages, "closed": m.closed, "address": m.pinned}

    def mcp_grant_summary(self):
        """What the paired profile came to: its identity, the grant's decision
        for each of its tools (None before a complete list), and counts. None
        when no profile was paired."""
        grant = self._mcp_grant
        if grant is None:
            return None
        profile = grant.profile
        return {"name": profile.name, "version": profile.version, "sha256": profile.sha256, "tools": len(profile.tools),
                "decisions": grant.decisions(), "calls": grant.calls, "unapproved_listed": grant.unapproved_listed,
                "called": dict(grant.called)}

    def mcp_command_identity(self):
        """How results name a command: the program's base name when it is a plain
        word that holds nothing the operator supplied, counts, the names of the
        variables passed, and an id over the path and the number of arguments by
        which two runs are matched. None with no command."""
        command = self._mcp_command
        if command is None:
            return None
        name = os.path.basename(command.argv[0])
        shown = mcpstdio._PLAIN_NAME.match(name) is not None and not self.mcp_hides(name) and self.redactor.text(name) == name
        # Over the program's path and the number of its arguments, never their text: a digest that took in
        # an argument could be guessed against by someone who knows the rest.
        # The directory it is started in is in it too: one program serves another site from another directory.
        digest = hashlib.sha256(f"{command.argv[0]}\x00{len(command.argv) - 1}\x00{command.cwd}".encode("utf-8", "replace")).hexdigest()[:16]
        # ... and not over a path that itself holds something supplied (a directory named for a code).
        path = command.argv[0]
        open_path = all(not self.mcp_hides(place) and self.redactor.text(place) == place for place in (path, command.cwd or ""))
        return {"name": name if shown else None, "args": len(command.argv) - 1, "env": sorted(command.env),
                "passed": len(command.passed), "id": digest if open_path else None}

    def mcp_identity(self):
        """How results name the endpoint: its origin, its path unless hidden, and
        an id over the whole address by which two runs are matched. Never the query."""
        m = self._mcp
        if m is None:
            return None
        path, _, query = m.target.partition("?")
        digest = lambda text: hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        # Over the origin and path. Not the query: a digest of a short code can be guessed against.
        # None when the path is hidden: a digest of a short path code could be guessed against too.
        return {"origin": str(m.origin), "id": None if self._mcp_hidden else digest(f"{m.origin}{path}"), "query": bool(query),
                "path": None if self._mcp_hidden else self.redactor.url(f"{m.origin}{path}")[len(str(m.origin)):],
                "path_hidden": self._mcp_hidden}

    def mcp_hides(self, name) -> bool:
        """Whether `name` holds a piece of the endpoint's address that is kept out
        of the output, however short: a server can repeat one in a tool's name."""
        return (self._mcp is not None or self._mcp_command is not None) and any(piece in name for piece in self._mcp_pieces)

    def mcp_robots(self):
        """Whether the robots.txt already read for the endpoint's origin lets this
        client request the endpoint. None when none was read; none is fetched for this."""
        return None if self._mcp is None else self.robots_allows(self._mcp.origin, self._mcp.target)

    def mcp_refused(self) -> bool:
        """Whether the endpoint's origin has been stopped by a refusal."""
        st = self._states.get(self._mcp.origin) if self._mcp else None
        return st is not None and _refused(st)

    def robots_allows(self, origin, path):
        """Whether this client may request `path` under the origin's robots.txt.
        None when no robots.txt was read."""
        st = self._states.get(origin)
        if st is None or st.rules is None:
            return None
        return st.rules.allowed(path)

    def robots_agents(self, origin, tokens, path="/"):
        """For each of `tokens`: (may that agent request `path`, is it named in the
        file). An agent the file does not name falls under its "*" group, as
        RFC 9309 says. None when no robots.txt was read (a missing file is
        read: it forbids nothing)."""
        st = self._states.get(origin)
        if st is None or st.rules is None:
            return None
        if st.robots_body is None:
            return {token: (True, False) for token in tokens}
        answers, unnamed = {}, None
        for token in tokens:
            named = token.lower() in st.rules.agents
            if not named:
                # One parse, and one match per path, serve every agent the file does not name:
                # they share its "*" group.
                if unnamed is None:
                    unnamed = self.robots_unnamed(origin, path)
                answers[token] = (unnamed, False)
            else:
                if token not in st.token_rules:
                    st.token_rules[token] = robots.parse(st.robots_body, truncated=st.robots_cut, token=token)
                answers[token] = (st.token_rules[token].allowed(path), True)
        return answers

    def robots_unnamed(self, origin, path="/"):
        """May an agent the file does not name request `path`: its "*" group, if any, and no group that names
        an agent. None when no robots.txt was read (a missing file is read: it forbids nothing)."""
        st = self._states.get(origin)
        if st is None or st.rules is None:
            return None
        if st.robots_body is None:
            return True
        return self._unnamed(st).allowed(path)

    def robots_unnamed_rule(self, origin, path):
        """The pattern of the rule that decides `path` for an agent the file does not name; None where no rule
        matches, there is no file, or no robots.txt was read."""
        st = self._states.get(origin)
        if st is None or st.rules is None or st.robots_body is None:
            return None
        return self._unnamed(st).decided(path)[1]

    @staticmethod
    def _unnamed(st):
        if st.unnamed_rules is None:
            st.unnamed_rules = robots.parse(st.robots_body, truncated=st.robots_cut, token=None)
        return st.unnamed_rules

    def robots_file(self, origin):
        """(is there a file, does it name this client), or None when no robots.txt was read."""
        st = self._states.get(origin)
        if st is None or st.rules is None:
            return None
        return st.robots_body is not None, st.rules.group == "specific"

    def robots_judged(self) -> dict:
        """How many requests each origin's robots.txt has been asked about so far: a place in `robots_decisions`."""
        return {origin: len(st.judged) for origin, st in self._states.items()}

    def robots_decisions(self) -> list:
        """(origin, purpose, request target, allowed) for each request the run set
        out to make on an origin it may request; allowed is None where that origin's
        robots.txt was not read."""
        return [(origin, purpose, target, allowed) for origin, _, purpose, target, allowed in self.robots_decisions_placed()]

    def robots_decisions_placed(self) -> list:
        """`robots_decisions`, each with its place among its origin's: (origin, place, purpose, target, allowed)."""
        return [(origin, place, purpose, target, allowed) for origin, st in self._states.items()
                for place, (purpose, target, allowed) in enumerate(st.judged)]

    @staticmethod
    def _judge(st, purpose, target):
        allowed = st.rules.allowed(target) if st.rules is not None else None
        if len(st.judged) < MAX_JUDGED:
            st.judged.append((str(purpose), target, allowed))
        return allowed

    def state_summary(self) -> dict:
        out = {}
        for origin, st in sorted(self._states.items(), key=lambda item: str(item[0])):
            out[str(origin)] = {
                "requests": st.used,
                "stopped": st.stopped[0] if st.stopped else None,
                "stop_detail": self.redactor.text(st.stopped[1]) if st.stopped else "",
                "robots": st.robots_status,
                "robots_group": st.rules.group if st.rules else None,
                "min_interval_seconds": st.interval,
                "auth_required": st.auth_answers,
                "crawl_delay_seconds": st.rules.crawl_delay if st.rules is not None else None,
            }
        return out

    # -- one call ---------------------------------------------------------

    def _run(self, url, purpose, accept, cap, ranged, method, extra_safe, *, discovery_for, auth_answer=None,
             task=False, until=None) -> FetchResult:
        seqs = []
        redirects = 0
        current = url
        while True:
            safe = extra_safe if redirects == 0 else ()

            def blocked(outcome, detail, origin=None):
                seqs.append(self.log.record(purpose=purpose, method=method, url=str(current), origin=origin,
                                            sent=False, outcome=outcome, detail=detail, extra_safe=safe))
                return FetchResult(outcome, None, self.redactor.text(detail), seqs, origin)

            try:
                origin, target = netpolicy.parse_url(current)
            except UrlError as exc:
                return blocked("blocked-url", str(exc))
            if origin.scheme != "https" and not self.allow_private:
                return blocked("blocked-url", "plain http is only requested with --allow-private", origin)
            if origin not in self.allowed:
                return blocked("off-origin", "not the portal's origin and not allowed with --allow-origin", origin)
            if task and origin != self.origin:
                # What --allow-origin adds is for the checks. A model reaches the portal and nothing else.
                return blocked("off-origin", "a task request goes to the portal's own origin only", origin)
            st = self._states.setdefault(origin, _OriginState())
            if task:
                # What stops every request is said first: a spent budget is not reported as one path's robots rule.
                if st.stopped:
                    return blocked(st.stopped[0], st.stopped[1], origin)
                if self.limits.max_requests <= st.used:
                    return blocked("budget", "request budget for this origin is used up", origin)
                if not st.robots_started:
                    return blocked("robots-unread", "robots.txt was not read for this origin, and a task request does not fetch it",
                                   origin)
            # A robots.txt request skips the robots check only on the origin it is
            # for; a redirect to another allowed origin obeys that origin's rules.
            judge = origin != discovery_for
            if judge and not st.stopped and not st.robots_started:
                self._discover_robots(origin, st, until)  # which asks for nothing past the run's end either
                if not st.robots_started:
                    return blocked("deadline", "the run's time was up before robots.txt was read", origin)
            # What robots.txt says is recorded for a request a stopped origin never
            # gets too (None when the file was not read): asking the rules costs no request.
            allowed = self._judge(st, purpose, target) if judge else True
            if st.stopped:
                return blocked(st.stopped[0], st.stopped[1], origin)
            waived = False
            if judge and not allowed:
                # The waiver is of a rule that was read and says no (never of a file that was not read), for the
                # request the caller named (never where a redirect led), to the portal's own origin, and not for
                # a model's request. The decision stays recorded as a disallow: what robots.txt says is unchanged.
                waived = (allowed is False and purpose in self.robots_waived and origin == self.origin
                          and redirects == 0 and not task)
                if not waived:
                    return blocked("robots-disallowed", "disallowed by robots.txt", origin)
            if target in st.auth_denied:
                return blocked("auth-required", f"not requested again: it answered {st.auth_denied[target]}, "
                                                "authentication is required for this resource", origin)
            if st.used >= self.limits.max_requests:
                return blocked("budget", "request budget for this origin is used up", origin)

            started = self._monotonic()
            deadline = started + self.limits.hop_timeout
            if until is not None:
                if started >= until:
                    return blocked("deadline", "the run's time is up", origin)
                deadline = min(deadline, until)
            try:
                addresses = self._vetted_addresses(origin, deadline)
            except AddressBlocked as exc:
                st.floored = True  # an address that is not loopback was seen, even though it was refused
                st.address_refused = True
                return blocked("blocked-address", str(exc), origin)
            except (OSError, _Deadline) as exc:
                if until is not None and self._monotonic() >= until:
                    return blocked("deadline", "the run's time is up", origin)
                return blocked("error", f"name resolution failed: {self.redactor.exception(exc)}", origin)

            wait = self._pacing_wait(st, addresses)
            if wait > 0:
                if until is not None and self._monotonic() + wait >= until:
                    return blocked("deadline", "the run's time is up before the next request may be made", origin)
                self._sleep(wait)
                deadline = deadline + wait if until is None else min(deadline + wait, until)
            st.used += 1
            sent_at = self._monotonic()

            # The marking holds for the URL the caller named, not for where a redirect led.
            hop = self._send(origin, target, method, accept, cap, ranged, addresses, deadline, st,
                             auth_answer if redirects == 0 else None, unfollowed=task)
            # Paced from the end of a request: a slow connection does not eat the interval.
            st.last_request = self._monotonic()
            if hop.address is not None:
                self._address_last[netpolicy.same_server_key(hop.address)] = st.last_request
            elapsed = int((st.last_request - sent_at) * 1000)
            url_now = f"{origin}{target}"
            # "sent" means a connection was made; a failed dial still used budget.
            entry = dict(purpose=purpose, method=method, url=url_now, origin=origin, sent=hop.address is not None,
                         elapsed_ms=elapsed, address=hop.address, extra_safe=safe)
            # Counted and marked as made only where a connection was: a dial that failed sent the portal nothing.
            waived = waived and hop.address is not None
            if waived:
                self.robots_waived_sent += 1
            # Every line of a request made under the waiver says so, after whatever else it has to say.
            said = lambda detail="": (f"{WAIVED_DETAIL}. {detail}" if detail else WAIVED_DETAIL) if waived else detail
            # The run's time ending a request is the run's limit, not the portal's failure.
            failed = "deadline" if until is not None and hop.error is not None and self._monotonic() >= until else "error"
            if hop.error is not None and hop.status is None:
                seqs.append(self.log.record(outcome=failed, detail=said(hop.error), **entry))
                return FetchResult(failed, None, self.redactor.text(hop.error), seqs, origin)

            response = Response(url_now, hop.status, hop.headers, hop.body, hop.truncated,
                                range_honoured=hop.status == 206, redirects=redirects, undecoded=hop.undecoded)
            entry.update(status=hop.status, size=len(hop.body), truncated=hop.truncated, headers=hop.headers)
            if hop.auth_required:
                st.auth_denied[target] = hop.status
                detail = f"the application answered {hop.status}: authentication is required for this resource"
                seqs.append(self.log.record(outcome="auth-required", detail=said(detail), **entry))
                return FetchResult("auth-required", response, detail, seqs, origin)
            if st.stopped:
                seqs.append(self.log.record(outcome="refused", detail=said(st.stopped[1]), **entry))
                return FetchResult("refused", response, self.redactor.text(st.stopped[1]), seqs, origin)
            if hop.error is not None:
                seqs.append(self.log.record(outcome=failed, detail=said(hop.error), **entry))
                return FetchResult(failed, response, self.redactor.text(hop.error), seqs, origin)

            location = hop.headers.get("location")
            # A task request is one request: a redirect is the answer it got, and is not followed.
            if not task and hop.status in REDIRECTS and (location or hop.repeated_location):
                seqs.append(self.log.record(outcome="redirect", detail=said(), **entry))
                redirects += 1
                current = "[redirect target]"
                if hop.repeated_location:
                    return blocked("blocked-url", "the redirect carried more than one Location header")
                if "\\" in location:
                    return blocked("blocked-url", "the redirect's Location contains a backslash")
                try:
                    current = urljoin(url_now, location)
                except ValueError:
                    return blocked("blocked-url", "the redirect's Location cannot be parsed")
                if redirects > self.limits.max_redirects:
                    return blocked("too-many-redirects", f"more than {self.limits.max_redirects} redirects")
                continue
            seqs.append(self.log.record(outcome="response", detail=said(), **entry))
            return FetchResult("fetched", response, "", seqs, origin)

    def _pacing_wait(self, st, addresses) -> float:
        """Set the origin's interval and say how long to wait before the next request."""
        # A shorter interval than the floor is for a server on this machine only:
        # once any checked address of the origin is not loopback, the floor holds.
        if not all(netpolicy.is_loopback(a) for a in addresses):
            st.floored = True
        st.interval = self.limits.min_interval
        if st.floored and not st.interval >= PACING_FLOOR:
            st.interval = PACING_FLOOR
        # What the site's robots.txt asks for, up to a cap that lets a run finish.
        asked = st.rules.crawl_delay if st.rules is not None else None
        if asked is not None and not st.interval >= min(asked, CRAWL_DELAY_CAP):
            st.interval = min(asked, CRAWL_DELAY_CAP)
        # Paced per origin, and per address: two allowed origins on one server share its floor.
        last = [st.last_request] + [self._address_last.get(netpolicy.same_server_key(address)) for address in addresses]
        last = [moment for moment in last if moment is not None]
        return max(last) + st.interval - self._monotonic() if last else 0.0

    # -- robots -----------------------------------------------------------

    def _discover_robots(self, origin: Origin, st: _OriginState, until=None) -> None:
        """Fetch robots.txt for an origin. Rules apply to the origin that asked."""
        st.robots_started = True
        result = self._run(f"{origin}/robots.txt", "robots", "text/plain, */*;q=0.1", robots.MAX_BYTES,
                           False, "GET", (), discovery_for=origin, until=until)
        if result.outcome == "deadline":
            st.robots_started = False  # cut short by the run's end: the file is unread, not unreachable
            return
        response = result.response
        if result.outcome == "fetched" and 200 <= response.status < 300 and response.undecoded:
            st.robots_status = "unreachable"
            st.stopped = ("robots-unreachable", "robots.txt has a content coding this tool does not decode; treated as disallow-all")
        elif result.outcome == "fetched" and 200 <= response.status < 300:
            st.rules = robots.parse(response.body, truncated=response.truncated)
            st.robots_body, st.robots_cut = response.body, response.truncated
            st.robots_status = "rules" if st.rules.group != "none" else "no-rules-for-this-client"
            if st.rules.crawl_delay is not None and st.interval is not None:
                # In force from the next request; reported even if no other request is made.
                st.interval = max(st.interval, min(st.rules.crawl_delay, CRAWL_DELAY_CAP))
        elif result.outcome == "fetched" and 400 <= response.status < 500:
            st.rules = robots.Rules()
            st.robots_status = f"none ({response.status})"
        elif result.outcome == "refused":
            st.robots_status = "refused"
            if not st.stopped:
                # The refusal came from another origin in a redirect chain.
                st.stopped = ("robots-unreachable", "robots.txt redirected to an origin that refused the request")
        elif result.outcome == "blocked-address" and result.last_origin == origin:
            # This origin's own address is not allowed. (A blocked redirect to
            # another origin is an unreachable robots.txt, below.)
            st.robots_status = "unreachable"
            st.stopped = ("blocked-address", result.detail)
        else:
            st.robots_status = "unreachable"
            reason = f"status {response.status}" if result.outcome == "fetched" else f"{result.outcome}: {result.detail}"
            st.stopped = ("robots-unreachable", f"robots.txt could not be read ({reason}); treated as disallow-all")

    # -- one hop ----------------------------------------------------------

    def _vetted_addresses(self, origin: Origin, deadline: float, allow_private=None) -> list:
        # Whose permission applies is the caller's to say: the portal's is not the model endpoint's.
        allow_private = self.allow_private if allow_private is None else allow_private
        if origin.is_ip:
            return netpolicy.vet([origin.host], allow_private)
        box = {}

        def work():
            try:
                box["value"] = self._resolver(origin.host, origin.port)
            except Exception as exc:  # the resolver's failure is reported, not raised in a thread
                box["error"] = exc

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(max(0.0, deadline - self._monotonic()))
        if thread.is_alive():
            raise _Deadline("name resolution exceeded the deadline")
        if "error" in box:
            error = box["error"]
            raise error if isinstance(error, OSError) else OSError(str(error))
        return netpolicy.vet(box.get("value") or [], allow_private)

    def _latch_on_headers(self, st: _OriginState, status: int, headers: dict) -> None:
        if status in REFUSAL_STATUSES:
            st.stopped = ("refused-earlier", f"the portal answered {status}")
        elif "retry-after" in headers:
            st.stopped = ("refused-earlier", f"the portal sent Retry-After (status {status})")
        elif "challenge" in _tokens(headers.get("cf-mitigated", "")):
            st.stopped = ("refused-earlier", "challenge page (cf-mitigated header)")
        elif _tokens(headers.get("x-amzn-waf-action", "")) & {"challenge", "captcha"}:
            st.stopped = ("refused-earlier", "challenge page (x-amzn-waf-action header)")

    def _latch_on_body(self, st: _OriginState, status: int, headers: dict, body: bytes, truncated: bool,
                       redirects=False) -> None:
        # A stop for unreadable robots.txt is not a refusal: a challenge page replaces it.
        # A redirect's page is read only where the redirect is not followed (MCP).
        if _refused(st) or (status in REDIRECTS and not redirects) or "html" not in headers.get("content-type", "").lower():
            return
        head = body[:CHALLENGE_SCAN].lower()
        if 200 <= status < 300:
            if not truncated and len(body) < CHALLENGE_2XX_MAX and _loads_challenge_resource(body):
                st.stopped = ("refused-earlier", f"challenge page (status {status})")
        elif any(marker in head for marker in CHALLENGE_MARKERS):
            st.stopped = ("refused-earlier", f"challenge page (status {status})")

    @staticmethod
    def _auth_candidate(auth_answer, method, status: int, headers: dict) -> bool:
        """Whether this response may be an application's "authentication required"
        rather than a refusal of the client. Decided on the headers alone."""
        return (auth_answer is not None and method == "GET" and status in AUTH_STATUSES
                and "retry-after" not in headers
                and not _tokens(headers.get("cf-mitigated", "")) and not _tokens(headers.get("x-amzn-waf-action", "")))

    @staticmethod
    def _is_auth_answer(auth_answer, hop) -> bool:
        """The response must be the application's: a 401 with WWW-Authenticate and
        either no body or a JSON object; or a JSON error object the adapter
        recognises. Read whole. Text of any other kind may be a gateway's page,
        whatever its declared type, and is not accepted."""
        if hop.truncated or hop.undecoded or len(hop.body) > AUTH_BODY_MAX:
            return False
        challenged = hop.status == 401 and bool(hop.headers.get("www-authenticate"))
        if not hop.body:
            return challenged
        content_type = hop.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json" and not content_type.endswith("+json"):
            return False
        try:
            document = json.loads(hop.body.decode("utf-8"))
            return isinstance(document, dict) and (challenged or auth_answer(hop.status, document) is True)
        except Exception:  # a body that is not the expected JSON, or a predicate that trips on it
            return False

    def _send(self, origin, target, method, accept, cap, ranged, addresses, deadline, st, auth_answer=None, unfollowed=False):
        hop = _Hop()
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            hop.error = "deadline exceeded before connecting"
            return hop
        conn = _PinnedConnection(
            origin.host, origin.port, addresses=addresses, dial=self._dial,
            timeout=min(self.limits.io_timeout, remaining),
            time_left=lambda: deadline - self._monotonic(),
            # Room for headers, chunk framing and a compressed body that expands to the cap.
            read_limit=2 * cap + 8 * 1024 * 1024,
            context=self._context if origin.scheme == "https" else None,
        )
        watchdog = threading.Timer(remaining, conn.abort)
        watchdog.daemon = True
        watchdog.start()
        try:
            conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", origin.authority)
            conn.putheader("User-Agent", USER_AGENT)
            conn.putheader("Accept", accept)
            conn.putheader("Accept-Encoding", "identity")
            conn.putheader("Connection", "close")
            if ranged and method == "GET" and cap > 0:
                conn.putheader("Range", f"bytes=0-{cap - 1}")
            conn.endheaders()
            raw = conn.getresponse()
            hop.address = conn.address
            hop.status = raw.status
            for name, value in raw.getheaders():
                name = name.lower()
                if name == "location" and name in hop.headers:
                    # Location is single-valued; a second one is never joined or logged.
                    hop.repeated_location = True
                    continue
                hop.headers[name] = f"{hop.headers[name]}, {value}" if name in hop.headers else value
            if hop.repeated_location:
                del hop.headers["location"]
            elif "location" in hop.headers:
                # http.client decodes headers as Latin-1; a server that sent raw UTF-8 meant UTF-8.
                try:
                    hop.headers["location"] = hop.headers["location"].encode("latin-1").decode("utf-8")
                except UnicodeError:
                    pass
            if any("ultipart" not in type(defect).__name__ and "Boundary" not in type(defect).__name__
                   for defect in raw.msg.defects):
                # The header parser stopped early: headers after that point were never seen.
                conn.header_failure = (hop.status, "parse")
                raise http.client.HTTPException("malformed header")
            # Latch before reading the body: a body that fails must not hide a refusal.
            # The one exception waits for the body, and latches if the body fails.
            hop.auth_pending = self._auth_candidate(auth_answer, method, hop.status, hop.headers)
            if not hop.auth_pending:
                self._latch_on_headers(st, hop.status, hop.headers)
            if method != "HEAD":
                hop.body, hop.truncated, hop.undecoded = self._read_body(raw, cap, hop.headers, hop.parts)
            if conn.aborted:
                # A socket shut by the watchdog reads as a clean end of body.
                raise _Deadline()
            if hop.auth_pending:
                hop.auth_pending = False
                if self._is_auth_answer(auth_answer, hop):
                    hop.auth_required = True
                    st.auth_answers += 1
                    if st.auth_answers >= MAX_AUTH_ANSWERS:
                        st.stopped = ("refused-earlier", f"the portal asked for authentication {st.auth_answers} times")
                else:
                    self._latch_on_headers(st, hop.status, hop.headers)
            # A redirect that will not be followed is the answer itself: its page is read for a challenge like any other.
            self._latch_on_body(st, hop.status, hop.headers, hop.body, hop.truncated, redirects=unfollowed)
        except (OSError, http.client.HTTPException, zlib.error, _Deadline) as exc:
            hop.address = hop.address or conn.address
            if hop.auth_pending:
                # The body that would have shown an application's answer did not arrive.
                hop.auth_pending = False
                self._latch_on_headers(st, hop.status, hop.headers)
            if conn.aborted or self._monotonic() >= deadline:
                hop.error = f"deadline of {self.limits.hop_timeout:g} s exceeded"
            elif isinstance(exc, http.client.HTTPException):
                # These messages quote what the server sent; only the kind is kept.
                hop.error = f"{type(exc).__name__}: the response was not valid HTTP"
            else:
                hop.error = self.redactor.exception(exc)
            # http.client keeps what arrived on the exception, and for a chunked body
            # on the exception that caused it.
            cause = exc
            for _ in range(3):
                if isinstance(cause, http.client.IncompleteRead) and cause.partial:
                    hop.parts.append(cause.partial)
                cause = cause.__cause__ or cause.__context__
                if cause is None:
                    break
            failure = conn.header_failure
            if failure:
                # A status line arrived but the headers did not, whether they were
                # malformed or cut off: a Retry-After among them cannot be ruled out.
                hop.status = failure[0]
                st.stopped = ("refused-earlier", f"the response headers could not be read (status {hop.status}), "
                                                 f"so a refusal cannot be ruled out ({hop.error})")
            elif hop.status is not None and hop.parts:
                # The body failed part-way: what did arrive may still be a challenge page.
                self._latch_on_body(st, hop.status, hop.headers, b"".join(hop.parts)[:CHALLENGE_SCAN], True, redirects=unfollowed)
        finally:
            watchdog.cancel()
            conn.finish()
        return hop

    # -- model ------------------------------------------------------------

    def _model_post(self, body, until) -> ModelHop:
        m, limits = self._model, self.model_limits

        def blocked(outcome, detail):
            seq = self.log.record(purpose="model", method="POST", url=m.logged_url, origin=m.origin, sent=False,
                                  outcome=outcome, detail=detail)
            return ModelHop(outcome, detail=detail, seq=seq)

        if not isinstance(body, bytes) or len(body) > MODEL_BODY_MAX:
            return blocked("too-large", "request-too-large")
        if m.closed is not None:
            return blocked("closed", m.closed)
        now = self._monotonic()
        if limits.call_seconds <= 0 or (until is not None and now >= until):
            return blocked("budget", "deadline-before-send")
        if m.used >= limits.max_requests:
            return blocked("budget", "request-budget")
        if until is not None and m.not_before is not None and m.not_before >= until:
            # The wait a provider asked for ends after the run does: no request of this run can be sent. Said as
            # the run's limit, and before anything is charged: asking again would only spend the cap on nothing.
            return blocked("budget", "run-deadline")
        if m.not_before is not None and m.not_before - now > limits.call_seconds:
            # Nor is a wait longer than one request may take charged: the provider's pace does not spend the cap.
            return blocked("budget", "retry-wait")
        m.used = m.used + 1  # charged from here on, whether or not a byte is sent
        if m.not_before is not None and m.not_before > now:
            self._sleep(m.not_before - now)
        # The request's own time starts when its wait ends, by the clock as it then is: a wait is not taken out
        # of the request that follows it, which would be written, perhaps run, and cut.
        now = self._monotonic()
        if until is not None and now >= until:
            return blocked("deadline", "run-deadline")  # the wait outlasted the run: nothing is resolved or sent
        deadline = now + limits.call_seconds if until is None else min(now + limits.call_seconds, until)
        run_bound = deadline < now + limits.call_seconds  # the caller's end comes before this request's own
        try:
            addresses = self._vetted_addresses(m.origin, deadline, allow_private=m.local)
            if m.origin.scheme != "https" and not all(netpolicy.is_loopback(address) for address in addresses):
                raise AddressBlocked("plain http is for this machine only")
            if m.origin.port in m.ports and any(netpolicy.is_loopback(address) for address in addresses):
                # On this machine a port is a service, whatever name led to it: one this run also requests
                # as a portal or an MCP server is not sent the key.
                raise AddressBlocked("the port is another service of this run")
        except AddressBlocked:
            return blocked("blocked-address", "address-not-allowed")
        except _Deadline:
            # Time ran out while the name was being resolved: the deadline's doing, not a failure to try again.
            return blocked("deadline", "run-deadline" if run_bound else "deadline")
        except OSError:
            self._model_backoff(None)
            return blocked("error", "name-resolution")
        sent_at = self._monotonic()
        hop = self._model_send(body, addresses[:MODEL_ADDRESSES], deadline)
        if hop.outcome == "deadline" and run_bound:
            hop.detail = "run-deadline"
        hop.seq = self.log.record(
            purpose="model", method="POST", url=m.logged_url, origin=m.origin, sent=hop.sent, outcome=hop.outcome,
            status=hop.status, size=hop.size, elapsed_ms=int((self._monotonic() - sent_at) * 1000), address=hop.address,
            detail=hop.detail, headers=hop.logged)
        return hop

    def _model_holds_key(self, text) -> bool:
        if self._model.key is None or not isinstance(text, (str, bytes)):
            return False
        return self._model.key.search(text if isinstance(text, str) else text.decode("latin-1")) is not None

    def _model_backoff(self, seconds) -> None:
        """No request before a time: the provider's, or 1 s doubling for each failure in a row."""
        m = self._model
        m.failures += 1
        wait = seconds if seconds is not None else min(2.0 ** (m.failures - 1), MODEL_BACKOFF_MAX)
        m.not_before = self._monotonic() + wait

    def _model_dial(self, address, port, timeout):
        if self._model.connects >= self.model_limits.max_connects:
            raise _ConnectBudget("connection attempts are used up")
        self._model.connects += 1
        return self._dial(address, port, timeout)

    def _model_send(self, body, addresses, deadline) -> ModelHop:
        m, origin = self._model, self._model.origin
        hop = ModelHop("error", detail="connection")
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            hop.outcome, hop.detail = "deadline", "deadline"
            return hop
        conn = _PinnedConnection(
            origin.host, origin.port, addresses=addresses, dial=self._model_dial,
            timeout=min(self.limits.io_timeout, remaining), time_left=lambda: deadline - self._monotonic(),
            read_limit=MCP_HEADERS_MAX, context=self._context if origin.scheme == "https" else None)
        watchdog = threading.Timer(remaining, conn.abort)
        watchdog.daemon = True
        watchdog.start()
        decided = False  # the status settled the outcome: a body that fails does not unsettle it
        try:
            conn.putrequest("POST", m.target, skip_host=True, skip_accept_encoding=True)
            # The transport's own; a target can supply none of these.
            for name, value in (("Host", origin.authority), ("User-Agent", USER_AGENT), ("Accept", "application/json"),
                                ("Accept-Encoding", "identity"), ("Content-Type", "application/json"),
                                ("Content-Length", str(len(body))), ("Connection", "close")):
                conn.putheader(name, value)
            for name, value in m.headers:
                conn.putheader(name, value)
            conn.endheaders(message_body=body)
            hop.sent = True  # whole: from here a provider may have run it
            # A model that is not streaming says nothing until its reply is whole: the wait for it is the call's
            # own time, not the limit of one socket operation.
            left = deadline - self._monotonic()
            if left <= 0 or conn.aborted:
                raise _Deadline()
            conn.wait(left, after_status=min(self.limits.io_timeout, left))
            raw = conn.getresponse()
            hop.address, hop.status = conn.address, raw.status
            if any("ultipart" not in type(defect).__name__ and "Boundary" not in type(defect).__name__
                   for defect in raw.msg.defects):
                conn.header_failure = (raw.status, "parse")
                raise http.client.HTTPException("a header the parser could not read")
            waits = raw.msg.get_all("retry-after") or []
            hop.logged = _model_log_headers(raw.msg, waits)
            status = hop.status
            if 300 <= status < 400:
                hop.outcome, hop.detail, m.closed = "redirect-refused", "redirect", "redirected"
                return hop
            if status in AUTH_STATUSES:
                hop.outcome, hop.detail, m.closed = "auth", "authentication", "authentication"
                return hop
            if 200 <= status < 300:
                m.failures, m.not_before = 0, None
            else:
                seconds = _retry_seconds(waits)
                if waits and seconds is None:
                    hop.outcome, hop.detail, m.closed = "rate-limited", "retry-after", "rate-limited"
                    return hop
                if waits or status in MODEL_RETRYABLE:
                    self._model_backoff(seconds)
                hop.outcome, hop.detail, decided = "http-status", "status", True
            if [coding for coding in _tokens_list(raw.msg.get("content-encoding", "")) if coding != "identity"]:
                if not decided:
                    hop.outcome, hop.detail = "error", "unexpected-encoding"
                return hop
            cap = MODEL_ERROR_MAX if decided else self.model_limits.max_response_bytes
            left = deadline - self._monotonic()
            if left <= 0:
                raise _Deadline()
            # A reply's body may pause as its start did. Where the status said it all, a body that stalls is not
            # waited for at the cost of the retry.
            conn.wait(min(self.limits.io_timeout, left) if decided else left)
            raw.fp.reset(2 * cap + 64 * 1024)  # room for chunk framing, and no more
            parts, size = [], 0
            while size <= cap:
                chunk = raw.read(min(65536, cap + 1 - size))
                if not chunk:
                    break
                parts.append(chunk)
                size += len(chunk)
            if conn.aborted:
                raise _Deadline()  # a socket shut by the watchdog reads as a clean end of body
            if getattr(raw, "length", None) and size <= cap:
                raise http.client.IncompleteRead(b"", raw.length)
            hop.size = min(size, cap)
            if size > cap:
                if not decided:
                    hop.outcome, hop.detail = "too-large", "response-too-large"
                return hop
            hop.body = b"".join(parts)
            if not decided:
                hop.outcome, hop.detail = "answered", ""
        except _ConnectBudget:
            hop.outcome, hop.detail = "budget", "connect-budget"
        except (OSError, http.client.HTTPException, _Deadline):
            hop.address = hop.address or conn.address
            if decided:
                hop.detail = "status-body-unread"
            elif conn.aborted or self._monotonic() >= deadline:
                hop.outcome, hop.detail = "deadline", "deadline"
            else:
                hop.outcome = "error"
                hop.detail = ("malformed-header" if conn.header_failure else "response" if hop.status is not None else
                              "request-unanswered" if hop.sent else "connection")
            failed = conn.header_failure[0] if conn.header_failure else None
            if failed in AUTH_STATUSES or (failed is not None and 300 <= failed < 400):
                # The status line was read and the headers were not: what it said still ends the channel.
                refused = failed in AUTH_STATUSES
                hop.status, hop.outcome = failed, "auth" if refused else "redirect-refused"
                hop.detail = m.closed = "authentication" if refused else "redirected"
            elif hop.outcome != "deadline" and (hop.status is None or conn.header_failure):
                # No status to say when: the next request waits. Not after a request this client cut at its own
                # deadline: its time was the wait.
                self._model_backoff(None)
        finally:
            watchdog.cancel()
            conn.finish()
        return hop

    # -- MCP --------------------------------------------------------------

    def _mcp_gate(self, http_method, message):
        """The log purpose and the bytes to send, or ValueError: nothing but the
        listed methods, a response to a server's request, and the one call the
        grant has just issued a ticket for leaves by this path."""
        if http_method == "DELETE":
            return "mcp:session-end", None
        if not isinstance(message, dict):
            raise ValueError("an MCP message is a JSON object")
        if "method" in message:
            method = message["method"]
            params = message.get("params")
            meta = params.get("_meta") if isinstance(params, dict) and "_meta" in params else None
            carries = isinstance(params, dict) and "_meta" in params
            # The stateless generation's one fixed `_meta`, on the methods that generation has, and whole:
            # nothing else rides in it, and it never goes with a handshake or a notification.
            meta_sent = not carries or (type(method) is str and method in MCP_STATELESS_METHODS and "id" in message
                                        and mcpbroker.same(meta, mcpbroker.stateless_meta(__version__)))
            if type(method) is str and method == MCP_CALL:
                # Only the exact request the grant built from the profile's bindings, once. The stateless
                # generation's `_meta` is beside the ticket, not part of it. The ticket is spent on the
                # attempt, whatever else is wrong with the message.
                grant = self._mcp_grant
                ticket = {name: value for name, value in params.items() if name != "_meta"} if isinstance(params, dict) else params
                redeemed = grant is not None and grant.redeem(ticket)
                if not (redeemed and meta_sent and set(message) == {"jsonrpc", "id", "method", "params"}):
                    raise ValueError("this tool call was not authorised")
            elif not meta_sent:
                raise ValueError("this MCP message carries metadata that is not sent")
            elif type(method) is str and method == mcpbroker.DISCOVER and (
                    not carries or set(params) != {"_meta"} or set(message) != {"jsonrpc", "id", "method", "params"}):
                raise ValueError("discovery is sent in one form only")
            elif type(method) is not str or method not in MCP_METHODS:  # a subclass could compare as it likes
                raise ValueError("this MCP method is not sent")
            purpose = f"mcp:{method}"
        elif "id" in message and ("result" in message) != ("error" in message):
            purpose = "mcp:response"
        else:
            raise ValueError("neither a listed request nor a response")
        body = json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
        if len(body) > MCP_BODY_MAX:
            raise ValueError("the MCP message is too large to send")
        return purpose, body

    def _mcp_exchange(self, http_method, message, protocol_version, session, sink) -> McpHop:
        m = self._mcp
        purpose, body = self._mcp_gate(http_method, message)
        extra = {}
        if isinstance(message, dict) and isinstance(message.get("params"), dict) and "_meta" in message["params"]:
            # A stateless request: no session, and its headers say what its gated body says, from that body.
            if session is not None or protocol_version not in (None, mcpbroker.STATELESS):
                raise ValueError("a stateless request carries no session and one revision")
            protocol_version = mcpbroker.STATELESS
            extra["Mcp-Method"] = message["method"]
            if message["method"] == MCP_CALL:
                extra["Mcp-Name"] = message["params"]["name"]
            for value in extra.values():
                if not (isinstance(value, str) and _MCP_HEADER_VALUE.match(value)):
                    raise ValueError("invalid MCP header value")
        for value in (protocol_version, session):
            if value is not None and not (isinstance(value, str) and _MCP_HEADER_VALUE.match(value)):
                raise ValueError("invalid MCP header value")
        if http_method == "DELETE" and session is None:
            raise ValueError("a session is ended by its id")
        origin = m.origin
        st = self._states.setdefault(origin, _OriginState())

        def blocked(outcome, detail):
            seq = self.log.record(purpose=purpose, method=http_method, url=m.logged_url, origin=origin,
                                  sent=False, outcome=outcome, detail=detail)
            return McpHop(outcome, detail=detail, seq=seq)

        if m.closed:
            return blocked("closed", m.closed)
        if _refused(st):
            return blocked("refused-earlier", "origin-stopped")
        now = self._monotonic()
        if m.started is None:
            m.started = now
        session_deadline = m.started + self.mcp_limits.session_seconds
        run_end = self.mcp_until
        if run_end is not None and now >= run_end:
            return blocked("budget", "run-deadline")  # a call, a reply to the server, a teardown: none is written past it
        if now >= session_deadline:
            return blocked("budget", "session-deadline")
        if m.used >= self.mcp_limits.max_requests:
            return blocked("budget", "request-budget")
        if m.messages >= self.mcp_limits.max_messages:
            return blocked("budget", "message-budget")
        if m.connects >= self.mcp_limits.max_connects:
            return blocked("budget", "connect-budget")
        m.used += 1
        # One deadline for resolution, pacing, connecting, writing and reading; a
        # nested request also ends with the hop it runs inside.
        deadline = min([now + self.limits.hop_timeout, session_deadline] + m.outer + ([run_end] if run_end is not None else []))
        try:
            addresses = self._vetted_addresses(origin, deadline)
        except AddressBlocked:
            st.floored = True
            if m.pinned is not None:
                m.closed = "peer-changed"  # the name no longer answers with the session's peer
            return blocked("blocked-address", "address-not-allowed")
        except _Deadline:
            # Time ran out in the resolver. Whose time it was is said, as it is for an exchange cut short.
            late = self._monotonic()
            return blocked("deadline", "run-deadline" if run_end is not None and late >= run_end else
                           "session-deadline" if late >= session_deadline else "name-resolution")
        except OSError:
            return blocked("error", "name-resolution")
        if m.pinned is not None:
            if m.pinned not in addresses:
                m.closed = "peer-changed"
                return blocked("blocked-address", "peer-changed")
            addresses = [m.pinned]
        wait = self._pacing_wait(st, addresses)
        if wait > 0:
            if self._monotonic() + wait >= deadline:
                return blocked("budget", "run-deadline" if run_end is not None and deadline == run_end else "deadline-before-send")
            self._sleep(wait)

        # Held from the moment it is sent: a nested request is paced against this one.
        st.last_request = sent_at = self._monotonic()
        # A notification, or a reply to the server's request, is owed no answer: any 2xx acknowledges it.
        unanswered = http_method == "POST" and not ("method" in message and "id" in message)
        hop = self._mcp_send(origin, m.target, http_method, body, protocol_version, session, addresses, deadline, st, sink,
                             unanswered, extra)
        st.last_request = self._monotonic()
        if hop.outcome == "deadline":
            # Whose deadline it was is said: the run's end and the session's are limits, a slow hop is the server's.
            hop.detail = ("run-deadline" if run_end is not None and st.last_request >= run_end else
                          "session-deadline" if st.last_request >= session_deadline else hop.detail)
        if hop.address is not None:
            self._address_last[netpolicy.same_server_key(hop.address)] = st.last_request
        if purpose == f"mcp:{MCP_CALL}" and hop.sent:
            self._mcp_grant.sent(message["params"]["name"])  # on the wire, whatever came back
        hop.seq = self.log.record(
            purpose=purpose, method=http_method, url=m.logged_url, origin=origin, sent=hop.sent,
            outcome=hop.outcome, status=hop.status, size=hop.size, elapsed_ms=int((st.last_request - sent_at) * 1000),
            address=hop.address, detail=hop.detail, headers=_mcp_log_headers(hop.headers, self.redactor.headers, session, hop.session))
        return hop

    def _mcp_dial(self, address, port, timeout):
        if self._mcp.connects >= self.mcp_limits.max_connects:
            raise _ConnectBudget("connection attempts are used up")
        self._mcp.connects += 1
        sock = self._dial(address, port, timeout)
        if self._mcp.pinned is None:
            # Before a byte is written: every later request goes to this peer or nowhere.
            self._mcp.pinned = address
        return sock

    def _mcp_send(self, origin, target, http_method, body, protocol_version, session, addresses, deadline, st, sink,
                  unanswered=False, extra=None) -> McpHop:
        m, limits = self._mcp, self.mcp_limits
        hop = McpHop("error")
        pending = False  # a 401 whose body will say whether it is the application's answer
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            hop.outcome, hop.detail = "deadline", "deadline"
            return hop
        conn = _PinnedConnection(
            origin.host, origin.port, addresses=addresses, dial=self._mcp_dial,
            timeout=min(self.limits.io_timeout, remaining),
            time_left=lambda: deadline - self._monotonic(),
            read_limit=MCP_HEADERS_MAX,
            context=self._context if origin.scheme == "https" else None,
        )
        watchdog = threading.Timer(remaining, conn.abort)
        watchdog.daemon = True
        watchdog.start()

        def read(cap, whole=True):
            """Up to `cap` bytes of the body, and whether there was more. With
            `whole` unset a body that ends early is returned as cut: a page is
            scanned for a challenge however much of it arrived."""
            parts, size, short = [], 0, False
            while size <= cap:
                try:
                    # A page being scanned is taken a read at a time: what has
                    # arrived is kept if the next read fails or the deadline passes.
                    chunk = (raw.read if whole else raw.read1)(min(65536, cap + 1 - size))
                except (OSError, http.client.HTTPException):
                    if whole:
                        raise
                    chunk, short = b"", True
                if not chunk:
                    break
                parts.append(chunk)
                size += len(chunk)
            if conn.aborted and whole:
                raise _Deadline()
            if size <= cap and getattr(raw, "length", None):
                # Fewer bytes than the response declared: not a whole message.
                if whole:
                    raise http.client.IncompleteRead(b"", raw.length)
                short = True
            hop.size += min(size, cap)
            # Every byte that arrived within the bound is returned, cut or not.
            return b"".join(parts)[:cap], size > cap or short

        def message_allowed():
            if m.messages >= limits.max_messages:
                hop.outcome, hop.detail = "budget", "message-budget"
                return False
            m.messages += 1
            return True

        try:
            conn.putrequest(http_method, target, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", origin.authority)
            conn.putheader("User-Agent", USER_AGENT)
            conn.putheader("Accept", MCP_ACCEPT)
            conn.putheader("Accept-Encoding", "identity")
            conn.putheader("Connection", "close")
            if protocol_version is not None:
                conn.putheader("MCP-Protocol-Version", protocol_version)
            if session is not None:
                conn.putheader("Mcp-Session-Id", session)
            for name, value in (extra or {}).items():
                conn.putheader(name, value)
            if body is not None:
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            hop.sent = True  # written: a connection alone (its address) is not a request
            raw = conn.getresponse()
            raw.fp.reset(limits.max_stream_bytes)  # the body's allowance, beneath chunk framing
            hop.address = conn.address
            hop.status = status = raw.status
            headers = hop.headers
            for name, value in raw.getheaders():
                name = name.lower()
                headers[name] = f"{headers[name]}, {value}" if name in headers else value
            if any("ultipart" not in type(defect).__name__ and "Boundary" not in type(defect).__name__
                   for defect in raw.msg.defects):
                conn.header_failure = (status, "parse")
                raise http.client.HTTPException("malformed header")
            hop.session = headers.get("mcp-session-id")
            media = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            coded = any(coding != "identity" for coding in _tokens_list(headers.get("content-encoding", "")))

            # Refusal signals first, whatever the status. The one exception is the
            # application's own "authentication required", decided on a complete body.
            auth = (status == 401 and bool(headers.get("www-authenticate")) and "retry-after" not in headers
                    and not _tokens(headers.get("cf-mitigated", "")) and not _tokens(headers.get("x-amzn-waf-action", "")))
            if not auth:
                self._latch_on_headers(st, status, headers)
            if _refused(st):
                hop.outcome, hop.detail = "refused", "refusal-status-or-header"
            elif auth:
                pending = True
                answer, cut = read(AUTH_BODY_MAX)
                pending = False
                document = None
                if answer and not cut and not coded and (media == "application/json" or media.endswith("+json")):
                    try:
                        document = json.loads(answer.decode("utf-8"))
                    except (ValueError, RecursionError):
                        document = None
                if (not answer and not coded) or isinstance(document, dict):
                    hop.outcome, hop.detail = "auth-required", "authentication-required"
                    m.closed = "auth-required"
                    st.auth_answers += 1
                    if st.auth_answers >= MAX_AUTH_ANSWERS:
                        st.stopped = ("refused-earlier", f"the portal asked for authentication {st.auth_answers} times")
                else:
                    self._latch_on_headers(st, status, headers)
                    hop.outcome, hop.detail = "refused", "refusal-status-or-header"
            elif "html" in media and not coded:
                page, cut = read(CHALLENGE_SCAN, whole=False)
                hop.unread = bool(cut)  # a page longer than was scanned: a refusal further down it cannot be ruled out
                self._latch_on_body(st, status, headers, page, cut, redirects=True)
                if _refused(st):
                    hop.outcome, hop.detail = "refused", "challenge-page"
                elif conn.aborted or self._monotonic() >= deadline:
                    raise _Deadline()  # whichever noticed first, the watchdog or the socket
                elif 300 <= status < 400:
                    hop.outcome, hop.detail, m.closed = "redirect-refused", "redirect", "redirect"
                elif (status == 202 or unanswered and 200 <= status < 300) and http_method == "POST":
                    hop.outcome = "accepted"  # an acknowledgement, whatever type its empty body is given
                elif 200 <= status < 300:
                    hop.outcome, hop.detail = ("ended", "") if http_method == "DELETE" else ("error", "content-type")
                else:
                    hop.outcome = "http-status"
            elif coded and "html" in media and not 200 <= status < 300:
                # An error or redirect page this client cannot read: a challenge cannot be ruled out.
                st.stopped = ("refused-earlier", f"an error page could not be read (status {status})")
                hop.outcome, hop.detail = "refused", "unreadable-page"
            elif 300 <= status < 400:
                hop.outcome, hop.detail, m.closed = "redirect-refused", "redirect", "redirect"
            elif http_method == "DELETE":
                read(MCP_DROPPED_MAX)
                hop.outcome = "ended" if 200 <= status < 300 else "http-status"
            elif status == 202 or unanswered and 200 <= status < 300:
                # An acknowledgement: what comes with it is dropped unread, so its coding does not matter.
                read(MCP_DROPPED_MAX)
                hop.outcome = "accepted"
            elif coded:
                hop.detail = "content-coding"
            elif status == 200 and media == "text/event-stream":
                self._mcp_stream(raw, conn, hop, st, sink, deadline, message_allowed)
            elif media == "application/json":
                answer, cut = read(limits.max_message_bytes)
                if cut:
                    # Refused before parsing: nothing of an oversized message is handed on.
                    hop.outcome, hop.detail = ("too-large", "message-bytes") if status == 200 else ("http-status", "message-bytes")
                elif message_allowed():
                    hop.body = answer
                    hop.outcome = "answered" if status == 200 else "http-status"
            elif status == 200:
                # Not a type this client reads. Whether its body was seen to its end is kept: a caller that
                # would send something more on the strength of this answer needs to know.
                hop.unread = bool(read(MCP_DROPPED_MAX)[1])
                hop.detail = "content-type"
            else:
                hop.unread = bool(read(MCP_DROPPED_MAX)[1])
                hop.outcome = "http-status"
        except (OSError, http.client.HTTPException, sse.EventTooLarge, _Deadline) as exc:
            hop.address = hop.address or conn.address
            hop.body = None
            if isinstance(exc, _ConnectBudget):
                hop.outcome, hop.detail = "budget", "connect-budget"
            elif conn.aborted or self._monotonic() >= deadline:
                hop.outcome, hop.detail = "deadline", "deadline"
            elif isinstance(exc, (sse.EventTooLarge, _OverLimit)):
                hop.outcome, hop.detail = "too-large", "message-bytes" if isinstance(exc, sse.EventTooLarge) else "stream-bytes"
            elif isinstance(exc, TimeoutError):
                hop.outcome, hop.detail = "deadline", "io-timeout"
            elif isinstance(exc, http.client.HTTPException):
                hop.outcome, hop.detail = "error", "invalid-http"
            elif isinstance(exc, ssl.SSLError):
                hop.outcome, hop.detail = "error", "tls"
            else:
                hop.outcome, hop.detail = "error", "connect-failed" if hop.status is None else "io"
            failure = conn.header_failure
            if pending:
                # The body that would have shown an application's answer did not arrive whole.
                self._latch_on_headers(st, hop.status, hop.headers)
                hop.outcome, hop.detail = "refused", "refusal-status-or-header"
            if failure:
                # A status line arrived but its headers did not: a refusal cannot be ruled out.
                hop.status = failure[0]
                st.stopped = ("refused-earlier", f"the response headers could not be read (status {hop.status}), "
                                                 "so a refusal cannot be ruled out")
                hop.outcome, hop.detail = "refused", "headers-unreadable"
        finally:
            watchdog.cancel()
            conn.finish()
        return hop

    def _mcp_stream(self, raw, conn, hop, st, sink, deadline, message_allowed) -> None:
        """Read an event stream until `sink` has its answer. Never resumed."""
        m = self._mcp
        parser = sse.Parser(self.mcp_limits.max_message_bytes)
        while True:
            chunk = raw.read1(65536)
            if conn.aborted:
                raise _Deadline()
            if not chunk:
                hop.outcome, hop.detail = "stream-ended", "stream-ended"
                return
            hop.size += len(chunk)
            parser_events = parser.feed(chunk)
            for data in parser_events:
                if not data:
                    continue  # framing: the priming event carries an id and no data
                if not message_allowed():
                    return
                if sink is None:
                    hop.body, hop.outcome = data, "answered"
                    return
                m.outer.append(deadline)
                try:
                    done = sink(data, hop)
                finally:
                    m.outer.pop()
                if _refused(st):
                    # A reply this stream asked for was refused: the origin is stopped.
                    hop.outcome, hop.detail = "refused", "nested-refusal"
                    return
                if m.closed:
                    hop.outcome, hop.detail = "closed", m.closed
                    return
                if done is True:
                    hop.outcome = "answered"
                    self._mcp_drain(raw, parser, parser_events, hop, m)
                    return
                if done is not False:
                    hop.outcome, hop.detail = "budget", "client-stopped"
                    return

    @staticmethod
    def _mcp_drain(raw, parser, pending, hop, session) -> None:
        """After the answer: read what is left of the stream, briefly, and keep its events for the client
        to look through (a notice that the tool list changed). Nothing here answers anything, and the answer
        stands whatever happens. If the stream does not end cleanly within the bounds, `trailing_cut` says so:
        the client cannot then know that no notice was on its way."""

        def keep(events):
            for later in events:
                if later:
                    session.messages += 1  # a message received like any other: charged to the session's budget
                if later and len(hop.trailing) < MCP_TRAILING_MAX:
                    hop.trailing.append(later)
                elif later:
                    hop.trailing_cut = True

        try:
            keep(pending)
            drained = 0
            while not hop.trailing_cut:
                chunk = raw.read1(65536)
                if not chunk:
                    return  # the server closed the stream: nothing more was coming
                hop.size += len(chunk)
                drained += len(chunk)
                keep(parser.feed(chunk))
                if drained > MCP_DRAIN_MAX:
                    hop.trailing_cut = True  # more followed the answer than is read
        except (OSError, http.client.HTTPException, sse.EventTooLarge):
            hop.trailing_cut = True

    @staticmethod
    def _read_body(raw, cap: int, headers: dict, chunks=None):
        """Read at most `cap` bytes of content; decode gzip or deflate within the same cap.

        A body that ends before its framing or its compressed stream is complete is
        an error, not a short success: a cut robots.txt must not pass as the whole file.
        """
        codings = [c for c in _tokens_list(headers.get("content-encoding", "")) if c != "identity"]
        # One gzip or deflate coding is decoded; anything else is returned as it
        # came and flagged, so no caller mistakes it for content.
        undecoded = bool(codings) and codings not in (["gzip"], ["x-gzip"], ["deflate"])
        chunks = [] if chunks is None else chunks  # the caller keeps what arrived if the read fails
        size = 0
        if not codings or undecoded:
            while size <= cap:
                chunk = raw.read(min(65536, cap + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            body = b"".join(chunks)
            if len(body) > cap:
                return body[:cap], True, undecoded
            if getattr(raw, "length", None):
                raise http.client.IncompleteRead(b"", raw.length)
            return body, False, undecoded

        decoder = None
        pending = b""
        while size <= cap:
            if not pending:
                pending = raw.read(65536)
                if not pending:
                    break
            if decoder is None or decoder.eof:
                decoder = zlib.decompressobj(47)  # a further gzip member
            chunk = decoder.decompress(pending, cap + 1 - size)
            pending = decoder.unconsumed_tail or (decoder.unused_data if decoder.eof else b"")
            chunks.append(chunk)
            size += len(chunk)
        body = b"".join(chunks)
        if len(body) > cap:
            return body[:cap], True, False
        if decoder is not None and not decoder.eof:
            raise zlib.error("the compressed body ended before its stream was complete")
        if getattr(raw, "length", None):
            raise http.client.IncompleteRead(b"", raw.length)
        return body, False, False


def _retry_seconds(values):
    """The wait a provider asked for, when it is one header of plain seconds within the cap; else None.
    A date, a longer wait and nonsense are all one thing to this client: a wait it will not make."""
    if len(values) != 1:
        return None
    text = values[0].strip()
    if not (text.isascii() and text.isdigit() and len(text) <= 3 and int(text) <= MODEL_RETRY_AFTER_MAX):
        return None
    return int(text)


def _model_log_headers(message, waits) -> dict:
    """Three facts about a provider's response headers, derived: nothing it wrote is copied."""
    logged = {}
    media = message.get("content-type")
    if media is not None:
        media = media.split(";", 1)[0].strip().lower()
        logged["content-type"] = media if media in MODEL_LOG_MEDIA else "other"
    length = (message.get("content-length") or "").strip()
    if length.isascii() and length.isdigit() and len(length) <= 12:
        logged["content-length"] = length
    if waits:
        seconds = _retry_seconds(waits)
        logged["retry-after"] = "malformed" if seconds is None else str(seconds)  # the redactor's word for it
    return logged


def _mcp_log_headers(headers: dict, written, *sessions) -> dict:
    """What an MCP log entry shows of the response headers: listed names, a
    content type only as one of a few fixed words, and no value that repeats a
    session id the request or the response carried. `written` gives the log's
    own form of a header, which is what would be read."""
    kept = {name: headers[name] for name in MCP_LOG_HEADERS if name in headers}
    for session in sessions:
        if session:
            kept = {name: (MCP_ECHO if session in written({name: value}).get(name, "") else value)
                    for name, value in kept.items()}
    if "content-type" in kept:
        media = kept["content-type"].split(";", 1)[0].strip().lower()
        kept["content-type"] = media if media in MCP_LOG_MEDIA else "other/other"
    return kept


def _refused(st) -> bool:
    """Whether the origin was stopped by a refusal, which stops MCP traffic too."""
    return st.stopped is not None and st.stopped[0] == "refused-earlier"


@dataclass
class _Hop:
    status: int = None
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    truncated: bool = False
    address: str = None
    error: str = None
    repeated_location: bool = False
    undecoded: bool = False
    parts: list = field(default_factory=list)
    auth_pending: bool = False
    auth_required: bool = False


def _tokens_list(value: str) -> list:
    return [token.strip().lower() for token in value.split(",") if token.strip()]


def _tokens(value: str) -> set:
    """The values of a header that may have been sent more than once and joined."""
    return set(_tokens_list(value))
