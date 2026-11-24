# Rules of work (read by every agent)

How the bot decides: it plays a stored plan per map (`bloonsim/decision_core/`, plans in its `plans/` folder) and
reacts live to what the opponent does; the plans are written by the plan search (`tools/ladder_lib/search.py`,
described at the top of `docs/league/SEARCH_V2.md`). `docs/README.md` is the map of the repo. Older plan documents
describe mechanisms that no longer exist; the code is the truth. This file is the operating rules.

## Guiding principle (the owner, 2026-11-14): fast, simple, one way

- Everything is done as fast as possible. Iteration time comes first: the smallest change, the smallest run that
  answers the question, then the next one.
- No redundancy: one way to do one type of thing. Before adding a path, value, table, switch or tool, use or
  replace the one that exists; two things that answer the same question are a defect, and the fix is to delete one.
- Simplify. Code is as short as it can be. Do not overengineer: no mechanism, option, stage or fallback that the
  task in front of you does not need.
- Test little: the smoke check and the few seats a change is about. No extra verification runs, no proofs.
- Reports are a few lines: what changed, the numbers, what is open.

## Commands: the session runs unattended in auto mode

A command outside the shapes below is blocked or, worse, prompts a user who is not there. Use only these.

- Files: the Read, Grep, Glob, Edit, Write tools, inside this repository (worktrees live under `wt/`). Never edit
  `.claude/`, `CLAUDE.md` or `pyproject.toml` permissions.
- Bash, one plain command per call, absolute paths quoted, no `&&`, `;`, `|`, `>`, `$VAR`, `$( )`, loops,
  heredocs, `python -c`, `find -exec`, `kill`, `ps`, `rm`, `mv`, `cp`, `curl`, `sudo`:
  - `ls <path>`, `wc -l <file>`, `head -N <file>`, `tail -N <file>`, `grep -n <pattern> <file>`, `du -sh <path>`
  - `git -C "<abs repo or worktree>" status|diff|log|show|add|commit|merge|branch|worktree|rev-parse|checkout|stash ...`
  - `git -C "<abs>" mv <from> <to>` and `git -C "<abs>" rm <path>` for moves and removals of tracked files
  - tests and scripts: `python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "<abs worktree root>" -m pytest -q <tests path> -x -k <expr>`
    or `... "<abs worktree root>" tools/<script>.py <args>`
- Never push, fetch, pull, clone or touch remotes. Never leave the repository folder. Never open the game: all
  work is offline until the owner says otherwise (a real match and the replay harvest both open the game and both
  need the owner's go).
- If a command is refused, do not retry a variant; leave that step, say so in the report.

## Agents

Two kinds of agent, by model, and no other (the owner, 2026-11-24): every agent runs on Fable or Opus. Never
Haiku, never Sonnet, for any task, including searches and file reads; an agent type that would run on another
model (Explore, a default subagent model) is not used, and every spawn names its model.

- **Fable: analysis, planning, orchestration.** The coordinator is Fable. Fable agents read the league report and
  the losses, decide what to change and why, write the briefs, read the diffs, and give verdicts. A Fable agent
  that owns a piece of work may start Opus agents for it; it never starts another Fable agent.
- **Opus: implementation, and long-context tasks with no analysis in them** (moving code, wiring, building a
  tool to a written brief, bulk reads that return facts). An Opus agent is given what to build and where, not a
  question to answer. It starts no agents and does not fork. If the brief turns out to need a design decision, it
  stops and says so.

For every agent:

- One agent per task, one worktree under `wt/` per code task. Code only; docs only when the task says so.
- The only check an agent runs is the smoke check: `tools/smoke.py` (imports, one short headless game to its end,
  the live loop's replay mode starts). Engine
  checks (`tests/conformance`, `tests/fast`) only when a file under `engine/`, `cpp/`, `fast/` or `match/` changed.
- No new tests outside those. The rest of `tests/` is frozen: not extended, not required to pass; a test that
  blocks a change the ladder accepts is removed with the change.
- An agent may run ladder rounds and searches (`tools/ladder.py`) on the round and seats its brief names, as the
  measurement of its own fix: one run at a time, at most 6 processes. The league is run only by the coordinator.
- Bugs are fixed at once: a fix is started in the same turn a bug is found, and every open issue names who is
  fixing it. Hand nothing back with a known defect open inside the brief; list every
  defect, doubt and never-run path you know of. The coordinator keeps them in `docs/league/OPEN_ISSUES.md`; an issue
  closes only when the fix has run and its output was read, and no step is called done or built on while an issue
  blocking it is open.
- Report in the final message: files changed, the smoke check's result, anything skipped and why.

## Project rules

- Unused features are archived under `archive/<feature>/` with their tests, never deleted; only duplicates of a
  surviving concept are deleted.
- Input to the game only through the dylib ring; no manual-aim towers live; every real match needs the owner's go.
- The plan search has no opponent: it never replays a recording or a recorded send. A board is ranked by
  surviving the strongest rush an opponent could afford, then by its economy (cash, tower sale values, eco income
  and farm output to the end round). Nothing is priced in dollars that is not money (no price of a life or of a
  power use). A plan never sells a tower and never plans a boost; nothing bought to survive a test rush is saved
  to the plan.
- The bot's fixed loadout and powers are constants (`league.game.BOT_TOWERS`, `BOT_POWERS`). Pro recordings
  (ZOMG-arena rooms only) are used as a comparison afterwards (the ladder), never inside the search. No
  bot-against-bot game counts anywhere.
- Live, the bot plays its plan and reacts to what is really on the track: there is never a situation where it has
  no recourse. It buys nothing against a rush that is not on the track. Against one that is, upgrades come before
  new towers, and the answer taken is the one that leaves the best position with the plan continuing, not the
  cheapest.
- The simulator must replay the ZOMG records with no gameplay-affecting difference (randomness and floating-point
  differences are tolerated). Any such difference is a bug fixed at once, never a reason to exclude a match.
- Comments and docs state what the code does and checkable facts. No verdicts, no past results as reasons, no
  strategy opinions: decisions are made by logic at the time.
- Every live match is entered in `docs/RESULTS.md`; its positions are kept for reproducing a loss.
