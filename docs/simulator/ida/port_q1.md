# Port Q1: the ledger rows of share 1 of 4 against the decompile

Share: the distinct class names of every `modelled-unverified` / `not-modelled` row of `ledger.tsv` (main at
61284801), sorted, numbered from 0, number mod 4 == 1; rows of `(free functions)` by their function name the same
way (numbered among the free-function names). 139 classes and 10 free-function names in the pool; this share:
36 classes and 3 free functions, 160 rows, 37528 bytes.

Classes: CAbsoluteZeroStatusEffect, CAreaMapMaskModifier, CBaseFactory<SPowerInfo,SPowerInstance>,
CBaseFactory<std::vector<SRoundInfo>,CRound>, CBloonChipperSuckStatusEffect, CBloonStore, CCamoStatusEffect,
CCreateAtPathPointTask, CDamageOverTimeStatusEffect, CDiminishingReturnsStatusEffect, CEventManager,
CForceSellTowerTask, CGameRuleFactory, CGlobalVariables, CIceStatusEffect, CMap, CMoveOnCurveStatusEffect,
CObserver<CBloonLeftStoreEvent>, CObserver<CBloonUpgradedEvent>, CObserver<CRoundStartedEvent>,
CObserver<CTowerSpawnedEvent>, CPath, CPopManager, CRegenStatusEffect, CRestoreAmmoTask, CSparseGraph, CStatusEffect,
CTempestTornadoStatusEffect, CTowerStatModifier, CUpgradeFactory, CWeaponFactory, CompoundTask,
ObjectManager<CWeaponTask *>, SPursuitInfo, WeaponTaskHierarchy::SLocation.
Free functions: GetAngleFromVector2, ToString, force_sell_tower_analytics.

Decompiles: `tools/ida_run.py --db portQ1 decomp <addr>...` (`game_data/ida/out_portQ1/`). "Equal" = the sim produces
the same game state for every value the 6.24 data holds.

## CWeaponFactory

- CWeaponFactory::CWeaponFactory @0x1000bd0a8: loads the flag categories of `CFlagStringConvertor` (+0x80) with
  LoadCategory @0x100037104 (category, names, count, indexing mode): 0 the 235 weapon names (index mode), 2 the 55
  task type names (index mode), 1 the damage types Piercing, Fire, Explosive, Plasma, Juggernaut, MOABMauler, Ice,
  IceViral, Foam (bit mode: 1 << i), 3 the collision types Once, Continual, None (bits), 4 SelectByLocation /
  SelectByType / Adjust / Replace, 5 the movement names, 6 the draw layers, 7 the terrain bits BlockTower, PathTower,
  Water, 8 the status trigger modes FireOnApply .. RemoveOnLastApply, 9 Tower / Bloon / BloonRound. Equal:
  `constants.DAMAGE_TYPE_FLAGS` = 1..0x100 in that order, `COLLISION_TYPES` = 1, 2, 4, `MASK_BLOCK/PATH/WATER` = 1, 2,
  4; the sim dispatches task, movement and trigger types by their JSON names.
- CreateTasks @0x1000aea4c (ReadTask on every element of a JSON task array into a hierarchy node), GetWeaponInfo
  @0x1000b028a (`<tower type flag name>/<weapon flag name>.weapon`), Instantiate @0x1000af832 (info vtable +0x30),
  Clone @0x1000bc8ea (factory fields; with the flag every SWeaponInfo cloned), CacheWeapon @0x1000bc02a
  (ConstructTasksForWeapon into a temporary and discards it): load-time; equal to `data.towers` / `data.weapons`
  loading by path.
- ConstructTasksForWeapon @0x1000afaea: the weapon's root tasks with a CEnabledSubtaskFilter copied from the
  weapon's term lists (+0x98 / +0xb0) and ApplySubtaskModifiersToFilter of the user tower's stack (+0x1c8) for the
  weapon's slot index; every task's +0x170 = the weapon's +0x40. ConstructSubTasks @0x1000b0076: the filter = the
  argument or the task's own (+0xf8), ApplySubtaskModifiersToFilter of the task's stack (+0x180) with the task's
  location (+0x14c / +0x150 / +0x158), then the 5-argument ConstructSubTasks; every sub-task's +0x170 = the task's,
  SetParentTask when its +0x1c9 flag is set. ApplySubtaskModifiersToFilter @0x1000af84c: only when the stack
  HasEnabledSubTasksModifiers / HasDisabledSubTasksModifiers (vtable +0x110 / +0x118); then for sub-task index
  0..19 CalculateSubtaskEnabled (vtable +0xe0) on false -> true removes the exclude term `1 << i`, on true -> false
  adds it. Equal: those two queries are false for every tower in 6.24 data (EnabledSubtasks is only in
  EvilTemple.weapon slot 8, never enabled: port_p7.md), so the filter is the task's own disabled list, which
  `tasks.core._disabled` / C++ `node.disabled` read.
