# Projectiles and hits: the binary read with IDA (2026-11-25)

Hex-Rays output of `tools/ida_run.py --db proj` (game v6.24, BTDB-Steam). "Sim" = `bloonsim/engine` (Python) and
`bloonsim/cpp/full` (C++). Field offsets are on the object named in each line. Function starts are the IDA function
starts (`CProjectile::Terminate` starts at 0x10041acea; 0x10041ad98 is inside it).

## 1. Collision

`CProjectile::Process` @0x10041a702, in order:
1. target (+0x2e8) = null when it is popped (bloon +0x2fc);
2. `CBloonManager::HandleCollision(proj)` @0x10010c594;
3. previous position (+0x2cc) = position (also when the projectile died in step 2);
4. the movement's Process (vtable +0x30 on +0x178), called without a dead test;
5. sprite rotation (only when +0x2c8 is clear, see §2) and spin (+0x2b8 · dt, when +0x2bd is clear): drawing only;
6. with +0x2bc (has lifetime): age +0x2c4 += dt; age > `CalculateProjectileLifetime(+0x2c0)` → Terminate.

Sim `projectiles.process_projectile` (py 474-500, cpp `fs_projectiles.cpp`) has the same order; it skips steps 4-6
for a dead projectile (the binary runs the movement on it; every movement path that acts calls Terminate, which is
guarded by the dead flag +0xf0).

`HandleCollision(proj)` @0x10010c594: cells `clamp(floor((x ∓ r)/cw) ∓ 1)` (r = projectile radius +0x2ac, 24 × 16),
x outer, y inner, then the overflow list (+0x3088). Before each bloon: stop if the projectile is dead or pierce
(+0x278) == 0. The sweep vector is `prev − pos`. Matches sim `_collide` (py 677-732) / `collide_rows` (cpp 177-268).

Per bloon `HandleCollision(bloon, proj, sweep)` @0x10010c8e4, rejections in order: CollisionType (+0x288) == 4
(None); bloon +0x2fc (popped), +0x2f8 set, +0x2f9 clear; `IsUnderground`; camo (+0x291 & 8) without `CanHitCamo`;
CollidesOnlyWithTarget (+0x2f1) with a non-null target whose id (+0x1d8) differs; projectile +0x290 qword &
bloon +0x290 qword (the ignore-status mask). Test: `CircleToCircle(pos, r_proj, bloonPos, GetRadius)`, else
`CircleToLine(pos, sweep, bloonPos, GetRadius)`. Then: if CollisionType != 1 (Once) or `!CheckHit` → `OnCollision`
(vtable +0x1f8), and for Once and type ≤ 0xFFF the hit id (+0x208) goes into the bloon ring. Matches the sim
(py 735-761, cpp 270-288).

Hit memory, `CBloon`:
- ring of 20 projectile hit ids at +0x224, write cursor +0x278, count +0x274 (capped at 20); write:
  `ring[cursor] = id; cursor = (cursor + 1) % 20; count = min(count + 1, 20)` (0x10010ca69-0x10010caba; the same
  code in `CMultiFireTask::FireAt` 0x100417d06-0x100417d6a). Sim `HIT_MEMORY_RING = 20`, a list with the oldest
  dropped (`projectiles.ring_add`): the same set of ids.
- 16 MOAB-ancestor ids at +0x1dc, count +0x21c.
- `CBloon::CheckHit` @0x1001739e2: the ring contains +0x208 → true; else `HaveHitBloonPreviously` @0x10041ab78:
  some entry of the projectile's MOAB list (vector +0x210) equals the bloon id or one of its ancestor ids.
- `CProjectile::AddHit` @0x100418522 appends to the MOAB list (called by OnCollision for Once and type ≥ 0x1000,
  and by MultiFire MarkIDForProjectiles).
- The ring is checked for MOAB-class bloons too, but nothing writes a MOAB-class ring (every writer tests type
  ≤ 0xFFF), so the sim's MOAB branch (`hit_before`, py 598-615) gives the same answer.
