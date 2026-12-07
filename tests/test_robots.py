import time
import unittest

from opendata_agent_check import robots


def rules(text, **kw):
    return robots.parse(text.encode("utf-8"), **kw)


def star(*lines):
    return rules("User-agent: *\n" + "\n".join(lines) + "\n")


class CrawlDelay(unittest.TestCase):
    def test_crawl_delay_belongs_to_its_group(self):
        from opendata_agent_check.robots import parse
        body = (b"User-agent: *\nDisallow: /api/\nCrawl-Delay: 10\n\nUser-agent: slowbot\nCrawl-delay: 30\nDisallow:\n\n"
                b"User-agent: opendata-agent-check\nUser-agent: other\nCrawl-delay: 2.5\nAllow: /\n")
        self.assertEqual(parse(body).crawl_delay, 2.5)
        self.assertEqual(parse(body, token="slowbot").crawl_delay, 30)
        self.assertEqual(parse(body, token="unnamed").crawl_delay, 10)
        self.assertFalse(parse(body, token="unnamed").allowed("/api/3/action/x"))  # the record closes no group

    def test_many_agents_and_many_crawl_delays_cost_linear_time(self):
        import time
        from opendata_agent_check.robots import parse

        def seconds(n):
            names = ["bot" + "".join("abcdefghij"[int(d)] for d in str(i)) for i in range(n)]  # tokens hold no digits
            body = "".join(f"User-agent: {name}\n" for name in names).encode() + b"Crawl-delay: 1\n" * n
            started = time.perf_counter()
            self.assertEqual(parse(body, token=names[1]).crawl_delay, 1)
            return time.perf_counter() - started
        small, large = seconds(4000), seconds(16000)
        self.assertLess(large, max(small, 0.005) * 10)

    def test_an_unnamed_agent_gets_the_star_group_whatever_names_the_file_uses(self):
        from opendata_agent_check.robots import parse
        body = b"User-agent: none\nUser-agent: -unnamed-\nAllow: /\n\nUser-agent: *\nDisallow: /api/\n"
        rules = parse(body, token=None)
        self.assertEqual((rules.group, rules.allowed("/api/x"), rules.allowed("/")), ("star", False, True))
        self.assertEqual(parse(b"User-agent: gptbot\nDisallow: /\n", token=None).group, "none")

    def test_crawl_delay_with_any_number_of_decimals_is_read(self):
        parse = robots.parse
        for value, expected in (("5.0000", 5.0), ("10.0000001", 10.0000001), ("5." + "0" * 40, 5.0), ("3.", 3.0), ("0.5", 0.5)):
            self.assertEqual(parse(f"User-agent: *\nCrawl-delay: {value}\n".encode()).crawl_delay, expected, value)
        for value in ("\u0667", "5s", "+5", "1e1", "."):
            self.assertIsNone(parse(f"User-agent: *\nCrawl-delay: {value}\n".encode()).crawl_delay, value)

    def test_absent_or_malformed_crawl_delay_is_none(self):
        from opendata_agent_check.robots import parse
        for line in (b"", b"Crawl-delay: soon", b"Crawl-delay: -1", b"Crawl-delay: 1e9", b"Crawl-delay: 99999", b"Crawl-delay:"):
            self.assertIsNone(parse(b"User-agent: *\n" + line + b"\nDisallow: /x\n").crawl_delay, line)
        self.assertIsNone(parse(b"Crawl-delay: 5\n").crawl_delay)  # before any group
        self.assertIsNone(parse(b"Crawl-delay: 5\nUser-agent: *\nDisallow: /x\n").crawl_delay)  # not carried into the next group
        self.assertIsNone(parse(b"User-agent: other\nCrawl-delay: 5\n").crawl_delay)  # no group applies
        self.assertEqual(parse(b"User-agent: *\nCrawl-delay: 5\n\nUser-agent: *\nCrawl-delay: 7\n").crawl_delay, 7)


