# Ice Tower (`IceTower`)

Sources: `TowerDefinitions/IceTower.tower`, `UpgradeDefinitions/IceTower.upgrades`, `WeaponDefinitions/IceTower/*.weapon`, `TowerSpriteUpgradeDefinitions/IceTower.json`, `BloonDefinitions/*.bloon`. Schema: `_schema_group_b.md`.

## Summary
- Costs $300. Land only. Radius 8. Unlocks at rank 8. Camo: no (yes at Viral Frost). Targeting `AnyInRange`.
- **Attack (slot 0 `IceTower.weapon`):**
  - Interval **2.43 s** (2.23 + 0.2). Freeze burst around itself, radius 60 (`UseRangeModifier`), max 150 bloons.
  - Each bloon in the burst gets:
    - **Ice damage 0** (no pop).
    - Status **Ice** (frozen) for **1.43 s**, `NumPersists` 1 (top layer only).
    - Diminishing returns: `DiminishingReturnsDur` 1.5, `Mult` 0.5, `Max` 3. INFERRED: a re-freeze within 1.5 s gets half the duration, at most 3 times.
  - Two placeholder statuses: `[2]` slow ×0.5 (named Permafrost by P2T1) and `[3]` viral/ice-shards carrier (named by P1T4 / P2T3).
  - `[4] RemoveStatusEffect Camo` is disabled.
