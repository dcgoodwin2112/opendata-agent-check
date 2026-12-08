# Phase 2, stage 1: the MCP path in `Fetcher`, and a client that lists

Tier: Full. Parent: `phase-2.md` (ledger C1, C2, C8, C9, C16). Protocol generation: `initialize` (2025-11-25, accepting 2025-06-18 and 2025-03-26). No CLI flag, no results section and no `tools/call` in this stage.

Status: **done.** Plan review: codex `review_plan`, 12 received (1 blocker, 10 major, 1 minor), all accepted. Stage review, three confirmation rounds and the extra testing the owner asked for (a fourth review, an independent adversarial tester): see the stage log in `phase-2.md`. The text below is as built.

## Split

| Module | Holds | Does not hold |
|---|---|---|
| `fetcher.py` | The transport: one endpoint, the method gate, policy, budgets, deadline, bounded read, the log entry | Session state, what a result means |
| `sse.py` (new) | Event-stream framing, bounded, no I/O | |
| `mcpclient.py` (new) | JSON-RPC envelopes, `initialize`, `notifications/initialized`, `tools/list` paging, the session id, answering server requests, counters | Sockets, `http.client`, URLs |

## Transport (`fetcher.py`)

- `Fetcher(..., mcp_endpoint=None, mcp_limits=None)`. The endpoint is parsed once with `netpolicy.parse_url`; `https` unless `--allow-private`. Its origin is not added to `allowed`. Each query value is registered with the redactor at construction.
- `Fetcher.mcp_channel()` returns the one `McpChannel`; a second call, or no endpoint, raises. `fetch()` still refuses every method but GET and HEAD.
- **Method gate.** `McpChannel.post(message, *, protocol_version=None, session=None, sink=None)` takes a JSON-RPC message as a dict and serialises it itself. A message with a `method` is sent only if the method is a plain `str` in `MCP_METHODS` (`initialize`, `notifications/initialized`, `tools/list`); a message without one must be a response (`id` with `result` or `error`). Anything else raises before any check that could send. `tools/call` cannot be sent through this path in this stage; stage 3 adds it behind a broker authorisation checked here. The log purpose comes from the message, never from the caller. `McpChannel.end(session, protocol_version)` sends `DELETE`. Neither takes a URL.
- `protocol_version` and `session` are the only caller-set headers: 1 to 256 characters of visible ASCII (0x21 to 0x7E), else the call raises. Serialised body at most 64 KiB.
- Headers sent: `Host`, `User-Agent`, `Accept: application/json, text/event-stream`, `Content-Type: application/json`, `Content-Length`, `Accept-Encoding: identity`, `Connection: close`, and the two above.
- **Peer.** Before the first connection succeeds, the vetted addresses are tried in order. The address that connected is pinned at that moment, before a byte is written: every later request re-resolves, requires the pinned address to be among the vetted answers, and dials only it. Otherwise `blocked-address`, nothing is sent and the channel closes; so too when the later answer holds an address that is not allowed.
- **Order of checks:** method gate, channel closed, origin stopped by a refusal, session deadline, request, message and connection budgets (a request is charged here), address vetting and the pin, pacing against the deadline, send.
- `robots.txt` is neither fetched nor consulted for this path. An origin stopped as `robots-unreachable` does not stop MCP; one stopped as `refused-earlier` does.
- **One deadline.** The session deadline is absolute from the first request and bounds resolution, pacing, connecting, writing and reading. A hop's deadline is the earlier of its own and the session's, and for a nested request the outer hop's too; a pacing wait never extends it. A wait that would pass it sends nothing. An in-flight request holds the pacing interval from the moment it is sent.
- **Responses.** Refusal signals are read first, on every status: 401, 403, 429, `Retry-After`, a challenge header, or a challenge page in an HTML body stop the origin for GET and MCP alike (a body challenge also replaces a robots-only stop, is looked for on a redirect's page and in a page that was cut short or stalled, read a piece at a time so what arrived is always scanned; a coded error or redirect page that cannot be read counts as one); outcome `refused`. Then:
  - 401 with `WWW-Authenticate`, no `Retry-After` or WAF header, and a complete body that is empty or one JSON object within 64 KiB: `auth-required`; the channel closes; the origin's authentication-answer counter (shared with GET) rises and stops the origin at the third. A cut, coded (an empty body included), failed or wrongly typed candidate is a refusal.
  - 3xx: `redirect-refused`. Nothing is followed; `Location` is not logged. The channel closes.
  - 202, or any 2xx to a notification or to a reply this client sent: `accepted`, whatever it declares or carries; at most 4 KiB of body is read and dropped.
  - `DELETE`: `ended` on 2xx, otherwise `http-status`.
  - 200 `application/json`: at most `max_message_bytes`, returned unparsed, one message; one byte more is `too-large`.
  - 200 `text/event-stream`: fed to `sse.Parser` in bounded reads. An event with empty data is framing (the priming event). An event with data is one message, bounded by `max_message_bytes` before it is handed to `sink(data) -> bool`; `True` ends the read. A stream that ends first is `stream-ended`; it is not resumed and no GET stream is opened.
  - Other statuses: `http-status`; a JSON body within the bound is returned as one message.
  - Another content type on 200, or a content coding: fixed-category error.
- A JSON-RPC error's code is kept only inside the reserved range (-32768 to -32000). Interim (1xx) responses are skipped by `http.client` and their headers are not read. The session deadline starts at the first call that passes the closed and refused checks, sent or not.
- **`McpLimits`:** `max_requests` 80 (every POST and DELETE, nested and teardown included, charged before dialling); `max_connects` 100 (each dial attempt, checked before the dial); `max_messages` 200 (each JSON body returned and each SSE event with data, checked before it reaches the client); `max_message_bytes` 1 MiB; `max_stream_bytes` 4 MiB per response body, enforced beneath HTTP framing (headers have 64 KiB of their own); `session_seconds` 300. Reaching one gives `budget` (`deadline` for a hop in progress); later calls return `budget` without a connection. `Fetcher.upper_bound()` adds `max_requests`.
- **Log entry** through `RequestLog.record`: purpose `mcp:<method>`; the endpoint as its origin and the fixed label `mcp-endpoint` (a path or query can be a credential); status, bytes, elapsed, address; response headers from an MCP allow-list (`content-type` as one of a few fixed words, `content-length`, `retry-after`, `cf-mitigated`, `x-amzn-waf-action`, each reduced by the redactor, and dropped if it repeats a session id the request or the response carried, in the form the log writes); detail from a fixed list. No exception text, body, session id or JSON-RPC content.
- `Fetcher.mcp_summary()`: requests, connects, messages, closed reason, pinned address.

## Framing (`sse.py`)

`Parser(max_event)`: `feed(bytes)` yields each dispatched event's data. Lines end in CRLF, LF or CR, across read boundaries; `data` lines join with LF; a leading byte order mark, comments and other fields are dropped; an event not closed by a blank line at end of stream is discarded; data over `max_event`, or any line over `max_event` + 16, raises.

## Client (`mcpclient.py`)

- `McpClient(channel, redactor)`. Public: `initialize()`, `list_tools()`, `close()`, `text()`, `status` (a fixed-list state), counters, the negotiated version. Raw server info and tools are returned as untrusted, transient input for stage 2 and are never logged or put in a status. No public attribute takes a method name.
- **Envelope.** Strict UTF-8 JSON object (no `NaN` or `Infinity`, no repeated key at any depth), `jsonrpc` `"2.0"`, no `method` in a JSON-body answer, an `id` equal in type and value to the one sent, exactly one of `result` (an object) and `error`. Anything else is `protocol-error`. A 202 where a response was due is `protocol-error`.
- **`initialize`:** `protocolVersion` 2025-11-25, empty `capabilities`, `clientInfo`. The answer's version must be one of the three accepted, else `unsupported-version`. `capabilities` must be an object. `Mcp-Session-Id`, when present, must be valid visible ASCII and is kept private. It is not registered with the run's redactor, where a server could choose an id that blanks the tool's own words; `text()` removes it from server text, each character as itself or as a percent escape, before the redactor runs and again after it (which catches an id hidden with invisible characters), and stage 2 writes server text only through it. `instructions`: length only. Then `notifications/initialized`, which must be acknowledged with a 2xx; only then is the client ready.
- **`list_tools`** needs readiness and a `tools` capability (else `no-tools-capability`, nothing sent). At most 10 pages and 500 tools; a cursor that is not a string of at most 1024 characters, or one already seen, ends the list incomplete.
- **Server requests** (a `method` and an `id` on the stream): counted. `ping` is answered with an empty result, anything else with error -32601, by a POST of their own; the id is echoed only if an integer below 2^53 in size or a string of at most 128 characters. At most 3 replies are attempted in a session: the first request past that, or one whose id cannot be echoed, ends the read as `budget`. A reply that is not acknowledged with a 2xx ends the outer request with the reply's failure; only accepted replies count as answered. Notifications and responses with another id are counted and ignored.
- **Session expiry:** a 404 on any request, notification or reply that carried a session id, whatever became of its body, clears the id, sends no teardown, and is terminal (`session-expired`). An invalid session id on an `initialize` stream ends it before any event is acted on. The revision's fresh `initialize` is not done in this stage: a stated limit.
- `close()` sends `DELETE` once if a session id is held and the channel is open.

## Fake (`tests/mcp_fake.py`)

A response posted by the client is answered 202; `server_request: "wait"` holds the outer result until it arrives; after `initialize`, a request or `DELETE` without the negotiated `MCP-Protocol-Version` is answered 400; switches for a priming event, CR and CRLF framing, and a session id repeated in a `Location` header.

## Tests

- C1: redirect not followed, channel closed; redirect with `Retry-After` also stops GET; endpoint on another origin than the portal; `fetch()` to the MCP origin stays off-origin; channel given once; POST unreachable through `fetch()`; `tools/call` raises with zero POSTs; resolver answer changed after initialise gives zero further sends; pre-send fallback dials in order.
- C2: one test per cap with exact dial, POST and DELETE counts at the boundary; expiry during pacing; expiry during a nested reply; never-completing stream ends on the deadline with one POST; oversized JSON and oversized event refused before parsing; a stream ended early is not retried.
- C8: sampling request refused with an error and counted; `ping` answered; the fourth request ends the read; nested refusal propagates.
- C9: secrets planted in the endpoint query (a short one under a safe key included), the session id (also repeated in `Location`), a server error message, a tool description and an exception are in neither the request log nor the client's status and counters.
- C16: a 429 on a portal GET suppresses initialise and teardown; a 429 on the MCP POST stops later GETs; a body challenge after an unreadable `robots.txt` stops MCP; `robots-unreachable` alone does not; a qualifying 401 closes the channel and leaves the origin open; the third qualifying answer across GET and MCP stops it.
- Protocol: session id sent back, paging, SSE answers with priming event, CR/LF/CRLF, multiline data, cut event discarded, boolean id rejected, missing capability, 202 for a request, unsupported version, session expiry sends nothing more.

## Decisions taken here (to `DECISIONS.md`)

1. A stop for unreadable `robots.txt` does not stop MCP traffic; a refusal does.
2. An MCP 401 with `WWW-Authenticate` is the application's answer; it counts toward the origin's shared limit of three.
3. No SSE resume, no GET stream, no fresh `initialize` after session expiry: reported, not repaired.
4. Server requests are answered on a new connection while the first stream stays open, at most 3 times.
5. The session's peer address is pinned at the first connection.
6. `notifications/initialized` is acknowledged by any 2xx (first built as 202 only; loosened by the owner).
