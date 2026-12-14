# `tasks --reply-tokens`: the most one reply may be

Asked for by the owner on 14 December 2026. In the first hosted run (`claude-sonnet-5-5`, the local CKAN) one `mcp` trial ended `limit (output-tokens)`: a reply met the fixed 4,096 tokens. The limit is already a field (`tasks.solver.Limits.max_tokens`), sent to the provider as `max_tokens`, recorded in `results.json` (`tasks.model.max_tokens`), printed in the report, and read by `compare` as part of what a model is (two runs with different values are not compared as the same). It has no option. Tier: Full (it sets what is asked of a model). Driver: claude-fable-5-2.

## What changes

1. `tasks --reply-tokens N`: default 4096; from 256 to 16384. Out of range is a usage error before any request. The top is what the reader of a reply takes: its text is read up to 100,000 characters (`tasks.model.MAX_TEXT`), which 16,384 tokens of ordinary text stay under.
2. It is passed to the run as `Options.trial.max_tokens`. Nothing else in the solver changes: a reply that meets it ends the trial as `limit (output-tokens)`, as today; each request reserves it against the run's allowance, as today.
3. `--max-tokens` (the run's allowance) must be at least `N + 5904` (today's floor of 10,000 is that sum for 4,096). It is a least value, not a promise: what a request is shown (long guidance) can need more, and the trial is then `limit (tokens)` as today.
4. The bounds line printed before a run says the reply limit (`at most N a reply`), always.
5. The judge's own limit (16 tokens a verdict) is unchanged. A scripted model takes the value and has no use for it.
6. Docs: `docs/tasks.md` (the options table; the sentence of limits that are not options loses this one).

## Not changed

- The results schema (the value is recorded where it was); `compare` (it already holds runs with different values apart: `the model` in its settings); the other limits of a trial.
- The request sent to a provider, but for the number. The OpenAI wire format sends it as `max_tokens`, as before.
- **A provider that refuses the value** answers 400, which is `provider-error (bad-request)` at every trial, as any 400 is today (a model name it does not know, the same). The run goes on to its end. Said in the docs; ending a run on repeated refusals of the request itself is a change of its own.

## Tests (each fails with its change reverted)

`tests/test_task_command.py`:

- usage errors for 255, 16385, and `--max-tokens` one under `N + 5904`, each before any request;
- runs without the option, at 256, and at 16384 with an allowance exactly at the floor: the provider fake receives that `max_tokens` in every request, `results.json` holds it, the bounds line and the report say it;
- a reply of 60,000 characters that the provider ended at the limit is `limit (output-tokens)`.

Ten mutations (`rto-*`); the two existing ones on the floor (`c9-max-tokens`, `pe-min-tokens`) still killed. The recorded output of the validation commands (`tests/fixtures_expected/validation.txt`) has the new bounds line.

## Risks

- A larger reply takes longer to make: past a request's 60 s it is a `provider-error (timeout)`. Said in the docs; the limit is not raised by default.
- A larger reservation per request: a run's allowance is refused sooner where it is small. The floor in 3 keeps one request possible.
- The estimate of spend printed with prices is of the run's allowance and does not change.

## Plan review (codex `review_plan`)

5 received, 5 reproduced (the reviewer's probes with local fakes; by reading here). Taken: the floor is described as a least value; the top of the option is 16,384, under what the reply reader takes, with a test of a long reply ended at the limit; tests at both ends and at the floor exactly. Documented and left as it is: a provider that refuses the value (a 400 at every trial), and the name the OpenAI wire format sends it under.
