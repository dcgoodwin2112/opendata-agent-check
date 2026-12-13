"""Phase 2, stage 7: the shipped profiles, each against a fake built from the real server's tool list (C14)."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import cli, mcpbroker
from opendata_agent_check.checks import mcpconsistency, mcpwalk
from opendata_agent_check.mcpbroker import Profile, shipped
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake, _text
from .support import Portal, make_fetcher
from .test_mcp_walk import AIR, BASE, BUDGET, NIL, R1, R2, SAMPLE

DATA = Path(__file__).with_name("data")
PACKAGE = Path(mcpbroker.__file__).parent / "profiles"


def listing(name):
    """A server's `tools/list` result as it was captured, read as the broker reads JSON."""
    return mcpbroker.loads((DATA / f"{name}-tools.json").read_bytes())


def dkan_tools(datasets=fixtures.DATASETS, **faults):
    """`dkan_mcp_server` as listed, answering for the portal fixture as the module's source and the captured
    answers say it does. Only the five tools the profile approves have a table behind them."""
    by_id = {d["id"]: d for d in datasets}
    tables = {r["id"]: r["table"] for d in datasets for r in d["resources"] if r.get("table")}

    def failed(code, message, **more):
        return _text(dict({"error": code, "message": message}, **more), error=True)

    def search_datasets(args):
        found = [d for d in datasets if args["keyword"].lower() in json.dumps([d["title"], d["description"]]).lower()]
        return _text({"results": [{"identifier": d["id"], "title": d["title"], "description": d["description"],
                                   "distributions": len(d["resources"])} for d in found],
                      "total": len(found), "page": 1, "page_size": 10})

    def get_dataset(args):
        dataset = by_id.get(args["identifier"])
        if dataset is None:
            return failed("not_found", "Dataset not found.")
        return _text({"dataset": {"@type": "dcat:Dataset", "identifier": dataset["id"], "title": dataset["title"],
                                  "description": dataset["description"], "modified": dataset["modified"]}})

    def get_datastore_schema(args):
        table = tables.get(args["resourceId"])
        if table is None:
            return failed("not_found", "Resource not found.")
        return _text({"resource_id": args["resourceId"], "columns": [{"name": name, "type": "text"} for name in table["fields"]]})

    def query_datastore(args):
        table = tables.get(args["resourceId"])
        if table is None:
            return failed("not_found", "Resource not found.")
        asked = [name for name in (args.get("columns") or "").split(",") if name]
        unknown = [name for name in asked if name not in table["fields"]]
        if unknown:
            # Since release 1.0.0-alpha8 the error lists the table's columns; before it, it named the column only.
            more = {"available_columns": table["fields"]} if not faults.get("no_columns") else {}
            return failed("unknown_column", "Unknown column.", column=unknown[0], **more)
        offset, limit = args.get("offset", 0), args.get("limit", 100)
        rows = [{name: row[name] for name in (asked or table["fields"])} for row in table["rows"][offset:offset + limit]]
        return _text({"results": rows, "result_count": len(rows), "total_rows": len(table["rows"]), "limit": limit, "offset": offset,
                      "sanity_flags": {"zero_rows": not rows, "all_null_columns": [], "row_cap_hit": False, "coverage_warning": None}})

    def sample_rows(args):
        table = tables.get(args["resourceId"])
        if table is None:
            return failed("not_found", "Resource not found.")
        rows = table["rows"][:args.get("n", 5)]
        return _text({"resource_id": args["resourceId"], "rows": rows, "row_count": len(rows)})

    handlers = {"search_datasets": search_datasets, "get_dataset": get_dataset, "get_datastore_schema": get_datastore_schema,
                "query_datastore": query_datastore, "sample_rows": sample_rows}
    tools = []
    for definition in copy.deepcopy(listing("dkan_mcp_server")):
        name = definition["name"]
        if name == faults.get("drift"):
            # Another version of the server: one word of one argument's description.
            first = next(iter(definition["inputSchema"]["properties"].values()))
            first["description"] = first.get("description", "") + " (changed)"
        if name == faults.get("retitled"):
            definition["description"] += " (changed)"
        # A tool the profile does not approve is never called: one that is says so.
        definition["handler"] = handlers.get(name, lambda args, name=name: failed("called", f"{name} was called"))
        tools.append(definition)
    return tools


