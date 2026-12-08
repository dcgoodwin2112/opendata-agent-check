"""Phase 2, stage 4: the behaviour walk (C2 tool calls and pages, C11)."""

import copy
import json
import unittest
from unittest import mock

from opendata_agent_check import compare, mcpbroker
from opendata_agent_check.checks import mcpwalk
from opendata_agent_check.mcpbroker import Profile, ProfileError, read_result
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake, _text
from .support import Portal, make_fetcher
from .test_mcp_client import INIT, events, ok, scripted

BASE = "https://portal.test"
BY_NAME = {dataset["name"]: dataset for dataset in fixtures.DATASETS}
AIR, BUDGET, TRANSIT = BY_NAME["air-quality"], BY_NAME["budget"], BY_NAME["transit"]
R1, R2 = AIR["resources"][0]["id"], BUDGET["resources"][0]["id"]
SAMPLE = [{"key": AIR["id"], "distributions": [R1]}, {"key": BUDGET["id"], "distributions": [R2]}]
NIL = "00000000-0000-0000-0000-000000000000"
STRING, INTEGER = {"type": "string"}, {"type": "integer", "minimum": 0}


def walk_tools(datasets=fixtures.DATASETS, **faults):
    """Five read tools over the portal fixture's datasets. `faults` switch on one misbehaviour each."""
    by_id = {d["id"]: d for d in datasets}
    tables = {r["id"]: r["table"] for d in datasets for r in d["resources"] if r.get("table")}

    def schema(properties, required):
        return {"type": "object", "properties": properties, "required": required}

    def missing(what):
        return _text({"ok": True, "results": [], "total_rows": 0, "rows": [], "columns": []}) if faults.get("probes_succeed") \
            else _text({"error": f"{what} not found PROBESECRET-1"}, error=True)

    def search(args):
        found = [{"id": d["id"], "title": d["title"]} for d in datasets if args["keyword"].lower() in json.dumps(d).lower()]
        return _text({"results": found, "total": len(found)})

    def get_dataset(args):
        dataset = by_id.get(args["id"])
        return _text({"id": dataset["id"], "title": dataset["title"]}) if dataset else missing("dataset")

    def get_schema(args):
        table = tables.get(args["resource_id"])
        if table is None:
            return missing("resource")
        names = table["fields"] + (["planted_from_schema"] if faults.get("plant") else [])
        return _text({"columns": [{"name": name} for name in names]})

    def query_rows(args):
        table = tables.get(args["resource_id"])
        if table is None:
            return missing("resource")
        unknown = [c for c in args.get("columns") or [] if c not in table["fields"]]
        if unknown:
            if faults.get("probes_succeed"):
                return _text({"results": [], "total_rows": 0})
            listed = {"all": table["fields"], "some": table["fields"][:1], "none": None}[faults.get("error_columns", "all")]
            payload = {"error": "unknown column COLUMNSECRET-1"}
            if listed is not None:
                payload["available_columns"] = listed
            return _text(payload, error=True)
        offset = 0 if faults.get("ignore_offset") else args.get("offset", 0)
        limit = 5 if faults.get("ignore_limit") else args.get("limit", 5)
        rows = table["rows"][offset:offset + limit]
        payload = {"results": rows, "total_rows": len(table["rows"])}
        if faults.get("no_total"):
            del payload["total_rows"]
        return _text(payload)

    def sample_rows(args):
        table = tables.get(args["resource_id"])
        return _text({"rows": table["rows"][:args.get("n", 5) + (3 if faults.get("oversample") else 0)]}) if table else missing("resource")

    return [
        {"name": "search_datasets", "description": "Search.", "inputSchema": schema({"keyword": STRING}, ["keyword"]), "handler": search},
        {"name": "get_dataset", "description": "One dataset.", "inputSchema": schema({"id": STRING}, ["id"]), "handler": get_dataset},
        {"name": "get_schema", "description": "Columns.", "inputSchema": schema({"resource_id": STRING}, ["resource_id"]), "handler": get_schema},
        {"name": "query_rows", "description": "Rows.", "handler": query_rows,
         "inputSchema": schema({"resource_id": STRING, "columns": {"type": "array", "items": STRING},
                                "limit": {"type": "integer", "minimum": 1, "maximum": 500}, "offset": INTEGER}, ["resource_id"])},
        {"name": "sample_rows", "description": "First rows.", "handler": sample_rows,
         "inputSchema": schema({"resource_id": STRING, "n": {"type": "integer", "minimum": 1, "maximum": 50}}, ["resource_id"])},
    ]


SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in walk_tools()}


def profile(**changes):
    def tool(name, capability, arguments, result=None):
        detail = {"arguments": arguments}
        if result is not None:
            detail["result"] = dict({"source": "structured"}, **result)
        return name, {"input_schema": copy.deepcopy(SCHEMAS[name]), "capabilities": {capability: detail}}

    made = {"format": mcpbroker.FORMAT, "name": "walk", "version": "1", "tools": dict([
        tool("search_datasets", "search", {"keyword": {"from": "keyword"}}, {"rows": "results", "total": "total"}),
        tool("get_dataset", "get_dataset", {"id": {"from": "dataset"}}, {}),
        tool("get_schema", "get_schema", {"resource_id": {"from": "resource"}}, {"fields": "columns[].name"}),
        tool("query_rows", "query_rows", {"resource_id": {"from": "resource"}, "columns": {"from": "columns"},
                                         "limit": {"from": "limit"}, "offset": {"from": "offset"}},
             {"rows": "results", "total": "total_rows", "error_columns": "available_columns"}),
        tool("sample_rows", "sample_rows", {"resource_id": {"from": "resource"}, "n": {"from": "limit"}}, {"rows": "rows"}),
    ])}
    made.update(changes)
    return made


