import json
import re
import tempfile
import unittest
from pathlib import Path

from opendata_agent_check import USER_AGENT, __version__
from opendata_agent_check.fetcher import FetchResult
from opendata_agent_check.results import LAYERS, OUTCOME_TO_FINDING, WHY, Results, load_schema, tally, validate

from opendata_agent_check.fetcher import Limits

from .support import ROBOTS_NONE, Portal, make_fetcher, page

SECRET = "s3cr3t-Zx9Qv7Lp2"


class Validator(unittest.TestCase):
    SCHEMA = {
        "type": "object", "additionalProperties": False, "required": ["a", "b"],
        "properties": {
            "a": {"type": "integer"},
            "b": {"enum": [None, "x"]},
            "c": {"type": "array", "items": {"type": ["string", "null"]}},
            "d": {"type": "object", "additionalProperties": {"type": "boolean"}},
            "e": {"type": "number"},
        },
    }

    def test_valid(self):
        self.assertEqual(validate({"a": 1, "b": None, "c": ["s", None], "d": {"k": True}, "e": 1.5}, self.SCHEMA), [])

    def test_each_kind_of_error(self):
        bad = {
            "missing required": {"a": 1},
            "wrong type": {"a": "1", "b": "x"},
            "bool is not an integer": {"a": True, "b": "x"},
            "bool is not a number": {"a": 1, "b": "x", "e": False},
            "enum": {"a": 1, "b": "y"},
            "enum does not confuse 0 and False": {"a": 1, "b": 0},
            "unexpected property": {"a": 1, "b": "x", "z": 1},
            "array item": {"a": 1, "b": "x", "c": [1]},
            "additional property schema": {"a": 1, "b": "x", "d": {"k": "no"}},
            "not an object": [1],
        }
        for name, instance in bad.items():
            self.assertTrue(validate(instance, self.SCHEMA), name)

    def test_packaged_schema_loads(self):
        schema = load_schema()
        self.assertEqual(schema["properties"]["schema_version"]["enum"], ["0.5"])
        self.assertEqual(load_schema("0.3")["properties"]["schema_version"]["enum"], ["0.3"])
        self.assertEqual(load_schema("0.1")["properties"]["schema_version"]["enum"], ["0.1"])
        with self.assertRaises(ValueError):
            load_schema("9.9")
        statuses = schema["properties"]["findings"]["items"]["properties"]["status"]["enum"]
        self.assertEqual(statuses, ["pass", "fail", "refused", "not-applicable", "not-tested"])
        reasons = set(schema["properties"]["findings"]["items"]["properties"]["reason"]["enum"])
        for status, reason in OUTCOME_TO_FINDING.values():
            self.assertIn(status, statuses)
            self.assertIn(reason, reasons)


