"""One task run: which questions are asked, which conditions can run, the order of the trials, and what
ends a condition or the run. Nothing here reaches a portal, a server or a model by a way of its own."""

from dataclasses import dataclass, field

from ..checks import access
from ..mcpclient import McpClient
from . import fetchtool, questions as q
from .budget import Budget
from .fetchtool import FetchTools
from .judge import Judge
from .mcptool import McpTools
from .solver import Limits, Tools, solve

CONDITIONS = ("alone", "fetch", "fetch-guided", "mcp")
PORTAL_CONDITIONS = ("fetch", "fetch-guided", "mcp")
_PORTAL = {"portal-budget": "portal-budget"}  # the fetcher's word -> the reason; any other word: "portal-refused"
_MCP_STOPPED = {"time": "time", "requests": "mcp-requests", "lost": "mcp"}


@dataclass(frozen=True)
class Options:
    conditions: tuple = CONDITIONS
    attempts: int = 1
    guidance: str = "adapter"  # or "portal"
    trial: Limits = Limits()
    max_tokens: int = 2_000_000  # the run's allowance, in and out together
    max_seconds: float = 3600.0


@dataclass(frozen=True)
class Admitted:
    question: str
    template: str
    status: str  # asked, stale, ungradable
    reason: str = None
    fingerprint: str = None  # of the answer as it is now, where it could be established


@dataclass(frozen=True)
class Skipped:
    """A trial that was scheduled and not run, with the first cause that ruled it out."""

    question: str
    condition: str
    attempt: int
    reason: str


@dataclass
class TaskResult:
    questions: list = field(default_factory=list)
    conditions: dict = field(default_factory=dict)  # name -> {"available", "reason", "closed"}
    trials: list = field(default_factory=list)  # in the order they ran
    skipped: list = field(default_factory=list)
    ended: str = None  # why the run stopped before its last scheduled trial, if it did
    guidance: str = None  # "adapter" or "portal", where fetch-guided ran
    bounds: dict = field(default_factory=dict)
    used: dict = field(default_factory=dict)


def order(questions, conditions, attempts) -> list:
    """(attempt, question index, condition) for every trial, interleaved: each question's conditions in turn,
    starting one further round for each question and each attempt."""
    scheduled, count = [], len(conditions)
    for attempt in range(1, attempts + 1):
        for index in range(questions):
            scheduled += [(attempt, index, conditions[(attempt + index + step) % count]) for step in range(count)]
    return scheduled


_PREPARATION = {"budget": "portal-budget", "refused": "portal-refused", "time": "time"}
MAX_TRIALS = 2000  # scheduled in one run: what a results file holds, and `compare` reads, is bounded by it


