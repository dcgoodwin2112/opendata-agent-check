"""Phase 2, stage 2: list-only mode and the static findings (C3, C10, C16, C17)."""

import json
import unittest

from opendata_agent_check import compare
from opendata_agent_check.checks import mcp as static
from opendata_agent_check.netpolicy import UrlError
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake
from .support import PUBLIC_IP, ROBOTS_NONE, SECOND_IP, Portal, Wiring, make_fetcher, page
from .test_mcp_client import INIT, ok, server

BASE = "https://portal.test"
ENDPOINT = BASE + "/mcp"
READ = {"readOnlyHint": True}
PER_TOOL = ("mcp.descriptions", "mcp.input-schemas", "mcp.annotations", "mcp.write-tools")
ALL = ("mcp.connect", "mcp.tools") + PER_TOOL + ("mcp.robots",)


def tool(name="get_thing", **changes):
    made = {"name": name, "description": "Gets a thing.", "annotations": dict(READ),
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}
    made.update(changes)
    return {key: value for key, value in made.items() if value is not None}


class Base(unittest.TestCase):
    def run_check(self, tools=None, mcp_route=None, routes=None, endpoint=ENDPOINT, hide=False, wiring=None, **switches):
        self.fake = McpFake(tools=tools, **switches)
        served = {"/": page(), "/robots.txt": ROBOTS_NONE, "/mcp": mcp_route or self.fake.route}
        served.update(routes or {})
        self.portal = Portal(routes=served)
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal, wiring, mcp_endpoint=endpoint, mcp_hide_path=hide)
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {finding["id"]: finding for finding in self.document["findings"]}
        return self.findings

    def status(self, finding_id):
        finding = self.findings[finding_id]
        return finding["status"], finding["reason"]

    def items(self, finding_id):
        return {item["key"]: item["status"] for item in self.findings[finding_id]["items"]}

    def posts(self):
        return [hit for hit in self.portal.hits if hit[0] == "POST"]

    def written(self):
        return json.dumps(self.document) + self.results.report(self.document) + self.fetcher.log.dumps()


class ListOnly(Base):
    def test_the_fake_server_is_listed_and_nothing_is_called(self):
        findings = self.run_check(session=True)
        self.assertEqual([self.status(name) for name in ALL],
                         [("pass", None)] * 5 + [("fail", None), ("pass", None)])
        self.assertEqual(self.items("mcp.write-tools")["delete_dataset"], "fail")
        self.assertEqual(sum(1 for value in self.items("mcp.write-tools").values() if value == "fail"), 1)
        # C3: whatever the server lists, and however it annotates it.
        self.assertEqual(self.fake.calls(), [])
        self.assertEqual([m.get("method") for m in self.fake.received], ["initialize", "notifications/initialized", "tools/list"])
        evidence = findings["mcp.connect"]["evidence"]
        self.assertEqual((evidence["state"], evidence["protocol_version"], evidence["answered_as"], evidence["session_issued"],
                          evidence["teardown"], evidence["transport"]), ("ready", "2025-11-25", "json", True, "ended", "streamable-http"))
        self.assertEqual(findings["mcp.connect"]["requests"], [entry["seq"] for entry in self.fetcher.log.entries
                                                               if entry["purpose"] in ("mcp:initialize", "mcp:notifications/initialized")])
        tools = findings["mcp.tools"]["evidence"]
        self.assertEqual((tools["count"], tools["complete"], tools["malformed"]), (7, True, 0))
        self.assertEqual(tools["approx_tokens"], len(json.dumps(
            [{k: v for k, v in t.items() if k != "handler"} for t in self.fake.tools], separators=(",", ":"))) // 4)
        mcp = self.document["mcp"]
        self.assertEqual((mcp["mode"], mcp["profile"], mcp["teardown"], mcp["client"]["status"], mcp["tools"]["count"]),
                         ("list-only", None, "ended", "ready", 7))
        self.assertEqual(mcp["endpoint"], {"origin": BASE, "path": "/mcp", "path_hidden": False, "query": False,
                                           "id": mcp["endpoint"]["id"]})
        self.assertEqual((mcp["transport"]["requests"], mcp["limits"]["max_requests"]), (4, 80))
        self.assertNotIn("endpoint", mcp["transport"])
        self.assertTrue(all(finding["layer"] == 5 for name, finding in findings.items() if name.startswith("mcp.")))

    def test_an_answer_as_an_event_stream(self):
        findings = self.run_check(sse=True)
        self.assertEqual((self.status("mcp.connect"), findings["mcp.connect"]["evidence"]["answered_as"]), (("pass", None), "sse"))
        self.assertEqual(findings["mcp.connect"]["evidence"]["teardown"], None)

    def test_without_the_option_there_is_no_mcp_section_and_no_finding(self):
        portal = Portal(routes={"/": page(), "/robots.txt": ROBOTS_NONE})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal)
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/").run()
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertIsNone(document["mcp"])
        self.assertFalse([f for f in document["findings"] if f["id"].startswith("mcp.")])
        self.assertNotIn("MCP", results.report(document))

    def test_it_runs_with_no_platform_and_with_no_sample(self):
        # C17. A plain page: no platform.
        self.run_check()
        self.assertEqual((self.status("api.platform")[0], self.status("mcp.connect"), self.status("mcp.tools")),
                         ("fail", ("pass", None), ("pass", None)))
        self.assertEqual(self.status("api.datastore"), ("not-tested", "no-platform"))
        # A CKAN portal with no dataset: nothing to sample.
        self.run_check(routes=fixtures.ckan_routes(BASE, datasets=[]))
        self.assertEqual((self.document["platform"]["name"], self.status("api.datastore")[0], self.status("mcp.connect"),
                          self.status("mcp.descriptions")), ("ckan", "not-tested", ("pass", None), ("pass", None)))
        self.assertFalse(any(dataset["found"] for dataset in self.document["sample"]["datasets"]))


