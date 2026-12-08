# Phase 2, stage 8: packaging, README, CI

Tier: Medium (CI, docs, a test tool; no fetcher, broker or transport code). Parent: `phase-2.md` (ledger C15).

Status: **built.**

## What changed

- **`tools/fixture_portal.py dkan|ckan PORT mcp`** also serves, at `/mcp`, the fake of the MCP server that goes with the platform, built from that server's captured tool list (`tests/test_mcp_profiles`).
- **`tools/wheel_mcp_check.sh BIN`**: with an installed copy of the tool, for each platform, a list-only run (no profile: `mcp.tools` passes, `mcp.profile` and the walk are `not-applicable`, nothing is called) and a run with the shipped profile by name, on a pinned sample (the list-only run's sample with the two datasets of the expected tables put first, reused with `--same-sample`): exactly 16 calls for DKAN and 13 for CKAN, the consistency findings passing, results valid against the packaged schema.
- **CI `wheel` job:** after the existing checks, asserts from the installed wheel, outside the checkout, that the shipped names are the profile files in the source and that each loads with the source file's digest; then runs the script above. This is stage 7's "the built wheel holds the profiles".
- **`tests/test_wheel_check.py`** runs the same script against the source tree through stand-in launchers, on every Python in the matrix.
- **README:** status paragraph; the MCP notes say what is compared with the API. **`docs/checks.md`:** layer 5 rows, with why each check is there and how strong the evidence is.

## Stage review

Codex, general profile: 5 received, 5 accepted and fixed: the script counts tool calls at the fake server itself (`/__calls` on the fixture portal: zero after the list-only run, exactly 16 or 13 after the walk), not from the tool's report; the fixture portal takes a free port and the script fails if it does not start; the work directory is removed; the test's launchers quote their paths; the README names the transports each server was run over. A test asserts the script fails, with its message, when the expected count is wrong.

## Not done here

- **A wheel was not built locally:** the machine has no `setuptools`, and installing one is a dependency install the owner's hook stops an agent making. The wheel steps run in CI only; the script they call is tested locally against the source tree.
- **The `[validate]` extra** stays parked for the owner (a new dependency).
- **No version bump, tag or release.**
- No link to the MCP specification was added to `docs/checks.md`: opening it is an outside request, which this phase parks. The page cites the reading recorded in `phases/phase-2.md`.
