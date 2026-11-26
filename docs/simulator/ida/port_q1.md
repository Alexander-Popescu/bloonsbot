# Port Q1: the ledger rows of share 1 of 4 against the decompile

Share: the distinct class names of every `modelled-unverified` / `not-modelled` row of `ledger.tsv` (main at
61284801), sorted, numbered from 0, number mod 4 == 1; rows of `(free functions)` by their function name the same
way (numbered among the free-function names). 139 classes and 10 free-function names in the pool; this share:
36 classes and 3 free functions, 160 rows, 37528 bytes. Done: 154 rows (verified, or not-gameplay with the
reason); open: 6 (section Not done).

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
- CAreaMapMaskModifier: see Not done.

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

## CPopManager: pop sprites

- ctor forwarder @0x100137cc2, Process @0x100137d40 (bounty text fade: timer -= dt, alpha `1 - (t / 0.4)^2`),
  CreatePop @0x100137e50 (the first free pop sprite at the point, life 0.1 s, rotation libc `rand() % 360`, with a
  bounty the bounty texture and life 0.35 s), Reset @0x100137f88 (every pop inactive), SetBountyAmount @0x100138574
  (min(n, 4) into two CCryptVar copies; shows / hides the bounty sprites; texture of level n), ChangeBountyAmount
  @0x100138514 (Set(min(current + d, 4))). Nothing reads the amount for cash (the Bounty cash is
  CGrantCashPerPopTask: `powers_economy.grant_cash_per_pop`); libc `rand()` is time-seeded and visual
  (engine_semantics.md, RNG table). not-gameplay (drawing).

## CGameRuleFactory

- ctor @0x1000863e4 (+0x80 = 0, +0x88 word = 1, folder `Assets/JSON/GameModeDefinitions/`), forwarder @0x10008660a,
  Instantiate @0x100089d72 (`new CGameRules(info)`), ApplyUpgrade @0x100086614 (+0x80 null -> 0; else the two flags
  set around the vtable +0x28 re-read of +0x80): load-time; equal to `data.rules` loading the mode files.
- GetInfo: see Not done.

## CSparseGraph

- ctor @0x100232f4e (empty node and link vectors). AddNode @0x100233364: the node's points and their cumulative
  distances, d0 = 0, d(i+1) = f32(d(i) + sqrtf(f32(dx^2) + f32(dy^2))); an empty link list. AddLink @0x10023367e:
  both indices in range (else a log line); an existing link from -> to only gets `flags | 1` (length kept); else a
  new link (from, to, flags | 1, length = sqrtf of the distance from the last point of `from` to the first of
  `to`, the 5th argument). GetNode @0x100232ff4 (null out of range), GetNodeLink @0x100233028, GetNodeLinkTo
  @0x100233048 (first link to the node; none -> (-1, ..., 0 flags, +0x10 = 1)), GetNodeLinkCount @0x100233110,
  HasLinkTo @0x100233294. Equal: `engine.paths.RuntimeRoute.from_def` builds the same float32 segment and link
  lengths (`_seg_len`, the AddLink line it cites) and follows the single out link of each node (port_b.md § Paths).

## Status effects

Read again here; the same bodies and results as port_b.md § Port P2 / Status effects.