class Rfc9309Matching(unittest.TestCase):
    """The matching table published with RFC 9309 (section 2.2.2 and Google's reference cases)."""

    CASES = {
        "/fish": (
            ["/fish", "/fish.html", "/fish/salmon.html", "/fishheads", "/fishheads/yummy.html", "/fish.php?id=anything"],
            ["/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"],
        ),
        "/fish*": (
            ["/fish", "/fish.html", "/fish/salmon.html", "/fishheads", "/fishheads/yummy.html", "/fish.php?id=anything"],
            ["/Fish.asp", "/catfish", "/?id=fish", "/desert/fish"],
        ),
        "/fish/": (
            ["/fish/", "/fish/?id=anything", "/fish/salmon.htm"],
            ["/fish", "/fish.html", "/animals/fish/", "/Fish/Salmon.asp"],
        ),
        "/*.php": (
            ["/index.php", "/filename.php", "/folder/filename.php", "/folder/filename.php?parameters", "/folder/any.php.file.html", "/filename.php/"],
            ["/", "/windows.PHP"],
        ),
        "/*.php$": (
            ["/filename.php", "/folder/filename.php"],
            ["/filename.php?parameters", "/filename.php/", "/filename.php5", "/windows.PHP"],
        ),
        "/fish*.php": (
            ["/fish.php", "/fishheads/catfish.php?parameters"],
            ["/Fish.PHP"],
        ),
    }

    def test_table(self):
        for pattern, (blocked, open_) in self.CASES.items():
            r = star(f"Disallow: {pattern}")
            for path in blocked:
                self.assertFalse(r.allowed(path), f"{pattern} should block {path}")
            for path in open_:
                self.assertTrue(r.allowed(path), f"{pattern} should not block {path}")

    def test_longest_match_wins(self):
        r = star("Allow: /example/page/", "Disallow: /example/page/disallowed.gif")
        self.assertFalse(r.allowed("/example/page/disallowed.gif"))
        self.assertTrue(r.allowed("/example/page/index.html"))
        self.assertTrue(r.allowed("/example/"))

    def test_longer_disallow_beats_shorter_allow(self):
        r = star("Allow: /page", "Disallow: /*.htm")
        self.assertFalse(r.allowed("/page.htm"))

    def test_equal_length_allow_wins(self):
        self.assertTrue(star("Disallow: /folder", "Allow: /folder").allowed("/folder/page"))
        self.assertTrue(star("Allow: /folder", "Disallow: /folder").allowed("/folder/page"))

    def test_disallow_all_and_allow_one(self):
        r = star("Disallow: /", "Allow: /api/1/")
        self.assertFalse(r.allowed("/"))
        self.assertFalse(r.allowed("/dataset/abc"))
        self.assertTrue(r.allowed("/api/1/metastore"))

    def test_empty_disallow_blocks_nothing(self):
        self.assertTrue(star("Disallow:").allowed("/anything"))

    def test_end_anchor_only_at_end(self):
        r = star("Disallow: /a$b")
        self.assertFalse(r.allowed("/a$b/c"))
        self.assertTrue(r.allowed("/a"))
        exact = star("Disallow: /exact$")
        self.assertFalse(exact.allowed("/exact"))
        self.assertTrue(exact.allowed("/exact/"))

    def test_wildcard_then_anchor_needs_room(self):
        r = star("Disallow: /ab*b$")
        self.assertFalse(r.allowed("/abb"))
        self.assertFalse(r.allowed("/abxb"))
        self.assertTrue(r.allowed("/ab"))

    def test_wildcard_parts_match_in_order(self):
        r = star("Disallow: /*b*a")
        self.assertFalse(r.allowed("/xbxa"))
        self.assertTrue(r.allowed("/ab"))
        anchored = star("Disallow: /*b*a$")
        self.assertFalse(anchored.allowed("/ba"))
        self.assertTrue(anchored.allowed("/ab"))

    def test_trailing_wildcard_and_anchor(self):
        r = star("Disallow: /private*$")
        self.assertFalse(r.allowed("/private/x?y=1"))

    def test_query_is_part_of_the_match(self):
        r = star("Disallow: /search?q=")
        self.assertFalse(r.allowed("/search?q=water"))
        self.assertTrue(r.allowed("/search"))

    def test_robots_txt_always_allowed(self):
        self.assertTrue(star("Disallow: /").allowed("/robots.txt"))

    def test_no_file_content_allows(self):
        self.assertTrue(rules("").allowed("/x"))
        self.assertEqual(rules("").group, "none")