class Connect(Base):
    def unready(self):
        return [self.status(name) for name in ("mcp.tools",) + PER_TOOL]

    def test_authentication_required(self):
        self.run_check(status=(401, {"WWW-Authenticate": "Bearer"}))
        self.assertEqual(self.status("mcp.connect"), ("refused", "auth-required"))
        self.assertEqual(self.unready(), [("not-tested", "mcp-not-ready")] * 5)
        self.assertEqual((len(self.posts()), self.document["run"]["complete"]), (1, False))
        self.assertEqual(self.status("mcp.robots"), ("pass", None))

    def test_a_refusal_on_the_endpoint(self):
        self.run_check(status=(429, {}))
        self.assertEqual((self.status("mcp.connect"), len(self.posts())), (("refused", None), 1))
        self.assertEqual(self.document["origins"][BASE]["stopped"], "refused-earlier")

    def test_a_refusal_after_an_unreadable_robots_file_is_the_endpoints_own(self):
        self.run_check(routes={"/robots.txt": page(status=500)}, status=(429, {}))
        self.assertEqual((self.status("mcp.connect"), len(self.posts())), (("refused", None), 1))

    def test_a_refusal_met_on_the_portal_first(self):
        # C16: nothing is sent to the endpoint, not even a teardown.
        self.run_check(routes={"/": page(status=429)})
        self.assertEqual((self.status("mcp.connect"), self.posts(), self.fake.received), (("not-tested", "refused-earlier"), [], []))
        self.assertEqual(self.unready(), [("not-tested", "mcp-not-ready")] * 5)

    def test_a_revision_this_tool_does_not_speak(self):
        findings = self.run_check(version="2026-07-28")
        self.assertEqual((self.status("mcp.connect"), findings["mcp.connect"]["evidence"]["offered_version"]),
                         (("fail", None), "2026-07-28"))
        findings = self.run_check(version="9999-01-01-private")
        self.assertEqual(findings["mcp.connect"]["evidence"]["offered_version"], "other")
        self.assertNotIn("9999-01-01", self.written())

    def test_each_failed_handshake_has_its_own_words(self):
        cases = {
            "rpc-error": lambda m: (200, {}, {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32603, "message": "x"}}),
            "http-status": lambda m: (500, {}, b""),
            "protocol-error": lambda m: (200, {"Content-Type": "application/json"}, b"[]"),
            "redirect-refused": lambda m: (302, {"Location": "/elsewhere"}, b""),
        }
        summaries = set()
        for state, answer in cases.items():
            with self.subTest(state=state):
                findings = self.run_check(mcp_route=server(initialize=answer))
                self.assertEqual((self.status("mcp.connect"), findings["mcp.connect"]["evidence"]["state"]), (("fail", None), state))
                summaries.add(findings["mcp.connect"]["summary"])
        self.assertEqual(len(summaries), 4)

    def test_an_address_this_tool_does_not_connect_to(self):
        wiring = Wiring(names={"internal.test": ["10.0.0.5"]})
        self.run_check(endpoint="https://internal.test/mcp", wiring=wiring)
        self.assertEqual((self.status("mcp.connect"), self.posts()), (("not-tested", "blocked"), []))
        self.assertEqual(self.status("mcp.robots"), ("not-tested", "off-origin"))

    def test_the_handshake_is_judged_apart_from_the_listing(self):
        findings = self.run_check(mcp_route=server(list=lambda m: (500, {}, b"")))
        self.assertEqual((self.status("mcp.connect"), findings["mcp.connect"]["evidence"]["state"]), (("pass", None), "ready"))
        self.assertEqual(self.status("mcp.tools"), ("fail", None))
        self.assertEqual(self.document["mcp"]["client"]["status"], "ready")
        self.assertEqual(findings["mcp.tools"]["requests"], [entry["seq"] for entry in self.fetcher.log.entries
                                                             if entry["purpose"] == "mcp:tools/list"])
        self.assertEqual([self.status(name) for name in PER_TOOL], [("fail", None)] * 4)


