# Phase 2, stage 2: list-only mode and static findings

Tier: Full. Parent: `phase-2.md` (ledger C3, C10, C17, C18; the files-and-console part of C9). Builds on `phase-2-stage-1.md`. No `tools/call`, no profile, no stdio in this stage.

Status: **built.** Plan review: codex `review_plan`, 12 received (10 major, 2 minor); 11 accepted and folded in below, 1 declined (tool names are written: see "Plan review"). The text below is as built.

## Owner's decisions for this stage (7 December 2026)

1. `robots.txt` stays unapplied to the MCP endpoint; whether it would disallow the path is a finding.
2. Results identify the endpoint by origin and path, never the query. `--mcp-hide-path` leaves the path out for servers whose path is the credential; no hash of it is written (decided after the stage's confirmation review).

## Command line

- `check URL --mcp ENDPOINT [--mcp-hide-path]`. `ENDPOINT` is parsed by `Fetcher` (https unless `--allow-private`; a bad one is a usage error, exit 2, nothing sent). `--mcp-hide-path` without `--mcp` is a usage error.
- The first line printed names the MCP origin beside the portal's and the larger request bound.
- Nothing printed names the endpoint's path or query; lines pass through `say` as now.

## Place in the run

`Run.run()`: the layer 1 to 4 checks, then `checks.mcp.static(run)`, then `access.robots_api`. The MCP step is called whatever the earlier steps found (no platform, no sample: C17). It comes after the portal checks because later stages need the sample, and because a refusal met on the portal must already be latched (C16).

`static(run)` does, in order: note whether the endpoint's origin is already stopped by a refusal; `initialize()`; `list_tools()` if ready; `close()`; build findings from the client's fixed-word state and the listed tools; record the `mcp` section.

## What is read from the server, and how it is written

Everything a server sends is untrusted. Rules for this stage:

- Analysed raw, in memory only: tool definitions, `serverInfo`, `capabilities`.
- Written: counts, lengths, booleans, fixed words, and tool names. Nothing else: no description, schema, title, `serverInfo` text or error message.
- A tool name is written only if it is a string of 1 to 64 characters from `[A-Za-z0-9_.-]`, is not a repeat, and comes back unchanged from `McpClient.text()` (so it is not the session id or a registered secret). Any other tool is written as `tool#N (unmatched)` by its position; `compare` does not match such rows across runs.
- At most 500 tools are analysed (the client's cap) and 60 item rows are kept per finding (the results' cap), the rest counted.
- A tool that is not a JSON object fails every per-tool check under its positional key.

## Findings (layer 5, "MCP server")

| ID | Judged on | pass | fail | other |
|---|---|---|---|---|
| `mcp.connect` | the client's state taken straight after `initialize`, before listing or teardown can change it | `ready` | `protocol-error`, `unsupported-version` (the offered revision in evidence), `rpc-error`, `http-status`, `redirect-refused`, `stream-ended`, `too-large`, `session-expired` | `auth-required`: refused (auth-required). `refused`: refused, or not-tested (refused-earlier) when the origin was stopped before the first MCP request. `budget`: not-tested (budget). `deadline`, `transport-error`, `closed`: not-tested (error). `blocked-address`: not-tested (blocked) |
| `mcp.tools` | the tool list | at least one tool, list complete, names valid and unique | no `tools` capability; a complete list with no tool; an invalid or repeated name or a tool that is not an object, among those received; a list the server broke off (`protocol-error`, `rpc-error`, `http-status`, `invalid-cursor`, `cursor-loop`, `stream-ended`, `too-large`, `session-expired`, `redirect-refused`) | cut at one of this tool's limits (`tool-limit`, `page-limit`, `budget`): not-tested (budget). A refusal: refused. Any other reason: not-tested (error) |
| `mcp.descriptions` | each tool | `description` is a non-empty string | missing or empty | |
| `mcp.input-schemas` | each tool | `inputSchema` is an object with `type` `"object"`; `properties`, if present, an object whose values are objects or booleans; `required`, if present, a list of strings | anything else | A shape check, said so in the summary: keywords are not validated. Full validation waits on the parked `[validate]` extra |
| `mcp.annotations` | each tool | `annotations` is an object with at least one of the four hints as a boolean | absent or none usable | summary says annotations are the server's claim and grant nothing |
| `mcp.write-tools` | each tool | no listed tool looks like it writes | any does: `readOnlyHint` false, `destructiveHint` true, or a name token (split on punctuation and camel case) from a fixed verb list (create, update, delete, remove, destroy, drop, publish, unpublish, import, upload, write, edit, patch, insert, purge, revise, archive, add). A read-only annotation does not clear a name | summary: listed through this endpoint to a client that sent no `Authorization` header (the URL itself may grant access); none was called, so whether a call would succeed is unknown |
| `mcp.robots` | the rules already read for the endpoint's origin, matched against the endpoint's full request target (path and query) inside the fetcher; judged whatever the handshake came to | allowed | disallowed for this client: an agent that follows `robots.txt` would not use the server | not-tested: `off-origin` when the endpoint is not on an origin the portal run may request, `robots-unreachable` when the file could not be read, else `error`. Never fetched for this purpose |

Evidence on `mcp.connect`: protocol version, answer form (`json`/`sse`), whether a session id was issued, instructions length, server requests seen and answered, notifications, HTTP status or reserved-range error code where there was one, teardown outcome. On `mcp.tools`: count, complete, pages reason, approximate token weight (bytes of the compact JSON of the listed tools divided by 4, labelled approximate), tools with an `outputSchema`.

When `mcp.connect` is not `pass`, `mcp.tools` and the four per-tool findings are not-tested with reason `mcp-not-ready` (new) and make no request. With no `tools` capability or a complete empty list, the per-tool findings are not-applicable. With an incomplete list, each per-tool finding gets one more row, "the rest of the list", carrying why it was not received: a failure among the tools received is still a failure, and a pass is a pass over those received with the uncounted remainder said in the summary, as for a sample.

`Fetcher.mcp_robots()` returns only the verdict: the request target never leaves the fetcher. Row caps: when a finding has more than 60 rows, those that did not pass are kept first; a layer 5 finding with a single failing row still shows it in the report.

## Results schema 0.3

- `schema_version` `"0.3"`; `schema/results-0.3.schema.json`; `SUPPORTED_SCHEMAS` gains `"0.3"`. 0.1 and 0.2 files validate against their own schemas as now.
- New top-level `mcp`: null without `--mcp`, else
  - `endpoint`: `origin`, `path` (null when hidden), `path_hidden`, `query` (boolean: a query string was given), `id` (16 hex characters of SHA-256 over origin and path, what `compare` matches on; null when the path is hidden, and never over the query, since a digest of a short code can be guessed against);
  - `mode`: `"list-only"`; `profile`: null (stage 3 fills both);
  - `client`: the client's summary as it stood after the handshake (`offered_version` is one of two known revisions or `other`, never the server's text); `transport`: requests, connects, messages, closed reason, address; `teardown`: outcome word or null;
  - `tools`: count, complete, reason, approximate tokens;
  - `limits`: the six `McpLimits` values.
