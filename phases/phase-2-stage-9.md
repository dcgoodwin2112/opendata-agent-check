# Phase 2, stage 9: the 2026-07-28 revision

Tier: Full. Parent: `phase-2.md` (ledger C1, C2, C10 for the stateless generation). No new check and no new call: the client learns to speak to a server of the newer generation, and to tell which generation a server is.

Status: **built.**

## Sources

- The specification, revision 2026-07-28, read on 8 December 2026 with the owner's go-ahead: changelog, versioning, basic, Streamable HTTP, stdio, `server/discover`, tools, pagination, and the multi-round-trip and subscriptions patterns. Not read: `schema.ts`.
- Cross-checks, both local: the PHP SDK 0.9.0 in the owner's DKAN site (`Rev2026Codec`, `StatelessProtocol`), whose names and codes agree; and the DKAN server itself, asked by hand over loopback: `server/discover` answered 200 with `supportedVersions: ["2026-07-28"]`; `tools/list` with `resultType`, `ttlMs`, `cacheScope` and `_meta` server info; an unknown version answered 400 with `-32022` and `data.supported`.

## What the newer generation is, for this client

- **No handshake and no session.** No `initialize`, no `notifications/initialized`, no `Mcp-Session-Id`, no GET stream, no DELETE, no stream resumption.
- **Every request says who it is.** `params._meta` holds `io.modelcontextprotocol/protocolVersion` (`"2026-07-28"`), `io.modelcontextprotocol/clientCapabilities` (`{}`: this client declares none) and `io.modelcontextprotocol/clientInfo` (name and version).
- **Streamable HTTP headers on every POST:** `MCP-Protocol-Version` (equal to the `_meta` version), `Mcp-Method` (the method), and for `tools/call` `Mcp-Name` (the tool's name). `Accept` and `Content-Type` as before.
- **`server/discover`** (optional for a client): `supportedVersions`, `capabilities`, optional `instructions`, server info under `_meta`.
- **Results carry `resultType`:** `complete`, or on `tools/call` `input_required` (the server asks the client for input before it will finish).
- **Errors:** `-32022` unsupported version (HTTP 400, `data.supported`), `-32020` header mismatch, `-32021` missing client capability.
- **`notifications/tools/list_changed`** is delivered only on a `subscriptions/listen` stream.
- stdio: the same messages, one per line, no headers.

## Which generation: the probe

`McpClient.initialize()` keeps its name and becomes "open": **one `server/discover` in the newer form first**, then:

| The probe's answer | Taken as | Next |
|---|---|---|
| A result that is an object with a `supportedVersions` list holding `2026-07-28` | newer generation | ready; no further request |
| JSON-RPC error `-32022` whose `data.supported` holds a revision this client speaks by handshake (2025-11-25, 2025-06-18, 2025-03-26) | a server that knows the newer form and does not serve it | the handshake, offering the newest such revision |
| `-32022` with nothing this client speaks; `-32020`; `-32021` | newer generation, unusable | `unsupported-version` / `protocol-error`; no fallback |
| A refusal, an authentication demand, a blocked address, the budget or the session deadline | what it is | stop: nothing more is sent (C16 unchanged) |
| Anything else: another JSON-RPC error (`-32601`, `-32602`, `-32600`), an HTTP 400, 404 or 405 with a body that is not one of the above, a result without `supportedVersions`, a malformed answer | older generation | the handshake, as before this stage |
| stdio only: no answer within the probe's wait | older generation | the handshake, on the same program |

The fallback is not keyed to one error code (the specification forbids that). **The probe is a request like any other:** through the gate (`server/discover` joins the listed methods), on the vetted address, logged, and charged to the MCP request budget, so a fallback costs one request of the 80 (C2). The generation found is kept for the session and reported (C10).

**The probe's wait on stdio** is the I/O timeout, capped at 5 s, and does not stop the program (every other failed read does): the channel's `post` takes `probe=True` for this one message. A late answer to the probe is an unexpected response, counted and ignored.

## The newer generation in use

- `tools/list` and `tools/call` carry `_meta`; no notification is sent; `close()` sends nothing over HTTP (there is no session) and stops a stdio program as before.
- **The gate.** A `tools/call` is still only the grant's ticket, once. With `_meta` in `params`, the gate compares `params` **without `_meta`** against the ticket, member for member, and requires `_meta` to be exactly the client's three members with fixed values (a version this tool speaks, `{}`, and this tool's name and version): nothing else rides in `_meta`. `server/discover`, `tools/list` and `initialize` are the only other methods; `_meta` is allowed on them in the same fixed form and nowhere else.
- **Headers are the fetcher's, from the message it has just gated:** when the gated message carries the newer `_meta`, `Mcp-Method` is its method and, for `tools/call`, `Mcp-Name` is `params.name`. Both pass the existing header-value pattern; a tool name is 1 to 64 of `[A-Za-z0-9_.-]` by the profile's own rule, so the Base64 form is never needed. `MCP-Protocol-Version` is set from the same message, so header and body cannot disagree.
- **`resultType`.** Absent or `complete`: as now. On `tools/list`, anything else is a protocol error. On `tools/call`, `input_required` (or any other value) is **a call that could not complete**: counted, never answered or retried (this client declared no capability and holds no input to give), and judged by the walk as an answer that could not be read, a `fail` for that step. It does not end the session.
- **A request from the server on a response stream** has no place in this generation: counted, not answered.
- **Parameters mirrored to headers (`x-mcp-header`)** are not supported: a bound argument whose schema carries that keyword is already refused by the profile loader (an unenforced keyword), so such a tool cannot be approved. Stated in the README.
- **List changes are not seen in this generation** (no subscription is opened): the approval stands for the session. Stated limit; the session is short and the tool list was read moments before.

## Reporting (C10)

`mcp.connect` evidence gains `generation` (`stateless` or `handshake`) and `probe` (`answered`, `unsupported-version`, `fell-back`); `protocol_version` is `2026-07-28` for the newer one. `results.mcp.client.protocol_version` already takes a revision; the schema's list gains the new one. No session is issued and `teardown` is null. The report's MCP line names the revision. `compare`: two runs against one endpoint in different generations are a coverage difference (the checks ran over another protocol).

## Tests (`tests/test_mcp_stateless.py`)

The fake (`tests/mcp_fake.py`) learns the newer generation behind a switch (`modern`: serve only 2026-07-28; `both`: also the handshake), validating as the real server does: `_meta` required (`-32602`/400 without it), header and body versions equal (`-32020`), `Mcp-Method` equal to the method, `Mcp-Name` on `tools/call`, `-32022` for another version, no session header issued, GET and DELETE 405.

- **C10:** against a modern fake: ready after one request; the listing and the full walk table (16 calls) with every request carrying the three `_meta` members and the right headers, asserted on what the fake received; no `initialize`, no notification, no DELETE; evidence says `stateless`.
- **Fallback:** against the existing (older) fake: one probe, then the handshake; findings as before; evidence says `handshake`, `fell-back`; the probe is in the request count. Each row of the table above, including a `-32022` that offers 2025-11-25, one that offers nothing usable, a 404 with an HTML body, a result with no `supportedVersions`, and over stdio a program that never answers the probe (the handshake follows on the same program, which is not stopped) and one whose late probe answer arrives during the handshake.
- **C2:** with a request budget of 1 the probe is the only request and the handshake is not sent; a refusal or 401 on the probe sends nothing more and stops the origin as before.
- **C1:** the probe and every newer-generation request go to the paired endpoint at its vetted address; a redirect on the probe is refused, not followed, and is not a reason to fall back.
- **The gate:** `tools/call` with extra `_meta` members, another version, capabilities other than `{}`, `_meta` on a ticket whose `params` differ, a forged call: none is sent. `server/discover` with arguments is not sent.
- **Headers:** `Mcp-Name` is the ticket's tool; a header cannot disagree with the body (there is no way to pass one in).
- **`input_required`:** a tool that answers so gives a failing step, is counted, nothing is retried, and the walk goes on.
- **Secrets and results:** results validate; nothing of `instructions` or server info is written but lengths.
- **Smoke:** the local DKAN server in the newer generation over HTTP (the shipped profile, 16 calls), and the CKAN server over stdio, which must fall back.

## Plan review

Codex `review_plan`: 10 received (7 major, 3 minor), 10 accepted. They change the text above as follows.

- **The probe is classified by its own code, before any client or approval state changes.** It does not go through the client's ordinary request path, which ends the session and lapses the approval on an error. The fetcher keeps the JSON body of an HTTP 400 to the probe (within the message cap) so `-32022` can be read; a body over the cap is `too-large`, which is terminal.
- **Fallback is permitted for an enumerated set and nothing else:** an id-matched JSON-RPC error that is not `-32020`/`-32021`/`-32022`; an id-matched result that is not a discovery result; HTTP 400, 404 or 405 whose body is absent, not JSON-RPC, or such an error; and on stdio the probe's own wait running out. A refusal, an authentication demand, a redirect, a blocked address, a budget, the hop or session deadline, a receive limit, a broken stream, the program ending or a write failure are terminal: nothing more is sent.
- **A discovery result is validated whole before `ready`:** `supportedVersions` a list of strings holding `2026-07-28`, `capabilities` an object (a server with no `tools` capability is ready and then lists no tools, as now). The right version with malformed capabilities is a protocol error, terminal. `error.data.supported` must be a list of strings or the `-32022` is unusable.
- **Server requests are counted and never answered from the moment the probe is sent, and throughout the newer generation.** The bounded reply handler is kept for the handshake and the older generation only.
- **The stdio probe has one absolute cutoff** (the I/O timeout capped at 5 s, never past the hop or session deadline), its own recoverable outcome, and unrelated frames do not extend it. Reaching the session deadline first is terminal.
- **Request shapes are per generation.** The newer `_meta` is exactly three members with the one revision `2026-07-28`, allowed on `server/discover`, `tools/list` and `tools/call` only, never on `initialize` or a notification. A message with it is sent with no session and with headers derived from that same message; the channel refuses a session id or another version alongside it.
- **Unsolicited `list_changed` notices keep their effect in both generations** (on a response stream, in a stream's tail, or read by the stdio reader): the approval lapses. The newer generation simply opens no subscription, so none is expected. The text above ("the approval stands") is withdrawn.
- **`input_required` is its own outcome:** the call is answered and did not complete; the step is a `fail` whatever kind it is (an expected-error probe does not pass on it, a wrong-column step is not left unjudged), and the walk goes on.
- A qualifying 401 on the probe closes the MCP channel and is tested apart from an origin-wide refusal; both send nothing more.
- `teardown` is null for stateless HTTP; a stdio program's cleanup outcome is kept.

## As built: differences from the plan

- **`--mcp-generation auto|handshake|stateless`** (default `auto`), not in the plan. `auto` is the probe and fallback above; `handshake` sends no discovery request and speaks the older generation only; `stateless` speaks the newer only and ends the session if the server is not of it. An operator's server that misbehaves on an unknown method has a way round the probe. It also keeps the suites of stages 1 to 8, which assert the handshake's exact request sequences, on the `handshake` setting (`tests/__init__.py`); `tests/test_mcp_stateless.py` sets `auto` and covers the probe, the fallback and the newer generation.
- **The gate spends a ticket on any `tools/call` attempt** before it looks at the metadata, as before this stage: a call refused for its `_meta` cannot be sent again with the right one.
- **`incomplete` is not in the results' client section:** that section is a snapshot taken after the handshake, before the walk. A call the server would not finish shows as a failing row of its finding and in the walk's count of answers read.
- `mcp.client` gains `generation` and `probe`; `protocol_version` may be `2026-07-28`. `compare` notes two runs that spoke different generations as a coverage difference.

## Smoke

With the owner's go-ahead, 8 December 2026, `auto`:

| Server | Transport | Generation found | Requests | Calls | Findings |
|---|---|---|---|---|---|
| `dkan_mcp_server` | Streamable HTTP | stateless, 2026-07-28 (probe answered) | 18: discovery, the list, 16 calls; no session, nothing to end | 16 | as in the older generation |
| `dkan_mcp_server` | stdio (`ddev drush mcp:server 0`) | stateless, 2026-07-28 | 18 | 16 | as before; the program exited |
| `ckan-mcp-server` 0.4.147 | stdio | handshake, 2025-11-25: it answered the probe with a JSON-RPC error and the handshake followed on the same program | 17 | 13 | as before |

All three were repeated on the final code after confirmation 3, with the same results. A first attempt at all three failed for a reason outside the tool: both local sites timed out on TLS at once (the machine was busy). In that run the CKAN profile's search was withheld (`portal-not-requested`), since the portal itself could not be reached: stage 7's rule, seen working.

## Tests

`tests/test_mcp_stateless.py` (23): `Stateless`, `Probe`, `StdioProbe`, `Gate`, `InputRequired`. The fake (`tests/mcp_fake.py`) serves the newer generation behind `generation="modern"` or `"both"` and checks each request's headers against its body, as the real server does.

## Stage review

Codex, security profile: 4 received, 4 reproduced by failing test, 4 fixed: a discovery result is one that answered the request, not one carried in the body of an HTTP 400, 404 or 405 (it crashed the run); an answer that cannot be read (a content coding, a page) lets the handshake follow only on the statuses an older server gives, and a page longer than the part that was scanned ends the session (a refusal further down it cannot be ruled out); what a stream holds after the discovery answer is looked through as after any answer, so a list-change notice there ends the approval; `compare` infers the generation of a results file that predates the field from its revision.

Confirmation 1: 3 received, 3 reproduced by failing test, 3 fixed: a page that was not read to its end, or a body in a coding this client does not decode, ends the session whatever its status (only a page read whole lets the handshake follow); a list of supported revisions is taken whole (all text) or not at all; what is reported is the generation in fact spoken, so a probe that failed with no handshake sent reports neither.

Confirmation 2: 3 received, 3 reproduced by failing test, 3 fixed: a session id on an answer in the stateless generation is never sent back and is kept for redaction only, so a server that repeats it as a tool's name does not get it written (an id that is not one ends the session); a body of a type this client does not read is read to a bound, and one not seen to its end ends the session whatever its status; a reply is a reply by one test however it came (matching id, no method, exactly one of result and error).

Confirmation 3 (the cap): 3 received, 3 reproduced by failing test, 3 fixed, verified by tests and mutations only: every session id a server shows is kept for redaction (up to 8; more ends the session), so one that changes its id, on a later answer or across the fallback, gets none of them written; a discovery stream that breaks off or runs past a limit after its answer ends the session, whatever the answer was; `mcp.connect` says "answered discovery ... no handshake" for a stateless server.

No round came back clean. The findings were of two kinds: an answer to the probe that should end the check and instead let a second request go out, and something a server sends reaching the outputs. The phase-end audit should read `McpClient._discover` against the table above row by row, and `McpClient.text`.

## Stated limits

- No subscription is opened: a change to the tool list during a stateless session is seen only if the server sends the notice on a response stream.
- No client capability is declared: a tool that asks for input is a call that did not complete.
- `x-mcp-header` parameters are not supported; such a tool cannot be approved.
- A body of a type this client does not read is examined for 4 KiB; a longer one ends the check, though an older server might have sent it.
- The suites of stages 1 to 8 run on the `handshake` setting; `auto` against an older server is covered by this stage's tests and the CKAN smoke run.

## Not in this stage

Subscriptions, tasks, multi-round-trip input, `x-mcp-header`, caching by `ttlMs`, the deprecated HTTP+SSE transport. Offering the newer revision by handshake (it has none).
