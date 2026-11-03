# D9 human positions: finder agreement

Builder `bloonsim/trace/humanpos.py` v1, labels by the batch forker (`run_forks`, ForkRecord schema) at commit `690b976`; positions in `tests/decision/fixtures/d9_human_positions.jsonl`, fork records in `tests/decision/fixtures/d9_human_forks.jsonl.gz`. Rebuild: `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py run  (the traces under game_data/traces, docs/ground_truth/RUNBOOK.md §10)`. ROADMAP D9, ALPHAGO §3 stage 6 (target: >= 90 % of reproducible positions (ALPHAGO §3 stage 6)). Human data is a test set here, not training data.

## Positions per trace

| trace | map | group | positions | rushes | leaks | reproducible | not reproducible (cause) | native refused | labelled |
|---|---|---|---|---|---|---|---|---|---|
| tv_mine_arena | mine | Arena/Default | 15 | 15 | 0 | 9 | 6 (6 x frame 12637: projectiles.length) | 0 | 9 |
| tv_park_arena | park | Arena/Default | 15 | 13 | 2 | 8 | 7 (7 x frame 16158: projectiles[1].y) | 0 | 8 |
| tv_swamp_speed_bananza | swamp | Arena/Speed_Bananza | 12 | 10 | 2 | 2 | 10 (10 x frame 2973: projectiles[0].x) | 0 | 2 |
| private_wattle_P1 | wattle_resorts | Assault/Empty | 8 | 3 | 5 | 8 | 0 (-) | 0 | 8 |

## Agreement per finder

| finder | agree | disagree | unjudged (reproducible) | not reproducible | agreement | disagreement causes |
|---|---|---|---|---|---|---|
| kill | 23 | 0 | 4 | 23 | 100 % | - |
| vuln | 17 (exact class 16) | 7 | 3 | 23 | 71 % | unreproducible 3, plan 2, horizon 1, reaction 1 |
| leak | 8 | 0 | 0 | 1 | 100 % | - |

`kill`: the kill finder on the recorded plan from the attacker's side (robust kill = lethal) vs the defender dying in the window; `vuln`: the vulnerability finder's verdict from the defender's side (held by some reaction set vs broken / dead) vs the recorded lives lost against the fork's tolerance + allowance; `leak`: leak positions only, the no-reaction fork loses a life. Agreement = agree / (agree + disagree). Unjudged: reproducible but the deciding fork unresolved (or native refused).

## Disagreements