- Finding reasons gain `mcp-not-ready`. Layer 5 is named in `LAYERS`.
- `run.complete` already follows from finding statuses.
- `--same-sample` accepts a 0.2 or 0.3 file, validated against its own schema (C18).

`Fetcher.mcp_identity()` returns those endpoint fields for `Results` alone. The request log keeps the fixed label. With `--mcp-hide-path` the path, and each of its segments of six characters or more that reads as a token (anything but lower-case letters, or 16 characters and up), is registered with the redactor, so a link or redirect that repeats it is not written either; and a tool whose name holds any segment, however short, is written by position; so is one whose name holds a value or a bare token of the endpoint's query, hidden path or not. A shorter code repeated elsewhere (a redirect) is not caught: the redactor's stated floor. The `mcp` section's fixed words are checked for shape and not passed through the redactor, so a secret equal to one cannot rewrite it. A portal URL with the same origin and path as the endpoint is a usage error.

## Compare (C18)

- Coverage notes: one run has an `mcp` section and the other does not; the origins or the endpoint ids differ; either path was hidden (the endpoints are not known to be the same); either endpoint was given with a query string (results do not record it, so the endpoints may differ); the modes differ; the profiles differ.
- A changed finding over the tool list is a coverage difference when either run's list was not read to its end. With both lists complete, another set of tool rows is a change in what the server lists, not a difference in coverage.
- A changed `mcp.*` finding is a coverage difference, not a change, when any of those notes applies; otherwise it is compared like any other finding. A 0.2 run has no `mcp.*` findings, which is already "only one run made this check".

## Report

