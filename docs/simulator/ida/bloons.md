# Bloonchipper, pops, movement: the binary (IDA, BTDB-Steam 6.24)

Facts read from the Hex-Rays output of `tools/ida_run.py --db bloon` (`game_data/ida/out_bloon/`), compared with
`bloonsim/engine` (Python) and `bloonsim/cpp/full` (C++). Offsets are CBloon / CWeapon / status object offsets.

## 1. Bloonchipper

### CBloonStore (the store weapon)

- Ctor `CBloonStore::CBloonStore` @0x1003556f4: cap `+0x1f8 = 10` (the value when `BloonStoreCap` is absent).
  Sim: `unknowns.bloon_store_default_cap` 10. Same.
- `CanFire` @0x100356196: false when a stored bloon has type > 0xFFF (MOAB-class); load = Ceramic (type 2048) 3,
  any other 1; true when load < cap. Sim `weapons.store_can_fire`, cpp `store_can_fire`. Same.
- The store vector (+0x1e0..+0x1f0) loses a bloon on `CBloonPoppedEvent` @0x100355c1c, `CBloonLeftStoreEvent`
  @0x100355cbe and `CBloonEscapedEvent` @0x100355b7a. A child of a stored bloon is not added. Sim drops ids that are
  no longer alive and on `_bloon_left_store`. Same.
- `Process` @0x100355d60:
  - early return when (ManuallyFired +0xf7 or StartsOnCooldown +0x188) and the round is not active. Same.
  - @0x100355dc3-0x100355e1d: tower +0x261 (may rotate) = CanFire, but 0 when the tower's last weapon slot holds a
    ManuallyFired weapon in cooldown (+0x60 == 1) with timer +0x68 <= 8.0 (@0x100b10814). The Bloonchipper's last
    slot after Supa-Vac is slot 2, `BloonchipperSupaVac.weapon` (ManuallyFired, cooldown 40). **Sim set it to
    CanFire only: fixed (commit 2).**
  - wind-up (+0x60 == 0): timer += dt, RotateToFaceTarget; when CanFire and timer >= fire delay: push the target
    (if any) to the store, Fire, EnterCooldown. Same.
  - cooldown (1): timer += dt; at cooldown - timer <= 0, BecomeIdle when ManuallyFired, slot disabled (+0x48),
    BeginFiring refused, or FiresOnRoundEnd (+0x160). There is no DisabledOnTargetModes test here (CWeapon::Process
    has one); the sim tests it for the store too. No Bloonchipper weapon has the key: no effect.
  - idle (2): BeginFiring when enabled, not ManuallyFired, CanFire and not FiresOnRoundEnd. Same.
- `BeginFiring` @0x100356256 against `CWeapon::BeginFiring` @0x10036d284: the same test (target set and not popped
  +0x2fc, or RequiresTargetToFire +0xf6 clear, or CanFireWithNoTargetsAndRoundInProgress +0x12d with the round
  flag; and ammo +0xfc < 0 or +0x10c != 0), except that the store version has no Sandbox (rules +0x3b8 == 1) term
  and calls `WeaponStartedFiring` (tower animation only, @0x1002b1902) without the +0x119 test. No Bloonchipper
  weapon sets +0x12d: the same as `begin_firing` for every Chipper weapon.

### The suck projectile (CReturnToSenderMovement)

`Bloonchipper.weapon`: task 0 Projectile, ReturnToSender Speed 5000 / ReturnSpeed 420, StartOnTarget, collision ->
BloonChipperSuck, terminate -> ShredBloon (DamageRate 1, Duration 1, Amount 1, ShredsMultipleLayers false). The sim
(`projectiles._rts_fire` / `_move_rts`, cpp `fs_projectiles.cpp`) carries its own address notes (ES §5.8); not
re-read here. `CReturnToSenderMovement::HandleEvent(CBloonPoppedEvent)` @0x100403750 and `(CBloonEscapedEvent)`
@0x1004037b8: the carried bloon gone -> vtable +0x20 at once (the sim terminates on the projectile's next Process:
see Doubts).

### CShredBloon

- Ctor @0x1001bdb58 (duration, rate, amount, multi): duration +0x14 = remaining +0x18; rate0 +0x98 = rate +0x9c;
  timer +0xa0 = elapsed +0xa4 = 0; layers +0xa8 = 0; amount +0xac; multi +0xb0; distance +0xc0 = 0; layer count -1
  (survives ClearStatusEffects(true), copied to children).