class Documents(unittest.TestCase):
    def setUp(self):
        self.portal = Portal(routes={"/robots.txt": ROBOTS_NONE, "/": page(), "/blocked": (403, {}, b"")})
        self.addCleanup(self.portal.close)
        self.fetcher = make_fetcher(self.portal)

    def test_document_matches_the_schema_and_names_the_client(self):
        results = Results(self.fetcher, target=f"https://user:{SECRET}@portal.test/?key={SECRET}", vantage="office laptop")
        home = self.fetcher.fetch("https://portal.test/", purpose="home")
        results.add_finding("access.home", 1, "pass", "served", evidence={"status": 200, "note": f"token={SECRET}"},
                            requests=home.seqs)
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual(document["client"], {"user_agent": USER_AGENT, "vantage": "office laptop"})
        self.assertEqual(document["tool"]["version"], __version__)
        self.assertEqual(document["run"]["target"], "https://portal.test/?key=REDACTED")
        self.assertEqual((document["run"]["complete"], document["run"]["requests_sent"]), (True, 2))
        self.assertEqual(document["run"]["limits"]["request_upper_bound"], 60)
        self.assertEqual(document["findings"][0]["evidence"], {"status": 200, "note": "token=REDACTED"})
        self.assertNotIn(SECRET, json.dumps(document))

    def test_refusal_makes_the_run_incomplete_and_the_report_says_so(self):
        results = Results(self.fetcher, target="https://portal.test/")
        refused = self.fetcher.fetch("https://portal.test/blocked", purpose="home")
        results.add_fetch_failure("access.home", 1, refused, "The page was not read")
        later = self.fetcher.fetch("https://portal.test/", purpose="other")
        results.add_fetch_failure("access.other", 1, later, "The page was not read")
        with tempfile.TemporaryDirectory() as tmp:
            document = results.write(tmp)
            names = sorted(path.name for path in Path(tmp).iterdir())
            report = (Path(tmp) / "report.md").read_text()
            saved = json.loads((Path(tmp) / "results.json").read_text())
            lines = (Path(tmp) / "requests.jsonl").read_text().splitlines()
        self.assertEqual(names, ["report.md", "requests.jsonl", "results.json"])
        self.assertEqual(saved, document)
        self.assertEqual(len(lines), 3)
        self.assertEqual([(f["status"], f["reason"]) for f in document["findings"]],
                         [("refused", None), ("not-tested", "refused-earlier")])
        self.assertFalse(document["run"]["complete"])
        self.assertLess(report.index("## Limits of this run"), report.index("## Findings"))
        self.assertIn("The run is incomplete", report)
        self.assertIn("load the same page in your own browser", report)
        self.assertIn("Challenge pages are recognised from a short list", report)
        self.assertIn("| `access.other` | not-tested (refused-earlier) |", report)
        self.assertIn(USER_AGENT, report)

    def test_auth_required_is_a_refusal_of_one_resource_with_its_reason(self):
        self.portal.routes["/api"] = (401, {"WWW-Authenticate": "Basic"}, b"")
        results = Results(self.fetcher, target="https://portal.test/")
        answer = self.fetcher.fetch("https://portal.test/api", purpose="api", auth_answer=lambda status, document: False)
        results.add_fetch_failure("api.query", 4, answer, "The datastore was not queried")
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual([(f["status"], f["reason"]) for f in document["findings"]], [("refused", "auth-required")])
        self.assertEqual(document["origins"]["https://portal.test"]["auth_required"], 1)
        self.assertEqual(document["origins"]["https://portal.test"]["stopped"], None)
        self.assertFalse(document["run"]["complete"])
        self.assertIn("refused (auth-required)", results.report(document))

    def test_items_platform_and_sample_are_redacted_and_bounded(self):
        results = Results(self.fetcher, target="https://portal.test/")
        items = [{"key": f"set-{n}", "status": "fail", "reason": None, "detail": f"token={SECRET} " + "x" * 500} for n in range(70)]
        items.append({"key": "k" * 500, "status": "not-tested", "reason": "budget", "detail": None})
        results.add_finding("x.y", 4, "fail", "s", items=items, evidence={"nested": {"token": SECRET}, "list": [SECRET], "n": 1.5,
                                                                            "bad": float("nan"), "text": f"api_key={SECRET}"})
        results.set_platform("ckan", f"2.11 token={SECRET}", "detected")
        results.set_sample(seed=f"password={SECRET}", reused=False, enumerated=3, truncated=False, datasets=[
            {"key": f"secret={SECRET}", "found": True, "distributions": [f"key={SECRET}"] * 80, "missing_distributions": [f"token={SECRET}"] * 80, "distributions_recorded": True,
             "unmatched_distributions": 0}] * 70)
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        text = json.dumps(document) + results.report(document)
        self.assertNotIn(SECRET, text)
        finding = document["findings"][0]
        self.assertEqual((len(finding["items"]), finding["items_omitted"]), (60, 11))
        self.assertTrue(all(len(item["detail"]) <= 240 and len(item["key"]) <= 140 for item in finding["items"]))
        self.assertEqual(finding["evidence"], {"nested": None, "list": None, "n": 1.5, "bad": None, "text": "api_key=REDACTED"})
        self.assertEqual((len(document["sample"]["datasets"]), len(document["sample"]["datasets"][0]["distributions"])), (50, 50))
        with self.assertRaises(ValueError):
            results.add_finding("x.z", 4, "pass", "s", items=[{"key": "k", "status": "great", "detail": ""}])

    def test_report_lists_items_that_did_not_pass_in_code_spans(self):
        results = Results(self.fetcher, target="https://portal.test/")
        results.add_finding("pages.content", 3, "fail", "1 of 2", items=[
            {"key": "a", "status": "pass", "reason": None, "detail": "fine"},
            {"key": "b|<img src=x>", "status": "not-tested", "reason": "budget", "detail": "[click](http://evil.test) `x`"}])
        report = results.report(results.document())
        self.assertIn("### 3. Dataset pages", report)
        self.assertIn("## Items that did not pass", report)
        self.assertIn("| `b\\|<img src=x>` | not-tested (budget) | `[click](http://evil.test) 'x'` |", report)
        self.assertNotIn("| `a` |", report)

    def test_a_distribution_row_names_the_sampled_dataset_it_is_of(self):
        results = Results(self.fetcher, target="https://portal.test/")
        entry = {"found": True, "missing_distributions": [], "distributions_recorded": True, "unmatched_distributions": 0}
        results.set_sample(seed="s", reused=False, enumerated=3, truncated=False, datasets=[
            {"key": "ds-1", "distributions": ["r-1", "r|2", "ds-2", "api", "key=aaaa1111"], **entry},
            {"key": "ds-2", "distributions": ["r-1", "key=bbbb2222"], **entry}])
        fail = lambda key: {"key": key, "status": "fail", "reason": None, "detail": "d"}
        passed = {"key": "r-0", "status": "pass", "reason": None, "detail": ""}
        results.add_finding("api.datastore", 4, "fail", "s", items=[passed, fail("r-1"), fail("r|2"), fail("ds-2"), fail("other")])
        # Not a check over distributions: its key is this tool's word, whatever a portal named a resource.
        results.add_finding("api.description", 4, "fail", "s", items=[fail("api")])
        # Two resources that redaction makes read alike are each of their own dataset.
        results.add_finding("api.dictionary", 4, "fail", "s", items=[fail("key=aaaa1111"), fail("key=bbbb2222")])
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual(set(document["findings"][0]["items"][1]), {"key", "status", "reason", "detail"})
        report = results.report(document)
        # The first dataset that lists it; a key that is itself a sampled dataset, or in no dataset, stands alone.
        for row in ("| `r-1` of dataset `ds-1` | fail | `d` |", "| `r\\|2` of dataset `ds-1` | fail | `d` |",
                    "| `ds-2` | fail | `d` |", "| `other` | fail | `d` |", "| `api` | fail | `d` |",
                    "| `key=REDACTED` of dataset `ds-1` | fail | `d` |\n| `key=REDACTED` of dataset `ds-2` | fail | `d` |"):
            self.assertIn(row, report)
        self.assertNotIn("aaaa1111", json.dumps(document) + report)

    def test_the_dataset_a_row_is_of_is_redacted_and_follows_the_rows_kept(self):
        results = Results(self.fetcher, target="https://portal.test/")
        entry = {"found": True, "missing_distributions": [], "distributions_recorded": True, "unmatched_distributions": 0}
        results.set_sample(seed="s", reused=False, enumerated=1, truncated=False, datasets=[
            {"key": f"token={SECRET}", "distributions": [f"r-{n}" for n in range(70)], **entry}])
        # More rows than are kept: those that did not pass come first, and each still names its dataset.
        results.add_finding("api.download", 4, "fail", "s", items=[
            {"key": f"r-{n}", "status": "fail" if n == 69 else "pass", "reason": None, "detail": "d"} for n in range(70)])
        report = results.report(results.document())
        self.assertIn("| `r-69` of dataset `token=REDACTED` | fail | `d` |", report)
        self.assertNotIn(SECRET, report)

    def test_a_layer_where_a_check_did_not_pass_gives_the_address_of_its_reasons(self):
        results = Results(self.fetcher, target="https://portal.test/")
        for name, layer, status in (("a.one", 1, "pass"), ("c.one", 2, "pass"), ("c.two", 2, "fail"), ("d.one", 4, "not-tested"),
                                    ("e.one", 7, "fail")):
            results.add_finding(name, layer, status, "s")
        report = results.report(results.document())
        page = "https://github.com/dcgoodwin2112/opendata-agent-check/blob/main/docs/checks.md"
        self.assertIn("### 1. Access\n\n| Check | Status | Summary |", report)  # every check passed: nothing to look up
        self.assertIn(f"### 2. Catalogue\n\nWhy these checks are there: {page}#layer-2-catalogue\n\n| Check | Status | Summary |", report)
        self.assertIn(f"### 4. Data API\n\nWhy these checks are there: {page}#layer-4-data-api\n\n| Check |", report)
        self.assertIn("### 7. Other\n\n| Check |", report)
        self.assertEqual(report.count("Why these checks are there"), 2)
        self.assertNotIn("](", report)  # a bare address, not a link

    def test_each_layer_s_address_is_a_heading_of_the_page(self):
        # The fragment GitHub gives a heading: lower case, punctuation dropped, spaces to hyphens.
        text = (Path(__file__).parent.parent / "docs" / "checks.md").read_text(encoding="utf-8")
        headings = {re.sub(r"[^a-z0-9 -]", "", line[3:].lower()).replace(" ", "-") for line in text.splitlines() if line.startswith("## ")}
        self.assertEqual(sorted(WHY), sorted(LAYERS))
        for layer, fragment in WHY.items():
            self.assertIn(fragment, headings)
            self.assertTrue(fragment.startswith(f"layer-{layer}-"))

    def test_the_report_counts_each_status_and_says_whether_the_run_was_complete(self):
        results = Results(self.fetcher, target="https://portal.test/")
        for name, status in (("a.one", "pass"), ("a.two", "fail"), ("a.three", "pass"), ("a.four", "not-applicable")):
            results.add_finding(name, 1, status, "s")
        document = results.document()
        said = ("4 checks, by the status of each: 2 pass, 1 fail, 1 not-applicable. The run is complete: every check ran, and nothing was refused "
                "or left untested. Complete does not mean passing.")
        self.assertEqual(tally(document), said)
        self.assertIn(f"## Findings\n\n{said}\n\nWhy each check is there, how strong the evidence for it is, and which agents the "
                      "robots checks name: https://github.com/dcgoodwin2112/opendata-agent-check/blob/main/docs/checks.md\n\n### 1. Access",
                      results.report(document))
        self.assertNotIn("Items that did not pass", results.report(document))
        results.add_finding("a.five", 1, "pass", "s", items=[{"key": "k", "status": "refused", "detail": ""},
                                                             {"key": "l", "status": "pass", "detail": ""}])
        document = results.document()
        said = "5 checks, by the status of each: 3 pass, 1 fail, 1 not-applicable. The run is incomplete: a check, or an item within one, was refused or not tested, or an origin stopped early."
        self.assertEqual(tally(document), said)
        report = results.report(document)
        self.assertIn(said, report)
        self.assertIn("## Items that did not pass\n\nThe rows that did not pass, check by check: a sampled dataset or distribution, "
                      "a tool, or the one thing a check looked at, with what was found there.\n\n`a.five`:", report)

    def test_a_check_of_one_item_has_its_row_in_the_report(self):
        # --sample 1, or a sample with one distribution: the detail of the one row is in no summary.
        results = Results(self.fetcher, target="https://portal.test/")
        results.add_finding("api.metadata", 4, "fail", "0 of 1", items=[
            {"key": "zoning", "status": "fail", "reason": None, "detail": "package_show answered 500"}])
        results.add_finding("api.sql", 4, "pass", "1 of 1", items=[{"key": "roads", "status": "pass", "reason": None, "detail": "fine"}])
        report = results.report(results.document())
        self.assertIn("`api.metadata`:\n\n| Item | Status | Detail |\n|---|---|---|\n| `zoning` | fail | `package_show answered 500` |", report)
        self.assertNotIn("`api.sql`:", report)

    def test_rows_left_out_are_counted_only_where_one_may_not_have_passed(self):
        row = lambda n, status: {"key": f"k{n}", "status": status, "reason": None, "detail": ""}
        results = Results(self.fetcher, target="https://portal.test/")
        results.add_finding("a.most", 4, "fail", "s", items=[row(n, "fail") for n in range(65)])
        results.add_finding("a.few", 4, "fail", "s", items=[row(n, "pass") for n in range(64)] + [row(64, "refused")])
        document = results.document()
        self.assertEqual([finding["items_omitted"] for finding in document["findings"]], [5, 5])
        report = results.report(document)
        self.assertEqual(report.count("are not listed"), 1)
        self.assertIn("| `k59` | fail | ` ` |\n| | | 5 more item(s) are not listed; any of them may not have passed |\n\n`a.few`:", report)
        self.assertIn("- **The run is incomplete.** A check, or an item within one, was refused or not tested, or an origin "
                      "stopped early; see Findings and Origins below.", report)

    def test_one_check_is_not_called_checks(self):
        results = Results(self.fetcher, target="https://portal.test/")
        results.add_finding("a.one", 1, "not-tested", "s", reason="budget")
        self.assertTrue(tally(results.document()).startswith("1 check, by the status of each: 1 not-tested. The run is incomplete"))

    def test_a_0_2_file_written_before_crawl_delay_was_recorded_still_validates(self):
        results = Results(self.fetcher, target="https://portal.test/")
        self.fetcher.fetch("https://portal.test/", purpose="home")
        document = results.document()
        for state in document["origins"].values():
            del state["crawl_delay_seconds"]
        self.assertEqual(validate(document, load_schema()), [])

    def test_report_shows_the_interval_used_for_each_origin(self):
        fetcher = make_fetcher(self.portal, limits=Limits(min_interval=0.1, hop_timeout=5, io_timeout=3))
        fetcher.fetch("https://portal.test/", purpose="home")
        results = Results(fetcher, target="https://portal.test/")
        report = results.report(results.document())
        self.assertIn("one every 0.1 s requested", report)
        self.assertIn("| `https://portal.test` | 2 | 1 s |", report)

    def test_stopped_origin_alone_makes_the_run_incomplete(self):
        results = Results(self.fetcher, target="https://portal.test/")
        self.fetcher.fetch("https://portal.test/blocked", purpose="probe")
        results.add_finding("x", 1, "pass", "an earlier check passed")
        self.assertFalse(results.document()["run"]["complete"])

    def test_report_cells_cannot_carry_markup(self):
        results = Results(self.fetcher, target="https://portal.test/", vantage="lab | <script>alert(1)</script> `x`")
        results.add_finding("x", 1, "fail", "a | b\n# heading <img src=x> `code` \\| end")
        report = results.report(results.document())
        row = next(line for line in report.splitlines() if line.startswith("| `x` |"))
        self.assertEqual(row, "| `x` | fail | `a \\| b # heading <img src=x> 'code' \\\\| end` |")
        self.assertIn("run from `lab \\| <script>alert(1)</script> 'x'`", report)

    def test_report_cannot_render_links_or_images_from_untrusted_text(self):
        results = Results(self.fetcher, target="https://portal.test/", vantage="![v](https://evil.test/v.png)")
        results.add_finding("x", 1, "fail", "BadStatusLine: ![probe](https://evil.test/p.png) [click](https://evil.test/) *b* _i_ # h ~s~")
        report = results.report(results.document())
        # Untrusted text sits inside code spans, where nothing renders or auto-links.
        row = next(line for line in report.splitlines() if line.startswith("| `x` |"))
        self.assertEqual(row, "| `x` | fail | `BadStatusLine: ![probe](https://evil.test/p.png) [click](https://evil.test/) *b* _i_ # h ~s~` |")
        import re

        outside = re.sub(r"`[^`]*`", "", report)
        self.assertNotIn("evil.test", outside)
        self.assertEqual(report.count("`") % 2, 0)

    def test_output_files_are_created_exclusively(self):
        import os

        results = Results(self.fetcher, target="https://portal.test/")
        for name in ("results.json", "requests.jsonl", "report.md"):
            with tempfile.TemporaryDirectory() as tmp:
                victim = Path(tmp) / "victim.txt"
                victim.write_text("keep me")
                out = Path(tmp) / "out"
                out.mkdir()
                os.symlink(victim, out / name)
                with self.assertRaises(FileExistsError):
                    results.write(out)
                self.assertEqual(victim.read_text(), "keep me", name)
                # Nothing is written when any of the three is already there.
                self.assertEqual([p.name for p in out.iterdir()], [name])
        with tempfile.TemporaryDirectory() as tmp:
            results.write(tmp)
            with self.assertRaises(FileExistsError):
                results.write(tmp)

    def test_non_finite_numbers_are_never_written(self):
        from opendata_agent_check.fetcher import Limits

        fetcher = make_fetcher(self.portal, limits=Limits(min_interval=float("nan")))
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            Results(fetcher, target="https://portal.test/").write(tmp)

    def test_unknown_status_and_invalid_documents_are_refused(self):
        results = Results(self.fetcher, target="https://portal.test/")
        with self.assertRaises(ValueError):
            results.add_finding("x", 1, "great", "summary")
        results.add_finding("x", "one", "pass", "summary")
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            results.write(tmp)

    def test_every_fetch_outcome_maps_to_a_finding(self):
        results = Results(self.fetcher, target="https://portal.test/")
        for outcome in OUTCOME_TO_FINDING:
            results.add_fetch_failure(f"check.{outcome}", 1, FetchResult(outcome, None, f"key={SECRET}", [1]), "Not read")
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertNotIn(SECRET, json.dumps(document))


if __name__ == "__main__":
    unittest.main()
