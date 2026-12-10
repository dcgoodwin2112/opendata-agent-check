"""Phase 2, stage 8: the layer 5 check that CI runs with the installed wheel (C15), run here against the source tree."""

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.name == "posix", "the script is a POSIX shell script")
class WheelCheck(unittest.TestCase):
    def launchers(self, directory):
        """Stand-ins for an installed copy's `bin`: the tool and its interpreter, on the source tree."""
        source = ROOT / "src"
        for name, arguments in (("opendata-agent-check", "-m opendata_agent_check"), ("python", "")):
            path = Path(directory) / name
            path.write_text(f'#!/bin/sh\nPYTHONPATH={shlex.quote(str(source))} exec {shlex.quote(sys.executable)} {arguments} "$@"\n')
            path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def test_list_only_and_both_shipped_profiles_against_the_fake_servers(self):
        with tempfile.TemporaryDirectory() as directory:
            self.launchers(directory)
            done = subprocess.run(["bash", str(ROOT / "tools" / "wheel_mcp_check.sh"), directory], capture_output=True, text=True,
                                  timeout=120, env=dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("layer 5: list-only and both shipped profiles as expected", done.stdout)

    def test_the_script_counts_calls_at_the_server_and_fails_when_they_differ(self):
        script = (ROOT / "tools" / "wheel_mcp_check.sh").read_text()
        with tempfile.TemporaryDirectory() as directory:
            self.launchers(directory)
            wrong = Path(directory) / "wrong.sh"
            wrong.write_text(script.replace("check dkan dkan_mcp_server 16", "check dkan dkan_mcp_server 15")
                             .replace('root="$(cd "$(dirname "$0")/.." && pwd)"', f"root={shlex.quote(str(ROOT))}"))
            done = subprocess.run(["bash", str(wrong), directory], capture_output=True, text=True, timeout=120,
                                  env=dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("dkan: the server received 16 tool calls, not 15", done.stderr)

    def test_the_task_run_on_both_fixtures_is_the_expected_table(self):
        """T15 and T17: questions written, asked of a scripted model in four conditions, and compared with the tables."""
        with tempfile.TemporaryDirectory() as directory:
            self.launchers(directory)
            done = subprocess.run(["bash", str(ROOT / "tools" / "wheel_tasks_check.sh"), directory], capture_output=True, text=True,
                                  timeout=180, env=dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("layer 6: both fixture portals gave the expected tables", done.stdout)

    def test_the_validation_protocols_commands_print_the_expected_lines(self):
        """Phase 4, V10 and V1: the fixture's states, one questions file, four runs, the compares and the exposure reader."""
        with tempfile.TemporaryDirectory() as directory:
            self.launchers(directory)
            env = dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}")
            done = subprocess.run(["bash", str(ROOT / "tools" / "validation_check.sh"), directory], capture_output=True, text=True,
                                  timeout=300, env=env)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("validation: the protocol's commands printed the expected lines", done.stdout)
            # And it fails when a line differs: the expected file is what is checked, not that the commands ran.
            script = (ROOT / "tools" / "validation_check.sh").read_text()
            wrong = Path(directory) / "wrong.sh"
            wrong.write_text(script.replace('root="$(cd "$(dirname "$0")/.." && pwd)"', f"root={shlex.quote(str(ROOT))}")
                             .replace("serve llms\nrun llms", "serve bare\nrun llms"))
            self.assertNotEqual(wrong.read_text(), script)
            done = subprocess.run(["bash", str(wrong), directory], capture_output=True, text=True, timeout=300, env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("validation: what the commands printed is not tests/fixtures_expected/validation.txt", done.stderr)
        self.assertIn("-  access.llms-txt: fail -> pass", done.stderr)
        expected = (ROOT / "tests" / "fixtures_expected" / "validation.txt").read_text()
        # What the expected lines must hold for the check to mean anything: one finding per state, the same
        # questions in every run (the script asserts it), and an exposure that tells the states apart.
        self.assertEqual(expected.count("Findings that changed: 1"), 2)
        self.assertIn("  access.api-link: fail -> pass", expected)
        self.assertIn("== exposure: llms, /llms.txt\nTrials that asked the portal for this path, of the trials made:\n"
                      "  alone: 0 of 28 (0 request(s), 0 answered 200)\n  fetch: 28 of 28 (28 request(s), 28 answered 200)", expected)
        self.assertIn("== exposure: home, /llms.txt\nTrials that asked the portal for this path, of the trials made:\n"
                      "  alone: 0 of 28 (0 request(s), 0 answered 200)\n  fetch: 28 of 28 (28 request(s), 0 answered 200)", expected)

    def test_the_tables_tell_the_conditions_apart(self):
        import json

        sys.path.insert(0, str(ROOT / "tools"))
        try:
            import tasks_table
        finally:
            sys.path.pop(0)
        for platform in ("dkan", "ckan"):
            expected = json.loads((ROOT / "tests" / "fixtures_expected" / f"tasks-{platform}.json").read_text())
            self.assertEqual((expected["conditions"], expected["skipped"], expected["ended"], expected["model_requests_written"]),
                             ({"alone": True, "fetch": True, "fetch-guided": True, "mcp": True}, 0, None, None))
            self.assertTrue(len(expected["trials"]) >= 14)
            for question, conditions in expected["trials"].items():
                # By question, and no two conditions with the same row: a record that swapped two conditions, or
                # two questions, is another table.
                rows = [json.dumps(conditions[name]) for name in tasks_table.CONDITIONS]
                self.assertEqual(len(set(rows)), 4, (platform, question))
                self.assertEqual(conditions["alone"], [["no-answer", None, 0]])
                self.assertEqual(conditions["fetch"][0][2], 2)
                self.assertEqual(conditions["fetch-guided"], [["wrong", None, 1]])
                self.assertEqual(conditions["mcp"][0][2], 3)
            outcomes = {conditions["fetch"][0][0] for conditions in expected["trials"].values()}
            self.assertEqual(outcomes, {"correct", "wrong"})  # some graded right and some wrong, so a swap of two questions shows
        made = tasks_table.script({"questions": [{"id": "q1", "inputs": {"resource": "r"}}]}, "ckan")
        self.assertEqual(made["trials"]["q1"]["fetch-guided"][0]["calls"][0]["arguments"],
                         {"url": "/api/3/action/datastore_search?resource_id=r&limit=1"})
        # A question over several datasets names no one table: it has no steps of its own, and the default declines.
        several = tasks_table.script({"questions": [{"id": "q2", "inputs": {"datasets": ["a", "b"], "column": "c"}}]}, "dkan")
        self.assertEqual((several["trials"], several["default"]), ({}, [{"text": "NO ANSWER"}]))

    def test_the_task_script_fails_when_the_table_differs(self):
        script = (ROOT / "tools" / "wheel_tasks_check.sh").read_text()
        with tempfile.TemporaryDirectory() as directory:
            self.launchers(directory)
            wrong = Path(directory) / "wrong.sh"
            # The model's script is changed (mcp answers as fetch-guided does): the run is no longer the table.
            changed = Path(directory) / "tasks_table.py"
            changed.write_text((ROOT / "tools" / "tasks_table.py").read_text().replace(
                '{"name": "sample_rows", "arguments": {"resource": table}}]}, {"answer": "7"}]}',
                '{"name": "sample_rows", "arguments": {"resource": table}}]}, {"answer": "8"}]}'))
            wrong.write_text(script.replace('root="$(cd "$(dirname "$0")/.." && pwd)"', f"root={shlex.quote(str(ROOT))}")
                             .replace('"$root/tools/tasks_table.py" script', f"{shlex.quote(str(changed))} script"))
            done = subprocess.run(["bash", str(wrong), directory], capture_output=True, text=True, timeout=180,
                                  env=dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("dkan: the run is not the expected table; these differ: trials", done.stderr)

    def test_the_fixture_portal_says_how_it_is_used(self):
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "fixture_portal.py"), "dkan", "8765", "other"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (2, "usage: fixture_portal.py dkan|ckan PORT [mcp] [bare|anchor|llms|home|home-compact|home-dkan]   (a state is for dkan only)"))
        refused = subprocess.run([sys.executable, str(ROOT / "tools" / "fixture_portal.py"), "ckan", "8765", "mcp", "bare"],
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(refused.returncode, 2)

    def test_the_fixture_portal_starts_in_each_state_and_names_it(self):
        from tests import fixtures
        for state in [name for name in fixtures.DKAN_STATES if name]:
            served = subprocess.Popen([sys.executable, str(ROOT / "tools" / "fixture_portal.py"), "dkan", "0", state],
                                      stdout=subprocess.PIPE, text=True)
            try:
                line = served.stdout.readline().strip()
                self.assertRegex(line, rf"^dkan fixture portal \({state}\) at http://127\.0\.0\.1:\d+/ \(Ctrl-C to stop\)$")
                with urllib.request.urlopen(line.split(" at ")[1].split(" ")[0] + "api/1", timeout=10) as answer:
                    body = answer.read()
                wanted = fixtures.DKAN_API_STOCK if state == "home-dkan" else json.dumps(
                    fixtures.DKAN_LINKED.get(state, fixtures.DKAN_API_STUB)).encode()
                self.assertEqual(body, wanted, state)
            finally:
                served.terminate()
                served.wait(timeout=10)
                served.stdout.close()


if __name__ == "__main__":
    unittest.main()
