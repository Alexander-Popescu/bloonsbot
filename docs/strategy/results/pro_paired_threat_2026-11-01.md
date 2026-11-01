### pro book + openings + threat classes (watch / react / pre-empt, profile tolerance, 5-sample vote) vs br under Arena; ablation champion 0

2026-11-01, commit `4a702c6`, seed 1, 40 games (5 maps x 2 sides per block, batch 10, max 40), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/FreePowerups_BoostsOnly (40 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (40 games).
Versions: behaviour `pro` `998cbb538b6e9161` (not a registered champion), compute `default` `716c2274fa018f76`, vote 1 samples (threat 5, majority), opponent model `a157bde22f0e3f20`, decider `14c60a69397def9b`, engine `6cd5deb033461bdd`, commit `4a702c6`.

**Overall: 0-0-40 0% [0, 9] (W-D-L, score [95% CI]), Elo -763* [-inf, -407].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -6.17 in [-2.94, +2.94] -> **H0** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| park | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| offside | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| offside | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| interchange | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| interchange | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| snowy_castle | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| snowy_castle | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| all | 0 | 0-0-20 0% [0, 16] | -645* [-inf, -287] |
| all | 1 | 0-0-20 0% [0, 16] | -645* [-inf, -287] |

Bot deaths 40/40, death round {3: 17, 4: 11, 5: 2, 6: 2, 8: 2, 10: 3, 13: 1, 14: 1, 16: 1} (q10/50/90 [3, 4, 10]); leaks in 40 games, leak time q10/50/90 34/52/112 s, first-leak round q10/50/90 [1, 2, 2]; lives lost by round {'1-5': 4727, '6-10': 965, '11-15': 229}.

Exploitability (killfinder): best response won 40/40; kill by an attempt (bot dead within 60 s of it) in 5% of games, lethal rush predicted in 5% (first predicted kill round q10/50/90 [8, 8, 14], 326 finder forks/game); killing families {'ZebraSpaced+c+r +boost': 2}, kill rounds {13: 1, 14: 1}; 0.1 attempts/game (rounds q10/50/90 [10, 12, 14], 67% of attempts killed), families tried {'ZebraSpaced+c+r +boost': 2, 'WhiteSpaced +boost': 1}.

Scorecard at round 14 (40 games, 38 ended before the round: bot dead before it in 38, opponent in 0): bot alive 2/40 (5%), opponent alive 40/40; bot minus opponent over the 2 games with both alive at the round:

| field | mean diff (n=2) | median diff (n=2) |
|---|---|---|
| lives | -106.0 | -106.0 |
| cash | +203.7 | +203.7 |
| income | +24.2 | +24.2 |
| tower_value | -1000.0 | -1000.0 |
| towers | +0.5 | +0.5 |
| tiers | +3.0 | +3.0 |

**Ablation `behaviour=default,loadout=none`** (`search:default,behaviour=pro,behaviour=default` on the same 40 games): variant vs opponent 22-0-18 55% [40, 69], Elo +35 [-72, +141]; pairs variant-better / equal / worse 22 / 18 / 0, pair Elo +215 [+89, +341], mean score difference +0.550 [+0.394, +0.706]; SPRT on the pairs: LLR +2.75 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| park | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| the_rift | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| offside | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| interchange | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| interchange | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| snowy_castle | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| snowy_castle | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |

Scorecard at round 14 (40 games, 0 ended before the round: variant dead before it in 0, opponent in 0): variant alive 40/40 (100%), opponent alive 40/40; variant minus opponent over the 40 games with both alive at the round:

| field | mean diff (n=40) | median diff (n=40) |
|---|---|---|
| lives | +0.1 | +0.0 |
| cash | +223.0 | +124.3 |
| income | -12.1 | -4.6 |
| tower_value | +78.8 | +75.0 |
| towers | +0.1 | +0.0 |
| tiers | +0.6 | +1.0 |

Scorecard pairs (variant vs bot on the same 40 games): survival better / equal / worse 38 / 2 / 0; income difference better / equal / worse 11 / 0 / 29 (mean -13.4).

Wall 6878 s, 0.012 games/s on 5 workers.


## Reading (2026-11-01 evening, the week's one paired run)

**Result: 0-0-40, every game lost, on every map and side.** This morning's run of the same pro arm (full pro
lines, before the openings rebuild and the threat classes) was 6-0-34 with a median death at round 17. Tonight the
median death is round 4 (17 games died at round 3, 11 at round 4), the first leak comes in round 1-2, and 4727 of
the 5921 lives lost were lost in rounds 1-5. The champion-0 arm on the same 40 games went 22-0-18 and never died
before round 14 (pairs 22 better / 18 equal / 0 worse). So the pro arm got much worse early, and the change is in
what was merged today: the openings rebuild (commit 98f8b49: six purchases, no `min_cash`, the player's own
default eco instead of the pro's eco windows) and the threat classes (4a702c6).

**What the decision log shows** (two logged games on park, `tools/evaluate.py --log-dir`, bot side 0, game 0):

1. Round 1, tick 364: the opening's first step, a Dartling Gun ($750), is bought at once (cash 900).
2. Round 2: five eco sends, then a threat think (12 Blue spaced) asks for the opening's next step (the $850
   Dartling upgrade) by tick 1439. Cash is 779, so the bot holds from tick 1480 to 1804 while the rusher's reds
   (three RedGroup1, first spawn tick 1463) leak one life at a time past the Dartling.