class TaskRun:
    def __init__(self, run, model, questions, options=None, judge=None, until=None, stopped=None, trace=None):
        questions, options = list(questions), options or Options()
        self.trace = trace  # a `tasks.trace.Trace` where the run was asked to keep one (--trace)
        scheduled = len(questions) * len(options.conditions) * options.attempts
        if scheduled > MAX_TRIALS:
            raise ValueError(f"a task run schedules at most {MAX_TRIALS} trials")  # before anything is asked of anyone
        self.run, self.fetcher, self.adapter, self.model = run, run.fetcher, run.adapter, model
        self.judge = Judge(judge) if judge is not None else None  # a model, asked only for answers no rule can score
        self.questions, self.options = questions, options
        clock = self.fetcher._monotonic  # one clock for the run and for every request it bounds
        # The run's time starts here: admission, setup and trials are inside it. Every request to the portal from
        # here on, admission's own included, ends by it.
        self.until = clock() + self.options.max_seconds if until is None else until  # or the end its caller already set
        self.fetcher.run_until = self.until
        self.budget = Budget(self.options.max_tokens, self.until, clock)
        self.refused = q.Refused()
        self.guidance, self._client, self._tools = None, None, {}
        # Why the run's preparation could not read the portal's platform (`budget`, `time`, `refused`), if it
        # could not: the run is recorded, and nothing is asked.
        self.stopped = stopped
        self.listed, self.teardown = None, None  # the server's tool list as read, and how its session ended
        self._mcp_before = (self.fetcher.mcp_summary() or {}).get("requests", 0)
        self._portal_before = self._portal_used()
        # What the run's preparation was refused is refused here too, under every name it is known by.
        for entry in run.sampled:
            if entry.got.outcome == "refused":
                self.refused.add(entry.handle)
            if entry.dataset is not None:
                self.refused.know(entry.handle, entry.dataset.ref.key, entry.dataset.ref.name)
        self.refused.update(run.refused)

    def _portal_used(self) -> int:
        """Every request of the portal path, to whichever origin it was allowed to go: the count the cap is on."""
        return sum(state.get("requests", 0) for state in self.fetcher.state_summary().values())

    def bounds(self) -> dict:
        """Upper bounds, known before anything is sent."""
        options = self.options
        trials = len(self.questions) * len(options.conditions) * options.attempts
        limits = self.fetcher.mcp_limits
        return {"questions": len(self.questions), "conditions": len(options.conditions), "attempts": options.attempts,
                # By the model's own retry count: a bound made from another number would not be one.
                "trials": trials, "model_requests": trials * options.trial.turns * (1 + getattr(self.model, "retries", 0))
                + (trials * (1 + getattr(self.judge.model, "retries", 0)) if self.judge is not None else 0),
                "tokens_allowance": options.max_tokens, "seconds": options.max_seconds,
                "portal_requests": max(0, self.fetcher.limits.max_requests * len(self.fetcher.allowed) - self._portal_used()),
                "mcp_requests": limits.max_requests if self.fetcher.mcp_summary() is not None else 0,
                "mcp_calls": (self.fetcher._mcp_grant._max_calls if self.fetcher._mcp_grant is not None else 0)}

    # -- admission ---------------------------------------------------------

    def _admit(self, result) -> list:
        """The questions that are asked, with their keys. The keys stay here: `solve` is handed one at a time."""
        asked = []
        # Every request it makes ends by the run's end: the fetcher holds that (`run_until`).
        source = q.Source(self.adapter) if self.adapter is not None else None
        if source is not None:
            source.refused = self.refused
            for entry in self.run.sampled:
                if entry.dataset is not None:
                    source.remember(entry.dataset.ref.key, entry.got)
        for question in self.questions:
            hand = question.template == q.HAND
            if self.stopped:
                key = q.Ungradable(self.stopped)  # nothing was read of the portal: no question of any kind is asked
            elif self.budget.expired():
                key = q.Ungradable("time")
            elif hand:
                key = question.hand
            elif source is None:
                key = q.Ungradable("no-platform")
            else:
                key = q.establish(question, source)
            if isinstance(key, q.Ungradable):
                result.questions.append(Admitted(question.id, question.template, "ungradable", key.reason))
                continue
            mark = q.fingerprint(question.id, key)
            if not hand and mark != question.fingerprint:
                result.questions.append(Admitted(question.id, question.template, "stale", None, mark))
                continue
            result.questions.append(Admitted(question.id, question.template, "asked", None, mark))
            asked.append((question, key))
        if self.adapter is not None:
            # What robots.txt did to this run's own API requests: from here no server is asked to go there for it.
            self.fetcher.portal_api_disallowed = self.fetcher.portal_api_disallowed or access.api_disallowed(self.run)
        return asked

    def _portal_word(self, api=False):
        """Why no path of the portal may be asked for now, as a reason; with `api`, also why its API may not."""
        word = self.fetcher.portal_stop(False)
        if word is not None:
            return _PORTAL.get(word, "portal-refused")
        return "robots-disallowed" if api and self.fetcher.portal_api_disallowed else None

    # -- setup and availability --------------------------------------------

    def _setup(self) -> None:
        wanted, fetcher, redactor = self.options.conditions, self.fetcher, self.fetcher.redactor
        if self.adapter is not None and ("fetch" in wanted or "fetch-guided" in wanted):
            self._tools["fetch"] = self._tools["fetch-guided"] = FetchTools(fetcher, self.adapter, redactor, self.refused)
        # Asked for whatever the portal's state: where it is stopped or spent the fetcher sends nothing.
        if "fetch-guided" in wanted and self.adapter is not None and not self.budget.expired():
            self.guidance = fetchtool.guidance(self.adapter, self.options.guidance, redactor, self.until)
        if ("mcp" in wanted and fetcher.mcp_summary() is not None and fetcher.mcp_grant_summary() is not None
                and self.adapter is not None and self._portal_word(api=True) is None and not self.budget.expired()):
            fetcher.mcp_until = self.until  # before the session is opened: nothing is written to the server past it
            channel = fetcher.mcp_channel()
            self._client = McpClient(channel, redactor)
            self._client.initialize()
            if self._client.ready:
                self.listed = self._client.list_tools()
            self._tools["mcp"] = McpTools(self._client, channel, fetcher, redactor, self.refused)
            if self.trace is not None:
                # The ids this server gave are known to its client alone: a server, or a portal, can repeat one.
                self.trace.also(self._client.without_sessions)

    def _unavailable(self, condition):
        """Why a condition cannot run, from the shared state as it is once all setup is done; or None."""
        if condition == "alone":
            return None
        fetcher = self.fetcher
        if condition == "mcp" and fetcher.mcp_summary() is None:
            return "no-mcp"
        if condition == "mcp" and fetcher.mcp_grant_summary() is None:
            return "no-profile"
        if self.adapter is None:
            return "no-platform"
        word = self._portal_word(api=condition == "mcp")
        if word is not None:
            return word
        if condition == "fetch-guided" and self.guidance is None:
            return "no-guidance"
        if condition == "mcp":
            if self._client is not None and not self._client.ready and self._client.stopped in ("requests", "time"):
                # This client's own cap, or the run's own time, ended the setup: the server refused nothing.
                return "mcp-budget" if self._client.stopped == "requests" else "time"
            if self._client is None or not self._client.ready:
                return "mcp-refused"
            if not self._tools["mcp"].definitions():
                return "no-capability"  # by the table that would be shown, whatever was approved
            if self._tools["mcp"].never_callable():
                return "portal-under-path"  # known now: no trial is spent to have every call refused
            if self.fetcher.mcp_room() is not None:
                return "mcp-budget"  # opening the session took what there was: no call could be made
        return None

    # -- trials ------------------------------------------------------------

    def go(self) -> TaskResult:
        result = TaskResult(bounds=self.bounds())
        try:
            return self._go(result)
        finally:
            # A session opened for this run is closed, and a program started for it stopped, whatever happened.
            if self._client is not None:
                self.teardown = self._client.close()
            stopped = self.fetcher.mcp_stop()
            if self.fetcher.mcp_command_identity() is not None:
                self.teardown = stopped  # a program's end is how its session ended
            self._used(result)

    def _go(self, result) -> TaskResult:
        asked = self._admit(result)
        portal = self._portal_word() if self.adapter is not None else None
        result.ended = (_PREPARATION[self.stopped] if self.stopped else
                        "no-question" if not asked else "time" if self.budget.expired() else
                        portal if portal in ("portal-budget", "portal-refused") else None)
        if result.ended is not None:
            return result  # no trial, and no setup either: nothing is asked for that could not be used
        self._setup()
        for condition in self.options.conditions:
            reason = self._unavailable(condition)
            result.conditions[condition] = {"available": reason is None, "reason": reason, "closed": None}
        available = tuple(c for c in self.options.conditions if result.conditions[c]["available"])
        if "fetch-guided" in available:
            result.guidance = self.guidance.kind
        closed = {}

        def close(conditions, reason):
            for condition in conditions:
                if condition in available and condition not in closed:
                    closed[condition] = reason  # the first cause is the one kept
                    result.conditions[condition]["closed"] = reason

        for attempt, index, condition in order(len(asked), available, self.options.attempts):
            question, key = asked[index]
            # The shared state is looked at before each trial: a trial can change it without saying so.
            if result.ended is None and self.budget.expired():
                result.ended = "time"
            if result.ended is None and condition != "alone":
                word = self._portal_word()
                if word is not None:
                    close(PORTAL_CONDITIONS, word)
            if result.ended is None and condition == "mcp" and condition not in closed:
                if self.fetcher.portal_api_disallowed:
                    close(("mcp",), "robots-disallowed")
                elif not self._client.ready:
                    close(("mcp",), _MCP_STOPPED[self._client.stopped or "lost"])
                elif not self._tools["mcp"].usable():
                    close(("mcp",), "mcp")  # the approval lapsed: no model is asked to use tools that would be refused
                elif self.fetcher.mcp_room() is not None:
                    close(("mcp",), self.fetcher.mcp_room())  # no call is left: not found out by asking the model
            if result.ended is not None or condition in closed:
                result.skipped.append(Skipped(question.id, condition, attempt, closed.get(condition) or result.ended))
                continue
            self.fetcher.log.mark(condition, len(result.trials) + 1)
            guidance = self.guidance if condition == "fetch-guided" else None
            if self.trace is not None:
                # The question's place in the file, not among those admitted: a stale one before it still counts.
                place = next(number for number, of in enumerate(self.questions, 1) if of is question)
                self.trace.asked(len(result.trials) + 1, place, condition, attempt, question.asked(), guidance)
            try:
                trial = solve(self.model, question, key, condition, self._tools.get(condition) or Tools(), self.budget,
                              self.options.trial, self.fetcher.redactor, attempt=attempt,
                              guidance=guidance, judge=self.judge, trace=self.trace)
            finally:
                self.fetcher.log.mark()
            result.trials.append(trial)
            outcome, reason = trial.outcome, trial.reason
            if (outcome, reason) == ("limit", "tool-time"):
                # A tool could not make its request before the run's end. Where the run's time is itself up, that
                # is the end. Where it is not (a portal's pace, a server's, longer than what is left), what asks
                # that way is closed and the rest goes on: the portal's pace is both fetch conditions', a server's
                # is its own.
                trial.reason = "time"
                if self.budget.expired():
                    result.ended = "time"
                else:
                    close(("mcp",) if condition == "mcp" else ("fetch", "fetch-guided"), "time")
            elif outcome == "limit" and reason in ("tokens", "time", "model-requests"):
                result.ended = reason  # the model's side: its allowance, its cap, or no request left before the end
            elif trial.run_stop is not None:
                result.ended = trial.run_stop  # a judge's request met what ends the run for every request
            elif trial.terminal:
                result.ended = "model-closed"  # the path to the provider is closed for good
            elif outcome in ("limit", "refused") and reason in ("mcp-calls", "mcp-requests", "mcp"):
                close(("mcp",), reason)
            if self.trace is not None:
                self.trace.end(trial)  # after the reason was settled above: what results.json will say
            # A trial that the portal stopped, or that met robots.txt at the API, changed the shared state: the
            # look before the next trial that would ask the portal closes what it must, with the same words.
        return result

    def _used(self, result) -> None:
        model = self.fetcher.model_summary()
        mcp, grant = self.fetcher.mcp_summary(), self.fetcher.mcp_grant_summary()
        result.used = {
            "tokens_recorded": self.budget.used,  # can pass the allowance by one request's excess
            "model_requests_written": sum(trial.requests + trial.judge_requests for trial in result.trials),
            # Every request the path charged to its cap, written or not. A scripted model has no path.
            "model_requests_charged": model["requests"] if model is not None else None,
            "portal_requests": self._portal_used() - self._portal_before,
            "mcp_requests": (mcp["requests"] - self._mcp_before) if mcp is not None else 0,
            "mcp_calls": grant["calls"] if grant is not None else 0,
        }