- Children inherit both rings (ES §5.3 / sim `bloons.py` 1062-1095); `CBloonFactory::ConstructChildren`
  @0x10008406a builds the children only (copying is in PopBloon, read by RE-BLOONS). The parent's id is added to
  the ancestors when it is MOAB-class.

`CProjectile::OnCollision` @0x10041a932:
- returns unless pierce != 0 and (OnlyCollidePastCutOff +0x2f2 clear or landed +0x2f3);
- each collision task (+0x300 vector) is cloned (vtable +0x180), registered, `FireAt(bloon, GetXY, dir +0x2d4)`,
  then `TaskCanDamageBloon` @0x10041ab04 on that clone;
- `TaskCanDamageBloon`: only task kind (+0x130) == 2 (ApplyDamage); bloon type == 0x100 (Lead), damage type
  (+0x1d8) != 0x10 (Juggernaut) and `type & immunity (+0x2a0)` → flag 1 false; bloon +0x290 & 1 (frozen) with the
  same test → flag 2 false;
- pierce > 0: pierce −= 1; a cleared flag → pierce = 0 and +0x280 (the pierce copy written by FireAt) = 0;
- pierce ≤ 0 and TerminateOnZeroPersists (+0x298) → Terminate (vtable +0x1b0), return;
- otherwise: Once and type ≥ 0x1000 → `AddHit(bloon id)`; then the movement's OnCollision (vtable +0x18).
Matches sim `on_collision` (py 764-816, cpp 138-173). A pierce of −1 skips the decrement and the bounce.

`CProjectile::FireAt` @0x10041a02e: target +0x2e8 = the bloon; pierce != −1 and ForcePersists (+0x2f0) clear →
pierce = +0x280 = `CalculatePoppingPower(pierce)`; RemoveOnRoundEnd / GrowsOnRoundEnd → round-end observer;
TerminateOnTowerRemoved → tower-removed observer; +0x29c > 0 → round-started observer; prev (+0x2cc) = the FireAt
position, dir (+0x2d4) = the passed direction; SpreadAngle (+0x2b4, flag +0x2b0) draws the tower RNG and rotates dir;
collision task list built; the movement's `OnWeaponFired(proj, bloon, pos, dir)`; HasRandomOrientation (+0x2bd)
draws the tower RNG. Matches sim `spawn_projectile` (py 205-426).

Fields read by `ReadTask` @0x1000b0c72 (task types 0 / 0x10 / 0x1f, in read order; offsets from the stores, the key
names next to them in the Hex-Rays output are cut short): +0x2f2, +0x2a1, +0x298,
CollisionType +0x288 (enum), ignore mask +0x290 (flags), +0x2f4, SpreadAngle +0x2b4 (sets +0x2b0), spin +0x2b8,
CollidesOnlyWithTarget +0x2f1, ForcePersists +0x2f0, +0x2a2, Radius +0x2ac (default: ES §5.3a), +0x299, +0x2a0,
AmountToGrow +0x2a4, MaxGrowth +0x2a8, +0x2bc / LimitedDuration +0x2c0, +0x2bd, +0x2c8.

No TargetingFilter test exists in `HandleCollision` or `OnCollision` (the RBE projectile has its own, inside its
OnCollision). The sim tests a plain projectile's `TargetingFilter` in `_collide_loop` (py 755, cpp 283); no plain
Projectile task in the 6.24 weapon files has one (only RBEProjectile BloonTrap, whose generic filter the sim sets to
None), so the extra test never runs on game data. Not changed.

## 2. Movement

