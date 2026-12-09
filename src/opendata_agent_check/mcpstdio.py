"""MCP over the standard input and output of a program the operator names.

The program is local code run with the operator's permissions. This module
confines what is sent to it (the same gate and grant as over HTTP), how much is
read from it, and how long it lives; it does not confine what the program does.
POSIX only: the program and what it starts are cleaned up as a process group.
"""

import atexit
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
from .mcpclient import _envelope

ENV_ALLOWED = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
# A name that reads as a model's or a cloud's credential is never passed on request.
_CREDENTIAL = re.compile(r"^(?:ANTHROPIC|OPENAI|CLAUDE|GEMINI|GOOGLE|AWS|AZURE|GITHUB|GH|HF)_|^HUGGING"
                         r"|API_?KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.IGNORECASE)
_PLAIN_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,64}\Z")
MAX_ARGS = 64
MAX_ARG_BYTES = 4096
LIST_CHANGED = "notifications/tools/list_changed"
GRACE = 2.0  # seconds the process group is given at each step of being stopped
PROBE_WAIT = 5.0  # seconds a program is given to answer the generation probe before it is taken as the older kind
LABEL = "stdio:"  # how the request log names the program: never its path or arguments


class Terminated(BaseException):
    """This process was asked to terminate while a program it started was running."""


class CommandError(ValueError):
    """The command as given cannot be started. A usage error: nothing was run."""


@dataclass(frozen=True)
class Command:
    argv: tuple  # the absolute path of the executable, then the operator's arguments
    env: dict  # exactly what the program's environment will be
    passed: tuple = ()  # the names the operator asked to pass, sorted
    cwd: str = None  # where it is started: the operator's directory when the command was checked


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
    return Command((path, *args), env, tuple(sorted(set(env_names))), os.getcwd())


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
    framing: str = "stdio"  # how an answer came, for the client's record


