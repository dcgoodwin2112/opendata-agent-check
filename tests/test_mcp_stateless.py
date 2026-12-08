"""Phase 2, stage 9: the stateless generation (2026-07-28), the probe that tells the generations apart, and the fallback."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from opendata_agent_check import __version__, compare, mcpbroker, mcpstdio
from opendata_agent_check.fetcher import Fetcher, Limits, McpLimits
from opendata_agent_check.mcpbroker import Profile, stateless_meta
from opendata_agent_check.mcpclient import McpClient
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake
from .support import Portal, make_fetcher
from .test_mcp_client import INIT, events, ok, scripted
from .test_mcp_consistency import FIELDS, ROWS, TOTAL
from .test_mcp_consistency import profile as comparable_profile
from .test_mcp_stdio import CHILD, ENVIRON, settle
from .test_mcp_walk import BASE, EXPECTED_CALLS, R1, SAMPLE, walk_tools
from .test_mcp_walk import profile as walk_profile

META = stateless_meta(__version__)
DISCOVERED = {"supportedVersions": ["2026-07-28"], "capabilities": {"tools": {}}}
QUICK = Limits(hop_timeout=5.0, io_timeout=3.0)


def error(message, code, data=None):
    body = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": code, "message": "no"}}
    if data is not None:
        body["error"]["data"] = data
    return body


class Base(unittest.TestCase):
    def start(self, route=None, speak="auto", doc=None, mcp_limits=None, limits=None, tools=None, **switches):
        self.fake = McpFake(tools=tools if tools is not None else walk_tools(), **switches)
        self.portal = Portal(routes={"/mcp": route or self.fake.route})
        self.addCleanup(self.portal.close)
        loaded = Profile.load(json.dumps(doc).encode()) if doc is not None else None
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_generation=speak, mcp_profile=loaded,
                                    mcp_limits=mcp_limits, limits=limits or QUICK)
        self.channel = self.fetcher.mcp_channel()
        self.client = McpClient(self.channel, self.fetcher.redactor)
        return self.client

    def scripted(self, discover, seen=None, **kwargs):
        """A server whose answer to discovery is given, and which then shakes hands as an older server does."""
        seen = self.seen = [] if seen is None else seen

        def answer(message):
            seen.append(message)
            method = (message or {}).get("method")
            if method == "server/discover":
                return discover(message)
            if method == "initialize":
                return 200, {}, ok(message, dict(INIT, protocolVersion=message["params"]["protocolVersion"]))
            if method == "notifications/initialized":
                return 202, {}, None
            return 200, {}, ok(message, {"tools": []})
        return self.start(route=scripted(answer), **kwargs)

    def methods(self):
        return [message.get("method") for message in self.seen]

    def purposes(self):
        return [(entry["purpose"], entry["outcome"]) for entry in self.fetcher.log.entries]


class Stateless(Base):
    """C10: a server of the newer generation."""

    def test_ready_after_one_request_and_every_request_says_who_it_is(self):
        client = self.start(doc=walk_profile(), generation="modern")
        self.assertTrue(client.initialize())
        summary = client.summary()
        self.assertEqual((summary["status"], summary["protocol_version"], summary["generation"], summary["probe"], summary["session"],
                          summary["answered_as"]), ("ready", "2026-07-28", "stateless", "answered", False, "json"))
        self.assertEqual(self.fake.methods(), ["server/discover"])
        listed = client.list_tools()
        self.assertEqual((listed.complete, len(listed.tools)), (True, 5))
        self.assertIsNotNone(client.call("search", keyword="data"))
        self.assertIsNone(client.close())
        # No handshake, no notification, no session, no teardown.
        self.assertEqual(self.fake.methods(), ["server/discover", "tools/list", "tools/call"])
        self.assertEqual({hit[0] for hit in self.portal.hits}, {"POST"})
        for message in self.fake.received:
            self.assertEqual(message["params"]["_meta"], META, message["method"])
        self.assertEqual(self.fake.received[2]["params"], {"name": "search_datasets", "arguments": {"keyword": "data"}, "_meta": META})
        self.assertEqual(self.fake.headers, [
            {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover", "Mcp-Name": None, "Mcp-Session-Id": None},
            {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list", "Mcp-Name": None, "Mcp-Session-Id": None},
            {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": "search_datasets", "Mcp-Session-Id": None}])
        self.assertEqual(self.purposes(), [("mcp:server/discover", "answered"), ("mcp:tools/list", "answered"),
                                           ("mcp:tools/call", "answered")])

    def run_check(self, speak="auto", **switches):
        self.fake = McpFake(tools=walk_tools(), **switches)
        self.portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_generation=speak,
                                    mcp_profile=Profile.load(json.dumps(comparable_profile()).encode()))
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {f["id"]: f for f in self.document["findings"]}
        return {f["id"]: f["status"] for f in self.document["findings"] if f["layer"] == 5}

    def test_the_whole_walk_in_the_newer_generation(self):
        statuses = self.run_check(generation="modern")
        self.assertEqual(self.fake.calls(), [(name, arguments) for name, arguments in EXPECTED_CALLS])
        self.assertEqual({name: status for name, status in statuses.items() if status != "pass"}, {"mcp.annotations": "fail"})
        self.assertEqual({self.findings[name]["status"] for name in (TOTAL, FIELDS, ROWS)}, {"pass"})
        section = self.document["mcp"]
        self.assertEqual((section["client"]["protocol_version"], section["client"]["generation"], section["client"]["probe"],
                          section["transport"]["requests"], section["teardown"], section["walk"]["calls_sent"]),
                         ("2026-07-28", "stateless", "answered", 18, None, 16))
        evidence = self.findings["mcp.connect"]["evidence"]
        self.assertEqual((evidence["generation"], evidence["probe"], evidence["protocol_version"], evidence["session_issued"]),
                         ("stateless", "answered", "2026-07-28", False))
        self.assertIn("Protocol revision 2026-07-28 (no handshake).", self.results.report(self.document))
        self.assertNotIn("initialize", self.fake.methods())
        self.assertTrue(all(message["params"]["_meta"] == META for message in self.fake.received))

    def test_an_older_server_is_found_by_the_probe_and_walked_as_before(self):
        statuses = self.run_check()
        self.assertEqual(self.fake.methods()[:4], ["server/discover", "initialize", "notifications/initialized", "tools/list"])
        self.assertEqual(self.fake.calls(), [(name, arguments) for name, arguments in EXPECTED_CALLS])  # the approval survived the probe
        self.assertEqual({name: status for name, status in statuses.items() if status != "pass"}, {"mcp.annotations": "fail"})
        client = self.document["mcp"]["client"]
        self.assertEqual((client["protocol_version"], client["generation"], client["probe"]), ("2025-11-25", "handshake", "fell-back"))
        self.assertEqual(self.document["mcp"]["transport"]["requests"], 20)  # the probe is one of them
        self.assertIn("Protocol revision 2025-11-25.", self.results.report(self.document))
        older = self.document
        self.run_check(generation="modern")
        self.assertIn("the runs spoke different generations of the MCP protocol to the server",
                      compare.compare(older, self.document)["notes"])

    def test_a_server_that_serves_both_is_spoken_to_in_the_newer(self):
        client = self.start(generation="both")
        self.assertTrue(client.initialize())
        self.assertEqual((client.protocol_version, self.fake.methods()), ("2026-07-28", ["server/discover"]))

    def test_the_operators_setting(self):
        client = self.start(speak="handshake", generation="both")
        self.assertTrue(client.initialize())
        self.assertEqual((client.protocol_version, client.probe, self.fake.methods()),
                         ("2025-11-25", None, ["initialize", "notifications/initialized"]))
        client = self.start(speak="stateless")  # an older server, and only the newer form allowed
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, client.offered_version, self.fake.methods()), ("not-stateless", None, ["server/discover"]))
        with self.assertRaises(ValueError):
            Fetcher(BASE + "/", mcp_endpoint=BASE + "/mcp", mcp_generation="newest")

    def test_the_option(self):
        from unittest import mock
        from opendata_agent_check import cli
        for arguments, expected in ((["--mcp-generation", "stateless"], "stateless"), (["--mcp-generation", "handshake"], "handshake")):
            with tempfile.TemporaryDirectory() as out, mock.patch("opendata_agent_check.cli.Run") as run, \
                    mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                cli.main(["check", BASE + "/", "--mcp", BASE + "/mcp", "--out", os.path.join(out, "o"), *arguments])
                self.assertEqual(run.call_args[0][0].mcp_generation, expected)
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.main(["check", BASE + "/", "--mcp", BASE + "/mcp", "--mcp-generation", "newest"])

    def test_over_stdio(self):
        with tempfile.TemporaryDirectory() as directory:
            record = os.path.join(directory, "record.jsonl")
            config = {"record": record, "tools": "walk", "switches": {"generation": "modern"}}
            fetcher = Fetcher(BASE + "/", limits=QUICK, mcp_generation="auto",
                              mcp_command=mcpstdio.command(sys.executable, [CHILD, json.dumps(config)], environ=ENVIRON),
                              mcp_profile=Profile.load(json.dumps(walk_profile()).encode()))
            client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
            self.addCleanup(fetcher.mcp_stop)
            self.assertTrue(client.initialize())
            self.assertEqual((client.protocol_version, client.answered_as, client.stateless), ("2026-07-28", "stdio", True))
            client.list_tools()
            self.assertIsNotNone(client.call("search", keyword="data"))
            self.assertEqual(fetcher.mcp_stop(), "exited")
            received = [json.loads(line)["received"] for line in Path(record).read_text().splitlines() if '"received"' in line]
        self.assertEqual([message["method"] for message in received], ["server/discover", "tools/list", "tools/call"])
        self.assertTrue(all(message["params"]["_meta"] == META for message in received))


class Probe(Base):
    """What each answer to the probe is taken as: the newer generation, the older, or the end."""

    def falls_back(self, discover, offered="2025-11-25", probe="fell-back", **kwargs):
        client = self.scripted(discover, **kwargs)
        self.assertTrue(client.initialize())
        self.assertEqual(self.methods(), ["server/discover", "initialize", "notifications/initialized"])
        self.assertEqual(self.seen[1]["params"]["protocolVersion"], offered)
        self.assertNotIn("_meta", self.seen[1]["params"])
        self.assertEqual((client.status, client.protocol_version, client.probe, client.stateless), ("ready", offered, probe, False))
        return client

    def stops(self, discover, status, **kwargs):
        client = self.scripted(discover, **kwargs)
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.methods()), (status, ["server/discover"]))  # nothing was sent after it
        self.assertEqual(len(self.portal.hits), 1)
        return client

    def test_answers_an_older_server_gives(self):
        html = {"Content-Type": "text/html"}
        for name, discover in (
                ("method not found", lambda m: (200, {}, error(m, -32601))),
                ("invalid params", lambda m: (200, {}, error(m, -32602))),
                ("invalid request, 400", lambda m: (400, {}, error(m, -32600))),
                ("a session is required", lambda m: (400, {}, error(m, -32000))),
                ("404 with a page", lambda m: (404, html, b"<html><title>Not found</title></html>")),
                ("405 and nothing", lambda m: (405, {}, None)),
                ("400 and JSON that is not JSON-RPC", lambda m: (400, {}, {"message": "bad request"})),
                ("a result that is not a discovery", lambda m: (200, {}, ok(m, {"tools": []}))),
                ("another request's answer", lambda m: (200, {}, {"jsonrpc": "2.0", "id": 999, "result": DISCOVERED})),
                ("200 and a page", lambda m: (200, html, b"<html><title>Welcome</title></html>")),
                ("not JSON at all", lambda m: (200, {"Content-Type": "application/json"}, b"{nope")),
        ):
            with self.subTest(answer=name):
                self.falls_back(discover)

    def test_a_server_that_knows_the_newer_form_and_serves_an_older_revision(self):
        unsupported = lambda supported: (lambda m: (400, {}, error(m, -32022, {"requested": "2026-07-28", "supported": supported})))
        self.falls_back(unsupported(["2025-06-18", "2024-11-05"]), offered="2025-06-18", probe="unsupported-version")
        self.falls_back(unsupported(["2025-03-26", "2025-11-25"]), offered="2025-11-25", probe="unsupported-version")
        self.falls_back(lambda m: (200, {}, ok(m, {"supportedVersions": ["2025-06-18"], "capabilities": {}})), offered="2025-06-18",
                        probe="unsupported-version")
        for supported in (["1999-01-01"], [], "2025-11-25", None, [1, 2]):
            with self.subTest(supported=supported):
                client = self.stops(unsupported(supported), "unsupported-version")
                self.assertEqual(client.offered_version, "other")
        client = self.stops(lambda m: (400, {}, error(m, -32022)), "unsupported-version")

    def test_answers_that_end_the_session(self):
        for name, discover, status in (
                ("header mismatch", lambda m: (400, {}, error(m, -32020)), "protocol-error"),
                ("missing capability", lambda m: (200, {}, error(m, -32021)), "protocol-error"),
                ("no capabilities", lambda m: (200, {}, ok(m, {"supportedVersions": ["2026-07-28"]})), "protocol-error"),
                ("capabilities that are a list", lambda m: (200, {}, ok(m, dict(DISCOVERED, capabilities=[]))), "protocol-error"),
                ("versions that are not text", lambda m: (200, {}, ok(m, dict(DISCOVERED, supportedVersions=["2026-07-28", 5]))), "protocol-error"),
                ("a server error", lambda m: (500, {}, error(m, -32603)), "http-status"),
                ("a redirect", lambda m: (302, {"Location": "/elsewhere"}, None), "redirect-refused"),
                ("a rate limit", lambda m: (429, {"Retry-After": "60"}, None), "refused"),
                ("authentication", lambda m: (401, {"WWW-Authenticate": "Bearer"}, error(m, -32001)), "auth-required"),
        ):
            with self.subTest(answer=name):
                self.stops(discover, status)

    def test_an_error_too_large_to_read_is_not_a_reason_to_shake_hands(self):
        big = lambda m: (400, {}, dict(error(m, -32601), padding="x" * 5000))
        self.stops(big, "too-large", mcp_limits=McpLimits(max_message_bytes=2000))
        self.falls_back(lambda m: (400, {}, dict(error(m, -32601), padding="x" * 500)), mcp_limits=McpLimits(max_message_bytes=2000))

    def test_the_probe_is_charged_and_a_spent_budget_sends_no_handshake(self):
        client = self.scripted(lambda m: (200, {}, error(m, -32601)), mcp_limits=McpLimits(max_requests=1))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.methods()), ("budget", ["server/discover"]))
        self.assertEqual(self.purposes(), [("mcp:server/discover", "answered"), ("mcp:initialize", "budget")])
        self.assertEqual(self.fetcher.mcp_summary()["requests"], 1)

    def test_a_request_from_the_server_during_the_probe_is_not_answered(self):
        asks = {"jsonrpc": "2.0", "id": "srv-1", "method": "ping"}
        notice = {"jsonrpc": "2.0", "method": "notifications/message", "params": {}}
        stream = {"Content-Type": "text/event-stream"}
        client = self.scripted(lambda m: (200, stream, events(asks, notice, ok(m, DISCOVERED))))
        self.assertTrue(client.initialize())
        self.assertEqual((client.stateless, client.server_requests, client.server_requests_answered, client.notifications,
                          client.answered_as), (True, 1, 0, 1, "sse"))
        self.assertEqual(self.methods(), ["server/discover"])  # no reply was posted
        # ... nor on a later stream in this generation.
        self.seen.clear()
        client = self.scripted(lambda m: (200, {}, ok(m, DISCOVERED)))
        client.initialize()
        self.portal.routes["/mcp"] = scripted(lambda m: (self.seen.append(m), (200, stream, events(asks, ok(m, {"tools": []}))))[1])
        self.assertTrue(client.list_tools().complete)
        self.assertEqual((client.server_requests_answered, self.methods()), (0, ["server/discover", "tools/list"]))

    def test_the_probe_goes_nowhere_but_the_paired_endpoint(self):
        client = self.scripted(lambda m: (307, {"Location": "https://elsewhere.test/mcp"}, None))
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, len(self.portal.hits)), ("redirect-refused", 1))
        self.assertEqual(len({entry["address"] for entry in self.fetcher.log.entries if entry["sent"]}), 1)  # the vetted one


class StageReview(Probe):
    """Findings of the stage's security review."""
    test_answers_an_older_server_gives = None
    test_a_server_that_knows_the_newer_form_and_serves_an_older_revision = None
    test_answers_that_end_the_session = None
    test_an_error_too_large_to_read_is_not_a_reason_to_shake_hands = None
    test_the_probe_is_charged_and_a_spent_budget_sends_no_handshake = None
    test_a_request_from_the_server_during_the_probe_is_not_answered = None
    test_the_probe_goes_nowhere_but_the_paired_endpoint = None

    def test_a_discovery_result_inside_an_http_error_is_not_a_discovery(self):
        for status in (400, 404, 405):
            with self.subTest(status=status):
                client = self.falls_back(lambda m, status=status: (status, {}, ok(m, DISCOVERED)))
                self.assertFalse(client.stateless)

    def test_an_unreadable_answer_falls_back_only_on_the_statuses_an_older_server_gives(self):
        coded = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
        self.stops(lambda m: (500, coded, b"\x1f\x8b not really"), "transport-error")
        self.stops(lambda m: (503, {"Content-Type": "text/plain"}, b"busy"), "http-status")
        self.stops(lambda m: (400, coded, b"\x1f\x8b not really"), "transport-error")  # not decoded: it proves nothing
        self.stops(lambda m: (200, dict(coded, **{"Content-Type": "text/html"}), b"\x1f\x8b not really"), "transport-error")

    def test_a_page_that_was_not_read_to_its_end_is_not_a_reason_to_shake_hands(self):
        from opendata_agent_check import fetcher
        page = b"<html><title>Not found</title>" + b"<p>padding</p>" * (fetcher.CHALLENGE_SCAN // 10) + b"</html>"
        self.assertGreater(len(page), fetcher.CHALLENGE_SCAN)
        self.stops(lambda m: (404, {"Content-Type": "text/html"}, page), "transport-error")
        self.stops(lambda m: (200, {"Content-Type": "text/html"}, page), "transport-error")
        client = self.falls_back(lambda m: (200, {"Content-Type": "text/html"}, b"<html><title>Welcome</title></html>"))

    def test_a_list_of_revisions_is_taken_whole_or_not_at_all(self):
        unsupported = lambda supported: (lambda m: (400, {}, error(m, -32022, {"supported": supported})))
        self.stops(unsupported(["2025-11-25", 7]), "unsupported-version")
        self.stops(unsupported(["2025-11-25", None]), "unsupported-version")

    def test_what_is_reported_is_the_generation_that_was_spoken(self):
        client = self.stops(lambda m: (500, {}, None), "http-status")
        self.assertEqual((client.summary()["generation"], client.summary()["probe"]), (None, None))
        client = self.scripted(lambda m: (200, {}, error(m, -32601)), speak="stateless")
        self.assertFalse(client.initialize())
        self.assertEqual((client.summary()["generation"], client.summary()["probe"], self.methods()), (None, None, ["server/discover"]))
        client = self.falls_back(lambda m: (200, {}, error(m, -32601)))
        self.assertEqual(client.summary()["generation"], "handshake")
        client = self.scripted(lambda m: (200, {}, ok(m, DISCOVERED)))
        client.initialize()
        self.assertEqual((client.summary()["generation"], client.summary()["probe"]), ("stateless", "answered"))

    def test_a_list_change_after_the_discovery_answer_ends_the_approval(self):
        notice = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        stream = {"Content-Type": "text/event-stream"}
        tools = [{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in walk_tools()]
        seen = []

        def answer(message):
            seen.append(message)
            if message["method"] == "server/discover":
                return 200, stream, events(ok(message, DISCOVERED), notice)
            return 200, {}, ok(message, {"tools": tools})
        client = self.start(route=scripted(answer), doc=walk_profile())
        self.assertTrue(client.initialize())
        self.assertTrue(client.list_tools().complete)
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.denied, [m["method"] for m in seen]), ("list-changed", ["server/discover", "tools/list"]))

    def test_a_results_file_from_before_generations_were_recorded(self):
        current = {"mcp": {"endpoint": {"origin": BASE, "id": "a", "query": False}, "client": {"protocol_version": "2026-07-28",
                                                                                              "generation": "stateless"}}}
        earlier = {"mcp": {"endpoint": {"origin": BASE, "id": "a", "query": False}, "client": {"protocol_version": "2025-11-25"}}}
        self.assertEqual(compare._mcp_difference(earlier, current), "the runs spoke different generations of the MCP protocol to the server")
        same = {"mcp": {"endpoint": {"origin": BASE, "id": "a", "query": False}, "client": {"protocol_version": "2025-06-18",
                                                                                           "generation": "handshake"}}}
        self.assertNotEqual(compare._mcp_difference(earlier, same), "the runs spoke different generations of the MCP protocol to the server")


