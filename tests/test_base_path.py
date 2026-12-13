"""A portal installed under a path of its host (phases/path-prefix.md)."""

import copy
import unittest

from opendata_agent_check import compare, netpolicy
from opendata_agent_check.adapters import ADAPTERS
from opendata_agent_check.checks import pages
from opendata_agent_check.fetcher import Limits
from opendata_agent_check.netpolicy import UrlError
from opendata_agent_check.redact import Redactor
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run
from opendata_agent_check.tasks import questions as q

from . import fixtures
from .support import SECOND_IP, Portal, Wiring, make_fetcher, page, redirect

BASE = "https://portal.test"
ROUTES = {"dkan": fixtures.dkan_routes, "ckan": fixtures.ckan_routes}
PROBES = {"dkan": "/api/1", "ckan": "/api/3/action/status_show"}


def label(finding):
    return finding["status"] + (f" ({finding['reason']})" if finding["reason"] else "")


class Case(unittest.TestCase):
    def portal(self, platform=None, prefix="", routes=None, **kwargs):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        if platform:
            portal.routes.update(fixtures.under(prefix, ROUTES[platform], BASE, **kwargs))
        portal.routes.update(routes or {})
        return portal

    def run_on(self, portal, target="/data/", wiring=None, limits=None, allow_origins=(), redactor=None, **options):
        fetcher = make_fetcher(portal, wiring, url=BASE + target, allow_origins=allow_origins, redactor=redactor,
                               limits=limits or Limits(hop_timeout=5, io_timeout=3))
        results = Results(fetcher, target=BASE + target)
        run = Run(fetcher, results, BASE + target, Options(**options))
        run.run()
        document = results.document()
        self.assertEqual(validate(document, load_schema()), [])
        self.run_, self.results_ = run, results
        return document, fetcher

    @staticmethod
    def table(document):
        return {finding["id"]: (label(finding), sorted(label(item) for item in finding["items"])) for finding in document["findings"]}

    @staticmethod
    def by_id(document):
        return {finding["id"]: finding for finding in document["findings"]}


