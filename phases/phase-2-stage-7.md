# Phase 2, stage 7: shipped profiles

Tier: Full. Parent: `phase-2.md` (ledger C14). No new transport, call or comparison: this stage ships two profiles, a way to name them, and for each a fake built from the real server's tool definitions with the table of findings a run against it gives.

Status: **built.** Plan review: codex `review_plan`, 9 received (5 major, 4 minor), 9 accepted, folded in below.

## What ships

`src/opendata_agent_check/profiles/`, as package data:

| File | For | Taken from |
|---|---|---|
| `dkan_mcp_server.json` | the Drupal module `dkan_mcp_server` (drupal.org project), commit `471f767` | `tools/list` of a local install on 7 December 2026, and the module's source for what each call's defaults are |
| `ckan-mcp-server.json` | `ondata/ckan-mcp-server` 0.4.147 | `tools/list` of a local build over stdio, and its source |

Each profile approves **only the five capabilities' tools** and binds as below. A profile is exact about **input schemas**: a server that lists another input schema for an approved tool (a changed argument description included) gets `schema-differs` and no call to that tool, while the other approved tools stay callable. A tool's own description, its output schema and what it does are not compared: the profile's `version` is provenance, not a check, and `notes` say what it was taken from.

`--profile` takes a file, as now, **or the name of a shipped profile** (`--profile dkan_mcp_server`). A value is a shipped name only when it is exactly one of the names in the package (a fixed list in code, not a directory scan and not a path built from the value); anything else is opened as a file, so a file called `dkan_mcp_server` in the working directory is reached as `./dkan_mcp_server`. A shipped profile is loaded through the same `Profile.load` as a file, and its sha256 is what results record.

### `dkan_mcp_server`

| Capability | Tool | Arguments | Result rule | `comparable` |
|---|---|---|---|---|
| `search` | `search_datasets` | `keyword` from the run | `results`, `total` | |
| `get_dataset` | `get_dataset` | `identifier` from the dataset | (none) | |
| `get_schema` | `get_datastore_schema` | `resourceId`; `includeDictionary` fixed `false` | `fields`: `columns[].name` | yes: the column list does not depend on the flag (source: `GetDatastoreSchemaTool`) |
| `query_rows` | `query_datastore` | `resourceId`, `limit`, `offset`; `columns` joined with `,` | `results`, `total_rows`, `available_columns` | yes: with no `columns`, `conditions`, `sortField`, `expressions` or `groupings` the tool queries all columns unsorted from the offset (source: `QueryDatastoreTool`) |
| `sample_rows` | `sample_rows` | `resourceId`, `n` from the limit | `rows` | |

All structured (`structuredContent`). Identifiers: the dataset UUID and the distribution UUID, which are the keys the DKAN adapter samples.

### `ckan-mcp-server`

