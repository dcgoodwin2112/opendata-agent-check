#!/usr/bin/env python3
"""Reverse-mutation check: each mutation in tests/mutations.json must make its tests fail.

Each mutation is applied to a temporary copy of `src`, `tests`, `docs` and `tools`, so the working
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


def copy_tree(tmp):
    """What a test may read: a file missing from the copy fails its test under every mutation, which then all read as killed."""
    for name in ("src", "tests", "docs", "tools", "pyproject.toml"):
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(source, Path(tmp) / name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy(source, Path(tmp) / name)


def check(mutation):
    """Return "killed", "SURVIVED" or "BROKEN" for one mutation."""
    original = (ROOT / mutation["file"]).read_text()
    if original.count(mutation["old"]) != 1:
        return "BROKEN"
    with tempfile.TemporaryDirectory(prefix="oac-mut-") as tmp:
        copy_tree(tmp)
        mutated = original.replace(mutation["old"], mutation["new"])
        try:
            compile(mutated, mutation["file"], "exec")
        except SyntaxError:
            return "BROKEN"  # a mutation that does not compile proves nothing about the tests
        (Path(tmp) / mutation["file"]).write_text(mutated)
        return "killed" if run_tests(tmp, mutation.get("tests", [])) != 0 else "SURVIVED"


def changed_since(ref, mutations) -> set:
    """Ids of the mutations a change since `ref` can have affected: those of a
    source file that changed, those whose tests changed, and those that are new
    or were rewritten."""
    git = lambda *args: subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    files = set(git("diff", "--name-only", ref).split())
    try:
        before = {m["id"]: m for m in json.loads(git("show", f"{ref}:tests/mutations.json"))}
    except (subprocess.CalledProcessError, ValueError):
        before = {}
    tests_changed = any(name.startswith("tests/") for name in files)
    return {m["id"] for m in mutations if m["file"] in files or before.get(m["id"]) != m
            # no tests named means the whole suite: any change under tests/ can have affected it
            or (any(module.replace(".", "/") + ".py" in files for module in m["tests"]) if m.get("tests") else tests_changed)}


def main(argv):
    mutations = json.loads((ROOT / "tests" / "mutations.json").read_text())
    if argv[:1] == ["--changed"]:
        # For work in progress: `--changed [REF]` (default HEAD). The full set is run before a stage's last commit.
        only = changed_since(argv[1] if len(argv) > 1 else "HEAD", mutations)
        if not only:
            print("mutations: nothing changed")
            return 0
    else:
        only = set(argv)
    ids = [m["id"] for m in mutations]
    if len(ids) != len(set(ids)):
        print("duplicate mutation ids")
        return 2
    unknown = sorted(only - set(ids))
    if unknown:  # an id that matches nothing would otherwise be a run of nothing, reported as a pass
        print(f"no such mutation: {', '.join(unknown[:5])}")
        return 2
    chosen = [m for m in mutations if not only or m["id"] in only]
    with tempfile.TemporaryDirectory(prefix="oac-mut-") as tmp:
        copy_tree(tmp)  # the baseline runs where the mutants do, so a suite that only passes in the checkout is caught here
        if run_tests(tmp, []) != 0:
            print("baseline suite fails in a copy of src, tests, docs and tools; fix it before mutating")
            return 2
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        # Any failure reads as killed, so each set of tests a mutation names must pass unmutated when run as the
        # mutation runs it: a module that is misspelt, gone, or fails on its own would kill whatever it was given.
        named = sorted({tuple(m["tests"]) for m in chosen if m.get("tests")})
        with tempfile.TemporaryDirectory(prefix="oac-mut-") as tmp:
            copy_tree(tmp)
            failing = [" ".join(tests) for tests, code in zip(named, pool.map(lambda tests: run_tests(tmp, list(tests)), named)) if code != 0]
        if failing:
            print(f"tests named by a mutation fail with nothing mutated: {'; '.join(failing[:5])}")
            return 2
        outcomes = list(pool.map(check, chosen))
    for mutation, outcome in zip(chosen, outcomes):
        print(f"{outcome:<8} {mutation['id']}")
    killed = outcomes.count("killed")
    print(f"mutations: {killed}/{len(chosen)} killed")
    return 0 if killed == len(chosen) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
