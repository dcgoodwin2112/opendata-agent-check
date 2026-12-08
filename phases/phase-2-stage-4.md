# Phase 2, stage 4: the behaviour walk

Tier: Full. Parent: `phase-2.md` (ledger C2 tool calls and result pages, C11). Builds on stage 3: every call goes through `McpClient.call`, so through the grant and the gate. **This is the first stage in which a command-line run calls tools.**

Status: **built.** Plan review: codex `review_plan`, 12 received (10 major, 2 minor), all accepted and folded in below.

## What a run does after this stage

`check URL --mcp ENDPOINT --profile FILE`: after the listing and the pairing, and only for capabilities whose tool `mcp.profile` approved, the walk makes the calls below. Without `--profile`, or with nothing approved, nothing is called, as before. `mcp.mode` becomes `walk` when at least one call was sent.

The walk never calls a tool the profile does not approve, never builds an argument (the grant does), and reads results only through the profile's `result` rules. It runs before the session is closed.

## What may flow into a call

Only values this tool chose or the portal's API gave as identifiers. **Nothing an MCP answer contains is ever an input to a later call.**

- **Datasets and resources:** the first two sampled datasets whose metadata was read (`Sampled.dataset`), and for each its first sampled distribution with a valid key. With no platform or no sample, the steps that need them are `not-tested (no-sample)`.
- **Keyword:** the fixed word `data`, unless the profile fixes its own with `const`. No portal text (a dataset title) is sent to the MCP endpoint, which may be on another origin.
- **Probe identifiers:** for a missing dataset or resource, a key of the same shape as the sampled one: the nil UUID when the sampled key is a UUID, else `oac-no-such-item-0000`; never one of the run's known keys (else the probe is `not-tested`). For a wrong column: `oac_no_such_column`, used only when it is absent from the columns the walk has seen for that resource (else `not-tested`).
- Column names read from a `get_schema` answer or from rows are kept in memory for judging one error; they are never sent.

## Steps and the call shape each needs

A step is made only if the profile's bindings can express it. The grant reports, per capability, which run inputs its bindings take (`from`) and which arguments it fixes (`const`); the walk passes exactly the inputs a step names. A step the bindings cannot express is `not-applicable` and sends nothing: it is never sent in a weaker form (a paging step without an offset, a column probe without the column).

| # | Step | Capability | Inputs passed | Needs the bindings to take |
|---|---|---|---|---|
| 1 | search | `search` | `keyword` | `keyword`, or to fix it |
| 2, 3 | dataset | `get_dataset` | `dataset` | `dataset` |
| 4 | missing dataset | `get_dataset` | probe `dataset` | `dataset` |
| 5, 6 | schema | `get_schema` | `resource` | `resource` |
| 7 | missing resource (schema) | `get_schema` | probe `resource` | `resource` |
| 8, 9 | rows | `query_rows` | `resource`, `limit` 5 | `resource` and `limit` |
| 10, 11 | paging | `query_rows` | `resource`, `limit` 2, `offset` 3 | `resource`, `limit` and `offset` |
| 12 | wrong column | `query_rows` | `resource`, `limit` 5, `columns` [probe] | `resource`, `limit` and `columns` |
| 13 | missing resource (rows) | `query_rows` | probe `resource`, `limit` 5 | `resource` and `limit` |
| 14, 15 | sample | `sample_rows` | `resource`, `limit` 5 | `resource` and `limit` |
| 16 | missing resource (sample) | `sample_rows` | probe `resource`, `limit` 5 | `resource` and `limit` |

At most 16 calls.

A binding may join the column list into one string for a server that takes it so: `{"from": "columns", "join": ","}` (one of `,` `, ` `;` `|`); a column name holding the separator is refused. Added after the smoke run against a real `dkan_mcp_server`, whose row query takes comma-separated text.

## Budgets and stopping (C2)

- **Calls:** the grant's 40. **Pages:** every `query_rows` and `sample_rows` call is one page; at most 10 in a walk, charged before the call is asked for, whatever comes back. (The schedule above uses 9.) Both caps are parameters, so tests exercise the stop with smaller ones.
- The walk stops when the client leaves the ready state, the approval lapses, or the call cap is reached; past the page cap only the page steps are skipped. Every step not made is a row saying why (`budget`, `refused-earlier`, `mcp-not-ready`, `error`), never silently dropped; once the walk has stopped, later rows give the reason it stopped.
- Three counts are kept apart and reported: tickets the grant issued, calls sent (a request log entry with `sent`), and answers read.

