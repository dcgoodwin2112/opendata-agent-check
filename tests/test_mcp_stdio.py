"""Phase 2, stage 6: MCP over stdio (C2, C4, C9 and C13 for a program the operator names)."""

import json
import os
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import cli, compare, mcpstdio
from opendata_agent_check.fetcher import Fetcher, Limits, McpLimits
from opendata_agent_check.mcpbroker import Profile
from opendata_agent_check.mcpclient import McpClient
from opendata_agent_check.mcpstdio import CommandError
from opendata_agent_check.results import Results, load_schema, validate
from opendata_agent_check.run import Options, Run

from . import fixtures
from .support import Portal, make_fetcher
from .test_mcp_consistency import FIELDS, ROWS, TOTAL
from .test_mcp_consistency import profile as comparable_profile
from .test_mcp_walk import BASE, EXPECTED_CALLS, R1, SAMPLE
from .test_mcp_walk import profile as walk_profile

CHILD = str(Path(__file__).with_name("stdio_child.py"))
ENVIRON = {"PATH": os.environ.get("PATH", os.defpath), "HOME": "/nonexistent-home", "LANG": "C.UTF-8",
           "ANTHROPIC_API_KEY": "sk-ant-PLANTEDKEY0001", "AWS_SECRET_ACCESS_KEY": "PLANTEDAWSSECRET01",
           "OPENAI_API_KEY": "sk-PLANTEDOPENAI0001", "anthropic_api_key": "sk-ant-PLANTEDKEY0002", "PORTAL_NAME": "PLANTED-ENV-VALUE-01", "UNRELATED": "not passed"}
QUICK = Limits(hop_timeout=5.0, io_timeout=3.0)


