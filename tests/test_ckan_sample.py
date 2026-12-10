"""tools/ckan_sample.py: the sample catalogue for the local CKAN is what it says, before any portal is asked."""

import csv
import io
import random
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import ckan_sample
    finally:
        sys.path.pop(0)
    return ckan_sample


class Sample(unittest.TestCase):
    def test_every_table_has_the_columns_it_declares(self):
        sample = load()
        names = [entry[0] for entry in sample.DATASETS]
        self.assertEqual(len(set(names)), len(names))
        rng = random.Random(1)
        for name, title, notes, licence, tags, file_title, make, columns, described, readme in sample.DATASETS:
            self.assertRegex(name, r"\A[a-z0-9_-]{2,100}\Z")
            self.assertTrue(title and notes and tags, name)
            ids = [column["id"] for column in columns]
            rows = make(rng)
            self.assertGreaterEqual(len(rows), 40, name)  # enough to page through
            self.assertGreaterEqual(len(ids), 2, name)
            self.assertTrue(all(list(row) == ids for row in rows), name)
            self.assertTrue(all(re.fullmatch(r"[a-z][a-z0-9_]*", column) for column in ids), name)
            if described:
                self.assertTrue(all(column["info"]["label"] and column["info"]["notes"] for column in columns), name)
            read = list(csv.DictReader(io.StringIO(sample.csv_bytes(columns, rows).decode())))
            self.assertEqual((len(read), list(read[0])), (len(rows), ids), name)
        self.assertEqual(sum(1 for entry in sample.DATASETS if not entry[8]), 2)  # two tables without a dictionary

    def test_the_rows_are_the_same_every_time(self):
        sample = load()
        made = [[entry[6](random.Random("seed")) for entry in sample.DATASETS] for _ in range(2)]
        self.assertEqual(made[0], made[1])

    def test_an_empty_cell_is_written_empty(self):
        sample = load()
        columns = [{"id": "a"}, {"id": "b"}]
        self.assertEqual(sample.csv_bytes(columns, [{"a": 1, "b": None}, {"a": "x,y", "b": False}]), b'a,b\n1,\n"x,y",False\n')

    def test_nothing_is_asked_without_its_arguments(self):
        with self.assertRaises(SystemExit):
            load().main([])


if __name__ == "__main__":
    unittest.main()
