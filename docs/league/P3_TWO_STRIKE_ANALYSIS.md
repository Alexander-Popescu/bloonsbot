# Phase 3 two-strike trace analysis (goldenPlan Part 2 items 3, 4, 9)

2026-11-27. Code read: `wt/p3_def` at `33d7b2ca`. Two games played once each on it with the untracked
`wt/p3_def/tools/_trace_p2.py`: `push|P2|game|0` (died round 13) and `push|P6|in_ruins|0` (died round 23). The
baseline is read from `wt/p0_livefix/game_data/test/p0_push.json` (no baseline trace was made). "Verified" = read
in one of the two traces, the baseline JSON, the reference document or the code line named. "Estimate" =
arithmetic here. Not done in the time box: a baseline trace, any hand-named board fork (the trace script has no
such call), the `interchange` trace.

`p3_push` (in flight when this was written): 24 games finished, 24 deaths: P1, P2, P3 on all eight maps, all at
round 13 (`wt/p3_def/game_data/bg/p3_push.log`). Verified. The baseline dies once in those 24.

## 1. The push harness

- Definitions: `tools/league_lib/push_league.json`. Opponent = `net_lib.data.PASSIVE` (`tools/net_lib/data.py:55`):
  no farm, `eco: None`, no sends, a fixed Apprentice / Chipper build, 100,000 extra lives. Verified.
- Money: `tools/net.py:1056-1066`. At the start of the push round his build stops and the price of the push is
  added to his cash. Nothing before that round shows it. Verified.
- Pushes and their price (`grant` in the JSON, verified):

| push | round | sends | price | his cash the round before (trace) | cash + income to the push round's end | + sale of all his towers |
|---|---|---|---|---|---|---|
| P8 | 11 | 24 regrow White groups | 5,400 | 3,950 (r10, game) | about 4,900 | pays |
| P1 | 13 | 12 regrow Rainbow groups | 11,880 | 4,650 (r12, game), 4,900 (in_ruins) | about 5,600 | about 10,500 (estimate), short |
| P2 | 13 | 20 regrow Rainbow groups | 19,800 | same | same | short by half |
| P3 | 13 | 8 camo regrow Rainbow + 5 camo Zebra groups | 19,844 | same | same | short by half |
| P4 | 18 | 30 camo regrow Ceramic | 35,640 | 300 (r17, in_ruins) | about 1,300 | short 2 to 30 times |
| P5 | 20 | 1 BFB | 2,500 | 1,850 (r19), 3,050 (r20) | pays | pays |
| P6 | 22 | 3 BFB | 7,500 | 3,700 (r21) | about 4,700: 1 BFB | 3,700 + 12,720 (trace, r22): pays |
| P7 | 24 | 1 ZOMG | 9,000 | not read | about 5,000 (estimate) | pays (estimate) |

  His income is 250 a payout all game; his tower sale value at round 12 was not read (estimate 5,000).
- What an estimate can see: `react._threats` (`react.py:1106-1125`) already counts his cash + his farms' sale +
  income to the end of the next round, with the sends unlocked by then (`AHEAD_ROUNDS` 1). Against this opponent
  that is 5,600 at round 12: five regrow Rainbow groups, which the board holds, so the reserve is 0-250 (trace,
  round 12). P1-P4, 32 of the 64 games, are not payable by anything he shows, one or two rounds ahead, by any
  estimate, including one that sells everything he owns. P5 and P8 are payable from cash; P6 and P7 only when his
  defence towers' sale is counted, which `_threats` does not do (`react.py:1115`: farms only).
- A real high-rank opponent: the reference's round-13 senders (DUDOEDC 27 regrow Rainbow groups, 26,730; DUEKWVA
  17, 16,830; DVVWYEW 14 at round 14, 14,216; `REFERENCE_FWC_2026-11-27.md:155-173`, verified) pay from an economy
  that is on the screen for many rounds. P1-P3's size is realistic; what is not is that the money appears from
  nothing. Both recorded round-13 sends of 17 and 27 groups ended the game: the reference has no seat that held
  one.

## 2. Why the baseline holds P1-P4 and `p3_def` does not

