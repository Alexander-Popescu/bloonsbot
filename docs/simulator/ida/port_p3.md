# Port P3: towers, weapons and tasks against the decompile

Decompiles: `tools/ida_run.py --db portP3 decomp <addr>...` (`game_data/ida/out_portP3/`; CTowerFactory::Create and
Instantiate from `out_portA/0x10009f5e0.c`). Data evidence: `tools/data_keys.py <folder> KEY...` (which 6.24 files set
a key, and to what). "Equal" = the sim produces the same game state for every value the 6.24 data holds.

## Factories

- CTowerFactory::Create @0x10009a9da (11042), read whole. Keys and where they land: IsAircraft (+0x100; aircraft
  block: InitialFlightMode, absent = 1 FollowPath; TerminateAtEndOfPath, AircraftRadius, AircraftSpeed,
  DefaultFlightPath, AvailableFlightModes), IsAgent, TypeName, NewTower, TargetingMode (Read: required), TargetIsWeaponOrigin
  (Read), Duration (+0x17c, ctor -1.0), DestroyAfterPops, DefaultWeapons (Read), SlotsToFireOnBloonEscape,
  SlotsToFireEveryNShots, SlotsToFireOnDestroyAfterPops, NumberOfShotsToFire, PlayAllAnimationsOnFire,
  CanSpotForTowers (+0x147, ctor 1), CanSwitchHand, ActiveWeaponSlots, LimitedAmount, WeaponOffsets; for a non-aircraft
  Icon, Description, BaseCost (Read<uint>), RankToUnlock, Upgrades, UpgradePrices (Read<int> pairs), icons and
  descriptions (UI), UpgradeGateway (Rank / XP, profile), AircraftList, CanBePlacedInWater / OnLand / OnPath (Read),
  CanBePlacedAnywhere, CanBeOverlapped, CanBePlacedMultipleTimes, UseRadiusPlacement then PlacementRadius only, else
  PlacementW / PlacementH; CanTargetCamo and RotatesToTarget (Read), FireWeaponAndDestroy, FiresWeaponsInSequence,
  FiringSequence (+0x290 groups, +0x2a8 index per group = 0), PlacementFiringSequence, SkipFirstFrameWhenFiring and the
  draw keys, InitialAngle (SetAngle @0x100079f24: +0xbc = value, then FlagDirty), SpriteUpgradeDefinition /
  DefaultSprite. `AvailableTargetModes` is not a .tower key: the list is built here, the base mode pushed when the
  modifier stack changes it, then First / Last / Close / Strong (flags 1 2 4 8, mask 0x116) when the mode is one of
  them, else the mode itself. Sim: `data/towers.parse_tower` + raw reads with the same absent defaults;
  `match.allowed_target_modes` builds the same list (`UnknownsConfig.default_target_modes` = the four). Keys no 6.24
  file sets: DestroyAfterPops, SlotsToFire*, NumberOfShotsToFire, WeaponOffsets, AvailableTargetModes. BaseCost and
  UpgradePrices are integers in every file (sim float of the same value). Equal.
  InitialAngle: only MonkeyBuccaneer (90; Aircraft Carrier upgrade Replace 180 with RotatesToTarget false). The sim
  keeps the tower angle (`flags["rot_game"]`) at 0 until the first RotateToFaceTarget and does not apply the upgrade's
  180. The angle is read by GetLaunchPosition (tower sprite FirePosition) and by weapon sprites with a FirePosition;
  no MonkeyBuccaneer sprite (`TowerSprites/MonkeyBuccaneer*.json`) has a FirePosition and no MonkeyBuccaneer weapon has
  a DefaultSprite: no state reads it in 6.24 data. Not changed.
