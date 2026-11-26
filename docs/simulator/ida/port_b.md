# Port B: bloon, round, path, modifier, game and profile functions against the decompile

Decompiles from `tools/ida_run.py --db portB decomp` (files in `game_data/ida/out_portB/`, named after the first
address of each batch: `0x10010a4f6.c`, `0x10021793c.c`, `0x10024e97e.c`, `0x1002b6dca.c`, `0x1002b79dc.c`).
One line per function: address, name, what was compared, result. "open" = read whole, the sim side not compared
to the end; the note says what is left.

## CBloonManager

- 0x10010a4f6 AttachDecal (1710): picks a decal sprite (`Decals/<name>`, `_small`, `_zomg`/`_bfb`/`_moab`, `_colour`)
  and calls CBloon::AddDecal. not-gameplay (drawing).
- 0x10010714c / 0x10010745c CBloonManager ctor: zeroes the manager, allocates a dummy CBaseTower and a CSpatialHashing.
  not-gameplay (construction; the sim builds a fresh SideState).
- 0x10010775c FindTarget (160): mode switch (1 First, 2 Last, 4/16 Closest, 8 Strongest, 32/64/128 global First,
  1024 First in range, else none). xrefs: no code reference. not-gameplay (dead code; towers target through
  CBaseTower::FindTarget @0x1002b338c, a caller of GetFirstBloon @0x10010781c).
- 0x100108910 FindTargetInArc (447): mode 256 only; the first bloon of GetBloonsInRange whose |wrapped angle - (rot-90)
  in rad| < arc. xrefs: no code reference. not-gameplay (dead code).
- 0x10010ad6e SafeClear (202): deletes every bloon, resets the pop manager, clears spawn modifiers when the bool is
  set. Only caller CSandboxHud::ClearBloons. not-gameplay (sandbox HUD).
- 0x100107676 EmptyTrash (114): deletes the queued bloon objects. not-gameplay (memory).
- 0x100107710 Load (56): allocates the CPopManager (pop sprites). not-gameplay (drawing).
- 0x10010accc Clear (91): ObjectManager clear, pop manager reset, spawn modifiers cleared, +0x3148 counter 0. Game
  reset only; the sim starts each game with a new field. equal.
- 0x10010cba0 ForceNullifyTarget (24): `*target = 0`. equal (targets are cleared by id in the sim).
- 0x100109604 Add(CBloon*) (14): `Add(b, false, false)`. equal (`bloons.add_bloon` defaults).
- 0x1001095fa GetBloonSpawnModifiers (10): returns +0x30. equal (getter).
- 0x10010d488 IncreaseSpawnCounter, 0x10010d494 IncreaseBloonAdjustmentCounter, 0x10010d4a0 Decrease... (12 each):
  `++/-- dword +0x3148 / +0x314c`. open: the readers of these counters and the sim counterpart not located.

## CBloon

- 0x1001734c6 AddDecal (464): parents the decal sprite, offsets it per MOAB type, tints it. not-gameplay (drawing).
- 0x100173b28 DeleteChildren: empty body. not-gameplay.
- 0x1001725f4 CBloon thunk to the ctor. not-gameplay.
- 0x100172980 GetType: SBloonInfo+0x30; 0x1001729c6 GetRadius: SBloonInfo+0x38 (float). equal (getters).
- 0x100172ade IsStatusEffectPresent (72): lower_bound on the status map by key, present iff the key equals. equal
  (`bit in side.bloons.statuses[bid]`).
- 0x100173a1e CheckHit(uint) (68): membership of the id in the 20-entry ring (+0x224, count +0x274). equal
  (`id in side.bloons.hit_ring[bid]`, written by `projectiles.ring_add`).
- 0x100172a44 GetBloonSpeedWithModifiers (153): changed in the second pass (below, item 2). Read whole: `stop = bloon byte +0x2fb`; base GetBloonSpeed;
  for each status (map order) the status vfunc +0x40 (speed); `stop = 1` when a status has byte +0x58 == 0 (not
  marked for removal) and byte +0x10 != 0; `stop -> 0.0`. The sim (`status._speed_with_modifiers`,
  `fs_status.cpp speed_with_modifiers`) multiplies `speed_scale` and stops on `_STOP_MASK` bits. Left to compare:
  what +0x2fb is, which statuses set +0x10, whether a status marked for removal (+0x58) can be present when the speed
  is read in the sim, and that vfunc +0x40 is `speed * scale` for every status class.
- 0x100172c44 MarkStatusEffectsForRemoval (111): for each status with `mask & GetType() != 0`, byte +0x58 = 1.
  open: the sim removal path (`status._remove_mask`) not compared for the deferred mark.
