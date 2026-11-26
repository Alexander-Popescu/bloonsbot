# Replay cases: seats whose sim lives leave the record's in rounds 1-5

Base validity run of the pool (`tools/validity_seats.py --run`, 12 parts, files `game_data/league/smoke/vs_b1..12.json`
in the `ida-bloon` worktree, code at 3fa53496): 34 records, 68 seats.

| band | seats | median | worst | seats with a difference |
|---|---|---|---|---|
| rounds 1-5 | 68 | 1.0 | 17 | 42 |
| rounds 6-10 | 68 | 5.5 | 52 | 58 |

Largest round-5-end differences (sim - record): DUDODGR/0 -17, DUDOPKK/1 -16, DUEKKVK/0 +15, DUEKCRA/0 -11,
DUAFLPX/0 -9, DUEKWXS/0 -9, then DUDOKRY/1, DUDOLAO/1, DUDOPGU/0 -7.

Skipped for powers outside the bot's rules: DUDOPKK/1 (SabotagePower_KnockOut at t2163, first difference t2694),
DUEKWXS/0 (TrackPower_LightningBolts at t4993, first difference t5123).

## DUEKCRA/0 shapes (-11 at the end of round 5)

- Board: MonkeyFarmer 0/0 (100,24), BananaFarm 2/0 (96,61), MonkeyApprentice (142,184), First; 0/1 (Fireball) in
  round 2, 1/1 from t3203. Sim and record boards agree; no refusals, no powers but DualEcoBoost (t1754).
- t2786 (round 2, the round's last bloons): the sim loses 1 life to a round Red that entered the track as a child
  (first seen past the track start); the record has no loss until t2896. From there each wave loses the same
  bloons within a few ticks in both (round 3 sends: 13 Red, 18 Blue), with the sim 1-3 lives behind; at the end
  of round 3 sim 131, record 133.
- Status: unknown. The record carries lives only, not which bloon the game popped; the sim's extra leak is a Red
  child near the track end (a Blue popped late by the Fireball / bolt). Next step: the sim's pops of that Blue
  (tick, distance, which weapon) against the Apprentice's 0/1 weapons (Fireball AoE range 72 on impact, bolt
  pierce 3).

### The Red of t2786, traced (`--rush DUEKCRA 0 2728 2790`, with the projectile lines added to the tool)

- Bloon id 40, a round Red on route 0 (length 1389.68); it leaks at t2786. It is not a child: the earlier "first
  seen past the track start" is the route-0 track whose first sample was taken late; it is a round bloon.
- It was inside the Apprentice's range (both weapons) for 106 ticks in t2550-2790; its weapons aimed at it twice:
  - t2731 bolt (slot 0, projectile 276, pierce 3) aimed at it at (209.7,194.0), distance 1346.6. The bolt pops one
    bloon at t2732 next to the tower (pierce 3 -> 2) and is spent at t2738 near (182,190) on two more bloons of the
    sent stream crossing the line (route 6), 32 px short of the Red.
  - t2737 fireball (slot 3, projectile 277, pierce 1, ForcePersists) aimed at it at (214.4,194.0); it touches a bloon
    near (179.5,189.2) at t2745 (CollisionType Once: the first bloon touched) and explodes there (AoE Range 72,
    MaxTargets 30). The Red is then at about (220.7,194.0): 41.5 px from the centre, inside 72 x 0.625 = 45 plus its
    HitAddon, but it is not popped. The window's 18 pops are the explosion's and the bolt's.
- Speeds seen: the bolt 5.87 px per tick, the fireball 4.8 px per tick: 560 and 460 x 0.625 / 60, so the sim's
  0.625 scale applies to projectile speed as well as to ranges.
