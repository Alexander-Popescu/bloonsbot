# Track powers in the simulator

Category `Track` (13 powers). Data: `PowerDefinitions/TrackPower_*.power`, `TowerDefinitions/TrackPower_*.tower`,
`WeaponDefinitions/TrackPower_*/TrackPower_*.weapon`. Research summary: `research/powers/track.md`.
Code: `bloonsim/engine/tasks/powers_track.py` (new task types and the power context), `bloonsim/match/powers.py`
(activation), generic engine code for everything else. Tests: `tests/powers/test_track_powers.py`.

Values below are file values unless marked "world" (the loader scales ranges, speeds and cut-offs by 0.625, ES §1.5).
Addresses are unslid file VAs of `game_data/bin/BTDB-Steam` (6.24).

## 1. What every track power shares

**Activation** (ES §9.1, unchanged): `Count` uses, cooldown `max(MaxCooldown − reducers, MinCooldown)`, initial
elapsed `MaxCooldown × 0.5`, or `MaxCooldown` when `HasInitialCooldown` is false (Shield: ready at match start). No
cash cost (`PowerEnergyCost`). `PowerGlobalCooldown` of the ruleset applies (4 s in Default).

**`CPowerFactory::FirePowerTasks` @0x10012b5aa** (CONFIRMED):

| Step | Binary | Simulator |
|---|---|---|
| A power tower is created for PlacementMode InstantUse (1), Tower (2) and TargetTower (3) (enum `Card, InstantUse, Tower, TargetTower`, table @0x10003a77d) | 0x10012b729-0x10012b77f | `_fire_power_tasks` creates the transient `TowerState(kind="power")` for placed **and** InstantUse track powers |
| Tower RNG: seed 0 → one MINSTD step from 1 (48271) | 0x10012b7a0-0x10012b7d5 | `_power_tower_seed` (unchanged) |
| Added with +0x33c (no spawned event, no clock() reseed), removed after its weapon fired (+0x184) | 0x10012b7e0, 0x10012b9ee | not in `side.towers`; live tasks keep it (`user_tower`), like the game's counted reference |
| Position: the drop point (Tower); InstantUse: `CPowerButton::FirePower` passes the screen point `(W − W·slot, H / 2)`, W × H = 512 × 384 | 0x100465855-0x100465890 | `instant_use_position`: slot 0 → local (496, 192), slot 1 → local (−256, 192) |
| `PlacementPosition` (SPowerInfo +0x140/+0x144, parsed 0x10012c3b1): field 0 `(x0, y0) + P`, field 1 `(x1, y1) − P` of `CGame::GetMapArea` | 0x10012b636-0x10012b6b9 | Spike Storm [120, 160] → local (120, 160) on both fields |
| Weapon target: unless the weapon mode is ManualActive/ManualPassive/None, the tower's TargetingMode (First for every track tower) picks `GetFirstBloon(pos, Mod.TargetRange)` etc. | 0x10012b817-0x10012b9de | `power_context` → `_any_target` |
| The getters read the bloon manager's filter pointer +0x48, which `CBaseTower::ProcessWeapon` resets to the manager's own **empty** filter (+0x50) on return: camo and underground bloons are eligible | 0x1002b31f7-0x1002b31ff, ctor @0x10010714c | `rows_in_range(camo_ok=True, underground_ok=True)` |
| `CWeapon::Fire` @0x10036db8e: user tower, `CanHitCamo` = weapon `CanSelfTargetCamo` if present, else `Mod.CanTargetCamo(tower CanTargetCamo)` (true for every track tower); FireAt(target, launch position, target − launch) | 0x10036dd7a-0x10036de31, 0x10036dff1-0x10036e024 | `power_context`: `ref = ("weapon", folder, file)`, `can_hit_camo`, `underground_ok` = weapon `CanTargetUnderground`, origin = `launch_position` (no track sprite has a FirePosition) |
| [fix-manual] Root projectiles are recorded with no target: `CProjectile::FireAt` @0x10041a02e stores the passed bloon unconditionally (+0x2e8, 0x10041a051), yet the park trace's three Monkey Acid blobs have +0x2e8 = 0 with bloons 2-10 px from the drop point (range 12.5), so the GetFirstBloon above returned null there (cause not visible statically) | 0x10036df97, 0x10041a051 | `run_root_tasks` / `root_task_context`: root Projectile / RBEProjectile / Harpoon / **FireOverTime** tasks get `target_bloon = None` (no behavioural effect for the piles; Lightning Bolts' first bolt fires with no bloon, [s-bolt] session S 2026-10-21, open question 5) |

