# Phase 2 main-group losses: trace inspection (goldenPlan Task 2.3)

2026-11-27. Code: `wt/p2_eco_v2` at `e1e46dca`. Each losing game was played once to its end on that code with an
untracked script, `wt/p2_eco_v2/tools/_trace_main.py SEAT FROM TO` (the seat spec from `net_lib.ppo.pools()[1]`,
played through `net._botlive_game` exactly as `net.py test` group d does; it wraps `PlanPlayer._act / _think /
_economy / _choose_eco_action / _late` and `arena._Seat.act`). Both traces end as the stored test does (death in
round 14, lives [0, 65]; death in round 18, lives [0, 108]). The first DUEKFFT run stopped at round 16 on a fault of
the script (a call with only a sale), fixed and run again: that game was played twice.

"Verified" = read in these traces. Baseline rows: `wt/t7/game_data/test/t7_bot.json` (the only main-group result
with these seats found beside `game_data/test/t3_bot.json` and `t1b_bot2.json`, not read); no baseline trace was
run, so everything about why the baseline won is from its JSON rows only.

## 1. The two games

### DVVHYXB/0: dead in round 14 to a round-13 regrow Rainbow rush — verified

- His send: 11 x RainbowGroup1 regrow (ticks 15,338-15,559) and 1 x ZebraGroup1 regrow (15,665), 11,286 at our
  prices, in round 13. Paid from cash 4,973 plus the sale of four of his towers (ticks 15,161, 15,190, 15,454,
  15,531: he stands at round 14 with Apprentices 0/0 and 0/1 only). He used Sell Freeze at tick 15,237.
- Ours when the first Rainbow was sent (15,338): cash 218-338, income 397, lives 108, farms 2/0 and 1/0 (sale
  about 3,600), Apprentices 0/3 and 1/3, Chipper 1/0. Reserve 0 at the round start, then 600 / 200 / 1,200 / 200 / 0
  from think to think.
- The 630 ticks before it: new farm 1,100 (tick 14,760), that farm to 1/0 400 (15,234, after two of his sales),
  Pink sends 90 (14,394) and 90 (15,354); then 180 more in Pink sends at 15,444 with seven Rainbow groups already
  sent, because that think's fork said "holds, 3 lost". 1,860 into economy; the late set had taken 2,600 at
  tick 14,040 (the second 0/3).
- `defend`: 15,384 base fork loses 181, Tower Boost taken (its fork: 0 lost). 15,444 "holds" (3 lost). 15,504 base
  loses 222, new Chipper 600 taken (fork: 0 lost). 15,564 base loses 176 with cash 116: every purchase row is
  "refused by the engine in the fork" (no cash), the waiting row loses 114; nothing taken. Same at 15,684 and
  15,804 (261 lost). No farm is sold in these 460 ticks. From 15,864, one purchase a think: Apprentice 1/3 200,
  Chipper 1/1 300, Red Hot Spikes, farm sold + Apprentice 2/3 1,200 (16,026), farm sold + new Apprentice 500,
  Chipper 1/2 450; the base fork still loses 142-148 of 108 lives at every think. Dead in round 14 with cash 1,714.
- Baseline (JSON): he is dead in round 13, our lives 116. Round 12: cash 130, tower value 11,360, farms 2/0 2/0
  0/0, Apprentices 1/3 1/1 1/1, Chipper 1/1; income 259. v2 at round 12: cash 19, value 9,400, one farm 2/0,
  Apprentices 0/3 1/3, Chipper 1/0; income 394. The baseline had 2,070 more to sell and killed him in the round he
  sold his defence; how (which think, which stream) is not known.

### DUEKFFT/1: dead in round 18 after its own failed kill in round 16 — verified

- No rush killed it. To round 16 it loses 25 lives in all (150 -> 125) and every think of round 16 says "holds,
  0 lost". Round 16 start: cash 651, income 425, farms 2/0 2/0 1/0, Apprentices 0/3 x2 and 1/1 x2, Chipper 0/0.
  He: lives 123, income 918, Apprentice 0/2 and Super Monkey 2/1, cash 29.
- Tick 17,754: the kill check returns "GUARANTEED KILL": 16 x RainbowGroup1 regrow, 15,840, with 7 sales. Ticks
  17,754-18,114: all three farms and five Apprentices (both 0/3) are sold, the 16 groups are sent. Our board at
  18,120: Chipper 0/0 and Apprentice 1/1.
- He places a second Super Monkey (tick 18,028) and uses Pop Boost (18,091). His lives go 123 -> 108. No kill.
- Tick 18,120: the base fork loses 223 of our 125 lives to what is on our side (the round's own bloons and his Pink
  sends); "the kill is called off". Answers after it, one a think: Chipper 0/1, plan Apprentice, new Chipper,
  Apprentice upgrades; cash 316 by 18,240. Round 18 start: cash 197, lives 115, Chippers 0/0 0/0 0/1, Apprentice
  1/2, no farm. Dead in round 18.