- CTowerFactory::Instantiate @0x10009f5e0 (1725), read whole: a new CBaseTower (CAircraft for IsAircraft: flight mode,
  terminate flag, radius + speed, default path, flight modes copied) gets the template's fields (+0x186, +0x100, type,
  camo, rotates, duration, DestroyAfterPops, placement flags and sizes, +0x274 / +0x275, firing sequences and their
  index vector, +0x2c0, draw flags, +0x2e8 / +0x300 / +0x318, modifier vectors, IsAgent, target mode, +0x147, +0x146,
  +0x33d); per DefaultWeapons entry with a non-empty name AddWeapon(slot i, active = ActiveWeaponSlots[i] when i <
  its size, else true); AddAircraft per AircraftList entry; SetAngle(template +0xbc). Sim `create_tower`
  (`_sync_weapons` / `_slot_active`: index past the list = active; "" = empty slot). Equal.
- CTowerFactory::AddWeapon @0x10009fd0e (861): weapon = CBaseFactory<SWeaponInfo,CWeapon>::Construct("<folder>/<file>"),
  SetUserTower (vt+0x50) with !factory+0xf1; slot vector grown with empty CWeaponSlots up to the index, the slot's
  active byte (+0x10) = the flag; WeaponOffsets[i] -> weapon +0x4c / +0x50 (no 6.24 file sets WeaponOffsets). Sim
  `upgrades._bin_tower_upgrade` (`set_slot`, active byte reset from ActiveWeaponSlots). Equal.
- CTowerFactory::ApplyWeaponUpgrade @0x1000a50ce (786): the slot list is `SlotIndex` (uint) when present, else
  `SlotIndices`, else [0]; per index, when the filter a5 < 0 or index == a5 and index < the slot count,
  CWeaponFactory::ApplyUpgrade on the slot's weapon. Changed: `upgrades._slot_indices` tested SlotIndices first; now
  SlotIndex first (`bloonsim/data/upgrades.py` `_slot_indices`). The C++ engine takes the resolved specs from Python
  (`fast/static.py`), so the one change covers both engines.
- CUpgradeFactory::Create @0x1000a9e5c (1269): per `Upgrades` entry: Name (Read), TowerUpgrade / WeaponUpgrade (maps),
  IsAircraftUpgrade, TowerUpgrades / WeaponUpgrades (arrays of maps), the four presence bytes at +0xb0; stored by
  `map[Name]` (emplace, then every field assigned), so a later entry with the same Name replaces an earlier one.
  Changed: `data/towers.load_upgrades` kept the first entry of a Name (`setdefault`); now the last.
- CWeaponFactory::Create @0x1000ad25c (4251), read whole: Type (Read, flag), UseBloonStore -> CBloonStore (0x200) else
  CWeapon (0x1b0); TargetRange (Read, scale 0.625), CooldownTime and FireDelayTime (Read, scale 1.0), ManuallyFired,
  RequiresTargetToFire, TaskLimit, AllowFiringOnlyOnRoundStart, SpreadCooldownOverRound, TotalAmmo (both crypts when
  present), RemainingAmmo (+0x10c), MaxMoney (uint), InterestMultiplier, MaxShots (both crypts), DontResetAnimation,
  AnimatesTower, DrawWhenOutOfAmmo, DisableSlotWhenOutOfAmmo (+0x198), CanTargetUnderground (+0x199), RotatesToTarget
  (+0xf5), ForwardFiring (+0xf4), ShowRange (+0x19a), CanSpotFromOtherTowers (+0x19b), ReloadOnRoundStart (+0x19c),
  LaunchOffset, CanSelfTargetCamo (+0xe9 with has-flag +0xe8), SelfTargetMode (+0xf0, has-flag +0xec) and only then
  TargetingArc (+0xd8 = value * 0.5f), FiresOnRoundEnd, NumberOfRoundsBetweenShots, DefaultSprite (SetSprite),
  TargetsIndependently (+0x12c), CanFireWithNoTargetsAndRoundInProgress, StartsOnCooldown (+0x188),
  DisabledOnTargetModes (flags), Tasks (CreateTasks + CalculateChildLocations), DisabledTasks (DisableTaskAtIndex),
  TargetingFilter Include / Exclude (CreateFilterTerms 0 / 1), then without CanTargetUnderground an exclude term 0x40.
  Sim: `WeaponSpec.params` raw keys read where used (`engine/weapons.py`, `fast/static.py` weapon compile) with the
  same defaults; underground term in `tasks/core.py` filter (0x40 unless CanTargetUnderground). No 6.24 file sets
  LaunchOffset, NumberOfRoundsBetweenShots or TaskLimit. Equal, one rounding left open: the Arc threshold is
  `f32(TargetingArc) * 0.5f` in the game and `arc / 2.0` in float64 in `targeting.py:408` / `fs_targeting.cpp:767`
  (only AcePlane/MonkeyAceStrafe.weapon, 1.1780972450625); the comparison itself is CBaseTower's Arc scan, not read in
  this pass.

