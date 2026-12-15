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
- **2026-12-07. Smoke run, local `dkan_mcp_server` (list-only).** With anonymous access granted on the owner's local site: handshake at 2025-11-25 over JSON, a session id issued and ended, 25 tools listed (the 25 read tools the source reading predicted), every static check passed but one. `mcp.write-tools` failed on `get_import_status`: a false alarm from the name rule. Without the grant: one POST, 401, `refused (auth-required)`, nothing further sent.
- **2026-12-07. A tool name that opens with a read verb (`get`, `list`, `search`, `find`, `show`, `describe`, `read`, `count`, `query`, `fetch`, `check`) is not write-shaped by its name,** after the smoke run's false alarm. An annotation still counts. Reverse: `_READ_VERBS` in `checks/mcp.py`.
- **2026-12-07. The walk sends no portal text and nothing from an MCP answer.** Its search keyword is the fixed word `data` unless the profile fixes its own; identifiers come from the portal API's sample; column names read from an answer are used only to judge one error. A plan reviewer showed that a title-derived keyword would send portal content to an endpoint that may be on another origin. Cost: `mcp.search` shows that search answers, not that it finds a known dataset. Reverse: stage 4's "What may flow into a call".
- **2026-12-07. Smoke run of the walk, local `dkan_mcp_server`,** with a draft profile written from the server's own listing (five read tools; kept outside the repository until stage 7): 16 calls sent and answered, every walk finding passed but `mcp.error-names-columns`. That one is the server's: its wrong-column answer is an error with a general message and no `available_columns`, though its output schema names that member. The API check `api.error-names-columns` fails on the same site.
- **2026-12-07. A binding may join the run's column list into one string** (`{"from": "columns", "join": ","}`), found necessary by the smoke run: `query_datastore` takes `columns` as comma-separated text. A column name that holds the separator is refused.
- **2026-12-07. The MCP step runs after the portal checks,** so a refusal on the portal is already known and later stages have the sample. A refusal on the endpoint therefore cannot cut the portal checks short.
- **2026-12-07. A tool the server's listing marks as not read-only or as destructive is not called, though the profile approves it.** Raised in review: a server can keep an approved name and schema and change what the tool does. The annotation is the server's claim, and here it is taken against the call. A tool with no such annotation is called on the profile's word. Reverse: `_says_it_writes` in `mcpbroker.py`.
- **2026-12-07. A tool call leaves only as a single-use ticket.** The grant builds the request from the profile's bindings and the gate sends exactly that, once. A plan reviewer showed that a gate judging a tool's name and arguments would let code in this package skip the bindings. The grant is made by the fetcher for its own endpoint and portal origin and cannot be handed to another.
- **2026-12-07. A profile whose bound property needs a schema keyword this tool cannot enforce is refused,** as is one that leaves a destination-like property (by name or `format`) bound to anything but the portal origin. The destination rule goes by a word list; a destination under another name is not caught, so shipped profiles are written against the servers' source.
- **2026-12-07. Schemas are compared exactly, decimals by their text.** A server that rewrites `0.1` as `0.10` fails the pairing. Strict by choice: a profile is a grant.
- **2026-12-07. Without `--profile`, `mcp.profile` is `not-applicable`,** not `not-tested`: a list-only run is a whole run of what was asked for, and `not-tested` would mark every one incomplete.
- **2026-12-07. A JSON-RPC error that answers a tool call does not end the MCP session;** any other request's error still does. The walk in stage 4 probes errors on purpose.
- **2026-12-07. Stage 3's command-line run calls no tool.** The broker is proved by tests against the fake; the first real call comes with the walk in stage 4.
- **2026-12-07. `"nextCursor": null` ends a tool list, like an absent cursor.** A plan reviewer asked for it to count as a broken list. Kept lenient: the field is optional and some serialisers write null for "none"; calling it invalid would fail `mcp.tools` on a harmless server. Reverse: `list_tools` in `mcpclient.py`.
- **2026-12-07. The method gate is in the fetcher:** `McpChannel.post` sends only `initialize`, `notifications/initialized`, `tools/list` and a response to a server request. Stage 3 adds `tools/call` behind the broker's authorisation at that gate.
- **2026-12-07. The MCP budget is separate from the portal's:** 80 requests, 100 dial attempts, 200 messages, 1 MiB a message, 4 MiB a response, 300 s a session. Pacing and refusals are shared with GET traffic on the same origin. Reverse: `McpLimits`.
- **2026-12-07. Stage 5: an MCP answer is compared with the API's only when the profile states `"comparable": true` on the capability.** An automatic rule (every argument bound from the run) was dropped in review: a fixed, unbound or bound-but-unsent argument can filter, sort or move the page by a default this tool cannot read, and comparing two different questions is a false result either way. The walk's first-page call sends `offset: 0` where the bindings take one and the schema accepts it. Reverse: `rows_ok` / `schema_ok` in `checks/mcpconsistency.py`.
- **2026-12-07. The MCP server's total is not written,** only the API's and which is larger: a server chooses what it returns as a total.
- **2026-12-07. Rows are compared in the order returned, numbers by exact value, text against a number as a difference.** `jsonio.loads(exact=True)` keeps each decimal's text (`Written`, a float everywhere else) for the comparison query alone, whose answer must be under 1 MiB; other portal traffic is parsed as before. Reverse: `alike`.
- **2026-12-07. Platform row keys are named by the adapter** (`internal_columns`; CKAN `_id`) and left out of field-name comparison. A server that hides `_id` agrees with the API; one that returns other `_id` values does not.
- **2026-12-07. Result rules may point to a truncation marker** (`"truncated": path`); anything there but `false` makes the rows partial evidence. Added for the CKAN server's `_truncated`.
- **2026-12-07. An API answer that took more than one request, or was not a 200, is not compared.** Covers redirects and DKAN's "contains no data" error.
- **2026-12-07. Stage 5 smoke.** Local `dkan_mcp_server`: totals, rows and row columns equal for both sampled resources; 2 API queries added, no tool call.
- **2026-12-07. Stage 6 plan: stdio caps keep HTTP's mapping to findings** (`budget`, `deadline`, `too-large` as stages 1 and 2 settled), not every cap as `not-tested (budget)` as a plan reviewer asked. One rule for both transports. Reverse: `_CONNECT` in `checks/mcp.py`.
- **2026-12-07. Stage 6, stdio:** `--mcp-command PROGRAM` with repeatable `--mcp-arg` and `--mcp-env NAME` (a name, never a value); POSIX only; environment allowlist `PATH`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TZ`, `TMPDIR`; the operator's working directory; the program's process group is stopped at the end of the MCP check. Reverse: `mcpstdio.command` and `StdioChannel.stop`.
- **2026-12-08. A real stdio server was run, with the owner's go-ahead:** `ddev drush mcp:server 0` on the local DKAN site, started and stopped by the tool: 16 calls, the same findings as over HTTP, the program gone afterwards.
- **2026-12-07. A SIGTERM or an interrupt while a stdio program runs is turned into an exception in the main thread** (held back while the program is being started or stopped), so the callers' cleanup stops the program; the process then ends as terminated. The handler is set only from the main thread and only where SIGTERM had its default action. Reverse: `StdioChannel._on_terminate`.
- **2026-12-07. Declined: reserving the program's process-group id through the last signal** (confirmation 3). The group is signalled only after a check that it has members; reuse of the id needs a pid wraparound between that check and the signal. The remedy (signal while the leader is unreaped) cannot tell an empty group from a live one and would cost every run a fixed wait. Revisit if the tool is ever run with elevated rights.
- **2026-12-07. A stdio command's identity for `compare`:** a digest of its absolute path, working directory and argument count, with a count of variables passed by name. Any argument or passed variable makes two programs "not known to be the same". The id is withheld when the path or directory holds something the operator supplied.
- **2026-12-08. `--profile` takes the name of a shipped profile or a file.** A value is a shipped name only when it equals one in a fixed list (`mcpbroker.SHIPPED`); a file of the same name is reached as `./NAME`. Reverse: `cli._profile`.
- **2026-12-08. The walk does not judge the rows of an answer marked partial** (`truncated` in the result rule): `not-tested`, as in the consistency findings.
- **2026-12-08. The CKAN MCP server's packages are installed by the owner, not the agent:** a dependency-install hook on the owner's machine stops agent-initiated installs, and it was not bypassed.
- **2026-12-08. A destination bound to the portal origin may be declared `format: uri` or `url`.** The CKAN server lists `server_url` so; the broker otherwise refuses a bound argument whose schema has a keyword it does not enforce. No other format, and no other binding. Reverse: `_ORIGIN_FORMATS` in `mcpbroker.py`.
- **2026-12-08. The shipped CKAN profile has no `sample_rows`:** the server has no such tool apart from a query, and a capability is not approximated.
- **2026-12-08. Stage 7 smoke, with the owner's go-ahead:** `ckan-mcp-server` 0.4.147 (installed by the owner from npm, no install scripts) over stdio against the local CKAN: 13 calls, findings equal to the fake's table.
- **2026-12-08. A call hands the portal's origin to an MCP server only while this tool would itself request the portal:** its scheme allowed, its origin not stopped, its name not seen at a refused address. Reverse: `Fetcher._portal_requested`.
- **2026-12-08. Declined (stage 7, confirmation 1): holding delegated calls to the portal's `robots.txt`.** The phase file and the owner's 7 December decision put the MCP server's own requests outside this client's robots rules; the report says they are not observed. A stock CKAN that disallows `/api/` can therefore be `not-tested` in layer 4 and answered through the server in layer 5. To reverse: check `robots_allows` for the API paths in `Fetcher._portal_requested`.
- **2026-12-08. Stated limit: the MCP server resolves the portal's name for itself.** This tool cannot pin the server's connection to an address it vetted.
- **2026-12-08. A resource the portal's API refused to this client is not asked of the MCP server** (any profile, either transport). Reverse: `refused` in `mcpwalk.make_calls`.
- **2026-12-08. A truncation marker excuses only what needs a whole answer** (the place of the rows, and their comparison with the API). Too many entries, entries that are not objects and a missing total are judged first.
- **2026-12-08. The 2026-07-28 specification pages were read from modelcontextprotocol.io with the owner's go-ahead** (an outside request, otherwise parked), and checked against the PHP SDK in the owner's DKAN site and against that server over loopback.
- **2026-12-08. The newer generation is tried first (`auto`):** one `server/discover`, charged to the MCP budget; the handshake follows only on an enumerated set of answers an older server gives. `--mcp-generation` lets the operator speak one generation only. Reverse: `McpClient._discover`.
- **2026-12-08. In the 2026-07-28 revision the client declares no capability, opens no subscription and answers no server request.** A `tools/call` answered `input_required` is a failed step and is not retried.
- **2026-12-08. The suites of stages 1 to 8 run with the `handshake` setting** (`tests/__init__.py`), because they assert the handshake's exact requests; the probe and the fallback are covered by `test_mcp_stateless` and by the smoke runs. To reverse, those suites' expected request sequences would each gain the probe.
- **2026-12-08. Phase-end, plan against diff: a session the server drops is not restarted.** The phase file's protocol notes say a 404 on a session "means start again", and C1/C2 speak of reconnects. As built since stage 1, a 404 on a request that carried the session id ends the MCP part of the run (`session-expired`, a `fail`): nothing is re-sent, and an approval does not outlive its session. Not logged until now. Reason: a restart replays requests against a server that has just shown it is not holding state, and every replay is another request an operator did not ask for. Reverse: `McpClient._expired`.
- **2026-12-08. Phase-end: there is no standalone JSON Schema for the profile format.** The stage 3 row of the phase file names one; `Profile.load` is the only definition, and is what refuses a profile. Reason: a second definition could drift from the one that is enforced. Reverse: add `schema/profile-1.schema.json` and a test that it and `Profile.load` accept and refuse the same fixtures.
- **2026-12-08. Phase-end: `tools/wheel_mcp_check.sh` reads the fixture's call count with `urllib.request`.** The rule that every request goes through `Fetcher` is for the package (and is tested there); this is test tooling asking its own loopback fixture, outside the package.
- **2026-12-08. Phase-end fixes from the plan-against-diff pass:** events after an answer on its stream are charged to the message budget; any session id an answer carries, in either generation, is kept out of the outputs; row columns are not compared over a page the API itself cut short.
- **2026-12-08. Phase-end fixes, adversarial pass and cold read** (each reproduced by a reviewer's script, then by a test): query secrets however the query is punctuated; an authentication challenge on any status ends the check, in either generation; a partial answer is not compared as a whole one, but its rows must be the API's first rows and its names the table's; the portal's origin is withheld once the portal's own budget is spent (`not-tested (budget)`); `compare` notes another `--mcp-generation` setting; `mcp.paging` is not judged for a tool whose offset does not start at 0; `mcp.errors` is judged only for a tool that answered a real identifier; more write verbs, with nouns that are also verbs counted only where nothing in the name says it reads; `docs/profiles.md` is the profile reference.
- **2026-12-08. Only what reads as a code is taken from inside a query value** (digits beside letters, a capital, 16 or more characters, 8 or more digits): ordinary words stay printable and usable in tool names. Reverse: `_codelike` in `fetcher.py`.
- **2026-12-08. Settled by the owner ("go with your recommendations"), three questions the phase-end audit raised:**
  - **`robots.txt` and delegated calls.** Where `robots.txt` stopped any API request this run set out to make to the portal, a call that hands the portal's origin to an MCP server is not sent (`portal-robots`: `not-tested (robots-disallowed)`). This reverses the phase file's "layer 5 can pass where layer 4 was not-tested" and the declined finding of stage 7's confirmation 1. The MCP endpoint itself is still not subject to `robots.txt` (the 7 December decision stands for the endpoint). Reverse: `Fetcher.portal_api_disallowed`.
  - **The newer generation is tried first** (`auto`: one `server/discover`, then the handshake for an older server), as built in stage 9; `--mcp-generation handshake` gives the other order.
  - **Detection of the deprecated HTTP+SSE transport (2024-11-05) is deferred to a later phase.** A server that speaks only that transport is reported as a failed connection. It needs a GET to the MCP endpoint, which this tool does not send.

## Parked for the owner

- **A production portal for the datastore checks that can be named.** The CKAN adapter met a production portal on 2026-12-10 (detection, listing, metadata, dataset pages); none of its sampled data was in the datastore. On 2026-12-11 the owner ran the tool on a production DKAN portal, not named here: 91 requests, complete, every layer 4 check judged (row queries, pagination, SQL, downloads; no dictionary is published there). The CKAN adapter's datastore checks have still met no production portal, and `docs/evidence.md` has no DKAN run it can cite. The owner would name one.
- **PyPI.** Every tag from `v0.1.0` to `v0.10.0` has a GitHub pre-release (as of 2026-12-15). The package is not on PyPI; an upload is the owner's.
- **A live view of a model at work** (`phases/live-view.md`): a brief, with the decisions it needs. A change to `PLAN.md`'s scope.
- **The public case study** (`PLAN.md`, Phase 4). Needs a portal the owner names and can change. Not started.
- **A sample steered to datasets with a datastore resource** (2026-12-10). It would let the pagination, wrong-column and SQL checks run on a portal most of whose data is outside the datastore. Cost: a sample no longer drawn from the listing alone, a new member in `sample` saying it was steered, so a schema version; `--same-sample` and `compare` must refuse to pair a steered run with a drawn one. A change to `PLAN.md`'s scope. Recommended: not now.

Settled by the owner on 2026-12-08 (`PLAN.md`, revision 8): layer 6 uses the tool's own model-provider client through the fetcher, not the vendors' SDKs; no `[tasks]` extra. Reverse: restore the extra and make Phase 3 stage 2 an SDK transport confined by the same policy.

Settled by the owner on 2026-12-07 (`PLAN.md`, revision 7): layer 5 uses the tool's own MCP client through the fetcher, not the official SDK; `robots.txt` is not applied to the MCP endpoint and refusals are shared; the two MCP servers' public source may be read. Reverse the first: restore the `[mcp]` extra and make Phase 2 stage 1 an SDK confinement gate.

Settled by the owner on 2026-12-07: `v0.1.0` is a pre-release, repository still private. The owner created it on the commit before the smoke-test follow-up; with the owner's yes it is recreated on the commit that sets `__version__` to 0.1.0.

Settled by the owner on 2026-12-06 (`PLAN.md`, revision 6): loopback fixtures are the Phase 1 gate; the demo-site smoke test; a finding for a `robots.txt` that disallows the API; `Crawl-delay` followed up to a cap; plain-`http` download links fail; CKAN validated on a local install.

Settled by the owner on 2026-12-06 (now in `PLAN.md`, revision 5): the narrow "authentication required" case, which replaces "a 401 on one API path stops the whole origin"; and pacing below one second for loopback addresses only, which replaces "`--allow-private` also unlocks pacing below one second".

## 2026-12-08: CI is started by hand and has no mutation job

Settled by the owner on 2026-12-08: the account's GitHub Actions allowance for the month is nearly spent. The workflow runs only on `workflow_dispatch`; the mutation job (about 45 minutes a run) is removed and the mutation run is local. The merge gate in `AGENTS.md` is: suite and full mutation run locally, plus one hand-started CI run (tests on Python 3.11 to 3.14, wheel) on the pull request head. Reverse: restore the `push` and `pull_request` triggers and the `mutation` job from commit `9e3bbc9`'s `.github/workflows/ci.yml`.

## 2026-12-08: Phase 3 stage 1, questions

- **Reading a table whole costs two requests a page.** Each join between pages is asked again as two rows across it. Reason: with offset paging, counts and row numbers can all agree while a row was skipped (a row deleted and another added between two requests; an offset the portal applied wrongly). Reverse: remove the join loop in `tasks/reading.py`; accept the stated risk.
- **Pages of 100, at most 2,000 rows and 42 requests a table.** Larger tables are `ungradable (too-large)`. Reason: the portal budget; a question does not need a large table. Reverse: raise `PAGE`, `MAX_ROWS`, `MAX_PAGES`.
- **A question shows identifiers as well as titles.** Reason: titles repeat; an identifier makes the question about one table. It also makes the question easier than a title alone would. Reverse: drop `dataset_id` and `table_id` from `make()`; ids change.
- **`distinct-values` is asked only of a column with no empty cell**, and `keyed-value` prefers a column whose values are all different. Reason: "how many different values" has no agreed answer when some are missing.
- **Columns named like a credential are never asked about.** The redactor's own list decides, tried against every word of the name. Reverse: `plain_pair` in `tasks/questions.py`.
- **`column-holder` lists every sampled dataset and needs every table of each read.** A dataset with a table that cannot be described leaves the whole template out for that run.
- **`questions` exits 1 when it wrote no question**, and still writes both files. `--max-requests` defaults to 120.
- **No filters through MCP in this phase** (profiles bind none), so `keyed-value` under the `mcp` condition is answerable only by paging. To be said in the report when stage 5 is built.

## 2026-12-08: Phase 3 stage 2, model egress

- **The hosted key is for the hosted address.** `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` are used only with no base URL given; an operator's base URL gets no key unless a variable is named for it. Reason: a key set for one service must not follow a changed URL to another. Reverse: `providers.credential`.
- **`--model-local` is separate from `--allow-private`**, and plain `http` is for loopback addresses only. A model on a private network must be reached over HTTPS. Reverse: the scheme test in `Fetcher._model_state` and `_model_post`.
- **No query in a model base URL.** Gateways that need one (an API version parameter) are not supported yet.
- **Tried again: 429, 503, 529, and a request never written.** Not 500, 502, 504, a timeout, or a request written and unanswered: each can be a request that ran and was billed. Reverse: `_TURNED_AWAY` in `tasks/providers.py`.
- **`Retry-After` is followed only as plain seconds up to 60.** A date, a longer wait or nonsense ends model calls for the run (`rate-limit`). Reason: one rule that never waits longer than a minute or guesses at a clock.
- **A reply that holds the key is dropped whole** (`malformed`), percent-escaped forms included.
- **No sampling setting is sent**, and `max_tokens` is the parameter name for both providers. Both wire formats are unproven until the smoke run.
- **Model traffic does not share the portal's stops or pacing**, in either direction.

## 2026-12-08: Phase 3 stage 3, the solver

- **What a portal or server returned is shown to the model as it came, less this run's own secrets.** The stage review asked that credential-looking text and signed URL parameters in tool results be redacted before they reach a provider. Not done, with the reason: the tool's own requests to a portal carry no credential, so what comes back is what the portal gives any anonymous client; and the heuristic redactor masks every query value it does not know, which would strip the very URLs a model needs to query the portal's API (a `limit`, a filter value). What is removed is what this run registered: the model key, an MCP endpoint's secret parts, the operator's arguments. Stated in `docs/checks.md` with layer 6 (stage 9). Reverse: `shown.field` calls `redactor.text` in place of `redactor.secrets`.
- **The same holds for the operator's own question text**: this run's secrets are removed from it and nothing else is.
- **A reply without usable usage keeps the estimate** and marks the trial `usage_estimated`; it does not fail the trial (the phase file first said it would).
- **A model's own prose is not replayed on turns where it called a tool**, and call ids are the client's (`c1`, `c2`, ...).
- **A reply cut at the output limit is never graded.**
- **`NO ANSWER` is the decline; `unknown` is an answer like any other.**
- **Identifiers are matched exactly; titles and strings after NFC, case folding, white-space collapse and one pair of quotes.** Numbers within a relative 1e-6 unless the question states a tolerance, in exact arithmetic.
- **The token allowance caps estimates, not bills**: a provider's reported usage is recorded even above the reservation, and the next request is then not made.

## 2026-12-08: Phase 3 stage 4, the fetch tool

- **A model's fetch is one request.** No redirect is followed: the 3xx and its target are returned, and the model may ask for the target, which is then checked like any URL. Reason: every rule (origin, secrets, robots, budget, deadline, authentication marking) is then about one URL, not a chain. Cost: one more tool call where a portal redirects.
- **A task fetch never fetches `robots.txt`.** The run reads it during preparation; without that, nothing is requested.
- **`--allow-origin` does not extend to a model.**
- **The authentication mark** is given only on the routes each adapter marks for its own requests (`Adapter.marked_routes`). Elsewhere a 401 or 403 from a model's request stops the origin for the whole run, checks included.
- **JSON bodies are re-written, not passed through**, and one cut at 256 KiB is not shown. A model must page.
- **Media types named to a model are a fixed list**; anything else is `other`.
- **The adapter-written API guide** says only what the adapter itself relies on (search, one dataset, rows with limit, offset, columns and an equality filter).

## 2026-12-08: Phase 3 stage 5, the MCP condition

- **The portal's stops bind every model-driven MCP call**, whatever the profile binds and on either transport: a refusal, `robots.txt` unread or disallowing the API, the portal budget spent. Layer 5's own walk is unchanged (it applies this only where the origin is handed to the server).
- **A resource this client was refused is not asked of the server**; a refusal that cannot be put to one resource (a SQL route) holds all of them refused for the run.
- **MCP requests keep their own counters** even on the portal's origin; refusals are shared.
- **A model's keyword is 1 to 80 characters of letters, digits, spaces and `-_.'`**; column names one printable line. Narrower than layer 5's own inputs, because a model's text can be text it read.
- **What a model copied into an accepted argument goes back to it as that call's arguments.** Outside data fields that is the one place server-derived text can appear.
- **`get_dataset`-style answers** (no rows, no field names extracted) are shown as the result's structured content, else its text.
- **Short endpoint credentials:** hidden alone from two characters, within text from three. A one-character query value is not hidden.
- **One absolute end (`mcp_until`) for everything written to the server**, teardown included. Stopping a local program keeps its own short allowance.

