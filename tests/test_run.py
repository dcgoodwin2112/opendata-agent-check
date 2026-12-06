import json
import unittest
from pathlib import Path

from opendata_agent_check.fetcher import Limits
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import PLATFORM_FINDINGS, SAMPLE_FINDINGS, Options, Run

from . import fixtures
from .fixtures import BROKEN, DATASETS
from .support import SECOND_IP, Portal, Wiring, make_fetcher, page

BASE = "https://portal.test"
EXPECTED = Path(__file__).parent / "fixtures_expected"
BY_NAME = {d["name"]: d for d in DATASETS}


def label(finding):
    return finding["status"] + (f" ({finding['reason']})" if finding["reason"] else "")


class Case(unittest.TestCase):
    def portal(self, platform=None, **kwargs):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        if platform:
            portal.routes.update(getattr(fixtures, f"{platform}_routes")(BASE, **kwargs))
        return portal

    def run_on(self, portal, wiring=None, limits=None, allow_origins=(), **options):
        fetcher = make_fetcher(portal, wiring, allow_origins=allow_origins,
                               limits=limits or Limits(hop_timeout=5, io_timeout=3))
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(**options)).run()
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        return document, fetcher

    @staticmethod
    def by_id(document):
        return {finding["id"]: finding for finding in document["findings"]}


class FixtureTables(Case):
    """Release acceptance: each fixture portal's expected statuses and request count."""

    def _table(self, platform):
        expected = json.loads((EXPECTED / f"{platform}.json").read_text())
        portal = self.portal(platform)
        document, fetcher = self.run_on(portal, sample_size=7)
        got = {}
        for finding in document["findings"]:
            counts = {}
            for item in finding["items"]:
                counts[label(item)] = counts.get(label(item), 0) + 1
            got[finding["id"]] = {"status": label(finding), "items": counts}
        self.assertEqual(got, expected["findings"])
        self.assertEqual(document["run"]["requests_sent"], expected["requests"])
        self.assertEqual(portal.count(), expected["requests"])
        self.assertEqual(len(document["findings"]), len(set(got)), "a finding id was reported twice")
        self.assertEqual(set(got), {"access.robots", "access.home", "access.robots-agents", "access.llms-txt", "access.markdown",
                                    "api.platform"} | {name for name, _ in PLATFORM_FINDINGS + SAMPLE_FINDINGS})
        self.assertFalse(document["run"]["complete"])
        self.assertEqual(document["platform"]["name"], platform)
        return document

    def test_dkan_fixture_table(self):
        document = self._table("dkan")
        self.assertEqual(document["platform"], {"name": "dkan", "version": None, "detected_by": "detected"})
        self.assertEqual(self.by_id(document)["api.description"]["evidence"]["description"], "advertised")

    def test_ckan_fixture_table(self):
        document = self._table("ckan")
        self.assertEqual(document["platform"]["version"], "2.11.3")
        findings = self.by_id(document)
        # No export on stock CKAN is not a failure, and no description is ever counted as the portal's.
        self.assertEqual(findings["catalogue.dcat-us"]["status"], "not-applicable")
        self.assertEqual((findings["api.description"]["status"], findings["api.description"]["evidence"]["description"]),
                         ("fail", "none"))

    def test_a_run_with_nothing_refused_or_untested_is_complete(self):
        for platform in ("dkan", "ckan"):
            document, _ = self.run_on(self.portal(platform, datasets=[BY_NAME["air-quality"], BY_NAME["transit"]]),
                                      saved_sample=[{"key": BY_NAME["air-quality"]["id"],
                                                     "distributions": [BY_NAME["air-quality"]["resources"][0]["id"]]}])
            self.assertTrue(document["run"]["complete"], platform)
            self.assertIn("fail", {f["status"] for f in document["findings"]})  # complete is not the same as passing

    def test_default_sample_fits_the_default_budget(self):
        for platform in ("dkan", "ckan"):
            document, _ = self.run_on(self.portal(platform))
            self.assertEqual(len(document["sample"]["datasets"]), 5)
            self.assertLess(document["run"]["requests_sent"], 60)
            self.assertNotIn("budget", json.dumps(document["findings"]))


