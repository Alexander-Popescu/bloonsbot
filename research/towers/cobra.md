# COBRA (`CobraMonkey`)

Sources: `TowerDefinitions/CobraMonkey.tower`, `UpgradeDefinitions/CobraMonkey.upgrades`, `WeaponDefinitions/CobraMonkey/*.weapon`, `TowerSpriteUpgradeDefinitions/CobraMonkey.json`. Schema: `_schema_group_b.md`. Wiki: "Wired Funds", "Attrition", "Misdirection", "Monkey Stim" (multiplatform).

## Summary
- Costs $425. Land only. Radius 8. Unlocks at rank 3. Camo: no. Targeting `First`. Range 140.
- **Attack (slot 0):**
  - Interval **1.2346 s**. Instant hit with no projectile ("never misses"): **Piercing 2** + `MultiLayerDamage`, i.e. 2 layers on one bloon. Cannot pop lead or frozen.
- Mostly a **utility/economy/sabotage** tower. Several effects are hard-coded tasks (`BloonAdjustment`, `BoostReducer`, `PlayerDamage`, `TransferGame`); only their parameters are in the data.
- `UpgradeGateway` path 1 tier 1 = `{Rank 0, XP 5000}` (the only non-zero gateway).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Wired Funds ($400) | Slot 2: at each **round start**, an auto-collected cash pickup of **$70 + $1 per round** (`MoneyRangeIncreasePerRound` [1,1]). The wiki: $72 at the start of round 2, $73 at round 3… (so $70 + round number). `RemainingAmmo` 0 → nothing on the round it is bought (INFERRED). |
| P1T2 Bloon Adjustment ($650) | Slot 6 `BloonAdjustment` (fires once; passive). Description: every 5th neutral bloon on the opponent's side randomly gets regen, camo or +1 rank (max Ceramic). |
| P1T3 Monkey Stim ($400) | Slot 3 `BoostReducer` **Tower −5 s**. Description: tower-power cooldown −5 s (min 15 s). Wiki: applied once when bought, per COBRA. |
| P1T4 Offensive Push ($1750) | Slot 4 `BoostReducer` **BloonRound 1**: the next bloon-send tier unlocks 1 round earlier. Also adds a second gun (slot 1) with `FiresWeaponsInSequence`. |
| P2T1 Double Tap ($325) | Second gun in slot 1; both guns' cooldown → **0.5556 s**; `FiresWeaponsInSequence` true. Description: "Doubles COBRA's attack speed". |
| P2T2 Attrition ($400) | Slot 5 `CobraMonkeyLifeVampire`: every **15 s** (starts on cooldown), up to **3 times per round** (3 ammo, reloads at round start): the opponent loses **2 lives** (`PlayerDamage` 2, never below 1 — `MinHealth` 1). You get a **+2 lives** pickup (auto, `LimitHealth`) and a **$50** pickup (auto). The wiki says the $50 is only given if the opponent has ≤ 2 lives; the data lists both pickups under the task without a condition. |
| P2T3 Finish Him! ($400) | Slot 3 `BoostReducer` **Bloon −10 s** (bloon-power cooldown −10 s, min 10 s). **Removes the second gun** (slot 1 "") and sets `FiresWeaponsInSequence` false: x/3 and x/4 have one gun at 0.5556 s. |
| P2T4 Misdirection ($3500) | Ability slot 7 (starts on cooldown, **15 s**). Instantly sends the **strongest** non-ZOMG bloon within 140 (camo included) to the opponent. The cooldown after use depends on the bloon: **5 s** Red…Rainbow/Lead, **15 s** Ceramic, **30 s** MOAB, **60 s** BFB. Wiki says Ceramic 10 s — **discrepancy; data = 15**. |

