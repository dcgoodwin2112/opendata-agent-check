# Phase 2: MCP egress policy, layer 5, two profiles

Tier: Full throughout (anything MCP). Driver: claude-fable-5-2 (`REVIEWERS.md` default for this phase). Branch: `phase-2`. Source: `PLAN.md` revision 7, "Safety rules" (three egress policies, redaction), "Layers" 5, "Testing", and the Phase 2 row.

Status: **started.** Plan review: codex `review_plan`, 10 received (1 blocker, 8 major, 1 minor), all accepted and folded in below.

## Goal and scope fence

`check URL --mcp ENDPOINT [--profile NAME]` connects to one MCP server the operator named, lists its tools and reports static findings. With a profile the operator paired with that endpoint, it walks the approved tools and compares their answers with the portal API's. Results schema 0.3 adds an `mcp` section and layer 5 findings.

Out of scope: layer 6 and any model call; OAuth discovery; registry presence; whether the portal advertises the server; write operations; free-form SQL through MCP; profiles beyond the two named in the plan.

## Decided by the owner (7 December 2026)

1. The MCP client is the tool's own, on the standard library, through `Fetcher`. No SDK and no `[mcp]` extra. `Fetcher` gains one path: a POST to the single paired endpoint with a JSON body and a bounded, streamed read (JSON or SSE), charged to an MCP budget, on the vetted address, logged in structured form.
2. `robots.txt` is not applied to the MCP endpoint; whether it would disallow the path is reported as evidence. Refusals are shared across portal and MCP traffic.
3. The two servers' public source may be read to write the profiles.

Still the owner's, when reached: a local smoke run against each real server (after the fixture gate); the 0.2 tag.

## Protocol facts the client rests on

Read from modelcontextprotocol.io on 7 December 2026 (specification pages for 2026-07-28 and 2025-11-25: transports, lifecycle, tools, pagination). Nothing below has been run. (Since run: stage 9 read the 2026-07-28 pages again on 8 December and spoke that revision to the local DKAN server; `phase-2-stage-9.md` has the exact names.) Not read yet: the 2025-11-25 client pages (sampling, elicitation, roots) and the verbatim annotation defaults.

**There are two generations of the protocol and the client must speak both.** Revisions: 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25, 2026-07-28. Both real servers speak the older generation; DKAN's also speaks 2026-07-28 (see "The two servers").

| | 2025-11-25 and earlier | 2026-07-28 |
|---|---|---|
| Start | `initialize` request, then `notifications/initialized` | None. Every request carries its version and client capabilities in `_meta`; `server/discover` is optional for the client |
| Session | Optional `MCP-Session-Id` from the server, sent back on every request; 404 means start again; `DELETE` to end | None |
| HTTP | POST; server may also offer a GET stream; SSE may be resumed with `Last-Event-ID` | POST only; GET and DELETE answer 405; streams are not resumable |
| Required headers | `Accept: application/json, text/event-stream`; `MCP-Protocol-Version` after `initialize` | The same `Accept`; `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` for `tools/call`, on every POST |
| Wrong version | The server answers `initialize` with a version it supports; the client disconnects if it cannot speak it | 400 with error -32022 listing `supported` |
| Server-to-client requests | Sampling, elicitation, roots, as requests on the stream | Only inside an `InputRequiredResult` to `tools/call`, and only for capabilities the client declared |

Common to both:

