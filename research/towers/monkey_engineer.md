# Monkey Engineer (`MonkeyEngineer`) — incl. sentries

Sources: `TowerDefinitions/MonkeyEngineer.tower`, `MonkeyEngineerSentry.tower`, `MonkeyEngineerSentryTier4.tower`; matching `.upgrades`; `WeaponDefinitions/MonkeyEngineer*/`; `TowerSpriteUpgradeDefinitions/MonkeyEngineer*.json`. Schema: `_schema_group_b.md`. Wiki: "Sentry Gun (Battles)", "Fast Engineering (Battles)".

## Summary
- Costs $450. Land only. Radius 10. Unlocks at rank 20. Camo: no. Targeting `First`.
- **Nail gun (slot 1):**
  - Interval **0.645 s** (0.445 + 0.2), range 130.
  - Nail: pierce **3**, **Piercing 1**, speed 1050, travels 600.
- **Slots:**
  - 0 `SpawnTurret` (inactive until Sentry Gun).
  - 1 nail gun.
  - 2 Cleansing Foam.
  - 3 Bloon Trap.
  - 4 Overclock ability.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Sentry Gun ($500) | `EnableSlot 0`. Every **10 s** (`StartsOnCooldown`, so the first comes after 10 s) it builds a `MonkeyEngineerSentry` at a random **placeable** spot 20–130 from the Engineer. The sentry lasts **25 s**. <br>Sentry: range 161, interval **0.86 s** (0.66 + 0.2), nail pierce 2, Piercing 1, speed 805, travel 161; no camo; footprint radius 8, `CanBeOverlapped`. The wiki confirms 1 per 10 s. |