EXPECTED_CALLS = [
    ("search_datasets", {"keyword": "data"}),
    ("get_dataset", {"id": AIR["id"]}), ("get_dataset", {"id": BUDGET["id"]}), ("get_dataset", {"id": NIL}),
    ("get_schema", {"resource_id": R1}), ("get_schema", {"resource_id": R2}), ("get_schema", {"resource_id": NIL}),
    ("query_rows", {"resource_id": R1, "limit": 5, "offset": 0}), ("query_rows", {"resource_id": R2, "limit": 5, "offset": 0}),
    ("query_rows", {"resource_id": R1, "limit": 2, "offset": 3}), ("query_rows", {"resource_id": R2, "limit": 2, "offset": 3}),
    ("query_rows", {"resource_id": R1, "limit": 5, "columns": ["oac_no_such_column"]}),
    ("query_rows", {"resource_id": NIL, "limit": 5}),
    ("sample_rows", {"resource_id": R1, "n": 5}), ("sample_rows", {"resource_id": R2, "n": 5}),
    ("sample_rows", {"resource_id": NIL, "n": 5}),
]
ALL_PASS = {name: ("pass", None) for name in mcpwalk.FINDINGS}


class Base(unittest.TestCase):
    def walk(self, doc=None, sample=SAMPLE, route=None, datasets=fixtures.DATASETS, max_calls=None, tools=None, portal=True, **faults):
        self.fake = McpFake(tools=tools if tools is not None else walk_tools(**faults))
        self.portal = Portal(routes=fixtures.ckan_routes(BASE, datasets=datasets) if portal else {})
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = route or self.fake.route
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp",
                                    mcp_profile=Profile.load(json.dumps(doc if doc is not None else profile()).encode()))
        if max_calls is not None:
            self.fetcher._mcp_grant._max_calls = max_calls
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=sample)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {f["id"]: f for f in self.document["findings"]}
        return {name: (self.findings[name]["status"], self.findings[name]["reason"]) for name in mcpwalk.FINDINGS}

    def rows(self, finding_id):
        return {item["key"]: (item["status"], item["reason"]) for item in self.findings[finding_id]["items"]}

    def details(self, finding_id):
        return {item["key"]: item["detail"] for item in self.findings[finding_id]["items"]}

    def written(self):
        return json.dumps(self.document) + self.results.report(self.document) + self.fetcher.log.dumps()


class Table(Base):
    """C11: the fake's expected table."""

    def test_the_sixteen_calls_and_what_each_finding_comes_to(self):
        statuses = self.walk()
        self.assertEqual(self.fake.calls(), EXPECTED_CALLS)
        self.assertEqual(statuses, ALL_PASS)
        self.assertEqual(self.rows("mcp.dataset"), {AIR["id"]: ("pass", None), BUDGET["id"]: ("pass", None)})
        self.assertEqual(set(self.rows("mcp.errors")), {"missing dataset, uuid", "missing resource (schema), uuid", "missing resource (rows), uuid",
                                                         "missing resource (sample), uuid"})
        self.assertEqual(self.rows("mcp.error-names-columns"), {R1: ("pass", None)})
        self.assertEqual(self.rows("mcp.paging"), {R1: ("pass", None), R2: ("pass", None)})
        self.assertEqual(self.document["mcp"]["walk"], {"tickets": 16, "calls_sent": 16, "pages": 9, "answers_read": 16})
        self.assertEqual((self.document["mcp"]["mode"], self.findings["mcp.profile"]["evidence"]["calls"]), ("walk", 16))
        evidence = self.findings["mcp.rows"]["evidence"]
        self.assertEqual((evidence["calls_sent"], evidence["answers_read"]), (2, 2))
        self.assertIsInstance(evidence["median_latency_ms"], int)
        self.assertGreater(evidence["largest_answer_bytes"], 100)
        log = {entry["seq"]: entry for entry in self.fetcher.log.entries}
        for name in mcpwalk.FINDINGS:
            requests = self.findings[name]["requests"]
            self.assertEqual({log[seq]["purpose"] for seq in requests}, {"mcp:tools/call"}, name)
            self.assertEqual(len(requests), len(self.findings[name]["items"]), name)
        self.assertIn("2 of 2 sampled resources returned exactly the rows an offset asked for.", self.findings["mcp.paging"]["summary"])
        report = self.results.report(self.document)
        self.assertIn("Walk: 5 tools were listed and **16 tool calls were made**, each one the paired profile permits.", report)
        self.assertIn("The `mcp.consistent-*` findings compare the first rows, the total and the field names", report)
        self.assertEqual(self.document["mcp"]["teardown"], None)

    def test_only_the_first_two_sampled_datasets_are_asked_about(self):
        three = SAMPLE + [{"key": TRANSIT["id"], "distributions": [TRANSIT["resources"][0]["id"]]}]
        self.assertEqual(self.walk(sample=three), ALL_PASS)
        self.assertEqual(self.fake.calls(), EXPECTED_CALLS)

    def test_no_profile_or_nothing_to_judge_means_no_call(self):
        self.fake = McpFake(tools=walk_tools())
        self.portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp")
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        walk = [f for f in document["findings"] if f["id"] in mcpwalk.FINDINGS]
        self.assertEqual({(f["status"], f["reason"]) for f in walk}, {("not-applicable", None)})
        self.assertEqual((len(walk), self.fake.calls(), document["mcp"]["mode"], document["mcp"]["walk"]), (8, [], "list-only", None))
        # A profile that could not be judged: the handshake failed.
        statuses = self.walk(route=scripted(lambda m: (500, {}, None)))
        self.assertEqual(set(statuses.values()), {("not-tested", "mcp-not-ready")})
        self.assertEqual((self.document["mcp"]["mode"], self.document["mcp"]["walk"]), ("list-only", None))

    def test_a_sample_with_nothing_to_ask_about(self):
        statuses = self.walk(portal=False, sample=None)
        self.assertEqual(self.fake.calls(), [("search_datasets", {"keyword": "data"})])
        self.assertEqual(statuses["mcp.search"], ("pass", None))
        for name in mcpwalk.FINDINGS[1:]:
            self.assertEqual(statuses[name], ("not-tested", "no-sample"), name)
        # A readable dataset with no usable distribution: the dataset steps run, the resource steps do not.
        statuses = self.walk(sample=[{"key": BY_NAME["roads"]["id"], "distributions": []}])
        self.assertEqual([name for name, _ in self.fake.calls()], ["search_datasets", "get_dataset", "get_dataset"])
        self.assertEqual((statuses["mcp.dataset"], statuses["mcp.rows"]), (("pass", None), ("not-tested", "no-sample")))
        self.assertEqual(self.rows("mcp.errors")["missing dataset, uuid"], ("pass", None))


