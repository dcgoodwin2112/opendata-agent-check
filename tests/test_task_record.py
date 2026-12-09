"""Stage 9a: a task run as it is written, reported and compared."""

import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check import compare
from opendata_agent_check.redact import Redactor
from opendata_agent_check.results import OUTPUT_FILES, load_schema, validate
from opendata_agent_check.tasks import record
from opendata_agent_check.tasks.model import Reply
from opendata_agent_check.tasks.runner import Admitted, Options, Skipped, TaskResult
from opendata_agent_check.tasks.scripted import Scripted
from opendata_agent_check.tasks.solver import Trial

from .model_fake import Recording
from .test_cli import run as cli
from .test_task_runner import BASE, Base, Oracle

SHA = "a" * 64


class Hosted(Oracle):
    provider = "anthropic"  # a record names one of the providers this tool has


class Named(Recording):
    provider = "anthropic"

    def __init__(self, replies, name):
        super().__init__(replies)
        self.name = name


def trial(question, condition, outcome, attempt=1, reason=None, judged=False):
    return Trial(question, condition, attempt, outcome=outcome, reason=reason, judged=judged, turns=1, requests=1)


def made():
    """Two questions, two attempts, four conditions asked for: `mcp` unavailable; `fetch` closed during the
    second pass; one `alone` trial cut by a provider error."""
    result = TaskResult()
    result.conditions = {"alone": {"available": True, "reason": None, "closed": None},
                         "fetch": {"available": True, "reason": None, "closed": "portal-budget"},
                         "fetch-guided": {"available": True, "reason": None, "closed": None},
                         "mcp": {"available": False, "reason": "no-mcp", "closed": None}}
    result.questions = [Admitted("q1", "row-count", "asked", None, "f1"), Admitted("q2", "hand", "asked"),
                        Admitted("q3", "row-count", "stale", None, "f3")]
    result.trials = [
        trial("q1", "alone", "wrong"), trial("q1", "fetch", "correct"), trial("q1", "fetch-guided", "correct"),
        trial("q2", "alone", "no-answer"), trial("q2", "fetch", "wrong"), trial("q2", "fetch-guided", "correct", judged=True),
        trial("q1", "alone", "provider-error", 2, "overloaded"), trial("q1", "fetch", "limit", 2, "portal-requests"),
        trial("q1", "fetch-guided", "correct", 2), trial("q2", "alone", "correct", 2), trial("q2", "fetch-guided", "wrong", 2)]
    result.skipped = [Skipped("q2", "fetch", 2, "portal-budget")]
    result.bounds = {"trials": 16, "model_requests": 192, "tokens_allowance": 1000, "portal_requests": 50, "mcp_calls": 0,
                     "mcp_requests": 0}
    result.used = {"tokens_recorded": 10, "model_requests_written": 11, "model_requests_charged": 12, "portal_requests": 9,
                   "mcp_requests": 0, "mcp_calls": 0}
    return result


