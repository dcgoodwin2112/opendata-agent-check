# Where the tool has been run

What stands behind the tool beyond its own tests. Thin: one or two versions of each platform, one model. Every report listed was read against its request log.

## Portals

Test sites only. Runs on public portals are not listed or named here.

| Date | Portal | What ran | What it did not show |
|---|---|---|---|
| 6 December 2026 | The DKAN project's demo site | `check`, layers 1 to 4 | |
| 6 December 2026 | A stock CKAN 2.11 in Docker ([local-ckan.md](local-ckan.md)) | `check`, layers 1 to 4 | |
| 10 December 2026 | Two local DKAN installs with sample content | `check`, layers 1 to 4, complete: every check ran | |
| 10 December 2026 | A local CKAN 2.11.7 with the sample catalogue (`tools/ckan_sample.py`) | `check`, layers 1 to 4, complete | SQL (off by default on CKAN) |
| 12 December 2026 | A local DKAN 4.1 of its own, with the sample federal catalogue ([local-dkan.md](local-dkan.md)) | `check` with `--validate`, complete, in five states, and with the catalogue as DCAT-US 3.0 from `dkan_dcatus3_bridge` 1.0.5 (19 of 19 valid against the 3.0 schema); `suggest` from a run stopped at the API, its drafts applied, `check` again | A front end: dataset pages are a test module's |
| 12 December 2026 | The local CKAN 2.11.7 with the same catalogue, SQL on, the catalogue served at `/data.json` ([local-ckan.md](local-ckan.md)) | The same, and the DCAT-US and SQL checks on CKAN; a run paced by the stock `Crawl-Delay` | A DCAT-US export of CKAN's own (the proxy serves a file) |

The tool has also been run on production portals, which this page does not name. SQL and `--test-disallowed-api` have run on local installs only.

## MCP servers

| Date | Server | Transport | Result |
|---|---|---|---|
| 7 and 8 December 2026 | `dkan_mcp_server` on a local DKAN | Streamable HTTP and stdio | 25 read tools listed; a 16-call walk |
| 8 December 2026 | `ondata/ckan-mcp-server` 0.4.147 on a local CKAN | stdio | 20 tools listed; a 13-call walk |
| 10 December 2026 | Both again, over stdio, on the installs above | stdio | The same walks, complete |
| 12 December 2026 | `dkan_mcp_server` (branch `1.0.x`) on the local DKAN with the sample federal catalogue; `ckan-mcp-server` 0.4.147 on the local CKAN with the same | Streamable HTTP and stdio; stdio | The walks complete; the shipped profiles match; `mcp.robots` and the three consistency checks judged over HTTP |
| 12 December 2026 | `dkan_mcp_server` 1.0.0-alpha8 on the same DKAN | Streamable HTTP and stdio | The walk complete; the profile matches; `mcp.error-names-columns` passes (it failed on the branch before the release) |

Both generations of the protocol have been spoken to a real server: the `initialize` handshake (2025-11-25) and the stateless 2026-07-28 revision.

## Task test (layer 6)

Eleven real-model runs, 9 and 10 December 2026: one model through the Anthropic provider, on the DKAN fixture portal. Ten are written up in [validation-fixture.md](validation-fixture.md). No task run has been made on a real portal. The OpenAI wire format has met the local fake only.
