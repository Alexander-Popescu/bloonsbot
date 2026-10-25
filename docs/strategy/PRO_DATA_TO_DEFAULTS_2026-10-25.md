# From recorded pro matches to the bot's defaults (design, 2026-10-25)

User demand (verbatim): "you were supposed to pull default strategies / placements from pro level play".

Today champion 0's defaults are hand-built: the spot book is a path-coverage formula (`bloonsim/maps_ai/spots.py`,
`book.json`), the simulated-damage book is opt-in (`maps_ai/simscore.py`, `book_sim.json`, behaviour
`behaviours/place_sim.json`), the lines are the hand-written `meta` strategy plus two searched lines
(`bloonsim/players/strategies/meta.json`, `bloonsim/decision/plans/{park,the_rift}.json`), and the opponent model's
priors are defaults (`bloonsim/decision/bounds.json:61-63`: `"fit": {"source": "defaults (no recorded Assault / Boosts
Only match yet)"}`). The real-match pipeline exists (ROADMAP D5, `docs/ROADMAP.md:871-893`) and is read today only by
the kill finder's defender delay (`bloonsim/decision/killfinder.py:109-115`) and the anytime loop's threat order
(`bloonsim/decision/player.py:2644-2658`, `verdicts.py:430-437`), both only when a `SearchPlayer.priors` object is
attached (`player.py:196-198`); no default behaviour attaches one, and no book or line comes from the data.

This document designs the path from recorded matches to **champion-candidate defaults**: a pro spot book
(`book_pro.json`), pro opening lines (`decision/plans/pro/<map>.json`), and fitted opponent priors, each validated
against held-out matches, then one paired evaluation (pro defaults vs today's defaults) run by the coordinator
(`docs/AGENT_RULES.md` §1). Recording itself (the Battles TV auto-recorder) is another agent's design
(`docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`) and is not covered here.

One rule shapes everything below: `decision/behaviours/default.json` is champion 0 and is never edited
(`bloonsim/train/behaviours.py:15-17, 40, 96-97`). "Default" therefore means: a new behaviour file written with
`write_behaviour` (`train/behaviours.py:88-107`) that names the pro book, the pro plans directory and the fitted
preset, evaluated once against champion 0 in a paired run, and registered in `decision/champions.json` when it wins
(`bloonsim/decision/champions.py:34, 65, 171`). Nothing here edits `default.json`, `book.json` or `meta.json`.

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
3. **The loadout is a default too.** Pro openings are per loadout (Ninja / Farm / Boomerang, Glue / Farm / Dartling,
   Apprentice / Farm / Glue + Heli, Ninja / Tack / Glue / Mortar in these traces); the bot plays Chipper / Farm /
   Apprentice (`bloonsim/players/strategies/meta.json:30`). A pro book and pro lines for the bot's current loadout
   will have almost no direct data; the data say which loadouts strong players bring. Decision D1 (section 8) asks
   whether the loadout follows the data.
4. **Every output plugs into an existing hook**: the book through `spot_rank.book` (`bloonsim/decision/behaviour.py:
   356-364, 397-398`; `bloonsim/players/scripted.py:1243-1269`), the lines through `plans.suffix`
   (`bloonsim/decision/player.py:200-217`; `planner.Planner.line_for`, `planner.py:1103-1112`), the priors through
   `OpponentCashModel.from_priors` / `bounds fit --write` (`bloonsim/decision/bounds.py:197-230, 613-651`) and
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
watched to the end, `docs/ground_truth/RUNBOOK.md:551-552`). Rank: no field (next section). These numbers are
plumbing; the design is for the tens-to-hundreds of matches the auto-recorder will bring.

### 1.3 What is missing

**Rank / identity.** The trace carries no player identity: the header has `format, version, game, uuid, pid,
unix_time, slide, every, frame_semantics, match{index, local_slot, spectating, live_online}` (read 2026-10-25); the
`match` record is slots, screen size, rects and vtables (`bloonsim/trace/format.py:110-112`); the `setup` record is
slot, side, mode, difficulty, map, rules, towers, powers (`format.py:115-116`, decoded `reader.py:76-90`). No
rank, medal count, name or profile id anywhere. Consequence: "pro" today means "a player shown on Battles TV",
weighted by the recorded result only. Needed from the recorder (the auto-recorder design owns the capture): a per-slot
`rank` / medal field in `setup` or a `note` record, carried into the match record as `players[slot].rank` (schema
version 2, `dataset.py:64-67`). Until then the win weight (section 2.2) is the only quality signal.