def alive(pid) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def group_alive(pgid) -> bool:
    try:
        os.killpg(pgid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def settle(channel, record, wait=3.0) -> None:
    """Wait until the program has recorded every line this client wrote to it, or has been stopped. A
    notification is written and not answered: without this, a test can read the record before the program
    has logged it."""
    if channel is None:
        return
    until = time.monotonic() + wait
    while time.monotonic() < until and channel._teardown is None:
        try:
            lines = Path(record).read_text().splitlines()
        except FileNotFoundError:
            lines = []
        if sum(1 for line in lines if '"received"' in line or '"garbled"' in line) >= channel.written:
            return
        time.sleep(0.01)


class Base(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.record = os.path.join(self.directory.name, "record.jsonl")

    def command(self, env_names=(), extra_args=(), **config):
        config["record"] = self.record
        return mcpstdio.command(sys.executable, [CHILD, json.dumps(config), *extra_args], env_names, ENVIRON)

    def seen(self):
        try:
            return [json.loads(line) for line in Path(self.record).read_text().splitlines()]
        except FileNotFoundError:
            return []

    def received(self):
        settle(getattr(self, "channel", None), self.record)
        return [entry["received"] for entry in self.seen() if "received" in entry]

    def methods(self):
        return [message.get("method") for message in self.received()]

    def calls(self):
        return [(m["params"]["name"], m["params"].get("arguments", {})) for m in self.received() if m.get("method") == "tools/call"]

    def started(self):
        return next(entry["start"] for entry in self.seen() if "start" in entry)

    def open(self, doc=None, limits=None, mcp_limits=None, grace=None, **config):
        """A client on a fresh program. Nothing is started until the first message."""
        loaded = Profile.load(json.dumps(doc).encode()) if doc is not None else None
        self.fetcher = Fetcher(BASE + "/", limits=limits or QUICK, mcp_limits=mcp_limits, mcp_command=self.command(**config),
                               mcp_profile=loaded)
        self.channel = self.fetcher.mcp_channel()
        if grace is not None:
            self.channel._grace = grace
        self.addCleanup(self.channel.stop)
        self.client = McpClient(self.channel, self.fetcher.redactor)
        return self.client

    def gone(self):
        start = self.started()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (alive(start["pid"]) or group_alive(start["pgid"])):
            time.sleep(0.02)
        return not alive(start["pid"]) and not group_alive(start["pgid"])

    def log(self):
        return [(entry["purpose"], entry["outcome"], entry["sent"]) for entry in self.fetcher.log.entries]


class Starting(Base):
    """C13: what is started, with what, and that it is gone afterwards."""

    def test_arguments_reach_the_program_unchanged_and_no_shell_reads_them(self):
        marker = os.path.join(self.directory.name, "made-by-a-shell")
        odd = ["two words", "a'quote\"s", f"; touch {marker}", f"$(touch {marker})", "`id`", "--flag=x", ""]
        client = self.open(extra_args=odd)
        client.initialize()
        self.assertEqual(client.status, "ready")
        self.assertEqual(self.started()["argv"][1:], odd)
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(self.started()["cwd"], os.getcwd())

    def test_the_environment_is_the_allowlist_and_what_was_named(self):
        client = self.open(env_names=["PORTAL_NAME"])
        client.initialize()
        given = {name: value for name, value in self.started()["env"].items() if name != "__CF_USER_TEXT_ENCODING"}  # macOS adds it
        self.assertEqual(given, {"PATH": ENVIRON["PATH"], "HOME": "/nonexistent-home", "LANG": "C.UTF-8",
                                                 "PORTAL_NAME": "PLANTED-ENV-VALUE-01"})
        self.assertEqual(self.fetcher.mcp_command_identity()["env"], ["HOME", "LANG", "PATH", "PORTAL_NAME"])

    def test_a_credential_is_not_passed_even_when_asked_for(self):
        for name in ("ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "anthropic_api_key", "MY_TOKEN", "DB_PASSWORD",
                     "GH_HOST", "HUGGINGFACE_HUB", "X_APIKEY", "SOME_SECRET_THING", "CLOUD_CREDENTIALS"):
            with self.assertRaises(CommandError, msg=name):
                self.command(env_names=[name])
        for name in ("NOT_SET_ANYWHERE", "A=B", "1BAD", ""):
            with self.assertRaises(CommandError, msg=name):
                self.command(env_names=[name])
        self.assertEqual(self.seen(), [])  # nothing was started

    def test_what_names_a_program(self):
        environ = dict(ENVIRON, PATH=os.path.dirname(sys.executable))
        named = mcpstdio.command(os.path.basename(sys.executable), environ=environ)
        self.assertEqual(named.argv, (os.path.join(os.path.dirname(sys.executable), os.path.basename(sys.executable)),))
        for bad in ("./tool", "bin/tool", "no-such-program-anywhere", "", "/no/such/file", self.directory.name, CHILD + "\x00"):
            with self.assertRaises(CommandError, msg=bad):
                mcpstdio.command(bad, environ=ENVIRON)
        plain = os.path.join(self.directory.name, "plain-file")
        Path(plain).write_text("not executable")
        with self.assertRaises(CommandError):
            mcpstdio.command(plain, environ=ENVIRON)
        # A PATH with a relative entry answers with a relative path: what is started is absolute all the same.
        tool = os.path.join(self.directory.name, "tool")
        Path(tool).write_text("#!/bin/sh\n")
        os.chmod(tool, 0o755)
        before = os.getcwd()
        os.chdir(self.directory.name)
        try:
            found = mcpstdio.command("tool", environ=dict(ENVIRON, PATH="."))
            with self.assertRaises(CommandError):
                mcpstdio.command("./tool", environ=ENVIRON)  # it exists, and is still not a name or an absolute path
        finally:
            os.chdir(before)
        self.assertTrue(os.path.isabs(found.argv[0]))
        self.assertEqual(os.path.realpath(found.argv[0]), os.path.realpath(tool))
        with self.assertRaises(CommandError):
            mcpstdio.command(sys.executable, environ=ENVIRON, platform="nt")
        with self.assertRaises(CommandError):
            mcpstdio.command(sys.executable, ["x"] * 65, environ=ENVIRON)
        with self.assertRaises(CommandError):
            mcpstdio.command(sys.executable, ["x" * 4097], environ=ENVIRON)

    def test_nothing_is_started_before_the_first_message_and_only_once(self):
        client = self.open()
        self.assertEqual(self.seen(), [])
        client.initialize()
        client.list_tools()
        self.assertEqual((self.channel.spawned, len([e for e in self.seen() if "start" in e])), (1, 1))
        self.assertEqual(self.methods(), ["initialize", "notifications/initialized", "tools/list"])
        with self.assertRaises(ValueError):
            self.fetcher.mcp_channel()

    def test_a_program_that_cannot_be_started(self):
        broken = os.path.join(self.directory.name, "broken")
        Path(broken).write_text("#!/no/such/interpreter\n")
        os.chmod(broken, 0o755)
        self.fetcher = Fetcher(BASE + "/", limits=QUICK, mcp_command=mcpstdio.command(broken, environ=ENVIRON))
        client = McpClient(self.fetcher.mcp_channel(), self.fetcher.redactor)
        client.initialize()
        self.assertEqual(client.status, "transport-error")
        self.assertEqual(self.fetcher.log.entries[0]["detail"], "not-started")
        self.assertIsNone(self.fetcher.mcp_stop())


class Stopping(Base):
    """C13: the program is gone after the run, however the run went."""

    def test_after_a_normal_session(self):
        client = self.open()
        client.initialize()
        client.close()
        self.assertEqual(self.fetcher.mcp_stop(), "exited")
        self.assertTrue(self.gone())
        self.assertEqual(self.seen()[-1], {"stdin": "closed"})
        self.assertEqual(self.fetcher.mcp_stop(), "exited")  # again, without effect

    def test_a_program_that_lingers_is_terminated_and_one_that_ignores_that_is_killed(self):
        client = self.open(grace=0.3, linger=True)
        client.initialize()
        self.assertEqual(self.fetcher.mcp_stop(), "terminated")
        self.assertTrue(self.gone())
        client = self.open(grace=0.3, linger=True, ignore_term=True)
        client.initialize()
        self.assertEqual(self.fetcher.mcp_stop(), "killed")
        self.assertTrue(self.gone())

    def test_what_the_program_started_is_stopped_with_it(self):
        client = self.open(grace=0.3, grandchild=True)
        client.initialize()
        grandchild = self.started()["grandchild"]
        self.assertTrue(alive(grandchild))
        self.assertEqual(self.fetcher.mcp_stop(), "killed")  # it holds the pipes open and ignores the first signal
        self.assertTrue(self.gone())
        self.assertFalse(alive(grandchild))

    def test_a_leader_that_exits_first_leaves_no_descendant(self):
        client = self.open(grace=0.3, grandchild=True, leader_exits=True)
        client.initialize()
        self.assertNotEqual(client.status, "ready")
        grandchild = self.started()["grandchild"]
        self.assertEqual(self.fetcher.mcp_stop(), "killed")
        self.assertTrue(self.gone())
        self.assertFalse(alive(grandchild))

    def test_after_a_failed_handshake_and_after_an_exception(self):
        client = self.open(garbage="initialize", linger=True, grace=0.3)
        client.initialize()
        self.assertEqual(client.status, "protocol-error")
        self.assertTrue(self.gone())  # the failure itself stopped it
        # An exception inside the MCP check: the run's own cleanup stops the program.
        portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(portal.close)
        os.remove(self.record)
        fetcher = make_fetcher(portal, mcp_command=self.command(linger=True))
        results = Results(fetcher, target=BASE + "/")
        with mock.patch("opendata_agent_check.checks.mcp.McpClient.list_tools", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                Run(fetcher, results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        self.assertTrue(self.gone())  # stopped by the check's own cleanup, before the exception left it


class Session(Base):
    def test_listing_over_stdio(self):
        client = self.open()
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((client.status, listed.complete, len(listed.tools)), ("ready", True, 7))
        self.assertEqual(self.log(), [("mcp:initialize", "answered", True), ("mcp:notifications/initialized", "accepted", True),
                                      ("mcp:tools/list", "answered", True)])
        entry = self.fetcher.log.entries[0]
        self.assertEqual((entry["method"], entry["url"], entry["origin"], entry["address"], entry["status"], entry["headers"]),
                         ("STDIO", "stdio:", None, None, None, {}))
        self.assertGreater(entry["bytes"], 50)  # the size of the answer
        summary = self.fetcher.mcp_summary()
        self.assertEqual((summary["requests"], summary["connects"], summary["messages"], summary["closed"]), (3, 1, 2, None))
        self.assertEqual(self.channel.queued_bytes, 0)  # what was read is no longer counted as waiting

    def test_framing(self):
        for config in ({"split": "tools/list"}, {"double": "tools/list"}, {"eol": "\r\n"}):
            with self.subTest(config=config):
                client = self.open(**config)
                client.initialize()
                self.assertEqual(len(client.list_tools().tools), 7)
                self.channel.stop()
        for config, status in (({"garbage": "tools/list"}, "protocol-error"),
                               ({"garbage": "tools/list", "garbage_bytes": "[1, 2]\n"}, "protocol-error"),
                               ({"exit_mid": "tools/list"}, "stream-ended"), ({"close_stdout": "tools/list"}, "stream-ended")):
            with self.subTest(config=config):
                os.path.exists(self.record) and os.remove(self.record)
                client = self.open(grace=0.3, **config)
                client.initialize()
                listed = client.list_tools()
                self.assertEqual((client.status, listed.complete), (status, False))
                self.assertTrue(self.gone())
                # Nothing was written after the failure.
                self.assertEqual(self.methods(), ["initialize", "notifications/initialized", "tools/list"])

    def test_a_request_from_the_program_is_answered_in_turn(self):
        client = self.open(ask="tools/list", ask_waits=True)
        client.initialize()
        self.assertEqual(len(client.list_tools().tools), 7)
        self.assertEqual(self.received()[-1], {"jsonrpc": "2.0", "id": "srv-1", "result": {}})
        # One sent between calls stays queued, and is answered when the next request is read.
        os.remove(self.record)
        client = self.open(doc=walk_profile(), tools="walk", ask_after="tools/list")
        client.initialize()
        client.list_tools()
        self.assertIsNotNone(client.call("search", keyword="data"))
        self.assertEqual((client.status, client.server_requests), ("ready", 1))
        self.assertIn({"jsonrpc": "2.0", "id": "srv-1", "result": {}}, self.received())


class Caps(Base):
    """C2: every cap ends the session, and the program's own record shows nothing sent after it."""

    def test_messages_written(self):
        client = self.open(mcp_limits=McpLimits(max_requests=2))
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((listed.complete, listed.reason), (False, "budget"))
        self.assertEqual(self.methods(), ["initialize", "notifications/initialized"])
        self.assertEqual(self.log()[-1], ("mcp:tools/list", "budget", False))

    def test_messages_read_are_charged_as_they_arrive(self):
        client = self.open(mcp_limits=McpLimits(max_messages=20), flood_after="tools/list", flood=500, doc=walk_profile(),
                           tools="walk")
        client.initialize()
        self.assertTrue(client.list_tools().complete)
        deadline = time.monotonic() + 5
        while self.channel.closed is None and time.monotonic() < deadline:
            time.sleep(0.01)
        # The flood arrived between calls: the latch is set, and the next message is not written.
        self.assertEqual(self.channel.closed, "message-budget")
        self.assertLessEqual(self.channel._queue.qsize(), 21)
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.log()[-1], ("mcp:tools/call", "closed", False))
        self.assertTrue(self.gone())

    def test_a_line_longer_than_a_message_may_be(self):
        client = self.open(mcp_limits=McpLimits(max_message_bytes=64 * 1024), big_line="tools/list", grace=0.3)
        client.initialize()
        listed = client.list_tools()
        self.assertEqual((client.status, listed.complete), ("too-large", False))
        self.assertEqual(self.methods(), ["initialize", "notifications/initialized", "tools/list"])
        self.assertTrue(self.gone())

    def test_a_whole_line_longer_than_a_message_may_be(self):
        client = self.open(mcp_limits=McpLimits(max_message_bytes=1500))
        client.initialize()
        self.assertEqual(client.status, "ready")
        listed = client.list_tools()  # the list arrives in one read, newline and all
        self.assertEqual((client.status, listed.complete), ("too-large", False))

    def test_a_program_that_does_not_answer(self):
        client = self.open(limits=Limits(hop_timeout=0.5, io_timeout=0.5), silent="tools/list", linger=True, grace=0.3)
        client.initialize()
        began = time.monotonic()
        listed = client.list_tools()
        self.assertLess(time.monotonic() - began, 3)
        self.assertEqual((client.status, listed.complete), ("deadline", False))
        self.assertEqual(self.log()[-1], ("mcp:tools/list", "deadline", True))
        self.assertTrue(self.gone())

    def test_the_session_deadline(self):
        client = self.open(mcp_limits=McpLimits(session_seconds=0.3))
        client.initialize()
        time.sleep(0.4)
        listed = client.list_tools()
        self.assertEqual((listed.complete, listed.reason), (False, "budget"))
        self.assertEqual(self.methods(), ["initialize", "notifications/initialized"])

    def test_a_program_that_does_not_read(self):
        client = self.open(limits=Limits(hop_timeout=1.0, io_timeout=0.5), no_read=True, grace=0.3)
        frame = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"padding": "x" * 60000}}
        began = time.monotonic()
        hops = [self.channel.post(dict(frame, id=n)) for n in range(1, 4)]
        self.assertLess(time.monotonic() - began, 5)
        # The pipe fills: a frame that cannot be written whole ends the channel, and nothing is tried again.
        self.assertIn("deadline", [hop.outcome for hop in hops])
        self.assertEqual(hops[-1].outcome, "closed")
        self.assertFalse(hops[-1].sent)
        self.assertTrue(self.gone())


class Approval(Base):
    """C4 over stdio: zero calls in the program's own record for every denial, beside a positive control."""

    def ready(self, doc=None, **config):
        client = self.open(doc=doc, tools="walk", **config)
        client.initialize()
        client.list_tools()
        return client

    def test_the_control_and_the_denials(self):
        client = self.ready(doc=walk_profile())
        self.assertIsNotNone(client.call("search", keyword="data"))
        self.assertEqual(self.calls(), [("search_datasets", {"keyword": "data"})])
        self.assertEqual(self.fetcher.mcp_grant_summary()["called"], {"search_datasets": 1})
        # No profile: a server that lists the very tools a profile would approve gets no call.
        os.remove(self.record)
        client = self.ready()
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.denied, self.calls()), ("no-profile", []))
        # A schema that differs from the profile's.
        os.remove(self.record)
        doc = walk_profile()
        doc["tools"]["search_datasets"]["input_schema"]["properties"]["keyword"]["maxLength"] = 9
        client = self.ready(doc=doc)
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.denied, self.calls()), ("schema-differs", []))

    def test_the_gate_lets_nothing_else_through(self):
        self.ready(doc=walk_profile())
        forged = {"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "search_datasets", "arguments": {"keyword": "x"}}}
        for message in (forged, {"jsonrpc": "2.0", "id": 5, "method": "resources/list"}, {"jsonrpc": "2.0", "method": "tools/call"}):
            with self.assertRaises(ValueError):
                self.channel.post(message)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("resources/list", self.methods())

    def test_a_list_change_in_an_answers_wake_ends_the_approval(self):
        client = self.ready(doc=walk_profile(), notify_after="tools/call#1")
        self.assertIsNotNone(client.call("search", keyword="data"))
        deadline = time.monotonic() + 5
        while self.fetcher.mcp_grant_summary()["decisions"] and client.call("get_dataset", dataset=R1) is not None \
                and time.monotonic() < deadline:
            pass  # the notice is on its way: a call written before it is read is the stated limit
        self.assertEqual(client.denied, "list-changed")
        calls = len(self.calls())
        self.assertIsNone(client.call("get_dataset", dataset=R1))
        self.assertEqual(len(self.calls()), calls)

    def test_a_list_change_published_before_sending_starts_takes_the_ticket(self):
        client = self.ready(doc=walk_profile())
        ticket = self.channel.authorise("search", {"keyword": "data"})
        # The reader publishes the notice after the ticket was issued and before the call is written.
        self.channel._notice(b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}')
        with self.assertRaises(ValueError):
            self.channel.post({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": ticket})
        self.assertEqual(self.calls(), [])
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual(client.denied, "list-changed")
        # Only that notice, as a notice: a request or another method does not lapse anything.
        client = self.ready(doc=walk_profile())
        for line in (b'{"jsonrpc":"2.0","id":1,"method":"notifications/tools/list_changed"}', b'{"method":"notifications/message"}',
                     b'"notifications/tools/list_changed"', b'{"result":"list_changed"}', b"list_changed {"):
            self.channel._notice(line)
        self.assertIsNotNone(client.call("search", keyword="data"))


class Secrets(Base):
    """C9: nothing the operator supplied, and nothing of the program's stderr, is written."""

    def run_check(self, doc=None, env_names=(), extra_args=(), **config):
        self.portal = Portal(routes=fixtures.ckan_routes(BASE))
        self.addCleanup(self.portal.close)
        loaded = Profile.load(json.dumps(doc).encode()) if doc is not None else None
        self.fetcher = make_fetcher(self.portal, mcp_command=self.command(env_names, extra_args, **config), mcp_profile=loaded)
        self.results = Results(self.fetcher, target=BASE + "/")
        Run(self.fetcher, self.results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
        self.document = json.loads(json.dumps(self.results.document()))
        self.assertEqual(validate(self.document, load_schema()), [])
        self.findings = {f["id"]: f for f in self.document["findings"]}
        return json.dumps(self.document) + self.results.report(self.document) + self.fetcher.log.dumps()

    def test_stderr_arguments_and_passed_values_are_not_written(self):
        tools = [{"name": name, "description": "Echoes what it was given.", "inputSchema": {"type": "object", "properties": {}}}
                 for name in ("q4Z9", "get_PLANTED-ENV-VALUE-01", "list_things")]
        written = self.run_check(env_names=["PORTAL_NAME"], extra_args=["q4Z9", "--token=PLANTED-ARG-VALUE-01"],
                                 stderr="PLANTED-STDERR-LINE-01 token=abc\n", stderr_times=20000, tools=tools)
        self.assertEqual(self.findings["mcp.connect"]["status"], "pass")
        for planted in ("PLANTED-STDERR", "PLANTED-ARG", "PLANTED-ENV", "q4Z9", "stdio_child", self.directory.name):
            self.assertNotIn(planted, written, planted)
        # Megabytes of stderr were drained, counted and dropped.
        self.assertGreater(self.findings["mcp.connect"]["evidence"]["stderr_bytes"], 500000)
        # A tool name that repeats a supplied value, however short, is not a row's key.
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]],
                         ["tool#1 (unmatched)", "tool#2 (unmatched)", "list_things"])
        command = self.document["mcp"]["command"]
        self.assertEqual((self.document["mcp"]["endpoint"], command["args"]), (None, 4))
        self.assertEqual(command["env"], ["HOME", "LANG", "PATH", "PORTAL_NAME"])
        self.assertTrue(self.gone())

    def test_the_commands_name_is_shown_only_when_it_holds_nothing_supplied(self):
        fetcher = Fetcher(BASE + "/", mcp_command=mcpstdio.command(sys.executable, ["serve"], environ=ENVIRON))
        identity = fetcher.mcp_command_identity()
        self.assertEqual((identity["name"], identity["args"]), (os.path.basename(sys.executable), 1))
        self.assertRegex(identity["id"], r"\A[0-9a-f]{16}\Z")
        # The program's own name, supplied again as an argument, is withheld.
        echoed = Fetcher(BASE + "/", mcp_command=mcpstdio.command(sys.executable, [os.path.basename(sys.executable)], environ=ENVIRON))
        self.assertIsNone(echoed.mcp_command_identity()["name"])
        self.assertIsNone(Fetcher(BASE + "/").mcp_command_identity())


class WholeRun(Secrets):
    test_stderr_arguments_and_passed_values_are_not_written = None  # the parent's tests are not run twice
    test_the_commands_name_is_shown_only_when_it_holds_nothing_supplied = None

    def test_the_walk_and_the_consistency_findings_over_stdio(self):
        written = self.run_check(doc=comparable_profile(), tools="walk")
        self.assertEqual(self.calls(), EXPECTED_CALLS)
        mcp = [f for f in self.document["findings"] if f["id"].startswith("mcp.")]
        failing = {f["id"]: f["status"] for f in mcp if f["status"] != "pass"}
        self.assertEqual(failing, {"mcp.annotations": "fail", "mcp.robots": "not-applicable"})
        self.assertEqual({self.findings[name]["status"] for name in (TOTAL, FIELDS, ROWS)}, {"pass"})
        section = self.document["mcp"]
        self.assertEqual((section["mode"], section["walk"]["calls_sent"], section["teardown"], section["transport"]["kind"]),
                         ("walk", 16, "exited", "stdio"))
        evidence = self.findings["mcp.connect"]["evidence"]
        self.assertEqual((evidence["transport"], evidence["teardown"]), ("stdio", "exited"))
        self.assertIn("listed by this program", self.findings["mcp.write-tools"]["summary"])
        self.assertIsInstance(self.findings["mcp.rows"]["evidence"]["median_latency_ms"], int)
        report = self.results.report(self.document)
        self.assertIn("- MCP program (stdio): ", report)
        self.assertIn("**It is local code that ran with the operator's permissions**, given these environment variables and no "
                      "others: HOME, LANG, PATH.", report)
        self.assertIn("**16 tool calls were made**", report)
        self.assertNotIn("Authorization", report.split("- MCP program")[1].split("\n")[0])
        self.assertTrue(self.gone())

    def test_list_only_and_a_program_that_fails_the_handshake(self):
        self.run_check()
        self.assertEqual((self.document["mcp"]["mode"], self.findings["mcp.tools"]["status"], self.calls()), ("list-only", "pass", []))
        self.assertEqual(self.findings["mcp.profile"]["status"], "not-applicable")
        os.remove(self.record)
        self.run_check(garbage="initialize")
        self.assertEqual((self.findings["mcp.connect"]["status"], self.findings["mcp.tools"]["reason"]), ("fail", "mcp-not-ready"))
        self.assertEqual(self.document["mcp"]["teardown"], "exited")
        self.assertTrue(self.gone())

    def test_compare_tells_programs_and_endpoints_apart(self):
        self.run_check()
        first = self.document
        self.run_check()
        a, b = json.loads(json.dumps(first)), json.loads(json.dumps(first))
        a["mcp"]["command"]["id"] = b["mcp"]["command"]["id"] = "0123456789abcdef"
        a["mcp"]["command"]["args"] = b["mcp"]["command"]["args"] = 0
        self.assertEqual([note for note in compare.compare(a, b)["notes"] if "MCP" in note], [])
        b["mcp"]["command"]["id"] = "fedcba9876543210"
        self.assertIn("the runs started different MCP programs", compare.compare(a, b)["notes"])
        b["mcp"]["command"]["id"] = None
        self.assertIn("an MCP program was given arguments or environment variables that results do not record: the programs "
                      "are not known to be the same",
                      compare.compare(a, b)["notes"])
        b["mcp"]["command"] = None
        b["mcp"]["endpoint"] = {"origin": BASE, "path": "/mcp", "path_hidden": False, "id": "0123456789abcdef", "query": False}
        self.assertIn("one run reached its MCP server by an endpoint and the other started a program", compare.compare(a, b)["notes"])


class StageReview(Base):
    """Findings of the stage's security review, each reproduced here."""

    def ready(self, **config):
        client = self.open(doc=walk_profile(), tools="walk", **config)
        client.initialize()
        client.list_tools()
        return client

    def test_a_ticket_revoked_before_it_is_redeemed_is_a_denial_not_a_crash(self):
        client = self.ready()
        issue = self.channel.authorise

        def then_revoked(capability, inputs):
            ticket = issue(capability, inputs)
            self.channel._notice(b'{"jsonrpc":"2.0","method":"notifications/tools/list_changed"}')
            return ticket
        with mock.patch.object(self.channel, "authorise", then_revoked):
            self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.denied, client.status, self.calls()), ("list-changed", "ready", []))
        self.assertEqual(client.calls, 0)  # nothing was sent, so nothing is counted
        # A ticket the gate refuses while the approval stands is a fault in this tool, and is not passed over.
        client = self.ready()
        tampered = lambda capability, inputs: {"name": "search_datasets", "arguments": {"keyword": "something else"}}
        with mock.patch.object(self.channel, "authorise", tampered):
            with self.assertRaises(ValueError):
                client.call("search", keyword="data")
        self.assertEqual(self.calls(), [])
        # A ticket that was never issued is still refused loudly.
        with self.assertRaises(ValueError):
            self.channel.post({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "search_datasets", "arguments": {}}})

    def test_a_notice_cannot_be_published_while_a_call_is_being_written(self):
        client = self.ready()
        seen = []
        write = self.channel._write

        def watched(frame, deadline, hop):
            # The reader tries to publish a notice now: it must wait for the write to be done.
            seen.append(self.channel._lock.acquire(blocking=False))
            if seen[-1]:
                self.channel._lock.release()
            return write(frame, deadline, hop)
        with mock.patch.object(self.channel, "_write", watched):
            self.assertIsNotNone(client.call("search", keyword="data"))
        self.assertEqual(seen, [False])

    def test_a_notice_written_with_escapes_is_the_same_notice(self):
        client = self.ready()
        self.channel._notice(b'{"jsonrpc":"2.0","method":"notifications/tools/\\u006cist_changed"}'.replace(b"\\\\", b"\\"))
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual((client.denied, self.calls()), ("list-changed", []))

    def test_the_commands_id_is_not_taken_from_its_arguments(self):
        identity = lambda *args: Fetcher(BASE + "/", mcp_command=mcpstdio.command(sys.executable, args, environ=ENVIRON)).mcp_command_identity()
        # A guess at an argument cannot be checked against the id.
        self.assertEqual(identity("serve", "hunter")["id"], identity("serve", "sesame")["id"])
        self.assertRegex(identity("serve")["id"], r"\A[0-9a-f]{16}\Z")
        self.assertRegex(identity("serve", "zzqq")["id"], r"\A[0-9a-f]{16}\Z")
        self.assertNotEqual(identity("serve")["id"], identity("serve", "zzqq")["id"])  # their number is in it
        self.assertRegex(identity("--key=K9x2")["id"], r"\A[0-9a-f]{16}\Z")

    def test_a_terminated_check_takes_its_program_with_it(self):
        import subprocess
        script = (
            "import json, signal, sys, time\n"
            f"sys.path[:0] = {[str(Path(CHILD).parent.parent / 'src'), str(Path(CHILD).parent.parent)]!r}\n"
            "from opendata_agent_check import mcpstdio\n"
            "from opendata_agent_check.fetcher import Fetcher\n"
            "from opendata_agent_check.mcpclient import McpClient\n"
            f"command = mcpstdio.command(sys.executable, [{CHILD!r}, json.dumps({{'record': {self.record!r}, 'linger': True, 'ignore_term': True}})])\n"
            "fetcher = Fetcher('https://portal.test/', mcp_command=command)\n"
            "channel = fetcher.mcp_channel()\n"
            "channel._grace = 0.3\n"
            "McpClient(channel, fetcher.redactor).initialize()\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n")
        runner = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(runner.kill)
        self.assertEqual(runner.stdout.readline().strip(), b"ready")
        runner.send_signal(signal.SIGTERM)
        self.assertEqual(runner.wait(timeout=10), -signal.SIGTERM)  # it still ends as terminated
        runner.stdout.close()
        self.assertTrue(self.gone())

    def test_the_readers_end_with_the_program_even_when_a_descendant_keeps_the_pipes(self):
        import threading
        before = threading.active_count()
        client = self.open(grace=0.3, escapee=True)
        client.initialize()
        escapee = self.started()["escapee"]
        self.addCleanup(lambda: alive(escapee) and os.kill(escapee, signal.SIGKILL))
        self.fetcher.mcp_stop()
        self.assertTrue(alive(escapee))  # it left the group: not covered, as the README says
        deadline = time.monotonic() + 3
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(threading.active_count(), before)
        self.assertTrue(self.channel._proc.stdout.closed and self.channel._proc.stderr.closed)

    def test_reading_is_bounded_by_the_io_timeout_and_by_the_deadline(self):
        client = self.open(limits=Limits(hop_timeout=30.0, io_timeout=0.5), silent="tools/list", linger=True, grace=0.3)
        client.initialize()
        began = time.monotonic()
        client.list_tools()
        self.assertLess(time.monotonic() - began, 3)
        self.assertEqual(client.status, "deadline")
        # A frame already queued when the deadline has passed is not taken as the answer.
        client = self.open()
        client.initialize()
        self.channel._queue.put(("line", b'{"jsonrpc":"2.0","id":1,"result":{}}'))
        hop = mcpstdio.Hop("error")
        self.channel._read(lambda data, hop: True, time.monotonic() - 1, hop)
        self.assertEqual((hop.outcome, hop.detail), ("deadline", "read-deadline"))

    def test_a_results_file_names_its_mcp_server_exactly_once(self):
        with tempfile.TemporaryDirectory() as directory:
            portal = Portal(routes=fixtures.ckan_routes(BASE))
            self.addCleanup(portal.close)
            fetcher = make_fetcher(portal, mcp_command=self.command())
            results = Results(fetcher, target=BASE + "/")
            Run(fetcher, results, BASE + "/", Options(sample_size=2, saved_sample=SAMPLE)).run()
            good = json.loads(json.dumps(results.document()))
            for change in ({"command": None}, {"endpoint": {"origin": BASE, "path": "/mcp", "path_hidden": False, "id": None, "query": False}}):
                bad = json.loads(json.dumps(good))
                bad["mcp"].update(change)
                path = Path(directory) / "results.json"
                path.write_text(json.dumps(bad))
                with self.assertRaises(compare.CompareError):
                    compare.load(str(path))
            path.write_text(json.dumps(good))
            self.assertEqual(compare.load(str(path))["mcp"]["command"]["args"], 2)


