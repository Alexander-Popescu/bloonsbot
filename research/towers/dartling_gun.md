# Dartling Gun (`DartlingGun`)

Sources: `TowerDefinitions/DartlingGun.tower`, `UpgradeDefinitions/DartlingGun.upgrades`, `WeaponDefinitions/DartlingGun/*.weapon`, `TowerSpriteUpgradeDefinitions/DartlingGun.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $750. Land only. Radius 12. Unlocks at rank 18. **Camo: yes** (`CanTargetCamo` true at base).
- **Targeting:** `ManualPassive` — fires toward the player's pointer/tap position (description "at any position you tap"). It fires whenever a round is in progress, even with no target. The bot must steer the aim point.
- **Attack (slot 0):**
  - Interval **0.2 s**. One dart: pierce 1, **Piercing 1**, speed 875, travels 1250.
  - Random spread cone **23°** (`SpreadAngle`; INFERRED as total or half-angle — UNKNOWN).
  - Slot 1 `Tripod.weapon` is cosmetic.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Focused Firing ($250) | Spread 23° → **8°**. |
| P1T2 Faster Barrel Spin ($1000) | Cooldown −0.0857 → interval **0.1143 s** (×1.75 fire rate). |
| P1T3 Laser Cannon ($6000) | Interval **0.086 s**. Pierce +12 → **13** (16 with Powerful Darts). Damage → **Fire** (pops frozen, not lead). Hitbox radius 5. |
| P1T4 Ray Of Doom ($50000) | Slot 0 → `RayOfDoom.weapon`: a continuous beam (`RayIntersect`) dealing **Plasma 1** to every bloon on the line every **0.033333 s** (30 hits/s per bloon). Range 1000. |
| P2T1 Powerful Darts ($850) | Pierce +3 → **4**, speed +350 → 1225. |
| P2T2 Depleted Bloontonium ($800) | Damage → **Plasma** (all bloon types). |
| P2T3 Hydra Rocket Pods ($6500) | Slot 0 → `HydraRocketPods.weapon`: rocket (pierce 1, speed 1225 + 350 = 1575) exploding in AoE r 60, max 40. File damage Explosive 1, **but the rebuild model re-applies Depleted Bloontonium → Plasma**. |
| P2T4 Bloon Area Denial System ($16000) | Slot 0 → `BloonAreaDenialSystem.weapon`: 3 rockets per 0.2 s (15° apart), each AoE r 60 max 40 **Plasma 1**. Plus ability **Rocket Storm** (slot 2, **cooldown 30 s**): enables slot 3, which fires 6 volleys 1.5 s apart, each **100 missiles** (each AoE r 50, max 23, Plasma 1) at acquired targets. Description: "nearest 100 bloons". |

Note: Ray of Doom's own `Replace CooldownTime 0.033333` wins over Faster Barrel Spin / Laser Cannon cooldowns, which the rebuild re-applies to the new weapon.

## Base stats — `DartlingGun` (TowerDefinitions/DartlingGun.tower)

| Field | Value |
|---|---|
| TypeName | "DartlingGun" |
| Description | "Shoots darts like a machine gun, at any position you tap." |
| BaseCost | 750 |
| RankToUnlock | 18 |
| DefaultWeapons | ["DartlingGun.weapon", "Tripod.weapon"] |
| TargetingMode | "ManualPassive" |
| TargetIsWeaponOrigin | false |
| ActiveWeaponSlots | [true, true, true, false] |
| AircraftList | [] |
| CanTargetCamo | true |
| RotatesToTarget | false |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | true |
| PlacementRadius | 12.0 |
| PlacementW | 20.0 |
| PlacementH | 20.0 |
| UseDefaultRangeCircle | true |
| SkipFirstFrameWhenFiring | false |
| DontResetAnimation | true |

## Weapon files (WeaponDefinitions/DartlingGun/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `BloonAreaDenialSystem.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0)<br>MultiFire[x3, step=15°] → {Proj[pierce=1, spd=875, dist=1000, spread=23°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}}
- `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0)<br>Proj[pierce=1, spd=875, dist=1250, spread=23°, coll=Once] → {**Piercing 1**}
- `HydraRocketPods.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0)<br>Proj[pierce=1, spd=1225, dist=1250, spread=23°, coll=Once] → {AoE[r=60, max=40] → {**Explosive 1**}}
- `RayOfDoom.weapon` — range 1000, interval 0.0333s (cd 0.0333 + delay 0)<br>RayIntersect → {**Plasma 1**}
- `RocketStorm.weapon` — range 100000, interval 30s (cd 30 + delay 0); ManuallyFired=true<br>EnableWeaponSlot[SlotIndex=3]; RestoreAmmo[SlotIndex=3, Amount=6]
- `RocketStormRockets.weapon` — range 100000, interval 1.5s (cd 1.5 + delay 0); ManuallyFired=false, TotalAmmo=6<br>MultiFire[x100] → {Proj[pierce=1, spd=1000, dist=1000, coll=Once] → {AoE[r=50, max=23] → {**Plasma 1**}}}
- `Tripod.weapon` — range 100, interval 0s (cd 0 + delay 0); MaxShots=1<br>

