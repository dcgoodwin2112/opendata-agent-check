"""Stage 6 of the task test: admission, which conditions can run, the order of trials, what ends things."""

import copy
import json
import unittest

from opendata_agent_check.fetcher import Limits, McpLimits
from opendata_agent_check.mcpbroker import Profile, shipped
from opendata_agent_check.results import Results
from opendata_agent_check.run import Options as RunOptions, Run
from opendata_agent_check.tasks import questions as q
from opendata_agent_check.tasks.model import Call, Model, ProviderError, Reply
from opendata_agent_check.tasks.runner import CONDITIONS, Options, Skipped, TaskRun, order
from opendata_agent_check.tasks.solver import Limits as TrialLimits

from . import fixtures
from .fixtures import _resource, _uuid
from .mcp_fake import McpFake
from .support import ROBOTS_NONE, SECOND_IP, Portal, Wiring, make_fetcher
from .task_fixtures import TASK_DATASETS, column_holders
from .test_mcp_profiles import ckan_tools, dkan_tools
from .test_mcp_walk import profile as walk_profile

BASE = "https://portal.test"
ELSEWHERE = "https://second.test/mcp"
STATIONS = _uuid(1101)
PROFILES = {"dkan": "dkan_mcp_server", "ckan": "ckan-mcp-server"}
QUERY = {"dkan": "/api/1/datastore/query/{}?limit=1", "ckan": "/api/3/action/datastore_search?resource_id={}&limit=1"}
HAND = {"template": "hand", "text": "What is the code?", "kind": "string", "answer": "blue"}


class Oracle(Model):
    """A model that knows the answers and, where it has a tool, uses it once before answering.
    `plan(condition, number)` may return a Reply or a ProviderError to use instead."""

    provider, name = "test", "oracle"

    def __init__(self, answers, platform="dkan", plan=None, usage=(100, 10), wrong=()):
        self.answers, self.platform, self.plan, self.usage, self.wrong = answers, platform, plan, usage, set(wrong)
        self.requests, self.trials, self.first = [], [], {}

    def trial(self, ask_id, condition, attempt):
        self.trials.append((ask_id, condition, attempt))
        self._turn = 0

    def complete(self, system, messages, tools, max_tokens, gate=None, until=None):
        if gate is not None and not gate.before():
            raise ProviderError("budget", 0, "gate")
        ask_id, condition, _ = self.trials[-1]
        self.requests.append(condition)
        self.first.setdefault(condition, messages[0]["text"])
        self._turn += 1
        planned = self.plan(condition, len(self.requests)) if self.plan else None
        if isinstance(planned, ProviderError):
            if gate is not None:
                gate.after(planned.attempts > 0, None)
            raise planned
        if gate is not None:
            gate.after(True, self.usage)
        if planned is not None:
            return planned
        names = [tool["name"] for tool in tools]
        if self._turn == 1 and names:
            arguments = {"url": QUERY[self.platform].format(STATIONS)} if "fetch" in names else {"resource": STATIONS, "limit": 1}
            return Reply(calls=(Call("x", "fetch" if "fetch" in names else "query_rows", arguments),), usage=self.usage, stop="tool")
        if condition == "alone" or condition in self.wrong:
            return Reply(text="NO ANSWER", usage=self.usage, stop="end")
        return Reply(text=f"ANSWER: {self.answers.get(ask_id, 'blue')}", usage=self.usage, stop="end")


class Base(unittest.TestCase):
    def start(self, platform="dkan", mcp=ELSEWHERE, doc=None, tools=None, datasets=TASK_DATASETS, routes=None, hand=False,
              per_template=1, max_requests=400, robots=None, clock=None, **switches):
        self.platform = platform
        self.portal = Portal(routes=getattr(fixtures, f"{platform}_routes")(BASE, datasets=datasets) if platform else {
            "/robots.txt": ROBOTS_NONE, "/": (200, {"Content-Type": "text/html"}, b"<html></html>")})
        self.addCleanup(self.portal.close)
        if robots is not None:
            self.portal.routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, robots)
        self.portal.routes.update(routes or {})
        kwargs = {}
        if mcp:
            served = tools if tools is not None else (dkan_tools if platform != "ckan" else ckan_tools)(datasets=datasets)
            self.fake = McpFake(tools=served, **switches)
            self.server = Portal(routes={"/mcp": self.fake.route, "/robots.txt": ROBOTS_NONE})
            self.addCleanup(self.server.close)
            if mcp.startswith(BASE):
                self.portal.routes["/mcp"] = self.fake.route
            paired = doc if doc is not None else shipped(PROFILES.get(platform, "dkan_mcp_server"))
            if paired:
                kwargs["mcp_profile"] = Profile.load(json.dumps(paired).encode() if isinstance(paired, dict) else paired)
            kwargs["mcp_endpoint"] = mcp
        self.wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: self.server.port} if mcp else {})
        self.fetcher = make_fetcher(self.portal, self.wiring, limits=Limits(hop_timeout=5, io_timeout=3, min_interval=0,
                                                                            max_requests=max_requests),
                                    **({"monotonic": clock} if clock else {}), **kwargs)
        self.run_ = Run(self.fetcher, Results(self.fetcher, target=BASE + "/"), BASE + "/", RunOptions(sample_size=9))
        self.run_.prepare()
        self.questions = []
        if self.run_.adapter is not None and not hand:
            self.questions, _ = q.generate(q.Source(self.run_.adapter), self.run_.sampled, self.fetcher.redactor, seed="s",
                                           per_template=per_template)
            # One of the template the generator no longer writes: a file may still hold it.
            self.questions += column_holders(q.Source(self.run_.adapter), self.run_.sampled, self.fetcher.redactor, "s", per_template)
        if hand:
            self.questions += self.hand_questions(hand if isinstance(hand, int) and not isinstance(hand, bool) else 1)
        self.answers = {}
        if self.run_.adapter is not None:
            source = q.Source(self.run_.adapter)
            self.answers = {question.ask_id: q.establish(question, source).canonical for question in self.questions
                            if question.template != q.HAND}
        return self

    def hand_questions(self, count=1):
        document = {"format": q.FORMAT, "portal": {"origin": BASE, "platform": self.platform}, "questions": [
            dict(HAND, text=f"What is code {n}?") for n in range(count)]}
        return q.load(json.dumps(document).encode(), origin=BASE, platform=self.platform, redactor=self.fetcher.redactor)

    def go(self, model=None, questions=None, **options):
        self.model = model or Oracle(self.answers, self.platform or "dkan")
        self.task = TaskRun(self.run_, self.model, self.questions if questions is None else questions, Options(**options))
        self.result = self.task.go()
        return self.result

    def by_condition(self, result=None):
        counts = {}
        for trial in (result or self.result).trials:
            counts[trial.condition] = counts.get(trial.condition, 0) + 1
        return counts

    def outcomes(self):
        return {(t.condition, t.outcome, t.reason) for t in self.result.trials}

    def wire(self):
        return [m["params"]["name"] for m in self.fake.received if m.get("method") == "tools/call"]

    def fetches(self):
        return [e for e in self.fetcher.log.entries if e["purpose"] == "task-fetch"]