| P1T2 Fast Engineering ($350) | Spawn cooldown −5 → **every 5 s** (wiki ✔). |
| P1T3 Cleansing Foam ($550) | Slot 2: every **2.1 s** (1.9 + 0.2) lobs foam to a random on-path point within 130. The puddle lasts **8.2 s**, pierce 30, applies `Foam` status (description: removes camo and regen) + **Foam 1** damage. Foam can only damage **Lead** (every other bloon is immune). `CanSelfTargetCamo`. |
| P1T4 Bloon Trap ($3800) | Slot 3 (1 ammo): places a trap at a random on-path point within 130 (interval 2.8 s while ammo is available). It captures (kills and removes) non-MOAB bloons until **250 RBE** is absorbed. Then it becomes a **click-only cash pickup**: lasts 15 s, pays even if it expires (`GivesCashWhenExpired`), **+10 %** if clicked manually (`BonusMultiplierForManualCollection` 0.1). Collecting it restores the trap. Cash amount: `MoneyRange [0,0]`, so it is computed in code (presumably from the captured bloons' value; UNKNOWN). |
| P2T1 9-inch nails ($450) | Nail pierce +5 → **8**, damage → **Fire** (pops frozen, not lead). |
| P2T2 Larger Service Area ($200) | Nail range and travel +32.5 (→ 162.5). Foam/Trap placement radius +32.5. SpawnTurret `TargetRange` +32.5. **The sentry spawn ring itself (`RandomFire Range` 130) is not changed in the data**, despite the description. |
| P2T3 Sprockets ($550) | Nail cooldown −0.2225 → interval **0.4225 s**. Sentry cooldown −0.33 → interval **0.53 s** (sentries use the parent's upgrade level). |
| P2T4 Overclock ($5200) | Ability slot 4, **cooldown 45 s**: target a tower within 195. For **60 s** it gets attack interval ×0.5 (cooldown and fire delay ×0.5); a Village target instead gets range ×1.25. `PriorityLevel` 3, `ReplacesPriorityLevel`. Can target the Engineer itself (`CanApplyToUserTower`). |

### Tier-4 sentry (`MonkeyEngineerSentryTier4`)
- Defined but its spawn task (SpawnTurret task [1]) is in `DisabledTasks`, and no upgrade in the data enables it.
- If used: lifetime 37.5 s, footprint 12, interval 0.43 s (0.33 + 0.1), Sprockets −0.27 → 0.16 s, pierce 2, Piercing 1.
- Whether it appears in v6.24: **UNKNOWN**.

## Base stats — `MonkeyEngineer` (TowerDefinitions/MonkeyEngineer.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 450 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["SpawnTurret.weapon", "NailGun.weapon"] |
| ActiveWeaponSlots | [false, true] |
| Description | "Uses a powerful nail gun, and builds traps, sentries, and enhancers." |
| PlacementH | 0.0 |
| PlacementRadius | 10.0 |
| PlacementW | 0.0 |
| RankToUnlock | 20 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| TypeName | "MonkeyEngineer" |
| UseRadiusPlacement | true |

## Weapon files (WeaponDefinitions/MonkeyEngineer/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `BloonTrap.weapon` — range 130, interval 2.8s (cd 2.6 + delay 0.2); TotalAmmo=1<br>RandomFire[r=130, onPath, minR=0] → {RBEProj[pierce=∞, maxRBE=250, coll=Once, persistsAcrossRounds] → {Status:MultiLayerDamage[kill=True]; TrapBloon[RemovesBloon=true]; (on-expire)Collectable[$=[0, 0], mult=1, Duration=15, CollectionRadius=50, ClickOnly=true, GivesCashWhenExpired=true, BonusMultiplierForManualCollection=0.1] → {RestoreAmmo[SlotIndex=3, Amount=1]}}}
- `CleansingFoam.weapon` — range 5, interval 2.1s (cd 1.9 + delay 0.2); CanSelfTargetCamo=true<br>RandomFire[r=130, onPath] → {Proj[pierce=∞, spd=115, coll=None, persistsAcrossRounds] → {Proj[pierce=30, life=8.2s, coll=Continual, persistsAcrossRounds] → {Status:Foam[layers=∞]; **Foam 1**}}}
- `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2)<br>Proj[pierce=3, spd=1050, dist=600, coll=Once] → {**Piercing 1**}
- `Overclock.weapon` — range 195, interval 45s (cd 45 + delay 0); ManuallyFired=true<br>OverclockTask → {TowerModifier[Range=20, Duration=60, PriorityLevel=3, ApplyToUserTower=false, CanApplyToUserTower=true, mods={"Cooldown":[0.5,0],"FireDelay":[0.5,0]}]; TowerModifier[Range=20, Duration=60, PriorityLevel=3, ApplyToUserTower=false, CanApplyToUserTower=true, filter={"Include":{"TowerType":["MonkeyVillage"]}}, mods={"TargetRange":[1.25,0]}]}
- `SpawnTurret.weapon` — range 1, interval 10s (cd 10 + delay 0); StartsOnCooldown=true<br>RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}

## Upgrades (UpgradeDefinitions/MonkeyEngineer.upgrades; prices & gateways from TowerDefinitions/MonkeyEngineer.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Sentry Gun | 500 | 500 | 125 | 15 | Creates temporary sentry guns and deploys them nearby. |
| 1 | 2 | Fast Engineering | 350 | 850 | 0 | 0 | Increases build speed produces sentry guns more often. |
| 1 | 3 | Cleansing Foam | 550 | 1400 | 270 | 45 | Sprays foam that removes camo and regen, and pops leads. |
| 1 | 4 | Bloon Trap | 3800 | 5200 | 675 | 75 | Trap captures bloons until full; can be emptied for cash. |
| 2 | 1 | 9-inch nails | 450 | 450 | 0 | 0 | Massive nails pop 8 bloons at once, including frozen bloons |
| 2 | 2 | Larger Service Area | 200 | 650 | 0 | 0 | Shoot further and deploy sentries in a larger area. |
| 2 | 3 | Sprockets | 550 | 1200 | 0 | 0 | Increases sentry fire rate appreciably. |
| 2 | 4 | Overclock | 5200 | 6400 | 0 | 0 | Ability: target tower becomes super powered for 60 seconds. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Sentry Gun**: `{"TowerUpgrade":{"EnableSlot":0}}`
- **Fast Engineering**: `{"WeaponUpgrade":{"SlotIndex":0,"Adjust":{"CooldownTime":-5.0}}}`
- **Cleansing Foam**: `{"TowerUpgrade":{"Weapons":{"2":"CleansingFoam.weapon"}}}`
- **Bloon Trap**: `{"TowerUpgrade":{"Weapons":{"3":"BloonTrap.weapon"}}}`
- **9-inch nails**: `{"WeaponUpgrades":[{"SlotIndex":1,"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":5},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Fire"}]}]}`
- **Larger Service Area**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"TargetRange":32.5},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","Movement":{"Type":"Forward","CutOffDistance":32.5}}]},{"SlotIndex":1,"Adjust":{"TargetRange":32.5},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","Movement":{"Type":"Forward","CutOffDistance":32.5}}]},{"SlotIndex":2,"Adjust":{"TargetRange":32.5},"TaskUpgrade":[{"Operation":"SelectByType","Type":"RandomFire"},{"Operation":"Adjust","Range":32.5}]},{"SlotIndex":3,"Adjust":{"TargetRange":32.5},"TaskUpgrade":[{"Operation":"SelectByType","Type":"RandomFire"},{"Operation":"Adjust","Range":32.5}]}]}`
- **Sprockets**: `{"WeaponUpgrade":{"SlotIndex":1,"Adjust":{"CooldownTime":-0.2225}}}`
- **Overclock**: `{"TowerUpgrade":{"Weapons":{"4":"Overclock.weapon"}}}`

## Sentry production per combination (generated)

Sentries are created by slot 0 `SpawnTurret.weapon` (inactive until Sentry Gun enables slot 0). `CreateTower` uses `UseParentTowerUpgradeLevel: true`, so the sentry is built with the parent's upgrade counters and its own `.upgrades` file (only Sprockets changes anything). Task [1] (Tier-4 red sentry) is in `DisabledTasks` and no upgrade in the data enables it.

| Combo | Spawn every (s) | Spawn ring (min–max r) | Sentry lifetime (s) | Sentry gun interval (s) | Sentry pierce | Sentry range | Sentry dmg/s ideal | Nail gun interval (s) | Nail pierce / type | Nail range |
|---|---|---|---|---|---|---|---|---|---|---|
| 0/0 | – (slot inactive) | 20–130 | – | – | – | – | – | 0.645 | 3 Piercing | 130 |
| 0/1 | – (slot inactive) | 20–130 | – | – | – | – | – | 0.645 | 8 Fire | 130 |
| 0/2 | – (slot inactive) | 20–130 | – | – | – | – | – | 0.645 | 8 Fire | 162.5 |
| 0/3 | – (slot inactive) | 20–130 | – | – | – | – | – | 0.4225 | 8 Fire | 162.5 |
| 0/4 | – (slot inactive) | 20–130 | – | – | – | – | – | 0.4225 | 8 Fire | 162.5 |
| 1/0 | 10 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 3 Piercing | 130 |
| 1/1 | 10 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 130 |
| 1/2 | 10 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 162.5 |
| 1/3 | 10 | 20–130 | 25 | 0.53 | 2 | 161 | Piercing 3.7736/s | 0.4225 | 8 Fire | 162.5 |
| 1/4 | 10 | 20–130 | 25 | 0.53 | 2 | 161 | Piercing 3.7736/s | 0.4225 | 8 Fire | 162.5 |
| 2/0 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 3 Piercing | 130 |
| 2/1 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 130 |
| 2/2 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 162.5 |
| 2/3 | 5 | 20–130 | 25 | 0.53 | 2 | 161 | Piercing 3.7736/s | 0.4225 | 8 Fire | 162.5 |
| 2/4 | 5 | 20–130 | 25 | 0.53 | 2 | 161 | Piercing 3.7736/s | 0.4225 | 8 Fire | 162.5 |
| 3/0 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 3 Piercing | 130 |
| 3/1 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 130 |
| 3/2 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 162.5 |
| 4/0 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 3 Piercing | 130 |
| 4/1 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 130 |
| 4/2 | 5 | 20–130 | 25 | 0.86 | 2 | 161 | Piercing 2.3256/s | 0.645 | 8 Fire | 162.5 |

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/MonkeyEngineer.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 450 | 360 | (inactive slot) 0: `SpawnTurret.weapon` range 1<br>1: `NailGun.weapon` (unchanged from file) | 1: Piercing 4.6512/s |
| 0/1 | 900 | 720 | (inactive slot) 0: `SpawnTurret.weapon` range 1<br>1: `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=600, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 0/2 | 1100 | 880 | (inactive slot) 0: `SpawnTurret.weapon` range 33.5<br>1: `NailGun.weapon` — range 162.5, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 0/3 | 1650 | 1320 | (inactive slot) 0: `SpawnTurret.weapon` range 33.5<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 18.9349/s |
| 0/4 | 6850 | 5480 | (inactive slot) 0: `SpawnTurret.weapon` range 33.5<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**}<br>4: `Overclock.weapon` (unchanged from file) | 1: Fire 18.9349/s |
| 1/0 | 950 | 760 | 0: `SpawnTurret.weapon` (unchanged from file)<br>1: `NailGun.weapon` (unchanged from file) | 1: Piercing 4.6512/s |
| 1/1 | 1400 | 1120 | 0: `SpawnTurret.weapon` (unchanged from file)<br>1: `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=600, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 1/2 | 1600 | 1280 | 0: `SpawnTurret.weapon` — range 33.5, interval 10s (cd 10 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 1/3 | 2150 | 1720 | 0: `SpawnTurret.weapon` — range 33.5, interval 10s (cd 10 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 18.9349/s |
| 1/4 | 7350 | 5880 | 0: `SpawnTurret.weapon` — range 33.5, interval 10s (cd 10 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**}<br>4: `Overclock.weapon` (unchanged from file) | 1: Fire 18.9349/s |
| 2/0 | 1300 | 1040 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` (unchanged from file) | 1: Piercing 4.6512/s |
| 2/1 | 1750 | 1400 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=600, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 2/2 | 1950 | 1560 | 0: `SpawnTurret.weapon` — range 33.5, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 12.4031/s |
| 2/3 | 2500 | 2000 | 0: `SpawnTurret.weapon` — range 33.5, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**} | 1: Fire 18.9349/s |
| 2/4 | 7700 | 6160 | 0: `SpawnTurret.weapon` — range 33.5, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.4225s (cd 0.2225 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**}<br>4: `Overclock.weapon` (unchanged from file) | 1: Fire 18.9349/s |
| 3/0 | 1850 | 1480 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` (unchanged from file)<br>2: `CleansingFoam.weapon` (unchanged from file) | 1: Piercing 4.6512/s<br>2: Foam ∞/attack |
| 3/1 | 2300 | 1840 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=600, coll=Once] → {**Fire 1**}<br>2: `CleansingFoam.weapon` (unchanged from file) | 1: Fire 12.4031/s<br>2: Foam ∞/attack |
| 3/2 | 2500 | 2000 | 0: `SpawnTurret.weapon` — range 33.5, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**}<br>2: `CleansingFoam.weapon` — range 37.5, interval 2.1s (cd 1.9 + delay 0.2); CanSelfTargetCamo=true; RandomFire[r=162.5, onPath] → {Proj[pierce=∞, spd=115, coll=None, persistsAcrossRounds] → {Proj[pierce=30, life=8.2s, coll=Continual, persistsAcrossRounds] → {Status:Foam[layers=∞]; **Foam 1**}}} | 1: Fire 12.4031/s<br>2: Foam ∞/attack |
| 4/0 | 5650 | 4520 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` (unchanged from file)<br>2: `CleansingFoam.weapon` (unchanged from file)<br>3: `BloonTrap.weapon` (unchanged from file) | 1: Piercing 4.6512/s<br>2: Foam ∞/attack |
| 4/1 | 6100 | 4880 | 0: `SpawnTurret.weapon` — range 1, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 130, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=600, coll=Once] → {**Fire 1**}<br>2: `CleansingFoam.weapon` (unchanged from file)<br>3: `BloonTrap.weapon` (unchanged from file) | 1: Fire 12.4031/s<br>2: Foam ∞/attack |
| 4/2 | 6300 | 5040 | 0: `SpawnTurret.weapon` — range 33.5, interval 5s (cd 5 + delay 0); StartsOnCooldown=true; RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentry life=25s]}; (DISABLED)RandomFire[r=130, onPlaceable, minR=20] → {CreateTower[MonkeyEngineerSentryTier4 life=37.5s]}<br>1: `NailGun.weapon` — range 162.5, interval 0.645s (cd 0.445 + delay 0.2); Proj[pierce=8, spd=1050, dist=632.5, coll=Once] → {**Fire 1**}<br>2: `CleansingFoam.weapon` — range 37.5, interval 2.1s (cd 1.9 + delay 0.2); CanSelfTargetCamo=true; RandomFire[r=162.5, onPath] → {Proj[pierce=∞, spd=115, coll=None, persistsAcrossRounds] → {Proj[pierce=30, life=8.2s, coll=Continual, persistsAcrossRounds] → {Status:Foam[layers=∞]; **Foam 1**}}}<br>3: `BloonTrap.weapon` — range 162.5, interval 2.8s (cd 2.6 + delay 0.2); TotalAmmo=1; RandomFire[r=162.5, onPath, minR=0] → {RBEProj[pierce=∞, maxRBE=250, coll=Once, persistsAcrossRounds] → {Status:MultiLayerDamage[kill=True]; TrapBloon[RemovesBloon=true]; (on-expire)Collectable[$=[0, 0], mult=1, Duration=15, CollectionRadius=50, ClickOnly=true, GivesCashWhenExpired=true, BonusMultiplierForManualCollection=0.1] → {RestoreAmmo[SlotIndex=3, Amount=1]}}} | 1: Fire 12.4031/s<br>2: Foam ∞/attack |

