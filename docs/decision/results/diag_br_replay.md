### diag-br replay: current defaults vs br (variants: old-approx, vuln_finder=0, old-approx+vuln_finder=0)

2026-10-18, commit `964eec6`, seed 1, 40 games (5 maps x 2 sides per block, batch 40, max 40), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 13-0-27 32% [20, 48] (W-D-L, score [95% CI]), Elo -127 [-240, -14].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -2.43 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| park | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| the_rift | 1 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| offside | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 1 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| shipwreck | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| shipwreck | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| hydro_dam | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| hydro_dam | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| all | 0 | 6-0-14 30% [15, 52] | -147 [-308, +13] |
| all | 1 | 7-0-13 35% [18, 57] | -108 [-262, +47] |

Bot deaths 27/40, death round {19: 4, 20: 4, 21: 7, 22: 4, 23: 4, 25: 1, 29: 1, 32: 2} (q10/50/90 [19, 21, 29]); leaks in 27 games, leak time q10/50/90 235/429/582 s, first-leak round q10/50/90 [10, 21, 25]; lives lost by round {'1-5': 4, '6-10': 90, '11-15': 149, '16-20': 1007, '21-25': 1747, '26-30': 73, '31-35': 149}.

Exploitability (killfinder): best response won 27/40; kill by an attempt (bot dead within 60 s of it) in 68% of games, lethal rush predicted in 100% (first predicted kill round q10/50/90 [17, 18, 20], 667 finder forks/game); killing families {'ZebraSpaced+WhiteSpaced +boost': 4, 'ZebraSpaced+MOABSpaced +boost': 3, 'ZebraSpaced': 3, 'MOABSpaced +boost': 3, 'BFBGroup': 2, 'ZebraSpaced +boost': 2, 'WhiteSpaced +boost': 1, 'MOABGroup': 1, 'ZebraSpaced+PinkSpaced +boost': 1, 'BFBSpaced+LeadSpaced +boost': 1, 'BFBSpaced': 1, 'MOABSpaced': 1, 'BFBGroup+LeadSpaced +boost': 1, 'ZOMGSpaced': 1, 'BFBGroup +boost': 1, 'BFBSpaced +boost': 1}, kill rounds {19: 4, 20: 4, 21: 7, 22: 4, 23: 4, 25: 1, 29: 1, 32: 2}; 4.2 attempts/game (rounds q10/50/90 [18, 21, 27], 16% of attempts killed), families tried {'ZebraSpaced': 55, 'ZebraSpaced+MOABSpaced +boost': 18, 'LeadSpaced +boost': 13, 'BFBSpaced +boost': 11, 'MOABSpaced +boost': 7, 'LeadSpaced': 6, 'BFBGroup +boost': 6, 'WhiteSpaced +boost': 5}.

**Ablation `cash_bound=worst_case,rush_trigger=off,leak_tolerance_lives=,react_delay_s=0.25,counter_rush=0`** (`search:default,cash_bound=worst_case,rush_trigger=off,leak_tolerance_lives=,react_delay_s=0.25,counter_rush=0` on the same 40 games): variant vs opponent 16-0-24 40% [26, 55], Elo -70 [-179, +38]; pairs variant-better / equal / worse 9 / 25 / 6, pair Elo +26 [-80, +132], mean score difference +0.075 [-0.116, +0.266]; SPRT on the pairs: LLR +0.02 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| park | 1 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| the_rift | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| the_rift | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| offside | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| shipwreck | 0 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| shipwreck | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| hydro_dam | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| hydro_dam | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |

**Ablation `vuln_finder=0`** (`search:default,vuln_finder=0` on the same 40 games): variant vs opponent 23-0-17 57% [42, 71], Elo +53 [-55, +160]; pairs variant-better / equal / worse 17 / 16 / 7, pair Elo +89 [-21, +198], mean score difference +0.250 [+0.020, +0.480]; SPRT on the pairs: LLR +1.03 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| park | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| the_rift | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| the_rift | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| offside | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| shipwreck | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| shipwreck | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| hydro_dam | 0 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| hydro_dam | 1 | 1-0-3 25% [5, 70] | -191 [-528, +147] |

**Ablation `cash_bound=worst_case,rush_trigger=off,leak_tolerance_lives=,react_delay_s=0.25,counter_rush=0,vuln_finder=0`** (`search:default,cash_bound=worst_case,rush_trigger=off,leak_tolerance_lives=,react_delay_s=0.25,counter_rush=0,vuln_finder=0` on the same 40 games): variant vs opponent 29-0-11 72% [57, 84], Elo +168 [+50, +287]; pairs variant-better / equal / worse 20 / 16 / 4, pair Elo +147 [+32, +263], mean score difference +0.400 [+0.192, +0.608]; SPRT on the pairs: LLR +1.89 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| park | 1 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| the_rift | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| the_rift | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| offside | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| shipwreck | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| shipwreck | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |
| hydro_dam | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| hydro_dam | 1 | 3-0-1 75% [30, 95] | +191 [-147, +528] |

Wall 2538 s, 0.063 games/s on 8 workers.
