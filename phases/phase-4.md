# Phase 4: validation

Tier: Full for the request log's trial marker and the task run's MCP caps (stage 1: the fetcher, and what a run may send to a server); Medium for `compare` and reporting (stages 2, 3); Small for the fixture states and docs (stages 0, 4). Driver: claude-fable-5-2 (the owner's session; `REVIEWERS.md` names Opus 5.5 for this work, and the session does not switch). Branch: `phase-4`. Source: `PLAN.md` revision 8, the Phase 4 row, "Why" (third point), "Layers" 6 (order, record, reporting), "Output" (`compare`).

Status: **done.** Stages 0 to 4 merged on 9 December 2026; the prediction, six real-model runs made by the owner and the write-up (`docs/validation-fixture.md`) followed on `phase-4-runs`. The public case study stays parked. The owner approved both arms and the new check on 9 December 2026 (`PLAN.md` revision 9). Plan review: codex `review_plan`, 12 received (1 blocker, 6 major, 5 minor), all accepted and folded in. Four were checked by a read at the cited lines (DKAN detection needs `/api/1`, `adapters/dkan.py:59`; the portal cap of 1,000, `tasks/commands.py:120`; a scripted model does not react to results, `tasks/scripted.py:83`; `tasks.limits` is closed and `tasks.bounds` open in schema 0.4). The blocker changed the controlled change itself: see "The controlled change".

## Goal and scope fence

`PLAN.md`'s claim for this tool is that it measures agent success directly and reports the other layers as findings. Phase 4 tests the link between the two, once, under control: **when a portal changes in a way a check reports, does the task test's outcome move, and by more than it moved between two runs of the unchanged portal?**

Delivered:

1. A fixture portal in states that each differ from the baseline in one published thing and in no data.
2. `compare` for two task runs reports the difference per condition with its spread, and can be held to the pairs that other runs also completed.
3. The request log says which condition a model's request belonged to, so "did the model ever read the thing that changed" has an answer.
4. A written protocol (`docs/validation.md`) an operator can follow on a portal they control.
5. One real-model experiment on the fixture, run by the owner, with the prediction and every setting written down first, and the result written up whatever it is.

The release gate is, as before, a model that needs no provider.

Out of scope: a significance test or any single number for "the effect"; a claim about any other model, portal or change; a real DKAN or CKAN install; the public case study (parked); changes to how a trial is run, prompted or scored (`prompt_version` stays 1).

## For the owner

1. ~~**Which change is tested.**~~ Settled by the owner on 9 December 2026: both arms, and the new check (`access.api-link`). As put to the owner: the smoke run's log decides a lot here. Without guidance the model asked for the home page 13 times and for `/llms.txt` and `/api/1` never; the fixture's home page is an empty JavaScript shell, as a decoupled DKAN front end is. Two arms are proposed:
   - **Arm A, `llms`: `/llms.txt` appears.** An existing check (`access.llms-txt`) reports it. Nothing else is needed. On the smoke run's evidence it will probably show no movement: that is a real result about a contested convention, and a cheap one.
   - **Arm B, `home`: the home page's HTML names the API description** (a plain link, and a `service-desc` link relation, RFC 8631). It is on the path the model actually took. **No check reports it today.** Testing it as "a change a check reports" means a new layer 1 check, which is a change to `PLAN.md`'s check list and so yours to approve.
   - Recommended: both arms, sharing one baseline. Without a yes to the new check, arm A alone.
2. **The real-model runs** (stage 6). They spend money. The smoke run used about 5,300 tokens a trial. Recommended: 14 questions, 4 conditions, 4 attempts (224 trials, about 1.2 million tokens a run). Four runs (baseline, arm A, arm B, baseline again): about 4.7 million tokens expected, 10 million at the caps. Arm A alone: three runs, about 3.6 million. `--price-in` and `--price-out` print the figure before anything is sent.
3. **Which model.** Recommended: the smoke run's (`claude-haiku-5-5`). One model only; a second is a second experiment.
4. **The public case study** (`PLAN.md`: "written up as a case study, not as proof"). Parked: it needs a portal of the owner's choosing that can be changed, requests to a host that is not a fixture, and a public write-up that names it.

Stages 0 to 4 do not wait for answers 2 to 4.

## Design

### The controlled change

The first draft removed the OpenAPI document at `/api/1`. That cannot be done: the DKAN adapter detects the platform from that document, forced or not, so a portal without it gets no questions and no task run. `api.description` therefore cannot be the thing that changes. `/api/1` is served in every state.

| State | `/llms.txt` | Home page HTML | Check that changes |
|---|---|---|---|
| `bare` (baseline) | 404 | the JavaScript shell | n/a |
| `llms` (arm A) | a text file that names the API description and the two query paths | as `bare` | `access.llms-txt`: `fail` to `pass` |
| `home` (arm B) | 404 | the shell, plus a link to `/api/1` and `<link rel="service-desc">` | `access.api-link` (new in this phase): `fail` to `pass` |

- Today's fixture serves a one-line `llms.txt`. The `llms` state's file is written out in stage 0 and is the whole treatment: what a model can gain from it is what it says.
- No data changes in any state, so every question keeps its id and fingerprint.
- **The claim is about the bundle that changed, named exactly.** Arm A's result is about this `llms.txt` on this fixture, not about `llms.txt` files.
- The CKAN fixture is not used.

### What is run

The same `tasks` command four times, in this order: `bare`, `llms`, `home`, `bare`. The two baselines bracket the arms, so a drift over the session shows as a baseline difference and is not all in the last run. Same questions file, model, attempts, limits, port (the same origin), profile and tool version. All four conditions, `fetch-guided` on `--guidance adapter`.

| Condition | What the change can reach | Role |
|---|---|---|
| `fetch` | the model may find what changed for itself | **under test** |
| `fetch-guided` | little: the model is already told the API | reference near the top |
| `alone` | nothing: no tool | reference at the bottom |
| `mcp` | nothing through its own tools | reference at the top |

**What the references can and cannot show.** In the smoke run `alone` was 0 of 14 and `mcp` 14 of 14: each can move one way only. They show a run that broke; they do not show that two runs were alike. And `mcp` shares state with the fetch conditions (the portal budget, a refusal, the `robots.txt` latch): a change in what `fetch` asks for can close `mcp`. So:

- the settings below are chosen so no shared cap can be reached;
- a run in which any condition closed, any trial was skipped, or the portal's origin stopped is **reported as inconclusive for the conditions it touched**, with the event named. Settings are not changed after a run has been looked at.

### Reading the result

- **The anchor is the first `bare` run.** Each arm is compared with it.
- **`bare` against `bare` is one observed repeat difference,** not a noise floor: one draw of how far two identical runs can differ. An arm's difference being larger than it is described as that, and no more.
- **All four runs are read over the same pairs:** the question-and-attempt pairs completed in every run, per condition. Pairs left out are counted and shown by what left them out (cut short by reason, skipped).
- **Exposure is reported beside the outcome.** From the request log's trial marker: in how many `fetch` trials the model asked for `/llms.txt` (arm A) or the home page and then `/api/1` (arm B). An arm in which the model never read what changed measured availability, not usefulness, and the write-up says so.

### The prediction, written before the runs (stage 5)

Committed to this file before stage 6 and not edited after: the exact command line and every setting; which condition is expected to move in each arm and which way; exposure expected; the sentence that will be used for "no difference seen" (the arm's `fetch` difference from the anchor is no larger than the repeat difference, or questions that moved up do not outnumber those that moved down); the events that make a condition inconclusive; and that either outcome is written up the same way.

### Settings fixed for the runs

Chosen so that no shared cap can be reached even if every trial uses every tool call (8 a trial).

| Setting | Value | Why |
|---|---|---|
| `--trials` | 4 | two fetch conditions x 14 questions x 4 attempts x 8 calls = 896 portal requests at most; preparation and admission took 15 in the smoke run; the command's ceiling is 1,000 |
| `--max-requests` | 1000 | above |
| `--mcp-max-calls` | 448 | 14 x 4 x 8 |
| `--mcp-max-requests` | 480 | calls, plus session setup and teardown |
| `--max-tokens` | 2,500,000 | about twice what is expected; a run that ends on it is inconclusive for what it skipped |
| `--interval`, `--max-seconds` | written into the prediction | the same in every run |

Five attempts cannot be guaranteed under the portal ceiling, so four.

### `compare` for two task runs: what is added

Today: per condition, pairs completed in both, and correct in each. No comparability rule is loosened.

| Addition | What it is |
|---|---|
| Per attempt | For each attempt both runs made (read from the trial records, attempts 1 to 10 only): correct of the pairs both completed, in each run, each with its own denominator |
| Questions that moved | Over questions with a pair completed in both: correct more often in the second run, less often, the same |
| `--common-with FILE` (repeatable) | Counts only the pairs also completed in each named run. The same comparability rules apply to every named file; one that fails them is a usage error. This is how four runs are read over one set of pairs |
| What left the comparison | Per run and condition, over **all** recorded trials, not the common pairs: cut short by reason, skipped by reason, the condition's closing reason |
| Work done | Per run and condition, over all recorded trials: tokens (marked where any trial's usage was estimated), tool calls **attempted** (a call refused before any request is counted, and the label says so), model requests |

- **Counts only.** No percentage, mean, interval or test statistic.
- **Attempts are not draws from a population of questions.** The same questions are asked each time; the spread is over a model's sampling. The report says so.
- A run with one attempt has no per-attempt spread: the line says so.
- **Results files are untrusted input.** Every label the new lines print is one of a fixed list or is cleaned as `tool.version` is; a reason that is not a known word is shown as `other`. Nothing iterates up to a number a file declares.

### The request log's trial marker (stage 1)

Every request made during a trial (a model's fetch, an MCP tool call, the model request itself) gains two client-written fields in the log: `condition` (one of the four words) and `trial` (the trial's ordinal in the run). Nothing a model, portal or server wrote. Requests outside a trial (preparation, admission, guidance, session setup) carry neither. If the log's lines are held to a schema, it is versioned with this.

Exposure is then counted by the tool, for fixed paths it names itself (`/llms.txt`, `/`, `/api/1`): `compare` does not read request logs; a small reader does (`opendata_agent_check.tasks.exposure`, run as `tools/exposure.py`), and the protocol uses it. Its logic is in the package because the mutation run copies `src` and `tests` only: a test that imports from `tools/` fails there for every mutation, which is a kill that proves nothing.

### MCP caps as options (stage 1)

`--mcp-max-calls` (1 to 1,000; default 120) and `--mcp-max-requests` (1 to 1,200; default 160). The transport's connection and inbound-message caps stay derived from the request cap as today (two and four times it); the bounds line says so. Recorded in `tasks.bounds`, which already holds the effective MCP bounds and is open in schema 0.4: **no schema change.** `compare` reads them from there; a difference is a coverage line, as a difference in attempts is, and the `mcp` row is still shown.

### The fixture's states

`fixtures.dkan_routes(base, state=...)`, where no state is the fixture as it was (a one-line `llms.txt`); `tools/fixture_portal.py dkan PORT [mcp] [bare|llms|home]`. Stage 0 shows, by running `check` and `questions` on each state: the findings differ from `bare` in the one named check only; the platform is detected in every state; the questions' ids and fingerprints are identical.

### The protocol (`docs/validation.md`)

For an operator with a portal they can change: pick one change a check reports; freeze the questions file; fix every setting so no shared cap can be reached; baseline, change, baseline; `compare --common-with`; exposure; read the arm against the repeat difference and name anything inconclusive. And what it does not show. One page, cross-referenced from `docs/tasks.md` and the README.

## Ledger

| # | Claim | Test |
|---|---|---|
| V1 | Each state differs from `bare` in one finding and no data | `check` on each state against expected tables; `questions` gives the same ids and fingerprints on all; the platform is detected on all |
| V2 | Per-attempt counts are over pairs both runs completed, each with its denominator | Two runs of three attempts with a pair completed in one only, a stale question and a cut trial |
| V3 | Questions that moved | A callable test model that is right on a question only where a fetch of `/llms.txt` answered 200: `bare` against `llms` shows it moved up; `bare` against `bare` shows none |
| V4a | Within-run spread is shown | A test model whose answer depends on the attempt: the per-attempt counts differ and the totals are equal |
| V4b | A between-run difference on an unchanged portal is shown | Two runs on `bare` with test models that share an identity and differ in one answer: the repeat difference is not zero |
| V5 | Comparability is unchanged | Every existing "not comparable" and coverage case gives its line; different MCP caps give a coverage line and the `mcp` row |
| V6 | `--common-with` | A pair completed in A and B and cut in C is in no count; C failing a comparability rule is a usage error; the case the review found (the two deltas counting different trials) gives equal pair sets |
| V7 | What left the comparison, and work done | A condition that closed between trials (losses in `skipped`), a cut trial with tokens spent, a refused tool call, an estimated usage: each under its label, over all trials |
| V8 | The MCP caps | Defaults unchanged; out of range is a usage error with nothing requested; the call cap and the request cap each close `mcp` on their own, setup counted, and nothing is sent after; connections and messages scale as stated; `tasks.bounds` holds the values |
| V9 | The trial marker | Every `task-fetch` and `mcp:tools/call` line of a trial has its condition and ordinal; no line outside a trial has either; `tools/exposure.py` counts a fixed path per condition on a run with both fetch conditions |
| V10 | The protocol's commands work as written | `tools/validation_check.sh`: the fixture states, one fixed scripted model (it cannot react: it shows the commands and the printed lines, not an effect), the runs, the compares, against an expected file. Run by a test on the source tree, as `test_wheel_check` does; also in the wheel job |
| V11 | Untrusted results | Control characters and secret-shaped text in a cut reason, a skip reason and a closing reason; an attempt number of a million: cleaned or `other`, and rendering stays bounded |
| V12 | A run with one attempt | The per-attempt line says there is none |

## Stages

| # | Stage | Delivers | Ledger |
|---|---|---|---|
| 0 | Fixture states | `state=` in the fixture and `tools/fixture_portal.py`; the `llms` file; expected tables. `access.api-link` (Medium): the home page's `Link` header and markup read for RFC 8631's relations, no extra request; its rows in the README and `docs/checks.md` | V1 |
| 1 | Trial marker and MCP caps | The two log fields; `tools/exposure.py`; the two options, bounds line, `tasks.bounds` | V8, V9 |
| 2 | Spread in `compare` | Per attempt, questions moved, `--common-with`, what left, work done; render lines | V2 to V7, V11, V12 |
| 3 | Protocol and gate | `docs/validation.md`, `tools/validation_check.sh` and its test, README and `docs/tasks.md` cross-references | V10 |
| 4 | Phase end | The roles in `REVIEWERS.md` (stage 1 is Full: a second audit); merge | n/a |
| 5 | Prediction | The "Prediction" section, with the exact commands and settings, committed | n/a |
| 6 | The runs (waits for the owner) | `bare`, `llms`, `home`, `bare` with a real model; compares; exposure; each read against its request log | n/a |
| 7 | Write-up | `docs/validation-fixture.md`: what was run, the repeat difference, each arm, exposure, what was inconclusive, the limits. `docs/checks.md`: the evidence line of each check tested gains this run, graded as what it is | n/a |

Order matters: the marker and the caps before the spread, since both are read by it; the prediction before the runs. **The code merges at stage 4 without waiting for the runs:** stages 5 to 7 are docs on a follow-up branch, as the smoke run's record was. The gate for stage 4 is the suite, the full mutation run and V10's test, all local.

## Risks

- **Nothing moves, because the model never reads what changed.** Likely for arm A. Exposure makes that visible; it is written up as availability without use.
- **Fourteen questions are few.** A difference of one or two questions is inside any plausible repeat difference. The design can show a large effect or fail to show one; it cannot rank small ones.
- **One repeat is one draw.** Two baselines do not give a distribution. More baselines cost a run each.
- **A fixture is not a portal.** The write-up says what transfers (the method) and what does not (the size of any effect).
- **Provider drift.** Four runs on one day; the model's name is recorded, its served version is not knowable. The bracketing baselines are the only guard.
- **A new check written to be tested** (arm B) is a check chosen because it might matter. The write-up says the check came from the smoke run's log, and its evidence grade is this one run.
- **The spread additions could be read as statistics.** They are counts beside counts; the report's wording is reviewed for any sentence that claims more.
- **`compare`'s rules are the phase's foundation.** V5 holds every existing case.

## Stage log

| Stage | Tests | Mutations | Review |
|---|---|---|---|
| 0 | 1,364 (+7: the link reader 4, the check 2, the fixture states 1) | 14 added, all killed; 252 affected by the change, none surviving | Medium: stage review with stage 1 |
| 1 | +4 (the mark 2, the caps 1, exposure in the mark's test); suite 1,369 | 36 added (`p4-`), 3 repointed; all killed | codex `review_diff`, security profile, over stages 0 and 1: 7 received (2 major, 5 minor) / 7 fixed. A target's fragment kept in evidence (reproduced with the redactor); a pipe under a run's file names; a condition that is not text; `rel` inside another parameter's quoted value; a link inside `template`; a page cut short; a run of this version whose models fetched nothing taken for an old one |
| 2 | +8 in `test_task_record` (spread and moved; per-attempt pairs; `--common-with`; what left and work done; MCP caps; labels), +1 command test | 42 added, 6 repointed; all killed after two gaps closed | codex `review_diff`, general: 6 received (1 major, 5 minor) / 6 fixed. A sentence that put a spread down to sampling where the attempts held different questions (now disclosed per condition, and the sentence claims nothing); a reason shaped like a word and like a key printed as written (now an allowlist of this tool's words); a question left out by `--common-with` given the wrong reason; `0 of 0` called one attempt; a count too long to print; the script's mode |
| 3 | +1 in `test_wheel_check` (the script passes, and fails when a state is swapped) | none: no source | with stage 2 |

Built differently from the plan above:

- **V3 and V4 are shown by editing results documents,** not by test models that react to a fetch or vary by attempt. `compare` reads documents; an edited document is the same input with less machinery. The reactive part of the pipeline is not shown by any test, and nothing claims it.
- **V10's scripted model asks for `/llms.txt` and `/` in every `fetch` trial,** so the exposure lines tell the states apart (28 of 28 asked; answered 200 in `llms` only). Its answers cannot react: every task count is the same in every state, as the expected file shows.
- **Reasons are printed from an allowlist** of this tool's own words (`compare._REASONS`), not by shape. A reason a later version adds prints as `other` until it is listed.
- **`same_questions`:** where the attempts of a condition do not hold the same questions, `compare` says so under that condition.
- **`compare` refuses** a file whose token, call or request counts are negative or above 10^12.

## Phase end

| Role | Reviewer | Received | Acted on | Dropped or logged |
|---|---|---|---|---|
| plan-vs-diff | codex `plan_vs_diff` | 10 deviations, 4 missing items | 7 fixed (estimated tokens left out of the totals; an attempt with no pair in common passed over; scripted completions called model requests; an exposure mark not held against the record; a link in a page of text; the bounds line; a stale sentence in `docs/tasks.md`), 2 missing items built (each state's own questions; arm B's home page in the check) | 3 logged: V3 and V4 shown by edited documents; a condition a `--common-with` run cannot be compared on is left out with its reason, not refused; the limits the plan did not name (8 runs, 12 labels, 10^12). Stages 4 to 7 are this section and what follows |
| cold-read | Opus 5.5, fresh agent on a `git archive` copy without the plan, the phase files or the decisions | 13 | 12: 9 fixed (an undecoded page scanned as markup; exposure counting requests never sent; no note for different allowances; two reasons used outside their meaning; a version named that says nothing; wording of what a run's line holds; the `-m` form; a call cap above the request cap; and, in the docs, that the check reads a header and 5 MB where a model is shown no header and 20,000 characters), 3 already fixed by the pass above | 1 dropped: links to files that were taken out of the reviewer's copy on purpose |
| final-adversarial, round 1 | Opus 5.5, fresh agent, on the diff and the docs | 12 across six areas | 10 fixed: the validation check passed with `--common-with` ignored and with the caps ignored (it now has a capped run, the printed bounds, and an ordinary link on every state's home page); a `--common-with` run's closed condition, skipped trials and caps were never printed; exposure counted requests `robots.txt` stopped; a `javascript:` or `#` target passed; a JSON home page was scanned; `rel` split on a no-break space; two malformed `Link` headers matched (the header is now split, not matched by pattern); a request cap too small for setup was called a refusal by the server | 2 logged: `used.mcp_calls` counts a call that was granted and then stopped before it was written (it is the grant's count; the server's own count is in the log); "connections" is said for a `--mcp-command` server too, where there are none |
| final-adversarial, round 2 (the last) | Opus 5.5, fresh agent, on the round 1 fixes | 19 across six areas | 14 fixed: "lowest" taken over an attempt with nothing in it; a trial numbered past its run's attempts counted and not listed; 3600 and 3600.0 called different; setup ended by the run's own time called a refusal (**untested**: no test reaches it); the call cap held against the request cap with no server named; a route of the page itself (`/#/docs`) taken for another page; a tab inside `javascript:`; a target with a space or a bracket in it; a `Link` value with an `anchor`; a value the 16 KiB cut fell in read as whole; a header cut short reported as a failure; a quote or bracket inside a token swallowing the next value; an escaped `rel`; a cut-short page that is not markup called not-tested | 5 logged: five mutants the fixture check does not catch (each is caught by a unit test and its mutation: the check shows the commands, the units show the rules); a call cap equal to the request cap cannot be reached (allowed, and the comment now says so); README wording on refused pages (fixed in the docs) |

Round 2's fixes are checked by tests and mutations only, as `REVIEWERS.md` caps the rounds at two.
| second-audit | Fable 5.2, fresh agent, on the phase diff and the round 1 fixes; told to look only at what the earlier passes left or introduced | 6 (1 medium, 5 low); the two Full-tier areas, the trial mark and the MCP caps, clean on everything it ran (1,000 calls over HTTP and over stdio: 1,000 received; marks on every request of a trial and no other) | 5: the exposure reader parsed every line twice and kept them all (33 s and 3 GB on a log inside its limit: now one line at a time, and only a model's fetches are parsed); a `javascript:` target with a tab in it (fixed in round 2, before this report); the printed bounds with no server and with no profile were untested (two tests, two mutations); two stale lines in `DECISIONS.md`; the path is compared as written (said in the protocol) | 1 logged: over stdio the message cap admits one message more than the bound says (Phase 2's transport; nothing more is written to the program) |

Also from the audit: `tools/mutation_check.py` treated ids that match nothing as a run that passed; it now refuses them.

On the head the phase was merged from (`8e11ca4`, before this line was written): suite 1,383 tests; mutations 1,973 of 1,973 killed. The run before it, on `48bf854`, left one survivor (a log line that only mentions a fetch), closed by a test.

## Prediction (stage 5)

Written on 9 December 2026, before any run of stage 6, and not edited after the first one starts. The settings are the plan's recommendations; the owner makes the runs and may change the model or the attempts **before** the first run, in which case this section is amended first and says so.

### The commands

One questions file, written once on `bare`. One port, so one origin. Each run in a fresh directory. `MODEL` is `claude-haiku-5-5`.

```bash
python3 tools/fixture_portal.py dkan 8765 mcp bare      # then llms, home, bare: stop one before starting the next
opendata-agent-check questions http://127.0.0.1:8765/ --allow-private --out v/questions     # once, on bare

opendata-agent-check tasks http://127.0.0.1:8765/ --allow-private --questions v/questions/questions.json \
  --provider anthropic --model claude-haiku-5-5 --trials 4 --max-requests 1000 --max-tokens 2500000 \
  --mcp http://127.0.0.1:8765/mcp --profile dkan_mcp_server --mcp-max-calls 448 --mcp-max-requests 480 \
  --out v/bare-1      # then v/llms, v/home, v/bare-2, with the portal in that state
```

Everything not named is the default: `--interval` 1 s, `--max-seconds` 3600, `--guidance adapter`, no judge. Order: `bare-1`, `llms`, `home`, `bare-2`, one after another on one day.

Then, for the two arms and the repeat:

```bash
opendata-agent-check compare v/bare-1 v/llms   --common-with v/home --common-with v/bare-2
opendata-agent-check compare v/bare-1 v/home   --common-with v/llms --common-with v/bare-2
opendata-agent-check compare v/bare-1 v/bare-2 --common-with v/llms --common-with v/home
python -m opendata_agent_check.tasks.exposure v/llms /llms.txt      # and v/bare-1, v/home, v/bare-2
python -m opendata_agent_check.tasks.exposure v/home /              # and /api/1, on each run
```

### What is expected

From one earlier run (the smoke run: this model, this fixture as it then was, one attempt): `alone` 0 of 14; `fetch` 8 of 9 completed with 5 cut short; `fetch-guided` 13 of 14; `mcp` 14 of 14. Without guidance the model asked for `/` 13 times and for `/llms.txt` and `/api/1` never.

| | `fetch` | `fetch-guided` | `alone` | `mcp` |
|---|---|---|---|---|
| Arm A (`llms`) against `bare-1` | **no difference seen.** Exposure: few or no `fetch` trials ask for `/llms.txt` | none | none | none |
| Arm B (`home`) against `bare-1` | **more correct, and fewer trials cut at the tool-call cap.** Exposure: most `fetch` trials ask for `/`, and more of them go on to `/api/1` than in `bare-1` | none | none | none |
| `bare-2` against `bare-1` | a difference of a few pairs either way | a pair or two | none | none or one |

Held with low confidence: arm B's size. The link is one line on a page the model has so far read and left; it may read the page and still guess paths.

### The sentences that will be used

- **"No difference seen"** for an arm: over the pairs all four runs completed, the arm's `fetch` difference from `bare-1` (correct, after minus before) is no larger in size than `bare-2`'s difference from `bare-1`; or the questions right more often do not outnumber those right less often.
- **"A difference larger than the one repeat"** otherwise, with both numbers beside it. One repeat is one draw: the sentence claims that and no more.
- **Exposure is reported for every arm whatever the outcome.** An arm no `fetch` trial read is written up as available and not used, not as ineffective.

### What makes a condition inconclusive

In any of the four runs, for the conditions it touches: the run ended early (`tasks.ended` is not null); a condition closed; any trial was skipped; the portal's origin stopped; the same condition's attempts do not hold the same questions in a way that changes the comparison's pairs by more than a quarter. The event is named, the counts are still shown, and no run is repeated with other settings to replace it. A run that failed before its first trial (a key, the network) is not a run and is made again.

### Either way

The write-up (`docs/validation-fixture.md`) has the same sections whatever is found: what was run, the repeat difference, each arm with its exposure, what was inconclusive, and the limits (one model, one fixture, one day, fourteen questions; a model is shown no response header and 20,000 characters of a page).

### Amendment, 9 December 2026, after the first run and before any other

**The first baseline run was not a baseline, by an error in the fixture.** In the phase-end fixes every state's home page was given ordinary links, so that `access.api-link` could not pass by taking any link for the relation. Two of them pointed at `/api/1`. The prediction above was then written as if the `bare` page were the empty shell it had been. The first run (`v/bare-1`, 20:48 to 21:07 UTC) was read against its log before anything else was run: in 34 of 56 `fetch` trials the model asked for `/` and then for `/api/1`. `access.api-link` fails on that page, correctly: the links carry no service relation.

What was done, before any other run:

- The fixture's `bare`, `llms` and `home` pages no longer link to the API by any ordinary link (`HOME_DECOYS`: a stylesheet, a feed, "About", "Help").
- The page that was served is kept as a state of its own, **`anchor`**, byte for byte (a test pins it). The run made on it is kept and renamed `v/anchor`. It is an arm nobody predicted: **an ordinary link to the API description, with no relation.** No check reports it. It is written up as post-hoc, beside the arms that were predicted.
- The owner chose to make the baseline again (asked on 9 December 2026). Five runs in all: `anchor` (made), then `bare-1`, `llms`, `home`, `bare-2`.

The prediction above stands as written for `bare`, `llms` and `home` as they now are. Nothing in it is changed in the light of the `anchor` run, whose `fetch` counts were seen before this amendment (24 correct of 26 completed, 30 cut short at the tool-call cap; `fetch-guided` 52 of 54; `mcp` 56 of 56; `alone` 0 of 56). That is a limit on the prediction for arm B, and the write-up says so: the author had seen a run in which an ordinary link was followed 34 times in 56.

Commands, amended: the same `tasks` command, with `--out v/bare-1`, `v/llms`, `v/home`, `v/bare-2`; the comparisons name `v/anchor` too:

```bash
opendata-agent-check compare v/bare-1 v/llms   --common-with v/home --common-with v/bare-2 --common-with v/anchor
opendata-agent-check compare v/bare-1 v/home   --common-with v/llms --common-with v/bare-2 --common-with v/anchor
opendata-agent-check compare v/bare-1 v/anchor --common-with v/llms --common-with v/home --common-with v/bare-2
opendata-agent-check compare v/bare-1 v/bare-2 --common-with v/llms --common-with v/home --common-with v/anchor
```

## Stage 6 and 7: the runs and the write-up

Six runs by the owner on 9 December 2026 (four planned, two not), each read against its request log before the next: `docs/validation-fixture.md`. By the rule set in the prediction: no difference seen for either arm, and `fetch` inconclusive for the few pairs left in common (9 of 56). `llms.txt` was asked for in 0 of 112 trials; the home-page link was followed in 52 of 56.

What the phase's own "done when" asked (`PLAN.md`): a controlled change on a fixture portal, same questions, data, model settings and trial counts before and after, reported with the observed difference and its trial-to-trial spread. Done, twice over, with the difference observed being none that the spread does not cover.

For whoever runs the next one:

- **The measure set beforehand was the wrong first thing to look at.** Most of what varied was whether a trial finished. `docs/validation.md` now says to read the cut trials first. A `compare` line for "correct of all trials scheduled in both runs", beside the one over completed pairs, would have shown it at once: not built, since it would count a limit against a run, which `PLAN.md` says not to; worth the owner's thought.
- **A run made against the wrong state** cost one run. The protocol now says to check the state before the run.
- **The fixture's API description is a stub.** A link to it is a weak treatment. A real DKAN's description is the obvious next thing to link to.
- The second `llms` run, unplanned, was worth having: it is a second measure of how far two identical runs differ (6 trials in 56, against 2 for the two baselines).


## Stage 8: arm B again, against two fuller descriptions (plan, 10 December 2026)

Asked for by the owner on 10 December 2026, who chose both descriptions and four runs (a fresh baseline, a repeat of the stub link, and the two new states). Revised the same day after the plan review (nine findings, all taken: listed at the end).

### Why

In stage 6 the home-page link was followed in 52 of 56 `fetch` trials and led to a stub: five path names, no parameters. The write-up names that as a limit. This stage links the same page to a description worth reading, in two forms, and asks whether answers change.

### What a model is shown of a JSON body

Not its first 20,000 characters as served. The fetch tool keeps 256 KiB of a body, decodes JSON, and writes it out again (`fetchtool.written`: `", "` and `": "` between items, no `\/`, the portal's key order), and that text is cut at `shown.FIELD_MAX` (20,000). A trial is shown at most `shown.TRIAL_MAX` (60,000) characters of data in all, and ends as cut (`limit`, reason `data`) when a result would pass it. Both limits matter here and every claim below is about the text after them.

### The two states

`home-compact` and `home-dkan`. Each is `home` except the body served at `/api/1`: the same page, no `llms.txt`, the same data and API routes, and at `/api/1` the same status and headers but `Content-Length`. Every other state keeps the stub, so earlier runs stay what they were. No route is added in either state.

- **`home-compact`: written for this fixture.** OpenAPI 3.0.2. It names only paths the fixture serves (search, one dataset, a table's rows by distribution, its data dictionary, SQL), each with its parameters, what the answer holds, and one example a reader can request as written. `count` is described as DKAN means it: the number of rows that match the conditions, before `limit` and `offset`. As shown to a model it is under half of `FIELD_MAX`, so all of it is shown. It is the best case for a link, not a copy of the tool's own guidance note: it is written from DKAN's spec files and says nothing those do not.
- **`home-dkan`: a stock DKAN's own body.** What a DKAN install serves at `/api/1`, saved by the owner on 10 December 2026 from a local install (drupal/dkan 4.x at `02b220f8b`: 4.1.5 and 12 later commits, sample content) and kept as `tests/data/dkan-api-1.json` with its source and DKAN's licence (GPL-2.0-or-later, as this project's) named beside it. Served as saved, byte for byte: it names no host of the install, so nothing is replaced. DKAN writes `components` before `paths` and its body is several times the cut, so **a model is expected to be shown few of its paths or none.** What it is shown is not guessed: a test passes the body through the fetch tool and pins which path names are in the text a model receives. The prediction (8b) is written after that is known, and says it.
- Known and accepted: the DKAN body names paths the fixture does not serve (harvest, imports, a table by dataset and index, downloads). A real DKAN answers them; the fixture answers 404. No route is added; requests for them, and every 404 in a `fetch` trial, are counted from the log and reported.
- **The data cap.** A trial that reads the DKAN body has spent a third of `TRIAL_MAX` on it. A scripted trial (the DKAN body, then rows) pins how many characters of rows such a trial can still be shown and how it ends when they run out. A trial cut for data is a cut trial like any other in the measure below, and the cut reasons are shown apart.

### Ledger

| # | Claim | Test |
|---|---|---|
| V13 | The two states differ from `home` in the body at `/api/1` only | Every route of each state but `/api/1` answers as `home`'s does; `/api/1` has `home`'s status and headers but `Content-Length`; `check` gives `home`'s finding ids and dispositions, and the API-description finding's evidence (OpenAPI version, number of paths) is pinned for each state; `questions` gives the same ids and fingerprints; the platform is detected |
| V14 | `home-compact` says only what is served, and all of it is shown | Every path in it is a fixture route; every example, requested as written, answers 200; one example is filtered and paged and its `count` and number of rows are pinned to different numbers; through the fetch tool in a scripted trial, the next turn holds the whole description with no cut note, under half of `FIELD_MAX` |
| V15 | `home-dkan` is what it is said to be, as a model sees it | The body is the saved file (host replaced, nothing else) and under the fetch tool's 256 KiB; through the fetch tool in a scripted trial, the next turn holds a non-empty text with the cut note, and the path names in it are exactly a pinned list; a scripted trial that goes on to fetch rows pins the data left and the trial's end (`limit`, `data`) |
| V16 | The portal tool | `fixture_portal.py` takes its state names from `fixtures.DKAN_STATES` (one list), names the state in its start line, and refuses an unknown one: a test on the source tree. Every mutation in `tests/mutations.json` is of `src`, and this stage changes nothing there: the fixture and the tool's own lines are covered by these tests and by no mutation, as `tools/validation_check.sh` is. Checked once by hand instead: of 10 faults put into the compact description, the tests caught 10 |

### Stages

| # | Stage | Delivers |
|---|---|---|
| 8a | The states | The two bodies, `DKAN_STATES`, `tools/fixture_portal.py`, tests, mutations, `docs/validation.md` (the state names). Fixture and tests only: no change under `src` in this stage. The tool is 0.5.0 by then (portals under a path, report wording: other work merged the same day) |
| 8b | Prediction | "Stage 8: prediction", committed before any run, after V15 has shown what a model sees |
| 8c | The runs (the owner's) | `home-compact`, `bare-3`, `home-2`, `home-dkan`, in that order, one day; the state checked **before** each run, and each run read against its log before the next |
| 8d | Write-up | A section added to `docs/validation-fixture.md`; `docs/checks.md` evidence for `access.api-link` |

Gate for 8a: the suite and the full mutation run on the head; plan review before, diff review after. 8b to 8d are documents.

### Runs and settings

- **Order: new, control, control, new** (`home-compact`, `bare-3`, `home-2`, `home-dkan`), so that the two controls and the two new states sit at the same mean place in the session. A drift in the provider over the session is still not separable from a state with one run each: named as a limit, and the comparisons with stage 6's runs are context, not a control.
- As stage 6 (`claude-haiku-5-5`, 4 attempts, `v/questions`, every other setting), with one change in all four runs: **`--max-tokens 6000000`**. Each trial that reads the DKAN body carries about 20,000 more characters through every later call; over 56 trials and eight calls that may add more than two million tokens, and stage 6's allowance (2,500,000) could end the run. An allowance that is not reached changes nothing a model is sent. `TRIAL_MAX` is not changed: it is not an option, and the DKAN state is tested under both limits as they are.
- Before the first run, `questions` is run on `bare` again and its ids and fingerprints compared with `v/questions`: if they differ, stop.
- **What ran.** Stage 6's runs were made from this repository's working tree at `fd430d5` (`anchor`) and `73d3fdb` (the other five), which reports 0.3.0; `src` is the same in both, and differs from `v0.4.0` in the version string alone (`git diff 73d3fdb v0.4.0 -- src`). This stage's runs are made from the tree at the commit recorded with them, reporting 0.5.0. `src` has changed since stage 6 (portals under a path, report wording, both in the checks; the fetch tool, the solver, the prompts and the judge are untouched, and for a portal at the root the guidance text is byte for byte what it was: `phases/path-prefix.md`, P6). Named as a limit of every comparison with stage 6's runs. The effective settings of every run are read from its `results.json`, not from the command.

### What is measured, set beforehand

Stage 6 found the measure it set beforehand said little: most of what varied was whether a trial finished. This stage sets two and writes its sentences from the first.

1. **Correct of the 56 `fetch` trials scheduled.** Anything else counts as not correct: wrong, no answer, cut for any reason.
2. Correct over the pairs all four of this stage's runs completed (`compare --common-with`), reported whatever it shows; **inconclusive if fewer than 28 of the 56 pairs are common.**

**Before any sentence, each run must be whole:** `tasks.ended` is null; `fetch` is available and not closed; no trial skipped; the origin did not stop; and its `fetch` trials are exactly the 56 pairs of the 14 frozen question ids (fingerprints equal to `v/questions`) and attempts 1 to 4. A run that fails any of these is inconclusive and is not made again with other settings. A `fetch` trial that ended on a provider or transport error, not on an answer or a limit, is counted as not correct and named; **more than 2 of them in a run makes that run inconclusive.** A run that failed before its first trial is not a run and is made again.

**References.** *No link read*: `bare-1`, `bare-2`, `llms`, `llms-2` (31, 33, 29, 35) and `bare-3`. *Stub*: `home` (38) and `home-2`. **The repeat difference `m`** is the largest difference in measure 1 between two runs of one state, this stage's runs included: `llms` and `llms-2` make it at least 6.

For each new state, with `x` its count, one of five sentences against each reference set with lowest count `lo` and highest `hi`. Exactly one applies:

| | Sentence |
|---|---|
| `x > hi + m` | above every run of the set by more than the repeat difference |
| `hi < x <= hi + m` | above every run of the set, by no more than the repeat difference |
| `lo <= x <= hi` | within the set |
| `lo - m <= x < lo` | below every run of the set, by no more than the repeat difference |
| `x < lo - m` | below every run of the set by more than the repeat difference |

Only the first and the last are called a difference. The same five are written for `home-2` against *no link read*.

Beside every count: trials cut, by reason (tool calls, data, anything else); tokens spent in `fetch`; exposure as trials that asked for `/api/1` **and** trials in which it answered 200; requests in `fetch` trials that the fixture answered 404.

Not claimed whatever is found: anything about another model, another cap on tool calls or on characters shown, or a real portal. One run a state.

### Plan review, 10 December 2026

Nine findings, all taken. (1) The cut is applied to JSON as the tool rewrites it, not as served: V14 and V15 now go through the fetch tool. (2) The trial's data cap: tested, and cut reasons shown apart. (3) A run that did not schedule all 56 trials, or lost trials to provider errors, could pass as whole: the wholeness rule. (4) Both controls ran before both new states: the order. (5) The sentences overlapped and a lead of one trial could be a headline: five exclusive sentences and the repeat difference. (6) `count` described too broadly. (7) V13 let `/api/1`'s status and headers change. (8) "0.3.0" did not identify what ran in stage 6. (9) The mutation tool cannot mutate `tools/`: V16.

### Stage 8a: what was built (10 December 2026)

- `home-compact`: 4 paths, 4,192 characters as a model is shown it, all of it shown (`test_the_compact_description_is_shown_whole`, `test_the_compact_description_says_only_what_is_served`). SQL is left out: the description says only what a reader can use from its own words, and the SQL dialect needs more than fits a compact text.
- `home-dkan`: the saved body, 70,155 bytes, 22 paths (`test_the_dkan_description_is_the_saved_body`). As the fetch tool writes it out it is 71,832 characters and `"paths"` begins at character 28,083. **A model that follows the link is shown the first 20,000: `info`, the security scheme, the shared responses and part of the dataset schema. Not one path, and not the shared parameters** (`test_the_dkan_description_is_cut_before_its_paths`).
- The data cap: one read of that body is a third of what a trial may be shown. Two reads and a read of rows still fit; a third read ends the trial (`limit`, `data`) (`test_three_reads_of_the_dkan_description_spend_a_trials_data`).
- Eight static paths in the DKAN body are not fixture routes (imports, the query without a table, its download, harvest plans and runs, the schema list, the dataset list, search facets). A model is shown none of them, so requests for them are not expected; any 404 in a `fetch` trial is still counted.
- V13 for both states: `test_the_linked_states_differ_in_what_the_description_says` (22 paths in `api.description`'s evidence for `home-dkan`).

| Tests | Mutations | Reviews |
|---|---|---|
| 8 new or extended (suite 1,428) | none: no change under `src` | plan 9 / 9 taken; diff 4 / 4 taken (questions across states, the portal tool's start, the rows shown after two reads, two sentences) |

## Stage 8: prediction (10 December 2026, before any run of this stage)

Written by the agent that built the states, having seen all six runs of stage 6 and the result of V15 above. Measure 1 (correct of 56 `fetch` trials) throughout.

| Run | Predicted count | Predicted sentence | Also |
|---|---|---|---|
| `home-compact` | 42 to 50 | Above every run of *no link read* by more than the repeat difference; above every run of *stub* | 48 or more of 56 trials ask for `/api/1` and get 200. Fewer than 12 trials cut at the tool-call cap. Tokens in `fetch` below `bare-3`'s |
| `bare-3` | 29 to 35 | Within *no link read* | No trial asks for `/api/1` |
| `home-2` | 30 to 40 | Within *no link read*, or above it by no more than the repeat difference: not a difference | About 50 trials ask for `/api/1` |
| `home-dkan` | 24 to 35 | Within *no link read*, or below it by no more than the repeat difference: not a difference | 48 or more trials ask for `/api/1` and get 200; none is shown a path. Tokens in `fetch` above every other run's by more than a million. 0 to 3 trials cut for data. Few or no 404s for the paths only DKAN serves |

- **Why `home-compact` up:** stage 6's firmest result was that a model told how the API works got 52 of 56. The compact description says nearly what that note says, at the cost of two of a trial's eight tool calls (the home page, then the description).
- **Why `home-dkan` not up:** what is shown holds no path and no parameter, costs a tool call, and adds 20,000 characters to every later request of the trial. If it moves the count, down is likelier than up.
- **The repeat difference** stays at 6 unless `bare-3` or `home-2` differs by more than 6, in either direction, from a run of its own state; it then grows to that difference, and the sentences are read with it.
- **Other conditions:** `alone` 0 and `mcp` 56 in every run; `fetch-guided` 50 to 54.
- **Least sure of:** the size of `home-compact`'s lead. A count of 36 to 41 would be "above, by no more than the repeat difference": not a difference by the rule, and the write-up would say so.

## Stage 8c and 8d: the runs and the write-up (10 December 2026)

Four runs by the owner, in the planned order, from the tree at `cefd16e` (tool 0.5.0). Before the first, `questions` on `bare` gave the 14 frozen ids, fingerprints and text. The portal's state was checked before each run (process, home page, `/api/1`, `/llms.txt`) and each run read against its log before the next. All four are whole by the stage's rule. Written up in `docs/validation-fixture.md`, "10 December 2026".

| Run | Measure 1 | Sentence against *no link read* | Predicted |
|---|---|---|---|
| `home-compact` | 42 | above, by no more than the repeat difference | 42 to 50, a difference: count held, sentence not |
| `bare-3` | 26 | (a member of the set) | 29 to 35: not held |
| `home-2` | 36 | above, by no more than the repeat difference | held |
| `home-dkan` | 34 | within | held |

The repeat difference grew from 6 to 7 (`bare-2` 33, `bare-3` 26). Measure 2: 16 of 56 pairs common, inconclusive. No difference by the rule for either new state; `home-compact` misses it by one trial.

For whoever runs the next one:

- **A second baseline in the session** would have said whether 26 was the day or the draw. One control a state leaves the rule resting on it.
- **The rule's width is set by the worst pair of repeats,** so each added repeat can only widen it. Fixed before the runs and kept; a rule on more repeats a state would be steadier.
- **One row-count question** fails in `fetch` and `fetch-guided` in nearly every trial of ten runs and passes through MCP. Not looked into.
