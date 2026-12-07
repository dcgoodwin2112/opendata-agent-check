"""Layer 5, list-only: what an MCP server says about itself. No tool is called.

Everything the server sends is untrusted. It is analysed in memory; what is
written is counts, booleans, fixed words and tool names of a plain shape.
"""

import json
import re
from dataclasses import asdict

from ..mcpclient import McpClient
from . import Item, add, share

LAYER = 5
PER_TOOL = ("mcp.descriptions", "mcp.input-schemas", "mcp.annotations", "mcp.write-tools")
_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}\Z")
_TOKENS = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")
_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
_WRITE_VERBS = frozenset({
    "create", "update", "delete", "remove", "destroy", "drop", "publish", "unpublish", "import", "upload", "write",
    "edit", "patch", "insert", "purge", "revise", "archive", "add"})
_REST = "the rest of the list"
_NOT_A_TOOL = "the tool is not a JSON object"

# The client's state after `initialize` -> (status, reason, summary).
_CONNECT = {
    "ready": ("pass", None, "The server completed the MCP handshake."),
    "auth-required": ("refused", "auth-required", "The server asked for authentication; this tool sends no credential."),
    "refused": ("refused", None, "The endpoint refused this client (a refusal status, header or challenge page)."),
    "budget": ("not-tested", "budget", "The MCP request budget or session time ran out before the handshake finished."),
    "deadline": ("not-tested", "error", "The server did not answer in time."),
    "transport-error": ("not-tested", "error", "The endpoint could not be reached or did not answer as HTTP."),
    "closed": ("not-tested", "error", "The MCP channel was already closed."),
    "blocked-address": ("not-tested", "blocked", "The endpoint's address is one this tool does not connect to."),
    "protocol-error": ("fail", None, "The server's answer to the handshake was not a valid MCP message."),
    "unsupported-version": ("fail", None, "The server answered with a protocol revision this tool does not speak."),
    "rpc-error": ("fail", None, "The server answered the handshake with a JSON-RPC error."),
    "http-status": ("fail", None, "The endpoint answered the handshake with an HTTP error status."),
    "redirect-refused": ("fail", None, "The endpoint answered with a redirect, which is not followed."),
    "stream-ended": ("fail", None, "The server's event stream ended before it answered."),
    "too-large": ("fail", None, "The server's answer was larger than this tool reads."),
    "session-expired": ("fail", None, "The server dropped the session during the handshake."),
}
# Why a list is not complete -> (status, reason) of what was not received.
_SERVER_FAULTS = frozenset({"protocol-error", "rpc-error", "http-status", "invalid-cursor", "cursor-loop", "stream-ended",
                            "too-large", "session-expired", "redirect-refused"})
_CAPS = frozenset({"tool-limit", "page-limit", "budget"})


def static(run) -> None:
    fetcher, results = run.fetcher, run.results
    if fetcher.mcp_summary() is None:
        return
    refused_before = fetcher.mcp_refused()
    client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
    first = len(fetcher.log.entries)
    client.initialize()
    # Taken now: listing and teardown change the client's state, and the finding is about the handshake.
    connect = client.summary()
    connect_seqs = [entry["seq"] for entry in fetcher.log.entries[first:]]
    listed, list_seqs = None, []
    if connect["status"] == "ready":
        first = len(fetcher.log.entries)
        listed = client.list_tools()
        list_seqs = [entry["seq"] for entry in fetcher.log.entries[first:]]
    teardown = client.close()

    status, reason, summary = _CONNECT.get(connect["status"], ("fail", None, "The handshake did not complete."))
    if connect["status"] == "refused" and refused_before:
        status, reason, summary = "not-tested", "refused-earlier", "Not run: the endpoint's origin had already refused this client."
    results.add_finding("mcp.connect", LAYER, status, summary, reason=reason, requests=connect_seqs, evidence={
        "state": connect["status"], "transport": "streamable-http", "protocol_version": connect["protocol_version"],
        "offered_version": connect["offered_version"], "answered_as": connect["answered_as"],
        "session_issued": connect["session"], "instructions_length": connect["instructions_length"],
        "server_requests": connect["server_requests"], "server_requests_answered": connect["server_requests_answered"],
        "http_status": connect["http_status"], "error_code": connect["error_code"], "teardown": teardown})

    tools_summary = {"count": 0, "complete": False, "reason": "not-listed", "approx_tokens": None}
    if listed is None:
        for finding_id in ("mcp.tools",) + PER_TOOL:
            results.add_finding(finding_id, LAYER, "not-tested", "Not run: the MCP handshake did not complete.",
                                reason="mcp-not-ready")
    else:
        tools_summary = _tools(run, client, listed, list_seqs)
    _robots(run)
    results.set_mcp(endpoint=fetcher.mcp_identity(), client=connect, transport=fetcher.mcp_summary(), teardown=teardown,
                    tools=tools_summary, limits=asdict(fetcher.mcp_limits))