- `CTargetMovement::Process` @0x10041195c, `FindTarget` @0x100411d0c, `TargetIsValid` @0x100412387,
  `OnWeaponFired` @0x1004117c2, `OnCollision` @0x100411776, `OnTargetLost` @0x100411792, events @0x100411656
  (popped → +0x48 = first child), @0x100411686 (upgraded → new bloon), @0x1004116b6 (escaped → OnTargetLost:
  target null, ActivateCutOffFromSpotter → travelled 0, TerminateOnNoTarget → Terminate). Process: stored target
  dropped when popped or `CheckHit` (the projectile passed only when its task kind +0x130 == 0); else FindTarget
  (not stored); none → Terminate if TerminateOnNoTarget (no move); turn clamped to `DegToRad(TurnSpeed · dt)`;
  speed `Mod.ProjectileSpeed`; travelled / spotter rule; SetPosition, SetDirection; CutOffDistance > 0 and
  travelled ≥ it → OnCutOffEnd and Terminate. FindTarget: `GetBloonsInRange(pos, TargetRange)` under the weapon's
  WeaponInfo filter (its TargetingFilter terms plus the IsUnderground exclude term unless CanTargetUnderground,
  `CWeaponFactory::Create` 0x1000ae1d1-0x1000ae201, stored in the WeaponInfo object at weapon +0x1a8) plus a camo
  term; modes 1/2/4/8 with the SeekAngle test applied to a candidate that beats the best. All of it matches
  `_move_target` / `_seek` / `homing_event` (py 1091-1267). The sim's FindTarget does not apply the weapon's
  TargetingFilter terms; no weapon with a Target-movement projectile has one in the 6.24 data (MOABAssassin,
  MonkeySub ×3, SeekingBolt, RocketArray ×4), and underground is rejected by TargetIsValid in both.
- Forward, GoToTarget, MotionCurve, RotateAroundTower, ReturnToSender: already read in ES §5.2, §5.6a, §5.10;
  not re-read here.
- `HasFixedAngle`: its only reference is in ReadTask (string 0x100b584fa, used at 0x1000b646f). The last bool read
  there before the task lists is +0x2c8 (INFERRED to be HasFixedAngle from the read order); +0x2c8 is read only in
  `FireAt` @0x10041a27a and `Process` @0x10041a7c0, where it skips `SetRotation(RadToDeg(atan2(dir)) + 90)` of the
  sprite. No collision or movement code reads it, so it changes the drawing only.

## 3. Terminate and the task lists

- `CProjectile::Terminate` @0x10041acea: if not dead: when the terminate index list (+0x240) is not empty and
  (OnlyFireTerminateTasksOnZeroPersists +0x2a2 clear or pierce == 0), every listed task is cloned and given
  `FireAt(+0x2e8, GetXY, dir +0x2d4)`; then dead = 1. +0x2e8 is cleared only at the start of Process, so a target
  popped by this projectile's own hits in the same Process (pierce reaching 0) is passed.
  **Sim difference, fixed (commit da76810e):** the sim passed no bloon when the target was popped
  (py `terminate`, cpp `terminate`: `!popped` test removed).
- `CProjectile::OnCutOffEnd` @0x10041abde: when CollisionType & 4 (None): **all** sub-tasks
  (`ConstructSubTasks(…, 0)`, not the terminate index list) get `FireAt(+0x2e8, GetXY, dir)`; then landed (+0x2f3)
  = 1. Terminate afterwards fires the terminate list again (no "payload fired" guard in the binary). The sim fires
  the terminate list once, with no bloon (py `_on_cutoff_end` 960-966 / `_cutoff_now` 1620-1623, cpp
  `on_cutoff_end` 290-297) and marks it fired. Not changed: see "Open".
- `CMultiFireTask::FireAt` @0x100417c10: stores the bloon (+0x1f8) and dir; FireCount modifier rescales
  AngleIncrement; MarkIDForProjectiles: new id, written into a non-MOAB bloon's ring **before** the popped test;
  then a popped bloon is nulled (0x100417d71-0x100417d86); ShotDelay > 0 → only 1 shot now. `FireShots`
  @0x100417dc4: angle = RadToDeg(wrap(atan2(dir))) when AimAtTarget (+0x1e8) else 0, + InitialOffset; so with a
  popped target the angle is still the **passed direction** (a terminate / collision task gets the projectile's
  dir +0x2d4); every shot gets `FireAt(bloon or null, spawn, GetVector2FromAngle(angle))`; MarkID → the child's hit
  id and `AddHit` when the (non-null) target is MOAB-class.
  **Sim difference, fixed (commit 69e5785e):** the sim passed the popped bloon to the shots (a Target-movement
  child homed on it and was moved to its first child by the pop event; a GoToTarget child flew to it). Now the
  shots, AimOffsetsAtTarget and the ShotDelay timers get no bloon (py `multi_fire`, cpp `do_multifire`).
