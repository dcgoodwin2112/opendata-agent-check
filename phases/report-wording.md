# Task: report wording from the first production CKAN run

Asked for by the owner on 10 December 2026, after their run on `https://open.canada.ca/data/` (`--interval 20 --sample 20 --allow-origin https://search.open.canada.ca`; 73 log lines, 55 sent). The run is sound; three summaries misdescribe it. Not a phase of `PLAN.md`; one stage with the usual gate (plan review, suite, diff review, full mutation run).

## 1. `api.download`: a summary that claims a read

**Seen:** "0 of 2 sampled downloads answered a read of their first kilobyte", where no download was requested: both failures were plain `http` links on an `https` portal, decided from the metadata.

**Change** (`checks/api.py`, `_download_summary`): downloads judged by a request are counted apart from those failed on the URL in the metadata.

- "P of N sampled downloads answered a read of their first kilobyte.": N is the passes and failures that came of a request.
- "K more failed on the URL in the metadata alone (a plain http on an https portal; b not http or https)." follows where K is not 0.
- With N at 0: "No sampled download was judged by a request. K failed on the URL in the metadata alone (...)."
- With no download URL in the sample: "No sampled dataset has a distribution with a download URL."

The count that could not be tested (a refusal, another origin) is added by `add()`, as now. The finding's status is unchanged.

## 2. A URL of another scheme

**Seen:** four `ftp://` download URLs, each "only http and https URLs are requested; include the scheme, for example https://".

**Change:**

- `netpolicy.other_scheme(url)`: the scheme, lower case, of text written `scheme://` (a letter, then letters, digits, `+`, `-`, `.`) that is not `http` or `https`; `None` otherwise, and for text `parse_url` refuses for its characters. Over 20 characters: "another scheme".
- `parse_url` asks it first: "only http and https URLs are requested: this one is ftp". The old words stay for the rest.
- `api.download`: such a download URL is a `fail`, not requested and not logged, as a plain `http` link on an `https` portal is.

## 3. Access findings that do not say which page they read

**Seen:** the target redirected to an allowed second origin; `access.home`, `access.api-link` and `access.markdown` judged that page and said "the page at the target URL".

**Change** (`checks/access.py`, `_page_read`), from the final URL of the response each finding read:

- On the target's origin and under the target's path (anywhere, for a target at the root): as today, byte for byte.
- On another origin: "The page the target URL redirects to ...", then " It is on ORIGIN, another origin."
- On the target's origin outside the target's path: the same subject, then " It is on the same origin, outside the target's path." No URL: a path a redirect wrote can be a link that grants access (diff review).

Every branch of `access.api-link` that had a response, and `access.markdown`, gain `final_url` in evidence. A path the redactor would change is written `ORIGIN/REDACTED`. No schema change: evidence is an open object.

## 4. A portal with no queryable data

Written up in `DECISIONS.md` as options for the owner. No behaviour changes.

## Also

- `.gitignore`: `results-*/`.
- `DECISIONS.md`: the parked 0.5.0 entry (the owner tagged `v0.5.0` on 10 December 2026).
- README: `api.download` row.

## Ledger

Tests are in `tests/test_report_wording.py`.

| # | Claim | Test |
|---|---|---|
| W1 | Nothing requested is never "answered a read" | `test_nothing_requested_is_not_said_to_have_gone_unanswered` |
| W2 | Requested and unrequested failures are counted apart; an untested or refused download is counted after both | `test_requested_and_unrequested_failures_are_counted_apart`, `test_an_untested_download_is_counted_after_both`, `test_a_download_the_portal_refused_was_requested_and_is_not_a_failure_of_the_metadata` |
| W3 | All answering reads as before; no download URL at all | `test_every_download_answering_reads_as_it_did`, `test_no_download_url_at_all` |
| W4 | `other_scheme` | `test_a_scheme_is_read_from_the_text_as_written` |
| W5 | `parse_url` messages | `test_the_refusal_names_the_scheme_or_asks_for_one` |
| W6 | An `ftp` download fails without a request or a log line | `test_a_download_of_another_scheme_fails_on_the_metadata_and_is_not_logged` |
| W7 | A page on another origin is named, by each finding's own response, in every branch | `test_a_page_on_another_origin_is_named_by_each_finding_that_read_it`, `test_each_finding_says_where_its_own_request_led`, `test_a_page_elsewhere_that_was_not_read_for_links_is_still_named` |
| W8 | A page off the target's path is named; a secret in its path is not written; a long URL does not push out the finding | `test_a_page_outside_the_targets_path_is_named_by_its_url`, `test_a_path_the_redactor_would_change_is_not_written`, `test_a_long_url_does_not_push_out_what_was_found` |
| W9 | At or under the target: as today | `test_a_page_at_or_under_the_target_is_not_named` |

## Done when

The suite and the full mutation run pass; item 4 is written up.

## Plan review, 10 December 2026

Seven findings, all taken:

1. The denominator is downloads judged by a request, and is no longer called "requested": a refused download was requested and is not in it.
2. A credential behind a percent-encoded name in a redirect path passed `Redactor.url`: the final URL is written whole or not at all.
3. Wording for one failure, for none, and for a sample with no download URL.
4. `other_scheme` reads the text as written and shares `parse_url`'s refusal of characters; `parse_url` asks it before `urlsplit`.
5. What was found comes first and where it was read after, with the URL bounded.
6. The change of an `ftp` item from `not-tested` to `fail` is recorded with its effects on completeness and `compare` (`DECISIONS.md`). No before-and-after `compare` test was added.
7. Each finding uses its own response; the branches of `access.api-link` that read no markup are covered.

## Stage row

| Tests | Mutations | Reviews |
|---|---|---|
| 16 new (suite 1,420) | 34 new, 2 repointed | plan 7 / 7 taken; diff (security) 2 / 2 taken |

