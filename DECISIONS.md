# Decisions

Choices made without the owner, newest last. Each: date, choice, reason, how to reverse. Owner decisions are in `PLAN.md`.

## Log

- **2026-12-06. Build backend: setuptools (>=77).** Needed to produce a wheel; build-time only, not a runtime dependency. PSF-style licence. Reverse: change `[build-system]` in `pyproject.toml`.
- **2026-12-06. Tests use `unittest`; no linter or formatter yet.** Keeps the project free of development dependencies. Reverse: add one to CI.
- **2026-12-06. CI uses `actions/checkout` and `actions/setup-python`, Python 3.11 to 3.14.** 3.11 is the floor the plan names. Reverse: edit `.github/workflows/ci.yml`.
- **2026-12-06. NAT64, 6to4 and Teredo addresses are refused outright,** instead of judged by the IPv4 address inside them as the phase plan first said. Python versions disagree on whether these prefixes are global, and a portal reachable only that way is unlikely. Reverse: remove the prefixes from `_NON_PUBLIC` in `netpolicy.py`.
- **2026-12-06. Query values for `id`, `resource_id` and `q` are redacted by default.** They are free-form, so a portal-supplied URL could carry a credential in them. Code that builds a URL itself passes them as `extra_safe`. Reverse: add them to `SAFE_QUERY` in `redact.py`.
- **2026-12-06. The fetcher sends GET and HEAD only.** Every read the plan needs has a GET form on DKAN and CKAN, and it keeps "no write operations" true by construction. Reverse: widen the check in `Fetcher.fetch`.
- **2026-12-06. The vantage point is an operator label (`--vantage`), default "unspecified".** The tool does not record the host name or address of the machine, because results may be published. Reverse: collect it in `cli.py`.
- **2026-12-06. `--interval` below one second needs `--allow-private`.** A faster pace is for a local development site only. Reverse: the check in `cli.main`.
- **2026-12-06. A robots.txt that redirects off the allowed origins is treated as unreachable,** which stops the origin. RFC 9309 lets a crawler follow such a redirect; this tool does not leave the origins the operator named. Reverse: `--allow-origin` the other origin.
- **2026-12-06. Other 4xx answers for robots.txt (not 401, 403, 429) mean "no rules",** as RFC 9309 says; the plan named only 404 and 410.
- **2026-12-06. An existing `results.json` is never overwritten;** the run stops before any request. Reverse: the check in `cli.main`.
- **2026-12-06. `--ca-file` adds to the system's authorities** rather than replacing them.
- **2026-12-06. The preflight reports two findings, `access.robots` and `access.home`.** The CLI skeleton needs one path through the fetcher to produce the three files; the rest of layer 1 is Phase 1.
- **2026-12-06. `--out` defaults to `oac-results`; `--max-requests` is capped at 1000 and `--interval` at 3600 s.** Bounds on operator input the plan did not give. Reverse: `cli.py`.
- **2026-12-06. `deflate` is decoded as well as `gzip`;** any other content coding is returned undecoded and flagged, and stops the origin when it is on robots.txt.
- **2026-12-06. `Fetcher.fetch(extra_safe=...)`** lets an adapter keep query values it built itself (`resource_id`, `q`) visible in the log for the first hop only.
- **2026-12-06. A response whose headers cannot be parsed stops the origin,** like a refusal: a `Retry-After` in headers that were never read cannot be ruled out.
- **2026-12-06. The RFC 9309 reserved-character example is honoured for disallow rules only.** A disallow also matches when both sides agree after decoding encoded reserved characters; an allow never gains that way. The cautious reading of two RFC statements that pull against each other.
- **2026-12-06. Untrusted text in `report.md` is written inside code spans,** the one place Markdown renders nothing, including automatic links.
- **2026-12-06. `http.client` error messages are replaced by the error's kind,** because they quote what the server sent.
- **2026-12-06. Interim responses (1xx other than 101) are skipped, at most five;** a response with a malformed header line stops the origin, because headers after that line were never seen.
- **2026-12-06. `tools/mutation_check.py` mutates temporary copies in parallel** and never touches the working tree.
- **2026-12-06. Any failure to read the headers after a status line stops the origin,** including a reset or the deadline, not only malformed headers. A `Retry-After` among headers that were lost cannot be ruled out. This replaces the narrower rule above.
- **2026-12-06. A URL with a backslash and an `@` is shown as `[url-with-backslash]`.** Readers disagree on where its userinfo ends, so no part of it is shown.
- **2026-12-06. Not changed: repeated `100 Continue` responses are not counted against the five-interim limit.** `http.client` consumes them itself; they are bounded by the read limit and the hop deadline.

## Parked for the owner

- **A 401 on one API path stops the whole origin.** That is what the plan says (a 401 is a refusal). In Phase 1, a portal whose datastore needs a key while its catalogue is open would end the run at the first 401, and "reachable without a key" could not be reported per endpoint. Options: keep it; or let an adapter mark a request as "401 expected here", which records the answer without stopping. Phase 1 will be built to the plan as written unless told otherwise.
- **`--allow-private` also unlocks pacing below one second.** A reviewer pointed out that one flag then removes both the address policy and the pacing floor, for any target. Option: a separate `--fast` that only works when the target itself is a loopback or private address.
