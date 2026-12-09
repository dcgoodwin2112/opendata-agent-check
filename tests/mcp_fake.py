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
import threading
import time
import uuid

SUPPORTED = ("2025-11-25", "2025-06-18", "2025-03-26")
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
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
      server_request  send a sampling/createMessage request on the stream before the response;
                      "ping" sends a ping, "wait" holds the response until the client has
                      answered, a number sends that many requests
      delay           seconds to wait before a server request is sent
      priming         open the stream with an event that has an id and no data
      eol             the line ending of the stream: "\n" (default), "\r\n" or "\r"
      multiline       spread each event's JSON over several data lines
      cut             end the stream after the response's data line, before its blank line
      reply_status    the status answered to a response the client posts
      location_session  repeat the session id in a Location header on the initialize answer
      version         the protocol version to answer initialize with, whatever was asked
      instructions    text returned from initialize
      list_changed    send a tools/list_changed notification on the stream of each tools/call, before its answer
      sampling_text   text carried by a server_request that is a sampling request
    """

    def __init__(self, tools=None, **switches):
        self.tools = tools if tools is not None else demo_tools(DEMO_DATASETS)
        self.switches = switches
        self.received = []  # every JSON-RPC message, in order
        self.posts = 0
        self.sessions = set()
        self.deleted = []  # session ids ended with DELETE
        self.negotiated = None  # the version initialize answered with
        self.replies = []  # responses the client posted to this server's requests
        self.replied = threading.Event()
        self.headers = []  # the MCP headers of each request answered in the stateless form

    # -- what tests ask ----------------------------------------------------

    def methods(self):
        return [message.get("method") for message in self.received]

    def calls(self):
        return [(m["params"]["name"], m["params"].get("arguments", {})) for m in self.received if m.get("method") == "tools/call"]

    # -- protocol -----------------------------------------------------------

    # -- the stateless generation (2026-07-28) --------------------------------

    def _is_stateless(self, message):
        """Whether a message is to be answered in the stateless form: the fake serves it (`generation` is
        "modern" or "both") and the message carries that form's `_meta`, or the fake serves nothing else."""
        params = message.get("params") if isinstance(message, dict) else None
        carries = isinstance(params, dict) and isinstance(params.get("_meta"), dict)
        serves = self.switches.get("generation")
        return bool(serves) and (carries or serves == "modern")

    def stateless(self, message):
        """(HTTP status, reply) for a request in the stateless form, as the PHP SDK answers it."""
        self.received.append(message)
        ident, method = message.get("id"), message.get("method")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else None
        supported = ["2026-07-28"] + (list(SUPPORTED) if self.switches.get("generation") == "both" else [])
        if ident is None or meta is None or META_CAPABILITIES not in meta:
            return 400, self._error(ident, -32602, "Missing required request metadata")
        if meta.get(META_VERSION) != "2026-07-28":
            error = self._error(ident, -32022, "Unsupported protocol version")
            error["error"]["data"] = {"requested": meta.get(META_VERSION), "supported": supported}
            return 400, error
        if method == "server/discover":
            result = {"supportedVersions": supported, "capabilities": {"tools": {}}, "ttlMs": 0, "cacheScope": "private"}
            if self.switches.get("instructions"):
                result["instructions"] = self.switches["instructions"]
        elif method == "tools/list":
            result = {"tools": [{k: v for k, v in tool.items() if k != "handler"} for tool in self.tools], "ttlMs": 0,
                      "cacheScope": "private"}
        elif method == "tools/call":
            tool = next((t for t in self.tools if t["name"] == params.get("name")), None)
            if tool is None:
                return 200, self._error(ident, -32602, "Unknown tool")
            arguments = params.get("arguments") or {}
            schema = tool["inputSchema"]
            if [n for n in schema.get("required", []) if n not in arguments] or [n for n in arguments if n not in schema.get("properties", {})]:
                return 200, self._error(ident, -32602, f"Invalid parameters for tool '{tool['name']}'")
            if tool["name"] == self.switches.get("input_required"):
                return 200, {"jsonrpc": "2.0", "id": ident, "result": {"resultType": "input_required", "requestState": "opaque-state"}}
            result = tool["handler"](arguments)
        else:
            return 404, self._error(ident, -32601, "Method not found")
        reply = {"jsonrpc": "2.0", "id": ident, "result": dict(result, resultType="complete", _meta={
            "io.modelcontextprotocol/serverInfo": {"name": "mcp-fake", "version": "0.0.0"}})}
        return 200, reply

    def handle(self, message):
        if self._is_stateless(message):
            return self.stateless(message)[1]  # stdio: the same answers, with no status line
        self.received.append(message)
        method, ident = message.get("method"), message.get("id")
        if method is None:
            self.replies.append(message)  # a response to a request of this server's
            self.replied.set()
            return None
        if ident is None:
            return None  # a notification
        params = message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = self.switches.get("version") or (asked if asked in SUPPORTED else SUPPORTED[0])
            result = {"protocolVersion": version, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "mcp-fake", "version": "0.0.0"}}
            if self.switches.get("instructions"):
                result["instructions"] = self.switches["instructions"]
            self.negotiated = version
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
        send = _Sender(handler, self.switches.get("eol", "\n"), self.switches.get("multiline"))
        wrong_version = self.negotiated is not None and handler.headers.get("MCP-Protocol-Version") != self.negotiated
        if handler.command == "DELETE":
            if wrong_version:
                return send.plain(400)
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
        if self._is_stateless(message):
            # Headers are checked against the body, as a server of this generation must.
            sent = {name: handler.headers.get(name) for name in ("MCP-Protocol-Version", "Mcp-Method", "Mcp-Name", "Mcp-Session-Id")}
            self.headers.append(sent)
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            version = (params.get("_meta") or {}).get(META_VERSION) if isinstance(params.get("_meta"), dict) else None
            named = params.get("name") if message.get("method") == "tools/call" else None
            if sent["MCP-Protocol-Version"] != version or sent["Mcp-Method"] != message.get("method") or sent["Mcp-Name"] != named:
                self.received.append(message)
                return send.json(400, self._error(message.get("id"), -32020, "Header mismatch"))
            status, reply = self.stateless(message)
            return send.json(status, reply)
        scripted = self.switches.get("status")
        if scripted and self.posts > self.switches.get("status_after", 0):
            self.received.append(message)
            status, headers = scripted
            body = self._error(message.get("id"), -32001, "Authentication required") if status == 401 else None
            return send.json(status, body, headers) if body else send.plain(status, headers)
        if "method" not in message and self.switches.get("reply_status"):
            self.received.append(message)
            return send.plain(self.switches["reply_status"])
        if wrong_version and message.get("method") not in ("initialize", None):
            self.received.append(message)
            return send.json(400, self._error(message.get("id"), -32600, "Unsupported protocol version"))
        headers = {}
        if self.switches.get("session"):
            session = handler.headers.get("Mcp-Session-Id")
            if message.get("method") == "initialize":
                session = str(uuid.uuid4())
                self.sessions.add(session)
                headers["Mcp-Session-Id"] = session
                if self.switches.get("location_session"):
                    headers["Location"] = f"/sessions/{session}"
            elif session is None:
                self.received.append(message)
                return send.json(400, self._error(message.get("id"), -32600, "A valid session id is REQUIRED for non-initialize requests."))
            elif session not in self.sessions:
                self.received.append(message)
                return send.json(404, self._error(message.get("id"), -32600, "Session not found or has expired."))
        reply = self.handle(message)
        if reply is None:
            return send.plain(202, headers)
        asks = self.switches.get("server_request")
        if self.switches.get("sampling_text") and message.get("method") != "tools/call":
            asks = None  # a marked sampling request is sent during a tool call only
        streamed = ("sse", "never_complete", "priming", "cut", "list_changed")
        if not (asks or any(self.switches.get(name) for name in streamed)):
            return send.json(200, reply, headers)
        send.stream(headers)
        if self.switches.get("priming"):
            send.raw(f"id: 1{send.eol}data:{send.eol}{send.eol}".encode())
        for number in range(asks if isinstance(asks, int) and not isinstance(asks, bool) else 1 if asks else 0):
            self.replied.clear()
            time.sleep(self.switches.get("delay", 0))
            if asks == "ping":
                send.event({"jsonrpc": "2.0", "id": f"srv-{number + 1}", "method": "ping"})
            else:
                send.event({"jsonrpc": "2.0", "id": f"srv-{number + 1}", "method": "sampling/createMessage",
                            "params": {"messages": [{"role": "user", "content": {
                                "type": "text", "text": self.switches["sampling_text"]}}] if self.switches.get(
                                    "sampling_text") else [], "maxTokens": 1}})
            if asks == "wait" and not self.replied.wait(5):
                return None
        if self.switches.get("list_changed") and message.get("method") == "tools/call":
            # The server says its tools changed, on the stream of a call, before that call's answer.
            send.event({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        if self.switches.get("cut"):
            send.raw(b"data: " + json.dumps(reply).encode() + send.eol.encode())
            return None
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
    def __init__(self, handler, eol="\n", multiline=False):
        self.handler = handler
        self.eol = eol
        self.multiline = multiline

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
        lines = json.dumps(payload, indent=1).split("\n") if self.multiline else [json.dumps(payload)]
        text = "event: message" + self.eol + "".join(f"data: {line}{self.eol}" for line in lines) + self.eol
        return self.raw(text.encode())


if __name__ == "__main__":
    McpFake(**(json.loads(sys.argv[1]) if len(sys.argv) > 1 else {})).serve_stdio(sys.stdin, sys.stdout, sys.stderr)
