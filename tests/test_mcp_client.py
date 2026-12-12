"""The MCP path: the fetcher's channel and the client that lists (Phase 2, stage 1)."""

import json
import time
import unittest
from pathlib import Path

from opendata_agent_check import mcpclient
from opendata_agent_check.fetcher import Limits, McpLimits, www_authenticate_only
from opendata_agent_check.mcpclient import McpClient
from opendata_agent_check.netpolicy import UrlError

from tests.mcp_fake import McpFake, demo_tools, DEMO_DATASETS
from tests.support import PUBLIC_IP, SECOND_IP, Portal, Wiring, make_fetcher, page, closes_what_it_opens

ENDPOINT = "https://portal.test/mcp"
INIT = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "scripted", "version": "0"}}


def ok(message, result):
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}


def scripted(answer):
    """A route that answers each request with answer(message) -> (status, headers, payload)."""

    def route(handler):
        length = int(handler.headers.get("Content-Length") or 0)
        message = json.loads(handler.rfile.read(length)) if length else None
        status, headers, payload = answer(message)
        headers = dict(headers)
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload).encode()
            headers.setdefault("Content-Type", "application/json")
        payload = payload or b""
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    return route


def server(**overrides):
    """A well-behaved scripted server, but for the methods in `overrides`
    (keyed "initialize", "initialized", "list")."""

    def answer(message):
        method = (message or {}).get("method")
        key = {"initialize": "initialize", "notifications/initialized": "initialized", "tools/list": "list"}.get(method)
        if key in overrides:
            return overrides[key](message)
        if method == "initialize":
            return 200, {}, ok(message, INIT)
        if method == "tools/list":
            return 200, {}, ok(message, {"tools": []})
        return 202, {}, None

    return scripted(answer)


class _Replay:
    """A handler whose request body was already read."""

    def __init__(self, handler):
        self._handler = handler
        self.headers = {"Content-Length": "0"}
        self.rfile = None

    def __getattr__(self, name):
        return getattr(self._handler, name)


def events(*messages):
    return b"".join(b"data: " + json.dumps(message).encode() + b"\n\n" for message in messages)


class Base(unittest.TestCase):
    def start(self, route=None, routes=None, wiring=None, endpoint=ENDPOINT, limits=None, mcp_limits=None, **switches):
        closes_what_it_opens(self)  # a stream left once it answered, a body not read: closed all the same
        self.fake = McpFake(**switches)
        self.portal = Portal(routes={"/mcp": route or self.fake.route, **(routes or {})})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, wiring, mcp_endpoint=endpoint, mcp_limits=mcp_limits,
                                    limits=limits or Limits(hop_timeout=5.0, io_timeout=3.0))
        self.channel = self.fetcher.mcp_channel()
        self.client = McpClient(self.channel, self.fetcher.redactor)
        return self.client

    def sent(self, command="POST"):
        return [hit for hit in self.portal.hits if hit[0] == command]

    def log(self):
        return self.fetcher.log.entries

    def written(self):
        return (self.fetcher.log.dumps() + json.dumps(self.client.summary()) + json.dumps(self.fetcher.mcp_summary())
                + json.dumps(self.fetcher.state_summary()))