**Red Hot Spikes gets the full context too** (2026-10-18, audit E1): its pile is fired with the weapon task reference
and `can_hit_camo = True`, as CWeapon::Fire above gives every track power. It used to keep the old WS4 context
(`LEGACY_CONTEXT_POWERS`, now empty: no task reference, no camo) for golden compatibility; dropping it changed only
the `easy_vs_meta` golden (the pile's digested `task_ref` / `can_hit_camo`; no camo bloon touches a pile in that
match). The mine Battles TV trace (3 RHS piles) has no camo bloon on a pile, so it cannot show the difference
(recording R1 of the audit). Test: `test_red_hot_spikes_hits_camo`.

**Placement** (`_track_power_placement_ok`, unchanged): the mask rule over the tower's PlacementRadius, then
`DoesTowerOverlap`. Path-only towers (spikes, glue, acid) need a PATH pixel under the circle; `CanBePlacedAnywhere`
(Pineapples, Lightning Bolts) accepts any point (the land-only flags of Lightning Bolts do not matter). `LimitedAmount`
is never read (ES §9.4).

**Timing note.** The Battles TV traces are spectator recordings: the power event reaches the mirror through the
network after `CGame::Process`, so the new blob is first processed one tick after it appears (park trace: created at
tick 1965 with pierce 35, first collision at 1966). The simulator applies `ActivatePower` in its action phase as for
Red Hot Spikes.

## 2. Per power

