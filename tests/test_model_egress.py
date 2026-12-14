"""Stage 2 of the task test: the one path model traffic takes, and the two provider adapters on it."""

import json
import time
import unittest

from opendata_agent_check.fetcher import MODEL_BODY_MAX, Limits, ModelLimits, ModelTarget
from opendata_agent_check.netpolicy import UrlError
from opendata_agent_check.results import Results
from opendata_agent_check.tasks import providers
from opendata_agent_check.tasks.model import Call, ProviderError, Reply

from .provider_fake import ANTHROPIC_PATH, OPENAI_PATH, Provider, anthropic_reply, openai_reply
from .support import PUBLIC_IP, ROBOTS_NONE, SECOND_IP, Portal, Wiring, make_fetcher, page, closes_what_it_opens

KEY = "sk-test-Zx9Qv7Lp2Kd8"
JSON = ("Content-Type", "application/json")
BODY = b'{"hello": 1}'


def status(code, *headers, body=None):
    return {"status": code, "headers": [JSON, *headers], "body": {"type": "error"} if body is None else body}


class Base(unittest.TestCase):
    def start(self, script=(), provider="anthropic", key=KEY, local=False, limits=None, host="second.test", tls=True,
              names=None, routes=None, **kwargs):
        closes_what_it_opens(self)  # an answer cut short, a status that ends the channel: closed all the same
        self.fake = Provider(script, tls=tls)
        self.addCleanup(self.fake.close)
        self.portal = Portal(routes={"/robots.txt": ROBOTS_NONE, "/": page()})
        self.addCleanup(self.portal.close)
        self.wiring = Wiring(names={"second.test": [SECOND_IP], **(names or {})},
                             routes={SECOND_IP: self.fake.port, "127.0.0.1": self.fake.port, **(routes or {})})
        base = f"{'https' if tls else 'http'}://{host}/v1"
        self.target = providers.target(provider, key, base_url=base, local=local)
        self.fetcher = make_fetcher(self.portal, self.wiring, model=self.target, model_limits=limits,
                                    limits=Limits(hop_timeout=5.0, io_timeout=3.0), **kwargs)
        self.channel = self.fetcher.model_channel()
        return self.channel

    def last(self):
        return self.fetcher.log.entries[-1]

    def outcomes(self):
        return [(entry["outcome"], entry["detail"]) for entry in self.fetcher.log.entries if entry["purpose"] == "model"]


class OneDestination(Base):
    def test_a_post_reaches_the_provider_with_the_key_and_the_transports_own_headers(self):
        hop = self.start().post(BODY)
        self.assertEqual((hop.outcome, hop.status, hop.sent), ("answered", 200, True))
        self.assertEqual(json.loads(hop.body), anthropic_reply("ok"))
        path, headers, body = self.fake.requests[0]
        self.assertEqual((path, body), (ANTHROPIC_PATH, BODY))
        self.assertEqual(headers["x-api-key"], KEY)
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual((headers["host"], headers["content-type"], headers["accept"], headers["accept-encoding"],
                          headers["connection"], headers["content-length"]),
                         ("second.test", "application/json", "application/json", "identity", "close", str(len(BODY))))
        self.assertTrue(headers["user-agent"].startswith("opendata-agent-check/"))
        self.assertEqual(self.wiring.dials, [SECOND_IP])

    def test_the_key_goes_to_the_model_host_and_to_no_other(self):
        self.start()
        self.fetcher.fetch("https://portal.test/", purpose="home")
        self.channel.post(BODY)
        self.fetcher.fetch("https://portal.test/again", purpose="home")
        self.assertGreaterEqual(len(self.portal.hits), 3)
        for _, path, headers in self.portal.hits:
            self.assertNotIn(KEY, json.dumps(headers) + path)
            self.assertFalse({"x-api-key", "authorization", "anthropic-version"} & set(headers))
        self.assertEqual(len(self.fake.requests), 1)

    def test_the_channel_is_given_out_once_and_only_where_there_is_a_target(self):
        self.start()
        with self.assertRaises(RuntimeError):
            self.fetcher.model_channel()
        with self.assertRaises(RuntimeError):
            make_fetcher(self.portal).model_channel()

    def test_the_openai_shape_carries_a_bearer_key_or_none(self):
        self.start(provider="openai").post(BODY)
        path, headers, _ = self.fake.requests[0]
        self.assertEqual((path, headers["authorization"]), (OPENAI_PATH, f"Bearer {KEY}"))
        self.assertNotIn("x-api-key", headers)
        self.start(provider="openai", key=None).post(BODY)
        self.assertFalse({"authorization", "x-api-key"} & set(self.fake.requests[0][1]))


