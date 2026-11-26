# Port P7: towers, weapons and tasks against the decompile (continues `port_p5.md`)

Decompiles: `tools/ida_run.py --db portP7 decomp <addr>...` (`game_data/ida/out_portP7/`). Data evidence:
`tools/data_keys.py <folder> KEY...`; recorded towers: `tools/tower_use.py` (DartMonkey 2/4 = Super Monkey Fan Club,
8 final towers in the 35 records). "Equal" = the sim produces the same game state for every value the 6.24 data holds.

## Weapon slot overrides (ActiveWeapon), TowerMinPath, NumPersists (ported into both engines)

- CTowerStatModifier::CalculateWeaponSlotEnabled @0x1002b6b3e: no slot or no weapon in it -> false; else the first
  entry of the (slot, bool) vector +0xe8 naming the slot gives the value, else the input. CModifierStack::
  CalculateWeaponSlotEnabled @0x1002b7f1a: x = the slot's active byte (+0x10), then every active modifier in level /
  id order. CBaseTower::Process @0x1002b2658 stores it in the weapon's +0x48 before each ProcessWeapon (both the
  FiringSequence branch and the plain slot loop); CBaseTower::GetDrawTargetRange @0x1002b373a (UseDefaultRangeCircle ->
  Mod.TargetRange(DefaultRangeSize), else the largest Mod.TargetRange of an enabled, non-ManuallyFired, ShowRange
  weapon: equal to `weapons.draw_target_range`) and CManualWeaponManager::
  HasWeaponAbilityAvailable (0x10035820b) call it directly. CTowerFactory::ReadTowerModifier @0x1000a064a reads
  `ActiveWeapon` as a list of [int, bool] pairs (ReadFromArray<int> 0, <bool> 1).
  Sim before: the slot byte `WeaponState.enabled` was read where the game reads +0x48, and no code read ActiveWeapon,
  so Super Monkey Fan Club (DartMonkey/SuperMonkeyFanClub.weapon, ActiveWeapon [[0, false], [1, true], [2, true]])
  left the dart monkeys on their dart weapon. Now `engine/modifiers.slot_enabled` / `fs_modifiers.cpp slot_enabled`,
  read by `weapons._process_weapon` (cooldown end and IDLE), `_fire_on_round_start`, `draw_target_range`,
  `towers.run_weapon_slots` (sequence advance), `abilities.ability_ready`; C++ `fs_weapons.cpp process_weapon_inner` /
  `fire_on_round_start`, `fs_projectiles.cpp draw_target_range`, `fs_towers.cpp run_weapon_slots`, `fs_actions.cpp
  ability_ready_c`. `parse_modifier_values` keeps ActiveWeapon / EnabledSubtasks whole (`LIST_KEYS`). The
  FiresOnRoundEnd handler and CRestoreAmmoTask read the stored +0x48 of the last Process; the sim evaluates the stack
  at the read (the same unless the stack changed since that tower's Process; no ActiveWeapon modifier reaches a
  FiresOnRoundEnd or RestoreAmmo tower in 6.24 data).
- CWeaponFactory::CreateFilterTerms @0x1000af424: TowerType and BloonType (term 1, flag set), StatusEffect (term 2),
  StatusImmunity (term 4), DamageImmunity (term 8), TowerMinPath (term 2, mask CreateUpgradeLevelMaskForMinUpgrades
  @0x1002b649e of [a, b]: bits `1 << (j + 5 i)` for i >= a, j >= b, both <= 4); every term goes to the second term
  list with the include (0) / exclude (1) mode. CTargetingFilter::Filter @0x1001609ae: first list = exact-match
  excludes (none from CreateFilterTerms); second list: include passes when `GetFlags & flags != 0`, exclude when it is
  0, all must pass. CTowerTargetingFilter::GetFlags @0x100160810: term 1 the tower type (+0x118), term 2
  CreateUpgradeLevelMask @0x1002b648c `1 << (l2 + 5 l1)` of the path levels (+0x190, +0x1a0), else 0. Copy ctor
  @0x100399c94 (both term vectors copied). Sim before: `_tower_filter_ok` / `filter_ok` read only TowerType, so Fan Club
  also reached 3/x and 4/x dart monkeys (Exclude TowerMinPath [3, 0]). Now `modifiers._tower_filter_ok(flt, type,
  levels)` with `min_path_mask` / `tower_levels`, `fs_modifiers.cpp filter_ok` (+ `tower_filter_from` parses
  TowerMinPath into `TowerFilter.mp_inc / mp_exc`); every caller with a tower passes its levels.
