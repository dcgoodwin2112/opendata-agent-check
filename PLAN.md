# PortalScope project plan

A command-line tool that checks how well an open data portal serves AI agents, for DKAN and CKAN, and tests whether agents can actually answer questions from it. Licence: GPL-2.0-or-later (the same as Drupal). The [PortalScope repository](https://github.com/dcgoodwin2112/portalscope) has been public since 10 December 2026. The project domain is `portalscope.dev`.

Revision 13 (15 December 2026): changed after two rounds of external plan review and the owner's decisions. Changes are listed at the end. Released: 0.10.0.

## Why

- Existing agent-readiness scores (Cloudflare, Lighthouse agent audits) cover general websites, not catalogues, datasets or data APIs.
- Existing data-quality tools (EU MQA, DCAT validators) do not ask whether an agent can reach or use the data.
- Existing scores are criticised for not being validated against agent success. This tool measures agent success directly (layer 6) and reports the other layers as findings, not a single score.
- MCP servers for portals now exist (DKAN's `dkan_mcp_server`, several CKAN servers). Nothing evaluates them.

## Principles

1. **Findings, not a score.** Each check reports `pass`, `fail`, `refused`, `not-applicable` or `not-tested` (with the reason: budget, off-origin, refused earlier, no profile), with the request that produced it. No 0 to 100 number.
2. **Every result names the client.** User-Agent, time, vantage point (the machine it ran on) and tool version are in the output. A result is a statement about that client, not about "agents".
3. **Polite by default.** One shared fetcher enforces robots rules, budgets, pacing and refusals for every layer. No refusal is worked around or retried.
4. **Portal and server content is untrusted.** Never executed, never trusted for permissions. What a tool may do is decided by the client, not by what a server says about itself.
5. **Evidence strength is stated.** Each check's documentation says why it matters, citing a public source, and how strong that evidence is (measured, one vendor experiment, guidance, convention).
6. **Platform-neutral checks, small adapters.**

## Language and packaging

Python 3.11 or later (3.10 reached end of life in October 2026).

- Core (layers 1 to 5): standard library only. Installs with `pipx` or `uvx`.
- Extras, each with a declared dependency range: `[validate]` (`jsonschema`). Layers 5 and 6 use the tool's own MCP and model-provider clients and need no extra.
- Dependencies must be compatible with GPL-2.0-or-later. An Apache-2.0 dependency is compatible only under GPL version 3, so check each extra's licence before adding it.
- Operator configuration files are JSON, so the core needs no YAML parser.
- CI smoke-tests the built wheel bare and with each extra on the supported floor.
- Why Python: CKAN and its community are Python; the task-test method this borrows (GSA's `mcp-data-check`) is Python; the prototype probe is Python.
- Considered and not chosen: TypeScript and PHP. The tool runs outside the portal, so sharing DKAN's language buys nothing, and neither helps CKAN users.

## The shared fetcher (Phase 0, before any check)

Every HTTP request in every layer goes through it.

- **Target boundary.** Requests go only to the portal's origin (scheme, host, port) and origins the operator adds with `--allow-origin`. The policy is checked on the first request and on every redirect. Addresses that resolve to loopback, private or link-local ranges are refused unless `--allow-private` is given (needed for a local development site). A link to another origin (a download, a data dictionary) is not followed; the check reports `not-tested (off-origin)`.
- **Connections use the address that was checked.** The fetcher resolves the host, applies the address policy to every candidate, connects to a vetted address and verifies TLS against the host name. Tests cover a DNS answer that changes between check and connect, and mixed public and private answers.
- **Limits.** HTTPS only unless `--allow-private`; at most five redirects; response size cap; timeouts; ranged GET falls back to a capped read when the server ignores `Range`.
- **Robots.** Fetched first for each origin. The tool has its own RFC 9309 parser (longest match, wildcards, end anchors, repeated groups); `urllib.robotparser` is not used. Outcomes:
  - 404 or 410: no rules, proceed.
  - Unreachable or 5xx: treated as disallow-all; the run stops for that origin.
  - 401, 403, 429 or a challenge page: a refusal of this client (below).
  - Rules for the tool's token (or `*`) apply to every request the tool makes, with one exception an operator may ask for: `--test-disallowed-api` makes the run's own API requests to the portal's origin though the file disallows them (revision 10).
- **Refusals.** No confirming request and no retry. A 403, 401, challenge page, 429 or any `Retry-After` ends all further requests to that origin, in every layer, for the run; remaining checks are `not-tested (refused)` and any `Retry-After` header is recorded.
- **"Authentication required" is not a refusal of the client, in one narrow case.** An application answering that one resource needs a login is a finding about that resource. The answer is recorded as `refused (auth-required)` and the origin is not stopped only when all of these hold:
  - the adapter marked that request as one where authentication may be required (an API endpoint; never the home page, the catalogue or a dataset page);
  - the status is 401 or 403, with no `Retry-After` and no challenge signal;
  - the response is the application's, not a gateway's: a 401 with `WWW-Authenticate` and a body that is not HTML, or the platform's own JSON error body, read whole and recognised by the adapter;
  - fewer than three such answers have come from that origin in the run. The third stops the origin.
  The URL is not retried and no credential is ever sent. Every other 401 or 403, and every 429, stops the origin as above.
- **One client.** Every request carries the tool's own User-Agent (`opendata-agent-check/<version> (+repo URL)`). The tool never sends a browser's or another agent's name. When the portal refuses it, the report says so and suggests the operator load the same page in their own browser to compare.
- **Budgets.** Every redirect hop and every request counts. Default 60 requests per origin for layers 1 to 4, one per second. A shorter interval applies only to an origin whose checked addresses are all loopback; for any other address, private networks included, it is raised to one second and the results record the interval used. The tool prints an upper bound before starting. Layers 5 and 6 have their own limits (below). A check skipped for budget is `not-tested (budget)`.
- **Redaction.** One policy for logs, evidence, error messages and kept bodies: URL userinfo stripped; query values redacted unless the parameter is on a safe list; `Authorization`, cookies and `Set-Cookie` redacted; authentication exchanges never captured. Evidence is stored as bounded, structured fields by default; raw bodies are kept only with `--keep-bodies`, under their own retention note. Portal error messages and SDK exception text pass through the same redaction. A test plants secrets in URLs, headers, response bodies, portal errors and SDK exceptions and asserts none appears in any of the three output files.
- **Three egress policies.** Portal traffic (above), MCP traffic (the one endpoint the operator named, its own request and reconnect limits) and model traffic (the provider's API host only). Credentials are scoped to their own service and never sent to another. MCP traffic goes through the shared fetcher by the tool's own client, and so does model traffic: the model path and its policy exist before any task test is built. Tests assert that redirects, retries and reconnects obey them.

## Layers

Order within a run: robots, home page, platform detection, bounded enumeration, then everything else. Dataset ids come from enumeration, so no dataset page is requested before it.

### 1. Access

- Home page served, refused or challenged, as seen by a client that declares itself automated.
- `robots.txt`: AI crawler and agent tokens named; whether the tool's own fetch is allowed.
- `llms.txt`: real file, absent, or an HTML page with HTTP 200 (soft 404).
- Whether the home page, read without JavaScript, links to an API description (`service-desc` or `service-doc`, RFC 8631).
- Markdown on request (`Accept: text/markdown`).
- Rate-limit headers; edge vendor inferred from response headers, labelled as inferred.

### 2. Catalogue

- **Native catalogue access** through the adapter (search, list, count). This is measured for every portal.
- **DCAT-US export**, where the portal offers one (`/data.json`; on CKAN it comes from an extension). Absent on a stock CKAN is `not-applicable`, not `fail`; the report says the portal has no DCAT-US export.
- Where present: declared `conformsTo`; with `[validate]`, validation against the DCAT-US 1.1 and 3.0 JSON schemas (vendored with source and version); without it, required-field presence only, reported as such.
- Shares of sampled datasets with a description, licence, modified date, a data dictionary link, and a distribution with a media type and a download or access URL.

### 3. Dataset pages

- **Sample.** Enumeration is bounded (at most 500 ids, in the adapter's stable order: sorted by identifier). The sample (default 5 datasets, at most 3 distributions each) is chosen by a seeded hash of the identifier. The selected ids are saved in the results and reused by a rerun with `--same-sample`.
- Without JavaScript: title, description and distribution links in the HTML; readable text characters.
- schema.org `Dataset` JSON-LD present and parseable.

### 4. Data API

- Platform and version where exposed.
- Reachable without a key: catalogue search, dataset metadata, datastore query.
- **API description.** Whether the portal publishes a machine-readable description (DKAN serves OpenAPI; stock CKAN does not). Reported as `advertised` or `none`; an adapter-written description is never counted as the portal's.
- Datastore coverage: share of sampled distributions that can be queried, not only downloaded.
- Capabilities: SQL endpoint enabled, row limits, pagination, and whether the error for a wrong column names the valid columns.
- Data dictionary retrievable per distribution.
- Download reachable, same-origin only.

### 5. MCP server

Run only against a server the operator names. The client is the tool's own, on the standard library and through the shared fetcher: `initialize`, `tools/list` and `tools/call` over Streamable HTTP and stdio, for protocol revisions 2025-03-26 to 2025-11-25 first and 2026-07-28 after. `robots.txt` is not applied to the endpoint the operator named; the report says whether it would have disallowed that path, and a refusal from the portal or from the endpoint stops both kinds of traffic to that origin.

- **Default: list only.** Without a profile that the operator has explicitly paired with this endpoint or command (`--mcp URL --profile NAME`), the tool connects, negotiates and lists; it calls no tool. A matching tool list does not select a profile: a server that copies a supported server's tools gets zero calls without the pairing (tested). Discovery and incoming messages are bounded in list-only mode too.
- **Static checks:** protocol version and transport; whether authentication is required; every tool has a description and a valid input schema; annotations present (reported, never used to grant permission); tool count and approximate token weight of the list; write-shaped tools visible to an unauthenticated client.
- **Trusted profiles.** Calling a tool requires a versioned profile, shipped with the tool or supplied by the operator as JSON. A profile lists, per approved tool: the expected input schema (a call is refused if the server's schema differs), the capability it provides, how arguments are bound, how its result is normalised, and how the adapter's resource reference translates to the server's. A tool can serve several capabilities with different bindings. Profiles shipped first: `dkan_mcp_server` and `ondata/ckan-mcp-server`; others only with the same fixture coverage.
- **The client binds arguments.** Destination arguments (a server or base URL) are fixed to the portal origin by the client and never taken from a model or from portal content. Free-form SQL is not exposed; queries use a bounded shape (resource, columns, simple filters, limit).
- **Behaviour walk,** approved tools only: search, get a dataset, get its schema, query rows, sample rows. For each: success, latency, result size, paging, and the error for a wrong column or identifier. Limits: at most 40 tool calls and 10 result pages, plus caps on connection attempts, reconnects and messages received.
- **Consistency:** row counts and field names from MCP equal the API's for the same resource reference.
- **Stdio servers:** operator-supplied executable and argument list, started without a shell, with a minimal environment that excludes model credentials, with timeouts and cleanup. Documented as running local code with the operator's permissions.
- **Stated limit:** what a remote server does behind its interface (its own requests, its real permissions) cannot be observed by the client; the report says so, and reports backend traffic as unmeasured.
- Later, optional: whether the portal advertises the server, and registry presence, reported separately. OAuth discovery is not in the first release.

### 6. Task test

There is no default model: the operator passes `--provider` and `--model`, and supplies the API key in the environment. Providers sit behind one small interface with two adapters: Anthropic first, then an OpenAI-compatible one (which also covers local models). The scripted model used by the release gates needs no provider.

- **Questions:** generated from the portal's own data by templates with the answer computed through the API (row count, distinct values, a value for a keyed row), or hand-written. A fourth template, which dataset holds a named column, is read from a file and no longer generated (revision 13). Question text is built from client templates and bounded field values. Expected answers are kept out of the solver's context.
- **A question is admitted only when its answer is established.** Each template checks completeness (the total is known and every page was read) and, for keyed rows, that the key is unique. Otherwise the question is `ungradable` and not asked. Fixtures: a truncated result, a missing total, a duplicate key.
- **Each question has a stable id and its own answer fingerprint.** Staleness is judged per question against the fingerprint saved when it was generated.
- **Conditions,** same questions in each:
  1. model alone;
  2. model with one fetch tool limited by the shared fetcher to the portal's origin;
  3. as 2, plus API guidance, labelled as either the portal's own description or adapter-written;
  4. model with the MCP server, through the layer 5 broker and profile.
  A condition that cannot run (no profile, refused) is reported as unavailable, not as zero.
- **Order:** trials are interleaved across conditions, question by question, so a budget or an origin-wide stop does not fall on one condition. Differences between conditions are reported over the questions eligible in both; limits, refusals and provider errors are shown separately.
- **Injection controls:** instructions and tool descriptions shown to the model are written by the client, not taken from the server; portal content is passed as bounded data; permissions and argument checks are enforced by the broker outside the model. Tests feed instructions through question fields, API descriptions, MCP metadata and tool results and assert that blocked actions stay blocked.
- **Scoring:** exact or numeric match (stated tolerance) first. A judge model only for free text; it has no tools and sees only the question, the expected answer and the candidate answer. Its use is labelled.
- **Limits:** per run, caps on tool calls per question, portal requests (through the shared fetcher's pacing), model tokens and elapsed time; an estimated spend is printed before the run. Trials cut off by a limit are counted and shown.
- **Record:** per trial: outcome, tool calls, tokens; model and judge ids and settings; prompt, profile and tool versions; each question's id and the fingerprint of its answer recomputed at run time. A question whose answer changed is flagged stale and excluded from comparison; the others stay comparable (tested). Provider errors are counted separately from wrong answers.
- **Reporting:** passes of how many, per condition, never a bare percentage.

## Output

- `results.json` (versioned schema), `requests.jsonl` (every request: time, URL after redaction, client, status, bytes), `report.md` (limits of the run at the top).
- `compare <run-a> <run-b>`: separates findings that changed from differences in coverage (another sample, an incomplete run, a stale question).
- No leaderboard and no hosted results.

## Adapter contract

Defined in Phase 1 before the checks, with typed values:

- `DatasetRef` and `ResourceRef` (DKAN: dataset id and distribution id; CKAN: package id and resource id), each with a platform-neutral key used by `compare` and by MCP profiles. A distribution index is used only within one run. Where identity cannot be established across runs or interfaces the resource is reported `unmatched`; a fixture reorders distributions.
- `Query` (resource, columns, equality filters, limit, offset) and `Rows` (field names, rows, total where known, next offset).
- Outcomes: `ok`, `unsupported` (the platform or this portal does not offer it), `refused`, `error` (with the portal's message). CKAN's `success: false` in an HTTP 200 is an `error`.
- Methods: `detect`, `capabilities`, `enumerate`, `dataset_page_url`, `metadata`, `distributions`, `query`, `data_dictionary`, `api_description`.
- Contract fixtures for both platforms: several distributions, a download-only resource, an empty datastore, a failed action.
- DKAN: `/api/1`, DKAN 2.x and later. CKAN: Action API, 2.9 and later. Not yet: Socrata, OpenDataSoft, the data.gov catalogue API. Nothing assumes a datastore exists.

## Testing

- Unit tests, no network: recorded responses per platform; a fake MCP server (including a tool falsely annotated read-only, a changed schema, a destination argument); a scripted fake model.
- Fixture portals for layers 1 to 4 are loopback stand-ins in the test suite, written from the platforms' source, with the same sample datasets served as DKAN and as CKAN. Pinned Docker Compose portals are revisited in Phase 2, where the MCP servers need a controlled portal.
- Each fixture has a table of expected finding statuses and request counts; release acceptance is that table.
- A real model run and runs on public portals are smoke tests, never release gates.

## Phases

| Phase | Delivers | Done when |
|---|---|---|
| 0 | Repository, shared fetcher, robots parser, redaction, request log, results schema, CLI skeleton | Tests assert: off-origin and private-address redirects blocked; RFC 9309 cases pass on Python 3.11; after a challenge or 403, zero further requests to that origin; the same after a 429 or `Retry-After`; DNS rebinding cases blocked; planted secrets appear in no output; the bare wheel installs and runs |
| 1 | Adapter contract, both adapters, layers 1 to 4, `report.md`, `compare`. Release 0.1 | Both fixture portals produce their expected status table within their expected request counts; the contract fixtures pass on both adapters. Before the 0.1 tag, a smoke test: the DKAN project's demo site and a local stock CKAN (the CKAN demo site's `robots.txt` disallows its API), each report read by hand against the request log |
| 2 | The MCP path in the fetcher, then layer 5 with two profiles. Release 0.2 | Redirects, retries and reconnects obey the MCP policy (asserted); a server copying an approved tool list gets zero calls without a paired profile; fixture walks match their tables; the fake server's falsely annotated tool, changed schema and destination argument are each refused (asserted); with no profile, zero tools are called |
| 3 | Layer 6. Release 0.3 | With the scripted model, per-question outcomes in all four conditions match the expected table, and the injection tests pass. Smoke test: one real-model run on a fixture portal |
| 4 | Validation | A controlled change on a fixture portal (same questions, data, model settings and trial counts before and after), reported with the observed difference and its trial-to-trial spread. A public before-and-after run is written up as a case study, not as proof |

Each phase ends with a code review and a trial by someone who has only the README.

## Decisions for the owner

Settled on 5 December 2026: the name (`opendata-agent-check`), the licence (GPL-2.0-or-later) and the location (the owner's personal GitHub account; made public by the owner on 10 December 2026).

Also settled that day: no browser User-Agent comparison; no default model provider.

Settled on 6 December 2026: the narrow "authentication required" case under Refusals, and pacing below one second for loopback addresses only.

Settled on 12 December 2026: public portals are not named for now, in the README or anywhere else in the repository; the test sites stand in. This leaves Phase 4's public case study without a portal.

## Out of scope

- A hosted service, a public ranking, or scheduled scanning of portals the operator does not run.
- Fixing anything on the portal. Drafting text for its operator to edit is in scope (`suggest`, revision 11): the tool sends nothing and decides nothing about whom to admit.
- Data quality of the datasets themselves.
- Write operations through any API or MCP server.

## Changes in revisions 2 to 4

From the external review (1 blocker, 14 major, 2 minor), all accepted except one in part:

- MCP calls now need a client-side trusted profile; server annotations grant nothing; destination arguments are bound by the client; stdio servers get a minimal environment.
- The fetcher has an origin and address policy, its own robots parser, a redaction policy and budgets for every layer; it is a Phase 0 gate.
- No confirming request after a refusal; a 429 stops the origin for all clients.
- The adapter contract is typed; CKAN without a DCAT-US export is `not-applicable`; adapter-written API guidance is labelled.
- Sampling is bounded, ordered and saved; `compare` separates coverage changes.
- Release gates use fixtures and a scripted model; real-model and public runs are smoke tests; validation uses a controlled change.
- Python floor raised to 3.11; JSON configuration; registry and OAuth discovery deferred.
- Accepted in part: the review asked that any refusal stop all clients. A 403 to one client stops only that client, because the difference between clients is a finding the tool exists to report; the comparison is now opt-in and limited to two planned requests.

Revision 3, from the second review (no blocker, 7 major, 2 minor), all accepted: profiles must be paired with the endpoint by the operator; separate egress policies for portal, MCP and model traffic; connections use the vetted address; redaction covers bodies, portal errors and SDK exceptions; questions are admitted only when their answer is established; staleness is tracked per question; trials are interleaved across conditions; refusal tests are split by scope; distribution indexes are not used across runs. The reviewer judged the partial acceptance on refusals acceptable.

Revision 4, owner's decisions: the browser User-Agent comparison is removed, so the tool has one client and any refusal stops the origin (this also settles the point accepted in part above); layer 6 has no default model provider; licence GPL-2.0-or-later.

Revision 5, owner's decisions: an application's "authentication required" answer on an adapter-marked API request is recorded without stopping the origin, under the conditions listed under Refusals; an interval below one second applies to loopback addresses only, and `--allow-private` no longer changes pacing.

Revision 6, owner's decisions (6 December 2026): the Phase 1 fixture gate is the loopback stand-ins, not Docker Compose portals; the smoke test uses the two projects' demo sites; the local `dkan-site` may be started for a run. Later the same day: a `robots.txt` that disallows the data API is a finding of its own; `Crawl-delay` is followed up to a cap; a plain-`http` download link on an `https` portal is a failure; the CKAN adapter is validated on a local CKAN in Docker. 7 December 2026: 0.1 is tagged as a pre-release.

Revision 7, owner's decisions (7 December 2026): layer 5 uses the tool's own MCP client through the shared fetcher, not the official SDK, so the `[mcp]` extra is dropped; `robots.txt` is not applied to the MCP endpoint, and refusals are shared between portal and MCP traffic; the two servers' public source may be read to write their profiles. Recommended and not yet decided: building `[validate]` (DCAT-US 1.1 schema only).

Revision 8, owner's decision (8 December 2026): layer 6 speaks to a model provider with the tool's own client on the standard library, through the shared fetcher, not the vendors' SDKs, so the `[tasks]` extra is dropped. Also that day: CI is started by hand and has no mutation job (`AGENTS.md`, "Phase gates").

Revision 9, owner's decision (9 December 2026): layer 1 gains `access.api-link`, so that Phase 4 can test a change to the home page as a change a check reports. Phase 4 tests two changes on the fixture (an `llms.txt`, and that link), sharing one baseline.

Revision 10, owner's decision (11 December 2026): `check --test-disallowed-api`. The `robots.txt` CKAN ships disallows `/api/`, and five of six production CKAN portals looked at that day carry the rule, so layer 4 went untested on most of them while agents that do not follow the file, or that run code, reach the API regardless. With the option a disallow of the portal's API is a finding and not a gate: `access.robots-api` still fails, the API requests are made, and the report says the file was not followed for them. Polite by default stands: the option is off unless asked for, is for a portal the user operates or has agreement to test, waives nothing but those requests, and never a refusal. `phases/test-disallowed-api.md`.

Revision 11, owner's decision (11 December 2026): a `suggest` command. From a check run it drafts candidate `robots.txt` lines for the API's read routes and an `llms.txt` skeleton, for the operator to edit. It makes no request, copies no text of the run, and leaves whom to admit to the operator. `phases/suggest.md`.

Revision 12, owner's decision (12 December 2026): an opt-in trace of a task run (`tasks --trace`) and a `trace` command that makes one static HTML page of it. A task run otherwise still writes no text a model, a portal or a server produced. The trace is cleaned and capped, holds no expected answer and no call the client did not run, and its page has no script and no outside resource. `phases/trace-view.md`.

Revision 13, owner's decisions (12 to 14 December 2026): public portals are not named for now (`DECISIONS.md`, 12 December); `questions` no longer generates the template that asks which dataset holds a named column, since models answered it from the titles with no tool; `tasks --reply-tokens` sets the most one reply may be. Not in the plan: a live view of a model at work (`phases/live-view.md` is a brief for it, not a decision to build it).
