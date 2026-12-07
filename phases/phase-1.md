# Phase 1: adapters, layers 1 to 4, report, compare

Tier: Full for stage 1 (fetcher); Medium for the rest. Driver: claude-fable-5-2 (the owner's session model; `REVIEWERS.md` names Opus 5.5 as the default for this phase, so the "other Claude model" seats are Opus 5.5). Branch: `phase-1`. Source: `PLAN.md` revision 5, "Layers" 1 to 4, "Output", "Adapter contract", and the Phase 1 row.

## Goal and scope fence

A run against a DKAN or CKAN portal detects the platform, enumerates and samples datasets, runs layers 1 to 4 through the shared fetcher, and writes the three files; `compare` reads two runs.

Out of scope: layers 5 and 6; MCP and model egress; `--keep-bodies`; Socrata and other platforms.

**Not done in this phase, and why (each is on the park list in `AGENTS.md`):**

| Plan item | State | Reason |
|---|---|---|
| Fixture portals in Docker Compose | parked | pulling images is an outside request; the gate below uses loopback fixture portals written from platform source |
| Smoke test on one public DKAN and one public CKAN portal | parked | outside requests |
| `[validate]` extra (`jsonschema`, vendored DCAT-US schemas) | parked | a new optional dependency; the core reports required-field presence only, and says so |
| Release 0.1 (tag) | parked | tags and releases are the owner's |

The phase merges on the loopback gate. Whether the loopback fixtures satisfy the plan's fixture gate, or the Docker fixtures must come first, is parked for the owner in `DECISIONS.md`. The public-portal runs are follow-up smoke tests, not a gate.

## Platform facts the adapters rest on

Read from source on 6 December 2026: DKAN from a local checkout (4.x-based branch, spot-checked against 2.x); CKAN from the `ckan/ckan` repository, branches 2.9 to master, and `ckan/ckanext-dcat`. Nothing here was observed on a running portal; that is what the parked smoke test is for.

DKAN (`/api/1`, anonymous GET needs Drupal's `access content`):

- `GET /api/1`: OpenAPI JSON (`openapi`, `info.version` is the static `v1`, `paths`). No DKAN version is exposed; Drupal sends `X-Generator: Drupal N`.
- `GET /api/1/search?page-size=100&page=N&sort=nid`: `{total, results, facets}`; `results` is an object keyed `dkan_dataset/{identifier}`. Page size is clamped to 100. `identifier` is not sortable; `nid` is.
- `GET /api/1/metastore/schemas/dataset/items/{id}?show-reference-ids`: the dataset; `distribution[i]` is `{identifier, data: {...}}`. Unknown id: 404.
- `GET /api/1/datastore/query/{distributionId}?limit=&offset=&count=true&schema=true`: `{results, count, schema: {id: {fields}}, query}`. Limit maximum is `rows_limit` (500 as installed), readable at `GET /api/1/datastore/query/schema`. Unknown column: 400 `Column not found.` (valid columns not named). No datastore: 400. Unknown id: 404. Degraded mode: 503 with `Retry-After` (stops the origin, as any `Retry-After` does).
- `GET /api/1/datastore/sql?query=[SELECT * FROM {id}][LIMIT 1];`: a bare array of rows. No switch to disable it was found.
- Data dictionary: a distribution's `describedBy` URL with `describedByType: application/vnd.tableschema+json`.
- `GET /data.json`: a real route; `@context`, `@type`, `conformsTo`, `describedBy`, `dataset`.
- Error body: `{message, status, timestamp}`.
- Anonymous on a gated route: 401 with `WWW-Authenticate: Basic`, body from Drupal core, HTML by default.
- Dataset page `/dataset/{id}`: served by the optional decoupled frontend as a JavaScript shell. Core emits no JSON-LD.

CKAN (Action API, `/api/3/action/`):

- `status_show`: `{success, result: {ckan_version?, site_title, extensions, ...}}`; `ckan_version` may be hidden.
- `package_list?limit=&offset=`: names, ordered by name. `package_show?id=`: `id`, `name`, `title`, `notes`, `license_id`, `license_title`, `license_url?`, `metadata_modified`, `resources[]` (`id`, `name`, `url`, `format`, `mimetype`, `datastore_active?`, `url_type`).
- `datastore_search?resource_id=&limit=&offset=`: `{fields[{id,type,info?}], records, total?, limit, offset, _links}`; `_links.next` is always present. Unknown column in `fields`: 409 `Validation Error`, valid columns not named. Unknown resource: 404. Datastore not enabled, or `datastore_search_sql` disabled (the default from 2.10): 400 with a JSON string body, `Bad request - Action name not known: ...`.
- Errors: `{success: false, error: {__type, message}}`. Not authorised: **403** `Authorization Error`; the API never answers 401. Not found: 404. Validation: 409.
- No API description is published. `/data.json` comes only from a separate extension (`ckanext-datajson`). JSON-LD on dataset pages comes only from `ckanext-dcat`'s `structured_data` plugin.
- Dataset page `/dataset/{name}`; a UUID path redirects to the name.

## Acceptance ledger

| Id | From the plan | Test that proves it |
|---|---|---|
| B1 | "Authentication required" recorded without stopping, under the listed conditions; GET only; the marking covers the named URL and no redirect target; a URL that gave the answer is not requested again | `tests/test_fetcher.py::AuthRequired` (all) |
| B2 | Short interval for loopback only, and never again for an origin once one of its checked addresses was not loopback; interval used is recorded | `tests/test_fetcher.py::PacingFloor`, `tests/test_cli.py::test_fast_interval_*` |
| B3 | Typed adapter contract; contract fixtures pass on both adapters (several distributions, download-only resource, empty datastore, failed action, reordered distributions) | `tests/test_adapters.py::Contract` run once per platform |
| B4 | CKAN `success: false` in a 200 is an `error` | `tests/test_adapters.py::Ckan::test_success_false_in_200_is_error` |
| B5 | Order: robots, home, detection, enumeration, then the rest; no dataset page before enumeration | `tests/test_run.py::test_request_order` |
| B6 | Bounded enumeration (500), seeded sample saved, `--same-sample` reuses it | `tests/test_sample.py`, `tests/test_run.py::test_same_sample` |
| B7 | Both fixture portals produce their expected status table within their expected request counts | `tests/test_run.py::FixtureTables` (DKAN and CKAN tables in `tests/fixtures/expected-*.json`) |
| B8 | CKAN without a DCAT-US export is `not-applicable`; an adapter-written API description is never counted | `FixtureTables` (CKAN rows `catalogue.dcat-us`, `api.description`) |
| B9 | Off-origin download or dictionary is `not-tested (off-origin)`; budget exhaustion is `not-tested (budget)` | `tests/test_run.py::test_off_origin_links`, `test_budget_exhaustion` |
| B10 | `compare` separates changed findings from coverage differences | `tests/test_compare.py` |
| B11 | Planted secrets and portal-supplied markup reach no output | `tests/test_secrets_e2e.py` extended with a full run |
| B12 | The bare wheel runs a full check | CI `wheel` job runs `check` against the loopback DKAN fixture |

## Design

New modules under `src/opendata_agent_check/`:

- `model.py`: frozen dataclasses `DatasetRef(key, platform_id, name)`, `ResourceRef(key, dataset_key, platform_id, index)`, `Distribution(ref, title, media_type, format, download_url, access_url, dictionary_url, datastore_hint)`, `Dataset(ref, title, description, licence, modified, distributions)`, `Query(resource, columns, filters, limit, offset)`, `Rows(fields, rows, total, next_offset, limit_applied)`, and `Got(outcome, value, detail, seqs)` with outcome `ok`, `unsupported`, `refused`, `not-tested` (carrying the fetch outcome as the reason) or `error`.
- `jsonio.py`: `parse(body, limit)`: bounded JSON parse (size cap, recursion and value errors caught) and typed getters that return a default for a wrong type. Every string taken from a portal is cut to a bound before it is stored.
- `adapters/base.py`: the contract (`detect`, `capabilities`, `enumerate`, `dataset_page_url`, `metadata`, `distributions`, `query`, `data_dictionary`, `api_description`) and the shared `_get_json`. `adapters/dkan.py`, `adapters/ckan.py`.
  - Only these requests are marked with `auth_answer`: dataset metadata, datastore query, SQL and data dictionary. Detection, enumeration, `/data.json`, the API description, pages and downloads are never marked. DKAN `www_authenticate_only` (a Drupal 401 with an HTML body stays a refusal; logged in `DECISIONS.md`); CKAN recognises `success: false` with `error.__type == "Authorization Error"` at 403.
  - Keys: DKAN dataset `identifier`, distribution identifier; CKAN package `id`, resource `id`. A distribution with no identifier gets a key only within the run and is `unmatched` across runs.
  - **Identifiers are validated, not trusted.** A key must match `[A-Za-z0-9][A-Za-z0-9._-]{0,99}`; a dataset or distribution whose identifier does not is counted and skipped, so no portal-supplied identifier is put in a path, a query or an output file unchecked. The SQL probe uses a fixed one-row template and is sent only for an identifier of the platform's own form (DKAN: letters, digits, `_` and `-`; CKAN: a UUID); otherwise it is `not-tested` and no request is made.
  - Enumeration: DKAN search pages sorted by `nid`, at most 5 pages of 100, then sorted by identifier, `truncated` from `total`. CKAN `package_list?limit=501`: names in name order; a 501st name means `truncated`. CKAN's sample is chosen by name (its public identifier, and what one request can list); the saved sample holds package ids, taken from `package_show`, so a rerun is not moved by a rename (`DECISIONS.md`).
  - `--same-sample` resolves the saved dataset and distribution keys. One that no longer exists is reported `not-tested (missing)`; nothing replaces it.
- `sample.py`: `choose(keys, n, seed)`: order by SHA-256 of `seed:key`, take `n`. Distributions: the first three in the adapter's order.
- `htmlinfo.py`: one `HTMLParser` pass: title, meta description, visible text length (script, style and template skipped), links, JSON-LD blocks parsed with `jsonio` and searched for a schema.org `Dataset` (including inside `@graph`).
- `checks/access.py`, `catalogue.py`, `pages.py`, `api.py`: each takes the run context and adds findings.
- `run.py`: the order of work and the run context (fetcher, adapter, sample, results).
- `compare.py`: reads two `results.json`, validates each against the schema of its own version (0.1 and 0.2 are kept; any other is a usage error), and reports: findings whose status changed with the same sample; findings that differ only in coverage (different sample, incomplete run, different platform or schema version).
- `results.py`: schema 0.2. Adds `platform` (`name`, `version`, `detected_by`), `sample` (`seed`, `enumerated`, `truncated`, `datasets[{key, distributions[]}]`), and per finding `items[{key, status, reason, detail}]` (bounded) so a share can be traced to its datasets. Every new field passes through one sanitiser in `Results` (the redactor, then a bound) before it is stored, nested fields included; keys are stored only after the validation above.
- `cli.py`: `check` gains `--platform auto|dkan|ckan`, `--sample N` (1 to 20), `--seed TEXT`, `--same-sample RESULTS_JSON`; new command `compare A B`.

**Findings.** One per check; a check over the sample carries per-item rows. Status of an aggregate: `pass` when every tested item passes; `fail` when any tested item fails; when no item could be tested, the status and reason of the first item. Untested items make `run.complete` false.

| Id | Passes when | Requests |
|---|---|---|
| `access.robots`, `access.home` | as Phase 0; `access.home` evidence gains rate-limit headers and an inferred edge vendor (labelled inferred) | 2 |
| `access.robots-agents` | no known AI agent token is disallowed from `/`; evidence lists the tokens named | 0 |
| `access.llms-txt` | `/llms.txt` answers 2xx and is not HTML; an HTML 200 is reported as a soft 404 | 1 |
| `access.markdown` | the home page answers `Accept: text/markdown` with `text/markdown` | 1 |
| `catalogue.native` | the adapter enumerates datasets and reports a count | 1 to 5 |
| `catalogue.dcat-us` | `/data.json` is JSON with a `dataset` array; absent is `fail` on DKAN and `not-applicable` on CKAN | 1 |
| `catalogue.dcat-us-fields` | `conformsTo` is declared and the first datasets read carry the DCAT-US required fields (presence only; no schema validation in the core) | 0 |
| `catalogue.description`, `.licence`, `.modified`, `.dictionary-link`, `.distribution` | every sampled dataset has the field (a distribution needs a media type or format and a URL) | per dataset 1 |
| `pages.content` | every sampled page, without JavaScript, has a title, the dataset's description text and a link to a distribution; evidence: readable characters | per dataset 1 |
| `pages.json-ld` | every sampled page has parseable schema.org `Dataset` JSON-LD | 0 |
| `api.platform` | platform detected; version in evidence where exposed | 1 or 2 |
| `api.description` | the portal publishes a machine-readable description (`advertised`); otherwise `fail` with `none` | 0 or 1 |
| `api.metadata` | dataset metadata readable without a key (the sampled reads) | 0 |
| `api.datastore` | every sampled distribution can be queried; evidence: share | per distribution 1 |
| `api.pagination` | a second page at an offset returns other rows and the total is known; evidence: row limit | 1 or 2 |
| `api.error-names-columns` | the error for a wrong column names the valid columns | 1 |
| `api.sql` | the SQL endpoint answers a one-row query | 1 |
| `api.dictionary` | a data dictionary is retrievable for each sampled distribution (per-distribution rows; one request per distinct dictionary URL) | DKAN up to 1 per distribution |
| `api.download` | the first distribution's download answers a ranged GET of 1 KiB; another origin is `not-tested (off-origin)` | per dataset 1 |

Default sample (5 datasets, 3 distributions): at most 47 requests on CKAN. On DKAN the worst case (15 distributions, each with its own dictionary, five enumeration pages) is above the default budget of 60; dictionaries and downloads run last, so what does not fit is `not-tested (budget)`. The fixture tables state the exact counts.

Every URL a portal supplies (download, dictionary, page links) goes through the fetcher, so origin, robots and address policy apply to it; none is requested directly. "Same origin" for a download or dictionary means the portal's origin and any the operator named with `--allow-origin`: naming an origin is the operator's permission to request it (`DECISIONS.md`). `tests/test_architecture.py` asserts that no module but `fetcher.py` and `netpolicy.py` imports a network library.

## Stages

| Stage | Tier | Change | Tests |
|---|---|---|---|
| 1 | Full | fetcher: `auth_answer`, pacing floor by address; schema 0.2 fields; guard in `tests/__init__.py` that fails any test reaching past loopback | B1, B2 |
| 2 | Medium | `model.py`, `jsonio.py`, `adapters/`, fixture portals in `tests/fixtures.py` | B3, B4 |
| 3 | Medium | `sample.py`, `htmlinfo.py`, `checks/`, `run.py`, results schema and report | B5 to B9 |
| 4 | Medium | CLI options, `compare.py` | B6, B10 |
| 5 | Medium | end-to-end secrets test, CI wheel job, `README.md` | B11, B12 |

Phase end: `plan-vs-diff`, `cold-read`, `final-adversarial`, `second-audit` (stage 1 is Full tier), a README-only trial.

## Done when

Every ledger row passes in CI on 3.11; no mutation survives; the phase-end roles have run and reproduced findings are closed; `README.md` matches the tool; the pull request is merged. No tag.

## Stop conditions

As Phase 0: a gate that needs a parked item; CI cannot run; two adversarial rounds leave a reproduced defect with no verified fix.

## Plan review

codex `review_plan` (gpt-6.2-sol), 6 December 2026: request changes, 9 major and 3 minor. Accepted, 11: a validated SQL probe; the marking limited to named endpoints and dropped on any redirect; no exception for HEAD, for a body of unknown type or for BOM-prefixed HTML; a URL that asked for authentication is not requested again; the pacing floor is sticky per origin; one sanitiser for every new output field; CKAN truncation detected and reruns resolved by id; dictionaries per distribution; an architecture test; both schema versions kept for `compare`; the parked items recorded. The four that concerned stage 1 code were reproduced as failing tests before the fix. Dropped, 1: a per-request ban on allow-listed origins for downloads, because naming an origin with `--allow-origin` is the operator's permission to request it.

## Stage log

| Stage | Commits | Review (received/reproduced/dropped) |
|---|---|---|
| 1 | 75abaa9, 7b7431b | codex security: 4 / 4 / 0 |
| 2 | 21117d9, 826e555 | codex: 6 / 6 / 0 |
| 3 and 4 | 113a64d, d6ba9d9, 6a22646, 6fc1f18 | codex: 12 / 11 / 1 (schema 0.2 changed shape: it has never been on `main`, so no 0.2 file exists) |
| 5 | 46c3b39 | covered by the phase-end roles |
| phase end | e66ee46, 7a90f27, bf5b52d, 03e521e | see the tally |

Counts at the head of the branch are in the pull request; CI runs the suite and the mutation check on Python 3.11.

## Review tally

| Role | Ran (id) | Received | Reproduced | Dropped |
|---|---|---|---|---|
| plan-review | codex gpt-6.2-sol | 12 | 11 accepted (4 on stage 1 code, shown by failing tests) | 1 (ban on allow-listed origins for downloads) |
| stage-review, stage 1 (security) | codex gpt-6.2-sol | 4 | 4 | 0 |
| stage-review, stage 2 | codex gpt-6.2-sol | 6 | 6 | 0 |
| stage-review, stages 3 and 4 | codex gpt-6.2-sol | 12 | 11 | 1 |
| plan-vs-diff | codex gpt-6.2-sol | 12 deviations | 9 | 3: the 401 body rule is narrower than the plan (logged); page checks skip a criterion the metadata cannot supply (logged); the README link was to a file not yet committed |
| cold-read | claude-opus-5-5, fresh, exported copy | 10, plus 4 test gaps | 10 (2 already fixed by plan-vs-diff), 3 gaps closed | 1 gap (a redundant condition) |
| final-adversarial | claude-opus-5-5, fresh | 6 | 6 | 0 |
| second-audit | claude-fable-5-2, fresh | 8 | 7 (1 already fixed by confirmation round 1) | 0 |
| confirmation, round 1 | codex gpt-6.2-sol | 7 | 7 | 0 |
| confirmation, round 2 | codex gpt-6.2-sol | 5 | 5 | 0 |
| confirmation, round 3 (the cap) | codex gpt-6.2-sol | 2 | 2 | 0 |
| README trial (utility) | claude-sonnet-5-5, README and docs only, loopback fixtures | 10 wrong or contradicted, 11 unclear, 10 messages, 9 misreadable | fixed: summaries no longer count what was not tested ("0 of 0"); a run that may not ask anything says why in each finding, in the report and on the console; the report names a spent budget; `compare` names which run it could not read, and its heading no longer says "not in the portal"; `--seed` and `--sample` are said to be ignored with `--same-sample`; one duplicated sentence; README wording | left: usage errors still do not name the bad argument, by design (Phase 0); no warning when a saved sample is from another platform (its datasets are reported as failures); evidence fields are not listed in the README |

The round 3 fixes (an unbroken run of over 2,000 characters is replaced whole; a repeated distribution identifier belongs to the first distribution only) were checked by tests and mutations only: `REVIEWERS.md` caps confirmation at three rounds. Every confirmation round still found something, two of the three in the redactor; that is the area most likely to hold more.

Mutation testing found test gaps at every stage (8, 7, 8 and 2 survivors on first runs); each was closed with a test, or the mutation was removed as equivalent with the reason in the commit.

One process fault: a stage 1 edit removed the usage error that had kept one CLI test from running, and two local runs of that test may have resolved and requested a public host (`e.org`: robots.txt and the home page, with the tool's User-Agent). `tests/__init__.py` now fails the suite if any test tries to resolve a name or connect past loopback; that guard later caught a second such test on Linux before it sent anything.

## Follow-up after the smoke test (branch `phase-1-followup`)

Owner's decisions of 6 December 2026: a finding for a `robots.txt` that disallows the API; `Crawl-delay` followed up to a cap; plain-`http` download links fail; the CKAN adapter validated on a local CKAN in Docker.

- **Smoke test.** DKAN demo site: 26 requests, every finding matched the request log. CKAN demo site: 4 requests; its `robots.txt` (CKAN's shipped default) disallows `/api/`, so the adapter was not exercised. Local stock CKAN 2.11.7 with a `robots.txt` group for this tool: 26 requests, every finding matched the seeded data.
- **`access.robots-api`** is judged last, on the API requests the run made or was stopped from making, on every origin they reached.
- Reviews (Full tier: the fetcher and the robots parser changed):

| Role | Ran (id) | Received | Reproduced | Dropped |
|---|---|---|---|---|
| stage-review (security) | codex gpt-6.2-sol | 5 | 5 | 0 |
| confirmation, round 1 | codex gpt-6.2-sol | 3 | 3 | 0 |
| confirmation, round 2 | codex gpt-6.2-sol | 4 | 4 | 0 |
| confirmation, round 3 (the cap) | codex gpt-6.2-sol | 3 | 3 | 0 |

The round 3 fixes (an API hop whose `robots.txt` could not be read leaves the finding untested; reaching the judging cap without a denial is untested, not a pass; one match per path for all unnamed agents) were checked by tests and mutations only. The new finding drew findings in all four rounds; it has had no cold read or adversarial pass of its own.


## Release review of `access.robots-api` (7 December 2026)

Run on `main` at `17aec62`, on `git archive` copies, before `v0.1.0` was recreated.

| Role | Reviewer | Received | Reproduced | Dropped |
|---|---|---|---|---|
| cold-read | Opus 5.5 | 8 | 7 | 1 |
| final-adversarial | Opus 5.5 | 4 (+3 unreproduced) | 4 | 3 |

Fixed, each with a test and a mutation:

- A request to an origin that had already stopped was never judged, so a `robots.txt` denial could read as `pass`. The fetcher now records what `robots.txt` says before the stop is applied.
- A redirect to an allowed origin whose `robots.txt` answered 403, or whose address was blocked, read as `pass`; so did a redirect to an origin the run may not request. Both are `not-tested`.
- On a detected platform, the other platform's probe being disallowed failed the finding. It no longer counts.
- A refused platform probe read as `not-applicable`. It is `not-tested`.
- Summaries said requests were "made" that the budget had stopped. They say "set out to make".
- `Crawl-delay` values with more than three decimals were ignored, and Unicode digits were accepted.
- `access.robots` reported the wait of the `robots.txt` request, not the one in force after it.

Dropped: a redirect hop counts as a request of its own (it is one; status unaffected); the 2000-decision cap (not reachable with a sample of 20); `*bot` read as `*` and `Crawl-delay` before a further `User-agent` line (defensible readings of RFC 9309). 
Confirmation rounds (codex `review_diff`, security profile):

| Round | Received | Reproduced | Fixed | Dropped |
|---|---|---|---|---|
| 1 | 4 | 4 | 4 | 0 |
| 2 | 3 | 2 | 2 | 1 |
| 3 | 3 | 3 | 3 | 0 |

Round 1: a known denial to an AI token is reported before anything that leaves the question open; a plain-`http` redirect hop counts as not judged; `Crawl-delay` takes any number of decimals; `access.robots` reports the interval in force, not a wait. Round 2: a redirect chain cut at the limit counts as not judged; a DKAN `describedBy` link to another site has its own request purpose and is not an API request. Dropped in round 2: the other platform's probe redirecting to a disallowed endpoint of the detected platform (the run's own requests to that platform are judged themselves; see `DECISIONS.md`). Round 3 (after `v0.1.0`, released as 0.1.1): only DKAN's own dictionary endpoint counts as an API request, wherever else a `describedBy` link points; a refused probe of a platform named with `--platform` is still judged for the AI tokens; the summary for a hop that was not made no longer says a `robots.txt` was unread. Three rounds is the cap; round 3's fixes are checked by tests and mutations only.
