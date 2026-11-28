# Phase 4 main-group regression: `p4_kill` (6874bcc8) against `main`

Inputs: `wt/p4_kill/game_data/bg/p4_main.log` (82 wins / 5 losses / 62 draws) and
`wt/p3_def2/game_data/bg/p3_main.log` (95 / 2 / 52), 149 games each; two traces on `p4_kill` with
`wt/p4_kill/tools/_trace_main.py` (`DUEKKBG/1 6 13`, `DUDOLAP/0`). Line numbers are `wt/p4_kill/bloonsim/decision_core/react.py`.

## 1. Games whose result changed (31 of 149)

| group | win -> draw | win -> loss | draw -> win |
|---|---|---|---|
| held (21 -> 17 wins) | `arena_20261107T053406Z` (r13 -> cut r21, his lives 20), `arena_20261107T030143Z` (r13 -> r15), `arena_20261126f` (r14 -> cut r19), `e10_match7c` (r8 -> r20) | none | none |
| scripts (22 -> 25) | `regrow8 game 1`, `rush9 game 0`, `rush10 game 0` | none | `pro_duekucb baggage_claim 1`, `black7 baggage_claim 0`, `black7 baggage_claim 1`, `regrow8 baggage_claim 0`, `regrow8 baggage_claim 1`, `regrow8 game 0` |
| real (12 -> 10) | `rush_village_app`, `rush_ice_app` | none | none |
| long | none | none | none |
| humans_train (40 -> 30) | `DUDOFVR/1`, `DUDOPKK/1` (cut r23, his lives 11), `DUDOYHG/1`, `DUDOXAK/0`, `DUEFLUO/1` (cut r22), `DUEKFRG/1` (lives 8 / 12), `DUEKFFT/0` (cut r19), `DUEKHHY/1`, `live:arena_20261126b`, `DVVHYXB/1` | `DUDOLAP/0` (r12 win -> r13), `DUEKKBG/1` (r8 win -> r13), `DUEKHHY/0` (r13 win -> r18) | `DUDOKEW/1` (cut r23 -> r20), `DUEKAPK/0` (r4), `DUEKVVV/1` (r10) |

Totals: 19 win -> draw, 3 win -> loss, 9 draw -> win (95 - 22 + 9 = 82). Unchanged losses: `DUDODGU/0`, `DVVHYXB/0`.

## 2. The two traced losses