class Counting(unittest.TestCase):
    def test_counts_are_of_completed_trials_and_a_cut_trial_is_never_wrong(self):
        table = record.counts(made())
        self.assertEqual(sorted(table), ["alone", "fetch", "fetch-guided"])  # the unavailable one has no row
        self.assertEqual(table["alone"], {"completed": 3, "correct": 1, "wrong": 1, "no_answer": 1, "judged": 0,
                                          "ungraded": 0, "cut": {"provider-error.overloaded": 1}, "skipped": 0})
        self.assertEqual(table["fetch"], {"completed": 2, "correct": 1, "wrong": 1, "no_answer": 0, "judged": 0,
                                          "ungraded": 0, "cut": {"limit.portal-requests": 1}, "skipped": 1})
        self.assertEqual(table["fetch-guided"], {"completed": 4, "correct": 3, "wrong": 1, "no_answer": 0, "judged": 1,
                                                 "ungraded": 0, "cut": {}, "skipped": 0})
        # An answer no rule could score and no judge was asked about ran to its end: it is not cut short,
        # not wrong, and not among the completed.
        result = made()
        result.trials.append(trial("q2", "alone", "ungraded", 3, "no-judge"))
        row = record.counts(result)["alone"]
        self.assertEqual((row["ungraded"], row["cut"], row["completed"], row["wrong"]), (1, {"provider-error.overloaded": 1}, 3, 1))

    def test_pairs_are_those_completed_in_both(self):
        self.assertEqual(record.pairs(made()), [
            {"a": "alone", "b": "fetch", "both": 2, "a_correct": 0, "b_correct": 1},
            # Attempt 2 of q1 was cut in `alone`: it is in no pair, though the other condition got it right.
            {"a": "alone", "b": "fetch-guided", "both": 3, "a_correct": 1, "b_correct": 2},
            {"a": "fetch", "b": "fetch-guided", "both": 2, "a_correct": 1, "b_correct": 2}])

    def test_a_run_with_a_skipped_trial_or_an_early_end_is_not_complete(self):
        skipped, ended, whole = made(), made(), made()
        ended.skipped, ended.ended, whole.skipped = [], "time", []
        every = {"alone": {"available": True}, "fetch": {"available": True}}
        asked = [{"status": "asked"}]
        self.assertEqual([record.complete({"ended": r.ended, "skipped": r.skipped, "conditions": every, "questions": asked, "trials": [1]})
                          for r in (skipped, ended, whole)], [False, False, True])
        done = {"ended": None, "skipped": [], "conditions": every, "questions": asked, "trials": [1]}
        # A condition that was asked for and could not run, or was never reached; a question of the file that was
        # not asked; an origin that stopped: each is a run that did not do all it was asked.
        for state in (False, None):
            self.assertFalse(record.complete(dict(done, conditions=dict(every, mcp={"available": state}))))
        self.assertEqual(record.incomplete(dict(done, questions=asked + [{"status": "stale"}, {"status": "ungradable"}])),
                         ["2 question(s) of the file were not asked"])
        self.assertEqual(record.incomplete(done, {"https://portal.test": {"stopped": "refused-earlier"}}),
                         ["an origin stopped answering this client, or was stopped"])
        self.assertEqual((record.incomplete(done, {"https://portal.test": {"stopped": None}}), record.complete(done)), ([], True))
        self.assertEqual(record.incomplete(dict(done, ended="tokens", skipped=[1, 2], trials=[1])),
                         ["the run ended early (tokens)", "2 scheduled trial(s) were not run"])
        # Ended before any trial: questions admission called "asked" were put to no one, and that is said.
        self.assertEqual(record.incomplete(dict(done, ended="portal-budget", trials=[])),
                         ["the run ended early (portal-budget)", "no question was put to a model"])

    def test_what_says_which_model_it_was(self):
        long = "m" * 120
        ids = [record.identity("anthropic", long), record.identity("anthropic", long + "x"),  # the same when cut to 100
               record.identity("openai", "m", "https://one.test/v1"), record.identity("openai", "m", "https://two.test/v1"),
               record.identity("scripted", "script", script=b"one"), record.identity("scripted", "script", script=b"two")]
        self.assertEqual(len(set(ids)), 6)
        self.assertTrue(all(record.word(value) and len(value) == 64 for value in ids))
        self.assertNotIn("one.test", "".join(ids))
        # An address with a path of its own can hold an access code: nothing is derived from it.
        self.assertIsNone(record.identity("openai", "m", "https://gateway.test/tenant-Zx9Qv7/v1"))
        self.assertEqual(record.identity("openai", "m", "https://One.test/v1/"), ids[2])

    def test_validation_is_bounded(self):
        document = {"tasks": {"trials": [{}] * 2001}}
        schema = {"type": "object", "properties": {"tasks": load_schema()["properties"]["tasks"]}}
        errors = validate(document, schema)
        self.assertIn("$.tasks.trials: too many items", errors)
        self.assertFalse([error for error in errors if "trials[" in error])  # no row of it was looked at
        errors = validate({"tasks": {"trials": [{}] * 2000}}, schema)
        self.assertTrue(0 < len(errors) < 120)  # and a list within the limit stops being read once it has failed

    def test_only_fixed_words_are_written(self):
        result = made()
        result.trials[0].reason = "a model wrote this"  # no such reason exists: were one to, it is not written
        result.questions.append(Admitted("q4", "row-count", "ungradable", "see https://internal.test/x?key=1"))
        result.ended = "tokens"
        redactor = Redactor()
        redactor.register_secret("sk-live-0123456789")
        section = record.section(result, model=Named([], "m-sk-live-0123456789"), options=Options(), redactor=redactor,
                                 questions_sha256=SHA, hosted="provider",
                                 profile={"name": "sk-live-0123456789", "version": "1", "sha256": SHA})
        self.assertEqual(section["profile"], {"name": "other", "version": "1", "sha256": SHA})
        text = json.dumps(section)
        for absent in ("a model wrote this", "internal.test", "sk-live-0123456789"):
            self.assertNotIn(absent, text)
        self.assertEqual((section["trials"][0]["reason"], section["questions"][3]["reason"], section["ended"]), (None, None, "tokens"))
        self.assertEqual(section["counts"]["alone"]["cut"], {"provider-error.overloaded": 1})
        self.assertEqual(section["questions_file"], {"sha256": SHA, "questions": 4})
        self.assertEqual((section["limits"]["model_requests"], section["limits"]["model_call_seconds"]), (None, None))
        from opendata_agent_check.fetcher import ModelLimits
        capped = record.section(result, model=Named([], "m"), options=Options(), redactor=redactor, questions_sha256=SHA,
                                model_limits=ModelLimits(max_requests=77))
        self.assertEqual((capped["limits"]["model_requests"], capped["limits"]["model_call_seconds"]), (77, 60.0))
        self.assertIn("usage_estimated", capped["trials"][0])
        self.assertFalse(record.complete(section))


