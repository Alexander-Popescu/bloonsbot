# The frame and the weapon (IDA, BTDB-Steam v6.24)

Hex-Rays output in `game_data/ida/out_frame/` (database `frame`). Addresses are function starts unless a range is
given. "Sim" = `bloonsim/engine` (Python) and `bloonsim/cpp/full` (C++ twin).

## 1. One simulation tick

`CGame::Process` @0x100213f60: unless `+0xe15` (game over) is set, `CGame::ProcessGame`; then (type 0 games only,
`+0xe10 == 0`) the network flushes: collectables when `+0xed0 += dt >= 0.2`, cash/income (`SOpponentEcoData`, 66)
when `+0xed4 += dt >= 0.5` and a value changed.

`CGame::ProcessGame` @0x10021414a, in order:
1. `CGameSystemPointers::Process` @0x1000c4718: `vt+0x28` of `+0xe0` (CBloonManager), `+0xe8` (CWeaponTaskManager,
   dt), `+0xf0` (CTowerManager, dt), `CRoundManager::Process` (`+0xf8`), `vt+0x28` of `+0x108` (CAircraftManager),
   `CWeaponTaskManager::CleanTargets`.
2. `CMap::Process`.
3. `CGameProfile::Process` (power trackers, match clock).
4. Type 0 with `+0xea8` set: empty-region report (`SOpponentDeclaredEmptyRegions`, 58) every `+0xeac` s when the
   count of towers that are not Village (0x2000), Farm (0x4000) or Supply Drop Plane (0x10000000) is at least
   `+0xeb4`, or a ManualPassive (0x80) tower exists.
5. The `+0xe48` object list (`vt+0x18`, removed when `obj[47]+0x70 == 0`), particle emitters.
6. Lose-lives grace timer (`+0xe18` / `+0xe1c`): `AddHealth(-rules+0x174)`, `CLostGameEvent` at 0 lives.
7. Round-end check: round index >= 0, `HasRoundFinishedSpawning`, round flag `+0x40`, not lost, not `+0xe17` →
   `CRoundEndedEvent`.

Tower type bits (`CTowerFactory::CTowerFactory` @0x10003605c, name list order, `1 << index`): TestTower 0x1, Dart
0x2, Tack 0x4, Sniper 0x8, Boomerang 0x10, Ninja 0x20, Bomb 0x40, Ice 0x80, Glue 0x100, Buccaneer 0x200, Ace 0x400,
Super 0x800, Apprentice 0x1000, Village 0x2000, Farm 0x4000, Mortar 0x8000, Dartling 0x10000, SpikeFactory 0x20000,
HeliPilot 0x40000, Engineer 0x80000, Bloonchipper 0x100000, Sub 0x200000, Cobra 0x400000, RoadSpikes 0x800000,
ExplodingPineapple 0x1000000, AcePlane 0x2000000, AircraftCarrier 0x4000000, PhoenixPlane 0x8000000,
SupplyDropPlane 0x10000000, HeliPilotAircraft 0x20000000, sentries 0x40000000 / 0x80000000, then the powers.

Sim: `engine/phases.py:63-73` has the same order inside one slot (BLOONS, TASKS, TOWERS, ROUND_SPAWNING, AIRCRAFT,
CLEAN_TARGETS, PROFILE, ROUND_END_CHECK, INCOME). Matches. `CMap::Process` (props) and the visual lists are not
modelled.

### Where inputs land
- `CGameScreen::Process` @0x1004ce6fe (one call per rendered frame): spectators go to `ProcessSpectating`. Each
  controller's `vt+0x10` with the frame time (`CPlayerGameController::Process` @0x100223032 only counts a 2 s
  `NetworkTick`; `CNetworkGameController` uses `CGameController::Process` @0x10021b09a). Then the fixed-step loop:
  `acc(+0x1124) += frame_dt × +0x1128 × +0x112c`, `acc = min(acc, 6 × step)`, and while `acc >= step(+0x1120)`:
  `UpdateRoundStartTimer`, then for slot 0 then slot 1 `CGame::Process(game, step)` and that slot's controller
  `vt+0x18` (`CPlayerGameController::FixedProcess` / `CNetworkGameController::FixedProcess` @0x10021c32a: income),
  then `ProcessSuddenDeath`; `acc -= step`; a remainder below 0.001 is zeroed. So a frame runs 0 to 6 steps.
- No input or network message is applied inside that loop. The other player's messages: `CBloonsTD5Game::DrawView`
  @0x100021b2e calls `CApp::DrawView` (0x100021b6c; the screens, i.e. the step loop above), later
  `CEventManager::ProcessQueue` (0x10002224a) and then `CBloonsTD5Game::ProcessNetwork` @0x100024aa2 (0x1000224f0),
  which polls the queue (`CLegacyNetworkQueue::Poll`) and runs `NetworkMessageTranslator` @0x1000570bc for each
  message; that function uses `CEventManager::SendEvent` only (synchronous), so the `CNetworkGameController`
  handlers (`HandleEvent<15>` build, `<16>` sell, `<17>` upgrade, `<23..>` sends, abilities, target mode, ...) run
  there: after this frame's steps, before the next frame's first step.
