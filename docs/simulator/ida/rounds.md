# Rounds, sends, income and the bot's powers: binary readings (IDA, Hex-Rays, 2026-11-25)

Database `game_data/ida/round.i64` (copy of `BTDB-Steam.i64`), queried with `tools/ida_run.py --db round`. Each item
states the code read, then the simulator code it was compared with (Python `bloonsim/`, C++ `bloonsim/cpp/full/`).
ES = `docs/simulator/engine_semantics.md`.

## 1. Round manager

### Round start
- `CGameScreen::StartRound` @0x1004d2c58: `CRoundManager::StartNextRound` on slot 0's round manager, then on slot 1's
  only when `CGameScreen+0x6c5` (two fields) is set. `StartNextRound` @0x100157046 = `StartRound(rm+0x28 + 1)`.
- `CRoundManager::StartRound` @0x100157070: round from the factory list, else `ConstructFreeplayRound`; sets the round
  index (rm+0x28 / +0x30), `rm+0x3c = CRound::GetDuration()`, `rm+0x38 = CRound+0x18`, `rm+0x40 = 1`, then
  `CRoundStartedEvent(round, duration)`.
- `CRound::GetDuration` @0x10029bd2c: `max` over the waves of `f32(wave+0x14 + wave+0x18)` (start + duration), 0.0 for
  no waves. Sim `engine.spawning.spawn_window` (same float32 max). Same.
- After the two starts (host, or `+0x1074` set): fail-safe timer `{threshold = f32(f32(window + 10.0) + float(rm+0x28)),
  round = rm+0x28 + 1}` through `AddTimer` (0x1004d2d3d), the round seed message (event 13) carrying `threshold +
  gameTime`, `ReSeedTowers`. Then `+0x1163` (guest done) = `!(+0x6c5)`, `+0x1164` (host done) = 0. Sim
  `match.rounds.start_round` (rounds.py:233), C++ `fs_round.cpp start_round`: same arithmetic, same order.
- `CGameScreen::Init` @0x1004c41a2 subscribes the screen to `CRoundEndedEvent` of the local game only
  (`CObserver<CRoundEndedEvent>::Subscribe(this+0x1e0, (this+0x1c8)->events)`, line `0x1004c4d9f`): a mirror field's
  round end schedules nothing. Sim: only the host slot schedules; the guest slot posts `round_complete`. Same.