- ApplySkinRecursive @0x1000aeffc, ApplySkin @0x1000bc2ec, ClearSkins @0x1000bc400: projectile skins
  (CheckAndSwapSprite of the sprite of each task type): drawing, not gameplay.

## CMap, CAreaMapMaskModifier

- CMap::CMap @0x100227248 (+0x48 BloonSendPath = -1, +0x50 game pointers, a CMapMask +0x60, a CPropManager +0x58,
  music "main.mp3"), forwarder @0x100227328.
- CMap::Load @0x100227926: +0x68 = the field rect (x0, x1, y0, y1); loads `<map>_<side>.props`, `.mask` (the mask
  origin +0x14 = ((x0 + x1) * 0.5, y1 * 0.5) - 0.5 * (mask w, h)), `.path` (CPathManager::Load) and `.map`
  (LoadMapFile). A 240 x 320 mask in a rect of width 240 and y0 = 0 gets the origin (x0, 0), which is
  `constants.FIELD_ORIGIN` (16 / 256); equal (the sim keeps side-local coordinates).
- CMap::CanPlaceTower @0x10022748e (circle: position / CGlobalVariables+0x2c, radius) and @0x10022761a (rect): path
  tower -> HitTest(PATH); land and water -> !HitTest(BLOCK); else out of the rect (IsOutOfBounds @0x1002277f2 / @0x1002277b8:
  left < x0, top < y0, right >= x1, bottom >= y1) -> false; water -> ContainTest(WATER) else false; land ->
  HitTest(WATER) false else false; neither -> false; then !HitTest(BLOCK). CGlobalVariables+0x2c is 1.0 (units.py).
  Equal to `data.mask.mask_allows` / `placement._out_of_bounds` (the anywhere-radius shortcut is the caller's). The
  mask modifiers the HitTest / ContainTest calls take: see CAreaMapMaskModifier below.
- ClampPointToBounds @0x1002278ce: clamp x to [x0, x1], y to [y0, y1] (aircraft; `aircraft._origin` bounds).
  CalculateMapVisibleSize @0x100228274: HUD / screen layout, not gameplay. AddMaskModifier @0x1002273b6 /
  RemoveMaskModifier @0x10022825e: CMapMask add / remove.
- IsBloonSendPathShared @0x100228f14: BloonSendPath (+0x48) is in the natural spawn node list (+0x30); its only
  caller is CCreateAtPathPointTask::FireAt: `powers_track.shield_points` (`shared`), equal.
- CAreaMapMaskModifier: ctor @0x10022b4d8 (centre +0x8, flags +0x10, size +0x30), HitTest @0x10022b78e (circle vs rect:
  PointWithinRect, else LineCircleIntersection with each of the 4 edges), HitTest @0x10022b69a (rect vs rect,
  |dc| <= half sums), ContainTest @0x10022b5e8 / @0x10022b508. Created only by CAircraft::UpdateMotion mode 16
  (RedeployTower, 0x10029ec8a: the Chinook reserves the drop area with a circle / rect modifier of the carried tower's
  placement size, flags 1 = BLOCK, removed on the drop) and CChangeTerrainTask::ApplyModifier (no 6.24 file has a
  `ChangeTerrain` task). The sim has no RedeployTower flight (`aircraft.py` reports it unimplemented, fs_aircraft.cpp
  the same), so it has no reserved area. OPEN: ported together with the RedeployTower mode (CAircraft rows).

## CCreateAtPathPointTask (Shield)

- ctor @0x100334d6e (+0x1d8 dedup = true), Clone @0x100334da2 (copies +0x1d8), Process @0x100335304 (empty),
  Terminate @0x10033530a (+0xf0 = 1).
- FireAt @0x100334e04: the track's (PathPointDistanceFromEnd, SentPathPointDistanceFromEnd); per path of GetPaths:
  key == CMap+0x48 -> IsBloonSendPathShared ? natural : sent distance, skipped when neither shared nor generated
  (mgr+0x30e0); else natural; CreateOnPath; then Terminate (vtable +0x1b0).
- CreateOnPath @0x100334ff4: r = CPath::Move(GetPathLength - d) (SMoveResult: +0 segment vector, +8 position);
  with +0x1d8 the point is skipped when `d^2 < 16` (float32) to any earlier point (CanPlaceAt @0x100335318 is the
  same test); else ConstructSubTasks, every sub-task added and FireAt(bloon, position, segment vector); the
  position is appended. Sim `powers_track.shield_points` / `create_at_path_point`, C++ `fs_powers.cpp do_pathpoint`
  (the Python points): equal; the sub-tasks get origin = target = the point and no direction: the Shield's
  sub-tasks (ParticleEffect, Effect, RBEProjectile without a movement) read no direction.

## CPath

- ctor @0x10023fc2c (graph, empty node / point vectors, a debug-lines object) / forwarder @0x10023fcc8;
  GetStartPosition @0x100240500 (first node's first point; no node -> (-1, -1)), GetEndPosition @0x10023fd26 (last
  node's last point), GetNearbyPointDistance @0x1002403a2 (the cumulative distances at the two points
  LocatePositionOnPath gives), LocatePositionOnPath @0x100240aea (the SMoveResult form: no hint -> the plain one
  @0x10024040a; else walks forward or backward from the hint's (node, point) to the segment holding the distance):
  the incremental form of the verified search (the same segment for every distance); equal to `engine.paths` /
  `aircraft.FlightPath` / `fs_aircraft.cpp path_move`, which locate by distance.

## CEventManager, CObserver<T>, SPursuitInfo

- ctor @0x10071783e / @0x1007178f6, Clear @0x1007179fe: the type -> [(enabled, observer)] map, pending lists, depth
  (+0x48), two queues.
- Subscribe @0x100717a24: depth > 0 -> AddPendingSubscribingObserver @0x100717be2 (an observer pending removal is
  re-enabled and taken off that list, else queued for adding); else appended to the type's list unless present.
  Unsubscribe @0x100717d92: depth > 0 -> AddPendingRemovingObserver @0x100717e3a (its entry disabled, a pending add
  dropped, queued for removal); else erased. RemovePendingObservers @0x100717ffa erases each queued observer from
  every type's list; AddPendingObservers @0x100717fc0 subscribes the queued ones. _SendEvent @0x1007180e8: depth + 1;
  the observers of the type in list order, skipping disabled ones, until a handler sets the stop flag; depth - 1.
- Each CObserver<T> base is its own sub-object (SPursuitInfo +0x10 / +0x20 / +0x30), registered for T only, so the
  all-types erase removes only T. CObserver<T>::Subscribe (CBloonLeftStoreEvent @0x100355b3c, CBloonUpgradedEvent
  @0x1002b08c8, CRoundStartedEvent @0x1004c9e20, CTowerSpawnedEvent @0x100213e24): unsubscribe from the held manager,
  then subscribe (to the end of the list); Unsubscribe (@0x100356720, @0x1002a00d0, @0x1000e36b8, @0x100219fa0).
- Equal: the sim calls each event's handlers directly, in subscription order (each handler's order is in its own
  port); no 6.24 gameplay object subscribes inside a dispatch of the same event type and expects to receive it.
- QueueEvent @0x1007181c0 / ProcessQueue @0x100718232 (double-buffered deque; an unhandled requeue-type event goes to
  the next buffer): every QueueEvent caller is a screen / app / store / analytics function (xrefs): not gameplay.
- SPursuitInfo: ctor @0x1002b0834 (target +0x40, aircraft +0x48 = 0), Init @0x1002b087e (+0x40 = 0, +0x48 =
  aircraft; subscribes Escaped, Popped, Upgraded, Misdirected), Uninit @0x1002b0944 (+0x40 / +0x48 = 0, unsubscribes):
  the Pursuit target link of `aircraft._live_row` / `fs_aircraft.cpp air_on_bloon_upgraded`; equal.

## CForceSellTowerTask, force_sell_tower_analytics: not reachable

- ForceSellTower is in one 6.24 file, `WeaponDefinitions/Power/Kidnap.weapon`, the weapon of `Kidnap.power`,
  Category Card (Battle Cards only; `data.powers.ASSAULT_CATEGORIES` holds the five arena categories, no arena
  loadout holds a Card power, as Tax in port_p6.md). FireAt @0x10015827e, Process @0x1001588b6, SellTower
  @0x100158b36, FireSubTasks @0x100158c26, Clone @0x100158d24, ctors @0x1001580ca / @0x10015813e,
  force_sell_tower_analytics @0x100157c4d: not reachable in an arena match.

## Free functions, CGlobalVariables, WeaponTaskHierarchy::SLocation

- GetAngleFromVector2 @0x1008d7138: `f32(f32(atan2f(y, x)) * 180.0) / 3.1415927f`: `projectiles.spawn_projectile`
  spread branch and `fs_projectiles.cpp spawn_projectile` compute the same (atan2 in double rounded to float32:
  a floating-point difference at most).
- ToString @0x100246fc2: game mode name (text), not gameplay.
- CGlobalVariables::Instance @0x10082181a: the singleton, initial screen 480 x 320 (+0 / +4, overwritten by the
  render layer: 512 x 384 recorded), +0x24 = 7.0, +0x2c / +0x30 = 1.0: equal (`data/units.py`, `constants.py`).
- WeaponTaskHierarchy::SLocation::SLocation @0x1000bcda6 (index, path vector reserving 5): the location of the
  EnabledSubtasks attribute: not reachable (port_p7.md).
