### search vs br

2026-10-25, commit `4abf818`, seed 21, 120 games (5 maps x 2 sides per block, batch 40, max 120), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory.
Versions: behaviour `default` `d67d84f9a3677718` (champion 0), compute `default` `20a72d4ced38865b`, opponent model `a157bde22f0e3f20`, decider `61db3d52d666ef17`, engine `4e225c0ef309bd86`, commit `4abf818`.

**Overall: 59-0-61 49% [40, 58] (W-D-L, score [95% CI]), Elo -6 [-68, +56].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -1.53 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 3-0-9 25% [9, 53] | -191 [-404, +22] |
| park | 1 | 3-0-9 25% [9, 53] | -191 [-404, +22] |
| the_rift | 0 | 12-0-0 100% [76, 100] | +559* [+198, +inf] |
| the_rift | 1 | 3-0-9 25% [9, 53] | -191 [-404, +22] |
| offside | 0 | 10-0-2 83% [55, 95] | +280 [+36, +523] |
| offside | 1 | 8-0-4 67% [39, 86] | +120 [-77, +318] |
| shipwreck | 0 | 9-0-3 75% [47, 91] | +191 [-22, +404] |
| shipwreck | 1 | 6-0-6 50% [25, 75] | -0 [-187, +187] |
| hydro_dam | 0 | 3-0-9 25% [9, 53] | -191 [-404, +22] |
| hydro_dam | 1 | 2-0-10 17% [5, 45] | -280 [-523, -36] |
| all | 0 | 37-0-23 62% [49, 73] | +83 [-7, +172] |
| all | 1 | 22-0-38 37% [26, 49] | -95 [-185, -5] |

Bot deaths 61/120, death round {19: 4, 20: 1, 21: 14, 22: 3, 23: 2, 24: 3, 25: 11, 26: 6, 27: 1, 29: 1, 30: 3, 32: 12} (q10/50/90 [21, 25, 32]); leaks in 71 games, leak time q10/50/90 235/534/737 s, first-leak round q10/50/90 [11, 25, 32]; lives lost by round {'1-5': 3, '6-10': 150, '11-15': 45, '16-20': 390, '21-25': 3757, '26-30': 1539, '31-35': 1825}.

Exploitability (killfinder): best response won 61/120; kill by an attempt (bot dead within 60 s of it) in 42% of games, lethal rush predicted in 82% (first predicted kill round q10/50/90 [18, 23, 29], 2914 finder forks/game); killing families {'BFBGroup +boost': 23, 'BFBSpaced +boost': 12, 'ZebraSpaced': 4, 'ZebraSpaced+MOABSpaced +boost': 3, 'BFBGroup': 2, 'MOABSpaced +boost': 2, 'BFBSpaced+LeadSpaced +boost': 2, 'LeadSpaced +boost': 1, 'ZebraSpaced +boost': 1, 'PinkSpaced': 1}, kill rounds {19: 4, 20: 1, 21: 14, 22: 3, 23: 2, 24: 3, 25: 11, 26: 6, 27: 1, 29: 1, 30: 3, 32: 2}; 1.3 attempts/game (rounds q10/50/90 [19, 23, 29], 33% of attempts killed), families tried {'BFBGroup +boost': 45, 'BFBSpaced +boost': 26, 'LeadSpaced +boost': 17, 'ZebraSpaced+MOABSpaced +boost': 17, 'ZebraSpaced': 15, 'BFBSpaced+LeadSpaced +boost': 6, 'ZebraSpaced +boost': 5, 'BFBGroup': 3}.

**Ablation `behaviour=c1`** (`search:default,behaviour=c1` on the same 120 games): variant vs opponent 63-0-57 52% [44, 61], Elo +17 [-45, +79]; pairs variant-better / equal / worse 26 / 72 / 22, pair Elo +12 [-50, +73], mean score difference +0.033 [-0.080, +0.147]; SPRT on the pairs: LLR -0.66 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 8-0-4 67% [39, 86] | +120 [-77, +318] |
| park | 1 | 6-0-6 50% [25, 75] | -0 [-187, +187] |
| the_rift | 0 | 8-0-4 67% [39, 86] | +120 [-77, +318] |
| the_rift | 1 | 2-0-10 17% [5, 45] | -280 [-523, -36] |
| offside | 0 | 9-0-3 75% [47, 91] | +191 [-22, +404] |
| offside | 1 | 9-0-3 75% [47, 91] | +191 [-22, +404] |
| shipwreck | 0 | 5-0-7 42% [19, 68] | -58 [-248, +131] |
| shipwreck | 1 | 6-0-6 50% [25, 75] | -0 [-187, +187] |
| hydro_dam | 0 | 7-0-5 58% [32, 81] | +58 [-131, +248] |
| hydro_dam | 1 | 3-0-9 25% [9, 53] | -191 [-404, +22] |

Wall 39964 s, 0.006 games/s on 6 workers.
