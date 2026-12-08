# Phase 2, stage 5: consistency with the portal's API

Tier: Full. Parent: `phase-2.md` (ledger C12). Builds on stage 4: it sends **no new tool call**. It compares answers the walk already read with answers the portal's API gives to the same question.

Status: **built.**

## What a run does after this stage

After the walk and after the MCP session is closed, for each resource the walk asked about (at most two: `mcpwalk.targets`, the walk's own selection), the run makes **one API query for the purpose**: `Query(resource, limit=5, offset=0)`, no columns, no filters, through the platform adapter and so through `Fetcher` with the portal's robots rules, budgets and refusal state. That is the shape of the walk's `mcp.rows` call, which now says `offset: 0` where the bindings take an offset.

No API query is made for a resource with nothing comparable on the MCP side, nor for one whose metadata says it is not in the datastore. Nothing an MCP answer holds goes into the API query.

## When a call is compared

Only when the profile states `"comparable": true` on the capability (`query_rows` for rows and total, `get_schema` for described names): the operator's statement that the call, with the constants the profile fixes and the server's defaults for what it omits, asks what the API's plain query asks: no filter, projection or sort, from the first row. Without it the capability's answers are `not-tested` and the API is not asked on their account.

An automatic rule (every argument bound from the run) was built first and dropped in review: a property bound to a run input the first-page call does not pass (`columns`), or not bound at all, still falls to a server default this tool cannot read. The walk sends `offset: 0` where the bindings take an offset and the tool's schema accepts 0, and leaves it out otherwise.

## Findings (layer 5)

One row per resource, keyed by its key. The finding's `requests` list holds the MCP calls and the API queries behind it (schema 0.3 has no per-row request list).

| ID | Compared | pass | fail | not judged (`not-tested`) |
|---|---|---|---|---|
| `mcp.consistent-total` | `total` of the `mcp.rows` answer and the API's | equal | differ (the API's total and which is larger; the MCP server's number is not written) | either side gives none, or the API says its total is an estimate (CKAN `total_was_estimated`) |
| `mcp.consistent-fields` | two parts, each when it can be read: the names `mcp.schema` describes against the names the API describes; the columns of the two first pages (union of row keys), when the pages have the same number of rows | every part read is equal | a part differs (counts on each side only, no names) | no part can be read whole |
| `mcp.consistent-rows` | the rows of the `mcp.rows` answer and the API's rows, in the order returned | same number of rows, each pair equal | another number of rows; a pair differs; no column in common | evidence missing or partial |

Rules:

- **Values.** Numbers are compared by exact decimal value, as each side wrote them (`jsonio.loads(exact=True)` keeps a decimal's text, as the MCP reader does): 1 and 1.0 are equal, 0.1 and 0.10000000000000001 are not, a boolean is not a number. Every other pair must have the same JSON type and be equal. When every differing row would agree were a text taken as the number or boolean it writes, the detail says the rows differ in type only.
- **Columns.** Rows are compared on the columns both pages hold, at least one of them a column of the table (a platform row number alone compares nothing); within a pair such a column must be in both rows or in neither. A column one side leaves out of every row is `mcp.consistent-fields`'s matter.
- **Platform columns.** An adapter names the row keys its platform adds (`internal_columns`: CKAN's `_id`). They are left out of the field comparison on both sides and compared as values when both pages hold them.
- **Described names** are compared only when the API's answer described its fields and the adapter kept every name (`Rows.fields_whole`): a described table with no column is compared; DKAN's fallback to the first row's keys, or a list with a name dropped, is not. An empty list from the MCP server is an answer and is compared.
- **Partial evidence:** MCP rows past the reader's cap, more than the 5 asked, or under a `truncated` marker (new optional member of a result rule: a path whose value, when present and anything but the boolean `false`, says the answer is not the whole of what was asked); an API answer that sent more rows than asked, rows that are not objects, or fewer rows than it says exist (a cap below five); rows nested more than 64 deep; an API answer over 1 MiB (the comparison query alone is parsed with its decimals' text kept, `Query.exact`).
- **Missing evidence:** the MCP call was not made, got no answer, was an error (whatever it carries) or unreadable; no rule for the member; the API query was refused or not made (with its reason), unsupported, an error, **or not one request answered 200** (a redirect or retry may have answered another question; DKAN's "contains no data" error, which the adapter reads as an empty table, is not evidence of one).
- **`unmatched`:** a walked dataset whose sampled distributions have no valid key gets one row keyed by the first one's label (ending `(unmatched)`), `not-tested (unmatched)`: reason added to schema 0.3. A saved sample's distribution that is gone: `not-tested (missing)`, keyed by its saved key. A dataset with no distribution: no row.
- No walk: the walk findings' own `not-applicable` / `not-tested (mcp-not-ready)`. No platform or nothing walked: `not-tested (no-sample)`.

Evidence: API queries made, resources compared. Written of an answer: counts and the API's total. No row, value, field name or number the MCP server chose.

## Stated limits

- Rows are compared in the order returned and neither side is asked to sort: a server that orders an unsorted query differently fails. The README says so.
- The answers are moments apart; a changed table or a server-side cache shows as a difference.
- Only the first page of five rows is compared.
- `comparable` is the operator's word; this tool cannot check what a constant or a default means.
- CKAN's described names were not compared against a real CKAN MCP server; stage 7 does.

## Plan review

Codex `review_plan`: 10 received (8 major, 2 minor), 10 accepted: the call's shape must be established, not assumed (offset 0 said, `comparable`); a column missing from one row of a pair is a difference, and schema parity is its own part; one field policy for both sides (`internal_columns`, no schema from a first row); a truncation marker is read; decimals keep their text on the API side too; an error read as an empty table is not evidence; a redirected query is not judged; no API query without a comparable member; the unmatched, missing and empty selections are told apart; requests are cited per finding, not per row.

## Stage review

Codex, security profile: 6 received, 6 reproduced by failing test, 6 fixed: decimals keep their text only for the comparison query, whose answer is bounded to 1 MiB (kept for all portal traffic it cost about four times the memory); a tool argument left to the server's default made the call's shape unknown; an offset of 0 a tool's schema refuses is left out, so the first page is still asked for; only an absent marker or `false` says an answer is whole (`null` and 0 do not); an API page shorter than what the API says exists is not compared; a platform row number alone is not a shared column.

Confirmation 1: 3 received, 3 reproduced by failing test, 3 fixed: the automatic shape rule could not be made sound (a bound input the call does not pass still falls to a default), so comparison now needs the profile's `comparable`; an empty schema answer is compared, not skipped; a difference "in type only" is between a text and the number or boolean it writes, compared exactly.

Confirmation 2: 3 received, 3 reproduced (2 by failing test, 1 by read), 3 fixed: the MCP server's total is not written (a server chooses it); an API schema is compared when whole, an empty one included, and skipped when a name was dropped; README, this file and `DECISIONS.md` state that `comparable` is required.

Confirmation 3 (the cap): 3 received, 3 reproduced by failing test, 3 fixed, verified by tests and mutations only: a total CKAN says it estimated is not compared; row columns are compared only over pages of one length; non-empty pages with no column of the table in common fail, two empty pages pass.

No round came back clean. Each found a way to pass or fail on unlike evidence: the phase-end audit should read `checks/mcpconsistency.py` whole with that question.

## Smoke

Local `dkan_mcp_server`, draft profile with `comparable` stated on both capabilities: 16 calls and 2 API queries; totals equal, five rows each equal, described names and row columns equal. Without the statement: nothing compared, no API query. Repeated on the final code with the same result.

## Tests

`tests/test_mcp_consistency.py` (41): `Agreement`, `Totals`, `Fields`, `Rows`, `Evidence`, `Unmatched`, `Shape`, `StageReview`, `Confirmation`, `LastRound`, `Quiet`, `Compared`.

## Not in this stage

stdio (6), shipped profiles (7). Comparing search results, dataset metadata, filtered or sorted queries, or pages after the first.
