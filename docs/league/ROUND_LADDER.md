# The round ladder: design and briefs (PLAN_2026-11-12_LEAGUE §5.A)

> **Status 2026-11-13 (read before using this design)**
>
> 1. L1-L4 are built (`tools/ladder.py`, `tools/ladder_lib/`).
> 2. The hold test H2, and H1 / H3 with it (§2.2), are replaced by the whole-position verdict judged at T(k+2)
>    (plan §5.A item 2; `tools/ladder_lib/table.py` `judge_whole`). The frozen hold is a reported column only.
> 3. The beam search of L4 / L5 (§2.3) is replaced by the event-driven search of `docs/league/SEARCH_V2.md`.
> 4. L8 "baking" (stored `round_<k>.json` files, baked entries first in the lab queue, §2.6) is withdrawn by the
>    owner's no-table rule (plan §5.A items 7-8). It is replaced by fitting the evaluation, the option generation
>    and the search order (`docs/league/DECISION_DESIGN_2026-11-13.md`, in writing).
> 5. The pool is ZOMG only (31 records, 62 seats; plan §5.3), not the 232 seats this document counts. The ladder
>    also plays 25 P seats only (`pool.json` `p_seats`, below): 56 records, 87 seats, 87 survival fixtures in all.
> 6. Every number and estimate below predates the simulator audit (`archive/docs/SIM_AUDIT_2026-11-13.md`) and is
>    not a result.
> 7. **P comes from the record** (`LadderParams.P_SOURCE = "record"`, `tools/ladder_lib/precord.py`; the cash rules
>    in `bloonsim/replay/ledger.py`, shared with the extractor's `cash_before`, dataset `real_matches_v13`), not
>    from run P. Run P (§2.1 item 5) only fills a quantity the record lacks, and never for a manual-aim P.
>    - Exact: lives (the record's change points); towers and tiers; `sell_total` from the priced spend
>      (Price Gouge, the village aura); farm rate.
>    - Cash and income at T(j+1): the last sample moved by every priced effect in between. These are own decisions,
>      sends with the camo / regrow cost mods, payouts and the opponent's Eco Choke / Nerf, each pickup at its own
>      value, round-start pay, economy powers, and bank withdrawals. Salted Wounds' leak income is credited at the
>      victim's recorded leak reports (event 63, `leak_reports`, extractor 15): u0c is the leak count and u10 the
>      lives lost (the RBE), 62 of 64 reports in five records equal to the victim's lives steps and lives lost in
>      the second before the report (the two others a boundary step).
>    - The move's per-window choices (payout phase, a decision or pickup stamped after a sample that holds it, a
>      leak report's stamp jitter, a round's pay in a sample on the round-start tick) are settled by the samples on
>      both sides. `psource --audit --round 14` (dataset v16, 87 seats): 1150 priced rows, all 1150 with no
>      residual at the next sample.
>    - A bank sale adds the bank's balance interval's midpoint; a jump within the interval's half-width (+ 20) is
>      the balance, not a withdrawal. A withdrawal can have a decision / pickup stamp beside it (DUAATBU/0 42744:
>      bank 8 at its 20000 cap plus a 900 pickup; DUEKHAP/1 13633: bank 9's 1675 plus the Razor Rotors stamped a
>      tick after the sample, so the Heli prices are the game's). No refused purchase is known in the records.
>    - Fitted to the next sample, not derived: a Bloon Trap's catch (the record has no RBE), and a pickup from a
>      farm upgraded since its drop.
>    - Bounded: a bank's balance, an interval [lo, hi] from the bank rule over the recorded tiers, round starts
>      and inferred withdrawals (the midpoint in `sell_total`). A withdrawal pins it, since it empties the bank.
>      The rule, like the engine's bank, over-fills some banks, almost all at tier x/4 (23 league withdrawals through
>      T(32) fall 1-50 % below the rule; `psource --banks` lists them as their own class). That is open with the
>      simulator agent.
>    - Rows a record ended before: missing, the reason named.
> 8. **Pool switches** (`bloonsim/league/paths.py`). `POOL_EXCLUDE_TOWERS_AS_OPPONENT` (Dartling, Mortar) is
>    every use that simulates a seat's own recorded play: the opponent, the league's seats, validity, base games,
>    takeover positions. `POOL_EXCLUDE_TOWERS_AS_P` is `()`: a manual-aim pro whose opponent holds none enters as
>    a P seat only (`p_only`). The ladder plays and judges it (`pool.schedule(pool, ladder=True)`,
>    `pool.ladder_seats`); the league never schedules it; its run P is untrusted (`ref.untrusted_slots`).

Written 2026-11-13 by a Fable planning agent. Docs only, nothing built, nothing run. Every number marked
[estimate] was not measured; the first brief measures it. Every "file:line" was read on main at 7495c829.

Words used: **seat** = one recorded pro (`<match>/<slot>`), the bot's opponent in a fixture. **Pro in the seat**
= the other recorded player of that match, the one whose chair the bot takes. **T(r)** = the tick round r starts
in a run. **End of round k** = T(k+1).

---

## 1. What the code gives (facts, with where they were read)

### 1.1 Rounds, ticks, stopping a game

1. A round starts when the engine sets `ms.round.current = r` and emits `ROUND_STARTED`
   (`bloonsim/match/rounds.py:198`, `:214`). Round 1 starts at tick 360 (`rounds.py:5-6`).
2. Round r+1 starts `min(host done + 4.5 s, guest message + 4.0 s, host done + 2.0 s if the guest was done,
   start(r) + window + 10 + r)` (`rounds.py:22-27`). Both fields share one clock. So T(k+1) depends on how fast
   BOTH fields clear: the same fixture has a different T(k+1) for the bot, for the pro in the seat and for every
   fork of a search. Positions are compared at the round boundary, never at an equal tick.
3. The pro seat's recorded inputs are re-timed onto the simulator's round clock (`league/paths.py:55-62`,
   `PRO_PHASE_RETIME = True`; `players/pro.py:88-95`): an input of record round r is due at the simulator's
   T(r) + its recorded offset into r. So "the opponent's recorded sends of round k+1" are well defined in any
   run: the inputs whose record round is k+1.
4. A league game has no round limit today. `game.run_game` loops `while not r.over and r.tick < cap`
   (`league/game.py:368-371`), `cap = last recorded input + 600 + 60` (`game.py:183`, `:368`). `tools/league.py
   game` takes no round argument (`game.py:478-491`).
5. The engine can stop a fork exactly at a round start: `StopWhen(round_reached=R)` is checked before every tick
   inside `Rollout.step` (`fast/rollout.py:87-117`, `:376`). `game._drive` does not pass a stop
   (`game.py:240-260`), and the row's `Sampler` takes "the last 60-tick sample of the round" (`row.py:414-421`),
   up to 59 ticks before the boundary. Neither is exact enough for the ladder; the ladder takes its own snapshot
   at T(k+1).
6. A survival fixture (`<seat>~s`, kind `pro_recorded`) is the right game for the ladder: the seat plays open
   loop (`players.pro.ProReplayPlayer`), his lives carry an offset of 100,000 so nothing ends the game early
   (`game.py:26-28`, `:357-359`), and there is exactly one per seat: 232 seats, 232 fixtures (`pool.py:24-28`,
   `pool.json` has 232 seat rows).
7. **Can round k+1's recorded sends be played on with the bot not acting? Yes.** The loop only calls a player
   when `t >= s.next_decision_tick` (`game.py:246-258`); a slot whose `next_decision_tick` is set past the end is
   never asked again, while the pro slot keeps playing. Actions the bot already submitted (stamped 9 ticks ahead,
   `game.py:63`) still land. Takeover already swaps a slot in mid-run (`takeover.py:987-992`), so the loop
   tolerates it.
8. A `Rollout` can be cloned (`fast/rollout.py:306`) and a state stored and reloaded (`fork/pool.py:264`, `:270`;
   takeover keeps its positions this way, `takeover.py:24`, `:901-910`). A pro PLAYER object cannot be cloned
   (it holds its own queue and re-timing state). Consequence used below: forks replay the opponent's actions
   from a log of what he submitted in the main run, not from a second player object.
9. A version plays with its own copy of `bloonsim/league/` (`league/version.py:26-30`), and a change to
   `bloonsim/league/*.py`, `players/pro.py` or `tools/league.py` changes the league code hash (`version.py:309-310`)
   and forces a re-pin of the champion. `tools/venv_run.py` accepts an absolute script path and puts the given
   worktree first on `sys.path` (`venv_run.py:50-60`). Consequence: the ladder is built OUTSIDE the league code
   (`tools/ladder.py` + `tools/ladder_lib/`), and a version is played by running main's `tools/ladder.py` with the
   version's pinned worktree as the root. No league file is edited.

### 1.2 What the records give per round

For the pro in the seat and for the seat (record of `real_matches_v8` through `paths.records_dataset`,
`paths.py:118-132`; record fields `trace/dataset.py:787-797`):

| quantity | source | note |
|---|---|---|
| round start ticks | `rec["rounds"][i]["start"]` minus `tick_offset` (`players/pro.py:971-975`) | exact |
| lives | `rec["lives"][slot]` timeline (`reference.py:173-180`, `:277-289`) | exact |
| cash, income | `rec["series"][slot]` samples about every 2 s (`positions.py:6-8`) | sampled; the value at T(k+1) is the last sample at or before it |
| every input with its tick | `rec["actions"]` (type, tower, tower_type, x, y, round `r`), priced by `replay.record.cash_model` (`reference.py:142-145`, `:193-199`) | exact ticks; price None for a few |
| sends | `rec["sends"]` (bloonset, camo, regen, cost, eco, tick, round) (`dataset_tables.py:457-486`) | exact |
| board (towers with tiers), farm count, farm tiers, defence value, banks, farm rate | `positions_v6/<match>.jsonl` rows `boards.me`, `farm_rate.me`, `bank.me` with `fidelity.ok` (`reference.py:216-246`, `positions.py:12-25`) | rebuilt by the resync replay, not recorded; defence value = game-data prices (`reference.py:89-119`) |
| lives lost per round | record lives between round starts (`reference.py:285-289`) | exact |

Winners generally: `game_data/league/reference.json`, per round p25 / p50 / p75 of income, cash_unspent,
cash_earned, farms, farm_tiers, banks, def_value, towers, upgrades_per_tower, eco_spend, lives_lost and more
(`reference.py:79-83`), splits `all`, `map:<name>` (10+ winner seats), `family:farm` / `family:nofarm`
(`reference.py:37-39`), a cell needs 8 values (`reference.py:64`). The scorecard code of §4.2 is
`league/scorecard.py`; it reads game rows, which the ladder does not produce, so the ladder reads
`reference.json` directly (`reference.load_reference`, `reference.py:450`).

The bot's game row gives the same per-round fields for both seats (`row.py:95-99`), but only at the last
60-tick sample; the ladder's snapshot (brief L1) is exact.

### 1.3 The loadout question

The bot plays `best_for_map(map)` or Dart / Tack / Bomb (`game.py:134-148`); the pro in the seat played his own
three (plus a lottery tower in some records, `pool.py:157-171`).

What stays comparable across loadouts: lives, income, cash, sell value of the board, lives lost per round, the
hold of round k+1's sends, eco spend. What does not: tower types and paths, farm count when one loadout has no
farm, defence value as a dollar figure (a cheaper tower can hold the same round), and the pro's own actions as
search candidates (most name towers the bot does not own).

**Recommendation: build a second mode, `--loadout pro`, in which the bot plays the pro in the seat's three
towers** (lottery tower dropped; a seat whose three hold a manual-aim or non-native tower falls back to the
bot's own and is marked). The headline table stays the bot's own loadout (that is what it fields). The pro
loadout mode is run beside it for three things: the pro's recorded actions become legal search candidates; the
tower-by-tower comparison means something; and a gap that exists in own-loadout but not in pro-loadout is a
loadout defect, not a play defect. Brief L3.

### 1.4 The machinery that exists

| need | exists | where |
|---|---|---|
| build the match of a fixture | `game.match_config`, `game.make_opponent`, `bots.make_bot`, `bots.close_bot` | `game.py:162`, `:206`; `bots.py:136`, `:162` |
| the game loop | `game._drive` | `game.py:240` |
| pro against pro on the same loop, no bot | `validity.run_match(rec, "base", ds)`, `validity.record_match_config` | `validity.py:339`, `:378` |
| a seat summary from a live state | `takeover.state_summary` (lives, income, cash, towers, def_value) | `takeover.py:391` |
| sell value, wealth | `takeover.sell_value_of`, `wealth_of`, `remaining_payouts`, `payout_ticks`; the engine's own `engine.towers.sale_proceeds` (bank balance included) | `takeover.py:317-371`; `engine/towers.py:611` |
| compare with a pro | `takeover.compare_pro`, `compare_runs` | `takeover.py:1031`, `:1057` |
| decision log to a file | `row.ForecastSink(path)` | `row.py:590` |
| defence moves | `lab.answers.enumerate_answers` (one spot per tower type: pro spot else coverage spot), `apply_answer`, `price_actions`, `board_signature`, `dedupe_key` | `answers.py:879`, `:971`, `:270`, `:815`, `:852`; spot choice `answers.py:458-475` |
| economy moves | `economy.moves.enumerate_economy_moves` (farm place at one spot, farm tiers, bank chain, withdraw, one eco chain) | `moves.py:276` |
| spots | `maps_ai.placement.pro_spots` (all pro spots of a type), `can_place`, `farm_spot`, `SpotPlanner.score` / `valid` / `is_free` | `placement.py:594`, `:520`, `:531`, `:344`, `:227`, `:365` |
| opening | `decision_core.opening.opening_plan`, `opening_steps` | `opening.py:89`, `:212` |
| our rushes | `rush.enumerate.enumerate_rushes`, `funding_from_state`, `RushSpec` | `enumerate.py:440`, `:160`, `:213` |
| rushes in the records | `trace.dataset_tables.rush_events(rec)`; a recorded rush as a plan: `trace.humanpos.recorded_plan` | `dataset_tables.py:447`; `humanpos.py:501` |
| kill forks | `fork.killfinder.KillFinder`, `lab.offence.OffenceLab` | `killfinder.py:306`; `offence.py:332` |
| reacting opponent | `league.reacting.ReactingProPlayer`; a pro joined mid-game: `takeover.TakeoverProPlayer` | `reacting.py:1-73`; `takeover.py:830` |
| parallel child processes with a cap | `takeover.run_procs`, `version.game_cmd`, `version.game_env` | `takeover.py:674`; `version.py:286`, `:297` |

Two gaps the search must fill: `enumerate_answers` offers ONE spot per tower type and chains of at most two
tiers; `enumerate_economy_moves` offers ONE eco chain at "now". Neither enumerates eco send timings. The ladder
search needs its own wider enumeration built from the same pricing and legality functions (brief L4).

---

## 2. The design

### 2.1 One ladder game (part a)

1. Fixtures: the 232 survival fixtures `<seat>~s`. Opponent kind `pro_recorded`. Seed = the fixture's.
2. The game is the league's game (same config, same bot construction, same loop constants: bot observed every
   6 ticks, actions 9 ticks later, `game.py:63-66`), driven by the ladder's own loop so it can stop on a round.
3. `--round k` plays rounds 1..k **and round k+1 with the bot still acting**, and stops at T(k+2). One mechanism
   for every round j in 1..k:
   - at T(j+1) the loop stops exactly (`StopWhen(round_reached=j+1)`), takes the snapshot of both seats, stores
     the state (`fork.pool.dumps`), and clones the rollout for the hold test;
   - it keeps a log of every action the PRO submitted, with its tick and the simulator round it was submitted in.
4. **The hold test of round j** ("does the end-of-round-j position hold the opponent's recorded sends of round
   j+1 if the bot does nothing more"): on the clone taken at T(j+1), the bot submits nothing; the pro's logged
   submissions of simulator round j+1 are replayed onto the clone at their ticks (`Rollout.submit`); the clone is
   stepped to `StopWhen(round_reached=j+2)` or the bot's death, capped at the main run's T(j+2) + 1,200 ticks.
   Output: lives lost in the window, split sent / natural from `BLOON_LEAKED` (`row.py:257-265`), and dead or
   not. `--hold-rounds 2` repeats it through round j+2 (needs the main run played to T(j+3)).
   Why a log and not a second pro player: fact 1.1.8. Why it is sound: the pro's field in the clone is the main
   run's field, so his tower ids and cash are the same; only the round end may move, and the sends are taken by
   the round they were submitted in, not by tick.
5. The same snapshot and the same hold test are taken on a **pro reference run P**: the same match with BOTH
   seats as recorded (`validity.run_match`'s construction, mode `base`), no bot. P gives the pro in the seat's
   end-of-round positions and his frozen-hold result in the same simulator with the same code. P is built once
   per seat and cached (it does not depend on the bot). The record's own values (table in 1.2) are printed
   beside P; where P and the record differ by more than the fidelity tolerances (`propos.py:95-100`: 3 lives,
   $150 or 10 % cash) the seat-round is marked `sim_off` and is judged against the record only.
   A seat whose other slot was dropped from the pool for a non-native tower has no P; it is judged against the
   record only and marked.

### 2.2 The measure: "at least as good as the pro at the end of round k"

Only real quantities. Named parameters in capitals; all live in one dataclass `LadderParams` so the ladder can
be re-judged without replaying.

Quantities at T(k+1), for the bot (B) and the pro in the seat (P; from run P, else the record):

- `lives`
- `income` (per payout)
- `liquid` = cash + what selling every tower would pay (`engine.towers.sale_proceeds`, bank balance included)
- `clock`: B's liquid is corrected to P's boundary tick: `liquid_B + income_B x (T_P - T_B) / payout_ticks`
  (`takeover.payout_ticks`). Reason: fact 1.1.2; a faster clear ends the round sooner with fewer payouts and is
  not worse for it. `CLOCK_ADJUST = True`.
- `farm_rate` = bananas and bank deposits per round of the standing eco towers (`economy.ledger.farm_rate`, as
  `row.py:362`)
- `hold1` = lives lost in the frozen hold of round k+1; `dead1`
- `hold2` = the same through round k+2 (reported only)

**Hard fail** (the fixture fails round k) when any of:

| # | test | margin |
|---|---|---|
| H1 | B dead, or `lives_B < lives_P - LIVES_SLACK` | `LIVES_SLACK` = 0 for k <= 3, 2 after |
| H2 | `dead1_B and not dead1_P`, or `hold1_B > hold1_P + HOLD_SLACK` | `HOLD_SLACK` = 2 lives |
| H3 | economy, in two steps. **Dominance** (no price needed): pass when `income_B >= income_P - INCOME_EPS` and `farm_rate_B >= farm_rate_P` and `liquid_B >= LIQUID_FRAC x liquid_P`. Otherwise **priced**: `FW(h) = liquid + income x payouts(h) + farm_rate x rounds(h) x 0.98`, the same formula for both, at two horizons: h = `NEAR_ROUNDS` (5 rounds ahead, payouts from the reference's median round length) and h = game end (`takeover.remaining_payouts`). Fail when `FW_B < FW_FRAC x FW_P` at BOTH horizons. | `INCOME_EPS` = $1, `LIQUID_FRAC` = 0.97, `FW_FRAC` = 0.97, `NEAR_ROUNDS` = 5 |

**Reported gap, not a fail** (listed, must be explained or fixed before the round is called perfect, PLAN §5.A.2):

- H3 fails at one horizon and passes at the other (a real trade between cash now and income later).
- Any line outside the winners' range on its worse side for the split `map:<map>` else `all`: income below p25,
  lives lost above p75, cash unspent above p75; farms, farm tiers, defence value, towers shown with the range
  and no judgement (`reference.BETTER` says "none", `reference.py:70-78`).
- `hold2_B > hold2_P + HOLD_SLACK`.
- B worse than the search's best by the same tests (2.3): then it is a **decision defect**.
- P itself fails against the record (`sim_off`): the seat-round is not counted in the pass rate.

Why this is not a proxy: every term is cash, lives, or income the engine will pay; the only modelled part is
how many payouts are still to come, and the test is asked at a near and a far horizon so that no single guess
decides a fail. Defence value is never in the test: defence is judged by what it holds (H2), not by its price.

### 2.3 The per-round search (PLAN §5.A.3)

**What it is.** For one fixture and one round j, from the bot's own state at T(j) (round 1: tick 0), find the
best T(j+1) position reachable by any action sequence, with the opponent doing exactly what he did in the bot's
main run (his logged submissions of round j replayed at their ticks; round j+1's for the hold test).

**Atoms** (one action each; chains come from sequencing):

1. place tower t at spot s: t over the loadout's non-manual-aim towers; s over ALL of `pro_spots(env, t)` that
   pass `can_place`, plus the top `N_COVER` = 8 grid spots by `SpotPlanner.score("coverage", range)` that are
   `valid`, `is_free` and at least 24 px apart; farm: `farm_spot` plus the farm pro spots.
2. upgrade: every legal next tier of every standing tower, eco towers included (price and legality from
   `answers.price_actions`).
3. eco send: every send the catalogue offers at the round (`analysis.sends.catalogue`, as `rush/enumerate.py`
   uses it) that costs no more than the cash and whose income change is above 0; counts 1 and "as many as the
   cash and the queue take".
4. sell: every tower (from round `SELL_FROM_ROUND` = 4; before it nothing is worth selling).
5. free moves: targeting changes and ready abilities from `enumerate_answers` (kinds `targeting`, `ability`);
   powers from its `power` rows and the opening spikes (`opening.spikes_action`, `opening.py:142`).
6. the pro in the seat's recorded actions of round j, at their offsets into the round, each as an atom when its
   tower type is in the bot's loadout (all of them in `--loadout pro`); and his whole round as one forced line.
7. the bot's own actions of round j from its main run, as one forced line. So the search can never report less
   than the bot.

**Search.** A time-sliced beam on the engine, no value function:

- slices of `SLICE_TICKS` = 60 from T(j) until the fork's own round j+1 starts;
- a node = a `Rollout` clone at a slice boundary; children = the node with one atom submitted now, for every
  affordable atom, plus "wait"; a child that bought something may buy again in the same slice up to
  `ATOMS_PER_SLICE` = 3; each child is stepped to the next boundary with the opponent's logged actions
  submitted at their ticks;
- duplicates are merged by (`answers.board_signature`, send queue, cash rounded to $5, income, lives);
- pruning is by dominance only where it is exact (same board signature and queue: keep the higher lives, then
  cash, then income); then the beam keeps at most `BEAM` nodes, ranked by lives, then `FW(NEAR_ROUNDS)`, with
  the two forced lines (pro, bot) always kept, and one quarter of the beam reserved for the nodes of highest
  defence spend so a line that pays for defence before the leak is not cut by its lower cash;
- at T(j+1) the best `FINALS` = 20 nodes get the frozen hold test of round j+1 and the measure of 2.2; best =
  passes H2 against P first, then lives, then `FW(NEAR_ROUNDS)`, then `FW(end)`.

**Exhaustive or beam.** `BEAM` = 2,000 for rounds 1-3, 500 after. The output says whether the cap was ever hit:
`exhaustive: true` means every sequence on the 60-tick grid was covered after merging. The expectation for
rounds 1-2 is exhaustive; that is to be read from the first run, not assumed.

**Size** [estimate; the fork cost of a 60-tick step is not measured, the 5-15 ms given is for a lab fork of
several hundred ticks; assumed 1.5-4 ms a child]. Round 1 is about 360 + 1,200 to 1,800 ticks = 26 to 36
slices. With the starting cash a node has about 3 types x 10 spots + 6 upgrades + 6 eco sends + wait = about 40
single atoms, most of them unaffordable after the first purchase; after merging, the live node count is set by
distinct (board, queue, cash) triples. Planning numbers: round 1 about 30,000 to 150,000 children a fixture
(1 to 8 CPU-minutes); round 3 about 150,000 to 500,000 (5 to 30 CPU-minutes) with the cap binding; round 5 at
`BEAM` 500 about 200,000 to 400,000 (10 to 25 CPU-minutes).

**Cache.** A search result is keyed by (state hash at T(j) `Rollout.state_hash`, sha of the opponent's logged
actions, loadout, search parameters). Round 1's start state is the same for every bot version, so round 1 is
searched once. For j > 1 the state at T(j) changes only when the bot's play in rounds 1..j-1 changes, which the
ladder rule forbids once those rounds are perfect.

**Output** per fixture-round, `search.json`: the best line (tick, action), its snapshot, hold result and
measure; the bot's own line scored the same way; the pro's line scored the same way (where legal); `exhaustive`;
children forked; wall seconds. The gap bot-to-best in lives, `hold1`, `liquid`, `income`, `FW` is the
decision-defect size.

### 2.4 Defence drills (part b, PLAN §5.A.6b)

**From:** each fixture's stored state at T(k+1) (the bot's end-of-round-k position; opponent's field as it
stands).

**Where rushes come from.** `trace.dataset_tables.rush_events(rec)` over every pool record, both seats
(`dataset_tables.py:447`): send clusters with gaps of at most `RUSH_GAP_TICKS` costing at least
max(`RUSH_MIN_COST`, `RUSH_INCOME_MULT` x income). In rounds 1-5 few clusters pass that rule, so the library also
takes **the whole send list of every seat in every round** ("round stream"): early pressure is a stream, not a
cluster. One library file, built once: per record round r, entries `{id, match, slot, won, round, kind: rush |
stream, sends: [[offset ticks from the record's start of round r, bloonset, camo, regrow]], boost_offset,
cost_recorded, income_before, cash_before (last series sample), map}`. Entries with the same ordered send list
(bloonset, modifiers, counts) and boost are one entry; of those the one with the shortest span is kept and the
count of records that sent it is stored.

**Transplant.** A library entry of record round k+1 is played on the position as the opponent's inputs of
round k+1: each send submitted for his slot at T(k+1) + offset (`Rollout.submit`), the boost at its offset; his
other recorded inputs of that round are not played (only what reaches our field matters in a drill).
Cost on the position = the engine's quote at the position (`humanpos.recorded_plan` prices a recorded rush this
way, `humanpos.py:514-531`).

**If his cash cannot pay.** His budget on the position = his cash at T(k+1) + his income x the payouts due
before each send's offset + what selling his eco towers pays (the "all in" a real player has). Class **A**:
cost within the budget: the rush is played with his cash raised by exactly the missing amount at the tick it is
needed (`fork/vulnfinder._granted`'s device, `vulnfinder.py:2096`) when the shortfall is covered by the sell
part of the budget, otherwise as is. Class **B**: cost above the budget: played with a grant, reported as
"stress", never a defect and never baked as a requirement. A send whose bloonset the engine refuses at that
round is dropped and the entry marked `truncated`.

**Every send he can pay for.** `rush.enumerate.enumerate_rushes(state, me=<his slot>, gd, funding)`
(`enumerate.py:440`) run from HIS side of the position, funding tiers L0 (cash) and L1 (cash + farm sells) with
the budget above. That enumeration is already bounded: one bloonset per (family, shape), counts full / three
quarters / half, two spacings, boost none / first / exit, at most 100 sends a plan, pruned to 400 rows
(`enumerate.py:7-20`, `:44-49`, `:77-81`). Further bounds for the drill:
- start offsets into round k+1: 0, one third and two thirds of the round's spawn window (3 values);
- a rush is skipped when a rush of the same bloonset, modifiers, spacing, boost and start with at least as many
  sends was already held with no life lost (monotone in count: an assumption, checked by forking a random
  `MONO_CHECK` = 5 % of the skipped ones; a counterexample switches the skip off for that family);
- in rounds 1-5 the catalogue is small, so the planning number is 20 to 80 threats a position [estimate].

**For each threat:**
1. baseline: the frozen position through the window with no rush (natural leak);
2. frozen hold with the rush: lives lost beyond the baseline. None: needed defence is $0;
3. otherwise the cheapest defence that holds: candidates are the atoms of 2.3 (items 1, 2, 4, 5) and their
   sequences up to `DRILL_DEPTH` = 3 atoms, tried in order of cash cost, sell-funded sequences after cash ones,
   in two timings: **pre** (bought at T(k+1), before the rush is visible) and **react** (first action
   `answers.ENACT_TICKS` after the rush's first send is queued, the next ones a human gap later, as
   `answers._offsets` stamps them, `answers.py:689`). A candidate holds when the lives lost beyond the baseline
   are 0. The search stops at the first holding cost level and returns every holding candidate of that level;
4. none holds within his budget class A and our cash + sells: **the position cannot be defended**: a defect of
   part (a) for that fixture and round, listed with the threat.

**Scoring the real-time bot.** For each position, the threats are grouped by class (family, shape, modifiers,
boost, size bucket by RBE); for the costliest class-A threat of each class (at most `LIVE_THREATS` = 6 a
position) the real bot is run live from the stored state (its normal loop and tier) against a `DrillOpponent`
that submits the transplanted sends. Scored against the cheapest defence: `missed` (lives lost where a defence
within its cash existed), `overpaid` (spent more than `OVERPAY_X` = 1.5 x the cheapest and more than $200 over),
`late` (held, but lost lives the react timing does not lose), `ok`.

**Output:** per position a `drills_def.json` (threat, class, A/B, cost, baseline leak, frozen leak, cheapest
pre and react defence with cost, the bot's result); over all fixtures a table by (round, threat class): positions
tried, held frozen, defendable, bot ok / missed / overpaid / late, and the defence dollars needed (p50, p90).

### 2.5 Attack drills (part c, PLAN §5.A.6c)

**From:** the same stored states at T(k+1).

**Our sends:** `rush.enumerate.enumerate_rushes(state, me=<bot slot>, gd, funding_from_state(...))` at every
funding tier (cash, + farm sells, + bank sells, + defence sells), boosts and bait twins included
(`enumerate.py:4-23`), at 3 start offsets.

**How the opponent answers.** Three opponents, each result kept apart:

| name | player | meaning |
|---|---|---|
| recorded | his recorded inputs from T(k+1) on, joined mid-game the way `takeover.TakeoverProPlayer` joins (`takeover.py:830-892`: earlier placements bound to his standing towers by spot) | his defence as it was in his own match; he does not see our rush. A kill here alone proves nothing (PLAN §3.1 "why two kinds") |
| reacting | `ReactingProPlayer` (`reacting.py`): his record plus purchases brought forward at a fitted delay and budget when our sends form a rush or he loses a life | the trusted answer where validity trusts it |
| strongest | the same at the recorded extremes (`pro_strongest`) | the confirm game |

A send is a **kill** only when he dies under reacting AND under strongest. Dead under recorded only: listed as
"kills the record only", never a defect, never baked.

**Known limits of the reacting seat** (OPEN_ISSUES 75): trusted bands are 1-5 only; in 6-10 it survives two of
ten recorded deaths and in 11-15 seven of sixteen (over-defends); `REACT_POWERS` is off by default
(`reacting.py:36-40`), so he fires powers only at recorded ticks unless strongest; its withhold and release
ticks under re-timing were checked on one game. So attack-drill kills are trusted for k+1 <= 5 today; from
round 6 the table is printed with "untrusted band" until validity restores the band. One more limit, new here:
the reacting seat has never been joined mid-game (takeover joins only the open-loop player); brief L7 builds
that join and it must be shown on its own (the seat joined at T(k+1) with no rush must end the round where the
full run did).

**Search bound.** Within one group (tier, family, shape, modifiers, spacing, boost, start offset) the count is
searched by bisection for the smallest count that kills under strongest (monotone in count: assumption, checked
on 5 %). About 7 runs a group. Cheapest kill = the lowest cash cost over groups; ties by the least sold.
Each run is a whole window with a Python opponent, so it is far dearer than a fork: planning number 0.1 to
0.5 s a run [estimate].

**Scoring the real-time bot.** The bot is run live from the stored state through round k+1 against reacting.
`kill missed`: a kill existed within its cash (or cash + farm sells with its hold passing) and it sent none.
`failed send`: it sent a rush (the dataset's rush rule) that did not kill; with the cash it cost and the
income it gave up. `ok` otherwise. Note: the core attacks only from `min_attack_round` 6 (`rules.py:525`), so
every kill found in rounds 1-5 is by construction a "kill missed": that parameter is the first thing these
drills price.

**Output:** per position `drills_att.json`; over all fixtures a table by round: positions with a kill, cheapest
kill cost (p50), by family, bot ok / missed / failed.

### 2.6 Baking (part d, PLAN §5.A.7)

**Form.** One tracked data file per round, `bloonsim/decision_core/baked/round_<k>.json`, three tables. Keys are
made only of things read from the state.

| table | key | value |
|---|---|---|
| `answer` | round; map (else `any`); rush class (family, shape, camo, regrow, boost, RBE bucket); our board class (sorted `[type, p1, p2]` of the non-eco towers); cash bucket ($250) | the defences that held in drills, cheapest first, each an `AnswerSpec.to_dict()` (`answers.py:151`) with spots relative to the map side, plus `n` positions, `held`, median cost, timing (pre / react) |
| `kill` | round; map (else `any`); his board class (sorted `[type, p1, p2]`); his cash bucket; his lives bucket (25) | the sends that killed under strongest, cheapest first, each a `RushSpec` dict (`enumerate.py:213`), plus `n`, `kills` |
| `need` | round; map (else `any`); his budget bucket (cash + income x payouts in the round, $250) | the defence dollars a position needed so that every class-A threat held (p50, p90 over positions), and the cheapest board classes that achieved it |

**From 232 seats to an unseen position.** Lookup backs off in a fixed order and says which level answered:
exact key; map -> `any`; board class -> (tower types with total tiers per type); cash / lives bucket -> any;
(round, rush class) only. A level is used only when it holds at least `BAKED_MIN_N` = 5 positions. Nothing
found: the bot behaves as it does today.

**Where it plugs in.** A baked entry is never an action. It is a row offered to the labs first:
- `answer` entries go to the DefenceLab as answer rows at urgent priority (`lab/defence.py:136`
  `PRIO_ANSWER_URGENT`, submitted where `_submit_answers` queues rows, `defence.py:810`), at most
  `baked_rows_max` = 3 a decision. They are forked against the current THREAT rows like any row; R2 and R3 of
  `RuleCoreV2` choose among forked rows exactly as today (`rules.py:470-476`, `:490-492`). This goes straight at
  the defect of OPEN_ISSUES 77 (the right row was never forked in time).
- `kill` entries go to the OffenceLab queue first (`lab/offence.py:332`); R6 still demands the kill fraction
  from the run-time forks (`rules.py:481-489`).
- `need` becomes values of named `RuleCoreV2` fields held per round, in the shape `reserve_by_round` already
  has (`rules.py:543`): `defence_need_by_round` (replaces `defence_floor_share` x the pros' p50 defence value
  in R3, `rules.py:526`, `:490-492`), the round value of `eco_leak_gate` (leak-gate's C1), `min_attack_round`
  (`rules.py:525`), `early_eco_round` / `early_eco_keep` (`rules.py:528-529`). They load from the version's
  params file (`bots.make_bot` reads `params["core"]`, `bots.py:18-19`), so the tuner can move them and a switch
  `use_baked` turns the whole thing off (CLAUDE.md: a rule only as a named parameter that can be switched off).

**Why a baked entry cannot make play worse.** (1) It is only chosen if its own run-time fork passes the same
test every row passes; a wrong entry costs forks, at most `baked_rows_max` a decision, never a purchase. (2) The
`need` values are parameters, judged like any parameter. (3) Before a round's file is accepted: the round
1..k ladder with `use_baked` on against off must show no fixture worse on the measure of 2.2, and the drill
scores must improve (missed + late down, overpaid not up). (4) Hold-out (2.6.1 item 5): an entry whose run-time
fork passed in fewer than half of its hold-out uses is removed; the hold-out hit rate by back-off level is
printed. (5) The long league stays the last gate (PLAN §5.A.4).

### 2.6.1 Baked is never hard-coded (PLAN §5.A.8, the owner 2026-11-13; binding on 2.6 and L8)

1. **The live decision is always a fork of the real position.** Nothing in a baked file is ever submitted to the
   game. A baked file can do only two things: (a) put a candidate row at the head of a lab's fork queue;
   (b) set the value of a named parameter or price that applies to every position. The rule that picks the
   action is unchanged and reads only rows forked on the current root. A baked row gets no preference in the
   choice: among passing rows the core's existing order decides (cheapest passing, `prefer_window`,
   `rules.py:470-476`); only an exact tie goes to the baked row.
2. **The other candidates are still enumerated, and a better one wins.** The fork budget of a decision (40 forks
   in the fast tier, 180 in the full tier, `bots.py:31-34`; one answer row costs about 13, OPEN_ISSUES 77) is
   divided by one named parameter, `baked_fork_share` = 0.34:
   - at most that share of the decision's forks, and at most `baked_rows_max` rows, go to baked candidates;
   - the rest goes to the normal enumeration in the order the version already has (ans-order's
     strongest-affordable first); at least `min_alt_rows` = 2 non-baked rows must be forked on the same root
     before a pre-emptive purchase (R3) or an attack (R6) is taken on a baked row; while the hold fails (R2) the
     first passing row is taken at once, as today, baked or not;
   - no entry near, or the entry contradicted (item 4): share 0, the whole budget to the normal enumeration;
   - unused baked share returns to the normal enumeration within the same decision.
   So with baking on the bot forks everything it forks today except the rows displaced by at most one third of
   the budget; when the baked candidate is right it is found on the first decision instead of hundreds of ticks
   later. `baked_fork_share` is a tuner parameter; 0 is the off switch.
3. **What generalises is baked as prices and parameter values fitted on the drills, not as positions:**
   - what a life is worth at round r: from the defence drills, the dollars the cheapest holding defence costs
     per life it saves, a per-round table (median, quartiles). It sets the by-round value of the leak gate
     (`eco_leak_gate`) and is the price wherever the core trades lives for cash;
   - how much defence a position needs before eco is safe: the `need` table as a monotone function of (round,
     his budget), giving `defence_need_by_round` and the reserve;
   - when a send kills: by round, the ratio of the rush's RBE to his defence dollars (and his cash) above which
     drills killed under the strongest opponent. It orders the offence lab's queue (which rush groups to fork
     first) and sets `min_attack_round`; it never replaces the kill test on the live fork.
   These apply to every position, drilled or not.
4. **Far from anything drilled, or contradicted: full search, and the case is recorded.**
   Distance between the live position and the drilled positions behind an entry, in real quantities only. An
   entry is **near** when all hold:
   - the same round; the same map (an `any`-level entry is used only for the parameters of item 3, never as a
     candidate, until the hold-out shows it earns its forks);
   - the threat is the same kind: bloon family, camo, regrow, lead, MOAB-class and boost equal (categorical: a
     difference is far);
   - the threat's size: RBE within `NEAR_RBE` = 25 % of the drilled rush's;
   - our defence: the dollars of towers and tiers present in one board and not in the other (game-data prices,
     `reference.tower_value`), as a share of the larger defence value, at most `NEAR_BOARD` = 25 %;
   - affordable: our cash plus allowed sells cover the entry's cost (if not, the entry is not offered: that is
     not "far");
   - time: the ticks until the rush's first bloon spawns are at least the entry's own enact span.
   **Contradicted** = the entry was near and its fork on the live root did not pass the hold, or passed with
   more than `HOLD_SLACK` lives over what the drill lost.
   In both cases the decision is made by the normal enumeration with the whole budget, and one line is appended
   to `game_data/league/ladder/_todrill.jsonl`: fixture or live match, tick, round, reason (`far:<which test>` /
   `contradicted`), the entry's key, and the stored state (simulated games: `fork.pool.dumps`; live: the
   position record the live loop keeps). `ladder.py drills --from-todrill` drills them; the next bake includes
   them. `NEAR_RBE` and `NEAR_BOARD` are not kept as guesses: the bake sets each to the largest value at which
   the hold-out hit rate (item 5) is still at least one half.
5. **The test of round k is on held-out positions and rushes as well as drilled ones.**
   - Split by match, never by seat (both seats of a match go together): fold = `int(sha1(match_id)[:8], 16) %
     5`. **Fold 0 is held out for good**: about a fifth of the matches, about 46 seats. Nothing is ever baked
     or fitted from a fold-0 position.
   - Rushes: a library entry is held out when every record that sent it is in fold 0; an enumerated send is
     held out when `int(sha1(threat key)[:8], 16) % 5 == 0`. Held-out rushes are drilled (so the unlimited
     search's answer is known) but never baked.
   - Three test sets for round k: drilled position x drilled rush; drilled position x held-out rush; held-out
     position x any rush. On each the live bot (real loop, real budget) plays the drill and is scored against
     the unlimited search exactly as in 2.4 / 2.5, and its end-of-round position against the round search (2.3).
   - Round k is perfect only when the two held-out sets pass as well: the held-out defect rate may be at most
     `HOLDOUT_SLACK` = 5 points above the drilled set's, and no held-out drill may end `missed` where the
     unlimited search held with a defence the bot could afford. A wide gap between drilled and held-out means
     the bot has memorised: the fix is then in the enumeration order or the fitted prices, not more entries.
   - The table prints, per set: defects, how often a baked candidate was near, confirmed, chosen, beaten by a
     non-baked row, and the count sent to `_todrill`.

### 2.7 The run: `tools/ladder.py`

All output under `game_data/league/ladder/<version id>/<loadout>/` (not tracked).

| command | does |
|---|---|
| `ladder.py ref [--seats ...] [--procs N]` | the pro reference runs P for every seat (once; cached under `ladder/_ref/`) |
| `ladder.py one --fid F --version V --round K [--tier fast] [--loadout own\|pro] [--hold-rounds 1]` | one ladder game: snapshots, states, pro action log, hold tests, the decision log (always kept) |
| `ladder.py run --version V --round K [--procs N] [--tier] [--loadout] [--fids ...] [--rerun]` | `one` for every survival fixture, in child processes (`version.game_cmd` with the version's pinned worktree as root and main's `tools/ladder.py` as the script) |
| `ladder.py table --version V --round K` | judges on disk, no game: writes `TABLE_r<K>.md` and prints it |
| `ladder.py search --version V --round J [--fids ... \| --failing] [--procs N]` | the search of 2.3; cached |
| `ladder.py drills --version V --round K --part def\|att [--fids ...] [--procs N]` | 2.4 / 2.5 |
| `ladder.py bake --version V --round K [--holdout]` | 2.6: writes `round_<K>.json` into the working tree it is told (`--out`), prints the hold-out table |
| `ladder.py diff --version V --against W --round K` | rounds 1..K: fixtures whose verdict or measure moved between two versions ("rounds 1..k-1 did not move") |

`TABLE_r<K>.md`:
1. per round j <= K, one line per quantity (lives, income, liquid, farm_rate, cash, farms, def_value, hold1,
   hold2): bot median and worst; pro-in-seat median (P and record); winners' p25 / p50 / p75; search-best median
   where searched; fixtures failing; fixtures with a reported gap;
2. the failing fixtures of round K ranked by gap (H1 lives short, then H2 lives short, then H3 dollars short at
   the near horizon), with which test failed and the loadouts;
3. the pass rate, and the count of `sim_off` and no-P seats left out.

Per failing fixture, `fail/<fid>_r<K>.md`: three columns by tick within round K: the bot's decisions from the
decision log (tick, rule, how, row key, cost, cash, P(death) now / +1, the top three rows it had), the search's
best line, the pro in the seat's recorded actions; under them the three end snapshots and the hold results.

**Wall time on 8 cores** [all estimates; the only measured anchor is a whole fast-tier game at 40 s wall and
6,131 forks on 2 lab workers, `throughput.json` 2026-11-13, and ans-order whole games at up to 840 s,
OPEN_ISSUES 80]:

| | games (`run`, fast tier, 4 at a time) | search, all 232 | search, failing only (say 40) |
|---|---|---|---|
| round 1 | 5-10 min | 0.5-4 h, once for all versions | 5-40 min |
| round 3 | 10-20 min | 2.5-15 h | 25 min-2.5 h |
| round 5 | 20-40 min | 5-12 h | 50 min-2 h |

`ref` for 232 seats to round 6: about 5 min, once. The full tier (the live budget) about doubles the games
column; use the fast tier while fixing and the full tier to call a round perfect. The search over all fixtures
is an overnight job per round; day work is "failing only".

### 2.8 The scanner on rounds 1..k

`tools/scan.py` reads a game's decision log and per-tick rows (PLAN §5.0.1). In `wt/scan` it is still a probe
stub (39 lines, reads a log with `bloonsim.live.declog.iter_log`), so its interface is not known. What the
ladder guarantees it:

1. every ladder game keeps its decision log (`<fid>.jsonl.gz`, written by `row.ForecastSink`, the format the
   league's loss logs have) and the game is capped at T(K+2), so the log holds rounds 1..K+1 only;
2. beside it `<fid>.ladder.json`: the snapshots, round start ticks, hold results, the pro's and the bot's
   actions. The scanner's check "defence value and farm count against the recorded pro in that seat at the same
   tick" should read P's snapshots from here instead of rebuilding them;
3. the scanner is run over `ladder/<version>/<loadout>/r<K>/*.jsonl.gz` with a round filter <= K; its ranked
   class table is appended to `TABLE_r<K>.md`; each failing fixture's file gets the scanner's lines for that
   fixture and round. The scanner names the defect class; the search says what the right move was; the pro
   column shows what a human did.

Needed from the scanner's builder: a `--max-round K` filter and a directory input. If the scanner needs
per-tick rows that only the league row has, the ladder's `one` must write them too: open question 9.

### 2.9 Which version starts the ladder

The three are one line of descent: `ans-order` d950d889 -> `ans-all` (adds deep chains) -> `enact-fix`
f76536af -> `leak-gate` 01c50411 (OPEN_ISSUES 78-81).

**Start with `enact-fix` f76536af.** Reasons: it holds everything in ans-order (the only table-stack version
through the position stage, 39 of 60 ok against the champion's 38, OPEN_ISSUES 79) plus the fix of a real
enactment bug (a sale going through while its purchase was cancelled, then sold again), which can corrupt any
round in which a sell-funded row is chosen; a ladder on a version with that bug would report its symptoms as
play defects. It adds no untried early-round rule.

**`leak-gate` 01c50411 is the first challenger on the ladder, not the base.** Its three rules act exactly in
rounds 1-5 (C1 stops farms and eco while the expected leak is high; C5 holds the opening while tiers are owed),
C3's purchase and C5 never ran, and its builder saw C1 at value 5 block the economy from round 1 (OPEN_ISSUES
81). Whether it helps (DUEKGRF/0 lost 88 lives in round 4) or starves the opening is a rounds 1-5 question the
ladder answers in minutes; that is the first use of `ladder.py diff`.

`ans-order` is run once on rounds 1-3 beside them as the control: if enact-fix is worse than ans-order on any
early fixture, that is read before anything is fixed on top of it.

All three already have pinned worktrees (`wt/v-ans-order-d950d88-44136fa3`, `wt/v-enact-fix-f76536a-44136fa3`,
`wt/v-leak-gate-01c5041-44136fa3`).

---

## 3. Briefs for Opus, in build order

Rules for every brief: one worktree under `wt/` from main; code only; no league file edited
(`bloonsim/league/*.py`, `bloonsim/players/pro.py`, `tools/league.py` are read and imported, never changed);
no game run by the agent beyond the smoke check; one plain command per Bash call as CLAUDE.md lists; no agents,
no fork. The check is `tools/smoke.py` only. Each brief's own entry point must also start and exit 0 on
`--help`. If a step needs a decision this file does not make, stop and say so. List every never-run path in the
hand-back.

Layout for all: `tools/ladder.py` (argparse dispatcher only) and `tools/ladder_lib/` (`__init__.py`, one module
per brief). `tools/ladder.py` puts its own folder on `sys.path` AFTER the root that `venv_run.py` inserted, so
`import bloonsim` is the version's and `import ladder_lib` is main's.

### L1. Round-capped games and the round table against the pro in the seat

Worktree `wt/ladder`. Files: `tools/ladder.py`, `tools/ladder_lib/params.py`, `game.py`, `ref.py`, `table.py`.

1. `params.py`: `@dataclass(frozen=True) LadderParams` with every capital-letter name of §2.2 and its default;
   `out_dir(version_id, loadout, k)` = `league.paths.path("ladder", version_id, loadout, f"r{k}")`;
   `ref_dir()` = `paths.path("ladder", "_ref")`.
2. `game.py`:
   - `snapshot(ms, slot, gd) -> dict`: `{tick, round, lives, cash, income, towers: [[type, p1, p2, x, y]],
     farms, farm_tiers, def_value, farm_rate, sell_total, liquid}`. lives / cash / income / towers as
     `takeover.state_summary`; `def_value` = `reference.board_value`; `farm_rate` as `row.py:362`; `sell_total` =
     sum of `engine.towers.sale_proceeds` over the seat's towers of kind `tower`; `liquid` = cash + sell_total.
     For a seat with the lives offset, lives come from the `Sampler`'s `real_lives` (keep a `row.Sampler` fed
     every chunk for this only).
   - `drive_to_round(r, slots, target_round, bot_slot, bot_log, pro_log) -> bool`: `game._drive`'s loop, but
     `r.step(n, stop=StopWhen(round_reached=target_round))`, returning True when `r.stopped == "round"`; logs
     every submission of BOTH slots as `(apply tick, simulator round at submission, slot, action)`.
   - `run_ladder_game(fixture, version, tier, k, out_dir, loadout="own", hold_rounds=1) -> dict`: build exactly
     as `league.game.run_game` does up to `start_players` (`game.py:336-366`: gd, `match_config`, `ForecastSink`
     on `<out_dir>/<safe fid>.jsonl.gz`, `make_bot`, `make_opponent`, slots, lives offset, bind, start). Then
     for j = 1 .. k + hold_rounds: `drive_to_round(.., j+1, ..)`; at the stop take `snapshot` of both seats,
     store `fork.pool.dumps(r.state, gd)` as `<out_dir>/states/<safe fid>_T<j+1>.bin`. Stop early on `r.over` or
     at `cfg.max_ticks`. Always `sink.close()` (the log is kept), `close_bot`. Never raises: a failure is
     `crash` text in the result, as `run_game` does.
     Writes `<out_dir>/<safe fid>.ladder.json`: `{schema: "ladder-game/1", fid, version, tier, loadout,
     bot_towers, opp_towers, seed, round_ticks: {r: T(r)}, snaps: {j: {bot, opp}}, bot_actions, pro_actions
     (lists of [tick, round, type, what, a, b] via `league.game.action_row`), forks, wall_s, digest, crash}`.
     The hold test is L2; L1 leaves `hold: null`.
   - `main_one(argv)`: `--fid --version --round --tier --loadout --hold-rounds --out-root`; refuses to play
     unless `league.game.hash_seed_problem()` is None (same rule as `game.py:498-500`); resolves the fixture as
     `game.main` does (`game.py:502-508`) and the version with `league.game.resolve_version`.
   - `main_run(argv)`: `--version --round --procs (default 4) --tier (default fast) --loadout --fids --rerun
     --cap-s (default 300)`; fixtures = every `pool.schedule(pool)` entry of kind `pro_recorded`; one child per
     fixture: `version.game_cmd(<pinned worktree of the version, version.pinned_path>, <abs main
     tools/ladder.py>, "one", ...)` with `version.game_env()`, run through `takeover.run_procs`; skips fixtures
     whose `.ladder.json` exists unless `--rerun`; prints one line per finished game and the total wall time.
3. `ref.py`:
   - `run_ref(match_id, k_max, dataset) -> dict`: `validity.record_match_config` + two `game.make_opponent`
     players of kind `pro_recorded` (as `validity.run_match` builds mode `base`, `validity.py:404-417`), no
     lives offset, driven with `drive_to_round` for j = 1 .. k_max + 1, `snapshot` of both slots at each stop;
     also from the record for both slots: `record: {j: {lives, cash, income, tick}}` at the record's start of
     round j+1 (lives from `rec["lives"]`, cash / income from the last `rec["series"]` sample at or before it;
     read the series row shape in `trace/dataset.py:485-512` first), and the slot's recorded actions and sends
     by round (`rec["actions"]`, `rec["sends"]`). Writes `ref_dir()/<match_id>.json` (`schema: "ladder-ref/1"`).
     A slot whose towers are not all native: the match cannot be run; write the record part only with
     `sim: null` and the reason.
   - `main_ref(argv)`: `--k-max (default 6) --procs --matches`; one child per match.
4. `table.py`:
   - `judge_fixture(game, ref, ref_winners, params, k) -> dict` implementing §2.2 H1 and H3 only (H2 arrives
     with L2; print `hold: n/a`), with P = `ref["sim"]` of the pro-in-seat slot else `ref["record"]`, the
     `sim_off` rule of §2.1.5, and the winners' cells from `reference.load_reference()` for split
     `map:<map>` else `all`.
   - `main_table(argv)`: `--version --round --loadout`; writes and prints `TABLE_r<K>.md` as §2.7 items 1-3
     (search column empty).
5. Hand-back must state, from reading the code only: what the series rows look like; whether
   `StopWhen(round_reached)` leaves `r.tick` at T or T+1; whether `version.pinned_path` + an absolute script
   path works with `game_cmd`.

Output that proves it (run by the coordinator, not the agent): `ladder.py ref`, `ladder.py run --version
enact-fix-f76536a-44136fa3 --round 1`, `ladder.py table ... --round 1` = the first real round-1 table.

### L2. The hold test, the full verdict, the failing list and the per-fixture files

Same worktree after L1 is merged. Files: `tools/ladder_lib/hold.py`, edits to `game.py`, `ref.py`, `table.py`,
new `fail.py`, `diff.py`.

1. `hold.py`: `frozen_hold(base_rollout, gd, bot_slot, opp_slot, opp_actions, round_from, round_to, tick_cap)
   -> {lost, lost_sent, lost_natural, dead, end_tick}`: `c = base_rollout.clone()`; submit every opponent action
   whose logged round is in [round_from, round_to] at its tick (`c.submit(opp_slot, a, at_tick=t)`); step with
   `StopWhen(round_reached=round_to + 1, lives_below=<1 for the bot slot>)` up to `tick_cap`; lives lost from the
   seat's lives before and after; the sent / natural split from the clone's new `BLOON_LEAKED` events.
2. `game.py`: the clone must be taken at T(j+1) but the opponent's round-j+1 actions are only known once the
   main run has passed T(j+2): keep the clone (not stepped) at each stop, and run `frozen_hold` for round j
   after the stop at T(j+2) (and through j+2 when `hold_rounds` is 2). Store `hold: {j: {h1, h2}}`.
3. `ref.py`: the same for the pro-in-seat slot of run P (the other slot's logged actions are the opponent's).
4. `table.py`: add H2 and the `hold2` gap; the ranking of §2.7 item 2.
5. `fail.py`: `main_fail` (called by `table`): for each failing fixture write `fail/<fid>_r<K>.md` (§2.7): the
   bot's decisions of round K read from the decision log with `bloonsim.live.declog.iter_log` (fields as
   `archive/tools_2026-11-14/tables_log.py` prints them), the pro in the seat's recorded actions of round K from the ref file, an
   empty search column, the snapshots and holds.
6. `diff.py`: `main_diff` (§2.7).

### L3. The pro-loadout mode

Files: `tools/ladder_lib/loadout.py`, edit `game.py`.

`pro_loadout(fixture, gd) -> (towers, note)`: the other slot's `pool.record_towers(rec, slot)` with the
lottery tower removed (keep `players.pro.record_slot(rec, slot)["towers"]`); if any is in
`loadout.loadouts.MANUAL_AIM_TOWERS` or not in `fast.bridge.native_tower_types()`, return the bot's own
(`league.game.bot_towers_for`) with note `fallback: <tower>`. In `run_ladder_game` with `loadout == "pro"` the
bot's `Loadout` in the config is replaced before `new_state` (rebuild the `MatchConfig` with
`dataclasses.replace`); the note goes into the `.ladder.json`. Output dirs already carry the loadout.

### L4. The per-round search, one fixture and round

Worktree `wt/ladder-search`. Files: `tools/ladder_lib/atoms.py`, `search.py`.

1. `atoms.py`: `atoms(state, me, gd, loadout, rnd, pro_round_actions, params) -> list[Atom]`,
   `Atom(key, action, cost)`, exactly the seven groups of §2.3 "Atoms". Prices and legality only through
   `lab.answers.price_actions` (None = not offered). Spots: `answers._spot_env` for the env; `pro_spots`;
   coverage spots from the map side's `SpotPlanner` (`placement._place_planner`): take `score("coverage",
   range)`, mask with `valid(tower)`, walk it in descending order keeping spots that pass `is_free` and
   `can_place` and are 24 px from every kept spot, until `N_COVER`. If the planner's arrays cannot be turned
   into points with what the class exposes, stop and say so.
2. `search.py`:
   - `Node(rollout, line, parent_key)`; `expand(node, atoms, opp_actions, slice_end)`; `signature(rollout, me)`
     (`answers.board_signature` + send queue of both fields + cash rounded to 5 + income + lives);
   - `search_round(state_bytes, gd, me, opp_actions, loadout, j, forced_lines, P_snapshot, params) -> dict`
     as §2.3 "Search": slices, `ATOMS_PER_SLICE`, merge, exact dominance, `BEAM` with the defence-spend quarter
     and the forced lines, `FINALS`, `hold.frozen_hold` and the measure of §2.2 on the finalists. A fork's round
     end is its own: step each child with `StopWhen(round_reached=j+1)` and move it to the finished set when it
     stops.
   - the result of §2.3 "Output", including `exhaustive`, children forked, wall seconds, and the measured mean
     milliseconds per child.
   - `main_search_one(argv)`: `--fid --version --round --loadout`; reads the `.ladder.json` and the state file of
     T(j) (round 1: builds the tick-0 state as `run_ladder_game` does), writes `search/<fid>_r<j>.json`.
3. Hand-back: the measured cost per child is unknown until the coordinator runs one; say which parts never ran.

### L5. The search over fixtures, the cache, the table column, the defect file

Files: `tools/ladder_lib/search_run.py`, edits to `table.py`, `fail.py`.

`main_search`: `--version --round --fids | --failing --procs`; cache key of §2.3 "Cache" stored in
`ladder/_search/<key>.json`, a hit is copied; children through `takeover.run_procs` with `--cap-s 3600`.
`table.py`: the search-best column and the "decision defect" gap (bot against search-best by H1-H3).
`fail.py`: fill the search column; add a line per bot decision of the round that differs from the best line at
the same slice (the first differing action and the cash at that tick).

### L6. Defence drills

Worktree `wt/ladder-drills`. Files: `tools/ladder_lib/rushlib.py`, `drill_def.py`.

1. `rushlib.py`: `build_library(pool, dataset) -> dict` (§2.4 "Where rushes come from"): for every pool record
   (records dataset through `paths.records_dataset`), `dataset_tables.rush_events(rec)` and the per-round send
   lists from `rec["sends"]`; offsets from `players.pro.record_round_starts(rec)`; the merge rule of §2.4;
   written to `ladder/_ref/rush_library.json`. `main_rushlib`.
2. `drill_def.py`:
   - `threats(state, gd, bot, opp, k, library, params) -> list[Threat]`: the library entries of round k+1 with
     class A / B by the budget rule of §2.4, plus `rush.enumerate.enumerate_rushes(state, opp, gd,
     funding)` rows (tiers L0 and L1 only) at the three offsets; `Threat(key, source, klass, cls, sends:
     [(offset, SendBloons)], boost_offset, cost, grant)`.
   - `play_threat(base, threat, defence_actions) -> {lost, dead}` on a clone (opponent sends submitted, grant
     applied by raising his cash at the needed tick, our defence actions submitted at their offsets, bot
     otherwise frozen), window = to the start of round k+2 or the last send + `RUSH_WINDOW_TICKS`, whichever is
     later.
   - `cheapest_defence(base, threat, atoms, params)`: baseline, frozen, then sequences by cost up to
     `DRILL_DEPTH`, pre and react timings, the monotone skip with `MONO_CHECK`.
   - `DrillOpponent` (a `players.base` player that submits a threat's sends at their ticks and nothing else)
     and `score_bot(...)`: the live bot from the stored state against it, scored as §2.4.
   - `main_drills_def`: per position `drills_def.json`, and the table of §2.4 "Output" appended to
     `TABLE_r<K>.md`.

### L7. Attack drills

Files: `tools/ladder_lib/drill_att.py`.

1. `JoinedReacting`: `ReactingProPlayer` joined at a tick: the `reset` / `_bind_board` / `act` additions of
   `takeover.TakeoverProPlayer` (`takeover.py:835-892`) applied to the reacting class (a subclass with both
   behaviours; do not edit either parent). `strongest` by constructor flag.
2. `self_check(position)`: the joined reacting seat from T(k+1) with the bot frozen and no rush, to T(k+2): his
   snapshot must equal the main run's at T(k+2) within the fidelity tolerances; a position that fails is left
   out and counted.
3. `attack_search(position, params)`: §2.5 "Our sends" and "Search bound": groups, bisection on count under
   strongest, the confirm under reacting, the recorded opponent for the report column; each run = stored state
   loaded, a fresh opponent player, our sends submitted, driven to the window end.
4. `score_bot`: the live bot through round k+1 against reacting; `kill missed` / `failed send` / `ok`.
5. `main_drills_att`: per position `drills_att.json`; the table of §2.5; every table of a band outside
   `scoring.trusted_bands` (as `pool.apply_validity` reads it, `pool.py:329-343`) headed "untrusted band".

### L8. Baking and the lookup in the core

Worktree `wt/baked` (this one changes the bot: it is a challenger, submitted to the league as usual and judged
first by the ladder).

1. `tools/ladder_lib/bake.py`: `bake(version, k, holdout) -> dict` builds the three tables of §2.6 from the
   drill files; spots stored as (route kind, fraction, offset) through `maps_ai.probook.route_coords` and
   restored with `mirror_point` (`placement.py:579-591`) so an entry made on one side serves the other;
   `--holdout` builds from even-sha1 matches and prints the odd ones' hit rate by back-off level.
   Writes `bloonsim/decision_core/baked/round_<k>.json`.
2. `bloonsim/decision_core/baked.py`: `load(round)`, `lookup_answers(round, map, rush_class, board, cash) ->
   (rows, level)`, `lookup_kills(...)`, `need(round, map, his_budget)`, the back-off of §2.6 with
   `BAKED_MIN_N`.
3. `bloonsim/lab/defence.py`: where answer rows are queued (`_submit_answers`, `defence.py:810`), when
   `use_baked` is on, the looked-up rows for the worst threat's class are queued first at
   `PRIO_ANSWER_URGENT`, at most `baked_rows_max`, each marked `baked: <level>` in its row so the decision log
   shows it. `bloonsim/lab/offence.py`: the same for kill rows.
4. `bloonsim/decision_core/rules.py`: new `RuleCoreV2` fields `use_baked: bool = False`, `baked_rows_max: int =
   3`, `defence_need_by_round: tuple[tuple[int, float], ...] = ()` (empty: R3 keeps `defence_floor_share`);
   R3 reads the by-round value when present. No other rule changes.
5. The decision log must show, per decision, the baked rows offered and whether their forks passed.
6. Binding (§2.6.1): no code path may submit an action taken from a baked file; a baked row is a queue entry
   only and is chosen only through the existing rule on rows forked at the current root. Build exactly:
   - `RuleCoreV2` fields `baked_fork_share: float = 0.34`, `min_alt_rows: int = 2`, `near_rbe: float = 0.25`,
     `near_board: float = 0.25` (all read from `params["core"]`); `baked_fork_share` 0 = off;
   - `baked.near(entry, state, me, threat) -> (bool, reason)` implementing §2.6.1 item 4's six tests, and
     `baked.contradicted(entry, row) -> bool`;
   - the budget split of §2.6.1 item 2 where the league counts forks (`league/bots.step_forks` is league code
     and is NOT edited: the split is done by the priorities and a per-decision counter inside the lab's own
     queueing, `lab/defence.py` / `lab/offence.py`; if it cannot be done without editing `bots.py`, stop and say
     so);
   - `todrill` records: a callback on the player (`on_todrill(record)`), default none; `ladder one` installs one
     that appends to `ladder/_todrill.jsonl` with the state bytes;
   - `bake.py`: folds by `int(sha1(match_id)[:8], 16) % 5`, fold 0 never read for tables or fitted values; the
     fitted tables of §2.6.1 item 3 (life price by round, need by round and budget, kill ratio by round) written
     into the same `round_<k>.json` under `fitted`; `near_rbe` / `near_board` set as item 4's last sentence says;
   - `ladder.py drills --set drilled|heldout_rush|heldout_pos` and `--from-todrill`, and the per-set table of
     §2.6.1 item 5 (extends L6 / L7's `score_bot`).

### Order and what each unlocks

L1 (round-1 table) -> L2 (verdict, fail list) -> L3 (pro loadout) -> L4, L5 (search) -> L6 (defence drills) ->
L7 (attack drills) -> L8 (baking). L3 can be built beside L2; L6's `rushlib.py` beside L4. Nothing in round 2
is worked on until round 1 has all three parts and its baked file.

---

## 4. Doubts, and what could not be determined

1. **No number here was measured.** Round lengths in ticks, the starting cash and income, the cost of a 60-tick
   child fork, the wall time of a capped game, the number of threats a position has: all estimates. L1's first
   run and L4's first single search replace them.
2. **Round end is not a common clock** (1.1.2). The clock correction in H3 is my choice; the alternative is to
   compare at the pro's boundary tick by playing the bot's run on to that tick. Owner or coordinator to confirm.
3. **The frozen hold is stricter than what the pro faced** (he bought defence during round k+1). It is used
   only relative to the pro's own frozen hold in run P, never as an absolute. Where P is missing (no native
   loadout, or `sim_off`), H2 has no reference and is reported, not failed.
4. **Run P is the simulator's pro, not the real one.** Rounds 1-5 are where validity agrees best (survive
   agreement 1.00 in the first band, OPEN_ISSUES 37), but the per-round cash and income agreement of P with the
   record in rounds 1-5 was not read. `sim_off` guards it; how many seats it removes is unknown.
5. **The opponent's actions in forks are a replayed log**, valid while his own field evolves as in the main
   run. A fork in which the bot sends him more or fewer bloons changes his lives, not his purchases (the
   recorded seat is open loop), but his cash-short deferrals (`players/pro.py` rule b) are frozen as they
   happened in the main run. Small in rounds 1-5; not checked.
6. **Search pruning.** Beyond exact dominance the beam ranks by lives then near-horizon wealth, with a quarter
   kept for high defence spend. That ranking is a heuristic inside the search (never in the bot); when
   `exhaustive` is false the "best" is a lower bound on the best. The quarter is a guess.
7. **Spot lists.** Whether `SpotPlanner` exposes enough to list the top coverage spots as points was not read
   line by line (`placement.py:199-430`); L4 stops if not. HUD dead zones the real client refuses are unknown
   to the simulator (OPEN_ISSUES 27): a search-best spot may be unplaceable live.
8. **Monotone-in-count** for both drill kinds is an assumption with a 5 % check, not a fact.
9. **The scanner's interface is unknown** (`wt/scan/tools/scan.py` is a 39-line probe today). Whether it needs
   the league's per-game row (`league-game/2`) in addition to the decision log decides whether `ladder one` must
   also write one.
10. **The reacting seat joined mid-game has never existed** (L7.1); its self-check is the gate. Attack-drill
    kills are trusted in rounds 1-5 only, and the core does not attack before round 6, so part (c) for rounds
    1-5 measures one parameter (`min_attack_round`) and whatever kills exist that early.
11. **Drill opponents are not pro seats.** A transplanted rush is a pro's sends on a position he never saw; an
    enumerated send is synthetic. PLAN §5.A.7 allows this for training and scoring; no drill result may enter a
    verdict. The risk is baking defence against rushes no pro would send from that position; class B and the
    `n` records count on each library entry are the guard, and the `need` table uses class A only.
12. **Baked spots across maps.** Entries are keyed by map first; the `any` level carries spots as route
    fractions, which may not be legal or good on another map. The run-time fork catches illegal and useless
    ones; the hold-out table will show whether the `any` level is worth keeping.
13. **Version drift.** Main's `tools/ladder_lib` imports the version's `bloonsim.league.game`,
    `bloonsim.league.bots`, `bloonsim.league.validity`, `takeover`. The three candidate versions branch from
    recent main, so the names used exist there; that was not checked in each pinned worktree.
14. **Hash seed.** Child games need `PYTHONHASHSEED=0` in effect (`game.py:452-461`); `ladder one` must be
    started through `version.game_cmd` / `game_env`, never with `python3 -I`. The coordinator's allowed command
    shape uses `-I`, so `ladder run` (the parent) is what the coordinator starts, and it starts the children.
15. **Not read:** `bloonsim/decision/` (untracked folder on main), `league/scorecard.py` beyond its role,
    `lab/defence.py` beyond the lines cited, the bodies of `enumerate_rushes` and `KillFinder`, the starting
    rules values, `loadout.loadouts.best_for_map` (so whether the bot's loadouts contain a farm on each map is
    unknown; where they do not, `farm_rate` dominance fails by construction and H3 falls to the priced test).
17. **The fork-budget split** (§2.6.1 item 2) has to be made inside the labs' queueing because the fork counter
    (`league/bots.step_forks`) is league code. Whether the scheduler's priorities can enforce "at most a third to
    baked rows, the rest in the old order" without touching it was not read (`lab/scheduler.py`); L8 stops if
    not. The share 0.34 and `min_alt_rows` 2 are starting values for the tuner, not findings.
18. **Held-out size.** Fold 0 is about 46 seats; per map that is a handful, so the held-out defect rate will be
    noisy per map and should be read over all maps. With 232 seats the `any`-level tables and the fitted prices
    carry most of the generalisation; whether they are good enough is exactly what the held-out sets measure.
19. **Live `_todrill` records** need the live loop's position record to be loadable as a fork state offline; not
    checked.
16. **A lottery seat** (the pro plays four towers): the pro-loadout mode drops his lottery tower, so his
    recorded actions on that tower are not legal candidates; counted, not solved.
