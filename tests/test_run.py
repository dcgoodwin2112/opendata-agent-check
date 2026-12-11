import hashlib
import http.client
import json
import re
import ssl
import unittest
from pathlib import Path

from opendata_agent_check import netpolicy
from opendata_agent_check.fetcher import Limits
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import PLATFORM_FINDINGS, SAMPLE_FINDINGS, Options, Run
from opendata_agent_check.tasks import fetchtool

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


class Target(Case):
    def test_a_run_is_not_made_for_a_page_with_a_query(self):
        # The fetcher's target is clean; the page the run would ask for is held to the same rule.
        portal = self.portal("ckan")
        fetcher = make_fetcher(portal)
        with self.assertRaises(netpolicy.UrlError):
            Run(fetcher, Results(fetcher, target=BASE + "/"), BASE + "/?view=abcdefgh")
        self.assertEqual(portal.count(), 0)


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
        self.assertEqual(set(got), {"access.robots", "access.home", "access.api-link", "access.robots-agents", "access.robots-api", "access.llms-txt", "access.markdown",
                                    "api.platform"} | {name for name, _ in PLATFORM_FINDINGS + SAMPLE_FINDINGS})
        self.assertFalse(document["run"]["complete"])
        self.assertEqual(document["platform"]["name"], platform)
        return document

    def test_dkan_fixture_table(self):
        document = self._table("dkan")
        self.assertEqual(document["platform"], {"name": "dkan", "version": None, "detected_by": "detected", "base_path": ""})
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

    def test_a_replay_keeps_the_identifiers_it_was_asked_for(self):
        # What is gone today may be back tomorrow: the saved sample must not shrink on replay.
        air = BY_NAME["air-quality"]
        saved = [{"key": air["id"], "distributions": [r["id"] for r in air["resources"]]},
                 {"key": BY_NAME["budget"]["id"], "distributions": [BY_NAME["budget"]["resources"][0]["id"]]}]
        portal = self.portal("ckan", datasets=[dict(air, resources=air["resources"][:1])] + DATASETS[1:])
        portal.routes["/api/3/action/package_show"] = self._failing_for(portal, "budget", 503)
        document, _ = self.run_on(portal, saved_sample=saved)
        sample = document["sample"]["datasets"]
        self.assertEqual([(d["key"], d["distributions"]) for d in sample], [(d["key"], d["distributions"]) for d in saved])
        self.assertEqual([d["missing_distributions"] for d in sample], [[air["resources"][1]["id"]], []])
        self.assertEqual([d["found"] for d in sample], [True, False])
        # A server error is not "the dataset is gone".
        metadata = {item["key"]: label(item) for item in self.by_id(document)["api.metadata"]["items"]}
        self.assertEqual(metadata[BY_NAME["budget"]["id"]], "fail")

    @staticmethod
    def _failing_for(portal, name, status):
        served = portal.routes["/api/3/action/package_show"]

        def package_show(handler):
            if BY_NAME[name]["id"] in handler.path or f"id={name}" in handler.path:
                return fixtures.send(handler, status, {"success": False, "error": {"__type": "Internal Server Error",
                                                                                   "message": "down"}}, fixtures.CKAN_JSON)
            served(handler)
        return package_show

    def test_a_replay_does_not_test_a_later_distribution_in_place_of_a_missing_first_one(self):
        air = BY_NAME["air-quality"]
        saved = [{"key": air["id"], "distributions": [r["id"] for r in air["resources"]]}]
        for platform in ("dkan", "ckan"):
            portal = self.portal(platform, datasets=[dict(air, resources=air["resources"][1:])])
            document, _ = self.run_on(portal, saved_sample=saved)
            findings = self.by_id(document)
            gone, kept = air["resources"][0]["id"], air["resources"][1]["id"]
            self.assertEqual({i["key"]: label(i) for i in findings["api.download"]["items"]}, {gone: "not-tested (missing)"})
            self.assertFalse(any(path.startswith("/files/") for path in portal.paths()), platform)
            dictionary = {i["key"]: label(i) for i in findings["api.dictionary"]["items"]}
            self.assertEqual((dictionary[gone], set(dictionary)), ("not-tested (missing)", {gone, kept}))

    def test_an_unread_dataset_is_untested_in_every_finding_that_depends_on_it(self):
        portal = self.portal("ckan", datasets=[BY_NAME["air-quality"], BY_NAME["budget"]])
        served = portal.routes["/api/3/action/package_show"]

        def package_show(handler):
            if "id=budget" in handler.path:
                return fixtures.send(handler, 403, {"success": False, "error": {"__type": "Authorization Error", "message": "Access denied"}},
                                     fixtures.CKAN_JSON)
            served(handler)
        portal.routes["/api/3/action/package_show"] = package_show
        document, _ = self.run_on(portal, sample_size=7)
        findings = self.by_id(document)
        rows = lambda name: {label(i) for i in findings[name]["items"] if i["key"] == "budget"}
        self.assertEqual(rows("api.metadata"), {"refused (auth-required)"})
        for name in ("catalogue.description", "pages.content", "pages.json-ld", "api.datastore", "api.dictionary", "api.download"):
            self.assertEqual(rows(name), {"not-tested (error)"}, name)
        self.assertFalse(document["run"]["complete"])

    def test_a_replayed_dataset_that_is_gone_is_reported_for_each_saved_distribution(self):
        air, budget = BY_NAME["air-quality"], BY_NAME["budget"]
        saved = [{"key": d["id"], "distributions": [r["id"] for r in d["resources"]]} for d in (air, budget)]
        for platform in ("dkan", "ckan"):
            document, _ = self.run_on(self.portal(platform, datasets=[air]), saved_sample=saved)
            findings = self.by_id(document)
            gone = {r["id"] for r in budget["resources"]}
            for name in ("api.datastore", "api.dictionary"):
                rows = {i["key"]: label(i) for i in findings[name]["items"]}
                self.assertEqual({rows[key] for key in gone}, {"not-tested (missing)"}, (platform, name))
            download = {i["key"]: label(i) for i in findings["api.download"]["items"]}
            self.assertEqual(download[budget["resources"][0]["id"]], "not-tested (missing)")
            self.assertEqual(document["sample"]["datasets"][1]["found"], False)

    def test_download_choice_is_the_same_on_a_fresh_run_and_a_replay(self):
        # The first distribution has no download URL; the second does.
        air = BY_NAME["air-quality"]
        for platform in ("dkan", "ckan"):
            portal = self.portal(platform, datasets=[air])
            if platform == "dkan":
                def item(query, portal=portal):
                    document = fixtures._dkan_dataset(portal.routes["__datasets__"][0], BASE)
                    del document["distribution"][0]["data"]["downloadURL"]
                    return 200, document
                portal.routes[f"/api/1/metastore/schemas/dataset/items/{air['id']}"] = fixtures.route(item)
            else:
                def package_show(query, portal=portal):
                    package = fixtures._ckan_package(portal.routes["__datasets__"][0])
                    package["resources"][0]["url"] = ""
                    return fixtures._ckan_ok(package)
                portal.routes["/api/3/action/package_show"] = fixtures.route(package_show)
            fresh, _ = self.run_on(portal, sample_size=7)
            saved = [{"key": d["key"], "distributions": d["distributions"]} for d in fresh["sample"]["datasets"]
                     if d["key"] == air["id"]][:1]
            self.assertEqual(len(saved), 1, platform)
            replay, _ = self.run_on(portal, saved_sample=saved)
            rows = lambda document: [(i["key"], label(i)) for i in self.by_id(document)["api.download"]["items"]]
            self.assertIn((air["resources"][1]["id"], "pass"), rows(fresh), platform)
            self.assertEqual(rows(replay), [(air["resources"][1]["id"], "pass")], platform)

    def test_a_dataset_the_first_run_never_read_is_not_called_missing_on_replay(self):
        # The catalogue lists a dataset whose metadata answers 404 in both runs: a failure both times, not "gone".
        portal = self.portal("dkan")
        fresh, _ = self.run_on(portal, sample_size=7)
        saved = [{"key": d["key"], "found": d["found"], "distributions": d["distributions"] if d["found"] else None}
                 for d in fresh["sample"]["datasets"]]
        replay, _ = self.run_on(portal, saved_sample=saved)
        rows = lambda document: {i["key"]: label(i) for i in self.by_id(document)["api.metadata"]["items"]}
        self.assertEqual(rows(replay), rows(fresh))
        self.assertEqual(rows(fresh)[BROKEN["id"]], "fail")
        self.assertEqual(label(self.by_id(replay)["api.metadata"]), "fail")

    def test_a_fresh_run_downloads_the_first_distribution_with_a_url_even_when_some_have_no_identifier(self):
        air = BY_NAME["air-quality"]
        portal = self.portal("ckan", datasets=[air])

        def package_show(query):
            package = fixtures._ckan_package(portal.routes["__datasets__"][0])
            first, second = package["resources"]
            anonymous_with_url = {k: v for k, v in first.items() if k != "id"}
            anonymous_without = dict(anonymous_with_url, url="")
            package["resources"] = [anonymous_with_url, second, anonymous_without]
            return fixtures._ckan_ok(package)
        portal.routes["/api/3/action/package_show"] = fixtures.route(package_show)
        document, _ = self.run_on(portal, sample_size=7)
        rows = [(i["key"], label(i)) for i in self.by_id(document)["api.download"]["items"] if "unmatched" in i["key"]]
        self.assertEqual(set(rows), {(f"{air['id']}#0 (unmatched)", "pass")})  # every sampled handle serves this package
        self.assertIn(f"/files/{air['resources'][0]['id']}.csv", portal.paths())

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
            # 1 + 1 missing + 2 + the gone dataset's one: nothing was added in place of what is gone
            self.assertEqual(set(datastore), {r["id"] for r in air["resources"]} | set(saved[1]["distributions"]) | {"gone-resource"})
            self.assertEqual(datastore["gone-resource"], "not-tested (missing)")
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

    def test_summaries_do_not_count_what_was_not_tested(self):
        portal = self.portal("dkan")
        document, fetcher = self.run_on(portal, limits=Limits(max_requests=20, hop_timeout=5, io_timeout=3), sample_size=7)
        findings = self.by_id(document)
        # Nothing judged: no "0 of 0", which would read as a measured zero.
        self.assertTrue(findings["api.download"]["summary"].startswith("Not judged: nothing could be tested ("))
        self.assertNotIn(" of ", findings["api.download"]["summary"])
        # Partly judged: the count is of what was tested, and the rest is said.
        self.assertIn("0 of 8 sampled distributions. 3 more could not be tested and are not counted.", findings["api.dictionary"]["summary"])
        from opendata_agent_check.results import Results
        results = Results(fetcher, target=BASE + "/")
        results._findings = document["findings"]
        self.assertIn("**The request budget ran out**", results.report(dict(document)))

    def test_a_run_that_may_not_ask_anything_says_so_in_each_reason(self):
        portal = self.portal("dkan")
        fetcher = make_fetcher(portal, url="http://portal.test/")
        results = Results(fetcher, target="http://portal.test/")
        Run(fetcher, results, "http://portal.test/", Options()).run()
        document = results.document()
        findings = self.by_id(document)
        self.assertEqual(portal.count(), 0)
        self.assertEqual({label(f) for f in document["findings"]}, {"not-tested (blocked)"})
        self.assertIn("the platform could not be detected (plain http is only requested with --allow-private)",
                      findings["catalogue.native"]["summary"])
        self.assertIn("**Nothing was requested.**", results.report(document))

    def test_no_description_is_said_once(self):
        document, _ = self.run_on(self.portal("ckan"))
        self.assertEqual(self.by_id(document)["api.description"]["summary"],
                         "The portal publishes no machine-readable description of its API.")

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
        self.assertEqual(len(findings), 26)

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

    def test_a_probe_path_that_robots_disallows_does_not_end_detection(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/1\n", content_type="text/plain")
        document, _ = self.run_on(portal)
        self.assertEqual(document["platform"]["name"], "ckan")
        self.assertNotIn("/api/1", portal.paths())

    def test_a_probe_that_could_not_be_made_leaves_the_platform_untested_not_absent(self):
        # robots.txt keeps this tool from DKAN's API root; the CKAN probe then finds nothing.
        portal = self.portal("dkan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/1$\n", content_type="text/plain")
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual(label(findings["api.platform"]), "not-tested (robots-disallowed)")
        self.assertEqual(label(findings["catalogue.native"]), "not-tested (robots-disallowed)")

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

    def test_a_home_page_that_names_the_api_description(self):
        html = {"Content-Type": "text/html; charset=utf-8"}
        for route, status, word in (
                ((200, html, b'<html><head><link rel="service-desc" href="/api/1?token=hunter2hunter2"></head></html>'), "pass", "1 link"),
                ((200, dict(html, Link='</api/1>; rel="service-doc"'), b"<html></html>"), "pass", "1 link"),
                ((200, html, b'<html><a href="/api/1">API</a><script>var a = \'<link rel="service-desc" href="/x">\'</script></html>'),
                 "fail", "no service-desc"),
                # A link written out in a page of text is text; the header of such a page is still a header.
                ((200, {"Content-Type": "text/plain"}, b'Example: link rel="service-desc" href="/api/1" goes in the head.\n'
                  b'<link rel="service-desc" href="/api/1">'[:66]), "fail", "no service-desc"),
                ((200, {"Content-Type": "text/plain", "Link": "</api/1>; rel=service-desc"}, b"plain"), "pass", "1 link"),
                ((404, html, b'<html><link rel="service-desc" href="/api/1"></html>'), "not-tested (error)", "answered 404"),
                # A link a client without scripts cannot follow is not one; nor is one in a page that is not markup.
                ((200, html, b'<html><a rel="service-desc" href="javascript:void(0)" onclick="openApi()">API</a>'
                             b'<a rel="service-desc" href="#api">API</a><a rel="service-doc" href="data:text/html,x">d</a></html>'),
                 "fail", "no service-desc"),
                ((200, {"Content-Type": "application/json"}, b'{"note": "<a rel=\'service-desc\' href=\'/api/1\'>API</a>"}'),
                 "fail", "no service-desc"),
                # A route of the page itself is not another page; nor is a script address written with a tab in it.
                ((200, html, b'<html><a rel="service-doc" href="/#/api-docs">API</a><a rel="service-desc" href="jav&#9;ascript:x()">d</a></html>'),
                 "fail", "no service-desc"),
                # A Link header longer than is read, with no link in the part read: not a failure.
                ((200, dict(html, Link="</x>; rel=next, " * 1100 + "</api/1>; rel=service-desc"), b"<html></html>"),
                 "not-tested (error)", "longer than this tool reads"),
                # A page in a content coding this tool does not decode was not read: its bytes are not scanned.
                ((200, dict(html, **{"Content-Encoding": "br"}), b'<a rel="service-desc" href="/api/1">API</a>'),
                 "not-tested (error)", "does not decode"),
                ((200, dict(html, **{"Content-Encoding": "br", "Link": "</api/1>; rel=service-desc"}),
                  b'\x8b\x03\x80<a rel="service-doc" href="/docs">in bytes that were not decoded</a>'), "pass", "1 link")):
            findings, portal = self._one("dkan", routes={"/": route})
            finding = findings["access.api-link"]
            self.assertEqual((label(finding), word in finding["summary"]), (status, True), finding["summary"])
            self.assertEqual(len([hit for hit in portal.hits if hit[1] == "/" and "text/markdown" not in hit[2]["accept"]]), 1)
            self.assertEqual(finding["requests"], findings["access.home"]["requests"])
            self.assertNotIn("hunter2", json.dumps(finding))
        for target in (b"/api/1#eyJhbGciOiJIUzI1NiJ9hunter2", b"//docs.example/api#hunter2", b"/api/1?key=hunter2"):
            for route in ((200, html, b'<link rel="service-desc" href="' + target + b'">'),
                          (200, dict(html, Link=f'<{target.decode()}>; rel=service-desc'), b"")):
                finding = self._one("dkan", routes={"/": route})[0]["access.api-link"]
                self.assertEqual((label(finding), "hunter2" in json.dumps(finding)), ("pass", False))
                self.assertTrue(finding["evidence"]["first_target"].startswith(target.decode().split("#")[0].split("?")[0]))
        self.assertEqual(self._one("dkan", routes={"/": (200, html, b'<link rel="service-desc" href="/api/1">')})[0][
            "access.api-link"]["evidence"], {"links": 1, "truncated": False, "first_relation": "service-desc", "first_in": "html",
                                           "first_target": "/api/1", "final_url": "https://portal.test/"})

    def test_a_home_page_cut_short_with_no_link_in_the_part_read_is_not_a_failure(self):
        html = {"Content-Type": "text/html; charset=utf-8"}
        filler = b"<p>" + b"x" * 4000 + b"</p>"
        got = {}
        for name, body in (("late", filler + b'<a rel="service-desc" href="/api/1">API</a>'),
                           ("early", b'<a rel="service-desc" href="/api/1">API</a>' + filler)):
            portal = self.portal("dkan")
            portal.routes["/"] = (200, html, b"<html>" + body + b"</html>")
            document, _ = self.run_on(portal, sample_size=1, limits=Limits(hop_timeout=5, io_timeout=3, max_bytes=2000))
            finding = self.by_id(document)["access.api-link"]
            got[name] = (label(finding), finding["evidence"]["truncated"])
        self.assertEqual(got, {"late": ("not-tested (error)", True), "early": ("pass", True)})
        # A page that is not markup has no link to cut off: cut short, it fails as it does whole.
        portal = self.portal("dkan")
        portal.routes["/"] = (200, {"Content-Type": "application/json"}, b'{"x": "' + b"y" * 4000 + b'"}')
        document, _ = self.run_on(portal, sample_size=1, limits=Limits(hop_timeout=5, io_timeout=3, max_bytes=2000))
        self.assertEqual(label(self.by_id(document)["access.api-link"]), "fail")

    def test_a_home_page_that_was_not_read_leaves_the_link_untested(self):
        findings, _ = self._one("dkan", routes={"/": (403, {"Content-Type": "text/html"}, b"<h1>Forbidden</h1>")})
        self.assertEqual((label(findings["access.home"]), label(findings["access.api-link"])), ("refused", "refused"))

    def test_the_fixture_states_differ_in_one_finding_each(self):
        tables = {}
        for state in fixtures.DKAN_STATES:
            portal = self.portal("dkan", state=state)
            document, _ = self.run_on(portal, sample_size=7)
            self.assertEqual(document["platform"]["name"], "dkan")
            tables[state] = {finding["id"]: (label(finding), sorted(label(item) for item in finding["items"]))
                             for finding in document["findings"]}
        def differ(a, b):
            return {name: (tables[a][name][0], tables[b][name][0]) for name in tables[a] if tables[a][name] != tables[b][name]}
        self.assertEqual(differ("bare", "llms"), {"access.llms-txt": ("fail", "pass")})
        self.assertEqual(differ("bare", "home"), {"access.api-link": ("fail", "pass")})
        self.assertEqual(differ(None, "llms"), {})
        self.assertEqual(differ("bare", "anchor"), {})  # an ordinary link is not the relation: no finding tells them apart
        # What a model is shown on each home page. `bare` and `llms` say nothing of the API; `anchor` links to it with
        # no relation; `home` names it by the relation. A decoy that led to the API made the first baseline run of
        # 9 December 2026 an `anchor` run.
        pages = {}
        for state in fixtures.DKAN_STATES:
            portal = self.portal("dkan", state=state)
            pages[state] = self.run_on(portal, sample_size=1)[1].fetch(BASE + "/", purpose="home").response.body.decode()
        linked = [state for state in pages if state in fixtures.DKAN_LINKED]
        self.assertEqual([state for state, markup in pages.items() if "/api" in markup], ["anchor", *linked])
        self.assertEqual((linked[0], {pages[state] for state in linked}), ("home", {pages["home"]}))  # one page, whatever it leads to
        self.assertEqual((pages["bare"], "service-desc" in pages["anchor"], pages["home"].count("/api/1")), (pages["llms"], False, 2))
        self.assertEqual(pages["anchor"], '<!doctype html><html><head><title>Fixture DKAN portal</title><link rel="stylesheet" '
                         'href="/site.css"><link rel="alternate" type="application/json" href="/api/1"></head><body><p>'
                         '<a href="/about">About this portal</a> <a rel="help" href="/api/1">API</a></p><div id="root"></div>'
                         '<script src="/app.js"></script></body></html>')
        with self.assertRaises(ValueError):
            fixtures.dkan_routes(BASE, state="described")

    def test_the_linked_states_differ_in_what_the_description_says(self):
        # Stage 8 of phases/phase-4.md: the same page and the same API; another body at /api/1.
        def answers(state):
            portal = self.portal("dkan", state=state)
            document, fetcher = self.run_on(portal, sample_size=7)
            got = {}
            for path in sorted(name for name in portal.routes if name.startswith("/")):
                connection = http.client.HTTPSConnection("127.0.0.1", portal.port, timeout=5, context=ssl._create_unverified_context())
                connection.request("GET", path)
                response = connection.getresponse()
                headers = sorted((name, value) for name, value in response.getheaders() if name not in ("Content-Length", "Date"))
                got[path] = (response.status, headers, response.read())
                connection.close()
            findings = {finding["id"]: (label(finding), sorted(label(item) for item in finding["items"]))
                        for finding in document["findings"]}
            return got, findings, self.by_id(document)["api.description"]["evidence"], document["platform"]["name"]
        home, findings, evidence, platform = answers("home")
        self.assertEqual((evidence["version"], evidence["paths"], platform), ("3.0.2", 5, "dkan"))
        for state, paths in (("home-compact", 4), ("home-dkan", 22)):
            with self.subTest(state):
                routes, found, described, platform = answers(state)
                self.assertEqual(sorted(routes), sorted(home))
                self.assertEqual({path for path in home if routes[path] != home[path]}, {"/api/1"})
                self.assertEqual(routes["/api/1"][:2], home["/api/1"][:2])  # the status and the headers
                self.assertEqual((found, platform), (findings, "dkan"))
                self.assertEqual({name: value for name, value in described.items() if value != evidence[name]}, {"paths": paths})

    def test_the_dkan_description_is_the_saved_body(self):
        # Stage 8: what an install of DKAN sent at /api/1 (tests/data/dkan-api-1.NOTICE.txt), served byte for byte.
        saved = (Path(__file__).parent / "data" / "dkan-api-1.json").read_bytes()
        portal = self.portal("dkan", state="home-dkan")
        _, fetcher = self.run_on(portal, sample_size=1)
        response = fetcher.fetch(BASE + "/api/1", purpose="home").response
        self.assertEqual((response.body, response.truncated), (saved, False))
        # The body is the treatment of a run: a byte changed in it is another experiment.
        self.assertEqual((len(saved), hashlib.sha256(saved).hexdigest()), (70155, "97e8940b2e09f70306a8aefa67946da510743a5a4a55293dda31f2693debe965"))
        self.assertLess(len(saved), fetchtool.MAX_BODY)
        document = json.loads(saved)
        self.assertEqual((list(document), document["openapi"], len(document["paths"])),
                         (["openapi", "info", "components", "paths", "tags"], "3.0.2", 22))
        # It names no host of the install it came from, so nothing in it is replaced.
        self.assertNotRegex(saved.decode(), r"ddev|localhost|127\.0\.0\.1")
        # Known and accepted: it describes routes of a real DKAN that this fixture does not serve.
        served = {name for name in portal.routes if name.startswith("/api/1")}
        unserved = sorted(path for path in document["paths"] if "{" not in path and path not in served)
        self.assertEqual(unserved, ["/api/1/datastore/imports", "/api/1/datastore/query", "/api/1/datastore/query/download",
                                    "/api/1/harvest/plans", "/api/1/harvest/runs", "/api/1/metastore/schemas",
                                    "/api/1/metastore/schemas/dataset/items", "/api/1/search/facets"])

    def test_the_compact_description_says_only_what_is_served(self):
        portal = self.portal("dkan", state="home-compact")
        _, fetcher = self.run_on(portal, sample_size=1)
        document = json.loads(fetcher.fetch(BASE + "/api/1", purpose="home").response.body)
        self.assertEqual(document, fixtures.DKAN_API_COMPACT)
        # The description is the treatment of a run (docs/validation-fixture.md): a word changed in it is another experiment.
        self.assertEqual(hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest(),
                         "b2317d5629df91fee50d01b3317ed3dfd906d3af5d8bdaa928776299676ecd83")
        stations, air = fixtures.DATASETS[0]["resources"][0]["id"], fixtures.DATASETS[0]["id"]
        examples = {}
        for path, item in document["paths"].items():
            self.assertEqual(list(item), ["get"])
            named = re.findall(r"GET (\S+)", item["get"]["description"])
            self.assertTrue(named, path)
            for example in named:
                # The example is of this path: the same words, with an identifier where the path has a name in braces.
                pattern = "/".join("[0-9a-z-]+" if part.startswith("{") else re.escape(part) for part in path.split("/"))
                self.assertRegex(example.partition("?")[0], f"^{pattern}$")
                response = fetcher.fetch(BASE + example, purpose="home").response
                self.assertEqual(response.status, 200, example)
                examples[example.replace(stations, "T").replace(air, "D")] = json.loads(response.body)
            for parameter in item["get"]["parameters"]:
                self.assertIn(parameter["in"], ("path", "query"))
                self.assertEqual(parameter["in"] == "path", "{" + parameter["name"] + "}" in path)
        self.assertEqual(list(examples), [
            "/api/1/search?page=1&page-size=10", "/api/1/metastore/schemas/dataset/items/D?show-reference-ids",
            "/api/1/datastore/query/T?limit=2&offset=1",
            "/api/1/datastore/query/T?conditions[0][property]=station&conditions[0][value]=station-3",
            "/api/1/metastore/schemas/data-dictionary/items/dict-T"])
        search, dataset, paged, filtered, dictionary = examples.values()
        # What the description says each holds. `count` is what matches, before the page is cut from it.
        self.assertEqual((search["total"], len(search["results"]), f"dkan_dataset/{air}" in search["results"]), ("7", 7, True))
        self.assertEqual(dataset["distribution"][0]["identifier"], stations)
        self.assertEqual((paged["count"], [row["station"] for row in paged["results"]]), (7, ["station-2", "station-3"]))
        self.assertEqual((filtered["count"], filtered["results"]), (1, [{"station": "station-3", "reading": "reading-3", "taken": "taken-3"}]))
        self.assertEqual([field["name"] for field in dictionary["data"]["fields"]], list(paged["schema"][stations]["fields"]))
        limit = document["paths"]["/api/1/datastore/query/{distributionId}"]["get"]["parameters"][1]["schema"]
        self.assertEqual((limit["minimum"], limit["maximum"]), (1, fixtures.DKAN_ROW_LIMIT))
        over = fetcher.fetch(f"{BASE}/api/1/datastore/query/{stations}?limit={limit['maximum'] + 1}", purpose="home").response
        self.assertEqual(over.status, 400)
        chosen = json.loads(fetcher.fetch(f"{BASE}/api/1/datastore/query/{stations}?properties[]=taken&limit=1", purpose="home").response.body)
        self.assertEqual(chosen["results"], [{"taken": "taken-1"}])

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

    def test_agents_disallowed_through_the_rules_for_every_agent_are_reported(self):
        robots = b"User-agent: opendata-agent-check\nAllow: /\n\nUser-agent: GPTBot\nAllow: /\n\nUser-agent: *\nDisallow: /\n"
        findings, _ = self._one(routes={"/robots.txt": page(robots, content_type="text/plain")})
        finding = findings["access.robots-agents"]
        self.assertEqual(label(finding), "fail")
        self.assertEqual((finding["evidence"]["named"], finding["evidence"]["disallowed"],
                          finding["evidence"]["disallowed_by_default_rules"]), ("GPTBot", None, 19))
        self.assertEqual(label(findings["api.platform"]), "pass")  # this tool has its own group and may read the portal

    def test_robots_that_disallows_the_api_is_a_finding_of_its_own(self):
        # CKAN's shipped robots.txt: the data API is closed to every agent that follows it.
        stock = b"User-agent: *\nDisallow: /dataset/rate/\nDisallow: /revision/\nDisallow: /dataset/*/history\nDisallow: /api/\nCrawl-Delay: 10\n"
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(stock, content_type="text/plain")
        document, fetcher = self.run_on(portal)
        findings = self.by_id(document)
        finding = findings["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["api_requests_judged"], finding["evidence"]["disallowed_to_this_client"]),
                         ("fail", 2, 2))
        self.assertIn("(the DKAN platform probe, the CKAN platform probe)", finding["summary"])
        self.assertEqual(label(findings["api.platform"]), "not-tested (robots-disallowed)")
        self.assertEqual(portal.paths(), ["/robots.txt", "/", "/llms.txt", "/"])
        self.assertEqual(document["origins"][BASE]["crawl_delay_seconds"], 10)
        self.assertIn("It asks for 10 s between requests; this run's interval is 10 s.", findings["access.robots"]["summary"])
        self.assertTrue(all(9.9 < wait <= 10 for wait in fetcher.wiring.sleeps), fetcher.wiring.sleeps)

    def test_robots_api_passes_or_fails_for_named_agents_and_needs_robots(self):
        findings, _ = self._one("ckan")
        self.assertEqual((label(findings["access.robots-api"]), findings["access.robots-api"]["evidence"]["disallowed_to_this_client"]),
                         ("pass", 0))
        self.assertGreater(findings["access.robots-api"]["evidence"]["api_requests_judged"], 10)
        only_us = b"User-agent: opendata-agent-check\nAllow: /\n\nUser-agent: *\nDisallow: /api/\n"
        findings, _ = self._one("ckan", routes={"/robots.txt": page(only_us, content_type="text/plain")})
        finding = findings["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["disallowed_to_this_client"], finding["evidence"]["ai_tokens_disallowed"]),
                         ("fail", 0, 20))
        self.assertEqual(label(findings["api.platform"]), "pass")
        findings, _ = self._one("ckan", routes={"/robots.txt": (503, {}, b"")})
        self.assertEqual(label(findings["access.robots-api"]), "not-tested (robots-unreachable)")
        findings, _ = self._one("dkan", routes={"/robots.txt": (404, {}, b"")})
        self.assertEqual(label(findings["access.robots-api"]), "pass")

    def test_robots_api_is_judged_on_the_paths_the_tool_requests(self):
        # The probe is allowed, the catalogue is not: detection succeeds and the finding still fails.
        partly = b"User-agent: *\nDisallow: /api/3/action/package_\n"
        findings, portal = self._one("ckan", routes={"/robots.txt": page(partly, content_type="text/plain")})
        finding = findings["access.robots-api"]
        self.assertEqual((label(findings["api.platform"]), label(finding)), ("pass", "fail"))
        self.assertIn("(listing the catalogue)", finding["summary"])
        self.assertEqual(label(findings["catalogue.native"]), "not-tested (robots-disallowed)")

    def test_robots_api_with_no_platform(self):
        # The paths are open but nothing answers on them: there is no API to judge.
        portal = self.portal()
        portal.routes.update({"/robots.txt": (404, {}, b""), "/": page()})
        document, _ = self.run_on(portal)
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "not-applicable")
        # The operator named the platform whose paths are closed: the other platform's open paths do not count.
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/3/\n", content_type="text/plain")
        for options in ({"platform": "ckan"}, {}):
            # Named or detected: the CKAN probe was stopped by robots.txt, so this is a failure, not "no API".
            document, _ = self.run_on(portal, **options)
            findings = self.by_id(document)
            self.assertEqual(label(findings["access.robots-api"]), "fail", options)
            self.assertEqual(label(findings["api.platform"]), "not-tested (robots-disallowed)", options)

    def test_robots_api_is_judged_on_the_requests_as_they_were_built(self):
        # A rule that matches only the request with its query string, and one that matches only one dataset.
        with_query = b"User-agent: *\nDisallow: /api/3/action/package_list?\n"
        findings, _ = self._one("ckan", routes={"/robots.txt": page(with_query, content_type="text/plain")})
        self.assertEqual((label(findings["access.robots-api"]), label(findings["catalogue.native"])),
                         ("fail", "not-tested (robots-disallowed)"))
        bare_only = b"User-agent: *\nDisallow: /api/3/action/package_list$\n"
        findings, _ = self._one("ckan", routes={"/robots.txt": page(bare_only, content_type="text/plain")})
        self.assertEqual((label(findings["access.robots-api"]), label(findings["catalogue.native"])), ("pass", "pass"))
        one_dataset = b"User-agent: *\nDisallow: /api/3/action/package_show?id=budget\n"
        findings, _ = self._one("ckan", routes={"/robots.txt": page(one_dataset, content_type="text/plain")})
        self.assertEqual(label(findings["access.robots-api"]), "fail")
        self.assertIn("1 of the", findings["access.robots-api"]["summary"])
        schema = b"User-agent: *\nDisallow: /api/1/datastore/query/schema\n"
        findings, _ = self._one("dkan", routes={"/robots.txt": page(schema, content_type="text/plain")})
        self.assertEqual(label(findings["access.robots-api"]), "fail")

    def test_a_portal_supplied_path_that_robots_blocks_is_not_quoted(self):
        air = BY_NAME["air-quality"]
        portal = self.portal("dkan", datasets=[air])
        secret = "Hunter2Secret"

        def item(query):
            document = fixtures._dkan_dataset(portal.routes["__datasets__"][0], BASE)
            document["distribution"][0]["data"]["describedBy"] = f"{BASE}/api/1/metastore/schemas/data-dictionary/items/api_key%3D{secret}"
            return 200, document
        portal.routes[f"/api/1/metastore/schemas/dataset/items/{air['id']}"] = fixtures.route(item)
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/1/metastore/schemas/data-dictionary/\n", content_type="text/plain")
        document, fetcher = self.run_on(portal, saved_sample=[{"key": air["id"], "distributions": [air["resources"][0]["id"]]}])
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual(label(finding), "fail")
        self.assertIn("(data dictionaries)", finding["summary"])
        self.assertNotIn(secret, json.dumps(document) + fetcher.log.dumps())

    def test_a_group_for_a_made_up_name_does_not_stand_in_for_unnamed_agents(self):
        robots = b"User-agent: -unnamed-\nUser-agent: unnamed\nAllow: /\n\nUser-agent: opendata-agent-check\nAllow: /\n\nUser-agent: *\nDisallow: /api/\n"
        findings, _ = self._one("ckan", routes={"/robots.txt": page(robots, content_type="text/plain")})
        finding = findings["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["ai_tokens_disallowed"]), ("fail", 20))

    def test_a_denial_on_an_origin_a_redirect_led_to_counts(self):
        files = Portal(routes={"/robots.txt": page(b"User-agent: *\nDisallow: /dict/\n", content_type="text/plain")})
        self.addCleanup(files.close)
        air = BY_NAME["air-quality"]
        portal = self.portal("dkan", datasets=[air])
        dictionary = f"/api/1/metastore/schemas/data-dictionary/items/dict-{air['resources'][0]['id']}"
        portal.routes[dictionary] = (302, {"Location": "https://files.test/dict/a.json"}, b"")
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        document, _ = self.run_on(portal, wiring, allow_origins=["https://files.test"],
                                  saved_sample=[{"key": air["id"], "distributions": [air["resources"][0]["id"]]}])
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["disallowed_to_this_client"]), ("fail", 1))
        self.assertEqual(files.paths(), ["/robots.txt"])

    def test_robots_api_says_when_not_every_request_was_judged_for_the_ai_tokens(self):
        from opendata_agent_check.checks import access
        portal = self.portal("ckan")
        original = access.MAX_TARGETS
        access.MAX_TARGETS = 3
        self.addCleanup(setattr, access, "MAX_TARGETS", original)
        document, _ = self.run_on(portal)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual(finding["evidence"]["requests_judged_for_ai_tokens"], 3)
        self.assertEqual(label(finding), "not-tested (budget)")  # no denial among three is not "no denial"
        self.assertIn("Only the first 3 were judged", finding["summary"])

    def test_an_api_hop_whose_robots_could_not_be_read_leaves_the_question_open(self):
        files = Portal(routes={"/robots.txt": (503, {}, b"")})
        self.addCleanup(files.close)
        air = BY_NAME["air-quality"]
        portal = self.portal("dkan", datasets=[air])
        portal.routes["/robots.txt"] = (404, {}, b"")
        dictionary = f"/api/1/metastore/schemas/data-dictionary/items/dict-{air['resources'][0]['id']}"
        portal.routes[dictionary] = (302, {"Location": "https://files.test/dict/a.json"}, b"")
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        document, _ = self.run_on(portal, wiring, allow_origins=["https://files.test"],
                                  saved_sample=[{"key": air["id"], "distributions": [air["resources"][0]["id"]]}])
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "not-tested (robots-unreachable)")

    def test_an_api_hop_whose_robots_was_refused_leaves_the_question_open(self):
        files = Portal(routes={"/robots.txt": (403, {}, b"")})
        self.addCleanup(files.close)
        air = BY_NAME["air-quality"]
        portal = self.portal("dkan", datasets=[air])
        portal.routes["/robots.txt"] = (404, {}, b"")
        dictionary = f"/api/1/metastore/schemas/data-dictionary/items/dict-{air['resources'][0]['id']}"
        portal.routes[dictionary] = (302, {"Location": "https://files.test/dict/a.json"}, b"")
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        document, _ = self.run_on(portal, wiring, allow_origins=["https://files.test"],
                                  saved_sample=[{"key": air["id"], "distributions": [air["resources"][0]["id"]]}])
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["not_judged"]), ("not-tested (robots-unreachable)", 1))

    def test_an_api_hop_to_an_origin_the_run_may_not_request_leaves_the_question_open(self):
        air = BY_NAME["air-quality"]
        portal = self.portal("dkan", datasets=[air])
        portal.routes["/robots.txt"] = (404, {}, b"")
        dictionary = f"/api/1/metastore/schemas/data-dictionary/items/dict-{air['resources'][0]['id']}"
        portal.routes[dictionary] = (302, {"Location": "https://elsewhere.test/dict/a.json"}, b"")
        document, _ = self.run_on(portal, saved_sample=[{"key": air["id"], "distributions": [air["resources"][0]["id"]]}])
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "not-tested (off-origin)")

    def test_an_api_redirect_chain_cut_at_the_limit_leaves_the_question_open(self):
        portal = self.portal("ckan")
        for n in range(12):
            portal.routes[f"/hop{n}"] = (302, {"Location": f"/hop{n + 1}"}, b"")
        portal.routes["/api/3/action/package_list"] = (302, {"Location": "/hop0"}, b"")
        document, fetcher = self.run_on(portal)
        self.assertIn("too-many-redirects", [e["outcome"] for e in fetcher.log.entries if e["purpose"] == "enumerate"])
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual(label(finding), "not-tested (error)")
        self.assertIn("redirected to a URL this run did not request", finding["summary"])

    def test_a_refused_probe_of_a_named_platform_still_shows_a_denial_to_an_ai_token(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: Claude-User\nDisallow: /api/3/\n", content_type="text/plain")
        portal.routes["/api/3/action/status_show"] = (429, {"Content-Type": "text/plain"}, b"slow down")
        document, _ = self.run_on(portal, platform="ckan")
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "fail")
        document, _ = self.run_on(portal)
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "not-tested (refused-earlier)")
        # A crawler that is counted and not graded does not override what was left unknown: it is counted beside it.
        portal.routes["/robots.txt"] = page(b"User-agent: GPTBot\nDisallow: /api/3/\n", content_type="text/plain")
        finding = self.by_id(self.run_on(portal, platform="ckan")[0])["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["other_tokens_disallowed"]), ("not-tested (refused-earlier)", 1))
        self.assertIn("to 1 other crawler (GPTBot): counted, not graded.", finding["summary"])

    def test_a_dictionary_link_on_the_portal_that_is_not_its_api_is_not_an_api_request(self):
        air = BY_NAME["air-quality"]
        resources = [dict(air["resources"][0], dictionary_override="https://portal.test/files/dict.json")]
        portal = self.portal("dkan", datasets=[dict(air, resources=resources)])
        portal.routes["/robots.txt"] = (404, {}, b"")
        portal.routes["/files/dict.json"] = (302, {"Location": "https://elsewhere.test/dict.json"}, b"")
        document, fetcher = self.run_on(portal, saved_sample=[{"key": air["id"], "distributions": [resources[0]["id"]]}])
        self.assertEqual([e["outcome"] for e in fetcher.log.entries if e["purpose"] == "dictionary-link"], ["redirect", "off-origin"])
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "pass")

    def test_a_dictionary_link_to_another_site_is_not_an_api_request(self):
        air = BY_NAME["air-quality"]
        resources = [dict(air["resources"][0], dictionary_override="https://elsewhere.test/dict/a.json")]
        portal = self.portal("dkan", datasets=[dict(air, resources=resources)])
        portal.routes["/robots.txt"] = (404, {}, b"")
        document, fetcher = self.run_on(portal, saved_sample=[{"key": air["id"], "distributions": [resources[0]["id"]]}])
        self.assertEqual([e["outcome"] for e in fetcher.log.entries if e["purpose"] == "dictionary-link"], ["off-origin"])
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "pass")

    def test_a_plain_http_api_redirect_leaves_the_question_open(self):
        portal = self.portal("ckan")
        portal.routes["/api/3/action/package_list"] = (302, {"Location": "http://elsewhere.test/api/3/action/package_list"}, b"")
        document, _ = self.run_on(portal)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["not_judged"]), ("not-tested (blocked)", 1))

    def test_a_confirmed_denial_to_an_ai_token_is_not_hidden_by_a_hop_that_was_not_judged(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: Claude-User\nDisallow: /api/3/action/status_show\n", content_type="text/plain")
        portal.routes["/api/3/action/package_list"] = (302, {"Location": "https://elsewhere.test/list"}, b"")
        document, _ = self.run_on(portal)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["ai_tokens_disallowed"], finding["evidence"]["not_judged"]), ("fail", 1, 1))
        self.assertEqual(finding["evidence"]["user_tokens_disallowed"], 1)
        # The same run with a search indexer and a training crawler disallowed instead: what was not judged is
        # still the news, and the two are counted beside it.
        portal.routes["/robots.txt"] = page(b"User-agent: GPTBot\nUser-agent: PerplexityBot\nDisallow: /api/3/action/status_show\n",
                                            content_type="text/plain")
        finding = self.by_id(self.run_on(portal)[0])["access.robots-api"]
        evidence = finding["evidence"]
        self.assertEqual((label(finding), evidence["ai_tokens_disallowed"], evidence["user_tokens_disallowed"],
                          evidence["search_tokens_disallowed"], evidence["other_tokens_disallowed"]), ("not-tested (off-origin)", 2, 0, 1, 1))
        self.assertIn("to 1 search indexer (PerplexityBot) and 1 other crawler (GPTBot): counted, not graded.", finding["summary"])

    def test_a_request_robots_disallows_counts_even_when_the_origin_had_already_stopped(self):
        air = BY_NAME["air-quality"]
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(f"User-agent: *\nDisallow: /api/3/action/package_show?id={air['name']}\n".encode(),
                                            content_type="text/plain")
        body = json.dumps({"success": True, "result": [d["name"] for d in DATASETS]}).encode()
        portal.routes["/api/3/action/package_list"] = (200, {"Content-Type": "application/json", "Retry-After": "120"}, body)
        document, fetcher = self.run_on(portal, saved_sample=[{"key": air["name"], "distributions": []}])
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["disallowed_to_this_client"]), ("fail", 1))
        self.assertEqual([e["outcome"] for e in fetcher.log.entries if e["purpose"] == "metadata"], ["refused-earlier"])

    def test_a_refused_platform_probe_is_not_no_platform(self):
        portal = self.portal("ckan")
        portal.routes["/api/1"] = (429, {"Content-Type": "text/plain"}, b"slow down")
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual((label(findings["api.platform"]), label(findings["access.robots-api"])),
                         ("refused", "not-tested (refused-earlier)"))

    def test_the_other_platforms_probe_being_disallowed_does_not_count(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/1\n", content_type="text/plain")
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual((label(findings["api.platform"]), label(findings["access.robots-api"])), ("pass", "pass"))

    def test_the_wait_reported_for_a_crawl_delay_is_the_one_in_force(self):
        portal = self.portal("ckan")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /$\nCrawl-delay: 5\n", content_type="text/plain")
        document, _ = self.run_on(portal)
        self.assertIn("asks for 5 s between requests; this run's interval is 5 s", self.by_id(document)["access.robots"]["summary"])

    def test_robots_api_does_not_say_requests_were_made_that_the_budget_stopped(self):
        portal = self.portal("ckan")
        document, _ = self.run_on(portal, limits=Limits(hop_timeout=5, io_timeout=3, max_requests=12), sample_size=7)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual(label(finding), "pass")
        self.assertGreater(finding["evidence"]["api_requests_judged"], 12)
        self.assertIn("set out to make", finding["summary"])
        self.assertNotIn("requests this run made", finding["summary"])

    def test_robots_api_with_no_api_request_at_all_is_not_a_pass(self):
        from opendata_agent_check.checks import access
        fetcher = make_fetcher(self.portal("ckan"))
        results = Results(fetcher, target=BASE + "/")
        run = Run(fetcher, results, BASE + "/", Options())
        access.home_and_robots(run)
        access.robots_api(run)
        self.assertEqual(label(self.by_id(results.document())["access.robots-api"]), "not-tested (error)")

    def test_robots_api_untested_when_the_run_never_reached_the_api(self):
        portal = self.portal("ckan")
        portal.routes["/"] = (403, {}, b"")
        document, _ = self.run_on(portal)
        self.assertEqual(label(self.by_id(document)["access.robots-api"]), "not-tested (refused-earlier)")

    def test_a_plain_http_download_link_is_a_failure_even_when_plain_http_is_allowed(self):
        air = BY_NAME["air-quality"]
        resources = [dict(air["resources"][0], url_override=f"http://portal.test/files/{air['resources'][0]['id']}.csv")]
        portal = self.portal("dkan", datasets=[dict(air, resources=resources)])
        fetcher = make_fetcher(portal, allow_private=True)
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(saved_sample=[{"key": air["id"], "distributions": [resources[0]["id"]]}])).run()
        item = self.by_id(results.document())["api.download"]["items"][0]
        self.assertEqual(label(item), "fail")
        self.assertFalse(any(path.startswith("/files/") for path in portal.paths()))

    def test_a_plain_http_download_link_on_an_https_portal_is_a_failure_and_is_not_requested(self):
        air = BY_NAME["air-quality"]
        resources = [dict(air["resources"][0], url_override=f"http://portal.test/files/{air['resources'][0]['id']}.csv")]
        portal = self.portal("dkan", datasets=[dict(air, resources=resources)])
        wiring = Wiring()
        document, _ = self.run_on(portal, wiring, saved_sample=[{"key": air["id"], "distributions": [resources[0]["id"]]}])
        item = self.by_id(document)["api.download"]["items"][0]
        self.assertEqual((label(item), "plain http on an https portal" in item["detail"]), ("fail", True))
        self.assertFalse(any(path.startswith("/files/") for path in portal.paths()))
        self.assertTrue(document["run"]["complete"])

    def test_an_agent_allowed_by_name_is_not_reported_as_disallowed(self):
        robots = b"User-agent: GPTBot\nDisallow: /private/\n\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: *\nDisallow:\n"
        findings, _ = self._one(routes={"/robots.txt": page(robots, content_type="text/plain")})
        evidence = findings["access.robots-agents"]["evidence"]
        self.assertEqual((label(findings["access.robots-agents"]), evidence["named"], evidence["disallowed"]),
                         ("pass", "CCBot, GPTBot", "CCBot"))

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

    def test_data_json_error_on_ckan_is_a_failure_not_an_absence(self):
        for status, expected in ((500, "fail"), (404, "not-applicable"), (410, "not-applicable")):
            findings, _ = self._one("ckan", routes={"/data.json": (status, {"Content-Type": "text/html"}, b"<h1>x</h1>")})
            self.assertEqual(label(findings["catalogue.dcat-us"]), expected, status)

    def test_a_truncated_data_json_needs_a_dataset_array_to_pass(self):
        portal = self.portal("dkan")
        portal.routes["/data.json"] = page(b'{"dataset": true, "x": "' + b"y" * 50000 + b'"}', content_type="application/json")
        document, _ = self.run_on(portal, limits=Limits(max_bytes=20000, hop_timeout=5, io_timeout=3), sample_size=1)
        self.assertEqual(label(self.by_id(document)["catalogue.dcat-us"]), "fail")

    def test_a_page_in_place_of_data_json_is_no_export_on_ckan_and_a_failure_on_dkan(self):
        soft = page(b"<html><h1>404 Not Found</h1></html>")
        findings, _ = self._one("ckan", routes={"/data.json": soft})
        self.assertEqual((label(findings["catalogue.dcat-us"]), label(findings["catalogue.dcat-us-fields"])),
                         ("not-applicable", "not-applicable"))
        findings, _ = self._one("dkan", routes={"/data.json": soft})
        self.assertEqual(label(findings["catalogue.dcat-us"]), "fail")
        # JSON that is not a catalogue is a failure on either platform: something is served there.
        findings, _ = self._one("ckan", routes={"/data.json": fixtures.route(lambda q: (200, {"error": "x"}))})
        self.assertEqual(label(findings["catalogue.dcat-us"]), "fail")

    def test_data_json_in_a_coding_the_tool_does_not_decode_is_untested(self):
        route = (200, {"Content-Type": "application/json", "Content-Encoding": "br"}, b"\x0b\x02\x80{}\x03")
        findings, _ = self._one("dkan", routes={"/data.json": route})
        self.assertEqual((label(findings["catalogue.dcat-us"]), label(findings["catalogue.dcat-us-fields"])),
                         ("not-tested (error)", "not-tested (error)"))
        self.assertIn("content coding", findings["catalogue.dcat-us"]["summary"])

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
        ok = lambda query: (200, {"success": True, "result": {
            "fields": [{"id": "station", "type": "text"}, {"id": "reading", "type": "text"}],
            "records": [{"station": "a", "reading": "1"}, {"station": "b", "reading": "2"}], "total": 2}}, fixtures.CKAN_JSON)
        portal.routes["/api/3/action/datastore_search"] = fixtures.route(ok)
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertIn("accepted without an error", findings["api.error-names-columns"]["summary"])
        self.assertEqual(label(findings["api.error-names-columns"]), "fail")
        # The same answer for every offset: paging does not work.
        self.assertEqual(label(findings["api.pagination"]), "fail")

    def test_no_table_to_probe_is_not_applicable(self):
        only_files = [dict(BY_NAME["budget"], resources=BY_NAME["budget"]["resources"][1:])]
        saved = [{"key": BY_NAME["budget"]["id"], "distributions": [BY_NAME["budget"]["resources"][1]["id"]]}]
        for platform in ("dkan", "ckan"):
            document, _ = self.run_on(self.portal(platform, datasets=only_files), saved_sample=saved)
            findings = self.by_id(document)
            for name in ("api.pagination", "api.error-names-columns", "api.sql"):
                self.assertEqual(label(findings[name]), "not-applicable", (platform, name))
            self.assertEqual(label(findings["api.datastore"]), "fail")
            # With a dataset in the sample that could not be read, the table might have been there: untested.
            findings, _ = self._one(platform, datasets=only_files)
            for name in ("api.pagination", "api.error-names-columns", "api.sql"):
                self.assertEqual(label(findings[name]), "not-tested (error)", (platform, name))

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

    def test_distribution_links_are_resolved_and_matched_exactly(self):
        budget = BY_NAME["budget"]
        rid = budget["resources"][0]["id"]
        html = lambda links: page(("<html><head><title>Adopted budget</title></head><body><p>" + budget["description"] +
                                   "</p>" + links + "</body></html>").encode())
        cases = [(f"<a href='../files/{rid}.csv'>CSV</a>", "pass"),  # relative to the page
                 (f"<a href='/dataset/{budget['id']}/resource/{rid}'>resource page</a>", "pass"),
                 (f"<a href='/search?q={rid}'>search</a>", "fail"),  # the id inside an unrelated link
                 (f"<a href='/files/{rid}.csv.bak'>other file</a>", "fail"),
                 ("<a href='http://[bad'>broken</a>", "fail")]
        for links, expected in cases:
            findings, _ = self._one("ckan", routes={"/dataset/budget": html(links)})
            items = {item["key"]: item["status"] for item in findings["pages.content"]["items"]}
            self.assertEqual(items[budget["id"]], expected, links)

    def test_an_error_names_columns_only_when_it_lists_them(self):
        def portal_saying(message, fields):
            rows = [{name: "v" for name in fields}] * 2

            def search(query):
                if "fields" in query:
                    return 409, {"success": False, "error": {"__type": "Validation Error", "message": message}}, fixtures.CKAN_JSON
                return fixtures._ckan_ok({"fields": [{"id": name, "type": "text"} for name in fields], "records": rows, "total": 2})
            findings, _ = self._one("ckan", routes={"/api/3/action/datastore_search": fixtures.route(search)})
            return label(findings["api.error-names-columns"])

        generic = "Column not found: the requested column does not exist in this table"
        self.assertEqual(portal_saying(generic, ["column", "amount"]), "fail")  # a word of the message, not a list
        self.assertEqual(portal_saying("Unknown field. Valid fields: id, fy, amount", ["id", "fy", "amount"]), "pass")
        self.assertEqual(portal_saying("Unknown field. Did you mean 'amount'?", ["id", "fy", "amount"]), "fail")
        # One column is too few to judge by; and the sample holds a dataset that could not be read, so: untested.
        self.assertEqual(portal_saying("Unknown field; valid: only", ["only"]), "not-tested (error)")
        self.assertEqual(portal_saying("Unknown field: paid, fyi are not here", ["id", "fy"]), "fail")  # inside other words

    def test_sql_must_return_the_row(self):
        empty = fixtures.route(lambda query: fixtures._ckan_ok({"fields": [], "records": []}))
        findings, _ = self._one("ckan", routes={"/api/3/action/datastore_search_sql": empty})
        self.assertEqual(label(findings["api.sql"]), "fail")
        shapeless = fixtures.route(lambda query: fixtures._ckan_ok({"fields": []}))
        findings, _ = self._one("ckan", routes={"/api/3/action/datastore_search_sql": shapeless})
        self.assertEqual(label(findings["api.sql"]), "fail")
        findings, _ = self._one("dkan", routes={"/api/1/datastore/sql": fixtures.route(lambda query: (200, []))})
        self.assertEqual(label(findings["api.sql"]), "fail")

    def test_portal_text_is_redacted_whole_before_it_is_cut(self):
        # Cut inside the password, a URL's digits read as a port and are kept.
        secret = "4815162342"
        for pad in range(172, 178):
            message = "x" * pad + f" see https://user:{secret}@host.test/docs for the valid columns"

            def search(handler, message=message):
                if "fields=" in handler.path:
                    return fixtures.send(handler, 409, {"success": False, "error": {"__type": "Validation Error", "fields": [message]}},
                                         fixtures.CKAN_JSON)
                served(handler)
            portal = self.portal("ckan")
            served = portal.routes["/api/3/action/datastore_search"]
            portal.routes["/api/3/action/datastore_search"] = search
            document, fetcher = self.run_on(portal)
            self.assertNotIn(secret[:5], json.dumps(document) + fetcher.log.dumps(), pad)

    def test_queries_that_errored_leave_the_probes_untested_not_inapplicable(self):
        for platform, path in (("dkan", "/api/1/datastore/query/"), ("ckan", "/api/3/action/datastore_search")):
            portal = self.portal(platform)
            broken = fixtures.route(lambda query: (500, {"message": "down", "success": False, "error": {"message": "down"}}))
            for route in [p for p in portal.routes if p.startswith(path) and not p.endswith(("schema", "_sql"))]:
                portal.routes[route] = broken
            document, _ = self.run_on(portal)
            findings = self.by_id(document)
            for name in ("api.pagination", "api.error-names-columns", "api.sql"):
                self.assertEqual(label(findings[name]), "not-tested (error)", (platform, name))
            self.assertFalse(document["run"]["complete"])

    def test_a_row_limit_that_was_not_read_is_untested_not_unpublished(self):
        portal = self.portal("dkan", datasets=[BY_NAME["air-quality"]])
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/1/datastore/query/schema\n", content_type="text/plain")
        document, _ = self.run_on(portal, saved_sample=[{"key": BY_NAME["air-quality"]["id"],
                                                        "distributions": [BY_NAME["air-quality"]["resources"][0]["id"]]}])
        finding = self.by_id(document)["api.pagination"]
        self.assertEqual({i["key"]: label(i) for i in finding["items"]}["row-limit"], "not-tested (robots-disallowed)")
        self.assertEqual(finding["evidence"]["row_limit_source"], "not read (not-tested)")
        self.assertFalse(document["run"]["complete"])

    def test_a_description_in_markdown_or_html_matches_the_page_that_renders_it(self):
        budget = dict(BY_NAME["budget"], description="**The adopted** budget, by [department](https://x.test/d) and <em>fund</em>.")
        portal = self.portal("ckan", datasets=[budget])
        portal.routes["/dataset/budget"] = page(
            ("<html><head><title>Budget</title></head><body><p><strong>The adopted</strong> budget, by <a href='https://x.test/d'>"
             "department</a> and <em>fund</em>.</p><a href='/files/" + budget["resources"][0]["id"] + ".csv'>CSV</a></body></html>").encode())
        document, _ = self.run_on(portal, saved_sample=[{"key": budget["id"], "distributions": [budget["resources"][0]["id"]]}])
        self.assertEqual(label(self.by_id(document)["pages.content"]), "pass")
        portal.routes["/dataset/budget"] = page(b"<html><head><title>Budget</title></head><body>The budget department fund adopted"
                                                b"<a href='/files/" + budget["resources"][0]["id"].encode() + b".csv'>CSV</a></body></html>")
        document, _ = self.run_on(portal, saved_sample=[{"key": budget["id"], "distributions": [budget["resources"][0]["id"]]}])
        self.assertEqual(label(self.by_id(document)["pages.content"]), "fail")  # the same words in another order

    def test_a_limit_that_is_ignored_fails_pagination(self):
        rows = [{"station": f"s{n}", "reading": str(n)} for n in range(5)]

        def search(query):
            offset = int(query.get("offset", [0])[0])
            return fixtures._ckan_ok({"fields": [{"id": "station"}, {"id": "reading"}], "records": rows[offset:], "total": 5})
        findings, _ = self._one("ckan", routes={"/api/3/action/datastore_search": fixtures.route(search)})
        self.assertEqual(label(findings["api.pagination"]), "fail")
        self.assertIn("the limit was ignored", findings["api.pagination"]["summary"])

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
