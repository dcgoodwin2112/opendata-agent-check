"""A stdio MCP server for tests, started as a program by the code under test.

    python tests/stdio_child.py '{"record": "/tmp/x.jsonl", "tools": "walk"}'

It records what it was started with and every line it receives to the file
named by `record`, so a test can assert on what the child itself saw. The
other keys switch on one misbehaviour each. It finds the repository from its
own location: the environment it is given is deliberately bare.
"""

import json
import os
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src")]

from tests.mcp_fake import McpFake  # noqa: E402


def main():
    config = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
    record = open(config["record"], "a", encoding="utf-8") if config.get("record") else None

    def note(entry):
        if record is not None:
            record.write(json.dumps(entry) + "\n")
            record.flush()

    out = sys.stdout.buffer

    def emit(payload, raw=False):
        out.write(payload if raw else json.dumps(payload).encode() + config.get("eol", "\n").encode())
        out.flush()

    if config.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    started = {"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid(), "pgid": os.getpgid(0), "cwd": os.getcwd()}
    if config.get("grandchild"):
        # A descendant in the same group that holds the pipes open and does not leave when asked.
        code = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(600)"
        started["grandchild"] = subprocess.Popen([sys.executable, "-c", code]).pid
    if config.get("escapee"):
        # A descendant that leaves the group and keeps the pipes: cleanup does not reach it.
        started["escapee"] = subprocess.Popen([sys.executable, "-c", "import time\ntime.sleep(600)"], start_new_session=True).pid
    note({"start": started})
    if config.get("stderr"):
        sys.stderr.write(config["stderr"] * config.get("stderr_times", 1))
        sys.stderr.flush()
    if config.get("leader_exits"):
        os._exit(0)
    if config.get("no_read"):
        time.sleep(600)

    tools = None
    if config.get("tools") == "walk":
        from tests.test_mcp_walk import walk_tools
        tools = walk_tools(**config.get("faults", {}))
    elif isinstance(config.get("tools"), list):
        tools = config["tools"]  # definitions only: such tools are listed, not called
    fake = McpFake(tools=tools, **config.get("switches", {}))
    counts, backlog, held = {}, [], []

    def lines():
        while True:
            line = backlog.pop(0) if backlog else sys.stdin.buffer.readline()
            if not line:
                return
            yield line

    for line in lines():
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            note({"garbled": len(line)})
            continue
        note({"received": message})
        method = message.get("method") if isinstance(message, dict) else None
        counts[method] = counts.get(method, 0) + 1
        # Each switch names the message it acts on: "tools/list", or "tools/call#2" for the second call.
        here = {method, f"{method}#{counts[method]}"}
        reply = fake.handle(message) if isinstance(message, dict) else None
        if held and reply is not None:
            emit(held.pop())  # an answer kept back, now late: it arrives ahead of the next one
        if config.get("hold") in here:
            held.append(reply)
            continue
        if config.get("silent") in here:
            continue
        if config.get("ask") in here:
            emit({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
            if config.get("ask_waits"):
                answer = json.loads(sys.stdin.buffer.readline() or b"null")
                note({"received": answer})
        if config.get("notify_before") in here:
            emit({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        if config.get("garbage") in here:
            emit(config.get("garbage_bytes", "this is not JSON\n").encode(), raw=True)
            continue
        if config.get("big_line") in here:
            emit(b"x" * config.get("big_bytes", 3 * 1024 * 1024), raw=True)  # no newline in megabytes
            time.sleep(600)
        if config.get("exit_mid") in here:
            emit(json.dumps(reply).encode()[:20], raw=True)
            os._exit(0)
        if config.get("close_stdout") in here:
            out.close()
            os.close(1)
            time.sleep(600)
        if reply is not None:
            if config.get("split") in here:
                whole = json.dumps(reply).encode() + b"\n"
                emit(whole[:15], raw=True)
                time.sleep(0.1)
                emit(whole[15:], raw=True)
            elif config.get("double") in here:
                emit(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}).encode() + b"\n"
                     + json.dumps(reply).encode() + b"\n", raw=True)
            else:
                emit(reply)
        if config.get("notify_after") in here:
            emit({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        if config.get("flood_after") in here:
            for _ in range(config.get("flood", 500)):
                emit({"jsonrpc": "2.0", "method": "notifications/message", "params": {"pad": "x" * config.get("flood_bytes", 0)}})
        if config.get("ask_after") in here:
            emit({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
            while True:  # acts on nothing more until its own request is answered
                later = sys.stdin.buffer.readline()
                if not later:
                    break
                if b'"srv-1"' in later and b'"method"' not in later:
                    note({"received": json.loads(later)})
                    break
                backlog.append(later)
    note({"stdin": "closed"})
    if config.get("linger"):
        time.sleep(600)


if __name__ == "__main__":
    main()
