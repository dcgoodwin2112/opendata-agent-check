# opendata-agent-check

Checks how well an open data portal (DKAN or CKAN) serves AI agents. Design and roadmap: [PLAN.md](PLAN.md).

**Status: 0.5.1, a pre-release covering layers 1 to 6.** The tool checks access, the catalogue, dataset pages and the data API. `--mcp` or `--mcp-command` adds an MCP server, over Streamable HTTP or stdio: its tools are listed and judged, and none is called. With `--profile`, the tools the profile approves, and only those, are called in a short walk (up to 16 calls) over the run's sample, and the first rows, totals and field names they return are compared with the portal's own API. Profiles ship for two servers, `dkan_mcp_server` and `ondata/ckan-mcp-server` 0.4.147; each was run against one local install on 8 December 2026 (the DKAN module over HTTP and stdio, the CKAN server over stdio). Both generations of the protocol are spoken: the `initialize` handshake (2025-03-26 to 2025-11-25) and the stateless 2026-07-28 revision. The task test (layer 6: `questions` and `tasks`, below) is tested with a scripted model and a local fake of both providers. Eleven real-model runs have been made (9 and 10 December 2026: one model through the Anthropic provider, the DKAN fixture portal; ten of them are written up in [docs/validation-fixture.md](docs/validation-fixture.md)); the OpenAI wire format has met the local fake only.

**Tried on two real installations so far** (6 December 2026): the DKAN project's demo site, and a stock CKAN 2.11 in Docker ([docs/local-ckan.md](docs/local-ckan.md)). Both reports were read against their request logs and matched what the servers returned. That is thin evidence: one version of each platform. Treat a `fail` on another portal as something to verify.

**One run on a production portal** (10 December 2026): `https://open.canada.ca/data/`, a CKAN 2.10.8 installed under a path, at the 20 s between requests its `robots.txt` asks for. 21 requests sent. The platform was found under `/data`, 500 datasets were listed of a catalogue that holds more (the listing cap; a count the same day gave about 48,500), and 5 were sampled. The report was read against its request log and matched it. What that run did not show: the page at the target URL (it redirects to another origin, which the run was not allowed to read), any datastore query (none of the 14 sampled distributions is in the datastore), any download (all on other origins), and anything about the catalogue past its first 500 names. No DKAN production portal has been run, and no task run has been made on a real portal.

**Stock CKAN closes its API to agents.** CKAN's shipped `robots.txt` disallows `/api/`. On a CKAN portal that keeps it, this tool reports `access.robots-api: fail` and leaves every check that needs the API `not-tested (robots-disallowed)`. It does not request what `robots.txt` disallows. An operator who wants the full report can add a `User-agent: opendata-agent-check` group that allows the API.

## Install

Python 3.11 or later. No dependencies.

```bash
pip install .
```

## Use

```bash
opendata-agent-check check https://data.example.gov/ --out results
```

For a site on your own machine or network, add `--allow-private` (without it, loopback and private addresses and plain `http` are blocked and nothing is requested):

```bash
opendata-agent-check check http://127.0.0.1:8080/ --allow-private --out results
```

A run:

1. reads `robots.txt`, then the page at the URL you gave;
2. detects the platform (one or two requests) and lists up to 500 datasets through its API;
3. picks a sample of datasets (5 by default, 3 distributions each), fixed by `--seed`;
4. runs the checks below against the portal and the sample;
5. prints each finding and writes three files to `--out`.

It first prints a ceiling on the requests the run can make (not a prediction). A default run sends about 30 to 60.

| File | Holds |
|---|---|
| `results.json` | The client, the limits of the run, the platform, the sample, each origin's state, and the findings. Schema: `schema/results-0.5.schema.json` in the installed package (`src/opendata_agent_check/` in this repository) |
| `requests.jsonl` | One line per request, sent or blocked: time, redacted URL, status, bytes, outcome |
| `report.md` | The same findings to read, with the limits of the run first |

### Findings

A finding is `pass`, `fail`, `refused`, `not-applicable` or `not-tested`. There is no score. A finding over the sample lists each dataset or distribution it looked at, by the portal's own identifier; it passes only when every one that could be tested passes, and its summary counts only those. In evidence, `null` means nothing was found.