**Placements.** Present: tower type, side-local position, map, side, round, dt, the tower's later upgrades (so the
tier stage at every later round is known), sold or kept, and the final tiers. Missing: (a) `cash_before` /
`income_before` on the `PlaceTower` / `UpgradeTower` action (the state scan has it, `dataset.py:320-326`, but
`_decisions` does not write it); (b) the tower's targeting mode as a property of the placement (today a separate
`SetTargeting` action with `tower` ordinal and `mode`, `dataset.py:455-456`; the frame also records `target_mode` per
tower, `format.py:132-134`, which the deriver reads but the record does not keep per tower); (c) a per-placement
outcome: did this tower stand at the end, was it sold within N rounds (sells are recorded, `dataset.py:452-454`, so
this is a derivation, not a capture gap); (d) the win weight. (a)-(d) are `EXTRACTOR_VERSION` 2 work in `_decisions`
and a new `placements` table in `dataset_tables` (branch `pro-extract`, section 7).

**Openings.** Present: first 5 placements with round / dt, their upgrades before round 6, the opening key (first three
types), `round_state` cash per round start. Missing: (a) the **merged purchase sequence** (place and upgrade
interleaved in purchase order, as a `BuildStep` list is, `bloonsim/players/scripted.py:78-98`); today's `openings[]`
separates placements from upgrades and caps both; (b) cash and income at each purchase (the line's `min_cash` gate,
`bloonsim/decision/lines.py:63-66, 348-357`); (c) the eco behaviour alongside the build (which sends, from which
round, how much cash kept back: the `EcoWindow` fields, `lines.py:52-58`); `send_timing` and `eco[map][round]` have
the aggregate, not the per-player sequence; (d) N beyond 5 placements (a line runs to round 22+; `meta.json` has 44+
steps). All derivable from `actions` + `series` + `sends` once (a) of the placements gap lands.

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