class Target(Base):
    def refused(self, target=None, **kwargs):
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        wiring = Wiring()
        with self.assertRaises(UrlError):
            make_fetcher(portal, wiring, model=target or ModelTarget("https://second.test/v1/messages"), **kwargs)
        self.assertEqual((wiring.dials, wiring.lookups), ([], []))

    def test_the_url(self):
        for url in ("https://user:pw@second.test/v1", "https://second.test/v1?key=x", "https://second.test/v1#x",
                    "http://second.test/v1", "ftp://second.test/v1", "https://second.test/a/../b", "second.test/v1"):
            with self.subTest(url):
                self.refused(ModelTarget(url))
        # Plain http is for this machine, and only when the target was said to be local.
        self.refused(ModelTarget("http://127.0.0.1:9/v1"))
        self.refused(ModelTarget("http://93.184.216.40:9/v1", local=True))
        self.refused(ModelTarget("http://10.0.0.5:9/v1", local=True))
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        make_fetcher(portal, model=ModelTarget("http://127.0.0.1:9/v1", local=True))
        make_fetcher(portal, model=ModelTarget("http://localhost:9/v1", local=True))

    def test_not_a_host_this_run_also_requests(self):
        self.refused(ModelTarget("https://portal.test/v1/messages"))
        self.refused(ModelTarget("https://portal.test:8443/v1/messages"))  # another port is the same host
        self.refused(ModelTarget("https://files.test/v1"), allow_origins=["https://files.test"])
        self.refused(ModelTarget("https://files.test:444/v1"), allow_origins=["https://files.test"])
        self.refused(ModelTarget("https://internal.test/v1"), mcp_endpoint="https://internal.test/mcp")
        self.refused(ModelTarget("https://internal.test:9443/v1"), mcp_endpoint="https://internal.test/mcp")
        # "localhost", 127.0.0.1 and ::1 are one machine: the same port is the same service, whatever it is called.
        spare = Portal(tls=False, routes={})
        self.addCleanup(spare.close)
        for mine, theirs in (("127.0.0.1", "localhost"), ("localhost", "127.0.0.1"), ("127.0.0.1", "[::1]"),
                             ("127.0.0.1", "[::ffff:127.0.0.1]"), ("localhost", "127.0.0.2")):
            with self.subTest(mine=mine, theirs=theirs), self.assertRaises(UrlError):
                make_fetcher(spare, Wiring(), url=f"http://{mine}:8080/", allow_private=True,
                             model=ModelTarget(f"http://{theirs}:8080/v1", local=True))
        # Two services on this machine are told apart by their ports.
        portal = Portal(tls=False, routes={})
        self.addCleanup(portal.close)
        local = f"http://127.0.0.1:{portal.port}/"
        make_fetcher(portal, url=local, allow_private=True, model=ModelTarget("http://127.0.0.1:9/v1", local=True))
        with self.assertRaises(UrlError):
            make_fetcher(portal, url=local, allow_private=True,
                         model=ModelTarget(f"http://127.0.0.1:{portal.port}/v1", local=True))

    def test_the_headers_and_the_key(self):
        url = "https://second.test/v1/messages"
        good = (("x-api-key", KEY), ("anthropic-version", "2023-06-01"))
        for headers, key in (
                ((("host", "evil.test"),), None), ((("content-length", "1"),), None), ((("x-other", "1"),), None),
                ((("x-api-key", KEY), ("X-Api-Key", KEY)), KEY), ((("x-api-key", KEY + "\r\nx: y"),), KEY),
                ((("x-api-key", "café-key-123"),), "café-key-123"), ((("x-api-key", ""),), None),
                ((("x-api-key", KEY),), None),  # a credential header with no key named
                ((("x-api-key", "short"),), "short"), ((("x-api-key", KEY + " "),), KEY + " "),
                ((("authorization", f"Bearer {KEY}"),), f"Bearer {KEY}"), ((("x-api-key", "\t" + KEY),), "\t" + KEY), ((("anthropic-version", "2023-06-01"),), KEY),
                ((("x-api-key", "another-value-123"),), KEY), (((None, "x"),), None), ((("x-api-key", 7),), KEY)):
            with self.subTest(headers=headers):
                self.refused(ModelTarget(url, headers, key=key))
        portal = Portal(routes={})
        self.addCleanup(portal.close)
        fetcher = make_fetcher(portal, model=ModelTarget(url, good, key=KEY))
        self.assertNotIn(KEY, fetcher.redactor.text(f"the key {KEY} and Bearer {KEY}"))
        self.assertEqual(fetcher.redactor.text("on 2023-06-01"), "on 2023-06-01")  # a version is no secret
        bearer = make_fetcher(portal, model=ModelTarget(url, (("Authorization", f"Bearer {KEY}"),), key=KEY))
        self.assertEqual(bearer.redactor.text(f"it was {KEY}, sent as Bearer {KEY}").count(KEY), 0)
        make_fetcher(portal, model=ModelTarget(url))  # a local server that wants none

    def test_building_a_target(self):
        self.assertEqual(providers.target("anthropic", KEY).url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(providers.target("openai", KEY).url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(providers.target("openai", base_url="https://gw.test/proxy/v1/").url,
                         "https://gw.test/proxy/v1/chat/completions")
        self.assertEqual(providers.target("openai", base_url="http://127.0.0.1:11434/v1", local=True),
                         ModelTarget("http://127.0.0.1:11434/v1/chat/completions", (), None, True))
        self.assertEqual(providers.target("anthropic", KEY).headers, (("anthropic-version", "2023-06-01"), ("x-api-key", KEY)))
        self.assertEqual(providers.target("anthropic").headers, (("anthropic-version", "2023-06-01"),))
        for base in ("https://gw.test/v1?api-version=1", "https://user@gw.test/v1", "https://gw.test/v1#x", 7, "gw.test"):
            with self.subTest(base), self.assertRaises(UrlError):
                providers.target("openai", KEY, base_url=base)
        with self.assertRaises(UrlError):
            providers.target("other", KEY)

    def test_which_key_goes_where(self):
        env = {"ANTHROPIC_API_KEY": "anthropic-key-1", "OPENAI_API_KEY": "openai-key-12", "MINE": "gateway-key-1"}
        self.assertEqual(providers.credential("anthropic", None, env), "anthropic-key-1")
        self.assertEqual(providers.credential("openai", None, env), "openai-key-12")
        # The hosted key is for the hosted address: a base URL of the operator's gets none it was not given by name.
        self.assertIsNone(providers.credential("openai", "https://gw.test/v1", env))
        self.assertIsNone(providers.credential("anthropic", "https://api.anthropic.com/v1", env))
        self.assertEqual(providers.credential("openai", "https://gw.test/v1", env, key_env="MINE"), "gateway-key-1")
        self.assertEqual(providers.credential("openai", None, env, key_env="MINE"), "gateway-key-1")
        for provider, base, environ, name in (("openai", None, {}, None), ("openai", None, env, "UNSET"),
                                              ("openai", None, {"OPENAI_API_KEY": ""}, None), ("other", None, env, None)):
            with self.assertRaises(UrlError):
                providers.credential(provider, base, environ, key_env=name)


class Addresses(Base):
    def test_the_models_permission_is_its_own(self):
        private = {"names": {"second.test": ["10.0.0.5"]}, "routes": {"10.0.0.5": None}}
        hop = self.start(allow_private=True, **private).post(BODY)  # the portal's flag grants the model nothing
        self.assertEqual((hop.outcome, hop.detail, self.wiring.dials), ("blocked-address", "address-not-allowed", []))
        self.start(local=True, names=private["names"])
        self.wiring.routes["10.0.0.5"] = self.fake.port
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.fetcher.wiring.names["portal.test"] = ["10.0.0.9"]  # and the model's flag grants the portal nothing
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="home").outcome, "blocked-address")

    def test_a_mixed_answer_and_a_name_that_moves(self):
        hop = self.start(names={"second.test": [SECOND_IP, "10.0.0.5"]}).post(BODY)
        self.assertEqual((hop.outcome, self.wiring.dials), ("blocked-address", []))
        moving = lambda count: [SECOND_IP] if count == 1 else ["169.254.169.254"]
        self.start(names={"second.test": moving})
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertEqual(self.channel.post(BODY).outcome, "blocked-address")
        self.assertEqual(len(self.fake.requests), 1)

    def test_plain_http_is_for_this_machine(self):
        self.start(tls=False, host="127.0.0.1:9", local=True)
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertEqual(self.fake.requests[0][1]["host"], "127.0.0.1:9")
        self.assertEqual(self.fake.requests[0][1]["x-api-key"], KEY)
        # A name is only known to be this machine once it is resolved.
        self.start(tls=False, local=True)
        self.assertEqual((self.channel.post(BODY).outcome, self.wiring.dials), ("blocked-address", []))
        self.start(tls=False, local=True, names={"second.test": ["127.0.0.1"]})
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.start(tls=False, local=True, names={"second.test": ["127.0.0.1", "10.0.0.5"]})
        self.assertEqual(self.channel.post(BODY).outcome, "blocked-address")

    def test_on_this_machine_a_port_is_a_service_whatever_name_led_to_it(self):
        # The portal is https://portal.test (port 443). A model endpoint on that port at a loopback address is
        # the same listener if the portal's name resolves there too: it is not sent the key.
        self.start(local=True, names={"second.test": ["127.0.0.1"]})
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, self.wiring.dials, self.fake.requests), ("blocked-address",
                                                                                       "address-not-allowed", [], []))
        self.start(local=True, host="second.test:8443", names={"second.test": ["127.0.0.1"]})
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.start(local=True, names={"second.test": ["10.0.0.5"]}, routes={"10.0.0.5": 1})
        self.wiring.routes["10.0.0.5"] = self.fake.port
        self.assertEqual(self.channel.post(BODY).outcome, "answered")  # not loopback: another machine's port 443

    def test_at_most_two_addresses_are_tried(self):
        many = [f"93.184.216.{n}" for n in (50, 51, 52)]
        hop = self.start(names={"second.test": many}).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("error", "connection", False))
        self.assertEqual(self.wiring.dials, many[:2])


