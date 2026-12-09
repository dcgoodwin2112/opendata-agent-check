# Phase 3, stage 9: the record, the command and the release gate

Tier: Full for the command (it reads the key and builds the model target) and for what is written (T5, T16); Medium for the report and `compare`. Parent: `phase-3.md` (ledger T5, T14, T15, T16, T17). This stage turns a `TaskResult` into the three output files, adds the `tasks` command, teaches `compare` about task results, and sets the release tables.

Status: **built.** Plan review: codex `review_plan`, 15 received (10 major, 5 minor), all accepted; the changes are under "After the plan review" and replace the text above where they differ. Three were shown by the reviewer's local checks (a model key forwarded to an MCP child; an answer inside an unvalidated `seed`; a scripted completion counted as a provider request).

Three parts, each committed and reviewed on its own: **9a** the record (schema, results, report, `compare`); **9b** the command; **9c** the tables, the wheel check and the documents.

## 9a. The record

**Results schema 0.4** is 0.3 with one more top-level member, `tasks`, which is `null` for a `check` run. Both commands write 0.4; 0.1 to 0.3 files are still read by `compare` and `--same-sample`. A `tasks` run's file has the same `tool`, `client`, `run` and `origins` members as a check's, the platform as detected, `sample: null`, no findings, and `mcp` as the session's summary where a server was used.

`tasks` holds only fixed words, identifiers, counts and versions:

| Member | Holds |
|---|---|
| `model` | `provider` (`anthropic`, `openai`, `scripted`), `name`, `hosted` (the provider's own address, or an operator's), `local`, `retries`, `sampling: "not set"`, `max_tokens` a turn |
| `judge` | `name`, `version` (`JUDGE_VERSION`); or `null` |
| `prompt_version`, `tool_version` | `shown.PROMPT_VERSION`; the package version |
| `questions_file` | `sha256` of the file, its `seed` and `generated` |
| `profile` | the MCP profile's name, version and digest, or `null` |
| `guidance` | `adapter`, `portal` or `null` |
| `limits` | per trial (turns, tool calls, data characters) and per run (tokens, seconds, attempts), as set |
| `bounds`, `used` | stage 6's, each count beside its bound |
| `conditions` | for each asked for: `available`, `reason`, `closed` |
| `questions` | for each: `id`, `template`, `status`, `reason`, `fingerprint` (recomputed at run time) |
| `trials` | for each, in the order run: `question`, `condition`, `attempt`, `outcome`, `reason`, `declined`, `judged`, turns, tool calls, requests, tokens in and out and estimated, the judge's counts |
| `skipped` | `question`, `condition`, `attempt`, `reason` |
| `ended` | why the run stopped early, or `null` |
| `counts` | per condition: `completed`, `correct`, `wrong`, `no_answer`, `judged`, `cut` (by reason), `skipped` |
| `pairs` | for each two available conditions: the (question, attempt) pairs **completed in both**, and how many of those each got right |

- **Counts are of completed trials.** A cut or skipped trial is in its own column and never in `wrong`. A condition that was unavailable has no row in `counts` and no pair.
- **Never written:** an answer (expected or given), a prompt, anything a model, a judge, a portal or a server wrote. Question ids for hand-written questions are a hash that includes the answer (stage 1); the id is written, the answer is not. Stated: a short hand-written answer could be guessed from its id by someone who also has the question's text; the questions file itself holds the answer in the clear and is the operator's to keep.
- **`requests.jsonl`** already holds the model path's entries (stage 2): time, the provider's origin and a fixed label, status, bytes.

**`report.md`** for a task run, in this order: what the run was (one model, one portal, these questions, this many attempts, on this date) and its limits and stated limits (exact matching; no filters through MCP; a judge can be talked round; wire formats checked against a real provider only by a smoke run); conditions, each as "correct of completed", with cut and skipped beside it and unavailable conditions named with their reason; the pairs table; the questions that were not asked and why; what was used against each bound. No bare percentage anywhere.

**`compare`** for two files that both hold `tasks`:

- If model (provider, name, hosted), settings, prompt version, judge, guidance or profile differ: the task results are **not comparable**, said once with what differs; counts are not set side by side.
- Otherwise, per condition: correct of completed in each run, over **the questions asked in both** (same id, same recomputed fingerprint) and the attempts both have. A question stale, ungradable, absent or with a different fingerprint in either run is listed as a coverage difference, as is a different number of attempts or a condition available in one run only.
- A file with `tasks` against one without: said, and the rest of the comparison goes on as before.

## 9b. The command

`opendata-agent-check tasks URL --questions FILE --provider P --model M [options]`.