DKAN_CALLS = [
    ("search_datasets", {"keyword": "data"}),
    ("get_dataset", {"identifier": AIR["id"]}), ("get_dataset", {"identifier": BUDGET["id"]}), ("get_dataset", {"identifier": NIL}),
    ("get_datastore_schema", {"resourceId": R1, "includeDictionary": False}),
    ("get_datastore_schema", {"resourceId": R2, "includeDictionary": False}),
    ("get_datastore_schema", {"resourceId": NIL, "includeDictionary": False}),
    ("query_datastore", {"resourceId": R1, "limit": 5, "offset": 0}), ("query_datastore", {"resourceId": R2, "limit": 5, "offset": 0}),
    ("query_datastore", {"resourceId": R1, "limit": 2, "offset": 3}), ("query_datastore", {"resourceId": R2, "limit": 2, "offset": 3}),
    ("query_datastore", {"resourceId": R1, "limit": 5, "columns": "oac_no_such_column"}),
    ("query_datastore", {"resourceId": NIL, "limit": 5}),
    ("sample_rows", {"resourceId": R1, "n": 5}), ("sample_rows", {"resourceId": R2, "n": 5}), ("sample_rows", {"resourceId": NIL, "n": 5}),
]
BOTH = {R1: ("pass", None), R2: ("pass", None)}
PROBES = {"missing dataset, uuid": ("pass", None), "missing resource (schema), uuid": ("pass", None),
          "missing resource (rows), uuid": ("pass", None), "missing resource (sample), uuid": ("pass", None)}
# The expected table: Streamable HTTP, the DKAN portal fixture, its first two datasets as the sample.
DKAN_TABLE = {
    "mcp.connect": ("pass", None), "mcp.tools": ("pass", None), "mcp.descriptions": ("pass", None),
    "mcp.input-schemas": ("pass", None), "mcp.annotations": ("pass", None), "mcp.write-tools": ("pass", None),
    "mcp.profile": ("pass", None), "mcp.search": ("pass", None), "mcp.dataset": ("pass", None), "mcp.schema": ("pass", None),
    "mcp.rows": ("pass", None), "mcp.sample": ("pass", None), "mcp.paging": ("pass", None), "mcp.errors": ("pass", None),
    "mcp.error-names-columns": ("pass", None),  # since release 1.0.0-alpha8 the error lists the columns
    "mcp.consistent-total": ("pass", None), "mcp.consistent-fields": ("pass", None), "mcp.consistent-rows": ("pass", None),
    "mcp.robots": ("pass", None),
}
DKAN_ROWS = {
    "mcp.search": {"search": ("pass", None)}, "mcp.dataset": {AIR["id"]: ("pass", None), BUDGET["id"]: ("pass", None)},
    "mcp.schema": BOTH, "mcp.rows": BOTH, "mcp.sample": BOTH, "mcp.paging": BOTH, "mcp.errors": PROBES,
    "mcp.error-names-columns": {R1: ("pass", None)},
    "mcp.consistent-total": BOTH, "mcp.consistent-fields": BOTH, "mcp.consistent-rows": BOTH,
}


