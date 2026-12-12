#!/usr/bin/env python3
"""Put the local DKAN test site (docs/local-dkan.md) into a state, one thing at a time, so that two runs differ by a
change that is known.

    python3 tools/dkan_state.py SITE_DIR NAME=VALUE [NAME=VALUE ...]

    robots=stock        the robots.txt the site was installed with
    robots=closed-api   stock, and `Disallow: /api/` for every agent (the rule a stock CKAN ships)
    robots=crawl-delay  stock, and `Crawl-delay: 2`
    robots=FILE         stock, and the lines of FILE that are not comments, in the group for every agent
                        (a robots-draft.txt that `suggest` wrote, on top of closed-api: give both, in that order)
    llms=off | on | FILE   no llms.txt; a short one written here; a copy of FILE without its comment lines (an llms-draft.txt)
    api-link=off | on      the home page links the API's description (rel="service-desc")
    json-ld=off | on       dataset pages carry schema.org Dataset JSON-LD

Only files and state of the test site are touched: docroot/robots.txt, docroot/llms.txt and two values the
`oac_test` module reads. The stock robots.txt is kept in SITE_DIR the first time this runs.
"""

import pathlib
import subprocess
import sys

STAR = "User-agent: *"
LLMS = """# Department of Examples open data (sample)

> Sample data for testing: the department, its bureaus and every row are invented.

## API

- [API description](/api/1): OpenAPI, published by the portal
- [Catalogue](/data.json): every dataset, as DCAT-US 1.1
"""
LINK = '<p><a rel="service-desc" href="/api/1">API description</a></p>'


def into_star_group(text, lines) -> str:
    """`text` with `lines` placed first in its group for every agent, which a rule added there must be in to count."""
    rows = text.splitlines()
    at = next((number for number, row in enumerate(rows) if row.strip().lower() == STAR.lower()), None)
    if at is None:
        return "\n".join([*rows, "", STAR, *lines]) + "\n"
    return "\n".join([*rows[:at + 1], *lines, *rows[at + 1:]]) + "\n"


def rules(path) -> list:
    return [row.strip() for row in pathlib.Path(path).read_text(encoding="utf-8").splitlines() if row.strip() and not row.lstrip().startswith("#")]


def main(argv) -> int:
    if len(argv) < 2 or any("=" not in pair for pair in argv[1:]):
        print(__doc__)
        return 2
    site = pathlib.Path(argv[0]).resolve()
    docroot, kept = site / "docroot", site / "oac-robots.stock.txt"  # beside the sample's folder, which a reload replaces
    if not (site / "oac-sample").is_dir():
        raise SystemExit(f"{site / 'oac-sample'} is not there: load the sample first (tools/dkan_fed_sample.py)")
    if not kept.exists():
        kept.write_text((docroot / "robots.txt").read_text(encoding="utf-8"), encoding="utf-8")
    stock = kept.read_text(encoding="utf-8")

    def state(name, value):
        done = subprocess.run(["ddev", "drush", "state:set", name, value], cwd=site, capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(done.stderr.strip()[-400:])

    added = []  # robots values add up in the order given, from stock
    for name, value in (pair.split("=", 1) for pair in argv[1:]):
        if name == "robots":
            if value == "stock":
                added = []
            elif value == "closed-api":
                added.append("Disallow: /api/")
            elif value == "crawl-delay":
                added.append("Crawl-delay: 2")
            else:
                added += rules(value)
            (docroot / "robots.txt").write_text(into_star_group(stock, added) if added else stock, encoding="utf-8")
        elif name == "llms":
            target = docroot / "llms.txt"
            if value == "off":
                target.unlink(missing_ok=True)
            else:
                # A draft's opening comments say to delete them; that much of the operator's edit is done here.
                text = LLMS if value == "on" else "".join(row for row in pathlib.Path(value).read_text(encoding="utf-8").splitlines(True)
                                                          if not row.startswith("<!--"))
                target.write_text(text.lstrip("\n"), encoding="utf-8")
        elif name == "api-link" and value in ("on", "off"):
            state("oac_test.home_extra", LINK if value == "on" else "")
        elif name == "json-ld" and value in ("on", "off"):
            state("oac_test.json_ld", "1" if value == "on" else "0")
        else:
            raise SystemExit(f"not a state: {name}={value}")
        print(f"{name}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