class Written(Base):
    def go(self, model=None, **options):
        return super().go(model or Hosted(self.answers), **options)

    def section(self, result=None, model=None, judge=None, **options):
        result = result if result is not None else self.result
        section = record.section(result, model=model or self.model, options=self.task.options, questions_sha256=SHA,
                                 redactor=self.fetcher.redactor, hosted="provider", judge=judge,
                                 model_id=record.identity("anthropic", "oracle"), judge_id=judge and record.identity("anthropic", judge.name))
        self.run_.results.set_tasks(section)
        document = json.loads(json.dumps(self.run_.results.document()))
        self.assertEqual(validate(document, load_schema()), [])
        return document

    def test_a_run_validates_and_holds_no_findings_no_sample_and_no_text(self):
        self.start()
        self.questions += self.hand_questions(2)
        self.go()
        document = self.section()
        tasks = document["tasks"]
        self.assertEqual((document["schema_version"], document["findings"], document["sample"]), ("0.4", [], None))
        self.assertTrue(document["run"]["complete"])
        self.assertEqual(len(tasks["trials"]), len(self.result.trials))
        self.assertEqual(set(tasks["trials"][0]), set(record._TRIAL))
        self.assertEqual({c: row["completed"] for c, row in tasks["counts"].items()},
                         {c: len(self.questions) for c in ("alone", "fetch", "fetch-guided", "mcp")})
        self.assertEqual((tasks["guidance_requested"], tasks["guidance"], tasks["prompt_version"]), ("adapter", "adapter", "1"))
        self.assertEqual((tasks["used"]["completions"], tasks["used"]["model_requests_written"] > 0), (None, True))
        text = json.dumps(tasks)
        for answer in list(self.answers.values()) + ["blue", "What is code"]:
            if len(answer) > 3:  # a one-digit count is in any file
                self.assertNotIn(answer, text)
        # A check run's file says it is not a task run's.
        self.start()
        self.assertIsNone(json.loads(json.dumps(self.run_.results.document()))["tasks"])

    def test_a_run_schedules_no_more_trials_than_a_file_holds(self):
        from opendata_agent_check.tasks import runner

        self.start()
        tasks = load_schema()["properties"]["tasks"]["properties"]
        self.assertEqual((tasks["trials"]["maxItems"], tasks["skipped"]["maxItems"]), (runner.MAX_TRIALS, runner.MAX_TRIALS))
        many = self.hand_questions(1) * 50
        runner.TaskRun(self.run_, Hosted(self.answers), many, Options(attempts=10))  # 50 x 4 x 10: the limit itself
        with self.assertRaises(ValueError) as refused:
            runner.TaskRun(self.run_, Hosted(self.answers), many + many[:1], Options(attempts=10))
        self.assertEqual(str(refused.exception), "a task run schedules at most 2000 trials")

    def test_a_run_that_ended_before_setup(self):
        self.start()
        self.go(questions=[])
        document = self.section()
        tasks = document["tasks"]
        self.assertEqual((tasks["ended"], document["run"]["complete"], tasks["counts"], tasks["pairs"]), ("no-question", False, {}, []))
        self.assertEqual(tasks["conditions"], {c: {"available": None, "reason": None, "closed": None}
                                               for c in ("alone", "fetch", "fetch-guided", "mcp")})
        report = self.run_.results.report(document)
        self.assertIn("**The run is incomplete:** the run ended early (no-question); no question was put to a model; not every condition asked for could run "
                      "(alone, fetch, fetch-guided, mcp).", report)
        self.assertEqual(report.count("| not reached |"), 4)

    def test_a_skipped_trial_makes_the_run_incomplete(self):
        self.start()
        self.go(max_tokens=300)
        self.assertTrue(self.result.skipped)
        self.assertFalse(self.section()["run"]["complete"])

    def test_a_scripted_model_made_no_request(self):
        self.start(hand=2)
        self.go(model=Scripted([{"answer": "blue"}]), conditions=("alone",))
        tasks = self.section()["tasks"]
        self.assertEqual((tasks["model"]["provider"], tasks["model"]["name"], tasks["model"]["hosted"]), ("scripted", "scripted", None))
        self.assertEqual((tasks["used"]["completions"], tasks["used"]["model_requests_written"], tasks["used"]["model_requests_charged"]),
                         (2, None, None))
        self.assertEqual([entry for entry in self.fetcher.log.entries if entry.get("path") == "model"], [])

    def test_the_report(self):
        self.start(mcp=None)
        n = len(self.questions)
        judge = Named([Reply(text="CORRECT", usage=(5, 1), stop="end")], "judge-model")
        self.go(conditions=("alone", "fetch", "mcp"))
        document = self.section(judge=judge)
        report = self.run_.results.report(document)
        self.assertTrue(report.startswith("# opendata-agent-check task report"))
        self.assertNotIn("%", report)
        self.assertIn(f"| alone | 0 of {n} | 0 | {n} | 0 | 0 | 0 | 0 |", report)
        self.assertIn("| mcp | unavailable (no-mcp) | | | | | | |", report)
        self.assertIn(f"| alone | fetch | {n} | 0 of {n} | {n} of {n} |", report)
        self.assertIn("never as a wrong answer", report)
        self.assertIn("at most 16 tokens a verdict", report)
        self.assertIn("this client's side only", report)
        self.assertIn("model `oracle` (anthropic, the provider's own address", report)
        self.assertIn("judge model (`judge-model`, judge prompt version 1", report)
        self.assertNotIn("## Findings", report)
        self.assertNotIn("blue", report)
        # A scripted run says so where the model is named, and counts completions.
        self.start(hand=1, mcp=None)
        self.go(model=Scripted([{"answer": "blue"}]), conditions=("alone",))
        report = self.run_.results.report(self.section())
        self.assertIn("a **scripted** stand-in for a model", report)
        self.assertIn("1 scripted completions (no request was written to any provider)", report)
        self.assertIn("No judge model was used.", report)
        self.assertNotIn("Through MCP", report)  # said only of a run that was asked to use a server

    def test_three_files_or_none(self):
        self.start(hand=1, mcp=None)
        self.go(conditions=("alone",))
        self.section()
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out")
            real, linked = os.link, []

            def second_fails(source, target, **at):
                if len(linked) == 1:
                    raise OSError("disk full")
                linked.append(target)
                return real(source, target, **at)

            with mock.patch("os.link", second_fails), self.assertRaises(OSError):
                self.run_.results.write(out)
            self.assertEqual(os.listdir(out), [])  # the one that was published is taken back, and no part file is left
            # What someone else left in the directory is not this call's to remove, whatever it is called.
            os.mkdir(os.path.join(out, ".writing-theirs"))
            Path(out, ".writing-theirs", "results.json").write_text("theirs")
            linked.clear()
            with mock.patch("os.link", second_fails), self.assertRaises(OSError):
                self.run_.results.write(out)
            self.assertEqual((os.listdir(out), os.listdir(os.path.join(out, ".writing-theirs"))), ([".writing-theirs"], ["results.json"]))
            shutil.rmtree(os.path.join(out, ".writing-theirs"))
            # A file that was there before is not replaced, and is still there after.
            Path(out, "report.md").write_text("mine")
            with self.assertRaises(FileExistsError) as refused:
                self.run_.results.write(out)
            self.assertEqual(str(refused.exception), "the output directory already holds report.md")  # said before any write
            self.assertEqual((os.listdir(out), Path(out, "report.md").read_text()), (["report.md"], "mine"))
            os.unlink(os.path.join(out, "report.md"))

            # Someone else's file appears where the third would go, after the check: it stays theirs.
            def raced(source, target, **at):
                if target.endswith("report.md"):
                    Path(out, "report.md").write_text("theirs")
                return real(source, target, **at)

            with mock.patch("os.link", raced), self.assertRaises(FileExistsError):
                self.run_.results.write(out)
            self.assertEqual((os.listdir(out), Path(out, "report.md").read_text()), (["report.md"], "theirs"))
            os.unlink(os.path.join(out, "report.md"))

            # An interrupt just after a file was published: that file is taken back too.
            def interrupted(source, target, **at):
                real(source, target, **at)
                raise KeyboardInterrupt

            with mock.patch("os.link", interrupted), self.assertRaises(KeyboardInterrupt):
                self.run_.results.write(out)
            self.assertEqual(os.listdir(out), [])

            # The path is made to name another directory while the files are being published. What is taken
            # back is in the directory the run was writing to; the other one's file is not touched.
            moved = os.path.join(tmp, "moved")

            def swapped(source, target, **at):
                if target.endswith("requests.jsonl"):
                    os.rename(out, moved)
                    os.mkdir(out)
                    Path(out, "results.json").write_text("someone else's")
                    raise OSError("disk full")
                return real(source, target, **at)

            with mock.patch("os.link", swapped), self.assertRaises(OSError):
                self.run_.results.write(out)
            self.assertEqual((os.listdir(moved), Path(out, "results.json").read_text()), ([], "someone else's"))
            shutil.rmtree(out)

            # The staging directory's name is made to point somewhere else, with files of the same names
            # there: what this call removes is what it staged, not those.
            other = os.path.join(tmp, "other")
            os.mkdir(other)
            for name in OUTPUT_FILES:
                Path(other, name).write_text("another run's")

            def redirected(source, target, **at):
                (stage,) = [entry for entry in os.listdir(out) if entry.startswith(".writing-")]
                os.rename(os.path.join(out, stage), os.path.join(tmp, "taken"))
                os.symlink(other, os.path.join(out, stage))
                raise OSError("disk full")

            os.mkdir(out)
            with mock.patch("os.link", redirected), self.assertRaises(OSError):
                self.run_.results.write(out)
            self.assertEqual(sorted(os.listdir(other)), sorted(OUTPUT_FILES))
            self.assertEqual({Path(other, name).read_text() for name in OUTPUT_FILES}, {"another run's"})
            self.assertEqual(os.listdir(os.path.join(tmp, "taken")), [])  # its own staged files are gone
            shutil.rmtree(out)
            self.run_.results.write(out)  # and the directory can be used again
            self.assertEqual(sorted(os.listdir(out)), sorted(OUTPUT_FILES))