Baseline at the start of round 12 (JSON, verified): `game`: Apprentices 1/1 1/1 0/3 0/1 0/1, Chipper 0/0, farms
2/0 2/0, cash 350, value 11,080 (defence sale 6,280, about 7,850 paid). `cards`: Apprentices 1/2 1/1 0/3 0/0,
three farms. `baggage_claim`: 1/3 1/1 1/0 1/0 1/0 0/0, three farms. The 0/3 (Dragon's Breath) comes from
`LATE_SET`, a round table. During the P2 push on `game` it sold both 2/0 farms (4,800) and ended round 15 with
2/1 2/1 0/3 0/3 0/1, Chipper 1/0, one farm 1/0: defence sale about 10,880, about 13,600 paid, 0 lives lost. So the
board that held 20 regrow Rainbow groups on `game` is about 13,600 of Apprentices, of which 7,850 stood a full
round before and 5,750 was bought during the push by farm sales. Which of those towers is the minimum was not
forked. Income 269 at round 12.

`p3_def`, same game (trace, verified): round 13 starts with Apprentices 0/1 0/1, Chipper 1/1 (about 2,700 paid),
four farms 2/0 (sale 9,600), cash 489, lives 95, income 443. Readiness: reserve 0-250 in round 12; at the first
think of round 13 (tick 14,142, 36 ticks after the grant) it returns 3,100 and promote = Apprentice 0/3. In that
same think: board as it stands loses 1,995; best single 1,876; best bundle (6,800 + Tower Boost) 605, with 95
lives. The base fork's loss then grows think by think, 60 ticks apart: 1,995, 2,488, 3,350, 3,764, 4,565, 4,933.
A bundle with the 0/3 at tick 14,322 loses 3,700. The bot buys 400, 450, a 600 Chipper, 250: 1,700 in all, and
dies with all four farms standing.

Why late money does not hold when early money does:
1. Regrow. Every child of a regrow Rainbow grows back to a Rainbow; a board that pops layers without finishing
   multiplies the rush (Tower Boost alone 2,999 against 1,995 with nothing; a bundle with it 1,469 against 2,992
   without). The loss is not proportional to the missing defence: below the holding board it explodes. Whether
   the engine's regrow growth matches the game was not checked here.
2. Landing time. A panel action lands 50 ticks after it is issued (`react.PANEL_DELAY_TICKS`), one after another:
   a bundle of four farm sales and four upgrades is about 400 ticks, of a round of 580-1,000 ticks. The bloons are
   past the towers by then.
3. Lead time needed: the holding board must stand when his first bloon enters, that is before the push round
   starts. Seen: baseline 0/3 standing 580 ticks ahead holds; v2 0/3 landing 350 ticks ahead with one farm left
   died (`P2_TWO_STRIKE_ANALYSIS.md` section 3); `p3_def` at +36 ticks with 10,089 at hand has no holding bundle.
   The exact minimum was not forked. One full round is the verified safe figure.

## 3. P5-P7

- A holding board exists in the simulator: the baseline holds P6 on `game`, `shallow_river`, `sprinkler` (139
  lost) and P7 on `game`, `in_ruins`, `sprinkler` (JSON, verified). `game`, round 22: Apprentices 1/3 1/1 0/3 0/3
  0/3, Chipper 3/0 (defence sale 17,440, about 21,800 paid), four farms; during the push one farm is sold and the
  Chipper goes to 4/2; round 25: 2/3 2/3 1/3 0/3 0/3, Chipper 4/2. So three BFBs are held on that map by about
  28,500 of defence with a Chipper 4/2 landing during the push. The same baseline board on `in_ruins` (1/3 1/3 0/3
  0/3, Chipper 3/0, total value 32,360 + cash 3,119) dies: the map decides at that budget.
- `p3_def`, `in_ruins`, round 22 (trace): Apprentices 2/3 2/2 1/1 0/0, Chipper 3/2 (about 15,000 paid), four
  farms 3/0, cash 1,533, income 2,018; the round before it put 14,130 into eco sends with the reserve at 0. Base
  fork loses 4,474; best bundle 9,050 loses 1,983. The bundles are Apprentice x/3 chains only; Chipper 4/2 first
  appears in a bundle in round 23 (7,200-8,400, loses 388-621 with 98 lives). Phoenix (2/4) is bought at tick
  29,880 and used at 29,970: the fork with it loses 343-401. 16,750 is spent in rounds 22-23 in ten single
  purchases from income; the four 3/0 farms are never sold. Dies round 23.
- Whether a board within `p3_def`'s wealth at round 22 on `in_ruins` (about 15,000 standing + cash + four 3/0
  farms) holds if it stands before the round was not forked: open. The baseline result says yes on three maps of
  eight for P6 and P7 with less money. So these deaths are first the defence engine (late, one purchase a think,
  farms unsold), not only the dummy. The kill side cannot answer in this harness (section 6d).

## 4. The missing root mechanism

Both strikes changed how purchases are chosen once the rush is on the track. The traces say the rush is lost before
that: against regrow and MOAB-class rushes a purchase that lands after his first bloon does not hold, and the
board is thin because the readiness check tests the wrong thing at the wrong time.

Principle: **the board must at every moment hold the strongest rush his whole wealth pays at the next unlock,
counting only what of ours can land before his bloons arrive; whatever cannot land in time must already stand.**
No round, map or opponent script; the unlock table and his shown wealth only.

Design:
1. `react._threats` (`react.py:1115`): his money = cash + income to then + the sale of every tower he owns
   (`funds(state, him, gd)[-1]`), not farms only. An all-in is paid by selling.
2. `react.reserve` (`react.py:1174-1186`): our purchase in the fork is issued at his first send, not before it,
   with the bundle's real cumulative panel delays and its farm sales in front. Today the fork gives the purchase
   the cash and buys at tick 0.
