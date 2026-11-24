# Rules of work (read by every agent)

The plan is `docs/PLAN_2026-11-12_LEAGUE.md` (the round ladder: the bot is made perfect one round at a time from
round 1 against the ZOMG pro in the same seat, by search and drills; the league is only the last gate of each block
of rounds; the work list is its §5.5); goals and doctrine are `docs/PLAN.md` §2. `docs/README.md` is the map of the
repo. This file is the operating rules; it is short on purpose.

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
  the live loop's replay mode starts; until that tool exists, `-m pytest -q tests/test_smoke.py -x`). Engine
  checks (`tests/conformance`, `tests/fast`) only when a file under `engine/`, `cpp/`, `fast/` or `match/` changed.
- No new tests outside those. The rest of `tests/` is frozen: not extended, not required to pass; a test that
  blocks a change the ladder accepts is removed with the change.
- An agent may run ladder rounds and searches (`tools/ladder.py`) on the round and seats its brief names, as the
  measurement of its own fix: one run at a time, at most 6 processes. A change is accepted for a round when the
  round's exit numbers hold (plan §5.A) and earlier rounds did not move. The league is run only by the
  coordinator, as the gate after a block of rounds, on a version with a clean scan.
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
- A proxy term in a value is a rule in disguise; price real effects (forward economy, lives, his forced spend).
  Where no trustworthy price exists, a rule is allowed only as a named parameter the ladder or the league can tune
  or switch off.
- Opponents and reference numbers come only from ZOMG-arena pro replays. On the ladder the bot, playing whatever
  loadout it chooses, is compared with the pro who sat in the same seat receiving the same sends; the bar for a
  round is a better winning position than every recording, unless the recording shows a longer play (a later
  defence or rush) that explains the difference. Drills (recorded rushes moved onto the bot's position, and sends
  the opponent can pay for) train and score the bot; a league gate verdict uses pro seats only. No
  bot-against-bot game counts anywhere.
- Moves and behaviours may be stored (the owner, 2026-11-13) on two conditions: (1) the bot always plays
  optimally: a stored move is one the per-round search or drills found best for that situation, and it is used
  only where it still is; (2) the bot can react to anything in real time: there is never a situation where it has
  no recourse, so the live decision always reads the real position, generates and forks its own options beside
  any stored one, and takes the better. What cannot be stored (the unseen) is covered by the evaluation, option
  generation and search the round's work fits. Stored material is tested on matches held out of it.
- The simulator must replay the ZOMG records with no gameplay-affecting difference (randomness and floating-point
  differences are tolerated). Any such difference is a bug fixed at once, never a reason to exclude a match or
  accept a percentage; a round block is opened only when none remains in it.
- No new decision architecture: every change is a challenger to the champion on the table stack.
- Every live match is entered in `docs/RESULTS.md`; its positions are kept for reproducing a loss.
- A behaviour found missing is added to the plan's §5.5 list, never parked.
