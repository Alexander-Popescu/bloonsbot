### search vs meta

2026-10-18, commit `aa65031`, seed 1, 20 games (5 maps x 2 sides per block, batch 10, max 20), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 10-0-10 50% [30, 70] (W-D-L, score [95% CI]), Elo -0 [-148, +148].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -0.21 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| park | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| offside | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| shipwreck | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| hydro_dam | 0 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| hydro_dam | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| all | 0 | 5-0-5 50% [24, 76] | -0 [-204, +204] |
| all | 1 | 5-0-5 50% [24, 76] | -0 [-204, +204] |

Bot deaths 10/20, death round {19: 5, 20: 2, 32: 3} (q10/50/90 [19, 19, 32]); leaks in 13 games, leak time q10/50/90 184/724/741 s, first-leak round q10/50/90 [8, 19, 32]; lives lost by round {'1-5': 1, '6-10': 9, '11-15': 34, '16-20': 662, '21-25': 3, '31-35': 497}.

**Ablation `vuln_finder=0`** (`search:default,vuln_finder=0` on the same 20 games): variant vs opponent 9-0-11 45% [26, 66], Elo -35 [-183, +114]; pairs variant-better / equal / worse 1 / 17 / 2, pair Elo -17 [-165, +131], mean score difference -0.050 [-0.223, +0.123]; SPRT on the pairs: LLR -0.35 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| park | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| offside | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| shipwreck | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| hydro_dam | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| hydro_dam | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |

**Ablation `kill_finder=0`** (`search:default,kill_finder=0` on the same 20 games): variant vs opponent 8-0-12 40% [22, 61], Elo -70 [-221, +80]; pairs variant-better / equal / worse 1 / 16 / 3, pair Elo -35 [-183, +114], mean score difference -0.100 [-0.296, +0.096]; SPRT on the pairs: LLR -0.49 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| park | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| the_rift | 0 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| the_rift | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| offside | 0 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| shipwreck | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |
| hydro_dam | 0 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| hydro_dam | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |

Wall 1360 s, 0.044 games/s on 16 workers.