- "Limits of this run" gains, with `--mcp`: the endpoint (origin, and path unless hidden), list-only, zero tools called; **what a remote server does behind its interface (its own requests to the portal, caching, what a tool does when called) was not observed**; annotations and descriptions are the server's claims.
- A layer 5 table like the others; the items table for tools that did not pass.

## Tests

- C3: CLI run against the fake with its default tools (a write tool and a falsely annotated one included): `fake.calls()` is empty, no `tools/call` in `fake.received`; `McpChannel.post` with `tools/call` still raises.
- C10: one fake per row above, asserting status, reason and evidence: ready over JSON and over SSE; 401; 429; unsupported version; no tools capability; empty list; missing description; each bad input schema shape; no annotations; write-shaped by annotation and by name, and a name like `get_updated` that is not; invalid, repeated and non-object tools; a list cut at the tool cap.
- `mcp.robots`: allowed, disallowed, unread (another origin), and no request to `robots.txt` on the MCP origin's account.
- C17: a portal that is neither DKAN nor CKAN, and one with no dataset: the seven findings are present and judged; portal findings are not-tested as before.
- C16 through the CLI: a 429 on the home page gives `mcp.connect` not-tested (refused-earlier) and zero POSTs.
- C9, files and console: secrets planted in the endpoint path (with `--mcp-hide-path`), query, session id, tool name, description, schema, `serverInfo`, `instructions` and a JSON-RPC error message are in none of the three files, stdout or stderr. A session id equal to a finding id or to `REDACTED`-adjacent words changes no finding.
- Untrusted text: a tool named with Markdown, a newline or a 5,000-character name is written by position; the report renders nothing from it.
- Schema: a 0.3 document validates; `mcp` null without the flag; a 0.2 file still loads in `compare` and `--same-sample`.
- C18: compare 0.2 against 0.3; same endpoint both runs with a finding changed (reported as changed); different endpoint (coverage); hidden against shown path (coverage).
- Usage: bad endpoint, plain `http` without `--allow-private`, `--mcp-hide-path` alone: exit 2, zero requests.

## Stage review

Codex, security profile: 6 received, 6 reproduced by failing test, 6 fixed: a short hidden path segment repeated as a tool name; the endpoint id no longer covers the query; a hidden path holding a protocol revision made the results fail their schema, so nothing was written; `run.complete` is counted before rows are capped; the report says whether the list was read, partly read or not read, and that no `Authorization` header was sent; a null `properties` or `required` fails the shape check.

Confirmation 1: 3 received. Fixed, each from a failing test: a piece of the endpoint's address inside a tool name; `compare` calling a change a coverage difference when a finding has more rows than are kept. The third, the hash of a hidden path in `endpoint.id`, was put to the owner, who dropped the hash: `id` is null when the path is hidden.

Confirmation 2: 4 received, 4 reproduced by failing test, 4 fixed: a redirect that spells a hidden path with percent escapes (the redactor now also matches a secret in the decoded text); a redirect to the endpoint showing its query under a safe-listed parameter name (a URL with the endpoint's path is written with no query; a bare query token is registered as a secret); `compare` reporting a per-tool pass over an unfinished list as a change; a coded acknowledgement refused.

Confirmation 3 (the cap): 5 received, 5 reproduced by failing test, 5 fixed, verified by tests and mutations only: an escaped secret is matched in place (decoding a whole URL first moved a password into its path); a root endpoint named without its slash; a tool added to or removed from a complete list is a change, not coverage; MCP findings with no MCP section are not compared (it raised); an entry that is not a tool is not counted as one that writes.

## Plan review

Accepted: the offered revision as a fixed word; the handshake snapshot; rules for incomplete lists; `mcp.robots` independent of readiness and matched with the query; an endpoint id for `compare`; positional rows unmatched across runs; the schema check named for what it is; the write-tools wording; a number no JSON writer can repeat is a protocol error (so the weight can always be computed); failing rows kept first; the portal URL may not be the endpoint; a hidden path registered as a secret.

Declined: writing generated identifiers in place of every tool name. A finding that cannot name the tool tells the portal's owner nothing, and a tool name is what the server lists to any client. The shape rule, the 64-character cap, the redactor's long-token rule and `McpClient.text()` bound what a name can carry. Logged in `DECISIONS.md`.

## Not in this stage

Profiles, `tools/call`, the walk, stdio, the 2026-07-28 generation, the deprecated HTTP+SSE transport's detection, a bearer token.
