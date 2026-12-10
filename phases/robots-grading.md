# Task: grade the robots checks by what kind of agent is disallowed (plan)

Asked for by the owner on 10 December 2026. One stage, Full tier (robots policy). Built on 10 December 2026 with the owner's go-ahead and the three recommendations below.

## The fault

`access.robots-agents` and `access.robots-api` check 18 tokens as one group: a disallow to any of them is a `fail`. The tokens are clients of different kinds, and a disallow means something different for each.

| Class | Tokens | A disallow means |
|---|---|---|
| `user`: fetches because a person asked, at that moment | `ChatGPT-User`, `Claude-User`, `Perplexity-User`, `MistralAI-User`; added: `meta-externalfetcher`, `Amzn-User` | The portal asks an agent answering someone's question to stay out. What this tool is about |
| `search`: builds a search or answer index | `OAI-SearchBot`, `Claude-SearchBot`, `PerplexityBot`, `DuckAssistBot` | The portal is less likely to be found or cited. Its data is as usable as before |
| `other`: training, a public corpus, or no first-party source | `GPTBot`, `ClaudeBot`, `Google-Extended`, `Applebot-Extended`, `meta-externalagent`, `Amazonbot`, `CCBot`; unsourced: `anthropic-ai`, `Bytespider`, `cohere-ai` | A choice about training or reuse. Says nothing of whether an agent can use the portal |

So a portal that disallows only `GPTBot` and `CCBot`, a common and deliberate choice, fails both checks today.

Each token's class is from its vendor's own page, read on 10 December 2026 (the pages `docs/checks.md` already cites, and Meta's and Amazon's for the two added). Where a page does not settle it (`CCBot`: "an open repository of web crawl data"; `DuckAssistBot`: fetches "in real-time" for answers that cite sources; `Amazonbot`: "may be used to train") the token is in the class that is **not graded**. Three tokens have no first-party page and are `other`.

## Change

One table in `checks/access.py`: token, class. 20 tokens.

### `access.robots-agents` (the page at the target URL)

In this order:

1. **`not-tested`**, as now, when `robots.txt` was not read (unreachable, refused, or a request the run may not make). Unknown is not a pass.
2. **`pass`** when there is no file (404): "There is no robots.txt: no agent is asked to stay out."
3. **`fail`** when the file's rules for an agent it does not name disallow the page. Judged on its own, with the parser's unnamed-agent mode, not inferred from the 20 tokens: a file that names and allows all 20 and disallows every other agent still fails, and the summary says the rule is the one for agents the file does not name.
4. **`fail`** when a `user` token is disallowed the page, by name or through those rules.
5. **`pass`** otherwise. The summary still says what was found: "robots.txt disallows no agent acting for a user from the home page. It disallows 2 other crawlers by name (CCBot, GPTBot) and 1 search indexer (PerplexityBot)."

Evidence keeps its members (`named`, `disallowed`, `disallowed_by_default_rules`, `tokens_checked`) and gains `unnamed_agents_allowed` (true or false) and `disallowed_user`, `disallowed_search`, `disallowed_other` (the names, each token by its effective rule, or null). An open object: no schema change.

### `access.robots-api` (the API requests the run set out to make)

Precedence, first match:

1. `not-tested`, as now, when `robots.txt` was not read or the run reached no API request.
2. **`fail`**, as now, when `robots.txt` stopped this client.
3. **`fail`** when a `user` token is disallowed one of the requests judged, **whatever else was left unjudged**: a confirmed denial is a denial.
4. The branches for incomplete coverage, as now and with their reasons (`robots-unreachable` for an origin whose file was not read, a hop not made, a probe refused, `budget` past the first 300 requests). **Changed:** a denial to a `search` or `other` token no longer overrides them. Today a named `GPTBot` denial beside an off-origin redirect is `fail`; it becomes `not-tested`, with the denial counted in the summary.
5. `not-applicable`, as now, when no platform was detected.
6. **`pass`**, only on complete coverage: "robots.txt allowed all N API requests this run set out to make, to this client and to the 6 agents acting for a user that were checked." Where `search` or `other` tokens are disallowed one of them, a second sentence counts them by class. The summary no longer says every token was allowed.

Evidence: `ai_tokens_disallowed` stays (all classes); `user_tokens_disallowed`, `search_tokens_disallowed`, `other_tokens_disallowed` are added.

**The shipped CKAN rule is named** in branch 2, only when every one of these holds, for a request that was actually stopped, on the portal's own origin: this client is not named in the file; the file's rules for unnamed agents disallow that request's own path; the path begins `/api/`; the same rules disallow `/api/x` (a prefix rule, not `/api/$`) and allow `/`. Then: "The file's rules for agents it does not name disallow /api/, as the robots.txt CKAN ships does." No more: not that the file is CKAN's (unknowable), and no promise that one added line opens the API (a named group replaces the rules for unnamed agents rather than adding to them, and a longer rule elsewhere can still win). The operator's remedy stays where it is, in the README.

### Not changed

- What this tool requests. It follows `robots.txt` as before, for itself.
- `access.robots` and `mcp.robots`.
- The statuses available: no "warning". The results schema.

## What is not claimed

A disallow is what the portal asked, not what an agent does. On their own pages, OpenAI (`ChatGPT-User`), Perplexity (`Perplexity-User`), Meta (`meta-externalfetcher`) and Amazon (`Amzn-User`) say a fetch a user asked for may not follow `robots.txt`; Anthropic says its bots honour it and gives no exception; Mistral says the token governs where user requests may go. `docs/checks.md` says this beside both checks, with the date read. The grade is on what the file says to that class of agent.

