import copy
import json
import tempfile
import unittest
from pathlib import Path

from opendata_agent_check import compare
from opendata_agent_check.results import Results
from opendata_agent_check.run import Options, Run

from . import fixtures
from .fixtures import DATASETS
from .support import Portal, make_fetcher
from .test_cli import run as cli

BASE = "https://portal.test"
BY_NAME = {d["name"]: d for d in DATASETS}
CLEAN = [BY_NAME["air-quality"], BY_NAME["budget"], BY_NAME["transit"]]


class Compare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def document(self, platform="ckan", routes=None, datasets=CLEAN, **options):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        portal.routes.update(getattr(fixtures, f"{platform}_routes")(BASE, datasets=datasets))
        portal.routes.update(routes or {})
        fetcher = make_fetcher(portal)
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(**{"sample_size": 3, **options})).run()
        return json.loads(json.dumps(results.document()))

    def save(self, document, name):
        directory = Path(self.tmp.name) / name
        directory.mkdir()
        (directory / "results.json").write_text(json.dumps(document))
        return str(directory)

    @staticmethod
    def ids(entries):
        return {entry["id"]: (entry["before"], entry["after"]) for entry in entries}

    def test_identical_runs_have_nothing_to_report(self):
        document = self.document(saved_sample=[{"key": BY_NAME["air-quality"]["id"],
                                                "distributions": [BY_NAME["air-quality"]["resources"][0]["id"]]}])
        result = compare.compare(document, copy.deepcopy(document))
        self.assertEqual((result["notes"], result["changed"], result["coverage"], result["unchanged"]), ([], [], [], 26))
        self.assertIn("cover the same portal", compare.render(result)[0])

    def test_a_change_on_the_portal_with_the_same_sample_is_a_changed_finding(self):
        before = self.document(datasets=DATASETS[:6][:3])
        llms = (200, {"Content-Type": "text/plain"}, b"# Portal\n")
        no_page = (200, {"Content-Type": "text/html"}, b"<html><head><title>x</title></head><body>app</body></html>")
        after = self.document(datasets=DATASETS[:3], routes={"/llms.txt": llms, "/dataset/budget": no_page})
        result = compare.compare(before, after)
        changed = self.ids(result["changed"])
        self.assertEqual(changed["access.llms-txt"], ("fail", "pass"))
        self.assertEqual(changed["pages.content"], ("pass", "fail"))
        moved = next(entry for entry in result["changed"] if entry["id"] == "pages.content")["items"]
        self.assertEqual(moved, [{"key": BY_NAME["budget"]["id"], "before": "pass", "after": "fail"}])
        self.assertNotIn("access.llms-txt", self.ids(result["coverage"]))
        self.assertNotIn("the runs sampled different datasets or distributions", result["notes"])

    def test_an_item_that_changed_is_reported_even_when_the_finding_did_not(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        finding = next(f for f in after["findings"] if f["id"] == "api.dictionary")
        self.assertEqual(finding["status"], "fail")
        passing = next(item for item in finding["items"] if item["status"] == "pass")
        passing["status"] = "fail"
        result = compare.compare(before, after)
        self.assertEqual(self.ids(result["changed"]), {"api.dictionary": ("fail", "fail")})
        self.assertEqual(result["changed"][0]["items"][0]["key"], passing["key"])

    def test_another_sample_is_a_difference_in_coverage_not_a_change(self):
        before = self.document(datasets=DATASETS[:6], sample_size=2, seed="a")
        after = self.document(datasets=DATASETS[:6], sample_size=2, seed="zz")
        self.assertNotEqual(before["sample"]["datasets"], after["sample"]["datasets"])
        result = compare.compare(before, after)
        self.assertIn("the runs sampled different datasets or distributions", result["notes"])
        sampled = {name for name in self.ids(result["changed"]) if name.startswith(("pages.", "catalogue.d", "catalogue.l", "api.d"))}
        self.assertEqual(sampled, set())
        self.assertTrue(all(entry["why"] in ("the runs sampled different datasets", "one run could not test this",
                                             "the runs checked different datasets or distributions")
                            for entry in result["coverage"]))

    def test_an_incomplete_or_refused_run_is_a_difference_in_coverage(self):
        before = self.document(datasets=DATASETS[:3])
        after = self.document(datasets=DATASETS[:3], routes={"/llms.txt": (429, {"Retry-After": "5"}, b"")})
        result = compare.compare(before, after)
        self.assertIn("the second run is incomplete", result["notes"])
        self.assertEqual(result["changed"], [])
        coverage = self.ids(result["coverage"])
        self.assertEqual(coverage["access.llms-txt"], ("fail", "refused"))
        self.assertEqual(coverage["api.sql"][1], "not-tested (refused-earlier)")

    def test_a_stale_item_in_one_run_is_coverage(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        finding = next(f for f in after["findings"] if f["id"] == "api.datastore")
        finding["items"][0].update(status="not-tested", reason="budget")
        result = compare.compare(before, after)
        self.assertEqual((self.ids(result["changed"]), list(self.ids(result["coverage"]))), ({}, ["api.datastore"]))

    def test_other_platform_origin_or_schema_is_coverage(self):
        ckan = self.document("ckan", datasets=DATASETS[:3])
        dkan = self.document("dkan", datasets=DATASETS[:3])
        result = compare.compare(ckan, dkan)
        self.assertIn("the runs detected different platforms", result["notes"])
        self.assertEqual(result["changed"], [])
        self.assertTrue(result["coverage"])
        other = copy.deepcopy(ckan)
        other["run"]["origin"] = "https://other.test"
        other["findings"][1]["status"] = "fail"
        result = compare.compare(ckan, other)
        self.assertEqual((result["changed"], result["coverage"][0]["why"]),
                         ([], "the runs are not of the same portal, platform or results version"))

    def test_a_run_stopped_before_the_platform_compares_with_the_run_after_the_fix(self):
        closed = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /api/\n")
        llms = (200, {"Content-Type": "text/plain"}, b"# Portal\n")
        before = self.document(datasets=DATASETS[:3], routes={"/robots.txt": closed})
        after = self.document(datasets=DATASETS[:3], routes={"/llms.txt": llms})
        self.assertIsNone(before["platform"])
        result = compare.compare(before, after)
        self.assertIn("the first run detected no platform", result["notes"])
        self.assertNotIn("the runs detected different platforms", result["notes"])
        changed, coverage = self.ids(result["changed"]), {entry["id"]: entry["why"] for entry in result["coverage"]}
        self.assertEqual((changed["access.robots-api"], changed["access.llms-txt"]), (("fail", "pass"), ("fail", "pass")))
        self.assertEqual(coverage["api.platform"], "one run could not test this")
        self.assertNotIn("the runs are not of the same portal, platform or results version", coverage.values())
        self.assertIn("the second run detected no platform", compare.compare(after, before)["notes"])
        platform = next(f for f in before["findings"] if f["id"] == "api.platform")
        self.assertEqual((platform["status"], platform["reason"]), ("not-tested", "robots-disallowed"))
        # Stopped by something else (a budget), the run judged every platform's probes: its robots finding is of
        # other requests than the later run's.
        spent = copy.deepcopy(before)
        next(f for f in spent["findings"] if f["id"] == "api.platform")["reason"] = "budget"
        result = compare.compare(spent, after)
        self.assertNotIn("access.robots-api", self.ids(result["changed"]))
        self.assertEqual({e["id"]: e["why"] for e in result["coverage"]}["access.robots-api"],
                         "the run that detected no platform judged other API requests")
        self.assertIn("access.llms-txt", self.ids(result["changed"]))
        # A target that was not written whole names no one page.
        masked = copy.deepcopy(before), copy.deepcopy(after)
        for run in masked:
            run["run"]["target"] = BASE + "/tenant/token=REDACTED"
        result = compare.compare(*masked)
        self.assertEqual((result["changed"], "the first run detected no platform" in result["notes"]), ([], False))
        # Another origin, or another page of this one, is not known to be the same portal.
        for change in ({"origin": "https://other.test"}, {"target": BASE + "/about"}):
            elsewhere = copy.deepcopy(before)
            elsewhere["run"].update(change)
            result = compare.compare(elsewhere, after)
            self.assertEqual((result["changed"], {entry["why"] for entry in result["coverage"]}),
                             ([], {"the runs are not of the same portal, platform or results version"}), change)
            self.assertNotIn("the first run detected no platform", result["notes"])

    def test_a_change_of_the_declared_dcat_us_version_is_said(self):
        before = self.document("dkan", datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        fields = lambda run: next(f for f in run["findings"] if f["id"] == "catalogue.dcat-us-fields")["evidence"]
        self.assertEqual(fields(before)["dcat_us_version"], "1.1")
        self.assertIsNone(compare.compare(before, after)["declared"])
        self.assertFalse([line for line in compare.render(compare.compare(before, after)) if "declared" in line])
        fields(after)["dcat_us_version"] = "3.0"
        result = compare.compare(before, after)
        self.assertEqual((result["declared"], result["changed"], result["unchanged"]), (["1.1", "3.0"], [], 26))
        said = "The catalogues declare different DCAT-US versions: 1.1 in the first run, 3.0 in the second."
        self.assertIn(said + " catalogue.dcat-us-fields was judged by each version's own rules.", compare.render(result))
        fields(after)["dcat_us_version"] = "9.9 [a file's own word]"
        result = compare.compare(before, after)
        self.assertEqual(result["declared"], ["1.1", "none this tool knows"])
        # With no version this tool knows, the fields were read by 1.1's list: no claim that the rules differed.
        self.assertIn("The catalogues declare different DCAT-US versions: 1.1 in the first run, none this tool knows in the second.",
                      compare.render(result))
        fields(before)["dcat_us_version"] = None  # neither names a version this tool knows: nothing to say
        self.assertIsNone(compare.compare(before, after)["declared"])
        fields(before)["dcat_us_version"] = "1.1"
        del fields(after)["dcat_us_version"]  # a file from before the version was recorded
        self.assertIsNone(compare.compare(before, after)["declared"])

    def test_another_target_page_is_coverage_for_the_checks_of_that_page(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        after["run"]["target"] = BASE + "/about"
        for finding in after["findings"]:
            if finding["id"] in ("access.home", "access.api-link", "access.markdown", "access.llms-txt", "access.robots-agents"):
                finding["status"] = "pass" if finding["status"] == "fail" else "fail"
        result = compare.compare(before, after)
        self.assertIn("the runs requested different target pages", result["notes"])
        self.assertEqual(sorted(self.ids(result["changed"])), ["access.llms-txt"])
        # robots.txt is judged for the page asked for: another page, another question.
        self.assertEqual(sorted(self.ids(result["coverage"])), ["access.api-link", "access.home", "access.markdown", "access.robots-agents"])

    def test_a_host_with_and_without_its_slash_is_one_page(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        before["run"]["target"], after["run"]["target"] = BASE, BASE + "/"
        for finding in after["findings"]:
            if finding["id"] in ("access.home", "access.robots-agents"):
                finding["status"] = "pass" if finding["status"] == "fail" else "fail"
        result = compare.compare(before, after)
        self.assertNotIn("the runs requested different target pages", result["notes"])
        self.assertEqual(sorted(self.ids(result["changed"])), ["access.home", "access.robots-agents"])

    def test_resources_without_identifiers_are_not_matched_across_runs(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        for document, status in ((before, "pass"), (after, "fail")):
            finding = next(f for f in document["findings"] if f["id"] == "api.download")
            finding["items"] = [{"key": "d#0 (unmatched)", "status": status, "reason": None, "detail": ""}]
            finding["status"] = status
        result = compare.compare(before, after)
        self.assertEqual(result["changed"], [])
        self.assertEqual(result["coverage"][0]["why"], "resources without identifiers cannot be matched across runs")
        self.assertEqual(result["coverage"][0]["items"], [])

    def test_checking_another_resource_under_the_same_sample_is_coverage(self):
        # The saved sample is the same, but the first run tested resource A and the second, with A gone, tested B.
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        for document, key, status in ((before, "resource-a", "fail"), (after, "resource-b", "pass")):
            finding = next(f for f in document["findings"] if f["id"] == "api.download")
            finding["items"] = [{"key": key, "status": status, "reason": None, "detail": ""}]
            finding["status"] = status
        result = compare.compare(before, after)
        self.assertEqual(result["changed"], [])
        self.assertEqual(self.ids(result["coverage"]), {"api.download": ("fail", "pass")})
        self.assertEqual(result["coverage"][0]["why"], "the runs checked different datasets or distributions")
        # The same holds when both runs passed: they still looked at different things.
        next(f for f in before["findings"] if f["id"] == "api.download").update(status="pass")
        next(f for f in before["findings"] if f["id"] == "api.download")["items"][0]["status"] = "pass"
        result = compare.compare(before, after)
        self.assertEqual((result["changed"], self.ids(result["coverage"])), ([], {"api.download": ("pass", "pass")}))

    def test_a_dataset_gone_in_one_run_is_coverage_even_with_the_same_saved_sample(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        after["sample"]["datasets"][0]["found"] = False
        finding = next(f for f in after["findings"] if f["id"] == "api.datastore")
        finding["items"] = finding["items"][2:]
        finding["status"] = "pass"
        result = compare.compare(before, after)
        self.assertIn("the runs sampled different datasets or distributions", result["notes"])
        self.assertEqual(result["changed"], [])
        self.assertIn("api.datastore", self.ids(result["coverage"]))

    def test_a_phase_0_result_can_be_compared(self):
        old = {"schema_version": "0.1", "tool": {"name": "opendata-agent-check", "version": "0.0.1"},
               "client": {"user_agent": "opendata-agent-check/0.0.1", "vantage": "unspecified"},
               "run": {"started": "a", "finished": "b", "target": BASE + "/", "origin": BASE, "allowed_origins": [BASE],
                       "allow_private": False, "complete": True, "requests_sent": 2,
                       "limits": {"max_requests_per_origin": 60, "min_interval_seconds": 1.0, "max_redirects": 5,
                                  "max_bytes": 5, "hop_timeout_seconds": 30.0, "request_upper_bound": 60}},
               "origins": {}, "findings": [
                   {"id": "access.home", "layer": 1, "status": "fail", "reason": None, "summary": "s", "evidence": {}, "requests": []}]}
        new = self.document(datasets=DATASETS[:3])
        code, out, err = cli(["compare", self.save(old, "old"), self.save(new, "new")])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("different schema versions (0.1 and 0.5)", out)
        self.assertIn("Findings that changed: 0", out)
        self.assertIn("access.home: fail -> pass [the runs are not of the same portal, platform or results version]", out)
        self.assertIn("api.sql: not run -> fail [only one run made this check]", out)

    def test_cli_reads_a_file_or_its_directory_and_refuses_anything_else(self):
        document = self.document(datasets=DATASETS[:3])
        directory = self.save(document, "a")
        code, out, _ = cli(["compare", directory, str(Path(directory) / "results.json")])
        self.assertEqual(code, 0)
        self.assertIn("Findings with the same result in both runs: 26", out)
        bad = Path(self.tmp.name) / "bad.json"
        for content in ("{", "[]", json.dumps(dict(document, schema_version="9.9")), json.dumps(dict(document, extra=1)),
                        json.dumps({k: v for k, v in document.items() if k != "findings"})):
            bad.write_text(content)
            code, out, err = cli(["compare", directory, str(bad)])
            self.assertEqual((code, out), (2, ""), content[:40])
            self.assertIn("opendata-agent-check: the second run:", err)
        self.assertEqual(cli(["compare", directory, str(Path(self.tmp.name) / "missing")])[0], 2)
        self.assertEqual(cli(["compare", directory])[0], 2)

    def test_a_key_that_holds_a_secret_word_is_printed_whole_with_both_statuses(self):
        before = self.document(datasets=DATASETS[:3])
        after = copy.deepcopy(before)
        for document, status in ((before, "fail"), (after, "pass")):
            finding = next(f for f in document["findings"] if f["id"] == "pages.json-ld")
            finding["items"] = [{"key": "public-key-registry", "status": status, "reason": None, "detail": ""},
                                {"key": "design-standards", "status": status, "reason": None, "detail": ""}]
            finding["status"] = status
        code, out, _ = cli(["compare", self.save(before, "a"), self.save(after, "b")])
        self.assertEqual(code, 0)
        self.assertIn("      public-key-registry: fail -> pass", out)
        self.assertIn("      design-standards: fail -> pass", out)

    def test_text_from_a_results_file_is_redacted_when_printed(self):
        document = self.document(datasets=DATASETS[:3])
        other = copy.deepcopy(document)
        secret = "s3cr3t-Zx9Qv7Lp2"
        other["findings"][0].update(id=f"x token={secret}", status="fail")
        other["findings"][5]["items"] = [{"key": f"api_key={secret}", "status": "fail", "reason": None, "detail": ""}]
        document["findings"][5]["items"] = [{"key": f"api_key={secret}", "status": "pass", "reason": None, "detail": ""}]
        code, out, err = cli(["compare", self.save(document, "a"), self.save(other, "b")])
        self.assertEqual(code, 0)
        self.assertNotIn(secret, out + err)
        self.assertIn("REDACTED", out)
