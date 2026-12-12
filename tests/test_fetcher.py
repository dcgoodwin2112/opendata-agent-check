import gzip
import json
import socket
import time
import unittest
from unittest import mock

from opendata_agent_check import USER_AGENT
from opendata_agent_check.fetcher import MAX_AUTH_ANSWERS, Fetcher, Limits, www_authenticate_only

from .support import PUBLIC_IP, ROBOTS_NONE, SECOND_IP, Portal, Wiring, make_fetcher, closes_what_it_opens, page, redirect, responses_made, tls_files

SECRET = "s3cr3t-Zx9Qv7Lp2"


class Case(unittest.TestCase):
    def portal(self, routes=None, tls=True):
        routes = dict(routes or {})
        routes.setdefault("/robots.txt", ROBOTS_NONE)
        closes_what_it_opens(self)  # whatever the test asks: no response or socket is left for the collector
        portal = Portal(tls=tls, routes=routes)
        self.addCleanup(portal.close)
        return portal


class Basics(Case):
    def test_a_fetcher_is_not_built_for_a_portal_url_with_a_query_or_a_credential(self):
        from opendata_agent_check.fetcher import Fetcher
        from opendata_agent_check.netpolicy import UrlError

        for url in ("https://portal.test/?token=abcdefgh", "https://user:abcdefgh@portal.test/"):
            with self.assertRaises(UrlError) as caught:
                Fetcher(url)
            self.assertIn("the portal URL holds", str(caught.exception))
            self.assertNotIn("abcdefgh", str(caught.exception))

    def test_fetch_sends_the_fixed_client_headers(self):
        portal = self.portal({"/": page(b"hello")})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/", purpose="home")
        self.assertEqual((result.outcome, result.response.status, result.response.body), ("fetched", 200, b"hello"))
        self.assertEqual(portal.paths(), ["/robots.txt", "/"])
        for _, _, headers in portal.hits:
            self.assertEqual(headers["user-agent"], USER_AGENT)
            self.assertEqual(headers["host"], "portal.test")
            self.assertEqual(headers["accept-encoding"], "identity")
            self.assertEqual(headers["connection"], "close")
            self.assertEqual(set(headers), {"host", "user-agent", "accept", "accept-encoding", "connection"})
        self.assertEqual([e["sent"] for e in fetcher.log.entries], [True, True])
        self.assertEqual(result.seqs, [2])

    def test_caller_cannot_set_headers_or_other_methods(self):
        fetcher = make_fetcher(self.portal())
        with self.assertRaises(TypeError):
            fetcher.fetch("https://portal.test/", purpose="x", headers={"User-Agent": "Mozilla/5.0"})
        with self.assertRaises(ValueError):
            fetcher.fetch("https://portal.test/", purpose="x", accept="text/html\r\nUser-Agent: Mozilla/5.0")
        for method in ("POST", "PUT", "DELETE", "get"):
            with self.assertRaises(ValueError):
                fetcher.fetch("https://portal.test/", purpose="x", method=method)
        self.assertEqual(fetcher.wiring.dials, [])

    def test_non_default_port_in_host_header(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": [PUBLIC_IP]}, routes={PUBLIC_IP: portal.port})
        fetcher = make_fetcher(portal, wiring, url="https://portal.test:8443/")
        self.assertEqual(fetcher.fetch("https://portal.test:8443/", purpose="home").outcome, "fetched")
        self.assertEqual(portal.hits[-1][2]["host"], "portal.test:8443")

    def test_plain_http_needs_allow_private(self):
        portal = self.portal({"/": page()}, tls=False)
        fetcher = make_fetcher(portal, url="http://portal.test/")
        result = fetcher.fetch("http://portal.test/", purpose="home")
        self.assertEqual(result.outcome, "blocked-url")
        self.assertEqual((portal.count(), fetcher.wiring.dials, fetcher.wiring.lookups), (0, [], []))
        self.assertEqual(fetcher.log.entries[-1]["sent"], False)

    def test_https_page_redirecting_to_http_is_blocked(self):
        portal = self.portal({"/": redirect("http://portal.test/plain")})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "blocked-url")
        self.assertEqual(portal.count("/plain"), 0)

    def test_size_cap(self):
        portal = self.portal({"/big": page(b"x" * 50000, content_type="text/plain")})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/big", purpose="big", max_bytes=1000)
        self.assertEqual((len(result.response.body), result.response.truncated), (1000, True))
        whole = fetcher.fetch("https://portal.test/big", purpose="big")
        self.assertEqual((len(whole.response.body), whole.response.truncated), (50000, False))
        self.assertEqual(fetcher.log.entries[-2]["truncated"], True)

    def test_max_bytes_cannot_exceed_the_limit(self):
        portal = self.portal({"/big": page(b"x" * 5000, content_type="text/plain")})
        fetcher = make_fetcher(portal, limits=Limits(max_bytes=100, hop_timeout=5, io_timeout=3))
        result = fetcher.fetch("https://portal.test/big", purpose="big", max_bytes=10**9)
        self.assertEqual((len(result.response.body), result.response.truncated), (100, True))

    def test_ranged_get_honoured_and_ignored(self):
        def honour(handler):
            handler.send_response(206)
            handler.send_header("Content-Range", "bytes 0-99/50000")
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.write(b"y" * 100)

        portal = self.portal({"/ranged": honour, "/ignored": page(b"x" * 50000, content_type="text/csv")})
        fetcher = make_fetcher(portal)
        ok = fetcher.fetch("https://portal.test/ranged", purpose="sample", max_bytes=100, ranged=True)
        self.assertEqual((ok.response.status, len(ok.response.body), ok.response.range_honoured, ok.response.truncated),
                         (206, 100, True, False))
        self.assertEqual(portal.hits[-1][2]["range"], "bytes=0-99")
        fallback = fetcher.fetch("https://portal.test/ignored", purpose="sample", max_bytes=100, ranged=True)
        self.assertEqual((fallback.response.status, len(fallback.response.body), fallback.response.range_honoured,
                          fallback.response.truncated), (200, 100, False, True))

    def test_compressed_body_is_decoded_within_the_cap(self):
        bomb = gzip.compress(b"\0" * 20_000_000)
        small = gzip.compress(b"plain text")
        portal = self.portal({
            "/bomb": page(bomb, content_type="text/plain", Content_Encoding="gzip"),
            "/small": page(small, content_type="text/plain", Content_Encoding="gzip"),
        })
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/bomb", purpose="x", max_bytes=10000)
        self.assertEqual((len(result.response.body), result.response.truncated), (10000, True))
        self.assertEqual(fetcher.fetch("https://portal.test/small", purpose="x").response.body, b"plain text")

    def test_a_response_is_closed_with_its_connection_whatever_was_read_of_it(self):
        # http.client keeps no hold on a response that ends with its connection: closing the connection alone left
        # the reader, and the socket under it, open until the response was collected (a ResourceWarning on some versions).
        portal = self.portal({"/big": page(b"x" * 300_000), "/small": page(b"plain"), "/gone": (404, {}, b"no"),
                              "/moved": redirect("https://other.test/")})
        fetcher = make_fetcher(portal)
        made = responses_made(self)
        for path, options in (("/small", {}), ("/big", {"max_bytes": 10}), ("/big", {"method": "HEAD"}), ("/gone", {}), ("/moved", {})):
            fetcher.fetch("https://portal.test" + path, purpose="x", **options)
        self.assertGreaterEqual(len(made), 6)  # robots.txt among them
        self.assertEqual([response.isclosed() for response in made], [True] * len(made))

    def test_decoding_never_holds_more_than_the_cap(self):
        import io
        import tracemalloc

        bomb = gzip.compress(b"\0" * 30_000_000)
        tracemalloc.start()
        try:
            body, truncated, _ = Fetcher._read_body(io.BytesIO(bomb), 10000, {"content-encoding": "gzip"})
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual((len(body), truncated), (10000, True))
        self.assertLess(peak, 2_000_000)

    def test_plain_read_never_holds_more_than_the_cap(self):
        import io
        import tracemalloc

        raw = io.BytesIO(b"x" * 30_000_000)
        tracemalloc.start()
        try:
            body, truncated, _ = Fetcher._read_body(raw, 10000, {})
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual((len(body), truncated), (10000, True))
        self.assertLess(peak, 2_000_000)

    def test_head_reads_no_body(self):
        portal = self.portal({"/": page(b"body")})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/", purpose="x", method="HEAD")
        self.assertEqual((result.outcome, result.response.status, result.response.body), ("fetched", 200, b""))
        self.assertEqual(portal.hits[-1][0], "HEAD")

    def test_pacing_between_requests_to_one_origin(self):
        portal = self.portal({"/a": page(), "/b": page()})
        fetcher = make_fetcher(portal, limits=Limits(min_interval=7.0, hop_timeout=5, io_timeout=3))
        fetcher.fetch("https://portal.test/a", purpose="x")
        fetcher.fetch("https://portal.test/b", purpose="x")
        sleeps = fetcher.wiring.sleeps
        self.assertEqual(len(sleeps), 2)  # before /a (after robots) and before /b; none before robots
        for wait in sleeps:
            self.assertTrue(6.0 < wait <= 7.0, wait)

    def test_budget_counts_every_request_and_hop(self):
        portal = self.portal({"/a": redirect("/b"), "/b": page(), "/c": page()})
        fetcher = make_fetcher(portal, limits=Limits(max_requests=3, hop_timeout=5, io_timeout=3))
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "fetched")  # robots, /a, /b
        result = fetcher.fetch("https://portal.test/c", purpose="x")
        self.assertEqual(result.outcome, "budget")
        self.assertEqual(portal.paths(), ["/robots.txt", "/a", "/b"])
        self.assertEqual(fetcher.log.entries[-1]["sent"], False)
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["requests"], 3)
        self.assertEqual(fetcher.upper_bound(), 3)

    def test_budget_can_run_out_mid_redirect(self):
        portal = self.portal({"/a": redirect("/b"), "/b": page()})
        fetcher = make_fetcher(portal, limits=Limits(max_requests=2, hop_timeout=5, io_timeout=3))
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "budget")
        self.assertEqual(portal.count("/b"), 0)

    def test_at_most_five_redirects(self):
        routes = {f"/r{i}": redirect(f"/r{i + 1}") for i in range(8)}
        routes["/five"] = redirect("/r4")
        routes["/r8"] = page()
        portal = self.portal(routes)
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/r0", purpose="x")
        self.assertEqual(result.outcome, "too-many-redirects")
        self.assertEqual(portal.paths()[1:], ["/r0", "/r1", "/r2", "/r3", "/r4", "/r5"])
        ok = make_fetcher(portal).fetch("https://portal.test/r3", purpose="x")
        self.assertEqual((ok.outcome, ok.response.redirects), ("fetched", 5))

    def test_relative_redirects_resolve_against_the_current_url(self):
        portal = self.portal({"/dir/a": redirect("b?x=1"), "/dir/b": redirect("../c"), "/c": page(b"end")})
        result = make_fetcher(portal).fetch("https://portal.test/dir/a", purpose="x")
        self.assertEqual((result.outcome, result.response.body, result.response.url), ("fetched", b"end", "https://portal.test/c"))
        self.assertEqual(portal.paths()[1:], ["/dir/a", "/dir/b?x=1", "/c"])

    def test_redirect_without_location_is_returned_as_is(self):
        portal = self.portal({"/": (302, {}, b"")})
        result = make_fetcher(portal).fetch("https://portal.test/", purpose="x")
        self.assertEqual((result.outcome, result.response.status), ("fetched", 302))

    def test_equivalent_url_spellings_share_one_origin_state(self):
        portal = self.portal({"/a": page(), "/b": page()})
        fetcher = make_fetcher(portal)
        fetcher.fetch("https://portal.test/a", purpose="x")
        fetcher.fetch("HTTPS://PORTAL.test.:443/b", purpose="x")
        self.assertEqual(portal.paths(), ["/robots.txt", "/a", "/b"])
        self.assertEqual(list(fetcher.state_summary()), ["https://portal.test"])

    def test_malformed_response_is_an_error_and_not_a_refusal(self):
        def garbage(handler):
            handler.wfile.write(b"NOT HTTP AT ALL\r\n\r\n")

        portal = self.portal({"/bad": garbage, "/ok": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/bad", purpose="x").outcome, "error")
        self.assertEqual(fetcher.fetch("https://portal.test/ok", purpose="x").outcome, "fetched")

    def test_unusable_urls_are_blocked_without_a_request(self):
        fetcher = make_fetcher(self.portal())
        for url in ("ftp://portal.test/", "https://portal.test/a b", "https://127.1/", "nonsense"):
            self.assertEqual(fetcher.fetch(url, purpose="x").outcome, "blocked-url", url)
        self.assertEqual(fetcher.wiring.dials, [])

    def test_log_redacts_urls_and_keeps_only_parsed_headers(self):
        portal = self.portal({"/a": page(b"x", Set_Cookie=f"sid={SECRET}", X_Token=SECRET, Server=SECRET)})
        fetcher = make_fetcher(portal)
        fetcher.fetch(f"https://user:{SECRET}@portal.test/a?token={SECRET}&limit=5&resource_id=abc", purpose="x",
                      extra_safe=("resource_id",))
        entry = fetcher.log.entries[-1]
        self.assertEqual(entry["url"], "https://portal.test/a?token=REDACTED&limit=5&resource_id=abc")
        self.assertEqual(entry["headers"], {"content-type": "text/html", "content-length": "1"})
        self.assertNotIn(SECRET, repr(fetcher.log.entries))
        self.assertNotIn("authorization", portal.hits[-1][2])

    def test_extra_safe_does_not_apply_to_redirect_targets(self):
        portal = self.portal({"/a": redirect(f"/b?resource_id={SECRET}"), "/b": page()})
        fetcher = make_fetcher(portal)
        fetcher.fetch("https://portal.test/a?resource_id=abc", purpose="x", extra_safe=("resource_id",))
        urls = [e["url"] for e in fetcher.log.entries]
        self.assertEqual(urls[1:], ["https://portal.test/a?resource_id=abc", "https://portal.test/b?resource_id=REDACTED"])
        self.assertNotIn(SECRET, repr(fetcher.log.entries))


class Deadline(Case):
    LIMITS = Limits(hop_timeout=0.6, io_timeout=0.4)

    def _timed(self, fetcher, path):
        started = time.monotonic()
        result = fetcher.fetch(f"https://portal.test{path}", purpose="x")
        return result, time.monotonic() - started

    def test_slow_headers_are_cut_off_at_the_deadline(self):
        def drip_headers(handler):
            handler.wfile.write(b"HTTP/1.0 200 OK\r\n")
            for i in range(40):
                handler.wfile.write(b"X-Pad-%d: a\r\n" % i)
                handler.wfile.flush()
                time.sleep(0.1)
            handler.wfile.write(b"\r\nbody")

        portal = self.portal({"/slow": drip_headers, "/next": page()})
        fetcher = make_fetcher(portal, limits=self.LIMITS)
        result, elapsed = self._timed(fetcher, "/slow")
        self.assertLess(elapsed, 2.0)
        # A status line arrived but the headers never completed, so the origin stops.
        self.assertEqual(result.outcome, "refused")
        self.assertIn("deadline", fetcher.log.entries[-1]["detail"] + result.detail + repr(fetcher.log.entries))
        self.assertEqual(fetcher.fetch("https://portal.test/next", purpose="x").outcome, "refused-earlier")

    def test_slow_body_is_cut_off_at_the_deadline(self):
        def drip_body(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/plain")
            handler.end_headers()
            for _ in range(40):
                handler.wfile.write(b"a")
                handler.wfile.flush()
                time.sleep(0.1)

        portal = self.portal({"/slow": drip_body})
        result, elapsed = self._timed(make_fetcher(portal, limits=self.LIMITS), "/slow")
        self.assertEqual(result.outcome, "error")
        self.assertIn("deadline", result.detail)
        self.assertLess(elapsed, 2.0)

    def test_slow_plain_http_body_is_an_error_not_a_short_success(self):
        # Without TLS a socket shut at the deadline reads as a clean end of body.
        def drip_body(handler):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/plain")
            handler.end_headers()
            for _ in range(40):
                handler.wfile.write(b"a")
                handler.wfile.flush()
                time.sleep(0.1)

        portal = self.portal({"/slow": drip_body}, tls=False)
        url = f"http://127.0.0.1:{portal.port}/slow"
        fetcher = Fetcher(url, allow_private=True, limits=self.LIMITS, sleep=lambda s: None)
        started = time.monotonic()
        result = fetcher.fetch(url, purpose="x")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(result.outcome, "error")
        self.assertIn("deadline", result.detail)

    def test_silent_server_hits_the_inactivity_timeout(self):
        def silent(handler):
            time.sleep(1.5)

        portal = self.portal({"/silent": silent})
        result, elapsed = self._timed(make_fetcher(portal, limits=self.LIMITS), "/silent")
        self.assertEqual(result.outcome, "error")
        self.assertLess(elapsed, 1.2)

    def test_hung_resolver_is_abandoned_at_the_deadline(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": lambda n: time.sleep(3) or [PUBLIC_IP]})
        started = time.monotonic()
        result = make_fetcher(portal, wiring, limits=self.LIMITS).fetch("https://portal.test/", purpose="x")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(result.outcome, "robots-unreachable")
        self.assertEqual((wiring.dials, portal.count()), ([], 0))


class RobotsHandling(Case):
    def test_disallowed_path_is_not_requested(self):
        portal = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
                              "/private/x": page(), "/open": page()})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/private/x?y=1", purpose="x")
        self.assertEqual(result.outcome, "robots-disallowed")
        self.assertEqual(portal.count("/private/x"), 0)
        self.assertEqual(fetcher.log.entries[-1]["sent"], False)
        self.assertEqual(fetcher.fetch("https://portal.test/open", purpose="x").outcome, "fetched")
        self.assertEqual(portal.count("/robots.txt"), 1)
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["robots"], "rules")

    def test_rules_for_the_tools_own_token(self):
        body = b"User-agent: *\nDisallow:\n\nUser-agent: opendata-agent-check\nDisallow: /\n"
        portal = self.portal({"/robots.txt": page(body, content_type="text/plain"), "/": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(portal.count("/"), 0)

    def test_robots_applies_to_every_redirect_hop(self):
        portal = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
                              "/a": redirect("/private/x"), "/private/x": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(portal.count("/private/x"), 0)

    def test_missing_robots_means_no_rules(self):
        for status in (404, 410, 400):
            portal = self.portal({"/robots.txt": (status, {}, b""), "/": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched", status)
            self.assertEqual(fetcher.state_summary()["https://portal.test"]["robots"], f"none ({status})")

    def test_server_error_on_robots_stops_the_origin(self):
        for status in (500, 502, 503):
            portal = self.portal({"/robots.txt": (status, {}, b""), "/": page(), "/other": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable", status)
            self.assertEqual(fetcher.fetch("https://portal.test/other", purpose="x").outcome, "robots-unreachable")
            self.assertEqual(portal.paths(), ["/robots.txt"])
            self.assertEqual(fetcher.state_summary()["https://portal.test"]["stopped"], "robots-unreachable")

    def test_unreachable_robots_stops_the_origin(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": [PUBLIC_IP]}, routes={PUBLIC_IP: None})
        del wiring.routes[PUBLIC_IP]
        fetcher = Fetcher("https://portal.test/", resolver=wiring.resolver, dial=wiring.dial, sleep=wiring.sleep,
                          limits=Limits(hop_timeout=2, io_timeout=1))
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual((wiring.dials, portal.count()), ([PUBLIC_IP], 0))

    def test_refusal_of_robots_stops_the_origin(self):
        cases = {
            "403": (403, {}, b""),
            "401": (401, {}, b""),
            "429": (429, {}, b""),
            "retry-after": (200, {"Retry-After": "60", "Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"),
            "challenge": page(b"<html><iframe src='/_Incapsula_Resource?x'></iframe></html>"),
        }
        for name, route in cases.items():
            portal = self.portal({"/robots.txt": route, "/": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "refused-earlier", name)
            self.assertEqual(portal.paths(), ["/robots.txt"], name)
            self.assertEqual(fetcher.state_summary()["https://portal.test"]["robots"], "refused", name)

    def test_same_origin_robots_redirect_is_followed_and_its_rules_apply(self):
        portal = self.portal({"/robots.txt": redirect("/real-robots.txt"),
                              "/real-robots.txt": page(b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
                              "/private": page(), "/open": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(fetcher.fetch("https://portal.test/open", purpose="x").outcome, "fetched")
        self.assertEqual(portal.paths(), ["/robots.txt", "/real-robots.txt", "/open"])

    def test_off_origin_robots_redirect_stops_the_origin(self):
        other = self.portal({"/robots.txt": page(b"", content_type="text/plain")})
        portal = self.portal({"/robots.txt": redirect("https://second.test/robots.txt"), "/": page()})
        wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(portal, wiring)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual((portal.paths(), other.count()), (["/robots.txt"], 0))
        self.assertNotIn("second.test", wiring.lookups)

    def test_robots_redirect_loop_stops_the_origin(self):
        portal = self.portal({"/robots.txt": redirect("/robots.txt"), "/": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(portal.count("/"), 0)
        self.assertEqual(portal.count("/robots.txt"), 6)

    def test_robots_redirect_to_an_allowed_origin_applies_to_the_asking_origin(self):
        other = self.portal({"/shared-robots.txt": page(b"User-agent: *\nDisallow: /private\n", content_type="text/plain")})
        portal = self.portal({"/robots.txt": redirect("https://files.test/shared-robots.txt"), "/private": page(), "/open": page()})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(fetcher.fetch("https://portal.test/open", purpose="x").outcome, "fetched")
        # files.test's own robots.txt is read before anything else is requested from it.
        self.assertEqual(other.paths(), ["/robots.txt", "/shared-robots.txt"])

    def test_oversized_robots_is_cut_at_the_parser_limit(self):
        body = b"User-agent: *\nDisallow: /kept\n" + b"# pad\n" * 90000 + b"Disallow: /beyond\n"
        portal = self.portal({"/robots.txt": page(body, content_type="text/plain"), "/kept": page(), "/beyond": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/kept", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(fetcher.log.entries[0]["bytes"], 500 * 1024)
        self.assertEqual(fetcher.log.entries[0]["truncated"], True)


REFUSALS = {
    "403": (403, {}, b"denied"),
    "401": (401, {"WWW-Authenticate": "Basic"}, b""),
    "429": (429, {}, b"slow down"),
    "retry-after-200": page(b"ok", Retry_After="5"),
    "retry-after-503": (503, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, b""),
    "retry-after-malformed": page(b"ok", Retry_After=f"soon {SECRET}"),
    "retry-after-redirect": redirect("/elsewhere", Retry_After="1"),
    "cf-mitigated": page(b"<html>checking</html>", status=200, CF_Mitigated="challenge"),
    "aws-waf": (202, {"x-amzn-waf-action": "challenge", "Content-Type": "text/html"}, b""),
    "cloudflare-body": page(b"<html><title>Just a moment...</title></html>", status=503),
    "datadome-body": page(b"<html><script src='https://ct.captcha-delivery.com/c.js'></script></html>", status=405),
    "incapsula-200": page(b"<html><iframe src='/_Incapsula_Resource?SWUDNSAI=1'></iframe></html>"),
}


class Refusals(Case):
    def _assert_latched(self, name, method="GET"):
        portal = self.portal({"/blocked": REFUSALS[name], "/elsewhere": page(), "/other": page()})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/blocked", purpose="x", method=method)
        self.assertEqual(result.outcome, "refused", name)
        hits = portal.count()
        for path in ("/other", "/blocked", "/elsewhere"):
            later = fetcher.fetch(f"https://portal.test{path}", purpose="x")
            self.assertEqual(later.outcome, "refused-earlier", name)
        self.assertEqual(portal.count(), hits, f"{name}: a request followed the refusal")
        self.assertEqual(portal.paths(), ["/robots.txt", "/blocked"], name)
        self.assertEqual([e["sent"] for e in fetcher.log.entries[-3:]], [False, False, False])
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["stopped"], "refused-earlier")
        self.assertNotIn(SECRET, repr(fetcher.log.entries) + repr(fetcher.state_summary()) + result.detail)
        return fetcher

    def test_403_latches_origin(self):
        self._assert_latched("403")

    def test_401_latches_origin(self):
        self._assert_latched("401")

    def test_429_latches_origin(self):
        self._assert_latched("429")

    def test_retry_after_any_status_latches_origin(self):
        for name in ("retry-after-200", "retry-after-503", "retry-after-redirect"):
            self._assert_latched(name)
        fetcher = self._assert_latched("retry-after-malformed")
        self.assertEqual(fetcher.log.entries[1]["headers"]["retry-after"], "malformed")

    def test_challenge_latches_origin(self):
        for name in ("cf-mitigated", "aws-waf", "cloudflare-body", "datadome-body", "incapsula-200"):
            self._assert_latched(name)

    def test_header_signals_latch_on_head(self):
        for name in ("403", "retry-after-200", "cf-mitigated", "aws-waf"):
            self._assert_latched(name, method="HEAD")

    def test_refusal_latches_even_when_the_body_fails(self):
        def cut_short(handler):
            handler.send_response(429)
            handler.send_header("Content-Length", "1000")
            handler.end_headers()
            handler.wfile.write(b"partial")

        def stalls(handler):
            handler.send_response(200)
            handler.send_header("Retry-After", "30")
            handler.send_header("Content-Length", "1000")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(1.5)

        for route in (cut_short, stalls):
            portal = self.portal({"/blocked": route, "/other": page()})
            fetcher = make_fetcher(portal, limits=Limits(hop_timeout=0.6, io_timeout=0.4))
            self.assertEqual(fetcher.fetch("https://portal.test/blocked", purpose="x").outcome, "refused")
            self.assertEqual(fetcher.fetch("https://portal.test/other", purpose="x").outcome, "refused-earlier")
            self.assertEqual(portal.paths(), ["/robots.txt", "/blocked"])

    def test_ordinary_pages_do_not_latch(self):
        script = b"<script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script>"
        pages = {
            "/mentions": page(b"<html><title>Just a moment...</title>" + script + b"px-captcha captcha-delivery.com</html>"),
            "/large-incapsula": page(b"<html>" + b"x" * 5000 + b"<script src='/_Incapsula_Resource?x=1'></script></html>"),
            "/plain-404": page(b"<html>not here</html>", status=404),
            "/json-503": (503, {"Content-Type": "application/json"}, b'{"title": "<title>just a moment"}'),
            "/redirect-with-marker": (302, {"Location": "/mentions", "Content-Type": "text/html"}, b"<title>Just a moment"),
        }
        portal = self.portal(pages)
        fetcher = make_fetcher(portal)
        for path in pages:
            self.assertEqual(fetcher.fetch(f"https://portal.test{path}", purpose="x").outcome, "fetched", path)
        self.assertIsNone(fetcher.state_summary()["https://portal.test"]["stopped"])

    def test_refusal_stops_only_its_own_origin(self):
        other = self.portal({"/file": page(b"data")})
        portal = self.portal({"/blocked": REFUSALS["403"]})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/blocked", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://files.test/file", purpose="x").outcome, "fetched")


class RedirectPolicy(Case):
    def test_off_origin_redirect_not_followed(self):
        other = self.portal({"/landing": page()})
        portal = self.portal({"/": redirect("https://second.test/landing")})
        wiring = Wiring(names={"second.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(portal, wiring)
        result = fetcher.fetch("https://portal.test/", purpose="home")
        self.assertEqual(result.outcome, "off-origin")
        self.assertEqual(other.count(), 0)
        self.assertEqual(set(wiring.dials), {PUBLIC_IP})
        self.assertNotIn("second.test", wiring.lookups)
        self.assertEqual((fetcher.log.entries[-1]["sent"], fetcher.log.entries[-1]["url"]), (False, "https://second.test/landing"))

    def test_other_port_or_scheme_is_another_origin(self):
        portal = self.portal({"/a": redirect("https://portal.test:8443/x"), "/x": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "off-origin")
        self.assertEqual(portal.count("/x"), 0)

    def test_redirect_to_allowed_origin_is_followed_under_that_origins_robots(self):
        other = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /closed\n", content_type="text/plain"),
                             "/open": page(b"file"), "/closed": page()})
        portal = self.portal({"/a": redirect("https://files.test/open"), "/b": redirect("https://files.test/closed")})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").response.body, b"file")
        self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(other.paths(), ["/robots.txt", "/open"])
        self.assertEqual(fetcher.upper_bound(), 120)

    def test_redirect_to_private_address_blocked(self):
        # The private origin is allow-listed, so only the address policy can stop this.
        internal = self.portal({"/admin": page(b"internal")})
        portal = self.portal({"/": redirect("https://internal.test/admin")})
        wiring = Wiring(names={"internal.test": ["10.0.0.5"]}, routes={"10.0.0.5": internal.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://internal.test"])
        result = fetcher.fetch("https://portal.test/", purpose="home")
        self.assertEqual(result.outcome, "blocked-address")
        self.assertEqual(internal.count(), 0)
        self.assertNotIn("10.0.0.5", wiring.dials)
        self.assertEqual(fetcher.log.entries[-1]["sent"], False)

    def test_redirect_to_ip_literal_metadata_blocked(self):
        internal = self.portal({"/latest/meta-data": page(b"keys")})
        portal = self.portal({"/": redirect("https://169.254.169.254/latest/meta-data")})
        off = make_fetcher(portal, Wiring(routes={"169.254.169.254": internal.port}))
        self.assertEqual(off.fetch("https://portal.test/", purpose="home").outcome, "off-origin")
        wiring = Wiring(routes={"169.254.169.254": internal.port})
        listed = make_fetcher(portal, wiring, allow_origins=["https://169.254.169.254"])
        self.assertEqual(listed.fetch("https://portal.test/", purpose="home").outcome, "blocked-address")
        self.assertEqual(internal.count(), 0)
        self.assertNotIn("169.254.169.254", wiring.dials + off.wiring.dials)

    def test_unusable_location_is_blocked(self):
        for location in ("https://user:pw@", "ftp://portal.test/x", "https://portal.test:99999/", "https://exa mple/"):
            portal = self.portal({"/": redirect(location)})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "blocked-url", location)
            self.assertEqual(portal.paths(), ["/robots.txt", "/"])

    def test_userinfo_in_location_is_never_sent(self):
        portal = self.portal({"/": redirect(f"https://user:{SECRET}@portal.test/next"), "/next": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "fetched")
        self.assertNotIn("authorization", portal.hits[-1][2])
        self.assertNotIn(SECRET, repr(fetcher.log.entries))


class ReviewRegressions(Case):
    """Cases raised by the stage review, each reproduced before the fix."""

    def test_repeated_location_headers_are_rejected_and_not_logged(self):
        def two_locations(handler):
            handler.send_response(302)
            handler.send_header("Location", "/next")
            handler.send_header("Location", f"https://user:{SECRET}@portal.test/other")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        portal = self.portal({"/": two_locations, "/next": page(), "/other": page()})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/", purpose="x")
        self.assertEqual(result.outcome, "blocked-url")
        self.assertEqual(portal.paths(), ["/robots.txt", "/"])
        self.assertNotIn(SECRET, repr(fetcher.log.entries) + result.detail)
        self.assertIn("more than one Location", result.detail)
        self.assertNotIn("location", fetcher.log.entries[1]["headers"])

    def test_malformed_location_is_blocked_not_raised(self):
        for location in ("https://[bad", "//[::1", "https://[::1]:x/"):
            portal = self.portal({"/": redirect(location)})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "blocked-url", location)
        routes = {f"/r{i}": redirect(f"/r{i + 1}") for i in range(5)}
        routes["/r5"] = redirect("https://[bad")
        fetcher = make_fetcher(self.portal(routes))
        self.assertIn(fetcher.fetch("https://portal.test/r0", purpose="x").outcome, ("too-many-redirects", "blocked-url"))

    def test_short_robots_body_stops_the_origin(self):
        def cut_short(handler):
            body = b"User-agent: *\nAllow: /public\nDisallow: /private\n"
            handler.send_response(200)
            handler.send_header("Content-Type", "text/plain")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body[:30])

        portal = self.portal({"/robots.txt": cut_short, "/private": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(portal.count("/private"), 0)

    def test_short_page_body_is_an_error(self):
        def cut_short(handler):
            handler.send_response(200)
            handler.send_header("Content-Length", "1000")
            handler.end_headers()
            handler.wfile.write(b"partial")

        portal = self.portal({"/": cut_short})
        self.assertEqual(make_fetcher(portal).fetch("https://portal.test/", purpose="x").outcome, "error")

    def test_every_gzip_member_of_robots_is_read(self):
        body = gzip.compress(b"User-agent: *\nAllow: /public\n") + gzip.compress(b"Disallow: /private\n")
        portal = self.portal({"/robots.txt": page(body, content_type="text/plain", Content_Encoding="gzip"),
                              "/private": page(), "/public": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(fetcher.fetch("https://portal.test/public", purpose="x").outcome, "fetched")

    def test_incomplete_compressed_robots_stops_the_origin(self):
        body = gzip.compress(b"User-agent: *\nAllow: /public\n" + b"# pad\n" * 500 + b"Disallow: /private\n")[:-40]
        portal = self.portal({"/robots.txt": page(body, content_type="text/plain", Content_Encoding="gzip"), "/private": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(portal.count("/private"), 0)

    def test_unreachable_candidates_do_not_outlast_the_deadline(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": [f"93.184.216.{n}" for n in range(40, 48)]})

        def black_hole(address, port, timeout):
            wiring.dials.append(address)
            time.sleep(timeout)
            raise TimeoutError("timed out")

        fetcher = Fetcher("https://portal.test/", resolver=wiring.resolver, dial=black_hole, sleep=wiring.sleep,
                          limits=Limits(hop_timeout=0.6, io_timeout=0.25))
        started = time.monotonic()
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertLess(time.monotonic() - started, 1.2)
        self.assertLessEqual(len(wiring.dials), 3)

    def test_stalled_tls_handshake_is_cut_off_at_the_deadline(self):
        def silent(handler):
            time.sleep(3)

        # A plain server that never answers the TLS hello; the inactivity timeout is long.
        portal = self.portal({}, tls=False)
        portal.server.RequestHandlerClass = type("Silent", (portal.server.RequestHandlerClass,), {"handle": silent})
        fetcher = make_fetcher(portal, limits=Limits(hop_timeout=0.5, io_timeout=10))
        started = time.monotonic()
        result = fetcher.fetch("https://portal.test/", purpose="x")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(result.outcome, "robots-unreachable")
        self.assertIn("deadline", fetcher.log.entries[0]["detail"])


class PlanConformance(Case):
    """Deviations found by the plan-versus-code check, each reproduced before the fix."""

    def test_undecodable_robots_coding_stops_the_origin(self):
        inner = gzip.compress(b"User-agent: *\nDisallow: /private\n")
        for coding, body in (("gzip, gzip", gzip.compress(inner)), ("br", b"\x8b\x03\x80not really brotli"), ("zstd", b"x")):
            portal = self.portal({"/robots.txt": page(body, content_type="text/plain", Content_Encoding=coding), "/private": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "robots-unreachable", coding)
            self.assertEqual(portal.count("/private"), 0, coding)

    def test_undecodable_page_coding_is_flagged_not_decoded(self):
        portal = self.portal({"/a": page(b"\x00raw", Content_Encoding="br"), "/b": page(b"plain", Content_Encoding="identity")})
        fetcher = make_fetcher(portal)
        a = fetcher.fetch("https://portal.test/a", purpose="x").response
        b = fetcher.fetch("https://portal.test/b", purpose="x").response
        self.assertEqual((a.undecoded, a.body, b.undecoded, b.body), (True, b"\x00raw", False, b"plain"))

    def test_repeated_challenge_headers_latch(self):
        def twice(name, value):
            def handler(h):
                h.send_response(200)
                h.send_header(name, value)
                h.send_header(name, value)
                h.send_header("Content-Length", "0")
                h.end_headers()
            return handler

        for name, value in (("CF-Mitigated", "challenge"), ("x-amzn-waf-action", "captcha")):
            portal = self.portal({"/blocked": twice(name, value), "/other": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/blocked", purpose="x").outcome, "refused", name)
            self.assertEqual(fetcher.fetch("https://portal.test/other", purpose="x").outcome, "refused-earlier", name)
            self.assertEqual(portal.count("/other"), 0)

    def test_small_page_that_only_names_the_marker_does_not_latch(self):
        portal = self.portal({"/doc": page(b"<p>Blocked pages embed _Incapsula_Resource in an iframe.</p>"),
                              "/example": page(b"<pre>&lt;script src=\"/_Incapsula_Resource?x\"&gt;&lt;/script&gt;</pre>"),
                              "/inert": page(b"<div data-src=\"/_Incapsula_Resource\"></div><script data-src='/_Incapsula_Resource'></script><img src='/docs/_Incapsula_Resource.png'>"),
                              "/srcdoc": page(b"<iframe srcdoc='<p>hi</p>' src='/_Incapsula_Resource'></iframe>"),
                              "/fragment": page(b"<iframe src='/docs/waf.html#_Incapsula_Resource'></iframe>"),
                              "/comment": page(b"<!-- <script src=\"/_Incapsula_Resource\"></script> -->"),
                              "/quoted": page(b"<iframe title=\"a > b\" SRC='/_Incapsula_Resource?x=1'></iframe>"),
                              "/real": page(b"<html><script src=\"/_Incapsula_Resource?SWJIYLWA=1\"></script></html>")})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/doc", purpose="x").outcome, "fetched")
        for path in ("/example", "/inert", "/comment", "/srcdoc", "/fragment"):
            self.assertEqual(fetcher.fetch(f"https://portal.test{path}", purpose="x").outcome, "fetched", path)
        self.assertEqual(make_fetcher(portal).fetch("https://portal.test/quoted", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://portal.test/real", purpose="x").outcome, "refused")

    def test_robots_redirect_blocked_by_address_is_robots_unreachable(self):
        internal = self.portal({"/robots.txt": page(b"", content_type="text/plain")})
        portal = self.portal({"/robots.txt": redirect("https://internal.test/robots.txt"), "/": page()})
        wiring = Wiring(names={"internal.test": ["10.0.0.5"]}, routes={"10.0.0.5": internal.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://internal.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        summary = fetcher.state_summary()
        self.assertEqual(summary["https://portal.test"]["stopped"], "robots-unreachable")
        self.assertEqual((portal.paths(), internal.count()), (["/robots.txt"], 0))
        self.assertNotIn("10.0.0.5", wiring.dials)

    def test_failed_dial_is_not_logged_as_sent(self):
        wiring = Wiring(names={"portal.test": [PUBLIC_IP]})
        fetcher = Fetcher("https://portal.test/", resolver=wiring.resolver, dial=wiring.dial, sleep=wiring.sleep)
        fetcher.fetch("https://portal.test/", purpose="x")
        entry = fetcher.log.entries[0]
        self.assertEqual((entry["sent"], entry["outcome"], entry["address"]), (False, "error", None))
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["requests"], 1)  # the attempt still used budget

    def test_free_text_location_is_redacted_in_the_log(self):
        portal = self.portal({"/": redirect(f"invalid redirect token={SECRET}")})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "blocked-url")
        self.assertNotIn(SECRET, repr(fetcher.log.entries))


class PhaseEndReviews(Case):
    """Cases from the cold read and the adversarial pass, each reproduced before the fix."""

    def test_negative_chunk_size_cannot_get_past_the_size_cap(self):
        import tracemalloc

        def hostile(handler):
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n")
            block = b"\0" * (1024 * 1024)
            try:
                for _ in range(80):
                    handler.wfile.write(block)
            except OSError:
                pass

        portal = self.portal({"/big": hostile})
        fetcher = make_fetcher(portal, limits=Limits(max_bytes=1000, hop_timeout=20, io_timeout=10))
        fetcher.fetch("https://portal.test/robots.txt", purpose="warm")
        tracemalloc.start()
        try:
            result = fetcher.fetch("https://portal.test/big", purpose="x")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(result.outcome, "error")
        self.assertLess(peak, 20_000_000)

    def test_refusal_latches_when_headers_cannot_be_parsed(self):
        def too_many_headers(status, extra=()):
            def handler(h):
                h.send_response(status)
                for name, value in extra:
                    h.send_header(name, value)
                for n in range(101):
                    h.send_header(f"X-Pad-{n}", "a")
                h.send_header("Content-Length", "0")
                h.end_headers()
            return handler

        for status, extra in ((429, [("Retry-After", "3600")]), (403, []), (200, [("Retry-After", "60")])):
            portal = self.portal({"/a": too_many_headers(status, extra), "/b": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused", status)
            self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier", status)
            self.assertEqual(portal.paths(), ["/robots.txt", "/a"], status)

    def test_challenge_latches_when_its_body_is_cut_short(self):
        def cut_short(handler):
            handler.send_response(503)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Content-Length", "100000")
            handler.end_headers()
            handler.wfile.write(b"<html><title>Just a moment...</title>")

        portal = self.portal({"/a": cut_short, "/b": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier")
        self.assertEqual(portal.count("/b"), 0)

    def test_robots_redirect_to_another_origin_obeys_that_origins_robots(self):
        files = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /private\n", content_type="text/plain"),
                             "/private/export": page(b"User-agent: *\nAllow: /\n", content_type="text/plain")})
        portal = self.portal({"/robots.txt": redirect("https://files.test/private/export"), "/": page()})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(files.paths(), ["/robots.txt"])
        self.assertEqual(portal.paths(), ["/robots.txt"])

    def test_robots_redirect_cycle_between_origins_terminates(self):
        files = self.portal({"/robots.txt": redirect("https://portal.test/robots.txt")})
        portal = self.portal({"/robots.txt": redirect("https://files.test/shared.txt"), "/": page()})
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: files.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="x").outcome, "robots-unreachable")
        self.assertEqual(files.count("/shared.txt"), 0)
        self.assertLessEqual(portal.count() + files.count(), 4)

    def test_status_line_text_is_never_written(self):
        def garbage(handler):
            handler.wfile.write(b"<html>notice: visit www.evil.test/login the db passphrase is hunter2-Q8x7</html>\r\n\r\n")

        portal = self.portal({"/bad": garbage})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/bad", purpose="x")
        written = repr(fetcher.log.entries) + result.detail
        self.assertEqual(result.outcome, "error")
        self.assertNotIn("hunter2", written)
        self.assertNotIn("evil.test", written)
        self.assertIn("BadStatusLine", written)

    def test_backslash_location_does_not_leak_userinfo(self):
        portal = self.portal({"/": redirect(f"https:\\\\admin:{SECRET}@internal.test/")})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/", purpose="x")
        self.assertEqual(result.outcome, "blocked-url")
        self.assertIn("backslash", result.detail)
        self.assertEqual(fetcher.log.entries[-1]["url"], "[redirect target]")
        self.assertNotIn(SECRET, repr(fetcher.log.entries))

    def test_proxy_settings_in_the_environment_are_not_used(self):
        import os

        portal = self.portal({"/": page(b"direct")})
        proxies = {name: "http://127.0.0.1:9" for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy")}
        with mock.patch.dict(os.environ, proxies):
            result = make_fetcher(portal).fetch("https://portal.test/", purpose="x")
        self.assertEqual((result.outcome, result.response.body), ("fetched", b"direct"))


def raw(*chunks, close=True):
    """A route that writes exact bytes to the socket."""
    def handler(h):
        for chunk in chunks:
            h.wfile.write(chunk)
            h.wfile.flush()
    return handler


class SecondAudit(Case):
    """Cases from the second audit, each reproduced before the fix."""

    def test_malformed_header_line_stops_the_origin(self):
        robots = gzip.compress(b"User-agent: *\nDisallow: /\n")
        portal = self.portal({
            "/robots.txt": raw(b"HTTP/1.1 200 OK\r\nX Bad Header\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n" % len(robots), robots),
            "/private": page(),
        })
        fetcher = make_fetcher(portal)
        self.assertNotEqual(fetcher.fetch("https://portal.test/private", purpose="x").outcome, "fetched")
        self.assertEqual(portal.count("/private"), 0)

        portal = self.portal({"/a": raw(b"HTTP/1.1 200 OK\r\nX Bad Header\r\nRetry-After: 120\r\nContent-Length: 2\r\n\r\nok"), "/b": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier")
        self.assertEqual(portal.count("/b"), 0)

    def test_headers_cut_off_by_a_clean_close_stop_the_origin(self):
        cases = {
            "robots 404": {"/robots.txt": raw(b"HTTP/1.1 404 Not Found\r\nServer: x\r\n"), "/page": page()},
            "robots 404, status line only": {"/robots.txt": raw(b"HTTP/1.1 404 Not Found\r\n"), "/page": page()},
        }
        for name, routes in cases.items():
            portal = self.portal(routes)
            fetcher = make_fetcher(portal)
            self.assertNotEqual(fetcher.fetch("https://portal.test/page", purpose="x").outcome, "fetched", name)
            self.assertEqual(portal.paths(), ["/robots.txt"], name)
        portal = self.portal({"/a": raw(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"), "/b": page()})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier")

    def test_interim_response_cut_off_stops_the_origin(self):
        for name, data in (("mid headers", b"HTTP/1.1 100 Continue\r\nX-A: 1\r\n"), ("after the interim", b"HTTP/1.1 100 Continue\r\n\r\n"),
                           ("after early hints", b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n")):
            portal = self.portal({"/a": raw(data), "/b": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused", name)
            self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier", name)
        portal = self.portal({"/a": raw(b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")})
        self.assertEqual(make_fetcher(portal).fetch("https://portal.test/a", purpose="x").response.body, b"ok")

    def test_response_with_no_headers_at_all_is_still_a_response(self):
        portal = self.portal({"/a": raw(b"HTTP/1.0 200 OK\r\n\r\nbody")})
        result = make_fetcher(portal).fetch("https://portal.test/a", purpose="x")
        self.assertEqual((result.outcome, result.response.body), ("fetched", b"body"))

    def test_multipart_content_type_is_not_a_header_defect(self):
        portal = self.portal({"/a": page(b"--x--", content_type="multipart/mixed")})
        self.assertEqual(make_fetcher(portal).fetch("https://portal.test/a", purpose="x").outcome, "fetched")

    def test_interim_responses_are_skipped(self):
        hints = b"HTTP/1.1 103 Early Hints\r\nLink: </s.css>; rel=preload\r\n\r\n"
        portal = self.portal({
            "/ok": raw(hints, hints, b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"),
            "/no": raw(hints, b"HTTP/1.1 403 Forbidden\r\nContent-Length: 2\r\n\r\nno"),
            "/other": page(),
        })
        fetcher = make_fetcher(portal)
        ok = fetcher.fetch("https://portal.test/ok", purpose="x")
        self.assertEqual((ok.outcome, ok.response.status, ok.response.body), ("fetched", 200, b"ok"))
        self.assertEqual(fetcher.fetch("https://portal.test/no", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch("https://portal.test/other", purpose="x").outcome, "refused-earlier")

    def test_endless_interim_responses_and_protocol_switch_are_errors(self):
        hints = b"HTTP/1.1 103 Early Hints\r\n\r\n"
        portal = self.portal({"/loop": raw(hints * 50), "/switch": raw(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: x\r\n\r\n")})
        fetcher = make_fetcher(portal)
        for path in ("/loop", "/switch"):
            self.assertEqual(fetcher.fetch(f"https://portal.test{path}", purpose="x").outcome, "error", path)

    def test_cut_off_chunked_challenge_latches(self):
        head = b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n"
        marker = b"<html><title>Just a moment...</title>"
        cases = {
            "cut inside a chunk": raw(head, b"2000\r\n" + marker),
            "cut after a chunk": raw(head, b"%x\r\n" % len(marker) + marker + b"\r\n", b"2000\r\nmore"),
        }
        for name, route in cases.items():
            portal = self.portal({"/a": route, "/b": page()})
            fetcher = make_fetcher(portal)
            self.assertEqual(fetcher.fetch("https://portal.test/a", purpose="x").outcome, "refused", name)
            self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "refused-earlier", name)

    def test_refusal_status_then_reset_latches_but_a_plain_reset_does_not(self):
        import struct

        def reset_after(data):
            def handler(h):
                h.wfile.write(data)
                h.wfile.flush()
                time.sleep(0.2)
                h.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                h.connection.close()
            return handler

        portal = self.portal({"/a": reset_after(b"HTTP/1.1 403 Forbidden\r\nServer: x\r\n"), "/b": page()}, tls=False)
        base = f"http://127.0.0.1:{portal.port}"
        fetcher = Fetcher(base + "/", allow_private=True, sleep=lambda s: None, limits=Limits(hop_timeout=3, io_timeout=2))
        self.assertEqual(fetcher.fetch(base + "/a", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch(base + "/b", purpose="x").outcome, "refused-earlier")

        # Headers cut off after any status line: a Retry-After that was sent but
        # lost with them cannot be ruled out, so the origin stops.
        portal = self.portal({"/a": reset_after(b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 600\r\nServer: x\r\n"), "/b": page()}, tls=False)
        base = f"http://127.0.0.1:{portal.port}"
        fetcher = Fetcher(base + "/", allow_private=True, sleep=lambda s: None, limits=Limits(hop_timeout=3, io_timeout=2))
        self.assertEqual(fetcher.fetch(base + "/a", purpose="x").outcome, "refused")
        self.assertEqual(fetcher.fetch(base + "/b", purpose="x").outcome, "refused-earlier")
        self.assertEqual(portal.count("/b"), 0)

        # No status line at all is an ordinary error.
        portal = self.portal({"/a": reset_after(b""), "/b": page()}, tls=False)
        base = f"http://127.0.0.1:{portal.port}"
        fetcher = Fetcher(base + "/", allow_private=True, sleep=lambda s: None, limits=Limits(hop_timeout=3, io_timeout=2))
        self.assertEqual(fetcher.fetch(base + "/a", purpose="x").outcome, "error")
        self.assertEqual(fetcher.fetch(base + "/b", purpose="x").outcome, "fetched")

    def test_location_with_raw_utf8_bytes_is_requested_as_sent(self):
        portal = self.portal({"/": raw(b"HTTP/1.1 302 Found\r\nLocation: /donn\xc3\xa9es\r\nContent-Length: 0\r\n\r\n"),
                              "/donn%C3%A9es": page(b"found")})
        result = make_fetcher(portal).fetch("https://portal.test/", purpose="x")
        self.assertEqual(portal.paths()[-1], "/donn%C3%A9es")
        self.assertEqual(result.response.body, b"found")

    def test_userinfo_in_odd_location_forms_is_not_logged(self):
        for location in (f"http:///user:{SECRET}@127.0.0.1/x", f"https:user:{SECRET}@portal.test/x", f"https:/user:{SECRET}@portal.test/x"):
            portal = self.portal({"/": redirect(location), "/x": page()})
            fetcher = make_fetcher(portal)
            result = fetcher.fetch("https://portal.test/", purpose="x")
            shown = fetcher.redactor.url(result.response.url) if result.response else ""
            self.assertNotIn(SECRET, repr(fetcher.log.entries) + result.detail + shown, location)


class AddressPolicy(Case):
    def test_answer_changes_between_check_and_connect(self):
        # First answer public, every later answer private: the hop that was vetted
        # connects to the vetted address; the next hop is vetted afresh and blocked.
        internal = self.portal({"/": page(b"internal")})
        portal = self.portal({"/": page(b"public")})
        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else ["10.0.0.5"]},
                        routes={PUBLIC_IP: portal.port, "10.0.0.5": internal.port})
        fetcher = make_fetcher(portal, wiring)
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("second lookup of the host name")):
            result = fetcher.fetch("https://portal.test/", purpose="home")
        self.assertEqual(result.outcome, "blocked-address")
        self.assertEqual(wiring.dials, [PUBLIC_IP])  # robots only
        self.assertEqual(wiring.lookups, ["portal.test", "portal.test"])  # one lookup per hop, none at connect
        self.assertEqual((portal.paths(), internal.count()), (["/robots.txt"], 0))

    def test_one_lookup_per_hop_and_dial_uses_its_answer(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": lambda n: [PUBLIC_IP] if n == 1 else [SECOND_IP]},
                        routes={PUBLIC_IP: portal.port, SECOND_IP: portal.port})
        fetcher = make_fetcher(portal, wiring)
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("second lookup of the host name")):
            self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "fetched")
        self.assertEqual(wiring.dials, [PUBLIC_IP, SECOND_IP])
        self.assertEqual([e["address"] for e in fetcher.log.entries], [PUBLIC_IP, SECOND_IP])

    def test_mixed_public_private_answer_blocked(self):
        internal = self.portal({"/": page()})
        portal = self.portal({"/": page()})
        for answer in ([PUBLIC_IP, "10.0.0.5"], ["10.0.0.5", PUBLIC_IP], [PUBLIC_IP, "::1"], ["::ffff:127.0.0.1"], ["fec0::1"]):
            wiring = Wiring(names={"portal.test": answer}, routes={PUBLIC_IP: portal.port, "10.0.0.5": internal.port})
            fetcher = make_fetcher(portal, wiring)
            result = fetcher.fetch("https://portal.test/", purpose="home")
            self.assertEqual(result.outcome, "blocked-address", answer)
            self.assertEqual((wiring.dials, portal.count(), internal.count()), ([], 0, 0), answer)
            self.assertEqual(fetcher.log.entries[0]["outcome"], "blocked-address")

    def test_private_answer_for_robots_stops_the_origin_even_if_the_answer_changes(self):
        # Robots is asked first. If that lookup is refused, a later public answer
        # must not let a page through with no robots rules read.
        portal = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /\n", content_type="text/plain"), "/": page()})
        wiring = Wiring(names={"portal.test": lambda n: ["10.0.0.5"] if n == 1 else [PUBLIC_IP]})
        fetcher = make_fetcher(portal, wiring)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "blocked-address")
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "blocked-address")
        self.assertEqual((wiring.dials, portal.count(), wiring.lookups), ([], 0, ["portal.test"]))

    def test_private_ip_literal_blocked_without_lookup(self):
        internal = self.portal({"/": page()})
        wiring = Wiring(routes={"10.0.0.5": internal.port})
        fetcher = Fetcher("https://10.0.0.5/", resolver=wiring.resolver, dial=wiring.dial, sleep=wiring.sleep,
                          ca_file=tls_files()[0])
        self.assertEqual(fetcher.fetch("https://10.0.0.5/", purpose="home").outcome, "blocked-address")
        self.assertEqual((wiring.lookups, wiring.dials, internal.count()), ([], [], 0))

    def test_allow_private_reaches_a_private_address(self):
        internal = self.portal({"/": page(b"dev site")})
        wiring = Wiring(names={"internal.test": ["10.0.0.5"]}, routes={"10.0.0.5": internal.port})
        fetcher = Fetcher("https://internal.test/", allow_private=True, resolver=wiring.resolver, dial=wiring.dial,
                          sleep=wiring.sleep, ca_file=tls_files()[0])
        self.assertEqual(fetcher.fetch("https://internal.test/", purpose="home").response.body, b"dev site")

    def test_fallback_only_to_vetted_candidates_of_the_same_answer(self):
        portal = self.portal({"/": page()})
        wiring = Wiring(names={"portal.test": ["93.184.216.99", PUBLIC_IP]}, routes={PUBLIC_IP: portal.port})
        fetcher = make_fetcher(portal, wiring)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "fetched")
        self.assertEqual(wiring.dials, ["93.184.216.99", PUBLIC_IP] * 2)
        self.assertEqual(wiring.lookups, ["portal.test"] * 2)

    def test_connects_to_vetted_address_only(self):
        # Real dial, real connection class: the host name does not resolve at all,
        # so the request can only succeed by dialling the vetted numeric address.
        portal = self.portal({"/": page(b"local")}, tls=False)
        url = f"http://nonexistent-host.test:{portal.port}/"
        fetcher = Fetcher(url, allow_private=True, resolver=lambda host, port: ["127.0.0.1"], sleep=lambda s: None)
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("the host name was looked up")):
            result = fetcher.fetch(url, purpose="home")
        self.assertEqual((result.outcome, result.response.body), ("fetched", b"local"))
        self.assertEqual(portal.hits[-1][2]["host"], f"nonexistent-host.test:{portal.port}")
        self.assertEqual(fetcher.log.entries[-1]["address"], "127.0.0.1")

    def test_tls_verified_against_host_name(self):
        portal = self.portal({"/": page(b"secure")})
        # Same server, same address; the certificate does not name wrong.test.
        wiring = Wiring(names={"wrong.test": [PUBLIC_IP]}, routes={PUBLIC_IP: portal.port})
        wrong = make_fetcher(portal, wiring, url="https://wrong.test/")
        result = wrong.fetch("https://wrong.test/", purpose="home")
        self.assertEqual(result.outcome, "robots-unreachable")
        self.assertIn("certificate", wrong.log.entries[0]["detail"].lower())
        self.assertEqual(portal.count(), 0)
        # Without the test authority the right name fails too: verification is on.
        untrusted = make_fetcher(portal, ca_file=None)
        self.assertEqual(untrusted.fetch("https://portal.test/", purpose="home").outcome, "robots-unreachable")
        self.assertEqual(portal.count(), 0)
        # The right name with the authority works, through the same pinned address.
        self.assertEqual(make_fetcher(portal).fetch("https://portal.test/", purpose="home").response.body, b"secure")

    def test_resolver_failure_is_an_error_without_a_request(self):
        def failing(host, port):
            raise socket.gaierror(8, f"nodename nor servname provided; token={SECRET}")

        portal = self.portal({"/": page()})
        fetcher = Fetcher("https://portal.test/", resolver=failing, sleep=lambda s: None)
        self.assertEqual(fetcher.fetch("https://portal.test/", purpose="home").outcome, "robots-unreachable")
        self.assertNotIn(SECRET, repr(fetcher.log.entries) + repr(fetcher.state_summary()))
        self.assertEqual(portal.count(), 0)


if __name__ == "__main__":
    unittest.main()


def ckan_denied(status, document):
    return status == 403 and document.get("success") is False and document["error"]["__type"] == "Authorization Error"


DENIED = json.dumps({"success": False, "error": {"__type": "Authorization Error", "message": "Access denied"}}).encode()
JSON = "application/json;charset=utf-8"


class RobotsAndRewrittenPaths(Case):
    def test_a_path_that_resolves_into_a_disallowed_one_is_not_requested(self):
        portal = self.portal({"/robots.txt": page(b"User-agent: *\nDisallow: /private/\n", content_type="text/plain"),
                              "/private/x.csv": page(b"secret"), "/files/x.csv": page(b"ok")})
        fetcher = make_fetcher(portal)
        self.assertEqual(fetcher.fetch("https://portal.test/private/x.csv", purpose="x").outcome, "robots-disallowed")
        for path in ("/files/../private/x.csv", "/./private/x.csv", "//private/x.csv", "/files/%2e%2e/private/x.csv"):
            self.assertEqual(fetcher.fetch("https://portal.test" + path, purpose="x").outcome, "blocked-url", path)
        self.assertEqual(portal.paths(), ["/robots.txt"])
        # A redirect is resolved first, then judged by robots like any other URL.
        portal.routes["/go"] = redirect("../private/x.csv")
        portal.routes["/a/go"] = redirect("../files/x.csv")
        self.assertEqual(fetcher.fetch("https://portal.test/go", purpose="x").outcome, "robots-disallowed")
        self.assertEqual(fetcher.fetch("https://portal.test/a/go", purpose="x").outcome, "fetched")
        self.assertEqual(portal.count("/private/x.csv"), 0)


class RobotsForOtherAgents(Case):
    def test_a_robots_txt_that_was_not_read_gives_no_answer(self):
        portal = self.portal({"/robots.txt": (503, {}, b""), "/": page()})
        fetcher = make_fetcher(portal)
        self.assertIsNone(fetcher.robots_allows(fetcher.origin, "/"))  # nothing requested yet
        fetcher.fetch("https://portal.test/", purpose="home")
        self.assertIsNone(fetcher.robots_allows(fetcher.origin, "/"))
        self.assertEqual(fetcher.robots_decisions(), [(fetcher.origin, "home", "/", None)])

    def test_agents_the_file_does_not_name_share_one_parse(self):
        robots = b"User-agent: GPTBot\nDisallow: /a\n\nUser-agent: *\n" + b"Disallow: /x%d\n" * 2000 % tuple(range(2000))
        portal = self.portal({"/robots.txt": page(robots, content_type="text/plain"), "/": page()})
        fetcher = make_fetcher(portal)
        fetcher.fetch("https://portal.test/", purpose="home")
        tokens = [f"Agent-{chr(97 + n)}" for n in range(18)] + ["GPTBot"]
        answers = fetcher.robots_agents(fetcher.origin, tokens, "/x7")
        self.assertEqual(answers["Agent-a"], (False, False))
        self.assertEqual(answers["GPTBot"], (True, True))
        state = fetcher._states[fetcher.origin]
        self.assertEqual(list(state.token_rules), ["GPTBot"])  # one parse for the named agent, one shared by the rest
        self.assertIsNotNone(state.unnamed_rules)
        self.assertEqual(fetcher.robots_decisions(), [(fetcher.origin, "home", "/", True)])
        # One match per path for all the unnamed agents together, not one each.
        with mock.patch.object(type(state.unnamed_rules), "allowed", autospec=True, side_effect=lambda rules, path: True) as allowed:
            fetcher.robots_agents(fetcher.origin, tokens, "/x9")
        self.assertEqual(allowed.call_count, 2)  # the unnamed group once, GPTBot once


class PacingFloor(Case):
    def _waits(self, addresses, interval, allow_private=True):
        portal = self.portal({"/a": page(), "/b": page()})
        wiring = Wiring(names={"portal.test": addresses}, routes={address: portal.port for address in addresses})
        fetcher = make_fetcher(portal, wiring, allow_private=allow_private,
                               limits=Limits(min_interval=interval, hop_timeout=5, io_timeout=3))
        fetcher.fetch("https://portal.test/a", purpose="x")
        fetcher.fetch("https://portal.test/b", purpose="x")
        self.assertEqual(portal.count(), 3)
        return wiring.sleeps, fetcher.state_summary()["https://portal.test"]["min_interval_seconds"]

    def test_short_interval_applies_to_loopback_only(self):
        for addresses in (["127.0.0.1"], ["127.0.0.1", "127.8.8.8"], ["::ffff:127.0.0.1"]):
            sleeps, used = self._waits(addresses, 0.25)
            self.assertEqual(used, 0.25, addresses)
            self.assertTrue(all(wait <= 0.25 for wait in sleeps), sleeps)

    def test_short_interval_is_raised_to_the_floor_for_public_and_private_addresses(self):
        for addresses, allow_private in (([PUBLIC_IP], False), ([PUBLIC_IP], True), (["10.0.0.5"], True),
                                         (["192.168.1.1"], True), (["127.0.0.1", "10.0.0.5"], True)):
            for interval in (0.0, 0.25, float("nan")):
                sleeps, used = self._waits(addresses, interval, allow_private)
                self.assertEqual(used, 1.0, (addresses, interval))
                self.assertEqual(len(sleeps), 2)
                self.assertTrue(all(0.9 < wait <= 1.0 for wait in sleeps), (addresses, sleeps))

    def test_the_floor_holds_once_any_checked_address_was_not_loopback(self):
        portal = self.portal({"/a": page(), "/b": page(), "/c": page()})
        for answers in (["127.0.0.1", "10.0.0.5", "127.0.0.1"], ["10.0.0.5", "127.0.0.1", "127.0.0.1"]):
            # Lookups: robots and /a see the first answer, /b the second, /c the third.
            wiring = Wiring(names={"portal.test": lambda n, answers=answers: [answers[max(0, min(n - 2, 2))]]},
                            routes={"127.0.0.1": portal.port, "10.0.0.5": portal.port})
            fetcher = make_fetcher(portal, wiring, allow_private=True, limits=Limits(min_interval=0.25, hop_timeout=5, io_timeout=3))
            for path in ("/a", "/b", "/c"):
                fetcher.fetch(f"https://portal.test{path}", purpose="x")
            self.assertTrue(0.9 < wiring.sleeps[-1] <= 1.0, (answers, wiring.sleeps))
            self.assertEqual(fetcher.state_summary()["https://portal.test"]["min_interval_seconds"], 1.0, answers)

    def test_the_floor_holds_after_an_answer_that_was_refused_for_a_private_address(self):
        # loopback, then a mixed answer the address policy refuses, then loopback again.
        portal = self.portal({"/a": page(), "/b": page(), "/c": page()})
        answers = [["127.0.0.1"], ["127.0.0.1", "10.0.0.5"], ["127.0.0.1"]]
        wiring = Wiring(names={"portal.test": lambda n: answers[max(0, min(n - 2, 2))]}, routes={"127.0.0.1": portal.port})
        fetcher = make_fetcher(portal, wiring, limits=Limits(min_interval=0.25, hop_timeout=5, io_timeout=3), allow_private=False)
        fetcher.allow_private = True
        fetcher.fetch("https://portal.test/a", purpose="x")
        fetcher.allow_private = False
        self.assertEqual(fetcher.fetch("https://portal.test/b", purpose="x").outcome, "blocked-address")
        fetcher.allow_private = True
        fetcher.fetch("https://portal.test/c", purpose="x")
        self.assertTrue(0.9 < wiring.sleeps[-1] <= 1.0, wiring.sleeps)
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["min_interval_seconds"], 1.0)

    def test_two_origins_on_one_address_share_the_floor(self):
        portal = self.portal({"/a": page(), "/b": page()})
        wiring = Wiring(names={"portal.test": [PUBLIC_IP], "second.test": [PUBLIC_IP]}, routes={PUBLIC_IP: portal.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://second.test"])
        fetcher.fetch("https://portal.test/a", purpose="x")
        before = len(wiring.sleeps)
        fetcher.fetch("https://second.test/b", purpose="x")
        waits = wiring.sleeps[before:]
        self.assertEqual(len(waits), 2)  # before its robots.txt and before the page: the server was just asked
        self.assertTrue(all(0.9 < wait <= 1.0 for wait in waits), waits)

    def test_an_ipv4_address_and_its_mapped_ipv6_form_are_one_server(self):
        portal = self.portal({"/a": page(), "/b": page()})
        mapped = f"::ffff:{PUBLIC_IP}"
        wiring = Wiring(names={"portal.test": [PUBLIC_IP], "second.test": [mapped]}, routes={PUBLIC_IP: portal.port, mapped: portal.port})
        fetcher = make_fetcher(portal, wiring, allow_origins=["https://second.test"])
        fetcher.fetch("https://portal.test/a", purpose="x")
        before = len(wiring.sleeps)
        fetcher.fetch("https://second.test/b", purpose="x")
        waits = wiring.sleeps[before:]
        self.assertEqual(len(waits), 2)  # its robots.txt waits too: the server was just asked under its other address form
        self.assertTrue(all(0.9 < wait <= 1.0 for wait in waits), waits)

    def test_the_interval_is_measured_from_the_end_of_the_previous_request(self):
        # A slow connection must not use up the interval before the request is even sent.
        portal = self.portal({"/a": page()})
        wiring = Wiring(names={"portal.test": [PUBLIC_IP]}, routes={PUBLIC_IP: portal.port})
        dial = wiring.dial

        def slow_dial(address, port, timeout):
            time.sleep(0.4)
            return dial(address, port, timeout)

        wiring.dial = slow_dial
        fetcher = make_fetcher(portal, wiring)
        fetcher.fetch("https://portal.test/a", purpose="x")
        self.assertEqual(len(wiring.sleeps), 1)
        self.assertTrue(0.95 < wiring.sleeps[0] <= 1.0, wiring.sleeps)

    def test_crawl_delay_is_followed_up_to_the_cap(self):
        for asked, used, addresses in ((4, 4.0, [PUBLIC_IP]), (60, 10.0, [PUBLIC_IP]), (0.2, 1.0, [PUBLIC_IP]), (4, 4.0, ["127.0.0.1"])):
            robots = page(f"User-agent: *\nCrawl-delay: {asked}\n".encode(), content_type="text/plain")
            portal = self.portal({"/robots.txt": robots, "/a": page(), "/b": page()})
            wiring = Wiring(names={"portal.test": addresses}, routes={address: portal.port for address in addresses})
            fetcher = make_fetcher(portal, wiring, allow_private=True, limits=Limits(min_interval=1.0, hop_timeout=5, io_timeout=3))
            fetcher.fetch("https://portal.test/a", purpose="x")
            fetcher.fetch("https://portal.test/b", purpose="x")
            state = fetcher.state_summary()["https://portal.test"]
            self.assertEqual((state["min_interval_seconds"], state["crawl_delay_seconds"]), (used, asked), asked)
            self.assertTrue(all(used - 0.1 < wait <= used for wait in wiring.sleeps), (asked, wiring.sleeps))
        # A longer interval asked for on the command line is kept.
        fetcher = make_fetcher(portal, limits=Limits(min_interval=20.0, hop_timeout=5, io_timeout=3))
        fetcher.fetch("https://portal.test/a", purpose="x")
        self.assertEqual(fetcher.state_summary()["https://portal.test"]["min_interval_seconds"], 20.0)

    def test_longer_interval_is_kept_everywhere(self):
        for addresses in ([PUBLIC_IP], ["127.0.0.1"]):
            sleeps, used = self._waits(addresses, 3.0)
            self.assertEqual(used, 3.0)
            self.assertTrue(all(2.9 < wait <= 3.0 for wait in sleeps), sleeps)


class AuthRequired(Case):
    """An application's "authentication required" on a marked request is recorded
    and does not stop the origin; everything else about refusals is unchanged."""

    def _one(self, route, auth_answer=ckan_denied, method="GET", **fetch):
        portal = self.portal({"/api": route, "/next": page(b"next")})
        fetcher = make_fetcher(portal)
        result = fetcher.fetch("https://portal.test/api", purpose="api", auth_answer=auth_answer, method=method, **fetch)
        later = fetcher.fetch("https://portal.test/next", purpose="x")
        return portal, fetcher, result, later

    def _assert_recorded(self, route, **kwargs):
        portal, fetcher, result, later = self._one(route, **kwargs)
        self.assertEqual((result.outcome, later.outcome), ("auth-required", "fetched"))
        self.assertEqual(result.response.status, route[0])
        self.assertEqual(portal.paths(), ["/robots.txt", "/api", "/next"])
        state = fetcher.state_summary()["https://portal.test"]
        self.assertEqual((state["stopped"], state["auth_required"]), (None, 1))
        self.assertEqual(fetcher.log.entries[1]["outcome"], "auth-required")
        return result

    def _assert_refused(self, route, **kwargs):
        portal, fetcher, result, later = self._one(route, **kwargs)
        self.assertEqual((result.outcome, later.outcome), ("refused", "refused-earlier"), route)
        self.assertEqual(portal.paths(), ["/robots.txt", "/api"], route)
        state = fetcher.state_summary()["https://portal.test"]
        self.assertEqual((state["stopped"], state["auth_required"]), ("refused-earlier", 0), route)

    def test_401_with_www_authenticate_is_recorded_without_stopping(self):
        result = self._assert_recorded((401, {"WWW-Authenticate": 'Bearer resource_metadata="x"', "Content-Type": JSON}, b'{"message": ""}'))
        self.assertIn("authentication is required", result.detail)
        self._assert_recorded((401, {"WWW-Authenticate": "Basic"}, b""), auth_answer=www_authenticate_only)
        self._assert_recorded((401, {"WWW-Authenticate": "Basic", "Content-Type": "application/problem+json"}, b'{"title": "x"}'))

    def test_a_url_that_asked_for_authentication_is_not_requested_again(self):
        portal = self.portal({"/api": (403, {"Content-Type": JSON}, DENIED), "/next": page()})
        fetcher = make_fetcher(portal)
        first = fetcher.fetch("https://portal.test/api?a=1", purpose="api", auth_answer=ckan_denied)
        again = [fetcher.fetch("https://portal.test/api?a=1", purpose="again", auth_answer=answer)
                 for answer in (ckan_denied, None)]
        self.assertEqual([r.outcome for r in (first, *again)], ["auth-required"] * 3)
        self.assertEqual([r.response for r in again], [None, None])
        self.assertIn("not requested again", again[0].detail)
        self.assertEqual(fetcher.fetch("https://portal.test/next", purpose="x").outcome, "fetched")
        self.assertEqual(portal.paths(), ["/robots.txt", "/api?a=1", "/next"])
        state = fetcher.state_summary()["https://portal.test"]
        self.assertEqual((state["requests"], state["auth_required"], state["stopped"]), (3, 1, None))
        self.assertEqual([e["sent"] for e in fetcher.log.entries], [True, True, False, False, True])

    def test_platform_json_error_is_recorded_when_the_adapter_recognises_it(self):
        self._assert_recorded((403, {"Content-Type": JSON}, DENIED))

    def test_unmarked_request_is_a_refusal_as_before(self):
        for route in ((403, {"Content-Type": JSON}, DENIED), (401, {"WWW-Authenticate": "Basic", "Content-Type": JSON}, b"{}")):
            self._assert_refused(route, auth_answer=None)

    def test_marked_request_still_refused_when_the_answer_is_not_the_applications(self):
        html = "text/html; charset=utf-8"
        routes = [
            (403, {"Content-Type": JSON}, b'{"message": "Forbidden"}'),  # JSON, but not the platform's error
            (403, {"Content-Type": JSON}, DENIED[:-1]),  # not valid JSON
            (403, {"Content-Type": JSON}, b"[" + DENIED + b"]"),  # not an object
            (403, {"Content-Type": "text/plain"}, DENIED),  # not served as JSON
            (403, {"Content-Type": html}, DENIED),  # a gateway page
            (401, {"Content-Type": JSON}, b'{"message": ""}'),  # 401 without WWW-Authenticate or a known body
            (401, {"WWW-Authenticate": "Basic", "Content-Type": html}, b"<html>401 Authorization Required</html>"),
            (401, {"WWW-Authenticate": "Basic", "Content-Type": "text/plain"}, b"  <html>login</html>"),
            (401, {"WWW-Authenticate": "Basic", "Content-Type": html}, b"Login required"),
            (401, {"WWW-Authenticate": "Basic"}, b"Login required"),  # a body of no declared type
            (401, {"WWW-Authenticate": "Basic", "Content-Type": "text/plain"}, b"Login required"),  # text may be a page
            (401, {"WWW-Authenticate": "Basic", "Content-Type": "text/plain; charset=utf-16"},
             "<html>denied</html>".encode("utf-16")),
            (401, {"WWW-Authenticate": "Basic", "Content-Type": JSON}, b"Login required"),  # declared JSON that is not
            (401, {"WWW-Authenticate": "Basic", "Content-Type": JSON}, b'"<html>denied</html>"'),  # JSON, not an object
            (401, {"WWW-Authenticate": "Basic"}, b"\xef\xbb\xbf<html>login</html>"),
            (401, {"WWW-Authenticate": "Basic", "Content-Type": "text/plain"}, b"\xef\xbb\xbf \n<!doctype html>"),
            (403, {"WWW-Authenticate": "Basic", "Content-Type": JSON}, b'{"message": ""}'),
            (403, {"Content-Type": JSON}, b""),  # nothing to recognise
            (401, {"Content-Type": JSON}, b""),
            (403, {"Content-Type": JSON, "Retry-After": "5"}, DENIED),
            (401, {"WWW-Authenticate": "Basic", "Retry-After": "5"}, b""),
            (403, {"Content-Type": JSON, "CF-Mitigated": "challenge"}, DENIED),
            (403, {"Content-Type": JSON, "x-amzn-waf-action": "captcha"}, DENIED),
            (403, {"Content-Type": JSON, "Content-Encoding": "br"}, DENIED),
            (403, {"Content-Type": JSON}, DENIED[:-1] + b" " * 70000 + b"}"),  # larger than an error body
            (429, {"Content-Type": JSON}, DENIED),
        ]
        for route in routes:
            self._assert_refused(route)
        # A status that is not a refusal is not turned into one by the marking.
        portal, fetcher, result, later = self._one((402, {"Content-Type": JSON}, DENIED))
        self.assertEqual((result.outcome, later.outcome), ("fetched", "fetched"))

    def test_truncated_or_failed_body_is_a_refusal(self):
        self._assert_refused((403, {"Content-Type": JSON}, DENIED), max_bytes=10)
        # Cut after the object: still valid JSON, but not the whole answer.
        self._assert_refused((403, {"Content-Type": JSON}, DENIED + b" " * 100), max_bytes=len(DENIED))
        self._assert_refused((401, {"WWW-Authenticate": "Basic", "Content-Type": JSON}, b'{"message": "login"}'), max_bytes=3)
        # A HEAD shows no body, so it cannot show that the answer is the application's.
        self._assert_refused((403, {"Content-Type": JSON}, DENIED), method="HEAD")
        self._assert_refused((401, {"WWW-Authenticate": "Basic"}, b""), method="HEAD")

        def cut_short(handler):
            handler.send_response(403)
            handler.send_header("Content-Type", JSON)
            handler.send_header("Content-Length", str(len(DENIED) + 50))
            handler.end_headers()
            handler.wfile.write(DENIED)

        self._assert_refused(cut_short)

    def test_predicate_that_raises_or_returns_a_non_boolean_is_a_refusal(self):
        def raises(status, document):
            raise KeyError("error")

        self._assert_refused((403, {"Content-Type": JSON}, DENIED), auth_answer=raises)
        self._assert_refused((403, {"Content-Type": JSON}, DENIED), auth_answer=lambda status, document: "yes")
        anything = lambda status, document: True
        self._assert_refused((403, {"Content-Type": JSON}, b"[" + DENIED + b"]"), auth_answer=anything)
        self._assert_refused((429, {"Content-Type": JSON}, DENIED), auth_answer=anything)

    def test_the_third_answer_stops_the_origin(self):
        routes = {f"/api/{n}": (403, {"Content-Type": JSON}, DENIED) for n in range(5)}
        portal = self.portal({**routes, "/next": page()})
        fetcher = make_fetcher(portal)
        outcomes = [fetcher.fetch(f"https://portal.test/api/{n}", purpose="api", auth_answer=ckan_denied).outcome for n in range(5)]
        self.assertEqual(MAX_AUTH_ANSWERS, 3)
        self.assertEqual(outcomes, ["auth-required"] * 3 + ["refused-earlier"] * 2)
        self.assertEqual(fetcher.fetch("https://portal.test/next", purpose="x").outcome, "refused-earlier")
        self.assertEqual(portal.paths(), ["/robots.txt", "/api/0", "/api/1", "/api/2"])
        state = fetcher.state_summary()["https://portal.test"]
        self.assertEqual((state["stopped"], state["auth_required"]), ("refused-earlier", 3))

    def test_the_marking_does_not_follow_a_redirect(self):
        # A marked API URL that redirects (to a dataset page, say) is not marked there.
        other = self.portal({"/api": (403, {"Content-Type": JSON}, DENIED), "/next": page()})
        for location, stopped in (("/dataset/1", "https://portal.test"), ("https://files.test/api", "https://files.test")):
            portal = self.portal({"/api": redirect(location), "/dataset/1": (403, {"Content-Type": JSON}, DENIED), "/next": page()})
            wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
            fetcher = make_fetcher(portal, wiring, allow_origins=["https://files.test"])
            result = fetcher.fetch("https://portal.test/api", purpose="api", auth_answer=ckan_denied)
            self.assertEqual(result.outcome, "refused", location)
            self.assertEqual(fetcher.fetch(f"{stopped}/next", purpose="x").outcome, "refused-earlier")
            self.assertEqual(fetcher.state_summary()[stopped]["auth_required"], 0)
        self.assertEqual(other.count("/next"), 0)

    def test_auth_answer_must_be_callable(self):
        fetcher = make_fetcher(self.portal())
        with self.assertRaises(ValueError):
            fetcher.fetch("https://portal.test/api", purpose="api", auth_answer=True)
        self.assertEqual(fetcher.wiring.dials, [])
