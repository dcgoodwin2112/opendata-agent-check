# Phase: `suggest`

Settled by the owner on 11 December 2026: both drafts, for version 0.9.0. Tier: Full.

## What

`opendata-agent-check suggest RUN [--out DIR] [--platform ckan|dkan] [--base-path PATH]`

Reads a finished check run's `results.json` (the file or its directory). Makes no request. Writes up to two drafts for the portal's operator to edit:

- `robots-draft.txt`: candidate `Allow` lines for the read routes of the platform's API.
- `llms-draft.txt`: an `llms.txt` skeleton with what the run measured filled in and the rest marked `TODO`.

Each opens with lines saying it is a draft, from which run and date, and not a recommendation of whom to admit.

## Why

- `access.llms-txt` fails on every portal run so far and the report does not say what the file should hold.
- Five of six production CKAN portals looked at on 11 December 2026 carry the `Disallow: /api/` CKAN ships. A plain run of such a portal ends at two blocked platform probes with most checks not tested. The operator's next question is what to change.

## Input

- `results.json` only, read as `compare` reads one (bounded, schema-validated). `requests.jsonl` is not read.
- Schema 0.5, a check run. A task run or an older schema is refused with the reason. A run that is not complete is accepted: the blocked run is the case this serves.
- A results file is untrusted. Nothing from it is copied into a draft as text. What reaches a draft is parsed and written anew, or the draft does without it: the origin (scheme, host, port), the date (parsed, written as a date), the platform (one of two words), its version (digits, letters, `.`, `+`, `-`; 40 at most), the base path (below), the crawl delay (a number), an advertised API description URL (same origin, plain path, no query).

## `robots-draft.txt`

- Written only when `access.robots-api` failed, requests on the portal's own origin were disallowed to this client (a count the check records from this version on), and the group that applied to it was `*`. The lines belong inside that group.
- Not written, with a note saying why, when: only agents acting for a user were disallowed (the run does not record which group stopped them); the file has a group naming this tool; the platform or base path is not known.
- Lines are fixed text per platform, kept beside the adapters' routes and held to them by a test: every API request a fixture run makes is covered by a line. One route, bounded: `PATH$` and `PATH?` for an action or endpoint; `Allow: PATH/` for a route that takes an identifier, with a commented `Disallow: PATH/*/` offered for what lies beneath an item. A sibling route with a longer name is not admitted.
- Covered: the chosen platform's read routes. Not covered, and said in the draft: the other platform's probe (this tool's own), where a redirect leads, another origin, a data dictionary a publisher linked elsewhere, downloads and dataset pages.
- The draft says the lines are candidates to check against the whole file: a longer `Disallow` there still wins, and a group that names an agent replaces `*` for that agent.
- Base path: the run's, when the platform was detected and the path is plain (`/segment` of letters, digits, `.`, `_`, `~`, `-`). Masked, or holding a character that means something in a robots rule (`*`, `$`, `%`): no lines. Platform not detected: `--platform` and `--base-path` (`/` for the root) are both required, and the draft says they are the operator's word. They are refused where the run recorded its own.

## `llms-draft.txt`

- Not written when `access.llms-txt` passed.
- Filled in: origin, platform and version, the read routes as code spans with one fixed line each (not links: they hold placeholders), the API description URL when the portal advertised one, the crawl delay.
- `TODO` lines: the portal's name, what it holds, licence, contact; the catalogue address when the run read a DCAT-US catalogue (the run does not record where it was found); the MCP server's public endpoint when the run had one (never the run's own: it may be private or hold a query).
- No dataset title or description is copied.

## Output

`--out` (default `oac-suggest`). Both files or none; an existing file is not replaced (the writer of `results.json`, shared). Notes on what was not drafted go to the terminal.

## Scope

`PLAN.md` "Out of scope" keeps "Fixing anything on the portal". Added (revision 11): drafting text for the operator to edit is in scope; the tool sends nothing and decides nothing about whom to admit.

## Not in this plan

- Fetching the portal's `robots.txt` to merge into, or to prove the lines against.
- Per-agent policy, `ai.txt`, `llms-full.txt`, Content Signals.

## Stages

| Stage | Tests | Mutations | Review |
|---|---|---|---|
| Plan | | | 10 received, 10 taken: no group edit for agents the run cannot place; lines are candidates, bounded per route; coverage defined and its limits said; base path validated for a robots rule, required from the operator when not recorded; every interpolated value parsed and written anew; `requests.jsonl` not read; catalogue and MCP addresses left `TODO`; accepted inputs stated |
| Implementation | `tests/test_suggest.py` (12), `tests/test_robots_grading.py` | 34 added, 9 moved with the writer; `--changed main` 272 of 272 killed | security: 5 received, 5 reproduced, 5 fixed |
| Second review | `test_the_lines_close_nothing_a_file_allows` | 1 added, 2 repointed | security: 3 received, 3 reproduced, 2 fixed, 1 left (`DECISIONS.md`) |
