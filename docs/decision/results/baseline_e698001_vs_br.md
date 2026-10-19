### After dec-bound e698001 (2026-10-18): search defaults vs br

2026-10-18, commit `f379fe6` (stamped at the end; main moved only by docs commits during the run, the code that ran is `e698001`; load average 6-114, the last 15 minutes above 35), seed 1, 50 games (5 maps x 2 sides per block, batch 10, max 50), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 20-0-30 40% [28, 54] (W-D-L, score [95% CI]), Elo -70 [-167, +27].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -1.96 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| park | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| the_rift | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| the_rift | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| offside | 0 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| offside | 1 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| shipwreck | 0 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| shipwreck | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| hydro_dam | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| hydro_dam | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| all | 0 | 10-0-15 40% [23, 59] | -70 [-206, +65] |
| all | 1 | 10-0-15 40% [23, 59] | -70 [-206, +65] |

Bot deaths 30/50, death round {19: 5, 20: 6, 21: 7, 22: 4, 23: 4, 25: 1, 29: 1, 32: 2} (q10/50/90 [19, 21, 25]); leaks in 31 games, leak time q10/50/90 243/428/582 s, first-leak round q10/50/90 [13, 20, 23]; lives lost by round {'1-5': 4, '6-10': 90, '11-15': 298, '16-20': 1374, '21-25': 1747, '26-30': 73, '31-35': 149}.

Exploitability (killfinder): best response won 30/50; kill by an attempt (bot dead within 60 s of it) in 60% of games, lethal rush predicted in 98% (first predicted kill round q10/50/90 [17, 18, 23], 676 finder forks/game); killing families {'ZebraSpaced+MOABSpaced +boost': 4, 'MOABSpaced +boost': 4, 'ZebraSpaced+WhiteSpaced +boost': 4, 'ZebraSpaced': 3, 'ZebraSpaced +boost': 3, 'BFBGroup': 2, 'WhiteSpaced +boost': 1, 'MOABGroup': 1, 'ZebraSpaced+PinkSpaced +boost': 1, 'BFBSpaced+LeadSpaced +boost': 1, 'BFBSpaced': 1, 'MOABSpaced': 1, 'BFBGroup+LeadSpaced +boost': 1, 'ZOMGSpaced': 1, 'BFBGroup +boost': 1, 'BFBSpaced +boost': 1}, kill rounds {19: 5, 20: 6, 21: 7, 22: 4, 23: 4, 25: 1, 29: 1, 32: 2}; 3.9 attempts/game (rounds q10/50/90 [18, 20, 27], 15% of attempts killed), families tried {'ZebraSpaced': 58, 'ZebraSpaced+MOABSpaced +boost': 20, 'LeadSpaced +boost': 16, 'BFBSpaced +boost': 13, 'BFBGroup +boost': 10, 'MOABSpaced +boost': 9, 'LeadSpaced': 8, 'ZebraSpaced +boost': 6}.

Wall 1260 s, 0.040 games/s on 8 workers.
