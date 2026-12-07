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

- **2026-12-06. A request to a URL that already asked for authentication is answered from memory,** for marked and unmarked callers alike: the plan says that URL is not retried.
- **2026-12-06. A DKAN 401 with an HTML body stays a refusal.** Drupal's own "authentication required" page is HTML, which cannot be told from a gateway's login page, so the narrow case does not cover it. On a DKAN site that closes its API to anonymous users, the first API request therefore stops the run. Reverse: recognise Drupal's page in the DKAN adapter.
- **2026-12-06. The 401 form of the narrow case needs an empty body or a JSON object,** narrower than the plan's "a body that is not HTML": text of any declared type can be a gateway's page (a reviewer showed UTF-16 HTML served as `text/plain`).
- **2026-12-06. Pacing is measured from the end of the previous request,** so a slow connection does not use up the interval.
- **2026-12-06. Tests cannot reach past this machine.** `tests/__init__.py` replaces the default resolver and dial with guards. Added after a test of mine, during this change, let two runs resolve and possibly request a public host.
- **2026-12-06. A download or dictionary on an origin named with `--allow-origin` is requested.** The plan says "same-origin only" in layer 4 and, in the fetcher section, that operator-named origins may be requested; the second is the operator's explicit choice. Reverse: a per-request restriction in `Fetcher.fetch`.
- **2026-12-06. CKAN's sample is chosen by package name; the saved sample holds package ids.** `package_list` gives names in one request; listing ids needs full search pages. A rename can change a fresh sample but not a `--same-sample` rerun.
- **2026-12-06. Phase 1 is gated on loopback fixture portals written from platform source,** not on the Docker Compose fixtures the plan names (see Parked).

- **2026-12-06. A URL whose path holds a `.` or `..` segment (encoded or not) or an empty segment is not requested.** Servers rewrite such paths, so robots.txt rules would be matched against a path other than the one served. A reviewer reached a disallowed path through `/files/../private/`. Cost: a portal that links `//` paths has those links reported `not-tested (blocked)`.
- **2026-12-06. Portal text is cut only between tokens, and never inside a quoted value;** error messages are redacted whole before they are cut. A URL or quoted password cut in the middle is no longer recognisable as a secret.
- **2026-12-06. Redaction also covers `user:password@` without a full scheme, `pwd`, and `pass` before `=`.** A bare `pass:` is left alone because it is the tool's own status word.
- **2026-12-06. `access.robots-agents` counts an agent that robots.txt does not name as falling under its `*` group,** as RFC 9309 says; so a site that allows only named bots fails this check.
- **2026-12-06. A distribution whose identifier fails validation is left out and counted;** one with no identifier at all is kept as "unmatched" and is not compared across runs.
- **2026-12-06. `pages.content` skips a criterion the metadata cannot supply** (no description to look for, or no distribution URL). The plan lists all three as required; a page cannot be asked to show what the catalogue does not hold. The description is matched as its first eight words in order, so Markdown or HTML in the metadata does not matter.
- **2026-12-06. `api.error-names-columns` passes only when the error text holds every column name of the table as a whole word,** and is run only on a table with two or more columns. It is a reading of free text and can be wrong; the README says so.
- **2026-12-06. A dataset that could not be read is reported `not-tested` in every finding that depends on it;** on replay, "missing" means the portal answered 404, and a dataset the earlier run could not read is sampled afresh.
- **2026-12-06. On CKAN, a `/data.json` that answers 404, 410 or a page that is not JSON is "no export" (`not-applicable`);** any other answer is judged.
- **2026-12-06. Up to 500 distributions are read from one dataset's metadata** (so a replay can find a saved one); three are sampled.
- **2026-12-06. Docs: `docs/checks.md` gives each check's reason, source and evidence strength.** Sources were verified by a research pass on the day; two AI tokens (`Bytespider`, `cohere-ai`) have no first-party page and are kept, marked as such.

