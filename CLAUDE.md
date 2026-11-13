# Rules of work (read by every agent)

The plan is `docs/PLAN_2026-11-12_LEAGUE.md` (the league: every change is judged by simulated games against pro
replays; the work list is its §5.5); goals and doctrine are `docs/PLAN.md` §2. `docs/README.md` is the map of the
repo. This file is the operating rules; it is short on purpose.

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

Two kinds of agent, by model:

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
  blocks a change the league promotes is removed with the change.
- Agents run no games and judge no change. A code change is handed to the league (`tools/league.py submit`) as a
  challenger; it is accepted when the league promotes it. The league runs in the background on the free cores and
  is the only thing that plays games.
- Bugs are corrected as they come up. Hand nothing back with a known defect open inside the brief; list every
  defect, doubt and never-run path you know of. The coordinator keeps them in `docs/league/OPEN_ISSUES.md`; an issue
  closes only when the fix has run and its output was read, and no step is called done or built on while an issue
  blocking it is open.
- Report in the final message: files changed, the smoke check's result, anything skipped and why.
- The identical-decision-records gate (`tools/prune_gate.py`) applies only to a pure file move.

## Project rules

- Unused features are archived under `archive/<feature>/` with their tests, never deleted; only duplicates of a
  surviving concept are deleted.
- Input to the game only through the dylib ring; no manual-aim towers live; every real match needs the owner's go.
- A proxy term in a value is a rule in disguise; price real effects (forward economy, lives, his forced spend).
  Where no trustworthy price exists, a rule is allowed only as a named parameter the league can tune or switch off.
- League opponents and reference numbers come only from the pro replays (winners' seats weighted). No invented,
  scripted or tuned opponent, and no bot-against-bot game, counts toward a verdict.
- No new decision architecture: every change is a challenger to the champion on the table stack.
- Every live match is entered in `docs/RESULTS.md`; its positions are kept for reproducing a loss.
- A behaviour found missing is added to the plan's §5.5 list, never parked.