- Local input (tap / button handlers that call PlaceTower, UpgradeTower, Sell, target mode, the send buttons): not
  decompiled; `CApp::DrawView` was not opened, so whether input dispatch comes before or after the screens' Process
  inside it is not settled. Either way it is between two steps.
- So an action made at wall time t takes effect at the start of the first step of the next frame that runs a step
  (local input: that frame or the next one; a network message: the frame after the one whose `ProcessNetwork`
  polled it). No other queue or delay in the client.
- Sim: actions are applied at the start of a tick, before both fields (`Phase.APPLY_ACTIONS`,
  `match/match.py:433` `apply_pending_actions`, stamped by `Match.submit` `match/match.py:295`). The replay seat
  stamps a recorded input at its recorded tick, a send / cross-field power at the sender's click and delivers it at
  the arrival tick + 1 (`players/pro.py:564-576` `due`, `:85-95` the rules). Consistent with the binary: both apply
  between steps; the binary's frame grouping (up to 6 steps per frame) is not modelled, the record's tick stamps
  carry it.

`CTowerManager::Process` @0x10016de4c: an error is logged when the begin-placed list (`+0x28`) holds more than one
tower; towers being placed are only recombined (0x10016e0d0-0x10016e0f9), never processed. For each tower of
`+0x8` in vector order: `RecombineTowerModifiers` when `+0x210` is set, `vt+0x18` (`CBaseTower::Process`), then a
tower with `+0x184` set is removed at once (`CTowerRemovedEvent`, DecRef, erase). Then `DeleteUnreferencedTowers`,
the `+0x40` list (towers created this pass) joins with `vt+0x10` and the draw sort, a 0.5 s network timer.

A tower bought in tick N (from the action applied before `CGame::Process`) runs `CBaseTower::Process` in tick N:
its idle weapon finds a target and `BeginFiring` puts it in wind-up with timer 0; the wind-up first counts in tick
N+1, so the earliest shot is tick N+1 (FireDelay <= dt). Sim: same (actions at tick start, new weapon IDLE).

## 2. The weapon

### CBaseTower::Process @0x1002b2658
- `CalculateIsEnabled` false: nothing (timers freeze).
- `+0x328` / `+0x32c` TowerLifetime counts down only while the round flag or SandboxGame is set; `<= 0` sets `+0x184`.
- Without FiresWeaponsInSequence (`+0x275`): every slot with a weapon in slot order: enabled flag
  `weapon+0x48 = CalculateWeaponSlotEnabled(slot+0x10)`, then `ProcessWeapon`; a fire (`ProcessWeapon` returns 1)
  counts `+0x31c`.
- With it (0x1002b26f4-0x1002b2935): for each group g of `+0x290` (FiringSequence), slot = group[`+0x2a8`[g]]; when
  that slot exists and has a weapon: enabled flag, `ProcessWeapon`; the index advances (mod the group size) when it
  fired (also `+0x31c` += 1), or when the enabled flag is clear, or when TotalAmmo (`+0xfc`) > 0 and ammo (`+0x10c`)
  == 0. Then every slot whose weapon is ManuallyFired (`+0xf7`) runs (enabled flag, `ProcessWeapon`), listed in a
  group or not. All other slots only `UpdateAnimation`.
- Tower facing from the TargetsIndependently weapons (`+0x261`), `+0x186` sets `+0x184`, real-time Duration
  (`+0x17c` / `+0x180`), FireCounterReached (`+0x31c >= +0x318`), a 0.5 s `vt+0x1b8` call.

Sim before the fix: `towers.runnable_slots` listed the current slots of all groups (deduplicated) and the
ManuallyFired slots not listed in any group, and ran them in slot order; `weapons.fire` advanced every group whose
current slot was the fired slot (`towers.advance_sequence`), also for fires outside the weapon loop (placement
sequence, round start), and not when MaxShots refused the Fire; a disabled or empty current slot stalled its group.
Fixed (`towers.run_weapon_slots`, `fs_towers.cpp run_weapon_slots`).

### CBaseTower::ProcessWeapon @0x1002b2d96
1. `CalculateIsEnabled` or `CalculateIsFunctionallyEnabled` false: return 0 (no target, no Process).
2. `+0x186` set: `weapon vt+0x70` (Fire) first.
3. Filter: the weapon's TargetingFilter (`+0x1a8`); camo = `weapon+0xe9` if `+0xe8` (CanSelfTargetCamo present),
   else `CalculateCanTargetCamo(tower+0x260)`; no camo adds the exclude term (2, 0x800, 1).
