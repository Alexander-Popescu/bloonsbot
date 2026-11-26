# Port A: tower, weapon, task, task-manager and projectile functions against the decompile

Decompiles: `tools/ida_run.py --db portA decomp <addr>...` (`game_data/ida/out_portA/0x1002b1030.c`, `0x10036db48.c`,
`0x1001713d8.c`). Every function below was read whole. "Equal" = the sim function named in `ledger.tsv` produces the
same gameplay state; no engine code was changed in this pass.

## CBaseTower

- @0x1002b1030 ctor (875): `CBasePositionableObject` base; refcount +0x10c = 1; id +0x110 = ++s_uiIDPool; target mode
  +0x244 = 0x200 (replaced by the factory); +0x16c = 35.0f; +0x218/+0x21c = (20.0, 0.0); manual target +0x264 =
  (screen w, h) * 0.5 (0x3f000000 pair @0x100b0da70); previous target +0x26c = (-1, -1); upgrade counters "BT_UL0" /
  "BT_UL1" = 0; hover scale +0x338 = 1.05f; modifier stack bound to the tower. Sim `create_tower`: target mode from the
  data, manual target set only for ManualActive / ManualPassive towers (the only readers). Equal for the modelled fields.
- @0x1002b1534: thunk to the ctor. Equal.
- @0x1002b1e14 Init (188): with system pointers: CBloonEscapedEvent observer when +0x2e8 list non-empty, CTowerMovedEvent
  observer; type +0x118 == 0x8000: previous target = screen * 0.5; RefreshWeaponEnabledState, FirePlacementSequence(false),
  RegisterSpecialAbilities. Equal (`create_tower` -> `_fire_placement_sequence`).
- @0x1002b1f10 RefreshWeaponEnabledState (352): weapon+0x48 = CalculateWeaponSlotEnabled(slot+0x10, index, slot) for every
  slot, or (FiresWeaponsInSequence +0x275) for the slot at each group's current index. CBaseTower::Process writes the same
  flag before each ProcessWeapon, so equal (`_sync_weapons`, `run_weapon_slots`).
- @0x1002b41b6 IncrementUpgradeLevel (213): path a2 <= 7: crypt counter +0x190 + 16*a2 += 1; then the same call and
  UpdateSpriteGraphic for every +0x128 aircraft. Equal for parent-defined aircraft (`apply_upgrade` copies upgrade_seq).
  Doubt: a launched aircraft (`flags["launched"]`) keeps its own upgrade_seq in the sim; whether it is in the +0x128
  list (AddAircraft) was not checked.
- @0x1002b2430 SetManualTargetPosition (223): a3 == 0 and the point differs -> +0x108 = 1; target = point; SetAngle(f32
  RadToDeg(atan2(double(f32 dy), double(f32 dx)) wrapped with + 6.2831855f) + 90). Equal (`set_manual_target`,
  `angle_from_dir`). The +0x108 flag has no sim field (readers not found).
- @0x1002b1ce0 SetTargetMode (27): +0x244 = mode; a3 -> FirePlacementSequence(true). Equal.
- @0x1002b3fdc AddAircraft (277), @0x1002b40f2 RemoveAircraft (108): push_back / erase-first on +0x128. Equal
  (`children`).
- @0x1002b17fe ClearAircraft (54), @0x1002b45d8 OnRemove (54): every +0x128 aircraft dead flag +0x184 = 1, list
  emptied. Equal (`remove_tower` aircraft children `flags["sold"]`).
- @0x1002b1772 ClearWeapons (138): RemoveWeapon on each slot, then each slot deleted, vector emptied. Equal.
- @0x1000a54b8 AddAvailableTargetMode (264): push_back on +0x248. Equal (resolved AvailableTargetModes).
- Getters / lookups, equal: GetIndexOfSlot @0x1002b251e, GetSlotByWeapon @0x1002b2558, HasWeaponSlot @0x1002b194e,
  HasAbilityWeapons @0x1002b1dcc, GetPopCount @0x1002b460e, SetPopCount @0x10029ff62.
