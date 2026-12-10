"""A portal none of whose sampled data is in the datastore, and a DCAT-US export at the root of a host
(DECISIONS.md, 10 December 2026)."""

import copy
import json
from unittest import mock

from opendata_agent_check.fetcher import Limits

from . import fixtures
from .support import page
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
                    "so none of the sampled data can be read through the API, and no query was made."))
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
            "of the sampled data can be read through the API, and no query was made. 1 more could not be tested and are not counted."))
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
        self.assertEqual((finding["evidence"]["asked_at_root"], len(finding["requests"])), (True, 2))
        self.assertEqual((portal.count("/data/data.json"), portal.count("/data.json")), (1, 1))
        self.assertEqual(label(findings["catalogue.dcat-us-fields"]), "fail")  # read from the catalogue found

    def test_nothing_at_the_root_either_is_said(self):
        for platform, status in (("ckan", "not-applicable"), ("dkan", "fail")):
            for at_root in (None, page(b"<html><h1>Home</h1></html>"), page(b'{"error": "x"}', content_type="application/json"),
                            page(b"", status=500), page(CATALOGUE, status=500, content_type="application/json"), page(CATALOGUE, content_type="application/json", content_encoding="br")):
                routes = {"/data/data.json": (404, {}, b"")}
                if at_root:
                    routes["/data.json"] = at_root
                finding, portal, _ = self.dcat(platform, routes=routes)
                self.assertEqual((label(finding), finding["summary"].endswith("(it answered 404); on this platform one comes from an "
                                  "extension." + NOR if platform == "ckan" else "(the portal answered 404)." + NOR)), (status, True))
                self.assertIn("/data/data.json", finding["summary"])
                self.assertEqual((finding["evidence"], portal.count("/data.json"), len(finding["requests"])),
                                 ({"status": 404, "asked_at_root": True}, 1, 2))

    def test_the_root_is_not_asked_where_it_could_add_nothing(self):
        # The portal's own export is served under its path.
        finding, portal, _ = self.dcat("dkan")
        self.assertEqual((label(finding), portal.count("/data.json"), "asked_at_root" in finding["evidence"]), ("pass", 0, False))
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
        self.assertEqual((label(finding), finding["summary"], finding["evidence"]["asked_at_root"]), (
            "pass", "/data.json is served; it is larger than this run reads, so only its start was seen. It is at the root of the "
                    "host: /data/data.json answered 404.", True))
        # A large answer there that does not start as a catalogue is not one.
        finding, _, _ = self.dcat("ckan", routes={"/data.json": page(b'{"x": "' + b"y" * 50000 + b'"}', content_type="application/json")},
                                  limits=Limits(max_bytes=20000, hop_timeout=5, io_timeout=3))
        self.assertEqual((label(finding), finding["summary"].endswith(NOR)), ("not-applicable", True))