- `Apply` @0x1001bdda8: RemoveStatusEffect(0xC000031); bloon +0x18 = 0 (drawn), +0x2fa = 1, +0x2fb = 0, +0x2f8 = 0,
  +0x2f9 = (type >= 0x1000); position = user tower position. rate0 > remaining -> layers 0. Ceramic (2048):
  layers = (int)health, remaining = layers * rate0, amount 1. MOAB (4096): rate <= 0.4 -> rate = remaining = 0.4;
  layers 2, amount 100, remaining = 2 * rate. type >= 0x2000: rate < 0.4 -> 0.4; layers 6, amount 65, remaining =
  6 * rate. Else layers 1, remaining = rate0. Same as `status._shred_apply` / cpp `shred_apply`.
- `Process` @0x1001be28a: remaining -= dt, elapsed += dt; remaining < 0 and layers 0 -> expired; rate >= 0, not
  expired, layers != 0: timer += dt; timer >= rate - 0.0001 -> layers--, timer -= rate, (multi and type <= 0xFFF:
  new CMultiLayerDamageEffect(false, 0, true)), ApplyDamage(amount, type 8, false); user tower set and the bloon
  popped (+0x2fc) and type >= 0x1000 -> layers = remaining = 0. distance +0xc0 += speed with modifiers * dt. Same.
- `HandleEvent(CBloonPoppedEvent)` @0x1001be48e: for its own bloon, type >= 0x1000 -> layers = remaining = 0, then
  user tower `IncPopCount(1)` (vtable +0x198, a counter). PopBloon sends the event (@0x10010b287 area) before
  ClearStatusEffects(true) and the child copies, so a MOAB-class bloon popped by **any** source hands its children a
  shred with remaining 0: their Apply sets layers 0 (after placing them at the tower, unlocked, Ceramic inactive),
  the next Process expires it and Remove spits them out (MoveOnCurve). **Sim reset it only for the shred's own
  damage pop; a MOAB shredded while another tower popped it gave its Ceramic children trunc(health) shred layers:
  fixed (commit 1).**
- `HandleEvent(CTowerRemovedEvent)` @0x1001be4e8: expired = 1, layers = remaining = 0. Same (`on_tower_removed`).
- `GetCopy` @0x1001be206: ctor(duration, rate0, amount, multi), layer counters +0x68 and remaining copied, same user
  tower. Same (`_shred_copy`).
- `Remove` @0x1001be532 (bloon not popped): CBloonLeftStoreEvent; +0x18 = 1, +0x2fb = 0, +0x2f8 = 0, +0x2f9 = 1
  (+0x2fa stays 1); MoveOnCurve(0.8, type >= 0x1000 ? distance * 0.75 : 0), user tower; RemoveStatusEffect(0x8000000
  BloonChipperSuck); AddStatusEffect. Same.

### CMoveOnCurveStatusEffect (the spit-out)

- Ctor @0x100185fb2: duration = remaining = 0.8, dist +0xc0, elapsed +0xbc = 0, layer count -1.
- `Apply` @0x10018610a (with a user tower): distance +0x340 += dist; RemoveStatusEffect(0x8000000); end = path
  position there; two MINSTD draws on tower +0x330: r1 = lerp(60, 100, u1), a = lerp(-40, 40, u2); P0 = tower +
  sqrt(900) * dir(rot + 180 - 90), P1 = tower + sqrt(r1^2 + 25) * dir(rot + 180 - 90 + a), P2 = P3 = end (rot =
  tower +0xbc); position = Bezier(elapsed / 0.8). Always: +0x2fa = 1; +0x2a8 saved to +0xb8 and set to 4 (the draw
  layer UpdateMotion writes, @0x1001731f0: cosmetic). Same as `_curve_apply`.
- `Process` @0x100186500: remaining -= dt, elapsed += dt, expired when remaining < 0; position = Bezier(elapsed /
  0.8). Same. While on the curve the bloon is unlocked and active (+0x2f8 = 0, +0x2f9 = 1 from ShredBloon::Remove):
  targetable and hittable; the Bloonchipper's filter excludes MoveOnCurve.
- `Remove` @0x100186562 (not popped, expired): RemoveStatusEffect(0x8000000); +0x2a8 restored; +0x2fa = +0x2fb = 0.
  Same.
- `GetCopy` @0x100186480: (duration, dist 0), layer counters, remaining, user tower, elapsed. Same.

### Leaks of a sucked bloon

