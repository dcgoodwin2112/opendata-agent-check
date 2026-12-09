# Phase 3, stage 6: the runner

Tier: Full. Parent: `phase-3.md` (ledger T8, T9, T10). This stage puts the pieces in order: which questions are asked, which conditions can run, in what order the trials go, and what ends a condition or the run. It adds no new way to reach a portal, a server or a model.

Status: **built.** Plan review: codex `review_plan`, 13 received (10 major, 3 minor), all accepted and folded in below. Two were shown by the reviewer's own runs (a simulated rotation with one condition closing early; a provider stub returning `retry-wait`); the rest were checked by a read at the cited lines.

## One task run (`tasks/runner.py`)

`TaskRun(run, model, questions, options)`, where `run` is a prepared `Run` (robots read, platform detected, sample taken).

**The run's time** (`--max-seconds`) starts when the `TaskRun` is made and covers admission, setup and trials. It is looked at before each admission, before each setup action and before each trial, and is given to everything that takes an end: the MCP path (`mcp_until`, set before the session is opened), each task fetch (guidance included), each model request. A request of the portal's ordinary path (admission) has no end of its own but the fetcher's per-request timeout: the run can pass its time by one such request, and no more is started. The run's preparation (`Run.prepare`) comes before the clock and is bounded by the portal budget.

### 1. Admission (portal API only, no model)

For each question, `establish` recomputes the answer through one `Source` (stage 1), so each table is read once however many questions rest on it.

| Status | When |
|---|---|
| `asked` | the answer is established and, for a generated question, its fingerprint equals the file's |
| `stale` | established, and the fingerprint differs |
| `ungradable (reason)` | not established: stage 1's reasons; `budget` when the portal budget ran out; `time` when the run's time did |

- A hand-written question is `asked`: its answer is the operator's.
- **The refusals the run already knows are carried in.** One `Refused` is shared by admission and both tool tables. It starts with what preparation saw: every sampled dataset whose metadata request was refused, each dataset's two names, and the resources the run's own probes were refused.
- After admission `portal_api_disallowed` is set by the layer 5 rule over the run's own API requests.
- **Admission can end the run.** Where it leaves the portal's budget spent or its origin stopped, or the run's time up, or no question `asked`, no trial is started and **no setup is done** (no guidance request, no MCP session): the result says why (`ended`).

### 2. Setup, then which conditions can run

Setup actions, in this order, each only if its condition was asked for and nothing has yet ruled it out: the portal's own API description (one task fetch); the MCP session (open, list). **Availability is decided after all setup, from the shared state as it then is**, so a setup action that spent the last portal request or tripped a refusal is seen by every condition it touches. One reason each, the first that applies:

| Condition | Unavailable, in this order of precedence |
|---|---|
| `alone` | never |
| `fetch` | `no-platform`; `portal-refused` (the origin stopped, `robots.txt` unread, or an address this tool refuses); `portal-budget` |
| `fetch-guided` | as `fetch`; then `no-guidance` |
| `mcp` | `no-mcp`; `no-profile`; as `fetch`; `robots-disallowed` (this client is kept from the portal's API); `mcp-refused` (the session did not open, or the list was not read; with the client's own word where it has one); `no-capability` (the tool table that would be shown is empty, whatever was approved) |

An unavailable condition has no trial and no skipped trial: it is not counted anywhere as failed. A session opened for `mcp` is closed when the run ends, whether or not `mcp` ran.

### 3. Trials, interleaved

- The order is fixed before the first trial: for attempt `a` of `N`, for question `i`, the available conditions in turn, **starting from condition `(a + i) mod C`**.
- **Before each trial the shared state is looked at again**, because a trial can change it without saying so (a fetch that took the last portal request and still answered; a server on the portal's origin whose refusal stopped the portal). Then after each trial its own outcome is read. Either can close a condition or end the run:

| Seen | Then |
|---|---|
| The run's tokens or time are spent (`limit (tokens)`, `limit (time)`, or the budget says so before a trial); the model path's request cap (`limit (model-requests)`); the model path is closed for good (a `ProviderError` marked `terminal`: authentication, a redirect, a wait this client will not make) | the run is over |
| The portal's origin stopped or its budget spent (`refused (portal)`, `limit (portal-requests)`, or the fetcher's state before a trial) | `fetch`, `fetch-guided` and `mcp` close. `alone` goes on |
| `robots.txt` found to keep this client from the API, by a fetch trial (`refused (portal-robots)` from an MCP call, or the flag before a trial) | `mcp` closes. The fetch conditions go on: other paths are theirs to ask for |
| The MCP session over (`limit (mcp-calls)`, `limit (mcp-requests)`, `refused (mcp)`, or the client no longer ready before a trial) | `mcp` closes |
| Anything else, a provider error that is not terminal included | the next trial |

- A wait the model path would not make inside one request (`retry-wait`) is a `provider-error (rate-limit)`, not a cap: capacity remains.
- **Every trial that was scheduled and not run is one `Skipped`** (question, condition, attempt, reason), with the **first** cause that ruled it out: a condition closed earlier keeps its reason when the run later ends for another.
- A closed condition is not `unavailable`: it ran, and stopped. Its completed trials count.
- **What interleaving promises:** at any moment, among the conditions that are still open, the number of trials started differs by at most one. A condition that closed has fewer, by as many as it missed. Comparisons between two conditions (stage 9) are over the question-and-attempt pairs completed in both, which this order keeps as large as the stops allow.

