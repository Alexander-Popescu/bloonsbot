# Mortar Tower (`MortarTower`)

Sources: `TowerDefinitions/MortarTower.tower`, `UpgradeDefinitions/MortarTower.upgrades`, `WeaponDefinitions/MortarTower/*.weapon`, `TowerSpriteUpgradeDefinitions/MortarTower.json`; reticule files `mortar_small_reticule.json` and `mortar_large_reticule.json` (UI). Schema: `_schema_group_b.md`.

## Summary
- Costs $750. Land only. **Rectangular footprint 40×20** (`UseRadiusPlacement` false; `PlacementRadius` 20). Unlocks at rank 17. Camo: no (yes at Signal Flare).
- **Targeting:** `ManualActive` / `TargetsManually`. The player places a target point anywhere (`TargetRange` 100000). The tower fires at it even with no bloons (`CanFireWithNoTargetsAndRoundInProgress`).
- **Attack:**
  - Interval **2.1 s** (cooldown 1.4 + fire delay 0.7).
  - Each shell lands at a random point within **60** of the target (`RandomFire Range`; accuracy).
  - Explodes: AoE radius **86.25**, max **40** bloons, **Explosive 1** + `MultiLayerDamage`. Explosive cannot pop **Black/Zebra**.
  - Placeholder statuses [2] (DoT, tick 2 s for 6 s → Napalm with Burny Stuff) and [3] (→ SignalFlare). [4] `Stun` 1 s is **disabled** and no upgrade enables it.
