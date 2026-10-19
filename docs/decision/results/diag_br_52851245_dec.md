# diag-br game 23: the_rift bot side 1 seed 52851245

Bot `search` vs `br`; jitter bot [7, 5, 9] opp [7, 3, 6] (period, phase, delay). Result: winner 0 (lives) at round 20 tick 22653, lives [150, 0], state hash 17143715674671555710.

**Killing attempt:** br order t20996 r19 `1xZebraSpaced1+1xMOABSpaced1|allout|boost:first` (ZebraSpaced+MOABSpaced +boost) $1625.0; br's kill finder called it lethal from t20961 (0.6 s before the order). First leak after it: None.

Bot vulnerability reports in the 60 s before the killing order (exhausted = the plan loop ran out of budget; plans after the cut are unjudged and the report still reads safe):

| tick | evaluated / plans | exhausted | safe | killing key | its verdict | same shape judged | same shape unjudged |
|---|---|---|---|---|---|---|---|
| 17778 | 3 / 12 | True | False | absent | None | {} | [] |
| 18023 | 3 / 12 | True | False | absent | None | {} | [] |
| 18268 | 3 / 12 | True | False | absent | None | {} | [] |
| 18513 | 9 / 12 | True | True | absent | None | {} | [] |
| 18758 | 9 / 12 | True | True | absent | None | {} | [] |
| 19003 | 4 / 12 | True | False | absent | None | {"14xZebraSpaced1+1xMOABSpaced1/allout/boost:first": "dead (nothing holds it (all monotone reactions together and every rescue set failed))"} | [] |
| 19248 | 12 / 12 | False | False | absent | None | {} | [] |
| 19493 | 9 / 12 | True | False | absent | None | {} | [] |
| 19738 | 9 / 12 | True | False | absent | None | {} | [] |
| 19983 | 10 / 12 | True | False | absent | None | {} | [] |
| 20228 | 9 / 12 | True | False | absent | None | {} | [] |
| 20473 | 9 / 12 | True | False | absent | None | {} | [] |
| 20718 | 2 / 12 | True | False | absent | None | {} | [] |
| 20963 | 2 / 12 | True | False | absent | None | {} | ["16xZebraSpaced1+1xMOABSpaced1/allout/boost:first", "8xZebraSpaced1+2xMOABSpaced1/allout/boost:first"] |

br first lethal verdict: (19057, 18, 'lethal 2xZebraSpaced1+1xMOABSpaced1|allout|boost:first $1750'). Bot lethal kill thinks: [(19031, 18, 'lethal 1xZebraSpaced1+1xMOABSpaced1|allout|boost:first $1625'), (22279, 20, 'lethal 1xBFBSpaced1|allout|boost:first $2500')]; bot kill orders: ['t19066 r18 kill 1xZebraSpaced1+1xMOABSpaced1|allout|boost:first $1625', 't22314 r20 kill 1xBFBSpaced1|allout|boost:first $2500'].

## Economy by round (bot)