3. Tick 1804: the upgrade is bought (cash 184 left). Ticks 1810-1990: eight eco sends in a row, cash 34. Eco
   runs although the threat verdict is "unsafe" (`eco.floor`, `eco.above_fix_hold`, `eco.in_danger`, all true in
   pro.json since 2026-10-31 / 11-01, let the window's eco go out before and above the fix hold).
4. Round 3: a fix (Glue Gunner $325) is needed by tick 2519 with cash 96; it is bought at tick 2524 when the
   payout lands; by tick 2530 eco has the cash down to 40 again; the next fix is needed at tick 2668 with cash
   15 and is dropped. The bot accepts leaks "within tolerance" every think (10-13 Blue spaced: -11 to -14 lives)
   and the Dartling with its upgrade ($1600 on the board) still leaks plain red eco bloons. Dead at round 5.

**Two causes.**

* **A. The rebuilt openings have no cash rhythm.** The old full lines carried the pro's own eco windows (off in
  rounds 0-1 and 3-7 on park, 4.5 sends per round in round 2, and so on) and a `min_cash` per step (the cash the
  pro had when buying it, e.g. $1125 before the Dartling), so eco paused while the line saved for its next
  purchase. The rebuilt openings have `min_cash` 0 and the meta strategy's default eco (start round 2,
  throughput, no quota), so between purchases the eco rung spends every dollar and the bot never has the cash
  to react to a rush. The threat classes are not the cause: the holds in the log are ordinary fix holds that
  cannot be paid.
* **B. Nobody aims the Dartling Gun.** With the rebuilt loadout table every one of the 39 maps plays the pooled
  row BananaFarm+DartlingGun+GlueGunner (a per-map row needs 10 games, the per-map rows have 2-5), whose opening
  is Dartling first, so all 40 games opened with a Dartling; 60 of the 319 stored openings open with a Dartling
  and 92 carry a Dartling or Mortar. In the real game a Dartling fires at the mouse pointer; the pros
  in the recordings aim it by hand all game (the D9 yardstick lists "Dartling aim x30" among the human
  reactions). No bot player ever sends a `SetAimPoint` action, and the engine's stand-in for an un-aimed manual
  tower is "fire at the first bloon anywhere on the track" (global First, no range check), so most darts fly at
  bloons out of reach and plain reds leak past a $1600 Dartling. This was already visible this morning: park
  had 4 deaths at round 3 in the 6-0-34 run.

**What to do (in this order).**

1. Openings keep the pro's `min_cash` per step (the old builder's rule: the pro's cash at the purchase, capped
   at 1.5x the price), so the default eco pauses while the line saves for its next purchase. The pro's eco
   windows stay out (they under-eco against the rusher: this morning's finding, $250-320 income at round 14
   against $508 without lines). Rebuild the 319 openings, rerun the unit tests and the D9 score, no paired run.
2. Aim the Dartling: the decision player sends `SetAimPoint` for each Dartling (and Mortar) every decision at
   the first bloon within its reach, or at the track point in reach with the most bloons when none is in
   range; the same action goes to the live game through the input ring. Until that exists, the loadout table
   should not pick a Dartling row for the bot (a `playable` filter on the pooled row).
3. Then the one paired run of next week, same arms.

The eco income target branch (dec-eco-target, merged after this run) adds a floor under eco, not a ceiling; it
stays unset in pro.json until cause A is fixed, since the problem tonight is too much eco at the wrong moments,
not too little.