## CEffectTask

- ReadJSON @0x1003b9b38 / ctor @0x1003b97fc, read whole: SpriteFile (Load), Audio (SFX id +0x272, ctor -1), Scale,
  LinkScaleWithAreaOfEffectRange, LoopCount (+0x24c, ctor 1), DrawLayer, UseDirection (+0x252), AppliedToTower
  (+0x256), IgnoreAircraft, ApplyToTarget (+0x258), FollowTarget (+0x270), FlipLeft / FlipRight, Position /
  PositionLeft / PositionRight (force position per side, +0x253 / +0x254), LoopForever (+0x250), Duration (+0x210,
  countdown +0x214), RoundDuration (+0x218; end round +0x21c = it + the current round), +0x251 = Duration or
  RoundDuration present, TerminateWithParent, AnimationStartTime (+0x240, ctor 0), PlaySpeed (+0x244, ctor 1.0),
  ApplyLinearDodge; +0x255 (fire the sub-tasks at Terminate) = 1 from the ctor.
- FireAt @0x1003baabc (1468): bloon +0x268 kept (cleared by the popped / escaped handlers @0x1003bb434 / @0x1003bb3fe);
  with a sprite: position = force position of the user's side (map rect lerp), else the FireAt point, or the bloon's
  position with ApplyToTarget; scale (max with the weapon's AoE ranges when LinkScale...); flips; UseDirection ->
  sprite angle RadToDeg(atan2(dir) wrapped) + 90; animation SetTime(AnimationStartTime), speed PlaySpeed, then
  PlayLooping (LoopForever), PlayTill(StageLength - 0.005) at speed 1.0, else Play; AppliedToTower: the forced side's
  user tower or HitTestTouch at the point (IgnoreAircraft skips aircraft) becomes the parent (+0x260) and a
  CTowerRemovedEvent observer (@0x1003bb3b8: that tower removed -> Terminate).
- Process @0x1003bb1d8 (480): terminated -> nothing; no sprite: Audio set -> Terminate at once, else only the
  duration test; sprite: follow the tower's angle / the bloon, sprite Process, LoopCount > 0 and not LoopForever and
  the animation stopped -> LoopCount - 1, 0 -> Terminate, else replay from AnimationStartTime to the full
  StageLength; then with +0x251: Duration > 0 -> countdown, `<= 0` -> Terminate; RoundDuration > 0 and current round
  >= end round -> Terminate.
- Terminate @0x1003bb0a4 (275): with +0x255 the sub-tasks (ConstructSubTasks, no filter) are added and fired at the
  effect position with its bloon and GetVector2FromAngle(sprite angle - 90, 1); +0xf0 = 1.
- Clone @0x1003ba792 (528), Load @0x1003ba9be, SetForcePosition @0x1003ba716 / @0x1003ba732: field copies, sprite
  load, force position flags.
- Sim (`tasks/core.effect_with_tasks` / `live_effect`, `fast/static._effect_sub` -> `fs_tasks.cpp`): only an Effect
  with sub-tasks is modelled (a childless Effect changes no game state); Duration countdown, LoopCount over the
  StageLength (`EFFECT_STAGE_LENGTH`), UseDirection, the Terminate direction: equal. Changed: the speed key is
  `PlaySpeed` (the sim read `AnimationSpeed`, a key no file sets; only Power/Purge.weapon sets PlaySpeed 1.5):
  `engine/tasks/core.py` effect_with_tasks, `fast/static.py` `_effect_sub`. Not modelled, by the data: RoundDuration
  (only EconomyPower BetterSoil / FertileSoil / DualEcoBoost, on Effects without sub-tasks), AnimationStartTime (no
  file), force positions / ApplyToTarget / AppliedToTower / FollowTarget on an Effect with sub-tasks (none in the
  data, per the effect_with_tasks note). Open: an Effect with sub-tasks, no SpriteFile and an Audio key terminates on
  its first Process in the game; the sim reports `Effect:animation_end` for it when it also has no Duration.

## CApplyTowerModifierTask

- HandleEvent(CTowerUpgradedEvent) @0x100399142 (64): the upgraded tower is the user tower (+0xe8) and +0x259
  (TerminateOnUserUpgrade) -> RemoveAllModifiers and Terminate at once. CTowerManager::UpgradeTower sends the event
  after ApplyUpgrade (0x10016e8a9) and before FirePlacementSequence. Changed: the sim ended such a task at the event
  only when the upgrade's extra target-mode shot had just created it, every other one at its next Process
  (`_source_valid`), so the upgraded tower's other towers kept the modifier through the towers pass of that tick.
  Now `engine/towers._end_upgrade_modifiers` (called in `apply_upgrade` at the event) and `fs_modifiers.cpp
  end_upgrade_modifiers` (called in `fs_actions.cpp` apply_upgrade before `on_tower_upgraded`) end every live and
  pending TowerModifier task of the tower with TerminateOnUserUpgrade; the created-by-the-extra-shot filter is gone
  (it was a subset). 6.24 data: CrowsNest, MonkeySubSubmerge, MonkeySubSupport, MonkeyVillage.
- RemoveAllModifiers @0x100399182 (339): per affected tower (map +0x3d0): a stack modifier (+0x390 != 0) removes its
  (level, id) entries and sends CTowerModifierApplied; else (aura) the tower and its +0x128 children get the
  recombine flag +0x210. Sim `end_modifier_task` (instances removed / `mark_all_dirty` for auras). Equal.
- RemoveModifiers @0x100399520 (302): the same for one tower, then its map entry erased. Equal (`end_modifier_task`
  per target, the aura recombine).
- Recombine @0x100398ba6 (65): recombine flag on the tower and its children. Equal (`modifiers_dirty`).
- IsInRange @0x1003993b4 (363): the user tower with +0x248 (ApplyToUserTower) -> true; Area rect (+0x258): `|dx| <=
  w * 0.5f` and `|dy| <= h * 0.5f`; else `r * r >= d2` in float32 with r = the task's modified Range (vt+0x28 of the
  snapshot stack on +0x24c). Sim `_targets_in_range(inclusive=True)` for the spawned re-test; no 6.24 file sets
  Area. Equal.