class UnderAPath(Case):
    def test_every_check_gives_under_a_path_what_it_gives_at_the_root(self):
        for platform in ROUTES:
            with self.subTest(platform):
                at_root = self.portal(platform)
                root, _ = self.run_on(at_root, target="/", sample_size=7)
                moved = self.portal(platform, "/data")
                document, _ = self.run_on(moved, sample_size=7)
                self.assertEqual(self.table(document), self.table(root))
                self.assertGreater(sum(1 for status, _ in self.table(document).values() if status == "pass"), 8)
                # The same requests, each under the path, but for the two files that are the host's own.
                # And, on the platform with no DCAT-US export of its own, one more: the host's root is asked for one.
                asked = [path for path in moved.paths() if path != "/data.json"]
                self.assertEqual([path if path in fixtures.ROOT_FILES else "/data" + path for path in at_root.paths()], asked)
                self.assertEqual(len(moved.paths()) - len(asked), 1 if platform == "ckan" else 0)
                self.assertEqual((root["platform"]["base_path"], document["platform"]["base_path"]), ("", "/data"))
                platform_found = self.by_id(document)["api.platform"]
                self.assertIn(" It answers under /data, the path of the target URL.", platform_found["summary"])
                self.assertEqual((platform_found["evidence"]["base_path"], platform_found["evidence"]["target_path"]), ("/data", "/data"))
                # At the root nothing more is said than was: not a word, not a member.
                at = self.by_id(root)["api.platform"]
                self.assertEqual((at["summary"].count("answers"), sorted(at["evidence"])), (0, ["generator", "platform", "version"]))
                self.assertIn("/data/data.json", self.by_id(document)["catalogue.dcat-us"]["summary"])
                self.assertNotIn("/data/data.json", self.by_id(root)["catalogue.dcat-us"]["summary"])
                self.assertIn("/data.json", self.by_id(root)["catalogue.dcat-us"]["summary"])
                self.assertIn("(detected), installed under `/data`.\n", self.results_.report(document))
                self.assertNotIn("installed under", Results(make_fetcher(at_root), target=BASE + "/").report(root))

    def test_the_root_is_tried_where_nothing_under_the_path_answers_as_a_platform(self):
        for platform in ROUTES:
            with self.subTest(platform):
                portal = self.portal(platform, routes={"/home/": page(b"<html><title>Portal</title></html>")})
                document, _ = self.run_on(portal, target="/home/", sample_size=2)
                found = self.by_id(document)["api.platform"]
                self.assertEqual((label(found), document["platform"]["base_path"]), ("pass", ""))
                self.assertIn("It answers at the root of the host: nothing under the path of the target URL answered as a platform.",
                              found["summary"])
                self.assertEqual((found["evidence"]["base_path"], found["evidence"]["target_path"]), ("", "/home"))
                probes = [path for path in portal.paths() if path.split("?")[0].endswith(tuple(PROBES.values()))]
                self.assertEqual(probes[:2], ["/home/api/1", "/home/api/3/action/status_show"])
                self.assertEqual(probes[2:], ["/api/1"] if platform == "dkan" else ["/api/1", "/api/3/action/status_show"])
                self.assertEqual(len(found["requests"]), len(probes))  # every probe that was made is the finding's
                # Everything after is asked of the root.
                later = portal.paths()[portal.paths().index(probes[-1]) + 1:]
                self.assertTrue(later and not any(path.startswith("/home") and path != "/home/" for path in later), later)
                # As at the root (the DKAN fixture's robots.txt closes it to two agents by name), and over the same requests:
                # the two probes under the path are not counted as requests to this portal's API.
                at_root = self.by_id(self.run_on(self.portal(platform), target="/", sample_size=2)[0])["access.robots-api"]
                judged = self.by_id(document)["access.robots-api"]
                self.assertEqual((label(judged), judged["evidence"]), (label(at_root), at_root["evidence"]))

    def test_no_platform_anywhere_asks_both_places_once(self):
        portal = self.portal(routes={"/robots.txt": (404, {}, b""), "/data/": page()})
        document, _ = self.run_on(portal)
        self.assertEqual((label(self.by_id(document)["api.platform"]), document["platform"]), ("fail", None))
        self.assertEqual([path for path in portal.paths() if "/api/" in path],
                         ["/data/api/1", "/data/api/3/action/status_show", "/api/1", "/api/3/action/status_show"])

    def test_a_probe_that_was_not_answered_leaves_the_root_alone(self):
        # Another installation at the root is not the answer to what is under the path.
        closed = b"User-agent: *\nDisallow: /data/api/\n"
        portal = self.portal("ckan", routes={"/robots.txt": page(closed, content_type="text/plain"), "/data/": page()})
        document, _ = self.run_on(portal)
        findings = self.by_id(document)
        self.assertEqual((label(findings["api.platform"]), document["platform"]), ("not-tested (robots-disallowed)", None))
        self.assertEqual([path for path in portal.paths() if "/api/" in path], [])
        self.assertEqual(label(findings["access.robots-api"]), "fail")
        # The budget ended on the last probe under the path: nothing is asked of the root with what is not there.
        portal = self.portal("ckan", routes={"/data/": page()})
        document, _ = self.run_on(portal, limits=Limits(hop_timeout=5, io_timeout=3, max_requests=3))
        self.assertEqual(document["platform"], None)
        self.assertEqual([path for path in portal.paths() if "/api/" in path], ["/data/api/1"])
        # A refusal under the path stops the origin: the same.
        portal = self.portal("ckan", routes={"/data/": page(), "/data/api/1": (403, {"Content-Type": "text/html"}, b"<h1>Forbidden</h1>")})
        document, _ = self.run_on(portal)
        self.assertEqual((document["platform"], [path for path in portal.paths() if "/api/" in path]), (None, ["/data/api/1"]))

    def test_a_probe_redirected_out_of_the_path_was_answered_by_something_else(self):
        for platform in ROUTES:
            with self.subTest(platform):
                # The root holds the platform; under /data its probes are redirected there.
                portal = self.portal(platform, routes={"/data/": page(), "/data/api/1": redirect("/api/1"),
                                                       "/data/api/3/action/status_show": redirect("/api/3/action/status_show")})
                document, _ = self.run_on(portal, sample_size=1)
                self.assertEqual((document["platform"]["name"], document["platform"]["base_path"]), (platform, ""))
                self.assertIn("It answers at the root of the host", self.by_id(document)["api.platform"]["summary"])
        # A redirect inside the path is the portal's own.
        portal = self.portal("ckan", "/data")
        portal.routes["/data/api/3/action/status_show"], portal.routes["/data/api/3/action/status"] = (
            redirect("/data/api/3/action/status"), portal.routes["/data/api/3/action/status_show"])
        document, _ = self.run_on(portal, sample_size=1)
        self.assertEqual(document["platform"]["base_path"], "/data")
        # To another origin the run may read: not this installation. Nothing is found, at either place.
        # (Under the same path there: it is the origin that is not this portal's.)
        other = Portal(routes=fixtures.under("/data", fixtures.ckan_routes, "https://files.test"))
        self.addCleanup(other.close)
        portal = self.portal(routes={"/robots.txt": (404, {}, b""), "/data/": page(),
                                     "/data/api/3/action/status_show": redirect("https://files.test/data/api/3/action/status_show")})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"])
        self.assertEqual((document["platform"], other.count("/data/api/3/action/status_show")), (None, 1))

    def test_the_base_path_is_the_target_as_given(self):
        self.assertEqual([netpolicy.base_path(BASE + target) for target in ("", "/", "/data", "/data/", "/a/b/?x=/c/", "/d%61ta/")],
                         ["", "", "/data", "/data", "/a/b", "/d%61ta"])
        for target in ("/data/../x/", "/data//x", "/data/%2e%2e/", "/a%2Fb/"):
            with self.subTest(target), self.assertRaises(UrlError):
                netpolicy.base_path(BASE + target)
        # Where the target's own redirect leads has no say.
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("/elsewhere/"), "/elsewhere/": page()})
        document, _ = self.run_on(portal, sample_size=1)
        self.assertEqual((document["platform"]["base_path"], self.by_id(document)["access.home"]["evidence"]["redirects"]), ("/data", 1))