## 2026-12-09: Phase 3 stage 6, the runner

- **Order:** for attempt `a`, question `i`, the available conditions in turn from `(a + i) mod C`.
- **What ends the run:** its tokens, its time, the model path's request cap, or the model path closed for good (authentication, a redirect, a wait it will not make). Any other provider error is one trial's.
- **What closes a condition:** the portal stopped or spent closes `fetch`, `fetch-guided` and `mcp`; `robots.txt` found to keep this client from the API closes `mcp` only; the server's own caps or a lost session close `mcp`.
- **Admission that leaves the portal spent or stopped, the time up, or nothing to ask ends the run before any setup**: no guidance is asked for and no MCP session opened. `alone` is not run on its own in that case (the parent plan's rule).
- **`--max-seconds` starts when the task run does** (after the run's preparation) and is a hard end for every request after it.
- **A closed condition is not `unavailable`:** its completed trials count, and each trial it missed is a `Skipped` with the first cause.

## 2026-12-09: Phase 3 stage 7, the judge

- **A judge is asked only for `text` questions, once, with no tools**, and only a reply that ended normally and is exactly `CORRECT` or `WRONG` is a verdict.
- **The judge's grading rule** is in its prompt: the candidate means what the expected answer means; leaving out what is needed, or contradicting it beside the right thing, is wrong.
- **An answer that redaction would change is not judged** (`ungraded (redacted)`).
- **A reply whose stop is not `end` is `no-answer`** for every kind of question.
- **The judge shares the solver's provider path** (one channel, one key, one set of caps); it may be another model on it.
- **A model's fetch URL is refused for held secrets and closed paths, not for the short pieces** of an MCP endpoint's address.

## 2026-12-09: Phase 3 stage 8, injection controls

- **No source changed.** The matrix found no enforcement missing. Where two layers enforce one rule, an end-to-end run cannot say which stopped it; each layer keeps its own stage's test.

## 2026-12-09: Phase 3 stage 9, the record and the command

- **Results schema 0.4** is 0.3 with `tasks` (null for a check) and an MCP mode `tasks`. `compare` treats 0.3 and 0.4 checks as the same ground. Reverse: none needed; older files are still read.
- **A task run's file holds no findings and no sample.** Preparation reads `robots.txt`, the home page and the platform, and takes no sample.
- **A model's identity is a digest** of provider, whole name and, for an operator's address with a plain path (`/`, `/v1`), that address. Another path: no digest, and the run is not compared, because a path can hold an access code. A script is its file's digest.
- **`--max-seconds` starts before the portal is asked anything.** This replaces stage 6's "after the run's preparation": a portal's crawl delay is the run's time.
- **Limits of the command:** `--trials` 1 to 10; at most 2,000 trials scheduled; MCP caps 120 calls and 160 requests, 320 connects, 640 messages, and a session as long as the run.
- **A scripted model takes no judge** (`--judge-model` is refused with `--provider scripted`).
- **Spend is an estimate:** the token allowance at the dearer of the two prices given, said to be passable by one request.
- **The model key is refused anywhere in an MCP program's environment or arguments**, by value.
- **A profile's name or version that is a secret of the run, or a piece of a hidden endpoint address, is written as `other`, and the profile's digest is withheld with it.** `mcp` results of such runs are not compared.
- **Output files are published by hard link from a private staging directory**, with the output directory held open; on a platform without directory-relative calls (Windows) the same steps use paths.
- **A fetch outcome of `deadline` is `not-tested (error)`** where a check meets one.
- **Portal text shown to a model is not redacted beyond this run's own secrets** (unchanged from stage 4; restated because T16's test shows it).

## 2026-12-09: Phase 3, phase end

- **The model path's cap is the printed bound** (turns and a judge's request for every trial, each with its retries), not a fixed 400. Reverse: pass no `model_limits`.
- **A run that preparation could not finish is recorded with nothing asked** when the cause is the run's budget or time or the portal's refusal; an address that does not answer, or is not a supported portal, is a usage error.
- **`run.complete` for a task run** means every question of the file asked, every condition asked for able to run, every scheduled trial run, and no origin stopped. The report says which failed.
- **`mcp` is a default condition only when a server is named.**
- **`--max-tokens` is at least 10,000.**
- **A script names questions by `id`**, and is refused for an unknown question or condition, or for a hand-written question another repeats word for word.
- **Kept as they are, and now documented** (`docs/tasks.md`): `alone` is not run when admission leaves the portal refused or spent; a model's fetch of a robots-disallowed path closes `mcp` whatever the profile; a reply the provider stopped or filtered is `no-answer`; `number` answers have a relative tolerance of 0.000001 unless the question states one; a `key` answer is the identifier exactly or the title as a string; a model's fetch paths are written to `requests.jsonl`; a stdio MCP program can outlive `--max-seconds` by 4 s; a model behind an address path other than `/v1` has no identity and its runs are not compared.
- **A 0.4 results file written during development before these fixes no longer validates** (`ungraded`, `usage_estimated`, the model caps). 0.4 has not been released.
- **A 403 (or any refusal) met while the platform is being read is a refusal**, and the run is recorded as `portal-refused` with nothing asked, exit 0, even where the address is not a portal at all: this tool does not tell a refusing portal from a refusing something-else. A `robots.txt` that keeps this client from everything, an address that does not answer, and a portal that answers but is not a supported platform are usage errors (exit 2).

