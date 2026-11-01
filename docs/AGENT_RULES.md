# Rules for agents working on this repo (user instruction 2026-10-19)

Every subagent prompt links this file and repeats the compute rules below. The coordinator checks that a branch
followed them before merging. These rules exist because on 2026-10-19 three agents ran three 40-game evaluations
and a plan search at once, held the whole machine for a day, and produced numbers that did not change any
decision. The user's words: "there is no point when strategies havent been developed"; "make sure all future
subagents know and the docs prevent wasting time like this".

## 1. Compute budget: no evaluation runs unless the task is an evaluation

- **Default = unit tests only.** An engineering branch (a rule, a fix, a refactor) lands on its unit tests and
  the non-slow `tests/decision tests/conformance` run. It does not run match evaluations to "see the effect".
- **No per-fix 40-game runs.** Win counts against the best-response rusher (`br:killfinder`) or any other
  opponent are measured once per wave by the coordinator, after every branch of the wave is merged, under one
  pinned commit, not by each agent after each change. One rule change is not detectable in 40 games (the Wilson
  interval on 40 games is about +-15 points) and the bot's strategy is still being built, so a win count today
  does not say whether a change is right.
- **Hard caps for an agent that must run matches** (the prompt says so explicitly, with the number):
  - at most **one** run of at most **8 games**, 4 workers, to confirm the code path works end to end (a smoke
    run), results labelled with the commit;
  - a per-board or per-position check (`tools/bench_*.py boards`, a planted board, a replayed think) instead
    of a match whenever the question is "does the verdict change", which is almost always;
  - nothing that takes more than 10 minutes of wall clock at 4 workers without a note in the report that says
    why a smaller measurement could not answer the question.
- **Plan searches** (`python -m bloonsim.decision.planner search`) and the slow stored-lines gate are the
  planner owner's job, one map at a time, and only when the prompt asks for a re-search.
- **One job at a time per agent.** Never start a second match run or search while the first one is still
  going. If a run is started and the task changes, stop the run (TaskStop), do not let it finish "for the data".
- **Check the machine first.** Before any run above the smoke size: `ls` the other worktrees' result folders or
  ask the coordinator; if another agent is running matches, do not start yours.
- **Do not commit per-game JSON results** (`docs/decision/results/diag_br_*`): 30 MB landed in one merge.
  Commit the summary (`*_summary.md/json`) only.
- **Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §7.11):** at most **one 40-game paired run per week** on the whole machine, by the
  coordinator. Every other measurement is the D9 pro-position score (`tools/pro_positions.py score`, minutes) or
  a planted position. No attribution runs (a second 80-game run to split one effect from another); no re-runs
  to confirm a first batch; no `prolines evaluate` sweeps (the stored-lines gate is retired with ROADMAP B10).

## 2. What a report must contain instead of a win count

- The verdict change on a concrete position (before / after, with the plan, the cash, the forks used).
- The unit test that pins the behaviour.
- The latency cost of the change (forks and ticks per think; wall time p50 / p95 on the bench boards).
- What is left open and what measurement would settle it, so the coordinator can batch it into the wave's one
  evaluation.

## 3. Command and repo rules (unchanged, repeated here so one link covers everything)

- Single Bash calls only, of the forms `git -C "<path>" status|diff|log|add|commit|show|branch|worktree|merge|
  checkout|rev-parse`, `python3 -I "<repo>/tools/venv_run.py" "<checkout>" <script|-m module>`,
  `python3 -I <scratchpad>/x.py`, `ls|wc|head|file|strings|nm|otool`. Never `cd`, `&&`, `;`, pipes, redirects,
  heredocs, `rm/mv/cp/mkdir/sed/grep/find/cat/python -c`. Never a `.claude/` path in a command. Never push,
  upload or leave the repo. Scratch scripts go in the session scratchpad directory, not in the repo.
- Work in your own worktree under `wt/<branch>`; merge `main` when the coordinator says so; never edit
  `bloonsim/cpp/` unless the prompt says so; decision code reads only the `Observation`
  (`docs/decision/DESIGN.md`, rule B4a).
- Docs are local markdown files in this repo; no cloud docs, no artifacts.
- Commit messages: no attribution lines other than the one the coordinator gives; never the word "Monkey".

## 4. Why the yardstick is the best-response rusher and not self-play

The bot is never evaluated against its own scripted mirror (the user ruled that near-useless). The yardstick is
the best-response search (a rusher that uses the kill finder against the bot) and, later, real human recordings
(`docs/ROADMAP.md` B5, D5). That yardstick is run by the coordinator once per wave, with the sample size the
question needs (200 paired games for a 5-point difference), not by every agent after every edit.

**Changed 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §7.3; owner question 8 pending).** `br` is a smoke test and a once-per-wave regression
check, not the champion gate: it is the hand-built meta script plus the exact kill finder with the bot's cash
visible, its eco sits between the pro p25 and p50, and it shaped both champion 0 and the pro arm's eco keys. The
gate is (a) the **D9 pro-position score** (`tools/pro_positions.py score`, about 1000 positions): kill-robust
precision, vulnerability recall, placement and upgrade agreement with the recorded loadout; (b) the **round-14
and round-20 scorecard against `proline`** (survival; income within one send of the pro p50 of
`docs/decision/ECO_INCOME_TARGET_2026-11-01.md` §2); (c) from ROADMAP E10 on, **the live record**. A change
that does not move (a) or (b) is not evaluated against `br` at all.

A paired run's base arm names its behaviour inside the preset, `--bot search:default,behaviour=<c>` (plain
`search` for champion 0), never `--bot search@<c> --ablate behaviour=<x>`: the `@<c>` suffix overrides the
ablation's `behaviour=`, so both arms would play `<c>` (`eval.harness.variant_spec` refuses that form;
`docs/training/LEAGUE.md` departure 2).
