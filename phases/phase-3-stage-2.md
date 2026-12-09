# Phase 3, stage 2: model egress

Tier: Full. Parent: `phase-3.md` (ledger T4). No solver, no question and no tool reaches a model in this stage: it builds the one path model traffic takes, proves its policy against a loopback fake, and puts the two provider adapters on it.

Status: **built.** Plan review: codex `review_plan`, 13 received (11 major, 2 minor), all accepted and folded in below; two were shown by the reviewer's own probes (a bare key survives when only `Bearer <key>` is registered; appending a path to a base URL with a query lands in the query), the rest checked by a read at the cited lines.

## Sources

Nothing was fetched. The two wire formats are written from the driver's knowledge of them (Anthropic Messages API, version header `2023-06-01`; the OpenAI chat-completions shape that local servers also speak) and have not been run against a provider. The fake is written by the same hand, so it cannot catch a shared misreading: the smoke run (stage 10) is the check, and until then README says the adapters are unproven.

## The target

`ModelTarget(url, headers, key=None, local=False)`, made only by `providers.target()`, validated when the `Fetcher` is built:

- **URL:** from the original string: no userinfo, no query, no fragment (a query-bearing gateway is not supported in this stage). The adapter's endpoint is appended to the base's path, never to the string.
- **Scheme and addresses.** HTTPS to public addresses by default. `local=True` (the operator's `--model-local`, stage 9) allows loopback and private addresses, and plain `http` to **loopback addresses only**. The flag is the target's own: `--allow-private` neither grants nor is granted by it, and the model's address policy is passed to the vetting code explicitly.
- **Not a host this run treats as untrusted.** The target's host must not be the portal's, an `--allow-origin` host, or the MCP endpoint's, whatever the scheme or port. One exception, for local work and the fixtures: `localhost` and the loopback literals are one machine under several names, and two services on it must differ by port. Checked again when a request is made: a target whose address turns out to be loopback is refused if its port is one this run also requests of a portal or MCP server, whatever names were used.
- **Headers:** only `x-api-key`, `anthropic-version` and `authorization`, each at most once whatever its case, values visible ASCII. Authority, `User-Agent` (the tool's own), `Content-Type`, `Content-Length`, `Accept`, `Accept-Encoding: identity` and `Connection: close` are the transport's and cannot be supplied.
- **The key** is given beside the headers so that it is registered with the redactor on its own as well as inside its header value. A key shorter than 8 characters, or with a space in it, is refused (the redactor does not hold short values; a padded key is not the one a server would echo). It is put on the wire by this path only.
- **Which key goes where** (`providers.credential`): `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` is used only for that provider's own hosted origin. With a base URL of the operator's, no key is sent unless the operator names the variable that holds one (`--model-key-env`, stage 9).

## The path (`fetcher.py`)

`Fetcher(model=target, model_limits=ModelLimits())`. `fetcher.model_channel()` gives out one `ModelChannel`, once. One method: `post(body: bytes, until=None) -> ModelHop`. No URL, method or header is the caller's.

| Rule | How |
|---|---|
| One destination | The target's URL, at a vetted address, TLS verified against the host name. At most 2 addresses are tried for one POST. |
| Budget | `max_requests` (400): every `post` that passes the checks below it counts, whether or not a byte was sent. `max_connects` (800): every dial, a failed one included. |
| Deadline | `call_seconds` (60) from the start of the `post`, or `until` (an absolute time the caller gives) if sooner, covers resolution, waiting, connect, TLS, write and read. A watchdog aborts the socket; a socket it shut is a `deadline`, not a clean end. |
| Status before body | The status and headers decide before any body is read (and a 3xx, 401 or 403 status line decides even when its headers cannot be read): 3xx is `redirect-refused` and closes the channel; 401 and 403 are `auth` and close it; a retryable status sets the not-before time. A body that then stalls or is too large does not change that outcome. |
| Retry timing | Retryable statuses: 429, 500, 502, 503, 504, 529. Each sets a not-before time: `Retry-After` when it is one header of plain seconds from 0 to 60; with no such header, 1 s doubling per consecutive failure up to 30 s. A `Retry-After` in any other form (a date, a larger number, repeated, malformed) is `rate-limited` and closes the channel. The next `post` waits out the not-before time inside its own deadline, or is blocked as `budget`. A failure with no status also backs off. |
| Sizes | Request body at most 2 MiB, refused before sending. Response headers at most 64 KiB; a 2xx body whole up to 4 MiB, any other up to 64 KiB, with the bytes read beneath `http.client` capped as well. A `Content-Encoding` other than none or `identity` is `error (unexpected-encoding)`: nothing is decoded. A body shorter than declared is `error`. Over the cap is `too-large`. |
| Log | One entry per `post`, sent or blocked: purpose `model`, `POST`, URL `<origin>/model-endpoint`, status, bytes, elapsed, the outcome and detail words, and of the response headers three **derived** values only: the media type if it is one of a fixed list (else `other`), `Content-Length` if it is a number, `Retry-After` as its seconds or `other`. Nothing a provider wrote is copied. |
| Not shared | Its own state: a provider's 429 does not stop the portal's origin, nor the reverse. The portal's pacing does not apply. |

`ModelHop`: `outcome` is one of `answered` (2xx, body whole), `http-status`, `auth`, `rate-limited`, `redirect-refused`, `too-large`, `deadline`, `error`, `blocked-address`, `budget`, `closed`; `status`; `body` (for `answered` and `http-status`); `sent` (the request was written whole); `detail` from a fixed list.

## The interface (`tasks/model.py`)

```
Model.complete(system, messages, tools, max_tokens, before=None, until=None) -> Reply(text, calls, usage, stop)
```

- `messages`: the client's own neutral list. `{"role": "user", "text"}`; `{"role": "assistant", "text", "calls": [Call]}`; `{"role": "tool", "id", "text", "error"}`. `tools`: `[{"name", "description", "schema"}]`.
- `Call(id, name, arguments)`: `arguments` is a dict, or `None` when the model's were not a JSON object.
- `Reply.usage`: `(tokens_in, tokens_out)`, or `None` when the provider gave none or nonsense. `stop`: `end`, `tool`, `length`, `other`.
- **`before`** is called before every POST, a retry included, and the POST is made only if it returns true: the runner's token reservation and run limits gate each attempt (stage 6), not each call. **`until`** is an absolute deadline no attempt outlives.
- `ProviderError(category, attempts)`: `auth`, `rate-limit`, `overloaded`, `bad-request`, `network`, `timeout`, `malformed`, `budget`. Its text is the category: nothing a provider wrote is in it. `attempts` is how many POSTs were made, so the caller can keep its estimate for each.

## The adapters (`tasks/providers.py`)

| | `anthropic` | `openai` (and compatible) |
|---|---|---|
| URL | `https://api.anthropic.com/v1/messages` | `<base>/chat/completions`; base `https://api.openai.com/v1` unless the operator gives one |
| Headers | `x-api-key`, `anthropic-version: 2023-06-01` | `Authorization: Bearer <key>`; none without a key |
| System | `system` | first message, role `system` |
| Tools | `tools: [{name, description, input_schema}]` | `tools: [{type: function, function: {name, description, parameters}}]` |
| A call in history | assistant `content` block `tool_use` | assistant `tool_calls`, arguments as a JSON string |
| A result | user `content` block `tool_result` (consecutive results in one message) | message, role `tool`, `tool_call_id` |
| Limit | `max_tokens` | `max_tokens` |
| Reply | `content` blocks `text`, `tool_use`; `stop_reason`; `usage.input_tokens`, `output_tokens` | `choices[0].message.content`, `tool_calls`; `finish_reason`; `usage.prompt_tokens`, `completion_tokens` |

- No sampling setting is sent in this stage (recorded as "not set").
- **Reading a reply trusts nothing:** JSON within the size cap; text at most 100,000 characters; at most 16 calls; a call's name 1 to 64 of `[A-Za-z0-9_-]`, its id 1 to 128 visible ASCII characters; anything else is `malformed`.
- **A reply that holds the key is `malformed`** and none of it is returned: a provider (or a gateway in front of it) that echoes the credential cannot have it carried on into a tool call, a log or a report. The key is looked for in the bytes received and in the reply as it will be used (the text joined, each call's id, name and decoded arguments, their keys included), plain or percent-escaped, by the channel that sends it: an adapter holds no key of its own. A reply that could not be sent back as history (half a surrogate pair, NaN or an infinity, arguments nested past 16) is `malformed` too.
- **Categories come from the hop:** `auth`; `rate-limited` and 429 are `rate-limit`; 500, 502, 503, 504, 529 `overloaded`; other statuses `bad-request`; `deadline` is `timeout`; `error`, `blocked-address`, `redirect-refused`, `too-large` are `network`; `budget` and `closed` are `budget`; a 2xx that does not parse is `malformed`.
- **What is tried again** (at most `retries` more times, default 2, 0 to 5) is narrower than the categories: a 429, 503 or 529 that did not close the channel (the request was turned away), and a failure where the request was **not** written whole (`sent` false, and not a policy refusal). A 500, 502 or 504 sets the wait and is not tried again: a gateway can send one after the model behind it ran and was paid. Never: a request that was written and got no status (it may have been run and billed), a 2xx too large to read, `deadline`, `blocked-address`, `redirect-refused`, `rate-limited`, `auth`, `bad-request`, `malformed`.

## Tests

`tests/provider_fake.py`: a loopback server on `tests.support.Portal` speaking both formats from a script, recording each request's path, headers and body.

| Ledger T4 | Test |
|---|---|
| The key reaches the model host and no other | One fetcher fetches from a portal, speaks to an MCP fake and posts to the provider fake: the key is in the provider's record only. A target on the portal's host, an allowed host or the MCP host is refused at construction, across schemes and ports; two loopback services on different ports are allowed |
| Which key | A custom base with the hosted key in the environment sends no key; a named variable sends that one; the hosted origin gets its own |
| Target validation | Userinfo, query, fragment, a short key, a header outside the list, a header twice in two cases, `Host` and `Content-Length`: each refused before any dial. A base with a trailing slash and a path joins correctly |
| Addresses | Opposing portal and model flags; a mixed DNS answer; a public plain-`http` target with `local`; a name that changes to a private address between two posts |
| Redirects and authentication | Each redirect, and 401 and 403, with a normal, stalled and oversized body: the outcome holds, the channel is closed, the next `post` sends nothing |
| Retry timing | `Retry-After: 2` waits 2 s; none waits 1, 2, 4; a date, 61, a repeat and nonsense are `rate-limited` and close; a wait that does not fit the deadline is blocked; a dropped connection after the request was read is not retried by the adapter, a refused connect is; every attempt is in the budget and the log |
| Limits | A trickle past the deadline; oversized headers; an oversized 2xx (no retry); a body shorter than declared; a compressed body; an oversized request (never sent); connects exhausted inside one post and across retries |
| The attempt gate | `before` returning false after the first attempt: zero further POSTs, `budget`, `attempts` is 1; `until` in the past sends nothing |
| Log and outputs | Entries hold the label URL and derived headers only; a key echoed in an error body, in `Content-Type` and in a reply appears in no output file and on neither stream |
| Adapters | Request bodies equal the expected documents for a conversation with text, calls and results; replies parse to `Reply`; each malformed reply is `malformed`; a reply holding the key is `malformed`; the categories hold |

## Risks

- **Wire formats unproven** until the smoke run (above).
- **`max_tokens` on newer OpenAI models** may need another parameter name. Found by the smoke run.
- **No query-bearing base URL** (some hosted gateways need one). Out of this stage; logged.
- **A model on a private network over plain `http`** is refused: only loopback may be unencrypted. Logged.
- **A third POST path in `Fetcher`.** It shares the vetted-address connection and nothing else with the portal and MCP paths; a mutation asserts the key's headers are written by this path only.

## Built

`fetcher.py` (the model path), `tasks/model.py`, `tasks/providers.py`; `tests/provider_fake.py`, `tests/test_model_egress.py` (50). Differences from the plan above as first written:

- The request log's `retry-after` is the seconds or `malformed` (the redactor's own word), not `other`.
- The key is registered with the redactor alone; `Bearer <key>` is covered by it.
- The connect budget is charged dial by dial and has no check before the request budget.
- `Model.complete` takes no key and no deadline of its own: the channel answers `holds_key`, and `until` is the caller's.

Reviews (codex `review_diff`, security profile): stage review 5 received / 5 fixed; confirmation round 1, 2 / 2; round 2, 4 / 4. Findings were confirmed by a failing test written for each before its fix, not by the reviewer's run (its sandbox could not bind a loopback socket). Round 2's fixes are checked by tests and mutations only: the cap on rounds is reached.
