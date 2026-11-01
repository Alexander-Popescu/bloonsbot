### pro book (defence only) vs the reacting pro (proline), first run

2026-11-01, commit `dd2a699`, seed 1, 80 games (5 maps x 2 sides per block, batch 40, max 80), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/Default (50 games), Arena/FreePowerups_BoostsOnly (30 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (80 games).
Versions: behaviour `pro` `cba955ccd803e00c` (not a registered champion), compute `defence_only` `7abd6c9043545814`, opponent model `a157bde22f0e3f20`, decider `b6588192681b6f20`, engine `6cd5deb033461bdd`, commit `dd2a699`.

**Overall: 77-0-3 96% [90, 99] (W-D-L, score [95% CI]), Elo +564 [+373, +754].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +9.82 in [-2.94, +2.94] -> **H1** (stopped by H1).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| park | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| the_rift | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| the_rift | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| interchange | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| interchange | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| snowy_castle | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| snowy_castle | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| all | 0 | 40-0-0 100% [91, 100] | +763* [+407, +inf] |
| all | 1 | 37-0-3 92% [80, 97] | +436 [+242, +631] |

Bot deaths 3/80, death round {17: 1, 21: 2} (q10/50/90 [17, 21, 21]); leaks in 11 games, leak time q10/50/90 182/303/393 s, first-leak round q10/50/90 [9, 15, 20]; lives lost by round {'6-10': 96, '11-15': 41, '16-20': 328, '31-35': 71}.

Pro opponent (proline: the decision player on the recorded slot's full line): 46 distinct records (59 slots) in 80 games.

Scorecard at round 14 (80 games, 8 ended before the round: bot dead before it in 0, opponent in 8): bot alive 80/80 (100%), opponent alive 72/80; bot minus opponent over the 72 games with both alive at the round:

| field | mean diff (n=72) | median diff (n=72) |
|---|---|---|
| lives | +21.9 | +9.0 |
| cash | -139.7 | -3.8 |
| income | +123.6 | +136.8 |
| tower_value | -401.7 | -287.5 |
| towers | +0.1 | +0.0 |
| tiers | -1.6 | -1.0 |

Wall 7803 s, 0.010 games/s on 7 workers.

#### Reading (coordinator, 2026-11-01)

**The bot with the kill finder off beats the reacting pro 77-0-3**, so the `proline` opponent as built is not a
strength yardstick either, and the per-game record says why: **it does not reproduce the pro it copies.** At the
start of round 14 its income is a median **$153 below the recorded pro's own income at that tick** (49 games whose
record reached round 14; quartiles -246 / -83; pro-copy median $322 against the record's $477). The full line's
one-row eco windows become a quota the decision player spends only when its own finders allow, so the pro's eco
sends are mostly not made; its tower value runs $8-10k where the bot's is lower (-288 median), so it over-builds
and under-ecos, and loses in rounds 19-32 (end rounds of the wins: 20 x 14, 23 x 9, 28 x 11, 32 x 6). Eight games
ended before round 14 with the pro-copy dead: four at round 3 on the_rift (records DUEKTMC/0 and DUDOEVY/0: the
opening leaks from round 1 and the bot's eco stream finishes it, the pattern of `pro_scorecard_2026-11-01.md`),
the rest at rounds 4-8 on park / offside / interchange.

**The bot's own number is the finding that matters.** Here the bot played `search:defence_only,behaviour=pro`
without `loadout=map` and without the pro lines: the fixed loadout and the meta line's eco policy. Its income at
round 14 is a median **$508**, above the pro median ($488, `docs/decision/ECO_INCOME_TARGET_2026-11-01.md` §2),
in every cell. In `pro_paired_2026-11-01.md`, the same bot with the pro lines sat at $250-320 in eight of ten cells.
**The pro lines are the income problem**, not the finders or the arbiter: the review's change (lines become
six-purchase openings, the economy follows the pro profiles; `PRO_DATA_TO_DEFAULTS` §3, §3b) is confirmed by this
run before it is implemented.

**For the yardstick.** `proline` can only serve as the gate's part (b) (`AGENT_RULES` §4) once it reproduces the
record's economy: the recorded eco sends replayed as a schedule (what the pro sent, when the pro sent it, cash
permitting), not as a quota the finders may veto; its reactions stay the bot's. Measure: pro-copy income at round
14 within one send of the record's. Noted in `docs/decision/PRO_OPPONENT_REACTING_2026-10-31.md` (status
2026-11-01). No run is started on it (plan: one paired run a week, none before the openings and profiles land).
