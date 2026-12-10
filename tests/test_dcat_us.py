"""DCAT-US: the version a catalogue declares, and validation against its schema with the validate extra
(phases/validate-extra.md)."""

import copy
import glob
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

from opendata_agent_check import dcatus
from opendata_agent_check.netpolicy import UrlError

from .support import page
from .test_base_path import Case, label
from .test_cli import run as cli

try:
    dcatus.library()
    HAVE = True
except dcatus.Unavailable:
    HAVE = False

EXAMPLES = os.path.join(os.path.dirname(__file__), "data", "dcat-us-3.0-examples")
V11 = "https://project-open-data.cio.gov/v1.1/schema"
V30 = {"@type": "Standard", "title": "DCAT-US 3.0", "identifier": "https://resources.data.gov/dcat-us/3.0.0"}
THREE = {"title": "Trees", "description": "Street trees.", "identifier": "https://data.example.gov/d/trees",
         "contactPoint": {"fn": "Data Office", "hasEmail": "mailto:data@example.gov"}}
ONE = {"title": "Trees", "description": "Street trees.", "keyword": ["trees"], "modified": "2026-10-01", "identifier": "trees",
       "accessLevel": "public", "publisher": {"name": "City"}, "contactPoint": {"fn": "Data Office", "hasEmail": "mailto:data@example.gov"}}


def catalogue(conforms, *datasets):
    return page(json.dumps({"conformsTo": conforms, "dataset": list(datasets)}).encode(), content_type="application/json")


class Fields(Case):
    def fields(self, served, **options):
        portal = self.portal("dkan", routes={"/data.json": served})
        document, _ = self.run_on(portal, target="/", sample_size=1, **options)
        self.document = document
        finding = self.by_id(document)["catalogue.dcat-us-fields"]
        return label(finding), finding["summary"], finding["evidence"], {item["key"]: (item["status"], item["detail"]) for item in finding["items"]}