class Order(Case):
    def test_request_order(self):
        for platform, detect, listing in (("dkan", "/api/1", "/api/1/search"), ("ckan", "/api/3/action/status_show",
                                                                               "/api/3/action/package_list")):
            portal = self.portal(platform)
            self.run_on(portal)
            paths = [path.split("?")[0] for path in portal.paths()]
            self.assertEqual(paths[:2], ["/robots.txt", "/"], platform)
            self.assertLess(paths.index(detect), paths.index(listing))
            first_dataset = min(n for n, path in enumerate(paths) if path.startswith(("/dataset/", "/files/")) or
                                "items/" in path or "package_show" in path or "datastore" in path)
            self.assertGreater(first_dataset, paths.index(listing), platform)
            self.assertEqual(paths.count("/robots.txt"), 1)

    def test_every_request_went_through_the_fetcher_as_the_tools_client(self):
        from opendata_agent_check import USER_AGENT
        portal = self.portal("ckan")
        document, fetcher = self.run_on(portal)
        self.assertTrue(all(hit[0] == "GET" and hit[2]["user-agent"] == USER_AGENT for hit in portal.hits))
        self.assertEqual(len(fetcher.log.entries), portal.count() + sum(1 for e in fetcher.log.entries if not e["sent"]))


class Sampling(Case):
    def test_seed_fixes_the_sample(self):
        portal = self.portal("ckan")
        keys = lambda document: [d["key"] for d in document["sample"]["datasets"]]
        first, _ = self.run_on(portal, sample_size=3, seed="one")
        again, _ = self.run_on(portal, sample_size=3, seed="one")
        other, _ = self.run_on(portal, sample_size=3, seed="three")
        self.assertEqual(keys(first), keys(again))
        self.assertNotEqual(keys(first), keys(other))
        self.assertEqual((first["sample"]["seed"], first["sample"]["reused"], first["sample"]["enumerated"]), ("one", False, 7))

    def test_same_sample(self):
        for platform in ("dkan", "ckan"):
            portal = self.portal(platform)
            first, _ = self.run_on(portal, sample_size=4, seed="s")
            saved = [{"key": d["key"], "distributions": d["distributions"]} for d in first["sample"]["datasets"] if d["found"]]
            again, _ = self.run_on(portal, sample_size=1, seed="other", saved_sample=saved)
            self.assertTrue(again["sample"]["reused"])
            self.assertEqual([(d["key"], d["distributions"]) for d in again["sample"]["datasets"]],
                             [(d["key"], d["distributions"]) for d in saved], platform)
            statuses = lambda document: {f["id"]: label(f) for f in document["findings"] if f["id"].startswith(("api.d", "pages"))}
            if len(saved) == 4:
                self.assertEqual(statuses(first), statuses(again), platform)

    def test_same_sample_reports_what_is_gone_and_replaces_nothing(self):
        for platform in ("dkan", "ckan"):
            portal = self.portal(platform)
            air, transit = BY_NAME["air-quality"], BY_NAME["transit"]
            saved = [{"key": air["id"], "distributions": [r["id"] for r in air["resources"]]},
                     {"key": transit["id"], "distributions": [transit["resources"][3]["id"], transit["resources"][0]["id"]]},
                     {"key": "gone-dataset", "distributions": ["gone-resource"]}]
            # The portal has since dropped one of the air-quality distributions.
            kept = [dict(d, resources=d["resources"][:1]) if d["name"] == "air-quality" else d for d in DATASETS]
            portal.routes.update(getattr(fixtures, f"{platform}_routes")(BASE, datasets=kept))
            document, _ = self.run_on(portal, saved_sample=saved)
            sample = document["sample"]["datasets"]
            self.assertEqual([(d["key"], d["found"]) for d in sample], [(air["id"], True), (transit["id"], True), ("gone-dataset", False)])
            self.assertEqual(sample[1]["distributions"], saved[1]["distributions"])  # the saved ones, in the saved order
            findings = self.by_id(document)
            datastore = {item["key"]: label(item) for item in findings["api.datastore"]["items"]}
            self.assertEqual(datastore[air["resources"][1]["id"]], "not-tested (missing)")
            self.assertEqual(len(datastore), 4)  # 1 + 1 missing + 2: nothing was added in place of what is gone
            metadata = {item["key"]: label(item) for item in findings["api.metadata"]["items"]}
            self.assertEqual(metadata["gone-dataset"], "not-tested (missing)")
            self.assertFalse(document["run"]["complete"])


