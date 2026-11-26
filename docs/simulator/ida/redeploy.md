# The Heli Pilot's Redeploy (Support Chinook): binary readings and the port (2026-11-26)

Database `game_data/ida/redeploy.i64` (`tools/ida_run.py --db redeploy`). Sim: Python `bloonsim/engine/aircraft.py`
(`redeploy`, `_redeploy_motion`, `tower_moved`, `on_remove`, `can_upgrade_flag`), `bloonsim/data/mask.py` (the mask
modifiers), `bloonsim/engine/placement.py` (`can_place(skip=)`), `engine/subtowers.py tower_command`,
`engine/towers.py` (`process_tower`, `remove_tower`); C++ `bloonsim/cpp/full/fs_aircraft.cpp` (`redeploy_motion`,
`air_tower_command`, `air_on_remove`), `fs_actions.cpp` (`mask_allows`, `can_place`, `remove_tower`),
`fs_towers.cpp process_tower`, `fs_powers.cpp`; the replay `bloonsim/replay/mapping.py` (event 29). Check:
`tests/fast/test_redeploy_native.py` (no recorded game of the pool has an event 29).

## The order (the owner, the other client, the replay)

- `CRedeployTowerTask` ctor @0x1004445c8, Clone @0x10044472e: no fields of its own. `FireAt` @0x1004445f6 only
  opens `InGameTowerSelectionScreen` with (the weapon's user tower, the weapon, enter-cooldown flag 1); `Process`
  @0x1004446fa ends the task. The weapon (`HeliPilotAircraft/Redeploy.weapon`, slot 7 of the x/4 aircraft:
  ManuallyFired, CooldownTime 60, no StartsOnCooldown) reaches it only through the ability button (the IDLE weapon;
  Deactivated Abilities disables the button). `UseAbility` never reaches it (`abilities.aircraft_ability_slots`).
- `CInGameTowerSelectionScreen::GetValidTowers` @0x1004e23be: the towers within 65 of the tap (`GetTowersInRange`),
  not the aircraft itself, no aircraft (+0x100), and none of: type 0x2000 (MonkeyVillage) or 0x4000 (BananaFarm) at
  any level, type 0x800 (SuperMonkey) with path-1 level +0x190 >= 4. `Input` @0x1004e2b5e: the nearest with d^2 < 4224
  is picked; while dragging, `CMap::CanPlaceTower` of the tower moved to the pointer (then moved back) sets the
  confirm flag; a release with it set: aircraft +0x344 = +0x340, +0x388 = tower id, +0x38c = release point,
  +0x394 / +0x395 / +0x398 / +0x3a0 = 0, +0x3a8 = 1, `SetFlightMode(0x10, true)`, network event 29 (aircraft id,
  tower id, point - pad +0x428 position), then the weapon's `EnterCooldown`. A release without it closes nothing.
- `CNetworkGameController::HandleEvent<29>` @0x10021d55e (the other client and a replay): the aircraft by id; the
  first weapon of type 205 whose state +0x60 != 1 (not in cooldown) enters cooldown; then the same fields as the owner
  (point = offset + pad position) and `SetFlightMode(0x10, true)`. No readiness or placement test.
- `CAircraft::SetFlightMode` @0x10029dd86: mode 0x10 leaves the Pursuit subscription alone; with the carried tower
  found: +0x3a8 = its +0x146 (can be upgraded: Mega Boost's test), +0x146 = 0.
- Sim: `TowerCommand(heli, "redeploy", (x, y), target_tower_id=tower)` = the owner's release (readiness, block, the
  GetValidTowers filter, `can_place` at the drop point without the tower itself); the replay maps event 29 to it.

## The flight (`CAircraft::UpdateMotion` mode 0x10, 0x10029e783-0x10029ec80)

- Waiting (+0x395): +0x398 -= dt, <= 0 ends the wait; goal 0.
- Carrying (+0x394): goal = drop - position; d^2 < 400: carrying off, mode = +0x344; with the tower standing:
  `RemoveMaskModifier` + delete, the tower `SetXY(drop)` (no override in CBaseTower), +0x120 = 1, deselected, +0x146
  = +0x3a8; then `CTowerMovedEvent` (tower or null, moved flag 1).
- Else: the tower gone -> goal 0 (the aircraft hovers in mode 0x10 until the player changes its mode); else goal =
  tower - position; d^2 < 400: the tower moved to the drop point for `CMap::CanPlaceTower(CBaseTower*)` @0x1002273ce
  (mask, or only `DoesTowerOverlap` @0x10016cfa6 for a radius tower placeable anywhere; the overlap test skips the
  tower itself) and back; placeable: +0x394 = +0x395 = 1, +0x398 = 0.3f (0x3e99999a), a `CCircleMapMaskModifier`
  (drop, radius +0x218, flags 1) when +0x217 (UseRadiusPlacement) else a `CAreaMapMaskModifier` (drop,
  CalculatePlacementWidth of +0x21c / +0x220, flags 1) into +0x3a0 and `CMap::AddMaskModifier`, the tower +0x120 = 0;
  not placeable: mode = +0x344, deselected, +0x146 = +0x3a8.
- Every branch then `AvoidOtherAircraft` and the generic move with the goal under the mode now set (none for
  FollowPath; Pursuit speed through the modifiers), as in modes 4 / 8.
- The carried tower: `CBaseTower::Process` @0x1002b2658 does nothing while `CalculateIsEnabled(+0x120)` is false (no
  weapons, no cooldown or lifetime progress, no animation); it keeps its position (the game moves it only at the
  drop), its modifiers, statuses and weapon states. Sim: `tower.enabled`, tested first in `process_tower`.
- `CTowerMovedEvent` with the flag: `CApplyTowerModifierTask::HandleEvent` @0x100399746 (`modifiers.on_tower_moved`)
  and `CBaseTower::HandleEvent(CTowerMovedEvent)` @0x1002b20e4 of the moved tower: GeneratePath of each of its
  aircraft at its position (centre; path of the current index; distance kept). Sim `aircraft.tower_moved`.
- `CAircraft::OnRemove` @0x10029e1ce (the Heli sold, or the aircraft removed): in mode 0x10 while carrying, the
  standing tower `SetXY(drop)`, +0x120 = 1, deselected, +0x146 = +0x3a8, and `RemoveMaskModifier`; no
  CTowerMovedEvent. Before the pick-up: nothing (the tower keeps +0x146 = 0).
- The carried tower sold while carried: at the drop the modifier is neither removed nor deleted, so the drop area stays
  blocked for the rest of the game; the CTowerMovedEvent carries null.

## Map mask modifiers (`CMapMask`, `CAreaMapMaskModifier`, `CCircleMapMaskModifier`)

- `CMapMask::HitTest` @0x10022ab68 (circle) / @0x10022a95e (rect) and `ContainTest` @0x10022a722 / @0x10022a524: a
  box leaving the mask -> false; then `HitTestModifiers` @0x10022ace4 / `ContainTestModifiers` @0x10022a89c: per
  modifier in list order (AddModifier @0x10022a412 appends, RemoveModifier @0x10022b01a erases), one with the asked
  bits in its flags (+0x10) that hits (contains) -> true; else one that contains (hits) the shape -> false; none ->
  the pixels. `CMap::AddMaskModifier` @0x1002273b6 / `RemoveMaskModifier` @0x10022825e forward to the CMapMask.
- `CCircleMapMaskModifier` ctor @0x10022b23a (centre +0x8, flags +0x10, radius +0x30): HitTest(circle) @0x10022b4a4
  (r + R)^2 >= d^2; HitTest(rect) @0x10022b324 centre inside the rect (PointWithinRect @0x100853130, strict) or an
  edge crossing the circle (LineCircleIntersection @0x100852bab as segments: a rect wholly inside the circle with the
  centre outside it does not hit); ContainTest(circle) @0x10022b2e2 r <= R and (R - r)^2 >= d^2; ContainTest(rect)
  @0x10022b268 every corner within R^2.
- `CAreaMapMaskModifier` ctor @0x10022b4d8 (centre +0x8, flags +0x10, size +0x30 / +0x34): HitTest(circle)
  @0x10022b78e the circle centre inside the area (x0 = cx - w/2, y0 = cy - h/2, x1 = x0 + w, y1 = y0 + h) or an edge
  crossing; HitTest(rect) @0x10022b69a |centre difference| <= half sums on both axes; ContainTest(circle)
  @0x10022b5e8 r <= both half sizes and |d| <= half size - r per axis; ContainTest(rect) @0x10022b508 not larger and
  |centre difference| <= half size differences.
- With a BLOCK (1) drop area: a land, water or amphibious tower overlapping it is refused (its BLOCK HitTest hits);
  a path tower inside it is refused (its PATH HitTest is decided false), across its edge the pixels decide. Every
  placement test of the field goes through it: `placement.can_place` (towers, CreateTower placements) and the track
  powers' `track_power_mask_ok` (`fs_actions.cpp mask_allows`, `fs_powers.cpp placement_ok`).
- `CChangeTerrainTask` (ctor @0x1003b4880, Clone @0x1003b4a48, FireAt @0x1003b4b08, ApplyModifier @0x1003b4b7e,
  HandleEvent(CTowerRemovedEvent) @0x1003b4c26 / (CTowerSpawnedEvent) @0x1003b4cf8, FireSubTasks @0x1003b4d3a,
  Process @0x1003b4e48, Terminate @0x1003b4e8c, RemoveModifier @0x1003b4eae): the other creator of an area modifier;
  no 6.24 data file has a `ChangeTerrain` task (port_q1.md), so it is not reachable and not ported.

## Check (tests/fast/test_redeploy_native.py)

Four 0/4 Helis on park, both engines (Python `Match` and `Rollout(require_native=True)`), 1230 ticks, digest-equal
every tick, no Python tick. Dart 0: picked up at +112 (disabled, still at (167, 25); a Dart placement at the drop
point refused by the mask modifier), set down at +192 at (223, 53), enabled, +0x146 restored, the Heli back in
FollowPlayer. Dart 1: its drop point taken by a Dart at +33, the pick-up test fails at +91 (stays at (223, 25)).
Heli 2 sold at +79 while carrying: Dart 2 set down at (104, 67). Dart 3 sold at +100 while carried: its drop area
(circle r 8 at (41, 74)) stays on the map. A second order on a cooling-down Heli: ability_not_ready.

## Not done

- No recorded game of the pool (`real_matches_v20`) holds an event 29, so the replay mapping (aircraft id -> placed
  tower, u10 -> target_tower_id, u14 / u18 as f32 offsets from the pad) has not run on a recording.
- The mapping moves the carried tower's stored position at the message, the game at the drop: a tower-relative event
  (aim point, movement target) of that tower between the two would be read against the new position.
- The rect forms' modifier loops `HitTestModifiers` @0x10022aab8 / `ContainTestModifiers` @0x10022a672 were not read
  (the rect HitTest / ContainTest bodies: port_q2.md); the sim gives them the circle forms' structure.
- Whether the upgrade screen reads +0x146 (a carried tower's upgrade button) was not read; the sim's UpgradeTower
  does not test it (Mega Boost does).
