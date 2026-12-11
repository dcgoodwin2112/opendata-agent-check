"""--test-disallowed-api: a robots.txt disallow of the portal's API is a finding and not a gate (phases/test-disallowed-api.md)."""

import copy
import json
import unittest

from opendata_agent_check import compare
from opendata_agent_check.checks.access import API_PURPOSES, WAIVABLE
from opendata_agent_check.fetcher import WAIVED_DETAIL, Limits
from opendata_agent_check.mcpbroker import Profile, shipped
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .mcp_fake import McpFake
from .support import SECOND_IP, Portal, Wiring, make_fetcher, page, redirect
from .test_run import BASE, label

STOCK = b"User-agent: *\nDisallow: /dataset/rate/\nDisallow: /revision/\nDisallow: /dataset/*/history\nDisallow: /api/\nCrawl-Delay: 0\n"
SAID = "request(s) that robots.txt disallows, as asked (--test-disallowed-api)."


def text(body):
    return page(body, content_type="text/plain")


class Case(unittest.TestCase):
    def portal(self, platform=None, robots=STOCK, routes=None):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        if platform:
            portal.routes.update(getattr(fixtures, f"{platform}_routes")(BASE))
        portal.routes.update(routes or {})
        if robots is not None:
            portal.routes["/robots.txt"] = text(robots)
        return portal

    def run_on(self, portal, waived=WAIVABLE, limits=None, **options):
        fetcher = make_fetcher(portal, limits=limits or Limits(hop_timeout=5, io_timeout=3), robots_waived=waived)
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(**options)).run()
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        return document, fetcher, results

    @staticmethod
    def by_id(document):
        return {finding["id"]: finding for finding in document["findings"]}