class Protocol(Base):
    def test_initialize_and_list(self):
        client = self.start()
        self.assertTrue(client.initialize())
        listed = client.list_tools()
        self.assertEqual((client.status, listed.complete, listed.reason, len(listed.tools)), ("ready", True, "", 7))
        self.assertEqual(self.fake.methods(), ["initialize", "notifications/initialized", "tools/list"])
        first, second, third = (hit[2] for hit in self.sent())
        self.assertNotIn("mcp-protocol-version", first)
        self.assertEqual((second["mcp-protocol-version"], third["mcp-protocol-version"]), ("2025-11-25", "2025-11-25"))
        self.assertEqual(third["accept"], "application/json, text/event-stream")
        self.assertEqual(third["content-type"], "application/json")
        self.assertIn("opendata-agent-check", third["user-agent"])
        self.assertEqual((client.answered_as, client.protocol_version, client.session_held), ("json", "2025-11-25", False))
        self.assertEqual(self.fake.received[0]["params"]["capabilities"], {})
        self.assertEqual(self.fake.received[0]["params"]["protocolVersion"], "2025-11-25")
        # robots.txt is neither fetched nor consulted for this path.
        self.assertEqual(self.portal.count("/robots.txt"), 0)
        self.assertIsNone(client.close())
        self.assertEqual(self.sent("DELETE"), [])

    def test_initialize_runs_once(self):
        client = self.start()
        self.assertTrue(client.initialize())
        self.assertFalse(client.initialize())
        self.assertEqual(self.fake.methods().count("initialize"), 1)

    def test_an_older_accepted_revision(self):
        client = self.start(version="2025-03-26")
        self.assertTrue(client.initialize())
        self.assertEqual(client.protocol_version, "2025-03-26")
        self.assertEqual(self.sent()[1][2]["mcp-protocol-version"], "2025-03-26")

    def test_the_session_id_is_sent_back_and_ended_once(self):
        client = self.start(session=True)
        self.assertTrue(client.initialize())
        self.assertTrue(client.list_tools().complete)
        (session,) = self.fake.sessions
        self.assertEqual([hit[2].get("mcp-session-id") for hit in self.sent()], [None, session, session])
        self.assertTrue(client.session_held)
        self.assertEqual(client.close(), "ended")
        self.assertEqual(self.fake.deleted, [session])
        self.assertEqual(self.sent("DELETE")[0][2]["mcp-protocol-version"], "2025-11-25")
        self.assertIsNone(client.close())
        self.assertEqual(len(self.sent("DELETE")), 1)

    def test_paging(self):
        client = self.start(page_size=3)
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((listed.complete, len(listed.tools)), (True, 7))
        self.assertEqual([m.get("params") for m in self.fake.received if m.get("method") == "tools/list"],
                         [None, {"cursor": "3"}, {"cursor": "6"}])

    def test_event_stream_answers(self):
        for switches in ({"sse": True}, {"priming": True}, {"sse": True, "eol": "\r\n"}, {"sse": True, "eol": "\r"},
                         {"sse": True, "multiline": True, "priming": True}):
            with self.subTest(switches=switches):
                client = self.start(**switches)
                self.assertTrue(client.initialize())
                self.assertEqual(len(client.list_tools().tools), 7)
                self.assertEqual(client.answered_as, "sse")

    def test_a_cut_event_is_discarded_and_the_stream_is_not_resumed(self):
        client = self.start(cut=True)
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "stream-ended")
        self.assertEqual((len(self.sent()), len(self.sent("GET"))), (1, 0))

    def test_a_revision_this_client_does_not_speak(self):
        client = self.start(version="2026-07-28")
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.offered_version), ("unsupported-version", "2026-07-28"))
        self.assertEqual(self.fake.methods(), ["initialize"])
        self.assertEqual(client.list_tools().reason, "not-ready")
        self.assertEqual(len(self.sent()), 1)
        client = self.start(version="2026-07-28 and more")
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.offered_version), ("unsupported-version", "other"))

    def test_envelopes_that_are_not_the_answer(self):
        bad = {
            "boolean id": lambda m: (200, {}, {"jsonrpc": "2.0", "id": True, "result": INIT}),
            "string id": lambda m: (200, {}, {"jsonrpc": "2.0", "id": "1", "result": INIT}),
            "no version": lambda m: (200, {}, {"id": 1, "result": INIT}),
            "result and error": lambda m: (200, {}, {"jsonrpc": "2.0", "id": 1, "result": INIT, "error": {"code": 1}}),
            "neither": lambda m: (200, {}, {"jsonrpc": "2.0", "id": 1}),
            "result not an object": lambda m: (200, {}, {"jsonrpc": "2.0", "id": 1, "result": [INIT]}),
            "an array": lambda m: (200, {}, [ok(m, INIT)]),
            "a request": lambda m: (200, {}, {"jsonrpc": "2.0", "id": 1, "method": "ping"}),
            "not utf-8": lambda m: (200, {"Content-Type": "application/json"}, b'{"jsonrpc":"2.0","id":1,"result":{"a":"\xff"}}'),
            "accepted": lambda m: (202, {}, None),
            "capabilities not an object": lambda m: (200, {}, ok(m, dict(INIT, capabilities=[]))),
        }
        for name, answer in bad.items():
            with self.subTest(name=name):
                client = self.start(route=server(initialize=answer))
                self.assertFalse(client.initialize())
                self.assertEqual(client.status, "protocol-error")
                self.assertEqual(len(self.sent()), 1)

    def test_the_same_checks_on_a_stream(self):
        stream = {"Content-Type": "text/event-stream"}
        bad = {
            "not json": lambda m: (200, stream, b"data: nope\n\n"),
            "method not a string": lambda m: (200, stream, events({"jsonrpc": "2.0", "id": 9, "method": 5})),
        }
        for name, answer in bad.items():
            with self.subTest(name=name):
                client = self.start(route=server(initialize=answer))
                self.assertFalse(client.initialize())
                self.assertEqual(client.status, "protocol-error")
        # A notification and a response to another request are counted and passed over.
        client = self.start(route=server(initialize=lambda m: (200, stream, events(
            {"jsonrpc": "2.0", "method": "notifications/message", "params": {}},
            {"jsonrpc": "2.0", "id": 77, "result": {}}, {"jsonrpc": "2.0", "id": True, "result": {}}, ok(m, INIT)))))
        self.assertTrue(client.initialize())
        self.assertEqual((client.notifications, client.unexpected), (1, 2))

    def test_initialized_is_acknowledged_by_any_2xx_and_by_nothing_else(self):
        for answer in ((200, {}, {"jsonrpc": "2.0", "id": 1, "result": {}}), (200, {}, None), (204, {}, None),
                       (204, {"Content-Encoding": "gzip"}, None), (202, {"Content-Encoding": "gzip"}, None),
                       (200, {"Content-Type": "text/html"}, b"<html>ok</html>")):
            with self.subTest(answer=answer[:2]):
                client = self.start(route=server(initialized=lambda m: answer))
                self.assertTrue(client.initialize())
                self.assertEqual((self.log()[-1]["outcome"], len(self.sent())), ("accepted", 2))
        for status in (400, 500):
            with self.subTest(status=status):
                client = self.start(route=server(initialized=lambda m: (status, {}, None)))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, client.list_tools().reason, len(self.sent())), ("http-status", "not-ready", 2))

    def test_after_a_failed_request_nothing_more_is_asked(self):
        client = self.start(route=server(list=lambda m: (500, {}, None)))
        self.assertTrue(client.initialize())
        self.assertEqual((client.list_tools().reason, len(self.sent())), ("http-status", 3))
        self.assertEqual((client.list_tools().reason, client.call("search", keyword="air"), client.denied, len(self.sent())),
                         ("not-ready", None, "not-ready", 3))

    def test_a_request_is_still_owed_an_answer(self):
        client = self.start(route=server(list=lambda m: (204, {}, None)))
        self.assertTrue(client.initialize())
        self.assertEqual((client.list_tools().reason, client.status), ("http-status", "http-status"))

    def test_an_acknowledgement_labelled_as_a_page_is_accepted(self):
        client = self.start(route=server(initialized=lambda m: (202, {"Content-Type": "text/html; charset=UTF-8"}, None)))
        self.assertTrue(client.initialize())

    def test_no_tools_capability_sends_nothing(self):
        client = self.start(route=server(initialize=lambda m: (200, {}, ok(m, dict(INIT, capabilities={"tools": True})))))
        self.assertTrue(client.initialize())
        self.assertEqual(client.list_tools().reason, "no-tools-capability")
        self.assertEqual(len(self.sent()), 2)

    def test_a_json_rpc_error(self):
        client = self.start(route=server(list=lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"],
                                                                 "error": {"code": -32603, "message": "ERRSECRET-777777"}})))
        client.initialize()
        self.assertEqual(client.list_tools().reason, "rpc-error")
        self.assertEqual(client.error_code, -32603)
        self.assertNotIn("ERRSECRET", self.written())

    def test_an_http_error_status(self):
        client = self.start(route=server(list=lambda m: (500, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": 1}})))
        client.initialize()
        self.assertEqual((client.list_tools().reason, client.http_status), ("http-status", 500))

    def test_list_bounds(self):
        many = demo_tools(DEMO_DATASETS) * 2
        client = self.start(tools=many, page_size=1)
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((listed.complete, listed.reason, len(listed.tools)), (False, "page-limit", 10))
        self.assertEqual(self.fake.methods().count("tools/list"), 10)

        cases = {
            "cursor-loop": (lambda m: (200, {}, ok(m, {"tools": [{}], "nextCursor": "a"})), 2),
            "invalid-cursor": (lambda m: (200, {}, ok(m, {"tools": [{}], "nextCursor": 5})), 1),
            "protocol-error": (lambda m: (200, {}, ok(m, {"tools": {}})), 1),
        }
        for reason, (answer, requests) in cases.items():
            with self.subTest(reason=reason):
                client = self.start(route=server(list=answer))
                client.initialize()
                listed = client.list_tools()
                self.assertEqual((listed.complete, listed.reason), (False, reason))
                self.assertEqual(len(self.sent()), 2 + requests)
        client = self.start(route=server(list=lambda m: (200, {}, ok(m, {"tools": [], "nextCursor": "x" * 1025}))))
        client.initialize()
        self.assertEqual(client.list_tools().reason, "invalid-cursor")
        client = self.start(route=server(list=lambda m: (200, {}, ok(m, {"tools": [{}] * 501}))))
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((listed.reason, len(listed.tools)), ("tool-limit", 500))

    def test_an_empty_cursor_is_a_cursor(self):
        answers = iter([{"tools": [{}], "nextCursor": ""}, {"tools": [{}]}])
        client = self.start(route=server(list=lambda m: (200, {}, ok(m, next(answers)))))
        client.initialize()
        self.assertEqual((client.list_tools().complete, len(self.sent())), (True, 4))

    def test_session_expiry_is_terminal(self):
        client = self.start(session=True)
        client.initialize()
        self.fake.sessions.clear()
        listed = client.list_tools()
        self.assertEqual((listed.reason, client.status, client.session_held), ("session-expired", "session-expired", False))
        before = len(self.portal.hits)
        self.assertIsNone(client.close())
        self.assertEqual(client.list_tools().reason, "not-ready")
        self.assertEqual(len(self.portal.hits), before)

    def test_session_expiry_at_the_notification(self):
        client = self.start(route=server(initialize=lambda m: (200, {"Mcp-Session-Id": "session-123456"}, ok(m, INIT)),
                                         initialized=lambda m: (404, {}, None)))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.session_held, client.close()), ("session-expired", False, None))
        self.assertEqual((len(self.sent()), self.sent("DELETE")), (2, []))

    def test_session_expiry_at_a_reply_ends_the_outer_request(self):
        client = self.start(session=True, server_request=True, reply_status=404)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.session_held, client.close()), ("session-expired", False, None))
        self.assertEqual((len(self.sent()), self.sent("DELETE")), (2, []))

    def test_session_expiry_with_a_body_that_cannot_be_read(self):
        gone = (404, {"Content-Type": "application/json", "Content-Encoding": "br"}, b"\x0b")
        client = self.start(route=server(initialize=lambda m: (200, {"Mcp-Session-Id": "session-123456"}, ok(m, INIT)),
                                         list=lambda m: gone))
        client.initialize()
        self.assertEqual((client.list_tools().reason, client.session_held, client.close()), ("session-expired", False, None))
        self.assertEqual(self.sent("DELETE"), [])

    def test_a_teardown_the_server_did_not_accept_is_not_ended(self):
        for status, outcome in ((405, "http-status"), (500, "http-status"), (204, "ended")):
            with self.subTest(status=status):
                answers = {None: (status, {}, None)}
                client = self.start(route=scripted(lambda m: answers[None] if m is None else (
                    (200, {"Mcp-Session-Id": "session-123456"}, ok(m, INIT)) if m.get("method") == "initialize" else (202, {}, None))))
                self.assertTrue(client.initialize())
                self.assertEqual(client.close(), outcome)
        client = self.start(route=scripted(lambda m: (500, {"Content-Type": "text/html"}, b"<html>error</html>") if m is None else (
            (200, {"Mcp-Session-Id": "session-123456"}, ok(m, INIT)) if m.get("method") == "initialize" else (202, {}, None))))
        client.initialize()
        self.assertEqual(client.close(), "http-status")
        client = self.start(route=scripted(lambda m: (200, {"Content-Type": "text/html"}, b"<html>bye</html>") if m is None else (
            (200, {"Mcp-Session-Id": "session-123456"}, ok(m, INIT)) if m.get("method") == "initialize" else (202, {}, None))))
        client.initialize()
        self.assertEqual(client.close(), "ended")

    def test_session_expiry_with_a_body_that_fails(self):
        def gone(handler):
            handler.send_response(404)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "500")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(2.5)  # the body never comes: the hop ends on its deadline, status in hand
            handler.close_connection = True

        calls = []

        def route(handler):
            length = int(handler.headers.get("Content-Length") or 0)
            message = json.loads(handler.rfile.read(length)) if length else None
            calls.append(message)
            if message and message.get("method") == "tools/list":
                return gone(handler)
            return scripted(lambda m: (200, {"Mcp-Session-Id": "session-123456"}, ok(message, INIT))
                            if message and message.get("method") == "initialize" else (202, {}, None))(_Replay(handler))

        client = self.start(route=route, limits=Limits(hop_timeout=1.5, io_timeout=3.0))
        self.assertTrue(client.initialize())
        self.assertEqual((client.list_tools().reason, client.session_held, client.close()), ("session-expired", False, None))
        self.assertEqual(self.log()[-1]["outcome"], "deadline")
        self.assertEqual(self.sent("DELETE"), [])

    def test_a_reply_the_server_did_not_take_ends_the_request(self):
        client = self.start(server_request=True, reply_status=500)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.server_requests, client.server_requests_answered), ("http-status", 1, 0))
        self.assertEqual(len(self.sent()), 2)

    def test_a_404_without_a_session_is_a_status(self):
        client = self.start(route=server(list=lambda m: (404, {}, None)))
        client.initialize()
        self.assertEqual(client.list_tools().reason, "http-status")

    def test_an_invalid_session_id_ends_a_stream_before_any_event_is_acted_on(self):
        headers = {"Content-Type": "text/event-stream", "Mcp-Session-Id": "has space"}
        client = self.start(route=server(initialize=lambda m: (200, headers, events(
            {"jsonrpc": "2.0", "id": "srv-1", "method": "ping"}, ok(m, INIT)))))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.server_requests, len(self.sent())), ("protocol-error", 0, 1))

    def test_an_invalid_session_id_is_not_kept(self):
        for value in ("has space", "x" * 257, "café".encode("utf-8").decode("latin-1")):
            with self.subTest(value=value):
                client = self.start(route=server(initialize=lambda m: (200, {"Mcp-Session-Id": value}, ok(m, INIT))))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, client.session_held), ("protocol-error", False))
                self.assertIsNone(client.close())


