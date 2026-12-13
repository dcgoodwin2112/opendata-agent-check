# Phase: trace view

Settled by the owner on 12 December 2026: an opt-in transcript of a task run, and a static HTML page made from it. Tier: Full (it writes what a model said and what a portal returned).

## What

1. `opendata-agent-check tasks ... --trace` also writes `trace.jsonl` to the output directory: for each trial, what the model was shown, what it replied, the tool calls it made, what each returned, and how the trial ended.
2. `opendata-agent-check trace RUN_DIR [--out FILE]` reads a task run's directory and writes one HTML file (`RUN_DIR/trace.html` by default). It makes no request.

## Why

A task run today keeps counts and fixed words only: no reply, no tool argument, no response. A reader cannot see why a model got a question wrong, or what a portal put in front of it. The page is for a portal's operator to read one run, trial by trial.

## What is recorded, and what never is

Without `--trace` nothing changes: no file, no new member anywhere.

`trace.jsonl`, one JSON object a line:

- Line 1, the header: `format` (`opendata-agent-check/trace/1`), tool version, prompt version, the caps below, and the SHA-256 of the `results.json` and `requests.jsonl` written with it. No portal text.
- `asked`: trial ordinal (the `trial` of `requests.jsonl`, and the trial's place in `results.json`), the question's number in the question file, condition, attempt, and what the model was given, in parts: the sentence, each data field (label and value), the guidance. **No question id:** a hand-written question's id is made from its answer.
- `reply`: turn number, the model's text, its stop word (one of four), and how many tool calls it made.
- `call`: one for each call of the reply the client reached, numbered by the client (a call after one that ended the trial has no entry; the reply says how many were asked for). For a call the client ran: the tool's name, its arguments, the `seq` numbers `requests.jsonl` gained while it ran, the client's note and the data that came back, and `shown` (whether that result reached the model's next request: a trial can end first). For a call the client did not run, in the solver or inside a tool: `refused` and the client's fixed words, **no name and no arguments** (the solver withholds them from the model for the same reason: they are the model's text and can carry portal text). For a call that ended the trial: `stopped`.
- `end`: written by the runner, after it has settled the trial's outcome and reason (the fixed words of `results.json`), with the answer as the grader read it and whether a judge decided.

Rules for every text member:

- Cleaned as a value, before it is serialised or escaped (a value that is not text, leaf by leaf): what cannot be seen is taken out (`trace.visible`: controls, format characters, separators; the page uses the same rule and no wider one); then the MCP client's own cleaning (session ids); then an address is read as a URL (`Redactor.url`); then `Redactor.data` (new: `Redactor.text` without its rule for labelled values, which would take `"keyword"` and `"author"` out of a record) and `Redactor.secrets`. Arguments are cleaned key by key and value by value, then serialised. URLs keep what `requests.jsonl` keeps of a query (paging and shape parameters): the same policy, not a second one.
- Then a cap: 4,000 characters for a sentence, field, reply or returned data, 1,000 for a call's arguments, 300 for an answer or a note, 100 for a name or label. A cut is marked by a member `cut: true`.
- One budget in serialised UTF-8 bytes, 16 MiB, shared with the reader (which reads up to 20 MiB): the entry that would pass it is not written, one last entry `{"kind": "cut", "why": "size"}` is, and nothing after. A trial is cut at 60 entries the same way (`"why": "trial"`) and its `end` is still written.
- An error inside the recorder turns the trace off for the rest of the run: no `trace.jsonl` is written, the terminal and `report.md` say so, and the run and its other files are untouched. The trace is held in memory (bounded by the budget) and published with the other files, as one set: all or none.
- `trace.jsonl` and `trace.html` are made readable by their owner only (0600), staging included.

Never recorded: the expected answer, its fingerprint or an id made from it; the model key or any header; the system prompt (the tool's own, fixed per prompt version: the page prints it from the package); a judge's exchange; the provider's raw response; the name or arguments of a call that was not run; MCP `--mcp-arg` values and environment.

What a trace gives away, said in `report.md`, in the page and in `docs/tasks.md`:

- It holds portal data and model text. Redaction removes credential shapes, not personal data or anything else a table holds: a trace of a non-public portal is as private as its data.
- A model's answer beside the outcome `correct` is the answer. A trace of hand-written questions whose answers must stay private must not be shared.
- A scripted run's trace shows the script's replies.

`report.md` gains one line when a trace was asked for. `results.json` and its schema are unchanged (0.5).

## The page

- One file, no script, no outside resource: a `Content-Security-Policy` meta of `default-src 'none'; style-src 'unsafe-inline'`, inline CSS only, no image, no link whose address comes from a file. A URL is printed as text.
- Inputs are files someone can hand over, so all three are untrusted: `trace.jsonl` (required), `results.json` (required, read and validated as `compare` reads one; must be a task run), `requests.jsonl` (optional: without it a tool step shows no request line). Each is read bounded (20 MB, as `compare`). A line of `trace.jsonl` that is not an object of a known `kind` with members of the right type, or that holds text that cannot be encoded (a lone surrogate), is an error naming the line number, and no page is written.
- **The three files must be of one run.** The header's digests are checked against the bytes of `results.json` and, where given, `requests.jsonl`; a mismatch is an error. Entries must be in order (`asked`, then replies and calls, then `end`; trial ordinals rising), each trial's condition and attempt must be those of the same trial in `results.json`, and a `seq` a call names must be an entry of that trial. A request that was not sent is shown by its outcome word only, without its URL.
- Every value from a file is written through `html.escape(quote=True)` at the one place text enters the page, after control characters are removed again and the caps above applied again (the file may not be this tool's). Outcome, reason, condition and stop are printed only if they are one of this tool's words, else `other` (as `compare._word`).
- Layout: a header (what this is, the limits copied from the task report, the three warnings above); the conditions table of `results.json`; then one block per question (by its number, sentence and fields, shown once: they are the same for each of its trials; no id from `results.json` is printed), its trials one `<details>` each: condition, attempt, outcome as a word, then the steps in order: Shown, Model, Call (name, arguments; or "not run" and the client's words), Request (method, URL, status, bytes, ms from `requests.jsonl` by `seq`, only entries whose `trial` matches), Returned, Answer. Untrusted text sits in `<pre>` with wrapping, labelled as the portal's or the model's.
- Outcome is carried by a word, never by colour alone. The page reads without CSS.
- The file is written 0600.
- `--out FILE`: an existing file is refused, as other commands refuse an output directory that holds results.

## Stages

1. **Recorder.** `tasks/trace.py`: `Trace` (entries, caps, cleaning, the byte budget, `dumps`). `solve(..., trace=None)` calls it; `Runner` passes one when asked, the request log's length around each tool call, and writes `end`. Tests: each entry kind for the four conditions with a scripted model on the fixture portal; a reply that mixes a call that ran with one refused by the solver and one refused inside the fetch tool (neither refused call's name or arguments in any line); a batch cut short after its first call (`shown: false`); a tool timeout (`end` agrees with `results.json`); a registered secret, one holding a quote, an MCP session id and a short endpoint value, placed in a portal field, a model reply and a tool argument: in no line; a wrong and an unanswered hand-written trial: the expected answer, fingerprint and results id in no line; caps, `cut`, the byte budget and the trial cut; a recorder error leaves the other outputs as they would have been; without `--trace` the outputs are byte-for-byte what they were.
2. **Command wiring.** `tasks --trace` publishes the file in the same set as the others (`publish` takes the names to write 0600); an output directory that holds a `trace.jsonl` is refused. `report.md` line. Tests through the CLI, with the file's mode checked under a permissive umask.
3. **Renderer.** `tracepage.py` and the `trace` command. Tests: a page from a fixture run; every untrusted member set to a string of markup (`<script>`, `"><img onerror=`, `</pre>`, `&`, a `javascript:` URL, bidirectional controls) appears escaped and nowhere unescaped, checked by parsing the page with `html.parser` and asserting the only tags are the renderer's own and no attribute holds file text; malformed, oversized and wrong-format input refused, and a lone surrogate (in a trace member and in a request's URL), each leaving no page; files swapped between two runs of the same questions refused; a trace written at the byte budget renders; the page's mode; a trace without `requests.jsonl`; an existing `--out` refused.
4. **Docs.** `docs/tasks.md` (a section), `docs/reference.md`, `README.md`, `PLAN.md` revision note (the owner's decision), `DECISIONS.md`. A page made on the local DKAN test site with a scripted model, looked at in a browser.

## Reviews (Full)

Plan review before stage 1. Stage review with the security profile on the diff. Mutations for every rule above (each redaction call, each cap, each escape, each refusal). Suite both ways; full mutation run on the pull request head.

## Not in this phase

- A live view, a server, or anything interactive beyond `<details>`.
- A real-model run (parked: spends money).
- A trace of `check` or `questions`.
- Side-by-side diff of two traces.

## Plan review

codex `review_plan`, 12 December 2026: 9 received, 9 checked against the code at the lines named, 9 accepted (one in part).

| Finding | Change |
|---|---|
| Refused calls' names and arguments would be recorded, which the solver withholds | recorded for calls the client ran only; an unsent request's URL is not printed |
| `Redactor.text` over serialised text misses an escaped secret and the MCP client's own cleaning | values cleaned before serialising, `secrets` then `text`; arguments key by key |
| ...and keeps allow-listed query values | **not taken:** the trace keeps the query policy of `requests.jsonl`, which already holds these URLs |
| A hand-written question's id is made from its answer | no id in the trace or the page: trial ordinal and question number |
| File modes unspecified | 0600 for both files |
| "Never fails the run" against all-or-none publishing | the trace is composed in memory and published in the set; a recorder error drops the trace, not the run |
| Entry cap against the reader's byte ceiling | one byte budget for writer and reader |
| Nothing binds the three files to one run | digests in the header; order, trial and `seq` checks |
| Ran, prepared and shown are different; the runner renames a reason after `solve` | `shown` on a call; `end` written by the runner |
| A lone surrogate passes JSON and `html.escape` | refused with its line number |

## Stage log

| Stage | Tests | Mutations | Review |
|---|---|---|---|
| 1 Recorder, 2 Command wiring | `tests/test_task_trace.py` (19) | `tr-*` | security review of the whole diff, below |
| 3 Renderer | `tests/test_tracepage.py` (14) | `tp-*` | |
| 4 Docs | `docs/tasks.md`, `docs/reference.md`, `README.md`, `PLAN.md` revision 12, `docs/test-plan.md` 4.5 | | |

codex `review_diff`, security profile, 12 December 2026: 8 received, 8 reproduced, 8 fixed (`DECISIONS.md`).

Phase end, 12 December 2026 (each finding checked by a failing test or at the line named before it was acted on):

| Role | Received | Reproduced | Fixed | Left |
|---|---|---|---|---|
| plan-vs-diff (codex) | 9 | 9 | 7 | 2: one entry for every call a reply asked for (entries are for calls the client reached; the plan and docs now say so); a "Shown" step in each trial (the question is shown once per question) |
| final-adversarial (Opus 5.5, on a copy) | 8 | 8 | 8 | |
| cold-read (Opus 5.5, on a copy without the plan) | 11 | 11 | 11 | |
| second-audit (Fable 5.2, fresh, on a copy) | 9 | 9 | 9 in the main; 2 parts left: an address with no scheme and no leading `/` is cleaned as free text (its query value up to a quote); unassigned and private-use characters are kept, since what they are differs between versions of Unicode |

What they changed: the MCP client's session-id cleaning is wired into the recorder; one rule for what cannot be seen, used by the recorder before cleaning and by the page (a secret split by a carriage return or a tag character came back whole on the page); an address anywhere in a text is read as a URL; data keeps its labelled values (`Redactor.data`); a list in a question's field is cleaned leaf by leaf; the byte budget counts the header; the reader checks every trial is there, in order, of the right question, replies before their calls, nothing after a cut; it reads the trace line by line and holds only the requests a call names; counts from `results.json` are printed only in range; any other failure is one line and exit 2; the page has a size limit; ungraded trials are counted in their column and an unavailable condition has its row; the text every trial opens with is printed only for this tool's prompt version; `tasks` does not write beside an old page.


On the local DKAN test site, 12 December 2026: a scripted run of 18 questions in four conditions with `--trace`, then `trace`: 72 trials on the page, both files mode 0600, the non-public dataset in neither.

The second audit's changes: the MCP client's cleaning runs before and after the redactor's (a credential taken out of the middle of a text could join two parts of an id); an address is found case-blind, with any scheme, to the next white space, and what closes a sentence after it is left; `name=value` credentials in a path or fragment are taken (`Redactor.data`); the hidden-character rule no longer depends on the interpreter's Unicode table and names the ignorable characters that are not format characters; the page marks a hidden character and takes none out; `cut` names the members that were cut and the page marks those; a value that is not text is cleaned once more whole (a number can be a secret) and says when items were left out; the reader refuses a member no entry has, a question whose text differs between its trials, and a trial with no end.
