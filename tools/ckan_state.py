#!/usr/bin/env python3
"""Put the local CKAN test site (docs/local-ckan.md) into a state, one thing at a time, so that two runs differ by a
change that is known.

    python3 tools/ckan_state.py NAME=VALUE [NAME=VALUE ...]

    robots=stock        CKAN's own robots.txt: `Disallow: /api/` and `Crawl-Delay: 10` for every agent
    robots=open         stock without those two lines
    robots=FILE         stock, and the lines of FILE that are not comments, in the group for every agent
                        (a robots-draft.txt that `suggest` wrote)
    llms=off | on | FILE      no llms.txt; a short one written here; a copy of FILE without its comment lines
    data-json=off | FILE      no /data.json; FILE served there (the data.json tools/ckan_fed_sample.py wrote)

The site's proxy serves a file placed in /usr/share/nginx/sample in place of CKAN's answer for these three
addresses, and CKAN's answer where there is none. Only that directory of the container `oac-ckan-nginx-1` is touched.
"""

import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from dkan_state import into_star_group, rules  # noqa: E402

PROXY, CKAN, FOLDER = "oac-ckan-nginx-1", "oac-ckan-ckan-1", "/usr/share/nginx/sample"
LLMS = """# Department of Examples open data (sample)

> Sample data for testing: the department, its bureaus and every row are invented.

## API

- [Search the datasets](/api/3/action/package_search?q=WORD&rows=10)
- [Catalogue](/data.json): every dataset, as DCAT-US 1.1
"""
CLOSED = ("disallow: /api/", "crawl-delay:")


def docker(*arguments) -> str:
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"docker {' '.join(arguments[:2])}: {done.stderr.strip()[-400:]}")
    return done.stdout


def opened(stock) -> str:
    return "".join(row for row in stock.splitlines(True) if not row.strip().lower().startswith(CLOSED))


def put(name, text):
    with tempfile.TemporaryDirectory() as parent:
        path = pathlib.Path(parent) / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o644)
        docker("cp", str(path), f"{PROXY}:{FOLDER}/{name}")


def main(argv) -> int:
    if not argv or any("=" not in pair for pair in argv):
        print(__doc__)
        return 2
    for name, value in (pair.split("=", 1) for pair in argv):
        if name == "robots":
            if value == "stock":
                docker("exec", PROXY, "rm", "-f", f"{FOLDER}/robots.txt")
            else:
                stock = docker("exec", CKAN, "python3", "-c",
                               "import urllib.request; print(urllib.request.urlopen('http://localhost:5000/robots.txt').read().decode(), end='')")
                put("robots.txt", opened(stock) if value == "open" else into_star_group(stock, rules(value)))
        elif name == "llms":
            if value == "off":
                docker("exec", PROXY, "rm", "-f", f"{FOLDER}/llms.txt")
            else:
                text = LLMS if value == "on" else "".join(row for row in pathlib.Path(value).read_text(encoding="utf-8").splitlines(True)
                                                          if not row.startswith("<!--"))
                put("llms.txt", text.lstrip("\n"))
        elif name == "data-json":
            if value == "off":
                docker("exec", PROXY, "rm", "-f", f"{FOLDER}/data.json")
            else:
                put("data.json", pathlib.Path(value).read_text(encoding="utf-8"))
        else:
            raise SystemExit(f"not a state: {name}={value}")
        print(f"{name}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
