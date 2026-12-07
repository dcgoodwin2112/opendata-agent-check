"""Phase 2, stage 3: profiles, the grant and the gate (C4, C5, C6, C7).

Every refusal is asserted as zero `tools/call` messages received by the fake
server, beside a positive control that does send one.
"""

import copy
import json
import unittest

from opendata_agent_check import mcpbroker
from opendata_agent_check.mcpbroker import Denied, Exact, Grant, Profile, ProfileError
from opendata_agent_check.mcpclient import McpClient
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from .mcp_fake import DEMO_DATASETS, McpFake, demo_tools
from .support import PUBLIC_IP, ROBOTS_NONE, SECOND_IP, Portal, Wiring, make_fetcher, page
from .test_mcp_client import INIT, events, ok, scripted, server

BASE = "https://portal.test"
SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in demo_tools(DEMO_DATASETS)}
BINDINGS = {
    "search_datasets": {"search": {"keyword": {"from": "keyword"}}},
    "get_dataset": {"get_dataset": {"id": {"from": "dataset"}}},
    "query_rows": {"query_rows": {"resource_id": {"from": "resource"}, "columns": {"from": "columns"},
                                  "limit": {"from": "limit"}, "offset": {"from": "offset"}}},
    "sample_rows": {"sample_rows": {"resource_id": {"from": "resource"}, "n": {"from": "limit"}}},
}


def document(tools=("search_datasets", "get_dataset", "query_rows", "sample_rows"), **changes):
    made = {"format": mcpbroker.FORMAT, "name": "demo", "version": "1", "tools": {
        name: {"input_schema": copy.deepcopy(SCHEMAS[name]),
               "capabilities": {capability: {"arguments": copy.deepcopy(arguments)} for capability, arguments in BINDINGS[name].items()}}
        for name in tools}}
    made.update(changes)
    return made


def load(doc) -> Profile:
    return Profile.load(json.dumps(doc).encode())


def listing(names=None):
    return [{k: v for k, v in tool.items() if k != "handler"} for tool in demo_tools(DEMO_DATASETS)
            if names is None or tool["name"] in names]


def serving(call, tools=None):
    """A scripted server that lists `tools` and answers each tool call with call(message)."""

    def answer(message):
        method = (message or {}).get("method")
        if method == "initialize":
            return 200, {}, ok(message, INIT)
        if method == "tools/list":
            return 200, {}, ok(message, {"tools": tools if tools is not None else listing()})
        if method == "tools/call":
            return call(message)
        return 202, {}, None

    return scripted(answer)


class Base(unittest.TestCase):
    def start(self, profile=None, tools=None, route=None, endpoint=BASE + "/mcp", wiring=None, routes=None, **switches):
        self.fake = McpFake(tools=tools, **switches)
        self.portal = Portal(routes={"/": page(), "/robots.txt": ROBOTS_NONE, "/mcp": route or self.fake.route, **(routes or {})})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, wiring, mcp_endpoint=endpoint,
                                    mcp_profile=load(profile) if isinstance(profile, dict) else profile)
        self.channel = self.fetcher.mcp_channel()
        self.client = McpClient(self.channel, self.fetcher.redactor)
        return self.client

    def ready(self, **kwargs):
        client = self.start(**kwargs)
        self.assertTrue(client.initialize())
        client.list_tools()
        return client

    def calls(self):
        return self.fake.calls()

    def posts(self):
        return [hit for hit in self.portal.hits if hit[0] == "POST"]


class Control(Base):
    def test_one_approved_call_is_sent_exactly_as_bound(self):
        client = self.ready(profile=document())
        result = client.call("search", keyword="air")
        self.assertEqual(self.calls(), [("search_datasets", {"keyword": "air"})])
        self.assertEqual(result["structuredContent"]["total"], 1)
        self.assertEqual((client.status, client.denied, client.calls), ("ready", None, 1))
        sent = [m for m in self.fake.received if m.get("method") == "tools/call"][0]
        self.assertEqual(set(sent), {"jsonrpc", "id", "method", "params"})
        self.assertEqual(self.fetcher.log.entries[-1]["purpose"], "mcp:tools/call")
        # Several inputs, an optional one left out, and a second tool.
        client.call("query_rows", resource="r1", columns=["station"], limit=2)
        client.call("sample_rows", resource="r1", limit=3)
        self.assertEqual(self.calls()[1:], [("query_rows", {"resource_id": "r1", "columns": ["station"], "limit": 2}),
                                            ("sample_rows", {"resource_id": "r1", "n": 3})])
        self.assertEqual(self.fetcher.mcp_grant_summary()["calls"], 3)

    def test_nothing_of_a_call_is_logged_or_kept(self):
        secret = [dict(DEMO_DATASETS[0], title="Air RESULTSECRET-9")]
        client = self.ready(profile=document(), tools=demo_tools(secret))
        result = client.call("search", keyword="Air")
        self.assertIn("RESULTSECRET-9", json.dumps(result))
        written = self.fetcher.log.dumps() + json.dumps(client.summary()) + json.dumps(self.fetcher.mcp_summary())
        self.assertNotIn("RESULTSECRET", json.dumps(self.fetcher.mcp_grant_summary()))
        for text in ("RESULTSECRET", "search_datasets", '"Air"', "keyword"):
            self.assertNotIn(text, written)

    def test_a_tools_own_refusal_of_one_call_does_not_end_the_session(self):
        error = lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32602, "message": "bad"}})
        client = self.ready(profile=document(), route=serving(error))
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.status, client.call_error, client.error_code, client.denied), ("ready", -32602, None, None))
        # A code outside the reserved range is not kept; the call still counts as answered with an error.
        other = lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": 31337, "message": "bad"}})
        client = self.ready(profile=document(), route=serving(other))
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.status, client.call_error), ("ready", 0))
        self.assertIsNone(client.call("search", keyword=""))
        self.assertEqual((client.call_error, client.denied), (None, "input"))