class Robots(Case):
    def test_robots_is_judged_on_the_path_asked(self):
        def rules(text):
            return {"/robots.txt": page(text, content_type="text/plain")}
        # The root's API is closed; the portal's, under /data, is not.
        portal = self.portal("ckan", "/data", routes=rules(b"User-agent: *\nDisallow: /api/\n"))
        document, _ = self.run_on(portal, sample_size=2)
        findings = self.by_id(document)
        self.assertEqual((label(findings["access.robots-api"]), label(findings["api.platform"]), label(findings["catalogue.native"])),
                         ("pass", "pass", "pass"))
        self.assertEqual(findings["access.robots-api"]["evidence"]["disallowed_to_this_client"], 0)
        # The reverse: nothing under /data/api/ is sent.
        portal = self.portal("ckan", "/data", routes=rules(b"User-agent: *\nDisallow: /data/api/\n"))
        document, _ = self.run_on(portal, sample_size=2)
        findings = self.by_id(document)
        self.assertEqual((label(findings["access.robots-api"]), label(findings["api.platform"])), ("fail", "not-tested (robots-disallowed)"))
        self.assertEqual([path for path in portal.paths() if "/api/" in path], [])
        # Closed to AI agents by name under /data: said of a portal there, and not of one found at the root.
        named = b"User-agent: Claude-User\nDisallow: /data/api/\n"
        portal = self.portal("ckan", "/data", routes=rules(named))
        finding = self.by_id(self.run_on(portal, sample_size=2)[0])["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["ai_tokens_disallowed"]), ("fail", 1))
        portal = self.portal("ckan", routes={**rules(named), "/data/": page()})
        document, _ = self.run_on(portal, sample_size=2)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((document["platform"]["base_path"], label(finding), finding["evidence"]["ai_tokens_disallowed"]), ("", "pass", 0))
        self.assertEqual(self.run_.probed_elsewhere, "/data")
        # By which requests they were, not by how their paths read. A target of /api/ gives up probes under /api, and
        # the root's own probe, which is under /api too, is still this portal's: closed to an agent, it is said so.
        named = b"User-agent: Claude-User\nDisallow: /api/3/action/status_show\n"
        portal = self.portal("ckan", routes={**rules(named), "/api/": page()})
        document, _ = self.run_on(portal, target="/api/", sample_size=2)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((document["platform"]["base_path"], label(finding), finding["evidence"]["ai_tokens_disallowed"]), ("", "fail", 1))
        # And a probe given up is given up with every hop it made, wherever a redirect took it.
        named = b"User-agent: Claude-User\nDisallow: /moved\n"
        portal = self.portal("ckan", routes={**rules(named), "/data/": page(), "/data/api/1": redirect("/moved"),
                                             "/moved": (404, {"Content-Type": "text/html"}, b"<h1>404</h1>")})
        document, _ = self.run_on(portal, sample_size=2)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((document["platform"]["base_path"], portal.count("/moved"), label(finding)), ("", 1, "pass"))

    def test_agents_are_judged_on_the_page_given(self):
        named = {"/robots.txt": page(b"User-agent: Claude-User\nDisallow: /data/\n", content_type="text/plain")}
        under = self.by_id(self.run_on(self.portal("ckan", "/data", routes=named), sample_size=1)[0])["access.robots-agents"]
        root = self.by_id(self.run_on(self.portal("ckan", routes=named), target="/", sample_size=1)[0])["access.robots-agents"]
        self.assertEqual((label(under), under["evidence"]["disallowed"], label(root), root["evidence"]["disallowed"]),
                         ("fail", "Claude-User", "pass", None))

    def test_a_target_that_redirects_to_another_origin_says_where_and_how_to_follow(self):
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("https://files.test/opendata")})
        document, _ = self.run_on(portal, sample_size=1)
        findings = self.by_id(document)
        for name in ("access.home", "access.api-link", "access.markdown"):
            self.assertEqual(label(findings[name]), "not-tested (off-origin)")
            self.assertIn("(it redirects to https://files.test, another origin; --allow-origin https://files.test would let this run read it)",
                          findings[name]["summary"])
        self.assertEqual(document["platform"]["base_path"], "/data")  # the API was still found where the operator said
        # With the option the page is read, and no such words are needed.
        other = Portal(routes={"/robots.txt": (404, {}, b""), "/opendata": page()})
        self.addCleanup(other.close)
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("https://files.test/opendata")})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=1)
        self.assertEqual(label(self.by_id(document)["access.home"]), "pass")
        # Any other reason a page was not read is said as it was.
        portal = self.portal("ckan", "/data", routes={"/robots.txt": page(b"User-agent: *\nDisallow: /data/$\n", content_type="text/plain")})
        summary = self.by_id(self.run_on(portal, sample_size=1)[0])["access.home"]["summary"]
        self.assertNotIn("allow-origin", summary)