class Terminal(Base):
    def closed(self, answer, outcome, reason):
        hop = self.start([answer]).post(BODY)
        self.assertEqual((hop.outcome, hop.body), (outcome, None))
        again = self.channel.post(BODY)
        self.assertEqual((again.outcome, again.detail, again.sent), ("closed", reason, False))
        self.assertEqual(len(self.fake.requests), 1)
        return hop

    def test_a_redirect_is_not_followed(self):
        for code in (301, 302, 303, 307, 308):
            for location in ("https://portal.test/", "https://files.test/v1/messages", "/v1/elsewhere"):
                with self.subTest(code=code, location=location):
                    self.closed(status(code, ("Location", location)), "redirect-refused", "redirected")
                    self.assertEqual(self.portal.hits, [])
                    self.assertEqual(self.wiring.dials, [SECOND_IP])

    def test_an_authentication_failure_ends_the_channel_whatever_its_body_does(self):
        for code in (401, 403):
            with self.subTest(code):
                self.closed(status(code), "auth", "authentication")
        self.closed({"status": 401, "body": b"x" * 10, "declared": 5000}, "auth", "authentication")  # a stalled body
        self.closed({"status": 401, "body": b"x" * 300_000}, "auth", "authentication")
        self.closed({"status": 302, "headers": [("Location", "https://files.test/")], "body": b"x", "declared": 5000},
                    "redirect-refused", "redirected")

    def test_a_status_line_stands_when_its_headers_cannot_be_read(self):
        pad = ("X-Pad", "p" * 70_000)
        self.assertEqual(self.closed({"status": 401, "headers": [pad]}, "auth", "authentication").status, 401)
        self.closed({"status": 403, "headers": [pad]}, "auth", "authentication")
        self.closed({"status": 307, "headers": [pad]}, "redirect-refused", "redirected")
        self.assertEqual(self.wiring.sleeps, [])


class Timing(Base):
    def waits(self):
        return [round(seconds) for seconds in self.wiring.sleeps]

    def test_the_provider_says_how_long(self):
        self.start([status(429, ("Retry-After", "2")), status(503, ("Retry-After", "0")), {}])
        first = self.channel.post(BODY)
        self.assertEqual((first.outcome, first.status, self.wiring.sleeps), ("http-status", 429, []))
        self.assertEqual(self.channel.post(BODY).status, 503)
        self.assertEqual(self.waits(), [2])
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertEqual(self.waits(), [2])  # "0" is an answer too: no wait, and no backoff in its place
        self.assertEqual(set(self.last()["headers"]), {"content-type", "content-length"})

    def test_without_it_the_wait_doubles_and_a_success_ends_it(self):
        self.start([status(529), status(500), status(502), status(504), {}, status(429), {}])
        for _ in range(7):
            self.channel.post(BODY)
        self.assertEqual(self.waits(), [1, 2, 4, 8, 1])
        self.assertAlmostEqual(self.wiring.sleeps[1], 2.0, delta=0.5)

    def test_the_backoff_is_capped(self):
        clock = [1000.0]
        self.start([status(529)], monotonic=lambda: clock[0], limits=ModelLimits(call_seconds=100))
        for _ in range(8):
            self.channel.post(BODY)
            clock[0] += 0.001
        self.assertEqual(self.waits(), [1, 2, 4, 8, 16, 30, 30])

    def test_a_wait_this_client_will_not_make_ends_the_channel(self):
        for value in (["61"], ["Wed, 09 Dec 2026 10:00:00 GMT"], ["1", "1"], ["soon"], ["-1"], ["1.5"], [""], ["0061"]):
            with self.subTest(value):
                hop = self.start([status(429, *[("Retry-After", text) for text in value])]).post(BODY)
                self.assertEqual((hop.outcome, hop.detail), ("rate-limited", "retry-after"))
                self.assertEqual(self.last()["headers"]["retry-after"], "malformed")
                self.assertEqual(self.channel.post(BODY).detail, "rate-limited")
                self.assertEqual(len(self.fake.requests), 1)
        hop = self.start([status(429, ("Retry-After", "60"))]).post(BODY)
        self.assertEqual((hop.outcome, self.last()["headers"]["retry-after"]), ("http-status", "60"))

    def test_a_wait_asked_for_on_another_status_is_kept_and_one_on_a_success_is_not(self):
        self.start([status(400, ("Retry-After", "3")), status(200, ("Retry-After", "50"), body=anthropic_reply("ok")), {}])
        self.assertEqual(self.channel.post(BODY).status, 400)
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertEqual(self.waits(), [3])
        self.start([status(400, ("Retry-After", "tomorrow"))])
        self.assertEqual(self.channel.post(BODY).outcome, "rate-limited")
        self.start([status(400), {}])  # a status that is not retryable and asks for nothing sets no wait
        self.channel.post(BODY), self.channel.post(BODY)
        self.assertEqual(self.wiring.sleeps, [])

    def test_a_wait_is_not_taken_out_of_the_request_that_follows_it(self):
        # The wait is really made here: a request that needs 1 s has its own 2.5 s after waiting 2 s.
        self.start([status(429, ("Retry-After", "2")), {"delay": 1.0}], limits=ModelLimits(call_seconds=2.5))
        self.fetcher._sleep = time.sleep
        self.assertEqual(self.channel.post(BODY).status, 429)
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.status, hop.sent), ("answered", 200, True))

    def test_the_runs_end_still_cuts_a_request_that_waited(self):
        # The run ends between where the request's time ended before (its wait counted) and where it ends now.
        self.start([status(429, ("Retry-After", "1")), {"delay": 2.5}], limits=ModelLimits(call_seconds=2.0))
        self.fetcher._sleep = time.sleep
        started = time.monotonic()
        self.channel.post(BODY)
        hop = self.channel.post(BODY, until=started + 2.5)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("deadline", "run-deadline", True))
        self.assertLess(time.monotonic() - started, 3.2)

    def test_a_request_with_no_time_of_its_own_is_not_charged(self):
        resolved = []
        channel = self.start(names={"second.test": lambda count: resolved.append(1) or [SECOND_IP]}, limits=ModelLimits(call_seconds=0))
        hop = channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("budget", "deadline-before-send", False))
        self.assertEqual((self.fetcher.model_summary()["requests"], resolved), (0, []))

    def test_a_request_cut_at_its_own_deadline_sets_no_wait_for_the_next(self):
        self.start([{"delay": 1.5}, {}], limits=ModelLimits(call_seconds=0.4))
        self.assertEqual(self.channel.post(BODY).outcome, "deadline")
        self.fetcher.model_limits = ModelLimits(call_seconds=5)
        self.assertEqual((self.channel.post(BODY).outcome, self.wiring.sleeps), ("answered", []))

    def test_a_wait_as_long_as_a_request_may_take_is_made(self):
        clock = [1000.0]
        self.start([status(429, ("Retry-After", "5")), {}], monotonic=lambda: clock[0], limits=ModelLimits(call_seconds=5))
        self.channel.post(BODY)
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, self.waits()), ("answered", [5]))

    def test_waking_after_the_run_has_ended_sends_nothing(self):
        clock = [1000.0]
        self.start([status(429, ("Retry-After", "2")), {}], monotonic=lambda: clock[0], limits=ModelLimits(call_seconds=5))
        self.channel.post(BODY)
        self.fetcher._sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds + 10)  # a sleep that overran
        resolved = []
        real = self.fetcher._vetted_addresses
        self.fetcher._vetted_addresses = lambda *args, **kwargs: resolved.append(1) or real(*args, **kwargs)
        hop = self.channel.post(BODY, until=clock[0] + 3)
        self.assertEqual((hop.outcome, hop.detail, hop.sent, resolved, len(self.fake.requests)), ("deadline", "run-deadline", False, [], 1))

    def test_a_wait_that_does_not_fit_the_deadline_sends_nothing(self):
        self.start([status(429, ("Retry-After", "5"))], limits=ModelLimits(call_seconds=2))
        self.channel.post(BODY)
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("budget", "retry-wait", False))
        self.assertEqual((len(self.fake.requests), self.wiring.sleeps), (1, []))
        self.assertEqual(self.channel.post(BODY, until=time.monotonic() + 30).outcome, "budget")  # `until` never extends

    def test_a_wait_that_ends_after_the_run_does_is_the_runs_limit_and_charges_nothing(self):
        self.start([status(429, ("Retry-After", "30"))], limits=ModelLimits(call_seconds=60))
        self.channel.post(BODY)
        used = self.fetcher.model_summary()["requests"]
        for _ in range(3):
            hop = self.channel.post(BODY, until=time.monotonic() + 5)
            self.assertEqual((hop.outcome, hop.detail, hop.sent), ("budget", "run-deadline", False))
        self.assertEqual((self.fetcher.model_summary()["requests"], len(self.fake.requests)), (used, 1))
        # Within the run, a wait longer than one request may take is the provider's pace: said as such, and not charged.
        self.start([status(429, ("Retry-After", "30"))], limits=ModelLimits(call_seconds=10))
        self.channel.post(BODY)
        hop = self.channel.post(BODY, until=time.monotonic() + 500)
        self.assertEqual((hop.outcome, hop.detail, self.fetcher.model_summary()["requests"]), ("budget", "retry-wait", 1))
        for _ in range(3):  # the provider's pace does not spend the cap, however often it is asked
            self.channel.post(BODY)
        self.assertEqual((self.fetcher.model_summary()["requests"], len(self.fake.requests)), (1, 1))

    def test_until_is_an_absolute_end(self):
        self.start()
        hop = self.channel.post(BODY, until=time.monotonic() - 1)
        self.assertEqual((hop.outcome, hop.detail, self.fake.requests), ("budget", "deadline-before-send", []))
        self.start([{"delay": 1.5}])
        started = time.monotonic()
        hop = self.channel.post(BODY, until=started + 0.4)
        self.assertEqual((hop.outcome, hop.sent), ("deadline", True))
        self.assertLess(time.monotonic() - started, 1.3)

    def test_a_failure_with_no_status_backs_off_too(self):
        self.start(routes={SECOND_IP: None})
        del self.wiring.routes[SECOND_IP]
        for _ in range(3):
            hop = self.channel.post(BODY)
            self.assertEqual((hop.outcome, hop.detail, hop.sent), ("error", "connection", False))
        self.assertEqual(self.waits(), [1, 2])
        slow = lambda count: time.sleep(1.0) or [SECOND_IP]
        self.start(names={"second.test": slow}, limits=ModelLimits(call_seconds=0.3))
        hop = self.channel.post(BODY)  # time ran out in the resolver: the deadline's doing, and no backoff
        self.assertEqual((hop.outcome, hop.detail, hop.sent, self.channel.post(BODY).detail), ("deadline", "deadline", False, "deadline"))
        self.assertEqual(self.wiring.sleeps, [])
        self.start(names={"second.test": slow})
        self.assertEqual(self.channel.post(BODY, until=time.monotonic() + 0.3).detail, "run-deadline")
        failing = lambda count: (_ for _ in ()).throw(OSError("no such name"))
        self.start(names={"second.test": failing})
        self.assertEqual([self.channel.post(BODY).detail for _ in range(2)], ["name-resolution"] * 2)
        self.assertEqual(self.waits(), [1])


