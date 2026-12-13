# A model's reply is waited for up to the request's own limit

Found on 13 December 2026 by the first `tasks` run with a real model (a local one, over the OpenAI wire format): 13 of 27 model requests ended `provider-error (network)` at 10 s. `docs/tasks.md` gives a model request 60 seconds (`ModelLimits.call_seconds`), but the connection is made with the fetcher's `io_timeout` (10 s) as the limit of every socket operation, and a model that is not streaming sends nothing until its reply is whole. Any reply that takes more than 10 s fails, local or hosted. The tests never set a delay between the two limits. Tier: Full (the fetcher, the model path). Driver: claude-fable-5-2.

## What changes

1. `Fetcher._model_send`: once the request is written whole (`hop.sent`), the socket's limit for a single read becomes the time left of the call (`deadline`), not `io_timeout`. If no time is left by then, or the watchdog has fired, it is a `deadline` and nothing is set. Connecting, the TLS handshake and writing the request keep `io_timeout`.
2. Once a status line is read, its headers are read under `io_timeout` again; a reply's body then has the call's time left, as its start did. Where the status has settled the outcome (an error status), the body is read under `io_timeout`: the adapter uses the status alone, and a body that stalls must not cost the retry.
3. `_PinnedConnection.wait(seconds)`: sets that limit on the live socket.
4. Nothing else: the call's deadline (`call_seconds`, the run's end, an outer limit) and the watchdog that closes the socket at it are as they are; a reply that does not come by then is `deadline` (`provider-error (timeout)`), as today. A response's size cap is as it is.

## Not changed

- Portal and MCP requests: `io_timeout` as today.
- The 60 seconds, which stays a limit that is not an option.

## Tests (each fails with its change reverted)

`tests/test_model_egress.py`, with `io_timeout` 0.3 s and `call_seconds` 5 s:

- a reply after 1 s is `answered`, over TLS and plain HTTP; a body that pauses 0.5 s between its bytes is read whole;
- an error status whose body takes 8 s is `http-status` within 2 s;
- the clock passing the deadline as the request is written gives `deadline`, not an exception;
- a server that accepts the connection and never speaks TLS fails as `connection` within 2 s, not at the request's 5 s.

- a 401 status line with no header after it is `auth` within 2 s (the headers are read under the short limit once a status line is in).

The existing tests of the deadline stay as they are. Nine mutations (`mrw-*`).

## Risks

- A provider that stalls holds the run for up to 60 s a request rather than 10 s: that is the documented limit, and the run's own end still cuts it.
- The limit is set after the write: a socket that is gone raises there; inside the same `try` as the read.

## Plan review (codex `review_plan`)

3 received, 3 reproduced (the reviewer's probes, and by test here), 3 taken: the deadline is checked between the write and the new limit; an error status's body is read under the short limit; tests that the handshake keeps the short limit, with a mutation that lengthens it.

## Seen with a real model

`qwen3.8-27b` in LM Studio, four questions, four conditions, the local CKAN. Before: 14 requests answered, 13 `request-unanswered` at 10 s. After: 42 answered, 2 `deadline` at 60 s.

## Stage log

| Stage | Tests | Mutations | Reviews |
|---|---|---|---|
| the wait for a reply | `tests/test_model_egress.py`: five tests | 9 added (`mrw-*`), 9 killed | codex `review_diff`, security profile: 1 received, 1 reproduced by test, 1 fixed (headers that stall after an error status line were waited for 60 s) |

## Phase end

| Role | Received | Reproduced | Fixed | Left |
|---|---|---|---|---|
| plan-vs-diff (codex) | 1 | 1 | 1 | 0 |
| cold-read (Opus 5.5, `git archive` copy) | 5 | 4 | 1 | 3 |
| final-adversarial (Opus 5.5) | 2 | 2 | 1 | 1 |
| second-audit (Fable 5.2) | 0 | 0 | 0 | 0 |

Fixed: no floor of 1 ms that could pass a limit (no time left is a deadline); `docs/tasks.md` says the 60 s include a wait a provider asked for; `docs/reference.md` says `tasks` POSTs to the model provider with its key.

Dropped: an exception escaping where the deadline cuts a TLS handshake (cold read): not reproduced in 300 runs by the reviewer.

Left, each older than this change and in the same function:

- **A wait a provider asked for (`Retry-After`), or the backoff, is taken out of the next request's 60 s.** After `Retry-After: 40` the request that follows has 20 s; it is written, may be run and billed, and is cut as a timeout. Read at `Fetcher._model_post` (the deadline is set before the wait). Put to the owner as a follow-up before a hosted run of any size.
- **The `retry-wait` refusal cannot fire with the shipped limits** (`Retry-After` is capped at the request's 60 s): a wait of the full 60 s is slept and the request then times out unsent.
- The tests of those two record sleeps without sleeping, so neither shows.
- An error status whose body trickles faster than the short limit is read until the call's deadline (final-adversarial); as before this change.
