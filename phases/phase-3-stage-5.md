# Phase 3, stage 5: the MCP condition

Tier: Full. Parent: `phase-3.md` (ledger T7, and T10 for the MCP caps). This stage lets a model use the portal's MCP server, through the layer 5 grant and profile and no other way. It adds no new path to the server: every call is `McpClient.call(capability, **inputs)`, which the grant authorises and the channel sends.

Status: **built.** Plan review: codex `review_plan`, 11 received (10 major, 1 minor), all accepted and folded in below. Three were shown by the reviewer's in-memory checks (a three-character endpoint credential passes `Redactor.secrets`; both shipped `get_dataset` rules extract nothing; a page of 100 rows cut at 20,000 characters is not JSON).

## What a model is given (`tasks/mcptool.py`)

One client-written tool per capability the pairing approved (`channel.capability(c)["state"] == "approved"`), named for the capability, never for the server's tool:

| Tool | Arguments (only those the profile's bindings take) | Description (client text) |
|---|---|---|
| `search` | `keyword` | Search the portal's datasets for one word or phrase |
| `get_dataset` | `dataset` | One dataset's metadata, by its identifier |
| `get_schema` | `resource` | The columns of one table, by its identifier |
| `query_rows` | `resource`, `limit` (1 to 100), `offset`, `columns` | Rows of one table |
| `sample_rows` | `resource`, `limit` | A few rows of one table |

- The definitions are constants here. **Nothing the server said is in them**: not its tool names, descriptions, schemas, annotations or `instructions`. A capability the profile lacks, or whose tool was not approved (not listed, a changed schema, says it writes), has no tool.
- With no capability approved the condition is `unavailable` (stage 6 reports why).

## A call

1. **The portal's stops come first, whatever the profile binds.** Before each call: where this tool would not itself request the portal now (`Fetcher.portal_stop()`, the word layer 5 already uses for an origin binding), nothing is dispatched: `portal-robots` and `portal-not-requested` end the trial as `refused (portal)`, `portal-budget` as `limit (portal-requests)`. On HTTP at another origin and on stdio alike. Layer 5 applies this only to a profile that hands the origin to the server; a task run applies it to every call, because a server answering from its own store is still answering about a portal that told this client to stop.
   - **The robots decision must be known.** Where `robots.txt` was never read for the portal's origin, `portal_stop()` says `portal-robots` too: no model-driven call is made on an unread policy.
   - **A denial met during the run counts.** `portal_api_disallowed` is set by the run's preparation (the layer 5 rule, over the run's own API requests) and also by a fetch trial: a task fetch that `robots.txt` disallows on a path under the adapter's API root (`Adapter.api_root`) sets it. So an MCP trial after it sends nothing.
   - **A resource this client was refused is not asked of the server.** The run keeps the identifiers of datasets and resources whose direct API request answered "authentication required" or was refused: from the questions' preflight, and from a fetch trial (the identifier in the marked route's target, by `Adapter.named(target)`). A call naming one is refused in client text with zero calls, as the layer 5 walk skips such a resource. Where the run knows a dataset by two names (CKAN's id and name) both are kept. Stated limit: an alias the run never saw is not matched.
   - **Counters are not shared, stops are.** MCP requests are counted by the MCP path's own caps even when the endpoint is on the portal's origin (Phase 2's policy, unchanged); a refusal at that origin stops both. The parent file's "everything sent to the portal's origin" is corrected to say so.
2. **The arguments are the model's, checked more narrowly than layer 5 checks its own.** The model's object must name only arguments the tool defines. An identifier has the identifier shape. A keyword is 1 to 80 characters of letters, digits, spaces and `-_.'` (layer 5's own keyword is a constant; a model's is held to words). A column name is one printable line of at most 128 characters; at most 50. `limit` 1 to 100, `offset` to 1,000,000. The grant then validates again and builds the server's arguments from them and from the profile's constants and origin binding. A destination is never the model's to give.
   - This is the one widening of layer 5's rule that no server-derived text is an argument: what a model read in one result may come back in the next call, **in those shapes only**. It goes to the server that sent it, and to the model as the structured arguments of its own earlier call (stage 3 sends back the calls that ran). T13's marker rule is worded for it: outside data fields a marker can appear only as an argument the client accepted.
   - No argument holds one of this run's secrets, an MCP credential however short (`Fetcher.mcp_hides`, which knows the endpoint's query values and hidden path pieces by equality), or the session's id.
3. **Refused before sending** (client text; the call is counted and not sent back): an argument the tool does not define, a value the grant refuses (`input`, `arguments`), a value that holds one of this run's secrets.
4. **One absolute end for everything sent to the server.** `Fetcher.mcp_until`, set once by the run, bounds every exchange on the MCP path: the opening, the listing, each call, a reply to a server's own request, the teardown; on HTTP and on stdio. Past it nothing is written. Stopping a local program has its own short allowance (Phase 2's), which is cleanup, not traffic.
5. **What ends the trial, said by the layer that stopped it and kept.** The client records the first terminal cause as a fixed word (`McpClient.stopped`): `time` (the run's end, before or during an exchange), `requests` (the path's request, message or connect cap, or its session deadline), or `lost` (anything else that ended the session: a refusal at the server's origin, a protocol failure, the pairing withdrawn). A later trial reads the same word, so a cap is never reported as a refusal. The trial's outcomes: `limit (time)`, `limit (mcp-requests)`, `refused (mcp)`; and from the grant, `limit (mcp-calls)`.
6. **What the model gets** for a call that was sent:

| The answer | Note (client text) | Data |
|---|---|---|
| A result from which the rule extracted rows or field names | "The server answered." and, where the rule gives them, the total, whether the answer says it is partial, and how many rows are shown of how many | one JSON document written by the client: `fields`, then as many whole `rows` as fit in the field (20,000 characters), each decimal as the server wrote it |
| Any other result (no rule; a rule that extracts neither, as both shipped `get_dataset` rules; an answer the rule cannot read) | "The server answered." | the result's `structuredContent` where it is an object, else its first text item, cut by the field and said to be |
| `isError` | "The server said the call failed." | as above |
| A JSON-RPC error | "The server refused the call." | none |
| The server asked for input | "The server asked for input, which this tool does not give." | none |

- **Everything server-derived is checked in the form it will be shown**, value by value, names included: the session's id (the client's own cleaning), this run's registered secrets, and an MCP credential standing alone however short. A string that holds one is cleaned; a number whose digits are one (a session id of digits sent back as a total or a cell) is dropped: the total is not stated, the cell is `null`.
- The reading's `total` and `truncated` are in the note as the client's words, after that check. Row values, field names and text are data.

