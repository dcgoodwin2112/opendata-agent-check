# Task: a target URL with a query or a credential is refused

Asked for by the owner on 11 December 2026 (option (a) of the parked entry "A value in the target URL's query that the portal repeats"). Full tier (address policy, redaction). One stage: plan review, suite, diff review with the security profile, full mutation run.

## Seen

`check 'https://HOST/?name=VALUE'` sends the query to the portal and writes the target as `?name=REDACTED`. A portal that repeats `VALUE` in an error has it written in full (summary, item row, terminal, `results.json`). `https://user:pass@HOST/` is accepted; the credential is dropped without a word.

## Change

`netpolicy.portal_url(url)`: `parse_url(url)`, then refuse, with fixed words that repeat nothing of the URL:

- a `?` before any `#`, whatever follows it, an empty query included: "the portal URL holds a query: give the portal's address without one. A query is sent to the portal, which can repeat it in text this tool writes";
- an `@` in the authority (a user name, a password, or an empty one): "the portal URL holds a user name or password: give the address without one. This tool sends no credential".

A fragment is still discarded: it is never sent. `Fetcher.__init__` calls `portal_url` for `target_url` before anything else, so `check`, `questions` and `tasks` refuse alike, exit 2, with nothing requested and nothing written to `--out`.

## Not changed

- The `--mcp` endpoint: its query and password may be its credential, are registered as secrets, and its path can be hidden.
- `--allow-origin`: an origin; `parse_origin` already refuses a path, query or userinfo.
- URLs a portal gives (links, redirects, downloads): read and redacted as now. `Redactor.url` keeps hiding query values and userinfo.
- `compare` and `--same-sample` reading an older `results.json` whose target has `?name=REDACTED`: they read the file; they do not build a `Fetcher` from that text. To confirm in the tests.

## Cost

A portal reachable only with a query in its address (a preview token) cannot be checked. Said in the reference. Reverse: the call in `Fetcher.__init__`.

## Ledger

| # | Claim | Test |
|---|---|---|
| T1 | `portal_url` refuses a query (with a value, empty, before a fragment) and userinfo (user, user and password, empty, percent-escaped), repeats nothing of the URL, and returns what `parse_url` does otherwise: an `@` or `%3F` in a path, a `?` or `@` in a fragment | `tests/test_netpolicy.py::test_a_portal_url_holds_no_query_and_no_credential` |
| T2 | `check` (also with a missing `--same-sample` file), `questions` and `tasks` (with a missing questions file) exit 2 with the refusal, request nothing, create no `--out`, and print no planted secret | `tests/test_secrets_e2e.py::test_a_portal_url_with_a_query_or_a_credential_is_refused_and_not_repeated` |
| T3 | The planted-secret cases still run, on clean URLs | `tests/test_secrets_e2e.py::test_url_headers_body_and_arguments`, `test_error_path_prints_nothing_secret_and_writes_nothing` |
| T4 | `--same-sample` from a results file whose target was written with a query still loads | `tests/test_cli.py::test_the_sample_of_an_older_run_whose_target_had_a_query_is_still_reused` |
| T5 | A `Fetcher` and a `Run` are not built for such a URL | `tests/test_fetcher.py::test_a_fetcher_is_not_built_for_a_portal_url_with_a_query_or_a_credential`, `tests/test_run.py::Target` |
| T6 | `compare` treats `access.robots-agents` as a finding of the target page | `tests/test_compare.py::test_another_target_page_is_coverage_for_the_checks_of_that_page` |

## Done when

The suite and the full mutation run pass; README and reference say it; the parked entry is replaced by a dated decision.

## Plan review, 11 December 2026

Six findings, all taken:

1. The URL is checked in `cli.main` before `--same-sample`, a questions file or a credential variable is read; the constructor keeps its own check.
2. `Run` holds the page it asks for to the same rule.
3. The robots test that used a query keeps its path half; mutation `rg-query-dropped` is retired.
4. The planted-secret cases run on clean URLs; refusal cases stand beside them.
5. `compare`: `access.robots-agents` is of the target page (it was reported as changed between runs of different pages).
6. `@` and `?` are accepted where they are legal: a path, a fragment.
