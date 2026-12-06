# opendata-agent-check

Checks how well an open data portal (DKAN or CKAN) serves AI agents. Design and roadmap: [PLAN.md](PLAN.md).

**Status: Phase 0.** The tool has its request layer and a preflight only: it reads `robots.txt`, then requests one page, and writes its results. The portal checks (catalogue, dataset pages, data API, MCP server, task test) are not built yet.

## Install

Python 3.11 or later. No dependencies.

```bash
pip install .
```

## Use

```bash
opendata-agent-check check https://data.example.gov/ --out results
```

It prints the most requests the run can make before it starts, then writes three files to `--out`:

| File | Holds |
|---|---|
| `results.json` | The client, the limits of the run, each origin's state, and the findings. Schema: `src/opendata_agent_check/schema/results-0.1.schema.json` |
| `requests.jsonl` | One line per request, sent or blocked: time, redacted URL, status, bytes, outcome |
| `report.md` | The same findings to read, with the limits of the run first |

A finding is `pass`, `fail`, `refused`, `not-applicable` or `not-tested` (with the reason). There is no score.

Options:

| Option | Meaning |
|---|---|
| `--out DIR` | Output directory (default `oac-results`). Existing results are never overwritten |
| `--allow-origin ORIGIN` | Another origin the run may request, as `scheme://host[:port]`. Repeatable |
| `--allow-private` | Allow loopback and private addresses and plain `http`. For a local development site |
| `--max-requests N` | Request budget per origin (default 60) |
| `--interval S` | Seconds between requests to one origin (default 1; below 1 needs `--allow-private`) |
| `--vantage LABEL` | A label for where the run was made from. The tool does not record the machine's name or address |
| `--ca-file PEM` | Authorities to trust in addition to the system's |

## What the tool will and will not do

- **One client.** Every request carries `opendata-agent-check/<version> (+repository URL)`. It never sends a browser's or another agent's name. Results describe this client, not agents in general.
- **Robots first.** `robots.txt` is read before anything else and applied to every request and redirect (RFC 9309, the tool's own parser). If it cannot be read, the run stops for that origin.
- **No refusal is retried or worked around.** A 401, 403, 429, any `Retry-After`, or a recognised challenge page ends all requests to that origin for the run. To compare, load the same page in your own browser.
- **It stays on the portal's origin.** A redirect to another origin is not followed unless that origin was named with `--allow-origin`. Loopback, private and link-local addresses are refused unless `--allow-private` is given; the connection goes to the address that was checked.
- **GET and HEAD only.** No cookies, no credentials, no proxy from the environment.
- **Bounded.** A request budget, pacing, a redirect limit, a size cap, and a deadline for each hop (a redirect starts a new hop).
- **Redacted output.** URL userinfo, query values (except paging and shape parameters such as `limit`), authentication headers and cookies are removed from everything written or printed. Response bodies are not written. A secret with no marker in free text cannot be recognised; keep that in mind before sharing output.

Challenge pages are recognised by a short list of vendor signals (`fetcher.py`); one that is not on the list is reported as an ordinary response.

## Develop

```bash
python -m unittest discover -s tests -t .
python tools/mutation_check.py
```

Tests use a loopback server and need `openssl` to make a throwaway certificate. No test makes an outside request. How work is done here: [AGENTS.md](AGENTS.md).

## Licence

GPL-2.0-or-later. See [LICENSE](LICENSE).
