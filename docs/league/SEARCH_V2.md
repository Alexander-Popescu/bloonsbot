# The plan search (replaces search v1 / v2; their design is `archive/search_v2/SEARCH_V2_design.md`)

## State (updated as work lands; branch `search-fix`, worktree `wt/search-fix`)

Done (2026-11-14):
- Old search read; causes of its defects written below. v1, v2, their helpers and the drills moved to
  `archive/search_v2/` (git mv). The new core is designed (below).

Next, in order, with estimates:
1. `tools/ladder_lib/search.py`, the new search, about 400 lines (40 min).
2. Three seats (DUDOBHC/1, DUAATBU/0, DUEKWLF/1): it runs, never hangs, the best line is at least every seed (15 min).
3. All maps once: one plan per map and side from its recorded seats, the per-seat table (60 to 90 min of run).
4. Smoke, merge into main, report.

Not there yet: `bloonsim/decision_core/plan.py` (another agent's). Until it lands the plan is written in the obvious
format (below, "Output").

## The choice, and why (ten lines)

1. Method: a beam search over purchases in game time, every node a complete playable line, valued by simulating
   it to the verdict tick and scoring it with the ladder's own formula (`table._fw`, `LadderParams`); the final
   lines are judged by `table.judge_whole` itself.
2. A node's value is exact for the line "these moves, then nothing more", so ordering is by the verdict, the best
   line found is always real, and no bound is needed to prune.
3. Saving is a move: a purchase that is not affordable now is tried at the first grid tick it is (one walk forward
   per node), so "wait for the farm" competes by its true value instead of dying in the beam.
4. A purchase declined while only waiting is not offered again (idle cash earns nothing, so earlier is the same
   line or better); sells, sends and powers, whose timing matters, are offered at every grid tick.
5. Duplicates merge on the engine's state hash; the beam keeps the best lines per board (tower types and tiers)
   first, so one board's timing variants cannot fill it.
6. Seeds (the pro's line where playable with the loadout, the bot's ladder game) are lines in the same space:
   their prefixes enter every layer, so the result is never below a seed and deviations from them are searched.
7. One plan per map and side: a line is a list of steps keyed by (round, ticks into the round, tower type, spot),
   played on every recorded seat of that map side at once; its value is the mean verdict value over those seats.
8. Time is bounded by construction: layers x beam width x moves per node simulations; no wall cap.
9. Honest status: `exhausted` only if the beam never cut; else `gap` = a true upper bound (lives cannot rise; every
   dollar grows at most at the best eco / farm rate and is worth at most the best forward value) minus the best.
10. Rejected: fixing v2 (3,800 lines; depth-first under a time cap with a bound twice the reachable value explores
    one path; its sleeping sets and frontier carry are where the unsound pruning sat).

## Causes of the old search's defects

1. Little added, cap always hit, useless bound: depth-first branch-and-bound needs a tight bound; v2's root bound
   counted powers the bot does not have and two farm terms (about twice any reachable value), so nothing was cut and
   the 720 s were spent near one path. The lines that passed came from the seed neighbourhoods.
2. Chosen by lives first: `_best_line`; the new search has one value, the verdict's W.
3. (hang, monotonicity: filled in when confirmed by the run.)

## Output

(filled in with the code.)