- 0x10010cac6 SetToBeDeleted (137): bytes +0x2fc, +0x2fe = 1; unlinks three intrusive list nodes (+0x1a8, +0x1b8,
  +0x1c8). open: sim side (`status.on_delete`) not compared.
- 0x10017348e CalculatePopReward (55): float +0x310 = modifier vfunc +0x80 (a Calculate* on the source tower's
  modifier). open: which Calculate* slot +0x80 is and the sim counterpart.

## CRoundManager

Read whole, sim side not compared (open): 0x1001572ce EndRound (byte +0x40 = 0, deletes the current CRound),
0x100156038 RemoveBloonWave (finds the wave with id +0x20, deletes it, sends network event 19 when asked, then
CBloonWaveQueueChanged), 0x100156ff6 RemoveModifier (CBloonWave::RemoveModifier on every queued wave),
0x10015702e StartGame (clears a name map of the tower factory), 0x1001572a0 CalculateDuration (CRound::GetDuration or
0), 0x1001572b8 CalculateRBE (CRound +0x18 or 0), 0x100155dc0 SetSpawnBloons (byte +0x41).

## CModifierStack / CTowerStatModifier

- Every float Calculate* of the stack (TargetRange 0x1002b7144, FireDelay 0x1002b71d8, AbilityCooldown 0x1002b7300,
  ProjectileLifetime 0x1002b7394, ProjectileCutOff 0x1002b7428, StatusDuration 0x1002b74c6, StatusSpeedScale
  0x1002b7564, WeaponTargetingArc 0x1002b7602, AircraftSpeed 0x1002b76a0, ProjectileSpeed 0x1002b773e, CashPerPop
  0x1002b77dc, PlacementWidth 0x1002b80e2, PlacementHeight 0x1002b8180): levels ascending, map (insertion id) order,
  only modifiers with byte +0x8 set: `x = (float)(x * a) + b` in float32. equal to `modifiers.apply_stack`.
- Damage 0x1002b792a, FireCount 0x1002b7a8e (input int, `(float)x`), MotionCurveLoops 0x1002b79dc: `(int)` after each
  step. equal for Damage / FireCount (`MODIFIER_INT_STATS`); MotionCurveLoops is not in `MODIFIER_INT_STATS`, but no
  sim code reads a MotionCurveLoops modifier, so no state differs.
- CanTargetCamo 0x1002b7bda, CanPopAllBloons 0x1002b7c88 (and CTowerStatModifier::CalculateCanTargetCamo 0x1002b6ab0):
  `x = value if override else x` per modifier. The sim had `x = (x and a) or b`. changed (commit 7bb45502) in
  `modifiers.apply_flag` and `fs_modifiers.cpp apply_flag`. The data has only `[true, true]` for these flags, so
  current games do not change.
- IsFunctionallyEnabled 0x1002b837c: same override form. equal (`powers_sabotage.functionally_enabled`).
  IsEnabled 0x1002b82ce: same form; open (sim reader not located).
- TargetMode stack 0x1002b7b3e / modifier 0x1002b6a9e: the modifier's mode replaces x when nonzero. open (sim side
  not compared).
- AddModifier 0x1002b6dca: resize to level+1, global static id pre-incremented, map[level][id] = copy, then the copy's
  vfunc +0x10 (OnApply) with the stack's tower; returns the id. equal (`modifiers._insert` sorts by (level, id)).
- RemoveModifier 0x1002b6f58: by (level, id), deletes the two effect sprites, erases. equal.
- CTowerStatModifier float Calculate* (Cost 0x1002b690c, FireDelay 0x1002b6934, AircraftSpeed 0x1002b69da,
  ProjectileSpeed 0x1002b69f4), int ones (PoppingPower 0x1002b6a0e, MotionCurveLoops 0x1002b6a5c, FireCount
  0x1002b6a7c, CollectableMoney 0x1002b6cc8): `(float)(x*a)+b`, int ones truncated. equal.
- CTowerStatModifier::IsEnabled 0x1002b6cea: override form. equal in form; reader open as above.
- CTowerStatModifier::OnApply 0x1002b6642 / OnRemove 0x1002b68c2: create / delete the two CCompoundSprite effects.
  not-gameplay (drawing).
- CTowerStatModifier::UpdateActivity 0x1002b855e: when the required count +0x18 > 0, active (+0x8) =
  `GetNumTowersOfType(type +0x10) >= count`. open: the sim has no active flag (every modifier applies); whether
  any modifier in the data sets a required tower count is not checked.

## CGame

