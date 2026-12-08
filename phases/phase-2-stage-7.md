# Phase 2, stage 7: shipped profiles

Tier: Full. Parent: `phase-2.md` (ledger C14). No new transport, call or comparison: this stage ships two profiles, a way to name them, and for each a fake built from the real server's tool definitions with the table of findings a run against it gives.

Status: **DKAN half built; CKAN half waits for the server's `tools/list`** (its packages must be installed by the owner: an install hook stops an agent doing it). Plan review: codex `review_plan`, 9 received (5 major, 4 minor), 9 accepted, folded in below.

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

**Its capability table (tool, read-only operation and destination from the pinned source, bindings, result paths, `comparable` or not, and the expected call count) is written here before the profile is approved, and each chosen tool's unmodified input schema must load through `Profile.load`.** A tool whose schema needs a keyword the broker cannot enforce, or a second destination, is left out. Order: capture the listing and representative answers (authorised local run) → table → fake and expected findings → final smoke against the same local data, with any difference explained by version, transport or permission. Fixed by `phase-2.md`: `server_url` bound to the portal origin on every call (the destination rule already demands it); `response_format` fixed to `json`; the SQL, SPARQL and Solr tools are not approved; result rules read the JSON text (`source: text`) with the `_truncated` marker under `truncated`. `comparable` is stated for a capability only after its defaults are read in the source; otherwise it is left out and the consistency findings say so. A capability the server has no plain tool for is left out of the profile (`not-applicable`), not approximated.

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

CKAN: pending. Outputs stay out of the repository.

## Not in this stage

Profiles for other servers or versions. Checking a server's version before pairing (the schema comparison is the check). A bearer token for a DKAN site that does not grant anonymous access. Packaging and CI (stage 8).