| round | tick | income | cash | board | lives | opp income | opp cash | spend eco / attack / towers |
|---|---|---|---|---|---|---|---|---|
| 0 | 5 | 250 | 650 | 0 | 150 | 250 | 650 | 0 / 0 / 600 |
| 1 | 362 | 250 | 300 | 480 | 150 | 250 | 300 | 0 / 0 / 750 |
| 2 | 1580 | 250 | 300 | 1080 | 150 | 250 | 300 | 525 / 0 / 200 |
| 3 | 2574 | 271 | 363 | 1240 | 150 | 271 | 363 | 500 / 0 / 250 |
| 4 | 3666 | 291 | 461 | 1440 | 150 | 291 | 461 | 840 / 0 / 750 |
| 5 | 5178 | 325 | 74 | 2040 | 150 | 325 | 72 | 823 / 0 / 200 |
| 6 | 6270 | 357 | 97 | 2200 | 150 | 358 | 54 | 385 / 0 / 750 |
| 7 | 7397 | 374 | 0 | 2800 | 150 | 373 | 21 | 1351 / 0 / 200 |
| 8 | 8958 | 428 | 10 | 2960 | 150 | 428 | 11 | 1360 / 0 / 400 |
| 9 | 10316 | 482 | 17 | 3280 | 150 | 482 | 17 | 492 / 0 / 500 |
| 10 | 11100 | 502 | 9 | 3680 | 150 | 502 | 9 | 787 / 0 / 750 |
| 11 | 12024 | 533 | 8 | 4280 | 150 | 532 | 10 | 565 / 0 / 500 |
| 12 | 12815 | 556 | 11 | 4680 | 150 | 555 | 9 | 0 / 0 / 950 |
| 13 | 13361 | 556 | 173 | 5440 | 150 | 555 | 1119 | 0 / 0 / 500 |
| 14 | 14320 | 556 | 785 | 5840 | 150 | 562 | 3 | 792 / 0 / 2050 |
| 15 | 15846 | 568 | 741 | 7480 | 150 | 626 | 636 | 360 / 0 / 700 |
| 16 | 16777 | 582 | 838 | 8040 | 150 | 632 | 91 | 180 / 0 / 1200 |
| 17 | 17659 | 590 | 1220 | 9000 | 150 | 632 | 1987 | 0 / 0 / 1150 |
| 18 | 18919 | 590 | 1839 | 9920 | 150 | 632 | 3884 | 125 / 3000 / 0 |
| 19 | 20249 | 547 | 996 | 9920 | 150 | 649 | 827 | 0 / 0 / 400 |
| 20 | 22265 | 547 | 3329 | 10240 | 150 | 630 | 2392 | 0 / 0 / 0 |

## br's kill sends replayed in forks (from the bot's last decision before the order)

- order t19092 `2xZebraSpaced1+1xMOABSpaced1|allout|boost:first` from decision t19087 (armed none, tolerance 5): match lost 0 by t22401; true-state fork {"armed_now": {"lost": 0, "verdict": "held", "leak_tick": null, "death_tick": null, "bought": 3, "rejected": [], "reactions": []}, "no_reaction": {"lost": 0, "verdict": "held", "death_tick": null, "bought": 3}, "no_rush": {"lost": 0, "verdict": "held"}}; belief fork {"armed_now": {"lost": 0, "verdict": "held", "leak_tick": null, "death_tick": null, "bought": 3, "rejected": [], "reactions": []}, "no_reaction": {"lost": 0, "verdict": "held", "death_tick": null, "bought": 3}, "no_rush": {"lost": 0, "verdict": "held"}}
- order t20996 `1xZebraSpaced1+1xMOABSpaced1|allout|boost:first` from decision t20991 (armed Boost+RedHotSpikes+target:First, tolerance 5): match lost 0 by t23409; true-state fork {"armed_now": {"lost": 109, "verdict": "held", "leak_tick": 22759, "death_tick": null, "bought": 2, "rejected": [], "reactions": ["ActivatePower(power='TowerPower_Boost', x=None, y=None, targ", "ActivatePower(power='TrackPower_RedHotSpikes', x=36.71488516", "SetTargeting(tower_id=2, mode='First')", "SetTargeting(tower_id=32, mode='First')", "SetTargeting(tower_id=1248, mode='First')", "SetTargeting(tower_id=3231, mode='First')"]}, "no_reaction": {"lost": 150, "verdict": "dead", "death_tick": 22652, "bought": 2}, "no_rush": {"lost": 0, "verdict": "held"}}; belief fork {"armed_now": {"lost": 109, "verdict": "held", "leak_tick": 22759, "death_tick": null, "bought": 2, "rejected": [], "reactions": ["ActivatePower(power='TowerPower_Boost', x=None, y=None, targ", "ActivatePower(power='TrackPower_RedHotSpikes', x=36.71488516", "SetTargeting(tower_id=2, mode='First')", "SetTargeting(tower_id=32, mode='First')", "SetTargeting(tower_id=1248, mode='First')", "SetTargeting(tower_id=3231, mode='First')"]}, "no_reaction": {"lost": 150, "verdict": "dead", "death_tick": 22652, "bought": 2}, "no_rush": {"lost": 0, "verdict": "held"}}

