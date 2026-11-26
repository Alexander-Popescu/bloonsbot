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

## Not done in this pass

The base bolt's pierce and Intense Magic +6 (upgrade arithmetic), Monkey Sense camo, Dragon's Breath lifetime.
