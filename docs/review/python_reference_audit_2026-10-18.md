# Python reference audit: oddities flagged by the C++ porters (2026-10-18)

Scope: the items the package 2 / 6 / 7 porters were told to mirror and report (PERFORMANCE.md §9.5-9.8 "Python
reference notes", cpp_resync_b rows), plus the open items left by the trace rounds (ROADMAP "Still open",
powers/track.md §4). For each one this report gives the Python code, what the binary says, what the existing traces show,
a verdict and an action. Report only: no engine, test, golden or other doc was changed.

Updates 2026-10-19 (branch `sim-a-audit`, ROADMAP A14): E3 closed by T3 (matches the game), E5 scanned by T5 (no case
observed), N2 / R4 marked not closable under Boosts Only, the session-S recordings (R1-R3, R5-R8, T8) have pending
tests ready.

Updates 2026-10-21 (branch `sim-s-audit`, session S recorded: `sandbox_park_S` =
`validation/btdb_20261021_120854_park_Sandbox_m1.btrace`, 16 381 ticks, and the top-up `sandbox_park_S2` =
`validation/btdb_20261021_135056_park_Sandbox_m1.btrace`, 11 969 ticks; recorder v5, park, local slot 1): **R1
confirmed** (the pile pops camo bloons), **R3 confirmed** (one more sentry Process, fixed [s-sentry]), **R5 decided**
(the first bolt gets no bloon, fixed [s-bolt]), **R6 decided** (the out-of-range slot is 0.0, the knob default),
**T8 observed** (no exact-y tie, order = the stable sort), **R2 / R7 / R8 no data** (what a top-up must contain is in
the test's skip reasons and below). Both traces diff clean against the sim: S on every compared field through tick
16351 (then only the local income timer, one dt, a leave-match artefact), S2 on all 11 969 ticks
(`tests/trace_real/test_sandbox_session_s_diff.py`, `test_sandbox_audit_session.py`).

Updates 2026-10-21 (branch `sim-p-audit`, session P recorded: `private_wattle_P1` =
`validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace`, a live online private match, the recording
client the guest slot 1, 18 168 frames): **R8 closed** (the pursuit follows a regrown bloon; fixed [p-pursuit],
item 1 below). The trace diffs clean on both slots through the game-over frame 17973 in the new client mode.

Evidence used:
- `docs/simulator/engine_semantics.md` (ES), `cpp_resync_b.md`, `research/maps/placement.md`, `docs/simulator/powers/track.md`;
- new disassembly of `game_data/bin/BTDB-Steam` (6.24, read-only `objdump`), quoted below where it settles a point;
- the real traces in `game_data/traces/` (read with `bloonsim.trace.reader`; scratch scans, not committed) and the
  tests that replay them.

Verdict scale: **matches game** (binary and/or trace agree with Python on everything reachable), **unverifiable**
(current evidence cannot decide), **probably wrong** (the binary disagrees with Python on a reachable case).

## Summary table

| # | Item | Verdict | Action |
|---|---|---|---|
| 1 | aircraft `_live_row` dead `first_child` map | pop case matches game (59 of 59, S 70 of 70, P 237 of 239 target losses are step-0 re-picks); regrow case **probably wrong, confirmed and fixed** (R8, session P 2026-10-21: the pursuit follows the regrown bloon, P 16809 and 17039, non-zero steps toward the new bloon) | fixed [p-pursuit]: `aircraft.on_bloon_upgraded` from `bloons._regrow` (Python + C++), the dead scratch lookup removed; `tests/verify/test_heli_pursuit_regrow.py`, `test_private_park_powers.py`; goldens unchanged, `semantics-v1` must move |
| 2 | `_process_flying` without `global_range` | matches game | doc fix (B-165, towers.py docstring) |
| 3 | `flight_path` before first motion freezes the plane | matches game (binary) | optional match-layer rejection |
| 4 | off-path flight not clamped | matches game (binary) | none |
| 5 | `_move_rotate` keeps the last centre | matches game (reachable cases) | doc fix (B-100) |
| 6 | `_angle_off` double heading vs float32 dir | probably wrong at the float32-ulp level only | optional exact port |
| 7 | Harpoon `_cutoff_now` `carried=None` fallback | matches game (case unreachable) | none |
| 8 | `side.homing` keeps dead projectile ids | matches game (observable behaviour) | none |
| 9 | CreateTower adds `dir` from RandomFire (2 x offset) | probably wrong, unreachable in 6.24 data | fix when convenient |
| 10 | sentry weapons synced to the base spec first | matches game for 6.24 data | none |
| 11 | sentry in `parent.children`, removed with the parent at once | **was wrong, fixed** (R3, 2026-10-21: S sentry 10630 listed with `removed` = 1 in the Engineer's sale frame 12486, gone 12487; S2 sentries 10611 / 10613 / 10615 flagged at 4176, gone 4177) | [s-sentry] flag + one more Process, Python and C++; `semantics-v1` must move |
| 12 | orphan sentry draws `clock_seed` | matches game (value is unobservable) | optional cleanup |
| 13 | `round.active` never cleared after round 1 | matches game (binary + 3 traces) | none |
| 14 | Overclock Range 12.5 vs "Range 20" | matches game (file 20 x 0.625) | doc fix (B-130) |
| E1 | Red Hot Spikes camo | **confirmed by R1** (2026-10-21: S pile 611 at 7100 took 39 hits, 12 of them camo Reds / Blues; S2 pile 19 hits, all camo; both clean in the diff) | applied 2026-10-18; no further change |
| E2 | Lightning Bolts first-bolt target | **was wrong, fixed** (R5, 2026-10-21: S use 9321 with 13 camo Reds 20-80 px from the drop point: chain target 0, no bloon hurt in the activation frame; 8690 on an empty field) | [s-bolt] first bolt with no bloon, Python and C++; `semantics-v1` must move |
| E3 | Ninja Sabotage timer one tick (swamp 11896) | **matches game** (T3, 2026-10-19: swamp field 1 ticks 11700-11960, every tick equal; the miss is a replay artefact) | none (`tests/verify/test_ninja_sabotage_swamp.py`) |
| E4 | leak-path DeleteBloon Remove | matches game for 6.24 data | none |
| E5 | Strong-mode grid scan ties | probably wrong (rare ties); **unobserved** (T5, 2026-10-19: no tie case in 3 traces, 21685 Strong-mode target evaluations) | port only when a real case shows (`tools/trace/scan_strong_ties.py`) |
| E6 | Juggerlanche out-of-range shuffle slot | **matches game** (R6, 2026-10-21: both S uses, 9838 and 10324, replace the x 286 slot by x 256 = start + 0.0; knob default 0.0 right; juggernaut order and speeds clean) | none |
| E7 | Dart placeable on park track pixels | matches the binary rule; **unobserved** (R7, 2026-10-21: the 38 Darts of S / S2 all stand on mask 0x0 land, 13-23 px from the path) | R7 top-up |
| E8 | `draw_sort_towers` CanBeOverlapped tie | matches game (tie unreachable); see N3 | none for the tie |
| N1 | new: an expiring tower skips its weapons in Python | probably wrong; **unobserved** (R2, 2026-10-21: S2's two natural expiries, frames 3076 / 3677, had an IDLE gun and no bloon in range) | R2 top-up |
| N2 | new: TowerLifetime runs while the tower is disabled | unverifiable / probably wrong; **not closable under Boosts Only** | recording R4 needs an opponent stun power (FreePowerups private match only) |
| N3 | new: tower draw sort is not stable at 24+ towers | unverifiable; **matches on 9 placements at 24-32 towers** (T8, 2026-10-21: S2's recorded order equals the stable sort every time; no exact-y tie occurred, grid y differ by 0.02-0.6 px) | port only when a tie shows (T8 top-up) |

---

## Aircraft (package 6)

### 1. `_live_row` reads a `("first_child", side)` map that nothing writes

**Python.** `bloonsim/engine/aircraft.py:517-532` (`_live_row`, scratch read at :525); `update_motion` :839-843 drops a
popped pursuit / curve target, and the Pursuit branch :859-870 re-picks with `_pursuit_target` and keeps `v = (0, 0)` for
that tick. No module writes the scratch key, so a popped target is always dropped.

**Binary.** `CAircraft::Process` @0x10029e278 drops a curve target (+0x458) or pursuit target (+0x408) whose popped flag
+0x2fc is set (0x10029e28a-0x10029e2bf) before `UpdateMotion`. `UpdateMotion` Pursuit with +0x408 null jumps to the
re-pick (0x10029e34e-0x10029e358 → 0x10029e6c7), where `v` stays 0. Separately, the pursuit target is the `target`
field (+0x40) of an `SPursuitInfo` at CAircraft+0x3c8 (ctor call at 0x10029d9a8). `SetFlightMode(0x20, true)` calls
`SPursuitInfo::Init` (0x10029ddbb), which subscribes to the Escaped / Popped / Upgraded / Misdirected events
(@0x1002b087e). The handlers:

```
SPursuitInfo::HandleEvent(CBloonPoppedEvent*)   @0x1002b07a4: if (ev+0x8 == this+0x40) this+0x40 = ev+0x10  (first child)
SPursuitInfo::HandleEvent(CBloonUpgradedEvent*) @0x1002b07d4: if (ev+0x8 == this+0x40) this+0x40 = ev+0x10  (new bloon)
SPursuitInfo::HandleEvent(CBloonMisdirectedEvent*) @0x1002b0804: -> null
```

`PopBloon` builds the event with +0x10 = the first entry of the children vector (0x10010b253-0x10010b287). The curve
target +0x458 is outside SPursuitInfo, so it is never redirected.

So the static code would move a pursued target to its first child. ES §6.3a (line 1466) states that rule ("a target
popped later passes to its first child").

**Traces.** `validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace` records the Heli's pursuit target and
position every tick (v4). A scan of field 1 found 59 pursuit-target changes between ticks 3635 and 4606. **Every one of
them has a zero position step in the change tick.** That is the re-pick path (target null at UpdateMotion), not the
redirect. Six of them (ticks 3834, 4413, 4416, 4474, 4475, 4476) leave a surviving child born in that tick, for
example Pink 448 → Yellow 466 at 4413. The new target is that child, reached by the re-pick (`GetStrongestBloon`
chose it), with a zero step. `tests/verify/test_heli_flight_trace3.py::test_whole_trace_matches` replays all 4703 ticks
at tol 0 with the aircraft section compared (position, angle, mode, pursuit). Python's drop and same-tick re-pick
with a zero step reproduces every change.

**Verdict.** Matches the game for pops by projectiles, the only case in the trace. Why the redirect does not show in
the game is not visible statically. One possibility is that the event reaches the observer only after
`CAircraft::Process` has already dropped the flagged target. The regrow case (`CBloonUpgradedEvent` → the new bloon) has
no trace: unverifiable.

**Action.** No semantics change. Doc fix: ES §6.3a line 1466 and the `_live_row` docstring should say that the trace shows
no redirect on pops, and the dead scratch lookup can go (a digest-neutral cleanup). Optional recording R8 (end of
report): a Heli in Pursuit against regrow bloons.

**Status (session S, 2026-10-21): regrow case still unobserved.** S has a Heli in Pursuit over regrow bloons, but only
one bloon regrew a layer in 16 381 ticks and it was not the pursued one; every one of the Heli's 70 pursuit changes
is a step-0 re-pick after a pop, and the diff is clean through all of them. Top-up: regrow Blues / Greens spawned in
numbers (or a 1/0 Heli, which pops slower) so that a pursued bloon survives 3 s after a layer pop and regrows.
`test_sandbox_audit_session.py::test_r8_heli_pursuit_of_a_regrown_bloon` [S] skips with that reason.

**Status (session P, 2026-10-21): R8 closed, the regrow redirect is real and is now in the engine ([p-pursuit]).**
The P trace (`private_wattle_P1`, wattle_resorts, a Heli 2/2 then 3/2 in Pursuit over the opponent's regrow sends)
has 239 pursuit changes: 237 are step-0 re-picks after a pop (the pop case as above), and the two where the pursued
bloon regrew are redirects: frame 16809 Yellow 4359 → Pink 4429 with the step (0.1136, −1.9968), which is exactly the
Pursuit step from (367.4485, 296.2026) toward the Pink's position in that frame (331.891, 29.514); frame 17039 Red
4476 → Blue 4479, step (1.5871, 1.2170). So `SPursuitInfo::HandleEvent(CBloonUpgradedEvent)` reaches the target
before `UpdateMotion` (the regrown bloon is deleted, never flagged popped, so `CAircraft::Process` has nothing to
drop), while a popped target is dropped first and the popped event's compare fails. Fix: `engine.aircraft.
on_bloon_upgraded` called from `bloons._regrow` (C++ `air_on_bloon_upgraded` from `do_regrow`); `_live_row` keeps the
plain liveness (the dead scratch lookup is gone). Before the fix the sim lost the target at 16809, stood still that
tick and ran 2 px behind the game from then on (lives 123 vs 119 at 17641). Tests: `tests/verify/
test_heli_pursuit_regrow.py` (synthetic, Python and the C++ engine digest-equal), `tests/trace_real/
test_private_park_powers.py::test_pursuit_changes_are_repicks_except_the_two_regrow_redirects`. Goldens unchanged (no
golden match has a pursued bloon regrow); `semantics-v1` must move.

### 2. `_process_flying` calls `process_weapon` without `global_range`

**Python.** `bloonsim/engine/subtowers.py:101` (`process_weapon(side, gd, ctx, a, ws, w)`). `weapons.find_weapon_target`
:154-160: without `global_range`, a global mode (Any / Manual*) uses an infinite range and the tower getter.

**Binary.** ES §4.2 (line 453) and the [RE-AIR] comment at `weapons.py:144-147`: `CBaseTower::ProcessWeapon`
@0x1002b2d96 and `FindTarget` @0x1002b338c have no aircraft case. The plane's weapon targets like a tower's, with its own
mode, range and position. The only 1000 literal on the aircraft side is `CAircraft::FindTargetFromParentMode`
@0x10029de16 (Last / Close within 1000 of the parent), which picks the *flight* target of carrier planes, not a weapon
target.

**Traces.** `verify/test_heli_trace2.py`, `test_heli_flight_trace3.py` and `test_ace_trace2.py` match without
`global_range`. No list-aircraft weapon has a global mode.

**Verdict.** Matches the game. B-165's "global_range 1000 for global modes" and the `towers.py:26` / `:688` docstrings
are stale.

**Action.** Doc fix only (B-165, towers.py docstrings). Leave the code as is.

### 3. A `flight_path` switch before the first motion freezes the plane

**Python.** `aircraft.command` :908-912 → `switch_to_path(..., False)` :499-505 keeps `vel` (default (0, 0), AirState
:306). `_off_path` :825-829 rebuilds the velocity as `(cos, sin)(ang) * |vel|` and steps by it, so a zero velocity
stays zero and the plane never moves or joins.

**Binary.** The `CAircraft::CAircraft` ctor zeroes +0x368..+0x377 (`movups [rbx+0x368], xmm0` at 0x10029d972), which
includes the velocity +0x36c/+0x370. `UpdateMotionOffPath` @0x10029f35c computes `|vel|` from +0x36c/+0x370
(0x10029f799-0x10029f7ad). It then writes `+0x36c = cosf(ang) * |vel|` and `+0x370 = sinf(ang) * |vel|`
(0x10029f7d2-0x10029f7f1) and steps by that (0x10029f805-0x10029f825). Only `UpdateMotionOnPath` writes a non-zero
velocity (0x10029f228). So the game freezes the same way.

**Traces.** None (the Ace traces never switch path before the plane's first motion).

**Verdict.** Matches the game. The game cannot get there in practice: the path button is on the upgrade screen, which
needs a frame after placement. In the sim, a bot can send `PlaceTower` and `TowerCommand flight_path` in the same tick.

**Action.** None for the engine. Optionally, a match-layer rejection of `flight_path` while `vel == (0, 0)` (a UI
convention; it changes accepted actions, so only with a semantics move). It is not an exploit: it only harms the
caller.

### 4. Off-path flight is not clamped to the map

**Python.** `_off_path` :828-829 moves without a clamp; `_generic_move` :694-696 clamps.

**Binary.** The only `CMap::ClampPointToBounds` call in `UpdateMotion` and its callees is at 0x10029ebd6, in the
generic move (Patrol, FollowPlayer, LockInPlace, Pursuit). `UpdateMotionOnPath` / `UpdateMotionOffPath` have no clamp
call (scan of 0x10029e2dc-0x1002a0000).

**Traces.** None with an off-path plane near the edge.

**Verdict.** Matches the game.

**Action.** None.

## Movements (package 2)

### 5. `_move_rotate` keeps the last centre when the tower is gone

**Python.** `bloonsim/engine/projectiles.py:1470-1488`. The centre is refreshed from the live tower (:1475-1477) and
otherwise kept.

**Binary.** `CRotateAroundTowerMovement::Process` @0x10040fdb0:

```
0x10040fdbe  rdi = movement+0x8 (projectile); dead (+0xf0) -> clear and return
0x10040fde1  rax = projectile+0xd8 (CWeapon); null -> 0x10040feab: vtable+0x1b8 (OnCutOffEnd), then +0x1b0 (Terminate)
0x10040fdf7  CWeapon::GetUserTower() (= weapon+0x58), angle += Speed*dt*hand
0x10040fe52  centre = GetUserTower()->GetXY() every tick; orbit point; TerminateOnCompletedRevolution test
```

"No tower" means **no CWeapon** (+0xd8 null), which is the power-fired case. For a tower projectile the user tower is a
counted reference (ES §5.x "the CBaseTower object stays alive while referenced", @0x1001f33dc / @0x10016d408). The
orbit therefore keeps the sold tower's last position, which is Python's behaviour.

**Data.** The only RotateAroundTower user is Glaive Lord (Boomerang 4/x), whose projectile has
`TerminateOnTowerRemoved` (cpp_resync_b line 342). `towers.remove_tower` :559-560 kills it with the tower, so the
"kept centre" branch is never reached. No power fires a RotateAroundTower projectile, so the weapon-null branch has no
data either.

**Traces.** None. `ws3/test_tasks.py::test_rotate_around_tower` is a unit test.

**Verdict.** Matches the game in every reachable case. B-100's "no tower -> OnCutOffEnd + terminate" should read "no
CWeapon". Residual (unverifiable): a crosspath upgrade that swaps Glaive Lord's weapon slot would leave the live glaives
with a deleted CWeapon (the "detached" pointer of `towers._detach_tasks`). What the game reads then is undefined, and
Python keeps orbiting the live tower.

**Action.** Doc fix (B-100). None for the engine.

### 6. `_angle_off` uses the double sin/cos of the heading

**Python.** `projectiles.py:1076-1086`: `hx, hy = math.sin(p.heading), -math.cos(p.heading)` (double, not normalised in
float32); `c = f32(f32(hx * f32(dx/ln)) + f32(hy * f32(dy/ln)))`; `f32(f32(acos(c)) * 180 / pi_f)` with a single rounding.
`p.heading` is `atan2(dir.x, -dir.y)` of the stored float32 dir (:1260, spawn :353-355).

**Binary.** `GetAngleBetweenVectors(CVec2, CVec2)` @0x1008d720a: `a /= sqrtf(a.a)` (float32, a = the movement dir +0x60),
`b /= sqrtf(b.b)`, `dot = f32(a.y*b.y) + f32(a.x*b.x)` (float32), `clampf(dot, -1, 1)`, `acosf`, then
`mulss 180.0` and `divss pi_f` (0x1008d72e4-0x1008d72ec), i.e. two float32 roundings.

**Difference.** Three places differ by at most a float32 ulp: the double heading against the float32-normalised dir,
the product rounding, and one rounding against two in the degree conversion. This only matters when the angle lands
exactly on `SeekAngle` (fire-time gate :372-373, `_seek` :1117-1120).

**Traces.** `verify/test_ninja_seek_mine.py` (mine tick 3838, the full 15° turn) and the Ninja / Apprentice trace
tests match.

**Verdict.** Probably wrong at the float32-ulp level. No observable effect expected.

**Action.** Optional exact port (read the stored `m["dir"]`, normalise in float32, float32 dot, `acosf`, mul then div),
bundled with the next `semantics-v1` move, with a unit test against the formula above. No recording needed.

### 7. Harpoon `_cutoff_now` reads `mv.get("carried", p.target_bloon)`

**Python.** `projectiles.py:1593-1612` (read at :1603). There are three callers: Target cut-off :1264, MotionCurve end
:1436 and ReturnToSender return :1584. For a ReturnToSender harpoon, `_move_rts` :1557-1563 terminates as soon as
`carried` is None or dead, before it can reach :1584. Target / MotionCurve movements have no `carried` key, so the
fallback to `target_bloon` applies there.

**Binary.** `CHarpoon::OnCutOffEnd` @0x1003c8200: if +0x320 (the fired-at bloon) is null, it calls vtable+0x1b0
(Terminate). Otherwise it calls `ConstructSubTasks` and fires each sub-task at +0x320's position (0x1003c8212-0x1003c82a6).

**Traces.** `verify/test_buccaneer.py::test_moab_takedown_harpoon_hits_only_its_target_on_return` and the bucc_harpoon
zoo.

**Verdict.** Matches the game. The `carried=None` case cannot reach `_cutoff_now`.

**Action.** None (an optional code cleanup does not change digests).

### 8. `side.homing` keeps dead projectile ids until the bloon's next event

**Python.** `homing_set` :1155-1160 registers the projectile; `homing_event` :1173-1200 pops the bloon's list and skips
dead / retargeted projectiles (`m.get("target") != bid`). A collision clearing (`_target_on_collision` :1146-1152) does
not unregister.

**Binary.** The movement observers subscribe to the bloon events globally and compare the event bloon with their own
target, as `SPursuitInfo` does (item 1). An observer whose target no longer matches does nothing. Python's
bloon-indexed dict gives the same result. The dispatch order is also equivalent: within one bloon's list Python keeps
registration order, and a projectile can join a bloon's list only when the bloon is created (child / regrow) or at
fire time, so registration order equals the game's subscription order for every observer that can match.

**Traces.** The `verify/test_ninja_seek_mine.py` and Apprentice traces match. The recorder stores `CProjectile+0x2e8`,
not `CTargetMovement+0x48`, so the redirect itself is not directly visible (a scan of the mine trace: 3467 popped
recorded targets, all cleared by CleanTargets, none retargeted).

**Verdict.** Matches the game in observable behaviour. The stale ids are digest-only state.

**Action.** None. Pruning on terminate would change digests, so only do it with a semantics move.

## Sub-towers (package 7)

### 9. `create_subtower` adds `dir` to the target point even when RandomFire set it

**Python.** `bloonsim/engine/subtowers.py:233-238`: `x, y = target_point` (RandomFire: origin + offset,
`tasks/core.py:1124`), plus `extra["dir"]` (RandomFire without TargetIsWeaponTaskOrigin: dir = the offset itself,
`core.py:1131-1137`). Result: origin + 2 x offset.

**Binary.** `CCreateTowerTask::FireAt(bloon, pos, dir)` @0x1003b8980 places the tower at `pos + dir`
(`movaps xmm0,[rbp-0x60]; addps xmm0,[rbp-0xa0]` at 0x1003b8a63-0x1003b8a67, then `SetPosition` vtable +0x58 at
0x1003b8ac7). `CRandomFireTask::FireSubTasks` @0x10041c10a calls each child as follows:
- TargetIsWeaponTaskOrigin (+0x1f0): `FireAt(bloon, target, (0, 0))` (0x10041c4b0-0x10041c4ba);
- otherwise: `FireAt(bloon, origin, offset)` (0x10041c4be-0x10041c4c9; `core.py:1132` "CONFIRMED").

So the game builds the shadow at origin + offset, the point the placement search validated. Python builds it one
offset further, at a point nothing checked.

**Data.** `ShadowDouble.weapon` (no TargetIsWeaponTaskOrigin) sits in Ninja slot 4, inactive at every tier: real play
never fires it. The only other CreateTower is `SpawnTurret.weapon` (TargetIsWeaponTaskOrigin true; its dir (0, -1) comes
from the Effect), which `verify/test_engineer_trace2.py` confirms on a real trace.

**Verdict.** Probably wrong, but unreachable with 6.24 data. Effect on matches: none.

**Action.** Fix when convenient: use `tctx.origin` as the base when the dir came from a RandomFire (or add the dir to
the FireAt position as the game does), plus an ES §6.3 line. It changes only the `begin_shadow` zoo digests. No
recording is possible.

### 10. Weapons synced to the base spec before the parent-level `upgrade_seq`

**Python.** `subtowers.py:239` → `towers.create_tower` :255-289 (`_sync_weapons(ctx, t, None, rt, ())` at :285 with the
base `(type, ())` spec), then `subtowers.py:248-251` sets `upgrade_seq = (0,)*p1 + (1,)*p2` and `modifiers_dirty`.

**Binary.** FireAt constructs the base tower through the factory (0x1003b8a41), then calls
`CTowerManager::UpgradeTower(sentry, 0, ...)` parent-ul0 times and `(sentry, 1, ...)` parent-ul1 times
(0x1003b8b46-0x1003b8bf0). Each call applies one upgrade incrementally.

**Data.** `UpgradeDefinitions/MonkeyEngineerSentry.upgrades` and `...SentryTier4.upgrades`: every tier is an empty
TowerUpgrade except Sprockets, a slot-0 `WeaponUpgrade Adjust CooldownTime` (in-place edit, no swap). An incremental
apply therefore leaves the same WeaponState as base weapons read through the upgraded spec.

**Traces.** `verify/test_engineer_trace2.py` (Engineer 648 at 4/0 then 4/2): sentry nails compared tick by tick.

**Verdict.** Matches the game for the 6.24 data. It would differ only if a sentry upgrade swapped a weapon slot.

**Action.** None.

### 11. The sentry is in `parent.children` and is removed with the parent at once

**Python.** `subtowers._create` :164-165 (and `create_tower` :268) append the sentry to `parent.children`. Its comment at
:240-242 says the sentry is not in the +0x128 list. `towers.remove_tower` :542-544 removes children recursively, inside
the sale action, before the TOWERS phase. The reseed, the upgrade RNG copy and MaxAircraft skip it by kind, so this
removal is the only effect.

**Binary.** `CBaseTower::SetParentTower` @0x1002b2070 stores +0x320 and subscribes the sentry to `CTowerRemovedEvent`.
`CBaseTower::HandleEvent(CTowerRemovedEvent)` @0x1002b2098: if the removed tower is +0x320, it nulls +0x320 and **sets
the remove flag +0x184**. Nothing removes it at once. `CTowerManager::Process` @0x10016de4c calls each tower's `Process`
(0x10016dedb) and only then tests +0x184 (0x10016dede) and removes the tower. `CBaseTower::Process` has no early exit on
+0x184 (scan of @0x1002b2658-0x1002b2d0a), so the flagged sentry runs one more Process, weapons included, before it
goes.

**Traces.** None: no recorded sale of an Engineer with a live sentry.

**Verdict.** Probably wrong by one sentry Process (a possible last shot) on the sale of an Engineer with a live sentry.

**Action.** Recording R3. If confirmed: flag the children (`remove` flag) instead of removing them, process the flagged
sentry once in TOWERS and remove it after its Process (ES §6.3 entry, `fs_subtowers.cpp` follows).

**Status (session S, 2026-10-21): confirmed and fixed [s-sentry].** S: Engineer 628 last listed in frame 12485; frame
12486 lists its sentry 10630 with `removed` = 1 (the +0x184 flag, the sentry precedes the Engineer in the vector) and
frame 12487 no longer lists it. S2: Engineer 605 sold at 4176, sentries 10611 / 10613 / 10615 flagged there, gone at
4177. No last shot was observed (all four guns IDLE with no bloon in range), so the "weapons included" part rests on the
binary. Fix: `towers.remove_tower` sets `flags["sold"]` on sub-tower children and nulls their parent (the C++
`air_remove_children` in `fs_aircraft.cpp` likewise); `process_towers` runs the flagged sentry once more and removes
it; `sim_export` writes the flag as `removed` so the diff compares it. Tests: `tests/ws4/test_ws4_abilities_subtowers.py::
test_sentry_outlives_its_engineer_by_one_process`, `test_sandbox_audit_session.py::test_r3_sentry_on_engineer_sale`
[S, S2], the S / S2 whole-trace diffs. Goldens unchanged (no golden match sells an Engineer with a live sentry);
`semantics-v1` must move for this engine change.

### 12. An orphan sentry (parent already removed) draws `clock_seed`

**Python.** `towers.create_tower` :266-276: `parent = side.towers.get(parent_id)` is None for a sentry built by a sold
Engineer's pending RandomFire, so `_clock_seed` draws from the per-side `clock_seed` stream. `create_subtower` :243 then
overwrites `rng_state = 1`. The only lasting effect is one extra draw on the stream that seeds later mid-round
placements.

**Binary.** The factory ctor leaves the tower RNG +0x330 = 1, and CreateTower's FireAt seeds nothing (real trace: every
sentry records RNG 1, `subtowers.py:240-242`). The mid-round seed of a *placed* tower comes from `clock()`, which the
game does not reproduce. The sim's stream is a stand-in for it.

**Verdict.** Matches the game: no observable value differs, because the game's clock seed is not deterministic.

**Action.** Optional cleanup (no draw for `kind="subtower"`). It changes digests, so only do it with a semantics move.

### 13. `round.active` (CRoundManager+0x40) is never cleared after round 1 in a match

**Python.** `match.rounds.complete_round` clears `active` only in Sandbox; `towers._lifetime_runs` :663-667.

**Binary.** ES §2.4 (line 279), CONFIRMED: `CGame::HandleEvent(CRoundEndedEvent)` clears +0x40 only when
SandboxGame == 1 (0x100217994-0x1002179a0). `CRoundManager::EndRound` is called only by `CSandboxHud::ClearBloons`.
So outside Sandbox the flag is 1 from round 1 on. The weapon gate (`CWeapon::Process` @0x10036cff3) and the sentry
lifetime (`CBaseTower::Process` 0x1002b26c7) read it.

**Traces.** Mine Battles TV trace: the old clear made the first divergence at tick 1273; with the flag kept, ticks
1-3020 match (ES line 1878). Park trace: Dartling 717 keeps cycling between rounds 4 and 5
(`verify/test_dartling_park_empty_field.py`). Farm traces: `verify/test_farm_upgrade_trace2.py`.

**Verdict.** Matches the game. The between-rounds freeze of ManuallyFired / StartsOnCooldown weapons happens only before
round 1 and in Sandbox.

**Action.** None.

### 14. Overclock TowerModifier Range 12.5 in the data, "Range 20" in B-130

**Python.** `tasks/special.py:overclock_task` reads the loaded (world-unit) value 12.5.

**Binary.** `CApplyTowerModifierTask::ReadJSON` @0x1003984c2 stores the (0.625, 0.625) scale pair @0x100b10b10 into the
reader (+0x24) right before reading `Range` (0x1003984f1-0x100398522). ES §1.5 table row "TowerModifier Range", and ES
line 196: "Overclock modifier range 20 → 12.5".

**Verdict.** Matches the game. B-130 quotes the file value.

**Action.** Doc fix: B-130 "Range 20 (file) = 12.5 world".

## Earlier open items (trace rounds)

### E1. Red Hot Spikes camo detection

**Python.** `tasks/powers_track.py` `LEGACY_CONTEXT_POWERS`: the RHS pile is fired with `can_hit_camo = False` and no task
reference (powers/track.md §1, line 31-35).

**Binary.** `CWeapon::Fire` @0x10036db8e: `CanHitCamo` = the weapon's `CanSelfTargetCamo` if present, else
`Mod.CanTargetCamo(tower CanTargetCamo)`, which is true for every track tower (0x10036dd7a-0x10036de31). The other
track powers already use it.

**Traces.** Mine Battles TV trace: three RHS piles, none touched by a camo bloon. They cannot show the difference.

**Verdict.** Probably wrong (known, kept for golden compatibility).

**Action.** Fix: drop RHS from `LEGACY_CONTEXT_POWERS`, regenerate the goldens, move `semantics-v1`. Confirm with
recording R1.

**Status.** Applied 2026-10-18 (branch `fix-rhs`): `LEGACY_CONTEXT_POWERS` is empty, the RHS pile gets the full
`power_context` (weapon task reference, `can_hit_camo` True; test `test_red_hot_spikes_hits_camo`). Only the
`easy_vs_meta` golden changed (from tick 3000: the two piles' digested `task_ref` / `can_hit_camo`; no camo bloon
touches them, bloons and pierce identical). Recording R1 still open.

**Status (session S, 2026-10-21): confirmed by R1.** S pile 611 (use 7100, dropped among camo Reds / Blues spawned from
the HUD) took 39 hits, 12 on camo bloons, before it was spent; S2's pile 19 hits, all 19 on camo bloons. The diff is
clean through both piles (bloon health, pierce, pops). `test_sandbox_audit_session.py::
test_r1_red_hot_spikes_hit_camo_bloons` [S: (2 piles, 39, 12); S2: (1, 19, 19)].

### E2. Lightning Bolts first-bolt target

**Python.** Track powers' root Projectile / RBEProjectile / Harpoon tasks get no bloon (`powers_track.root_task_context`).
Lightning Bolts' first bolt keeps the `GetFirstBloon(pos, Mod.TargetRange)` bloon (powers/track.md §1 row "[fix-manual]",
§4 question 5).

**Binary.** `CPowerFactory::FirePowerTasks` 0x10012b817-0x10012b9de picks a target, and `CProjectile::FireAt` stores it
unconditionally. Yet the park trace's three Monkey Acid blobs record target 0 with bloons in range. The cause is not
visible statically.

**Traces.** The park trace loadout has Lightning Bolts, but it was never used.

**Verdict.** Unverifiable.

**Action.** lldb read (break at 0x10012b9de, read rax with bloons in range) or recording R5.

**Status (session S, 2026-10-21): decided by R5, the first bolt gets no bloon; fixed [s-bolt].** S use 9321: 13 camo
Reds 20-80 px from the drop point, the activation frame's chain task has target 0 and no bloon loses health; the
sim (first bolt on the GetFirstBloon bloon) diverged there before the fix. Use 8690 was on an empty field (no
information). Fix: `powers_track.NO_TARGET_ROOT_TYPES` adds `FireOverTime` (the first bolt fires with no bloon, the
later bolts keep `GetClosestBloon`); C++ `fs_powers.cpp` clears `has_target` for `TT_PW_FOT` roots. Tests:
`tests/powers/test_track_powers.py::test_lightning_bolts` (first bolt None, 14 bolts on the near MOAB),
`test_sandbox_audit_session.py::test_r5_lightning_bolts_first_bolt_target` [S], the S whole-trace diff (both uses,
15 bolts each). Goldens unchanged (no golden match uses Lightning Bolts); `semantics-v1` must move.

### E3. Ninja Sabotage ability timer, one-tick miss (swamp tick 11896)

**Notes.** Only ROADMAP line 83 mentions it. No test or ES entry pins it.

**Traces.** In `battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`, field 1 holds Ninja 911 (0/4) with slots 0, 1,
2, 4. Slot 2 is in COOLDOWN, timer 2.65 at tick 11870, rising 1/60 per tick to 3.0833 at 11896, with nothing irregular
in the real record. Slots 0 and 1 alternate as a firing sequence (slot 1 WINDUP at 11892, slot 0 resumes at 11894). So the
miss is on the sim side, but the stock diff stops at tick 2973 on this trace (Heli recording gap), so it cannot be
reproduced from the docs.

**Verdict.** ~~Unverifiable with current notes.~~ **Matches the game** (T3, 2026-10-19, branch `sim-a-audit`).

**Action.** ~~Test T3: a forced-bloon replay of swamp field 1, ticks 11800-11960.~~ Done:
`tests/verify/test_ninja_sabotage_swamp.py`, a forced-bloon replay of swamp field 1 from tick 11700 (the ability is
used at 11711: slot 2 IDLE -> COOLDOWN, shots 1; its `CBloonSpawnedEventWeaponTask` lives 11711-12612) to 11960, with
the sim's own `UseAbility`, status ticking, pop copies (`on_pop`), the regrow copy (`on_regrow`, 5361 -> 5469) and the
spawned bloons added in ROUND_SPAWNING through `on_bloon_spawned`. Evidence, every tick 11700-11960 (261 ticks):

- tower 911 slots 0, 1 and 2 `state / shots` equal and `timer` within 1e-5 (the sabotage cooldown runs 0 -> 4.15 s;
  3.08333 at 11896 in both), the `[[0, 0, 0, 1]]` firing sequence (slot 1's flash bomb at 11893), and the tower RNG
  (two mirror reseeds copied, 11812 and 11932);
- the Sabotage status remaining on all 5033 compared bloon-ticks: the AoE at 11711, every bloon spawned in the window
  (duration = the task's remaining after this tick's TASKS, e.g. Lead 5360 spawned at 11892 with 11.98338, no
  countdown in its spawn tick), the 11895 children of the flash-bombed Leads (remaining 11.93338 kept,
  AllowTimeRemainingOverride) and the regrow;
- the flash bomb's Stun on every bloon-tick but two (5135 / 5137 at 11746, popped earlier in that tick's task list by
  another tower's projectile, so the game's AoE skips them; the replay simulates only 911).

No sim-side miss at 11896. The one-tick miss reappears only as a replay artefact: a bloon popped within the tick by a
tower the replay does not simulate (5072 at 11706, health 0 in the frame) left alive makes slot 0 wind up at 11706,
one tick before the game (control test). The 2026-10-17 note was most likely that kind of artefact. No engine change.

### E4. Leak-path DeleteBloon status Remove

**Python.** A leaking bloon's statuses are dropped without `Remove` (ES line 371).

**Binary.** A leak calls `DeleteBloon` → `ClearStatusEffects(false)` → `Remove` (ES line 369). The only `Remove` with an
effect outside the bloon is `CWeaponStatusEffect::Remove` @0x1001f9108 with FireOnPop / FireOnLastPop / FireOnRemove,
which no 6.24 weapon uses (ES line 370). A shredded bloon cannot leak.

**Verdict.** Matches the game for the 6.24 data.

**Action.** None.

### E5. Strong-mode grid scan ties (tower `GetStrongestBloon(pos, r)`)

**Python.** Tower Strong mode takes the global maximum of (file RBE, then smaller distToEnd) among bloons in range (ES
line 450, "the sim keeps the global maximum here").

**Binary.** `CBloonManager::GetStrongestBloon(CVec2, float)` @0x100107fbe walks the by-strength overflow list (the first
passing node is the initial best), then the by-strength cells in the window. In a cell, a node that does not beat the
best by the **live** `BloonCompare_StrengthThenDistance` (call at 0x1001082a4) is skipped. The first node that beats it
and passes the flags / range-with-HitAddon / filter checks (0x1001082c6-0x10010833e) becomes the best, and the scan
**moves to the next cell** (0x100108345 → 0x10010834d). The lists are sorted at the rebuild. So the result differs from
the global maximum when two equal-RBE bloons in one cell changed distance order after the rebuild (MoveToPath /
Distraction, children appended this tick, different speeds within a tick). Equal RBE is common (same type). The
aircraft getter already has this port (`targeting.scan_strength_grid`, real trace 3771 / 3772); tower Strong does not.

**Traces.** T5 (2026-10-19, branch `sim-a-audit`): `tools/trace/scan_strong_ties.py` rebuilds every Strong-mode
FindTarget of the three Battles TV traces from the frame (range + HitAddon, the weapon's TargetingFilter, camo,
in-tick spawns and pops) and compares the recorded weapon target with the sim's global maximum. Only park field 1 has
Strong-mode towers (Glue Gunners 734 at 2/3 and 740 at 2/2; mine and swamp have none): **21685 target evaluations
(254 shots), 5498 of them with an equal-RBE competitor in the pick's grid cell, all 21685 equal to the sim's pick; no
tie case** (`tests/analysis/test_strong_mode_ties_scan.py`, `@slow`, about 1 min).

**Verdict.** Probably wrong, in rare ticks; **unobserved** in 3 traces (no tie case, 21685 Strong-mode evaluations
scanned).

**Action.** Port tower Strong through the strength-grid scan with the range window (as `scan_distance_grid` does for
First), plus an ES §4.2 update, only when a real case shows: rerun the scanner on every new trace with Strong-mode
towers (session T, the dataset); one `tie_same_cell` row becomes a `tests/verify/` replay and the port.

### E6. Juggerlanche out-of-range shuffle slot

**Python.** Knob `screen_wipe_oob_slot_value`, default 0.0 (powers/track.md §2.2): `std::random_shuffle` swaps in the
never-written 16th slot of the offsets vector with probability 14/15.

**Binary.** Heap garbage by construction (`CScreenWipeTask::FireAt` @0x10060c4c6, shuffle @0x10060c842).

**Verdict.** Unverifiable (the value is whatever the heap holds; it may vary per use).

**Action.** Recording R6, or lldb at 0x10060c81c (dump `*(float**)($rbx+0x200)`, 16 floats).

**Status (session S, 2026-10-21): matches the game (knob default 0.0).** Both S uses (9838, 10324) create 15
juggernauts whose creation x are the grid x 271..481 (local 15..225 plus the field offset 256) with one slot
replaced: x 286 (offset 2) is missing and x 256 = start + 0.0 appears, in both uses. The sim's shuffle gives the same
15 positions in the same order with the same speeds (the diff is clean through both wipes).
`test_sandbox_audit_session.py::test_r6_juggerlanche_out_of_range_slot` [S: ((286.0,), (256.0,)) per use].

### E7. A Dart Monkey can be placed on parts of park's track

**Python.** `data/mask.py:148-149`: land towers need no WATER and no BLOCK pixel. PATH pixels are allowed.

**Binary.** `CMap::CanPlaceTower` @0x1002273ce (research/maps/placement.md §3, lines 40-47): exactly that rule. The
"track clearance" is only the BLOCK band painted in the mask. Mask value 0xA (PATH without BLOCK) exists (§2 line 26,
open point 7 at line 289), so the game's own rule accepts a land tower there.

**Verdict.** Matches the binary rule. It has not been tried in the game.

**Action.** Recording R7 (cheap, decisive). No change expected.

**Status (session S, 2026-10-21): no data.** The six Darts of S and the 32 of S2 all stand on mask 0x0 land, 13-23 px
from the nearest PATH pixel; a refused drop leaves no record, so only an accepted one on a PATH-without-BLOCK pixel
would show. Top-up: a Dart Monkey dropped with its centre on the park dirt path (a mask 0xA pixel, e.g. local (119,
23) or (171, 72)). `test_sandbox_audit_session.py::test_r7_dart_placed_on_park_track_pixels` skips with that reason.

### E8. `draw_sort_towers` CanBeOverlapped tie

**Python.** `towers.py:372-402`: `less(a, b)` = different types → a CBO first, else b CBO last, else `b.y > a.y`. The
sort is stable.

**Binary.** `TowerDrawSort::operator()` @0x10016f064: tower+0x118 (type info) differs → `a+0x215 ? true :
(b+0x215 ? false : y-compare)`; same type → `b.y > a.y` (`seta`). Identical to Python. The non-strict-weak case needs
two *different* CanBeOverlapped types. In 6.24 only `MonkeyEngineerSentry.tower` has `CanBeOverlapped: true` (data
scan), so the case is unreachable.

**Verdict.** Matches the game for the tie. See N3 for a related ordering risk.

**Action.** None for the tie.

## New findings from this audit

### N1. A tower whose TowerLifetime runs out still processes its weapons in that tick

**Python.** `towers.tick_lifetime` :670-682 and `subtowers.tick_lifetime` :54-66 remove the tower and return before the
weapons (`process_tower` :692-693; PERFORMANCE §9.8: "`<= 0` removes and skips the Process").

**Binary.** `CBaseTower::Process` @0x1002b2658:

```
0x1002b26ea  lifetime(+0x32c) -= dt
0x1002b2702  if (0 >= lifetime) word [tower+0x184] = 1      ; remove flag, no branch out
0x1002b2710  falls through into the weapon loop (ProcessWeapon calls at 0x1002b27f0 / 0x1002b2940 / 0x1002b2a1f)
```

The manager removes the tower only after `Process` (0x10016dede). So an expiring sentry gets a last weapon pass in its
expiry tick. The same holds for the real-time Duration path at the end of Process (0x1002b2c67-0x1002b2c91, after the
weapons). Python decrements and removes before the weapons there too, but that only matters for non-aircraft towers
with a Duration. Aircraft already follow the game order (`_process_flying` :97-112).

**Traces.** None. The Engineer trace window (29739-30530) ends before the first sentry expires.

**Verdict.** Probably wrong: possibly one extra sentry shot per sentry life (25 s / 37.5 s).

**Action.** Recording R2. If confirmed: remove after the weapon pass, plus an ES §6.3 line (C++ `sub_tick_lifetime`
follows).

**Status (session S, 2026-10-21): no data.** S's only sentry was sold with its Engineer at 4.4 s old. S2's Engineer
1/0 had five sentries; two expired naturally (frames 3076, 3677) with an IDLE gun and no bloon in range, so their
last Process fired nothing either way (the diff is clean through both expiries, which pins the expiry tick itself).
Top-up: an Engineer 0/0 beside the track with a steady stream of Reds spawned from the HUD for the whole 25 s of each
sentry, over several sentries, until an expiry frame has a target in range.
`test_sandbox_audit_session.py::test_r2_expiring_sentry_last_weapon_pass` [S2] skips with that reason.

### N2. TowerLifetime runs while the tower is disabled

**Python.** `process_tower` :692-706 runs `tick_lifetime` before the `enabled` / `functionally_enabled` checks.

**Binary.** The lifetime decrement sits after `CModifierStack::CalculateIsEnabled` (0x1002b2681-0x1002b2688, false → skip
all of Process to 0x1002b2cfb) and after a system flag test (`[sys+0x1d0]+0x220`, 0x1002b26b1). So a disabled tower's
TowerLifetime does not run. Which effects feed `CalculateIsEnabled` (Knock Out, Team Tower Stun) is not pinned here.

**Verdict.** Unverifiable (probably wrong if Knock Out reaches sentries). **Not closable under Boosts Only**
(2026-10-19): the disabling effects are opponent Sabotage powers (Knock Out, Team Tower Stun), which the target rules
(Assault with Boosts Only: Tower Boost, Bloon Boost, Red Hot Spikes) never offer. So the bot's matches cannot reach
this case either.

**Action.** Recording R4 only from a FreePowerups private match (the user's choice); otherwise left open as
unreachable under the target rules.

### N3. The draw sort is not stable for 24 or more towers

**Python.** `draw_sort_towers` uses a stable sort; cpp_resync_b B-07 says the same.

**Binary.** `CTowerManager::DrawSortTowers` @0x10016e14e calls libc++ `std::__introsort<..., TowerDrawSort&, CBaseTower**>`
(0x10016e18d). It uses sorting networks for up to 5 elements (`cmp r13, 5`) and insertion sort up to 23 elements
(`cmp rax, 0xbf` bytes, 0x10016edb4). Both are stable for a strict weak order. Above that it partitions (median of
three, `__sort3` calls at 0x10016edea...), which is not stable. With 24+ non-aircraft towers on a field, towers that
compare equal (same type and exactly equal float32 y, or different non-CBO types with equal y) may end up in a different
order than Python's. The tower vector is also the processing order (ES §2.1).

**Verdict.** Unverifiable. It is reachable in late game, and likely for a bot that places on a grid.

**Action.** Port libc++ 18's `std::sort` exactly (deterministic for a given input order) in Python and C++, or test T8
(build 24+ towers with two equal-y pairs in Sandbox and read the processing order from the trace's tower vector).

**Status (session S2, 2026-10-21): matches on every observed case, tie unobserved.** S2 has 32 Dart Monkeys; after each
of the 9 placements made with 24-32 towers on the field the recorded vector order equals Python's stable
`draw_sort_towers` (0 differ). No two towers had exactly equal float32 y (the "same-row" pairs differ by 0.02-0.6 px),
so the unstable-partition case was not exercised; the diff over all 11 969 ticks is clean. Port only when a real tie
shows (top-up: two Darts dropped at the identical y, which needs a pixel-exact drop).
`test_sandbox_audit_session.py::test_t8_tower_order_at_24_and_more_towers` [S2: (32, 9, 0, 0)].

## Recordings and trace tests that would settle the open points

All use the read-only recorder (RUNBOOK.md) and `python -m bloonsim.trace.diff` (or a forced-bloon replay like
`verify/test_dartling_park_empty_field.py`). Sandbox where possible, since the lifetime and the round flag behave as in
a match once round 1 has started, except where noted.

- **R1 (E1, RHS camo).** Battles or private match, a loadout with Red Hot Spikes. Opponent (or Sandbox send) sends camo
  Reds / camo Blues. Drop RHS on the track ahead of them, with no other tower in reach. In the trace: the pile's `pierce`
  and `hits` at the collision ticks, and the camo bloons' `health` / `popped`. The binary predicts that camo bloons
  lose health and the pile loses pierce. The current sim predicts that they pass untouched. `trace.diff` reports the
  first divergence at the first camo contact.
- **R2 (N1, last weapon pass).** Sandbox, Engineer 0/0 with bloons flowing past the sentry spot. Let a sentry live its
  full 25 s. In the trace: the frame where the sentry record disappears, and whether a projectile owned by the sentry
  is created in that frame (and its weapon `shots` in the previous frame). Repeat over several sentries, with a bloon
  stream in range so the weapon fires steadily, until one expiry coincides with a shot. `SentryGun.weapon` CooldownTime is 0.66 s (about
  40 ticks), so with a steady target roughly one expiry in 40 lines up with a shot.
- **R3 (item 11, sentry on sale).** Sandbox, Engineer with a live sentry firing at a stream. Sell the Engineer. In the
  trace: the sale frame and the next. Python removes the sentry at once (absent in the sale frame, no shot). The binary
  predicts a last sentry Process (present or absent depending on vector order, possibly a new sentry projectile in the
  sale frame).
- **R4 (N2, lifetime while disabled).** Private match, opponent uses Knock Out (or Team Tower Stun) on a field with a
  fresh sentry. In the trace: the sentry's lifetime (its removal tick versus placement + 25 s plus the stun duration).
  **Not closable under Boosts Only** (2026-10-19): only a FreePowerups private match offers those powers; see N2.
- **R5 (E2, Lightning Bolts).** Any recorded match with Lightning Bolts used on a field with bloons. In the trace: the
  first ChainTasks bolt at the activation tick (which bloon loses health first). Run `trace.diff` twice, with the
  current context and with a one-line patch giving the first bolt no bloon, and keep the one that matches.
- **R6 (E6, Juggerlanche).** Any recorded match with Juggerlanche used (several uses if possible). In the trace: the
  15 projectiles' creation-frame `x` per use. The out-of-range slot shows as the one x that is not start + i·step.
  Compare against `screen_wipe_oob_slot_value`.
- **R7 (E7, track placement).** Sandbox park, try to place a Dart Monkey centred on a mask 0xA pixel of the track
  (`tests/ws3/test_towers.py` / `data.mask` can list such spots). In the trace: whether the tower record appears.
- **R8 (item 1, regrow).** Sandbox, Heli Pilot with Pursuit chasing regrow bloons that regrow while pursued. In the
  trace (scan as in this audit: pursuit id and step per tick): a target change with a non-zero step to the regrown
  bloon would confirm the `CBloonUpgradedEvent` redirect. A zero step would confirm Python.
- **T3 (E3).** Forced-bloon replay test, swamp trace field 1, ticks 11800-11960, Ninja 911 slots 0-2. **Done
  2026-10-19**: `tests/verify/test_ninja_sabotage_swamp.py` (11700-11960), matches the game, see E3.
- **T5 (E5).** Scan the three Battles TV traces: every tick where a Strong-mode tower's recorded weapon target differs
  from the global maximum among bloons in range but equals the strength-grid scan result. One hit becomes a
  forced-bloon replay regression test. **Done 2026-10-19**: `tools/trace/scan_strong_ties.py`, no tie case in 21685
  Strong-mode evaluations, see E5.
- **Session S tests.** R1, R2, R3, R5, R6, R7, R8 and T8 are written against the registry keys `sandbox_park_S`
  and `sandbox_park_S2` in `tests/trace_real/test_sandbox_audit_session.py` (session S in
  `docs/ground_truth/PHASE_A_PLAN_2026-10-19.md` §0). **Recorded 2026-10-21**, verdicts above: R1 confirmed, R3
  confirmed and fixed, R5 decided and fixed, R6 matches (knob 0.0), T8 matches on 9 cases without a tie; **R2, R7,
  R8 have no data** and skip with the top-up each needs: R2 an Engineer 0/0 with a steady Red stream through every
  sentry's 25 s; R7 a Dart accepted with its centre on a park PATH pixel without BLOCK (local (119, 23) or (171, 72));
  R8 a Heli 2/0 in Pursuit over regrow Blues / Greens that regrow a layer while pursued (3 s after a pop); T8's tie
  two Darts at the identical float32 y.
- **T8 (N3).** Sandbox, 24+ towers on one field including two same-type towers at exactly the same y (and two
  different-type towers at equal y). Compare the recorded tower vector order after each placement with Python's
  `draw_sort_towers`.

## Prioritised "probably wrong" items and their effect on matches

1. **E1 Red Hot Spikes camo.** RHS is the only track power in the golden matches. In the sim the pile ignores camo
   bloons, so against camo sends (common from mid game) the sim lets through bloons the game pops. This affects lives
   and match outcomes directly. It is a one-line fix plus a golden regeneration. **Recommend moving `semantics-v1` for
   it**, with R1 as confirmation (the binary is already clear).
2. **E5 Strong-mode tie scan.** Strong is a common mode. A divergence needs equal-RBE bloons in one grid cell whose
   live distance order changed within the tick. Rare ticks, but each one changes which bloon a tower shoots. Port after
   T5 finds a real case (2026-10-19: none in 21685 Strong-mode evaluations of the three Battles TV traces).
3. **N1 last weapon pass of an expiring sentry.** At most one extra sentry volley per sentry life, about one expiry in
   40 lining up with a shot (CooldownTime 0.66 s). Small. Confirm with R2, then fix with the next semantics move
   (2026-10-21: S2's two expiries had no target; still open).
4. **Item 11 sentry on Engineer sale.** One extra sentry Process when an Engineer with live sentries is sold. Rare and
   small. R3 (2026-10-21: confirmed by S and S2, fixed [s-sentry]).
5. **N3 unstable draw sort at 24+ towers** (unverifiable, listed here because it is reachable). A different processing
   order for equal-y towers in late game. Small per tick but chaotic over a match. Port libc++ `std::sort` or run T8.
6. **N2 lifetime while disabled** (unverifiable). Only with Knock Out / stun on a sentry. Tiny.
7. **Item 6 `_angle_off` ulps.** Only an angle landing exactly on SeekAngle. Negligible.
8. **Item 9 shadow at 2 x offset.** Unreachable with 6.24 data. No effect.

Only E1 justifies moving `semantics-v1` now. E5 and N1 should wait for their trace evidence (T5, R2). Everything else
is a doc fix or needs no action: B-100, B-130, B-165, the towers.py docstrings, and ES §6.3a line 1466.

2026-10-21: the session S fixes [s-sentry] (item 11) and [s-bolt] (E2) are engine changes with unchanged goldens (no
golden match reaches either case); `semantics-v1` must move for them with the next pointer move (not moved on branch
`sim-s-audit`). The Sandbox input derivations of the same branch ([s-powers] power uses from the power towers' tasks,
[s-bank] the bank click from the v5 balance, [s-late] a local Track power's tasks created after the tick's phases) are
trace tooling and match-layer timing, not engine semantics.