class Shapes(Base):
    def test_a_step_the_bindings_cannot_express_is_not_sent(self):
        doc = profile()
        del doc["tools"]["query_rows"]["capabilities"]["query_rows"]["arguments"]["offset"]
        statuses = self.walk(doc)
        self.assertEqual(statuses["mcp.paging"], ("not-applicable", None))
        self.assertEqual([call for call in self.fake.calls() if "offset" in call[1]], [])
        self.assertEqual((len(self.fake.calls()), statuses["mcp.rows"]), (14, ("pass", None)))
        self.assertIn("cannot express this step", self.details("mcp.paging")[R1])
        doc = profile()
        del doc["tools"]["query_rows"]["capabilities"]["query_rows"]["arguments"]["columns"]
        statuses = self.walk(doc)
        self.assertEqual(statuses["mcp.error-names-columns"], ("not-applicable", None))
        self.assertEqual([call for call in self.fake.calls() if "columns" in call[1]], [])
        # A limit the profile fixes is not one the walk can set: the row steps are not made in another form.
        doc = profile()
        doc["tools"]["sample_rows"]["capabilities"]["sample_rows"]["arguments"]["n"] = {"const": 5}
        statuses = self.walk(doc)
        self.assertEqual(statuses["mcp.sample"], ("not-applicable", None))
        self.assertEqual([call for call in self.fake.calls() if call[0] == "sample_rows"], [])

    def test_columns_a_server_takes_as_one_string(self):
        tools = walk_tools()
        inner = tools[3]["handler"]
        tools[3] = dict(tools[3], handler=lambda args: inner(dict(args, columns=args["columns"].split(",")) if "columns" in args else args),
                        inputSchema=dict(tools[3]["inputSchema"], properties=dict(tools[3]["inputSchema"]["properties"], columns=STRING)))
        doc = profile()
        doc["tools"]["query_rows"]["input_schema"]["properties"]["columns"] = STRING
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["arguments"]["columns"] = {"from": "columns", "join": ","}
        self.assertEqual(self.walk(doc, tools=tools), ALL_PASS)
        self.assertEqual(self.fake.calls()[11], ("query_rows", {"resource_id": R1, "limit": 5, "columns": "oac_no_such_column"}))
        grant = self.fetcher._mcp_grant
        grant._lapsed, grant._max_calls = None, 100
        self.assertEqual(grant.authorise("query_rows", {"resource": R1, "columns": ["a", "b c"]})["arguments"]["columns"], "a,b c")
        with self.assertRaises(mcpbroker.Denied) as refused:
            grant.authorise("query_rows", {"resource": R1, "columns": ["a", "b,c"]})
        self.assertEqual(refused.exception.reason, "input")
        for source in ({"from": "columns", "join": "\n"}, {"from": "columns", "join": 5}, {"from": "keyword", "join": ","},
                       {"const": "a", "join": ","}, {"from": "columns", "join": ",", "extra": 1}):
            bad = profile()
            bad["tools"]["query_rows"]["input_schema"]["properties"]["columns"] = STRING
            bad["tools"]["query_rows"]["capabilities"]["query_rows"]["arguments"]["columns"] = source
            with self.assertRaises(ProfileError):
                Profile.load(json.dumps(bad).encode())

    def test_a_keyword_the_profile_fixes(self):
        doc = profile()
        doc["tools"]["search_datasets"]["capabilities"]["search"]["arguments"]["keyword"] = {"const": "budget"}
        statuses = self.walk(doc)
        self.assertEqual((self.fake.calls()[0], statuses["mcp.search"]), (("search_datasets", {"keyword": "budget"}), ("pass", None)))

    def test_a_capability_left_out_and_a_tool_not_approved(self):
        doc = profile()
        del doc["tools"]["get_schema"]
        statuses = self.walk(doc)
        self.assertEqual(statuses["mcp.schema"], ("not-applicable", None))
        self.assertEqual([name for name, _ in self.fake.calls() if name == "get_schema"], [])
        self.assertEqual(self.rows("mcp.errors")["missing resource (schema), uuid"], ("not-applicable", None))
        # Columns then come from the rows of the first page.
        self.assertEqual(statuses["mcp.error-names-columns"], ("pass", None))
        tools = walk_tools()
        tools[3] = dict(tools[3], inputSchema=dict(tools[3]["inputSchema"], required=[]))
        statuses = self.walk(tools=tools)
        self.assertEqual([name for name, _ in self.fake.calls() if name == "query_rows"], [])
        self.assertEqual((statuses["mcp.rows"], statuses["mcp.paging"], statuses["mcp.sample"]),
                         (("not-tested", "mcp-not-ready"), ("not-tested", "mcp-not-ready"), ("pass", None)))
        self.assertIn("schema-differs", self.details("mcp.rows")[R1])

    def test_nothing_from_an_answer_or_from_the_portal_is_sent(self):
        self.walk(plant=True)
        sent = json.dumps(self.fake.calls())
        for text in ("planted_from_schema", "Air quality", "Adopted budget", "station", "department", "readings"):
            self.assertNotIn(text, sent)
        self.assertEqual(self.fake.calls(), EXPECTED_CALLS)