class Paths(Case):
    def adapter(self, platform, base_path, redactor=None):
        portal = self.portal()
        return ADAPTERS[platform](make_fetcher(portal, redactor=redactor), base_path)

    def test_a_path_is_under_a_base_path_by_whole_segments(self):
        under = netpolicy.under
        self.assertEqual([under("/data", target) for target in ("/data/api/1?x=/y", "/data", "/data/", "/d%61ta/x", "/database/x", "/x/data/y", "/")],
                         ["/api/1", "", "/", "/x", None, None, None])
        self.assertEqual([under("/a/b", target) for target in ("/a/b/c", "/a/c/b", "/a", "/a/b%2Dx/c")], ["/c", None, None, None])
        self.assertEqual([under("/d%61ta", "/data/x"), under("", "/api/1?q=1"), under("", "/")], ["/x", "/api/1", "/"])
        self.assertEqual(under("/data", "/data/%61pi/1"), "/%61pi/1")  # what is left is as it was written
        # Octets that are no text are still different octets.
        self.assertEqual([under("/%FE", "/%FF/x"), under("/%FE", "/%fe/x"), under("/%C3%A9", "/é/x")], [None, "/x", "/x"])

    def test_routes_are_recognised_under_the_path_and_not_beside_it(self):
        key = fixtures.DATASETS[0]["id"]
        dkan = self.adapter("dkan", "/data")
        item = f"/api/1/metastore/schemas/dataset/items/{key}"
        self.assertEqual([dkan.marked(target) for target in ("/data" + item, item, "/database" + item, "/d%61ta" + item + "?a=1", "/data/data" + item)],
                         [True, False, False, True, False])
        self.assertEqual([dkan.named(target) for target in ("/data" + item, item, "/data/api/1/datastore/sql")], [(key,), (), ()])
        self.assertEqual([dkan.api_path(target) for target in ("/data/api/1", "/data/%61pi/1/x", "/api/1", "/data/api/10", "/data/apis", "/data")],
                         [True, True, False, False, False, False])
        self.assertEqual((dkan.api_root, dkan.url("/api/1", {"a": "b c"})), ("/data/api/1", BASE + "/data/api/1?a=b+c"))
        ckan = self.adapter("ckan", "/data")
        show = "/api/3/action/package_show?id=air-quality"
        self.assertEqual([ckan.marked(target) for target in ("/data" + show, show)], [True, False])
        self.assertEqual([ckan.api_path(target) for target in ("/data/api/3/action/x", "/data/api", "/api/3/action/x")], [True, True, False])
        # At the root, as it has been.
        root = self.adapter("dkan", "")
        self.assertEqual((root.marked(item), root.named(item), root.api_path("/api/1/x"), root.api_path("/data/api/1"), root.api_root, root.base),
                         (True, (key,), True, False, "/api/1", BASE))

    def test_the_dictionary_under_the_path_is_the_portals_own(self):
        portal = self.portal("dkan", "/data")
        document, _ = self.run_on(portal, sample_size=7)
        dictionary = [entry for entry in self.run_.fetcher.log.entries if "/data-dictionary/" in entry["url"]]
        self.assertTrue(dictionary and all(entry["purpose"] == "dictionary" for entry in dictionary), dictionary)
        # The same address at the root of the host is a link a publisher put there, not this portal's API.
        resource = copy.deepcopy(fixtures.DATASETS)
        resource[0]["resources"][0]["dictionary_override"] = f"{BASE}/api/1/metastore/schemas/data-dictionary/items/x"
        portal = self.portal("dkan", "/data", datasets=resource)
        self.run_on(portal, sample_size=7)
        linked = [entry["purpose"] for entry in self.run_.fetcher.log.entries if entry["url"].endswith("/data-dictionary/items/x")]
        self.assertEqual(linked, ["dictionary-link"])

    def test_guidance_names_paths_under_the_path(self):
        for platform in ROUTES:
            with self.subTest(platform):
                written = type(self.adapter(platform, "")).api_guide
                self.assertEqual(self.adapter(platform, "").api_guide, written)
                moved = self.adapter(platform, "/data").api_guide
                self.assertEqual((moved.count("/data/api/"), moved.replace("/data/api/", "/api/")), (written.count("/api/"), written))
                self.assertGreater(written.count("/api/"), 3)
        # The path is the operator's text. Where part of it is a secret of this run, no path is shown that would not work.
        redactor = Redactor()
        redactor.register_secret("tok-9f8e7d6c5b4a")
        self.assertEqual((self.adapter("ckan", "/tok-9f8e7d6c5b4a", redactor).api_guide, bool(self.adapter("ckan", "/data", redactor).api_guide)),
                         ("", True))

    def test_a_path_that_may_not_be_written_is_written_nowhere(self):
        # A credential someone put in the path of a portal's address. The run uses the path; nothing it writes holds it.
        secret = "/token%3Dfixture-value-1234/data"
        redactor = Redactor()
        self.assertEqual([redactor.whole(path) for path in ("", "/data", "/open%20data/v2", secret, "/u:p@host/data", "/" + "a" * 1000,
                                                           "/%74oken%3Dfixture-value-1234/d", "/u%3Ap%40host/data")],
                         ["", "/data", "/open%20data/v2", "REDACTED", "REDACTED", "REDACTED", "REDACTED", "REDACTED"])
        portal = self.portal("ckan", secret)
        document, fetcher = self.run_on(portal, target=secret + "/", sample_size=2)
        found = self.by_id(document)["api.platform"]
        self.assertEqual((label(found), document["platform"]["base_path"], found["evidence"]["base_path"], found["evidence"]["target_path"]),
                         ("pass", "REDACTED", "REDACTED", "REDACTED"))
        self.assertEqual((self.run_.adapter.base_path, self.run_.adapter.written_path, self.run_.adapter.api_guide), (secret, "REDACTED", ""))
        import json
        written = json.dumps(document) + self.results_.report(document) + fetcher.log.dumps()
        self.assertEqual((written.count("fixture-value-1234"), label(self.by_id(document)["catalogue.native"])), (0, "pass"))
        self.assertIn("REDACTED/data.json", self.by_id(document)["catalogue.dcat-us"]["summary"])
        # Which portal that was cannot be said from the file: its sample is replayed nowhere, and it is the same portal as nothing.
        saved = [{"key": entry["key"], "distributions": entry["distributions"], "found": True} for entry in document["sample"]["datasets"]]
        with self.assertRaises(UrlError):
            self.run_on(self.portal("ckan", secret), target=secret + "/", saved_sample=saved, saved_base_path="REDACTED")
        self.assertNotEqual(compare._portal(document), compare._portal(copy.deepcopy(document)))

    def test_a_segment_of_the_path_is_not_read_as_a_resource(self):
        link = pages._is_distribution_link
        page_url = BASE + "/data/dataset/x"
        self.assertEqual([link("/data/about", page_url, set(), {"data"}, "/data"), link("/data/about", page_url, set(), {"data"}),
                          link("/data/resource/data", page_url, set(), {"data"}, "/data"), link("/other/data", page_url, set(), {"data"}, "/data"),
                          link("/data/about", page_url, {BASE + "/data/about"}, set(), "/data")], [False, True, True, True, True])


