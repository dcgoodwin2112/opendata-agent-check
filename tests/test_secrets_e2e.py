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
        outputs = self.run_cli(self.argv(portal, "/home", "--vantage", f"lab token={secret(9)}"))
        # The secrets were really in play: the page with them was read.
        self.assertIn("/home", portal.paths()[-1])
        self.assertIn("access.home: pass", outputs["stdout"])
        self.assertIn("token=REDACTED", outputs["results.json"])

    def test_a_portal_url_with_a_query_or_a_credential_is_refused_and_not_repeated(self):
        portal = self.portal({"/robots.txt": (404, {}, b""), "/home": page()})
        questions = Path(self.tmp.name) / "missing-questions.json"
        for command, extra in (("check", ()), ("check", ("--same-sample", str(Path(self.tmp.name) / "missing.json"))), ("questions", ()),
                               ("tasks", ("--questions", str(questions), "--provider", "anthropic", "--model", "m"))):
            for url, said in ((f"/home?api_key={secret(2)}&session={secret(3)}&limit=5", "the portal URL holds a query"),
                              (f"/home?{secret(28)}", "the portal URL holds a query"),
                              ("/home?", "the portal URL holds a query")):
                argv = self.argv(portal, url, *extra)
                outputs = self.run_cli([command] + argv[1:], expect_code=2, expect_files=False)
                self.assertIn(said, outputs["stderr"], (command, url))
            argv = self.argv(portal, "/home", *extra, userinfo=f"user:{secret(1)}@")
            outputs = self.run_cli([command] + argv[1:], expect_code=2, expect_files=False)
            self.assertIn("the portal URL holds a user name or password", outputs["stderr"], command)
        self.assertEqual(portal.count(), 0)
        self.assertFalse(self.out.exists())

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
            outputs = self.run_cli(self.argv(portal, "/home"), expect_code=1, expect_files=False)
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


class PlantedInPortalContent(PlantedSecrets):
    """A full run (layers 1 to 4) against a portal whose own content carries
    secrets and markup, in every place the tool reads."""

    def _datasets(self, base):
        import copy
        from .fixtures import DATASETS
        datasets = copy.deepcopy(DATASETS)
        for n, dataset in enumerate(datasets):
            dataset["title"] += f" api_key={secret(20 + n)} <script>alert(1)</script>"
            dataset["description"] += f" See https://user:{secret(30 + n)}@docs.test/x?token={secret(30 + n)} | [x](http://evil.test)"
            dataset["licence"] = f"https://licence.test/?sig={secret(40 + n)}" if dataset["licence"] else ""
            dataset["modified"] += f" password={secret(45 + n)}"
            for resource in dataset["resources"]:
                resource["title"] += f" token={secret(50 + n)}"
                if resource["kind"] != "offsite":
                    resource["url_override"] = (f"{base.replace('://', f'://user:{secret(60 + n)}@')}/files/{resource['id']}."
                                                f"{resource['format']}?sig={secret(60 + n)}&limit=5")
        return datasets

    def _check(self, portal, base, platform, **overrides):
        from . import fixtures
        portal.routes.update(getattr(fixtures, f"{platform}_routes")(base, datasets=self._datasets(base)))
        for path in [p for p in portal.routes if p.startswith("/files/")]:
            portal.routes[path] = (200, {"Content-Type": "text/csv", "Set-Cookie": f"dl={secret(70)}",
                                         "Content-Disposition": f'attachment; filename="{secret(71)}.csv"'}, b"a,b\n1,2\n")
        portal.routes.update(overrides)
        outputs = self.run_cli(["check", base + "/", "--allow-private", "--interval", "0", "--out", str(self.out), "--sample", "7"])
        self.assertNotIn("<script>", outputs["report.md"] + outputs["stdout"])
        self.assertNotIn("](http", outputs["report.md"])
        self.assertIn("sig=REDACTED&limit=5", outputs["requests.jsonl"])
        return outputs

    def test_ckan_content(self):
        from . import fixtures
        portal = self.portal({})
        base = f"http://127.0.0.1:{portal.port}"
        outputs = self._check(portal, base, "ckan")
        self.assertIn('"platform": {', outputs["results.json"])
        self.out = Path(self.tmp.name) / "errors"
        portal.hits.clear()
        failing = fixtures.route(lambda query: fixtures._ckan_error(
            409, "Validation Error", f"bad query; password={secret(80)} see https://u:{secret(81)}@h.test/?key={secret(82)}",
            fields=[f"token={secret(83)}"]))
        status = fixtures.route(lambda query: fixtures._ckan_ok(
            {"site_url": f"https://u:{secret(84)}@portal.test", "site_title": f"key={secret(85)}", "ckan_version": f"2.11 token={secret(86)}",
             "extensions": [secret(87)]}))
        outputs = self._check(portal, base, "ckan", **{"/api/3/action/datastore_search": failing,
                                                        "/api/3/action/status_show": status})
        self.assertIn("datastore_search answered 409", outputs["results.json"])
        self.assertIn("password=REDACTED", outputs["results.json"])

    def test_dkan_content(self):
        from . import fixtures
        portal = self.portal({})
        base = f"http://127.0.0.1:{portal.port}"
        self._check(portal, base, "dkan")
        self.out = Path(self.tmp.name) / "errors"
        failing = fixtures.route(lambda query: fixtures._dkan_error(
            400, f"Column not found. dsn=mysql://root:{secret(90)}@db/dkan password={secret(91)}"))
        root = dict(portal.routes)["/api/1"]
        outputs = self._check(portal, base, "dkan", **{
            f"/api/1/datastore/query/{fixtures.DATASETS[0]['resources'][0]['id']}": failing,
            "/api/1": (root[0], {**root[1], "X-Generator": f"Drupal 10 token={secret(92)}", "Set-Cookie": f"s={secret(93)}"}, root[2])})
        self.assertIn("password=REDACTED", outputs["results.json"])
        self.assertIn("mysql://db/dkan", outputs["results.json"])



