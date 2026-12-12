"""The robots checks grade by the kind of agent a file disallows (phases/robots-grading.md)."""

import unittest
import unittest.mock

from opendata_agent_check import suggest
from opendata_agent_check.checks import access

from .support import SECOND_IP, Portal, Wiring, page, redirect
from .test_base_path import Case, label

USER = ("ChatGPT-User", "Claude-User", "Perplexity-User", "MistralAI-User", "meta-externalfetcher", "Amzn-User")
SEARCH = ("OAI-SearchBot", "Claude-SearchBot", "PerplexityBot", "DuckAssistBot")
OTHER = ("GPTBot", "ClaudeBot", "Google-Extended", "Applebot-Extended", "meta-externalagent", "Amazonbot", "CCBot",
         "anthropic-ai", "Bytespider", "cohere-ai")
STOCK_CKAN = b"User-agent: *\nDisallow: /dataset/rate/\nDisallow: /revision/\nDisallow: /dataset/*/history\nDisallow: /api/\nCrawl-Delay: 0\n"
SHIPPED = "as the robots.txt CKAN ships does"


def group(*tokens, rule="Disallow: /"):
    return "".join(f"User-agent: {token}\n" for token in tokens) + rule + "\n\n"


class Grading(Case):
    def judged(self, robots, name, platform="ckan", routes=None, **options):
        portal = self.portal(platform, routes=routes)
        if robots is not None:
            portal.routes["/robots.txt"] = robots if isinstance(robots, tuple) else page(
                robots.encode() if isinstance(robots, str) else robots, content_type="text/plain")
        else:
            portal.routes.pop("/robots.txt", None)
        document, _ = self.run_on(portal, target="/", sample_size=2, **options)
        finding = self.by_id(document)[name]
        return label(finding), finding["summary"], finding["evidence"]

    def test_every_token_has_one_kind(self):
        self.assertEqual(len(access.AI_TOKENS), 20)
        self.assertEqual(len({token.lower() for token in access.AI_TOKENS}), 20)
        kinds = {kind: tuple(token for token in access.AI_TOKENS if access.AI_CLASS[token] == kind) for kind in ("user", "search", "other")}
        self.assertEqual((set(kinds["user"]), set(kinds["search"]), set(kinds["other"])), (set(USER), set(SEARCH), set(OTHER)))
        self.assertEqual(access.USER_TOKENS, kinds["user"])
        self.assertEqual(set(access.AI_CLASS.values()), {"user", "search", "other"})

    def test_the_robots_finding_says_what_the_file_holds_for_this_client(self):
        addressed = "robots.txt was read: it addresses this client, by name or as any agent (*)."
        for robots, said in ((group("opendata-agent-check", rule="Allow: /"), addressed), (group("*", rule="Allow: /"), addressed),
                             (group("opendata-agent-check", rule="Disallow:"), addressed),  # a group that disallows nothing is still one
                             (group("GPTBot"), "robots.txt was read: it does not address this client, so nothing is disallowed to it."),
                             (None, "robots.txt was read: none (404).")):
            self.assertEqual(self.judged(robots, "access.robots")[:2], ("pass", said), robots)

    # access.robots-agents

    def test_crawlers_that_are_not_graded_do_not_fail_the_home_page(self):
        status, summary, evidence = self.judged(group("GPTBot", "CCBot") + group("PerplexityBot"), "access.robots-agents")
        self.assertEqual(status, "pass")
        self.assertEqual(summary, "robots.txt disallows no agent acting for a user from the home page. It disallows 1 search indexer "
                                  "(PerplexityBot) and 2 other crawlers (CCBot, GPTBot) by name: counted, not graded.")
        self.assertEqual((evidence["disallowed"], evidence["disallowed_user"], evidence["disallowed_search"], evidence["disallowed_other"],
                          evidence["unnamed_agents_allowed"], evidence["tokens_checked"]),
                         ("CCBot, GPTBot, PerplexityBot", None, "PerplexityBot", "CCBot, GPTBot", True, 20))
        status, summary, _ = self.judged(group("Bytespider"), "access.robots-agents")
        self.assertEqual((status, "1 other crawler (Bytespider) by name" in summary), ("pass", True))
        for tokens in (SEARCH, OTHER, SEARCH + OTHER):
            self.assertEqual(self.judged(group(*tokens), "access.robots-agents")[0], "pass", tokens)

    def test_an_agent_acting_for_a_user_fails_the_home_page(self):
        for token in USER:
            with self.subTest(token=token):
                # As the file writes it, whatever its case.
                status, summary, evidence = self.judged(group(token.upper()) + group("GPTBot"), "access.robots-agents")
                self.assertEqual((status, evidence["disallowed_user"], evidence["disallowed_other"]), ("fail", token, "GPTBot"))
                self.assertEqual(summary, f"robots.txt disallows 1 agent(s) acting for a user from the home page, by name ({token}). "
                                          "It also disallows 1 other crawler (GPTBot).")
        status, summary, _ = self.judged(group("Claude-User"), "access.robots-agents")
        self.assertEqual((status, summary), ("fail", "robots.txt disallows 1 agent(s) acting for a user from the home page, by name (Claude-User)."))
        # Named and allowed the page: not a denial.
        self.assertEqual(self.judged(group("Claude-User", rule="Disallow: /private/"), "access.robots-agents")[0], "pass")

    def test_the_rules_for_agents_a_file_does_not_name_are_judged_on_their_own(self):
        # Every token checked is named and allowed, this client too: any other agent is still shut out.
        everyone = group("opendata-agent-check", *access.AI_TOKENS, rule="Allow: /") + group("*")
        status, summary, evidence = self.judged(everyone, "access.robots-agents")
        self.assertEqual((status, evidence["unnamed_agents_allowed"], evidence["disallowed_by_default_rules"], evidence["disallowed_user"]),
                         ("fail", False, 0, None))
        self.assertEqual(summary, "robots.txt's rules for agents it does not name disallow the home page: 0 of the 20 AI agent tokens "
                                  "checked fall under them.")
        # One user agent let in by name: the rest are under the rule, and the summary says which rule.
        status, summary, evidence = self.judged(group("opendata-agent-check", "Claude-User", rule="Allow: /") + group("GPTBot") + group("*"),
                                                "access.robots-agents")
        self.assertEqual((status, evidence["disallowed_by_default_rules"], evidence["disallowed"]), ("fail", 18, "GPTBot"))
        self.assertEqual(summary, "robots.txt's rules for agents it does not name disallow the home page: 18 of the 20 AI agent tokens "
                                  "checked fall under them, and 1 more are disallowed by name (GPTBot).")
        self.assertNotIn("Claude-User", evidence["disallowed_user"])
        self.assertEqual(len(evidence["disallowed_user"].split(", ")), 5)

    def test_the_page_is_judged_by_its_own_path(self):
        # Every token named and allowed; any other agent may not ask for /data/ itself. (A target with a query is refused.)
        robots = group("opendata-agent-check", *access.AI_TOKENS, rule="Allow: /") + group("*", rule="Disallow: /data/$")
        portal = self.portal("ckan", "/data")
        portal.routes["/robots.txt"] = page(robots.encode(), content_type="text/plain")
        for target, expected in (("/data/", ("fail", False)),):
            finding = self.by_id(self.run_on(portal, target=target, sample_size=1)[0])["access.robots-agents"]
            self.assertEqual((label(finding), finding["evidence"]["unnamed_agents_allowed"]), expected, target)
        # And a token named with the same rule.
        portal.routes["/robots.txt"] = page(group("Claude-User", rule="Disallow: /data/$").encode(), content_type="text/plain")
        for target, expected in (("/data/", "fail"),):
            self.assertEqual(label(self.by_id(self.run_on(portal, target=target, sample_size=1)[0])["access.robots-agents"]), expected, target)

    def test_no_file_is_not_a_file_that_could_not_be_read(self):
        status, summary, evidence = self.judged((404, {"Content-Type": "text/plain"}, b"none"), "access.robots-agents")
        self.assertEqual((status, summary), ("pass", "There is no robots.txt: no agent is asked to stay out."))
        self.assertEqual((evidence["unnamed_agents_allowed"], evidence["disallowed_user"], evidence["named"]), (True, None, None))
        self.assertEqual(self.judged((410, {}, b""), "access.robots-agents")[1], "There is no robots.txt: no agent is asked to stay out.")
        # Another answer in the 400s is read as no rules, and is not called a missing file (diff review).
        status, summary, _ = self.judged((406, {}, b""), "access.robots-agents")
        self.assertEqual((status, summary), ("pass", "The request for robots.txt was answered 406, which is read as no rules: "
                                                     "no agent is asked to stay out."))
        for answer, reason in (((503, {}, b""), "robots-unreachable"), ((403, {}, b""), "robots-unreachable")):
            status, summary, _ = self.judged(answer, "access.robots-agents")
            self.assertEqual(status, f"not-tested ({reason})", answer[0])
        # A file that names nobody the tool checks, and one that names some and disallows none.
        self.assertEqual(self.judged("User-agent: *\nDisallow: /private/\n", "access.robots-agents")[1],
                         "robots.txt disallows none of the 20 AI agent tokens checked from the home page.")
        self.assertEqual(self.judged(group("GPTBot", rule="Disallow: /private/"), "access.robots-agents")[1],
                         "robots.txt names 1 AI agent token(s) and disallows none of the 20 checked from the home page.")

    # access.robots-api

    def test_the_rule_ckan_ships_is_named_where_it_stopped_this_client(self):
        status, summary, evidence = self.judged(STOCK_CKAN, "access.robots-api")
        self.assertEqual((status, evidence["disallowed_to_this_client"] > 0), ("fail", True))
        self.assertTrue(summary.endswith("The file's rules for agents it does not name disallow /api/, " + SHIPPED + "."), summary)
        self.assertEqual(self.judged("User-agent: *\nDisallow: /api/\n", "access.robots-api")[1].count(SHIPPED), 1)
        for robots, why in (
                ("User-agent: *\nDisallow: /api/3/action/status_show\n", "one path, not everything under /api/"),
                ("User-agent: *\nDisallow: /api/$\nDisallow: /api/3/action/status_show\n", "/api/ itself, and one path"),
                ("User-agent: *\nDisallow: /api/oac-any-path\nDisallow: /api/3/action/status_show\n", "two paths (diff review)"),
                ("User-agent: *\nDisallow: /api\n", "not the rule as shipped"),
                ("User-agent: opendata-agent-check\nDisallow: /api/\n\nUser-agent: *\nDisallow: /api/\n", "a group that names this client"),
                ("User-agent: opendata-agent-check\nDisallow: /api/\n", "only a group that names this client"),
                ("User-agent: *\nDisallow: /\n", "the root is disallowed too"),
                ("User-agent: *\nDisallow: /$\nDisallow: /api/\n", "the shipped rule, in a file that closes the root as well")):
            status, summary, _ = self.judged(robots, "access.robots-api")
            self.assertEqual((status.split(" ")[0] in ("fail", "not-tested"), SHIPPED in summary), (True, False), why)
        self.assertEqual(self.judged("User-agent: *\nDisallow: /api/3/action/status_show\n", "access.robots-api")[0], "fail")

    def test_the_rule_is_not_named_for_a_denial_on_another_origin(self):
        # The portal is under /data, so the root's rule for /api/ stops none of its requests. One of them is sent on to
        # another origin, whose own file stops it there, at a path under /api/: not this portal's rule, and not said of it.
        other = Portal(routes={"/robots.txt": page(b"User-agent: *\nDisallow: /\n", content_type="text/plain")})
        self.addCleanup(other.close)
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        portal = self.portal("ckan", "/data", routes={"/data/api/3/action/package_list": redirect("https://files.test/api/3/action/package_list")})
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/\n", content_type="text/plain")
        document, _ = self.run_on(portal, wiring=wiring, allow_origins=["https://files.test"], sample_size=2)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual((label(finding), finding["evidence"]["disallowed_to_this_client"], SHIPPED in finding["summary"]), ("fail", 1, False))
        # The count of those on the portal's own origin is kept apart: its file is not what stopped this one, and suggest drafts no line for it.
        self.assertEqual((finding["evidence"]["disallowed_to_this_client_at_portal"], document["origins"]["https://portal.test"]["robots_group"]),
                         (0, "star"))
        files, notes = suggest.drafts(document)
        self.assertEqual((suggest.ROBOTS_DRAFT in files, notes[0][:71]),
                         (False, "No robots-draft.txt: the portal's robots.txt did not stop this tool at "))
        # Nor for a portal under a path that another rule of the same file closes: /api/ is not where its API is.
        portal = self.portal("ckan", "/data")
        portal.routes["/robots.txt"] = page(b"User-agent: *\nDisallow: /api/\nDisallow: /data/api/\n", content_type="text/plain")
        finding = self.by_id(self.run_on(portal, sample_size=2)[0])["access.robots-api"]
        self.assertEqual((label(finding), SHIPPED in finding["summary"]), ("fail", False))

    def test_a_crawler_is_counted_beside_a_file_that_was_not_read(self):
        other = Portal(routes={"/robots.txt": (503, {}, b"")})
        self.addCleanup(other.close)
        wiring = Wiring(names={"files.test": [SECOND_IP]}, routes={SECOND_IP: other.port})
        portal = self.portal("ckan", routes={"/api/3/action/package_list": redirect("https://files.test/api/3/action/package_list")})
        portal.routes["/robots.txt"] = page(b"User-agent: GPTBot\nDisallow: /api/3/action/status_show\n", content_type="text/plain")
        document, _ = self.run_on(portal, target="/", wiring=wiring, allow_origins=["https://files.test"], sample_size=2)
        finding = self.by_id(document)["access.robots-api"]
        self.assertEqual(label(finding), "not-tested (robots-unreachable)")
        self.assertTrue(finding["summary"].endswith("is unknown. It disallows one or more of them to 1 other crawler (GPTBot): counted, not graded."),
                        finding["summary"])

    def test_an_agent_acting_for_a_user_fails_the_api(self):
        for token in USER:
            with self.subTest(token=token):
                status, summary, evidence = self.judged(group(token, rule="Disallow: /api/"), "access.robots-api")
                self.assertEqual((status, evidence["user_tokens_disallowed"], evidence["ai_tokens_disallowed"],
                                  evidence["disallowed_to_this_client"]), ("fail", 1, 1, 0))
                self.assertEqual(summary, "robots.txt did not stop this client's API requests, but disallows one or more of the same "
                                          f"requests to 1 of the 6 agents acting for a user that were checked ({token}).")
        status, summary, evidence = self.judged(group("Claude-User", "GPTBot", "DuckAssistBot", rule="Disallow: /api/"), "access.robots-api")
        self.assertEqual((status, evidence["user_tokens_disallowed"], evidence["search_tokens_disallowed"], evidence["other_tokens_disallowed"],
                          evidence["ai_tokens_disallowed"]), ("fail", 1, 1, 1, 3))
        self.assertTrue(summary.endswith("(Claude-User). It disallows one or more of them to 1 search indexer (DuckAssistBot) and "
                                         "1 other crawler (GPTBot): counted, not graded."), summary)

    def test_crawlers_that_are_not_graded_do_not_fail_the_api(self):
        status, summary, evidence = self.judged(group(*SEARCH, *OTHER, rule="Disallow: /api/"), "access.robots-api")
        self.assertEqual((status, evidence["user_tokens_disallowed"], evidence["search_tokens_disallowed"], evidence["other_tokens_disallowed"],
                          evidence["ai_tokens_disallowed"]), ("pass", 0, 4, 10, 14))
        self.assertRegex(summary, r"\Arobots\.txt allowed all \d+ API requests this run set out to make, to this client and to the 6 agents "
                                  r"acting for a user that were checked\. It disallows one or more of them to 4 search indexers and "
                                  r"10 other crawlers: counted, not graded\.\Z")
        # Three of a kind are named, and no more.
        summary = self.judged(group("GPTBot", "CCBot", "ClaudeBot", rule="Disallow: /api/"), "access.robots-api")[1]
        self.assertTrue(summary.endswith("to 3 other crawlers (CCBot, ClaudeBot, GPTBot): counted, not graded."), summary)
        summary = self.judged(group("GPTBot", "CCBot", "ClaudeBot", "Bytespider", rule="Disallow: /api/"), "access.robots-api")[1]
        self.assertTrue(summary.endswith("to 4 other crawlers: counted, not graded."), summary)
        status, summary, evidence = self.judged("User-agent: *\nDisallow: /private/\n", "access.robots-api")
        self.assertEqual((status, evidence["ai_tokens_disallowed"]), ("pass", 0))
        self.assertRegex(summary, r"\Arobots\.txt allowed all \d+ API requests this run set out to make, to this client and to the 6 agents "
                                  r"acting for a user that were checked\.\Z")

    def test_past_the_requests_judged_a_denial_to_a_user_agent_still_fails(self):
        for token, expected in (("Claude-User", "fail"), ("GPTBot", "not-tested (budget)")):
            with unittest.mock.patch.object(access, "MAX_TARGETS", 1):
                status, summary, evidence = self.judged(group(token, rule="Disallow: /api/"), "access.robots-api")
            self.assertEqual((status, evidence["ai_tokens_disallowed"]), (expected, 1), token)
            if token == "GPTBot":
                self.assertIn("with no denial to an agent acting for a user among them; the rest were not. It disallows one or more of "
                              "them to 1 other crawler (GPTBot): counted, not graded.", summary)


if __name__ == "__main__":
    unittest.main()
