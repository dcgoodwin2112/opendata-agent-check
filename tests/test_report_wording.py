"""Summaries that say what a run did, and no more (phases/report-wording.md)."""

import copy
import unittest

from opendata_agent_check import netpolicy
from opendata_agent_check.netpolicy import UrlError

from . import fixtures
from .support import SECOND_IP, Portal, Wiring, page, redirect
from .test_base_path import Case, label

BY_NAME = {d["name"]: d for d in fixtures.DATASETS}
AT_TARGET = "The page at the target URL answered 200 to a client that declares itself automated."


def one(name, **override):
    """A dataset of the fixture cut to its first resource, which may be given another download URL."""
    dataset = copy.deepcopy(BY_NAME[name])
    dataset["resources"] = [dict(dataset["resources"][0], **override)]
    return dataset


class Schemes(unittest.TestCase):
    def test_a_scheme_is_read_from_the_text_as_written(self):
        for url, scheme in (("ftp://h/f", "ftp"), ("FTP://h/f", "ftp"), ("s3://bucket/key", "s3"), ("file:///etc/passwd", "file"),
                            ("ftp://h:bad/f", "ftp"), ("a" * 20 + "://h/", "a" * 20), ("a" * 21 + "://h/", "another scheme"),
                            ("svn+ssh://h/x", "svn+ssh")):
            self.assertEqual(netpolicy.other_scheme(url), scheme, url)
        for url in ("http://h/f", "https://h/f", "HTTPS://h/f", "h/x", "host:8080/x", "mailto:a@b", "//h/x", "1ftp://h/f",
                    " ftp://h/f", "ftp://h/a b", "ftp://h\\f", "ftp:/h/f", "", None, 7):
            self.assertIsNone(netpolicy.other_scheme(url), repr(url))

    def test_the_refusal_names_the_scheme_or_asks_for_one(self):
        for url, scheme in (("ftp://ftp.example.org/a.csv", "ftp"), ("ftp://h:bad/f", "ftp"), ("file:///etc/passwd", "file")):
            with self.assertRaises(UrlError) as raised:
                netpolicy.parse_url(url)
            self.assertEqual(str(raised.exception), f"only http and https URLs are requested: this one is {scheme}")
        for url in ("example.org/x", "host:8080/x", "//example.org/", "mailto:a@b"):
            with self.assertRaises(UrlError) as raised:
                netpolicy.parse_url(url)
            self.assertEqual(str(raised.exception), "only http and https URLs are requested; include the scheme, for example https://")
        with self.assertRaises(UrlError) as raised:
            netpolicy.parse_url(" ftp://h/f")
        self.assertIn("white space", str(raised.exception))
        self.assertEqual(str(netpolicy.parse_url("https://example.org/x")[0]), "https://example.org")


