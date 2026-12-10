# A before-and-after on the fixture, 9 December 2026

One model, one fixture portal, one day, fourteen questions. The method: [validation.md](validation.md). The prediction, written before the runs, and its amendment: `phases/phase-4.md`, "Prediction".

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
