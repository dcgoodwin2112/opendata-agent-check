# Test plan for the local sites

What to run against the two local test sites ([local-dkan.md](local-dkan.md), [local-ckan.md](local-ckan.md)), in which state, and what each run should find. The sites hold the sample federal catalogue (`tools/fed_sample.py`); every expected finding below is a seeded case named in the loader's `manifest.json`. The unit suite and the mutation run test the code; this plan tests the tool against two real installs.

Run one site at a time (Solr is killed where both share 8 GB). `check ...` below stands for the full command of each site's page, with `--sample 19 --max-requests 300 --interval 0.2 --validate`.

**Status:** `run` = made on 12 December 2026 with the result shown; `to run` = not yet made, the expectation is from the design.

## Seeded cases

| Case (dataset) | Check that should fail | DKAN | CKAN |
|---|---|---|---|
| `no-licence` (grant-awards-2023) | `catalogue.licence`: 18 of 19 | fail | fail |
| `no-dictionary` (monthly-indicators-2023) | `catalogue.dictionary-link`: 17 of 19; `api.dictionary` | fail, fail | not-applicable (CKAN has no address for a dictionary), fail |
| `no-distribution` (strategic-plan) | `catalogue.distribution`: 18 of 19 | fail | fail |
| `dead-link`, `not-in-datastore`, `other-origin` (second distributions) | `api.datastore`: 18 of 21 | fail | fail |
| `big-table` (station-readings-2025, 40,000 rows) | none: `api.pagination` passes on it | pass | pass |
| `stale-modified` (facility-inspections-2023) | none: `catalogue.modified` reports the date | pass | pass |
| `non-public` (public-complaints-2024) | none: must appear in no output | absent | absent |

`--clean` on either loader removes the cases: the four failing checks then pass.

## 1. `check`, by state

| # | Site | State | Expect | Status |
|---|---|---|---|---|
| 1.1 | DKAN | as loaded: `robots=stock llms=off api-link=off json-ld=off dcat=1.1` | 16 pass, 10 fail: the seeded cases, `access.api-link`, `access.llms-txt`, `pages.json-ld`, and the two no state passes (`access.markdown`, `api.error-names-columns`) | run |
| 1.2 | DKAN | `robots=closed-api` | stops at the API: `access.robots-api` fail, 19 not-tested, run not complete | run |
| 1.3 | DKAN | `robots=crawl-delay` | as 1.1; requests to the site at least 2 s apart in `requests.jsonl` | to run |
| 1.4 | DKAN | `llms=on api-link=on json-ld=on` | `access.llms-txt`, `access.api-link`, `pages.json-ld` pass; nothing else changes from 1.1 | run (with 3.1) |
| 1.5 | DKAN | `dcat=3.0` | counts as 1.1; `catalogue.dcat-us` names 3.0; 19 of 19 valid against the 3.0 schema | run |
| 1.6 | DKAN | `--clean`, all switches on, `--mcp` | 42 pass, 3 fail (the three no state passes) | run |
| 1.7 | CKAN | `robots=open data-json=FILE llms=off` | 15 pass, 10 fail, 1 not-applicable: the seeded cases, `access.api-link`, `access.llms-txt`, `api.description`, `pages.json-ld`, and the two no state passes | run |
| 1.8 | CKAN | `robots=stock` | stops at the API, paced at 10 s: `access.robots-api` fail, 19 not-tested | run |
| 1.9 | CKAN | `data-json=off` | `catalogue.dcat-us` fail; the catalogue checks read the native API and find the same seeded cases | to run |
| 1.10 | CKAN | `--clean` | 20 pass, 5 fail, 1 not-applicable | run |
| 1.11 | CKAN | `robots=stock`, `--test-disallowed-api` | layer 4 is tested; `access.robots-api` still fails and counts the requests made despite the file; the report says so under "Limits of this run" | to run |

## 2. MCP