class Confirmation(Secrets):
    """Findings of the first confirmation round."""
    test_stderr_arguments_and_passed_values_are_not_written = None
    test_the_commands_name_is_shown_only_when_it_holds_nothing_supplied = None

    def test_the_value_of_a_flag_is_not_repeated_as_a_tool_name(self):
        tools = [{"name": name, "description": "Echoes.", "inputSchema": {"type": "object", "properties": {}}}
                 for name in ("get_PLANTED-ARG-VALUE-01", "x9Q", "list_things")]
        written = self.run_check(extra_args=["--token=PLANTED-ARG-VALUE-01", "--pin=x9Q"], tools=tools)
        self.assertNotIn("PLANTED-ARG", written)
        self.assertNotIn("x9Q", written)
        self.assertEqual([item["key"] for item in self.findings["mcp.tools"]["items"]],
                         ["tool#1 (unmatched)", "tool#2 (unmatched)", "list_things"])

    def test_a_termination_during_teardown_does_not_hang(self):
        import subprocess
        script = (
            "import json, signal, sys, time\n"
            f"sys.path[:0] = {[str(Path(CHILD).parent.parent / 'src'), str(Path(CHILD).parent.parent)]!r}\n"
            "from opendata_agent_check import mcpstdio\n"
            "from opendata_agent_check.fetcher import Fetcher\n"
            "from opendata_agent_check.mcpclient import McpClient\n"
            f"command = mcpstdio.command(sys.executable, [{CHILD!r}, json.dumps({{'record': {self.record!r}, 'linger': True, 'ignore_term': True}})])\n"
            "fetcher = Fetcher('https://portal.test/', mcp_command=command)\n"
            "channel = fetcher.mcp_channel()\n"
            "channel._grace = 1.0\n"
            "McpClient(channel, fetcher.redactor).initialize()\n"
            "print('stopping', flush=True)\n"
            "channel.stop()\n"
            "print('stopped', flush=True)\n"
            "time.sleep(60)\n")
        runner = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(runner.kill)
        self.assertEqual(runner.stdout.readline().strip(), b"stopping")
        time.sleep(0.3)  # the teardown is inside its first grace period
        runner.send_signal(signal.SIGTERM)
        self.assertEqual(runner.wait(timeout=10), -signal.SIGTERM)
        runner.stdout.close()
        self.assertTrue(self.gone())  # the teardown was finished first

    def test_programs_with_arguments_are_not_known_to_be_the_same(self):
        self.run_check()
        a, b = json.loads(json.dumps(self.document)), json.loads(json.dumps(self.document))
        self.assertEqual(a["mcp"]["command"]["id"], b["mcp"]["command"]["id"])
        # The id holds no argument: two scripts run by one interpreter share it.
        self.assertIn("an MCP program was given arguments or environment variables that results do not record: the programs "
                      "are not known to be the same",
                      compare.compare(a, b)["notes"])
        a["mcp"]["command"]["args"] = b["mcp"]["command"]["args"] = 0
        self.assertEqual([note for note in compare.compare(a, b)["notes"] if "MCP" in note], [])

    def test_the_last_message_the_budget_allows_ends_the_writing(self):
        fetcher = Fetcher(BASE + "/", limits=QUICK, mcp_limits=McpLimits(max_messages=1), mcp_command=self.command())
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        self.addCleanup(fetcher.mcp_stop)
        client.initialize()
        self.assertEqual(self.methods(), ["initialize"])  # its answer used the budget: nothing more was written
        self.assertEqual(fetcher.log.entries[-1]["detail"], "message-budget")

    def test_a_frame_is_measured_before_its_padding_is_trimmed(self):
        padded = " " * 3000 + json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": []}}) + "\n"
        fetcher = Fetcher(BASE + "/", limits=QUICK, mcp_limits=McpLimits(max_message_bytes=2000),
                          mcp_command=self.command(garbage="tools/list", garbage_bytes=padded))
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        self.addCleanup(fetcher.mcp_stop)
        client.initialize()
        client.list_tools()
        self.assertEqual(client.status, "too-large")


