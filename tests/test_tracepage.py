"""The page made of a task run's trace: what it shows, that nothing from a file reaches it unescaped, and what it refuses."""

import hashlib
import json
import os
import stat
from html.parser import HTMLParser
from unittest import mock

from opendata_agent_check import tracepage
from opendata_agent_check.tasks import trace as tracing

from .test_cli import run as cli
from .test_task_command import SCRIPT
from .test_task_trace import Written

html_of = lambda text: __import__("html").escape(text, quote=True)
HOSTILE = '</pre><script>alert(1)</script><img src=x onerror="go()"> & \u202eevil\u2066 javascript:alert(2) \'q\' HOSTILE-MARK'
TAGS = {"html", "head", "meta", "title", "style", "body", "h1", "h2", "p", "ul", "ol", "li", "table", "thead", "tbody", "tr",
        "th", "td", "details", "summary", "section", "pre", "code", "div", "span", "dl", "dt", "dd", "b", "br"}
ATTRIBUTES = {"lang", "charset", "http-equiv", "content", "name", "class", "colspan"}
CLASSES = {"model", "portal", "client", "who", "soft", "steps", "outcome"}


class Seen(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags, self.attributes, self.text = set(), [], []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self.attributes += attrs

    def handle_data(self, data):
        self.text.append(data)


def hostile(value):
    """Every string of an entry replaced, but for the members a trace's reader checks as words."""
    if isinstance(value, dict):
        return {key: (item if key in ("kind", "condition", "state", "format", "results_sha256", "requests_sha256", "why",
                                      "outcome", "reason", "cut") else hostile(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [hostile(item) for item in value]
    return HOSTILE if isinstance(value, str) else value


class Page(Written):
    # The harness is Written's; its own tests are not run again here.
    test_the_file_is_written_only_when_asked_for_and_for_its_owner_alone = None
    test_a_hand_written_question_leaves_no_answer_and_no_id_made_from_one = None
    test_a_trace_that_failed_is_said_and_the_rest_is_written = None
    test_a_question_is_numbered_by_its_place_in_the_file = None
    test_the_set_is_written_byte_for_byte_when_it_holds_digests = None
    test_what_an_mcp_client_alone_can_hide_is_hidden_in_every_text = None

    def made(self, *extra):
        self.start()
        script = dict(SCRIPT, default=[{"calls": [{"name": "fetch", "arguments": {"url": "/api/1/search"}},
                                                   {"name": "fetch", "arguments": {"url": "https://elsewhere.test/x"}}]},
                                       {"answer": "7"}])
        self.traced("--trace", "--conditions", "alone,fetch", *extra, script=script)
        return self.out

    def lines(self):
        return [json.loads(line) for line in (self.out / "trace.jsonl").read_text().splitlines()]

    def rewrite(self, rows, name="trace.jsonl"):
        os.chmod(self.out / name, 0o600)
        (self.out / name).write_text("".join(json.dumps(row) + "\n" for row in rows))

    def refused(self, *words):
        code, out, err = cli(["trace", str(self.out)])
        self.assertEqual((code, out, (self.out / "trace.html").exists()), (2, "", False), err)
        for word in words:
            self.assertIn(word, err)

    def page(self):
        code, out, err = cli(["trace", str(self.out)])
        self.assertEqual((code, err), (0, ""), out)
        return (self.out / "trace.html").read_text()

    def test_a_page_of_a_run(self):
        self.made()
        before = os.umask(0)
        try:
            page = self.page()
        finally:
            os.umask(before)
        self.assertEqual(stat.S_IMODE(os.stat(self.out / "trace.html").st_mode), 0o600)
        seen = Seen()
        seen.feed(page)
        text = " ".join(seen.text)
        self.assertLessEqual(seen.tags, TAGS)
        self.assertIn(("content", tracepage.CSP), seen.attributes)
        for words in ("Trace of a task run", "Question 1", "fetch, attempt 1", "the model called", "/api/1/search", "GET http://127.0.0.1",
                      "ANSWER: 7", "Answer read from the last reply", "not run", "as private as the portal", "a scripted stand-in"):
            self.assertIn(words, text, words)
        self.assertNotIn("elsewhere.test", page)  # the call that was refused: its arguments are in no file
        document = json.loads((self.out / "results.json").read_text())
        for question in document["tasks"]["questions"]:
            self.assertNotIn(question["id"], page)
            self.assertNotIn(question["fingerprint"], page)
        # Again into the same place: refused, and the first page is left.
        code, _, err = cli(["trace", str(self.out)])
        self.assertEqual((code, (self.out / "trace.html").read_text() == page), (2, True))
        self.assertIn("already there", err)
        other = self.dir / "elsewhere.html"
        self.assertEqual(cli(["trace", str(self.out), "--out", str(other)])[0], 0)
        self.assertEqual(other.read_text(), page)

    def test_nothing_from_a_file_reaches_the_page_as_markup(self):
        self.made()
        rows = [hostile(row) for row in self.lines()]
        log = [json.loads(line) for line in (self.out / "requests.jsonl").read_text().splitlines()]
        for entry in log:
            entry.update(url=HOSTILE, method=HOSTILE, outcome=HOSTILE, purpose=HOSTILE, status=None)  # with no status, the outcome is printed
        self.rewrite(log, "requests.jsonl")
        rows[0]["requests_sha256"] = hashlib.sha256((self.out / "requests.jsonl").read_bytes()).hexdigest()
        self.rewrite(rows)
        page = self.page()
        seen = Seen()
        seen.feed(page)
        self.assertLessEqual(seen.tags, TAGS)
        for name, value in seen.attributes:
            self.assertIn(name, ATTRIBUTES)
            self.assertNotIn("HOSTILE-MARK", value or "")
            if name == "class":
                self.assertIn(value, CLASSES)
        self.assertEqual((page.count("<script"), page.count("<img"), page.count("onerror=\"")), (0, 0, 0))
        text = " ".join(seen.text)
        self.assertGreater(text.count("HOSTILE-MARK"), 10)
        self.assertIn("<script>alert(1)</script>", text)  # there as text, as it was written
        self.assertNotIn("\u202e", page)
        self.assertNotIn("\u2066", page)
        self.assertIn("\ufffdevil\ufffd", page)  # marked where it stood, so that nothing on either side of it is joined
        self.assertEqual(page.count("</pre>"), page.count("<pre"))

    def test_an_unsent_request_is_shown_without_its_address(self):
        self.made()
        log = [json.loads(line) for line in (self.out / "requests.jsonl").read_text().splitlines()]
        rows = self.lines()
        call = next(row for row in rows if row["kind"] == "call" and row["state"] == "ran" and row["requests"])
        entry = next(entry for entry in log if entry["seq"] == call["requests"][0])
        entry.update(sent=False, outcome="robots-disallowed", url="http://127.0.0.1/UNSENT-ADDRESS")
        self.rewrite(log, "requests.jsonl")
        rows[0]["requests_sha256"] = hashlib.sha256((self.out / "requests.jsonl").read_bytes()).hexdigest()
        self.rewrite(rows)
        page = self.page()
        self.assertIn("Not sent: robots-disallowed", page)
        self.assertNotIn("UNSENT-ADDRESS", page)

    def test_a_call_that_was_not_run_lists_its_requests_without_their_addresses(self):
        self.made()
        log = [json.loads(line) for line in (self.out / "requests.jsonl").read_text().splitlines()]
        rows = self.lines()
        refused = next(row for row in rows if row["kind"] == "call" and row["state"] == "refused")
        last = max(entry["seq"] for entry in log)
        base = dict(next(entry for entry in log if entry.get("trial") == refused["trial"]), url="http://127.0.0.1/MODEL-ADDRESS")
        log += [dict(base, seq=last + 1, sent=False, outcome="robots-disallowed", status=None),
                dict(base, seq=last + 2, sent=True, outcome="response", status=403)]
        refused["requests"] = [last + 1, last + 2]
        self.rewrite(log, "requests.jsonl")
        rows[0]["requests_sha256"] = hashlib.sha256((self.out / "requests.jsonl").read_bytes()).hexdigest()
        self.rewrite(rows)
        page = self.page()
        self.assertIn("<li>Not sent: robots-disallowed</li><li>GET &rarr; 403</li>", page)
        self.assertNotIn("MODEL-ADDRESS", page)

    def test_a_request_is_one_calls_and_a_trial_has_its_bound(self):
        self.made()
        rows = self.lines()
        ran = [index for index, row in enumerate(rows) if row["kind"] == "call" and row["state"] == "ran" and row["requests"]]
        again = dict(rows[ran[0]], call=99)
        self.rewrite(rows[:ran[0] + 1] + [again] + rows[ran[0] + 1:])
        self.refused("a request named by more than one call")
        self.rewrite(rows)
        with mock.patch.object(tracepage, "TRIAL_ENTRIES", 2):
            self.refused("more entries than a trial is given")

    def test_the_results_own_text_is_escaped_and_every_condition_has_its_row(self):
        self.made()
        results = json.loads((self.out / "results.json").read_text())
        results["run"]["target"] = "http://127.0.0.1/" + HOSTILE
        results["run"]["started"] = HOSTILE
        results["tasks"]["model"].update(provider="openai", name=HOSTILE)
        results["tasks"]["prompt_version"] = HOSTILE
        results["tasks"]["counts"]["fetch"]["ungraded"] = 5
        results["tasks"]["counts"]["fetch"]["cut"] = {"limit.turns": 2}
        results["tasks"]["conditions"]["mcp"] = {"available": False, "reason": "no-server", "closed": None}
        (self.out / "results.json").write_text(json.dumps(results))
        rows = self.lines()
        rows[0]["results_sha256"] = hashlib.sha256((self.out / "results.json").read_bytes()).hexdigest()
        rows[0]["tool_version"] = HOSTILE
        self.rewrite(rows)
        page = self.page()
        seen = Seen()
        seen.feed(page)
        self.assertLessEqual(seen.tags, TAGS)
        self.assertEqual((page.count("<script"), page.count("<img")), (0, 0))
        self.assertEqual(" ".join(seen.text).count("HOSTILE-MARK"), 2)  # the target and the model's name; the short members are cut before it
        self.assertIn('<tr><td>mcp</td><td colspan="3">unavailable</td></tr>', page)
        self.assertRegex(page, r"<tr><td>fetch</td><td>\d+ of \d+</td><td>7</td><td>0</td></tr>")
        self.assertIn("at most 12 model replies and 8 tool calls", page)

    def edited_results(self, change):
        results = json.loads((self.out / "results.json").read_text())
        change(results)
        (self.out / "results.json").write_text(json.dumps(results))
        rows = self.lines()
        rows[0]["results_sha256"] = hashlib.sha256((self.out / "results.json").read_bytes()).hexdigest()
        self.rewrite(rows)

    def test_results_that_hold_what_no_run_writes_make_a_page_or_a_plain_refusal(self):
        self.made()
        self.assertEqual(len({row["question"] for row in self.lines() if row["kind"] == "asked"}) > 1, True)

        def change(results):
            results["run"]["target"] = "http://127.0.0.1/\ud800/here"  # text that cannot be encoded: taken out, not written
            results["tasks"]["counts"]["alone"].update(correct=-5, completed=10 ** 4000, skipped=10 ** 12,
                                                       cut={"a": int("9" * 4300), "b": int("9" * 4300), "c": 2})
            results["tasks"]["limits"]["turns"] = 10 ** 4000
            results["tasks"]["prompt_version"] = "0-older"

        self.edited_results(change)
        page = self.page()
        self.assertIn("<code>http://127.0.0.1/\ufffd/here</code>", page)
        self.assertIn("<tr><td>alone</td><td>other of other</td><td>2</td><td>other</td></tr>", page)
        self.assertIn("at most other model replies", page)
        self.assertIn("The text every trial opened with is not shown", page)
        self.assertNotIn("You are answering one question", page)
        # Whatever else is wrong with what was handed over: one line, no traceback, no page.
        (self.out / "trace.html").unlink()
        with mock.patch.object(tracepage, "render", side_effect=RuntimeError("anything")):
            code, out, err = cli(["trace", str(self.out)])
        self.assertEqual((code, out, err.count("\n"), "Traceback" in err, (self.out / "trace.html").exists()), (2, "", 1, False, False))
        with mock.patch.object(tracepage, "PAGE_BYTES", 2000):
            self.refused("larger than one this tool writes")

    def test_a_cut_is_marked_on_the_member_that_was_cut(self):
        self.made()
        rows = self.lines()
        call = next(row for row in rows if row["kind"] == "call" and row["state"] == "ran")
        call["cut"] = ["arguments"]
        end = next(row for row in rows if row["kind"] == "end" and "answer" in row)
        end["cut"] = ["answer"]
        first = next(row for row in rows if row["kind"] == "asked")["question"]
        for row in rows:  # every trial of a question was asked the same, a cut included
            if row["kind"] == "asked" and row["question"] == first:
                row["fields"][0]["cut"] = ["value"]
        self.rewrite(rows)
        page = self.page()
        self.assertIn(f'<pre class="model">{html_of(call["arguments"])}<br>[cut here]</pre>', page)
        self.assertIn(f'<pre class="model">{html_of(end["answer"])}<br>[cut here]</pre>', page)
        self.assertRegex(page, r"<dd>[^<]* \[cut here\]</dd>")
        self.assertEqual(page.count("[cut here]"), 3)

    def test_a_trial_the_results_do_not_hold_is_refused(self):
        self.made()
        self.edited_results(lambda results: results["tasks"]["trials"].pop())
        self.refused("one is not in results.json")

    def test_only_the_requests_a_call_names_are_held(self):
        self.made()
        named = {seq: None for row in self.lines() if row["kind"] == "call" for seq in row["requests"]}
        body = (self.out / "requests.jsonl").read_bytes()
        self.assertEqual((set(tracepage._requests(body, named)), 0 < len(named) < len(body.splitlines())), (set(named), True))

    def test_without_the_request_log_the_page_says_so(self):
        self.made()
        (self.out / "requests.jsonl").unlink()
        page = self.page()
        self.assertIn("requests are not listed", page)
        self.assertNotIn("GET http", page)

    def test_files_that_are_not_of_one_run_are_refused(self):
        first = self.made()
        self.out = self.dir / "second"
        script = self.dir / "script.json"
        self.assertEqual(self.tasks("--provider", "scripted", "--model", str(script), "--trace", "--conditions", "alone,fetch",
                                    "--trials", "2"), 0)  # another run: two made alike in one second can be the same bytes
        for name in ("results.json", "requests.jsonl"):
            kept = (self.out / name).read_text()
            (self.out / name).write_text((first / name).read_text())
            self.refused(f"{name} is not the file this trace was written with")
            (self.out / name).write_text(kept)
        self.page()

    def test_a_trace_out_of_order_or_at_odds_with_the_results_is_refused(self):
        self.made()
        rows = self.lines()
        asked = [index for index, row in enumerate(rows) if row["kind"] == "asked"]
        end = next(index for index, row in enumerate(rows) if row["kind"] == "end")
        call = next(index for index, row in enumerate(rows) if row["kind"] == "call" and row["state"] == "ran" and row["requests"])
        change = lambda index, **members: [dict(row, **members) if at == index else row for at, row in enumerate(rows)]
        cases = [
            (rows[:1] + rows[asked[1]:] + rows[1:asked[1]], "trials are not in order"),
            (change(asked[0], condition="mcp"), "not the one results.json holds"),
            (change(asked[0], trial=9999), "not in results.json"),
            (change(end, outcome="wrong"), "did not end as results.json says"),
            (rows[:end] + rows[end + 1:], "before the last one ended"),
            (rows[:asked[0]] + rows[asked[0] + 1:], "no trial that is open"),
            (rows + [rows[end]], "no trial that is open"),
            (change(call, requests=[1]), "not this trial's in requests.jsonl"),
            (change(call, requests=[99999]), "not this trial's in requests.jsonl"),
            (rows[:3] + [{"kind": "cut", "why": "size"}] + rows[3:4], "after the one that says the file was cut"),
            (rows[1:], "opens with its header"),
            (change(asked[1], sentence="Another question?") if rows[asked[1]]["question"] == rows[asked[0]]["question"] else
             change(asked[2], sentence="Another question?"), "not the one its earlier trials were asked"),
            (rows[:end] + [{"kind": "cut", "why": "trial", "trial": rows[end]["trial"]}] + rows[end + 1:], "before the last one ended"),
            (rows + [rows[0]], "opens with its header"),
            (rows[:call - 1] + [rows[call], rows[call - 1]] + rows[call + 1:], "a call of no reply before it"),
            (rows[:call + 1] + [dict(rows[call], call=98, requests=[]), dict(rows[call], call=99, requests=[])] + rows[call + 1:],
             "a call of no reply before it"),
            (change(call, turn=7), "a call of no reply before it"),
            (rows[:call + 1] + [rows[call - 1]] + rows[call + 1:], "replies are not in order"),
            (rows[:-1], "does not hold every trial"),
            (rows[:asked[-1]], "does not hold every trial"),
            (rows[:1], "does not hold every trial"),
            (rows[:asked[1]] + [dict(row, trial=row["trial"] + 1) if "trial" in row else row for row in rows[asked[1]:]], "one is missing"),
            (change(asked[0], question=999), "not the one results.json holds"),
            (change(asked[0], question=rows[asked[-1]]["question"]), "not the one results.json holds"),
            (rows[:call] + [{"kind": "cut", "why": "trial", "trial": rows[call]["trial"]}] + rows[call:], "after the one that says the trial was cut"),
        ]
        self.assertEqual((rows[call - 1]["kind"], rows[call - 1]["calls"], rows[-1]["kind"]), ("reply", 2, "end"))
        for changed, words in cases:
            self.rewrite(changed)
            self.refused(words)

    def test_an_entry_that_is_not_a_traces_is_refused_with_its_line(self):
        self.made()
        rows = self.lines()
        reply = next(index for index, row in enumerate(rows) if row["kind"] == "reply")
        refused = next(index for index, row in enumerate(rows) if row["kind"] == "call" and row["state"] == "refused")
        cases = [({"kind": "other"}, "not a kind"), ("text", "not an entry"), (dict(rows[reply], turn="1"), "member turn"),
                 (dict(rows[reply], turn=True), "member turn"), (dict(rows[reply], turn=-1), "not a count"),
                 ({key: value for key, value in rows[reply].items() if key != "text"}, "no member text"),
                 (dict(rows[refused], name="fetch"), "holds no name"), (dict(rows[refused], state="done"), "not a call"),
                 (dict(rows[refused], requests=["1"]), "not a call"), ({"kind": "cut", "why": "bored"}, "not a reason"),
                 (dict(rows[reply], text="\ud800"), "cannot be encoded"), (dict(rows[reply], z=[[]] * 5), "a member no entry of its kind has"),
                 (dict(rows[reply], cut=["turn", "nothing"]), "a cut of no member"), (dict(rows[reply], cut=["text"] * 20), "a cut of no member"),
                 (dict(rows[reply], cut=[1]), "a cut of no member")]
        for entry, words in cases:
            self.rewrite(rows[:reply] + [entry] + rows[reply + 1:])
            self.refused(words, f"line {reply + 1}")
        self.rewrite([dict(rows[0], format="another/1")] + rows[1:])
        self.refused("not of a format")
        self.rewrite([dict(rows[0], caps={"text": [[]] * 5})] + rows[1:])
        self.refused("caps are a few numbers")
        for member, value in (("caps", "none"), ("prompt_version", ["1"]), ("tool_version", None)):
            self.rewrite([dict(rows[0], **{member: value})] + rows[1:])
            self.refused(f"member {member}", "line 1")
            self.rewrite([{name: held for name, held in rows[0].items() if name != member}] + rows[1:])
            self.refused(f"no member {member}", "line 1")
        self.rewrite([dict(rows[0], results_sha256="zz")] + rows[1:])
        self.refused("not a SHA-256")
        (self.out / "trace.jsonl").write_bytes(b"")
        self.refused("empty")
        (self.out / "trace.jsonl").write_bytes(b"\xff\xfe")
        self.refused("not UTF-8")
        (self.out / "trace.jsonl").unlink()
        self.refused("trace.jsonl could not be read")
        self.assertEqual(cli(["trace", str(self.out / "results.json")])[0], 2)

    def test_a_request_log_that_is_not_one_is_refused(self):
        self.made()
        rows = self.lines()
        log = [json.loads(line) for line in (self.out / "requests.jsonl").read_text().splitlines()]
        sent = next(index for index, entry in enumerate(log) if entry["sent"])
        for changed, words in (([*log, log[0]], "not numbered as one is"), ([*log, {"no": "seq"}], "not an entry"),
                               (log[1:], "not numbered as one is"),
                               ([*log[:sent], dict(log[sent], url="\ud800"), *log[sent + 1:]], "cannot be encoded"),
                               ([*log[:sent], dict(log[sent], url="\ud800", sent=False), *log[sent + 1:]], "cannot be encoded")):
            self.rewrite(changed, "requests.jsonl")
            rows[0]["requests_sha256"] = hashlib.sha256((self.out / "requests.jsonl").read_bytes()).hexdigest()
            self.rewrite(rows)
            self.refused(words, "requests.jsonl")

    def test_a_file_larger_than_one_this_tool_writes_is_refused(self):
        self.made()
        with mock.patch.object(tracepage, "READ_BYTES", 200):
            self.refused("larger than a file this tool writes")

    def test_a_trace_cut_at_its_size_still_makes_a_page(self):
        with mock.patch.object(tracing, "MAX_BYTES", 2500):
            self.made()
        self.assertEqual(self.lines()[-1], {"kind": "cut", "why": "size"})
        self.assertLessEqual(len((self.out / "trace.jsonl").read_bytes()), tracepage.READ_BYTES)
        self.assertIn("The trace was cut at its size limit", self.page())

    def test_a_check_run_has_no_trace(self):
        self.made()
        results = json.loads((self.out / "results.json").read_text())
        results["tasks"] = None
        (self.out / "results.json").write_text(json.dumps(results))
        rows = self.lines()
        rows[0]["results_sha256"] = hashlib.sha256((self.out / "results.json").read_bytes()).hexdigest()
        self.rewrite(rows)
        code, _, err = cli(["trace", str(self.out)])
        self.assertEqual(code, 2)
        self.assertRegex(err, "results.json")
