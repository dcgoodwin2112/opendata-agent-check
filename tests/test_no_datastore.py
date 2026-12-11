"""A portal none of whose sampled data is in the datastore, and a DCAT-US export at the root of a host
(DECISIONS.md, 10 December 2026)."""

import copy
import dataclasses
import json
from unittest import mock

from opendata_agent_check.adapters.dkan import DkanAdapter
from opendata_agent_check.fetcher import Limits

from . import fixtures
from .support import SECOND_IP, Wiring, page, redirect
from .test_base_path import Case, label

BY_NAME = {d["name"]: d for d in fixtures.DATASETS}
CATALOGUE = json.dumps({"conformsTo": "https://project-open-data.cio.gov/v1.1/schema", "dataset": [{"title": "a"}, {"title": "b"}]}).encode()
NOR = " Nor is one served at /data.json, at the root of the host."


def only(name, *indexes):
    dataset = copy.deepcopy(BY_NAME[name])
    dataset["resources"] = [dataset["resources"][index] for index in indexes]
    return dataset


class NoDatastore(Case):
    def findings(self, platform, datasets):
        sample = [{"key": d["id"] if platform == "dkan" else d["name"], "distributions": [r["id"] for r in d["resources"]]}
                  for d in datasets]
        document, _ = self.run_on(self.portal(platform, datasets=datasets), target="/", saved_sample=sample)
        return self.by_id(document)

    def test_a_portal_of_links_is_said_once_to_have_nothing_to_query(self):
        findings = self.findings("ckan", [only("budget", 1), only("roads", 0)])
        self.assertEqual((label(findings["api.datastore"]), findings["api.datastore"]["summary"]), (
            "fail", "0 of 2 sampled distributions can be queried: the portal's own metadata says none of them is in the datastore, "
                    "so none of the sampled data can be read through the API. None of them was queried."))
        self.assertEqual([label(item) for item in findings["api.datastore"]["items"]], ["fail", "fail"])
        # The dictionary would be in the datastore: with nothing there, there was nothing to fail to read.
        self.assertEqual((label(findings["api.dictionary"]), findings["api.dictionary"]["summary"]), (
            "not-applicable", "No sampled distribution is in the datastore, where this platform keeps its data dictionaries: "
                              "there was none to read."))
        self.assertEqual([(label(item), item["detail"]) for item in findings["api.dictionary"]["items"]], [
            ("not-applicable", "the portal's metadata says this resource is not in the datastore, where its data dictionary would be")] * 2)
        self.assertEqual([label(findings[name]) for name in ("api.pagination", "api.sql", "api.error-names-columns")],
                         ["not-applicable"] * 3)

    def test_a_portal_with_some_data_in_the_datastore_is_counted_as_before(self):
        findings = self.findings("ckan", [only("budget", 0, 1), only("roads", 0)])
        self.assertEqual(findings["api.datastore"]["summary"], "1 of 3 sampled distributions can be queried, not only downloaded.")
        self.assertEqual((label(findings["api.dictionary"]), findings["api.dictionary"]["summary"]), (
            "pass", "A data dictionary was retrieved for 1 of 1 sampled distributions. 2 more are not in the datastore, where this "
                    "platform keeps them, and are not counted."))
        findings = self.findings("ckan", [only("budget", 0)])
        self.assertEqual(findings["api.dictionary"]["summary"], "A data dictionary was retrieved for 1 of 1 sampled distributions.")

    def test_what_was_not_tested_is_still_said_after_the_statement(self):
        # One distribution outside the datastore, one whose query is refused.
        findings = self.findings("ckan", [only("budget", 1), only("permits", 0)])
        self.assertEqual(findings["api.datastore"]["summary"], (
            "0 of 1 sampled distributions can be queried: the portal's own metadata says none of them is in the datastore, so none "
            "of the sampled data can be read through the API. None of them was queried. 1 more could not be tested and are not counted."))
        self.assertEqual(label(findings["api.dictionary"]), "refused (auth-required)")

    def test_metadata_that_does_not_say_is_not_taken_to_say_no(self):
        package = fixtures._ckan_package

        def silent(dataset):
            answer = package(dataset)
            for resource in answer["resources"]:
                del resource["datastore_active"]
            return answer
        with mock.patch.object(fixtures, "_ckan_package", silent):
            findings = self.findings("ckan", [only("budget", 0)])
        self.assertEqual((label(findings["api.datastore"]), label(findings["api.dictionary"]),
                          findings["api.dictionary"]["summary"]),
                         ("pass", "pass", "A data dictionary was retrieved for 1 of 1 sampled distributions."))

    def test_a_platform_that_keeps_dictionaries_elsewhere_still_fails_for_want_of_one(self):
        findings = self.findings("dkan", [only("budget", 1)])
        self.assertEqual(label(findings["api.dictionary"]), "fail")
        self.assertNotIn("not in the datastore", findings["api.dictionary"]["summary"])


