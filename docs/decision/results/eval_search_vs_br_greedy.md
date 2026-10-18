### search vs br:greedy

2026-10-18, commit `f11615d`, seed 1, 100 games (5 maps x 2 sides per block, batch 20, max 100), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 66-0-34 66% [56, 75] (W-D-L, score [95% CI]), Elo +115 [+44, +187].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +3.57 in [-2.94, +2.94] -> **H1** (stopped by H1).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 3-0-7 30% [11, 60] | -147 [-367, +73] |
| park | 1 | 6-0-4 60% [31, 83] | +70 [-137, +278] |
| the_rift | 0 | 9-0-1 90% [60, 98] | +382 [+67, +696] |
| the_rift | 1 | 4-0-6 40% [17, 69] | -70 [-278, +137] |
| offside | 0 | 8-0-2 80% [49, 94] | +241 [-7, +488] |
| offside | 1 | 9-0-1 90% [60, 98] | +382 [+67, +696] |
| shipwreck | 0 | 7-0-3 70% [40, 89] | +147 [-73, +367] |
| shipwreck | 1 | 6-0-4 60% [31, 83] | +70 [-137, +278] |
| hydro_dam | 0 | 10-0-0 100% [72, 100] | +529* [+166, +inf] |
| hydro_dam | 1 | 4-0-6 40% [17, 69] | -70 [-278, +137] |
| all | 0 | 37-0-13 74% [60, 84] | +182 [+74, +290] |
| all | 1 | 29-0-21 58% [44, 71] | +56 [-40, +152] |

Bot deaths 34/100, death round {21: 6, 25: 1, 26: 1, 27: 2, 30: 15, 31: 1, 32: 8} (q10/50/90 [21, 30, 32]); leaks in 59 games, leak time q10/50/90 219/595/731 s, first-leak round q10/50/90 [9, 25, 30]; lives lost by round {'1-5': 7, '6-10': 362, '11-15': 440, '16-20': 160, '21-25': 805, '26-30': 2562, '31-35': 1194}.

Exploitability (greedy): best response won 34/100; kill by an attempt (bot dead within 60 s of it) in 23% of games (greedy stub: no lethality prediction); killing families {'RainbowGroup +boost': 12, 'CeramicSpaced +boost': 5, 'CeramicGroup +boost': 4, 'ZebraGroup +boost': 2}, kill rounds {21: 6, 25: 1, 27: 1, 30: 13, 32: 2}; 4.4 attempts/game (rounds q10/50/90 [9, 18, 27]), families tried {'CeramicSpaced +boost': 116, 'RainbowGroup +boost': 103, 'RainbowSpaced +boost': 71, 'ZebraGroup +boost': 62, 'WhiteSpaced +boost': 43, 'LeadGroup +boost': 15, 'CeramicGroup +boost': 14, 'GreenGroup +boost': 9}.

Wall 663 s, 0.151 games/s on 16 workers.
