# Phase 2, stage 3: profiles and the broker

Tier: Full. Parent: `phase-2.md` (ledger C4, C5, C6, C7). Builds on stages 1 and 2. This is the first stage in which `tools/call` can leave the process. No walk, no consistency check, no stdio, no shipped profile.

Status: **built.** Plan review: codex `review_plan`, 10 received (1 blocker, 7 major, 2 minor); 9 accepted and folded in, 1 declined (see "Plan review").

## What a run does after this stage

`check URL --mcp ENDPOINT --profile FILE` lists the tools as before, then judges the pairing: which of the profile's tools the server lists with the schema the profile expects. **A command-line run still calls no tool:** the walk that uses the broker is stage 4. The broker and its gate are built and proved here, by tests that make one approved call against the fake and show each refusal as zero calls on the wire.

## Profile

A JSON file the operator names with `--profile FILE` (shipped profiles and names arrive in stage 7). Read once, at most 256 KiB, strict JSON (the client's parser: no repeated key, no `NaN`), checked against `schema/profile-1.schema.json` and the rules below. Any failure is a usage error (exit 2) before a request is made. `--profile` without `--mcp` is a usage error.

```json
{
  "format": "opendata-agent-check/mcp-profile/1",
  "name": "example", "version": "1",
  "tools": {
    "query_rows": {
      "input_schema": {"type": "object", "properties": {"...": {}}, "required": ["resource_id"]},
      "capabilities": {
        "query_rows": {"arguments": {
          "resource_id": {"from": "resource"}, "columns": {"from": "columns"},
          "limit": {"from": "limit"}, "offset": {"from": "offset"}, "format": {"const": "json"}}}
      }
    },
    "fetch_from": {
      "input_schema": {"...": "..."},
      "capabilities": {"search": {"arguments": {"server_url": {"bind": "portal-origin"}, "q": {"from": "keyword"}}}}
    }
  }
}
```

- `name` and `version`: 1 to 64 characters of `[A-Za-z0-9._-]`. Tool names: the same shape stage 2 writes.
- `input_schema`: the tool's `inputSchema` exactly as the server must list it.
- A capability is one of `search`, `get_dataset`, `get_schema`, `query_rows`, `sample_rows`. Each capability is provided by at most one tool in a profile; a tool may provide several.
- An argument's value comes from exactly one of: `const` (a string, boolean, integer or null fixed by the profile; no decimal), `bind: "portal-origin"` (the origin of the portal URL of this run, as the client computed it), or `from` (one of the run's own inputs: `keyword`, `dataset`, `resource`, `columns`, `limit`, `offset`).
- Every argument named must be a property of `input_schema`; every `required` property must be given a source. Checked at load.
- Result normalisation and the mapping of resource references are stage 4's and stage 5's additions to the format; the schema allows a `result` object per capability and this stage ignores it.

## The grant (the only way a call is permitted)

New module `mcpbroker.py`, no I/O. It holds the profile loader and the grant; there is no separate argument builder anywhere else.

