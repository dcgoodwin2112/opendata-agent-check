"""Phase 2, stage 5: the walk's answers against the portal API's (C12)."""

import copy
import json
import unittest

from opendata_agent_check import compare, jsonio, mcpbroker
from opendata_agent_check.checks import mcpconsistency
from opendata_agent_check.checks.mcpconsistency import alike
from opendata_agent_check.mcpbroker import Profile, ProfileError
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake, _text
from .support import Portal, make_fetcher
from .test_mcp_walk import AIR, BASE, BUDGET, BY_NAME, R1, R2, SAMPLE, STRING, scripted, walk_tools
from .test_mcp_walk import profile as walk_profile

TOTAL, FIELDS, ROWS = mcpconsistency.FINDINGS
PASS = {R1: ("pass", None), R2: ("pass", None)}
SEARCH = "/api/3/action/datastore_search"
UNTESTED = ("not-tested", "error")


def profile(**changes):
    """The walk's profile, with the operator's statement that rows and schema are comparable with the API's."""
    doc = walk_profile(**changes)
    for tool, capability in (("query_rows", "query_rows"), ("get_schema", "get_schema")):
        doc["tools"][tool]["capabilities"][capability]["comparable"] = True
    return doc


def altered(name, change, only=R1, **faults):
    """The walk's tools, with one tool's successful answers for one resource put through `change`."""
    tools = walk_tools(**faults)
    for tool in tools:
        if tool["name"] == name:
            def handler(args, inner=tool["handler"]):
                result = inner(args)
                plain = name != "query_rows" or (args.get("limit") == 5 and "columns" not in args)
                if args.get("resource_id") != only or result.get("isError") or not plain:
                    return result
                return change(copy.deepcopy(result["structuredContent"]))
            tool["handler"] = handler
    return tools


def payload(change):
    def wrapped(document):
        change(document)
        return _text(document)
    return wrapped


def api_datasets(change, name="air-quality"):
    """The portal fixture with one dataset's first table changed: the API's side of a difference."""
    datasets = copy.deepcopy(fixtures.DATASETS)
    change(next(d for d in datasets if d["name"] == name)["resources"][0]["table"])
    return datasets


def rule(doc, tool, capability, **members):
    """A profile with one capability's result rule replaced."""
    doc["tools"][tool]["capabilities"][capability]["result"] = dict({"source": "structured"}, **members)
    return doc


class Base(unittest.TestCase):
    def go(self, doc=None, sample=SAMPLE, datasets=fixtures.DATASETS, tools=None, hook=None, routes=None, paired=True, route=None,
           **faults):
        self.fake = McpFake(tools=tools if tools is not None else walk_tools(**faults))
        self.portal = Portal(routes=routes if routes is not None else fixtures.ckan_routes(BASE, datasets=datasets))
        self.addCleanup(self.portal.close)
        self.portal.routes["/mcp"] = route or self.fake.route
        if hook is not None:
            hook(self.portal.routes)
        loaded = Profile.load(json.dumps(doc if doc is not None else profile()).encode()) if paired else None
        self.fetcher = make_fetcher(self.portal, mcp_endpoint=BASE + "/mcp", mcp_profile=loaded)
        self.results = Results(self.fetcher, target=BASE + "/")
        self.run_ = Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=sample))
        self.run_.run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {f["id"]: f for f in self.document["findings"]}
        return {name: (self.findings[name]["status"], self.findings[name]["reason"]) for name in mcpconsistency.FINDINGS}

    def rows(self, finding_id):
        return {item["key"]: (item["status"], item["reason"]) for item in self.findings[finding_id]["items"]}

    def detail(self, finding_id, key=R1):
        return next(item["detail"] for item in self.findings[finding_id]["items"] if item["key"] == key)

    def written(self):
        return json.dumps(self.document) + self.results.report(self.document) + self.fetcher.log.dumps()

    def asked(self, resource=R1):
        """How many times the API was asked for the first five rows of a resource (once by `api.datastore`)."""
        return sum(1 for path in self.portal.paths() if path.startswith(SEARCH) and resource in path and "limit=5" in path
                   and "offset=0" in path and "fields=" not in path)


def nth(path_part, number, answer):
    """A hook: the `number`th plain first-page query for a resource is answered by `answer(handler)`."""
    def hook(routes):
        inner, seen = routes[SEARCH], []

        def serve(handler):
            if path_part in handler.path and "limit=5" in handler.path and "fields=" not in handler.path:
                seen.append(1)
                if len(seen) == number:
                    return answer(handler)
            return inner(handler)
        routes[SEARCH] = serve
    return hook


