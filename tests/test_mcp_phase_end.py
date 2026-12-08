"""Phase 2, phase end: findings of the adversarial pass, each reproduced here."""

import json
import unittest

from opendata_agent_check import compare, mcpbroker
from opendata_agent_check.fetcher import Fetcher, Limits
from opendata_agent_check.mcpbroker import Profile, shipped
from opendata_agent_check.mcpclient import McpClient

from . import fixtures
from .support import Portal, make_fetcher
from .test_mcp_client import INIT, ok, scripted
from .test_mcp_consistency import FIELDS, ROWS, UNTESTED, altered, payload, profile, rule
from .test_mcp_consistency import Base as Consistency
from .test_mcp_profiles import listing
from .test_mcp_walk import BASE, R1, R2


class QuerySecrets(unittest.TestCase):
    def test_a_code_in_the_query_is_hidden_however_the_query_is_punctuated(self):
        for query in ("key=Zq7Kp2Lm", "v=1;key=Zq7Kp2Lm", "key=Zq7Kp2Lm%3BX", "a=b&v=1;key=Zq7Kp2Lm;z=9", "Zq7Kp2Lm"):
            with self.subTest(query=query):
                fetcher = Fetcher(BASE + "/", mcp_endpoint=f"{BASE}/mcp?{query}")
                self.assertTrue(fetcher.mcp_hides("Zq7Kp2Lm"))
                self.assertTrue(fetcher.mcp_hides("get_Zq7Kp2Lm_now"))
                self.assertNotIn("Zq7Kp2Lm", fetcher.redactor.text("the tool Zq7Kp2Lm was listed"))
        # A code that holds "=" (padded base64, or two halves): its body is hidden too.
        for query, body in (("key=c2VjcmV0MTIzNA==", "c2VjcmV0MTIzNA"), ("token=abc123XY=def456ZW", "abc123XY"),
                            ("token=abc123XY=def456ZW", "def456ZW")):
            fetcher = Fetcher(BASE + "/", mcp_endpoint=f"{BASE}/mcp?{query}")
            self.assertTrue(fetcher.mcp_hides(body), query)
            self.assertNotIn(body, fetcher.redactor.text(f"the tool {body} was listed"))
        # Ordinary words in a value are not codes: the report stays free to print them, and tools to be named with them.
        for query in ("tenant=open+data+portal", "toolsets=datasets,search", "mode=readonly;lang=english", "year=2026"):
            fetcher = Fetcher(BASE + "/", mcp_endpoint=f"{BASE}/mcp?{query}")
            for name in ("search_datasets", "get_dataset", "open_data_portal_info"):
                self.assertFalse(fetcher.mcp_hides(name), (query, name))
            text = "The portal is CKAN 2.11.3; 2 of 2 sampled datasets have a description; mcp.search in 2026."
            self.assertEqual(fetcher.redactor.text(text), text, query)
        # A whole value is kept out of the outputs whatever it looks like; a year is not a code, a long number is.
        fetcher = Fetcher(BASE + "/", mcp_endpoint=f"{BASE}/mcp?key=correcthorse&v=7;year=2026;pin=12345678")
        self.assertNotIn("correcthorse", fetcher.redactor.text("the key correcthorse was sent"))
        self.assertFalse(fetcher.mcp_hides("report_2026x"))
        self.assertTrue(fetcher.mcp_hides("get_12345678"))
        # A parameter's name, and an ordinary short value, are still words a tool may be named with.
        fetcher = Fetcher(BASE + "/", mcp_endpoint=f"{BASE}/mcp?format=1;token=Zq7Kp2Lm")
        self.assertFalse(fetcher.mcp_hides("get_format"))
        self.assertFalse(fetcher.mcp_hides("list_tokens"))