- `CAreaOfEffectTask::FireAt` @0x10039bab0: `GetBloonsInRange(pos, Range or Mod(Range) with UseRangeModifier
  +0x1f0)` under the owning weapon's WeaponInfo filter (TargetingFilter, IsUnderground unless CanTargetUnderground)
  + camo term unless CanHitCamo + Lead term unless CanHitLead (+0x1f1); Sort (+0x1f2) by
  `BloonCompare_StrengthThenDistance` (introsort); sub-tasks outer, bloons inner, the first `MaxTargets` (+0x1ec)
  bloons (0 → none; −1 → all); children `FireAt(bloon, AoE pos, dir)`. `GetBloonsInRange` @0x100108af6: not
  popped, not +0x2f8, +0x2f9 set, `(range + HitAddon)² ≥ d²`, filter. Matches `_aoe_rows` / `_aoe_apply`
  (core.py 400-450).
- ChainTasks (re-read 2026-11-25 on database `proj2`; sim `engine/tasks/core.py` 640-828, cpp `fs_tasks.cpp`
  chain section):
  - `CChainWeaponTask::FireAt` @0x1003a1632: chain id (+0x21c) = `GenerateProjID`; null bloon → Terminate; sub-tasks
    built; state (+0x268) = 0, linger (+0x230) = 0.65 (0x3f266666); `Path(bloon, null, firePos)` NumPersists
    (+0x208) times. No popped test on the bloon. Sim `chain_tasks`: the same (row alive, popped allowed).
  - `Path` @0x1003a124a: bloon id not in the lit list (+0x238): every sub-task cloned and given
    `FireAt(bloon, bloonPos, dir)`, the chain id into the ring of a type < 0x1000 bloon (same ring code as §1), id
    appended to the lit list. Then `jumps = parent ? parent.jumps (+4) : NumJumps (+0x20c)`; `jumps < 0` → return;
    a node {timer 0, jumps, bloonPos, line} is appended to the node list (+0x1d8); a root gets a new line and
    `ProduceNoise(firePos, bloonPos)`. Sim `_chain_path`: the same.
  - `Attack` @0x1003a0dcc: null node or no CWeapon (+0xd8) → Terminate. Candidates: `GetBloonsInRange(node pos,
    CutOffDistance +0x210)` under a copy of the weapon's WeaponInfo filter (weapon +0x1a8) plus the camo term unless
    CanHitCamo. Every candidate whose id is not in the lit list and for which `CBloon::CheckHit(bloon, chainId)` is
    false replaces the pick, so the **last** such candidate in grid order wins. Found → `ProduceNoise(line's last
    point, target)`; then NumJumps (+0x20c) times: `node.jumps −= 1; Path(target, node)`. So one Attack appends up
    to NumJumps nodes at the same target with jumps j−1, j−2, …, (each ≥ 0 kept). Sim `_chain_attack`: the same.
  - `Process` @0x1003a17e0: state 0: each node, front to back (nodes appended during the pass included): timer +=
    dt; timer > 0.05 → Attack, node erased; no node left → state 1. State 1: linger −= dt; linger ≤ 0 → Terminate.
    The binary keeps looping after a Terminate inside Attack (each further Attack terminates again, guarded); the
    sim returns: no difference in effect. Sim `live_chain`: the same.
  - The sub-tasks' FireAt direction in `Path` is a constant (Hex-Rays shows the double 0.007812501848093234,
    i.e. the float pair (−0.0, 1.0) if read as (x, y)); the sim passes no direction (its fallback is the heading-0
    vector (0, −1)). The ChainTasks sub-tasks in the data (Damage; Village EnergyBeacon also StatusEffect) do not
    read a direction. Not changed; the constant's reading is unverified.