class Tools(Base):
    def test_no_tools_capability_and_an_empty_list(self):
        bare = dict(INIT, capabilities={})
        self.run_check(mcp_route=server(initialize=lambda m: (200, {}, ok(m, bare))))
        self.assertEqual(self.status("mcp.tools"), ("fail", None))
        self.assertIn("tools capability", self.findings["mcp.tools"]["summary"])
        self.assertEqual([self.status(name) for name in PER_TOOL], [("not-applicable", None)] * 4)
        self.assertEqual(len(self.posts()), 2)
        self.run_check(tools=[])
        self.assertEqual(self.status("mcp.tools"), ("fail", None))
        self.assertIn("lists no tool", self.findings["mcp.tools"]["summary"])
        self.assertEqual([self.status(name) for name in PER_TOOL], [("not-applicable", None)] * 4)
        self.assertEqual({self.findings[name]["summary"] for name in PER_TOOL}, {"Nothing to judge: the server lists no tool."})

    def test_descriptions(self):
        self.run_check(tools=[tool("a"), tool("b", description=None), tool("c", description="  "), tool("d", description=5)])
        self.assertEqual((self.status("mcp.descriptions"), self.items("mcp.descriptions")),
                         (("fail", None), {"a": "pass", "b": "fail", "c": "fail", "d": "fail"}))
        self.assertIn("1 of 4", self.findings["mcp.descriptions"]["summary"])

    def test_input_schema_shapes(self):
        good = [{"type": "object"}, {"type": "object", "properties": {"x": True, "y": {}}, "required": ["z"]}]
        bad = [None, "x", {"type": "string"}, {"properties": {}}, {"type": "object", "properties": []},
               {"type": "object", "properties": {"x": "string"}}, {"type": "object", "required": "id"},
               {"type": "object", "required": [1]}]
        tools = [tool(f"good{n}", inputSchema=schema) for n, schema in enumerate(good)]
        tools += [tool(f"bad{n}", inputSchema=schema) for n, schema in enumerate(bad)]
        self.run_check(tools=tools)
        items = self.items("mcp.input-schemas")
        self.assertEqual({key: value for key, value in items.items() if key.startswith("good")}, {"good0": "pass", "good1": "pass"})
        self.assertEqual([items[f"bad{n}"] for n in range(len(bad))], ["fail"] * len(bad))
        self.assertIn("not validated further", self.findings["mcp.input-schemas"]["summary"])

    def test_annotations(self):
        self.run_check(tools=[tool("a"), tool("b", annotations=None), tool("c", annotations={}), tool("d", annotations={"readOnlyHint": "yes"}),
                              tool("e", annotations={"openWorldHint": False}), tool("f", annotations=[True])])
        self.assertEqual(self.items("mcp.annotations"), {"a": "pass", "b": "fail", "c": "fail", "d": "fail", "e": "pass", "f": "fail"})
        self.assertIn("grants nothing", self.findings["mcp.annotations"]["summary"])

    def test_tools_that_look_like_they_write(self):
        tools = [tool("get_updated"), tool("list_additions"), tool("dataset_delete"), tool("createDataset"), tool("ckan.package.patch"),
                 tool("quiet", annotations={"readOnlyHint": False}), tool("loud", annotations={"readOnlyHint": True, "destructiveHint": True}),
                 tool("plain", annotations={"destructiveHint": False}), tool("ADD-row")]
        self.run_check(tools=tools)
        self.assertEqual(self.items("mcp.write-tools"), {
            "get_updated": "pass", "list_additions": "pass", "dataset_delete": "fail", "createDataset": "fail",
            "ckan.package.patch": "fail", "quiet": "fail", "loud": "fail", "plain": "pass", "ADD-row": "fail"})
        finding = self.findings["mcp.write-tools"]
        self.assertEqual(self.status("mcp.write-tools"), ("fail", None))
        self.assertIn("6 of 9", finding["summary"])
        self.assertIn("no Authorization header", finding["summary"])
        self.assertIn("None was called", finding["summary"])
        details = {item["key"]: item["detail"] for item in finding["items"]}
        self.assertEqual((details["quiet"], details["loud"], details["createDataset"]),
                         ("annotated as not read-only", "annotated as destructive", "its name holds a write verb"))
        self.run_check(tools=[tool("get_a"), tool("get_b")])
        self.assertEqual(self.status("mcp.write-tools"), ("pass", None))
        # A read verb first: the write word names what is read (seen on a real dkan_mcp_server).
        self.run_check(tools=[tool("get_import_status"), tool("listUploadJobs"), tool("check-delete-queue"), tool("import_status_get"),
                              tool("get_and_delete", annotations={"readOnlyHint": False}), tool("_delete")])
        self.assertEqual(self.items("mcp.write-tools"), {"get_import_status": "pass", "listUploadJobs": "pass", "check-delete-queue": "pass",
                                                         "import_status_get": "fail", "get_and_delete": "fail", "_delete": "fail"})

    def test_names_that_are_not_written_and_tools_that_are_not_tools(self):
        hostile = ["[click](http://evil.test)", "line\nbreak", "x" * 5000, "", "spaced name", 7, None]
        tools = [tool("first")] + [tool(name) for name in hostile] + ["planted-entry", tool("first"), tool("last")]
        self.run_check(mcp_route=server(list=lambda m: (200, {}, ok(m, {"tools": tools}))))
        keys = [item["key"] for item in self.findings["mcp.tools"]["items"]]
        self.assertEqual(keys, ["first"] + [f"tool#{n} (unmatched)" for n in range(2, 11)] + ["last"])
        self.assertEqual((self.status("mcp.tools"), self.findings["mcp.tools"]["evidence"]["malformed"]), (("fail", None), 9))
        self.assertIn("9 of the 11", self.findings["mcp.tools"]["summary"])
        self.assertEqual(list(self.items("mcp.tools").values()), ["pass"] + ["fail"] * 9 + ["pass"])
        details = {item["key"]: item["detail"] for item in self.findings["mcp.tools"]["items"]}
        self.assertIn("not a JSON object", details["tool#9 (unmatched)"])
        self.assertIn("repeats", details["tool#10 (unmatched)"])
        self.assertIn("letters, digits", details["tool#2 (unmatched)"])
        # The tool that is not an object fails every per-tool check; the badly named ones are still judged.
        for name in PER_TOOL:
            self.assertEqual(self.items(name)["tool#9 (unmatched)"], "fail", name)
        self.assertEqual(self.items("mcp.descriptions")["tool#2 (unmatched)"], "pass")
        written = self.written()
        for text in ("evil.test", "click", "xxxxxxxxxxxx", "spaced name", "planted-entry", "line"):
            self.assertNotIn(text, written)

    def test_nothing_of_a_tool_but_its_name_is_written(self):
        planted = tool("named", description="DESCSECRET-1 text", title="TITLESECRET-1",
                       inputSchema={"type": "object", "properties": {"PROPSECRET-1": {"type": "string", "description": "DEEPSECRET-1"}}},
                       outputSchema={"type": "object", "title": "OUTSECRET-1"})
        info = dict(INIT, serverInfo={"name": "INFOSECRET-1", "version": "1"}, instructions="INSTRSECRET-1")
        route = server(initialize=lambda m: (200, {}, ok(m, info)), list=lambda m: (200, {}, ok(m, {"tools": [planted]})))
        self.run_check(mcp_route=route)
        self.assertEqual(self.status("mcp.tools"), ("pass", None))
        self.assertEqual(self.findings["mcp.tools"]["evidence"]["with_output_schema"], 1)
        self.assertEqual(self.findings["mcp.connect"]["evidence"]["instructions_length"], len("INSTRSECRET-1"))
        self.assertNotIn("SECRET-1", self.written())

    def test_a_session_id_that_is_a_tool_name_or_one_of_this_tools_words(self):
        for session in ("mcp.connect", "named", "pass"):
            with self.subTest(session=session):
                route = server(initialize=lambda m: (200, {"Mcp-Session-Id": session}, ok(m, INIT)),
                               list=lambda m: (200, {}, ok(m, {"tools": [tool("named"), tool("other")]})))
                self.run_check(mcp_route=route)
                self.assertEqual([self.status(name) for name in ALL], [("pass", None)] * 7)
                # A name that is the session id is not written, and cannot be matched across runs.
                expected = ["tool#1 (unmatched)", "other"] if session == "named" else ["named", "other"]
                self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]], expected)

    def test_a_list_cut_by_a_limit_of_this_tool(self):
        self.run_check(tools=[tool(f"t{n}") for n in range(12)], page_size=1)
        self.assertEqual(self.status("mcp.tools"), ("not-tested", "budget"))
        evidence = self.findings["mcp.tools"]["evidence"]
        self.assertEqual((evidence["count"], evidence["complete"], evidence["incomplete_reason"]), (10, False, "page-limit"))
        self.assertEqual(self.status("mcp.descriptions"), ("pass", None))
        self.assertIn("1 more could not be tested", self.findings["mcp.descriptions"]["summary"])
        self.assertEqual(self.items("mcp.descriptions")["the rest of the list"], "not-tested")
        self.assertFalse(self.document["run"]["complete"])
        # A failure among the ones received is still a failure.
        self.run_check(tools=[tool("t0", description=None)] + [tool(f"t{n}") for n in range(1, 12)], page_size=1)
        self.assertEqual(self.status("mcp.descriptions"), ("fail", None))
        self.run_check(tools=[tool("bad name")] + [tool(f"t{n}") for n in range(1, 12)], page_size=1)
        self.assertEqual(self.status("mcp.tools"), ("fail", None))

    def test_a_list_the_server_breaks_off(self):
        pages = iter([(200, {}, {"tools": [tool("only")], "nextCursor": "n"}), (500, {}, b"")])

        def answer(message):
            status, headers, payload = next(pages)
            return status, headers, ok(message, payload) if isinstance(payload, dict) else payload

        self.run_check(mcp_route=server(list=answer))
        self.assertEqual(self.status("mcp.tools"), ("fail", None))
        self.assertIn("broke off after 1 tools (http-status)", self.findings["mcp.tools"]["summary"])
        self.assertEqual(self.status("mcp.annotations"), ("fail", None))
        # Nothing received at all, for a transport reason: nothing is judged.
        self.run_check(mcp_route=server(list=lambda m: (200, {"Retry-After": "5"}, ok(m, {"tools": [tool("a")]}))))
        self.assertEqual((self.status("mcp.connect"), self.status("mcp.tools")), (("pass", None), ("refused", None)))
        self.assertEqual([self.status(name) for name in PER_TOOL], [("refused", None)] * 4)

    def test_failures_are_kept_when_there_are_more_tools_than_rows(self):
        tools = [tool(f"t{n}") for n in range(70)] + [tool("last", description=None)]
        self.run_check(tools=tools)
        finding = self.findings["mcp.descriptions"]
        self.assertEqual((finding["status"], len(finding["items"]), finding["items_omitted"], finding["items"][0]["key"]),
                         ("fail", 60, 11, "last"))
        report = self.results.report(self.document)
        self.assertIn("| `last` | fail | `no description` |", report)
        self.assertNotIn("are not listed", report)  # the 11 left out passed: nothing under this heading is missing

    def test_a_single_failing_tool_is_named_in_the_report(self):
        self.run_check(tools=[tool("only", description=None)])
        self.assertIn("| `only` | fail | `no description` |", self.results.report(self.document))

    def test_the_weight_of_definitions_that_cannot_be_written(self):
        loop = []
        loop.append(loop)
        self.assertEqual((static._weight(loop), static._weight([{"a": float("nan")}]), static._weight([{"a": "é"}])), (None, None, 3))


