import contextlib
import io
import re
import tomllib
import unittest
from pathlib import Path

import opendata_agent_check
from opendata_agent_check import cli

ROOT = Path(__file__).resolve().parent.parent


class Package(unittest.TestCase):
    def test_version_is_semver_and_in_user_agent(self):
        self.assertRegex(opendata_agent_check.__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(
            opendata_agent_check.USER_AGENT,
            f"opendata-agent-check/{opendata_agent_check.__version__} (+{opendata_agent_check.REPOSITORY_URL})",
        )

    def test_entry_point_and_core_has_no_dependencies(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["scripts"]["opendata-agent-check"], "opendata_agent_check.cli:main")
        self.assertEqual(project["dependencies"], [])
        self.assertEqual(project["requires-python"], ">=3.11")

    def test_version_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertTrue(re.fullmatch(r"opendata-agent-check \d+\.\d+\.\d+\n", out.getvalue()))

    def test_core_imports_only_standard_library(self):
        import sys

        allowed = set(sys.stdlib_module_names) | {"opendata_agent_check"}
        for path in (ROOT / "src" / "opendata_agent_check").rglob("*.py"):
            for line in path.read_text().splitlines():
                m = re.match(r"\s*(?:from|import)\s+([A-Za-z_][\w]*)", line)
                if m and not line.lstrip().startswith(("from .", "import .")):
                    self.assertIn(m.group(1), allowed, f"{path.name}: {line.strip()}")
