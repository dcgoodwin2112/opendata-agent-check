#!/usr/bin/env python3
"""Which checks a set of runs exercised: for each check, the statuses it reached across the runs given, and the
checks that never passed or never failed in any of them.

    python3 tools/coverage_table.py RUN_DIR [RUN_DIR ...]

For the local test sites (docs/local-dkan.md, docs/local-ckan.md): the runs of their states together should bring
every check to `pass` in one run and to `fail` in another. Reads each run's results.json; nothing is requested.
"""

import json
import pathlib
import sys

ORDER = ("pass", "fail", "not-applicable", "not-tested", "refused")


def table(runs) -> tuple:
    """({check: {status: [run names]}}, [never passed], [never failed]) for {run name: results document}."""
    reached = {}
    for name, document in runs.items():
        for finding in document["findings"]:
            reached.setdefault(finding["id"], {}).setdefault(finding["status"], []).append(name)
    return (reached, [check for check, found in reached.items() if "pass" not in found],
            [check for check, found in reached.items() if "fail" not in found])


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 2
    runs = {}
    for given in argv:
        path = pathlib.Path(given)
        runs[path.name] = json.loads((path / "results.json").read_text(encoding="utf-8"))
    reached, never_passed, never_failed = table(runs)
    print("| Check | " + " | ".join(ORDER) + " |")
    print("|---|" + "---|" * len(ORDER))
    for check, found in reached.items():
        print(f"| `{check}` | " + " | ".join(str(len(found.get(status, []))) if status in found else "" for status in ORDER) + " |")
    print(f"\n{len(runs)} runs, {len(reached)} checks.")
    print("Never passed: " + (", ".join(never_passed) or "none"))
    print("Never failed: " + (", ".join(never_failed) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
