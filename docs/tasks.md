# The task test (layer 6)

Asks one model a file of questions about one portal, under up to four conditions, and counts what it got right. A run costs model tokens; nothing is asked of a model until the bounds are printed.

What a result is evidence of: this model, on this portal, with these questions, on this day. It is not a score of the portal and not a statement about agents in general. No real model had been asked when this was written: the layer is tested with a scripted model and a local fake of both providers.

## 1. Write questions

```bash
opendata-agent-check questions https://data.example.gov/ --out questions
```

Reads a sample of tables whole through the portal's API and writes `questions.json`: questions with one checkable answer each, made from templates.

| Template | Asks |
|---|---|
| `row-count` | how many rows a table has |
| `distinct-values` | how many different values a column holds |
| `keyed-value` | the value of one column in the row a key names |
| `column-holder` | which one of several listed datasets has a table with a named column |

The file holds no answer: each question carries a fingerprint of its answer, and the answer is worked out again from the portal when the questions are asked. A question whose answer has changed since is `stale` and is not asked.

**Hand-written questions** go in the same file's `questions` list:

```json
{"template": "hand", "text": "Which agency publishes the transit ridership dataset?", "kind": "string", "answer": "Metro Transit"}
```

| `kind` | Scored by |
|---|---|
| `integer`, `number` | exact decimal value; `number` may add `"tolerance"`, a number from 0 up to 1 |
| `string`, `key` | exact text, after trimming, case folding and removing one pair of surrounding quotes |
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

A condition that cannot run is reported `unavailable` with the reason, and is counted nowhere as a failure. Trials are interleaved across conditions, so a run that is cut short has asked each open condition about the same number of questions.

Options beyond `check`'s:

| Option | Meaning |
|---|---|
| `--provider anthropic\|openai\|scripted`, `--model NAME` | No default. `openai` is any endpoint that speaks its chat completions API. For `scripted`, `--model` is a script file (below) |
| `--base-url URL` | Another address for the provider's API, for example `http://127.0.0.1:11434/v1` |
| `--model-local` | Allow a private or loopback address for the model, and plain `http` to loopback |
| `--model-key-env NAME` | The environment variable that holds the key. Default: the provider's own (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`), and only for the provider's own address: an address you give is sent no key unless you name the variable |
| `--judge-model NAME` | A model on the same provider, for `text` questions |
| `--conditions a,b` | Default: all four |
| `--trials N` | Attempts at each question in each condition (1 to 10; default 1) |
| `--max-tokens N`, `--max-seconds S` | The run's allowance (default 2,000,000 tokens in and out together; 3,600 s). The last request can pass the token allowance |
| `--max-requests N` | Portal request budget (default 240) |
| `--price-in`, `--price-out` | Per million tokens. With both, an estimate of spend is printed. The tool ships no prices |

Limits that are not options: 12 model replies and 8 tool calls a trial; 4,096 tokens a reply; 120 MCP tool calls and 160 MCP requests a run; at most 2,000 trials scheduled.

## 3. Read the result

`report.md` gives, for each condition, **correct of completed**, with wrong, no answer, cut short and skipped beside it, and then each two conditions side by side over the question-and-attempt pairs both completed. There is no percentage and no score.

- A trial cut short (a limit, a refusal, a provider error) or skipped is counted as that, never as a wrong answer.
- `results.json` (schema 0.4, member `tasks`) holds counts, fixed words, identifiers and versions. It holds no question text, no answer, no prompt, and nothing a model, a portal or a server wrote.
- A question's fingerprint lets a reader test a guess at its answer, and gives a small one away. Answers made from a public portal are public anyway; do not share results from hand-written questions whose answers must stay private.
- `compare` sets two task runs side by side only for the same portal, model, prompt version, judge and trial limits, and then only over the pairs both runs completed. Everything else is listed as a difference in coverage.

## What a model can and cannot do

Enforcement is the client's, not the model's.

- **The portal's text is data.** Titles, column names, cells, pages and tool results reach a model inside labelled fields, as one quoted string each. Tool descriptions and other words an MCP server says of itself are never shown.
- **`fetch` is GET, to the portal's origin only.** Not to an origin allowed for the checks, not to a private address, not through a redirect (the target is returned as data). `robots.txt`, the request budget, pacing and refusals apply as they do to a check.
- **MCP calls are the profile's.** A model names a capability and its arguments; the client builds the call. Unapproved tools, other arguments, and identifiers that are not keys are refused before anything is sent.
- **A refusal ends requests to that origin** for every condition that uses it. `alone` goes on.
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

Each step is one reply: `answer` (the answer line), `text` (a whole reply), `calls` (tool calls) or `error` (a provider error category). A scripted run reads no key and writes no request to any provider; its report says so. `tools/wheel_tasks_check.sh` runs one against each fixture portal and compares the outcome with `tests/fixtures_expected/tasks-*.json`.
