# Brief: a live view of a model at work

**Status: a brief, not a plan.** Written on 15 December 2026 for the session that picks this up. Nothing here is decided or built. The owner's idea, in their words: an "interactive visualization tool to let users interact with models". It is outside `PLAN.md` today; the first step is the owner's decisions below, then a stage plan in this file and a plan review (`AGENTS.md`, Full tier).

Read first: `AGENTS.md` (how work is done), `PLAN.md` (principles 1 to 4, layer 6), `docs/tasks.md` ("A trace", "What a model can and cannot do"), `phases/trace-view.md` (the static view this would grow from, and what its reviews found).

## What exists

Version 0.10.0. A task run asks a model a file of questions about one portal under four conditions and grades the answers. With `--trace` it records each trial; `trace RUN_DIR` renders the record as one static page. There is no server and nothing interactive.

| Piece | Where | What a live view would use it for |
|---|---|---|
| One trial's loop | `tasks/solver.py`, `solve()` | Asks the model, runs its tool calls from a client-owned table, counts every limit (12 replies, 8 tool calls, reply tokens). The loop to drive |
| Model interface | `tasks/model.py` (`Model.complete`, `Reply`, `Call`), `tasks/providers.py` (`Anthropic`, `OpenAICompatible`), `tasks/scripted.py` | One call returns a whole reply: no token streaming. `scripted` needs no key and no provider |
| Tool tables | `tasks/fetchtool.py` (`FetchTools`: GET on the portal's origin), `tasks/mcptool.py` (`McpTools`: a profile's capabilities) | The only things a model can do. Both go through the fetcher |
| What a model is shown | `tasks/shown.py` (`SYSTEM`, `PROMPT_VERSION`, data fields) | Client text, and portal text as labelled, quoted data |
| Recorder | `tasks/trace.py` (`Trace`: `asked`, `reply`, `ran`, `not_run`, `end`) | Already called by `solve()` at each step, with cleaning and caps. The natural event source |
| Page | `tracepage.py` (`read`, `render`) | Static HTML from `trace.jsonl`; escaping and marking of hidden characters |
| Run setup | `tasks/runner.py` (`TaskRun`), `tasks/commands.py` | Platform detection, guidance, MCP session, budgets, what closes a condition |
| Network | `fetcher.py` (`Fetcher`; model path `_model_post`) | Every request: robots, pacing, budgets, refusals, address policy, redaction |

## Rules that bind this work

From `AGENTS.md` and `PLAN.md`; none is waived by a view.

- Standard library only. No web framework, no JavaScript dependency, no outside resource in a page. A new dependency is the owner's decision.
- Every outbound request goes through `Fetcher`. A model's tools stay the client's: GET to the portal's origin under `robots.txt`, the budget, pacing and refusals; MCP calls only as a paired profile builds them.
- Portal and server text is untrusted data, to a model and to a page. A page escapes everything; the trace page has no script.
- The model key is read from the environment, sent only to the provider's address, never written, never put in a page, never accepted through a form.
- Text from a portal, a server or an exception is redacted before it is written or sent to a browser (`Trace._clean` is the pattern).
- No expected answer reaches a model or a page before a trial ends.
- Tests use the loopback server and injected resolvers; none makes an outside request. Every behaviour has a mutation in `tests/mutations.json`.
- The repository is public. No public portal is named in code, docs, fixtures, commits or pull requests; examples use the local test sites.
- Model spend and requests to a host that is not a local fixture are the owner's to approve, each time.

## Decisions the owner has to make first

1. **Scope.** A `PLAN.md` revision: what the view is for (demonstration, debugging a portal, comparing conditions) and what it is not (a hosted service is out of scope today).
2. **Live or replay.** Three sizes:
   - *Replay*: the existing page with client-side stepping through a finished trace. No server, no spend. Needs the "no script" rule of the trace page relaxed or a second page.
   - *Watch*: a local page that follows a running `tasks` run as its trace grows. A read-only local server; spend is the run's own.
   - *Ask*: the user types a question and watches one model answer it under chosen conditions. A local server that starts model requests.
3. **For "ask": graded or not.** A typed question has no established answer, so the result is a transcript, not a finding. It must not be written as a result or compared.
4. **Bounds for a session.** Tokens, seconds, portal requests, and whether prices are shown. `tasks` prints its bounds before spending; a view needs the same before the first request.
5. **Who may drive it.** Which model drives the work and which reviews it (`REVIEWERS.md` assigns seats to Claude models and codex tools, and says a reviewer never shares a context with the author). A session on another vendor's model needs the seats reassigned by the owner.

