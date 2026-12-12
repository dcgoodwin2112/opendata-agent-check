"""tools/fed_sample.py: the sample federal catalogue is what it says, before any portal is loaded with it."""

import contextlib
import csv
import importlib.util
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from opendata_agent_check import dcatus

ROOT = Path(__file__).resolve().parent.parent
HAVE = importlib.util.find_spec("jsonschema") is not None


def load():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import fed_sample
    finally:
        sys.path.pop(0)
    return fed_sample


class Sample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = load()
        cls.catalogue, cls.files, cls.dictionaries, cls.manifest = cls.sample.build("https://portal.test/f")
        cls.datasets = {dataset["identifier"]: dataset for dataset in cls.catalogue["dataset"]}

    def test_the_same_arguments_write_the_same_bytes(self):
        again = self.sample.build("https://portal.test/f")
        self.assertEqual(json.dumps(again[0]), json.dumps(self.catalogue))
        self.assertEqual(again[1], self.files)
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "out"
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(self.sample.main([str(out)]), 0)
            self.assertIn("20 datasets, 20 files, 18 dictionaries", said.getvalue())
            self.assertEqual(sorted(path.name for path in (out / "files").iterdir()), sorted(self.files))
            self.assertEqual(json.loads((out / "manifest.json").read_text()), self.manifest)
            with self.assertRaises(FileExistsError):  # never into a directory that is there
                self.sample.main([str(out)])

    def test_every_dataset_has_what_dcat_us_1_1_requires_of_a_federal_one(self):
        self.assertEqual(dcatus.declared(self.catalogue["conformsTo"])[1], "1.1")
        self.assertEqual(len(self.datasets), len(self.catalogue["dataset"]))  # identifiers are unique
        self.assertEqual(sorted(self.datasets), sorted(self.manifest))
        for identifier, dataset in self.datasets.items():
            self.assertEqual([name for name in dcatus.REQUIRED["1.1"] if name not in dataset], [], identifier)
            self.assertRegex(dataset["bureauCode"][0], r"\A999:\d\d\Z")  # no agency's
            self.assertRegex(dataset["programCode"][0], r"\A999:\d\d\d\Z")
            self.assertEqual(dataset["publisher"]["subOrganizationOf"]["name"], self.sample.DEPARTMENT)
            self.assertIn("invented", dataset["description"])
            self.assertTrue(dataset["contactPoint"]["hasEmail"].endswith("@agency.example"))

    @unittest.skipUnless(HAVE, "the validate extra is not installed")
    def test_every_dataset_is_valid_against_the_shipped_schema(self):
        validator = dcatus.validators("1.1")["dataset"]
        for identifier, dataset in self.datasets.items():
            self.assertEqual(dcatus.errors(validator, dataset), [], identifier)

    def test_each_table_is_the_file_its_dictionary_describes(self):
        for identifier, entry in self.manifest.items():
            if entry["csv"] is None:
                continue
            rows = list(csv.DictReader(io.StringIO(self.files[entry["csv"]].decode())))
            self.assertEqual(len(rows), entry["rows"], identifier)
            self.assertGreaterEqual(len(rows), 40, identifier)  # enough to page through
            first = self.datasets[identifier]["distribution"][0]
            self.assertEqual(first["downloadURL"], f"https://portal.test/f/files/{entry['csv']}")
            if entry["dictionary"]:
                fields = self.dictionaries[entry["dictionary"]]["fields"]
                self.assertEqual([field["name"] for field in fields], list(rows[0]), identifier)
                self.assertTrue(all(field["title"] and field["description"] and field["type"] for field in fields), identifier)
                self.assertEqual(first["describedBy"], f"https://portal.test/f/dictionaries/{entry['dictionary']}")
            else:
                self.assertNotIn("describedBy", first)

    def test_each_case_is_in_the_catalogue_once_and_is_what_it_is_called(self):
        by_case = {}
        for identifier, entry in self.manifest.items():
            for case in entry["cases"]:
                by_case.setdefault(case, []).append(identifier)
        self.assertEqual(sorted(by_case), ["big-table", "dead-link", "no-dictionary", "no-distribution", "no-licence", "non-public",
                                           "not-in-datastore", "other-origin", "stale-modified"])
        self.assertTrue(all(len(found) == 1 for found in by_case.values()))
        one = {case: self.datasets[found[0]] for case, found in by_case.items()}
        served = {f"https://portal.test/f/files/{name}" for name in self.files}
        links = lambda dataset: [entry["downloadURL"] for entry in dataset.get("distribution", [])]
        self.assertGreater(self.manifest[by_case["big-table"][0]]["rows"], 32000)
        self.assertEqual([link for link in links(one["dead-link"]) if link not in served], ["https://portal.test/f/files/program-spending-2023-withdrawn.csv"])
        self.assertNotIn("describedBy", one["no-dictionary"]["distribution"][0])
        self.assertNotIn("distribution", one["no-distribution"])
        self.assertNotIn("license", one["no-licence"])
        self.assertEqual(one["non-public"]["accessLevel"], "non-public")
        archive = self.files[self.manifest[by_case["not-in-datastore"][0]]["other_files"][0]]
        self.assertEqual(zipfile.ZipFile(io.BytesIO(archive)).namelist(), ["notes.txt"])
        self.assertEqual([link for link in links(one["other-origin"]) if not link.startswith("https://portal.test/")],
                         ["https://maps.agency.example/field-offices-2023.geojson"])
        self.assertLess(one["stale-modified"]["modified"], "2012")
        # Every other dataset is the plain case: public, licensed, one file that is there.
        for identifier, dataset in self.datasets.items():
            if not self.manifest[identifier]["cases"]:
                self.assertEqual((dataset["accessLevel"], "license" in dataset, [link in served for link in links(dataset)]),
                                 ("public", True, [True]), identifier)