## 4. Damage

- `CApplyDamageTask::FireAt` @0x100392d60: non-null bloon → `CalculateCanPopAllBloons`, `CalculateDamage(Amount
  +0x1dc)` (int), `CBloon::ApplyDamage(dmg, type +0x1d8, canPopAll)`; the task then terminates.
- `CBloon::ApplyDamage` @0x100173696: `type & immunity (+0x2a0)` and not canPopAll → return; the DamageMultiplier
  status (map +0x320, key 0x200000000) → `d · m + a`; health (+0x300) −= d; last damage type (+0x330) = type;
  health ≤ 0 → popped (+0x2fc). The rest is graphics and sound. Matches `damage.apply_damage` (py 114-149).
- `TaskCanDamageBloon` matches `damage.task_can_damage_bloon` (Lead = type 0x100; frozen = +0x290 & 1).
- MultiLayerDamage overflow into children: in PopBloon, read in ES (RE-BLOONS / verify2); not re-read.

## 5. Clones, constructors and small methods (port P1, 2026-11-26, database `portP1b`)

A live projectile is a `Clone` of the weapon file's template, so a field a Clone does not copy keeps the ctor value.
- `CProjectile::Clone` @0x100419b26 copies every field ReadTask fills. `CRBELimitedProjectile::Clone` @0x10038da98
  leaves out +0x290 (ignore mask), +0x29c and +0x2a2 and adds +0x318 / +0x328 / +0x338 / +0x348 / filter +0x350.
  `CHarpoon::Clone` @0x1003c7c90 leaves out ForcePersists, the ignore mask, +0x2a0..+0x2a2, growth, TargetingFilter,
  +0x2bd, +0x2c8, both index lists and +0x2f1..+0x2f4. The 6.24 RBEProjectile (BloonTrap) and Harpoon
  (MOABTakedown) set none of the left-out keys, so the sim's defaults give the game's values.
- Ctors: RBE @0x10038d7f8 (same as @0x10038d6be), thunks @0x10038d7ee / @0x10038d8f0; Harpoon @0x1003c7702 /
  @0x1003c78a2 (+0x318..+0x327 = 0), thunks @0x1003c77c8 / @0x1003c7898. `CHarpoon::Process` @0x1003c8310 =
  CProjectile::Process + rope / rotation (drawing); `GetTargetPointer` @0x1003c8414 = +0x320.
- `SetMaxRBE` @0x1000b9410, `SetMinRequiredPathTraversal` @0x1000b9450: crypt var and its check copy.
- `ConstructTasksAtIndices` @0x10041a44e + `CreateSubtaskFilterFromIndices` @0x10041ae1e: the listed indices minus
  DisabledTasks (`_child_lists`). `SetDirection` @0x10038e452: +0x2d4 = v / |v| ((1, 1) for 0). `HandleEvent(
  CRoundStartedEvent)` @0x100419fd2: not reachable (no key sets +0x29c).
- `CApplyDamageTask` ctor @0x100392d20 (type, amount, +0x1e0 = 0), `Clone` @0x100392e54 (all copied).
- Movement Clones copy every field: Forward @0x1003f4e34, Target @0x1004116ea, GoToTarget @0x1003f97ca,
  ReturnToSender @0x1004036ba, RotateAroundTower @0x10040fcc6, MotionCurve @0x1003fcb44 (curves vector copied).
  Ctors: Forward C2 @0x1003f4db8, Rotate @0x10040fc6a (type 2, +0x14 = +0x20 = +0x24 = 0), MotionCurve @0x1003fca12
  (rotate +0x4d = ScaleCurvesByDirection +0x4e = 1), thunks Target @0x10041158e, GoToTarget @0x1003f974a.
  `CWeaponTaskMovement` base: ctor @0x100414d68, OnWeaponFired @0x100414d9e (+0x8 = projectile), OnCollision
  @0x100414d92, OnTargetLost @0x100414d98, Process @0x100414da8, SwitchHand @0x100414dae (6 bytes, empty).