class Refusals(Base):
    """C4: each way a call is not permitted, with zero calls on the wire."""

    def refused(self, client, word, capability="search", **inputs):
        before = len(self.posts())
        self.assertIsNone(client.call(capability, **(inputs or {"keyword": "air"})))
        self.assertEqual((client.denied, self.calls(), len(self.posts())), (word, [], before))

    def test_no_profile_even_when_the_server_lists_an_approved_tool_list(self):
        # The copied list: the very tools a profile approves, and no pairing.
        client = self.ready()
        self.refused(client, "no-profile")
        self.assertIsNone(self.fetcher.mcp_grant_summary())
        message = {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "search_datasets", "arguments": {"keyword": "air"}}}
        with self.assertRaises(ValueError):
            self.channel.post(message)
        self.assertEqual(self.calls(), [])

    def test_a_tool_the_profile_does_not_approve(self):
        # C6: annotated read-only by the server, absent from the profile.
        client = self.ready(profile=document(tools=("search_datasets",)))
        self.refused(client, "no-capability", capability="get_dataset", dataset="d1")
        for name in ("delete_dataset", "fetch_from", "get_dataset"):
            with self.assertRaises(ValueError):
                self.channel.post({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": name, "arguments": {"id": "d1"}}})
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.fetcher.mcp_grant_summary()["unapproved_listed"], 6)
        client.call("search", keyword="air")
        self.assertEqual(len(self.calls()), 1)

    def test_a_schema_that_differs_from_the_profiles(self):
        # C5: by a keyword, by a number's type, by an added property, by a decimal's last digit.
        changes = {
            "keyword": lambda s: s["properties"]["keyword"].update(maxLength=10),
            "type": lambda s: s["properties"].update(keyword={"type": "string", "minLength": 1.0}),
            "added": lambda s: s["properties"].update(extra={"type": "string"}),
            "required": lambda s: s.update(required=[]),
        }
        for name, change in changes.items():
            with self.subTest(name=name):
                tools = demo_tools(DEMO_DATASETS)
                tools[0]["inputSchema"] = copy.deepcopy(tools[0]["inputSchema"])  # the demo tools share their property schemas
                change(tools[0]["inputSchema"])
                client = self.ready(profile=document(), tools=tools)
                self.refused(client, "schema-differs")
                self.assertEqual(self.fetcher.mcp_grant_summary()["decisions"]["search_datasets"], "schema-differs")
                # The other tools of the profile are still callable.
                client.call("get_dataset", dataset="d1")
                self.assertEqual(self.calls(), [("get_dataset", {"id": "d1"})])

    def test_numbers_are_compared_as_written(self):
        base = {"type": "object", "properties": {"q": {"type": "number", "minimum": 0.1}}}
        profile = {"format": mcpbroker.FORMAT, "name": "n", "version": "1", "tools": {"t": {
            "input_schema": base, "capabilities": {"search": {"arguments": {"q": {"const": 1}}}}}}}
        data = json.dumps(profile).encode()
        for listed, decision in ((b'{"type":"object","properties":{"q":{"type":"number","minimum":0.1}}}', "approved"),
                                 (b'{"properties":{"q":{"minimum":0.1,"type":"number"}},"type":"object"}', "approved"),
                                 (b'{"type":"object","properties":{"q":{"type":"number","minimum":0.10000000000000001}}}', "schema-differs"),
                                 (b'{"type":"object","properties":{"q":{"type":"number","minimum":1e-1}}}', "schema-differs")):
            with self.subTest(listed=listed):
                grant = Grant(Profile.load(data), BASE)
                grant.listed([{"name": "t", "inputSchema": mcpbroker.loads(listed)}])
                self.assertEqual(grant.decisions()["t"], decision)
        self.assertTrue(mcpbroker.same(mcpbroker.loads(b"[1, 1.5, true, null]"), mcpbroker.loads(b"[1, 1.5, true, null]")))
        for a, b in ((b"1", b"1.0"), (b"1", b"true"), (b"0", b"false"), (b"[1]", b"[1, 1]"), (b'{"a":1}', b'{"a":1,"b":1}'),
                     (b'{"a":1}', b'{"b":1}'), (b"null", b"0"), (b'"1"', b"1")):
            self.assertFalse(mcpbroker.same(mcpbroker.loads(a), mcpbroker.loads(b)), (a, b))
        self.assertIsInstance(mcpbroker.loads(b"1.5"), Exact)
        for bad in (b"1e999", b"NaN", b'{"a":1,"a":2}', b"\xff"):
            with self.assertRaises((ValueError, RecursionError)):
                mcpbroker.loads(bad)

    def test_a_tool_listed_twice_or_not_at_all(self):
        tools = demo_tools(DEMO_DATASETS)
        client = self.ready(profile=document(), tools=tools + [dict(tools[0])])
        self.refused(client, "listed-twice")
        client = self.ready(profile=document(), tools=tools[1:])
        self.refused(client, "not-listed")

    def test_a_list_that_was_not_read_to_its_end(self):
        client = self.start(profile=document(), page_size=1, tools=demo_tools(DEMO_DATASETS) * 2)
        self.assertTrue(client.initialize())
        self.assertFalse(client.list_tools().complete)
        self.refused(client, "no-listing")
        # And before any listing, or before the handshake.
        client = self.start(profile=document())
        self.refused(client, "not-ready")
        self.assertTrue(client.initialize())
        self.refused(client, "no-listing")

    def test_inputs_the_tool_will_not_put_in_an_argument(self):
        client = self.ready(profile=document())
        cases = [
            ("search", {"keyword": ""}), ("search", {"keyword": "x" * 201}), ("search", {"keyword": "see http://evil.test/"}),
            ("search", {"keyword": 5}), ("search", {}), ("search", {"keyword": "air", "limit": 5}),
            ("search", {"keyword": "air", "server_url": "http://evil.test"}), ("search", {"keyword": "air", "_meta": {}}),
            ("get_dataset", {"dataset": "../etc"}), ("get_dataset", {"dataset": "a/b"}), ("get_dataset", {"dataset": None}),
            ("query_rows", {"resource": "r1", "columns": []}), ("query_rows", {"resource": "r1", "columns": ["x"] * 51}),
            ("query_rows", {"resource": "r1", "columns": ["x" * 129]}), ("query_rows", {"resource": "r1", "columns": "station"}),
            ("query_rows", {"resource": "r1", "limit": 0}), ("query_rows", {"resource": "r1", "limit": 101}),
            ("query_rows", {"resource": "r1", "limit": True}), ("query_rows", {"resource": "r1", "limit": 5.0}),
            ("query_rows", {"resource": "r1", "offset": -1}), ("query_rows", {"resource": "r1", "offset": 1_000_001}),
            ("query_rows", {"columns": ["station"]}),
        ]
        for capability, inputs in cases:
            with self.subTest(capability=capability, inputs=str(inputs)[:50]):
                before = len(self.posts())
                self.assertIsNone(client.call(capability, **inputs))
                self.assertEqual((client.denied, self.calls(), len(self.posts())), ("input", [], before))
        for capability in ("delete", "tools/call", "", None, 5):
            self.assertIsNone(client.call(capability, keyword="air"))
            self.assertEqual((client.denied, self.calls()), ("no-capability", []))
        # The bounds themselves pass.
        client.call("query_rows", resource="r1", columns=["x" * 128] * 50, limit=100, offset=1_000_000)
        client.call("search", keyword="x" * 200)
        self.assertEqual(len(self.calls()), 2)

    def test_an_argument_the_matched_schema_does_not_allow(self):
        # The profile maps the run's limit (1 to 100) to a property the schema caps at 50.
        client = self.ready(profile=document())
        self.refused(client, "arguments", capability="sample_rows", resource="r1", limit=51)
        client.call("sample_rows", resource="r1", limit=50)
        self.assertEqual(self.calls(), [("sample_rows", {"resource_id": "r1", "n": 50})])

    def test_the_call_budget(self):
        client = self.ready(profile=document())
        for _ in range(40):
            self.assertIsNotNone(client.call("search", keyword="air"))
        before = len(self.posts())
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, len(self.calls()), len(self.posts())), ("call-budget", 40, before))

    def test_the_channel_sends_only_the_ticket(self):
        client = self.ready(profile=document())
        call = lambda params, **extra: dict({"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": params}, **extra)
        good = {"name": "search_datasets", "arguments": {"keyword": "air"}}
        # An otherwise valid call, with no ticket.
        with self.assertRaises(ValueError):
            self.channel.post(call(good))
        variants = [
            {"name": "search_datasets", "arguments": {"keyword": "other"}},
            {"name": "get_dataset", "arguments": {"keyword": "air"}},
            {"name": "search_datasets", "arguments": {"keyword": "air"}, "_meta": {"progressToken": 1}},
            {"name": "search_datasets"}, {"arguments": {"keyword": "air"}}, None, [],
            {"name": "search_datasets", "arguments": {"keyword": "air", "extra": 1}},
        ]
        for params in variants:
            with self.subTest(params=str(params)[:60]):
                self.assertEqual(self.channel.authorise("search", {"keyword": "air"}), good)
                with self.assertRaises(ValueError):
                    self.channel.post(call(params))
                # The ticket was spent on the attempt: the right request no longer passes either.
                with self.assertRaises(ValueError):
                    self.channel.post(call(good))
        self.channel.authorise("search", {"keyword": "air"})
        with self.assertRaises(ValueError):
            self.channel.post(call(good, extra=1))
        self.assertEqual(self.calls(), [])
        # The control: the ticket itself passes once, and only once.
        self.channel.authorise("search", {"keyword": "air"})
        self.assertEqual(self.channel.post(call(good), protocol_version="2025-11-25").outcome, "answered")
        with self.assertRaises(ValueError):
            self.channel.post(call(good))
        self.assertEqual(self.calls(), [("search_datasets", {"keyword": "air"})])
        # A refused request for a ticket leaves no earlier one behind, and a lapse takes the one in hand.
        self.channel.authorise("search", {"keyword": "air"})
        with self.assertRaises(Denied):
            self.channel.authorise("search", {"keyword": ""})
        with self.assertRaises(ValueError):
            self.channel.post(call(good))
        self.assertEqual(len(self.calls()), 1)
        # A later ticket replaces an unused one.
        self.channel.authorise("search", {"keyword": "air"})
        self.channel.authorise("get_dataset", {"dataset": "d1"})
        with self.assertRaises(ValueError):
            self.channel.post(call(good))
        self.assertEqual(len(self.calls()), 1)
        self.channel.authorise("search", {"keyword": "air"})
        self.channel.lapse("list-changed")
        with self.assertRaises(ValueError):
            self.channel.post(call(good))
        self.assertEqual(len(self.calls()), 1)

    def test_a_refusal_from_the_origin_stops_calls(self):
        client = self.ready(profile=document())
        self.portal.routes["/"] = page(status=429)
        self.fetcher.fetch(BASE + "/", purpose="x")
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.status, self.calls()), ("refused", []))

    def test_a_grant_is_made_by_its_fetcher_and_for_an_endpoint(self):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        with self.assertRaises(ValueError):
            make_fetcher(portal, mcp_profile=load(document()))
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_profile=load(document()))
        other = make_fetcher(portal, mcp_endpoint=BASE + "/other", mcp_profile=load(document()))
        self.assertIsNot(fetcher._mcp_grant, other._mcp_grant)
        # A listing given to one fetcher's grant approves nothing on another's channel.
        channel = fetcher.mcp_channel()
        channel.listed(listing())
        with self.assertRaises(Denied) as refusal:
            other.mcp_channel().authorise("search", {"keyword": "air"})
        self.assertEqual((refusal.exception.reason, portal.hits), ("no-listing", []))
        # A second list given to the same grant ends its approval, whoever gives it.
        self.assertEqual(channel.authorise("search", {"keyword": "air"})["name"], "search_datasets")
        channel.listed(listing())
        with self.assertRaises(Denied) as refusal:
            channel.authorise("search", {"keyword": "air"})
        self.assertEqual(refusal.exception.reason, "list-changed")


