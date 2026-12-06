#!/usr/bin/env python3
"""Reverse-mutation check: each mutation in tests/mutations.json must make its tests fail.

Each mutation is applied to a temporary copy of `src` and `tests`, so the working
tree is never changed and mutations run in parallel.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_tests(root, modules):
    cmd = [sys.executable, "-m", "unittest"]
    cmd += modules if modules else ["discover", "-s", "tests", "-t", "."]
    return subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=900).returncode


def check(mutation):
    """Return "killed", "SURVIVED" or "BROKEN" for one mutation."""
    original = (ROOT / mutation["file"]).read_text()
    if original.count(mutation["old"]) != 1:
        return "BROKEN"
    with tempfile.TemporaryDirectory(prefix="oac-mut-") as tmp:
        for name in ("src", "tests", "pyproject.toml"):
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, Path(tmp) / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy(source, Path(tmp) / name)
        mutated = original.replace(mutation["old"], mutation["new"])
        try:
            compile(mutated, mutation["file"], "exec")
        except SyntaxError:
            return "BROKEN"  # a mutation that does not compile proves nothing about the tests
        (Path(tmp) / mutation["file"]).write_text(mutated)
        return "killed" if run_tests(tmp, mutation.get("tests", [])) != 0 else "SURVIVED"


def main(argv):
    only = set(argv)
    mutations = json.loads((ROOT / "tests" / "mutations.json").read_text())
    ids = [m["id"] for m in mutations]
    if len(ids) != len(set(ids)):
        print("duplicate mutation ids")
        return 2
    if run_tests(ROOT, []) != 0:
        print("baseline suite fails; fix it before mutating")
        return 2
    chosen = [m for m in mutations if not only or m["id"] in only]
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        outcomes = list(pool.map(check, chosen))
    for mutation, outcome in zip(chosen, outcomes):
        print(f"{outcome:<8} {mutation['id']}")
    killed = outcomes.count("killed")
    print(f"mutations: {killed}/{len(chosen)} killed")
    return 0 if killed == len(chosen) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