### Round end ("clear") for one field
`CGame::ProcessGame` @0x10021414a, after the tick's systems: round index >= 0, `HasRoundFinishedSpawning`
(@0x100155da8 -> `CRound::HasFinishedSpawning` @0x10029bd6e: every natural wave's count +0x10 is 0; no round = true),
`rm+0x40` set, profile+0x220 clear (the flag that also stops `CRoundManager::Process`; meaning not traced), `CGame+0xe17` clear; then, with `PauseBetweenRounds`
(`CGameRules+1`), the natural-bloon list at `CBloonManager+0x30a8` must be empty (head 0 or self-linked). Then
`CRoundEndedEvent(round, rm+0x3c)`. Sent bloons and children are not in that list. Sim
`match.rounds.process_round_end_check` (rounds.py:478-495), C++ `fs_round.cpp`: same conditions.

### Scheduling (host = slot 0)
- `CGameScreen::HandleEvent(CRoundEndedEvent)` @0x1004d7914: slot 1 sends `SOpponentRoundComplete` (event 14, its round).
  `+0x1164` = 1. If `+0x1074` is set the host-side scheduling needs `CGameRules+2`, else it runs only on slot 0:
  `AddTimer(4.5 s, round + 1)` + event 13 (`now + 4.5`); then if `+0x1163` (guest already done):
  `AddTimer(2.0 s)` + event 13.
- `CGameScreen::HandleRoundComplete` @0x1004dbe6e: `+0x1163` = 1 when the message round equals the opponent field's
  round index; on slot 0 with `+0x1163`: `AddTimer(4.0 s)` + event 13; then, with `+0x1164`, `+0x1163` and
  `CGameRules+2`: `AddTimer(1.0 s)` (dead: `CGameRules+2` is never set, ES §2.4).
- Sim `complete_round` / `handle_round_complete` (rounds.py:455-508), constants.py:108-113, C++ fs_round.cpp:591-616:
  4.5 / 2.0 / 4.0, the stale-round test, the 1.0 branch left out. Same.

### Waves
- `CRoundManager::Process` @0x100155f04, only while profile+0x220 is clear (gsp+0x1d0 -> +0x220) and `rm+0x41` (SetSpawnBloons) is set:
  `CRound::Process` (@0x10029beba: every natural wave), then the head of the sent queue `rm+0x48` (deleted when its
  count reaches 0, `CBloonWaveQueueChanged`), then the head of the second queue `rm+0x60` (send-to-self).
- `CBloonWave::CBloonWave` @0x10034aaae: `interval(+0x24) = duration(info+0x10) / (float)count`, `timer(+0x28) =
  -info+0xc` (start time of a natural wave, `Interval` of a sent one).
- `CBloonWave::Process` @0x10034ab98: `timer += dt`; for each modifier: remaining >= 0 -> `mult *= IntervalMult`,
  `remaining -= dt`; remaining < 0 -> erased; `if timer >= mult * interval`: `SpawnBloon`, `timer -= mult * interval`.
- Sim `engine.spawning.tick_wave` / `sent_wave_runtime` / `natural_wave_runtime`, C++ fs_round.cpp:101-149. Same.

## 2. Sends and income

- `CBloonSpawningScreen::SendBloons` @0x1004b4bcc: refused when `IsBloonSendQueueFull` (@0x100157302: size(rm+0x48) >=
  `CGameRules+0x3a4`, 5) on the sender's mirror of the opponent field, or `cash < cost` (cost is the caller's float
  argument). Then `CalculateIncomeChange`, `RemoveMoney(cost)`, `UpdateIncome(change)` and `CIncomeChangedEvent` on
  the sender at once; `SendBloonWave(sendNet = 1)` on the mirror (wave id from a static counter); with `CGameRules+0xab`
  a second wave on the sender's own field queue 2.
- `CRoundManager::SendBloonWave` @0x1001567ae: `SWaveInfo {type, +4 = arg5, +5 = arg4, Quantity, Interval,
  duration = f32((float)Quantity * Interval), sent = 1}`; copies every spawn modifier with flag 4 that passes its
  targeting filter as `(IntervalMult, RemainingTime, id)`; appends to `rm+0x48` (or `rm+0x60` for send-to-self); event 18
  when sendNet. No size test.
- Receiver `CGameScreen::HandleSentBloonWave` @0x1004dcf4e: `SendBloonWave(sendNet = 0)` on its own field at message
  handling; no queue test, no delay added to the network transit.
- `CalculateIncomeChange` @0x1004b4056: `f32(mul(rules+0xac) * base)` or with a Monkey Town `f32((1 ± MTIM) * base * mul)`,
  times the spawn-modifier income mults. `UpdateIncome` @0x10024edd0: `income += change`, then `< Min -> Min`, and
  `Max > 0 && income > Max -> Max` (doubles at rules+0x150 / +0x158). Sim `match.sends.buy_send` (sends.py:296-336),
  `match.economy.update_income` / `clamp_income`. Same.
- Payout `CPlayerGameController::FixedProcess` @0x1002232f0: every tick while `CGame+0xe15` and `+0xe16` are clear:
  `timer(+0x10, float) += dt`; `timer >= GiveCashTimer (rules+0xfc)` -> `timer -= GiveCashTimer`,
  `AddMoney(CalculateIncome(), 4)`, `CCashBonusGiven`. Not gated on rounds (the match clock from tick 0). Sim
  `match.economy.process_income` (economy.py:175-192). Same.
- Start: `CGameProfile::StartGame` @0x10024e100: `cash = (double)f32(Money * MoneyModifier)` (SGameSetup +4 / +8),
  round counter profile+0x148 = SGameSetup+0xc; income from `CGame::LoadGameProfile` (ES §2.3). Same as the sim's
  `RulesInfo.initial_cash` / `initial_income`.

