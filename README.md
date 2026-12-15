# PortalScope

**AI Agent Observatory**

[Source code](https://github.com/dcgoodwin2112/portalscope) · [Report an issue](https://github.com/dcgoodwin2112/portalscope/issues)

Checks how well an open data portal (DKAN or CKAN) serves AI agents: whether an automated client can reach it, find its catalogue, read dataset pages, query its data API and, optionally, use its MCP server. It reports findings, not a score. It is for the people who run a portal, and for anyone assessing one. Design and roadmap: [PLAN.md](PLAN.md).

**Status: 0.10.0, a pre-release.** It has been run on a handful of installations; the test sites are listed in [docs/evidence.md](docs/evidence.md). Treat a `fail` on another portal as something to verify.

## Install

Python 3.11 or later. No dependencies.

```bash
pip install .
```

From a source checkout, without installing: `PYTHONPATH=src python3 -m opendata_agent_check check ...`.

One optional extra: `pip install ".[validate]"` adds `jsonschema`, for `--validate` (below). Nothing else needs it.

## Use

```bash
opendata-agent-check check https://data.example.gov/ --out results
```

For a site on your own machine or network, add `--allow-private` (without it, loopback and private addresses and plain `http` are blocked and nothing is requested). For a portal installed under a path, give that URL (`https://HOST/data/`). A URL with a query (`?...`) or a user name and password is refused.

A run:

1. reads `robots.txt`, then the page at the URL you gave;
2. detects the platform and lists up to 500 datasets through its API;
3. picks a sample of datasets (5 by default, 3 distributions each), fixed by `--seed`;
4. runs the checks against the portal and the sample;
5. prints each finding, then the count of each status and whether the run was complete, and writes three files to `--out`.

It first prints a ceiling on the requests the run can make. A default run sends about 30 to 60, one a second.

| File | Holds |
|---|---|
| `report.md` | The findings to read, with the limits of the run first |
| `results.json` | The same as data: the client, the limits, the platform, the sample and each finding. Schema: `src/opendata_agent_check/schema/results-0.5.schema.json` |
| `requests.jsonl` | One line per request, sent or blocked: time, redacted URL, status, bytes, outcome |

Exit status: 0 when the run finished, whatever the findings; 2 for a usage error (nothing is requested); 1 for an unexpected failure.

## What is checked

| Layer | Checks | Asks |
|---|---|---|
| 1 Access | `access.robots`, `.home`, `.api-link`, `.robots-agents`, `.robots-api`, `.llms-txt`, `.markdown` | Can an automated client read the home page and the API, is it told where the API is described, and what does `robots.txt` say to AI agents? |
| 2 Catalogue | `catalogue.native`, `.dcat-us`, `.dcat-us-fields`, `.description`, `.licence`, `.modified`, `.distribution`, `.dictionary-link` | Is there a machine-readable catalogue, and do sampled datasets carry the fields an agent needs? |
| 3 Dataset pages | `pages.content`, `pages.json-ld` | Do dataset pages show their content without JavaScript, and carry schema.org metadata? |
| 4 Data API | `api.platform`, `.description`, `.metadata`, `.datastore`, `.pagination`, `.error-names-columns`, `.sql`, `.dictionary`, `.download` | Can sampled data be queried, paged and downloaded, and do errors say what would have worked? |
| 5 MCP server (optional) | `mcp.connect`, `.tools`, `.descriptions`, `.input-schemas`, `.annotations`, `.write-tools`, `.profile`, and with a profile `.search`, `.dataset`, `.schema`, `.rows`, `.sample`, `.paging`, `.errors`, `.error-names-columns`, `.consistent-total`, `.consistent-fields`, `.consistent-rows`, `.robots` | Does the server list well-formed read tools, and do its answers agree with the portal's own API? |
| 6 Task test (separate commands) | | Can a model answer questions about the portal's data? See below |

What each check passes on: [docs/reference.md](docs/reference.md#checks). Why it is there and how strong the evidence is: [docs/checks.md](docs/checks.md).

## Reading the findings

A finding is `pass`, `fail`, `refused`, `not-applicable` or `not-tested`.

- A finding over the sample lists each dataset or distribution it looked at, and passes only when every one that could be tested passes.
- `refused`: the portal refused the request (401, 403, 429, `Retry-After`, a challenge page). The tool does not retry or work around it.
- `not-tested` carries a reason, such as `robots-disallowed`, `off-origin` or `budget`.
- **A `robots.txt` that disallows the API.** The `robots.txt` CKAN ships disallows `/api/` to every agent. The tool follows it: `access.robots-api` fails and the data API checks are `not-tested (robots-disallowed)`. On a portal you operate, `--test-disallowed-api` makes those requests anyway: the finding about `robots.txt` stands, the API is tested, and the report says the file was not followed for them. Nothing else in `robots.txt` is waived, and a refusal (403, 429, a challenge page) still ends the run's requests.
- `run.complete` is false when anything was refused or not tested. Complete does not mean passing. The report says which, with the count of each status, above the findings.
- "Items that did not pass" in the report holds each row that did not pass, check by check (a sampled dataset or distribution, a tool, or the one thing a check looked at), with what was found there; at most 60 rows a check, and the report says so where a row that did not pass may have been left out. A status with no check is left out of the counts.

Every reason and its meaning: [docs/reference.md](docs/reference.md#findings).

## Options

| Option | Meaning |
|---|---|
| `--out DIR` | Output directory (default `oac-results`). A directory that already holds results is refused |
| `--sample N`, `--seed TEXT` | How many datasets to look at (default 5; 1 to 20), and which |
| `--same-sample RESULTS_JSON` | Look at the datasets an earlier run sampled (its `results.json`, or the directory holding it) |
| `--allow-origin ORIGIN` | Another origin the run may request (a separate download host, for example). Repeatable |
| `--allow-private` | Allow loopback and private addresses and plain `http` |
| `--max-requests N`, `--interval S` | Request budget per origin (default 60) and seconds between requests (default 1) |
| `--vantage LABEL` | A label for where the run was made from; the tool records nothing about the machine |
| `--ca-file PEM` | Authorities to trust in addition to the system's: a development site's local authority, for example |
| `--validate` | Validate the datasets of `/data.json` against the schema of the DCAT-US version it declares (1.1 or 3.0). Needs the `validate` extra |
| `--test-disallowed-api` | Test the data API though `robots.txt` disallows it (stock CKAN does). For a portal you operate, or with its operator's agreement |
| `--mcp ENDPOINT` or `--mcp-command PROGRAM` | An MCP server to list the tools of, over Streamable HTTP or stdio. `--mcp-command` runs local code with your permissions |
| `--profile NAME_OR_FILE` | Which of the server's tools may be called, and how. Without one, no tool is called |

All options, with their limits: [docs/reference.md](docs/reference.md#options).

## An MCP server

```bash
opendata-agent-check check https://data.example.gov/ --mcp https://data.example.gov/mcp --profile dkan_mcp_server --out results
```

With `--mcp` or `--mcp-command` alone, the server's tools are listed and judged and none is called. With `--profile`, the tools the profile approves, and only those, are called in a short walk (up to 16 calls) over the run's sample, and the first rows, totals and field names they return are compared with the portal's own API. Two profiles ship, given by name: `dkan_mcp_server` (the Drupal module of that name) and `ckan-mcp-server` (`ondata/ckan-mcp-server` 0.4.147). Writing one: [docs/profiles.md](docs/profiles.md).

A server run as a local program takes its arguments one `--mcp-arg` each, and gets a short default environment plus the variables named with `--mcp-env` ([which](docs/reference.md#options)):

```bash
opendata-agent-check check https://data.example.gov/ --mcp-command node --mcp-arg /path/to/ckan-mcp-server/dist/index.js \
  --mcp-env NODE_EXTRA_CA_CERTS --profile ckan-mcp-server --out results
```

## See what was said in a task run

```bash
opendata-agent-check tasks https://data.example.gov/ ... --trace --out tasks
opendata-agent-check trace tasks
```

`--trace` keeps what the model was shown, what it replied and what its tool calls returned; `trace` makes one static HTML page of it. The files hold portal data and model text: [docs/tasks.md](docs/tasks.md), "A trace".

## Compare two runs

```bash
opendata-agent-check compare results-march results-june
```

Each argument is a `results.json` or the directory holding it. The output separates:

- **findings that changed**: same portal, platform and sample, and both runs could test the check;
- **not comparable**: another sample, an incomplete or refused run, another target page, another platform or results version, or resources that have no identifier to match by.

A run that stopped before it detected a platform (a `robots.txt` that closes the API, for example) compares with a later run of the same page: the checks both made are compared, and a check only the later run could make is listed as not comparable. Where the two catalogues declare different DCAT-US versions, one line says so.

To compare like with like, make the second run with `--same-sample` pointing at the first run's `results.json` or its directory.

Two task runs (below) are set side by side only for the same portal, model, prompt version, judge and trial limits, and only over the question-and-attempt pairs both completed: the conditions with their spread between attempts. `--common-with RUN` holds several comparisons to the same trials. Testing whether a change to a portal moved anything: [docs/validation.md](docs/validation.md).

## Draft a `robots.txt` change and an `llms.txt`

```bash
opendata-agent-check suggest results-march --out drafts
```

From a check run, for the portal's operator to edit: `llms-draft.txt`, a skeleton with what the run measured filled in, and, where `robots.txt` stopped the tool at the API, `robots-draft.txt`, candidate `Allow` lines for the API's read routes. No request is made. They are drafts, not advice on whom to admit: [docs/reference.md](docs/reference.md#suggest).

## Ask a model questions about the portal (layer 6)

```bash
opendata-agent-check questions https://data.example.gov/ --out questions
opendata-agent-check tasks https://data.example.gov/ --questions questions/questions.json --provider anthropic --model MODEL_NAME --out tasks
```

`questions` writes questions with one checkable answer each, from the portal's own tables. `tasks` asks a model each of them under up to four conditions (the fourth when an MCP server is named) (`alone`; `fetch`, one GET tool on the portal's origin; `fetch-guided`, the same with a note on the API; `mcp`, the tools a paired profile approves) and reports, for each condition, correct of completed. It spends model tokens: the bounds are printed first, and there is no default provider or model. The key is read from the provider's environment variable and sent only to the model's address.

A result describes one model on one portal with one set of questions. It is not a score. Everything else: [docs/tasks.md](docs/tasks.md).

## How it behaves

- **One client.** Every request carries `opendata-agent-check/<version>`. It never sends a browser's or another agent's name: results describe this client, not agents in general.
- **Robots first.** `robots.txt` is read before anything else and applied to every request and redirect. What it disallows is not requested.
- **No refusal is retried or worked around.** A 401, 403, 429, `Retry-After` or a recognised challenge page ends requests to that origin for the run.
- **It stays on the portal's origin,** unless another is named with `--allow-origin`.
- **GET only to the portal.** No cookies, no credentials. An MCP endpoint, when named, is the one place a POST goes.
- **Paced and bounded.** One request a second by default, a `Crawl-delay` followed up to 10 seconds, a request budget, a size cap and a deadline.
- **Redacted output.** Credentials and query values are removed from everything written. Response bodies, titles, descriptions and rows are not written.

**Stock CKAN closes its API to agents.** CKAN's shipped `robots.txt` disallows `/api/`. On a portal that keeps it, the tool reports `access.robots-api: fail` and leaves every check that needs the API `not-tested (robots-disallowed)`. An operator who wants the full report can add a `User-agent: opendata-agent-check` group that allows the API.

The full statement, with the limits worth knowing: [docs/reference.md](docs/reference.md#what-the-tool-will-and-will-not-do).

## Documentation

| | |
|---|---|
| [docs/reference.md](docs/reference.md) | Findings, every check, every option, what the tool will and will not do |
| [docs/checks.md](docs/checks.md) | Why each check is there, and the evidence for it |
| [docs/profiles.md](docs/profiles.md) | MCP profiles |
| [docs/tasks.md](docs/tasks.md) | The task test (layer 6) |
| [docs/validation.md](docs/validation.md), [docs/validation-fixture.md](docs/validation-fixture.md) | Testing whether a change to a portal moved anything, and one such experiment |
| [docs/evidence.md](docs/evidence.md) | Where the tool has been run |
| [docs/local-dkan.md](docs/local-dkan.md), [docs/local-ckan.md](docs/local-ckan.md) | A local DKAN and a local CKAN to run the tool against |
| [docs/test-plan.md](docs/test-plan.md) | What to run against the two local sites, and what each run should find |
| [DECISIONS.md](DECISIONS.md) | Choices made while building, with the reason and how to reverse each |

## Develop

```bash
python -m unittest discover -s tests -t .
python tools/mutation_check.py
python tools/fixture_portal.py dkan 8765   # a stand-in portal on loopback to try the tool against
```

Tests use a loopback server and need `openssl` to make a throwaway certificate. No test makes an outside request, and the test package refuses to resolve or connect past this machine. How work is done here: [AGENTS.md](AGENTS.md).

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE).