class Groups(unittest.TestCase):
    def test_specific_group_replaces_star(self):
        r = rules("User-agent: *\nDisallow: /\n\nUser-agent: opendata-agent-check\nDisallow: /private\n")
        self.assertEqual(r.group, "specific")
        self.assertTrue(r.allowed("/dataset"))
        self.assertFalse(r.allowed("/private/x"))

    def test_specific_group_without_rules_allows_everything(self):
        r = rules("User-agent: *\nDisallow: /\n\nUser-agent: opendata-agent-check\nCrawl-delay: 2\n")
        self.assertEqual((r.group, r.rules), ("specific", []))
        self.assertTrue(r.allowed("/anything"))

    def test_empty_specific_group_does_not_fall_back_to_star(self):
        r = rules("User-agent: opendata-agent-check\nCrawl-delay: 1\n\nUser-agent: *\nDisallow: /\n")
        # crawl-delay closes nothing, so both agents share the disallow.
        self.assertFalse(r.allowed("/x"))
        r2 = rules("User-agent: opendata-agent-check\nDisallow:\n\nUser-agent: *\nDisallow: /\n")
        self.assertEqual(r2.group, "specific")
        self.assertTrue(r2.allowed("/x"))

    def test_token_is_case_insensitive_and_version_is_ignored(self):
        for line in ("OpenData-Agent-Check", "opendata-agent-check/9.9", "OPENDATA-AGENT-CHECK bot"):
            r = rules(f"User-agent: {line}\nDisallow: /p\n")
            self.assertEqual(r.group, "specific", line)
            self.assertFalse(r.allowed("/p"))

    def test_other_tokens_do_not_match(self):
        for line in ("opendata", "opendata-agent-checker", "GPTBot"):
            r = rules(f"User-agent: {line}\nDisallow: /\n")
            self.assertEqual(r.group, "none", line)
            self.assertTrue(r.allowed("/x"))

    def test_repeated_groups_are_merged(self):
        r = rules("User-agent: *\nDisallow: /a\n\nUser-agent: other\nDisallow: /\n\nUser-agent: *\nDisallow: /b\n")
        self.assertFalse(r.allowed("/a"))
        self.assertFalse(r.allowed("/b"))
        self.assertTrue(r.allowed("/c"))

    def test_several_agents_share_one_group(self):
        r = rules("User-agent: GPTBot\nUser-agent: *\nDisallow: /shared\n")
        self.assertFalse(r.allowed("/shared"))
        self.assertEqual(r.agents, frozenset({"gptbot", "*"}))

    def test_user_agent_after_rules_starts_a_new_group(self):
        r = rules("User-agent: GPTBot\nDisallow: /\nUser-agent: *\nDisallow: /only-this\n")
        self.assertTrue(r.allowed("/x"))
        self.assertFalse(r.allowed("/only-this"))

    def test_extension_records_do_not_close_a_group(self):
        r = rules("User-agent: *\nSitemap: https://example.org/sitemap.xml\nCrawl-delay: 10\nX-Unknown: 1\nDisallow: /protected\n")
        self.assertFalse(r.allowed("/protected/a"))

    def test_many_agents_times_many_rules_stays_linear(self):
        body = "".join(f"User-agent: a{i}\n" for i in range(12000)) + "User-agent: *\n" * 50 + "Disallow: /a\n" * 12000
        started = time.perf_counter()
        r = rules(body)
        self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(len(r.rules), 12000)
        self.assertFalse(r.allowed("/a"))

    def test_non_ascii_space_is_part_of_the_path(self):
        r = rules("User-agent: *\nDisallow: /a\nAllow: /a\u00a0\n")
        self.assertFalse(r.allowed("/a"))
        self.assertTrue(r.allowed("/a%C2%A0"))

    def test_rule_before_any_user_agent_is_ignored(self):
        r = rules("Disallow: /\nUser-agent: *\nDisallow: /b\n")
        self.assertTrue(r.allowed("/a"))

    def test_invalid_line_then_valid_rule(self):
        r = rules("User-agent: *\nthis line has no separator\n: no key\nDisallow /missing-colon\nDisallow: /real\n")
        self.assertFalse(r.allowed("/real"))
        self.assertTrue(r.allowed("/missing-colon"))


