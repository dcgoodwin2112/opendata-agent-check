# Task: `--test-disallowed-api`, a robots.txt disallow as a finding and not a gate

Asked for by the owner on 11 December 2026. Full tier (robots, fetcher). One stage: plan review, suite, diff review with the security profile, full mutation run. Changes a principle of `PLAN.md` ("Rules for the tool's token (or `*`) apply to every request the tool makes"): the owner's decision, recorded there as revision 10.

## Why

The `robots.txt` CKAN ships disallows `/api/` to every agent. Of six production CKAN portals looked at on 11 December 2026, five carry that rule. On such a portal the tool reports `access.robots-api: fail` and then tests none of layer 4: the operator learns what the file says to agents and nothing of what an agent that reaches the API finds. Agents that do not follow `robots.txt` for a request a user asked for (`docs/checks.md`, `access.robots-agents`), and any agent that runs code, reach it regardless.

## Change

`check --test-disallowed-api`: for a portal you operate, or with its operator's agreement.

- **What is waived.** A `robots.txt` disallow of a request whose purpose is one of the API purposes (`checks/access.py::API_PURPOSES`: the platform probes, listing, metadata, datastore queries, SQL, the row limit, data dictionaries), to the portal's own origin, in a `check` run. The request is made.
- **What is not.** Everything else `robots.txt` says: the home page, dataset pages, downloads, `/data.json`, `llms.txt`; any other origin (`--allow-origin`); `Crawl-delay`, which is followed as before. A `robots.txt` that could not be read, or was refused, still stops the origin. A refusal (401, 403, 429, `Retry-After`, a challenge page) still ends every request to the origin: the flag waives a standing request, never an answer.
- **Not `questions` or `tasks`,** and not an MCP server: with the flag, a profile's walk is still not handed the portal's origin where `robots.txt` disallows the API (`mcp.*` steps stay `not-tested (robots-disallowed)`). A model's requests and a server's are not this tool's own. Left for a later decision.
- **Without the flag nothing changes.**

## Where

- `Fetcher(..., robots_waived=frozenset())`: purposes for which a disallow on `self.origin` does not stop a request that is not a task request. In `_run`, where a judged request is not allowed: if its purpose is waived, the origin is the portal's and `allowed is False` (the rules were read and say no), go on; else block as now. The decision is still recorded as disallowed (`st.judged`), so every finding about `robots.txt` reads as it did. Each request sent this way is counted (`Fetcher.robots_waived_sent`) and its line in `requests.jsonl` says so in `detail`.
- `cli.py`: the flag; `robots_waived=API_PURPOSES` when set. A line before the run: "robots.txt will not stop this run's API requests to the portal (--test-disallowed-api). Use it on a portal you operate, or with its operator's agreement."
- `checks/access.py::robots_api`: where requests were disallowed and made, the finding is still `fail`; the summary says an agent that follows `robots.txt` cannot make them and that this run made them at the operator's word; evidence gains `made_despite_robots`. `api_disallowed(run)` is unchanged (true), so the MCP walk is withheld as now.
- `results.py::report`: a bullet in "Limits of this run", bold, when `made_despite_robots` is above 0: how many requests, the option, and that the findings of layer 4 describe an API `robots.txt` asks agents not to use.
- No schema change: the count is in the finding's evidence (an open object). `compare` adds a note when one run has the count and the other has not.
- Docs: README (option row, one paragraph), `docs/reference.md` (option, "What the tool will not do"), `PLAN.md` (the robots bullet, revision 10), `DECISIONS.md`.

## Ledger

| # | Claim | Test |
|---|---|---|
| D1 | With the flag on the CKAN fixture carrying the shipped rule: `access.robots-api` fails and says the requests were made; layer 4 is judged; the run can be complete | `tests/test_run.py` |
| D2 | Without the flag the same portal is as before: layer 4 `not-tested (robots-disallowed)`, no API request sent | existing tests, and D1's control |
| D3 | The waiver is of API purposes only: a disallowed dataset page, download and home page are still not requested | `tests/test_run.py` |
| D4 | Only the portal's origin: an API request a redirect leads to on an allowed second origin whose `robots.txt` disallows it is not made | `tests/test_fetcher.py` |
| D5 | Not a task request; not when `robots.txt` was unreachable or refused; a 403 after a waived request still stops the origin | `tests/test_fetcher.py` |
| D6 | `Crawl-delay` still paces the waived requests | `tests/test_fetcher.py` |
| D7 | Each waived request is marked in `requests.jsonl` and counted; the report carries the bullet; the terminal says it before the run | `tests/test_cli.py` |
| D8 | With an MCP profile, the walk is still withheld | `tests/test_mcp_walk.py` |
| D9 | `compare` notes a run made with the flag against one without | `tests/test_compare.py` |
| D10 | `questions` and `tasks` do not take the flag | `tests/test_cli.py` |

## Done when

The suite and the full mutation run pass; README, reference and `PLAN.md` say it; `DECISIONS.md` has the entry.
