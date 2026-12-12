import contextlib
import functools
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import cli
from opendata_agent_check.results import Results, load_schema, tally, validate

from .support import PUBLIC_IP, ROBOTS_NONE, Portal, Wiring, page, tls_files

ROOT = Path(__file__).resolve().parent.parent

SECRET = "s3cr3t-Zx9Qv7Lp2"


def document_complete(out):
    return json.loads((Path(out) / "results.json").read_text())["run"]["complete"]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = str(Path(self.tmp.name) / "out")

    def test_every_option_of_check_is_in_the_reference_and_the_reverse(self):
        _, helped, _ = run(["check", "--help"])
        offered = set(re.findall(r"^  (--[a-z-]+)", helped, re.M))
        reference = (ROOT / "docs" / "reference.md").read_text().split("\n## Options\n")[1].split("\n## ")[0]
        written = {option for line in reference.splitlines() if line.startswith("| `--")
                   for option in re.findall(r"--[a-z-]+", line.split("|")[1])}
        self.assertGreater(len(offered), 15)
        self.assertEqual(offered, written)

    def test_help_says_a_profile_is_a_name_or_a_file(self):
        for command in ("check", "tasks"):
            code, stdout, _ = run([command, "--help"])
            self.assertEqual(code, 0)
            self.assertIn("--profile NAME_OR_FILE", stdout)

    def test_help_names_the_install_that_works_for_the_validate_extra(self):
        code, stdout, _ = run(["check", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("from a checkout, pip install '.[validate]'", " ".join(stdout.split()))

    def portal(self, routes):
        routes.setdefault("/robots.txt", ROBOTS_NONE)
        portal = Portal(tls=False, routes=routes)
        self.addCleanup(portal.close)
        return portal, f"http://127.0.0.1:{portal.port}"

    def check(self, base, *extra):
        return run(["check", base + "/", "--allow-private", "--interval", "0", "--out", self.out, *extra])

    def load(self):
        return json.loads((Path(self.out) / "results.json").read_text())

    def test_preflight_writes_three_files_and_prints_the_bound_first(self):
        portal, base = self.portal({"/robots.txt": page(b"User-agent: *\nAllow: /\n", content_type="text/plain"), "/": page()})
        code, out, err = self.check(base, "--vantage", "ci runner")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0], f"Up to 60 requests to {base}, at most one every 0 s to a loopback address, 1 s to any other per origin.")
        self.assertEqual(lines[1:3], ["access.robots: pass", "access.home: pass"])
        self.assertIn("api.platform: fail: No supported platform was detected", out)
        self.assertFalse(document_complete(self.out))  # the platform checks could not run
        self.assertEqual(sorted(p.name for p in Path(self.out).iterdir()), ["report.md", "requests.jsonl", "results.json"])
        document = self.load()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual(document["client"]["vantage"], "ci runner")
        self.assertEqual(portal.paths()[:2], ["/robots.txt", "/"])
        self.assertEqual([f["requests"] for f in document["findings"]][:4], [[1], [2], [2], [3, 4]])  # the home page read twice over; both platform probes

    def test_refused_home_page(self):
        _, base = self.portal({"/": (403, {}, b"")})
        code, out, _ = self.check(base)
        self.assertEqual(code, 0)
        self.assertIn("access.home: refused: The page at the target URL was not read: refused (the portal answered 403)", out)
        document = self.load()
        self.assertFalse(document["run"]["complete"])
        self.assertIn("own browser", (Path(self.out) / "report.md").read_text())

    def test_robots_outcomes(self):
        cases = {
            "refused": ((403, {}, b""), ("refused", None), ("not-tested", "refused-earlier")),
            "unreachable": ((500, {}, b""), ("fail", None), ("not-tested", "robots-unreachable")),
            "disallowed": (page(b"User-agent: *\nDisallow: /\n", content_type="text/plain"), ("pass", None), ("not-tested", "robots-disallowed")),
        }
        for name, (robots, expected_robots, expected_home) in cases.items():
            self.out = str(Path(self.tmp.name) / name)
            portal, base = self.portal({"/robots.txt": robots, "/": page()})
            self.assertEqual(self.check(base)[0], 0, name)
            findings = {f["id"]: (f["status"], f["reason"]) for f in self.load()["findings"]}
            self.assertEqual({k: findings[k] for k in ("access.robots", "access.home")},
                             {"access.robots": expected_robots, "access.home": expected_home}, name)
            self.assertEqual(len(findings), 26, name)  # every check is reported, run or not
            self.assertEqual(portal.paths(), ["/robots.txt"], name)

    def test_non_2xx_home_page_fails(self):
        _, base = self.portal({"/": page(b"gone", status=404)})
        self.check(base)
        home = self.load()["findings"][1]
        self.assertEqual((home["status"], home["evidence"]["status"]), ("fail", 404))

    def test_private_target_without_allow_private_sends_nothing(self):
        portal, base = self.portal({"/": page()})
        code, out, _ = run(["check", base + "/", "--out", self.out])
        self.assertEqual(code, 0)
        self.assertEqual(portal.count(), 0)
        findings = {f["id"]: (f["status"], f["reason"]) for f in self.load()["findings"]}
        self.assertEqual(findings["access.home"], ("not-tested", "blocked"))
        # Nothing was tested, so the run is not complete, and the console says why.
        self.assertFalse(document_complete(self.out))
        self.assertIn("--allow-private", out)
        self.assertIn("Nothing was requested: see the access.home line above for the reason.", out)
        self.assertEqual(code, 0)

    def test_usage_errors_do_not_echo_arguments(self):
        for argv in (
            [],
            ["check"],
            ["check", f"https://e.org/?token={SECRET}", f"--bogus={SECRET}"],
            ["check", "https://e.org/", "--max-requests", SECRET],
            [f"--{SECRET}"],
            ["frobnicate", SECRET],
        ):
            code, out, err = run(argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual((out, err), ("", cli.USAGE_ERROR + "\n"), argv)

    def test_invalid_values_are_reported_without_a_request(self):
        portal, base = self.portal({"/": page()})
        for extra in (["--max-requests", "0"], ["--max-requests", "5000"], ["--allow-origin", "not an origin"],
                      ["--allow-origin", "https://e.org/path"]):
            code, _, err = run(["check", base + "/", "--allow-private", "--out", self.out, *extra])
            self.assertEqual(code, 2, extra)
            self.assertTrue(err.startswith("opendata-agent-check: "), extra)
        for url in ("ftp://e.org/", f"https://exa mple.org/?token={SECRET}", "https://127.1/"):
            code, _, err = run(["check", url, "--out", self.out])
            self.assertEqual(code, 2, url)
            self.assertNotIn(SECRET, err)
        self.assertEqual(portal.count(), 0)
        self.assertFalse(Path(self.out).exists())

    def test_non_finite_interval_is_rejected_before_any_request(self):
        portal, base = self.portal({"/": page()})
        for value in ("nan", "inf", "-inf", "-1"):
            code, _, err = run(["check", base + "/", "--allow-private", "--interval", value, "--out", self.out])
            self.assertEqual(code, 2, value)
        self.assertEqual(portal.count(), 0)

    def test_unusable_ca_file_is_a_plain_error(self):
        portal, base = self.portal({"/": page()})
        bad = Path(self.tmp.name) / "bad.pem"
        bad.write_text("not a certificate")
        for ca in (str(Path(self.tmp.name) / "missing.pem"), str(bad)):
            code, out, err = run(["check", base + "/", "--allow-private", "--out", self.out, "--ca-file", ca])
            self.assertEqual(code, 2, ca)
            self.assertNotIn("Traceback", err)
            self.assertIn("--ca-file", err)
        self.assertEqual(portal.count(), 0)

    def test_any_existing_output_file_stops_the_run_before_a_request(self):
        import os

        portal, base = self.portal({"/": page()})
        victim = Path(self.tmp.name) / "victim.txt"
        victim.write_text("keep me")
        for name in ("report.md", "requests.jsonl", "results.json"):
            out = Path(self.tmp.name) / f"shared-{name}"
            out.mkdir()
            os.symlink(victim, out / name)
            code, _, err = run(["check", base + "/", "--allow-private", "--interval", "0", "--out", str(out)])
            self.assertEqual(code, 2, name)
            self.assertIn("already holds results", err)
        self.assertEqual((victim.read_text(), portal.count()), ("keep me", 0))

    def test_argument_that_is_not_valid_text_is_a_plain_error(self):
        for url in ("https://e.org/\udcff", "https://e.org/?q=\udcfe"):
            code, out, err = run(["check", url, "--out", self.out])
            self.assertEqual(code, 2, ascii(url))
            self.assertNotIn("Traceback", err)
        # A usage error whose message would have to name an argument that is not valid text.
        code, out, err = run(["check", "https://e.org/", "--max-requests", "0", "--out", self.out + "\udcff"])
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)

    def test_unusable_output_directory_is_found_before_any_request(self):
        import os

        portal, base = self.portal({"/": page()})
        a_file = Path(self.tmp.name) / "a-file"
        a_file.write_text("x")
        locked = Path(self.tmp.name) / "locked"
        locked.mkdir()
        os.chmod(locked, 0o500)
        self.addCleanup(os.chmod, locked, 0o700)
        for out in (str(a_file), str(locked / "sub"), str(locked)):
            code, _, err = run(["check", base + "/", "--allow-private", "--interval", "0", "--out", out])
            self.assertEqual(code, 2, out)
            self.assertIn("--out", err)
        self.assertEqual(portal.count(), 0)

    def test_vantage_that_is_not_valid_text_still_writes_all_three_files(self):
        _, base = self.portal({"/": page()})
        code, _, err = self.check(base, "--vantage", "caf\udce9")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(sorted(p.name for p in Path(self.out).iterdir()), ["report.md", "requests.jsonl", "results.json"])
        self.assertGreater((Path(self.out) / "report.md").stat().st_size, 0)

    def test_fast_interval_is_kept_for_loopback_and_recorded(self):
        _, base = self.portal({"/": page()})
        code, out, _ = self.check(base)
        self.assertEqual(code, 0)
        self.assertEqual(self.load()["origins"][base]["min_interval_seconds"], 0)
        self.assertNotIn("were paced at", out)

    def test_fast_interval_is_raised_for_any_other_address_and_said(self):
        # --allow-private no longer changes pacing: only a loopback address does.
        portal = Portal(tls=True, routes={"/robots.txt": ROBOTS_NONE, "/": page()})
        self.addCleanup(portal.close)
        for address in (PUBLIC_IP, "10.0.0.5"):
            wiring = Wiring(names={"portal.test": [address]}, routes={address: portal.port})
            wired = functools.partial(cli.Fetcher, resolver=wiring.resolver, dial=wiring.dial, sleep=wiring.sleep)
            out_dir = f"{self.out}-{address}"
            with mock.patch.object(cli, "Fetcher", wired):
                code, out, err = run(["check", "https://portal.test/", "--interval", "0.1", "--allow-private",
                                      "--ca-file", tls_files()[0], "--out", out_dir])
            self.assertEqual((code, err), (0, ""), address)
            self.assertIn("at most one every 0.1 s to a loopback address, 1 s to any other per origin.", out)
            self.assertIn("Requests to https://portal.test were paced at 1 s, not 0.1 s: its address is not loopback.\n", out)
            document = json.loads((Path(out_dir) / "results.json").read_text())
            self.assertEqual(document["origins"]["https://portal.test"]["min_interval_seconds"], 1.0)
            self.assertEqual(document["run"]["limits"]["min_interval_seconds"], 0.1)
            self.assertTrue(wiring.sleeps and all(0.9 < wait <= 1.0 for wait in wiring.sleeps), wiring.sleeps)

    def test_existing_results_are_not_overwritten(self):
        portal, base = self.portal({"/": page()})
        self.assertEqual(self.check(base)[0], 0)
        before = (Path(self.out) / "results.json").read_text()
        hits = portal.count()
        code, _, err = self.check(base)
        self.assertEqual(code, 2)
        self.assertIn("already holds results", err)
        self.assertEqual(((Path(self.out) / "results.json").read_text(), portal.count()), (before, hits))

    def test_unexpected_failure_prints_a_redacted_line_and_no_traceback(self):
        _, base = self.portal({"/": page()})
        with mock.patch.object(Results, "write", side_effect=RuntimeError(f"disk full writing https://e.org/?token={SECRET}")):
            code, out, err = self.check(base)
        self.assertEqual(code, 1)
        self.assertNotIn(SECRET, out + err)
        self.assertNotIn("Traceback", err)
        self.assertIn("RuntimeError: disk full writing https://e.org/?token=REDACTED", err)

    def test_everything_printed_passes_through_the_redactor(self):
        _, base = self.portal({"/": page()})
        self.out = str(Path(self.tmp.name) / f"run-token={SECRET}")
        code, out, err = self.check(base)
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET, out + err)
        self.assertIn("run-token=REDACTED", out)

    def test_module_entry_point(self):
        import subprocess
        import sys

        root = Path(__file__).resolve().parent.parent
        done = subprocess.run([sys.executable, "-m", "opendata_agent_check", "--version"], capture_output=True, text=True,
                              cwd=root, env={"PYTHONPATH": str(root / "src")})
        self.assertEqual(done.returncode, 0)
        self.assertTrue(done.stdout.startswith("opendata-agent-check "))



