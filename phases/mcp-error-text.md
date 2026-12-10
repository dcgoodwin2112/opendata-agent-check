# Task: an MCP error judged on its own words

Asked for by the owner on 10 December 2026, after a walk of `ckan-mcp-server` on a local CKAN: `mcp.error-names-columns` was `not-tested` ("the profile gives no rule for reading the columns an error names") and that alone marked the run incomplete. Every walk with that profile would say so. One stage, Full tier (MCP).

## Seen

The step is made (a `query_rows` call for a column that does not exist) and answered with `isError`. The server's error is the portal's message as text; it has no list for a rule to point at, so the profile has no `error_columns` rule and the answer goes unjudged. `api.error-names-columns` judges the same situation on the portal's API by the error's own words.

## Change

`mcp.error-names-columns`, where the tool's rule has no `error_columns` member, is judged as `api.error-names-columns` is: on the words of the error.

- `mcpbroker.Reading` gains `error_text`, read only where `read_result` is asked for it (`words=True`: the walk asks for the wrong-column step of a tool with no `error_columns` rule, and no other): for an answer with `isError: true`, the `text` of its text content items, joined by a newline. `None` unless `content` is a list of at most 100 items, at least one is a text item whose `text` is a string, and the joined text is not blank and at most `MAX_ERROR_TEXT` (65,536) characters. `None` for an answer that is not an error and for a JSON-RPC error (its message is not passed to the walk today). `structuredContent` is not read: a list there needs a rule's path. Held in memory only: never written to results, the log or the report.
- `mcpwalk._judge`, kind `column`, no `error_columns` rule:
  - success: `fail`, as now;
  - the ordinary rows call for the same resource was not answered as a success: `not-tested`, "the tool answered no ordinary query for this table, so its error for a wrong column shows nothing" (the control the missing-item probes already use);
  - the table's columns are not known whole (`mcpwalk._baseline`: a schema answer the rule reads fields from, unless partial or unread; then, or with none, the keys of a first page of rows that is not partial and holds every name a partial schema gave), or are more than `MAX_NAMES` (500), or one is empty or longer than 128 characters: `not-tested`;
  - `error_text` is `None`: `not-tested`, "the error's words could not be read";
  - fewer than two known columns: `not-tested`, "one column: its name in an error may be an ordinary word of the message";
  - every known column named (the API check's pattern: the name not inside a longer word): `pass`; else `fail`, "the error does not list the valid columns".
- Work is bounded: at most 500 names of at most 128 characters, each searched for in at most 65,536 characters.
- A rule with `error_columns` is read as now: the profile's path, and no reading of the text. `dkan_mcp_server` is unchanged.
- No call is added or changed. No profile changes. No schema change.

## Effects

- `ckan-mcp-server`: `not-tested` becomes `fail` on a server whose error does not name the columns (the fake's, and the real one's as seen on 8 December). A walk with it can be complete.
- `compare`: a run before and a run after differ on this finding for that profile (`not-tested` to `fail`). Named in `DECISIONS.md`.
- A profile written by someone else with no `error_columns` rule is now judged where it was not.

## Limits, stated in `docs/profiles.md`

- All of a table's columns appearing in an error is taken for a list; a message that happens to hold every name passes. Two columns at least, as the API check.
- A list only in a JSON-RPC error's message, or only in `structuredContent`, is not read without a rule.

## Ledger

Tests in `tests/test_mcp_walk.py` and `tests/test_mcp_profiles.py`.

| # | Claim | Test |
|---|---|---|
| E1 | No rule, error text names every column: `pass` | `test_an_error_with_no_rule_is_judged_on_its_words` |
| E2 | No rule, error text names some or none: `fail` | the same; the CKAN expected table (`not-tested` to `fail`) |
| E3 | No rule, one known column: `not-tested` | `test_one_column_is_not_a_list` |
| E4 | No rule; a JSON-RPC error, blank or malformed content, or text past the cap: `not-tested` | `test_an_error_without_usable_words_is_not_judged`, `test_error_text_is_read_only_from_an_error_and_within_its_caps` |
| E5 | A name inside a longer word is not that name | `test_an_error_with_no_rule_is_judged_on_its_words` |
| E6 | With an `error_columns` rule the text is not read | `test_a_rule_for_the_columns_is_read_and_the_words_are_not` |
| E7 | `error_text` is in no output | `test_the_errors_words_are_written_nowhere` |
| E8 | The ordinary rows call failed too: `not-tested` | `test_a_tool_that_answers_no_query_shows_nothing_by_its_error` |
| E9 | Columns known only from a partial answer, or too many or too long: `not-tested` | `test_columns_from_a_partial_answer_are_not_a_baseline`, `test_too_many_or_too_long_names_are_not_searched_for`, `test_a_column_with_no_name_is_not_searched_for` |

## Done when

The suite and the full mutation run pass; plan review before, diff review (security profile) after; `docs/profiles.md`, `phases/phase-2-stage-7.md` note and `DECISIONS.md` say what changed.

## Plan review, 10 December 2026

Six findings, all taken: (1) JSON text of `structuredContent` hides escaped and non-ASCII names and matches `true`/`false`: not read at all; (2) a partial schema is not a baseline; (3) a work bound over names and text; (4) blank or malformed content is not readable words; (5) the ordinary rows call as a control; (6) the existing walk assertion and mutation that the change invalidates.

## Stage row

| Tests | Mutations | Reviews |
|---|---|---|
| 10 new, 2 expectations changed (suite 1,451) | 32 new, 1 replaced, 1 repointed | plan 6 / 6 taken; diff (security) 3 / 3 taken |

Diff review: (1) a sparse first page of rows stood in for a partial or oversized schema and an error naming only its keys passed: `_baseline`; (2) an empty row key matched anywhere: not searched for; (3) an error's text was kept for every call: now only where it is judged.
