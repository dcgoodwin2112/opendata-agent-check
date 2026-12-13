import unittest

from opendata_agent_check.redact import MARK, Redactor, retry_after

SECRET = "s3cr3t-Zx9Qv7Lp2"


class Data(unittest.TestCase):
    def test_data_keeps_labelled_values_and_loses_everything_else_text_does(self):
        redactor = Redactor()
        redactor.register_secret("registered-secret-991")
        record = '{"keyword": ["water"], "author": "Jane Smith", "password": "content-here", "sessions": 4}'
        self.assertEqual(redactor.data(record, limit=1000), record)
        self.assertNotEqual(redactor.text(record, limit=1000), record)
        given = ("a registered-secret-991 b Authorization: Bearer abcdef123456\nsee https://u:pw@h.test/x?api_key=zzzzzz&page=2 "
                 "and //me:hunter2@host/y and zero\u200bwidth " + "x" * 2100)
        for method in (redactor.data, redactor.text):
            clean = method(given, limit=10 ** 6)
            for hidden in ("registered-secret-991", "abcdef123456", "u:pw@", "zzzzzz", "hunter2", "\u200b", "x" * 2001):
                self.assertNotIn(hidden, clean, (method.__name__, hidden))
            self.assertIn("page=2", clean)
        self.assertEqual(redactor.data("word " * 100, limit=20), redactor.text("word " * 100, limit=20))


class LooseCredentials(unittest.TestCase):
    def test_userinfo_without_a_full_scheme_and_short_secret_names(self):
        from opendata_agent_check.redact import Redactor
        redact = Redactor().text
        for text in ("could not connect to //dkan:Hunter2Secret@db.internal:3306/dkan", "proxy https:/svc:Hunter2Secret@cache.internal/",
                     "mailto:user:Hunter2Secret@h.test", "https:u:Hunter2Secret@host.test", "dsn (root:Hunter2Secret@db)",
                     "pass=Hunter2Secret", "pwd=Hunter2Secret", "pwd: Hunter2Secret", "db_pass=Hunter2Secret",
                     "passphrase=Hunter2Secret"):
            self.assertNotIn("Hunter2Secret", redact(text), text)
        self.assertNotIn("Hunter2Secret", Redactor().url("https://portal.test/dl/api_key%3DHunter2Secret/file.csv"))
        # Ordinary text is left alone.
        for text in ("at 12:30 see note", "user@example.test wrote", "ratio 3:1 @ noon", "access.home: pass", "api.sql: pass: ok"):
            self.assertEqual(redact(text), text)

    def test_userinfo_whose_password_holds_an_assignment_is_redacted_whole(self):
        from opendata_agent_check.redact import Redactor
        for text in ("could not connect to //dkan:Hunter2;token=Secretpart@db.internal/dkan",
                     "dsn //root:Hunter2&api_key=Secretpart@db/x", "see (svc:Hunter2,secret:Secretpart@cache)"):
            out = Redactor().text(text)
            self.assertNotIn("Hunter2", out, text)
            self.assertNotIn("Secretpart", out, text)

    def test_very_long_userinfo_with_a_labelled_value_inside(self):
        from opendata_agent_check.redact import Redactor
        for length in (400, 600, 1500, 2500):
            text = "connect //dkan:Hunter2" + "x" * length + ";token=Secretpart@db.internal/dkan failed"
            out = Redactor().text(text, limit=300)
            self.assertNotIn("Hunter2", out, length)
            self.assertNotIn("Secretpart", out, length)

    def test_a_labelled_value_that_holds_an_at_sign_is_redacted_whole(self):
        from opendata_agent_check.redact import Redactor
        for text in ("api_key:abc123@Hunter2Secret", "token=abc:def@Hunter2Secret", "failed with password: p:q@Hunter2Secret now",
                     'secret="a:b@Hunter2Secret"'):
            self.assertNotIn("Hunter2Secret", Redactor().text(text), text)

    def test_dumped_configuration_forms(self):
        from opendata_agent_check.redact import Redactor
        redact = Redactor().text
        for text in ("'password' => 'Hunter2Secret'", "[password] => Hunter2Secret", 'password="a\\"Hunter2Secret"',
                     '"pass": "Hunter2Secret"', "db_pass: Hunter2Secret", "PHPSESSID=Hunter2Secret", "jwt=Hunter2Secret",
                     "'pass' => 'Hunter2Secret'", "pass\u200bword=Hunter2Secret", "pass\xadword=Hunter2Secret"):
            self.assertNotIn("Hunter2Secret", redact(text), text)
        for text in ("mailto:opendata@example.test", "api.sql: pass: one row", "access.home: pass", "x: fail -> pass"):
            self.assertEqual(redact(text), text)

    def test_control_and_direction_characters_are_removed(self):
        from opendata_agent_check.redact import Redactor
        text = Redactor().text("ok \x9b2J\x9b31mPASS \u202eedoc\u202c \u200bzero \ufeffbom \x1b[2J")
        self.assertEqual(text, "ok 2J31mPASS edoc zero bom [2J")


