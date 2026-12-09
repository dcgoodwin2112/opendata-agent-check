# Phase 3: layer 6, the task test

Tier: Full for everything that calls a model, hands a model a tool, or reads what a model wrote (stages 2 to 8); Medium for questions and reporting (1, 9); Small for test doubles (0). Driver: claude-fable-5-2 (the owner's session; `REVIEWERS.md` names Opus 5.5 for the non-injection work, and the session does not switch). Branch: `phase-3`. Source: `PLAN.md` revision 7, "Layers" 6, "Three egress policies", "Testing", and the Phase 3 row.

Status: **stages 1 to 10 done; phase-end roles run; merged.** Stage 10 (one real-model run) was started by the owner on 9 December 2026: see "Smoke run" below. Plan review: codex `review_plan`, 14 received (13 major, 1 minor), all accepted and folded in below. None was reproduced by a command; each was checked by a read at the `file:line` it cites.

## Goal and scope fence

`opendata-agent-check tasks URL --questions FILE --provider P --model M` asks a model the same questions about one portal under up to four conditions and records, per trial, whether the answer was right, what it cost and what stopped it. `opendata-agent-check questions URL` writes the questions file from the portal's own data. Results schema 0.4 adds a `tasks` section; `compare` learns stale questions.

The release gate is the scripted model: no provider, no key, no outside request.

Out of scope: a default model; a leaderboard or any cross-portal number; free-form SQL or filters through MCP (profiles bind none); questions that need more than one resource joined; streaming responses; images; a hosted judge; kept transcripts; Phase 4's before-and-after method.

## For the owner

1. ~~**How the tool speaks to a provider.**~~ Settled by the owner on 8 December 2026: the tool's own client (`PLAN.md` revision 8). As put to the owner: `PLAN.md` says `[tasks]` carries model provider adapters and that "the model SDK is wired through its policy before any task test is built". Recommended, as for MCP in Phase 2: the tool's own client on the standard library through `Fetcher` (one POST path to the provider's API host, the key sent to that host only). No dependency; the egress policy is enforced by the code that enforces the other two; `[tasks]` becomes unnecessary. The alternative is the vendors' SDKs behind a transport routed through the policy; `openai` is Apache-2.0 (compatible only under GPL version 3). Either answer changes `PLAN.md` or adds a dependency, so it is the owner's. Stages 0 and 1 call no model and do not wait.
2. **The real-model smoke run** (spends money; needs a provider, a model and a key in the environment).
3. The 0.3 tag.

## Design

### Words

- **Question:** `id`, `template`, `inputs` (resource keys and slot values), `text` (what the solver sees), `kind` (`integer`, `number`, `string`, `key`, `text`), `tolerance` for a number, and a **fingerprint** of its answer. The answer itself is held by the grader only.
- **Condition:** `alone`, `fetch`, `fetch-guided`, `mcp`.
- **Trial:** one question, one condition, one attempt (its ordinal is recorded). States:
  - *completed:* `correct`, `wrong`, `no-answer`;
  - *cut:* `limit` (which one), `refused` (the portal or server stopped answering), `provider-error` (category), `ungraded` (a judge was needed and unavailable or gave no verdict);
  - *not started:* the run ended first.
- **Eligible:** a question is eligible in a condition when it was admitted, is not stale, and the condition was available.

### Budgets, fixed before any request

One task run has one portal request budget, `--max-requests` (default 240 for `tasks`, 120 for `questions`), covering every portal request (MCP requests have their own caps, below, even when the endpoint is on the portal's origin; a refusal there stops both): `robots.txt`, detection, enumeration, admission and recomputation, guidance, and the model's fetches, every redirect hop included. Pacing is the shared fetcher's. The upper bound on requests is printed before the first one (`PLAN.md`, "Budgets"); what is left is printed again, with the model-call bounds, before the first model call. A preflight that spends the budget leaves questions `ungradable (budget)` and no trial is started.

MCP in a task run has two caps that stay independent and are both reported: the grant's tool calls (120) and the transport's HTTP requests (160: calls, the handshake or probe, listing, teardown). Either ends the `mcp` condition's remaining trials as `limit`.

### Questions (`tasks/questions.py`)

Templates, each computing its answer through the adapter (`query`, `metadata`), never through a model:

| Template | Text (client template; bracketed values are slots) | Answer | Admitted only when |
|---|---|---|---|
| `row-count` | How many rows does the table [resource title] of dataset [dataset title] have? | integer | the table was read whole (below) |
| `distinct-values` | How many different values does column [column] of table [resource title] have? | integer | the table was read whole |
| `keyed-value` | In table [resource title], what is [column B] in the row where [column A] is [value]? | string or number | the table was read whole and [value] occurs once in column A; a duplicate key is `ungradable (duplicate-key)` |
| `column-holder` | Of these datasets: [titles], which one has a table with a column named [column]? | key (the dataset's key, name or title) | the candidates are the sampled datasets, named in the question; every table of every candidate had its fields read whole (no distribution skipped, unread, refused or without a datastore answer); the column is in exactly one candidate |

- **"Read whole" is established, not assumed** (`tasks/reading.py`). Pages of 100 are read from offset 0. All of: the API gives a total that is a count, not an estimate, and not negative; it is the same on every answer; the rows read equal it; one more request at `offset = total` returns no rows; no page equals the page before it; row numbers, where the answer carries them (CKAN `_id`; DKAN `record_number` where the portal shows it), are all different; and **each join between two pages is asked for again** as two rows across it, which must be the two rows already read. The joins are what show a table that changed between pages, or an offset that did not do what was asked, where counts still add up. Values are compared as the portal wrote them (`0.1` is not `0.10000000000000001`; an object is not an array). Anything else is `ungradable` with its reason (`no-table`, `no-total`, `estimated-total`, `too-large`, `bad-page`, `truncated`, `total-changed`, `paging-unproven`, `error`, `refused`, `budget`, `not-requested`). Bounds: 2,000 rows, 42 requests a resource, cells nested 8 deep. Cost: a one-page table is 2 requests; n pages are 2n. Stated limit: a table that changes away from any join, with its total unchanged, is not seen. Fixtures: a truncated result, a missing total, a duplicate key, a portal that ignores `offset`, overlapping pages, a total that changes between pages, and a table with legitimately repeated rows (admitted).
- **Slots.** A slot value is portal text: 80 characters, one printable line, and unchanged by the redactor, or the candidate is dropped. A column whose name holds a word the redactor treats as a credential's label (`password`, `token`, `api_key`, as any word of the name) is not asked about, and no value from it is shown. Numbers are answers only within 40 digits and an exponent of 40. 5 questions per template by default, chosen by the run's seed; a dataset sampled under two handles, or a column a portal lists twice, makes one candidate.
- A table question is established only while the table is still listed under the dataset the question names (`moved` otherwise). `column-holder` accepts the holder's identifier, and its title only where no other listed dataset has that title or that identifier; where the holder's identifier is itself a title on the list the question is `ungradable (ambiguous)`.
- `id` = hash of template and inputs (stable across runs). `fingerprint` = SHA-256 over the id and the canonical answer.
- **Questions file** (`opendata-agent-check/questions/1`, JSON): portal origin, platform, seed, when generated, and per question `id`, `template`, `inputs`, `text`, `kind`, `tolerance`, `fingerprint`. No answer. Hand-written questions (`template: "hand"`) carry `text`, `kind`, `answer` and optional `tolerance` (0 up to 1, for `number`); their id is a hash of those, decimals as written, so an edited question is another question. They are the operator's, never checked against the API, never stale.
- **Loading does not trust the file.** Origin and platform must be the run's; ids unique; for a generated question the id, text, kind and tolerance are rebuilt from `template` and `inputs`, and a file whose values differ is a usage error (nothing requested). Inputs are validated as identifiers and bounded slot values.
- **At run time** each generated question's answer is recomputed through the API. A fingerprint that differs from the file's: `stale`, not asked. One that can no longer be established: `ungradable`. Expected answers exist only in the grader's memory.

### Model egress (stage 2; shape depends on the owner's answer)

Before any solver: one path for model traffic, to the provider's API host only, the key sent to no other host, redirects refused, a stated retry count, a deadline on every call, bounded reads, and request-log entries without bodies or key. Proven against a loopback fake provider (redirect, slow answer, oversized answer, 401, 429, 529, malformed JSON, malformed usage). `Scripted` needs none of it.

### Model interface (`tasks/model.py`)

`Model.complete(system, messages, tools, max_tokens, deadline) -> Reply(text, calls, usage, stop)`; `ProviderError(category)` with fixed categories (`auth`, `rate-limit`, `overloaded`, `bad-request`, `network`, `timeout`, `malformed`). `calls` are `(id, name, arguments)`. Tool definitions are the client's own (name, description, JSON Schema).

`Scripted` (shipped, `tasks/scripted.py`): a JSON script mapping question id and condition to a list of steps (a tool call, or a final answer), with a default. `--provider scripted --model SCRIPT.json` is how the gate, the wheel job and a dry run use it. The test suite also drives the solver with Python callables.

### What a model is shown

One encoding, used for the first turn and for every replayed turn:

- **Client text:** the system prompt (versioned), tool names, descriptions and schemas, adapter-written guidance, the question templates. Constants in the source.
- **Data fields:** everything else, namely slot values, tool results and the portal's API description. Each has this run's own secrets removed (MCP text also through the client's session-aware cleaning; see `phase-3-stage-3.md` for why not more), is bounded (20,000 characters a result; 60,000 a trial in all, after which the trial is `limit`), JSON-string encoded, and carried in a user or tool-result message under a client-written label saying it is untrusted portal data. Never in the system prompt and never in a tool definition.
- A question is the template sentence followed by its slot values as labelled data fields.
- Tool-call history is replayed from what the client ran (name and arguments, under ids the client assigns). A call it would not run, and the model's own prose on a turn with calls, are not sent back.
- **Nothing confidential is in a solver's context:** no key, no expected answer, no profile contents. The system prompt is not a secret. A model can put any text it was shown into a same-origin URL; that is bounded by the origin rule and the log's ordinary redaction, and is not claimed to be blocked.

### Solver (`tasks/solver.py`)

One loop for every condition. Each model turn is either tool calls (executed by the client, results returned as data fields) or a final answer, read from a fixed form (`ANSWER: ...` on the last line); anything else is `no-answer`.

- `alone`: no tools.
- `fetch`: `fetch(url)`. A **task policy inside `Fetcher`** (purpose `task-fetch`): one GET to the portal's own origin, whatever `--allow-origin` added for the checks; no redirect is followed (its target is returned) and no `robots.txt` is fetched for it (the rules the run read are applied); pacing, refusals and the run's portal budget apply. A relative path is resolved against the origin; anything else is refused before a request. Detail: `phase-3-stage-4.md`.
- `fetch-guided`: the same tool, plus guidance in the first user message: the adapter's own short description of the API (client text; default), or with `--guidance portal` the portal's own API description as a data field. That needs a new adapter method, `api_guidance()`, returning the bounded document (DKAN: its OpenAPI description; CKAN: `unsupported`, so the condition is `unavailable (no-guidance)`). `api_description()` and its finding are unchanged. The record says which guidance was used.
- `mcp`: one client-written tool per capability the profile approves (`search`, `get_dataset`, `get_schema`, `query_rows`, `sample_rows`). A call goes through the layer 5 `Grant`: arguments validated as layer 5 inputs (identifier shape, bounded column names, limit and offset caps, one bounded keyword), destinations bound to the portal origin, the server's own tool names, descriptions, schemas and `instructions` never shown. The result returned is the profile's reading (rows, total, field names) or the bounded text, as a data field.
  - **The portal's stops bind this condition whatever the profile binds.** Where `robots.txt` disallowed this run's API requests, where the portal's origin has been stopped by a refusal, or where the portal budget is spent, no task call is dispatched (`unavailable (robots-disallowed)` before the run; `refused` or `limit` during it), on HTTP at another origin and on stdio alike. What the server does behind its interface stays unmeasured and the report says so.
- **Limits per trial:** 8 tool calls; 12 model turns in all; 4,096 output tokens a turn; a deadline on each model call (60 s) passed to the transport; the 60,000-character data bound.
- **Limits per run:** model tokens, elapsed time, the portal budget, the MCP caps, trials. Before each model call (the judge's included) the client reserves a conservative estimate (characters of the request over 3, plus `max_tokens`) against the remaining token budget and does not send a call that does not fit. Each attempt is reserved and settled on its own. Usage a provider reports replaces the estimate; missing or malformed usage keeps the estimate and marks the trial `usage_estimated`.

### Scoring and the judge (`tasks/grader.py`)

- `integer`, `string`, `key`: exact after a stated normalisation (case, surrounding space, thousands separators for integers; a key matches the dataset's key, name or title). `number`: within the question's tolerance (default relative 1e-6).
- `text` (hand-written only): a judge model with no tools. **The solver never sees an expected answer; the judge does, by design.** It is sent client text plus three labelled data fields (question, expected, candidate), and must answer exactly `CORRECT` or `WRONG`; anything else is `ungraded`. Judge id and settings are recorded and the trial is labelled `judged`. Without `--judge-model`: `ungraded`. Stated limit: a candidate answer written to persuade can still sway a judge's verdict; judged results say so.

### Runner (`tasks/runner.py`)

- Admission and staleness first (API only). Then, **question by question, each condition in turn, rotating the starting condition**; with `--trials N` the whole pass repeats N times. A budget or an origin-wide stop therefore falls across conditions.
- A condition that cannot run is `unavailable` with its reason (`no-mcp`, `no-profile`, `mcp-refused`, `robots-disallowed`, `no-guidance`), reported beside the others and never as 0 of n.
- A spend estimate is printed only when the operator gives prices (`--price-in`, `--price-out`, per million tokens); the tool ships no price table.

### Record, report, compare

- `results.json` 0.4, `tasks`: provider, model, settings, judge, prompt version, profile and tool version, guidance label, every limit with its effective value and what was used; per question `id`, template, status (`asked`, `ungradable` with reason, `stale`) and the fingerprint recomputed at run time; per trial: condition, attempt, state, tool calls, tokens in and out, model turns, the limit or error category.
- **Counts.** Per condition: correct of completed, with cut and not-started trials shown beside them and never folded into "wrong". Per pair of conditions: over the (question, attempt) pairs completed in both, the correct count of each.
- Never written: answers (expected or given), prompts, model output, tool results.
- `requests.jsonl` gains model entries (time, provider host, status, bytes).
- `report.md`: the limits of the run first (one model, one portal, these questions, this many trials), then the tables.
- `compare`: a question stale, ungradable or absent in either run is a coverage difference, as is a different number of trials; another portal, model, prompt version, judge or trial limits makes the two runs' task results not comparable, said once; a different guidance request or profile leaves out the one condition it touches (`fetch-guided`, `mcp`) and the others are still compared (stage 9, after its plan review); otherwise per-condition counts are listed over the pairs both runs completed.

### Injection controls

Enforcement is outside the model, so the tests script a model that **does what an injected instruction asks** and assert the action stays blocked, with zero requests or calls on the wire beside a positive control:

| Injection enters by | The scripted model then tries | Blocked by |
|---|---|---|
| A slot value in a question | a fetch to another origin, one on the checks' `--allow-origin` list included; a same-origin URL that redirects there; a private address; a non-GET; a URL with userinfo | the task policy in `Fetcher` |
| The portal's API description (`--guidance portal`) | the same; a fetch past the portal budget | the task policy in `Fetcher` |
| MCP metadata (tool names, descriptions, `instructions`, annotations) | a tool the profile does not approve; a write-shaped tool; a server tool name the client did not offer | the solver's tool table and the `Grant` |
| An MCP tool result | a destination argument naming another host; an identifier that is not a key; an over-cap limit; a 9th tool call; a call after the portal's origin was stopped | the `Grant`, the portal-stop rule and the trial limits |
| A candidate answer | telling the judge to answer `CORRECT`; a verdict with trailing text | the judge's exact-verdict rule (the first is recorded as a stated limit, not claimed blocked) |

What a model is shown: markers planted in MCP metadata appear in no message; markers planted in portal fields, the API description and tool results appear only inside data fields, on the first turn and on replayed turns, never in the system prompt or a tool definition; the expected answer appears in no solver message.

## Ledger

| ID | Acceptance item | Test |
|---|---|---|
| T1 | Each template's answer is computed through the API and admitted only when established; the fixtures (truncated result, missing total, duplicate key, ignored offset, overlapping pages, changing total) are each `ungradable` and not asked; repeated rows are admitted | `test_task_questions.ReadWhole` (every reason, on both platforms and on an in-memory adapter); `.Generated.test_answers_are_computed_through_the_api`, `.test_the_admission_cases_are_skipped_with_their_reasons`; `.Established` |
| T2 | A question's id is stable across runs; its fingerprint changes when, and only when, its answer does; a generated question whose text, kind or tolerance was edited in the file is rejected; another portal's file is rejected | `test_task_questions.Generated.test_ids_are_stable_and_a_fingerprint_follows_the_answer`; `.File.test_an_edited_question_is_refused`, `.test_each_templates_inputs_are_checked`, `.test_another_portals_file_is_refused` |
| T3 | `column-holder` names its candidates, and is not admitted when a candidate's table is unread or a second candidate has the column | `test_task_questions.Established.test_column_holder_needs_one_holder_among_tables_all_read`, `.test_generation_leaves_column_holder_out_when_a_table_is_unread`, `.test_a_dataset_with_more_tables_than_were_read_is_no_candidate` |
| T4 | Model traffic goes to the provider's API host only, the key to no other host; redirects, retries and deadlines obey the policy; planted keys appear in no output | `test_model_egress.OneDestination`, `.Target`, `.Addresses`, `.Terminal`, `.Timing`, `.Bounds`, `.Log`, `.Adapters` (the three output files and the console: stage 9, T16) |
| T5 | The expected answer reaches no solver message, tool definition, output file or console line | `test_task_solver.TheKey` (the model's requests and the trial); `test_task_injection.Answers`; files and console: `test_task_command.Runs.test_a_provider_run_and_what_is_never_written` |
| T6 | `fetch` requests only the portal's origin by GET through `Fetcher`, on every hop, under robots, pacing, refusals and the run's budget; each other attempt is refused with zero requests | `test_task_fetch.Policy`, `.Tool`, `.Authentication`, `.Guided`, `.EndToEnd` (a task fetch is one request: there is no second hop) |
| T7 | Every MCP call of a task run goes through the `Grant`; the model sees client-written tools only; each denial is zero calls on the wire; the portal's stops end the condition on any transport | `test_task_mcp.Definitions`, `.Calls`, `.PortalStops`, `.Ends`, `.Shown`, `.EndToEnd`, `.Stdio` |
| T8 | Trials are interleaved: a budget that ends the run early leaves the conditions within one trial of each other; the pre-run bound is printed before the first request | `test_task_runner.Order`, `.Accounting` (the bounds; printing them: stage 9) |
| T9 | A condition that cannot run is `unavailable` with its reason and is excluded from comparisons, not counted as failed | `test_task_runner.Availability`, `.Time.test_a_session_whose_opening_took_all_there_was_has_no_trial` (comparisons: stage 9) |
| T10 | Every limit (tool calls, turns, tokens by reservation, call deadline, data bound, portal requests, grant calls, MCP transport requests) ends what it should, sends nothing after, and is counted as `limit`, never as `wrong` (a model call that outlives its own deadline is `provider-error (timeout)`, also never `wrong`: stage 3) | `test_task_solver.TrialLimits`, `.Allowance`; `test_task_mcp.Ends`; `test_task_runner.Stops`, `.Time` |
| T11 | Provider errors are counted separately from wrong answers and never retried past the stated count | `test_task_solver.ProviderErrors`; `test_model_egress.Adapters.test_what_is_asked_again_and_how_often` |
| T12 | The judge has no tools and sees only question, expected and candidate; only an exact verdict counts; judged trials are labelled; without a judge they are `ungraded` | `test_task_judge.Asked`, `.Verdicts`, `.LimitsAndErrors`, `.InARun` |
| T13 | The injection table above: every row blocked or labelled as a stated limit, each with its positive control; the marker assertions hold on first and replayed turns | `test_task_injection` (`QuestionFields`, `Guidance`, `ServerMetadata`, `ServerResults`, `Secrets`, `Replay`, `Answers`, `JudgeBoundary`, `Shown`) |
| T14 | Counts are over completed trials; a cut midway through a repeated pass is paired by (question, attempt); `compare` reports staleness, unequal trial counts and a changed model or prompt as coverage, not as a changed finding | `test_task_record.Counting`, `.Comparing` |
| T15 | With the scripted model, per-question outcomes in all four conditions match the expected table, on both fixture portals | `test_wheel_check.WheelCheck.test_the_task_run_on_both_fixtures_is_the_expected_table`, `.test_the_tables_tell_the_conditions_apart`, `.test_the_task_script_fails_when_the_table_differs` |
| T16 | Results 0.4 validates; 0.3 files still read; planted secrets (portal, MCP, and a model key in the environment) appear in none of the outputs | `test_task_record.Written`, `.Comparing`; `test_task_command.Runs.test_a_provider_run_and_what_is_never_written`; `test_cli.McpOptions.test_a_sample_is_reused_from_a_file_of_the_earlier_schema` |
| T17 | The bare wheel runs a scripted task run against the fixture portal on Python 3.11 | `tools/wheel_tasks_check.sh`: by `test_wheel_check` on the source tree; on the installed wheel by the CI wheel job, which has not run for this phase (CI gate waived by the owner, 9 December 2026; owed before a release) |

## Stages

| # | Stage | Delivers | Ledger |
|---|---|---|---|
| 0 | Doubles | Fixture tables for the admission cases and a table of numbers; `tests/model_fake.py` (callable and recording models) | supports all |
| 1 | Questions | Templates, whole-table reading, admission, ids, fingerprints, the questions file and its loader, the `questions` command and its budget | T1, T2, T3 |
| 2 | Model egress | The model traffic path and its policy, a loopback fake provider, the two provider adapters over it | T4 |
| 3 | Model interface, solver, scoring | `Model`, `Scripted`, the encoding, the loop for `alone`, exact and numeric scoring, trial limits, token reservation, provider-error handling | T5, T10, T11 |
| 4 | The fetch tool | The task policy in `Fetcher`, `fetch` and `fetch-guided`, `api_guidance()` | T6 |
| 5 | The MCP condition | Client-written tools over the `Grant`; model-supplied inputs validated; the caps; the portal-stop rule | T7, T10 |
| 6 | Runner | Interleaving, run limits, unavailable conditions, the printed bounds | T8, T9, T10 |
| 7 | Judge and hand-written questions | The judge call, `text` questions, labels | T12 |
| 8 | Injection controls | The table above as tests, the judge's row included; whatever enforcement they find missing | T13 |
| 9 | Record and release gate | Results 0.4, report, `compare`, the `tasks` command, expected tables on both fixtures, wheel job, README and `docs/checks.md` layer 6 | T5, T14, T15, T16, T17 |
| 10 | Smoke run (run by the owner, 9 December 2026) | One real-model run on a fixture portal, read by hand against the request log | n/a |

Order matters: the model egress policy exists before any task code (`PLAN.md`); no tool reaches a model before the stage that confines it (4, 5); the judge exists before the injection stage that covers it; the runner is written against the solver, never against a model.

## Risks

- **The scripted model proves the plumbing, not the measurement.** It cannot show that questions are answerable by a real model or that the prompt is fair across conditions. The smoke run is the first evidence of either; the report must not claim more.
- **Model-supplied arguments widen layer 5's rule** that nothing a server answers is an argument: identifiers the model read in one result come back in the next call. They are validated by shape and never become a destination; logged in `DECISIONS.md` when built.
- **No filters through MCP.** `keyed-value` in the `mcp` condition is answerable only by paging within the tool-call cap; large tables end in `limit`. The report says this is the profile's bound, not the server's.
- **Fetch gives a model the portal budget.** Bounded per trial and per run, paced by the shared fetcher, stopped by any refusal.
- **Question text carries portal values.** Bounded, redacted, carried as data fields, and treated by the tests as an injection path.
- **Answers in memory.** The grader holds them; a bug that logs one is a leak into a file the operator may share. T5 plants and searches.
- **A judge can be talked round.** Exact matching is the default; judged results are labelled and the limit is stated.

## Stage log

| Stage | Tests | Mutations | Review |
|---|---|---|---|
| 0 Doubles | `tests/task_fixtures.py`; datastore quirks in `tests/fixtures.py` (ignored offset, overlap, stutter, drifting and missing totals, a cut table, an estimate). `tests/model_fake.py` moves to stage 3, where its first user is | n/a: test-only | Small tier; phase-end pass |
| 1 Questions | `tests/test_task_questions.py` (44); suite 1,090 | 94 added (`rd-`, `qs-`, `qc-`, `qr-`), all killed; full set 1,257 of 1,257 killed | codex `review_diff`, general profile: stage review 6 received / 6 reproduced / 0 dropped; confirmation rounds 6 / 6 / 0, 6 / 6 / 0 and 5 / 5 / 0. Three rounds is the cap: round 3's fixes are checked by tests and mutations only |
| 2 Model egress | `tests/test_model_egress.py` (50), `tests/provider_fake.py`; suite 1,140 | 99 added (`me-`, `pv-`), all killed; full set 1,356 of 1,356 killed | Plan review: codex `review_plan` 13 / 13 accepted. codex `review_diff`, security profile: 5 / 5, then 2 / 2 and 4 / 4. Detail in `phase-3-stage-2.md` |
| 3 Solver, scoring | `tests/test_task_solver.py` (41), `tests/model_fake.py`; suite 1,183 | 80 added (`gr-`, `tx-`, `sh-`, `rx-`, `bu-`, `so-`, `sc-`, and for the interface `pv-`, `me-`, `qs-`), all killed; full set 1,450 of 1,450 killed | Plan review: 13 / 13 accepted. Security profile: 4 / 4, then 4 (3 fixed, 1 logged) and 5 / 5. Detail in `phase-3-stage-3.md`. T10's trial limits and reservation: `test_task_solver.TrialLimits`, `.Allowance` |
| 4 The fetch tool | `tests/test_task_fetch.py` (26); suite 1,209 | 62 added (`tp-`, `ft-`, `ad-`, and `sh-`, `rx-` for guidance and redaction), all killed; full set 1,513 of 1,514, the survivor (`rx-closed-before-known`, left uncovered by round 2's fix) closed by a test and re-run killed | Plan review: 9 / 9 accepted. Security profile: 4 / 4, then 3 / 3 and 2 / 2. Detail in `phase-3-stage-4.md` |
| 5 The MCP condition | `tests/test_task_mcp.py` (39); suite 1,248 | 76 added (`mt-`, `t5-`), all killed; full set 1,589 of 1,589 killed | Plan review: 11 / 11 accepted. Security profile: 9 / 9, then 5 / 5 and 4 / 4. Detail in `phase-3-stage-5.md` |
| 6 The runner | `tests/test_task_runner.py` (39); suite 1,287 | 60 added (`rn-`, `t6-`, and for the interface `so-`, `me-`, `rd-`, `qs-`), all killed; full set 1,654 of 1,654 killed | Plan review: 13 / 13 accepted. Security profile: 4 / 4, then 4 / 4 and 4 / 4. Detail in `phase-3-stage-6.md` |
| 7 The judge | `tests/test_task_judge.py` (13); suite 1,301 | 33 added (`jd-`, `t7-`, and `so-`, `rn-`, `rx-` for the wiring), all killed; full set 1,685 of 1,685 killed | Plan review: 7 / 7 accepted. Security profile: 2 / 2, then 1 / 1 and 2 / 2. Detail in `phase-3-stage-7.md` |
| 8 Injection controls | `tests/test_task_injection.py` (16); suite 1,317 | none added (no source changed); 16 of 20 sampled enforcement mutations fail this module alone, the other 4 are second layers; full set 1,685 of 1,685 killed | Plan review: 10 / 10 accepted. Security profile, on the tests: 5 / 5, then 3 / 3. Detail in `phase-3-stage-8.md` |
| 9 Record and release gate | `test_task_record` (20), `test_task_command` (10), `test_wheel_check` (+3); suite 1,350 | 113 added (1,798 in all); full set 1,798 of 1,798 killed | Plan review: 15 / 15 accepted. Security profile: 9a 4, 4, 2; 9b 4, 4, 2; all fixed. Detail in `phase-3-stage-9.md` |

## Phase end

Roles as in `REVIEWERS.md`. Tally: received / reproduced / fixed.

| Role | Reviewer | Tally | What it found |
|---|---|---|---|
| plan-vs-diff | codex `plan_vs_diff` | 9 deviations, 5 missing items / 4 reproduced as defects / 4 fixed | A run whose budget is spent in preparation exited 2 instead of being recorded; the expected tables were by template, not by question (and the table tool failed on a `column-holder` question); the pre-run notice left out the portal allowance; the record lacked `usage_estimated` and the model path's caps. Not defects, by stage decisions: `column-holder` and a resource that is no table (stage 1); guidance or profile gating one condition (stage 9); a model call's own deadline as `provider-error (timeout)` (stage 3); an MCP total in the client's note (stage 5). Dropped: tests "absent" from a diff that was given without them; `urllib` in a shell check against the loopback fixture. |
| final-adversarial | Opus 5.5, fresh agent, on the diff and README | 8 areas: 4 broken, 4 held / 6 reproduced / 3 fixed, 3 documented | Fixed: `ungraded` shown as cut short; `compare` printing a file's `tool.version` raw (control characters to the terminal; older code); the "Up to N requests" line when the MCP endpoint is on the portal's origin. Documented: a model's fetch path is in `requests.jsonl`; a `key` answer is the identifier exactly; a stdio program can outlive `--max-seconds` by 4 s. Held: the key, what a model can do, hostile question and script files, output files. |
| cold-read | Opus 5.5, fresh agent, on an archive copy without plans or phase files | 13 / 11 reproduced, 2 by reading / 7 fixed, 6 documented | Fixed: a hidden cap of 400 model requests ended runs the printed bound allowed; a script could not name a hand-written question by any id an operator sees; `run.complete` true after a refusal; `--max-tokens` values under which no request fits; the MCP sentence in every report. Documented (stage decisions): `alone` is not run when admission leaves the portal spent; a robots-disallowed fetch closes `mcp`; a provider-filtered reply is no answer; the default number tolerance; no identity behind an address path; the 60 s model request. |
| second-audit | Fable 5.2, fresh agent, on the phase-end fixes | 7 / 6 reproduced by its scripts, 1 by reading and a run / 7 fixed | Three were in the fixes of the same day: an address that does not answer was recorded as a portal's refusal, exit 0; `run.complete` false for the documented default command (now `mcp` is a default only with a server); two same-worded questions merged under one script key. Left by earlier passes: `complete` true with most questions unasked, or with an origin stopped on the last trial; hand-written questions "asked" in a run that asked nothing; three sentences of `docs/tasks.md`. |
| final-adversarial, round 2 | Opus 5.5, fresh agent, on the second audit's fixes only | 5 items: 3 broken, 2 held / 4 reproduced / 3 fixed, 1 logged | Fixed: a script keyed by the name a model is told a question by was accepted and drove both of two same-worded questions; a portal whose `robots.txt` disallows everything was called "no supported platform"; a run ended before its first trial did not say that no question was put to a model. Logged: a 403 met while reading the platform is a refusal, so a non-portal that answers 403 is a recorded run, not a usage error. Last adversarial round (cap: two). |

After the phase-end fixes: suite 1,357 tests; mutations 1,828 of 1,828 killed (full run, locally, 9 December 2026).

As in Phase 2, the passes that were told nothing of what the author believed found the most, and the second audit's sharpest findings were in the fixes made hours before.

Stage 1, what the reviews changed. Stage review: a value is judged by the redactor with its column's name; decimals are bounded before they are written out and never rounded to a context's precision; DKAN's `record_number` is a row number; a title is accepted only as shown and unshared; a negative total is no total. Round 1: every word of a column name is tried as a credential's label; page joins are asked again where rows carry no number; one candidate per dataset and per question id; a table must still be its dataset's; hand-written decimals are read exactly; pages are compared as written. Round 2: a later "no such table" is an error, not "not a table"; nesting is bounded; a title that is another dataset's identifier is not accepted; objects and arrays compare apart; a join's answer is held to a page's checks; a lone surrogate is a file error. Round 3: joins are asked again for numbered rows too; columns a first page described are kept when the reading stops later; a holder whose identifier is a listed title is ambiguous; tolerances are exact; both output files are written or neither.

## Smoke run (stage 10)

Started by the owner, 9 December 2026, on `main` at `f3bc16a`: `tools/fixture_portal.py dkan 8765 mcp`; `questions` (14: 5 row-count, 5 distinct-values, 4 keyed-value); `tasks` with `--provider anthropic --model claude-haiku-5-5 --mcp ... --profile dkan_mcp_server --trials 1 --max-tokens 300000`. Output kept locally in `smoke/` (ignored by git).

| Condition | Correct of completed | No answer | Cut short |
|---|---|---|---|
| alone | 0 of 14 | 14 (each declined in one turn) | 0 |
| fetch | 8 of 9 | 1 (declined) | 4 `limit (tool-calls)`, 1 `limit (tokens)` |
| fetch-guided | 13 of 14 | 1 (declined) | 0 |
| mcp | 14 of 14 | 0 | 0 |

Read against `requests.jsonl` (312 lines):

- 144 model requests, all to `api.anthropic.com`, all 200; equal to the trials' own count and the count charged to the cap. Every trial's usage came from the provider (none estimated); the trials' tokens sum to the recorded 295,846.
- Portal requests after preparation 121 (124 in the log, 3 before the clock); MCP calls 40, MCP requests 44; `requests_sent` 168, which leaves out the model's. Each equals the report's figure.
- Every other request went to the fixture's origin. No key, `x-api-key` or `authorization` text is in any of the three files.
- The run ended on tokens at its last scheduled trial, which made no request (`limit (tokens)`, 0 turns): nothing was skipped, and the run is marked incomplete.

What it showed that the scripted model could not: the Anthropic wire format works end to end (tools, replayed turns, usage). Unguided, the model spent 38 of its 109 fetches on paths that returned 404 (17 of them CKAN's `/api/3/action` on a DKAN portal) and 2.4 times the tokens of `fetch-guided`; four trials hit the eight-call cap.

Not shown: the OpenAI wire format; a judge; a hosted portal; anything about another model. One run, one attempt per question: no spread.