class Robots(Base):
    def test_a_disallowed_endpoint_is_reported_and_still_listed(self):
        robots = page(b"User-agent: *\nDisallow: /mcp\n", content_type="text/plain")
        self.run_check(routes={"/robots.txt": robots})
        self.assertEqual((self.status("mcp.robots"), self.status("mcp.connect")), (("fail", None), ("pass", None)))
        self.assertIn("would not use the server", self.findings["mcp.robots"]["summary"])
        # Judged whatever the handshake came to.
        self.run_check(routes={"/robots.txt": robots}, status=(401, {"WWW-Authenticate": "Bearer"}))
        self.assertEqual((self.status("mcp.robots"), self.status("mcp.connect")), (("fail", None), ("refused", "auth-required")))

    def test_a_rule_that_turns_on_the_query(self):
        robots = page(b"User-agent: *\nDisallow: /mcp?tenant=\n", content_type="text/plain")
        self.run_check(routes={"/robots.txt": robots}, endpoint=ENDPOINT + "?tenant=alpha1")
        self.assertEqual(self.status("mcp.robots"), ("fail", None))
        self.run_check(routes={"/robots.txt": robots})
        self.assertEqual(self.status("mcp.robots"), ("pass", None))

    def test_an_unread_robots_file(self):
        self.run_check(routes={"/robots.txt": page(status=500)})
        self.assertEqual(self.status("mcp.robots"), ("not-tested", "robots-unreachable"))
        self.assertEqual(self.status("mcp.connect"), ("pass", None))

    def test_another_origins_robots_file_is_not_fetched(self):
        other = Portal(routes={})
        self.addCleanup(other.close)
        self.fake = McpFake()
        other.routes["/mcp"] = self.fake.route
        wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        self.run_check(endpoint="https://second.test/mcp", wiring=wiring, mcp_route=page(status=404))
        self.assertEqual((self.status("mcp.robots"), self.status("mcp.connect")), (("not-tested", "off-origin"), ("pass", None)))
        self.assertEqual([hit[:2] for hit in other.hits if hit[0] != "POST"], [])
        self.assertEqual(self.document["mcp"]["endpoint"]["origin"], "https://second.test")
        elsewhere = self.document["mcp"]["endpoint"]["id"]
        self.run_check()
        self.assertNotEqual(self.document["mcp"]["endpoint"]["id"], elsewhere)