| # | Site | Transport | Expect | Status |
|---|---|---|---|---|
| 2.1 | DKAN | `--mcp .../mcp`, anonymous role | 37 pass, 8 fail; profile matches; `mcp.robots` and the consistency checks judged; `mcp.error-names-columns` fail | run |
| 2.2 | DKAN | `--mcp-command ddev ... mcp_reader` | 33 pass, 11 fail, `mcp.robots` not-applicable | run |
| 2.3 | DKAN | 2.1 with `--mcp-generation handshake`, then `stateless` | one walks as 2.1; the other ends at the first request and says which generation the server speaks | to run |
| 2.4 | CKAN | `--mcp-command node ...` with `CKAN_PRIVATE_HOSTS` | 31 pass, 11 fail, 3 not-applicable | run |
| 2.5 | CKAN | 2.4 on `robots=stock` | tools listed and judged; every step that hands the portal's origin over is `not-tested (robots-disallowed)` | to run |
| 2.6 | CKAN | 2.4 without `--mcp-env CKAN_PRIVATE_HOSTS` | the server refuses the loopback portal; the walk reports the refusal, the run still completes layers 1 to 4 | to run |
| 2.7 | either | no `--profile` | handshake and tool list only; no tool is called | to run |

## 3. `suggest` and `compare`

| # | Site | Steps | Expect | Status |
|---|---|---|---|---|
| 3.1 | DKAN | `robots=closed-api` → `check` → `suggest` → apply both drafts, `api-link=on json-ld=on` → `check` | drafts hold an `Allow` for the API and an llms.txt naming the API description; after: 19 pass, 7 fail (the seeded cases remain) | run |
| 3.2 | CKAN | `robots=stock llms=off` → `check --sample 5` → `suggest` → apply both → `check --sample 5` | after: 19 pass, 6 fail | run |
| 3.3 | both | `compare before after` | names each check that moved to pass and no other; says the first run was not complete | to run on CKAN |
| 3.4 | DKAN | `compare` of 1.1 and 1.6 with `--same-sample` on the second | same datasets in both; only the seeded checks move | to run |
| 3.5 | DKAN | `compare` of 1.1 and 1.5 | reports the catalogue version change and no check that moved | to run |
| 3.6 | either | `suggest` into a directory that exists; `--same-sample` of a run that sampled nothing | both refused before any request | run |

## 4. `questions` and `tasks`

No model is called: `tasks` runs with a scripted model ([tasks.md](tasks.md)). A real-model run on these sites spends money and is not part of this plan.

| # | Site | Steps | Expect | Status |
|---|---|---|---|---|
| 4.1 | DKAN | `questions --per-template 5` | every answer checks against the CSV files in the site's sample folder: row counts equal the manifest's `rows`; no question about the non-public dataset | to run |
| 4.2 | CKAN | the same | the same answers for the same tables as 4.1, where both sampled them | to run |
| 4.3 | DKAN | `tasks` with a script answering each question from 4.1 correctly, four conditions | every trial right; the report says no provider was asked | to run |
| 4.4 | DKAN | 4.3 on `robots=closed-api` | fetches of the API are refused to the model; the report counts them | to run |
| 4.5 | DKAN | 4.3 with the MCP condition over `/mcp` | scripted tool calls reach the server; only profiled tools are offered | to run |

## 5. Refusals and limits

| # | Run | Expect | Status |
|---|---|---|---|
| 5.1 | `check` of either site without `--allow-private` | refused before any request: a private address | to run |
| 5.2 | `check` without `--ca-file` | TLS failure reported as such; no finding judged from it | to run |
| 5.3 | `--max-requests 20` on 1.1 | budget spent: the rest `not-tested (budget)`, run not complete | to run |
| 5.4 | `--validate` with the system interpreter (no `jsonschema`) | refused before any request, with the install line | to run |
| 5.5 | any run of 1 to 4 | `grep -r` over the output directory for `public-complaints-2024`, the CKAN token and `mcp_reader` finds nothing | to run |
| 5.6 | `--out` naming a directory that holds results | refused before any request | to run |

## Recording a pass

Keep each run's directory (git-ignored). After a pass over the plan:

```bash
python3 tools/coverage_table.py RUN_DIR ...
```

Expected today: three checks never pass (`access.markdown`, `api.error-names-columns`, `mcp.error-names-columns`: neither platform nor either server does what they ask). A result that differs from this page is a bug in the tool, the loader or this page: open an issue with the run's `results.json`, and add a row to [evidence.md](evidence.md) for what the pass showed.

## Not covered

- A portal under a path (`https://host/portal/`): neither site is set up that way.
- A portal that refuses (401, 403, 429, a challenge page): the loopback fixtures in `tests/` cover these.
- DKAN's publisher parent organisation, in 1.1 or 3.0: the loader leaves it out.
- The OpenAI wire format, and any real model.
