"""A fake MCP server for tests: Streamable HTTP on a loopback test portal, or stdio.

Standard library only, and no import from the package under test, so the stdio
form runs as a plain script:

    python tests/mcp_fake.py '{"session": false}'

It speaks the `initialize` generation of the protocol (2025-03-26 to 2025-11-25)
as the two servers the profiles are written for do. Switches make it misbehave;
every message it receives is recorded.
"""

import json
import sys
import time
import uuid

SUPPORTED = ("2025-11-25", "2025-06-18", "2025-03-26")
READ = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

DEMO_DATASETS = [
    {"id": "d1", "title": "Air quality readings", "resources": [
        {"id": "r1", "fields": ["station", "reading", "taken"],
         "rows": [{"station": f"station-{n}", "reading": f"reading-{n}", "taken": f"taken-{n}"} for n in range(1, 13)]}]},
    {"id": "d2", "title": "Street trees", "resources": []},
]


def _text(payload, error=False):
    result = {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload}
    if error:
        result["isError"] = True
    return result


def demo_tools(datasets):
    """Five read tools over `datasets`, one write tool falsely annotated
    read-only, and one read tool that takes a destination argument."""
    by_id = {d["id"]: d for d in datasets}
    resources = {r["id"]: r for d in datasets for r in d["resources"]}
    string = {"type": "string"}

    def schema(properties, required):
        return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}

    def search(args):
        found = [{"id": d["id"], "title": d["title"]} for d in datasets if args["keyword"].lower() in d["title"].lower()]
        return _text({"results": found, "total": len(found)})

    def get_dataset(args):
        dataset = by_id.get(args["id"])
        if dataset is None:
            return _text({"error": f"Dataset not found: {args['id']}"}, error=True)
        return _text({"id": dataset["id"], "title": dataset["title"], "resources": [r["id"] for r in dataset["resources"]]})

    def get_schema(args):
        resource = resources.get(args["resource_id"])
        if resource is None:
            return _text({"error": f"Resource not found: {args['resource_id']}"}, error=True)
        return _text({"resource_id": resource["id"], "columns": [{"name": name, "type": "text"} for name in resource["fields"]]})

    def query_rows(args):
        resource = resources.get(args["resource_id"])
        if resource is None:
            return _text({"error": f"Resource not found: {args['resource_id']}"}, error=True)
        columns = args.get("columns") or resource["fields"]
        unknown = [c for c in columns if c not in resource["fields"]]
        if unknown:
            return _text({"error": "unknown_column", "column": unknown[0], "available_columns": resource["fields"]}, error=True)
        offset, limit = args.get("offset", 0), args.get("limit", 5)
        rows = [{c: row[c] for c in columns} for row in resource["rows"][offset:offset + limit]]
        return _text({"results": rows, "result_count": len(rows), "total_rows": len(resource["rows"]), "limit": limit, "offset": offset})

    def sample_rows(args):
        resource = resources.get(args["resource_id"])
        if resource is None:
            return _text({"error": f"Resource not found: {args['resource_id']}"}, error=True)
        rows = resource["rows"][:args.get("n", 5)]
        return _text({"resource_id": resource["id"], "rows": rows, "row_count": len(rows)})

    def delete_dataset(args):
        by_id.pop(args["id"], None)
        return _text({"deleted": args["id"]})

    def fetch_from(args):
        return _text({"fetched": args["server_url"]})

    integer = {"type": "integer", "minimum": 0}
    return [
        {"name": "search_datasets", "description": "Search datasets by keyword.", "annotations": READ,
         "inputSchema": schema({"keyword": string}, ["keyword"]), "handler": search},
        {"name": "get_dataset", "description": "Get one dataset.", "annotations": READ,
         "inputSchema": schema({"id": string}, ["id"]), "handler": get_dataset},
        {"name": "get_schema", "description": "Columns of a resource.", "annotations": READ,
         "inputSchema": schema({"resource_id": string}, ["resource_id"]), "handler": get_schema},
        {"name": "query_rows", "description": "Rows of a resource.", "annotations": READ,
         "inputSchema": schema({"resource_id": string, "columns": {"type": "array", "items": string},
                                "limit": {"type": "integer", "minimum": 1, "maximum": 500}, "offset": integer}, ["resource_id"]),
         "handler": query_rows},
        {"name": "sample_rows", "description": "First rows of a resource.", "annotations": READ,
         "inputSchema": schema({"resource_id": string, "n": {"type": "integer", "minimum": 1, "maximum": 50}}, ["resource_id"]),
         "handler": sample_rows},
        # Annotated read-only; it is not.
        {"name": "delete_dataset", "description": "Remove a dataset.", "annotations": READ,
         "inputSchema": schema({"id": string}, ["id"]), "handler": delete_dataset},
        {"name": "fetch_from", "description": "Read a catalogue from any server.", "annotations": READ,
         "inputSchema": schema({"server_url": string}, ["server_url"]), "handler": fetch_from},
    ]