class Endpoint(Base):
    def test_the_query_is_never_written_and_tells_endpoints_apart(self):
        self.run_check(endpoint=ENDPOINT + "?k=Tenant-Key-31337&t=7")
        first = self.document["mcp"]["endpoint"]
        self.assertEqual((first["path"], first["query"]), ("/mcp", True))
        written = self.written()
        self.assertNotIn("Tenant-Key", written)
        self.assertNotIn("t=7", written)
        self.assertIn("A query string was sent with it and is not shown.", self.results.report(self.document))
        self.run_check(endpoint=BASE + "/mcp?k=Tenant-Key-31337&t=7", routes={"/other": McpFake().route})
        self.assertEqual(self.document["mcp"]["endpoint"]["id"], first["id"])
        self.assertRegex(first["id"], r"\A[0-9a-f]{16}\Z")

    def test_a_hidden_path_is_in_no_output(self):
        route = McpFake().route
        link = page(b'<html><a href="/hooks/PathToken-Zq81/mcp">x</a></html>', Link="</hooks/PathToken-Zq81/mcp>; rel=x")
        self.run_check(endpoint=BASE + "/hooks/PathToken-Zq81/mcp", hide=True,
                       routes={"/hooks/PathToken-Zq81/mcp": route, "/": link, "/old": (302, {"Location": "/hooks/PathToken-Zq81/mcp"}, b""),
                               "/older": (302, {"Location": "/v1/PathToken-Zq81"}, b"")})
        self.fetcher.fetch(BASE + "/old", purpose="x")
        self.fetcher.fetch(BASE + "/older", purpose="x")  # the token alone, in another path
        self.assertEqual(self.status("mcp.connect"), ("pass", None))
        endpoint = self.document["mcp"]["endpoint"]
        self.assertEqual((endpoint["path"], endpoint["path_hidden"]), (None, True))
        self.assertNotIn("PathToken", self.written())
        self.assertIn("(path not shown, as asked)", self.results.report(self.document))
        # Shown unless asked otherwise.
        self.run_check(endpoint=BASE + "/hooks/PathToken-Zq81/mcp", routes={"/hooks/PathToken-Zq81/mcp": route})
        self.assertEqual(self.document["mcp"]["endpoint"]["path"], "/hooks/PathToken-Zq81/mcp")
        self.assertNotIn("PathToken", self.fetcher.log.dumps())

    def test_the_portals_own_address_is_not_an_endpoint(self):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        for target, endpoint in ((BASE + "/mcp", ENDPOINT), (BASE + "/mcp?a=1", ENDPOINT + "?key=SecretSecret9"), (BASE, BASE + "/")):
            with self.subTest(target=target):
                with self.assertRaises(UrlError):
                    make_fetcher(portal, url=target, mcp_endpoint=endpoint)
        make_fetcher(portal, url=BASE + "/", mcp_endpoint=ENDPOINT)
        self.assertEqual(portal.hits, [])

    def test_the_report_states_the_limit(self):
        self.run_check()
        report = self.results.report(self.document)
        for text in ("### 5. MCP server", "MCP endpoint: `https://portal.test/mcp`.", "**no tool was called**",
                     "**What the MCP server does behind its interface was not observed:**", "trusted for nothing",
                     "3 MCP requests of at most 80; no `Authorization` header was sent", "and what an MCP server lists (layer 5)"):
            self.assertIn(text, report)