- A request is answered as `application/json` or as `text/event-stream`; the client must accept both. A notification is answered 202 with no body.
- stdio: one JSON-RPC message per line, no embedded newlines; the server's stderr is free-form logging and is not evidence of an error.
- `tools/list`: `cursor` in, `tools` and optional `nextCursor` out. Cursors are opaque; an empty string is a valid cursor; no `nextCursor` ends the list.
- Tool: `name`, optional `title` and `description`, `inputSchema` (required, a JSON Schema object), optional `outputSchema` and `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`). The specification itself says annotations are untrusted.
- `tools/call`: `name` and `arguments` in; `content` (text, image, audio, resource link, embedded resource), optional `structuredContent`, `isError` out. A protocol error is a JSON-RPC error; a tool's own failure is a normal result with `isError: true`.
- The HTTP+SSE transport of 2024-11-05 is deprecated. It is detected (a POST answered 400, 404 or 405, then a GET whose first event is `endpoint`) and reported, not spoken.
- The client declares no capabilities. A server request it did not ask for is answered with an error (older generation) or treated as a tool call that could not complete (2026-07-28), and counted.
- An initial 401 is recorded as "authentication required" and ends the MCP part of the run. No OAuth metadata is fetched and nothing is retried.

Consequences for this phase: the client speaks the `initialize` generation first (2025-11-25, accepting 2025-06-18 and 2025-03-26), because both servers support it and one supports nothing newer. 2026-07-28 is a later stage (9): until then a server that speaks only 2026-07-28 is reported as "protocol revision not supported by this tool". "Protocol version and transport" in C10 reports what the server answered.

## The two servers

Read from source on 7 December 2026; neither was run. Tool schemas and result shapes are recorded with the profiles in stage 7.

| | `dkan_mcp_server` (Drupal `mcp_server` 2.0.0-beta7, PHP SDK 0.9.0) | `ondata/ckan-mcp-server` 0.4.147 (TypeScript SDK 1.27.1) |
|---|---|---|
| Transports | Streamable HTTP at `/mcp` (path configurable); stdio through `drush mcp:server` | stdio (default); Streamable HTTP at `/mcp`, POST only |
| Revisions | 2024-11-05 to 2025-11-25, and 2026-07-28 | 2024-11-05 to 2025-11-25 |
| Session | `initialize` required; `Mcp-Session-Id` on every later request; 404 when expired | Stateless; `initialize` not required over HTTP; no session id |
| Answers | JSON normally; SSE possible | JSON only |
| Authentication | Drupal permission `access mcp server`, ungranted by default: 401, JSON-RPC -32001, `WWW-Authenticate: Bearer`. Anonymous only where the site grants it; otherwise OAuth 2 | None |
| Tools | 38: 25 read, 13 write. A tool the caller may not use is not listed | 20, all annotated read-only |
| Destination arguments | None on read tools | `server_url` on 18 tools, `endpoint_url` on one |
| Free-form queries | None; structured query JSON | SQL (`ckan_datastore_search_sql`), SPARQL, Solr |
| Results | JSON text and identical `structuredContent`; `outputSchema` declared | Markdown by default; `response_format: "json"` gives JSON text, `structuredContent` on some tools only; cut at 50,000 characters with `_truncated` |
| Errors | Unknown tool or bad arguments: JSON-RPC -32602. Bad id or column: `isError` result; unknown column names the available columns | Everything, unknown tool included: `isError` result. Text depends on the CKAN portal's answer |
| Server-initiated requests | None | None |
| Identifiers | Dataset UUID; distribution UUID; datastore tools take `identifier__version` or a distribution UUID | Package id or name; resource id |
| Behind the interface | In-process calls to DKAN services | HTTP to the CKAN API with a browser User-Agent; `robots.txt` not read; caches answers 60 to 3600 s; 5 requests a second per host |

What this means for the design:

- A default `dkan_mcp_server` answers 401. Without OAuth (out of scope) the walk runs only where the site grants anonymous access; elsewhere layer 5 reports "authentication required" and stops. A bearer token supplied by the operator is not in this phase.
- The CKAN profile binds `server_url` to the portal origin on every call, asks for `response_format: "json"`, and approves neither the SQL nor the SPARQL tool. Its read-only annotations cover both, which is the plan's "annotations grant nothing" case from a real server.
- The CKAN server's cache means its row counts can lag the API's by up to five minutes; C12 says so and compares within one run.
- ~~The CKAN server reaches a portal whose `robots.txt` disallows `/api/` for this tool; layer 5 can pass where layer 4 was `not-tested`.~~ Reversed by the owner on 8 December 2026: where `robots.txt` stopped this run's own API requests, the portal's origin is not handed to a server, and those steps are `not-tested (robots-disallowed)`.
- The hosted CKAN instance is a third party's service with a per-address limit. It is never a default and never used in tests.