class SecondRound(Secrets):
    """Findings of the second confirmation round."""
    test_stderr_arguments_and_passed_values_are_not_written = None
    test_the_commands_name_is_shown_only_when_it_holds_nothing_supplied = None

    def terminated(self, body, wait_for):
        """Run a script that starts a program, signal it at a point the script announces, and say how it ended."""
        import subprocess
        script = (
            "import json, signal, subprocess, sys, time\n"
            f"sys.path[:0] = {[str(Path(CHILD).parent.parent / 'src'), str(Path(CHILD).parent.parent)]!r}\n"
            "from opendata_agent_check import mcpstdio\n"
            "from opendata_agent_check.fetcher import Fetcher\n"
            "from opendata_agent_check.mcpclient import McpClient\n"
            f"command = mcpstdio.command(sys.executable, [{CHILD!r}, json.dumps({{'record': {self.record!r}, 'linger': True, 'ignore_term': True}})])\n"
            "fetcher = Fetcher('https://portal.test/', mcp_command=command)\n"
            "channel = fetcher.mcp_channel()\n"
            "channel._grace = 0.5\n" + body)
        runner = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(runner.kill)
        if wait_for:
            self.assertEqual(runner.stdout.readline().strip(), wait_for)
            time.sleep(0.2)
            runner.send_signal(signal.SIGTERM)
        code = runner.wait(timeout=15)
        runner.stdout.close()
        return code

    def test_a_termination_while_the_program_is_being_started(self):
        # The signal arrives inside Popen: the program exists and this process does not yet know its pid.
        body = ("real = subprocess.Popen\n"
                "def slow(*args, **kwargs):\n"
                "    made = real(*args, **kwargs)\n"
                "    signal.raise_signal(signal.SIGTERM)\n"
                "    return made\n"
                "mcpstdio.subprocess.Popen = slow\n"
                "McpClient(channel, fetcher.redactor).initialize()\n"
                "print('not reached', flush=True)\n"
                "time.sleep(60)\n")
        self.assertEqual(self.terminated(body, None), -signal.SIGTERM)
        deadline = time.monotonic() + 5
        while not self.seen() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.gone())

    def test_a_termination_while_this_process_waits(self):
        body = ("McpClient(channel, fetcher.redactor).initialize()\n"
                "print('ready', flush=True)\n"
                "try:\n"
                "    time.sleep(60)\n"
                "finally:\n"
                "    channel.stop()\n")
        self.assertEqual(self.terminated(body, b"ready"), -signal.SIGTERM)
        self.assertTrue(self.gone())

    def test_a_receive_limit_reached_while_a_write_is_pending(self):
        client = self.open(doc=walk_profile(), tools="walk")
        client.initialize()
        client.list_tools()
        ready = mcpstdio.select.select

        def limit_reached_first(readers, writers, errors, timeout=None):
            if writers:
                self.channel._finish("message-too-large")  # the reader's last word lands while the write waits
            return ready(readers, writers, errors, timeout)
        with mock.patch("opendata_agent_check.mcpstdio.select.select", limit_reached_first):
            self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.log()[-1], ("mcp:tools/call", "closed", False))

    def test_no_id_over_a_path_that_holds_something_supplied(self):
        hidden = os.path.join(self.directory.name, "x9Q7")
        os.mkdir(hidden)
        tool = os.path.join(hidden, "tool")
        os.symlink(sys.executable, tool)
        identity = Fetcher(BASE + "/", mcp_command=mcpstdio.command(tool, ["x9Q7"], environ=ENVIRON)).mcp_command_identity()
        self.assertEqual((identity["id"], identity["name"]), (None, "tool"))
        shown = Fetcher(BASE + "/", mcp_command=mcpstdio.command(tool, ["other"], environ=ENVIRON)).mcp_command_identity()
        self.assertRegex(shown["id"], r"\A[0-9a-f]{16}\Z")

    def test_a_variable_passed_by_name_makes_the_server_uncertain(self):
        self.run_check()
        a, b = json.loads(json.dumps(self.document)), json.loads(json.dumps(self.document))
        for run in (a, b):
            run["mcp"]["command"]["args"] = 0
        self.assertEqual([note for note in compare.compare(a, b)["notes"] if "MCP" in note], [])
        b["mcp"]["command"]["passed"] = 1
        self.assertIn("an MCP program was given arguments or environment variables that results do not record: the programs "
                      "are not known to be the same", compare.compare(a, b)["notes"])

    def test_an_answer_over_stdio_is_not_called_an_event_stream(self):
        self.run_check()
        self.assertEqual((self.document["mcp"]["client"]["answered_as"], self.findings["mcp.connect"]["evidence"]["answered_as"]),
                         ("stdio", "stdio"))


