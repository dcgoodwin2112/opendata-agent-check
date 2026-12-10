# Where the tool has been run

What stands behind the tool beyond its own tests. Thin: one or two versions of each platform, one model. Every report listed was read against its request log.

## Portals

| Date | Portal | What ran | What it did not show |
|---|---|---|---|
| 6 December 2026 | The DKAN project's demo site | `check`, layers 1 to 4 | |
| 6 December 2026 | A stock CKAN 2.11 in Docker ([local-ckan.md](local-ckan.md)) | `check`, layers 1 to 4 | |
| 10 December 2026 | A production CKAN 2.10.8 installed under a path (`https://open.canada.ca/data/`), at the 20 s between requests its `robots.txt` asks for; 21 requests | The platform found under the path; 500 datasets listed of a larger catalogue (the listing cap); 5 sampled | The page at the target URL (it redirects to an origin the run was not allowed to read); any datastore query (no sampled distribution is in the datastore); any download (all on other origins) |
| 10 December 2026 | Two local DKAN installs with sample content | `check`, layers 1 to 4, complete: every check ran | |
| 10 December 2026 | A local CKAN 2.11.7 with the sample catalogue (`tools/ckan_sample.py`) | `check`, layers 1 to 4, complete | SQL (off by default on CKAN) |

No DKAN production portal has been run. The datastore checks (row queries, paging, SQL, dictionaries) have run on local installs only.

## MCP servers

| Date | Server | Transport | Result |
|---|---|---|---|
| 7 and 8 December 2026 | `dkan_mcp_server` on a local DKAN | Streamable HTTP and stdio | 25 read tools listed; a 16-call walk |
| 8 December 2026 | `ondata/ckan-mcp-server` 0.4.147 on a local CKAN | stdio | 20 tools listed; a 13-call walk |
| 10 December 2026 | Both again, over stdio, on the installs above | stdio | The same walks, complete |

Both generations of the protocol have been spoken to a real server: the `initialize` handshake (2025-11-25) and the stateless 2026-07-28 revision.

## Task test (layer 6)

Eleven real-model runs, 9 and 10 December 2026: one model through the Anthropic provider, on the DKAN fixture portal. Ten are written up in [validation-fixture.md](validation-fixture.md). No task run has been made on a real portal. The OpenAI wire format has met the local fake only.