- Baseline (JSON): he is dead in round 13, our lives 150, game 16 s. Round 12: cash 2,465, value 9,560 (12,025
  together), income 260. v2 round 12: cash 475, value 9,600 (10,075), income 389; v2 put 3,445 into sends in
  rounds 3-9 and 2,600 into the second 0/3 in round 13. At round 13 he stands with Apprentices 0/0 and 4/0 only
  (he is selling for the Super Monkey he has at round 14). The baseline's kill fell in that window; v2's round-13
  kill rows were not printed (detail was rounds 16-18), so "v2 was short of the kill by the money in sends" is
  unverified.

## 2. Cause in the v2 economy code, and whether it is the P2 mechanism

- DVVHYXB/0: yes, the P2 mechanism (`P2_TWO_STRIKE_ANALYSIS.md` section 3), on the same rush shape (regrow
  Rainbows, round 13). (a) Less at hand: cash 248 and 3,600 of farm sale value at the rush, 2,070 less to sell
  than the baseline at round 12, with about 2,600 of the game's money in sends. (b) The economy bought to the last
  tick: `_choose_eco_action` (`player.py:653`) had reserve 0-1,200 and spent 1,860 in the 630 ticks before the
  rush and 180 during it. (c) The reserve does not see this rush: `react.reserve` (`react.py:956`, `:959`) prices
  `_counter`'s stream from his cash and his farms sold; he paid 11,286 from 4,973 cash and the sale of his defence
  towers. (d) Its value is the price of one purchase (`react.py:974-981`), 200-1,200 here; one purchase does not
  hold 11 regrow Rainbow groups. (e) `defend`: one purchase a think, forks that disagree 60 ticks apart (0 lost,
  then 222), and 460 ticks with 3,600 of farms unsold while every purchase row was refused for cash. (e) is Phase 3.
- DUEKFFT/1: no. It is the kill code: a kill judged guaranteed sold every farm and both 0/3 Apprentices, did not
  kill (he bought a Super Monkey and used Pop Boost after the sends began), and the next round's bloons met a
  Chipper 0/0 and an Apprentice 1/1. The economy code's only part is indirect and unverified: the baseline killed
  the same seat three rounds earlier with 1,950 more at hand.
- One mechanism does not explain both. What the two share with each other and with the baseline: in both games the
  baseline's win was a round-13 kill, and v2 did not make it.

## 3. Smallest general change inside Phase 2's scope

None exists inside the scope (the economy chooser, `defense_reserve`, the life budget in `licensed`) that holds
both games and the P2 pushes. Reasons:

1. DUEKFFT/1 dies of sales made by the kill (`PlanPlayer._kill` / `_send`, `react.kill`). No reserve, chooser or
   life budget is read there.
2. The P2 pushes: the test gives him the push's cash at the push round's start (`net.py:1056-1066`). No reserve
   computed before that tick can price it.
3. DVVHYXB/0: the reserve could be made to see the rush (in `react.reserve`, his whole board sold in `_counter`'s
   budget, not only his farms: the `his=` argument and the cash `_counter` reads). It would then still return one
   purchase's price, and the trace shows 2,650 plus two farm sales spent one purchase a think without holding.
   Holding back the 1,860 gives cash about 2,100 at tick 15,384 instead of 248; whether that holds was not forked.
   Not proposed as a fix: unverified, and it does nothing for 1 and 2.

Outside the scope, named for the coordinator (not started here): the kill must not sell towers its own next-round
fork needs (DUEKFFT/1); `defend` buying a set from cash plus farm sales in one think, and selling a farm when every
purchase row is refused for cash (DVVHYXB/0 and P2).

## 4. Expected income cost

Of the change in point 3.3, were it made (arithmetic, unverified; a dollar kept from sends at payout k costs
1.04^(n-k) / 25 income at payout n, round 10 = payout 32, round 15 = payout 45): the reserve holds one purchase's
price, 200-1,200 in these traces, from about round 9. If all of it would have gone to sends: at most about -55 at
round 10 and -95 at round 15. In both traces the cash it would have held went mostly to farm steps (1,500 of
1,860), which the income criterion does not count: there the cost is about -15 at round 15 and 0 at round 10.

## Open, unverified

- No baseline trace; the baseline's round-13 kills are known only as results.
- v2's kill rows in round 13 of DUEKFFT/1 not read.
- Whether Sell Freeze (tick 15,237) is why no farm was sold at ticks 15,564-15,804 in DVVHYXB/0; the rows show only
  "refused by the engine in the fork". Possible defect in `defend`'s sale answers. No one is fixing it.
- The kill's "guaranteed" verdict against a recorded seat that then placed a Super Monkey with 1,963 cash at the
  round start: whether the kill fork prices his answers from his income to the stream's end was not read. No one
  is fixing it.
- The script's count of his sends is of the actions his record issues, priced at our clock (204 and 402 Pink
  groups in rounds 15 and 17 of DUEKFFT/1 are more than his income pays); the Rainbow rush's 12 sends match his
  cash and sales.
- `wt/p2_eco_v2/tools/_trace_main.py` is untracked, to be kept or removed by the coordinator. Rerun:
  `tools/_trace_main.py DVVHYXB/0 12 14` (100 s), `tools/_trace_main.py DUEKFFT/1 16 18` (90 s).