def tool(name):
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        return __import__(name)
    finally:
        sys.path.pop(0)


class ForDkan(unittest.TestCase):
    def test_the_catalogue_given_to_dkan_points_at_its_own_dictionaries_and_is_still_valid_1_1(self):
        loader, sample = tool("dkan_fed_sample"), load()
        catalogue = loader.for_dkan(sample.build("https://oac.ddev.site/sites/default/files/fed-sample")[0], "https://oac.ddev.site")
        described = [entry["describedBy"] for dataset in catalogue["dataset"] for entry in dataset.get("distribution", []) if "describedBy" in entry]
        self.assertEqual(len(described), 18)
        self.assertIn("https://oac.ddev.site/api/1/metastore/schemas/data-dictionary/items/grant-awards-2023", described)
        self.assertTrue(all("subOrganizationOf" not in dataset["publisher"] for dataset in catalogue["dataset"]))
        if HAVE:
            validator = dcatus.validators("1.1")["dataset"]
            self.assertEqual([dcatus.errors(validator, dataset) for dataset in catalogue["dataset"]], [[]] * 20)

    def test_only_a_local_site_is_loaded(self):
        loader = tool("dkan_fed_sample")
        for url in ("https://data.example.gov", "http://oac.ddev.site", "https://oac.ddev.site.example.org", "https://a.ddev.site/x"):
            with self.assertRaises(SystemExit) as refused:
                loader.main(["/nonexistent", url])
            self.assertIn("local site only", str(refused.exception))


class States(unittest.TestCase):
    def test_a_rule_is_added_inside_the_group_for_every_agent(self):
        state = tool("dkan_state")
        stock = "# c\nUser-agent: *\nDisallow: /admin/\n\nUser-agent: other\nDisallow: /\n"
        self.assertEqual(state.into_star_group(stock, ["Disallow: /api/", "Allow: /api/1$"]),
                         "# c\nUser-agent: *\nDisallow: /api/\nAllow: /api/1$\nDisallow: /admin/\n\nUser-agent: other\nDisallow: /\n")
        self.assertEqual(state.into_star_group("Sitemap: x\n", ["Disallow: /api/"]), "Sitemap: x\n\nUser-agent: *\nDisallow: /api/\n")

    def test_a_draft_s_comments_are_not_rules(self):
        state = tool("dkan_state")
        with tempfile.TemporaryDirectory() as parent:
            draft = Path(parent) / "robots-draft.txt"
            draft.write_text("# DRAFT\n#\n\nAllow: /api/1$\n# Disallow: /api/1/x/*/\nAllow: /api/1/x/\n", encoding="utf-8")
            self.assertEqual(state.rules(draft), ["Allow: /api/1$", "Allow: /api/1/x/"])


