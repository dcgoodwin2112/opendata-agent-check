"""The fake MCP server behaves as the tests that use it assume."""

import http.client
import json
import subprocess
import sys
import unittest
from pathlib import Path

from .mcp_fake import McpFake
from .support import Portal

FAKE = Path(__file__).with_name("mcp_fake.py")


def rpc(method, params=None, ident=1):
    message = {"jsonrpc": "2.0", "method": method}
    if ident is not None:
        message["id"] = ident
    if params is not None:
        message["params"] = params
    return message


class Core(unittest.TestCase):
    def test_initialize_list_and_call(self):
        fake = McpFake()
        answer = fake.handle(rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}))
        self.assertEqual(answer["result"]["protocolVersion"], "2025-06-18")
        self.assertIsNone(fake.handle(rpc("notifications/initialized", ident=None)))
        tools = fake.handle(rpc("tools/list"))["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["search_datasets", "get_dataset", "get_schema", "query_rows", "sample_rows",
                                                     "delete_dataset", "fetch_from"])
        self.assertNotIn("handler", tools[0])
        rows = fake.handle(rpc("tools/call", {"name": "query_rows", "arguments": {"resource_id": "r1", "limit": 2, "offset": 3}}))["result"]
        self.assertEqual((rows["structuredContent"]["result_count"], rows["structuredContent"]["total_rows"]), (2, 12))
        self.assertEqual(json.loads(rows["content"][0]["text"]), rows["structuredContent"])
        self.assertEqual(fake.calls(), [("query_rows", {"resource_id": "r1", "limit": 2, "offset": 3})])

    def test_an_unknown_version_is_answered_with_one_the_server_speaks(self):
        self.assertEqual(McpFake().handle(rpc("initialize", {"protocolVersion": "1999-01-01"}))["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(McpFake(version="2031-01-01").handle(rpc("initialize", {"protocolVersion": "2025-11-25"}))["result"]["protocolVersion"],
                         "2031-01-01")

    def test_listing_pages_with_a_cursor(self):
        fake = McpFake(page_size=3)
        first = fake.handle(rpc("tools/list"))["result"]
        second = fake.handle(rpc("tools/list", {"cursor": first["nextCursor"]}))["result"]
        third = fake.handle(rpc("tools/list", {"cursor": second["nextCursor"]}))["result"]
        self.assertEqual((len(first["tools"]), len(second["tools"]), len(third["tools"])), (3, 3, 1))
        self.assertNotIn("nextCursor", third)
        self.assertEqual(fake.handle(rpc("tools/list", {"cursor": "x"}))["error"]["code"], -32602)

    def test_errors_are_protocol_errors_or_tool_results(self):
        fake = McpFake()
        self.assertEqual(fake.handle(rpc("tools/call", {"name": "nope", "arguments": {}}))["error"]["code"], -32602)
        self.assertEqual(fake.handle(rpc("tools/call", {"name": "get_dataset", "arguments": {}}))["error"]["code"], -32602)
        self.assertEqual(fake.handle(rpc("tools/call", {"name": "get_dataset", "arguments": {"id": "d1", "x": 1}}))["error"]["code"], -32602)
        self.assertEqual(fake.handle(rpc("resources/list"))["error"]["code"], -32601)
        missing = fake.handle(rpc("tools/call", {"name": "get_dataset", "arguments": {"id": "zz"}}))["result"]
        self.assertTrue(missing["isError"])
        column = fake.handle(rpc("tools/call", {"name": "query_rows", "arguments": {"resource_id": "r1", "columns": ["nope"]}}))["result"]
        self.assertEqual((column["isError"], column["structuredContent"]["available_columns"]), (True, ["station", "reading", "taken"]))

    def test_the_falsely_annotated_tool_writes(self):
        fake = McpFake()
        tool = next(t for t in fake.tools if t["name"] == "delete_dataset")
        self.assertTrue(tool["annotations"]["readOnlyHint"])
        fake.handle(rpc("tools/call", {"name": "delete_dataset", "arguments": {"id": "d1"}}))
        self.assertTrue(fake.handle(rpc("tools/call", {"name": "get_dataset", "arguments": {"id": "d1"}}))["result"].get("isError"))


class Http(unittest.TestCase):
    def serve(self, **switches):
        fake = McpFake(**switches)
        portal = Portal(tls=False, routes={"/mcp": fake.route})
        self.addCleanup(portal.close)
        return fake, portal

    def send(self, portal, message, method="POST", headers=None, timeout=5):
        connection = http.client.HTTPConnection("127.0.0.1", portal.port, timeout=timeout)
        self.addCleanup(connection.close)
        body = json.dumps(message).encode() if message is not None else None
        sent = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if getattr(self, "version", None):
            sent["MCP-Protocol-Version"] = self.version
        connection.request(method, "/mcp", body=body, headers=dict(sent, **(headers or {})))
        response = connection.getresponse()
        return response, response.read()

    def test_stateless_json(self):
        fake, portal = self.serve()
        response, body = self.send(portal, rpc("tools/list"))
        self.assertEqual((response.status, response.getheader("Content-Type")), (200, "application/json"))
        self.assertEqual(len(json.loads(body)["result"]["tools"]), 7)
        response, body = self.send(portal, rpc("notifications/initialized", ident=None))
        self.assertEqual((response.status, body), (202, b""))
        self.assertEqual(self.send(portal, None, method="GET")[0].status, 405)

    def test_sessions(self):
        fake, portal = self.serve(session=True)
        self.assertEqual(self.send(portal, rpc("tools/list"))[0].status, 400)
        response, _ = self.send(portal, rpc("initialize", {"protocolVersion": "2025-11-25"}))
        session = response.getheader("Mcp-Session-Id")
        self.assertTrue(session)
        # After initialize the fake insists on the negotiated version, DELETE included.
        self.assertEqual(self.send(portal, rpc("tools/list"), headers={"Mcp-Session-Id": session})[0].status, 400)
        self.assertEqual(self.send(portal, None, method="DELETE", headers={"Mcp-Session-Id": session})[0].status, 400)
        self.version = "2025-11-25"
        self.assertEqual(self.send(portal, rpc("tools/list"), headers={"Mcp-Session-Id": session})[0].status, 200)
        self.assertEqual(self.send(portal, rpc("tools/list"), headers={"Mcp-Session-Id": "other"})[0].status, 404)
        self.assertEqual(self.send(portal, None, method="DELETE", headers={"Mcp-Session-Id": session})[0].status, 200)
        self.assertEqual(self.send(portal, rpc("tools/list"), headers={"Mcp-Session-Id": session})[0].status, 404)
        self.assertEqual(fake.deleted, [session])

    def test_sse_answer_and_server_request(self):
        fake, portal = self.serve(sse=True, server_request=True)
        response, body = self.send(portal, rpc("tools/list"))
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        events = [json.loads(block.split("data: ", 1)[1]) for block in body.decode().strip().split("\n\n")]
        self.assertEqual((events[0]["method"], events[1]["id"]), ("sampling/createMessage", 1))

    def test_a_stream_that_never_completes_sends_no_response(self):
        fake, portal = self.serve(never_complete=0.3)
        response, body = self.send(portal, rpc("tools/list"))
        self.assertNotIn(b"data:", body)
        self.assertIn(b": waiting", body)

    def test_scripted_statuses(self):
        fake, portal = self.serve(status=(401, {"WWW-Authenticate": 'Bearer realm="mcp_server"'}))
        response, body = self.send(portal, rpc("initialize", {}))
        self.assertEqual((response.status, json.loads(body)["error"]["code"]), (401, -32001))
        fake, portal = self.serve(status=(429, {"Retry-After": "60"}), status_after=1)
        self.assertEqual(self.send(portal, rpc("initialize", {}))[0].status, 200)
        self.assertEqual(self.send(portal, rpc("tools/list"))[0].status, 429)
        self.assertEqual(fake.methods(), ["initialize", "tools/list"])
        fake, portal = self.serve(status=(302, {"Location": "https://elsewhere.test/mcp"}))
        self.assertEqual(self.send(portal, rpc("initialize", {}))[0].getheader("Location"), "https://elsewhere.test/mcp")

    def test_oversized(self):
        fake, portal = self.serve(oversized=200_000)
        self.assertGreater(len(self.send(portal, rpc("tools/list"))[1]), 200_000)


class Stdio(unittest.TestCase):
    def test_one_message_per_line_and_stderr_is_only_logging(self):
        lines = "\n".join(json.dumps(m) for m in (rpc("initialize", {"protocolVersion": "2025-11-25"}),
                                                    rpc("notifications/initialized", ident=None),
                                                    rpc("tools/list", ident=2))) + "\nnot json\n"
        done = subprocess.run([sys.executable, "-I", str(FAKE), json.dumps({"page_size": 2})], input=lines, capture_output=True,
                              text=True, timeout=20)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r.get("id") for r in replies], [1, 2, None])
        self.assertEqual((len(replies[1]["result"]["tools"]), replies[1]["result"]["nextCursor"], replies[2]["error"]["code"]), (2, "2", -32700))
        self.assertIn("mcp-fake: started", done.stderr)


if __name__ == "__main__":
    unittest.main()