class ProbeChallenge(unittest.TestCase):
    def probe(self, status, headers):
        seen = []

        def answer(message):
            seen.append(message.get("method"))
            if message.get("method") == "server/discover":
                return status, headers, {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32600, "message": "no"}}
            if message.get("method") == "initialize":
                return 200, {}, ok(message, INIT)
            return 202, {}, None
        portal = Portal(routes={"/mcp": scripted(answer)})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation="auto", limits=Limits(hop_timeout=5.0, io_timeout=3.0))
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        client.initialize()
        return client.status, seen

    def test_a_demand_for_a_credential_ends_the_check_whatever_its_status(self):
        challenge = {"WWW-Authenticate": 'Bearer error="invalid_request"'}
        for status in (400, 404, 405):
            with self.subTest(status=status):
                self.assertEqual(self.probe(status, challenge), ("auth-required", ["server/discover"]))
        # Without the challenge the same statuses are an older server's.
        self.assertEqual(self.probe(400, {}), ("ready", ["server/discover", "initialize", "notifications/initialized"]))


class Partial(Consistency):
    """A server's word that its answer is partial excuses only what a whole answer would be needed for."""

    DOC = staticmethod(lambda: rule(rule(profile(), "query_rows", "query_rows", rows="results", total="total_rows", truncated="_truncated"),
                                    "get_schema", "get_schema", fields="columns[].name", truncated="_truncated"))

    def test_the_rows_it_did_return_must_still_be_the_apis(self):
        def wrong(document):
            document["results"][0] = {name: "WRONG" for name in document["results"][0]}
            document["_truncated"] = True
        self.go(doc=self.DOC(), tools=altered("query_rows", payload(wrong)))
        self.assertEqual(self.rows(ROWS), {R1: ("fail", None), R2: ("pass", None)})
        self.assertEqual(self.detail(ROWS), "the rows of a partial answer are not the API's first rows")

        def right(document):
            document["results"] = document["results"][:3]
            document["_truncated"] = True
        self.go(doc=self.DOC(), tools=altered("query_rows", payload(right)))
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})

    def test_the_names_it_did_return_must_still_be_the_tables(self):
        def invented(document):
            document["columns"] = document["columns"][:1] + [{"name": "invented_column"}]
            document["_truncated"] = True
        self.go(doc=self.DOC(), tools=altered("get_schema", payload(invented)))
        self.assertEqual(self.rows(FIELDS)[R1], ("fail", None))
        self.assertEqual(self.detail(FIELDS), "a partial answer names a field the API does not describe")

        def some(document):
            document["columns"] = document["columns"][:1]
            document["_truncated"] = True
        self.go(doc=self.DOC(), tools=altered("get_schema", payload(some)))
        self.assertEqual(self.rows(FIELDS)[R1], ("pass", None))  # by the rows' columns; the partial list proves no difference

    def test_a_page_by_offset_that_says_it_is_partial_is_still_placed(self):
        from .test_mcp_walk import walk_tools
        tools = walk_tools(ignore_offset=True)
        for tool in tools:
            if tool["name"] == "query_rows":
                def handler(args, inner=tool["handler"]):
                    result = inner(args)
                    if args.get("offset") == 3 and args.get("resource_id") == R1:
                        document = dict(result["structuredContent"], _truncated=True)
                        return dict(result, structuredContent=document, content=[{"type": "text", "text": json.dumps(document)}])
                    return result
                tool["handler"] = handler
        self.go(doc=self.DOC(), tools=tools)
        paging = {item["key"]: (item["status"], item["detail"]) for item in self.findings["mcp.paging"]["items"]}
        self.assertEqual(paging[R1], ("fail", "the rows of a partial answer are not the ones at the offset asked for"))
        self.assertEqual(paging[R2][0], "fail")  # the same server, without the marker


