# Economy (Eco) Powers (category `Economy`)

Part of [../powers.md](../powers.md). Sources: `PowerDefinitions/EconomyPower_*.power`, `WeaponDefinitions/EconomyPower/EconomyPower_*.weapon`.

Common to all eco powers: `PlacementMode: InstantUse`. `TargetingSide: Self`, except Salted Wounds, which is `Opponent` because it watches the opponent's leaks. None of them cost in-match cash.

## Base stats

| Internal name | Display name | Tier (path) | Unlock XP | Requires | Uses | MaxCooldown | MinCooldown | x0.5556 |
|---|---|---|---|---|---|---|---|---|
| `EconomyPower_EcoBoost` | Eco Boost | T1 (base) | 0 | - | 3 | 30 | 15 | 16.67 |
| `EconomyPower_SaltedWounds` | Salted Wounds | T2 (path 1) | 500 | EconomyPower_EcoBoost | 3 | 30 | 15 | 16.67 |
| `EconomyPower_CashInjection` | Cash Injection | T3 (path 1) | 2500 | EconomyPower_SaltedWounds | **5** | 15 | 7.5 | 8.33 |
| `EconomyPower_RubberToGold` | Rubber to Gold | T4 (path 1) | 5000 | EconomyPower_CashInjection | 3 | 30 | 15 | 16.67 |
| `EconomyPower_BudgetBloons` | Budget Bloons | T5 (path 1) | 7500 | EconomyPower_RubberToGold | **2** | 30 | 15 | 16.67 |
| `EconomyPower_CopyEco` | Copy Eco | T2 (path 2) | 500 | EconomyPower_EcoBoost | **2** | 30 | 15 | 16.67 |
| `EconomyPower_ImprovedEcoBoost` | Improved Eco Boost | T3 (path 2) | 2500 | EconomyPower_CopyEco | 3 | 30 | 15 | 16.67 |
| `EconomyPower_EcoAmplifier` | Eco Amplifier | T4 (path 2) | 5000 | EconomyPower_ImprovedEcoBoost | 3 | 30 | 15 | 16.67 |
| `EconomyPower_SuperEcoBoost` | Super Eco Boost | T5 (path 2) | 7500 | EconomyPower_EcoAmplifier | 3 | 30 | 15 | 16.67 |
| `EconomyPower_BetterSoil` | Better Soil | T2 (path 3) | 500 | EconomyPower_EcoBoost | 3 | 30 | 15 | 16.67 |
| `EconomyPower_FertileSoil` | Fertile Soil | T3 (path 3) | 2500 | EconomyPower_BetterSoil | 3 | 30 | 15 | 16.67 |
| `EconomyPower_GeneticallyEnhancedCrops` | Genetically Enhanced Crops | T4 (path 3) | 5000 | EconomyPower_FertileSoil | **1** | 30 | 15 | 16.67 |
| `EconomyPower_DualEcoBoost` | Dual Eco Boost | T5 (path 3) | 7500 | EconomyPower_GeneticallyEnhancedCrops | 3 | 30 | 15 | 16.67 |

No COBRA upgrade reduces eco power cooldowns. The only `BoostReducer` targets in `UpgradeDefinitions/CobraMonkey.upgrades` are `Tower`, `Bloon` and `BloonRound`, so `MinCooldown` is effectively unused here.

## Exact effects

"Income" is the periodic income stat paid every `GiveCashTimer` = 6.0 s (`Default.mode`). Assault starts it at `GiveCashAmount` 250 (`Modes/Assault.mode`). "Round" is the current round number.

