# Open issues

2026-11-25: every row that was not closed checked against the code of branch `rush-cost` (4ff5eeac). States:
**open** (the defect is in the code; file:line given) / **fixed-unverified** (a commit changed it; the run that
closes it named) / **cannot tell** (reading does not settle it; the one run that would) / **gone** (the code it is
about is archived or no longer exists). An issue is closed only when the fix has run and its output was read.

| state | rows |
|---|---|
| open | 47 (15 earlier rows, 5 new rows 161-165, 27 rows moved from cannot tell by the 2026-11-25 runs below) |
| fixed-unverified | 2 |
| cannot tell | 11 |
| gone | 66 |
| closed / accepted (kept as they were) | the rest, below |

Facts used throughout: the bot is `decision_core.player.PlanPlayer` (`bloonsim/decision_core/` holds `plan.py`,
`player.py`, `react.py` only; `league/bots.py:14` `KINDS = ("tables",)` names it); the table core is in
`archive/table_core/`, the search core in `archive/search_core/`, search v2 in `archive/search_v2/`, the probe
tools in `archive/tools_2026-11-14/`; the plan search is `tools/ladder_lib/search.py` (method D); ladder games play
the recorded pro seats only (`tools/ladder_lib/game.py:464`, `opp_kind == RECORDED`).