4. Search position: the tower; a TargetsIndependently weapon (`+0x12c`) uses tower + 0.1 × (launch − tower)
   (`xmmword_100b1a000` = 0.1f, 0.1f). Range = `Mod.TargetRange(weapon+0x18c)`.
5. `FindTarget`. None, CanSpotFromOtherTowers (`+0x19b`) and a non-empty bloon list: the field's towers sorted by
   distance (`std::sort`, `SSortTowersByDistance`); each one not itself, enabled, functionally enabled, `+0x184`
   clear, CanSpotForTowers (`+0x147`) set; a HeliPilot (0x40000) is replaced by its first `+0x128` child; search from
   its position with `GetDrawTargetRange`; when this weapon lacks camo and the spotter has
   `CalculateCanTargetCamo`, the camo term is removed for that search (put back on a miss). The first hit wins and
   `tower+0x148` = the spotter.
6. `weapon+0xc8` = target; `weapon vt+0x58` (`CWeapon::Process`), with `tower+0x260` = 1 during it when the hit came
   through spotter camo, then `tower+0x260` = 0 (0x1002b3227-0x1002b3242); `tower+0x148` = 0.

Sim before the fix: spotters were kind "tower" only (sub-towers left out), no enabled / removal test, the
spotter's first weapon's range instead of `GetDrawTargetRange`, the HeliPilot pad instead of its helicopter, and
this tower's camo only. Fixed (`weapons.find_weapon_target`, `fs_weapons.cpp find_weapon_target`).

### CWeapon::Process @0x10036cfd8
Fields: state `+0x60` (0 wind-up, 1 cooldown, 2 idle), timer `+0x68` (float32, `+= *dt`).
- Round flag (`CRoundManager+0x40`) clear and not Sandbox, with ManuallyFired (`+0xf7`) or StartsOnCooldown
  (`+0x188`): return 0.
- A target with `+0x2fc` (popped) is cleared.
- State 0: `timer += dt`, `RotateToFaceTarget`; `timer >= Mod.FireDelay(+0x190)` → Fire (`vt+0x70`),
  `EnterCooldown` (state 1, timer 0), return 1.
- State 1: `timer += dt`; `Mod.AbilityCooldown` (ManuallyFired) or `Mod.Cooldown` of `+0x194`; when
  `CD' − timer <= 0` and (ManuallyFired, or enabled `+0x48` clear, or `tower+0x244 & DisabledOnTargetModes(+0x1a0)`,
  or `BeginFiring(target)` false, or FiresOnRoundEnd `+0x160`) → `BecomeIdle` (state 2, timer 0).
- State 2, enabled, not ManuallyFired, mode not disabled, not FiresOnRoundEnd: `BeginFiring(target)`.
- The wind-up does not read the enabled flag.

`CWeapon::BeginFiring` @0x10036d284: allowed when (target set and not popped, or RequiresTargetToFire `+0xf6`
false, or CanFireWithNoTargetsAndRoundInProgress `+0x12d` with the round flag or Sandbox) and (TotalAmmo `+0xfc`
< 0 or ammo `+0x10c` != 0): `WeaponStartedFiring` when AnimatesTower (`+0x119`), state 0, timer 0,
`RotateToFaceTarget`. Refused: when ammo == 0 and DisableSlotWhenOutOfAmmo (`+0x198`), `slot+0x10` = 0.
`EnterCooldown` @0x10036cb88: state 1, timer 0. `BecomeIdle` @0x10036d1e4: state 2, timer 0, `WeaponBecameIdle`.

Sim: `weapons._process_weapon` / `begin_firing` and `fs_weapons.cpp process_weapon_inner` / `begin_firing` match,
except DisableSlotWhenOutOfAmmo (not modelled; data: `DartlingGun/RocketStormRockets.weapon`). Fixed.

## 3. Target selection

`CBaseTower::FindTarget` @0x1002b338c: mode = weapon `+0xf0` when `+0xec` (SelfTargetMode) is set, else
`tower+0x244`. First 1 → `GetFirstBloon(pos, r)`; Last 2 → `GetLastBloon`; Close 4 and AnyInRange 16 →
`GetClosestBloon`; Strong 8 → `GetStrongestBloon`; Any 32, ManualActive 64, ManualPassive 128 → global
`GetFirstBloon()`; Arc 256 → `GetBloonsInRange`, the bloon with the smallest |angle − (tower `+0xbc` − 90°)| in
radians wrapped to [−π, π] (strict `<`, so the first such bloon in list order wins a tie), below
`½ · Mod(weapon+0xd8 × 2)` (`vt+0x68`); 3, 5, 6, 7, None 512, Submerged 1024 and others → none.