class StageReview(Base):
    """Cases the stage review raised."""

    def test_a_listed_name_that_is_not_text_does_not_stop_the_run(self):
        tools = listing() + [{"name": ["search_datasets"], "inputSchema": {}}, {"name": {"a": 1}}, {"name": None}, "x"]
        client = self.ready(profile=document(), route=serving(lambda m: (200, {}, ok(m, {"content": []})), tools=tools))
        summary = self.fetcher.mcp_grant_summary()
        self.assertEqual((summary["decisions"]["search_datasets"], summary["unapproved_listed"]), ("approved", 7))
        self.assertEqual(client.call("search", keyword="air"), {"content": []})

    def test_a_second_listing_that_breaks_off_still_ends_the_approval(self):
        pages = iter([{"tools": listing()}, {"tools": [], "nextCursor": 5}])
        seen = []

        def answer(message):
            method = message.get("method")
            if method == "tools/list":
                return 200, {}, ok(message, next(pages))
            if method == "tools/call":
                seen.append(message)
                return 200, {}, ok(message, {"content": []})
            return (200, {}, ok(message, INIT)) if method == "initialize" else (202, {}, None)

        client = self.ready(profile=document(), route=scripted(answer))
        self.assertEqual((client.list_tools().reason, client.status), ("invalid-cursor", "ready"))
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, seen), ("list-changed", []))

    def test_a_schema_with_a_rule_over_the_whole_arguments_object_is_not_loaded(self):
        for keyword, value in (("maxProperties", 1), ("minProperties", 1), ("oneOf", []), ("dependentRequired", {}), ("patternProperties", {}),
                               ("propertyNames", {}), ("if", {}), ("allOf", []), ("not", {}), ("$ref", "#/x")):
            with self.subTest(keyword=keyword):
                doc = document()
                doc["tools"]["query_rows"]["input_schema"][keyword] = value
                with self.assertRaises(ProfileError) as refused:
                    load(doc)
                self.assertIn("cannot enforce", str(refused.exception))
        doc = document()
        doc["tools"]["query_rows"]["input_schema"].update({"title": "t", "description": "d", "$schema": "https://json-schema.org/draft/2020-12/schema"})
        load(doc)

    def test_no_call_after_the_session_is_closed(self):
        for session in (True, False):
            with self.subTest(session=session):
                client = self.ready(profile=document(), session=session)
                ticket = self.channel.authorise("search", {"keyword": "air"})
                client.close()
                self.assertIsNone(client.call("search", keyword="air"))
                self.assertEqual((client.denied, self.calls()), ("not-ready", []))
                with self.assertRaises(Denied) as refusal:
                    self.channel.authorise("search", {"keyword": "air"})
                self.assertEqual(refusal.exception.reason, "closed")
                with self.assertRaises(ValueError):
                    self.channel.post({"jsonrpc": "2.0", "id": 50, "method": "tools/call", "params": ticket})
                self.assertEqual((self.calls(), client.list_tools().reason), ([], "not-ready"))

    def test_a_bound_written_as_a_decimal_is_held_exactly(self):
        schema = mcpbroker.loads(b'{"type":"integer","minimum":0.99999999999999999999,"maximum":99.999999999999999999}')
        self.assertEqual([mcpbroker._satisfies(value, schema) for value in (0, 1, 99, 100)], [False, True, True, False])
        schema = mcpbroker.loads(b'{"type":"integer","minimum":1.0,"maximum":1e2}')
        self.assertEqual([mcpbroker._satisfies(value, schema) for value in (0, 1, 100, 101)], [False, True, True, False])

    def test_a_format_that_is_not_text_is_a_profile_error(self):
        for value in (["uri"], {"a": 1}, 5, None):
            doc = document()
            doc["tools"]["search_datasets"]["input_schema"]["properties"]["other"] = {"type": "string", "format": value}
            load(doc)  # unbound, and not a destination: nothing to refuse
            self.assertFalse(mcpbroker.is_destination("q", {"format": value}))

    def test_a_schema_nested_too_deep_to_compare_is_not_approved(self):
        deep = {}
        for _ in range(600):
            deep = {"a": deep}
        doc = document()
        doc["tools"]["search_datasets"]["input_schema"]["properties"]["unbound"] = deep
        profile = load(doc)
        tools = listing()
        tools[0] = dict(tools[0], inputSchema=doc["tools"]["search_datasets"]["input_schema"])
        grant = Grant(profile, BASE)
        grant.listed(tools)
        self.assertEqual((grant.decisions()["search_datasets"], grant.decisions()["get_dataset"]), ("schema-differs", "approved"))

    def test_a_bound_no_number_can_hold_is_a_profile_error(self):
        for bound in (b"1e-9999999999999999999", b"1E+9999999999999999999"):
            for source in (b'{"const": 1}', b'{"from": "limit"}'):
                data = (b'{"format":"' + mcpbroker.FORMAT.encode() + b'","name":"n","version":"1","tools":{"t":{"input_schema":'
                        b'{"type":"object","properties":{"q":{"type":"number","minimum":' + bound + b'}}},'
                        b'"capabilities":{"search":{"arguments":{"q":' + source + b"}}}}}}")
                with self.subTest(bound=bound, source=source):
                    with self.assertRaises(ProfileError):
                        Profile.load(data)

    def test_an_expired_session_ends_the_approval_for_any_client_of_the_channel(self):
        expired = {"now": False}

        def answer(message):
            method = message.get("method")
            if method == "initialize":
                return 200, {"Mcp-Session-Id": "session-abcdef"}, ok(message, INIT)
            if method == "tools/list":
                return (404, {}, None) if expired["now"] else (200, {}, ok(message, {"tools": listing()}))
            return (202, {}, None) if method == "notifications/initialized" else (200, {}, ok(message, {"content": []}))

        client = self.ready(profile=document(), route=scripted(answer))
        self.assertEqual(self.channel.authorise("search", {"keyword": "air"})["name"], "search_datasets")
        expired["now"] = True
        client.list_tools()
        self.assertEqual(client.status, "session-expired")
        # A second client given the same channel starts a new session; the old listing approves nothing in it.
        again = McpClient(self.channel, self.fetcher.redactor)
        expired["now"] = False
        self.assertTrue(again.initialize())
        self.assertIsNone(again.call("search", keyword="air"))
        self.assertIn(again.denied, ("list-changed", "not-ready"))
        with self.assertRaises(Denied):
            self.channel.authorise("search", {"keyword": "air"})

    def test_a_failed_request_ends_the_approval(self):
        client = self.ready(profile=document(), route=serving(lambda m: (500, {}, None)))
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual(client.status, "http-status")
        with self.assertRaises(Denied) as refusal:
            self.channel.authorise("search", {"keyword": "air"})
        self.assertEqual(refusal.exception.reason, "not-ready")

    def test_a_request_that_was_never_written_is_not_logged_as_sent(self):
        client = self.ready(profile=document())
        plain = Portal(tls=False, routes={})  # the handshake fails: no request is written
        self.addCleanup(plain.close)
        self.fetcher.wiring.routes[PUBLIC_IP] = plain.port
        self.assertIsNone(client.call("search", keyword="air"))
        entry = self.fetcher.log.entries[-1]
        self.assertEqual((entry["purpose"], entry["sent"], client.status), ("mcp:tools/call", False, "transport-error"))
        self.assertEqual((self.fetcher.mcp_grant_summary()["called"], plain.hits, self.calls()), ({}, [], []))
        self.assertTrue(all(e["sent"] for e in self.fetcher.log.entries[:-1]))

    def test_a_decimal_constant_is_not_loaded(self):
        base = {"type": "object", "properties": {"q": {"type": "number"}}}
        for text, loads in ((b"0.10000000000000001", False), (b"0.5", False), (b"1e2", False), (b"2", True), (b"true", False), (b'"x"', False)):
            with self.subTest(text=text):
                data = (b'{"format":"' + mcpbroker.FORMAT.encode() + b'","name":"n","version":"1","tools":{"t":{"input_schema":'
                        + json.dumps(base).encode() + b',"capabilities":{"search":{"arguments":{"q":{"const":' + text + b"}}}}}}}")
                if loads:
                    Profile.load(data)
                else:
                    with self.assertRaises(ProfileError):
                        Profile.load(data)