class Syntax(unittest.TestCase):
    def test_keys_case_whitespace_comments_and_line_endings(self):
        text = "﻿USER-AGENT : *  # everyone\r\n  DISALLOW :  /a  # comment\rAllow:/a/ok\n# Disallow: /c\n"
        r = rules(text)
        self.assertFalse(r.allowed("/a/x"))
        self.assertTrue(r.allowed("/a/ok"))
        self.assertTrue(r.allowed("/c"))

    def test_percent_encoding_equivalence(self):
        r = star("Disallow: /foo/bar/ツ", "Disallow: /tilde/%7Euser", "Disallow: /low/%e3%83%84")
        self.assertFalse(r.allowed("/foo/bar/%E3%83%84"))
        self.assertFalse(r.allowed("/foo/bar/%e3%83%84"))
        self.assertFalse(r.allowed("/tilde/~user"))
        self.assertFalse(r.allowed("/low/%E3%83%84"))
        self.assertFalse(star("Disallow: /foo/bar/baz").allowed("/foo/bar/%62%61%7A"))
        self.assertFalse(star("Disallow: /foo/bar/%62%61%7A").allowed("/foo/bar/baz"))

    def test_escaped_rule_syntax_stays_literal(self):
        r = star("Disallow: /star%2A", "Disallow: /pct%25", "Disallow: /end%24")
        self.assertFalse(r.allowed("/star%2A"))
        self.assertTrue(r.allowed("/starX"))
        self.assertFalse(r.allowed("/pct%25"))
        self.assertTrue(r.allowed("/pct%"))
        self.assertFalse(r.allowed("/end%24/more"))

    def test_rfc_reserved_character_example_for_disallow(self):
        # RFC 9309 section 2.2.2, second example row.
        r = star("Disallow: /foo/bar?baz=https://foo.bar")
        self.assertFalse(r.allowed("/foo/bar?baz=https%3A%2F%2Ffoo.bar"))
        self.assertFalse(r.allowed("/foo/bar?baz=https://foo.bar"))
        encoded_rule = star("Disallow: /a%2Fb", "Disallow: /q?x%3Dy")
        self.assertFalse(encoded_rule.allowed("/a%2fb"))
        self.assertFalse(encoded_rule.allowed("/a/b"))
        self.assertFalse(encoded_rule.allowed("/q?x=y"))

    def test_rule_with_literal_brackets_matches_the_encoded_request_target(self):
        from opendata_agent_check.netpolicy import parse_url

        r = star("Disallow: /search?fq=tags[]", "Disallow: /a[1]")
        for url in ("https://p.test/search?fq=tags[]=x", "https://p.test/a[1]", "https://p.test/a%5B1%5D"):
            self.assertFalse(r.allowed(parse_url(url)[1]), url)

    def test_disallow_matches_encoded_or_literal_rule_syntax_characters(self):
        self.assertFalse(star("Disallow: /a%24b").allowed("/a$b"))
        self.assertFalse(star("Disallow: /a$b").allowed("/a%24b"))
        self.assertFalse(star("Disallow: /a%2Ab").allowed("/a*b"))
        self.assertTrue(star("Disallow: /a%2Ab").allowed("/aXb"))
        self.assertTrue(star("Disallow: /a%24").allowed("/a"))
        self.assertFalse(star("Disallow: /a$").allowed("/a"))

    def test_allow_never_gains_from_decoding_reserved_characters(self):
        r = star("Disallow: /files", "Allow: /files%2Fpublic")
        self.assertTrue(r.allowed("/files%2Fpublic"))
        self.assertFalse(r.allowed("/files/public"))

    def test_invalid_utf8_and_stray_percent_do_not_raise(self):
        r = robots.parse(b"User-agent: *\nDisallow: /\xff\xfe\nDisallow: /p%zz\nDisallow: /q%\n")
        self.assertFalse(r.allowed("/%FF%FE"))
        self.assertFalse(r.allowed("/p%zz"))
        self.assertFalse(r.allowed("/q%"))

    def test_size_limit_drops_cut_final_line(self):
        filler = b"User-agent: *\nDisallow: /kept\n" + b"# pad\n" * 90000
        body = filler[: robots.MAX_BYTES - 12] + b"\nDisallow: /private-area\n"
        self.assertGreater(len(body), robots.MAX_BYTES)
        cut_rule = body[: robots.MAX_BYTES].rsplit(b"\n", 1)[1]
        self.assertTrue(cut_rule.startswith(b"Disallow: /") and cut_rule != b"Disallow: /private-area")
        r = robots.parse(body)
        self.assertTrue(r.truncated)
        self.assertFalse(r.allowed("/kept"))
        # The cut line would read "Disallow: /" or "Disallow: /p...": it must not block other paths.
        self.assertTrue(r.allowed("/public"))
        self.assertTrue(r.allowed("/p-other"))

    def test_fetcher_truncation_drops_cut_final_line(self):
        r = robots.parse(b"User-agent: *\nDisallow: /a\nDisallow: /", truncated=True)
        self.assertFalse(r.allowed("/a"))
        self.assertTrue(r.allowed("/b"))
        self.assertTrue(robots.parse(b"User-agent: *", truncated=True).allowed("/x"))

    def test_complete_final_line_without_newline_is_kept(self):
        self.assertFalse(robots.parse(b"User-agent: *\nDisallow: /").allowed("/x"))

    def test_many_wildcards_match_in_bounded_time(self):
        r = star("Disallow: /" + "*a" * 2000 + "$")
        started = time.perf_counter()
        self.assertTrue(r.allowed("/" + "a" * 1999 + "b" * 20000))
        self.assertFalse(r.allowed("/" + "a" * 2000))
        self.assertLess(time.perf_counter() - started, 2.0)


if __name__ == "__main__":
    unittest.main()