class Bounds(Base):
    def test_the_request_budget_counts_every_post_that_reaches_it(self):
        self.start([status(529), {}], limits=ModelLimits(max_requests=2))
        self.assertEqual([self.channel.post(BODY).outcome for _ in range(3)], ["http-status", "answered", "budget"])
        self.assertEqual((self.last()["detail"], len(self.fake.requests)), ("request-budget", 2))
        self.start(routes={SECOND_IP: None}, limits=ModelLimits(max_requests=1))
        del self.wiring.routes[SECOND_IP]
        self.assertEqual([self.channel.post(BODY).outcome for _ in range(2)], ["error", "budget"])  # unsent, and charged

    def test_connects_are_counted_dial_by_dial(self):
        two = [SECOND_IP, "93.184.216.60"]
        self.start(names={"second.test": ["93.184.216.61", SECOND_IP]}, limits=ModelLimits(max_connects=1))
        hop = self.channel.post(BODY)  # the first address fails, and there is no connect left for the second
        self.assertEqual((hop.outcome, hop.detail, self.wiring.dials), ("budget", "connect-budget", ["93.184.216.61"]))
        self.assertEqual(self.channel.post(BODY).detail, "connect-budget")
        self.start(names={"second.test": two}, limits=ModelLimits(max_connects=2))
        self.assertEqual([self.channel.post(BODY).outcome for _ in range(3)], ["answered", "answered", "budget"])

    def quick(self, *args, **kwargs):
        """A channel whose single socket operations have 0.3 s, and whose request has 5 s."""
        channel = self.start(*args, limits=ModelLimits(call_seconds=5.0), **kwargs)
        self.fetcher.limits = Limits(hop_timeout=5.0, io_timeout=0.3)
        return channel

    def test_a_reply_is_waited_for_as_long_as_the_request_has(self):
        # A model that is not streaming says nothing until its reply is whole: longer than one socket operation may take.
        for tls in (True, False):
            with self.subTest(tls=tls):
                hop = self.quick([{"delay": 1.0}], tls=tls, **({} if tls else {"local": True, "host": "127.0.0.1", "allow_private": True})).post(BODY)
                self.assertEqual((hop.outcome, hop.status, hop.sent), ("answered", 200, True))
        # A body that pauses between its parts for longer than that is read whole.
        hop = self.quick([{"body": b"x" * 4, "trickle": 0.5}]).post(BODY)
        self.assertEqual((hop.outcome, hop.body), ("answered", b"x" * 4))

    def test_an_error_status_is_not_kept_waiting_by_its_body(self):
        channel = self.quick([{"status": 503, "body": b"x" * 8, "trickle": 1.0}, {}])  # a body that takes 8 s
        started = time.monotonic()
        first = channel.post(BODY)
        self.assertEqual((first.outcome, first.status, first.detail), ("http-status", 503, "status-body-unread"))
        self.assertLess(time.monotonic() - started, 2.0)  # one socket operation's time, not the request's

    def test_headers_that_stall_after_the_status_line_are_not_waited_for(self):
        import socket
        import threading
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        self.addCleanup(server.close)
        held = []

        def serve():
            try:
                conn, _ = server.accept()
                held.append(conn)
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 401 Unauthorized\r\n")  # and no header after it
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(lambda: [conn.close() for conn in held])
        channel = self.quick(tls=False, local=True, host="127.0.0.1", allow_private=True, routes={"127.0.0.1": server.getsockname()[1]})
        started = time.monotonic()
        hop = channel.post(BODY)
        self.assertEqual((hop.outcome, hop.status, hop.detail), ("auth", 401, "authentication"))
        self.assertLess(time.monotonic() - started, 2.0)

    def test_the_deadline_passing_as_the_request_is_written_is_a_deadline(self):
        from unittest import mock
        from opendata_agent_check import fetcher as module
        channel = self.quick([{}])
        real = module._PinnedConnection.endheaders

        def written(conn, *args, **kwargs):
            real(conn, *args, **kwargs)
            self.fetcher._monotonic = lambda: time.monotonic() + 100
        with mock.patch.object(module._PinnedConnection, "endheaders", written):
            hop = channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("deadline", "deadline", True))

    def test_connecting_keeps_the_limit_of_one_socket_operation(self):
        import socket
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(4)  # accepts, and never says a word of TLS
        self.addCleanup(silent.close)
        channel = self.quick(routes={SECOND_IP: silent.getsockname()[1]})
        started = time.monotonic()
        hop = channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("error", "connection", False))
        self.assertLess(time.monotonic() - started, 2.0)

    def test_a_slow_answer_ends_at_the_deadline(self):
        self.start([{"delay": 2.0}], limits=ModelLimits(call_seconds=0.4))
        started = time.monotonic()
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("deadline", "deadline", True))
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_trickle_does_not_outlive_the_deadline(self):
        self.start([{"body": b"x" * 400, "trickle": 0.02}], limits=ModelLimits(call_seconds=0.5))
        started = time.monotonic()
        self.assertEqual(self.channel.post(BODY).outcome, "deadline")
        self.assertLess(time.monotonic() - started, 1.5)
        # With no length declared, a socket the watchdog shut reads as a body that simply ended.
        self.start([{"body": b"x" * 400, "trickle": 0.02, "unframed": True}], limits=ModelLimits(call_seconds=0.5))
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.body), ("deadline", None))
        self.start([{"body": b"x" * 400, "trickle": 0.02, "unframed": True}], limits=ModelLimits(call_seconds=0.5),
                   tls=False, host="127.0.0.1:9", local=True)  # without TLS there is no closing record to miss
        hop = self.channel.post(BODY)
        self.assertEqual((hop.outcome, hop.body), ("deadline", None))
        self.start([{"body": b'{"a": 1}', "unframed": True}])
        self.assertEqual(self.channel.post(BODY).body, b'{"a": 1}')

    def test_sizes(self):
        big = ModelLimits(max_response_bytes=1000)
        hop = self.start([{"body": b"x" * 1000}], limits=big).post(BODY)
        self.assertEqual((hop.outcome, len(hop.body), hop.size), ("answered", 1000, 1000))
        hop = self.start([{"body": b"x" * 1001}], limits=big).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.body), ("too-large", "response-too-large", None))
        hop = self.start([status(400, body=b"e" * 70_000)]).post(BODY)  # an error's body is read to 64 KiB and no further
        self.assertEqual((hop.outcome, hop.status, hop.body), ("http-status", 400, None))
        hop = self.start([status(400, body=b"e" * 65_536)]).post(BODY)
        self.assertEqual(len(hop.body), 65_536)
        hop = self.start([{"headers": [JSON, ("X-Pad", "p" * 70_000)]}]).post(BODY)
        self.assertEqual((hop.outcome, hop.detail), ("error", "malformed-header"))
        self.assertEqual([round(s) for s in (self.channel.post(BODY), self.wiring.sleeps)[1]], [1])

    def test_a_request_too_large_is_never_sent(self):
        self.start()
        for body in (b"x" * (MODEL_BODY_MAX + 1), "text", None):
            hop = self.channel.post(body)
            self.assertEqual((hop.outcome, hop.detail, hop.sent), ("too-large", "request-too-large", False))
        self.assertEqual((self.fake.requests, self.wiring.dials), ([], []))
        self.assertEqual(self.channel.post(b"x" * MODEL_BODY_MAX).outcome, "answered")

    def test_a_body_that_is_not_what_was_declared_or_asked_for(self):
        hop = self.start([{"body": b'{"a": 1}', "declared": 500}]).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.body), ("error", "response", None))
        hop = self.start([{"headers": [JSON, ("Content-Encoding", "gzip")]}]).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.body), ("error", "unexpected-encoding", None))
        hop = self.start([{"headers": [JSON, ("Content-Encoding", "identity")]}]).post(BODY)
        self.assertEqual(hop.outcome, "answered")
        hop = self.start([status(500, ("Content-Encoding", "br"))]).post(BODY)
        self.assertEqual((hop.outcome, hop.status, hop.body), ("http-status", 500, None))
        hop = self.start([status(500, body=b"{}") | {"declared": 400}]).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.body), ("http-status", "status-body-unread", None))
        hop = self.start([{"drop": True}]).post(BODY)
        self.assertEqual((hop.outcome, hop.detail, hop.sent), ("error", "request-unanswered", True))


