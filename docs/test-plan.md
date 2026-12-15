# Test plan for the local sites

What to run against the two local test sites ([local-dkan.md](local-dkan.md), [local-ckan.md](local-ckan.md)), in which state, and what each run should find. The sites hold the sample federal catalogue (`tools/fed_sample.py`); every expected finding below is a seeded case named in the loader's `manifest.json`. The unit suite and the mutation run test the code; this plan tests the tool against two real installs.

Run one site at a time (Solr is killed where both share 8 GB). `check ...` below stands for the full command of each site's page, with `--sample 19 --max-requests 300 --interval 0.2 --validate`.

Every row was run on 12 December 2026 (tool 0.9.0; 3.3 and 3.5 again after the `compare` fixes; 1.6, 2.1 and 2.2 again with `dkan_mcp_server` 1.0.0-alpha8) and gave the result shown. Where the first pass differed from what this page expected, the cause is under "What the first pass found".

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

| # | Site | State | Result |
|---|---|---|---|
| 1.1 | DKAN | as loaded: `robots=stock llms=off api-link=off json-ld=off dcat=1.1` | 16 pass, 10 fail: the seeded cases, `access.api-link`, `access.llms-txt`, `pages.json-ld`, and the two no state passes (`access.markdown`, `api.error-names-columns`) |
| 1.2 | DKAN | `robots=closed-api` | stops at the API: `access.robots-api` fail, 19 not-tested, run not complete |
| 1.3 | DKAN | `robots=crawl-delay` | complete (run with `--sample 2`); every request to the site at least 2 s after the last (`requests.jsonl`); the run says it was paced at 2 s, not 0.2 s |
| 1.4 | DKAN | `llms=on api-link=on json-ld=on` | `access.llms-txt`, `access.api-link`, `pages.json-ld` pass; nothing else changes from 1.1 |
| 1.5 | DKAN | `dcat=3.0` | counts as 1.1; `catalogue.dcat-us` names 3.0; 19 of 19 valid against the 3.0 schema |
| 1.6 | DKAN | `--clean`, all switches on, `--mcp` | 43 pass, 2 fail (the two no state passes) |
| 1.7 | CKAN | `robots=open data-json=FILE llms=off` | 15 pass, 10 fail, 1 not-applicable: the seeded cases, `access.api-link`, `access.llms-txt`, `api.description`, `pages.json-ld`, and the two no state passes |
| 1.8 | CKAN | `robots=stock` | stops at the API, paced at 10 s: `access.robots-api` fail, 19 not-tested |
| 1.9 | CKAN | `data-json=off` | `catalogue.dcat-us` and `catalogue.dcat-us-fields` not-applicable (on CKAN the export comes from an extension); the catalogue checks read the native API and find the same seeded cases: 13 pass, 10 fail, 3 not-applicable |
| 1.10 | CKAN | `--clean` | 20 pass, 5 fail, 1 not-applicable |
| 1.11 | CKAN | `robots=stock`, `--test-disallowed-api` | layer 4 is tested, paced at 10 s; `access.robots-api` still fails and counts the 12 requests made despite the file; the report says so under "Limits of this run" |

## 2. MCP

| # | Site | Transport | Result |
|---|---|---|---|
| 2.1 | DKAN | `--mcp .../mcp`, anonymous role, state as 1.4 | 38 pass, 7 fail; profile matches; every MCP check passes, `mcp.robots` and the consistency checks among them |
| 2.2 | DKAN | `--mcp-command ddev ... mcp_reader` | 34 pass, 10 fail, `mcp.robots` not-applicable |
| 2.3 | DKAN | 2.1 with `--mcp-generation handshake`, then `stateless` | both walk as 2.1: the server speaks the `initialize` handshake (2025-11-25) and the stateless revision (2026-07-28) |
| 2.4 | CKAN | `--mcp-command node ...` with `CKAN_PRIVATE_HOSTS` | 31 pass, 11 fail, 3 not-applicable |
| 2.5 | CKAN | 2.4 on `robots=stock` | tools listed and judged, profile matches; `mcp.search` is `not-tested (robots-disallowed)` and the steps that need a sampled item `not-tested (no-sample)` |
| 2.6 | CKAN | 2.4 without `--mcp-env CKAN_PRIVATE_HOSTS` | the server refuses the loopback portal: `mcp.search`, `mcp.dataset`, `mcp.schema`, `mcp.rows` and `mcp.paging` fail, the checks that rest on them are `not-tested (error)`; layers 1 to 4 are judged as without the server |
| 2.7 | either | no `--profile` | handshake and tool list judged; the 12 checks that call a tool are not-applicable |