| Power | Status | Task tree | Effect as implemented | Evidence |
|---|---|---|---|---|
| Red Hot Spikes | DONE (unchanged template) | Projectile | 20-pierce Continual Plasma-1 pile, never expires (no lifetime, `RemoveAfterRoundStart` never read); full context: hits camo (§1) | ES §9.4; mine trace (3 uses) |
| Better / Even Better / Best Bundles | DONE | Projectile (+ audio Effect) | as RHS with `NumPersists` 30 / 40 / 50; full context: hits camo | data; same code path as RHS |
| Spike Storm | DONE | Effect; MultiFire 200 × RandomFire(OnlyTargetPathLocations, Range 625 world) → Projectile(MotionCurve, RandomDelay 0.5); Effect | power tower at the field centre (120, 160); each shot: RandomFire seeds its Lehmer generator from the tower RNG, `FireFullRange` is cleared (path-only), up to 102 `FindNearestPath` tries within `Range − 15`; the pile flies on its curve (Speed 125 world) after its random delay and collides only once landed (`OnlyCollidePastCutOff`); 3 pierce, Continual, radius 25, Plasma 1 + MOABMauler 2, lifetime 7.5 s (strict `>`). Lead and every non-MOAB bloon are immune to MOABMauler, so a pile touching a **Lead** loses all its pierce (`TaskCanDamageBloon` on every Damage sub-task, ES §5.4). Piles can land on off-screen parts of a path. | data; ES §5.6d/§5.10 (RandomFire, MotionCurve); FirePowerTasks PlacementPosition (§1) |
| Monkey Glue | DONE | Effect; Projectile(IgnoreStatusEffect Glue, Continual, 40) → StatusEffect Glue | blob radius = ½ untrimmed `glue_splat` height = 16.25; each non-glued bloon it touches costs 1 pierce and gets Glue (Duration 11.428, DamageRate 2.29, SpeedScale 0.5); glued bloons are ignored afterwards; no lifetime (`HasLimitedDuration` false: the game never advances its elapsed time) | park trace: the blobs' recorded `elapsed` stays 0 for 150-800 ticks |
| Lots of Glue | DONE | as Monkey Glue, `track_glue` (radius 12.75), 80 pierce, 2 uses | | data |
| Monkey Acid | DONE | as Monkey Glue, `glue_splat_green`, 35 pierce, DamageRate 0.5 | Glue status with a 0.5 s damage period (≈ 22 damage over 11.428 s). MOAB-class bloons are immune to Glue, so the blob never ignores them and a MOAB costs 1 pierce **every tick** it overlaps | **park trace, slot 0, ticks 1965 / 4423 / 16968**: pierce 35 → 25 / 34 / 32 in the first collision tick = exactly the 10 / 1 / 3 not-yet-glued bloons within 16.25 + bloon Radius, all newly glued (test `test_monkey_acid_matches_real_trace`) |
| Glue Storm | DONE | Effect; AreaOfEffect(Range 625 world, MaxTargets −1, Duration 3) → StatusEffect Glue; Effect | centred on the InstantUse tower (local (496, 192) / (−256, 192)), which reaches the whole own field; fires at once and every tick while `elapsed < 3`; the weapon filter (Red..Ceramic, not already glued) excludes MOAB-class; `CanSelfTargetCamo` → camo glued; `CanTargetUnderground` → tunnel bloons glued, also on the re-fires (`AoeState.underground_ok`); Glue 22.86 s / 2.29 / 0.5 | data; ES §5.5 |
| Exploding Mega Pineapples | DONE | TimerFire(TimeDelay 1.0) → AreaOfEffect(Range 62.5 world, MaxTargets 40) → Damage Explosive 2 + MultiLayerDamage; Effect | anywhere placement; the float32 countdown fires on the 60th/61st decrement (CTimerFireTask, ES verify list); up to 40 bloons in grid order; Black/Zebra immune to Explosive (they still use a MaxTargets slot) | data; ES §5.5 |
| Lightning Bolts | DONE | FireOverTime(Duration 7, Tick 0.5) → ChainTasks(NumPersists 4, NumJumps 3, CutOffDistance 150 world) → Damage Plasma 2; audio; Effect | `CFireOverTimeTask` (below): bolt 1 at activation **with no bloon** ([s-bolt]: the weapon target is null, as for the piles in §1), then one bolt every 30 ticks on `GetClosestBloon` to the tower while elapsed < 7 s: **15 bolts**, 14 of them with a bloon. Chains as ES §5.6c (the power tower's RNG makes the cosmetic noise) | binary (below); session S (2026-10-21): two uses, 8690 (empty field) and 9321 (13 camo Reds in range, first bolt target 0, no damage), both clean in the diff, 15 bolts each; `tests/powers/test_track_powers.py::test_lightning_bolts` |
| Juggerlanche | DONE | ScreenWipe(Count 15, Duration 0.5, SpeedMultiplierRange [0.75, 1.25]) → Projectile(Forward 350 world, cut-off 312.5 world, radius 23, NumPersists 10000, Once) → Damage Plasma 1 + Juggernaut 4; Effect | `CScreenWipeTask` (below): 15 juggernauts entering at the top edge (local y 0) on a 15-px grid measured from the centre line (local x 15..225, or x 240 / 0 for the shuffle's out-of-range slot), one per tick in a shuffled order, each at 350 × u ∈ [262.5, 437.5] px/s straight down. Every bloon except Ceramic (and MOAB-class: immune to Juggernaut) takes only the Plasma 1 per juggernaut; Ceramic 5 | binary (below) |
| Shield | DONE | CreateAtPathPoint → ParticleEffect, Effect (cosmetic), RBEProjectile(MaxRBE 200, MinRequiredPathTraversal 0.8, Once, all types incl. MOAB/BFB/ZOMG) → Damage(InformDamageFromParentTask) + RBEDamage | one shield per spawn path at `PathPointDistanceFromEnd` (or `SentPathPointDistanceFromEnd` on a dedicated send path; both 80 when the `.map` lacks them) before the end; shields closer than 4 px are merged; each bloon past 80 % of its path that touches it is destroyed through `RBEDamage` with its true RBE (capped at what is left), the shield breaking once 200 RBE are captured (the last bloon counts in full); it never expires. Park: two shields (natural path → bottom exit, send path → top exit) | binary (below); ES §5.6g (RBEProjectile) |

### 2.1 `CFireOverTimeTask` (Lightning Bolts), CONFIRMED

- ReadTask 0x1000b17bd-0x1000b1844: `Duration` → +0x1d8, `Tick` → +0x1dc (unscaled).
- `FireAt` @0x1004a7d32: keeps bloon (+0x1f0) and position (+0x1e8), range +0x1fc = `Mod.TargetRange(weapon TargetRange)`,
  copies the weapon target mode (+0x1f8), **fires the sub-tasks at once**, tick timer +0x1e0 = 0 (elapsed +0x1e4 stays 0).
- `FireSubTasks` @0x1004a7d9a: every sub-task constructed, added to the task manager, `FireAt(bloon, position, (0, 0))`.
- `Process` @0x1004a7e70 (float32): `while timer >= Tick` {unless mode ManualActive/ManualPassive: bloon =
  `GetClosestBloon(position, range)`; FireSubTasks; `timer -= Tick`}; `elapsed >= Duration` → Terminate; then
  `timer += dt; elapsed += dt` (0x1004a7f25-0x1004a7f30).

### 2.2 `CScreenWipeTask` (Juggerlanche), CONFIRMED

- ReadTask 0x1000b1a53-0x1000b1b86: `Count` → +0x1e0 (uint16), `Duration` → +0x1d8, `SpeedMultiplierRange` → +0x1f4/+0x1f8.
- `FireAt` @0x10060c4c6: slot = field owner (profile +0x9c); map rect (x0, x1, y0) = CMap+0x68/+0x70; start =
  `(slot ? x0 : x1, y0)`, direction (0, 1) (constant @0x100b0da30); `step = (x1 − x0) / (Count + 1)`; for i = 1..Count:
  offset `i·step` (negated on slot 0), then one tower-RNG MINSTD step: `mult = (hi − lo)·f32(state)·4.656613e-10 + lo`.
  Then `std::random_shuffle(offsets, TowerRNG&)` @0x10060c842.
- The shuffle, as compiled: for k = 0..n−2, d = n − k: one MINSTD step, `j = state mod d`, `swap(a[k], a[k + 1 + j])`.
  Index `k + d = n` is one past the end: the never-written 16th slot of the vector's capacity (push_back growth
  1, 2, 4, 8, 16), swapped in with probability 1 − 1/15. Its value is heap garbage:
  **knob `UnknownsConfig.screen_wipe_oob_slot_value`**, default 0.0 (a stale pointer half or small integer is a float32
  denormal, and start + denormal rounds to the start point, i.e. a juggernaut on the field's centre-line edge).
  lldb: break at 0x10060c81c and dump the vector `*(float**)($rbx+0x200)`, 16 floats.
- `Process` @0x10060c8c0: no offsets left → Terminate; `Duration > elapsed` → pop the first offset and multiplier,
  FireSubTasks, `elapsed += dt`; else every remaining one at once.
- `FireSubTasks` @0x10060ca58: each sub-task gets a `CTowerStatModifier` with ProjectileSpeed (×mult, +0) (+0xa8/+0xac,
  read by `CalculateProjectileSpeed` @0x1002b773e at node +0xd0/+0xd4) and `FireAt(no bloon, start + (offset, 0), (0, 1))`.

### 2.3 `CCreateAtPathPointTask` (Shield), CONFIRMED unless noted

- `FireAt` @0x100334e04: track details from `CTrackList::GetTrack(map)`: `PathPointDistanceFromEnd` (+0x34),
  `SentPathPointDistanceFromEnd` (+0x38), read from `<map>_left.map` by `CTrackList::LoadTrackDetails` @0x1003fae98
  (unscaled), defaults 80 / 80 (`STrack` ctor @0x1003fa474, 0x100b1f7a0). Resolves research/CONFORMANCE gap G5: these keys
  are the Shield's distances.
- Paths: `CPathManager::GetPaths` @0x100242a7e = one per spawn-flagged node (+0x68), in that order
  (`GeneratePath(i)` @0x100241f82 keyed by spawnNodes[i]). A send-path-only node (not spawn-flagged, e.g. mountain_pass
  node 1) gets no shield.
- The send path (key == CMap+0x48 `BloonSendPath`) uses `SentPathPointDistanceFromEnd` unless
  `CMap::IsBloonSendPathShared` @0x100228f14 (the send node is in CMap+0x30 = `GetNaturalBloonSpawnNodes`
  @0x100242758: the path modifiers' nodes, else [0]), then `PathPointDistanceFromEnd`; if neither shared nor generated
  (mgr+0x30e0 null, only without a `BloonSendPath` key) it is skipped. Other paths: `PathPointDistanceFromEnd`.
- `CreateOnPath` @0x100334ff4: `Move(GetPathLength() − distance)`; with +0x1d8 (ctor true) a point with `16 > d²` to
  an earlier one is skipped; every sub-task is fired there with the FireAt bloon. The task then terminates.
- INFERRED: with a pattern modifier, CMap+0x30 holds the pattern entries mapped through the spawn nodes (raw entries
  give the same verdict on all 6.24 maps); paths = `engine.paths.side_routes` routes of the spawn nodes.

## 3. Knobs

| Knob | Default | Meaning |
|---|---|---|
| `screen_wipe_oob_slot_value` | 0.0 | the heap value Juggerlanche's shuffle swaps in from one past its 15 offsets (§2.2); digested only when changed |

Existing knobs used unchanged: `track_power_seed` (0, CONFIRMED), `track_power_uses_placement_radius`,
`track_power_checks_overlap`, `track_power_limited_amount_cap` (None), `track_power_charges_base_cost` (False).

## 4. Open questions

1. ~~Red Hot Spikes camo (§1): binary says it hits camo; the sim keeps camo off for golden compatibility.~~ Applied
   2026-10-18 (camo on, full context); a trace with a camo bloon on a pile (audit recording R1) would confirm it.
2. ~~Juggerlanche's out-of-range shuffle slot (§2.2): needs one lldb read.~~ Decided by session S (2026-10-21,
   audit R6): the slot holds **0.0** (both uses, 9838 and 10324, replace the offset-2 column by start + 0.0; knob
   `screen_wipe_oob_slot_value` default right). Whether the heap value can differ in another process is not shown by
   two uses of one session; the knob stays.
3. ~~The phase in which a local player's power click runs relative to `CGame::Process`.~~ Session S (2026-10-21,
   [s-late]): a local Track power's tasks are created **after** the tick's phases, like a mirror's network event:
   Lightning Bolts' timer reaches 0.5 s 31 frames after the use (bolts 8690, 8721, 8751, ...) and Juggerlanche's
   first juggernaut leaves the frame after the use (9838 → 9839). `trace.inputs.LATE_POWER_CATEGORIES` = Track on
   every field. Tower / Bloon Boost on a local field: P1.
4. Shield on maps with a pattern modifier: what the pattern modifier's node list (vtable +0x20) returns (no 6.24 map
   where it changes the result).
5. [fix-manual] Why FirePowerTasks' `GetFirstBloon(pos, Mod.TargetRange)` returns null for the Monkey Acid blobs of
   the park trace (§1). lldb: place Monkey Acid on bloons, break at 0x10012b88e (range in xmm0) and 0x10012b9de
   (target in rax). ~~Whether a local player's power (CPowerButton path) and Lightning Bolts' first bolt get the same
   null~~: **yes** (session S 2026-10-21, audit R5, [s-bolt]): the local Lightning Bolts use at 9321 with 13 camo
   Reds 20-80 px from the drop point records chain target 0 and hurts no bloon in its activation frame; the sim's
   first bolt now fires with no bloon (`powers_track.NO_TARGET_ROOT_TYPES` includes FireOverTime; C++ `fs_powers.cpp`).
   The later bolts (`GetClosestBloon` from the tower every 0.5 s) match the trace: 15 bolts per use, 14 with a bloon.