| Power | Task type | Values | Plain meaning |
|---|---|---|---|
| Eco Boost | `IncomeChange` | `MoneyPerRound` 4 | permanent income += 4 x round |
| Improved Eco Boost | `IncomeChange` | `MoneyPerRound` 5 | income += 5 x round |
| Super Eco Boost | `IncomeChange` | `MoneyPerRound` 6 | income += 6 x round |
| Copy Eco | `IncomeChange` | `CopyOpponentsEco: true`, `CopyCap` 550, `MoneyMultiplier` 1.0, `NeverReduce: true` | income := min(opponent income, 550). Does nothing if yours is already higher. **Banned in Defense** (`Modes/Defense.mode`). |
| Eco Amplifier | `IncomeOverTime` | `NumPersists` 1, `IncomeMultiplier` 2 | the next income payout is doubled (one payout). The income stat itself does not grow (wiki). |
| Salted Wounds | `GiveCashForLeaks` | `DurationTime` 25, `IncomePerRBE` 10, `IncomeCap` 100 (Money* fields 0) | for 25 s, +10 income per RBE (life) the opponent leaks, capped at +100 income per use |
| Cash Injection | `MoneyChange` | `MoneyPerRound` 50, `MaxMoney` 1000 | instant cash = 50 x round, **capped at $1000** (reached at round 20). The cap is not in the description; the wiki confirms it. |
| Rubber to Gold | `GrantCashPerPop` | `Amount` 3, `Duration` 15.0 | +$3 per bloon popped on your side for 15 s. The "$50k per use" cap is only in the description; no cap field is in the weapon. |
| Budget Bloons | `ApplyBloonSpawnModifier` | `Duration` 15, `BloonCostMultiplier` 0.5, `IncomeNegativeMultiplier` 0.5, `Affects: PlayerSent` | for 15 s your sends cost 50%, and the "negative eco penalty" is halved. Which sends carry a negative eco penalty is **UNKNOWN** here; see the bloon-send research. |
| Better Soil | `TowerModifier` on `TowerType: BananaFarm` | `CollectableMoney` x1.3, `RoundDuration` 3, `Stackable: false`, `PriorityLevel` 7, `ModifyNewlySpawnedTowers: true` | all Banana Farms (including ones bought later) earn +30% for 3 rounds |
| Fertile Soil | same | `CollectableMoney` x1.40, `RoundDuration` 2 | +40% farm income for 2 rounds |
| Dual Eco Boost | same + `IncomeChange` | `CollectableMoney` x1.25, `RoundDuration` 3; `MoneyPerRound` 3 | +25% farm income for 3 rounds AND income += 3 x round |
| Genetically Enhanced Crops | `WeaponBurstFire` on BananaFarm | `MaxShotsMult` 2.0 | all farms instantly produce 2 rounds' worth of bananas (1 use) |

Every eco weapon also plays a 20 s full-screen `EcoBoostAbility.json` banner, which is a visual only.

## Stacking notes
- Farm buffs set `Stackable: false`, so re-casting Better Soil/Fertile Soil/Dual Eco Boost while one is active presumably refreshes it rather than multiplying. The exact refresh behaviour is **UNKNOWN**.
- Income boosts are permanent additions to the income stat, so they "stack" across uses (3 uses = +3 x k x round_at_use).
- How eco powers interact with the opponent's Eco Nerf/Eco Choke (`AddCashMult`) is in [sabotage.md](sabotage.md). Eco Choke's `MoneySourceBlacklist` contains `Task`, `Tax`, `PerPop`, `PerLeak`, which suggests cash from powers (Cash Injection, Rubber to Gold, Salted Wounds) is **not** zeroed by Eco Choke. Eco Nerf has an empty blacklist, so it halves everything.
- Monkey Town (`MonkeyTownIncomeMultiplier` 0.2 in `Default.mode`) is a tower buff, not a power. Its interaction is out of scope.

## Counter-play

Analysis, not data.

| Opponent uses | Counter |
|---|---|
| Eco Boost family | Not directly counterable. Expect higher income later and plan pressure early. Eco Nerf/Choke during their income ticks reduces what they receive. |
| Copy Eco | Only works if our income is higher than theirs; it copies ours up to 550. Not worth denying. Just note that their income can jump to min(ours, 550). |
| Salted Wounds | **Don't leak** for 25 s after it fires. Each leaked RBE gives them +10 income, up to +100. |
| Cash Injection | Burst cash of up to $1000 (at round 20+), 5 uses on a short cooldown. Expect sudden tower or send spending. |
| Rubber to Gold | Pays $3 per pop for 15 s. Avoid feeding them big cheap-RBE spam (e.g. dense low-tier sends) during it. Sends that are hard to pop (MOAB-class) pay them less per RBE. |
| Budget Bloons | 15 s of half-price sends, so expect a big rush. Have a tower boost or track power ready. |
| Farm powers (Better/Fertile Soil, GEC, Dual) | Their farms are paying more. Sabotage Knock Out on a farm stops its generation (wiki), and Eco Nerf halves collected cash. |

Using them ourselves: income-stat boosts (Eco Boost family, Dual) scale with the round number, so the timing trade-off is earlier compounding vs a bigger later value. Cash Injection caps at round 20. Farm powers need farms in play. Check whether Banana Farm is in our loadout.