- Not gameplay: AddRef @0x1002b1018 (refcount), HandleEvent(CBloonEscapedEvent) @0x1002b4378 (BloonLeftScreenEvent, UI),
  RegisterSpecialAbilities @0x1002b1d8a (ability list event), SetGameSystemPointers @0x1002b214c (pointer wiring),
  SetHovered @0x1002b44a0 (sprite scale), SetSelected @0x1002b222c, WeaponBecameIdle @0x1002b1a68 (EndAnimation).
- Unfinished:
  - FireCounterReached @0x1002b330c (127): for each slot index in +0x300, a weapon in state 2 gets Fire (vt+0x70) and
    EnterCooldown. CBaseTower::Process calls it only when +0x300 is non-empty and +0x31c >= +0x318, then zeroes +0x31c.
    The sim has no counterpart; the data key that fills +0x300 / +0x318 was not found (no tower JSON key with
    "Counter" / "FireCount").
  - HandleEvent(CTowerMovedEvent) @0x1002b20e4: event tower == this and flag +0x10 -> GeneratePath of every aircraft at
    the tower position. Sim not compared.
  - SetAircraftPosition @0x1002b219c: SetXY on every aircraft. Sim not compared.
  - SetPreviousTargetPosition @0x1002b2510: +0x26c store; no sim field, readers not found.

## CWeapon

- @0x10036c562 ctor (534) / @0x10036c7dc thunk: state +0x60 = 2 (IDLE, the WeaponState default), +0x64 = 0, enabled
  +0x48 = 0 (rewritten before ProcessWeapon), TotalAmmo crypt "W_WTA" = -1, "W_MS" / "W_M" = 0, +0x88 = -1. Equal.
- @0x10036e542 Clone (888): ctor'd copy of the definition fields (state +0x60 / +0x64 from the template, ammo crypts,
  fire-count map +0x148, filters, +0x1a8); StartsOnCooldown (+0x188) -> EnterCooldown. Equal (`_new_weapon`: COOLDOWN,
  timer 0).
- @0x10036db48 AddFireCountModifier (70): `map[period] = modifier` (replaces). Equal (`with_fire_modifiers`; the only
  writer, Temple in `tasks/special.py`, sets one entry).
- @0x10036cdee SetUserTower (121): a3 -> round start / end observers, plus tower spawned / upgraded observers when +0xf9;
  user tower +0x58; +0xf8 = 0. Equal.
- AddTask @0x10036d842 (push_front on +0x70), RemoveTask @0x10036d9c8, GetUserTower @0x10036cedc,
  ClearBloonReferences @0x10036e8d6 (empty): equal.
- Not gameplay: RegisterSpecialAbility @0x10036ce68 (CTowerAddedManualWeaponEvent once per weapon).
- Unfinished: GetTasks @0x10036d88a (tasks of the weapon with type +0x130 == a2, newest first); callers not compared.

## CWeaponTask

- Base virtuals, equal: GetDirection @0x1000f35cc = 1.0, GetTargetPointer @0x1000f35e4 = null, OnCutOffEnd
  @0x1000f35dc, SetDirection @0x100103788, TimeRemaining @0x100103790, Process @0x10062e7cc (empty), Terminate
  @0x100396d90 (+0xf0 = 1).
- ctor @0x1004987a4, CanHitCamo @0x100498e8e (+0x1c8), SetWeapon @0x100498bf8 (+0xd8, +0xe0 = weapon+0x64),
  SetUserTower @0x100498c14 (DecRef old, AddRef new): equal.
- Unfinished (sim not compared): copy ctor @0x1004988f8 (copies the terminated flag, filters, index list, modifier
  snapshot, camo, weapon; SetUserTower), PrepareSubtask @0x100498dcc (child gets the parent's snapshot, camo =
  CalculateCanTargetCamo(parent camo), weapon, user tower), SetParentTask @0x100498c50, HandleEvent
  (CWeaponTasksTerminatedEvent) @0x100498e9a (+0x1c9 set and the parent in the list -> Terminate).

## CWeaponTaskManager