class PortalBudget(unittest.TestCase):
    def test_the_origin_is_not_handed_over_once_the_portals_own_budget_is_spent(self):
        portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint="https://mcp.test/mcp", mcp_profile=Profile.load(shipped("ckan-mcp-server")),
                               limits=Limits(max_requests=2, hop_timeout=5.0, io_timeout=3.0))
        channel = fetcher.mcp_channel()
        channel.listed([{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in listing("ckan-mcp-server")])
        channel.authorise("search", {"keyword": "data"})
        self.assertEqual(fetcher.fetch(BASE + "/", purpose="home").outcome, "fetched")  # robots.txt, then the page: both spent
        self.assertEqual(fetcher.fetch(BASE + "/api/3/action/status_show", purpose="probe").outcome, "budget")
        with self.assertRaises(mcpbroker.Denied) as refusal:
            channel.authorise("search", {"keyword": "data"})
        self.assertEqual(refusal.exception.reason, "portal-budget")  # a cap, and said as one

    def test_a_spent_portal_budget_is_reported_as_a_budget(self):
        from unittest import mock
        from .test_mcp_profiles import Base as Shipped, ckan_tools
        tools = ckan_tools()
        tools[0].pop("seen")
        case = Shipped("check")
        self.addCleanup(case.doCleanups)
        with mock.patch.object(Fetcher, "_portal_requested", lambda self: "portal-budget"):
            statuses = case.check("ckan-mcp-server", tools, fixtures.ckan_routes(BASE))
        self.assertEqual(case.fake.calls(), [])
        self.assertEqual(statuses["mcp.tools"], ("pass", None))
        for finding in ("mcp.search", "mcp.dataset", "mcp.rows"):
            self.assertEqual(statuses[finding], ("not-tested", "budget"), finding)


class Compared(unittest.TestCase):
    def test_another_setting_is_a_difference_in_what_was_checked(self):
        endpoint = {"origin": BASE, "id": "a", "query": False}
        forced = {"mcp": {"endpoint": endpoint, "client": {"generation": None, "asked_generation": "stateless", "protocol_version": None}}}
        auto = {"mcp": {"endpoint": endpoint, "client": {"generation": "handshake", "asked_generation": "auto", "protocol_version": "2025-11-25"}}}
        self.assertEqual(compare._mcp_difference(forced, auto), "the runs were told to speak different generations of the MCP protocol")
        self.assertIsNone(compare._mcp_difference(auto, json.loads(json.dumps(auto))))



class ColdRead(unittest.TestCase):
    """Findings of the cold read."""

    def walk(self, **kwargs):
        from .test_mcp_walk import Base as Walk
        case = Walk("walk")
        self.addCleanup(case.doCleanups)
        statuses = case.walk(**kwargs)
        return case, statuses

    def test_an_offset_that_counts_from_one_is_not_judged_as_if_it_counted_from_zero(self):
        from .test_mcp_walk import profile as walk_profile, walk_tools
        from_one = {"type": "integer", "minimum": 1}
        tools = walk_tools()
        tools[3]["inputSchema"]["properties"]["offset"] = dict(from_one)
        inner = tools[3]["handler"]
        tools[3]["handler"] = lambda args: inner(dict(args, offset=args["offset"] - 1) if "offset" in args else args)  # a correct server
        doc = walk_profile()
        doc["tools"]["query_rows"]["input_schema"]["properties"]["offset"] = dict(from_one)
        case, statuses = self.walk(doc=doc, tools=tools)
        self.assertEqual((statuses["mcp.rows"], statuses["mcp.paging"]), (("pass", None), ("not-tested", "error")))
        self.assertIn("does not take 0 as an offset", case.details("mcp.paging")[R1])

    def test_an_error_for_a_missing_item_shows_nothing_beside_errors_for_real_ones(self):
        from .mcp_fake import _text
        from .test_mcp_walk import walk_tools
        tools = walk_tools()
        for tool in tools:
            tool["handler"] = lambda args: _text({"error": "cannot reach the portal"}, error=True)
        case, statuses = self.walk(tools=tools)
        self.assertEqual((statuses["mcp.dataset"], statuses["mcp.rows"], statuses["mcp.errors"]),
                         (("fail", None), ("fail", None), ("not-tested", "error")))
        # Beside a tool that works, the error is evidence.
        case, statuses = self.walk()
        self.assertEqual(statuses["mcp.errors"], ("pass", None))

    def test_names_that_write(self):
        from opendata_agent_check.checks.mcp import _reads_only
        for name in ("ckan_datastore_upsert", "harvest_run", "set_dataset_title", "save_resource", "put_item", "get_or_create_dataset",
                     "find_and_delete", "run_harvest", "register_harvest", "datastore_truncate"):
            self.assertFalse(_reads_only({"name": name})[0], name)
        for name in ("get_import_status", "get_harvest_run_result", "list_datasets", "search_datasets", "get_harvest_runs", "get_dataset",
                     "query_datastore", "ckan_package_show", "get_dataset_info", "describe_and_count"):
            self.assertTrue(_reads_only({"name": name})[0], name)

    def test_a_probe_that_ends_the_check_is_not_called_a_handshake(self):
        from .test_mcp_stateless import Stateless
        from .test_mcp_client import scripted as script
        case = Stateless("run_check")
        self.addCleanup(case.doCleanups)
        case.run_check()  # an older server, to build the pieces; then one that answers discovery with a server error
        portal = case.portal
        portal.routes["/mcp"] = script(lambda m: (500, {}, None))
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation="auto")
        from opendata_agent_check.results import Results
        from opendata_agent_check.run import Options, Run
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2)).run()
        connect = next(f for f in results.document()["findings"] if f["id"] == "mcp.connect")
        self.assertEqual(connect["status"], "fail")
        self.assertEqual(connect["summary"], "The endpoint answered the discovery request sent first with an HTTP error status. "
                                             "No handshake was tried; `--mcp-generation handshake` skips discovery.")
        # Told to speak the newer generation only, against an older server: the operator's choice, not the server's fault.
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation="stateless")
        portal.routes["/mcp"] = script(lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "no"}}))
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2)).run()
        connect = next(f for f in results.document()["findings"] if f["id"] == "mcp.connect")
        self.assertEqual((connect["status"], connect["reason"]), ("not-tested", "error"))
        self.assertIn("told to speak that generation only", connect["summary"])


