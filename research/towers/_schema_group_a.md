# Tower / upgrade / weapon JSON schema (as understood from group-A towers)

Game: Bloons TD Battles (first game), Steam/macOS **6.24** ("multiplatform" version on the wiki).
Data root (read-only): `game_data/Assets/JSON/`. All paths below are relative to it.
Written by the group-A tower research pass (Dart, Tack, Boomerang, Bomb, Sniper, Ninja, Apprentice, Buccaneer(+AircraftCarrier), Sub, Ace(+AcePlane), Heli(+HeliPilotAircraft); also PhoenixPlane and SupplyDropPlane sub-towers).
Generator script: `research/towers/_gen/gen_towers.py` (+ hand-written notes in `_gen/notes/`; implements the model in §5). Re-run with `python3 -I research/towers/_gen/gen_towers.py` to regenerate the per-tower files (it reads `game_data/` read-only).

Confidence tags used below: **[data]** = read directly from files; **[wiki✓]** = inferred and confirmed by a numeric claim on bloonswiki; **[inferred]** = inferred from names/structure only.

---

## 1. Files and parsing

| Folder | File | Content |
|---|---|---|
| `TowerDefinitions/` | `<TypeName>.tower` | one tower (placeable tower, aircraft or temporary sub-tower) |
| `UpgradeDefinitions/` | `<TypeName>.upgrades` | 8 upgrade entries for the tower |
| `WeaponDefinitions/<TypeName>/` | `*.weapon` | weapons referenced by name from `DefaultWeapons` / `TowerUpgrade.Weapons` of the tower whose **TypeName = folder name** (for aircraft towers: the aircraft's TypeName, e.g. `AcePlane`, `HeliPilotAircraft`) |
| `TowerSpriteUpgradeDefinitions/` | `<SpriteUpgradeDefinition>` | sprite per upgrade combo; its `UpgradeLevels` keys are the **only list of legal crosspath combos** in the data |
| `BloonDefinitions/` | `*.bloon` | `DamageImmunity` / `StatusImmunity` lists used for "what can pop what" |
| `GameModeDefinitions/Default/Default.mode` | | `PriceModifier 1.0`, `SellPriceModifier 0.8`, etc. (Assault.mode / ClassicRules.mode don't override these) |

Parsing: files are JSON; the generator strips `//` line comments, `/* */` blocks and trailing commas before `json.loads` (none of the group-A files actually needed it beyond trailing commas). `MonkeySub/MonkeySubPulse.weapon` contains a duplicated `"Type"` key inside one task (last value wins in Python; both values are `"Effect"`).

---

## 2. Units (and how they were determined)

| Quantity | Unit | Evidence |
|---|---|---|
| `CooldownTime`, `FireDelayTime`, `Duration`, `TimeDelay`, `ShotDelay`, `LimitedDuration`, ability cooldowns | **seconds** | Ability `Duration`s equal the in-game descriptions: Turbo Charge 8 ("8 seconds"), Super Monkey Fan Club 15 ("15 seconds"), Sabotage 15 ("Lasts 15s"); wiki numbers in seconds match data exactly (Sniper 1.818 s, Ring of Fire 0.202 s, Destroyer 0.14 s, Pineapple 2.5 s, crate 10 s, Phoenix 23 s). [wiki✓] |
| **Attack interval** | `CooldownTime × CooldownTimeMultiplier + FireDelayTime × FireDelayTimeMultiplier` (multipliers default 1) | Wiki "attack cooldown" values equal Cooldown+FireDelay: Sniper 1.618+0.2 = 1.818, 1.018+0.2 = 1.218, 0.085+0.2 = 0.285; Supply Drop "doubles attack speed" = both multipliers 0.5; Turbo Charge multiplies *both* Cooldown and FireDelay by 0.2 = "5× as fast". [wiki✓] `FireDelayTime` is most likely the wind-up between trigger and projectile spawn; whether it really adds to the cycle in-engine is not provable from data alone. |
| `TargetRange`, AoE `Range`, `CutOffDistance`, `Radius`, `PlacementRadius/W/H`, `Offsets`, `NextTargetRange`, Movement `TargetRange` | **game units** (same space as the map) | Wiki: Long Range Darts "+25 units, 25 % of base range" (base 100). Map size is not in tower files. `TargetRange` ≥ 1000 means "global" (Sniper uses 100000). [wiki✓] |
| Movement `Speed` | game units per second | [inferred] (distance unit / time unit). Projectile lifetime ≈ `CutOffDistance / Speed`. |
| `MultiFire.InitialOffset`, `AngleIncrement`, `SpreadAngle` | **degrees** | Tack 8 × 45° = 360°, 16 × 22.5°; Triple Darts ±15° (wiki "15° apart"). [wiki✓] |
| `TurnSpeed`, `SeekAngle`, `SpinRate`, `RotateAroundTower.Speed` | degrees(/s) | [inferred] |
| `MotionCurve.AngleOffset`, `TargetingArc` | radians | [inferred] (`TargetingArc 1.1780972450625` = 3π/8) |
| `Damage.Amount` | layers / HP points (bloon `InitialHealth`: Ceramic 10, MOAB 200, BFB 700, ZOMG 4000) | [data] |
| `BaseCost`, `UpgradePrices` | in-game cash at `PriceModifier 1.0` | [data] |
| `NumPersists` | pierce = number of bloons a projectile can hit (−1 = unlimited) | Dart description "pops a single bloon" (1), Spike-O-Pult wiki 50 pierce = 50 [wiki✓] |
| `MaxTargets` (AoE) | max bloons hit by the AoE (−1 = unlimited) | Ring of Fire wiki "up to 80 bloons" [wiki✓] |
| `PercentageChance` | probability 0–1 | [inferred] |

---

## 3. `.tower` schema

| Field | Type | Meaning | Conf. |
|---|---|---|---|
| `TypeName` | str | id; also the `WeaponDefinitions/<TypeName>/` folder | data |
| `BaseCost` | int | purchase price | data |
| `RankToUnlock` | int | player rank required | inferred |
| `PopsToUnlock`, `UnlocksInGame`, `HideWhenLocked` | int/bool | alternative unlock (Monkey Sub: 2,000,000 pops) | inferred |
| `CanBePlacedOnLand` / `CanBePlacedInWater` / `CanBePlacedOnPath` | bool | placement surface | data |
| `UseRadiusPlacement` | bool | true → circle `PlacementRadius`; false → rectangle `PlacementW × PlacementH` (Ace runway 41×17, Heli pad 38×38) | inferred |
| `CanTargetCamo` | bool | camo detection (upgrades `Replace` it) | data |
| `TargetingMode` | str | default priority: `First`, `Last`, `Close`, `Strong`, `Any`, `AnyInRange`, `Submerged` | data |
| `AvailableTargetModes` | list | UI targeting options (set by Sub upgrades) | data |
| `RotatesToTarget`, `TargetsManually`, `TargetIsWeaponOrigin`, `InitialAngle` | | aiming/visual behaviour | inferred |
| `DefaultWeapons` | list[str] | weapon **slots**; index = slot number; `""` = empty slot | data |
| `ActiveWeaponSlots` | list[bool] | false = weapon loaded but not firing (e.g. Fan Club dart, Shadow Double, Seeking Bolt, Bomb DoubleRange). Slots beyond the list / installed by upgrades are active. | data / inferred |
| `FiresWeaponsInSequence` + `FiringSequence` | bool + list[list[int]] | when true, each inner list is a firing group whose slots fire in turn (Ninja `[0,0,0,1]` = every 4th throw is a flash bomb; Sub `[0,1]` alternates twin guns; Spectre `[2,3]` alternates darts/bombs). Slots not listed fire independently. | wiki✓ (Twin Guns: total rate doubles, not quadruples) |
| `PlacementFiringSequence` | list[int] | slots fired on placement/upgrade (Crows Nest, Sub submerge) | inferred |
| `AircraftList` | list[str] | aircraft towers spawned by this tower (Ace → `AcePlane.tower`, Heli → `HeliPilotAircraft.tower`) | data |
| `IsAircraft`, `AircraftRadius`, `AircraftSpeed`, `TerminateAtEndOfPath` | | aircraft movement (units UNKNOWN) | inferred |
| `AvailableFlightModes`, `InitialFlightMode`, `DefaultFlightPath`, `FlightMode` | | heli flight modes | inferred |
| `Duration` | float | lifetime of a temporary tower (PhoenixPlane 23 s) | wiki✓ |
| `Upgrades` | [[4 names],[4 names]] | path 1 / path 2 names, tier 1→4 | data |
| `UpgradePrices` | [[4],[4]] | price per tier (not cumulative) | data |
| `UpgradeGateway` | [[{Rank, XP}×4]×2] | unlock gate per upgrade: player `Rank` and an `XP` value (probably tower-XP; meaning UNKNOWN). Only tiers 3/4 of path 1 (and some tier 1s) are gated in group A. | data / UNKNOWN |
| `UpgradeDescriptions`, `ShortUpgradeDescriptions`, `Description` | str | UI text (often outdated vs data, e.g. Razor Sharp "2 extra", Spike-O-Pult "40") | data |
| `UpgradeIcons`, `UpgradeAvatars`, `Icon`, `DefaultSprite`, `SpriteUpgradeDefinition` | str | art | data |
| `Specialty` | str | Monkey-Town specialty building link (Bomb: `BombingRange.json`) | inferred |
| `CanSwitchHand`, `AnimationWeaponSlotIndex`, `PlayAllAnimationsOnFire`, `DrawWeaponsOnTop`, `UseDefaultRangeCircle` | | cosmetic/UI | inferred |

---

## 4. `.upgrades` schema

```
{ "Upgrades": [ U0 … U7 ] }      // U0–U3 = path 1 tiers 1–4, U4–U7 = path 2 tiers 1–4 (Name matches tower Upgrades[p][t])
U = {
  "Name": str,
  "IsAircraftUpgrade": bool,          // apply to the aircraft tower (AircraftList[0]) instead of the placed tower
  "TowerUpgrade": {
     "Weapons": { "<slot>": "<file>.weapon" | "" },   // install/replace (or empty with "") a weapon slot
     "Replace": { <tower field>: value }               // overwrite tower fields (CanTargetCamo, TargetingMode, FiringSequence…)
  },
  "WeaponUpgrade": W,  or  "WeaponUpgrades": [W, …]
}
W = {
  "SlotIndex": int | "SlotIndices": [int…]   // target slot(s); if neither is present → slot 0   [wiki✓: Supply Drop's slot-less
                                               //  multiplier doubles the rifle but not the 30 s ability; Tack slot-less
                                               //  cooldown cuts hit RoF but not Maelstrom]
  "Adjust":  { <weapon field>: delta },        // numeric add (CooldownTime, FireDelayTime, TargetRange)
  "Replace": { <weapon field>: value, "RequiresMinUpgradeCounters"?: [p1,p2] },
  "TaskUpgrade": [ op, op, … ]                // executed in order with a "current selection"
}
op = { "Operation": "SelectByType", "Type": <task Type> }
   | { "Operation": "SelectByLocation", "Location": [i, j, …] }  // weapon.Tasks[i].Tasks[j]…
   | { "Operation": "Adjust",  <task field>: delta | {nested dict of deltas}, "RequiresMinUpgradeCounters"?: [p1,p2] }
   | { "Operation": "Replace", <task field>: value | {nested dict}, "RequiresMinUpgradeCounters"?: [p1,p2] }
```

- `Adjust` on a nested dict (e.g. `"Movement": {"Type":"Forward","CutOffDistance":25}`) adds the numeric members; the `Type` string inside is just a matching hint (always equal to the existing type in group A).
- `Replace` with a nested dict (`Movement`) — modelled as a **deep merge** (keeps fields not mentioned, e.g. Missile Launcher keeps `CutOffDistance`). [inferred]
- `RequiresMinUpgradeCounters [a, b]`: the op only applies if the tower has path-1 tier ≥ a **and** path-2 tier ≥ b. Used to re-apply crosspath effects onto a weapon that a tier-3/4 upgrade swapped in (Triple Darts range, Glaive Riccochet damage type, Ring of Fire AoE radius, Twin Guns sprites).
- **SelectByType semantics** (important, [wiki✓]): selects **all tasks of that Type at the shallowest nesting depth where any exists** (breadth-first), not every nested match. Evidence: Sub Barbed Darts (+2 pierce via `SelectByType Projectile`) does *not* affect the nested airburst sub-darts and Airburst's `Replace NumPersists 1` doesn't either (wiki: sub-darts stay 3 pierce); Triple Darts must explicitly re-add range/pierce to its nested side darts (wiki: centre 5 pierce, sides 4). Yet nested selection works when there is no shallower match (Tack tacks inside `MultiFire`, Bomb `AreaOfEffect` inside the projectile).
- `Location` indexes the `Tasks` arrays from the weapon root: `[0]` = `weapon.Tasks[0]`, `[0,1]` = `weapon.Tasks[0].Tasks[1]`, … (checked on every group-A Location; all resolve to the intended node except where a later weapon swap changed the tree, which the designers then patch with `RequiresMinUpgradeCounters`).
- Ops whose selection is empty or whose target field is absent are no-ops (logged per tower in section 4c).

---

## 5. Upgrade-resolution model (how a combo's stats are computed)

**Rebuild model** (used for all "resolved" tables):
1. Start from the base tower (or its aircraft for `IsAircraftUpgrade`) and its `DefaultWeapons`.
2. For every owned upgrade, in file order (path 1 t1→t4, then path 2 t1→t4): apply `TowerUpgrade.Weapons` (slot swaps, fresh copy of the weapon file) and `TowerUpgrade.Replace`.
3. Then, again in file order, apply every owned upgrade's `WeaponUpgrade(s)` to the *current* slot contents; `RequiresMinUpgradeCounters` is checked against the final combo.

Evidence for each choice:
- Weapon swaps happen **before** weapon modifications: Ring of Fire (a path-1 tier-4 swap) fires every 0.202 s on the wiki = its base 1.324 s minus the tier 1–3 cooldown cuts (only possible if those cuts are applied to the swapped-in weapon). Tack 2-3 "Even Faster Shooting is +112 % for Blade Shooter" and Buccaneer "Grape Shot benefits from Faster Shooting and Longer Cannons" (bought before or after) also fit. [wiki✓]
- File order rather than purchase order: Sub "Barbed Darts has no effect when Airburst Darts is purchased" (Adjust +2 then Replace 1) regardless of order. [wiki✓]
- Final-counter conditions: Twin Guns' `[3,0]`-conditional sprite fix and Triple Darts' `[1,0]`/`[2,0]` range re-adds only make sense if evaluated against the full combo. [inferred]

Caveat: the game might actually apply upgrades incrementally at purchase time; every group-A wiki number we could check agrees with the rebuild model, but upgrade order effects were not tested in-game.

---

## 6. `.weapon` schema

Weapon root:

| Field | Meaning | Conf. |
|---|---|---|
| `Type` | weapon name | data |
| `TargetRange` | targeting radius (game units) | data |
| `CooldownTime`, `FireDelayTime` (+ optional `…Multiplier`) | see §2 attack interval | wiki✓ |
| `ManuallyFired: true` | activated **ability**; `CooldownTime` = ability cooldown | data |
| `RequiresTargetToFire` | false → fires without a target (abilities, aircraft) | inferred |
| `CanFireWithNoTargetsAndRoundInProgress` | aircraft keep firing during rounds | inferred |
| `TargetsIndependently` + `SelfTargetMode` (`Strong`, `Arc`, `AnyInRange`, `None`) + `CanSelfTargetCamo` | weapon picks its own target instead of the tower's | inferred |
| `TargetingFilter {Include/Exclude: {BloonType, TowerType, TowerMinPath, StatusEffect}}` | filters (also used on tasks) | data |
| `DisabledTasks` | indices of root tasks that never run | data |
| `DisabledOnTargetModes` | weapon off in those tower targeting modes (Sub submerge) | data |
| `ForwardFiring` | fires along heading (heli) | inferred |
| `TotalAmmo`, `RemainingAmmo` | ammo-gated weapon (Glaive Lord) refilled by `RestoreAmmo` tasks | inferred |
| `StartsOnCooldown`, `MaxShots`, `ShowRange`, `DefaultSprite`, `RotatesToTarget`, `CanTargetUnderground`, `CanSpotFromOtherTowers`, `TargetingArc` | misc | inferred |
| `Tasks` | list of task objects run when the weapon fires | data |

Task objects (all have `Type`; children in `Tasks`):

| Task `Type` | Key fields | Meaning |
|---|---|---|
| `Projectile` | `NumPersists` (pierce, −1 = ∞), `ForcePersists` (projectile is a carrier: its payload fires on contact; it never "uses" pierce on damage), `TerminateOnZeroPersists`, `CollisionType` (`Once` = each bloon hit at most once; `None` = no collisions, payload on termination), `Radius` (collision radius), `Movement`, `TasksToProcessOnCollision` / `TasksToProcessOnTerminate` (child indices run on hit / on death; default: all children on hit), `DisabledTasks`, `HasLimitedDuration`+`LimitedDuration`, `SpreadAngle`, `CollidesOnlyWithTarget`, `TerminateOnTowerRemoved`, `SpinRate`, `GraphicName`/`SpriteFile` | a moving projectile |
| `MultiFire` | `FireCount`, `InitialOffset`, `AngleIncrement` (°), `AimAtTarget` (false = fixed radial pattern), `Offsets` (spawn offsets), `ShotDelay`, `MarkIDForProjectiles` | fires its child task N times |
| `AreaOfEffect` | `Range` (radius), `MaxTargets` (−1 = ∞), `UseRangeModifier`, `CanHitLead` | applies children to bloons in radius |
| `Damage` | `Amount`, `DamageType` | damage (see §7) |
| `DamageSpread` | `Amount`, `DamageType`, `Range`, `MaxTargets` | damage pool spread over an area (First Strike) |
| `StatusEffect` | `Status` (`""` = empty placeholder, `Stun`, `CrippleMOAB`, `MoveToPath`, `TempestTornado`, `Sabotage`, `DamageOverTime`, `MultiLayerDamage`), `Duration` (s; −1 = permanent), `PercentageChance`, `SpeedScale`, `DamageRate`, `Kill`, `AllowTimeRemainingOverride`, `NumPersists`, `RangeFromTower` | applies a status |
| `RemoveStatusEffect` | `Status` (`Camo`, `Regen`) | strips a bloon property |
| `ChainTasks` | `NumPersists`, `NumJumps`, `CutOffDistance` | chain lightning |
| `TimerFire` | `TimeDelay` | delayed children |
| `TowerModifier` | `Range`, `Duration`, `NumPersists` (max towers), `ApplyToUserTower`, `ModifyNewlySpawnedTowers`, `PriorityLevel`, `TerminateOnUserUpgrade`, `TerminateOnUserTargetChange`, `TargetingFilter`, `Modifier {…}` | buff/debuff on towers. Modifier values are pairs `[a, b]`, inferred **[multiplier, additive]**: `Cooldown`, `FireDelay`, `TargetRange`, `AbilityCooldown` (wiki✓ ×0.2, ×2, ×0.85); booleans as `[true, true]` (`CanTargetCamo`); `ActiveWeapon [[slot, bool]…]`; `Display` (sprite) |
| `LaunchAircraft` | `Aircraft` (.tower), `MaxAircraft`, `UseTargetPath`, `Path`, `PathOrigin`, `PathIndex` | spawns an aircraft sub-tower |
| `Harpoon` | like Projectile | grapple (Monkey Pirates) |
| `Collectable` | `MoneyRange`, `LivesRange`, `Duration`, `CollectionRadius`, `…Multiplier`, `Movement` | pickup crate |
| `RandomFire` | `Range`, `WaitTimeRange`, `OnlyTargetPathLocations`, `OnlyTargetPlacementLocations` | fire children at a random location |
| `CreateTower` | `TowerType`, `TowerLifetime` | temporary tower (Shadow Double, inactive) |
| `BloonSpawnedEvent` | `Duration` | apply children to bloons spawned during the window |
| `RestoreAmmo` | `Amount`, `RoundRobin`, `Proxied` | refill weapon ammo |
| `ChangeSubtaskEnabled` | `ToEnable`, `ToDisable` | toggle sibling tasks |
| `RedeployTower` | — | move-a-tower ability |
| `Effect`, `TextEffect` | sprite/audio/text | cosmetic only |

Movement objects (`Movement.Type`):

| Type | Fields |
|---|---|
| `Forward` | `Speed`, `CutOffDistance` (max travel), `TerminateOnCutOffEnd`, `Direction`, `KeepOnScreen`, `SpeedDecay` |
| `Target` (homing) | `Speed`, `TurnSpeed`, `TargetRange` (seek radius), `SeekAngle`, `CutOffDistance`, `TargetMode`, `SeekNewTarget`, `TerminateOnNoTarget`, `ActivateCutOffFromSpotter` |
| `GoToTarget` (ricochet) | `Speed`, `NextTargetRange`, `DestroyWhenNoTarget` |
| `MotionCurve` (boomerang) | `Curves` (cubic Béziers), `Speed`, `AngleOffset`, `TerminateAtEndOfCurve`, `ScaleCurvesByDirection` |
| `RotateAroundTower` (Glaive Lord) | `Speed`, `Offset` (radius), `InitialAngle`, `TerminateOnCompletedRevolution` |
| `ReturnToSender` (harpoon) | `Speed`, `ReturnSpeed` |

Some projectiles carry stray top-level `Speed`/`CutOffDistance`/`FollowTarget`/`StopAtEndOfCurves`/`TerminatePastCutoff` fields (MOAB Mauler frags) — apparently legacy and probably ignored (the `Movement` block holds the real values). [inferred]

---

## 7. Damage types, statuses and immunities

`BloonDefinitions/*.bloon` — `DamageImmunity` / `StatusImmunity` (base health in parentheses):

| Bloon | DamageImmunity | StatusImmunity |
|---|---|---|
| Red/Blue/Green/Yellow/Pink/Rainbow (1) | Juggernaut, MOABMauler, Foam | CrippleMOAB, MOABSlow |
| Black (1) | **Explosive**, Juggernaut, MOABMauler, Foam | CrippleMOAB, MOABSlow |
| White (1) | Ice, Juggernaut, MOABMauler, Foam | Ice, Permafrost, IceShards, CrippleMOAB, MOABSlow |
| Zebra (1) | Ice, **Explosive**, Juggernaut, MOABMauler, Foam | Ice, Permafrost, IceShards, CrippleMOAB, MOABSlow |
| Lead (1) | **Piercing, Fire**, Juggernaut, MOABMauler | CrippleMOAB, **MoveToPath**, MOABSlow |
| Ceramic (10) | MOABMauler, Foam | CrippleMOAB, MOABSlow |
| MOAB (200) / BFB (700) / ZOMG (4000) | Juggernaut, Foam | Slow, Ice, Glue, Napalm, Regen, Camo, MoveToPath, TempestTornado, **Stun**, Permafrost, IceShards, ViralFrost, AbsoluteZero |

Consequences for group-A damage types:

| DamageType | Can damage | Cannot damage |
|---|---|---|
| `Piercing` (darts, tacks, shurikens…) | everything except Lead | Lead; **frozen** bloons per wiki (frozen is a status; rule not in data) |
| `Fire` (Sonic Boom) | as Piercing + frozen (wiki) | Lead |
| `Explosive` (bombs, fireball, pineapple, missiles) | everything except Black/Zebra | Black, Zebra (frozen: UNKNOWN) |
| `Plasma` (FMJ+ sniper, apprentice, RoF, Red Hot, Bloon Impact…) | everything | — |
| `Juggernaut` (extra 4 on Juggernaut balls) | **Ceramic only** | all others |
| `MOABMauler` (extra 9 on Mauler, +1 on Phoenix) | **MOAB/BFB/ZOMG only** | all others (incl. Ceramic) |

- `MultiLayerDamage` status on the same hit lets damage continue into child layers; without it a hit removes at most the current layer (wiki: Ballistic Missile's 4 damage "does 1 to everything else"). Sniper's `MultiLayerDamage` is filtered off for MOAB/BFB/ZOMG.
- Stun (Bloon Impact, Flash Bomb), MoveToPath (Distraction, Whirlwind, Downdraft) and TempestTornado do not affect MOAB-class; MoveToPath also not Lead. `CrippleMOAB` affects **only** MOAB-class. `Sabotage` (Ninja ability) is in nobody's immunity list.
- Camo targeting is a tower property (`CanTargetCamo`) plus per-weapon `CanSelfTargetCamo`; Sub decamo uses `RemoveStatusEffect Camo`.

---

## 8. Crosspaths and prices

- `TowerSpriteUpgradeDefinitions/<x>.json` → `UpgradeLevels` keys are two digits `"<path1 tier><path2 tier>"`. For all 11 group-A towers the keys are exactly the 21 combos with `max ≤ 4` and `min ≤ 2` (00–04, 10–14, 20–24, 30–32, 40–42). No other crosspath rule exists in the data; modes can additionally cap paths via `MaxUpgradePath1/2` (ChosenPath modes only).
- Upgrades within a path must be bought in order (tiers are cumulative in all tables) [inferred from UI/data structure].
- Cost of a combo = `BaseCost + Σ UpgradePrices[0][:p1] + Σ UpgradePrices[1][:p2]` at `PriceModifier 1.0` (`Default.mode`; Assault/ClassicRules don't change it; `RoundPriceModifier 0`).
- Sell value modelled as `SellPriceModifier (0.8) × total spent` [inferred; not verified in-game].

---

## 9. Compact attack notation used in the tower files

`Proj(p5,r3,Target,v280,d650,seekR900)` = projectile, pierce 5, collision radius 3, homing movement, speed 280, CutOffDistance 650, seek radius 900; `(force)` = ForcePersists; `life0.4s` = limited duration; `bounceR180` = ricochet range. `Multi(8×,step45°,off22.5°,unaimed,shotDelay…)` = MultiFire. `AoE(r60,max40)` = AreaOfEffect. `1 Plasma` = Damage. `status(Stun,dur2,chance0.1,speed×0.6)` = StatusEffect (`∅` = empty placeholder). `hit→[…] end→[…]` = tasks on collision / on termination; `→[…]` = children run on hit. `~~X~~(disabled)` = disabled task. `∞` = −1.

## 10. Derived metrics (section 4 of each tower file)

- `Shots/s` = 1 / interval (§2), adjusted for firing sequences (a group's cycle time is the sum of its steps' intervals) and for target mode (`DisabledOnTargetModes`). Abilities and ammo-gated weapons excluded.
- `hits/atk` = Σ over damage leaves of (MultiFire counts × projectile pierce × AoE MaxTargets); only Damage types that hurt ordinary bloons (Juggernaut/MOABMauler excluded).
- `layers/s` (crowd) = Σ(hits × Amount) × shots/s — an **upper bound** (assumes enough bloons; ignores the one-layer cap of non-MultiLayerDamage hits and overkill).
- `ST cer/s` / `ST MOAB/s` = damage per second to one ceramic / MOAB-class bloon: each projectile or AoE hits it once; top-level aimed multi-shots all hit (upper bound); unaimed/radial or nested secondary multi-shots count once; damage types the target is immune to are dropped.

## 11. Open questions (global)

1. Whether `FireDelayTime` truly adds to the attack cycle in-engine (wiki-consistent assumption).
2. Whether the game resolves upgrades exactly like the rebuild model (consistent with every checked wiki number, untested in-game).
3. `SelectByType` "shallowest match" rule — consistent with all evidence, not proven for every case (e.g. Bigger Bombs vs cluster sub-bombs).
4. Meaning of `UpgradeGateway.XP`.
5. Frozen-bloon rules per damage type (not in data; wiki says Piercing can't, Fire/Plasma can; Explosive UNKNOWN).
6. Aircraft movement units (`AircraftRadius`, `AircraftSpeed`, `RotateAroundTower.Speed`).
7. Behaviour of negative cooldowns (Heli Downdraft at 2-4 gets −0.25) and of cooldown 0 weapons — assumed clamped to one attack per frame; frame rate UNKNOWN.
8. Sell-value formula (0.8 × spent assumed).
9. Purpose of loaded-but-inactive default weapons (Ninja `ShadowDouble`, Apprentice `SeekingBolt`, Bomb `DoubleRange`, Dart explosion tasks, Boomerang 2nd boomerang, Ace strafe) — not enabled by any upgrade.