- A dataset whose metadata could not be read is `not-tested` in every check that depends on it.
- `refused`: the portal refused this request (401, 403, 429, `Retry-After`, a challenge page). With the reason `auth-required`, the application answered that one API resource needs a login; the run carries on (see below).
- `not-tested` carries a reason:

| Reason | Meaning |
|---|---|
| `refused-earlier` | the origin already refused, so nothing more was asked of it |
| `robots-disallowed`, `robots-unreachable` | `robots.txt` forbids the request, or could not be read |
| `off-origin` | the URL is on an origin the run may not request (see `--allow-origin`) |
| `budget` | the request budget was used up |
| `blocked` | the address is not allowed (see `--allow-private`), or the URL is one the tool will not request (a path with `.`, `..`, `//` or an encoded `/`) |
| `no-platform` | the portal did not answer as DKAN or CKAN |
| `no-sample` | no dataset could be sampled |
| `mcp-not-ready` | the MCP handshake did not complete, so the server's tools were not listed |
| `missing` | a dataset or distribution that the earlier run read (`--same-sample`) now answers "not found" |
| `error` | the request failed, or something the check needs was not read |

- `run.complete` in `results.json` is false when anything was refused or not tested, or an origin stopped early. Complete does not mean passing.

### Checks

Why each check is there, and how strong the evidence for it is: [docs/checks.md](docs/checks.md).

