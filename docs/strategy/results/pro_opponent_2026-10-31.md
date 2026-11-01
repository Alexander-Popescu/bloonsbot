### recorded-pro opponent, first run: pro book vs champion 0, record rules (Arena), 2026-10-31

2026-10-31, commit `18e1793`, seed 1, 80 games (5 maps x 2 sides per block, batch 40, max 80), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, interchange, snowy_castle.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory. Rules: Arena/Default (50 games), Arena/FreePowerups_BoostsOnly (30 games). Bot powers: TowerPower_Boost+BloonPower_Boost+TrackPower_RedHotSpikes (80 games).
Versions: behaviour `pro` `786fca0577eda91b` (not a registered champion), compute `default` `716c2274fa018f76`, opponent model `a157bde22f0e3f20`, decider `e55ab7de2a58057a`, engine `4e225c0ef309bd86`, commit `18e1793`.

**Overall: 74-0-6 92% [85, 97] (W-D-L, score [95% CI]), Elo +436 [+296, +577].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR +8.96 in [-2.94, +2.94] -> **H1** (stopped by max_games).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| park | 1 | 5-0-3 62% [31, 86] | +89 [-142, +320] |
| the_rift | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| the_rift | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| offside | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| interchange | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| interchange | 1 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| snowy_castle | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| snowy_castle | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| all | 0 | 40-0-0 100% [91, 100] | +763* [+407, +inf] |
| all | 1 | 34-0-6 85% [71, 93] | +301 [+155, +448] |

Bot deaths 6/80, death round {13: 2, 14: 4} (q10/50/90 [13, 14, 14]); leaks in 16 games, leak time q10/50/90 168/209/264 s, first-leak round q10/50/90 [6, 11, 14]; lives lost by round {'1-5': 8, '6-10': 61, '11-15': 1097}.

Pro opponent: 46 distinct records (59 slots) in 80 games; inputs 29704, submitted 30280, accepted 10918, deferred 1730 (1245 bought later), dropped 378 {'cash': 254, 'ref': 101, 'locked': 23}, refused 376 {'invalid_argument': 174, 'queue_full': 131, 'no_such_tower': 33, 'modifier_locked': 17, 'power_invalid_target': 13, 'no_ability': 6, 'unsupported': 2}, queue retries 18985.

**Ablation `behaviour=default`** (`search:default,behaviour=pro,behaviour=default` on the same 80 games): variant vs opponent 78-0-2 98% [91, 99], Elo +636 [+409, +864]; pairs variant-better / equal / worse 4 / 76 / 0, pair Elo +17 [-58, +93], mean score difference +0.050 [+0.002, +0.098]; SPRT on the pairs: LLR -0.25 in [-2.94, +2.94] -> **undecided**.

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
| snowy_castle | 0 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |
| snowy_castle | 1 | 8-0-0 100% [68, 100] | +492* [+127, +inf] |

Wall 6021 s, 0.027 games/s on 6 workers.

## Reading (coordinator, 2026-10-31)

**This is a floor, not a strength measure.** The pro replays its recorded inputs open loop: its sends, builds and
timing were chosen against its real opponent's board, it never answers a rush the bot sends, never patches a leak
the bot causes, and the bot sees its exact cash and income (memory visibility). Both arms win nearly every game
(pro book 74-0-6, champion 0 78-0-2, pairs 4 / 76 / 0 for champion 0, score difference +0.050 [+0.002, +0.098]),
so this opponent as built does not separate bots. The user's question "does the bot beat most pros?" is not
answered by it: the only reacting opponents are the best-response rusher (harder than any human) and the ladder.

