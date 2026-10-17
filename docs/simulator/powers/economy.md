# Economy powers in the simulator

Category `Economy` (13 powers). Code: `bloonsim/engine/tasks/powers_economy.py` (handlers, live tasks, hooks).
Tests: `tests/powers/test_economy_powers.py` (Assault + ClassicRules, every expected value computed from the data).
Data: `PowerDefinitions/EconomyPower_*.power`, `WeaponDefinitions/EconomyPower/*.weapon`. Research summary:
`research/powers/economy.md`. Binary: macOS 6.24 `game_data/bin/BTDB-Steam`.

All 13 are `PlacementMode: InstantUse`, `TowerType: EconomyPower`; every weapon starts with a cosmetic full-screen
`Effect` (EcoBoostAbility.json, 20 s). Uses = `Count`, cooldown = `MaxCooldown` (no reducer), first charge at
`MaxCooldown × 0.5`, global lock `PowerGlobalCooldown`, all through the existing trackers (ES §9.1).
`TargetingSide: Self` (tasks run in the caster's game) except Salted Wounds (`Opponent`: the tasks run in the
victim's game on both clients).

## Per-power table

| Power | Count / CD | Task tree (after the Effect) | Effect as implemented | Status |
|---|---|---|---|---|
| Eco Boost | 3 / 30 | `IncomeChange{MoneyPerRound 4}` | income += f32(BonusIncomeMul × f32(4 × roundf)), roundf = round if > 0 else 1; UpdateIncome (clamped) | done |
| Improved Eco Boost | 3 / 30 | `IncomeChange{MoneyPerRound 5}` | same, 5 | done |
| Super Eco Boost | 3 / 30 | `IncomeChange{MoneyPerRound 6}` | same, 6 | done |
| Dual Eco Boost | 3 / 30 | `TowerModifier{CollectableMoney ×1.25, RoundDuration 3, BananaFarm}` + `IncomeChange{MoneyPerRound 3}` | farm buff as Better Soil (×1.25, 3 rounds) and income += 3 × round | done |
| Copy Eco | 2 / 30 | `IncomeChange{CopyOpponentsEco, CopyCap 550, MoneyMultiplier 1, NeverReduce}` | new = CopyCap if MM × b > CopyCap else b × MM, b = the opponent's income as the caster's mirror knows it (last net tick); kept when own > new; SetIncome (no clamp) | done (knob `copy_eco_opponent_income`) |
| Cash Injection | 5 / 15 | `MoneyChange{MoneyPerRound 50, MaxMoney 1000}` | cash += min(f32(50 × roundf), 1000), source Task | done |
| Eco Amplifier | 3 / 30 | `IncomeOverTime{NumPersists 1, IncomeMultiplier 2}` | income multiplier ×2 at once; the next 6 s payout is doubled; CCashBonusGiven after it ends the task and divides the multiplier back; base income unchanged | done |
| Salted Wounds | 3 / 30 | `GiveCashForLeaks{DurationTime 25, IncomePerRBE 10, IncomeCap 100}` | victim's copy counts its leaks (GetTrueRBE) and reports them every 1 s (net event 63); caster's copy adds f32(10 × RBE) to the caster's base income per report (no clamp), at most +100 per use; each copy ends on its own 25 s clock | done |
| Rubber to Gold | 3 / 30 | `GrantCashPerPop{Amount 3, Duration 15}` | +$3 per pop on the caster's field (every PopBloon, children included), source PerPop, cap $50000 (ctor default); window ends at the first Process with elapsed ≥ 15 | done |
| Budget Bloons | 2 / 30 | `ApplyBloonSpawnModifier{Duration 15, BloonCostMultiplier 0.5, IncomeNegativeMultiplier 0.5, PlayerSent}` | spawn modifier in the caster's **own** field for 15 s; send eco × IncomeNegativeMultiplier when the eco is negative (× IncomePositiveMultiplier otherwise); send price × BloonCostMultiplier is applied by pw-bloon's `send_cost_multiplier` | done (price term on merge) |
| Better Soil | 3 / 30 | `TowerModifier{CollectableMoney ×1.3, RoundDuration 3, PriorityLevel 7, Stackable false, ModifyNewlySpawnedTowers, BananaFarm}` | every farm of the caster (also farms bought later) collects trunc(value × 1.3) until round r+3 starts; a re-cast replaces the level-7 entry | done (knob `eco_round_duration_anchor`) |
| Fertile Soil | 3 / 30 | same, ×1.4, RoundDuration 2 | same, 2 rounds | done |
| Genetically Enhanced Crops | 1 / 30 | `WeaponBurstFire{MaxShotsMult 2, BananaFarm}` | every farm weapon slot fires trunc(2 × MaxShots) times at once (a farm 4 banana bunches, a Monkey Bank 90 deposits), shot counter restored | done |

## Evidence (binary)

- **IncomeChange** `CIncomeChangeTask::FireAt` @0x10062e31e, keys `ReadJSON` @0x10062dfd6 (MoneyRange +0x1d8,
  MoneyMultiplier +0x1f0 default 1, MoneyPerRound +0x200, CopyOpponentsEco +0x210, NeverReduce +0x211, CopyCap
  +0x218 double default 10000). Round = `CRoundManager+0x28`, `> 0 ? round : 1.0f` (0x10062e404-0x10062e43f);
  BonusIncomeMul at 0x10062e476; `UpdateIncome` 0x10062e532; copy branch 0x10062e537-0x10062e651 (opponent profile
  `screen+0x1050[1 - profile+0x9c]`, `SetIncome`).
- **MoneyChange** `CMoneyChangeTask::FireAt` @0x1005974fc, keys `ReadJSON` @0x1005971d2 (MaxMoney +0x200 default
  -1, MoneyPerRound +0x210, MoneyEcoMult +0x220); `AddMoney(v, 8)` 0x100597779.
- **eMoneySource** names (`ToString` @0x10024709c, strings at 0x100b4986b): 4 IncomeTick, 8 Task, 32 PerPop,
  64 PerLeak. `AddMoney` @0x10024e97e × `GetMoneyMult(source)` (sabotage).
- **IncomeOverTime** ctor @0x10036f186, `ReadJSON` @0x10036f2ec, `FireAt` @0x10036f534 (SetIncomeMultiplier,
  subscribe CCashBonusGiven), `HandleEvent` @0x10036f72a, `RestoreIncome` @0x10036f7d2, `Process` @0x10036f662.
  `CPlayerGameController::FixedProcess` @0x1002232f0 sends CCashBonusGiven right after `AddMoney(CalculateIncome(), 4)`
  (0x100223374).
- **GrantCashPerPop** ctor @0x10034722a (cap 50000.0f at 0x1003472b3), keys in `CWeaponFactory::ReadTask`
  0x1000b2152-0x1000b2209 (Amount +0x1e8, Duration +0x218), `Process` @0x1003473f2, `HandleEvent(CBloonPoppedEvent)`
  @0x1003475c8 (`AddMoney(a, 32)`).
- **GiveCashForLeaks** ctor @0x1001029b6, `ReadJSON` @0x100102c8a, `FireAt` @0x100103078 (reporter flag
  `screen+0x308 == profile+0x9c`), `Process` @0x1001031b4 (report every 1.0 s, event 63 `SOpponentBloonLeaks`),
  `TryTerminate` @0x1001032c8, `HandleEvent(63)` @0x1001033ae (caps, `AddMoney(m, 64)`, income `+=` at
  0x1001035be), `HandleEvent(CBloonEscapedEvent)` @0x100103626 (GetTrueRBE).
- **RoundDuration** `CApplyTowerModifierTask::ReadJSON` 0x1003986bd (key → +0x230), end round = round + N at
  0x10039896d-0x1003989b1 (+0x234), `Process` 0x10039a40e-0x10039a456 (`round >= end` → remove, terminate).
- **WeaponBurstFire** `ReadJSON` @0x1003b1cde, `FireAt` @0x1003b1f8a (`GetTowersInRange(pos, 10000)`, per slot
  `n = trunc(MaxShotsMult × MaxShots)`, `CWeapon::Fire` = vtable+0x70 @0x10036db8e, shots +0x140 saved/restored).
- **Send factors** `CBloonSpawningScreen::CalculateSetCost` @0x1004b43b0 (BloonCostMultiplier +0xa8,
  CamoCostMultiplier +0xb8, RegrowCostMultiplier +0xc8 of every SBloonSpawnModifier of the sender's own bloon
  manager), `CalculateIncomeChange` @0x1004b4056 (IncomeNegativeMultiplier +0xe8 when eco < 0, else
  IncomePositiveMultiplier +0xf8); `SendBloons` @0x1004b4bcc passes the sender's own system pointers.

## Open questions / knobs

- `eco_round_duration_anchor` ("cast"): the end round is computed when the task prototype is read (ReadJSON) and
  copied into every clone. The prototype is built on the first `GetInfo` of the weapon file in factory data shared
  by shallow clones (0x10003861d, 0x1000bc920). If that first load is the first cast, later casts reuse the first
  cast's round ("first_cast"); if it happens at match start, the soils would end at round N. Needs one lldb read of
  +0x234 after a mid-match cast.
- `copy_eco_opponent_income` ("synced"): INFERRED that the mirror profile's income is the net-tick value.
- Salted Wounds with latency: the caster's copy ends on its own 25 s clock, so with a one-way latency of 0.3 s or
  more the victim's last report arrives after it and is lost (emergent from the model; not observed in a trace).
- `PowerEnergyCost` (1.0 in ClassicRules) is still UNIMPLEMENTED in `match.powers` (not specific to eco powers).
- The C++ full engine does not port any of this: live eco tasks route to Python through `_task_reason`, the Salted
  Wounds message is not in `_NET_KINDS`, and spawn modifiers with send factors route through
  `check_supported` ("spawn modifier send price/eco factors").