- **Slots:** 0 shell; 1 Pop and Awe ability (x/4).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Increased Accuracy ($200) | Scatter radius 60 → **30**. |
| P1T2 Bigger Blast ($400) | AoE radius +28.75 → **115**. |
| P1T3 Bloon Buster ($650) | AoE radius **replaced with 98** (smaller than Bigger Blast's 115). Damage +1 → **2** (pops 2 layers). |
| P1T4 The Big One ($7500) | AoE radius **150**, max **100** targets. Damage +3 → **5**, type → **Plasma** (black/zebra). Fire delay −0.3 → interval 1.8 s (1.31 s with Rapid Reload). |
| P2T1 Rapid Reload ($250) | Cooldown −0.49 → interval **1.61 s**. |
| P2T2 Burny Stuff ($750) | Status [2] → **Napalm**: DoT tick every 2 s for 6 s (≈3 extra pops per bloon, INFERRED). MOAB-class immune to Napalm. |
| P2T3 Signal Flare ($550) | Tower **camo detection**. Status [3] → **SignalFlare** (desc: camo bloons hit permanently lose camo). |
| P2T4 Artillery Battery ($8000) | Cooldown → 0, fire delay → 0.52 → interval **0.52 s**. Adds ability **Pop and Awe** (slot 1, **cooldown 45 s**), whole screen, all bloons: <ul><li>Napalm 5 s, tick 1 s, all layers, `IgnoreImmunity` (so MOABs burn too)</li><li>**Plasma 4** + MultiLayerDamage</li><li>**MOABMauler 36** (MOAB-class take 4 + 36 = 40)</li><li>**Stun 5 s** for non-BFB/ZOMG, **2 s** BFB, **0.5 s** ZOMG (all `IgnoreImmunity`)</li></ul>The description "immobilizes and bombards for 5 s" matches. |

## Base stats — `MortarTower` (TowerDefinitions/MortarTower.tower)

| Field | Value |
|---|---|
| TypeName | "MortarTower" |
| Description | "Launches explosive mortar shells to a single targeted spot." |
| BaseCost | 750 |
| RankToUnlock | 17 |
| DefaultWeapons | ["MortarTower.weapon"] |
| TargetingMode | "ManualActive" |
| TargetsManually | true |
| TargetIsWeaponOrigin | true |
| AircraftList | [] |
| CanTargetCamo | false |
| RotatesToTarget | true |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | false |
| PlacementRadius | 20.0 |
| PlacementW | 40.0 |
| PlacementH | 20.0 |
| UseDefaultRangeCircle | true |
| DontResetAnimation | false |

## Weapon files (WeaponDefinitions/MortarTower/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `MortarTower.weapon` — range 100000, interval 2.1s (cd 1.4 + delay 0.7)<br>RandomFire[r=60] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}}
- `PopAndAwe.weapon` — range 1000, interval 45s (cd 45 + delay 0); ManuallyFired=true<br>AoE[r=1000, max=∞] → {Status:Napalm[dur=5, tick=1, layers=∞, ignoreImmunity=True]; **Plasma 4**; Status:MultiLayerDamage; **MOABMauler 36**; Status:Stun[dur=5, ignoreImmunity=True, filter={"Exclude":{"BloonType":["BFB","ZOMG"]}}]; Status:Stun[dur=2, ignoreImmunity=True, filter={"Include":{"BloonType":["BFB"]}}]; Status:Stun[dur=0.5, ignoreImmunity=True, filter={"Include":{"BloonType":["ZOMG"]}}]}

## Upgrades (UpgradeDefinitions/MortarTower.upgrades; prices & gateways from TowerDefinitions/MortarTower.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Increased Accuracy | 200 | 200 | 65 | 10 | Makes your mortar shots more accurate. |
| 1 | 2 | Bigger Blast | 400 | 600 | 0 | 0 | Heavy ordinance delivers a bigger explosion radius. |
| 1 | 3 | Bloon Buster | 650 | 1250 | 195 | 35 | Smash through 2 layers of bloons at once! |
| 1 | 4 | The Big One | 7500 | 8750 | 480 | 60 | Devastating explosions each pop 5 layers of bloon. |
| 2 | 1 | Rapid Reload | 250 | 250 | 0 | 0 | Increase the attack speed of the Mortar. |
| 2 | 2 | Burny Stuff | 750 | 1000 | 0 | 0 | Pops additional bloons 2 seconds after impact. |
| 2 | 3 | Signal Flare | 550 | 1550 | 0 | 0 | Camo Bloons popped by flares permanently lose their camo. |
| 2 | 4 | Artillery Battery | 8000 | 9550 | 0 | 0 | Ability: immobilizes and bombards the entire screen for 5 seconds. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Increased Accuracy**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"RandomFire"},{"Operation":"Replace","Range":30}]}}`
- **Bigger Blast**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Adjust","Range":28.75},{"Operation":"SelectByType","Type":"Effect"},{"Operation":"Replace","Scale":1.15}]}}`
- **Bloon Buster**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Replace","Range":98},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Adjust","Amount":1},{"Operation":"SelectByType","Type":"Effect"},{"Operation":"Replace","Scale":1.2}]}}`
- **The Big One**: `{"WeaponUpgrade":{"Adjust":{"FireDelayTime":-0.3},"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Replace","MaxTargets":100,"Range":150},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Adjust","Amount":3},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Plasma"},{"Operation":"SelectByType","Type":"Effect"},{"Operation":"Replace","Scale":1.455}]}}`
- **Rapid Reload**: `{"WeaponUpgrade":{"Adjust":{"CooldownTime":-0.49}}}`
- **Burny Stuff**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0,2]},{"Operation":"Replace","Status":"Napalm"}]}}`
- **Signal Flare**: `{"TowerUpgrade":{"Replace":{"CanTargetCamo":true}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0,3]},{"Operation":"Replace","Status":"SignalFlare"}]}}`
- **Artillery Battery**: `{"WeaponUpgrade":{"Replace":{"CooldownTime":0,"FireDelayTime":0.52}},"TowerUpgrade":{"Replace":{"DontResetAnimation":true},"Weapons":{"1":"PopAndAwe.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/MortarTower.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 750 | 600 | 0: `MortarTower.weapon` (unchanged from file) | 0: Explosive 19.0476/s |
| 0/1 | 1000 | 800 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=60] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 0/2 | 1750 | 1400 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=60] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 0/3 | 2300 | 1840 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=60] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>tower fields changed: {"CanTargetCamo":true} | 0: Explosive 24.8447/s |
| 0/4 | 10300 | 8240 | 0: `MortarTower.weapon` — range 100000, interval 0.52s (cd 0 + delay 0.52); RandomFire[r=60] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>1: `PopAndAwe.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"DontResetAnimation":true} | 0: Explosive 76.9231/s<br>1: Plasma ∞/attack, MOABMauler ∞/attack |
| 1/0 | 950 | 760 | 0: `MortarTower.weapon` — range 100000, interval 2.1s (cd 1.4 + delay 0.7); RandomFire[r=30] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 19.0476/s |
| 1/1 | 1200 | 960 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 1/2 | 1950 | 1560 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 1/3 | 2500 | 2000 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>tower fields changed: {"CanTargetCamo":true} | 0: Explosive 24.8447/s |
| 1/4 | 10500 | 8400 | 0: `MortarTower.weapon` — range 100000, interval 0.52s (cd 0 + delay 0.52); RandomFire[r=30] → {AoE[r=86.25, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>1: `PopAndAwe.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"DontResetAnimation":true} | 0: Explosive 76.9231/s<br>1: Plasma ∞/attack, MOABMauler ∞/attack |
| 2/0 | 1350 | 1080 | 0: `MortarTower.weapon` — range 100000, interval 2.1s (cd 1.4 + delay 0.7); RandomFire[r=30] → {AoE[r=115, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 19.0476/s |
| 2/1 | 1600 | 1280 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=115, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 2/2 | 2350 | 1880 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=115, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 24.8447/s |
| 2/3 | 2900 | 2320 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=115, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>tower fields changed: {"CanTargetCamo":true} | 0: Explosive 24.8447/s |
| 2/4 | 10900 | 8720 | 0: `MortarTower.weapon` — range 100000, interval 0.52s (cd 0 + delay 0.52); RandomFire[r=30] → {AoE[r=115, max=40] → {**Explosive 1**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:SignalFlare; (DISABLED)Status:Stun[dur=1, layers=∞]}}<br>1: `PopAndAwe.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true,"DontResetAnimation":true} | 0: Explosive 76.9231/s<br>1: Plasma ∞/attack, MOABMauler ∞/attack |
| 3/0 | 2000 | 1600 | 0: `MortarTower.weapon` — range 100000, interval 2.1s (cd 1.4 + delay 0.7); RandomFire[r=30] → {AoE[r=98, max=40] → {**Explosive 2**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 38.0952/s |
| 3/1 | 2250 | 1800 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=98, max=40] → {**Explosive 2**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 49.6894/s |
| 3/2 | 3000 | 2400 | 0: `MortarTower.weapon` — range 100000, interval 1.61s (cd 0.91 + delay 0.7); RandomFire[r=30] → {AoE[r=98, max=40] → {**Explosive 2**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Explosive 49.6894/s |
| 4/0 | 9500 | 7600 | 0: `MortarTower.weapon` — range 100000, interval 1.8s (cd 1.4 + delay 0.4); RandomFire[r=30] → {AoE[r=150, max=100] → {**Plasma 5**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Plasma 277.7778/s |
| 4/1 | 9750 | 7800 | 0: `MortarTower.weapon` — range 100000, interval 1.31s (cd 0.91 + delay 0.4); RandomFire[r=30] → {AoE[r=150, max=100] → {**Plasma 5**; Status:MultiLayerDamage; Status:(empty)[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Plasma 381.6794/s |
| 4/2 | 10500 | 8400 | 0: `MortarTower.weapon` — range 100000, interval 1.31s (cd 0.91 + delay 0.4); RandomFire[r=30] → {AoE[r=150, max=100] → {**Plasma 5**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]; Status:(empty); (DISABLED)Status:Stun[dur=1, layers=∞]}} | 0: Plasma 381.6794/s |

## Derived
- **Ideal layers/s** = MaxTargets × damage ÷ interval: 0/0 19, 0/4 76.9, 4/0 277.8, 4/2 381.7.
  - Real values are much lower unless 40/100 bloons sit inside the blast. The scatter radius (60/30) also matters: the blast centre is uniformly random within the scatter circle (INFERRED).
- The bot must **choose the target point** for this tower (manual targeting).

## Open questions (Mortar)
1. Shell flight time (fire delay 0.7 s = wind-up; is there additional flight time?).
2. Napalm damage per tick (1 layer assumed) and whether `MultiLayerDamage` carries over.
3. SignalFlare: does it decamo only bloons popped by the flare, or every bloon hit?
4. Pop and Awe Napalm `IgnoreImmunity`: does it really burn MOAB-class?
5. Scatter distribution (uniform in disc vs other).