class CheckOptions(unittest.TestCase):
    """The options added with layers 1 to 4."""

    def setUp(self):
        from . import fixtures
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.portal = Portal(tls=False, routes={})
        self.addCleanup(self.portal.close)
        self.base = f"http://127.0.0.1:{self.portal.port}"
        self.portal.routes.update(fixtures.ckan_routes(self.base))

    def check(self, name, *extra):
        out = str(Path(self.tmp.name) / name)
        code, stdout, stderr = run(["check", self.base + "/", "--allow-private", "--interval", "0", "--out", out, *extra])
        document = json.loads((Path(out) / "results.json").read_text()) if code == 0 else None
        return code, stdout, stderr, document, out

    def test_the_api_of_a_portal_whose_robots_disallows_it_is_tested_when_asked(self):
        self.portal.routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\nDisallow: /api/\n")
        code, stdout, stderr, document, out = self.check("asked", "--test-disallowed-api")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(stdout.splitlines()[1], "robots.txt will not stop this run's API requests to the portal (--test-disallowed-api). "
                                                 "Use it on a portal you operate, or with its operator's agreement.")
        findings = {finding["id"]: finding for finding in document["findings"]}
        made = findings["access.robots-api"]["evidence"]["made_despite_robots"]
        self.assertEqual((findings["access.robots-api"]["status"], findings["api.platform"]["status"]), ("fail", "pass"))
        self.assertIn(f"- **robots.txt was not followed for {made} API request(s) to the portal**", (Path(out) / "report.md").read_text())
        lines = [json.loads(line) for line in (Path(out) / "requests.jsonl").read_text().splitlines()]
        self.assertEqual(sum(1 for line in lines if line["detail"].startswith("robots.txt disallows this request; it was made as asked")), made)
        # The terminal lists the checks by layer, as the report does: the one judged last is with the other access lines.
        ids = [line.split(":")[0] for line in stdout.splitlines() if line.split(":")[0] in findings]
        self.assertEqual(ids, [f["id"] for f in sorted(document["findings"], key=lambda f: f["layer"])])
        self.assertEqual((document["findings"][-1]["id"], ids.index("access.robots-api") < ids.index("api.platform")),
                         ("access.robots-api", True))
        # Not asked: as before.
        code, stdout, _, document, out = self.check("plain")
        findings = {finding["id"]: finding for finding in document["findings"]}
        self.assertEqual((findings["access.robots-api"]["status"], findings["api.platform"]["reason"]), ("fail", "robots-disallowed"))
        self.assertNotIn("--test-disallowed-api", stdout + (Path(out) / "report.md").read_text() + (Path(out) / "requests.jsonl").read_text())
        # A model's requests follow robots.txt: the task commands do not take the option.
        for command in (["questions", self.base + "/"], ["tasks", self.base + "/", "--questions", "q.json", "--provider", "anthropic", "--model", "m"]):
            code, _, stderr = run(command + ["--allow-private", "--test-disallowed-api"])
            self.assertEqual(code, 2, command[0])

    def test_same_sample_takes_the_directory_a_run_wrote_to(self):
        code, _, _, document, out = self.check("first")
        self.assertEqual(code, 0)
        code, _, stderr, again, _ = self.check("second", "--same-sample", out)
        self.assertEqual((code, stderr), (0, ""))
        self.assertTrue(again["sample"]["reused"])
        self.assertEqual([d["key"] for d in again["sample"]["datasets"]], [d["key"] for d in document["sample"]["datasets"]])
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        code, _, stderr, _, _ = self.check("third", "--same-sample", str(empty))
        self.assertEqual((code, stderr.strip()), (2, "opendata-agent-check: --same-sample: the file could not be read"))
        pipe = Path(self.tmp.name) / "pipe" / "results.json"
        pipe.parent.mkdir()
        os.mkfifo(pipe)  # no writer: opened to block, this would wait for one
        code, _, stderr, _, _ = self.check("fourth", "--same-sample", str(pipe.parent))
        self.assertEqual(code, 2, stderr)

    def test_the_sample_of_an_older_run_whose_target_had_a_query_is_still_reused(self):
        code, _, _, document, out = self.check("old")
        self.assertEqual(code, 0)
        document["run"]["target"] += "?view=REDACTED"  # as a run made before such a URL was refused wrote it
        (Path(out) / "results.json").write_text(json.dumps(document))
        code, stdout, stderr, again, _ = self.check("new", "--same-sample", str(Path(out) / "results.json"))
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual([d["key"] for d in again["sample"]["datasets"]], [d["key"] for d in document["sample"]["datasets"]])
        self.assertTrue(again["sample"]["reused"])

    def test_full_run_writes_valid_results_and_a_layered_report(self):
        code, stdout, stderr, document, out = self.check("a")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual((document["platform"]["name"], len(document["sample"]["datasets"]), len(document["findings"])), ("ckan", 5, 26))
        self.assertIn("api.platform: pass", stdout)
        self.assertIn("pages.json-ld: pass", stdout)
        self.assertIn("\n" + tally(document) + "\nWrote results.json", stdout)
        report = (Path(out) / "report.md").read_text()
        self.assertIn(tally(document), report)
        for heading in ("### 1. Access", "### 2. Catalogue", "### 3. Dataset pages", "### 4. Data API", "## Items that did not pass"):
            self.assertIn(heading, report)
        self.assertIn("- Platform: `ckan`, version `2.11.3` (detected).", report)
        self.assertIn("Sample: 5 of 7 listed datasets, chosen with seed `opendata-agent-check`.", report)
        self.assertEqual(len((Path(out) / "requests.jsonl").read_text().splitlines()), len(self.portal.hits) + sum(
            1 for line in (Path(out) / "requests.jsonl").read_text().splitlines() if not json.loads(line)["sent"]))

    def test_sample_seed_and_same_sample(self):
        _, _, _, first, out = self.check("a", "--sample", "2", "--seed", "x")
        _, _, _, again, _ = self.check("b", "--sample", "2", "--seed", "x")
        _, _, _, other, _ = self.check("c", "--sample", "2", "--seed", "another seed")
        keys = lambda document: [d["key"] for d in document["sample"]["datasets"]]
        self.assertEqual(keys(first), keys(again))
        self.assertNotEqual(keys(first), keys(other))
        code, stdout, _, reused, _ = self.check("d", "--same-sample", str(Path(out) / "results.json"), "--seed", "ignored")
        self.assertEqual((code, keys(reused), reused["sample"]["reused"]), (0, keys(first), True))
        self.assertIn("--seed and --sample were ignored: --same-sample fixes the sample.", stdout)
        _, stdout, _, _, _ = self.check("e", "--same-sample", str(Path(out) / "results.json"))
        self.assertNotIn("were ignored", stdout)

    def test_a_crawl_delay_is_named_as_the_reason_for_a_slower_pace(self):
        robots = self.portal.routes["/robots.txt"]
        self.portal.routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, robots[2] + b"Crawl-delay: 0.05\n")
        code, stdout, _, document, _ = self.check("a", "--sample", "1")
        self.assertEqual(code, 0)
        self.assertIn("were paced at 0.05 s, not 0 s: its robots.txt asks for a crawl delay.", stdout)
        self.assertEqual(document["origins"][self.base]["crawl_delay_seconds"], 0.05)

    def test_named_platform(self):
        code, stdout, _, document, _ = self.check("a", "--platform", "dkan")
        self.assertEqual(code, 0)
        self.assertIn("api.platform: fail: No supported platform was detected: the portal does not answer as DKAN.", stdout)
        self.assertNotIn("/api/3/action/status_show", self.portal.paths())

    def test_bad_option_values_send_nothing(self):
        saved = Path(self.tmp.name) / "saved.json"
        cases = [["--sample", "0"], ["--sample", "21"], ["--sample", "x"], ["--seed", ""], ["--seed", "s" * 101],
                 ["--platform", "socrata"], ["--same-sample", str(Path(self.tmp.name) / "missing.json")]]
        for content in ("{", "[]", json.dumps({"schema_version": "0.1"}), json.dumps({"schema_version": "0.2"})):
            cases.append(("file", content))
        for case in cases:
            if case[0] == "file":
                saved.write_text(case[1])
                case = ["--same-sample", str(saved)]
            code, stdout, stderr, _, _ = self.check("bad", *case)
            self.assertEqual((code, stdout), (2, ""), case)
            self.assertTrue(stderr.startswith("opendata-agent-check:"), case)
        self.assertEqual(self.portal.count(), 0)

    def test_a_dataset_the_earlier_run_could_not_read_is_sampled_afresh_on_replay(self):
        from . import fixtures
        served = self.portal.routes["/api/3/action/package_show"]
        failing = {"on": True}

        def package_show(handler):
            if failing["on"] and "id=air-quality" in handler.path:
                return fixtures.send(handler, 500, {"success": False, "error": {"message": "down"}}, fixtures.CKAN_JSON)
            served(handler)
        self.portal.routes["/api/3/action/package_show"] = package_show
        _, _, _, first, out = self.check("a", "--sample", "7")
        entry = next(d for d in first["sample"]["datasets"] if d["key"] == "air-quality")
        self.assertEqual((entry["found"], entry["distributions"]), (False, []))
        failing["on"] = False
        _, _, _, second, _ = self.check("b", "--same-sample", str(Path(out) / "results.json"))
        entry = next(d for d in second["sample"]["datasets"] if d["found"] and len(d["distributions"]) == 2 and d["key"].endswith("1"))
        downloads = {item["key"] for f in second["findings"] if f["id"] == "api.download" for item in f["items"]}
        self.assertIn(entry["distributions"][0], downloads)

    def test_a_replay_of_a_replay_keeps_the_selection_through_a_failure(self):
        from . import fixtures
        from .fixtures import DATASETS
        transit = next(d for d in DATASETS if d["name"] == "transit")
        parks = next(d for d in DATASETS if d["name"] == "parks")
        served = self.portal.routes["/api/3/action/package_show"]
        failing = {"on": False}

        def package_show(handler):
            if failing["on"]:
                return fixtures.send(handler, 500, {"success": False, "error": {"message": "down"}}, fixtures.CKAN_JSON)
            served(handler)
        self.portal.routes["/api/3/action/package_show"] = package_show
        _, _, _, first, out_a = self.check("a", "--sample", "7")
        # A hand-edited selection: the last transit distribution, and none at all for parks.
        saved = json.loads(json.dumps(first))
        saved["sample"]["datasets"] = [
            dict(d, distributions=[transit["resources"][3]["id"]] if d["key"] == transit["id"] else [])
            for d in saved["sample"]["datasets"] if d["key"] in (transit["id"], parks["id"])]
        chosen = Path(self.tmp.name) / "chosen.json"
        chosen.write_text(json.dumps(saved))
        sample = lambda document: sorted((d["key"], d["distributions"]) for d in document["sample"]["datasets"])
        failing["on"] = True
        _, _, _, second, out_b = self.check("b", "--same-sample", str(chosen))
        self.assertEqual([d["found"] for d in second["sample"]["datasets"]], [False, False])
        failing["on"] = False
        _, _, _, third, _ = self.check("c", "--same-sample", str(Path(out_b) / "results.json"))
        expected = sorted([(transit["id"], [transit["resources"][3]["id"]]), (parks["id"], [])])
        self.assertEqual((sample(second), sample(third)), (expected, expected))

    def test_same_sample_refuses_more_than_a_run_can_sample(self):
        _, _, _, document, _ = self.check("a", "--sample", "1")
        saved = Path(self.tmp.name) / "saved.json"
        entry = document["sample"]["datasets"][0]
        hits = self.portal.count()
        for datasets in ([dict(entry, key=f"set-{n}") for n in range(21)], [dict(entry, distributions=["a", "b", "c", "d"])]):
            saved.write_text(json.dumps(dict(document, sample=dict(document["sample"], datasets=datasets))))
            code, _, stderr, _, _ = self.check("bad", "--same-sample", str(saved))
            self.assertEqual(code, 2)
            self.assertIn("more than a run samples", stderr)
        self.assertEqual(self.portal.count(), hits)

    def test_same_sample_refuses_a_file_without_a_sample_or_with_unsafe_identifiers(self):
        _, _, _, document, _ = self.check("a", "--sample", "1")
        saved = Path(self.tmp.name) / "saved.json"
        hits = self.portal.count()
        for change in (lambda d: d.update(sample=None), lambda d: d["sample"].update(datasets=[]),
                       lambda d: d["sample"]["datasets"][0].update(key="../../admin"),
                       lambda d: d["sample"]["datasets"][0].update(distributions=["a/b"])):
            altered = json.loads(json.dumps(document))
            change(altered)
            saved.write_text(json.dumps(altered))
            code, _, stderr, _, _ = self.check("bad", "--same-sample", str(saved))
            self.assertEqual(code, 2)
            self.assertIn("--same-sample", stderr)
        self.assertEqual(self.portal.count(), hits)

    WARNING = ("A sample of {n} datasets usually needs about {need} requests to the portal, and more where datasets have "
               "several distributions. --max-requests is {budget}: checks may go untested. {advice}")

    def second_line(self, name, *extra):
        code, stdout, _, _, out = self.check(name, *extra)
        self.assertEqual(code, 0)
        lines = stdout.splitlines()
        self.assertTrue(lines[0].startswith("Up to "), lines[0])
        return lines[1], out

    def test_a_sample_the_budget_is_unlikely_to_cover_is_said_first(self):
        line, _ = self.second_line("a", "--sample", "11")
        self.assertEqual(line, self.WARNING.format(n=11, need=64, budget=60, advice="Raise --max-requests or lower --sample."))
        line, _ = self.second_line("b", "--sample", "20", "--max-requests", "99")
        self.assertEqual(line, self.WARNING.format(n=20, need=100, budget=99, advice="Raise --max-requests or lower --sample."))

    def test_a_sample_the_budget_is_likely_to_cover_is_not_warned_of(self):
        for name, extra in (("a", []), ("b", ["--sample", "10"]), ("c", ["--sample", "20", "--max-requests", "100"])):
            with self.subTest(extra=extra):
                line, _ = self.second_line(name, *extra)
                self.assertEqual(line, "access.robots: pass")

    def test_a_reused_sample_is_counted_by_its_own_size(self):
        _, out = self.second_line("a", "--sample", "3")
        saved = str(Path(out) / "results.json")
        line, _ = self.second_line("b", "--same-sample", saved, "--sample", "20", "--max-requests", "32")
        self.assertEqual(line, "access.robots: pass")  # three datasets, not the twenty asked for
        line, _ = self.second_line("c", "--same-sample", saved, "--max-requests", "31")
        self.assertEqual(line, self.WARNING.format(n=3, need=32, budget=31, advice="Raise --max-requests."))

    def test_a_budget_under_any_sample_is_not_told_to_lower_it(self):
        line, _ = self.second_line("a", "--sample", "1", "--max-requests", "23")
        self.assertEqual(line, self.WARNING.format(n=1, need=24, budget=23, advice="Raise --max-requests."))
        line, _ = self.second_line("b", "--sample", "2", "--max-requests", "24")
        self.assertEqual(line, self.WARNING.format(n=2, need=28, budget=24, advice="Raise --max-requests or lower --sample."))

    def test_what_the_run_will_ask_is_flushed_before_it_asks(self):
        class Stream(io.StringIO):
            unflushed = False

            def write(self, text):
                self.unflushed = True
                return super().write(text)

            def flush(self):
                self.unflushed = False

        seen = []

        class Paused:
            def __init__(self, *args):
                pass

            def run(self):
                seen.append((stream.unflushed, stream.getvalue()))

        stream = Stream()
        with mock.patch.object(cli, "Run", Paused), contextlib.redirect_stdout(stream):
            cli.main(["check", self.base + "/", "--allow-private", "--out", str(Path(self.tmp.name) / "a"), "--sample", "11"])
        (unflushed, text), = seen
        self.assertFalse(unflushed)
        self.assertEqual(len(text.splitlines()), 2)
        self.assertIn("A sample of 11 datasets", text)



