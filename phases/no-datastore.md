# Task: a portal with no queryable data, and `/data.json` at the root

Approved by the owner on 10 December 2026 (items 4.1 and 4.2 of the report-wording task, and the `/data.json` recommendation). Decisions: `DECISIONS.md`, same date. One stage, Medium tier.

## Ledger

Tests are in `tests/test_no_datastore.py`.

| # | Claim | Test |
|---|---|---|
| N1 | Every sampled distribution outside the datastore: one statement, items kept, dictionary and the table checks not applicable | `test_a_portal_of_links_is_said_once_to_have_nothing_to_query` |
| N2 | Some in the datastore: counted as before, and the dictionary summary says how many were outside | `test_a_portal_with_some_data_in_the_datastore_is_counted_as_before` |
| N3 | Untested items are still counted after the statement | `test_what_was_not_tested_is_still_said_after_the_statement` |
| N4 | Metadata that does not say is not taken to say no | `test_metadata_that_does_not_say_is_not_taken_to_say_no` |
| N5 | A platform that keeps dictionaries elsewhere is unchanged | `test_a_platform_that_keeps_dictionaries_elsewhere_still_fails_for_want_of_one` |
| N6 | A catalogue at the root is found and named | `test_a_catalogue_at_the_root_of_the_host_is_found`, `test_a_catalogue_at_the_root_too_large_to_read_whole` |
| N7 | Anything else at the root is not this portal's export | `test_nothing_at_the_root_either_is_said` |
| N8 | The root is not asked for a root portal, a portal that serves its own, or a path that answered other than absent | `test_the_root_is_not_asked_where_it_could_add_nothing` |

`tests/fixtures_expected/ckan.json`: two `api.dictionary` items move from `fail` to `not-applicable`. `tests/test_base_path.py`: the CKAN fixture under a path sends one more request.
