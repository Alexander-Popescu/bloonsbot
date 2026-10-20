# Verdict flip rate across seeds and start offsets (2026-10-19, commit c0bfc21)

Tool: `tools/bench_flips.py`; seeds 8 (perturbed states, plus the reference), offsets [0, 6, 18, 36], 8 workers, total wall 40.2 s. Seed knob: `perturb_rng` (every tower's `rng_state` and the `MatchState.rng` streams re-drawn; DESIGN.md "Verdict flip rate across seeds and start offsets").

| side | board | plans | ref verdicts | flip seeds | flip offsets | flip both | lives margin m (seeds / offsets / both) | kept at m (both) | kill lives needed (both) | ref mismatch | wall s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| hold | base | 12 | held:12 | 10 (83%) | 8 (67%) | 10 (83%) | 16 / 13 / 16 | 0/12 | - | 0 | 1.3 |
| hold | rhs | 12 | broken:1 held:11 | 10 (83%) | 8 (67%) | 10 (83%) | 13 / 13 / 13 | 0/11 | - | 0 | 1.3 |
| hold | farms | 12 | broken:4 held:8 | 9 (75%) | 5 (42%) | 11 (92%) | 11 / 8 / 11 | 0/8 | - | 0 | 1.7 |
| kill | park_r8 | 16 | held:15 fragile:1 | 4 (25%) | 1 (6%) | 4 (25%) | 50 / 0 / 50 | 12/15 | 0 (0 kills) | 0 | 1.8 |
| kill | park_r13 | 16 | fragile:12 unresolved:3 held:1 | 5 (31%) | 4 (25%) | 5 (31%) | 53 / 53 / 53 | 0/4 | 0 (0 kills) | 0 | 14.8 |
| kill | park_r22 | 16 | kill:4 held:12 | 4 (25%) | 2 (12%) | 4 (25%) | 0 / 0 / 0 | 12/12 | 141 (4 kills) | 0 | 6.1 |

Lives margin m: hold side, a hold counts only if the reference fork lost at most tolerance - m lives; kill side, a non-kill counts only if the reference fork left the defender at least m lives; m is the smallest value with no flip among the plans kept. Kill lives needed: the most lives a non-kill sample left the defender on a plan whose reference verdict is kill.

## Non-unanimous plans (axis both)

| side | board | plan | ref (verdict, lives, leak) | seeds | offsets | both | lives min/med/max (both) | leak rel min/max (both) |
|---|---|---|---|---|---|---|---|---|
| hold | base | `16xPinkGroup1|allout|boost:first` | held, 4, 618 | held:7 broken:2 | held:4 | held:28 broken:8 | 0/9.0/19 | 490/691 |
| hold | base | `9xWhiteSpaced1+r|allout` | held, 16, 1561 | held:8 broken:1 | held:3 broken:1 | held:30 broken:6 | 0/6.5/20 | 1328/2002 |
| hold | base | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:32 broken:4 | 3/8.5/22 | 611/2653 |
| hold | base | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:33 broken:3 | 3/9.0/20 | 611/2653 |
| hold | base | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:6 broken:3 | held:3 broken:1 | held:30 broken:6 | 3/9.5/22 | 611/2653 |
| hold | base | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/10.0/19 | 611/2653 |
| hold | base | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/8.0/19 | 611/2653 |
| hold | base | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/8.0/19 | 611/2653 |
| hold | base | `25xBlackSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:30 broken:6 | 3/10.5/20 | 611/2653 |
| hold | base | `9xWhiteSpaced1+r|allout|boost:first` | held, 0, None | held:8 broken:1 | held:4 | held:32 broken:4 | 0/4.0/20 | 1457/1835 |
| hold | rhs | `9xWhiteSpaced1+r|allout|boost:first` | broken, 23, 1383 | held:1 broken:8 | broken:4 | held:1 broken:35 | 12/20.0/23 | 742/1670 |
| hold | rhs | `16xPinkGroup1|allout|boost:first` | held, 4, 618 | held:7 broken:2 | held:4 | held:28 broken:8 | 0/9.0/19 | 490/691 |
| hold | rhs | `9xWhiteSpaced1+r|allout` | held, 14, 1633 | held:1 broken:8 | held:2 broken:2 | held:2 broken:34 | 14/20.0/29 | 860/1677 |
| hold | rhs | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:32 broken:4 | 3/8.5/22 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 7, 2653 | held:8 broken:1 | held:3 broken:1 | held:33 broken:3 | 3/9.0/20 | 611/2653 |
| hold | rhs | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:6 broken:3 | held:3 broken:1 | held:30 broken:6 | 3/9.5/22 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/10.0/19 | 611/2653 |
| hold | rhs | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/8.0/19 | 611/2653 |
| hold | rhs | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:34 broken:2 | 3/8.0/19 | 611/2653 |
| hold | rhs | `25xBlackSpaced1|allout|boost:first` | held, 3, 2653 | held:8 broken:1 | held:3 broken:1 | held:30 broken:6 | 3/10.5/20 | 611/2653 |
| hold | farms | `16xPinkGroup1|allout|boost:first` | broken, 17, 401 | held:5 broken:4 | held:2 broken:2 | held:23 broken:13 | 0/11.0/18 | 364/740 |
| hold | farms | `25xBlackSpaced1|allout|boost:first` | broken, 21, 781 | held:2 broken:7 | held:2 broken:2 | held:13 broken:23 | 4/19.0/22 | 639/3341 |
| hold | farms | `9xWhiteSpaced1+r|allout|boost:first` | broken, 23, 876 | broken:9 | broken:4 | held:2 broken:34 | 15/20.0/28 | 596/1641 |
| hold | farms | `12xBlackSpaced1+8xLeadSpaced1|allout|boost:first` | held, 10, 781 | held:6 broken:3 | held:3 broken:1 | held:28 broken:8 | 2/12.5/22 | 639/3280 |
| hold | farms | `18xBlackSpaced1+4xLeadSpaced1|allout|boost:first` | held, 10, 781 | held:5 broken:4 | held:3 broken:1 | held:23 broken:13 | 3/15.0/22 | 639/3489 |
| hold | farms | `18xBlackSpaced1+2xLeadSpaced1+r|allout|boost:first` | held, 8, 781 | held:4 broken:5 | held:4 | held:23 broken:13 | 0/16.5/22 | 639/1792 |
| hold | farms | `18xBlackSpaced1+8xPinkSpaced1|allout|boost:first` | held, 8, 781 | held:3 broken:6 | held:3 broken:1 | held:14 broken:22 | 6/19.0/21 | 639/3189 |
| hold | farms | `12xBlackSpaced1+4xLeadSpaced1+r|allout|boost:first` | held, 6, 781 | held:7 broken:2 | held:4 | held:30 broken:6 | 2/14.0/22 | 639/3181 |
| hold | farms | `12xBlackSpaced1+17xPinkSpaced1|allout|boost:first` | held, 6, 781 | held:7 broken:2 | held:4 | held:31 broken:5 | 1/10.5/21 | 639/3591 |
| hold | farms | `6xBlackSpaced1+12xLeadSpaced1|allout|boost:first` | held, 5, 781 | held:8 broken:1 | held:4 | held:32 broken:4 | 0/9.0/19 | 639/3323 |
| hold | farms | `35xPinkSpaced1|allout|boost:first` | held, 12, 2483 | held:9 | held:4 | held:34 broken:2 | 3/6.0/20 | 1687/2645 |
| kill | park_r8 | `22xBlackSpaced1|allout|boost:first` | held, 122, 2028 | fragile:1 held:8 | held:4 | fragile:1 held:35 | 42/115.0/139 | 784/2048 |
| kill | park_r8 | `12xBlackSpaced1+r|allout|boost:first` | held, 127, 839 | fragile:4 held:5 | held:4 | fragile:10 held:26 | 0/99.5/149 | 784/1835 |
| kill | park_r8 | `12xBlackSpaced1+r|allout|boost:mid` | fragile, 38, 1202 | fragile:7 held:2 | fragile:1 held:3 | fragile:13 held:23 | 21/105.0/148 | 827/1413 |
| kill | park_r8 | `12xBlackSpaced1+r|allout` | held, 101, 1580 | fragile:2 held:7 | held:4 | fragile:8 held:28 | 27/113.0/148 | 830/1767 |
| kill | park_r13 | `40xPinkSpaced1|allout|boost:first` | unresolved, 150, 4456 | held:3 unresolved:6 | held:1 unresolved:3 | fragile:1 held:10 unresolved:25 | 0/150.0/150 | 4359/4604 |
| kill | park_r13 | `40xPinkSpaced1|allout|boost:mid` | held, 98, 4626 | held:4 unresolved:5 | held:3 unresolved:1 | held:13 unresolved:23 | 91/150.0/150 | 4326/4704 |
| kill | park_r13 | `10xZebraSpaced1+30xPinkSpaced1|allout|boost:first` | fragile, 4, 1362 | fragile:8 unresolved:1 | fragile:3 unresolved:1 | fragile:34 unresolved:2 | 0/0.0/150 | 809/1362 |
| kill | park_r13 | `40xPinkSpaced1|allout` | unresolved, 150, 4507 | held:6 unresolved:3 | held:1 unresolved:3 | held:15 unresolved:21 | 70/150.0/150 | 4329/4714 |
| kill | park_r13 | `4xZebraSpaced1+36xPinkSpaced1|allout|boost:first` | unresolved, 150, 4587 | held:1 unresolved:8 | unresolved:4 | held:2 unresolved:34 | 138/150.0/150 | 809/4587 |
| kill | park_r22 | `1xBFBGroup1|allout|boost:first` | kill, 150, 1393 | kill:8 fragile:1 | kill:4 | kill:35 fragile:1 | 148/150.0/150 | 1217/1588 |
| kill | park_r22 | `1xBFBGroup1|allout` | kill, 150, 1496 | kill:7 fragile:2 | kill:3 fragile:1 | kill:23 fragile:12 held:1 | 9/150.0/150 | 1403/1641 |
| kill | park_r22 | `1xBFBGroup1|spaced:2|boost:first` | kill, 150, 1393 | kill:8 fragile:1 | kill:4 | kill:35 fragile:1 | 148/150.0/150 | 1217/1588 |
| kill | park_r22 | `1xBFBGroup1|spaced:2` | kill, 150, 1496 | kill:7 fragile:2 | kill:3 fragile:1 | kill:23 fragile:12 held:1 | 9/150.0/150 | 1403/1641 |

## Agreement share (axis both): plans whose majority verdict has at least this share of the samples

| side | board | >=1.0 | >=0.9 | >=0.75 | >=0.6 | >=0.5 | min share |
|---|---|---|---|---|---|---|---|
| hold | base | 2 | 6 | 12 | 12 | 12 | 0.778 |
| hold | rhs | 2 | 8 | 12 | 12 | 12 | 0.778 |
| hold | farms | 1 | 3 | 7 | 12 | 12 | 0.611 |
| kill | park_r8 | 12 | 13 | 14 | 16 | 16 | 0.639 |
| kill | park_r13 | 11 | 13 | 13 | 15 | 16 | 0.583 |
| kill | park_r22 | 12 | 14 | 14 | 16 | 16 | 0.639 |
