# Task: the `validate` extra, and DCAT-US 3.0

Approved by the owner on 10 December 2026. One stage, Medium tier (a check), with one new optional dependency.

## What

1. **Core, no dependency.** `dcatus.declared` reads `conformsTo` as 1.1 writes it (a URL) and as 3.0 does (a `Standard` object, or a list). `catalogue.dcat-us-fields` uses the required fields of the version named. Before, a 3.0 catalogue was said to declare nothing.
2. **`--validate`** (extra `validate`: `jsonschema>=4.18,<5`). The first 20 datasets are validated against the shipped schema of the version declared; each dataset is an item with what is wrong. Refused before any request where the extra is missing.

Schemas: `src/opendata_agent_check/schema/dcat-us-1.1` (5 files) and `dcat-us-3.0` (26 files, `GSA/dcat-us` at `4996591`), each with a `NOTICE.txt`. The standard's own Catalog and Dataset examples are test data (`tests/data/dcat-us-3.0-examples`).

## Ledger

Tests in `tests/test_dcat_us.py`. Class `Validated` needs the extra and is skipped without it.

| # | Claim | Test |
|---|---|---|
| D1 | What `conformsTo` says, in every form, and what is not a known version | `test_what_a_catalogue_says_it_conforms_to` |
| D2 | A 3.0 catalogue is not said to declare nothing, and is held to 3.0's fields | `test_a_dcat_us_3_catalogue_is_not_said_to_declare_nothing` |
| D3 | 1.1, and a catalogue that names no version, are held to 1.1's fields | `test_a_version_1_1_catalogue_and_one_that_names_none_are_held_to_1_1s_fields` |
| D4 | `--validate` without the extra: exit 2, no request | `test_validation_is_refused_without_the_extra_before_any_request` |
| D5 | The shipped schemas are the ones named; the presence lists are the schemas' own | `test_the_shipped_schemas_are_the_ones_named` |
| D6 | The standard's own examples: good valid, bad invalid | `test_the_standards_own_examples` |
| D7 | A 3.0 catalogue is validated against 3.0; no value is written | `test_a_3_0_catalogue_is_validated_against_3_0` |
| D8 | 1.1: federal or non-federal by dataset; more than presence | `test_a_1_1_catalogue_is_validated_in_the_form_each_dataset_owes` |
| D9 | No known version, or not asked: nothing validated, and said | `test_nothing_is_validated_where_no_known_version_is_named` |
| D10 | Errors: field names and schema words, once each, in order; cut and counted | `test_errors_name_fields_and_the_schemas_words_and_no_value`, `test_many_errors_are_cut_and_counted` |
| D11 | A reference to a schema not shipped is not fetched and gives no verdict | `test_a_schema_that_points_elsewhere_is_not_fetched_and_gives_no_verdict` |
| D12 | The option reaches the run; 20 datasets at most | `test_the_option_reaches_the_run_from_the_command_line`, `test_only_the_first_twenty_datasets_are_validated` |
| D13 | Importing the package never imports the dependency | `tests/test_package.py`, `test_core_imports_only_standard_library` |

## Done when

The suite passes with and without the extra; the full mutation run passes with it; CI has a job that installs the extra.

## Stage row

| Tests | Mutations | Reviews |
|---|---|---|
| 16 in `tests/test_dcat_us.py` (11 need the extra), 1 guard changed in `tests/test_package.py` | 46 new | diff (security) 3 / 3 taken |

Diff review: (1) what `conformsTo` says was cut at 200 characters before redaction, which could leave half a URL's credentials: it is now redacted, then bounded, as any portal text (this also covers a scheme-relative URL, which the earlier code let through); (2) a long dot-heavy address stalled the schemas' own pattern: the two keywords whose cost outgrows their input are bounded, and the first version of the bound was bypassed through `$ref` (a file that names its dialect is handed to the library's stock validator): caught by the test, fixed by loading the files without `$schema`; (3) the standard's own example catalogues name the version by title alone: recognised.
