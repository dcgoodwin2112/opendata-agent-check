# MCP profiles

A profile is the operator's statement of which tools of one MCP server this tool may call, with what arguments, and how to read the answers. Without a profile no tool is called. `--profile` takes the name of a shipped profile (`dkan_mcp_server`, `ckan-mcp-server`) or a JSON file.

The loader is the definition: `Profile.load` in `src/opendata_agent_check/mcpbroker.py`. A profile it does not accept is a usage error and nothing is requested.

## Shape

```json
{
  "format": "opendata-agent-check/mcp-profile/1",
  "name": "my-server",
  "version": "1.2.0",
  "notes": "free text, not read by the tool",
  "tools": {
    "query_datastore": {
      "input_schema": { "type": "object", "properties": { "...": {} }, "required": ["resourceId"] },
      "capabilities": {
        "query_rows": {
          "arguments": {
            "resourceId": { "from": "resource" },
            "limit": { "from": "limit" },
            "offset": { "from": "offset" },
            "columns": { "from": "columns", "join": "," }
          },
          "result": { "source": "structured", "rows": "results", "total": "total_rows", "error_columns": "available_columns" },
          "comparable": true
        }
      }
    }
  }
}
```

Strict JSON, UTF-8, at most 256 KiB, 1 to 100 tools. `name`, `version` and tool names: 1 to 64 of letters, digits, `_`, `.`, `-`.

## `input_schema`

The tool's input schema **exactly as the server lists it**, descriptions included. A tool is approved only when the server lists it once with an equal schema (key order aside; `1` and `1.0` differ) and does not mark it destructive or not read-only. Any difference means no call to that tool; `mcp.profile` says which.

At the top level only `type`, `properties`, `required`, `additionalProperties`, `title`, `description` and `$schema` are accepted. A property the profile binds may use `type` (string, integer, number, boolean, array or null), `enum`, `const`, `minimum`, `maximum`, `minLength`, `maxLength`, `minItems`, `maxItems`, `items`, `default` and annotations (`title`, `description`): keywords this tool enforces on what it sends. Properties the profile does not bind may use anything.

## `capabilities`

Each capability is provided by at most one tool; a tool may provide several.

| Capability | The walk passes | Used for |
|---|---|---|
| `search` | `keyword` (the fixed word `data`) | `mcp.search` |
| `get_dataset` | `dataset` | `mcp.dataset`, `mcp.errors` |
| `get_schema` | `resource` | `mcp.schema`, `mcp.errors`, `mcp.consistent-fields` |
| `query_rows` | `resource`, `limit`, `offset`, `columns` | `mcp.rows`, `mcp.paging`, `mcp.errors`, `mcp.error-names-columns`, `mcp.consistent-*` |
| `sample_rows` | `resource`, `limit` | `mcp.sample`, `mcp.errors` |

A capability left out is `not-applicable`. A step whose inputs the bindings cannot express (paging without `offset`) is not sent.

### `arguments`

One source per argument:

| Source | Value sent |
|---|---|
| `{"from": "keyword" \| "dataset" \| "resource" \| "columns" \| "limit" \| "offset"}` | the run's own input of that name; omitted when the step has none |
| `{"from": "columns", "join": "," \| ", " \| ";" \| "\|"}` | the column list as one string |
| `{"const": value}` | a string, boolean, integer or null, fixed; no `://` |
| `{"bind": "portal-origin"}` | the portal's origin |

Every required property needs a source. A property that names a destination (`url`, `uri`, `endpoint`, `host`, `server`, `origin`, `domain`, `site`, `portal`, `base` in its name, or a `format` of `uri`, `url`, `hostname`, `uri-reference` or `iri`) must be bound to the portal origin; on that binding alone `format: uri` or `url` is accepted. The origin is sent only while this tool would itself request the portal, and never where the target URL has a path ([reference.md](reference.md), "A portal under a path").

Nothing a server answers, and no free text from the portal, is ever an argument.

### `result`

Optional. Where to read the answer.

| Member | Meaning |
|---|---|
| `source` | `structured` (the result's `structuredContent`) or `text` (the first text item, parsed as JSON, at most 1 MiB) |
| `rows` | path to a list of row objects |
| `total` | path to an integer |
| `fields` | path to a list of column names |
| `error_columns` | path, in an error answer, to the list of valid columns. Without it, a wrong-column error is judged on its words (below) |
| `truncated` | path to a marker that the answer is partial: anything there but `false` |

A path is dot-separated keys, at most 6 deep, with `[]` once to map over a list: `columns[].name`. With no rule, only whether the call succeeded is judged.

**A wrong-column error with no `error_columns` rule** is judged as `api.error-names-columns` is, on the error's own words: its text content items (at most 100, 65,536 characters in all). `pass` where every column of the table is named, each not inside a longer word; `fail` where one is not. Not judged where the table has one column; where its columns are not known whole (a schema answer that is partial or could not be read, unless the first page of rows holds every name it gave; rows that say they are partial; over 500 names, or one that is empty or over 128 characters); where the tool answered no ordinary query for the table; or where the error has no words to read. Limits: a message that happens to hold every name passes; a list only in `structuredContent` or in a JSON-RPC error's message is not read without a rule. The words are kept only for this step, in memory, and written nowhere.

### `comparable`

`true` is the operator's statement that the capability's call, with the constants the profile fixes and the server's defaults for what it omits, asks what the portal API's plain query asks: no filter, projection or sort, from the first row. The `mcp.consistent-*` findings compare only capabilities that state it (`query_rows` for rows and total, `get_schema` for described names). Do not state it for a tool with a default filter or sort.

## Writing one

1. List the server's tools (a list-only run shows their names; the definitions come from the server's own `tools/list`).
2. Copy each chosen tool's `inputSchema` unchanged into `input_schema`.
3. Bind arguments; fix what must be fixed with `const`; leave filters and sorts unbound.
4. Add `result` paths from a real answer.
5. Run with the profile and read `mcp.profile`.

A profile matches one version of a server. When the server changes a schema, the affected tool stops being called until the profile is updated.
