# Aircraft (Monkey Ace, Heli Pilot): binary readings (IDA, Hex-Rays, 2026-11-25)

Database `game_data/ida/round.i64`, `tools/ida_run.py --db round`. Sim: Python `bloonsim/engine/aircraft.py`,
`bloonsim/engine/subtowers.py`, C++ `bloonsim/cpp/full/fs_aircraft.cpp`. ES = `docs/simulator/engine_semantics.md`
§6.3a (earlier readings, trace-verified).

## Creation and placement
- `CAircraft::CAircraft` @0x10029d8f8: path index +0x360 = 0, on-path +0x364 = 1, distance +0x368 = 0, curve flag
  +0x438 = 0, patrol index +0x3c0 = 0. Sim `AirState` defaults (aircraft.py:298-322): same.
- `CBaseTower::SetupAircraft` @0x1002b415e, for every +0x128 aircraft: `CAircraft::Init` @0x10029dc5a
  (`CBaseTower::Init`, `SetFlightMode(mode, true)`, two debug circles; with the curve flag:
  `FindTargetFromParentMode` + `GenerateCurveToTarget`), then `GeneratePath(tower position)` @0x10029eee4: centre +0x374 =
  the tower position, path = `CreateFlightPaths` set up with the current path index +0x360. `GeneratePath` does not touch
  the distance or the on-path flag. Callers: `tower_placement::complete_placement` (0x10053db81), the remote placement
  `CNetworkGameController::HandleEvent<15>` (0x10021c69e), `CTowerPlacementScreen::FillScreenWithTower` (0x10053b4ea),
  `CGameProfile::Load` (0x100249cb4) and `CTowerFactory::ApplyTowerUpgrade` (0x1000a39c9). Sim
  `init_list_aircraft` (aircraft.py:413-429): same values.
- `SetFlightMode(mode, notify)` @0x10029dd86: stores +0x340; with notify, Pursuit (0x20) subscribes `SPursuitInfo`,
  every other mode unsubscribes it; RedeployTower (0x10) also saves and clears the carried tower's +0x146. Sim
  `set_flight_mode` (aircraft.py:403-408): pursuit target dropped for every other mode; RedeployTower not modelled
  (ES §6.3a).

## Upgrades
- `CTowerFactory::ApplyTowerUpgrade` @0x1000a2f08 calls `SetupAircraft` only when the upgrade has an `Aircraft` list
  (0x1000a39c9, after `AddAircraft`; with the replace flag `ClearAircraft` first). No `.upgrades` file in
  `game_data/Assets/JSON/UpgradeDefinitions` has an `Aircraft` key: Ace and Heli upgrades are `IsAircraftUpgrade`
  and apply to the plane (the aircraft branch reads `AircraftSpeed` into +0x434 and `FlightMode` /
  `AvailableFlightModes` into +0x460). So an upgrade leaves the plane's position, path, distance and centre as they
  are. Sim: an upgrade changes the plane's resolved body only; the flight state is kept. Same.

## Per tick
- `CAircraft::Process` @0x10029e278: `CBaseTower::Process` (weapons, lifetime), then the curve target (+0x458) and
  the pursuit target (+0x408) are dropped when their popped flag (+0x2fc) is set, then `UpdateMotion` @0x10029e2dc.
  Sim `update_motion` (aircraft.py:869-907), called after the plane's weapons: same order.
- FollowPath (mode 1):
  - curve flight (+0x438): `dist += speed(+0x434) * dt`; with no curve left: a new target from
    `FindTargetFromParentMode` (dist and curve index reset, `GenerateCurveToTarget`) or the remove flag +0x184; else
    `t = dist / length`; `t >= 1`: `dist -= length`, next curve, no move in that tick; else position = the curve
    point, angle = `RadToDeg(atan2 of the step wrapped to [0, 2π)) + 90`. Sim `_curve_flight` (aircraft.py:770-795):
    same branches.
  - a path (+0x358): on path -> `UpdateMotionOnPath`, off path -> `UpdateMotionOffPath`.
  - no path, with an attached object +0x428: position = that object's, angle 90. Sim `_follow_path`
    (aircraft.py:759-763): the parent tower's position, angle 90.
- `UpdateMotionOnPath` @0x10029f142: `dist = f32(f32(speed / radius) * dt) + dist`; `CPath::Move(dist)`; when
  `dist > length`: remove flag with TerminateAtEndOfPath (+0x37c), else `dist -= length` and `Move` again; direction
  +0x36c = the segment direction normalised when its length is not 0; position = centre + radius(+0x430) * point;
  angle = `atan2(dy, dx)` wrapped to [0, 2π), then to [−π, π], `f32(f32(a * 180) / π) + 90`. Sim `_on_path`
  (aircraft.py:798-817): same arithmetic and order.
- Patrol (mode 2): goal = patrol point [idx]; `d² < 400` switches idx 0 <-> 1. FollowPlayer / LockInPlace (4 / 8):
  goal = movement target +0x380 − position. Sim `update_motion`: same.
- The tower vector (`CTowerManager::Process` @0x10016de4c): per tower, `RecombineTowerModifiers` when +0x210 is set,
  the vfunc `Process`, then removal when +0x184 is set (`CTowerRemovedEvent`), in vector order; pending towers are added
  after the loop and the vector is draw-sorted.

## Not re-read in this pass
`UpdateMotionOffPath` @0x10029f35c, `AvoidOtherAircraft` @0x10029f8f8, `UpdateRotationToTarget` @0x10029fa6a, the
generic move and Pursuit (0x10029eb12 onwards), `GenerateCurveToTarget` @0x10029df00, the C++ copies in
`fs_aircraft.cpp`, the place of the aircraft manager in the tick (`CGameSystemPointers::Process`); ES §6.3a holds the
earlier readings and the trace checks (btdb_20261017_213437 exact at tolerance 0).