class Downloads(Case):
    def download(self, datasets, routes=None, **kwargs):
        portal = self.portal("dkan", datasets=datasets, routes=routes)
        sample = [{"key": d["id"], "distributions": [r["id"] for r in d["resources"]]} for d in datasets]
        document, _ = self.run_on(portal, target="/", saved_sample=sample, **kwargs)
        return self.by_id(document)["api.download"], portal, document

    def test_nothing_requested_is_not_said_to_have_gone_unanswered(self):
        finding, portal, _ = self.download([one("air-quality", url_override="http://portal.test/files/a.csv"),
                                            one("budget", url_override="http://portal.test/files/b.csv")])
        self.assertEqual((label(finding), finding["summary"]), (
            "fail", "No sampled download was judged by a request. 2 failed on the URL in the metadata alone "
                    "(2 plain http on an https portal)."))
        self.assertFalse(any(path.startswith("/files/") for path in portal.paths()))

    def test_requested_and_unrequested_failures_are_counted_apart(self):
        gone = one("budget")
        finding, portal, document = self.download(
            [one("air-quality"), gone, one("parks", url_override="http://portal.test/files/c.csv"),
             one("transit", url_override="ftp://ftp.portal.test/d.csv")],
            routes={f"/files/{gone['resources'][0]['id']}.csv": (404, {}, b"")})
        self.assertEqual((label(finding), finding["summary"]), (
            "fail", "1 of 2 sampled downloads answered a read of their first kilobyte. 2 more failed on the URL in the "
                    "metadata alone (1 plain http on an https portal; 1 not http or https)."))
        self.assertEqual(sorted(label(item) for item in finding["items"]), ["fail", "fail", "fail", "pass"])
        self.assertEqual(sum(1 for path in portal.paths() if path.startswith("/files/")), 2)

    def test_a_download_of_another_scheme_fails_on_the_metadata_and_is_not_logged(self):
        finding, portal, document = self.download([one("air-quality"), one("transit", url_override="FTP://ftp.portal.test/d.csv")])
        details = {item["status"]: item["detail"] for item in finding["items"]}
        self.assertEqual(details["fail"], "the download URL in the metadata is not http or https (ftp); it was not requested")
        self.assertEqual(finding["summary"], "1 of 1 sampled downloads answered a read of their first kilobyte. 1 more failed "
                                             "on the URL in the metadata alone (1 not http or https).")
        self.assertEqual([entry["outcome"] for entry in self.run_.fetcher.log.entries if entry["purpose"] == "download"], ["response"])
        self.assertTrue(document["run"]["complete"])

    def test_an_untested_download_is_counted_after_both(self):
        # One on another origin (not tested), one that answers, one refused on its URL.
        finding, _, _ = self.download([one("roads"), one("air-quality"), one("budget", url_override="http://portal.test/files/b.csv")])
        self.assertEqual(finding["summary"], "1 of 1 sampled downloads answered a read of their first kilobyte. 1 more failed on "
                         "the URL in the metadata alone (1 plain http on an https portal). 1 more could not be tested and are not counted.")
        finding, _, _ = self.download([one("roads"), one("budget", url_override="http://portal.test/files/b.csv")])
        self.assertEqual(finding["summary"], "No sampled download was judged by a request. 1 failed on the URL in the metadata "
                         "alone (1 plain http on an https portal). 1 more could not be tested and are not counted.")

    def test_a_download_the_portal_refused_was_requested_and_is_not_a_failure_of_the_metadata(self):
        shut = one("budget")
        finding, portal, _ = self.download([one("air-quality"), shut],
                                           routes={f"/files/{shut['resources'][0]['id']}.csv": (403, {}, b"")})
        self.assertEqual(finding["summary"], "1 of 1 sampled downloads answered a read of their first kilobyte. "
                                             "1 more could not be tested and are not counted.")
        self.assertEqual(sorted(label(item) for item in finding["items"])[0], "pass")

    def test_every_download_answering_reads_as_it_did(self):
        finding, _, _ = self.download([one("air-quality"), one("budget")])
        self.assertEqual((label(finding), finding["summary"]),
                         ("pass", "2 of 2 sampled downloads answered a read of their first kilobyte."))

    def test_no_download_url_at_all(self):
        bare = copy.deepcopy(BY_NAME["air-quality"])
        bare["resources"] = []
        finding, _, _ = self.download([bare])
        self.assertEqual((label(finding), finding["summary"]),
                         ("not-applicable", "No sampled dataset has a distribution with a download URL."))