- NumPersists of a TowerModifier: ctor @0x100397ec6 sets +0x244 = -1, ReadJSON @0x1003984c2 reads it IfExists.
  AddModifier @0x100398be8 returns at once when +0x244 is 0; after the add, only with its flag, it fires the sub-tasks,
  sends CTowerModifierApplied and then decrements while > 0. FireAt, HandleEvent(CTowerSpawnedEvent) @0x10039931e and
  HandleEvent(CTowerModifierApplied) @0x100399848 pass true; HandleEvent(CTowerMovedEvent) @0x100399746 passes the
  event's +0x10, which `tower_placement::move_tower` @0x10053a031 sets to 0. Sim before: the moved add sent
  CTowerModifierApplied (`on_stack_changed`); now `_add_to_tower(..., flag=False)` / `add_to_tower(..., false)` adds
  only. FireAt @0x100399e68: the user tower first (ApplyToUserTower), then each tower in range plus
  its +0x128 aircraft, breaking when +0x244 reaches 0. Copy ctor @0x10039a59e copies it. Sim before: no count (Fan Club
  reached every dart monkey instead of 7). Now `TowerModifierTask.persists` (`modifiers._add_to_tower`) and
  `ModTask.persists` (`fs_modifiers.cpp add_to_tower`), the task pack carries it (ABI 23). 6.24 data: SuperMonkeyFanClub
  7, EvilTemple 10, DoubleRange 10; every other TowerModifier leaves -1.
- EnabledSubtasks (CTowerStatModifier::CalculateSubtaskEnabled @0x1002b6bb0, SetSubtaskEnabled @0x1002b672e,
  HasEnabledSubTasksModifiers @0x1002b84ac / CModifierStack @0x1002b842a, HasDisabledSubTasksModifiers @0x1002b8546 /
  CModifierStack @0x1002b84c4, tSubtaskAttr ctor @0x1000a7942 / operator== @0x1002b8ede): not reachable in 6.24 data.
  The only file is SuperMonkey/EvilTemple.weapon, the Temple upgrade's slot 8; SuperMonkey.tower ActiveWeaponSlots[8]
  is false, CSacrificeTask::EnableWeapons enables slots 7, 10 + 5c + k and 18 only (`special.sacrifice_enable_weapons`),
  and the only ActiveWeapon modifier (Fan Club) filters TowerType DartMonkey, so slot 8 never fires.

## The Arc target mode (ported into both engines)

- CBaseTower::FindTarget @0x1002b338c, mode 256 (Arc): GetBloonsInRange(point, range); v = DegToRad(f32(rot +0xbc -
  90)); best = f32(Mod.WeaponTargetingArc(f32(+0xd8 + +0xd8)) * 0.5f) with +0xd8 = f32(TargetingArc) * 0.5f
  (CWeaponFactory::Create), so best = f32(TargetingArc) * 0.5f (no 6.24 Modifier sets WeaponTargetingArc); per bloon in
  scan order a = f32(atan2(f32(by - y), f32(bx - x))), + 6.2831855f when < 0, d = f32(a - v), d > pi -> fmodf(d + pi,
  2pi) - pi, d < -pi -> fmodf(d - pi, 2pi) + pi; the bloon is taken when best > |d| (best = |d|), so the first of equal
  ones. Sim before: atan2(dx, -dy) against the heading in float64 and `arc / 2.0` in float64. Now float32 as the game:
  `engine/targeting.find_target` (Arc branch), `fs_targeting.cpp` (mode Arc); v = f32(heading - pi/2) is the float
  DegToRad value (`aircraft.heading_from_rotation` adds pi/2 to it in float64). Only AcePlane/MonkeyAceStrafe.weapon
  uses Arc (TargetingArc 1.1780972450625). The other modes: First 1, Last 2, Close 4 / 16, Strong 8 -> the
  CBloonManager getters; 3, 5, 6, 7 -> no target; 32, 64, 128 -> GetFirstBloon() of the field (already in
  `targeting.GLOBAL_MODES`).
