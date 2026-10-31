### attribution A: pro book alone vs champion 0 (fixed loadout, meta line), 2026-10-31

2026-10-31, commit `7e6b2f5`, seed 1, 80 games (5 maps x 2 sides per block, batch 40, max 80), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory.
Versions: behaviour `pro` `60ae549b4246d42b` (not a registered champion), compute `default` `716c2274fa018f76`, opponent model `a157bde22f0e3f20`, decider `fc9ef731a38968e6`, engine `4e225c0ef309bd86`, commit `7e6b2f5`.

**Overall: 53-0-27 66% [55, 76] (W-D-L, score [95% CI]), Elo +117 [+37, +197].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +2.92 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 4-0-4 50% [22, 78] | -0 [-225, +225] |
| park | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| the_rift | 0 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| the_rift | 1 | 4-0-4 50% [22, 78] | -0 [-225, +225] |
| offside | 0 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| offside | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| shipwreck | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| shipwreck | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| hydro_dam | 0 | 3-0-5 38% [14, 69] | -89 [-320, +142] |
| hydro_dam | 1 | 1-0-7 12% [2, 47] | -338 [-656, -20] |
| all | 0 | 28-0-12 70% [55, 82] | +147 [+32, +263] |
| all | 1 | 25-0-15 62% [47, 76] | +89 [-21, +198] |

Bot deaths 27/80, death round {19: 4, 20: 5, 21: 4, 22: 1, 23: 1, 24: 1, 25: 2, 26: 1, 27: 1, 32: 7} (q10/50/90 [19, 22, 32]); leaks in 41 games, leak time q10/50/90 201/510/751 s, first-leak round q10/50/90 [8, 25, 32]; lives lost by round {'1-5': 12, '6-10': 83, '11-15': 32, '16-20': 1111, '21-25': 1124, '26-30': 292, '31-35': 1573}.

Exploitability (killfinder): best response won 27/80; kill by an attempt (bot dead within 60 s of it) in 25% of games, lethal rush predicted in 62% (first predicted kill round q10/50/90 [18, 20, 29], 2893 finder forks/game); killing families {'BFBSpaced +boost': 8, 'ZebraSpaced+MOABSpaced +boost': 6, 'BFBGroup +boost': 5, 'BFBGroup spaced:2 +boost': 1}, kill rounds {19: 4, 20: 5, 21: 4, 22: 1, 23: 1, 24: 1, 25: 2, 26: 1, 32: 1}; 0.9 attempts/game (rounds q10/50/90 [18, 20, 29], 28% of attempts killed), families tried {'ZebraSpaced+MOABSpaced +boost': 21, 'BFBSpaced +boost': 15, 'BFBGroup +boost': 11, 'ZebraSpaced': 6, 'ZebraSpaced +boost': 5, 'LeadSpaced +boost': 4, 'PinkSpaced +boost': 2, 'WhiteSpaced+MOABSpaced +boost': 1}.

**Ablation `behaviour=default`** (`search:default,behaviour=pro,behaviour=default` on the same 80 games): variant vs opponent 40-0-40 50% [39, 61], Elo -0 [-76, +76]; pairs variant-better / equal / worse 9 / 49 / 22, pair Elo -57 [-134, +20], mean score difference -0.163 [-0.295, -0.030]; SPRT on the pairs: LLR -2.70 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-6 25% [7, 59] | -191 [-445, +64] |
| park | 1 | 1-0-7 12% [2, 47] | -338 [-656, -20] |
| the_rift | 0 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| the_rift | 1 | 3-0-5 38% [14, 69] | -89 [-320, +142] |
| offside | 0 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| offside | 1 | 4-0-4 50% [22, 78] | -0 [-225, +225] |
| shipwreck | 0 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| shipwreck | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| hydro_dam | 0 | 3-0-5 38% [14, 69] | -89 [-320, +142] |
| hydro_dam | 1 | 2-0-6 25% [7, 59] | -191 [-445, +64] |

Wall 13212 s, 0.012 games/s on 8 workers.
