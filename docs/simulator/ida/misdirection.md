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

Work in progress: see the commits of branch `misdir`.