Read whole, open (sim side not compared within the time box):
- 0x10021793c HandleEvent(CRoundEndedEvent) (988): byte +0xe17 = 1; unless the game ended (+0xe16): rule +0x3b8 == 1
  stops the round manager (+0x40 = 0); rule +0x90 != -1: every tower's round counter (+0x18c) += 1, at >= rule the
  tower dies (+0x184 = 1, death sparkles); rule +0x94 != -1 and round % rule == 0: CLostGameEvent; rule byte +0x9a:
  every tower not flagged +0x101 is upgraded once on the lower path (path 4 rules, cap 3, other path <= 2);
  a call on the tower manager whose code is folded under the symbol CAgeGatePromptPopup::FinishedTextInput; rule byte 0:
  AddMoney(source 0x100) with the amount in xmm0 (not shown by the decompile: needs `--asm`).
- 0x1002178a2 HandleEvent(CRoundStartedEvent) (139): +0xe17 = 0; profile +0x148 and +0x150 = round manager +0x28;
  float +0xe1c = rules +0x16c + +0x170.
- 0x100217d70 HandleEvent(CGiveMoneyEvent) (48): unless ended, AddMoney(source 0x80) (amount in xmm0).
- 0x1002137f0 EndGame (45): +0xe16 = 1, round manager +0x40 = 0, profile +0x220 = 1.

## CGameProfile

- 0x10024e97e AddMoney (61, asm read): `cash += amount * (double)GetMoneyMult(source)` (cvtss2sd, mulsd). equal
  (`economy.add_cash`).
- 0x10024e9bc GetMoneyMult (145): exact-key lookup of the source; float32 product of the vector from 1.0. equal
  (`powers_sabotage.money_multiplier`: alive AddCashMult tasks in creation order).
- 0x10024eb0c AddMoneyMult (259) / 0x10024ec1c RemoveMoneyMult (227): per set bit of the mask, push / remove one
  entry equal to the value; then CChangedMoneyMultEvent. equal under the sim's representation (the alive tasks hold
  the entries in add order).
- 0x10024ed00 SetMoney, 0x10024ed42 SetIncome (65 each): both crypt copies (+0xe0/+0xf0, +0x118/+0x128) set.
  0x10024ed84 GetBaseIncome, 0x10024ef16 GetIncomeMultiplier: getters. equal.
- 0x10024ea50 RemoveMoney (117): `if amount <= cash: cash -= amount else cash = 0` (both copies). The sim's
  `economy.spend` / `fs_match.cpp spend` refuses when gated and lets cash go negative when not gated ([sandbox],
  [spectator], a [client] mirror, documented there against traces). open: whether the game's mirror field reaches
  RemoveMoney with amount > cash was not checked; not changed.

## Second pass (the coordinator's four questions)

1. Round start / round end. `tools/dense_hits.py` on `arena_20261124_plan` (park,
   `btdb_20261124_163103_park_Arena_m1.btrace`) slot 0 `--farms 8900` on this branch: real flow field 1 clear 8806,
   timer (8, 4.0) 8814, field 0 clear 8921 with the (8, 2.0) timer, round 8 at 9042; the fork: field 0 clear 8921,
   (8, 2.0, both_host_last) 8921, round 8 at 9042 (the round 9 fail-safe added at 9042). equal; the 9033 of
   OPEN_ISSUES 232 is not reproduced. (`arena_20261107T170852Z`, the session named in the brief, has round 8 at 8633
   and no round start in 8900..9200.) `CGame::HandleEvent(CRoundEndedEvent)` @0x10021793c read with `--asm`:
   +0xe17 = 1; rule +0x3b8 == 1 (SandboxGame) stops the round manager; +0x90 (TowerLifespan) tower age / death;
   +0x94 (ConsumeMostExpensiveTowerRounds) CLostGameEvent every N rounds; byte +0x9a (TowersAutoUpgrade) one upgrade
   per tower; a call into a 6-byte empty function (symbol CAgeGatePromptPopup::FinishedTextInput); byte +0
   (CanEarnMoney): `AddMoney((double)(int)((float)round + C @0x100b186c8), 0x100)`. In `Default.mode` these are -1 / -1
   / false / false and no mode file sets them (the offsets are matched to the keys by their -1 / false sentinels and
   their order in the file): not reachable in 6.24 data. `HandleEvent(CRoundStartedEvent)` @0x1002178a2: +0xe17 = 0
   (the sim clears `completed_at`), profile +0x148/+0x150 = round, float +0xe1c = rules +0x16c + +0x170 (readers not
   traced). `HandleEvent(CGiveMoneyEvent)` @0x100217d70 (asm): unless ended, `AddMoney((double)event+8, 0x80)`.
   The timers themselves are in `CGameScreen` (`AddTimer`, `UpdateRoundStartTimer`), verified earlier (ES §2.4).
