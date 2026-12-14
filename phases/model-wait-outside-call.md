# A wait a provider asked for is not taken out of the request that follows

Left by the reviews of `phases/model-reply-wait.md` (13 December 2026) for a change of its own, and taken before any hosted run. `Fetcher._model_post` sets a request's deadline (`ModelLimits.call_seconds`, 60 s) and then sleeps until `not_before` (a provider's `Retry-After`, at most 60 s, or this client's backoff, at most 30 s) inside that time. After `Retry-After: 40` the request has 20 s: it is written, a provider may run and bill it, and it is cut as a timeout. Tier: Full (the fetcher, the model path). Driver: claude-fable-5-2.

## What changes

1. `_model_post`: a request's own time starts when its wait ends, by the clock as it is then (a sleep can overrun). The deadline is that time plus `call_seconds`, or the run's end (`until`) where that comes first.
2. On waking, the run's end is checked before a name is resolved or anything sent: past it, the outcome is `deadline` / `run-deadline`, not sent.
3. The refusals before a request is charged keep their meaning:
   - `deadline-before-send`: the run's end has passed;
   - `run-deadline`: the wait ends at or after the run's end (as today);
   - `retry-wait`: the wait is longer than one request's own time (`not_before - now > call_seconds`; before, `not_before >= now + call_seconds`). With the shipped limits a provider's wait is capped at 60 s, so this refuses nothing a provider may ask: it stays for limits set lower.
4. The sleep, the charge, the log and `_model_send` are as they are. One post can now take up to the wait and then 60 s; the run's end bounds both.
5. `docs/tasks.md` and the comment on `ModelLimits.call_seconds` say so, for a provider's wait and this client's backoff alike.

## Not changed

- `MODEL_RETRY_AFTER_MAX`, `MODEL_BACKOFF_MAX`, which requests are retried (`tasks/providers.py`), the backoff itself.
- Portal and MCP requests. The printed bound of model requests (it does not depend on a request's time).

## Tests (each fails with its change reverted)

`tests/test_model_egress.py`:

- with a sleep that really sleeps: a 429 with `Retry-After: 2`, `call_seconds` 2.5, then a reply that takes 1 s is `answered`;
- the run's end, set between where the request's time ended before and where it ends now, cuts a reply that comes after it: `deadline` / `run-deadline`, sent;
- on a fixed clock, a wait equal to `call_seconds` is made and the request answered;
- a sleep that overruns the run's end: `deadline` / `run-deadline`, not sent, no name resolved;
- the existing tests of `retry-wait` and of a wait that ends after the run stay as they are.

Mutations: three added (`mwo-*`), three re-synced (`me-deadline-before-send`, `me-wait-made`, `me-wait-fits`).

## Risks

- A run's worst case per request grows from 60 s to 120 s. The printed bound of model requests is unchanged; `--max-seconds` and the token allowance still end a run.
- `Timing` tests record sleeps without sleeping: with the clock not moved by a recorded sleep, the deadline now lies further ahead than the real one would. The new tests sleep for real.

## Plan review (codex `review_plan`)

4 received, 4 reproduced (the reviewer's probes on an injected clock; by test here), 4 taken: the clock is read again on waking and the run's end checked before resolving; the cut-off test puts the run's end between the old and the new deadline, and a fixed-clock test covers a wait equal to a request's time; the three older mutations are re-synced; the docs and the comment name both kinds of wait.

## Stage log

| Stage | Tests | Mutations | Reviews |
|---|---|---|---|
| the request's time after its wait | `tests/test_model_egress.py`: six tests; `tests/test_task_judge.py`: one assertion | 6 added (`mwo-*`, `judge-until`), 3 re-synced | codex `review_diff`, security profile: 1 received, 1 reproduced by test, 1 fixed (a request with no time of its own was charged and its name resolved) |

## Phase end

| Role | Received | Reproduced | Fixed | Left |
|---|---|---|---|---|
| plan-vs-diff (codex) | 1 | 1 | 1 | 0 |
| cold-read (Opus 5.5, `git archive` copy) | 6 | 6 | 3 | 3 |
| final-adversarial (Opus 5.5) | 0 | 0 | 0 | 0 |
| second-audit (Fable 5.2) | 0 | 0 | 0 | 0 |

Fixed from the cold read: a request this client cut at its own deadline no longer sets a backoff for the next (each timeout of a slow local model had the next trial wait 1, 2, 4 ... 30 s); a test and a mutation that a judge's request is bounded by the run's end; `docs/tasks.md` says a provider that asks for a longer wait ends the run.

Left:

- **A wait that ends just before the run's end is slept, and the request is then written and cut by the run's end.** Any request started near the end of a run is cut the same way; a margin for connecting would only move the line.
- **Words in `requests.jsonl`:** an unsent request refused for the run's end is `budget` / `run-deadline` before it is charged, and `deadline` / `run-deadline` after (waking late, or resolving). As before this change; `tasks` reads both as the run's time.
- **`retry-wait` cannot occur with the shipped limits** (a provider's wait is capped at a request's 60 s); it stays for limits set lower.
