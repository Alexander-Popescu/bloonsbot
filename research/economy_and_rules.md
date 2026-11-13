# Economy & rules — BTD Battles (multiplatform 6.24), Assault, Boosts Only (ClassicRules facts are labelled "not our scope")

Paths relative to `game_data/Assets/JSON/`. Binary = `BTDB-Steam` (x86_64), read-only `nm`/`objdump`; function names and
addresses are cited so each claim can be re-checked. "Inferred" = reasoned from names/structure, not fully traced.

## 1. Which files form "Assault + ruleset" and how they merge (analysed for ClassicRules; not our scope. Our ruleset is Boosts Only: `BoostsOnly.mode` replaces `ClassicRules.mode` in step 4, with PowerEnergyCost 0, PowerGlobalCooldown 0 and forced powers)

**Load order** (binary `CLobbyScreen::EnterGame` @0x100554e82 builds the file list in this order; the same strings are used by
`CLobbyRuleFactory::InitialiseLobbyRules`, `CGameScreen::EnterGhostGame`, `start_local_game`):

1. `GameModeDefinitions/Default/Default.mode` — full baseline (Setup, Rules, LobbyRules)
2. `GameModeDefinitions/Difficulty/Medium.mode` — always added (string "Difficulty/Medium.mode" hard-coded)
3. `GameModeDefinitions/Modes/` + `ToString(eGameModes)` + `.mode` → `Modes/Assault.mode`
4. Ruleset lookup `CRuleSetDataList::GetInfo(name)` (falls back to default ruleset with log "Rule set %s could not be found, using default");
   for each entry of the ruleset's `"rules"` array → `Modes/%s.mode`. `RuleSets/ClassicRules.ruleset` has `"rules": ["ClassicRules"]`
   → `Modes/ClassicRules.mode`.
5. `Modes/Private.mode` only for private matches (not ranked Assault).

**Merge semantics:** `CGameRuleFactory::Create` @0x100086c58 starts from a *copy* of the previously built `SGameRulesInfo`
(`SGameRulesInfo(SGameRulesInfo const&)`) and reads every key with `JSON_PropertyReader::ReadIfExists<T>` → a later file overrides
only the keys it contains; everything else keeps the earlier value (last-writer-wins per key). Same pattern for Setup
(`CGameSetupFactory`) and LobbyRules (`CLobbyRuleFactory`). Round files form a hierarchy (`CRoundManager::AddRoundHierarchy`);
`CRoundManager::StartRound` @0x100157070 tries each round file until one yields the round (Medium.mode's `RoundFiles` points to itself
but its rounds key is `"_Rounds"` → no rounds → falls back to `Default/Default.rounds`). Whether RoundFiles lists are appended or
replaced is inferred (appended), consistent with the game having rounds.

`RuleSets/ClassicRules.ruleset` itself only contributes the rule list + UI text ("Spend energy to gain boosts!", "Map Skips",
"Random Rolls", "Powers", DisplayInfo "ENERGY USE"). Contrast `RuleSets/Default.ruleset` = `["FreePowerups"]` (FreePowerups.mode sets
PowerEnergyCost 0, MaxMapSkips 1, MaxLotteryRolls 2, free skips/rolls) — **not** part of ClassicRules.

**Keys present in JSON but NOT read by the 6.24 binary** (strings absent from the executable): `BloonSendQueueSize`,
`TowerBoostLimit`, `BloonBoostLimit`, `RedHotSpikesLimit`. So Assault.mode's TowerBoostLimit 3 / BloonBoostLimit 3 /
RedHotSpikesLimit 5 are dead config; per-power use limits come from each power's `Count` (section 9).

## 2. Effective merged values (Assault; power rows below are ClassicRules; not our scope, and Boosts Only sets PowerEnergyCost 0 and PowerGlobalCooldown 0)

