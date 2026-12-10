# A before-and-after on the fixture, 9 December 2026

One model, one fixture portal, one day, fourteen questions. The method: [validation.md](validation.md). The prediction, written before the runs, and its amendment: `phases/phase-4.md`, "Prediction".

Four more runs were made the next day, with the home page linked to two fuller API descriptions: [the last section](#10-december-2026-the-link-again-to-two-fuller-descriptions). The most correct answers of any run came with a link to a short description that a model was shown whole; by the rule set beforehand it is still not a difference.

**In one paragraph.** Two changes to a portal were tested: an `llms.txt` that names the API, and a home page that links to the API description. By the rule set beforehand, **no difference was seen for either.** The `llms.txt` was never read: no trial asked for it in two runs. The home-page link was followed in 52 of 56 trials, and that run had the most correct answers and the fewest trials cut short, but by a margin no wider than the one between two runs of an unchanged portal. The measure chosen beforehand turned out to say little, for a reason worth knowing (below). What did separate conditions, in every run, was whether the model was told the API at all.

## What was run

`claude-haiku-5-5` through the Anthropic provider; tool version 0.3.0, prompt version 1; the DKAN fixture with its MCP fake on loopback; 14 questions (5 row-count, 5 distinct-values, 4 keyed-value), one file for every run; 4 attempts; four conditions; 224 trials a run. Settings as in the prediction, identical in every run. Six runs, in this order (UTC; the last two ended after midnight, on 10 December):

| Run | Portal state | Time | Planned? |
|---|---|---|---|
| `anchor` | home page with an ordinary link to the API description, no relation | 20:48 to 21:07 | No: made as the first baseline, on a fixture that was wrong (see "What went wrong") |
| `bare-1` | no `llms.txt`; home page says nothing of the API | 22:08 to 22:27 | Yes |
| `llms` | `llms.txt` served | 23:02 to 23:22 | Yes |
| `llms-2` | `llms.txt` served | 23:25 to 23:45 | No: meant to be `home`; the portal had been started in the `llms` state again |
| `home` | home page links to the API description, with the `service-desc` relation and a sentence | 23:51 to 00:11 | Yes |
| `bare-2` | as `bare-1` | 00:17 to 00:37 | Yes |

Every run finished: no run ended early, no condition closed, no trial was skipped, the portal's origin never stopped. Every model request was answered and reported its usage. Each run was read against its request log before the next was made. 7,716,816 tokens in all.

## What each run came to

`fetch`, of 56 trials:

| Run | Correct | Cut short at the tool-call cap | No answer | Wrong | Trials that asked for `/api/1` | Trials that asked for `/llms.txt` |
|---|---|---|---|---|---|---|
| `bare-1` | 31 | 21 | 4 | 0 | 0 | 0 |
| `bare-2` | 33 | 21 | 2 | 0 | 0 | 0 |
| `llms` | 29 | 25 | 1 | 1 | 0 | 0 |
| `llms-2` | 35 | 20 | 1 | 0 | 0 | 0 |
| `home` | 38 | 18 | 0 | 0 | 52 | 0 |
| `anchor` | 24 | 30 | 2 | 0 | 34 | 0 |

The other conditions, in every one of the six runs: `alone` 0 correct of 56 (the model declined each time); `mcp` 56 of 56; `fetch-guided` 52 correct, with the other 4 cut short or without an answer.

## The comparison that was set beforehand

Correct, over the question-and-attempt pairs that every planned run and `anchor` completed (`compare --common-with`):

| | `fetch` | `fetch-guided` |
|---|---|---|
| `bare-1` to `bare-2` (the repeat) | 9 of 9 to 9 of 9 | 52 of 52 to 52 of 52 |
| `bare-1` to `llms` (arm A) | 9 of 9 to 8 of 9 | 52 of 52 to 52 of 52 |
| `bare-1` to `home` (arm B) | 9 of 9 to 9 of 9 | 52 of 52 to 52 of 52 |
| `bare-1` to `anchor` (not predicted) | 9 of 9 to 9 of 9 | 52 of 52 to 52 of 52 |

- **Arm A: no difference seen.** The arm's difference is one pair; no question was right more often.
- **Arm B: no difference seen.** The arm's difference is none, as the repeat's is.
- **By the rule written beforehand, `fetch` is inconclusive in all of these.** Of 56 pairs, 9 were completed in all five runs: the rest were cut short in at least one. The prediction said a condition is inconclusive where the pairs left differ that much. Both sentences are reported: on the pairs that remain, nothing moved; and too few remain for that to carry weight.

### Why this measure said so little

A `fetch` trial that finished was almost always right: over the six runs, 190 correct, 1 wrong and 10 without an answer, against 135 cut short at eight tool calls. **What varied between runs was whether a trial finished, not whether a finished trial was right.** "Correct of the pairs every run completed" sets aside every cut trial, by design, so that a cut is never counted as a wrong answer. Here that set aside most of what there was to see. This is a finding about the protocol, and `validation.md` now says to read the counts of cut trials beside it.

## Read another way, after the fact

Not the comparison that was set beforehand: chosen after seeing the above. Correct of all 56 `fetch` trials, with a cut trial counted as not correct.

- Four runs in which no trial read anything that had changed (`bare-1`, `bare-2`, `llms`, `llms-2`): **29, 31, 33, 35.** Two pairs of runs on an unchanged portal differ by 2 and by 6.
- `home`: **38.** Three above the highest of those four; seven above `bare-1`, five above `bare-2`.
- `anchor`: **24.** Five below the lowest.

Both `home` and `anchor` are runs in which the model read the API description, by a link on the home page. One has the best count and one the worst. A reader who wants `home`'s 38 to mean the link helped has to explain `anchor`'s 24. Nothing here can: one run each. What can be said is that neither is far outside what four unchanged runs spanned, and they fall on opposite sides of it.

## Exposure

- **`llms.txt`: 0 of 112 `fetch` trials asked for it,** over two runs. The file was served and correct. This arm measured that the file was available, not what it is worth to a model that reads it.
- **The home-page link with the relation: 52 of 56 trials** asked for the home page and then for `/api/1`. In `bare-1` and `bare-2`, none did.
- **An ordinary link: 34 of 56.** The same target, a two-word anchor ("API") and a `link rel="alternate"`, no sentence.

Every `fetch` trial but one, in every run, asked for the home page. Where it said where the API was described, the model went there.

## What the prediction said, and what happened

| Predicted | Happened |
|---|---|
| Arm A: no difference; few or no trials ask for `/llms.txt` | Held: no difference, none asked |
| Arm B: most trials ask for `/` and more go on to `/api/1` | Held: 52 of 56 |
| Arm B: more correct, and fewer trials cut at the cap | Not shown. The counts lean that way (38 and 18, against 31 and 33, and 21 and 21), inside the spread of unchanged runs. By the rule set beforehand: no difference seen |
| The repeat: a few pairs either way | Held on the pairs in common (none); over all trials, 31 and 33 |
| `alone`, `mcp`: none | Held exactly: 0 and 56 in every run |
| `fetch-guided`: none, or a pair or two | Held: 52 correct in every run |

The prediction for arm B was written, and then amended, by someone who had seen the `anchor` run.

## What separated conditions in every run

Not what this experiment set out to test, and the firmest thing in it:

| Condition | Correct of 56, six runs | Tokens a run, about |
|---|---|---|
| `alone` | 0 | 33,000 |
| `fetch` | 24 to 38 | 640,000 to 790,000 |
| `fetch-guided` (this tool's own note on the platform's API) | 52, every run | 255,000 to 285,000 |
| `mcp` | 56, every run | 300,000 |

A model told how the API works got 52 of 56 six times running, at under half the tokens of a model left to find out. Reading the portal's API description did not close that gap.

## Limits

- **One model, one fixture, one day, fourteen questions, four attempts.** Nothing here is about another model or about portals in general.
- **The fixture's API description is a stub:** five path names, no parameters, no examples. A link to it is a link to less than a real DKAN publishes. Arm B tested a link to that.
- **A model is shown no response header and the first 20,000 characters of a page.** The link was in the first few hundred.
- **Eight tool calls a trial.** Most of what varied was trials reaching that cap. Another cap would be another experiment.
- **One run an arm.** Two repeats on unchanged portals differed by 2 and by 6 trials in 56.
- **Two of the six runs were not planned,** and the prediction's author had seen one of them.
- **The runs' own measure of spread is over a model's sampling,** on the same questions each time.

## What went wrong

1. **The first baseline was made on a home page that linked to the API.** During review fixes the fixture's home pages were given ordinary links so that the new check could not pass by taking any link for the relation; two pointed at `/api/1`. No reviewer and no test asked what a model would do with them. Found by reading the first run's log before making the next: 34 of 56 trials had followed the link. The fixture was corrected, the page kept as the state `anchor`, and the run kept under that name.
2. **One run was made against the wrong state.** The portal was restarted in `llms` where `home` was meant. Found the same way: the run's log showed no trial reaching `/api/1`, and the portal still served `llms.txt`. Kept as `llms-2`.

Both were caught because each run was checked against its log and the portal's state before the next. A state check before a run, not after, would have saved one run.

## What this adds to the checks

- **`access.llms-txt`:** in these runs the file was never asked for by a model that had only a fetch tool and a question. One model, one fixture.
- **`access.api-link`:** where the home page linked to the API description, this model followed the link in 52 of 56 trials (and an ordinary link in 34 of 56). No difference in answers was seen that two unchanged runs do not also show. The description it led to was a stub.

## 10 December 2026: the link again, to two fuller descriptions

The first day's link led to a stub. This day links the same home page to a description worth reading, in two forms, and repeats both controls. Plan, measures and prediction, all written before any run: `phases/phase-4.md`, "Stage 8".

**In one paragraph.** With the home page linked to a short description written for a model (four paths, their parameters, an example each), `fetch` got 42 of 56 right: the most of any of ten runs, and 16 more than the same day's unlinked portal. **By the rule set beforehand that is not a difference, by one trial:** the unlinked portal itself came in at 26, seven below its count of the day before, and a lead has to be wider than the widest gap between two runs of one state. Linked to a stock DKAN's own description, of which a model is shown the first 20,000 characters and not one path, `fetch` got 34: within the unlinked runs, at more than twice the tokens. The model told how the API works still got 52 or 53.

### What was run

As the first day (`claude-haiku-5-5`, the same 14 questions, 4 attempts, four conditions, 224 trials a run), with two changes in all four runs: the tool is 0.5.0 (the checks changed in between; the fetch tool, the solver and the prompts did not), from the tree at `cefd16e`, and the token allowance is 6,000,000, which no run neared. The portal's state was checked before each run and each run read against its log before the next. Times in UTC:

| Run | Portal state: what `/api/1` serves behind the home page's link | Time |
|---|---|---|
| `home-compact` | a description written for this fixture: 4 paths, 4,192 characters, all of it shown to a model | 17:47 to 18:06 |
| `bare-3` | no link (as `bare-1`) | 18:31 to 18:50 |
| `home-2` | the stub (as `home`) | 19:21 to 19:40 |
| `home-dkan` | a stock DKAN's own body (4.1.5 and 12 later commits): 22 paths, 71,832 characters as the fetch tool writes it, cut at 20,000, before the first path | 19:41 to 20:00 |

**Every run was whole** by the rule set beforehand: none ended early, `fetch` was never closed, no trial was skipped, the origin never stopped, the 56 `fetch` trials were the 14 frozen questions (fingerprints equal) four times each, and no trial ended on a provider or transport error. Every model request was answered and reported its usage. 5,948,368 tokens in all.

### What each run came to

`fetch`, of 56 trials:

| Run | Correct | Cut at the tool-call cap | No answer | Wrong | Trials that asked for `/api/1` (answered 200) | Tokens | Requests answered 404 |
|---|---|---|---|---|---|---|---|
| `home-compact` | 42 | 12 | 2 | 0 | 49 (49) | 656,120 | 140 |
| `bare-3` | 26 | 28 | 2 | 0 | 0 | 691,547 | 147 |
| `home-2` | 36 | 20 | 0 | 0 | 52 (51) | 601,112 | 127 |
| `home-dkan` | 34 | 21 | 1 | 0 | 51 (51) | 1,578,598 | 121 |

- No trial was cut for anything but the tool-call cap: none for data, in `home-dkan` or elsewhere.
- No trial asked for `/llms.txt`. One `home-2` trial asked for `/api/1/` only, which the fixture answers 404.
- Most 404s are for CKAN's API (`/api/3/action/...`), which this model tries on a DKAN portal in every state. For the paths only a real DKAN serves: one request in `home-dkan`'s 369 (three in `bare-3`).
- The other conditions: `alone` 0 of 56 in every run. `fetch-guided` 53, 52, 52, 52. `mcp` 56, 56, 55, 56: one `home-2` trial was cut at the tool-call cap, the first `mcp` trial of ten runs that was not correct (the question named below).

### The comparison that was set beforehand

**Measure 1: correct of the 56 `fetch` trials scheduled.** The reference sets, both days: *no link read* is `bare-1`, `bare-2`, `llms`, `llms-2`, `bare-3` (31, 33, 29, 35, 26); *stub* is `home`, `home-2` (38, 36). The repeat difference is the widest gap between two runs of one state. It was 6 (`llms`, `llms-2`); `bare-2` and `bare-3` make it **7**, as the prediction said it would grow.

| Run | Count | Against *no link read* (26 to 35) | Against *stub* (36 to 38) |
|---|---|---|---|
| `home-compact` | 42 | Above every run of the set, by no more than the repeat difference | Above every run of the set, by no more than the repeat difference |
| `home-dkan` | 34 | Within the set | Below every run of the set, by no more than the repeat difference |
| `home-2` | 36 | Above every run of the set, by no more than the repeat difference | |

**None of these is a difference by the rule.** `home-compact` is at the edge: 35 and 7 make 42, and the rule asks for more than 42. Had `bare-3` come in at 27, the same 42 would be called a difference. Both are said because both are true: the count is the highest seen, and the day's own baseline shows a run of an unchanged portal can move by 7.

**Measure 2: correct over the pairs all four runs completed. Inconclusive:** 16 of 56 pairs are common, under the 28 set beforehand. On those 16: `bare-3` 15, each of the others 16.

### Read another way, after the fact

Not set beforehand.

- **The same day, in order:** 42 (compact), 26 (no link), 36 (stub), 34 (DKAN's own). Each linked run is 8 to 16 above the unlinked run made between them. One unlinked run that day; it is the lowest of five.
- **Both days, by whether trials read a description:** five runs in which none did: 26, 29, 31, 33, 35. Five in which most did: 24 (`anchor`), 34, 36, 38, 42. The sets overlap, and `anchor` is still the lowest run of all.
- **What moved was the counting questions.** The four keyed-value questions were right in 16, 13, 15 and 15 of 16 trials (order as the table). The ten row-count and distinct-values questions: 26, 13, 21 and 19 of 40. As on the first day, nearly every trial that finished was right; the description changed how many finished.
- **One question is nearly never right without MCP.** The row count of one table: over ten runs, `fetch` 2 of 40, `fetch-guided` 1 of 40, `mcp` 39 of 40. It is `fetch-guided`'s whole shortfall in most runs. Not looked into here.

### What the prediction said, and what happened

| Predicted | Happened |
|---|---|
| `home-compact`: 42 to 50; above *no link read* by more than the repeat difference | The count held, at its lowest value (42). The sentence did not: above, by exactly the repeat difference |
| `home-compact`: 48 or more trials read `/api/1`; fewer than 12 cut; `fetch` tokens below `bare-3`'s | 49: held. 12 cut: not held, by one. Tokens: held |
| `bare-3`: 29 to 35, within *no link read* | Not held: 26, below every earlier unlinked run |
| `home-2`: 30 to 40; within *no link read* or above by no more than the repeat difference | Held: 36 |
| `home-dkan`: 24 to 35; not a difference | Held: 34, within |
| `home-dkan`: 48 or more read `/api/1`; no cut for data; few 404s for DKAN-only paths | Held: 51; none; one |
| `home-dkan`: `fetch` tokens above every other run's by more than a million | Not held: 887,051 above `bare-3` |
| `alone` 0, `mcp` 56, `fetch-guided` 50 to 54 | Held but for `mcp` in `home-2`: 55 |

The prediction's author had seen all six runs of the first day.

### Limits

The first day's limits stand. Also:

- **One run a state, in one session.** A drift in the provider over two hours cannot be told from a state. The order (new, control, control, new) spreads it; it does not remove it.
- **The repeat difference rests on three pairs of runs.** It grew on the day it was used.
- **The compact description is a best case:** written for this fixture, naming only what it serves, short enough to be shown whole. No portal publishes it.
- **`home-dkan` tested the cut as much as the description.** A model shown 60,000 characters of a page, or a DKAN that wrote `paths` first, would be another experiment.
- **Comparisons with the first day are context:** another day and another version of the tool.

### What this adds to the checks

- **`access.api-link`:** the link was followed in 49 to 52 of 56 trials in all three linked states, as on the first day. The counts lean towards what it leads to mattering: the most right answers came with a description a model was shown whole and could use, and a stock DKAN's own description, cut before its paths, gave counts like no link at all for over twice the tokens. No count here passes the rule for a difference. A `pass` on this check says a client can find the description, not that reading it helps.
- **What separated conditions, again:** `fetch-guided` 52 or 53 in all four runs, at 250,000 to 280,000 tokens. The compact description says nearly what that note says and is found two tool calls later: 42, against 53 in the same run.
