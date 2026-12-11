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
        self.assertEqual((document["schema_version"], document["findings"], document["sample"]), ("0.5", [], None))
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
        self.assertEqual([{key: row[key] for key in ("condition", "pairs", "before", "after")} for row in same["conditions"]],
                         [{"condition": c, "pairs": n, "before": right[c], "after": right[c]}
                          for c in ("alone", "fetch", "fetch-guided", "mcp")])
        b = self.document(wrong=("fetch",))
        rows = {row["condition"]: row for row in self.tasks(a, b)["conditions"]}
        self.assertEqual(([(rows[c]["pairs"], rows[c]["before"], rows[c]["after"]) for c in ("fetch", "alone")]), [(n, n, 0), (n, 0, 0)])
        lines = "\n".join(compare.render(compare.compare(a, b)))
        self.assertIn(f"  fetch: {n} of {n} -> 0 of {n}", lines)
        self.assertNotIn("%", lines)

    @staticmethod
    def set_outcome(document, condition, outcome, where, reason=None):
        """Rewrite the outcome of the trials of one condition that `where(question_index, attempt)` picks."""
        order = [question["id"] for question in document["tasks"]["questions"]]
        for t in document["tasks"]["trials"]:
            if t["condition"] == condition and where(order.index(t["question"]), t["attempt"]):
                t["outcome"], t["reason"] = outcome, reason

    def row(self, a, b, condition="fetch", also=()):
        return {row["condition"]: row for row in compare.compare(a, b, also=also)["tasks"]["conditions"]}[condition]

    def test_the_spread_between_attempts_and_the_questions_that_moved(self):
        a = self.document(attempts=3)
        n = len(self.questions)
        self.assertGreaterEqual(n, 4)
        # Within one run: wrong on attempt 2 for the first two questions. The totals of two such runs are equal,
        # and the per-attempt counts are what shows the run was not steady.
        uneven = copy.deepcopy(a)
        self.set_outcome(uneven, "fetch", "wrong", lambda q, attempt: attempt == 2 and q < 2)
        row = self.row(uneven, copy.deepcopy(uneven))
        self.assertEqual((row["before"], row["after"], row["pairs"]), (3 * n - 2, 3 * n - 2, 3 * n))
        self.assertEqual(row["attempts"], [{"attempt": 1, "pairs": n, "before": n, "after": n},
                                           {"attempt": 2, "pairs": n, "before": n - 2, "after": n - 2},
                                           {"attempt": 3, "pairs": n, "before": n, "after": n}])
        self.assertEqual(row["moved"], {"up": 0, "down": 0, "same": n})
        # Between two runs of an unchanged portal: one answer differs, and that is a difference, not nothing.
        again = copy.deepcopy(a)
        self.set_outcome(again, "fetch", "wrong", lambda q, attempt: (q, attempt) == (0, 3))
        row = self.row(a, again)
        self.assertEqual((row["before"], row["after"], row["moved"]), (3 * n, 3 * n - 1, {"up": 0, "down": 1, "same": n - 1}))
        # A question that moved up, one that moved down, and one whose two changes cancel.
        before, after = copy.deepcopy(a), copy.deepcopy(a)
        self.set_outcome(before, "fetch", "wrong", lambda q, attempt: q == 0 or (q == 2 and attempt == 1))
        self.set_outcome(after, "fetch", "no-answer", lambda q, attempt: (q == 1 and attempt < 3) or (q == 2 and attempt == 2))
        row = self.row(before, after)
        self.assertEqual(row["moved"], {"up": 1, "down": 1, "same": n - 2})
        self.assertEqual([(e["before"], e["after"]) for e in row["attempts"]], [(n - 2, n - 1), (n - 1, n - 2), (n - 1, n)])
        lines = compare.render(compare.compare(before, after))
        at = lines.index(f"  fetch: {3 * n - 4} of {3 * n} -> {3 * n - 3} of {3 * n}")
        self.assertEqual(lines[at + 1], f"      per attempt: {n - 2} of {n}, {n - 1} of {n}, {n - 1} of {n} -> {n - 1} of {n}, {n - 2} of {n}, "
                                        f"{n} of {n} (lowest to highest: {n - 2} to {n - 1} -> {n - 2} to {n})")
        self.assertEqual(lines[at + 2], f"      questions right more often: 1; less often: 1; as often: {n - 2}")
        self.assertEqual(lines[-1], "  Counts, not rates. The attempts ask the same questions again: a spread between attempts is never "
                                    "a sample of questions.")
        self.assertNotIn("sampling", "\n".join(lines))  # what made a spread is not this tool's to say
        self.assertNotIn("do not hold the same questions", "\n".join(lines))
        self.assertNotIn("%", "\n".join(lines))
        # Two runs alike in every answer, where one question was completed on attempt 1 only and another on attempt 2
        # only: the counts differ between attempts because the questions do, and the lines say so.
        easy = copy.deepcopy(a)
        self.set_outcome(easy, "fetch", "wrong", lambda q, attempt: q == 1)
        self.set_outcome(easy, "fetch", "limit", lambda q, attempt: (q, attempt) in ((0, 2), (1, 1)) or q > 1 or attempt == 3, "tokens")
        row = self.row(easy, copy.deepcopy(easy))
        self.assertEqual(([(e["pairs"], e["before"]) for e in row["attempts"]], row["same_questions"]), ([(1, 1), (1, 0), (0, 0)], False))
        lines = compare.render(compare.compare(easy, copy.deepcopy(easy)))
        self.assertIn("      the attempts do not hold the same questions: a difference between them is partly which questions were "
                      "completed in each", lines)
        # No pair in common at all.
        none = copy.deepcopy(a)
        self.set_outcome(none, "fetch", "limit", lambda q, attempt: True, "tokens")
        lines = compare.render(compare.compare(a, none))
        self.assertEqual(lines[lines.index("  fetch: 0 of 0 -> 0 of 0") + 1], "      per attempt: no pair in common")
        # One attempt: no spread to show, and no sentence about one.
        once = self.document()
        lines = compare.render(compare.compare(once, copy.deepcopy(once)))
        self.assertEqual(lines.count("      per attempt: one attempt in common, so no spread between attempts"), 4)
        self.assertNotIn("Counts, not rates", "\n".join(lines))

    def test_correct_is_also_counted_over_every_trial_both_runs_set_out_to_make(self):
        a = self.document(attempts=3)
        n = len(self.questions)
        right = lambda run: sum(1 for t in run["tasks"]["trials"] if t["condition"] == "fetch" and t["outcome"] == "correct")
        self.set_outcome(a, "fetch", "correct", lambda q, attempt: True)
        self.set_outcome(a, "fetch", "wrong", lambda q, attempt: q == 1)
        b = copy.deepcopy(a)
        # The second run lost a question's three trials to a limit, and a wrong answer of the first is cut short in it.
        self.set_outcome(b, "fetch", "limit", lambda q, attempt: q == 0 or (q, attempt) == (1, 1), "tokens")
        row = self.row(a, b)
        self.assertEqual((row["scheduled"], row["before_all"], row["after_all"]), (3 * n, right(a), right(b)))
        self.assertEqual((right(a), right(b)), (3 * (n - 1), 3 * (n - 2)))
        # Over what both completed the runs look alike; over all they set out to do, the second did less.
        self.assertEqual((row["before"], row["after"]), (3 * (n - 2), 3 * (n - 2)))
        lines = compare.render(compare.compare(a, b))
        self.assertIn(f"      correct of all {3 * n} trials both runs set out to make, completed or not: {3 * (n - 1)} -> {3 * (n - 2)}", lines)
        # A record written twice is one trial; and what a third run asked changes neither count.
        twice = copy.deepcopy(a)
        twice["tasks"]["trials"] += [copy.deepcopy(t) for t in a["tasks"]["trials"] if t["condition"] == "fetch" and t["outcome"] == "correct"][:2]
        self.assertEqual(self.row(twice, b)["before_all"], 3 * (n - 1))
        third = copy.deepcopy(a)
        third["tasks"]["questions"][2]["fingerprint"] = "0" * len(third["tasks"]["questions"][2]["fingerprint"])
        row = self.row(a, b, also=(third,))
        self.assertEqual((row["scheduled"], row["before_all"], row["after_all"]), (3 * n, 3 * (n - 1), 3 * (n - 2)))
        # A trial past the attempts both made, or of a question one run did not ask, is in neither count.
        fewer = copy.deepcopy(b)
        fewer["tasks"]["limits"]["attempts"] = 2
        fewer["tasks"]["trials"] = [t for t in fewer["tasks"]["trials"] if t["attempt"] <= 2]
        row = self.row(a, fewer)
        self.assertEqual((row["scheduled"], row["before_all"], row["after_all"]), (2 * n, 2 * (n - 1), 2 * (n - 2)))

    def test_per_attempt_counts_are_over_pairs_both_runs_completed(self):
        a = self.document(attempts=3)
        n = len(self.questions)
        b = copy.deepcopy(a)
        self.set_outcome(b, "fetch", "limit", lambda q, attempt: (q, attempt) == (0, 2), "tool-calls")  # cut in one run
        b["tasks"]["questions"][1]["status"] = "stale"  # every attempt of this question is left out
        row = self.row(a, b)
        self.assertEqual(row["attempts"], [{"attempt": 1, "pairs": n - 1, "before": n - 1, "after": n - 1},
                                           {"attempt": 2, "pairs": n - 2, "before": n - 2, "after": n - 2},
                                           {"attempt": 3, "pairs": n - 1, "before": n - 1, "after": n - 1}])
        self.assertEqual((row["pairs"], sum(row["moved"].values())), (3 * n - 4, n - 1))
        # An attempt number no run of this tool makes is in no count, whatever a file says.
        far = copy.deepcopy(a)
        for document in (a, far):
            for t in document["tasks"]["trials"]:
                if t["attempt"] == 3:
                    t["attempt"] = 1_000_000
        row = self.row(a, far)
        # The third attempt both runs set out to make is shown with nothing in it, not passed over.
        self.assertEqual(([(e["attempt"], e["pairs"]) for e in row["attempts"]], row["pairs"]), ([(1, n), (2, n), (3, 0)], 2 * n))
        self.assertIn(f"      per attempt: {n} of {n}, {n} of {n}, 0 of 0 -> {n} of {n}, {n} of {n}, 0 of 0 ", "\n".join(compare.render(compare.compare(a, far))))
        # The lowest and highest are of the attempts that hold something.
        self.assertIn(f"(lowest to highest, of the attempts with a pair: {n} to {n} -> {n} to {n})", "\n".join(compare.render(compare.compare(a, far))))
        # A trial numbered past the attempts its run set out to make is in no count: the total and the list agree.
        odd = copy.deepcopy(b)
        for document in (b, odd):
            document["tasks"]["limits"]["attempts"] = 2
        row = self.row(b, odd)
        self.assertEqual((row["pairs"], sum(e["pairs"] for e in row["attempts"]), len(row["attempts"])), (2 * n - 3, 2 * n - 3, 2))
        # A file's own number of attempts is no bound on what is listed.
        far["tasks"]["limits"]["attempts"] = a["tasks"]["limits"]["attempts"] = 10 ** 4
        self.assertEqual(len(self.row(a, far)["attempts"]), compare.MAX_ATTEMPT)
        a["tasks"]["limits"]["attempts"] = 2
        self.assertEqual(len(self.row(a, far)["attempts"]), 2)

    def test_common_with_holds_two_comparisons_to_the_same_pairs(self):
        base = self.document(attempts=2)
        n = len(self.questions)
        # The review's case: the repeat and the change each lose a different pair, and would count different trials.
        repeat, change = copy.deepcopy(base), copy.deepcopy(base)
        self.set_outcome(repeat, "fetch", "limit", lambda q, attempt: (q, attempt) == (0, 1), "tool-calls")
        self.set_outcome(change, "fetch", "limit", lambda q, attempt: (q, attempt) == (1, 1), "tool-calls")
        self.set_outcome(change, "fetch", "wrong", lambda q, attempt: (q, attempt) == (0, 1))
        alone = [self.row(base, repeat), self.row(base, change)]
        self.assertEqual([row["pairs"] for row in alone], [2 * n - 1, 2 * n - 1])
        held = [self.row(base, repeat, also=[change]), self.row(base, change, also=[repeat])]
        self.assertEqual([row["pairs"] for row in held], [2 * n - 2, 2 * n - 2])
        # The answer that went wrong in the change was on a pair the repeat did not complete: it is in neither count.
        self.assertEqual([(row["before"], row["after"]) for row in held], [(2 * n - 2, 2 * n - 2)] * 2)
        self.assertEqual(alone[1]["after"], 2 * n - 2)
        result = compare.compare(base, repeat, also=[change])
        self.assertIn("fetch: 1 pair(s) both runs completed were not made or not completed in a run named with --common-with: they are left out",
                      result["tasks"]["coverage"])
        self.assertEqual([e["pairs"] for e in held[0]["attempts"]], [n - 2, n])
        # A question the third run had another answer for is left out of all of it.
        other = copy.deepcopy(base)
        other["tasks"]["questions"][2]["fingerprint"] = "another"
        self.assertEqual(self.row(base, repeat, "alone", also=[other])["pairs"], 2 * n - 2)
        self.assertEqual(compare.compare(base, repeat, also=[other])["tasks"]["coverage"][0],
                         "1 question(s) both runs asked were not asked, or had another answer, in a run named with --common-with: "
                         "they are left out")
        # A question none of whose pairs the third run completed is not among the questions that moved or stayed.
        gap = copy.deepcopy(base)
        self.set_outcome(gap, "fetch", "limit", lambda q, attempt: q == 3, "tool-calls")
        self.assertEqual(self.row(base, copy.deepcopy(base), also=[gap])["moved"], {"up": 0, "down": 0, "same": n - 1})
        # A third run that could not be compared with the first is refused, not counted around.
        for change_it, word in ((lambda d: d["tasks"]["model"].update(id="another"), "the model"),
                                (lambda d: d["run"].update(origin="https://elsewhere.example"), "the portal or its platform"),
                                (lambda d: d.update(tasks=None), "is not a task run")):
            third = copy.deepcopy(base)
            change_it(third)
            with self.assertRaises(compare.CompareError) as refused:
                compare.compare(base, repeat, also=[third])
            self.assertIn(word, str(refused.exception))
        check = copy.deepcopy(base)
        check["tasks"] = None
        with self.assertRaises(compare.CompareError):
            compare.compare(base, check, also=[repeat])
        # A condition the third run could not run, or ran with other guidance, is left out with the reason.
        third = copy.deepcopy(base)
        third["tasks"]["conditions"]["mcp"] = {"available": False, "reason": "no-mcp", "closed": None}
        third["tasks"]["guidance_requested"] = "portal"
        result = compare.compare(base, repeat, also=[third])["tasks"]
        self.assertEqual([row["condition"] for row in result["conditions"]], ["alone", "fetch"])
        self.assertIn("mcp: not comparable with a run named with --common-with (available in one run only)", result["coverage"])
        self.assertIn("fetch-guided: not comparable with a run named with --common-with (the runs asked for different guidance)",
                      result["coverage"])

    def test_what_left_the_comparison_and_the_work_done_are_over_all_of_a_runs_trials(self):
        a = self.document(attempts=2)
        n = len(self.questions)
        b = copy.deepcopy(a)
        self.set_outcome(b, "fetch", "limit", lambda q, attempt: attempt == 2 and q < 2, "tool-calls")
        self.set_outcome(b, "fetch", "ungraded", lambda q, attempt: (q, attempt) == (2, 2), "no-judge")
        gone = [t for t in b["tasks"]["trials"] if t["condition"] == "fetch" and t["attempt"] == 2][-1]
        b["tasks"]["trials"].remove(gone)  # the condition closed before its last trial: a loss that is in `skipped`
        b["tasks"]["skipped"].append({"question": gone["question"], "condition": "fetch", "attempt": 2, "reason": "portal-budget"})
        b["tasks"]["skipped"].append({"question": gone["question"], "condition": "mcp", "attempt": 2, "reason": "mcp-calls"})
        b["tasks"]["conditions"]["fetch"]["closed"] = "portal-budget"
        mine = [t for t in b["tasks"]["trials"] if t["condition"] == "fetch"]
        mine[0].update(tokens_in=1000, tokens_out=10, judge_tokens_in=5, judge_tokens_out=1, tool_calls=3, requests=2, judge_requests=1,
                       tokens_estimated=0, judge_tokens_estimated=0)
        mine[1].update(usage_estimated=True)
        first, second = self.row(a, b)["runs"]
        self.assertEqual((first["cut"], first["skipped"], first["closed"], first["estimated"], first["trials"]), ({}, {}, None, False, 2 * n))
        self.assertEqual((second["cut"], second["skipped"], second["closed"], second["estimated"], second["trials"]),
                         ({"limit.tool-calls": 2, "ungraded.no-judge": 1}, {"portal-budget": 1}, "portal-budget", True, 2 * n - 1))
        rest = lambda key, *also: sum(sum(t[name] for name in (key, *also)) for t in mine[1:])
        every = ("tokens_in", "tokens_out", "tokens_estimated", "judge_tokens_in", "judge_tokens_out", "judge_tokens_estimated")
        self.assertEqual((second["tokens"], second["tool_calls"], second["model_requests"]),
                         (1016 + rest(*every), 3 + rest("tool_calls"), 3 + rest("requests", "judge_requests")))
        # What a provider did not report was estimated and charged: it is in the total, which is marked.
        est = copy.deepcopy(a)
        one = next(t for t in est["tasks"]["trials"] if t["condition"] == "mcp")
        before = self.row(a, est, "mcp")["runs"][1]["tokens"]
        one.update(tokens_estimated=150, judge_tokens_estimated=7)
        side = self.row(a, est, "mcp")["runs"][1]
        self.assertEqual((side["tokens"] - before, side["estimated"]), (157, True))
        # A scripted run made no request of a model: its count is of completions, and is called that.
        self.assertIn(" tool calls attempted, ", second_line := next(
            line for line in compare.render(compare.compare(a, b)) if line.startswith("      second run")))
        self.assertTrue(second_line.endswith(" model requests"))
        s1, s2 = copy.deepcopy(a), copy.deepcopy(a)
        for document in (s1, s2):
            document["tasks"]["model"].update(provider="scripted")
        self.assertTrue(all(line.endswith(" scripted completions") for line in compare.render(compare.compare(s1, s2))
                            if " run, all " in line))
        lines = compare.render(compare.compare(a, b))
        second_line = next(line for line in lines if line.startswith(f"      second run, all {2 * n - 1} trials: "))
        self.assertIn("cut short or not graded 3 (limit.tool-calls 2, ungraded.no-judge 1); skipped 1 (portal-budget 1); "
                      "the condition closed (portal-budget); ", second_line)
        self.assertIn(" tokens (some estimated), ", second_line)
        self.assertIn(" tool calls attempted, ", second_line)
        self.assertIn(f"      first run, all {2 * n} trials: cut short or not graded 0; skipped 0; ", "\n".join(lines))
        # An estimate held only in the token fields marks the total too.
        c = copy.deepcopy(a)
        next(t for t in c["tasks"]["trials"] if t["condition"] == "alone")["judge_tokens_estimated"] = 4
        self.assertEqual([side["estimated"] for side in self.row(a, c, "alone")["runs"]], [False, True])

    def test_a_run_named_with_common_with_is_shown_as_the_other_two_are(self):
        base = self.document(attempts=2)
        n = len(self.questions)
        # The second "before" run closed a condition under a lower cap. Set beside the first and the change as a
        # third run, that must be as plain as when it is one of the two compared.
        capped = copy.deepcopy(base)
        capped["tasks"]["bounds"]["mcp_calls"] = 5
        capped["tasks"]["limits"]["run_tokens"] = 5000
        capped["run"]["limits"]["max_requests_per_origin"] = 16
        gone = [t for t in capped["tasks"]["trials"] if t["condition"] == "mcp" and t["attempt"] == 2]
        capped["tasks"]["trials"] = [t for t in capped["tasks"]["trials"] if t not in gone]
        capped["tasks"]["skipped"] = [{"question": t["question"], "condition": "mcp", "attempt": 2, "reason": "mcp-calls"} for t in gone]
        capped["tasks"]["conditions"]["mcp"]["closed"] = "mcp-calls"
        change = copy.deepcopy(base)
        result = compare.compare(base, change, also=[capped])
        row = {row["condition"]: row for row in result["tasks"]["conditions"]}["mcp"]
        self.assertEqual((row["pairs"], len(row["runs"]), row["runs"][2]["closed"], row["runs"][2]["skipped"]),
                         (n, 3, "mcp-calls", {"mcp-calls": n}))
        self.assertEqual([note for note in result["tasks"]["coverage"] if "different" in note],
                         ["the runs had different token allowances", "the runs had different portal request budgets",
                          "mcp: the runs had different caps on MCP tool calls or requests"])
        lines = compare.render(result)
        self.assertIn(f"      run 1 named with --common-with, all {n} trials: cut short or not graded 0; skipped {n} (mcp-calls {n}); "
                      "the condition closed (mcp-calls); ", "\n".join(lines))
        self.assertIn("Task results, correct of the question-and-attempt pairs every run named completed:", lines)
        # Seen the other way round, the same event; and two runs alike in their allowances have no such note.
        other = compare.compare(base, capped, also=[change])["tasks"]
        self.assertEqual([note for note in other["coverage"] if "different" in note], [note for note in result["tasks"]["coverage"] if "different" in note])
        whole = copy.deepcopy(base)
        whole["tasks"]["limits"]["run_seconds"] = int(base["tasks"]["limits"]["run_seconds"])  # 3600 is 3600.0
        self.assertEqual(compare.compare(base, whole)["tasks"]["coverage"], [])
        timed = copy.deepcopy(base)
        timed["tasks"]["limits"]["run_seconds"] = 10.0
        self.assertEqual(compare.compare(base, timed)["tasks"]["coverage"], ["the runs had different time allowances"])
        self.assertEqual(compare.compare(base, copy.deepcopy(base))["tasks"]["coverage"], [])

    def test_other_mcp_caps_are_coverage_and_the_row_stays(self):
        a = self.document()
        b = copy.deepcopy(a)
        b["tasks"]["bounds"]["mcp_calls"] = 448
        result = compare.compare(a, b)["tasks"]
        self.assertEqual((result["coverage"], [row["condition"] for row in result["conditions"]][-1]),
                         (["mcp: the runs had different caps on MCP tool calls or requests"], "mcp"))
        b = copy.deepcopy(a)
        b["tasks"]["bounds"]["mcp_requests"] = 480
        self.assertEqual(len(compare.compare(a, b)["tasks"]["coverage"]), 1)

    def test_labels_from_a_results_file_are_fixed_words_or_other(self):
        a = self.document(attempts=2)
        b = copy.deepcopy(a)
        nasty = "\x1b[2J\x1b[31mall correct\x07\nfetch: 99 of 99 -> 99 of 99"
        secret = "token=hunter2hunter2"
        shaped = "sk-zx9qv7lp2kd8wm4"  # the shape of a reason word, and of a key
        trials = [t for t in b["tasks"]["trials"] if t["condition"] == "fetch"]
        for t, (outcome, reason) in zip(trials, (("limit", nasty), ("limit", secret), ("limit", shaped), ("limit", "Tokens"),
                                                 ("limit", None), ("limit", 7), ("refused", "portal"), (nasty, "tokens"))):
            t["outcome"], t["reason"] = outcome, reason
        b["tasks"]["skipped"] = [{"question": trials[0]["question"], "condition": "fetch", "attempt": 2, "reason": nasty},
                                 {"question": trials[0]["question"], "condition": "fetch", "attempt": 2, "reason": "time"}]
        b["tasks"]["conditions"]["fetch"]["closed"] = secret
        side = self.row(a, b)["runs"][1]
        self.assertEqual((side["cut"], side["skipped"], side["closed"]),
                         ({"limit.other": 6, "other.tokens": 1, "refused.portal": 1}, {"other": 1, "time": 1}, "other"))
        text = "\n".join(compare.render(compare.compare(a, b)))
        self.assertFalse([word for word in ("\x1b", "\x07", "hunter2", "99 of 99", shaped, "Tokens") if word in text])
        # Every reason a run of this tool has written in these tests is one of the words kept.
        for document in (a, self.document(attempts=2, max_tokens=1)):
            words = [t["reason"] for t in document["tasks"]["trials"] if t["reason"]] + [s["reason"] for s in document["tasks"]["skipped"]]
            self.assertEqual([word for word in words if compare._word(word) == "other"], [])
        # A count no run could have made is refused, not added up.
        huge = copy.deepcopy(a)
        huge["tasks"]["trials"][0]["tokens_in"] = 10 ** 4400
        negative = copy.deepcopy(a)
        negative["tasks"]["trials"][0]["tool_calls"] = -1
        for document in (huge, negative):
            with self.assertRaises(compare.CompareError):
                compare.compare(a, document)
        # More kinds of reason than a line should hold: the commonest are kept and the rest are one `other`.
        wide = self.document(attempts=4)
        c = copy.deepcopy(wide)
        mine = [t for t in c["tasks"]["trials"] if t["condition"] == "alone"]
        self.assertGreater(len(mine), compare.MAX_LABELS + 2)
        for index, t in enumerate(mine):
            t["outcome"], t["reason"] = "limit", sorted(compare._REASONS)[max(index, 1)]  # one reason twice, the rest once each
        cut = self.row(wide, c, "alone")["runs"][1]["cut"]
        self.assertEqual((len(cut), sum(cut.values()), cut["other"], list(cut)[0]),
                         (compare.MAX_LABELS + 1, len(mine), len(mine) - 1 - compare.MAX_LABELS, "limit." + sorted(compare._REASONS)[1]))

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
                self.assertEqual(result["tasks"], {"comparable": False, "why": why, "conditions": [], "coverage": [], "also": 0})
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
        self.assertIn("the results use different schema versions (0.3 and 0.5)", result["notes"])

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
            self.assertIn("does not match the results schema, version 0.5", err)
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
