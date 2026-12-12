"""suggest: drafts of robots.txt lines and an llms.txt from a check run (phases/suggest.md)."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from opendata_agent_check import robots, suggest
from opendata_agent_check.checks.access import WAIVABLE

from .test_cli import run as cli
from .test_disallowed_api import STOCK, Case

MARK = "INJECTED-9f3"


def target(url):
    parts = urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")


def with_lines(lines, file=STOCK, optional=False):
    """The file with the lines put inside its * group, as the draft says to; with the commented lines taken up, or not."""
    lines = [line.removeprefix("# ") for line in lines] if optional else lines
    return robots.parse(file + ("\n".join(lines) + "\n").encode())


class Routes(Case):
    def test_the_lines_admit_every_api_request_a_run_makes_and_nothing_beside_them(self):
        for platform, other in (("ckan", "dkan"), ("dkan", "ckan")):
            document, fetcher, _ = self.run_on(self.portal(platform))
            asked = [target(entry["url"]) for entry in fetcher.log.entries
                     if entry["purpose"] in WAIVABLE and entry["purpose"] != f"detect-{other}"]
            self.assertGreater(len(asked), 10, platform)
            before, after = robots.parse(STOCK), with_lines(suggest.robots_lines(platform, ""))
            for path in asked:
                self.assertEqual((before.allowed(path), after.allowed(path)), (False, True), path)
            # One route each, bounded: not a route with a longer name, not the rest of the API, not what else the file disallows.
            for path in ("/api/3/action/package_show_private?id=x", "/api/3/action/package_showx", "/api/3/action/package_create",
                         "/api/3/action/", "/api/1/searching", "/api/1/metastore/schemas/dataset", "/api/1/datastore/import/x",
                         "/api/1x", "/api/2/x", "/dataset/rate/1", "/revision/2"):
                self.assertFalse(after.allowed(path), (platform, path))
            # What lies beneath an item is admitted with it, as the draft says, and kept out by the lines it offers as comments,
            # which still admit every request the run made.
            taken = with_lines(suggest.robots_lines(platform, ""), optional=True)
            self.assertTrue(all(taken.allowed(path) for path in asked), platform)
            for path in ("/api/1/metastore/schemas/data-dictionary/items/demo/revisions", "/api/1/metastore/schemas/dataset/items/a/docs",
                         "/api/1/datastore/query/a/0"):
                self.assertEqual((after.allowed(path), taken.allowed(path)), (platform == "dkan", False), (platform, path))

    def test_the_lines_close_nothing_a_file_allows(self):
        # A file that stops one route only: with the draft in, every path it allowed is still allowed.
        narrow = b"User-agent: *\nDisallow: /api/1/search\n"
        for platform in ("ckan", "dkan"):
            lines = suggest.robots_lines(platform, "")
            self.assertTrue(all(line.startswith(("Allow: ", "# Disallow: ")) for line in lines), lines)
            before, after = robots.parse(narrow), with_lines(lines, narrow)
            for path in ("/api/1/metastore/schemas/dataset/items/a/revisions", "/api/1/metastore/schemas/dataset/items/a?x=b/c",
                         "/api/1/datastore/query/a/0", "/api/3/action/package_create", "/dataset/a", "/"):
                self.assertEqual((before.allowed(path), after.allowed(path)), (True, True), (platform, path))

    def test_the_lines_carry_a_plain_base_path_and_no_other(self):
        lines = suggest.robots_lines("ckan", "/data")
        self.assertEqual(lines[:2], ["Allow: /data/api/3/action/status_show$", "Allow: /data/api/3/action/status_show?"])
        self.assertEqual(suggest.robots_lines("dkan", "")[4:6], ["Allow: /api/1/metastore/schemas/dataset/items/",
                                                                 "# Disallow: /api/1/metastore/schemas/dataset/items/*/"])
        rules = with_lines(lines, b"User-agent: *\nDisallow: /data/api/\nDisallow: /api/\nDisallow: /data2/\n")
        self.assertEqual([rules.allowed(path) for path in ("/data/api/3/action/package_show?id=a", "/api/3/action/package_show?id=a",
                                                             "/data2/api/3/action/package_show?id=a")], [True, False, False])
        for text, said in (("", ""), ("/", ""), ("/data", "/data"), ("/a/b-c_d.e~f", "/a/b-c_d.e~f"), ("/team*", None), ("/a$", None),
                           ("/a%2Fb", None), ("REDACTED", None), ("/a/", None), ("data", None), ("/a?b", None), ("/a b", None),
                           ("/a\nAllow: /", None), (None, None), ("/" + "a" * 61, None),
                           ("/data/..", None), ("/./data", None), ("/..", None), ("/a/.b/..c", "/a/.b/..c")):
            self.assertEqual(suggest.base_path(text), said, text)

    def test_a_longer_disallow_in_the_file_still_wins_as_the_draft_says(self):
        rules = with_lines(suggest.robots_lines("ckan", ""), STOCK + b"Disallow: /api/3/action/package_show?id=secret-dataset\n")
        self.assertEqual((rules.allowed("/api/3/action/package_show?id=secret-dataset"), rules.allowed("/api/3/action/package_show?id=a")),
                         (False, True))


class Drafts(Case):
    def blocked(self):
        return self.run_on(self.portal("ckan"), waived=())[0]

    def test_a_blocked_run_gets_lines_only_on_the_operators_word_for_the_platform(self):
        document = self.blocked()
        self.assertIsNone(document["platform"])
        files, notes = suggest.drafts(document)
        self.assertEqual((list(files), notes), ([suggest.LLMS_DRAFT], [f"No {suggest.ROBOTS_DRAFT}: the run did not detect the platform. "
                                                                        "Give --platform and --base-path."]))
        self.assertIn("TODO: where the API is", files[suggest.LLMS_DRAFT])
        self.assertNotIn("/api/", files[suggest.LLMS_DRAFT])
        files, notes = suggest.drafts(document, "ckan", "/")
        self.assertEqual((sorted(files), notes), ([suggest.LLMS_DRAFT, suggest.ROBOTS_DRAFT], []))
        draft = files[suggest.ROBOTS_DRAFT]
        day = document["run"]["started"][:10]
        self.assertTrue(draft.startswith(f"# DRAFT lines for robots.txt, written by opendata-agent-check {suggest.__version__} "
                                         f"from a run of https://portal.test on {day}.\n# Not a recommendation of whom to admit"), draft)
        self.assertIn("(CKAN, installed at /: the operator's word (--platform, --base-path), not detected by the run)", draft)
        self.assertEqual(draft.split("\n\n", 1)[1].splitlines(), suggest.robots_lines("ckan", ""))
        self.assertIn("TODO: confirm; the platform was not detected by the run", files[suggest.LLMS_DRAFT])
        self.assertIn("- `https://portal.test/data/api/3/action/package_show?id=DATASET_ID`: one dataset's metadata",
                      suggest.drafts(document, "ckan", "/data")[0][suggest.LLMS_DRAFT])
        # Both or neither, and a base a rule can hold.
        for platform, base in (("ckan", None), (None, "/"), ("ckan", "/te*am"), ("ckan", "data"), ("plone", "/")):
            with self.assertRaises(suggest.SuggestError, msg=(platform, base)):
                suggest.drafts(document, platform, base)

    def test_a_run_that_detected_the_platform_is_taken_at_its_word(self):
        document = self.run_on(self.portal("ckan"))[0]  # made with --test-disallowed-api
        self.assertEqual(document["platform"]["name"], "ckan")
        files, notes = suggest.drafts(document)
        self.assertEqual(notes, [])
        self.assertIn("(CKAN, installed at /, as the run detected)", files[suggest.ROBOTS_DRAFT])
        llms = files[suggest.LLMS_DRAFT]
        self.assertIn(f"This portal runs CKAN {document['platform']['version']}. Its API answers JSON; public data needs no key.\n", llms)
        self.assertNotIn("TODO: confirm", llms)
        with self.assertRaises(suggest.SuggestError):
            suggest.drafts(document, "dkan", "/")
        with self.assertRaises(suggest.SuggestError):
            suggest.drafts(document, None, "/x")
        # Under a path: the run's, where a rule can hold it; no line where it cannot.
        document["platform"]["base_path"] = "/data"
        self.assertIn("\nAllow: /data/api/3/action/status_show$\n", suggest.drafts(document)[0][suggest.ROBOTS_DRAFT])
        for path in ("REDACTED", "/te*am", "/a%2Fb"):
            document["platform"]["base_path"] = path
            files, notes = suggest.drafts(document)
            self.assertEqual((list(files), notes), ([suggest.LLMS_DRAFT], [
                f"No {suggest.ROBOTS_DRAFT}: the path the portal is installed under cannot be written into a robots.txt rule as it stands."]))
            self.assertNotIn("/api/3/", files[suggest.LLMS_DRAFT])

    def test_no_lines_where_the_star_group_is_not_what_stopped_this_tool(self):
        named = b"User-agent: opendata-agent-check\nAllow: /\n\n" + STOCK
        files, notes = suggest.drafts(self.run_on(self.portal("ckan", robots=named), waived=())[0])
        self.assertEqual(list(files), [suggest.LLMS_DRAFT])
        self.assertTrue(notes[0].startswith(f"No {suggest.ROBOTS_DRAFT}: the portal's robots.txt did not stop this tool at the API."), notes)
        own = b"User-agent: opendata-agent-check\nDisallow: /api/\n\nUser-agent: *\nAllow: /\n"
        document = self.run_on(self.portal("ckan", robots=own))[0]
        self.assertEqual(document["origins"]["https://portal.test"]["robots_group"], "specific")
        files, notes = suggest.drafts(document)
        self.assertEqual(list(files), [suggest.LLMS_DRAFT])
        self.assertTrue(notes[0].startswith(f"No {suggest.ROBOTS_DRAFT}: the rules that stopped this tool are not those of the group"), notes)
        files, notes = suggest.drafts(self.run_on(self.portal("dkan", robots=b"User-agent: *\nAllow: /\n"))[0])
        self.assertEqual(notes[0], f"No {suggest.ROBOTS_DRAFT}: the run did not find robots.txt disallowing an API request.")

    def test_the_llms_draft_holds_what_the_run_measured_and_marks_the_rest(self):
        document = self.run_on(self.portal("dkan", robots=b"User-agent: *\nAllow: /\nCrawl-delay: 2.5\n"))[0]
        self.assertEqual(suggest.drafts(document), ({}, [  # the fixture has an llms.txt
            f"No {suggest.ROBOTS_DRAFT}: the run did not find robots.txt disallowing an API request.",
            f"No {suggest.LLMS_DRAFT}: the portal has an llms.txt."]))
        absent = next(f for f in document["findings"] if f["id"] == "access.llms-txt")
        absent["status"] = "fail"
        llms = suggest.drafts(document)[0][suggest.LLMS_DRAFT]
        self.assertTrue(llms.startswith("<!-- DRAFT of an llms.txt, written by opendata-agent-check "), llms)
        for line in ("serve the file at https://portal.test/llms.txt -->", "# TODO: the portal's name", "This portal runs DKAN. Its API",
                     "- `https://portal.test/api/1/datastore/query/TABLE_ID?limit=100&offset=0`: rows of a table",
                     "- [API description](https://portal.test/api/1): machine-readable, published by the portal",
                     "Please wait 2.5 seconds between requests, as robots.txt asks.",
                     "- TODO: the address of the DCAT-US catalogue (the run read one; it does not record where it was found)",
                     "- TODO: the licence the data is under", "- TODO: whom to contact"):
            self.assertIn(line, llms)
        self.assertNotIn("MCP", llms)
        # A description link is written only as the portal's own, plain address.
        described = next(f for f in document["findings"] if f["id"] == "api.description")["evidence"]
        for url in ("https://other.test/api/1", "https://portal.test/api/1?x=1", "https://portal.test/a)b", "javascript:alert(1)",
                    "https://portal.test/api/1\n- [x](https://evil.test/)", 7):
            described["url"] = url
            self.assertNotIn("[API description]", suggest.drafts(document)[0][suggest.LLMS_DRAFT], url)
        described.update(url="https://portal.test/api/1", description="none")
        self.assertNotIn("[API description]", suggest.drafts(document)[0][suggest.LLMS_DRAFT])
        # An MCP server's own address is never written.
        document["mcp"] = {"endpoint": {"origin": "https://mcp.test", "path": "/secret-path"}}
        self.assertIn("## MCP server\n\n- TODO: the server's public endpoint", (text := suggest.drafts(document)[0][suggest.LLMS_DRAFT]))
        self.assertNotIn("mcp.test", text)
        self.assertNotIn("secret-path", text)

    def test_no_text_of_a_results_file_reaches_a_draft(self):
        clean = self.run_on(self.portal("ckan"))[0]
        kept = {"origin", "started", "name", "schema_version", "id", "status", "robots_group"}

        def plant(value, key=None):
            if isinstance(value, dict):
                return {name: plant(inner, name) for name, inner in value.items()}
            if isinstance(value, list):
                return [plant(inner, key) for inner in value]
            return f"{value}\n{MARK}](https://evil.test/) `{MARK}`" if isinstance(value, str) and key not in kept else value

        document = plant(clean)
        document["origins"] = {"https://portal.test": dict(clean["origins"]["https://portal.test"], crawl_delay_seconds=f"3\n{MARK}")}
        document["platform"]["base_path"] = ""
        files, _ = suggest.drafts(document)
        self.assertEqual(sorted(files), [suggest.LLMS_DRAFT, suggest.ROBOTS_DRAFT])
        for text in files.values():
            self.assertNotIn(MARK, text)
            self.assertNotIn("evil.test", text)
        self.assertIn("This portal runs CKAN. Its API", files[suggest.LLMS_DRAFT])  # a version that is not one is left out
        self.assertNotIn("Please wait", files[suggest.LLMS_DRAFT])
        # What is kept is parsed, and a value that is not what it should be ends the command.
        for section, key, value in (("run", "origin", "https://portal.test/\n# x"), ("run", "origin", "https://portal.test/path"),
                                    ("run", "origin", "https://user@portal.test"), ("run", "origin", "ftp://portal.test"),
                                    ("run", "origin", "https://PORTAL.test"), ("run", "origin", None),
                                    ("run", "started", "2026-12-11T00:00:00+00:00\nAllow: /"), ("run", "started", "yesterday"),
                                    ("run", "started", None)):
            document = copy.deepcopy(clean)
            document[section][key] = value
            with self.assertRaises(suggest.SuggestError, msg=value):
                suggest.drafts(document)
        for delay, said in ((float("inf"), False), (float("nan"), False), (-1, False), (0, False), (True, False), (99999, False),
                            (10 ** 400, False), (3600, True), (10, True)):
            document = copy.deepcopy(clean)
            document["origins"]["https://portal.test"]["crawl_delay_seconds"] = delay
            self.assertEqual("Please wait" in suggest.drafts(document)[0][suggest.LLMS_DRAFT], said, delay)
        # A count that is not one is no denial: of all the run's, and of those at the portal itself.
        for key in ("disallowed_to_this_client", "disallowed_to_this_client_at_portal"):
            for count in (True, "3", -1, None, 2.0, 0):
                document = copy.deepcopy(clean)
                next(f for f in document["findings"] if f["id"] == "access.robots-api")["evidence"][key] = count
                self.assertEqual(list(suggest.drafts(document)[0]), [suggest.LLMS_DRAFT], (key, count))
        # A run from before the second count was kept says nothing of where it was stopped.
        document = copy.deepcopy(clean)
        del next(f for f in document["findings"] if f["id"] == "access.robots-api")["evidence"]["disallowed_to_this_client_at_portal"]
        files, notes = suggest.drafts(document)
        self.assertEqual((list(files), notes[0].endswith("(it was made with an earlier version). Run check again with this version.")),
                         ([suggest.LLMS_DRAFT], True))
        # A platform the file names that this tool does not know is no platform.
        document = copy.deepcopy(clean)
        document["platform"]["name"] = f"ckan\n{MARK}"
        files, notes = suggest.drafts(document)
        self.assertEqual((list(files), MARK in "".join(files.values()) + "".join(notes)), ([suggest.LLMS_DRAFT], False))


class Command(Case):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def saved(self, document, name="run"):
        (self.dir / name).mkdir()
        (self.dir / name / "results.json").write_text(json.dumps(document))
        return str(self.dir / name)

    def test_the_command_writes_drafts_says_what_it_left_out_and_replaces_nothing(self):
        run = self.saved(self.run_on(self.portal("ckan"), waived=())[0])
        out = str(self.dir / "out")
        code, stdout, stderr = cli(["suggest", run, "--out", out])
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(stdout.splitlines(), [
            f"No {suggest.ROBOTS_DRAFT}: the run did not detect the platform. Give --platform and --base-path.",
            f"Wrote {suggest.LLMS_DRAFT} to {out}. They are drafts: read and edit them before anything is published."])
        self.assertEqual(os.listdir(out), [suggest.LLMS_DRAFT])
        # The file, as well as its directory; both drafts; nothing replaced, and nothing half-written.
        code, stdout, stderr = cli(["suggest", run + "/results.json", "--out", out, "--platform", "ckan", "--base-path", "/"])
        self.assertEqual((code, stdout, stderr), (2, "", f"opendata-agent-check: the output directory already holds {suggest.LLMS_DRAFT}\n"))
        self.assertEqual(os.listdir(out), [suggest.LLMS_DRAFT])
        both = str(self.dir / "both")
        code, stdout, stderr = cli(["suggest", run, "--out", both, "--platform", "ckan", "--base-path", "/"])
        self.assertEqual((code, stderr, stdout), (0, "", f"Wrote {suggest.ROBOTS_DRAFT} and {suggest.LLMS_DRAFT} to {both}. They are drafts: "
                                                           "read and edit them before anything is published.\n"))
        self.assertEqual(sorted(os.listdir(both)), [suggest.LLMS_DRAFT, suggest.ROBOTS_DRAFT])
        self.assertIn("\nAllow: /api/3/action/datastore_search?\n", (Path(both) / suggest.ROBOTS_DRAFT).read_text())
        for arguments in (["--platform", "ckan"], ["--base-path", "/"], ["--platform", "ckan", "--base-path", "x"], ["--platform", "plone"]):
            code, stdout, stderr = cli(["suggest", run, "--out", str(self.dir / "never"), *arguments])
            self.assertEqual((code, stdout), (2, ""), arguments)
        self.assertFalse((self.dir / "never").exists())

    def test_what_is_not_a_check_run_of_this_schema_is_refused(self):
        document = self.run_on(self.portal("ckan"), waived=())[0]
        for path, said in ((self.saved({"schema_version": "0.5"}, "broken"), "the run: a file does not match the results schema, version 0.5"),
                           (str(self.dir / "absent"), "the run: a results file could not be read")):
            code, stdout, stderr = cli(["suggest", path, "--out", str(self.dir / "never")])
            self.assertEqual((code, stdout, stderr), (2, "", f"opendata-agent-check: {said}\n"))
        # A file the reader accepts, of an older schema or of a task run.
        real = suggest.load
        self.addCleanup(setattr, suggest, "load", real)
        for change, said in (({"schema_version": "0.4"}, "the run's results are of schema 0.4; suggest reads 0.5. Run check again with this version"),
                             ({"tasks": {"conditions": []}}, "the run is a task run; suggest reads a check run")):
            suggest.load = lambda path, which, change=change: dict(copy.deepcopy(document), **change)
            code, stdout, stderr = cli(["suggest", "anything", "--out", str(self.dir / "never")])
            self.assertEqual((code, stdout, stderr), (2, "", f"opendata-agent-check: {said}\n"))
        self.assertFalse((self.dir / "never").exists())

    def test_nothing_to_draft_writes_nothing(self):
        document = self.run_on(self.portal("dkan", robots=b"User-agent: *\nAllow: /\n"))[0]
        next(f for f in document["findings"] if f["id"] == "access.llms-txt")["status"] = "pass"
        code, stdout, _ = cli(["suggest", self.saved(document), "--out", str(self.dir / "none")])
        self.assertEqual((code, stdout.splitlines()[-1], (self.dir / "none").exists()), (0, "Nothing was drafted.", False))

    def test_both_files_or_none_and_never_through_a_link(self):
        out = self.dir / "out"
        out.mkdir()
        elsewhere = self.dir / "elsewhere.txt"
        elsewhere.write_text("kept")
        (out / suggest.LLMS_DRAFT).symlink_to(elsewhere)
        files = {suggest.ROBOTS_DRAFT: "a\n", suggest.LLMS_DRAFT: "b\n"}
        with self.assertRaises(FileExistsError):
            suggest.write(str(out), files)
        self.assertEqual((sorted(os.listdir(out)), elsewhere.read_text()), ([suggest.LLMS_DRAFT], "kept"))
        fresh = self.dir / "fresh"
        suggest.write(str(fresh), files)
        self.assertEqual({name: (fresh / name).read_text() for name in sorted(os.listdir(fresh))},
                         {suggest.LLMS_DRAFT: "b\n", suggest.ROBOTS_DRAFT: "a\n"})


if __name__ == "__main__":
    unittest.main()
