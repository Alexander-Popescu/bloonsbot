# Port Q2: the second quarter of the unverified ledger rows, against the decompile

Decompiles: `tools/ida_run.py --db portQ2 decomp <addr>...` (`game_data/ida/out_portQ2/`). Data evidence:
`tools/data_keys.py <folder> KEY...`. "Equal" = the sim produces the same game state for every value the 6.24 data
holds.

## Scope

The distinct class names of the `modelled-unverified` / `not-modelled` rows of `ledger.tsv` at the start (149: class
names, and for rows of `(free functions)` their function name), sorted, numbered from 0; this quarter takes those whose
number mod 4 is 2: 37 classes, 200 rows, 27888 bytes.

CApplyBloonAdjustmentTask, CBaseFactory<SBloonInfo,CBloon>, CBaseFactory<STowerInfo,CBaseTower>,
CBasePositionableObject, CBloonFactory, CBloonTargetingFilter, CChangeSubtaskEnabledTask, CCreateTowerTask,
CDamageSpreadTask, CEffectStatusEffect, CFireOverTimeTask, CFreeplayStatusEffect, CGameRules, CGlueStatusEffect,
CIncomeTax, CMapMask, CMoveToPathStatusEffect, CObserver<CBloonMisdirectedEvent>, CObserver<CCashBonusGiven>,
CObserver<CTowerModifierApplied>, CObserver<CTowerUpgradedEvent>, CPathManager, CPowerFactory,
CRemoveStatusEffectTask, CSacrificeTask, CSparseGraphHelper, CStunStatusEffect, CThickLines, CTrackList,
CVacStatusEffect, CWeaponStatusEffect, CompoundTask, ObjectManager<CBloon *>,
RemoveFromVector<CCryptVar<float,CCryptStoreXORStaticRandKey<float>>>, SPursuitInfo, TryParse, _NKAssert

## CPowerFactory

- CPowerFactory::CPowerFactory @0x1000397c8: base factory, definitions folder `Assets/JSON/PowerDefinitions/`, then
  eight CFlagStringConvertor categories, all index mode (LoadCategory mode 1): 0 = the 78 power type names
  (`TestPower` .. `BLANK`), 1 = their display names, 2 = TargetingSide `Invalid, Self, Opponent`, 3 = PlacementMode
  `Card, InstantUse, Tower, TargetTower`, 4 = power category `Unknown, Card, Track, Tower, Bloon, Sabotage, Economy`,
  5 = category display names, 6 / 7 = button images. Sim: `replay/format.py POWER_TYPES` is category 0 in the same
  order; the data's TargetingSide / PlacementMode / category strings are compared as strings
  (`data/powers.py`, `fast/powers.py`); 1, 5, 6, 7 are UI. Equal.

## CCreateTowerTask (ported into both engines)

ReadTask case (CWeaponFactory::ReadTask @0x1000b0c72, 0x1000b1fa4): TowerType (flag, +0x1e8), TowerColour (RGBA,
+0x204), TowerLifetime (ReadIfExists float +0x1fc; present -> +0x1f8 = 1), HasParentTower (+0x200),
UseParentTowerUpgradeLevel (+0x201). Ctor @0x1003b87cc (forwarder @0x1003b8882): created tower +0x1f0 = 0, +0x1f8 = 0,
+0x200 / +0x201 = 0, colour white. Clone @0x1003b8f0c copies +0x1e0 .. +0x202 and the colour. Sim defaults: no
lifetime, HasParentTower / UseParentTowerUpgradeLevel false. Equal.

- FireAt @0x1003b8980: with HasParentTower and the user tower's remove flag +0x184 set -> Terminate (no tower, no
  sub-tasks). Else Construct(TowerType); tower id +0x110 += 10000; colour; SetXY(position + direction); HasParentTower
  -> SetParentTower(user tower); UseParentTowerUpgradeLevel (and a user tower) -> UpgradeTower(path 0) level-0 times,
  then path 1 level-1 times; tower +0x146 = 0, +0x240 = 1, +0x210 = 1 (recombine); with a lifetime tower +0x328 = 1,
  +0x32c = TowerLifetime; subscribe to CTowerRemovedEvent; the manager's pending add (+0xa8 = 1); the sub-tasks are
  constructed and fired at the new position; no lifetime -> Terminate.
