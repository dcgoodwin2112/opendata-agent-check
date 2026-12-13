# `tasks`: no MCP tool that takes the portal's address is offered for a target with a path

Asked for by the owner on 13 December 2026. Found by the cold read of `phases/path-refusal-wording.md`: for a target with a path the grant refuses every call that hands a server the portal's origin, but `tasks` still shows those tools to the model, so each `mcp` trial asks the model and has its calls refused (`refused`, `portal`). With the shipped CKAN profile every tool is such a tool. Tier: Full (it decides what a model is asked). Driver: claude-fable-5-2.

## What changes

1. `mcpbroker.Grant.capability()` gains a member `origin`: whether the capability's bindings hand over the portal's origin. Read from the profile's bindings; no change to `authorise`.
2. `Fetcher.origin_never_sent()`: true where the target URL has a path (the one condition under which the origin is withheld for the whole run; a refusal, a budget or robots.txt can come later and are handled where they are today). `_origin_bound` uses it.
3. `tasks/mcptool.McpTools.never_callable()`: true where it defines a tool, every tool it defines takes the origin, and `origin_never_sent()`. The table of tools is unchanged.
4. `tasks/runner._unavailable("mcp")`: where `never_callable()`, the reason is `portal-under-path`. The condition is then unavailable: no trial, no model request, no skipped trial. The session opened to learn the server's listing is closed as for `no-capability`. Checked after `no-capability`, which keeps its meaning (nothing to show).
5. Docs: `docs/tasks.md` (the conditions section, and the sentence added to "Read the result" on 13 December), `docs/reference.md` (the path paragraph), `docs/test-plan.md` (section 6: a row for `tasks` with the CKAN server), `DECISIONS.md`.

## Not changed

- `check`: the walk, its findings and their words.
- When the grant refuses (`Fetcher._origin_bound`), and `McpTools.run`: a call that reaches the grant for such a capability is still refused (`refused`, `portal`).
- **A profile with tools of both kinds** (none is shipped): its table is shown whole, as today, and a call to a tool that takes the origin is refused. Leaving such tools out of the table would change what a model is shown between two runs that `compare` reads as the same condition; that needs an identity for the table in `results.json`, a schema change.
- The count of trials before a run (`MAX_TRIALS`, the printed bound): every condition asked for is counted, as for every other reason a condition proves unavailable.
- The report and `run.complete` for a run whose only condition is unavailable: as for `no-capability` and `mcp-refused` today (incomplete; the report says the condition was unavailable and why).
- `compare`: an unavailable condition is compared by `available` alone; its reason is not printed, so `_REASONS` needs no new word.
- The results schema (a condition's reason is a string). A profile binding for origin and path.

## Tests (each fails with its change reverted)

- `Grant.capability`: `origin` true for a capability with a `portal-origin` binding, false for one without (shipped CKAN and DKAN profiles).
- `McpTools.never_callable()`: CKAN profile with a path, true; CKAN at the root, false; DKAN profile with a path, false; a mixed profile with a path, false; a profile that defines nothing, false.
- Runner, target with a path, CKAN profile: `conditions["mcp"]` is `{"available": False, "reason": "portal-under-path", "closed": None}`; no trial and no skipped trial for `mcp`; the model received no request for it; no `tools/call` on the wire; the session is closed. The other conditions run. (`run.complete` is false for such a run, as for any condition that could not run: seen in the run on the local CKAN, test plan row 6.9.)
- Runner, target with a path, DKAN profile: `mcp` available, its trials run and reach the wire.
- Runner, target with a path, a profile whose listing approves nothing to show: the reason stays `no-capability`.
- The existing test of `McpTools.run` for a target with a path stays as it is.
- Mutations for each branch.

## Risks

- The session to the MCP server is still opened (initialize, tools/list) before the condition is found unavailable: the listing is what says which tools are approved. As for `no-capability` today.
- A reader of `results.json` that expected `mcp` trials with `refused`/`portal` for such a run now finds the condition unavailable: logged in `DECISIONS.md`.

## Plan review (codex `review_plan`)

5 received, 5 reproduced by reading the code at the line. Taken: the `compare` edit is dropped (an unavailable condition's reason is not printed); tools are not left out of a mixed profile's table (it would change what a model is shown with no record of it), so the existing test of a refused call stays; the trial count and the zero-trial report are stated as unchanged; a case that keeps `no-capability` is added.

## Stage log

| Stage | Tests | Mutations | Reviews |
|---|---|---|---|
| the condition's availability | `tests/test_task_runner.py` (`Availability`), `tests/test_task_mcp.py`, `tests/test_mcp_profiles.py`, `tests/test_base_path.py`; `tests/test_task_command.py` (`UnderAPath`: the command, a target with a path, over Streamable HTTP) | 13 added (`tmp-*`), 1 re-synced; 771 of 771 affected killed | codex `review_diff`, security profile: 1 received (docs wording), 1 fixed |

Run on the local CKAN under `/portal/` with `ckan-mcp-server` over stdio: `mcp: unavailable (portal-under-path)`, 0 tool calls, the other three conditions 18 of 18 (test plan row 6.9).

## Phase end

| Role | Received | Reproduced | Fixed | Left |
|---|---|---|---|---|
| plan-vs-diff (codex) | 3 | 3 | 2 | 1 |
| cold-read (Opus 5.5, `git archive` copy) | 4 | 4 | 1 | 3 |
| final-adversarial (Opus 5.5) | 2 | 2 | 2 | 0 |
| second-audit (Fable 5.2) | 0 | 0 | 0 | 0 |

Fixed: the docs say the rule is about the tools a model would be shown, not those approved; a test of the command itself with a real target under a path (the runner tests patch `origin_never_sent`); `docs/tasks.md` lists the reasons a condition is unavailable for, says that an earlier reason (robots.txt closing the API) is given first, and that it is a fetch of an API path that closes `mcp`.

Left:

- The `McpTools` test makes its mixed and empty tables by hand, not from a profile (plan-vs-diff). The predicate's branches are covered; no shipped profile is mixed.
- Older than this change, each read at the line:
  - **A session opened for a condition that then proves unavailable stays open until the run ends,** and where the run ends by time it is not ended at all (the teardown is refused past the run's end). True of `no-capability` and `mcp-budget` before this change.
  - **Time running out during setup is reported as `mcp-refused`:** no session was tried.
  - **A server whose tool list could not be read whole is reported as `no-capability`,** where the cause is the listing.