class Agreement(Base):
    def test_a_server_that_agrees_with_the_api(self):
        statuses = self.go()
        self.assertEqual(set(statuses.values()), {("pass", None)})
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), PASS, finding_id)
        # One API query per resource for the purpose, of the walk's first-page shape, beside the one `api.datastore` made.
        self.assertEqual((self.asked(R1), self.asked(R2)), (2, 2))
        log = self.fetcher.log.entries
        cited = [entry for entry in log if entry["seq"] in self.findings[ROWS]["requests"]]
        self.assertEqual([entry["purpose"] for entry in cited], ["mcp:tools/call"] * 4 + ["datastore-query"] * 2)
        # ... after everything sent to the MCP endpoint.
        self.assertGreater(min(e["seq"] for e in cited if e["purpose"] == "datastore-query"),
                           max(e["seq"] for e in log if e["purpose"].startswith("mcp:")))
        self.assertEqual(self.findings[TOTAL]["evidence"], {"api_queries": 2, "resources_compared": 2})
        self.assertEqual(self.detail(TOTAL), "both give 7")
        self.assertIn("2 of 2 sampled resources returned the same first rows", self.findings[ROWS]["summary"])
        # No tool call was added: the walk's sixteen.
        self.assertEqual(len(self.fake.calls()), 16)

    def test_the_platform_row_number_is_not_a_column_of_the_table(self):
        # The CKAN API adds `_id` to every row. A server that passes it on agrees; so does one that leaves it out.
        def numbered(document):
            document["results"] = [dict(row, _id=n) for n, row in enumerate(document["results"], 1)]
        self.assertEqual(set(self.go(tools=altered("query_rows", payload(numbered))).values()), {("pass", None)})

        def described(document):
            document["columns"].insert(0, {"name": "_id"})
        self.assertEqual(set(self.go(tools=altered("get_schema", payload(described))).values()), {("pass", None)})
        # Passed on with other numbers, it is a value that differs.
        def renumbered(document):
            document["results"] = [dict(row, _id=n + 10) for n, row in enumerate(document["results"], 1)]
        statuses = self.go(tools=altered("query_rows", payload(renumbered)))
        self.assertEqual((statuses[ROWS], statuses[FIELDS]), (("fail", None), ("pass", None)))


class Totals(Base):
    def test_a_total_that_differs_names_the_resource(self):
        def more(document):
            document["total_rows"] += 1
        statuses = self.go(tools=altered("query_rows", payload(more)))
        self.assertEqual(statuses, {TOTAL: ("fail", None), FIELDS: ("pass", None), ROWS: ("pass", None)})
        self.assertEqual(self.rows(TOTAL), {R1: ("fail", None), R2: ("pass", None)})
        self.assertEqual(self.detail(TOTAL), "the MCP server's total is larger than the API's 7")

    def test_totals_are_compared_only_when_both_sides_give_one(self):
        self.assertEqual(self.go(no_total=True)[TOTAL], UNTESTED)
        self.assertEqual(self.go(doc=rule(profile(), "query_rows", "query_rows", rows="results"))[TOTAL], UNTESTED)
        self.assertEqual(self.rows(ROWS), PASS)

        def no_total(handler):
            table = AIR["resources"][0]["table"]
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "records": table["rows"][:5]}))
        statuses = self.go(hook=nth(R1, 2, no_total))
        self.assertEqual(self.rows(TOTAL), {R1: UNTESTED, R2: ("pass", None)})
        self.assertEqual((self.detail(TOTAL), statuses[ROWS]), ("the API gave no total", ("pass", None)))


class Fields(Base):
    def test_described_names_that_differ(self):
        def added(document):
            document["columns"].append({"name": "planted_extra_column"})
        statuses = self.go(tools=altered("get_schema", payload(added)))
        self.assertEqual(statuses, {TOTAL: ("pass", None), FIELDS: ("fail", None), ROWS: ("pass", None)})
        self.assertEqual(self.rows(FIELDS), {R1: ("fail", None), R2: ("pass", None)})
        self.assertEqual(self.detail(FIELDS), "0 name(s) described only from the API, 1 only from the MCP server")
        self.assertNotIn("planted_extra_column", self.written())

        def dropped(document):
            document["columns"].pop()
        self.go(tools=altered("get_schema", payload(dropped)))
        self.assertEqual(self.detail(FIELDS), "1 name(s) described only from the API, 0 only from the MCP server")

    def test_a_column_one_side_leaves_out_of_its_rows(self):
        # Every MCP row lacks a column the schemas both name: the rows agree on what both hold, the fields do not.
        def narrower(document):
            for row in document["results"]:
                del row["taken"]
        statuses = self.go(tools=altered("query_rows", payload(narrower)))
        self.assertEqual((statuses[ROWS], statuses[FIELDS]), (("pass", None), ("fail", None)))
        self.assertEqual(self.detail(FIELDS), "1 name(s) in the rows only from the API, 0 only from the MCP server")

    def test_a_column_missing_from_one_row_is_a_row_that_differs(self):
        def holed(document):
            del document["results"][1]["taken"]
        statuses = self.go(tools=altered("query_rows", payload(holed)))
        self.assertEqual((statuses[ROWS], statuses[FIELDS]), (("fail", None), ("pass", None)))
        self.assertEqual(self.detail(ROWS), "1 of 5 rows differ")

    def test_without_a_schema_answer_the_rows_columns_are_compared(self):
        doc = rule(profile(), "get_schema", "get_schema")
        self.assertEqual(self.go(doc=doc)[FIELDS], ("pass", None))

        def narrower(document):
            for row in document["results"]:
                del row["taken"]
        self.assertEqual(self.go(doc=doc, tools=altered("query_rows", payload(narrower)))[FIELDS], ("fail", None))
        # Neither a schema nor rows to read names from.
        doc = rule(doc, "query_rows", "query_rows", total="total_rows")
        self.assertEqual(self.go(doc=doc), {TOTAL: ("pass", None), FIELDS: UNTESTED, ROWS: UNTESTED})


