# Tower verification brief (round 2) — read fully before starting

You check ONE tower type of bloonsim against a real-game trace. bloonsim is a deterministic Python simulator
(C++ hot loops on by default, opt-in full C++ engine) of Bloons TD Battles 1 (Steam macOS 6.24); the goal is to be
identical to the real game. Static reading of the game binary
(`/Users/alex/Documents/Programming Projects/bloonsBot/game_data/bin/BTDB-Steam`) is authorised to explain
differences; never launch, attach to, or patch the game.

## Your worktree
`/Users/alex/Documents/Programming Projects/bloonsBot/wt/<NAME>` (branch `<NAME>`, from main 7e92ccc). Absolute
paths only. Work only there.

## Command rules (strict; the user denies anything that prompts)
Only two Bash forms are allowed, exactly:
1. `python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" "/Users/alex/Documents/Programming Projects/bloonsBot/wt/<NAME>" <script.py | -m ...>`
2. `git -C "/Users/alex/Documents/Programming Projects/bloonsBot/wt/<NAME>" status|diff|log|add|commit|show|merge ...`

No pipes, &&, ;, redirects, cd, heredocs, python -c, grep, ls in Bash; anything else (objdump, searches) via
`subprocess` in scripts you Write into `wt/<NAME>/scratch/` (git-ignored). Use Read/Write/Edit for files. Never put a
`.claude` path in a command. Never push/fetch, never pip install, never access outside the project folder.
Keep your context small: summarise in scripts, never print huge outputs.

## The trace (read-only)
`/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`
Sandbox, map wattle_resorts, local slot 1 = right field (world origin (256,0); use the diff's `--coords auto`
conversion in `bloonsim/trace/`), 36005 ticks, format v2 (setup records). Per tick: every tower (id, type, x, y,
tiers ul0/ul1, target mode, RNG, weapons slot/state/timer/target/shots), every projectile/task (id, x, y, previous
px/py, pierce, hits, owner tower id, target id, is_projectile, dead), every bloon (id, type, x, y, path distance,
health, statuses, flags), player and round state. Reader: `bloonsim/trace/reader.py` (`Trace.open(p).frames(slot)`),
view: `bloonsim/trace/view.py` (`canonical`, `Names.of_trace`). Aircraft (Ace planes, Heli, carrier planes) are not in
the tower list — only their tasks/projectiles (owner id = the aircraft's id).

SANDBOX WARNING (from the user): Sandbox-only buttons may have been used — "clear all bloons" (bloons vanish without
pop/leak), "clear all monkeys" (towers vanish without a sell), possibly round starts. These create seemingly
impossible situations: do not "fix" the engine to explain them; exclude those ticks from your comparison and note them.

## Scope: tower-local behaviour only, in isolation
Bloon hits/pops can differ until other fixes land, so do NOT chase downstream bloon state. For your tower only, per
shot / per tick: build a sim scenario with that tower (same position, tiers, purchase order, target mode, RNG synced
from the trace, weapon phase/timer) and the trace's bloons copied in (scenario helpers `bloonsim/match/scenario.py`),
step, and compare:
- weapon state/cooldown/timer sequence and fire ticks, incl. right after each upgrade and ability use;
- target choice given identical bloons (and target-mode changes if any);
- every projectile/task it creates: count, spawn point, direction/velocity, speed, path over its first ticks,
  radius, initial pierce, damage/type, lifetime and cut-off, sub-tasks (AoE, chains, statuses, spawned sub-towers,
  aircraft and their shots), and tower-specific mechanics (auras/buffs/discounts, income/bananas, RNG use);
- upgrade effects at every tier change, both paths to tier 4, and each ability.
Proven templates from round 1 (read only, adapt): `wt/tv-boomer/scratch/compare.py`, `wt/tv-super/scratch/sm_harness.py`,
`wt/tv-bomb/scratch/table.py`.

Fixes must be explained by the binary or clear game logic (cite addresses) — never fit constants to the trace.
Prefer tower-specific fixes (data/upgrade/task handling). If the cause is generic engine code shared by all towers,
fix it minimally and mark it **SHARED** in a SendMessage to the hub agent (`to: "abec43796042d8683"`) so it is
merged once. If a fix touches code the C++ accelerates (bloon movement, grid, targeting scan, collision; full engine
`bloonsim/cpp/full`), port it or route the case to Python; never let C++ silently diverge.

## Merging (important)
The hub branch `verify2` collects all generic fixes. Before EVERY commit you make, run
`git -C "/Users/alex/Documents/Programming Projects/bloonsBot/wt/<NAME>" merge verify2` and resolve conflicts
keeping both sides' intent. The hub merges your branch into verify2.

## Done
Add regression tests pinning each fix (tests/verify/test_<tower>_trace2.py; skip if the trace file is absent).
Run `tests/verify`, `tests/trace_real` and your new tests (the full fast suite is being fixed by another agent; don't
spend time on unrelated failures). Commit on `<NAME>` (messages end with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Work fast — the user is waiting. Final report, plain and
short: table of each checked property (match / was wrong → fixed / still differs + why), SHARED fixes, Sandbox
ticks excluded, files changed.
