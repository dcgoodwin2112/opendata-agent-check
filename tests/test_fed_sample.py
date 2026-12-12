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
            self.assertEqual(first["downloadURL"], f"https://portal.test/f/{entry['csv']}")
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
        served = {f"https://portal.test/f/{name}" for name in self.files}
        links = lambda dataset: [entry["downloadURL"] for entry in dataset.get("distribution", [])]
        self.assertGreater(self.manifest[by_case["big-table"][0]]["rows"], 32000)
        self.assertEqual([link for link in links(one["dead-link"]) if link not in served], ["https://portal.test/f/program-spending-2023-withdrawn.csv"])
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