class Rows(Base):
    def test_rows_that_differ(self):
        def changed(table):
            table["rows"][2]["reading"] = "another-value"
        statuses = self.go(datasets=api_datasets(changed))
        self.assertEqual(statuses, {TOTAL: ("pass", None), FIELDS: ("pass", None), ROWS: ("fail", None)})
        self.assertEqual(self.rows(ROWS), {R1: ("fail", None), R2: ("pass", None)})
        self.assertEqual(self.detail(ROWS), "1 of 5 rows differ")
        self.assertNotIn("another-value", self.written())

        def reordered(document):
            document["results"].reverse()
        self.go(tools=altered("query_rows", payload(reordered)))
        self.assertEqual(self.detail(ROWS), "4 of 5 rows differ")

        def fewer(document):
            document["results"].pop()
        self.go(tools=altered("query_rows", payload(fewer)))
        self.assertEqual((self.rows(ROWS)[R1], self.detail(ROWS)), (("fail", None), "the MCP server returned 4 row(s) and the API 5"))

        def strangers(document):
            document["results"] = [{"other": 1} for _ in document["results"]]
        self.go(tools=altered("query_rows", payload(strangers)))
        self.assertEqual(self.detail(ROWS), "the two sides' rows have no column in common")

    def test_numbers_are_compared_by_value_and_text_is_not_a_number(self):
        def numbers(table):
            for n, row in enumerate(table["rows"]):
                row["reading"] = n + 0.5 if n else 1
        api = api_datasets(numbers)

        def whole(document):
            for n, row in enumerate(document["results"]):
                row["reading"] = n + 0.5 if n else 1.0  # 1.0 where the API writes 1
        self.assertEqual(self.go(datasets=api, tools=altered("query_rows", payload(whole)))[ROWS], ("pass", None))

        def texts(document):
            for n, row in enumerate(document["results"]):
                row["reading"] = str(n + 0.5) if n else "1"
        self.assertEqual(self.go(datasets=api, tools=altered("query_rows", payload(texts)))[ROWS], ("fail", None))
        self.assertEqual(self.detail(ROWS), "5 of 5 rows differ in type only (text on one side, a number or a boolean on the other)")

        def off(document):
            texts(document)
            document["results"][0]["reading"] = "2"
        self.go(datasets=api, tools=altered("query_rows", payload(off)))
        self.assertEqual(self.detail(ROWS), "5 of 5 rows differ")

    def test_decimals_are_compared_as_they_were_written(self):
        def both(text):
            return jsonio.loads(text, exact=True), mcpbroker.loads(text)
        api, mcp = both(b'{"a": [0.10000000000000001, {"b": 1e2}], "c": 1.50}')
        self.assertTrue(alike(api, mcp))
        self.assertTrue(alike(mcp, mcpbroker.loads(b'{"a": [0.10000000000000001, {"b": 100}], "c": 1.5}')))
        # Two numbers one float cannot tell apart are still two numbers, at any depth.
        self.assertFalse(alike(jsonio.loads(b'{"a": [{"b": 0.1}]}', exact=True), mcpbroker.loads(b'{"a": [{"b": 0.10000000000000001}]}')))
        self.assertEqual(float(jsonio.loads(b"0.10000000000000001", exact=True)), 0.1)
        for a, b in ((True, 1), (False, 0), (None, 0), ("1", 1), ([1], 1), ({"a": 1}, {"a": 1, "b": None}), ([1, 2], [1]), (None, "")):
            self.assertFalse(alike(a, b), (a, b))
            self.assertFalse(alike(b, a), (a, b))
        self.assertTrue(alike("1.0", 1, loose=True))
        self.assertTrue(alike(True, "true", loose=True))
        self.assertFalse(alike("2", 1, loose=True))
        self.assertFalse(alike(None, "None", loose=True))
        # A number too large to write out is compared, not expanded.
        exact = lambda text: jsonio.loads(text, exact=True)
        self.assertFalse(alike(exact(b"1e999999999"), "1", loose=True))
        self.assertFalse(alike("1e999999999", 1, loose=True))
        self.assertTrue(alike(exact(b"1e400"), exact(b"10e399")))
        self.assertFalse(alike(exact(b"1e400"), exact(b"1e401")))
        deep = current = []
        for _ in range(100):
            current.append([])
            current = current[0]
        with self.assertRaises(mcpconsistency._TooDeep):
            alike(deep, copy.deepcopy(deep))


