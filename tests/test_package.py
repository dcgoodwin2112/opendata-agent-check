import ast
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
    def test_repository_url_matches_distribution(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(opendata_agent_check.REPOSITORY_URL, "https://github.com/dcgoodwin2112/portalscope")
        self.assertEqual(project["urls"]["Repository"], opendata_agent_check.REPOSITORY_URL)
        self.assertIn(f"(+{opendata_agent_check.REPOSITORY_URL})", opendata_agent_check.USER_AGENT)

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
                    # The one optional dependency (the validate extra): in one module, and only inside a function,
                    # so that importing the package never needs it.
                    if path.name == "dcatus.py" and m.group(1) in ("jsonschema", "referencing") and line.startswith("        "):
                        continue
                    self.assertIn(m.group(1), allowed, f"{path.name}: {line.strip()}")

    def test_only_the_fetcher_and_the_net_policy_touch_the_network(self):
        # Every request goes through Fetcher: no other module may import a network library.
        network = {"socket", "ssl", "http", "urllib.request", "urllib3", "requests", "httpx", "ftplib", "smtplib",
                   "asyncio", "socketserver", "xmlrpc", "telnetlib", "poplib", "imaplib", "subprocess"}
        package = ROOT / "src" / "opendata_agent_check"
        files = sorted(package.rglob("*.py"))
        self.assertGreater(len(files), 10)
        for path in files:
            tree = ast.parse(path.read_text())
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names |= {node.module} | {f"{node.module}.{alias.name}" for alias in node.names}
            used = {name for name in names if name in network or name.split(".")[0] in network - {"urllib.request"}}
            if path.name in ("fetcher.py", "netpolicy.py") and path.parent == package:
                continue
            allowed = {"ssl"} if path.name == "cli.py" else set()  # cli names ssl.SSLError for a bad --ca-file
            if path.name == "mcpstdio.py" and path.parent == package:
                allowed = {"subprocess"}  # the one module that starts the operator's MCP program; it opens no connection
            self.assertEqual(used - allowed, set(), path.name)