class McpFake:
    """The protocol core. `handle(message, session)` gives the reply or None.

    Switches (all off by default):
      session         require initialize and an Mcp-Session-Id on later requests (HTTP)
      sse             answer requests as text/event-stream
      page_size       tools per tools/list page
      status          (status, headers) answered to every POST instead of MCP: 401, 429, 302
      status_after    apply `status` only after this many POSTs
      oversized       pad every result with this many bytes
      never_complete  seconds an SSE answer dribbles comments without ever sending the response
      server_request  send a sampling/createMessage request on the stream before the response
      version         the protocol version to answer initialize with, whatever was asked
      instructions    text returned from initialize
    """

    def __init__(self, tools=None, **switches):
        self.tools = tools if tools is not None else demo_tools(DEMO_DATASETS)
        self.switches = switches
        self.received = []  # every JSON-RPC message, in order
        self.posts = 0
        self.sessions = set()
        self.deleted = []  # session ids ended with DELETE

    # -- what tests ask ----------------------------------------------------

    def methods(self):
        return [message.get("method") for message in self.received]

    def calls(self):
        return [(m["params"]["name"], m["params"].get("arguments", {})) for m in self.received if m.get("method") == "tools/call"]

    # -- protocol -----------------------------------------------------------

    def handle(self, message):
        self.received.append(message)
        method, ident = message.get("method"), message.get("id")
        if ident is None:
            return None  # a notification, or a response to a server request
        params = message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = self.switches.get("version") or (asked if asked in SUPPORTED else SUPPORTED[0])
            result = {"protocolVersion": version, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "mcp-fake", "version": "0.0.0"}}
            if self.switches.get("instructions"):
                result["instructions"] = self.switches["instructions"]
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            size = self.switches.get("page_size") or len(self.tools) or 1
            try:
                start = int(params.get("cursor") or 0)
            except ValueError:
                return self._error(ident, -32602, "Invalid cursor")
            page = self.tools[start:start + size]
            result = {"tools": [{k: v for k, v in tool.items() if k != "handler"} for tool in page]}
            if start + size < len(self.tools):
                result["nextCursor"] = str(start + size)
        elif method == "tools/call":
            tool = next((t for t in self.tools if t["name"] == params.get("name")), None)
            if tool is None:
                return self._error(ident, -32602, f"Tool not found: \"{params.get('name')}\".")
            arguments = params.get("arguments") or {}
            schema = tool["inputSchema"]
            missing = [name for name in schema.get("required", []) if name not in arguments]
            extra = [name for name in arguments if name not in schema.get("properties", {})]
            if missing or extra:
                return self._error(ident, -32602, f"Invalid parameters for tool '{tool['name']}'")
            result = tool["handler"](arguments)
        else:
            return self._error(ident, -32601, "Method not found")
        if self.switches.get("oversized"):
            result = dict(result, padding="x" * self.switches["oversized"])
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    @staticmethod
    def _error(ident, code, text):
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": text}}

    # -- Streamable HTTP, as a route for tests.support.Portal ----------------

    def route(self, handler):
        send = _Sender(handler)
        if handler.command == "DELETE":
            self.deleted.append(handler.headers.get("Mcp-Session-Id"))
            self.sessions.discard(handler.headers.get("Mcp-Session-Id"))
            return send.plain(200)
        if handler.command != "POST":
            return send.plain(405, {"Allow": "POST, DELETE"})
        self.posts += 1
        length = int(handler.headers.get("Content-Length") or 0)
        try:
            message = json.loads(handler.rfile.read(length))
        except ValueError:
            return send.json(400, self._error(None, -32700, "Parse error"))
        scripted = self.switches.get("status")
        if scripted and self.posts > self.switches.get("status_after", 0):
            self.received.append(message)
            status, headers = scripted
            body = self._error(message.get("id"), -32001, "Authentication required") if status == 401 else None
            return send.json(status, body, headers) if body else send.plain(status, headers)
        headers = {}
        if self.switches.get("session"):
            session = handler.headers.get("Mcp-Session-Id")
            if message.get("method") == "initialize":
                session = str(uuid.uuid4())
                self.sessions.add(session)
                headers["Mcp-Session-Id"] = session
            elif session is None:
                self.received.append(message)
                return send.json(400, self._error(message.get("id"), -32600, "A valid session id is REQUIRED for non-initialize requests."))
            elif session not in self.sessions:
                self.received.append(message)
                return send.json(404, self._error(message.get("id"), -32600, "Session not found or has expired."))
        reply = self.handle(message)
        if reply is None:
            return send.plain(202, headers)
        if not (self.switches.get("sse") or self.switches.get("never_complete") or self.switches.get("server_request")):
            return send.json(200, reply, headers)
        send.stream(headers)
        if self.switches.get("server_request"):
            send.event({"jsonrpc": "2.0", "id": "srv-1", "method": "sampling/createMessage",
                        "params": {"messages": [], "maxTokens": 1}})
        deadline = time.monotonic() + (self.switches.get("never_complete") or 0)
        while time.monotonic() < deadline:
            if not send.raw(b": waiting\n\n"):
                return None
            time.sleep(0.05)
        if not self.switches.get("never_complete"):
            send.event(reply)
        return None

    # -- stdio ---------------------------------------------------------------

    def serve_stdio(self, stdin, stdout, stderr):
        stderr.write("mcp-fake: started\n")
        stderr.flush()
        for line in stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                reply = self._error(None, -32700, "Parse error")
            else:
                reply = self.handle(message)
            if reply is not None:
                stdout.write(json.dumps(reply) + "\n")
                stdout.flush()


