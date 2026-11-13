# Open issues: nothing moves on while one of these is open for the step it blocks

Owner's rule, 2026-11-12: bugs are corrected as they come up; work does not move to the next step unless
everything is in its expected state of correctness. This file is the single list. An issue is closed only when the
fix has actually run and its result was read; "built, never run" is open. Each line: what, where found, what it
blocks, state.

States: **open** / **fixing** (who) / **closed** (how it was shown) / **accepted** (a known limit, with the reason
and where it is measured).

## Blocking the first league verdict (M0)

| # | issue | found | state |
|---|---|---|---|
| 1 | An open-loop pro seat dies to sends its real opponent never made; a win against it means nothing. | first league game, DUDOWXK/0#0 | fixing: reacting seat (R-A), scoring and confirm game (R-C, built), validity run (R-B, not started) |
| 2 | `game.py` parses fixture ids with `rpartition("#")`; wrong for survival ids `<seat>~s`. | R-C hand-back | fixing: sent to the R-A builder |
| 3 | R-C code never run: `verdict.paired`, `survival_gate`, `baseline_choice`; the runner's challenger, baseline and champion-extension steps; confirm jobs; `_drop_unpinned`; `pin` / `ensure_pinned`; the new `submit`; scoring of `league-game/2` rows; report sections 2 (reacting / survival), 12, 13. | R-C hand-back | open: an end-to-end run after R-A and R-C are merged must exercise every one of these and its output must be read |
| 4 | A version plays with its own copy of the league code; a branch cut before a league change cannot play the new fixtures (`eco-a1`, `farm-spot` were cut before the league existed). | R-C hand-back | open: rule = the champion is `main`; a challenger merges current `main` before `submit`; `submit` refuses a commit that does not contain the league's current code; a league code change re-pins the champion and replays its rows |
| 5 | The stale queue entry `tables-v2-c80da55-44136fa3` and its rows under `game_data/league/` from build checks. | M0-C hand-back | open: dropped by `run` (code never run, see 3); confirm after the end-to-end run |
| 6 | Report paths only ever seen in their "missing" form: promotions, Elo against champion 0, throughput header, `p_kill` table. | M0-D hand-back | open: read them after real rows exist |
| 7 | Search core: exact replay not tested (one game played once). | M0-B hand-back | open: play one search game twice, compare digests |
| 8 | `PYTHONHASHSEED` is not pinned for game processes. | M0-B hand-back | open: pin it in the runner's subprocess environment and in `game.main` |
| 9 | Throughput "games per hour" is the batch wall of 4 games, not a steady rate. | M0-C hand-back | open: re-measure on a 16-game batch after the opponent changes (reacting seats cost extra forks) |
| 10 | The winners' reference: judgement calls made by the builder (which direction is "better" per line, withdrawals as counts, payback grouping). The dataset records no bank withdrawals at all. | M0-A and A-1 hand-backs | open: review each "better" direction before the scorecard gate is used (M1); the withdrawals line is dropped from the scorecard |
| 11 | Pool fidelity threshold 0.4 is a guess (216 records; 246 at 0.25; 121 at 0.6). | M0-A hand-back | accepted for M0; revisit with the validity table, which shows per-seat reproduction directly |

## Blocking the economy challenger (M3, list A)

| # | issue | found | state |
|---|---|---|---|
| 12 | The winners' economy table was built on the Default ruleset only; the bot's arena ruleset (Boosts Only) was left out. | A-1 hand-back | fixing: A-2 builder, part 1 |
| 13 | New economy rows flooded the background simulations (extra answers and about 10 probe rollouts per state). | A-1 hand-back | fixing: A-2 builder, part 1 |
| 14 | Sell-and-rebuy rests on an engine rule the docs mark as inferred. | economy design §8.2 | open: check one recorded pro sell-and-rebuy cycle in the engine against the record before the economy challenger is judged; before any live block in any case |
| 15 | A sold tower is removed a tick later, so a same-tick re-placement did not land; the cycle places 2 ticks after the sale. | A-1 hand-back | open: confirm against the same recorded cycle as 14 |
| 16 | The farm-spot fix has not been seen working (the smoke game's output does not show the spot). | A-3 hand-back | open: read the first farm's spot from a league game row of that branch, on three maps |

## From M0 core fixes (merged to main after one smoke game)

| # | issue | found | state |
|---|---|---|---|
| 17 | The six core fixes were shown only by one short game against the script (165 decisions, none held back). None was observed doing its job: acting while lives fall, the reserve, the affordability filter, spikes still placed when round 1 ends early, the live `not_enacted` path. | m0-core hand-back | open: read these from league game rows and decision logs (flags `rows_predate_last_action`, `p1.reserve`, refused-for-cash count 0, the spikes action present in every game); the live path can only be shown on a recorded-session replay or a live match |
| 18 | Later cancels inside the live transaction runner are not hooked to `not_enacted` (a newer decision exists by then). | m0-core hand-back | accepted for now: live only; listed for the live block (M5) |
| 19 | The M0 reserve floor ($1,000 from round 7) is above the winners' 75th percentile of cash held; it came from the strategy survey. | A-1 table | fixing: A-2 replaces it with the winners' cash floor; until then main carries the survey numbers |

## Known limits carried from the report (worked under plan §5.5, listed so they are not forgotten)

Send verification failing on 8-11 % of live sends (E7, unchecked); the loss-reading tool cannot read table-core
logs (E8, replay tool fixed, `match_reading.py` not); the corrupt late send-model cells (E6); the self-model in
forecasts (B1); the calibration key (E5).