| Key | Final value | Set by (last file containing it) | Notes |
|---|---|---|---|
| Setup.Money (starting cash) | **650** | Default.mode | MoneyModifier 1.0 (Default.mode) |
| Setup.Health (your lives) | **150** | Medium.mode (Default.mode also 150) | wiki Lives page: Battles default 150 ✓ |
| Rules.OpponentInitialHealth | 150 | Default.mode | |
| Setup.StartRound | 0 | Default.mode | |
| GiveCashAmount (starting income) | **250** | Assault.mode (same as Default) | stored as double "GR_GCNum" |
| GiveCashTimer (income tick) | **6.0 s** | Default.mode | |
| GiveCashAmountModifier | 1.0 | Default.mode | |
| MinGiveCashAmount (min income) | **0** | Assault.mode | |
| MaxGiveCashAmount (max income) | **−1 = no cap** | Default.mode | |
| CanEarnMoney | false | Default.mode | inferred: no cash per pop |
| BloonSpawnIncomeMul | 1.0 | Default.mode | multiplies send eco |
| CollectableIncomeMul | 1.0 | Default.mode | farm/collectable cash |
| MonkeyTownIncomeMultiplier | 0.2 | Default.mode | Monkey Town ±20% send eco |
| PriceModifier (towers) | 1.0 | Medium.mode | |
| SellPriceModifier | **0.8** | Default.mode | |
| RoundPriceModifier / RoundSellPriceModifier | 0.0 / 0.0 | Default.mode | RoundPriceIncrease.mode (0.1) used only by Nightmare.ruleset |
| SpeedModifier | 0.05 | Medium.mode | additive bloon speed term (bloons.md §2) |
| TargetRound | 43 | Medium.mode | last scripted round; freeplay after |
| InitialRoundDelay | 6 | Default.mode | inferred seconds before first round |
| BloonSpawnTimeMul / BloonSpawnGapMul | 0.666666 / 1.0 | Default.mode | effect on natural rounds not traced |
| DifficultyBloonSpeedRound / IncreasePerRound | 31 / 0.2 | Default.mode | bloons.md |
| DifficultyMOABHealthRound / IncreasePerRound | 31 / 0.4 | Default.mode | bloons.md §4 |
| DifficultyMOABFullStrengthRound | 30 | Default.mode | sent MOAB-class ×0.5 HP before this |
| BloonUnlockRoundOffset / Multiplier | 2 / 1.0 | Default.mode | bloon_sends.md |
| CamoUnlockRound / RegenUnlockRound | 12 / 8 | Default.mode | |
| CamoCostMod / RegenCostMod | 2.2 / 1.8 | Default.mode | |
| Send queue size | **5** (hard-coded default, see §1) | binary `SGameRulesInfo()` @0x10008a1ba | |
| CanSendBloons | true | Default.mode | |
| CanSellAnyTowers / CanUpgradeTowers | true / true | Default.mode | |
| PowerEnergyCost | **1** | Default.mode | not zeroed (FreePowerups not loaded) |
| PowerCooldownMultiplier | 0.5555555556 | Default.mode | |
| PowerGlobalCooldown | 4.0 s | Default.mode | |
| LoseLivesGracePeriod/Timer/Amount | −1 (disabled) | Default.mode | |
| DisableRegenBloons | false | Default.mode | |
| LobbyRules.CanSkipMap | true | ClassicRules.mode | |
| MaxMapSkips / CostToSkipMap / MapSkipTimeLimit | 2 / 2 / 10 | Default.mode | |
| CanChooseMap | false | ClassicRules.mode | |
| CanRandomiseTowers / CanRollLottery | true / true | ClassicRules.mode | |
| CostToRollLottery / CostToRerollLottery / MaxLotteryRolls | 1 / 3 / −1 (unlimited) | Default.mode | |
| ShouldForceSameLastTower | false | ClassicRules.mode | |
| SelectableTowerCount | 3 | Default.mode | |
| RandomTowerSlotInfo | 3 slots, MinCost/MaxCost −1 (no limits) | Default.mode | |
| Countdown (lobby) | 30 | Default.mode | |
| MaximumPowers | **3** | Default.mode | |
| BannedPowers | TowerPower_MegaBoost, BloonPower_MegaBoost | Default.mode | |
| CanSpy / CostToSpy | false / 2 | Default.mode | |
| CostToQuit | 2 | Default.mode | |

## 3. Income ("eco") mechanics