Weight `w` per row (the match result, `dataset.py:493-502`): the winner's placements 1.0, the loser's 0.25 (a loser's
early board is still a strong player's board; the late board less so), both 0.6 when `winner` is None and the row's
player is `leader`, 0.4 for the trailing player; a sold tower keeps its weight for the stages it stood (a farm sold
at round 12 says where to farm until round 12) but counts 0 for `kept`. When a `rank` field exists (1.3) multiply by
a rank factor (top rank 1.0, decreasing; the exact table is a parameter of the builder, not a rule).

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
    "built": "2026-..", "min_support": 2.0, "weights": {"winner": 1.0, "loser": 0.25, "leader": 0.6, "trailer": 0.4},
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
(`lines.py:238-249`) and saved as `decision/plans/pro/<map>.json` (or `plans/pro/_loadout_<key>.json` for the pooled
fallback) with `meta = {"pro": {cluster id, members, weights, dataset manifest sha256}}`.

Round numbers: the record's `r` is the acting player's round at that tick (`dataset.py:364-371`; HUD rounds, as the
Observation's, `meta.json:17`), the same convention as `min_round`.

### 3.3 How the planner holds a pro line

`SearchPlayer` attaches the map's stored line from `decision/plans/` or, when the behaviour names `plans.suffix`,
from `decision/plans/<suffix>/` (`player.py:200-217`; `Planner.line_for`, `planner.py:1103-1112`; a map without a file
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
the test `test_stored_lines_pass_the_regression_gate` runs it on `PLANS_DIR` (`tests/decision/test_planner.py:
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

What the finders cannot judge: the pro line's **loadout**. A line's `base.towers` must be a loadout the bot plays
(`MatchInfo.my_towers`; `scripted.py:740-742`), and the kill / vulnerability finders fork the bot's own towers. With
decision D1 = "the bot's loadout is fixed", only pro sequences of that loadout (or towers of it) convert; the rest
feed the opponent model (what the opponent's board looks like at round r: `eco[map][round].board_spent`,
`dataset_tables.py:368-389`).

## 4. Rush timing and cash priors -> the opponent model

### 4.1 Which fields the fit sets

`bounds.json` names them (`bounds.json:10`, the `fitted` doc string): `rush_income_mult` = p75 of `cash_before /
income_before` at rushes, `bank_k` = median `payouts_since_eco_send`, `bank_frac` = median `bank_rate`, `bank_k_full`
moving with `bank_k`; `bounds.FITTED = ("rush_income_mult", "bank_k", "bank_k_full", "bank_frac")` (`bounds.py:91`),
implemented in `OpponentCashModel.from_priors` (`bounds.py:197-230`, reads `priors.rush_size` =
`dataset_tables.build_priors` lines 501-520) and written by `python -m bloonsim.decision.bounds fit --write` into the
`lenient` preset with `fit.source` (`bounds.py:619-651`). The group default is the first `Assault/*` group, else the
first group (`bounds.py:636-637`). Not identifiable and never fitted: `income_pos`, `slack_frac`, `horizon_rounds`,
`powers`, `reserve_cap_*`, `eco_send_min_ratio`, `bank_min_round` (`bounds.json:11`; DESIGN §9.4
`DESIGN.md:3260-3265`). Per-type overrides use the same keys (`bounds.json:64-75`; `optype_hooks.BY_TYPE_KEYS`,
`bloonsim/decision/optype_hooks.py:37`; types `optype.TYPES`, `optype.py:62`) and today come from pool games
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
| Tower choice / loadout frequencies | Yes for the three chosen towers | Drop the lottery tower (`lottery_from_loadouts`) from loadout keys | No |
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

1. **Book reproduces the pros.** For each held-out match and each placement of a tower type the book covers: the
   distance from the recorded position to the nearest `book_pro` spot of that type on that side. Targets: median <=
   8 px (`simscore.GRID_PX`, `simscore.py:118`) and p90 <= 20 px (`MIN_SEP_PX`, line 119), and strictly smaller than
   the same statistic for `book.json` and `book_sim.json` (which know nothing of the pros). Report per map / side /
   tower; `side_source = "mirror"` spots reported separately (the transfer's error). Tool: `python -m
   bloonsim.maps_ai.book validate --pro --holdout` (reads `pro.clusters` and the dataset).
2. **Pro lines survive the finders.** Every shipped pro line has a complete `meta.eval` under the default
   `EvalConfig` (`planner.py:97-146`) with no checkpoint broken that the pro held (`gate`, `planner.py:1026-1080`),
   and the D9 human positions (`bloonsim/trace/humanpos.py:1-60`; fixture `tests/decision/fixtures/d9_human_positions.jsonl`,
   `DESIGN.md:2772-2775`) of the held-out match replayed with the pro line's board (the finders' agreement rate,
   `DESIGN.md:2777-2786`) does not fall below today's.
3. **Priors predict held-out rush cash.** The leave-one-match-out coverage of 4.2 (about 90 %), fold spread <= 20 %,
   and `p_rush` log-loss on held-out sender-rounds better than the `all` cell (the back-off's last resort,
   `dataset_tables.py:584-586`).
4. **The one paired evaluation (coordinator).** `tools/evaluate.py --bot search:default,behaviour=pro --opponent br`
   vs champion 0 on identical draws, the five competitive maps (`bloonsim/eval/harness.py:93`), 200 pairs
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

**B1 `pro-extract` (starts now).** Files: `bloonsim/trace/dataset.py`, `bloonsim/trace/dataset_tables.py`,
`tools/build_dataset.py`, `tests/trace/test_dataset_tables.py`, `tests/trace_real/test_dataset_real.py`. Work:
(a) `cash_before` / `income_before` on every decision action (`_decisions`, `dataset.py:390-465`, from
`StateScan.cash_before`, `dataset.py:320-326`); `EXTRACTOR_VERSION = 2`, `SCHEMA_VERSION = 2`, the manifest's
stale check already flags old records (`tools/build_dataset.py:60-71`); (b) `players[slot].rank = None` placeholder
read from a `setup`/`note` field when the recorder provides one (name the field here so the auto-recorder design can
match it); (c) tables `placements` (section 2.2 columns: per placement the tier stage per later round from the
upgrade history, `sold_round`, `kept`, ordered targeting modes, `weight` from `result`) and `sequences` (section 3.1);
(d) `--check` prints placements per map / side / tower and sequences per loadout. Done when: the mine and park
records re-extract with the new fields (`independent_counts` unchanged), `placements` for park lists the 23 rows of
section 1.2 with the right weights (leader 0.6 / trailer 0.4), `sequences` for park slot 1 starts
`T:MonkeyFarmer, T:BananaFarm, U:1.0, T:DartlingGun, ...`, synthetic tests cover a sold tower, a lottery loadout and a
`winner` record.

**B2 `pro-book` (starts now; real clusters wait for volume).** Files: `bloonsim/maps_ai/book.py`, new
`bloonsim/maps_ai/probook.py`, `bloonsim/decision/behaviour.py` (lines 356-364 and 397-398 only), `tests/maps_ai/
test_probook.py`, `tests/decision/test_behaviour.py` (one test). Depends on B1's `placements` table **shape** only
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

**B3 `pro-lines` (starts now; real lines wait for volume).** Files: new `bloonsim/decision/prolines.py`,
`bloonsim/decision/planner.py` (only `gate`'s tests parametrisation, not the gate), `tests/decision/test_prolines.py`,
`tests/decision/test_planner.py` (the two stored-lines tests take a plans dir). Depends on B1's `sequences` shape.
Work: the sequence clustering of 3.2, medoid, gates from quantiles, eco windows from the members' sends, `Line`
construction through `line_from_dict` with `base` = the `meta` line's base and the cluster's loadout, `plans/pro/`
writer with `meta.pro` provenance and no `meta.eval`, and a `--report` listing clusters per map / loadout. Done when:
the synthetic two-player sequences produce a validated `Line` whose `describe()` is the expected one, `min_round` /
`by_round` / `min_cash` equal the hand-computed quantiles, `ensure_steps_match` holds between two lines of one
cluster, and a `LinePlayer` on the generated line plays to round 6 on park in a headless match with 0 rejected actions
(`needs_game_data`). The slow `evaluate_lines` on real pro lines is the planner owner's step, not this branch.

**B4 `pro-priors` (starts now; `--write` waits for Assault data).** Files: `bloonsim/decision/bounds.py` (CLI and a
new `loo_fit` caller), `bloonsim/trace/dataset_tables.py` **only** the new function `loo_fit` (coordinate with B1:
B1 owns the rest of the file; B4 appends one function at the end), `bloonsim/decision/checkpoints.py`
(`reserve_schedule(..., priors=None)`, `strongest_rushes(..., p_rush=None)`), `tests/decision/test_bounds.py`,
`tests/decision/test_checkpoints.py`. Work: 4.2 and 4.3 behind `priors=None` defaults (byte-equal schedule without
priors: a test pins it on a planted belief), `bounds fit --loo` table and refusal thresholds. Done when: the synthetic
priors group of `test_bounds.py:155-159` yields the documented coverage on a hand-built fold, the schedule with a
prior that puts all mass on round 13 picks round 13 first on a planted belief, and `first_dt` moves the fork's send
tick in `_evaluate` only when priors are given.

**B5 `pro-validate` (after B1-B4 merge).** Files: new `tools/pro_holdout.py`, `tests/tools/test_pro_holdout.py`,
`docs/strategy/results/pro_holdout_<date>.md` (summary only). Work: the held-out checks 1 and 3 of section 6 as one
command over the dataset, markdown + JSON summary. Done when: on the synthetic dataset the distances and coverage are
the hand-computed ones; on the three traces it prints the (plumbing) numbers.

**Coordinator steps (not agents):** build the dataset when the auto-recorder has delivered the first batch
(`tools/build_dataset.py`, RUNBOOK §10 `RUNBOOK.md:556-575`), run `build --pro`, the `prolines` builder, the planner
owner's `evaluate_lines` on `plans/pro/`, `bounds fit --loo` (and `--write` only on an Assault group), write
`pro.json` with `write_behaviour`, the one paired evaluation (6.4), the champion registration.

## 8. Decisions for the user

* **D1 Loadout.** Keep Chipper / Farm / Apprentice (`meta.json:30`) and let the pro data shape only spots and timing
  for those towers (little direct data: 1 Apprentice placement in 34), or let the recorded loadout frequencies (x win
  weight) pick the bot's default loadout per map, with the pro lines of that loadout? The second is what "default
  strategies from pro play" literally means and the engine replays every tower seen (the deriver replays Heli, Ace,
  Super, Dartling, Mortar in these traces); it also means the kill / vulnerability finders, book and lines are
  rebuilt for new towers and the two searched lines (`plans/park.json`, `plans/the_rift.json`) are no longer the
  comparison. Recommendation: data-driven loadout per map, decided after the first 30 recorded default-rules matches
  show the frequencies; until then B1-B5 are loadout-agnostic.
* **D2 Win weighting without a winner.** The weights of 2.2 (winner 1.0 / loser 0.25 / leader 0.6 / trailer 0.4) are
  a proposal; recordings watched to the end (RUNBOOK §10 item 4) make `winner` available and the leader weights
  moot.
* **D3 Arena-derived gates in shipped lines.** Ship pro lines with Arena timing gates flagged `gates = "arena"` and
  let the paired evaluation judge, or hold the lines until private Assault matches exist (section 5)? Recommendation:
  ship flagged; the book and order are rule-neutral and the finders' gate catches a timing that breaks a checkpoint.
* **D4 Rank capture.** Ask the auto-recorder design to capture the players' rank / medals per slot (the only quality
  signal besides the result); until then "pro" = "shown on Battles TV".
