# A model's reply is waited for up to the request's own limit

Found on 13 December 2026 by the first `tasks` run with a real model (a local one, over the OpenAI wire format): 13 of 27 model requests ended `provider-error (network)` at 10 s. `docs/tasks.md` gives a model request 60 seconds (`ModelLimits.call_seconds`), but the connection is made with the fetcher's `io_timeout` (10 s) as the limit of every socket operation, and a model that is not streaming sends nothing until its reply is whole. Any reply that takes more than 10 s fails, local or hosted. The tests never set a delay between the two limits. Tier: Full (the fetcher, the model path). Driver: claude-fable-5-2.

## What changes

1. `Fetcher._model_send`: once the request is written whole (`hop.sent`), the socket's limit for a single read becomes the time left of the call (`deadline`), not `io_timeout`. If no time is left by then, or the watchdog has fired, it is a `deadline` and nothing is set. Connecting, the TLS handshake and writing the request keep `io_timeout`.
2. Where the status has settled the outcome (an error status), the body is read under `io_timeout` again: the adapter uses the status alone, and a body that stalls must not cost the retry.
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

The existing tests of the deadline stay as they are. Six mutations (`mrw-*`).

## Risks

- A provider that stalls holds the run for up to 60 s a request rather than 10 s: that is the documented limit, and the run's own end still cuts it.
- The limit is set after the write: a socket that is gone raises there; inside the same `try` as the read.

## Plan review (codex `review_plan`)

3 received, 3 reproduced (the reviewer's probes, and by test here), 3 taken: the deadline is checked between the write and the new limit; an error status's body is read under the short limit; tests that the handshake keeps the short limit, with a mutation that lengthens it.

## Seen with a real model

`qwen3.8-27b` in LM Studio, four questions, four conditions, the local CKAN. Before: 14 requests answered, 13 `request-unanswered` at 10 s. After: 42 answered, 2 `deadline` at 60 s.
