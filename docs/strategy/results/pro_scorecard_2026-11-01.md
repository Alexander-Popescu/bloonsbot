### defence-only bot (pro book) vs recorded pros, scorecard at round 14; ablation champion 0 book

2026-11-01, commit `68a3a94`, seed 1, 80 games (5 maps x 2 sides per block, batch 40, max 80), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/Default (50 games), Arena/FreePowerups_BoostsOnly (30 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (80 games).
Versions: behaviour `pro` `786fca0577eda91b` (not a registered champion), compute `defence_only` `7abd6c9043545814`, opponent model `a157bde22f0e3f20`, decider `e88e63f027ac1e45`, engine `6cd5deb033461bdd`, commit `68a3a94`.

**Overall: 72-0-8 90% [81, 95] (W-D-L, score [95% CI]), Elo +382 [+257, +506].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +8.38 in [-2.94, +2.94] -> **H1** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| park | 1 | 5-0-3 62% [31, 86] | +89 [-142, +320] |
| the_rift | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| the_rift | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| offside | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| interchange | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| interchange | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| snowy_castle | 0 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| snowy_castle | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| all | 0 | 39-0-1 98% [87, 100] | +636 [+332, +941] |
| all | 1 | 33-0-7 82% [68, 91] | +269 [+131, +407] |

Bot deaths 8/80, death round {13: 2, 14: 4, 19: 1, 27: 1} (q10/50/90 [13, 14, 27]); leaks in 19 games, leak time q10/50/90 166/211/265 s, first-leak round q10/50/90 [6, 12, 16]; lives lost by round {'1-5': 8, '6-10': 69, '11-15': 1095, '16-20': 66, '21-25': 2}.

Pro opponent: 46 distinct records (59 slots) in 80 games; inputs 29567, submitted 31726, accepted 11846, deferred 1814 (1291 bought later), dropped 422 {'cash': 290, 'ref': 101, 'locked': 23, 'sold': 8}, refused 169 {'queue_full': 135, 'modifier_locked': 17, 'power_invalid_target': 13, 'no_ability': 2, 'unsupported': 2}, queue retries 19639.

Scorecard at round 14 (80 games, 38 ended before the round: bot dead before it in 2, opponent in 36): bot alive 78/80 (98%), opponent alive 44/80; bot minus opponent over the 42 games with both alive at the round:

| field | mean diff (n=42) | median diff (n=42) |
|---|---|---|
| lives | +57.4 | +58.5 |
| cash | -2553.2 | -1265.4 |
| income | +34.7 | +104.6 |
| tower_value | -1420.6 | -2297.5 |
| towers | +1.4 | +2.0 |
| tiers | +6.7 | +7.0 |

**Ablation `behaviour=default`** (`search:defence_only,behaviour=pro,behaviour=default` on the same 80 games): variant vs opponent 77-0-3 96% [90, 99], Elo +564 [+373, +754]; pairs variant-better / equal / worse 5 / 75 / 0, pair Elo +22 [-54, +97], mean score difference +0.062 [+0.009, +0.116]; SPRT on the pairs: LLR -0.11 in [-2.94, +2.94] -> **undecided**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| park | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| the_rift | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| the_rift | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| interchange | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| interchange | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| snowy_castle | 0 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| snowy_castle | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |

Scorecard at round 14 (80 games, 36 ended before the round: variant dead before it in 0, opponent in 36): variant alive 80/80 (100%), opponent alive 44/80; variant minus opponent over the 44 games with both alive at the round:

| field | mean diff (n=44) | median diff (n=44) |
|---|---|---|
| lives | +49.3 | +51.5 |
| cash | -2308.6 | -1360.9 |
| income | -4.6 | +24.7 |
| tower_value | -1686.4 | -1800.0 |
| towers | +1.5 | +1.0 |
| tiers | +6.7 | +7.0 |

Scorecard pairs (variant vs bot on the same 80 games): survival better / equal / worse 2 / 78 / 0; income difference better / equal / worse 36 / 0 / 44 (mean -5.5).

Wall 5967 s, 0.027 games/s on 6 workers.

#### Reading

The run is measure 1 of `docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md` §5: the kill finder off (`defence_only`
keeps the eco and the fixes), so the bot never rushes and the pro's survival measures the replay itself.

- **The recorded pro dies without being rushed.** 36 of 80 games ended before round 14 with the pro dead, 21 of
  them by round 6 (15 at round 4). The bot was alive with 150 lives in every one of them; no game was decided by a
  rush. The 22/74 early wins of `pro_opponent_2026-10-31.md`, read there as an early-rush artifact, were this.
- **Cause: eco pressure the recording never saw.** Two diagnostic games against `DUDOSAR/0` (DeepSea, snowy castle,
  died at round 4 in the run with 10 of 860 inputs played, nothing deferred or dropped): the recording opens farmer,
  farm, farm upgrade and a 0-1 sub at round 2, leaking rounds 1-2 on purpose (150 -> 128 lives by the end of round
  2; its real opponent sent two red and four blue groups in round 2 and nothing in round 3, then 13 pink groups in
  round 4 took it to 71). In the sim the pro's lives match to the end of round 2 (130) and then fall to 54 by the end
  of round 3 and 29 early in round 4: the bot's eco (a red group every few seconds through rounds 2-3) is more than
  the one sub pops, and the replay cannot answer with the dart the real DeepSea would have placed. The inputs were
  all accepted in time; this is not a fidelity bug.
- **Where both are alive at round 14** (42 games) the bot has more lives (+58 median) with less tower value (-2300
  median) and less cash (-1265 median) and slightly higher income (+105 median): the defence-only bot defends with
  less than the pro built, the pro's extra cash sits in deferred buys, and the pro's eco by round 14 is not above the
  bot's own.
- **The book changes nothing here.** `behaviour=default` on the same 80 games: 75 of 80 pairs equal, survival at
  round 14 better in 2 / worse in 0, income at round 14 better in 36 / worse in 44 (mean -5.5). With the kill finder
  off the two books play the same game; the book's levers (eco keys, the floor, the line steps) only show with the
  planner's sends and fixes on, which is the Arena paired run.

Decision: the recorded-pro opponent is retired as a strength yardstick. It measures replay fidelity (inputs accepted /
deferred / dropped) and nothing about the bot: half its records die to a plain eco stream because their openings
assumed an opponent who did not send in round 3. The reacting pro opponent (`--opponent proline`, design §5 measure
2) replaces it; `--score-round` stays as the per-round readout for any opponent.