class Budgets(Base):
    """C2: the caps on tool calls and on result pages."""

    def test_the_page_budget(self):
        with mock.patch.object(mcpwalk, "MAX_PAGES", 3):
            statuses = self.walk()
        pages = [call for call in self.fake.calls() if call[0] in ("query_rows", "sample_rows")]
        self.assertEqual(pages, EXPECTED_CALLS[7:10])
        self.assertEqual(self.rows("mcp.paging"), {R1: ("pass", None), R2: ("not-tested", "budget")})
        self.assertEqual((self.findings["mcp.paging"]["evidence"]["calls_sent"], self.findings["mcp.paging"]["evidence"]["answers_read"]), (1, 1))
        self.assertEqual(statuses["mcp.sample"], ("not-tested", "budget"))
        self.assertEqual(self.rows("mcp.errors")["missing resource (rows), uuid"], ("not-tested", "budget"))
        self.assertEqual((self.document["mcp"]["walk"]["pages"], len(self.fake.calls())), (3, 10))
        self.assertFalse(self.document["run"]["complete"])

    def test_the_call_budget(self):
        statuses = self.walk(max_calls=3)
        self.assertEqual(self.fake.calls(), EXPECTED_CALLS[:3])
        self.assertEqual(self.rows("mcp.errors")["missing dataset, uuid"], ("not-tested", "budget"))
        for name in ("mcp.schema", "mcp.rows", "mcp.sample", "mcp.paging", "mcp.error-names-columns"):
            self.assertEqual(statuses[name], ("not-tested", "budget"), name)
        self.assertEqual(self.document["mcp"]["walk"], {"tickets": 3, "calls_sent": 3, "pages": 0, "answers_read": 3})

    def test_a_ticket_the_transport_did_not_send(self):
        self.fake = McpFake(tools=walk_tools())
        self.portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        from opendata_agent_check.fetcher import McpLimits
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_limits=McpLimits(max_requests=3),
                                    mcp_profile=Profile.load(json.dumps(profile()).encode()))
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        document = self.results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual((self.fake.calls(), document["mcp"]["walk"], document["mcp"]["mode"]),
                         ([], {"tickets": 1, "calls_sent": 0, "pages": 0, "answers_read": 0}, "list-only"))
        findings = {f["id"]: f for f in document["findings"]}
        self.assertEqual((findings["mcp.search"]["status"], findings["mcp.search"]["reason"]), ("not-tested", "budget"))
        self.assertEqual((findings["mcp.dataset"]["status"], findings["mcp.dataset"]["reason"]), ("not-tested", "budget"))


