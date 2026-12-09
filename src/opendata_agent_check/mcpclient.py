"""The MCP client: `initialize`, `tools/list`, and a tool call for a capability
of the profile the operator paired, over the fetcher's channel.

It speaks the `initialize` generation (2025-11-25, and the two revisions before
it). It names no tool and builds no argument: the channel sends a call only as
the grant built it (`mcpbroker.py`), and without a profile sends none. Everything a
server answers is untrusted; `status` and the counters are the only things here
that may be written anywhere, and each is a fixed word or a number.
"""

import re
from dataclasses import dataclass, field

from . import __version__, mcpbroker
from .redact import MARK, MAX_INPUT

PROTOCOL = "2025-11-25"
ACCEPTED = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_PAGES = 10
MAX_TOOLS = 500
MAX_CURSOR = 1024
MAX_ANSWERED = 3  # replies to server requests attempted in one session
MAX_ID = 128  # the longest request id that is echoed
MAX_SESSION_IDS = 8  # session ids one server may show in a session before it is taken as misbehaving
_CALL = "tools/call"
_SESSION = re.compile(r"[!-~]{1,256}\Z")
# Revisions this client knows of and does not speak. Any other answer is reported as "other".
# (2026-07-28 is spoken, but never by handshake: an `initialize` answered with it is still an answer this client cannot use.)
KNOWN = ("2024-11-05", "2026-07-28")
STATELESS = mcpbroker.STATELESS  # spoken without a handshake: every request carries its revision
# JSON-RPC errors only a server of the stateless generation gives: unsupported version, header mismatch,
# missing client capability.
_UNSUPPORTED, _MODERN_ERRORS = -32022, (-32020, -32021)
# Outcomes of the generation probe that let the handshake be tried. Everything else is final: a refusal, an
# authentication demand, a redirect, a blocked address, a budget, a deadline, a receive limit, a broken stream.
_PROBE_STATUSES = (400, 404, 405)

# What a channel outcome means to the client. `answered` and `accepted` are
# judged by the caller.
_FAILURES = {
    "auth-required": "auth-required", "refused": "refused", "refused-earlier": "refused",
    "redirect-refused": "redirect-refused", "stream-ended": "stream-ended", "too-large": "too-large",
    "budget": "budget", "deadline": "deadline", "blocked-address": "blocked-address", "closed": "closed",
    "http-status": "http-status", "error": "transport-error",
}


@dataclass
class ToolList:
    tools: list = field(default_factory=list)  # as the server sent them: untrusted
    complete: bool = False
    reason: str = ""  # why the list is not complete: a fixed word