- **Payout:** `CPlayerGameController::FixedProcess` @0x1002232f0 adds frame time to a timer; when timer ≥ GiveCashTimer
  (rules+0xfc, constructed from SGameRulesInfo+0x198 = GiveCashTimer in `CGameRules::CGameRules` @0x10029c3cc) it subtracts 6.0
  (remainder carries over) and calls `CGameProfile::AddMoney(CalculateIncome(), source 4)`.
  `CGameProfile::CalculateIncome` @0x10024ed96 = income (double, profile+0x118) × float multiplier (profile+0x138, ctor 1.0;
  **not** GiveCashAmountModifier, which multiplies the starting income instead: ES §2.3, CONFIRMED by the Battles TV
  Bananza trace, income 500 × 1.0). → **cash += income every 6 s**, starting income 250 → $41.67/s base.
- **Changes:** `CGameProfile::UpdateIncome(delta)` @0x10024edd0: income += delta, then clamp to ≥ MinGiveCashAmount (0) and, only if
  MaxGiveCashAmount > 0, ≤ max (−1 → no cap). Callers: `CBloonSpawningScreen::SendBloons` (sends, applied instantly at send time),
  `CIncomeChangeTask::FireAt` (powers/towers), `CIncomeBoostScreen::ButtonPressed` (eco powers).
- **No decay:** those three are the only callers of UpdateIncome; no time-based eco decay exists.
- Send eco = IncomeChange × BloonSpawnIncomeMul(1.0) × Monkey Town (×1.2 if positive / ×0.8 if negative) × power factors
  (`CBloonSpawningScreen::CalculateIncomeChange` @0x1004b4056). Negative-eco sends at income 0 just stay at 0.
- Cash per pop: none in Assault (CanEarnMoney false; inferred). Leaks: no cash to the sender found (`CGiveCashForLeaksTask` exists
  but is a weapon task used by specific towers/cards — not traced).

## 4. Lives

Start 150 each. Leaking bloon removes its file RBE in lives (`CGame::HandleEvent(CBloonEscapedEvent*)` @0x1002177d4 →
`ApplyPlayerDamage(RBE)` @0x100216e76 → `CGameProfile::AddHealth(−RBE)`); at ≤ 0 lives a `CLostGameEvent` fires. Values per bloon in
bloons.md. Wiki (multiplatform): Attrition (COBRA) steals 2 lives / 15 s in Assault (`TowerDefinitions/CobraMonkey.tower` text agrees).

## 5. Selling & tower prices

`CGameRules::CalculateTowerSellPrice` @0x10029d020: `price = value × SellPriceModifier(0.8)`; then a round term
`× RoundSellPriceModifier` (0 here) linear or compounded (CompoundRoundSellPrice false); truncated to int. → **sell = trunc(0.8 ×
value)** with no time decay. What "value" includes (sum of upgrades, village discounts) — not traced (UNKNOWN; likely total spent).
**A sale of a farm holding a bank (Monkey Bank tiers) pays the sell value plus the bank's current balance** (measured on
the pro replays 2026-11-12, `docs/simulator/engine_semantics.md` §6.4 "A bank's sale pays its balance": isolated sales in
DUDLYPA, DUEMLLS, DUEKVDD, DUEKGRH match to the dollar); a withdrawal before the sale is not needed.
Tower buy price: PriceModifier 1.0, RoundPriceModifier 0 → base price (powers/villages aside).

## 6. Rounds and timing

- Scripted rounds: `Default/Default.rounds` indices 0–43 (hints "Round 0", "Round 1", "Round 3", … "Round 85" = BTD5 numbering 2n−1).
  After round index 43 (TargetRound) rounds are generated by `CRoundFactory::ConstructFreeplayRound` and natural bloons get
  `CFreeplayStatusEffect`.
- **Round progression:** a round ends when its natural waves have *finished spawning* (`CRound::HasFinishedSpawning`, checked in
  `CGame::ProcessGame` @0x10021414a → `CRoundEndedEvent`) — not when bloons are cleared. `CGameScreen::HandleEvent(CRoundEndedEvent*)`
  @0x1004d7914 queues the next round with a **4.5 s** timer (constant at 0x100b21230; a second branch uses **2.0 s** — condition
  not identified, possibly early start); `CGameScreen::UpdateRoundStartTimer` → `StartRound` → `CRoundManager::StartNextRound`
  (counter+1). So round period ≈ natural spawn length + 4.5 s, independent of sends.