class Base(unittest.TestCase):
    def check(self, name, tools, routes, sample=SAMPLE, target="/"):
        self.fake = McpFake(tools=tools)
        self.portal = Portal(routes=routes)
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        self.fetcher = make_fetcher(self.portal, url=BASE + target, mcp_endpoint=BASE + "/mcp", mcp_profile=Profile.load(shipped(name)))
        self.results = Results(self.fetcher, target=BASE + target)
        Run(self.fetcher, self.results, BASE + target, Options(sample_size=2, saved_sample=sample)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {f["id"]: f for f in self.document["findings"]}
        return {f["id"]: (f["status"], f["reason"]) for f in self.document["findings"] if f["layer"] == 5}

    def rows(self, finding_id):
        return {item["key"]: (item["status"], item["reason"]) for item in self.findings[finding_id]["items"]}


class Dkan(Base):
    def go(self, **faults):
        return self.check("dkan_mcp_server", dkan_tools(**faults), fixtures.dkan_routes(BASE))

    def test_the_expected_table(self):
        self.assertEqual(self.go(), DKAN_TABLE)
        self.assertEqual(self.fake.calls(), DKAN_CALLS)
        for finding_id, rows in DKAN_ROWS.items():
            self.assertEqual(self.rows(finding_id), rows, finding_id)
        self.assertEqual(self.document["platform"]["name"], "dkan")
        self.assertEqual(self.document["mcp"]["walk"], {"tickets": 16, "calls_sent": 16, "pages": 9, "answers_read": 16})
        profile = self.document["mcp"]["profile"]
        self.assertEqual((profile["name"], profile["version"], profile["tools"]), ("dkan_mcp_server", "1.0.0-alpha8", 5))
        evidence = self.findings["mcp.profile"]["evidence"]
        self.assertEqual((evidence["approved"], evidence["listed_not_approved"]), (5, 20))
        self.assertEqual(self.findings["mcp.consistent-rows"]["evidence"], {"api_queries": 2, "resources_compared": 2})
        # No tool outside the profile was called.
        self.assertEqual({name for name, _ in self.fake.calls()} - set(Profile.load(shipped("dkan_mcp_server")).tools), set())

    def test_a_server_whose_error_lists_no_columns_fails_that_finding(self):
        # As the module answered before release 1.0.0-alpha8.
        statuses = self.go(no_columns=True)
        self.assertEqual(statuses, dict(DKAN_TABLE, **{"mcp.error-names-columns": ("fail", None)}))

    def test_another_version_of_one_tool_is_not_called(self):
        statuses = self.go(drift="query_datastore")
        self.assertEqual(statuses["mcp.profile"], ("fail", None))
        called = {name for name, _ in self.fake.calls()}
        self.assertEqual(called, {"search_datasets", "get_dataset", "get_datastore_schema", "sample_rows"})
        self.assertEqual(statuses["mcp.rows"], ("not-tested", "mcp-not-ready"))
        self.assertEqual(statuses["mcp.schema"], ("pass", None))
        # What is compared is the input schema: a tool's own description is not part of the approval.
        self.assertEqual(self.go(retitled="query_datastore"), DKAN_TABLE)


def ckan_tools(datasets=fixtures.DATASETS, **faults):
    """`ckan-mcp-server` 0.4.147 as listed, answering as its source and the captured answers say it does when asked
    for JSON: a JSON text and no structured content (but for `ckan_package_show`), errors as `isError` with
    `{"error", "_error"}`, and the platform's `_id` taken out of fields and records."""
    by_id = {d["id"]: d for d in datasets}
    tables = {r["id"]: r["table"] for d in datasets for r in d["resources"] if r.get("table")}
    seen = []

    def text(document, structured=False, error=False):
        result = {"content": [{"type": "text", "text": json.dumps(document)}]}
        if structured:
            result["structuredContent"] = document
        if error:
            result["isError"] = True
        return result

    def failed(message):
        return text({"error": message, "_error": True}, error=True)

    def asked(args):
        seen.append((args.get("server_url"), args.get("response_format")))

    def package_search(args):
        asked(args)
        found = [d for d in datasets if args.get("q", "*:*").lower() in json.dumps([d["title"], d["description"]]).lower()]
        return text({"count": len(found), "results": [{"id": d["id"], "name": d["name"], "title": d["title"]} for d in found[:10]]})

    def package_show(args):
        asked(args)
        dataset = by_id.get(args["id"])
        if dataset is None:
            return failed("Error in ckan_package_show: Not found")
        return text({"id": dataset["id"], "name": dataset["name"], "title": dataset["title"], "notes": dataset["description"],
                     "state": "active", "metadata_modified": dataset["modified"]}, structured=True)

    def datastore_search(args):
        asked(args)
        table = tables.get(args["resource_id"])
        if table is None:
            return failed("Error in ckan_datastore_search: Not found")
        unknown = [name for name in args.get("fields") or [] if name not in table["fields"]]
        if unknown:
            return failed("Error in ckan_datastore_search: HTTP 409")  # the portal's validation error, as text
        offset, limit = args.get("offset", 0), args.get("limit", 100)
        names = args.get("fields") or table["fields"]
        records = [{name: row[name] for name in names} for row in table["rows"][offset:offset + limit]]
        document = {"resource_id": args["resource_id"], "fields": [{"id": name, "type": "text"} for name in names],
                    "records": records, "total": len(table["rows"])}
        if faults.get("truncated") and limit == 5 and args["resource_id"] == R1:
            # Past its character limit the server drops records and says so, as `truncateJson` does.
            document.update(records=records[:2], _truncated=True, _original_count=len(records))
        return text(document)

    handlers = {"ckan_package_search": package_search, "ckan_package_show": package_show, "ckan_datastore_search": datastore_search}
    tools = []
    for definition in copy.deepcopy(listing("ckan-mcp-server")):
        name = definition["name"]
        definition["handler"] = handlers.get(name, lambda args, name=name: failed(f"{name} was called"))
        tools.append(definition)
    tools[0]["seen"] = seen  # where each call was told to go, for the test; not part of the listing the client reads
    return tools


COMMON = {"server_url": BASE, "response_format": "json"}
CKAN_CALLS = [(name, dict(COMMON, **arguments)) for name, arguments in [
    ("ckan_package_search", {"q": "data"}),
    ("ckan_package_show", {"id": AIR["id"]}), ("ckan_package_show", {"id": BUDGET["id"]}), ("ckan_package_show", {"id": NIL}),
    ("ckan_datastore_search", {"resource_id": R1, "limit": 0}), ("ckan_datastore_search", {"resource_id": R2, "limit": 0}),
    ("ckan_datastore_search", {"resource_id": NIL, "limit": 0}),
    ("ckan_datastore_search", {"resource_id": R1, "limit": 5, "offset": 0}),
    ("ckan_datastore_search", {"resource_id": R2, "limit": 5, "offset": 0}),
    ("ckan_datastore_search", {"resource_id": R1, "limit": 2, "offset": 3}),
    ("ckan_datastore_search", {"resource_id": R2, "limit": 2, "offset": 3}),
    ("ckan_datastore_search", {"resource_id": R1, "limit": 5, "fields": ["oac_no_such_column"]}),
    ("ckan_datastore_search", {"resource_id": NIL, "limit": 5}),
]]
# The expected table: Streamable HTTP, the CKAN portal fixture, its first two datasets as the sample.
CKAN_TABLE = dict(DKAN_TABLE, **{
    "mcp.sample": ("not-applicable", None),  # the server has no tool of its own for a sample
    "mcp.error-names-columns": ("fail", None),  # its error is the portal's text, judged on its words: no column is named
})
CKAN_ROWS = dict(DKAN_ROWS, **{
    "mcp.sample": {R1: ("not-applicable", None), R2: ("not-applicable", None), "missing": None},
    "mcp.errors": {key: status for key, status in PROBES.items() if "sample" not in key},
    "mcp.error-names-columns": {R1: ("fail", None)},
})


class Ckan(Base):
    def go(self, **faults):
        self.tools = ckan_tools(**faults)
        seen = self.tools[0].pop("seen")
        statuses = self.check("ckan-mcp-server", self.tools, fixtures.ckan_routes(BASE))
        self.seen = seen
        return statuses

    def test_the_expected_table(self):
        self.assertEqual(self.go(), CKAN_TABLE)
        self.assertEqual(self.fake.calls(), CKAN_CALLS)
        for finding_id, rows in CKAN_ROWS.items():
            got = self.rows(finding_id)
            if finding_id == "mcp.sample":
                self.assertEqual({status for status in got.values()}, {("not-applicable", None)})
                continue
            if finding_id == "mcp.errors":
                # The probe for a capability the profile lacks is a row that says so.
                self.assertEqual(got.pop("missing resource (sample), uuid"), ("not-applicable", None))
            self.assertEqual(got, rows, finding_id)
        self.assertEqual(self.document["platform"]["name"], "ckan")
        self.assertEqual(self.document["mcp"]["walk"], {"tickets": 13, "calls_sent": 13, "pages": 6, "answers_read": 13})
        profile = self.document["mcp"]["profile"]
        self.assertEqual((profile["name"], profile["version"], profile["tools"]), ("ckan-mcp-server", "0.4.147", 3))
        evidence = self.findings["mcp.profile"]["evidence"]
        self.assertEqual((evidence["approved"], evidence["listed_not_approved"]), (3, 17))

    def test_every_call_is_sent_to_the_portal_and_asks_for_json(self):
        self.go()
        self.assertEqual(set(self.seen), {(BASE, "json")})
        self.assertEqual(len(self.seen), 13)
        # The tools that take a query language or another destination are listed, annotated read-only, and not approved.
        approved = set(Profile.load(shipped("ckan-mcp-server")).tools)
        listed = {tool["name"]: tool for tool in listing("ckan-mcp-server")}
        for name in ("ckan_datastore_search_sql", "sparql_query", "ckan_find_portals", "ckan_analyze_datasets"):
            self.assertTrue(listed[name]["annotations"]["readOnlyHint"])
            self.assertNotIn(name, approved)
        self.assertEqual({name for name, _ in self.fake.calls()} - approved, set())

    def test_an_answer_the_server_cut_short_is_not_judged_for_its_rows(self):
        statuses = self.go(truncated=True)
        self.assertEqual(self.rows("mcp.rows"), {R1: ("not-tested", "error"), R2: ("pass", None)})
        self.assertEqual(self.rows("mcp.paging"), {R1: ("not-tested", "no-sample"), R2: ("pass", None)})
        self.assertEqual(self.rows("mcp.consistent-rows"), {R1: ("not-tested", "error"), R2: ("pass", None)})
        self.assertEqual(self.rows("mcp.consistent-total"), BOTH)  # the total is whole even when the rows are not
        self.assertEqual(statuses["mcp.rows"], ("pass", None))


class StageReview(Base):
    """Findings of the stage's security review."""

    def test_a_portal_this_tool_would_not_request_is_not_handed_to_the_server(self):
        from opendata_agent_check.fetcher import Fetcher
        ckan = Profile.load(shipped("ckan-mcp-server"))
        tools = [{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in listing("ckan-mcp-server")]
        # Plain http, and the operator did not allow it: this tool would not fetch the portal, so no call asks a server to.
        fetcher = Fetcher("http://portal.test/", mcp_endpoint="https://mcp.test/mcp", mcp_profile=ckan)
        channel = fetcher.mcp_channel()
        channel.listed(tools)
        with self.assertRaises(mcpbroker.Denied) as refusal:
            channel.authorise("search", {"keyword": "data"})
        self.assertEqual(refusal.exception.reason, "portal-not-requested")
        allowed = Fetcher("http://portal.test/", allow_private=True, mcp_endpoint="https://mcp.test/mcp", mcp_profile=ckan)
        channel = allowed.mcp_channel()
        channel.listed(tools)
        self.assertEqual(channel.authorise("search", {"keyword": "data"})["arguments"]["server_url"], "http://portal.test")
        # A profile that hands no origin over is not affected.
        dkan = Fetcher("http://portal.test/", mcp_endpoint="https://mcp.test/mcp", mcp_profile=Profile.load(shipped("dkan_mcp_server")))
        channel = dkan.mcp_channel()
        channel.listed([{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in listing("dkan_mcp_server")])
        self.assertEqual(channel.authorise("search", {"keyword": "data"})["name"], "search_datasets")

    WHY = "the call was not made: the target URL has a path, and a profile hands a server the portal's origin alone"

    def test_under_a_path_no_tool_is_called_and_each_row_says_why(self):
        from .support import page
        # The portal under the path, and one found at the root of the host when the target had a path.
        for target, routes in (("/data/", fixtures.under("/data", fixtures.ckan_routes, BASE)),
                               ("/home/", dict(fixtures.ckan_routes(BASE), **{"/home/": page()}))):
            with self.subTest(target):
                tools = ckan_tools()
                tools[0].pop("seen")
                statuses = self.check("ckan-mcp-server", tools, routes, sample=None, target=target)
                self.assertEqual(self.fake.calls(), [])
                self.assertEqual((statuses["mcp.tools"], statuses["mcp.profile"]), (("pass", None), ("pass", None)))
                for finding in ("mcp.search", "mcp.dataset", "mcp.schema", "mcp.rows", "mcp.paging", "mcp.errors", "mcp.error-names-columns"):
                    self.assertEqual(statuses[finding], ("not-tested", "error"), finding)
                    # Every row: refused by the grant, with the sentence, or a resource the portal's API refused this client.
                    rows = {(item["status"], item["reason"], item["detail"] if item["reason"] == "error" else None)
                            for item in self.findings[finding]["items"]}
                    self.assertLessEqual(rows, {("not-tested", "error", self.WHY), ("not-tested", "refused-earlier", None),
                                                *([("not-applicable", None, None)] if finding == "mcp.errors" else [])}, finding)  # the probe of a tool the profile lacks
                    self.assertIn(("not-tested", "error", self.WHY), rows, finding)
                    self.assertIn(self.WHY, self.findings[finding]["summary"])
                self.assertEqual(statuses["mcp.sample"], ("not-applicable", None))  # no tool for it: said as before
                report = self.results.report(self.results.document())
                self.assertIn(self.WHY, report)
                self.assertNotIn("portal-not-requested", report)
                self.doCleanups()

    def test_a_portal_stopped_at_the_root_is_said_in_the_word_as_before(self):
        from unittest import mock
        from opendata_agent_check.fetcher import Fetcher
        tools = ckan_tools()
        tools[0].pop("seen")
        with mock.patch.object(Fetcher, "_portal_requested", lambda self, api=True: "portal-not-requested"):
            statuses = self.check("ckan-mcp-server", tools, fixtures.ckan_routes(BASE))
        self.assertEqual((self.fake.calls(), statuses["mcp.search"]), ([], ("not-tested", "error")))
        self.assertIn("the call was not permitted (portal-not-requested)", self.findings["mcp.search"]["summary"])
        self.assertNotIn(self.WHY, self.results.report(self.results.document()))

    def test_a_capability_says_whether_its_call_hands_over_the_portals_origin(self):
        from opendata_agent_check.fetcher import Fetcher
        said = {}
        for name in ("ckan-mcp-server", "dkan_mcp_server"):
            channel = Fetcher("https://portal.test/", mcp_endpoint="https://mcp.test/mcp", mcp_profile=Profile.load(shipped(name))).mcp_channel()
            said[name] = {capability: channel.capability(capability)["origin"] for capability in ("search", "get_dataset", "query_rows", "no_such")}
        self.assertEqual(said, {"ckan-mcp-server": {"search": True, "get_dataset": True, "query_rows": True, "no_such": False},
                                "dkan_mcp_server": dict.fromkeys(("search", "get_dataset", "query_rows", "no_such"), False)})

    def test_a_portal_that_refused_this_client_is_not_handed_to_the_server(self):
        portal = Portal(routes={"/": (403, {"Content-Type": "text/plain"}, b"no"), "/robots.txt": (404, {}, b"")})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint="https://mcp.test/mcp", mcp_profile=Profile.load(shipped("ckan-mcp-server")))
        channel = fetcher.mcp_channel()
        channel.listed([{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in listing("ckan-mcp-server")])
        self.assertEqual(channel.authorise("get_dataset", {"dataset": AIR["id"]})["arguments"]["server_url"], BASE)
        self.assertEqual(fetcher.fetch(BASE + "/", purpose="home").outcome, "refused")
        with self.assertRaises(mcpbroker.Denied) as refusal:
            channel.authorise("search", {"keyword": "data"})
        self.assertEqual(refusal.exception.reason, "portal-not-requested")

    def test_too_many_rows_is_a_failure_whatever_the_server_says_of_them(self):
        from .test_mcp_consistency import Base as Walked, altered, payload, profile, rule
        case = Walked("go")
        doc = rule(profile(), "query_rows", "query_rows", rows="results", total="total_rows", truncated="_truncated")

        def over(document):
            document["results"].append(dict(document["results"][0]))
            document["_truncated"] = True
        try:
            case.go(doc=doc, tools=altered("query_rows", payload(over)))
            rows = {item["key"]: (item["status"], item["reason"]) for item in case.findings["mcp.rows"]["items"]}
        finally:
            case.doCleanups()
        self.assertEqual(rows, {R1: ("fail", None), R2: ("pass", None)})


class Confirmation(Base):
    """Findings of the first confirmation round."""

    def test_a_portal_name_seen_at_an_address_this_tool_refuses_is_not_handed_over(self):
        portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, mcp_endpoint="https://mcp.test/mcp", mcp_profile=Profile.load(shipped("ckan-mcp-server")))
        channel = fetcher.mcp_channel()
        channel.listed([{"name": tool["name"], "inputSchema": tool["inputSchema"]} for tool in listing("ckan-mcp-server")])
        self.assertEqual(fetcher.fetch(BASE + "/", purpose="home").outcome, "fetched")
        channel.authorise("search", {"keyword": "data"})
        # The name now answers with a private address: this tool refuses it, and does not ask a server to go there.
        fetcher.wiring.names["portal.test"] = ["10.0.0.5"]
        self.assertEqual(fetcher.fetch(BASE + "/api/3/action/status_show", purpose="probe").outcome, "blocked-address")
        with self.assertRaises(mcpbroker.Denied) as refusal:
            channel.authorise("search", {"keyword": "data"})
        self.assertEqual(refusal.exception.reason, "portal-not-requested")

    def judged(self, change, **members):
        from .test_mcp_consistency import Base as Walked, altered, payload, profile, rule
        case = Walked("go")
        doc = rule(profile(), "query_rows", "query_rows", truncated="_truncated", **members)
        try:
            case.go(doc=doc, tools=altered("query_rows", payload(change)))
            return {item["key"]: (item["status"], item["detail"]) for item in case.findings["mcp.rows"]["items"]}
        finally:
            case.doCleanups()

    def test_a_partial_answer_still_owes_its_total(self):
        def cut(document):
            del document["total_rows"]
            document["_truncated"] = True
        self.assertEqual(self.judged(cut, rows="results", total="total_rows")[R1], ("fail", "the answer gives no total"))

    def test_too_many_entries_fail_even_when_one_is_not_a_row(self):
        def padded(document):
            document["results"] = document["results"] + ["not a row"]  # six entries; the reader voids the list
            document["_truncated"] = True
        self.assertEqual(self.judged(padded, rows="results", total="total_rows")[R1],
                         ("fail", "more rows came back than the 5 asked for"))
        reading = mcpbroker.read_result({"structuredContent": {"r": [{}, 1, {}]}}, ("structured", {"rows": ("r",)}))
        self.assertEqual((reading.rows, reading.count), (None, 3))
        self.assertIsNone(mcpbroker.read_result({"structuredContent": {"r": "x"}}, ("structured", {"rows": ("r",)})).count)


class SecondRound(Base):
    """Findings of the second confirmation round."""

    def test_a_resource_the_api_refused_is_not_asked_of_the_server(self):
        permits = next(d for d in fixtures.DATASETS if d["resources"][0]["kind"] == "locked")
        locked = permits["resources"][0]["id"]
        self.tools = ckan_tools()
        self.tools[0].pop("seen")
        statuses = self.check("ckan-mcp-server", self.tools, fixtures.ckan_routes(BASE),
                              sample=[{"key": permits["id"], "distributions": [locked]}, SAMPLE[0]])
        # The fake would have answered for it: its table is there.
        self.assertEqual([arguments for _, arguments in self.fake.calls() if arguments.get("resource_id") == locked], [])
        for finding_id in ("mcp.schema", "mcp.rows", "mcp.paging"):
            self.assertEqual(self.rows(finding_id), {locked: ("not-tested", "refused-earlier"), R1: ("pass", None)}, finding_id)
        self.assertEqual(self.rows("api.datastore")[locked], ("refused", "auth-required"))
        self.assertEqual(statuses["mcp.rows"], ("pass", None))
        # Its dataset was read through the API, and is asked about.
        self.assertIn(("ckan_package_show", dict(COMMON, id=permits["id"])), self.fake.calls())

    def test_rows_that_are_not_rows_fail_whatever_the_server_says_of_them(self):
        def odd(document):
            document["results"][1] = "not a row"
            document["_truncated"] = True
        self.assertEqual(Confirmation.judged(self, odd, rows="results", total="total_rows")[R1],
                         ("fail", "the answer holds no rows where the profile says they would be"))

    def test_a_shipped_profile_that_cannot_be_read_is_a_usage_error(self):
        with mock.patch("opendata_agent_check.cli.shipped", side_effect=FileNotFoundError("gone")):
            with self.assertRaises(cli.UrlError) as error:
                cli._profile("dkan_mcp_server")
        self.assertIn("dkan_mcp_server", str(error.exception))


class LastRound(Base):
    """The finding of the third confirmation round."""

    def test_a_refusal_on_any_direct_probe_of_a_resource_counts(self):
        from .test_mcp_consistency import SEARCH
        routes = fixtures.ckan_routes(BASE)
        inner = routes[SEARCH]

        def paged(handler):
            # The first page is public; a later one asks this client for authorisation, as CKAN words it.
            if R1 in handler.path and "offset=1" in handler.path:
                return fixtures.send(handler, *fixtures._ckan_error(403, "Authorization Error", "Access denied: not authorized"))
            return inner(handler)
        routes[SEARCH] = paged
        self.tools = ckan_tools()
        self.tools[0].pop("seen")
        self.check("ckan-mcp-server", self.tools, routes)
        self.assertEqual(self.rows("api.datastore"), BOTH)  # the first query of each was answered
        self.assertEqual(self.findings["api.pagination"]["status"], "refused")
        self.assertEqual([arguments for _, arguments in self.fake.calls() if arguments.get("resource_id") == R1], [])
        self.assertEqual(self.rows("mcp.rows"), {R1: ("not-tested", "refused-earlier"), R2: ("pass", None)})

    def test_what_is_remembered_as_a_refusal(self):
        from types import SimpleNamespace
        from opendata_agent_check.checks import noted
        from opendata_agent_check.model import Got
        run = SimpleNamespace(refused=set())
        ref = lambda key: SimpleNamespace(key=key)
        for key, got in (("a", Got("refused")), ("b", Got("refused", reason="auth-required")),
                         ("c", Got("not-tested", reason="refused-earlier")), ("d", Got("not-tested", reason="budget")),
                         ("e", Got("error")), ("f", Got("ok")), ("g", Got("unsupported"))):
            self.assertIs(noted(run, ref(key), got), got)
        self.assertEqual(run.refused, {"a", "b", "c"})


class OriginFormat(unittest.TestCase):
    """A destination bound to the portal origin may be declared `format: uri`: the one use of `format` the broker takes."""

    def profile(self, schema, source):
        return json.dumps({"format": mcpbroker.FORMAT, "name": "p", "version": "1", "tools": {"t": {
            "input_schema": {"type": "object", "properties": {"server_url": schema, "q": {"type": "string"}}},
            "capabilities": {"search": {"arguments": {"server_url": source, "q": {"from": "keyword"}}}}}}}).encode()

    def test_only_an_origin_binding_and_only_a_uri(self):
        origin = {"bind": "portal-origin"}
        grant = mcpbroker.Grant(Profile.load(self.profile({"type": "string", "format": "uri", "minLength": 1}, origin)), BASE)
        grant.listed([{"name": "t", "inputSchema": {"type": "object", "properties": {
            "server_url": {"type": "string", "format": "uri", "minLength": 1}, "q": {"type": "string"}}}}])
        self.assertEqual(grant.authorise("search", {"keyword": "data"})["arguments"], {"server_url": BASE, "q": "data"})
        Profile.load(self.profile({"type": "string", "format": "url"}, origin))
        for schema, source in (({"type": "string", "format": "hostname"}, origin),  # an origin is not a host name
                               ({"type": "string", "format": "uri", "pattern": "^https://example"}, origin),
                               ({"type": "string", "format": "date"}, origin),
                               ({"type": "string", "format": "uri"}, {"const": "x"})):
            with self.assertRaises(mcpbroker.ProfileError, msg=(schema, source)):
                Profile.load(self.profile(schema, source))
        with self.assertRaises(mcpbroker.ProfileError):  # the same keyword on an argument that is not the origin
            Profile.load(json.dumps({"format": mcpbroker.FORMAT, "name": "p", "version": "1", "tools": {"t": {
                "input_schema": {"type": "object", "properties": {"q": {"type": "string", "format": "uri"}}},
                "capabilities": {"search": {"arguments": {"q": {"from": "keyword"}}}}}}}).encode())


class Shipped(unittest.TestCase):
    def test_each_profile_holds_the_servers_own_schemas(self):
        for name in mcbroker_names():
            with self.subTest(profile=name):
                raw = shipped(name)
                profile = Profile.load(raw)
                self.assertEqual(profile.name, name)
                listed = {tool["name"]: tool for tool in listing(name)}
                document = mcpbroker.loads(raw)
                for tool, entry in document["tools"].items():
                    # By the broker's own comparison: 0.1 and 0.10 are not the same schema.
                    self.assertTrue(mcpbroker.same(entry["input_schema"], listed[tool]["inputSchema"]), tool)
                    self.assertTrue(listed[tool]["annotations"]["readOnlyHint"], tool)
                self.assertTrue(document["notes"])
                # The listing survives the fake's JSON round trip unchanged, so the fake lists what the server listed.
                self.assertTrue(mcpbroker.same(mcpbroker.loads(json.dumps(listing(name)).encode()), listing(name)))

    def test_the_names_are_the_files_in_the_package(self):
        self.assertEqual(sorted(mcpbroker.SHIPPED), sorted(path.stem for path in PACKAGE.glob("*.json")))
        self.assertEqual(sorted(path.name for path in DATA.glob("*-tools.json")), sorted(f"{name}-tools.json" for name in mcpbroker.SHIPPED))
        for word in ("", "../dkan_mcp_server", "dkan_mcp_server.json", "DKAN_MCP_SERVER", "profiles/dkan_mcp_server", None, 5):
            with self.assertRaises(KeyError):
                shipped(word)
        pyproject = (Path(mcpbroker.__file__).parents[2] / "pyproject.toml").read_text()
        self.assertIn('"profiles/*.json"', pyproject)

    def test_nothing_of_the_machine_they_were_captured_on_is_in_them(self):
        for path in list(PACKAGE.glob("*.json")) + list(DATA.glob("*-tools.json")):
            text = path.read_text()
            for local in ("ddev", "localhost", "127.0.0.1", "/Users/", "/home/", "/private/", "/tmp/", "8443", ".local", "192.168.", "10.0."):
                self.assertNotIn(local, text, f"{path.name}: {local}")

    def test_a_name_is_a_shipped_profile_and_a_path_is_a_file(self):
        local = {"format": mcpbroker.FORMAT, "name": "mine", "version": "1", "tools": {"t": {
            "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}},
            "capabilities": {"search": {"arguments": {"q": {"from": "keyword"}}}}}}}
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as directory:
            os.chdir(directory)
            try:
                Path("dkan_mcp_server").write_text(json.dumps(local))  # a file with a shipped profile's name
                self.assertEqual(cli._profile("dkan_mcp_server").sha256, Profile.load(shipped("dkan_mcp_server")).sha256)
                self.assertEqual(cli._profile("./dkan_mcp_server").name, "mine")
                self.assertEqual(cli._profile(os.path.join(directory, "dkan_mcp_server")).name, "mine")
                with self.assertRaises(cli.UrlError):
                    cli._profile("no_such_profile")
            finally:
                os.chdir(before)

    def test_the_option_takes_a_shipped_name(self):
        with tempfile.TemporaryDirectory() as out, mock.patch("opendata_agent_check.cli.Run") as run, \
                mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            cli.main(["check", "https://portal.test/", "--mcp", "https://portal.test/mcp", "--profile", "dkan_mcp_server",
                      "--out", os.path.join(out, "o")])
            fetcher = run.call_args[0][0]
        self.assertEqual(fetcher.mcp_grant_summary()["name"], "dkan_mcp_server")


class Partial(unittest.TestCase):
    def test_a_partial_answer_is_not_judged_for_its_rows(self):
        from .test_mcp_consistency import Base as Walked, altered, payload, profile, rule
        case = Walked("go")
        doc = rule(profile(), "query_rows", "query_rows", rows="results", total="total_rows", truncated="_truncated")

        def cut(document):
            document["_truncated"] = True  # five rows, and the server's word that they are not all of it
        try:
            case.go(doc=doc, tools=altered("query_rows", payload(cut)))
            rows = {item["key"]: (item["status"], item["reason"]) for item in case.findings["mcp.rows"]["items"]}
            paging = {item["key"]: (item["status"], item["reason"]) for item in case.findings["mcp.paging"]["items"]}
        finally:
            case.doCleanups()
        self.assertEqual(rows, {R1: ("not-tested", "error"), R2: ("pass", None)})
        self.assertEqual(paging, {R1: ("not-tested", "no-sample"), R2: ("pass", None)})


def mcbroker_names():
    return mcpbroker.SHIPPED


if __name__ == "__main__":
    unittest.main()
