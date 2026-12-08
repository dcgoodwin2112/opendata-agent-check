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
        self.assertEqual(refusal.exception.reason, "portal-not-requested")


class Compared(unittest.TestCase):
    def test_another_setting_is_a_difference_in_what_was_checked(self):
        endpoint = {"origin": BASE, "id": "a", "query": False}
        forced = {"mcp": {"endpoint": endpoint, "client": {"generation": None, "asked_generation": "stateless", "protocol_version": None}}}
        auto = {"mcp": {"endpoint": endpoint, "client": {"generation": "handshake", "asked_generation": "auto", "protocol_version": "2025-11-25"}}}
        self.assertEqual(compare._mcp_difference(forced, auto), "the runs were told to speak different generations of the MCP protocol")
        self.assertIsNone(compare._mcp_difference(auto, json.loads(json.dumps(auto))))


if __name__ == "__main__":
    unittest.main()