## 3. `suggest` and `compare`

| # | Site | Steps | Result |
|---|---|---|---|
| 3.1 | DKAN | `robots=closed-api` → `check` → `suggest` → apply both drafts, `api-link=on json-ld=on` → `check` | drafts hold an `Allow` for the API and an llms.txt naming the API description; after: 19 pass, 7 fail (the seeded cases remain) |
| 3.2 | CKAN | `robots=stock llms=off` → `check --sample 5` → `suggest` → apply both → `check --sample 5` | after: 19 pass, 6 fail |
| 3.3 | both | `compare before after` | notes that the first run detected no platform and is incomplete; changed: `access.robots-api`, `access.llms-txt` (and on DKAN `access.api-link`), fail to pass; the 19 checks the first run could not make are listed as not comparable |
| 3.4 | DKAN | `compare` of 1.1 and 1.4, the second made with `--same-sample` | same portal, platform and sample; 3 changed (`access.api-link`, `access.llms-txt`, `pages.json-ld`), 23 the same |
| 3.5 | DKAN | `compare` of 1.1 and 1.5 | 26 the same, none changed; one line says the catalogues declare different DCAT-US versions, 1.1 and 3.0 |
| 3.6 | either | `suggest` into a directory that exists; `--same-sample` of a run that sampled nothing | both refused before any request |

## 4. `questions` and `tasks`

The rows below were run when `questions` still wrote five `column-holder` questions. Since 13 December 2026 it writes none: the same command gives 13 questions for these sites (4 `row-count`, 5 `distinct-values`, 4 `keyed-value`), and on a run made today each count of 18 below, and in rows 6.6 and 6.9, is 13 (72 trials in 4.5 are 52).

No model is called: `tasks` runs with a scripted model ([tasks.md](tasks.md)). A real-model run on these sites spends money and is not part of this plan.

| # | Site | Steps | Result |
|---|---|---|---|
| 4.1 | DKAN | `questions --per-template 5` | 18 questions (one table too large to read whole); none about the non-public dataset. The file holds no answers: 4.3 checks them |
| 4.2 | CKAN | the same | 18 questions; with a script as in 4.3 (no MCP), 18 of 18 right in three conditions |
| 4.3 | DKAN | `tasks` with a script whose answers are computed from the sample's CSV files, apart from the tool; four conditions, the MCP one over `/mcp` | 18 of 18 right in each condition; the report says no provider was asked |
| 4.4 | DKAN | 4.3 on `robots=closed-api` | refused before any question: the portal's `robots.txt` keeps this client from its API |
| 4.5 | DKAN | 4.3 with `--trace`, then `trace RUN_DIR` | `trace.jsonl` and `trace.html`, each readable by its owner only; the page shows all 72 trials with their calls, requests and answers; the non-public dataset is in neither |

## 5. Refusals and limits

