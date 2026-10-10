# Glue Gunner (`GlueGunner`)

Sources: `TowerDefinitions/GlueGunner.tower`, `UpgradeDefinitions/GlueGunner.upgrades`, `WeaponDefinitions/GlueGunner/*.weapon`, `TowerSpriteUpgradeDefinitions/GlueGunner.json`. Schema: `_schema_group_b.md`. Wiki cross-check: "Glue Gunner (Battles)", "Bloon Liquefier (Battles)".

## Summary
- Costs $325. Land only. Radius 8. Unlocks at rank 9. Camo: no. Targeting `First`.
- **Attack (slot 0):**
  - Interval **1.0 s** (0.8 + 0.2; the wiki says 1/s ✔), range 140.
  - Glob speed 630, travels max 270, radius 12.5, **pierce 2** (`ForcePersists`; wiki: 2 ✔).
  - Applies status **Glue**: speed ×0.5 for 11.428 s (wiki 11.43 ✔), `NumPersists` 1 = lost when the outer layer pops, no damage (`DamageRate` -1).
  - Targets only non-glued Red…Ceramic (filter excludes MOAB/BFB/ZOMG and already-glued bloons).
- **Slots:** 0 = main gun; 1 = "" (Glue Strike ability at x/4); 2 = `GlueOnTrack.weapon` (inactive and never enabled by any upgrade; unused here).
- Pops nothing by itself. Corrosive tiers add a damage-over-time "tick" (`DamageRate` = seconds between pops, INFERRED from "pops one layer every few seconds" with 2.1 and "two layers every second" with 0.5).
  - DoT damage type: none is specified (presumably ignores immunities — UNKNOWN).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Glue Soak ($150) | Glue `NumPersists` → -1: glue stays through all layers. Also on the Glue Strike status. |
| P1T2 Corrosive Glue ($300) | Glue `DamageRate` 2.1 → pops 1 layer every 2.1 s while glued. Glue Strike glue gets 1.9465 s if path 1 ≥ 2. |
| P1T3 Bloon Dissolver ($2500) | Slot 0 → `GlueGunnerStrongTop.weapon`: **can target MOAB/BFB/ZOMG** and already-normally-glued bloons. Status `StrongGlueTop` (MOAB-class are not immune), tick **0.5 s**, pierce 1, removes normal Glue. Its splatter AoE (max 5) only runs if Glue Splatter is owned. |
| P1T4 Bloon Liquefier ($6000) | Tick **0.1 s** with `InitialTimer` 0.1 (desc "pops once instantly"; wiki: data is 10×/s despite the text). Splatter AoE max 9, radius 82.5 (only matters with Glue Splatter, i.e. 4/2; wiki ✔). |
| P2T1 Stickier Glue ($120) | Glue duration +11.428 → **22.856 s**. |
| P2T2 Glue Splatter ($600) | Glob pierce → 1, but each hit also splatters (AoE r 70, max 6) → **7 bloons** glued per shot (description ✔). |
| P2T3 Glue Hose ($2200) | Slot 0 → `GlueGunnerStrongBottom.weapon` (MOAB-capable `StrongGlueBottom`), cooldown 0.8 − 0.714 → interval **0.2857 s** (3.5×). Splatter max 5. |
| P2T4 Glue Striker ($2500) | Ability slot 1 `GlueStrike.weapon`, **cooldown 55 s**: every bloon on screen (r 1000, all targets, incl. camo and underground) gets `StrongGlueBottom`: ×0.5 speed for 22.86 s. The AoE has `Duration` 3 (keeps applying for 3 s?). Gets layers ∞ / tick 1.9465 from path-1 tiers. |

## Base stats — `GlueGunner` (TowerDefinitions/GlueGunner.tower)

| Field | Value |
|---|---|
| AircraftList | [] |
| BaseCost | 325 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["GlueGunner.weapon", "", "GlueOnTrack.weapon"] |
| ActiveWeaponSlots | [true, true, false] |
| Description | "Shoots a glob of monkey glue that slows a single bloon." |
| PlacementH | 0.0 |
| PlacementRadius | 8.0 |
| PlacementW | 0.0 |
| RankToUnlock | 9 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| TypeName | "GlueGunner" |
| UseRadiusPlacement | true |

