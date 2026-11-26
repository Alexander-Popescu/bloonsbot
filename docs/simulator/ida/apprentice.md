# Monkey Apprentice weapons: the binary (IDA, BTDB-Steam 6.24)

Read with `tools/ida_run.py --db bloon` and compared with `bloonsim/engine` and `bloonsim/cpp/full`.

## ChainLightning (`ChainTasks` -> CChainWeaponTask)

`ChainLightning.weapon`: NumPersists 4, NumJumps 3, CutOffDistance 240, child Damage Plasma 1.

- `FireAt` @0x1003a1632: new projectile id (+0x21c, `GenerateProjID`); no bloon -> Terminate; sub-tasks built;
  state +0x268 = 0; linger +0x230 = 0.65 (0x3f266666); then `Path(bloon, null, firePos)` +0x208 (NumPersists)
  times.
- `Path` @0x1003a124a: a bloon not in the lit list (+0x238, bloon ids) gets every sub-task (Clone, FireAt at the
  bloon), its id pushed into the hit ring (+0x224, 20 entries) unless type >= 0x1000, and joins the lit list. Then a
  node is made when its jump count (node +4, or +0x20c NumJumps for the first call) is >= 0: timer 0, the bloon's
  position, the line.
- `Process` @0x1003a17e0: state 0: each node timer += dt; timer > 0.05 -> `Attack`, node erased; no nodes -> state
  1. State 1: linger -= dt; <= 0 -> Terminate.
- `Attack` @0x1003a0dcc: no weapon (+0xd8) -> Terminate. `GetBloonsInRange(node position, +0x210 CutOffDistance)`
  with the weapon's filter (+camo exclude unless CanHitCamo); the **last** bloon in the list that is neither lit nor
  rung with the chain id is chosen; then +0x20c (NumJumps) times {node jumps -= 1; Path(chosen, node)}.
- Same as `engine/tasks/core.py` `chain_tasks` / `_chain_path` / `_chain_attack` / `live_chain`.

## Fireball (`AreaOfEffect` -> CAreaOfEffectTask)

`Fireball.weapon`: Projectile NumPersists 1, ForcePersists, CollisionType Once, Forward 460 / CutOff 240; on
collision AreaOfEffect Range 72, MaxTargets 30, Damage Explosive 1.

- `CAreaOfEffectTask::FireAt` @0x10039bab0: filter = the owning weapon's TargetingFilter (`GetWeaponInfo`) + camo
  exclude unless CanHitCamo + exclude type 0x100 when +0x1f1 (CanHitLead) is clear; range = +0x1d8 or, with +0x1f0
  (UseRangeModifier), the modifier stack's value; `GetBloonsInRange(centre, range)`; +0x1f2 (Sort) ->
  `BloonCompare_StrengthThenDistance` introsort. Then per sub-task (outer loop) the first min(count, +0x1ec
  MaxTargets) bloons in list order (inner loop); MaxTargets 0 -> none, -1 -> all. So without Sort the 30 are the
  first 30 of `GetBloonsInRange`'s order. Same as `_aoe_rows` / `_aoe_apply` (which relies on `rows_in_range` giving
  the grid order; not re-read here).
- ForcePersists: `CProjectile::FireAt` @0x10041a02e: pierce +0x278 is passed through `CalculatePoppingPower` only
  when it is not -1 and +0x2f0 (ForcePersists) is clear. Same as `spawn_projectile`.

## Dragon's Breath (Projectile, SpreadAngle 30)

`Dragonbreath.weapon`: NumPersists 5, SpreadAngle 30, LimitedDuration 0.4, Forward 185 / CutOff 25,
TerminateOnCutOffEnd false.

- `CProjectile::FireAt` @0x10041a02e, with SpreadAngle (+0x2b0 set): one MINSTD step of the **user tower's** RNG
  (tower +0x330); angle = GetAngleFromVector2(direction +0x2d4) + (-0.5 * s) + r / (2147483600.0 / s) (float32);
  direction = GetVector2FromAngle(angle, 1). A second tower-RNG step (+0x2bd) is the cosmetic sprite rotation.
  Same as `spawn_projectile` (spread before the cosmetic draw).
- Lifetime 0.4 s and pierce 5: not re-read (generic projectile code: the `ida-proj` audit).

## Whirlwind (MoveToPath)

`Whirlwind.weapon`: Projectile NumPersists 30, Radius 30, Damage Piercing 0 + StatusEffect MoveToPath.

- `CApplyStatusEffectTask::Apply` @0x100395b16, type 0x10: one user-tower MINSTD step u; nothing when
  PercentageChance (+0x214) < u; else `CMoveToPathStatusEffect(0x43, (0.6, 0.9), 2, 0.0)`. TempestTornado (0x20):
  range (0.4, 0.7). Same.