## 2026-12-09: The CI gate is waived until nearer a stable release

Settled by the owner on 2026-12-09. The hand-started run on the Phase 3 head `8bbb501` (run 48284119144) did not start: GitHub refused every job for the account's billing state, so it says nothing about the code. The owner waived the CI gate for now; `AGENTS.md` no longer requires a CI run to merge a phase. Phase 3 merges on the local suite (1,357 tests) and the full local mutation run (1,828 of 1,828), both on Python 3.14 and 3.15.

Not verified for Phase 3 as a result: the suite on Python 3.11 to 3.13, and `tools/wheel_tasks_check.sh` on an installed wheel (ledger T17's second half). Both are owed before a release. Reverse: restore the CI sentence in `AGENTS.md`'s phase gates.

## 2026-12-09: After the merge: CI green, smoke run made

- The owner raised the Actions budget. A hand-started run on `main` at `f3bc16a` (run 48334349334) is green: the suite on Python 3.11 to 3.14 and the wheel check. What the waiver above left unverified for Phase 3 is verified. The waiver stands as the rule for later phases.
- The owner made the stage 10 real-model run (Anthropic, `claude-haiku-5-5`, the DKAN fixture with its MCP fake). Read against the request log; recorded in `phases/phase-3.md`, "Smoke run". No longer parked. The OpenAI wire format has still met the local fake only.

## 2026-12-09: Phase 4, the plan and stage 0

Settled by the owner on 2026-12-09: Phase 4 tests two changes on the fixture (arm A, an `llms.txt`; arm B, a home page that links to the API description), and layer 1 gains a check for the second, `access.api-link` (`PLAN.md` revision 9).

- **The API description cannot be the thing that changes.** The DKAN adapter detects the platform from it. It is served in every fixture state.
- **`access.api-link` counts RFC 8631's relations only** (`service-desc`, `service-doc`), in the `Link` header or in `link` and `a` elements. An ordinary link to an API page is not counted: nothing platform-neutral says which link that is. Reverse: widen `htmlinfo.service_links`.
- **It makes no request.** The home page's answer is read again. A home page that answered outside 2xx is `not-tested` (reason `error`, since the phase-end pass below; first written as `missing`); one that was not read takes the home finding's status.
- **Results from before this check have no such finding.** `compare` lists it as coverage, as for any finding one run lacks. No schema change: finding ids are not enumerated.
- **The fixture with no state named is unchanged** (a one-line `llms.txt`, the JavaScript shell), so every existing expected table changes by the one new finding only.
- **`compare` is pairwise and stays so;** `--common-with` restricts the pairs. The alternative, a command that takes N runs, was a new output format.

## 2026-12-09: Phase 4 stage 1, the trial mark and the MCP caps

- **Every request made during a trial is marked** (`condition`, `trial`), a model's own included, not only fetches and tool calls: one rule, and the model's requests are then attributable too. Requests outside a trial have neither field.
- **`--mcp-max-calls` up to 1,000, `--mcp-max-requests` up to 1,200.** Connections and inbound messages stay at twice and four times the request cap. Recorded in `tasks.bounds` and `mcp.limits`, which schema 0.4 already has: no schema change.
- **The exposure reader's logic is in the package** (`tasks/exposure.py`); `tools/exposure.py` is a wrapper. The mutation run copies `src` and `tests` only, so a test importing from `tools/` fails for every mutation there: a kill that proves nothing. No test run under mutation imports from `tools/`.
- **Files handed to `compare` and to the exposure reader are opened without waiting** (`compare.read_file`), so a pipe under the name is an empty read, not a wait. An empty request log is not a run's.
- **`access.api-link` on a page cut short with no link found is `not-tested`,** not `fail` (reason `error` since the phase-end pass below; first written as `budget`). A link target is kept after URL redaction (fragment dropped, query values removed).
- **A link inside `template` is not counted;** one inside `noscript` is, since that is what a client without JavaScript is shown.
- **Whether a log predates the mark is judged from the log:** a model's fetch with no mark. The tool's version cannot say: the mark arrived without a version change.

## 2026-12-09: Phase 4 stages 2 and 3, the spread and the protocol

- **`compare` says nothing about why attempts differ.** It prints the counts, says when the attempts do not hold the same questions, and ends with one sentence: a spread between attempts is never a sample of questions. The first wording put a spread down to the model's sampling, which the counts cannot show.
- **Reasons from a results file are printed from an allowlist** (`compare._REASONS`), else `other`. A word-shaped reason can be a key. Cost: a reason added later prints as `other` until listed. Reverse: none wanted.
- **`--common-with` refuses a run that is not comparable with the first** (exit 2), not counts around it. Up to 8 runs.
- **What left a comparison and the work done are over all of a run's trials,** labelled so, not over the common pairs: a cut trial is what the reader needs to see, and it is in no pair.
- **The validation check's expected output is a file of printed lines** (`tests/fixtures_expected/validation.txt`), rewritten with `bash tools/validation_check.sh BIN --write`. A reworded line fails the check until the file is rewritten: that is the check.
- **Not built: test models that react to what they fetch.** See the phase file. The shipped scripted model cannot react either; the fixture check shows commands and printed lines, and says so.

## 2026-12-09: Phase 4, phase end

- **`access.api-link` reads more than a model is shown,** and says so (`docs/checks.md`, `docs/validation.md`): the `Link` header and up to 5 MB, against no header and 20,000 characters in the fetch tool. The fetch tool is not changed: what a model is shown is part of how a trial is run (`prompt_version`). For arm B the fixture puts the link in the first few hundred characters of markup. Reverse: show `Link` in the fetch tool's note, with a new prompt version.
- **A link's target must be one a client without scripts can follow:** a relative reference or `http(s)`. `javascript:`, `data:`, `mailto:` and a bare fragment are not links for this check.
- **The `Link` header is split by a small tokenizer** (quotes, escapes, angle brackets), up to 16 KiB, not matched by a pattern: two malformed headers matched the pattern.
- **A home page in an undecoded content coding, one outside 2xx, and one cut short with no link in the part read are `not-tested (error)`.** `missing` and `budget` mean other things in the README.
- **Exposure counts requests that were sent.** Requests this tool stopped (`robots.txt`, the budget, a stopped portal) are counted apart.
- **`compare` gives every run named with `--common-with` its own line,** and notes different token, time and portal allowances and MCP caps over all runs named. None of these makes runs incomparable: they are settings the protocol freezes, and a reader is told when they were not.
- **A condition that a `--common-with` run cannot be compared on (other guidance, another MCP server, unavailable) is left out with the reason.** The plan said a usage error. Run-wide differences (model, prompt, judge, trial limits, portal) are still refused.
- **`--mcp-max-calls` may not exceed `--mcp-max-requests`.** So lowering the request cap below 120 alone is refused until the call cap is lowered with it. Not checked: either option given with no server named (they are then unused).
- **A client whose own request cap ended the session's setup is `unavailable (mcp-budget)`,** not `mcp-refused`.
- **Not changed: the tool's version.** Results from this branch say 0.3.0, as the release does; a log with trial marks and one without carry the same version. A version for what Phase 4 adds is the owner's (parked).
- **Logged, not fixed:** `used.mcp_calls` is the grant's count and can be one more than the server received; the bounds line says "connections" for a stdio server.
- **Round 2.** A link's target is read as a browser reads it (tab and newline removed, control characters stripped) and is not a link when it is the page's own address with a fragment. A `Link` value with an `anchor` is about another resource and is not counted. A `Link` header past 16 KiB is cut at the last whole value, and a cut header with no link found is `not-tested (error)`. In a header a quote opens a string only after `=`, and `<` a target only where a value starts.
- **`compare` counts and lists the attempts both runs set out to make** (`limits.attempts`, at most 10); a trial numbered past them is in no count. Lowest and highest are over attempts that hold a pair.
- **MCP setup ended by the run's own time is `unavailable (time)`.** Untested: no test reaches that state without a clock to move; the mapping is two lines beside the tested `mcp-budget` case.
- **The call cap is held against the request cap only when a server is named.**
- **The fixture check is not the place every rule is shown.** Five mutants pass it (a `--common-with` run with another answer for a question; exposure's sent and ordinal rules; any `rel` in a `Link` header or a `link` element). Each has a unit test and a mutation. The fixture's states now carry a decoy `link` element and ordinary anchors.
- **Second audit.** The exposure reader streams the log and parses only lines that record a model's fetch. Logged, not fixed: over stdio the inbound-message cap is tested after the message is counted, so one more than the cap is taken in before the session closes (`mcpstdio.py`; Phase 2's code, HTTP refuses at the cap). `tools/mutation_check.py` refuses an id that matches no mutation.

## 2026-12-09: Phase 4 stage 6, the first run and the fixture

- **A decoy link on the `bare` home page led to the API,** so the first baseline run was a run of something else. Found by reading that run's log before the next was made. The cause: decoys were added to the fixture during the phase-end fixes to harden the check's tests, and nobody (no reviewer, and not the author) asked what a model would make of them. The fixture check could not show it: its model is scripted.
- **Settled by the owner on 2026-12-09: the baseline is made again.** The finished run is kept as `anchor`, a post-hoc arm.
- **The fixture has a fifth state, `anchor`,** pinned byte for byte to the page that run was served. `bare`, `llms` and `home` carry decoys that lead nowhere near the API. A test asserts which home pages mention `/api` at all.
- **Lesson kept as a rule for this fixture:** a state's home page is part of the treatment. A change to it is a change to the experiment, whatever it was made for.

## 2026-12-10: Phase 4, the runs and the write-up

- **Six runs, not four.** `anchor` (the first baseline, on the wrong page) and `llms-2` (a run meant for `home`, made with the portal in `llms`) are kept and named for what they were. Both were found by reading a run's log before making the next.
- **Reported by the rule set beforehand:** no difference seen for either arm; and `fetch` inconclusive, since 9 of 56 pairs were completed in every run.
- **A second reading is given and labelled as made after the fact:** correct of all 56 `fetch` trials. It does not change the conclusion: `home` (38) and `anchor` (24) both read the API description and fall on opposite sides of four unchanged runs (29 to 35).
- **`docs/checks.md` records the run under `access.llms-txt` and `access.api-link`** as what it is: one model, one fixture.
- **`compare` is not changed.** Counting a cut trial as not correct is what `PLAN.md` rules out for the tool's own report; the write-up does it once, by hand, and says so.
- **The runs' outputs (`v/`) are not in the repository:** they are ignored, as `smoke/` is. The figures in the write-up are from them.

## 2026-12-10: Portals under a path

Asked for by the owner after a run on a CKAN portal at `https://HOST/data/` found no platform. Plan and ledger: `phases/path-prefix.md`.

- **The base path is the path of the target URL as given** (query and one trailing slash dropped), never where a redirect led. Every adapter URL is built under it; `robots.txt` and `llms.txt` stay at the root of the host.
- **`/data.json` is asked under the base path.** It is a route of the platform. Project Open Data wants it at the root of the host; a prefixed portal that also publishes there was not seen (changed the same day: see "A portal with no queryable data, and `/data.json` at the root").
- **Fallback to the root, once.** Where every probe under the base path was sent and answered, and none as a platform, the probes are made at the root (up to two more requests). Why: a target such as `/home` on a root install was detected before this change and must still be. Not when a probe under the path was not made (robots.txt, the budget) or stopped the origin: another installation at the root is not an answer about the path. Paths between the two are not tried. `api.platform` says where the platform was found whenever the target had a path.
- **A probe under a base path that is redirected out of it found nothing there.** At the root of a host a redirect the run may follow is accepted as before.
- **Probes under a path that was then given up are not counted by `access.robots-api`,** nor do they close the API to an MCP server.
- **Results schema 0.5:** 0.4 with `platform.base_path` (`""` at the root). 0.1 to 0.4 are read. `compare` treats checks of 0.3 to 0.5 as the same ground, reads a file without the member as of the root, and treats runs with different base paths as different portals, for checks and task runs alike. A base path the run could not write whole (redacted) equals no other.
- **Question files and saved samples carry the base path.** A questions file names it only where there is one, so a file for a root portal is unchanged; a file without it is of the root. `tasks` and `--same-sample` refuse one of another path after detection and before any identifier in it is asked for.
- **`access.robots-agents` judges the target's own path,** which for a root target is `/` as before.
- **Guidance shown to a model has the base path before each API path;** where the path holds a secret of the run, the adapter's guidance is withheld. For a root portal the text is byte for byte what it was (prompt version unchanged).
- **MCP tools bound to the portal's origin are not called where the target has a path** (`portal-not-requested`). A profile binds the origin alone; handing a server the root of the host would ask another address under other robots.txt rules. Reverse, later: a profile binding for the portal's base URL.
- **An off-origin target:** `access.home`, `access.api-link` and `access.markdown` name the origin the redirect led to and the option that would let the run follow. The fetcher's words for an off-origin hop are unchanged.
- **Checked once, not kept as a test:** on both fixtures at the root, `results.json`, `report.md` and the request log equal `main`'s but for timings, `schema_version` and `platform.base_path`.
- **Diff review, four findings, all taken.** (1) A base path any redaction rule would change (a credential written into the path, read as written or with escapes undone; over 1,000 characters) is written as `REDACTED` everywhere: results, the report, a questions file; guidance is withheld; such a run's sample is replayed nowhere, its questions file is asked of no portal, and `compare` treats it as the same portal as nothing. The run itself still uses the path. (2) Probes given up are left out of `access.robots-api` by which requests they were (their place in the origin's robots decisions, redirects included), not by their paths: with a target of `/api/`, the root's own probe reads as under the path given up. (3) Covered by (1): a path masked without a mark. (4) Base paths are compared as octets, so `/%FE` is not `/%FF`.
- **Not done:** a version number for this change (the owner's; a schema change suggests 0.5.0). `tools/fixture_portal.py` serves no prefixed portal.

## 2026-12-10: Report wording after the first production CKAN run

Asked for by the owner after their run on a CKAN portal under a path (73 log lines, 55 sent). Plan and ledger: `phases/report-wording.md`.

- **`api.download` counts downloads judged by a request apart from those failed on the metadata alone.** "P of N sampled downloads answered a read of their first kilobyte" is of the first kind only; the second follows as "K more failed on the URL in the metadata alone", by kind; with none of the first, "No sampled download was judged by a request". Where no sampled dataset has a download URL the summary says that, not "0 of 0". Reverse: `_download_summary` in `checks/api.py`.
- **A download URL that is not `http` or `https` is a `fail`, not requested,** as a plain `http` link on an `https` portal is. Reason: a client that speaks only HTTP cannot read it, and the metadata says so without a request. It was `not-tested (blocked)` with a `blocked-url` line in the request log; no line is written now. Effects: a run whose only untested item was such a link is now complete; `compare`, between a run made before and one made after on the same sample, lists `api.download` under coverage for that item. `requests_sent`, saved samples and `access.robots-api` are unchanged (the line was never a sent request, and a download is not an API request). Reverse: the `other_scheme` branch in `download`.
- **`netpolicy.other_scheme`** reads a scheme only from text written `scheme://`: `host:8080/x`, which `urlsplit` reads as a scheme, still gets "include the scheme". `parse_url` asks it before `urlsplit`, so a URL with another scheme and a bad port is refused for its scheme in both places.
- **The access findings name the page they read** where a followed redirect led to another origin (the origin is named) or out of the target's path on the same origin (said, with no URL), after what was found. Each finding goes by its own response: the Markdown request can be redirected elsewhere than the HTML one. A page under the target's path, and any page for a target at the root, is "the page at the target URL" as before.
- **`final_url` is in the evidence of `access.api-link` and `access.markdown`,** as it was in `access.home`'s. No schema change: evidence is an open object.
- **A final URL whose path the redactor would change, as written or with escapes undone, is written as `ORIGIN/REDACTED`** in all three findings (`Redactor.whole`, the rule for a base path). Found in plan review: a credential behind a percent-encoded name in a redirect path passed `Redactor.url`. This also changes `access.home`'s `final_url` for such a path. Other places that write a portal's URL through `Redactor.url` alone are not changed here.
- **Plan review, seven findings, all taken** (`phases/report-wording.md`). One in part: the migration above is recorded, with no test of a before-and-after `compare`.
- **Diff review (security profile), two findings, both taken.** (1) A redirect path can itself be a credential (a preview link), which no redaction rule knows: the summary for a page off the target's path no longer writes its URL. `final_url` stays in evidence, as `access.home` has always had it. (2) The README said every link that is not `http` or `https` fails on the metadata; it is those written `scheme://`.

## 2026-12-10: A portal with no queryable data, and `/data.json` at the root

Approved by the owner on 2026-12-10, after the report-wording task set out the options. Ledger: `phases/no-datastore.md`.

- **`api.datastore` says it once.** Where every judged item is a distribution the portal's own metadata puts outside the datastore, the summary is "0 of N sampled distributions can be queried: the portal's own metadata says none of them is in the datastore, so none of the sampled data can be read through the API. None of them was queried." Status and items unchanged. Reverse: the `outside` branch in `datastore`.
- **`api.dictionary` is `not-applicable` for such a distribution on a platform that keeps dictionaries in the datastore** (CKAN). It was a `fail`, a second count of what `api.datastore` reports. The finding is `not-applicable` when that is every item. Metadata that does not say (no `datastore_active`) is not taken to say no: the query is made as before. `compare`, between runs made before and after, lists the item under coverage. Reverse: the `datastore_hint is False` branch in `dictionary`.
- **`/data.json` is asked at the root of the host when it is absent under the portal's path** (404 or 410 there; one more request; never for a portal at the root). The root's answer is used only where it is a catalogue (2xx, decoded, a JSON object with a `dataset` list, or the start of one too large to read): the summary then names `/data.json` and says the path answered 404. Any other answer at the root says nothing of this portal, and the finding is the path's, with "Nor is one served at /data.json, at the root of the host." A root that was not read (robots.txt, a refusal, a content coding) is said to be unknown, not empty. Evidence gains `root`: `catalogue`, `absent`, `not-a-catalogue` or `not-read`. No schema change. Reverse: `dcat_us_at_root` in `checks/catalogue.py` and its call in `Run.run`.
- **The root is asked after every check of the portal itself** (after the MCP listing, before `access.robots-api`), so the two `catalogue.dcat-us` findings come later in `results.json` for such a portal. Why: a 403 at the root of the host stops the origin for this run, and asked earlier it turned a working datastore into `not-tested` (diff review).
- **A path that redirects to the root's `/data.json` is not asked there again:** the answer the redirect ended on is the root's.
- **The start of a catalogue too large to read is a top-level `dataset` array,** found by a scan that follows strings and nesting; `"dataset": [` anywhere in the bytes was enough before. This also tightens the check under the portal's own path: a large answer that wraps a `dataset` array in another member was a pass and is now a failure.
- **A CKAN portal under a path now sends one more request** than the same portal at the root.
- **Dropped as equivalent:** a mutation removing the platform test from the dictionary branch. Only the CKAN adapter sets the hint today; the test stays for an adapter that sets it and keeps dictionaries elsewhere.
- **Diff review, five findings, all taken:** the root request moved after the portal's checks; the truncated-catalogue test; a root not read is not called empty; no second request after a redirect to the root; the datastore statement no longer says no query was made when another distribution was queried.

## 2026-12-10: Phase 4 stage 8, the two fuller descriptions

Asked for by the owner ("the home page arm"; both descriptions; a fresh baseline and a repeat of the stub). Plan, ledger and prediction: `phases/phase-4.md`, stage 8.

- **`home-dkan` serves a saved body, byte for byte.** Saved by the owner from a local install (drupal/dkan 4.x at `02b220f8b`, sample content; `tests/data/dkan-api-1.NOTICE.txt`). It names no host, so nothing is replaced. Reverse: delete the state and the two files.
- **What a model is shown of it holds no path:** the first 20,000 of 71,832 characters, and `paths` begins at 28,083. Pinned by a test through the fetch tool. The stage tests a link to that, as a real DKAN's link would lead to it under this tool's limits.
- **No mutation covers the fixture:** every mutation is of `src`, and the stage changes nothing there.
- **The runs are the owner's to start** (real-model spending). Four, in the order `home-compact`, `bare-3`, `home-2`, `home-dkan`, with `--max-tokens 6000000`.

## 2026-12-10: An MCP error judged on its own words

Asked for by the owner after a walk of `ckan-mcp-server` on a local CKAN was marked incomplete for one finding. Plan and ledger: `phases/mcp-error-text.md`.

- **`mcp.error-names-columns` with no `error_columns` rule is judged on the error's text,** as `api.error-names-columns` is. Reason: the call was already made and answered; leaving it unjudged marked every walk with such a profile incomplete, and "not applicable" would hide what an agent meets. Reverse: restore the `not-tested` return in `mcpwalk._judge` and drop `_by_words`.
- **A changed disposition.** With `ckan-mcp-server` the finding moves from `not-tested` to `fail`. `compare` between a run before and one after reports it as changed. A profile with the rule is read as before.
- **`structuredContent` is not searched** (plan review: its JSON text hides escaped names and matches `true` and `false`). A server that lists columns only there needs the rule.
- **Not judged without a control:** the ordinary rows call for the same table must have succeeded, and the columns must be known from an answer that does not say it is partial.
- **Not done:** a version number for this change (the owner's).

## 2026-12-10: The robots checks grade by the kind of agent

Asked for by the owner, who chose the three recommendations in `phases/robots-grading.md` (search indexers counted and not graded; `DuckAssistBot` among them; `meta-externalfetcher` and `Amzn-User` added).

- **Only a disallow to an agent acting for a user, or to agents the file does not name, fails** `access.robots-agents` and `access.robots-api`. Reason: a disallow to a training crawler or an indexer says nothing of whether an agent can use the portal, and is often deliberate. Reverse: give every token the kind `user` in `access.AI_AGENTS`.
- **Stock CKAN still fails `access.robots-api`.** The check measures effect, not who wrote the rule. The summary names the shape of the shipped rule where it stopped this client, and claims no more.
- **Statuses change with no change to a portal:** `fail` to `pass` for a portal that disallows only crawlers; `fail` to `not-tested` where such a denial stood beside something left unjudged. `compare` across the change reports them as changed. Said in `docs/reference.md`.
- **Four vendors say their user fetcher may not follow `robots.txt`.** The grade is on what the portal asks. Said beside the check in `docs/checks.md`.
- **Not done:** a version number for this change (the owner's). 20 tokens are checked, not 18.

## 2026-12-10: The `validate` extra, and DCAT-US 3.0

The owner approved the dependency, both downloads, both versions (the tool will mostly meet federal catalogues, which are moving to 3.0), and the federal rule below. Plan and ledger: `phases/validate-extra.md`.

- **`conformsTo` is read in 3.0's form too.** Before this a 3.0 catalogue, whose `conformsTo` is an object, was reported as declaring nothing and failed `catalogue.dcat-us-fields`. Fixed in the core, with no dependency: the version is detected and the presence check uses that version's required fields. A status can change for a 3.0 catalogue with no change to the portal.
- **Validation is asked for with `--validate`, not switched on by the extra being installed.** `PLAN.md` says "with `[validate]`". Reason: a result should not depend on what happens to be installed on the machine that made it; the option is in the command, and the finding's evidence says which was done. Reverse: default `Options.validate` to whether `dcatus.library()` succeeds.
- **Schemas are vendored, with their source and date beside them** (`schema/dcat-us-1.1`, `schema/dcat-us-3.0`). 1.1 was read from resources.data.gov, where the address the owner named redirects. No request is made at run time, and a `$ref` to anything not shipped is an error.
- **1.1's non-federal form is made from the federal schema** (the two federal fields taken out of `required`): no file for it is served at the source. A dataset that carries either field is held to the federal form.
- **Errors are written as field names and schema keywords, never values.** A field name that is not a plain word is written `?`.
- **`jsonschema` brings four packages with it**, one compiled (`rpds-py`). The core imports none of them; a test holds the import to one function of one module.
- **Two keywords are bounded** (diff review): a schema's `pattern` is not tried on a string over 1,000 characters, and `uniqueItems` not on a list over 1,000 entries; such a dataset is `not-tested`. Reason: the schemas' address pattern takes the square of a hostile string's length, and nothing in the run would have stopped it. A time limit was the other choice; a size is the same on every platform.
- **Not done:** catalogue-level validation beyond `conformsTo` and the dataset list; format checks (`jsonschema[format]`).

## 2026-12-11: A warning when the sample is unlikely to fit the request budget

Asked for by the owner after a run with `--sample 20` and the default budget stopped at 60 requests with four checks untested. The owner tagged `v0.6.0` on 10 December 2026; the parked entry is removed.

- **The run says so before its first request, and changes nothing else.** The estimate is 10 requests and 5 for each dataset (`cli.likely_requests`), from the request logs of runs on DKAN and CKAN portals with about one distribution per dataset. It is compared with `--max-requests`; a reused sample is counted by its own size. Reason for a warning and not a larger default or an automatic budget: the upper bound printed first is what the user agreed to send. Reverse: remove the block in `cli.main`.
- **Not done:** a count from the sample actually drawn (distributions are known only after requests have been made).
- **Diff review: 3 received, 3 reproduced, 3 fixed.** The preflight lines are flushed before the run starts (through a pipe they arrived at its end); a budget under the estimate for one dataset is not told to lower `--sample`; the tests sit in `CheckOptions`, not a subclass that ran its tests twice. Tests: `tests/test_cli.py`, the five `budget`, `sample` and `flushed` cases; 9 mutations.

## 2026-12-11: Two counts of datasets

On the production DKAN run above the portal's API listed one dataset fewer than its `/data.json`, and the report gave both numbers without remark. The owner tagged `v0.5.1` on 10 December 2026; that parked entry is removed.

- **`catalogue.dcat-us` says when the two counts differ; nothing is graded.** Reason: either count can be the right one (a hidden dataset, a harvest not yet published), and the tool cannot tell which. Evidence gains `listed_by_api` when they differ (the evidence object is open: no schema change).
- **Not compared:** a listing that is truncated, skipped identifiers or gives a total it did not reach; and a catalogue read from another origin or from outside the portal's path (found at the root of the host, or where a redirect led), which may describe more than the portal. Reverse: `checks/catalogue.py::_dcat_us`.
- **Diff review: 3 received, 3 reproduced, 3 fixed** (a redirect out of the portal's path was compared; a listing short of its own total counted as whole; the reference did not say when the comparison is made). Tests: `tests/test_no_datastore.py`, class `TwoCounts`; 11 mutations.
- The DKAN fixture itself differs (7 listed, 6 in `/data.json`: the search index holds one dataset the metastore no longer has), so its report now carries the sentence.

## 2026-12-11: The report says how many, and that it was complete

A reader given only the README and a complete run could not find a total of passes and failures, could not tell that silence meant the run was complete, and took "Items that did not pass" for a list of every failing check.

- **One line of counts above the findings and at the end of the terminal output:** the number of checks, the count of each status in the schema's order, and whether the run was complete, said of a complete run too. Reason: an absent warning is not a statement. It is a count, not a score: nothing is weighted or ranked. Reverse: `results.py::tally` and its two callers.
- **"Items that did not pass" keeps its title and gains a sentence saying what it lists** (the rows of checks made over several items). Reason: listing every failing check there would repeat the tables above it; a new title would break links to the heading for no gain in meaning.
- **`--profile` shows `NAME_OR_FILE` in `--help`**, as the README and the reference do.
- README: who the tool is for, running from a source checkout, the shipped profiles by the names `--profile` takes, and an `--mcp-command` example with `--mcp-arg` and `--mcp-env`.
- Tests: `tests/test_results.py` (`test_the_report_counts_each_status_and_says_whether_the_run_was_complete`, `test_one_check_is_not_called_checks`), `tests/test_cli.py` (`test_help_says_a_profile_is_a_name_or_a_file`, and the full run); 12 mutations.
- **Diff review: 3 received, 3 reproduced, 3 fixed** (an item refused within a passing check made the run incomplete with no status in the counts to show for it; the note on "Items that did not pass" left out the MCP checks, which list a single row; the README said a local program gets only the named variables, where it also gets a default set).

## 2026-12-11: Cleanup after 0.6.0

- **A test holds `check --help` and the reference's Options table to the same set of options** (`tests/test_cli.py::test_every_option_of_check_is_in_the_reference_and_the_reverse`). They agreed; nothing kept them so.
- **`model.OUTCOMES` is removed:** nothing in `src`, `tests` or `tools` referred to it. The outcome words stay in `Got`'s docstring.
- `docs/tasks.md` names `questions --per-template`, which no document did.
- **The install line the tool prints for the `validate` extra names the package, which is not on PyPI.** Left as it is: it becomes right on upload, and a checkout is the only way to have the tool until then. The reference now says so. Reverse: `dcatus.py` and `cli.py`, the two messages.
- Parked: the two release entries are one.
- **`tools/mutation_check.py` copies `docs` and `tools` too, and runs its baseline suite in such a copy.** The new test reads `docs/reference.md`; in a copy without it the test failed under every mutation, so each mutation whose tests include `tests.test_cli` read as killed whatever it changed. A gate run started on the first commit of this branch was stopped for that reason and does not count. The baseline in a copy then showed an older gap of the same kind: tests that read `tools/` (`tests.test_wheel_check`, `tests.test_ckan_sample`) failed in every copy. One mutation runs the whole suite (`latch-body-reads-followed-redirects`) and so had been read as killed for that reason since those tests were added; rerun with the copy made whole, it is killed. No other mutation names those test modules. Reverse: `copy_tree`.
- From a second cold read of the README (11 December): the source-checkout line says `python3`; `--ca-file` names its use for a development site.
- Found clean: links and anchors between the documents; `tests/mutations.json` (no duplicate id, every `old` once).

## 2026-12-11: A check of one item has its row in the report

Found by the adversarial pass over the changes since 0.6.0, reproduced with `--sample 1` on both fixtures: `report.md` listed the rows that did not pass only for checks with more than one item (and for MCP checks), so with a sample of one, or a check that always has one item (`api.error-names-columns`, `api.sql`, `api.description`), the detail of the failing row was in `results.json` and nowhere in the report. The sentence added under "Items that did not pass" earlier that day said nothing was lost.

- **Every row that did not pass is listed, whatever the number of items.** Reason: the row's detail is what says what to fix (which request, what the portal answered). Cost: a check whose one row repeats its summary is listed twice. Reverse: the test on `shown` in `results.py::report`.
- The sentence under the heading, the README and the reference now say what is listed and claim nothing about summaries.
- Tests: `tests/test_results.py::test_a_check_of_one_item_has_its_row_in_the_report`; mutation `s2-single-failure-hidden` repointed, `items-passing-row-shown` added.
- **Diff review: 1 received, 1 reproduced by reading `results.py` (`MAX_ITEMS`), 1 fixed:** the documents said each row is listed, where a check keeps at most 60 and counts the rest.

## 2026-12-11: The mutation tool proves its tests pass before it trusts them to fail

From a cold read of the tool the same day. `tools/mutation_check.py` reads any failing test run as a kill.

- **Each set of tests a mutation names is run with nothing mutated, in a copy, before any mutation; a set that fails stops the run.** Reason: a misspelt or renamed module, or one that fails when run on its own, would otherwise kill every mutation given to it. Checked by hand: a mutation pointed at `tests.test_clii` stops the run with "tests named by a mutation fail with nothing mutated". Cost: one extra pass over the named test sets (87 today), run in parallel. Reverse: the `named` block in `main`.
- **`--changed` reruns a mutation that names no tests whenever anything under `tests/` changed.** It runs the whole suite, and was skipped before unless its source file changed.
- Not changed: the tool cannot tell a skipped test from a passing one, so the `dv-*` mutations survive without `jsonschema` (`AGENTS.md`, Commands: run it with the interpreter that has the extra); `--changed` does not see an untracked file.

## 2026-12-11: The count of rows left out, and two smaller things

From the second adversarial pass and a cold read of the code, all older than the day's changes.

- **"N more item(s) are not listed" is printed only where a row that did not pass may be among them.** A check keeps 60 rows, those that did not pass first. Where a kept row passed, every row left out passed too, and the line under "Items that did not pass" suggested failures that were not there (an MCP server with 71 tools, one of them failing: "11 more"). `items_omitted` in `results.json` is unchanged. Reverse: `results.py::report`.
- The limits bullet for an incomplete run says "a check, or an item within one", as the count line does.
- The pacing notice's reason "its address is not loopback" had no test: one assertion and a mutation (`pacing-why-loopback-text`).
- Parked: a value in the target URL's query that the portal repeats (above, "Parked for the owner"). The reference states the limit.
- Tests: `tests/test_results.py::test_rows_left_out_are_counted_only_where_one_may_not_have_passed`, `tests/test_mcp_static.py::test_failures_are_kept_when_there_are_more_tools_than_rows`, `tests/test_cli.py::test_fast_interval_is_raised_for_any_other_address_and_said`; 4 mutations.
- **Diff review: 1 received, 1 reproduced by reading `redact.py` (`SAFE_QUERY`), 1 fixed:** the reference's new note did not say that a value under a paging or shape name is written in the clear.

## 2026-12-11: A portal URL with a query or a credential is refused

Settled by the owner on 2026-12-11: of the three options parked that morning for a query value the portal repeats (refuse, register as secrets, leave documented), refuse. The parked entry is removed.

- **`check`, `questions` and `tasks` refuse a portal URL with a `?` or with userinfo: exit 2, before any file is opened, any variable read or any request made.** Reason: a query is sent to the portal, and a portal that repeats a value from it (an error message) had it written in full, where the target line showed `REDACTED`; hiding the value everywhere has costs of its own (the plan review of that option: 10 findings). A credential was dropped silently. The words of the refusal repeat nothing of the URL. Reverse: `netpolicy.portal_url` and its three callers (`cli.main`, `Fetcher.__init__`, `Run.__init__`).
- **Cost:** a portal reachable only with a query in its address (a preview token) cannot be checked. An `--mcp` endpoint keeps its query, as before.
- **`access.robots-agents` is no longer judged with a query,** there being none: `test_the_page_is_judged_with_its_query` keeps its path half, and mutation `rg-query-dropped` is retired (it is now equivalent).
- **`compare`: `access.robots-agents` joins the findings that are of the target page.** Two runs of different pages (an older run with a query and a new one without; or `/` and `/data/`) no longer report it as changed: `robots.txt` is judged for the page asked for. Found by the plan review. Reverse: `compare._OF_TARGET`.
- **Plan review: 6 received, 6 taken** (the URL is checked before auxiliary files are read; `Run` holds its own target to the rule; the robots test and its mutation; the planted-secret cases keep running on clean URLs, with refusal cases beside them; the comparison with an older run; `@` and `?` where they are legal: a path, a fragment).
- Tests: `tests/test_netpolicy.py::test_a_portal_url_holds_no_query_and_no_credential`, `tests/test_secrets_e2e.py::test_a_portal_url_with_a_query_or_a_credential_is_refused_and_not_repeated`, `tests/test_fetcher.py`, `tests/test_run.py` (class `Target`), `tests/test_compare.py`; 12 mutations added, 1 retired, 1 repointed.
- **Diff review (security): 2 received, 2 reproduced by reading the code, 2 fixed:** the reference said an MCP endpoint's query values are hidden wherever they appear, where a value under 6 characters is not held as a secret (`Redactor.register_secret`); and `compare` took `https://HOST` and `https://HOST/` for different pages (`_same_page` now compares what was requested).

## 2026-12-11: A small batch from the roadmap

Asked for by the owner on 2026-12-11.

- **The budget estimate is `20 + 4 * datasets`** (was `10 + 5`). Requests to the portal in the four complete runs on disk that day: 56 and 60 at a sample of 10, 45 at 8, 91 at 20; the old estimate gave 60, 60, 50 and 110, the new one 60, 60, 52 and 100: never under, 9 over at 20. The default budget still covers a sample of 10. Reverse: `cli.likely_requests`.
- **`compare` prints, for each condition of two task runs, correct of all the trials both runs set out to make, completed or not** (the questions both asked, times the attempts both made). The parked entry is removed. Reason: over the pairs both completed, a run that lost trials to a limit or a refusal and was right in the rest reads as well as one that completed them all. It is of the two runs compared, not of runs named with `--common-with`. Reverse: `compare._tasks` (`right`) and `_spread`.
- **`access.robots` says what the file holds for this client** ("it addresses this client, by name or as any agent (*)", "it does not address this client, so nothing is disallowed to it"), not the fetcher's word for it ("rules"). `evidence.robots` is unchanged.
- **`report.md` links `docs/checks.md` above the findings:** why each check is there, how strong the evidence is, and which agents the robots checks name. One link, no order of importance: a ranking would be a score. The link is to the repository's `main`.
- **`--same-sample` takes the directory a run wrote to**, as `compare` does.
- Tests: `tests/test_cli.py` (the budget cases; `test_same_sample_takes_the_directory_a_run_wrote_to`), `tests/test_task_record.py::test_correct_is_also_counted_over_every_trial_both_runs_set_out_to_make`, `tests/test_robots_grading.py::test_the_robots_finding_says_what_the_file_holds_for_this_client`, `tests/test_results.py`; `tests/fixtures_expected/validation.txt` regenerated (nine new lines, nothing else); 12 mutations added, 3 repointed.
- **Diff review: 5 received, 5 reproduced by reading the code, 4 fixed, 1 left:** the all-trials count shrank when a run named with `--common-with` asked a question differently (it is now over the questions the two runs share); a pair recorded twice was counted twice; "it has rules" was said of a group with none; `--same-sample` opened its file to block (it now reads as `compare` does: a pipe with no writer is an error). Left: the link to `docs/checks.md` is a bare URL, which some renderers do not make a link. A report holds no Markdown link at all, so that none in it can be a portal's (`tests/test_secrets_e2e.py`, `PlantedInPortalContent`); the tool's own link is not worth the exception.
- No mutation reverts the non-blocking read: its test would then wait on a pipe until the mutation tool's time limit. The test (`test_same_sample_takes_the_directory_a_run_wrote_to`, the pipe case) stands on its own.

## 2026-12-11: `--test-disallowed-api`

Settled by the owner on 2026-12-11 (`PLAN.md`, revision 10), after a look at six production CKAN portals of which five carry the `Disallow: /api/` CKAN ships: an option to test the API all the same, off by default, not a change of the default. The owner tagged `v0.7.0` at `0f64e0a` that day; that parked entry is removed.

- **`check --test-disallowed-api` makes the run's API requests to the portal though `robots.txt` disallows them; what the file says is still reported.** Reason: on such a portal the operator learned what the file tells agents and nothing of what an agent that reaches the API finds, and many agents reach it (those that do not follow the file for a user's request, and any that runs code). The file is the portal's request, so the option is worded for a portal the user operates or has agreement to test; the tool cannot know which, and says in the report that the file was not followed. Reverse: `Fetcher.robots_waived` and its one use in `_run`.
- **What is waived is as little as serves that:** a disallow that was read, of a request with one of the API purposes, to the portal's own origin, as the caller named it. Not where a redirect leads, not another origin, not a model's request, not a file that could not be read, not `Crawl-delay`, never a refusal. The "authentication required" exception is as before, waived request or not (stated; no test of its own).
- **The decision is recorded as `robots.txt` gave it,** so `access.robots-api` and `access.robots-agents` read as without the option. The count of requests made is the fetcher's (`robots_waived_sent`), written to the evidence of `access.robots-api` whatever that finding's status: a probe for the platform that was not found is made and counted though the finding does not judge it.
- **No schema change.** The count is in evidence (an open object); `run` takes no new member without a schema version. `compare` reads it there.
- **An MCP server is still not handed the portal's origin** where `robots.txt` disallows the API. A profile that hands no origin over (DKAN's) is walked over the sample the option made possible: the server reads its own installation, and the operator named both it and the option. Reverse the first: `checks/mcp.py`, where `portal_api_disallowed` is set.
- **Not for `questions` or `tasks`.** A model's requests follow `robots.txt`, so a task test on a stock CKAN still shows what an agent that follows the file finds. Whether a task run should be able to show the other kind of agent is left to the owner.
- **Plan review: 6 received, 6 taken** (a redirect from a waived request is judged as ever; what the MCP walk may still do is said, not promised away; the count is the run's, not the finding's; the summary does not say every disallowed request was made; the authentication exception is stated; the test of a model's request uses the same URL and purpose as the tool's own).
- **Diff review (security): 2 received, 2 reproduced by reading the code, 2 fixed.** A DKAN data dictionary link is the publisher's text; under the dictionary prefix it could name another route (an item's revisions), which went out under the waiver with the purpose `dictionary`. Only the route the API gives a dictionary keeps that purpose now; any other link under the prefix is `dictionary-path`, still a request to the portal's API for `access.robots-api`, and not waived. And a request whose connection failed was counted as made: the count and the mark are now of requests that reached a server.
- Tests: `tests/test_disallowed_api.py`, `tests/test_cli.py::test_the_api_of_a_portal_whose_robots_disallows_it_is_tested_when_asked`; 23 mutations added, 5 repointed. No mutation removes the test that the rules were read and said no (`allowed is False`): an origin whose `robots.txt` was not read is stopped before that line is reached, so the mutation changes nothing a test can see. The guard stays, as a second line; `test_a_robots_file_that_was_not_read_waives_nothing` holds the behaviour.

## 2026-12-11: Two report details

Asked for by the owner on 2026-12-11.

- **A distribution's row in "Items that did not pass" names the sampled dataset it is of** (`` `resource` of dataset `dataset` ``). Reason: a resource identifier alone does not lead back to a dataset page. Worked out when the report is written, from the keys as the checks gave them: item keys in `results.json` are unchanged, so `compare` matches rows across versions and no schema changes. Only in the checks made over distributions (`OVER_DISTRIBUTIONS` in `results.py`). The first sampled dataset that lists the distribution is named; a key that is itself a sampled dataset stands alone. Titles stay out: they are portal text.
- **The terminal lists the checks by layer,** as `report.md` does. `access.robots-api` is judged last and was printed after the API and MCP lines; it now reads with the other access lines. The order of `findings` in `results.json` is unchanged.
- Tests: `tests/test_results.py::test_a_distribution_row_names_the_sampled_dataset_it_is_of` and `::test_the_dataset_a_row_is_of_is_redacted_and_follows_the_rows_kept`, `tests/test_cli.py::test_the_api_of_a_portal_whose_robots_disallows_it_is_tested_when_asked`; 8 mutations added.
- **Diff review: 2 received, 2 reproduced by reading the code, 2 fixed.** The label was looked up by key in any check, so a resource a portal named `api` labelled the one row of `api.description`; and by the redacted key, so two resources that redaction made read alike were both given the first one's dataset.
- Left: `api.pagination` has a row keyed `row-limit` beside its distribution's. A sampled resource with that identifier would give that row a dataset. The two rows would already share a key in `results.json`.
- **A tag for 0.8.0.** The version was raised on 2026-12-11 at the owner's word, for the changes after `v0.7.0`: `check --test-disallowed-api` (`phases/test-disallowed-api.md`), a new option; the two report details above; and responses closed with their connections (the entry below). No schema change. The tag and its push are the owner's.
- **A second production portal in `docs/evidence.md`:** a plain run of a production CKAN whose `robots.txt` allows the API, made at the owner's word on 2026-12-11. The report was read against its request log.

## 2026-12-11: Responses are closed with their connections

Found by the CI run for 0.8.0 (Python 3.13 only, three runs of three): `tests/test_task_command.py` saw `ResourceWarning: unclosed <socket.socket [closed] ...>` in a command's error output.

- **The fetcher closes the response it read, then the connection** (`_PinnedConnection.finish`, in the `finally` of the portal, model and MCP request paths). `http.client` keeps no hold on a response that ends with its connection (`Connection: close`, which every request sends), so `conn.close()` alone left the response's reader, and the socket under it, open until the response was read to its end or collected. Wherever a body was not read whole (a HEAD, a cap, a refusal, a redirect, an event stream left once it answered), the socket waited for the collector. Present since the fetcher was written; no request, finding or log entry changes.
- Not reproduced on the local interpreter (3.15), where the response is released when the function returns. Confirmed there by holding each response: before the change 2 of 6 in the new fetcher test were open after their fetch, and tests across the fetcher, MCP and model suites left one or more open.
- Tests: `tests/support.py::closes_what_it_opens`, run at the end of every test of `tests/test_fetcher.py`, `tests/test_mcp_client.py` and `tests/test_model_egress.py` (each response closed, no connection holding a socket); `tests/test_fetcher.py::test_a_response_is_closed_with_its_connection_whatever_was_read_of_it`; 5 mutations added.

## 2026-12-11: `suggest`

Settled by the owner on 2026-12-11 (`PLAN.md`, revision 11): both drafts, for version 0.9.0.

- **`suggest RUN` drafts `robots-draft.txt` and `llms-draft.txt` from a check run's `results.json`.** Reason: a report that fails `access.llms-txt` or `access.robots-api` did not say what to write, and on a stock CKAN the run ends at the `robots.txt` rule.
- **The `robots.txt` lines are only for the case the run can place:** this tool disallowed, under the `*` group. Not where only named agents were disallowed, and no group per agent: the run holds neither the file nor which group decided. Reverse it by recording the deciding group for each agent token in the evidence of `access.robots-api` (a schema note, not a version: evidence is open).
- **One route per line, bounded** (`PATH$`, `PATH?`, or `PATH/` with the commented `Disallow` below), fixed text in `suggest.ROUTES`, held to the adapters by a test over a run of each fixture. `package_search` and DKAN's search are included though `check` does not request CKAN's: the task test names them to a model.
- **`requests.jsonl` is not read.** It would need its own bounds and a proof that it is the run's; nothing in the drafts needs it.
- **Nothing of the results file is copied as text.** Origin, date, version, base path, crawl delay and an advertised description URL are parsed and written anew, or left out. The catalogue's address and an MCP endpoint are `TODO` lines: the run does not record where the catalogue was found, and the run's MCP address may be private.
- **A run that did not detect the platform takes `--platform` and `--base-path` together,** and the drafts say so. Refused where the run recorded its own.
- **Plan review: 10 received, 10 taken** (`phases/suggest.md`).
- **`access.robots-api` records how many of the requests disallowed to this client were on the portal's own origin** (`disallowed_to_this_client_at_portal`, in evidence; no schema change). `suggest` drafts lines only where that is above zero, and not at all for a run without it: a denial on another host after a redirect is not the portal's file.
- **Where an identifier follows a route, the draft offers `# Disallow: PATH/*/` as a comment.** A robots pattern cannot say "one segment": `Allow: PATH/` admits an item's revisions and whatever else lies beneath. A `Disallow` keeps that out, but as a line it would close paths a file with a narrower rule allows today, and a draft closes nothing. The operator takes it up or not; the draft says what each choice does.
- **The drafts are written by the writer `results.json` is written by** (`results.publish`, taken out of `Results.write` unchanged): the directory held open, every file or none, nothing replaced, and only this call's own file taken back.
- **Diff review (security): 5 received, 5 reproduced by reading the code, 5 fixed:** the first draft was taken back by path after the directory could have been swapped; an identifier route admitted everything beneath it; a denial on another origin alone produced lines for the portal's file; a base path could hold a dot segment; a crawl delay that is an integer too large for a float raised.
- Tests: `tests/test_suggest.py`, `tests/test_robots_grading.py::test_the_rule_is_not_named_for_a_denial_on_another_origin`; 34 mutations added, 9 moved with the writer.
- **Second diff review (security): 3 received, 3 reproduced, 2 fixed, 1 left.** Fixed: a `Disallow` line in the draft could close paths the file allows (now a comment); a file a broken test wrote was committed at the repository root (removed; the test no longer writes outside its directory). Left: the writer follows a link given as the output directory itself, for `suggest` as for `check` since `Results.write` was written. Reason: `--out` is the operator's word and a linked directory is a fair destination; nothing is written through a link inside it, and nothing there is replaced. Reverse it by opening the directory with `O_NOFOLLOW` in `results.publish`, which would refuse such a destination for every command.
- **A tag for 0.9.0.** The version was raised on 2026-12-12, as the owner settled with the plan, for `suggest` and the evidence key it reads. No schema change. The tag and its push are the owner's.

## 2026-12-12: Public portals are not named

Settled by the owner on 2026-12-12: runs on public portals are not named; `docs/evidence.md` keeps to the test sites for now.

- **The two production CKAN rows are removed from `docs/evidence.md`,** and one sentence says that production portals were run and are not named. `README.md` and `phases/report-wording.md` no longer name a portal. This replaces the earlier entries that a production portal would be named there.
- Left: earlier commits, pull requests and the tag `v0.8.0` hold the names; removing them is a history rewrite, which is the owner's. A third-party MCP server's own tool list in `tests/data/ckan-mcp-server-tools.json` gives portals as examples; it is that server's text, not a run.
- Reverse it by restoring the rows from the commit before this one.

## 2026-12-12: Where a check did not pass, the report says where its reasons are

- **Each layer's table in `report.md` is preceded by the address of that layer's section of `docs/checks.md`, where a check of the layer did not pass.** Reason: both README trials asked what to fix first; a ranking is a score, and the page already says why each check is there and how strong the evidence is. A bare address, as the one under Findings: no link is written into a report. Per layer and not per check: the page's rows have no anchors. `results.json` is unchanged. Reverse it by removing `results.WHY`.
- **The hint for the `validate` extra names a checkout** (`pip install '.[validate]'`), in `--help` and the error. The package is not on PyPI; `docs/reference.md` already said so.
- Tests: `tests/test_results.py::test_a_layer_where_a_check_did_not_pass_gives_the_address_of_its_reasons` and `::test_each_layer_s_address_is_a_heading_of_the_page`, `tests/test_cli.py::test_help_names_the_install_that_works_for_the_validate_extra`; 6 mutations added.
- **Diff review: 2 received, 2 reproduced by reading the files, 2 fixed:** the reference still said the tool prints an install line that does not work; nothing held the hint in `--help`.

## 2026-12-12: Local test sites in place of a public case study

Settled by the owner on 2026-12-12: no public portal for now; two local test sites, DKAN and CKAN, with invented federal data and a working MCP server each. The DKAN site is a new one, apart from the owner's development site.

- **One sample for both platforms** (`tools/fed_sample.py`): an invented department, 20 datasets as DCAT-US 1.1, one dataset for each of nine edge cases, named in a manifest; `--clean` leaves the cases out. Bureau and program codes use 999, which no agency has.
- **A loader and a state switcher for each platform** (`tools/dkan_fed_sample.py`, `tools/dkan_state.py`, `tools/ckan_fed_sample.py`, `tools/ckan_state.py`). A state changes one thing (`robots.txt`, `llms.txt`, the home page's API link, JSON-LD, `/data.json`), so two runs differ by a known change. They touch a `ddev.site` name or `localhost:8443` only.
- **The DKAN site gets a test module of two pages** (`oac_test`, written by the loader): a fresh install has no home page an anonymous visitor can read and no dataset pages, and the tool is refused at its first request.
- **The DKAN loader leaves `publisher.subOrganizationOf` out.** DKAN's dataset schema takes a name there; DCAT-US 1.1 takes an organisation; neither form is valid to both.
- **`dkan_mcp_server` is taken from its `1.0.x` branch:** release 1.0.0-alpha7 asks for an `mcp/sdk` that Composer blocks for a security advisory. Reverse it when a newer release is out.
- **CKAN's `/data.json` is a file the proxy serves,** written by the loader. Not an extension: none was verified to write DCAT-US 1.1 for CKAN 2.11.
- **`PLAN.md` Phase 4's public case study is not done and is not replaced in the plan:** the `check`, `suggest`, apply, `check` loop on these sites is recorded in `docs/local-dkan.md` and `docs/evidence.md`. Changing the plan's wording is the owner's.
- **Diff review: 7 received, 7 reproduced by reading the code, 5 fixed, 2 left.** Fixed: the non-public dataset's file and the whole catalogue sat under DKAN's public files; the CKAN loader's `--replace` purged every dataset of the organisation, not the sample's own; the stock `robots.txt` was kept in a folder a reload deletes; the coverage table named runs by the last part of their path, so two of one name were one; the clean sample kept the 40,000-row table. Left: `--replace` on DKAN goes on when the revert of an earlier load fails (an earlier load that is not there fails the same way, and the load that follows is whole); `tools/ckan_state.py` reads CKAN's own `robots.txt` with `urllib` inside the CKAN container (the fetcher rule is the package's; the tools that load a local site are not the tool).
- What the sites cannot show is in `docs/local-dkan.md` ("What the states cover"). Tests: `tests/test_fed_sample.py`.

## 2026-12-12: A test plan for the local sites

- **`docs/test-plan.md` lists the runs to make against the two local sites, by command, site and state, with what each should find.** Reason: the owner asked for thorough local testing and a test plan once the sites were set up. Each row is marked `run` (made on 12 December, result shown) or `to run` (expectation from the design, not yet observed).
- `tasks` rows use a scripted model. A real-model run on the sites spends money and stays parked.
- Reverse it by removing the page and its link in `docs/local-dkan.md`.

## 2026-12-12: First pass over the test plan

Every row of `docs/test-plan.md` was run on both local sites; the page now shows results, not expectations.

- **`tools/dkan_state.py` waits for ddev's file sync (`ddev mutagen sync`) and takes the stock `robots.txt` from Drupal's own copy** (`core/assets/scaffold/files/robots.txt`), not from a copy of the served file. Reason: a run started at once read the old file; the kept copy had an earlier state's lines in it, so `closed-api` closed nothing.
- **The CKAN loaders refuse where `datapusher` or `xloader` is on** (`ckan_sample.no_pusher`). Reason: the plugin loaded each uploaded file again and eight tables held every row twice. The fix on the site is to take it out of `CKAN__PLUGINS`. The CKAN runs recorded earlier today were made on the doubled tables; their check counts are the same on the corrected ones.
- **Left open, for the owner:** `compare` reads a run that detected no platform as a run of another platform, so the documented `check`, `suggest`, apply, `check`, `compare` loop from a closed API lists every change as not comparable; and `compare` does not report a change of the catalogue's declared version. Either is a change to what `compare` says two runs are.
- Test: `tests/test_fed_sample.py::ForCkan::test_a_site_that_loads_uploads_itself_is_refused`.

## 2026-12-12: `compare` and a run that detected no platform; the declared DCAT-US version

Settled by the owner on 2026-12-12: fix both gaps the first pass over the test plan left open.

- **A run that detected no platform and one that did, of the same origin and the same target page, are runs of one portal to `compare`.** The note reads "the first (or second) run detected no platform". Checks both made are compared; each the stopped run could not make is "one run could not test this", as before. Reason: the documented loop (`check` stopped by `robots.txt`, `suggest`, apply, `check`, `compare`) listed every change as not comparable. Another origin or another target page is still not the same portal. Two runs that each detected no platform already compared.
- **Where `catalogue.dcat-us-fields` records a different `dcat_us_version` in each run, `compare` says so in one line** (`declared` in its result). Not a changed finding: the check can pass under either version's schema. Only `1.1` and `3.0` are printed; any other word in a file reads "none this tool knows". A file without the member gives no line.
- **Diff review: 5 received, 5 reproduced by reading the code, 5 fixed.** `access.robots-api` of a run stopped by something other than `robots.txt` judged every platform's probes, so it is not compared; a target with a redaction in it is no known page; the version line no longer says the catalogue "changed" (the runs may be of two portals) nor that the rules differed where one run named no version this tool knows; the README no longer says every check the stopped run missed is listed (one both runs could not make has the same result in each).
- Task runs are untouched: `_settings_apart` still wants the same detected platform.
- Tests: `tests/test_compare.py::test_a_run_stopped_before_the_platform_compares_with_the_run_after_the_fix`, `::test_a_change_of_the_declared_dcat_us_version_is_said`; 15 mutations added.
- Reverse it by removing `_undetected` and `_declared` from `compare.py`.

## 2026-12-12: A trace of a task run, and a page of it

Settled by the owner on 2026-12-12: an opt-in transcript, not a timeline of what is already written. `PLAN.md` revision 12; `phases/trace-view.md`.

- **`tasks --trace` writes `trace.jsonl`; `trace RUN_DIR` writes `trace.html`.** Off by default: a task run otherwise writes no text a model or a portal produced, and that stays so.
- **Recorded for a call the client ran only.** A refused call leaves the client's fixed words and no name or arguments, as the solver withholds them from the model.
- **No question id in the trace or the page:** a hand-written question's id is made from its answer. Trials are joined to `results.json` by their place, questions are numbered.
- **Cleaning, on each value before it is serialised (a value that is not text, leaf by leaf, then once whole):** what cannot be seen is taken out; the MCP client's session ids; an address that starts with a scheme or a `/` is read as a URL; then `Redactor.data` and `Redactor.secrets`; then the MCP client's cleaning again.
- **`Redactor.data` is new: `Redactor.text` without the rule for values a record labels (`"name": value`, `name: value`); `name=value` is still taken.** That rule reads `"keyword": [...]`, `"author": ...`, `monkey_count=12` as a credential's name and value, and took them out of every record in a trace. In a trace they are the data, and the model was shown them. Cost: a portal that publishes `"password": "..."` in a record has it in the trace, as the model had it. `Redactor.text` and everything that uses it are unchanged. Reverse it by calling `text` in `Trace._clean`.
- **One rule for what cannot be seen (`trace.hidden`): the recorder takes such characters out before cleaning, the page marks any it finds and takes none out.** The page's first rule was wider than the redactor's and deleted: a secret split by a carriage return passed the cleaning and was joined on the page. The rule is controls, format characters, surrogates and a named list; not unassigned or private-use characters, which differ between versions of Unicode. URLs keep the query policy of `requests.jsonl` (paging and shape values stay): not a second policy. The plan review asked for every query value to go; not taken, since `requests.jsonl` already holds those URLs.
- **The trace is published in the same set as the other files** (all or none), composed in memory under one byte budget (16 MiB) that the reader shares. A recorder error drops the trace, never the run.
- **Both files are mode 0600.** `publish` takes the names to write so.
- **The page:** no script, a `Content-Security-Policy` of `default-src 'none'` with inline style only, every value from a file through one escaping function after hidden characters are removed, words printed only from this tool's lists, no address from a file made into a link, an unsent request shown without its URL.
- **The three files must be of one run:** digests in the trace's header, and order, trial and request checks. Two runs alike to the byte are one run to this check.
- **A set that holds a trace is written with no line ending translated** (the header's digests are of the bytes on disk). Not run on Windows: untested there.
- **Security review of the diff: 8 received, 8 reproduced (by a failing test or by reading the code at the line), 8 fixed.** A session id echoed with a hidden character inside it came back whole after cleaning; a quote in a query value ended the value for the free-text cleaner (an address in a call's arguments is now read as a URL); one request could be named by many calls and printed each time; a lone surrogate in `results.json` failed the write after the page's file was made; the digests were of text, not of bytes; a result was marked not shown when the provider failed after the request was written; questions were numbered among those admitted, not by their place in the file; a call that was not run listed no requests (they are listed without their addresses).
- **Phase-end reviews (plan-vs-diff, cold-read, final-adversarial, second-audit): 37 received, 37 reproduced, 35 fixed, 2 left, and 2 parts of the second audit's left** (`phases/trace-view.md`, "Stage log"). No further round: `REVIEWERS.md` caps them.
- Left: a judge's exchange is not recorded; `TRIAL_ENTRIES` (60) cannot be reached with today's trial limits (12 replies, 8 calls) and is there for a change of them.
- Tests: `tests/test_task_trace.py`, `tests/test_tracepage.py`; `tests/test_redact.py` (`Data`); 121 mutations added, 9 repaired for moved lines.
- Reverse it by removing `tasks/trace.py`, `tracepage.py`, the `--trace` option and the `trace` command; `solve` and `TaskRun` take `trace=None`.
- **2026-12-12. The shipped `dkan_mcp_server` profile names release 1.0.0-alpha8** (was commit `471f767`). The release lists the five tools with the schemas the profile holds, and its unknown-column error now lists the table's columns: `mcp.error-names-columns` passes over Streamable HTTP and stdio on the local DKAN. The test fake answers as the release does; the old answer is a fault of the fake (`no_columns`). The earlier entry on taking the `1.0.x` branch is reversed: the local site requires the release. Reverse this by setting the profile's `version` and `notes` back.
- **2026-12-13. CKAN under a path, run by hand on the local site** (`docs/test-plan.md`, section 6): every command behaves as at the root, and as `docs/reference.md` says of a path. Nothing in the tool was changed. Noted, not changed: the MCP walk's reason for calling no tool there is the word `portal-not-requested`, which does not say that the path is the cause. The site is back at the root.
- **2026-12-13. A target with a path has its own word and sentence where an MCP tool is not called** (`phases/path-refusal-wording.md`; asked for by the owner). The fetcher's word is `portal-under-path` (was `portal-not-requested`, shared with a portal that was stopped); the walk's row says (and the finding's summary, where that row is its first untested one) `the call was not made: the target URL has a path, and a profile hands a server the portal's origin alone`. Status and reason are unchanged (`not-tested`, `error`), as is every other refusal's text and what `tasks` records. A reader that matched the old word in a detail or summary no longer finds it: both are free text. No binding for origin and path was added (the owner's choice: wording only). Reverse it by returning the old word from `Fetcher._origin_bound` and removing `_WHY` from `checks/mcpwalk.py`.
- **2026-12-13. `tasks`: the `mcp` condition is `unavailable (portal-under-path)` where the target URL has a path and every tool shown takes the portal's address** (`phases/tasks-mcp-under-path.md`; asked for by the owner). Before, each such trial asked the model and had every call refused. A reader of `results.json` that expected those trials (`refused`, `portal`) now finds the condition unavailable and no trial. Left as it was: a profile with tools of both kinds is shown whole and a call to a tool that takes the address is refused (leaving tools out would change what a model is shown with no record of it in the results); the count of trials before a run still counts every condition asked for. Reverse it by removing the `never_callable` test from `TaskRun._unavailable`.
- **2026-12-13. Reviews of the `tasks` change: 14 received, 14 reproduced, 10 fixed, 4 left** (`phases/tasks-mcp-under-path.md`, "Phase end"). The three older behaviours left are about a session for an unavailable `mcp` condition and two reasons that name the wrong cause; none spends a model request.
- **2026-12-13. A model's reply is waited for up to the request's 60 seconds** (`phases/model-reply-wait.md`). The first run with a real model found every reply slower than 10 s failing as `provider-error (network)`: the socket's limit for one operation was applied to the wait for a reply that is silent until it is whole. Connecting, the handshake, writing, and an error status's body keep the 10 s. Reverse it by removing the two `conn.wait` calls in `Fetcher._model_send`.
- **2026-12-13. Reviews of the model reply wait: 12 received, 11 reproduced, 7 fixed, 4 left** (`phases/model-reply-wait.md`, "Phase end"). Left for a change of its own: a wait a provider asked for is taken out of the next request's 60 seconds, so a request after a long `Retry-After` can be sent and then cut.
- **2026-12-13. First runs of `tasks` with real models** (four local models in LM Studio over the OpenAI wire format; the local CKAN; 18 questions, four conditions; results kept outside the repository). 883 model requests, 874 answered, 9 timeouts at 60 s. Correct of 18, `alone` / `fetch` / `fetch-guided` / `mcp`: 6/12/14/11, 6/6/11/11, 2/4/16/16, 4/2/6/10. What they showed of the tool: the reply wait (fixed, above); and two templates a model can answer without looking.
- **A `keyed-value` question is not made where its answer can be had without the row:** a column with one value in every row, or a value written in a title the question shows. One generated question asked for `fiscal_year` in a table titled with its year, and two models answered it with no tool. Questions generated before, with the same seed, can differ. Reverse it by removing the two tests in `questions._keyed`.
- **`column-holder` can be guessed** (decided by the owner the same day: next entry). Three of four models named the dataset for 4 or 5 of 5 columns with no tool, from the titles (`inspection_id` in "Facility inspections"). Column names that describe their table are what a good portal has; no rule on names fixes it. The `alone` condition shows it for what it is.
- Stage review of the `keyed-value` change (codex `review_diff`): 3 received, 3 reproduced by test, 3 fixed. A value is looked for in a title as a word or number of its own, read as an answer is graded (12 is not in "2012"; 1250 is in "$1,250"); spellings the grader reads as one answer are one value; `docs/tasks.md` names the runs through the OpenAI wire format.
- **2026-12-13. `questions` no longer generates `column-holder`** (the owner's decision, on the result above). The template stays in the file format: a file that holds such a question is read, answered from the portal and graded as before, and a hand-kept file is unaffected. `questions` prints and writes three templates; the request that listed every dataset's columns for it is no longer made. Tests that need such a question make it with a helper (`tests/task_fixtures.py`, `column_holders`). Reverse it by setting `GENERATED = TEMPLATES` and restoring the block removed from `questions.generate`.
- Stage review of that change (codex `review_diff`): 2 received, 2 reproduced by reading, 2 fixed (the test plan says which counts a run made today gives; the test helper makes nothing where a title cannot be shown).
- **2026-12-13. A wait before a model request is not taken out of the request's 60 seconds** (`phases/model-wait-outside-call.md`). After `Retry-After: 40` the request that followed had 20 s, was written, and was cut as a timeout a provider may bill. The request's time now starts when the wait ends; the run's end still bounds both, and is checked again on waking. One post can take up to 120 s. Reverse it by setting the deadline before the sleep in `Fetcher._model_post`.
- **2026-12-13. Reviews of the wait change: 12 received, 12 reproduced, 9 fixed, 3 left** (`phases/model-wait-outside-call.md`, "Phase end"). With it: a request cut at this client's own deadline sets no backoff for the next request.
- **2026-12-14. A hosted run of `tasks` on the local CKAN, started by the owner** (`claude-sonnet-5-5`, the Anthropic provider; 13 generated questions, four conditions, `ckan-mcp-server` over stdio; results kept outside the repository). 133 model requests, all answered; 846,109 tokens (820,395 in, 25,714 out), about 1.90 US dollars at the prices given. Correct of 13: `alone` 0, `fetch` 13, `fetch-guided` 13, `mcp` 12 (one cut short at a reply's 4,096 tokens). Tokens in by condition: `fetch` 539,967, `mcp` 159,236, `fetch-guided` 115,069: without guidance the same answers cost about five times the input. The same questions on a local model the day before (`gpt-oss-20b`): 0, 3, 11, 11. A four-question run before it ended at its own allowance of 150,000 tokens after 8 of 16 trials, as it should.
- **2026-12-14. `tasks --reply-tokens N`** (`phases/reply-tokens-option.md`; asked for by the owner): the most one reply may be, 256 to 16,384, default 4,096 as before. It was a fixed limit; one trial of the hosted run met it. A reply the provider ended at the limit is read as that however long its text (it was `provider-error (malformed)` past 100,000 characters). `--max-tokens` must be at least 5,904 more. The bounds line printed before a run now says the value. Left as it is: a provider that refuses the value answers 400 at every trial and the run goes on. Reverse it by removing the option and passing no `trial` to `TaskOptions` in `tasks/commands.py`.
- Reviews of the option: 19 received, 19 reproduced, 17 fixed, 2 left (`phases/reply-tokens-option.md`, "Phase end").
- **2026-12-15. A tag for 0.10.0** (asked for by the owner). The version is raised for the trace view, `tasks --reply-tokens`, the work on a target under a path, the `compare` changes and the fixes the real-model runs led to. No schema change. A CI run on the release branch comes before the tag.

- **2026-12-15. Repository move.** Use the renamed GitHub repository as the canonical source in package metadata, the crawler contact and report links. Derive the checks page from the same URL. Keep the crawler token and saved evidence stable. The owner registered `portalscope.dev`. Keep the source link on GitHub until a site is published. To change the destination, update the repository constant, metadata, documentation and link tests together.
- **2026-12-15. Documentation follow-up.** During the link review, the cold reader found that the README development example omits the validation extra needed for mutation tests (see AGENTS.md), and that the behavior summary omits exceptions for authorized API checks, authentication refusals, task requests and traces (see docs/reference.md and docs/tasks.md). Keep that wider copy review separate from the repository move. Revisit both sections together with the command reference.
