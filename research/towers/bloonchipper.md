# Bloonchipper (`Bloonchipper`)

Sources: `TowerDefinitions/Bloonchipper.tower`, `UpgradeDefinitions/Bloonchipper.upgrades`, `WeaponDefinitions/Bloonchipper/*.weapon`, `TowerSpriteUpgradeDefinitions/Bloonchipper.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $600. Land only. Radius 8. `RankToUnlock` 0. Camo: no (yes with Long Range Suck). Targeting `First`.
- **Mechanic (slot 0):**
  - Every **0.3 s** (0.27 + 0.03), grabs one eligible bloon in range 110. The grab "projectile" starts on the bloon and returns to the tower at **420 units/s** carrying it (`ReturnToSender`, `TargetShouldFaceWeapon`).
  - The bloon gets `BloonChipperSuck` while travelling.
  - On arrival it gets **`ShredBloon`**: `Amount` 1 layer per `DamageRate` 1 s, `Duration` 1, all layers, `ShredsMultipleLayers` false. The tower keeps it in its **bloon store** (`UseBloonStore`) and spits out what remains (description).
- **Eligible bloons (filter):** Red, Blue, Green, Yellow, Pink, Black, White, Zebra, Rainbow — **not Lead, Ceramic, MOAB-class** — and not already being sucked or shredded.
- **Unused content:**
  - Task [1] (a variant adding a 4.5 s `DazeEffect` on release) is disabled in every chipper weapon.
  - Slot 1 `BloonchipperCollect.weapon` (auto-collects pickups within 110) is inactive and never enabled.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Suckier ($250) | `CooldownTimeMultiplier` and `FireDelayTimeMultiplier` 0.75 → interval **0.225 s**. |
| P1T2 Heavy Duty Suction ($400) | Slot 0 → `BloonchipperLead.weapon`: filter adds **Lead and Ceramic**. |
| P1T3 Super Wide Funnel ($4000) | Slot 0 → `BloonchipperMoab.weapon`: filter = everything except **ZOMG** (so MOAB and BFB). Shred `Amount` → **3**, `ShredsMultipleLayers` true (desc "shreds them for up to 3 seconds"). |
| P1T4 Omni-Shredder ($6000) | Slot 0 → `BloonchipperZomg.weapon`: **any** bloon including ZOMG. Shred amount 2 in the file; the Super Wide Funnel op re-applies it → 3, multi-layer. |
| P2T1 Long Range Suck ($300) | Range +30 → **140** (slot 0 and the unused collect slot). Tower **camo detection**. |
| P2T2 Faster Shred ($450) | Shred `DamageRate` 1 → **0.4 s**. `BloonStoreCap` → **12**. |
| P2T3 Triple Barrel ($1600) | Interval multipliers → **0.33** (interval **0.099 s**). `BloonStoreCap` → **36**. |
| P2T4 Supa-Vac ($10000) | Ability slot 2, **cooldown 40 s**: for 8 s (`TimerFire` every 0.2 s × 40), every non-ZOMG bloon within **140** (camo included) gets `VacStatus` for 8 s (pulled in and held near the tower, description). |

**Order ambiguity:** Suckier (×0.75) and Triple Barrel (×0.33) both *Replace* the same multiplier.
- Engine (path 1 then path 2): 1/3 and 2/3 end at ×0.33.
- If the game applied Suckier last, the result would be ×0.75: UNKNOWN.
- The multipliers do not multiply together in either case.

## Base stats — `Bloonchipper` (TowerDefinitions/Bloonchipper.tower)

| Field | Value |
|---|---|
| PlayAllAnimationsOnFire | true |
| DontResetAnimation | true |
| AnimationWeaponSlotIndex | 0 |
| AircraftList | [] |
| BaseCost | 600 |
| CanBePlacedInWater | false |
| CanBePlacedOnLand | true |
| CanBePlacedOnPath | false |
| CanTargetCamo | false |
| DefaultWeapons | ["Bloonchipper.weapon", "BloonchipperCollect.weapon"] |
| ActiveWeaponSlots | [true, false] |
| Description | "Rapidly sucks up and shreds bloons, spitting what's left out the back." |
| PlacementH | 0.0 |
| PlacementRadius | 8.0 |
| PlacementW | 0.0 |
| RankToUnlock | 0 |
| RotatesToTarget | true |
| TargetIsWeaponOrigin | false |
| TargetingMode | "First" |
| TargetsManually | false |
| TypeName | "Bloonchipper" |
| UseRadiusPlacement | true |

## Weapon files (WeaponDefinitions/Bloonchipper/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `Bloonchipper.weapon` — range 110, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}<br>Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}
- `BloonchipperCollect.weapon` — range 110, interval 0s (cd 0 + delay 0); SelfTargetMode="None"<br>CollectCollectables[Range=110, Speed=300, CollectionDelay=0.5]
- `BloonchipperLead.weapon` — range 110, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}<br>Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}
- `BloonchipperMoab.weapon` — range 110, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"],"BloonType":["ZOMG"]}}<br>Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=2, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}
- `BloonchipperSupaVac.weapon` — range 140, interval 40s (cd 40 + delay 0); ManuallyFired=true, CanSelfTargetCamo=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","VacStatus","ShredBloon"],"BloonType":["ZOMG"]}}<br>TimerFire[TimeDelay=0.2, InitialTime=0, Loops=true, NumLoops=40] → {AoE[r=140, max=∞] → {Status:VacStatus[dur=8, layers=∞]}}
- `BloonchipperZomg.weapon` — range 110, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]}}<br>Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=2, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}

## Upgrades (UpgradeDefinitions/Bloonchipper.upgrades; prices & gateways from TowerDefinitions/Bloonchipper.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Suckier | 250 | 250 | 135 | 15 | Increased suction sucks bloons in faster. |
| 1 | 2 | Heavy Duty Suction | 400 | 650 | 0 | 0 | Higher wattage motor allows for sucking in Lead and Ceramic bloons. |
| 1 | 3 | Super Wide Funnel | 4000 | 4650 | 275 | 50 | Wide funnel sucks in MOABs and BFBs and shreds them for up to 3 seconds. |
| 1 | 4 | Omni-Shredder | 6000 | 10650 | 700 | 80 | Extra powerful suction and internal reinforcement can now handle ZOMGs. |
| 2 | 1 | Long Range Suck | 300 | 300 | 0 | 0 | Increases suction range. |
| 2 | 2 | Faster Shred | 450 | 750 | 0 | 0 | More efficient componentry decreases the time bloons take to shred. |
| 2 | 3 | Triple Barrel | 1600 | 2350 | 0 | 0 | Triple barrels provide the most efficient bloon shredding possible. |
| 2 | 4 | Supa-Vac | 10000 | 12350 | 0 | 0 | Supa-vac pulls nearby bloons in then holds them near the tower for 8 seconds. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Suckier**: `{"WeaponUpgrade":{"SlotIndices":[0],"Replace":{"CooldownTimeMultiplier":0.75,"FireDelayTimeMultiplier":0.75}}}`
- **Heavy Duty Suction**: `{"TowerUpgrade":{"Weapons":{"0":"BloonchipperLead.weapon"}}}`
- **Super Wide Funnel**: `{"TowerUpgrade":{"Weapons":{"0":"BloonchipperMoab.weapon"}},"WeaponUpgrade":{"SlotIndices":[0],"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","Amount":3},{"Operation":"Replace","ShredsMultipleLayers":true},{"Operation":"SelectByLocation","Location":[1,0]},{"Operation":"Replace","Amount":3},{"Operation":"Replace","ShredsMultipleLayers":true}]}}`
- **Omni-Shredder**: `{"TowerUpgrade":{"Weapons":{"0":"BloonchipperZomg.weapon"}}}`
- **Long Range Suck**: `{"WeaponUpgrade":{"SlotIndices":[0,1],"Adjust":{"TargetRange":30}},"TowerUpgrade":{"Replace":{"CanTargetCamo":true}}}`
- **Faster Shred**: `{"WeaponUpgrade":{"SlotIndices":[0],"Replace":{"BloonStoreCap":12},"TaskUpgrade":[{"Operation":"SelectByLocation","Location":[0,0]},{"Operation":"Replace","DamageRate":0.4},{"Operation":"SelectByLocation","Location":[1,0]},{"Operation":"Replace","DamageRate":0.4}]}}`
- **Triple Barrel**: `{"WeaponUpgrade":{"SlotIndices":[0],"Replace":{"CooldownTimeMultiplier":0.33,"FireDelayTimeMultiplier":0.33,"BloonStoreCap":36}}}`
- **Supa-Vac**: `{"TowerUpgrade":{"Weapons":{"2":"BloonchipperSupaVac.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/Bloonchipper.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 600 | 480 | 0: `Bloonchipper.weapon` (unchanged from file)<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 110 |  |
| 0/1 | 900 | 720 | 0: `Bloonchipper.weapon` — range 140, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 0/2 | 1350 | 1080 | 0: `Bloonchipper.weapon` — range 140, interval 0.3s (cd 0.27 + delay 0.03); UseBloonStore=true, BloonStoreCap=12, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 0/3 | 2950 | 2360 | 0: `Bloonchipper.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 0/4 | 12950 | 10360 | 0: `Bloonchipper.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>2: `BloonchipperSupaVac.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true} |  |
| 1/0 | 850 | 680 | 0: `Bloonchipper.weapon` — range 110, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 110 |  |
| 1/1 | 1150 | 920 | 0: `Bloonchipper.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 1/2 | 1600 | 1280 | 0: `Bloonchipper.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, BloonStoreCap=12, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 1/3 | 3200 | 2560 | 0: `Bloonchipper.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 1/4 | 13200 | 10560 | 0: `Bloonchipper.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Zebra","Rainbow"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>2: `BloonchipperSupaVac.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true} |  |
| 2/0 | 1250 | 1000 | 0: `BloonchipperLead.weapon` — range 110, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 110 |  |
| 2/1 | 1550 | 1240 | 0: `BloonchipperLead.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 2/2 | 2000 | 1600 | 0: `BloonchipperLead.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, BloonStoreCap=12, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 2/3 | 3600 | 2880 | 0: `BloonchipperLead.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 2/4 | 13600 | 10880 | 0: `BloonchipperLead.weapon` — range 140, interval 0.099s (cd 0.0891 + delay 0.0099); UseBloonStore=true, BloonStoreCap=36, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]},"Include":{"BloonType":["Red","Blue","Green","Yellow","Pink","Black","White","Lead","Zebra","Rainbow","Ceramic"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=1, multiLayer=False]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>2: `BloonchipperSupaVac.weapon` (unchanged from file)<br>tower fields changed: {"CanTargetCamo":true} |  |
| 3/0 | 5250 | 4200 | 0: `BloonchipperMoab.weapon` — range 110, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"],"BloonType":["ZOMG"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 110 |  |
| 3/1 | 5550 | 4440 | 0: `BloonchipperMoab.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"],"BloonType":["ZOMG"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 3/2 | 6000 | 4800 | 0: `BloonchipperMoab.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, BloonStoreCap=12, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"],"BloonType":["ZOMG"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 4/0 | 11250 | 9000 | 0: `BloonchipperZomg.weapon` — range 110, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 110 |  |
| 4/1 | 11550 | 9240 | 0: `BloonchipperZomg.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=1, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |
| 4/2 | 12000 | 9600 | 0: `BloonchipperZomg.weapon` — range 140, interval 0.225s (cd 0.2025 + delay 0.0225); UseBloonStore=true, BloonStoreCap=12, filter={"Exclude":{"StatusEffect":["BloonChipperSuck","ShredBloon","MoveOnCurve"]}}; Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=3, multiLayer=True]; Status:BloonChipperSuck[layers=∞]}; (DISABLED)Proj[pierce=∞, spd=5000, retSpd=420, coll=None] → {(on-expire)Status:ShredBloon[dur=1, tick=0.4, layers=∞, amt=3, multiLayer=True]; (on-expire)Status:DazeEffect[dur=4.5, layers=∞]; Status:BloonChipperSuck[layers=∞]}<br>(inactive slot) 1: `BloonchipperCollect.weapon` range 140<br>tower fields changed: {"CanTargetCamo":true} |  |

## Derived (rough)
- **Grab rate** = 1 ÷ interval: 3.3/s (0/0), 4.4/s (1/x), 10.1/s (x/3).
- **Real throughput** is capped by:
  - travel time back to the tower (distance ÷ 420);
  - shred time per bloon (layers × `DamageRate` ÷ `Amount` — UNKNOWN exact formula);
  - `BloonStoreCap` (default UNKNOWN; 12 at x/2, 36 at x/3).
  - Shred estimate: a rainbow (5 layers to red) takes ~5 s at tick 1 s, ~2 s at 0.4 s.
- No `Damage` tasks, so the generic "ideal dmg/s" column is blank.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `UseBloonStore` / `BloonStoreCap` | Bloons held inside the chipper / max held | Upgrade "Faster Shred" + "Triple Barrel" raise the cap |
| `ShredBloon.Amount` / `DamageRate` / `ShredsMultipleLayers` | Layers removed per tick / seconds per tick / whether a tick may cross layers | Faster Shred lowers DamageRate ("decreases the time bloons take to shred") |
| `Movement.ReturnToSender` (`Speed` 5000 out, `ReturnSpeed` 420 back) | Suck animation: instant out, carry back at 420 | INFERRED |
| `VacStatus` | Supa-Vac pull/hold status | Description |

## Open questions (Bloonchipper)
1. Default `BloonStoreCap` (before Faster Shred), and what happens when the store is full.
2. Exact shred formula (layers per tick, children handling, `Duration` 1 meaning).
3. Order dependence of Suckier vs Triple Barrel multipliers.
4. What is spat out (remaining layers or nothing) and in which direction ("spitting what's left out the back").