class Limits_(Case):
    def test_off_origin_links(self):
        # The roads download is on files.test: never resolved, never dialled, and said so.
        portal = self.portal("dkan")
        wiring = Wiring()
        document, _ = self.run_on(portal, wiring, sample_size=7)
        items = {item["key"]: label(item) for item in self.by_id(document)["api.download"]["items"]}
        self.assertEqual(items[BY_NAME["roads"]["resources"][0]["id"]], "not-tested (off-origin)")
        self.assertEqual(set(wiring.lookups), {"portal.test"})

    def test_an_origin_the_operator_named_is_requested_under_its_own_robots(self):
        files = Portal(routes={"/robots.txt": page(b"User-agent: *\nAllow: /\n", content_type="text/plain")})
        self.addCleanup(files.close)
        roads = BY_NAME["roads"]["resources"][0]["id"]
        files.routes[f"/{roads}.csv"] = page(b"a,b\n1,2\n", content_type="text/csv")
        portal = self.portal("dkan")
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        document, _ = self.run_on(portal, wiring, sample_size=7, allow_origins=["https://files.test"])
        items = {item["key"]: label(item) for item in self.by_id(document)["api.download"]["items"]}
        self.assertEqual(items[roads], "pass")
        self.assertEqual(files.paths(), ["/robots.txt", f"/{roads}.csv"])

    def test_budget_exhaustion(self):
        portal = self.portal("dkan")
        document, _ = self.run_on(portal, limits=Limits(max_requests=20, hop_timeout=5, io_timeout=3), sample_size=7)
        self.assertEqual((document["run"]["requests_sent"], portal.count()), (20, 20))
        findings = self.by_id(document)
        # Distributions that link no dictionary need no request, so they are still judged.
        dictionary = [label(item) for item in findings["api.dictionary"]["items"]]
        self.assertEqual((dictionary.count("not-tested (budget)"), dictionary.count("fail")), (2, 8))
        self.assertEqual(label(findings["api.download"]), "not-tested (budget)")
        self.assertEqual(label(findings["catalogue.native"]), "pass")
        self.assertFalse(document["run"]["complete"])
        self.assertEqual(len(findings), 24)

    def test_a_refusal_midway_stops_every_later_request(self):
        for platform, path in (("dkan", "/api/1/search"), ("ckan", "/api/3/action/package_list")):
            portal = self.portal(platform)
            portal.routes[path] = (429, {"Retry-After": "30"}, b"")
            document, _ = self.run_on(portal)
            self.assertEqual(portal.paths()[-1].split("?")[0], path)
            findings = self.by_id(document)
            self.assertEqual(label(findings["catalogue.native"]), "refused")
            for name in ("access.llms-txt", "access.markdown", "catalogue.dcat-us"):
                self.assertEqual(label(findings[name]), "not-tested (refused-earlier)", name)
            for name, _ in SAMPLE_FINDINGS:
                self.assertEqual(label(findings[name]), "not-tested (no-sample)", name)
            self.assertEqual(document["origins"][BASE]["stopped"], "refused-earlier")

    def test_a_refusal_after_sampling_leaves_nothing_reported_as_not_applicable(self):
        # The stop comes at llms.txt, after the sample's metadata was read: every later check is untested.
        portal = self.portal("ckan", datasets=[BY_NAME["air-quality"]])
        portal.routes["/llms.txt"] = (403, {}, b"")
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        for name in ("api.pagination", "api.error-names-columns", "api.sql", "api.datastore", "pages.content", "api.download"):
            self.assertEqual(label(findings[name]), "not-tested (refused-earlier)", name)
        self.assertNotIn("not-applicable", {f["status"] for f in document["findings"]} - {"x"} - {
            findings["catalogue.dictionary-link"]["status"]})