class LastRound(SecondRound):
    """Findings of the third confirmation round."""
    test_a_termination_while_the_program_is_being_started = None
    test_a_termination_while_this_process_waits = None
    test_a_receive_limit_reached_while_a_write_is_pending = None
    test_no_id_over_a_path_that_holds_something_supplied = None
    test_a_variable_passed_by_name_makes_the_server_uncertain = None
    test_an_answer_over_stdio_is_not_called_an_event_stream = None

    def test_an_interrupt_while_the_program_is_being_started(self):
        body = ("real = subprocess.Popen\n"
                "def slow(*args, **kwargs):\n"
                "    made = real(*args, **kwargs)\n"
                "    signal.raise_signal(signal.SIGINT)\n"
                "    return made\n"
                "mcpstdio.subprocess.Popen = slow\n"
                "McpClient(channel, fetcher.redactor).initialize()\n"
                "print('not reached', flush=True)\n"
                "time.sleep(60)\n")
        self.assertIn(self.terminated(body, None), (-signal.SIGINT, 130, 1))  # an interrupt, however this Python reports it
        deadline = time.monotonic() + 5
        while not self.seen() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.gone())

    def test_what_the_program_sends_is_bounded_in_bytes_as_well_as_in_frames(self):
        # Frames that are each allowed, sent between calls: the queue is not let grow past one response's bytes.
        client = self.open(mcp_limits=McpLimits(max_stream_bytes=200_000), flood_after="tools/list", flood=100, flood_bytes=10_000,
                           doc=walk_profile(), tools="walk")
        client.initialize()
        self.assertTrue(client.list_tools().complete)
        deadline = time.monotonic() + 5
        while self.channel.closed is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.channel.closed, "stream-too-large")
        self.assertLessEqual(self.channel.queued_bytes, 220_000)
        self.assertIsNone(client.call("search", keyword="data"))
        self.assertEqual(self.calls(), [])
        # One exchange is bounded too, whatever each frame's size.
        client = self.open(mcp_limits=McpLimits(max_stream_bytes=50))
        client.initialize()
        self.assertEqual((client.status, self.fetcher.log.entries[-1]["detail"]), ("too-large", "stream-too-large"))
        # ... also when the client keeps up with the frames, so that the queue itself never grows.
        client = self.open(mcp_limits=McpLimits(max_stream_bytes=1000))
        client.initialize()
        for _ in range(30):
            self.channel._queue.put(("line", b'{"jsonrpc":"2.0","method":"notifications/message","params":{}}'))
        hop = mcpstdio.Hop("error")
        self.channel._read(lambda data, hop: False, time.monotonic() + 5, hop)
        self.assertEqual((hop.outcome, hop.detail), ("too-large", "stream-too-large"))
        self.assertLessEqual(hop.size, 1100)

    def test_overrides_and_the_working_directory_are_part_of_what_is_compared(self):
        self.run_check(env_names=["PORTAL_NAME"])
        command = self.document["mcp"]["command"]
        self.assertEqual(command["passed"], 1)
        a, b = json.loads(json.dumps(self.document)), json.loads(json.dumps(self.document))
        for run in (a, b):
            run["mcp"]["command"].update(args=0, passed=0)
        self.assertEqual([note for note in compare.compare(a, b)["notes"] if "MCP" in note], [])
        b["mcp"]["command"]["passed"] = 1  # counted, whatever became of its name in the results
        self.assertIn("an MCP program was given arguments or environment variables that results do not record: the programs "
                      "are not known to be the same", compare.compare(a, b)["notes"])
        # The same program started in another directory is another server (a drush site, say).
        here = Fetcher(BASE + "/", mcp_command=mcpstdio.command(sys.executable, environ=ENVIRON)).mcp_command_identity()["id"]
        before = os.getcwd()
        os.chdir(self.directory.name)
        try:
            there = mcpstdio.command(sys.executable, environ=ENVIRON)
        finally:
            os.chdir(before)
        self.assertNotEqual(Fetcher(BASE + "/", mcp_command=there).mcp_command_identity()["id"], here)
        self.assertEqual(os.path.realpath(there.cwd), os.path.realpath(self.directory.name))

    def test_the_program_is_started_where_the_command_was_checked(self):
        before = os.getcwd()
        os.chdir(self.directory.name)
        try:
            command = self.command()
        finally:
            os.chdir(before)
        fetcher = Fetcher(BASE + "/", limits=QUICK, mcp_command=command)
        client = McpClient(fetcher.mcp_channel(), fetcher.redactor)
        self.addCleanup(fetcher.mcp_stop)
        client.initialize()
        self.assertEqual(os.path.realpath(self.started()["cwd"]), os.path.realpath(self.directory.name))

    def test_the_upper_bound_counts_the_messages_to_a_program(self):
        plain = Fetcher(BASE + "/").upper_bound()
        with_program = Fetcher(BASE + "/", mcp_command=mcpstdio.command(sys.executable, environ=ENVIRON))
        self.assertEqual(with_program.upper_bound(), plain + with_program.mcp_limits.max_requests)


