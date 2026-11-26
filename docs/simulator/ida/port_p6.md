# Port P6: economy and sabotage power tasks, sends, the RNG, aircraft (continues `port_p5.md`)

Decompiles: `tools/ida_run.py --db portP8 decomp <addr>` (files in `game_data/ida/out_portP8/`). "Equal" = the sim
produces the same game state for every value the 6.24 data holds.

## Eco Boost (`EconomyPower_EcoBoost`)

- Data: `PowerDefinitions/EconomyPower_EcoBoost.power`: Category Economy, TargetingSide Self, PlacementMode
  InstantUse, Count 3, MaxCooldown 30, MinCooldown 15, no HasInitialCooldown (SPowerInfo default 1, `port_p4.md`).
  Weapon `EconomyPower/EconomyPower_EcoBoost.weapon`: a cosmetic full-screen Effect (Duration 20, drawing only) and one
  `IncomeChange` task with `MoneyPerRound: 4` (MoneyRange absent = (0, 0), MoneyMultiplier absent = 1.0).
- What it adds: CIncomeChangeTask::FireAt @0x10062e31e runs once per use (the task terminates at the end of FireAt,
  vtable +0x1b0): `d = f32(lerp(MoneyRange, u) * MoneyMultiplier)` = 0; `MoneyPerRound > 0`: `d = f32(d + f32(4 *
  roundf))`, `roundf = (float)round` of the caster's round manager (CRoundManager +0x28), 1.0 when round <= 0;
  `d = f32(BonusIncomeMul (CGameRules +0xec, 1.0 in Default.mode) * d)`; `CGameProfile::UpdateIncome((double)d)`
  @0x10024edd0: the base income += d, clamped to [MinIncome, MaxIncome] (`rounds.md` 2). It is not cash: the income is
  paid every GiveCashTimer by `CPlayerGameController::FixedProcess` for the rest of the match. One use in round r =
  +4r income, permanently (no duration, no task left alive). A `d > 300000` only sends a hack-detected event.
  The u draw is one MINSTD step of the user tower's RNG (task +0xe8 -> +0x330); MoneyRange (0, 0) makes it irrelevant.
- Uses and cooldown: three uses (PowerUseTracker, Count 3); the tracker starts at elapsed 15 (MaxCooldown x 0.5,
  HasInitialCooldown), is ready at `elapsed >= max(30 - reducers, 15)` = 30 (no reducer for the Economy category in
  6.24), and each use sets elapsed 0: first use 15 s after the match start (901 ticks), then every 30 s;
  `PowerGlobalCooldown` locks every power after a use (`match/powers.py` module doc).
- Sim: `engine/tasks/special.py income_change` -> `engine/tasks/powers_economy.py eco_income_change` (the same
  steps), `cpp/full/fs_powers.cpp eco_run_task` TT_PW_INCOME (the same steps; `fast/static.py _node_powers`
  compiles the node). Equal. Improved / Super / Dual Eco Boost differ only in MoneyPerRound (5 / 6 / 3).
