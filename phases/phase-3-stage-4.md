# Phase 3, stage 4: the fetch tool

Tier: Full. Parent: `phase-3.md` (ledger T6). This stage gives a model its first way to cause a request: one tool, `fetch`, for the conditions `fetch` and `fetch-guided`. What it can reach is decided by a task policy inside `Fetcher`, not by the tool.

Status: **built.** Plan review: codex `review_plan`, 9 received (7 major, 2 minor), all accepted. Most were answered by making the policy smaller than first drawn: a task fetch is **one request**. It follows no redirect and discovers no `robots.txt`; those two rules remove the redirect chain, the second discovery loop, the per-hop deadline and the question of what a redirect's target may hold.

## The task policy (`fetcher.py`)

`Fetcher.fetch(url, purpose=..., task=True, until=None)`:

| Rule | How |
|---|---|
| One request | A task fetch sends at most one request. A 3xx is returned as the response it is; its `Location` is not followed. A model that wants the target asks for it, and that request is checked like any other. |
| The portal's origin only | The URL's origin must be `self.origin` itself. `--allow-origin` widens the checks' reach, not a model's. |
| GET only | `task` with any other method raises. |
| `robots.txt` already read | A task fetch never fetches `robots.txt`. The rules the run read during its preparation are applied; where none were read for the origin the fetch is `robots-unread` and nothing is requested. |
| What stops everything is said first | Before anything else: the origin stopped (a refusal, `robots.txt` out of reach) is `refused-earlier`; the origin's request budget spent is `budget`. Only then the path's own answers (`robots-disallowed`, a cached `auth-required`). So a spent budget is never reported as a path that robots disallows. |
| Pacing and budget | The shared interval for the origin; the request counts against `--max-requests` like any other. |
| The run's time | `until`, when given, bounds the request: resolution, the pacing wait, connecting and reading end by it; a wait that would pass it sends nothing. Outcome `deadline`. |
| Authentication | Marked only on the routes the adapter itself marks for its own requests, matched on the path (`Adapter.marked(target)`): DKAN's dataset item, datastore query and SQL endpoints; CKAN's `package_show`, `datastore_search` and `datastore_search_sql`. There the platform's own "authentication required" answer is `auth-required` and does not stop the origin, under the existing checks and the shared limit of three. On every other path a 401 or 403 is a refusal and stops the origin, as it would for a check. |
| Size | 256 KiB of body kept; more is flagged as cut. A body with a content coding the fetcher does not decode is flagged and never shown. |
| Log | As any portal request: the purpose, the URL after the redactor. |

## The tool (`tasks/fetchtool.py`)

Definition, client text: name `fetch`; description "Request a URL on the portal with GET and return what comes back. Only the portal's own address is requested: `<origin>`. A redirect is not followed: its target is returned."; schema: an object with one required string, `url`, and nothing else.

**Before any request** the argument is checked. A refusal is client text; the call is counted and, per stage 3, not sent back:

- `url` is the only argument: a string of 1 to 2,000 characters with no white space or control character;
- a path starting with one `/` is taken against the portal's origin; anything else must be an absolute `http` or `https` URL on that origin, with no user name and no fragment;
- the resolved URL holds none of this run's secrets: `Redactor.secrets` leaves it unchanged (registered values, and any query on a path that was closed, an MCP endpoint's, however short its credential). A legitimate filter value is not a secret and passes.

**A tool's result** (stage 3's `Result`, extended): `refusal` (client text; nothing was requested; the call is not sent back), or `note` (client text for a request that was made) with optional `data` (the untrusted part, shown as one data field and the only part counted towards the data allowance), or `stop`.

| The fetch's outcome | The model gets | The trial |
|---|---|---|
| `fetched`, text | note: `HTTP <status>`, the media type if on a fixed list else `other`, and "cut" when the body was; data: the body | goes on |
| `fetched`, a redirect | note: `HTTP <status>`, "a redirect, not followed"; data: the `Location` value (2,000 characters) | goes on |
| `fetched`, not text (media type, undecoded coding, or not UTF-8) | note: status, media word, the size in bytes; no data | goes on |
| `auth-required` | note: the portal says this needs a login | goes on |
| `robots-disallowed`, `robots-unread`, `off-origin`, `blocked-url`, `blocked-address`, `error` | refusal or note, a fixed sentence naming which | goes on |
| `budget` | nothing | `limit (portal-requests)` |
| `deadline` | nothing | `limit (time)` |
| `refused`, `refused-earlier`, `robots-unreachable` | nothing | `refused (portal)` |

- A body cut at the byte cap inside a UTF-8 character loses that character, not its preview.
- Nothing of a failed request's detail (an exception's text) is shown: fixed sentences only.

