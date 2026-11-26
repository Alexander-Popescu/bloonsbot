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