class Log(Base):
    def test_an_entry_says_where_and_what_happened_and_nothing_a_provider_wrote(self):
        echo = [("Content-Type", f"application/json; key={KEY}"), ("X-Echo", KEY), ("Set-Cookie", f"k={KEY}")]
        self.start([{"headers": echo, "body": {"error": {"message": f"bad key {KEY}"}}, "status": 400}]).post(BODY)
        entry = self.last()
        self.assertEqual((entry["purpose"], entry["method"], entry["url"], entry["origin"], entry["sent"], entry["status"]),
                         ("model", "POST", "https://second.test/model-endpoint", "https://second.test", True, 400))
        self.assertEqual(entry["headers"], {"content-type": "application/json", "content-length": "54"})
        self.assertNotIn(KEY, self.fetcher.log.dumps())
        self.assertNotIn("hello", self.fetcher.log.dumps())  # nor the request's body
        document = json.dumps(Results(self.fetcher, target="https://portal.test/").document())
        self.assertNotIn(KEY, document)
        self.start([{"headers": [("Content-Type", "application/x-" + KEY), ("Content-Length-X", "1")]}]).post(BODY)
        self.assertEqual(self.last()["headers"]["content-type"], "other")
        self.start([{"headers": []}]).post(BODY)
        self.assertNotIn("content-type", self.last()["headers"])

    def test_a_blocked_post_is_logged_as_not_sent(self):
        self.start().post(b"x" * (MODEL_BODY_MAX + 1))
        entry = self.last()
        self.assertEqual((entry["sent"], entry["outcome"], entry["detail"], entry["url"]),
                         (False, "too-large", "request-too-large", "https://second.test/model-endpoint"))

    def test_model_traffic_and_portal_traffic_do_not_stop_each_other(self):
        self.start([status(429, ("Retry-After", "1")), {}])
        self.channel.post(BODY)
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="home").outcome, "fetched")
        self.portal.routes["/limited"] = (429, {"Content-Type": "text/plain", "Retry-After": "30"}, b"slow down")
        self.fetcher.fetch("https://portal.test/limited", purpose="home")
        self.assertEqual(self.fetcher.fetch("https://portal.test/", purpose="home").outcome, "refused-earlier")
        self.assertEqual(self.channel.post(BODY).outcome, "answered")
        self.assertNotIn("https://second.test", self.fetcher.state_summary())