---
# Sub-tower `MonkeyEngineerSentry`

Spawned by the Engineer's `SpawnTurret` (`CreateTower`, lifetime 25 s, `UseParentTowerUpgradeLevel`). It reuses the parent's upgrade names; only **Sprockets** changes it (cooldown −0.33). Cost 0; cannot be bought directly.

## Base stats — `MonkeyEngineerSentry` (TowerDefinitions/MonkeyEngineerSentry.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 0 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanBeOverlapped | true |
| CanTargetCamo | false |
| DefaultWeapons | ["SentryGun.weapon", "SentryLegs.weapon"] |
| ActiveWeaponSlots | [true, true] |
| Description | "Shoots a single dart that pops a single bloon." |
| PlacementH | 0.0 |
| PlacementRadius | 8.0 |
| PlacementW | 0.0 |
| RankToUnlock | 1 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| TypeName | "MonkeyEngineerSentry" |
| UseRadiusPlacement | true |

## Weapon files (WeaponDefinitions/MonkeyEngineerSentry/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `SentryGun.weapon` — range 161, interval 0.86s (cd 0.66 + delay 0.2)<br>Proj[pierce=2, spd=805, dist=161, coll=Once] → {**Piercing 1**}
- `SentryLegs.weapon` — range 100, interval 0s (cd 0 + delay 0); MaxShots=1<br>

