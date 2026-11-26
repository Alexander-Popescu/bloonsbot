# Port P5: towers, weapons and tasks against the decompile (continues `port_p3.md`)

Decompiles: `tools/ida_run.py --db portP5 decomp <addr>...` (`game_data/ida/out_portP5/`, `out_portP5b/` after the
first copy broke); CWeaponFactory::ReadTask @0x1000b0c72 from `out_portA/0x10009f5e0.c` (case per task type). Data
evidence: `tools/data_keys.py <folder> KEY...`. "Equal" = the sim produces the same game state for every value the
6.24 data holds. Read = the key is required (`JSON_PropertyReader::Read`), IfExists = optional (the ctor value stays).

## The bot towers' task classes

- CMultiFireTask: ctor @0x1004179e0 (InitialOffset +0x1d8 = 0, AngleIncrement +0x1dc = 0, FireCount +0x1e0 = 0,
  ShotDelay +0x1e4 = -1.0, AimAtTarget +0x1e8 = 1, AcquireTarget +0x1e9 = 0, MarkIDForProjectiles +0x1ea = 0, offset
  vectors +0x208 / +0x220 empty, AimOffsetsAtTarget +0x238 = 0, picked set +0x240 empty); ReadTask case 1: AngleIncrement,
  InitialOffset, FireCount Read, the rest IfExists. Every MultiFire in the 6.24 data (38 files) sets the three Read keys,
  so the sim defaults (FireCount 1) are never used; ShotDelay -1 and the sim's 0 both mean "no delay" (`delay > 0`).
  Copy ctor @0x100418638 and Clone @0x100417bba (copy, movement cloned; the picked set starts empty),
  GetTargetPointer @0x10041862a (+0x1f8). FindTarget @0x100418342: a CBloonTargetingFilter copied from the weapon's
  filter (weapon +0x1a8: TargetingFilter terms and the 0x40 IsUnderground exclude) plus one term per bloon already in the
  picked set; `GetClosestBloon(task position, Mod.TargetRange(weapon +0x18c))` under it. Sim
  `engine/tasks/core.py _acquire` / `fs_tasks.cpp acquire_target`: rows_in_range (camo, underground) + Close, picked
  ids removed. The only AcquireTarget user is DartlingGun/RocketStormRockets.weapon (no TargetingFilter, no Offsets).
  Equal.
- CChainWeaponTask: ctors @0x1003a0aee / @0x1003a0b96 (NumPersists +0x208, NumJumps +0x20c, CutOffDistance +0x210 = 0;
  +0x228 = 0.5, state +0x22c = 0); ReadTask case 0xC: NumPersists, NumJumps Read int, CutOffDistance Read float with the
  0.625 scale (`data/units.py` TASK_SCALED_KEYS ChainTasks). The four ChainTasks files set all three. Copy ctor
  @0x1003a1a64 (node and line lists, lit vector, sub-task vector copied), Clone @0x1003a19a0 (+0x22c = 0: a new chain
  starts in state 0, sim `ChainState.state = 0`), LitListContains @0x1003a0d7e (bloon id +0x1d8 in the lit vector +0x238:
  sim `bid in st.lit`), Terminate @0x1003a18e6 (+0xf0 = 1: `st.alive = False`). Equal.
- CApplyStatusEffectTask: ctor @0x10039594e (forwards to @0x1003957c4), copy ctor @0x100397412 (field copy, filter
  vectors copied), Clone @0x100396d52. FireAt @0x100395984: time +0x1e8 `<= 0` -> Duration +0x1f8; ApplyOnSpawn
  (+0x2a8) subscribes to CBloonSpawnedEvent; TargetAll (+0x2a9): GetBloonsInRange(point, Mod.TargetRange(weapon
  +0x18c)) under the task filter +0x260, else Apply(bloon); neither ApplyForDuration (+0x2aa) nor ApplyOnSpawn ->
  Terminate. Process @0x100395958: `time <= 0` -> Terminate, else `time -= dt`. HandleEvent(CBloonSpawnedEvent)
  @0x100396bac: filter, then a sent bloon needs +0x299 (ApplyToPlayerSent), a natural one +0x298 (ApplyToNatural).
  TimeRemaining @0x100396b94: sets the time only with +0x1fc. Sim `engine/tasks/powers_tower.py` fire_status_effect /
  live kind / `_on_spawn`, `special.py` TimeRemaining note, `fs_powers.cpp` TT_PW_STATUS. Equal.