## Upgrades (UpgradeDefinitions/DartlingGun.upgrades; prices & gateways from TowerDefinitions/DartlingGun.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Focused Firing | 250 | 250 | 105 | 15 | Greatly reduces the spread of the gun. |
| 1 | 2 | Faster Barrel Spin | 1000 | 1250 | 0 | 0 | Makes gun fire much faster. |
| 1 | 3 | Laser Cannon | 6000 | 7250 | 250 | 60 | Rapid fire plasma can pop 13 bloons each and also pops frozen bloons. |
| 1 | 4 | Ray Of Doom | 50000 | 57250 | 625 | 80 | The Ray of Doom is a persistent solid beam of bloon destruction. |
| 2 | 1 | Powerful Darts | 850 | 850 | 0 | 0 | Darts move faster and can pop 4 bloons each. |
| 2 | 2 | Depleted Bloontonium | 800 | 1650 | 0 | 0 | Shots can now hurt any bloon type. |
| 2 | 3 | Hydra Rocket Pods | 6500 | 8150 | 0 | 0 | Shoots vicious little missiles instead of darts.  |
| 2 | 4 | Bloon Area Denial System | 16000 | 24150 | 0 | 0 | Ability: shoots missiles toward the nearest 100 bloons on screen. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Focused Firing**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","SpreadAngle":8}]}}`
- **Faster Barrel Spin**: `{"WeaponUpgrade":{"Adjust":{"CooldownTime":-0.08571428}}}`
- **Laser Cannon**: `{"WeaponUpgrade":{"Replace":{"CooldownTime":0.086},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":12},{"Operation":"Replace","GraphicName":"dartling_gun_laser","Radius":5,"SpreadAngle":8},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Fire"}]}}`
- **Ray Of Doom**: `{"TowerUpgrade":{"Replace":{"SkipFirstFrameWhenFiring":true},"Weapons":{"0":"RayOfDoom.weapon"}},"WeaponUpgrade":{"Replace":{"CooldownTime":0.033333},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Plasma"}]}}`
- **Powerful Darts**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":3,"Movement":{"Type":"Forward","Speed":350}}]}}`
- **Depleted Bloontonium**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Plasma"}]}}`
- **Hydra Rocket Pods**: `{"TowerUpgrade":{"Weapons":{"0":"HydraRocketPods.weapon"}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","NumPersists":1}]}}`
- **Bloon Area Denial System**: `{"TowerUpgrade":{"Weapons":{"0":"BloonAreaDenialSystem.weapon","2":"RocketStorm.weapon","3":"RocketStormRockets.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/DartlingGun.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 750 | 600 | 0: `DartlingGun.weapon` (unchanged from file)<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 5/s |
| 0/1 | 1600 | 1280 | 0: `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=23°, coll=Once] → {**Piercing 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 20/s |
| 0/2 | 2400 | 1920 | 0: `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=23°, coll=Once] → {**Plasma 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 20/s |
| 0/3 | 8900 | 7120 | 0: `HydraRocketPods.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=1, spd=1575, dist=1250, spread=23°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 200/s |
| 0/4 | 24900 | 19920 | 0: `BloonAreaDenialSystem.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0); MultiFire[x3, step=15°] → {Proj[pierce=1, spd=1225, dist=1000, spread=23°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}}<br>1: `Tripod.weapon` (unchanged from file)<br>2: `RocketStorm.weapon` (unchanged from file)<br>(inactive slot) 3: `RocketStormRockets.weapon` range 100000 | 0: Plasma 600/s |
| 1/0 | 1000 | 800 | 0: `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=1, spd=875, dist=1250, spread=8°, coll=Once] → {**Piercing 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 5/s |
| 1/1 | 1850 | 1480 | 0: `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=8°, coll=Once] → {**Piercing 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 20/s |
| 1/2 | 2650 | 2120 | 0: `DartlingGun.weapon` — range 1000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=8°, coll=Once] → {**Plasma 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 20/s |
| 1/3 | 9150 | 7320 | 0: `HydraRocketPods.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0); Proj[pierce=1, spd=1575, dist=1250, spread=8°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 200/s |
| 1/4 | 25150 | 20120 | 0: `BloonAreaDenialSystem.weapon` — range 100000, interval 0.2s (cd 0.2 + delay 0); MultiFire[x3, step=15°] → {Proj[pierce=1, spd=1225, dist=1000, spread=8°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}}<br>1: `Tripod.weapon` (unchanged from file)<br>2: `RocketStorm.weapon` (unchanged from file)<br>(inactive slot) 3: `RocketStormRockets.weapon` range 100000 | 0: Plasma 600/s |
| 2/0 | 2000 | 1600 | 0: `DartlingGun.weapon` — range 1000, interval 0.1143s (cd 0.1143 + delay 0); Proj[pierce=1, spd=875, dist=1250, spread=8°, coll=Once] → {**Piercing 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 8.75/s |
| 2/1 | 2850 | 2280 | 0: `DartlingGun.weapon` — range 1000, interval 0.1143s (cd 0.1143 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=8°, coll=Once] → {**Piercing 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Piercing 35/s |
| 2/2 | 3650 | 2920 | 0: `DartlingGun.weapon` — range 1000, interval 0.1143s (cd 0.1143 + delay 0); Proj[pierce=4, spd=1225, dist=1250, spread=8°, coll=Once] → {**Plasma 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 35/s |
| 2/3 | 10150 | 8120 | 0: `HydraRocketPods.weapon` — range 100000, interval 0.1143s (cd 0.1143 + delay 0); Proj[pierce=1, spd=1575, dist=1250, spread=8°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 350/s |
| 2/4 | 26150 | 20920 | 0: `BloonAreaDenialSystem.weapon` — range 100000, interval 0.1143s (cd 0.1143 + delay 0); MultiFire[x3, step=15°] → {Proj[pierce=1, spd=1225, dist=1000, spread=8°, coll=Once] → {AoE[r=60, max=40] → {**Plasma 1**}}}<br>1: `Tripod.weapon` (unchanged from file)<br>2: `RocketStorm.weapon` (unchanged from file)<br>(inactive slot) 3: `RocketStormRockets.weapon` range 100000 | 0: Plasma 1049.9999/s |
| 3/0 | 8000 | 6400 | 0: `DartlingGun.weapon` — range 1000, interval 0.086s (cd 0.086 + delay 0); Proj[pierce=13, spd=875, dist=1250, radius=5, spread=8°, coll=Once] → {**Fire 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Fire 151.1628/s |
| 3/1 | 8850 | 7080 | 0: `DartlingGun.weapon` — range 1000, interval 0.086s (cd 0.086 + delay 0); Proj[pierce=16, spd=1225, dist=1250, radius=5, spread=8°, coll=Once] → {**Fire 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Fire 186.0465/s |
| 3/2 | 9650 | 7720 | 0: `DartlingGun.weapon` — range 1000, interval 0.086s (cd 0.086 + delay 0); Proj[pierce=16, spd=1225, dist=1250, radius=5, spread=8°, coll=Once] → {**Plasma 1**}<br>1: `Tripod.weapon` (unchanged from file) | 0: Plasma 186.0465/s |
| 4/0 | 58000 | 46400 | 0: `RayOfDoom.weapon` (unchanged from file)<br>1: `Tripod.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":true} | 0: Plasma 30.0003/s |
| 4/1 | 58850 | 47080 | 0: `RayOfDoom.weapon` (unchanged from file)<br>1: `Tripod.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":true} | 0: Plasma 30.0003/s |
| 4/2 | 59650 | 47720 | 0: `RayOfDoom.weapon` (unchanged from file)<br>1: `Tripod.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":true} | 0: Plasma 30.0003/s |

## Derived
- **Ideal layers/s** (table): 0/0 5, 2/2 35, 3/2 186, 0/3 200 (AoE), 0/4 600 (+ Rocket Storm 6 × 100 × 23 per use).
- **Ray of Doom:** 30 layers/s *per bloon on the beam*. "30.0003/s" in the table is per bloon; the beam has no pierce cap (UNKNOWN).
- Because aiming is manual, effective DPS depends on the bot's aim point. Darts travel 1250 units, so practically the whole map in the aimed direction.

## Open questions (Dartling)
1. `SpreadAngle` semantics (± half-angle or full cone) and distribution.
2. Ray of Doom: unlimited pierce? Beam length (`TargetRange` 1000)?
3. BADS/Hydra: do they aim at the pointer (tower is `ManualPassive`) or auto-target? `TargetRange` 100000.
4. Rocket Storm target selection (`AcquireTarget`), and whether the 100 missiles per volley each choose a distinct bloon.
5. Hydra Rocket Pods damage type: Plasma via rebuild (engine) vs Explosive (if the game only applies upgrades once at purchase).