- First round: InitialRoundDelay 6 (inferred seconds).
- Natural spawn length per round (raw file `max(StartTime+Duration)`; whether BloonSpawnTimeMul 0.666666 scales it is UNVERIFIED):

| Idx | Hint | Base RBE | End s (raw) | ×0.666666 | | Idx | Hint | Base RBE | End s (raw) | ×0.666666 |
|---|---|---|---|---|---|---|---|---|---|---|
| 0 | Round 0 | 0 | 0 | 0 | | 22 | Round 43 | 1198 | 9.26 | 6.17 |
| 1 | Round 1 | 20 | 17.51 | 11.68 | | 23 | Round 45 | 2359 | 79.0 | 52.67 |
| 2 | Round 3 | 30 | 13.70 | 9.14 | | 24 | Round 47 | 1598 | 24.65 | 16.43 |
| 3 | Round 5 | 55 | 16.56 | 11.04 | | 25 | Round 49 | 4771 | 55.34 | 36.90 |
| 4 | Round 7 | 85 | 26.81 | 17.88 | | 26 | Round 51 | 2926 | 21.13 | 14.09 |
| 5 | Round 9 | 90 | 18.96 | 12.64 | | 27 | Round 53 | 2248 | 45.11 | 30.07 |
| 6 | Round 11 | 74 | 18.20 | 12.13 | | 28 | Round 55 | 4776 | 28.78 | 19.19 |
| 7 | Round 13 | 185 | 30.83 | 20.56 | | 29 | Round 57 | 4344 | 26.23 | 17.48 |
| 8 | Round 15 | 91 | 25.85 | 17.23 | | 30 | Round 59 | 5844 | 27.98 | 18.65 |
| 9 | Round 17 | 88 | 13.0 | 8.67 | | 31 | Round 61 | 6530 | 20.0 | 13.33 |
| 10 | Round 19 | 101 | 15.78 | 10.52 | | 32 | Round 63 | 14413 | 42.25 | 28.17 |
| 11 | Round 21 | 130 | 13.0 | 8.67 | | 33 | Round 65 | 18966 | 62.0 | 41.33 |
| 12 | Round 24 | 63 | 9.0 | 6.0 | | 34 | Round 67 | 7720 | 26.43 | 17.62 |
| 13 | Round 25 | 124 | 17.13 | 11.42 | | 35 | Round 69 | 8660 | 59.07 | 39.38 |
| 14 | Round 27 | 545 | 31.02 | 20.68 | | 36 | Round 71 | 9280 | 16.55 | 11.03 |
| 15 | Round 29 | 160 | 15.61 | 10.41 | | 37 | Round 73 | 11872 | 26.95 | 17.97 |
| 16 | Round 31 | 460 | 15.0 | 10.0 | | 38 | Round 75 | 12600 | 22.49 | 14.99 |
| 17 | Round 33 | 80 | 25.5 | 17.0 | | 39 | Round 77 | 24444 | 58.92 | 39.28 |
| 18 | Round 35 | 685 | 26.21 | 17.47 | | 40 | Round 79 | 45648 | 60.0 | 40.0 |
| 19 | Round 37 | 1092 | 43.51 | 29.01 | | 41 | Round 81 | 28476 | 20.0 | 13.33 |
| 20 | Round 39 | 1986 | 43.97 | 29.31 | | 42 | Round 83 | 34080 | 60.2 | 40.13 |
| 21 | Round 41 | 2040 | 46.21 | 30.81 | | 43 | Round 85 | 16656 | 0 | 0 |

(Base RBE ignores MOAB round scaling.)

- **Round numbering:** all formulas (send unlock, MOAB scaling, speed) use the counter `CRoundManager`+0x28 = index into
  Default.rounds. Whether the HUD's "Round %d" shows this index directly is NOT verified (open question).