class PageRead(Case):
    """access.home, access.api-link and access.markdown say which page they read when it is not the target's."""

    NAMES = ("access.home", "access.api-link", "access.markdown")

    def elsewhere(self, routes):
        other = Portal(routes={"/robots.txt": (404, {}, b""), **routes})
        self.addCleanup(other.close)
        return Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})

    def by_accept(self, html, markdown):
        def serve(handler):
            wanted = markdown if "text/markdown" in handler.headers.get("Accept", "") else html
            fixtures.send(handler, 302, b"", headers={"Location": wanted})
        return serve

    def test_a_page_on_another_origin_is_named_by_each_finding_that_read_it(self):
        wiring = self.elsewhere({"/opendata": page(), "/md": page()})
        portal = self.portal("ckan", "/data", routes={"/data/": self.by_accept("https://files.test/opendata", "https://files.test/md")})
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=1)
        findings = self.by_id(document)
        where = " It is on https://files.test, another origin."
        self.assertEqual([findings[name]["summary"] for name in self.NAMES], [
            "The page the target URL redirects to answered 200 to a client that declares itself automated." + where,
            "The page the target URL redirects to carries no service-desc or service-doc link, in its Link header or its "
            "markup: a client that starts there is not told where the API is described." + where,
            "The page the target URL redirects to is not served as Markdown when asked for it with Accept: text/markdown." + where])
        self.assertEqual([findings[name]["evidence"]["final_url"] for name in self.NAMES],
                         ["https://files.test/opendata", "https://files.test/opendata", "https://files.test/md"])

    def test_each_finding_says_where_its_own_request_led(self):
        # Markdown is served at the target; the page asked for as HTML is elsewhere.
        wiring = self.elsewhere({"/opendata": page(b'<link rel="service-desc" href="/api">')})

        def serve(handler):
            if "text/markdown" in handler.headers.get("Accept", ""):
                fixtures.send(handler, 200, b"# Data\n", "text/markdown")
            else:
                fixtures.send(handler, 302, b"", headers={"Location": "https://files.test/opendata"})
        portal = self.portal("ckan", "/data", routes={"/data/": serve})
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=1)
        findings = self.by_id(document)
        self.assertEqual(findings["access.markdown"]["summary"], "The page is served as Markdown when asked for it.")
        self.assertEqual(findings["access.markdown"]["evidence"]["final_url"], "https://portal.test/data/")
        self.assertEqual(findings["access.api-link"]["summary"], "The page the target URL redirects to names an API description: "
                         "1 link(s) with the relation service-desc or service-doc, readable without JavaScript. "
                         "It is on https://files.test, another origin.")

    def test_a_page_elsewhere_that_was_not_read_for_links_is_still_named(self):
        cases = ((page(b"oops", status=500), "The page the target URL redirects to answered 500: it was not read for a link to an "
                  "API description. It is on https://files.test, another origin."),
                 (page(b"\x00\x01", content_encoding="br"), "The page the target URL redirects to came in a content coding this tool "
                  "does not decode, so its markup was not read; its Link header names no API description. It is on "
                  "https://files.test, another origin."))
        for served, summary in cases:
            evidence = {"final_url": "https://files.test/opendata"}
            wiring = self.elsewhere({"/opendata": served})
            portal = self.portal("ckan", "/data", routes={"/data/": redirect("https://files.test/opendata")})
            document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=1)
            finding = self.by_id(document)["access.api-link"]
            self.assertEqual((label(finding), finding["summary"], finding["evidence"]),
                             ("not-tested (error)", summary, evidence))
        # Cut short where a link could have been.
        wiring = self.elsewhere({"/opendata": page(Link="</x>; rel=next, " * 1100 + "</api/1>; rel=service-desc")})
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("https://files.test/opendata")})
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=1)
        finding = self.by_id(document)["access.api-link"]
        self.assertEqual((label(finding), finding["summary"], finding["evidence"]["final_url"]), (
            "not-tested (error)", "The page the target URL redirects to, or its Link header, was longer than this tool reads, and "
            "the part read carries no service-desc or service-doc link. It is on https://files.test, another origin.",
            "https://files.test/opendata"))

    def test_a_page_outside_the_targets_path_is_named_by_its_url(self):
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("/en/"), "/en/": page()})
        findings = self.by_id(self.run_on(portal, sample_size=1)[0])
        for name in self.NAMES:
            self.assertTrue(findings[name]["summary"].startswith("The page the target URL redirects to "), name)
            self.assertTrue(findings[name]["summary"].endswith(". It is on the same origin, outside the target's path."), name)
            self.assertNotIn("/en/", findings[name]["summary"])
            self.assertEqual(findings[name]["evidence"]["final_url"], "https://portal.test/en/")

    def test_a_page_at_or_under_the_target_is_not_named(self):
        for prefix, target, routes in (("", "/", {}), ("/data", "/data/", {}),
                                       ("/data", "/data/", {"/data/": redirect("/data/dataset/"), "/data/dataset/": page()}),
                                       ("/data", "/data/", {"/data/": redirect("/d%61ta/dataset/"), "/d%61ta/dataset/": page()})):
            portal = self.portal("ckan", prefix, routes=routes)
            findings = self.by_id(self.run_on(portal, target=target, sample_size=1)[0])
            self.assertEqual(findings["access.home"]["summary"], AT_TARGET)
            self.assertTrue(findings["access.api-link"]["summary"].startswith("The page at the target URL "))
            self.assertEqual(findings["access.markdown"]["summary"],
                             "The page is not served as Markdown when asked for it with Accept: text/markdown.")
        # A target at the root has every page of its origin under it.
        portal = self.portal("ckan", routes={"/": redirect("/en/"), "/en/": page()})
        self.assertEqual(self.by_id(self.run_on(portal, target="/", sample_size=1)[0])["access.home"]["summary"], AT_TARGET)

    def test_a_path_the_redactor_would_change_is_not_written(self):
        for path in ("/en/token=fixture-secret", "/en/%74oken=fixture-secret"):
            portal = self.portal("ckan", "/data", routes={"/data/": redirect(path), path: page()})
            findings = self.by_id(self.run_on(portal, sample_size=1)[0])
            for name in self.NAMES:
                self.assertNotIn("fixture-secret", findings[name]["summary"] + findings[name]["evidence"]["final_url"], (path, name))
                self.assertEqual(findings[name]["evidence"]["final_url"], "https://portal.test/REDACTED")
                self.assertTrue(findings[name]["summary"].endswith(" It is on the same origin, outside the target's path."))
        # A path that is itself the credential is in no summary, and so in no line of the report but the evidence.
        portal = self.portal("ckan", "/data", routes={"/data/": redirect("/preview/k3y9x/"), "/preview/k3y9x/": page()})
        self.run_on(portal, sample_size=1)
        report = self.results_.report(self.results_.document())
        self.assertNotIn("k3y9x", "".join(line for line in report.splitlines() if "final_url" not in line))

    def test_a_long_url_does_not_push_out_what_was_found(self):
        path = "/en/" + "ab/" * 160
        portal = self.portal("ckan", "/data", routes={"/data/": redirect(path), path: page()})
        findings = self.by_id(self.run_on(portal, sample_size=1)[0])
        for name, found in zip(self.NAMES, ("answered 200", "carries no service-desc", "is not served as Markdown")):
            self.assertIn(found, findings[name]["summary"])
            self.assertLessEqual(len(findings[name]["summary"]), 400)