class Judging(Base):
    def test_paging_must_be_shown(self):
        self.assertEqual(self.walk(ignore_offset=True)["mcp.paging"], ("fail", None))
        self.assertIn("the offset was not applied", self.details("mcp.paging")[R1])
        statuses = self.walk(ignore_limit=True)
        self.assertEqual(statuses["mcp.paging"], ("fail", None))
        self.assertIn("more rows came back than the 2 asked for", self.details("mcp.paging")[R1])
        # A table of three rows cannot show it; nor can one whose rows repeat.
        short = [{"key": AIR["id"], "distributions": [AIR["resources"][1]["id"]]}]
        self.assertEqual(self.walk(sample=short)["mcp.paging"], ("not-tested", "no-sample"))
        repeated = copy.deepcopy(fixtures.DATASETS)
        table = repeated[0]["resources"][0]["table"]
        table["rows"] = [table["rows"][0]] * 7
        statuses = self.walk(tools=walk_tools(repeated))
        self.assertEqual(self.rows("mcp.paging"), {R1: ("not-tested", "no-sample"), R2: ("pass", None)})

    def test_rows_nested_too_deep_to_compare_do_not_stop_the_run(self):
        deep = {}
        for _ in range(600):
            deep = {"a": deep}
        datasets = copy.deepcopy(fixtures.DATASETS)
        table = datasets[0]["resources"][0]["table"]
        table["rows"] = [dict(row, nest=deep, n=n) for n, row in enumerate(table["rows"])]
        statuses = self.walk(tools=walk_tools(datasets))
        self.assertEqual(self.rows("mcp.paging"), {R1: ("not-tested", "no-sample"), R2: ("pass", None)})
        self.assertIn("too deep to compare", self.details("mcp.paging")[R1])
        self.assertEqual(statuses["mcp.rows"], ("pass", None))

    def test_the_wrong_column_row_is_keyed_by_its_resource(self):
        self.walk()
        before = self.document
        self.assertEqual(self.rows("mcp.error-names-columns"), {R1: ("pass", None)})
        # The same sample in another order probes another table: not the same row, so not a change.
        self.walk(sample=SAMPLE[::-1], error_columns="none")
        self.assertEqual(self.rows("mcp.error-names-columns"), {R2: ("fail", None)})
        result = compare.compare(before, self.document)
        self.assertNotIn("mcp.error-names-columns", [entry["id"] for entry in result["changed"]])

    def test_rows_and_totals(self):
        self.assertEqual(self.walk(no_total=True)["mcp.rows"], ("fail", None))
        self.assertIn("gives no total", self.details("mcp.rows")[R1])
        statuses = self.walk(oversample=True)
        self.assertEqual((statuses["mcp.sample"], statuses["mcp.rows"]), (("fail", None), ("pass", None)))
        self.assertIn("more rows came back than the 5 asked for", self.details("mcp.sample")[R1])
        # Without a rule for rows, only success can be said, and paging cannot be shown.
        doc = profile()
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["result"] = {"source": "structured"}
        statuses = self.walk(doc)
        self.assertEqual((statuses["mcp.rows"], statuses["mcp.paging"], statuses["mcp.error-names-columns"]),
                         (("pass", None), ("not-tested", "error"), ("not-tested", "error")))  # no rule is not "no sample"
        self.assertIn("no rule for reading rows", self.details("mcp.paging")[R1])
        self.assertIn("no rule for reading the columns", self.details("mcp.error-names-columns")[R1])
        # A rule for the error's list, and no way to know the table's columns: still not judged.
        doc = profile()
        del doc["tools"]["get_schema"]
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["result"] = {"source": "structured", "error_columns": "available_columns"}
        statuses = self.walk(doc)
        self.assertEqual(statuses["mcp.error-names-columns"], ("not-tested", "error"))
        self.assertIn("columns are not known", self.details("mcp.error-names-columns")[R1])

    def test_errors(self):
        statuses = self.walk(probes_succeed=True)
        self.assertEqual((statuses["mcp.errors"], statuses["mcp.error-names-columns"]), (("fail", None), ("fail", None)))
        self.assertEqual(set(self.rows("mcp.errors").values()), {("fail", None)})
        self.assertIn("answered as a success", self.details("mcp.error-names-columns")[R1])
        self.assertEqual(self.walk(error_columns="some")["mcp.error-names-columns"], ("fail", None))
        self.assertIn("lacks 2 of the table's 3 columns", self.details("mcp.error-names-columns")[R1])
        statuses = self.walk(error_columns="none")
        self.assertEqual((statuses["mcp.error-names-columns"], statuses["mcp.errors"]), (("fail", None), ("pass", None)))
        # A JSON-RPC error is an error too, but carries no list this tool reads.
        tools = walk_tools()
        fake = McpFake(tools=tools)

        def answer(message):
            if message.get("method") == "tools/call" and (message["params"]["arguments"].get("resource_id") == NIL
                                                           or "columns" in message["params"]["arguments"]):
                return 200, {}, {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32602, "message": "RPCSECRET-1"}}
            return 200, {}, fake.handle(message) if message.get("id") is not None else None if fake.handle(message) is None else None

        def route(handler):
            scripted(lambda m: answer(m) if m.get("id") is not None else (fake.handle(m), (202, {}, None))[1])(handler)

        statuses = self.walk(route=route)
        self.assertEqual((statuses["mcp.errors"], statuses["mcp.error-names-columns"], statuses["mcp.rows"]),
                         (("pass", None), ("fail", None), ("pass", None)))
        self.assertNotIn("RPCSECRET", self.written())

    def test_a_malformed_json_rpc_error_is_not_an_error_answer(self):
        fake = McpFake(tools=walk_tools())
        seen = []

        def answer(message):
            reply = fake.handle(message)
            if message.get("method") == "tools/call":
                seen.append(message["params"]["name"])
                if message["params"]["arguments"].get("id") == NIL:
                    return 200, {"Content-Type": "application/json"}, b'{"jsonrpc":"2.0","id":%d,"error":null}' % message["id"]
            return (202, {}, None) if reply is None else (200, {}, reply)

        self.walk(route=scripted(answer))
        key = "missing dataset, uuid"
        self.assertEqual(self.rows("mcp.errors")[key], ("not-tested", "error"))
        self.assertIn("protocol-error", self.details("mcp.errors")[key])
        # The session is over: nothing more was asked.
        self.assertEqual(len(seen), 4)
        for body in (b'{"code":"x","message":"m"}', b'[]', b'"boom"', b'{"message":"m"}', b'{"code":1.5}', b'{"code":true}'):
            route = scripted(lambda m, body=body: (200, {"Content-Type": "application/json"},
                                                   b'{"jsonrpc":"2.0","id":%d,"error":%s}' % (m["id"], body)) if m.get("id") is not None else (202, {}, None))
            self.walk(route=route)
            self.assertEqual(self.findings["mcp.connect"]["evidence"]["state"], "protocol-error", body)

    def test_a_json_rpc_error_needs_its_message(self):
        for body in (b'{"code":-32602}', b'{"code":-32602,"message":5}', b'{"code":-32602,"message":null}', b'{"code":true,"message":"m"}'):
            route = scripted(lambda m, body=body: (200, {"Content-Type": "application/json"},
                                                   b'{"jsonrpc":"2.0","id":%d,"error":%s}' % (m["id"], body)) if m.get("id") is not None else (202, {}, None))
            self.walk(route=route)
            self.assertEqual(self.findings["mcp.connect"]["evidence"]["state"], "protocol-error", body)

    def test_a_probe_key_that_is_a_sampled_datasets_name_is_not_sent(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        datasets[0]["id"], datasets[0]["name"] = "air-2026", "oac-no-such-item-0000"
        sample = [{"key": "air-2026", "distributions": [R1]}]
        self.walk(sample=sample, datasets=datasets, tools=walk_tools(datasets))
        self.assertEqual(self.rows("mcp.errors")["missing dataset"], ("not-tested", "error"))
        self.assertEqual([args for name, args in self.fake.calls() if name == "get_dataset"], [{"id": "air-2026"}])

    def test_a_total_is_checked_though_no_rule_reads_the_rows(self):
        doc = profile()
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["result"] = {"source": "structured", "total": "total_rows"}
        self.assertEqual(self.walk(doc)["mcp.rows"], ("pass", None))
        self.assertEqual(self.walk(doc, no_total=True)["mcp.rows"], ("fail", None))
        self.assertIn("gives no total", self.details("mcp.rows")[R1])

    def test_a_success_for_the_probe_column_is_not_judged_when_the_columns_are_unknown(self):
        doc = profile()
        del doc["tools"]["get_schema"]
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["result"] = {"source": "structured", "error_columns": "available_columns"}
        statuses = self.walk(doc, probes_succeed=True)
        self.assertEqual(statuses["mcp.error-names-columns"], ("not-tested", "error"))

    def test_a_probe_key_that_is_a_distribution_left_out_of_the_sample_is_not_sent(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        datasets[0]["resources"][1]["id"] = NIL  # a real distribution of the sampled dataset, not itself sampled
        self.walk(sample=[{"key": AIR["id"], "distributions": [R1]}], datasets=datasets, tools=walk_tools(datasets))
        rows = self.rows("mcp.errors")
        self.assertEqual({key: rows[key] for key in rows if key.startswith("missing resource")},
                         {"missing resource (schema)": ("not-tested", "error"), "missing resource (rows)": ("not-tested", "error"),
                          "missing resource (sample)": ("not-tested", "error")})
        self.assertEqual([call for call in self.fake.calls() if call[1].get("resource_id") == NIL], [])

    def test_a_probe_key_of_another_shape_is_another_row(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        datasets[1]["id"] = "budget-2026"
        datasets[1]["resources"][0]["id"] = "budget-lines"
        sample = [{"key": AIR["id"], "distributions": [R1]}, {"key": "budget-2026", "distributions": ["budget-lines"]}]
        self.walk(sample=sample, datasets=datasets, tools=walk_tools(datasets))
        before = self.document
        self.assertIn("missing dataset, uuid", self.rows("mcp.errors"))
        self.walk(sample=sample[::-1], datasets=datasets, tools=walk_tools(datasets), probes_succeed=True)
        self.assertEqual(set(self.rows("mcp.errors")), {"missing dataset, plain key", "missing resource (schema), plain key",
                                                         "missing resource (rows), plain key", "missing resource (sample), plain key"})
        self.assertEqual([c for c in self.fake.calls() if c == ("get_dataset", {"id": "oac-no-such-item-0000"})],
                         [("get_dataset", {"id": "oac-no-such-item-0000"})])
        result = compare.compare(before, self.document)
        self.assertNotIn("mcp.errors", [entry["id"] for entry in result["changed"]])

    def test_a_probe_that_cannot_be_used_is_not_sent(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        datasets[0]["id"] = NIL
        sample = [{"key": NIL, "distributions": [R1]}]
        self.walk(sample=sample, datasets=datasets, tools=walk_tools(datasets))
        self.assertEqual(self.rows("mcp.errors")["missing dataset"], ("not-tested", "error"))
        self.assertEqual([args for name, args in self.fake.calls() if name == "get_dataset"], [{"id": NIL}])
        # A table that really has the probe column: the wrong-column step is not made.
        datasets = copy.deepcopy(fixtures.DATASETS)
        table = datasets[0]["resources"][0]["table"]
        table["fields"].append("oac_no_such_column")
        statuses = self.walk(tools=walk_tools(datasets))
        self.assertEqual(statuses["mcp.error-names-columns"], ("not-tested", "error"))
        self.assertEqual([call for call in self.fake.calls() if "columns" in call[1]], [])


class Hostile(Base):
    def answers(self, payload):
        """A server that lists the walk's tools and answers every call with `payload`."""
        listed = [{k: v for k, v in tool.items() if k != "handler"} for tool in walk_tools()]

        def answer(message):
            method = message.get("method")
            if method == "initialize":
                return 200, {}, ok(message, INIT)
            if method == "tools/list":
                return 200, {}, ok(message, {"tools": listed})
            if method == "tools/call":
                return (200, {"Content-Type": "application/json"}, payload(message)) if callable(payload) else (200, {}, ok(message, payload))
            return 202, {}, None

        return scripted(answer)

    def test_answers_that_are_not_what_the_profile_says(self):
        raw = lambda text: lambda m: b'{"jsonrpc":"2.0","id":%d,"result":%s}' % (m["id"], text)
        cases = {
            "a list for structured content": {"structuredContent": ["ROWSECRET-1"]},
            "no structured content": {"content": [{"type": "text", "text": "ROWSECRET-1"}]},
            "rows that are text": {"structuredContent": {"results": "ROWSECRET-1", "total_rows": 5, "rows": "x", "columns": "x", "total": "x"}},
            "rows that are not objects": {"structuredContent": {"results": ["ROWSECRET-1"], "rows": [1], "columns": [{"name": 5}]}},
            "a path through the wrong type": {"structuredContent": {"results": {"a": 1}, "columns": {"name": "x"}, "rows": None}},
            "a total that is not a count": {"structuredContent": {"results": [], "rows": [], "total_rows": -1, "total": True, "columns": []}},
            "a decimal total": raw(b'{"structuredContent":{"results":[],"rows":[],"total_rows":1e9,"columns":[]}}'),
            "ten thousand rows": {"structuredContent": {"results": [{"a": "ROWSECRET-1"}] * 10000, "rows": [{"a": 1}] * 10000}},
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                statuses = self.walk(route=self.answers(payload))
                self.assertEqual((statuses["mcp.rows"], statuses["mcp.schema"], statuses["mcp.errors"]),
                                 (("fail", None), ("fail", None), ("fail", None)))
                if name in ("a list for structured content", "no structured content"):
                    # The dataset tool's rule reads nothing but the source: unreadable is all that can be wrong.
                    self.assertEqual(statuses["mcp.dataset"], ("fail", None))
                    self.assertIn("could not be read", self.details("mcp.dataset")[AIR["id"]])
                if name == "a path through the wrong type":
                    self.assertEqual(statuses["mcp.search"], ("fail", None))
                    self.assertIn("neither the rows nor the total", self.details("mcp.search")["search"])
                self.assertNotIn("ROWSECRET", self.written())
        statuses = self.walk(route=self.answers({"isError": True, "content": [], "structuredContent": {"results": [], "total": 0}}))
        # A server that answers everything with an error has shown nothing by answering a missing item with one.
        self.assertEqual((statuses["mcp.search"], statuses["mcp.dataset"], statuses["mcp.errors"]),
                         (("fail", None), ("fail", None), ("not-tested", "error")))
        self.assertIn("answered with an error", self.details("mcp.dataset")[AIR["id"]])
        # "not an object" is a protocol error for the client: the session ends and the rest is not asked.
        statuses = self.walk(route=self.answers(raw(b'"ROWSECRET-1"')))
        self.assertEqual((self.document["mcp"]["walk"]["calls_sent"], statuses["mcp.search"], statuses["mcp.rows"]),
                         (1, ("not-tested", "error"), ("not-tested", "error")))
        self.assertNotIn("ROWSECRET", self.written())

    def test_a_text_source(self):
        doc = profile()
        for tool in doc["tools"].values():
            for capability in tool["capabilities"].values():
                capability["result"]["source"] = "text"
        self.assertEqual(self.walk(doc), ALL_PASS)
        rule = ("text", {"rows": ("results",)})
        text = lambda value: {"content": [{"type": "image", "data": "x"}, {"type": "text", "text": value}]}
        self.assertEqual(read_result(text('{"results": [{"a": 1}]}'), rule).rows, [{"a": 1}])
        big = '{"results": [], "pad": "' + "x" * (1024 * 1024) + '"}'
        self.assertEqual(read_result(text('{"results": [], "pad": "' + "x" * (1024 * 1024 - 40) + '"}'), rule).kind, "ok")
        for value in ("not json", '{"results": [1]} trailing', "[1]", '{"a": 1, "a": 2}', big, 5, None):
            self.assertEqual(read_result(text(value), rule).kind, "unreadable", str(value)[:20])
        self.assertEqual(read_result({"content": "x"}, rule).kind, "unreadable")
        self.assertEqual(read_result({"content": [{"type": "text", "text": "{}"}] * 101}, rule).kind, "unreadable")
        self.assertEqual(read_result({"isError": True, "content": []}, rule).kind, "error")
        # A tool's error in plain words is still its error.
        for value in ("Unknown dataset", "[1]", big, 5):
            self.assertEqual(read_result(dict(text(value), isError=True), rule).kind, "error", str(value)[:20])
        self.assertEqual(read_result({"isError": True, "structuredContent": "x"}, ("structured", {})).kind, "error")
        self.assertEqual(read_result({"isError": "yes", "structuredContent": {}}, ("structured", {})).kind, "ok")

    def test_secrets_in_answers_are_not_written(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        for dataset in datasets:
            dataset["title"] = "TITLESECRET-1 " + dataset["title"]
            for resource in dataset["resources"]:
                if resource.get("table"):
                    resource["table"]["rows"] = [{name: f"CELLSECRET-1-{n}" for name in resource["table"]["fields"]}
                                                 for n in range(len(resource["table"]["rows"]))]
        self.assertEqual(self.walk(tools=walk_tools(datasets)), ALL_PASS)
        written = self.written()
        for text in ("CELLSECRET", "TITLESECRET", "PROBESECRET", "COLUMNSECRET", "available_columns", "oac_no_such_column"):
            self.assertNotIn(text, written)


class Rules(unittest.TestCase):
    def test_result_rules_are_checked_when_the_profile_loads(self):
        def with_rule(rule):
            doc = profile()
            doc["tools"]["query_rows"]["capabilities"]["query_rows"]["result"] = rule
            return json.dumps(doc).encode()

        for rule in ({"source": "structured"}, {"source": "text", "rows": "a.b.c", "total": "t", "fields": "f[].name", "error_columns": "e"},
                     {"source": "structured", "rows": "a-b.c_d.e.f.g.h"}):
            Profile.load(with_rule(rule))
        for rule in ("x", {}, {"source": "xml"}, {"rows": "results"}, {"source": "structured", "other": "x"},
                     {"source": "structured", "rows": ""}, {"source": "structured", "rows": "a..b"}, {"source": "structured", "rows": 5},
                     {"source": "structured", "rows": "a.b.c.d.e.f.g"}, {"source": "structured", "rows": "a[].b[]"},
                     {"source": "structured", "rows": "a b"}, {"source": "structured", "rows": "a[0]"},
                     {"source": "structured", "rows": "x" * 65}, {"source": "structured", "total": ["t"]}):
            with self.subTest(rule=str(rule)[:40]):
                with self.assertRaises(ProfileError) as refused:
                    Profile.load(with_rule(rule))
                self.assertIn("result rule", str(refused.exception))

    def test_reading_never_raises(self):
        rule = ("structured", {"rows": ("data", "items[]", "row"), "total": ("meta", "total"), "fields": ("f[]", "name"), "error_columns": ("e",)})
        good = {"structuredContent": {"data": {"items": [{"row": {"a": 1}}, {"row": {"a": 2}}]}, "meta": {"total": 2},
                                      "f": [{"name": "a"}], "e": ["a", "b"]}}
        reading = read_result(good, rule)
        self.assertEqual((reading.kind, reading.rows, reading.total, reading.fields, reading.error_columns),
                         ("ok", [{"a": 1}, {"a": 2}], 2, ("a",), ("a", "b")))
        for bad in (None, 5, [], {"structuredContent": None}, {"structuredContent": []}):
            self.assertEqual(read_result(bad, rule).kind, "unreadable")
        odd = {"structuredContent": {"data": {"items": [{"row": 1}, {"other": 2}]}, "meta": {"total": 10 ** 12 + 1}, "f": [{"name": ""}],
                                     "e": ["x" * 129]}}
        reading = read_result(odd, rule)
        self.assertEqual((reading.kind, reading.rows, reading.total, reading.fields, reading.error_columns), ("ok", None, None, None, None))
        self.assertEqual(read_result({"structuredContent": {"e": ["a"] * 501}}, rule).error_columns, None)
        for total in (True, False, -1, "5", 1.0):
            self.assertIsNone(read_result({"structuredContent": {"meta": {"total": total}}}, rule).total, total)
        self.assertEqual(read_result({"structuredContent": {"e": ["a"] * 500, "meta": {"total": 10 ** 12}}}, rule).total, 10 ** 12)
        self.assertEqual(read_result({"structuredContent": {"data": {"items": [{"row": {}}] * 1001}}}, rule).rows, None)
        flat = ("structured", {"rows": ("r",)})
        self.assertEqual(read_result({"structuredContent": {"r": [{}] * 1001}}, flat).rows, "too-many")
        self.assertEqual(len(read_result({"structuredContent": {"r": [{}] * 1000}}, flat).rows), 1000)
        self.assertEqual(read_result({"isError": True, "structuredContent": {"e": ["a"]}}, rule).error_columns, ("a",))


class WriteShaped(Base):
    def test_a_tool_the_server_says_writes_is_not_called_though_the_profile_approves_it(self):
        for notes in ({"readOnlyHint": False}, {"destructiveHint": True}, {"readOnlyHint": True, "destructiveHint": True}):
            with self.subTest(notes=notes):
                tools = walk_tools()
                tools[1] = dict(tools[1], annotations=notes)
                statuses = self.walk(tools=tools)
                self.assertEqual([call for call in self.fake.calls() if call[0] == "get_dataset"], [])
                self.assertEqual(self.fetcher.mcp_grant_summary()["decisions"]["get_dataset"], "says-it-writes")
                self.assertEqual((statuses["mcp.dataset"], statuses["mcp.rows"]), (("not-tested", "mcp-not-ready"), ("pass", None)))
                row = self.findings["mcp.profile"]["items"][1]
                self.assertEqual((row["status"], row["detail"]),
                                 ("fail", "get_dataset: listed by the server as not read-only or as destructive: it will not be called"))
                self.assertIn("None was called", self.findings["mcp.write-tools"]["summary"])
        # Hints that claim nothing of the kind do not stop a call.
        tools = walk_tools()
        tools[1] = dict(tools[1], annotations={"readOnlyHint": True, "destructiveHint": False, "idempotentHint": False})
        self.assertEqual(self.walk(tools=tools), ALL_PASS)

    def test_a_flagged_tool_the_walk_called_is_said_to_have_been_called(self):
        # Flagged by its name alone, and approved by the operator's profile: it is called, and the report says so.
        tools = walk_tools()
        tools[1] = dict(tools[1], name="dataset_delete_preview")
        tools.append({"name": "delete_everything", "description": "x", "inputSchema": {"type": "object", "properties": {}}})
        doc = profile()
        doc["tools"] = {("dataset_delete_preview" if name == "get_dataset" else name): spec for name, spec in doc["tools"].items()}
        self.assertEqual(self.walk(doc, tools=tools), ALL_PASS)
        finding = self.findings["mcp.write-tools"]
        self.assertEqual(finding["status"], "fail")
        self.assertIn("2 of 6 tools listed", finding["summary"])
        self.assertIn("**This run called 1 of them**, because the paired profile approves them", finding["summary"])
        self.assertNotIn("None was called", finding["summary"])
        details = {item["key"]: item["detail"] for item in finding["items"]}
        self.assertEqual(details["dataset_delete_preview"], "its name holds a write verb; this run called it 3 time(s), as the paired profile permits")
        self.assertEqual(details["delete_everything"], "its name holds a write verb")
        self.assertEqual(self.fetcher.mcp_grant_summary()["called"],
                         {"search_datasets": 1, "dataset_delete_preview": 3, "get_schema": 3, "query_rows": 6, "sample_rows": 3})
        # With nothing flagged among those called, the finding says none was called.
        tools = walk_tools() + [{"name": "delete_everything", "description": "x", "inputSchema": {"type": "object", "properties": {}}}]
        self.walk(tools=tools)
        self.assertIn("None was called", self.findings["mcp.write-tools"]["summary"])

    def test_a_call_that_could_not_connect_is_not_counted_as_sent(self):
        from opendata_agent_check.mcpclient import McpClient
        self.fake = McpFake(tools=walk_tools())
        self.portal = Portal(routes={"/mcp": self.fake.route})
        self.addCleanup(self.portal.close)
        fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_profile=Profile.load(json.dumps(profile()).encode()))
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        self.assertTrue(client.initialize())
        client.list_tools()
        fetcher.wiring.routes.clear()  # the next connection attempt fails
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.status, fetcher.mcp_grant_summary()["calls"], fetcher.mcp_grant_summary()["called"], self.fake.calls()),
                         ("transport-error", 1, {}, []))

    def test_a_call_that_was_not_sent_is_not_said_to_have_been_made(self):
        from opendata_agent_check.fetcher import McpLimits
        tools = walk_tools()
        tools[0] = dict(tools[0], name="add_search")
        doc = profile()
        doc["tools"] = {("add_search" if name == "search_datasets" else name): spec for name, spec in doc["tools"].items()}
        self.fake = McpFake(tools=tools)
        self.portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_limits=McpLimits(max_requests=3),
                               mcp_profile=Profile.load(json.dumps(doc).encode()))
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        finding = next(f for f in results.document()["findings"] if f["id"] == "mcp.write-tools")
        self.assertEqual((fetcher.mcp_grant_summary()["calls"], fetcher.mcp_grant_summary()["called"], self.fake.calls()), (1, {}, []))
        self.assertIn("None was called", finding["summary"])


class MidWalk(Base):
    def test_a_change_to_the_tool_list_stops_the_walk(self):
        fake = McpFake(tools=walk_tools())
        changed = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        seen = []

        def answer(message):
            reply = fake.handle(message)
            if message.get("method") == "tools/call":
                seen.append(message["params"]["name"])
                if len(seen) == 3:
                    return 200, {"Content-Type": "text/event-stream"}, events(changed, reply)
            return (202, {}, None) if reply is None else (200, {}, reply)

        statuses = self.walk(route=scripted(answer))
        self.assertEqual((len(seen), statuses["mcp.dataset"]), (3, ("pass", None)))
        self.assertEqual(self.rows("mcp.errors")["missing dataset, uuid"], ("not-tested", "mcp-not-ready"))
        self.assertEqual(statuses["mcp.rows"], ("not-tested", "mcp-not-ready"))
        self.assertIn("list-changed", self.details("mcp.rows")[R1])

    def test_a_refusal_stops_the_walk_and_the_origin(self):
        fake = McpFake(tools=walk_tools())
        seen = []

        def answer(message):
            reply = fake.handle(message)
            if message.get("method") == "tools/call":
                seen.append(message["params"]["name"])
                if len(seen) == 2:
                    return 429, {}, None
            return (202, {}, None) if reply is None else (200, {}, reply)

        statuses = self.walk(route=scripted(answer))
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.rows("mcp.dataset"), {AIR["id"]: ("refused", None), BUDGET["id"]: ("not-tested", "refused-earlier")})
        self.assertEqual(statuses["mcp.rows"], ("not-tested", "refused-earlier"))
        self.assertEqual(self.document["origins"][BASE]["stopped"], "refused-earlier")
        self.assertEqual(self.document["mcp"]["teardown"], None)


class Compared(Base):
    def test_walks_are_compared_like_other_findings_over_a_sample(self):
        self.walk()
        before = self.document
        # The same sample, and the server now ignores offsets: a change.
        self.walk(ignore_offset=True)
        result = compare.compare(before, self.document)
        self.assertEqual([(e["id"], e["before"], e["after"]) for e in result["changed"]], [("mcp.paging", "pass", "fail")])
        # A probe row that changes is matched by its fixed key.
        self.walk(probes_succeed=True)
        result = compare.compare(before, self.document)
        changed = {e["id"]: e for e in result["changed"]}
        self.assertEqual(len(changed["mcp.errors"]["items"]), 4)
        # Another sample: coverage, whatever the findings came to.
        other = [{"key": TRANSIT["id"], "distributions": [TRANSIT["resources"][0]["id"]]}]
        self.walk(sample=other, ignore_offset=True)
        result = compare.compare(before, self.document)
        self.assertEqual([e["id"] for e in result["changed"] if e["id"].startswith("mcp.")], [])
        self.assertIn("the runs sampled different datasets", {e["why"] for e in result["coverage"] if e["id"] == "mcp.paging"})

    def test_a_results_file_from_before_the_walk_still_loads(self):
        import tempfile
        from pathlib import Path
        self.walk()
        earlier = copy.deepcopy(self.document)
        del earlier["mcp"]["walk"]
        earlier["mcp"]["mode"] = "list-only"
        earlier["findings"] = [f for f in earlier["findings"] if f["id"] not in mcpwalk.FINDINGS]
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "results.json").write_text(json.dumps(earlier))
            loaded = compare.load(directory)
        result = compare.compare(loaded, self.document)
        self.assertIn("one run only listed the MCP server's tools and the other called them", result["notes"])
        self.assertEqual(result["changed"], [])

    def test_a_listing_against_a_walk(self):
        self.walk()
        walked = self.document
        self.walk(tools=[dict(tool, inputSchema=dict(tool["inputSchema"], title="changed")) for tool in walk_tools()])
        self.assertEqual(self.document["mcp"]["mode"], "list-only")
        result = compare.compare(walked, self.document)
        self.assertIn("one run only listed the MCP server's tools and the other called them", result["notes"])
        self.assertEqual({e["id"] for e in result["changed"]}, {"mcp.profile"})
        self.assertEqual({e["why"] for e in result["coverage"] if e["id"] in mcpwalk.FINDINGS},
                         {"one run only listed the MCP server's tools and the other called them"})


if __name__ == "__main__":
    unittest.main()