## 7. Send queue
Max 5 queued sends; processed one at a time FIFO (details in bloon_sends.md).

## 8. Battle energy under ClassicRules (ClassicRules; not our scope: Boosts Only has no energy cost) (meta-currency, not in-match cash)
Binary callers of `CPlayerProfileV1::SpendEnergy`: `CPowerButton::UsePower` @0x10046594a (every in-match power activation; analytics
field "energy_cost"), `CLobbyModule_Loadout::SkipMapRequested` (map skip), `CLobbyModule_TowerSelect::HandleButton` (random
rolls), `CLobbyScreen::ChargeEntry` (match entry), `tower_placement::buy_tower` (purpose unknown). Hence (inferred units = energy):
power use = PowerEnergyCost **1 energy each**, map skip **2**, random roll **1**, reroll **3**. Entry charge amount, recharge rate
(`CalcEnergyRechargeRate`) and the buy_tower charge: UNKNOWN. Running out raises `COutOfEnergyEvent`.

## 9. Powers: usage limits
- Loadout: up to **3** powers (MaximumPowers); MegaBoost powers banned.
- Per-power tracker (`CGameProfile::StartGame` → `PowerUseTracker(…, CDMin, CDMax, initialElapsed, uses=0, maxUses=Count)`
  @0x10024fc44): max uses per match = `Count`; ready when elapsed ≥ `max(MinCooldown, MaxCooldown − Σ tower cooldown reducers)`
  (`GetCooldownDuration` @0x100246b8c; reducers via `AddCooldownReducer(CBaseTower*, float)`, e.g. village Energy Beacon — inferred).
  Initial elapsed = MaxCooldown × 0.5 when the power-info flag at +0x17c is set, else MaxCooldown (inferred = `HasInitialCooldown`;
  only TrackPower_Shield sets it false) → powers are first usable after ≈ half their cooldown; Shield immediately.
  Field mapping power+0x15c = MaxCooldown, +0x16c = MinCooldown inferred from file order.
- PowerGlobalCooldown 4.0 s (inferred: lockout between any two power uses) and PowerCooldownMultiplier 0.5556 — where the
  multiplier is applied (pre-scaling Min/Max?) is UNKNOWN.
- Per-power Count/Min/Max (from `PowerDefinitions/*.power`; effects in research/powers.md):