## Open: blocking the search finding good plans

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 161 | 2026-11-25: the live fork and the search's future disagree on the same board (snowy_castle DUEKAPK/0 t2178: 21 lives against 9); under diagnosis. | coordinator | search | play the t2178 board once in each path with the same clock and the same rush, print lives per round |
| 162 | 2026-11-25: the plan search does not produce a farm-first opening on snowy_castle and it is not known whether it valued one; under test. | coordinator | search | one search of snowy_castle round 1-2 with the log of every valued line; look for a line whose first step is the farm |
| 165 | 2026-11-25: the comparison game imposes the recording's round starts on the bot's state and forks (`tools/ladder_lib/clock.py:56-71`) while the plan search uses the engine's round rule: on snowy_castle DUEKAPK/0 round 2 is 990 ticks against about 1290, and the same board's hold fork loses 23-24 lives against 10-13; the round rule is under check (#63). | `clock.py:56-71` (`impose_round_start`); `game.py:265` `clocked(..., *record_clock(rec))`; `search.py:4` "on the simulator's round clock" | engine | settle which round start is the game's for DUEKAPK/0 round 2 (record against engine rule), then one clock for search and game |
| 63 | The simulator's round starts differ from the record's (fields clear at other ticks); the record clock is imposed in comparison games, not in the search (165). Base validity games impose it too (`validity.py:401`), so `sim_late_probe` does not measure field clears; its `round_started` events are the record's ticks. | `tools/ladder_lib/clock.py:56-71`; `search.py:4` | engine | as 165 |

## Open: blocking a trustworthy comparison

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 1 | An open-loop recorded pro seat dies to sends its real opponent never made; a kill of it is counted as a pass. | `tools/ladder_lib/game.py:464` plays `RECORDED` seats only; `tools/ladder_lib/table.py:428-431` passes a seat whose opponent's lives reached 0 (e5dc521c) | tooling | report kills against a recorded seat apart from the verdict's passes in `table.py` |
| 60, 83 | 40 ZOMG records with a Dartling Gun or a Mortar are left out of every simulated opponent use for the aim replay (A8); a match is not to be left out for a simulator shortfall. Room words part of 83 gone (`trace/dataset_tables.py:115-119`: no table is built with `PRO_ROOM_WORDS`); 60's `reference.py:422` 3-tower read gone (grep finds none). | `bloonsim/league/paths.py:75` `POOL_EXCLUDE_TOWERS = ("DartlingGun", "MortarTower")`, `paths.py:90` `_AS_OPPONENT = POOL_EXCLUDE_TOWERS` | engine | aim replay (`wt/aim-replay`), then `POOL_EXCLUDE_TOWERS_AS_OPPONENT = ()` and the pool rebuilt |
| 163 | 2026-11-25: games on disk are reused whatever commit made them (`tools/ladder_lib/game.py` skip), only searches check the commit. | `tools/ladder_lib/game.py:552` skips a fixture when `<fid>.ladder.json` exists, no commit compared | tooling | compare the stored game's `commit` (written at `game.py:290`) with the version's before skipping |
| 69 | Event 50 `OpponentSentCardBloonWave` is not turned into an input. Other parts (dataset rebuild, `tick_recv` never run on bot games) cannot tell. | `bloonsim/replay/format.py:94, 420` parse it; no reference in `bloonsim/replay/record.py` (grep) | data | count event 50 in the ZOMG records of `real_matches_v18`; map it to a send input if any |
| 100, 106, 114 | Heli Downdraft push is not modelled. Other items of these rows (bloon order after a Chipper release, round-start-tick order, record clears DUDOFVR r3 / DUEKAPK r2) cannot tell. | grep `downdraft` in `bloonsim/engine`, `bloonsim/cpp`: nothing | engine | a trace with a Heli Downdraft (needs the game: owner's go) |
| 117, 119, 124 | Sentry dart cut-off (4 darts) and the homing turn at exactly behind are unsettled engine knobs; the other listed items (bloon health on 3 traces, mine 163720, tier-4 bank after withdrawals, sabotage timing) cannot tell. | `bloonsim/unknowns.py:587-599` (sentry), `:602-609` `target_turn_at_behind` | engine | the live read of the game named at `unknowns.py:599` (owner's go) |
| 10 | The winners' reference: the "better" direction per line was set by the builder and not reviewed. | `bloonsim/league/reference.py:76` (direction table) | tooling | review each direction at `reference.py:76` before `verdict.scorecard_ok` is used |
| 54 | Takeover wealth has no bank balance. Its never-run paths cannot tell. | grep `bank|balance` in `bloonsim/league/takeover.py`: nothing | tooling | add the bank balance (`replay/ledger.py`) to takeover wealth |

## Open: simulator departures from the ZOMG records (runs of 2026-11-25, branch `sim-departures`, today's engine)

Runs: `tools/sim_late_probe.py --base` (35 pool records, 70 seats) then `--seats` on its file; `--match` on the 9
records of the snowy_castle, battle_sands and shapes ladder seats (DUDOKEW, DUEFRCU, DUEKAPK, DUEKUCB, DUAGFDM,
DUDODKT, DUDOBHC, DUDOLAO, DUEKCRA); `tools/league.py validity` (35 records, 105 games, 158 s);
`tools/ladder.py psource --banks --round 38`. Base games impose the record's round starts
(`league/validity.py:401` `impose_round_start`), so these runs do not show field-clear timing (63, 165).

| # | issue | example (the run's output line) | fixer | next step |
|---|---|---|---|---|
| 30, 39, 56, 59, 72, 73, 84, 91, 94, 95, 98 | Lives lost per round differ between the base replay and the record on 64 of 70 seats (`--seats`: abs 0 on DUDODGR/1, DUDOBVS/1, DUEKAPK/1, DUDOFVR/0, DUEKFRG/1, DUEFLUO/0 only); 47 of 70 seats differ in rounds 1-6; the first difference is in round 1 on 4 seats (DUEKFRG/0 `1:-2`, DUEKHAP/1, DUEKGRF/1, DUAFLPX/0); the largest in rounds 1-6 is DUDODGR/0 `5:+15`; base survive agreement 1.00 (rounds 1-10), 0.882 (11-15), 0.80 (16-20). A lives difference becomes an income difference when the other seat uses Salted Wounds (+10 income per life lost, for the rest of the game). | DUAGFDM (battle_sands): record seat 1 loses 4 lives at t5656 (round 5), sim 0 (`5:-4`); seat 0 used Salted Wounds at t5455, so seat 0's income is 320.6 in the record and 280.6 in the sim from round 5 to round 17. Seat 0's cash falls 40 behind at t5860 and 160 behind by t6860, and its farm upgrade is late (defence at round 6 end: record 2851, sim 1901). DUDODKT/1: Salted Wounds at t3962, sim seat 0 loses 2 more lives in round 4, sim income +20 from round 4 | engine | trace the first lives difference of one seat in round 1-2 (`--match DUEKFRG --events 0 1 2`, `--watch`) to its bloon and tower |
| 28, 28a, 57, 67, 70, 71, 75 | Reacting-seat agreement by band (`league.py validity`, 35 records): trusted bands 1-5 and 6-10 (survive 1.00 / 0.98, lives error 3.04 / 6.73); 11-15 not trusted (survive 0.882, the same as base; death 0.714 against base 0.875); 16-20 survive 0.80 (= base). Outside rounds 1-10 the reacting seats' failures match the base replay's failures. | `11-15  58  0.88/51  0.71/7  13.45 ... base 1.00 0.88` | engine (the base departures above) | rerun validity after the first lives fix |
| 37, 65, 66, 99, 102, 104, 107, 109, 111 | Bank withdrawals through T(40) (`psource --banks --round 38`): 165 matched withdrawals, 51 inside the bank rule's interval, 114 outside it within WITHDRAW_TOL 20 (most +15); 37 below the rule (the record withdraws less than the rule's balance: -21 to -5,765, every one a tier-4 bank, 21 of them DUDOKRY/0); 30 jumps with a bank standing that nothing explains. The first one is at t13568 (round 11 or later): none in rounds 1-6. | `DUDOKRY/0 | 56220 | 56101 | [20] [['BananaFarm', 2, 4]] | 14181 | 19946 .. 19946 | -5765 | 0.71` | engine (bank rule, with 117-124) | fix the tier-4 bank fill against those 37 rows |

## Open: housekeeping (not removable under the command rules)

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 144 | Polluted result folders under `game_data/league/ladder`: `worktree-c8c2cd9-44136fa3`, `worktree-2a66714-*`. | `ls game_data/league/ladder` lists them | the owner (`rm`) | remove; not to be read as results |
| 126 | Left on disk by agents: `game_data/datasets/real_matches_v19`, `wt/sim2_ctl`, `wt/sim2_crash`, `wt/core-next-smoke`, scratch scripts in worktrees. Its other items are gone (decision code, search v2) or cannot tell (simulator, with 30). | `ls game_data/datasets`, `ls wt` list them | the owner (`rm`) | remove |
| 164 | 2026-11-25: two scratch result folders `archfix-b1`, `archfix-table` and many stale version folders under `game_data/league/ladder/` cannot be removed under the command rules: the owner's `rm`. | `ls game_data/league/ladder` (about 170 folders) | the owner (`rm`) | remove |

## Fixed-unverified

| # | issue | commit | run still needed | fixer |
|---|---|---|---|---|
| 121, 123 | Rebuild: positions on the base replay; builders skip the modified client; `lab/calibration_tables.json` archived (`archive/lab_calibration_tables/`). Open in the row: pool / `reference.json` / takeover on the new positions, `book_sim.json`, Play With Fire start cash. | be314bf7 and the 2026-11-14 merge (126); skip at `tools/build_positions.py:100`, `tools/build_timing_tables.py:107`, `league/pool.py:165`, `ladder_lib/precord.py:90` | `tools/build_positions.py` once, read the fidelity by band and the skipped list | data |

## Cannot tell by reading

| # | issue (short) | the run that settles it |
|---|---|---|
| 25 | 4/2 farm sales missing by -2,400 to -6,900 in the replay. `psource --banks` (2026-11-25) lists withdrawals only, not sales: not settled by it. | `tools/ladder.py psource --audit --round 38`, read on those sales |
| 62 | Cobra Wired Funds refill: inferred from one record; Python engine path not run. | `tools/diff_engines.py` on DUEFPWG |
| 68 | Send-timing open items (residual shape, seats DUEKHAP p1, DUEKWOO p1, DUEKWXS p0, DUDOKRY p1 base-only). | `tools/sim_late_probe.py --match` on those seats |
| 61 | The bot's own sends are not lagged; matters for live transfer. | a live match (owner's go) |
| 85 | The game moves an off-path power drop onto the path; the simulator refuses it. | a live read of the game (owner's go) |
| 3 | Survival gate (`bloonsim/league/verdict.py:158`) never run (it runs only after an SPRT pass); `repin` ran (71). | a league run to an SPRT pass |
| 6 | Promotions never seen. The `p_kill` table part is gone: no producer (grep `p_kill` in `decision_core`: nothing; `league/row.py:571` reads it from the table core's output). | a league run with a promotion |
| 53, 55 | Scorecard: `verdict.scorecard_ok` (`verdict.py:292`) not run with a challenger; `first_farm_tick` 753 for three versions; hand-matched thresholds `losses.py:65, 68`. | `tools/league.py scorecard` on a challenger's new rows |
| 143 | Scanner: no sell-and-rebuy class; seat table empty on ladder folders (`tools/scan.py:78` `seat_lines`). | `tools/scan.py --logs` on a current ladder folder |
| 154 | `--version worktree` and orphaned ladder games after a main commit (`ladder_lib/game.py:532-537`, `G.resolve_version`; 49cacfca names results by code). | `tools/ladder.py run --version worktree` after a docs-only commit: are the games found |

## Gone

- 12, 12a, 13, 24, 41, 48, 49: the table core's economy step (`archive/table_core/rules.py`); grep `e_farm_sold_this_round`, `farm_sale_rush_per_round` in `bloonsim`, `tools`: nothing.
- 42, 44, 58, 64, 74, 78, 79, 80: league versions of the table and search cores (`v-tables-v2-*`, `v-search-*`, challengers); `league/bots.py:14` plays `PlanPlayer` only.
- 45, 50, 51, 52, B11-B13, 46, 76, 77, 81, 86: table-core rules and lab (`archive/table_core/`); grep `life_price`, `dead_fork_is_death`, `eco_leak_gate`, `lethal_idle_ticks`, `REBASE_ON_SEND`, `_stamp_inflight`, `inflight_guard`: nothing.
- 87, 92, 97, 103, 105, 110, 113, 115, 118, 122, 125, 130, 131, 133, 134, 135, 137, 138, 157: the table core's decision code (opening, follow-line, his policy, scenarios, stage 3); grep `read_hold_pdeath`, `follow_line`, `line_his_policy`, `lines_scenarios_from_round`, `live_react_priced`, `fw_end_round`, `lives_sigma_by_round`: nothing; `his_policy.py` in `archive/table_core/`; `value_replay.py` in `archive/tools_2026-11-14/`.
- 93, 96, 101, 108, 112, 116, 120, 139, 140, 141, 142, 150, 151, 152, 153, 156: search v2, covers, drills (`archive/search_v2/`). 140's simulator part (DUDOFVR clears) is under 30.
- 82: the scanner's classes read table-core decision logs; `league/scan.py:180-187` now reads reaction rows.
- 88, 89: the 2026-11-13 rules and tool list; superseded by `CLAUDE.md`; `LIFE_PRICE_BY_ROUND` grep in `tools/ladder_lib`: nothing.
- 128, 147: power loadout; `league/game.py:62` `BOT_POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")` (no Salted Wounds, no Copy Eco).
- 155: `scan --around --lines`; `tools/scan.py` has no `--lines` (grep).

## Closed and accepted rows, as they were

| # | issue | found | state |
|---|---|---|---|
| 11 | Pool fidelity threshold 0.4 is a guess (216 records; 246 at 0.25; 121 at 0.6). | M0-A hand-back | accepted for M0; revisit with the validity table, which shows per-seat reproduction directly |
| 31 | The live executor cannot place under the three power buttons although pros do (two recorded farm spots on park right are there). | farm-spot hand-back | accepted for the league (the bot's spot choice skips the zones, shown on 8 map sides); listed for the live block: another input path would be needed to use those spots |
| 27 | closed: HUD zones built from the screen layout and 33 recorded sessions (`bloonsim/maps_ai/hud_zones.json`): all 73 refused placements fall inside a zone, none of 267 accepted ones; spot choice for farms and defence towers skips them. | farm-spot 9858ef88 | closed (remaining limit: widgets the bot never met, other window sizes) |

| # | State after the run |
|---|---|
| 2, 5, 7, 8, 29 | closed: survival ids parse; the stale entry is dropped and its rows shown "not counted"; the search core replays (three plays, one digest); game processes run `python3 -P -s` with `PYTHONHASHSEED=0` and `game.main` refuses a random hash seed (crash row seen). |
| 4 | closed: `submit` refuses other league code (seen), `run` marks versions with other league code stale (seen). |
| 9 | closed: fast 135-161 games/h on 8 cores (89.5 s a game against reacting seats), full 22-26 games/h. |
| 33 | closed: reproduced on the old code at 20 opponent lives (140 of 151 decisions chose a rush, 139 cancels, $7,470 unspent); after: 1 rush sent 22 of 22, 0 cancels, economy decisions enacted after it. No new rush while one is being sent or on his field; a kill never cancels a running rush; `farm_sale_rush_per_round = 1` (named parameter). |
| 34 | closed for the hold row: reproduced (39 of 859 decisions held for a stale hold row, up to 4,877 ticks old); after: 0 of 895, at most 289 ticks old. Not run with the league's counted-fork stepping: read `held_stale_hold` and `abandoned_generations` from the first league rows of the new baselines. |
| 38 | closed: no `random` import in `rules.py`; the spike draw comes from a hash of the seed; the conformance check passes. |
| 40 | closed: a save target is kept until bought or dropped once with the gate and figure written; the old code switched silently dozens of times (the second farm's save broken about 50 times by $42 eco sends), the new 12- and 16-round park games show no silent switch (bank bought at the first decision with $6,846). Never run: `drop(token)` restoring a target; the late-plan branch; the drop for "out of reach". |
| 36 | closed: the engine's cost of a withdrawal equals the bank plan's figure to the dollar for 3 rounds and within $44 for about 8 (three logged withdrawals forked into "withdrawn" and "kept"); no change. |
| 47 | closed headless (B11-B13 row: decisions queue alongside a spaced rush); live Runner unchanged. |
| 43 | closed: lives clamped at 0 in the row (m1-scorecard, merged). |
| 90 | 2026-11-13, **withdrawn**: the reading of the simulator's agreement with the records in 69 ("the base game is at its noise floor near 0.97 / 0.94 / 0.84") and 73 ("the base table is at its floor near 0.97 / 0.94 / 0.86 and no single cause is left that moves it") as a noise floor, and 73's decision to stop the simulator-ceiling work there. Those figures are a measurement, not a floor (plan §5.7 item 4): the audit (84) finds no record exact in any block and a first departure in round 1 or 2 in almost every record; each seat behind the missing share has a first departure to be classed (A) or (B). The ceiling work is the simulator audit (84, READINESS A). |

| # | issue | found | state |
|---|---|---|---|
| 127 | 2026-11-14, round 1 of the ladder, waves 1 and 2: the ladder's `--core` switch (c8c2cd93). | round-1 wave 1 | done, on main |
| 129 | `tools/scan.py --around --lines` (2a66714c). | round-1 wave 1 | done, on main |
| 132 | The forecast (R2, its reserve, the hold P(death) reading deadline) is off before the scenario round (d28e746c): 72 -> 77 seats. | round-1 wave 2 | done, on main |
| 136 | The line forks' continuation buys no defence when scenarios are off, so wait leaks 70+ lives by round 4 on farm-only boards. | round-1 wave 2 | accepted 2026-11-14 (`docs/REFACTOR_2026-11-14.md` Open 1): true of the forks of rounds 1-2, but not what failed the seats; ending those forks at round 3 lowered the count (5 of 16 against 8), the reaction inside them over-defends (69 of 87). Measured on the round-1 ladder (73 of 87) |
| 145 | Round-1 verdict seat counts over the two waves (of 87 ZOMG seats): 53, 58, 64, 70, 72, 77, 76. Main head 75d5590: 76, results in `game_data/league/ladder/worktree-75d5590-44136fa3`. | round-1 waves | a record, not an issue |
| 146 | The 11 seats that fail at 75d5590 (guesses of wave 2: loadout DUAATBU/1, DUDLYPA/1, DUEKUHP/0; economy behind while P traded lives DUDOVLS/0, DUEKHUC/0, DUDOBHC/1; behind on lives and forward wealth DUDOHXT/0, DUEKWLF/1, DUDOPGU/1, DUEKCRA/1, DUEKFRG/1) are not classified: no search with `own` and `pro_p` through T(3) has been run on them. | round-1 wave 2 | closed by 147 |
| 148 | The bot's game is not the same game twice at one commit: the search's own bot game (75d5590, same seat) ends round 2 on a different board from the ladder game on 7 of 7 seats looked at (DUDOVLS/0 and DUDOPGU/1 pass in the second game). The verdict's seat count moves with it. Likely wall-clock reading deadlines under load; not traced. | wave 3 | closed for the ladder 2026-11-14: 16 seats played twice at one commit under different load (`fin-r5` at 4 processes, `fin1` at 3 among 87) are identical (`ladder.py same`, 0 digest differences). The search's own bot game was not compared again |
| 149 | The farm is sold for a Heli long before the first leak (DUDOBHC/1 t2130: 449 ticks early; the same board on DUAATBU/1, DUEKWLF/1, DUDOPGU/1): `line:wait` is priced as never defending (136), and no row buys the same defence later. | wave 3 | closed 2026-11-14: the sale was forced by cash, not by wait's price: the bot spent 125-250 on eco sends (R5) before it; R5 deleted (2f0bf1c3), 68 -> 73 of 87 (`fin1`). The three unflagged seats still failing lack a popper under 1,170 in the loadout (the owner's, plan D1) |
| 158 | Carried: with the reaction inside a line fork (branch `fork-react`) N5 the reaction re-issues refused actions (DUEFLUO/1 t1884: 38 actions), N6 wait's fork may sell the farm, N8 the frozen hold's P(death) reads 1.0 where the line forks survive. | wave 3 | closed 2026-11-14: the branch `fork-react` is not used and nothing of it is in main |
| 159 | Carried: E2 sporadic `NativeRequired ... UpgradeTower of an unknown tower id in a tick with a placement on that field` on `sell\|place_chain` rows (DUDOFVR/0 t1830, DUEKHAP/1 t2094). | wave 3 | accepted 2026-11-14: those were ANSWER rows (a placement and an upgrade of the placed tower due in one tick), which the lab no longer forks (abe2c93d); as line options the upgrade goes out after the tower stands. Not seen since, not proven absent; a return shows as a fork error note in the ladder log |
| 160 | `tests/verify/test_banana_farm_trace2.py::test_farm_635_bank_path_matches_the_trace` fails: the sale of the 2/4 bank pays 12,260 in the simulator, 12,200 in the Sandbox trace. The real farm made pickups at ticks 21394, 21456, 21518, 21580 (cash +60 at 21583); the simulator makes none and holds 60 in the bank, which the sale pays (23). Which side is right is not settled (the trace carries no bank balance). | finish job 2026-11-14 | closed 2026-11-14 (finish2): no engine defect. The four records are bank deposits of 15 (Collectable tasks born dead), made by the simulator at the same ticks; the +60 at 21583 is the player's bank click (whole balance, no pickup), an input this pre-v5 trace cannot derive. The test's replay now submits `WithdrawBank` at 21583: 8 passed. |

| # | issue | found | state |
|---|---|---|---|
| 22 | Outside the league's counted-fork mode, two runs of the same headless game ended identically but ran different numbers of lab forks (39,574 against 40,003): the timed lab budget. | A-2 hand-back | accepted: `python -m bloonsim --p0 tables` is timed by design; league games count forks and replay exactly (shown twice) |
| 20, 21 | closed 2026-11-12: every economy path shown in a farm-loadout game with tick and reason (first farm, tier, bank, withdraw at the cap, withdraw to fund, save then buy, a better eco bloon than Red, reserve per round, rebuy after a sale); the rebuilt farm's tiers bind to the placed tower headless and live. Sell-and-rebuy never clears its margin naturally (the in-place tier returns 1.73-1.89 against 1.28-1.43): shown only when forced. Also fixed: bank pricing gave negative "interest given up". | eco-a1 417f47cc | closed |
| 35 | closed: the cause was pre-emptive defence (R3), eco sends and the reserve all spending or holding cash before the farm; with the economy step the first farm is the first purchase (only a failing hold and the free spikes come first): placed at tick 721 with $1,150 on swamp and park, the first decision with enough cash (winners' median 810). main merged into eco-a1 (00c9c8dd), probes still SHOWN. | eco-a1 | closed |
| 23 | closed 2026-11-12 (merged to main 7c72c8f1): both engines pay sell value + balance, identical state every tick through a bank sale; the isolated sales' drift is 0 (was minus the balance); proceeds reach the bot through `engine.towers.sale_proceeds`; conformance 1193 passed, fast 415 passed. Also fixed: a Temple's sacrificed towers were credited as sales on a replay (the +92,000 case, item 25). | probe-cycle | closed |
| 14 | closed in part: a plain farm's sell-and-rebuy is reproduced (cash drift over the cycle round 0 ±120 in 9 of 12 best-fidelity cycles, no direction), and the records favour "the rebuilt farm starts a fresh banana cycle" (12 exact matches with, 2 without, 18 nearer with, 5 nearer without). Not testable for rebuilt farms that become banks. | same | closed for plain farms; banks under 23 |
| 15 | closed: the 2-tick removal is engine behaviour; the records cannot show same-tick acceptance; superseded by 24. | same | closed |
| 16 | The farm-spot fix has not been seen working (the smoke game's output does not show the spot). | A-3 hand-back | closed by 26 |
| 26 | Farm spots: four defects found when the earlier fix was finally run (computed spots counted as pro spots, so the refused corner (20, 20) on `game` was still chosen first; corner tie with no anchor; farms scattered; no spot on a map with placeable cells). | `wt/farm-spot`, probe on 8 map sides | fixed and shown (e6a07b0d: refusals never return a spot, six farms cluster, first farm at tick 721 on park in a real game); closes 16 |

**2026-11-12, closed by `tools/probe_core.py` runs (merged to main):** 17 (each of the six fixes shown; three more
defects found and fixed: the opening spikes fired at tick 0 in every game ignoring the draw; the hold-back lasted
180 ticks, not 120; a farm move refused by the reserve left no trace), 18 (decisions are tracked by token: the live
Runner reports every transaction that ends unsent or partly sent, the headless queue reports dropped steps, the
core undoes exactly that decision's memory; one pending urgent transaction live so a P1 answer starts on the frame
the in-flight step ends), 19 (the reserve floor follows the winners' numbers in every record of four games).

| # | issue | found | state |
|---|---|---|---|
| 32, 32a | closed as far as it can be offline (merged to main): no send is clicked into a full queue (replay of 9 sessions: 858 clicked, 0 into a full queue, the 98 recorded full-queue clicks become waits of 16 ticks at the median); the real loop ran a recorded session for 26,000 ticks with the gate, the snapshot log and the ledger live and no error. | m0-verify 261fbe7d, 8ae0398a | accepted remainder, for the live block (M5): the verdict reaching an actuation row with verification on at real speed needs a real client or a replay option that re-issues recorded actions (not built) |

## Known limits carried from the report (worked under plan §5.5, listed so they are not forgotten)

Send verification failing on 8-11 % of live sends (E7, unchecked); the loss-reading tool cannot read table-core
logs (E8, replay tool fixed, `match_reading.py` not); the corrupt late send-model cells (E6); the self-model in
forecasts (B1); the calibration key (E5).
