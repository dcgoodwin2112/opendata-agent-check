"""Acceptance A7: planted secrets appear in no output.

Every secret starts with MARKER, so one search covers them all. Each is planted
where the redaction policy claims to handle it: URL userinfo and query, response
headers, a response body, a portal error, an exception, and CLI arguments.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import cli
from opendata_agent_check.fetcher import Fetcher
from opendata_agent_check.results import Results

from .support import Portal, page

MARKER = "oacsecret"


def secret(n):
    return f"{MARKER}{n}Zx9Qv7Lp2"


class PlantedSecrets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "out"

    def portal(self, routes):
        portal = Portal(tls=False, routes=routes)
        self.addCleanup(portal.close)
        return portal

    def run_cli(self, argv, expect_code=0, expect_files=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv)
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, expect_code, err.getvalue())
        outputs = {"stdout": out.getvalue(), "stderr": err.getvalue()}
        names = sorted(path.name for path in self.out.iterdir()) if self.out.exists() else []
        self.assertEqual(names, ["report.md", "requests.jsonl", "results.json"] if expect_files else [])
        for name in names:
            outputs[name] = (self.out / name).read_text()
        for name, text in outputs.items():
            self.assertNotIn(MARKER, text, f"a planted secret reached {name}")
        return outputs

    def argv(self, portal, path_and_query, *extra, userinfo=""):
        return ["check", f"http://{userinfo}127.0.0.1:{portal.port}{path_and_query}", "--allow-private",
                "--interval", "0", "--out", str(self.out), *extra]

    def test_url_headers_body_and_arguments(self):
        noisy = {
            "Set-Cookie": f"sid={secret(4)}; Path=/",
            "X-Debug-Token": secret(5),
            "Server": secret(6),
            "Content-Type": f"text/html; boundary={secret(7)}",
        }
        body = f"<title>{secret(8)}</title><a href='/dl?code={secret(8)}'>x</a> api_key={secret(8)}".encode()
        portal = self.portal({"/robots.txt": (404, noisy, b""), "/home": (200, noisy, body)})
        outputs = self.run_cli(self.argv(
            portal, f"/home?api_key={secret(2)}&session={secret(3)}&limit=5",
            "--vantage", f"lab token={secret(9)}", userinfo=f"user:{secret(1)}@"))
        # The secrets were really in play: the portal received the query as given.
        self.assertIn(secret(2), portal.paths()[-1])
        self.assertIn("api_key=REDACTED&session=REDACTED&limit=5", outputs["requests.jsonl"])
        self.assertIn("api_key=REDACTED", outputs["results.json"])
        self.assertIn("access.home: pass", outputs["stdout"])

    def test_redirect_chain(self):
        portal = self.portal({"/robots.txt": (404, {}, b"")})
        portal.routes["/home"] = (302, {"Location": f"http://u:{secret(10)}@127.0.0.1:{portal.port}/next?sig={secret(11)}"}, b"")
        portal.routes["/next"] = (302, {"Location": f"https://elsewhere.test/cb?code={secret(12)}#{secret(12)}"}, b"")
        outputs = self.run_cli(self.argv(portal, "/home"))
        self.assertIn(secret(11), portal.paths()[-1])
        self.assertIn("https://elsewhere.test/cb?code=REDACTED", outputs["requests.jsonl"])
        self.assertIn("access.home: not-tested (off-origin)", outputs["stdout"])

    def test_refusal_with_malformed_retry_after_and_a_portal_error(self):
        error = f'{{"error": "denied for key {secret(14)}", "api_key": "{secret(14)}"}}'.encode()
        portal = self.portal({"/robots.txt": (404, {}, b""),
                              "/home": (429, {"Retry-After": f"soon {secret(13)}", "Content-Type": "application/json"}, error)})
        outputs = self.run_cli(self.argv(portal, "/home"))
        self.assertIn('"retry-after": "malformed"', outputs["requests.jsonl"])
        self.assertIn("access.home: refused", outputs["stdout"])

    def test_repeated_location_and_server_error(self):
        def two_locations(handler):
            handler.send_response(302)
            handler.send_header("Location", "/a")
            handler.send_header("Location", f"http://u:{secret(15)}@127.0.0.1/b?t={secret(15)}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        portal = self.portal({"/robots.txt": (500, {"X-Error": secret(16)}, f"trace token={secret(16)}".encode()),
                              "/home": two_locations})
        self.run_cli(self.argv(portal, "/home"))
        self.out = Path(self.tmp.name) / "second"
        portal.routes["/robots.txt"] = (404, {}, b"")
        self.run_cli(self.argv(portal, "/home"))

    def test_exception_text_from_a_library(self):
        portal = self.portal({"/robots.txt": (404, {}, b""), "/home": page()})
        failure = OSError(f"transport failed: Authorization: Bearer {secret(17)} at https://sdk.example/?token={secret(18)}")
        with mock.patch.object(Fetcher, "_read_body", side_effect=failure):
            outputs = self.run_cli(self.argv(portal, "/home"))
        self.assertIn("transport failed", outputs["requests.jsonl"])
        self.assertIn("REDACTED", outputs["results.json"])

    def test_error_path_prints_nothing_secret_and_writes_nothing(self):
        portal = self.portal({"/robots.txt": (404, {}, b""), "/home": page()})
        failure = RuntimeError(f"could not write: password={secret(19)} https://u:{secret(20)}@e.org/")
        with mock.patch.object(Results, "write", side_effect=failure):
            outputs = self.run_cli(self.argv(portal, f"/home?token={secret(21)}"), expect_code=1, expect_files=False)
        self.assertIn("password=REDACTED", outputs["stderr"])

    def test_usage_errors(self):
        portal = self.portal({})
        for argv in (
            self.argv(portal, f"/home?token={secret(22)}", f"--bogus={secret(23)}"),
            self.argv(portal, "/home", "--max-requests", secret(24)),
            ["check", f"https://exa mple.org/?token={secret(25)}", "--out", str(self.out)],
            ["check", f"https://user:{secret(26)}@127.1/", "--out", str(self.out)],
            self.argv(portal, "/home", "--allow-origin", f"https://e.org/?k={secret(27)}"),
        ):
            self.run_cli(argv, expect_code=2, expect_files=False)
        self.assertEqual(portal.count(), 0)


if __name__ == "__main__":
    unittest.main()