- **Who can be frozen:** White and Zebra are immune to Ice damage and the Ice status. MOAB/BFB/ZOMG are immune to Ice, Permafrost, IceShards, ViralFrost and AbsoluteZero (`BloonDefinitions`).
- **Frozen bloons are immune to sharp (Piercing) damage** — tower description; the rule is hard-coded. Upgrade texts say Fire and Plasma pop frozen bloons.
- **Slots:** 0 freeze; 1 Arctic Wind aura (P1T3); 2 Absolute Zero ability (P2T4); 3 `IceShards.weapon` (inactive, triggered by the IceShards status); 4 `ViralFrost.weapon` (inactive, triggered by the ViralFrost status).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Enhanced Freeze ($225) | Range and burst +15 (→ 75). Ice duration +0.57 → **2.0 s**. Also +15 range on slot 1 (Arctic Wind) when owned. (Engine all-select also adds +0.57 s to the placeholder statuses and to Arctic Wind's slow; see the ambiguity note.) |
| P1T2 Snap Freeze ($400) | Ice damage 0 → **1** (pops a layer on freeze). `NumPersists` +1 on statuses [1], [2], [3]. `ApplyDelay` of [3] 1 → 0. |
| P1T3 Arctic Wind ($6500) | Range and burst +30 (→ 105), MaxTargets +300 (→ 450). Adds slot 1 `ArcticWind.weapon`: every 0.05 s, **all** bloons within 70+15+30 = **115** get `Slow` ×0.25 speed for 2 s (2.57 s under all-select). |
| P1T4 Viral Frost ($7000) | Tower gets **camo detection**. MaxTargets +300 (→ 750). Damage type Ice → **IceViral** (not in any immunity list). Status [3] → `ViralFrost` (viral depth 50, max 3 reapplies): frozen bloons freeze bloons that touch them (via slot 4 `ViralFrost.weapon`, radius 30). |
| P2T1 Permafrost ($100) | Status [2] → `Permafrost`: bloons keep ×0.5 speed after thawing. Duration: none in the base file, so presumably until the layer pops (UNKNOWN). |
| P2T2 Deep Freeze ($350) | `NumPersists` +1 on statuses [1], [2], [3] (freezes 2 layers) and on slot 4. |
| P2T3 Ice Shards ($2800) | MaxTargets +300. Ice duration +0.57. Status [3] → `IceShards`: when a frozen bloon pops, slot 3 fires 5 shards (72° apart), each **Fire 1**, pierce 1, speed 350, range 70. Shard weapon cooldown 1.66 s (INFERRED: limits shard bursts). |
| P2T4 Absolute Zero ($3500) | Ability slot 2, **cooldown 45 s**: every bloon on screen (r 1000, camo and underground included) gets `AbsoluteZero` freeze **4 s**, 2 layers, plus `AbsoluteZeroPermafrost` ×0.55 speed, 2 layers. MOAB-class immune. |

**Multi-match ambiguity (Enhanced Freeze):** `SelectByType StatusEffect → Adjust Duration +0.57` matches 3 sibling statuses in slot 0, and the Slow in slot 1. The shallowest-depth rule (engine, group A) selects all of them; the tables show that. Under first-match semantics only the Ice freeze (1.43 → 2.0 s) changes. The round 2.0 suggests that was the intent.

## Base stats — `IceTower` (TowerDefinitions/IceTower.tower)

| Field | Value |
|---|---|
| TypeName | "IceTower" |
| Description | "Temporarily freezes nearby bloons. Frozen bloons are immune to sharp objects." |
| BaseCost | 300 |
| RankToUnlock | 8 |
| DefaultWeapons | ["IceTower.weapon", "", "", "IceShards.weapon", "ViralFrost.weapon"] |
| ActiveWeaponSlots | [true, true, true, false, false] |
| TargetingMode | "AnyInRange" |
| TargetsManually | false |
| TargetIsWeaponOrigin | false |
| AircraftList | [] |
| CanTargetCamo | false |
| RotatesToTarget | false |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| UseRadiusPlacement | true |
| PlacementRadius | 8.0 |
| PlacementW | 20.0 |
| PlacementH | 20.0 |

## Weapon files (WeaponDefinitions/IceTower/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `AbsoluteZero.weapon` — range 1000, interval 45s (cd 45 + delay 0); ManuallyFired=true, CanSelfTargetCamo=true, CanTargetUnderground=true<br>AoE[r=1000, max=∞] → {Status:AbsoluteZero[dur=4, layers=2]; Status:AbsoluteZeroPermafrost[speed×=0.55, layers=2]}
- `ArcticWind.weapon` — range 70, interval 0.05s (cd 0.05 + delay 0)<br>AoE[r=70, max=∞] → {Status:Slow[dur=2, speed×=0.25]}
- `IceShards.weapon` — range 70, interval 1.66s (cd 1.66 + delay 0)<br>MultiFire[x5, step=72°] → {Proj[pierce=1, spd=350, dist=70, radius=0, coll=Once] → {**Fire 1**}}
- `IceTower.weapon` — range 60, interval 2.43s (cd 2.23 + delay 0.2)<br>AoE[r=60, max=150] → {**Ice 0**; Status:Ice[dur=1.43, layers=1, drDur=1.5, drMult=0.5, drMax=3]; Status:(empty)[speed×=0.5, layers=1]; Status:(empty)[dur=1.428, layers=2, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}
- `ViralFrost.weapon` — range 30, interval 0s (cd 0 + delay 0)<br>Status:Ice; Status:ViralFrost

## Upgrades (UpgradeDefinitions/IceTower.upgrades; prices & gateways from TowerDefinitions/IceTower.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Enhanced Freeze | 225 | 225 | 55 | 5 | Larger freeze area that freezes bloons for longer. |
| 1 | 2 | Snap Freeze | 400 | 625 | 0 | 0 | Pops a layer off of each bloon frozen. |
| 1 | 3 | Arctic Wind | 6500 | 7125 | 160 | 40 | Super cold aura that slows all bloons in its larger radius. |
| 1 | 4 | Viral Frost | 7000 | 14125 | 400 | 60 | Frozen bloons freeze other bloons that come in contact. Can detect camo. |
| 2 | 1 | Permafrost | 100 | 100 | 0 | 0 | Bloons move slowly even after thawing out. |
| 2 | 2 | Deep Freeze | 350 | 450 | 0 | 0 | Freezes 2 layers, extending the slow duration. |
| 2 | 3 | Ice Shards | 2800 | 3250 | 0 | 0 | Razor sharp shards fly out when frozen bloons pop. |
| 2 | 4 | Absolute Zero | 3500 | 6750 | 0 | 0 | Ability: freezes all bloons on screen temporarily. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Enhanced Freeze**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"TargetRange":15},"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Adjust","Range":15},{"Operation":"SelectByType","Type":"StatusEffect"},{"Operation":"Adjust","Duration":0.57},{"Operation":"SelectByType","Type":"Effect"},{"Operation":"Replace","Scale":0.543}]},{"SlotIndex":1,"Adjust":{"TargetRange":15},"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Adjust","Range":15},{"Operation":"SelectByType","Type":"StatusEffect"},{"Operation":"Adjust","Duration":0.57}]}]}`
- **Snap Freeze**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Adjust","Amount":1},{"Operation":"SelectByLocation","Location":[0,1]},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByLocation","Location":[0,2]},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByLocation","Location":[0,3]},{"Operation":"Adjust","NumPersists":1,"ApplyDelay":-1}]}}`
- **Arctic Wind**: `{"TowerUpgrade":{"Weapons":{"1":"ArcticWind.weapon"}},"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"TargetRange":30},"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Adjust","Range":30,"MaxTargets":300}]},{"SlotIndex":1,"Adjust":{"TargetRange":30},"TaskUpgrade":[{"Operation":"SelectByType","Type":"AreaOfEffect"},{"Operation":"Adjust","Range":30}]}]}`
- **Viral Frost**: `{"TowerUpgrade":{"Replace":{"CanTargetCamo":true}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0]},{"Operation":"Adjust","MaxTargets":300},{"Operation":"SelectByLocation","Location":[0,3]},{"Operation":"Replace","Status":"ViralFrost"},{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","DamageType":"IceViral"}]}}`
- **Permafrost**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,2]},{"Operation":"Replace","Status":"Permafrost"}]}}`
- **Deep Freeze**: `{"WeaponUpgrades":[{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,1]},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByLocation","Location":[0,2]},{"Operation":"Adjust","NumPersists":1},{"Operation":"SelectByLocation","Location":[0,3]},{"Operation":"Adjust","NumPersists":1}]},{"SlotIndex":4,"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0]},{"Operation":"Adjust","NumPersists":1}]}]}`
- **Ice Shards**: `{"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0]},{"Operation":"Adjust","MaxTargets":300},{"Operation":"SelectByLocation","Location":[0,1]},{"Operation":"Adjust","Duration":0.57},{"Operation":"SelectByLocation","Location":[0,3]},{"Operation":"Replace","Status":"IceShards"}]}}`
- **Absolute Zero**: `{"TowerUpgrade":{"Weapons":{"2":"AbsoluteZero.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/IceTower.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 300 | 240 | 0: `IceTower.weapon` (unchanged from file)<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 0/1 | 400 | 320 | 0: `IceTower.weapon` — range 60, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=60, max=150] → {**Ice 0**; Status:Ice[dur=1.43, layers=1, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[speed×=0.5, layers=1]; Status:(empty)[dur=1.428, layers=2, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 0/2 | 750 | 600 | 0: `IceTower.weapon` — range 60, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=60, max=150] → {**Ice 0**; Status:Ice[dur=1.43, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[speed×=0.5, layers=2]; Status:(empty)[dur=1.428, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 0/3 | 3550 | 2840 | 0: `IceTower.weapon` — range 60, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=60, max=450] → {**Ice 0**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[speed×=0.5, layers=2]; Status:IceShards[dur=1.428, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 0/4 | 7050 | 5640 | 0: `IceTower.weapon` — range 60, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=60, max=450] → {**Ice 0**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[speed×=0.5, layers=2]; Status:IceShards[dur=1.428, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>2: `AbsoluteZero.weapon` (unchanged from file)<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 1/0 | 525 | 420 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 0**; Status:Ice[dur=2, layers=1, drDur=1.5, drMult=0.5, drMax=3]; Status:(empty)[dur=0.57, speed×=0.5, layers=1]; Status:(empty)[dur=1.998, layers=2, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 1/1 | 625 | 500 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 0**; Status:Ice[dur=2, layers=1, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=1]; Status:(empty)[dur=1.998, layers=2, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 1/2 | 975 | 780 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 0**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:(empty)[dur=1.998, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 1/3 | 3775 | 3020 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=450] → {**Ice 0**; Status:Ice[dur=2.57, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:IceShards[dur=1.998, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 1/4 | 7275 | 5820 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=450] → {**Ice 0**; Status:Ice[dur=2.57, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:IceShards[dur=1.998, layers=3, delay=1, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>2: `AbsoluteZero.weapon` (unchanged from file)<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 |  |
| 2/0 | 925 | 740 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:(empty)[dur=0.57, speed×=0.5, layers=2]; Status:(empty)[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 61.7284/s |
| 2/1 | 1025 | 820 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:(empty)[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 61.7284/s |
| 2/2 | 1375 | 1100 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=150] → {**Ice 1**; Status:Ice[dur=2, layers=3, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=3]; Status:(empty)[dur=1.998, layers=4, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 61.7284/s |
| 2/3 | 4175 | 3340 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=450] → {**Ice 1**; Status:Ice[dur=2.57, layers=3, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=3]; Status:IceShards[dur=1.998, layers=4, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 185.1852/s |
| 2/4 | 7675 | 6140 | 0: `IceTower.weapon` — range 75, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=75, max=450] → {**Ice 1**; Status:Ice[dur=2.57, layers=3, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=3]; Status:IceShards[dur=1.998, layers=4, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>2: `AbsoluteZero.weapon` (unchanged from file)<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 185.1852/s |
| 3/0 | 7425 | 5940 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=450] → {**Ice 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:(empty)[dur=0.57, speed×=0.5, layers=2]; Status:(empty)[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 185.1852/s |
| 3/1 | 7525 | 6020 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=450] → {**Ice 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:(empty)[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 185.1852/s |
| 3/2 | 7875 | 6300 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=450] → {**Ice 1**; Status:Ice[dur=2, layers=3, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=3]; Status:(empty)[dur=1.998, layers=4, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30 | 0: Ice 185.1852/s |
| 4/0 | 14425 | 11540 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=750] → {**IceViral 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:(empty)[dur=0.57, speed×=0.5, layers=2]; Status:ViralFrost[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30<br>tower fields changed: {"CanTargetCamo":true} | 0: IceViral 308.642/s |
| 4/1 | 14525 | 11620 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=750] → {**IceViral 1**; Status:Ice[dur=2, layers=2, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=2]; Status:ViralFrost[dur=1.998, layers=3, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30<br>tower fields changed: {"CanTargetCamo":true} | 0: IceViral 308.642/s |
| 4/2 | 14875 | 11900 | 0: `IceTower.weapon` — range 105, interval 2.43s (cd 2.23 + delay 0.2); AoE[r=105, max=750] → {**IceViral 1**; Status:Ice[dur=2, layers=3, drDur=1.5, drMult=0.5, drMax=3]; Status:Permafrost[dur=0.57, speed×=0.5, layers=3]; Status:ViralFrost[dur=1.998, layers=4, delay=0, viralDepth=50, maxReapply=3]; (DISABLED)remove:Camo}<br>1: `ArcticWind.weapon` — range 115, interval 0.05s (cd 0.05 + delay 0); AoE[r=115, max=∞] → {Status:Slow[dur=2.57, speed×=0.25]}<br>(inactive slot) 3: `IceShards.weapon` range 70<br>(inactive slot) 4: `ViralFrost.weapon` range 30<br>tower fields changed: {"CanTargetCamo":true} | 0: IceViral 308.642/s |

## Derived
- **Freeze uptime** on a bloon staying in range: freeze duration ÷ interval.
  - Base 1.43/2.43 = 59 %. 1/x: 2.0/2.43 = 82 %. With diminishing returns, repeated freezes get shorter (UNKNOWN exact formula).
- **Pop rate with Snap Freeze (2/x):** 1 layer per bloon per 2.43 s, up to 150 (450 at 3/x, 750 at 4/x) bloons in the burst. Ideal 150/2.43 = 62 layers/s at 2/0.
- **Arctic Wind:** a permanent ×0.25 speed field of radius 115 (non-MOAB). Very strong stall.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `StatusEffect.NumPersists` | Number of layers frozen/affected | Deep Freeze "+1 → freezes 2 layers" |
| `DiminishingReturnsDur/Mult/Max` | Re-freeze penalty window / factor / max count | INFERRED from names |
| `ViralDepth`, `MaxReapplies`, `FireMode`, `ApplyDelay` | Viral-spread parameters (status [3]) | INFERRED from names |
| `_TargetingFilter` | Leading underscore = commented-out field (not read) | INFERRED |

## Open questions (Ice Tower)
1. `SelectByType` all-vs-first for Enhanced Freeze (Permafrost getting a 0.57 s duration would make Permafrost nearly useless under all-select).
2. Permafrost duration and diminishing-returns formula.
3. Exact frozen-bloon damage immunity list (only Piercing? also Explosive?). Hard-coded; not in data.
4. IceShards and ViralFrost trigger rules (slots 3 and 4 are inactive and fired by status effects).
5. `SpeedScale` 0.25 for Arctic Wind: is it a ×0.25 speed multiplier (75 % slow) as for glue (×0.5)?
