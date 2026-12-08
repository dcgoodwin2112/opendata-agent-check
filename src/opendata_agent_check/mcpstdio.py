"""MCP over the standard input and output of a program the operator names.

The program is local code run with the operator's permissions. This module
confines what is sent to it (the same gate and grant as over HTTP), how much is
read from it, and how long it lives; it does not confine what the program does.
POSIX only: the program and what it starts are cleaned up as a process group.
"""

import atexit
import json
import os
import queue
import re
import select
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass

from . import mcpbroker

ENV_ALLOWED = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
# A name that reads as a model's or a cloud's credential is never passed on request.
_CREDENTIAL = re.compile(r"^(?:ANTHROPIC|OPENAI|CLAUDE|GEMINI|GOOGLE|AWS|AZURE|GITHUB|GH|HF)_|^HUGGING"
                         r"|API_?KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.IGNORECASE)
_PLAIN_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}\Z")
MAX_ARGS = 64
MAX_ARG_BYTES = 4096
LIST_CHANGED = "notifications/tools/list_changed"
GRACE = 2.0  # seconds the process group is given at each step of being stopped
LABEL = "stdio:"  # how the request log names the program: never its path or arguments


class CommandError(ValueError):
    """The command as given cannot be started. A usage error: nothing was run."""


@dataclass(frozen=True)
class Command:
    argv: tuple  # the absolute path of the executable, then the operator's arguments
    env: dict  # exactly what the program's environment will be
    passed: tuple = ()  # the names the operator asked to pass, sorted
    supported: bool = True


def command(executable, args=(), env_names=(), environ=None, platform=None) -> Command:
    """Check the operator's command and build what will be started. Raises
    CommandError; starts nothing."""
    environ = os.environ if environ is None else environ
    if (os.name if platform is None else platform) != "posix":
        raise CommandError("--mcp-command is supported on POSIX systems only")
    if not isinstance(executable, str) or not executable or "\x00" in executable:
        raise CommandError("--mcp-command needs the name or the absolute path of a program")
    if os.path.isabs(executable):
        path = executable
    elif os.sep in executable or (os.altsep and os.altsep in executable):
        raise CommandError("--mcp-command takes a program's name or its absolute path, not a relative path")
    else:
        found = shutil.which(executable, path=environ.get("PATH", os.defpath))
        if found is None:
            raise CommandError("the program named by --mcp-command was not found on PATH")
        path = os.path.abspath(found)  # a PATH with an empty or relative entry answers with a relative path
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        raise CommandError("the program named by --mcp-command is not an executable file")
    args = tuple(args)
    if len(args) > MAX_ARGS or not all(isinstance(arg, str) and "\x00" not in arg and len(arg.encode("utf-8", "replace")) <= MAX_ARG_BYTES
                                       for arg in args):
        raise CommandError(f"--mcp-arg: at most {MAX_ARGS} arguments of at most {MAX_ARG_BYTES} bytes each")
    env = {name: environ[name] for name in ENV_ALLOWED if name in environ}
    for name in env_names:
        if _CREDENTIAL.search(name):
            raise CommandError("--mcp-env: a variable whose name reads as a model or cloud credential is not passed")
        if name not in environ:
            raise CommandError("--mcp-env takes the name of an environment variable that is set, not a value")
        env[name] = environ[name]
    return Command((path, *args), env, tuple(sorted(set(env_names))))


@dataclass
class Hop:
    """What one message came to. The same outcomes as `fetcher.McpHop`, of which
    stdio uses: answered, accepted, ended, stream-ended, too-large, budget,
    deadline, closed, error."""

    outcome: str
    status: int = None
    body: bytes = None
    session: str = None
    detail: str = ""
    seq: int = None
    address: str = None
    size: int = 0
    headers: dict = None
    trailing: tuple = ()
    trailing_cut: bool = False
    sent: bool = False