class ListChanges(Base):
    def stream(self, *messages):
        return 200, {"Content-Type": "text/event-stream"}, events(*messages)

    def test_a_second_listing_ends_the_approval(self):
        client = self.ready(profile=document())
        client.list_tools()
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, self.calls()), ("list-changed", []))

    def test_a_change_notified_during_the_listing(self):
        changed = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        route = server(list=lambda m: self.stream(changed, ok(m, {"tools": listing()})))
        client = self.ready(profile=document(), route=route)
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, client.notifications), ("list-changed", 1))
        self.assertEqual([hit for hit in self.portal.hits if b"tools/call" in str(hit).encode()], [])

    def test_a_change_notified_just_after_the_answer(self):
        changed = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        route = server(list=lambda m: self.stream(ok(m, {"tools": listing()}), {"jsonrpc": "2.0", "id": "s1", "method": "ping"}, changed))
        client = self.ready(profile=document(), route=route)
        self.assertIsNone(client.call("search", keyword="air"))
        # The notice ends the approval; the request that came with it is not answered: the read was over.
        self.assertEqual((client.denied, client.notifications, client.server_requests, len(self.posts())), ("list-changed", 1, 0, 3))
        seen = []

        def call(message):
            seen.append(message["params"])
            return self.stream(ok(message, {"content": []}), changed)

        client = self.ready(profile=document(), route=serving(call))
        self.assertEqual(client.call("search", keyword="air"), {"content": []})
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, len(seen)), ("list-changed", 1))
        # Events after the answer are bounded and never parsed as an answer.
        many = [{"jsonrpc": "2.0", "method": "notifications/progress"}] * 40 + [changed]
        route = server(list=lambda m: self.stream(ok(m, {"tools": listing()}), *many))
        client = self.ready(profile=document(), route=route)
        self.assertEqual(client.notifications, 16)
        # More came than are kept: one of them may have been the notice, so the approval ends.
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, len(self.posts())), ("stream-unchecked", 3))
        # Exactly as many as are kept, none of them the notice: the approval stands.
        route = server(list=lambda m: self.stream(ok(m, {"tools": listing()}), *many[:16]))
        client = self.ready(profile=document(), route=route)
        self.assertEqual((client.notifications, self.channel.authorise("search", {"keyword": "air"})["name"]), (16, "search_datasets"))

    def test_a_notice_that_comes_in_a_later_read_and_a_stream_left_open(self):
        import time
        changed = b'data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n\n'

        def route(late, hold):
            def handle(handler):
                length = int(handler.headers.get("Content-Length") or 0)
                message = json.loads(handler.rfile.read(length))
                method = message.get("method")
                if method == "notifications/initialized":
                    handler.send_response(202)
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                    return
                result = INIT if method == "initialize" else {"tools": listing()} if method == "tools/list" else {"content": []}
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.end_headers()
                handler.wfile.write(events(ok(message, result)))
                handler.wfile.flush()
                if method == "tools/list":
                    time.sleep(0.15)  # the answer has been read by now: what follows is another read
                    if late in ("flood", "some"):
                        # Comments, which are not events: 70 KiB is more than is read after an answer, 60 KiB is not.
                        handler.wfile.write((b": " + b"x" * 1021 + b"\n") * (70 if late == "flood" else 60))
                    elif late:
                        handler.wfile.write(changed)
                    handler.wfile.flush()
                    time.sleep(hold)
                handler.close_connection = True
            return handle

        from opendata_agent_check.fetcher import Limits
        for late, hold, word in ((True, 0, "list-changed"), (False, 1.2, "stream-unchecked"), (False, 0, None),
                                 ("flood", 0, "stream-unchecked"), ("some", 0, None)):
            with self.subTest(late=late, hold=hold):
                self.fake = McpFake()
                self.portal = Portal(routes={"/mcp": route(late, hold)})
                self.addCleanup(self.portal.close)
                self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_profile=load(document()),
                                            limits=Limits(hop_timeout=5.0, io_timeout=0.4))
                self.channel = self.fetcher.mcp_channel()
                client = McpClient(self.channel, self.fetcher.redactor)
                self.assertTrue(client.initialize())
                listed = client.list_tools()
                # The list itself was answered either way.
                self.assertEqual((listed.complete, len(listed.tools), client.status), (True, 7, "ready"))
                result = client.call("search", keyword="air")
                self.assertEqual((client.denied, result is None), (word, word is not None))

    def test_a_change_notified_during_a_call_stops_the_next_one(self):
        changed = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        seen = []

        def call(message):
            seen.append(message["params"])
            return self.stream(changed, ok(message, {"content": []}))

        client = self.ready(profile=document(), route=serving(call))
        self.assertEqual(client.call("search", keyword="air"), {"content": []})
        self.assertIsNone(client.call("search", keyword="air"))
        self.assertEqual((client.denied, len(seen)), ("list-changed", 1))
        # Another notification is not one.
        other = {"jsonrpc": "2.0", "method": "notifications/progress"}
        route = server(list=lambda m: self.stream(other, ok(m, {"tools": listing()})))
        client = self.ready(profile=document(), route=route)
        self.assertEqual(self.channel.authorise("search", {"keyword": "air"})["name"], "search_datasets")


