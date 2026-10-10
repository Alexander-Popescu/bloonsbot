# Super Monkey (`SuperMonkey`)

Sources: `TowerDefinitions/SuperMonkey.tower`, `UpgradeDefinitions/SuperMonkey.upgrades`, `WeaponDefinitions/SuperMonkey/*.weapon` (37 files), `TowerSpriteUpgradeDefinitions/SuperMonkey.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $1700. Land only. Radius 12. Unlocks at rank 13. Camo: no (Temple sets camo detection). Targeting `First`.
- **Attack (slot 0):**
  - Interval **0.068 s** (≈14.7 shots/s), range **140**.
  - Dart: pierce 1, **Piercing 1**, speed 700, travels 500.
- **Slot map:** 0 base/laser/plasma gun; 1 Sun God; 2–3 Robo arms; 4–5 Tech Terror arms; 6 Bloon Annihilation; 7 Temple main; 8 Evil Temple ability; 9 Temple sacrifice; 10–34 Temple sub-weapons (5 categories × 5 levels).
  - `ActiveWeaponSlots` marks 7, 8 and 10–34 inactive. They are presumably switched on by the sacrifice (UNKNOWN).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Laser Blasts ($2200) | Slot 0: twin shots (`FireCount` 2, offsets ±5), pierce +1 → 2, damage → **Fire** (pops frozen, not lead). Robo/TT arms: pierce +1. |
| P1T2 Plasma Blasts ($2000) | Slots 0, 2, 3, 4, 5: cooldown −0.034 (base → **0.034 s**), pierce +1, damage → **Plasma**, single shot. |
| P1T3 Sun God ($17000) | Slot 0 removed; slot 1 `SunGod.weapon`: **3 beams** (7.3° apart) every **0.068 s**, each pierce **15**, radius 15, **Plasma 1**, speed 875. The −0.034 from Plasma Blasts does not target slot 1. |
| P1T4 Temple Of The Monkey God ($100000) | Removes Sun God (slot 1 ""). Adds slots 7–34; tower gets camo detection; `PlacementFiringSequence [9]` fires the **Sacrifice** once. <br>Main temple attack (slot 7): range 240, interval 0.068 s, projectile pierce **∞**, radius 20, **Plasma 4 + MultiLayerDamage**. <br>Evil Temple (slot 8, ability, cooldown 60 s): for 10 s the Temple gets range ×1.5, attack speed ×2, pierce ×2, and switches to the twin-projectile sub-attack. <br>Sacrifice mapping (which sacrificed towers unlock which category and level): **not in data, UNKNOWN**. |
| P2T1 Super Range ($700) | +40 range and +40 projectile travel on slots 0–5, 7, 9–34 (140 → 180). |
| P2T2 Epic Range ($1000) | +30 range and travel (→ 210), +1 pierce on slots 0–5. |
| P2T3 Robo Monkey ($11000) | Slot 0 removed; slots 2–3 arms (`RoboMonkeyLeft/Right`), each **independently targeting**, interval **0.06 s**, pierce 3 (+1 Epic, +1 Laser, +1 Plasma), radius 5, **Plasma 1**, speed 720, travel 400. (`RoboMonkey.weapon` is an unused file.) |
| P2T4 Technological Terror ($20000) | Arms → `TechTerrorLeft/Right` (slots 4–5): interval **0.017 s**, pierce 5 (+1/+1/+1), Plasma 1, speed 500, travel 210. Ability **Bloon Annihilation** (slot 6, **cooldown 60 s**): every bloon within **80** takes **Plasma 1000 + MultiLayerDamage(Kill)** — destroys everything in that radius. With Plasma Blasts (2/4) the arm cooldown becomes **−0.017**, i.e. every game tick. |

### Temple sub-weapons (un-upgraded file values; +40/+30 range and travel with Super/Epic Range)
| Category | Lv1 | Lv2 | Lv3 | Lv4 | Lv5 |
|---|---|---|---|---|---|
| Explosion (1 s, range 240) | 1 bomb, AoE r200 max 200, Explosive 1 | AoE r200, Explosive 2 + MLD | 3 bombs, AoE r150 max 150, Explosive 2 + MLD | 3 bombs + MOABMauler 8 | 6 bombs + MOABMauler 8 |
| Freeze | 2 s: AoE r200, Plasma 1 + Ice 1.5 s | 2 s: r250, Ice 2 s | 2 s: r250, Ice 2 s, 2 layers | 2 s: r300, same | 0.5 s: aura r60 max 40, Slow ×0.5 for 2 s |
| Glue (0.5 s) | glue r30 max 150, ×0.5, 22.86 s, all layers | + tick 2.29 s | tick 1 s | tick 0.5 s | tick 0.5 s, first tick 0.1 s |
| Sharp (0.8 s) | 16 darts, pierce 20, Piercing 2 + MLD | pierce 30, Piercing 3 | pierce 40, Piercing 4 | same as 3 | Plasma 4 |
| Wind (1.25 s) | tornado pierce 60, MoveToPath (blow back) | pierce 90 | pierce 120 + Plasma 1 | pierce 150 | Plasma 2 + MLD |

(MLD = MultiLayerDamage. Lv5 Freeze replaces the freeze shot with a slow aura in the data.)

## Base stats — `SuperMonkey` (TowerDefinitions/SuperMonkey.tower)

| Field | Value |
|---|---|
| TypeName | "SuperMonkey" |
| Description | "Throws darts bloon-meltingly fast." |
| BaseCost | 1700 |
| RankToUnlock | 13 |
| DefaultWeapons | ["SuperMonkey.weapon"] |
| ActiveWeaponSlots | [true, true, true, true, true, true, true, false, false, true, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false] |
| TargetingMode | "First" |
| TargetsManually | false |
| TargetIsWeaponOrigin | false |
| AircraftList | [] |
| CanTargetCamo | false |
| RotatesToTarget | true |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | true |
| PlacementRadius | 12.0 |
| PlacementW | 20.0 |
| PlacementH | 20.0 |
| SkipFirstFrameWhenFiring | true |
| ConfirmLevel4FirstUpgrade | true |

## Weapon files (WeaponDefinitions/SuperMonkey/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `BloonAnnihilation.weapon` — range 80, interval 60s (cd 60 + delay 0); ManuallyFired=true<br>AoE[r=80, max=∞] → {**Plasma 1000**; Status:MultiLayerDamage[kill=True]}
- `EvilTemple.weapon` — range 0, interval 60.2s (cd 60 + delay 0.2); ManuallyFired=true<br>TowerModifier[Range=0, Duration=10, PriorityLevel=1, ApplyToUserTower=true, filter={"Include":{"TowerType":["SuperMonkey"]}}, mods={"TargetRange":[1.5,0],"FireDelay":[0.5,0],"Cooldown":[0.5,0],"PoppingPower":[2,0],"EnabledSubtasks":[[7,[1],true],[7,[0],false]]}]
- `RoboMonkey.weapon` — range 140, interval 0.0571s (cd 0.0571 + delay 0)<br>MultiFire[x2, offsets=[[-11,-4],[11,-4]]] → {Proj[pierce=1, spd=700, dist=400, coll=Once] → {**Plasma 1**}}
- `RoboMonkeyLeft.weapon` — range 140, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true<br>Proj[pierce=3, spd=720, dist=400, radius=5, coll=Once] → {**Plasma 1**}
- `RoboMonkeyRight.weapon` — range 140, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true<br>Proj[pierce=3, spd=720, dist=400, radius=5, coll=Once] → {**Plasma 1**}
- `SunGod.weapon` — range 140, interval 0.068s (cd 0.068 + delay 0)<br>MultiFire[x3, step=7.3°] → {Proj[pierce=15, spd=875, dist=500, radius=15, coll=Once] → {**Plasma 1**}}
- `SuperMonkey.weapon` — range 140, interval 0.068s (cd 0.068 + delay 0)<br>MultiFire[x1] → {Proj[pierce=1, spd=700, dist=500, coll=Once] → {**Piercing 1**}}
- `TechTerrorLeft.weapon` — range 140, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true<br>Proj[pierce=5, spd=500, dist=210, coll=Once] → {**Plasma 1**}
- `TechTerrorRight.weapon` — range 140, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true<br>Proj[pierce=5, spd=500, dist=210, coll=Once] → {**Plasma 1**}
- `Temple.weapon` — range 240, interval 0.068s (cd 0.068 + delay 0)<br>Proj[pierce=∞, spd=875, dist=500, radius=20, coll=Once] → {Status:MultiLayerDamage; **Plasma 4**}; (DISABLED)MultiFire[x2, offsets=[[-9,-12],[9,-12]]] → {Proj[pierce=∞, spd=875, dist=500, coll=Once] → {Status:MultiLayerDamage; **Plasma 4**}}
- `TempleSacrifice.weapon` — range 140, interval 0s (cd 0 + delay 0); MaxShots=1<br>Sacrifice
- `templeExplosion1.weapon` — range 240, interval 1s (cd 1 + delay 0); TargetsIndependently=true<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=200, max=200] → {**Explosive 1**}}
- `templeExplosion2.weapon` — range 240, interval 1s (cd 1 + delay 0); TargetsIndependently=true<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=200, max=200] → {**Explosive 2**; Status:MultiLayerDamage}}
- `templeExplosion3.weapon` — range 240, interval 1s (cd 1 + delay 0); TargetsIndependently=true<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage}}
- `templeExplosion4.weapon` — range 240, interval 1s (cd 1 + delay 0); TargetsIndependently=true<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}
- `templeExplosion5.weapon` — range 240, interval 1s (cd 1 + delay 0); TargetsIndependently=true<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}; Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=150, max=150] → {**Explosive 2**; Status:MultiLayerDamage; **MOABMauler 8**}}
- `templeFreeze1.weapon` — range 240, interval 2s (cd 2 + delay 0)<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=200, max=999] → {**Plasma 1**; Status:Ice[dur=1.5, layers=1]}}
- `templeFreeze2.weapon` — range 240, interval 2s (cd 2 + delay 0)<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=250, max=999] → {**Plasma 1**; Status:Ice[dur=2, layers=1]}}
- `templeFreeze3.weapon` — range 240, interval 2s (cd 2 + delay 0)<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=250, max=999] → {**Plasma 1**; Status:Ice[dur=2, layers=2]}}
- `templeFreeze4.weapon` — range 240, interval 2s (cd 2 + delay 0)<br>Proj[pierce=1, spd=600, dist=1000, coll=Once] → {AoE[r=300, max=999] → {**Plasma 1**; Status:Ice[dur=2, layers=2]}}
- `templeFreeze5.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0)<br>AoE[r=60, max=40] → {Status:Slow[dur=2, speed×=0.5]}
- `templeGlue1.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0); filter={"Exclude":{"StatusEffect":["Glue"]}}<br>Proj[pierce=1, spd=600, dist=1000, coll=Once, ignores=Glue] → {Status:Glue[dur=22.86, tick=none, speed×=0.5, layers=∞]; AoE[r=30, max=150] → {Status:Glue[dur=22.86, tick=none, speed×=0.5, layers=∞]}}
- `templeGlue2.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0); filter={"Exclude":{"StatusEffect":["Glue"]}}<br>Proj[pierce=1, spd=600, dist=1000, coll=Once, ignores=Glue] → {Status:Glue[dur=22.86, tick=2.29, speed×=0.5, layers=∞]; AoE[r=30, max=150] → {Status:Glue[dur=22.86, tick=2.29, speed×=0.5, layers=∞]}}
- `templeGlue3.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0); filter={"Exclude":{"StatusEffect":["Glue"]}}<br>Proj[pierce=1, spd=600, dist=1000, coll=Once, ignores=Glue] → {Status:Glue[dur=22.86, tick=1, speed×=0.5, layers=∞]; AoE[r=30, max=150] → {Status:Glue[dur=22.86, tick=1, speed×=0.5, layers=∞]}}
- `templeGlue4.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0); filter={"Exclude":{"StatusEffect":["Glue"]}}<br>Proj[pierce=1, spd=600, dist=1000, coll=Once, ignores=Glue] → {Status:Glue[dur=22.86, tick=0.5, speed×=0.5, layers=∞]; AoE[r=30, max=150] → {Status:Glue[dur=22.86, tick=0.5, speed×=0.5, layers=∞]}}
- `templeGlue5.weapon` — range 240, interval 0.5s (cd 0.5 + delay 0); filter={"Exclude":{"StatusEffect":["Glue"]}}<br>Proj[pierce=1, spd=600, dist=1000, coll=Once, ignores=Glue] → {Status:Glue[dur=22.86, tick=0.5, speed×=0.5, layers=∞, first=0.1]; AoE[r=30, max=150] → {Status:Glue[dur=22.86, tick=0.5, speed×=0.5, layers=∞, first=0.1]}}
- `templeSharp1.weapon` — range 240, interval 0.8s (cd 0.8 + delay 0)<br>MultiFire[x16, step=22.5°] → {Proj[pierce=20, spd=600, dist=1000, coll=Once] → {**Piercing 2**; Status:MultiLayerDamage}}
- `templeSharp2.weapon` — range 240, interval 0.8s (cd 0.8 + delay 0)<br>MultiFire[x16, step=22.5°] → {Proj[pierce=30, spd=600, dist=1000, coll=Once] → {**Piercing 3**; Status:MultiLayerDamage}}
- `templeSharp3.weapon` — range 240, interval 0.8s (cd 0.8 + delay 0)<br>MultiFire[x16, step=22.5°] → {Proj[pierce=40, spd=600, dist=1000, coll=Once] → {**Piercing 4**; Status:MultiLayerDamage}}
- `templeSharp4.weapon` — range 240, interval 0.8s (cd 0.8 + delay 0)<br>MultiFire[x16, step=22.5°] → {Proj[pierce=40, spd=600, dist=1000, coll=Once] → {**Piercing 4**; Status:MultiLayerDamage}}
- `templeSharp5.weapon` — range 240, interval 0.8s (cd 0.8 + delay 0)<br>MultiFire[x16, step=22.5°] → {Proj[pierce=40, spd=600, dist=1000, coll=Once] → {**Plasma 4**; Status:MultiLayerDamage}}
- `templeWind1.weapon` — range 240, interval 1.25s (cd 1.25 + delay 0)<br>Proj[pierce=60, spd=500, dist=1000, coll=Once] → {Status:MoveToPath}
- `templeWind2.weapon` — range 240, interval 1.25s (cd 1.25 + delay 0)<br>Proj[pierce=90, spd=500, dist=1000, coll=Once] → {Status:MoveToPath}
- `templeWind3.weapon` — range 240, interval 1.25s (cd 1.25 + delay 0)<br>Proj[pierce=120, spd=500, dist=1000, coll=Once] → {**Plasma 1**; Status:MoveToPath}
- `templeWind4.weapon` — range 240, interval 1.25s (cd 1.25 + delay 0)<br>Proj[pierce=150, spd=500, dist=1000, coll=Once] → {**Plasma 1**; Status:MoveToPath}
- `templeWind5.weapon` — range 240, interval 1.25s (cd 1.25 + delay 0)<br>Proj[pierce=150, spd=500, dist=1000, coll=Once] → {**Plasma 2**; Status:MoveToPath; Status:MultiLayerDamage}

