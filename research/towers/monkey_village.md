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

## Base stats — `MonkeyVillage` (TowerDefinitions/MonkeyVillage.tower)

| Field | Value |
|---|---|
| TypeName | "MonkeyVillage" |
| Description | "Reduces cost of all towers and upgrades in radius by 10%." |
| BaseCost | 1250 |
| RankToUnlock | 15 |
| DefaultWeapons | ["MonkeyVillage.weapon"] |
| TargetingMode | "None" |
| TargetsManually | false |
| TargetIsWeaponOrigin | false |
| AircraftList | [] |
| CanTargetCamo | false |
| RotatesToTarget | false |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | true |
| PlacementRadius | 13.0 |
| PlacementW | 28.0 |
| PlacementH | 24.0 |
| PlacementFiringSequence | [0] |

## Weapon files (WeaponDefinitions/MonkeyVillage/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `CallToArms.weapon` — range 155, interval 60s (cd 60 + delay 0); ManuallyFired=true<br>TowerModifier[Range=120, Duration=10, PriorityLevel=4, mods={"Cooldown":[0.5,0],"FireDelay":[0.5,0],"PoppingPower":[2,0]}]
- `EnergyBeacon.weapon` — range 150, interval 0.001s (cd 0.001 + delay 0)<br>ChainTasks[NumPersists=1, NumJumps=0, CutOffDistance=240] → {**Plasma 4**; Status:MultiLayerDamage}
- `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"<br>TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0]}]

## Upgrades (UpgradeDefinitions/MonkeyVillage.upgrades; prices & gateways from TowerDefinitions/MonkeyVillage.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Monkey Beacon | 500 | 500 | 95 | 10 | Increases attack range by 15% of all towers in its radius. |
| 1 | 2 | Jungle Drums | 1300 | 1800 | 0 | 0 | Jungle drums inspire nearby towers to attack 15% faster. |
| 1 | 3 | Monkey Town | 7000 | 8800 | 230 | 40 | All bloon groups sent against your opponent will give 20% more income change. |
| 1 | 4 | Energy Beacon | 12000 | 20800 | 575 | 65 | Nearby ability cooldowns reduced by 30%. |
| 2 | 1 | Monkey Fort | 600 | 600 | 0 | 0 | Increases the pierce of all nearby towers by 1. |
| 2 | 2 | Radar Scanner | 1600 | 2200 | 0 | 0 | Allows all towers within its radius to hit camo bloons. |
| 2 | 3 | Monkey Intelligence Bureau | 2000 | 4200 | 0 | 0 | Allows all nearby towers to pop all bloon types. |
| 2 | 4 | MIB Call To Arms | 22000 | 26200 | 0 | 0 | Ability: increases attack speed and pierce for towers in radius for 10 seconds |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Monkey Beacon**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Modifier":{"TargetRange":[1.15,0]}}]}}`
- **Jungle Drums**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Modifier":{"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0]}}]}}`
- **Monkey Town**: `{"TowerUpgrade":{"Adjust":{"TargetRange":15}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Range":15,"Modifier":{"CashPerPop":[1.0,0]}}]}}`
- **Energy Beacon**: `{"TowerUpgrade":{"Weapons":{"1":"EnergyBeacon.weapon"},"Replace":{"TargetingMode":"First"}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Modifier":{"AbilityCooldown":[0.7,0]}}]}}`
- **Monkey Fort**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Modifier":{"PoppingPower":[1,1]}}]}}`
- **Radar Scanner**: `{"TowerUpgrade":{"Replace":{"CanTargetCamo":true}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Modifier":{"CanTargetCamo":[true,true]}}]}}`
- **Monkey Intelligence Bureau**: `{"TowerUpgrade":{"Adjust":{"TargetRange":25}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Range":25,"Modifier":{"CanPopAllBloons":[true,true]}}]}}`
- **MIB Call To Arms**: `{"TowerUpgrade":{"Adjust":{"TargetRange":25},"Weapons":{"2":"CallToArms.weapon"}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"TowerModifier"},{"Operation":"Adjust","Range":25}]}}`

## Buffs per upgrade combination (generated from slot-0 `TowerModifier` after upgrades)

Modifier values are `[a, b]` pairs; inferred meaning: stat → stat × a + b (see glossary). Radius = TowerModifier `Range` (affected by range modifiers because `UseRangeModifier: true`).

| Combo | Total cost | Buff radius | Modifier map | Tower-level fields changed | Extra weapons |
|---|---|---|---|---|---|
| 0/0 | 1250 | 120 | `{"Cost":[0.9,0]}` | `{}` | – |
| 0/1 | 1850 | 120 | `{"Cost":[0.9,0],"PoppingPower":[1,1]}` | `{}` | – |
| 0/2 | 3450 | 120 | `{"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}` | `{"CanTargetCamo":true}` | – |
| 0/3 | 5450 | 145 | `{"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":25}` | – |
| 0/4 | 27450 | 170 | `{"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":50}` | slot 2 `CallToArms.weapon` |
| 1/0 | 1750 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0]}` | `{}` | – |
| 1/1 | 2350 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1]}` | `{}` | – |
| 1/2 | 3950 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}` | `{"CanTargetCamo":true}` | – |
| 1/3 | 5950 | 145 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":25}` | – |
| 1/4 | 27950 | 170 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":50}` | slot 2 `CallToArms.weapon` |
| 2/0 | 3050 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0]}` | `{}` | – |
| 2/1 | 3650 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1]}` | `{}` | – |
| 2/2 | 5250 | 120 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}` | `{"CanTargetCamo":true}` | – |
| 2/3 | 7250 | 145 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":25}` | – |
| 2/4 | 29250 | 170 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}` | `{"CanTargetCamo":true,"TargetRange":50}` | slot 2 `CallToArms.weapon` |
| 3/0 | 10050 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0]}` | `{"TargetRange":15}` | – |
| 3/1 | 10650 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"PoppingPower":[1,1]}` | `{"TargetRange":15}` | – |
| 3/2 | 12250 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}` | `{"TargetRange":15,"CanTargetCamo":true}` | – |
| 4/0 | 22050 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0]}` | `{"TargetRange":15,"TargetingMode":"First"}` | slot 1 `EnergyBeacon.weapon` |
| 4/1 | 22650 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0],"PoppingPower":[1,1]}` | `{"TargetRange":15,"TargetingMode":"First"}` | slot 1 `EnergyBeacon.weapon` |
| 4/2 | 24250 | 135 | `{"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}` | `{"TargetRange":15,"TargetingMode":"First","CanTargetCamo":true}` | slot 1 `EnergyBeacon.weapon` |

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/MonkeyVillage.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 1250 | 1000 | 0: `MonkeyVillage.weapon` (unchanged from file) |  |
| 0/1 | 1850 | 1480 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"PoppingPower":[1,1]}] |  |
| 0/2 | 3450 | 2760 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true} |  |
| 0/3 | 5450 | 4360 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=145, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":25} |  |
| 0/4 | 27450 | 21960 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=170, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>2: `CallToArms.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":50} |  |
| 1/0 | 1750 | 1400 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0]}] |  |
| 1/1 | 2350 | 1880 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1]}] |  |
| 1/2 | 3950 | 3160 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true} |  |
| 1/3 | 5950 | 4760 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=145, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":25} |  |
| 1/4 | 27950 | 22360 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=170, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>2: `CallToArms.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":50} |  |
| 2/0 | 3050 | 2440 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0]}] |  |
| 2/1 | 3650 | 2920 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1]}] |  |
| 2/2 | 5250 | 4200 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=120, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true} |  |
| 2/3 | 7250 | 5800 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=145, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":25} |  |
| 2/4 | 29250 | 23400 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=170, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true],"CanPopAllBloons":[true,true]}]<br>2: `CallToArms.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"TargetRange":50} |  |
| 3/0 | 10050 | 8040 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0]}]<br>tower fields changed: {"TargetRange":15} |  |
| 3/1 | 10650 | 8520 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"PoppingPower":[1,1]}]<br>tower fields changed: {"TargetRange":15} |  |
| 3/2 | 12250 | 9800 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}]<br>tower fields changed: {"TargetRange":15,"CanTargetCamo":true} |  |
| 4/0 | 22050 | 17640 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0]}]<br>1: `EnergyBeacon.weapon` (unchanged from file)<br>tower fields changed: {"TargetRange":15,"TargetingMode":"First"} | 1: Plasma 4000/s |
| 4/1 | 22650 | 18120 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0],"PoppingPower":[1,1]}]<br>1: `EnergyBeacon.weapon` (unchanged from file)<br>tower fields changed: {"TargetRange":15,"TargetingMode":"First"} | 1: Plasma 4000/s |
| 4/2 | 24250 | 19400 | 0: `MonkeyVillage.weapon` — range 120, interval 0s (cd 0 + delay 0); TargetsIndependently=true, SelfTargetMode="None"; TowerModifier[Range=135, PriorityLevel=0, UseRangeModifier=true, mods={"Cost":[0.9,0],"TargetRange":[1.15,0],"FireDelay":[0.8695652173913,0],"Cooldown":[0.8695652173913,0],"CashPerPop":[1.0,0],"AbilityCooldown":[0.7,0],"PoppingPower":[1,1],"CanTargetCamo":[true,true]}]<br>1: `EnergyBeacon.weapon` (unchanged from file)<br>tower fields changed: {"TargetRange":15,"TargetingMode":"First","CanTargetCamo":true} | 1: Plasma 4000/s |

## Derived
- **Village discount:** a tower placed in radius costs 0.9 × price. Upgrades bought while in radius cost 0.9 × upgrade price. Rounding and stacking of several Villages are UNKNOWN.
  - Break-even: a $1250 Village saves $125 per $1250 spent in radius, so ≥ $12 500 of purchases inside the radius to pay for itself (ignoring its other buffs).
- **Attack speed:** Jungle Drums → interval ÷ 1.15. Call to Arms → interval × 0.5 for 10 s every 60 s. Energy Beacon makes the CTA cooldown 60 × 0.7 = 42 s only for a *different* Village's CTA in radius; whether a Village buffs itself is UNKNOWN.
- **Range buff:** a tower's `TargetRange` × 1.15. Spike Factory and Ice Tower use `UseRangeModifier`, so their spike-placement and freeze radii should also scale (INFERRED).

## Raw-field glossary (Village specific)
| Field | Meaning | Evidence |
|---|---|---|
| `TowerModifier.Range` | Aura radius (game units) | Upgrades "+15/+25 Range" match descriptions of larger radius |
| `Modifier.Cost` | Price multiplier | Tower description "Reduces cost … by 10%" |
| `Modifier.TargetRange` | Range multiplier | Beacon "+15%" |
| `Modifier.Cooldown` / `FireDelay` | Interval multipliers | Jungle Drums "15% faster" (1/1.15) |
| `Modifier.PoppingPower` | Pierce (×a + b) | Fort "+1", CTA "increases pierce" |
| `Modifier.AbilityCooldown` | Ability cooldown multiplier | Energy Beacon "reduced by 30%" |
| `Modifier.CanPopAllBloons` | Ignore damage immunities | MIB "pop all bloon types" |
| `PriorityLevel` / `ReplacesPriorityLevel` | Modifier conflict resolution (a higher level replaces lower?) | INFERRED, UNKNOWN details |
| `TerminateOnUserUpgrade` | Modifier is removed/re-created when the Village is upgraded | INFERRED |

## Open questions (Village)
1. Do multiple Villages' buffs (discount, drums, beacon) stack? What is the priority-level conflict rule?
2. Exact meaning of Monkey Town's `CashPerPop [1.0,0]`, and whether `MonkeyTownIncomeMultiplier` 0.2 is per Monkey Town or global.
3. Does MIB `CanPopAllBloons` let sharp attacks hit frozen bloons? Does it cover the Foam/Juggernaut/MOABMauler special damage types (which would make them hit everything)?
4. Does Call to Arms' radius grow with MIB/CTA (+25)? Does the CTA modifier stack with Overclock (PriorityLevel 3 vs 4, both `ReplacesPriorityLevel`)?
5. Game tick rate (needed for Energy Beacon DPS).
6. Village discount rounding.