## Ledger

| ID | Acceptance item | Test |
|---|---|---|
| C1 | Every MCP connection goes to the operator's endpoint at its vetted address; a redirect, retry or reconnect to any other origin or address is refused | `test_mcp_client.OneEndpoint` (transport; `tools/call` side in stage 3) |
| C2 | Capped, each with a test that nothing more is sent after the cap: HTTP requests (every retry and the session teardown included), connection attempts, reconnects, messages received, decoded bytes per message (enforced before parsing), elapsed time for the whole session (an SSE stream that never completes a message ends on the deadline), tool calls (40), result pages (10). The same framing and time limits apply to stdio. Reaching a cap is `not-tested (budget)` | `test_mcp_client.Caps` (HTTP transport); `test_mcp_broker.Refusals.test_the_call_budget` and `test_mcp_walk.Budgets` (tool calls and result pages); stdio stage 6 |
| C3 | With no profile, zero `tools/call` messages are sent, whatever the server lists | `test_mcp_static.ListOnly.test_the_fake_server_is_listed_and_nothing_is_called`; `test_cli.McpOptions.test_list_only_run` |
| C4 | `tools/call` is emitted by one broker only, for HTTP and stdio alike. It requires a versioned profile the operator paired with this endpoint or command, a listed schema equal to the profile's, bound and validated arguments, and a destination fixed to the portal origin. A server that copies an approved tool list gets zero calls without the pairing. Each denial is asserted as zero calls on the wire, beside a positive control | `test_mcp_broker.Control`, `.Refusals`, `.ListChanges` (HTTP; stdio in stage 6) |
| C5 | A tool whose input schema differs from the profile's is not called; the finding names the tool | `test_mcp_broker.Refusals.test_a_schema_that_differs_from_the_profiles`, `.test_numbers_are_compared_as_written`; `.Finding.test_a_changed_schema_fails_and_names_the_tool` |
| C6 | A tool annotated read-only that the profile does not approve is not called | `test_mcp_broker.Refusals.test_a_tool_the_profile_does_not_approve` |
| C7 | A destination argument is bound to the portal origin by the client; a value from portal content or the server never reaches it | `test_mcp_broker.Destinations` |
| C8 | Server requests to the client (sampling, elicitation, roots) are answered with an error and counted | `test_mcp_client.ServerRequests` |
| C9 | MCP log entries are structured: endpoint query values suppressed, session identifiers and payloads never written, errors mapped to fixed categories; secrets the operator supplied are registered with the redactor before any text is emitted. Planted secrets in MCP URLs, headers, tool results, server errors, exceptions and a stdio child's stderr appear in none of the three files, nor on stdout or stderr | `test_mcp_client.Log` (request log and client state); `test_secrets_e2e.PlantedInAnMcpServer` (the three files and the console); stdio in stage 6 |
| C10 | Static findings: protocol version and transport, authentication required, description and valid input schema per tool, annotations present, tool count and approximate token weight, write-shaped tools visible unauthenticated | `test_mcp_static.Connect`, `.Tools`, `.Robots` (input schemas: shape only, until `[validate]` is decided) |
| C11 | Behaviour walk per capability (search, get dataset, get schema, query rows, sample rows): success, latency, result size, paging, and the error for a wrong column or identifier | `test_mcp_walk.Table`, `.Shapes`, `.Judging`, `.Hostile` |
| C12 | Consistency compares like with like: totals only when both sides give one; returned rows and field names only for the same resource reference, filters, columns and page bounds, asked of the API for the purpose. Missing or truncated evidence is `not-tested`; a resource whose identity cannot be matched is `unmatched`; a mismatch is a `fail` naming the resource | `test_mcp_consistency` (`Totals`, `Fields`, `Rows`, `Evidence`, `Unmatched`, `Shape`) |
| C13 | Stdio: executable and arguments from the operator, no shell, minimal environment (no model or cloud credentials), timeout, the process is gone after the run | `test_mcp_stdio.Starting`, `.Stopping`, `.Caps` |
| C14 | Both fake servers produce their expected status table within their expected call counts | `test_mcp_profiles.Dkan.test_the_expected_table`, `.Ckan.test_the_expected_table` |
| C15 | The bare wheel installs with no dependency and runs the list-only check against the fake server on Python 3.11 | CI `wheel` job: `tools/wheel_mcp_check.sh` with the installed wheel, and the shipped profiles' digests; the script itself is run against the source tree by `test_wheel_check.WheelCheck` |
| C16 | A refusal from the portal's origin (429, `Retry-After`, challenge) suppresses MCP initialisation, reconnects and teardown to that origin, and a refusal on the MCP endpoint stops portal requests to it | `test_mcp_client.SharedRefusals` |
| C17 | List-only discovery runs when no platform was detected or no dataset could be sampled; only the checks that need portal data are skipped | `test_mcp_static.ListOnly.test_it_runs_with_no_platform_and_with_no_sample` |
| C18 | `--same-sample` still reads a 0.2 `results.json`; `compare` reports another MCP endpoint, command, profile version, or list-only against walked, as a coverage difference, not a changed finding | `test_mcp_static.Compared`; `test_cli.McpOptions.test_a_sample_is_reused_from_a_file_of_the_earlier_schema` (endpoint and schema now; command, profile and mode when stages 3 and 6 add them) |