### Upgrades file UpgradeDefinitions/MonkeyEngineerSentry.upgrades

- **Sentry Gun**: `{"TowerUpgrade":{}}`
- **Fast Engineering**: `{"TowerUpgrade":{}}`
- **Cleansing Foam**: `{"TowerUpgrade":{}}`
- **Bloon Trap**: `{"TowerUpgrade":{}}`
- **9-inch nails**: `{"TowerUpgrade":{}}`
- **Larger Service Area**: `{"TowerUpgrade":{}}`
- **Sprockets**: `{"WeaponUpgrade":{"SlotIndex":0,"Adjust":{"CooldownTime":-0.33}}}`
- **Overclock**: `{"TowerUpgrade":{}}`

---
# Sub-tower `MonkeyEngineerSentryTier4`

Red "tier 4" sentry (lifetime 37.5 s in the spawner task). The spawner task that creates it is **disabled** in `SpawnTurret.weapon` (`DisabledTasks [1]`) and no upgrade re-enables it. Possibly unused in 6.24 (UNKNOWN). Sprockets: cooldown −0.27.

## Base stats — `MonkeyEngineerSentryTier4` (TowerDefinitions/MonkeyEngineerSentryTier4.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 0 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["SentryGunTier4.weapon", "SentryLegs.weapon"] |
| ActiveWeaponSlots | [true, true] |
| Description | "Shoots a single dart that pops a single bloon." |
| PlacementH | 0.0 |
| PlacementRadius | 12.0 |
| PlacementW | 0.0 |
| RankToUnlock | 1 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| TypeName | "MonkeyEngineerSentryTier4" |
| UseRadiusPlacement | true |