| Option | Meaning |
|---|---|
| `--provider anthropic\|openai\|scripted`, `--model NAME` | No default. For `scripted`, `--model` is a script file |
| `--base-url URL`, `--model-local`, `--model-key-env NAME` | Stage 2's target rules: the provider's own variable is used only with no base URL; `--model-local` allows a private or loopback model host |
| `--judge-model NAME` | A judge on the same provider path, for `text` questions |
| `--conditions a,b,...`, `--trials N`, `--guidance adapter\|portal` | Default: all four, 1, `adapter` |
| `--max-tokens N`, `--max-seconds S`, `--max-requests N`, `--interval S` | The run's allowance (default 2,000,000 tokens, 3,600 s), the portal budget (240) and pace |
| `--mcp`, `--mcp-command`, `--mcp-arg`, `--mcp-env`, `--mcp-generation`, `--mcp-hide-path`, `--profile` | As for `check` |
| `--price-in`, `--price-out` | Per million tokens. Only with both is a spend bound printed; the tool ships no prices |
| `--platform`, `--allow-private`, `--ca-file`, `--out`, `--vantage` | As for `check` |

- **Order of work:** arguments checked (nothing requested on a usage error) → the questions file read and checked against the URL's origin (its platform once detected) → the key read from the environment and registered with the redactor → the fetcher built (portal, MCP, model target) → the portal bound printed → `Run.prepare` without sampling (robots, home page, platform) → the remaining bounds printed (trials, model requests, tokens, MCP caps, and a spend bound when prices were given) → `TaskRun.go` → the three files written, all or none → one line per condition.
- **The key** never appears in an argument, a file or a line printed; an unset variable is a usage error before any request. A `scripted` run reads no variable and builds no model target.
- **The MCP caps for a task run** are 120 calls and 160 requests (stage 5), set here.
- **Exit status:** 0 when the run was carried out, whatever it found or was stopped by; 2 for a usage error; 1 for a failure of the tool; 130 when interrupted. The files are written for an ended run too.
- No sampling: `Run.prepare(sample=False)`. Admission reads what the questions name.

## 9c. Release gate, wheel, documents

- **T15, the expected tables.** For each fixture portal (DKAN, CKAN) with its MCP fake and shipped profile: a questions file generated from the fixture, a model script written for it, and `tests/fixtures_expected/tasks-<platform>.json` holding, per question template and condition, the expected outcome of every trial, and the run's request counts (portal, MCP calls). The script makes each condition do something different on purpose (`alone` declines; `fetch` reads the API and answers; `fetch-guided` answers wrongly; `mcp` answers by the server), so a mix-up between conditions cannot pass. The test runs the `tasks` command itself.
- **T17, the wheel.** `tools/wheel_tasks_check.sh`: with the installed wheel, `questions` then `tasks --provider scripted` against `tools/fixture_portal.py`, and the result validated against the packaged 0.4 schema. Added to the CI workflow's wheel job (CI is started by hand: `AGENTS.md`). The script is also run against the source tree by a test, as `wheel_mcp_check.sh` is.
- **T16, secrets.** One run with planted secrets in the portal's pages and errors, the MCP server's results and address, and a model key in the environment (against the loopback fake provider): none is in any of the three files, on stdout or on stderr.
- **T5, answers.** After a run with marker answers (generated and hand-written): none is in the three files or on either stream.
- **Documents:** README (status, the two new commands, what a task run is and is not evidence of); `docs/checks.md` layer 6; `docs/tasks.md` (the questions file, hand-written questions, the conditions, the limits, the script format, reading the results).

## After the plan review