## Upgrades (UpgradeDefinitions/SuperMonkey.upgrades; prices & gateways from TowerDefinitions/SuperMonkey.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Laser Blasts | 2200 | 2200 | 85 | 20 | Fast firing twin laser beams pop twice as much as before. |
| 1 | 2 | Plasma Blasts | 2000 | 4200 | 0 | 0 | Plasma vaporizes everything it touches. |
| 1 | 3 | Sun God | 17000 | 21200 | 220 | 60 | It is said that bloons dare not touch the sun. |
| 1 | 4 | Temple Of The Monkey God | 100000 | 121200 | 550 | 90 | Tower sacrifices enhance and modify the Temple's awesome arsenal. |
| 2 | 1 | Super Range | 700 | 700 | 0 | 0 | Super Monkey with super range = good! |
| 2 | 2 | Epic Range | 1000 | 1700 | 0 | 0 | Why settle for super when you can have EPIC? |
| 2 | 3 | Robo Monkey | 11000 | 12700 | 0 | 0 | Half Super Monkey, half killer robot of death. |
| 2 | 4 | Technological Terror | 20000 | 32700 | 0 | 0 | Ability: destroys all bloons within short radius of tower - completely and utterly. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Laser Blasts**: `{"TowerUpgrade":{"Replace":{"SkipFirstFrameWhenFiring":false}},"WeaponUpgrades":[{"SlotIndices":[0],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Fire"},{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","GraphicName":"supermonkey_laser_vision_projectile_single"},{"Operation":"SelectByType","Type":"MultiFire"},{"Operation":"Replace","FireCount":2,"Offsets":[[-5,0],[5,0]]},{"RequiresMinUpgradeCounters":[0,3],"Operation":"Replace","FireCount":1,"Offsets":[[0,0]]}]},{"SlotIndices":[2,3],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","GraphicName":"supermonkey_laser_vision_projectile_single"},{"Operation":"SelectByType","Type":"MultiFire"},{"Operation":"Replace","FireCount":2,"Offsets":[[-5,0],[5,0]]},{"RequiresMinUpgradeCounters":[0,3],"Operation":"Replace","FireCount":1,"Offsets":[[0,0]]}]},{"SlotIndices":[4,5],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":1}]}]}`
- **Plasma Blasts**: `{"WeaponUpgrade":{"SlotIndices":[0,2,3,4,5],"Adjust":{"CooldownTime":-0.034},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Plasma"},{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","GraphicName":"supermonkey_plasma_vision_projectile"},{"Operation":"SelectByType","Type":"MultiFire"},{"Operation":"Replace","FireCount":1,"Offsets":[[0,0]]}]}}`
- **Sun God**: `{"TowerUpgrade":{"Weapons":{"0":"","1":"SunGod.weapon"}},"WeaponUpgrade":{"SlotIndex":1,"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","GraphicName":"supermonkey_sun_god_projectile"},{"Operation":"SelectByType","Type":"MultiFire"},{"Operation":"Replace","FireCount":3,"Offsets":[[0,-25]]}]}}`
- **Temple Of The Monkey God**: `{"TowerUpgrade":{"Weapons":{"1":"","7":"Temple.weapon","8":"EvilTemple.weapon","9":"TempleSacrifice.weapon","10":"templeExplosion1.weapon","11":"templeExplosion2.weapon","12":"templeExplosion3.weapon","13":"templeExplosion4.weapon","14":"templeExplosion5.weapon","15":"templeFreeze1.weapon","16":"templeFreeze2.weapon","17":"templeFreeze3.weapon","18":"templeFreeze4.weapon","19":"templeFreeze5.weapon","20":"templeGlue1.weapon","21":"templeGlue2.weapon","22":"templeGlue3.weapon","23":"templeGlue4.weapon","24":"templeGlue5.weapon","25":"templeSharp1.weapon","26":"templeSharp2.weapon","27":"templeSharp3.weapon","28":"templeSharp4.weapon","29":"templeSharp5.weapon","30":"templeWind1.weapon","31":"templeWind2.weapon","32":"templeWind3.weapon","33":"templeWind4.weapon","34":"templeWind5.weapon"},"Replace":{"PlacementFiringSequence":[9],"CanTargetCamo":true}}}`
- **Super Range**: `{"WeaponUpgrade":{"SlotIndices":[0,1,2,3,4,5,7,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34],"Adjust":{"TargetRange":40},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","Movement":{"Type":"Forward","CutOffDistance":40}}]}}`
- **Epic Range**: `{"WeaponUpgrades":[{"SlotIndices":[0,1,2,3,4,5],"Adjust":{"TargetRange":30},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","Movement":{"Type":"Forward","CutOffDistance":30}},{"Operation":"Adjust","NumPersists":1}]},{"SlotIndices":[7,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34],"Adjust":{"TargetRange":30},"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","Movement":{"Type":"Forward","CutOffDistance":30}}]}]}`
- **Robo Monkey**: `{"TowerUpgrade":{"Replace":{"SkipFirstFrameWhenFiring":false},"Weapons":{"0":"","2":"RoboMonkeyLeft.weapon","3":"RoboMonkeyRight.weapon"}}}`
- **Technological Terror**: `{"TowerUpgrade":{"Replace":{"DontResetAnimation":true},"Weapons":{"2":"","3":"","4":"TechTerrorLeft.weapon","5":"TechTerrorRight.weapon","6":"BloonAnnihilation.weapon"}},"WeaponUpgrade":{"SlotIndices":[4,5],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","GraphicName":"supermonkey_tech_terror_projectile"}]}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/SuperMonkey.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 1700 | 1360 | 0: `SuperMonkey.weapon` (unchanged from file) | 0: Piercing 14.7059/s |
| 0/1 | 2400 | 1920 | 0: `SuperMonkey.weapon` — range 180, interval 0.068s (cd 0.068 + delay 0); MultiFire[x1] → {Proj[pierce=1, spd=700, dist=540, coll=Once] → {**Piercing 1**}} | 0: Piercing 14.7059/s |
| 0/2 | 3400 | 2720 | 0: `SuperMonkey.weapon` — range 210, interval 0.068s (cd 0.068 + delay 0); MultiFire[x1] → {Proj[pierce=2, spd=700, dist=570, coll=Once] → {**Piercing 1**}} | 0: Piercing 29.4118/s |
| 0/3 | 14400 | 11520 | 2: `RoboMonkeyLeft.weapon` — range 210, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true; Proj[pierce=4, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>3: `RoboMonkeyRight.weapon` — range 210, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true; Proj[pierce=4, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 2: Plasma 66.6667/s<br>3: Plasma 66.6667/s |
| 0/4 | 34400 | 27520 | 4: `TechTerrorLeft.weapon` — range 210, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true; Proj[pierce=6, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>5: `TechTerrorRight.weapon` — range 210, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true; Proj[pierce=6, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>6: `BloonAnnihilation.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"DontResetAnimation":true} | 4: Plasma 352.9412/s<br>5: Plasma 352.9412/s<br>6: Plasma ∞/attack |
| 1/0 | 3900 | 3120 | 0: `SuperMonkey.weapon` — range 140, interval 0.068s (cd 0.068 + delay 0); MultiFire[x2, offsets=[[-5,0],[5,0]]] → {Proj[pierce=2, spd=700, dist=500, coll=Once] → {**Fire 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Fire 58.8235/s |
| 1/1 | 4600 | 3680 | 0: `SuperMonkey.weapon` — range 180, interval 0.068s (cd 0.068 + delay 0); MultiFire[x2, offsets=[[-5,0],[5,0]]] → {Proj[pierce=2, spd=700, dist=540, coll=Once] → {**Fire 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Fire 58.8235/s |
| 1/2 | 5600 | 4480 | 0: `SuperMonkey.weapon` — range 210, interval 0.068s (cd 0.068 + delay 0); MultiFire[x2, offsets=[[-5,0],[5,0]]] → {Proj[pierce=3, spd=700, dist=570, coll=Once] → {**Fire 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Fire 88.2353/s |
| 1/3 | 16600 | 13280 | 2: `RoboMonkeyLeft.weapon` — range 210, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true; Proj[pierce=5, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>3: `RoboMonkeyRight.weapon` — range 210, interval 0.06s (cd 0.06 + delay 0); TargetsIndependently=true; Proj[pierce=5, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 2: Plasma 83.3333/s<br>3: Plasma 83.3333/s |
| 1/4 | 36600 | 29280 | 4: `TechTerrorLeft.weapon` — range 210, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true; Proj[pierce=7, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>5: `TechTerrorRight.weapon` — range 210, interval 0.017s (cd 0.017 + delay 0); TargetsIndependently=true; Proj[pierce=7, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>6: `BloonAnnihilation.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"DontResetAnimation":true} | 4: Plasma 411.7647/s<br>5: Plasma 411.7647/s<br>6: Plasma ∞/attack |
| 2/0 | 5900 | 4720 | 0: `SuperMonkey.weapon` — range 140, interval 0.034s (cd 0.034 + delay 0); MultiFire[x1, offsets=[[0,0]]] → {Proj[pierce=3, spd=700, dist=500, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Plasma 88.2353/s |
| 2/1 | 6600 | 5280 | 0: `SuperMonkey.weapon` — range 180, interval 0.034s (cd 0.034 + delay 0); MultiFire[x1, offsets=[[0,0]]] → {Proj[pierce=3, spd=700, dist=540, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Plasma 88.2353/s |
| 2/2 | 7600 | 6080 | 0: `SuperMonkey.weapon` — range 210, interval 0.034s (cd 0.034 + delay 0); MultiFire[x1, offsets=[[0,0]]] → {Proj[pierce=4, spd=700, dist=570, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 0: Plasma 117.6471/s |
| 2/3 | 18600 | 14880 | 2: `RoboMonkeyLeft.weapon` — range 210, interval 0.026s (cd 0.026 + delay 0); TargetsIndependently=true; Proj[pierce=6, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>3: `RoboMonkeyRight.weapon` — range 210, interval 0.026s (cd 0.026 + delay 0); TargetsIndependently=true; Proj[pierce=6, spd=720, dist=470, radius=5, coll=Once] → {**Plasma 1**}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 2: Plasma 230.7692/s<br>3: Plasma 230.7692/s |
| 2/4 | 38600 | 30880 | 4: `TechTerrorLeft.weapon` — range 210, interval -0.017s (cd -0.017 + delay 0); TargetsIndependently=true; Proj[pierce=8, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>5: `TechTerrorRight.weapon` — range 210, interval -0.017s (cd -0.017 + delay 0); TargetsIndependently=true; Proj[pierce=8, spd=500, dist=280, coll=Once] → {**Plasma 1**}<br>6: `BloonAnnihilation.weapon` (unchanged from file)<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"DontResetAnimation":true} | 4: Plasma 8 per game tick (interval ≤ 0)<br>5: Plasma 8 per game tick (interval ≤ 0)<br>6: Plasma ∞/attack |
| 3/0 | 22900 | 18320 | 1: `SunGod.weapon` — range 140, interval 0.068s (cd 0.068 + delay 0); MultiFire[x3, step=7.3°, offsets=[[0,-25]]] → {Proj[pierce=15, spd=875, dist=500, radius=15, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 1: Plasma 661.7647/s |
| 3/1 | 23600 | 18880 | 1: `SunGod.weapon` — range 180, interval 0.068s (cd 0.068 + delay 0); MultiFire[x3, step=7.3°, offsets=[[0,-25]]] → {Proj[pierce=15, spd=875, dist=540, radius=15, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 1: Plasma 661.7647/s |
| 3/2 | 24600 | 19680 | 1: `SunGod.weapon` — range 210, interval 0.068s (cd 0.068 + delay 0); MultiFire[x3, step=7.3°, offsets=[[0,-25]]] → {Proj[pierce=16, spd=875, dist=570, radius=15, coll=Once] → {**Plasma 1**}}<br>tower fields changed: {"SkipFirstFrameWhenFiring":false} | 1: Plasma 705.8824/s |
| 4/0 | 122900 | 98320 | (inactive slot) 7: `Temple.weapon` range 240<br>(inactive slot) 8: `EvilTemple.weapon` range 0<br>9: `TempleSacrifice.weapon` (unchanged from file)<br>(inactive slot) 10: `templeExplosion1.weapon` range 240<br>(inactive slot) 11: `templeExplosion2.weapon` range 240<br>(inactive slot) 12: `templeExplosion3.weapon` range 240<br>(inactive slot) 13: `templeExplosion4.weapon` range 240<br>(inactive slot) 14: `templeExplosion5.weapon` range 240<br>(inactive slot) 15: `templeFreeze1.weapon` range 240<br>(inactive slot) 16: `templeFreeze2.weapon` range 240<br>(inactive slot) 17: `templeFreeze3.weapon` range 240<br>(inactive slot) 18: `templeFreeze4.weapon` range 240<br>(inactive slot) 19: `templeFreeze5.weapon` range 240<br>(inactive slot) 20: `templeGlue1.weapon` range 240<br>(inactive slot) 21: `templeGlue2.weapon` range 240<br>(inactive slot) 22: `templeGlue3.weapon` range 240<br>(inactive slot) 23: `templeGlue4.weapon` range 240<br>(inactive slot) 24: `templeGlue5.weapon` range 240<br>(inactive slot) 25: `templeSharp1.weapon` range 240<br>(inactive slot) 26: `templeSharp2.weapon` range 240<br>(inactive slot) 27: `templeSharp3.weapon` range 240<br>(inactive slot) 28: `templeSharp4.weapon` range 240<br>(inactive slot) 29: `templeSharp5.weapon` range 240<br>(inactive slot) 30: `templeWind1.weapon` range 240<br>(inactive slot) 31: `templeWind2.weapon` range 240<br>(inactive slot) 32: `templeWind3.weapon` range 240<br>(inactive slot) 33: `templeWind4.weapon` range 240<br>(inactive slot) 34: `templeWind5.weapon` range 240<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"PlacementFiringSequence":[9],"CanTargetCamo":true} |  |
| 4/1 | 123600 | 98880 | (inactive slot) 7: `Temple.weapon` range 280<br>(inactive slot) 8: `EvilTemple.weapon` range 0<br>9: `TempleSacrifice.weapon` — range 180, interval 0s (cd 0 + delay 0); MaxShots=1; Sacrifice<br>(inactive slot) 10: `templeExplosion1.weapon` range 280<br>(inactive slot) 11: `templeExplosion2.weapon` range 280<br>(inactive slot) 12: `templeExplosion3.weapon` range 280<br>(inactive slot) 13: `templeExplosion4.weapon` range 280<br>(inactive slot) 14: `templeExplosion5.weapon` range 280<br>(inactive slot) 15: `templeFreeze1.weapon` range 280<br>(inactive slot) 16: `templeFreeze2.weapon` range 280<br>(inactive slot) 17: `templeFreeze3.weapon` range 280<br>(inactive slot) 18: `templeFreeze4.weapon` range 280<br>(inactive slot) 19: `templeFreeze5.weapon` range 280<br>(inactive slot) 20: `templeGlue1.weapon` range 280<br>(inactive slot) 21: `templeGlue2.weapon` range 280<br>(inactive slot) 22: `templeGlue3.weapon` range 280<br>(inactive slot) 23: `templeGlue4.weapon` range 280<br>(inactive slot) 24: `templeGlue5.weapon` range 280<br>(inactive slot) 25: `templeSharp1.weapon` range 280<br>(inactive slot) 26: `templeSharp2.weapon` range 280<br>(inactive slot) 27: `templeSharp3.weapon` range 280<br>(inactive slot) 28: `templeSharp4.weapon` range 280<br>(inactive slot) 29: `templeSharp5.weapon` range 280<br>(inactive slot) 30: `templeWind1.weapon` range 280<br>(inactive slot) 31: `templeWind2.weapon` range 280<br>(inactive slot) 32: `templeWind3.weapon` range 280<br>(inactive slot) 33: `templeWind4.weapon` range 280<br>(inactive slot) 34: `templeWind5.weapon` range 280<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"PlacementFiringSequence":[9],"CanTargetCamo":true} |  |
| 4/2 | 124600 | 99680 | (inactive slot) 7: `Temple.weapon` range 310<br>(inactive slot) 8: `EvilTemple.weapon` range 0<br>9: `TempleSacrifice.weapon` — range 210, interval 0s (cd 0 + delay 0); MaxShots=1; Sacrifice<br>(inactive slot) 10: `templeExplosion1.weapon` range 310<br>(inactive slot) 11: `templeExplosion2.weapon` range 310<br>(inactive slot) 12: `templeExplosion3.weapon` range 310<br>(inactive slot) 13: `templeExplosion4.weapon` range 310<br>(inactive slot) 14: `templeExplosion5.weapon` range 310<br>(inactive slot) 15: `templeFreeze1.weapon` range 310<br>(inactive slot) 16: `templeFreeze2.weapon` range 310<br>(inactive slot) 17: `templeFreeze3.weapon` range 310<br>(inactive slot) 18: `templeFreeze4.weapon` range 310<br>(inactive slot) 19: `templeFreeze5.weapon` range 310<br>(inactive slot) 20: `templeGlue1.weapon` range 310<br>(inactive slot) 21: `templeGlue2.weapon` range 310<br>(inactive slot) 22: `templeGlue3.weapon` range 310<br>(inactive slot) 23: `templeGlue4.weapon` range 310<br>(inactive slot) 24: `templeGlue5.weapon` range 310<br>(inactive slot) 25: `templeSharp1.weapon` range 310<br>(inactive slot) 26: `templeSharp2.weapon` range 310<br>(inactive slot) 27: `templeSharp3.weapon` range 310<br>(inactive slot) 28: `templeSharp4.weapon` range 310<br>(inactive slot) 29: `templeSharp5.weapon` range 310<br>(inactive slot) 30: `templeWind1.weapon` range 310<br>(inactive slot) 31: `templeWind2.weapon` range 310<br>(inactive slot) 32: `templeWind3.weapon` range 310<br>(inactive slot) 33: `templeWind4.weapon` range 310<br>(inactive slot) 34: `templeWind5.weapon` range 310<br>tower fields changed: {"SkipFirstFrameWhenFiring":false,"PlacementFiringSequence":[9],"CanTargetCamo":true} |  |

## Derived
- **Ideal layers/s:** 0/0 14.7; 1/0 58.8; 2/2 117.6; 3/2 705.9; 0/3 133 (two arms); 2/3 461.5; 0/4 705.9 (two arms).
  - TT + Plasma (2/4): 8 per arm per tick → 480/s at 30 Hz, 960/s at 60 Hz (tick rate UNKNOWN).
  - Temple main attack: unlimited pierce, 4 layers with carry-over, every 0.068 s.
- **Cost cliffs:** 3/x costs ≥ $22 900; 4/x costs $122 900 before sacrifices; 0/4 costs $34 400.

## Open questions (Super Monkey)
1. **Temple sacrifice rules:** which tower types feed Explosion/Freeze/Glue/Sharp/Wind; how the sacrificed value maps to levels 1–5; radius of the sacrifice (`TempleSacrifice.weapon` TargetRange 140 → 180/210 with range upgrades, INFERRED to be the sacrifice radius); how slots 7/8/10–34 get activated; Evil Temple activation. Hard-coded — not in data.
2. Game tick length (TT 0.017 s; Plasma + TT negative cooldown).
3. Does Bloon Annihilation (`Kill`) destroy ZOMGs and children outright (no children released)?
4. `RoboMonkey.weapon` exists but no upgrade uses it.