class McpOptions(Cli):
    """`--mcp` and `--mcp-hide-path`."""

    def served(self, path="/mcp", **switches):
        from .mcp_fake import McpFake
        self.fake = McpFake(**switches)
        return self.portal({"/": page(), path: self.fake.route})

    def test_list_only_run(self):
        portal, base = self.served(session=True)
        code, stdout, stderr = self.check(base, "--mcp", base + "/mcp")
        self.assertEqual((code, stderr), (0, ""))
        self.assertTrue(stdout.startswith(f"Up to 140 requests to {base}, and to the MCP endpoint on {base}, at most one every "), stdout)
        for line in ("mcp.connect: pass", "mcp.tools: pass", "mcp.robots: pass"):
            self.assertIn(line, stdout.splitlines())
        self.assertIn("mcp.write-tools: fail: 1 of 7 tools listed", stdout)
        document = self.load()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual((document["schema_version"], document["mcp"]["endpoint"]["path"], document["mcp"]["teardown"]),
                         ("0.5", "/mcp", "ended"))
        self.assertEqual(document["run"]["limits"]["request_upper_bound"], 140)
        self.assertEqual(self.fake.calls(), [])
        self.assertNotIn("/mcp", stdout.replace("/mcp-", ""))
        log = [json.loads(line) for line in (Path(self.out) / "requests.jsonl").read_text().splitlines()]
        self.assertEqual([entry["purpose"] for entry in log if entry["purpose"].startswith("mcp:")],
                         ["mcp:initialize", "mcp:notifications/initialized", "mcp:tools/list", "mcp:session-end"])
        self.assertEqual({entry["url"] for entry in log if entry["purpose"].startswith("mcp:")}, {base + "/mcp-endpoint"})
        self.assertIn("### 5. MCP server", (Path(self.out) / "report.md").read_text())

    def test_a_hidden_path_is_not_printed(self):
        portal, base = self.served(path="/hooks/PathToken-Zq81/mcp")
        code, stdout, stderr = self.check(base, "--mcp", base + "/hooks/PathToken-Zq81/mcp", "--mcp-hide-path")
        self.assertEqual((code, stderr), (0, ""))
        self.assertIn("mcp.connect: pass", stdout)
        everything = stdout + "".join((Path(self.out) / name).read_text() for name in ("results.json", "requests.jsonl", "report.md"))
        self.assertNotIn("PathToken", everything)
        self.assertEqual(self.load()["mcp"]["endpoint"]["path"], None)

    def test_options_that_cannot_be_used_send_nothing(self):
        portal, base = self.served()
        cases = {
            "--mcp-hide-path needs --mcp": ["--mcp-hide-path"],
            "same address": ["--mcp", base + "/"],
            "only http and https": ["--mcp", "ftp://127.0.0.1/mcp"],
            "no host": ["--mcp", "http:///mcp"],
        }
        for message, extra in cases.items():
            with self.subTest(message=message):
                code, stdout, stderr = self.check(base, *extra)
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn(message, stderr)
        # Plain http is only for a private test target.
        code, stdout, stderr = run(["check", "https://example.com/", "--out", self.out, "--mcp", "http://example.com/mcp"])
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("plain http MCP endpoint", stderr)
        self.assertEqual((portal.hits, Path(self.out).exists()), ([], False))

    def test_a_sample_is_not_reused_for_a_portal_under_another_path(self):
        from . import fixtures
        portal, base = self.served()
        portal.routes.update(fixtures.ckan_routes(base))
        portal.routes.update(fixtures.under("/data", fixtures.ckan_routes, base))
        first = str(Path(self.tmp.name) / "under")
        self.assertEqual(run(["check", base + "/data/", "--allow-private", "--interval", "0", "--out", first, "--sample", "2"])[0], 0)
        saved = str(Path(first) / "results.json")
        self.assertEqual(json.loads(Path(saved).read_text())["platform"]["base_path"], "/data")
        code, _, stderr = self.check(base, "--same-sample", saved)
        self.assertEqual((code, stderr), (2, "opendata-agent-check: --same-sample: that run was of a portal under another path of this host\n"))
        self.assertFalse((Path(self.out) / "results.json").exists())
        again = str(Path(self.tmp.name) / "again")
        code, _, stderr = run(["check", base + "/data/", "--allow-private", "--interval", "0", "--out", again, "--same-sample", saved])
        self.assertEqual((code, stderr, json.loads((Path(again) / "results.json").read_text())["sample"]["reused"]), (0, "", True))

    def test_a_sample_is_reused_from_a_file_of_the_earlier_schema(self):
        from . import fixtures
        portal, base = self.served()
        portal.routes.update(fixtures.ckan_routes(base))
        portal.routes["/mcp"] = self.fake.route
        self.assertEqual(self.check(base, "--mcp", base + "/mcp", "--sample", "2")[0], 0)
        current = self.load()
        earlier = {key: value for key, value in current.items() if key not in ("mcp", "tasks")}
        earlier["schema_version"] = "0.2"
        earlier["platform"] = {key: value for key, value in earlier["platform"].items() if key != "base_path"}  # 0.5's
        earlier["findings"] = [finding for finding in earlier["findings"] if not finding["id"].startswith("mcp.")]
        self.assertEqual(validate(earlier, load_schema("0.2")), [])
        old = Path(self.tmp.name) / "old"
        old.mkdir()
        (old / "results.json").write_text(json.dumps(earlier))
        # ... and of the schema just before, which had no word for the path a portal is under: it was of the root.
        before = dict(current, schema_version="0.4", platform={k: v for k, v in current["platform"].items() if k != "base_path"})
        self.assertEqual(validate(before, load_schema("0.4")), [])
        (old / "before.json").write_text(json.dumps(before))
        for name, source in (("from-old", old / "results.json"), ("from-before", old / "before.json"),
                             ("from-new", Path(self.out) / "results.json")):
            with self.subTest(name=name):
                out = str(Path(self.tmp.name) / name)
                code, _, stderr = run(["check", base + "/", "--allow-private", "--interval", "0", "--out", out,
                                       "--same-sample", str(source), "--mcp", base + "/mcp"])
                self.assertEqual((code, stderr), (0, ""))
                again = json.loads((Path(out) / "results.json").read_text())
                self.assertEqual((again["sample"]["reused"], [d["key"] for d in again["sample"]["datasets"]]),
                                 (True, [d["key"] for d in current["sample"]["datasets"]]))
        # compare: the earlier file has no MCP check, which is coverage and not a change.
        code, stdout, stderr = run(["compare", str(old), str(Path(self.tmp.name) / "from-old")])
        self.assertEqual((code, stderr), (0, ""))
        self.assertIn("only one run checked an MCP server", stdout)
        self.assertIn("different schema versions (0.2 and 0.5)", stdout)
        self.assertIn("mcp.connect: not run -> pass [only one run made this check]", stdout)
        self.assertIn("Findings that changed: 0", stdout)

    def profile_file(self, name="profile.json", **changes):
        from .test_mcp_broker import document
        path = Path(self.tmp.name) / name
        path.write_text(json.dumps(document(**changes)))
        return str(path)

    def test_a_paired_profile_is_judged_and_only_its_tools_are_called(self):
        portal, base = self.served()
        code, stdout, stderr = self.check(base, "--mcp", base + "/mcp", "--profile", self.profile_file(notes="PROFILESECRET-1"))
        self.assertEqual((code, stderr), (0, ""))
        self.assertIn("mcp.profile: pass", stdout.splitlines())
        # The plain test portal has no datasets to ask about: the walk comes to one search, with the fixed word.
        self.assertEqual(self.fake.calls(), [("search_datasets", {"keyword": "data"})])
        self.assertIn("mcp.search: pass", stdout.splitlines())
        document = self.load()
        self.assertEqual(validate(document, load_schema()), [])
        self.assertEqual((document["mcp"]["profile"]["name"], document["mcp"]["profile"]["version"], document["mcp"]["profile"]["tools"]),
                         ("demo", "1", 4))
        everything = stdout + "".join((Path(self.out) / name).read_text() for name in ("results.json", "requests.jsonl", "report.md"))
        for text in ("PROFILESECRET", "profile.json"):
            self.assertNotIn(text, everything)
        # Without a profile the finding does not apply, and says that nothing may be called.
        out = str(Path(self.tmp.name) / "plain")
        code, stdout, _ = run(["check", base + "/", "--allow-private", "--interval", "0", "--out", out, "--mcp", base + "/mcp"])
        self.assertIn("mcp.profile: not-applicable: No profile was paired", stdout)

    def test_another_profile_is_a_difference_in_coverage(self):
        portal, base = self.served()
        outs = []
        for version in ("1", "2"):
            out = str(Path(self.tmp.name) / f"v{version}")
            code, _, stderr = run(["check", base + "/", "--allow-private", "--interval", "0", "--out", out, "--mcp", base + "/mcp",
                                   "--profile", self.profile_file(f"p{version}.json", version=version)])
            self.assertEqual((code, stderr), (0, ""))
            outs.append(out)
        code, stdout, _ = run(["compare", *outs])
        self.assertEqual(code, 0)
        self.assertIn("the runs used different MCP profiles", stdout)
        self.assertIn("Findings that changed: 0", stdout)

    def test_a_profile_that_cannot_be_used_sends_nothing(self):
        portal, base = self.served()
        bad = Path(self.tmp.name) / "bad.json"
        cases = {"--profile needs --mcp": (self.profile_file(), False)}
        for words, content in (("could not be read", None), ("strict JSON", "{SECRET-CONTENT"), ("format", '{"format": "SECRET-CONTENT"}'),
                               ("between 1 and 100", json.dumps({"format": "opendata-agent-check/mcp-profile/1", "name": "n",
                                                                 "version": "1", "tools": {}}))):
            path = Path(self.tmp.name) / f"bad-{len(cases)}.json"
            if content is not None:
                path.write_text(content)
            cases[words] = (str(path), True)
        for words, (path, with_mcp) in cases.items():
            with self.subTest(words=words):
                code, stdout, stderr = self.check(base, *(["--mcp", base + "/mcp"] if with_mcp else []), "--profile", path)
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn(words, stderr)
                self.assertNotIn("SECRET-CONTENT", stderr)
        self.assertEqual((portal.hits, Path(self.out).exists(), bad.exists()), ([], False, False))


if __name__ == "__main__":
    unittest.main()