class OneEndpoint(Base):
    """C1."""

    def test_only_listed_methods_leave(self):
        self.start()
        refused = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "delete_dataset", "arguments": {"id": "d1"}}},
            {"jsonrpc": "2.0", "id": 1, "method": ["tools/list"]},
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 1, "result": {}, "error": {}},
            {"jsonrpc": "2.0", "id": 1},
            {"jsonrpc": "2.0", "result": {}},
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}],
            b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"cursor": "x" * 70000}},
        ]
        for message in refused:
            with self.subTest(message=str(message)[:60]):
                with self.assertRaises(ValueError):
                    self.channel.post(message)
        self.assertEqual(self.portal.hits, [])
        self.assertEqual(self.log(), [])
        # The client names the method once, as the constant its `call` sends; no tool name appears in it.
        self.assertEqual(Path(mcpclient.__file__).read_text(encoding="utf-8").count('"tools/call"'), 1)
        # The positive control: a listed method does leave.
        self.assertEqual(self.channel.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).outcome, "answered")

    def test_caller_set_headers_are_checked_before_anything_is_sent(self):
        self.start()
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for bad in ("", "a b", "x\r\nHost: other.test", "x" * 257, "café", 5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.channel.post(message, session=bad)
                with self.assertRaises(ValueError):
                    self.channel.post(message, protocol_version=bad)
                with self.assertRaises(ValueError):
                    self.channel.end(bad)
        with self.assertRaises(ValueError):
            self.channel.end(None)
        self.assertEqual(self.portal.hits, [])

    def test_the_channel_is_given_once(self):
        self.start()
        with self.assertRaises(ValueError):
            self.fetcher.mcp_channel()
        portal = Portal()
        self.addCleanup(portal.close)
        with self.assertRaises(ValueError):
            make_fetcher(portal).mcp_channel()
        self.assertIsNone(make_fetcher(portal).mcp_summary())

    def test_fetch_still_sends_only_get_and_head(self):
        self.start()
        for method in ("POST", "DELETE"):
            with self.assertRaises(ValueError):
                self.fetcher.fetch(ENDPOINT, purpose="x", method=method)

    def test_plain_http_needs_allow_private(self):
        portal = Portal()
        self.addCleanup(portal.close)
        with self.assertRaises(UrlError):
            make_fetcher(portal, mcp_endpoint="http://portal.test/mcp")
        make_fetcher(portal, mcp_endpoint="http://portal.test/mcp", allow_private=True)

    def test_an_endpoint_on_another_origin_is_not_opened_to_get(self):
        fake = McpFake()
        elsewhere = Portal(routes={"/mcp": fake.route})
        self.addCleanup(elsewhere.close)
        wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: elsewhere.port})
        client = self.start(wiring=wiring, endpoint="https://second.test/mcp")
        self.assertTrue(client.initialize())
        self.assertEqual(fake.methods(), ["initialize", "notifications/initialized"])
        self.assertEqual(self.portal.hits, [])
        self.assertEqual(self.fetcher.fetch("https://second.test/mcp", purpose="x").outcome, "off-origin")
        self.assertEqual(len(elsewhere.hits), 2)
        self.assertEqual(self.fetcher.upper_bound(), 60 + 80)

    def test_a_redirect_is_not_followed_and_closes_the_channel(self):
        client = self.start(status=(307, {"Location": "https://second.test/mcp"}),
                            wiring=Wiring(names={"second.test": [SECOND_IP]}))
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "redirect-refused")
        self.assertEqual(self.fetcher.wiring.dials, [PUBLIC_IP])
        self.assertEqual(self.channel.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).outcome, "closed")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.fetcher.mcp_summary()["closed"], "redirect")
        self.assertNotIn("second.test", self.written())
        self.assertEqual(self.log()[0]["headers"], {"content-length": "0"})
        # The origin itself was not refused.
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched")

    def test_a_redirect_with_a_page_is_still_a_redirect(self):
        client = self.start(routes={"/mcp": (302, {"Location": "/login", "Content-Type": "text/html"}, b"<html>moved</html>")})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.fetcher.mcp_summary()["closed"]), ("redirect-refused", "redirect"))

    def test_a_challenge_page_on_a_redirect_stops_the_origin(self):
        moved = (302, {"Location": "/challenge", "Content-Type": "text/html"}, b"<html><title>Just a moment...</title></html>")
        client = self.start(routes={"/mcp": moved})
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "refused")
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_a_redirect_that_also_refuses_stops_the_origin(self):
        client = self.start(status=(307, {"Location": "/other", "Retry-After": "30"}))
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "refused")
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
        self.assertEqual(self.sent("GET"), [])

    def test_the_first_peer_is_kept(self):
        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else [SECOND_IP]})
        client = self.start(wiring=wiring)
        wiring.routes[SECOND_IP] = self.portal.port
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "blocked-address")
        self.assertEqual((wiring.dials, len(self.sent())), ([PUBLIC_IP], 1))
        self.assertEqual((self.log()[-1]["detail"], self.log()[-1]["sent"]), ("peer-changed", False))
        self.assertEqual(self.channel.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).outcome, "closed")

    def test_the_peer_is_kept_before_a_reply_can_be_set_off(self):
        # The resolver's answer changes while the initialize stream is open; the reply
        # that stream asks for carries the session id and goes nowhere.
        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else [SECOND_IP]})
        client = self.start(wiring=wiring, session=True, server_request=True)
        wiring.routes[SECOND_IP] = self.portal.port
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, wiring.dials, len(self.sent()), self.fake.replies), ("blocked-address", [PUBLIC_IP], 1, []))
        self.assertEqual(self.fetcher.mcp_summary()["closed"], "peer-changed")

    def test_the_peer_is_kept_from_the_connection_not_the_answer(self):
        def route(handler):
            handler.close_connection = True  # the request is taken and nothing is answered

        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else [SECOND_IP]})
        self.start(route=route, wiring=wiring)
        wiring.routes[SECOND_IP] = self.portal.port
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        self.assertEqual(self.channel.post(message).outcome, "error")
        self.assertEqual(self.channel.post(message).detail, "peer-changed")
        self.assertEqual(wiring.dials, [PUBLIC_IP])

    def test_only_the_kept_peer_is_dialled_from_a_mixed_answer(self):
        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else [SECOND_IP, PUBLIC_IP]})
        client = self.start(wiring=wiring)
        wiring.routes[SECOND_IP] = self.portal.port
        self.assertTrue(client.initialize())
        client.list_tools()
        self.assertEqual(wiring.dials, [PUBLIC_IP] * 3)
        self.assertEqual(self.fetcher.mcp_summary()["address"], PUBLIC_IP)

    def test_before_any_connection_the_vetted_addresses_are_tried_in_order(self):
        wiring = Wiring(names={"portal.test": [SECOND_IP, PUBLIC_IP]})  # no route to the first
        client = self.start(wiring=wiring)
        self.assertTrue(client.initialize())
        self.assertEqual(wiring.dials, [SECOND_IP, PUBLIC_IP, PUBLIC_IP])

    def test_an_address_that_is_not_allowed_gets_nothing(self):
        client = self.start(wiring=Wiring(names={"portal.test": ["10.0.0.5"]}))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.fetcher.wiring.dials, self.portal.hits), ("blocked-address", [], []))