class Evidence(Base):
    """Missing or truncated evidence is not judged."""

    def test_more_rows_than_were_asked_for(self):
        def extra(document):
            document["results"].append(dict(document["results"][0]))
        statuses = self.go(tools=altered("query_rows", payload(extra)))
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})
        self.assertEqual((statuses[TOTAL], statuses[FIELDS]), (("pass", None), ("pass", None)))

        def seven(handler):
            table = AIR["resources"][0]["table"]
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "records": table["rows"],
                                                       "total": 7}))
        self.go(hook=nth(R1, 2, seven))
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})
        self.assertIn("the API sent more rows than were asked for", self.detail(ROWS))
        self.assertEqual(self.rows(FIELDS)[R1], ("pass", None))  # the described names are still compared

        def odd(handler):
            table = AIR["resources"][0]["table"]
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "total": 7,
                                                       "records": table["rows"][:4] + ["not a row"]}))
        self.go(hook=nth(R1, 2, odd))
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})

    def test_a_resource_the_portal_says_is_not_in_its_datastore(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        next(d for d in datasets if d["name"] == "budget")["resources"][0]["kind"] = "file"
        self.go(datasets=datasets)
        self.assertEqual(self.findings["mcp.rows"]["status"], "pass")  # the MCP server answers for it all the same
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), {R1: ("pass", None), R2: UNTESTED}, finding_id)
        self.assertEqual((self.asked(R2), self.findings[ROWS]["evidence"]["api_queries"]), (0, 1))

    def test_an_answer_that_says_it_is_partial(self):
        doc = rule(profile(), "query_rows", "query_rows", rows="results", total="total_rows", truncated="_truncated")

        def partial(document):
            document["results"] = document["results"][:3]
            document["_truncated"] = True
        statuses = self.go(doc=doc, tools=altered("query_rows", payload(partial)))
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})
        self.assertEqual((statuses[TOTAL], self.rows(FIELDS)[R1]), (("pass", None), ("pass", None)))

        def whole(document):
            document["_truncated"] = False
        self.go(doc=doc, tools=altered("query_rows", payload(whole)))
        self.assertEqual(self.rows(ROWS), PASS)
        # Anything there but false is taken as the marker.
        reading = mcpbroker.read_result({"structuredContent": {"results": [], "_truncated": "yes"}},
                                        Profile.load(json.dumps(doc).encode()).tools["query_rows"].results["query_rows"])
        self.assertTrue(reading.truncated)
        with self.assertRaises(ProfileError):
            Profile.load(json.dumps(rule(profile(), "query_rows", "query_rows", truncated=5)).encode())

    def test_nothing_on_the_mcp_side_means_no_api_query(self):
        def failed(document):
            # An error that carries what a success would: it is still no evidence.
            return _text(dict(document, error="no"), error=True)
        tools = altered("query_rows", failed)
        for tool, inner in zip(tools, altered("get_schema", failed)):
            if tool["name"] == "get_schema":
                tool["handler"] = inner["handler"]
        self.go(tools=tools)
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), {R1: UNTESTED, R2: ("pass", None)}, finding_id)
        self.assertEqual((self.asked(R1), self.asked(R2), self.findings[ROWS]["evidence"]["api_queries"]), (1, 2, 1))
        # Answers that can be read and hold nothing the rules point to.
        doc = rule(rule(profile(), "query_rows", "query_rows"), "get_schema", "get_schema")
        self.assertEqual(set(self.go(doc=doc).values()), {UNTESTED})
        self.assertEqual((self.asked(R1), self.asked(R2)), (1, 1))
        # A schema alone is worth one query.
        doc = rule(profile(), "query_rows", "query_rows")
        self.assertEqual(self.go(doc=doc), {TOTAL: UNTESTED, FIELDS: ("pass", None), ROWS: UNTESTED})
        self.assertEqual(self.asked(R1), 2)

    def test_an_api_query_that_was_refused(self):
        def refuse(handler):
            fixtures.send(handler, 403, b"no", "text/plain")
        statuses = self.go(hook=nth(R1, 2, refuse))
        self.assertEqual(set(statuses.values()), {("not-tested", "refused-earlier")})
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), {R1: ("not-tested", "refused-earlier"), R2: ("not-tested", "refused-earlier")})
        self.assertEqual(self.asked(R2), 1)  # the origin had refused: nothing more was sent

    def test_an_api_query_that_was_redirected(self):
        def elsewhere(handler):
            fixtures.send(handler, 302, b"", "text/plain", {"Location": f"{SEARCH}?resource_id={R2}&limit=5&offset=0&include_total=true"})
        self.go(hook=nth(R1, 2, elsewhere))
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), {R1: UNTESTED, R2: ("pass", None)}, finding_id)
        self.assertIn("not one plain answer", self.detail(ROWS))

    def test_an_api_error_read_as_an_empty_table(self):
        parks = BY_NAME["parks"]
        empty = parks["resources"][0]["id"]
        statuses = self.go(routes=fixtures.dkan_routes(BASE), sample=[{"key": parks["id"], "distributions": [empty]}])
        # The MCP server says 0 rows; DKAN's API said only that the table holds no data.
        self.assertEqual(self.findings["mcp.rows"]["status"], "pass")
        self.assertEqual(set(statuses.values()), {UNTESTED})
        self.assertIn("an error read as an empty table", self.detail(TOTAL, empty))

    def test_names_taken_from_a_first_row_are_not_a_schema(self):
        table = AIR["resources"][0]["table"]
        sparse = [dict(row) for row in table["rows"]]
        del sparse[0]["taken"]

        def unschemed(routes):
            routes[f"/api/1/datastore/query/{R1}"] = fixtures.route(lambda query: (200, {
                "results": sparse[int(query.get("offset", [0])[0]):][:int(query.get("limit", [5])[0])], "count": len(sparse)}))

        def same(document):
            del document["results"][0]["taken"]
        statuses = self.go(routes=fixtures.dkan_routes(BASE), hook=unschemed, tools=altered("query_rows", payload(same)))
        self.assertEqual(self.rows(FIELDS)[R1], ("pass", None))
        self.assertEqual(statuses[ROWS], ("pass", None))