class StdioChannel:
    """The one way to the program. It sends only what the fetcher's gate lets
    through: the listed methods, a response to the program's request, and the
    one call the grant has just issued a ticket for."""

    def __init__(self, fetcher, command, *, monotonic=time.monotonic, grace=GRACE):
        self._fetcher = fetcher
        self._command = command
        self._monotonic = monotonic
        self._grace = grace
        self._limits = fetcher.mcp_limits
        self._lock = threading.Lock()  # orders a list change the reader sees against a ticket and its redemption
        self._stopping = threading.Lock()
        self._proc = None
        self._pgid = None
        self._started = None
        self._queue = queue.Queue()
        self._latch = None  # why nothing more may be written, once set
        self._teardown = None
        self.written = 0  # messages written whole
        self.received = 0  # frames the reader took in
        self.stderr_bytes = 0
        self.spawned = 0

    # -- the grant -----------------------------------------------------------

    def listed(self, tools) -> None:
        if self._fetcher._mcp_grant is not None:
            with self._lock:
                self._fetcher._mcp_grant.listed(tools)

    def lapse(self, reason) -> None:
        if self._fetcher._mcp_grant is not None:
            with self._lock:
                self._fetcher._mcp_grant.lapse(reason)

    def capability(self, capability):
        return None if self._fetcher._mcp_grant is None else self._fetcher._mcp_grant.capability(capability)

    def authorise(self, capability, inputs) -> dict:
        if self._fetcher._mcp_grant is None:
            raise mcpbroker.Denied("no-profile")
        with self._lock:  # a list change is published before the ticket or after it, never during
            return self._fetcher._mcp_grant.authorise(capability, inputs)

    # -- messages ------------------------------------------------------------

    @property
    def closed(self):
        return self._latch

    def post(self, message, *, protocol_version=None, session=None, sink=None) -> Hop:
        """Write one JSON-RPC message as a line. For a request, lines the program
        writes are given to `sink(data, hop)` until it reports the answer."""
        with self._lock:
            # Under the lock: a list change the reader has published has already taken the ticket.
            purpose, body = self._fetcher._mcp_gate("POST", message)
        log = self._fetcher.log

        def blocked(outcome, detail):
            seq = log.record(purpose=purpose, method="STDIO", url=LABEL, origin=None, sent=False, outcome=outcome, detail=detail)
            return Hop(outcome, detail=detail, seq=seq)

        if self._latch is not None:
            self.stop()  # latched by the reader between calls: the program is not left running
            return blocked("closed", self._latch)
        if self._proc is None:
            failure = self._start()
            if failure is not None:
                return blocked("error", failure)
        now = self._monotonic()
        session_deadline = self._started + self._limits.session_seconds
        if now >= session_deadline:
            return blocked("budget", "session-deadline")
        if self.written >= self._limits.max_requests:
            return blocked("budget", "request-budget")
        deadline = min(now + self._fetcher.limits.hop_timeout, session_deadline)
        hop = Hop("error")
        began = self._monotonic()
        self._write(body + b"\n", min(now + self._fetcher.limits.io_timeout, deadline), hop)
        if hop.sent:
            self.written += 1
            if purpose == "mcp:tools/call":
                self._fetcher._mcp_grant.sent(message["params"]["name"])  # written, whatever comes back
            if "method" in message and "id" in message:
                self._read(sink, deadline, hop)
            else:
                hop.outcome = "accepted"
        if hop.outcome not in ("answered", "accepted"):
            # Nothing is retried and nothing more is written: the program is stopped.
            self._close(hop.detail or hop.outcome)
        hop.seq = log.record(purpose=purpose, method="STDIO", url=LABEL, origin=None, sent=hop.sent, outcome=hop.outcome,
                             size=hop.size, elapsed_ms=int((self._monotonic() - began) * 1000), detail=hop.detail)
        return hop

    def end(self, session=None, protocol_version=None) -> Hop:
        """There is no session to end over stdio: the program is stopped."""
        return Hop("ended", detail=self.stop() or "")

    def _write(self, frame, deadline, hop) -> None:
        """Write a whole frame or close: a frame cut short is never completed."""
        descriptor, done = self._proc.stdin.fileno(), 0
        while done < len(frame):
            if self._latch is not None:
                hop.outcome, hop.detail = "closed", self._latch
                return
            left = deadline - self._monotonic()
            if left <= 0:
                hop.outcome, hop.detail = "deadline", "write-deadline"  # the program holds its input and does not read
                return
            try:
                if not select.select([], [descriptor], [], min(left, 0.2))[1]:
                    continue
                done += os.write(descriptor, frame[done:])
            except BlockingIOError:
                continue
            except (OSError, ValueError):
                hop.outcome, hop.detail = "closed", "program-gone"
                return
        hop.sent = True

    def _read(self, sink, deadline, hop) -> None:
        while True:
            left = deadline - self._monotonic()
            try:
                kind, data = self._queue.get(timeout=max(0.0, left)) if left > 0 else self._queue.get_nowait()
            except queue.Empty:
                hop.outcome, hop.detail = "deadline", "read-deadline"
                return
            if kind == "end":
                self._queue.put((kind, data))  # stays the last thing there is to read
                hop.outcome, hop.detail = _ENDS[data], data
                return
            hop.size += len(data)
            if sink is None:
                hop.body, hop.outcome = data, "answered"
                return
            done = sink(data, hop)
            if self._latch is not None and self._teardown is not None:
                hop.outcome, hop.detail = "closed", self._latch  # a nested reply closed the channel
                return
            if done is True:
                hop.outcome = "answered"
                return
            if done is not False:
                hop.outcome, hop.detail = "budget", "client-stopped"
                return

    # -- the program ---------------------------------------------------------

    def _start(self):
        """Start the program, once. Returns a fixed word on failure."""
        self.spawned += 1
        try:
            self._proc = subprocess.Popen(self._command.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, env=dict(self._command.env), shell=False, close_fds=True,
                                          start_new_session=True, bufsize=0)
        except (OSError, ValueError):
            self._latch = "not-started"
            return "not-started"
        self._pgid = self._proc.pid  # its own session: the group's id is the leader's pid, whatever becomes of the leader
        self._started = self._monotonic()
        atexit.register(self.stop)
        os.set_blocking(self._proc.stdin.fileno(), False)
        threading.Thread(target=self._reader, args=(self._proc.stdout.fileno(),), daemon=True).start()
        threading.Thread(target=self._discard, args=(self._proc.stderr.fileno(),), daemon=True).start()
        return None

    def _finish(self, reason) -> None:
        """The reader's last word. Latched first, so no write follows it whatever is still queued."""
        if self._latch is None:
            self._latch = reason
        self._queue.put(("end", reason))

    def _reader(self, descriptor) -> None:
        cap, buffer = self._limits.max_message_bytes, b""
        while True:
            try:
                chunk = os.read(descriptor, 65536)
            except OSError:
                chunk = b""
            if not chunk:
                return self._finish("program-ended")
            buffer += chunk
            while True:
                line, newline, rest = buffer.partition(b"\n")
                if not newline:
                    if len(buffer) > cap:
                        return self._finish("message-too-large")  # before any of it is parsed
                    break
                buffer = rest
                line = line.strip()
                if not line:
                    continue
                if len(line) > cap:
                    return self._finish("message-too-large")
                # Charged as it is taken in, between calls as much as during one.
                self.received += 1
                if self.received > self._limits.max_messages:
                    return self._finish("message-budget")
                self._notice(line)
                self._queue.put(("line", line))

    def _notice(self, line) -> None:
        """Looked at for one thing: a notice that the tool list changed ends the
        approval at once, before the main thread can redeem a ticket."""
        if b"list_changed" not in line or self._fetcher._mcp_grant is None:
            return
        try:
            document = json.loads(line)
        except (ValueError, RecursionError):
            return
        if isinstance(document, dict) and document.get("method") == LIST_CHANGED and "id" not in document:
            with self._lock:
                self._fetcher._mcp_grant.lapse("list-changed")

    def _discard(self, descriptor) -> None:
        """Standard error is the program's own logging: drained so the program cannot block on it, and dropped."""
        while True:
            try:
                chunk = os.read(descriptor, 65536)
            except OSError:
                return
            if not chunk:
                return
            self.stderr_bytes += len(chunk)

    def _close(self, reason) -> None:
        if self._latch is None:
            self._latch = reason
        self.stop()

    def _group_gone(self, seconds) -> bool:
        """Whether every process of the program's group has gone, waiting up to `seconds`."""
        until = self._monotonic() + seconds
        while True:
            self._proc.poll()  # reaps the leader: a zombie still counts as a member
            try:
                os.killpg(self._pgid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                # Nothing left that this user may signal: macOS answers so for a group of zombies awaiting their reaper.
                if self._proc.returncode is not None:
                    return True
            if self._monotonic() >= until:
                return False
            time.sleep(0.02)

    def stop(self):
        """Stop the program and what it started in its group. Idempotent. The
        outcome: exited, terminated, killed; None when nothing was started."""
        with self._stopping:
            if self._proc is None or self._teardown is not None:
                return self._teardown
            if self._latch is None:
                self._latch = "stopped"
            try:
                self._proc.stdin.close()
            except OSError:
                pass
            outcome = "exited"
            if not self._group_gone(self._grace):
                outcome = "terminated"
                self._signal(signal.SIGTERM)
                if not self._group_gone(self._grace):
                    outcome = "killed"
                    self._signal(signal.SIGKILL)
                    self._group_gone(self._grace)
            try:
                self._proc.wait(timeout=self._grace)
            except subprocess.TimeoutExpired:
                pass
            self._teardown = outcome
            atexit.unregister(self.stop)
            return outcome

    def _signal(self, number) -> None:
        try:
            os.killpg(self._pgid, number)
        except (ProcessLookupError, PermissionError):
            pass

    def alive(self) -> bool:
        """Whether anything of the program's group is still running."""
        return self._proc is not None and not self._group_gone(0)


# The reader's last word -> the outcome of the read it ended.
_ENDS = {"program-ended": "stream-ended", "message-too-large": "too-large", "message-budget": "budget"}