class WholeRun(Case):
    def test_the_api_is_tested_and_the_finding_about_robots_stands(self):
        for platform in ("ckan", "dkan"):
            portal = self.portal(platform)
            document, fetcher, results = self.run_on(portal)
            findings = self.by_id(document)
            robots = findings["access.robots-api"]
            made = fetcher.robots_waived_sent
            self.assertGreater(made, 5, platform)
            self.assertEqual((label(robots), robots["evidence"]["made_despite_robots"]), ("fail", made), platform)
            self.assertIn(f"An agent that follows robots.txt cannot make them. This run made {made} {SAID} The requests are in requests.jsonl.",
                          robots["summary"])
            self.assertNotIn("were not run", robots["summary"])
            # Layer 4 was judged: nothing of it is left to robots.txt.
            self.assertEqual(label(findings["api.platform"]), "pass", platform)
            self.assertFalse([name for name, finding in findings.items()
                              if finding["reason"] == "robots-disallowed" or any(i["reason"] == "robots-disallowed" for i in finding["items"])])
            marked = [entry for entry in fetcher.log.entries if entry["detail"].startswith(WAIVED_DETAIL)]
            self.assertEqual(len(marked), made)
            self.assertTrue(all(entry["sent"] and entry["purpose"] in API_PURPOSES and entry["origin"] == BASE for entry in marked))
            report = results.report(document)
            self.assertIn(f"- **robots.txt was not followed for {made} API request(s) to the portal**, as asked with `--test-disallowed-api`", report)

    def test_without_the_option_nothing_of_the_api_is_asked(self):
        portal = self.portal("ckan")
        document, fetcher, results = self.run_on(portal, waived=())
        findings = self.by_id(document)
        self.assertEqual((label(findings["access.robots-api"]), label(findings["api.platform"])), ("fail", "not-tested (robots-disallowed)"))
        self.assertIn("and the checks that need them were not run.", findings["access.robots-api"]["summary"])
        self.assertNotIn("made_despite_robots", findings["access.robots-api"]["evidence"])
        self.assertEqual(fetcher.robots_waived_sent, 0)
        self.assertFalse([path for path in portal.paths() if path.startswith("/api/")])
        self.assertNotIn("was not followed", results.report(document))
        self.assertNotIn(WAIVED_DETAIL, fetcher.log.dumps())

    def test_only_the_api_is_waived(self):
        # Dataset pages and downloads are disallowed too: neither is asked for.
        portal = self.portal("ckan", robots=b"User-agent: *\nDisallow: /api/\nDisallow: /dataset/\nDisallow: /files/\nDisallow: /data.json\n")
        document, fetcher, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual(label(findings["api.platform"]), "pass")
        self.assertEqual(label(findings["pages.content"]), "not-tested (robots-disallowed)")
        asked = [path.split("?")[0] for path in portal.paths()]
        self.assertFalse([path for path in asked if path.startswith(("/dataset/", "/files/", "/data.json"))], asked)
        self.assertTrue(all(entry["purpose"] in API_PURPOSES for entry in fetcher.log.entries if entry["detail"] == WAIVED_DETAIL))

    def test_a_request_made_for_a_platform_that_was_not_found_is_still_counted(self):
        # Only the DKAN probe is disallowed. CKAN is found, so that probe is no request to this portal's API and the
        # finding does not judge it: the request was made all the same, and the run says so.
        portal = self.portal("ckan", robots=b"User-agent: *\nDisallow: /api/1\n")
        document, fetcher, results = self.run_on(portal)
        robots = self.by_id(document)["access.robots-api"]
        self.assertEqual((fetcher.robots_waived_sent, robots["evidence"]["made_despite_robots"]), (1, 1))
        self.assertEqual(label(robots), "pass")
        self.assertTrue(robots["summary"].endswith(f" This run made 1 {SAID}"), robots["summary"])
        self.assertIn("- **robots.txt was not followed for 1 API request(s) to the portal**", results.report(document))

    def test_a_dictionary_link_a_publisher_pointed_at_another_api_route_is_not_waived(self):
        # `describedBy` is the publisher's. Under the dictionary prefix it can name a route that is not a dictionary.
        item = "/api/1/metastore/schemas/data-dictionary/items/"
        for link, purpose, asked in ((item + "dict-x/revisions", "dictionary-path", False), (item + "dict-x/", "dictionary-path", False),
                                     (item + "dict-x?show-reference-ids", "dictionary", True),  # the item's own route, with a query
                                     (item + "dict-x", "dictionary", True)):
            datasets = copy.deepcopy(fixtures.DATASETS)
            datasets[0]["resources"][0].update(dictionary=True, dictionary_override=BASE + link)
            portal = Portal(routes={})
            self.addCleanup(portal.close)
            portal.routes.update(fixtures.dkan_routes(BASE, datasets=datasets))
            portal.routes[link.split("?")[0]] = page(b'{"data": {"fields": [{"name": "station"}]}}', content_type="application/json")
            portal.routes["/robots.txt"] = text(b"User-agent: *\nDisallow: /api/\n")
            document, fetcher, _ = self.run_on(portal, sample_size=7)
            entries = [entry for entry in fetcher.log.entries if "/items/dict-x" in entry["url"]]
            self.assertEqual([(entry["purpose"], entry["sent"]) for entry in entries], [(purpose, asked)], link)
            self.assertEqual(link.split("?")[0] in [path.split("?")[0] for path in portal.paths()], asked, link)
            # Either way it is a request to the portal's API that robots.txt disallows, and is judged as one.
            self.assertIn(purpose, API_PURPOSES)

    def test_a_request_that_reached_no_server_is_not_counted_as_made(self):
        portal = self.portal(routes={"/api/3/action/status_show": page(b"{}")})
        fetcher = make_fetcher(portal, robots_waived=WAIVABLE)
        self.assertEqual(fetcher.fetch(BASE + "/", purpose="home").outcome, "fetched")  # robots.txt is read
        fetcher.wiring.routes.clear()  # every later dial fails
        result = fetcher.fetch(BASE + "/api/3/action/status_show", purpose="detect-ckan")
        self.assertEqual((result.outcome, fetcher.robots_waived_sent), ("error", 0))
        self.assertEqual((fetcher.log.entries[-1]["sent"], WAIVED_DETAIL in fetcher.log.entries[-1]["detail"]), (False, False))

    def test_a_budget_that_ends_the_run_leaves_the_count_at_what_was_sent(self):
        portal = self.portal("ckan")
        document, fetcher, _ = self.run_on(portal, limits=Limits(hop_timeout=5, io_timeout=3, max_requests=6))
        robots = self.by_id(document)["access.robots-api"]
        sent = sum(1 for entry in fetcher.log.entries if entry["sent"] and entry["purpose"] in API_PURPOSES)
        self.assertEqual((robots["evidence"]["made_despite_robots"], fetcher.robots_waived_sent), (sent, sent))
        self.assertLess(sent, robots["evidence"]["disallowed_to_this_client"] + 6)
        self.assertIn(f"This run made {sent} request(s)", robots["summary"])