class ForCkan(unittest.TestCase):
    def test_a_site_that_loads_uploads_itself_is_refused(self):
        seed = tool("ckan_sample")
        seed.no_pusher(lambda action: {"extensions": ["datastore", "envvars"]})
        with self.assertRaises(SystemExit) as refused:
            seed.no_pusher(lambda action: {"extensions": ["datastore", "datapusher"]})
        self.assertIn("datapusher", str(refused.exception))

    def test_a_dataset_becomes_a_package_with_its_federal_fields_kept(self):
        loader, sample = tool("ckan_fed_sample"), load()
        catalogue, _, dictionaries, manifest = sample.build("https://localhost:8443/sample")
        by_id = {dataset["identifier"]: dataset for dataset in catalogue["dataset"]}
        made = loader.package(by_id["doe-grant-awards-2024"], manifest["doe-grant-awards-2024"])
        self.assertEqual((made["name"], made["owner_org"], made["license_id"], made["private"]), ("doe-grant-awards-2024", "doe", "cc-zero", False))
        self.assertEqual({extra["key"]: extra["value"] for extra in made["extras"]}["bureauCode"], "999:20")
        self.assertEqual(made["maintainer_email"], "data-oig@agency.example")
        self.assertEqual(loader.package(by_id["doe-grant-awards-2023"], manifest["doe-grant-awards-2023"])["license_id"], "")
        self.assertTrue(loader.package(by_id["doe-public-complaints-2024"], manifest["doe-public-complaints-2024"])["private"])
        for name in made["name"], *(tag["name"] for tag in made["tags"]):
            self.assertRegex(name, r"\A[A-Za-z0-9 _.-]{2,100}\Z")  # what CKAN takes for a name or a tag

    def test_a_table_s_fields_are_typed_and_described_from_its_dictionary(self):
        loader, sample = tool("ckan_fed_sample"), load()
        _, files, dictionaries, _ = sample.build()
        spec = loader.fields(dictionaries["public-complaints-2025.json"], None)
        self.assertEqual([(field["id"], field["type"]) for field in spec][-2:], [("status", "text"), ("days_to_close", "int")])
        self.assertTrue(all(field["info"]["label"] and field["info"]["notes"] for field in spec))
        self.assertEqual(loader.fields(None, [("a", "text")]), [{"id": "a", "type": "text"}])
        rows = loader.rows_of(files["public-complaints-2025.csv"], {field["id"]: field["type"] for field in spec})
        self.assertIn(None, {row["days_to_close"] for row in rows})  # an empty number is no value, not ""
        self.assertNotIn("", {row["days_to_close"] for row in rows})
        self.assertEqual({kind for dictionary in dictionaries.values() for kind in (field["type"] for field in dictionary["fields"])} - set(loader.TYPES), set())

    def test_the_open_state_removes_what_closes_the_api_and_nothing_else(self):
        state = tool("ckan_state")
        stock = "User-agent: *\nDisallow: /dataset/rate/\nDisallow: /api/\nCrawl-Delay: 10\n"
        self.assertEqual(state.opened(stock), "User-agent: *\nDisallow: /dataset/rate/\n")


class Clean(unittest.TestCase):
    def test_the_clean_sample_has_no_edge_case(self):
        catalogue, files, dictionaries, manifest = load().build("https://portal.test/f", cases=False)
        self.assertEqual((len(catalogue["dataset"]), len(files), len(dictionaries)), (19, 19, 19))
        self.assertEqual({tuple(entry["cases"]) for entry in manifest.values()}, {()})
        for dataset in catalogue["dataset"]:
            self.assertEqual((dataset["accessLevel"], "license" in dataset, len(dataset["distribution"]), "describedBy" in dataset["distribution"][0]),
                             ("public", True, 1, True), dataset["identifier"])
            self.assertGreater(dataset["modified"], "2023")
        self.assertEqual(max(entry["rows"] for entry in manifest.values()), 4000)  # the big table is a case too


class Coverage(unittest.TestCase):
    def test_the_table_says_what_no_run_passed_and_what_none_failed(self):
        coverage = tool("coverage_table")
        one = {"findings": [{"id": "a", "status": "pass"}, {"id": "b", "status": "fail"}, {"id": "c", "status": "not-tested"}]}
        two = {"findings": [{"id": "a", "status": "fail"}, {"id": "b", "status": "fail"}]}
        reached, never_passed, never_failed = coverage.table({"one": one, "two": two})
        self.assertEqual(reached["a"], {"pass": ["one"], "fail": ["two"]})
        self.assertEqual((never_passed, never_failed), (["b", "c"], ["c"]))

    def test_two_runs_of_one_directory_name_are_two_runs(self):
        coverage = tool("coverage_table")
        with tempfile.TemporaryDirectory() as parent:
            for site, status in (("dkan", "pass"), ("ckan", "fail")):
                (Path(parent) / site / "results").mkdir(parents=True)
                (Path(parent) / site / "results" / "results.json").write_text(json.dumps({"findings": [{"id": "a", "status": status}]}))
            with contextlib.redirect_stdout(io.StringIO()) as said:
                coverage.main([f"{parent}/dkan/results", f"{parent}/ckan/results"])
        self.assertIn("2 runs, 1 checks.\nNever passed: none\nNever failed: none", said.getvalue())
