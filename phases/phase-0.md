# Phase 0: shared fetcher, robots, redaction, outputs, CLI skeleton

Tier: Full. Driver: claude-fable-5-2. Branch: `phase-0`. Source: `PLAN.md`, "The shared fetcher" and the Phase 0 row.

## Goal and scope fence

Deliver the one path every later layer uses to make a request and write a result. In scope: packaging, robots parser, redaction, origin and address policy, the fetcher, the request log, the results schema and its three writers, a CLI that runs a preflight (robots, then the home page) and writes the three files.

Out of scope here: platform detection, adapters, any layer 1 to 6 check beyond the two preflight findings, MCP and model egress policies (Phase 2 and 3; the redactor's text interface is built now so they can use it), `compare`, fixtures in Docker.

## Acceptance ledger

| Id | From the plan | Test that proves it |
|---|---|---|
| A1 | Off-origin redirects blocked | `tests/test_fetcher.py::RedirectPolicy::test_off_origin_redirect_not_followed` (target server count 0) |
| A2 | Private-address redirects blocked | `RedirectPolicy::test_redirect_to_private_address_blocked`: the private origin is allow-listed and `--allow-private` is off, so only address vetting can block it; asserts the outcome is `blocked-address` with zero dials to it. Also `test_redirect_to_ip_literal_metadata_blocked` |
| A3 | RFC 9309 cases pass on Python 3.11 | `tests/test_robots.py` (all), run by CI on 3.11. The RFC's reserved-character example holds for disallow rules only (`robots.py` docstring) |
| A4 | After a challenge or 403, zero further requests to that origin | `Refusals::test_403_latches_origin`, `test_challenge_latches_origin`, `test_401_latches_origin` (server count unchanged after) |
| A5 | The same after a 429 or `Retry-After` | `Refusals::test_429_latches_origin`, `test_retry_after_any_status_latches_origin` |
| A6 | DNS rebinding cases blocked | `AddressPolicy::test_answer_changes_between_check_and_connect`, `test_mixed_public_private_answer_blocked`, `test_connects_to_vetted_address_only`, `test_tls_verified_against_host_name` |
| A7 | Planted secrets appear in no output | `tests/test_secrets_e2e.py`: secrets planted in the URL, request and response headers, a response body, a portal error and an exception; a malformed `Retry-After` and CLI arguments; none appears in `results.json`, `requests.jsonl`, `report.md`, stdout or stderr, on the normal and the error path. No secret is planted in a request header because the fetcher cannot send one: callers set only `Accept`, and `Basics::test_fetch_sends_the_fixed_client_headers` asserts the exact header set |
| A8 | The bare wheel installs and runs | CI job `wheel`: build, install into an empty venv, `opendata-agent-check --version`, and one `check` run against the loopback server |

Also asserted, from the fetcher section: robots outcomes (404/410 no rules; 5xx or unreachable stops the origin; 401/403/429 or challenge is a refusal); robots rules applied to every request and hop; budget counts every request and hop; pacing; five-redirect cap; size cap; ranged GET fallback; HTTPS only without `--allow-private`; the User-Agent cannot be overridden.

## Design

Package `src/opendata_agent_check/`, standard library only.

- `robots.py`: `parse(text) -> Rules`, `Rules.allowed(path_and_query) -> bool`. Groups for the token `opendata-agent-check`, else `*`; repeated groups merged; longest match, allow wins ties; `*` and end `$`; percent-encoding normalised as RFC 9309 section 2.2.2; first 500 KiB of the decoded body parsed, and a final line cut by that limit or by the fetcher's cap is discarded; records other than `user-agent`, `allow` and `disallow` never close a group; matching is linear (no regular expressions built from portal text).
- `redact.py`: `Redactor` with `url()`, `headers()`, `text()`, `register_secret()`. Query values redacted unless the name is on the safe list; userinfo and fragment dropped. Stored headers are an allow-list, each with a value parser, so no free text is kept: `content-type` (media type only), `content-length` and `content-range` (numbers), `content-encoding` and the challenge headers (known values or `other`), `location` (through `url()`), `retry-after` (seconds or a parsed date, else `malformed`; the latch acts on presence either way). `text()` replaces registered secrets, redacts URLs it finds, `Authorization`/cookie lines, bearer and basic tokens, and `name=value` or JSON pairs with secret-like names. Stated limit: an unmarked secret in free text cannot be recognised, so evidence fields are bounded and bodies are not written to the three files.
- `netpolicy.py`: `Origin`; `classify(address)`; `vet(addresses, allow_private)`.
  - **Canonical origin:** lower-case scheme; host lower-cased, trailing dot removed, IDNA-encoded, IP literals in `ipaddress` form; effective port (443 and 80 filled in). Operator input, request URLs and redirect targets all pass through it; the same value keys robots, budget, pacing and the latch, and supplies `Host` and the TLS name.
  - **Public address:** `is_global`, and none of loopback, private, link-local, site-local (`fec0::/10`, which `is_global` admits), reserved, multicast or unspecified; an IPv4-mapped address is judged by its IPv4 address; NAT64, 6to4 and Teredo prefixes are refused outright (`DECISIONS.md`), and are `never` when they carry a multicast or unspecified address. One non-public candidate refuses the whole answer. Multicast and unspecified are refused even with `--allow-private`. Table-driven tests.
- `fetcher.py`: `Fetcher.fetch(url, purpose=..., accept=None, max_bytes=None, ranged=False, method="GET") -> FetchResult`.
  - GET and HEAD only. Caller headers limited to `Accept` and `Range`; the User-Agent is fixed.
  - Per origin: robots fetched before the first request; request count; last-request time; stop latch (`refused`, `robots-unreachable`).
  - Per hop: URL validated, origin policy, latch, robots, budget, pacing, resolve once, vet every candidate, dial, read headers, **latch on headers** (401, 403, 429, any `Retry-After`, header challenge signals) before any body read, read at most the cap, body challenge check, log.
  - **Dialling:** the production dial takes a numeric address from the vetted answer (fallback only to other vetted candidates of the same answer) and never a host name. The `http.client` connection subclass calls it in `connect()` and keeps the URL host for `Host`, SNI and certificate verification. Tests inject at the dial (numeric address in, socket out), so the real subclass runs; one test uses the real dial with `socket.getaddrinfo` patched to fail.
  - **Deadline:** one monotonic deadline per hop covers resolution (run in a worker thread and abandoned at the deadline), connect, TLS, headers and body. A watchdog timer shuts the socket at the deadline, so a server that trickles bytes inside the inactivity timeout is still cut off. Fixtures: slow headers, slow body.
  - **Challenge signals:** at any status, including HEAD: `cf-mitigated: challenge`, `x-amzn-waf-action: challenge|captcha`. Body markers, in the first 8 KiB of an HTML body: on a non-2xx status, the vendor interstitial markers listed in `fetcher.py`; on a 2xx, only a body under 4 KiB that loads the Incapsula resource. A HEAD shows only header signals; a truncated or failed body is scanned as far as it was read; the report says so. An ordinary page that mentions a challenge does not latch (tested).
  - **Robots discovery** is its own path: it skips only the robots check and still applies URL, origin and address policy, latch, budget, pacing and the redirect cap. Rules apply to the origin that started discovery. Outcomes: 2xx parsed; 401, 403, 429, `Retry-After` or challenge is a refusal; other 4xx means no rules (RFC 9309 "unavailable"); 5xx, a network error, a blocked or exhausted redirect chain, or anything else is `robots-unreachable` and stops the origin. No page request follows a failed discovery (tested).
  - Redirects followed manually, at most five; `Location` re-enters the per-hop checks.
  - One connection per request; no cookies; proxies from the environment are not used; `Accept-Encoding: identity`, with bounded gzip decoding if the server compresses anyway.
  - Resolver, connector, clock and sleep are injectable for tests.
- `results.py`: `RequestLog` (`requests.jsonl`, one line per hop, sent or blocked), `Results` builder, `schema/results-0.1.schema.json` shipped as package data, a small validator for the subset of JSON Schema it uses, `write_report()` for `report.md` (limits of the run first).
- `cli.py`: `opendata-agent-check check URL --out DIR [--allow-origin O] [--allow-private] [--max-requests N] [--interval S] [--vantage LABEL] [--ca-file PEM]`, and `--version`. Prints the request upper bound before starting. Argument errors print a fixed message that does not echo the arguments; every other message to stdout or stderr passes through the redactor.

## Stages

Order: isolated and certain first, the fetcher after its parts, wiring last.

| Stage | Change | Tests | Risk and the check that settles it |
|---|---|---|---|
| 1 | `pyproject.toml` (setuptools backend), package skeleton, `tools/mutation_check.py`, CI workflow (3.11 to 3.14 matrix; wheel job) | `tests/test_package.py` (version, entry point); CI wheel job runs `--version` only | Backend choice affects the wheel job: settled by the CI wheel job |
| 2 | `robots.py` | `tests/test_robots.py`: RFC 9309 examples, longest match, ties, wildcards, anchors, repeated and merged groups, token case, encoding, size cap, a many-wildcard pattern in bounded time | Group and encoding edge cases: each has a named test |
| 3 | `redact.py` | `tests/test_redact.py`: URL, header and text cases; registered secrets; idempotence | Over- or under-redaction: table of inputs and expected outputs |
| 4 | `netpolicy.py`, `fetcher.py` | `tests/test_netpolicy.py`, `tests/test_fetcher.py` against a loopback `ThreadingHTTPServer` with a request counter; TLS tests with a certificate made by `openssl` at test time | Pinning must not weaken TLS: `test_tls_verified_against_host_name` uses a wrong host name against the same server and expects failure |
| 5 | `results.py`, schema, `cli.py`, `tests/test_secrets_e2e.py` | `tests/test_results.py`, `tests/test_cli.py`, the end-to-end secrets test; the CI wheel job now also runs `check` against the loopback server and asserts the three files and the packaged schema | A secret reaching a file by a path the unit tests miss: the end-to-end test greps all three files |
| 6 | `README.md` | n/a (docs) | README drifting from behaviour: read by the cold-read role |

Each stage follows the cycle in `AGENTS.md`. Stages 2 to 5 get a `stage-review` with the security profile. Phase end: `plan-vs-diff`, `cold-read`, `final-adversarial`, then `second-audit`.

## Done when

Every ledger row has its test passing in CI on 3.11; `tools/mutation_check.py` reports no survivor; the phase-end roles have run and their reproduced findings are closed; the pull request is merged.

## Stop conditions

Stop and report if: a gate cannot be met without something on the park list in `AGENTS.md`; CI cannot run; two adversarial rounds still leave a reproduced defect with no verified fix.

## Rollback

All work is on `phase-0`. Abandoning the phase is closing the pull request; `main` holds only the plan and workflow files.

## Plan review

codex `review_plan` (gpt-6.2-sol), 6 December 2026: request changes, 12 major and 1 minor, all accepted into the design above: latch on headers; site-local and embedded addresses; canonical origin; dialling by numeric address with injection at the dial; a separate robots discovery path; parser fixtures for extension records, invalid lines and truncation; defined challenge signals; CLI diagnostics redacted; parsed header values; a whole-hop deadline; A2 isolated from the origin policy; wheel job split between stages 1 and 5; security profile on every code stage. One claim checked here: `fec0::1` has `is_global` true on Python 3.15.

## Stage log

| Stage | Commit | Tests | Mutations (killed/total) | Review (received/reproduced/dropped) |
|---|---|---|---|---|
| 1 | a851c12 | 4 | 1/1 | n/a (Small) |
| 2 | 48e6263, b81858b | 34 | 14/14 | 2 / 2 / 0 |
| 3 | 5a68a18, 8c9f813 | 18 | 18/18 | 5 / 5 / 0 |
| 4 | dbec2d4, a69505f | 88 | 48/48 | 5 / 5 / 0 |
| 5 | 74619bb and the fix commit after it | 33 | 24/24 | 7 / 7 / 0 |
| 6 | 4422048 | n/a (docs) | n/a | covered by the phase-end roles |

Counts are as each stage was committed. After the phase-end fixes: 222 tests, 146 of 146 mutations killed.

## Review tally

| Role | Ran (id) | Received | Reproduced | Dropped |
|---|---|---|---|---|
| plan-review | codex gpt-6.2-sol | 13 | 13 accepted (design stage; 1 checked by command) | 0 |
| stage-review, stages 2 to 5 | codex gpt-6.2-sol | 19 | 19 | 0 |
| plan-vs-diff | codex gpt-6.2-sol | 12 deviations | 11 | 1 (a secret in a request header: the fetcher cannot send one) |
| cold-read | claude-opus-5-5, fresh, exported copy | 10 | 8 | 1 (missing LICENSE: an artefact of the export); 1 parked for the owner |
| final-adversarial | claude-opus-5-5, fresh | 10 | 10 (3 already fixed by the plan-vs-diff round) | 0 |
| second-audit | claude-fable-5-2, fresh | 10 | 10 | 0 |
| confirmation, round 1 | codex gpt-6.2-sol | 4 | 3 | 1 (repeated `100 Continue`: bounded by the read limit and the deadline) |
| confirmation, round 2 | codex gpt-6.2-sol | 2 | 2 | 0 |
| confirmation, round 3 (the cap) | codex gpt-6.2-sol | 2 | 2 | 0 |
| README trial (utility) | claude-sonnet-5-5, README only, loopback site | 4 wrong or contradicted, 10 unclear, 4 messages | fixed: the `complete` flag, console reasons, usage and scheme messages, README (local example, reasons, exit status, defaults) | left: finding id `access.home`; the usage error still does not name the bad argument, by design |

The round 3 fixes were checked by tests and mutations only; no fourth confirmation round was run (`REVIEWERS.md` caps it at three).