- Clone @0x1003983e0 (198): copy, RoundDuration end round. Equal (`powers_economy.attach_round_duration`).

## CTowerManager

- Add @0x10016c9da (368): push_back on the tower vector, CBaseTower::Init, CTowerSpawnedEvent unless +0x33c (a power
  tower, `CPowerFactory::FirePowerTasks`). Sim `create_tower` (power towers never listed). Equal.
- GetNumTowersOfType @0x10016eb12 (type +0x118 == a2, null slots skipped), GetTowerByID @0x10016e198 (first id +0x110
  == a2), SetTargetingFilter @0x100399d50 (query filter copy into +0x70), HitTestTower @0x10016cf7e
  (`_HitTestTower(p, t, 1.0, 20.0)`): equal.
- GetTowersInRange(centre, size) @0x10016e3ba (454): inclusive `|d| <= size * 0.5` per axis, then the query filter;
  its only caller in the set is the Area rect of CApplyTowerModifierTask and no 6.24 file sets Area: not reachable.
- SetManualTargetPositions @0x10016e1be (121) and Input @0x10016e238 (386): every ManualPassive (+0x244 == 0x80) tower
  the point does not hit gets SetManualTargetPosition(point, false); Input does it for the owner's cursor when the
  point is inside the map (CMap::IsOutOfBounds(p, 1.0) false) and, when not remote (+0xc8), records the last aimed
  tower's id and offset for the network send. Sim `towers.aim_passive_towers` (the recorded aim actions). Equal.