## Kill orders decomposed (true state at the order; defender lives lost by the horizon)

| order tick | attacker | plan | lives | kill sends only | + defender powers | + every defender action | full match |
|---|---|---|---|---|---|---|---|
| 19066 | bot | 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first | 150 | 150 DEAD | 150 DEAD | 0 | 0 |
| 19092 | br | 2xZebraSpaced1+1xMOABSpaced1/allout/boost:first | 150 | 0 | 0 | 0 | 0 |
| 20996 | br | 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first | 150 | 150 DEAD | 150 DEAD | 150 DEAD | 150 DEAD |
| 22314 | bot | 1xBFBSpaced1/allout/boost:first | 150 | 0 | 0 | 0 | 0 |

## Rush events (bot)

- event t21733 (first spawn t21732, r19, $1500.0, rbe 616, rush, armed none): reaction tNone None; counter tNone; re-checks [{'tick': 21733, 'field': 'dead', 'field_lost': 150, 'safe': False, 'armed': 'none', 'fix': None, 'applied': 21747, 'mode': 'hold', 'lives_left': 0}]

## Timeline from round 15

| tick | r | who | kind | lives | cash | opp true $ | planned $ | lenient | belief cash | what |
|---|---|---|---|---|---|---|---|---|---|---|
| 15846 | 15 | bot | sample | 150 | 741 | 636 | 1516 | 1516 | [0, 1516] |  |
| 15963 | 15 | br | br-kill-think |  |  |  |  |  |  | [br $636] none (21 forks, 2 pruned, 0 unresolved, exhausted) |
| 16063 | 15 | bot | think-threat | 150 | 161 | 636 | 1516 | 1516 | [0, 1516] | armed none; safe [plans 11 max $2171.0 tol 5 armed none boosted 10 spacings ['allout']] [judged 12/12] ORACLE(true $636): safe  |
| 16308 | 15 | bot | think-threat | 150 | 256 | 2 | 929 | 929 | [0, 929] | armed none; safe [plans 12 max $1625.0 tol 5 armed none boosted 11 spacings ['allout']] [judged 12/12] ORACLE(true $2): safe  |
| 16553 | 15 | bot | sample | 150 | 256 | 2 | 929 | 929 | [0, 929] |  |
| 16665 | 15 | bot | think-kill | 150 | 838 | 91 | 1065 | 1065 | [0, 1065] | none (20 forks, 1 pruned, 0 unresolved, exhausted) |
| 16798 | 16 | bot | think-threat | 150 | 838 | 91 | 1065 | 1065 | [0, 1065] | armed none; safe [plans 12 max $1750.0 tol 5 armed none boosted 11 spacings ['allout']] [judged 12/12] ORACLE(true $91): safe  |
| 16847 | 16 | bot | think-kill | 150 | 838 | 91 | 1065 | 1065 | [0, 1065] | none (16 forks, 2 pruned, 0 unresolved, exhausted) |
| 17043 | 16 | bot | think-threat | 150 | 41 | 723 | 1742 | 1742 | [0, 1742] | armed none; safe [plans 12 max $2430.0 tol 5 armed none boosted 11 spacings ['allout']] [judged 12/12] ORACLE(true $723): safe  |
| 17055 | 16 | br | br-kill-think |  |  |  |  |  |  | [br $723] none (20 forks, 2 pruned, 0 unresolved, exhausted) |
| 17288 | 16 | bot | think-threat | 150 | 630 | 1355 | 2436 | 2436 | [0, 2436] | armed none; safe [plans 11 max $3150.0 tol 5 armed none boosted 10 spacings ['allout']] [judged 12/12] ORACLE(true $1355): safe  |
| 17393 | 16 | bot | think-kill | 150 | 630 | 1355 | 1569 | 1569 | [0, 2378] | none (21 forks, 2 pruned, 0 unresolved, exhausted) |
| 17419 | 16 | br | br-kill-think |  |  |  |  |  |  | [br $1355] none (16 forks, 2 pruned, 0 unresolved, exhausted) |
| 17638 | 16 | bot | sample | 150 | 630 | 1355 | 2436 | 2436 | [0, 2436] |  |
| 17757 | 17 | bot | think-kill | 150 | 1220 | 1987 | 3146 | 3146 | [0, 3146] | none (17 forks, 2 pruned, 0 unresolved, exhausted) |
| 17778 | 17 | bot | think-threat | 150 | 1220 | 1987 | 3146 | 3146 | [0, 3146] | armed none; break:40xLeadSpaced1/allout/boost:first:broken (1 failing) -> fix new:Bloonchi $600 held=True [plans 4 max $3875.0 tol 5 armed none boosted 3 spacings ['allout']] [judged 3/12 EXHAUSTED] ORACLE(true $1987): safe  |
| 17783 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $1987] none (13 forks, 0 pruned, 0 unresolved, exhausted) |
| 17813 | 17 | bot | order | 150 | 1220 | 1987 | 3146 | 3146 | [0, 3146] | t17813 r17 defend new:Bloonchi $600 |
| 17939 | 17 | bot | think-kill | 150 | 620 | 1987 | 3146 | 3146 | [0, 3146] | none (17 forks, 1 pruned, 0 unresolved, exhausted) |
| 17965 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $1987] none (12 forks, 0 pruned, 0 unresolved, exhausted) |
| 18023 | 17 | bot | think-threat | 150 | 1209 | 2619 | 3149 | 3149 | [0, 3857] | armed none; break:40xLeadSpaced1/allout/boost:first:broken (1 failing) -> fix up:Bloonc#12829.0->10 $250 held=True [plans 4 max $3875.0 tol 5 armed none boosted 3 spacings ['allout']] [judged 3/12 EXHAUSTED] ORACLE(true $2619): HOLE 36xLeadSpaced1/allout/boost:first broken -15 $3240 >planned |
| 18058 | 17 | bot | order | 150 | 1209 | 2619 | 3149 | 3149 | [0, 3857] | t18058 r17 defend up:Bloonc#12829.0->10 $250 |
| 18121 | 17 | bot | think-kill | 150 | 959 | 2619 | 3149 | 3149 | [0, 3857] | none (18 forks, 2 pruned, 0 unresolved, exhausted) |
| 18147 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $2619] none (12 forks, 0 pruned, 0 unresolved, exhausted) |
| 18268 | 17 | bot | think-threat | 150 | 959 | 2619 | 3149 | 3149 | [0, 3857] | armed none; break:40xLeadSpaced1/allout/boost:first:broken (1 failing) -> fix up:Bloonc#12829.1->11 $300 held=True [plans 4 max $3875.0 tol 5 armed none boosted 3 spacings ['allout']] [judged 3/12 EXHAUSTED] ORACLE(true $2619): HOLE 36xLeadSpaced1/allout/boost:first broken -25 $3240 >planned, 2xCeramicSpaced1+c+r/allout/boost:first unresolved -0 $2376 |
| 18303 | 17 | bot | order | 150 | 959 | 2619 | 3149 | 3149 | [0, 3857] | t18303 r17 defend up:Bloonc#12829.1->11 $300 |
| 18329 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $2619] none (12 forks, 0 pruned, 0 unresolved, exhausted) |
| 18485 | 17 | bot | think-kill | 150 | 1249 | 3252 | 3149 | 3149 | [0, 4567] | none (17 forks, 2 pruned, 0 unresolved, exhausted) |
| 18511 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $3252] none (12 forks, 0 pruned, 0 unresolved, exhausted) |
| 18513 | 17 | bot | think-threat | 150 | 1249 | 3252 | 3149 | 3149 | [0, 4567] | armed none; safe [plans 10 max $3875.0 tol 5 armed none boosted 9 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $3252): HOLE 3xCeramicSpaced1+c+r/allout/boost:first unresolved -0 $3564 >planned |
| 18758 | 17 | bot | think-threat | 150 | 1839 | 3884 | 3149 | 3149 | [0, 5278] | armed none; safe [plans 10 max $3875.0 tol 5 armed none boosted 9 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $3884): HOLE 18xZebraSpaced1+11xLeadGroup1/allout/boost:first broken -12 $4450 >planned, 3xCeramicSpaced1+c+r/allout/boost:first unresolved -0 $3564 >planned |
| 18793 | 17 | bot | order | 150 | 1839 | 3884 | 3149 | 3149 | [0, 5278] | t18793 r17 accept-leak 40xLeadSpaced1/allout/boost:first -10 lives within tolerance 5+6: no defence bought for it |
| 18849 | 17 | bot | think-kill | 150 | 1839 | 3884 | 3149 | 3149 | [0, 5278] | none (14 forks, 2 pruned, 0 unresolved, exhausted) |
| 18875 | 17 | br | br-kill-think |  |  |  |  |  |  | [br $3884] none (11 forks, 0 pruned, 0 unresolved, exhausted) |
| 19003 | 18 | bot | think-threat | 150 | 1839 | 3884 | 2929 | 2929 | [0, 5278] | armed none; break:14xZebraSpaced1+1xMOABSpaced1/allout/boost:first:dead (1 failing) -> no fix [plans 5 max $3625.0 tol 5 armed none boosted 4 spacings ['allout']] [judged 4/12 EXHAUSTED] ORACLE(true $3884): HOLE 18xZebraSpaced1+1xMOABSpaced1/allout/boost:first dead -150 $3750 >planned, 25xLeadSpaced1+1xMOABSpaced1/allout/boost:first dead -150 $3750 >planned, 25xWhiteSpaced1+1xMOABSpaced1/allout/boost:first dead -150 $3750 >planned |
| 19031 | 18 | bot | think-kill | 150 | 1839 | 3884 | 2929 | 2929 | [0, 5278] | lethal 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1625 |
| 19057 | 18 | br | br-kill-think |  |  |  |  |  |  | [br $3884] lethal 2xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1750 |
| 19066 | 18 | bot | order | 150 | 1839 | 3884 | 2929 | 2929 | [0, 5278] | t19066 r18 kill 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1625 |
| 19092 | 18 | br | br-order |  |  |  |  |  |  | [br $426] t19092 r18 kill 2xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1750 |
| 19213 | 18 | bot | think-kill | 150 | 808 | 176 | 756 | 756 | [0, 1777] | none (17 forks, 0 pruned, 0 unresolved, exhausted) |
| 19248 | 18 | bot | think-threat | 150 | 808 | 176 | 756 | 756 | [0, 1777] | armed none; break:1xMOABSpaced1/allout:dead (1 failing) -> no fix [plans 12 max $1512.0 tol 5 armed none boosted 1 spacings ['allout']] [judged 12/12] ORACLE(true $176): safe  |
| 19395 | 18 | bot | think-kill | 150 | 808 | 176 | 776 | 776 | [0, 1687] | none (15 forks, 1 pruned, 0 unresolved, exhausted) |
| 19493 | 18 | bot | think-threat | 150 | 1379 | 822 | 1533 | 1533 | [0, 2575] | armed none; break:4xZebraSpaced1+1xMOABSpaced1/allout:dead (2 failing) -> no fix [plans 9 max $2259.0 tol 5 armed none boosted 2 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $822): safe  |
| 19577 | 18 | bot | think-kill | 150 | 1379 | 822 | 781 | 781 | [0, 2515] | none (15 forks, 1 pruned, 0 unresolved, exhausted) |
| 19738 | 18 | bot | think-threat | 150 | 1379 | 822 | 1545 | 1545 | [0, 2575] | armed none; break:4xZebraSpaced1+1xMOABSpaced1/allout:dead (2 failing) -> no fix [plans 9 max $2338.0 tol 5 armed none boosted 2 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $822): safe  |
| 19806 | 18 | br | br-order |  |  |  |  |  |  | [br $1468] t19806 r18 rush-event rush MOABSpaced1 $1500 (first spawn t19805) |
| 19941 | 18 | bot | think-kill | 150 | 449 | 1468 | 2328 | 2328 | [0, 3352] | none (22 forks, 0 pruned, 0 unresolved, exhausted) |
| 19983 | 18 | bot | think-threat | 150 | 449 | 1468 | 2328 | 2328 | [0, 3352] | armed none; break:12xZebraSpaced1+1xMOABSpaced1/allout:dead (2 failing) -> no fix [plans 10 max $3125.0 tol 5 armed none boosted 4 spacings ['allout']] [judged 10/12 EXHAUSTED] ORACLE(true $1468): HOLE 5xLeadSpaced1+1xMOABSpaced1/allout dead -150 $1950, 5xWhiteSpaced1+1xMOABSpaced1/allout dead -150 $1950, 4xZebraSpaced1+1xMOABSpaced1/allout dead -150 $2000 |
| 20123 | 18 | bot | think-kill | 150 | 449 | 178 | 780 | 780 | [0, 2062] | none (17 forks, 1 pruned, 0 unresolved, exhausted) |
| 20184 | 18 | br | br-kill-think |  |  |  |  |  |  | [br $827] none (20 forks, 1 pruned, 0 unresolved, exhausted) |
| 20228 | 18 | bot | think-threat | 150 | 996 | 827 | 1560 | 1560 | [0, 2845] | armed none; break:4xZebraSpaced1+1xMOABSpaced1/allout:dead (2 failing) -> no fix [plans 9 max $2376.0 tol 5 armed none boosted 3 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $827): safe  |
| 20305 | 19 | bot | think-kill | 150 | 996 | 827 | 1560 | 1560 | [0, 2845] | none (18 forks, 1 pruned, 0 unresolved, exhausted) |
| 20366 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $827] none (20 forks, 2 pruned, 0 unresolved, exhausted) |
| 20415 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $827] none (15 forks, 2 pruned, 0 unresolved, exhausted) |
| 20415 | 19 | br | br-order |  |  |  |  |  |  | [br $827] t20415 r19 rush-event rush MOABSpaced1 $1500 (first spawn t20410) |
| 20473 | 19 | bot | think-threat | 150 | 996 | 827 | 1567 | 1567 | [0, 2845] | armed none; break:4xZebraSpaced1+1xMOABSpaced1/allout:dead (2 failing) -> no fix [plans 9 max $2376.0 tol 5 armed none boosted 4 spacings ['allout']] [judged 9/12 EXHAUSTED] ORACLE(true $827): safe  |
| 20597 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $1476] none (15 forks, 2 pruned, 0 unresolved, exhausted) |
| 20669 | 19 | bot | think-kill | 150 | 1543 | 1476 | 2376 | 2376 | [0, 3635] | none (15 forks, 2 pruned, 0 unresolved, exhausted) |
| 20718 | 19 | bot | think-threat | 150 | 1543 | 1476 | 2376 | 2376 | [0, 3635] | armed Boost+RedHotSpikes+target:First; break:12xZebraSpaced1+1xMOABSpaced1/allout/boost:mid:dead (1 failing) -> no fix [plans 3 max $3125.0 tol 5 armed Boost+RedHotSpikes+target:First boosted 2 spacings ['allout']] [judged 2/12 EXHAUSTED] ORACLE(true $1476): HOLE 5xLeadSpaced1+1xMOABSpaced1/allout dead -150 $1950, 5xWhiteSpaced1+1xMOABSpaced1/allout dead -150 $1950, 4xZebraSpaced1+1xMOABSpaced1/allout dead -150 $2000 |
| 20961 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $2126] lethal 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1625 |
| 20963 | 19 | bot | think-threat | 150 | 2089 | 2126 | 3208 | 3208 | [0, 4446] | armed buy:up:Monkey#32.0->22; break:24xZebraSpaced1+2xLeadSpaced1+c+r/allout/boost:first:broken (1 failing) -> fix up:Bloonc#12829.0->21 $400 held=True [plans 3 max $4000.0 tol 5 armed buy:up:Monkey#32.0->22 boosted 2 spacings ['allout']] [judged 2/12 EXHAUSTED] ORACLE(true $2126): HOLE 5xZebraSpaced1+1xMOABSpaced1/allout/boost:first dead -150 $2125, 7xLeadSpaced1+1xMOABSpaced1/allout/boost:first dead -150 $2130, 30xLeadSpaced1/allout/boost:first broken -14 $2700 |
| 20996 | 19 | br | br-order |  |  |  |  |  |  | [br $2126] t20996 r19 kill 1xZebraSpaced1+1xMOABSpaced1/allout/boost:first $1625 |
| 20998 | 19 | bot | order | 150 | 2089 | 2126 | 3208 | 3208 | [0, 4446] | t20998 r19 defend up:Bloonc#12829.0->21 $400 |
| 21033 | 19 | bot | think-kill | 150 | 1689 | 501 | 3208 | 3208 | [0, 4446] | none (15 forks, 3 pruned, 0 unresolved, exhausted) |
| 21143 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $501] already dying |
| 21208 | 19 | bot | think-threat | 150 | 1689 | 501 | 819 | 819 | [0, 4356] | armed none; break:1xMOABSpaced1/allout:dead (1 failing) -> no fix [plans 11 max $1680.0 tol 5 armed none boosted 1 spacings ['allout']] [judged 11/12 EXHAUSTED] ORACLE(true $501): safe  |
| 21215 | 19 | bot | think-kill | 150 | 1689 | 501 | 819 | 819 | [0, 4356] | none (14 forks, 0 pruned, 0 unresolved, exhausted) |
| 21325 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $1131] already dying |
| 21397 | 19 | bot | think-kill | 150 | 2236 | 1131 | 846 | 846 | [0, 4876] | none (14 forks, 0 pruned, 0 unresolved, exhausted) |
| 21453 | 19 | bot | think-threat | 150 | 2236 | 1131 | 857 | 857 | [0, 4786] | armed none; break:1xMOABSpaced1/allout:dead (1 failing) -> no fix [plans 12 max $1757.0 tol 5 armed none boosted 2 spacings ['allout']] [judged 12/12] ORACLE(true $1131): HOLE 1xMOABSpaced1/allout dead -150 $1500 >planned |
| 21689 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $1762] already dying |
| 21698 | 19 | bot | think-threat | 150 | 2782 | 1762 | 867 | 867 | [0, 5504] | armed none; break:1xMOABSpaced1/allout:dead (1 failing) -> no fix [plans 10 max $1782.0 tol 5 armed none boosted 2 spacings ['allout']] [judged 10/12 EXHAUSTED] ORACLE(true $1762): HOLE 4xZebraSpaced1+1xMOABSpaced1/allout dead -150 $2000 >planned, 6xLeadSpaced1+1xMOABSpaced1/allout dead -150 $2040 >planned, 19xLeadSpaced1+14xPinkSpaced1/allout/boost:mid broken -8 $2298 >planned |
| 21733 | 19 | bot | think-threat | 150 | 2782 | 1762 | 846 | 846 | [0, 3956] | armed none; break:1xfield/seen:dead (2 failing) -> no fix [rush event t21733] [plans 2 max $1750.0 tol 5 armed none boosted 0 spacings ['allout', 'seen']] [judged 2/13 EXHAUSTED] ORACLE(true $1762): HOLE 4xZebraSpaced1+1xMOABSpaced1/allout dead -150 $2000 >planned, 14xZebraSpaced1+14xPinkSpaced1/allout/boost:mid dead -150 $2338 >planned |
| 21733 | 19 | bot | think-kill | 150 | 2782 | 1762 | 846 | 846 | [0, 3956] | none (13 forks, 0 pruned, 0 unresolved, exhausted) |
| 21733 | 19 | bot | order | 150 | 2782 | 1762 | 846 | 846 | [0, 3956] | t21733 r19 rush-event rush MOABSpaced1 $1500 (first spawn t21732) |
| 21978 | 19 | bot | think-threat | 150 | 3329 | 2392 | 1679 | 1679 | [0, 4837] | armed none; break:15xZebraSpaced1+1xLeadSpaced1+c+r/allout:dead (2 failing) -> fix plan:24 $4000 held=True [plans 3 max $2505.0 tol 5 armed none boosted 1 spacings ['allout']] [judged 2/12 EXHAUSTED] ORACLE(true $2392): HOLE 16xLeadSpaced1+1xMOABSpaced1/allout/boost:mid dead -150 $2940 >planned, 18xZebraSpaced1+8xLeadSpaced1/allout/boost:mid dead -150 $2970 >planned, 33xLeadSpaced1/allout/boost:mid dead -150 $2970 >planned |
| 22013 | 19 | bot | order | 150 | 3329 | 2392 | 1679 | 1679 | [0, 4837] | t22013 r19 defend plan:24 $4000 |
| 22053 | 19 | br | br-kill-think |  |  |  |  |  |  | [br $2392] already dying |
| 22097 | 19 | bot | think-kill | 150 | 3329 | 2392 | 1679 | 1679 | [0, 4837] | none (12 forks, 0 pruned, 0 unresolved, exhausted) |
| 22223 | 19 | bot | think-threat | 150 | 3329 | 2392 | 1679 | 1679 | [0, 4837] | armed none; break:15xZebraSpaced1+1xLeadSpaced1+c+r/allout:dead (2 failing) -> fix plan:24 $4000 held=True [plans 3 max $2500.0 tol 5 armed none boosted 1 spacings ['allout']] [judged 2/12 EXHAUSTED] ORACLE(true $2392): HOLE 16xLeadSpaced1+1xMOABSpaced1/allout/boost:mid dead -150 $2940 >planned, 16xWhiteSpaced1+1xMOABSpaced1/allout/boost:mid dead -150 $2940 >planned, 18xZebraSpaced1+8xLeadSpaced1/allout/boost:mid dead -150 $2970 >planned |
| 22279 | 20 | bot | think-kill | 150 | 3329 | 2392 | 1329 | 1329 | [0, 4837] | lethal 1xBFBSpaced1/allout/boost:first $2500 |
| 22314 | 20 | bot | order | 150 | 3329 | 2392 | 1329 | 1329 | [0, 4837] | t22314 r20 kill 1xBFBSpaced1/allout/boost:first $2500 |
| 22417 | 20 | br | br-kill-think |  |  |  |  |  |  | [br $332] already dying |
| 22468 | 20 | bot | think-threat | 150 | 3876 | 332 | 1341 | 1341 | [0, 3032] | armed none; break:40xPinkSpaced1/allout/boost:mid:dead (2 failing) -> no fix [plans 3 max $2250.0 tol 5 armed none boosted 2 spacings ['allout']] [judged 2/12 EXHAUSTED] ORACLE(true $332): HOLE 2xLeadSpaced1+c+r/allout dead -150 $713, 5xZebraSpaced1+2xLeadSpaced1/allout dead -150 $805, 7xZebraSpaced1/allout dead -150 $875 |