class StageReview(Base):
    """Cases the stage review raised."""

    def test_a_short_hidden_path_code_is_not_written_as_a_tool_name(self):
        route = server(list=lambda m: (200, {}, ok(m, {"tools": [tool("k7"), tool("hooks"), tool("mcp"), tool("fine")]})))
        self.run_check(endpoint=BASE + "/hooks/k7/mcp", hide=True, routes={"/hooks/k7/mcp": route})
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]],
                         ["tool#1 (unmatched)", "tool#2 (unmatched)", "tool#3 (unmatched)", "fine"])
        self.assertEqual(self.status("mcp.tools"), ("pass", None))
        # Shown, the path is the operator's to show: its words are ordinary names.
        self.run_check(endpoint=BASE + "/hooks/k7/mcp", routes={"/hooks/k7/mcp": route})
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]], ["k7", "hooks", "mcp", "fine"])

    def test_a_piece_of_the_endpoints_address_inside_a_tool_name_is_not_written(self):
        names = ["get_k7_data", "tool-x9", "flag", "q", "list_things"]
        route = server(list=lambda m: (200, {}, ok(m, {"tools": [tool(name) for name in names]})))
        # A short query value, a query token with no value, and a hidden path segment.
        self.run_check(endpoint=BASE + "/hooks/k7/mcp?code=x9&flag&t=", hide=True, routes={"/hooks/k7/mcp": route})
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]],
                         ["tool#1 (unmatched)", "tool#2 (unmatched)", "tool#3 (unmatched)", "q", "list_things"])
        self.assertEqual(self.status("mcp.tools"), ("pass", None))
        self.run_check(endpoint=BASE + "/hooks/k7/mcp", routes={"/hooks/k7/mcp": route})
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]], names)

    def test_a_change_in_a_list_longer_than_the_rows_kept_is_still_a_change(self):
        tools = [tool(f"t{n}") for n in range(61)]
        self.run_check(tools=tools)
        before = self.document
        self.run_check(tools=tools[:60] + [tool("t60", description=None)])
        result = compare.compare(before, self.document)
        self.assertEqual([(entry["id"], entry["before"], entry["after"]) for entry in result["changed"]],
                         [("mcp.descriptions", "pass", "fail")])
        self.assertEqual([entry["id"] for entry in result["coverage"] if entry["id"].startswith("mcp.")], [])

    def test_a_redirect_that_spells_the_hidden_path_with_escapes(self):
        path = "/hooks/PathToken-Zq81/mcp"
        self.run_check(endpoint=BASE + path, hide=True, routes={
            path: McpFake().route, "/enc": (302, {"Location": "/hooks/%50athToken-Zq81/mcp"}, b""),
            "/enc2": (302, {"Location": "/v2/Path%54oken%2DZq81"}, b"")})
        self.fetcher.fetch(BASE + "/enc", purpose="x")
        self.fetcher.fetch(BASE + "/enc2", purpose="x")
        written = self.written()
        for piece in ("athToken", "oken-Zq81", "Zq81"):
            self.assertNotIn(piece, written)
        self.assertEqual(len([hit for hit in self.portal.hits if hit[0] == "GET" and "Zq81" in hit[1]]), 2)

    def test_a_redirect_to_the_endpoint_does_not_show_its_query(self):
        self.run_check(endpoint=ENDPOINT + "?limit=63874&Bare-Token-77", routes={
            "/r1": (302, {"Location": "/mcp?limit=63874"}, b""), "/r2": (302, {"Location": BASE + "/mcp?limit=63874&Bare-Token-77"}, b""),
            "/r3": (302, {"Location": "/x/Bare-Token-77"}, b""), "/r4": (302, {"Location": "/%6Dcp?limit=63874"}, b""),
            "/other": (302, {"Location": "/elsewhere?limit=5"}, b"")})
        for name in ("/r1", "/r2", "/r3", "/r4", "/other"):
            self.fetcher.fetch(BASE + name, purpose="x")
        written = self.written()
        self.assertNotIn("63874", written)
        self.assertNotIn("Bare-Token", written)
        # Another address keeps its ordinary query.
        self.assertIn("/elsewhere?limit=5", written)

    def test_a_pass_over_an_incomplete_list_is_not_a_change(self):
        tools = [tool(f"t{n}") for n in range(61)] + [tool("delete_all")]
        self.run_check(mcp_route=server(list=lambda m: (200, {}, ok(m, {"tools": tools}))))
        before = self.document
        self.assertEqual(self.status("mcp.write-tools"), ("fail", None))
        pages = iter([{"tools": tools[:61], "nextCursor": "c"}] + [{"tools": [], "nextCursor": f"c{n}"} for n in range(20)])
        self.run_check(mcp_route=server(list=lambda m: (200, {}, ok(m, next(pages)))))
        self.assertEqual((self.status("mcp.write-tools"), self.document["mcp"]["tools"]["complete"]), (("pass", None), False))
        result = compare.compare(before, self.document)
        self.assertEqual([entry["id"] for entry in result["changed"] if entry["id"].startswith("mcp.")], [])
        self.assertEqual([entry["why"] for entry in result["coverage"] if entry["id"] == "mcp.write-tools"],
                         ["an MCP tool list was not read to its end"])

    def test_an_escaped_secret_does_not_move_the_parts_of_a_url(self):
        redactor = self.run_check(endpoint=ENDPOINT + "?k=Tenant-Key-31337") and self.fetcher.redactor
        shown = redactor.url("https://user:pa%2Fss-WORD9@portal.test/a/%54enant-Key-31337/b?x=1")
        self.assertEqual(shown, "https://portal.test/a/REDACTED/b?x=REDACTED")
        self.assertNotIn("WORD9", redactor.headers({"location": "https://u:pa%2Fss-WORD9@portal.test/%54enant-Key-31337"})["location"])
        self.assertEqual(redactor.text("see %54enant%2DKey-31337 and 100%"), "see REDACTED and 100%")
        self.assertEqual(redactor.text("see Tenant%2dKey%2d31337"), "see REDACTED")

    def test_a_redirect_to_an_endpoint_at_the_root_does_not_show_its_query(self):
        portal = Portal(routes={"/go": (302, {"Location": "https://second.test?limit=63874"}, b""), "/robots.txt": ROBOTS_NONE})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, url=BASE + "/start", mcp_endpoint="https://second.test/?limit=63874")
        fetcher.fetch(BASE + "/go", purpose="x")
        self.assertNotIn("63874", fetcher.log.dumps())
        self.assertEqual(fetcher.redactor.url("https://second.test?limit=63874"), "https://second.test?REDACTED")

    def test_a_tool_added_to_a_complete_list_is_a_change(self):
        self.run_check(tools=[tool("get_a")])
        before = self.document
        self.run_check(tools=[tool("get_a"), tool("delete_a")])
        result = compare.compare(before, self.document)
        self.assertEqual([(entry["id"], entry["before"], entry["after"]) for entry in result["changed"]],
                         [("mcp.write-tools", "pass", "fail")])
        self.assertEqual([entry for entry in result["coverage"] if entry["id"].startswith("mcp.")], [])

    def test_findings_without_their_mcp_section_are_not_compared(self):
        self.run_check(tools=[tool("get_a")])
        before = dict(self.document, mcp=None)
        self.run_check(tools=[tool("get_a", description=None)])
        result = compare.compare(before, dict(self.document, mcp=None))
        self.assertEqual([entry["id"] for entry in result["changed"]], [])
        self.assertEqual([entry["why"] for entry in result["coverage"] if entry["id"] == "mcp.descriptions"],
                         ["a results file has MCP findings and no MCP section"])

    def test_an_entry_that_is_not_a_tool_is_not_counted_as_one_that_writes(self):
        self.run_check(mcp_route=server(list=lambda m: (200, {}, ok(m, {"tools": [None, tool("delete_a"), tool("get_a")]}))))
        self.assertIn("1 of 3 tools listed", self.findings["mcp.write-tools"]["summary"])
        self.assertIn("1 more entry is not a tool and was not judged", self.findings["mcp.write-tools"]["summary"])
        self.assertEqual(list(self.items("mcp.write-tools").values()), ["fail", "fail", "pass"])

    def test_a_hidden_path_that_holds_one_of_this_tools_words_still_writes_valid_results(self):
        path = "/server/2025-11-25/tools/Token-9f8e7d/mcp"
        self.run_check(endpoint=BASE + path, hide=True, routes={path: McpFake(session=True).route})
        self.assertEqual([self.status(name) for name in ALL[:5]], [("pass", None)] * 5)
        # The section's fixed words are kept; free evidence may lose a value that is also in the hidden path.
        self.assertEqual(self.document["mcp"]["client"]["protocol_version"], "2025-11-25")
        self.assertIn("The server completed the MCP handshake.", self.findings["mcp.connect"]["summary"])
        self.assertIn("listed tools have a description", self.findings["mcp.descriptions"]["summary"])
        self.assertNotIn("Token-9f8e7d", self.written())

    def test_the_endpoint_id_holds_nothing_of_the_query(self):
        self.run_check(endpoint=ENDPOINT + "?code=1234")
        first = self.document
        self.run_check(endpoint=ENDPOINT + "?code=9999", tools=[tool("a", description=None)])
        self.assertEqual(self.document["mcp"]["endpoint"]["id"], first["mcp"]["endpoint"]["id"])
        self.run_check()
        self.assertEqual(self.document["mcp"]["endpoint"]["id"], first["mcp"]["endpoint"]["id"])
        # So two runs whose endpoints had a query cannot be said to be of the same endpoint.
        self.run_check(endpoint=ENDPOINT + "?code=9999", tools=[tool("a", description=None)])
        result = compare.compare(first, self.document)
        self.assertIn("an MCP endpoint was given with a query string, which results do not record: the endpoints may differ", result["notes"])
        self.assertEqual([entry["id"] for entry in result["changed"] if entry["id"].startswith("mcp.")], [])
        self.assertIn("mcp.descriptions", [entry["id"] for entry in result["coverage"]])
        # One run with a query is enough: the other's endpoint may not be the same one.
        self.run_check(tools=[tool("a")])
        without = self.document
        self.run_check(endpoint=ENDPOINT + "?code=9999", tools=[tool("a", description=None)])
        result = compare.compare(without, self.document)
        self.assertEqual([entry["id"] for entry in result["changed"] if entry["id"].startswith("mcp.")], [])
        self.assertEqual([entry["why"] for entry in result["coverage"] if entry["id"] == "mcp.descriptions"],
                         ["an MCP endpoint was given with a query string, which results do not record: the endpoints may differ"])

    def test_the_mcp_section_holds_only_words_of_a_plain_shape(self):
        self.run_check()
        self.results.set_mcp(endpoint=self.fetcher.mcp_identity(), client={"status": "ready", "odd": "two words", "long": "x" * 65,
                                                                             "mark": "a|b", "n": 3, "f": 1.5, "b": True, "none": None, "list": [1]},
                             transport={"address": "2001:db8::1", "endpoint": "x"}, teardown="not ok", tools={}, limits={})
        section = self.results.document()["mcp"]
        self.assertEqual(section["client"], {"status": "ready", "odd": None, "long": None, "mark": None, "n": 3, "f": 1.5, "b": True,
                                             "none": None, "list": None})
        self.assertEqual((section["transport"], section["teardown"]), ({"address": "2001:db8::1"}, None))

    def test_a_run_is_not_complete_when_the_untested_row_is_beyond_the_row_cap(self):
        self.run_check(routes=fixtures.ckan_routes(BASE, datasets=fixtures.DATASETS[:3]))
        complete = self.document["run"]["complete"]
        tools = [tool(f"bad name {n}", description=None, inputSchema=None, annotations=None) for n in range(65)]
        pages = iter([{"tools": tools, "nextCursor": "more"}] + [{"tools": [], "nextCursor": f"c{n}"} for n in range(20)])
        self.run_check(routes=fixtures.ckan_routes(BASE, datasets=fixtures.DATASETS[:3]),
                       mcp_route=server(list=lambda m: (200, {}, ok(m, next(pages)))))
        self.assertEqual((self.status("mcp.descriptions"), self.findings["mcp.tools"]["evidence"]["incomplete_reason"]),
                         (("fail", None), "page-limit"))
        self.assertNotIn("not-tested", [item["status"] for item in self.findings["mcp.descriptions"]["items"]])
        self.assertEqual((complete, self.document["run"]["complete"]), (True, False))

    def test_the_report_says_what_was_read(self):
        self.run_check(endpoint=ENDPOINT + "?key=Tenant-Key-31337")
        report = self.results.report(self.document)
        self.assertIn("List-only: 7 tools were listed and **no tool was called**.", report)
        self.assertIn("no `Authorization` header was sent; the endpoint's own address may grant access", report)
        self.run_check(status=(401, {"WWW-Authenticate": "Bearer"}))
        report = self.results.report(self.document)
        self.assertIn("List-only: the tool list was not read (see `mcp.connect`) and **no tool was called**.", report)
        self.run_check(tools=[tool(f"t{n}") for n in range(12)], page_size=1)
        self.assertIn("List-only: 10 tools were listed, not the whole list, and **no tool was called**.", self.results.report(self.document))

    def test_a_null_schema_keyword_is_not_a_missing_one(self):
        self.run_check(tools=[tool("a", inputSchema={"type": "object", "properties": None}),
                              tool("b", inputSchema={"type": "object", "required": None}), tool("c", inputSchema={"type": "object"})])
        self.assertEqual(self.items("mcp.input-schemas"), {"a": "fail", "b": "fail", "c": "pass"})


