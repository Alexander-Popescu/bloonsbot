# Phase 2 two-strike trace analysis (goldenPlan Part 2 item 9, Task 2.3)

2026-11-27. Code read: `wt/p2_eco_v2` at `e1e46dca`. Two games were played once each on that code with an untracked
script, `wt/p2_eco_v2/tools/_trace_p2.py` (it wraps `PlanPlayer._act / _economy / _choose_eco_action / _late /
_think` and `react.licensed`, plays one `tools/net.py` push game through `net._botlive_game`, and prints per round
the state, every purchase, the cash spent by kind and the outcome of every call). No existing tool prints this:
`net.py test` passes no log sink, so `plan_log.py` has nothing to read. Games traced: `push|P2|game|0` (died round
14, as in the stored test) and `push|P6|in_ruins|0` (quiet to round 21, died in the round-22 push, as stored).
`push|P1|cards|0` was not run (time box); the in_ruins game is the quiet game of rounds 8-15.

"Verified" below = read in one of those two traces. "Arithmetic" = computed here from the math doc's numbers.

## 1. Rounds 8-15 of the quiet game (in_ruins): who holds the cash — verified

| round | cash at start | income | bought in the round | calls that bought no economy, by blocking condition |
|---|---|---|---|---|
| 8 | 508 | 377.4 | farm 1/0 -> 2/0 1,500; 3 Yellow sends 225; defence answer 500 | cash held for a farm step 164 of 225; cash below the cheapest candidate 37; action on its way 19 |
| 9 | 584 | 386.4 | new farm 1,100 + 0/0 -> 1/0 400; defence answers 700; sends 0 | held for a farm step 84 of 131; action on its way 32; below cheapest 11 |
| 10 | 57 | 386.4 | late defence 500; defence answers 400; sends 0 | late defence open (sends only, keep 2,600 / 500) 128 of 155 |
| 11 | 1,336 | 386.4 | late defence 3,100; sends 0 | late open 114 of 132 |
| 12 | 29 | 386.4 | nothing | late open, keep 2,600: 103 of 103 |
| 13 | 1,822 | 386.4 | late defence 2,600; 1 Pink send 90 | late open 74 of 155; held for a farm step 58 |
| 14 | 928 | 390.0 | 3 farm steps 3,000; sends 1,080 | held for a farm step 164 of 266; below cheapest 65 |
| 15 | 83 | 433.2 | farm step 1,500; sends 1,350 | below cheapest 82; held for a farm step 59 |

Rounds 8-15, 1,335 calls: held for a farm step 529 (40%), late defence open 419 (31%), cash below the cheapest
candidate 207 (16%), action on its way 146 (11%). `licensed` refusals 0, `_short` 1 call, the defence reserve 0 on
almost every call (0-700 over the game). In the game-map trace `licensed` refused once in round 8 and that refusal
was kept for 29 calls; nothing else.

Cash spent in rounds 8-14 (what decides the round-15 income): 15,195, of it late defence (`LATE_SET`) 6,200 (41%),
farm steps 6,000 (39%), `defend` answers 1,600 (11%), eco sends 1,395 (9%).

The one mechanism: **an eco send is the last claimant in a fixed chain, not a competitor.** `PlanPlayer._act`
(`player.py:388-392`) takes, in order, the think's answer, the plan step, the late purchase when the cash covers it,
and only then `_economy`; while a `LATE_SET` entry is open `_economy` runs with `farms=False` and `keep` = the next
late purchase's price (`player.py:615`, `:653`), so sends need cash above 2,600 and the late purchase takes the
cash the moment it reaches 2,600: income is exactly 386.4 from round 9 to round 13. Outside that window the
two-payout hold (`player.py:662-664`) holds the cash for a farm step on 60-73% of calls, because every farm step
ranks ahead of the send (payback printed 47-92 s against 150 s: `_farm_steps` divides by `plan._length`, 10-22 s in
these games, `player.py:693`). When neither applies the sends run at full rate: rounds 15-19 put 1,350 / 3,330 /
4,500 / 0 (late open again, 4,100 + 2,600) / 4,050 into sends and income goes 433 -> 487 -> 620 -> 800 -> 800 -> 962,
then 1,110 at round 21. The bot reaches the winners' round-15 income five rounds late.