class Identity(Case):
    def test_a_tool_that_takes_the_portals_address_is_not_called_for_a_portal_under_a_path(self):
        portal = self.portal()
        self.assertEqual((make_fetcher(portal, url=BASE + "/data/")._origin_bound(), make_fetcher(portal)._origin_bound()),
                         ("portal-under-path", None))
        # ... nor for one found at the root when the target had a path.
        document, fetcher = self.run_on(self.portal("ckan", routes={"/home/": page()}), target="/home/", sample_size=1)
        self.assertEqual((fetcher.base_path, document["platform"]["base_path"], fetcher._origin_bound()), ("/home", "", "portal-under-path"))
        # It is the grant that is asked, over either transport, and what stops the portal still stops it at the root.
        from .test_mcp_broker import document as profile, load
        for target, word in (("/data/", "portal-under-path"), ("/", None)):
            over_http = make_fetcher(portal, url=BASE + target, mcp_endpoint=BASE + "/mcp", mcp_profile=load(profile()))
            self.assertEqual(over_http._mcp_grant._portal_requested(), word)
            import sys
            from opendata_agent_check import mcpstdio
            over_stdio = make_fetcher(portal, url=BASE + target, mcp_profile=load(profile()),
                                      mcp_command=mcpstdio.command(sys.executable, ["serve"], environ={}))
            self.assertEqual(over_stdio._mcp_grant._portal_requested(), word)
        self.assertEqual((make_fetcher(portal, url=BASE + "/data/").origin_never_sent(), make_fetcher(portal).origin_never_sent()), (True, False))
        at_root = make_fetcher(portal)
        at_root.portal_api_disallowed = True
        self.assertEqual(at_root._origin_bound(), "portal-robots")

    def test_a_saved_sample_is_of_one_installation(self):
        portal = self.portal("ckan", "/data")
        document, _ = self.run_on(portal, sample_size=2)
        saved = [{"key": entry["key"], "distributions": entry["distributions"], "found": True} for entry in document["sample"]["datasets"]]
        again, _ = self.run_on(self.portal("ckan", "/data"), saved_sample=saved, saved_base_path="/data")
        self.assertEqual(again["sample"]["reused"], True)
        for path in ("", "/other"):
            other = self.portal("ckan", "/data")
            with self.subTest(path), self.assertRaises(UrlError) as refused:
                self.run_on(other, saved_sample=saved, saved_base_path=path)
            self.assertIn("--same-sample: that run was of a portal under another path of this host", str(refused.exception))
            self.assertEqual([p for p in other.paths() if "package_show" in p], [])  # before any of its identifiers is asked for

    def test_a_questions_file_says_which_installation_only_where_there_is_a_path(self):
        import json
        written = lambda **more: json.loads(q.dump([], [], origin=BASE, platform="ckan", seed="s", generated="g", version="v", **more))
        self.assertEqual((written()["portal"], written(base_path="")["portal"], written(base_path="/data")["portal"]),
                         ({"origin": BASE, "platform": "ckan"}, {"origin": BASE, "platform": "ckan"},
                          {"origin": BASE, "platform": "ckan", "base_path": "/data"}))

    def test_runs_under_different_paths_are_of_different_portals(self):
        document, _ = self.run_on(self.portal("ckan", "/data"), sample_size=2)
        other = copy.deepcopy(document)
        changed = next(finding for finding in other["findings"] if finding["id"] == "access.llms-txt")
        changed["status"], changed["reason"] = "pass" if changed["status"] != "pass" else "fail", None
        same = compare.compare(document, other)
        self.assertEqual(([entry["id"] for entry in same["changed"]], same["coverage"]), (["access.llms-txt"], []))
        other["platform"]["base_path"] = "/other"
        apart = compare.compare(document, other)
        self.assertEqual((apart["changed"], [entry["why"] for entry in apart["coverage"]]),
                         ([], ["the runs are not of the same portal, platform or results version"]))
        self.assertIn("the runs found the platform under different paths of the host: they are of different portals", apart["notes"])
        self.assertNotIn("the runs found the platform under different paths of the host: they are of different portals", same["notes"])
        # A file of the schema before has no path: it was of the root, and is the same portal as a run that found the root.
        root, _ = self.run_on(self.portal("ckan"), target="/", sample_size=2)
        before = copy.deepcopy(root)
        before["schema_version"] = "0.4"
        del before["platform"]["base_path"]
        self.assertEqual(validate(before, load_schema("0.4")), [])
        next(finding for finding in before["findings"] if finding["id"] == "access.llms-txt").update(status="pass", reason=None)
        result = compare.compare(before, root)
        self.assertEqual(([entry["id"] for entry in result["changed"]], result["coverage"]), (["access.llms-txt"], []))
        self.assertEqual(compare._portal(before), compare._portal(root))
        self.assertNotEqual(compare._portal(before), compare._portal(document))
        # A path that could not be written whole is no portal's: two such runs are not known to be of one.
        hidden = copy.deepcopy(document)
        hidden["platform"]["base_path"] = "/REDACTED"
        self.assertNotEqual(compare._portal(hidden), compare._portal(copy.deepcopy(hidden)))


if __name__ == "__main__":
    unittest.main()