| Layer | Check | Passes when |
|---|---|---|
| 1 Access | `access.robots` | `robots.txt` was read (a missing file counts: it forbids nothing) |
| | `access.home` | the page at the target URL answers 2xx to this client. Where a redirect the run followed led to another origin, or out of the target's path, this finding, `access.api-link` and `access.markdown` say which page was read; evidence lists rate-limit headers and a guessed edge vendor |
| | `access.api-link` | the page at the target URL, as served without JavaScript, carries a `service-desc` or `service-doc` link ([RFC 8631](https://www.rfc-editor.org/rfc/rfc8631.html)) in its `Link` header or its markup. No extra request: the home page's answer is read. An ordinary link with no such relation is not counted, nor one whose target a client without scripts cannot follow (`javascript:`, `#`, the page's own address with a fragment), nor a `Link` value with an `anchor`. Where the home page was refused, so is this. A page that answered 404 or 5xx, came in a content coding this tool does not decode, or was cut short (its markup, or a `Link` header past 16 KiB) with no link in the part read is `not-tested (error)` |
| | `access.robots-agents` | `robots.txt` disallows none of 18 published AI agent tokens from `/`, by name or through its rules for every agent |
| | `access.robots-api` | `robots.txt` allowed every API request the run set out to make, and would allow the same requests to each of the AI agent tokens. Judged last, from the run's own requests (including ones a stopped origin never received); no request is made for it. `not-tested` when a request led to an origin whose `robots.txt` was not read, or a platform probe was refused |
| | `access.llms-txt` | `/llms.txt` is a text file, not an HTML page with a success status |
| | `access.markdown` | the target page is served as `text/markdown` when asked with `Accept: text/markdown` |
| 2 Catalogue | `catalogue.native` | the platform's API lists datasets without a key |
| | `catalogue.dcat-us` | `/data.json` (under the portal's path, where it has one; if absent there, the root of the host is asked once, and a catalogue found there is the one read) is a DCAT-US catalogue. Absent is `fail` on DKAN, `not-applicable` on CKAN (where it comes from an extension) |
| | `catalogue.dcat-us-fields` | `conformsTo` is declared and the first 20 datasets carry the DCAT-US 1.1 required fields. Presence only: nothing is validated against the schema |
| | `catalogue.description`, `.licence`, `.modified`, `.distribution`, `.dictionary-link` | every sampled dataset has the field. `.dictionary-link` is `not-applicable` on CKAN, which keeps dictionaries in its datastore |
| 3 Dataset pages | `pages.content` | without JavaScript, every sampled page has a title, the start of the dataset's description and a link to one of its distributions (a criterion the metadata cannot supply is skipped) |
| | `pages.json-ld` | every sampled page carries schema.org `Dataset` JSON-LD |
| 4 Data API | `api.platform` | the portal answers as DKAN or CKAN; the version is recorded where exposed |
| | `api.description` | the portal publishes a machine-readable API description (DKAN's OpenAPI). CKAN publishes none; one written by this tool is never counted |
| | `api.metadata` | every sampled dataset's metadata is readable without a key |
| | `api.datastore` | every sampled distribution can be queried, not only downloaded. Where the portal's metadata puts every one of them outside the datastore, the summary says so once and no query is made |
| | `api.pagination` | an offset returns the row it should and the answer gives a total; evidence: the row limit where published |
| | `api.error-names-columns` | the error for a column that does not exist names every column of the table |
| | `api.sql` | the SQL endpoint returns one row for a fixed one-row query |
| | `api.dictionary` | a data dictionary is retrievable for every sampled distribution. On CKAN, where the dictionary is in the datastore, a distribution the metadata puts outside it is `not-applicable` |
| | `api.download` | for each sampled dataset, the first sampled distribution that has a download URL answers a read of its first kilobyte. A plain `http` link on an `https` portal, or a link written with another scheme (`ftp://`), fails without a request; the summary counts those apart from downloads that were asked for |
| 5 MCP server (`--mcp` or `--mcp-command`) | `mcp.connect` | the server answers discovery in the 2026-07-28 revision, or completes the `initialize` handshake (revision 2025-11-25, 2025-06-18 or 2025-03-26), over Streamable HTTP or stdio. Evidence says which generation was spoken. A server that asks for authentication is `refused (auth-required)`; no credential is sent |
| | `mcp.tools` | the server lists at least one tool, the list is complete, and every tool is an object with a unique name of 1 to 64 letters, digits, `_`, `.` or `-`. Evidence: the count and the approximate token weight of the definitions |
| | `mcp.descriptions` | every listed tool has a description |
| | `mcp.input-schemas` | every listed tool has an input schema of the expected shape (an object schema; `properties` and `required` well formed). Not full JSON Schema validation |
| | `mcp.annotations` | every listed tool carries a behaviour annotation. Annotations are the server's claim and grant nothing |
| | `mcp.write-tools` | no listed tool looks like it writes (annotated not read-only or destructive, or a write verb in a name that does not open with a read verb, or that goes on to `_or_`/`_and_` a write verb). Tools are listed to a client that sent no `Authorization` header. The finding says whether this run's walk called any tool it flags (only possible for a tool the paired profile approves) |
| | `mcp.profile` | with `--profile`: every tool the profile approves is listed by the server, once, with exactly the input schema the profile expects, and not marked by the server as destructive or not read-only. Without a profile: `not-applicable`, and no tool may be called |
| | `mcp.search`, `mcp.dataset`, `mcp.schema`, `mcp.rows`, `mcp.sample` | with a profile: each approved capability answers for the first two sampled datasets and resources, in the form the profile's result rule describes (rows within the limit asked, a total, field names). The search word is the fixed word `data`, or the profile's own |
| | *(walk)* | A sampled resource whose query the portal's API refused to this client is not asked of the MCP server: its rows are `not-tested (refused-earlier)` |
| | `mcp.paging` | rows 4 and 5, asked for by offset, are the rows the first page showed there. Not judged on a table too short to show it, nor for a tool whose offset does not start at 0 |
| | `mcp.errors` | a dataset or resource that does not exist is answered with an error, not a success. Judged only for a tool that answered a real identifier: an error from a tool that answers nothing else shows nothing |
| | `mcp.error-names-columns` | the error for a column that does not exist lists the table's columns |
| | `mcp.consistent-total`, `mcp.consistent-fields`, `mcp.consistent-rows` | with a profile that states `"comparable": true` on its `query_rows` capability (rows, total) or its `get_schema` capability (described field names): for each sampled resource the walk asked about, the total, the field names and the first five rows from the MCP server equal those from the portal's API, which is asked once more for the purpose (no tool call is added). Rows are compared in the order returned, neither side being asked to sort; numbers by value, so text against a number is a difference. `comparable` is the operator's statement that the tool's call, with the arguments the profile fixes and the defaults of those it omits, asks what the API's plain query asks (no filter, projection or sort, from the first row); without it nothing is compared and the API is not asked. Not judged when either side's evidence is missing or redirected. An answer the server marks partial is not compared as a whole one, but what it did return must still be the API's: its rows the API's first rows, its field names ones the table has. The MCP server's own total is not written, only the API's and which is larger. The two answers are moments apart: a table that changed, or a server-side cache, shows as a difference |
| | `mcp.robots` | the portal's `robots.txt`, where it was read, does not disallow the endpoint (`not-applicable` for a program started with `--mcp-command`). The tool does not apply `robots.txt` to the endpoint; a disallow means an agent that follows it would not use the server |

Exit status: 0 when the run finished and the files were written, whatever the findings (also when nothing could be requested); 2 for a usage error (nothing is requested); 1 for an unexpected failure.

### Options

| Option | Meaning |
|---|---|
| `--out DIR` | Output directory (default `oac-results`). If it already holds results the run is refused before any request: choose another directory or remove them |
| `--platform auto\|dkan\|ckan` | The platform (default: detect it). A named platform is still confirmed with one request |
| `--sample N` | Datasets to look at (default 5; 1 to 20). A larger sample may need a larger `--max-requests` |
| `--seed TEXT` | Fixes which datasets are sampled. The same seed and catalogue give the same sample |
| `--same-sample RESULTS_JSON` | Look at the datasets and distributions an earlier run of the same portal sampled (a `results.json` of schema 0.2 to 0.5, of a portal under the same path). `--seed` and `--sample` are then ignored. One that is gone is reported `not-tested (missing)`; nothing replaces it |
| `--allow-origin ORIGIN` | Another origin the run may request, as `scheme://host[:port]` (a separate download host, for example). Repeatable |
| `--allow-private` | Allow loopback and private addresses and plain `http`. For a local development site |
| `--max-requests N` | Request budget per origin (default 60; 1 to 1000) |
| `--interval S` | Seconds between requests to one origin (default 1). Below 1 applies only to a loopback address; for any other address the run uses 1 and says so. A longer `Crawl-delay` in `robots.txt` is followed, up to 10 seconds |
| `--vantage LABEL` | A label for where the run was made from (default `unspecified`). The tool does not record the machine's name or address |
| `--mcp ENDPOINT` | An MCP server's Streamable HTTP endpoint (`https`, or `http` with `--allow-private`). The tool runs the handshake and lists the tools; it calls none. Up to 80 more requests, to that endpoint only; a redirect is not followed. The endpoint's query string is sent and never written |
| `--mcp-generation auto\|handshake\|stateless` | Which generation of the MCP protocol to speak. `auto` (default) sends one `server/discover` request in the 2026-07-28 form: a server that answers it is spoken to without a handshake or a session; any other answer of the kinds an older server gives is followed by the `initialize` handshake (revisions 2025-11-25, 2025-06-18, 2025-03-26). Anything else on that first request ends the check there, without a handshake: a refusal, a demand for authentication, a redirect, a server error (5xx), a limit reached, or an answer this tool could not read to its end. If a server that does speak the handshake is reported that way, use `handshake`. `handshake` and `stateless` speak one generation and never the other |
| `--profile NAME_OR_FILE` | A profile paired with the `--mcp` endpoint or `--mcp-command` program: the name of one shipped with the tool (`dkan_mcp_server` for the Drupal module of that name, `ckan-mcp-server` for `ondata/ckan-mcp-server` 0.4.147), or a JSON file (a file with a shipped name is given as `./NAME`). A shipped profile matches the server version it was taken from: a server that lists another input schema for an approved tool is not called through it, and `mcp.profile` says so. The CKAN server refuses loopback and private portals unless its own `CKAN_PRIVATE_HOSTS` is set (pass it with `--mcp-env`). A profile holds: the tools that may be called, the exact input schema each must be listed with, and where each argument comes from. Format: [docs/profiles.md](docs/profiles.md). A profile that cannot be used is a usage error. The run then calls the approved tools: at most 16 calls, never more than 40, each built by this tool from the profile's bindings. Nothing a server answers is put into a call, and no free text from the portal (a title, a description). **What is sent to the MCP server:** the identifiers of the sampled datasets and resources, the fixed search word, and, where the profile binds it (the CKAN profile does), the portal's origin, which asks the server to fetch from the portal. Checking an internal catalogue through an MCP server someone else runs discloses those to it. The origin is withheld for a plain-http portal without `--allow-private`, once the portal has refused this client, once its name has resolved to an address this tool refuses, and once the portal's request budget is spent (the walk is then `not-tested (budget)`; raise `--max-requests`). **It is also withheld where `robots.txt` keeps this tool from the portal's API:** on a portal whose `robots.txt` disallowed any API request this run set out to make (stock CKAN), no call that hands the origin to a server is sent, and those steps are `not-tested (robots-disallowed)`, as layer 4 is; the server's tools are still listed and judged. A profile that hands no origin over (the DKAN one: the server reads its own installation) is walked as usual. Where the origin is handed over, the server's own requests to the portal are not paced by this tool. The server resolves that name for itself and follows its own rules about what it fetches: this tool cannot hold it to an address or a rule, only decline to ask |
| `--mcp-hide-path` | Keep the endpoint's path out of every output, for an endpoint whose path is a credential. Results then identify the endpoint by its origin alone, and `compare` treats two such runs as possibly of different endpoints. Path segments that read as tokens are also removed wherever else they turn up; a code shorter than six characters is not caught outside tool names |
| `--mcp-command PROGRAM` | An MCP server to start and speak to over stdio, in place of `--mcp`: a program's name (looked up on `PATH`) or absolute path. **This runs local code with your permissions.** The tool confines what it sends to the program, how much it reads from it and how long it lives; it does not confine what the program does. No shell is involved. The program is started once, in your working directory, and it and every process it starts in its process group are stopped when the check ends (input closed, then `SIGTERM`, then `SIGKILL`, 2 s apart); a descendant that leaves the group is not covered. Its standard error is discarded. POSIX only |
| `--mcp-arg ARG` | One argument for the program, passed as given; repeat for more (`--mcp-arg=--flag` for one that starts with a dash). Arguments are never written to the outputs |
| `--mcp-env NAME` | The name of one environment variable to pass to the program; repeat for more. The program otherwise gets only `PATH`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TZ` and `TMPDIR`. A name that reads as a model or cloud credential (`ANTHROPIC_*`, `OPENAI_*`, `AWS_*`, `GITHUB_*`, anything holding `TOKEN`, `API_KEY`, `SECRET`, `PASSWORD`, ...) is refused. Values are never written |
| `--ca-file PEM` | Authorities to trust in addition to the system's |

## Compare two runs

```bash
opendata-agent-check compare results-march results-june
```

Each argument is a `results.json` or the directory holding it. The output separates:

- **findings that changed**: same portal, platform and sample, and both runs could test the check;
- **not comparable**: another sample, an incomplete or refused run, another target page, another platform or results version, or resources that have no identifier to match by.

To compare like with like, make the second run with `--same-sample` pointing at the first run's `results.json`.

For two task runs, `compare` sets the conditions side by side with their spread between attempts, and `--common-with RUN` holds several comparisons to the same trials. Testing whether a change to a portal moved anything: [docs/validation.md](docs/validation.md).

Two task runs (below) are set side by side only for the same portal, model, prompt version, judge and trial limits, and only over the question-and-attempt pairs both completed.

## Ask a model questions about the portal (layer 6)

```bash
opendata-agent-check questions https://data.example.gov/ --out questions
opendata-agent-check tasks https://data.example.gov/ --questions questions/questions.json --provider anthropic --model MODEL_NAME --out tasks
```

`questions` writes questions with one checkable answer each, from the portal's own tables. `tasks` asks a model each of them under up to four conditions (the fourth when an MCP server is named) (`alone`; `fetch`, one GET tool on the portal's origin; `fetch-guided`, the same with a note on the API; `mcp`, the tools a paired profile approves) and reports, for each condition, correct of completed. It spends model tokens: the bounds are printed first, and there is no default provider or model. The key is read from the provider's environment variable and sent only to the model's address.

A result describes one model on one portal with one set of questions. It is not a score. Everything else: [docs/tasks.md](docs/tasks.md).

## What the tool will and will not do

- **One client.** Every request carries `opendata-agent-check/<version> (+repository URL)`. It never sends a browser's or another agent's name. Results describe this client, not agents in general.
- **Robots first.** `robots.txt` is read before anything else and applied to every request and redirect (RFC 9309, the tool's own parser). If it cannot be read, the run stops for that origin.
- **No refusal is retried or worked around.** A 401, 403, 429, any `Retry-After`, or a recognised challenge page ends all requests to that origin for the run. To compare, load the same page in your own browser.
- **One narrow exception: "this resource needs a login".** On a request for dataset metadata, a datastore query, the SQL endpoint or a data dictionary, an answer that is plainly the application's own (a 401 with `WWW-Authenticate` and an empty or JSON body, or CKAN's JSON authorisation error at 403) is recorded as `refused (auth-required)` and the run carries on. That URL is not requested again and no credential is ever sent. The third such answer from an origin stops it. A DKAN site that answers with Drupal's HTML login page is treated as a refusal.
- **It stays on the portal's origin.** A link or redirect to another origin is not followed unless that origin was named with `--allow-origin`. Loopback, private and link-local addresses are refused unless `--allow-private` is given; the connection goes to the address that was checked.
- **GET only to the portal.** (The MCP endpoint, when one is named, is the one place a POST goes, and a DELETE to end a session the server opened.) No cookies, no credentials, no proxy from the environment. Identifiers from the portal are checked before they are put in a URL; the SQL check sends one fixed query. A URL whose path holds `.`, `..` or an empty segment is not requested, because a server would serve another path than the one `robots.txt` was checked against.
- **Paced as the site asks.** One request a second by default; a `Crawl-delay` in `robots.txt` for this client is followed up to 10 seconds, so a run of a stock CKAN can take ten minutes.
- **Bounded.** A request budget, pacing, a redirect limit, a size cap, and a deadline for each hop (a redirect starts a new hop).
- **Redacted output.** URL userinfo, query values (except paging and shape parameters such as `limit`), authentication headers and cookies are removed from everything written or printed. Response bodies, dataset titles and descriptions, and rows are not written. A secret with no marker in free text (a portal's error message, say) cannot be recognised; keep that in mind before sharing output.
- **MCP.** With `--mcp` the tool POSTs `server/discover` (unless `--mcp-generation handshake`), then for an older server `initialize` and `notifications/initialized`, then `tools/list`, to the one endpoint named, answers a server's own requests with an error, and ends the session. Without `--profile` it cannot send `tools/call`; with one, it sends only calls the profile's bindings produce, for tools the server lists with exactly the schema the profile expects. A refusal on the portal stops MCP requests to the same origin, and the reverse. Of what a server sends, only counts, sizes, timings, fixed words and plainly shaped tool names are written; never a row, a title or an error's text.

- **A model's tools are the client's.** In a task run a model can GET URLs on the portal's origin and call the MCP tools a profile approves, under the same robots rules, budget, pacing and refusals as a check. Portal and server text reaches it as labelled data. No question text, expected answer, prompt or model reply is written to `results.json`, `report.md` or the terminal; `requests.jsonl` holds the URLs a model asked for, which are its own words.

Limits worth knowing:

- A tool call can change a server. That a profile's tools only read is the operator's statement; the tool cannot verify it.
- The walk's answers are compared with the portal's API only for the first five rows, the total and the field names of at most two resources, and only where the profile states the call is comparable. Everything else a server returns is unchecked.
- In the 2026-07-28 revision this tool opens no subscription, so a change to the server's tool list during the (short) session is not seen; it declares no client capability, so a tool that asks for input before finishing is reported as a call that did not complete; and tools whose arguments are mirrored into HTTP headers (`x-mcp-header`) cannot be approved by a profile.
- What an MCP server does behind its interface is not observed: its own requests to the portal, its caching, and what a tool does when called.

- Challenge pages are recognised by a short list of vendor signals (`fetcher.py`); one that is not on the list is reported as an ordinary response.
- Results over a sample say nothing certain about the rest of the catalogue.
- **A portal under a path.** Give the URL the portal is installed under (`https://HOST/data/`): its path is put before every API path, dataset page and `/data.json` (which is also asked for at the root of the host when it is absent under the path). `robots.txt` and `llms.txt` are read at the root of the host. Where nothing under that path answers as a platform, the root is tried once, and `api.platform` says where the platform was found. A path between the two is not tried, so give the installation's own path, not a page beneath it. For a portal under a path, MCP tools that take the portal's address are not called: a profile hands them the origin alone.
- `api.error-names-columns` reads the error's text for the table's column names; it can be wrong for a table whose column names are ordinary words of the message. `mcp.error-names-columns` does the same where the profile has no rule for the error's list.

## Develop

```bash
python -m unittest discover -s tests -t .
python tools/mutation_check.py
python tools/fixture_portal.py dkan 8765   # a stand-in portal on loopback to try the tool against
```

Tests use a loopback server and need `openssl` to make a throwaway certificate. No test makes an outside request, and the test package refuses to resolve or connect past this machine. How work is done here: [AGENTS.md](AGENTS.md).

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE).