class ClipQuoted(unittest.TestCase):
    def test_a_cut_never_leaves_half_a_quoted_value(self):
        from opendata_agent_check.redact import clip_at_token
        text = 'failed: password="correct horse battery" then more'
        for bound in range(8, len(text)):
            cut = clip_at_token(text, bound)
            self.assertTrue("correct" not in cut or 'battery"' in cut, (bound, cut))
        self.assertEqual(clip_at_token('say "a b" and "c d" ok', 12), 'say "a b"')


class ClipBoundary(unittest.TestCase):
    def test_long_text_is_not_cut_inside_a_credential(self):
        from opendata_agent_check.redact import Redactor
        secret = "4815162342"  # cut inside it, the digits that remain read as a port
        from opendata_agent_check.redact import MAX_INPUT
        for pad in range(MAX_INPUT - 24, MAX_INPUT - 15):  # the cut falls inside the password
            text = Redactor().text("x" * pad + f" https://user:{secret}@host.test/a", limit=MAX_INPUT + 100)
            self.assertNotIn(secret[:4], text, pad)


class Urls(unittest.TestCase):
    def setUp(self):
        self.r = Redactor()

    def test_table(self):
        cases = {
            f"https://user:{SECRET}@example.org/a?limit=5": "https://example.org/a?limit=5",
            f"https://example.org/a?api_key={SECRET}&limit=5&q=water+quality": f"https://example.org/a?api_key={MARK}&limit=5&q={MARK}",
            f"https://example.org:8443/a?{SECRET}": f"https://example.org:8443/a?{MARK}",
            f"https://example.org/a#{SECRET}": "https://example.org/a",
            f"https://example.org/a?limit={SECRET}!!": f"https://example.org/a?limit={MARK}",
            f"https://example.org/a?bad name={SECRET}": f"https://example.org/a?{MARK}",
            f"HTTPS://Example.ORG/a?LIMIT=5&next={SECRET}": f"https://example.org/a?LIMIT=5&next={MARK}",
            f"/relative/path?token={SECRET}": f"/relative/path?token={MARK}",
            "https://[2001:db8::1]:8443/x?limit=1": "https://[2001:db8::1]:8443/x?limit=1",
            "http://[bad": "[unparseable-url]",
        }
        for given, expected in cases.items():
            self.assertEqual(self.r.url(given), expected, given)

    def test_url_embedded_in_a_path_is_redacted_too(self):
        out = self.r.url(f"https://e.org/x, https://user:{SECRET}@e.org/y?k={SECRET}")
        self.assertNotIn(SECRET, out)
        self.assertTrue(out.startswith("https://e.org/x, https://e.org/y"), out)

    def test_long_userinfo_never_becomes_the_host(self):
        for size in (1990, 2500, 70000):
            out = self.r.url(f"https://user:{'A' * size}{SECRET}@example.org/path?limit=5")
            self.assertNotIn(SECRET, out, size)
            self.assertNotIn("AAAA", out, size)
            bare = self.r.url(f"https://{SECRET}{'A' * size}@example.org/path?limit=5")
            self.assertNotIn(SECRET.lower(), bare.lower(), size)

    def test_ipv6_origin_followed_by_punctuation(self):
        self.assertEqual(self.r.text("to http://[::1], https://[2001:db8::1]:8443/x. Done [see http://[::1]]"),
                         "to http://[::1], https://[2001:db8::1]:8443/x. Done [see http://[::1]]")

    def test_value_that_is_not_a_url_is_redacted_as_text(self):
        self.assertEqual(self.r.url(f"invalid redirect token={SECRET}"), f"invalid redirect token={MARK}")
        self.assertEqual(self.r.url(f"/cb/Bearer {SECRET}"), f"/cb/Bearer {MARK}")

    def test_userinfo_inside_a_path_is_removed(self):
        self.assertEqual(self.r.url(f"https://portal.test///admin:{SECRET}@internal.test/x"), "https://portal.test///internal.test/x")

    def test_ordinary_paths_and_valueless_safe_parameters_are_kept(self):
        for url in ("https://portal.test/search/author:smith", "https://h/monkey:1/",
                    "https://portal.test/api/1/metastore/schemas/dataset/items?show-reference-ids",
                    "https://portal.test/keys/overview"):
            self.assertEqual(self.r.url(url), url)
        self.assertEqual(self.r.url(f"https://h/app;jsessionid={SECRET}"), f"https://h/app;jsessionid={MARK}")
        self.assertEqual(self.r.url(f"https://h/x?{SECRET}"), f"https://h/x?{MARK}")

    def test_userinfo_without_a_double_slash(self):
        for given in (f"http:///user:{SECRET}@127.0.0.1/x", f"https:user:{SECRET}@portal.test/x", f"https:/user:{SECRET}@portal.test/x",
                      f"http://127.0.0.1:5000/user:{SECRET}@127.0.0.1/x"):
            self.assertNotIn(SECRET, self.r.url(given), given)

    def test_output_is_always_encodable(self):
        for value in ("caf\udce9", "https://e.org/\udcff?x=\udcfe"):
            self.r.text(value).encode("utf-8")
            self.r.url(value).encode("utf-8")

    def test_windows_paths_are_not_taken_for_urls(self):
        text = r"[Errno 17] File exists: 'C:\\Users\\dg\\out\\results.json'"
        self.assertEqual(self.r.text(text), text)

    def test_backslash_inside_userinfo_shows_nothing(self):
        for given in (f"https://{SECRET}\\tail@portal.test/x", f"https://us\\{SECRET}@portal.test/x", f"https:\\\\{SECRET}\\x@h/"):
            out = self.r.url(given)
            self.assertNotIn(SECRET, out, given)
            self.assertNotIn("tail", out, given)
            self.assertNotIn(SECRET, self.r.text(f"see {given} now"), given)

    def test_long_safe_value_is_redacted(self):
        self.assertEqual(self.r.url("https://e.org/?sort=" + "a" * 81), f"https://e.org/?sort={MARK}")

    def test_identifiers_are_redacted_unless_the_caller_vouches(self):
        url = f"https://e.org/d?id={SECRET}&resource_id=abc&q=water"
        self.assertEqual(self.r.url(url), f"https://e.org/d?id={MARK}&resource_id={MARK}&q={MARK}")
        self.assertEqual(
            self.r.url("https://e.org/d?resource_id=abc-123&q=water&code=x", extra_safe=("resource_id", "q")),
            f"https://e.org/d?resource_id=abc-123&q=water&code={MARK}",
        )

    def test_custom_safe_list(self):
        r = Redactor(safe_query={"Fields"})
        self.assertEqual(r.url("https://e.org/?fields=a,b&limit=1"), f"https://e.org/?fields=a,b&limit={MARK}")

    def test_registered_secret_in_path(self):
        self.r.register_secret(SECRET)
        self.assertEqual(self.r.url(f"https://e.org/key/{SECRET}/x"), f"https://e.org/key/{MARK}/x")


