### Baseline e698001 (2026-10-18): search defaults vs meta

2026-10-18, commit `0bb6fa2` (= main `e698001` + a docs-only commit; the code that ran is `e698001`, main did not move during the run; load average 6-19, mean ~10), seed 1, 50 games (5 maps x 2 sides per block, batch 10, max 50), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 22-0-28 44% [31, 58] (W-D-L, score [95% CI]), Elo -42 [-138, +54].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -1.38 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| park | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| the_rift | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| the_rift | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| offside | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| offside | 1 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| shipwreck | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| shipwreck | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| hydro_dam | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| hydro_dam | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| all | 0 | 10-0-15 40% [23, 59] | -70 [-206, +65] |
| all | 1 | 12-0-13 48% [30, 67] | -14 [-147, +119] |

Bot deaths 28/50, death round {19: 11, 20: 2, 24: 1, 25: 1, 27: 1, 30: 1, 31: 2, 32: 9} (q10/50/90 [19, 24, 32]); leaks in 32 games, leak time q10/50/90 217/512/745 s, first-leak round q10/50/90 [14, 20, 32]; lives lost by round {'1-5': 4, '6-10': 90, '11-15': 14, '16-20': 1215, '21-25': 123, '26-30': 351, '31-35': 1127}.

**Ablation `vuln_finder=0`** (`search:default,vuln_finder=0` on the same 50 games): variant vs opponent 29-0-21 58% [44, 71], Elo +56 [-40, +152]; pairs variant-better / equal / worse 11 / 35 / 4, pair Elo +49 [-47, +145], mean score difference +0.140 [-0.008, +0.288]; SPRT on the pairs: LLR +0.49 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| park | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| the_rift | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| the_rift | 1 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| offside | 0 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| offside | 1 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| shipwreck | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| shipwreck | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| hydro_dam | 0 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| hydro_dam | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |

**Ablation `kill_finder=0`** (`search:default,kill_finder=0` on the same 50 games): variant vs opponent 22-0-28 44% [31, 58], Elo -42 [-138, +54]; pairs variant-better / equal / worse 7 / 36 / 7, pair Elo -0 [-95, +95], mean score difference +0.000 [-0.148, +0.148]; SPRT on the pairs: LLR -0.52 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| park | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| the_rift | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| the_rift | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| offside | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| offside | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| shipwreck | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| shipwreck | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| hydro_dam | 0 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| hydro_dam | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |

Wall 1861 s, 0.081 games/s on 8 workers.