class Unmatched(Base):
    def test_a_resource_with_no_identifier_is_unmatched_and_not_asked_about(self):
        datasets = copy.deepcopy(fixtures.DATASETS)
        only = [d for d in datasets if d["name"] == "air-quality"]
        routes = fixtures.ckan_routes(BASE, datasets=only)
        served = fixtures._local(BASE, {}, only)[0][0]

        def nameless(query):
            # The portal's metadata with the resources' identifiers taken out.
            package = fixtures._ckan_package(served)
            for resource in package["resources"]:
                del resource["id"]
            return fixtures._ckan_ok(package)
        routes["/api/3/action/package_show"] = fixtures.route(nameless)
        statuses = self.go(routes=routes, sample=None)
        self.assertEqual(set(statuses.values()), {("not-tested", "unmatched")})
        (key, row), = self.rows(ROWS).items()
        self.assertTrue(key.endswith("(unmatched)"))
        self.assertEqual((row, self.findings[ROWS]["evidence"]["api_queries"]), (("not-tested", "unmatched"), 0))
        self.assertEqual([name for name, _ in self.fake.calls() if name == "query_rows"], [])

    def test_a_distribution_the_saved_sample_named_that_is_gone(self):
        gone = "0000ffff-0000-4000-8000-00000000ffff"
        statuses = self.go(sample=[{"key": AIR["id"], "distributions": [gone]}, SAMPLE[1]])
        self.assertEqual(self.rows(ROWS), {gone: ("not-tested", "missing"), R2: ("pass", None)})
        self.assertEqual(statuses[ROWS], ("pass", None))

    def test_no_walk_and_no_sample(self):
        statuses = self.go(paired=False)
        self.assertEqual(set(statuses.values()), {("not-applicable", None)})
        self.assertEqual(self.asked(R1), 1)
        statuses = self.go(route=scripted(lambda m: (500, {}, None)))
        self.assertEqual(set(statuses.values()), {("not-tested", "mcp-not-ready")})
        self.assertEqual(self.asked(R1), 1)
        statuses = self.go(routes={}, sample=None)
        self.assertEqual(set(statuses.values()), {("not-tested", "no-sample")})


class Shape(Base):
    """Like with like: a call is compared only on the profile's statement that it asks what the API query asks."""

    def test_nothing_is_compared_without_the_profiles_statement(self):
        statuses = self.go(doc=walk_profile())
        self.assertEqual(self.findings["mcp.rows"]["status"], "pass")
        self.assertEqual(set(statuses.values()), {UNTESTED})
        self.assertIn("does not state that this tool's call is comparable", self.detail(ROWS))
        self.assertEqual((self.asked(R1), self.findings[ROWS]["evidence"]), (1, {"api_queries": 0, "resources_compared": 0}))
        # Stated for the rows alone: the described names are not compared, the rows' columns are.
        doc = walk_profile()
        doc["tools"]["query_rows"]["capabilities"]["query_rows"]["comparable"] = True

        def added(document):
            document["columns"].append({"name": "planted_extra_column"})
        self.assertEqual(set(self.go(doc=doc, tools=altered("get_schema", payload(added))).values()), {("pass", None)})
        # Stated for the schema alone.
        doc = walk_profile()
        doc["tools"]["get_schema"]["capabilities"]["get_schema"]["comparable"] = True
        self.assertEqual(self.go(doc=doc), {TOTAL: UNTESTED, FIELDS: ("pass", None), ROWS: UNTESTED})
        self.assertEqual(self.asked(R1), 2)
        doc["tools"]["get_schema"]["capabilities"]["get_schema"]["comparable"] = "yes"
        with self.assertRaises(ProfileError):
            Profile.load(json.dumps(doc).encode())

    def test_the_first_page_is_asked_for_from_offset_zero(self):
        self.go()
        self.assertIn(("query_rows", {"resource_id": R1, "limit": 5, "offset": 0}), self.fake.calls())
        # A server that starts elsewhere when asked for offset 0 is a difference, not a pass.
        def shifted(document):
            table = AIR["resources"][0]["table"]
            document["results"] = table["rows"][1:6]
        self.assertEqual(self.go(tools=altered("query_rows", payload(shifted)))[ROWS], ("fail", None))