- Copy Eco (`EconomyPower_CopyEco.weapon`: IncomeChange CopyOpponentsEco, CopyCap 550, MoneyMultiplier 1.0,
  NeverReduce) runs the same FireAt (d = 0, UpdateIncome(0)), then (+0x210): `b = GetBaseIncome` of the opponent's
  profile held by the caster's game screen (`screen + 0x1050 + 8 * (1 - profile+0x9c)`), `new = CopyCap` when `f32
  MoneyMultiplier * b > CopyCap` else `b * MoneyMultiplier`; `NeverReduce` (+0x211) and own base income `> new` keeps
  the own income, else `SetIncome(new)` @0x10024ed42 (no clamp). Sim `eco_income_change` step 5 and TT_PW_INCOME's
  copy branch: equal (the opponent's income as the caster's mirror holds it: `_mirror_income`, the net-tick value).

## Sabotage and economy power tasks

- CAddCashMultTask (Eco Choke, Eco Nerf): ctor @0x100152516 (DurationRound +0x1d8 = 0, DurationTime +0x1e8 = 0, end
  round +0x1f8 = 0, elapsed +0x208 = 0, Multiplier +0x218 = 1.0, source mask +0x228 = 0, profile game +0x240 = 0),
  forwarder @0x100152628, Clone @0x100152e28 (field copy). FireAt @0x100152bfa: the profile of `screen + 0x1050 + 8 *
  profile+0x9c` (the task's own game: on the victim's client the victim) gets `AddMoneyMult(mask, Multiplier)`.
  Process @0x100152cd0: `elapsed += dt`; DurationTime > 0 and `elapsed >= DurationTime` -> Terminate (vtable +0x1b0);
  then end round > 0 and round == end round -> Terminate. Terminate @0x100152d98: RestoreIncome @0x100152db4
  (`RemoveMoneyMult(mask, Multiplier)`), +0xf0 = 1. Eco Choke: mask = 0xffff without SellTower, Task, Tax, PerPop,
  PerLeak, so IncomeTick (the income payout), FarmCollectable (bananas, bank withdrawals) and PerRound (the round-end
  bonus) are multiplied by 0.0 for 5.5 s from the task's arrival on the victim's field; Eco Nerf: every source x0.5
  for 12 s. Sim `engine/tasks/powers_sabotage.py sabotage_profile_task` / `live_sabotage_profile_task` /
  `money_multiplier`, `cpp/full/fs_powers.cpp pw_process_live` / `pw_money_mult`: equal. Not reachable: a task with
  both DurationTime and DurationRound ending on the same Process calls Terminate twice (RemoveMoneyMult twice); no
  6.24 AddCashMult sets DurationRound.
- CGiveCashForLeaksTask (Salted Wounds): ctor @0x1001029b6 (DurationLeaks +0x1f8 = 0, DurationTime +0x208 = 1.0,
  DurationRound +0x218 = 0, MoneyPerLeak +0x228, MoneyPerRBE +0x238, MoneyCap +0x248, money given +0x258,
  IncomePerLeak +0x268, IncomePerRBE +0x278, IncomeCap +0x288, income given +0x298 all 0, reporter +0x2b8 = 0, batch
  leaks +0x2bc, batch RBE +0x2cc = 0, report timer +0x2dc = 1.0, elapsed +0x2e0 = 0, end round +0x2e4 = 0, total
  leaks +0x2f4 = 0), forwarder @0x100102c80, copy ctor @0x1001039fc (every field copied), Clone @0x10010374a.
  FireAt @0x100103078: payer game +0x2a8 = `screen+0x1050[1 - profile+0x9c]`, own +0x2b0 = `screen+0x1050[profile+
  0x9c]`; reporter = (`screen+0x308` == profile+0x9c): subscribes CBloonEscapedEvent of its own game, else network
  event 63. Process @0x1001031b4: `elapsed += dt`; the reporter: `timer -= dt`, `timer < 0` -> timer = 1.0, event 63
  (batch leaks, batch RBE), batch = 0, TryTerminate. TryTerminate @0x1001032c8: DurationLeaks > 0 and total >=
  DurationLeaks; DurationTime > 0 and elapsed >= DurationTime; end round > 0 and round == end round (each -> Terminate).
  HandleEvent(CBloonEscapedEvent) @0x100103626: total += 1, batch += 1, batch RBE += GetTrueRBE. HandleEvent(event 63)
  @0x1001033ae: `money = (0.0 + f32(MoneyPerLeak * (float)leaks)) + f32(MoneyPerRBE * (float)rbe)`, MoneyCap > 0 and
  `given + money > cap` -> `money = f32(cap - given)`; income the same with the Income keys; `AddMoney(money, PerLeak)`
  to the payer game's profile; its base income `+= inc` (no clamp); given += f32(...); TryTerminate. Salted Wounds:
  +10 income per leaked RBE of the victim, at most +100, for 25 s. Sim `engine/tasks/powers_economy.py
  give_cash_for_leaks` / `live_cash_for_leaks` / `on_bloon_escaped` / `_on_leak_message`, `fs_powers.cpp` TT_PW_CFL:
  equal (the sim skips the AddMoney of 0, which changes nothing).
- CIncomeTax (`Tax.power`, Category Card: Battle Cards only, no arena loadout holds it): ctor @0x10068a5c2 (queued
  count +0x1e8 = 0, amount +0x1f0 = 0.0, +0x210 = 0, games +0x218 / +0x220 = 0), forwarder @0x10068a666, Clone
  @0x10068aa7a, FireAt @0x10068a670 (other game +0x218 = `screen+0x1050[profile+0x9c == 0]`, own +0x220; queued count
  = the number of IncomeTax tasks in the own game's task manager - 1; subscribes CCashBonusGiven of the own game when
  it is the local one, else of the other), HandleEvent(CCashBonusGiven) @0x10068a888 (count > 0 -> count - 1; else
  `amount = GetBaseIncome(own)`, `AddMoney(other, amount, Tax)`, `RemoveMoney(own, amount)`, CTaxEffectEvent x2,
  Terminate): the taxed player pays one income payout's base income to the opponent at its next payout. The sim has
  no IncomeTax task (`engine/tasks` registers none; an unknown type is reported unimplemented). Not reachable in an
  arena match, not ported.
- CMoneyChangeTask (Cash Injection: MoneyPerRound 50, MaxMoney 1000): ctor @0x1005970f8 (MoneyRange +0x1d8 = (0, 0),
  MoneyMultiplier +0x1f0 = 1.0, MaxMoney +0x200 = -1.0, MoneyPerRound +0x210 = 0, MoneyEcoMult +0x220 = 0), forwarder
  @0x1005971c8, Clone @0x100597810 (field copy). FireAt @0x1005974fc: one user-tower MINSTD draw, `v = f32(lerp *
  MoneyMultiplier)`; MoneyPerRound != 0: `v = f32(v + f32(MoneyPerRound * roundf))`; MoneyEcoMult != 0: `v =
  (float)(base income * MoneyEcoMult + v)`; MaxMoney > 0 and `MaxMoney <= v` -> `v = MaxMoney`; `AddMoney(v, Task)`
  on the own profile; Terminate. Cash Injection = `min(50 x round, 1000)` cash once per use. Sim
  `engine/tasks/powers_economy.py money_change`, `fs_powers.cpp` TT_PW_MONEY: equal.
- CIncomeOverTimeTask (Eco Amplifier: NumPersists 1, IncomeMultiplier 2): ctor @0x10036f186 (NumPersists +0x1e8,
  DurationRound +0x1f8, DurationTime +0x208, end round +0x218, elapsed +0x228 = 0, IncomeMultiplier +0x238 = 1.0,
  game +0x250 = 0), forwarder @0x10036f2e2, copy ctor @0x10036f9a0 (every field), Clone @0x10036f876. FireAt
  @0x10036f534: own game `screen+0x1050[profile+0x9c]`; `SetIncomeMultiplier(IncomeMultiplier * GetIncomeMultiplier())`;
  subscribes CCashBonusGiven of that game. Process @0x10036f662: `elapsed += dt`; DurationTime > 0 and elapsed >=
  it -> Terminate; end round > 0 and round == end round -> Terminate. HandleEvent(CCashBonusGiven) @0x10036f72a:
  NumPersists > 0 -> `-= 1`, at 0 -> Terminate. Terminate @0x10036f7b6 -> RestoreIncome @0x10036f7d2
  (`SetIncomeMultiplier(GetIncomeMultiplier() / IncomeMultiplier)`), +0xf0 = 1. Eco Amplifier: the next income
  payout is doubled, then the multiplier is restored. Sim `powers_economy.income_over_time` / `live_income_over_time`
  / `on_cash_bonus_given`, `fs_powers.cpp` TT_PW_IOT: equal. Not reachable: Terminate has no alive test, so a Process
  meeting both the time and the round end divides the multiplier twice (the sim's `_end_income_over_time` returns
  on a dead task); no 6.24 IncomeOverTime sets DurationTime or DurationRound.

## Sends: SBloonSetInfo and CBloonSetFactory

- CBloonSetFactory ctor @0x1000c1d46 (folder `Assets/JSON/BloonSetDefinitions/`; flag category 0 = `<UnknownBloonSet>`
  then the 25 sets RedGroup1 .. ZOMGGroup1 in the order of `CacheList.json`), forwarder @0x1000c2284, CBaseFactory
  ctor @0x1000c212e (reader, JSON wrapper, shared factory data), GetBloonSetInfo @0x10058aa86 (`FlagToString(type) +
  ".bloonset"`, then the factory's GetInfo), Instantiate @0x1000c26c2 (returns 0). SBloonSetInfo ctor @0x1000c2bde
  (seven crypt fields, all 0). Create @0x1000c228e reads exactly: Type (flag), BloonType (bloon flag), Quantity (u32),
  Interval, Cost, IncomeChange (float32), UnlockRound (u32), all required. A set has no cooldown field: the only
  limits on a send are the unlock round, the camo / regrow rounds, the queue size and the cash (`rounds.md` 2).
- Sim `data/sends.py load_sends` reads the same seven keys from the same files in the CacheList order; the float
  keys are rounded to float32 where they are used (`match/sends.py quote`: `f32(d.cost)`, `f32(d.income_change)`;
  `engine/spawning.py` / `fs_round.cpp sent_wave_runtime`: `f32(sd.interval)`; `fs_match.cpp do_send` the same as
  `quote`). Equal; the price, eco and unlock formulas were confirmed earlier (`match/sends.py` module doc,
  `rounds.md` 2).

## CRandomNumberGenerator

- ctor @0x10073f828 (boost `mt11213b`: Mersenne twister 32 / 351 / 175 / 19, a = 0xccab8ee7, tempering 11 / 7
  0x31b6ab00 / 15 0xffe50000 / 17, init 1812433253; state from the seed, index 351, call counter +0xb24),
  forwarder @0x10073f8c4, GetRandomUint @0x10073f8de (counter + 1, twist at index 351, tempered word),
  GetRandomFloat @0x10073f946 (`(float)(int)word * 2^-32`). Callers (`xrefs`): only `CShake` (screen shake, created by
  `CTournamentScreen_LiveArea::Init`) and `CPerlin` (its noise, used by CShake); GetRandomFloat has no caller. Not
  gameplay: no game-state draw uses it.
- The gameplay draws read in this pass are the inline MINSTD step `x = 48271 x mod (2^31 - 1)` on the user tower's
  state (+0x330; CIncomeChangeTask::FireAt 0x10062e376, CMoneyChangeTask::FireAt), `u = (float)(int)x *
  4.6566129e-10`: `rng.minstd_next` and `collectables.draw_unit`. Equal.

## CAircraft (the rows left after `aircraft.md` and `port_p5.md`)

- GetPathLength @0x10029ed5c (0 without a path, else CPath::GetPathLength), SwitchToPath @0x10029f014 (+0x360 = idx,
  the flight path (created by CAircraftManager::CreateFlightPaths on first use) set up on node idx, +0x364 = on, join
  point / tangent +0x478..+0x484 = 0; the distance +0x368 kept): `engine/aircraft.py switch_to_path`. UseCustomPath
  @0x10029ed78 (old path and graph freed, a one-node graph of the given node, path set up on it; only caller
  CLaunchAircraftTask::InitialiseAircraft 0x1003e4c97): `launch`'s `custom_path`. FindNearestTargetPoint @0x10029fd38
  (`local = (GetXY - centre +0x374) / radius +0x430`, divps) and @0x10029fd96 (CPath::GetNearestPointOnPath(local,
  heading, 45), `out = centre + radius * point`): `_off_path`'s `nearest_by_heading` and `_wadd`. WrapAngle
  @0x10029fcd0 (add / subtract 6.2831855 while outside +-3.1415927): `_wrap_pm_pi`. LimitAngle @0x10029fd16 (`hi < x ? hi
  : max(lo, x)`): the min / max in `_off_path`. SetPursuitTargetToNull @0x10029fe4c (mode 32 and the target is the
  bloon -> +0x408 = 0): the dropped pursuit target of `_live_row`. AddMotionCurve @0x10029fdfa / ClearCurves
  @0x10029fe3a (the curve vector +0x440): `AirState.curves`. SetUserTower @0x10029dc1e (reference counts) and the
  ctor forwarder @0x10029da00. Equal.
- OnRemove @0x10029e1ce: ClearAircraft, the user tower's RemoveAircraft; in mode 16 (RedeployTower) with a carried
  tower it drops the tower at +0x38c and removes the carry mask modifier. RedeployTower is not modelled (`aircraft.md`).
- IncPopCount @0x10029ff6e (the aircraft's count and the user tower's, vtable +0x198) and GetPopCount @0x10029ff4c
  (the user tower's): the sim keeps pops only as `side.stats["pops_by_tower"]`. CBaseTower::IncPopCount @0x1002b1bc8
  (re-read): forwards to the tower at +0x320 (vtable +0x198), count +0x140 += n; once (+0x184 clear) and when the
  threshold +0x188 > 0 and the count reaches it, every weapon slot listed at +0x2c0 gets weapon +0xc8 = 0 and Fire
  (vtable +0x70), then +0x184 = 1. +0x188 is DestroyAfterPops and +0x2c0 SlotsToFireOnDestroyAfterPops
  (CTowerFactory::Create / Instantiate, `port_p3.md`), which no 6.24 file sets: the count changes no game state the
  data reaches, so the sim's statistic is equal.

## The open items of `port_p4.md`

- Power Count default: PowerUseTracker ctor @0x10024fc44 (type +0x0, category +0x20, cooldown +0x40, CDMin +0x50,
  CDMax +0x60, current uses +0x70 (i64), max uses +0x90 (i64)); RemainingUses @0x100246db0 = `max - current` (signed);
  CPowerButton::ButtonPressed @0x100464ee2 returns on the global lock (profile +0x240 > 0), a missing tracker, `!IsReady`
  or `RemainingUses <= 0`. A .power without Count (-1) is never usable; the sim's `parse_power` default 0 gives `uses >=
  max_uses` at once, also never usable. Equal.
- Limited towers: STowerInfo ctor @0x1000a69ce names +0x4c "TI_LA" (LimitedAmount; +0x38 "TI_BC"). CGame::LoadSetup
  @0x100215094: for each tower name of the setup's list (+0x70, copied from CGame+0xe40 +0x2d8), LimitedAmount > 0 ->
  (type, LimitedAmount) appended to the setup's limited list (+0x40); with CGameRules +0x300 non-zero, every such tower
  but the packet's +0x390 tower gets (type, rules +0x300) in the list +0x58, which also gets (packet +0x390, 4).
  CGameProfile::GetLimitedTowersRemaining @0x10024f0e6 (the map at +0x178; 0xffffffff when absent) and UseLimitedTower
  @0x10024f07e (count - 1 when > 0; callers buy_tower 0x10053d875 and network event 15). tower_placement::
  can_place_another_tower @0x10053d410: affordable (`cash >= f32(product of the UI tower multipliers * price)`, or the
  player profile's +0x80 with the flag) and (not limited or remaining != 0); then allowed when limited, in the
  inventory or priced, or always when CGameRules +0x3b8 == 1. Red Hot Spikes has LimitedAmount 3, equal to its Count
  3, so the use count already caps it the same; the bot's three towers have none. The other tower files were not
  searched for the key (open), nor which towers the setup list holds in an arena match. The `bloonsim/unknowns.py track_power_limited_amount_cap` comment
  claimed no reader of +0x4c; corrected.
- MoneyModifier / StartRound: LoadSetup writes SGameSetup +0x4 = screen packet +0x3a8 (float) and SGameSetup +0xc
  (StartRound) = packet +0x398 (int); +0x8 stays the setup file's; +0x0 = packet +0x11c in a tournament, else 1 when
  CGame+0xe30 +0x3b4 is set. CGameProfile::StartGame @0x10024e100 (re-read): cash +0xe0 = `(double)f32(setup+0x4 *
  setup+0x8)`, round +0x148 = setup+0xc, the inventory map +0x158 from setup+0x28, the limited map +0x170 from
  setup+0x40, the lottery list +0x1b8 from setup+0x58. So one factor of the start cash and the start round are the
  screen packet's, not the mode file's; the sim takes both from the rules (`RulesInfo.initial_cash`). Which key the
  packet's +0x3a8 / +0x398 carry and who writes them (the lobby) is not traced: open.
- GetIncomeChangeUseTime @0x10024f1f8: callers CIncomeBoostButton::Draw 0x100349a0b and IsReady 0x100349c7f
  (CIncomeBoostButton::Process, CIncomeBoostScreen::ButtonPressed 0x10057e79a): a separate income-boost screen; whether
  an arena match reaches it is not traced: open.
- The initial MOAB health order (CGameRules::GetBloonInitialHealthModifier, CBloonManager::Add): not read in this pass
  (the multiply is hidden in the decompile and needs `--asm`); equal in the 6.24 data (`port_p4.md`): open.