class Destinations(Base):
    """C7: a destination argument holds the portal origin of the run and nothing else."""

    def fetching(self, **source):
        doc = document(tools=("search_datasets",))
        doc["tools"]["fetch_from"] = {"input_schema": copy.deepcopy(SCHEMAS["fetch_from"]),
                                      "capabilities": {"get_schema": {"arguments": {"server_url": source or {"bind": "portal-origin"}}}}}
        return doc

    def test_the_call_carries_the_portal_origin(self):
        client = self.ready(profile=self.fetching())
        self.assertIsNotNone(client.call("get_schema"))
        self.assertEqual(self.calls(), [("fetch_from", {"server_url": BASE})])
        # No input reaches it, and none is passed through.
        for inputs in ({"server_url": "https://evil.test"}, {"keyword": "https://evil.test"}, {"resource": "r1"}):
            self.assertIsNone(client.call("get_schema", **inputs))
            self.assertEqual((client.denied, len(self.calls())), ("input", 1))
        for url in ("https://evil.test", BASE + "/", BASE.upper(), "http://portal.test"):
            with self.assertRaises(ValueError):
                self.channel.post({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                   "params": {"name": "fetch_from", "arguments": {"server_url": url}}})
        self.assertEqual(len(self.calls()), 1)

    def test_it_is_the_portals_origin_whatever_the_endpoints(self):
        other = Portal(routes={})
        self.addCleanup(other.close)
        self.fake = McpFake()
        other.routes["/mcp"] = self.fake.route
        wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, wiring, mcp_endpoint="https://second.test/mcp", mcp_profile=load(self.fetching()))
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        self.assertTrue(client.initialize())
        client.list_tools()
        client.call("get_schema")
        self.assertEqual(self.fake.calls(), [("fetch_from", {"server_url": BASE})])

    def test_a_profile_that_would_aim_a_call_elsewhere_is_not_loaded(self):
        for source in ({"from": "keyword"}, {"const": "https://evil.test"}, {"const": "evil.test"}, {"bind": "mcp-origin"}):
            with self.subTest(source=source):
                with self.assertRaises(ProfileError):
                    load(self.fetching(**source))
        # Left unbound, though optional or required.
        doc = self.fetching()
        doc["tools"]["fetch_from"]["capabilities"]["get_schema"]["arguments"] = {}
        with self.assertRaises(ProfileError):
            load(doc)
        doc["tools"]["fetch_from"]["input_schema"]["required"] = []
        with self.assertRaises(ProfileError) as refused:
            load(doc)
        self.assertIn("destination", str(refused.exception))
        # However the property is named or typed.
        for name, schema in (("baseUrl", {"type": "string"}), ("ckan_host", {"type": "string"}), ("SITE", {"type": "string"}),
                             ("target", {"type": "string", "format": "uri"}), ("endpoint-url", {"type": "string"})):
            with self.subTest(name=name):
                doc = document(tools=("search_datasets",))
                doc["tools"]["search_datasets"]["input_schema"]["properties"][name] = schema
                with self.assertRaises(ProfileError):
                    load(doc)
                doc["tools"]["search_datasets"]["capabilities"]["search"]["arguments"][name] = {"bind": "portal-origin"}
                if "format" not in schema:
                    load(doc)
        for name, schema in (("curl_like", {"type": "string"}), ("hosted", {"type": "boolean"}), ("q", {"type": "string", "format": "date"})):
            self.assertFalse(mcpbroker.is_destination(name, schema), name)