From `tools/list` of the published package `@aborruso/ckan-mcp-server` 0.4.147, installed by the owner and started over stdio on 8 December 2026. Three of its 20 tools, four capabilities. Every approved call binds `server_url` to the portal origin (the broker's destination rule demands it) and fixes `response_format` to `json`.

| Capability | Tool | What it does (source) | Arguments | Result rule (JSON text) | `comparable` |
|---|---|---|---|---|---|
| `search` | `ckan_package_search` | `package_search` on the portal | `q` from the run; all else left to defaults (10 rows) | `results`, `count`, `_truncated` | |
| `get_dataset` | `ckan_package_show` | `package_show` | `id` from the dataset | `_truncated` only | |
| `get_schema` | `ckan_datastore_search` | `datastore_search` | `resource_id`; `limit` fixed 0 (the tool's documented way to read columns) | `fields[].id`, `_truncated` | yes: the fields are the table's, less the platform's `_id`, whatever the limit |
| `query_rows` | `ckan_datastore_search` | `datastore_search` | `resource_id`, `limit`, `offset`; `fields` from the columns | `records`, `total`, `_truncated` | yes: with no `q`, `filters`, `sort` or `fields` and `distinct` at its default `false`, it passes resource, limit and offset to `datastore_search` and nothing else |
| `sample_rows` | none | | | | The server has no tool for a sample apart from a query: left out (`not-applicable`), not approximated |

Not approved: `ckan_datastore_search_sql` (free SQL), `sparql_query` (another destination, `endpoint_url`), `ckan_find_portals` (no portal argument; a third party's registry), and the 13 other tools the walk has no use for. All 20 are annotated read-only by the server, which grants nothing.

Expected calls: 13 (the DKAN 16 less the three `sample_rows` steps), 6 of them pages.

**One broker change was needed, as the plan review foresaw:** `server_url` is listed with `"format": "uri"`, a keyword the broker does not enforce and so refused on a bound argument. It is now accepted on one kind of binding only, `{"bind": "portal-origin"}`, and only as `uri` or `url`, because the value is this tool's own and an origin is a URI by construction; `hostname` and every other format, and `format` on any other binding, are still refused.

The server keeps `_id` out of its fields and records itself, matching the adapter's `internal_columns`. Its errors are an `isError` result whose text is `{"error", "_error"}`: there is no list of columns to read, so `mcp.error-names-columns` is `not-tested` for this server. (Since 10 December 2026 the error is judged on its words and the finding is `fail`: `phases/mcp-error-text.md`.)

## Fakes and expected tables (C14)

For each server, in `tests/`:

- `tests/data/<name>-tools.json`: the real `tools/list` result, whole (every tool, with descriptions, input and output schemas and annotations), as captured from a clean local configuration. It is data, never executed, read with the broker's strict parser; a test asserts that it and the shipped profiles hold nothing of the machine they came from (hosts, addresses, paths, user names), and each capture is read through before it is committed. A test also asserts the listing is unchanged by the fake's JSON round trip, under the broker's own comparison.
- A fake (`McpFake` with those definitions) whose five approved tools have handlers written from the server's source and the answers captured in the smoke runs: the same result members, the same error shape (DKAN: `isError` with a structured `error`; and, as observed, **no** `available_columns` on an unknown column). Every other listed tool answers with an error if called, and the test asserts none is.
- The expected table: for the shipped profile against that fake over the matching portal fixture (DKAN fixture for DKAN, CKAN fixture for CKAN), **over Streamable HTTP with a pinned two-dataset sample**, the status and reason of every layer 5 finding, the status of every row of the walk and consistency findings, and the exact calls on the wire, asserted whole. For DKAN: 16 calls; every finding `pass` except `mcp.error-names-columns: fail` (the server's own behaviour) and `mcp.write-tools`/`mcp.annotations` as the real listing gives them.
- **The profile is the real one:** the test loads the shipped file by name, and asserts each of its `input_schema`s equals the definition in the captured listing, so a profile edited away from the listing fails here before it fails in the field.
- **Drift:** a listing with a description inside one approved tool's input schema changed gives `schema-differs` for that tool, no call to it, and the other tools still called; the tool's own description changed changes nothing.
- **Naming:** a shipped name loads; an unknown bare word is a file error; a path is a file; **with a different valid profile at `./dkan_mcp_server`, the bare name gives the packaged digest and `./dkan_mcp_server` the local one**; the shipped names are the files in the package (a test compares the code's list with the directory). The precedence is in `--profile`'s help.
- **Packaging:** the package-data setting names the profiles (asserted). That a **built wheel** holds them and resolves both names outside the checkout is stage 8's, with the wheel job.
- **Partial answers:** an answer under a `truncated` marker is not judged by the walk for the number or place of its rows (`mcp.rows`, `mcp.sample`, `mcp.paging` are `not-tested` for that resource), as the consistency findings already do. Needed for the CKAN server's `_truncated`.

## Smoke

With the owner's go-ahead, 8 December 2026, `--profile dkan_mcp_server` against the local DKAN site:

| Transport | Calls | Findings that are not `pass` |
|---|---|---|
| Streamable HTTP (`/mcp`, anonymous access granted) | 16 | `mcp.error-names-columns: fail` |
| stdio (`ddev drush mcp:server 0`, the anonymous account) | 16 | `mcp.error-names-columns: fail`; `mcp.robots: not-applicable` |

Both equal the fake's expected table. The failure is the server's: its unknown-column error names the column and does not list the table's, though its output schema has `available_columns` for that. The stdio run was the first against a real stdio server; the program exited on its input closing and nothing was left running. `drush mcp:server` needs an account argument; without one it exits, which the tool reports as `mcp.connect: fail` (stream ended).

`--profile ckan-mcp-server` against the local CKAN 2.11 container, the server started over stdio by the tool (`node .../dist/index.js`, with `CKAN_PRIVATE_HOSTS=localhost` and `NODE_EXTRA_CA_CERTS` passed by name: the server refuses loopback portals unless told otherwise): 13 calls; every finding `pass` but `mcp.sample: not-applicable`, `mcp.error-names-columns: not-tested` and `mcp.robots: not-applicable` (stdio). Equal to the fake's expected table. All three consistency findings passed for both sampled resources. The program exited on its input closing.

Order kept: listing and answer shapes captured first (keys and types only), then the table above, the fake and its expected findings, then this run.

Outputs stay out of the repository.

## Stage review

Codex, security profile: 3 received, 3 reproduced by failing test, 3 fixed: a call that hands the portal's origin to a server (the CKAN profile's `server_url`) is refused (`portal-not-requested`) while this tool would not itself request the portal: a plain-http portal without `--allow-private`, or an origin that a refusal or anything else has stopped; more rows than were asked for is a failure before the server's own word that its answer is partial is heard; the README says what is sent to the MCP server (sampled identifiers, the search word and, for CKAN, the portal's origin) in place of "no text from the portal".

Confirmation 1: 3 received; 2 fixed, 1 declined.

- Fixed (in part, and the rest stated): the portal's origin is not handed over once its name has been seen to resolve to an address this tool refuses. What cannot be done here: the MCP server resolves the name for itself, so this tool cannot hold the server's connection to an address it vetted. That is a limit of any tool that hands a destination to a server, said in the README; the CKAN server has its own guard against private addresses.
- Fixed: a partial answer still owes its total, and more entries than were asked for is a failure even when one of them is not a row (the reader keeps the list's length).
- **Declined: applying the portal's `robots.txt` to delegated calls.** `phase-2.md` settles it ("The CKAN server reaches a portal whose `robots.txt` disallows `/api/` for this tool. Layer 5 can therefore pass where layer 4 was `not-tested`; the report states that the server's own requests are not this client's"), and the owner's decision of 7 December is that `robots.txt` is not applied to MCP traffic. The server is another client with its own user agent; what it may fetch is its operator's to answer for. Logged in `DECISIONS.md`.

Confirmation 2: 3 received, 3 reproduced by failing test, 3 fixed: a resource whose query the portal's API refused to this client (CKAN's authorisation error on a private table) is not asked of the MCP server, which may hold rights this client was not given: its steps are `not-tested (refused-earlier)` and send nothing, while the other resource is walked; rows that are not all objects fail before a truncation marker is heard, so the marker now excuses only the place of the rows; a shipped profile that cannot be read from the installation is a usage error.

Confirmation 3 (the cap): 1 received, 1 reproduced by failing test, 1 fixed, verified by tests and mutations only: a refusal is remembered per resource across every direct probe (the first query, the paging query, the wrong-column query, the SQL probe), and a probe not made because the portal had already refused this client counts as one; the walk asks the run, not only the first query's answer.

No round came back clean. Each found a way for a delegated call to reach what this tool would not, or for a server's word about its own answer to soften a judgment: the phase-end audit should read `mcpwalk.make_calls` and `_judge` with those two questions, and `Fetcher._portal_requested`.

## Stated limits

- The MCP server resolves the portal's name itself and follows its own rules about what it fetches, `robots.txt` included; this tool withholds the origin only where it would not itself request the portal.
- A shipped profile matches one server version's input schemas. It does not check the server's version, output or behaviour.
- The CKAN profile was run over stdio only; the server's HTTP transport was not exercised.
- Dataset metadata is asked of the server for every sampled dataset whose metadata the API gave; only datastore steps are withheld for a refused resource.

## Not in this stage

Profiles for other servers or versions. Checking a server's version before pairing (the schema comparison is the check). A bearer token for a DKAN site that does not grant anonymous access. Packaging and CI (stage 8).
