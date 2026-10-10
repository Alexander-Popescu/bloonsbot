# Monkey Village (`MonkeyVillage`)

Sources: `TowerDefinitions/MonkeyVillage.tower`, `UpgradeDefinitions/MonkeyVillage.upgrades`, `WeaponDefinitions/MonkeyVillage/*.weapon`, `TowerSpriteUpgradeDefinitions/MonkeyVillage.json`, `GameModeDefinitions/Default/Default.mode`. Schema, units and glossary: `_schema_group_b.md`.

## Summary
- Costs $1250. Land only. Circular footprint, radius 13. Unlocks at rank 15 (`RankToUnlock`). Has no attack until path 1 tier 4 (Energy Beacon). No camo detection until Radar Scanner.
- **The aura** is the `TowerModifier` task in slot 0 `MonkeyVillage.weapon`. It reaches towers within `Range` 120. `UseRangeModifier` true, so range buffs affect the radius; Overclock even has a Village-only `TargetRange ×1.25`. `TerminateOnUserUpgrade` true; `PriorityLevel` 0.
- Modifier pairs are `[a,b]` → stat × a + b (INFERRED; see the schema).

### Buff list (radius and source)
| Upgrade | Buff to towers in radius | Data | Radius after |
|---|---|---|---|
| base | −10 % price of towers & upgrades bought in radius | `Cost [0.9,0]` | 120 |
| P1T1 Monkey Beacon | +15 % range | `TargetRange [1.15,0]` | 120 |
| P1T2 Jungle Drums | 15 % faster attacks (cooldown and fire delay ×0.8696 = 1/1.15) | `Cooldown`/`FireDelay [0.8695652173913,0]` | 120 |
| P1T3 Monkey Town | Bloon sends give +20 % income (description). The data only adds `CashPerPop [1.0,0]` (no-op as ×a+b) plus +15 aura radius and +15 tower `TargetRange`. The 20 % probably comes from `MonkeyTownIncomeMultiplier: 0.2` (Default.mode Rules). | see left | 135 |
| P1T4 Energy Beacon | Ability cooldowns ×0.7 (−30 %) for towers in radius. Adds attack slot 1 `EnergyBeacon.weapon`; Village `TargetingMode` → `First`. | `AbilityCooldown [0.7,0]` | 135 |
| P2T1 Monkey Fort | +1 pierce | `PoppingPower [1,1]` | 120 |
| P2T2 Radar Scanner | Camo detection for towers in radius (and the Village itself) | `CanTargetCamo [true,true]`, tower `CanTargetCamo` true | 120 |
| P2T3 Monkey Intelligence Bureau | Towers in radius can pop all bloon types (ignore damage immunities: lead, black, white, zebra, frozen?) | `CanPopAllBloons [true,true]` | 145 (+25) |
| P2T4 MIB Call To Arms | +25 more aura radius. Ability `CallToArms.weapon` (slot 2), cooldown 60 s: for 10 s, towers within 120 get attack speed ×2 (cooldown and fire delay ×0.5) and pierce ×2. `PriorityLevel` 4, `ReplacesPriorityLevel` true. | `Cooldown/FireDelay [0.5,0]`, `PoppingPower [2,0]` | 170 |

- **Energy Beacon attack (slot 1):** `CooldownTime` 0.001 s, i.e. effectively every game tick. Target range 150, `First` targeting. `ChainTasks` (pierce 1, 0 jumps, 240 reach) applies **Plasma 4 + MultiLayerDamage** to one bloon per tick. Ideal ≈ 4 × tick-rate layers/s; tick rate UNKNOWN (30 Hz → 120/s, 60 Hz → 240/s).
- **Call To Arms radius:** the CTA task has its own `Range` 120. The MIB/CTA "+25 Range" weapon ops have no slot index, so they hit slot 0 only (engine assumption); the CTA buff stays at radius 120 (UNKNOWN if the game scales it).