class Caps(Base):
    """C2: nothing more is sent after a cap."""

    def test_requests(self):
        client = self.start(session=True, page_size=1, mcp_limits=McpLimits(max_requests=3))
        self.assertTrue(client.initialize())
        listed = client.list_tools()
        self.assertEqual((listed.reason, len(listed.tools)), ("budget", 1))
        self.assertEqual(client.close(), "budget")
        self.assertEqual((len(self.sent()), len(self.sent("DELETE")), self.fake.deleted), (3, 0, []))
        self.assertEqual(len(self.fetcher.wiring.dials), 3)
        self.assertEqual([(entry["outcome"], entry["detail"], entry["sent"]) for entry in self.log()[3:]],
                         [("budget", "request-budget", False)] * 2)
        self.assertEqual(self.fetcher.mcp_summary()["requests"], 3)

    def test_the_teardown_is_inside_the_budget(self):
        client = self.start(session=True, mcp_limits=McpLimits(max_requests=4))
        client.initialize()
        client.list_tools()
        self.assertEqual(client.close(), "ended")
        self.assertEqual((len(self.sent()), len(self.sent("DELETE"))), (3, 1))

    def test_connection_attempts(self):
        client = self.start(page_size=1, mcp_limits=McpLimits(max_connects=3))
        client.initialize()
        self.assertEqual(client.list_tools().reason, "budget")
        self.assertEqual((len(self.fetcher.wiring.dials), len(self.sent()), len(self.fetcher.wiring.lookups)), (3, 3, 3))
        self.assertEqual(self.log()[-1]["detail"], "connect-budget")
        self.assertEqual(self.fetcher.mcp_summary()["connects"], 3)

    def test_failed_dials_count(self):
        wiring = Wiring(names={"portal.test": [SECOND_IP, "93.184.216.36", PUBLIC_IP]})
        client = self.start(wiring=wiring, mcp_limits=McpLimits(max_connects=2))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, wiring.dials, self.portal.hits), ("budget", [SECOND_IP, "93.184.216.36"], []))

    def test_messages(self):
        client = self.start(session=True, page_size=1, mcp_limits=McpLimits(max_messages=2))
        self.assertTrue(client.initialize())
        listed = client.list_tools()
        self.assertEqual((listed.reason, len(listed.tools)), ("budget", 1))
        # Once the allowance is used nothing is resolved, dialled or sent: the teardown included.
        self.assertEqual(client.close(), "budget")
        self.assertEqual((len(self.sent()), self.sent("DELETE"), len(self.fetcher.wiring.dials)), (3, [], 3))
        self.assertEqual([(entry["detail"], entry["sent"]) for entry in self.log()[3:]], [("message-budget", False)] * 2)
        self.assertEqual((self.fetcher.mcp_summary()["messages"], len(self.fetcher.wiring.lookups)), (2, 3))

    def test_messages_on_a_stream(self):
        stream = {"Content-Type": "text/event-stream"}
        note = {"jsonrpc": "2.0", "method": "notifications/message"}
        client = self.start(route=server(initialize=lambda m: (200, stream, events(note, note, ok(m, INIT)))),
                            mcp_limits=McpLimits(max_messages=2))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.notifications), ("budget", 2))
        # The third message was not handed on: the read ended inside the first request.
        self.assertEqual([(entry["detail"], entry["sent"]) for entry in self.log()], [("message-budget", True)])

    def test_an_oversized_message_is_refused_before_it_is_parsed(self):
        for switches in ({}, {"sse": True}):
            with self.subTest(switches=switches):
                client = self.start(oversized=5000, mcp_limits=McpLimits(max_message_bytes=2000), **switches)
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, len(self.sent())), ("too-large", 1))
                self.assertEqual(self.log()[-1]["detail"], "message-bytes")
                self.assertEqual(self.fetcher.mcp_summary()["messages"], 0)

    def test_a_message_at_the_bound_is_read(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": INIT}).encode()
        for size, status in ((len(body), "ready"), (len(body) - 1, "too-large")):
            with self.subTest(size=size):
                client = self.start(route=server(initialize=lambda m: (200, {"Content-Type": "application/json"}, body)),
                                    mcp_limits=McpLimits(max_message_bytes=size))
                client.initialize()
                self.assertEqual(client.status, status)

    def test_the_stream_allowance_is_exact(self):
        body = events({"jsonrpc": "2.0", "id": 1, "result": INIT})
        for size, status in ((len(body), "ready"), (len(body) - 1, "too-large")):
            with self.subTest(size=size):
                client = self.start(route=server(initialize=lambda m: (200, {"Content-Type": "text/event-stream"}, body)),
                                    mcp_limits=McpLimits(max_stream_bytes=size))
                client.initialize()
                self.assertEqual(client.status, status)

    def test_stream_bytes_are_capped_beneath_the_framing(self):
        flood = b": padding\n" * 20000  # 200 KiB that is never a message
        client = self.start(route=server(initialize=lambda m: (200, {"Content-Type": "text/event-stream"}, flood)),
                            mcp_limits=McpLimits(max_stream_bytes=1024))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("too-large", "stream-bytes"))

    def test_a_stream_that_never_answers_ends_on_the_deadline(self):
        client = self.start(never_complete=8, limits=Limits(hop_timeout=0.4, io_timeout=3.0))
        started = time.monotonic()
        self.assertFalse(client.initialize())
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual((client.status, len(self.sent()), len(self.sent("GET"))), ("deadline", 1, 0))

    def test_the_session_deadline_bounds_a_read_and_everything_after(self):
        client = self.start(never_complete=8, mcp_limits=McpLimits(session_seconds=0.4))
        started = time.monotonic()
        self.assertFalse(client.initialize())
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(client.status, "deadline")
        hop = self.channel.post({"jsonrpc": "2.0", "id": 5, "method": "tools/list"})
        self.assertEqual((hop.outcome, hop.detail, len(self.sent())), ("budget", "session-deadline", 1))

    def test_a_pacing_wait_past_the_deadline_sends_nothing(self):
        # The interval is 1 s (the address is not loopback); the session has half of that left.
        client = self.start(mcp_limits=McpLimits(session_seconds=0.5))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, len(self.sent()), self.fetcher.wiring.sleeps), ("budget", 1, []))
        self.assertEqual(self.log()[-1]["detail"], "deadline-before-send")

    def test_a_nested_reply_ends_with_the_hop_it_runs_inside(self):
        # The server waits for the reply; the reply would have to wait 1 s, past the outer hop's deadline.
        client = self.start(server_request="wait", limits=Limits(hop_timeout=0.5, io_timeout=3.0))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, len(self.sent()), self.fake.replies), ("budget", 1, []))
        self.assertEqual([entry["detail"] for entry in self.log()], ["deadline-before-send", "client-stopped"])
        self.assertEqual((client.server_requests, client.server_requests_answered), (1, 0))
        # The reply's own hop would have had time (0.4 + 0.8 s); the hop it runs inside does not (0.8 s).
        client = self.start(server_request="wait", delay=0.4, limits=Limits(hop_timeout=0.8, io_timeout=3.0))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, len(self.sent()), self.fake.replies), ("budget", 1, []))

    def test_time_lost_before_connecting_sends_nothing(self):
        clock = [0.0]
        wiring = Wiring(names={"portal.test": lambda n: (clock.__setitem__(0, clock[0] + 60), [PUBLIC_IP])[1]})
        self.fake = McpFake()
        self.portal = Portal(routes={"/mcp": self.fake.route})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, wiring, mcp_endpoint=ENDPOINT, monotonic=lambda: clock[0])
        client = McpClient(self.fetcher.mcp_channel(), self.fetcher.redactor)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, wiring.dials, self.portal.hits), ("deadline", [], []))

    def test_an_event_stream_on_an_error_status_is_not_read_as_an_answer(self):
        client = self.start(route=server(list=lambda m: (500, {"Content-Type": "text/event-stream"}, events(ok(m, {"tools": [{}]})))))
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((listed.reason, listed.tools), ("http-status", []))

    def test_an_idle_stream_ends_on_the_io_timeout(self):
        client = self.start(server_request="wait", reply_status=202, limits=Limits(hop_timeout=5.0, io_timeout=0.3))
        self.fetcher.limits = Limits(hop_timeout=5.0, io_timeout=0.3, min_interval=0.0)
        self.fake.replied = type("Never", (), {"clear": lambda s: None, "set": lambda s: None, "wait": lambda s, t: time.sleep(2)})()
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("deadline", "io-timeout"))


