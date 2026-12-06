# Reviewers

Which model or tool reviews what. Per role, candidates in order; the first available runs. One attempt per candidate: a timeout or transport error goes to the next one. A reviewer never shares a context with the author. Rules for acting on findings: `AGENTS.md`, "Findings bar".

| Role | When | Candidates | Brief |
|---|---|---|---|
| plan-review | Full tier: the phase file's stage plan, before the first stage | 1. codex `review_plan` · 2. `plan-reviewer` agent | sequencing, missing risks, unstated decisions, scope creep |
| stage-review | Medium and Full: each stage diff | 1. codex `review_diff` (Full: `profile: security`) · 2. the other Claude model, fresh agent | defects with a concrete input and the command that shows it |
| plan-vs-diff | phase end | 1. codex `plan_vs_diff` · 2. `plan-diff-reviewer` agent | implemented / missing / out of scope |
| cold-read | phase end | Opus 5.5 fresh agent on a `git archive` copy of the head; no plan, no phase file, no hypothesis | defects and gaps across code, tests and docs; at most 15 candidates |
| final-adversarial | phase end, on the diff and `README.md`; not the driver's model | 1. the other Claude model, fresh agent | one concrete input per area that breaks a claim; each with `file:line` or a command |
| second-audit | phase end, Full tier only; the driver's own model, fresh context | 1. the driver's model, fresh agent | only what the earlier passes left or introduced |
| utility | suites, mutation runs, searches | Sonnet 5.5 agent | n/a |

Caps: two adversarial rounds; a second round only if the first produced a reproduced defect. Three confirmation rounds.

## Driver

| Work | Default driver |
|---|---|
| Phase 0, Phase 2 (MCP), the injection controls in Phase 3 | Fable 5.2 |
| Everything else | Opus 5.5 |

The owner picks the model when a session starts. The session records `Driver: <id>` in the phase file and never switches it.

No local model holds a reviewer seat.
