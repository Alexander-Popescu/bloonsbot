### proline eco schedule acceptance check: defence-only pro book vs the reacting pro, 10 games

2026-11-01, commit `4f017db`, seed 1, 10 games (5 maps x 2 sides per block, batch 10, max 10), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/Default (6 games), Arena/FreePowerups_BoostsOnly (4 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (10 games).
Versions: behaviour `pro` `998cbb538b6e9161` (not a registered champion), compute `defence_only` `7abd6c9043545814`, vote 1 samples (threat 5, majority), opponent model `a157bde22f0e3f20`, decider `e636c5d7aac607d5`, engine `6cd5deb033461bdd`, commit `4f017db`.

**Overall: 10-0-0 100% [72, 100] (W-D-L, score [95% CI]), Elo +529* [+166, +inf].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +1.34 in [-2.94, +2.94] -> **undecided** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| park | 1 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| the_rift | 0 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| the_rift | 1 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| offside | 0 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| offside | 1 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| interchange | 0 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| interchange | 1 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| snowy_castle | 0 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| snowy_castle | 1 | 1-0-0 100% [21, 100] | +191* [-234, +inf] |
| all | 0 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |
| all | 1 | 5-0-0 100% [57, 100] | +417* [+46, +inf] |

Bot deaths 0/10, death round - (q10/50/90 -); leaks in 1 games, leak time q10/50/90 408/408/411 s, first-leak round q10/50/90 [21, 21, 21]; lives lost by round {'21-25': 25}.

Pro opponent (proline: the decision player on the recorded slot's full line): 8 distinct records (10 slots) in 10 games.

Scorecard at round 14 (10 games, 0 ended before the round: bot dead before it in 0, opponent in 0): bot alive 10/10 (100%), opponent alive 10/10; bot minus opponent over the 10 games with both alive at the round:

| field | mean diff (n=10) | median diff (n=10) |
|---|---|---|
| lives | +30.0 | +15.5 |
| cash | -387.2 | -197.3 |
| income | +197.0 | +226.6 |
| tower_value | -944.0 | -1295.0 |
| towers | +0.4 | +1.0 |
| tiers | -3.1 | -4.0 |

Wall 2587 s, 0.004 games/s on 4 workers.


## Reading (2026-11-01, acceptance check of the proline eco schedule, branch proline-eco)

Ten games, defence-only pro book against the reacting pro: 10-0-0, no bot death, the pro copy alive at round 14 in
all ten. The pro copy's income at round 14 against the recorded pro's own income at the same tick, on the 9 games
whose record reached round 14:

| | median |
|---|---|
| pro copy minus record, income at round 14 | -$60 (q25 -$119, q75 -$42) |
| first run (eco windows as a quota, 2026-11-01 morning, 49 games) | -$153 |
| pro copy income | $319 |
| record income | $389 |
| bot income (no lines) | $520 |

The schedule closes about 60 percent of the gap but is not yet "within one send" (the acceptance in
`docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md`). The known limit named by the branch is the likely rest: the
line's scheduled sends play one at a time, so an eco send waiting for cash or standing down for field danger
holds back the sends behind it, and an entry still pending two rounds later is dropped. Not pursued further now:
the owner's direction tonight is that sim-side fidelity work is not the goal; the proline opponent stays as it is
until a real-match loss asks for it.