## Caps

`Fetcher(mcp_max_calls=)` sets the grant's cap; the `tasks` command (stage 9) passes 120, and `McpLimits(max_requests=160)`. Both are reported. The layer 5 walk's own page cap does not apply here: the trial's tool-call cap does.

## Tests (ledger T7)

On the fake servers of stage 7 of Phase 2 (`tests/mcp_fake.py`, DKAN and CKAN shapes), over HTTP and stdio:

| Claim | Test |
|---|---|
| Client-written tools only | Markers planted in every server-controlled text (tool names, descriptions, schema titles, annotations, `instructions`, server name) appear in no system prompt, tool definition or message of any turn; markers in results appear only inside data fields |
| Only approved capabilities | A profile lacking one, a changed schema, a tool that says it writes, an unlisted tool: no tool is defined for it, and a model that calls it anyway gets "no such tool" with zero calls on the wire |
| The grant builds every call | The wire shows the profile's tool name and bound arguments; a model argument named `server_url`, `url`, an unknown name, a non-key identifier, a limit of 101, 51 columns, a keyword with `://`: refused, zero calls; the CKAN profile's `server_url` is the portal origin whatever the model sends |
| The portal's stops | With `robots.txt` disallowing the API, with the portal's origin stopped by a 429, and with its budget spent: zero calls, on a server at another origin and on stdio, with the DKAN profile (which binds no origin) and the CKAN one |
| Caps | The grant's cap ends the trial as `limit (mcp-calls)` and the next call sends nothing; the transport's request cap as `limit (mcp-requests)` |
| The run's time | Past `mcp_until` nothing is written: not a call, a reply to a server request, nor a teardown; a slow answer ends at it on HTTP and on stdio; the next trial is `limit (time)` |
| Reasons kept | The request cap, the message cap, the session deadline, the run's end before and during an exchange, a lost session: each gives its outcome, and the trial after it the same |
| A refused resource | The locked table of the Phase 2 fixtures, refused to a direct request (preflight, and a fetch trial): zero calls for it over both transports, beside a call for a public table that runs |
| Robots met late | An API path disallowed and first met by a fetch trial: the MCP trial after it sends nothing; with `robots.txt` unread: nothing |
| Same origin | An endpoint on the portal's origin with one portal request left: MCP calls go on under their own caps; a 429 there stops both |
| What is shown | Rows and fields as one JSON data field that parses, however wide the page (whole rows that fit, the count said); `get_dataset` on both profiles shows the metadata; two decimals that are one float stay two; the total in the note; an error, a JSON-RPC error and a request for input as the table says; a session id, a registered secret and a three-character endpoint credential are gone from strings, names, a total and a cell |
| Arguments a model copied | A result marker copied into `keyword` and `columns`: refused where it breaks the shape; where accepted, on the wire to the server and in the next request only as the call's arguments |
| End to end | With the scripted model on each profile, a `row-count` and a `keyed-value` question are answered through `query_rows` and graded correct |