- **2026-12-06. A path with an encoded `/` or `\` , or a dot segment followed by `;` or `%3b`, is not requested either;** some servers decode or strip these before resolving the path.
- **2026-12-06. Pacing is kept per server address as well as per origin,** so two allowed origins on one address share the one-second floor.
- **2026-12-06. In free text, an unbroken run of more than 2,000 characters is replaced whole,** and labelled values and loose `user:password@` are found in the same pass and merged where they overlap. Bounded patterns cannot see a credential longer than their bound.
- **2026-12-06. A distribution identifier that repeats within a dataset belongs to the first distribution;** later ones are left out and counted.
- **2026-12-06. When no table could be probed and any sampled read failed, the probe checks are `not-tested`,** not `not-applicable`: the table might have been in what was not read.
- **2026-12-06. `compare` prints ids and keys redacted one by one,** so a key such as `public-key-registry` is not read together with its status as a secret.

- **2026-12-06. `Crawl-delay` is read per group and followed up to 10 seconds;** a longer one is cut to 10 so a run finishes, and the report says what was asked and what was used. Reverse: `CRAWL_DELAY_CAP` in `fetcher.py`.
- **2026-12-06. `access.robots-api` is judged last, from the API requests the run made or was stopped from making,** on every origin they reached, for this client and for the AI agent tokens (first 300 targets). It fails when the client is shut out, and also when the client is let in but an AI token is not. An earlier version judged the platform's API root; replaced in review.
- **2026-12-07. Once a platform is detected, every hop of the other platform's probe is left out of `access.robots-api`,** including a redirect that lands on a disallowed path of the detected platform. A reviewer raised that case; it stays because the run's own requests to the detected platform are judged directly. Reverse: `purposes` in `checks/access.py::robots_api`.
- **2026-12-06. The local CKAN's `robots.txt` was given a group for this tool** so the adapter could be exercised; the stock file was run first and gave the expected `access.robots-api: fail`. Steps: `docs/local-ckan.md`.
- **2026-12-06. Smoke results.** DKAN demo site: 26 requests, every finding matched the request log. Local CKAN 2.11.7: 26 requests, every finding matched the seeded data, including the 403 authorisation error for a private dataset and the 400 for the disabled SQL action. Outputs are kept locally in `smoke/` (not committed).
- **2026-12-07. An origin stopped for unreadable `robots.txt` still takes MCP traffic; one stopped by a refusal does not.** The owner's decision is that `robots.txt` is not applied to the MCP endpoint, and "unreadable" is a `robots.txt` rule (RFC 9309 disallow-all), not a refusal. A challenge page on the MCP path replaces the robots-only stop. Reverse: `_refused` in `fetcher.py`.
- **2026-12-07. An MCP 401 with `WWW-Authenticate` and a body that is empty or one JSON object is the application's answer:** the channel closes, the origin stays open, and it counts toward the origin's shared limit of three such answers. Any other 401 is a refusal. The same narrow rule the owner set for API paths.
- **2026-12-07. A broken MCP exchange is reported, not repaired:** no SSE resume, no GET stream, and no fresh `initialize` after a session expires (the 2025-11-25 revision asks for one). Fewer requests to a server that is misbehaving. Reverse: `mcpclient.py::_request`.
- **2026-12-07. A server's own requests are answered while its stream stays open, at most three in a session:** `ping` with an empty result, anything else with error -32601. The next one ends the read as `budget`.
- **2026-12-07. The MCP endpoint is logged as its origin and the label `mcp-endpoint`,** never its path or query: hosted servers issue endpoints whose path is the credential. Stage 2 must identify the endpoint in results some other way. Reverse: `_McpState.logged_url` in `fetcher.py`.
- **2026-12-07. A coded error page on the MCP path stops the origin,** because a challenge in a page this client cannot read cannot be ruled out. The client asked for `identity`.
- **2026-12-07. A reply to a server request that is not answered 202 ends the request that set it off.** An earlier version read on; a reviewer showed it could report a reply as answered that never arrived.
- **2026-12-07. The MCP session's peer address is pinned at the first connection;** a later answer from the resolver that lacks it ends the MCP part of the run, so a session id is never sent to another address.
- **2026-12-07. A notification, or a reply to a server's request, is acknowledged by any 2xx;** what comes with it is read up to 4 KiB and dropped. The owner's decision on 7 December, replacing a rule that only 202 would do: the specification says 202, but a server that answers 200 is harmless and failing its whole check would be a false alarm. A request is still owed a JSON-RPC answer. Reverse: `unanswered` in `fetcher.py::_mcp_exchange`.
- **2026-12-07. An MCP session id is not registered with the run's redactor.** An independent tester showed a server choosing `mcp-endpoint`, the portal's host or `challenge` as its id and blanking those words in the log and in a later finding. `McpClient.text()` removes the id from server text instead; stage 2 must write server text only through it, and analyse the raw text. Known limit, raised in review and kept: a portal that repeats the id in a later GET response (a `Location` path, a page) has it logged like any other path. The id is the server's own, the server is the one repeating it, and the session is ended when the client closes; hiding it there would need the run-wide registration this entry removes. Reverse: `_take_session` in `mcpclient.py`.
- **2026-12-07. An MCP answer with a repeated JSON key, `NaN` or `Infinity` is `protocol-error`;** parsers disagree on which `id` such a message carries. A real server that emits one fails the check.
- **2026-12-07. A JSON-RPC error code is reported only inside the reserved range (-32768 to -32000);** any other number is the server's to choose and could repeat a credential.
- **2026-12-07. Results name the MCP endpoint by origin and path; `--mcp-hide-path` leaves the path out.** The owner's decision. Results carry an `id` (a truncated SHA-256 over origin and path) only when the path is shown. The owner first chose a hash for a hidden path too, then dropped it on 7 December after a reviewer showed twice that a short path code could be guessed against it. The query is never in the id for the same reason. So `compare` treats two runs as possibly of different endpoints when either path was hidden or either endpoint had a query. Reverse: `Fetcher.mcp_identity`. Reverse: `Fetcher.mcp_identity`.
- **2026-12-07. Plainly shaped tool names are written to results; nothing else of a tool is.** A plan reviewer asked for generated row identifiers instead, since a name could itself be a secret. Kept: a finding must name the tool to be of use, and the name is what the server lists to any client. Names are 1 to 64 characters of letters, digits, `_`, `.` and `-`; any other tool is a row named by position.
- **2026-12-07. `mcp.input-schemas` is a shape check, not JSON Schema validation,** and says so. Full validation needs the parked `[validate]` extra.
- **2026-12-07. `mcp.write-tools` fails when a listed tool looks like it writes,** by annotation or by a verb in its name; a read-only annotation does not clear a name. The name rule can be wrong in both directions; the finding says no tool was called.
- **2026-12-07. The MCP step runs after the portal checks,** so a refusal on the portal is already known and later stages have the sample. A refusal on the endpoint therefore cannot cut the portal checks short.
- **2026-12-07. `"nextCursor": null` ends a tool list, like an absent cursor.** A plan reviewer asked for it to count as a broken list. Kept lenient: the field is optional and some serialisers write null for "none"; calling it invalid would fail `mcp.tools` on a harmless server. Reverse: `list_tools` in `mcpclient.py`.
- **2026-12-07. The method gate is in the fetcher:** `McpChannel.post` sends only `initialize`, `notifications/initialized`, `tools/list` and a response to a server request. Stage 3 adds `tools/call` behind the broker's authorisation at that gate.
- **2026-12-07. The MCP budget is separate from the portal's:** 80 requests, 100 dial attempts, 200 messages, 1 MiB a message, 4 MiB a response, 300 s a session. Pacing and refusals are shared with GET traffic on the same origin. Reverse: `McpLimits`.

## Parked for the owner

- **The `[validate]` extra.** Recommended: `jsonschema` with the DCAT-US 1.1 schema only. A new dependency: needs the owner's yes.
- **A production portal.** Neither adapter has met one. The owner would name it.

Settled by the owner on 2026-12-07 (`PLAN.md`, revision 7): layer 5 uses the tool's own MCP client through the fetcher, not the official SDK; `robots.txt` is not applied to the MCP endpoint and refusals are shared; the two MCP servers' public source may be read. Reverse the first: restore the `[mcp]` extra and make Phase 2 stage 1 an SDK confinement gate.

Settled by the owner on 2026-12-07: `v0.1.0` is a pre-release, repository still private. The owner created it on the commit before the smoke-test follow-up; with the owner's yes it is recreated on the commit that sets `__version__` to 0.1.0.

Settled by the owner on 2026-12-06 (`PLAN.md`, revision 6): loopback fixtures are the Phase 1 gate; the demo-site smoke test; a finding for a `robots.txt` that disallows the API; `Crawl-delay` followed up to a cap; plain-`http` download links fail; CKAN validated on a local install.

Settled by the owner on 2026-12-06 (now in `PLAN.md`, revision 5): the narrow "authentication required" case, which replaces "a 401 on one API path stops the whole origin"; and pacing below one second for loopback addresses only, which replaces "`--allow-private` also unlocks pacing below one second".