def _rest(reason):
    """The item for tools that were never received, or None for a complete list."""
    if not reason:
        return None
    if reason in _SERVER_FAULTS:
        return Item(_REST, "fail", f"the server's listing broke off ({reason})")
    if reason in _CAPS:
        return Item(_REST, "not-tested", f"this tool stopped reading at a limit ({reason})", "budget")
    if reason == "auth-required":
        return Item(_REST, "refused", "the server asked for authentication", "auth-required")
    if reason == "refused":
        return Item(_REST, "refused", "the endpoint refused this client")
    return Item(_REST, "not-tested", f"the list could not be read ({reason})", "error")


def _tools(run, client, listed, seqs) -> dict:
    results, fetcher = run.results, run.fetcher
    weight = _weight(listed.tools)
    summary = {"count": len(listed.tools), "complete": listed.complete, "reason": listed.reason or None, "approx_tokens": weight}
    if listed.reason == "no-tools-capability":
        results.add_finding("mcp.tools", LAYER, "fail", "The server does not declare a tools capability, so no tool was listed.",
                            evidence={"count": 0, "complete": False})
        _not_applicable(results, "the server offers no tools")
        return summary
    keys, seen, faults = [], set(), []
    for index, tool in enumerate(listed.tools):
        name = tool.get("name") if isinstance(tool, dict) else None
        plain = isinstance(name, str) and _NAME.match(name) is not None
        label = client.text(name, 80) if plain and not fetcher.mcp_hides(name) else None
        problem = ("is not a JSON object" if not isinstance(tool, dict) else
                   "has a name that is not 1 to 64 letters, digits, '_', '.' or '-'" if not plain else
                   "repeats the name of an earlier tool" if name in seen else "")
        if plain:
            seen.add(name)
        # A name that is repeated, or that redaction changed, cannot identify a row; nor can a position, across runs.
        keys.append(label if not problem and label == name else f"tool#{index + 1} (unmatched)")
        faults.append(problem)
    rest = _rest(listed.reason)
    tail = [rest] if rest else []
    items = [Item(key, "fail" if problem else "pass", problem) for key, problem in zip(keys, faults)] + tail
    evidence = {"count": len(listed.tools), "complete": listed.complete, "incomplete_reason": listed.reason or None,
                "approx_tokens": weight, "malformed": sum(1 for problem in faults if problem),
                "with_output_schema": sum(1 for tool in listed.tools if isinstance(tool, dict) and isinstance(tool.get("outputSchema"), dict))}
    rows = [{"key": item.key, "status": item.status, "reason": item.reason, "detail": item.detail} for item in items]
    bad = sum(1 for problem in faults if problem)
    if bad or (rest and rest.status == "fail"):
        status, reason = "fail", None
        text = (f"{bad} of the {len(listed.tools)} listed tools are malformed or badly named." if bad else
                f"The server's tool list broke off after {len(listed.tools)} tools ({listed.reason}).")
    elif rest:
        status, reason = rest.status, rest.reason
        text = f"Not judged: the tool list is incomplete ({rest.detail}); {len(listed.tools)} tools were received."
    elif not listed.tools:
        status, reason, text = "fail", None, "The server lists no tool."
    else:
        status, reason = "pass", None
        text = f"The server lists {len(listed.tools)} tools" + (f", about {weight} tokens of definitions (approximate)." if weight is not None else ".")
    results.add_finding("mcp.tools", LAYER, status, text, reason=reason, evidence=evidence, requests=seqs[:200], items=rows)
    if not listed.tools and not rest:
        _not_applicable(results, "the server lists no tool")
        return summary

    def per_tool(finding_id, judge, text):
        judged = []
        for key, tool in zip(keys, listed.tools):
            ok, detail = judge(tool) if isinstance(tool, dict) else (False, _NOT_A_TOOL)
            judged.append(Item(key, "pass" if ok else "fail", "" if ok else detail))
        add(run, finding_id, LAYER, judged + tail, text(judged))

    per_tool("mcp.descriptions", _description, lambda items: f"{share(items)} listed tools have a description.")
    per_tool("mcp.input-schemas", _input_schema, lambda items: f"{share(items)} listed tools have an input schema of the "
             "expected shape (an object schema; its keywords are not validated further).")
    per_tool("mcp.annotations", _annotations, lambda items: f"{share(items)} listed tools carry a behaviour annotation. "
             "Annotations are the server's claim; this tool grants nothing on them.")
    def writers(items):
        odd = sum(1 for item in items if item.detail == _NOT_A_TOOL)
        return (f"{sum(1 for item in items if item.status == 'fail') - odd} of {len(items)} tools listed through this endpoint, "
                "to a client that sent no Authorization header, look like they write. None was called: whether a call would "
                "succeed is not known." + (f" {odd} more {'entry is' if odd == 1 else 'entries are'} not a tool and "
                                           f"{'was' if odd == 1 else 'were'} not judged." if odd else ""))

    per_tool("mcp.write-tools", _reads_only, writers)
    return summary


