# Wording: why no MCP tool is called for a portal under a path

Asked for by the owner on 13 December 2026, after the CKAN-under-a-path pass (`docs/test-plan.md`, section 6): the walk's findings said `the call was not permitted (portal-not-requested)`, which does not name the path as the cause. Tier: Full (the fetcher's word, the MCP walk). Driver: claude-fable-5-2.

## What changes

1. `Fetcher._origin_bound` returns the fixed word `portal-under-path` where the target had a path (today `portal-not-requested`). Its other answers are `_portal_requested`'s, unchanged. No change to when a call is refused.
2. `checks/mcpwalk.py`: for that word the row's detail is `the call was not made: the target URL has a path, and a profile hands a server the portal's origin alone` (the target's path, not the portal's: the refusal also holds where the platform was found at the root of the host). Status and reason stay `not-tested`, `error` (no new reason: the results schema is unchanged, 0.5). Every other denied word keeps `the call was not permitted (WORD)`.
3. `tasks`: unchanged. `tasks/mcptool.py` reads any word it does not know as `("refused", "portal")`, and the new word is one.
4. Docs: `docs/reference.md` (the path paragraph names the sentence), `docs/test-plan.md` row 6.8, `DECISIONS.md`.

## Not changed

- No profile binding for origin plus path: the walk still calls no origin-bound tool under a path.
- The results schema, the reason vocabulary, `compare`.

## Tests (each fails with its change reverted)

- `tests/test_base_path.py`: `_origin_bound` gives `portal-under-path` under a path, over both transports and for a platform found at the root when the target had a path; `portal-robots` and None at the root as before.
- A walk with the shipped CKAN profile, under a path and with the platform found at the root for a target with a path: no call on the wire; the rows the grant refused are `not-tested (error)` with the sentence, in the row and the summary; `mcp.sample` stays `not-applicable`; the report holds the sentence and not the word `portal-not-requested`.
- At the root, a portal this tool would not request is still said as `the call was not permitted (portal-not-requested)`.
- A `tasks` MCP tool for a target with a path: the portal's own stop is None, the client's word is `portal-under-path`, the stop is `("refused", "portal")`, nothing on the wire.
- Mutations: the two that hold the old word in `_origin_bound` re-synced; new ones for the word and for the sentence's branch.

## Risks

- A reader of `results.json` who matched the old word in a row's detail, or in a finding's summary (which repeats the first untested row's detail): both are free text, not a vocabulary; logged in `DECISIONS.md`.
- The word reaches `mcpbroker.Denied` and `McpClient.denied` only as a pass-through: checked by grep, no other table lists it.

## Plan review (codex `review_plan`)

4 received, 4 reproduced by reading the code at the line, 4 taken: the sentence names the target's path (it also holds for a platform found at the root); the walk test uses the shipped CKAN profile and asserts the sentence only on refused rows; the task test asserts the client's word and that the portal's own stop is None; the summary is named beside the row as a changed text, and the old wording is asserted at the root.
