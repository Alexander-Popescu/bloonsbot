# Rules of work (read by every agent)

The plan is `docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`; goals and doctrine are `docs/PLAN.md` §2. `docs/README.md`
is the map of the repo. This file is the operating rules; it is short on purpose.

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
- Never push, fetch, pull, clone or touch remotes. Never leave the repository folder. Never open the game.
- If a command is refused, do not retry a variant; leave that step, say so in the report.

## Agents

- One agent per task, no sub-agents, no forking. Code and tests only; docs only when the task says so.
- Unit tests only: targeted `pytest -x -k`, under five minutes. No headless matches, no evaluations, no benchmarks:
  the coordinator runs one 8-worker burst per wave.
- Report in the final message: files changed, tests run with their result, anything skipped and why.
- Behaviour gate for pruning: `tools/replay_session.py` on the recorded live sessions must give identical decision
  records before and after; a move is wrong if it changes one.

## Project rules

- Unused features are archived under `archive/<feature>/` with their tests, never deleted; only duplicates of a
  surviving concept are deleted.
- Input to the game only through the dylib ring; no manual-aim towers live; every real match needs the owner's go.
- A proxy term in a value is a rule in disguise; price real effects (forward economy, lives, his forced spend).