| position | finder | round | predicted | recorded | cause | also | detail |
|---|---|---|---|---|---|---|---|
| `human:btdb_20261017_163720_mine_Arena_m1:rush07:p1:t11185` | vuln | 9 | held | broken | unreproducible | plan, reaction | sim diverged at frame 12637 (projectiles.length) inside the outcome window; [plan] 8 other attacker sends in the window; [reaction] human response ['buy:Glue Splatter', 'buy:TackTower', 'buy:Faster Shooting', 'buy:Even Faster Shooting', 'buy:Tack Sprayer', 'buy:Extra Range Tacks'] (delay 426 ticks) vs the finder's reactions none |
| `human:btdb_20261017_163720_mine_Arena_m1:rush08:p1:t11689` | vuln | 10 | held | broken | unreproducible | reaction | sim diverged at frame 12637 (projectiles.length) inside the outcome window; [reaction] human response ['buy:TackTower', 'buy:Faster Shooting', 'buy:Even Faster Shooting', 'buy:Tack Sprayer', 'buy:Extra Range Tacks', 'buy:Super Range Tacks'] (delay 193 ticks) vs the finder's reactions abilities+RangeBoost |
| `human:btdb_20261017_170603_park_Arena_m1:rush01:p1:t6715` | vuln | 6 | held | broken | horizon | reaction | the recorded lives inside the fork's window (to tick 8035) agree; the difference comes after it; [reaction] human response ['buy:More Bananas', 'buy:DartlingGun', 'buy:Banana Plantation'] (delay 253 ticks) vs the finder's reactions DamageBoost+LightningBolts+sell_buy |
| `human:btdb_20261017_170603_park_Arena_m1:rush03:p1:t11225` | vuln | 9 | held | broken | plan | horizon, reaction | 27 other attacker sends in the window; [horizon] the recorded lives inside the fork's window (to tick 11891) agree; the difference comes after it; [reaction] human response ['buy:BananaFarm', 'buy:Powerful Darts', 'sell:BananaFarm', 'sell:BananaFarm', 'buy:Long Life Bananas', 'buy:Valuable Bananas'] (delay 387 ticks) vs the finder's reactions DamageBoost+LightningBolts+sell_buy |
| `human:btdb_20261017_170603_park_Arena_m1:rush04:p1:t12830` | vuln | 11 | broken | held | plan | reaction | 11 other attacker sends in the window; [reaction] human response ['buy:Stickier Glue', 'buy:Glue Splatter', 'buy:DartlingGun', 'sell:DartlingGun', 'sell:BananaFarm', 'buy:Banana Investments Advisory'] (delay 68 ticks) vs the finder's reactions DamageBoost+LightningBolts+sell_buy |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush00:p0:t1951` | vuln | 2 | held | broken | unreproducible | plan, reaction | sim diverged at frame 2973 (projectiles[0].x) inside the outcome window; [plan] 33 other attacker sends in the window; [reaction] human response ['buy:Banana Plantation', 'buy:BananaFarm', 'buy:More Bananas', 'sell:BananaFarm', 'sell:BananaFarm', 'buy:BananaFarm'] (delay 301 ticks) vs the finder's reactions Boost+sell_buy |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:rush01:p0:t14431` | vuln | 14 | held | broken | reaction | - | human response ['buy:SuperMonkey', 'buy:Laser Blasts', 'buy:Plasma Blasts', 'buy:Super Range', 'buy:Epic Range'] (delay 1049 ticks) vs the finder's reactions Boost |

## Recorded human reaction delays (B8 input)

Definition: first defensive action (PlaceTower, UpgradeTower, SellTower, SetTargeting, UseAbility, TowerCommand, Tower / Track power) after the rush's first spawn on the defender's track (D5 rush_events); unit ticks (60 per second).

| group | rushes | no response | p10 | p25 | p50 | p75 | p90 | mean | log-normal (mu, sigma) |
|---|---|---|---|---|---|---|---|---|---|
| all | 41 | 5 | 71 | 187 | 290 | 656 | 912 | 416 | 5.623, 1.063 |
| Arena/Default | 28 | 0 | 72 | 207 | 296 | 666 | 905 | 436 | 5.702, 1.041 |
| Arena/Speed_Bananza | 10 | 3 | 66 | 108 | 202 | 300 | 446 | 244 | 5.117, 1.043 |
| Assault/Empty | 3 | 2 | 1049 | 1049 | 1049 | 1049 | 1049 | 1049 | - |

Samples (all, ticks): [13, 26, 44, 68, 74, 92, 125, 145, 168, 193, 202, 212, 235, 253, 267, 278, 282, 283, 298, 301, 310, 387, 426, 461, 481, 612, 654, 664, 703, 839, 853, 895, 929, 1009, 1049, 1130].

## Positions

Cells: status: predicted / recorded. Forks: the verdicts of the kill finder's no-reaction fork (the fork's own verdict in brackets when the frozen-defender cap changed it), its joint set(s) and the first reaction alone; then the vulnerability finder's no-reaction / joint / single forks (lives lost); `base` = the no-rush baseline (a position without a plan).

| position | event | round | sends | cost | recorded | lost | delay | kill | vuln | leak | kill forks | vuln forks |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `human:btdb_20261017_163720_mine_Arena_m1:rush00:p0:t2513` | rush | 2 | 17 | 425 | held | 0 | 853 | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush01:p0:t3417` | rush | 3 | 23 | 796 | leaked | 1 | 839 | agree: survives / survives | agree: held / held |  | held 2 / held 1 / held 11 | held 2 / held 2 / held 2 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush02:p0:t5848` | rush | 5 | 12 | 504 | held | 0 | 895 | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush03:p0:t7447` | rush | 7 | 6 | 360 | held | 0 | 168 | agree: survives / survives | agree: held / held |  | held 43 / held 0 / held 0 | broken 16 / held 0 / broken 15 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush04:p1:t8460` | rush | 7 | 5 | 300 | held | 0 | 1009 | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush05:p1:t9186` | rush | 8 | 6 | 360 | held | 0 | 283 | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush06:p0:t9725` | rush | 8 | 26 | 1950 | leaked | 35 | 703 | agree: survives / survives | agree: broken / broken |  | kill 149 / held 0 / held 0 | broken 16 / broken 17 / broken 17 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush07:p1:t11185` | rush | 9 | 9 | 675 | leaked | 25 | 426 | agree: survives / survives | disagree: held / broken |  | held 3 / held 0 / held 0 | held 3 / held 0 / held 4 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush08:p1:t11689` | rush | 10 | 8 | 600 | leaked | 25 | 193 | agree: survives / survives | disagree: held / broken |  | held 63 / held 61 / held 61 | broken 23 / held 9 / broken 22 |
| `human:btdb_20261017_163720_mine_Arena_m1:rush09:p0:t13603` | rush | 12 | 11 | 1650 | leaked | 49 | 461 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_163720_mine_Arena_m1:rush10:p0:t18138` | rush | 17 | 5 | 2500 | held | 0 | 282 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_163720_mine_Arena_m1:rush11:p0:t19700` | rush | 18 | 3 | 2400 | held | 0 | 1130 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_163720_mine_Arena_m1:rush12:p1:t19821` | rush | 18 | 5 | 3150 | leaked | 78 | 235 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_163720_mine_Arena_m1:rush13:p0:t20085` | rush | 18 | 2 | 1100 | held | 0 | 481 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_163720_mine_Arena_m1:rush14:p1:t20510` | rush | 18 | 1 | 450 | leaked | 78 | 74 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:leak01:p1:t1434` | leak | 1 | 15 | 375 | leaked | 48 | None | unjudged (deciding fork unresolved) | agree: broken / broken | agree: True / True | unresolved(kill) 150 / - / - | broken 32 / broken 32 / broken 32 |
| `human:btdb_20261017_170603_park_Arena_m1:leak00:p0:t1493` | leak | 1 | 5 | 125 | leaked | 1 | None | agree: survives / survives | unjudged (deciding fork unresolved) | agree: True / True | held 28 / - / - | unresolved 2 / unresolved 2 / unresolved 2 |
| `human:btdb_20261017_170603_park_Arena_m1:rush00:p0:t4143` | rush | 4 | 8 | 336 | held | 0 | 278 | agree: survives / survives | agree: held / held |  | held 79 / held 0 / held 0 | broken 15 / held 1 / broken 17 |
| `human:btdb_20261017_170603_park_Arena_m1:rush01:p1:t6715` | rush | 6 | 31 | 1860 | leaked | 42 | 253 | agree: survives / survives | disagree: held / broken |  | kill 102 / held 0 / held 0 | broken 12 / held 0 / held 0 |
| `human:btdb_20261017_170603_park_Arena_m1:rush02:p0:t7003` | rush | 6 | 5 | 300 | held | 0 | 929 | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261017_170603_park_Arena_m1:rush03:p1:t11225` | rush | 9 | 26 | 1950 | leaked | 14 | 387 | agree: survives / survives | disagree: held / broken |  | kill 60 / held 0 / held 0 | broken 9 / held 0 / held 0 |
| `human:btdb_20261017_170603_park_Arena_m1:rush04:p1:t12830` | rush | 11 | 26 | 1950 | leaked | 5 | 68 | unjudged (deciding fork unresolved) | disagree: broken / held |  | unresolved(kill) 51 / held 3 / held 3 | broken 20 / broken 20 / broken 20 |
| `human:btdb_20261017_170603_park_Arena_m1:rush05:p1:t14907` | rush | 13 | 11 | 2420 | held | 0 | 310 | agree: survives / survives | unjudged (deciding fork unresolved) |  | held 0 / held 0 / held 0 | unresolved 0 / unresolved 0 / unresolved 0 |
| `human:btdb_20261017_170603_park_Arena_m1:rush06:p0:t16754` | rush | 15 | 4 | 800 | leaked | 10 | 212 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush07:p0:t17667` | rush | 16 | 4 | 800 | leaked | 2 | 13 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush08:p1:t17806` | rush | 16 | 57 | 5130 | held | 0 | 612 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush09:p1:t18731` | rush | 17 | 21 | 4620 | held | 0 | 44 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush10:p1:t20890` | rush | 18 | 1 | 1500 | leaked | 45 | 267 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush11:p1:t21380` | rush | 19 | 16 | 3520 | leaked | 45 | 145 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_170603_park_Arena_m1:rush12:p1:t22134` | rush | 19 | 37 | 4425 | leaked | 45 | 654 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:leak00:p1:t1900` | leak | 2 | 5 | 210 | leaked | 81 | None | agree: survives / survives | unjudged (deciding fork unresolved) | agree: True / True | held 78 / held 0 / held 43 | broken 34 / unresolved 5 / broken 34 |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush00:p0:t1951` | rush | 2 | 28 | 1176 | leaked | 135 | 301 | unjudged (deciding fork unresolved) | disagree: held / broken |  | unresolved(kill) 150 / held 2 / held 108 | broken 33 / held 2 / broken 33 |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush01:p0:t3256` | rush | 3 | 33 | 1872 | leaked | 63 | 298 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:leak01:p1:t5260` | leak | 6 | 0 | 0 | leaked | 10 | None | unjudged (not reproducible) | unjudged (not reproducible) | unjudged (not reproducible) |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush02:p1:t11683` | rush | 14 | 22 | 10350 | held | 0 | 26 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush03:p0:t31079` | rush | 32 | 5 | 50000 | held | 0 | 202 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush04:p1:t31189` | rush | 32 | 5 | 50000 | held | 0 | 92 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush05:p0:t31383` | rush | 33 | 3 | 30000 | leaked | 1 | None | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush06:p1:t31719` | rush | 33 | 4 | 40000 | held | 0 | 664 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush07:p0:t32169` | rush | 33 | 16 | 160000 | leaked | 1 | None | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush08:p1:t32332` | rush | 33 | 4 | 40000 | held | 0 | 125 | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261017_164552_swamp_Arena_m1:rush09:p1:t32801` | rush | 33 | 4 | 40000 | held | 0 | None | unjudged (not reproducible) | unjudged (not reproducible) |  |  |  |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:rush00:p0:t6535` | rush | 6 | 6 | 294 | held | 0 | None | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:leak01:p1:t9631` | leak | 8 | 0 | 0 | leaked | 6 | None | agree: survives / survives | agree: held / held | agree: True / True | base held 85 | base held 6 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:leak02:p1:t12397` | leak | 11 | 2 | 50 | leaked | 20 | None | unjudged (deciding fork unresolved) | agree: held / held | agree: True / True | unresolved(kill) 144 / held 22 / held 22 | broken 31 / held 12 / broken 32 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:leak00:p0:t13770` | leak | 13 | 8 | 419 | leaked | 75 | None | agree: survives / survives | agree: broken / broken | agree: True / True | held 47 / held 4 / held 19 | broken 22 / broken 20 / broken 21 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:leak03:p1:t13939` | leak | 13 | 0 | 0 | leaked | 1 | None | agree: survives / survives | agree: held / held | agree: True / True | base held 1 | base held 1 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:rush01:p0:t14431` | rush | 14 | 7 | 419 | leaked | 72 | 1049 | agree: survives / survives | disagree: held / broken |  | held 38 / held 0 / held 1 | broken 21 / held 6 / broken 18 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:leak04:p1:t17376` | leak | 16 | 0 | 0 | lethal | 123 | None | agree: lethal / lethal | agree: broken / dead | agree: True / True | base kill 123 | base broken 15 |
| `human:btdb_20261021_163615_wattle_resorts_Assault_m1:rush02:p0:t17389` | rush | 16 | 3 | 600 | held | 0 | None | agree: survives / survives | agree: held / held |  | held 0 / held 0 / held 0 | held 0 / held 0 / held 0 |

## Cause classes

- `unreproducible`: the sim diverged from the trace inside the outcome window (or before the position: not judged).
- `plan`: the fork could not play the recorded plan (a send refused, a sender power the plan cannot express, other attacker sends in the window).
- `horizon`: the recorded lives inside the deciding fork's window agree: the difference comes after the fork ended (or the frozen-defender cap cut it).
- `reaction`: the defender's recorded response differs from the finder's reaction sets.
- `belief`: reserved: labels are on the exact replayed state (a spectator sees both fields exactly), so belief vs truth cannot occur until positions are labelled on the belief.
- `other`: none of the above.