2. Bloon stop (GetBloonSpeedWithModifiers @0x100172a44, only caller CShredBloon::Process). Status +0x10 is written
   by: CStatusEffect ctor 0; CIceStatusEffect::Apply @0x1001daffa 1; CMoveToPathStatusEffect ctor @0x1001e25a8 1
   (TempestTornado ctor @0x10012a9aa calls it); CVacStatusEffect ctor @0x1001c52ce 1, cleared on release in Apply
   @0x1001c54f2. Not written by Stun (a CModifySpeedStatusEffect with scale 0.0, type 0x40), Glue, Napalm, Hold,
   MoveOnCurve, BloonChipperSuck, Shred, Daze, ModifySpeed. Bloon +0x2fb: CShredBloon::Apply @0x1001bdda8 writes
   the word +0x2fa = 1 (so +0x2fb = 0); CMoveToPath::Remove clears it; no setter found. Game set: {Ice, MoveToPath,
   TempestTornado, Vac (attached)} live, plus Stun through its 0.0 scale. Sim set: {Ice, Stun}. changed (commit
   078ab897): `stop_path` statuses also stop. Checks: four chunks pass, smoke passed; the fork above shows the
   shredded bloons 1438 / 1456 / 1457 leaving at the real ticks.
3. Modifier active flag: `CTowerFactory::ReadTowerModifier` @0x1000a064a reads it from `ActiveTowerRequirement`
   {`TowerType`, `NumRequired`}; no file under `game_data` has that key. not reachable in 6.24 data; nothing changed.
4. `RemoveMoney` @0x10024ea50: its callers (xrefs) are tower_placement::buy_tower, the upgrade-screen buttons,
   CBloonSpawningScreen::SendBloons, CIncomeBoostScreen, CIncomeTax, battle cards: all actions of the local player.
   No network handler calls it, so the game never debits a mirror field; its cash is the network copy. The sim's
   debit on a mirror (cash may go negative, resynchronised by `SetCash`) is the sim's own prediction of the
   opponent's spending, not a port of RemoveMoney. On the local field the sim refuses an unaffordable purchase; the
   game's clamp would need a local caller passing more than the cash (not checked). Nothing changed.

## Not reached in the time box

CRoundManager SendBloonWave(card) 0x100156138, AddRoundHierarchy, Clear, GetRoundHint, ClearRoundHierarchy, ctors;
CBloonWave / CRound rows; every CPathManager row; CModifierStack HasEnabled/HasDisabledSubTasksModifiers,
IsPriorityLevelEmpty, RemoveAllModifiers, RemoveModifiersAtPriority, SetUserTower, SubscribeToEvents, the two
HandleEvent, CalculateWeaponSlotEnabled; CTowerStatModifier ctor, operator=, SetSubtaskEnabled,
CalculateSubtaskEnabled, CalculateWeaponSlotEnabled, the remaining small Calculate* and Has*; CGame ResetGame,
Load*, HandleEvent(CTowerSpawnedEvent / CPowerPlayedEvent / ...), the sparkle/weather functions; CGameProfile
inventory, limited towers, hand cards, power trackers, RecordGameStartTime, BloonRoundReducer.

## Port P2: bloon statuses, paths, rounds (2026-11-26)

Decompiles from `tools/ida_run.py --db portP2b decomp` (files in `game_data/ida/out_portP2b/`). One line per function:
address, name, what the game does, the sim's counterpart, result.

### Status effects

- 0x1001f3268 CStatusEffect ctor (225): bloon 0, +0x10 (stop path) 0, duration = remaining = 2.0, the filter's
  include / exclude terms copied, expired +0x58 0, user tower 0, layers +0x68 = layers left +0x6c = the argument,
  +0x70 = 0. equal (`StatusInstance` defaults; the 2.0 default is `_STATUS_DEFAULT_DURATION`).
- 0x100090214 CStatusEffect::CalculateBloonSpeed (6): returns the speed unchanged. equal (a status without
  `speed_scale` contributes nothing). 0x1001f3412 IncreasePopCount (28): the user tower's pop counter (vtable +408).
  not-gameplay (statistics).
- 0x1001e1bea CModifySpeedStatusEffect ctor (102): CStatusEffect(layers, filter); type +0x78, speed scale +0x80,
  keep flag +0x84, duration = remaining. 0x1001e1c76 Apply / 0x1001e1d7e Remove: empty. 0x1001848e8 GetType: +0x78.
  equal.