class Order(Base):
    def test_the_rotation(self):
        scheduled = order(5, CONDITIONS, 2)
        self.assertEqual(len(scheduled), 40)
        self.assertEqual(scheduled[:4], [(1, 0, "fetch"), (1, 0, "fetch-guided"), (1, 0, "mcp"), (1, 0, "alone")])
        self.assertEqual([c for _, i, c in scheduled if i == 1][:4], ["fetch-guided", "mcp", "alone", "fetch"])
        self.assertEqual(scheduled[20][2], "fetch-guided")  # the second attempt starts one further round
        for attempt in (1, 2):
            for index in range(5):
                self.assertEqual(sorted(c for a, i, c in scheduled if (a, i) == (attempt, index)), sorted(CONDITIONS))
        self.assertEqual(order(2, ("alone",), 1), [(1, 0, "alone"), (1, 1, "alone")])
        self.assertEqual(order(3, (), 1), [])

    def test_wherever_the_tokens_run_out_the_open_conditions_are_within_one_trial(self):
        self.start(hand=6)
        totals = set()
        for allowance in range(300, 6000, 350):
            result = self.go(model=Oracle({}, usage=(200, 0)), max_tokens=allowance, trial=TrialLimits(max_tokens=10),
                             conditions=("alone", "fetch", "fetch-guided"), attempts=2)
            started = self.by_condition(result)
            counts = [started.get(c, 0) for c in ("alone", "fetch", "fetch-guided")]
            self.assertLessEqual(max(counts) - min(counts), 1, (allowance, counts))
            self.assertEqual(result.ended, "tokens" if result.skipped else None)
            self.assertEqual(len(result.trials) + len(result.skipped), 36)
            totals.add(len(result.trials))
        self.assertGreater(len(totals), 5)  # the cut fell at many different points

    def test_and_wherever_the_time_does(self):
        for after in range(1, 12):
            now = [0.0]
            self.start(hand=4, mcp=None, clock=lambda: now[0])  # one clock for the run and for the requests it bounds
            model = Oracle({}, plan=lambda condition, number: now.__setitem__(0, now[0] + 1.0))
            result = self.go(model=model, max_seconds=after + 0.5, conditions=("alone", "fetch", "fetch-guided"))
            counts = [self.by_condition(result).get(c, 0) for c in ("alone", "fetch", "fetch-guided")]
            self.assertLessEqual(max(counts) - min(counts), 1, (after, counts))
            self.assertEqual((result.ended, {s.reason for s in result.skipped}), ("time", {"time"}))

    def test_a_condition_that_closed_keeps_its_own_reason_when_the_run_ends_later(self):
        self.start(hand=5)
        self.fetcher._mcp_grant._max_calls = 1  # one call is all the server is given: the second trial's is refused
        model = Oracle({}, usage=(300, 0))
        result = self.go(model=model, max_tokens=4500, trial=TrialLimits(max_tokens=10))
        self.assertEqual((result.conditions["mcp"]["closed"], result.ended), ("mcp-calls", "tokens"))
        started = self.by_condition(result)
        others = [started.get(c, 0) for c in ("alone", "fetch", "fetch-guided")]
        self.assertLessEqual(max(others) - min(others), 1, others)
        self.assertEqual(started["mcp"], 1)  # its one call was made: the next trial is not started to find that out
        self.assertGreater(len([s for s in result.skipped if s.condition == "mcp"]), 2)
        reasons = {(s.condition == "mcp", s.reason) for s in result.skipped}
        self.assertEqual(reasons, {(True, "mcp-calls"), (False, "tokens")})  # each with the first cause that ruled it out
        self.assertTrue(all(isinstance(s, Skipped) and s.attempt == 1 for s in result.skipped))