## 3. Powers

- Trackers (`CGameProfile::StartGame`, 0x10024e4c3-0x10024e556): `PowerUseTracker(type, ?, MinCooldown +0x16c,
  MaxCooldown +0x15c, elapsed = MaxCooldown * 0.5 when HasInitialCooldown (+0x17c) else MaxCooldown, 0, Count +0x14c)`.
  Same as ES §9.1 and the sim.
- Tower Boost `CApplyTowerModifierTask::FireAt` @0x100399e68: with Stackable (+0x3ec) clear it terminates the other
  live tasks of its type with the same `CWeaponTask` +0xe0 value (PriorityLevel itself is +0x390, read by
  `ReadJSON` @0x1003984c2); Stackable is 1 here, so boosts stack. Towers from
  `GetTowersInRange`; each tower other than the user tower and each of its `+0x128` aircraft get the modifier; the loop
  stops after the first tower when `+0x244` is 0. Subscribes to tower-spawned / moved / upgraded events only with
  +0x249 / +0x24a / +0x259.
- `CApplyTowerModifierTask::Process` @0x10039a3c4: `elapsed(+0x22c) += dt`, removed at `elapsed >= Duration(+0x228)`
  when Duration > 0; also removed when a round limit (+0x234 > 0) is reached (`round >= limit`) or the user tower's
  +0x244 changes (+0x25a). Sim `engine.tasks.powers_tower`: 12 s window, stacking (ES §9.2, trace-verified). Same.
- Bloon Boost `CApplyBloonSpawnModifierTask::Apply` @0x10018ebd8: builds `SBloonSpawnModifier` from the task's fields,
  id = `modifier_id + 1` (the global then advances by 2), `CBloonManager::AddBloonSpawnModifier` and
  `CRoundManager::ApplyModifierToWaves`. Same as ES §9.3 (the id is not gameplay).
- Red Hot Spikes, power tower: `CPowerFactory::CreatePowerTowerInstance` @0x10012b470: a new `CBaseTower` (+0x330 = 1
  from its constructor); seed 0 -> one MINSTD step (48271); the seed is then normalised (`seed mod (2^31 − 1)`, 0 -> 1)
  into +0x330; position, type, target mode and +0x33c set. `FirePowerTasks` @0x10012b5aa calls it with the seed
  argument. Same as ES §9.4 and the sim (spread seed 48271). Placement (`CMap::CanPlaceTower`) not re-read.
- `CApplyTowerModifierTask` +0x244 is `NumPersists` (`ReadJSON` @0x1003984c2 line "NumPersists", constructor
  @0x100397ec6 default −1; Tower Boost −1): `FireAt` stops after the first modified tower only when it is 0. Other
  fields read there: +0x24c Range (+0x258 = 0) or Area (+0x250, +0x258 = 1), +0x390 PriorityLevel, +0x259
  TerminateOnUserUpgrade, +0x25a TerminateOnUserTargetChange (the user tower's +0x244 target mode), +0x228 Duration
  (the `Process` timer limit), +0x234 RoundDuration (`ATMT_EOR`, default −1); from their use in `FireAt` (offsets not matched to ReadJSON lines):
  +0x248 ApplyToUserTower, +0x249 ModifyNewlySpawnedTowers, +0x24a
  ModifyMovingTowers, +0x3eb ReplacesPriorityLevel, +0x3ec Stackable (default 1).
- profile+0x220 (the byte that gates `CRoundManager::Process` and the round-end check): 0 in the `CGameProfile`
  constructor @0x100247392 and at the start of `CGameProfile::Load` @0x1002481a8 (the saved-game load, "Game.save");
  no write of another value was found in those two. Its setter is not identified. The sim has no such flag (it
  holds 0 in a match as far as read).
- Bloon Boost at spawn, `CBloonManager::Add` @0x100109612, per spawn modifier (+0x30 Affects): flag 4 for a sent
  bloon or flag 2 for a natural one, and the modifier's filter (+0x38) passes; NumPersists (+0x0) −1 or > 0 (then
  decremented); RankIncrease (+0x128 > 0, not when status 0x20000000 is present); HealthMultiplier (+0x118 ≠ 1: max and
  current health × it); SpeedMultiplier (+0x108 ≠ 1): `CModifySpeedStatusEffect(0x100000, mult, RemainingTime +0x20,
  layers = AffectsChildren(+0x34) ? −1 : 1)`, user tower = the manager's +0x3140; ParticleEffect (+0x148) /
  CompoundEffect / BonusHealthEffect visuals. After the loop: the bloon is added and a sent MOAB-class bloon below
  `CGameRules+0x3c` has its health halved, else `GetBloonInitialHealthModifier`. Sim
  `engine.tasks.powers_bloon.apply_at_spawn`: same order and values.
