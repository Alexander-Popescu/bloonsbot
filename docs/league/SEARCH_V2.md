# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

Code: `tools/ladder_lib/search.py` (one file). Commands: `tools/ladder.py search | search-one | search-show`.

## State (updated as work lands; branch `search-fix`, worktree `wt/search-fix`)

Done (2026-11-14):
- v1, v2, their helpers and the drills moved to `archive/search_v2/` (git mv); `spots`, `frontier-one`,
  `search-covers`, `search-table`, `loadouts`, `drill-defence` are no longer commands.
- The new search is written and runs: one seat in 45 to 170 s, no hang, no Python-engine ticks; the pro's line
  replayed in it gives the record's own W to the dollar (DUDOBHC/1: 9277 = P), and the search's own value equals
  `judge_whole`'s W on the best line.
- Output is one plan per map side in the format of `bloonsim/decision_core/plan.py` (branch `plan-bot`), written to
  `bloonsim/decision_core/plans/<map>.json`.

- Three seats run (40 to 112 s each): the plan is above the bot's ladder game on all three at T(3).

Next:
1. All 45 map sides once (`search --version nh-wiz --round 1 --procs 6`): running, 14 of 45 done after about
   15 min, so about 35 min more.
2. Merge main (the plan bot), write the plans over its stand-in files, play the 87 ladder games with them (the
   number to beat: 70 of 87 pass with the stand-ins), smoke, merge into main, report.

## The choice, and why (ten lines)

1. Method: a beam search over purchases in game time, every node a complete playable line, valued by simulating
   it to the end of the window and scoring it with the ladder's own formula (`table._fw`, `LadderParams`); the
   final lines are judged by `table.judge_whole` itself.
2. A node's value is exact for the line "these moves, then nothing more", so ordering is by the verdict, the best
   line found is always real, and no bound is needed to prune.
3. Saving is a move: a purchase that is not affordable now is tried at the first grid tick it is (one walk forward
   per node), so "wait for the farm" competes by its true value instead of dying in the beam.
4. A purchase is offered to a node once (now, or at the first tick the cash allows): idle cash earns nothing, so
   later is never better; sells and eco sends, whose timing matters, are offered at every grid tick.
5. Duplicates merge on the engine's state hash; the beam keeps every board's best line (tower types and tiers)
   before any board's second, so one board's timing variants cannot fill it.
6. Seeds (each seat's pro where playable with the loadout, the bot's ladder game) are lines in the same space:
   their prefixes enter every layer, so the result is never below a seed and deviations from them are searched.
7. One plan per map side: a line is a list of steps keyed by (round, ticks into the round, tower type, spot),
   played on every recorded seat of that side at once; its value is the mean verdict value over those seats.
8. The search plays one round past the plan (to T(K+3)); a line's value is the mean of its W at every verdict
   tick of the window (T(3) .. T(K+3)); the plan is the line's rounds 1..K+1. So the plan's last round is not the
   search's last: it cannot win at T(K+2) by selling the defence, nor at T(K+3) by giving up T(K+2).
9. Time is bounded by construction: layers x beam width x moves per node simulations; no wall cap. Status:
   `exhausted` only if the beam never cut; else `gap` = a true upper bound minus the best (the bound is loose).
10. Rejected: fixing v2 (3,800 lines; depth-first under a time cap with a bound twice the reachable value explores
    one path; its sleeping sets and frontier carry are where the unsound pruning sat).

## Causes of the old search's defects

1. Little added, cap always hit, useless bound: depth-first branch-and-bound needs a tight bound; v2's root bound
   counted powers the bot does not have and two farm terms (about twice any reachable value), so nothing was cut and
   the 720 s were spent near one path. The lines that passed came from the seed neighbourhoods.
2. Monotonicity violations: v2 pruned on "more defence is never worse" and "earlier is never worse" as proofs. The
   new search proves nothing with them; "a purchase is offered once" only saves work, and every kept line's value
   is simulated.
3. Hang with Apprentice + Farm + Chipper: not in the simulator (the same seats run here with no Python-engine tick
   and no stall); it sat in v2's own stages after the fixture line (the bot's game replayed in process with that
   loadout, then the frontier and finals with no output). Not traced further: that code is archived.
4. "Dead in the next round" wrong, churn at the window's end: the value was read at T with a continuation that did
   not defend. Here the next round is searched like the others (item 8).
5. Best chosen by lives first: `_best_line`. Here there is one value, W.
6. Found on the way: with powers in the move set the search spends all three Red Hot Spikes in round 1 (they hold
   rounds 1 to 3 alone), because the verdict puts no price on a power use. Powers are out of the plan's moves
   (`PLAN_POWERS = ()`); they stay with the live reactions.

## Output

`bloonsim/decision_core/plans/<map>.json`: `{"map", "left": [step...], "right": [step...]}`; a step has `kind` (buy /
upgrade / sell / target / eco), `tower`, `spot`, `path`, `tier`, `what`, `income`, `round`, `tick` (on the first
seat's clock) and `offset` (ticks into the round, the search's own clock). Results per map side (the plan against
the pro and the bot's ladder game on every seat, the seeds, counts, time): `game_data/league/ladder/<version>/own/
r<K>/search/<map>_<side>.json`; `search-show --version V --round K` prints the table of all, with `--map` one side.

## Result, round 1, all seats

(filled in after the run.)