class StageReview(Base):
    """Findings of the stage's security review, each reproduced here."""

    def test_only_the_comparison_query_keeps_decimal_text(self):
        # Ordinary portal traffic is parsed as before: a decimal is a plain float, with no text held beside it.
        self.assertIs(type(jsonio.loads(b"[0.5]")[0]), float)
        self.assertEqual(jsonio.loads(b"[0.10000000000000001]", exact=True)[0].text, "0.10000000000000001")
        self.go()
        kept = [value for got in self.run_.queries.values() for row in got.value.rows for value in row.values()]
        self.assertFalse([value for value in kept if isinstance(value, jsonio.Written)])

        # An answer too large to hold with its decimals' text is not compared.
        def large(handler):
            table = AIR["resources"][0]["table"]
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "total": 7,
                                                       "records": table["rows"][:5], "padding": "x" * (1024 * 1024)}))
        self.go(hook=nth(R1, 2, large))
        for finding_id in mcpconsistency.FINDINGS:
            self.assertEqual(self.rows(finding_id), {R1: UNTESTED, R2: ("pass", None)}, finding_id)

    def test_an_empty_schema_answer_is_an_answer(self):
        def emptied(document):
            document["columns"] = []
        self.go(tools=altered("get_schema", payload(emptied)))
        self.assertEqual(self.rows(FIELDS), {R1: ("fail", None), R2: ("pass", None)})
        self.assertEqual(self.detail(FIELDS), "3 name(s) described only from the API, 0 only from the MCP server")

    def test_a_difference_in_type_only_is_between_a_text_and_what_it_writes(self):
        exact = lambda text: jsonio.loads(text, exact=True)
        for a, b in (("01", "1"), ("1", "1"), ("1.0", "1"), ("a", "a"), ("true", "True")):
            self.assertEqual(alike(a, b, loose=True), a == b, (a, b))
        self.assertTrue(alike("01", 1, loose=True))
        self.assertTrue(alike(1.5, "1.50", loose=True))
        self.assertFalse(alike("0.1000000000000000000000000000000001", exact(b"0.1"), loose=True))
        self.assertFalse(alike(exact(b"0.1000000000000000000000000000000001"), "0.1", loose=True))
        self.assertTrue(alike("0" * 63 + "1", 1, loose=True))
        self.assertFalse(alike("0" * 64 + "1", 1, loose=True))  # a longer text is not weighed as a number
        self.assertFalse(alike("1", True, loose=True))
        self.assertFalse(alike("1", None, loose=True))
        self.assertFalse(alike("[1]", [1], loose=True))

    def test_an_offset_the_tool_does_not_take_as_zero(self):
        from_one = {"type": "integer", "minimum": 1}
        tools = walk_tools()
        tools[3]["inputSchema"]["properties"]["offset"] = dict(from_one)
        doc = profile()
        doc["tools"]["query_rows"]["input_schema"]["properties"]["offset"] = dict(from_one)
        statuses = self.go(doc=doc, tools=tools)
        # The first page is still asked for, without the offset; what it starts from is then the server's default.
        self.assertIn(("query_rows", {"resource_id": R1, "limit": 5}), self.fake.calls())
        self.assertEqual(self.findings["mcp.rows"]["status"], "pass")
        self.assertEqual(self.document["mcp"]["walk"]["calls_sent"], 16)
        self.assertEqual(statuses[TOTAL], ("pass", None))  # compared on the profile's statement, offset said or not

    def test_only_false_clears_a_truncation_marker(self):
        doc = rule(profile(), "query_rows", "query_rows", rows="results", truncated="meta.partial")
        read = lambda meta: mcpbroker.read_result({"structuredContent": {"results": [], "meta": meta}},
                                                  Profile.load(json.dumps(doc).encode()).tools["query_rows"].results["query_rows"])
        for marker in (None, 0, 0.0, "", [], True, "false"):
            self.assertTrue(read({"partial": marker}).truncated, repr(marker))
        self.assertFalse(read({"partial": False}).truncated)
        self.assertFalse(read({}).truncated)
        self.assertFalse(read("no such object").truncated)

    def test_an_api_page_shorter_than_what_exists(self):
        table = AIR["resources"][0]["table"]
        sparse = {name: value for name, value in table["rows"][0].items() if name != "taken"}  # one row need not hold every column

        def capped(**said):
            def answer(handler):
                fixtures.send(handler, *fixtures._ckan_ok(dict({"fields": [{"id": c} for c in table["fields"]], "records": [sparse]},
                                                               **said)))
            return answer
        # By the total it gives, and by the limit it says it applied.
        for said in ({"total": 7}, {"limit": 1}):
            statuses = self.go(hook=nth(R1, 2, capped(**said)))
            self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)}, said)
            self.assertIn("fewer rows than it says exist", self.detail(ROWS))
            # The described names are still compared; the columns of one sparse row are not set against five rows'.
            self.assertEqual(self.rows(FIELDS)[R1], ("pass", None), said)
        self.assertEqual(self.go(hook=nth(R1, 2, capped(total=7)))[TOTAL], ("pass", None))

        def one(document):
            document["results"] = document["results"][:1]
        self.go(hook=nth(R1, 2, capped(total=7)), tools=altered("query_rows", payload(one)))
        self.assertEqual(self.rows(ROWS)[R1], UNTESTED)  # one matching row is not five

    def test_the_dkan_comparison_query_is_exact_and_bounded(self):
        table = AIR["resources"][0]["table"]
        seen = []

        def padded(routes):
            path = f"/api/1/datastore/query/{R1}"
            inner = routes[path]

            def serve(handler):
                if "limit=5" in handler.path:
                    seen.append(1)
                    if len(seen) == 2:
                        return fixtures.send(handler, 200, {"results": table["rows"][:5], "count": 7, "padding": "x" * (1024 * 1024)})
                return inner(handler)
            routes[path] = serve
        self.go(routes=fixtures.dkan_routes(BASE), hook=padded)
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.rows(ROWS), {R1: UNTESTED, R2: ("pass", None)})

    def test_a_platform_row_number_alone_is_not_a_shared_column(self):
        def numbers_only(document):
            document["results"] = [{"_id": n} for n in range(1, 6)]
        self.go(tools=altered("query_rows", payload(numbers_only)))
        self.assertEqual(self.rows(ROWS)[R1], ("fail", None))
        self.assertEqual(self.detail(ROWS), "the two sides' rows have no column in common")