- `CRoundManager::ApplyModifierToWaves` @0x100156df2: walks only the first sent queue `rm+0x48` (+0x48..+0x50), and
  copies `(IntervalMult +0xd8, RemainingTime +0x20, id +0x190)` into a wave when (wave sent and flag 4) or (wave not sent
  and flag 2) and the filter passes. The send-to-self queue `rm+0x60` is not touched. Sim
  `engine.spawning.apply_modifier_to_waves` (send_queue only, flag 4): same.

## 4. Banana Farm

- `CWeapon::HandleEvent(CRoundStartedEvent)` @0x10036c9b4, per weapon: interest `balance = (int)f32((float)balance *
  InterestMultiplier)`, capped at MaxMoney (unsigned); `FiresOnRoundEnd` + enabled + IDLE weapons count the round
  and fire + EnterCooldown at `NumberOfRoundsBetweenShots`; `+0xc8` (target) = 0; `+0x144` (collectable counter) = 0;
  ReloadOnRoundStart (+0x19c): RemainingAmmo = TotalAmmo; with AllowFiringOnlyOnRoundStart (+0xf9): shots (+0x140) =
  0, then with SpreadCooldownOverRound (+0xfa): TotalAmmo = −MaxShots, `CooldownTime(+0x194) = rm+0x3c / MaxShots`,
  **EnterCooldown**; without +0xfa: RemainingAmmo = TotalAmmo and **no EnterCooldown**.
- `CWeapon::HandleEvent(CTowerSpawnedEvent)` @0x10036cbd4: with +0xf9, round active and the event's tower = the user
  tower: shots = 0, the spread block when +0xfa, then **EnterCooldown either way**.
- `CCollectableTask::FireAt` @0x1003b6218: `lo/hi = MoneyRange(+0x1f8) + (float)round(profile+0x148) *
  MoneyRangeIncreasePerRound(+0x210)`; draw 1 (tower MINSTD at tower+0x330, `(float)state * 4.6566129e-10`) ->
  `money = (int)f32(CollectableIncomeMul(rules+0xdc) * lerp)`; draw 2 -> `lives = (int)lerp(LivesRange +0x248)`. Both
  draws always. Sim `engine.collectables._values_at_fire` (collectables.py:129-161). Same.
- `CCollectableTask::Collect` @0x1003b6650: `CGiveMoneyEvent((int)GetMoney())` when the modified value is non-zero;
  lives `(int)f32(f32(+0x260 * lives) * health gain(profile+0xcc))` via `CGiveLivesEvent`. Sim `_collect` /
  `collected_lives`. Same.

### Difference found and fixed
The sim's `engine.weapons.reset_for_round` (and C++ `fs_weapons.cpp reset_for_round`), shared by the round-start and
the spawn resets, entered the cooldown for every AllowFiringOnlyOnRoundStart weapon. The round-start handler enters it
only with SpreadCooldownOverRound. The one non-spread weapon in the data is the Cobra's Wired Funds
(`CobraMonkeyWiredFunds.weapon`: CooldownTime 0, SpreadCooldownOverRound false, TotalAmmo 1). Both engines now take
`round_start` and skip EnterCooldown there for a non-spread weapon.