class StdioChannel:
    """The one way to the program. It sends only what the fetcher's gate lets
    through: the listed methods, a response to the program's request, and the
    one call the grant has just issued a ticket for."""

    def __init__(self, fetcher, command, *, monotonic=time.monotonic, grace=GRACE):
        self._fetcher = fetcher
        self.generation = fetcher.mcp_generation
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
        self._done = threading.Event()  # set when the program has been stopped: the readers end
        self._threads = []
        self._restore = None
        self._busy = False  # the program is being started or stopped: a termination waits
        self._terminate_after = False
        self._send = threading.Lock()  # orders the reader's last word and its count against each write
        self.written = 0  # messages written whole
        self.received = 0  # frames the reader took in
        self.stderr_bytes = 0
        self.queued_bytes = 0  # framed and not yet read by the client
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

    def post(self, message, *, protocol_version=None, session=None, sink=None, probe=False) -> Hop:
        """Write one JSON-RPC message as a line. For a request, lines the program
        writes are given to `sink(data, hop)` until it reports the answer. `probe`:
        the one request whose going unanswered is an answer (a program of the older
        generation may ignore it); its wait is short, ends as `unanswered`, and does
        not stop the program."""
        log = self._fetcher.log
        hop, began = Hop("error"), self._monotonic()
        # One lock from the gate to the end of the write: a list change the reader has seen either took the
        # ticket before this, or is published after the call is on its way. Never between.
        with self._lock:
            purpose, body = self._fetcher._mcp_gate("POST", message)

            def blocked(outcome, detail):
                seq = log.record(purpose=purpose, method="STDIO", url=LABEL, origin=None, sent=False, outcome=outcome, detail=detail)
                return Hop(outcome, detail=detail, seq=seq)

            if self._latch is not None:
                held = blocked("closed", self._latch)
            elif self._proc is None and self._start() is not None:
                held = blocked("error", "not-started")
            else:
                now = self._monotonic()
                session_deadline = self._started + self._limits.session_seconds
                run_end = self._fetcher.mcp_until
                deadline = min(now + self._fetcher.limits.hop_timeout, session_deadline, *([run_end] if run_end is not None else []))
                if run_end is not None and now >= run_end:
                    held = blocked("budget", "run-deadline")  # nothing is written to the program past the run's end
                elif now >= session_deadline:
                    held = blocked("budget", "session-deadline")
                elif self.written >= self._limits.max_requests:
                    held = blocked("budget", "request-budget")
                else:
                    held = None
                    self._write(body + b"\n", min(now + self._fetcher.limits.io_timeout, deadline), hop)
        if held is not None:
            if self._latch is not None:
                self.stop()  # latched by the reader between calls: the program is not left running
            return held
        if hop.sent:
            self.written += 1
            if purpose == "mcp:tools/call":
                self._fetcher._mcp_grant.sent(message["params"]["name"])  # written, whatever comes back
            if "method" in message and "id" in message:
                # One absolute cutoff for a probe, never past the exchange's own deadline; frames that are not
                # its answer do not extend it.
                cutoff = min(self._monotonic() + min(self._fetcher.limits.io_timeout, PROBE_WAIT), deadline) if probe else None
                self._read(sink, deadline, hop, cutoff)
            else:
                hop.outcome = "accepted"
        if hop.outcome not in ("answered", "accepted", "unanswered"):
            ended = self._monotonic()
            if hop.outcome == "deadline":
                hop.detail = ("run-deadline" if self._fetcher.mcp_until is not None and ended >= self._fetcher.mcp_until else
                              "session-deadline" if ended >= self._started + self._limits.session_seconds else hop.detail)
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
            left = deadline - self._monotonic()
            if left <= 0:
                hop.outcome, hop.detail = "deadline", "write-deadline"  # the program holds its input and does not read
                return
            try:
                if not select.select([], [descriptor], [], min(left, 0.2))[1] and self._latch is None:
                    continue
                # The reader publishes its last word and its count under this lock: either it did so before
                # these bytes, and they are not written, or it does so after them.
                with self._send:
                    if self._latch is not None:
                        hop.outcome, hop.detail = "closed", self._latch
                        return
                    if self.received >= self._limits.max_messages:
                        # The last frame the budget allows was the last answer: nothing is written after it.
                        hop.outcome, hop.detail = "budget", "message-budget"
                        return
                    if self._monotonic() >= deadline:
                        # The pipe became writable as the time ran out: looked at again here, where the write is.
                        hop.outcome, hop.detail = "deadline", "write-deadline"
                        return
                    done += os.write(descriptor, frame[done:])
            except BlockingIOError:
                continue
            except (OSError, ValueError):
                hop.outcome, hop.detail = "closed", "program-gone"
                return
        hop.sent = True

    def _read(self, sink, deadline, hop, cutoff=None) -> None:
        idle = self._fetcher.limits.io_timeout
        while True:
            left = deadline - self._monotonic()
            soft = None if cutoff is None else cutoff - self._monotonic()
            try:
                if left <= 0 or (soft is not None and soft <= 0):
                    raise queue.Empty  # past the deadline nothing is taken, queued or not
                # Two limits: how long the program may stay silent, and when the whole exchange must be over.
                kind, data = self._queue.get(timeout=min(left, idle) if soft is None else min(left, soft))
            except queue.Empty:
                if soft is not None and left > 0 and cutoff < deadline:
                    hop.outcome, hop.detail = "unanswered", "probe-unanswered"  # the probe's own wait, and only that
                else:
                    hop.outcome, hop.detail = "deadline", "read-deadline"
                return
            if kind == "end":
                self._queue.put((kind, data))  # stays the last thing there is to read
                hop.outcome, hop.detail = _ENDS[data], data
                return
            with self._send:
                self.queued_bytes -= len(data)
            hop.size += len(data)
            if hop.size > self._limits.max_stream_bytes:
                hop.outcome, hop.detail = "too-large", "stream-too-large"  # one exchange, however its frames divide it
                return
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
        self._busy = True  # a termination that arrives now is honoured once the program can be stopped
        interrupts, usual = [], None
        if threading.current_thread() is threading.main_thread():
            # An interrupt (Ctrl-C) is held back as well, for as long as the program exists and is not yet owned.
            usual = signal.getsignal(signal.SIGINT)
            if usual is not None:
                signal.signal(signal.SIGINT, lambda number, frame: interrupts.append(number))
        try:
            self._on_terminate()
            try:
                self._proc = subprocess.Popen(self._command.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, env=dict(self._command.env), shell=False, close_fds=True,
                                              cwd=self._command.cwd,
                                              start_new_session=True, bufsize=0)
            except (OSError, ValueError):
                self._latch = "not-started"
                self._unhandle()
                return "not-started"
            self._pgid = self._proc.pid  # its own session: the group's id is the leader's pid, whatever becomes of the leader
            self._started = self._monotonic()
            atexit.register(self.stop)
            os.set_blocking(self._proc.stdin.fileno(), False)
            self._threads = [threading.Thread(target=self._reader, args=(self._proc.stdout.fileno(),), daemon=True),
                             threading.Thread(target=self._discard, args=(self._proc.stderr.fileno(),), daemon=True)]
            for thread in self._threads:
                thread.start()
        finally:
            self._busy = False
            if usual is not None:
                signal.signal(signal.SIGINT, usual)
        if interrupts:
            raise KeyboardInterrupt
        if self._terminate_after:
            raise Terminated()
        return None

    def _unhandle(self) -> None:
        if (self._restore is not None and threading.current_thread() is threading.main_thread()
                and signal.getsignal(signal.SIGTERM) is self._restore):
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

    def _on_terminate(self) -> None:
        """While the program runs, a SIGTERM to this process (a cancelled job) must not leave the program
        behind: the default action runs neither `finally` nor `atexit`. The handler notes the signal and,
        unless the program is just being started or stopped, raises into the main thread, so the callers'
        cleanup runs; `stop` then ends this process as terminated. It never stops the program itself: it
        may have interrupted the very code that is doing so. Main thread only, and only where no handler
        was set already."""
        if threading.current_thread() is not threading.main_thread() or signal.getsignal(signal.SIGTERM) is not signal.SIG_DFL:
            return

        def terminated(number, frame):
            self._terminate_after = True
            if not self._busy:
                raise Terminated()

        signal.signal(signal.SIGTERM, terminated)
        self._restore = terminated

    def _chunk(self, descriptor):
        """The next bytes from one of the program's pipes: empty at its end, None once this channel has stopped."""
        while not self._done.is_set():
            try:
                if not select.select([descriptor], [], [], 0.1)[0]:
                    continue
                return os.read(descriptor, 65536)
            except (OSError, ValueError):
                return b""
        return None

    def _finish(self, reason) -> None:
        """The reader's last word. Latched first, so no write follows it whatever is still queued."""
        with self._send:
            if self._latch is None:
                self._latch = reason
        self._queue.put(("end", reason))

    def _reader(self, descriptor) -> None:
        cap, buffer = self._limits.max_message_bytes, b""
        while True:
            chunk = self._chunk(descriptor)
            if chunk is None:
                return None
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
                # Measured as it came, padding and all, wherever the reads happened to divide it.
                if len(line) > cap:
                    return self._finish("message-too-large")
                line = line.strip()
                if not line:
                    continue
                # Charged as it is taken in, between calls as much as during one.
                with self._send:
                    self.received += 1
                    self.queued_bytes += len(line)
                if self.received > self._limits.max_messages:
                    return self._finish("message-budget")
                if self.queued_bytes > self._limits.max_stream_bytes:
                    # Frames that are each allowed, piling up unread: no more is held than one response may be.
                    return self._finish("stream-too-large")
                self._notice(line)
                self._queue.put(("line", line))

    def _notice(self, line) -> None:
        """Looked at for one thing: a notice that the tool list changed ends the
        approval at once, before the main thread can redeem a ticket."""
        if self._fetcher._mcp_grant is None:
            return
        # Decoded as the client will decode it: the same message cannot be a notice to one and not to the other.
        document = _envelope(line)
        if document is not None and document.get("method") == LIST_CHANGED and "id" not in document:
            with self._lock:
                self._fetcher._mcp_grant.lapse("list-changed")

    def _discard(self, descriptor) -> None:
        """Standard error is the program's own logging: drained so the program cannot block on it, and dropped."""
        while True:
            chunk = self._chunk(descriptor)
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
        self._busy = True  # before the lock: a termination that arrives from here on waits for the end of this
        try:
            with self._stopping:
                outcome = self._stop()
        finally:
            finished = self._proc is None or self._teardown is not None
            if finished:
                self._unhandle()
            self._busy = False
        if finished and self._terminate_after and self._restore is not None:
            # A termination was asked for while the program ran: now that it is gone, this process ends as terminated.
            self._restore = None
            os.kill(os.getpid(), signal.SIGTERM)
        return outcome

    def _stop(self):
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
        # The readers are told to end and the pipes are closed from this side, whoever else still holds them.
        self._done.set()
        for thread in self._threads:
            thread.join(timeout=1.0)
        for pipe in (self._proc.stdout, self._proc.stderr):
            try:
                pipe.close()
            except OSError:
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
_ENDS = {"program-ended": "stream-ended", "message-too-large": "too-large", "message-budget": "budget",
         "stream-too-large": "too-large"}