The game-map trace shows the same with one more claimant: `defend`'s natural bar (`nat0`, `react.py:631-639`,
restored by v2 change 2) bought 6 Apprentices and 5 cheap upgrades at 150 lives: 2,200 in round 8, 500 in round 9,
1,050 in round 10 (7 Apprentices at round 10; the winners have 1.6). Income there is 394.5 from round 9 to death.

## 2. Is 650 at round 15 reachable — arithmetic

- Clock (verified, both traces): round 10 starts at tick 11,480-11,540 (32 payouts), round 15 at tick 16,344 (45
  payouts); sends unlock at round 2, tick 1,350-1,510 (payout 4).
- Upper bound, every payout into sends from round 2, nothing else bought: income x 1.04 per payout (25 per +1):
  250 x 1.04^28 = 750 at round 10, 250 x 1.04^41 = 1,248 at round 15. The queue does not bind from round 4
  (BlueGroup1 takes 10 sends per payout, 17 income; 10-16 are needed).
- A dollar of defence or farm bought at payout k costs 1.04^(n-k) / 25 income at payout n. The winners' defence
  value (2,908 at round 10, 3,968 at round 15), bought mostly by payout 14: about -275 at round 10 and -520 at
  round 15. That leaves about 470 at round 10 and 730 at round 15 with no farm at all; a farm to 2/0 (3,000, payback
  7.3 rounds = 110-160 s at 15-22 s rounds) is about neutral against the send (150 s).
- From the bot's own round-9 position (income 386-394): 650 needs +256, about 5,500-6,400 into sends in rounds
  9-14. The cash coming in over those rounds is about 8,200 (14.5 payouts x 390 + bananas). So at least 70% of it
  must go to sends: defence and farms together at most about 2,000-2,500 in rounds 9-14. v2 spends 13,800 there
  (in_ruins: late 6,200, farms 6,000, answers 1,600).
- What the recorded winners do (`REFERENCE_FWC_2026-11-27.md`; n = 3 seats at round 15, not replayed here):
  DUEKFFT (1,032) sent 18,259 in rounds 6-14, stands at round 15 with one Apprentice 0/3 and one farm 2/0 (from
  three Apprentices and two farms at round 10: it sold); DUEKUCB (901) sent 13,256 and used Dual Eco Boost three
  times; DUDOBHC (592) sent 5,109 and used Super Eco Boost three times. Two of the three use economy powers the
  bot's rules do not have. All three hold round 15 with 1-2 Apprentices and 30-121 lives; farms fall from 3.1 at
  round 10 to 1.0 at round 15. Their sends from round 13 on are rushes (camo Yellow, Zebra) that also pay income.
- Verdict: 650 is reachable by a general rule only when rounds 9-14 spend at most about 2,500 on anything that is
  not a send, which means no 3,100-6,200 pre-bought late defence and no farm step in those rounds. With the
  present defence engine the push test then loses more games at round 13 (section 3). The split that reaches it:
  defence about 3,000 by round 10 and 4,000 by round 15, one farm at 2/0, everything else to sends from round 2.
  Note the criterion counts eco income only: the bot's bananas at round 15 (three farms 2/0 and one 1/0, 1,411 a
  round, about 500 per payout at 17 s rounds) are not in it.

## 3. P2 (20 regrow Rainbows, round 13): v2 dies 4 times, baseline 0 — verified for `game`, JSON for the rest

Round-12 start, v2 against baseline (cash + sale value of all towers):

| map | v2 | baseline |
|---|---|---|
| game | cash 2,400, value 7,560; farms 2/0; App 1/1 1/1 1/0 0/2 0/1 0/1 0/0, Chipper 0/0 | cash 350, value 11,080; farms 2/0 2/0; App 1/1 1/1 0/3 0/1 0/1, Chipper 0/0 |
| baggage_claim | cash 835, value 8,280; farms 2/0 1/0; App 1/3 1/1, Chipper 1/0 | cash 122, value 12,080; farms 2/0 2/0 1/0; App 1/3 1/1 1/0 1/0 1/0 0/0 |
| interchange | cash 2,394, value 6,520; farms 2/0 1/0; App 1/1 1/0 0/2 0/1 | cash 7, value 11,400; farms 2/0 2/0 1/0; App 1/3 1/1 0/2 0/0 |
| shallow_river | cash 2,368, value 7,160; farms 2/0 1/0; App 1/2 0/1 0/1, Chippers 0/1 0/0 | cash 754, value 9,040; farms 2/0 1/0; App 1/1 1/1 0/1 x5, Chipper 1/1 |