class Confirmation(Base):
    """Findings of the confirmation rounds, each reproduced here."""

    def test_the_mcp_servers_total_is_not_written(self):
        # A server chooses what it calls a total: its own session id, say.
        def echoed(document):
            document["total_rows"] = 918273645
        self.go(tools=altered("query_rows", payload(echoed)))
        self.assertEqual(self.rows(TOTAL)[R1], ("fail", None))
        self.assertEqual(self.detail(TOTAL), "the MCP server's total is larger than the API's 7")
        self.assertNotIn("918273645", self.written())

        def fewer(document):
            document["total_rows"] = 6
        self.go(tools=altered("query_rows", payload(fewer)))
        self.assertEqual(self.detail(TOTAL), "the MCP server's total is smaller than the API's 7")
        self.go()
        self.assertEqual(self.detail(TOTAL), "both give 7")

    def test_an_api_schema_that_describes_no_column_is_compared(self):
        def bare(handler):
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": "_id", "type": "int"}], "records": [], "total": 0}))

        def emptied(document):
            document["results"], document["total_rows"] = [], 0
        # The MCP server's schema still names three columns of a table the API says has none.
        self.go(hook=nth(R1, 2, bare), tools=altered("query_rows", payload(emptied)))
        self.assertEqual(self.rows(FIELDS)[R1], ("fail", None))
        self.assertEqual(self.detail(FIELDS), "0 name(s) described only from the API, 3 only from the MCP server")

    def test_dkans_described_names_are_compared(self):
        def added(document):
            document["columns"].append({"name": "planted_extra_column"})
        self.go(routes=fixtures.dkan_routes(BASE), tools=altered("get_schema", payload(added)))
        self.assertEqual(self.rows(FIELDS), {R1: ("fail", None), R2: ("pass", None)})

    def test_an_api_schema_that_was_not_kept_whole_is_not_compared(self):
        table = AIR["resources"][0]["table"]

        def overlong(handler):
            names = table["fields"][:2] + ["n" * 501]  # a name the adapter does not keep
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": name} for name in names], "records": table["rows"][:5],
                                                       "total": 7}))

        def two(document):
            document["columns"] = document["columns"][:2]
        doc = rule(profile(), "query_rows", "query_rows", total="total_rows")  # no rows to fall back on
        self.go(doc=doc, hook=nth(R1, 2, overlong), tools=altered("get_schema", payload(two)))
        self.assertEqual(self.rows(FIELDS), {R1: UNTESTED, R2: ("pass", None)})