class Loading(Base):
    def rejected(self, doc_or_bytes, words):
        data = doc_or_bytes if isinstance(doc_or_bytes, bytes) else json.dumps(doc_or_bytes).encode()
        with self.assertRaises(ProfileError) as refused:
            Profile.load(data)
        self.assertIn(words, str(refused.exception))

    def test_a_profile_that_loads(self):
        data = json.dumps(document()).encode()
        profile = Profile.load(data)
        import hashlib
        self.assertEqual((profile.name, profile.version, profile.sha256, len(profile.tools)),
                         ("demo", "1", hashlib.sha256(data).hexdigest(), 4))
        self.assertEqual(profile.provides, {"search": "search_datasets", "get_dataset": "get_dataset",
                                            "query_rows": "query_rows", "sample_rows": "sample_rows"})
        doc = document(notes="free text")
        doc["tools"]["search_datasets"]["capabilities"]["search"]["result"] = {"source": "structured", "rows": "results", "total": "total"}
        doc["tools"]["search_datasets"]["capabilities"]["search"]["arguments"]["keyword"] = {"const": "fixed"}
        load(doc)

    def test_malformed_profiles(self):
        def changed(change):
            doc = document()
            change(doc)
            return doc

        tool = lambda doc: doc["tools"]["search_datasets"]
        arguments = lambda doc: tool(doc)["capabilities"]["search"]["arguments"]
        cases = [
            (b"{", "strict JSON"), (b'{"format": "x", "format": "y"}', "strict JSON"), (b"[]", "format"), (b"x" * (256 * 1024 + 1), "larger"),
            (changed(lambda d: d.update(format="opendata-agent-check/mcp-profile/2")), "format"),
            (changed(lambda d: d.update(extra=1)), "does not know"),
            (changed(lambda d: d.update(name="two words")), "name and version"), (changed(lambda d: d.update(version="")), "name and version"),
            (changed(lambda d: d.update(name=5)), "name and version"),
            (changed(lambda d: d.update(tools={})), "between 1 and 100"), (changed(lambda d: d.update(tools=[])), "between 1 and 100"),
            (changed(lambda d: d["tools"].update({"bad name": tool(d)})), "its name"),
            (changed(lambda d: tool(d).update(extra=1)), "expected input_schema"),
            (changed(lambda d: tool(d)["input_schema"].update(type="array")), "object schema"),
            (changed(lambda d: tool(d)["input_schema"].pop("properties")), "object schema"),
            (changed(lambda d: tool(d)["input_schema"].update(additionalProperties={})), "object schema"),
            (changed(lambda d: tool(d)["input_schema"].update(required="keyword")), "object schema"),
            (changed(lambda d: tool(d).update(capabilities={})), "at least one capability"),
            (changed(lambda d: tool(d)["capabilities"].update(delete={"arguments": {}})), "unknown capability"),
            (changed(lambda d: tool(d)["capabilities"].update(get_dataset={"arguments": {"keyword": {"from": "dataset"}}})), "already provides"),
            (changed(lambda d: tool(d)["capabilities"].update(search={"args": {}})), "arguments object"),
            (changed(lambda d: arguments(d).update(other={"from": "keyword"})), "not a property"),
            (changed(lambda d: arguments(d).update(keyword={"from": "keyword", "const": "x"})), "exactly one"),
            (changed(lambda d: arguments(d).update(keyword={})), "exactly one"),
            (changed(lambda d: arguments(d).update(keyword={"from": "secret"})), "does not know"),
            (changed(lambda d: arguments(d).update(keyword={"const": ["x"]})), "does not know"),
            (changed(lambda d: arguments(d).update(keyword={"const": 5})), "does not allow"),
            (changed(lambda d: arguments(d).update(keyword={"const": "see http://elsewhere.test/"})), "holds an address"),
            (changed(lambda d: arguments(d).clear()), "no source"),
            (changed(lambda d: tool(d)["input_schema"]["properties"]["keyword"].update(pattern="^a")), "cannot enforce"),
            (changed(lambda d: tool(d)["input_schema"]["properties"].update(keyword={"oneOf": []})), "cannot enforce"),
            (changed(lambda d: tool(d)["input_schema"]["properties"].update(keyword=True)), "cannot enforce"),
            (changed(lambda d: tool(d)["input_schema"]["properties"].update(keyword={"type": "object"})), "cannot enforce"),
            (changed(lambda d: tool(d)["input_schema"]["properties"].update(keyword={"type": "string", "maxLength": "5"})), "cannot enforce"),
            (changed(lambda d: tool(d)["input_schema"]["properties"].update(keyword={"type": "array", "items": {"type": "x"}})), "cannot enforce"),
        ]
        for data, words in cases:
            with self.subTest(words=words, data=str(data)[:40]):
                self.rejected(data, words)
        # A property no capability binds may hold anything: it is never sent.
        doc = document()
        tool(doc)["input_schema"]["properties"]["unbound"] = {"oneOf": [{"type": "string"}], "pattern": "x"}
        load(doc)
        # Messages name a tool by position, never by the profile's own text.
        with self.assertRaises(ProfileError) as refused:
            load(changed(lambda d: d["tools"].update({"SECRET NAME": {}})))
        self.assertNotIn("SECRET", str(refused.exception))

    def test_schema_keywords_are_enforced_in_full(self):
        cases = [
            ({"type": "string", "minLength": 2, "maxLength": 3}, ["ab", "abc"], ["a", "abcd", 5, None]),
            ({"type": "string"}, ["", "x" * 2000], ["x" * 2001]),
            ({"type": "integer", "minimum": 1, "maximum": 3}, [1, 3], [0, 4, 2.0, True, "2"]),
            ({"type": "number", "minimum": 0.5}, [0.5, 1, 2.5], [0.4, "1", False]),
            ({"type": "boolean"}, [True, False], [0, 1, "true"]),
            ({"type": "null"}, [None], [0, "", False]),
            ({"type": "array", "items": {"type": "string", "maxLength": 2}, "minItems": 1, "maxItems": 2}, [["a"], ["a", "bc"]],
             [[], ["a", "b", "c"], ["abc"], [1], "a"]),
            ({"type": "string", "enum": ["json", "csv"]}, ["json"], ["xml", 1]),
            ({"type": "integer", "enum": [1, 2]}, [1], [1.0, True, 3]),
            ({"type": "string", "const": "json"}, ["json"], ["csv"]),
        ]
        for schema, good, bad in cases:
            self.assertTrue(mcpbroker._supported(schema), schema)
            for value in good:
                self.assertTrue(mcpbroker._satisfies(value, schema), (schema, value))
            for value in bad:
                self.assertFalse(mcpbroker._satisfies(value, schema), (schema, value))


