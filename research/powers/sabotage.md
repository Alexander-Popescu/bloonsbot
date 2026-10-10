# Sabotage Powers (category `Sabotage`)

Part of [../powers.md](../powers.md). Sources: `PowerDefinitions/SabotagePower_*.power`, `WeaponDefinitions/SabotagePower/SabotagePower_*.weapon`.

Common to all sabotage powers:
- `TargetingSide: Opponent`. `PlacementMode: InstantUse`, except Knock Out, which is `TargetTower`: you pick one opponent tower.
- Tower debuffs use a `TowerModifier` with `Range: 100000` (every opponent tower) and `ModifyNewlySpawnedTowers: false`, so **towers the victim places after activation are unaffected**. `ModifyMovingTowers: false` applies, except Team Tower Stun (`true`) and Price Gouge (`true`).
- UI/economy debuffs (Sell Freeze, Eco Nerf, Eco Choke, Price Gouge, Deactivated Abilities, Power Lock) also show `sabotage_map_edge_glow.json` on the victim's map edge for the effect duration. Tower debuffs show `sabotage_boost_effect.json` under each affected tower. These are the visual cues for detection.

## Base stats

| Internal name | Display name | Tier (path) | Unlock XP | Requires | Uses | MaxCooldown | MinCooldown | x0.5556 |
|---|---|---|---|---|---|---|---|---|
| `SabotagePower_Slow` | Slow | T1 (base) | n/a (no `UnlockCost`) | - | 3 | 30 | 15 | 16.67 |
| `SabotagePower_LongSlow` | Long Slow | T2 (path 1) | 500 | SabotagePower_Slow | 3 | 30 | 15 | 16.67 |
| `SabotagePower_ExtraSlow` | Extra Slow | T3 (path 1) | 2500 | SabotagePower_LongSlow | 3 | 30 | 15 | 16.67 |
| `SabotagePower_TowerBlindness` | Tower Blindness | T4 (path 1) | 5000 | SabotagePower_ExtraSlow | 3 | 30 | 15 | 16.67 |
| `SabotagePower_Cripple` | Cripple | T5 (path 1) | 7500 | SabotagePower_TowerBlindness | 3 | 30 | 15 | 16.67 |
| `SabotagePower_SellFreeze` | Sell Freeze | T2 (path 2) | 500 | SabotagePower_Slow | 3 | 30 | 15 | 16.67 |
| `SabotagePower_EcoNerf` | Eco Nerf | T3 (path 2) | 2500 | SabotagePower_SellFreeze | **2** | 30 | 15 | 16.67 |
| `SabotagePower_EcoChoke` | Eco Choke | T4 (path 2) | 5000 | SabotagePower_EcoNerf | 3 | 20 | 15 | 11.11 |
| `SabotagePower_PriceGouge` | Price Gouge | T5 (path 2) | 7500 | SabotagePower_EcoChoke | 3 | 30 | 15 | 16.67 |
| `SabotagePower_DeactivatedAbilities` | Deactivated Abilities | T2 (path 3) | 500 | SabotagePower_Slow | 3 | 30 | 15 | 16.67 |
| `SabotagePower_KnockOut` | Knock Out | T3 (path 3) | 2500 | SabotagePower_DeactivatedAbilities | 3 | 30 | 15 | 16.67 |
| `SabotagePower_TeamTowerStun` | Team Tower Stun | T4 (path 3) | 5000 | SabotagePower_KnockOut | **2** | 30 | 15 | 16.67 |
| `SabotagePower_PowerLock` | Power Lock | T5 (path 3) | 7500 | SabotagePower_TeamTowerStun | 3 | 30 | 15 | 16.67 |

No COBRA upgrade reduces sabotage power cooldowns.

## Exact effects