- Add @0x1001713d8: weapon AddTask, then the pending vector while processing (+0x40), else the live list. Remove
  @0x1001714f4: processing -> Terminate (vt+0x1b0); else unlink. ctor @0x100170d38. Equal.
- Not gameplay: Clear @0x100170e18 (teardown), FindDanglingPointer @0x100171676 (debug), ShowTaskLog @0x100170ec4.
- Unfinished (sim not compared): FindTasksInRange @0x1001716a6 (type == a2, f32 `r*r >= dx*dx + dy*dy`, inclusive),
  FindTasksOfType @0x10017183a, ForceCleanTargets @0x100171620, AddPendingCollectable @0x100171984,
  RemovePendingCollectable @0x100171a72, PrunePendingCollectables @0x10017126e (keys with u16 +2 < round - 2 erased).

## CProjectile

- ctors @0x1004190de / @0x100419356 / @0x1004195fa / @0x100419604: pierce crypt "P_NP" = 0, +0x29c = -1, +0x2f4 = 1,
  SetXY(position), sprite, id = ++s_uiIDPool. Equal for the modelled fields. GetDirection @0x10038e4b2 (+0x2d4),
  GetTargetPointer @0x10038e4c0 (&+0x2e8): equal.
- HandleEvent(CTowerRemovedEvent) @0x100419ecc: TerminateOnTowerRemoved (+0x2a1) and the event tower == user tower
  (+0xe8) -> `Terminate` (vtable +0x1b0 = CProjectile::Terminate @0x10041acea, which runs TasksToProcessOnTerminate).
  Sim `remove_tower` (py `towers.py`, cpp `fs_actions.cpp`) sets `alive = False` without the terminate tasks. Not
  changed: the only data with the flag is `BoomerangThrower/GlaiveLord.weapon` (two orbiting glaives), whose terminate
  task is RestoreAmmo for the removed tower's weapon; no remaining state reads it. Open: a pure port runs `terminate`
  there.
- Unfinished: HandleEvent(CRoundStartedEvent) @0x100419fd2 (counter +0x29c >= 0 and event round >= 2: -1, at 0
  Terminate; the data key of +0x29c not identified; ES §9.4 says RemoveAfterRoundStart is never read), SetDirection
  @0x10038e452 (`v / sqrtf(f32 x*x + y*y)`, length 0 -> `v / (1, 1)`), ConstructTasksAtIndices @0x10041a44e,
  CreateSubtaskFilterFromIndices @0x10041ae1e: sim not compared.

## Second pass

- CProjectile::HandleEvent(CTowerRemovedEvent) @0x100419ecc: changed. `towers.remove_tower` and `fs_actions.cpp
  remove_tower` now terminate a TerminateOnTowerRemoved projectile of the removed tower with
  `projectiles.terminate` / `proj_terminate` (the terminate tasks run), after the scan that gives every projectile of
  the tower its GoneTower.
- CBloonManager::GetStrongestBloon(pos, r) @0x100107fbe (Strong target mode) and BloonCompare_StrengthThenDistance
  @0x100109525, read whole: the RBE-sorted overflow list first (its first passing node is the best, no compare), then
  the window cells (the GetFirstBloon window) x outer, y inner; a node that beats the best (higher RBE; equal RBE:
  smaller live distToEnd) and passes (+0x2fc / +0x2f8 / +0x2f9, `(HitAddon + r)^2 >= d^2`, the filter) becomes the
  best and ends the cell. Changed: the sim took the global maximum over the in-range rows; now
  `targeting.scan_strength_window`, `ccore.cpp target_scan` (code 3 with the keys and window) and `fs_targeting.cpp
  scan_strength_window`.
- CBaseTower::FireCounterReached @0x1002b330c: its fields are read by CTowerFactory::Create (out_portA/0x10009f5e0.c)
  from `SlotsToFireEveryNShots` (+0x300) and `NumberOfShotsToFire` (+0x318); no file in `game_data` has either key:
  not reachable in 6.24 data.
- CProjectile::HandleEvent(CRoundStartedEvent) @0x100419fd2: no key of CWeaponFactory::ReadTask's projectile block
  writes +0x29c (ctor -1): not reachable in 6.24 data.