- 0x1001d8a14 CGlueStatusEffect ctor (188): CModifySpeedStatusEffect(type, speed, duration, layers, the task's
  filter, keep false); rate +0x1cc, timer +0x1d0 (the task's InitialTimer), speed +0x1d4. equal (`apply_status`:
  `damage_rate`, `dot_timer = InitialTimer`). 0x1001d8302 Apply (136): a graphic flag from the bloon's +0x2ac bit 2,
  the MOAB sprite, ApplyGraphic. 0x1001d8728 Remove (61): deletes the sprite. both not-gameplay (drawing).
  Process @0x1001d8766 re-read: remaining -= dt (expired at <= 0), then `rate >= 0`: timer += dt, `timer >= rate`
  -> timer -= rate, ApplyDamage(1.0, 0, false). The sim tests `rate > 0`; no 6.24 glue has rate 0 (GlueGunner -1,
  2.1, 1.9465, 0.5, 0.1; StrongTop / StrongBottom -1; TrackPower_MonkeyGlue 2.29): not reachable.
- 0x100397074 CIceStatusEffect ctor (228): CStatusEffect(layers, empty filter), duration = remaining.
  0x1001dafee GetType: 1. 0x1001db28a Process (473): only while not expired: remaining -= dt; <= 0 ->
  RemoveIceShards and expired; the rest switches the ice sprite. 0x1001db4a4 RemoveIceShards (91): an IceShards
  (0x200) effect on the bloon is marked expired. 0x1001db20a Remove (128): the bloon's +0x2a0 bit 1 (Piercing
  immunity) cleared unless +0x1b9 (the bloon had it before Apply), and a ViralFrost (0x100) effect marked expired.
  0x1001db57a GetCopy (88): new Ice(duration, layers), layers / layers left, remaining and +0x1b9 copied (a child
  keeps the parent's remaining). all equal (`_process_one`, `tick_statuses`, `_run_remove`, `extra_immunity` from
  the type immunity and the Ice bit, `_copy_for_child`; C++ `process_generic`, `run_remove`). No 6.24 Ice task has a
  TargetingFilter (`IceTower.weapon`), so the empty filter of the game's Ice and the task filter the sim keeps on
  the copy agree.
- 0x1001f4402 CStunStatusEffect ctor (122): CModifySpeedStatusEffect(0x40, speed 0.0, duration, layers, the task's
  filter). 0x1001f4532 Apply (416) / 0x1001f47fa Remove (19): the "confused" sprite. not-gameplay (drawing).
  0x1001f478e Process (57): remaining -= dt, expired at <= 0. 0x1001f4728 GetCopy (82): new Stun(duration, layers,
  filter), layers left copied (CopyTo @0x100124a20), remaining copied. equal (Stun is not in
  `_MODIFY_SPEED_COPY_RESET`; the stop is `stun_seen` in `tick_statuses`).
- 0x1001e9bae CNapalmStatusEffect ctor (250): CStatusEffect(layers -1, empty filter), duration = remaining, rate
  +0x228, timer +0x22c = 0, +0x70 = 1. Built by CApplyStatusEffectTask::Apply @0x100396382 with (Duration through
  the modifier stack, DamageRate); NumPersists and InitialTimer are not passed. The 6.24 task (MortarTower Burny
  Stuff: DamageRate 2, Duration 6) has neither, so the sim's `layers_left = -1`, `dot_timer = 0` agree.
  0x1001ea002 GetType: 8. 0x1001e9d80 Apply (257) / 0x1001ea0c4 Remove (16): sprite. not-gameplay.
  Process @0x1001ea00e re-read: remaining -= dt, **expired at remaining < 0.0** (strict), then the DoT with
  threshold `rate - 0.0001`. The sim expired Napalm at `<= 0`. changed: `status._process_one` and
  `fs_status.cpp process_generic` expire Napalm at `remaining < 0.0`.
- 0x10008ff5c CDamageOverTimeStatusEffect ctor (210): CStatusEffect(layers, empty filter); rate +0x74, timer +0x78
  = 0, range +0x7c (RangeFromTower, read scaled by 0.625), +0x80 UseTowerRangeModifier (ReadTask @0x1000b3125 /
  next key). Duration is not passed: remaining stays 2.0 and Process never decrements it. 0x10009004c Apply,
  0x1000901e8 Remove: empty. 0x1000900ca GetType: 0x10000000.
  Process @0x1000900d6 re-read: when the user tower is set and range >= 0: r = range, or the tower's
  `CModifierStack` TargetRange of it when +0x80 is set; `d² > r²` (tower position minus bloon position, float32)
  marks the effect expired and **the damage step below still runs this tick**; then rate >= 0: timer += dt,
  `timer >= rate` -> timer -= rate, ApplyDamage(1.0). 6.24 data: `MonkeySubRadioactive.weapon` (DamageRate 0.5,
  NumPersists -1, RangeFromTower 125, UseTowerRangeModifier true, no Duration). The sim returned "expired" before
  the damage step and ignored UseTowerRangeModifier. changed: `status._process_one` (marks expired, damage still
  runs; `modifiers.effective_value(tower, "TargetRange", r)` when UseTowerRangeModifier) and `fs_status.cpp
  process_generic` (`mod_value(src->mods, KM::TargetRange, r)`, `StatusParams.use_trm` read in
  `fs_status_io.cpp params_cache`).