The `game` trace: v2 starts round 13 with cash 114 (3,100 went to the late set at ticks 13,680 and 13,752), one
farm (sale 2,400), App 0/3, 1/2 and five more, Chipper 0/0. `defend`: tick 14,010 Tower Boost taken (its fork: 0
lost); tick 14,070 "holds"; tick 14,130 base fork loses 267, App upgrade for 200 taken (fork: 0 lost); tick 14,190
base fork loses 365 again, the only farm is sold for an App 2/x 1,200; then 1,200, 250, 250, 250, 500, one purchase
per think, while the base fork's loss goes 636 -> 406 -> 781 -> 1,689 -> 1,150; from tick 14,814 cash is 88, nothing
is left to sell, 150 lives are lost. 2,650 cash + one farm sale were spent, in nine single purchases, each chosen
by a fork that said it held or lost least and was contradicted at the next think.

Cause, in order of weight:
1. Less to sell. At round 12 v2's cash + sale value is 2,000-3,100 lower than the baseline's on three of the four
   maps (1,120 lower on game): v2 has one or two farms where the baseline has two or three, and 3,400-3,600 of
   v2's money is in sends, which cannot be sold. The baseline ends the P2 game with one farm 1/0 where it had two
   2/0: it paid the push by farm sales (JSON only, no baseline trace).
2. The 0/3 Apprentice later or missing. The late set is still triggered (round 10 on), but it is paid from what is
   left after sends and farm steps, so it lands in the middle of round 12 (game) or not before the push
   (interchange, shallow_river hold 2,394 / 2,368 at round 12, short of 2,600); the baseline has it at round 12
   on three of four maps.
3. The reserve returns 0-700 before the push in every think read: `react._threats` prices his rush from his cash
   (4,650 at round 12); the test gives him 19,800 at the push round's start. No reserve rule can see this push.
4. `defend` returns one purchase per think and its forks against regrow bloons disagree from think to think (0
   lost, then 365, 60 ticks later). This is the cheapest-holder loop, Phase 3.

## 4. Late death with cash in hand (`push|P6|in_ruins|0`, 3 x BFBGroup1 at round 22) — verified

Round 22 start: cash 4,776, four Apprentices 1/3, Chipper 3/0 (bought in round 21 by the late set: 5,250), farms
2/0 2/0 2/0 3/0 (sale 12,160): 16,936 at hand. Tick 27,534: the base fork loses 4,667 lives; of 13 single purchases
forked none loses fewer than 3,991; Tower Boost is taken. Every later think: no single purchase holds (best
2,330-3,140 lost); `defend` takes the single purchase with the best fork end each think: App 2/3 1,200, App 2/3
1,200, new App 500, App 2/3 1,200, a farm sold for one App upgrade, new App 500. "Wait for the cash, then Chipper
4/0" (6,000) is a row (2,407 lost) and is never bought while 4,776 + 12,160 is at hand, because a purchase the cash
does not pay is only a waiting row or a sale answer tried after the cash answers, and no fork ever holds two
purchases together. Nothing held because no single step holds three BFB groups and `defend` has no row for a set
of purchases paid by all the cash and farm sales at once. This is the defence engine (Phase 3), not the economy.

## 5. The missing root mechanism

