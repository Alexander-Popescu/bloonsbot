### Baseline 319989b (2026-10-18): search defaults vs br

**Code provenance (read first).** The run started at 20:27 on main `319989b`; the harness stamps the commit at the
end (`e698001` below and in the JSON `meta.commit`), which is wrong. `run_matches` spawns fresh workers per batch, so
batches 1-4 (games 0-39, started before 21:01) ran the `319989b` decision code, and batch 5 (games 40-49, started
21:07) ran the `3c6e668` decision code (`dec-react` merged at 21:01) in its workers, with `SearchConfig` objects
pickled by the `319989b` parent (new fields at their class defaults). The clean `319989b` baseline is games 0-39:
base 12-0-28 30% [18, 45], Elo -147 [-263, -32]; `vuln_finder=0` pairs 17 / 21 / 2, pair Elo +137 [+23, +251], mean
score difference +0.375 [+0.194, +0.556]; `kill_finder=0` pairs 8 / 29 / 3, pair Elo +44 [-63, +150], mean
+0.125 [-0.035, +0.285] (`docs/decision/DESIGN.md` §5). The tables below are the harness output over all 50 games.

2026-10-18, commit `e698001` (stamped at the end, see above), seed 1, 50 games (5 maps x 2 sides per block, batch 10, max 50), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 16-0-34 32% [21, 46] (W-D-L, score [95% CI]), Elo -131 [-233, -29].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -3.11 in [-2.94, +2.94] -> **H0** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| park | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| the_rift | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| the_rift | 1 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| offside | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| offside | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| shipwreck | 0 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| shipwreck | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| hydro_dam | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| hydro_dam | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| all | 0 | 8-0-17 32% [17, 52] | -131 [-273, +11] |
| all | 1 | 8-0-17 32% [17, 52] | -131 [-273, +11] |

Bot deaths 34/50, death round {19: 9, 20: 5, 21: 6, 22: 1, 23: 5, 24: 1, 25: 2, 30: 1, 31: 1, 32: 3} (q10/50/90 [19, 21, 31]); leaks in 33 games, leak time q10/50/90 361/455/704 s, first-leak round q10/50/90 [11, 21, 30]; lives lost by round {'1-5': 1, '6-10': 11, '11-15': 4, '16-20': 980, '21-25': 1648, '26-30': 73, '31-35': 426}.

Exploitability (killfinder): best response won 34/50; kill by an attempt (bot dead within 60 s of it) in 60% of games, lethal rush predicted in 96% (first predicted kill round q10/50/90 [18, 19, 26], 727 finder forks/game); killing families {'ZebraSpaced': 8, 'MOABSpaced +boost': 4, 'ZebraSpaced+MOABSpaced +boost': 4, 'BFBGroup +boost': 3, 'MOABGroup +boost': 3, 'ZebraSpaced+MOABSpaced': 2, 'BFBSpaced': 1, 'ZebraSpaced +boost': 1, 'BFBSpaced +boost': 1, 'BFBSpaced+PinkSpaced +boost': 1, 'ZebraSpaced+WhiteSpaced +boost': 1, 'MOABSpaced': 1}, kill rounds {19: 9, 20: 5, 21: 6, 22: 1, 23: 5, 24: 1, 25: 2, 30: 1}; 2.7 attempts/game (rounds q10/50/90 [18, 20, 28], 22% of attempts killed), families tried {'ZebraSpaced': 45, 'ZebraSpaced+MOABSpaced +boost': 23, 'LeadSpaced +boost': 15, 'BFBSpaced +boost': 11, 'MOABSpaced +boost': 5, 'ZebraSpaced+MOABSpaced': 5, 'BFBSpaced': 4, 'BFBGroup +boost': 3}.

**Ablation `vuln_finder=0`** (`search:default,vuln_finder=0` on the same 50 games): variant vs opponent 32-0-18 64% [50, 76], Elo +100 [+1, +199]; pairs variant-better / equal / worse 19 / 28 / 3, pair Elo +115 [+15, +215], mean score difference +0.320 [+0.157, +0.483]; SPRT on the pairs: LLR +1.79 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| park | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| the_rift | 0 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| the_rift | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| offside | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| offside | 1 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| shipwreck | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| shipwreck | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |
| hydro_dam | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| hydro_dam | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |

**Ablation `kill_finder=0`** (`search:default,kill_finder=0` on the same 50 games): variant vs opponent 22-0-28 44% [31, 58], Elo -42 [-138, +54]; pairs variant-better / equal / worse 10 / 36 / 4, pair Elo +42 [-54, +138], mean score difference +0.120 [-0.024, +0.264]; SPRT on the pairs: LLR +0.35 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| park | 1 | 1-0-4 20% [4, 62] | -241 [-570, +88] |
| the_rift | 0 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| the_rift | 1 | 2-0-3 40% [12, 77] | -70 [-350, +209] |
| offside | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| offside | 1 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| shipwreck | 0 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| shipwreck | 1 | 0-0-5 0% [0, 43] | -417* [-inf, -46] |
| hydro_dam | 0 | 4-0-1 80% [38, 96] | +241 [-88, +570] |
| hydro_dam | 1 | 3-0-2 60% [23, 88] | +70 [-209, +350] |

Wall 2980 s, 0.050 games/s on 8 workers.