class Platforms(Case):
    def test_no_supported_platform(self):
        portal = self.portal()
        portal.routes.update({"/robots.txt": (404, {}, b""), "/": page()})
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual(label(findings["api.platform"]), "fail")
        self.assertEqual((document["platform"], document["sample"]), (None, None))
        for name, _ in PLATFORM_FINDINGS + SAMPLE_FINDINGS:
            self.assertEqual(label(findings[name]), "not-tested (no-platform)", name)
        # Layer 1 does not need a platform.
        self.assertEqual([label(findings[n]) for n in ("access.home", "access.robots-agents", "access.llms-txt")],
                         ["pass", "pass", "fail"])
        self.assertEqual([p.split("?")[0] for p in portal.paths()],
                         ["/robots.txt", "/", "/api/1", "/api/3/action/status_show", "/llms.txt", "/"])

    def test_a_refused_probe_is_reported_as_refused_and_ends_detection(self):
        portal = self.portal("ckan")
        portal.routes["/api/1"] = (403, {}, b"")
        document, fetcher = self.run_on(portal)
        finding = self.by_id(document)["api.platform"]
        self.assertEqual((label(finding), finding["requests"]), ("refused", [3]))
        self.assertEqual(portal.paths(), ["/robots.txt", "/", "/api/1"])
        self.assertEqual(len(fetcher.log.entries), 3 + 2)  # llms.txt and the Markdown request, blocked; no second probe

    def test_named_platform_is_confirmed_not_assumed(self):
        portal = self.portal("dkan")
        document, _ = self.run_on(portal, platform="ckan")
        self.assertEqual(label(self.by_id(document)["api.platform"]), "fail")
        self.assertNotIn("/api/1", portal.paths())
        document, _ = self.run_on(self.portal("ckan"), platform="ckan")
        self.assertEqual(document["platform"]["detected_by"], "named with --platform and confirmed")

    def test_robots_that_cannot_be_read_stops_before_any_check(self):
        portal = self.portal("dkan")
        portal.routes["/robots.txt"] = (503, {}, b"")
        document, _ = self.run_on(portal)
        self.assertEqual(portal.paths(), ["/robots.txt"])
        findings = self.by_id(document)
        self.assertEqual(label(findings["access.robots"]), "fail")
        self.assertEqual(label(findings["api.platform"]), "not-tested (robots-unreachable)")
        self.assertEqual(label(findings["access.robots-agents"]), "not-tested (robots-unreachable)")

    def test_robots_rules_apply_to_api_and_pages(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /dataset/\nDisallow: /api/3/action/datastore_search\n",
                                            content_type="text/plain")
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual(label(findings["pages.content"]), "not-tested (robots-disallowed)")
        # Resources the metadata says are not in the datastore are judged without a request.
        datastore = {label(item) for item in findings["api.datastore"]["items"]}
        self.assertEqual(datastore, {"not-tested (robots-disallowed)", "fail"})
        self.assertFalse(any(p.startswith(("/dataset/", "/api/3/action/datastore_search")) for p in portal.paths()))


