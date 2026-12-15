# PortalScope repository move

15 December 2026 · Driver Codex

The owner moved the project to the PortalScope name. Update the source address
in package metadata, outgoing contact details, documentation and new reports.
Preserve the robots token, older recordings and file formats.

| Acceptance | Test |
|---|---|
| Package metadata and crawler contact agree on the new repository | `Package.test_repository_url_matches_distribution` |
| Reports link to the current checks page and its layer headings | `Documents.test_a_layer_where_a_check_did_not_pass_gives_the_address_of_its_reasons` |
| Robots handling stays compatible | `Package.test_version_is_semver_and_in_user_agent` and the existing robots tests |

## Verification

The URL test failed against the old repository address. All 1,642 tests passed
on the standalone change. A checkout search found zero old repository links.
The loopback review compared conflicting robots groups and verified all five
report anchors. No release or version change is part of this branch.

| Independent review | Received | Reproduced | Dropped |
|---|---:|---:|---:|
| Stage | 0 | 0 | 0 |
| Plan against diff | 0 | 0 | 0 |
| Cold read | 2 | 2 | 0 |
| Adversarial | 0 | 0 | 0 |

Fresh Codex reviewers covered the roles. Both cold-read findings predate the
move and are recorded in DECISIONS.md. The pull request records mutation results.