class McpClient:
    def __init__(self, channel, redactor):
        self._channel = channel
        self._redactor = redactor
        self._session = None
        self._issued = []  # a pattern for every session id the server gave, kept after the session ends
        self._version = None
        self._ready = False
        self._last_id = 0
        self._replies = 0  # replies to server requests attempted
        self._stop = None
        self.status = "not-started"
        self.protocol_version = None  # negotiated, one of ACCEPTED
        self.offered_version = None  # a revision the server answered with that this client does not speak
        self.http_status = None  # of an answer that was not 200 or 202
        self.error_code = None  # of a JSON-RPC error
        self.answered_as = None  # "json" or "sse"
        self.session_held = False
        self.instructions_length = None
        self.capabilities = {}  # untrusted
        self.server_info = None  # untrusted
        self.server_requests = 0
        self.server_requests_answered = 0
        self.notifications = 0
        self.unexpected = 0
        self._listings = 0
        self.last_seq = None
        self.calls = 0  # tool calls sent
        self.denied = None  # why the last call was not sent: the grant's fixed word
        self.call_error = None  # the reserved-range code of a JSON-RPC error that answered the last call
        self.stateless = False  # the server is of the generation with no handshake
        self.probe = None  # what the generation probe came to: answered, unsupported-version, fell-back
        self.generation = None  # the generation in fact spoken: stateless or handshake; None when neither was reached
        self._offered_by_server = False  # the handshake's revision was picked from a list the server gave
        self.stopped = None  # why the session ended, once it has: "time" (the run's end), "requests" (a cap of the path), "lost"
        self._cause = self._nested = None
        self.incomplete = False  # the last call was answered with something other than a complete result
        self.incomplete_calls = 0

    # -- public -------------------------------------------------------------

    def initialize(self) -> bool:
        """Open the session: ask which generation the server is, then, for the older one, shake hands."""
        if self.status != "not-started":
            return False
        wanted = getattr(self._channel, "generation", "auto")
        if wanted == "handshake":
            self.generation = "handshake"
            return self._handshake(PROTOCOL)  # the operator's word: no discovery request is sent
        verdict, offer = self._discover()
        if verdict == "ready":
            return True
        if verdict == "stop":
            return False
        if wanted == "stateless":
            # The operator asked for this generation alone: the server not being of it ends the session here.
            # Said as that, not as a revision the server offered: it offered none.
            return self._fail("not-stateless")
        # Said only now that the handshake is in fact tried: which generation was spoken, and why.
        self.generation, self.probe = "handshake", "fell-back" if offer == PROTOCOL and not self._offered_by_server else "unsupported-version"
        return self._handshake(offer)

    def _discover(self):
        """One `server/discover` in the stateless form. Returns ("ready", None), ("stop", None) with the
        status set, or ("handshake", revision to offer). Classified here, before anything else changes: the
        ordinary request path would end the session, and the approval with it, on the first error."""
        self._last_id += 1
        ident = self._last_id
        message = {"jsonrpc": "2.0", "id": ident, "method": mcpbroker.DISCOVER,
                   "params": {"_meta": mcpbroker.stateless_meta(__version__)}}
        box = {}

        def sink(data, hop):
            document = _envelope(data)
            if document is None:
                box["malformed"] = True
                return True  # the read ends here; what it was is judged below
            if "method" in document:
                # Counted and never answered: which generation this is has not been settled.
                if "id" in document:
                    self.server_requests += 1
                else:
                    self.notifications += 1
                    if document["method"] == "notifications/tools/list_changed":
                        self._channel.lapse("list-changed")
                return False
            if _same_id(document.get("id"), ident):
                box["document"] = document
                return True
            self.unexpected += 1
            return False

        hop = self._channel.post(message, sink=sink, probe=True)
        self.last_seq = hop.seq
        self._after(hop)  # as after any answer: a list change there ends the approval before it starts
        if hop.trailing_cut:
            # The stream broke off or ran past a limit after its answer: a receive limit, not an answer an
            # older server gives. Nothing more is sent.
            self._note(hop)
            return "stop", self._fail("stream-ended")
        if not self._unsessioned(hop):
            return "stop", self._fail("protocol-error")
        document, answered, framing = None, hop.outcome == "answered", None
        older = hop.status in _PROBE_STATUSES and not getattr(hop, "unread", False)  # the statuses an older server gives
        if answered:
            document = box.get("document") if hop.body is None else _envelope(hop.body)
            framing = getattr(hop, "framing", None) or ("sse" if hop.body is None else "json")
        elif hop.outcome == "http-status" and "www-authenticate" in (hop.headers or {}):
            # A challenge on a status other than 401 (RFC 6750 uses 400 for a malformed request) is still a
            # demand for a credential this client does not have, not an older server's "unknown method".
            self._note(hop)
            return "stop", self._fail("auth-required")
        elif hop.outcome == "http-status" and older and hop.detail != "message-bytes":
            document = _envelope(hop.body) if hop.body is not None else None
        elif hop.outcome == "unanswered" or (hop.outcome == "error" and hop.sent and hop.detail == "content-type"
                                             and not getattr(hop, "unread", False)):
            # No answer a server of the stateless generation would give: silence on stdio, or a page read to
            # its end. A body this client could not decode, or a page it did not finish, proves nothing.
            pass
        else:
            self._note(hop)
            if hop.outcome == "http-status" and hop.detail == "message-bytes":
                return "stop", self._fail("too-large")
            if hop.outcome == "http-status" and getattr(hop, "unread", False):
                return "stop", self._fail("transport-error")  # a page not read to its end proves nothing about the server
            return "stop", self._fail(_FAILURES.get(hop.outcome, "protocol-error"))
        if document is not None and (not _same_id(document.get("id"), ident) or "method" in document
                                     or ("result" in document) == ("error" in document)):
            document = None  # not a reply to this request, however it came: the same test for JSON, a stream and stdio
        error = document.get("error") if document is not None and "result" not in document else None
        if isinstance(error, dict) and type(error.get("code")) is int:
            if error["code"] in _MODERN_ERRORS:
                self.error_code = error["code"]
                return "stop", self._fail("protocol-error")
            if error["code"] == _UNSUPPORTED:
                return self._other_revision((error.get("data") or {}).get("supported") if isinstance(error.get("data"), dict) else None)
        # A discovery is a result that answered the request, not one carried in the body of an HTTP error.
        result = document.get("result") if answered and document is not None and "error" not in document else None
        if isinstance(result, dict) and isinstance(result.get("supportedVersions"), list):
            supported = result["supportedVersions"]
            if not all(isinstance(version, str) for version in supported):
                return "stop", self._fail("protocol-error")
            if STATELESS not in supported:
                return self._other_revision(supported)
            if not isinstance(result.get("capabilities"), dict):
                return "stop", self._fail("protocol-error")  # the right revision, and no account of what it offers
            self.stateless, self.probe, self.generation = True, "answered", "stateless"
            self._version = self.protocol_version = STATELESS
            self.capabilities = result["capabilities"]
            instructions = result.get("instructions")
            self.instructions_length = len(instructions) if isinstance(instructions, str) else None
            self.answered_as = framing
            self._ready = True
            self.status = "ready"
            return "ready", None
        # Anything else is what a server of the older generation says to a method it does not know.
        return "handshake", PROTOCOL

    def _other_revision(self, supported):
        """The server knows the stateless form and does not serve this revision of it. If it lists a
        revision this client speaks by handshake, that is offered; else the session ends here."""
        listed = supported if isinstance(supported, list) and all(isinstance(version, str) for version in supported) else []
        usable = [version for version in ACCEPTED if version in listed]
        if usable:
            self._offered_by_server = True
            return "handshake", usable[0]
        self.offered_version = "other"
        return "stop", self._fail("unsupported-version")

    def _handshake(self, offer) -> bool:
        result = self._request("initialize", {"protocolVersion": offer, "capabilities": {},
                                              "clientInfo": {"name": "opendata-agent-check", "version": __version__}},
                               opening=True)
        if result is None:
            return False
        version = result.get("protocolVersion")
        if not isinstance(version, str) or version not in ACCEPTED:
            # A fixed word: the answer is the server's text and could repeat anything.
            self.offered_version = version if isinstance(version, str) and version in KNOWN else "other"
            return self._fail("unsupported-version")
        capabilities = result.get("capabilities")
        if not isinstance(capabilities, dict):
            return self._fail("protocol-error")
        self._version = self.protocol_version = version
        self.capabilities = capabilities
        self.server_info = result.get("serverInfo")
        instructions = result.get("instructions")
        self.instructions_length = len(instructions) if isinstance(instructions, str) else None
        hop = self._channel.post({"jsonrpc": "2.0", "method": "notifications/initialized"},
                                 protocol_version=self._version, session=self._session)
        if self._expired(hop, self._session):
            return False
        if hop.outcome != "accepted":
            self._note(hop)
            return self._fail(_FAILURES.get(hop.outcome, "protocol-error"))
        self._ready = True
        self.status = "ready"
        return True

    def list_tools(self) -> ToolList:
        listed = ToolList()
        if not self._ready:
            listed.reason = "not-ready"
            return listed
        if not isinstance(self.capabilities.get("tools"), dict):
            listed.reason = "no-tools-capability"
            return listed
        self._listings += 1
        if self._listings > 1:
            # Whatever this listing comes to, the one a profile was judged against is no longer the latest.
            self._channel.lapse("list-changed")
        cursor, seen = None, set()
        for _ in range(MAX_PAGES):
            result = self._request("tools/list", None if cursor is None else {"cursor": cursor})
            if result is None:
                listed.reason = self.status
                return listed
            page = result.get("tools")
            if not isinstance(page, list):
                self._fail("protocol-error")
                listed.reason = self.status
                return listed
            for tool in page:
                if len(listed.tools) >= MAX_TOOLS:
                    listed.reason = "tool-limit"
                    return listed
                listed.tools.append(tool)
            cursor = result.get("nextCursor")
            if cursor is None:
                listed.complete = True
                self._channel.listed(listed.tools)  # the paired profile, if any, is judged against this list
                return listed
            if not isinstance(cursor, str) or len(cursor) > MAX_CURSOR:
                listed.reason = "invalid-cursor"
                return listed
            if cursor in seen:
                listed.reason = "cursor-loop"
                return listed
            seen.add(cursor)
        listed.reason = "page-limit"
        return listed

    def call(self, capability, **inputs):
        """One tool call for a capability of the paired profile: the result object
        (untrusted, never written) or None. Nothing here names a tool or builds an
        argument: the grant does both, and the channel sends only what it built.
        `denied` holds the grant's word when nothing was sent."""
        self.denied, self.call_error, self.incomplete = None, None, False
        if not self._ready:
            self.denied = "not-ready"
            return None
        try:
            params = self._channel.authorise(capability, inputs)
        except mcpbroker.Denied as refusal:
            self.denied = refusal.reason
            return None
        self.calls += 1
        try:
            return self._request(_CALL, params)
        except ValueError:
            # The gate refused the ticket. Over stdio a list change can end the approval between a ticket's
            # issue and its use: that is a denial like any other. A ticket refused for any other reason is a bug.
            state = (self._channel.capability(capability) or {}).get("state")
            if state in (None, "approved"):
                raise
            self.calls -= 1
            self.denied = state
            return None

    def close(self):
        """End the session the server opened, once. The outcome, or None when
        there was nothing to end."""
        # Nothing more is asked of this server: no listing, and no call on an approval that was given for
        # the session now ending. Before the teardown is sent, and whether or not there is a session to end.
        self._ready = False
        self._channel.lapse("closed")
        if self._session is None:
            return None
        session, self._session = self._session, None
        return self._channel.end(session, self._version).outcome

    def without_sessions(self, value) -> str:
        """A text with every session id this server gave replaced, and nothing else touched."""
        return self._unissued(str(value))

    @property
    def ready(self) -> bool:
        return self._ready

    def text(self, value, limit: int = 300) -> str:
        """Text a server sent, made safe to write: its session id removed, then
        the run's redactor. The id is not given to the run's redactor, where a
        server could pick one that blanks the tool's own words."""
        if not self._issued:
            return self._redactor.text(value, limit)
        # Before the redactor, which may rewrite part of the id, and after it,
        # which removes characters that could have been hiding one.
        value = self._redactor.text(self._unissued(str(value)), MAX_INPUT)
        value = self._unissued(value)
        return value if len(value) <= limit else value[: max(limit - 1, 0)] + "…"

    def summary(self) -> dict:
        return {
            "status": self.status, "protocol_version": self.protocol_version, "offered_version": self.offered_version,
            "http_status": self.http_status, "error_code": self.error_code, "answered_as": self.answered_as,
            "session": self.session_held, "instructions_length": self.instructions_length,
            "server_requests": self.server_requests, "server_requests_answered": self.server_requests_answered,
            "notifications": self.notifications, "unexpected_responses": self.unexpected,
            "generation": self.generation, "asked_generation": getattr(self._channel, "generation", "auto"),
            "probe": self.probe,
        }

    # -- one request ----------------------------------------------------------

    def _fail(self, state) -> bool:
        self.status = state
        self._ready = False
        # The first cause is kept, in the words of the layer that stopped it: a later trial reads the same one.
        self.stopped = self.stopped or self._cause or "lost"
        # An approval was for the session that listed the tools. It does not outlive that session's
        # failure or expiry, even for another client given the same channel.
        self._channel.lapse("not-ready")
        return False

    def _note(self, hop) -> None:
        nested, self._nested = self._nested, None
        self._cause = nested or ("time" if hop.detail == "run-deadline" else
                                 "requests" if (hop.outcome == "budget" and hop.detail != "client-stopped")
                                 or hop.detail == "session-deadline" else None)
        if hop.outcome == "http-status":
            self.http_status = hop.status

    def _request(self, method, params, opening=False):
        """The result object of one request, or None with `status` set."""
        self._last_id += 1
        ident = self._last_id
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if self.stateless:
            # Every request of this generation says who it is, beside whatever else it carries.
            params = dict(params or {}, _meta=mcpbroker.stateless_meta(__version__))
        if params is not None:
            message["params"] = params
        carried = self._session
        box = {}
        self._stop = None

        def sink(data, hop):
            if opening and not self._take_session(hop):
                self._stop = "protocol-error"  # before any event is acted on
                return None
            document = _envelope(data)
            if document is None:
                self._stop = "protocol-error"
                return None
            if "method" in document:
                if not isinstance(document["method"], str):
                    self._stop = "protocol-error"
                    return None
                if "id" in document:
                    if self.stateless:
                        self.server_requests += 1  # this generation has no request from the server: counted, not answered
                        return False
                    return self._server_request(document)
                self.notifications += 1
                if document["method"] == "notifications/tools/list_changed":
                    self._channel.lapse("list-changed")  # what was approved is no longer what is offered
                return False
            if _same_id(document.get("id"), ident):
                box["document"] = document
                return True
            self.unexpected += 1
            return False

        # A stateless request names its revision in its own body; the channel takes its headers from there.
        hop = self._channel.post(message, protocol_version=None if self.stateless else self._version, session=carried, sink=sink)
        self.last_seq = hop.seq  # the request log entry of the last request made
        self._note(hop)
        if self.stateless and not self._unsessioned(hop):
            self._fail("protocol-error")
            return None
        if hop.session is not None and _SESSION.match(hop.session) and not self._remember(hop.session):
            # Whatever id an answer carries, beside the session's own, is kept out of what is written: a server
            # may give another on a later answer and repeat it as a tool's name. More ids than are kept is a
            # server this client does not go on with, in either generation.
            self._fail("protocol-error")
            return None
        if hop.outcome == "http-status" and "www-authenticate" in (hop.headers or {}):
            # A challenge on a status other than 401 is still a demand for a credential (as on the probe).
            self._fail("auth-required")
            return None
        self._after(hop)
        if self._expired(hop, carried):
            return None
        if self._stop is not None:
            self._fail(self._stop)
            return None
        if hop.outcome != "answered":
            self._fail(_FAILURES.get(hop.outcome, "protocol-error"))
            return None
        if hop.body is not None:
            self.answered_as = "json"
            document = _envelope(hop.body)
            if document is None or "method" in document or not _same_id(document.get("id"), ident):
                self._fail("protocol-error")
                return None
        else:
            self.answered_as = getattr(hop, "framing", None) or "sse"
            document = box.get("document")
        if opening and not self._take_session(hop):
            self._fail("protocol-error")
            return None
        if document is None or ("result" in document) == ("error" in document):
            self._fail("protocol-error")
            return None
        if "error" in document:
            error = document["error"]
            if not isinstance(error, dict) or type(error.get("code")) is not int or not isinstance(error.get("message"), str):
                # Not a JSON-RPC error at all (null, or no code or message): it answers nothing and proves nothing.
                self._fail("protocol-error")
                return None
            code = error["code"]
            # Only a code in the range JSON-RPC reserves: any other number is the server's to choose.
            code = code if type(code) is int and -32768 <= code <= -32000 else None
            if method == _CALL:
                # A tool's refusal of one call (bad arguments, say) does not end the session.
                self.call_error = code if code is not None else 0
                return None
            self.error_code = code
            self._fail("rpc-error")
            return None
        if not isinstance(document["result"], dict):
            self._fail("protocol-error")
            return None
        if self.stateless and document["result"].get("resultType", "complete") != "complete":
            if method == _CALL:
                # The server wants something of the client before it will finish (input, or a second round).
                # This client declared no capability and has nothing to give: the call is answered and did
                # not complete. Nothing is retried, and the session goes on.
                self.incomplete = True
                self.incomplete_calls += 1
                return None
            self._fail("protocol-error")
            return None
        return document["result"]

    def _after(self, hop) -> None:
        """What a stream held after its answer: looked through for one thing only. Nothing here is answered or acted on."""
        if hop.trailing_cut:
            # The stream was not seen to its end: a notice that the tool list changed may have been on its way.
            self._channel.lapse("stream-unchecked")
        for data in hop.trailing:
            # After the answer: looked through for one thing only. Nothing here is answered or acted on.
            later = _envelope(data)
            if later is not None and isinstance(later.get("method"), str) and "id" not in later:
                self.notifications += 1
                if later["method"] == "notifications/tools/list_changed":
                    self._channel.lapse("list-changed")

    def _expired(self, hop, carried) -> bool:
        """A 404 on a request that carried the session id, whatever came with it:
        the session is gone. It is not restarted, and there is nothing left to end."""
        if hop.status == 404 and carried is not None and hop.outcome not in ("refused", "refused-earlier"):
            self._session, self.session_held = None, False
            self._fail("session-expired")
            return True
        return False

    def _remember(self, session) -> bool:
        """Keep a session id for redaction, beside any given before: a server that changes its id does not get
        an earlier one written. False past the few a session may show."""
        pattern = _written(session)
        if all(known.pattern != pattern.pattern for known in self._issued):
            if len(self._issued) >= MAX_SESSION_IDS:
                return False
            self._issued.append(pattern)
        return True

    def _unissued(self, value) -> str:
        for pattern in self._issued:
            value = pattern.sub(MARK, value)
        return value

    def _unsessioned(self, hop) -> bool:
        """A session id on an answer in the stateless generation, which has none: never sent back, and kept
        only so that it is not written if the server repeats it (as a tool's name, say). False if it is not
        an id at all."""
        if hop.session is None:
            return True
        if not _SESSION.match(hop.session):
            return False
        return self._remember(hop.session)

    def _take_session(self, hop) -> bool:
        """Keep the session id an `initialize` answer carried. False if it is not
        one this client will send back."""
        if hop.session is None:
            return True
        if not _SESSION.match(hop.session):
            return False
        if self._session is None:
            self._session, self.session_held = hop.session, True
            # Each character as itself or as a percent escape in either case.
            self._remember(hop.session)
        return self._session == hop.session

    def _server_request(self, document):
        """Answer a request the server sent on the stream: a ping with an empty
        result, anything else with an error. This client declared no capability."""
        self.server_requests += 1
        ident = document["id"]
        echoed = (type(ident) is int and abs(ident) < 2 ** 53) or (isinstance(ident, str) and len(ident) <= MAX_ID)
        if not echoed or self._replies >= MAX_ANSWERED:
            self._stop = "budget"
            return None
        self._replies += 1
        reply = {"jsonrpc": "2.0", "id": ident}
        if document["method"] == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        carried = self._session
        hop = self._channel.post(reply, protocol_version=self._version, session=carried)
        if self._expired(hop, carried):
            self._stop = "session-expired"
            return None
        if hop.outcome != "accepted":
            # The server did not get its answer: the request that set it off ends here. Why is kept: the outer
            # exchange will only say that the client stopped.
            self._nested = "time" if hop.detail == "run-deadline" else None
            self._stop = _FAILURES.get(hop.outcome, "protocol-error")
            return None
        self.server_requests_answered += 1
        return False


def _written(session):
    """A pattern for a session id however it may be written out: each character as itself or as a percent
    escape in either case."""
    return re.compile("".join(f"(?:{re.escape(c)}|%(?i:{ord(c):02x}))" for c in session))


def _envelope(data):
    """A JSON-RPC 2.0 object from strict UTF-8 JSON, or None. `NaN` and its
    kind are not JSON, and a repeated key is read differently by different parsers."""
    try:
        document = mcpbroker.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or document.get("jsonrpc") != "2.0":
        return None
    return document


def _same_id(got, sent) -> bool:
    return type(got) is int and got == sent  # True == 1 in Python: the type is checked too