class ServerRequests(Base):
    """C8."""

    def test_a_request_is_refused_with_an_error_and_counted(self):
        client = self.start(server_request=True, session=True)
        self.assertTrue(client.initialize())
        self.assertEqual(self.fake.replies[0], {"jsonrpc": "2.0", "id": "srv-1", "error": {"code": -32601, "message": "Method not found"}})
        self.assertEqual((client.server_requests, client.server_requests_answered), (1, 1))
        # The reply went out while the initialize stream was open, with the session that stream announced.
        (session,) = self.fake.sessions
        self.assertEqual([hit[2].get("mcp-session-id") for hit in self.sent()], [None, session, session])
        self.assertEqual([entry["purpose"] for entry in self.log()], ["mcp:response", "mcp:initialize", "mcp:notifications/initialized"])

    def test_the_reply_arrives_before_the_server_answers(self):
        client = self.start(server_request="wait")
        self.assertTrue(client.initialize())
        self.assertEqual(len(self.fake.replies), 1)

    def test_a_ping_gets_an_empty_result(self):
        client = self.start(server_request="ping")
        self.assertTrue(client.initialize())
        self.assertEqual(self.fake.replies[0], {"jsonrpc": "2.0", "id": "srv-1", "result": {}})

    def test_the_request_past_the_reply_budget_ends_the_read(self):
        client = self.start(server_request=4)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, len(self.fake.replies)), ("budget", 3))
        self.assertEqual((client.server_requests, client.server_requests_answered), (4, 3))
        self.assertEqual(len(self.sent()), 4)

    def test_three_requests_are_answered(self):
        client = self.start(server_request=3)
        self.assertTrue(client.initialize())
        self.assertEqual(len(self.fake.replies), 3)

    def test_an_id_that_cannot_be_echoed_ends_the_read(self):
        stream = {"Content-Type": "text/event-stream"}
        for ident in ([1], "x" * 129, 1.5, True, None, 2 ** 53):
            with self.subTest(ident=ident):
                client = self.start(route=server(initialize=lambda m: (200, stream, events(
                    {"jsonrpc": "2.0", "id": ident, "method": "roots/list"},
                    {"jsonrpc": "2.0", "method": "notifications/message"}, ok(m, INIT)))))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, len(self.sent())), ("budget", 1))
                # The read ended there: what followed on the stream was never taken.
                self.assertEqual(client.notifications, 0)
        client = self.start(route=server(initialize=lambda m: (200, stream, events(
            {"jsonrpc": "2.0", "id": "x" * 128, "method": "roots/list"}, {"jsonrpc": "2.0", "id": -7, "method": "roots/list"},
            ok(m, INIT)))))
        self.assertTrue(client.initialize())
        self.assertEqual(client.server_requests_answered, 2)

    def test_a_refused_reply_ends_the_outer_request_and_stops_the_origin(self):
        client = self.start(server_request="wait", reply_status=429)
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "refused")
        self.assertEqual([entry["detail"] for entry in self.log()], ["refusal-status-or-header", "nested-refusal"])
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
        self.assertEqual(len(self.sent()), 2)