## Effects

- A portal that disallows only `search` or `other` tokens moves from `fail` to `pass` on both checks. Stock CKAN still fails `access.robots-api` (its rule is for every agent).
- `tokens_checked` is 20, not 18; summaries that count tokens change.
- **`compare`** between a run before and one after reports a changed status on these findings, in the same list as a change the portal made: with an identical `robots.txt`, a portal can appear to have opened. And a change in counts alone, with the status the same, is not reported at all (`compare` reads statuses). Both are said in the check reference and in `DECISIONS.md`. A version number is the owner's.
- Two existing tests change with branch 4: `tests/test_run.py`, a named `GPTBot` denial on the CKAN probe beside an off-origin API redirect (now `not-tested`), and a refused probe of a named platform with a `GPTBot` denial (the same).
- `docs/local-ckan.md`: the local CKAN's added group opens the API to this tool alone, so `access.robots-api` there stays `fail` (every `user` token is still under the rule for every agent). Said in that page.

## Ledger

Tests in `tests/test_robots_grading.py`; existing tests of both checks are updated where a count or summary changes.

| # | Claim | Test |
|---|---|---|
| G1 | Every token has exactly one class; the classes are the table above | new |
| G2 | Agents: only `other` or `search` tokens disallowed, by name: `pass`, each named in the summary and evidence by class | new |
| G3 | Agents: a `user` token disallowed by name: `fail` | new, one test per token by subtest |
| G4 | Agents: the rules for unnamed agents disallow the page: `fail`, whatever is named, including a file that names and allows all 20 tokens | new |
| G5 | Agents: a `user` token named and allowed while unnamed agents are disallowed: `fail`, and the summary names the rule for unnamed agents | new |
| G6 | API: this client stopped: `fail`, as now. The CKAN sentence with the stock file; not with `Disallow: /api/$`, a denial from a group that names this client, a denial on a redirect's origin, or a file that also disallows `/` | new; the CKAN fixture's stock `robots.txt` |
| G7 | API: this client allowed, a `user` token disallowed an API request: `fail`, also beside an unjudged request | new |
| G8 | API: this client allowed, only `search` or `other` tokens disallowed: `pass` on complete coverage, counted by class in the summary and evidence; the pass summary names what was checked | new |
| G9 | API: incomplete coverage with only `search` or `other` denials keeps its `not-tested` reason and counts them; with none, as before | the two changed tests in `tests/test_run.py`; new, both token classes against one incomplete run |
| G10 | The two added tokens are matched as the file names them, without regard to case | new |
| G11 | Agents: no file is `pass` with its own summary; a file that could not be read, or a request the run may not make, is `not-tested` as before | new |

## Stages

One stage: plan review (this file), implement with tests, mutations for every branch above, suite, diff review with the security profile, full mutation run. Then `docs/checks.md` (both rows: the classes, the sources and the date, what vendors say of following the file), the checks table (`README.md` or `docs/reference.md`, whichever holds it by then), `docs/local-ckan.md`, `DECISIONS.md`.

## For the owner

1. **Search indexers: reported, not graded** (recommended). The other reading: an agent cannot use what it cannot find, so a disallow to them is a `fail` too. Against it: it is one step removed from use, and operators block indexers for load.
2. **`DuckAssistBot` in `search`** (recommended), though it fetches in real time: its vendor calls it a crawler for answers and does not say a person's request triggers each fetch.
3. **Two tokens added** (`meta-externalfetcher`, `Amzn-User`), because the graded class should hold every user fetcher the cited pages list. Other tokens those pages list (`Amzn-SearchBot`, `meta-webindexer`, `MistralAI-Index`, `MistralAI-Training`, `Applebot`) are not added: they would only lengthen the ungraded classes.

## Plan review, 10 December 2026

Six findings, all taken: (1) "pass otherwise" swallowed the `not-tested` of an unread file: the order is written out, and no file has its own summary; (2) the rule for unnamed agents is judged on its own, not through the tokens; (3) precedence for the API check with incomplete coverage, the two tests it changes, and a pass summary that no longer says every token was allowed; (4) the CKAN sentence is tied to a request that was stopped and to the rule that stopped it, with four negative cases; (5) the sentence promises no remedy; (6) what `compare` will and will not report is said to users.

## Stage row

| Tests | Mutations | Reviews |
|---|---|---|
| 12 new in `tests/test_robots_grading.py`, 9 existing updated (suite 1,467) | 38 new, 3 replaced, 1 repointed | plan 6 / 6 taken; diff (security) 4 / 4 taken |

Diff review: (1) the page was judged without its query, so a rule ending at the path failed a target that has one: both checks of the page now use the target whole; (2) the CKAN sentence was triggered by a made-up path under `/api/`, which a file of exact paths could match: it now asks which rule decided the stopped request (`Rules.decided`), and says it only for `Disallow: /api/` itself; (3) any answer in the 400s was called a missing file: only 404 and 410 are; (4) "until 0.5.1" read as if 0.5.1 held the change.

Built differently from the plan: up to three tokens of a kind are named in a summary and the rest counted (a summary is cut at a length; evidence holds the counts). The CKAN sentence is tied to the rule that decided a stopped request, not to the shape of the rules.
