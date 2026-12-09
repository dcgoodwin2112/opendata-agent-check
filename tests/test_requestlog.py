import json
import tempfile
import unittest
from pathlib import Path

from opendata_agent_check import USER_AGENT
from opendata_agent_check.redact import Redactor
from opendata_agent_check.requestlog import RequestLog

SECRET = "s3cr3t-Zx9Qv7Lp2"


class Log(unittest.TestCase):
    def test_every_field_is_redacted_at_the_log(self):
        log = RequestLog(Redactor())
        seq = log.record(
            purpose="home", method="GET", url=f"https://u:{SECRET}@e.org/a?token={SECRET}", origin="https://e.org",
            sent=True, outcome="error", status=500, size=3, elapsed_ms=4, address="93.184.216.34",
            headers={"Set-Cookie": f"sid={SECRET}", "Retry-After": SECRET, "Content-Type": "text/html"},
            detail=f"upstream said Authorization: Bearer {SECRET}",
        )
        self.assertEqual(seq, 1)
        entry = log.entries[0]
        self.assertNotIn(SECRET, json.dumps(entry))
        self.assertEqual(entry["client"], USER_AGENT)
        self.assertEqual(entry["headers"], {"content-type": "text/html", "retry-after": "malformed"})
        self.assertEqual(entry["detail"], "upstream said Authorization=REDACTED")
        self.assertRegex(entry["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")

    def test_write_is_one_json_object_per_line(self):
        log = RequestLog(Redactor())
        for n in range(3):
            log.record(purpose="p", method="GET", url=f"https://e.org/{n}", origin="https://e.org", sent=False, outcome="budget")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "requests.jsonl"
            log.write(path)
            lines = path.read_text().splitlines()
        self.assertEqual([json.loads(line)["seq"] for line in lines], [1, 2, 3])


    def test_a_mark_is_two_fixed_fields_and_comes_off(self):
        log = RequestLog(Redactor())
        record = lambda: log.entries[log.record(purpose="p", method="GET", url="https://e.org/", origin="https://e.org",
                                                sent=True, outcome="response") - 1]
        plain = record()
        self.assertFalse({"condition", "trial"} & set(plain))
        log.mark("fetch-guided", 3)
        self.assertEqual((record()["condition"], record()["trial"]), ("fetch-guided", 3))
        log.mark()
        self.assertEqual(sorted(record()), sorted(plain))
        for condition, trial in (("fetch\nGET /", 1), (SECRET, 1), ("fetch", 0), ("fetch", "1"), ("fetch", True), ("fetch", None)):
            with self.assertRaises(ValueError):
                log.mark(condition, trial)
        self.assertFalse({"condition", "trial"} & set(record()))  # a mark that was refused is not left on


if __name__ == "__main__":
    unittest.main()