class Headers(unittest.TestCase):
    def setUp(self):
        self.r = Redactor()

    def test_only_parsed_allow_listed_headers_survive(self):
        kept = self.r.headers(
            {
                "Content-Type": f"text/html; charset=utf-8; boundary={SECRET}",
                "Content-Length": "120",
                "Content-Range": "bytes 0-99/1234",
                "Content-Encoding": "gzip",
                "Location": f"https://u:{SECRET}@example.org/next?sid={SECRET}",
                "Retry-After": "120",
                "CF-Mitigated": "challenge",
                "X-Amzn-Waf-Action": "captcha",
                "Set-Cookie": f"session={SECRET}",
                "Authorization": f"Bearer {SECRET}",
                "Server": SECRET,
                "X-Request-Id": SECRET,
            }
        )
        self.assertEqual(
            kept,
            {
                "content-type": "text/html",
                "content-length": "120",
                "content-range": "bytes 0-99/1234",
                "content-encoding": "gzip",
                "location": f"https://example.org/next?sid={MARK}",
                "retry-after": "120",
                "cf-mitigated": "challenge",
                "x-amzn-waf-action": "captcha",
            },
        )

    def test_registered_secret_in_a_well_formed_value(self):
        self.r.register_secret("abcdef123")
        kept = self.r.headers({"content-type": "text/abcdef123", "content-encoding": "gzip"})
        self.assertEqual(kept, {"content-type": f"text/{MARK}", "content-encoding": "gzip"})

    def test_malformed_values_become_fixed_markers(self):
        kept = self.r.headers(
            {
                "content-type": SECRET,
                "content-length": SECRET,
                "content-range": f"bytes {SECRET}",
                "content-encoding": SECRET,
                "retry-after": SECRET,
                "cf-mitigated": SECRET,
                "x-amzn-waf-action": SECRET,
            }
        )
        self.assertNotIn(SECRET, repr(kept))
        self.assertEqual(kept["retry-after"], "malformed")
        self.assertEqual(kept["content-type"], "other")

    def test_retry_after_forms(self):
        self.assertEqual(retry_after(" 30 "), "30")
        self.assertEqual(retry_after("Wed, 21 Oct 2026 07:28:00 GMT"), "2026-10-21T07:28:00+00:00")
        for bad in ("", "soon", "1e9", "-5", "9" * 12, f"30 {SECRET}"):
            self.assertEqual(retry_after(bad), "malformed", bad)