class SecondAudit(unittest.TestCase):
    """Findings of the second audit: what the phase-end fixes left or introduced."""

    def client(self, answer, generation="handshake"):
        portal = Portal(routes={"/mcp": scripted(answer)})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation=generation, limits=Limits(hop_timeout=5.0, io_timeout=3.0))
        return McpClient(fetcher.mcp_channel(), fetcher.redactor)

    def test_more_session_ids_than_are_kept_ends_the_session_in_the_handshake_generation_too(self):
        count = iter(range(100))

        def answer(message):
            headers = {"Mcp-Session-Id": "SESSION-0000-0123456789"} if message.get("method") == "initialize" else \
                {"Mcp-Session-Id": f"ROTATING-{next(count):04d}-0123456789"}
            if message.get("method") == "initialize":
                return 200, headers, ok(message, INIT)
            if message.get("method") == "tools/list":
                return 200, headers, ok(message, {"tools": []})
            return 202, {}, None
        client = self.client(answer)
        client.initialize()
        for _ in range(12):
            client._listings = 0
            client.list_tools()
        self.assertEqual(client.status, "protocol-error")
        self.assertNotIn("ROTATING", client.text(" ".join(f"ROTATING-{n:04d}-0123456789" for n in range(1, 8))))

    def test_a_challenge_is_a_demand_for_a_credential_in_either_generation(self):
        challenge = {"WWW-Authenticate": 'Bearer error="invalid_request"'}
        for generation in ("handshake", "auto"):
            client = self.client(lambda m: (400, challenge, {"jsonrpc": "2.0", "id": m.get("id"), "error": {"code": -32600, "message": "no"}}),
                                 generation)
            client.initialize()
            self.assertEqual(client.status, "auth-required", generation)

    def test_names_that_hold_a_noun_that_is_also_a_write_verb(self):
        from opendata_agent_check.checks.mcp import _reads_only
        for name in ("data_store_search", "ckan_data_set_list", "data_set_show", "blog_post_search", "harvest_run_status",
                     "get_import_status", "ckan_datastore_search", "harvest_run_result_info"):
            self.assertTrue(_reads_only({"name": name})[0], name)
        for name in ("ckan_datastore_upsert", "harvest_run", "set_dataset_title", "store_search_result", "post_search", "dataset_purge",
                     "get_or_create_dataset", "list_and_delete"):
            self.assertFalse(_reads_only({"name": name})[0], name)

    def test_a_partial_page_by_offset_is_not_placed_for_a_tool_that_does_not_take_zero(self):
        from .test_mcp_walk import Base as Walk, profile as walk_profile, walk_tools
        from_one = {"type": "integer", "minimum": 1}
        tools = walk_tools()
        tools[3]["inputSchema"]["properties"]["offset"] = dict(from_one)
        inner = tools[3]["handler"]

        def one_based(args):
            result = inner(dict(args, offset=args["offset"] - 1) if "offset" in args else args)
            if args.get("offset") == 3:
                document = dict(result["structuredContent"], _truncated=True)
                return dict(result, structuredContent=document, content=[{"type": "text", "text": json.dumps(document)}])
            return result
        tools[3]["handler"] = one_based
        doc = rule(walk_profile(), "query_rows", "query_rows", rows="results", total="total_rows", truncated="_truncated")
        doc["tools"]["query_rows"]["input_schema"]["properties"]["offset"] = dict(from_one)
        case = Walk("walk")
        self.addCleanup(case.doCleanups)
        statuses = case.walk(doc=doc, tools=tools)
        self.assertEqual(statuses["mcp.paging"], ("not-tested", "error"))
        self.assertEqual({detail for detail in case.details("mcp.paging").values()}, {"the answer says it is partial"})

    def test_a_tool_whose_answers_cannot_be_read_still_tells_a_real_id_from_a_missing_one(self):
        from .test_mcp_walk import Base as Walk, walk_tools
        tools = walk_tools()
        inner = tools[1]["handler"]

        def text_only(args):
            result = inner(args)
            return result if result.get("isError") else {"content": result["content"]}  # no structured content
        tools[1]["handler"] = text_only
        case = Walk("walk")
        self.addCleanup(case.doCleanups)
        statuses = case.walk(tools=tools)
        self.assertEqual(statuses["mcp.dataset"], ("fail", None))
        self.assertEqual(case.rows("mcp.errors")["missing dataset, uuid"], ("pass", None))

    def test_a_failed_discovery_is_not_called_a_handshake_when_only_the_stateless_generation_was_asked_for(self):
        from opendata_agent_check.results import Results
        from opendata_agent_check.run import Options, Run
        portal = Portal(routes={"/mcp": scripted(lambda m: (500, {}, None)), "/robots.txt": (404, {}, b"")})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation="stateless")
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2)).run()
        connect = next(f for f in results.document()["findings"] if f["id"] == "mcp.connect")
        self.assertEqual(connect["summary"], "The endpoint answered the discovery request sent first with an HTTP error status. "
                                             "No handshake was tried: this run was told to speak the stateless generation only.")