- Process @0x1003b8db4: with a lifetime and CRoundManager+0x40 set, +0x1fc -= dt; <= 0 -> tower +0x184 = 1,
  FireSubTasks @0x1003b8e32 (the sub-tasks again, at the tower's position), Terminate. HandleEvent(CTowerRemovedEvent)
  @0x1003b8d70: its own tower removed -> Terminate.
- CBaseTower::Process @0x1002b2658 (read for this): with +0x328, while the round flag or SandboxGame is set, +0x32c -=
  dt, <= 0 sets +0x184 and the Process goes on (weapons run); CTowerManager::Process removes the tower after it.

Sim before:
1. HasParentTower was not read: an Engineer sold while its 0.45 s spawn Effect ran still got its sentry; the Shadow
   Double (no HasParentTower) was a child of its Ninja and was removed with it. Now `engine/subtowers.py
   create_subtower` (the sold test, and no parent link without HasParentTower) and `cpp/full/fs_subtowers.cpp
   create_subtower` (`SubNode.has_parent`, node pack `sub.has_parent` from `fast/static.py`).
2. TowerLifetime expiry removed the tower before its Process. Both countdowns start the tick after the creation (the
   task runs from the next TASKS pass, the tower from the next TOWERS pass) and only set +0x184, so the tower runs
   its Process in the expiry tick and leaves after it. Now `engine/towers.py tick_lifetime` / `fs_subtowers.cpp
   sub_tick_lifetime` set `flags["sold"]` (removed by `process_towers` after the Process). The task's countdown runs
   while the tower is disabled too and the tower's only while it is enabled; the task's is the earlier, and both run
   in the same ticks outside Sandbox. Residual: the flag is set in TOWERS, the game sets it in TASKS, so a task
   processed between them in that tick that tests +0x184 of a tower sees it one phase later.
3. +0x146 = 0: Tower Mega Boost upgraded a Shadow Double. Now `engine/tasks/powers_tower.py _can_upgrade_flag`
   (false for kind "subtower") and `fs_powers.cpp mega_plan`. (CGameScreen::ActivateTowerMegaBoost @0x1004d3dde drops
   the two sentry types by type flag before UpgradeTowersFromBoostActivation @0x1004cfea0, which draws for every
   selected tower; UpgradeTowerFromTowerBoostActivation @0x1004d3cc2 tests +0x146.)

Not state: id +10000 (the ids are the sim's own), colour, range indicator, +0x240 (CWeapon::RegisterSpecialAbility's
test), the sub-tasks (6.24: an Effect without tasks in both files, MonkeyEngineer/SpawnTurret.weapon and
NinjaMonkey/ShadowDouble.weapon).

## Status effects

- CStunStatusEffect: ctor @0x1001f4402 (forwarder @0x1001f4490) = CModifySpeedStatusEffect(type 0x40, speed 0.0,
  duration, layers, filter, keep false), duration = remaining. Process @0x1001f478e: remaining -= dt, <= 0 -> expired
  (+0x58). GetCopy @0x1001f4728: new Stun(duration +0x14, layers +0x68, filter), CopyTo, remaining +0x18 copied.
  Apply @0x1001f4532 / Remove @0x1001f47fa: the confused sprite only. Sim: generic StatusInstance
  (`status._process_one`, `_copy_for_child`), the stop from type 0x40 in `tick_statuses` / `fs_status.cpp`. The
  speed 0.0 against the sim's SpeedScale (default 1.0) changes nothing: a Stun stops the bloon in every tick it is
  on (6.24: MortarTower.weapon, PopAndAwe.weapon, FlashBomb.weapon). Equal.
- CGlueStatusEffect: ctor @0x1001d8a14 = CModifySpeedStatusEffect(type, speed, duration, layers, filter, false),
  +0x1cc rate, +0x1d0 timer, +0x1d4 speed, +0x1c8 = 0, duration = remaining. Apply @0x1001d8302: +0x1c8 = bloon
  +0x2ac & 2 (read only by the graphic refresh in Process @0x1001d8766), sprites. Remove @0x1001d8728: sprites.
  Equal (the sim's glue has no Apply / Remove effect).
- CWeaponStatusEffect: ctor @0x1001f8dac (forwarder @0x1001f8ee6): CStatusEffect(NumPersists, default filter, so
  duration 2.0), type +0x74, factory, weapon clone +0x80, FireMode +0x88, ApplyDelay +0x8c, MaxReapplies +0x90,
  +0x94 = 0, AddRef on the user tower, clone +0xdc = 1 / +0xc8 = the bloon. GetCopy @0x1001f8ff8: a new effect on a
  Clone() of the weapon, then layers +0x68, duration / remaining +0x14, ApplyDelay / MaxReapplies +0x8c copied.
  FireWeapon @0x1001f918a: clone +0xdc = 1, +0xc8 = the bloon, vtable +0x70 (fire). GetType @0x1001f90b6: +0x74.
  Sim `status._new_weapon_status` / `_wse_copy` / `_wse_fire` (`fs_status.cpp wse_copy`). Equal.
- CEffectStatusEffect: ctor @0x1001f99d6 (forwarder @0x1001f9ae4): CStatusEffect(layers, default filter), type
  (64-bit) +0x220, duration = remaining, +0x70 = 1. Process @0x1001f9d04: only while remaining > 0, remaining -= dt,
  <= 0 -> expired (a negative duration never expires). GetCopy @0x1001f9ca6: new effect(type, layers +0x6c,
  duration = the parent's remaining), user tower copied. GetType @0x1001f9d88: the type. Apply @0x1001f9b7a / Remove
  @0x1001f9d78: animation. Only caller of the ctor: CTransferGameTask::FireAt @0x100615e38 (the Misdirection marker
  0x20000000, duration -1). Sim: a status with remaining -1 is permanent (`StatusInstance.permanent`), copied as is.
  Equal for the marker; CTransferGameTask itself (Cobra Misdirection) is not in the sim (engine_semantics § 6.1f;
  not a class of this quarter, open).
- CFreeplayStatusEffect: ctor @0x1001c75ba (forwarder @0x1001c7678): CStatusEffect(layers -1, default filter), no
  countdown (Process @0x1001c77a8 and Remove @0x1001c77c4 only drive the sprite). GetCopy @0x1001c7756: new effect,
  layers +0x68 copied. A pop keeps it (layers -1 never reach 0 in ClearStatusEffects) and copies it to every child.
  Sim: the `BloonTable.freeplay` column, inherited by children (`UnknownsConfig.freeplay_status_inherited` = True,
  `bloons.py` / `fs_bloons.cpp`). Equal.
- CVacStatusEffect: forwarder ctor @0x1001c53e2; GetCopy @0x1001c5780: Vac(duration +0x14, layers +0x68), layers
  and remaining copied, user tower; GetType @0x1001c57e4: 0x4000000. HandleEvent(CBloonPoppedEvent) @0x1001c59e6:
  the popped bloon is the attached one (+0x8) -> ReleaseBloon((1, 1)); ReleaseBloon @0x1001c56dc clears +0x8, so a
  released Vac never matches again. HandleEvent(CTowerRemovedEvent) @0x1001c5a46: its user tower -> expired, and
  while attached ReleaseBloon((1, 1)). Sim `status.on_pop` / `on_tower_removed` (both test "released"),
  `_vac_copy`. Equal.
- CMoveToPathStatusEffect::GetType @0x1001e28f2 = 0x10, forwarder ctor @0x1001e26aa. Equal.

## Weapon tasks

- CFireOverTimeTask: ctor @0x1004a7ce8 (+0x1d8 .. +0x1ff = 0; Duration +0x1d8 / Tick +0x1dc from ReadTask), Clone
  @0x1004a7f68 (copies +0x1d8 .. +0x1ff). FireAt @0x1004a7d32: bloon +0x1f0, position +0x1e8, range +0x1fc =
  Mod.TargetRange(weapon +0x18c), mode +0x1f8 = weapon +0xf0, FireSubTasks, timer +0x1e0 = 0. FireSubTasks
  @0x1004a7d9a: each sub-task constructed, added to the manager, FireAt(bloon, position, (0, 0)). Process
  @0x1004a7e70: while timer >= Tick: mode not 64 / 128 -> bloon = GetClosestBloon(position, range); FireSubTasks;
  timer -= Tick; then elapsed >= Duration -> Terminate; (timer, elapsed) += dt. Weapon +0xf0 is SelfTargetMode's
  value, CWeapon::CWeapon @0x10036c562 sets it to 0; neither FireOverTime weapon (Power/ChainLightning2.weapon,
  TrackPower_LightningBolts.weapon) has SelfTargetMode, so the game always retargets; the sim tests the power
  tower's mode (`powers_track.fire_over_time`, `weapons.weapon_mode`), never manual for a power tower (only
  MortarTower / DartlingGun .tower files are manual). Sim `powers_track.live_fire_over_time`, `fs_powers.cpp
  live_fot`. Equal.
- CChangeSubtaskEnabledTask: ctor @0x1003b13fa (ToEnable +0x1d8 / ToDisable +0x1f0 empty), Clone @0x1003b15b4 (both
  vectors copied). Equal.
- CSacrificeTask: ctor @0x100484348 (five counters +0x1e0 .. +0x1f0 = 0, sprite +0x1f8 null), Clone @0x10048443e
  (counters copied, sprite rebuilt), DisableWeapons @0x100484890 (every slot's active byte +0x10 = 0 on the user
  tower). Sim `special.sacrifice` (`ws.enabled = False` for every slot). Equal.
- CApplyBloonAdjustmentTask: ctor @0x100145bd8, Clone @0x100145c1e (+0x1e0 copied), Process @0x100145d54 (empty),
  HandleEvent(CTowerRemovedEvent) @0x100145e04 (its user tower +0xe8 -> Terminate). Sim: the count lives on the
  tower (`flags["bloon_adjustment"]`) and goes with it. Equal.
- CDamageSpreadTask: ctor @0x1006eb2d4 (+0x1d8 .. +0x1e7 = 0), Clone @0x1006eb30c (copied), Process @0x1006eb850
  (empty: the whole work is in FireAt). Equal.
- CRemoveStatusEffectTask: ctor @0x10044e422 (mask +0x1d8 = 0), Clone @0x10044e4b2 (copied), FireAt @0x10044e45a:
  with a bloon `CBloon::RemoveStatusEffect(mask)` (u32), Terminate. ReadTask (@0x1000b0c72) reads Status as a status
  flag. 6.24: Glue (GlueGunnerStrong / StrongTop / StrongBottom), Camo (IceTower, MonkeySubPulse), Regen
  (MonkeySubPulse). Sim `tasks/core.remove_status_effect` -> `status.remove_status`, `fs_tasks.cpp
  do_remove_status` (the sim also skips a popped bloon; Remove of these types changes nothing on it). Equal.
- CIncomeTax ctor @0x10068a5c2 / forwarder @0x10068a666: Tax.power is a Card power (Battle Cards only), no arena
  loadout holds it (port_p6.md): not reachable.
- CompoundTask (Queue @0x100112476, Start @0x100112484, StartNextAvailableTask @0x1001124b4, Update @0x1001124e4): a
  deque of TaskBase jobs; every Queue caller is a leaderboard / guild fetch or CMainMenuScreen::ChangeState:
  network, not gameplay.

## Bloon health modifier (ported into both engines)

- CGameRules::GetBloonInitialHealthModifier @0x10029cca4(type, round): m = 1.0; MOAB-class (type >= 0x1000) with d =
  round - DifficultyMOABHealthRound (+0x38) > 0: m = f32(f32(d) x inc (+0x44)) + 1; then the BloonInitialHealthModifier
  map (+0x1e0) entry of the type, for any type: m x entry. Callers: CBloonFactory::Instantiate @0x100083d92 (health =
  max health = InitialHealth x m with the current round, every bloon, children included), CBloonManager::Add
  @0x100109612 (a sent MOAB-class bloon before DifficultyMOABFullStrengthRound: health x 0.5; else the modifier is
  only kept as the scale of its damage-sprite thresholds), CDamageSpreadTask::ApplyDamageWave. Sim before: the map
  entry only for MOAB-class and multiplied into the health as a second rounding. Now `engine/bloons.py
  initial_health` / `fs_bloons.cpp initial_health` form m first, for any type. 6.24: the map is `{}`
  (Default.mode), so the numbers do not change. CGameRules ctor forwarder @0x10029cbdc.

## Factories, filters, paths

- CBaseFactory<STowerInfo,CBaseTower> / <SBloonInfo,CBloon>: ctors @0x100036fee / @0x10003906c (JSON reader, shared
  info cache), GetInfo @0x1000372b2 (cache by file name, else read the JSON and Create, cached; NULL logged),
  Construct @0x10024a9d0 / @0x10010d060 (GetInfo then Instantiate), GetCacheContents @0x1000a6266 (the cache as
  (name, info) pairs). CBloonFactory::GetBloonInfo @0x10008425a (type name + ".bloon"), Clone @0x100084316 (same
  shared cache, the new system pointers). Sim: `GameData` loads each definition once by name. Equal.
- CBloonTargetingFilter::GetFlags @0x10016077c(bloon, term): 1 type, 2 the status mask +0x290, 4 +0x298, 8 +0x2a0,
  16 the bloon itself, 32 +0x1d8, 64 IsUnderground. 6.24 filters use BloonType and StatusEffect only (no
  StatusImmunity / DamageImmunity key in WeaponDefinitions) plus the underground exclude. The status test is on the
  types in the mask, so "Foam" (0x80000, its effect's type is 0x10000) and the unknown "StrongGlue" never match; the
  sim's `targeting.bloon_has_status` tests the same keys. Equal.
- SPursuitInfo: ctor @0x1002b0834 (target, aircraft = 0), Init @0x1002b087e (target 0, the aircraft, observers of
  CBloonEscaped / Popped / Upgraded / Misdirected), Uninit @0x1002b0944 (cleared, unsubscribed). Sim
  `engine/aircraft.py` `pursuit` (None at reset; a gone target dropped by `_live_row`, an upgraded one followed,
  `engine/bloons.py` [p-pursuit]). Equal for these three; the HandleEvent bodies are other rows.
- ObjectManager<CBloon *>: Add @0x10010a408 (push_back: the bloon list order is insertion order), Clear @0x10010ad28
  (deletes all). Sim BloonTable rows append. Equal.
- CTrackList::GetTrack @0x1003fa5f4: the first track whose name matches, else an empty STrack. Sim
  `data/maps.list_maps`. Equal.
- CSparseGraphHelper::Load @0x10023487c: graph cleared; "Nodes" (JSONToNode, every point + the side offset),
  "Links" (JSONToLink, AddLink); no Nodes -> error. Sim `data/maps.parse_path` + `engine/paths.RuntimeRoute.from_def`
  (f32(point) + FIELD_ORIGIN). Equal.
- CPathManager: ctor @0x100241a40 (forwarder @0x100241b1a), Clear @0x100241bce (spawn-node list emptied, cached
  paths deleted, modifiers deleted, index +0x80 = -1), AddPathModifier @0x100241d4e (unique push),
  RemovePathModifier @0x100242672, GeneratePath() @0x100241f72 (the current index), GeneratePath(i) @0x100241f82
  (cache by spawn node i, else CDepthFirstPathFinder from it to any end, cached), GeneratePath(start, end, cache)
  @0x1002420f6, FindPathInCache @0x1002420ae, GetPaths @0x100242a7e ((path, node) per spawn node, node order),
  GetNaturalBloonSpawnNodes @0x100242758 (the modifiers' node lists concatenated, [0] when empty), NextSpawnNode
  @0x10024262a (index + 1 mod count; no caller). Sim: `MapSideDef.spawn_nodes` (spawn-flagged, node order),
  `route_from` (the single link chain: no 6.24 node has two outgoing links), `natural_spawn_nodes_for_round` /
  `powers_track.shield_points` ([0] without a pattern), `side_routes`. Equal.
- Left: CPathManager::GetPathLengths @0x1002428f2 (the cached paths' lengths in node order): its only caller,
  CGame::LoadMap @0x100215a92, turns each into a 64-step distance table at CGame+0xe90 ((i^2 / 100 + 44.8)
  weights); that table's reader is not traced, so whether it is gameplay is open.

## CMapMask (circle test ported into both engines)

- HitTest(CVec2, r) @0x10022ab68 / ContainTest(CVec2, r) @0x10022a722: c = f32(point - mask origin +0x14); box
  x0 = trunc(f32(f32(trunc(c.x)) - r)), x1 = trunc(f32(r + f32(trunc(c.x)))) (same for y); x0 or y0 negative, or x1 /
  y1 past the mask: false. A pixel is in the circle when f32(f32((x - c.x)^2) + f32((y - c.y)^2)) <= f32(r^2), every
  step float32. Sim before: the distance test in float64 (`data/mask.py _circle_region`, `fs_actions.cpp
  mask_allows`). Now float32 in both. The difference is only at the circle edge for a non-integer centre.
- HitTest(RectStruct) @0x10022a95e / ContainTest(RectStruct) @0x10022a524: box from trunc(left/top) and
  trunc(right/bottom), the same bail-outs, any / every pixel with the bits. Sim `_rect_region`: equal.
- Modifiers: AddModifier @0x10022a412 (push_back), RemoveModifier @0x10022b01a (erase the first equal),
  Hit/ContainTestModifiers @0x10022aab8 / @0x10022ace4 / @0x10022a672 / @0x10022a89c: the first modifier whose mask
  (+0x10) has the bits and passes its own test gives true; a modifier that covers the area otherwise gives false (it
  is returned and the pixel test is skipped). Callers of CMap::AddMaskModifier: CAircraft::UpdateMotion @0x10029e2dc
  (the Chinook redeploy: a circle or area modifier with mask 1 = BLOCK at the drop point while it flies there) and
  CChangeTerrainTask::ApplyModifier (no `Type` ChangeTerrain in the 6.24 data: `data_keys.py . Type=ChangeTerrain`
  gives no file). The sim's redeploy flight mode is reported unimplemented (`engine/aircraft.py`,
  `fs_aircraft.cpp`), so the sim's modifier list is always empty; the modifier path comes with the redeploy port
  (CAircraft / RedeployTower rows, not this quarter). ctor @0x10022a3b6: zeroed.

## CBasePositionableObject

- Fields: size +0x3c/+0x40, parent +0x20, child list +0x28, visible +0x18, draw matrix +0x54, dirty +0x94 / default
  +0x95, alignment +0x98/+0x9c, position +0xb0 (x, y, z), angle +0xbc, scale +0xc0. ctor @0x10073e0e6 (forwarder
  @0x10073e1c0): position 0, angle 0, scale (1, 1), visible 1, no parent.
- Set/Get/Move of the position and SetAngle (@0x100079e9c, @0x1000f3388, @0x100079eb0, @0x1000f33a4, @0x100079ec4,
  @0x1000f336c, @0x1000f3400, @0x100079ed8, @0x1000f341c, @0x1000f33e4, @0x1000f33b8, @0x100079f74, @0x1000f34d4,
  @0x100079f84, @0x1000f34c4, @0x100079f5c, @0x100079f24): a field write or float32 add, then FlagDirty (the draw
  matrix). Sim: tower / bloon / projectile x, y, angle kept as float32. Equal. Process @0x1002f8b5c, ForceUpdate
  @0x100079fbc, _DeleteChildrenInternal @0x1000f34fc: empty. HitTest(CVec2, r) @0x100079e68: the base logs an error and
  returns false.
- Drawing (scene graph): the child list (AddChild / AddChildAfter / AddChildBefore / AddFirstChild / RemoveChild /
  RemoveChildren / DeleteChildren / SetParent / SetParentFirstChild / _SetParent), the dirty flag (FlagDirty,
  SetDefaultDirtyState, IsDirtyConcat), the draw matrix (UpdateLocalTransform, UpdateTransform, UpdateTransform_r,
  GetTransform), GetVisibleConcat, the alignment setters, the GetAncestor/DescendantByType lookups of UI and pop-effect
  types. GetAbsolutePosition @0x1000cfb00: callers CRoomSelectScreen::HandleButton only. TransformPoint @0x10073e3dc:
  no caller.
- Left modelled-unverified, callers not traced: the size and scale getters / setters (SetW/SetH/SetWH/GetW/GetH/GetWH,
  SetScale x2, SetScaleX/Y), GetRotConcat, GetScaleConcat, GetPosConcat, GetRelativeXYZ x2, UntransformPoint,
  GetAbsoluteXYZ, Process_r. GetXYConcat @0x1001d9990 (own position + every parent's): one caller is
  CMoveOnCurveStatusEffect::Apply @0x10018610a; whether a bloon's scene parent has a non-zero position is not traced.

## Profile multipliers: RemoveFromVector (ported into both engines)

- RemoveFromVector<CCryptVar<float>> @0x100247d19(vector, value, all): erases the entries equal to the value; with
  `all` false it stops after the first. Its callers pass true: CGameProfile::RemoveMoneyMult @0x10024ec1c (for each
  bit of the mask, the source's vector; then CChangedMoneyMultEvent) and CGameProfile::HandleEvent(
  CRemoveUITowerMultEvent) @0x100247cd4 (profile+0x370). So a CAddCashMultTask / CUITowerCostMultTask that ends takes
  the entries of every other alive one with the same multiplier out of the vectors of its mask.
  Sim before: the product ran over the alive tasks, a second Eco Nerf / Eco Choke / Price Gouge with the same
  multiplier kept acting after the first one ended. Now `engine/tasks/powers_sabotage.py _terminate` clears those
  bits of the other tasks' `source_mask` (UITowerCostMult: `source_mask` 1 = its entry in +0x370, read by
  `ui_tower_cost_mult`), `fast/static.py` packs the 1, `fs_powers.cpp profile_terminate` / `pw_place_gate` the same.
- CObserver<T>::Subscribe / Unsubscribe for CBloonMisdirectedEvent (@0x1002b0906 / @0x10029fff8), CCashBonusGiven
  (@0x10036f624 / @0x10036fac0), CTowerModifierApplied (@0x10039a348 / @0x10039ae70), CTowerUpgradedEvent
  (@0x100213e64 / @0x10021a004, read): one template body: Subscribe leaves the previous manager and registers with
  CEventManager::Subscribe(manager, this, typeid); Unsubscribe asserts the same manager, CEventManager::Unsubscribe,
  clears it. Event plumbing: the sim calls the handlers at the send points; the handler order is CEventManager's.
- Not gameplay: _NKAssert @0x10082edd2 (assert logging); CThickLines (ctor @0x1008edb64 = CRenderableTextureObject,
  forwarder @0x1008edd54, AddPoint @0x1008eddda, GenerateVertices @0x1008edc20, ConstructSection @0x1008ee2b2,
  ConstructJoin @0x1008ee0c0, SetVertex @0x1008ee4ce, Clear @0x1008ee072: line drawing); TryParse @0x10024710f /
  @0x1002471e5 / @0x1002472bb (eGameModesStrings / eGameDifficultyStrings / eGameTypeStrings name -> index; callers:
  profile load, lobby room list, replay and tournament metadata, menus).