## Stages

| # | Stage | Delivers | Ledger |
|---|---|---|---|
| 0 | Fake MCP server | `tests/mcp_fake.py`: a loopback Streamable HTTP server and a stdio script, stdlib only, serving the fixture datasets and recording every message it receives. Switches: redirect, reconnect storm, oversized message, a stream that never completes, server-initiated request, 401, 429, changed schema, falsely annotated tool, destination argument, copied tool list | supports all |
| 1 | MCP path in `Fetcher` | POST to the one paired endpoint, bounded streamed read, MCP budget and deadline, structured log entries, the shared origin stop. `mcpclient.py` speaks `initialize` and `tools/list` only and exposes no session or generic sender | C1, C2, C8, C9, C16 |
| 2 | List-only mode and static findings | `--mcp`, placed in the run so it does not depend on platform detection or sampling; results schema 0.3 (`mcp` section, layer 5 findings) with 0.2 still readable; `compare` coverage rules; report section with the stated limit on what a remote server does behind its interface | C3, C10, C17, C18 |
| 3 | Profiles and the broker | Profile JSON format and schema, pairing recorded in results, the broker as the only emitter of `tools/call`, schema comparison, argument binding, the refusals. No walk yet: the positive control is one approved call | C4, C5, C6, C7 |
| 4 | Behaviour walk | Walk over approved tools with the sample from layers 1 to 4, bounded query shape, paging, error probes | C2, C11 |
| 5 | Consistency | Paired API and MCP queries of the same shape | C12 |
| 6 | Stdio | `--mcp-command` with an argument list, no shell, environment allowlist, framing and time limits, cleanup; through the same broker | C2, C4, C13 |
| 7 | Shipped profiles | `dkan_mcp_server` and `ondata/ckan-mcp-server` profiles, each with a fake built from the server's tool definitions and an expected table | C14 |
| 8 | Packaging, README, CI | Wheel job runs the list-only check against the fake; README layer 5; `docs/checks.md` rows | C15 |
| 9 | 2026-07-28 | The stateless generation: per-request `_meta` and headers, `server/discover`, fallback between generations charged to the budget | C1, C2, C10 |

Order matters: nothing can send `tools/call` before stage 3, and the walk (stage 4) is written against the broker, never against the client.

## Risks