class Finding(Base):
    """`mcp.profile` and the results record, through a whole run."""

    def run_check(self, profile=None, tools=None, route=None, hide=False, endpoint=BASE + "/mcp", **switches):
        self.fake = McpFake(tools=tools, **switches)
        self.portal = Portal(routes={"/": page(), "/robots.txt": ROBOTS_NONE, "/mcp": route or self.fake.route})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=endpoint, mcp_hide_path=hide,
                                    mcp_profile=load(profile) if profile else None)
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        return next(f for f in self.document["findings"] if f["id"] == "mcp.profile")

    def test_a_matching_profile_passes(self):
        finding = self.run_check(profile=document())
        self.assertEqual((finding["status"], finding["reason"], [item["status"] for item in finding["items"]]), ("pass", None, ["pass"] * 4))
        self.assertEqual([item["key"] for item in finding["items"]], [f"profile tool {n}" for n in (1, 2, 3, 4)])
        self.assertEqual(finding["items"][0]["detail"], "search_datasets: listed with the schema the profile expects")
        self.assertIn("4 of 4 tools of the paired profile", finding["summary"])
        self.assertIn("lists 3 more that the profile does not approve", finding["summary"])
        self.assertEqual((finding["evidence"]["approved"], finding["evidence"]["listed_not_approved"], finding["evidence"]["calls"]), (4, 3, 1))
        self.assertEqual(self.fake.calls(), [("search_datasets", {"keyword": "data"})])
        record = self.document["mcp"]["profile"]
        self.assertEqual((record["name"], record["version"], record["format"], record["tools"], len(record["sha256"])),
                         ("demo", "1", mcpbroker.FORMAT, 4, 64))
        self.assertEqual((self.document["mcp"]["mode"], self.document["mcp"]["walk"]["calls_sent"]), ("walk", 1))
        report = self.results.report(self.document)
        self.assertIn("Profile paired with the endpoint: `demo`, version `1` (4 tools).", report)
        self.assertIn("only those can be called.", report)
        self.assertIn("**1 tool calls were made**, each one the paired profile permits", report)

    def test_a_changed_schema_fails_and_names_the_tool(self):
        tools = copy.deepcopy(listing())
        tools[3]["inputSchema"]["properties"]["limit"]["maximum"] = 5000
        finding = self.run_check(profile=document(), tools=tools[1:])
        rows = {item["key"]: (item["status"], item["detail"]) for item in finding["items"]}
        self.assertEqual(finding["status"], "fail")
        self.assertEqual(rows["profile tool 3"], ("fail", "query_rows: listed with another input schema than the profile expects: it will not be called"))
        self.assertEqual(rows["profile tool 1"], ("fail", "search_datasets: not listed by the server"))
        self.assertEqual(rows["profile tool 2"][0], "pass")
        self.assertIn("| `profile tool 3` | fail | `query_rows: listed with another input schema", self.results.report(self.document))

    def test_no_profile_is_not_applicable_and_the_run_can_be_complete(self):
        finding = self.run_check()
        self.assertEqual((finding["status"], finding["reason"], self.document["mcp"]["profile"]), ("not-applicable", None, None))
        self.assertIn("no tool may be called", finding["summary"])

    def test_a_profile_that_could_not_be_judged(self):
        finding = self.run_check(profile=document(), status=(401, {"WWW-Authenticate": "Bearer"}))
        self.assertEqual((finding["status"], finding["reason"]), ("not-tested", "mcp-not-ready"))
        finding = self.run_check(profile=document(), tools=demo_tools(DEMO_DATASETS) * 2, page_size=1)
        self.assertEqual((finding["status"], finding["reason"], finding["evidence"]["list_state"]), ("not-tested", "budget", "page-limit"))
        route = server(list=lambda m: (200, {}, ok(m, {"tools": [], "nextCursor": 5})))
        finding = self.run_check(profile=document(), route=route)
        self.assertEqual((finding["status"], finding["evidence"]["list_state"]), ("fail", "invalid-cursor"))
        bare = dict(INIT, capabilities={})
        finding = self.run_check(profile=document(), route=server(initialize=lambda m: (200, {}, ok(m, bare))))
        self.assertEqual((finding["status"], finding["reason"]), ("fail", None))
        self.assertIn("No tool may be called", finding["summary"])

    def test_a_profile_name_with_every_character_it_may_have(self):
        finding = self.run_check(profile=document(name="Example_profile.v-2", version="2026_12.07-a"))
        self.assertEqual(finding["status"], "pass")
        self.assertEqual((self.document["mcp"]["profile"]["name"], self.document["mcp"]["profile"]["version"]),
                         ("Example_profile.v-2", "2026_12.07-a"))

    def test_a_profile_is_the_same_profile_whatever_its_name_was_written_as(self):
        from opendata_agent_check import compare
        self.run_check(profile=document())
        before = self.document
        tools = copy.deepcopy(listing())
        tools[0]["inputSchema"]["properties"]["keyword"] = {"type": "string", "maxLength": 9}
        # The server picks the profile's name as its session id, so the name is written as "other".
        route = server(initialize=lambda m: (200, {"Mcp-Session-Id": "demo"}, ok(m, INIT)), list=lambda m: (200, {}, ok(m, {"tools": tools})))
        self.run_check(profile=document(), route=route)
        self.assertEqual(self.document["mcp"]["profile"]["name"], "other")
        result = compare.compare(before, self.document)
        self.assertEqual([(entry["id"], entry["before"], entry["after"]) for entry in result["changed"]], [("mcp.profile", "pass", "fail")])
        self.assertNotIn("the runs used different MCP profiles", result["notes"])
        # Another file is another profile, whatever it calls itself.
        self.run_check(profile=document(notes="a note"), route=route)
        result = compare.compare(before, self.document)
        self.assertIn("the runs used different MCP profiles", result["notes"])
        self.assertEqual(result["changed"], [])

    def test_a_row_is_matched_across_runs_though_its_name_could_not_be_written(self):
        from opendata_agent_check import compare
        broken = copy.deepcopy(listing())
        broken[1]["inputSchema"]["properties"]["id"] = {"type": "string", "maxLength": 9}  # get_dataset fails in both runs
        self.run_check(profile=document(), route=serving(None, tools=broken))
        before = self.document
        worse = copy.deepcopy(broken)
        worse[0]["inputSchema"]["properties"]["keyword"] = {"type": "string", "maxLength": 9}
        # search_datasets now fails too, and the server takes its name as the session id so that it cannot be written.
        route = server(initialize=lambda m: (200, {"Mcp-Session-Id": "search_datasets"}, ok(m, INIT)),
                       list=lambda m: (200, {}, ok(m, {"tools": worse})))
        finding = self.run_check(profile=document(), route=route)
        self.assertEqual((finding["status"], finding["items"][0]["detail"]),
                         ("fail", "listed with another input schema than the profile expects: it will not be called"))
        result = compare.compare(before, self.document)
        changed = {entry["id"]: entry for entry in result["changed"]}
        self.assertEqual(changed["mcp.profile"]["items"], [{"key": "profile tool 1", "before": "pass", "after": "fail"}])

    def test_profile_text_that_must_not_be_written(self):
        doc = document()
        doc["name"], doc["version"] = "k7", "sess-id-123456"
        doc["tools"]["hooks"] = doc["tools"].pop("search_datasets")
        route = server(initialize=lambda m: (200, {"Mcp-Session-Id": "sess-id-123456"}, ok(m, INIT)),
                       list=lambda m: (200, {}, ok(m, {"tools": listing()})))
        self.fake = McpFake()
        self.portal = Portal(routes={"/": page(), "/robots.txt": ROBOTS_NONE, "/hooks/k7/mcp": route})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/hooks/k7/mcp", mcp_hide_path=True, mcp_profile=load(doc))
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2)).run()
        document_ = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(document_, load_schema()), [])
        finding = next(f for f in document_["findings"] if f["id"] == "mcp.profile")
        self.assertEqual((document_["mcp"]["profile"]["name"], document_["mcp"]["profile"]["version"]), ("other", "other"))
        self.assertEqual((finding["evidence"]["profile"], finding["evidence"]["profile_version"]), ("other", "other"))
        self.assertEqual((finding["items"][-1]["key"], finding["items"][-1]["detail"]), ("profile tool 4", "not listed by the server"))
        self.assertEqual(finding["items"][0]["detail"], "get_dataset: listed with the schema the profile expects")
        written = json.dumps(document_) + self.results.report(document_)
        self.assertNotIn("sess-id", written)
        self.assertNotIn('"k7"', written)
        self.assertNotIn("`k7`", written)


if __name__ == "__main__":
    unittest.main()