class Text(unittest.TestCase):
    def setUp(self):
        self.r = Redactor()

    def test_table(self):
        cases = [
            f"Authorization: Bearer {SECRET}",
            f"request failed\nCookie: a=1; sid={SECRET}\nnext line",
            f"set-cookie = SESSID={SECRET}; Path=/",
            f"X-CKAN-API-Key: {SECRET}",
            f"got Bearer {SECRET} from server",
            f"Basic {SECRET}==",
            f"see https://u:{SECRET}@example.org/x?access_token={SECRET}.",
            f'{{"error": "denied", "api_key": "{SECRET}"}}',
            f"password={SECRET}; retry",
            f"client_secret: '{SECRET}'",
            f"SESSION_ID={SECRET}",
            f"X-Auth-Token:{SECRET}",
            f'{{"headers": {{"Set-Cookie": "sid={SECRET}; Path=/"}}}}',
            f"{{'cookie': 'a={SECRET}'}}",
            f"see /download?code={SECRET} for the file",
            f"link //cdn.example.org/x?sig2={SECRET}&limit=5",
            f"retry with ?ticket={SECRET}",
            f"spring.security.oauth2.client.registration.google.client-secret={SECRET}",
        ]
        for given in cases:
            out = self.r.text(given)
            self.assertNotIn(SECRET, out, given)
            self.assertIn(MARK, out, given)

    def test_url_followed_by_punctuation(self):
        self.assertEqual(
            self.r.text(f"requests to http://127.0.0.1:8080, https://e.org/a?k={SECRET}. Done (see https://e.org/b)."),
            f"requests to http://127.0.0.1:8080, https://e.org/a?k={MARK}. Done (see https://e.org/b).",
        )

    def test_short_scheme_tokens(self):
        self.assertEqual(self.r.text("sent Basic YTpi and Bearer abc123"), f"sent Basic {MARK} and Bearer {MARK}")
        self.assertEqual(self.r.url("https:\\\\admin:YTpi@internal.test/x"), "[url-with-backslash]")
        self.assertEqual(self.r.url("https:\\\\internal.test\\x?limit=2"), "https://internal.test/x?limit=2")
        self.assertEqual(self.r.text(f"see https:\\\\admin:{SECRET}@internal.test/x now"), "see [url-with-backslash] now")

    def test_ordinary_text_is_unchanged(self):
        plain = "Dataset 'Water quality 2024' has 1,204 rows; see /api/1/metastore (limit=5). Why? Because."
        self.assertEqual(self.r.text(plain), plain)

    def test_registered_secret_anywhere(self):
        self.r.register_secret(SECRET)
        self.r.register_secret("a b/c+d=e")
        out = self.r.text(f"opaque {SECRET} and encoded a%20b%2Fc%2Bd%3De and raw a b/c+d=e")
        self.assertEqual(out, f"opaque {MARK} and encoded {MARK} and raw {MARK}")

    def test_short_values_are_not_registered(self):
        self.r.register_secret("abc")
        self.assertEqual(self.r.text("abc abcdef"), "abc abcdef")

    def test_bounded_and_control_characters_removed(self):
        out = self.r.text("x" * 500 + "\x00\x1b[31m")
        self.assertEqual(len(out), 300)
        self.assertTrue(out.endswith("…"))
        self.assertEqual(self.r.text("a\x00b\x1bc"), "abc")

    def test_long_text_is_redacted_in_linear_time(self):
        import time

        for sample in ("a" * 200000, "a.b-" * 50000, "token" * 40000, "x://" * 50000, "?a=" * 60000):
            started = time.perf_counter()
            self.r.text(sample)
            self.assertLess(time.perf_counter() - started, 1.0, sample[:8])

    def test_idempotent(self):
        samples = [
            f"Authorization: Bearer {SECRET}",
            f"https://e.org/?token={SECRET}&limit=2",
            f'{{"token": "{SECRET}"}}',
            "y" * 400,
        ]
        for given in samples:
            once = self.r.text(given)
            self.assertEqual(self.r.text(once), once, given)

    def test_exception(self):
        out = self.r.exception(ValueError(f"bad url https://e.org/?key={SECRET}"))
        self.assertEqual(out, f"ValueError: bad url https://e.org/?key={MARK}")


if __name__ == "__main__":
    unittest.main()