class DataJsonAtTheRoot(Case):
    def dcat(self, platform, prefix="/data", routes=None, target=None, **kwargs):
        portal = self.portal(platform, prefix, routes=routes)
        document, _ = self.run_on(portal, target=target or prefix + "/", sample_size=1, **kwargs)
        return self.by_id(document)["catalogue.dcat-us"], portal, self.by_id(document)

    def test_a_catalogue_at_the_root_of_the_host_is_found(self):
        finding, portal, findings = self.dcat("ckan", routes={"/data.json": page(CATALOGUE, content_type="application/json")})
        self.assertEqual((label(finding), finding["summary"]), (
            "pass", "/data.json is a DCAT-US catalogue of 2 dataset(s). It is at the root of the host: /data/data.json answered 404."))
        self.assertEqual((finding["evidence"]["root"], len(finding["requests"])), ("catalogue", 2))
        self.assertEqual((portal.count("/data/data.json"), portal.count("/data.json")), (1, 1))
        self.assertEqual(label(findings["catalogue.dcat-us-fields"]), "fail")  # read from the catalogue found
        self.assertNotIn("listed_by_api", finding["evidence"])  # a catalogue outside the portal's path may be of more than it

    def test_nothing_at_the_root_either_is_said(self):
        for platform, status in (("ckan", "not-applicable"), ("dkan", "fail")):
            for at_root, kind in ((None, "absent"), ((410, {}, b""), "absent"), (page(b"<html><h1>Home</h1></html>"), "not-a-catalogue"),
                                  (page(b'{"error": "x"}', content_type="application/json"), "not-a-catalogue"),
                                  (page(b"", status=500), "not-a-catalogue"),
                                  (page(CATALOGUE, status=500, content_type="application/json"), "not-a-catalogue")):
                routes = {"/data/data.json": (404, {}, b"")}
                if at_root:
                    routes["/data.json"] = at_root
                finding, portal, _ = self.dcat(platform, routes=routes)
                self.assertEqual((label(finding), finding["summary"].endswith("(it answered 404); on this platform one comes from an "
                                  "extension." + NOR if platform == "ckan" else "(the portal answered 404)." + NOR)), (status, True))
                self.assertIn("/data/data.json", finding["summary"])
                self.assertEqual((finding["evidence"], portal.count("/data.json"), len(finding["requests"])),
                                 ({"status": 404, "root": kind}, 1, 2))

    def test_the_root_is_not_asked_where_it_could_add_nothing(self):
        # The portal's own export is served under its path.
        finding, portal, _ = self.dcat("dkan")
        self.assertEqual((label(finding), portal.count("/data.json"), "root" in finding["evidence"]), ("pass", 0, False))
        self.assertIsNone(self.run_.dcat_us_first)
        self.assertNotIn("root of the host", finding["summary"])
        # The path answered, but not that the file is absent.
        finding, portal, _ = self.dcat("dkan", routes={"/data/data.json": page(b"", status=500)})
        self.assertEqual((label(finding), portal.count("/data.json"), finding["evidence"]), ("fail", 0, {"status": 500}))
        # Gone is absent, as not found is.
        finding, portal, _ = self.dcat("dkan", routes={"/data/data.json": (410, {}, b"")})
        self.assertEqual((portal.count("/data.json"), finding["summary"].endswith(NOR)), (1, True))
        # A portal at the root was asked there already.
        finding, portal, _ = self.dcat("ckan", prefix="")
        self.assertEqual((label(finding), portal.count("/data.json"), finding["evidence"]), ("not-applicable", 1, {"status": 404}))
        self.assertNotIn("root of the host", finding["summary"])

    def test_a_catalogue_at_the_root_too_large_to_read_whole(self):
        big = b'{"dataset": [{"title": "' + b"y" * 50000 + b'"}]}'
        finding, _, findings = self.dcat("ckan", routes={"/data.json": page(big, content_type="application/json")},
                                         limits=Limits(max_bytes=20000, hop_timeout=5, io_timeout=3))
        self.assertEqual((label(finding), finding["summary"], finding["evidence"]["root"]), (
            "pass", "/data.json is served; it is larger than this run reads, so only its start was seen. It is at the root of the "
                    "host: /data/data.json answered 404.", "catalogue"))
        # A large answer there that does not start as a catalogue is not one.
        finding, _, _ = self.dcat("ckan", routes={"/data.json": page(b'{"x": "' + b"y" * 50000 + b'"}', content_type="application/json")},
                                  limits=Limits(max_bytes=20000, hop_timeout=5, io_timeout=3))
        self.assertEqual((label(finding), finding["summary"].endswith(NOR)), ("not-applicable", True))

    def test_a_catalogue_wrapped_in_another_member_is_not_one_however_large(self):
        limits = Limits(max_bytes=20000, hop_timeout=5, io_timeout=3)
        for body in (b'{"wrapper": {"dataset": [{"title": "' + b"y" * 50000 + b'"}]}}',
                     b'{"note": "\\"dataset\\": [", "x": "' + b"y" * 50000 + b'"}',
                     b'[{"dataset": ["' + b"y" * 50000 + b'"]}]', b'callback({"dataset": ["' + b"y" * 50000 + b'"]})',
                     b'{"dataset": {"x": ["' + b"y" * 50000 + b'"]}}'):
            wrapped = page(body, content_type="application/json")
            finding, _, _ = self.dcat("ckan", routes={"/data.json": wrapped}, limits=limits)
            self.assertEqual((label(finding), finding["evidence"]["root"]), ("not-applicable", "not-a-catalogue"), body[:40])
            # Under the portal's own path the same answer is a failure: something is served there, and not a catalogue.
            finding, _, _ = self.dcat("dkan", routes={"/data/data.json": wrapped}, limits=limits)
            self.assertEqual(label(finding), "fail", body[:40])
        nested_first = b'{"a": {"dataset": 1}, "b": ["}", "]"], "c": "6\\" wide", "dataset" : [{"title": "' + b"y" * 50000 + b'"}]}'
        finding, _, _ = self.dcat("ckan", routes={"/data.json": page(nested_first, content_type="application/json")}, limits=limits)
        self.assertEqual((label(finding), finding["evidence"]["root"]), ("pass", "catalogue"))

    def test_a_root_that_refuses_does_not_cut_the_portals_own_checks_short(self):
        portal = self.portal("ckan", "/data", routes={"/data.json": (403, {}, b"")})
        document, _ = self.run_on(portal, sample_size=7)
        findings = self.by_id(document)
        at_root = self.table(self.run_on(self.portal("ckan"), target="/", sample_size=7)[0])
        table = self.table(document)
        self.assertEqual({name: row for name, row in table.items() if name != "catalogue.dcat-us"},
                         {name: row for name, row in at_root.items() if name != "catalogue.dcat-us"})
        finding = findings["catalogue.dcat-us"]
        self.assertEqual((label(finding), finding["evidence"], finding["summary"].endswith(
            " /data.json, at the root of the host, was not read: whether one is served there is not known.")),
            ("not-applicable", {"status": 404, "root": "not-read"}, True))
        # It is the last request the checks make.
        self.assertEqual(portal.paths()[-1], "/data.json")

    def test_a_root_this_run_may_not_ask_is_not_said_to_serve_nothing(self):
        robots = page(b"User-agent: *\nDisallow: /data.json\n", content_type="text/plain")
        finding, portal, _ = self.dcat("ckan", routes={"/robots.txt": robots, "/data.json": page(CATALOGUE, content_type="application/json")})
        self.assertEqual((portal.count("/data.json"), finding["evidence"]["root"], "Nor is one" in finding["summary"],
                          "was not read" in finding["summary"]), (0, "not-read", False, True))
        coded = page(CATALOGUE, content_type="application/json", content_encoding="br")
        finding, portal, _ = self.dcat("ckan", routes={"/data.json": coded})
        self.assertEqual((portal.count("/data.json"), finding["evidence"]["root"], "Nor is one" in finding["summary"]),
                         (1, "not-read", False))

    def test_a_path_that_redirects_to_the_root_is_not_asked_there_twice(self):
        finding, portal, _ = self.dcat("ckan", routes={"/data/data.json": redirect("/data.json")})
        self.assertEqual((label(finding), portal.count("/data.json"), finding["evidence"], len(finding["requests"])),
                         ("not-applicable", 1, {"status": 404, "root": "absent"}, 2))
        self.assertTrue(finding["summary"].endswith(" /data/data.json redirects to /data.json, at the root of the host, which answered that."))
        # A redirect to the root that finds a catalogue was never absent: the path's answer is the catalogue.
        finding, portal, _ = self.dcat("ckan", routes={"/data/data.json": redirect("/data.json"),
                                                        "/data.json": page(CATALOGUE, content_type="application/json")})
        self.assertEqual((label(finding), portal.count("/data.json"), "root" in finding["evidence"]), ("pass", 1, False))
        # Read from outside the portal's path, as the one found at the root is: its count is not held against the API's.
        self.assertEqual((finding["summary"], "listed_by_api" in finding["evidence"]),
                         ("/data/data.json is a DCAT-US catalogue of 2 dataset(s).", False))