## A recommended shape, for the plan review to test

Not decided. One way that keeps the rules above:

- `opendata-agent-check live URL --provider ... --model ...`: a server on `http.server`, bound to `127.0.0.1` on a port chosen by the system, one session, stopped with the command.
- The page is served by the tool and holds its own small script; it loads nothing from elsewhere (`Content-Security-Policy: default-src 'none'` plus what the page itself needs).
- State changes are POSTs carrying a token made at start and printed in the URL the command shows. The server checks `Host` and `Origin` on every request: a page on another site, or a name rebound to loopback, starts nothing and reads nothing.
- One trial at a time runs `solve()` on a worker thread; the server relays the recorder's cleaned entries as server-sent events. A step appears when a reply or a tool result is whole.
- Bounds are fixed at the command line and shown on the page; the page cannot raise them. Nothing the browser sends becomes a tool argument, a URL or a header: it supplies the question text and picks among conditions the command allowed.
- A typed question is shown to the model as the user's question, and marked in everything written as not graded.

## Risks to design for

- **A local server is an attack surface.** Cross-site requests and DNS rebinding against loopback; a page that spends the owner's model budget. See the token and header checks above.
- **Prompt injection.** Portal text reaches a live model as it does in `tasks`. The defences are the client's (a fixed tool table, bound arguments, origin-only GET), not the prompt's. A typed question must not widen what a tool can do.
- **Disclosure.** A live page shows portal data and model text, as a trace does. A session on a non-public portal is as private as its data; the page should say so.
- **Threads.** `Fetcher` and `Trace` were written for one thread. One trial at a time, and a queue between the worker and the server, avoids sharing them.
- **No streaming.** `Model.complete` returns a whole reply within 60 seconds. Token-by-token display needs a streaming model path in `fetcher.py`: a larger, separate change.
- **Windows.** The tool has not been run there; `--mcp-command` is POSIX only.

## Trying things locally

- A stand-in portal: `python tools/fixture_portal.py dkan 8765`.
- Local sites with a sample federal catalogue: `docs/local-dkan.md`, `docs/local-ckan.md`; what each run should find: `docs/test-plan.md`.
- A scripted model spends nothing: `docs/tasks.md`, "A scripted model".
- A local model through the OpenAI wire format: `--provider openai --base-url http://localhost:1234/v1 --model-local`. Slow local models meet the 60-second limit for one request.
- An existing trace page to look at: run `tasks ... --trace` with a script, then `trace RUN_DIR`.

What real-model runs showed (`DECISIONS.md`, 13 and 14 December 2026): with no tool, models answer almost nothing; with a fetch tool and no guidance, a strong model gets everything right at about five times the input tokens of the guided condition, and small models mostly fail; guidance or an MCP server brings small models close to the strong one. That difference between conditions is what a view would make visible.

## Process notes for a new session

- One branch and one pull request for the task. Commits end with a `Co-Authored-By` line for the model that wrote them.
- Suite: `python -m unittest discover -s tests -t .`, with the system interpreter and with `.venv/bin/python` (which has `jsonschema`). About three minutes each.
- Mutations: `.venv/bin/python tools/mutation_check.py --changed REF` while working; the full run (about 50 minutes, 2,542 today) on the pull request head before a merge. It edits `src` in place: do other work in a `git worktree` while it runs.
- CI is started by hand (`gh workflow run ci --ref BRANCH`) and is required only before a release.
- Tags, GitHub releases, PyPI, new dependencies, model spend and scope changes are the owner's. Write a decision as the owner's only when they made it.

## Also open

Small, in scope, logged in `DECISIONS.md` and left: the MCP session of an unavailable `mcp` condition stays open until the run ends; a time-out during MCP setup is reported `mcp-refused`; an unreadable tool list is reported `no-capability`; a provider that answers 400 to every request is asked again each trial; a trace masks placeholder values in the tool's own guidance; `compare` of task runs does not note a target path.

Not covered by any run: DKAN under a path; Windows. Waiting on the owner: a Socrata adapter (needs a real portal), PyPI, the public case study, whether MCP tools are called for a portal under a path.