## Results: the profile's `result` rules

The format's `result` object, ignored in stage 3, is now defined and **validated when the profile is loaded** (an unknown member, a bad path or a bad `source` is a usage error; a stage 3 profile with a `result` it invented no longer loads, which is acceptable for an unreleased format):

```json
"result": {"source": "structured", "rows": "results", "total": "total_rows",
           "fields": "columns[].name", "error_columns": "available_columns"}
```

- `source`: `structured` (the result's `structuredContent`, an object) or `text` (the first `content` item of type `text`, at most 1 MiB, parsed as strict JSON, an object).
- Paths: dot-separated keys of 1 to 64 plain characters, at most 6 deep, with `[]` allowed once to map over a list. Members: `rows`, `total`, `fields`, `error_columns`.
- Reading never raises. Each member comes back as a value of the right type or as **absent**: `rows` a list of at most 1,000 objects (longer is "too many"); `total` an integer from 0 to 10^12 (not a boolean, not a decimal); `fields` and `error_columns` lists of at most 500 strings of at most 128 characters.
- An **error answer** is a result with `isError` true, or a JSON-RPC error to the call. A non-error answer whose `source` cannot be read is **unreadable**.

## Findings (layer 5)

Every finding has one row per step, keyed by the sampled dataset or resource key (probe rows: `missing dataset`, `missing resource (schema)`, ...; the wrong-column row by its resource), with the request's sequence number.

| ID | Steps | pass (each row) | fail | not judged |
|---|---|---|---|---|
| `mcp.search` | 1 | a readable non-error answer; where the rule gives `rows` or `total`, one of them is present | error, unreadable, configured value absent | |
| `mcp.dataset` | 2, 3 | a readable non-error answer | error, unreadable | |
| `mcp.schema` | 5, 6 | readable; where the rule gives `fields`, at least one | error, unreadable, `fields` absent or empty | |
| `mcp.rows` | 8, 9 | readable; `rows` present and at most 5; where the rule gives `total`, it is present | error, unreadable, `rows` absent, more than 5, `total` absent | no `rows` rule: a pass says only that the call succeeded |
| `mcp.sample` | 14, 15 | readable; where the rule gives `rows`, present and at most 5 | error, unreadable, more than 5 | |
| `mcp.paging` | 10, 11 with 8, 9 | the two rows returned equal rows 4 and 5 of the first page, compared in memory, and differ from rows 1 and 2 | error; more than 2 rows; other rows than the slice asked for | first page under 5 rows, or its rows 4 and 5 equal its rows 1 and 2: `not-tested (no-sample)`, paging cannot be shown on this table |
| `mcp.errors` | 4, 7, 13, 16 | the probe is answered with an error | answered as a success | probe key not usable: `not-tested` |
| `mcp.error-names-columns` | 12 | an error whose `error_columns` list holds every known column of the resource | answered as success; an error with no such list or one missing a column | no `error_columns` rule, or no known columns (neither `fields` from step 5/6 nor object rows from step 8/9): `not-tested (error)` |

Evidence on each: tickets, calls sent, answers read, median latency (ms, request log), largest response body (bytes, request log). A capability the profile lacks, or a step its bindings cannot express: `not-applicable`. A tool the pairing did not approve: the pairing's word, as `not-tested (mcp-not-ready)`.

What is written of an answer: counts, booleans, latencies, sizes. No row, title, field name or error text.

## Stage review

Codex, security profile: 4 received, 4 reproduced by failing test, 4 fixed: rows nested too deep to compare raised in the paging judgment (now not judged, and the run goes on); the wrong-column row is keyed by the resource it asks about, so the same sample in another order is not read as a change; a tool's error in plain words under a `text` rule is still an error; `mcp.walk` is optional in schema 0.3, so a results file from before the walk still loads.

Confirmation 1: 3 received, 3 reproduced by failing test, 3 fixed: `mcp.write-tools` says when this run's walk called a tool it flags (a server can keep an approved name and schema and mark the tool destructive); a JSON-RPC `error` that is not an error object (`null`, a missing or non-integer `code`) is a protocol error, not an error answer; a probe row's key says which kind of identifier was asked for, so a reordered sample of mixed key shapes is not read as a change.

Confirmation 2: 6 received, 6 reproduced by failing test, 6 fixed: a tool the server's own listing marks as not read-only or as destructive is not approved, whatever the profile says (`says-it-writes`); a JSON-RPC error needs a string `message` as well as an integer `code`; the per-tool call count is of calls the transport sent, not of tickets; a success for the probe column is not judged when the table's columns are unknown; the probe key is checked against every identifier seen for a sampled item, a dataset's name included; a `total` rule is checked though no rule reads the rows.

Confirmation 3 (the cap): 3 received, 3 reproduced by failing test, 3 fixed, verified by tests and mutations only: after a streamed answer the rest of the stream is read to its end, and the approval ends (`stream-unchecked`) when that end is not reached cleanly (within 64 KiB and the I/O timeout) or a `list_changed` notice was on it; a request counts as sent once it is written, not once a connection exists (a failed TLS handshake is not a call); the probe key is checked against every distribution the sampled dataset's metadata named.

Stated limit: a server that answers over an event stream and then holds the stream open costs one I/O timeout and ends the walk after that call; a notice sent after a stream has closed is seen only as far as the server sends it on a later answer.

## Compare

The walk's findings are over the sample, not over the tool list: `compare` treats them as it treats the layer 2 to 4 sample findings (another sample is coverage), and keeps the tool-list rules for the static findings. Probe rows have fixed keys, so each is matched across runs.

## Limits, stated in the report

- The walk's answers are the server's; whether they are right is stage 5 (consistency with the API).
- A tool call can change a server. The profile is the operator's statement that these tools only read; this tool cannot verify that.
- The MCP server makes its own requests to the portal; they are not measured.

## Tests

- **Fixture:** a dedicated walk fake serving the portal fixture's datasets (two readable datasets, two queryable resources of at least 7 rows, fixed sample order) with all five capabilities, bindings and result rules; a second case with a readable dataset and no usable distribution.
- **C11, the expected table:** each finding's status, rows and evidence; exactly the 16 calls on the wire, in order, with the arguments the bindings give.
- **Call shapes:** a profile whose `query_rows` takes no `offset`: the paging steps are `not-applicable` and absent from the wire; one that takes no `columns`: no wrong-column call; one that fixes `limit` by `const`; a partially approved profile (one tool's schema differs): its steps carry the pairing's reason, the others run.
- **Nothing from an answer is sent:** column names and identifiers planted in `get_schema`, search and row answers appear in no later argument.
- **No portal text is sent:** dataset titles appear in no argument; the keyword is `data`, or the profile's constant.
- **C2:** with `max_pages` 3 the fourth page call is absent from the wire and its rows are `not-tested (budget)`; with the grant's `max_calls` 3 likewise for calls; a first ticket blocked by the transport budget is one ticket, zero calls sent.
- **Paging:** a server that ignores `offset`, one that returns 5 rows for a limit of 2, one whose table has 3 rows, one whose rows repeat: fail, fail, not-tested, not-tested.
- **Errors:** probes answered as success fail; `isError` and JSON-RPC errors both pass `mcp.errors`; wrong-column: a full list passes, a partial list fails, no list fails, no rule or no known columns is not-tested; a probe key that collides with a sampled key is not sent.
- **Hostile answers:** a result that is not an object; `structuredContent` a list; text that is not JSON, or over the cap; paths through wrong types; `rows` a string or 10,000 long; a `total` of `-1`, `1e9`, `true`; secrets in an error's text and in a JSON-RPC error. None raises, none is written, each maps to a fixed status.
- **Result rules at load:** each malformed rule is a usage error.
- **Lapse and refusal mid-walk:** a `list_changed` notice on call 3, and a 429 on call 2: later steps are not sent and say why.
- **Secrets:** row values, titles, field names and error texts planted in answers are in none of the three files or the console.
- **CLI and compare:** `mcp.mode` is `walk`; list-only against walked is coverage; two walks over different samples are coverage, not change; a probe row that changes is a change; results validate.

## Not in this stage

Consistency with the API (5), stdio (6), shipped profiles (7). Retrying a failed call. Any capability beyond the five. A keyword taken from portal content.