Both builds changed how the economy purchase is *chosen* and left untouched who is *allowed to spend first*. The
cash is claimed by four rules in a fixed order, each with its own trigger and none comparing itself with the
others: `defend`'s natural bar (buys any cash answer that leaks one natural life fewer, at 150 lives), the
`LATE_SET` round table (pre-buys 3,100-6,200 and blocks every send while open), the two-payout farm hold, and last
the eco send. The reserve, the one quantity built to say how much money defence needs, is 0-700 and is read by
none of the first three. The principle that is missing: **one budget. A dollar goes to defence only when a fork
fails without it (what is on the track, or the worst rush his money pays: the reserve); every other dollar goes to
the economy move of shortest payback; and the reserve is held in what can be sold (cash plus farm sale value), so a
farm counts as 80% reserve and a send as none.** No round number, map or opponent script is in it, and it removes
two special cases (`LATE_SET`'s keep, `nat0`).

Design, in code terms:
- `PlanPlayer._act` (`player.py:388-392`): the late purchase leaves the dispatch; `_economy` is called with
  `keep = 0`, `farms = True` always. `_late` / `LATE_SET` are deleted here and their job (the towers a known rush
  needs) is `react.reserve`'s answer set, bought by `defend` when the rush is on the track.
- `react.defend.holds` (`react.py:570`): the `f[0] - f[5] <= nat0` term and the `"nat"` stage go; a natural leak is
  judged by `within` alone, with its floor read from the match's starting lives, not re-based each think
  (`react.py:120`: `max(LIFE_FLOOR, LIFE_SHARE x start lives)`), which is what stopped v1's compounding leak.
- `react.reserve` (`react.py:956`): `_counter(..., until=next_end(...))` instead of `until=0` (his money to the
  next round's end, a parameter that exists), and its result compared with cash + farm sale value as now.
- `_choose_eco_action` (`player.py:653-670`): `surplus = cash - max(0, reserve - farm sale value)`; a farm step
  and a send are ranked by payback on (cost - what the purchase adds to sale value while the reserve is not
  covered); the two-payout hold stays.

Expected effect: income round 10 about 380-400 (unchanged path to round 9); round 15 about 600-720 on quiet games
(in_ruins: the 6,200 of rounds 10-13 as sends is +250 before compounding, on 433); deaths: P1-P3 at round 13 are
then met without the 0/3 Apprentices and depend on `defend` buying a set from cash and farm sales, which it does
not do today (section 3 point 4, section 4): expect more round-13 deaths, not fewer, until Phase 3.
Falsifiers in the first run (one map, `push|P6|in_ruins|0` and `push|P2|game|0`): income is not above 550 at
round 15 on in_ruins; or lives at round 12 are below 110 (the natural leak compounds again); or the share of calls
"held for a farm step" stays above 40% in rounds 8-14 (then the farm hold, not `LATE_SET`, is the binding block).

## 6. Can Phase 2 alone meet the criteria

- Income at least 360 at round 10: met by v2 (379). Phase 2 alone.
- Income at least 650 at round 15: no. The binding block in rounds 10-13 is `LATE_SET`'s keep, which the plan
  leaves to Phase 3; without removing it the farm hold alone caps round 15 at about 430-480. It depends on Phase 3.
  It is also measured without bananas and against three recorded seats, two of them with economy powers the bot
  does not have.
- Push deaths at most 12: no. The P2 deaths come from money moved out of sellable farms into sends plus `defend`'s
  one-purchase-per-think answers and unstable regrow forks; the P5-P7 deaths (9 of 14) are `defend` not buying a
  set of purchases with 16,900 at hand. Both are the defence engine: Phase 3. Every dollar Phase 2 moves to sends
  before Phase 3 makes the round-13 pushes harder to hold.
- Main groups 0 losses: not read here (no main-group game was traced).

The 650 and the 12 pull against each other under today's defence engine: the first needs the pre-bought defence
gone, the second today rests on it.

## Not verified, open

- No baseline trace (the script reads v2's method names); the baseline's push behaviour is from its JSON rows.
- `push|P1|cards|0` not run; one quiet game read, not two.
- The winners' figures are from the reference document, not recomputed.
- Whether any purchase set within 16,936 holds three BFB groups on in_ruins was not forked.
- The traces' outputs are in the session's temporary files, not in the repository; rerun with
  `tools/_trace_p2.py P6 in_ruins 22 23` and `tools/_trace_p2.py P2 game 12 14` (about 150 s and 65 s).
- `wt/p2_eco_v2/tools/_trace_p2.py` is untracked and to be removed or kept by the coordinator.
