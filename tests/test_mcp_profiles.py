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
            # As observed on 2026-12-07: the error names the column and does not list the table's, though the
            # tool's output schema has a member for them.
            more = {"available_columns": table["fields"]} if faults.get("lists_columns") else {}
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
    "mcp.error-names-columns": ("fail", None),  # the server's own: its error does not list the columns
    "mcp.consistent-total": ("pass", None), "mcp.consistent-fields": ("pass", None), "mcp.consistent-rows": ("pass", None),
    "mcp.robots": ("pass", None),
}
DKAN_ROWS = {
    "mcp.search": {"search": ("pass", None)}, "mcp.dataset": {AIR["id"]: ("pass", None), BUDGET["id"]: ("pass", None)},
    "mcp.schema": BOTH, "mcp.rows": BOTH, "mcp.sample": BOTH, "mcp.paging": BOTH, "mcp.errors": PROBES,
    "mcp.error-names-columns": {R1: ("fail", None)},
    "mcp.consistent-total": BOTH, "mcp.consistent-fields": BOTH, "mcp.consistent-rows": BOTH,
}


class Base(unittest.TestCase):
    def check(self, name, tools, routes, sample=SAMPLE):
        self.fake = McpFake(tools=tools)
        self.portal = Portal(routes=routes)
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = self.fake.route
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_profile=Profile.load(shipped(name)))
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=sample)).run()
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
        self.assertEqual((profile["name"], profile["version"], profile["tools"]), ("dkan_mcp_server", "git-471f767", 5))
        evidence = self.findings["mcp.profile"]["evidence"]
        self.assertEqual((evidence["approved"], evidence["listed_not_approved"]), (5, 20))
        self.assertEqual(self.findings["mcp.consistent-rows"]["evidence"], {"api_queries": 2, "resources_compared": 2})
        # No tool outside the profile was called.
        self.assertEqual({name for name, _ in self.fake.calls()} - set(Profile.load(shipped("dkan_mcp_server")).tools), set())

    def test_a_server_whose_error_lists_the_columns_passes_that_finding(self):
        statuses = self.go(lists_columns=True)
        self.assertEqual(statuses, dict(DKAN_TABLE, **{"mcp.error-names-columns": ("pass", None)}))

    def test_another_version_of_one_tool_is_not_called(self):
        statuses = self.go(drift="query_datastore")
        self.assertEqual(statuses["mcp.profile"], ("fail", None))
        called = {name for name, _ in self.fake.calls()}
        self.assertEqual(called, {"search_datasets", "get_dataset", "get_datastore_schema", "sample_rows"})
        self.assertEqual(statuses["mcp.rows"], ("not-tested", "mcp-not-ready"))
        self.assertEqual(statuses["mcp.schema"], ("pass", None))
        # What is compared is the input schema: a tool's own description is not part of the approval.
        self.assertEqual(self.go(retitled="query_datastore"), DKAN_TABLE)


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
            for local in ("ddev", "localhost", "127.0.0.1", "/Users/", "/home/", "/private/", "dgoodwin", "http://", "8443"):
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