The harness now has a scorecard for this (branch `eval-pro-r14`, `tools/evaluate.py --score-round 14`): both seats'
alive / lives / cash / income / tower value at the first tick of round 14, survival over all games, each seat's
dead-before-14 count, and the bot-minus-opponent mean and median over the games with both alive (n stated). The
scorecard's measure is the bot at `attack=0` vs the pro's recorded sends at round 14 (`--bot search:defence_only`, so
the bot's rushes do not kill the pro early); the next pro-opponent run is measured by it, not by the win (not run yet).

What it does say:
- **The replay is mostly faithful.** 30280 submissions of 29704 inputs, 10918 accepted after 18985 queue-full
  retries (pros hold the send button; the sim's queue frees a few ticks later), 1730 deferred for cash of which
  1245 bought later, 378 dropped (254 cash, 101 lost tower refs, 23 locked), 376 refused (174 invalid_argument,
  131 queue_full at the retry cap, 33 no_such_tower, 17 modifier_locked, 13 power_invalid_target, 6 no_ability).
  So about 2.5 % of the pro's inputs are lost, mostly cash the pro had in its game and not here (its eco differs
  once a send is refused), and the `invalid_argument` refusals (an ability or target the sim does not accept) are
  the next fidelity item.
- **The bot's losses are all on side 1** (34-0-6 vs 40-0-0 on side 0), at rounds 13 to 14, on park / offside /
  interchange; champion 0 loses 2 there. A pro slot recorded on side 0 is played on side 0 (its placements are
  side-specific), so "bot on side 1" is also "the pro on its own recorded side": the one case where the replay is
  exact. The 6 deaths are real pro rush rounds (13 to 14) the pro book arm did not hold.
- **Games end by round 14** because the pro's lives run out against the bot's rushes it never defends, so nothing
  after round 14 is measured.

To make the opponent informative: (1) a reacting layer on top of the replay (the recorded build order and eco pace,
but sends and defence fixes chosen by the bot's own finders when the recorded ones no longer fit), or (2) the
replay restricted to the pro's eco and build while the bot is scored on survival and income at round 14, not on
the win. (2) is a report change only and is the next step; (1) is a design item.

## Losses and early ends (coordinator, 2026-10-31, from the run's game records)

**The six losses are one pattern.** All six pro-book losses, and both champion-0 losses, are side-1 games (the bot
on the right, the pro replaying a left-recorded slot; side-0 games replay right-recorded slots, so the two sides
draw different pros). Each lost game has no leak or a handful before round 13, then 114 to 147 lives go in a single
round:

| game | map | pro (record/slot) | bot end | leaks per round | champion 0 on the same draw |
|---|---|---|---|---|---|
| 11 | park | Testing.. DUDOUGM/0 | r13 | r8 5, r9 5, r13 114 | lost r16 (same send, two rounds later) |
| 21 | park | FaZe_SwEaT DUDOUXD/0 | r14 | r14 143 | won r10, 0 leaks (killed the pro first) |
| 25 | offside | KiLlZbRaDz DUDOLAP/0 | r13 | r9 4, r13 131 | won r13, 2 leaks |
| 27 | interchange | ninjayas DUDOPAW/0 | r14 | r13 10, r14 115 | lost r14 (same) |
| 71 | park | Alfie DUEKDSG/0 | r14 | r14 147 | won r17, 0 leaks (held the same send) |
| 75 | offside | Artherolc1616 DUDOYPB/0 | r14 | r14 142 | won r13, 0 leaks |

In four of the six draws champion 0 wins: twice by killing the pro earlier, twice by holding the very send that
empties the pro-behaviour bot (71, 75). The pro behaviour here is the book plus `eco.above_fix_hold` and
`eco.in_danger` = True (hash 786fca05...), so the suspect is eco running above a fix hold into the round 13-14
send: the defence is short when the recorded all-in arrives. The Arena paired run should ablate the two eco keys
separately from the book before either ships in a champion.

**Most wins are the early-rush artifact.** 22 of the bot's 74 wins end by round 6, 15 of them in round 4, with
the pro at 0 lives. The pro's inputs up to then were accepted (0 deferred, 0 dropped in nearly all of them) and 28
to 1141 inputs remain unplayed: the recorded pro built eco-first against an opponent who did not rush at round 3-4,
the bot's early rush kills a defence that was never meant to hold it, and the open-loop replay cannot answer. The
pro reaches round 14 in about 39 of 80 games. The win rate therefore measures the replay's inability to react
far more than the bot's strength, and a scorecard at round 14 inherits the problem unless the pro is still alive.

Correction (2026-11-01, `pro_scorecard_2026-11-01.md`): the killer is not the rush. With the kill finder off the same
early deaths happen (21 of 80 games by round 6, 15 at round 4, the bot at 150 lives in all of them): the bot's eco
stream through rounds 2-3 beats openings that leaked those rounds on purpose because the real opponent did not send.

**What the next pro-opponent run should be.** Pair the round-14 scorecard (branch `eval-pro-r14`) with a bot that
does not rush: `SearchConfig.attack=False` (preset `defence_only`, or `attack=0` in the bot spec) keeps the eco
sends and the fixes but plays no kill. Then the pro's recorded sends arrive on schedule, and the scorecard compares
lives, cash, income and tower value at round 14 against a real pro's send timing, which is exactly where the bot
loses to the br rusher and to the pro. The side-1 question stays open: both bots' losses are all on side 1, but the
per-side pro pools differ, so a mirrored rerun (the same records with the map sides swapped) is the test.

**Side check against the br rusher (run A, same bots, 80 games, `pro_paired_A_book_2026-10-31.md`).** The pro
book bot went 28-0-12 on side 0 and 25-0-15 on side 1; champion 0 24-0-16 and 16-0-24. So a side-1 weakness exists
against br as well and is champion 0's more than the book's, which argues against the pro book's mirrored spots as
the cause. Against br every loss falls in rounds 19 to 32, while the pro's wipes come in rounds 13 to 14: the
recorded pro's round-13 all-in is an attack the br rusher does not make, and the bot has no answer for it yet. By
map, hydro_dam is the book bot's worst against br (4 wins of 16).