| Power | Count | Min s | Max s | | Power | Count | Min s | Max s |
|---|---|---|---|---|---|---|---|---|
| BloonPower_Boost | 3 | 10 | 30 | | SabotagePower_Slow | 3 | 15 | 30 |
| BloonPower_ImprovedBoost | 3 | 10 | 30 | | SabotagePower_LongSlow | 3 | 15 | 30 |
| BloonPower_LongBoost | 3 | 10 | 30 | | SabotagePower_ExtraSlow | 3 | 15 | 30 |
| BloonPower_SuperBoost | 3 | 10 | 30 | | SabotagePower_TowerBlindness | 3 | 15 | 30 |
| BloonPower_QuickShot | 3 | 20 | 30 | | SabotagePower_Cripple | 3 | 15 | 30 |
| BloonPower_CrowdedBloons | 3 | 10 | 20 | | SabotagePower_SellFreeze | 3 | 15 | 30 |
| BloonPower_JamPacked | 2 | 10 | 20 | | SabotagePower_EcoNerf | 2 | 15 | 30 |
| BloonPower_UpgradeBloons | 3 | 10 | 20 | | SabotagePower_EcoChoke | 3 | 15 | 20 |
| BloonPower_CamoRegrowEfficiency | 3 | 10 | 20 | | SabotagePower_PriceGouge | 3 | 15 | 30 |
| BloonPower_MoabBoost | 3 | 15 | 30 | | SabotagePower_DeactivatedAbilities | 3 | 15 | 30 |
| BloonPower_BeefyMoabs | 3 | 15 | 30 | | SabotagePower_KnockOut | 3 | 15 | 30 |
| BloonPower_TurboMoabs | 3 | 15 | 30 | | SabotagePower_TeamTowerStun | 2 | 15 | 30 |
| BloonPower_EmpoweredMoabs | 3 | 15 | 30 | | SabotagePower_PowerLock | 3 | 15 | 30 |
| EconomyPower_EcoBoost | 3 | 15 | 30 | | TowerPower_Boost | 3 | 15 | 30 |
| EconomyPower_ImprovedEcoBoost | 3 | 15 | 30 | | TowerPower_ImprovedBoost | 3 | 15 | 30 |
| EconomyPower_SuperEcoBoost | 3 | 15 | 30 | | TowerPower_LongBoost | 3 | 15 | 30 |
| EconomyPower_DualEcoBoost | 3 | 15 | 30 | | TowerPower_IntenseBoost | 3 | 15 | 30 |
| EconomyPower_EcoAmplifier | 3 | 15 | 30 | | TowerPower_Empowered | 3 | 15 | 30 |
| EconomyPower_CopyEco | 2 | 15 | 30 | | TowerPower_RangeBoost | 3 | 15 | 30 |
| EconomyPower_CashInjection | 5 | 7.5 | 15 | | TowerPower_CamoShred | 3 | 15 | 30 |
| EconomyPower_SaltedWounds | 3 | 15 | 30 | | TowerPower_PopBoost | 3 | 15 | 30 |
| EconomyPower_RubberToGold | 3 | 15 | 30 | | TowerPower_DamageBoost | 3 | 18 | 30 |
| EconomyPower_BudgetBloons | 2 | 15 | 30 | | TowerPower_BigBloonBeatdown | 4 | 15 | 30 |
| EconomyPower_BetterSoil | 3 | 15 | 30 | | TowerPower_BigBloonBuster | 3 | 15 | 30 |
| EconomyPower_FertileSoil | 3 | 15 | 30 | | TowerPower_BigBloonSlow | 3 | 15 | 30 |
| EconomyPower_GeneticallyEnhancedCrops | 1 | 15 | 30 | | TowerPower_Snipe | 5 | 5 | 10 |
| TrackPower_RedHotSpikes / BetterBundles / EvenBetterBundles / BestBundles | 3 | 0 | 0 | | TrackPower_MonkeyGlue / MonkeyAcid | 3 | 0 | 0 |
| TrackPower_ExplodingMegaPineapples | 15 | 0 | 0 | | TrackPower_LotsOfGlue | 2 | 0 | 0 |
| TrackPower_LightningBolts | 3 | 1 | 4 | | TrackPower_Juggerlanche | 2 | 4 | 8 |
| TrackPower_GlueStorm | 2 | 10 | 20 | | TrackPower_SpikeStorm | 2 | 15 | 30 |
| TrackPower_Shield (HasInitialCooldown false) | 1 | 15 | 30 | | (MegaBoost powers: banned) | 3 | — | 30 |

## 10. Map skips and random rolls (lobby)
Each player may skip the offered map up to **2** times (MaxMapSkips), within **10 s** (MapSkipTimeLimit), costing **2** energy each;
the map cannot be chosen (CanChooseMap false). Towers: pick **3** (SelectableTowerCount); random/lottery rolls allowed (CanRollLottery,
CanRandomiseTowers), first roll 1 energy, rerolls 3, unlimited count (MaxLotteryRolls −1), no cost band on random slots. What a roll
yields (tower pool, upgrade ranks) — UNKNOWN. Lobby countdown 30 s.

## Open questions
1. HUD round number vs internal round counter (affects send-unlock timing and MOAB scaling boundaries).
2. Whether BloonSpawnTimeMul 0.666666 / BloonSpawnGapMul scale natural rounds (and sends).
3. Condition for the 2.0 s vs 4.5 s next-round delay; exact meaning of InitialRoundDelay (assumed 6 s).
4. Where PowerCooldownMultiplier 0.5556 and PowerGlobalCooldown 4 s are applied; field mapping of the 0.5 initial-cooldown flag.
5. Energy: entry charge, recharge rate, buy_tower energy charge; currency of CostToQuit.
6. Sell "value" composition. (Resolved: profile+0x138 is not GiveCashAmountModifier; ES §2.3.)
7. Regrow mechanics and random-roll tower pool (not in JSON).