class Log(Base):
    """C9."""

    def test_nothing_a_server_or_operator_supplied_is_written(self):
        tools = demo_tools(DEMO_DATASETS)
        tools[0]["description"] = "DESCSECRET-99999"
        client = self.start(endpoint=ENDPOINT + "?limit=zq7&api_key=KEYSECRET-31337", tools=tools, session=True,
                            location_session=True, instructions="INSTRSECRET-12345", sse=True, server_request=True)
        self.assertTrue(client.initialize())
        self.assertEqual(len(client.list_tools().tools), 7)
        self.assertEqual(client.close(), "ended")
        (session,) = self.fake.deleted
        self.assertIn("limit=zq7&api_key=KEYSECRET-31337", self.sent()[0][1])
        written = self.written()
        for secret in ("zq7", "KEYSECRET", session, "sessions/", "DESCSECRET", "INSTRSECRET", "srv-1", "Air quality"):
            self.assertNotIn(secret, written)
        self.assertEqual({entry["url"] for entry in self.log()}, {"https://portal.test/mcp-endpoint"})
        self.assertEqual([entry["purpose"] for entry in self.log()],
                         ["mcp:response", "mcp:initialize", "mcp:notifications/initialized", "mcp:response", "mcp:tools/list",
                          "mcp:session-end"])
        allowed = {"content-type", "content-length", "retry-after", "cf-mitigated", "x-amzn-waf-action"}
        for entry in self.log():
            self.assertLessEqual(set(entry["headers"]), allowed)
            self.assertEqual(entry["detail"], "")
        self.assertEqual(client.instructions_length, len("INSTRSECRET-12345"))
        # Server text that quotes the session id is written without it; the run's own redactor never learns it.
        self.assertNotIn(session, client.text(f"error for session {session}"))
        self.assertIn(session, self.fetcher.redactor.text(f"error for session {session}"))
        self.assertNotIn("KEYSECRET", self.fetcher.redactor.text("bad key KEYSECRET-31337"))

    def test_the_endpoint_path_is_not_written(self):
        fake = McpFake()
        client = self.start(endpoint="https://portal.test/hosted/PATHSECRET-8675309/mcp", routes={"/hosted/PATHSECRET-8675309/mcp": fake.route})
        self.assertTrue(client.initialize())
        self.assertNotIn("PATHSECRET", self.written())
        self.assertEqual(self.fetcher.mcp_summary()["endpoint"], "https://portal.test/mcp-endpoint")

    def test_an_exception_is_logged_as_a_category(self):
        wiring = Wiring()

        def dial(address, port, timeout):
            raise OSError("EXCSECRET-424242 at https://user:pw@internal.test/")

        client = self.start(wiring=wiring)
        self.fetcher._dial = dial
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[0]["detail"]), ("transport-error", "connect-failed"))
        self.assertNotIn("EXCSECRET", self.written())

    def test_a_content_type_is_logged_as_a_fixed_word(self):
        client = self.start(endpoint=ENDPOINT + "?k=KeySecret-31337",
                            route=server(initialize=lambda m: (200, {"Content-Type": "application/KeySecret-31337"}, b"{}")))
        self.assertFalse(client.initialize())
        self.assertNotIn("keysecret", self.written().lower())
        self.assertEqual(self.log()[-1]["headers"]["content-type"], "other/other")

    def test_listed_headers_are_logged_as_parsed_values(self):
        opaque = {"x-amzn-waf-action": "TOKENSECRET-55555", "cf-mitigated": "TOKENSECRET-55555",
                  "Retry-After": "TOKENSECRET-55555", "Content-Type": "application/json"}
        client = self.start(route=server(initialize=lambda m: (200, opaque, ok(m, INIT))))
        client.initialize()
        self.assertNotIn("TOKENSECRET", self.written())
        self.assertEqual(self.log()[-1]["headers"]["retry-after"], "malformed")

    def test_a_session_id_repeated_in_a_listed_header_is_not_logged(self):
        for session in ("7777", "424242424"):
            with self.subTest(session=session):
                echo = {"Mcp-Session-Id": session, "Retry-After": session, "Content-Length-X": "1"}
                client = self.start(route=server(initialize=lambda m: (200, echo, ok(m, INIT))))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, self.log()[-1]["headers"]["retry-after"]), ("refused", "malformed"))
                self.assertNotIn(session, json.dumps([entry["headers"] for entry in self.log()]))
        client = self.start(route=server(initialize=lambda m: (200, {"Retry-After": "30"}, ok(m, INIT))))
        client.initialize()
        self.assertEqual(self.log()[-1]["headers"]["retry-after"], "30")

    def test_fixed_details(self):
        cases = {
            "content-type": lambda m: (200, {"Content-Type": "text/plain"}, b"hello"),
            "content-coding": lambda m: (200, {"Content-Type": "application/json", "Content-Encoding": "gzip"}, b"\x1f\x8b"),
            "invalid-http": lambda m: (200, {"Content-Type": "application/json", "Content-Length": "500"}, b"{}"),
        }
        for detail, answer in cases.items():
            with self.subTest(detail=detail):
                client = self.start(route=server(initialize=answer))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, self.log()[-1]["detail"]), ("transport-error", detail))

    def test_a_short_body_is_not_an_answer(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "500")
            handler.end_headers()
            handler.wfile.write(b'{"jsonrpc":"2.0","id":1,"result":{}}')
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "transport-error")


