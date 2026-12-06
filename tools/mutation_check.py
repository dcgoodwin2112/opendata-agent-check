#!/usr/bin/env python3
"""Reverse-mutation check: each mutation in tests/mutations.json must make its tests fail."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_tests(modules):
    cmd = [sys.executable, "-m", "unittest"]
    cmd += modules if modules else ["discover", "-s", "tests", "-t", "."]
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600).returncode


def main(argv):
    only = set(argv)
    mutations = json.loads((ROOT / "tests" / "mutations.json").read_text())
    ids = [m["id"] for m in mutations]
    if len(ids) != len(set(ids)):
        print("duplicate mutation ids")
        return 2
    if run_tests([]) != 0:
        print("baseline suite fails; fix it before mutating")
        return 2
    survivors, broken = [], []
    for m in mutations:
        if only and m["id"] not in only:
            continue
        path = ROOT / m["file"]
        original = path.read_text()
        if original.count(m["old"]) != 1:
            broken.append(m["id"])
            print(f"BROKEN   {m['id']}: 'old' text occurs {original.count(m['old'])} times in {m['file']}")
            continue
        try:
            path.write_text(original.replace(m["old"], m["new"]))
            killed = run_tests(m.get("tests", [])) != 0
        finally:
            path.write_text(original)
        print(f"{'killed  ' if killed else 'SURVIVED'} {m['id']}")
        if not killed:
            survivors.append(m["id"])
    total = len(mutations) if not only else len(only)
    print(f"mutations: {total - len(survivors) - len(broken)}/{total} killed")
    return 1 if survivors or broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