- **Our reading of the protocol.** An own client can be wrong about the specification where a fake written by the same hand agrees with it. The fakes for stage 7 are written from the real servers' source, and the smoke runs are the check.
- **`Fetcher` gains POST.** It is confined to the one paired endpoint and one purpose; a mutation asserts no other caller can reach it.
- **Tool results are untrusted text.** They are bounded, never written whole, redacted, and never interpreted as instructions. Only counts, field names and timings reach the results.
- **A profile is a grant.** A wrong profile calls a tool that writes. Shipped profiles approve read tools only, and the schema comparison is exact.
- **MCP servers make their own requests** to the portal. The portal's `robots.txt` and budget do not cover them; the report says backend traffic is unmeasured.
- **Robots and MCP.** Not applied to the endpoint (decision 2); refusals are shared across both kinds of traffic (C16).

## Stage log

| Stage | Tests | Mutations | Review |
|---|---|---|---|
| 0 Fake MCP server | `tests/test_mcp_fake.py` (12) | n/a: test-only | Small tier; phase-end pass |
| 1 MCP path, client that lists | `tests/test_mcp_client.py` (89), `tests/test_sse.py` (10); suite 592 | 148 added, 18 re-pointed after the pacing refactor; 529/529 killed | Plan: codex 12/12 accepted. Stage: codex security 7 received, 7 reproduced by read, 7 fixed. Confirmation 1: 4 received, 3 fixed, 1 dropped (listed header values are already reduced by the redactor; test added as evidence). Confirmation 2: 5/5 fixed. Confirmation 3 (cap): 4/4 fixed, verified by tests and mutations only. Design as built: `phase-2-stage-1.md` |
| 1 extra testing (asked for by the owner) | `tests/test_mcp_adversarial.py` (79, by an independent tester), `LaterReview` in `tests/test_mcp_client.py` (13), `tests/test_sse.py` (12, with a split-invariance test over 300 random streams); suite 686 | 24 added, 8 re-pointed; 553/553 killed | Codex security, round 4: 4 received, 4 reproduced by failing test, 4 fixed. Independent tester: 6 findings (7 failing tests), 6 reproduced, 6 fixed; 8 contract ambiguities, 3 settled in code (a `method` in a JSON answer, repeated keys, byte order mark), 5 written into the design. Confirmation of these fixes: 4 received; 3 reproduced by failing test and fixed (verified by tests and mutations only); 1 reproduced by read and kept as a stated limit (`DECISIONS.md`: a session id the portal repeats in a later GET response). Second confirmation, asked for by the owner: 2 received, 2 reproduced by failing test, 2 fixed (a disguised session id in server text; a challenge page that stalls after its marker), verified by tests and mutations only |
| 2 List-only mode, static findings | `tests/test_mcp_static.py` (55), `test_cli.McpOptions` (4), `test_secrets_e2e.PlantedInAnMcpServer` (4); suite 773 | 131 added; 681/681 killed | Plan: codex 12 received, 11 accepted, 1 declined (tool names are written; `DECISIONS.md`). Stage: codex security 6 received, 6 reproduced by failing test, 6 fixed. Confirmation 1: 3 received; 2 fixed from failing tests, verified by tests and mutations only; 1 put to the owner, who dropped the hash of a hidden path (no id is written for one). Confirmation 2: 4 received, 4 reproduced by failing test, 4 fixed. Confirmation 3 (cap): 5 received, 5 reproduced by failing test, 5 fixed, verified by tests and mutations only. Every round found a major issue: the phase-end audit should start with redaction of redirect targets and with `compare`. Design as built: `phase-2-stage-2.md` |
| 3 Profiles, the grant, the gate | `tests/test_mcp_broker.py` (44), `test_cli.McpOptions` (+3); suite 821 | 125 added; 801/801 killed | Plan: codex 10 received (1 blocker), 9 accepted, 1 declined (`nextCursor: null`; `DECISIONS.md`). Stage: codex security 5 received, 5 reproduced by failing test, 5 fixed. Confirmation 1: 4/4 fixed. Confirmation 2: 3/3 fixed. Confirmation 3 (cap): 3/3 fixed, verified by tests and mutations only. Every round found at least one major issue in how an approval ends: the phase-end audit should start there. Design as built: `phase-2-stage-3.md` |
| 4 Behaviour walk | `tests/test_mcp_walk.py` (39); suite 862 | 131 added; 916/916 killed | Plan: codex 12 received, 12 accepted. Stage: codex security 4 received, 4 fixed. Confirmation 1: 3/3 fixed. Confirmation 2: 6/6 fixed (one changed behaviour: a tool the server marks as writing is not called). Confirmation 3 (cap): 3/3 fixed, verified by tests and mutations only. Smoke: 16 calls against a local `dkan_mcp_server`, all findings as expected. Design as built: `phase-2-stage-4.md` |
| 5 Consistency with the API | `tests/test_mcp_consistency.py` (41); suite 903 | 68 added; 984/984 killed | Plan: codex 10 received, 10 accepted. Stage: codex security 6 received, 6 reproduced by failing test, 6 fixed. Confirmation 1: 3/3 fixed (one changed the design: comparison needs the profile's `comparable`). Confirmation 2: 3/3 fixed. Confirmation 3 (cap): 3/3 fixed, verified by tests and mutations only. Every round found a way to judge unlike evidence: the phase-end audit should read `checks/mcpconsistency.py` whole. Smoke: local `dkan_mcp_server`, final code, all three findings pass for both resources. Design as built: `phase-2-stage-5.md` |
| 6 Stdio | `tests/test_mcp_stdio.py` (55), with `tests/stdio_child.py`; suite 958 | 70 added; 1054/1054 killed | Plan: codex 11 received, 10 accepted, 1 declined (stdio caps keep HTTP's mapping to findings). Stage: codex security 7 received, 7 reproduced by failing test, 7 fixed. Confirmation 1: 5/5 fixed. Confirmation 2: 5/5 fixed (the signal handler was redesigned). Confirmation 3 (cap): 5 received, 4 fixed and verified by tests and mutations only, 1 declined (process-group id reuse; `DECISIONS.md`). No round came back clean: the phase-end audit should read `mcpstdio.py` whole. No real stdio server was run. Design as built: `phase-2-stage-6.md` |
| 7 Shipped profiles | `tests/test_mcp_profiles.py` (24), `tests/data/*-tools.json`; suite 982 | 27 added, 4 retired as equivalent; 1077/1077 killed | Plan: codex 9 received, 9 accepted. Stage: codex security 3 received, 3 reproduced by failing test, 3 fixed. Confirmation 1: 3 received, 2 fixed, 1 declined (the portal's `robots.txt` is not applied to a server's own requests; `DECISIONS.md`). Confirmation 2: 3/3 fixed. Confirmation 3 (cap): 1/1 fixed, verified by tests and mutations only. No round came back clean: the phase-end audit should read `mcpwalk.make_calls`, `_judge` and `Fetcher._portal_requested`. Smoke, with the owner's go-ahead: `dkan_mcp_server` over HTTP and stdio (16 calls each), `ckan-mcp-server` 0.4.147 over stdio (13 calls); each equal to its fake's table. Design as built: `phase-2-stage-7.md` |
| 8 Packaging, README, CI | `tests/test_wheel_check.py` (3); suite 985 | none (no package code changed) | Stage (Medium): codex general 5 received, 5 fixed. The wheel itself is built and checked in CI only: no wheel was built locally. Design as built: `phase-2-stage-8.md` |
| 9 The 2026-07-28 revision | `tests/test_mcp_stateless.py` (36); suite 1021 | 53 added; 1130/1130 killed | Plan: codex 10 received, 10 accepted. Stage: codex security 4 received, 4 reproduced by failing test, 4 fixed. Confirmation 1: 3/3 fixed. Confirmation 2: 3/3 fixed. Confirmation 3 (cap): 3/3 fixed, verified by tests and mutations only. No round came back clean: the phase-end audit should read `McpClient._discover` against the stage's table and `McpClient.text`. Specification read from modelcontextprotocol.io with the owner's go-ahead. Smoke, final code: `dkan_mcp_server` in the stateless generation over HTTP and stdio (16 calls each), `ckan-mcp-server` falling back to the handshake over stdio (13 calls). Design as built: `phase-2-stage-9.md` |

## Phase end

Roles as in `REVIEWERS.md`. Tally: received / reproduced / fixed.

| Role | Reviewer | Tally | What it found |
|---|---|---|---|
| plan-vs-diff | codex `plan_vs_diff` | 8 deviations, 6 missing items, 2 out-of-scope / 3 reproduced as defects / 3 fixed | Trailing stream events not charged to the message budget; a second session id on a later answer written; row columns compared on a page the API cut short. Not defects, logged in `DECISIONS.md`: a dropped session is not restarted; no standalone profile schema; cap outcomes keep HTTP's mapping; the wheel script's loopback request. Parked for the owner: detection of the deprecated HTTP+SSE transport; the newer generation tried first. The CI concurrency change was the owner's request |
| final-adversarial | Opus 5.5, fresh agent, on the diff and README | 10 areas: 5 broken, 5 held / 5 reproduced / 5 fixed | A query secret written with `;` separators echoed as a tool name; an authentication challenge on a 400 or 404 to the probe followed by a handshake; a server's "partial" marker hiding a row mismatch; the portal's origin handed over after the portal's budget was spent; another `--mcp-generation` setting shown as a changed finding. Held: only approved calls leave; nothing from an answer is sent; budgets; stdio cleanup and stderr; shipped profile names |
| cold-read | Opus 5.5, fresh agent, on an archive copy without plans or phase files | 9 / 9 confirmed / 7 fixed, 1 covered by new tests, 1 parked | A correct server whose offset counts from 1 failed `mcp.paging`; `mcp.errors` passed for a server that answers everything with an error; write verbs missing from `mcp.write-tools`; the reason word on untested paging; wording when the probe ends a check, and when the operator asks for the stateless generation only; README omissions; the profile format documented only in a phase file (now `docs/profiles.md`). New tests: both shipped profiles' tables in the default setting, against an older and a newer server. **Put to the owner, who decided to withhold the origin: the portal's `robots.txt` and calls an MCP server makes with the portal's origin** (raised independently by this pass and by stage 7's confirmation 1) |
| second-audit | Fable 5.2, fresh agent, on the phase-end fixes and on interactions between stages | 10 / 10 reproduced (9 by its scripts, 1 by reading) / 10 fixed | All in the phase-end fixes themselves: the query-word rule missed a code holding `=` and blanked ordinary words in a multi-word value (now: only words that read as codes); a ninth session id written in the handshake generation; the partial-paging check without the offset-from-zero guard; a challenge on a 400 treated as one on the probe only; the new write verbs that are also nouns (`data_store_search`); the stateless-only wording; a spent portal budget reported as an error; the missing-item rule discounting answers that could not be read; a stale README row. Sound: the drain's charging, the unread-body rule, `not-stateless`, `asked_generation` in `compare`, the partial-answer prefix rules, stdio with either generation, `docs/profiles.md` against the loader |

The phase-end passes found more than any stage's own review. What they share: each was given no account of what the author believed the code did. The second audit's ten findings were all in fixes made the same day, which is the argument for running it last.

Real-server runs repeated after the adversarial and cold-read fixes, with the same results as stage 9's; repeated again on the final code (below).

Final state before the pull request was marked ready: suite 1046; 1163 mutations, none surviving (a full run after the second-audit fixes killed 1162 of 1164; one survivor was a test listed against the wrong module, one an equivalent mutation, retired); real-server runs on the final code: `dkan_mcp_server` in the stateless generation over HTTP and stdio (16 calls each), `ckan-mcp-server` 0.4.147 falling back to the handshake over stdio (13 calls). Decisions the audit put to the owner are in `DECISIONS.md` under 8 December 2026.
