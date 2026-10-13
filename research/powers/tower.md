# Tower Powers (category `Tower`)

Part of [../powers.md](../powers.md). All paths are relative to `game_data/Assets/JSON/`.
Sources: `PowerDefinitions/TowerPower_*.power`, `WeaponDefinitions/TowerPower/TowerPower_*.weapon`, `TowerDefinitions/TowerPower.tower`.

Common to all tower powers (from the `.power` files):
- `PlacementMode: InstantUse`: one click/hotkey, no targeting. `TargetingSide: Self`: affects your own side.
- `TowerType: TowerPower`. The agent tower `TowerDefinitions/TowerPower.tower` has `TargetingMode: Strong` and `CanTargetCamo: true`. Only Bloon Snipe uses that targeting.
- The weapons use a `TowerModifier` task with `Range: 100000`, which covers every tower on your side, and `ModifyNewlySpawnedTowers: false`. **Towers placed after you activate the power get no buff.** The wiki says the same. `ModifyMovingTowers: false` probably means moving or aircraft towers are excluded (inferred, see open questions in powers.md).
- `PriorityLevel: 1`, `TerminateOnUserUpgrade: false`: the buff survives when you upgrade the tower.
- Attack-speed buffs scale `Cooldown` and `FireDelay` by a factor *c*. Attack rate = 1/*c*.

## Base stats

The cooldown column is in seconds. "x0.5556" is `MaxCooldown` × `PowerCooldownMultiplier` (0.5555555556, from `Default.mode`). It is **unverified** whether that multiplier is applied; see powers.md.

| Internal name | Display name | Tier (path) | Unlock XP | Requires | Uses | MaxCooldown | MinCooldown (COBRA floor) | x0.5556 |
|---|---|---|---|---|---|---|---|---|
| `TowerPower_Boost` | Tower Boost | T1 (base, default unlocked) | n/a (no `UnlockCost`) | - | 3 | 30 | 15 | 16.67 |
| `TowerPower_RangeBoost` | Range Boost | T2 (path 1) | 500 | TowerPower_Boost | 3 | 30 | 15 | 16.67 |
| `TowerPower_CamoShred` | Camo Shred | T3 (path 1) | 2500 | TowerPower_RangeBoost | 3 | 30 | 15 | 16.67 |
| `TowerPower_PopBoost` | Pop Boost | T4 (path 1) | 5000 | TowerPower_CamoShred | 3 | 30 | 15 | 16.67 |
| `TowerPower_DamageBoost` | Damage Boost | T5 (path 1) | 7500 | TowerPower_PopBoost | 3 | 30 | 18 | 16.67 |
| `TowerPower_ImprovedBoost` | Improved Towers Boost | T2 (path 2) | 500 | TowerPower_Boost | 3 | 30 | 15 | 16.67 |
| `TowerPower_LongBoost` | Long Tower Boost | T3 (path 2) | 2500 | TowerPower_ImprovedBoost | 3 | 30 | 15 | 16.67 |
| `TowerPower_IntenseBoost` | Intense Tower Boost | T4 (path 2) | 5000 | TowerPower_LongBoost | 3 | 30 | 15 | 16.67 |
| `TowerPower_Empowered` | Empowered Towers | T5 (path 2) | 7500 | TowerPower_IntenseBoost | 3 | 30 | 15 | 16.67 |
| `TowerPower_BigBloonBeatdown` | Big Bloon Beatdown | T2 (path 3) | 500 | TowerPower_Boost | **4** | 30 | 15 | 16.67 |
| `TowerPower_BigBloonBuster` | Big Bloon Buster | T3 (path 3) | 2500 | TowerPower_BigBloonBeatdown | 3 | 30 | 15 | 16.67 |
| `TowerPower_BigBloonSlow` | Big Bloon Slow | T4 (path 3) | 5000 | TowerPower_BigBloonBuster | 3 | 30 | 15 | 16.67 |
| `TowerPower_Snipe` | Bloon Snipe | T5 (path 3) | 7500 | TowerPower_BigBloonSlow | **5** | 10 | 5 | 5.56 |
| `TowerPower_MegaBoost` | (Tower Mega Boost) | special | n/a | - | 3 | 30 | 15 | 16.67 |

Path numbers follow the wiki navbox. Game data defines only the `RequiresUnlocked` chain, not path numbers.
`TowerPower_MegaBoost` is **banned** by `Default.mode` `LobbyRules.BannedPowers`. It is only forced on in `Modes/MegaBoosts.mode`, so it cannot be used in Assault, Boosts Only (nor in ClassicRules; not our scope).

## Exact effects (from weapon files)

| Power | Duration (s) | Effect values (weapon file) | Plain meaning |
|---|---|---|---|
| Tower Boost | 12 | `Cooldown`/`FireDelay` x0.55556 | attack rate x1.8 (+80%) |
| Range Boost | 20 | Cooldown/FireDelay x0.66666667; `TargetRange`, `ProjectileLifetime`, `ProjectileCutOff` x1.6 | attack rate x1.5 (+50%), range +60%, projectile travel +60% |
| Camo Shred | 20 | Cooldown/FireDelay x0.833333; `CanTargetCamo` set true. StatusEffect `DamageMultiplier` (`DamageRate` 1.0, `Amount` 1) on all bloons with `Camo`. StatusEffect `MultiLayerDamage` (`Kill: true`) on Camo bloons. Status effects use `ApplyOnSpawn`, `ApplyToNatural`, `ApplyToPlayerSent`, `TargetAll` | attack rate x1.2, towers can see camo, +1 damage to camo, single-layer attacks pop through camo layers. The wiki says towers placed later still get the +1 camo damage (it is applied to bloons) but not the speed or detection. |
| Pop Boost | 20 | Cooldown/FireDelay x0.833333; `PoppingPower` x2 | attack rate x1.2, pierce x2 |
| Damage Boost | 13 | Cooldown/FireDelay x0.833333; `Damage` [1, 1] (+1, additive by inference). `MultiLayerDamage` on all bloons **except** MOAB/BFB/ZOMG | attack rate x1.2, +1 damage, multi-layer popping on non-MOAB-class. The wiki says it does not affect damage-over-time. |
| Improved Towers Boost | 10 | Cooldown/FireDelay x0.5 | attack rate x2.0 (+100%) |
| Long Tower Boost | 20 | Cooldown/FireDelay x0.625 | attack rate x1.6 (+60%) |
| Intense Tower Boost | 9 | Cooldown/FireDelay x0.476190476 | attack rate x2.1 (+110%) |
| Empowered Towers | 16 | Cooldown/FireDelay x0.540540541; `TargetRange` x1.2 | attack rate x1.85 (+85%), range +20% (projectile lifetime not scaled) |
| Big Bloon Beatdown | 22 | StatusEffect `DamageMultiplier` `DamageRate` 2.0 on MOAB/BFB/ZOMG (applied to natural, player-sent and newly spawned bloons) | towers do x2 damage to MOAB-class. No attack-speed change. The TowerModifier only adds a visual. |
| Big Bloon Buster | 18 | `DamageMultiplier` `DamageRate` 3.0 on MOAB/BFB/ZOMG | x3 damage to MOAB-class |
| Big Bloon Slow | 15 | StatusEffect `MOABSlow` `SpeedScale` 0.25 on MOAB/BFB/ZOMG | MOAB-class move at 25% speed per data. **Discrepancy:** the description and wiki say "60% slower" (x0.4). Game data says x0.25. |
| Bloon Snipe | instant (0.3 s effect) | Hits 1 target chosen by the agent tower (`TargetingMode: Strong`). `Damage` Plasma 1,000,000,000 + `MultiLayerDamage Kill`. `HoldBloon` 1.0 s. `RequiresTargetToFire: true` | deletes the strongest bloon on **your** side, any type including ZOMG. It cannot fire with no bloon present. The wiki says the target is held and untargetable for up to 1 s. |
| (Tower Mega Boost) | 12 (visual only) | the weapon only has a visual effect. The real behaviour comes from mode flags `TowerBoostUpgradePath: -2`, `TowerBoostIgnoreDefaultBehaviour: true` (`Modes/MegaBoosts.mode`) | the ruleset text says "Tower Power upgrades all towers to next tier on one path". Banned in our mode. |

## Stacking notes (tower powers)
- You can only bring one tower power per match. The wiki says max one power per category, and `MaximumPowers: 3`. So tower powers never stack with each other on your side.
- **Self-overlap:** with the raw 30 s cooldown no tower power can overlap itself. With an effective cooldown of 16.67 s (if the 0.5556 multiplier applies), these would outlast their own cooldown: Range Boost, Camo Shred, Pop Boost (20 s), Long Tower Boost (20 s), Big Bloon Beatdown (22 s), Big Bloon Buster (18 s). Whether a re-cast refreshes the buff or multiplies it is **UNKNOWN**.
- Interaction with an opponent's Slow/Cripple, which is also a `TowerModifier` with `PriorityLevel: 1` on the same towers, is **UNKNOWN**. They might multiply, or one might override the other. Only Price Gouge declares `ReplacesPriorityLevel: true`.
- COBRA "Monkey Stim" (path 1 tier 3, $400) reduces your Tower Power cooldown by 5 s, floored at `MinCooldown`. The weapon is `CobraMonkeyBoostReducer.weapon` and the upgrade is in `UpgradeDefinitions/CobraMonkey.upgrades` with `Boost: Tower, Amount: 5`. The wiki says each COBRA with Monkey Stim reduces it again.

## Counter-play

This section is analysis, not data. Assume the opponent is the one using the power.

| Opponent uses | What it means for us (attacker) | Counter |
|---|---|---|
| Any attack-speed boost (Tower Boost, Improved, Long, Intense, Empowered, Range, Pop, Damage) | Their defense pops up to ~2x faster for 9–20 s | Do not launch a big send into an active boost. Hold the send until the effect ends (track its duration), or send while it is on cooldown or used up (3 uses each). **Power Lock** before a big send stops them reacting with a boost. Slow/Cripple may reduce it, but stacking is unverified. Towers they buy after activating get no buff. |
| Camo Shred | Camo sends become useless for 20 s even with no camo detection | Do not spend on camo upgrades while it runs. Camo is a strong lever against them if they lack detection and Camo Shred is spent or on cooldown. |
| Big Bloon Beatdown / Buster | MOAB-class takes x2 / x3 damage for 22 s / 18 s. This includes MOABs already on the track (`TargetAll`) and new spawns (`ApplyOnSpawn`). | Delay MOAB-class sends until it ends. Beatdown has 4 uses. Counter with Beefy/Empowered MOABs (more health) or non-MOAB spam. |
| Big Bloon Slow | MOAB-class move at x0.25 (data) for 15 s | Delay MOAB sends. Mass ceramics or regrows are unaffected. |
| Bloon Snipe | Deletes the single strongest bloon on their side, 5 uses, short cooldown (10 s raw) | Do not rely on one big bloon. A ZOMG send can be erased with one use. Send many mid-tier bloons, or use MOABs as bait to burn Snipe uses before the real push. |

Using these powers ourselves:
- Buy or upgrade the towers you need **before** activating, because new towers are not buffed.
- Activate while the threatening bloons are on screen. Boosts last 9–22 s.
- Bloon Snipe needs a target on our side and picks the strongest, so use it on ZOMG/BFB leaks.