| Power | Duration (s) | Task / values | Plain meaning (applied to the opponent) |
|---|---|---|---|
| Slow | 8 | TowerModifier `Cooldown`/`FireDelay` x1.17647 | attack rate x0.85 (-15%) |
| Long Slow | 12 | x1.17647 | -15% attack rate for 12 s |
| Extra Slow | 8 | x1.3333 | attack rate x0.75 (-25%) |
| Tower Blindness | 12 | `TargetRange`, `ProjectileLifetime`, `ProjectileCutOff` x0.40 | range and projectile reach -60% |
| Cripple | 8 | Cooldown/FireDelay x1.3333; TargetRange, ProjectileLifetime, ProjectileCutOff x0.75; `PoppingPower` x0.75 | -25% attack rate, range, projectile reach and pierce |
| Sell Freeze | 12 | `DisableUIFeature` `DisableSellingTowers: true` | the opponent cannot sell (wiki: includes towers placed during it) |
| Eco Nerf | 12 | `AddCashMult` `Multiplier` 0.5, `MoneySourceBlacklist: []` | the opponent receives 50% of **all** cash, including sells |
| Eco Choke | 5.5 | `AddCashMult` `Multiplier` 0.0, `MoneySourceBlacklist: [SellTower, Task, Tax, PerPop, PerLeak]` | the opponent gets 0 cash except from selling and power/task sources (description: "except selling and Battle Powers") |
| Price Gouge | 15 | `UITowerCostMult` 1.5 (new purchases) + TowerModifier `Cost` x1.5 (`PriorityLevel` 8, `ReplacesPriorityLevel: true`, applies to new and moving towers) | the opponent's towers and upgrades cost +50% |
| Deactivated Abilities | 15 | `DisableUIFeature` `DisableAbilities: true` | the opponent cannot activate tower abilities (wiki: includes ones bought during it) |
| Knock Out | 8 | `TowerModifier` `Range: 5` around the chosen point, `IsFunctionallyEnabled` false | one chosen opponent tower is disabled. Wiki: it stops attacking, ability recharge pauses, villages stop buffing, farms stop producing; the victim can still sell, upgrade and retarget it. |
| Team Tower Stun | modifier 1.8 (visual 1.7; description 1.7) | `IsFunctionallyEnabled` false on all towers, `ModifyMovingTowers: true` | every opponent tower is disabled for ~1.7–1.8 s |
| Power Lock | 10 | `DisableUIFeature` `DisablePowers: true`, `DisableAbilities: false` | the opponent cannot activate any power. Wiki: already-running powers keep going. |

## Stacking notes
- You can bring only one sabotage power per match.
- How the slow factors stack with the victim's own tower boost (both `PriorityLevel: 1` TowerModifiers) is **UNKNOWN**. Measure it in Sandbox (see open questions).
- Power Lock blocks power *activation*. It does not cancel active effects (wiki).
- Discrepancy: Team Tower Stun's TowerModifier `Duration` is 1.8 while its visual and description say 1.7 s.

## Counter-play (when the opponent sabotages us)

Analysis, not data.

| Opponent uses | Counter |
|---|---|
| Slow / Long Slow / Extra Slow / Cripple / Tower Blindness | Hold a DPS or range margin. Towers we buy **after** the debuff lands are not debuffed, so emergency placements are full strength. Our tower boost may offset it, but stacking is unverified. Expect it to be paired with a big send, and watch their send queue. |
| Sell Freeze | Don't plan a "sell to afford" move during a rush. Sell Freeze has 3 uses. |
| Eco Nerf | Delay voluntary sells for 12 s (sells are halved too). Income ticks are halved. |
| Eco Choke | 5.5 s of zero income except sells. Selling is still full value. |
| Price Gouge | Postpone purchases and upgrades for 15 s unless they are critical to survival. |
| Deactivated Abilities | Fire important abilities before or after the 15 s window. Expect a rush timed with it. |
| Knock Out | Don't depend on a single carry tower or one village. Spread DPS. |
| Team Tower Stun | A 1.7 s total blackout. Keep a buffer distance or track power (spikes) near the exit. |
| Power Lock | 10 s in which we cannot respond with powers. Pre-emptively use defensive powers when a big send appears, and assume it is coming when they have it equipped and unused. |

When we use them: time tower debuffs (Slow/Cripple/Blindness/Stun) to land while our big send is passing their main DPS, and fire them **before** they buy reactive towers. Eco Nerf/Choke are best during their income ticks (every 6 s) or when they are likely to sell. Power Lock right before our rush denies their tower boost and track powers.
