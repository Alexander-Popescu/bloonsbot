### dec-fixes (REVIEW_CORRECTNESS fixes): search defaults vs br

2026-10-18, commit `c338494`, seed 1, 40 games (5 maps x 2 sides per block, batch 10, max 40), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 12-0-28 30% [18, 45] (W-D-L, score [95% CI]), Elo -147 [-263, -32].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -2.72 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| park | 1 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| the_rift | 0 | 4-0-0 100% [51, 100] | +382* [+7, +inf] |
| the_rift | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| offside | 0 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| offside | 1 | 2-0-2 50% [15, 85] | -0 [-301, +301] |
| shipwreck | 0 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| shipwreck | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| hydro_dam | 0 | 1-0-3 25% [5, 70] | -191 [-528, +147] |
| hydro_dam | 1 | 0-0-4 0% [0, 49] | -382* [-inf, -7] |
| all | 0 | 9-0-11 45% [26, 66] | -35 [-183, +114] |
| all | 1 | 3-0-17 15% [5, 36] | -301 [-503, -100] |

Bot deaths 28/40, death round {18: 1, 19: 10, 20: 1, 21: 8, 22: 3, 24: 1, 25: 1, 26: 1, 30: 2} (q10/50/90 [19, 21, 26]); leaks in 33 games, leak time q10/50/90 338/439/593 s, first-leak round q10/50/90 [9, 21, 31]; lives lost by round {'1-5': 5, '6-10': 31, '11-15': 4, '16-20': 1256, '21-25': 1812, '26-30': 191, '31-35': 212}.

Exploitability (killfinder): best response won 28/40; kill by an attempt (bot dead within 60 s of it) in 70% of games, lethal rush predicted in 95% (first predicted kill round q10/50/90 [18, 18, 20], 2451 finder forks/game); killing families {'MOABSpaced +boost': 8, 'BFBSpaced +boost': 3, 'ZebraSpaced+MOABSpaced +boost': 3, 'WhiteSpaced +boost': 2, 'ZebraSpaced': 2, 'BFBGroup +boost': 2, 'ZebraSpaced+WhiteSpaced +boost': 1, 'LeadGroup +boost': 1, 'BFBSpaced': 1, 'BFBSpaced+LeadSpaced +boost': 1, 'ZebraSpaced +boost': 1, 'BFBGroup': 1, 'BFBGroup+ZebraSpaced +boost': 1, 'MOABGroup +boost': 1}, kill rounds {18: 1, 19: 10, 20: 1, 21: 8, 22: 3, 24: 1, 25: 1, 26: 1, 30: 2}; 2.4 attempts/game (rounds q10/50/90 [18, 20, 28], 29% of attempts killed), families tried {'ZebraSpaced': 29, 'ZebraSpaced+MOABSpaced +boost': 18, 'BFBSpaced +boost': 14, 'MOABSpaced +boost': 8, 'ZebraSpaced +boost': 4, 'BFBGroup': 4, 'ZebraSpaced+WhiteSpaced': 3, 'BFBGroup +boost': 3}.

Wall 2138 s, 0.019 games/s on 8 workers.
