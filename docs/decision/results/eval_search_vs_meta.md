### search vs meta

2026-10-18, commit `f11615d`, seed 1, 100 games (5 maps x 2 sides per block, batch 20, max 100), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 49-0-51 49% [39, 59] (W-D-L, score [95% CI]), Elo -7 [-75, +61].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -1.32 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-8 20% [6, 51] | -241 [-488, +7] |
| park | 1 | 7-0-3 70% [40, 89] | +147 [-73, +367] |
| the_rift | 0 | 10-0-0 100% [72, 100] | +529* [+166, +inf] |
| the_rift | 1 | 2-0-8 20% [6, 51] | -241 [-488, +7] |
| offside | 0 | 4-0-6 40% [17, 69] | -70 [-278, +137] |
| offside | 1 | 9-0-1 90% [60, 98] | +382 [+67, +696] |
| shipwreck | 0 | 4-0-6 40% [17, 69] | -70 [-278, +137] |
| shipwreck | 1 | 3-0-7 30% [11, 60] | -147 [-367, +73] |
| hydro_dam | 0 | 6-0-4 60% [31, 83] | +70 [-137, +278] |
| hydro_dam | 1 | 2-0-8 20% [6, 51] | -241 [-488, +7] |
| all | 0 | 26-0-24 52% [39, 65] | +14 [-81, +109] |
| all | 1 | 23-0-27 46% [33, 60] | -28 [-123, +68] |

Bot deaths 51/100, death round {19: 28, 23: 1, 25: 5, 27: 3, 28: 2, 30: 6, 31: 3, 32: 3} (q10/50/90 [19, 19, 31]); leaks in 66 games, leak time q10/50/90 267/567/740 s, first-leak round q10/50/90 [8, 19, 30]; lives lost by round {'1-5': 7, '6-10': 173, '11-15': 289, '16-20': 3043, '21-25': 390, '26-30': 1643, '31-35': 532}.

Wall 890 s, 0.112 games/s on 16 workers.