## Base stats — `CobraMonkey` (TowerDefinitions/CobraMonkey.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 425 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["CobraMonkey.weapon"] |
| Description | "Covert Ops Battles Response Agent. Enhances your abilities and hinders your opponents. The ultimate utility weapon for BTD Battles." |
| PlacementH | 0.0 |
| PlacementRadius | 8.0 |
| PlacementW | 0.0 |
| RankToUnlock | 3 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| PlayAllAnimationsOnFire | true |
| TypeName | "CobraMonkey" |
| FiresWeaponsInSequence | false |
| FiringSequence | [[0, 1], [2], [3], [4], [5], [6], [7]] |
| UseRadiusPlacement | true |
| UseDefaultRangeCircle | false |
| NewTower | false |

## Weapon files (WeaponDefinitions/CobraMonkey/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `CobraMonkey.weapon` — range 140, interval 1.2346s (cd 1.2346 + delay 0)<br>**Piercing 2**; Status:MultiLayerDamage
- `CobraMonkeyBloonAdjustment.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1<br>BloonAdjustment
- `CobraMonkeyBloonRoundReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1<br>BoostReducer[Boost="BloonRound", Amount=1]
- `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1<br>BoostReducer[Boost="Tower", Amount=0]
- `CobraMonkeyLifeVampire.weapon` — range 1, interval 15s (cd 15 + delay 0); TotalAmmo=3, StartsOnCooldown=true, ReloadOnRoundStart=true<br>PlayerDamage[Amount=2, MinHealth=1] → {Collectable[lives=[2, 2], Duration=10, CollectionRadius=50, AutoCollect=true, LimitHealth=true]; Collectable[$=[50, 50], mult=1, Duration=15, CollectionRadius=50, AutoCollect=true]}
- `CobraMonkeyMisdirection.weapon` — range 140, interval 15s (cd 15 + delay 0); ManuallyFired=true, StartsOnCooldown=true, CanSelfTargetCamo=true, TargetsIndependently=true, SelfTargetMode="Strong", filter={"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB"]}}<br>AoE[r=140, max=1] → {TransferGame[CooldownTimes={"Red":5,"Blue":5,"Green":5,"Yellow":5,"Pink":5,"Black":5,"White":5,"Lead":5,"Zebra":5,"Rainbow":5,"Ceramic":15,"MOAB":30,"BFB":60}]}
- `CobraMonkeyWiredFunds.weapon` — range 1, interval 0s (cd 0 + delay 0); TotalAmmo=1, AllowFiringOnlyOnRoundStart=true<br>Collectable[$=[70, 70], mult=1, Duration=15, CollectionRadius=50, AutoCollect=true, MoneyRangeIncreasePerRound=[1, 1]]

## Upgrades (UpgradeDefinitions/CobraMonkey.upgrades; prices & gateways from TowerDefinitions/CobraMonkey.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Wired Funds | 400 | 400 | 0 | 5000 | You gain +70 extra money per round. |
| 1 | 2 | Bloon Adjustment | 650 | 1050 | 0 | 0 | Every 5th neutral Bloon on opponent's side is randomly given regen, camo or +1 rank. (Max Ceramic) |
| 1 | 3 | Monkey Stim | 400 | 1450 | 0 | 0 | Decrease Tower Power cooldown by 5 seconds (min 15 seconds). |
| 1 | 4 | Offensive Push | 1750 | 3200 | 0 | 0 | Next tier of Bloons becomes available to send 1 round earlier than normal. |
| 2 | 1 | Double Tap | 325 | 325 | 0 | 0 | Doubles COBRA's attack speed. |
| 2 | 2 | Attrition | 400 | 725 | 0 | 0 | Every 15 seconds either: steal 2 lives from opponent (assault mode) or add 2 lives (defend mode) |
| 2 | 3 | Finish Him! | 400 | 1125 | 0 | 0 | Decrease Bloon Power cooldown by 10 seconds (min 10 seconds). |
| 2 | 4 | Misdirection | 3500 | 4625 | 0 | 0 | Moves highest Bloon in range to your opponent. Cooldown varies based on Bloon type. (Max BFB). |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Wired Funds**: `{"TowerUpgrade":{"Weapons":{"2":"CobraMonkeyWiredFunds.weapon"}},"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[0,2],"DefaultSprite":"Cobra_Attrition_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[0,2],"DefaultSprite":"Cobra_Attrition_Left.json"}}]}`
- **Bloon Adjustment**: `{"TowerUpgrades":[{"Weapons":{"6":"CobraMonkeyBloonAdjustment.weapon"}},{"RequiresMinUpgradeCounters":[0,1],"Weapons":{"1":"CobraMonkey.weapon"},"Replace":{"FiresWeaponsInSequence":true}},{"RequiresMinUpgradeCounters":[0,3],"Weapons":{"1":""},"Replace":{"FiresWeaponsInSequence":false}}],"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[0,1],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[0,1],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Left.json"}},{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[0,3],"DefaultSprite":""}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[0,3],"DefaultSprite":""}}]}`
- **Monkey Stim**: `{"TowerUpgrade":{"Weapons":{"3":"CobraMonkeyBoostReducer.weapon"}},"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[0,1],"DefaultSprite":"Cobra_DoubleTap_MonkeyStim_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[0,1],"DefaultSprite":"Cobra_DoubleTap_MonkeyStim_Left.json"}},{"SlotIndices":[3],"TaskUpgrade":[{"Operation":"SelectByType","Type":"BoostReducer"},{"Operation":"Replace","Boost":"Tower","Amount":5}]}]}`
- **Offensive Push**: `{"TowerUpgrade":{"Weapons":{"1":"CobraMonkey.weapon","4":"CobraMonkeyBloonRoundReducer.weapon"},"Replace":{"FiresWeaponsInSequence":true}},"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"DefaultSprite":"Cobra_OffensivePush_Right.json"}},{"SlotIndices":[1],"Replace":{"DefaultSprite":"Cobra_OffensivePush_Left.json"}}]}`
- **Double Tap**: `{"TowerUpgrades":[{"Weapons":{"1":"CobraMonkey.weapon"},"Replace":{"FiresWeaponsInSequence":true}}],"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"CooldownTime":0.555555,"DefaultSprite":"Cobra_DoubleTap_Right.json"}},{"SlotIndices":[1],"Replace":{"CooldownTime":0.555555,"DefaultSprite":"Cobra_DoubleTap_Left.json"}},{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[2,0],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[2,0],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Left.json"}},{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[3,0],"DefaultSprite":"Cobra_DoubleTap_MonkeyStim_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[3,0],"DefaultSprite":"Cobra_DoubleTap_MonkeyStim_Left.json"}},{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[4,0],"DefaultSprite":"Cobra_OffensivePush_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[4,0],"DefaultSprite":"Cobra_OffensivePush_Left.json"}}]}`
- **Attrition**: `{"TowerUpgrade":{"Weapons":{"5":"CobraMonkeyLifeVampire.weapon"}},"WeaponUpgrades":[{"SlotIndices":[0],"Replace":{"DefaultSprite":"Cobra_Attrition_Right.json"}},{"SlotIndices":[1],"Replace":{"DefaultSprite":"Cobra_Attrition_Left.json"}},{"SlotIndices":[0],"Replace":{"RequiresMinUpgradeCounters":[2,0],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Right.json"}},{"SlotIndices":[1],"Replace":{"RequiresMinUpgradeCounters":[2,0],"DefaultSprite":"Cobra_DoubleTap_BloonAdjustment_Left.json"}}]}`
- **Finish Him!**: `{"TowerUpgrade":{"Weapons":{"1":"","3":"CobraMonkeyBoostReducer.weapon"},"Replace":{"FiresWeaponsInSequence":false}},"WeaponUpgrades":[{"SlotIndices":[3],"TaskUpgrade":[{"Operation":"SelectByType","Type":"BoostReducer"},{"Operation":"Replace","Boost":"Bloon","Amount":10}]},{"SlotIndices":[0],"Replace":{"DefaultSprite":""}},{"SlotIndices":[1],"Replace":{"DefaultSprite":""}}]}`
- **Misdirection**: `{"TowerUpgrade":{"Weapons":{"7":"CobraMonkeyMisdirection.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/CobraMonkey.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 425 | 340 | 0: `CobraMonkey.weapon` (unchanged from file) | 0: Piercing 1.62/s |
| 0/1 | 750 | 600 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 0/2 | 1150 | 920 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 0/3 | 1550 | 1240 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 0/4 | 5050 | 4040 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>7: `CobraMonkeyMisdirection.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 1/0 | 825 | 660 | 0: `CobraMonkey.weapon` (unchanged from file)<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file) | 0: Piercing 1.62/s |
| 1/1 | 1150 | 920 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 1/2 | 1550 | 1240 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 1/3 | 1950 | 1560 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 1/4 | 5450 | 4360 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>7: `CobraMonkeyMisdirection.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 2/0 | 1475 | 1180 | 0: `CobraMonkey.weapon` (unchanged from file)<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file) | 0: Piercing 1.62/s |
| 2/1 | 1800 | 1440 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 2/2 | 2200 | 1760 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 2/3 | 2600 | 2080 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 2/4 | 6100 | 4880 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Bloon", Amount=10]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>7: `CobraMonkeyMisdirection.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":false} | 0: Piercing 3.6/s |
| 3/0 | 1875 | 1500 | 0: `CobraMonkey.weapon` (unchanged from file)<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file) | 0: Piercing 1.62/s |
| 3/1 | 2200 | 1760 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 3/2 | 2600 | 2080 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 4/0 | 3625 | 2900 | 0: `CobraMonkey.weapon` — range 140, interval 1.2346s (cd 1.2346 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 1.2346s (cd 1.2346 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>4: `CobraMonkeyBloonRoundReducer.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 1.62/s<br>1: Piercing 1.62/s |
| 4/1 | 3950 | 3160 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>4: `CobraMonkeyBloonRoundReducer.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |
| 4/2 | 4350 | 3480 | 0: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>1: `CobraMonkey.weapon` — range 140, interval 0.5556s (cd 0.5556 + delay 0); **Piercing 2**; Status:MultiLayerDamage<br>2: `CobraMonkeyWiredFunds.weapon` (unchanged from file)<br>3: `CobraMonkeyBoostReducer.weapon` — range 1, interval 0s (cd 0 + delay 0); MaxShots=1; BoostReducer[Boost="Tower", Amount=5]<br>4: `CobraMonkeyBloonRoundReducer.weapon` (unchanged from file)<br>5: `CobraMonkeyLifeVampire.weapon` (unchanged from file)<br>6: `CobraMonkeyBloonAdjustment.weapon` (unchanged from file)<br>tower fields changed: {"FiresWeaponsInSequence":true} | 0: Piercing 3.6/s<br>1: Piercing 3.6/s |

## Derived
- **Wired Funds payback:** a $825 COBRA (1/0) earns $70 + r per round, so ~10 rounds to repay from round ~5.
- **Attrition:** up to 6 opponent lives per round (3 × 2), plus up to 6 own lives and up to $150.
- **Gun DPS:**
  - Base 2/1.2346 = 1.62 layers/s.
  - Two guns at 0.5556 s = 7.2/s if both fire independently. If "in sequence" means they alternate as one stream, 3.6/s. UNKNOWN.

## Open questions (COBRA)
1. `FiresWeaponsInSequence` / `FiringSequence [[0,1],…]`: do the two guns fire alternately or together?
2. Attrition: conditions for the $50 and lives pickups; does stealing require the opponent to have > 2 lives?
3. Bloon Adjustment, Offensive Push and the BoostReducers are hard-coded effects; exact rules (e.g. "every 5th neutral bloon") come from descriptions only.
4. Misdirection: does the bloon go to the opponent's natural lane? (Wiki research note.) Ceramic cooldown 15 (data) vs 10 (wiki).
5. Does Monkey Stim / Finish Him! stack across several COBRAs (wiki implies per COBRA), and are they reapplied on sell/rebuy?
6. Meaning of `UpgradeGateway` XP 5000 on Wired Funds.
