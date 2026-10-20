# Verdict flip rate across seeds and start offsets (2026-10-19, commit b97c442)

Tool: `tools/bench_flips.py`; seeds 8 (perturbed states, plus the reference), offsets [0, 6, 18, 36], 8 workers, total wall 40.0 s. Seed knob: `advance_rng` (each tower's `rng_state` advanced N MINSTD steps for seed N; streams unchanged); DESIGN.md "Verdict flip rate across seeds and start offsets".

| side | board | plans | ref verdicts | flip seeds | flip offsets | flip both | lives margin m (seeds / offsets / both) | kept at m (both) | kill lives needed (both) | ref mismatch | wall s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| hold | base | 12 | held:12 | 5 (42%) | 8 (67%) | 10 (83%) | 16 / 13 / 16 | 0/12 | - | 0 | 1.3 |
| hold | rhs | 12 | broken:1 held:11 | 5 (42%) | 8 (67%) | 10 (83%) | 13 / 13 / 13 | 0/11 | - | 0 | 1.3 |
| hold | farms | 12 | broken:4 held:8 | 11 (92%) | 5 (42%) | 11 (92%) | 11 / 8 / 11 | 0/8 | - | 0 | 1.7 |
| kill | park_r8 | 16 | held:15 fragile:1 | 4 (25%) | 1 (6%) | 4 (25%) | 50 / 0 / 50 | 12/15 | 0 (0 kills) | 0 | 1.9 |
| kill | park_r13 | 16 | fragile:12 unresolved:3 held:1 | 5 (31%) | 4 (25%) | 5 (31%) | 53 / 53 / 53 | 0/4 | 0 (0 kills) | 0 | 14.7 |
| kill | park_r22 | 16 | kill:4 held:12 | 4 (25%) | 2 (12%) | 4 (25%) | 0 / 0 / 0 | 12/12 | 79 (4 kills) | 0 | 6.2 |

Lives margin m: hold side, a hold counts only if the reference fork lost at most tolerance - m lives; kill side, a non-kill counts only if the reference fork left the defender at least m lives; m is the smallest value with no flip among the plans kept. Kill lives needed: the most lives a non-kill sample left the defender on a plan whose reference verdict is kill.

## Non-unanimous plans (axis both)

| side | board | plan | ref (verdict, lives, leak) | seeds | offsets | both | lives min/med/max (both) | leak rel min/max (both) |
|---|---|---|---|---|---|---|---|---|
| hold | base | `16xPinkGroup1|allout|boost:first` | held, 4, 618 | held:9 | held:4 | held:30 broken:6 | 0/9.0/20 | 489/746 |
| hold | base | `9xWhiteSpaced1+r|allout` | held, 16, 1561 | held:8 broken:1 | held:3 broken:1 | held:30 broken:6 | 0/4.5/21 | 1414/1892 |
| hold | base | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:32 broken:4 | 3/7.0/22 | 611/2653 |
| hold | base | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | base | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:26 broken:10 | 3/10.0/23 | 611/2653 |
| hold | base | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:28 broken:8 | 3/7.5/22 | 611/2653 |
| hold | base | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | base | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | base | `25xBlackSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:31 broken:5 | 3/8.5/20 | 611/2653 |
| hold | base | `9xWhiteSpaced1+r|allout|boost:first` | held, 0, None | held:7 broken:2 | held:4 | held:33 broken:3 | 0/4.0/28 | 1328/1763 |
| hold | rhs | `9xWhiteSpaced1+r|allout|boost:first` | broken, 23, 1383 | held:1 broken:8 | broken:4 | held:1 broken:35 | 16/21.0/27 | 639/1598 |
| hold | rhs | `16xPinkGroup1|allout|boost:first` | held, 4, 618 | held:9 | held:4 | held:30 broken:6 | 0/9.0/20 | 489/746 |
| hold | rhs | `9xWhiteSpaced1+r|allout` | held, 14, 1633 | held:2 broken:7 | held:2 broken:2 | held:4 broken:32 | 5/19.5/23 | 1056/1633 |
| hold | rhs | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:32 broken:4 | 3/7.0/22 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | rhs | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:26 broken:10 | 3/10.0/23 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:28 broken:8 | 3/7.5/22 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | rhs | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:33 broken:3 | 3/7.0/20 | 611/2653 |
| hold | rhs | `25xBlackSpaced1|allout|boost:first` | held, 3, 2653 | held:9 | held:3 broken:1 | held:31 broken:5 | 3/8.5/20 | 611/2653 |
| hold | farms | `16xPinkGroup1|allout|boost:first` | broken, 17, 401 | held:5 broken:4 | held:2 broken:2 | held:21 broken:15 | 1/13.0/18 | 349/768 |
| hold | farms | `25xBlackSpaced1|allout|boost:first` | broken, 21, 781 | held:1 broken:8 | held:2 broken:2 | held:11 broken:25 | 3/19.0/22 | 626/3572 |
| hold | farms | `9xWhiteSpaced1+r|allout|boost:first` | broken, 23, 876 | held:1 broken:8 | broken:4 | held:5 broken:31 | 8/19.5/27 | 596/1733 |
| hold | farms | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 10, 781 | held:8 broken:1 | held:3 broken:1 | held:26 broken:10 | 2/13.5/21 | 626/3806 |
| hold | farms | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 10, 781 | held:7 broken:2 | held:3 broken:1 | held:26 broken:10 | 3/15.0/21 | 626/3492 |
| hold | farms | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 8, 781 | held:8 broken:1 | held:4 | held:29 broken:7 | 0/14.0/22 | 626/2005 |
| hold | farms | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 8, 781 | held:7 broken:2 | held:3 broken:1 | held:24 broken:12 | 2/15.0/21 | 626/3529 |
| hold | farms | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 6, 781 | held:6 broken:3 | held:4 | held:23 broken:13 | 4/15.0/22 | 626/3181 |
| hold | farms | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 6, 781 | held:8 broken:1 | held:4 | held:31 broken:5 | 2/13.0/21 | 626/3591 |
| hold | farms | `6xBlackSpaced1+12xLeadSpaced1|allout|boost:first` | held, 5, 781 | held:8 broken:1 | held:4 | held:32 broken:4 | 0/9.0/21 | 626/3340 |
| hold | farms | `35xPinkSpaced1|allout|boost:first` | held, 12, 2483 | held:8 broken:1 | held:4 | held:35 broken:1 | 3/6.0/20 | 1653/2645 |
| kill | park_r8 | `22xBlackSpaced1|allout|boost:first` | held, 122, 2028 | fragile:1 held:8 | held:4 | fragile:7 held:28 unresolved:1 | 5/109.5/150 | 793/2238 |
| kill | park_r8 | `12xBlackSpaced1+r|allout|boost:first` | held, 127, 839 | fragile:2 held:7 | held:4 | fragile:8 held:28 | 21/102.0/144 | 839/1745 |
| kill | park_r8 | `12xBlackSpaced1+r|allout|boost:mid` | fragile, 38, 1202 | fragile:6 held:3 | fragile:1 held:3 | fragile:13 held:23 | 0/111.5/146 | 809/1316 |
| kill | park_r8 | `12xBlackSpaced1+r|allout` | held, 101, 1580 | fragile:2 held:7 | held:4 | fragile:14 held:22 | 31/97.5/144 | 968/1841 |
| kill | park_r13 | `40xPinkSpaced1|allout|boost:first` | unresolved, 150, 4456 | held:1 unresolved:8 | held:1 unresolved:3 | held:13 unresolved:23 | 78/150.0/150 | 4330/4658 |
| kill | park_r13 | `40xPinkSpaced1|allout|boost:mid` | held, 98, 4626 | held:3 unresolved:6 | held:3 unresolved:1 | held:12 unresolved:24 | 98/150.0/150 | 4303/4688 |
| kill | park_r13 | `10xZebraSpaced1+30xPinkSpaced1|allout|boost:first` | fragile, 4, 1362 | fragile:8 unresolved:1 | fragile:3 unresolved:1 | fragile:33 unresolved:3 | 0/0.0/150 | 809/1362 |
| kill | park_r13 | `40xPinkSpaced1|allout` | unresolved, 150, 4507 | held:3 unresolved:6 | held:1 unresolved:3 | held:15 unresolved:21 | 69/150.0/150 | 4330/4660 |
| kill | park_r13 | `4xZebraSpaced1+36xPinkSpaced1|allout|boost:first` | unresolved, 150, 4587 | held:2 unresolved:7 | unresolved:4 | fragile:1 held:5 unresolved:30 | 0/150.0/150 | 809/4587 |
| kill | park_r22 | `1xBFBGroup1|allout|boost:first` | kill, 150, 1393 | kill:8 fragile:1 | kill:4 | kill:34 fragile:2 | 106/150.0/150 | 1230/1587 |
| kill | park_r22 | `1xBFBGroup1|allout` | kill, 150, 1496 | kill:6 fragile:3 | kill:3 fragile:1 | kill:23 fragile:13 | 71/150.0/150 | 1444/1693 |
| kill | park_r22 | `1xBFBGroup1|spaced:2|boost:first` | kill, 150, 1393 | kill:8 fragile:1 | kill:4 | kill:34 fragile:2 | 106/150.0/150 | 1230/1587 |
| kill | park_r22 | `1xBFBGroup1|spaced:2` | kill, 150, 1496 | kill:6 fragile:3 | kill:3 fragile:1 | kill:23 fragile:13 | 71/150.0/150 | 1444/1693 |

## Agreement share (axis both): plans whose majority verdict has at least this share of the samples

| side | board | >=1.0 | >=0.9 | >=0.75 | >=0.6 | >=0.5 | min share |
|---|---|---|---|---|---|---|---|
| hold | base | 2 | 6 | 11 | 12 | 12 | 0.722 |
| hold | rhs | 2 | 6 | 11 | 12 | 12 | 0.722 |
| hold | farms | 1 | 2 | 6 | 11 | 12 | 0.583 |
| kill | park_r8 | 12 | 12 | 14 | 16 | 16 | 0.611 |
| kill | park_r13 | 11 | 12 | 13 | 15 | 16 | 0.583 |
| kill | park_r22 | 12 | 14 | 14 | 16 | 16 | 0.639 |