## Weapon files (WeaponDefinitions/MonkeyEngineerSentryTier4/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `SentryGunTier4.weapon` — range 161, interval 0.43s (cd 0.33 + delay 0.1)<br>Proj[pierce=2, spd=805, dist=161, coll=Once] → {**Piercing 1**}
- `SentryLegs.weapon` — range 100, interval 0s (cd 0 + delay 0); MaxShots=1<br>

### Upgrades file UpgradeDefinitions/MonkeyEngineerSentryTier4.upgrades

- **Sentry Gun**: `{"TowerUpgrade":{}}`
- **Fast Engineering**: `{"TowerUpgrade":{}}`
- **Cleansing Foam**: `{"TowerUpgrade":{}}`
- **Bloon Trap**: `{"TowerUpgrade":{}}`
- **9-inch nails**: `{"TowerUpgrade":{}}`
- **Larger Service Area**: `{"TowerUpgrade":{}}`
- **Sprockets**: `{"WeaponUpgrade":{"SlotIndex":0,"Adjust":{"CooldownTime":-0.27}}}`
- **Overclock**: `{"TowerUpgrade":{}}`

## Derived
- **Sentries alive at once** ≈ lifetime ÷ spawn interval: 25/10 = 2.5 (1/x); 25/5 = 5 (2/x+).
  - Sentry ideal dmg/s = 2/0.86 = 2.33 (3.77 with Sprockets).
  - So 2/3 ≈ 5 × 3.77 = 18.9 layers/s from sentries, plus nails 8/0.4225 = 18.9 → **~38 layers/s ideal** (sharp/fire only; no lead).
- **Overclock value:** doubles one tower's attack rate. The buff lasts 60 s and the cooldown is 45 s, so 100 % uptime is possible (re-apply before expiry). Whether re-applying refreshes or stacks is UNKNOWN.

## Open questions (Engineer)
1. Bloon Trap payout formula, and whether a Monkey Farmer can collect it (`ClickOnly` suggests not).
2. Does Larger Service Area enlarge the sentry spawn ring (data says no: only `TargetRange` of the spawner)?
3. Tier-4 red sentry: when is it spawned (if ever) in 6.24?
4. Do sentries benefit from the parent's 9-inch nails? (Sentry upgrade file: no; only Sprockets.)
5. Overclock + Village/CTA stacking (priority levels).
