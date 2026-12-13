"""The trace of a task run (--trace): what is recorded of a trial, what never is, its caps, and its file."""

import hashlib
import json
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from opendata_agent_check.redact import MARK, Redactor
from opendata_agent_check.tasks import questions as q, trace as tracing
from opendata_agent_check.tasks.budget import Budget
from opendata_agent_check.tasks.model import ProviderError, Reply
from opendata_agent_check.tasks.solver import Limits, Result, Tools, solve
from opendata_agent_check.tasks.trace import Trace

from .model_fake import Recording, answer, calls
from .test_task_command import Command, HAND, SCRIPT
from .test_task_solver import COUNT, SEVEN, Table

SECRET = 'tok"en-with-a-quote-7731'
SESSION = "sess-41"
UNRUN = "ZQX-NOT-RUN-ARGUMENT"


class Refusing(Table):
    """`look` is refused by the tool itself, in the tool's fixed words."""

    def run(self, name, arguments, until):
        if name == "look":
            return Result(refusal="That address is not on this portal. Nothing was requested.")
        return super().run(name, arguments, until)


class Log:
    def __init__(self):
        self.entries = []


class Recorded(unittest.TestCase):
    def run_trial(self, replies, tools=None, redactor=None, question=COUNT, key=SEVEN, limits=None, log=None):
        redactor = redactor or Redactor()
        self.trace = Trace(redactor, log)
        self.trace.asked(1, 1, "fetch", 1, question.asked())
        trial = solve(Recording(replies), question, key, "fetch", tools or Table(), Budget(10 ** 9), limits or Limits(),
                      redactor, trace=self.trace)
        self.trace.end(trial)
        self.text = self.trace.dumps({"tool_version": "t"})
        self.rows = [json.loads(line) for line in self.text.splitlines()]
        return trial

    def kinds(self):
        return [(row["kind"], row.get("state")) for row in self.rows]

    def test_a_trial_is_recorded_step_by_step(self):
        trial = self.run_trial([calls(("echo", {"text": "seven rows here"})), answer("7")])
        self.assertEqual(self.kinds(), [("header", None), ("asked", None), ("reply", None), ("call", "ran"), ("reply", None), ("end", None)])
        header, asked, first, call, second, end = self.rows
        self.assertEqual((header["format"], header["tool_version"], header["prompt_version"], header["caps"]["bytes"]),
                         ("opendata-agent-check/trace/1", "t", "1", tracing.MAX_BYTES))
        self.assertEqual((asked["trial"], asked["question"], asked["condition"], asked["attempt"], asked["sentence"]),
                         (1, 1, "fetch", 1, COUNT.sentence))
        self.assertEqual([part["label"] for part in asked["fields"]], [name for name, _ in COUNT.fields])
        self.assertEqual((first["turn"], first["stop"], first["calls"]), (1, "tool", 1))
        self.assertEqual((call["name"], json.loads(call["arguments"]), call["data"], call["shown"], call["call"], call["turn"]),
                         ("echo", {"text": "seven rows here"}, "seven rows here", True, 1, 1))
        self.assertEqual((second["text"], end["outcome"], end["reason"], end["answer"]), ("ANSWER: 7", trial.outcome, None, "7"))
        self.assertNotIn(COUNT.id, self.text)  # no question id: a hand-written one's is made from its answer

    def test_a_call_that_was_not_run_leaves_no_name_and_no_arguments(self):
        self.run_trial([calls(("echo", {"text": "kept"}), ("no_such_tool_ZQX", {"x": UNRUN}), ("look", {"url": UNRUN}),
                              ("echo", UNRUN)), answer("7")], tools=Refusing())
        states = [(row["call"], row["state"], row["note"]) for row in self.rows if row["kind"] == "call"]
        self.assertEqual([state[:2] for state in states], [(1, "ran"), (2, "refused"), (3, "refused"), (4, "refused")])
        self.assertEqual(states[2][2], "That address is not on this portal. Nothing was requested.")
        self.assertNotIn(UNRUN, self.text)
        self.assertNotIn("no_such_tool_ZQX", self.text)
        for row in self.rows:
            if row["kind"] == "call" and row["state"] != "ran":
                self.assertEqual(set(row), {"kind", "trial", "turn", "call", "state", "note", "requests"})

    def test_a_result_the_model_never_saw_is_not_marked_shown(self):
        trial = self.run_trial([calls(("echo", {"text": "first"}), ("stop", {}), ("echo", {"text": "third"}))],
                               tools=Table(stop=("limit", "mcp-calls")))
        ran, stopped = [row for row in self.rows if row["kind"] == "call"]
        self.assertEqual((ran["state"], ran["shown"], stopped["state"], stopped["note"]), ("ran", False, "stopped", "limit mcp-calls"))
        self.assertEqual((self.rows[-1]["outcome"], self.rows[-1]["reason"]), (trial.outcome, "mcp-calls"))
        self.assertNotIn("answer", self.rows[-1])
        # The call limit, met before a call is run: the call is recorded as what ended the trial.
        self.run_trial([calls(("echo", {"text": "a"}), ("echo", {"text": "b"}))], limits=Limits(tool_calls=1))
        self.assertEqual([(row["state"], row.get("shown"), row["note"]) for row in self.rows if row["kind"] == "call"],
                         [("ran", False, ""), ("stopped", None, "limit tool-calls")])

    def test_the_requests_a_call_made_are_named_by_their_seq(self):
        log = Log()

        class Asking(Table):
            def run(self, name, arguments, until):
                log.entries.append({"seq": len(log.entries) + 1})
                return super().run(name, arguments, until)

        log.entries.append({"seq": 1})  # before the trial: not this call's
        self.run_trial([calls(("echo", {"text": "a"}), ("echo", {"text": "b"})), answer("7")], tools=Asking(), log=log)
        self.assertEqual([row["requests"] for row in self.rows if row["kind"] == "call"], [[2], [3]])

    def test_secrets_are_cleaned_where_they_lie_before_anything_is_serialised(self):
        redactor = Redactor()
        redactor.register_secret(SECRET)
        redactor.also(lambda text: text.replace(SESSION, MARK))
        question = q.make("row-count", {"dataset": "d-1", "resource": "r-1", "dataset_title": f"Stations {SECRET} {SESSION}",
                                        "resource_title": "Authorization: Bearer abcdef123456"})
        self.run_trial([calls(("echo", {"text": f"a {SECRET} b {SESSION}", SECRET: 1, "nested": [{"k": SECRET}]}),
                              text=f"thinking {SECRET} {SESSION} https://u:pw@portal.test/x?api_key=zzzzzz"),
                        answer(f"{SECRET} {SESSION}")], redactor=redactor, question=question)
        for hidden in (SECRET, json.dumps(SECRET)[1:-1], SESSION, "abcdef123456", "u:pw@", "zzzzzz"):
            self.assertNotIn(hidden, self.text, hidden)
        # Arguments are a JSON text inside the file's JSON: read back as the reader will, the secret is in no key and no value.
        arguments = next(row for row in self.rows if row["kind"] == "call")["arguments"]
        decoded = json.loads(arguments)
        self.assertEqual((decoded["text"], decoded["nested"], sorted(decoded)), (f"a {MARK} b {MARK}", [{"k": MARK}], sorted([MARK, "nested", "text"])))
        self.assertGreaterEqual(self.text.count(MARK), 8)

    def test_a_value_put_back_together_by_cleaning_is_cleaned_again(self):
        redactor = Redactor()
        redactor.also(lambda text: text.replace(SESSION, MARK))
        self.run_trial([calls(("echo", {"text": "the id is sess\u200b-41 here"})), answer("7")], redactor=redactor)
        self.assertNotIn(SESSION, self.text)
        self.assertNotIn(SESSION, json.loads(next(row for row in self.rows if row["kind"] == "call")["arguments"])["text"])

    def test_a_secret_is_taken_whole_before_free_text_cleaning_can_break_it_up(self):
        redactor = Redactor()
        whole = "head-part-3310 token=abcdef tail-part-5521"  # cleaned as free text first, only its middle would go
        redactor.register_secret(whole)
        self.run_trial([calls(("echo", {"text": f"a {whole} b"})), answer("7")], redactor=redactor)
        for piece in ("head-part-3310", "tail-part-5521"):
            self.assertNotIn(piece, self.text)

    def test_an_address_the_model_asked_for_is_cleaned_as_the_request_log_cleans_it(self):
        self.run_trial([calls(("echo", {"url": "/api/1/search?fulltext=o'brien-private-words&limit=1", "text": "x",
                                        "other": " https://portal.test/a?api_key=ab'cdef-private&page=2"})), answer("7")])
        arguments = json.loads(next(row for row in self.rows if row["kind"] == "call")["arguments"])
        self.assertEqual((arguments["url"], arguments["other"]),
                         (f"/api/1/search?fulltext={MARK}&limit=1", f" https://portal.test/a?api_key={MARK}&page=2"))
        self.assertNotIn("private", self.text)
        # And wherever else one stands: in what the model wrote, in what came back, in a field of the question.
        question = q.make("row-count", {"dataset": "d-1", "resource": "r-1", "dataset_title": "See /a/b?name=o'neil-private-1 there",
                                        "resource_title": "Stations"})
        self.run_trial([calls(("echo", {"text": "x"}), text="I will read https://portal.test/q?who=d'arcy-private-2&limit=5 next"),
                        answer("7")], question=question, tools=Table(texts={}))
        self.run_trial([calls(("look", {}), text="I will read https://portal.test/q?who=d'arcy-private-2&limit=5 next"), answer("7")],
                       question=question, tools=Table(texts={"look": "next: /api/x?cursor=a'b-private-3&page=2 (1/2? no)"}))
        self.assertNotIn("private", self.text)
        for kept in ("limit=5", "page=2", "(1/2? no)", f"name={MARK}"):
            self.assertIn(kept, self.text)

    def test_cleaning_only_its_owner_can_do_is_done_before_and_after(self):
        redactor = Redactor()
        self.trace = Trace(redactor)
        seen = []

        def owner(text):
            seen.append(text)
            return text.replace(SESSION, MARK)

        self.trace.also(owner)
        self.trace.asked(1, 1, "alone", 1, q.make("row-count", {"dataset": "d", "resource": "r", "dataset_title": f"a {SESSION} b sess\u200b-41 c",
                                                               "resource_title": "t"}).asked())
        text = self.trace.dumps({"tool_version": "t"})
        self.assertNotIn(SESSION, text)
        # Its owner is given the text with nothing hidden left in it, so an id with a zero width character inside is seen whole.
        self.assertTrue(seen and all("\u200b" not in given for given in seen))
        self.assertEqual(text.count(MARK), 2)

    def test_an_error_reading_the_request_log_costs_the_trace_alone(self):
        class Gone:
            @property
            def entries(self):
                raise RuntimeError("log")

        plain = solve(Recording([calls(("echo", {"text": "a"})), answer("7")]), COUNT, SEVEN, "fetch", Table(), Budget(10 ** 9),
                      Limits(), Redactor())
        trace = Trace(Redactor(), Gone())
        traced = solve(Recording([calls(("echo", {"text": "a"})), answer("7")]), COUNT, SEVEN, "fetch", Table(), Budget(10 ** 9),
                       Limits(), Redactor(), trace=trace)
        self.assertEqual((traced, trace.failed, trace.dumps({})), (plain, True, None))

    def test_a_result_is_shown_once_the_request_that_carried_it_was_written(self):
        # The provider failed after the request was written: the model's side was sent the result.
        self.run_trial([calls(("echo", {"text": "a"})), ProviderError("timeout", attempts=1)])
        self.assertEqual([(row["shown"]) for row in self.rows if row["kind"] == "call"], [True])
        self.assertEqual(self.rows[-1]["outcome"], "provider-error")
        # Not written at all (attempts 0): it was not.
        self.run_trial([calls(("echo", {"text": "a"})), ProviderError("network", attempts=0)])
        self.assertEqual([(row["shown"]) for row in self.rows if row["kind"] == "call"], [False])

    def test_what_cannot_be_seen_is_taken_out_before_the_cleaning_and_never_after(self):
        redactor = Redactor()
        redactor.register_secret("mcp-token-0042")
        split = "".join(f" a mcp-token{hidden}-0042 b" for hidden in ("\r", "\u2028", "\u2029", "\u200b", "\U000E0041", "\u180e", "\ufff9",
                                                                       "\u034f", "\ufe0f", "\u206a", "\x00"))
        self.run_trial([calls(("echo", {"text": split}), text=split + " pay\U000E0069\U000E0067me caf\u00e9 \u4e2d\u6587 \U0001F600 one\ntwo\tthree"),
                        answer("7")], redactor=redactor)
        reply = self.rows[2]["text"]
        self.assertEqual((reply.count(MARK), "0042" in self.text), (11, False))
        self.assertIn("payme caf\u00e9 \u4e2d\u6587 \U0001F600 one\ntwo\tthree", reply)
        self.assertEqual(tracing.visible(reply), reply)  # the page's rule takes nothing more out: nothing can come back together

    def test_data_is_kept_as_data_and_a_value_that_is_not_text_is_cleaned_leaf_by_leaf(self):
        redactor = Redactor()
        redactor.register_secret(SECRET)
        record = {"keyword": ["water", "air"], "author": "Jane Smith", "monkey_count": 12, "sessions": 4, "token_note": "x"}
        question = q.make("column-holder", {"datasets": [{"key": "d-1", "title": f"Stations {SECRET}"}, {"key": "d-2", "title": "Parks"}],
                                            "column": "city"})
        self.run_trial([calls(("look", {})), answer("7")], redactor=redactor, question=question,
                       tools=Table(texts={"look": json.dumps(record) + " Authorization: Bearer abcdef123456"}))
        data = next(row for row in self.rows if row["kind"] == "call")["data"]
        self.assertEqual(json.loads(data.split(" Authorization")[0]), record)  # a label that reads like a credential's is content here
        self.assertNotIn("abcdef123456", data)
        listed = json.loads(next(part["value"] for part in self.rows[1]["fields"] if part["label"] == "datasets"))
        self.assertEqual(listed[0]["title"], f"Stations {MARK}")
        self.assertNotIn("7731", self.text)

    def test_a_number_can_be_a_secret_and_an_id_is_not_put_back_together_by_the_cleaning(self):
        redactor = Redactor()
        redactor.register_secret("123456789")
        self.trace = Trace(redactor)
        self.trace.also(lambda text: text.replace("QUJD/REVGR0g=", MARK))
        self.assertEqual(self.trace._clean({"id": 123456789, "all": [123456789, 1.5]}, 1000)[0], '{"all": [%s, 1.5], "id": %s}' % (f"{MARK}", f"{MARK}"))
        # Taking the credential out of the middle would leave the id whole: its owner looks again afterwards.
        self.assertNotIn("QUJD/REVGR0g=", self.trace._clean("id QUJD/x:y@REVGR0g= end", 4000)[0])
        self.assertNotIn("QUJD/REVGR0g=", self.trace._clean({"k": "id QUJD/REVGR0g= end"}, 4000)[0])
        # And before: cleaned as data first, only the part after `=` of this id would go.
        self.trace.also(lambda text: text.replace("QQ-sess=AbCdEf123", MARK).replace("987654321", MARK))
        self.assertEqual(self.trace._clean("id QQ-sess=AbCdEf123 end", 4000)[0], f"id {MARK} end")
        self.assertEqual(self.trace._clean({"n": 987654321}, 4000)[0], '{"n": %s}' % MARK)  # an id that is all digits, given as a number

    def test_an_address_in_a_sentence_and_a_credential_in_a_path(self):
        clean = lambda text: Trace(Redactor())._clean(text, 4000)[0]
        for given, wanted in (
                ("Do you mean /api/1/search? I think so.", "Do you mean /api/1/search? I think so."),
                ("(see /a?limit=5).", "(see /a?limit=5)."),
                ("[next](/api?page=2) and more", "[next](/api?page=2) and more"),
                ("HTTPS://portal.test/a?api_key=ab'cdef-private&page=2", f"https://portal.test/a?api_key={MARK}&page=2"),
                ("ftp://h.test/a?who=o'neil-private", f"ftp://h.test/a?who={MARK}"),
                ('/api/1/search?fulltext=ab"cd-private-words&limit=1 next', f"/api/1/search?fulltext={MARK}&limit=1 next"),
                ("/api/1/search?fulltext=a<b>-private-words", f"/api/1/search?fulltext={MARK}"),
                ('"/x?q=se\'cret-private",', f'"/x?q={MARK}",'),
                ("/datastore/dump/abc;jsessionid=5F4DCC3B5AA765D61D8327DEB882CF99 x", f"/datastore/dump/abc;jsessionid={MARK} x"),
                ("/cb#access_token=eyJhbGciOiJIUzI1NiJ9.e30.abc", f"/cb#access_token={MARK}"),
                ("/api/3/action/x/api_key=0123456789abcdef/y", f"/api/3/action/x/api_key={MARK}/y")):
            self.assertEqual(clean(given), wanted, given)

    def test_what_takes_no_room_is_taken_out_whatever_its_kind(self):
        redactor = Redactor()
        redactor.register_secret("mcp-token-0042")
        trace = Trace(redactor)
        for hidden in "\u17b4\u17b5\u180b\u180f\u3164\u115f\u1160\uffa0\u2800\U0001d159\ufffc":
            self.assertEqual(trace._clean(f"a mcp-token{hidden}-0042 b", 100)[0], f"a {MARK} b", hex(ord(hidden)))
        # Unassigned and private use characters are kept (what they are differs between versions of Unicode, and
        # some data uses the second for rare characters of names): so a value split by one stays split, here and on the page.
        self.assertEqual(trace._clean("a mcp-token\ue000-0042 \U000e0fff b", 100)[0], "a mcp-token\ue000-0042 \U000e0fff b")
        self.assertEqual(tracing.marked("a\u200bb\rc\ue000d\ne"), "a\ufffdb\ufffdc\ue000d\ne")

    def test_caps_and_the_mark_of_a_cut(self):
        long = "word " * 3000
        self.run_trial([calls(("echo", {"text": long}), text=long), answer("9" * 400)])
        reply, call, _, end = self.rows[2:]
        self.assertEqual((len(reply["text"]), reply["cut"], len(call["data"]), len(call["arguments"]), call["cut"]),
                         (tracing.TEXT, ["text"], tracing.TEXT, tracing.ARGUMENTS, ["arguments", "data"]))
        self.assertEqual((len(end["answer"]), end["cut"]), (tracing.SHORT, ["answer"]))
        # What is left out of a value that is not text is said too: more items than are kept, or deeper than is read.
        self.run_trial([calls(("echo", {"ids": list(range(60)), "text": "x"})), calls(("echo", {"deep": [[[[[[[[[["x"]]]]]]]]]], "text": "x"})),
                        calls(("echo", {"ids": list(range(50)), "text": "x"})), answer("7")])
        self.assertEqual([row.get("cut") for row in self.rows if row["kind"] == "call"], [["arguments"], ["arguments"], None])
        self.run_trial([answer("7")])
        self.assertFalse([row for row in self.rows if "cut" in row])

    def test_a_trial_and_the_file_are_cut_at_their_bounds_and_say_so(self):
        many = [calls(("echo", {"text": "x"})) for _ in range(6)] + [answer("7")]
        with mock.patch.object(tracing, "TRIAL_ENTRIES", 5):
            self.run_trial(many)
        self.assertEqual((len(self.rows), self.kinds()[6:]), (8, [("cut", None), ("end", None)]))  # the header, five, and these
        self.assertEqual((self.rows[6]["why"], self.rows[6]["trial"], self.rows[-1]["outcome"]), ("trial", 1, "correct"))
        with mock.patch.object(tracing, "MAX_BYTES", 1800):
            self.run_trial(many)
            self.assertEqual((self.rows[-1], self.trace.full), ({"kind": "cut", "why": "size"}, True))
            self.assertLessEqual(len(self.text.encode()), 1800)  # the whole file, its header and last entry included
            self.assertGreater(len(self.rows), 3)
            self.assertEqual(len([row for row in self.rows if row["kind"] == "cut"]), 1)
            # A header larger than what is kept back for it: no file, not one its reader would refuse.
            self.assertIsNone(self.trace.dumps({"tool_version": "v" * 2000}))

    def test_an_error_in_the_recorder_costs_the_trace_and_nothing_else(self):
        class Broken(Redactor):
            def data(self, value, limit=300):
                if "BOOM" in value:  # at the second entry: what was held by then is let go
                    raise RuntimeError("recorder")
                return super().data(value, limit)

        plain = solve(Recording([calls(("echo", {"text": "BOOM"})), answer("7")]), COUNT, SEVEN, "fetch", Table(), Budget(10 ** 9),
                      Limits(), Redactor())
        trace = Trace(Broken())
        trace.asked(1, 1, "fetch", 1, COUNT.asked())
        self.assertEqual((trace.failed, len(trace.entries)), (False, 1))
        traced = solve(Recording([calls(("echo", {"text": "BOOM"})), answer("7")]), COUNT, SEVEN, "fetch", Table(), Budget(10 ** 9),
                       Limits(), Redactor(), trace=trace)
        trace.end(traced)
        self.assertEqual((traced, trace.failed, trace.entries, trace.dumps({})), (plain, True, [], None))

    def test_one_trials_answer_is_not_the_next_ones(self):
        trace = Trace(Redactor())
        for number, replies in enumerate(([answer("7")], [Reply(text="I do not know.", usage=(1, 1), stop="end")]), 1):
            trace.asked(number, number, "alone", 1, COUNT.asked())
            trace.end(solve(Recording(replies), COUNT, SEVEN, "alone", Tools(), Budget(10 ** 9), Limits(), Redactor(), trace=trace))
        first, second = [row for row in trace.entries if row["kind"] == "end"]
        self.assertEqual((first["answer"], "answer" in second, second["outcome"]), ("7", False, "no-answer"))

    def test_arguments_that_are_not_plain_json_are_still_written(self):
        self.run_trial([calls(("echo", {"text": "a", "n": float("nan"), "deep": [[[[[[[[[["x"]]]]]]]]]]})), answer("7")])
        arguments = json.loads(next(row for row in self.rows if row["kind"] == "call")["arguments"])
        self.assertEqual(arguments["n"], "nan")
        self.assertIn("…", json.dumps(arguments["deep"], ensure_ascii=False))