class Robots(unittest.TestCase):
    """The owner's decision of 8 December 2026: what robots.txt keeps this tool from, no MCP server fetches for it."""

    def check(self, name, tools, routes, robots=None):
        from .test_mcp_profiles import Base as Shipped
        case = Shipped("check")
        self.addCleanup(case.doCleanups)
        if robots is not None:
            routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, robots)
        statuses = case.check(name, tools, routes)
        return case, statuses

    def ckan(self):
        from .test_mcp_profiles import ckan_tools
        tools = ckan_tools()
        tools[0].pop("seen")
        return tools

    def test_a_stock_ckan_is_not_asked_about_through_the_server(self):
        case, statuses = self.check("ckan-mcp-server", self.ckan(), fixtures.ckan_routes(BASE), b"User-agent: *\nDisallow: /api/\n")
        self.assertEqual(case.fake.calls(), [])
        self.assertEqual(case.findings["access.robots-api"]["status"], "fail")
        self.assertEqual((statuses["mcp.connect"], statuses["mcp.tools"], statuses["mcp.profile"]),
                         (("pass", None), ("pass", None), ("pass", None)))  # the server itself is still listed
        self.assertEqual(statuses["mcp.search"], ("not-tested", "robots-disallowed"))
        self.assertEqual(case.document["mcp"]["mode"], "list-only")

    def test_only_a_disallowed_api_request_withholds_the_origin(self):
        from .test_mcp_profiles import CKAN_CALLS, CKAN_TABLE
        # Pages disallowed, the API open: the walk is made.
        case, statuses = self.check("ckan-mcp-server", self.ckan(), fixtures.ckan_routes(BASE), b"User-agent: *\nDisallow: /dataset/\n")
        self.assertEqual(case.fake.calls(), CKAN_CALLS)
        self.assertEqual(statuses["mcp.search"], ("pass", None))
        # A group for this tool that opens the API, as an operator would write it.
        robots = b"User-agent: *\nDisallow: /api/\n\nUser-agent: opendata-agent-check\nAllow: /\n"
        case, statuses = self.check("ckan-mcp-server", self.ckan(), fixtures.ckan_routes(BASE), robots)
        self.assertEqual(case.fake.calls(), CKAN_CALLS)

    def test_a_profile_that_hands_no_origin_over_is_walked_as_before(self):
        from .test_mcp_profiles import DKAN_CALLS, dkan_tools
        # The DKAN server is told only identifiers; what it reads is its own installation.
        case, statuses = self.check("dkan_mcp_server", dkan_tools(), fixtures.dkan_routes(BASE),
                                    b"User-agent: *\nDisallow: /api/1/datastore/\n")
        self.assertEqual([name for name, _ in case.fake.calls()][:1], ["search_datasets"])
        self.assertEqual(statuses["mcp.search"], ("pass", None))