### Bounds and what was used

`TaskRun.bounds()`, before anything is sent: questions, conditions, attempts; trials; model requests (trials times turns times one plus retries, plus one judged call with its retries per trial once stage 7 exists); the token **allowance**; portal requests left; MCP calls and requests (their caps).

What the result reports, each beside its bound:

- **tokens recorded**, which can pass the allowance by one request's excess (stage 3): reported as recorded, and the allowance separately;
- **model requests written** (the trials' own count) and **model requests charged** to the path's cap (the path's count: a request that was charged and never written is in the second only). A scripted model has no path: its charged count is not stated;
- portal requests, MCP calls, MCP requests (setup and teardown included).

## The result (`TaskResult`)

Plain data for stage 9: per question (id, template, status, reason, recomputed fingerprint); per condition (available or its reason; closed and its reason); the trials in the order they ran; the skipped; `ended` and why; what was used; the guidance kind. No text a model, a portal or a server wrote.

## Tests

| Ledger | Test |
|---|---|
| T8 | The order for 5 questions, 4 conditions and 2 attempts is the rotation. For every cut-off point of a token allowance, and of the run's time, the open conditions' started trials differ by at most one. With `mcp` closing on its first trial and the run ending later, the other three still differ by at most one, and each skipped trial has the first cause |
| T9 | Each reason: the condition has zero trials and zero trial traffic. For a reason known without asking (`no-mcp`, `no-profile`, `no-platform`, a portal already stopped) zero setup traffic too; for one found by asking (`no-guidance`, `mcp-refused`, `no-capability`) exactly the setup and teardown it takes. Guidance that takes the last portal request, and a same-origin MCP setup whose refusal stops the portal, are seen by every condition they touch |
| T10 | Each row of the table, by outcome and by state: a fetch that takes the last portal request and answers correctly; a same-origin MCP refusal; a robots denial met by a fetch, with a later fetch to another path succeeding and zero MCP calls; a terminal provider error against one that is not; `retry-wait`. In each: nothing more is sent for what closed, and `alone` goes on where it should |
| Admission | Asked, stale and ungradable on a fixture whose data changed; a table read once for several questions; a hand-written question; a refusal seen in sampling keeps the server from being asked for that dataset; the budget spent after one question was admitted, and a file with nothing to ask: zero trials, zero setup, zero model requests |
| Time | The run's time ending during admission, before guidance, during MCP listing, and between trials |
| Bounds | On both fixtures with a scripted model: every count is at most its bound; recorded tokens against the allowance with a provider that reports more than was reserved; a charged request that was never written |
| End to end | With the scripted model on the DKAN and CKAN fixtures and their MCP fakes: all four conditions, the expected outcome for each question and condition |

## Risks

- **Closing on the first stop** can end a condition on one unlucky trial. That is the policy's cost: a refusal ends requests to that origin for the run.
- **A provider that is down** (not closed) gives one error per trial; the model path's request cap bounds it.
- **The run's time is not a hard end for admission's requests** (one request's timeout over, as said above).

## Built

`tasks/runner.py` (`TaskRun`, `Options`, `TaskResult`, `Admitted`, `Skipped`, `order`); `Fetcher.run_until`, `model_summary()`, `mcp_room()`, `portal_stop(api=)`; `ProviderError.terminal`, `Trial.terminal`; `McpTools.usable()`; `tests/test_task_runner.py` (39). Differences from the plan above:

- **One clock.** The run uses the fetcher's clock, and the fetcher holds the run's end for every portal request (`run_until`): admission's own, redirects and a `robots.txt` read for another allowed origin included. A `robots.txt` read cut by the run's end leaves the file unread, not the origin marked unreachable. So the run's time is a hard end for admission too, which the plan had said it was not.
- **Whose time a stop was.** A tool that could not make its request before the end says `tool-time`; the runner ends the run if its time is up, and otherwise closes what asks that way (the portal's pace: both fetch conditions; a server's: `mcp`). A model-side `time` always ends the run. The trial is recorded with the one word `time`.
- **A provider's pace spends no cap.** A wait longer than one request may make is refused before the request is charged; one that ends after the run does is the run's limit.
- **Before an MCP trial** the runner also asks whether the approval still stands (`usable`) and whether the path has room for a call (`mcp_room`: the grant's calls, the transport's requests, messages and connects, the session's time). A session whose opening took all there was is `unavailable (mcp-budget)`.
- **What closes on a portal stop or a late robots denial** is decided by the look at the shared state before the next trial; the trial's own outcome is not read for it (it was unreachable code once that look existed).
- **Requests are counted across every origin the portal path may reach**, for the bound and for what was used.
- The bound on model requests uses the model's own retry count.

Reviews (codex `review_diff`, security profile): stage review 4 received / 4 fixed; confirmation round 1, 4 / 4; round 2, 4 / 4. Round 2's fixes are checked by tests and mutations only.