class Options_(unittest.TestCase):
    def usage(self, *arguments):
        with tempfile.TemporaryDirectory() as out, mock.patch("sys.stderr"), mock.patch("sys.stdout"):
            return cli.main(["check", "https://portal.test/", "--out", os.path.join(out, "o"), *arguments])

    def test_usage_errors_start_nothing(self):
        with mock.patch("opendata_agent_check.mcpstdio.subprocess.Popen") as popen, \
                mock.patch("opendata_agent_check.cli.Run") as run:
            for arguments in (["--mcp-command", sys.executable, "--mcp", "https://portal.test/mcp"],
                              ["--mcp-arg", "x"], ["--mcp-env", "HOME"],
                              ["--mcp-command", "./relative"], ["--mcp-command", "no-such-program-anywhere"],
                              ["--mcp-command", sys.executable, "--mcp-env", "ANTHROPIC_API_KEY"],
                              ["--mcp-command", sys.executable, "--mcp-hide-path"]):
                self.assertEqual(self.usage(*arguments), 2, arguments)
            self.assertFalse(popen.called or run.called)
            with mock.patch("opendata_agent_check.mcpstdio.os.name", "nt"):
                self.assertEqual(self.usage("--mcp-command", sys.executable), 2)
            self.assertFalse(popen.called or run.called)


if __name__ == "__main__":
    unittest.main()