class TwoCounts(Case):
    """The portal's API and its DCAT-US catalogue each give a count of datasets: a difference is said, not graded."""

    def dcat(self, datasets=None, listing=None):
        routes = {} if datasets is None else {"/data.json": page(json.dumps({"dataset": [{"title": "t"}] * datasets}).encode(),
                                                                 content_type="application/json")}
        portal = self.portal("dkan", routes=routes)
        enumerate_ = DkanAdapter.enumerate

        def changed(adapter, *args):
            got = enumerate_(adapter, *args)
            return dataclasses.replace(got, value=dataclasses.replace(got.value, **listing))
        with mock.patch.object(DkanAdapter, "enumerate", changed if listing else enumerate_):
            document, _ = self.run_on(portal, target="/", sample_size=1)
        findings = self.by_id(document)
        return findings["catalogue.dcat-us"], findings["catalogue.native"]["evidence"]["listed"]

    def test_the_same_count_is_not_remarked_on(self):
        _, listed = self.dcat()
        finding, _ = self.dcat(listed)
        self.assertEqual((label(finding), finding["summary"]), ("pass", f"/data.json is a DCAT-US catalogue of {listed} dataset(s)."))
        self.assertNotIn("listed_by_api", finding["evidence"])

    def test_a_different_count_is_said_and_does_not_change_the_status(self):
        _, listed = self.dcat()
        for datasets in (listed + 1, listed - 1):
            with self.subTest(datasets=datasets):
                finding, _ = self.dcat(datasets)
                self.assertEqual((label(finding), finding["summary"]), (
                    "pass", f"/data.json is a DCAT-US catalogue of {datasets} dataset(s). The portal's API lists {listed}: "
                            "the two counts differ."))
                self.assertEqual((finding["evidence"]["listed_by_api"], finding["evidence"]["datasets"]), (listed, datasets))

    def test_a_listing_that_is_not_whole_is_not_a_count(self):
        _, listed = self.dcat()
        for listing in ({"truncated": True}, {"skipped": 1}, {"total": listed + 1}):
            with self.subTest(listing=listing):
                finding, _ = self.dcat(listed + 1, listing)
                self.assertEqual(finding["summary"], f"/data.json is a DCAT-US catalogue of {listed + 1} dataset(s).")
                self.assertNotIn("listed_by_api", finding["evidence"])

    def test_a_listing_that_gives_no_total_is_a_count(self):
        _, listed = self.dcat()
        finding, _ = self.dcat(listed + 1, {"total": None})
        self.assertIn(f"The portal's API lists {listed}: the two counts differ.", finding["summary"])

    def test_a_catalogue_on_another_origin_is_not_compared(self):
        other = "https://files.test"
        portal = self.portal("dkan", routes={"/data.json": redirect(other + "/data.json")})
        elsewhere = self.portal(routes={"/data.json": page(json.dumps({"dataset": [{"title": "t"}]}).encode(),
                                                             content_type="application/json")})
        document, _ = self.run_on(portal, target="/", sample_size=1, allow_origins=[other],
                                  wiring=Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: elsewhere.port}))
        finding = self.by_id(document)["catalogue.dcat-us"]
        self.assertEqual((label(finding), "listed_by_api" in finding["evidence"]), ("pass", False))
        self.assertNotIn("counts differ", finding["summary"])