| # | Run | Result |
|---|---|---|
| 5.1 | `check` of either site without `--allow-private` | no request is made: `access.home` fails (the address is not public), 25 not-tested |
| 5.2 | `check` of CKAN without `--ca-file` (the DKAN site's authority is in the system's store) | `robots.txt` could not be read (certificate not verified), treated as disallow-all: 1 fail, 25 not-tested |
| 5.3 | `--max-requests 20` on 1.1 | budget spent: 11 checks `not-tested (budget)`, run incomplete; a check with items it could judge without a request still judges them |
| 5.4 | `--validate` with the system interpreter (no `jsonschema`) | refused before any request, with the install line |
| 5.5 | any run of 1 to 4 | `grep -r` over the output directories for `public-complaints-2024`, the CKAN token and `mcp_reader` finds nothing (the `--clean` sample's dataset of that name is public) |
| 5.6 | `--out` naming a directory that holds results | refused before any request |

## 6. CKAN under a path

The CKAN site served at `https://localhost:8443/portal/`, the host's root answering as another site would ([local-ckan.md](local-ckan.md), "Under a path"). Run on 13 December 2026.

| # | Run | Result |
|---|---|---|
| 6.1 | `check` of `/portal/`, state as 1.7 | as 1.7: 15 pass, 10 fail, 1 not-applicable. Every API, page, download and catalogue request is under `/portal/`; `robots.txt` and `llms.txt` are read at the root of the host |
| 6.2 | `robots.txt` with `Disallow: /portal/api/` and `Crawl-Delay: 10` | stops at the API, paced at 10 s: `access.robots-api` fail, 19 not-tested |
| 6.3 | `robots.txt` with CKAN's stock `Disallow: /api/` | not stopped: the rule names no address of this portal; `access.robots-api` pass |
| 6.4 | 6.2 → `suggest --platform ckan --base-path /portal` → apply both → `check --sample 5` → `compare` | every drafted line holds `/portal/`; after: 19 pass, 6 fail; `compare` reports `access.robots-api` and `access.llms-txt`, fail to pass |
| 6.5 | `/data.json` at the root of the host only | found there; the finding says `/portal/data.json` answered 404 |
| 6.6 | `questions --per-template 5`, then `tasks --trace` with a script as in 4.3 (its `fetch` addresses under `/portal/`) | 18 questions; 18 of 18 right in three conditions; the guidance names `/portal/api/3/action` |
| 6.7 | target `/portal/dataset/` (a page beneath), or the root of the host | no platform detected: give the installation's own path ([reference.md](reference.md)) |
| 6.8 | 2.4 (`ckan-mcp-server` over stdio) | tools listed and judged, profile matches; no tool is called: 10 checks not-tested. The seven of the walk say that the target URL has a path and a profile hands a server the origin alone (the wording since 13 December; run before it, the reason was the word `portal-not-requested`); the three consistency checks, that the server gave nothing to compare |
| 6.9 | 6.6 with `ckan-mcp-server` as in 2.4, four conditions | `mcp: unavailable (portal-under-path)`: no trial and no tool call for it; the other three conditions 18 of 18 right; the run is incomplete and the report says which condition could not run |

## Recording a pass

Keep each run's directory (git-ignored). After a pass over the plan:

```bash
python3 tools/coverage_table.py RUN_DIR ...
```

Expected today: two checks never pass (`access.markdown`, `api.error-names-columns`: neither platform does what they ask), and `mcp.error-names-columns` passes on DKAN only (`ckan-mcp-server` 0.4.147 does not list the columns). A result that differs from this page is a bug in the tool, the loader or this page: open an issue with the run's `results.json`, and add a row to [evidence.md](evidence.md) for what the pass showed.

## What the first pass found

- **The DKAN state script could leave the old `robots.txt` in place for a run started at once** (ddev's file sync is not immediate). It now waits for the sync.
- **The DKAN site's kept copy of the stock `robots.txt` had an earlier state's lines in it,** so `robots=closed-api` closed nothing. The script now reads Drupal's own copy.
- **CKAN's `datapusher` loaded each uploaded file into the datastore a second time:** eight tables held every row twice, and two generated questions had the doubled count as their answer. The loaders now stop where that plugin is on ([local-ckan.md](local-ckan.md)).
- **`compare` of a run stopped at the API and the run after the fix listed every change as not comparable** (3.3): a run that detected no platform was read as a run of another platform. Fixed: the two compare where they are of the same origin and target page.
- **`compare` did not report a change of the catalogue's declared DCAT-US version** (3.5). Fixed: one line says so.

None of the five is a wrong finding by `check` on a correctly loaded site.

## Not covered

- DKAN under a path: only CKAN was set up that way (section 6).
- A portal that refuses (401, 403, 429, a challenge page): the loopback fixtures in `tests/` cover these.
- DKAN's publisher parent organisation, in 1.1 or 3.0: the loader leaves it out.
- Real models: every `tasks` row here uses a scripted model. Runs with real models on the local CKAN, through both wire formats, are listed in [evidence.md](evidence.md).
- Windows.