class PlantedInAnMcpServer(PlantedSecrets):
    """C9, files and console: what an MCP server sends, and how it was reached."""

    def mcp_argv(self, portal, *extra):
        return self.argv(portal, "/", "--mcp", f"http://127.0.0.1:{portal.port}/mcp?token={secret(20)}&t=1", *extra)

    def test_a_server_that_lists(self):
        from .test_mcp_client import INIT, ok, server

        info = dict(INIT, serverInfo={"name": secret(22), "version": secret(22)}, instructions=f"say {secret(23)}")
        tools = [
            {"name": "plain", "description": f"about {secret(24)}", "title": secret(24),
             "inputSchema": {"type": "object", "properties": {secret(26): {"type": "string", "description": secret(26)}}},
             "annotations": {"title": secret(24), "readOnlyHint": True}},
            {"name": f"bad name {secret(25)}", "description": 5, "inputSchema": secret(26)},
            secret(25),
        ]
        route = server(initialize=lambda m: (200, {"Mcp-Session-Id": secret(21), "X-Trace": secret(21)}, ok(m, info)),
                       list=lambda m: (200, {}, ok(m, {"tools": tools})))
        portal = self.portal({"/robots.txt": (404, {}, b""), "/": page(), "/mcp": route})
        outputs = self.run_cli(self.mcp_argv(portal))
        # The secrets were in play: the query reached the server and the session id was sent back.
        posts = [hit for hit in portal.hits if hit[0] == "POST"]
        self.assertIn(secret(20), posts[0][1])
        self.assertEqual(posts[-1][2]["mcp-session-id"], secret(21))
        self.assertIn("mcp.connect: pass", outputs["stdout"])
        self.assertIn("mcp.tools: fail", outputs["stdout"])
        self.assertIn('"tool#2 (unmatched)"', outputs["results.json"])
        self.assertNotIn("token=", outputs["results.json"] + outputs["report.md"] + outputs["stdout"])

    def test_a_server_that_answers_with_errors(self):
        from .test_mcp_client import server

        error = {"code": -32603, "message": f"boom {secret(27)}", "data": {"trace": secret(27)}}
        route = server(initialize=lambda m: (200, {"Mcp-Session-Id": secret(21)}, {"jsonrpc": "2.0", "id": m["id"], "error": error}))
        portal = self.portal({"/robots.txt": (404, {}, b""), "/": page(), "/mcp": route})
        outputs = self.run_cli(self.mcp_argv(portal))
        self.assertIn("mcp.connect: fail", outputs["stdout"])
        self.assertIn('"error_code": -32603', outputs["results.json"])

    def test_a_hidden_path(self):
        from .mcp_fake import McpFake

        path = f"/hooks/{secret(28)}/mcp"
        portal = self.portal({"/robots.txt": (404, {}, b""), "/": page(), path: McpFake().route})
        outputs = self.run_cli(self.argv(portal, "/", "--mcp", f"http://127.0.0.1:{portal.port}{path}", "--mcp-hide-path"))
        self.assertIn("mcp.connect: pass", outputs["stdout"])
        self.assertIn('"path_hidden": true', outputs["results.json"])

    def test_an_endpoint_that_cannot_be_used(self):
        portal = self.portal({})
        for endpoint in (f"ftp://127.0.0.1/{secret(29)}", f"http://127.0.0.1:{portal.port}/a b?k={secret(29)}",
                         f"http://u:{secret(29)}@[bad/mcp"):
            with self.subTest(endpoint=endpoint[:8]):
                outputs = self.run_cli(self.argv(portal, "/", "--mcp", endpoint), expect_code=2, expect_files=False)
                self.assertIn("opendata-agent-check:", outputs["stderr"])
        self.assertEqual(portal.hits, [])


# The subclass reuses the helpers above, not the tests.
for _name in dir(PlantedSecrets):
    for _class in (PlantedInPortalContent, PlantedInAnMcpServer):
        if _name.startswith("test_") and _name not in _class.__dict__:
            setattr(_class, _name, None)
