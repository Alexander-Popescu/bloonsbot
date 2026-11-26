# Towers the recorded pros use: binary readings (IDA, Hex-Rays, 2026-11-25)

Database `game_data/ida/round.i64`, `tools/ida_run.py --db round`. ES = `docs/simulator/engine_semantics.md`.

## Tower use in the pool (35 ZOMG records, `tools/tower_use.py`)

Seats = (record, player) pairs that place the tower at least once; final tiers = per placed tower, its tier at the
end of the record (most common shown).

| tower | seats | final tiers (count) |
|---|---|---|
| MonkeyFarmer | 50 | 0/0 (132) |
| BananaFarm | 50 | 4/2 (120), 2/4 (28), 1/4 (18), 4/1 (5) |
| Bloonchipper | 17 | 4/2 (58), 2/4 (12), 2/3 (11), 3/2 (9) |
| MonkeyBuccaneer | 14 | 3/2 (25), 2/2 (6), 4/2 (5), 2/4 (4) |
| GlueGunner | 13 | 4/2 (19), 2/3 (15), 2/4 (3), 2/2 (3) |
| MonkeyApprentice | 13 | 2/4 (29), 0/4 (15), 2/3 (7) |
| MonkeyEngineer | 12 | 4/0 (33), 3/0 (15), 2/3 (7), 2/4 (6), 0/4 (5) |
| HeliPilot | 12 | 4/2 (26), 3/2 (10), 1/3 (8) |
| BoomerangThrower | 12 | 2/4 (9), 4/2 (9), 2/3 (6) |
| SpikeFactory | 9 | 2/4 (44), 4/2 (11), 2/2 (4) |
| CobraMonkey | 9 | 2/0 (58), 1/0 (36), 2/4 (13), 4/0 (7) |
| MonkeyAce | 9 | 0/4 (74), 4/2 (11), 2/3 (8) |
| MonkeyVillage | 8 | 2/4 (9), 0/2 (2) |
| DartMonkey | 6 | 2/3 (18), 4/0 (16), 2/4 (8) |
| SuperMonkey | 6 | 2/3 (17), 0/4 (15), 3/2 (12) |
| TackTower | 5 | 3/2 (32), 0/4 (8), 4/2 (7) |
| SniperMonkey | 3 | 4/2 (36), 2/4 (31) |
| MonkeySub | 3 | 0/3 (3), 4/2 (2), 2/3 (2) |
| NinjaMonkey | 1 | 2/4 (3), 4/2 (2) |

No Bomb Tower, Mortar or Dartling is placed in the pool.

## RandomFire on path locations (Spike Factory, Engineer Bloon Trap / Cleansing Foam, Spike Storm)

`CRandomFireTask::FireSubTasks` @0x10041c10a:
- radius = `Mod.TargetRange(Range)` when +0x1e2 (UseRangeModifier) else Range (+0x1f4), then `GenerateRandomPoint(radius
  − 15)`.
- OnlyTargetPathLocations (+0x1e0): `CPathManager::FindNearestPath(point, tolerance 15, skip underground)`
  (@0x100241e8c: every path in the manager's map order, `GetNearestPointOnPath`, the nearest under the tolerance wins,
  strict `<`); on a miss up to 101 redraws (102 points in all). Hit: offset = `CPath::Move(along) − origin`, and
  `CBaseTower::SetPreviousTargetPosition(offset)` **only when the firing weapon (+0xd8) is not ManuallyFired
  (weapon +0xf7)**. Miss: when the tower's previous target (+0x26c) is not −1, offset = previous +
  `(rand() % 10 − 5, rand() % 10 − 5)` (libc `rand`, constant −5 at 0x100b1fd70); else the random point stays.
- OnlyTargetPlacementLocations (+0x1e1): a temporary tower of `PlacementTowerType`, up to 30 redraws until
  `CMap::CanPlaceTower`.
- Sub-tasks: FireAt(origin + offset) with TargetIsWeaponTaskOrigin (+0x1f0), else FireAt(origin, dir = offset).
- Sim `engine.tasks.core._random_fire_sub_tasks` (core.py:1085-1145), C++ `fs_tasks.cpp rf_path_search` /
  `find_nearest_path`: the radius, the tolerance, the 102 points, the jitter and the placement retries match.
- **Difference (fixed):** both engines stored the previous target for every weapon. The Spike Factory's Spike Storm
  (`SpikeStorm.weapon`: ManuallyFired, RandomFire OnlyTargetPathLocations) therefore moved the point a later normal
  spike's miss is jittered around. Both now skip the store for a ManuallyFired weapon.

## Earlier readings (ES), not repeated here
- Village and other aura stacking: ES §6.2 (`CTowerManager::RecombineTowerModifiers` @0x10016da5e,
  `CombineModifiers` @0x10016d59c: per stat the first aura that changes it; village buffs do not stack).
- Boomerang and Spike Factory curves: ES §5.10 MotionCurve (`CMotionCurveMovement` @0x1003fcbdc / @0x1003fcd82).
- Buccaneer MOAB Takedown harpoon: ES §5.10 (`CHarpoon` @0x1003c7ecc).
- Glue statuses: ES §5.7 / §5.9 (`CGlueStatusEffect::Process` @0x1001d8766, StrongGlue on MOAB-class).
- Engineer Bloon Trap: ES §5.6g; sentries: ES §6.3; Cobra: ES §6.1d; Heli: ES §6.3a and `aircraft.md`.

## Not done
Buccaneer Crow's Nest (TowerModifier on neighbours), Grape Shot, Cannon Ship AoE; Glue Gunner GlueOnTrack and the
RemoveStatusEffect order; Engineer nail gun / turret; Boomerang Glaive Ricochet (`ChainTasks`, ES §5.6c not re-read);
Cobra; Village (Monkey Town, discount rounding); Dart, Super, Tack, Sniper, Sub, Ninja. None of these were read
against the binary in this pass.