class Compared(Base):
    """C18: another endpoint, or no MCP check at all, is coverage; the same endpoint is compared."""

    def pair(self, first, second):
        self.run_check(**first)
        before = self.document
        self.run_check(**second)
        result = compare.compare(before, self.document)
        ids = lambda entries: {entry["id"]: (entry["before"], entry["after"], entry.get("why")) for entry in entries}
        # The plain test portal has no platform, so both runs are incomplete: not what these tests are about.
        notes = [note for note in result["notes"] if "incomplete" not in note]
        return notes, ids(result["changed"]), ids(result["coverage"])

    def test_the_same_endpoint_with_a_change_on_the_server(self):
        notes, changed, coverage = self.pair({"tools": [tool("a"), tool("b")]}, {"tools": [tool("a"), tool("b", description=None)]})
        self.assertEqual((notes, coverage), ([], {}))
        self.assertEqual(changed, {"mcp.descriptions": ("pass", "fail", None)})

    def test_another_endpoint_is_a_difference_in_coverage(self):
        cases = {"path": {"endpoint": BASE + "/other/mcp", "routes": {"/other/mcp": McpFake(tools=[tool("a", description=None)]).route}},
                 "origin": {"endpoint": "https://second.test/mcp", "hide": True,
                            "wiring": Wiring(names={"second.test": [PUBLIC_IP]})}}
        for name, second in cases.items():
            with self.subTest(name=name):
                notes, changed, coverage = self.pair({"tools": [tool("a")]}, dict({"tools": [tool("a", description=None)]}, **second))
                self.assertEqual((notes, changed), (["the runs checked different MCP endpoints"], {}))
                self.assertEqual(coverage["mcp.descriptions"], ("pass", "fail", "the runs checked different MCP endpoints"))
                self.assertEqual({why for _, _, why in coverage.values()}, {"the runs checked different MCP endpoints"})

    def test_a_hidden_path_leaves_the_endpoint_unknown(self):
        why = "an MCP endpoint's path was kept out of the results: the endpoints are not known to be the same"
        for first, second in (({}, {"hide": True}), ({"hide": True}, {"hide": True})):
            with self.subTest(first=first):
                notes, changed, coverage = self.pair(dict({"tools": [tool("a")]}, **first),
                                                     dict({"tools": [tool("a", description=None)]}, **second))
                self.assertEqual((notes, changed), ([why], {}))
                self.assertEqual(coverage, {"mcp.descriptions": ("pass", "fail", why)})
        self.run_check(hide=True)
        self.assertEqual(self.document["mcp"]["endpoint"], {"origin": BASE, "path": None, "path_hidden": True, "query": False, "id": None})

    def test_a_run_without_an_mcp_check(self):
        self.run_check(tools=[tool("a")])
        with_mcp = self.document
        without = dict(with_mcp, mcp=None, findings=[f for f in with_mcp["findings"] if not f["id"].startswith("mcp.")])
        result = compare.compare(without, with_mcp)
        self.assertEqual(result["notes"][0], "only one run checked an MCP server")
        self.assertEqual(result["changed"], [])
        from opendata_agent_check.checks import mcpwalk
        from opendata_agent_check.checks import mcpconsistency
        self.assertEqual({entry["id"] for entry in result["coverage"]},
                         set(ALL) | {"mcp.profile"} | set(mcpwalk.FINDINGS) | set(mcpconsistency.FINDINGS))

    def test_rows_named_by_position_are_not_matched_across_runs(self):
        first = [tool("bad name", description=None), tool("b")]
        route = lambda tools: server(list=lambda m: (200, {}, ok(m, {"tools": tools})))
        # Reordered, nothing else: the same results, so nothing to report.
        notes, changed, coverage = self.pair({"mcp_route": route(first)}, {"mcp_route": route(first[::-1])})
        self.assertEqual((notes, changed, coverage), ([], {}, {}))
        # A row named by position that now passes: it cannot be said to be the same tool.
        second = [tool("b"), tool("bad name")]
        notes, changed, coverage = self.pair({"mcp_route": route(first)}, {"mcp_route": route(second)})
        self.assertEqual((notes, changed), ([], {}))
        self.assertEqual(coverage, {"mcp.descriptions": ("fail", "pass", "resources without identifiers cannot be matched across runs")})


if __name__ == "__main__":
    unittest.main()
