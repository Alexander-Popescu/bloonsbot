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