The getters (decompiled: `GetFirstBloon(pos, r)` @0x10010781c, `GetLastBloon` @0x100107be2,
`GetStrongestBloon(pos, r)` @0x100107fbe, `GetClosestBloon` @0x1001084bc, `BloonCompare_DistanceThenStrength`
@0x100109397, `BloonCompare_StrengthThenDistance` @0x100109525):
- Search point: the `CVec2` handed in (tower position, the 0.1 launch offset of a TargetsIndependently weapon, or
  the spotter's position). Window: columns `clamp(floorf((x ∓ r) / cellw) ∓ 1, 0, 23)`, rows likewise (0..15),
  x outer, y inner; cell lists at `+0x88 + 256·x + 16·y` (distance order) / `+0x1888` (strength order), overflow
  `+0x3088` / `+0x3098`.
- Eligible: `+0x2fc` clear, `+0x2f8` clear, `+0x2f9` set. In range: `(HitAddon + r)² >= dx² + dy²` (float32, bloon
  position `vt+0x108` minus the search point; the bloon Radius is not used). Then `CTargetingFilter::Filter`
  (the filter the caller put at `CBloonManager+0x48`).
- `DistanceThenStrength(a, b)`: equal distToEnd → `RBE(a) > RBE(b)` (unsigned); else `distToEnd(a) < distToEnd(b)`.
  `StrengthThenDistance(a, b)`: equal RBE → `distToEnd(a) < distToEnd(b)`; else `RBE(a) > RBE(b)`.
- First: per cell, a node that does not beat the best ends the cell; the first eligible in-range filtered node
  becomes the best and the scan moves to the next cell; overflow last: non-beating nodes skipped, the first passing
  node is returned.
- Last: lists walked backwards; a node that beats the best (DistanceThenStrength) ends the cell; overflow walked
  backwards, beating nodes skipped, the first passing node returned.
- Strong: strength overflow first (its first passing node is the initial best, no compare), then the strength
  cells; a node that beats the best (StrengthThenDistance) and passes becomes the best and ends the cell;
  non-beating nodes are skipped.
- Close: every passing node of the window cells, then of the overflow; `best_d2 >= d2` replaces (initial
  1e37), so an exact tie goes to the node scanned later.
ES §4.2-4.3 is confirmed line by line. Sim: `targeting.rows_in_range` (`d2 <= (r + hit_addon)²` in float32,
`targeting.py:242-246`), `scan_distance_grid` (First / Last), `scan_strength_grid` (Strong), `find_target` Close
(`targeting.py:393-399`, last minimum in scan order), and the C++ `target_scan` (`cpp/ccore.cpp`): same rules for First, Last, Close.
Strong for a tower weapon is the global maximum over the in-range rows (`find_target`, `targeting.py:400-404`; the
C++ `target_scan` code 3), not the strength-grid scan; `scan_strength_grid` (`targeting.py:552`, windowless) serves
only the aircraft (`engine/aircraft.py:590, 751`, `fs_aircraft.cpp:254`). The two pick different bloons only among
equal file RBE whose distance order changed after `RebuildGrid` in the same tick (tasks phase: MoveToPath,
Distraction, Tornado), as ES §4.2 notes. Changed in port A: Strong now runs the windowed strength scan
(`targeting.scan_strength_window`, `ccore.cpp target_scan` code 3, `fs_targeting.cpp scan_strength_window`).

## 4. The Monkey Sub case (DUDOPGU, defender slot 1, ticks 11300-12000)

Lives lost in the window and pops per Sub (`side.stats["pops_by_tower"]`), from the `validity_seats.py --rush`
window (scratch script, base record game):

| code | lives lost (record 26) | Sub 5069 (0/2) | Sub 27 (1/2) | Sub 7618 (0/1) |
|---|---|---|---|---|
| rush-cost (before) | 83 | 379 | 423 | 57 |
| ida-frame (after the weapon-loop fix) | 83 | 379 | 423 | 57 |

All three Subs have Twin Guns (FiringSequence `[[0, 1]]`, both slots enabled, unlimited ammo): the old and the new
loop run the same slot each tick there, so the sequence fix does not change this case. The 57-life gap has another
cause (not found in this pass).

## Not covered here
- `CApp::DrawView` and the local input handlers (the order of input dispatch and the screens' Process in a frame).
- `tower+0x186` (Fire in ProcessWeapon, removal in Process) and `+0x31c` / `+0x318` FireCounterReached: field names
  not identified; the sim has neither.
- `tower+0x260` is set to 0 (not restored) after a spotter-camo Process; the sim restores the previous value.
- The sequence index `+0x2a8` when FiringSequence changes by upgrade; the sim resets it to 0.
- The spotter sort is `std::sort` (not stable); the sim breaks distance ties by tower id.
