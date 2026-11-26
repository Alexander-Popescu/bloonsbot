# Cobra x/4 Misdirection (CTransferGameTask)

Database `misdir` (`game_data/ida/out_misdir/`, earlier reads `out_portQ3b/0x100615e38.c`). Data:
`CobraMonkey/CobraMonkeyMisdirection.weapon` (slot 7 of CobraMonkey x/4).

## The weapon

ManuallyFired, CooldownTime 15, StartsOnCooldown, TargetRange 140, SelfTargetMode Strong, CanSelfTargetCamo,
TargetingFilter Include BloonType Red .. Ceramic, MOAB, BFB (no ZOMG). Tasks: AreaOfEffect (Range 140, MaxTargets 1,
Sort, UseRangeModifier) > [Effect (sprite), TransferGame {CooldownTimes: Red .. Rainbow 5, Ceramic 15, MOAB 30,
BFB 60}], then an Effect (sprite). The AoE (engine generic code) picks the one target and runs TransferGame on it.

## CTransferGameTask

- FireAt @0x100615e38 (bloon = the AoE target, +0x1f0):
  1. CBloonMisdirectedEvent(bloon) on the owner's event manager: `SPursuitInfo::HandleEvent` @0x1002b0804 clears an
     aircraft pursuit target equal to the bloon (the only subscriber).
  2. start = CPath::GetStartPosition of the other game's natural path (GameScreen +0x1050 + 8 * (slot == 0), its
     CBloonManager +0x30d8): target +0x200 = arrival +0x208 = start. Slot 1: target x = min(start x, own CMap
     +0x68 (x0)); slot 0: target x = max(start x, own CMap +0x6c (x1)).
  3. RemoveStatusEffect(~0xc00): every status but Regen / Camo.
  4. AddStatusEffect(CEffectStatusEffect(0x20000000 Misdirection, layers -1, duration -1)): its Process
     @0x1001f9d04 only counts a positive remaining down, so it never expires by time.
  5. weapon +0x194 (CooldownTime) = CooldownTimes[bloon type] (std::map lower_bound + equal test), kept until the
     next fire.
  6. bloon word +0x2f9 = 0x100: +0x2f9 (active) = 0, +0x2fa (no movement) = 1; transferred +0x210 = 0.
- Process @0x10061611a (the owner's TASKS phase): no bloon -> Terminate. step = f32(dt * 315).
  - Before the transfer: d = target - pos, len = sqrtf(d.x^2 + d.y^2), dir = d / len ((1, 1) when len == 0),
    pos += step * dir; slot 1 transfers once x <= +0x68, slot 0 once x >= +0x6c.
  - After: d = arrival - pos, dir as above, pos += step * dir; when (arrival - pos) . dir < 0: pos = arrival,
    +0x2f9 = 1 / +0x2fa = 0, RemoveStatusEffect(~0xc00) (the Misdirection marker goes), Terminate.
- TransferGame @0x1006164f4: the position is saved; transferred = 1; own CBloonManager vt+0x18 (remove) and the
  three list links (+0x1a8 / +0x1b8 / +0x1c8: the natural list among them) dropped; other CBloonManager vt+0x10 =
  Add(b) = Add(b, false, false) @0x100109612; the saved position put back; distance +0x340 = 0; arrival = the start
  of the bloon's path +0x338 (the receiver's natural path Add gave it).
- Add(b, false, false) on a moved bloon: the receiver's spawn modifiers with Affects natural (filter, persists; rank
  increase skipped while the Misdirection marker is present; HealthMultiplier sets health = max health =
  f32(HM * max health); speed / visual statuses added with refresh 0), append to the bloon vector, path = the
  receiver's natural path (distance 0), the natural list, CBloonSpawnedEvent (pattern rotation, spawn-event tasks).
  Layers, health, Regen / Camo and their timers stay with the bloon.
- ReleaseBloon @0x100616640 (+0x2f9 = 1, +0x2fa = 0, RemoveStatusEffect(~0xc00), sprite 0): no caller in this read
  of the task's code paths.

## Sim (both engines)