class Written(Command):
    def traced(self, *extra, **kwargs):
        script = self.dir / "script.json"
        script.write_text(json.dumps(kwargs.pop("script", SCRIPT)))
        code = self.tasks("--provider", "scripted", "--model", str(script), *extra, **kwargs)
        self.assertEqual((code, self.stderr), (0, ""))
        return self.written()

    def test_the_file_is_written_only_when_asked_for_and_for_its_owner_alone(self):
        self.start()
        questions = self.questions()
        plain = self.traced(questions=questions)
        self.assertEqual(sorted(plain), ["report.md", "requests.jsonl", "results.json"])
        self.assertNotIn("## Trace", plain["report.md"])
        self.out = self.dir / "traced"
        before = os.umask(0)
        try:
            files = self.traced("--trace", *self.mcp, questions=questions)
        finally:
            os.umask(before)
        self.assertEqual(sorted(files), ["report.md", "requests.jsonl", "results.json", "trace.jsonl"])
        self.assertEqual(stat.S_IMODE(os.stat(self.out / "trace.jsonl").st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.out / "results.json").st_mode), 0o644)
        self.assertIn("## Trace", files["report.md"])
        self.assertIn("trace.jsonl", self.stdout)
        rows = [json.loads(line) for line in files["trace.jsonl"].splitlines()]
        digest = lambda name: hashlib.sha256(files[name].encode()).hexdigest()
        self.assertEqual((rows[0]["results_sha256"], rows[0]["requests_sha256"]), (digest("results.json"), digest("requests.jsonl")))
        # Each trial's end is what results.json says of the trial in that place, and each condition was traced.
        trials = self.document()["tasks"]["trials"]
        ends = [row for row in rows if row["kind"] == "end"]
        asked = [row for row in rows if row["kind"] == "asked"]
        self.assertEqual([(row["trial"], row["outcome"], row["reason"]) for row in ends],
                         [(number, trial["outcome"], trial["reason"]) for number, trial in enumerate(trials, 1)])
        self.assertEqual([(row["condition"], row["attempt"]) for row in asked], [(trial["condition"], trial["attempt"]) for trial in trials])
        self.assertEqual({row["condition"] for row in asked}, {"alone", "fetch", "fetch-guided", "mcp"})
        self.assertTrue(any("guidance" in row for row in asked if row["condition"] == "fetch-guided"))
        # A directory that holds a trace holds results: nothing is written over or beside it.
        other = self.dir / "other"
        other.mkdir()
        script = self.dir / "script.json"
        for name in ("trace.jsonl", "trace.html"):
            (other / name).write_text("")
            self.assertEqual(self.tasks("--provider", "scripted", "--model", str(script), out=other, questions=questions), 2)
            self.assertIn("already holds results", self.stderr)
            (other / name).unlink()

    def test_a_question_is_numbered_by_its_place_in_the_file(self):
        self.start()
        path = self.questions()
        document = json.loads(Path(path).read_text())
        document["questions"][0]["fingerprint"] = "0" * 64  # stale: not asked, and still the file's first
        Path(path).write_text(json.dumps(document))
        files = self.traced("--trace", "--conditions", "alone", questions=path)
        self.assertEqual(self.document()["tasks"]["questions"][0]["status"], "stale")
        asked = [json.loads(line) for line in files["trace.jsonl"].splitlines()][1:]
        self.assertEqual(sorted({row["question"] for row in asked if row["kind"] == "asked"}), list(range(2, len(document["questions"]) + 1)))

    def test_the_set_is_written_byte_for_byte_when_it_holds_digests(self):
        self.start()
        seen = []
        real = open

        def spy(file, mode="r", *args, **kwargs):
            if isinstance(file, int) and "w" in mode:
                seen.append(kwargs.get("newline", "unset"))
            return real(file, mode, *args, **kwargs)

        with mock.patch("builtins.open", spy):
            self.traced("--trace", "--conditions", "alone")
        self.assertEqual(seen, [""] * 4)  # no line ending translated: the digests are of the bytes on disk
        self.out, seen[:] = self.dir / "plain", []
        with mock.patch("builtins.open", spy):
            self.traced("--conditions", "alone")
        self.assertEqual(seen, [None] * 3)  # as it was

    def test_what_an_mcp_client_alone_can_hide_is_hidden_in_every_text(self):
        from opendata_agent_check.mcpclient import McpClient
        self.start()
        questions = self.questions(hand=[{"text": "What is ZQXSESSION41 here?"}], generated=False)
        with mock.patch.object(McpClient, "without_sessions", lambda client, value: str(value).replace("ZQXSESSION41", "GONE")):
            files = self.traced("--trace", "--conditions", "alone,mcp", *self.mcp, questions=questions)
        self.assertNotIn("ZQXSESSION41", files["trace.jsonl"])
        self.assertIn("What is GONE here?", files["trace.jsonl"])

    def test_a_hand_written_question_leaves_no_answer_and_no_id_made_from_one(self):
        self.start()
        questions = self.questions(hand=[{}], generated=False)
        files = self.traced("--trace", "--conditions", "alone", questions=questions,
                            script={"format": SCRIPT["format"], "default": [{"answer": "red"}]})
        document = self.document()
        (question,) = document["tasks"]["questions"]
        self.assertEqual(document["tasks"]["trials"][0]["outcome"], "wrong")
        for hidden in (HAND["answer"], question["id"], question["fingerprint"]):
            self.assertNotIn(hidden, files["trace.jsonl"], hidden)
        self.assertIn(HAND["text"], files["trace.jsonl"])

    def test_a_trace_that_failed_is_said_and_the_rest_is_written(self):
        self.start()
        with mock.patch.object(Trace, "_clean", side_effect=RuntimeError("recorder")):
            files = self.traced("--trace")
        self.assertEqual(sorted(files), ["report.md", "requests.jsonl", "results.json"])
        self.assertIn("could not be kept", files["report.md"])
        self.assertIn("could not be kept", self.stdout)
        self.assertEqual(self.document()["tasks"]["counts"]["alone"]["completed"] > 0, True)


if __name__ == "__main__":
    unittest.main()
