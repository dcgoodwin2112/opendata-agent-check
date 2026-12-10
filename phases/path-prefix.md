# Task: portals installed under a path prefix

Asked for by the owner on 10 December 2026, after a run on a CKAN portal at `https://HOST/data/` found no platform: both probes went to the host's root and got 404, while the API answers under `/data/api/3/action/`. Not a phase of `PLAN.md`; worked as one stage with the usual gate (plan review, suite, diff review, full mutation run).

## Cause

`Adapter.__init__` sets `self.base` to the origin, and `Adapter.url()` builds every URL from it. The path of the URL the operator gave is used for the home page and nothing else.

## Design

- **The base path** is the path of the target URL as the operator wrote it: the query dropped, one trailing slash dropped, `""` for the root. `https://HOST/data/` gives `/data`. It is never taken from where a redirect led. The fetcher already refuses a target with `.`, `..`, an empty segment or an encoded separator, so no new rule is needed: `netpolicy.base_path(url)` reads the parsed target.
- **`Adapter(fetcher, base_path="")`.** `self.base` is the origin and the base path; `url()` is unchanged and so prefixes every platform path: the API, dataset pages, `/data.json`. Recognising paths goes through one method, `local(target)`: the target's path with the base path taken off, or `None` when it is not under it. `marked()`, `named()` (DKAN) and `api_path()` use it, so the class patterns stay anchored on `/api/...`. The DKAN dictionary test and `api_root` use the base path. The guidance a model is shown is the class text with the base path before each `/api/`: for a root install, the same bytes as today (prompt version unchanged).
- **Stays at the origin's root:** `robots.txt`, `llms.txt`. The home page and the markdown request are the target URL as given, as today.
- **`/data.json` moves with the platform** (`catalogue.dcat_us` asks `adapter.url("/data.json")`): it is a route of the platform, which a prefixed install serves under its prefix. The summary names the path asked. Project Open Data wants the file at the host's root; a portal under a prefix that also publishes there is not seen. Decision recorded; the owner may want both asked.
- **Detection: the base path first, then the root.** Each platform's probe is tried under the base path; if none answers as a platform and the base path is not the root, the probes are tried at the root (up to two more requests). Not tried when the origin has stopped or the budget is spent. Why a fallback: a target such as `https://HOST/home` on a root install is detected today, and must still be. `api.platform` says where the platform was found whenever the target had a path, and its evidence holds `base_path` and `target_path`. Intermediate paths (`/a` for a target `/a/b`) are not tried.
- **`access.robots-api`** is judged on the requests as they were built, so it follows the base path with no change of its own; tests show it.
- **Results schema 0.5:** 0.4 with `platform.base_path` (a string; `""` at the root). 0.1 to 0.4 are still read. `compare` treats checks of 0.3, 0.4 and 0.5 as the same ground, reads a missing `base_path` as `""`, and calls two runs with different base paths different portals. A saved sample is reusable from 0.5. `report.md` names the base path where it is not the root.
- **An off-origin home page.** Where the target's redirect left the origin, `access.home`, `access.api-link` and `access.markdown` say which origin it led to and that `--allow-origin ORIGIN` would let the run read it. Only those summaries change; the fetcher's own words for an off-origin hop are unchanged.

## Ledger

| # | Claim | Test |
|---|---|---|
| P1 | Every check that passes at the root passes under a prefix | Both fixtures served under `/data` (robots.txt and llms.txt at the root): the expected tables of statuses and request counts are the root's; every request but those two files is under `/data` |
| P2 | The fallback | A fixture at the root and a target `/data/`: detected at the root after the probes under `/data` answered 404, in that order; `base_path` is `""`; the summary says so. No fallback when the origin stopped or the budget ended; none for a root target (request counts unchanged) |
| P3 | robots.txt is judged on the prefixed path | `Disallow: /api/` with the portal under `/data`: `access.robots-api` passes and the API is read. `Disallow: /data/api/`: it fails and nothing under `/data/api/` is sent |
| P4 | A root install is unchanged | For both fixtures at the root, `results.json` equals what `main` writes but for `schema_version` and `platform.base_path` (a saved copy made before the change) |
| P5 | Paths are recognised under the prefix | `marked`, `named`, `api_path` and the dictionary test on prefixed and unprefixed targets; a refusal on a prefixed dataset route is put to that dataset; a task fetch stopped by robots.txt under the prefix closes the API |
| P6 | Guidance | Under `/data` every path in each adapter's guidance starts with `/data/api/`; at the root the text is the class text |
| P7 | Schema and compare | 0.5 validates with and without a platform; a 0.4 file is read; a 0.4 run at the root and a 0.5 run at the root compare; runs with different base paths do not |
| P8 | The base path's source | Query and trailing slash dropped; a redirect of the target elsewhere does not change it; a target the fetcher refuses is a usage error as today |
| P9 | The off-origin summary | A target that redirects to another origin: the three findings name it and the option; with `--allow-origin` they are read |

## Done when

The suite and the full mutation run pass; a run on the portal that showed the problem detects CKAN and gets past enumeration, read against its `requests.jsonl`; the README says what was run and what was not.

## Out of scope

A `robots.txt` that disallows `/api/` while its comments permit scripts. Intermediate base paths. A version number for this change (the owner's).
