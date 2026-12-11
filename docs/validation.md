# A before-and-after run

How to test whether a change to a portal moves what a model gets right, with this tool, on a portal you control. The task test itself: [tasks.md](tasks.md).

What this can show: on this portal, with these questions and this model, a change was followed by a difference in outcomes that was larger, or not larger, than the difference between two runs with no change. What it cannot show: anything about another model, another portal, or agents in general; that the change caused the difference; the size of an effect anywhere else.

## 1. Pick one change

One thing a check reports (`check` before and after: one finding differs), and no change to the data. A change to the data makes questions stale, and stale questions are left out.

## 2. Freeze everything else

- One questions file, written once (`questions`), used for every run.
- One model, one `--trials`, the same limits, profile and tool version. `compare` refuses runs that differ in model, prompt version, judge or trial limits.
- **Settings under which no shared cap can be reached.** The portal request budget is shared by both fetch conditions and stops `mcp` too. A change that makes a model fetch more must not be able to close another condition. A trial makes at most 8 tool calls, so:

| Option | At least |
|---|---|
| `--max-requests` | 2 x questions x trials x 8, plus what `questions` used (at most 1,000: choose `--trials` to fit) |
| `--mcp-max-calls` | questions x trials x 8 |
| `--mcp-max-requests` | the line above, plus 32 (it may not be less than `--mcp-max-calls`) |
| `--max-tokens` | about twice what one run is expected to use |

Write the commands down before the first run. Do not change a setting after looking at a result.

## 3. Run: before, after, before

```bash
opendata-agent-check tasks URL --questions questions.json --provider P --model M --trials 4 \
  --max-requests 1000 --mcp-max-calls 448 --mcp-max-requests 480 --max-tokens 2500000 \
  --mcp ENDPOINT --profile NAME --out before-1
```

Then make the change and run into `after`; undo it and run into `before-2`. The second "before" run is there so that drift over the session shows up between the two runs that should agree. With two changes: before, change A, change B, before.

## 4. Compare over the same pairs

```bash
opendata-agent-check compare before-1 after --common-with before-2
opendata-agent-check compare before-1 before-2 --common-with after
```

`--common-with` keeps only the question-and-attempt pairs every named run completed, so both comparisons count the same trials. For each condition `compare` prints:

- correct of those pairs, in each run;
- the same per attempt, with the lowest and highest;
- how many questions were right more often, less often and as often;
- correct of all the trials both runs set out to make, completed or not;
- for each run, the first two and each one named with `--common-with`: its trials cut short and skipped, by reason, whether the condition closed, and the work done (tokens, tool calls attempted, model requests), over all of that run's trials. A pair left out because another run lacked it is counted in a note below the conditions.

Notes also say when the runs had different token or time allowances, portal request budgets or MCP caps: none of these stops a comparison, and each is a setting that was meant to be frozen.

Counts only: no percentage and no test of significance. The attempts repeat the same questions, so a spread between attempts is never a sample of questions. Where the attempts of a condition do not hold the same questions (some were cut short in one attempt and not another), `compare` says so: part of that spread is which questions were completed.

## 5. Was the change ever read?

```bash
python -m opendata_agent_check.tasks.exposure after /llms.txt
```

(`python tools/exposure.py after /llms.txt` from a source checkout.) It prints, per condition, how many trials sent the portal a request for that path, how many of those requests were answered 200, and, apart, requests that were not sent: stopped by this tool (`robots.txt`, the budget) or with no connection made. The path is compared as it was written in the request: `/llms%2Etxt` is not `/llms.txt`. A request made during a trial carries its condition and the trial's number in `requests.jsonl`. A change no trial read was available, not used: say so.

**A request for a page is not a reading of everything on it.** The fetch tool gives a model the status, the media type and the first 20,000 characters of the body. It gives no response header. So a change made in a `Link` header, or far down a long page, can pass its check (`access.api-link` reads headers and up to 5 MB) and still never be in front of the model. Put the change where the model can see it, or say that it was not.

## 6. Read it

- **The repeat difference** (before against before) is one observation of how far two identical runs differ. It is not a noise floor: one draw.
- **The change's difference** (before against after) is read against it, in the condition the change could reach. "No larger than the repeat difference" is a result.
- **The other conditions** are references. `alone` has no tool and `mcp` does not read what a page says: neither should move. Both are often at an extreme (none right, all right), where they can show a broken run and little else.
- **Look at the trials that were cut short before the answers.** "Correct of the pairs every run completed" sets a cut trial aside, so that a limit is never counted as a wrong answer. Where runs differ mostly in how many trials finish, that leaves few pairs and little to see. Each run's line gives its cut trials by reason: read those first, and say which measure a conclusion rests on.
- **Check the portal's state before each run, not after:** one request for the thing that changed.
- **Inconclusive, not zero:** a condition that closed, a skipped trial, a portal that stopped, a run that ended on its tokens. Name the event; do not rerun with other settings and report only that.

## On the fixture

`tools/fixture_portal.py dkan PORT mcp STATE` serves one portal in three states that differ in one finding each and in no data: `bare`, `llms` (`access.llms-txt` passes), `home` (`access.api-link` passes). Two more are `home` with another body at the address the link names: `home-compact` (a short description written for the fixture) and `home-dkan` (the body a DKAN install serves there); the script below starts `bare`, `llms` and `home` only. `bash tools/validation_check.sh BIN` (`BIN`: the directory holding an installed `opendata-agent-check` and its `python`) runs this page's commands against them with a scripted model, which cannot react to what it reads: it checks the commands and the printed lines, not an effect.

One such experiment, with a real model, written up: [validation-fixture.md](validation-fixture.md).