class Availability(Base):
    def test_all_four_and_what_each_is_given(self):
        result = self.start().go()
        self.assertEqual({c: v["available"] for c, v in result.conditions.items()}, dict.fromkeys(CONDITIONS, True))
        self.assertEqual((result.guidance, result.ended, result.skipped), ("adapter", None, []))
        from opendata_agent_check.tasks import shown
        self.assertEqual([shown.GUIDE in self.model.first[c] for c in ("alone", "fetch", "fetch-guided", "mcp")],
                         [False, False, True, False])

    def test_reasons_known_without_asking_cost_nothing(self):
        result = self.start(mcp=None).go()
        self.assertEqual(result.conditions["mcp"], {"available": False, "reason": "no-mcp", "closed": None})
        self.assertNotIn("mcp", self.by_condition())
        result = self.start(doc="").go()
        self.assertEqual((result.conditions["mcp"]["reason"], self.fake.received), ("no-profile", []))
        self.start(platform=None, mcp=None)
        self.platform = "dkan"
        result = self.go(questions=self.hand_questions(2))
        self.assertEqual({c: v["reason"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": "no-platform", "fetch-guided": "no-platform", "mcp": "no-mcp"})
        self.assertEqual((self.by_condition(), self.fetches()), ({"alone": 2}, []))
        self.assertEqual([s for s in result.skipped], [])  # an unavailable condition has no trial, run or skipped

    def test_a_target_with_a_path_and_tools_that_all_take_the_portals_address(self):
        from unittest import mock
        from opendata_agent_check.fetcher import Fetcher
        with mock.patch.object(Fetcher, "origin_never_sent", lambda self: True):
            # Every tool of the CKAN profile takes the origin: no trial is spent to have each call refused.
            result = self.start("ckan", session=True).go()
            self.assertEqual(result.conditions["mcp"], {"available": False, "reason": "portal-under-path", "closed": None})
            self.assertEqual((self.by_condition().get("mcp"), self.model.requests.count("mcp"), self.wire()), (None, 0, []))
            self.assertEqual(([s for s in result.skipped if s.condition == "mcp"], len(self.fake.deleted)), ([], 1))
            self.assertEqual({c for c in self.by_condition()}, {"alone", "fetch", "fetch-guided"})  # the others ran
            # No tool of the DKAN profile takes it: the condition runs.
            result = self.start("dkan").go()
            self.assertEqual((result.conditions["mcp"]["available"], bool(self.by_condition()["mcp"]), bool(self.wire())), (True, True, True))
            # A table with nothing in it is said as that, as at the root.
            fixed = walk_profile()
            for name, tool in fixed["tools"].items():
                capability = next(iter(tool["capabilities"]))
                tool["capabilities"][capability]["arguments"] = {key: {"const": "x"} for key in tool["input_schema"]["required"]}
            from .test_mcp_walk import walk_tools
            result = self.start(doc=fixed, tools=walk_tools()).go()
            self.assertEqual(result.conditions["mcp"]["reason"], "no-capability")
        # At the root the CKAN profile's tools are offered and called.
        result = self.start("ckan").go()
        self.assertEqual((result.conditions["mcp"]["available"], bool(self.wire())), (True, True))

    def test_reasons_found_by_asking_cost_exactly_the_asking(self):
        result = self.start("ckan").go(guidance="portal")
        self.assertEqual((result.conditions["fetch-guided"]["reason"], result.guidance), ("no-guidance", None))
        self.assertNotIn("fetch-guided", self.by_condition())
        self.start()
        self.fake.switches["status"] = (500, {})
        posts = self.fake.posts
        result = self.go()
        self.assertEqual((result.conditions["mcp"]["reason"], self.fake.posts - posts, self.wire()), ("mcp-refused", 1, []))
        fixed = walk_profile()
        for name, tool in fixed["tools"].items():
            capability = next(iter(tool["capabilities"]))
            tool["capabilities"][capability]["arguments"] = {key: {"const": "x"} for key in tool["input_schema"]["required"]}
        from .test_mcp_walk import walk_tools
        result = self.start(doc=fixed, tools=walk_tools(), session=True).go()
        self.assertEqual((result.conditions["mcp"]["reason"], self.wire()), ("no-capability", []))
        self.assertEqual(len(self.fake.deleted), 1)  # the session opened to find that out is closed

    def test_robots_keeping_this_client_from_the_api_leaves_the_fetch_conditions(self):
        self.start(robots=b"User-agent: *\nDisallow: /api/1/datastore/\n", hand=True)
        generated, _ = q.generate(q.Source(self.run_.adapter), self.run_.sampled, self.fetcher.redactor, seed="s")
        self.assertEqual(generated, [])
        table = q.make("row-count", {"dataset": _uuid(11), "resource": STATIONS, "dataset_title": "x", "resource_title": "y"})
        result = self.go(questions=self.questions + [table])
        self.assertEqual({a.template: (a.status, a.reason) for a in result.questions},
                         {"hand": ("asked", None), "row-count": ("ungradable", "not-requested")})
        self.assertEqual({c: v["reason"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": None, "fetch-guided": None, "mcp": "robots-disallowed"})
        self.assertEqual(self.fake.received, [])

    def test_setup_that_stops_the_portal_is_seen_by_every_condition_it_touches(self):
        self.start(hand=2)
        self.portal.routes["/api/1"] = (429, {"Content-Type": "text/plain", "Retry-After": "9"}, b"slow down")
        result = self.go(guidance="portal")
        self.assertEqual({c: v["reason"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": "portal-refused", "fetch-guided": "portal-refused", "mcp": "portal-refused"})
        self.assertEqual((self.by_condition(), self.fake.received), ({"alone": 2}, []))
        # The portal's own description taking the last request it had.
        self.start(hand=2)
        self.fetcher.limits = Limits(hop_timeout=5, io_timeout=3, min_interval=0,
                                     max_requests=self.fetcher.state_summary()[BASE]["requests"] + 1)
        result = self.go(guidance="portal", conditions=("alone", "fetch", "fetch-guided"))
        self.assertEqual({c: v["reason"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": "portal-budget", "fetch-guided": "portal-budget"})
        # A server on the portal's own origin whose refusal stops the portal.
        self.start(hand=2, mcp=BASE + "/mcp")
        self.fake.switches["status"] = (429, {"Retry-After": "9"})
        result = self.go()
        self.assertEqual({c: v["reason"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": "portal-refused", "fetch-guided": "portal-refused", "mcp": "portal-refused"})
        self.assertEqual((self.by_condition(), self.fetches()), ({"alone": 2}, []))


class Stops(Base):
    def closes(self, result, **expected):
        self.assertEqual({c: v["closed"] for c, v in result.conditions.items() if v["closed"]}, expected)

    def test_a_fetch_that_took_the_last_portal_request_and_still_answered(self):
        self.start(hand=3)
        self.fetcher.limits = Limits(hop_timeout=5, io_timeout=3, min_interval=0,
                                     max_requests=self.fetcher.state_summary()[BASE]["requests"] + 1)
        result = self.go(conditions=("alone", "fetch", "mcp"))
        self.closes(result, fetch="portal-budget", mcp="portal-budget")
        self.assertEqual(self.by_condition(), {"alone": 3, "fetch": 1})
        self.assertIn(("fetch", "correct", None), self.outcomes())  # the trial that spent it is kept as it ended
        self.assertEqual((len(self.fetches()), self.wire()), (1, []))
        self.assertEqual({s.reason for s in result.skipped}, {"portal-budget"})

    def test_a_portal_refusal_closes_everything_that_asks_the_portal(self):
        self.start(hand=3, routes={"/api/1/datastore/query/" + STATIONS: (429, {"Content-Type": "text/plain"}, b"slow down")})
        result = self.go()
        self.closes(result, fetch="portal-refused", **{"fetch-guided": "portal-refused"}, mcp="portal-refused")
        self.assertEqual(self.by_condition()["alone"], 3)
        self.assertEqual(len(self.fetches()), 1)
        self.assertEqual(len(result.trials) + len(result.skipped), 12)

    def test_a_same_origin_server_whose_refusal_stops_the_portal(self):
        self.start(hand=3, mcp=BASE + "/mcp")
        model = Oracle({}, plan=lambda condition, number: self.fake.switches.update(status=(429, {"Retry-After": "9"}))
                       if condition == "mcp" else None)
        result = self.go(model=model, conditions=("alone", "mcp", "fetch"))
        self.assertEqual(result.conditions["mcp"]["closed"], "mcp")
        self.assertEqual(result.conditions["fetch"]["closed"], "portal-refused")  # found in the state, before its next trial
        self.assertEqual(self.by_condition()["alone"], 3)

    def test_a_robots_denial_met_by_a_fetch_closes_the_server_and_not_the_fetching(self):
        self.start(hand=3, robots=b"User-agent: *\nDisallow: /api/1/datastore/sql\n")
        self.assertFalse(self.fetcher.portal_api_disallowed)

        asked = []

        def plan(condition, number):
            if condition == "fetch" and not asked:
                asked.append(number)
                return Reply(calls=(Call("x", "fetch", {"url": "/api/1/datastore/sql?query=x"}),), usage=(1, 1), stop="tool")

        result = self.go(model=Oracle({}, plan=plan), conditions=("fetch", "alone", "mcp"))
        self.closes(result, mcp="robots-disallowed")
        # The rotation gave the server one trial before the fetch met the rule: it has none after.
        self.assertEqual((self.by_condition(), len(self.wire())), ({"alone": 3, "mcp": 1, "fetch": 3}, 1))
        self.assertEqual([s.condition for s in result.skipped], ["mcp", "mcp"])
        self.assertGreaterEqual(len([e for e in self.fetches() if e["sent"]]), 2)  # later fetches to other paths went out

    def test_the_servers_own_caps_close_it_alone(self):
        self.start(hand=3)
        self.fetcher.mcp_limits = McpLimits(max_requests=self.fetcher.mcp_summary()["requests"] + 4)
        result = self.go()
        self.closes(result, mcp="mcp-requests")
        self.assertEqual({c: n for c, n in self.by_condition().items() if c != "mcp"}, {"alone": 3, "fetch": 3, "fetch-guided": 3})
        # No trial was started to find that out: every one that ran made its call.
        self.assertEqual(self.by_condition().get("mcp", 0), len(self.wire()))

    def test_a_provider_path_closed_for_good_ends_the_run_and_another_error_does_not(self):
        self.start(hand=3)
        result = self.go(model=Oracle({}, plan=lambda c, n: ProviderError("auth", 1, terminal=True) if n == 2 else None))
        self.assertEqual((result.ended, len(result.trials), len(result.skipped)), ("model-closed", 1, 11))  # in the first trial's second turn
        self.assertEqual({s.reason for s in result.skipped}, {"model-closed"})
        self.start(hand=3)
        result = self.go(model=Oracle({}, plan=lambda c, n: ProviderError("overloaded", 1) if n == 2 else None))
        self.assertEqual((result.ended, len(result.trials), result.skipped), (None, 12, []))
        self.assertIn("provider-error", {t.outcome for t in result.trials})
        self.start(hand=3)
        result = self.go(model=Oracle({}, plan=lambda c, n: ProviderError("budget", 0, "retry-wait") if n == 2 else None))
        self.assertEqual((result.ended, len(result.trials)), (None, 12))
        self.start(hand=3)
        result = self.go(model=Oracle({}, plan=lambda c, n: ProviderError("budget", 0, "requests") if n == 2 else None))
        self.assertEqual((result.ended, len(result.trials)), ("model-requests", 1))


class Admission(Base):
    def test_asked_stale_and_ungradable(self):
        self.start(per_template=2)
        asked = len(self.questions)
        grown = copy.deepcopy(TASK_DATASETS)
        grown[0]["resources"][0]["table"]["rows"].append({"station": "S8", "city": "Ames", "reading": "12"})
        grown[1]["resources"] = grown[1]["resources"][:1]  # a table gone from its dataset
        self.portal.routes.clear()
        self.portal.routes.update(fixtures.dkan_routes(BASE, datasets=grown))
        self.task = TaskRun(self.run_, Oracle({}), self.questions + self.hand_questions(), Options(conditions=("alone",)))
        result = self.task.go()
        statuses = {}
        for admitted in result.questions:
            statuses.setdefault(admitted.status, []).append(admitted)
        self.assertEqual(len(result.questions), asked + 1)
        self.assertTrue(statuses["stale"] and statuses["ungradable"] and statuses["asked"])
        self.assertIn("hand", {a.template for a in statuses["asked"]})
        self.assertTrue(all(a.fingerprint is not None for a in statuses["stale"] + statuses["asked"]))
        self.assertTrue(all(a.fingerprint is None and a.reason for a in statuses["ungradable"]))
        self.assertEqual({t.question for t in result.trials}, {a.question for a in statuses["asked"]})  # no trial for the rest

    def test_a_table_is_read_once_however_many_questions_rest_on_it(self):
        self.start(per_template=5)
        before = len([p for p in self.portal.paths() if "/datastore/query/" in p])
        self.go(conditions=("alone",))
        tables = {question.inputs.get("resource") for question in self.questions} - {None}
        read = len([p for p in self.portal.paths() if "/datastore/query/" in p]) - before
        self.assertLessEqual(read, 2 * len(tables) + 1)
        self.assertGreater(len(self.questions), len(tables))

    def test_what_the_runs_preparation_was_refused_is_not_asked_of_the_server(self):
        locked = {"id": _uuid(13), "name": "private", "title": "Private", "description": "x", "licence": "", "modified": "2026-01-01",
                  "resources": [_resource(1301, "Locked", kind="locked", columns=("a", "b"))]}
        self.start(datasets=TASK_DATASETS + [locked], hand=1)
        self.run_.refused.add(_uuid(1301))  # as a direct probe of the run's own records it
        calls = []

        def plan(condition, number):
            if condition == "mcp" and not calls:
                calls.append(1)
                return Reply(calls=(Call("x", "query_rows", {"resource": _uuid(1301)}),), usage=(1, 1), stop="tool")

        self.go(model=Oracle({}, plan=plan), conditions=("mcp",))
        self.assertTrue(self.task.refused.holds(_uuid(1301)))
        self.assertEqual(self.wire(), [])

    def test_a_refusal_met_in_admission_is_not_asked_of_the_server_and_metadata_is_not_read_again(self):
        locked = {"id": _uuid(13), "name": "private", "title": "Private", "description": "x", "licence": "", "modified": "2026-01-01",
                  "resources": [_resource(1301, "Locked", kind="locked", columns=("a", "b"))]}
        self.start(datasets=TASK_DATASETS + [locked], hand=1)
        table = q.make("row-count", {"dataset": _uuid(13), "resource": _uuid(1301), "dataset_title": "x", "resource_title": "y"})
        calls = []

        def plan(condition, number):
            if condition == "mcp" and not calls:
                calls.append(1)
                return Reply(calls=(Call("x", "query_rows", {"resource": _uuid(1301)}),), usage=(1, 1), stop="tool")

        metadata = lambda: len([p for p in self.portal.paths() if "/metastore/schemas/dataset/items/" in p])
        before = metadata()
        result = self.go(model=Oracle({}, plan=plan), conditions=("mcp",), questions=self.questions + [table])
        self.assertIn(("ungradable", "refused"), {(a.status, a.reason) for a in result.questions})
        self.assertEqual((self.wire(), metadata() - before), ([], 0))

    def test_a_session_that_ended_between_trials_is_not_found_out_by_asking_the_model(self):
        self.start(hand=3)
        failed = []

        def plan(condition, number):
            if condition == "alone" and not failed:
                self.task._client._cause = "requests"  # a cap of the path, met while another condition runs
                failed.append(self.task._client._fail("budget"))

        model = Oracle({}, plan=plan)
        result = self.go(model=model, conditions=("alone", "mcp"))
        self.assertEqual((result.conditions["mcp"]["closed"], self.by_condition(), model.requests.count("mcp")),
                         ("mcp-requests", {"alone": 3, "mcp": 1}, 2))  # in the path's own word for why

    def test_admission_can_end_the_run_before_any_setup(self):
        self.start()
        self.fetcher.limits = Limits(hop_timeout=5, io_timeout=3, min_interval=0,
                                     max_requests=self.fetcher.state_summary()[BASE]["requests"] + 2)
        result = self.go(questions=self.questions + self.hand_questions())
        self.assertEqual((result.ended, result.trials, result.skipped, result.conditions), ("portal-budget", [], [], {}))
        self.assertEqual((self.fake.received, self.model.requests), ([], []))
        self.assertIn("asked", {a.status for a in result.questions})
        self.assertIn(("ungradable", "budget"), {(a.status, a.reason) for a in result.questions})
        self.start()
        self.portal.routes["/api/1/datastore/query/" + STATIONS] = (429, {"Content-Type": "text/plain"}, b"slow down")
        result = self.go(questions=self.questions + self.hand_questions())
        self.assertEqual((result.ended, result.trials, self.fake.received), ("portal-refused", [], []))
        self.start()
        result = self.go(questions=[])
        self.assertEqual((result.ended, result.trials, self.fake.received, self.model.requests), ("no-question", [], [], []))

    def test_no_platform_leaves_only_the_operators_own_questions(self):
        self.start(platform=None, mcp=None)
        self.platform = "dkan"
        table = q.make("row-count", {"dataset": "d", "resource": "r", "dataset_title": "x", "resource_title": "y"})
        result = self.go(questions=[table] + self.hand_questions())
        self.assertEqual([(a.status, a.reason) for a in result.questions], [("ungradable", "no-platform"), ("asked", None)])


class Time(Base):
    def test_the_runs_time_is_looked_at_at_each_step(self):
        from unittest import mock
        from opendata_agent_check.tasks import runner
        # Up during admission: the operator's own questions after it are not asked either.
        now = [0.0]
        self.start(per_template=1, clock=lambda: now[0])
        real = self.run_.adapter.query
        self.run_.adapter.query = lambda query: (real(query), now.__setitem__(0, now[0] + 20.0))[0]
        result = self.go(questions=self.questions[:1] + self.hand_questions(2), max_seconds=15)
        self.assertEqual((result.ended, result.trials, self.fake.received, result.conditions), ("no-question", [], [], {}))
        self.assertEqual({(a.template, a.status, a.reason) for a in result.questions},
                         {("row-count", "ungradable", "time"), ("hand", "ungradable", "time")})
        # Up once admission is done: no guidance is asked for and no session opened.
        now = [0.0]
        self.start(hand=1, clock=lambda: now[0])
        hits = len(self.portal.hits)
        late = lambda run: now.__setitem__(0, now[0] + 99) or False
        with mock.patch.object(runner.access, "api_disallowed", late):
            result = self.go(max_seconds=10, guidance="portal")
        self.assertEqual((result.ended, len(self.portal.hits), self.fake.received, result.conditions), ("time", hits, [], {}))
        self.assertEqual([a.status for a in result.questions], ["asked"])
        # Between trials.
        now = [0.0]
        self.start(hand=4, clock=lambda: now[0])
        model = Oracle({}, plan=lambda condition, number: now.__setitem__(0, now[0] + 5.0))
        result = self.go(model=model, max_seconds=12, conditions=("alone",))
        self.assertEqual((result.ended, len(result.trials), [s.reason for s in result.skipped]), ("time", 3, ["time"]))

    def test_the_time_is_looked_at_before_every_request_of_admission(self):
        now, queries = [0.0], lambda: len([p for p in self.portal.paths() if "/datastore/query/" in p or "/metastore/" in p])
        self.start(per_template=3, clock=lambda: now[0])
        real = self.run_.adapter.query

        def slow(query):
            got = real(query)
            now[0] += 7.0  # each of the portal's answers takes this long
            return got

        self.run_.adapter.query = slow
        before = queries()
        result = self.go(max_seconds=6, conditions=("alone",))
        # One request was in flight when the time ran out. The request that would have finished reading that
        # table was not started, nor any after it.
        self.assertEqual(queries() - before, 1)
        self.assertEqual((result.ended, result.trials), ("no-question", []))
        self.assertEqual({(a.status, a.reason) for a in result.questions}, {("ungradable", "time")})
        self.fetcher.run_until = None  # the reader's own look at the time, apart from the fetcher's
        source = q.Source(self.run_.adapter, expired=lambda: True)
        self.assertEqual((source.dataset("never-read").reason, source.columns(STATIONS, _uuid(11)), queries() - before),
                         ("time", (None, "time"), 1))

    def test_a_slow_answer_to_admission_ends_at_the_runs_end(self):
        import time

        def slow(handler):
            time.sleep(1.5)
            fixtures.send(handler, 200, {"results": [], "count": 0})

        self.start(hand=1)
        self.portal.routes["/api/1/datastore/query/" + STATIONS] = slow
        table = q.make("row-count", {"dataset": _uuid(11), "resource": STATIONS, "dataset_title": "x", "resource_title": "y"})
        time.sleep(1.1)  # no pacing wait is owed: the request itself is what the run's end cuts
        started = time.monotonic()
        result = self.go(questions=[table] + self.questions, max_seconds=0.4, conditions=("alone",))
        self.assertLess(time.monotonic() - started, 1.3)
        self.assertEqual([(a.status, a.reason) for a in result.questions], [("ungradable", "time"), ("ungradable", "time")])
        self.assertEqual(self.fetcher.log.entries[-1]["outcome"], "deadline")

    def test_a_tool_that_cannot_fit_its_request_before_the_end_does_not_end_the_run(self):
        now = [0.0]
        self.start(hand=3, mcp=None, clock=lambda: now[0])
        # The portal's pace (a second, for an address that is not loopback) is longer than what is left of the run.
        result = self.go(max_seconds=0.5, conditions=("alone", "fetch"))
        self.assertEqual((result.ended, result.conditions["fetch"]["closed"]), (None, "time"))
        self.assertEqual(self.by_condition(), {"alone": 3, "fetch": 1})
        self.assertIn(("fetch", "limit", "time"), self.outcomes())  # recorded in the one word for it
        self.assertEqual(self.fetches()[-1]["sent"], False)
        # The portal's pace is both fetch conditions' and not a server's; a server's is its own.
        now = [0.0]
        self.start(hand=3, clock=lambda: now[0])
        result = self.go(max_seconds=0.5)
        closed = {c: v["closed"] for c, v in result.conditions.items()}
        self.assertEqual((closed["alone"], closed["fetch"], closed["fetch-guided"], closed["mcp"]), (None, "time", "time", None))
        self.assertEqual(len([t for t in result.trials if t.outcome == "limit"]), 1)  # one trial found it, for both
        # Where the run's time is itself up when the tool says so, that is the end of the run.
        now = [0.0]
        self.start(hand=3, mcp=None, clock=lambda: now[0])
        model = Oracle({}, plan=lambda condition, number: now.__setitem__(0, 99.0) if condition == "fetch" else None)
        result = self.go(model=model, max_seconds=5, conditions=("fetch", "alone"))
        self.assertEqual((result.ended, len(result.trials)), ("time", 2))
        self.assertIsNone(result.conditions["fetch"]["closed"])  # the run ended: the condition did not close first

    def test_whose_pace_it_was_decides_what_closes(self):
        from unittest import mock
        from opendata_agent_check.tasks.fetchtool import FetchTools
        from opendata_agent_check.tasks.mcptool import McpTools
        from opendata_agent_check.tasks.solver import Result
        late = lambda *args: Result(stop=("limit", "tool-time"))
        self.start(hand=3)
        with mock.patch.object(McpTools, "run", late):
            result = self.go()
        self.assertEqual({c: v["closed"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": None, "fetch-guided": None, "mcp": "time"})
        self.start(hand=3)
        with mock.patch.object(FetchTools, "run", late):
            result = self.go()
        self.assertEqual({c: v["closed"] for c, v in result.conditions.items()},
                         {"alone": None, "fetch": "time", "fetch-guided": "time", "mcp": None})
        self.assertEqual(result.ended, None)
        # The run's time running out while the tool was at work is the end of the run, not of a condition.
        now = [0.0]
        self.start(hand=3, mcp=None, clock=lambda: now[0])
        with mock.patch.object(FetchTools, "run", lambda *args: (now.__setitem__(0, 99.0), late())[1]):
            result = self.go(max_seconds=5, conditions=("fetch", "alone"))
        self.assertEqual((result.ended, result.conditions["fetch"]["closed"], len(result.trials)), ("time", None, 2))

    def test_a_provider_wait_past_the_runs_end_is_the_end_of_the_run(self):
        self.start(hand=3, mcp=None)
        model = Oracle({}, plan=lambda c, n: ProviderError("budget", 0, "time") if n == 2 else None)
        result = self.go(model=model, conditions=("fetch", "fetch-guided"))
        self.assertEqual((result.ended, len(result.trials), {v["closed"] for v in result.conditions.values()}), ("time", 1, {None}))

    def test_requests_are_counted_wherever_the_portal_path_was_allowed_to_go(self):
        self.start(hand=1, mcp=None)
        other = Portal(routes={"/robots.txt": ROBOTS_NONE, "/x": (200, {"Content-Type": "text/plain"}, b"x")})
        self.addCleanup(other.close)
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(self.portal, wiring, allow_origins=["https://files.test"],
                               limits=Limits(hop_timeout=5, io_timeout=3, min_interval=0, max_requests=50))
        run = Run(fetcher, Results(fetcher, target=BASE + "/"), BASE + "/", RunOptions(sample_size=9))
        run.prepare()
        task = TaskRun(run, Oracle({}), self.questions, Options(conditions=("alone",)))
        used = sum(state["requests"] for state in fetcher.state_summary().values())
        self.assertEqual(task.bounds()["portal_requests"], 100 - used)
        fetcher.fetch("https://files.test/x", purpose="download")  # as a redirect from the portal would
        self.assertEqual(task.go().used["portal_requests"], 2)  # the file and its origin's robots.txt

    def test_the_servers_other_caps_leave_no_room_either(self):
        self.start(hand=1)
        task = TaskRun(self.run_, Oracle({}), self.questions, Options())
        task._setup()
        self.assertIsNone(self.fetcher.mcp_room())
        summary = self.fetcher.mcp_summary()
        for limits in (McpLimits(max_messages=summary["messages"]), McpLimits(max_connects=summary["connects"]),
                       McpLimits(session_seconds=0)):
            self.fetcher.mcp_limits = limits
            self.assertEqual(self.fetcher.mcp_room(), "mcp-requests", limits)
        self.fetcher.mcp_limits = McpLimits()
        self.assertIsNone(self.fetcher.mcp_room())

    def test_a_session_whose_opening_took_all_there_was_has_no_trial(self):
        self.start(hand=2)
        self.fetcher.mcp_limits = McpLimits(max_requests=3)  # the opening, its notice, the list
        result = self.go()
        self.assertEqual((result.conditions["mcp"], self.wire(), self.model.requests.count("mcp")),
                         ({"available": False, "reason": "mcp-budget", "closed": None}, [], 0))
        self.start(hand=2)
        self.fetcher._mcp_grant._max_calls = 0
        self.assertEqual(self.go().conditions["mcp"]["reason"], "mcp-budget")
        self.assertEqual((self.fetcher.mcp_room(), make_fetcher(self.portal).mcp_room()), ("mcp-calls", None))

    def test_an_approval_that_lapsed_is_not_found_out_by_asking_the_model(self):
        self.start(hand=3)
        lapsed = []

        def plan(condition, number):
            if condition == "alone" and not lapsed:
                lapsed.append(self.fetcher._mcp_grant.lapse("list-changed"))  # the server said its tools changed

        model = Oracle({}, plan=plan)
        result = self.go(model=model, conditions=("alone", "mcp"))
        self.assertEqual((result.conditions["mcp"]["closed"], model.requests.count("mcp"), len(self.wire())), ("mcp", 2, 1))
        self.assertEqual([s.condition for s in result.skipped], ["mcp", "mcp"])

    def test_the_servers_session_and_the_guidance_request_are_bounded_by_the_runs_end(self):
        from unittest import mock
        from opendata_agent_check.mcpclient import McpClient
        from opendata_agent_check.tasks import fetchtool
        self.start(hand=1)
        task = TaskRun(self.run_, Oracle({}), self.questions, Options(max_seconds=30, guidance="portal"))
        seen, real_open, real_guidance = [], McpClient.initialize, fetchtool.guidance

        def opened(client):
            seen.append(("open", self.fetcher.mcp_until))  # set before the session is opened
            return real_open(client)

        def guided(adapter, kind, redactor, until=None):
            seen.append(("guidance", until))
            return real_guidance(adapter, kind, redactor, until)

        with mock.patch.object(McpClient, "initialize", opened), mock.patch.object(fetchtool, "guidance", guided):
            task.go()
        self.assertEqual(seen, [("guidance", task.until), ("open", task.until)])


class Accounting(Base):
    def test_every_count_is_within_its_bound(self):
        for platform in ("dkan", "ckan"):
            with self.subTest(platform):
                self.start(platform, per_template=2)
                self.hits_before = len(self.portal.hits)
                result = self.go(attempts=2)
                bounds, used = result.bounds, result.used
                self.assertEqual((bounds["questions"], bounds["conditions"], bounds["attempts"]), (len(self.questions), 4, 2))
                self.assertEqual(bounds["trials"], len(self.questions) * 8)
                self.assertLessEqual(len(result.trials), bounds["trials"])
                self.assertLessEqual(used["model_requests_written"], bounds["model_requests"])
                self.assertLessEqual(used["portal_requests"], bounds["portal_requests"])
                self.assertLessEqual(used["mcp_requests"], bounds["mcp_requests"])
                self.assertLessEqual(used["mcp_calls"], bounds["mcp_calls"])
                self.assertEqual(used["model_requests_written"], len(self.model.requests))
                self.assertEqual(used["tokens_recorded"], 110 * len(self.model.requests))
                self.assertIsNone(used["model_requests_charged"])  # a scripted model has no path to charge
                self.assertGreater(used["mcp_calls"], 0)
                self.assertEqual(used["portal_requests"], len(self.portal.hits) - self.hits_before)
                self.assertGreater(self.hits_before, 5)

    def test_tokens_recorded_can_pass_the_allowance_by_one_request(self):
        self.start(hand=3)
        result = self.go(model=Oracle({}, usage=(9000, 0)), max_tokens=5000, conditions=("alone",))
        self.assertEqual((result.ended, len(result.trials), result.used["tokens_recorded"], result.bounds["tokens_allowance"]),
                         ("tokens", 2, 9000, 5000))
        self.assertEqual(len(self.model.requests), 1)  # and nothing was sent after it

    def test_what_the_bounds_are_made_of(self):
        self.start(hand=2)
        model = Oracle({})
        model.retries = 1  # the bound is made from the model's own count
        task = TaskRun(self.run_, model, self.questions, Options(attempts=3, conditions=("alone", "fetch"),
                                                                 trial=TrialLimits(turns=5), max_tokens=77, max_seconds=9))
        bounds = task.bounds()
        self.assertEqual(TaskRun(self.run_, Oracle({}), self.questions, Options(trial=TrialLimits(turns=5))).bounds()["model_requests"],
                         2 * 4 * 5)
        self.assertEqual((bounds["trials"], bounds["model_requests"], bounds["tokens_allowance"], bounds["seconds"]),
                         (12, 12 * 5 * 2, 77, 9))
        self.assertEqual(bounds["portal_requests"], 400 - self.fetcher.state_summary()[BASE]["requests"])
        self.assertEqual((bounds["mcp_requests"], bounds["mcp_calls"]), (80, 40))


class EndToEnd(Base):
    def test_every_condition_on_both_portals(self):
        for platform in ("dkan", "ckan"):
            with self.subTest(platform):
                self.start(platform, per_template=1)
                result = self.go(model=Oracle(self.answers, platform, wrong=("fetch-guided",)))
                self.assertEqual({a.status for a in result.questions}, {"asked"})
                table = {}
                for trial in result.trials:
                    table.setdefault(trial.condition, set()).add((trial.outcome, trial.tool_calls))
                self.assertEqual(table, {"alone": {("no-answer", 0)}, "fetch": {("correct", 1)},
                                         "fetch-guided": {("no-answer", 1)}, "mcp": {("correct", 1)}})
                self.assertEqual(len(result.trials), 4 * len(self.questions))
                self.assertEqual((result.ended, result.skipped, result.guidance), (None, [], "adapter"))
                if self.fake.sessions or self.fake.deleted:
                    self.assertEqual(len(self.fake.deleted), 1)  # the session is closed when the run ends


if __name__ == "__main__":
    unittest.main()