## Guidance (`fetch-guided`)

The same tool, and one more part of the first message:

- **Adapter-written (default):** `Adapter.api_guide`, a constant in each adapter: how to search datasets, read one dataset's metadata, and query a table with `limit`, `offset`, chosen columns and an equality filter. Client text, written from the adapters' own requests.
- **The portal's own (`--guidance portal`):** `Adapter.api_guidance()` makes **one task fetch** (same origin, no redirect, purpose `api-guidance`) for the portal's API description and returns its text only when it is what it should be (DKAN: a JSON object with an `openapi` string and a `paths` object; CKAN: `unsupported`). It is fetched once for the run and kept; the runner (stage 6) calls it. Shown as one data field, cut at 20,000 characters and said to be. Unsupported, or a request that did not give the document: the condition is `unavailable (no-guidance)`.
- The record says which was used (`adapter` or `portal`).
- `shown.question` takes the guidance and puts it after the question's fields; a portal's counts towards the trial's 60,000.

## Tests (ledger T6)

| Claim | Test |
|---|---|
| One request, portal's origin only | A fetch to another origin, to one on `--allow-origin`, to a private address: `off-origin` or its like, zero lookups and requests there. A redirect to each of those, and to the same origin: one request, the 3xx returned, nothing after it |
| GET | `fetch(task=True, method="HEAD")` raises; the tool has no other |
| Robots | With rules read: a disallowed path is not requested and the trial goes on. With none read: `robots-unread`, zero requests, `/robots.txt` not asked for |
| What stops everything first | Budget spent, then a robots-disallowed URL: `budget`. Origin stopped, then anything: `refused-earlier` |
| Pacing and budget | A check's request then a task fetch: the shared wait is made; the task fetch is one of the origin's count |
| The run's time | `until` in the past: nothing sent; `until` sooner than the pacing wait: nothing sent; a slow answer ends at `until` |
| Authentication | DKAN's marked route answering its own 401, CKAN's its own 403: `auth-required`, origin not stopped; the third stops it for tasks and checks alike; an unmarked API route (`package_list`) and a page: a refusal |
| Argument checks | Each bad `url` (missing, an extra argument, not a string, white space, `//host/x`, `user@`, a fragment, another origin, another scheme, a registered secret, a closed path with a query): refused with zero requests; a filter URL passes |
| What is shown | Status and media from fixed lists as client text; the body only in a data field, and only it counted; a redirect's target in a data field; a binary and an undecoded body not shown; a cut multi-byte tail; a forged label and answer line stay inside the field; history pairs the call with its result on replay, beside a refused call that is not sent back |
| Guidance | Adapter text is client text in the first message; the portal's is one data field, fetched once, validated; CKAN has none; a redirect or a non-OpenAPI answer gives none |
| End to end | With the scripted model on each fixture portal, a `row-count` question is answered by fetching the adapter's own query URL and graded correct; in CKAN a dataset page's redirect is returned and then followed by the model |

## Risks

- **A model can spend the portal's budget and trip a refusal** that ends the run for every condition. Bounded by the tool-call cap per trial and the origin's request budget; the runner's interleaving (stage 6) keeps one condition from taking it all.
- **No redirects** costs a model a tool call where a portal redirects (CKAN's id to name). The same in both fetch conditions.
- **The adapter's guide can be wrong for a portal** that differs from stock. It is labelled adapter-written in the record.

## Built

`Fetcher.fetch(task=True, until=)`; `Adapter.marked`, `api_guide`, `api_guidance`; `tasks/fetchtool.py`; `Result` with `refusal`, `note`, `data`; guidance in `shown.question`; `tests/test_task_fetch.py` (26). Differences from the plan above:

- **JSON is shown decoded and written out again, or not at all.** A body whose media type is JSON is parsed, every string (names included) has this run's secrets removed, and it is written back with each decimal as the portal wrote it. So no secret survives as an escape, and a body cut at 256 KiB is not shown: the note says to ask for less. The portal's API description is treated the same way.
- **A URL is judged as the portal will read it** as well as how it was written: the decoded path, and each query name and value decoded (`+` for a space included). A query on a closed path is refused whatever it holds.
- **A redirect's target** is resolved against the response's URL, loses its query if its path is closed, has secrets removed, and only then is cut.
- **A challenge page on a redirect** stops the origin: an unfollowed redirect's body is read for one like any other answer.
- `guidance()` takes the redactor; before `robots.txt` is read it gives none.

Reviews (codex `review_diff`, security profile): stage review 4 received / 4 fixed; confirmation round 1, 3 / 3; round 2, 2 / 2. Round 2's fixes are checked by tests and mutations only.