class SharedRefusals(Base):
    """C16."""

    def test_a_refused_portal_request_suppresses_initialise(self):
        client = self.start(routes={"/": page(status=429)})
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused")
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.sent()), ("refused", []))
        self.assertEqual((self.log()[-1]["outcome"], self.log()[-1]["detail"]), ("refused-earlier", "origin-stopped"))

    def test_a_refused_portal_request_suppresses_teardown(self):
        client = self.start(session=True, routes={"/": page(retry_after="5")})
        self.assertTrue(client.initialize())
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused")
        self.assertEqual(client.list_tools().reason, "refused")
        self.assertEqual(client.close(), "refused-earlier")
        self.assertEqual((len(self.sent()), self.sent("DELETE")), (2, []))

    def test_a_refusal_on_the_endpoint_stops_portal_requests(self):
        for status, headers in ((429, {}), (403, {}), (401, {}), (200, {"Retry-After": "5"}), (503, {"cf-mitigated": "challenge"})):
            with self.subTest(status=status, headers=headers):
                client = self.start(status=(status, headers))
                self.assertFalse(client.initialize())
                self.assertEqual(client.status, "refused")
                self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
                self.assertEqual((len(self.sent()), self.sent("GET")), (1, []))

    def test_unreadable_robots_does_not_stop_mcp(self):
        client = self.start(routes={"/robots.txt": page(status=500)})
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertTrue(client.initialize())

    def test_a_challenge_page_after_unreadable_robots_stops_both(self):
        challenge = page(b"<html><title>Just a moment...</title></html>", status=503)
        client = self.start(routes={"/robots.txt": page(status=500), "/mcp": challenge})
        self.fetcher.fetch("https://portal.test/", purpose="x")
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))
        self.assertEqual(self.fetcher.state_summary()["https://portal.test"]["stopped"], "refused-earlier")
        self.assertEqual(self.channel.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).outcome, "refused-earlier")
        self.assertEqual(len(self.sent()), 1)

    def test_an_error_page_that_cannot_be_read_stops_the_origin(self):
        coded = (503, {"Content-Type": "text/html", "Content-Encoding": "gzip"}, b"\x1f\x8b\x08")
        client = self.start(routes={"/mcp": coded})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "unreadable-page"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
        # A coded page on a 200 is a transport error, not a refusal.
        client = self.start(routes={"/mcp": (200, {"Content-Type": "text/html", "Content-Encoding": "gzip"}, b"\x1f\x8b\x08")})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("transport-error", "content-coding"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched")

    def test_a_challenge_page_cut_short_still_stops_the_origin(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Content-Length", "5000")
            handler.end_headers()
            handler.wfile.write(b"<html><title>just a moment")  # the marker ends on the last byte that arrives
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_a_cut_page_on_a_200_is_not_read_as_a_challenge(self):
        # As for GET: on a 2xx only a small, whole page that loads the vendor's resource counts.
        def route(whole):
            def serve(handler):
                body = b'<html><script src="/_Incapsula_Resource?x=1"></script></html>'
                handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
                handler.send_response(200)
                handler.send_header("Content-Type", "text/html")
                handler.send_header("Content-Length", str(len(body) if whole else 5000))
                handler.end_headers()
                handler.wfile.write(body)
                handler.close_connection = True
            return serve

        client = self.start(route=route(False))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("transport-error", "content-type"))
        client = self.start(route=route(True))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))

    def test_an_html_error_page_that_is_no_challenge(self):
        client = self.start(routes={"/mcp": page(b"<html>gone</html>", status=404)})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.http_status), ("http-status", 404))
        client = self.start(routes={"/mcp": page(b"<html>hello</html>")})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("transport-error", "content-type"))

    def test_authentication_required_closes_the_channel_and_leaves_the_origin_open(self):
        client = self.start(status=(401, {"WWW-Authenticate": 'Bearer realm="mcp"'}))
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "auth-required")
        self.assertEqual(self.channel.post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).outcome, "closed")
        self.assertEqual(len(self.sent()), 1)
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched")
        self.assertEqual(self.fetcher.state_summary()["https://portal.test"]["auth_required"], 1)
        self.assertNotIn("Bearer", self.written())

    def test_an_authentication_answer_that_may_be_a_gateway_is_a_refusal(self):
        challenge = {"WWW-Authenticate": "Bearer"}
        cases = {
            "html": (401, dict(challenge, **{"Content-Type": "text/html"}), b"<html>sign in</html>"),
            "text": (401, dict(challenge, **{"Content-Type": "text/plain"}), b"{}"),
            "padded": (401, dict(challenge, **{"Content-Type": "application/json"}), b"{}" + b" " * 70000),
            "forbidden": (403, challenge, b""),
            "cf": (401, dict(challenge, **{"cf-mitigated": "challenge"}), b""),
            "array": (401, dict(challenge, **{"Content-Type": "application/json"}), b"[]"),
            "not json": (401, dict(challenge, **{"Content-Type": "application/json"}), b"{"),
            "too long": (401, dict(challenge, **{"Content-Type": "application/json"}), b'{"a":"' + b"x" * 70000 + b'"}'),
            "coded": (401, dict(challenge, **{"Content-Type": "application/json", "Content-Encoding": "gzip"}), b"{}"),
            "retry-after": (401, dict(challenge, **{"Retry-After": "3"}), b""),
            "waf": (401, dict(challenge, **{"x-amzn-waf-action": "captcha"}), b""),
        }
        for name, (status, headers, body) in cases.items():
            with self.subTest(name=name):
                client = self.start(routes={"/mcp": (status, headers, body)})
                self.assertFalse(client.initialize())
                self.assertEqual(client.status, "refused")
                self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
        client = self.start(routes={"/mcp": (401, challenge, b"")})
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "auth-required")

    def test_an_authentication_answer_whose_body_fails_is_a_refusal(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.send_response(401)
            handler.send_header("WWW-Authenticate", "Bearer")
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", "500")
            handler.end_headers()
            handler.wfile.write(b"{}")
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "refusal-status-or-header"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_the_third_authentication_answer_on_an_origin_stops_it(self):
        denied = (401, {"WWW-Authenticate": "Bearer", "Content-Type": "application/json"}, b"{}")
        client = self.start(status=(401, {"WWW-Authenticate": "Bearer"}), routes={"/api/a": denied, "/api/b": denied})
        for path in ("/api/a", "/api/b"):
            self.assertEqual(self.fetcher.fetch(f"https://portal.test{path}", purpose="x",
                                                auth_answer=www_authenticate_only).outcome, "auth-required")
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched")
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "auth-required")
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_unreadable_headers_are_a_refusal(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Cut")
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "headers-unreadable"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")


class LaterReview(Base):
    """Cases the extra testing of stage 1 raised."""

    def test_a_repeated_key_or_a_method_in_an_answer_is_not_an_answer(self):
        bodies = {
            "repeated id": b'{"jsonrpc":"2.0","id":"x","id":1,"result":%s}' % json.dumps(INIT).encode(),
            "repeated key inside": b'{"jsonrpc":"2.0","id":1,"result":{"a":1,"a":2}}',
            "method": b'{"jsonrpc":"2.0","id":1,"method":"ping","result":%s}' % json.dumps(INIT).encode(),
            "a result and an error": b'{"jsonrpc":"2.0","id":1,"error":{"code":-32603,"message":"x"},"result":%s}' % json.dumps(INIT).encode(),
            "a number too large to repeat": b'{"jsonrpc":"2.0","id":1,"result":%s}' % json.dumps(dict(INIT, n="@")).encode().replace(b'"@"', b"1e999"),
            "and its negative": b'{"jsonrpc":"2.0","id":1,"result":%s}' % json.dumps(dict(INIT, n="@")).encode().replace(b'"@"', b"-1e999"),
        }
        for name, body in bodies.items():
            with self.subTest(name=name):
                client = self.start(route=server(initialize=lambda m: (200, {"Content-Type": "application/json"}, body)))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, len(self.sent())), ("protocol-error", 1))

    def test_a_session_id_that_is_one_of_the_tools_words_changes_nothing_written(self):
        first = lambda m: (200, {"Mcp-Session-Id": "mcp-endpoint"}, ok(m, INIT))
        client = self.start(endpoint=ENDPOINT + "?k=KeySecret-31337", route=server(initialize=first))
        self.assertTrue(client.initialize())
        self.assertEqual(self.log()[-1]["url"], "https://portal.test/mcp-endpoint")
        self.assertNotIn("KeySecret", client.text("bad key KeySecret-31337"))
        self.assertEqual(client.text("the mcp-endpoint session"), "the REDACTED session")

    def test_a_challenge_in_a_cut_chunk_after_a_whole_one_still_stops_the_origin(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"d\r\n<html><title>\r\n1000\r\nJust a moment...</title>")
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))

    def test_a_session_id_repeated_as_a_date_the_log_would_rewrite_is_not_logged(self):
        from opendata_agent_check.redact import retry_after

        date = "Wed, 21 Oct 2037 07:28:00 GMT"
        session = retry_after(date)  # what the log writes for that header
        self.assertNotEqual(session, "malformed")
        first = lambda m: (200, {"Mcp-Session-Id": session}, ok(m, INIT))
        client = self.start(route=server(initialize=first, initialized=lambda m: (202, {"Retry-After": date}, None)))
        self.assertFalse(client.initialize())
        self.assertEqual(self.sent()[-1][2]["mcp-session-id"], session)
        self.assertNotIn(session, json.dumps([entry["headers"] for entry in self.log()]))

    def test_a_percent_encoded_session_id_is_removed_from_server_text(self):
        first = lambda m: (200, {"Mcp-Session-Id": "ab/cd+ef="}, ok(m, INIT))
        client = self.start(route=server(initialize=first))
        self.assertTrue(client.initialize())
        self.assertEqual(client.text("see /s/ab%2Fcd%2Bef%3D and ab/cd+ef="), "see /s/REDACTED and REDACTED")


    def test_a_carried_session_id_repeated_by_a_later_response_is_not_logged(self):
        first = lambda m: (200, {"Mcp-Session-Id": "7777"}, ok(m, INIT))
        client = self.start(route=server(initialize=first, initialized=lambda m: (202, {"Retry-After": "7777"}, None)))
        self.assertFalse(client.initialize())
        self.assertEqual(self.sent()[-1][2]["mcp-session-id"], "7777")
        self.assertNotIn("7777", json.dumps([entry["headers"] for entry in self.log()]))

    def test_a_challenge_page_cut_inside_a_chunk_still_stops_the_origin(self):
        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"1000\r\n<html><title>Just a moment...</title>")
            handler.close_connection = True

        client = self.start(route=route)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_a_coded_redirect_page_stops_the_origin(self):
        coded = (302, {"Content-Type": "text/html", "Content-Encoding": "gzip", "Location": "/elsewhere"}, b"\x1f\x8b\x08")
        client = self.start(routes={"/mcp": coded})
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "unreadable-page"))
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")
        self.assertEqual(self.portal.count("/elsewhere"), 0)

    def test_an_error_code_outside_the_reserved_range_is_not_reported(self):
        error = lambda code: (lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": code, "message": "x"}}))
        for code, shown in ((31337, None), (-32000, -32000), (-32768, -32768), (-31999, None), (-32769, None)):
            with self.subTest(code=code):
                client = self.start(route=server(initialize=error(code)))
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, client.summary()["error_code"]), ("rpc-error", shown))
    def test_a_disguised_session_id_is_removed_from_server_text(self):
        first = lambda m: (200, {"Mcp-Session-Id": "ab/cd+ef="}, ok(m, INIT))
        client = self.start(route=server(initialize=first))
        self.assertTrue(client.initialize())
        for disguised in ("ab%2fcd%2bef%3d", "a%62/cd+ef=", "ab/c\u200bd+ef=", "ab/cd\u200b%2Bef="):
            with self.subTest(disguised=disguised):
                self.assertEqual(client.text(f"see {disguised} here"), "see REDACTED here")
        self.assertEqual(client.text("x" * 400, limit=20), "x" * 19 + "…")
        cut = client.text("y" * 295 + " ab/cd+ef= and more")
        self.assertEqual((len(cut), cut[-5:]), (300, " RED…"))

    def test_a_challenge_page_that_stalls_after_its_marker_still_stops_the_origin(self):
        import time

        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"2c\r\n<html><title>Just a moment...</title></html>\r\n")
            handler.wfile.flush()
            for _ in range(12):
                time.sleep(0.1)
                if drip:  # no read waits long enough to time out: only the deadline ends it
                    handler.wfile.write(b"1\r\n \r\n")
                    handler.wfile.flush()
            handler.close_connection = True

        # Stopped by the read timeout, by the hop's deadline, and by the deadline alone.
        cases = ((Limits(hop_timeout=5.0, io_timeout=0.3), False), (Limits(hop_timeout=0.4, io_timeout=3.0), False),
                 (Limits(hop_timeout=0.4, io_timeout=3.0), True))
        for limits, drip in cases:
            with self.subTest(limits=limits, drip=drip):
                client = self.start(route=route, limits=limits)
                self.assertFalse(client.initialize())
                self.assertEqual((client.status, self.log()[-1]["detail"]), ("refused", "challenge-page"))
                self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier")

    def test_a_session_id_the_redactor_would_only_half_remove_is_removed_whole(self):
        first = lambda m: (200, {"Mcp-Session-Id": "token=abc123XYZ"}, ok(m, INIT))
        client = self.start(route=server(initialize=first))
        self.assertTrue(client.initialize())
        self.assertEqual(client.text("see token=abc123XYZ here"), "see REDACTED here")

    def test_a_page_that_stalls_without_a_challenge_ends_on_the_deadline(self):
        import time

        def route(handler):
            handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            handler.wfile.write(b"11\r\n<html>busy</html>\r\n")
            handler.wfile.flush()
            time.sleep(1.2)
            handler.close_connection = True

        client = self.start(route=route, limits=Limits(hop_timeout=0.4, io_timeout=3.0))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.log()[-1]["detail"]), ("deadline", "deadline"))
        self.assertEqual(self.fetcher.state_summary()["https://portal.test"]["stopped"], None)



