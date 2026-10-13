# Bloon Powers (category `Bloon`)

Part of [../powers.md](../powers.md). Sources: `PowerDefinitions/BloonPower_*.power`, `WeaponDefinitions/BloonPower/BloonPower_*.weapon`.

Common to all bloon powers:
- `PlacementMode: InstantUse`. `TargetingSide: Opponent`, except Camo Regrow Efficiency, which is `Self`.
- The working task is `ApplyBloonSpawnModifier` with `Affects: PlayerSent`. It modifies bloons **you send** (they spawn on the opponent's track) that spawn during the `Duration` window. If a `Persists: N` field is present, only the next N matching bloons are affected. The wiki agrees: "does not apply to Bloons sent before its activation". It never touches natural round bloons.
- `TargetingFilter.Include.BloonType` limits which sends are affected. MOAB-class means MOAB/BFB/ZOMG.
- In Assault (Boosts Only; same under ClassicRules, not our scope), `Default.mode` sets `BloonSpawnSendToSelf: false`, so the effects land only on the opponent.

## Base stats

| Internal name | Display name | Tier (path) | Unlock XP | Requires | Uses | MaxCooldown | MinCooldown (COBRA floor) | x0.5556 |
|---|---|---|---|---|---|---|---|---|
| `BloonPower_Boost` | Bloon Boost | T1 (base) | 0 | - | 3 | 30 | 10 | 16.67 |
| `BloonPower_CrowdedBloons` | Crowded Bloons | T2 (path 1) | 500 | BloonPower_Boost | 3 | 20 | 10 | 11.11 |
| `BloonPower_JamPacked` | Jam Packed | T3 (path 1) | 2500 | BloonPower_CrowdedBloons | **2** | 20 | 10 | 11.11 |
| `BloonPower_UpgradeBloons` | Upgrade Bloons | T4 (path 1) | 5000 | BloonPower_JamPacked | 3 | 20 | 10 | 11.11 |
| `BloonPower_CamoRegrowEfficiency` | Camo Regrow Efficiency | T5 (path 1) | 7500 | BloonPower_UpgradeBloons | 3 | 20 | 10 | 11.11 |
| `BloonPower_ImprovedBoost` | Improved Bloon Boost | T2 (path 2) | 500 | BloonPower_Boost | 3 | 30 | 10 | 16.67 |
| `BloonPower_QuickShot` | Quick Shot | T3 (path 2) | 2500 | BloonPower_ImprovedBoost | 3 | 30 | 20 | 16.67 |
| `BloonPower_LongBoost` | Long Bloon Boost | T4 (path 2) | 5000 | BloonPower_QuickShot | 3 | 30 | 10 | 16.67 |
| `BloonPower_SuperBoost` | Super Bloon Boost | T5 (path 2) | 7500 | BloonPower_LongBoost | 3 | 30 | 10 | 16.67 |
| `BloonPower_MoabBoost` | MOAB Boost | T2 (path 3) | 500 | BloonPower_Boost | 3 | 30 | 15 | 16.67 |
| `BloonPower_BeefyMoabs` | Beefy MOABs | T3 (path 3) | 2500 | BloonPower_MoabBoost | 3 | 30 | 15 | 16.67 |
| `BloonPower_TurboMoabs` | Turbo MOABs | T4 (path 3) | 5000 | BloonPower_BeefyMoabs | 3 | 30 | 15 | 16.67 |
| `BloonPower_EmpoweredMoabs` | Empowered MOABs | T5 (path 3) | 7500 | BloonPower_TurboMoabs | 3 | 30 | 15 | 16.67 |
| `BloonPower_MegaBoost` | (Bloon Mega Boost) | special | n/a | - | 3 | 30 | 10 | 16.67 |

`BloonPower_MegaBoost` is banned in `Default.mode` and only exists for the Mega Boosts ruleset. Its weapon has only a visual effect. The ruleset text says "Bloon Power upgrades all Bloons by 1". The related mode flags `BloonBoostUpgradeSendBloons` and `BloonBoostUpgradeWaveBloons` are both `false` in `Default.mode`.

## Exact effects

| Power | Window (s) | Effect values (`ApplyBloonSpawnModifier`) | Applies to | Notes |
|---|---|---|---|---|
| Bloon Boost | 12 | `SpeedMultiplier` 1.2 | all sent bloons | +20% speed |
| Crowded Bloons | 15 | `IntervalMultiplier` 0.66667 | all sent bloons | spawn gap x0.667, so spawn rate x1.5 |
| Jam Packed | 12 | `IntervalMultiplier` 0.5, `SpeedMultiplier` 1.15 | all sent bloons | **Discrepancy:** the description says 10 s; the weapon `Duration` is 12 (both the banner and the modifier) |
| Upgrade Bloons | 20 window, `Persists` 15 | `UpgradeBloon` 1, `UpgradeBloonMax` Rainbow | Red through Zebra (filter excludes Rainbow, Ceramic, MOAB-class) | the next 15 eligible sends within 20 s are each +1 rank. The wiki says unaffected bloons do not count toward the 15. |
| Camo Regrow Efficiency | 15 | `CamoCostMultiplier` 0.6, `RegrowCostMultiplier` 0.6 | your send costs | camo/regrow send modifiers cost 40% less. Default camo cost modifier is x2.2 and regrow x1.8 (`CamoCostMod`, `RegenCostMod` in `Default.mode`). Exactly how 0.6 combines with those is **UNKNOWN**. |
| Improved Bloon Boost | 12 | `SpeedMultiplier` 1.4 | all sent bloons | +40% |
| Quick Shot | 20 window, `Persists` 8 | `SpeedMultiplier` 2.0 | Red..Ceramic (non-MOAB) | the next 8 non-MOAB sends within 20 s get +100% speed |
| Long Bloon Boost | 20 | `SpeedMultiplier` 1.25 | all sent bloons | +25% |
| Super Bloon Boost | 10 | `SpeedMultiplier` 1.5 | all sent bloons | +50% |
| MOAB Boost | 15 | `SpeedMultiplier` 1.5 | MOAB/BFB/ZOMG | +50% |
| Beefy MOABs | 20 | `HealthMultiplier` 1.5, `SpeedMultiplier` 1.0 | MOAB/BFB/ZOMG | +50% HP (armour overlay visual) |
| Turbo MOABs | 20 window, `Persists` 2 | `SpeedMultiplier` 1.75, `HealthMultiplier` 1.0, `AffectsChildren: true` | MOAB/BFB/ZOMG | the next 2 MOAB-class sends get +75% speed. The wiki says non-MOAB children do not keep it. |
| Empowered MOABs | 15 | `HealthMultiplier` 1.35, `SpeedMultiplier` 1.35 | MOAB/BFB/ZOMG | +35% HP and +35% speed |

## Stacking notes
- Only one bloon power can be brought per match (one per category, see powers.md).
- How bloon-power speed combines with the late-game difficulty speed ramp (`DifficultyBloonSpeedRound: 31`, `DifficultyBloonSpeedIncreasePerRound: 0.2` in `Default.mode`) is **UNKNOWN**. It is presumably multiplicative.
- COBRA "Finish Him!" (path 2 tier 3, $400) reduces Bloon Power cooldown by 10 s, floored at `MinCooldown`. The weapon is `CobraMonkeyBoostReducer.weapon` and the upgrade sets `Boost: Bloon, Amount: 10`.
- Assault.mode sets `BloonBoostLimit: 3`. Its semantics are **UNKNOWN** (see powers.md).

## Counter-play

Analysis, not data. The opponent is sending at us.

| Opponent uses | Effect on our defense | Counter |
|---|---|---|
| Speed boosts (Bloon Boost / Improved / Long / Super, Jam Packed, Quick Shot) | Sends cross our coverage 15–100% faster, so less time-in-range | Keep a DPS margin. Answer with our tower boost when the speed banner or bloon sparkles appear; it only buffs towers that already exist. Slowing towers and track powers (glue) help. Quick Shot only hits 8 non-MOAB sends. |
| Crowded Bloons / Jam Packed | Denser spawns, so AoE and pierce matter | Pierce or AoE towers, Pop Boost, spikes or Spike Storm |
| Upgrade Bloons | Low-tier spam becomes +1 rank (max Rainbow) | Count it as extra RBE. Ceramic and MOAB sends are not affected. |
| Camo Regrow Efficiency | Camo/regrow sends are cheaper for 15 s, so expect camo/regrow spam | Make sure camo detection is in place before round 12 (`CamoUnlockRound: 12`) and regrow handling from round 8 (`RegenUnlockRound: 8`). Camo Shred, if we have it. |
| MOAB Boost / Beefy / Turbo / Empowered MOABs | MOAB-class rush with more speed and/or HP | Big Bloon Beatdown/Buster/Slow and Bloon Snipe. Save a tower boost for MOAB waves. Effects only apply to MOABs sent in the window, so watch for the trail or armour overlay visuals. |

When we use them: activate **before** queueing the sends. The modifier applies when the bloon spawns, so the send has to happen inside the window. Pair them with Power Lock (sabotage) so the opponent cannot answer with a tower boost.