class Gate:
    def __init__(self, allow=10 ** 6):
        self.allow, self.events = allow, []

    def before(self):
        self.events.append("before")
        return self.events.count("before") <= self.allow

    def after(self, sent, usage):
        self.events.append(("after", sent, usage))


SYSTEM = "You answer questions."
TOOLS = [{"name": "fetch", "description": "Fetch a page.", "schema": {"type": "object", "properties": {"url": {"type": "string"}}}}]
TALK = [
    {"role": "user", "text": "How many rows?"},
    {"role": "assistant", "text": "Looking.", "calls": [Call("c1", "fetch", {"url": "/a"}), Call("c2", "fetch", None)]},
    {"role": "tool", "id": "c1", "text": "seven", "error": False},
    {"role": "tool", "id": "c2", "text": "refused", "error": True},
    {"role": "user", "text": "Go on."},
    {"role": "assistant", "text": "", "calls": []},
]


class Adapters(Base):
    def model(self, script=(), provider="anthropic", retries=2, **kwargs):
        self.start(script, provider=provider, **kwargs)
        return providers.PROVIDERS[provider](self.channel, "model-1", retries=retries)

    def sent(self, index=-1):
        return json.loads(self.fake.requests[index][2])

    def test_the_anthropic_request(self):
        self.model([anthropic_reply("7")]).complete(SYSTEM, TALK, TOOLS, 256)
        self.assertEqual(self.sent(), {
            "model": "model-1", "max_tokens": 256, "system": SYSTEM,
            "tools": [{"name": "fetch", "description": "Fetch a page.", "input_schema": TOOLS[0]["schema"]}],
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "How many rows?"}]},
                {"role": "assistant", "content": [{"type": "text", "text": "Looking."},
                                                  {"type": "tool_use", "id": "c1", "name": "fetch", "input": {"url": "/a"}},
                                                  {"type": "tool_use", "id": "c2", "name": "fetch", "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "seven"},
                                             {"type": "tool_result", "tool_use_id": "c2", "content": "refused", "is_error": True},
                                             {"type": "text", "text": "Go on."}]},
                {"role": "assistant", "content": []}]})
        self.model().complete(SYSTEM, TALK[:1], [], 5)
        self.assertNotIn("tools", self.sent())

    def test_the_openai_request(self):
        self.model([openai_reply("7")], provider="openai").complete(SYSTEM, TALK, TOOLS, 256)
        self.assertEqual(self.sent(), {
            "model": "model-1", "max_tokens": 256,
            "tools": [{"type": "function", "function": {"name": "fetch", "description": "Fetch a page.",
                                                        "parameters": TOOLS[0]["schema"]}}],
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": "How many rows?"},
                {"role": "assistant", "content": "Looking.", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "fetch", "arguments": '{"url": "/a"}'}},
                    {"id": "c2", "type": "function", "function": {"name": "fetch", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "seven"},
                {"role": "tool", "tool_call_id": "c2", "content": "refused"},
                {"role": "user", "content": "Go on."},
                {"role": "assistant", "content": None}]})
        self.model([openai_reply("7")], provider="openai").complete(SYSTEM, TALK[:1], [], 5)
        self.assertNotIn("tools", self.sent())

    def test_replies(self):
        calls = [("t1", "fetch", {"url": "/x"}), ("t2", "query_rows", {})]
        reply = self.model([anthropic_reply("Let me look.", calls, stop="tool_use", usage=(120, 30))]).complete(
            SYSTEM, TALK[:1], TOOLS, 256)
        self.assertEqual(reply, Reply("Let me look.", (Call("t1", "fetch", {"url": "/x"}), Call("t2", "query_rows", {})),
                                      (120, 30), "tool", 1))
        reply = self.model([openai_reply("Let me look.", calls, stop="tool_calls", usage=(120, 30))],
                           provider="openai").complete(SYSTEM, TALK[:1], TOOLS, 256)
        self.assertEqual(reply, Reply("Let me look.", (Call("t1", "fetch", {"url": "/x"}), Call("t2", "query_rows", {})),
                                      (120, 30), "tool", 1))
        for provider, make, stops in (("anthropic", anthropic_reply, {"end_turn": "end", "stop_sequence": "end",
                                                                      "max_tokens": "length", "pause_turn": "other"}),
                                      ("openai", openai_reply, {"stop": "end", "length": "length", "content_filter": "other"})):
            for theirs, ours in stops.items():
                reply = self.model([make("x", stop=theirs)], provider=provider).complete(SYSTEM, TALK[:1], [], 9)
                self.assertEqual((reply.stop, reply.text), (ours, "x"), theirs)

    def test_arguments_that_are_not_an_object_are_none_and_other_blocks_are_passed_over(self):
        for written in ("not json", "[1]", '"x"', 7):
            reply = self.model([openai_reply(None, [("t1", "fetch", written)])], provider="openai").complete(
                SYSTEM, TALK[:1], TOOLS, 9)
            self.assertEqual((reply.text, reply.calls), ("", (Call("t1", "fetch", None),)), written)
        document = anthropic_reply("a", [("t1", "fetch", "text")])
        document["content"][:0] = [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "b"}]
        reply = self.model([document]).complete(SYSTEM, TALK[:1], TOOLS, 9)
        self.assertEqual((reply.text, reply.calls), ("ba", (Call("t1", "fetch", None),)))

    def test_usage_that_cannot_be_used_is_none(self):
        for usage in (None, {"input_tokens": "9", "output_tokens": 1}, {"input_tokens": -1, "output_tokens": 1},
                      {"input_tokens": True, "output_tokens": 1}, {"input_tokens": 5}, [], {"input_tokens": 10 ** 9,
                                                                                            "output_tokens": 1}):
            document = anthropic_reply("x", usage=None)
            if usage is not None:
                document["usage"] = usage
            self.assertIsNone(self.model([document]).complete(SYSTEM, TALK[:1], [], 9).usage, usage)
        document = openai_reply("x", usage=None)
        self.assertIsNone(self.model([document], provider="openai").complete(SYSTEM, TALK[:1], [], 9).usage)
        self.assertEqual(self.model([anthropic_reply("x", usage=(0, 0))]).complete(SYSTEM, TALK[:1], [], 9).usage, (0, 0))

    def malformed(self, body, provider="anthropic"):
        model = self.model([{"body": body}], provider=provider)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], TOOLS, 9)
        self.assertEqual((caught.exception.category, caught.exception.attempts, str(caught.exception)),
                         ("malformed", 1, "malformed"))
        self.assertEqual(len(self.fake.requests), 1)  # and it is not asked again

    def test_a_reply_that_is_not_one(self):
        for body in (b"<html>", b"[]", b'"x"', {"content": "text"}, {"content": [{"type": "text"}]}, {"content": [7]}, {},
                     {"content": [{"type": "text", "text": 7}]}, anthropic_reply("x" * 100_001),
                     anthropic_reply("", [(f"t{n}", "fetch", {}) for n in range(17)]),
                     anthropic_reply("", [("t1", "bad name", {})]), anthropic_reply("", [("t1", "n" * 65, {})]),
                     anthropic_reply("", [("", "fetch", {})]), anthropic_reply("", [("a b", "fetch", {})]),
                     anthropic_reply("", [(7, "fetch", {})]), anthropic_reply("", [("i" * 129, "fetch", {})])):
            with self.subTest(body=str(body)[:60]):
                self.malformed(body)
        for body in ({"choices": []}, {"choices": [{}]}, {"choices": [{"message": {"content": 7}}]}, {"choices": {}},
                     {"choices": [{"message": {"content": None, "tool_calls": [{"id": "t1"}]}}]},
                     {"choices": [{"message": {"content": None, "tool_calls": "x"}}]}):
            with self.subTest(body=str(body)[:60]):
                self.malformed(body, provider="openai")
        self.model([anthropic_reply("x" * 100_000, [(f"t{n}", "n" * 64, {}) for n in range(16)])]).complete(
            SYSTEM, TALK[:1], [], 9)

    def test_a_reply_that_holds_the_key_is_not_used(self):
        self.malformed(anthropic_reply(f"your key is {KEY}"))
        self.malformed(anthropic_reply("", [("t1", "fetch", {"url": f"/?k={KEY}"})]))
        self.malformed(json.dumps(anthropic_reply("x")).encode().replace(b'"msg_1"', json.dumps(KEY).encode()))
        escaped = "".join(f"\\u{ord(c):04x}" for c in KEY)
        self.malformed(json.dumps(anthropic_reply("K")).replace('"K"', f'"{escaped}"').encode())
        self.malformed(openai_reply(None, [("t1", "fetch", {"url": KEY})]), provider="openai")
        # Split over two blocks, it is whole in the text that would be used.
        split = anthropic_reply("x")
        split["content"] = [{"type": "text", "text": KEY[:9]}, {"type": "text", "text": KEY[9:]}]
        self.malformed(split)
        # Escaped inside the string that holds a call's arguments, it is whole once they are decoded.
        hidden = json.dumps({"url": "K"}).replace("K", "".join(f"\\u{ord(c):04x}" for c in KEY))
        self.assertNotIn(KEY, json.dumps(openai_reply(None, [("t1", "fetch", hidden)])))
        self.malformed(openai_reply(None, [("t1", "fetch", hidden)]), provider="openai")
        self.malformed(anthropic_reply("", [("t1", "fetch", {KEY: 1})]))
        named = json.dumps(anthropic_reply("", [("t1", "fetch", {"K": 1})])).replace('"K"', f'"{escaped}"')
        self.assertNotIn(KEY, named)
        self.malformed(named.encode())  # as the name of an argument, escaped
        self.malformed(anthropic_reply("", [("t1", "fetch", {"a": [{"b": [KEY[:9] + KEY[9:]]}]})]))
        for provider, make in (("anthropic", anthropic_reply), ("openai", openai_reply)):
            as_id = json.dumps(make("x", [("IDENT", "fetch", {})])).replace("IDENT", escaped)
            self.assertNotIn(KEY, as_id)
            self.malformed(as_id.encode(), provider=provider)  # as a call's id, which goes back in the history
        # Percent-escaped, as a URL would carry it: whoever requested that URL would send the key.
        encoded = "".join(f"%{ord(c):02X}" for c in KEY)
        self.malformed(anthropic_reply("", [("t1", "fetch", {"url": f"/search?q={encoded}"})]))
        partly = KEY[:4] + f"%{ord(KEY[4]):02x}" + KEY[5:]
        self.malformed(anthropic_reply(f"see /x?k={partly}"))
        self.assertTrue(self.channel.holds_key(encoded) and self.channel.holds_key(partly.encode()))
        self.assertTrue(self.channel.holds_key(f"x{KEY}x") and self.channel.holds_key(KEY.encode()))
        self.assertFalse(self.channel.holds_key("sk-test") or self.channel.holds_key(None) or self.channel.holds_key(7))
        self.start([anthropic_reply(f"no key was sent, so {KEY} is only a word")], key=None)
        self.assertIn(KEY, providers.Anthropic(self.channel, "m").complete(SYSTEM, TALK[:1], [], 9).text)

    def test_a_reply_that_could_not_be_sent_back_is_not_used(self):
        lone = json.dumps(anthropic_reply("K")).replace('"K"', '"half \\ud800 of a pair"').encode()
        self.malformed(lone)
        self.malformed(json.dumps(anthropic_reply("", [("t1", "fetch", {"a": "K"})])).replace('"K"', '"\\udfff"').encode())
        for literal in ("NaN", "Infinity", "-Infinity", "1e999"):
            body = json.dumps(anthropic_reply("", [("t1", "fetch", {"a": [0.5, "N"]})])).replace('"N"', literal)
            self.malformed(body.encode())
            self.malformed(openai_reply(None, [("t1", "fetch", '{"a": %s}' % literal)]), provider="openai")
        deep = "x"
        for _ in range(17):
            deep = [deep]
        self.malformed(anthropic_reply("", [("t1", "fetch", {"a": deep})]))
        self.model([anthropic_reply("", [("t1", "fetch", {"a": deep[0][0]})])]).complete(SYSTEM, TALK[:1], TOOLS, 9)

    def failing(self, script, category, requests, attempts=None, **kwargs):
        model = self.model(script, **kwargs)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual((caught.exception.category, len(self.fake.requests), caught.exception.attempts),
                         (category, requests, requests if attempts is None else attempts))
        return model

    def test_categories_and_what_is_never_asked_again(self):
        self.failing([status(401)], "auth", 1)
        self.failing([status(403)], "auth", 1)
        self.failing([status(400)], "bad-request", 1)
        self.failing([status(404)], "bad-request", 1)
        self.failing([status(422)], "bad-request", 1)
        self.failing([status(302, ("Location", "https://files.test/"))], "network", 1)
        self.failing([status(429, ("Retry-After", "600"))], "rate-limit", 1)
        self.failing([{"drop": True}], "network", 1)  # written, and no answer: it may have been run
        self.failing([{"body": b"x" * 2000}], "network", 1, limits=ModelLimits(max_response_bytes=1000))
        self.failing([{"delay": 2.0}], "timeout", 1, limits=ModelLimits(call_seconds=0.3))
        self.failing([{"headers": [JSON, ("Content-Encoding", "gzip")]}], "network", 1)
        self.failing([status(418, ("Retry-After", "1"))], "bad-request", 1)

    def test_what_is_asked_again_and_how_often(self):
        model = self.model([status(429, ("Retry-After", "1")), status(503), anthropic_reply("7")])
        reply = model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual((reply.text, reply.attempts, len(self.fake.requests)), ("7", 3, 3))
        self.assertEqual([round(s) for s in self.wiring.sleeps], [1, 2])
        self.assertEqual(self.fake.requests[0][2], self.fake.requests[2][2])  # the same request each time
        self.failing([status(529)], "overloaded", 3)
        self.failing([status(503)], "overloaded", 1, retries=0)
        # A 500, 502 or 504 can come from a gateway after the model behind it ran: not asked again.
        for code in (500, 502, 504):
            self.failing([status(code), anthropic_reply("7")], "overloaded", 1)
        self.assertEqual([round(s) for s in self.wiring.sleeps], [])
        self.failing([status(429)], "rate-limit", 6, retries=5)
        self.failing([status(503), status(429)], "rate-limit", 3)
        for retries in (-1, 6):
            with self.assertRaises(UrlError):
                self.model(retries=retries)

    def test_a_connection_never_made_is_tried_again_and_billed_for_nothing(self):
        model = self.model(routes={SECOND_IP: None})
        del self.wiring.routes[SECOND_IP]
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual((caught.exception.category, caught.exception.attempts), ("network", 0))
        self.assertEqual(self.outcomes(), [("error", "connection")] * 3)

    def test_a_closed_channel_keeps_its_reason(self):
        model = self.failing([status(401)], "auth", 1)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual((caught.exception.category, caught.exception.attempts, len(self.fake.requests)), ("auth", 0, 1))
        model = self.failing([status(429, ("Retry-After", "600"))], "rate-limit", 1)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual(caught.exception.category, "rate-limit")
        model = self.failing([status(307, ("Location", "/x"))], "network", 1)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual(caught.exception.category, "network")

    def test_the_budget_and_an_oversized_request(self):
        model = self.model(limits=ModelLimits(max_requests=1))
        model.complete(SYSTEM, TALK[:1], [], 9)
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual((caught.exception.category, caught.exception.attempts), ("budget", 0))
        with self.assertRaises(ProviderError) as caught:
            self.model().complete(SYSTEM, [{"role": "user", "text": "x" * (MODEL_BODY_MAX + 1)}], [], 9)
        self.assertEqual((caught.exception.category, self.fake.requests), ("bad-request", []))

    def test_the_gate_is_asked_before_every_request_and_told_how_each_ended(self):
        gate = Gate(allow=1)
        model = self.model([status(529), anthropic_reply("7")])
        with self.assertRaises(ProviderError) as caught:
            model.complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual((caught.exception.category, caught.exception.reason, caught.exception.attempts),
                         ("budget", "gate", 1))
        self.assertEqual((len(self.fake.requests), gate.events), (1, ["before", ("after", True, None), "before"]))
        gate = Gate(allow=0)
        with self.assertRaises(ProviderError) as caught:
            self.model().complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual((caught.exception.attempts, self.fake.requests, gate.events), (0, [], ["before"]))
        # A reply's usage goes to the attempt that produced it; an attempt never written is said to be so.
        gate = Gate()
        self.model([status(503), anthropic_reply("7", usage=(40, 2))]).complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual(gate.events, ["before", ("after", True, None), "before", ("after", True, (40, 2))])
        gate = Gate()
        model = self.model(routes={SECOND_IP: None})
        del self.wiring.routes[SECOND_IP]
        with self.assertRaises(ProviderError):
            model.complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual(gate.events, ["before", ("after", False, None)] * 3)
        gate = Gate()
        with self.assertRaises(ProviderError):
            self.model([{"body": b"<html>"}]).complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual(gate.events, ["before", ("after", True, None)])  # written and answered, with nothing to count
        # A reply that cannot be used was still paid for: what it says it cost is kept.
        for provider, unusable in (("anthropic", {"content": "not blocks", "usage": {"input_tokens": 7000, "output_tokens": 900}}),
                                   ("openai", {"choices": [], "usage": {"prompt_tokens": 7000, "completion_tokens": 900}}),
                                   ("anthropic", anthropic_reply(f"echo {KEY}", usage=(7000, 900)))):
            gate = Gate()
            with self.assertRaises(ProviderError) as caught:
                self.model([{"body": unusable}], provider=provider).complete(SYSTEM, TALK[:1], [], 9, gate=gate)
            self.assertEqual((caught.exception.category, gate.events), ("malformed", ["before", ("after", True, (7000, 900))]))
        # A key of digits sent back as a count is not carried into the record.
        gate = Gate()
        self.start([anthropic_reply("7", usage=(12345678, 5))], key="12345678")
        with self.assertRaises(ProviderError):
            providers.Anthropic(self.channel, "m").complete(SYSTEM, TALK[:1], [], 9, gate=gate)
        self.assertEqual(gate.events[-1], ("after", True, None))

    def test_why_a_request_was_not_made_is_said(self):
        def reason(model, **kwargs):
            with self.assertRaises(ProviderError) as caught:
                model.complete(SYSTEM, TALK[:1], [], 9, **kwargs)
            return caught.exception.category, caught.exception.reason

        self.assertEqual(reason(self.model(), until=time.monotonic() - 1), ("budget", "time"))
        self.assertEqual(self.fake.requests, [])
        # The run's end arriving during a request is the run's limit, not the provider's slowness.
        self.assertEqual(reason(self.model([{"delay": 1.5}]), until=time.monotonic() + 0.4), ("budget", "time"))
        self.assertEqual(reason(self.model([{"delay": 1.5}], limits=ModelLimits(call_seconds=0.4))), ("timeout", None))
        self.assertEqual(reason(self.model([{"delay": 1.5}], limits=ModelLimits(call_seconds=0.4)),
                                until=time.monotonic() + 30), ("timeout", None))
        model = self.model(limits=ModelLimits(max_requests=1))
        model.complete(SYSTEM, TALK[:1], [], 9)
        self.assertEqual(reason(model), ("budget", "requests"))
        model = self.model([status(429, ("Retry-After", "5"))], limits=ModelLimits(call_seconds=2), retries=1)
        self.assertEqual(reason(model), ("budget", "retry-wait"))
        model = self.model(names={"second.test": ["93.184.216.61", SECOND_IP]}, limits=ModelLimits(max_connects=1), retries=0)
        self.assertEqual(reason(model), ("budget", "connects"))
        model = self.model([status(401)])
        self.assertEqual(reason(model), ("auth", None))
        self.assertEqual(reason(model), ("auth", None))
        with self.assertRaises(ValueError):
            ProviderError("budget", 0, "because")

    def test_a_models_name(self):
        self.start()
        for name in ("", "x" * 201, "a\nb", None):
            with self.assertRaises(UrlError):
                providers.Anthropic(self.channel, name)
        with self.assertRaises(ValueError):
            ProviderError("something else")


if __name__ == "__main__":
    unittest.main()