- CTimerFireTask: ctor @0x1004976d4 (TimeDelay +0x1f0 = 1.0, InitialTime +0x1f4 = 0, target +0x200, NumLoops +0x21c =
  0, loop count +0x220 = 0, Loops +0x218 = 0) and @0x1004977c0; ReadTask case 7: TimeDelay Read; InitialTime IfExists,
  absent -> = TimeDelay; Loops, NumLoops IfExists (present -> the count +0x220 = NumLoops); SpriteList /
  CompoundSprite visual. Copy ctor @0x1004977ca / @0x10049798c (TimeDelay and the countdown +0x1f4 copied, the
  direction and target zeroed, sprite rebuilt), Clone @0x100497e0c (Loops, NumLoops and the count = NumLoops),
  FireAt @0x100497a58 (SetXY, direction +0x1f8, then Process with dt 0), GetTargetPointer @0x100497e6a (+0x200). Sim
  `engine/tasks/core.py timer_fire` / `_timerfire_step`, `fs_tasks.cpp timerfire_step`: remaining = InitialTime or
  TimeDelay, Process(0) at FireAt, loops = NumLoops when Loops. Equal.
- CCollectableTask: ctors @0x1003b5906 / @0x1003b5c56 (forwarders), @0x1003b5c60 (copy with a compound sprite) and
  @0x1003b5e0e / @0x1003b5f90 (copy): every crypt field, Bank, LimitHealth, AutoCollect, the uncollected byte +0x274,
  GivesCashWhenExpired, BonusMultiplierForManualCollection, ClickOnly copied, LoopAnimation +0x27c = 0; Clone
  @0x1003b6116 (+0x275, +0x278, +0x27c from the source, movement cloned). ReadTask case 0xD: MoneyRange,
  MoneyRangeIncreasePerRound, LivesRange, MoneyMultiplier, LivesMultiplier, Duration, CollectionRadius, Bank,
  LimitHealth, AutoCollect, ClickOnly, GivesCashWhenExpired, BonusMultiplierForManualCollection, LoopAnimation, all
  IfExists. GetLives @0x1003b69ba: `f32(f32((float)lives * LivesMultiplier) * rules +0xcc)` (sim
  `collectables.collected_lives`, `fs_collectables.cpp` CGiveLivesEvent). Equal.
  CheckForCollection @0x1003b68a6 (touch within CollectionRadius and +0x274 -> Collect): no caller (`xrefs` empty, not a
  vtable entry of CCollectableTask, Process @0x1003b67f8 calls only Collect): not reachable.
- CCollectCollectableTask: Clone @0x1003b7846 (field copy, movement cloned), Terminate @0x1003b7f6a (+0xf0 = 1, target
  +0x1d8 = 0). Sim `collectables.HoverCollectState` / `process_hover_collect`. Equal.
- CRandomFireTask: ctor @0x10041be56 (Range +0x1f4 = 10.0, MinimumRange +0x1f8 = 0, wait range +0x1fc / +0x200 = 0,
  +0x210 = 1), Clone @0x10041c608 (fields +0x1d8..+0x224 copied), GetTargetPointer @0x10041c69a (+0x1d8). ReadTask
  case 6: Range Read with the 0.625 scale (TASK_SCALED_KEYS RandomFire). Equal.
- CIncomeChangeTask: ctor @0x10062defa / @0x10062dfcc (MoneyRange (0, 0), MoneyMultiplier 1.0, MoneyPerRound 0, +0x210
  = 0, CopyCap 10000.0), Clone @0x10062e7d2 (copies), CalculateIncomeChange @0x10062e2f6: `x * rules +0xec`
  (BonusIncomeMul; sim `special.income_change`, `powers_economy`). Equal.
