# Phase 2, stage 6: stdio

Tier: Full. Parent: `phase-2.md` (ledger C2 and C4 for stdio, C9 stderr, C13). **This stage makes the tool start a program the operator names.**

Status: **built.** Plan review: codex `review_plan`, 11 received (7 major, 4 minor); 10 accepted and folded in below, 1 declined (see Plan review).

## What a run does after this stage

`check URL --mcp-command EXECUTABLE [--mcp-arg ARG]... [--mcp-env NAME]... [--profile FILE]`: the tool starts the program, speaks MCP to it over its standard input and output, and runs layer 5 exactly as over HTTP: list-only without a profile, the walk and the consistency findings with one. `--mcp-command` and `--mcp` exclude each other. POSIX only: on another platform the option is a usage error (process groups are how the child is cleaned up).

The README says, where the option is documented: **this runs local code with your permissions**; the tool confines what it sends to the program, not what the program does.

## Starting the program (C13)

- **No shell.** `subprocess.Popen(argv, shell=False)`. `EXECUTABLE` is an absolute path, or a bare name resolved once with `shutil.which` against the operator's `PATH` and made absolute before anything else uses it (a `PATH` with an empty or relative entry can answer with a relative path); a relative path with a separator is a usage error. The absolute path is what is started and what the command's identity is taken from. Each `--mcp-arg` is one argument, passed as given. Nothing from the portal, a profile or a server reaches `argv`.
- **Environment: an allowlist.** `PATH`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TZ`, `TMPDIR`, each only if set. `--mcp-env NAME` adds one named variable from the operator's environment (name only: a value on the command line would sit in the process list). Variables not on the list are simply not passed, credentials included. **Asking** for a name that looks like a model or cloud credential is a usage error and starts nothing; names are matched without regard to case: `ANTHROPIC_*`, `OPENAI_*`, `CLAUDE_*`, `GEMINI_*`, `GOOGLE_*`, `AWS_*`, `AZURE_*`, `GITHUB_*`, `GH_*`, `HF_*`, `HUGGING*`, and any name holding `API_KEY`, `APIKEY`, `TOKEN`, `SECRET`, `PASSWORD` or `CREDENTIAL`.
- **Working directory:** the operator's (a `drush` server needs its project). Stated in the README.
- **Its own session** (`start_new_session=True`), so the program and whatever it starts form one process group. Standard input, output and error are pipes; no other descriptor is inherited (`close_fds`).
- **Started once, by layer 5.** The program starts when the MCP check begins, after every option has been validated, never at construction. A program that exits is not started again: the session is `closed` and the remaining checks are not run.
- **Gone after the run.** The channel owns the process and has one idempotent `stop()`, which does not depend on a protocol session (stdio has none, and `McpClient.close()` ends only a session). The MCP check calls it in a `finally`, before the teardown evidence and any later finding is written; an `atexit` hook covers an exit that skips it. `stop()` closes standard input, then watches the **process group**, not the leader (`killpg(pgid, 0)`): 2 s to exit, `SIGTERM` to the group, 2 s, `SIGKILL` to the group; the leader is reaped. The reader threads are daemons and are not waited on for an end of file a grandchild may never give: the pipes are closed from this side. The outcome is recorded (`exited`, `terminated`, `killed`). Covered: every descendant that stays in the group. Not covered, and said in the README: a descendant that leaves it (`setsid`).

## Transport

A `StdioChannel` in a new `mcpstdio.py`, with the interface of `fetcher.McpChannel` (`post`, `end`, `listed`, `lapse`, `capability`, `authorise`) so `McpClient`, the walk and the consistency checks do not know which they hold. `Fetcher(mcp_command=..., mcp_env=...)` owns it as it owns the HTTP one: the grant, the request log and the summaries the checks read stay in one place.

- **One gate.** The method gate (`_mcp_gate`: the three listed methods, a response to a server's request, and the one `tools/call` whose ticket the grant has just issued) becomes one function used by both transports. C4's zero-calls assertions are repeated over stdio against what the fake recorded receiving.
- **Framing.** One JSON object per line, written as ASCII with no embedded newline. Read: a reader thread splits the child's output into lines and enforces `max_message_bytes` **before** any parsing (a longer line ends the session as `too-large`); the main thread waits on a queue with the I/O timeout and the session deadline. A line that is not a JSON object is a protocol error. Blank lines are skipped.
- **Writes are bounded too.** Standard input is non-blocking; each frame (nested replies included) is written under the earlier of the I/O timeout and the session deadline. A child that holds its input open and does not read ends the session (`deadline`); a frame cut short is never completed or retried, and the channel closes.
- **The reader charges the caps at ingestion.** Every non-blank frame counts against `max_messages` when it is framed, between calls as well as during one; the queue is bounded by that cap. Overflow, an oversized line, end of file and the deadline set a **latch** that is checked before every write, independently of what is still queued: after it is set nothing more is written.
- **A request** is written, then lines are given to the client's `sink` until it reports the answer, as an event stream's messages are. A notification or a response is written and reported `accepted`. `end` closes the program down; there is no session id and no protocol-version header.
- **A list change ends the approval before the next call is written.** The reader, having framed a line within the cap, looks at it for one thing: a `notifications/tools/list_changed` notice lapses the grant at once, under the channel's lock. A `tools/call` is gated (its ticket redeemed) and its write begun under the same lock. So the boundary is exact: a notice the reader has published before sending starts takes the ticket, and the call is not written; one still in flight is seen on that call's read, the stated limit HTTP has too. Tested with the two events forced into each order.
- **Other messages between calls stay queued** and reach the next request's `sink` in order, ahead of its answer: a server's `ping` or other request sent between calls is answered by the client's existing bounded reply handler then. Nothing is discarded unseen.
- **Standard error** is drained by its own thread so the child cannot block on it, counted in bytes, and discarded: never parsed, logged or shown (C9). Evidence: `stderr_bytes`.
- **Limits (C2),** the same `McpLimits`: messages written (`max_requests`), messages read (`max_messages`), bytes per message, `session_seconds` from the start of the program. Reaching one is `budget`, `too-large` or `deadline`, after which nothing more is written. There is no connection budget: the program is started once.
- **Request log.** One entry per message written, with the keys the walk reads (`seq`, `purpose`, `sent`, `elapsed_ms`, `bytes`, `outcome`); `sent` is set only once the whole newline-terminated frame is written, and `bytes` is the size of the **answer** (as over HTTP), not of what was written. `method` is `STDIO`, `url` is `stdio:`, no address, status or headers. No argument, payload or line of the child's output is written.

## Identity, secrets, results

- Every `--mcp-arg` value and every `--mcp-env` value is registered with the redactor before anything is emitted. The redactor skips values under six characters, so the HTTP endpoint's convention is reused for them: a label taken from the child (a tool name) or from the command (its base name) is **withheld** when it contains a supplied value of any length (`mcp_hides`).
- `results.mcp` (schema 0.3, unreleased): `transport` gains `stdio`; exactly one of `endpoint` and `command` is an object and the other null (the schema, `Results.set_mcp` and the report's MCP lines are made transport-aware together, with the HTTP cases kept as regressions); `command` holds `name` (the executable's base name, only if it is a plain word of 1 to 64 letters, digits, `_`, `.`, `-`, else null), `args` (a count), `env` (the allowlisted names passed, sorted) and `id` (sha256[:16] of the resolved path and arguments; null when any argument or the path is hidden by the redactor's rules for a token-like value).
- `mcp.connect` evidence: transport `stdio`, the teardown outcome, `stderr_bytes`. `mcp.robots`: `not-applicable`. `mcp.write-tools` says "listed by this program" in place of the HTTP wording.
- `compare` (C18): another command id, or a command against an endpoint, is a coverage difference; so is a pair where either id is withheld, as for a hidden endpoint path.

## Tests (`tests/test_mcp_stdio.py`)

The fake is `tests/mcp_fake.py` run as a script by the test interpreter; it records every line it receives to a file the test names, so "nothing more was sent" is asserted against the child's own record.

- **C13:** `argv` reaches the child unchanged (an argument holding spaces, quotes, `;` and `$(...)` arrives as one argument and nothing is executed); a bare name is resolved, a relative path refused; the child's environment is exactly the allowlist plus named extras (the fake reports its environment), with planted `ANTHROPIC_API_KEY`, `AWS_SECRET_ACCESS_KEY` and `OPENAI_API_KEY` absent; `--mcp-env ANTHROPIC_API_KEY` is a usage error and starts nothing; after a normal run, after a failed handshake, after an exception in a check and for a child that ignores `SIGTERM`, the pid and its process group are gone; a grandchild the fake starts is gone too.
- **The same findings as HTTP:** list-only and the walk's table (16 calls, same arguments) and the consistency findings against the CKAN fixture; results validate.
- **C4 over stdio:** no profile, a schema that differs, a copied tool list without the pairing, a lapse on `list_changed` (in an answer's wake and between calls): zero `tools/call` lines in the child's record, beside a positive control.
- **C2 over stdio:** each cap (`max_requests`, `max_messages`, a line over `max_message_bytes` with no newline for megabytes, a child that never answers until the deadline) ends the session with its outcome and nothing further in the child's record.
- **Framing:** a non-JSON line, a JSON array, an answer split across writes, two messages in one write, `\r\n` endings, a child that exits mid-answer, one that closes its output but stays alive.
- **C9:** secrets planted in the child's stderr, in an argument and in a passed variable appear in none of the three files or the console; megabytes of stderr do not block the run.
- **CLI and compare:** the options' usage errors; `--mcp` with `--mcp-command`; non-POSIX is a usage error (patched platform); endpoint against command is coverage.

## Plan review

Accepted (10): bounded non-blocking writes; caps charged and latched by the reader; the list-change boundary fixed by one lock; the channel owns the process and its cleanup; the group, not the leader, is watched; short supplied values are withheld from labels; results, schema and report change together; queued server requests reach the reply handler; inherited credentials are omitted silently and only a request for one is an error, with an absolute path after lookup; `sent` and `bytes` defined; withheld command ids in `compare`.

Declined (1): mapping every stdio cap to `not-tested (budget)` in `mcp.connect`. The stdio transport reports the same fixed outcomes as HTTP (`budget`, `deadline`, `too-large`) and the findings map them as stage 1 and 2 settled for HTTP; one rule for both transports. Logged in `DECISIONS.md` when the stage is built.

## As built: differences from the plan

- **The lock orders three things:** the reader's lapse on a list-change notice, the issue of a ticket (`authorise`), and its redemption at the gate **together with the write of the call**. A notice is published before a ticket is redeemed (the call is then a denial, `list-changed`, not an error) or after the call is on its way, never between.
- **The gate is the fetcher's own** (`Fetcher._mcp_gate`), called by `StdioChannel.post`: one function, not a copy.
- **`mcp.transport.kind`** is `stdio` for a program and absent for HTTP; `stderr_bytes` is beside it.
- **A command's id** is over the program's absolute path, the directory it is started in and the number of its arguments, never their text (an argument can be a code, and a digest of one can be guessed against). `compare` takes two runs as the same server only when the ids match and neither program had an argument or a variable passed by name; otherwise the difference is one of coverage ("not known to be the same").
- **A latch set by the reader between calls stops the program** at the next message, which is logged as `closed` and not written.
- `--mcp-env` has no separate name-shape check: a name that is not set is refused, which covers `A=B`.
- `subprocess` is imported by `mcpstdio.py` alone; the package test that keeps network and process modules out of the rest allows it there and nowhere else.
- No write-deadline or read-deadline mutation is listed: reverting either makes its test wait forever, which the mutation runner cannot report. Both deadlines are asserted by tests (`Caps.test_a_program_that_does_not_read`, `Caps.test_a_program_that_does_not_answer`).

## Stage review

Codex, security profile: 7 received, 7 reproduced by failing test, 7 fixed: the lock is held from the gate to the end of the write, and a ticket revoked before its use is a denial; the reader decodes a line as the client does, so a notice written with escapes is the same notice; the command id takes in no argument text; a `SIGTERM` to this process while a program runs stops the program's group first and then ends this process as terminated; the readers are told to end and the pipes closed at teardown, whoever still holds them; a read is bounded by the I/O timeout as well as the deadline, and nothing queued is taken after the deadline; a results file must name its MCP server by exactly one of endpoint and command.

Confirmation 1: 5 received, 5 reproduced by failing test, 5 fixed: the value of a `--name=value` argument is registered and withheld on its own; a `SIGTERM` that arrives while the program is being stopped lets the teardown finish and then ends this process as terminated (it deadlocked); programs with arguments are not taken as the same server by `compare`; the frame that uses up the message budget is the last one, and nothing is written after it; a frame is measured before its padding is trimmed.

Confirmation 2: 5 received, 5 reproduced by failing test, 5 fixed: the `SIGTERM` handler no longer stops the program itself (it could interrupt the code doing so): it raises into the main thread so the callers' cleanup runs, and waits while the program is being started or stopped; the reader's last word and its count are published under a lock each write takes, so a receive limit reached while a write waits stops that write; no id over a path that holds something supplied; a variable passed by name makes two programs "not known to be the same" in `compare`; an answer over stdio is recorded as `stdio`, not as an event stream.

Confirmation 3 (the cap): 5 received, 4 reproduced by failing test and fixed, verified by tests and mutations only; 1 declined: an interrupt (Ctrl-C) is held back while the program is being started, as a termination is; what the program sends is bounded in bytes as well as in frames (`max_stream_bytes` for what waits unread, and for one exchange); a command's identity counts the variables passed by name (whatever became of their names in the results) and takes in the directory the program is started in, which is fixed when the command is checked; the run's stated upper bound counts the messages to a program. Declined: sending the group's signals only while the unreaped leader still reserves the group's id. The group is signalled only after a check that it still has members; the exposure is a process-id wraparound within the microseconds between that check and the signal, and the remedy costs every run a fixed wait because a group that holds only its unreaped leader cannot be told from one with live members. Logged in `DECISIONS.md`.

No round came back clean. The phase-end audit should read `mcpstdio.py` whole, starting with the signal handling and with the two locks.

## Stated limits

- A descendant that leaves the program's process group is not stopped.
- A list change still in flight when a call is written is seen on that call's read.
- No real stdio server was run: the transport is proved against the test program only.
- `compare` can tell two programs apart by path, directory and the number of arguments and of variables passed, not by what those hold: any argument or passed variable makes them "not known to be the same".

## Tests

`tests/test_mcp_stdio.py`, with `tests/stdio_child.py` as the program (it records its own arguments, environment and every line it receives): `Starting`, `Stopping`, `Session`, `Caps`, `Approval`, `Secrets`, `WholeRun`, `Options_`.

## Not in this stage

A working directory option. Passing a value for a variable on the command line. Restarting a program. Windows. Sandboxing the program.