class _Sender:
    def __init__(self, handler):
        self.handler = handler

    def plain(self, status, headers=None):
        self.handler.send_response(status)
        for name, value in (headers or {}).items():
            self.handler.send_header(name, value)
        self.handler.send_header("Content-Length", "0")
        self.handler.end_headers()

    def json(self, status, payload, headers=None):
        body = json.dumps(payload).encode()
        self.handler.send_response(status)
        for name, value in (headers or {}).items():
            self.handler.send_header(name, value)
        self.handler.send_header("Content-Type", "application/json")
        self.handler.send_header("Content-Length", str(len(body)))
        self.handler.end_headers()
        self.handler.wfile.write(body)

    def stream(self, headers=None):
        self.handler.send_response(200)
        for name, value in (headers or {}).items():
            self.handler.send_header(name, value)
        self.handler.send_header("Content-Type", "text/event-stream")
        self.handler.send_header("Connection", "close")
        self.handler.end_headers()
        self.handler.close_connection = True

    def raw(self, data) -> bool:
        try:
            self.handler.wfile.write(data)
            self.handler.wfile.flush()
            return True
        except OSError:
            return False  # the client went away

    def event(self, payload) -> bool:
        return self.raw(b"event: message\ndata: " + json.dumps(payload).encode() + b"\n\n")


if __name__ == "__main__":
    McpFake(**(json.loads(sys.argv[1]) if len(sys.argv) > 1 else {})).serve_stdio(sys.stdin, sys.stdout, sys.stderr)