- CLaunchAircraftTask: ctor @0x1003e4772 (MaxAircraft +0x224 = -1), Clone @0x1003e48a4 (Aircraft name, flags, path
  ranges copied), GeneratePathNode @0x1003e509e: per Path entry two user-tower MINSTD draws, `u = f32(state) *
  4.6566129e-10`, `x = lerp(x0, x1, u1)`, `y = lerp(y0, y1, u2)`, then `f32(f32(x * (xmax - xmin)) + xmin)` (rect
  +0x68..+0x74 of game +0x1e0); sim `engine/aircraft.launch` (`fs_aircraft.cpp` the Path loop). FireSubTasks
  @0x1003e4fba (ConstructSubTasks, each fired at FireAt's point): no LaunchAircraft in the 6.24 data has sub-tasks
  (SummonPhoenix, MonkeyBuccaneerAircraft, SupplyDrop). Equal.
- CAircraftManager: ctors @0x100101556 / @0x100101db2 (a CTowerManager plus the flight-path graph), Add
  @0x100101dfe (CTowerManager::Add, which sends CTowerSpawnedEvent, then SetMovementTarget(position + (0, -15))),
  AddTowerBeingPlaced @0x100101e40 (the same for a placement preview), AddAllAircraftBeingPlaced @0x100101e82, Clear
  @0x100101dbc (RemoveAircraft per aircraft), CreateFlightPaths @0x100101fde, FindDanglingPointer @0x100102022 (a
  Pursuit aircraft drops a popped bloon target). Sim `engine/aircraft.launch` / `subtowers.spawn_aircraft`
  (`MOVE_TARGET_OFFSET_Y`), `fs_aircraft.cpp`. Equal.
- CTextEffectTask: not gameplay (text drawing; `COSMETIC_TYPES`): ctors @0x100489336 / @0x100489386 / @0x10048950a,
  Clone @0x1004895f0, Load @0x1004897e6, ParseString @0x100489646, UpdateText @0x100489a24 (string, sprite text),
  FireAt @0x100489774 (SetXY, the movement's OnWeaponFired), Process @0x100489916 (the movement only),
  TimeRemaining @0x1004897bc (the shown number); no sub-tasks, no field another object reads.

## CApplyTowerModifierTask: the tower event handlers (ported into both engines)

ReadJSON @0x1003984c2 (keys -> fields): Range (0.625 scale) +0x24c else Area +0x250 (+0x258 = 1), PriorityLevel
+0x390, TerminateOnUserUpgrade +0x259, TerminateOnUserTargetChange +0x25a, Duration +0x228, RoundDuration +0x230,
ApplyToUserTower +0x248, NumPersists +0x244, ModifyNewlySpawnedTowers +0x249, ModifyMovingTowers +0x24a,
TargetIsWeaponTaskOrigin +0x3e9, CanApplyToUserTower +0x3ea, ReplacesPriorityLevel +0x3eb, Stackable +0x3ec,
TaskPersistsWithDuration +0x3ed. FireAt @0x100399e68 subscribes CTowerModifierApplied first, then
CTowerUpgradedEvent (+0x259), CTowerSpawnedEvent (+0x249), CTowerMovedEvent (+0x24a), CTowerRemovedEvent and
CWeaponTasksTerminatedEvent always, all before its AddModifier calls (so the sim adds the task to the field before its
first AddModifier); +0x3f0 = Mod.TargetRange(Range)
of the task's stack copy, +0x3f4 = the fire point. AddModifier @0x100398be8: nothing when NumPersists is 0; level 0
(aura) -> map entry + recombine flags; else RemoveModifiersAtPriority when ReplacesPriorityLevel or not Stackable,
CModifierStack::AddModifier, map entry; with the flag: FireSubTasks at the tower, CTowerModifierApplied (stack only),
NumPersists - 1 when > 0. Process @0x10039a3c4 tests Duration, RoundDuration, TerminateOnUserTargetChange and the
source's IsFunctionallyEnabled; it has no new-tower re-test.

Sim before: new towers were picked up at the task's next Process (`seen` list, candidates without aircraft, an
aircraft filtered by its parent's type), a removed source ended the task at its next Process, moved towers reached
only power tasks, and a moving power modifier picked up any aircraft in range each Process; the range re-test on a
CTowerModifierApplied of the user tower did not exist. Now (`engine/modifiers.py`, `fs_modifiers.cpp`):

- HandleEvent(CTowerSpawnedEvent) @0x10039931e -> `on_tower_spawned`, called where a tower enters the field
  (`engine/towers.create_tower`; `fs_actions.cpp create_tower`, `fs_aircraft.cpp` list and launched aircraft,
  `fs_subtowers.cpp` sentries), never for a power tower (CTowerManager::Add @0x10016c9da +0x33c): alive task, the new
  tower is not its user tower, the user tower functionally enabled (or none); IsInRange at the new tower, an aircraft
  at its parent (+0x428); the filter on the new tower itself; RemoveModifiers + AddModifier. Village auras (level 0)
  stay geometric (`combine_auras`; a new tower starts dirty).
- HandleEvent(CTowerMovedEvent) @0x100399746 -> `on_tower_moved` for every task with ModifyMovingTowers (power and
  tower tasks): in range and passing the filter -> AddModifier when the tower is not in the map, else RemoveModifiers.
  The senders: `tower_placement::move_tower` @0x10053a031 (0x10053a149, the tower being placed: the sim calls it once
  for the placed tower, `match._do_place`, `fs_actions.cpp do_place`) and `CAircraft::UpdateMotion` @0x10029e2dc only
  in the RedeployTower mode (0x10029e8f9, the carried tower at the drop; RedeployTower is not modelled). A flying
  aircraft sends no CTowerMovedEvent: the per-Process aircraft pick-up of moving power modifiers is removed
  (`powers_sabotage.on_modifier_task_process`, `fs_modifiers.cpp on_modifier_task_process`).
- HandleEvent(CTowerRemovedEvent) @0x100399660 -> `on_tower_removed`, called by `remove_tower` (both engines) right
  after the tower leaves the field: the user tower removed -> RemoveAllModifiers + Terminate (TaskPersistsWithDuration:
  set only by power tasks in 6.24 data, which have no user tower in the sim); the removed tower leaves the map; an
  emptied map with TargetIsWeaponTaskOrigin (6.24: Overclock) -> RemoveAllModifiers + Terminate.
- HandleEvent(CTowerModifierApplied) @0x100399848 -> `on_stack_changed`, called by every AddModifier and per tower by
  RemoveModifiers / RemoveAllModifiers of a stack modifier (`_add_to_tower`, `_remove_from_tower`,
  `end_modifier_task`, the disabled-source removal): for each alive non-aura task of that user tower (enabled), the
  old modified range (+0x3f0, `range_now`) against the new one; larger -> CTowerManager::GetTowersInRange (tower
  manager only, no aircraft, strict `d^2 < r^2`) under the filter, AddModifier to each tower not the user tower and
  not in the map; smaller -> RemoveModifiers from each tower in the map no longer IsInRange (at its own position).
  IsInRange @0x1003993b4 now reads `range_now` (the task's stack copy) everywhere.

Not reachable in 6.24 data, so not modelled: the grow branch's centre is +0x3f4 (the fire point), the sim uses the
task point; when FireAt's own ApplyToUserTower AddModifier changes the user tower's TargetRange (+0x3f4 not yet set,
FireAt's second GetTowersInRange with the new range): the only such task with a non-zero Range is
BombTower/DoubleRange.weapon in slot 2, which `ActiveWeaponSlots` leaves inactive and no upgrade enables (EvilTemple
has Range 0); NumPersists (DoubleRange / EvilTemple only, both 10 with ApplyToUserTower); Area (no file).
HandleEvent(CWeaponTasksTerminatedEvent) @0x100399dd4 (drops terminated tasks from the sub-task list +0x400) and
FireSubTasks @0x100398f36 (+0x3e8) and Terminate @0x10039a506 (+0xf0 = 1; with Stackable false it also terminates the
sub-tasks): no TowerModifier of the 6.24 data has sub-tasks, so Terminate is `alive = False`.

## CTowerStatModifier and CModifierStack

- CTowerStatModifier ctor @0x1002b64fa / @0x1002b65b0: active +0x8 = 1, every (a, b) pair (1, 0), target mode +0xb0 =
  0, the flag overrides off (IsEnabled +0xd0 override 0 / value 1). The per-stat calcs are `f32(f32(x * a) + b)` on the
  float32 fields: Cost @0x1002b690c (+0x20), TargetRange @0x1002b6920, FireDelay @0x1002b6934, Cooldown @0x1002b6948,
  CashPerPop @0x1002b6a48, AbilityCooldown @0x1002b695c, ProjectileLifetime @0x1002b6970, ProjectileCutOff
  @0x1002b6984, StatusDuration @0x1002b6998, StatusSpeedScale @0x1002b69ac, WeaponTargetingArc @0x1002b69c0,
  AircraftSpeed @0x1002b69da, ProjectileSpeed @0x1002b69f4, PlacementWidth @0x1002b6c94, PlacementHeight
  @0x1002b6cae; the integer ones truncate the float result: PoppingPower @0x1002b6a0e, MotionCurveLoops
  @0x1002b6a5c, FireCount @0x1002b6a7c and CollectableMoney @0x1002b6cc8 (x converted from int first); TargetMode
  @0x1002b6a9e: the modifier's mode when non-zero, else x; the flags `value if override else x`: CanPopAllBloons
  @0x1002b6ace, IsEnabled @0x1002b6cea, IsFunctionallyEnabled @0x1002b6d08.
- CModifierStack: ctor @0x1002b6d26 (empty level vector), SetUserTower @0x1002b6d62, SubscribeToEvents @0x1002b6d6c
  (CTowerRemovedEvent / CTowerSpawnedEvent -> HandleEvent @0x1002b8592 / @0x1002b8648: UpdateActivity on every
  modifier, which ActiveTowerRequirement drives and no 6.24 file sets, so every modifier stays active),
  IsPriorityLevelEmpty @0x1002b6f1e, RemoveModifier @0x1002b6f58 (the (level, id) node), RemoveAllModifiers
  @0x1002b7020, RemoveModifiersAtPriority @0x1002b705c (the level's map cleared). The Calculate* walk the levels in
  order and each level's map in id (insertion) order, applying an active modifier's calc: AbilityCooldown
  @0x1002b7300, ProjectileLifetime @0x1002b7394, ProjectileCutOff @0x1002b7428, StatusDuration @0x1002b74c6,
  StatusSpeedScale @0x1002b7564, WeaponTargetingArc @0x1002b7602, AircraftSpeed @0x1002b76a0, CashPerPop
  @0x1002b77dc, PlacementWidth @0x1002b80e2, PlacementHeight @0x1002b8180 (float, as above), MotionCurveLoops
  @0x1002b79dc (int truncation per step), TargetMode @0x1002b7b3e (the last non-zero mode), IsEnabled @0x1002b82ce and
  IsFunctionallyEnabled @0x1002b837c (override / value bytes). Sim `engine/modifiers.apply_stack` / `apply_flag`
  (`_insert`: level, insertion id order), `fs_modifiers.cpp apply_stack`.
  Changed: the sim multiplied by the JSON double of a and added the double of b; the game's a and b are float32
  (`CTowerFactory::ReadTowerModifier`, `Read<float>`), so `x * a` differed in the last bit for pairs such as 0.833333
  or 1.17647. Now `f32(a)`, `f32(b)` in `modifiers.apply_stack` / `_changes_stat` and `fs_modifiers.cpp apply_stack` /
  `changes_stat` (the purchase price, `match.tower_price` / `fs_actions.cpp tower_price`, already did). No 6.24
  Modifier sets MotionCurveLoops, TargetMode, IsEnabled, AircraftSpeed, the placement sizes, StatusDuration /
  StatusSpeedScale or WeaponTargetingArc.

## Not done (found in this pass, not modelled)

- The `ActiveWeapon` (weapon slot overrides, CModifierStack::CalculateWeaponSlotEnabled @0x1002b7f1a /
  CTowerStatModifier::CalculateWeaponSlotEnabled @0x1002b6b3e) and `EnabledSubtasks` (CalculateSubtaskEnabled
  @0x1002b6bb0, HasEnabledSubTasksModifiers @0x1002b842a / @0x1002b84ac, HasDisabledSubTasksModifiers @0x1002b84c4 /
  @0x1002b8546) Modifier keys: no sim code reads them. 6.24 data: DartMonkey/SuperMonkeyFanClub.weapon (`ActiveWeapon`
  [[0, false], [1, true], [2, true]]: the affected dart monkeys switch weapons for 15 s) and SuperMonkey/EvilTemple.weapon
  (`EnabledSubtasks`).
- The TowerModifier TargetingFilter key `TowerMinPath` (SuperMonkeyFanClub: Exclude [3, 0]): `_tower_filter_ok` /
  `filter_ok` read only TowerType.
- NumPersists of a TowerModifier (AddModifier stops at 0): SuperMonkeyFanClub 7, EvilTemple 10, DoubleRange 10.