3. Holds with the board alone: reserve 0, no promote (as now). Holds only with the lagged bundle: reserve = its
   price less farm sale value (as now). Does not hold: promote, and the promote is paid by farm sales when the
   cash is short (`player.py:625` buys it only from cash today), repeated until the lagged fork holds. The
   economy runs on everything else; it is blocked only while a promote is open.
4. `react.defend`, "no bundle holds": take the paid bundle with the fewest lives lost (farms sold), not the best
   cash single.

Expected effect in this harness:
- P1-P4: none. His wealth does not pay them until the grant (section 1). They stay at `p3_def`'s level (P1-P3
  24 of 24 dead) unless the harness shows the money earlier.
- P5-P8: all four become visible a round ahead with point 1. P6 `in_ruins`: the 14,130 of round-21 sends goes to
  a promote instead. Deaths there (baseline 11 of 24) should fall; by how much is not known before a run.
- Income: quiet rounds unchanged (`in_ruins` trace: 373 at round 10, 733 at round 15; `game`: 385 at round 10).

Falsifiers, two single games: (a) `P6 in_ruins`: in round 21 the reserve stays 0 or eco sends stay above 10,000;
or the board at the start of round 22 is unchanged; or it dies with farms standing. (b) `P2 game`: unchanged
death at round 13 is expected and falsifies nothing; if point 4 is in, the bot must sell farms in round 13 and the
lives lost in the best fork must fall below 605.

## 5. Can the criteria be met together in this harness

No.
- P1-P4 are 32 games whose money is invisible. The only thing that holds them is defence bought without a visible
  cause: the baseline's `LATE_SET`, a round table the Generality Gate forbids, and it is what holds the baseline's
  income at 261 / 285.
- The trade, from the numbers above: holding P2 on `game` takes about 7,850 of defence standing by round 12 plus
  4,800 in farms to sell (baseline; `interchange`: about 6,750 standing + three farms). `p3_def` has 2,700
  standing and 9,600 in farms at the same point and an income of 443 against 269. Moving 5,150 from sends bought
  in rounds 9-12 to defence costs about 5,150 / 25 x 1.04^10 = 300 of income at round 15 (estimate, by the
  Phase 2 math): `in_ruins`' 733 becomes about 430, `p2_eco_v3`'s 525 about 225-300.
- Phase 2 pair (650 at round 15, at most 12 deaths): not reachable here. Reachable pairs: about 285 with 12 deaths
  (the baseline, by a round table), or 525-733 with 30 or more deaths.
- Phase 3 (at most 4 deaths): not reachable here by a general rule: P1-P4 alone are 32 games.
- What makes it testable: the push opponent's money on the screen at least two rounds before the push (the grant
  given at `push_round - 2` in `net.py:1056`, or an opponent that earns it). Then section 4 can see every push,
  and the two criteria can be measured against each other. With the money visible the round-13 income cost is
  real (about 300 at round 15 on a push game); 650 should then be read on the quiet games.
- The reference has no seat that held a 17-27 group round-13 send; both ended the game.

## 6. Code faults in `p3_def`

a. Farms are never sold while dying. P2 `game`: four farms 2/0 (9,600) stand at death, 1,700 spent. P6
   `in_ruins`: four farms 3/0 stand at death. No `SellTower` in any answer printed in either push round.
   Verified. (`defend`'s fall-back after "no bundle holds" is the cash line.)
b. Promote is bought only when the cash covers it (`player.py:624-625`); at round 13 it asked for 3,100 with
   cash 489 and bought nothing. Verified.
c. `_threats` leaves out his defence towers' sale (`react.py:1115`). Verified in code.
d. Desperation race: "sends >= his lives 0", his lives read as 100,109 with offset 0 at both race checks: the
   push opponent's 100,000 extra lives are not given to `PlanPlayer.his_extra_lives` in the push game. Verified
   in the trace; where it should be set was not read.
e. Readiness cost: P6 game 4,631 forks, 192.8 s of 265.2 s wall in `reserve`, slowest act 6.8 s; P2 game 2,559
   forks, 105.8 of 116.6 s, slowest act 3.6 s. Verified. Not playable live.
f. Bundle list: the first four singles by lives lost; at round 22 that is 9,050 of Apprentice chains out of
   about 20,000 at hand, no Chipper 4/2 until round 23. Verified.
g. Tower Boost alone makes the fork's loss larger against regrow (2,999 against 1,995; 4,057 against 3,350) and
   smaller inside a strong bundle. Verified as fork output; consistent with regrow multiplication; whether the
   engine's regrow matches the game is not checked.
h. Bundles with Tower Boost refused by the engine in the fork: not looked at.

## Open, not verified

- No baseline trace; its sales and purchase ticks during a push are inferred from the round-12 and round-15 rows.
- No hand-named board was forked (Chipper 4/2 on Strong + Apprentice 2/4 standing before round 22; two 0/3
  standing before round 13): the minimum holding board and the exact lead time are not measured.
- His tower sale value at round 12 and his cash at round 23 are estimates.
- `p3_push` had not finished; only its first 24 games are read.
- `wt/p3_def/tools/_trace_p2.py` is untracked.
