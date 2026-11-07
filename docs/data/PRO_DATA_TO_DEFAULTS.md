# From recorded pro matches to the bot's defaults (design, 2026-10-25)

User demand (verbatim): "you were supposed to pull default strategies / placements from pro level play".

Two corrections from the user folded in the same day: **the loadout is per map and data-driven from the recorded
top players** (section 1A, branch B0), and **the data source is matches of top-100 leaderboard players only**, each
trace tagged with the player name and leaderboard rank by the auto-recorder's session log (section 1.3; medals are
not used anywhere).

Today champion 0's defaults are hand-built: the loadout is one fixed Bloonchipper / BananaFarm / MonkeyApprentice on
every map (`bloonsim/players/strategies/meta.json:30`, "loadout rank 1" `meta.json:3`), the spot book is a
path-coverage formula (`bloonsim/maps_ai/spots.py`, `book.json`), the simulated-damage book is opt-in
(`maps_ai/simscore.py`, `book_sim.json`, behaviour `behaviours/place_sim.json`), the lines are the hand-written
`meta` strategy plus two searched lines
(`bloonsim/players/opponents/meta.json`, `bloonsim/loadout/plans/{park,the_rift}.json`), and the opponent model's
priors are defaults (`bloonsim/opponent/bounds.json:61-63`: `"fit": {"source": "defaults (no recorded Assault / Boosts
Only match yet)"}`). The real-match pipeline exists (ROADMAP D5, `docs/ROADMAP.md:871-893`) and is read today only by
the kill finder's defender delay (`bloonsim/fork/killfinder.py:109-115`) and the anytime loop's threat order
(`decision/player.py:2644-2658`, `verdicts.py:430-437`, both deleted 2026-11-06), both only when a `SearchPlayer.priors` object is
attached (`player.py:196-198`); no default behaviour attaches one, and no book or line comes from the data.