- 0x1001248b0 CHoldBloonStatusEffect ctor (183): CStatusEffect(layers, empty filter), type +0x78, duration +0x14
  (remaining stays 2.0). 0x100124a3a Process: empty (never expires by time). 0x1001249d0 GetCopy (61): new
  Hold(type, duration, layers), layers / layers left copied. 0x100124a54 GetType: +0x78. 0x100124a20 CopyTo (26):
  layers and layers left copied to the other effect. equal (`apply_status`: Hold permanent; `_copy_for_child`).
- 0x100187dfc CBloonChipperSuckStatusEffect ctor (152): CStatusEffect(layers, empty filter). 0x100187f08 Apply,
  0x100187f0e Remove, 0x100187f14 Process: empty. 0x100187eb2 GetCopy (55): new effect with layers = the parent's
  layers left, user tower copied. 0x100187efc GetType: 0x8000000. equal (the sim keeps `layers_left` only).
- 0x1001c5780 CVacStatusEffect::GetCopy (80): new Vac(duration, layers), layers / layers left, remaining and the
  user tower copied; the rest fresh. equal (`_vac_copy`). 0x1001c57e4 GetType: 0x4000000. 0x1001c59e6
  HandleEvent(CBloonPoppedEvent) (45): the popped bloon is this effect's bloon -> ReleaseBloon((1, 1)); ReleaseBloon
  @0x1001c56dc clears the bloon pointer +0x8, so a released Vac never releases twice. equal (`on_pop`: not
  released -> `_vac_release`). 0x1001c5a46 HandleEvent(CTowerRemovedEvent) (56): the removed tower is the user tower
  -> expired; still attached -> ReleaseBloon((1, 1)). equal (`on_tower_removed`). Open: ReleaseBloon writes bloon
  +0x2a8 back from +0xa4 (saved by Apply, which sets +0x2a8 = 4); the readers of bloon +0x2a8 are not traced and the
  sim has no such field.
- 0x10012a9aa CTempestTornadoStatusEffect ctor (31): the MoveToPath ctor with the Tornado vtable. 0x10012a9fa
  GetType: 0x20. 0x10012aa06 GetCopy (138): the same fields as CMoveToPathStatusEffect::GetCopy @0x1001e285e
  (+0x68, +0x74..+0x8c, +0x8c byte, +0x98, user tower). equal (`_mtp_copy` serves both).
- 0x1001e28f2 CMoveToPathStatusEffect::GetType: 0x10. 0x1001be27e CShredBloon::GetType: 0x800000. 0x1001864f4
  CMoveOnCurveStatusEffect::GetType: 0x1000000. equal (`STATUS_FLAGS`).