class Declared(Fields):
    def test_what_a_catalogue_says_it_conforms_to(self):
        for value, expected in (
                (V11, (V11, "1.1")), (V11 + "/", (V11 + "/", "1.1")), (V11.replace("https", "http"), (V11.replace("https", "http"), "1.1")),
                (V11 + "/catalog.json", (V11 + "/catalog.json", "1.1")), (" " + V11 + " ", (V11, "1.1")),
                (V30, (V30["identifier"], "3.0")), ([V30], (V30["identifier"], "3.0")), (V30["identifier"] + "/", (V30["identifier"] + "/", "3.0")),
                ({"@id": "https://resources.data.gov/dcat-us/3.0.1"}, ("https://resources.data.gov/dcat-us/3.0.1", "3.0")),
                ("https://resources.data.gov/dcat-us/3.0", ("https://resources.data.gov/dcat-us/3.0", "3.0")),
                (["https://example.org/profile", V30["identifier"]], (V30["identifier"], "3.0")),
                # Named, and no version this tool knows: said as it is, and taken for none.
                ("DCAT-US 3.0", ("DCAT-US 3.0", None)), ({"title": "DCAT-US 3"}, ("DCAT-US 3", None)), ({"title": "HHS DCAT-US 3.0"}, ("HHS DCAT-US 3.0", None)),
                ({"title": "DCAT-US 3.0 "}, ("DCAT-US 3.0", "3.0")), ({"@type": "Standard", "title": "DCAT-US 3.0.0"}, ("DCAT-US 3.0.0", "3.0")),
                ([{"title": "Other"}, {"title": "DCAT-US 3.0"}], ("DCAT-US 3.0", "3.0")),
                # An identifier that names a version is believed before a title that names another.
                ({"identifier": V11, "title": "DCAT-US 3.0"}, (V11, "1.1")),
                ({"identifier": "https://example.org/x", "title": "DCAT-US 3.0"}, ("DCAT-US 3.0", "3.0")),
                ("https://resources.data.gov/dcat-us/4.0.0", ("https://resources.data.gov/dcat-us/4.0.0", None)),
                (V11 + "/other", (V11 + "/other", None)), ("x" + V11, ("x" + V11, None)), (V30["identifier"] + "x", (V30["identifier"] + "x", None)),
                ("https://resources.data.gov/dcat-us/3.1.0", ("https://resources.data.gov/dcat-us/3.1.0", None)),
                ("x" * 300, ("x" * 300, None)),
                (None, ("", None)), ("", ("", None)), ("  ", ("", None)), (7, ("", None)), ({}, ("", None)), ([], ("", None)), ([None, {}], ("", None)),
                ({"identifier": 7, "title": ["x"]}, ("", None))):
            self.assertEqual(dcatus.declared(value), expected, value)
        # Only the first ten entries of a list are read.
        self.assertEqual(dcatus.declared(["a"] * 10 + [V11]), ("a", None))
        self.assertEqual(dcatus.declared(["a"] * 9 + [V11]), (V11, "1.1"))

    def test_a_dcat_us_3_catalogue_is_not_said_to_declare_nothing(self):
        status, summary, evidence, _ = self.fields(catalogue(V30, THREE, THREE))
        self.assertEqual((status, evidence["conforms_to"], evidence["dcat_us_version"], evidence["validated_against_schema"]),
                         ("pass", V30["identifier"], "3.0", False))
        self.assertEqual(summary, "Required-field presence only, not schema validation. conformsTo is declared and the first 2 "
                                  "datasets carry every required field.")
        self.assertEqual(self.by_id(self.document)["catalogue.dcat-us"]["evidence"]["conforms_to"], V30["identifier"])
        # What a portal wrote there is cut between words and redacted, never cut inside a URL's credentials (diff review).
        long = "x " * 90 + "//user:CONFORMSECRET-1@host.example/schema " + "y" * 40
        for cut in range(175, 215):
            _, _, evidence, _ = self.fields(catalogue(long[:cut] + " tail " * 30, ONE))
            written = json.dumps(self.document)
            self.assertNotIn("CONFORMSECRET", written, cut)
            self.assertLessEqual(len(evidence["conforms_to"]), 200)
        # Its own required fields, not 1.1's: one without an identifier fails, and is said to.
        status, summary, _, _ = self.fields(catalogue(V30, THREE, {k: v for k, v in THREE.items() if k != "identifier"}))
        self.assertEqual((status, "lack: identifier (1)" in summary), ("fail", True))

    def test_a_version_1_1_catalogue_and_one_that_names_none_are_held_to_1_1s_fields(self):
        for conforms, version in ((V11, "1.1"), ("https://example.org/profile", None)):
            status, summary, evidence, _ = self.fields(catalogue(conforms, THREE))
            self.assertEqual((status, evidence["dcat_us_version"]), ("fail", version), conforms)
            self.assertIn("lack: keyword (1), modified (1), publisher (1), accessLevel (1)", summary)
            self.assertEqual(self.fields(catalogue(conforms, ONE))[0], "pass", conforms)
        status, summary, evidence, _ = self.fields(catalogue(None, ONE))
        self.assertEqual((status, "conformsTo is not declared" in summary, evidence["conforms_to"]), ("fail", True, None))

    def test_validation_is_refused_without_the_extra_before_any_request(self):
        with mock.patch.dict(sys.modules, {"jsonschema": None}):
            with self.assertRaises(dcatus.Unavailable):
                dcatus.library()
            portal = self.portal("dkan")
            code, out, err = cli(["check", f"https://portal.test/", "--validate", "--out", "/nonexistent/oac"])
        self.assertEqual(code, 2)
        self.assertIn("--validate needs the validate extra: pip install 'opendata-agent-check[validate]'", err)
        self.assertEqual(portal.paths(), [])

    def test_the_shipped_schemas_are_the_ones_named(self):
        one, three = dcatus._files("1.1"), dcatus._files("3.0")
        self.assertEqual(sorted(one), ["catalog.json", "dataset.json", "distribution.json", "organization.json", "vcard.json"])
        self.assertEqual(len(three), 26)
        self.assertEqual({schema["$id"].rsplit("/", 1)[0] for schema in three.values()}, {"https://resources.data.gov/dcat-us/3.0.0/definitions"})
        self.assertEqual(tuple(one["dataset.json"]["required"]), dcatus.FEDERAL_ONLY + dcatus.REQUIRED["1.1"])
        self.assertEqual(sorted(three["Dataset.json"]["required"]), sorted(dcatus.REQUIRED["3.0"]))


