"""The shared fetcher: every HTTP request the tool makes goes through here.

Enforces, per hop: URL and origin policy, the refusal latch, robots rules, the
request budget, pacing, the address policy, connection to a vetted address, a
whole-hop deadline and a size cap. Nothing is retried.
"""

import http.client
import json
import socket
import ssl
import threading
import time
import zlib
from html.parser import HTMLParser
from dataclasses import dataclass, field
from urllib.parse import urljoin

from . import USER_AGENT, netpolicy, robots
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
    too-many-redirects, auth-required, error."""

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
    auth_answers: int = 0
    auth_denied: dict = field(default_factory=dict)  # request target -> status that asked for authentication


class _Deadline(Exception):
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

    def _allow(self, n):
        if self._left <= 0:
            raise OSError("the response exceeded the size limit")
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
        self.response_class = lambda sock, **kwargs: _Response(sock, owner=self, limit=read_limit, **kwargs)
        self.header_failure = None  # (status, "parse" or "io") when headers could not be read
        self._addresses = list(addresses)
        self._dial = dial
        self._io_timeout = timeout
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


class Fetcher:
    def __init__(self, target_url, *, allow_origins=(), allow_private=False, limits=None, redactor=None,
                 log=None, resolver=None, dial=None, sleep=time.sleep, monotonic=time.monotonic, ca_file=None):
        self.origin, _ = netpolicy.parse_url(target_url)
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

    # -- public -----------------------------------------------------------

    def fetch(self, url, *, purpose, accept=None, max_bytes=None, ranged=False, method="GET",
              extra_safe=(), auth_answer=None) -> FetchResult:
        """Request a URL. GET and HEAD only; nothing is retried.

        `extra_safe` names query parameters of `url` that the caller built and
        knows to be public, so the log may show them; it is not applied to
        redirect targets.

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
        if accept is not None and not (0 < len(accept) <= 200 and all(" " <= c <= "~" for c in accept)):
            raise ValueError("invalid Accept value")
        cap = self.limits.max_bytes if max_bytes is None else max(0, min(int(max_bytes), self.limits.max_bytes))
        if auth_answer is not None and not callable(auth_answer):
            raise ValueError("auth_answer must be callable")
        return self._run(url, purpose, accept or "*/*", cap, bool(ranged), method, tuple(extra_safe), discovery_for=None,
                         auth_answer=auth_answer)

    def upper_bound(self) -> int:
        """The most requests this run can send."""
        return self.limits.max_requests * len(self.allowed)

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
                if st.unnamed_rules is None:
                    st.unnamed_rules = robots.parse(st.robots_body, truncated=st.robots_cut, token=None)
                if unnamed is None:
                    unnamed = st.unnamed_rules.allowed(path)
                answers[token] = (unnamed, False)
            else:
                if token not in st.token_rules:
                    st.token_rules[token] = robots.parse(st.robots_body, truncated=st.robots_cut, token=token)
                answers[token] = (st.token_rules[token].allowed(path), True)
        return answers

    def robots_decisions(self) -> list:
        """(origin, purpose, request target, allowed) for each request the run set
        out to make on an origin it may request; allowed is None where that origin's
        robots.txt was not read."""
        return [(origin, purpose, target, allowed) for origin, st in self._states.items()
                for purpose, target, allowed in st.judged]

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

    def _run(self, url, purpose, accept, cap, ranged, method, extra_safe, *, discovery_for, auth_answer=None) -> FetchResult:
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
            st = self._states.setdefault(origin, _OriginState())
            # A robots.txt request skips the robots check only on the origin it is
            # for; a redirect to another allowed origin obeys that origin's rules.
            judge = origin != discovery_for
            if judge and not st.stopped and not st.robots_started:
                self._discover_robots(origin, st)
            # What robots.txt says is recorded for a request a stopped origin never
            # gets too (None when the file was not read): asking the rules costs no request.
            allowed = self._judge(st, purpose, target) if judge else True
            if st.stopped:
                return blocked(st.stopped[0], st.stopped[1], origin)
            if judge:
                if not allowed:
                    return blocked("robots-disallowed", "disallowed by robots.txt", origin)
            if target in st.auth_denied:
                return blocked("auth-required", f"not requested again: it answered {st.auth_denied[target]}, "
                                                "authentication is required for this resource", origin)
            if st.used >= self.limits.max_requests:
                return blocked("budget", "request budget for this origin is used up", origin)

            started = self._monotonic()
            deadline = started + self.limits.hop_timeout
            try:
                addresses = self._vetted_addresses(origin, deadline)
            except AddressBlocked as exc:
                st.floored = True  # an address that is not loopback was seen, even though it was refused
                return blocked("blocked-address", str(exc), origin)
            except (OSError, _Deadline) as exc:
                return blocked("error", f"name resolution failed: {self.redactor.exception(exc)}", origin)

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
            if last:
                wait = max(last) + st.interval - self._monotonic()
                if wait > 0:
                    self._sleep(wait)
                    deadline += wait
            st.used += 1
            sent_at = self._monotonic()

            # The marking holds for the URL the caller named, not for where a redirect led.
            hop = self._send(origin, target, method, accept, cap, ranged, addresses, deadline, st,
                             auth_answer if redirects == 0 else None)
            # Paced from the end of a request: a slow connection does not eat the interval.
            st.last_request = self._monotonic()
            if hop.address is not None:
                self._address_last[netpolicy.same_server_key(hop.address)] = st.last_request
            elapsed = int((st.last_request - sent_at) * 1000)
            url_now = f"{origin}{target}"
            # "sent" means a connection was made; a failed dial still used budget.
            entry = dict(purpose=purpose, method=method, url=url_now, origin=origin, sent=hop.address is not None,
                         elapsed_ms=elapsed, address=hop.address, extra_safe=safe)
            if hop.error is not None and hop.status is None:
                seqs.append(self.log.record(outcome="error", detail=hop.error, **entry))
                return FetchResult("error", None, self.redactor.text(hop.error), seqs, origin)

            response = Response(url_now, hop.status, hop.headers, hop.body, hop.truncated,
                                range_honoured=hop.status == 206, redirects=redirects, undecoded=hop.undecoded)
            entry.update(status=hop.status, size=len(hop.body), truncated=hop.truncated, headers=hop.headers)
            if hop.auth_required:
                st.auth_denied[target] = hop.status
                detail = f"the application answered {hop.status}: authentication is required for this resource"
                seqs.append(self.log.record(outcome="auth-required", detail=detail, **entry))
                return FetchResult("auth-required", response, detail, seqs, origin)
            if st.stopped:
                seqs.append(self.log.record(outcome="refused", detail=st.stopped[1], **entry))
                return FetchResult("refused", response, self.redactor.text(st.stopped[1]), seqs, origin)
            if hop.error is not None:
                seqs.append(self.log.record(outcome="error", detail=hop.error, **entry))
                return FetchResult("error", response, self.redactor.text(hop.error), seqs, origin)

            location = hop.headers.get("location")
            if hop.status in REDIRECTS and (location or hop.repeated_location):
                seqs.append(self.log.record(outcome="redirect", **entry))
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
            seqs.append(self.log.record(outcome="response", **entry))
            return FetchResult("fetched", response, "", seqs, origin)

    # -- robots -----------------------------------------------------------

    def _discover_robots(self, origin: Origin, st: _OriginState) -> None:
        """Fetch robots.txt for an origin. Rules apply to the origin that asked."""
        st.robots_started = True
        result = self._run(f"{origin}/robots.txt", "robots", "text/plain, */*;q=0.1", robots.MAX_BYTES,
                           False, "GET", (), discovery_for=origin)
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

    def _vetted_addresses(self, origin: Origin, deadline: float) -> list:
        if origin.is_ip:
            return netpolicy.vet([origin.host], self.allow_private)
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
        return netpolicy.vet(box.get("value") or [], self.allow_private)

    def _latch_on_headers(self, st: _OriginState, status: int, headers: dict) -> None:
        if status in REFUSAL_STATUSES:
            st.stopped = ("refused-earlier", f"the portal answered {status}")
        elif "retry-after" in headers:
            st.stopped = ("refused-earlier", f"the portal sent Retry-After (status {status})")
        elif "challenge" in _tokens(headers.get("cf-mitigated", "")):
            st.stopped = ("refused-earlier", "challenge page (cf-mitigated header)")
        elif _tokens(headers.get("x-amzn-waf-action", "")) & {"challenge", "captcha"}:
            st.stopped = ("refused-earlier", "challenge page (x-amzn-waf-action header)")

    def _latch_on_body(self, st: _OriginState, status: int, headers: dict, body: bytes, truncated: bool) -> None:
        if st.stopped or status in REDIRECTS or "html" not in headers.get("content-type", "").lower():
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

    def _send(self, origin, target, method, accept, cap, ranged, addresses, deadline, st, auth_answer=None):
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
            self._latch_on_body(st, hop.status, hop.headers, hop.body, hop.truncated)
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
                self._latch_on_body(st, hop.status, hop.headers, b"".join(hop.parts)[:CHALLENGE_SCAN], True)
        finally:
            watchdog.cancel()
            conn.close()
        return hop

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