class LastRound(Base):
    """Findings of the third confirmation round."""

    def test_a_total_the_api_says_it_estimated_is_not_compared(self):
        table = AIR["resources"][0]["table"]

        def estimated(handler):
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "records": table["rows"][:5],
                                                       "total": 9, "total_was_estimated": True}))
        statuses = self.go(hook=nth(R1, 2, estimated))
        self.assertEqual(self.rows(TOTAL), {R1: UNTESTED, R2: ("pass", None)})
        self.assertEqual(self.detail(TOTAL), "the API's total is an estimate")
        self.assertEqual((self.rows(ROWS)[R1], self.rows(FIELDS)[R1]), (("pass", None), ("pass", None)))

    def test_row_columns_are_compared_only_over_pages_of_one_length(self):
        def noted(table):
            table["rows"][4]["note"] = "only the fifth row holds this"

        def fewer(document):
            document["results"].pop()
        self.go(datasets=api_datasets(noted), tools=altered("query_rows", payload(fewer)))
        self.assertEqual((self.rows(ROWS)[R1], self.rows(FIELDS)[R1]), (("fail", None), ("pass", None)))

    def test_pages_with_no_column_of_the_table_do_not_pass(self):
        def numbers(handler):
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": "_id"}], "records": [{"_id": n} for n in range(1, 6)],
                                                       "total": 5}))

        def hollow(document):
            document["results"], document["total_rows"] = [{} for _ in range(5)], 5
        self.go(hook=nth(R1, 2, numbers), tools=altered("query_rows", payload(hollow)))
        self.assertEqual(self.rows(ROWS)[R1], ("fail", None))
        self.assertEqual(self.detail(ROWS), "the two sides' rows have no column in common")
        # Two empty pages hold nothing that differs.
        def none(handler):
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": "_id"}], "records": [], "total": 0}))

        def emptied(document):
            document["results"], document["total_rows"] = [], 0
        self.go(hook=nth(R1, 2, none), tools=altered("query_rows", payload(emptied)))
        self.assertEqual((self.rows(ROWS)[R1], self.detail(ROWS)), (("pass", None), "0 row(s) are the same"))


class PhaseEnd(Base):
    """Findings of the phase-end passes."""

    def test_row_columns_are_not_compared_on_a_page_the_api_cut_short(self):
        table = AIR["resources"][0]["table"]

        def capped(handler):
            fixtures.send(handler, *fixtures._ckan_ok({"fields": [{"id": c} for c in table["fields"]], "records": table["rows"][:1],
                                                       "total": 7, "limit": 1}))

        def one(document):
            document["results"] = document["results"][:1]
        doc = rule(profile(), "get_schema", "get_schema")  # no described names: only the rows could say
        self.go(doc=doc, hook=nth(R1, 2, capped), tools=altered("query_rows", payload(one)))
        self.assertEqual(self.rows(FIELDS), {R1: UNTESTED, R2: ("pass", None)})
        self.assertEqual(self.rows(ROWS)[R1], UNTESTED)


class Quiet(Base):
    def test_nothing_of_an_answer_reaches_the_api_or_the_files(self):
        def planted(document):
            for row in document["results"]:
                row["reading"] = "PLANTED-ROW-VALUE"
            document["results"][0]["PLANTED-COLUMN"] = "x"
        self.go(tools=altered("query_rows", payload(planted)))
        self.assertEqual(self.rows(ROWS)[R1], ("fail", None))
        self.assertNotIn("PLANTED", " ".join(self.portal.paths()))
        self.assertNotIn("PLANTED", self.written())
        self.assertNotIn("station-1", self.written())


class Compared(Base):
    def test_consistency_is_compared_like_the_walk(self):
        self.go()
        before = self.document

        def changed(table):
            table["rows"][2]["reading"] = "another-value"
        self.go(datasets=api_datasets(changed))
        result = compare.compare(before, self.document)
        self.assertEqual([(e["id"], e["before"], e["after"]) for e in result["changed"]], [(ROWS, "pass", "fail")])
        # A listing against a walk, and another sample: coverage.
        self.go(tools=[dict(tool, inputSchema=dict(tool["inputSchema"], title="changed")) for tool in walk_tools()])
        result = compare.compare(before, self.document)
        self.assertEqual({e["id"] for e in result["changed"]}, {"mcp.profile"})
        self.assertTrue(set(mcpconsistency.FINDINGS) <= {e["id"] for e in result["coverage"]})
        self.go(sample=[SAMPLE[1]], datasets=api_datasets(changed, "budget"))
        result = compare.compare(before, self.document)
        self.assertEqual([e["id"] for e in result["changed"] if e["id"].startswith("mcp.")], [])
        self.assertIn("the runs sampled different datasets", {e["why"] for e in result["coverage"] if e["id"] == ROWS})


if __name__ == "__main__":
    unittest.main()