## Risks

- **No filters:** `keyed-value` needs paging; a table larger than the tool-call cap allows ends in `limit`. Said in the report.
- **A server's own requests to the portal are unseen.** The portal-stop rule covers what this client knows; the stated limit of layer 5 stands.
- **Identifiers from a server come back as arguments.** Shape-checked, never a destination; a server can still steer a model to another dataset's identifier, which is a wrong answer, not an escape.

## Built

`tasks/mcptool.py`; `Fetcher.mcp_until`, `portal_stop()`, `mcp_unpieced()`, `mcp_max_calls`; `McpClient.stopped`, `ready`, `without_sessions()`; the run's end on the HTTP and stdio paths; `Adapter.api_root`, `api_path()`, `named()`; `questions.Refused`; `tests/test_task_mcp.py` (39). Differences from the plan above:

- **Which arguments there may be, and must be, is checked by the tool before the grant sees them**: a model's argument names are not handed to anything as names, and a required one is required whatever the server's own schema lets go.
- **A number is looked through as its digits** for a secret, in an argument as in a result.
- **A value that is nothing but a piece of the endpoint's address is hidden from two characters up**; inside other text, from three. One character is left: it is every `1` in every table. Stated limit.
- **A text item** that parses as JSON is shown decoded and written out again. One that looks like JSON and does not parse under this client's strict reader (a name twice, nesting without end), or cannot be walked, is not shown at all.
- **Refusals are kept in `Refused`**, which knows a dataset's two names in either order of learning, and has `everything`: a refusal on a route that names its table inside a query (a SQL endpoint) holds every dataset and table refused for the rest of the run.
- **Paths are read as the portal reads them** when a refusal or a robots denial is attributed: percent escapes undone.
- **Column names are bounded like rows** (half the field), with the count said.
- **A reply the run's end prevented, and time lost in the resolver, are `time`**; a protocol failure is `lost`, not a spent cap.

Reviews (codex `review_diff`, security profile): stage review 9 received / 9 fixed; confirmation round 1, 5 / 5; round 2, 4 / 4. Round 2's fixes are checked by tests and mutations only.