class SecondRound(Probe):
    """Findings of the second confirmation round."""
    test_answers_an_older_server_gives = None
    test_a_server_that_knows_the_newer_form_and_serves_an_older_revision = None
    test_answers_that_end_the_session = None
    test_an_error_too_large_to_read_is_not_a_reason_to_shake_hands = None
    test_the_probe_is_charged_and_a_spent_budget_sends_no_handshake = None
    test_a_request_from_the_server_during_the_probe_is_not_answered = None
    test_the_probe_goes_nowhere_but_the_paired_endpoint = None

    def test_a_session_id_from_a_stateless_server_is_not_sent_back_or_written(self):
        secret = "SESSIONSECRET-0123456789"
        tools = [{"name": secret, "inputSchema": {"type": "object", "properties": {}}}, {"name": f"get_{secret}", "inputSchema": {"type": "object"}}]
        seen = []

        def answer(message):
            seen.append(message)
            headers = {"Mcp-Session-Id": secret}
            if message["method"] == "server/discover":
                return 200, headers, ok(message, DISCOVERED)
            return 200, headers, ok(message, {"tools": tools})
        client = self.start(route=scripted(answer))
        self.assertTrue(client.initialize())
        listed = client.list_tools()
        self.assertTrue(listed.complete)
        self.assertEqual({hit[0] for hit in self.portal.hits}, {"POST"})
        self.assertNotIn(secret, client.text(listed.tools[0]["name"]))
        self.assertNotIn(secret, client.text(listed.tools[1]["name"]))
        self.assertFalse(client.summary()["session"])
        self.assertNotIn(secret, self.fetcher.log.dumps())
        # Something that is not an id at all is not an answer this client goes on from.
        client = self.start(route=scripted(lambda m: (200, {"Mcp-Session-Id": "bad id \u00e9"}, ok(m, DISCOVERED))))
        self.assertFalse(client.initialize())
        self.assertEqual(client.status, "protocol-error")

    def test_a_body_that_was_not_read_is_not_a_reason_to_shake_hands(self):
        plain = {"Content-Type": "text/plain"}
        big = b"x" * (1024 * 1024)
        for status in (200, 400, 404):
            with self.subTest(status=status):
                self.stops(lambda m, status=status: (status, plain, big), "transport-error")
        # Read to its end, the same kind of answer is an older server's.
        self.falls_back(lambda m: (404, plain, b"not found"))
        self.falls_back(lambda m: (200, plain, b"hello"))

    def test_a_reply_is_a_reply_however_it_came(self):
        both = lambda m: dict(ok(m, DISCOVERED), method="tools/list")
        client = self.falls_back(lambda m: (200, {}, both(m)))  # a method and a result: not a reply
        self.assertFalse(client.stateless)
        self.falls_back(lambda m: (200, {}, dict(ok(m, DISCOVERED), error={"code": -32000, "message": "x"})))
        self.falls_back(lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"]}))


class LastRound(Probe):
    """Findings of the third confirmation round."""
    test_answers_an_older_server_gives = None
    test_a_server_that_knows_the_newer_form_and_serves_an_older_revision = None
    test_answers_that_end_the_session = None
    test_an_error_too_large_to_read_is_not_a_reason_to_shake_hands = None
    test_the_probe_is_charged_and_a_spent_budget_sends_no_handshake = None
    test_a_request_from_the_server_during_the_probe_is_not_answered = None
    test_the_probe_goes_nowhere_but_the_paired_endpoint = None

    def test_a_server_that_changes_its_session_id_gets_none_of_them_written(self):
        first, second = "FIRSTSESSION-0123456789", "SECONDSESSION-0123456789"
        tools = [{"name": first, "inputSchema": {"type": "object"}}, {"name": second, "inputSchema": {"type": "object"}}]

        def answer(message):
            if message["method"] == "server/discover":
                return 200, {"Mcp-Session-Id": first}, ok(message, DISCOVERED)
            return 200, {"Mcp-Session-Id": second}, ok(message, {"tools": tools})
        client = self.start(route=scripted(answer))
        client.initialize()
        listed = client.list_tools()
        for tool in listed.tools:
            self.assertNotIn("SESSION", client.text(tool["name"]))
        # Across a fallback too: an id shown on the probe and another given by the handshake.
        def older(message):
            if message["method"] == "server/discover":
                return 200, {"Mcp-Session-Id": first}, error(message, -32601)
            if message["method"] == "initialize":
                return 200, {"Mcp-Session-Id": second}, ok(message, INIT)
            return 202, {}, None
        client = self.start(route=scripted(older))
        self.assertTrue(client.initialize())
        self.assertEqual(client.text(f"{first} and {second}").count("SESSION"), 0)
        # More ids than a session may show: the server is not gone on with.
        count = iter(range(100))
        client = self.start(route=scripted(lambda m: (200, {"Mcp-Session-Id": f"ROTATING-{next(count):04d}-0123456789"},
                                                      ok(m, DISCOVERED if m["method"] == "server/discover" else {"tools": []}))))
        client.initialize()
        for _ in range(12):
            client._listings = 0
            client.list_tools()
        self.assertEqual(client.status, "protocol-error")

    def test_a_discovery_stream_cut_short_after_its_answer_ends_the_session(self):
        from opendata_agent_check import fetcher
        stream = {"Content-Type": "text/event-stream"}
        tail = b": padding\n" * (fetcher.MCP_DRAIN_MAX // 8)
        self.assertGreater(len(tail), fetcher.MCP_DRAIN_MAX)
        self.stops(lambda m: (200, stream, events(error(m, -32601)) + tail), "stream-ended")
        self.falls_back(lambda m: (200, stream, events(error(m, -32601))))  # the same answer on a stream that ends cleanly

    def test_the_connection_summary_does_not_speak_of_a_handshake_that_was_not_made(self):
        case = Stateless("run_check")
        try:
            case.run_check(generation="modern")
            self.assertEqual(case.findings["mcp.connect"]["summary"],
                             "The server answered discovery in the 2026-07-28 revision, which has no handshake.")
            case.run_check()
            self.assertEqual(case.findings["mcp.connect"]["summary"], "The server completed the MCP handshake.")
        finally:
            case.doCleanups()


class StdioProbe(unittest.TestCase):
    def open(self, limits=None, mcp_limits=None, **config):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.record = os.path.join(self.directory.name, "record.jsonl")
        config["record"] = self.record
        self.fetcher = Fetcher(BASE + "/", limits=limits or QUICK, mcp_limits=mcp_limits, mcp_generation="auto",
                               mcp_command=mcpstdio.command(sys.executable, [CHILD, json.dumps(config)], environ=ENVIRON))
        self.channel = self.fetcher.mcp_channel()
        self.addCleanup(self.channel.stop)
        return McpClient(self.channel, self.fetcher.redactor)

    def methods(self):
        settle(self.channel, self.record)
        return [json.loads(line)["received"].get("method") for line in Path(self.record).read_text().splitlines() if '"received"' in line]

    def test_an_older_program_answers_the_probe_with_an_error(self):
        client = self.open()
        self.assertTrue(client.initialize())
        self.assertEqual((client.protocol_version, client.probe), ("2025-11-25", "fell-back"))
        self.assertEqual(self.methods(), ["server/discover", "initialize", "notifications/initialized"])

    def test_a_program_that_never_answers_the_probe_is_still_shaken_hands_with(self):
        client = self.open(limits=Limits(hop_timeout=10.0, io_timeout=0.4), silent="server/discover")
        began = time.monotonic()
        self.assertTrue(client.initialize())
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual((client.status, client.probe, self.channel.spawned, self.channel.closed), ("ready", "fell-back", 1, None))
        self.assertEqual([(e["purpose"], e["outcome"], e["sent"]) for e in self.fetcher.log.entries][0],
                         ("mcp:server/discover", "unanswered", True))
        self.assertEqual(len(client.list_tools().tools), 7)  # the same program, not stopped by the wait

    def test_a_late_answer_to_the_probe_is_an_unexpected_response(self):
        client = self.open(limits=Limits(hop_timeout=10.0, io_timeout=0.4), hold="server/discover")
        self.assertTrue(client.initialize())
        self.assertEqual((client.status, client.unexpected, client.stateless), ("ready", 1, False))

    def test_the_probes_wait_is_one_cutoff(self):
        client = self.open()
        client.initialize()
        notice = b'{"jsonrpc":"2.0","method":"notifications/message","params":{}}'
        for _ in range(50):
            self.channel._queue.put(("line", notice))
        hop = mcpstdio.Hop("error")
        began = time.monotonic()
        seen = []

        def slow(data, hop):
            seen.append(data)
            time.sleep(0.05)  # frames that are not the answer keep arriving and being read
            return False
        self.channel._read(slow, time.monotonic() + 30, hop, cutoff=time.monotonic() + 0.3)
        self.assertEqual((hop.outcome, hop.detail), ("unanswered", "probe-unanswered"))
        self.assertLess(time.monotonic() - began, 2)
        self.assertLess(len(seen), 50)
        # Where the exchange's own deadline comes first, it is the deadline that was reached.
        hop = mcpstdio.Hop("error")
        deadline = time.monotonic() + 0.2
        self.channel._read(lambda data, hop: False, deadline, hop, cutoff=deadline)
        self.assertEqual((hop.outcome, hop.detail), ("deadline", "read-deadline"))

    def test_a_program_that_ends_on_the_probe_is_not_shaken_hands_with(self):
        client = self.open(exit_mid="server/discover")
        self.assertFalse(client.initialize())
        self.assertEqual((client.status, self.methods()), ("stream-ended", ["server/discover"]))


class Gate(Base):
    """C4 with the newer form: only the ticket, only the fixed metadata, only on the methods that carry it."""

    def ready(self):
        client = self.start(doc=walk_profile(), generation="modern")
        client.initialize()
        client.list_tools()
        return client

    def call(self, params, ident=50, **more):
        return dict({"jsonrpc": "2.0", "id": ident, "method": "tools/call", "params": params}, **more)

    def test_only_the_ticket_with_only_the_fixed_metadata(self):
        self.ready()
        good = {"name": "search_datasets", "arguments": {"keyword": "data"}}
        for name, meta in (("an extra member", dict(META, progressToken=1)),
                           ("another revision", dict(META, **{"io.modelcontextprotocol/protocolVersion": "2025-11-25"})),
                           ("a capability", dict(META, **{"io.modelcontextprotocol/clientCapabilities": {"sampling": {}}})),
                           ("another client", dict(META, **{"io.modelcontextprotocol/clientInfo": {"name": "x", "version": "1"}})),
                           ("a member missing", {key: value for key, value in META.items() if "clientInfo" not in key}),
                           ("not an object", "2026-07-28"), ("empty", {})):
            with self.subTest(meta=name):
                self.assertEqual(self.channel.authorise("search", {"keyword": "data"}), good)
                with self.assertRaises(ValueError):
                    self.channel.post(self.call(dict(good, _meta=meta)))
                with self.assertRaises(ValueError):  # the ticket was spent on the attempt
                    self.channel.post(self.call(dict(good, _meta=META)))
        # The right metadata beside another call, and beside no ticket at all.
        self.channel.authorise("search", {"keyword": "data"})
        with self.assertRaises(ValueError):
            self.channel.post(self.call({"name": "search_datasets", "arguments": {"keyword": "other"}, "_meta": META}))
        with self.assertRaises(ValueError):
            self.channel.post(self.call(dict(good, _meta=META)))
        self.assertEqual(self.fake.calls(), [])
        # The control, once.
        self.channel.authorise("search", {"keyword": "data"})
        self.assertEqual(self.channel.post(self.call(dict(good, _meta=META))).outcome, "answered")
        with self.assertRaises(ValueError):
            self.channel.post(self.call(dict(good, _meta=META), ident=51))
        self.assertEqual(self.fake.calls(), [("search_datasets", {"keyword": "data"})])

    def test_the_metadata_goes_with_this_generations_methods_and_nothing_else(self):
        self.ready()
        sent = len(self.portal.hits)
        discover = {"jsonrpc": "2.0", "id": 60, "method": "server/discover", "params": {"_meta": META}}
        for message in (
                {"jsonrpc": "2.0", "id": 61, "method": "initialize", "params": {"protocolVersion": "2026-07-28", "_meta": META}},
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"_meta": META}},
                {"jsonrpc": "2.0", "method": "tools/list", "params": {"_meta": META}},  # no id: a notification
                {"jsonrpc": "2.0", "id": 62, "method": "subscriptions/listen", "params": {"_meta": META}},
                {"jsonrpc": "2.0", "id": 63, "method": "server/discover"},
                {"jsonrpc": "2.0", "id": 64, "method": "server/discover", "params": {}},
                {"jsonrpc": "2.0", "id": 65, "method": "server/discover", "params": {"_meta": META, "extra": 1}},
                dict(discover, extra=1),
                {"jsonrpc": "2.0", "id": 66, "method": "tools/list", "params": {"_meta": dict(META, more=1)}},
        ):
            with self.subTest(message=str(message)[:70]):
                with self.assertRaises(ValueError):
                    self.channel.post(message)
        # A stateless request takes no session and no other revision from its caller.
        for extra in ({"session": "abc"}, {"protocol_version": "2025-11-25"}):
            with self.assertRaises(ValueError):
                self.channel.post(discover, **extra)
        self.assertEqual(len(self.portal.hits), sent)
        self.assertEqual(self.channel.post(discover).outcome, "answered")
        self.assertEqual(self.fake.headers[-1]["MCP-Protocol-Version"], "2026-07-28")