- CStatusEffect ctor @0x1001f3268 (duration = remaining = 2.0, layers = layers left = the argument, filter terms
  copied, expired 0), CalculateBloonSpeed @0x100090214 (empty: speed unchanged), IncreasePopCount @0x1001f3412 (the
  user tower's pop counter, statistics: not-gameplay).
- CIceStatusEffect: ctor @0x100397074 (layers, empty filter, duration = remaining = the argument, sprite), GetType
  @0x1001dafee (1), Process @0x1001db28a (only while not expired: remaining -= dt, <= 0 -> RemoveIceShards and
  expired; then the ice / regen sprite), RemoveIceShards @0x1001db4a4 (an IceShards 0x200 effect marked expired),
  Remove @0x1001db20a (Piercing bit +0x2a0 bit 0 cleared unless +0x1b9; a ViralFrost 0x100 effect marked expired),
  GetCopy @0x1001db57a (layers / layers left, remaining, +0x1b9 copied). Equal: `status.tick_statuses`,
  `_run_remove`, `_copy_for_child`, `extra_immunity`; C++ `fs_status.cpp`. Not modelled in both engines (port_b.md):
  the +0x1b9 case when Ice and AbsoluteZero overlap.
- CAbsoluteZeroStatusEffect: GetCopy @0x1003971c4 (a new Ice(duration, layers) with the AbsoluteZero vtable, layers
  and +0x1b9 copied, remaining not), GetType @0x10039723a (0x20000): equal (`_copy_for_child` remaining = duration).
- CBloonChipperSuckStatusEffect: ctor forwarder @0x100187ea8, GetCopy @0x100187eb2 (layers = the parent's layers
  left, user tower), GetType @0x100187efc (0x8000000), Apply @0x100187f08 / Remove @0x100187f0e / Process
  @0x100187f14 (empty): equal.
- CCamoStatusEffect: ctor @0x1001d0b84 (layers -1) / forwarder @0x1001d0c2c, Apply @0x1001d0c5c / Remove @0x1001d0cd0
  (graphic flag bit 0 on / off), GetCopy @0x1001d0c7a (layers), GetType @0x1001d0cbe (0x800), Process @0x1001d0cca
  (empty): equal (the `camo` column).
- CDamageOverTimeStatusEffect: ctor @0x10008ff5c (layers, rate +0x74, timer +0x78 = 0, range +0x7c, +0x80
  UseTowerRangeModifier) / forwarder @0x100090042, Apply @0x10009004c / Remove @0x1000901e8 (empty), GetType
  @0x1000900ca (0x10000000): equal (`status._process_one` DoT branch).
- CDiminishingReturnsStatusEffect: ctor @0x100677e0e (layers 1, both maps empty, duration = remaining) / forwarder
  @0x100677ef4, GetCopy @0x100677efe (layers, remaining, both maps), GetNumApplications @0x1006781b6 (the count of the
  type or 0), GetType @0x100677f8a (0x40000000), Apply @0x100677f96 / Remove @0x100677f9c (empty): equal
  (`_diminishing_returns`, `_dr_process`).
- CMoveOnCurveStatusEffect: forwarder @0x1001860a0, GetType @0x1001864f4 (0x1000000). CTempestTornadoStatusEffect:
  ctor @0x10012a9aa (the MoveToPath ctor, Tornado vtable), GetType @0x10012a9fa (0x20), GetCopy @0x10012aa06 (the
  MoveToPath copy fields +0x68, +0x74..+0x8c, +0x8c byte, +0x98, user tower): equal (`STATUS_FLAGS`, `_mtp_copy`).
- CRegenStatusEffect: forwarder @0x1001ea9ce; Remove @0x1001eac94 (graphic flag bit 1 off): drawing.
  The GetType values are `constants.STATUS_FLAGS` (TempestTornado 0x20, Camo 0x800, AbsoluteZero 0x20000,
  MoveOnCurve 0x1000000, BloonChipperSuck 0x8000000, DamageOverTime 0x10000000, DiminishingReturns 0x40000000).

## CBloonStore, CRestoreAmmoTask, ObjectManager<CWeaponTask *>, CTowerStatModifier::operator=

- CBloonStore: ctor forwarder @0x100355862; SetUserTower @0x100355a8e (with the flag: subscribes RoundStarted,
  RoundEnded, TowerSpawned when +0xf9, BloonEscaped, BloonPopped, BloonLeftStore; +0x58 = tower, +0xf8 = 0); Fire
  @0x100356238 (CWeapon::Fire); ClearBloonReferences @0x100356242 (the held bloon list emptied). Equal: the store is
  the Bloonchipper weapon's `bloon_store` (`status._bloon_left_store`, `fs_projectiles.cpp store_can_fire`).
- CRestoreAmmoTask ctor @0x1004839b0 (Proxied +0x1d8 = 0, Amount +0x1dc = 0, RoundRobin +0x1e0 = 0, has-SlotIndex
  +0x1e1 = 0, SlotIndex +0x1e4 = 2), Clone @0x100483a60 (the 16 bytes +0x1d8..+0x1e7 copied): equal to
  `special.restore_ammo` (Amount 0 -> nothing, SlotIndex only when present).
- ObjectManager<CWeaponTask *>: Add @0x1001712ea (append), Remove @0x10017153a (erase the first match, order kept),
  Clear @0x100170e7e (delete each): the task manager's list; the sim's task list appends and erases in place:
  equal.
- CTowerStatModifier::operator= @0x10016dc10: every scalar field, the ActiveWeapon vector +0xe8 and both subtask
  attribute vectors copied; nothing dropped. Equal (the sim copies a modifier's dict whole).

## Factories, CompoundTask

- CUpgradeFactory ctor @0x10003b2d2 (folder `Assets/JSON/UpgradeDefinitions/`), GetUpgrade @0x1000a5044 (the file's
  map, then the upgrade by name), Instantiate @0x1000aa618; CBaseFactory<SPowerInfo,SPowerInstance> ctor @0x10003adb8,
  GetCacheContents @0x10012cec6 (the (name, info) list of the cache); CBaseFactory<vector<SRoundInfo>,CRound> ctor
  @0x100093522, Construct @0x100157214 (GetInfo then Instantiate): load-time; equal to `data.towers` / `data.powers` /
  `data.rounds`.
- CompoundTask Queue @0x100112476, Start @0x100112484, StartNextAvailableTask @0x1001124b4, Update @0x1001124e4: a
  queue of TaskBase objects; every Queue caller is a leaderboard / guild / main-menu task (xrefs): not gameplay.

## Free functions, CGlobalVariables, WeaponTaskHierarchy::SLocation

- GetAngleFromVector2 @0x1008d7138: `f32(f32(atan2f(y, x)) * 180.0) / 3.1415927f`: `projectiles.spawn_projectile`
  spread branch and `fs_projectiles.cpp spawn_projectile` compute the same (atan2 in double rounded to float32:
  a floating-point difference at most).
- ToString @0x100246fc2: game mode name (text), not gameplay.
- CGlobalVariables::Instance @0x10082181a: the singleton, initial screen 480 x 320 (+0 / +4, overwritten by the
  render layer: 512 x 384 recorded), +0x24 = 7.0, +0x2c / +0x30 = 1.0: equal (`data/units.py`, `constants.py`).
- WeaponTaskHierarchy::SLocation::SLocation @0x1000bcda6 (index, path vector reserving 5): the location of the
  EnabledSubtasks attribute: not reachable (port_p7.md).

## Not done

No simulator code changed in this pass: every function read is equal to both engines, drawing / UI / load-time, or
not reachable, except these two (6 rows):

- CAreaMapMaskModifier: ctor @0x10022b4d8 (centre +0x8, flags +0x10, size +0x30), HitTest @0x10022b78e (circle vs
  rect: PointWithinRect, else LineCircleIntersection with each of the 4 edges), HitTest @0x10022b69a (rect vs rect,
  |dc| <= half sums), ContainTest @0x10022b5e8 / @0x10022b508. Created only by CAircraft::UpdateMotion mode 16
  (RedeployTower; the drop at 0x10029e8f9, the modifier ctor call at 0x10029ec8a: within 20 px of the carried tower, CanPlaceTower of the tower moved to the
  drop point +0x38c; placeable -> a CCircleMapMaskModifier (radius tower +0x218) or CAreaMapMaskModifier
  (CalculatePlacementWidth of tower +0x21c / +0x220) at the drop point with flags 1 (BLOCK) added to the map, the
  tower's +0x120 = 0; not placeable -> the mode before (+0x344) and the tower deselected; within 20 px of the drop
  point: the modifier removed and deleted, the tower moved there, +0x120 = 1, CTowerMovedEvent sent) and by
  CChangeTerrainTask::ApplyModifier (no 6.24 file has a `ChangeTerrain` task). CMapMask::HitTest @0x10022ab68 /
  @0x10022a95e consult CMapMask::HitTestModifiers first: a modifier hit -> true, a modifier that covers the area
  without the bits -> false, no modifier -> the pixels. The sim has no RedeployTower flight (`aircraft.py`,
  `fs_aircraft.cpp` report it unimplemented; the replay maps message 29 to `TowerCommand("redeploy")`), so it has no
  reserved area. Reachable in an arena match (HeliPilot Support Chinook). Needs the RedeployTower mode of
  CAircraft and CRedeployTowerTask (other shares' rows) in both engines first; this modifier goes in with them.
- CGameRuleFactory::GetInfo @0x100086656: the name without its folder and `.mode`; a name in the map at
  `(game system pointers +0x168) + 0xa0` -> CBaseFactory<SGameRulesInfo>::GetInfo with that map's JSON object; else
  the file. Caller CGame::LoadRules @0x100214cda (every name of the packet's mode list, then Construct of the last;
  the packet's AdditionalRules object when present). Game system pointers +0x168 is the CRuleSetDataList (the 22nd
  argument of CGameSystemPointers::CGameSystemPointers @0x1000c3b7e). Its map +0xa0 is filled by
  CRuleSetDataList::LoadRules @0x1001cbbdc (called from CRuleSetDataList::Create @0x1001ca380 for a ruleset's rule
  names): the server's `NKSKUSettings` data `settings.gameRules`, an array of {`name`, `rules`}, the `rules` object
  of the entry whose name matches (CheckForRulesUpdate @0x1001cc5da compares its md5). So the server can replace a
  mode file's content by name. The sim reads only the files (`data.rules`). The downloaded skusettings is a
  DGDATA-encrypted file outside the repository (REPLAY_FORMAT.md); whether its `gameRules` names a 6.24 arena mode
  is not known here.