def _not_applicable(results, why) -> None:
    for finding_id in PER_TOOL:
        results.add_finding(finding_id, LAYER, "not-applicable", f"Nothing to judge: {why}.")


def _weight(tools):
    """About how many tokens the definitions cost a model that is given them: a
    quarter of their size as compact JSON. None when they cannot be written."""
    try:
        return len(json.dumps(tools, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8", "replace")) // 4
    except (ValueError, TypeError, RecursionError):
        return None


def _description(tool):
    value = tool.get("description")
    return isinstance(value, str) and bool(value.strip()), "no description"


def _input_schema(tool):
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict):
        return False, "no inputSchema object"
    if schema.get("type") != "object":
        return False, "inputSchema is not an object schema"
    properties, required = schema.get("properties"), schema.get("required")
    if "properties" in schema and not (isinstance(properties, dict) and all(isinstance(v, (dict, bool)) for v in properties.values())):
        return False, "inputSchema properties are not schemas"
    if "required" in schema and not (isinstance(required, list) and all(isinstance(name, str) for name in required)):
        return False, "inputSchema required is not a list of names"
    return True, ""


def _annotations(tool):
    notes = tool.get("annotations")
    return isinstance(notes, dict) and any(isinstance(notes.get(hint), bool) for hint in _HINTS), "no behaviour annotation"


def _reads_only(tool):
    notes = tool.get("annotations") if isinstance(tool.get("annotations"), dict) else {}
    name = tool.get("name")
    signs = []
    if notes.get("readOnlyHint") is False:
        signs.append("annotated as not read-only")
    if notes.get("destructiveHint") is True:
        signs.append("annotated as destructive")
    if isinstance(name, str) and _WRITE_VERBS & {token.lower() for token in _TOKENS.split(name[:256])}:
        signs.append("its name holds a write verb")
    return not signs, "; ".join(signs)


def _robots(run) -> None:
    fetcher = run.fetcher
    allowed = fetcher.mcp_robots()
    if allowed is None:
        origin = fetcher.mcp_identity()["origin"]
        state = fetcher.state_summary().get(origin, {})
        # Only the origins the portal run may request have their robots.txt read.
        reason = ("off-origin" if origin not in {str(allowed) for allowed in fetcher.allowed} else
                  "robots-unreachable" if state.get("robots") in ("unreachable", "refused") else "error")
        run.results.add_finding("mcp.robots", LAYER, "not-tested", "The robots.txt of the endpoint's origin was not read in this "
                                "run, so what it says about the endpoint is unknown. It is not fetched for this check.", reason=reason)
    elif allowed:
        run.results.add_finding("mcp.robots", LAYER, "pass", "robots.txt does not disallow the MCP endpoint for this client.")
    else:
        run.results.add_finding("mcp.robots", LAYER, "fail", "robots.txt disallows the MCP endpoint for this client. This tool "
                                "does not apply robots.txt to the endpoint, but an agent that follows it would not use the server.")