No kill was started and no bait was sent in either game (no "KILL STARTED", no "BOOST BAIT", no bait row at all:
money spent on baits 0). In both, every candidate that passed the damage test after his all-in answer was turned
down by the survival fork (`first`, 1511-1517; row state "no kill: our board after its sales does not survive it
failing", 1549).

### `humans_train|DUEKKBG/1|seat|0` (old: win at round 8; new: loss at round 13, lives 0 / 133)

- Round 8, t9420, our lives 150, his 134 (needs 168 = 134 x 1.25), our board Farm 2/0 + 2 Apprentice 1/1:
  - 26x YellowGroup1 regrow $3,510, farm sold (+$2,400): damage 189 after his answer: refused by the survival fork.
  - 37x YellowGroup1 regrow $4,995, everything sold: damage 216: refused by the survival fork.
  - The same send started 851 ticks later: damage 170: "waits".
- t9478: he sends 47x YellowGroup1 ($2,588). We defend instead: $4,250 spent, farm sold, lives 150 -> 117.
- t9834 (round 8, after defending): 40x YellowGroup1 regrow $5,400, every tower sold: damage 189 (needs 168): refused
  by the survival fork.
- Round 13, t13614 on: 13x RainbowGroup1 $7,150 damage 1003, 7x RainbowGroup1 regrow $6,930 damage 1269, 19x
  ZebraGroup1 regrow damage 321, 15x ZebraGroup1 camo damage 362, his lives 133 (needs 166): all four refused by
  the survival fork.
- What killed us: his round-13 rush, 10x RainbowGroup1 camo regrow + 5x ZebraGroup1 camo, $12,100, on 3 Chippers +
  3 Apprentices (best 2/3) with cash 282 at the round's start (a $2,600 plan upgrade was bought at round 12); 117 -> 0.
- Not the damage figure: the refused rows are at 1.1x to 7.6x the damage needed. Not the candidate order: the
  killing candidates were forked. The old round-8 kill itself was not re-run on `main` (unverified which send it
  was); on `main` the test at this point was "he has lost the damage before we lose our lives" (old `first`).

### `humans_train|DUDOLAP/0|seat|0` (old: win at round 12; new: loss at round 13, lives 0 / 126)

- Round 10: 42x PinkGroup1 regrow $6,804, everything sold: damage 188 (needs 186, his lives 149): refused by the
  survival fork.
- Round 11: 32x WhiteGroup1 $4,000 (two farms sold) damage 234; 21x WhiteGroup1 regrow $4,725 damage 338; 37x
  WhiteGroup1 regrow $8,325 (everything sold) damage 560: all refused by the survival fork.
- Round 12 (the old kill's round), his lives 149, needs 186: 18x ZebraSpaced1 camo $4,950 (two farms sold) damage
  706; 35x BlackGroup1 $5,250 damage 203; 43x YellowGroup1 regrow $5,805 damage 290; 26x WhiteGroup1 regrow $5,850
  damage 516; 42x WhiteGroup1 regrow $9,450 damage 842: all refused by the survival fork.
- What killed us: at the end of round 12 he sold every tower but one Cobra 4/0 and sent 12x RainbowGroup1 regrow
  ($5,940), then 2x RainbowGroup1 + 4x PinkGroup1 ($1,460). We sold three farms and spent $6,650 on defence; lives
  134 -> 31 at t14406 -> 0 in round 13. The desperation race rows then read "he is not dead before we are".

## 3. Which change costs what

1. Survival fork (`_race` with `need=None`, 1113-1139, called by `first` 1511 and `kill_holds` 1616): the cause of
   both traced losses and of the lost kills in them. Verified in those two games; for the other 20 lost wins it is
   unverified (not traced), and it is the only one of the four changes that can refuse a kill `main` accepted.
   It is too strict by construction: he is kept alive after taking 1.1x to 7.6x his lives, the fork runs to the end
   of the next round, and we buy nothing with every sale already spent on the send. A level that sells every tower
   cannot pass it; a level that sells the farms passes only when the standing towers alone hold two rounds plus his
   strongest rush. `main` asked whether he had lost the damage before we lost our lives (the race stops when he
   is dead), which is what "our side survives any counter-rush" means when the kill kills.
2. Baits: none sent in the two traced games, so they cost nothing there. Whether baits drained money in other games
   is unverified. Read from the code: a bait has no survival check (1567-1581), and a bait that succeeds writes
   nothing to `seen`, so it is offered again at the next think while his Tower Boost is still ready (a recorded
   seat that leaks but does not boost).
3. The single after-answer damage figure: it did not refuse any kill in the two traces. For the kill decision it is
   the same test as `main` (main also required the after-answer damage when the standing-board damage reached the
   margin). It changes only what `seen` keeps (1490-1492: the after-answer damage, lower than the standing-board
   damage), so a candidate reopens less often through 1099. Effect on the result unverified. It assumes an answer
   a recorded seat does not make, on `main` and here alike: not the regression.
4. Candidates over every unlocked set (`_candidates`, 1063) and the liquidation: not seen refusing anything. The 6
   draw -> win in scripts and 3 in humans_train come from the new code; which item, unverified.

New losses: all three are former wins the bot no longer takes (two verified, `DUEKHHY/0` unverified); the opponent
then lives to send the rush that kills us. No loss traced to a bait or a liquidation.

## 4. Corrections (one Opus revision, `react.py` only)

1. `kill.first` (1511-1517): take the race's goal as a parameter. For a kill level call
   `_race(state, me, gd, c[3], need, pr.KILL_LAG, sales=sold(level), until=until, pr=pr)` and return
   `hurt >= need and lost * pr.DEFEND_MARGIN < int(state.players[me].lives)` (main's test: he has lost the damage
   before we lose our lives, his counter-rush running). Row state on failure: "no kill: he is not dead before we
   are". For the liquidation call (1552) keep `need=None`: he stays alive there, and nothing of ours is sold.
2. `kill_holds` (1615-1619): the same split: `f[1] >= need` -> `_race(..., need, ...)` with `hurt >= need and
   lost * DEFEND_MARGIN < lives`; the `_crushes` branch keeps `_race(..., None, ...)`.
3. Baits (1567-1581): before returning a bait, require `first(levels[0], (*c[:3], sends), row, pr.KILL_LAG)` with
   `need=None` (he stays alive after a bait; nothing sold), fork budget `+ 3` instead of `+ 2` at 1568; and write
   `seen[("bait", _name(c))] = (his, lives, c[1], hurt)` on success as on failure, so the same bait is offered
   again only when his board or lives changed. Same survival term in `kill_holds`' bait branch (1620).
4. No change to the damage figure, `_candidates`, `_crushes`, `_open`.
5. Docstrings of `_race`, `kill`, `kill_holds` restated to match.

Measurement of the revision: the seats `DUEKKBG/1`, `DUDOLAP/0`, `DUEKHHY/0`, `DUEKFRG/1` (win at rounds 8 / 12 / 13 /
7 on `main`), then the main groups.

## Open

- Corrections 1-3 are not built or run: unverified.
- `DUEKHHY/0` and the 19 win -> draw games were not traced.
- No game with a bait or a liquidation fired was read; their cost and gain are unmeasured.
- `DUDOLAP/0` ended with his lives 126 in the trace and 124 in the test run.
