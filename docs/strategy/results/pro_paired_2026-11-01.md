### pro book + pro lines (floor build, eco floor, reaction-cash fixes) vs br under Arena; ablation champion 0 book without lines

2026-11-01, commit `c5979b4`, seed 1, 40 games (5 maps x 2 sides per block, batch 40, max 40), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/FreePowerups_BoostsOnly (40 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (40 games).
Versions: behaviour `pro` `cba955ccd803e00c` (not a registered champion), compute `default` `716c2274fa018f76`, opponent model `a157bde22f0e3f20`, decider `f81bcdf4a95e1499`, engine `6cd5deb033461bdd`, commit `c5979b4`.

**Overall: 6-0-34 15% [7, 29] (W-D-L, score [95% CI]), Elo -301 [-448, -155].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -4.44 in [-2.94, +2.94] -> **H0** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| park | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| offside | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| offside | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| interchange | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| interchange | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| snowy_castle | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| snowy_castle | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| all | 0 | 6-0-14 30% [15, 52] | -147 [-308, +13] |
| all | 1 | 0-0-20 0% [0, 16] | -645* [-inf, -287] |

Bot deaths 34/40, death round {3: 4, 10: 1, 13: 1, 14: 4, 16: 1, 17: 6, 19: 4, 20: 4, 21: 1, 22: 1, 23: 5, 32: 2} (q10/50/90 [3, 17, 23]); leaks in 33 games, leak time q10/50/90 28/58/340 s, first-leak round q10/50/90 [1, 2, 23]; lives lost by round {'1-5': 1229, '6-10': 199, '11-15': 804, '16-20': 1404, '21-25': 76, '31-35': 252}.

Exploitability (killfinder): best response won 34/40; kill by an attempt (bot dead within 60 s of it) in 60% of games, lethal rush predicted in 75% (first predicted kill round q10/50/90 [10, 17, 21], 1863 finder forks/game); killing families {'ZebraSpaced +boost': 6, 'LeadSpaced+c+r +boost': 4, 'ZebraSpaced+MOABSpaced +boost': 3, 'ZebraSpaced': 3, 'ZebraSpaced+c+r +boost': 2, 'LeadGroup +boost': 1, 'ZebraSpaced+PinkSpaced +boost': 1, 'LeadSpaced+r +boost': 1, 'ZebraSpaced+LeadSpaced +boost': 1, 'BFBSpaced +boost': 1, 'BlackSpaced+LeadSpaced +boost': 1}, kill rounds {13: 1, 14: 4, 16: 1, 17: 3, 19: 4, 20: 4, 21: 1, 22: 1, 23: 5}; 1.3 attempts/game (rounds q10/50/90 [12, 20, 21], 45% of attempts killed), families tried {'ZebraSpaced': 16, 'BFBSpaced +boost': 8, 'ZebraSpaced +boost': 7, 'ZebraSpaced+MOABSpaced +boost': 6, 'LeadSpaced+c+r +boost': 5, 'ZebraSpaced+c+r +boost': 2, 'LeadSpaced+WhiteSpaced +boost': 1, 'LeadGroup +boost': 1}.

Scorecard at round 14 (40 games, 6 ended before the round: bot dead before it in 6, opponent in 0): bot alive 34/40 (85%), opponent alive 40/40; bot minus opponent over the 34 games with both alive at the round:

| field | mean diff (n=34) | median diff (n=34) |
|---|---|---|
| lives | -25.4 | -15.0 |
| cash | +285.8 | +184.1 |
| income | -222.2 | -249.0 |
| tower_value | +1922.2 | +1970.0 |
| towers | +0.2 | +0.0 |
| tiers | +2.9 | +2.0 |

**Ablation `behaviour=default,loadout=none`** (`search:default,behaviour=pro,behaviour=default` on the same 40 games): variant vs opponent 22-0-18 55% [40, 69], Elo +35 [-72, +141]; pairs variant-better / equal / worse 17 / 22 / 1, pair Elo +147 [+32, +263], mean score difference +0.400 [+0.231, +0.569]; SPRT on the pairs: LLR +1.89 in [-2.94, +2.94] -> **undecided**.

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

Scorecard pairs (variant vs bot on the same 40 games): survival better / equal / worse 6 / 34 / 0; income difference better / equal / worse 37 / 0 / 3 (mean +196.6).

Wall 5872 s, 0.014 games/s on 8 workers.

#### Reading (coordinator, 2026-11-01)

Against `pro_paired_2026-10-31.md` (the same bot without the eco floor, the reaction-cash fix and the floor-build
lines): the pro arm goes from 0-0-40 to **6-0-34**, champion 0 scores 22-0-18 again on the same draws, and the pairs
for champion 0 narrow from 22 better / 18 equal / 0 worse (pair Elo +215) to **17 / 22 / 1 (+147, SPRT undecided)**.
A real gain, still a clear loss: the pro arm is alive at round 14 in 34 of 40 games where champion 0 is alive in 40,
and where both the pro arm and the rusher are alive at round 14 the pro arm has **-249 income** (median; champion 0:
-5), +184 cash and +1970 tower value. The floor bought the line's towers and kept the quota's cheap sends going
(income no longer frozen at $299), but the quota is a few cheap sends a round where the rusher ecos continuously, so
the deficit the 10-31 run diagnosed is smaller, not gone. Deaths: 4 at round 3 (openings that leak rounds 1-3, 1229
lives lost in rounds 1-5 over 40 games), then rounds 14-23 to boosted Zebra / Lead rushes (median death round 17,
as before; the rusher's first predicted kill round moves from 12 to 17).

**Per cell (map x side), from the run's JSON: the games of a cell play alike (same income at round 14 to the
dollar across its four seeds), and the result follows the line's eco.** Income at round 14 and the cell's result:
interchange side 0 **$526-559, 3-1**; snowy_castle side 0 **$494-522, 3-1** (wins at round 28-32, no leak before
round 32); park $313-319 both sides, 0-8; offside $295 both sides, 0-8; interchange side 1 $267, 0-4; snowy_castle
side 1 $274, 0-4; the_rift **$250 on both sides** (not one eco send in 14 rounds), side 0 0-4 (dead at round 19 to
boosted Zebras), side 1 **dead at round 3 in all four games** (tower value $3450, the opening leaks from round 1 and
the bot's own eco stream finishes it, the DUDOSAR/0 pattern of `pro_scorecard_2026-11-01.md`). So: the two cells
whose income reaches about the pro median at round 14 (p50 $488, `docs/decision/ECO_INCOME_TARGET_2026-11-01.md` §2)
win 6 of 8; the eight cells whose income stays at $250-320 win 0 of 32 (how the two cells got there, the
quota alone cannot explain: snowy_castle's line carries 1 send a round from round 4; a decision log will say). The side split is the
loadout table's per-side rows (`loadouts.json`): interchange and snowy_castle have `right` rows whose top loadout
rests on 2 pro games each (left: 5 and 2) and resolves to a one-member line with eco off from round 3 or 4
(interchange right `BananaFarm+MonkeyApprentice+SuperMonkey`: eco r2 at 10 a round, off r3, 0.67 from r10;
snowy_castle right: the pool line `BananaFarm+MonkeyBuccaneer+MortarTower`); park, offside and the_rift have one
`any` row for both sides, and the_rift's line (`BananaFarm+Bloonchipper+MonkeyAce`, one member) has **no eco
window at all**. The recorded spots' `position_side` fallback is not the first suspect any more.

**Decision.** The pro behaviour is not registered as a champion candidate. The next lever is the one designed while
this run was going: the eco income target (`docs/decision/ECO_INCOME_TARGET_2026-11-01.md`, branch
`dec-eco-target`, started 2026-11-01), judged by the same paired run with `eco.target = "p50"` in `pro.json`. The
side-1 asymmetry is diagnosed in parallel.
