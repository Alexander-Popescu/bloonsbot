# Open issues

2026-11-25: every row that was not closed checked against the code of branch `rush-cost` (4ff5eeac). States:
**open** (the defect is in the code; file:line given) / **fixed-unverified** (a commit changed it; the run that
closes it named) / **cannot tell** (reading does not settle it; the one run that would) / **gone** (the code it is
about is archived or no longer exists). An issue is closed only when the fix has run and its output was read.

2026-11-25, second pass (branch `docs-sync` 41bf7904; the search at `order-search` 2f2af6a0): every open row checked
against the commits of `git log --oneline -60`; closed 1 (537b550a) and 163 (3dca98fc); 161 gone (34ebc0c8); rows
166-176 added.

2026-11-25, third pass (branch `housekeeping` from `rush-cost` fbe37023): every open row checked against the
commits since c18d6851; 162 fixed-unverified (93c08d1d); 166 rewritten on the scaled kill table (23a1ad16); 175
and 176 one row on the current search; 174's offline runs added; line references moved to fbe37023; rows 177-187
added.

2026-11-25, fourth pass (branch `shape-maps` at d072923f = `rush-cost` 81407503 merged): every open row checked
against the commits since 976d38d6 (`git log 976d38d6..HEAD --no-merges`); 187 closed (the reaction in rounds 4-8
examined: ee76aee4, e16fe8da, 026e55a7, 7e26c544, 3be38577 report their runs); 183 rewritten to the search's spot
choice too; 181, 166, 173, 174, 177, 186 line references and evidence moved to d072923f; rows 188-197 added.
Then: 69's event part closed (`tools/event_count.py`: event 50 in 0 of 109 records), the rest of 69 under Cannot
tell; 54 fixed-unverified (takeover wealth counts bank balances); 143's seat table closed (`scan.py --logs` run), its
sell-and-rebuy class under Cannot tell; 185 rewritten from `map_audit --detail` (a decision). Then the
coordinator's decisions: 185, 167, 10, 143 closed; 60/83 accepted; 165/63 kept as is (noted in the rows); 178
under Cannot tell (counter not identified).

2026-11-25, spot pass (branch `spot-facts` at d652748f): 194 closed (523e9866, 8fb528e1); 181 updated to the
measured spot order (0916af2d, bcc88076, b4ab9276, 208b182e); rows 198-203 added, 203 closed (d652748f).