@unittest.skipUnless(HAVE, "the validate extra is not installed")
class Validated(Fields):
    def test_a_value_a_keyword_would_take_too_long_over_is_not_judged(self):
        # The schemas' own pattern for an address has overlapping repeats: a long string of dots is the slow case.
        slow = "mailto:a@" + "a." * 2_000_000
        validator = dcatus.validators("1.1")["dataset-non-federal"]
        started = time.monotonic()
        self.assertEqual(dcatus.errors(validator, dict(ONE, contactPoint={"fn": "x", "hasEmail": slow})), ["could not be checked"])
        self.assertLess(time.monotonic() - started, 5)
        at = "mailto:a@" + "a" * (dcatus.MAX_PATTERN_TEXT - len("mailto:a@") - len(".gov")) + ".gov"
        self.assertEqual((len(at), dcatus.errors(validator, dict(ONE, contactPoint={"fn": "x", "hasEmail": at}))), (dcatus.MAX_PATTERN_TEXT, []))
        self.assertEqual(dcatus.errors(validator, dict(ONE, contactPoint={"fn": "x", "hasEmail": at.replace("a@", "a@a")})), ["could not be checked"])
        # Both versions' validators are bounded, whatever their schemas hold today.
        jsonschema = dcatus.library()[0]
        for cls in (jsonschema.Draft4Validator, jsonschema.Draft202012Validator):
            made = dcatus._bounded(jsonschema, cls)({"pattern": "^a+$"})
            self.assertEqual((dcatus.errors(made, "a" * dcatus.MAX_PATTERN_TEXT), dcatus.errors(made, "a" * (dcatus.MAX_PATTERN_TEXT + 1)),
                              dcatus.errors(made, "b")), ([], ["could not be checked"], ["the dataset: pattern"]))
        for version, stock in (("1.1", jsonschema.Draft4Validator), ("3.0", jsonschema.Draft202012Validator)):
            for made in dcatus.validators(version).values():
                self.assertIsNot(made.VALIDATORS["pattern"], stock.VALIDATORS["pattern"], version)
                self.assertIsNot(made.VALIDATORS["uniqueItems"], stock.VALIDATORS["uniqueItems"], version)
        # A long text no pattern is tried on is judged as before.
        self.assertEqual(dcatus.errors(dcatus.validators("3.0")["dataset"], dict(THREE, description="word " * 100_000)), [])
        # A list too long to search for duplicates.
        made = dcatus._bounded(jsonschema, jsonschema.Draft202012Validator)({"uniqueItems": True})
        self.assertEqual(dcatus.errors(made, list(range(dcatus.MAX_UNIQUE_ITEMS))), [])
        self.assertEqual(dcatus.errors(made, list(range(dcatus.MAX_UNIQUE_ITEMS + 1))), ["could not be checked"])
        self.assertEqual(dcatus.errors(made, [1, 1]), ["the dataset: uniqueItems"])
        status, _, _, items = self.fields(catalogue(V11, ONE, dict(ONE, contactPoint={"fn": "x", "hasEmail": slow[:5000]})), validate=True)
        self.assertEqual((status, items["dataset 1"][0], items["dataset 2"]),
                         ("pass", "pass", ("not-tested", "the dataset could not be checked against the schema")))

    def test_a_catalogue_that_names_3_0_by_title_alone_is_validated(self):
        with open(os.path.join(EXAMPLES, "Catalog-good-typical_example.json"), encoding="utf-8") as handle:
            typical = json.load(handle)
        self.assertNotIn("identifier", typical["conformsTo"])
        served = page(json.dumps(typical).encode(), content_type="application/json")
        status, summary, evidence, _ = self.fields(served, validate=True)
        self.assertEqual((status, evidence["dcat_us_version"], evidence["validated_against_schema"], evidence["conforms_to"]),
                         ("pass", "3.0", True, "DCAT-US 3.0"))

    def test_the_standards_own_examples(self):
        validator = dcatus.validators("3.0")["dataset"]
        names = sorted(os.path.basename(path) for path in glob.glob(os.path.join(EXAMPLES, "*.json")))
        self.assertEqual(len(names), 17)
        for name in names:
            with open(os.path.join(EXAMPLES, name), encoding="utf-8") as handle:
                example = json.load(handle)
            if name.startswith("Dataset-good"):
                self.assertEqual(dcatus.errors(validator, example), [], name)
            elif name.startswith("Dataset-bad"):
                self.assertEqual(dcatus.errors(validator, example), ["accrualPeriodicity: anyOf"], name)
            elif name.startswith("Catalog-good"):
                for dataset in example["dataset"]:
                    self.assertEqual(dcatus.errors(validator, dataset), [], name)

    def test_a_3_0_catalogue_is_validated_against_3_0(self):
        bad = dict(THREE, contactPoint={"fn": "Data Office"}, accrualPeriodicity="whenever SECRETVALUE-1", title=7)
        del bad["identifier"]
        status, summary, evidence, items = self.fields(catalogue(V30, THREE, bad), validate=True)
        self.assertEqual((status, evidence["validated_against_schema"], evidence["dcat_us_version"], evidence["federal_form"], evidence["datasets_read"]),
                         ("fail", True, "3.0", None, 2))
        self.assertEqual(summary, "Validated against the schema of DCAT-US 3.0.0 (GSA/dcat-us at 4996591): 1 of the first 2 datasets are valid.")
        self.assertEqual(items["dataset 1"], ("pass", ""))
        self.assertEqual(items["dataset 2"][0], "fail")
        for said in ("identifier is missing", "accrualPeriodicity: anyOf", "title: type"):
            self.assertIn(said, items["dataset 2"][1])
        self.assertNotIn("SECRETVALUE", json.dumps(self.document))
        self.assertEqual(self.fields(catalogue(V30, THREE, THREE), validate=True)[0], "pass")
        # Not 1.1's rules: a 3.0 dataset owes no keyword, publisher or accessLevel.
        self.assertEqual(self.fields(catalogue(V30, THREE), validate=True)[3], {"dataset 1": ("pass", "")})

    def test_a_1_1_catalogue_is_validated_in_the_form_each_dataset_owes(self):
        federal = dict(ONE, bureauCode=["015:11"], programCode=["015:001"])
        half = dict(ONE, bureauCode=["015:11"])
        status, summary, evidence, items = self.fields(catalogue(V11, ONE, federal, half), validate=True)
        self.assertEqual((status, evidence["federal_form"], evidence["dcat_us_version"]), ("fail", 2, "1.1"))
        self.assertEqual(summary, "Validated against the schema of DCAT-US 1.1 (Project Open Data v1.1 schema, resources.data.gov) "
                                  "(2 in the federal form, which also requires bureauCode and programCode): 2 of the first 3 datasets are valid.")
        self.assertEqual(items, {"dataset 1": ("pass", ""), "dataset 2": ("pass", ""), "dataset 3": ("fail", "programCode is missing")})
        status, summary, evidence, _ = self.fields(catalogue(V11, ONE), validate=True)
        self.assertEqual((status, evidence["federal_form"]), ("pass", 0))
        self.assertIn("(the non-federal form: bureauCode and programCode are not required): 1 of the first 1 datasets are valid.", summary)
        # More than presence: a field that is there and wrong.
        wrong = dict(ONE, accessLevel="secret", contactPoint={"fn": "x", "hasEmail": "not-an-address"}, modified=7)
        self.assertEqual(self.fields(catalogue(V11, wrong))[0], "pass")
        self.assertEqual(self.fields(catalogue(V11, wrong), validate=True)[3],
                         {"dataset 1": ("fail", "accessLevel: enum; contactPoint.hasEmail: pattern; modified: anyOf")})
        # An empty federal field is not a federal dataset.
        self.assertEqual(self.fields(catalogue(V11, dict(ONE, bureauCode=[])), validate=True)[2]["federal_form"], 0)

    def test_nothing_is_validated_where_no_known_version_is_named(self):
        for conforms, said in (("https://example.org/profile", "conformsTo names no schema this tool holds (DCAT-US 1.1 or 3.0)"),
                               (None, "with no conformsTo there is no schema to validate against")):
            status, summary, evidence, items = self.fields(catalogue(conforms, ONE), validate=True)
            self.assertEqual((evidence["validated_against_schema"], items), (False, {}), conforms)
            self.assertTrue(summary.startswith("Required-field presence only, not schema validation. "), summary)
            self.assertTrue(summary.endswith(f" Nothing was validated: {said}."), summary)
        # Without --validate nothing is said of validation, and nothing is validated.
        status, summary, evidence, _ = self.fields(catalogue(V11, dict(ONE, accessLevel="secret")))
        self.assertEqual((status, evidence["validated_against_schema"], "Nothing was validated" in summary), ("pass", False, False))
        # A catalogue with no dataset has nothing to validate.
        status, summary, evidence, _ = self.fields(catalogue(V11), validate=True)
        self.assertEqual((status, evidence["validated_against_schema"], summary.endswith("The catalogue lists no dataset.")), ("fail", False, True))

    def test_errors_name_fields_and_the_schemas_words_and_no_value(self):
        validator = dcatus.validators("3.0")["dataset"]
        odd = dict(THREE, distribution=[{"title": 7}, {"we ird key SECRETVALUE-2": 1, "byteSize": "SECRETVALUE-3"}], keyword="SECRETVALUE-4")
        found = dcatus.errors(validator, odd)
        self.assertNotIn("SECRETVALUE", " ".join(found))
        self.assertIn("distribution.[].title: type", found)
        self.assertEqual(found, sorted(set(found)))
        # A name that is not a plain word is not written.
        from_schema = dcatus.library()[0].Draft202012Validator({"properties": {"a b": {"properties": {"c": {"type": "string"}}}}})
        self.assertEqual(dcatus.errors(from_schema, {"a b": {"c": 1}}), ["?.c: type"])
        self.assertEqual(dcatus.errors(from_schema, []), [])
        # Said once each, in a fixed order, however often and in whatever order they were found.
        made = dcatus.library()[0].Draft202012Validator
        self.assertEqual(dcatus.errors(made({"items": {"type": "string"}}), [1, 2, 3]), ["[]: type"])
        self.assertEqual(dcatus.errors(made({"properties": {"b": {"type": "string"}, "a": {"type": "string"}}}), {"b": 1, "a": 1}),
                         ["a: type", "b: type"])
        self.assertEqual(dcatus.errors(dcatus.library()[0].Draft202012Validator({"type": "object"}), []), ["the dataset: type"])

    def test_many_errors_are_cut_and_counted(self):
        validator = dcatus.library()[0].Draft202012Validator({"required": [f"f{n:02d}" for n in range(60)]})
        found = dcatus.errors(validator, {})
        self.assertEqual(len(found), 60)  # one keyword's findings are taken whole; the cap is between keywords
        self.assertEqual(dcatus.phrase(found), "f00 is missing; f01 is missing; f02 is missing; f03 is missing; f04 is missing; and 55 more")
        self.assertEqual(dcatus.phrase(found[:5]), "f00 is missing; f01 is missing; f02 is missing; f03 is missing; f04 is missing")
        self.assertEqual(dcatus.phrase([]), "")
        wide = dcatus.library()[0].Draft202012Validator({"properties": {f"p{n:03d}": {"type": "string"} for n in range(80)}})
        self.assertEqual(len(dcatus.errors(wide, {f"p{n:03d}": n for n in range(80)})), dcatus.MAX_ERRORS)

    def test_a_schema_that_points_elsewhere_is_not_fetched_and_gives_no_verdict(self):
        jsonschema, referencing = dcatus.library()
        validator = jsonschema.Draft202012Validator({"$ref": "https://elsewhere.test/schema.json"}, registry=referencing.Registry())
        self.assertEqual(dcatus.errors(validator, {}), ["could not be checked"])
        with mock.patch.object(dcatus, "errors", return_value=["could not be checked"]):
            status, summary, _, items = self.fields(catalogue(V30, THREE), validate=True)
        self.assertEqual((status, items), ("not-tested (error)", {"dataset 1": ("not-tested", "the dataset could not be checked against the schema")}))
        # Every reference in the shipped schemas is to a shipped schema.
        for version in ("1.1", "3.0"):
            for validator in dcatus.validators(version).values():
                self.assertNotEqual(dcatus.errors(validator, copy.deepcopy(THREE)), ["could not be checked"], version)

    def test_the_option_reaches_the_run_from_the_command_line(self):
        from . import fixtures
        from .support import Portal
        portal = Portal(tls=False, routes={})
        self.addCleanup(portal.close)
        base = f"http://127.0.0.1:{portal.port}"
        portal.routes.update(fixtures.dkan_routes(base))
        portal.routes["/data.json"] = catalogue(V30, THREE)
        with tempfile.TemporaryDirectory() as out:
            for extra, validated in ((["--validate"], True), ([], False)):
                target = os.path.join(out, str(validated))
                code, _, err = cli(["check", base + "/", "--allow-private", "--interval", "0", "--sample", "1", "--out", target, *extra])
                self.assertEqual((code, err), (0, ""))
                with open(os.path.join(target, "results.json"), encoding="utf-8") as handle:
                    finding = self.by_id(json.load(handle))["catalogue.dcat-us-fields"]
                self.assertEqual((label(finding), finding["evidence"]["validated_against_schema"]), ("pass", validated))

    def test_only_the_first_twenty_datasets_are_validated(self):
        status, _, evidence, items = self.fields(catalogue(V30, *([THREE] * 20 + [{}])), validate=True)
        self.assertEqual((status, evidence["datasets_read"], len(items)), ("pass", 20, 20))


if __name__ == "__main__":
    unittest.main()