- `CMoveToPathStatusEffect` ctor @0x1001e25a8: mask +0x98, range +0x9c, draw layer +0x90, speed +0xa4, status +0x10
  = 1 (blocks the bloon's own movement in `CBloon::Process`).
- `Apply` @0x1001e26da: first time (+0x8c clear): pos = bloon position, `SelectTargetLocation` @0x1001e2754
  (u from the tower RNG; distance = lerp(min, max, u) * distance, written at once; target = path position there;
  dir = normalize(target - pos)) and `RemoveStatusEffect(mask 0x43)`. Every time: draw layer swap, SetXY(pos).
  **The sim removed the mask on every Apply, also on a pop child's copy (initialised), which drops the child's
  copied Ice / Glue / Stun: fixed (commit a831513f).** TempestTornado uses the same Apply / Process / Remove
  (vtable @0x100bf7938).
- `Process` @0x1001e28fe: speed 0 -> speed = `GetBloonSpeed` but this tick moves with 0; pos += dir * speed * dt;
  dot(target - pos, dir) <= 0 -> SetXY(target), expired. Same as `_mtp_process`.
- `Remove` @0x1001e29ba: draw layer restored (not popped); +0x2fa = +0x2fb = 0. Same.
- `GetCopy` @0x1001e285e: range not copied, pos/target/dir/init/mask/user tower copied. Same as `_mtp_copy`.

## The range search (`CBloonManager::GetBloonsInRange` @0x100108af6, grid `RebuildGrid` @0x10010c1f0)

- Grid: 24 x 16 cells of (int(screenW / 24), int(screenH / 16)) world px; rebuilt at the end of
  `CBloonManager::Process`. Bloons are appended to their cell's lists in bloon-vector order; a bloon whose
  `GetRadius` > min(cell w, cell h) goes to one overflow list instead. Each by-distance list is then sorted by
  `BloonCompare_DistanceThenStrength` (boost intrusive list sort, stable: ties keep vector order).
- Query: columns clamp(floor((x - r) / w) - 1, 0, 23) .. clamp(floor((x + r) / w) + 1, 0, 23), x outer; rows
  likewise (0..15), y inner; each cell's by-distance list in order; then the overflow list. A bloon is listed when
  not popped (+0x2fc), not locked (+0x2f8), active (+0x2f9), (r + GetHitAddon)^2 >= dx^2 + dy^2 (float32, world
  positions) and the manager's current filter (+0x48) accepts it.
- So the order is not by spawn, id or distance from the centre: cell column, then cell row, then distance to the
  path end and strength within the cell. A Fireball's 30 (no Sort) are the first 30 in that order.
- Sim `targeting.build_grid` / `rows_in_range` (cpp `ccore.cpp` `build_grid` / `target_scan`): the same keys
  (x-major cell, overflow last), within a cell lexsort(distance to end, -RBE, row): the same order. Difference:
  `rows_in_range` walks every cell, not the window; a bloon outside the window can be in range only if it moved
  more than one cell between the rebuild and the query (the cell is the rebuild's). Not changed (see Doubts).

## Base bolt, Intense Magic, Monkey Sense, Summon Phoenix

- `MonkeyApprentice.weapon`: Projectile NumPersists 3, Forward 560 / CutOff 240, Damage Plasma 1, no ForcePersists.
  Intense Magic: TaskUpgrade SelectByType Projectile, Adjust NumPersists 6 (adds: 9), sprite Replace; the sim's
  upgrade arithmetic (`data/upgrades.py`, Adjust adds) gives 9. At fire, `CProjectile::FireAt` @0x10041a02e passes
  pierce (+0x278) through `CModifierStack::CalculatePoppingPower` (the pierce modifiers) unless it is -1 or
  ForcePersists (+0x2f0) is set; ForcePersists keeps the file value with no modifier (Fireball). Same as
  `spawn_projectile`.
- Monkey Sense: TowerUpgrade Replace CanTargetCamo true (tower level). A task's camo test is
  `CWeaponTask::CanHitCamo` @0x100498e8e = task +0x1c8; where +0x1c8 is written from the tower was not traced in
  this pass (the sim: `weapon_camo`).
- Summon Phoenix: `SummonPhoenix.weapon` = LaunchAircraft + two Effects: the aircraft audit
  (`docs/simulator/ida/aircraft.md`).

## Not done in this pass

Dragon's Breath lifetime (generic projectile code: `ida-proj`), the writer of task +0x1c8 (Monkey Sense through to
the tasks).

## Doubts

- `rows_in_range` lists in-range bloons from every cell; the game only from the window around the query, by the
  cells of the last rebuild. They differ only for a bloon moved more than one cell (about 40 px) after the rebuild
  and before the query in the same tick (a Bloonchipper pull moves about 7 px per tick).
