# Phase 2, stage 5: consistency with the portal's API

Tier: Full. Parent: `phase-2.md` (ledger C12). Builds on stage 4: it sends **no new tool call**. It compares answers the walk already read with answers the portal's API gives to the same question.

Status: **built.**

## What a run does after this stage

After the walk and after the MCP session is closed, for each resource the walk asked about (at most two: `mcpwalk.targets`, the walk's own selection), the run makes **one API query for the purpose**: `Query(resource, limit=5, offset=0)`, no columns, no filters, through the platform adapter and so through `Fetcher` with the portal's robots rules, budgets and refusal state. That is the shape of the walk's `mcp.rows` call, which now says `offset: 0` where the bindings take an offset.

No API query is made for a resource with nothing comparable on the MCP side, nor for one whose metadata says it is not in the datastore. Nothing an MCP answer holds goes into the API query.

## When a call is known to have the API query's shape

A capability's answer is compared only when every argument of its call comes from the run (for `query_rows`, the offset among them), or the profile states `"comparable": true` on the capability: the operator's statement that the constants it fixes, and the defaults of what it omits, neither filter, project, sort nor move the page. Otherwise the rows and total (`query_rows`) or the described names (`get_schema`) are `not-tested`, and the API is not asked on their account. A `fail` on a capability with fixed arguments says how many it fixes.

## Findings (layer 5)

One row per resource, keyed by its key. The finding's `requests` list holds the MCP calls and the API queries behind it (schema 0.3 has no per-row request list).

| ID | Compared | pass | fail | not judged (`not-tested`) |
|---|---|---|---|---|
| `mcp.consistent-total` | `total` of the `mcp.rows` answer and the API's | equal | differ (both totals in the detail) | either side gives none |
| `mcp.consistent-fields` | two parts, each when it can be read: the names `mcp.schema` describes against the names the API describes; the columns of the two first pages (union of row keys) | every part read is equal | a part differs (counts on each side only, no names) | no part can be read whole |
| `mcp.consistent-rows` | the rows of the `mcp.rows` answer and the API's rows, in the order returned | same number of rows, each pair equal | another number of rows; a pair differs; no column in common | evidence missing or partial |

Rules:

- **Values.** Numbers are compared by exact decimal value, as each side wrote them (`jsonio.loads` now keeps a decimal's text, as the MCP reader does): 1 and 1.0 are equal, 0.1 and 0.10000000000000001 are not, a boolean is not a number. Every other pair must have the same JSON type and be equal. When every differing row would agree with scalars written as text, the detail says the rows differ in type only.
- **Columns.** Rows are compared on the columns both pages hold; within a pair such a column must be in both rows or in neither. A column one side leaves out of every row is `mcp.consistent-fields`'s matter.
- **Platform columns.** An adapter names the row keys its platform adds (`internal_columns`: CKAN's `_id`). They are left out of the field comparison on both sides and compared as values when both pages hold them.
- **Described names** are compared only when the API's answer described its fields (DKAN's fallback to the first row's keys is not a schema: `Rows.fields_from_schema`).
- **Partial evidence:** MCP rows past the reader's cap, more than the 5 asked, or under a `truncated` marker (new optional member of a result rule: a path whose value, when anything but `false`, says the answer is not the whole of what was asked); an API answer that sent more rows than asked or rows that are not objects; rows nested more than 64 deep.
- **Missing evidence:** the MCP call was not made, got no answer, was an error (whatever it carries) or unreadable; no rule for the member; the API query was refused or not made (with its reason), unsupported, an error, **or not one request answered 200** (a redirect or retry may have answered another question; DKAN's "contains no data" error, which the adapter reads as an empty table, is not evidence of one).
- **`unmatched`:** a walked dataset whose sampled distributions have no valid key gets one row keyed by the first one's label (ending `(unmatched)`), `not-tested (unmatched)`: reason added to schema 0.3. A saved sample's distribution that is gone: `not-tested (missing)`, keyed by its saved key. A dataset with no distribution: no row.
- No walk: the walk findings' own `not-applicable` / `not-tested (mcp-not-ready)`. No platform or nothing walked: `not-tested (no-sample)`.

Evidence: API queries made, resources compared, arguments fixed on each capability. Written of an answer: counts and the two totals. No row, value or field name.

## Stated limits

- Rows are compared in the order returned and neither side is asked to sort: a server that orders an unsorted query differently fails. The README says so.
- The answers are moments apart; a changed table or a server-side cache shows as a difference.
- Only the first page of five rows is compared.
- `comparable` is the operator's word; this tool cannot check what a constant means.
- CKAN's described names were not compared against a real CKAN MCP server; stage 7 does.

## Plan review

Codex `review_plan`: 10 received (8 major, 2 minor), 10 accepted: the call's shape must be established, not assumed (offset 0 said, `comparable`); a column missing from one row of a pair is a difference, and schema parity is its own part; one field policy for both sides (`internal_columns`, no schema from a first row); a truncation marker is read; decimals keep their text on the API side too; an error read as an empty table is not evidence; a redirected query is not judged; no API query without a comparable member; the unmatched, missing and empty selections are told apart; requests are cited per finding, not per row.

## Smoke

Local `dkan_mcp_server`, draft profile: 16 calls and 2 API queries; totals 748 and 644 equal, five rows each equal, fields equal by row columns (its `get_schema` fixes `includeDictionary`, so described names wait for `comparable` in the stage 7 profile).

## Tests

`tests/test_mcp_consistency.py` (27): `Agreement`, `Totals`, `Fields`, `Rows`, `Evidence`, `Unmatched`, `Shape`, `Quiet`, `Compared`.

## Not in this stage

stdio (6), shipped profiles (7). Comparing search results, dataset metadata, filtered or sorted queries, or pages after the first.