class OneRequest(Case):
    API = BASE + "/api/3/action/status_show"

    def fetcher(self, portal, wiring=None, **kwargs):
        kwargs.setdefault("robots_waived", WAIVABLE)
        return make_fetcher(portal, wiring, **kwargs)

    def test_a_purpose_that_is_not_waived_is_stopped(self):
        portal = self.portal(routes={"/api/3/action/status_show": page(b"{}")})
        fetcher = self.fetcher(portal)
        self.assertEqual(fetcher.fetch(self.API, purpose="download").outcome, "robots-disallowed")
        self.assertEqual(fetcher.fetch(self.API, purpose="home").outcome, "robots-disallowed")
        self.assertEqual((portal.paths(), fetcher.robots_waived_sent), (["/robots.txt"], 0))
        self.assertEqual(fetcher.fetch(self.API, purpose="detect-ckan").outcome, "fetched")
        self.assertEqual((portal.paths(), fetcher.robots_waived_sent), (["/robots.txt", "/api/3/action/status_show"], 1))
        # The decision is recorded as robots.txt gave it, made or not.
        self.assertEqual([allowed for _, _, purpose, _, allowed in fetcher.robots_decisions_placed() if purpose == "detect-ckan"], [False])

    def test_where_a_redirect_leads_is_not_waived(self):
        robots = b"User-agent: *\nDisallow: /api/\nDisallow: /private/\n"
        for location in ("/private/x", "/api/3/action/elsewhere", "/data.json?x=1"):
            portal = self.portal(robots=robots + b"Disallow: /data.json\n", routes={
                "/api/3/action/status_show": redirect(location), "/private/x": page(), "/api/3/action/elsewhere": page(), "/data.json": page()})
            fetcher = self.fetcher(portal)
            result = fetcher.fetch(self.API, purpose="detect-ckan")
            self.assertEqual(result.outcome, "robots-disallowed", location)
            self.assertEqual((portal.paths(), fetcher.robots_waived_sent), (["/robots.txt", "/api/3/action/status_show"], 1), location)
            self.assertEqual([entry["detail"] for entry in fetcher.log.entries if entry["outcome"] == "redirect"], [WAIVED_DETAIL])

    def test_only_the_portals_own_origin(self):
        other = self.portal(robots=b"User-agent: *\nDisallow: /api/\n", routes={"/api/3/action/status_show": page(b"{}")})
        portal = self.portal(robots=b"User-agent: *\nAllow: /\n")
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = self.fetcher(portal, wiring, allow_origins=["https://files.test"])
        result = fetcher.fetch("https://files.test/api/3/action/status_show", purpose="detect-ckan")
        self.assertEqual((result.outcome, other.paths(), fetcher.robots_waived_sent), ("robots-disallowed", ["/robots.txt"], 0))

    def test_a_models_request_is_not_waived(self):
        portal = self.portal(routes={"/api/3/action/status_show": page(b"{}")})
        fetcher = self.fetcher(portal)
        # The same URL and the same waived purpose: as the tool's own request it is made, as a model's it is not.
        self.assertEqual(fetcher.fetch(self.API, purpose="detect-ckan").outcome, "fetched")
        hits = portal.count()
        self.assertEqual(fetcher.fetch(self.API, purpose="detect-ckan", task=True).outcome, "robots-disallowed")
        self.assertEqual((portal.count(), fetcher.robots_waived_sent), (hits, 1))

    def test_a_robots_file_that_was_not_read_waives_nothing(self):
        for answer in ((500, {}, b""), (403, {}, b"")):
            portal = self.portal(robots=None, routes={"/robots.txt": answer, "/api/3/action/status_show": page(b"{}")})
            fetcher = self.fetcher(portal)
            result = fetcher.fetch(self.API, purpose="detect-ckan")
            self.assertNotEqual(result.outcome, "fetched", answer[0])
            self.assertEqual((portal.paths(), fetcher.robots_waived_sent), (["/robots.txt"], 0), answer[0])

    def test_a_refusal_still_ends_the_origins_requests(self):
        portal = self.portal(routes={"/api/3/action/status_show": (403, {}, b"no"), "/api/3/action/package_list": page(b"{}")})
        fetcher = self.fetcher(portal)
        self.assertEqual(fetcher.fetch(self.API, purpose="detect-ckan").outcome, "refused")
        self.assertTrue(fetcher.log.entries[-1]["detail"].startswith(WAIVED_DETAIL + ". "), fetcher.log.entries[-1]["detail"])
        self.assertEqual(fetcher.fetch(BASE + "/api/3/action/package_list", purpose="enumerate").outcome, "refused-earlier")
        self.assertEqual((portal.paths(), fetcher.robots_waived_sent), (["/robots.txt", "/api/3/action/status_show"], 1))

    def test_the_crawl_delay_still_paces_what_is_waived(self):
        portal = self.portal(robots=b"User-agent: *\nDisallow: /api/\nCrawl-delay: 5\n",
                             routes={"/api/3/action/status_show": page(b"{}"), "/api/3/action/package_list": page(b"{}")})
        fetcher = self.fetcher(portal)
        fetcher.fetch(self.API, purpose="detect-ckan")
        fetcher.fetch(BASE + "/api/3/action/package_list", purpose="enumerate")
        self.assertEqual(fetcher.robots_waived_sent, 2)
        self.assertEqual(len(fetcher.wiring.sleeps), 2)
        self.assertTrue(all(4.9 < wait <= 5 for wait in fetcher.wiring.sleeps), fetcher.wiring.sleeps)

    def test_no_purpose_is_waived_unless_asked(self):
        portal = self.portal(routes={"/api/3/action/status_show": page(b"{}")})
        fetcher = make_fetcher(portal)
        self.assertEqual((fetcher.robots_waived, fetcher.fetch(self.API, purpose="detect-ckan").outcome), (frozenset(), "robots-disallowed"))