- 0x1001eac94 CRegenStatusEffect::Remove (23): ChangeGraphicBase(bloon flags +0x2ac without bit 2) (the regrow
  sprite). not-gameplay (drawing; the sim's `regrow` flag is cleared by the RemoveStatusEffect callers).
- 0x1001844b4 CDazeStatusEffect ctor (127): CModifySpeedStatusEffect(0x2000000, **speed 0.5**, duration, layers, the
  task's filter) (CApplyStatusEffectTask::Apply @0x1003966d7 passes duration, layers, filter: SpeedScale is not
  used). 0x100184868 Process (57): remaining -= dt, expired at <= 0. 0x100184802 GetCopy (82): new Daze, layers left
  copied (CopyTo), **remaining = the parent's duration**. 0x10018460c Apply (416) / 0x1001848d4 Remove (19): the
  "confused" sprite (not-gameplay). The sim built Daze as a generic status with the task's SpeedScale and copied
  the parent's remaining. changed: `status.apply_status` (speed 0.5), `_MODIFY_SPEED_COPY_RESET` (+ DazeEffect);
  `fs_status.cpp` apply (speed 0.5) and `copy_for_child` (reset mask + ST_DAZE). Whether a 6.24 weapon applies
  DazeEffect was not searched.
- AbsoluteZero (0x20000): CApplyStatusEffectTask::Apply (vtable store @0x1003961c9) builds a CIceStatusEffect(duration, layers)
  with the CAbsoluteZeroStatusEffect vtable, whose entries (`vtable CAbsoluteZeroStatusEffect`) are Ice's Apply
  @0x1001daffa, Remove @0x1001db20a and Process @0x1001db28a, plus 0x10039723a GetType (0x20000) and 0x1003971c4
  GetCopy (98: a new Ice(duration, layers), layers and +0x1b9 copied, remaining not, so the copy has its full
  duration). Ice's Apply sets the live-status stop flag +0x10, saves and sets the bloon's Piercing immunity bit.
  6.24 data: `IceTower/AbsoluteZero.weapon` (Duration 4.0, NumPersists 2). The sim treated it as a plain timed
  status (no stop, no Piercing immunity, parent's remaining on the copy). changed: `status._STOP_MASK` (+
  AbsoluteZero), `tick_statuses` (IceShards expiry, Piercing), `extra_immunity`, `is_frozen`, `_run_remove`
  (ViralFrost expiry), `_copy_for_child` (remaining = duration); C++ `ST_STOP_MASK` / `ST_ICE_CLASS`
  (`fs_status.h`), `fs_status.cpp` walk, `run_remove`, `copy_for_child`, `fs_tasks.cpp is_frozen`. Not modelled
  (both engines): when Ice and AbsoluteZero overlap, the first one removed clears the Piercing bit unless its +0x1b9
  says the bloon had it at its Apply; the sim keeps the immunity while either is present.
- 0x1001d0b84 CCamoStatusEffect ctor (147): layers -1, empty filter. 0x1001d0c5c Apply (23) / 0x1001d0cd0 Remove
  (23): ChangeGraphicBase with / without bit 1 (the camo sprite). 0x1001d0c7a GetCopy (49): layers copied.
  0x1001d0cbe GetType: 0x800. 0x1001d0cca Process: empty. equal (the sim's `camo` column; RemoveStatusEffect(Camo)
  clears it in `remove_status`).
- 0x100496c9e CDamageMultiplierStatusEffect ctor (224): type, duration = remaining, layers, multiplier +0x80, add
  +0x84 (CApplyStatusEffectTask::Apply, the 0x200000000 branch: DamageRate and (float)(int) task +0x254). 0x100496dce GetCopy (107):
  new(type, remaining, layers, mult, add), layers, remaining and mult copied. 0x100496e4c CopyTo (52), 0x100496e80
  Process (32: remaining -= dt, <= 0 expired), 0x100496ea6 GetType (+0x78), 0x100496dc2 Apply / 0x100496ea0 Remove
  (empty). equal (`powers_tower._apply_damage_multiplier` keeps Multiplier / Add; generic copy and Process).
- 0x100677e0e CDiminishingReturnsStatusEffect ctor (209): layers 1, empty timer and count maps, duration =
  remaining. 0x100677efe GetCopy (121): layers, remaining and both maps copied (never reached through a pop: one layer).
  0x1006781b6 GetNumApplications (66): the count of the type or 0. 0x100677f8a GetType: 0x40000000. 0x100677f96
  Apply / 0x100677f9c Remove: empty. equal (`_diminishing_returns`, `_dr_process`).
- 0x1001bd1c4 CFoamStatusEffect ctor (147): layers -1. 0x1001bd29c Apply (55): RemoveStatusEffect(Camo) then
  (Regen). 0x1001bd2da GetCopy (47): layers copied (a child's Foam runs Apply on the child). equal (`_run_apply`
  flare branch; `on_pop` runs Apply on the copies). 0x1001f265c CSignalFlareStatusEffect::Apply (19):
  RemoveStatusEffect(Camo); 0x1001f2676 GetCopy (47): layers copied. equal.
- 0x1001c75ba CFreeplayStatusEffect ctor (169), 0x1001c7756 GetCopy (51), 0x1001c77a8 Process (28: the sprite's
  Process), 0x1001c77c4 Remove (45: deletes the sprite). not-gameplay (drawing).
- 0x1001f99d6 CEffectStatusEffect ctor (237): type +0x220, duration = remaining, layers, +0x70 = 1; 0x1001f9d04
  Process (59): only while remaining > 0: remaining -= dt, <= 0 expired; 0x1001f9ca6 GetCopy (75): (type, layers left,
  remaining as duration), user tower; 0x1001f9d88 GetType (+0x220); 0x1001f9b7a Apply (118) / 0x1001f9d78 Remove
  (16): sprite. Only caller of the ctor: CTransferGameTask::FireAt @0x100615e38. The sim side was not compared.
- 0x1001f8206 CViralFrostStatusEffect ctor (237): CWeaponStatusEffect(0x100, FireMode 8, layers -1, delay 0, max -1),
  depth +0x98, duration = remaining; 0x1001f8350 Apply (34): CWeaponStatusEffect::Apply then RemoveStatusEffect(Camo);
  0x1001f8372 GetCopy (92): new(duration, depth), layers copied; 0x1001f83e2 Process (45): remaining -= dt; depth 0
  -> expired; else not expired -> CWeaponStatusEffect::Process. 0x1001f8dac CWeaponStatusEffect ctor (281): type
  +0x74, factory, weapon clone, FireMode +0x88, delay +0x8c, max +0x90, +0x94 = 0, clone fires from the bloon;
  0x1001f8ff8 GetCopy (169): layers, duration / remaining and +0x8c copied; 0x1001f90b6 GetType (+0x74);
  0x1001f918a FireWeapon (39): the clone's Fire with the bloon as origin. equal (`_new_weapon_status`, `_wse_copy`,
  `_wse_apply`, `_wse_process`, `weapons.fire_from_bloon`).