class DefaultGeneration(unittest.TestCase):
    """The shipped profiles' expected tables in the default setting, against an older server and a newer one."""

    def check(self, name, tools, routes, **switches):
        from opendata_agent_check.results import Results
        from opendata_agent_check.run import Options, Run
        from .mcp_fake import McpFake
        from .test_mcp_walk import SAMPLE
        fake = McpFake(tools=tools, **switches)
        portal = Portal(routes=routes)
        self.addCleanup(portal.close)
        portal.routes["/mcp"] = fake.route
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_generation="auto", mcp_profile=Profile.load(shipped(name)))
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        document = results.document()
        return fake, {f["id"]: (f["status"], f["reason"]) for f in document["findings"] if f["layer"] == 5}, document

    def test_both_shipped_profiles_in_both_generations(self):
        from . import test_mcp_profiles as shipped_tests
        for name, tools, routes, table, calls in (
                ("dkan_mcp_server", shipped_tests.dkan_tools, fixtures.dkan_routes, shipped_tests.DKAN_TABLE, shipped_tests.DKAN_CALLS),
                ("ckan-mcp-server", shipped_tests.ckan_tools, fixtures.ckan_routes, shipped_tests.CKAN_TABLE, shipped_tests.CKAN_CALLS)):
            for switches, generation in (({}, "handshake"), ({"generation": "modern"}, "stateless")):
                with self.subTest(profile=name, generation=generation):
                    made = tools()
                    made[0].pop("seen", None)
                    fake, statuses, document = self.check(name, made, routes(BASE), **switches)
                    self.assertEqual(statuses, table)
                    self.assertEqual(fake.calls(), calls)
                    self.assertEqual(document["mcp"]["client"]["generation"], generation)
                    self.assertEqual(fake.methods()[0], "server/discover")

if __name__ == "__main__":
    unittest.main()