- Candidate, not checked in the sim: the explosion's GetBloonsInRange list held more than 30 bloons (the route-6
  stream was passing), and the MaxTargets cut took the first 30 in grid order (x-major cells: the Red's column,
  x 220, comes after the stream's columns, x 180-200), leaving the Red. The game's order is the same
  (`GetBloonsInRange` @0x100108af6, see apprentice.md), so this alone does not explain the record; what can differ is
  the set: which bloons were in the 45 px circle at that tick (positions a tick apart, the impact point).
- The explosion settled (a temporary tool hook, not committed): `CProjectile::Process` @0x10041a702 runs
  `HandleCollision` before the movement, and `CProjectile::OnCollision` @0x10041a932 fires each collision task at
  the projectile's position (vtable +0x108 GetXY) with direction +0x2d4: the centre is the position after the
  previous tick's move, (174.8, 188.6) at t2745. `CAreaOfEffectTask::FireAt` @0x10039bab0 queries
  `GetBloonsInRange(centre, Range)`, Range = 72 x 0.625 = 45 (`ReadTask` @0x1000b244a), test
  (45 + bloon HitAddon)^2 >= d^2 in float32 (@0x100108af6; a Red's HitAddon is 0), and MaxTargets counts bloons
  (the inner loop over the list, per sub-task). The sim does the same (`tasks/core.py` `_aoe_rows` / `_aoe_apply`,
  centre `tctx.origin` = the projectile's position at the collision).
- The candidate list at t2745: 15 bloons inside 45 px, all 15 popped (ids 185, 190, 95, 96, 99-102, 105, 106, 86, 87,
  90, 91, 85, in grid cells (7,8)..(11,8)); MaxTargets 30 not reached. The Red 40 (cell (11,8)) is about 46.2 px from
  the centre: outside by about 1.2 px. So the sim's explosion is the binary's rule; the leak comes from the Red being
  1.2 px further ahead (or the fireball's centre 1.2 px behind) than in the game: the Red's position (speed, spawn
  spacing), the fireball's fire tick / launch position / direction, or the target choice. Not settled.
- Not done (time box): ground truth from the bot's own frames (`dense_hits --detail` on an Apprentice with
  Fireball), so no 20-explosion table; the readings asked for
  (the two weapons' timers, the fireball's contact rule, the weapon order in a tick, the first shot of the weapon
  bought by the 0/1 upgrade) and the sensitivity runs.

## DUDODGR/0 the_rift (-17 at the end of round 5)

- Board at the first part (t3930, round 4): MonkeyFarmer, MonkeyAce 0/0 (157,177) Any, BananaFarm (the
  Bloonchipper was sold at t3144). The only defence is a 0/0 Ace.
- Round 4 is a rush the seat mostly leaks in both (record 142 -> 102 over t3813-4189); the sim leaks the same
  bloons a few ticks earlier or later, differing by 1 at t3930 (Green 785 sent leaked in the sim).
- Status: unknown; aircraft (Ace) behaviour, outside this audit's area (`docs/simulator/ida/aircraft.md`).

## DUEKKVK/0 shallow_river (+15 at the end of round 5)

- Board at t4668 (round 4): BananaFarm 1/0 (217,23), MonkeyAce 0/0 (111,196) Any with recorded TowerCommand inputs
  (t3257-3276, t4556-4571), Bloonchipper 0/0 (132,131) Strong (placed t3737, target set t4229), MonkeyFarmer.
- First part in round 2 (t2651, -1), then in round 4 the sim leaks fewer: at t4668 sim 112 / record 108; at +120
  sim 109 / record 102. Round 4: the sender's PinkSpaced1 groups (21 Pinks) and the round's Reds / Greens / Blues;
  the sim pops 19 of 21 Pinks whole, leaks children (Red / Blue) only.
- Status: identified as the Chipper + Ace pair holding better in the sim; not pinned. To pin it: whether the Ace's
  TowerCommand inputs (flight path) are replayed, and the Chipper's grabs per tick against the Pink spacing.

## Not done (time box)

DUAFLPX/0 (-9, Apprentice; EcoChoke at t3138, an eco power) and DUDOKRY/1 (-7) were not run. No fix was made, so
there is no before / after.