### Paths

- 0x100241a40 CPathManager ctor (144), 0x100241bce Clear (246): zeroed manager, spawn index +0x80 = -1; Clear
  deletes the cached paths and the path modifiers. not-gameplay (construction / reset; the sim builds the routes per
  game).
- 0x100241f82 GeneratePath(int) (264): the cached path of spawn node `nodes[i]` (+0x68 list) or a new one from
  `CDepthFirstPathFinder::FindPath(node, -1)`, cached. 0x1002420f6 GeneratePath(from, to, cache) (262): the same
  with a target node; one caller, CMap::LoadMapFile @0x100228022 (BloonSendPath, cached). The sim follows the single
  out link of each node (`maps.build_route`); no 6.24 node has two out links, so the depth-first path is that chain.
  equal. Note: LoadMapFile stores a null send path when the map has no BloonSendPath key; the sim defaults it to
  node 0 (not checked whether every map file has the key).
- 0x100241f72 GeneratePath(void) (16), 0x10024262a NextSpawnNode (71), 0x1002420ae FindPathInCache (71): no code
  reference (xrefs empty). not-gameplay (dead code).
- 0x100242758 GetNaturalBloonSpawnNodes (356): the concatenated node lists of the path modifiers (vtable +32), or
  {0} when empty. equal (`natural_spawn_nodes_for_round`: the pattern row, else spawn index 0).
- 0x100241d4e AddPathModifier (318) / 0x100242672 RemovePathModifier (43): vector push without duplicates /
  std::remove. equal (map modifiers are loaded once, `maps._pattern`).
- 0x100242a7e GetPaths (356): (GeneratePath(i), node) for every spawn index; caller CCreateAtPathPointTask::FireAt.
  equal (the per-side route table).
- 0x1002428f2 GetPathLengths (364): the lengths of the cached paths; caller CGame::LoadMap @0x100215a92, which
  builds per path a 64-entry table at CGame+0xe90 (weights `i²/100 + 44.8` for i = 63..0, cumulative, scaled to the
  path length). Open: the readers of CGame+0xe90 are not traced; the sim has no such table.

### Rounds and waves

- 0x100155b50 CRoundManager ctor (89), 0x100155c20 Clear (293), 0x100155dca AddRoundHierarchy (295),
  0x100155ef2 ClearRoundHierarchy (18), 0x10015702e StartGame (24): construction / reset / the round-file name list.
  not-gameplay (setup; the sim loads the rounds from data).
- 0x100155d50 GetRoundHint (87): the round's hint string. not-gameplay (UI).
- 0x100155dc0 SetSpawnBloons (10): byte +0x41; one caller, CGame::ResetGame. equal (spawning always on).
- 0x1001572ce EndRound (52): +0x40 = 0, current CRound deleted. 0x1001572a0 CalculateDuration (24), 0x1001572b8
  CalculateRBE (22): getters of the current round. equal.
- 0x100156038 RemoveBloonWave (255): erase the queued wave with the id, network event 19 when asked,
  CBloonWaveQueueChanged; callers CGameScreen::HandleRemovedBloonWave (opponent message) and
  CTutorialOverlayScreen. not-gameplay (network / tutorial; the sim's send queue comes from the record).
- 0x100156ff6 RemoveModifier (55) -> 0x10034aeb6 CBloonWave::RemoveModifier (86): on every queued wave the first
  modifier entry with the id is erased. Called by CBloonManager::Process for a spawn modifier that ends. equal
  (`powers_bloon.upkeep`; one entry per modifier id per wave).
- 0x100156138 SendBloonWave(id, SBattleCardInfo, ...) (1550): called by CBloonSpawningScreen::SendBloons only with
  a battle card (`a6 != null`) and by CGameScreen::HandleSentCardBloonWave. not reachable in arena play (card
  games only).
- 0x10029bdc2 CRound::AddWave (248): push the wave, RBE += its RBE. equal (`rounds.base_rbe`).