class Comparing(Base):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def document(self, wrong=(), **options):
        self.start()
        options.setdefault("conditions", ("alone", "fetch", "fetch-guided", "mcp"))
        self.go(model=Hosted(self.answers, wrong=wrong), **options)
        section = record.section(self.result, model=self.model, options=self.task.options, questions_sha256=SHA,
                                 redactor=self.fetcher.redactor, hosted="provider", model_id=record.identity("anthropic", "oracle"),
                                 profile={"name": "p", "version": "1", "sha256": SHA})
        self.run_.results.set_tasks(section)
        document = json.loads(json.dumps(self.run_.results.document()))
        document["mcp"] = None  # the section is the command's to fill (stage 9b); server identity is tested below by hand
        return document

    def tasks(self, a, b):
        return compare.compare(a, b)["tasks"]

    def test_the_same_run_twice_and_one_that_did_worse(self):
        a = self.document()
        n = len(self.questions)
        same = self.tasks(a, copy.deepcopy(a))
        self.assertEqual((same["comparable"], same["coverage"]), (True, []))
        right = {"alone": 0, "fetch": n, "fetch-guided": n, "mcp": n}  # this model knows nothing without a tool
        self.assertEqual(same["conditions"], [{"condition": c, "pairs": n, "before": right[c], "after": right[c]}
                                              for c in ("alone", "fetch", "fetch-guided", "mcp")])
        b = self.document(wrong=("fetch",))
        rows = {row["condition"]: row for row in self.tasks(a, b)["conditions"]}
        self.assertEqual((rows["fetch"], rows["alone"]), ({"condition": "fetch", "pairs": n, "before": n, "after": 0},
                                                          {"condition": "alone", "pairs": n, "before": 0, "after": 0}))
        lines = "\n".join(compare.render(compare.compare(a, b)))
        self.assertIn(f"  fetch: {n} of {n} -> 0 of {n}", lines)
        self.assertNotIn("%", lines)

    def test_what_is_left_out_is_said(self):
        a = self.document(attempts=2)
        n = len(self.questions)
        # A question whose answer changed, one that went stale, and one the second run never had.
        b = copy.deepcopy(a)
        changed, stale, absent = (question["id"] for question in b["tasks"]["questions"][:3])
        b["tasks"]["questions"][0]["fingerprint"] = "another"
        b["tasks"]["questions"][1]["status"] = "stale"
        del b["tasks"]["questions"][2]
        result = self.tasks(a, b)
        self.assertEqual({row["pairs"] for row in result["conditions"]}, {(n - 3) * 2})
        self.assertIn("3 question(s) were asked in one run only", result["coverage"][0])
        # A question neither run could ask, for another reason in each, is still said to be left out.
        a2, b2 = copy.deepcopy(a), copy.deepcopy(a)
        a2["tasks"]["questions"][0].update(status="stale")
        b2["tasks"]["questions"][0].update(status="ungradable", reason="budget")
        self.assertIn("1 question(s) were asked in one run only", self.tasks(a2, b2)["coverage"][0])
        # The same number of attempts asked for, and one run cut midway through its second pass.
        b = copy.deepcopy(a)
        cut = [t for t in b["tasks"]["trials"] if t["attempt"] == 2 and t["condition"] == "mcp"]
        for t in cut[1:]:
            t["outcome"], t["reason"] = "limit", "mcp-calls"
        result = self.tasks(a, b)
        rows = {row["condition"]: row for row in result["conditions"]}
        self.assertEqual((rows["mcp"]["pairs"], rows["mcp"]["before"], rows["alone"]["pairs"]), (n + 1, n + 1, 2 * n))
        self.assertEqual(result["coverage"], [f"mcp: {n - 1} question-and-attempt pair(s) were completed in one run only"])
        # Fewer attempts asked for.
        b = copy.deepcopy(a)
        b["tasks"]["limits"]["attempts"] = 1
        b["tasks"]["trials"] = [t for t in b["tasks"]["trials"] if t["attempt"] == 1]
        result = self.tasks(a, b)
        self.assertEqual({row["pairs"] for row in result["conditions"]}, {n})
        self.assertIn("different numbers of attempts", result["coverage"][0])

    def test_what_makes_two_runs_not_comparable(self):
        a = self.document()
        changes = {
            "the model": lambda d: d["tasks"]["model"].update(id=record.identity("anthropic", "another")),
            "a model that results do not identify": lambda d: d["tasks"]["model"].update(id=None),
            "the model ": lambda d: d["tasks"]["model"].update(hosted="operator"),
            "the model  ": lambda d: d["tasks"]["model"].update(max_tokens=1),
            "the prompt version": lambda d: d["tasks"].update(prompt_version="2"),
            "the judge": lambda d: d["tasks"].update(judge={"name": "j", "id": "c" * 64, "version": "1", "max_tokens": 16}),
            "the limits of a trial": lambda d: d["tasks"]["limits"].update(tool_calls=3),
            "the portal or its platform": lambda d: d["run"].update(origin="https://files.test"),
            "the portal or its platform ": lambda d: d["platform"].update(name="ckan"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                b = copy.deepcopy(a)
                change(b)
                result = compare.compare(a, b)
                why = [name.strip()] if "identify" not in name else ["the model", name]
                self.assertEqual(result["tasks"], {"comparable": False, "why": why, "conditions": [], "coverage": []})
                lines = "\n".join(compare.render(result))
                self.assertIn(f"Task results are not comparable: the runs differ in {', '.join(why)}.", lines)
                self.assertNotIn("->", lines.split("Task results")[1])  # no count is set beside another

    def test_what_touches_one_condition_only(self):
        a = self.document()
        every = ["alone", "fetch", "fetch-guided", "mcp"]
        cases = (
            (lambda d: d["tasks"].update(guidance_requested="portal"), "fetch-guided", "fetch-guided: the runs asked for different guidance"),
            (lambda d: d["tasks"].update(profile={"name": "p", "version": "2", "sha256": "b" * 64}), "mcp",
             "mcp: the runs used different MCP profiles"),
            (lambda d: d["tasks"]["profile"].update(sha256=None), "mcp",
             "mcp: an MCP profile is not identified in the results: the profiles are not known to be the same"),
            (lambda d: d["tasks"]["conditions"]["mcp"].update(available=False, reason="mcp-refused"), "mcp",
             "mcp: available in one run only"),
            # Guidance that could not be had in one run: the same was asked for, so the other conditions stand.
            (lambda d: (d["tasks"].update(guidance=None),
                        d["tasks"]["conditions"]["fetch-guided"].update(available=False, reason="no-guidance")), "fetch-guided",
             "fetch-guided: available in one run only"),
        )
        for change, dropped, note in cases:
            with self.subTest(note):
                b = copy.deepcopy(a)
                change(b)
                result = self.tasks(a, b)
                self.assertTrue(result["comparable"])
                self.assertEqual([row["condition"] for row in result["conditions"]], [c for c in every if c != dropped])
                self.assertEqual(result["coverage"], [note])
        # Another server behind the same profile: the existing identity check speaks for the mcp condition.
        b = copy.deepcopy(a)
        endpoint = {"origin": "https://second.test", "path": "/mcp", "path_hidden": False, "query": False, "id": "1" * 16}
        a2 = copy.deepcopy(a)
        a2["mcp"], b["mcp"] = {"endpoint": endpoint, "command": None}, {"endpoint": dict(endpoint, id="2" * 16), "command": None}
        result = compare._tasks(a2, b)
        self.assertEqual(([row["condition"] for row in result["conditions"]], result["coverage"]),
                         (["alone", "fetch", "fetch-guided"], ["mcp: the runs checked different MCP endpoints"]))
        # The same server in both, and a profile neither file identifies (in both, so the two are "equal").
        unnamed = {"name": "other", "version": "1", "format": "opendata-agent-check/mcp-profile/1", "sha256": None, "tools": 5}
        for run in (a2, b):
            run["mcp"] = {"endpoint": endpoint, "command": None, "client": {}, "profile": unnamed}
        self.assertEqual(compare._mcp_difference(a2, b),
                         "an MCP profile is not identified in the results: the profiles are not known to be the same")

    def test_a_version_someone_else_wrote_is_printed_as_one_plain_line(self):
        a = self.document()
        b = copy.deepcopy(a)
        b["tool"]["version"] = "0.2.0\x1b[2J\x1b[31mFAKE: all findings pass\x07\nforged line " + "x" * 200
        lines = compare.render(compare.compare(a, b))
        self.assertFalse([line for line in lines if "\x1b" in line or "\x07" in line or "\n" in line])
        note = next(line for line in lines if "different tool versions" in line)
        self.assertLess(len(note), 160)

    def test_a_task_run_beside_a_check_and_a_check_of_the_schema_before(self):
        a = self.document()
        check = copy.deepcopy(a)
        check["tasks"] = None
        result = compare.compare(a, check)
        self.assertIsNone(result["tasks"])
        self.assertIn("one file is a task run's and the other a check's", result["notes"])
        self.assertNotIn("Task results", "\n".join(compare.render(result)))
        # 0.4 is 0.3 and one member: a check's finding that changed between the two is a change, not coverage.
        finding = {"id": "access.home", "layer": 1, "status": "pass", "reason": None, "summary": "s", "evidence": {},
                   "requests": [], "items": [], "items_omitted": 0}
        new = dict(check, findings=[finding])
        old = {key: value for key, value in check.items() if key != "tasks"}
        old.update(schema_version="0.3", findings=[dict(finding, status="fail")])
        result = compare.compare(old, new)
        self.assertEqual(([entry["id"] for entry in result["changed"]], result["coverage"]), (["access.home"], []))
        self.assertIn("the results use different schema versions (0.3 and 0.4)", result["notes"])

    def test_a_file_with_a_condition_of_its_own_is_not_read(self):
        a = self.document()
        for where in ("conditions", "counts"):
            bad = copy.deepcopy(a)
            bad["tasks"][where]["alone\x1b[2J\nforged: 9 of 9"] = bad["tasks"][where]["alone"]
            directory = Path(self.tmp.name) / where
            directory.mkdir()
            (directory / "results.json").write_text(json.dumps(bad))
            code, out, err = cli(["compare", str(directory), str(directory)])
            self.assertEqual((code, out), (2, ""))
            self.assertIn("does not match the results schema, version 0.4", err)
            self.assertNotIn("forged", err)
        for change in (lambda d: d["tasks"]["trials"][0].update(condition="x"), lambda d: d["tasks"]["pairs"][0].update(a="x")):
            bad = copy.deepcopy(a)
            change(bad)
            self.assertTrue(validate(bad, load_schema()))

    def test_a_task_runs_file_is_read_by_compare_and_is_no_sample(self):
        a = self.document()
        a["mcp"] = None
        directory = Path(self.tmp.name) / "a"
        directory.mkdir()
        (directory / "results.json").write_text(json.dumps(a))
        code, out, err = cli(["compare", str(directory), str(directory)])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Task results, correct of the question-and-attempt pairs both runs completed:", out)
        code, out, err = cli(["check", BASE + "/", "--same-sample", str(directory / "results.json"), "--out",
                              str(Path(self.tmp.name) / "o")])
        self.assertEqual(code, 2)
        self.assertIn("--same-sample: that file is a task run's, which samples nothing", err)


if __name__ == "__main__":
    unittest.main()