- `tower+0x186`: CTowerFactory::Create reads it from `FireWeaponAndDestroy` (+0x186); 17 tower files set it, among
  them `TrackPower_RedHotSpikes.tower`. The sim fires a placed power's tasks at activation through a transient tower
  (`match/powers.py _fire_power_tasks`); against the game's ProcessWeapon (+0x186: Fire first) and the removal in
  CBaseTower::Process, the tick and the order among the towers were not compared. Open.

## Third pass

- Red Hot Spikes cast: `CPowerFactory::FirePowerTasks` @0x10012b5aa, read whole with `CreatePowerTowerInstance`
  @0x10012b470. In the call itself: the power tower is built (RNG 48271 for seed 0, position, type, target mode,
  `SetTargetMode(.., true)`), +0x33c = 1, handed to the manager at system pointers +0xf0 (vt+0x10), the power weapon
  gets the system pointers and the tower (`SetUserTower(tower, 0)`, vt+0x50), a target from GetFirst / Last /
  Closest / StrongestBloon for target modes 1 / 2 / 4 / 8 (none for 64 / 128 / 512 or a weapon self mode of those),
  then `Fire` (vt+0x70) at once; with no power weapon, `FirePlacementSequence(false)`. Then the tower's dead flag
  +0x184 = 1. So the weapon fires inside the cast, not in a later ProcessWeapon: `FireWeaponAndDestroy` (+0x186) is
  not on this path (it is the placed-tower path of CBaseTower::ProcessWeapon / Process). The tower is never listed
  (ES §9.4 trace note). Sim `match/powers.py _fire_power_tasks`: tasks run at the cast through a transient tower that
  is not in the tower list, with the 48271 seed. Equal; the cast's frame and the tasks after the tick's phases are the
  trace-verified rule of ES §9.1 / §9.4 (nine uses diff clean). Not changed. Not checked: the manager at +0xf0 (if
  it is the tower manager, the dead tower leaves in its next Process without weapons; no state).
- Bloonchipper spit-out, first frame: `CShredBloon::GetType` @0x1001be27e = 0x800000, `CMoveOnCurveStatusEffect::
  GetType` @0x1001864f4 = 0x1000000. The shred expires in the status walk of `CBloon::Process` @0x100173012
  (ascending bit, Remove before erase), its Remove adds the curve with a higher bit, so the curve's Apply (position
  = Bezier(0), +0x2fa = 1) and its first Process (remaining 0.8 - dt, position Bezier(dt / 0.8)) both run in the same
  tick. `status.tick_statuses` walks the same way (`_shred_remove` -> `_curve_apply`, then `_curve_process` in the
  same walk). Equal.
- Bloonchipper store and regrow: `CBloonManager::UpgradeBloon` @0x10010bd22 constructs a new CBloon, sends
  CBloonUpgradedEvent(old, new), clears the old bloon's statuses and copies them (GetCopy) to the new one. The store
  handles only CBloonPoppedEvent / CBloonLeftStoreEvent / CBloonEscapedEvent (pointer compare), so the old pointer
  stays in the store vector; the shred copy on the new bloon sends its left-store event with the new pointer, which
  matches nothing. `CBloonStore::CanFire` @0x100356196 reads `CBloon::GetType` @0x100172980 (definition at +0x280,
  type at +0x30) through the stale pointer and counts it (Ceramic 3, else 1; > 0xFFF stops firing). The entry leaves
  only when an event carries the same address, i.e. a later bloon allocated at that address pops, leaves a store or
  escapes. Reachable: a stored bloon is unlocked while shredded (ShredBloon::Apply clears +0x2f8 and does not remove
  the Regen bit 0x400), so a regrow bloon can regrow in the store. Sim: the id is dropped (slot freed). Not changed:
  whether the stale entry is lost for good, freed soon, or reads a recycled bloon's type depends on the allocator's
  reuse of the freed CBloon block, which the decompile does not decide. Needs a runtime observation (a regrow bloon
  shredded while it regrows; owner's go).

## Not reached in this pass

CTowerManager (21 rows) and the bot towers' task / status classes: not read.
