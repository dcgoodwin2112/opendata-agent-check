# The task test (layer 6)

Asks one model a file of questions about one portal, under up to four conditions, and counts what it got right. A run costs model tokens; nothing is asked of a model until the bounds are printed.

What a result is evidence of: this model, on this portal, with these questions, on this day. It is not a score of the portal and not a statement about agents in general. The layer is tested with a scripted model and a local fake of both providers; real-model runs have been made with the Anthropic provider (9 December 2026, a fixture portal) and through the OpenAI wire format (13 December 2026, four local models, a local CKAN); and on 14 December 2026 with the Anthropic provider on that CKAN (`claude-sonnet-5-5`, 13 questions, four conditions).

## 1. Write questions

```bash
opendata-agent-check questions https://data.example.gov/ --out questions
```

Reads a sample of tables whole through the portal's API and writes `questions.json`: questions with one checkable answer each, made from templates (`--per-template N` of each; default 5, 1 to 20).

| Template | Asks |
|---|---|
| `row-count` | how many rows a table has |
| `distinct-values` | how many different values a column holds |
| `keyed-value` | the value of one column in the row a key names (not a column with one value in every row, nor a value written in the dataset's or table's title) |
| `column-holder` | which one of several listed datasets has a table with a named column. No longer generated (below); a file that holds one is read and asked as before |