This document designs the path from recorded matches to **champion-candidate defaults**: a pro spot book
(`book_pro.json`), pro opening lines (`loadout/plans/pro/<map>.json`), and fitted opponent priors, each validated
against held-out matches, then one paired evaluation (pro defaults vs today's defaults) run by the coordinator
(`docs/AGENT_RULES.md` §1). Recording itself (the Battles TV auto-recorder) is another agent's design
(`docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`) and is not covered here.

One rule shapes everything below: `behaviour/behaviours/default.json` is champion 0 and is never edited
(`bloonsim/train/behaviours.py:15-17, 40, 96-97`). "Default" therefore means: a new behaviour file written with
`write_behaviour` (`train/behaviours.py:88-107`) that names the pro book, the pro plans directory and the fitted
preset, evaluated once against champion 0 in a paired run, and registered in `decision/champions.json` when it wins
(`decision/champions.py:34, 65, 171`; both archived at `archive/orphans/bloonsim/decision/`). Nothing here edits `default.json`, `book.json` or `meta.json`.

## 0. Findings in one screen

1. **The extractor already records what placements and openings need, except the cash at each purchase.** Every
   `PlaceTower` has tower type, side-local position, trace tick, round and ticks since the round start
   (`bloonsim/trace/dataset.py:413-425`); every `UpgradeTower` has path, tier, running tiers and the upgrade name
   (`dataset.py:426-434`); `SetTargeting` has the mode and the tower's type (`dataset.py:416-420, 455-456`); the
   match result has final lives, round, winner and leader (`dataset.py:493-502`). Missing: `cash_before` /
   `income_before` on actions (sends have them, `dataset.py:344-346, 485-487`; actions do not), and any player
   identity or rank (section 1.3).
2. **The three traces hold 34 default-rules placements on 2 maps (4 sides) by 10 tower types, 1 of which the bot's
   loadout places as a defence tower** (one Monkey Apprentice; zero Bloonchippers). Ten Banana Farms, four
   `SetTargeting` events (one player), no winner (all three ended at `trace_end`), no rank information. The swamp
   trace is Speed Bananza (187 placements, farm / Heli / Ace / Super Monkey spam) and is never pooled with the default
   economy (`bloonsim/trace/dataset_tables.py:3-5, 89-90`). Section 1.2 lists every placement.
3. **The loadout is a default too, and it is per map (decided).** Pro openings are per loadout (Ninja / Farm /
   Boomerang, Glue / Farm / Dartling, Apprentice / Farm / Glue + Heli, Ninja / Tack / Glue / Mortar in these traces);
   the bot plays one loadout, Chipper / Farm / Apprentice, on every map (`meta.json:30`; `arena.py:70-72, 84-87`;
   `eval/harness.py:403-407, 430-431`). Section 1A makes the loadout a per-map table from the recorded top-100
   players (frequency x result), the book / lines / priors follow it, and the native engine's per-tier compile
   verdicts gate which table entries are playable (today: every loadout tower at every tier, `tests/fast/
   sweep_verdicts.json`).
4. **Every output plugs into an existing hook**: the book through `spot_rank.book` (`bloonsim/behaviour/spec.py:
   356-364, 397-398`; `bloonsim/players/scripted.py:1243-1269`), the lines through `plans.suffix`
   (`decision/player.py:200-217`, deleted; `planner.Planner.line_for`, `planner.py:1103-1112`, archived at
   `archive/eval_harness/`), the priors through
   `OpponentCashModel.from_priors` / `cash_model fit --write` (`bloonsim/opponent/cash_model.py:197-230, 613-651`) and
   `SearchPlayer.priors`. The work is extraction, clustering, generalisation and validation, not new wiring.
5. **Rules mismatch**: Battles TV is `Arena` + `FreePowerups` (section 1.2: every trace's `rules` list), the target is
   `Assault` + `FreePowerups_BoostsOnly` (`bloonsim/constants.py:209-210`). Placements, tower choice and opening
   order transfer; cash curves, send timing with Economy powers, and the rush-size fit need corrections or private
   Assault matches (section 5).

## 1. Inventory

### 1.1 What the dataset extracts per match

Source: `bloonsim/trace/dataset.py` (one record per trace, schema in the module docstring, lines 18-39),
`bloonsim/trace/dataset_tables.py` (tables and priors), `tools/build_dataset.py` (CLI). The dataset directory
`game_data/datasets/real_matches/` is git-ignored and **does not exist in this checkout yet** (`ls` 2026-10-25); the
three traces were read for this document with `dataset.extract` directly (7 s mine, 8 s park, 39 s swamp).

| Field | What | Where |
|---|---|---|
| `map`, `sides`, `mode`, `ruleset`, `rules` | map name (bloon-path fit when the trace has none), `("left","right")` per slot, mode / ruleset resolved from the recorded rule files | `dataset.py:173-180, 215-218, 530-531`; `bloonsim/trace/setup.py:71-77, 378-437` |
| `players[slot]` | `side`, tower loadout (3, or 4 with the lottery tower), powers | `dataset.py:520-525` |
| `actions[]` (decisions) | every `PlaceTower` (`tower` = placement ordinal, `tower_type`, `x`, `y` side-local, `tick`, `r`, `dt`), `UpgradeTower` (`tower`, `tower_type`, `path`, `tier`, `tiers`, `upgrade` name), `SellTower` (`sacrificed` flag), `SetTargeting` (`mode`), `UseAbility`, `TowerCommand`, `SendBloons` (`bloonset`, `camo`, `regen`, `bloon`, `count`, `cost`, `eco`), `ActivatePower` (`power`, `category`, `x`/`y`, `tracker_only`), `WithdrawBank` | `dataset.py:74-75, 390-465` |
| `counts[slot][round]` | per-round counts of `CollectAt`, `HoverCollect`, `SetAimPoint`, `SetCursor` | `dataset.py:76-77, 407-410` |
| `sends[]` | every wave seen in the receiver's queue: sender stamp, `r`, `dt`, bloonset, cost, eco, arrival / head / end ticks, **`cash_before` / `income_before` of the sender** | `dataset.py:304-318, 333-347, 468-490` |
| `rounds[]`, `round_state[slot][round]` | round start tick per field; cash, income, lives, `board_spent`, towers, farms at each round start | `dataset.py:288-299, 536-538` |
| `series[slot]` | `[tick, cash, income, lives]` every 60 ticks plus round starts | `dataset.py:72, 300-301` |
| `lives[slot]` | every lives change | `dataset.py:280-282` |
| `result` | `final_lives`, `final_round`, `winner` (slot whose opponent reached 0, else None), `ended` (`lives` / `trace_end`), `leader` | `dataset.py:493-502` |
| `kind` | `battles_tv` (spectating) / `private` / `sandbox` / `training` / `offline` | `dataset.py:351-361` |

Coordinates: a trace records game screen coordinates; the deriver maps them to the sim's side-local 240x320 px of
each field through the CMap rect of that slot (`bloonsim/trace/diff.py:703-718`; `bloonsim/trace/inputs.py:1643-1647`),
so `actions[].x/y` are in the same frame as `PlaceTower.x/y` in play (`bloonsim/match/actions.py:3-4, 15-19`) and as
`book.json` spots (`bloonsim/maps_ai/book.py:7-12`).

Derived tables (`dataset_tables.build_tables`, lines 425-454; all grouped by `mode/ruleset`, human kinds only,
`dataset_tables.py:82, 89-90, 429`):

| Table | Content | Lines |
|---|---|---|
| `openings[map]` | per player the first `OPENING_N` = 5 placements (tower, x, y, tick, r, dt), the upgrades on those towers before round `OPENING_ROUNDS` = 6, opening key = first three tower types, farms by round | `dataset_tables.py:64-65, 307-337` |
| `rushes` | rush events (clusters of sends with gaps <= 180 ticks costing >= max($250, 1 x income)): family, composition, `cash_before`, `income_before`, bank-up (`payouts_since_eco_send`, `bank_rate`), defender's lives before / after, response, reaction delay | `dataset_tables.py:53-56, 146-227` |
| `send_timing[map][round]` | sends per sender-round, `dt` quantiles of all sends and of the first send, spacing, bloonsets, camo / regrow / boosted fractions, cost per sender-round | `dataset_tables.py:259-304` |
| `eco[map][round]`, `farms`, `powers`, `reaction` | round-start economy, farm usage, power uses, reaction delays | `dataset_tables.py:340-421, 441-452` |
| priors: `rush_rate` cells, `rush_size` (`cash_over_income`, `bank_payouts`, `bank_rate`), `reaction_delay`, `opening_clusters[map]` = smoothed opening-key frequencies | `dataset_tables.py:469-528` |

Reader: `OpponentPriors.p_rush(round, income, cash)` with back-off over round / income / cash buckets,
`reaction_delay(q)`, `opening_frequencies(map)` (`dataset_tables.py:545-609`).

### 1.2 What the three traces contain

Read through `dataset.extract` on 2026-10-25 (scratch script, no dataset written). Positions are side-local px;
`r` = the player's round, `dt` = ticks after the round start; "final" = the tower's tiers at the trace end.

**mine, Arena / Default, both players `Default/Default.mode, Difficulty/Medium.mode, Modes/Arena.mode,
Modes/FreePowerups.mode`**, 19 rounds, 21 249 ticks, result lives 65 / 47, `ended = trace_end`, `winner = None`,
`leader = 0`. 11 placements, 41 upgrades, 180 sends, 15 rush events, 0 `SetTargeting`.

| slot / side | loadout (powers) | placements (ordinal, round, tower, position, final tiers) |
|---|---|---|
| 0 left | MonkeyApprentice, BananaFarm, GlueGunner, HeliPilot (4 = lottery slot) (TowerPower_Boost, TrackPower_RedHotSpikes, BloonPower_Boost) | #0 r1 dt231 MonkeyApprentice (66.2, 202.2) 2/4; #1 r2 BananaFarm (20.0, 299.1) 2/0; #2 r7 GlueGunner (83.6, 168.1) 2/2; #3 r9 HeliPilot (199.5, 298.2) 2/2; #4 r12 BananaFarm (60.1, 299.9) sold; #5 r13 BananaFarm (100.6, 299.6) sold |
| 1 right | NinjaMonkey, TackTower, GlueGunner, MortarTower (TowerPower_RangeBoost, SabotagePower_Slow, EconomyPower_SaltedWounds) | #0 r1 dt144 NinjaMonkey (111.5, 118.9) 3/1; #1 r8 GlueGunner (149.8, 159.0) sold; #2 r10 TackTower (193.2, 112.7) sold; #3 r14 MortarTower (108.2, 255.6) sold; #4 r18 TackTower (176.9, 99.2) 0/4 |

Openings: left `MonkeyApprentice > BananaFarm > GlueGunner` (upgrades before r6: Intense Magic r2, Lightning Bolt
r3, Fireball r4, More Bananas r4, Monkey Sense r5); right `NinjaMonkey > GlueGunner > TackTower` (Ninja Discipline
r1, Sharp Shurikens r2, Double Shot r3, Seeking Shuriken r3; one tower held to round 8). Round-start cash of the
right player: 600, 1278, 655, 939, 1522, 1794, 2897 at rounds 2-8 (one 800-dollar Ninja, then eco).

**park, Arena / Default**, 20 rounds, 23 251 ticks, result lives 139 / 1, `trace_end`, `leader = 0`. 23 placements,
67 upgrades, 292 sends, 13 rush events, 4 `SetTargeting`, 8 powers.

| slot / side | loadout (powers) | placements |
|---|---|---|
| 0 left | NinjaMonkey, BananaFarm, BoomerangThrower (EconomyPower_DualEcoBoost, TowerPower_DamageBoost, TrackPower_MonkeyAcid) | #0 r1 dt462 BananaFarm (213.1, 235.4) sold; #1 r1 dt1135 NinjaMonkey (124.9, 194.4) 4/2; #2 r5 MonkeyFarmer (162.8, 232.3) sold; #3 r5 BananaFarm (206.3, 279.6) sold; #4 r8 dt292 BoomerangThrower (116.9, 168.9) 4/2; #5 r8 BananaFarm (160.0, 285.5) sold; #6 r9 MonkeyFarmer (166.9, 232.8); #7 r11 BananaFarm (77.5, 192.7) 2/4 (bank); #8 r17 BananaFarm (210.9, 236.0) 2/0 |
| 1 right | GlueGunner, BananaFarm, DartlingGun (TowerPower_DamageBoost, TrackPower_LightningBolts, EconomyPower_DualEcoBoost) | #0 r0 dt-63 MonkeyFarmer (73.9, 83.0); #1 r1 BananaFarm (28.7, 75.5) sold; #2 r2 dt936 DartlingGun (22.7, 220.2) 2/1; #3 r5 BananaFarm (85.0, 37.1) sold; #4 r6 DartlingGun (15.2, 248.1) 2/1; #5 r8 BananaFarm (22.8, 21.9) sold; #6 r9 BananaFarm (106.4, 143.3) 2/4; #7 r10 GlueGunner (93.4, 82.5) 2/3, targeting Strong at r11; #8 r12 DartlingGun (55.6, 305.8) sold; #9 r14 GlueGunner (106.7, 256.1) 2/2, targeting Strong / Close / Strong at r14; #10 r14 DartlingGun (136.3, 12.5) 2/1; #11 r17 BananaFarm (28.8, 77.4) 2/4; #12 r19 BananaFarm (20.3, 32.3); #13 r19 DartlingGun (13.6, 273.3) |

Openings: left `BananaFarm > NinjaMonkey > MonkeyFarmer` (More Bananas r2, Ninja Discipline r2, Sharp Shurikens r2,
Banana Plantation r4, Seeking Shuriken r4, Double Shot r4); right `MonkeyFarmer > BananaFarm > DartlingGun` (More
Bananas r1, Powerful Darts r3, Banana Plantation r5). The right player lost 150 -> 60 lives by round 8 and 1 by the
end (both Default-rules matches were decided by rushes, not by the trace's last round).

**swamp, Arena / Speed_Bananza** (`rules` + `Modes/Speed.mode, Modes/Bananza.mode`), 34 rounds, 33 627 ticks, lives
14 / 59, `leader = 1`. 187 placements (97 / 90), 802 upgrades, 131 sells, 163 sends, 10 rush events, 1
`SetTargeting`. Loadouts MonkeyAce / BananaFarm / HeliPilot vs NinjaMonkey / BananaFarm / SuperMonkey, both with
RedHotSpikes / TowerBoost / BloonBoost. Openings are farm and Monkey Farmer spam before round 1 (`r0`, `dt < 0`) and
dozens of 0/4 Heli placements sold within the round. Separate group; no placement from it enters a default-rules
book or line.

**Totals usable for defaults (Arena / Default group): 34 placements, 4 sides of 2 maps, 10 tower types.** Of the
bot's loadout (`meta.json:30`): MonkeyApprentice 1 placement (mine left, (66.2, 202.2)), BananaFarm 10 (6 sold),
Bloonchipper 0. Targeting: 4 events, all Glue Gunner, one player. Winner: none (RUNBOOK §10 item 4 asks for matches
watched to the end, `docs/ground_truth/RUNBOOK.md:551-552`). Rank: no field in the trace and no session log for
these three recordings, so their players are unranked (section 1.3) and the three traces are test fixtures, not pro
data. The design is for the tens-to-hundreds of top-100 matches the auto-recorder will bring.

### 1.3 What is missing

**Leaderboard rank from the session log.** The trace itself carries no player identity: the header has `format,
version, game, uuid, pid, unix_time, slide, every, frame_semantics, match{index, local_slot, spectating,
live_online}` (read 2026-10-25); the `match` record is slots, screen size, rects and vtables
(`bloonsim/trace/format.py:110-112`); the `setup` record is slot, side, mode, difficulty, map, rules, towers, powers
(`format.py:115-116`, decoded `reader.py:76-90`). The identity comes from the **auto-recorder's session log**
(`docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`): for each recorded trace, per slot, the player name and the
leaderboard rank at recording time (the recorder watches only top-100 leaderboard players' matches). Medals are not
used anywhere. The join:

* key = `match_id` (the trace file stem, `dataset.py:528`) -> slot (0 / 1 as the recorder's `setup.slot`) -> `{name,
  rank, date}` (the leaderboard date is the session date);
* `dataset.ingest` (`dataset.py:608-613`) reads the session log next to the trace (`human_traces` already walks
  `battles_tv/` and `private/`, `dataset.py:110-118`) and writes `players[slot].name`, `players[slot].rank`,
  `players[slot].rank_date` into the record (`dataset.py:520-525`; `SCHEMA_VERSION` 2, `dataset.py:64-67`) and the
  rank into the manifest entry (`dataset.py:597-603`), so `--check` can report rank coverage; a trace without a log
  entry gets `rank = None`;
* every pro table and prior filters on `rank is not None and rank <= 100` (`build_tables`, `dataset_tables.py:
  427-430`, gets a `rank_max` parameter next to `HUMAN_KINDS`; the record is kept either way, so a private match
  against the user's own second account, rank None, feeds the Assault economy group of section 5 explicitly by
  `kind == "private"`, never the pro book).

"Pro" therefore means a top-100 leaderboard player at recording time. The three existing traces predate the session
log: their players are unranked (`rank = None`) and enter no pro table once the filter exists; they stay the unit-test
fixtures.

**Placements.** Present: tower type, side-local position, map, side, round, dt, the tower's later upgrades (so the
tier stage at every later round is known), sold or kept, and the final tiers. Missing: (a) `cash_before` /
`income_before` on the `PlaceTower` / `UpgradeTower` action (the state scan has it, `dataset.py:320-326`, but
`_decisions` does not write it); (b) the tower's targeting mode as a property of the placement (today a separate
`SetTargeting` action with `tower` ordinal and `mode`, `dataset.py:455-456`; the frame also records `target_mode` per
tower, `format.py:132-134`, which the deriver reads but the record does not keep per tower); (c) a per-placement
outcome: did this tower stand at the end, was it sold within N rounds (sells are recorded, `dataset.py:452-454`, so
this is a derivation, not a capture gap); (d) the win weight. (a)-(d) are `EXTRACTOR_VERSION` 2 work in `_decisions`
and a new `placements` table in `dataset_tables` (branch `pro-extract`, section 7).

**Placement weight.** Derivable, not a capture gap: `result.winner` (`dataset.py:493-502`) and the rank filter above.

**Openings.** Present: first 5 placements with round / dt, their upgrades before round 6, the opening key (first three
types), `round_state` cash per round start. Missing: (a) the **merged purchase sequence** (place and upgrade
interleaved in purchase order, as a `BuildStep` list is, `bloonsim/players/scripted.py:78-98`); today's `openings[]`
separates placements from upgrades and caps both; (b) cash and income at each purchase (the line's `min_cash` gate,
`bloonsim/loadout/lines.py:63-66, 348-357`); (c) the eco behaviour alongside the build (which sends, from which
round, how much cash kept back: the `EcoWindow` fields, `lines.py:52-58`); `send_timing` and `eco[map][round]` have
the aggregate, not the per-player sequence; (d) N beyond 5 placements (a line runs to round 22+; `meta.json` has 44+
steps). All derivable from `actions` + `series` + `sends` once (a) of the placements gap lands.

## 1A. The loadout is per map and comes from the recorded top players (decided 2026-10-25)

User: "have you been using just one loadout for all maps??? different loadouts are better for different maps". Yes:
one loadout on every map, fixed by the strategy file. This section replaces that with a per-map loadout table from
the recorded top-100 players; the book, the lines and the priors of sections 2-4 are then built per map for that
map's loadout.

**Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §7.6).** The table's support is thin: 528 players over 49 maps, the top row has 1
game on 8 maps and 2 on 19, and the two per-side splits (interchange, snowy_castle) rest on right-side top rows of
2 games and produced the side-1 cells that went 0-12 in `results/pro_paired_2026-11-01.md`. Plan: a per-map row
is played only with `n >= 10` (below that the pooled row, today Farm + Dartling + Glue, 60 players); no per-side
split until both sides' top rows have real support (`split_top_min_n`); per-map rows below the threshold are
reports, not play. The games counted are filtered to normal-rules games and exclude special-rules (boss-round) matches (owner decision 2026-11-01, ROADMAP
decisions log; the boss exclusion is the coordinator's reading of it, to confirm). (The `min_n` = 10 rule supersedes the `min_n` = 5 of §1A.2 and the 2026-11-01
note in §8 that said not to raise it: the review's reading is that a 1-2 game row is not a loadout choice.)

### 1A.1 Where the fixed loadout lives today

* The loadout is a property of the **scripted strategy**, not of the map: `ScriptConfig.towers` from the strategy
  JSON (`meta.json:30` Bloonchipper / BananaFarm / MonkeyApprentice; `bank_farmer.json:11` and
  `checkpoint_banker.json:10` the same; `easy.json:12` DartMonkey / TackTower / BananaFarm).
* The decision player inherits it: `SearchConfig.base = "meta"` (`bloonsim/behaviour/config.py:34`) ->
  `Planner(fallback=self.scfg.base)` (`player.py:215-217`) -> `Line.towers = base.towers` (`lines.py:116-118`) ->
  `set_line` makes `cfg = line.to_config()` (`lines.py:286-291`); a stored line's `base.towers` is the meta loadout
  (`plans/park.json`). The planner's `evaluate_lines` builds the match from `p.cfg.towers` (`planner.py:571-572`).
* The match setup takes the loadout **from the player, whatever the map**: `arena.loadout_towers(player) =
  cfg.towers` -> `MatchConfig(loadouts=...)` (`decision/arena.py:70-72, 84-87`, archived at `archive/eval_harness/`; `latency.py:40-49`, deleted); the
  harness `build_jobs` draws the map per game (`eval/harness.py:413`) but takes the towers from
  `eval.players.loadout(spec)` = the strategy's tower list, cached by the player params alone
  (`harness.py:403-407, 430-431`; `eval/players.py:463-470`). `Loadout(towers, powers)` is three towers (+1 with the
  lottery) (`bloonsim/match/config.py:17-19`).
* The player sees its loadout as `MatchInfo.my_towers` (`bloonsim/players/base.py:24`) and builds its knowledge for
  `cfg.towers + info.my_towers` (`scripted.py:740-742`); the finders fork **the side's loadout from the state**
  (`killfinder.py:380-383`, `counters.py:279, 342`, `reactions.py:208`), so they already follow any loadout.
* Live: `LiveContext.config.loadouts` is read from memory, `setup.towers` of both slots (`bloonsim/live/importer.py:
  82-83`; `live/memstate.py:73-74`): the lobby's actual pick. Nothing in `bloonsim/live/run.py` picks a loadout in the
  lobby (checked 2026-10-25); the pick is the user's (or a later actuator step), and the bot then plays what the lobby
  holds: with a per-map table the lobby pick **is** the table's entry for the map.

### 1A.2 The loadout table

New file `bloonsim/loadout/loadouts.json`, built by `python -m bloonsim.loadout.loadouts build [--dataset DIR]`
from the pro dataset (section 1.3 filter), read by the decision layer, the arena and the harness:

```
{
  "version": 1,
  "source": {"dataset": "real_matches", "manifest_sha256": .., "group": "Arena/Default", "rank_max": 100, "matches": N},
  "weights": {"winner": 1.0, "loser": 0.25, "unknown": 0.5},
  "maps": {
    "park": {
      "any":   [ {"towers": ["BananaFarm", "BoomerangThrower", "NinjaMonkey"], "weight": .., "n": .., "wins": ..,
                  "losses": .., "unknown": .., "playable": true, "refused": [], "lines": "pro/park/<key>"}, ... ],
      "left":  [ ... ],     # present only when the sides differ (rule below)
      "right": [ ... ]
    },
    "*": { "any": [ ... ] }  # pooled over maps: the fallback for a map with fewer than MIN_N players
  }
}
```

* One row per **loadout key** = the sorted three towers, the lottery tower excluded (`setup.lottery_from_loadouts`,
  `trace/setup.py:135-170`; a 4-tower record contributes its three chosen towers, and the lottery tower is counted
  separately as `lottery_seen` so a strong 4th tower is visible but never required).
* `weight` = sum over the recorded T100 players of that loadout on that map of the result weight: winner 1.0, loser
  0.25, both 0.5 when `result.winner` is None (section 2.2); `n`, `wins`, `losses`, `unknown` the counts.
* **Sides.** The table is per map (`"any"`); a per-side split (`"left"` / `"right"`) is written only when the data
  say the sides differ: `n >= 10` per side and the top loadout's share of the side's weight differs between the
  sides by more than 25 points. The map geometries are separate per side (`maps.py:115-119, 213`), so the rule is
  data-driven, not assumed either way; with the per-side lists the bot's loadout follows `MatchInfo.my_map_side`.
* `playable` (1A.3); `lines` = the pro plans directory of that `(map, loadout)` (3.2).
* **Choice rule**: the bot's loadout for a map (and side) = the first row with `playable` true in weight order, when
  the map has `n >= MIN_N` = 5 T100 players; else the pooled `"*"` row; else the strategy's fixed loadout (today's
  behaviour, byte-equal).

**Plumbing.** `eval.players.loadout(spec, gd)` gains a `map_name` (and side) argument and the harness's cache key
includes it (`harness.py:403-407`); `arena.loadout_towers(player)` likewise takes the job's map; both ask
`loadout/loadouts.py:choose(map_name, side)` when the bot spec carries `loadout=map` (a `PlayerSpec` param next to
`behaviour=`, so an arm is `search:default,behaviour=pro,loadout=map` and champion 0's arm is unchanged). The
`SearchPlayer` then needs `cfg.towers` to be the chosen loadout before `reset`: `Planner.line_for(map_name, towers)`
picks the pro line of that `(map, loadout)` (3.3) whose `base.towers` are those towers; without one, the fallback
line with `base.towers` replaced (the `meta` build order places towers that are not in the loadout: those steps are
dropped by `validate_config`'s caller, and the line is the eco windows plus the book-driven placements of the loadout
towers, which is what `SpotPlanner` + `_choose_spot` already handle for any type, `scripted.py:1243-1280`). Live: the
same `choose()` is what the lobby pick should follow; the memory-read loadout then matches the table.

What else keys on the loadout and must follow it: the counter table (stage 2, `behaviours/c1.json`, built from
fix-fork labels of champion 0's loadout) applies only to rows whose loadout it was built for (the behaviour's
`counter.table` stays off for other loadouts until rebuilt); the `by_type` cash bounds and `optype` classifier read
the **opponent's** behaviour and are unaffected; the book is per `(map, side, tower)` already (section 2) and only
needs the loadout's towers covered.

### 1A.3 The native-tiers constraint (what makes a loadout playable)

The planner's evaluation and every fork run on the strict native engine (`planner.strict_native`, `planner.py:293`;
DESIGN §8.2 `DESIGN.md:2813-2815`): a tower type must be in `bridge.NATIVE_TOWER_TYPES` (`bloonsim/fast/bridge.py:
98-106`) and its spec must compile at every purchase order the line or a reaction can reach (`bridge.spec_reason`,
`bridge.py:146-154`; the live gate `check_supported`, `bridge.py:577-650`; the action prechecks `_place_refusal` /
`_upgrade_refused`, `bridge.py:653-690`). A fork on a refused spec is a `PlanError` offline and an `unsupported` think
live (`docs/simulator/NATIVE_GAPS_2026-10-22.md:24-29`). The compile verdicts per (type, purchase order) are pinned in
`tests/fast/sweep_verdicts.json` (written by `tools/sweep_towers.py --write-verdicts`, `sweep_towers.py:25, 45`;
`tests/fast/test_sweep_native.py:42` fails when they move).

**State on 2026-10-25** (the verdict file read with a scratch script): all 22 loadout tower types are **91 / 91**
purchase orders, HeliPilot and HeliPilotAircraft included (commit `21c40ad`, 2026-10-23, `sim-heli-chinook`:
"compile verdicts 91/91") and CobraMonkey included (`522d987`, 2026-10-22, `sim-cobra 2/2`: "Cobra 91 / 91"); the
NATIVE_GAPS table of 2026-10-22 (`NATIVE_GAPS_2026-10-22.md:52-56`: Heli 70 / 91, Cobra 5 / 91) is superseded by those
two commits. **So no recorded pro loadout is unplayable today; the list of unplayable loadouts is empty.** The only
non-compiling entries are weapon-less power track objects (Juggerlanche, Lightning Bolts, Shield), which are powers,
not towers, and never enter a Boosts Only match (`NATIVE_GAPS_2026-10-22.md:62-64`).

The constraint stays as a gate, not an assumption: `loadouts build` recomputes `playable` from
`tests/fast/sweep_verdicts.json` at build time (every tower of the row has every legal purchase order in `ok`) and
writes the refused orders into `refused`; a row that is not playable keeps its weight (the data are kept) and is
skipped by the choice rule, so a future engine regression or a new tower demotes the row instead of crashing a fork.

### 1A.4 What follows the per-map loadout

* **Book** (section 2): per `(map, side, tower)` already; the clustering covers whatever the T100 players placed, so
  the table's loadout towers have data by construction (they are the towers those players placed). The generaliser
  of 2.3 is for towers of a chosen loadout that one side lacks.
* **Lines** (section 3): per `(map, loadout)`, stored as `loadout/plans/pro/<map>/<loadout key>.json`; the pooled
  `(loadout)` line as `plans/pro/_pool/<loadout key>.json`; `Planner.line_for(map, towers)` resolves map + key, then
  pool, then the fallback.
* **Priors** (section 4): about the opponent, loadout-independent; the `held` / `lives_lost` outcomes per rush are
  conditioned on the defender's loadout (a Glue / Dartling board holds Zebras differently from a Ninja board), which
  the `by_type` tables ignore today and which the pro lines' finder evaluation (3.4) covers instead.
* **Evaluation** (section 6.4): the paired run's bot arm is `search:default,behaviour=pro,loadout=map`; champion 0's
  arm keeps the meta loadout. Per-map loadout differences are part of what is measured.

## 2. Placements -> the pro spot book

### 2.1 Representation and the two sides

A map has two sides loaded as separate geometries (`bloonsim/data/maps.py:115-119, 123, 213`: `sides={s:
load_side(root, name, s) for s in SIDES}`), each with its own mask, nodes, routes and spawn pattern
(`maps.py:71-92`). The book stores spots per `(map, side, tower)` (`book.py:7-12, 205-207`), and a line is
side-independent through `book_slot` = the k-th spot of its tower type on the player's side (`lines.py:63-66,
308-324`). A Battles TV match gives one left-side and one right-side player (all three traces: slot 0 = left, slot 1
= right, from `setup.side`), so the data cover both sides of every recorded map, but a given tower / spot cluster
usually has support on one side only.

Two coordinate frames per placement:

* **side-local px** `(x, y)`: what the book needs (`assign_refs`, `book.py:210-224`) and what the engine checks
  (`engine.placement.can_place`, `bloonsim/engine/placement.py:54`);
* **route-relative** `(f, d, route)`: `f` = fraction along the nearest route sample (`spots.sample_route` gives
  `frac`, `bloonsim/maps_ai/spots.py:116-161`; `route_samples` the sent route first then the natural routes,
  `spots.py:164-178`), `d` = signed perpendicular distance to that sample (sign from the route's heading), `route` =
  sent / natural. This frame is the one that transfers: a spot "32 px left of the sent route at 0.41 of its length"
  means the same on the other side of a mirrored map, on a map whose right side is the left side flipped, and is
  stable to the 2-8 px placement noise of a human cursor.

Rule: cluster in side-local px within one `(map, side)`; **generalise** across sides and to maps / towers without
data in the route-relative frame, then legalise and refine in side-local px (2.3).

### 2.2 Clustering, win-weighted

Input: the `placements` table (section 1.3, branch `pro-extract`): one row per recorded `PlaceTower` of a
Default-rules human match with `map, side, tower, x, y, r, dt, cash_before, stage_tiers_by_round, sold_round,
kept, final_tiers, targeting_modes (ordered), weight`.

Rows: top-100 leaderboard players only (`players[slot].rank <= 100` from the session log, section 1.3); unranked
players never enter. Weight `w` per row (the match result, `dataset.py:493-502`): the winner's placements 1.0, the
loser's 0.25 (a loser's early board is still a top player's board; the late board less so), both 0.5 when `winner` is
None (result-weighting applies only where a winner exists; RUNBOOK §10 item 4 asks for matches watched to the end so
that a winner exists); a sold tower keeps its weight for the stages it stood (a farm sold at round 12 says where to
farm until round 12) but counts 0 for `kept`. No weighting by rank within the top 100: the filter is the quality
signal, the result the only weight.

Per `(map, side, tower)`:

1. Greedy agglomeration in side-local px with radius `R_T` = the tower's footprint radius from
   `engine.placement.footprint_of` (`placement.py:34`; the same footprint `spots.tower_footprint` uses,
   `spots.py:254-257`), floor 10 px: a row joins the cluster whose weighted centre is within `R_T`, else starts one.
   Clusters closer than `R_T` after a pass merge. (Two placements that overlap footprints could not both stand: they
   are the same spot.)
2. Cluster summary: weighted centre `(x, y)` (the pro mean, then snapped to the nearest legal 2 px grid centre of
   `SpotField`, `spots.py:53, 433-434`), `support` = sum of `w`, `n` rows, `matches` distinct, `rounds` quantiles of
   `r` at placement, `tiers` the most common final tiers, `targeting` the most common last mode of the cluster's
   towers (from the `SetTargeting` history; None when never set), `order_rank` = the mean placement ordinal of the
   type within the player's build (first Ninja, second Ninja, ...), `side_source` = "data".
3. Spots per type are ordered by `order_rank` then `support`, so the k-th place step of a type takes the k-th spot
   exactly as `assign_refs` does today (`book.py:210-224`); clusters whose footprints overlap an earlier-ranked
   cluster are dropped from the list (the book promises pairwise non-overlap, `book.py:11-12`; `validate_book`
   checks it with every earlier spot standing, `book.py:251-274`).

Minimum support to call a cluster "pro": `support >= 2.0` and `matches >= 2` (two different matches). Below it the
cluster is a candidate for the simulated tie-break only.

### 2.3 The simulated scorer as tie-breaker and generaliser

`maps_ai/simscore.py` scores a centre by forking the real engine with the tower at the spot against probe sends and
natural rounds, with the line's earlier towers standing, and searches the targeting mode (`simscore.py:1-84`;
`grid_candidates` 477, `score_spots` 740, `sim_picks` 1043; score roughness 0.03, `simscore.py:126-128`). It is the
right judge where the data are thin, and it already produces the book format (`book.build_sim_book`,
`book.py:108-139`, keeps picks with `targeting` under `"simscore"`). Three uses:

1. **Tie-break within a cluster**: when two clusters of the same type have support within 25 % of each other,
   `score_spots` on both (with the pro board's earlier placements standing, taken from the same matches) decides the
   order; the data decide the candidates, the scorer the order.
2. **Side transfer**: a cluster with data on one side only is mapped to the other side by its route-relative
   coordinates (2.1): find the other side's route sample at the same `f` on the same route kind, offset by `d`,
   snap to the legal grid (`spots.legal_grid`, `spots.py:219-247`), then `score_spots` on the 8 px neighbourhood
   (`simscore.GRID_PX`, line 118) and take the best legal centre. Marked `side_source = "mirror"`.
3. **Tower / map generalisation**: a `(map, side, tower)` with no pro cluster falls back in this order: (a) the same
   tower's route-relative cluster from another map with the same route kind, re-scored on this map
   (`side_source = "transfer:<map>"`); (b) `book_sim.json`'s pick when the map was simulated (`book.py:30-41`;
   competitive maps only); (c) `book.json` (`side_source = "book"`). The book never has a hole: every
   `(map, side, tower)` of the bot's loadout resolves.

The scorer's probes (`simscore.py:32-44`) are Arena-neutral (sends and natural rounds), so the Battles TV rules do
not bias this step (section 5).

### 2.4 `book_pro.json`

Same top-level shape as `book_sim.json` so `load_book`, `side_spots`, `assign_refs`, `assign_targeting` and
`validate_book` read it unchanged (`book.py:191-274`):

```
{
  "version": 1, "fingerprint": <gd.fingerprint>, "strategy": "pro", "params": {...}, "priority": "horizon",
  "refs": [...],                              # as build_book writes (book.py:86-93)
  "maps": { "<map>": { "left": {"<Tower>": [[x, y], ...]}, "right": {...} } },
  "simscore": { "maps": [...], "picks": { "<map>": { "<side>": [ {"ref", "tower", "spot", "targeting", ...} ] } } },
  "pro": {
    "dataset": {"dir": "real_matches", "manifest_sha256": ..., "group": "Arena/Default", "matches": N},
    "built": "2026-..", "min_support": 2.0, "rank_max": 100, "weights": {"winner": 1.0, "loser": 0.25, "unknown": 0.5},
    "clusters": { "<map>": { "<side>": { "<Tower>": [
        {"k": 0, "x": .., "y": .., "f": .., "d": .., "route": "sent", "support": .., "n": .., "matches": ..,
         "rounds": {"p25": .., "p50": .., "p75": ..}, "tiers": [a, b], "targeting": "Strong" | null,
         "side_source": "data" | "mirror" | "transfer:<map>" | "simscore" | "book", "sim_score": .. | null}
    ] } } }
  }
}
```

`maps[map][side][tower]` is the per-type spot list the players read (`book.py:205-224`); `simscore.picks` carries
the targeting mode in the shape `assign_targeting` expects (`book.py:227-248`), filled from `pro.clusters[..].targeting`
(data) or the scorer's searched mode (generalised spots); `pro.clusters` is provenance and the held-out validation's
input (section 6). The build order of the bot's line decides which `k` maps to which `ref` (`assign_refs`), exactly
as today, so a stored line with `book_slot` keeps working against the pro book (slot k = the k-th pro spot).

Builder: `python -m bloonsim.maps_ai.book build --pro [--dataset DIR] [--maps ...] [--min-support 2]` next to
`build --simscore` (`book.py:142-169, 283-285`), writing `BOOK_PRO_PATH = book_pro.json`, never `book.json`;
`validate_book` must report 0 problems before the file is saved (as `_sim_main` does, `book.py:162-169`).

### 2.5 The switch and what "default" means

Today: `spot_rank.book` is `"book"` (default) or `"simscore"` (`default.json:106-111`, `place_sim.json:109-114`),
validated at load (`behaviour.py:397-398`) and resolved in `Behaviour.book()` (`behaviour.py:356-364`), read by
`ScriptedPlayer.reset` (`scripted.py:751-759`) and `_choose_spot` (`scripted.py:1243-1269`); the targeting follow-up
is `spot_rank.targeting` (`behaviour.py:659-660`; `scripted.py:1282-1297`). Change: accept `"pro"` in both places,
mapping to `BOOK_PRO_PATH`. A behaviour `pro.json` written with `write_behaviour("pro", overrides={"spot_rank.book":
"pro", "spot_rank.targeting": True, ...}, doc=...)` (`train/behaviours.py:88-107`) is the champion candidate. The
paired evaluation (section 6.4) is `--bot search:default,behaviour=pro` against champion 0 on identical draws
(`tools/evaluate.py:22-26`; `docs/AGENT_RULES.md` §4 on the arm spelling). If it wins, the coordinator registers it
in `champions.json` (`champions.py:34, 65`) and the harness's default behaviour follows the registry; `default.json`
stays champion 0 forever (`train/behaviours.py:15-17`).

### 2.6 Targeting mode is part of the spot

The park right player set Glue Gunner #7 to Strong at round 11 and #9 to Strong / Close / Strong within round 14
(section 1.2): targeting is a decision pros make per spot and per moment. The book carries one mode per spot
(`simscore.picks[..].targeting`, applied once when the tower stands, `scripted.py:1282-1297`). Per-moment changes
(Close during a rush, back to Strong) are reactions, already in the catalogue (`reaction_price.target_modes`,
`default.json:69-80`); the dataset's `SetTargeting` rows inside rush windows (`dataset_tables.rush_events` ->
`response[]`, lines 184-205, 238-243) are their evidence and belong to the reaction prior, not the book.

## 3. Openings / lines -> default lines

**Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §2c, §7.4): the line abstraction is retired as the carrier of pro knowledge.** The
data say pros agree on the first 4-6 purchases and then diverge (§8): 303 of 339 lines have one member, 24 rest
on games shorter than 10 rounds, and a one-member line is one player's habit in one game enforced as a
schedule the arbiter fights (`results/pro_eco_floor_2026-10-31.md` §4, `results/pro_paired_2026-11-01.md`
Reading). From 2026-11-01 a **line is an opening**: the K = 6 purchases of the cluster medoid with their book
spots and targeting modes, **no `min_cash`, no eco windows**; everything after the opening (eco, farms, tower
value, defence tolerance) comes from the per-round profiles of §3b. Kept from §8: the game-length gate
(`--min-rounds 10`). Added: a rule-group filter (normal rules) and a boss-room exclusion for everything economic (owner decision 2026-11-01;
the boss exclusion is the coordinator's reading, to confirm). Retired with it: `prolines evaluate`, the 128-fork line evaluation, the stored-lines gate,
`meta.eval` (ROADMAP B10 retired). Sections 3.1-3.4 below describe the line builder as built; they are history
where they contradict this paragraph. **Status 2026-11-01: implemented on branch `pro-openings`** (`prolines build
--min-rounds 10 --opening-k 6`, normal-rules group `Arena/Default`, boss rooms `dataset_tables.BOSS_ROOM_WORDS`
dropped, all in `meta.pro.params` / `meta.pro.filter`; an opening's eco is the player's own: `meta.pro.eco` =
`default`, filled by `Planner._loadout_line` from the fallback strategy line; the loadout table's same gate with
`min_n` 10 and `split_top_min_n` 3, §1A); the lines and the table are rebuilt on main by the coordinator.
**Status 2026-11-01, branch `pro-opening-cash`: the "no `min_cash`" rule above is reverted.** Each opening step's
`min_cash` is again the medoid's recorded `cash_before` capped at 1.5x the step's price (`prolines._capped`, as the
full recorded lines; `meta.pro.params.min_cash_cap`; `build --no-opening-min-cash` gives the 0 rule), because with 0
nothing was ever saved for, the default eco spent every dollar between purchases and the bot could not pay for a
rush fix (`results/pro_paired_threat_2026-11-01.md` Reading, cause A). Never urgent and the player's own eco are
unchanged; `plans/pro/**` is rebuilt on main by the coordinator.

### 3.1 What the opening cluster must hold

DESIGN §7 defines `opening_clusters` as smoothed frequencies of the opening key (first three tower types) per map
(`docs/decision/DESIGN.md:2713-2720`; `dataset_tables.py:509-514, 608-609`). A frequency is not a line. A line needs
(`lines.py:52-106`; DESIGN §8.1 `DESIGN.md:2797-2809`):

* `build`: `LineStep`s in purchase order with `kind`, `tower`, `ref`, `path`, `min_round`, `by_round`, `min_cash`,
  `book_slot`, `spot`, `mode`, `timing` (`lines.py:61-91`); `validate_config` requires unique refs, refs placed
  before use, paths 0 / 1, a mode for `target` steps (`scripted.py:287-321`);
* `eco`: `EcoWindow(from_round, policy, reserve)` with the first window from round 0 (`lines.py:52-58, 108-113`);
* `base`: the `ScriptConfig` rest (reactions, boosts, queue limits) (`lines.py:94-106`); the planner's lines carry
  no scheduled rushes (`lines.py:147-149`; `Planner.attach(..., rushes=False)`, `player.py:385-386`).

So the cluster must hold the **merged purchase sequence with gates**: for each purchase its kind, tower type /
upgrade path, the round and dt it was bought at, the cash and income just before, and the sends between purchases.
That is the `sequences` table (branch `pro-extract`): per `(match, slot)` the ordered list of `place` / `upgrade` /
`sell` / `target` actions with `r`, `dt`, `cash_before`, `income_before`, `tower` ordinal, `tower_type`, `path`,
`tier`, plus per round the player's eco sends (count, cost, eco, `cash_before`) from `sends`.

### 3.2 Sequence clustering per map (and per loadout)

Key per player: the loadout (sorted tower set, lottery tower excluded when the trace says so,
`setup.lottery_from_loadouts`, `setup.py:135-170`) and the **purchase key** = the first `K` = 12 purchases encoded as
`T:<tower>` / `U:<ref ordinal>.<path>` (the park left player: `T:BananaFarm, T:NinjaMonkey, U:0.0, U:1.0, U:1.0, U:0.0,
U:1.1, U:1.0, T:MonkeyFarmer, T:BananaFarm, ...`). Two sequences are in one cluster when their keys agree on the
first `K0` = 6 purchases and their edit distance over `K` is <= 2 (an upgrade swapped, a farm one step earlier).
Cluster weight = sum of the players' win weights (2.2). Clusters are per `(map, loadout)`; a `(loadout)` cluster
pooled over maps is kept as the fallback for maps without data (openings are mostly map-independent in purchase
order; the positions come from the book).

The cluster's **medoid** (the member with the smallest summed distance) is the line's build order; the cluster's
members give the gates per step `i`:

* `min_round` = p25 of the members' `r` at step `i`, `by_round` = p75 (an urgent deadline where most pros had bought
  it; `BuildStep` semantics `scripted.py:78-98`);
* `min_cash` = p50 of `cash_before` minus the step's price when that is positive (the pros kept that much spare when
  buying; 0 otherwise), only for steps with `by_round > min_round` (a deadline step never waits for spare cash,
  `lines.py:348-357, 390-403`);
* `book_slot` = the step's ordinal among the type's place steps (so the k-th Ninja takes the pro book's k-th Ninja
  spot, 2.4); `position` stays None (side-independence);
* `target` steps from the members' `SetTargeting` majority at that point of the sequence (`mode` required,
  `scripted.py:310-311`), or dropped when the book spot already carries the mode.

Eco windows from the members' sends: window boundaries at the rounds where the members' eco send rate (eco sends per
sender-round, `send_timing[map][round].sends_per_sender_round`, `dataset_tables.py:292-303`, computed on the cluster's
members only) changes by more than a factor 2 or where the median kept-back cash (`cash_before` of eco sends minus the
send price) shifts by more than 1 payout of income; `reserve` = that median; `policy.start_round` = the first round
with an eco send; `choice` stays `throughput` unless the members' bloonset mix says `list` with a `prefer` order
(`EcoPolicy` fields in `plans/park.json:8-18`). `base` = the `meta` line's base (reactions, boosts; `lines.py:197-200`)
with `towers` replaced by the cluster's loadout; the result is validated through `line_from_dict` -> `to_config`
(`lines.py:238-249`) and saved as `loadout/plans/pro/<map>.json` (or `plans/pro/_loadout_<key>.json` for the pooled
fallback) with `meta = {"pro": {cluster id, members, weights, dataset manifest sha256}}`.

Round numbers: the record's `r` is the acting player's round at that tick (`dataset.py:364-371`; HUD rounds, as the
Observation's, `meta.json:17`), the same convention as `min_round`.

### 3.3 How the planner holds a pro line

`SearchPlayer` attaches the map's stored line from `loadout/plans/` or, when the behaviour names `plans.suffix`,
from `loadout/plans/<suffix>/` (`player.py:200-217`; `Planner.line_for`, `planner.py:1103-1112`; a map without a file
plays the fallback strategy's line). So `pro.json` says `"plans": {"suffix": "pro"}` and champion 0 is untouched.
The line's steps become `LineStepAction` candidates of the spend decision with their gates (`lines.py:361-403`), the
eco windows `EcoSendAction`s (`lines.py:405-424`), exactly as for the searched lines.

### 3.4 The finders judge the pro line like any other

A stored line is evaluated by `planner.evaluate_lines` (`planner.py:720`): three trajectories to round 30 on the
strict native engine, the adversary's best response searched at each checkpoint of `CHECKPOINTS = (4, 8, 10, 12, 13,
15, 18, 20, 22)` (`planner.py:68`) by the vulnerability finder with 128 forks (`EvalConfig.vuln_forks`,
`planner.py:133-137`), the cash of the opponent model's `lenient` preset (`planner.py:111-118`). Its summary goes into
`meta["eval"]["best"]` with the recorded `eval_config` (`search_lines` writes it, `planner.py:984-989`), and the
regression gate `planner.gate` re-evaluates every stored line under its recorded config and fails when a checkpoint
recorded held is broken, when more checkpoints are broken, or when a report is incomplete (`planner.py:1026-1080`);
the test `test_stored_lines_pass_the_regression_gate` runs it on `PLANS_DIR` (`archive/eval_harness/tests/decision/test_planner.py:
147-167`) and `test_stored_lines_record_the_default_budget` checks the budget (`:170-183`).

For the pro lines: (1) the builder (3.2) writes the line **without** `meta.eval`; (2) the planner owner runs
`evaluate_lines` once per map on the pro lines (the slow gate, planner owner's job, `AGENT_RULES.md` §1 bullet 5) and
writes `meta.eval` / `meta.eval_config` with `_with_previous` provenance (`planner.py:995`); a pro line that breaks a
checkpoint is **kept as data but not shipped** until `search_lines(start=pro_line)` (`planner.py:927-943` takes a
start line per map) repairs its gates (the pro build order, the searched timing); (3) `gate` and the two tests are
parametrised by the plans directory (`gate(maps, plans_dir=...)` already is, `planner.py:1026`; the tests glob
`PLANS_DIR` only, `test_planner.py:156, 176`) so `plans/pro/` is gated too. Unit-level (no forks): every pro line
round-trips through `line_from_dict` / `to_config` and plays `LinePlayer` to round 8 on park in a headless C++ match
without a rejected action, the shape of `test_meta_line_reproduces_the_scripted_player`
(`test_planner.py:90-101`).

**2026-10-31 (branch `pro-lines-eval`): step (2) is a command.** `python -m bloonsim.loadout.prolines evaluate
[--plans-dir DIR] [--maps a,b] [--pool-only | --no-pool] [--pool-map park] [--min-members N] [--workers 8]
[--batch 8] [--limit N] [--dry] [--report PATH]` (plus the planner `eval` command's EvalConfig flags
`--max-round`, `--vuln-forks`, `--bank-rounds`, `--cash-source`, `--cash-preset`, `--leak-tolerance`,
`--no-reserve`; every default is `EvalConfig()`'s, and a non-default `--vuln-forks` prints a warning because
`test_stored_lines_record_the_default_budget` refuses it) runs `evaluate_lines` on every pro line, `<map>/<key>.json`
on its map and `_pool/<key>.json` on `--pool-map`, in batches of `--batch` lines, and after each batch writes the
same file back through `save_line` with `meta.eval = {"start": s, "best": s}` (`s` = the `LineEval.summary()`; a pro
line has no search, so start and best are the same evaluation, said in `meta.eval_note`), `meta.eval_config =
eval_config_to_dict(ecfg)` and, for a pool line, `meta.eval_map` (what `test_planner.stored_lines` judges it on). An
earlier `meta.eval` moves into `meta.previous` (`_with_previous`). A batch that raises `PlanError` is re-run line by
line; a line that still fails is left unchanged and listed as failed (`<kind>: <message>`) in the output and the
`--report` markdown table (line, map, members, weight, broken, violation, first_break, eco_adv, wall s, status); the
command then exits 1. `--dry` lists the selection and writes nothing; `--limit 4` is the timing probe. Whether a
line that breaks a checkpoint ships is still the planner owner's call per line (this section, step (2)): the command
records the evaluation, it does not drop or repair lines.

The pro line's **loadout** is the table's per-map loadout (section 1A): a line's `base.towers` is the `(map,
loadout)` key it was built for, the match is set up with that loadout (`planner.py:571-572` reads `p.cfg.towers`), and
the kill / vulnerability finders fork those towers from the state (`killfinder.py:380-383`). The `evaluate_lines`
gate therefore judges each pro line with its own loadout; sequences of loadouts below the table's choice are still
converted (they are the alternatives the choice rule falls back to when the top row is not playable) and also feed
the opponent model (what a T100 board looks like at round r: `eco[map][round].board_spent`,
`dataset_tables.py:368-389`).

## 3b. Pro profiles per round (added 2026-11-01, review §7.5)

The one pro statistic with support (n >= 200 slots per round through round 22; 320 matches, 640 slots) is the
per-round state of a pro, not the sequence of one pro. `docs/decision/ECO_INCOME_TARGET_2026-11-01.md` built the
first field of it (income at round start, p10-p90, and the modal eco send per round). This section generalises
it to **the profile**: one table, per round 1..30, with `n`, built by the same `prolines income_curve` path (to be
renamed `profile`) from `matches.jsonl`, filtered to normal-rules games and without special-rules (boss-round) matches (owner decision 2026-11-01, to
confirm the boss exclusion), pooled over maps (per loadout where n allows):

| field (per round, p25 / p50 / p75 unless noted) | consumer |
|---|---|
| income at round start | the eco floor's licence (`eco.target`, the profile tracker: branch `dec-eco-target`) |
| tower value (cash paid for towers and upgrades) | the tracker's build floor: a round where the bot is under the pro p25 tower value licenses the next opening / fix purchase before eco |
| farm count and farm tier | the tracker's farm step (income excludes farm cash, review §6.7) |
| lives at round start, lives lost in the round | the vulnerability finder's leak tolerance by round, replacing the hand `leak_tolerance` table (`behaviours/pro.json`) |
| first-rush round, rush rate and rush size by round (from the rush events) | the vulnerability finder's lattice prior: what an opponent at this round is likely to send, not only what it can afford |
| modal eco send | the floor's send when the opening carries no eco (ECO_INCOME_TARGET §3.2) |

**Promotion.** `dec-eco-target` is **the profile tracker**, not a fourth eco key: the arbiter tracks the profile's
income and tower-value floors, and the finders' tolerance and prior read the profile's lives and rush rates. The
earlier eco keys (`eco.above_fix_hold`, `eco.in_danger`, `eco.floor`) stay as they are until the tracker
replaces them in one paired run (`AGENT_RULES` §1: one a week). Owner-constraint check: every field comes from the
pro recordings. Judged by the D9 pro-position score and the `proline` scorecard first (`AGENT_RULES` §4), the
paired run last.

**Copying pros is allowed (owner 2026-11-01).** Imitating pro decisions from the replays is in scope whenever it
wins: the review's other carrier (§2c), behaviour cloning of pro decisions as a policy prior, and pro-cloned
opponents for evaluation, are plan options next to the openings and the profiles. The 2026-10-25 rule forbade
training on the hand-built strategy, not learning from pros. Not started; the profiles come first because they
need no model.

## 4. Rush timing and cash priors -> the opponent model

### 4.1 Which fields the fit sets

`bounds.json` names them (`bounds.json:10`, the `fitted` doc string): `rush_income_mult` = p75 of `cash_before /
income_before` at rushes, `bank_k` = median `payouts_since_eco_send`, `bank_frac` = median `bank_rate`, `bank_k_full`
moving with `bank_k`; `bounds.FITTED = ("rush_income_mult", "bank_k", "bank_k_full", "bank_frac")` (`bounds.py:91`),
implemented in `OpponentCashModel.from_priors` (`bounds.py:197-230`, reads `priors.rush_size` =
`dataset_tables.build_priors` lines 501-520) and written by `python -m bloonsim.opponent.cash_model fit --write` into the
`lenient` preset with `fit.source` (`bounds.py:619-651`). The group default is the first `Assault/*` group, else the
first group (`bounds.py:636-637`). Not identifiable and never fitted: `income_pos`, `slack_frac`, `horizon_rounds`,
`powers`, `reserve_cap_*`, `eco_send_min_ratio`, `bank_min_round` (`bounds.json:11`; DESIGN §9.4
`DESIGN.md:3260-3265`). Per-type overrides use the same keys (`bounds.json:64-75`; `optype_hooks.BY_TYPE_KEYS`,
`bloonsim/behaviour/optype_hooks.py:37`; types `optype.TYPES`, `optype.py:62`) and today come from pool games
(`bounds.json:73`); with volume they come from recordings, per type labelled by `optype` on the recorded opponent's
features.

### 4.2 The leave-one-match-out fit

DESIGN §9.4 and `bounds.json:10` ask for leave-one-match-out. Definition: for each recorded match `m` of the group,
build the priors on all other matches (`build_tables` / `build_priors` on `recs - {m}`), fit the model
(`from_priors`), and score the fit on `m`'s rushes: a rush is **covered** when `cash_before <= rush_income_mult x
income_before x (1 + slack_frac)` (the bound would have afforded what the sender held), and its bank-up is
**predicted** when `payouts_since_eco_send >= bank_k` implies `bank_rate >= bank_frac x 0.5`. Report per group:
coverage rate (target about 90 %, the `slack_frac` rule of DESIGN §9.4 step 3, `DESIGN.md:3266-3268`), the spread of
the fitted parameters over the folds (a fit whose `rush_income_mult` moves by more than 20 % between folds is not
stable: keep the default), and the number of rushes. Implementation: `dataset_tables.loo_fit(recs, group) -> dict`
plus `bounds fit --loo` printing the table and refusing `--write` when coverage < 85 % or the spread > 20 %
(parameters of the CLI, recorded in `fit.source`). The write stays a coordinator step; the fit is deterministic (no
RNG).

Same fold loop for `by_type`: label each recorded opponent with `optype` (the classifier `t1`, `bounds.json:73`),
fit the per-type statistics on the other matches, score the held-out match's rushes by type.

### 4.3 The send-timing distribution in the checkpoint schedule

Today `reserve_schedule` (`checkpoints.py:240-295`) takes the first `max_checkpoints` = 3 rounds within the horizon
whose reasons are an unlock or a newly affordable strongest family (`checkpoints.py:276-283`), picks
`rushes_per_checkpoint` = 2 families by largest RBE then tags (`strongest_rushes`, `checkpoints.py:208-233`), bounds
the opponent's cash at the round's latest start and sets the deadline at its earliest start (`checkpoints.py:23-28,
268-273`). The data enter in three places, all behind `priors=` (an `OpponentPriors`, None = today's behaviour,
byte-equal):

1. **Which checkpoints**: order the candidate rounds by expected threat `E[r] = sum_f p_rush(r, income, cash)[f] x
   cost_f(cash)` (families from `strongest_rushes`, `p_rush` from `dataset_tables.py:565-593`) and keep the top
   `max_checkpoints`, instead of the first three in time. A round pros never rush at (p_rush none > 0.95 at that
   income) does not spend a fork budget; round 13 does.
2. **Which families**: `strongest_rushes` returns `top` families; with priors the first family is the one with the
   largest `p_rush[f] x rbe_f` rather than the largest RBE (`checkpoints.py:224-233`), the tag coverage unchanged.
3. **When inside the round**: `send_timing[map][round].first_dt` (quantiles of the first send's dt after the round
   start, `dataset_tables.py:281-282, 298`) gives the fork's send time: the checkpoint rush in `_evaluate` is sent
   at the fork's start (`checkpoints.py:355-356, 367-369`); with priors it is sent at `p25(first_dt)` ticks after the
   round start, which lets the natural round's bloons be on the track when the rush arrives (the documented limit of
   `checkpoints.py:26-27`). The deadline `buy_by_tick` stays the earliest round start (conservative).

The planner's calendar `CHECKPOINTS` (`planner.py:68`) is the same question offline: with volume, replace the hand
calendar by the rounds whose `rush_rate` exposure-weighted probability exceeds a threshold (`EvalConfig.checkpoints`
is already a field, `planner.py:100`), recorded in the evaluation config so the gate compares like with like.

## 5. Rules mismatch: Arena / FreePowerups -> Assault / Boosts Only

Battles TV: `Modes/Arena.mode` + `Modes/FreePowerups.mode` (every trace, section 1.2), free choice of three powers
(Economy, Sabotage, Track, Tower, Bloon categories: DualEcoBoost, SaltedWounds, Slow, MonkeyAcid, LightningBolts,
RangeBoost, DamageBoost all appear) and a lottery tower slot (mine: 4 towers; `rules.can_roll_lottery`,
`bloonsim/data/rules.py:121-125`). Target: `Assault` + `FreePowerups_BoostsOnly` (`constants.py:209-210`): forced
powers TowerBoost / BloonBoost / RedHotSpikes (`rules.forced_powers`, `rules.py:119`; `match/powers.py:3`), no
Economy or Sabotage power, no global power lock (`rules.power_global_cooldown`, `rules.py:114`).

| Output | Transfers unchanged | Needs a correction | Needs private Assault / Boosts Only matches |
|---|---|---|---|
| Spot book (positions, order, targeting) | Yes: geometry, projectile behaviour and natural rounds are the same; a Dartling at (22.7, 220.2) on park right is a pro spot in both rule sets | Range Boost / Damage Boost placements (a tower placed to be boosted): weight 0.5 when the player's loadout had a Tower power other than TowerBoost | No |
| Loadout table (section 1A) | Yes for the three chosen towers: tower choice per map is rule-neutral | Drop the lottery tower (`lottery_from_loadouts`) from loadout keys; a T100 loadout chosen around an Economy / Sabotage power (DualEcoBoost farming) keeps its row but the Assault-only check is the paired evaluation | No |
| Opening order (build sequence) | Yes: the first 6-12 purchases are economy-neutral to powers | Steps bought right after an EconomyPower (DualEcoBoost at r4 / r5 / r7 / r9 / r11 in park) are shifted: re-time from the Assault matches or mark `min_cash` only | Timing gates (`min_round` / `by_round` / `min_cash`) of the mid game (rounds 8-22): the Arena cash curve with Economy powers is faster |
| Eco windows (send choice, reserve) | Send catalogue and prices are the same `Default.mode` table (`rules.price_modifier` et al. are mode-file keys, `rules.py:63-68`; no Arena override seen in the traces' rules) | `eco[map][round]` cash / income quantiles: Economy powers inflate income; fit `rush_income_mult` on cash **relative to income** (already the definition) and exclude sender-rounds within 2 rounds after an Economy power use | The absolute cash curve (`round_state.cash`) for the checkpoint model's `exact_now` comparisons |
| Rush timing (`p_rush`, `send_timing`) | Round of the rush and composition (unlock rounds are `Default.mode`) | Sabotage powers (Slow) change what a rush achieves, not when it is sent: no correction to timing; `boosted_frac` compares only Bloon Boost | `held` / `lives_lost` outcomes (the defender's Track powers differ) |
| Cash priors (`rush_income_mult`, `bank_k`, `bank_frac`) | The bank-up definition (payouts since the last eco send) | Exclude Economy-power sender-rounds; `bank_frac` is biased upward by DualEcoBoost (the cash grows without banking) | The fit itself: `bounds fit` defaults to an `Assault/*` group (`bounds.py:636-637`); Arena groups are a report until then |
| Reaction delays | Yes (a human reaction is a human reaction) | None | No |

Rule for the design: **Arena data build the book and the opening order; Assault data fit the economy.** Until
Assault matches exist, `bounds fit --write` is not run (its group default already enforces the preference), and the
pro lines ship with Arena-derived gates flagged `meta.pro.gates = "arena"` for the paired evaluation to judge.

## 6. Validation

Every output is checked against held-out matches of the same group before the paired run. Splits are by match id
(sorted, every 5th match held out; the three traces: 2 Default matches = one fold each, which is a smoke test, not
evidence).

0. **Loadout table is stable.** On the held-out fold, the top playable loadout per map is the same as on the training
   fold for every map with `n >= MIN_N`, and the per-side split rule (1A.2) fires on the same maps; report the
   held-out share of T100 players who brought the chosen loadout (the table's "coverage"). A map whose top row flips
   between folds is reported and falls back to the pooled row until more matches arrive.
1. **Book reproduces the pros.** For each held-out match and each placement of a tower type the book covers: the
   distance from the recorded position to the nearest `book_pro` spot of that type on that side. Targets: median <=
   8 px (`simscore.GRID_PX`, `simscore.py:118`) and p90 <= 20 px (`MIN_SEP_PX`, line 119), and strictly smaller than
   the same statistic for `book.json` and `book_sim.json` (which know nothing of the pros). Report per map / side /
   tower; `side_source = "mirror"` spots reported separately (the transfer's error). Tool: `python -m
   bloonsim.maps_ai.book validate --pro --holdout` (reads `pro.clusters` and the dataset).
2. **Pro lines survive the finders.** Every shipped pro line has a complete `meta.eval` under the default
   `EvalConfig` (`planner.py:97-146`) with no checkpoint broken that the pro held (`gate`, `planner.py:1026-1080`),
   and the D9 human positions (`bloonsim/trace/humanpos.py:1-60`; fixture `tests/fixtures/decision/d9_human_positions.jsonl`,
   `DESIGN.md:2772-2775`) of the held-out match replayed with the pro line's board (the finders' agreement rate,
   `DESIGN.md:2777-2786`) does not fall below today's.
3. **Priors predict held-out rush cash.** The leave-one-match-out coverage of 4.2 (about 90 %), fold spread <= 20 %,
   and `p_rush` log-loss on held-out sender-rounds better than the `all` cell (the back-off's last resort,
   `dataset_tables.py:584-586`).
4. **The one paired evaluation (coordinator).** `tools/evaluate.py --bot search:default,behaviour=pro,loadout=map
   --opponent br` vs champion 0 (meta loadout) on identical draws, the five competitive maps (`bloonsim/eval/harness.py:93`), 200 pairs
   (`AGENT_RULES.md` §4: 200 paired games for a 5-point difference), after every branch of section 7 is merged under
   one pinned commit. The stage-2 report format (`docs/training/results/stage2_eval.md`) is the template. Only this
   run decides whether `pro.json` becomes champion 1. Component attributions (book alone, lines alone, priors alone)
   are `--ablate b:spot_rank.book=book` / `b:plans.suffix=` runs of the same size, only if the coordinator wants
   them; agents never run them (`AGENT_RULES.md` §1).

## 7. Agent briefs

Common rules for every branch: `docs/AGENT_RULES.md` (unit tests only, no match runs, no searches, single simple
Bash calls, own worktree under `wt/<branch>`), decision code reads only the Observation (DESIGN rule B4a), nothing
in `bloonsim/cpp/`, no edit of `default.json` / `book.json` / `meta.json` / `plans/park.json` / `plans/the_rift.json`.
Each brief: 3 h cap, Opus implementation, unit tests on synthetic fixtures (`tests/trace/test_dataset_tables.py:22-68`
`_record` is the synthetic match record to extend) plus the three traces when present (`tests/trace_real/_traces.py:
71-74` keys `tv_mine_arena`, `tv_park_arena`, `tv_swamp_speed_bananza`; slow marker as `test_dataset_real.py:16`).
File sets are disjoint.

**B0 `pro-loadout` (starts now).** Files: new `bloonsim/loadout/loadouts.py` + `bloonsim/loadout/loadouts.json`,
`bloonsim/eval/players.py` (`loadout(spec, gd, map_name=None, side=None)`), `bloonsim/eval/harness.py`
(`build_jobs` towers cache keyed by map / side, `loadout=map` PlayerSpec param), `decision/arena.py`
(`loadout_towers(player, map_name)`), `decision/planner.py` **only** the `Planner` class (`line_for(map,
towers)` resolving `plans/pro/<map>/<key>.json`, then `plans/pro/_pool/<key>.json`, then the fallback with
`base.towers` replaced; B3 does not touch `planner.py`), `tests/loadout/test_loadouts.py`, `tests/eval/
test_loadout_choice.py` (`eval/`, `arena.py`, `planner.py` and the eval tests archived under `archive/eval_harness/`). Work: 1A.2 table builder from the dataset records (synthetic `_record`s with `players[slot].
rank`, `result.winner`, a 4-tower lottery loadout), weights, the per-side split rule, `playable` from
`tests/fast/sweep_verdicts.json` (injectable dict in tests), `choose(map, side)` with the `MIN_N` / pooled / fixed
fallbacks, the harness and arena plumbing. Done when: the synthetic dataset gives the hand-computed rows, weights and
`playable` flags (one row made unplayable by a stub verdict); the split rule fires on a synthetic map whose sides
differ and not on one whose sides agree; a harness job for park with `loadout=map` carries the table's loadout for
the bot side and the opponent's own loadout; without `loadout=map` every job is byte-equal to today (test on the
`build_jobs` output); `Planner.line_for("park", towers)` resolves in the documented order on a temp plans dir. The
current `sweep_verdicts.json` must make every recorded loadout of section 1.2 playable (pin as a test).

**B1 `pro-extract` (starts now).** Files: `bloonsim/trace/dataset.py`, `bloonsim/trace/dataset_tables.py`,
`tools/build_dataset.py`, `tests/trace/test_dataset_tables.py`, `tests/trace_real/test_dataset_real.py`. Work:
(a) `cash_before` / `income_before` on every decision action (`_decisions`, `dataset.py:390-465`, from
`StateScan.cash_before`, `dataset.py:320-326`); `EXTRACTOR_VERSION = 2`, `SCHEMA_VERSION = 2`, the manifest's
stale check already flags old records (`tools/build_dataset.py:60-71`); (b) the session-log join of section 1.3:
`players[slot].name / rank / rank_date` read from the auto-recorder's session log next to the trace (the log's format
is that design's; B1 reads it through one function `read_session_log(traces_root) -> {match_id: {slot: {name, rank,
date}}}` so the format can change in one place), the rank in the manifest, `build_tables(recs, rank_max=100)` filter,
`--check` reporting ranked / unranked matches; (c) tables `placements` (section 2.2 columns: per placement the tier stage per later round from the
upgrade history, `sold_round`, `kept`, ordered targeting modes, `weight` from `result`) and `sequences` (section 3.1);
(d) `--check` prints placements per map / side / tower and sequences per loadout. Done when: the mine and park
records re-extract with the new fields (`independent_counts` unchanged), `placements` for park lists the 23 rows of
section 1.2 with the right weights (no winner: 0.5 / 0.5), `sequences` for park slot 1 starts
`T:MonkeyFarmer, T:BananaFarm, U:1.0, T:DartlingGun, ...`, synthetic tests cover a sold tower, a lottery loadout, a
`winner` record, a ranked / unranked pair (the unranked player is absent from `build_tables(rank_max=100)` output and
present without the filter) and a synthetic session log joined by match id and slot.

**B2 `pro-book` (starts now; real clusters wait for volume).** Files: `bloonsim/maps_ai/book.py`, new
`bloonsim/maps_ai/probook.py`, `bloonsim/behaviour/spec.py` (lines 356-364 and 397-398 only), `tests/maps_ai/
test_probook.py`, `tests/behaviour/test_behaviour.py` (one test). Depends on B1's `placements` table **shape** only
(agree the column names in the brief; B2 builds from a JSON table, not from traces). Work: route-relative coordinates
(`spots.route_samples`), the weighted clustering of 2.2, the side transfer and the fallbacks of 2.3 with the scorer
behind an injectable callable (tests pass a stub; no engine forks in unit tests), `book_pro.json` writer / reader in
the 2.4 shape, `build --pro` CLI, `BOOK_PRO_PATH`, `spot_rank.book = "pro"` accepted by `_validate` and
`Behaviour.book()`. Done when: on the synthetic table (two matches, one tower type, both sides, one winner) the
cluster centre, order, targeting and weights are the hand-computed ones; a side-only cluster transfers to the other
side within 2 px of the hand-computed mirror on a synthetic two-segment route; `validate_book` reports 0 problems on
the park / mine book built from the 34 real placements (slow, when traces present); `Behaviour` with
`spot_rank.book = "pro"` makes `_choose_spot` return the pro spot (the shape of `test_behaviour.py:323-333`).
Measured: `build --pro` wall time on the three traces without the scorer.

**B3 `pro-lines` (starts now; real lines wait for volume).** Files: new `bloonsim/loadout/prolines.py`,
`tests/loadout/test_prolines.py`, `archive/eval_harness/tests/decision/test_planner.py` (the two stored-lines tests take a plans dir;
`gate` already does, `planner.py:1026`; B3 does not edit `planner.py`, B0 owns its `Planner` class). Depends on B1's
`sequences` shape and B0's path layout `plans/pro/<map>/<loadout key>.json` (agree the key spelling: the sorted
tower names joined by `+`). Work: the sequence clustering of 3.2 per `(map, loadout)`, medoid, gates from quantiles,
eco windows from the members' sends, `Line` construction through `line_from_dict` with `base` = the `meta` line's
base and `towers` = the cluster's loadout, `plans/pro/` writer with `meta.pro` provenance and no `meta.eval`, and a
`--report` listing clusters per map / loadout. Done when:
the synthetic two-player sequences produce a validated `Line` whose `describe()` is the expected one, `min_round` /
`by_round` / `min_cash` equal the hand-computed quantiles, `ensure_steps_match` holds between two lines of one
cluster, and a `LinePlayer` on the generated line plays to round 6 on park in a headless match with 0 rejected actions
(`needs_game_data`). The slow `evaluate_lines` on real pro lines is the planner owner's step, not this branch.

**B4 `pro-priors` (starts now; `--write` waits for Assault data).** Files: `bloonsim/opponent/cash_model.py` (CLI and a
new `loo_fit` caller), `bloonsim/trace/dataset_tables.py` **only** the new function `loo_fit` (coordinate with B1:
B1 owns the rest of the file; B4 appends one function at the end), `bloonsim/economy/checkpoints.py`
(`reserve_schedule(..., priors=None)`, `strongest_rushes(..., p_rush=None)`), `tests/opponent/test_bounds.py`,
`tests/economy/test_checkpoints.py`. Work: 4.2 and 4.3 behind `priors=None` defaults (byte-equal schedule without
priors: a test pins it on a planted belief), `bounds fit --loo` table and refusal thresholds. Done when: the synthetic
priors group of `test_bounds.py:155-159` yields the documented coverage on a hand-built fold, the schedule with a
prior that puts all mass on round 13 picks round 13 first on a planted belief, and `first_dt` moves the fork's send
tick in `_evaluate` only when priors are given.

**B5 `pro-validate` (after B1-B4 merge).** Files: new `tools/pro_holdout.py`, `tests/tools/test_pro_holdout.py`,
`docs/strategy/results/pro_holdout_<date>.md` (summary only). Work: the held-out checks 1 and 3 of section 6 as one
command over the dataset, markdown + JSON summary. Done when: on the synthetic dataset the distances and coverage are
the hand-computed ones; on the three traces it prints the (plumbing) numbers.

**Coordinator steps (not agents):** build the dataset when the auto-recorder has delivered the first batch with its
session log (`tools/build_dataset.py`, RUNBOOK §10 `RUNBOOK.md:556-575`), `loadouts build` (1A.2), `build --pro`, the
`prolines` builder per `(map, loadout)`, the planner owner's `evaluate_lines` on `plans/pro/`, `bounds fit --loo`
(and `--write` only on an Assault group), write `pro.json` with `write_behaviour` (`spot_rank.book = "pro"`,
`spot_rank.targeting = true`, `plans.suffix = "pro"`), the one paired evaluation (6.4) with the bot arm
`search:default,behaviour=pro,loadout=map`, the champion registration.

## 8. Decisions

Decided by the user on 2026-10-25 and folded in above:

* **Loadout per map, data-driven** (section 1A): the loadout table from the recorded top-100 players, weighted by
  frequency and result; book, lines and priors follow the per-map loadout; branch B0. The two searched lines
  (`plans/park.json`, `plans/the_rift.json`) stay champion 0's and are the comparison arm only.
* **Data source = top-100 leaderboard players' matches only**, tagged by name and leaderboard rank in the
  auto-recorder's session log (section 1.3); result-weighted where a winner exists (1.0 / 0.25), equal weights (0.5)
  otherwise; no medals, no rank weighting inside the top 100. *Superseded 2026-10-31, next paragraph.*

**2026-10-31: data source = matches in pro arena rooms, not leaderboard rank.** The dataset is now replay files
harvested headlessly from Battles TV (285 matches on 2026-10-31), whose records carry the arena room but no rank
(`rank: None` for every player), so the top-100 gate kept nothing. Pro = the match was played in a pro arena room
(`dataset_tables.PRO_ROOM_WORDS`: the boss arenas, ZOMG Superdome, BFB Colosseum, tournaments; MOAB Pit and Ceramic
Crucible are below pro level; Card Battle / Defense and roomless records never count; the user's arena order of
2026-10-29), both players of the match, result weights unchanged. One helper decides it everywhere,
`dataset_tables.pro_slots(rec, rank_max=None, pro_rooms=PRO_ROOM_WORDS)`; the leaderboard rank stays an optional extra
(`--rank-max N`, default off) in `loadout.loadouts`, `maps_ai.book build --pro` (`probook.pro_rows`),
`tools/pro_holdout.py`. The loadout table and the spot book pool the two Arena groups by default
(`--group Arena/Default,Arena/FreePowerups_BoostsOnly`: a loadout and a spot are rule-neutral); the book reads
`<dataset>/pro_tables.json` (already room-filtered). Pro lines (`prolines build`, default `Arena/Default`) and the
priors stay per group (sequences and rush timing depend on the rules); a second group's lines would land in the same
`plans/pro/<map>/<key>.json`, so build them with `--out <another plans dir>` until the planner reads per-group lines.
`bounds fit [--loo]` reads the pro rooms by default (`pro_priors.json`; `--loo` over the pro-room matches;
`--all-rooms` = every human match).

**2026-10-31, the first real build (coordinator, 285 pro matches).** `loadouts build`: 528 players of 264 matches on
49 maps; per map the top row has 2 to 7 players (`park` and `the_rift` Farm + Dartling + Glue / Farm + Chipper + Ace,
`interchange` and `snowy_castle` split by side); pooled top Farm + Dartling + Glue (60 players). `book build --pro`
(no scorer): 9245 pro rows from 263 matches, 589 pro spots of 1570 clusters, `validate_book` 0 problems.
`prolines`: with the brief's window (K=12 purchases, K0=6 prefix, 2 edits) **621 of 636 clusters had one member**:
pros of the same loadout agree on the first 4 to 6 purchases and diverge after that (330 Arena/Default sequences,
86 loadouts; the six loadouts with >= 10 players: 161 sequences -> 140 clusters, 19 in clusters of >= 3). The window
is now a build option (`build --k --k0 --max-edit`, recorded in `meta.pro.params`); the lines on main were built with
`--k 6 --k0 3 --max-edit 2` (same six loadouts -> 81 clusters, 86 sequences in clusters of >= 3; the pooled Farm +
Dartling + Glue top cluster has 11 members, weight 8.0): a pro **line is an opening of about six purchases**, the
planner takes over from there (section 3.3). 339 line files under `plans/pro/` (`<map>/<key>.json` + `_pool/`).
`bounds fit --loo`: **refused for both Arena groups** (Arena/Default coverage 0.75 on the 4 traced matches' rushes,
BoostsOnly 0 scored rushes): the replay records leave `cash_before` / `income_before` null (record.py `NULL_FIELDS`),
so no replay rush is scored and the sequences carry no cash gates. Branch `replay-cash` fills them from the replay's
GT series (per-slot cash / income samples every ~2 s) corrected by the player's own purchases, sells and sends in
between, validated against the three traced matches that also exist as replay files; then the dataset is re-extracted
(extractor 3) and lines, priors and the hold-out check are rebuilt.
*Done the same day:* `replay-cash` merged (`docs/live/REPLAY_DUMP_2026-10-29.md` §7g), dataset re-extracted, lines
rebuilt with cash gates, `bounds fit --loo` scores 1900 / 1100 rushes: p75 multiplier 4.2 / 5.0 with coverage 0.79 /
0.80 (refused by the 0.85 gate, which a p75 fit cannot reach with 15 % slack), p90 (`--quantile p90`, new option) 9.8 /
10.3 with coverage 0.92 / 0.91 (accepted). Numbers in `docs/strategy/results/pro_holdout_2026-10-31.md`; decided
there the same day: the lenient preset keeps 4.0 (within 6 % of the p75 fit); p90 is not written (it is the farm tail
and would make the finder more pessimistic, the wrong direction after the paired evaluation).

**2026-10-31, the one paired evaluation (section 6.4): refused.** `behaviours/pro.json` (pro book, targeting) +
`loadout=map` (per-map loadout, pro openings from `plans/pro`) against the best-response rusher: **0-0-80**, champion 0
40-0-40 on the same draws, SPRT H1 for champion 0 (`docs/strategy/results/pro_paired_2026-10-31.md`, with the
reading). The pro arm's income stays at $299 from round 9 to round 20 (the rusher reaches $650): the finders say
"unsafe" at every decision, the arbiter holds every dollar for fixes, the pro line's farm step is never bought, and the
bot dies at round 17-20 to boosted Lead / Ceramic rushes. The pro opening is transplanted without the pro's continuous
eco; the line's eco windows (one member's sends at the 2.0x rate-change threshold) are sparse and overridden anyway.
Attribution runs A (book alone) and B (loadout + openings alone) follow; the design change to make is in the line's
eco policy (section 3.1: a per-round eco rate from the members' sends, not on / off windows) and in how the planner
holds a pro line against the finders' fixes (section 3.3).
*A landed the next day:* the pro book alone 53-0-27 (66 %) vs champion 0's 40-0-40 on the same 80 draws, pairs
9 / 49 / 22, mean score difference -0.163 [-0.295, -0.030] (SPRT undecided by 0.24): **the placement book is a
gain** and goes into the next champion candidate; the loss was the loadout + opening transplant. Branches of the same
day for the openings: `pro-eco-rate` (EcoPolicy.sends_per_round quota, the members' per-round rate stored in the
line's windows), `dec-eco-above-holds` (behaviour keys `eco.above_fix_hold` / `eco.in_danger`, True in pro.json),
and `eval-pro-opponent` (harness opponent replaying a recorded pro slot open loop: the ladder yardstick next to br).
*Rules finding (the pro-opponent branch, 2026-10-31):* the evaluation harness, the planner's line evaluation and the
pool all build `MatchConfig` without a mode, so **every evaluation to date ran Assault / FreePowerups_BoostsOnly**,
while the goal and the pro records are Arena (165 Default, 99 BoostsOnly). The rule stacks differ little
(scratch `mode_diff.py` over `compose_rules`): Medium difficulty, prices, cash, eco and rounds are the same;
Arena drops the Tower Boost / Bloon Boost 3 and Red Hot Spikes 5 limits, Arena/Default allows every power but
MegaBoost with a 4 s global power cooldown instead of forcing the three boosts, plus HUD / border / reward keys.
So Arena/FreePowerups_BoostsOnly is Assault without the boost limits; Arena/Default adds the Sabotage / Economy
powers the sim models only partly (PRO_YARDSTICK §6). The harness gets `--mode` / `--ruleset` (defaults unchanged
so the digests hold), a `pro` game plays its record's mode, and the wave's runs are Arena.
*First recorded-pro opponent run (same day, `docs/strategy/results/pro_opponent_2026-10-31.md`):* pro book
74-0-6, champion 0 78-0-2 on the same 80 draws under the records' Arena rules; the open-loop replay never answers
the bot, so this is a floor that does not separate bots, not a strength measure. About 2.5 % of the pro's inputs
are lost in replay (cash deferrals, lost refs, `invalid_argument` refusals). Next: score survival and income at
round 14 rather than the win; design item: a reacting layer over the replay (recorded build and eco pace, sends
and fixes from the finders).
*Lines rebuilt (same day, `pro-eco-rate` + `pro-line-spots` merged):* all 339 pro lines carry the members'
per-round eco rate (3-round smoothing, an off window only for a 3-round gap, reserve 0, windows split on rate
only: median 5 windows, rates p50 7.5 / p90 37 sends per round, 128 lines end with a genuine eco stop) and, on
per-map lines, the medoid's recorded spot and side on every place step (`position_side`; pool lines none). The
offline evaluation is neutral to both changes, as it should be (the finders are off in it, so neither the eco holds
nor placement quality are scored): rate build broken 7 / violation 33 / eco_adv -7498 -> -7454 per line median,
spots build broken total 2342 -> 2277 (45 lines better, 23 worse, 271 same), medians unchanged
(`docs/strategy/results/pro_lines_eval_2026-10-31_rate.md`, `_spots.md`). The judges of these changes are the
follow yardstick (spot median 106 px before) and the paired Arena run.
*Pro-opponent records read (same day, `pro_opponent_2026-10-31.md` "Losses and early ends"):* 22 of the bot's 74
wins end by round 6 (15 in round 4) with the replayed pro at 0 lives and hundreds of its inputs unplayed: the bot's
early rush kills a pro who built eco-first against an opponent who did not rush, so the win rate measures the
replay's inability to react. All six losses (and both of champion 0's) are side-1 games emptied by one round 13-14
send after no earlier leaks; in two of them champion 0 held the same send with no leak, so the eco-above-holds keys
of `pro.json` are a suspect and the Arena paired run ablates them separately from the book. The next pro-opponent
measure is a scorecard at round 14 (branch `eval-pro-r14`) with the bot at `attack=0`, so the recorded sends arrive.
*Scorecard run read (2026-11-01, `pro_scorecard_2026-11-01.md`):* with the kill finder off the replayed pro still
dies before round 14 in 36 of 80 games (21 by round 6) with the bot at 150 lives: the bot's eco stream through
rounds 2-3 beats openings that leaked those rounds because the real opponent did not send, so the early deaths were
eco pressure, not the rush. Where both are alive at round 14 the bot has +58 lives (median) with -2300 tower value
and +105 income; the pro book and champion 0's book play 75 of 80 pairs identically with the kill finder off. The
recorded-pro opponent is retired as a strength yardstick (it measures replay fidelity); the reacting `proline`
opponent replaces it.

Still open:

* **Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md`) re-ordered everything below.** Lines are openings (§3), the pro knowledge moves
  into the per-round profiles (§3b), the loadout table plays per-map rows only at `n >= 10` (§1A), the champion
  gate leaves `br` (`AGENT_RULES` §4), and no evaluation run happens before the mode, the data filters and the
  live path are settled (owner questions 1-6 in ROADMAP "Pending owner decisions"). The two 2026-11-01 items
  below (eco income target, game-length gate) continue as parts of §3b and §3 respectively.
* **D3 Arena-derived gates in shipped lines.** Ship pro lines with Arena timing gates flagged `gates = "arena"` and
  let the paired evaluation judge, or hold the lines until private Assault matches exist (section 5)? Recommendation:
  ship flagged; the book, the loadout and the order are rule-neutral and the finders' gate catches a timing that
  breaks a checkpoint.
* **D5 Lobby pick live.** The per-map loadout is chosen by `loadouts.choose()`; in a live match the lobby pick is a
  UI step nothing in `bloonsim/live/` performs (1A.1). Does the user pick from the table by hand, or does the live
  actuator get a lobby step? Not needed for the paired evaluation.
* **Eco income target** (designed 2026-11-01, `docs/decision/ECO_INCOME_TARGET_2026-11-01.md`): the pro arm has
  lost every paired Arena run on income (frozen at $299 by round 9 without the floor; $381 at round 17 with it,
  rusher $634). If the floor build's run (`pro_paired_2026-11-01.md`) still loses to champion 0, the eco floor's
  licence becomes the deficit against the pro income curve's p50 at the next round's start (behaviour key
  `eco.target`, flat past round 22; curve in `bloonsim/economy/income_curve.json`), Opus branch `dec-eco-target`,
  judged by the same paired run.
* **Game-length gate for line members and loadout rows** (found 2026-11-01, `pro_paired_2026-11-01.md`
  Reading): the line builder clusters every pro sequence whatever its length, and a one-member cluster wins the
  line on weight = the result weight, so a 4-round game the opponent surrendered is a full line (the_rift
  `BananaFarm+Bloonchipper+MonkeyAce`: no eco window, the bot's income stays $250 for 14 rounds, side 1 dies at
  round 3). Over the 339 lines: 303 have one member; the medoid game ended before round 10 in 24 and before round
  14 in 84 (dataset: 29 surrenders, 24 disconnects of 320). Fix: `prolines build --min-rounds N` (default 10;
  recorded in `meta.pro.params`) drops rows with `last_round < N` before clustering, and the loadout table's
  `build` drops the same games; then rebuild the lines and the table, `prolines evaluate`, and the paired run.
  Scan of the 339 lines (2026-11-01): 9 lines have no eco window, 8 of them from games of 1-4 rounds; a gate at
  10 rounds drops 24 lines (20 per-map, 4 pool) and keeps 315, at 14 it would drop 84. The loadout table's two
  per-side splits (interchange, snowy_castle) rest on right-side top rows of 2 games; the same branch adds a
  split guard (`split_top_min_n` = 3: both sides' top rows need 3 games) and leaves `min_n` alone (the top `any`
  row has 1 game on 8 of the 50 maps and 2 on 19). Opus branch `pro-min-rounds`, queued behind `dec-eco-target`
  (core cap).