- Not gameplay: AddTowerBeingPlaced @0x10016d1c6, AddTowerBeingAutoPlaced @0x10016d2b4, ClearTowersBeingPlaced
  @0x10016d3a2, ClearTowersBeingAutoplaced @0x10016d3b0 (placement previews), ClearSelected @0x10016d198, Clear
  @0x10016d3be (teardown), SoldTower @0x10016eaac / PlacedTower @0x10016eace / LevelUpAvailable @0x10016eaf0
  (sounds), SetIsRemote @0x10016ebfe (network flag).

## Lookups and weapon slots

- CWeaponTaskManager::FindTasksInRange @0x1001716a6 (404): the live list only (+0x8..+0x10, not the pending vector),
  type +0x130 == a2, kept when `r * r >= dx * dx + dy * dy` in float32 (dx = task - point), list order.
  FindTasksOfType @0x10017183a (330): the same list, type only. Sim `collectables.collect_at` / `hover_collect` /
  `fire_collect_collectables`: same test and order (the pending list is empty outside the tasks pass, so
  `collectables_of` adding it changes nothing). Equal.
- CWeapon::GetTasks @0x10036d88a (318): the weapon's own tasks (+0x70 list) of a type; its caller in the set is the
  CEffectTask scale link (cosmetic).
- CWeaponSlot: ctors @0x1002be45e / @0x1002be47a (weapon or none, active byte +0x10 = 0), GetWeapon @0x1002be59a,
  SetWeapon @0x1002be5a4 (a different weapon: RemoveWeapon, then set), SwapWeapon @0x1002be5c6 (pointer swap, no
  delete), Process @0x1002be5d4 (forwards to the weapon), RemoveWeapon @0x1002be4b0 (a ManuallyFired weapon first
  sends CTowerRemovedManualWeaponEvent for the ability bar; the weapon is deleted, the slot emptied). Sim slots in
  `upgrades._Body.set_slot` / `towers._sync_weapons`. Equal.
- CBaseTower::FireCounterReached @0x1002b330c: `tools/data_keys.py TowerDefinitions` lists every .tower key; neither
  SlotsToFireEveryNShots nor NumberOfShotsToFire is among them: not reachable in 6.24 data.

## Not done: CApplyTowerModifierTask (read whole, not ported)

- HandleEvent(CTowerSpawnedEvent) @0x10039931e (149): not the user tower, task live, user tower functionally
  enabled; an aircraft is range-tested at its parent (+0x428) but filtered and modified itself; IsInRange and the
  filter -> RemoveModifiers + AddModifier. Sim `process_tower_modifier_task` (`modify_new_towers`): new towers at the
  task's next Process, candidates exclude aircraft (their aircraft children added unfiltered). The ModifyNewlySpawned
  TowerModifiers of 6.24 data (default true is overridden to false by every power but SuperMonkeyFanClub, the eco
  powers and PriceGouge): not compared further in this pass. Open.
- HandleEvent(CTowerRemovedEvent) @0x100399660 (211): the user tower removed -> RemoveAll + Terminate unless +0x3ed
  and (Duration > 0 or RoundDuration > 0); the removed tower leaves the map; an empty map with +0x3e9 -> RemoveAll +
  Terminate. HandleEvent(CTowerMovedEvent) @0x100399746 (240): ModifyMovingTowers (+0x24a), user enabled: a moved
  tower in range and passing the filter gains the modifier if absent, else loses it. HandleEvent(CTowerModifierApplied)
  @0x100399848 (1020): non-Area task, the event's tower is the user tower: re-snapshot its stack; a larger modified
  range adds the modifier to the towers now in range (GetTowersInRange with the filter), a smaller one removes it
  from those out of range. FireSubTasks @0x100398f36 (486): +0x3e8 -> sub-tasks fired at the given point with no bloon
  and direction 1.0, kept in +0x400. Sim: the removal,
  moving-tower (`powers_sabotage.py`) and end-round paths exist; the range re-test on the user tower's modifier change
  (CTowerModifierApplied) has no sim counterpart. Read, not ported in this pass: open.