- `CTargetMovement::LimitAngle` @0x100412366: `hi < a ? hi : maxss(lo, a)`; `GetTargetPointer` @0x1004123d2 = +0x48.
- `CMotionCurveMovement`: AddMotionCurve @0x1003fcb02 (push_back), ClearCurves @0x1003fcb36, SwitchHand @0x1003fcf70
  (MirrorX every curve, AngleOffset negated). `CCubicBezier`: ctor @0x100705f26 (dirty = 1), MirrorX @0x100706652
  (y of the 4 points negated, dirty not set; the fire-time Rotate sets it), GetValue @0x100705f7a, GetLength
  @0x10070636c = GetDist(0, 1) @0x1007062ea = sum[299] - sum[0].
- `CReturnToSenderMovement`: LockTarget @0x100403976 (+0x2f8 = 1), OnCollision @0x1004037ec (empty), OnTargetLost
  @0x1004037f2 (target null, Terminate at once; the sim one tick later, ida/bloons.md Doubts), HandleEvent(
  CBloonUpgradedEvent) @0x100403784 (carried bloon -> OnTargetLost; not reachable: a locked bloon does not regrow).
  FireSubTasks @0x100403d08 has no code or data reference.
- `CBloon::GetRadius` @0x1001729c6: SBloonInfo +0x38, `Radius` (else Scale * 13) in `CBloonFactory::Create`
  @0x100082870, read at scale 1 (HitAddon is read at 0.625, BaseSpeed at 0.64).
- `CAreaOfEffectTask` ctors @0x10039ba04 / @0x10039ba5a (Duration +0x1e4 = 0, timer +0x1e0 = 1.5, CanHitLead = 1),
  `Clone` @0x10039bf5e, `Process` @0x10039be72 (Duration > 0: elapsed += dt, FireAt at its position, elapsed >=
  Duration -> Terminate; else the timer runs out with no FireAt). Same as `live_aoe`.
- `CRayIntersectionTask::FireAt` @0x10042e22e: sub-tasks outer, hit bloons inner, each `FireAt(bloon, fire position,
  dir)`; the sim runs bloons outer and passes the bloon position. RayOfDoom's single Damage child reads neither, so
  6.24 data gives the same result. Ctor @0x10042e200, Clone @0x10042e79c, Process @0x10042e76a (empty).
- `CRBEDamageEffect` ctor @0x1004e404c (CStatusEffect(-1)), thunk @0x1004e40fa.

## Open

- OnCutOffEnd of a CollisionType None projectile fires all sub-tasks at +0x2e8 and Terminate then fires the
  terminate list; the sim fires the terminate list once at no bloon. In the 6.24 data the None projectiles are
  Bloonchipper ×4 (ReturnToSender with StartOnTarget: the sim never calls the cut-off for them), ClusterBombs frags,
  CleansingBomb / CleansingFoam (no TasksToProcessOn* keys). ReadTask fills the collision list (+0x228) and the
  terminate list (+0x240) only from `TasksToProcessOnCollision` / `TasksToProcessOnTerminate` (the two index loops
  around 0x1000b68d4 and 0x1000b6ad9); there is no default, so without the key the terminate list is empty and Terminate fires
  nothing, while FireAt builds all sub-tasks as collision tasks when +0x228 is empty. For the files above the sim
  gives the same result at the cut-off (all children once, at the cut-off point; their children do not use the
  bloon). It differs when such a projectile terminates without a cut-off (lifetime, round end, tower removed): the
  sim fires all children (`_child_lists` default for None, py 149-151), the binary none. No 6.24 None projectile
  reaches that path as far as read here; not changed.
- The `+0x2c8 = HasFixedAngle` mapping is inferred from the read order (no disassembly of 0x1000b646f).