`CBloonManager::Process` @0x10010b8d8 tests `CBloon::IsAtPathEnd` @0x100173a86 (distance +0x340 >= path length)
for every bloon before its Process, with no lock test: a locked (sucked) or shredding bloon at or past the end leaks,
and a MOAB spat out with distance + 0.75 * shred distance past the end leaks the next tick. Same (`bloons.py`
`leak = alive & (distance >= length)` before the move).

## 2. Popping (CBloonManager::PopBloon @0x10010b13c)

- Children: `CBloonFactory::ConstructChildren` unless (MultiLayerDamage with Kill and -health > TrueRBE - maxHealth)
  or (RBEDamage and -health >= that). Then CBloonPoppedEvent (bloon, first child, no-children flag). No children ->
  return. Else ClearStatusEffects(true).
- Spacing s = (GetMaxX - GetMinX) * 0.5, 20 when s >= 20; first child at distance - (n / 2) * s (integer n / 2),
  each next + s; each child: path position, `UpdateMotion(0, 0)`, the parent's move result (+0x344..+0x378) copied,
  +0x308 and +0x2a4 copied. Same as `_pop` / `child_spacing`.
- MOAB-class parent: its id is pushed to the child's 16-entry ancestor ring first, then the parent's ring (storage
  order). Hit ring (20 entries, +0x224) copied. Sim builds parent ring + parent id (order differs only past 16
  entries, which three MOAB levels never reach).
- MultiLayerDamage (+0x291 & 0x10) with health < 0: child pop reward +0x310 = (int) parent's, ApplyDamage(-health).
  RBEDamage pool. Then every parent status passing its TargetingFilter is copied (GetCopy, Regen 0x400 timer to the
  first child only) and added. Same (`_pop`, `status.on_pop`).
- Cash per pop: none. The handlers of CBloonPoppedEvent are CGame @0x100216e46 (profile statistic),
  CGameScreen @0x1004db1f2 (per-type counter), CGrantCashPerPopTask @0x1003475c8 (the power), the store, shred, Vac,
  homing and return-to-sender movements. `CBloon::ApplyDamage` @0x100173696 pays nothing. Same (the sim pays only
  the GrantCashPerPop power).
- Phase: `CBloonManager::Process` per bloon in vector order: IsAtPathEnd -> CBloonEscapedEvent and delete; else
  Process; popped (+0x2fc) -> PopBloon + RecursivePop, RemoveOnPop pass, delete; regrow due (+0x288) ->
  UpgradeBloon. New children are appended after the loop. Then RebuildGrid. Same order in `bloons.py`.

## 3. Movement and leak

- `CBloon::Process` @0x100173012: nothing while +0x2f8 (locked). Speed = GetBloonSpeed, then every status's
  ModifySpeed (vtable +0x40) in map order; no move when +0x2fb, a status with +0x10 set, +0x2fa, or a status of
  type 0x40; ZOMG (type 0x4000): speed = max(base * 0.5, speed). Same.
- `UpdateMotion` @0x1001731f0: distance += f32(f32(max(1, (round - 85) / 115 * 6.6) * speed) * dt), then
  CPath::Move. Same (`late_speed_factor`, the step in `move`).
- Lives: `CGame::HandleEvent(CBloonEscapedEvent)` @0x1002177d4 -> ApplyPlayerDamage(`CBloon::GetRBE` @0x100172990 =
  definition +0x34, the file RBE). Same.

- `CBloon::GetBloonSpeed` @0x1001729ea: (`CGameRules::GetBloonSpeedModifier` @0x10029cd4c + def +0x44) * def +0x40,
  with the modifier = max(1, (round - rules +0x34) * rules +0x40 + 1) * rules +0x8c. Same as `bloon_speed`.

## 4. Not read in this pass

Glue, Ice.

## Doubts

- Return-to-sender carried bloon popped, leaked or upgraded (`HandleEvent` @0x100403750 / @0x1004037b8 /
  @0x100403784): `OnTargetLost` @0x1004037f2 clears the target (+0x68) and calls the projectile's Terminate (vtable
  +0x1b0) inside the event; the sim terminates on the projectile's next Process (one tick later, after the
  projectile phase order). The carried bloon is locked (no damage, no Process, no regrow), so only damage that
  ignores the lock can reach this; the terminate tasks have no bloon either way. Not changed.
- A stored bloon that regrows (UpgradeBloon) sends no popped / left-store event: the store keeps the deleted
  bloon's pointer (CanFire then reads it). The sim drops it from the store.
- +0x308 (copied to children) is not identified.