`column-holder` questions are not generated since 13 December 2026: with no tool, three of four models named the dataset for most columns from the titles alone (a column's name describes its table), so the template measured a guess.

The file holds no answer: each question carries a fingerprint of its answer, and the answer is worked out again from the portal when the questions are asked. A question whose answer has changed since is `stale` and is not asked.

**Hand-written questions** go in the same file's `questions` list:

```json
{"template": "hand", "text": "Which agency publishes the transit ridership dataset?", "kind": "string", "answer": "Metro Transit"}
```

| `kind` | Scored by |
|---|---|
| `integer` | the exact whole number. The answer in the file is a JSON number (`42`, not `"42"`) |
| `number` | within a relative tolerance of 0.000001 of the answer (a JSON number), or of `"tolerance"` where the question states one (0 up to 1; 0 is exact). Compared as exact decimals |
| `string` | exact text, after trimming, case folding and removing one pair of surrounding quotes |
| `key` | a dataset's identifier exactly as the portal writes it, or its title compared as a `string` |
| `text` | a judge model (`--judge-model`); without one the trial is `ungraded` |

A hand-written answer is in the file in the clear. Keep the file as you would the answers.

## 2. Ask them

```bash
export ANTHROPIC_API_KEY=...
opendata-agent-check tasks https://data.example.gov/ --questions questions/questions.json \
  --provider anthropic --model MODEL_NAME --out tasks
```

| Condition | The model has |
|---|---|
| `alone` | nothing but the question |
| `fetch` | one tool: GET a URL on the portal's origin |
| `fetch-guided` | the same, and a note on the platform's API (`--guidance adapter`) or the portal's own description of it (`--guidance portal`) |
| `mcp` | the tools a paired profile approves on an MCP server (`--mcp` or `--mcp-command`, with `--profile`) |

A condition that cannot run is reported `unavailable` with the reason, and is counted nowhere as a failure. `mcp` is `unavailable (portal-under-path)` where the target URL has a path and every tool a model would be shown takes the portal's address (the shipped CKAN profile): none of them would be called ([reference.md](reference.md), "A portal under a path"), so no model is asked. A reason that already kept the condition from running is given first: on a portal whose `robots.txt` closes its API, the reason is `robots-disallowed`.

The reasons a condition is unavailable for: `no-mcp` (no server was named), `no-profile`, `no-platform`, `no-guidance` (`fetch-guided`: nothing to give), `robots-disallowed`, `portal-refused`, `portal-budget`, `mcp-refused` (no session could be opened), `mcp-budget`, `time`, `no-capability` (the profile approves nothing a model could be shown), `portal-under-path`. Trials are interleaved across conditions, so a run that is cut short has asked each open condition about the same number of questions.

Options beyond `check`'s:

| Option | Meaning |
|---|---|
| `--provider anthropic\|openai\|scripted`, `--model NAME` | No default. `openai` is any endpoint that speaks its chat completions API. For `scripted`, `--model` is a script file (below) |
| `--base-url URL` | Another address for the provider's API, for example `http://127.0.0.1:11434/v1` |
| `--model-local` | Allow a private or loopback address for the model, and plain `http` to loopback |
| `--model-key-env NAME` | The environment variable that holds the key. Default: the provider's own (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`), and only for the provider's own address: an address you give is sent no key unless you name the variable |
| `--judge-model NAME` | A model on the same provider, for `text` questions |
| `--conditions a,b` | Default: `alone`, `fetch` and `fetch-guided`, and `mcp` when a server is named |
| `--trials N` | Attempts at each question in each condition (1 to 10; default 1) |
| `--max-tokens N`, `--max-seconds S` | The run's allowance (default 2,000,000 tokens in and out together, at least 10,000; 3,600 s). The last request can pass the token allowance |
| `--reply-tokens N` | The most one reply of the model may be (default 4,096; 256 to 16,384). A reply the provider ends at it ends its trial as `limit (output-tokens)`. The provider is asked to keep to it and is not checked: a scripted model is not held to it. Each request reserves it against the run's allowance, so `--max-tokens` must be at least 5,904 more, and never under 10,000 (what a request is shown can need more than that). A longer reply takes longer, and a request's 60 seconds do not grow with it: at 50 to 80 tokens a second a reply over about 4,000 tokens is a `provider-error (timeout)`, so raise it only for a model fast enough. Sent as `max_tokens`: where a provider or endpoint answers HTTP 400 to the value, or to the name, each such trial is recorded `provider-error (bad-request)`. A request that was refused is counted against the run's allowance as it was reserved (the reply limit and what it was shown), so a run of such trials ends `tokens` sooner than its allowance suggests. Runs with different values are not compared as one model |
| `--max-requests N` | Portal request budget (default 240) |
| `--mcp-max-calls N`, `--mcp-max-requests N` | The most MCP tool calls (default 120; up to 1,000), and the most requests written to the server, setup and teardown included (default 160; up to 1,200). Connections are capped at twice the request cap. A run of several attempts needs more than the defaults: see [validation.md](validation.md) |
| `--trace` | Also write `trace.jsonl`: what was said in each trial ("A trace", below). Off by default |
| `--price-in`, `--price-out` | Per million tokens. With both, an estimate of spend is printed. The tool ships no prices |

Limits that are not options: 12 model replies and 8 tool calls a trial; 60 seconds for one model request, after any wait before it (one a provider asked for, at most 60 seconds, or this client's own after a failure, at most 30; a provider that asks for a longer wait, or gives a date, ends the run as `model-closed`) (a slow local model that takes longer fails each trial with `provider-error (timeout)`); at most 2,000 trials scheduled; model requests capped at the bound printed before the run.

`--max-seconds` is the end for every request. A program started with `--mcp-command` that does not stop when asked is given up to 4 more seconds before it is killed.

## 3. Read the result

`report.md` gives, for each condition, **correct of completed**, with wrong, no answer, judged, not graded, cut short and skipped beside it, and then each two conditions side by side over the question-and-attempt pairs both completed. There is no percentage and no score.

- A trial cut short (a limit, a refusal by the portal or the server, a provider error; and, for `mcp` where the target URL has a path and a model is shown tools of both kinds, a call to one that takes the portal's address: recorded as `refused`, `portal`), not graded (a `text` answer with no judge, or whose judge gave no verdict; the reason is on the trial in `results.json`) or skipped is counted as that, never as a wrong answer. A reply the provider itself stopped or filtered is the model's: it counts as no answer.
- `run.complete` is true only when every question of the file was asked, every condition asked for could run, every scheduled trial ran and no origin stopped. Where it is false the report says which.
- `results.json` (schema 0.5, member `tasks`) holds counts, fixed words, identifiers and versions. It holds no question text, no answer, no prompt, and nothing a model, a portal or a server wrote.
- A question's fingerprint lets a reader test a guess at its answer, and gives a small one away. Answers made from a public portal are public anyway; do not share results from hand-written questions whose answers must stay private.
- `compare` sets two task runs side by side only for the same portal, model, prompt version, judge and trial limits, and then only over the pairs both runs completed. Everything else is listed as a difference in coverage. A model reached at an address whose path is anything but `/v1` (a gateway, say) is not identified in the results, because a path can hold an access code: such runs are never compared.
- For each condition `compare` also prints the count per attempt, how many questions were right more often, less often and as often, correct of all the trials both runs set out to make (completed or not: a run that lost trials and was right in the rest does not read as the better one), and for each run its trials cut short and skipped, by reason, and the work done (tokens, tool calls attempted, model requests) over all its trials. `--common-with RUN` (repeatable) keeps only the pairs that run completed too, so several comparisons count the same trials. How to use these for a before-and-after: [validation.md](validation.md).
- A request made during a trial carries `condition` and `trial` (the trial's place in `tasks.trials`, from 1) in `requests.jsonl`. Both are written by this tool.
- `requests.jsonl` holds every URL a model asked the portal for, query values removed. A model writes those paths: words of a question, or of its guess at an answer, can be in one. The expected answer cannot: no model is given it.

## A trace: what was said (`--trace`)

By default a task run writes no text a model, a portal or a server produced, but for the addresses a model asked for (in `requests.jsonl`, above). `tasks ... --trace` also writes `trace.jsonl`: for each trial, what the model was shown, each reply, each tool call the client ran with its arguments, what came back, and the answer read. Then:

```bash
opendata-agent-check trace tasks        # writes tasks/trace.html; --out FILE for another place
```

One HTML file with no script and no outside resource: each question, its trials, and each trial's steps in order, with the request lines of `requests.jsonl` beside the call that made them. It makes no request and adds no finding: it is for reading why a trial went as it did.

- **A trace holds portal data and model text.** Each text is cleaned before it is written and capped (4,000 characters; a call's arguments 1,000; an answer 300); a cut is marked on the text that was cut. Replaced by `REDACTED`: this run's own secrets; an MCP server's session ids; in an address that starts with a scheme or a `/`, its credentials and the values of its query as in `requests.jsonl` (paging and shape values stay); a `name=value` whose name reads like a credential's (`;jsessionid=`, `#access_token=`); authorization lines; long tokens. An address written any other way (`host/path?q=...`, `path?q=...`) has its query value replaced up to the first quote only: a trace holds what a model wrote, search words among it. Taken out before the cleaning: characters that cannot be seen or that reorder text (controls, zero-width, bidirectional and tag characters, fillers, variation selectors), so that a value split by one is seen whole; unassigned and private-use characters are kept. The page takes none out: one it finds is shown as `\ufffd`. **Not** replaced: a value a record labels (`"keyword"`, `"author"`, `"password"`): in a record those are the data, and the model was shown them. So the page can differ from what the model read only where something was replaced or taken out. A trace of a non-public portal is as private as its data. Both files are written readable by their owner only.
- **An answer beside the outcome `correct` is the answer.** Do not share a trace of hand-written questions whose answers must stay private. The trace holds no expected answer, fingerprint or question id (a hand-written question's id is made from its answer): questions are numbered.
- A reply says how many tool calls it asked for; a call has an entry once the client reached it. Calls after one that ended the trial have none.
- **Not recorded:** the name and arguments of a call the client did not run (they are the model's text, and the client does not send them back to the model either: the trace gives the client's reason); a judge's exchange; the key, any header, the provider's raw reply. The fixed text every trial opens with is printed from the tool, not from the file.
- The file is at most 16 MiB: past that it ends with an entry saying it was cut, and the page says so. An error in the recorder costs the trace and nothing else: the report says no trace was kept.
- `trace` refuses files that are not of one run, or not whole: the trace's header holds the SHA-256 of the `results.json` and `requests.jsonl` written with it, and every trial of `results.json` must be there, in order, as the trial and the question `results.json` holds in that place, to its end (unless the trace says it was cut). Without `requests.jsonl` the page lists no requests. An existing page is not written over, and `tasks` does not write into a directory that holds one. The text every trial opens with is printed only where the run's prompt version is this tool's.
- A scripted run's trace shows the script's replies.

## What a model can and cannot do

Enforcement is the client's, not the model's.

- **The portal's text is data.** Titles, column names, cells, pages and tool results reach a model inside labelled fields, as one quoted string each. Tool descriptions and other words an MCP server says of itself are never shown.
- **`fetch` is GET, to the portal's origin only.** Not to an origin allowed for the checks, not to a private address, not through a redirect (the target is returned as data). `robots.txt`, the request budget, pacing and refusals apply as they do to a check.
- **MCP calls are the profile's.** A model names a capability and its arguments; the client builds the call. Unapproved tools, other arguments, and identifiers that are not keys are refused before anything is sent.
- **A refusal ends requests to that origin** for every condition that uses it. `alone` goes on. Two things to know: a model's fetch of an API path `robots.txt` disallows closes `mcp` for the rest of the run, whatever the profile, because what this client may not fetch it does not have fetched for it; and when reading the answers before the first trial already leaves the portal refused or its budget spent, the run ends there and `alone` is not run by itself.
- **The key goes to the model's address and nowhere else.** It is never an argument, never written, and a program started as an MCP server is not started if its environment or arguments would hold it.
- **An expected answer is the grader's.** No solver is sent anything that depends on one; only a judge sees one, with the candidate answer, and must reply with one word.

Stated limits: a model can still be misled by what it reads, and answer wrongly; a judge can be talked round by the answer it grades.

## A scripted model

For trying the plumbing without a model:

```json
{"format": "opendata-agent-check/model-script/1",
 "default": [{"answer": "7"}],
 "trials": {"QUESTION_ID": {"fetch": [{"calls": [{"name": "fetch", "arguments": {"url": "/api/1/search"}}]}, {"answer": "12"}]}}}
```

`QUESTION_ID` is a question's `id`: in `questions.json` for a generated question, and for a hand-written one (whose id is made from its text, kind and answer) in the `results.json` of an earlier run. A script that names a question the file does not hold, or a condition that is not one of the four, is refused; so is one with steps for a hand-written question that another repeats word for word. Each step is one reply: `answer` (the answer line), `text` (a whole reply), `calls` (tool calls) or `error` (a provider error category). A scripted run reads no key and writes no request to any provider; its report says so. `tools/wheel_tasks_check.sh` runs one against each fixture portal and compares the outcome with `tests/fixtures_expected/tasks-*.json`.