class Checks(Case):
    """The paths the two fixture tables do not take."""

    def _one(self, platform="ckan", routes=None, **kwargs):
        portal = self.portal(platform, **kwargs)
        portal.routes.update(routes or {})
        document, _ = self.run_on(portal, sample_size=7)
        return self.by_id(document), portal

    def test_llms_txt_absent_or_empty(self):
        for route, word in (((404, {"Content-Type": "text/html"}, b"<h1>404</h1>"), "no llms.txt"),
                            (page(b"  \n", content_type="text/plain"), "empty"),
                            (page(b"<html>home</html>", content_type="text/plain"), "soft 404")):
            findings, _ = self._one(routes={"/llms.txt": route})
            self.assertEqual(label(findings["access.llms-txt"]), "fail")
            self.assertIn(word, findings["access.llms-txt"]["summary"])

    def test_markdown_served_on_request(self):
        findings, portal = self._one("dkan", home_markdown=True)
        self.assertEqual(label(findings["access.markdown"]), "pass")
        self.assertEqual([hit[2]["accept"] for hit in portal.hits if hit[1] == "/"], ["text/html, */*;q=0.1", "text/markdown"])

    def test_home_evidence_names_rate_limit_headers_and_guesses_the_edge(self):
        findings, _ = self._one("dkan")
        self.assertEqual(findings["access.home"]["evidence"]["rate_limit_headers"], "x-ratelimit-limit")
        self.assertIsNone(findings["access.home"]["evidence"]["edge_vendor_inferred"])
        findings, _ = self._one("ckan")
        self.assertEqual(findings["access.home"]["evidence"]["edge_vendor_inferred"], "cloudflare")
        self.assertIsNone(findings["access.home"]["evidence"]["rate_limit_headers"])

    def test_no_robots_file_names_no_agent(self):
        findings, _ = self._one(routes={"/robots.txt": (404, {}, b"")})
        self.assertEqual(label(findings["access.robots-agents"]), "pass")

    def test_an_agent_allowed_by_name_is_not_reported_as_disallowed(self):
        robots = b"User-agent: GPTBot\nDisallow: /private/\n\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n"
        findings, _ = self._one(routes={"/robots.txt": page(robots, content_type="text/plain")})
        evidence = findings["access.robots-agents"]["evidence"]
        self.assertEqual((label(findings["access.robots-agents"]), evidence["named"], evidence["disallowed"]),
                         ("fail", "CCBot, GPTBot", "CCBot"))

    def test_data_json_variants(self):
        good = {"conformsTo": "https://project-open-data.cio.gov/v1.1/schema", "dataset": [
            {"title": "t", "description": "d", "keyword": ["k"], "modified": "2026-01-01", "publisher": {"name": "p"},
             "contactPoint": {"fn": "c"}, "identifier": "i", "accessLevel": "public"}]}
        cases = [
            (fixtures.route(lambda q: (200, good)), "pass", "pass"),
            (fixtures.route(lambda q: (200, dict(good, conformsTo=""))), "pass", "fail"),
            (fixtures.route(lambda q: (200, dict(good, dataset=[]))), "pass", "fail"),
            (fixtures.route(lambda q: (200, {"datasets": []})), "fail", "not-applicable"),
            (fixtures.route(lambda q: (200, [1, 2])), "fail", "not-applicable"),
            (page(b"<html>not json</html>"), "fail", "not-applicable"),
            ((500, {}, b""), "fail", "not-applicable"),
        ]
        for route, catalogue, fields in cases:
            findings, _ = self._one("dkan", routes={"/data.json": route})
            self.assertEqual((label(findings["catalogue.dcat-us"]), label(findings["catalogue.dcat-us-fields"])), (catalogue, fields))
        self.assertIs(findings["catalogue.dcat-us-fields"]["evidence"].get("validated_against_schema"), None)
        findings, _ = self._one("ckan", routes={"/data.json": cases[0][0]})
        self.assertEqual(label(findings["catalogue.dcat-us"]), "pass")
        self.assertIs(findings["catalogue.dcat-us-fields"]["evidence"]["validated_against_schema"], False)

    def test_data_json_larger_than_the_run_reads(self):
        body = json.dumps({"conformsTo": "x", "dataset": [{"title": "t" * 100}] * 500}).encode()
        portal = self.portal("dkan")
        portal.routes["/data.json"] = page(body, content_type="application/json")
        document, _ = self.run_on(portal, limits=Limits(max_bytes=20000, hop_timeout=5, io_timeout=3), sample_size=1)
        findings = self.by_id(document)
        self.assertEqual((label(findings["catalogue.dcat-us"]), label(findings["catalogue.dcat-us-fields"])),
                         ("pass", "not-tested (error)"))
        self.assertIn("only its start was seen", findings["catalogue.dcat-us"]["summary"])

    def test_an_error_that_names_columns_passes(self):
        portal = self.portal("ckan")
        served = portal.routes["/api/3/action/datastore_search"]

        def search(handler):
            if "fields=" in handler.path:
                return fixtures.send(handler, 409, {"success": False, "error": {"__type": "Validation Error", "fields": [
                    'invalid value "oac_no_such_column"; valid columns: route, month, riders, station, reading, taken']}},
                    fixtures.CKAN_JSON)
            served(handler)
        portal.routes["/api/3/action/datastore_search"] = search
        document, _ = self.run_on(portal)
        finding = self.by_id(document)["api.error-names-columns"]
        self.assertEqual((label(finding), finding["evidence"]["status"]), ("pass", 409))

    def test_wrong_column_accepted_without_error_fails(self):
        portal = self.portal("ckan")
        ok = lambda query: (200, {"success": True, "result": {"fields": [{"id": "station", "type": "text"}],
                                                              "records": [{"station": "a"}, {"station": "b"}], "total": 2}}, fixtures.CKAN_JSON)
        portal.routes["/api/3/action/datastore_search"] = fixtures.route(ok)
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertIn("accepted without an error", findings["api.error-names-columns"]["summary"])
        self.assertEqual(label(findings["api.error-names-columns"]), "fail")
        # The same answer for every offset: paging does not work.
        self.assertEqual(label(findings["api.pagination"]), "fail")

    def test_no_table_to_probe_is_not_applicable(self):
        only_files = [dict(BY_NAME["budget"], resources=BY_NAME["budget"]["resources"][1:])]
        for platform in ("dkan", "ckan"):
            findings, _ = self._one(platform, datasets=only_files)
            for name in ("api.pagination", "api.error-names-columns", "api.sql"):
                self.assertEqual(label(findings[name]), "not-applicable", (platform, name))
            self.assertEqual(label(findings["api.datastore"]), "fail")

    def test_sql_enabled_on_ckan_passes(self):
        findings, _ = self._one("ckan", sql=True)
        self.assertEqual(label(findings["api.sql"]), "pass")

    def test_pages_without_json_ld_fail_only_that_check(self):
        findings, _ = self._one("ckan", structured_data=False)
        self.assertEqual((label(findings["pages.content"]), label(findings["pages.json-ld"])), ("pass", "fail"))

    def test_a_page_that_is_not_served_fails_for_that_dataset(self):
        findings, _ = self._one("ckan", routes={"/dataset/budget": (500, {"Content-Type": "text/html"}, b"<h1>error</h1>")})
        items = {item["key"]: label(item) for item in findings["pages.content"]["items"]}
        self.assertEqual((items[BY_NAME["budget"]["id"]], label(findings["pages.content"])), ("fail", "fail"))
        self.assertEqual(sum(1 for status in items.values() if status == "pass"), 5)
        details = {item["key"]: item["detail"] for item in findings["pages.content"]["items"]}
        self.assertEqual(details[BY_NAME["budget"]["id"]], "the page answered 500")

    def test_a_page_without_the_description_fails_for_that_dataset(self):
        shell = page(b"<html><head><title>Adopted budget</title></head><body><a href='/files/"
                     + BY_NAME["budget"]["resources"][0]["id"].encode() + b".csv'>CSV</a></body></html>")
        findings, _ = self._one("ckan", routes={"/dataset/budget": shell})
        details = {item["key"]: (item["status"], item["detail"]) for item in findings["pages.content"]["items"]}
        self.assertEqual(details[BY_NAME["budget"]["id"]], ("fail", "3 readable characters; lacks the dataset's description"))

    def test_an_offset_that_is_ignored_fails_pagination(self):
        rows = [{"station": f"s{n}"} for n in range(5)]

        def search(query):
            limit = int(query.get("limit", [100])[0])
            return fixtures._ckan_ok({"fields": [{"id": "station", "type": "text"}], "records": rows[:limit], "total": 5})
        findings, _ = self._one("ckan", routes={"/api/3/action/datastore_search": fixtures.route(search)})
        self.assertEqual(label(findings["api.pagination"]), "fail")
        self.assertIn("did not return it", findings["api.pagination"]["summary"])

    def test_sql_is_tried_on_a_table_that_has_a_row(self):
        saved = [{"key": BY_NAME[name]["id"], "distributions": [BY_NAME[name]["resources"][0]["id"]]} for name in ("parks", "air-quality")]
        portal = self.portal("ckan", sql=True)
        document, _ = self.run_on(portal, saved_sample=saved)
        self.assertEqual(label(self.by_id(document)["api.sql"]), "pass")
        self.assertIn(BY_NAME["air-quality"]["resources"][0]["id"], portal.paths()[[p.split("?")[0] for p in portal.paths()].index(
            "/api/3/action/datastore_search_sql")])

    def test_download_is_a_ranged_read_and_an_error_status_fails(self):
        gone = BY_NAME["budget"]["resources"][0]["id"]
        findings, portal = self._one("dkan", routes={f"/files/{gone}.csv": (404, {"Content-Type": "text/html"}, b"gone")})
        items = {item["key"]: (item["status"], item["detail"]) for item in findings["api.download"]["items"]}
        self.assertEqual(items[gone], ("fail", "the download answered 404"))
        ranges = [hit[2].get("range") for hit in portal.hits if hit[1].startswith("/files/")]
        self.assertEqual(ranges, ["bytes=0-1023"] * 5)

    def test_empty_catalogue_fails_native_and_samples_nothing(self):
        findings, _ = self._one("ckan", routes={"/api/3/action/package_list": fixtures.route(lambda q: fixtures._ckan_ok([]))})
        self.assertEqual(label(findings["catalogue.native"]), "fail")
        self.assertEqual(label(findings["api.datastore"]), "not-tested (no-sample)")

    def test_a_shared_dictionary_is_requested_once(self):
        shared = f"{BASE}/api/1/metastore/schemas/data-dictionary/items/sitewide"
        portal = self.portal("dkan")

        def item(query):
            document = fixtures._dkan_dataset(portal.routes["__datasets__"][4], BASE)
            for distribution in document["distribution"]:
                distribution["data"]["describedBy"] = shared
            return 200, document
        portal.routes[f"/api/1/metastore/schemas/dataset/items/{BY_NAME['transit']['id']}"] = fixtures.route(item)
        portal.routes["/api/1/metastore/schemas/data-dictionary/items/sitewide"] = fixtures.route(
            lambda query: (200, {"identifier": "sitewide", "data": {"fields": [{"name": "route"}]}}))
        document, _ = self.run_on(portal, sample_size=7)
        items = [i for i in self.by_id(document)["api.dictionary"]["items"] if i["detail"] == "1 field(s) described"]
        self.assertEqual(len(items), 3)
        self.assertEqual(portal.count("/api/1/metastore/schemas/data-dictionary/items/sitewide"), 1)
