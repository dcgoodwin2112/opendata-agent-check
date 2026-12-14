"""Stage 9b: the `tasks` command. Arguments first, then the portal, then the bounds, then a model."""

import copy
import json
import math
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import compare
from opendata_agent_check.results import load_schema, validate
from opendata_agent_check.tasks import commands, exposure, record, runner

from . import fixtures
from .fixtures import _uuid
from .mcp_fake import McpFake
from .provider_fake import Provider, anthropic_reply, openai_reply
from .support import Portal
from .task_fixtures import TASK_DATASETS
from .test_cli import run
from .test_mcp_profiles import ckan_tools, dkan_tools

MARKER = "oacsecret"
KEY = f"sk-{MARKER}-Zx9Qv7Lp2Kd8Wm4"
STATIONS = _uuid(1101)
FILES = ["report.md", "requests.jsonl", "results.json"]
SCRIPT = {"format": "opendata-agent-check/model-script/1", "default": [{"answer": "7"}]}
HAND = {"template": "hand", "text": "What is the code?", "kind": "string", "answer": "blue"}


class UnderAPath(unittest.TestCase):
    """`tasks` for a target with a path and a server whose every tool takes the portal's address (the shipped CKAN profile)."""

    def test_mcp_is_unavailable_and_no_model_is_asked_for_it(self):
        case = Command("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        portal = Portal(tls=False, routes={})
        self.addCleanup(portal.close)
        base = f"http://127.0.0.1:{portal.port}"
        portal.routes.update(fixtures.under("/data", fixtures.ckan_routes, base, datasets=TASK_DATASETS))
        fake = McpFake(tools=ckan_tools(datasets=TASK_DATASETS), session=True)
        portal.routes["/mcp"] = fake.route
        where = str(case.dir / "q")
        self.assertEqual(run(["questions", base + "/data/", "--allow-private", "--interval", "0", "--out", where])[::2], (0, ""))
        with mock.patch.dict(os.environ, {"OAC_TASK_KEY": KEY}):
            code, stdout, stderr = run(["tasks", base + "/data/", "--allow-private", "--interval", "0", "--out", str(case.out),
                                        "--questions", str(Path(where, "questions.json")), "--provider", "scripted", "--model", case.script(),
                                        "--mcp", base + "/mcp", "--profile", "ckan-mcp-server"])
        self.assertEqual(stderr, "")
        self.assertIn("mcp: unavailable (portal-under-path)", stdout)
        document = case.document()  # valid against the schema
        tasks = document["tasks"]
        self.assertEqual(tasks["conditions"]["mcp"], {"available": False, "reason": "portal-under-path", "closed": None})
        self.assertEqual(([t for t in tasks["trials"] if t["condition"] == "mcp"], [s for s in tasks["skipped"] if s["condition"] == "mcp"]), ([], []))
        self.assertEqual({t["condition"] for t in tasks["trials"]}, {"alone", "fetch", "fetch-guided"})
        # The session opened to read the server's list was closed, and no tool was called.
        self.assertEqual(([m.get("method") for m in fake.received if m.get("method") == "tools/call"], len(fake.deleted)), ([], 1))
        self.assertEqual((document["run"]["complete"], document["mcp"]["teardown"]), (False, "ended"))
        self.assertIn("| mcp | unavailable (portal-under-path) |", (case.out / "report.md").read_text())


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "out"

    def start(self, platform="dkan", mcp_path="/mcp", routes=None, datasets=TASK_DATASETS, **switches):
        self.platform = platform
        self.portal = Portal(tls=False, routes={})
        self.addCleanup(self.portal.close)
        self.base = f"http://127.0.0.1:{self.portal.port}"
        self.portal.routes.update(getattr(fixtures, f"{platform}_routes")(self.base, datasets=datasets) if platform else {
            "/robots.txt": (404, {}, b""), "/": (200, {"Content-Type": "text/html"}, b"<html></html>")})
        self.fake = McpFake(tools=(ckan_tools if platform == "ckan" else dkan_tools)(datasets=datasets), **switches)
        self.portal.routes[mcp_path] = self.fake.route
        self.portal.routes.update(routes or {})
        self.mcp = ["--mcp", self.base + mcp_path, "--profile", "ckan-mcp-server" if platform == "ckan" else "dkan_mcp_server"]
        return self

    def questions(self, hand=(), generated=True, origin=None, platform=None, base_path=None):
        """A questions file: the command's own for this portal, and hand-written ones added."""
        made = []
        if generated:
            where = str(self.dir / f"q{len(list(self.dir.iterdir()))}")
            code, _, err = run(["questions", self.base + "/", "--allow-private", "--interval", "0", "--out", where])
            self.assertEqual((code, err), (0, ""))
            made = json.loads(Path(where, "questions.json").read_text())["questions"]
        document = {"format": "opendata-agent-check/questions/1",
                    "portal": {"origin": origin or self.base, "platform": platform or self.platform or "dkan",
                               **({} if base_path is None else {"base_path": base_path})},
                    "questions": made + [dict(HAND, **extra) for extra in hand]}
        path = self.dir / f"questions{len(list(self.dir.iterdir()))}.json"
        path.write_text(json.dumps(document))
        return str(path)

    def script(self, document=SCRIPT):
        path = self.dir / f"script{len(list(self.dir.iterdir()))}.json"
        path.write_text(json.dumps(document))
        return str(path)

    def provider(self, script, kind="anthropic"):
        self.model = Provider(script, tls=False)
        self.addCleanup(self.model.close)
        return ["--provider", kind, "--model", "test-model", "--base-url", f"http://127.0.0.1:{self.model.port}/v1",
                "--model-local", "--model-key-env", "OAC_TASK_KEY"]

    def tasks(self, *extra, questions=None, env=None, out=None):
        argv = ["tasks", self.base + "/", "--allow-private", "--interval", "0", "--out", str(out or self.out),
                "--questions", questions or self.questions(), *extra]
        with mock.patch.dict(os.environ, {"OAC_TASK_KEY": KEY, **(env or {})}):
            code, stdout, stderr = run(argv)
        self.stdout, self.stderr = stdout, stderr
        return code

    def written(self, out=None):
        out = Path(out or self.out)
        return {path.name: path.read_text() for path in out.iterdir()} if out.exists() else {}

    def document(self):
        document = json.loads((self.out / "results.json").read_text())
        self.assertEqual(validate(document, load_schema()), [])
        return document


class Arguments(Command):
    def test_a_usage_error_asks_nothing_of_anyone(self):
        self.start()
        good = self.questions()
        first_id = json.loads(Path(good).read_text())["questions"][0]["id"]
        hits = len(self.portal.hits)
        model = self.provider([anthropic_reply("ANSWER: 7")])
        scripted = ["--provider", "scripted", "--model", self.script()]
        another = self.questions(generated=False, hand=[{}], origin="http://127.0.0.1:1")
        other_platform = self.questions(generated=False, hand=[{}], platform="ckan")
        many = self.questions(generated=False, hand=[{"text": f"What is code {n}?"} for n in range(51)])
        not_questions = self.script({"format": "something else", "questions": []})
        held = self.dir / "held"
        held.mkdir()
        (held / "report.md").write_text("an earlier run's")
        tool = self.dir / "server"
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
        cases = [
            (model + ["--conditions", "alone,alone"], "--conditions is a comma-separated list"),
            (model + ["--conditions", "alone,other"], "--conditions is a comma-separated list"),
            (model + ["--conditions", ""], "--conditions is a comma-separated list"),
            (model + ["--mcp-max-calls", "0"], "--mcp-max-calls must be between 1 and 1000"),
            (model + ["--mcp-max-calls", "1001"], "--mcp-max-calls must be between 1 and 1000"),
            (model + ["--mcp-max-requests", "0"], "--mcp-max-requests must be between 1 and 1200"),
            (model + ["--mcp-max-requests", "1201"], "--mcp-max-requests must be between 1 and 1200"),
            (model + self.mcp + ["--mcp-max-calls", "161"], "--mcp-max-calls must not be more than --mcp-max-requests"),
            (model + self.mcp + ["--mcp-max-requests", "119"], "--mcp-max-calls must not be more than --mcp-max-requests"),
            (model + ["--trials", "0"], "--trials must be between 1 and 10"),
            (model + ["--trials", "11"], "--trials must be between 1 and 10"),
            (model + ["--max-tokens", "9999"], "--max-tokens must be between 10000 and"),
            (model + ["--reply-tokens", "255"], "--reply-tokens must be between 256 and 16384"),
            (model + ["--reply-tokens", "16385"], "--reply-tokens must be between 256 and 16384"),
            (model + ["--reply-tokens", "8000", "--max-tokens", "13903"], "--max-tokens must be at least 13904 with --reply-tokens 8000"),
            (["--provider", "scripted", "--model", self.script(dict(SCRIPT, trials={"q0000000000000000": {"alone": [{"answer": "1"}]}}))],
             "--model: the script has steps for a question the questions file does not hold"),
            (["--provider", "scripted", "--model", self.script(dict(SCRIPT, trials={first_id: {"fecth": [{"answer": "1"}]}}))],
             "--model: the script has steps for a condition that is not one of alone, fetch, fetch-guided, mcp"),
            (model + ["--max-seconds", "0"], "--max-seconds must be between"),
            (model + ["--max-seconds", "nan"], "--max-seconds must be between"),
            (model + ["--max-requests", "0"], "--max-requests must be between"),
            (model + ["--price-in", "3"], "--price-in and --price-out are given together"),
            (model + ["--price-in", "3", "--price-out", "-1"], "--price-in and --price-out are given together"),
            (model + ["--price-in", "inf", "--price-out", "1"], "--price-in and --price-out are given together"),
            (["--provider", "other", "--model", "m"], "--provider is one of anthropic, openai, scripted"),
            (scripted + ["--base-url", "http://127.0.0.1:1"], "a scripted model takes no"),
            (scripted + ["--judge-model", "j"], "a scripted model takes no"),
            (scripted + ["--model-key-env", "OAC_TASK_KEY"], "a scripted model takes no"),
            (["--provider", "anthropic", "--model", "m", "--model-key-env", "OAC_NOT_SET"], "the environment variable for the model key is not set"),
            (["--provider", "scripted", "--model", str(self.dir / "absent.json")], "--model: the file could not be read"),
            (["--provider", "scripted", "--model", good], "--model: not a model script"),
            (scripted + ["--mcp-hide-path"], "--mcp-hide-path needs --mcp"),
            (scripted + ["--mcp", self.base + "/mcp", "--mcp-command", "true"], "--mcp and --mcp-command exclude each other"),
            (scripted + ["--mcp-arg", "x"], "--mcp-arg and --mcp-env need --mcp-command"),
            (scripted + ["--profile", "dkan_mcp_server"], "--profile needs --mcp or --mcp-command"),
            (scripted + ["--platform", "ckan"], "--questions: the file was made for another portal or platform"),
            (scripted + ["--out", str(held)], "the output directory already holds results"),
            # The key to the model, in what a program started as an MCP server would be given: by another name,
            # and by a variable every program gets.
            (model + ["--mcp-command", str(tool), "--mcp-env", "OAC_ALIAS"], "the program's environment would hold the model key"),
            (model + ["--mcp-command", str(tool), "--mcp-env", "OAC_TASK_KEY"], "the program's environment would hold the model key"),
            (model + ["--mcp-command", str(tool), "--mcp-arg", KEY], "the program's arguments would hold the model key"),
            (model + ["--mcp-command", str(tool), f"--mcp-arg=--token={KEY}"], "the program's arguments would hold the model key"),
        ]
        unsound = self.questions(generated=False, hand=[{}, {"kind": "no such kind"}])
        files = [("--questions", str(self.dir / "absent"), "--questions: the file could not be read"),
                 ("--questions", unsound, "--questions: "),
                 ("--questions", not_questions, "--questions: not a questions file"),
                 ("--questions", another, "--questions: the file was made for another portal or platform"),
                 ("--questions", other_platform, None), ("--questions", many, "is more than 2000 trials"),
                 ("--questions", self.questions(generated=False, hand=[{}], platform="plone"), "the file names no platform this tool knows")]
        nameless = json.loads(Path(files[-1][1]).read_text())
        del nameless["portal"]["platform"]
        files.append(("--questions", self.script(nameless), "the file names no platform this tool knows"))
        for extra, message in cases:
            with self.subTest(extra[-2:]):
                code = self.tasks(*extra, questions=good, env={"OAC_ALIAS": KEY})
                self.assertEqual((code, self.stdout), (2, ""), self.stderr)
                self.assertIn(message, self.stderr)
                self.assertNotIn(MARKER, self.stderr)
        self.tasks(*model, "--mcp-command", str(tool), questions=good, env={"LANG": f"x{KEY}x"})
        self.assertIn("the program's environment would hold the model key", self.stderr)
        for flag, path, message in files[:4] + files[5:]:
            with self.subTest(message):
                code = self.tasks(*scripted, "--trials", "10", "--conditions", "alone,fetch,fetch-guided,mcp", questions=path)
                self.assertEqual((code, self.stdout), (2, ""))
                self.assertIn(message, self.stderr)
        self.assertEqual((len(self.portal.hits), self.model.requests, self.fake.received), (hits, [], []))
        self.assertEqual(self.written(), {})
        self.assertEqual(self.written(held), {"report.md": "an earlier run's"})
        self.assertFalse(self.out.exists())
        # The boundary: 50 questions, four conditions, ten attempts is the most a run schedules.
        fits = self.questions(generated=False, hand=[{"text": f"What is code {n}?"} for n in range(50)])
        self.assertEqual(self.tasks(*scripted, "--trials", "10", "--max-tokens", "10000", "--conditions", "alone,fetch,fetch-guided,mcp", questions=fits), 0,
                         self.stderr)
        self.assertIn(f"Up to {runner.MAX_TRIALS} trials", self.stdout)

    def test_a_server_that_refused_and_a_profile_with_words_of_its_own(self):
        from opendata_agent_check.mcpbroker import shipped

        token = "PathTokenZq81Wm4Kd8"
        self.start(routes={f"/hooks/{token}/mcp": (401, {"Content-Type": "text/plain"}, b"no")})
        profile = json.loads(shipped("dkan_mcp_server"))
        profile["version"] = "2026.12.09-build.0123456789abcdef0123456789abcdef"  # longer than a version is cut to
        profile["name"] = token  # a name that is also this run's secret
        path = self.dir / "profile.json"
        path.write_text(json.dumps(profile))
        code = self.tasks("--provider", "scripted", "--model", self.script(), "--mcp", f"{self.base}/hooks/{token}/mcp",
                          "--mcp-hide-path", "--profile", str(path), "--conditions", "alone,mcp")
        self.assertEqual((code, self.stderr), (0, ""))
        document = self.document()
        # The server was asked and said no: that is in the record, though no session was ever opened.
        self.assertEqual(document["tasks"]["conditions"]["mcp"], {"available": False, "reason": "portal-refused", "closed": None})
        self.assertEqual((document["mcp"]["mode"], document["mcp"]["endpoint"]["path"], document["mcp"]["tools"]["reason"]),
                         ("tasks", None, "not-listed"))
        self.assertNotIn(token, json.dumps(self.written()) + self.stdout)
        self.assertTrue(document["mcp"]["transport"]["requests"] >= 1)
        # A word of the profile was withheld, so its digest is too: it is over the whole file, that word included.
        self.assertFalse(document["run"]["complete"])  # an origin stopped, and a condition asked for did not run
        withheld = {"name": "other", "version": profile["version"], "sha256": None}
        self.assertEqual({k: document["mcp"]["profile"][k] for k in withheld}, withheld)
        self.assertEqual(document["tasks"]["profile"], withheld)

    def test_a_profile_word_that_is_a_short_piece_of_a_hidden_address_and_one_that_is_the_word_other(self):
        from opendata_agent_check.mcpbroker import shipped

        for name, written, digest in (("zq81", "other", False), ("other", "other", True), (KEY, "other", None)):
            with self.subTest(name):
                self.start(mcp_path="/hooks/zq81/mcp")
                profile = json.loads(shipped("dkan_mcp_server"))
                profile["name"] = name
                path = self.dir / f"profile-{digest}.json"
                path.write_text(json.dumps(profile))
                out = self.dir / f"out-{digest}"
                model = (self.provider([anthropic_reply("ANSWER: blue")]) if name == KEY  # a run that holds a key
                         else ["--provider", "scripted", "--model", self.script()])
                code = self.tasks(*model, "--mcp", f"{self.base}/hooks/zq81/mcp",
                                  "--mcp-hide-path", "--profile", str(path), "--conditions", "mcp", out=out,
                                  questions=self.questions(generated=False, hand=[{}]))
                self.assertEqual((code, self.stderr), (0, ""))
                document = json.loads((out / "results.json").read_text())
                for record_ in (document["tasks"]["profile"], document["mcp"]["profile"]):
                    self.assertEqual((record_["name"], record_["sha256"] is not None), (written, bool(digest)))
                self.assertNotIn(MARKER, json.dumps(self.written(out)) + self.stdout)
                blob = json.dumps(self.written(out)) + self.stdout
                at = blob.find("zq81")
                self.assertEqual(at, -1, blob[max(0, at - 200):at + 60])

    def test_the_runs_time_starts_before_the_portal_is_asked(self):
        self.start(routes={"/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nCrawl-delay: 5\n")})
        questions = self.questions(generated=False, hand=[{}])
        scripted = ["--provider", "scripted", "--model", self.script()]
        hits, started = len(self.portal.hits), time.monotonic()
        code = self.tasks(*scripted, "--max-seconds", "1", questions=questions)
        # The portal asks for five seconds between requests and the run has one: nothing after robots.txt is sent,
        # the run does not wait, and it is recorded as a run that asked nothing.
        self.assertEqual((code, [hit[1] for hit in self.portal.hits[hits:]], self.stderr), (0, ["/robots.txt"], ""))
        self.assertLess(time.monotonic() - started, 4)
        document = self.document()
        self.assertEqual((document["tasks"]["ended"], document["tasks"]["trials"], document["platform"], document["run"]["complete"]),
                         ("time", [], None, False))
        self.assertIn("The run ended early: time.", self.stdout)
        # One end for the whole run: the one set before the portal was asked is the one the trials run to.
        self.start()
        seen = {}
        prepare = commands.Run.prepare

        def prepared(run, **options):
            seen["at-prepare"] = run.fetcher.run_until
            return prepare(run, **options)

        def gone(task):
            seen["task"] = task.until
            raise KeyboardInterrupt

        with mock.patch.object(commands.Run, "prepare", prepared), mock.patch.object(runner.TaskRun, "go", gone):
            self.assertEqual(self.tasks(*scripted, out=self.dir / "second"), 130, self.stderr)
        self.assertIsNotNone(seen["at-prepare"])
        self.assertEqual(seen["task"], seen["at-prepare"])

    def test_a_portal_budget_that_preparation_spends_is_a_run_recorded_with_nothing_asked(self):
        self.start()
        questions = self.questions(hand=[{}])
        model = self.provider([anthropic_reply("ANSWER: blue")])
        for name, extra, routes, ended in (("budget", ["--max-requests", "1"], {}, "portal-budget"),
                                           ("refused", [], {"/": (403, {"Content-Type": "text/plain"}, b"no")}, "portal-refused")):
            with self.subTest(name):
                self.portal.routes.update(routes)
                out = self.dir / name
                code = self.tasks(*model, *self.mcp, *extra, questions=questions, out=out)
                self.assertEqual((code, self.stderr), (0, ""))
                document = json.loads((out / "results.json").read_text())
                tasks = document["tasks"]
                self.assertEqual((tasks["ended"], tasks["trials"], document["run"]["complete"]), (ended, [], False))
                # Hand-written ones too: nothing was read of the portal, and no question of any kind was asked.
                self.assertEqual({(q["status"], q["reason"]) for q in tasks["questions"]}, {("ungradable", name)})
                self.assertIn("hand", {q["template"] for q in tasks["questions"]})
                self.assertEqual((self.model.requests, self.fake.received), ([], []))  # no model and no server was asked

    def test_an_address_that_does_not_answer_is_the_operators_to_correct(self):
        self.start()
        questions = self.questions(generated=False, hand=[{}])
        self.portal.close()
        code = self.tasks("--provider", "scripted", "--model", self.script(), questions=questions)
        self.assertEqual((code, self.written()), (2, {}))
        self.assertIn("the portal could not be asked", self.stderr)
        # A portal whose robots.txt keeps this client out of everything: its platform was never looked for, so
        # it is not "no supported platform".
        self.start(routes={"/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /\n")})
        code = self.tasks("--provider", "scripted", "--model", self.script(), questions=self.questions(generated=False, hand=[{}]))
        self.assertEqual((code, self.written(), [hit[1] for hit in self.portal.hits]), (2, {}, ["/robots.txt"]))
        self.assertIn("the portal could not be asked (its robots.txt was not read or keeps this client out", self.stderr)

    def test_an_origin_that_stopped_on_the_last_trial_is_still_an_incomplete_run(self):
        self.start(routes={"/blocked": (403, {"Content-Type": "text/plain"}, b"no")})
        script = self.script({"format": SCRIPT["format"], "default": [{"calls": [{"name": "fetch", "arguments": {"url": "/blocked"}}]},
                                                                    {"answer": "blue"}]})
        # The rotation asks alone first and fetch last: nothing is skipped and nothing closed after the refusal.
        code = self.tasks("--provider", "scripted", "--model", script, "--conditions", "fetch,alone",
                          questions=self.questions(generated=False, hand=[{}]))
        self.assertEqual((code, self.stderr), (0, ""))
        document = self.document()
        tasks = document["tasks"]
        self.assertEqual((tasks["ended"], tasks["skipped"], [t["condition"] for t in tasks["trials"]]), (None, [], ["alone", "fetch"]))
        self.assertFalse(document["run"]["complete"])
        self.assertIn("**The run is incomplete:** an origin stopped answering this client, or was stopped.", self.written()["report.md"])

    def test_two_questions_with_the_same_words_cannot_be_scripted_apart(self):
        self.start()
        from opendata_agent_check.tasks import questions as q
        from opendata_agent_check.redact import Redactor

        path = self.questions(generated=False, hand=[{"answer": "blue"}, {"answer": "red"}])
        blue, red = q.load(Path(path).read_bytes(), origin=self.base, platform="dkan", redactor=Redactor())
        self.assertEqual((blue.ask_id == red.ask_id, blue.id == red.id), (True, False))
        script = self.script({"format": SCRIPT["format"], "trials": {blue.id: {"alone": [{"answer": "blue"}]}}})
        hits = len(self.portal.hits)
        code = self.tasks("--provider", "scripted", "--model", script, questions=path)
        self.assertEqual((code, len(self.portal.hits)), (2, hits))
        self.assertIn("--model: the script has steps for a question that another question repeats word for word", self.stderr)
        # Nor by the name a model is told them by, which no file gives: that would be steps for both.
        for trials in ({blue.ask_id: {"alone": [{"answer": "blue"}]}},):
            code = self.tasks("--provider", "scripted", "--model", self.script({"format": SCRIPT["format"], "trials": trials}),
                              questions=path)
            self.assertEqual((code, len(self.portal.hits)), (2, hits))
            self.assertIn("--model: the script has steps for a question the questions file does not hold", self.stderr)
        # With no steps of their own, both are asked by the default.
        self.assertEqual(self.tasks("--provider", "scripted", "--model", self.script(), "--conditions", "alone", questions=path), 0)

    def test_questions_made_under_another_path_of_the_host_are_not_asked(self):
        # The same platform under another path is another portal. A file that names no path is of the root, as this
        # portal is (every other test here); one that says so in full is too.
        self.start("ckan")
        model = self.provider([anthropic_reply("ANSWER: 7")])
        code = self.tasks(*model, "--conditions", "alone", questions=self.questions(generated=False, hand=[{}], base_path="/data"))
        self.assertEqual((code, self.model.requests), (2, []))
        self.assertIn("--questions: the questions file was made for another portal or platform", self.stderr)
        code = self.tasks(*model, "--conditions", "alone", questions=self.questions(generated=False, hand=[{}], base_path=""))
        self.assertEqual((code, len(self.model.requests)), (0, 1), self.stderr)
        # The file the tool writes for a portal under a path says so; for one at the root it says nothing new.
        from . import fixtures
        self.portal.routes.update(fixtures.under("/data", fixtures.ckan_routes, self.base))
        written = {}
        for target in ("/data/", "/"):
            where = str(self.dir / f"under{len(written)}")
            self.assertEqual(run(["questions", self.base + target, "--allow-private", "--interval", "0", "--out", where])[0], 0)
            written[target] = json.loads(Path(where, "questions.json").read_text())["portal"]
        self.assertEqual(written, {"/data/": {"origin": self.base, "platform": "ckan", "base_path": "/data"},
                                   "/": {"origin": self.base, "platform": "ckan"}})
        # A path that may not be written is not written, and a file that cannot say which portal it is of is asked of none.
        secret = "/token%3Dfixture-value-1234"
        self.portal.routes.update(fixtures.under(secret, fixtures.ckan_routes, self.base))
        where = str(self.dir / "hidden")
        self.assertEqual(run(["questions", self.base + secret + "/", "--allow-private", "--interval", "0", "--out", where])[0], 0)
        text = Path(where, "questions.json").read_text()
        self.assertEqual((json.loads(text)["portal"]["base_path"], "fixture-value" in text), ("REDACTED", False))
        out = str(self.dir / "hidden-out")
        code, _, stderr = run(["tasks", self.base + secret + "/", "--allow-private", "--interval", "0", "--questions",
                               str(Path(where, "questions.json")), "--provider", "scripted", "--model", self.script(), "--out", out])
        self.assertEqual((code, "made for another portal or platform" in stderr), (2, True), stderr)

    def test_a_platform_found_to_be_another_or_not_found(self):
        self.start("ckan")
        model = self.provider([anthropic_reply("ANSWER: 7")])
        for_dkan = self.questions(generated=False, hand=[{}], platform="dkan")
        code = self.tasks(*model, *self.mcp, questions=for_dkan)
        self.assertEqual(code, 2)
        self.assertIn("--questions: the questions file was made for another portal or platform", self.stderr)
        self.assertTrue(self.portal.hits)  # it took asking the portal to find out
        self.assertEqual((self.model.requests, self.fake.received, self.written()), ([], [], {}))
        self.start(None)
        code = self.tasks(*model, *self.mcp, questions=self.questions(generated=False, hand=[{}]))
        self.assertEqual(code, 2)
        self.assertIn("no supported platform was detected at that address", self.stderr)
        self.assertEqual((self.model.requests, self.fake.received, self.written()), ([], [], {}))


