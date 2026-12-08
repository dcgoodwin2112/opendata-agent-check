"""Phase 2, stage 8: the layer 5 check that CI runs with the installed wheel (C15), run here against the source tree."""

import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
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

    def test_the_fixture_portal_says_how_it_is_used(self):
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "fixture_portal.py"), "dkan", "8765", "other"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (2, "usage: fixture_portal.py dkan|ckan PORT [mcp]"))


if __name__ == "__main__":
    unittest.main()