class InputRequired(Stateless):
    test_ready_after_one_request_and_every_request_says_who_it_is = None
    test_the_whole_walk_in_the_newer_generation = None
    test_an_older_server_is_found_by_the_probe_and_walked_as_before = None
    test_a_server_that_serves_both_is_spoken_to_in_the_newer = None
    test_the_operators_setting = None
    test_the_option = None
    test_over_stdio = None

    def test_a_call_the_server_will_not_finish_without_input_fails_and_the_walk_goes_on(self):
        self.run_check(generation="modern", input_required="get_dataset")
        rows = {item["key"]: (item["status"], item["detail"]) for item in self.findings["mcp.dataset"]["items"]}
        self.assertEqual({status for status, _ in rows.values()}, {"fail"})
        self.assertIn("asked for input", next(iter(rows.values()))[1])
        # An expected error does not pass on it.
        probes = {item["key"]: item["status"] for item in self.findings["mcp.errors"]["items"]}
        self.assertEqual(probes["missing dataset, uuid"], "fail")
        self.assertEqual(probes["missing resource (rows), uuid"], "pass")
        # Nothing was retried, and the later steps ran.
        self.assertEqual(len([name for name, _ in self.fake.calls() if name == "get_dataset"]), 3)
        self.assertEqual((len(self.fake.calls()), self.findings["mcp.rows"]["status"]), (16, "pass"))
        self.assertEqual(self.document["mcp"]["walk"]["answers_read"], 13)  # three were answered and not finished
        self.assertEqual(self.document["mcp"]["client"]["status"], "ready")

    def test_a_list_that_is_not_complete_is_a_protocol_error(self):
        client = self.scripted(lambda m: (200, {}, ok(m, DISCOVERED)))
        client.initialize()
        self.portal.routes["/mcp"] = scripted(lambda m: (200, {}, ok(m, {"resultType": "input_required", "requestState": "x"})))
        listed = client.list_tools()
        self.assertEqual((listed.complete, client.status), (False, "protocol-error"))


if __name__ == "__main__":
    unittest.main()