## Weapon files (WeaponDefinitions/GlueGunner/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}<br>Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=11.428, tick=none, speed×=0.5, layers=1]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=11.428, tick=none, speed×=0.5, layers=1]}}
- `GlueGunnerStrong.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlue"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}<br>Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlue] → {Status:StrongGlue[dur=11.428, tick=none, speed×=0.5, layers=1]; (NOT processed)AoE[r=70, max=5] → {Status:StrongGlue[dur=11.428, tick=none, speed×=0.5, layers=1]; remove:Glue}; remove:Glue}
- `GlueGunnerStrongBottom.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}<br>Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=11.428, tick=none, speed×=0.5, layers=1]; (NOT processed)AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=11.428, tick=none, speed×=0.5, layers=1]; remove:Glue}; remove:Glue}
- `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}<br>Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=11.428, tick=none, speed×=0.5, layers=1]; (NOT processed)AoE[r=70, max=5] → {Status:StrongGlueTop[dur=11.428, tick=none, speed×=0.5, layers=1]; remove:Glue}; remove:Glue}
- `GlueOnTrack.weapon` — range 105, interval 2.29s (cd 2.29 + delay 0)<br>Proj[pierce=1, life=70s, coll=Continual, removedAtRoundEnd, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=11.428, tick=none, speed×=0.5, layers=1]}
- `GlueStrike.weapon` — range 1000, interval 55s (cd 55 + delay 0); ManuallyFired=true, CanSelfTargetCamo=true, CanTargetUnderground=true, filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}<br>AoE[r=1000, max=∞, dur=3s] → {Status:StrongGlueBottom[dur=22.86, tick=none, speed×=0.5, layers=1]}

## Upgrades (UpgradeDefinitions/GlueGunner.upgrades; prices & gateways from TowerDefinitions/GlueGunner.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Glue Soak | 150 | 150 | 50 | 5 | Glue soaks through all layers of bloon. |
| 1 | 2 | Corrosive Glue | 300 | 450 | 0 | 0 | Glued bloons pop one layer every few seconds. |
| 1 | 3 | Bloon Dissolver | 2500 | 2950 | 150 | 40 | Extreme solvents melt two layers every second and stick to MOABs. |
| 1 | 4 | Bloon Liquefier | 6000 | 8950 | 380 | 60 | Pops once instantly and liquifies bloons twice every second. |
| 2 | 1 | Stickier Glue | 120 | 120 | 0 | 0 | Makes glue effect last much longer. |
| 2 | 2 | Glue Splatter | 600 | 720 | 0 | 0 | Splatters glue across 7 bloons at a time. |
| 2 | 3 | Glue Hose | 2200 | 2920 | 0 | 0 | Shoots glue more than 3x as fast and can hit MOABs! |
| 2 | 4 | Glue Striker | 2500 | 5420 | 0 | 0 | Ability: glues everything on the screen temporarily. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Glue Soak**: `{"WeaponUpgrades":[{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","NumPersists":-1},{"Operation":"SelectByLocation","Location":[0,1,0]},{"Operation":"Replace","NumPersists":-1}]},{"SlotIndex":1,"TaskUpgrade":[{"Operation":"SelectByType","Type":"StatusEffect"},{"Operation":"Replace","NumPersists":-1}]}]}`
- **Corrosive Glue**: `{"WeaponUpgrades":[{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","DamageRate":2.1},{"Operation":"SelectByLocation","Location":[0,1,0]},{"Operation":"Replace","DamageRate":2.1}]},{"SlotIndex":1,"TaskUpgrade":[{"Operation":"SelectByType","Type":"StatusEffect"},{"RequiresMinUpgradeCounters":[2,0],"Operation":"Replace","DamageRate":1.9465}]}]}`
- **Bloon Dissolver**: `{"TowerUpgrade":{"Weapons":{"0":"GlueGunnerStrongTop.weapon"}},"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0]},{"Operation":"Replace","GraphicName":"glue_gunner_glue_green"},{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","DamageRate":0.5},{"Operation":"SelectByLocation","Location":[0,1,0]},{"Operation":"Replace","DamageRate":0.5},{"Operation":"SelectByLocation","Location":[0,1,1]},{"Operation":"Replace","SpriteFile":"GreenGlueSplatterEffect.json"}]}}`
- **Bloon Liquefier**: `{"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","DamageRate":0.1,"InitialTimer":0.1},{"Operation":"SelectByLocation","Location":[0,1]},{"Operation":"Replace","MaxTargets":9,"Range":82.5},{"Operation":"SelectByLocation","Location":[0,1,0]},{"Operation":"Replace","DamageRate":0.1,"InitialTimer":0.1}]}}`
- **Stickier Glue**: `{"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Adjust","Duration":11.428},{"Operation":"SelectByLocation","Location":[0,1,0]},{"Operation":"Adjust","Duration":11.428}]}}`
- **Glue Splatter**: `{"WeaponUpgrade":{"SlotIndex":0,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0]},{"Operation":"Adjust","TasksToProcessOnCollision":[1]},{"Operation":"Replace","NumPersists":1}]}}`
- **Glue Hose**: `{"TowerUpgrade":{"Weapons":{"0":"GlueGunnerStrongBottom.weapon"}},"WeaponUpgrade":{"SlotIndex":0,"Adjust":{"CooldownTime":-0.714285714}}}`
- **Glue Striker**: `{"TowerUpgrade":{"Weapons":{"1":"GlueStrike.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/GlueGunner.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 325 | 260 | 0: `GlueGunner.weapon` (unchanged from file)<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 0/1 | 445 | 356 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=1]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=1]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 0/2 | 1045 | 836 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=1]; AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=1]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 0/3 | 3245 | 2596 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=1]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=1]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 0/4 | 5745 | 4596 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=1]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=1]; remove:Glue}; remove:Glue}<br>1: `GlueStrike.weapon` (unchanged from file)<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 1/0 | 475 | 380 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=11.428, tick=none, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=11.428, tick=none, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 1/1 | 595 | 476 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 1/2 | 1195 | 956 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=∞]; AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=none, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 1/3 | 3395 | 2716 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=∞]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 1/4 | 5895 | 4716 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=∞]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=none, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>1: `GlueStrike.weapon` — range 1000, interval 55s (cd 55 + delay 0); ManuallyFired=true, CanSelfTargetCamo=true, CanTargetUnderground=true, filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; AoE[r=1000, max=∞, dur=3s] → {Status:StrongGlueBottom[dur=22.86, tick=none, speed×=0.5, layers=∞]}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 2/0 | 775 | 620 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=11.428, tick=2.1, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=11.428, tick=2.1, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 2/1 | 895 | 716 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=2, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=2.1, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 2/2 | 1495 | 1196 | 0: `GlueGunner.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=Glue/StrongGlueTop/StrongGlueBottom] → {Status:Glue[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; AoE[r=70, max=6] → {Status:Glue[dur=22.856, tick=2.1, speed×=0.5, layers=∞]}}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 2/3 | 3695 | 2956 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 2/4 | 6195 | 4956 | 0: `GlueGunnerStrongBottom.weapon` — range 140, interval 0.2857s (cd 0.0857 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueBottom[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; AoE[r=70, max=5] → {Status:StrongGlueBottom[dur=22.856, tick=2.1, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>1: `GlueStrike.weapon` — range 1000, interval 55s (cd 55 + delay 0); ManuallyFired=true, CanSelfTargetCamo=true, CanTargetUnderground=true, filter={"Exclude":{"StatusEffect":["Glue","StrongGlueTop","StrongGlueBottom"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; AoE[r=1000, max=∞, dur=3s] → {Status:StrongGlueBottom[dur=22.86, tick=1.9465, speed×=0.5, layers=∞]}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 3/0 | 3275 | 2620 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=11.428, tick=0.5, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=5] → {Status:StrongGlueTop[dur=11.428, tick=0.5, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 3/1 | 3395 | 2716 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=22.856, tick=0.5, speed×=0.5, layers=∞]; (NOT processed)AoE[r=70, max=5] → {Status:StrongGlueTop[dur=22.856, tick=0.5, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 3/2 | 3995 | 3196 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=22.856, tick=0.5, speed×=0.5, layers=∞]; AoE[r=70, max=5] → {Status:StrongGlueTop[dur=22.856, tick=0.5, speed×=0.5, layers=∞]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 4/0 | 9275 | 7420 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=11.428, tick=0.1, speed×=0.5, layers=∞, first=0.1]; (NOT processed)AoE[r=82.5, max=9] → {Status:StrongGlueTop[dur=11.428, tick=0.1, speed×=0.5, layers=∞, first=0.1]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 4/1 | 9395 | 7516 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=22.856, tick=0.1, speed×=0.5, layers=∞, first=0.1]; (NOT processed)AoE[r=82.5, max=9] → {Status:StrongGlueTop[dur=22.856, tick=0.1, speed×=0.5, layers=∞, first=0.1]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |
| 4/2 | 9995 | 7996 | 0: `GlueGunnerStrongTop.weapon` — range 140, interval 1s (cd 0.8 + delay 0.2); filter={"Exclude":{"StatusEffect":["StrongGlueBottom","StrongGlueTop"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic","MOAB","BFB","ZOMG"]}}; Proj[pierce=1, spd=630, dist=270, radius=12.5, coll=Once, ignores=StrongGlueBottom/StrongGlueTop] → {Status:StrongGlueTop[dur=22.856, tick=0.1, speed×=0.5, layers=∞, first=0.1]; AoE[r=82.5, max=9] → {Status:StrongGlueTop[dur=22.856, tick=0.1, speed×=0.5, layers=∞, first=0.1]; remove:Glue}; remove:Glue}<br>(inactive slot) 2: `GlueOnTrack.weapon` range 105 |  |

## Derived
- **Glue throughput:** bloons glued per second = hits per shot ÷ interval.
  - 0/0: 2/1.0 = 2. 0/2: 7/1.0 = 7. 0/3, 1/3, 2/3: (1 + 5)/0.2857 = 21. 4/2: (1 + 9)/1.0 = 10.
- **DoT pop rate per glued bloon** = 1 ÷ tick: 2/x 0.48/s, 3/x 2/s, 4/x 10/s, for the glue duration (11.4 or 22.9 s).
  - Example 4/2: one glob on a ceramic tree pops 10 layers/s on each of up to 10 bloons → ideal 100 layers/s.
- Glue does not stack on already-glued bloons for tier 0–2 guns (filter and `IgnoreStatusEffect`).
- The wiki notes tier-3 glue replaces normal glue, and normal glue applied after tier-3 glue stacks with it (multiplatform). The data supports the "replace" part (`RemoveStatusEffect Glue`).

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `StatusEffect.NumPersists` (Glue) | Number of layers the glue survives (-1 = all) | Glue Soak "soaks through all layers" sets -1 |
| `DamageRate` | Seconds between DoT pops; -1 = none | Corrosive 2.1 "every few seconds"; Dissolver 0.5 "two layers every second" |
| `InitialTimer` | Time to the first DoT tick | Liquefier "pops once instantly" (0.1) |
| `SpeedScale` | Speed multiplier while glued | "slows" ×0.5 |
| `StrongGlueTop` / `StrongGlueBottom` | Tier-3 glue statuses (path 1 / path 2); MOAB-class not immune | `BloonDefinitions` StatusImmunity lists |

## Open questions (Glue Gunner)
1. Does glue (normal or strong) slow MOAB-class at the full ×0.5? The wiki says "reduced effectiveness", but no data field shows a reduction.
2. DoT ticks: damage type and amount per tick (assumed 1 layer); do they pop lead/black/white?
3. `GlueStrike` AoE `Duration` 3: does it keep gluing newly entering bloons for 3 s?
4. `GlueOnTrack.weapon` (inactive slot 2): is it used anywhere (e.g. a power or card)?