| state | rows |
|---|---|
| open | 71 (165, 63 (kept as is: the record's starts stay imposed); 7 comparison rows; 3 housekeeping rows; 27 simulator-departure rows (with 179); 166-176 but 175 + 176 one row; 177, 180-184, 186, 188-193, 195-202) |
| fixed-unverified | 4 |
| cannot tell | 12 |
| gone | 67 |
| closed / accepted (kept as they were) | the rest, below |

Facts used throughout: the bot is `decision_core.player.PlanPlayer` (`bloonsim/decision_core/` holds `plan.py`,
`player.py`, `react.py` only; `league/bots.py:14` `KINDS = ("tables",)` names it); the table core is in
`archive/table_core/`, the search core in `archive/search_core/`, search v2 in `archive/search_v2/`, the probe
tools in `archive/tools_2026-11-14/`; the plan search is `tools/ladder_lib/search.py` (the build-order search, 34ebc0c8; `docs/league/SEARCH_V2.md`); ladder games play
the recorded pro seats only (`tools/ladder_lib/game.py:464`, `opp_kind == RECORDED`).

## Open: blocking the search finding good plans

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 165 | 2026-11-25: the comparison game imposes the recording's round starts on the bot's state and forks while the plan search uses the engine's round rule: on snowy_castle DUEKAPK/0 round 2 is 990 ticks against about 1290, and the same board's hold fork loses 23-24 lives against 10-13; the round rule is under check (#63). Since 8fd1194b the record's next start is in the state only from `SHOW_TICKS` (120) before it; it is still imposed. | `tools/ladder_lib/clock.py:56-79` (`impose_round_start`); `game.py:262` `clocked(..., *record_clock(rec))`; fbe37023 `search.py:3-5` (his field armed, the engine's round end) | engine | the coordinator's decision 2026-11-25: kept as is; the record's starts stay imposed in the comparison (evidence `docs/league/CLEAR_TICK_FIDELITY_2026-11-25.md`) |
| 63 | The simulator's round starts differ from the record's (fields clear at other ticks); the record clock is imposed in comparison games, not in the search (165). Base validity games impose it too (`validity.py:401`), so `sim_late_probe` does not measure field clears; its `round_started` events are the record's ticks. The recorded against simulated field clears (recorded starts imposed) are measured to round 20 by `tools/clear_facts.py` (dc622cdf, c259081f; `docs/league/CLEAR_TICK_FIDELITY_2026-11-25.md`). | `tools/ladder_lib/clock.py:56-79`; `league/validity.py:401` | engine | as 165: kept as is, the record's starts stay imposed in the comparison (`docs/league/CLEAR_TICK_FIDELITY_2026-11-25.md`) |
| 175, 176 | The search on its current control (enumerate then refine, 93c08d1d and later) has run only on snowy_castle left, round 1: the right side, round 2 and later, and 42 other maps are not searched with it. | `ladder/<version>/own/r<K>/search/` (the coordinator's count) | coordinator | `ladder.py search-one` on snowy_castle right, then `rounds` from round 2, then the other maps |
| 180 | The search's rush is chosen per plan among single sets only: each candidate is one bloon set of `react.rushes`' rows sent as many times as the budget pays; no mix of sets is a candidate. | fbe37023 `search.py:440-466` (`Game.rush`) | coordinator | decide whether a mix of sets is a candidate |
| 181 | The search's Apprentice / Chipper spot comes from one pass over the first `N_SPOTS` (5) free spots of the spot table, on the enumeration's best and on the final best; farm spots are not in the pass (the first free farm spot is always taken). The Apprentice and Chipper lists are ordered by `placement.measured_spots` (0916af2d): early `rank` + `rank_late` (bcc88076; late measure 444fffcc), recording-derived spots removed (8fb528e1), 12 coverage spots a type (b4ab9276). The farm list is the farm chain in chain order, clear of the measured top 3 Apprentice / top 2 Chipper spots (523e9866). The reaction offers the first 3 free measured spots (208b182e). (`docs/league/SEARCH_V2.md` §4, Spots.) | `search.py:70` (`N_SPOTS`), `:561-571` (`spots`, `free`), `:700-718` (`spot_pass`); `tools/ladder_lib/atoms.py:67-75` (`_by_strength`), `:160-191` (`_farm_chain`); `bloonsim/maps_ai/placement.py:793-813` (`measured_spots`) | coordinator | decide whether farm spots enter the pass |
| 184 | The bot sends no eco in rounds 1-3 on its current plans while the recorded pros eco from round 2. | `bloonsim/decision_core/plans/*.json`; `docs/league/OPENING_FACTS_2026-11-25.md` | coordinator | read the snowy_castle r1 search's valued plans with an E move against the best, game by game |
| 195 | With the snowy_castle hand plan the bot's income is 300-377 against the pros' 400-1,160 in rounds 10-14. | the coordinator's count | search (later rounds) | the search from round 2 on (175, 176) |
| 196 | In every seat where the pro is far ahead of the bot on economy at T(K+2), the pro has a Monkey Farmer, placed in round 1 or 2 with his first Banana Farm before any defence (offside left DUDLYPA/1: Farmer t726, farm t793; frozen_river right DUAATBU/0: Farmer t113, farm t1548; mountain_pass left DVVBELU/1: Farmer t374, farm t1502); the bot's loadout has none. | `bloonsim/league/game.py:60` `BOT_TOWERS = ("BananaFarm", "Bloonchipper", "MonkeyApprentice")`; `tools/plan_vs_pros.py --shape S1` pro lines (e46add4a runs) | owner question | the owner's answer on the loadout |
| 201 | temple and interchange have no plan file: the bot only reacts there (`react_cases` r12-r18 on temple left and interchange left ran with no plan). | `ls bloonsim/decision_core/plans` | search (other maps, held) | the search on another map once round 1 on snowy_castle is settled |
| 202 | The Chipper's first spot in the combined order (`rank` + `rank_late`) is a median 252 RBE leaked above its late best spot over the map sides. | `tools/spot_facts.py late-combined` (bcc88076) | coordinator (undecided) | decide the order's weighting of the late measure |
| 197 | The S1 hand shape (farm, farm 1/0, farm 2/0, second farm, eco RedGroup1 to 260; Apprentice by round 2 at the measured spot) on 19 maps other than snowy_castle passes 52 of 57 counted seats at K1, 42 of 57 at K2, 32 of 53 at K3 (the Apprentice at the spot table's first spot: 33 of 53 at K3); the eco step is reached by round 4's end in about 7 of 125 games; the bot buys the Apprentice at t410 and its first farm at t1490 or later. | `tools/plan_vs_pros.py --min-seats 3 --shape S1 --rounds 1,2,3` (e46add4a, measured; 047d62a0, first) | search (other maps; held until round 1 is right) | the search on another map once round 1 on snowy_castle is settled |

## Open: blocking a trustworthy comparison

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 100, 106, 114 | Heli Downdraft push is not modelled. Other items of these rows (bloon order after a Chipper release, round-start-tick order, record clears DUDOFVR r3 / DUEKAPK r2) cannot tell. | grep `downdraft` in `bloonsim/engine`, `bloonsim/cpp`: nothing | engine | a trace with a Heli Downdraft (needs the game: owner's go) |
| 117, 119, 124 | Sentry dart cut-off (4 darts) and the homing turn at exactly behind are unsettled engine knobs; the other listed items (bloon health on 3 traces, mine 163720, tier-4 bank after withdrawals, sabotage timing) cannot tell. | `bloonsim/unknowns.py:587-599` (sentry), `:602-609` `target_turn_at_behind` | engine | the live read of the game named at `unknowns.py:599` (owner's go) |
| 182 | The comparison-game measurement stops a round before the search's horizon: the search values a plan to round K+3's start (the end of K+2), the ladder games of `rounds` are played with `--round K`. | fbe37023 `search.py:497`, `:957-962` (`main_rounds`) | coordinator | one ladder horizon equal to the search's |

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
| 168 | Seven recorded seats die early in the simulation to sent bloons: DUDOHXT/1, DUEKWXS/0, DUDOPGU/1, DUEKFFT/1, DVVSOSF/0, DUDOLAO/1, DUDODGR/0; cause open. | coordinator's list | coordinator (an agent is on it) | the first lives difference of each against its record |
| 169 | DUDOKRY/1 dies in round 48 in the simulation. | coordinator's list | coordinator | its first lives or cash difference against the record |
| 170 | Engineer 4/0 sentry type: which sentry it makes is not decided from the data. | `bloonsim/unknowns.py:587-599` (the sentry darts) | coordinator | a game trace (owner's go) |
| 171 | The steered Heli's path between its sampled targets is not known. | no trace of it | coordinator | a game trace (owner's go) |
| 179 | Engine constants taken from the binary or the game data and never checked against a game: the Chipper's MOAB-class shred constants, the whirlwind / tempest blowback, the phoenix duration. | `bloonsim/unknowns.py:460-484` (shred, launched aircraft) | coordinator | a game trace of each (owner's go) |

## Open: paths never run or unverified

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 172 | The mirrored side of a mirrored map has run only on shapes and battle_sands. | fbe37023 `search.py:771-794` (`other_side`), `:981-996` (`plan-repair`) | coordinator | one ladder game on the mirrored side of another mirrored map |
| 173 | The reaction's "buy the economy item when nothing holds" branch has never been taken in a game. | `bloonsim/decision_core/react.py:562-569` (group 5 answer) | coordinator | find it in a ladder round's decision logs (`weighing` "answer taken: economy step") |
| 174 | The pending-action paths of the live player have never run against the game. Offline, `tools/live_paths.py` (346a3cfb, e8dd0040, 992290df) plays the late, lost, refused, shifted, stale, slow, failed, dropped, cashwait and permanent scenarios on a snowy_castle seat. | `player.py:48` (`RETRY_TICKS`), `:292` (the retry clock from the final result, 72116725), `:340-386` (`enact_results`; a live failed result kept pending, 4a0bc42c), `:388` (`not_enacted`), `:413` (`_landed`); `react.py:152-153` (`issued`) | coordinator | a live match (owner's go) |
| 186 | The live loop's `refuse_decisions` hold-back, guard tokens, Runner pacing, partial transactions and preemption have never run against the game. Offline, `tools/live_sim.py` (893d64e5, 8562d39b) runs the real loop against a fake game with input delay and faults; changed since: urgent answers cancel a plan transaction (ec5e3e9f), the Runner sends only sends together (9769c057), a panel guard stop is a dropped order (2d575cef). | `bloonsim/live/loop.py`, `bloonsim/live/transaction.py`; `player.py:229`, `:297` (urgent) | live-loop agent (in progress) | a live match (owner's go) |
| 190 | An economy step that `react.defend` returns (the group-5 answer when nothing holds) is a reaction answer and so is marked urgent live: it cancels a running plan transaction and starts next like a defence answer. | `react.py:564` (group 5); `player.py:586` (`self._answer`: the reaction's answer, urgent live), `:297` | live-loop agent (in progress) | the agent's hand-back |
| 191 | Under about 1 s of input lag, eco sends are reported not sent (`tools/live_sim.py` scenarios). | `tools/live_sim.py` (8562d39b: late280 and lost5 scenarios) | live-loop agent (in progress) | the agent's hand-back |
| 192 | The live side has never run on a map other than snowy_castle: `tools/live_sim.py` loads only the snowy_castle screen calibration and seat. | `tools/live_sim.py:439-440` (`calib_snowy_castle.json`, `map_name="snowy_castle"`), `:546` | live-loop agent (in progress) | `live_sim.py` on a second map with its calibration |

## Open: the reaction and the kill

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 166 | The kill fires on 39 of 330 control positions (about 12%) after the no-stream guard (`tools/kill_probe.py --scale`, wait False); the fires that remain are against boards that hold without our send. Recorded kills found at t1: 2 of 14. (Replaces the 2 of 16 farm-sale controls of c20df36a / e351f11f.) | 23a1ad16 (guard: 50 -> 39 fired); `react.py:639` (`funds`), `:781` the levels in `kill` | coordinator | read the 39 fired rows (`kill_probe --sum`, `--trace`) for what the kill's forks have that the record's board does not |
| 177 | The kill check's `wait=True` path (a later start) has not been rerun after 43ed3576 and 23a1ad16: both were measured with wait False. | 43ed3576, 23a1ad16 messages | coordinator | `kill_probe --scale --wait` once, read the fired rows |
| 183 | Lives above half cost nothing in the search's spot choice and in the reaction's answer choice. The reaction's continuation comparison of holders counts lives only through `plan.past`, 0 while the loss is within `plan.spare`, so the later terms (back on the plan, steps, cash) decide (a new Apprentice taken over a Chipper for $142 more cash and 11 more lives lost); `plan.score` ranks the economy alone at or above `HALF_LIVES`, and the search ranks a board by it. | `react.py:573-597` (`pick`, the holders' end tuple); `bloonsim/decision_core/plan.py:70` (`score`), `:39` (`HALF_LIVES`) | owner question | the owner's answer on a lives term above half |
| 188 | A kill is paid from cash only, and its call-off. | `react.py:724-781` (`kill`, the `funds` levels from our cash only up) | reaction agent (in progress) | the agent's hand-back |
| 189 | A think buys one answer: purchases that hold only together (chained) are not bought in one think. | `react.py:573` (`pick`: one answer); `react.py:449` ("An answer is bought at the think that finds it") | reaction agent (in progress) | the agent's hand-back |
| 193 | The reaction's verdict flips under ±5-tick shifts of the sends' landing on 6% of the thinks in rounds 5-8. | `tools/fork_noise.py` (87e40aaa: base fork re-run with landings moved -10..+10 ticks, start ±6) | coordinator (undecided) | decide how a think treats a verdict that flips under the shift |
| 198 | The reaction's fork is `HOLD_TICKS` (1,200) long: sent MOABs still far from the exit are not seen to leak until no purchase saves the board (snowy_castle left r18, 2 x MOABSpaced1, early spot order: death). | `react.py` `HOLD_TICKS`; `tools/react_cases.py --rows` (ef64f952: the think rows, the chained purchase and hand forks `RUSH_TICKS` long) | reaction agent | the agent's hand-back |
| 199 | When every fork dies, answers rank by survival ticks only and most thinks buy nothing: snowy_castle r18; temple left r16 camo $3,000 (2 x RainbowGroup1 camo), combined order: from t21660 every fork loses 99, Apprentice 1/2 then 1/3 at 180,92 bought, then nothing, death (old order: 0 lost from another board). | `react.py` `defend` step (5) (`score` of a dead fork); `tools/react_cases.py` temple left r12-r18 | reaction agent | the agent's hand-back |
| 200 | A kill started as guaranteed and called off with both farms sold: DUEKUCB/1 (`sf-combined` r13) t15528 "GUARANTEED KILL" 38 x ZebraGroup1 regrow, both farms sold (+$9,920), 35 sent t15582-t16500 (about $13.9k); his seat dead at t16495 (game end: his lives -303); t16518 "the kill is called off: we would be dead before he is" with 142 lives and our side holding, then the 20,20 farm and two tiers rebought. Old order, same seat: "no kill: he is not dead before we are". | `tools/plan_log.py ladder/sf-combined/own/r13/DUEKUCB_1_s.jsonl.gz --brief`; `_proc/DUEKUCB_1_s.log` (`opp_dead_tick` 16495) | reaction agent (kills from cash only, in progress) | the agent's hand-back |

## Open: housekeeping (not removable under the command rules)

| # | issue | evidence | fixer | next step |
|---|---|---|---|---|
| 144 | Polluted result folders under `game_data/league/ladder`: `worktree-c8c2cd9-44136fa3`, `worktree-2a66714-*`. | `ls game_data/league/ladder` lists them | the owner (`rm`) | remove; not to be read as results |
| 126 | Left on disk by agents: `game_data/datasets/real_matches_v19`, `wt/sim2_ctl`, `wt/sim2_crash`, `wt/core-next-smoke`, scratch scripts in worktrees. Its other items are gone (decision code, search v2) or cannot tell (simulator, with 30). | `ls game_data/datasets`, `ls wt` list them | the owner (`rm`) | remove |
| 164 | 2026-11-25: two scratch result folders `archfix-b1`, `archfix-table` and many stale version folders under `game_data/league/ladder/` cannot be removed under the command rules: the owner's `rm`. | `ls game_data/league/ladder` (about 170 folders) | the owner (`rm`) | remove |

## Fixed-unverified

| # | issue | commit | run still needed | fixer |
|---|---|---|---|---|
| 162 | The plan search did not produce a farm-first opening on snowy_castle and it was not known whether it valued one. Since 93c08d1d the enumeration values every economy of `N_MOVES` F/T/E moves after the fixed items, those starting with F among them, each with every defence opening (fbe37023 `search.py:587-620`). | 93c08d1d | read the snowy_castle left r1 result's printed values: the farm-first plans' values and rank against the best | coordinator |
| 54 | Takeover wealth had no bank balance. Now `wealth_of` adds a summary's `bank`: the pro's from his v6 row's bank ledger balances (`trace/positions.py:357` `bank.me`), the bot's from `engine.towers.bank_balance` of every tower (`bloonsim/league/takeover.py` `seat_summary`, `state_summary`). Rows stored before have no `bank` (0). Its other never-run paths cannot tell. | this row's commit | a takeover stage on positions where a seat holds a bank tier, `ok` and `wealth` read against the same positions before | tooling |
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
| 53, 55 | Scorecard: `verdict.scorecard_ok` (`verdict.py:288`; since 10's closure it passes and gates no line) not run with a challenger; `first_farm_tick` 753 for three versions; hand-matched thresholds `losses.py:65, 68`. | `tools/league.py scorecard` on a challenger's new rows |
| 69 | The rest of 69 (its event-50 part closed below): the dataset rebuild; `tick_recv` never run on bot games. | `tools/sim_late_probe.py --recv-stats` on a bot game's record |
| 178 | The simulated bank balance counts a payment twice; no effect on play (a counter only). Counter not identified (`tools/sim_late_probe.py --cash` (6abbe242) prints the seat's bank balances; which counter pays twice is not named). | the coordinator names the counter, then that tool on the seat |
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
- 161: the search's futures it compared with the live fork are deleted (34ebc0c8: `Game.futures`, `playout` gone);
  the search's value games run `react.run`, the live fork's code. The clock part is 165.

## Closed and accepted rows, as they were

| # | issue | found | state |
|---|---|---|---|
| 10 | The winners' reference: the "better" direction per line was set by the builder and not reviewed. | 2026-11-25 | closed 2026-11-25 (decision (b)): the direction table `reference.BETTER` and the reference file's `better` key are removed; `scorecard.card` reports raw lines (the distance outside the p25-p75 band on either side, no `better` / `gated` fields); `verdict.scorecard_ok` passes and gates no line (`SCORE_MIN_GAMES`, `SCORE_SLACK` removed); the report's scorecard tables drop the better / gated columns. Smoke passed |
| 167 | The simulated bank balance of a replayed seat was not corrected by the record-cash sync: (o) set the seat's cash before each recorded purchase (271c6942), not what its banks hold. | 2026-11-25 | closed 2026-11-25 (decision (a)): at each record-cash sync every standing bank holds the record's balance of that bank (`replay.ledger.Ledger.bank_balance`, the interval's midpoint; `bloonsim/players/pro.py` `_set_banks`, counters `bank_set`, `bank_set_abs`). `tools/sim_late_probe.py --match DUEKHAP --cash 1` before / after: t13617 sync +1675 then t13752 bank withdrawn 1855 / 210, t14443 sync -1855 / -210; t17408 sync +3050, t17463 withdrawn 3417 / 45, t17814 sync -3417 / -45; totals: raises 4965.0 / 4902.0, cuts -5336.0 / -352.0. One seat run; the base replays' validity numbers were not rerun |
| 185 | space_station's right side: two left farm spots at the field's edge, mirrored to (20.4,185.9) and (220.4,185.9) (refused by `placement.legal` and the engine), were moved 80.0 and 70.0 px by `nearest_legal`'s 2-px grid, while the right's own spots (20,188) / (220,188) are placed; the routes and masks agree under rot180 (route_max 4.78 px, legal agreement 0.9985 / 0.9952); the farm counts 8 / 6 come from each side's farm chain seeds. | 2026-11-25 | closed 2026-11-25 (decision (b)): `nearest_legal` tries the point clamped into the field's bounds for the footprint and a 0.5-px grid around it out to 4 px before the 2-px grid (`bloonsim/maps_ai/placement.py` `FINE_PX`, `_mask_spots`); `map_audit --maps space_station --detail`: (20.4,185.9) -> (20.4,188.4) move 2.5, (220.4,185.9) -> (220.0,188.4) move 2.5 (were 80.0, 70.0); `map_audit` on every arena map: 86 rows, 0 faults, the largest mirrored farm move 2.5 |
| 60, 83 | 40 ZOMG records with a Dartling Gun or a Mortar are left out of every simulated opponent use for the aim replay (A8). Room words part of 83 gone (`trace/dataset_tables.py:115-119`); 60's `reference.py:422` 3-tower read gone. | before 2026-11-25 | accepted 2026-11-25 (decision (b)): the exclusion is kept (`bloonsim/league/paths.py:75` `POOL_EXCLUDE_TOWERS`, `:90` `_AS_OPPONENT`); the tables that count records say so: the pool summary (`pool.py`, already: "paths.POOL_EXCLUDE_TOWERS ... left out N records"), the ladder round table's head (`tools/ladder_lib/table.py`: seats whose recorded opponent holds those towers are not counted), the reference summary (`reference.summary`: a record with those towers in either seat is not counted). Smoke passed; neither table was printed in this commit |
| 143 | Scanner: no sell-and-rebuy class (`bloonsim/league/scan.py` checks: crash, death, dropped, no_answer, no_plan, refused). | before 2026-11-25 | closed 2026-11-25 (decision (b)): no class added; a farm sale and re-buy is within the rule (the coordinator's ruling on the three farm-sale seats) |
| 143 (seat table) | The scanner's seat table was empty on ladder folders: `seat_lines` skipped every fixture with `~` (every survival fixture, `MID/S~s`) and read P from the record's other slot. | before 2026-11-25 | closed 2026-11-25: P is the record's player in the game's `bot_slot` (the ladder json, as `ladder_lib.table`), no `~` skip (`tools/scan.py` `seat_lines`); `tools/scan.py --logs ladder/pvp_S1-measured_offside_left_1/own/r1`: 4 games, 4 round-2 rows (e.g. DUDLYPA/1: lives 150 / 143, cash 50 / 270, tick 1680 / 1667) |
| 69 | Event 50 `OpponentSentCardBloonWave` is not turned into an input (`bloonsim/replay/format.py:94, 420` parse it; `bloonsim/replay/record.py` does not read it). | before 2026-11-25 | closed 2026-11-25: `tools/event_count.py` (default `--types 50`) over the 109 records of `paths.records_dir()`, every one with its `.btdbreplay`: 0 records with the event, 0 events; nothing to map. The row's other parts are under "Cannot tell" |
| 194 | The farm candidate spots took the recorded (pro) spots; 19 map sides had fewer than 3 geometry farm spots. | 2026-11-25 | closed: farm spots are the farm chain only, no pro book or pro seat spot, clear of the measured top 3 Apprentice and top 2 Chipper spots (523e9866, `atoms.FARM_KEEP_CLEAR`); defence types take no recording-derived spot (8fb528e1); `tools/spot_facts.py farms` printed the farms held per side with 5+4 and 3+2 kept clear |
| 203 | The ladder game lines (`run`'s per-game line, `one`'s end line) printed the round K snapshot (T(K+1)) beside the game's end, unlabelled: DUEKUCB/1 `sf-combined` r13 "cash 4347" is T14 t14788, the game ends at t16639 (the plan log's cash there 1,804). | 2026-11-25 | closed by d652748f: both lines say "at T{round} (t{tick})" before the snapshot's values; `ladder.py run --round 13 --fids DUEKUCB/1~s --out-version sf-line`: "at T14 (t14788): bot lives 142 cash 4347.0" |
| 187 | The reaction's behaviour in rounds 4-8 had never been examined. | 2026-11-25 | closed: examined on the snowy_castle hand plan (r7 and r14 runs of 8 seats, `tools/react_cases.py` 804c371c): farm sales only while every power's fork ends below half (026e55a7, DUEKAPK/1 t8430), the power rule (e16fe8da), kept thinks (ee76aee4, forks 5,146 -> 4,228), camo-only tiers with the next tier (7e26c544), a pending answer not forked again (3be38577); what remains is 188, 189, 193 |
| 1 | An open-loop recorded pro seat dies to sends its real opponent never made; a kill of it was counted as a pass. | 2026-11-25 | closed by 537b550a: a seat whose recorded opponent died is judged by the verdict like every other; the kills line says it is not part of the verdict (`tools/ladder_lib/table.py:846-847`) |
| 163 | Games on disk were reused whatever commit made them. | 2026-11-25 | closed by 3dca98fc: a game is reused only at the running version's commit with the same plan file (`tools/ladder_lib/game.py:559-565`, `plan_sha256`) |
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