class Runs(Command):
    def test_a_scripted_run_reads_no_key_and_writes_a_whole_record(self):
        self.start(session=True)
        asked = self.questions()
        before = len(self.portal.hits)
        with mock.patch.dict(os.environ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            code = self.tasks(questions=asked, *("--provider", "scripted", "--model", self.script(), *self.mcp, "--vantage", "a desk"))
        self.assertEqual((code, self.stderr), (0, ""))
        # No sample is taken: the catalogue is not listed, and what is read is what the questions name.
        self.assertFalse([path for path in self.portal.paths()[before:] if path.startswith("/api/1/search")])
        self.assertTrue([path for path in self.portal.paths()[:before] if path.startswith("/api/1/search")])
        document = self.document()
        tasks = document["tasks"]
        n = len(tasks["questions"])
        self.assertEqual(sorted(self.written()), FILES)
        self.assertEqual((document["client"]["vantage"], document["findings"], document["sample"]), ("a desk", [], None))
        self.assertEqual((tasks["model"]["provider"], tasks["model"]["name"], tasks["used"]["model_requests_written"]),
                         ("scripted", "scripted", None))
        self.assertEqual(tasks["used"]["completions"], 4 * n)
        self.assertEqual([c for c, state in tasks["conditions"].items() if state["available"]], ["alone", "fetch", "fetch-guided", "mcp"])
        self.assertEqual((tasks["questions_file"]["questions"], tasks["profile"]["name"], len(tasks["profile"]["sha256"])),
                         (n, "dkan_mcp_server", 64))
        self.assertEqual((tasks["bounds"]["mcp_calls"], tasks["bounds"]["mcp_requests"]), (commands.MCP_CALLS, commands.MCP_REQUESTS))
        self.assertEqual((document["mcp"]["mode"], document["mcp"]["limits"]["max_requests"], document["mcp"]["profile"]["name"]),
                         ("tasks", 160, "dkan_mcp_server"))
        self.assertEqual(document["mcp"]["limits"]["session_seconds"], 3600.0)  # a session may last as long as the run
        self.assertEqual(document["mcp"]["endpoint"]["path"], "/mcp")
        self.assertEqual((document["mcp"]["tools"]["count"], document["mcp"]["tools"]["complete"], document["mcp"]["teardown"]),
                         (len(self.fake.tools), True, "ended"))
        self.assertNotIn('"purpose": "model', self.written()["requests.jsonl"])
        lines = self.stdout.splitlines()
        self.assertTrue(lines[0].startswith(f"Up to 240 portal requests to {self.base}, at most one every "))
        self.assertTrue(lines[0].endswith("Requests to an MCP server, on that origin or another, are counted apart."))
        self.assertIn(f"{document['tasks']['bounds']['portal_requests']} portal requests left; ", lines[1])
        self.assertTrue(lines[1].startswith(f"Up to {4 * n} trials ({n} questions, 4 conditions, 1 attempt(s)); up to {48 * n} scripted completions; "
                                            "2000000 tokens allowed"))
        self.assertIn("up to 120 MCP tool calls in 160 MCP requests (and at most twice that many connections and four times that many messages from the server).", lines[1])
        self.assertNotIn("Estimated spend", self.stdout)
        correct = tasks["counts"]["alone"]["correct"]
        self.assertEqual(lines[2], f"alone: {correct} correct of {n} completed; 0 cut short, 0 skipped")
        self.assertEqual((tasks["limits"]["model_requests"], tasks["limits"]["model_call_seconds"]), (None, None))
        self.assertEqual(lines[-1], f"Wrote results.json, requests.jsonl and report.md to {self.out}")
        self.assertTrue(document["run"]["complete"])
        # With no server named, the fourth condition is not one of those asked for: the run is whole without it.
        self.assertEqual(self.tasks("--provider", "scripted", "--model", self.script(), out=self.dir / "second", questions=asked), 0)
        second = json.loads((self.dir / "second" / "results.json").read_text())
        self.assertEqual((second["mcp"], list(second["tasks"]["conditions"]), second["run"]["complete"]),
                         (None, ["alone", "fetch", "fetch-guided"], True))
        self.assertNotIn("incomplete", (self.dir / "second" / "report.md").read_text())
        # Asked for by name with no server, it is a condition that could not run, and the run says so.
        self.assertEqual(self.tasks("--provider", "scripted", "--model", self.script(), "--conditions", "alone,mcp",
                                    out=self.dir / "third", questions=asked), 0)
        third = json.loads((self.dir / "third" / "results.json").read_text())
        self.assertEqual((third["tasks"]["conditions"]["mcp"], third["run"]["complete"]),
                         ({"available": False, "reason": "no-mcp", "closed": None}, False))
        self.assertIn("mcp: unavailable (no-mcp)", self.stdout)
        self.assertIn("**The run is incomplete:** not every condition asked for could run (mcp).",
                      (self.dir / "third" / "report.md").read_text())

    def test_reply_tokens_is_the_most_one_reply_may_be(self):
        self.start()
        questions = self.questions()
        # Without the option; at each end of what it takes; the last with the least allowance that is let through.
        for given, expected, allowance in ((None, 4096, None), ("256", 256, None), ("16384", 16384, "22288")):
            with self.subTest(given):
                model = self.provider([anthropic_reply("ANSWER: 7")])
                extra = ([] if given is None else ["--reply-tokens", given]) + ([] if allowance is None else ["--max-tokens", allowance])
                out = self.dir / f"reply-{expected}"
                code = self.tasks(*model, "--conditions", "alone", *extra, questions=questions, out=out)
                self.assertEqual((code, self.stderr), (0, ""))
                self.assertEqual({json.loads(body)["max_tokens"] for _, _, body in self.model.requests}, {expected})
                tasks = json.loads((out / "results.json").read_text())["tasks"]
                self.assertEqual((tasks["model"]["max_tokens"], tasks["used"]["model_requests_written"] > 0), (expected, True))
                self.assertIn(f" tokens allowed (the last request may pass it), at most {expected} a reply; ", self.stdout)
                self.assertIn(f"at most {expected} tokens a reply", (out / "report.md").read_text())
        # A long reply the provider ended at the limit is the trial's limit, not a reply that could not be read.
        # (longer than any reply is read at: 100,000 characters)
        model = self.provider([anthropic_reply(" " * 120000, stop="max_tokens", usage=(11, 16384))])
        out = self.dir / "long"
        self.assertEqual(self.tasks(*model, "--conditions", "alone", "--reply-tokens", "16384", "--trace", questions=questions, out=out), 0)
        trials = json.loads((out / "results.json").read_text())["tasks"]["trials"]
        self.assertEqual({(trial["outcome"], trial["reason"]) for trial in trials}, {("limit", "output-tokens")})
        # None of a text that long is kept: cut, it could hold half of what is only hidden whole.
        replies = [entry for entry in map(json.loads, (out / "trace.jsonl").read_text().splitlines()) if entry["kind"] == "reply"]
        self.assertEqual(({entry["text"] for entry in replies}, bool(replies)), ({""}, True))
        # A reply that long which was not ended at the limit is still one that is not read.
        model = self.provider([anthropic_reply("x" * 120000)])
        out = self.dir / "too-long"
        self.assertEqual(self.tasks(*model, "--conditions", "alone", "--reply-tokens", "16384", questions=questions, out=out), 0)
        trials = json.loads((out / "results.json").read_text())["tasks"]["trials"]
        self.assertEqual({(trial["outcome"], trial["reason"]) for trial in trials}, {("provider-error", "malformed")})

    def test_the_bounds_are_said_before_anyone_is_asked(self):
        self.start()
        questions, seen = self.questions(), {}
        robots = self.portal.routes["/robots.txt"]

        def first_portal_request(handler):
            seen.setdefault("portal", sys.stdout.getvalue())
            return fixtures.send(handler, *robots) if isinstance(robots, tuple) else robots(handler)

        self.portal.routes["/robots.txt"] = first_portal_request
        model = self.provider([anthropic_reply("ANSWER: 7")])
        serve = self.model.portal.routes["/v1/messages"]

        def first_model_request(handler):
            seen.setdefault("model", sys.stdout.getvalue())
            return serve(handler)

        self.model.portal.routes["/v1/messages"] = first_model_request
        code = self.tasks(*model, "--conditions", "alone", "--price-in", "3", "--price-out", "15", "--max-tokens", "1000000",
                          questions=questions)
        self.assertEqual((code, self.stderr), (0, ""))
        self.assertEqual(seen["portal"].count("\n"), 1)
        self.assertTrue(seen["portal"].startswith("Up to 240 portal requests to "))
        self.assertEqual(seen["model"].count("\n"), 2)
        self.assertIn("model requests; 1000000 tokens allowed", seen["model"])
        self.assertIn("Estimated spend, not a ceiling: at most about 15.00 at the dearer of the two prices given, "
                      "plus one request's excess.", seen["model"])

    def test_a_provider_run_and_what_is_never_written(self):
        hidden = f"{MARKER}PathTokenZq81"
        noisy = {"Content-Type": "text/plain", "Set-Cookie": f"sid={MARKER}cookieZx9Qv7Lp2"}
        planted = copy.deepcopy(TASK_DATASETS)  # a cell the server returns: a secret-shaped value, and this run's own
        planted[0]["resources"][0]["table"]["rows"][0]["city"] = f"password={MARKER}toolZx9Qv7Lp2 {hidden}"
        self.start(mcp_path=f"/hooks/{hidden}/mcp", datasets=planted, routes={
            "/page": (200, noisy, f"api_key={MARKER}bodyZx9Qv7Lp2 and the key is {KEY}".encode()),
            "/broken": (500, noisy, f"error: token={MARKER}errorZx9Qv7Lp2".encode())})
        questions = self.questions(generated=True, hand=[{"answer": f"GRADER-ONLY-{MARKER}"}])
        document = json.loads(Path(questions).read_text())
        document["questions"] = document["questions"][:1] + document["questions"][-1:]  # one generated, one hand-written
        Path(questions).write_text(json.dumps(document))
        asked_before = len(self.portal.hits)
        answer = "ANSWER: something else entirely"
        script = [  # the rotation: for the first question mcp then fetch
            anthropic_reply(calls=[("t3", "query_rows", {"resource": STATIONS, "limit": 1})], stop="tool_use"),
            anthropic_reply(answer),
            anthropic_reply(calls=[("t1", "fetch", {"url": "/page"}), ("t2", "fetch", {"url": "/broken"})], stop="tool_use"),
            anthropic_reply(answer), anthropic_reply(answer)]
        model = self.provider(script)
        code = self.tasks(*model, "--conditions", "fetch,mcp", "--mcp", f"{self.base}/hooks/{hidden}/mcp", "--mcp-hide-path",
                          "--profile", "dkan_mcp_server", "--judge-model", "judge-model", questions=questions)
        self.assertEqual((code, self.stderr), (0, ""))
        document = self.document()
        tasks = document["tasks"]
        # It was all in play: the key was sent to the model's address and nowhere else, the pages were fetched,
        # the server was called.
        self.assertTrue(self.model.requests)
        self.assertTrue(all(headers.get("x-api-key") == KEY for _, headers, _ in self.model.requests))
        self.assertIn("/page", self.portal.paths())
        self.assertIn("/broken", self.portal.paths())
        self.assertEqual(len(self.fake.calls()), 1)
        self.assertFalse([hit for hit in self.portal.hits if KEY in str(hit)])
        sent = b"".join(body for _, _, body in self.model.requests).decode()
        for secret in (KEY, hidden, f"GRADER-ONLY-{MARKER}"):
            self.assertNotIn(secret, sent)  # nor was a model shown this run's own secrets, or an answer
        self.assertIn("REDACTED", sent)
        # What a portal publishes in a page is the portal's, and is shown as data (DECISIONS.md): it is the
        # files and the console that it stays out of.
        self.assertIn(f"{MARKER}body", sent)
        self.assertIn(f"{MARKER}tool", sent)
        everything = dict(self.written(), stdout=self.stdout, stderr=self.stderr)
        self.assertEqual(sorted(self.written()), FILES)
        for name, text in everything.items():
            self.assertNotIn(MARKER, text, name)  # the key, the hidden path, every planted secret, the grader's answer
            self.assertNotIn("something else entirely", text, name)  # nor a word a model wrote
            self.assertNotIn("What is the code", text, name)
        generated = json.loads(Path(questions).read_text())["questions"][0]
        self.assertNotIn(generated["text"] if "text" in generated else "\x00", json.dumps(tasks))
        self.assertEqual((tasks["model"]["name"], tasks["model"]["hosted"], tasks["model"]["local"], tasks["judge"]["name"]),
                         ("test-model", "operator", True, "judge-model"))
        self.assertEqual((len(tasks["model"]["id"]), len(tasks["judge"]["id"]), tasks["model"]["id"] != tasks["judge"]["id"]),
                         (64, 64, True))
        self.assertEqual(tasks["model"]["id"], record.identity("anthropic", "test-model", f"http://127.0.0.1:{self.model.port}/v1"))
        self.assertEqual(tasks["used"]["model_requests_written"], len(self.model.requests))
        # The run's own total is of the portal and the server, as its bound is; the model's are counted apart.
        self.assertEqual(document["run"]["requests_sent"], len(self.portal.hits) - asked_before)
        self.assertLessEqual(document["run"]["requests_sent"], document["run"]["limits"]["request_upper_bound"])
        log = [json.loads(line) for line in self.written()["requests.jsonl"].splitlines()]
        self.assertEqual(len([entry for entry in log if "model" in str(entry.get("purpose"))]), len(self.model.requests))
        self.assertEqual((document["mcp"]["endpoint"]["path"], document["mcp"]["endpoint"]["path_hidden"]), (None, True))
        self.assertEqual({trial["outcome"] for trial in tasks["trials"]}, {"wrong"})

    def test_a_run_that_was_stopped_is_still_written_and_one_interrupted_is_not(self):
        self.start()
        model = self.provider([anthropic_reply("ANSWER: 7", usage=(9000, 2000))])
        code = self.tasks(*model, "--conditions", "alone,fetch", "--max-tokens", "10000")
        self.assertEqual((code, self.stderr), (0, ""))
        document = self.document()
        self.assertEqual((document["tasks"]["ended"], document["run"]["complete"]), ("tokens", False))
        self.assertTrue(document["tasks"]["skipped"])
        self.assertIn("The run ended early: tokens.", self.stdout)
        self.assertEqual(sorted(self.written()), FILES)
        with mock.patch.object(runner.TaskRun, "go", side_effect=KeyboardInterrupt):
            code = self.tasks(*model, out=self.dir / "interrupted")
        self.assertEqual((code, self.written(self.dir / "interrupted")), (130, {}))
        with mock.patch.object(runner.TaskRun, "go", side_effect=RuntimeError(f"failed with {KEY}")):
            code = self.tasks(*model, out=self.dir / "failed")
        self.assertEqual((code, self.written(self.dir / "failed")), (1, {}))
        self.assertNotIn(MARKER, self.stderr)
        # The key is known to the redactor from the moment it is read: a failure before there is a fetcher
        # to hold it does not print it either.
        with mock.patch.object(commands.providers, "target", side_effect=RuntimeError(f"no route for {KEY}")):
            code = self.tasks(*model, out=self.dir / "early")
        self.assertEqual(code, 1)
        self.assertIn("failed", self.stderr)
        self.assertNotIn(MARKER, self.stderr)

    def _calling(self):
        """A script whose every mcp trial makes three tool calls and every fetch trial two requests."""
        asked, trials = self.questions(), {}
        for question in json.loads(Path(asked).read_text())["questions"]:
            table = question["inputs"].get("resource")
            if table is not None:
                fetch = lambda limit, table=table: {"name": "fetch", "arguments": {"url": f"/api/1/datastore/query/{table}?limit={limit}"}}
                trials[question["id"]] = {
                    "fetch": [{"calls": [fetch(1), fetch(2)]}, {"answer": "7"}], "fetch-guided": [{"calls": [fetch(1)]}, {"answer": "7"}],
                    "mcp": [{"calls": [{"name": "query_rows", "arguments": {"resource": table, "limit": 1}},
                                       {"name": "get_schema", "arguments": {"resource": table}},
                                       {"name": "sample_rows", "arguments": {"resource": table}}]}, {"answer": "7"}]}
        return asked, self.script({"format": SCRIPT["format"], "default": [{"text": "NO ANSWER"}], "trials": trials})

    def test_the_mcp_caps_are_the_operators_and_each_closes_the_condition_on_its_own(self):
        self.start(session=True)
        asked, script = self._calling()
        scripted = ["--provider", "scripted", "--model", script, *self.mcp, "--conditions", "alone,mcp"]

        def run_with(*caps, out):
            self.fake.received.clear()
            self.assertEqual((self.tasks(*scripted, *caps, questions=asked, out=self.dir / out), self.stderr), (0, ""))
            document = json.loads((self.dir / out / "results.json").read_text())
            self.assertEqual(validate(document, load_schema()), [])
            log = [json.loads(line) for line in (self.dir / out / "requests.jsonl").read_text().splitlines()]
            return document, [entry for entry in log if entry["purpose"].startswith("mcp:")], [name for name, _ in self.fake.calls()]

        # Room for everything: nothing closes, and the bounds are the numbers asked for.
        document, sent, calls = run_with("--mcp-max-calls", "1000", "--mcp-max-requests", "1200", out="wide")
        tasks = document["tasks"]
        trials = [t for t in tasks["trials"] if t["condition"] == "mcp"]
        self.assertEqual((tasks["conditions"]["mcp"]["closed"], tasks["skipped"], len(calls)), (None, [], 27))  # nine tables asked about
        self.assertEqual((tasks["bounds"]["mcp_calls"], tasks["bounds"]["mcp_requests"]), (1000, 1200))
        self.assertEqual((document["mcp"]["limits"]["max_requests"], document["mcp"]["limits"]["max_connects"],
                          document["mcp"]["limits"]["max_messages"]), (1200, 2400, 4800))
        self.assertIn("up to 1000 MCP tool calls in 1200 MCP requests (and at most twice that many connections and ", self.stdout)
        setup = len(sent) - len(calls)
        self.assertGreater(len(trials), 3)
        # The call cap alone: seven calls are two trials and one call of a third; no eighth is sent.
        document, sent, calls = run_with("--mcp-max-calls", "7", out="calls")
        tasks = document["tasks"]
        self.assertEqual((len(calls), tasks["conditions"]["mcp"]["closed"], tasks["used"]["mcp_calls"]), (7, "mcp-calls", 7))
        skipped = [s for s in tasks["skipped"] if s["condition"] == "mcp"]
        self.assertTrue(skipped and {s["reason"] for s in skipped} == {"mcp-calls"})
        self.assertEqual(len(skipped) + len([t for t in tasks["trials"] if t["condition"] == "mcp"]), len(trials))
        self.assertEqual(tasks["counts"]["alone"]["completed"], len(trials))  # the other condition goes on
        # The request cap alone, setup counted: what is left after setup is what the calls get.
        document, sent, calls = run_with("--mcp-max-requests", str(setup + 4), "--mcp-max-calls", str(setup + 4), out="requests")
        tasks = document["tasks"]
        self.assertEqual((tasks["conditions"]["mcp"]["closed"], tasks["bounds"]["mcp_calls"]), ("mcp-requests", setup + 4))
        self.assertLessEqual(len([entry for entry in sent if entry["sent"]]), setup + 4)
        self.assertLess(len(calls), 7)
        # With no server named the caps are of nothing, and are not held against each other. The bound that is
        # printed is then of nothing too; with a server and no profile, requests can be made and no call can.
        self.assertEqual(self.tasks("--provider", "scripted", "--model", script, "--conditions", "alone", "--mcp-max-calls", "200",
                                    questions=asked, out=self.dir / "none"), 0)
        bounds = json.loads((self.dir / "none" / "results.json").read_text())["tasks"]["bounds"]
        self.assertEqual((bounds["mcp_calls"], bounds["mcp_requests"], "up to 0 MCP tool calls in 0 MCP requests" in self.stdout), (0, 0, True))
        self.assertEqual(self.tasks("--provider", "scripted", "--model", script, "--mcp", self.mcp[1], questions=asked,
                                    out=self.dir / "unpaired"), 0)
        bounds = json.loads((self.dir / "unpaired" / "results.json").read_text())["tasks"]["bounds"]
        self.assertEqual((bounds["mcp_calls"], bounds["mcp_requests"], "up to 0 MCP tool calls in 160 MCP requests" in self.stdout),
                         (0, 160, True))
        # A cap too small for the session's own setup: the condition could not run for want of budget. The server
        # refused nothing, and is not said to have.
        document, sent, calls = run_with("--mcp-max-requests", "2", "--mcp-max-calls", "2", out="tiny")
        self.assertEqual((document["tasks"]["conditions"]["mcp"], calls),
                         ({"available": False, "reason": "mcp-budget", "closed": None}, []))

    def test_a_request_made_in_a_trial_says_whose_it_was(self):
        self.start(session=True)
        asked, script = self._calling()
        model = self.provider([anthropic_reply("ANSWER: 7")])
        self.assertEqual(self.tasks(*model, *self.mcp, questions=asked, out=self.dir / "real"), 0)
        self.assertEqual((self.tasks("--provider", "scripted", "--model", script, *self.mcp, questions=asked), self.stderr), (0, ""))
        tasks = self.document()["tasks"]
        log = [json.loads(line) for line in self.written()["requests.jsonl"].splitlines()]
        marked = [entry for entry in log if "condition" in entry or "trial" in entry]
        # Every request of a trial, and no other: preparation, admission and the session's setup and end have none.
        self.assertEqual({entry["purpose"] for entry in marked}, {"task-fetch", "mcp:tools/call"})
        self.assertEqual({entry["purpose"] for entry in log if entry["purpose"] in ("task-fetch", "mcp:tools/call")
                          and not ("condition" in entry and "trial" in entry)}, set())
        for entry in marked:
            trial = tasks["trials"][entry["trial"] - 1]  # the ordinal is the trial's place in the record
            self.assertEqual(entry["condition"], trial["condition"])
            self.assertEqual(entry["purpose"], "mcp:tools/call" if trial["condition"] == "mcp" else "task-fetch")
        per = {}
        for entry in marked:
            per[entry["trial"]] = per.get(entry["trial"], 0) + 1
        self.assertEqual({tasks["trials"][n - 1]["condition"]: count for n, count in per.items()},
                         {"fetch": 2, "fetch-guided": 1, "mcp": 3})
        # The reader of that mark: which trials asked for one path.
        table = exposure.count(self.written()["requests.jsonl"].splitlines() + ["not json", "[]", '{"purpose": "task-fetch"}', "[" * 100000,
                               '{"purpose": "task-fetch", "condition": ["fetch"], "trial": 1, "url": "/"}',
                               '{"purpose": "task-fetch", "condition": {"a": 1}, "trial": 1, "url": "/"}',
                               '{"purpose": "task-fetch", "condition": "fetch", "trial": 1, "url": "http://[::1/"}',
                               '{"purpose": "task-fetch", "condition": "fetch", "trial": "1", "url": "/"}',
                               '{"purpose": "task-fetch", "condition": "other", "trial": 1, "url": "/"}'], tasks["trials"] + [{"condition": ["mcp"]}, {"condition": {}}, 7], "/")
        self.assertEqual({name: row["asked"] for name, row in table.items()}, {"alone": 0, "fetch": 0, "fetch-guided": 0, "mcp": 0})
        n = len(tasks["questions"])
        self.assertEqual({name: row["trials"] for name, row in table.items()}, dict.fromkeys(exposure.CONDITIONS, n))
        first = next(entry for entry in marked if entry["purpose"] == "task-fetch")
        path = first["url"].split("//", 1)[1].split("?")[0]
        path = path[path.index("/"):]
        table = exposure.count(self.written()["requests.jsonl"].splitlines(), tasks["trials"], path)
        # A request that is not a model's fetch is not counted, whatever its address; one the portal refused is,
        # as asked and not answered.
        fetch_trial = next(entry["trial"] for entry in marked if entry["condition"] == "fetch" and path in entry["url"])
        more = exposure.count(self.written()["requests.jsonl"].splitlines() + [
            json.dumps({"purpose": "model", "condition": "fetch", "trial": fetch_trial, "url": first["url"], "status": 200, "sent": True}),
            # A request of another purpose that only mentions a fetch is not one.
            json.dumps({"purpose": "model", "detail": "task-fetch", "condition": "fetch", "trial": fetch_trial, "url": first["url"],
                        "status": 200, "sent": True}),
            # A longer path that starts with this one is another path.
            json.dumps({"purpose": "task-fetch", "condition": "fetch", "trial": fetch_trial, "status": 200, "sent": True,
                        "url": first["url"].split("?")[0] + "/schema"}),
            json.dumps({"purpose": "task-fetch", "condition": "fetch", "trial": fetch_trial, "url": first["url"], "status": 404, "sent": True}),
            # A line that names a trial the record does not hold, or a trial of another condition, is not this run's.
            json.dumps({"purpose": "task-fetch", "condition": "fetch", "trial": len(tasks["trials"]) + 1, "url": first["url"], "status": 200, "sent": True}),
            json.dumps({"purpose": "task-fetch", "condition": "fetch", "trial": 0, "url": first["url"], "status": 200, "sent": True}),
            json.dumps({"purpose": "task-fetch", "condition": "alone", "trial": fetch_trial, "url": first["url"], "status": 200, "sent": True}),
        ], tasks["trials"], path)
        self.assertEqual((more["alone"]["asked"], more["alone"]["requests"], more["alone"]["unsent"], more["fetch"]["unsent"]), (0, 0, 0, 0))
        # A request this client stopped before sending (robots.txt, the budget) did not ask the portal anything: it
        # is counted apart, and a trial that made only such requests did not ask.
        guided = next(n for n, t in enumerate(tasks["trials"], 1) if t["condition"] == "fetch-guided" and not any(
            entry["trial"] == n and path in entry["url"] for entry in marked))
        blocked = [json.dumps({"purpose": "task-fetch", "condition": "fetch-guided", "trial": guided, "url": first["url"],
                               "status": None, "sent": sent, "outcome": "robots-disallowed"}) for sent in (False, None, "true", 1)]
        stopped = exposure.count(self.written()["requests.jsonl"].splitlines() + blocked, tasks["trials"], path)["fetch-guided"]
        self.assertEqual((stopped["unsent"], stopped["asked"] - table["fetch-guided"]["asked"],
                          stopped["requests"] - table["fetch-guided"]["requests"]), (4, 0, 0))
        self.assertEqual(table["fetch-guided"]["unsent"], 0)
        self.assertEqual((more["fetch"]["requests"] - table["fetch"]["requests"], more["fetch"]["ok"] - table["fetch"]["ok"],
                          more["fetch"]["asked"] - table["fetch"]["asked"]), (1, 0, 0))
        # One table, and every question that rests on it: asked for twice in each fetch trial, once in each guided
        # one, answered each time; a trial is counted once however often it asked.
        k = sum(1 for q in json.loads(Path(asked).read_text())["questions"] if q["inputs"].get("resource") and
                q["inputs"]["resource"] in path)
        self.assertGreater(k, 0)
        self.assertEqual((table["fetch"], table["fetch-guided"], table["mcp"]["asked"]),
                         ({"trials": n, "asked": k, "requests": 2 * k, "ok": 2 * k, "unsent": 0},
                          {"trials": n, "asked": k, "requests": k, "ok": k, "unsent": 0}, 0))
        said = []
        self.assertEqual((exposure.main([str(self.out), path], said.append), said[1:3]),
                         (0, [f"  alone: 0 of {n} (0 request(s), 0 answered 200)", f"  fetch: {k} of {n} ({2 * k} request(s), {2 * k} answered 200)"]))
        for argv, code in (([str(self.out)], 2), ([str(self.out), "llms.txt"], 2), ([str(self.dir), "/"], 2)):
            self.assertEqual(exposure.main(argv, said.append), code)
        # A log from before the mark existed says so, and counts nothing.
        old = self.dir / "old"
        old.mkdir()
        (old / "results.json").write_text((self.out / "results.json").read_text())
        (old / "requests.jsonl").write_text("".join(json.dumps({k: v for k, v in entry.items() if k not in ("condition", "trial")}) + "\n"
                                                    for entry in log))
        self.assertEqual((exposure.main([str(old), path], said.append), "before the log carried that" in said[-1]), (1, True))
        # A long log of other requests is read a line at a time, and only a model's fetches are parsed.
        seen = []
        with mock.patch.object(exposure.jsonio, "loads", side_effect=lambda line, **limit: seen.append(line) or json.loads(line)):
            rows = exposure.count(['{"purpose": "home"}'] * 1000 + self.written()["requests.jsonl"].splitlines(), tasks["trials"], path)
        self.assertEqual((rows["fetch"]["asked"], len(seen)), (k, len([entry for entry in log if entry["purpose"] == "task-fetch"])))
        # A run whose models fetched nothing is a run of this version: counted, with nothing asked for.
        quiet = self.dir / "quiet"
        self.assertEqual(self.tasks("--provider", "scripted", "--model", self.script(), questions=asked, out=quiet), 0)
        self.assertEqual((exposure.main([str(quiet), path], said.append), said[-2]), (0, f"  fetch: 0 of {n} (0 request(s), 0 answered 200)"))
        # What is not a file is not read: a pipe, a directory, a log longer than the reader takes.
        for name in ("pipe", "directory", "long"):
            where = self.dir / name
            where.mkdir()
            (where / "results.json").write_text((self.out / "results.json").read_text())
        os.mkfifo(self.dir / "pipe" / "requests.jsonl")
        (self.dir / "directory" / "requests.jsonl").mkdir()
        (self.dir / "long" / "requests.jsonl").write_text("x" * 40)
        (self.dir / "directory" / "results.json").unlink()
        os.mkfifo(self.dir / "directory" / "results.json")

        def within(seconds, name):
            """What the reader returned, or "waited": a reader that waits on a pipe is left behind, not joined."""
            got = []
            worker = threading.Thread(target=lambda: got.append(exposure.main([str(self.dir / name), path], said.append)), daemon=True)
            worker.start()
            worker.join(seconds)
            return got[0] if got else "waited"
        with mock.patch.object(exposure, "MAX_BYTES", 39):
            self.assertEqual([within(10, name) for name in ("pipe", "directory", "long")], [2, 2, 2])
        with mock.patch.object(exposure, "MAX_BYTES", 40):
            self.assertEqual(within(10, "long"), 0)
        self.assertEqual(compare.read_file(self.dir / "long" / "requests.jsonl", 10), b"x" * 11)  # one byte past the limit, no more
        # A check's results hold no task run.
        check = json.loads((self.out / "results.json").read_text())
        check["tasks"] = None
        (self.dir / "long" / "results.json").write_text(json.dumps(check))
        self.assertEqual(compare.load(self.dir / "long" / "results.json")["tasks"], None)
        self.assertEqual(within(10, "long"), 2)
        # A model's own requests in a trial carry the mark too.
        real = [json.loads(line) for line in (self.dir / "real" / "requests.jsonl").read_text().splitlines()]
        models = [entry for entry in real if entry["purpose"] == "model"]
        self.assertTrue(models and all(entry["condition"] in runner.CONDITIONS and entry["trial"] >= 1 for entry in models))

    def test_compare_holds_three_runs_to_the_pairs_all_of_them_completed(self):
        self.start(session=True)
        asked, script = self._calling()
        runs = []
        for name in ("one", "two", "three"):
            self.assertEqual(self.tasks("--provider", "scripted", "--model", script, *self.mcp, "--trials", "2", questions=asked,
                                        out=self.dir / name), 0)
            runs.append(str(self.dir / name))
        n = len(json.loads(Path(asked).read_text())["questions"])
        code, out, err = run(["compare", runs[0], runs[1], "--common-with", runs[2]])
        self.assertEqual((code, err), (0, ""))
        self.assertIn(f"  alone: 0 of {2 * n} -> 0 of {2 * n}", out)
        self.assertIn("      per attempt: ", out)
        self.assertIn(f"      first run, all {2 * n} trials: cut short or not graded 0; skipped 0; ", out)
        self.assertIn(f"      run 1 named with --common-with, all {2 * n} trials: cut short or not graded 0; skipped 0; ", out)
        self.assertIn("Task results, correct of the question-and-attempt pairs every run named completed:", out)
        self.assertIn("pairs both runs completed:", run(["compare", runs[0], runs[1]])[1])
        # The third run is counted in: with a pair it did not complete, there is one pair fewer.
        third = json.loads(Path(runs[2], "results.json").read_text())
        cut = next(t for t in third["tasks"]["trials"] if t["condition"] == "alone")
        cut["outcome"], cut["reason"] = "limit", "tokens"
        Path(runs[2], "results.json").write_text(json.dumps(third))
        code, out, err = run(["compare", runs[0], runs[1], "--common-with", runs[2]])
        self.assertEqual((code, f"  alone: 0 of {2 * n - 1} -> 0 of {2 * n - 1}" in out, "not made or not completed in a run named with --common-with" in out),
                         (0, True, True))
        # Refused: a run that is not comparable, a file that is not a run, and more runs than are read.
        third["tasks"]["prompt_version"] = "2"
        Path(runs[2], "results.json").write_text(json.dumps(third))
        code, out, err = run(["compare", runs[0], runs[1], "--common-with", runs[2]])
        self.assertEqual((code, out, "a run named with --common-with is not comparable with the first run: it differs in the prompt version" in err),
                         (2, "", True))
        code, out, err = run(["compare", runs[0], runs[1], "--common-with", str(self.dir)])
        self.assertEqual((code, out, "a run named with --common-with: a results file could not be read" in err), (2, "", True))
        code, out, err = run(["compare", runs[0], runs[1], *["--common-with", runs[1]] * (compare.MAX_ALSO + 1)])
        self.assertEqual((code, out, f"--common-with may be given at most {compare.MAX_ALSO} times" in err), (2, "", True))
        self.assertEqual(run(["compare", runs[0], runs[1], *["--common-with", runs[1]] * compare.MAX_ALSO])[0], 0)

    def test_the_model_paths_cap_is_the_bound_that_was_printed(self):
        self.start()
        questions = self.questions(generated=False, hand=[{"text": f"What is code {n}?"} for n in range(150)])
        model = self.provider([anthropic_reply("ANSWER: blue")])
        code = self.tasks(*model, "--conditions", "alone", "--trials", "3", questions=questions)
        self.assertEqual((code, self.stderr), (0, ""))
        tasks = self.document()["tasks"]
        # 450 requests, more than the model path allows by default: the run is the one its bound said it could be.
        self.assertEqual((tasks["ended"], tasks["counts"]["alone"]["correct"], len(self.model.requests)), (None, 450, 450))
        self.assertEqual((tasks["limits"]["model_requests"], tasks["bounds"]["model_requests"]), (16200, 16200))
        self.assertIn("up to 16200 model requests", self.stdout)
        # With a judge named, its one request a trial is in both.
        code = self.tasks(*model, "--conditions", "alone", "--judge-model", "j", out=self.dir / "judged",
                          questions=self.questions(generated=False, hand=[{"kind": "text"}]))
        judged = json.loads((self.dir / "judged" / "results.json").read_text())["tasks"]
        self.assertEqual((judged["limits"]["model_requests"], judged["bounds"]["model_requests"]), (39, 39))

    def test_a_script_names_a_hand_written_question_by_the_id_the_files_give(self):
        from opendata_agent_check.tasks import questions as q
        from opendata_agent_check.redact import Redactor

        self.start()
        path = self.questions(generated=False, hand=[{}, {"text": "What is the other code?", "kind": "text", "answer": "red"}])
        first, second = q.load(Path(path).read_bytes(), origin=self.base, platform="dkan", redactor=Redactor())
        self.assertNotEqual(first.id, first.ask_id)
        script = self.script({"format": SCRIPT["format"], "default": [{"answer": "wrong"}],
                              "trials": {first.id: {"alone": [{"answer": "blue"}]}}})
        code = self.tasks("--provider", "scripted", "--model", script, "--conditions", "alone", questions=path)
        self.assertEqual((code, self.stderr), (0, ""))
        tasks = self.document()["tasks"]
        self.assertEqual({t["question"]: t["outcome"] for t in tasks["trials"]}, {first.id: "correct", second.id: "ungraded"})
        # An answer that ran to its end and could not be graded is said to be that, not cut short.
        self.assertEqual((tasks["counts"]["alone"]["ungraded"], tasks["counts"]["alone"]["cut"]), (1, {}))
        self.assertIn("alone: 1 correct of 1 completed; 1 not graded, 0 cut short, 0 skipped", self.stdout)
        self.assertIn("| alone | 1 of 1 | 0 | 0 | 0 | 1 | 0 | 0 |", self.written()["report.md"])

    def test_the_other_wire_format_and_a_key_only_where_it_was_named(self):
        self.start()
        model = self.provider([openai_reply("ANSWER: 7")], kind="openai")
        code = self.tasks(*model, "--conditions", "alone")
        self.assertEqual((code, self.stderr), (0, ""))
        self.assertTrue(all(path == "/v1/chat/completions" and headers.get("authorization") == f"Bearer {KEY}"
                            for path, headers, _ in self.model.requests))
        self.assertEqual(self.document()["tasks"]["model"]["provider"], "openai")
        # An address of the operator's is sent no key unless the variable that holds one is named: not the
        # provider's own, though it is set.
        sent = len(self.model.requests)
        without = [part for part in model if part not in ("--model-key-env", "OAC_TASK_KEY")]
        code = self.tasks(*without, "--conditions", "alone", out=self.dir / "nokey", env={"OPENAI_API_KEY": KEY})
        self.assertEqual((code, self.stderr), (0, ""))
        self.assertTrue(self.model.requests[sent:])
        self.assertTrue(all("authorization" not in headers for _, headers, _ in self.model.requests[sent:]))
        # And a model on a private address is refused without --model-local, before the portal is asked anything.
        asked = self.questions()
        sent, hits = len(self.model.requests), len(self.portal.hits)
        code = self.tasks(*[part for part in model if part != "--model-local"], "--conditions", "alone", out=self.dir / "refused",
                          questions=asked)
        self.assertEqual((code, len(self.model.requests), len(self.portal.hits), self.written(self.dir / "refused")),
                         (2, sent, hits, {}))
        self.assertIn("a plain http model endpoint is only requested on this machine, and only when it was said to be local",
                      self.stderr)


if __name__ == "__main__":
    unittest.main()
