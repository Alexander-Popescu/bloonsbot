### search vs checkpoint_banker

2026-10-18, commit `aa65031`, seed 1, 20 games (5 maps x 2 sides per block, batch 10, max 20), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency.

**Overall: 19-0-1 95% [76, 99] (W-D-L, score [95% CI]), Elo +512 [+204, +819].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +2.38 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| park | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |
| all | 0 | 10-0-0 100% [72, 100] | +529* [+166, +inf] |
| all | 1 | 9-0-1 90% [60, 98] | +382 [+67, +696] |

Bot deaths 1/20, death round {14: 1} (q10/50/90 [14, 14, 14]); leaks in 4 games, leak time q10/50/90 280/285/567 s, first-leak round q10/50/90 [14, 14, 25]; lives lost by round {'11-15': 154, '21-25': 20}.

**Ablation `vuln_finder=0`** (`search:default,vuln_finder=0` on the same 20 games): variant vs opponent 18-0-2 90% [70, 97], Elo +382 [+146, +617]; pairs variant-better / equal / worse 0 / 19 / 1, pair Elo -17 [-165, +131], mean score difference -0.050 [-0.148, +0.048]; SPRT on the pairs: LLR -0.35 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| park | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 1 | 0-0-2 0% [0, 66] | -280* [-inf, +113] |

**Ablation `kill_finder=0`** (`search:default,kill_finder=0` on the same 20 games): variant vs opponent 19-0-1 95% [76, 99], Elo +512 [+204, +819]; pairs variant-better / equal / worse 0 / 20 / 0, pair Elo -0 [-148, +148], mean score difference +0.000 [+0.000, +0.000]; SPRT on the pairs: LLR -0.21 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| park | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| the_rift | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| offside | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| shipwreck | 1 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 0 | 2-0-0 100% [34, 100] | +280* [-113, +inf] |
| hydro_dam | 1 | 1-0-1 50% [9, 91] | -0 [-393, +393] |

Wall 876 s, 0.069 games/s on 16 workers.