- `Profile.load(bytes) -> Profile`, immutable.
- **The fetcher makes the grant.** `Fetcher(..., mcp_profile=profile)` builds one `Grant` for its own endpoint and its own portal origin. A grant is never passed in, cannot be replaced, and is reached only through the channel, which is given out once. So an approval cannot be carried to another fetcher, endpoint or origin.
- **Listing evidence** reaches the grant from the one client that holds the channel: `McpClient.list_tools()` hands a complete list to `channel.listed(tools)` at the point it completes. Once only. For each profile tool: `approved` (listed exactly once, `inputSchema` equal to the profile's), `schema-differs`, `not-listed`, `listed-twice`. An incomplete list approves nothing. Residual, stated: the evidence passes through the client's parser; both are this package's code.
- **Schema equality** is structural and exact: key order is ignored; `1`, `1.0` and `true` differ; a decimal is compared by the text it was written with, in the profile and in the listing alike (the parser keeps it), so `0.1` and `0.10000000000000001` differ.
- **Approval lapses** when the server sends `notifications/tools/list_changed` (during listing or a call), when a second listing begins (however it ends), when more events follow an answer than are kept, when the client is closed, and when a request fails or the session expires. No later call is permitted in that run.
- **A call is a single-use ticket.** `channel.authorise(capability, inputs)` asks the grant to build the request: it takes the capability's tool and bindings from the profile, validates each input (`keyword`: at most 200 characters, no `://`; `dataset`, `resource`: `model.valid_key`; `columns`: at most 50 names of at most 128 characters; `limit`: 1 to 100; `offset`: 0 to 1,000,000), refuses an input the bindings do not use, fills constants and the portal origin, validates the finished arguments against the profile's schema, counts the call against `max_calls` (40) and records a ticket for exactly `{"name", "arguments"}`. Fixed-word refusals: `no-listing`, `list-changed`, `no-capability`, `not-listed`, `schema-differs`, `listed-twice`, `input`, `arguments`, `call-budget`. A new request for a ticket, a refused one included, and a lapse each discard a ticket not yet used.

## The gate (`fetcher.py`)

- `_mcp_gate` permits a message with method `tools/call` only when its `params` are, member for member and value for value, the one pending ticket. The ticket is consumed as the message is serialised. Anything else, an otherwise valid call included, raises before any check that could send. With no profile there is no grant and no ticket: stage 1's behaviour.
- The log purpose is `mcp:tools/call`; the tool's name and arguments are not logged. Budgets, deadline, pin and refusal rules apply as to any request.
- `McpClient.call(capability, **inputs)` is the public way: `authorise`, then one request with the ticket's params. It returns the result object (untrusted, never written) or None; `denied` then holds the grant's word when nothing was sent (`no-profile` and `not-ready` among them), and `call_error` the code when the server answered the call with a JSON-RPC error, which does not end the session. There is no method that takes a tool name.

## Callable profiles: what the loader requires

- **Supported schema keywords** for a property a capability binds: `type`, `enum`, `const`, `minimum`, `maximum`, `minLength`, `maxLength`, `items` (the same subset), `minItems`, `maxItems`, and the annotations `title`, `description`, `default`. A bound property whose schema uses any other keyword makes the profile unusable (a usage error): the tool cannot promise to satisfy it. Unbound properties may hold anything; they are never sent. The top level must be `type: object` with `properties`; `additionalProperties`, if present, a boolean; beyond those, `required`, `title`, `description` and `$schema`, nothing else. Supported keywords are enforced in full on every ticket.
- **Destinations (C7).** A property is a destination if its name, split as stage 2 splits names, holds one of `url`, `uri`, `endpoint`, `host`, `server`, `origin`, `domain`, `site`, `portal`, `base`, or its schema has `format` `uri`, `url` or `hostname`. In every capability of that tool, every destination property, optional ones included, must be bound to `portal-origin`. A `const` that holds `://` is refused. So a profile cannot aim a call anywhere but the portal origin of the run, whatever the MCP endpoint's own origin is. Stated limit: a destination under a name this list misses is not caught; shipped profiles are written against the servers' source.

## Findings and results

- `mcp.profile` (layer 5), judged from `Grant.observe`:
  - without `--profile`: `not-applicable`, "No profile was paired with this endpoint: no tool may be called" (not `not-tested`, which would make every list-only run incomplete);
  - list not ready: `not-tested (mcp-not-ready)`; list incomplete: the status and reason stage 2 gives "the rest of the list" (a schema-listed reason), with the client's own word in evidence;
  - otherwise one row per profile tool: `pass` for `approved`; `fail` with a fixed detail for `schema-differs`, `not-listed`, `listed-twice` (C5: the row's key is the tool's place in the profile, `profile tool N`, which two runs with one profile share; the tool's name leads the row's detail when it passes the display rule stage 2 applies to listed names: unchanged by `McpClient.text()` and holding no piece of the endpoint's address. The profile's name and version are written under the same rule, else as `other`). Evidence: profile name and version, tools approved, tools the server lists that the profile does not approve (a count: C6), calls permitted so far (0 in this stage's command-line run).
- `results.json`, `mcp.profile`: null, or what the profile declares and nothing of the outcome: `name`, `version`, `format`, `sha256` (of the file's bytes), `tools` (how many it declares). So an unchanged profile against a changed server is a changed finding in `compare`, and another profile is coverage. `mcp.mode` stays `list-only` until stage 4 walks. Schema stays 0.3 (unreleased); `compare` already treats differing profiles as coverage, now exercised.
- Report: the limits section says a profile was paired, names it, and says that no tool was called in this version.

## Tests

- **Positive control:** the fake, a profile approving `search_datasets`; `client.call("search", keyword="air")` puts exactly one `tools/call` on the wire with exactly the bound arguments, and returns its result.
- **Each refusal, asserted as zero `tools/call` messages received by the fake, beside the control (C4):** no grant (the fake serves the very tool list a profile approves: the copied list); tool not in the profile; tool annotated read-only and not in the profile (`delete_dataset`, C6); schema differs by one keyword, by a type (`1` and `1.0`), and by an added property (C5); listed twice; list incomplete; an argument outside the schema; a missing required argument; a wrong type; an oversized string; a destination other than the portal origin sent straight at the client and at the channel (C7); a constant changed; the 41st call; a `params` with an extra member (`_meta`); `tools/call` posted on the channel directly, with no ticket, with a ticket for other arguments, and a second time with a used ticket; a second listing; a `list_changed` notification during listing and during a call; a profile whose bound property uses an unsupported keyword, whose destination is unbound, fed from an input or fixed to another origin; an argument outside a schema bound (`n` of 51 against a maximum of 50); a decimal that differs in its last digit; a portal on one origin and an endpoint on another (the destination is still the portal's).
- **Bindings:** `fetch_from` approved with `server_url` bound: the call carries the portal origin; an input named `server_url` is refused; an input the bindings do not use is refused; portal-supplied text reaches only `from` arguments and only after validation.
- **Profile loading:** each malformed profile is a usage error with zero requests: not JSON, repeated key, wrong format string, unknown capability, a capability on two tools, an argument not in the schema, a required property without a source, two sources for one argument, a bad name, over the size cap.
- **CLI:** with a matching profile `mcp.profile` passes and the fake received no call; with a changed schema the finding fails and names the tool; without `--profile` it is `not-applicable`; `--profile` without `--mcp` exits 2; results validate; `compare` of two runs with different profile versions is coverage.
- **Secrets:** a profile path and its contents appear in no output beyond name, version and digest; a tool result planted with secrets (from the control call) is in no log entry and no client state.
- Mutations for every clause of `Grant.check` and of the gate.

## Stage review

Codex, security profile: 5 received, 5 reproduced by failing test, 5 fixed: a listed name that is not text raised and stopped the run; a second listing that broke off left the first approval standing (approval now lapses when a second listing begins); a rule over the whole arguments object (`maxProperties`, `oneOf`) was not enforced, so such a schema is refused at load; a profile name with an underscore made the results fail their schema; a decimal constant would be sent as the nearest float, so constants are strings, booleans, integers or null.

Confirmation 1: 4 received, 4 reproduced by failing test, 4 fixed: `compare` now knows a profile by its format and file digest, not by the name written (a server could pick the name as its session id and have a regression filed under coverage); closing the client ends the approval and takes any ticket, session or no session; a bound written as a decimal is compared as written; a `format` that is not text no longer raises in the loader.

Confirmation 2: 3 received, 3 reproduced by failing test, 3 fixed: a `list_changed` notice that follows the answer in the same read is now seen (the fetcher keeps up to 16 events the read already held; the client looks through them for that notice and acts on nothing else in them); a schema nested too deep to compare is `schema-differs`, not an exception; a bound written with an exponent no number can hold makes the profile unusable. Stated limit: a notice sent in a later read of a stream that has already been answered is not seen until the next request; the connection is closed after each answer.

Confirmation 3 (the cap): 3 received, 3 reproduced by test, 3 fixed, verified by tests and mutations only: when more events follow an answer than are kept, the approval ends (one may have been the notice); a profile row is keyed by its place in the profile, so `compare` matches it though a server made its name unwritable; a failed request or an expired session ends the approval for any client of the channel.

## Plan review

Accepted: the single-use ticket for the exact request (the blocker: a gate that judged name and arguments let in-package code skip the bindings); the grant made by the fetcher for its own endpoint and origin; destinations identified by the loader and bound in every capability; supported validation keywords, enforced in full, and a profile refused when a bound property needs more; decimals compared by their text; approval lapsing on `list_changed`; display rules for profile and tool names; schema-listed reasons for an incomplete list; the profile record holding declarations only.

Declined: treating `"nextCursor": null` as a broken list. The specification makes the field optional and a null is what some serialisers write for "none"; calling it invalid would fail stage 2's `mcp.tools` on a harmless server. A server controls its own listing either way. Logged in `DECISIONS.md`.

## Risks

- **A profile is a grant.** The loader cannot tell a read tool from a write tool; the operator's file decides. Mitigation in this stage: no command-line call at all; in later stages, shipped profiles approve read tools only and the report names what a custom profile approved.
- **Schema equality is strict.** A server that reorders keys passes; one that adds a description to a property fails, by design. The finding says which tool.
- **The gate trusts the grant object's code.** Both live in this package; the mutation set covers each clause.

## Not in this stage

The walk and any command-line call (4), consistency (5), stdio (6), shipped profiles and `--profile NAME` (7), result normalisation, the 2026-07-28 `Mcp-Name` header (9).