class PhaseEnd(Base):
    """Findings of the phase-end passes."""

    def test_what_follows_an_answer_on_its_stream_is_charged_to_the_message_budget(self):
        notice = {"jsonrpc": "2.0", "method": "notifications/message", "params": {}}
        stream = {"Content-Type": "text/event-stream"}
        seen = []

        def answer(message):
            seen.append(message.get("method"))
            if message.get("method") == "initialize":
                return 200, stream, events(ok(message, INIT), notice, notice)
            return 202, {}, None
        client = self.start(route=scripted(answer), mcp_limits=McpLimits(max_messages=2))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, seen, self.fetcher.mcp_summary()["messages"]), ("budget", ["initialize"], 3))

    def test_a_second_session_id_on_a_later_answer_is_not_written(self):
        first, second = "FIRSTSESSION-0123456789", "SECONDSESSION-0123456789"

        def answer(message):
            method = message.get("method")
            if method == "initialize":
                return 200, {"Mcp-Session-Id": first}, ok(message, INIT)
            if method == "tools/list":
                return 200, {"Mcp-Session-Id": second}, ok(message, {"tools": [{"name": second, "inputSchema": {"type": "object"}}]})
            return 202, {}, None
        client = self.start(route=scripted(answer))
        client.initialize()
        listed = client.list_tools()
        self.assertEqual(len(listed.tools), 1)
        self.assertNotIn("SESSION", client.text(listed.tools[0]["name"]))
        self.assertNotIn("SESSION", client.text(f"{first} {second}"))

if __name__ == "__main__":
    unittest.main()