class Comparing(Case):
    def test_a_run_made_with_the_option_is_noted_against_one_without(self):
        with_it, _, _ = self.run_on(self.portal("ckan"))
        without, _, _ = self.run_on(self.portal("ckan"), waived=())
        note = "one run made API requests that robots.txt disallows (--test-disallowed-api) and the other did not"
        self.assertIn(note, compare.compare(without, with_it)["notes"])
        self.assertIn(note, compare.compare(with_it, without)["notes"])
        self.assertNotIn(note, compare.compare(with_it, json.loads(json.dumps(with_it)))["notes"])
        self.assertNotIn(note, compare.compare(without, json.loads(json.dumps(without)))["notes"])
        result = compare.compare(without, with_it)
        self.assertEqual(result["changed"], [])  # what the first run could not test is coverage, not a change
        self.assertIn("api.platform", [entry["id"] for entry in result["coverage"]])


class WithAnMcpServer(Case):
    def walk(self, name, tools, platform):
        fake = McpFake(tools=tools)
        portal = self.portal(platform)
        portal.routes["/mcp"] = fake.route
        fetcher = make_fetcher(portal, mcp_endpoint=BASE + "/mcp", mcp_profile=Profile.load(shipped(name)), robots_waived=WAIVABLE)
        results = Results(fetcher, target=BASE + "/")
        Run(fetcher, results, BASE + "/", Options(sample_size=2)).run()
        return fake, self.by_id(results.document()), fetcher

    def test_the_portals_origin_is_still_not_handed_to_a_server(self):
        from .test_mcp_profiles import ckan_tools
        tools = ckan_tools()
        tools[0].pop("seen")
        fake, findings, fetcher = self.walk("ckan-mcp-server", tools, "ckan")
        self.assertGreater(fetcher.robots_waived_sent, 0)
        self.assertEqual(label(findings["api.platform"]), "pass")
        self.assertEqual(fake.calls(), [])
        self.assertEqual(label(findings["mcp.search"]), "not-tested (robots-disallowed)")


    def test_a_server_that_is_handed_no_origin_is_walked_over_the_sample(self):
        # The DKAN profile hands the server nothing of the portal: it reads its own installation. The option gave
        # the run a sample, and the walk is made with it. Said in the reference.
        from .test_mcp_profiles import dkan_tools
        fake, findings, fetcher = self.walk("dkan_mcp_server", dkan_tools(), "dkan")
        self.assertGreater(fetcher.robots_waived_sent, 0)
        self.assertTrue(fake.calls())
        self.assertNotEqual(label(findings["mcp.search"]), "not-tested (robots-disallowed)")


if __name__ == "__main__":
    unittest.main()