1. **The model key never reaches an MCP child process.** Before any request or launch, the environment the child would get is checked: if any value in it equals the resolved key, under any name, the command is a usage error. T16 covers the chosen variable, another name with the same value, and an inherited one.
2. **`questions_file` is the file's `sha256` and its question count, nothing else.** `seed` and `generated` are not copied: the loader does not validate them and a seed can hold anything.
3. **A fingerprint lets a reader test a guess at an answer, and says a small one outright.** Stated in `docs/tasks.md` and the report: a generated answer can be computed from the public portal anyway; a results file from hand-written questions whose answers must stay private is not for sharing. T5's "no answer is written" is about the answer's text.
4. **`compare` counts over the (question, attempt) pairs completed in both runs, per condition.** Every other pair is a coverage difference. Tested with equal `--trials` and one run cut midway through a pass.
5. **Task counts are set side by side only for the same portal origin and platform.** The `mcp` condition also needs the same server identity (the existing endpoint or command check) and profile; where only that differs, the other conditions are still compared.
6. **Guidance is recorded twice:** `guidance_requested` and `guidance` (what was delivered, or `null`). Only the requested kind gates comparison, and only for `fetch-guided`; a condition available in one run only is coverage.
7. **Platform:** a questions file is checked offline against the URL's origin and a forced `--platform`; a mismatch there is a usage error with no request. A mismatch with the *detected* platform, or no platform detected, is found after `Run.prepare`: exit 2, a one-line message, no model or MCP traffic, no files.
8. **A run that ends before setup** records every requested condition with `available: null` and the run's `ended` reason. `run.complete` for a task run is true only when nothing ended it and no trial was skipped.
9. **`--trials` is 1 to 10, and questions × conditions × trials at most 2,000**, checked before any request once the file is read. A record at that size is shown to load in `compare`.
10. **Spend is an estimate, and labelled so:** allowance × the dearer of the two prices, "plus at most one request's excess". Both prices finite and not negative, both or neither. Printed and flushed before the first model call.
11. **A scripted run records `completions`, not requests:** `used.model_requests_written` is `null` for it, and the wheel check asserts the log holds no model entry. For a provider run the written count equals the log's model entries.
12. **Three files, all or none:** `Results.write` writes each under a temporary name in the output directory and renames them only when all three are written; a failure removes the temporaries and leaves any earlier file as it was. Tested by failing the second write.
13. **The report also says:** how answers were scored (exact, numbers as exact decimals within the question's stated tolerance), which counts include judged outcomes, the judge's output cap, and that the MCP request count is this client's side only.
14. **Reading older files:** `compare` reads 0.1 to 0.4; `--same-sample` reads 0.2 to 0.4 where `sample` is not null, and refuses a task run's file by name.
15. **The expected tables tell `fetch` from `mcp`:** the script has them make different numbers of tool calls, and the table holds each trial's tool-call count beside its outcome.

## Tests

| Ledger | Test |
|---|---|
| T14 | `counts` and `pairs` from a result with completed, cut and skipped trials, a repeated pass cut midway, and an unavailable condition; `compare` on: the same run twice; a stale question; unequal attempts; another model, prompt version, guidance and profile |
| T5 | As 9c |
| T15 | As 9c, both platforms |
| T16 | As 9c; a 0.3 file still loads in `compare` and `--same-sample`; a 0.4 check run validates with `tasks: null` |
| T17 | As 9c |
| Command | Each usage error sends nothing; the bounds are printed before the first request and before the first model call; exit statuses; files written all or none; an ended run still writes |

## Risks

- **A schema bump for `check` too** touches every test that names the current version. Mechanical, and `compare` reads the older ones.
- **The scripted tables prove the plumbing**, as the phase file says; the report generated in a scripted run says "scripted" where the model is named.

## Built

**9a.** `tasks/record.py` (`section`, `counts`, `pairs`, `identity`, `complete`, `report`); `schema/results-0.4.schema.json`; `Results.set_tasks`; `Results.write` publishes three files or none; `compare._tasks` and its rendering; `validate` reads `maxItems` and stops gathering errors at 50; `tests/test_task_record.py` (20).

**9b.** `tasks/commands.tasks` and the `tasks` subcommand; `Run.prepare(sample=False)`; `TaskRun(until=)`, `.listed`, `.teardown`, `MAX_TRIALS`; `Results.set_mcp(tasks=True)`; `tests/test_task_command.py` (10).

**9c.** `tools/tasks_table.py`, `tools/wheel_tasks_check.sh` (in the CI wheel job), `tests/fixtures_expected/tasks-dkan.json` and `tasks-ckan.json`, three tests in `tests/test_wheel_check.py`; `docs/tasks.md`, README, `docs/checks.md` layer 6.

Differences from the plan above:

- **A model is identified by a digest** (`tasks.model.id`, `tasks.judge.id`): provider, whole name, and the operator's address where its path is plain (`/`, `/v1`); a script by its file. With another path there is no digest and the run is not compared. Names are for reading and can be cut.
- **Condition names are fixed by the schema**, and the row arrays bounded (2,000 trials and skipped, 200 questions): `compare` prints nothing a file invented.
- **`TaskRun` refuses more than 2,000 scheduled trials itself**, not only the command.
- **The output directory and the staging directory are held open** while the files are published, and only this call's own files are taken back on a failure.
- **The run's time starts before the portal is asked anything** (stage 6 had it start after preparation): one end for preparation, admission and trials.
- **A questions file is read whole before the portal is asked**, as the file of the platform it names; the detected platform is compared after.
- **The model key is refused in an MCP program's arguments as well as its environment.**
- **A profile's name and version are written whole or as `other`**; with either withheld, its digest is too, and `mcp` is not compared.
- **`run.requests_sent` counts portal and MCP requests**, as its bound does; model requests are in `tasks.used`.
- **A task run's MCP section has mode `tasks`** and is written whenever a session was tried.
- **`compare` treats a 0.3 and a 0.4 check as the same ground** for findings.
- **Portal text is shown to a model as it is** (stage 4's decision): a page's own `api_key=...` reaches the model as data. This run's secrets (the key, a hidden endpoint path) never do. The output files hold neither.

Ledger: T5 `test_task_command.Runs.test_a_provider_run_and_what_is_never_written`; T14 `test_task_record.Counting`, `.Comparing`; T15 `test_wheel_check` (the script, the tables, the failing case); T16 the same provider run, `test_task_record.Written`, `test_cli` (0.2 and 0.4 samples), `test_task_record.Comparing` (0.3 beside 0.4); T17 `tools/wheel_tasks_check.sh`, run on the source tree by `test_wheel_check` and by the CI wheel job on the installed wheel.

Reviews (codex `review_diff`, security profile). 9a: 4 received / 4 fixed; confirmation 4 / 4; last round 2 / 2. 9b: 4 / 4; confirmation 4 / 4; last round 2 / 2. Each last round's fixes are checked by tests and mutations only. 9c (tests, a shell script, documents): no stage review; the phase-end pass covers it.

Not done here: a run against a real provider (stage 10, parked for the owner).