- Python `engine/tasks/special.py` (`transfer_game`, `TransferState`, `live_transfer_game`, `_transfer_bloon`),
  C++ `cpp/full/fs_tasks.cpp` (`do_transfer_game`, `live_transfer`), `fs_bloons.cpp` (`transfer_bloon`); node code 55
  (`fast/static.py _c_transfer_game`: `tg_cd`), live tuple `"transfer_game"` (`fast/bridge.py`, `fs_io.cpp`), ABI 24.
- Frames: the slot geometry is taken from the field's map side (`constants.FIELD_ORIGIN`: left field screen x 16 ..
  256 = CMap rect (x0, x1) of slot 0, right field 256 .. 496 = slot 1; the recorded rects, `trace/diff.py
  rect_xform`). Field-local x = screen x - 16 (left) / - 256 (right), y unchanged; the task keeps the flight point in
  screen units (float32) and writes the bloon's local position from it each tick. Left field: target x =
  max(start x, 256), transfer at x >= 256; right field: min(start x, 256), transfer at x <= 256.
- Flags: +0x2f9 = 0 / +0x2fa = 1 are `BF_INACTIVE | BF_NOMOVE` (untargetable, no collision / AoE, no path
  movement); the Freeplay column is cleared with the strip (the Freeplay status is not Regen / Camo).
- The moved bloon gets a new id on the receiving table (ascending-id vector order; the game appends the same object):
  its columns, statuses, hit ring, MOAB ancestors, overflow, last damage type, engine flags and regrow history go
  with it; `ug_hold` (a path cursor of the old path) is dropped; `sent` False, natural True (the natural list and
  round completion of the receiver), distance 0, route = the receiver's natural spawn node; spawn modifiers with
  Affects natural apply (HealthMultiplier sets health = max health = f32(HM * max health)), no rank increase.
- Tick order: the transfer runs in the owner's TASKS phase. A slot-0 owner's bloon is in slot 1's table before slot
  1's BLOONS phase of the same tick (the game: slot 0's CGame::Process, then slot 1's); a slot-1 owner's bloon is seen
  by slot 0 from the next tick.
- Leaks: the bloon belongs to the receiver from the transfer on; its leak costs the receiver's lives as a natural
  bloon's (EV_BLOON_LEAKED sent False).
- The weapon's CooldownTime override is `WeaponState.cooldown_override` (the farm spread's field): the cooldown read
  each tick (`weapons.base_cooldown`) uses it until the next fire sets it again.
- Shadow forks (`fullsim.cpp`): a TransferGame node in either field's trees, or a live transfer, refuses the shadow
  (COBRA): it moves bloons into or out of the frozen field.

## Check

`tools/misdir_uses.py`: 31 Misdirection uses in the pool, all in DUEFRCU (snowy_castle, player 0, Cobras 2/4,
rounds 37-42). `tools/validity_seats.py --run` of DUEFRCU, then `misdir_uses.py --lives OUT.json 36 42`:

| | r36 | r37 | r38 | r39 | r40 | r41 | r42 | end |
|---|---|---|---|---|---|---|---|---|
| record, seat 0 lost | 0 | 0 | 0 | 0 | 0 | 0 | 150 | r42 tick 66010 |
| before, seat 0 lost | 0 | 0 | 0 | 156 | - | - | - | r39 tick 58203 |
| after, seat 0 lost | 0 | 0 | 0 | 0 | 0 | 0 | 163 | r42 tick 65956 |

Seat 1 (1 life from round 33) loses 0 in rounds 36-42 in the record and after. Engines: the cobra tests of
`tests/fast/test_tasks_native.py` run Misdirection both ways digest-equal every tick.

## Open

- `abilities.ability_status` / `ability_cooldown` (observation, `fs_obs.cpp`) still report the data CooldownTime, not
  the override.
- A projectile or task of the owner's field that held the bloon as its target loses it at the transfer (a new id on
  the other table; CLEAN_TARGETS drops the old one). What the game's owner-field tasks do with that pointer
  (CWeaponTaskManager::CleanTargets on a bloon now in the other manager) was not read.
