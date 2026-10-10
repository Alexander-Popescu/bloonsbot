# Tower data schema (as used by group B towers)

Scope: Spike Factory, Glue Gunner, Ice Tower, Mortar Tower, Dartling Gun, Super Monkey, Monkey Village, Banana Farm (+ MonkeyFarmer, RoboFarmer), Monkey Engineer (+ MonkeyEngineerSentry, MonkeyEngineerSentryTier4), Bloonchipper, COBRA (`CobraMonkey`).
Game: Bloons TD Battles (multiplatform / Steam macOS 6.24). Data root: `game_data/Assets/JSON/`.
Everything below comes from those files unless marked **INFERRED** (my reading, with reasoning) or **UNKNOWN**.

Files were parsed with a lenient JSON loader (strips `//`, `/* */` comments and trailing commas). All 300+ tower/upgrade/weapon/sprite files parsed. Generator: `research/towers/_gen/group_b/engine.py` (upgrade engine) and `gen.py` (markdown writer). Hand-written sections live in `_gen/group_b/notes/<Tower>.{head,mid,tail}.md`. Regenerate with `python3 -I research/towers/_gen/group_b/gen.py`.

---

## 1. File types

| File | Location | Role |
|---|---|---|
| `<Tower>.tower` | `TowerDefinitions/` | Tower base data: cost, placement, default weapon slots, upgrade names, prices, gateways, descriptions. `CacheList.json` lists the tower files that are loaded (powers are not listed there). |
| `<Tower>.upgrades` | `UpgradeDefinitions/` | One entry per upgrade name. Says how the upgrade changes tower fields, weapon slots and weapon/task fields. |
| `<Weapon>.weapon` | `WeaponDefinitions/<Tower>/` | One attack or behaviour: timing, range, targeting filter, and a tree of **Tasks**. |
| `<Tower>.json` | `TowerSpriteUpgradeDefinitions/` | Sprite per upgrade level. Its `UpgradeLevels` keys (`"ab"`, a = path-1 tier, b = path-2 tier) list **every upgrade combination the game supports**. For all group-B towers these are: a ≤ 2 with b ≤ 4, or a ∈ {3,4} with b ≤ 2 (21 combos). This matches the 4/2 cross-path rule. |
| `*.bloon` | `BloonDefinitions/` | `DamageImmunity` and `StatusImmunity` lists. These decide what each damage type and status can affect (section 5). |
| `Default.mode` | `GameModeDefinitions/Default/` | Global rules that matter for towers: `SellPriceModifier` 0.8, `PriceModifier` 1.0, `CollectableIncomeMul` 1.0, `MonkeyTownIncomeMultiplier` 0.2, `GiveCashTimer` 6.0. |

## 2. Tower file fields (`.tower`)

| Field | Meaning | Status |
|---|---|---|
| `TypeName` | Internal ID. The weapon folder has the same name. | data |
| `BaseCost` | Price to place, in $. | data |
| `RankToUnlock` | Player rank needed to unlock the tower. | INFERRED from the name |
| `DefaultWeapons` | Weapon file per **slot index**. `""` is an empty slot. Upgrades refer to slots by index. | data |
| `ActiveWeaponSlots` | Whether each slot fires on its own. `false` slots are triggered by something else: a status (IceShards/ViralFrost), an ability (`EnableWeaponSlot`), the `EnableSlot` upgrade op, or a sacrifice. Slots past the end of the list: treated as active (ASSUMPTION). | INFERRED |
| `TargetingMode` | Default targeting: `First`, `Any`, `AnyInRange`, `None`, `ManualActive` (Mortar: player picks a ground point), `ManualPassive` (Dartling: fires toward the player's pointer). | INFERRED from names and behaviour |
| `TargetsManually`, `TargetIsWeaponOrigin` | Manual-target towers; the projectile origin is the chosen point. | INFERRED |
| `CanTargetCamo` | Camo detection for the whole tower. Upgrades can turn it on with `TowerUpgrade.Replace`. | data |
| `RotatesToTarget` | Whether the sprite turns toward the target. Cosmetic. | INFERRED |
| `CanBePlacedInWater` / `OnLand` / `OnPath` | Placement surfaces. Every group-B tower is land only and off-path. | data |
| `UseRadiusPlacement`, `PlacementRadius`, `PlacementW`, `PlacementH` | Footprint. If `UseRadiusPlacement` is true, it is a circle of `PlacementRadius`; otherwise a `W×H` rectangle (Banana Farm 39.9×39.9, Mortar 40×20). | INFERRED |
| `CanBeOverlapped` | The sentry can be placed overlapping other towers. | INFERRED |
| `Upgrades[2][4]` | Upgrade names per path and tier; they link to entries in `.upgrades`. | data |
| `UpgradePrices[2][4]` | $ per tier. | data |
| `UpgradeGateway[2][4]` | `{Rank, XP}` per tier. Only path 1 tiers 1, 3 and 4 have non-zero values (COBRA: only path 1 tier 1, XP 5000). Probably an unlock requirement: player rank and/or some XP/medallion amount. **UNKNOWN** what XP counts. | UNKNOWN |
| `UpgradeDescriptions` | In-game text. Sometimes disagrees with the data, e.g. Bloon Liquefier "twice every second" vs `DamageRate` 0.1. | data |
| `FiringSequence`, `FiresWeaponsInSequence`, `PlacementFiringSequence` | Slot grouping and order. `PlacementFiringSequence` = slots fired once when the tower is placed or upgraded (Temple sacrifice slot 9). Exact semantics **UNKNOWN**. | INFERRED |
| `SkipFirstFrameWhenFiring`, `DontResetAnimation`, `PlayAllAnimationsOnFire`, `AnimationWeaponSlotIndex` | Animation only. | INFERRED |
| `ConfirmLevel4FirstUpgrade` | UI confirmation before buying a tier 4 (Super Monkey). | INFERRED |
| `CanBePlacedMultipleTimes`, `CanUpgradeInMenu` | Farmer consumables: only one per game; no upgrade menu. | INFERRED |

## 3. Weapon file fields (`.weapon`)

| Field | Meaning | Status |
|---|---|---|
| `TargetRange` | Acquisition range, in game units. | data |
| `CooldownTime` | Seconds between shots. | units: see section 6 |
| `FireDelayTime` | Wind-up delay in seconds before the shot comes out. **Attack interval = CooldownTime + FireDelayTime.** Evidence: (a) the wiki says the base Glue Gunner fires once per second, and its data is 0.8 + 0.2; (b) Glue Hose "more than 3× as fast" fits (0.0857+0.2) = 0.286 s (3.5×) but not 0.0857 alone (9.3×); (c) Jungle Drums, Overclock and Call to Arms scale both fields by the same factor. | INFERRED |
| `CooldownTimeMultiplier`, `FireDelayTimeMultiplier` | Multipliers on the two fields above (Bloonchipper). | INFERRED |
| `ManuallyFired` | Activated ability; `CooldownTime` is its cooldown. | data / INFERRED |
| `StartsOnCooldown` | The first use only becomes available after one full cooldown. | INFERRED |
| `RequiresTargetToFire`, `CanFireWithNoTargetsAndRoundInProgress` | Whether the weapon fires with no bloon in range (spikes, mortar, dartling, foam: yes). | INFERRED |
| `AllowFiringOnlyOnRoundStart` + `MaxShots` | Fires `MaxShots` times per round, starting at round start, one shot per `CooldownTime` (bananas, bank deposits, Wired Funds). | INFERRED (confirmed for bananas and bank by the wiki) |
| `FiresOnRoundEnd` | Fires once when a round ends (Monkey Bank income). | INFERRED |
| `TotalAmmo`, `RemainingAmmo`, `RestoreAmmo`, `ReloadOnRoundStart`, `DisableSlotWhenOutOfAmmo` | Limited shots. Ammo is restored by a task (trap emptied, Rocket Storm) or at round start (Attrition). | INFERRED |
| `TargetingFilter` | `Include`/`Exclude` by `BloonType` or `StatusEffect` (or `TowerType` for modifiers). | data |
| `TargetsIndependently` | The slot chooses its own target (Robo arms, temple sub-weapons). | INFERRED |
| `SelfTargetMode` | Targeting override for the slot (`Strong` = strongest bloon; `None`). | INFERRED |
| `CanSelfTargetCamo`, `CanTargetUnderground` | The slot can hit camo, or bloons in tunnels, even if the tower cannot. | INFERRED |
| `DisabledTasks` | Indices of top-level tasks that do not run. | data |
| `UseBloonStore`, `BloonStoreCap` | Bloonchipper's internal store of sucked-in bloons. The default cap is not in the files (**UNKNOWN**). | INFERRED |
| `MaxMoney`, `InterestMultiplier` | Monkey Bank capacity and interest factor per round. | data |

## 4. Task tree (inside `Tasks` arrays)

Each task has a `Type`, its own fields, and optionally child `Tasks`.

| Task `Type` | Key fields | Meaning |
|---|---|---|
| `Projectile` | `NumPersists` = **pierce** (-1 = unlimited); `ForcePersists`; `CollisionType` (`Once` = each bloon hit once, `Continual` = stays on the ground and keeps colliding, `None` = no collision); `Radius` = hitbox; `Movement`{`Type` Forward/MotionCurve/ReturnToSender, `Speed` units/s, `CutOffDistance` = max travel, `SpeedDecay`}; `HasLimitedDuration`+`LimitedDuration` = lifetime in s; `RemoveOnRoundEnd`; `OnlyCollidePastCutOff` (spikes only collide after landing); `SpreadAngle` = random aim cone in degrees; `IgnoreStatusEffect` | Physical projectile. Children run on collision. |
| `TasksToProcessOnCollision` / `TasksToProcessOnTerminate` | lists of child indices | Which children run on each hit, and which run once when the projectile is used up or expires (Spiked Mines explosion). If the collision list exists, children not in it do not run on hit (Glue Gunner splatter until Glue Splatter adds index 1). |
| `MultiFire` | `FireCount`, `AngleIncrement`, `InitialOffset`, `Offsets`, `AimAtTarget`, `ShotDelay` | Fires the child `FireCount` times (spread pattern). |
| `RandomFire` | `Range`, `OnlyTargetPathLocations`, `OnlyTargetPlacementLocations`, `MinimumRange`, `FireFullRange`, `WaitTimeRange` | Picks a random point within `Range` (on the path, or on placeable ground for sentries) and runs the children there. |
| `AreaOfEffect` | `Range`, `MaxTargets` (-1 = all), `Duration` | Applies the children to up to `MaxTargets` bloons in radius. |
| `Damage` | `DamageType`, `Amount` | Removes `Amount` layers (health) from each bloon hit, if the bloon is not immune to `DamageType`. |
| `StatusEffect` | `Status`, `Duration` s, `NumPersists` (= how many layers the status survives; -1 = all layers), `SpeedScale` (speed multiplier, 0.5 = half speed), `DamageRate` (seconds between DoT ticks; -1 = none), `InitialTimer`, `IgnoreImmunity`, `Kill`, diminishing-return fields | Applies a status. An empty `Status` is a placeholder that an upgrade fills in (Permafrost, Napalm, SignalFlare, IceShards, ViralFrost). |
| `MultiLayerDamage` (a status) | – | INFERRED: lets a multi-damage hit carry through layers (damage spills into children) instead of only popping the top layer. Always paired with Amount > 1 or AoE damage. |
| `RemoveStatusEffect` | `Status` | Removes a status (e.g. tier-3 glue replaces normal glue). |
| `Collectable` | `MoneyRange`[min,max], `MoneyMultiplier`, `Duration` s before it disappears, `CollectionRadius`, `Bank`, `AutoCollect`, `ClickOnly`, `GivesCashWhenExpired`, `BonusMultiplierForManualCollection`, `LivesRange`, `MoneyRangeIncreasePerRound`, `LimitHealth` | Cash or lives pickup. |
| `IncomeChange` | `MoneyRange` | Adds to the player's **income** (the eco paid every `GiveCashTimer` = 6 s). INFERRED from the name; matches the wiki ("increases the player's income at the end of each round by 30"). |
| `CollectCollectables` | `Range`, `Speed`, `CollectionDelay` | Auto-collects pickups in range (farmers; Bloonchipper's unused slot 1). |
| `TowerModifier` | `Range`, `UseRangeModifier`, `Duration`, `PriorityLevel`, `ReplacesPriorityLevel`, `TerminateOnUserUpgrade`, `ApplyToUserTower`, `TargetingFilter`, `Modifier`{…} | Buff aura or buff ability on towers in range. See the modifier glossary below. |
| `CreateTower` | `TowerType`, `TowerLifetime` s, `UseParentTowerUpgradeLevel` | Spawns a sub-tower (sentries). |
| `EnableWeaponSlot` / `RestoreAmmo` | `SlotIndex`, `Amount` | Turns on a slot or refills its ammo (Rocket Storm, Bloon Trap). |
| `RayIntersect` | – | Beam: hits every bloon on the line (Ray of Doom). INFERRED. |
| `ChainTasks` | `NumPersists`, `NumJumps`, `CutOffDistance` | Chaining beam (Energy Beacon). INFERRED. |
| `RBEProjectile` | `MaxRBE` | Bloon Trap: absorbs bloons until `MaxRBE` (red bloon equivalents) is reached. |
| `TrapBloon`, `Sacrifice`, `BloonAdjustment`, `BoostReducer`, `PlayerDamage`, `TransferGame`, `OverclockTask`, `TimerFire`, `ShredBloon`/`BloonChipperSuck`/`VacStatus` statuses | – | Special behaviours coded in the game. Only their parameters are in the data (see each tower page). |
| `Effect`, `TextEffect`, `AddChildSprite` | – | Visual/audio only. |

### Modifier glossary (`TowerModifier.Modifier`)
Values are pairs `[a, b]`. **INFERRED** meaning: `stat → stat × a + b`. Evidence: Monkey Fort says "+1 pierce" and has `PoppingPower [1,1]` (×1 + 1); Call to Arms says "increases pierce" and has `[2,0]` (×2); Monkey Beacon says "+15 % range" and has `TargetRange [1.15,0]`. For booleans (`[true,true]`) the pair just grants the flag.

| Key | Meaning |
|---|---|
| `Cost` | Price multiplier for towers and upgrades bought inside the radius (0.9 = 10 % discount). |
| `TargetRange` | Range multiplier. |
| `Cooldown`, `FireDelay` | Multipliers on CooldownTime and FireDelayTime (0.8696 = 1/1.15 → 15 % faster). |
| `PoppingPower` | Pierce (×a + b). |
| `CanTargetCamo`, `CanPopAllBloons` | Grant camo detection, or ignore damage immunities (MIB). |
| `AbilityCooldown` | Ability cooldown multiplier (0.7). |
| `CashPerPop` | `[1.0, 0]` on Monkey Town, which is a no-op under the ×a+b reading. Monkey Town's 20 % income bonus probably comes from `MonkeyTownIncomeMultiplier: 0.2` in Default.mode. **UNKNOWN.** |
| `EnabledSubtasks`, `Display`, `BaseDisplay` | Temple: switches attack sub-tasks and sprites. |

## 5. Damage types and what they can hit (from `BloonDefinitions/*.bloon` → `DamageImmunity`)

| DamageType | Bloons immune (cannot be damaged) | Notes |
|---|---|---|
| `Piercing` (sharp) | Lead | Frozen bloons are immune to sharp ("Frozen bloons are immune to sharp objects", IceTower description). The rule is hard-coded; no data field. |
| `Fire` (lasers, 9-inch nails, ice shards) | Lead | Upgrade text says Fire "pops frozen bloons" (Laser Cannon, 9-inch nails). |
| `Explosive` | Black, Zebra | |
| `Ice` | White, Zebra | |
| `IceViral` | none listed | Viral Frost's damage type is in no immunity list. |
| `Plasma` | none | Pops everything. |
| `Juggernaut` | everything except **Ceramic** | Bonus damage that only works on ceramics (Spiked Ball). |
| `MOABMauler` | everything except **MOAB, BFB, ZOMG** | MOAB-class bonus (MOAB-SHREDR, Spike Storm, Pop and Awe, temple explosions). |
| `Foam` | everything except **Lead** | Cleansing Foam pops leads only. |

Status immunities: MOAB/BFB/ZOMG are immune to Slow, Ice, Glue, Napalm, Regen, Camo, MoveToPath, TempestTornado, Stun, Permafrost, IceShards, ViralFrost and AbsoluteZero. They are **not** immune to StrongGlueTop/StrongGlueBottom, VacStatus, BloonChipperSuck or MultiLayerDamage. White and Zebra are immune to Ice, Permafrost and IceShards. Lead is immune to MoveToPath. Every bloon is immune to CrippleMOAB and MOABSlow, except MOAB-class.
Camo: a tower without camo detection cannot target camo bloons. Ground spikes and AoE presumably still hit them (standard BTD behaviour; **UNKNOWN** for this game).

## 6. Units, and how they were determined

| Quantity | Unit | Evidence |
|---|---|---|
| Times (`CooldownTime`, `FireDelayTime`, `Duration`, `LimitedDuration`, `TowerLifetime`, `DamageRate`, ability cooldowns) | **seconds** | Descriptions match the numbers: Long Life Bananas "25 seconds instead of 15" = `Duration` 15 → +10; Supa-Vac "8 seconds" = `VacStatus Duration 8`; Overclock "60 seconds" = 60; Call to Arms "10 seconds" = 10; Pop and Awe "5 seconds" = 5; Attrition "every 15 seconds" = 15; Fast Engineering 10 → 5 s matches the wiki. Ray of Doom `0.033333` = 1/30 s. |
| Ranges, radii, `CutOffDistance`, `Placement*` | game units (map coordinates, pixel-like) | No conversion to screen pixels is in these files. A 1000 range means "whole screen" (abilities). |
| `Movement.Speed` | game units per second | INFERRED (same time base). |
| Money | $ | |
| Game tick length | **UNKNOWN** | TechTerror `CooldownTime` 0.017 (≈1/60) and Ray of Doom 0.033 (1/30) suggest the effective minimum interval is one tick. Tech Terror + Plasma Blasts gives a negative cooldown (−0.017), so it fires every tick. |

## 7. How upgrades are applied (engine model)

Upgrade entry fields:
- `TowerUpgrade` / `TowerUpgrades[]`:
  - `Weapons {slot: file|""}` replaces or removes a weapon in a slot.
  - `Replace {towerField: value}` sets a tower field (e.g. CanTargetCamo).
  - `Adjust {field: delta}` adds to a tower field.
  - `EnableSlot n` activates slot n.
- `WeaponUpgrade` / `WeaponUpgrades[]`:
  - Targets slots via `SlotIndex` or `SlotIndices`. With neither, the engine uses slot 0 (ASSUMPTION; every such case in group B only makes sense for slot 0).
  - `Adjust {field: delta}` adds to weapon fields (numbers add; nested dicts add per key; lists are appended).
  - `Replace {field: value}` overwrites weapon fields.
  - `TaskUpgrade[]` is a small script:
    - `SelectByType {Type}` selects **all tasks of that type at the shallowest depth where any exists**. This is group A's rule (`_schema_group_a.md` §4, backed by the wiki for the Sub/Triple Darts cases); adopted here for consistency.
    - `SelectByLocation {Location:[i,j,…]}` selects `Tasks[i].Tasks[j]…`.
    - `Adjust`/`Replace` then apply to the selection.
- `RequiresMinUpgradeCounters [p1, p2]` on any op or tower-upgrade item: applies only if path-1 tier ≥ p1 and path-2 tier ≥ p2.

**Rebuild model (INFERRED, used for all generated tables):** for combo a/b the engine:
1. applies all `TowerUpgrade` slot changes of path-1 tiers 1..a, then path-2 tiers 1..b;
2. loads fresh weapon files;
3. re-applies **every** owned upgrade's weapon ops, in the same order.

Evidence that the game rebuilds like this:
- Banana Farm's More Bananas / Plantation add `MaxShots` to slot 1, which only exists after Monkey Bank. The wiki confirms the 45 → 49 → 63 crosspath packets.
- Spike Factory's Faster Production lists cooldown cuts for the SHREDR (slot 1) and Mines (slot 2) weapons, bought later.
- Ray of Doom's upgrade re-`Replace`s CooldownTime (needed because Faster Barrel Spin and Laser Cannon get re-applied to the new weapon).
- Glue Soak/Corrosive Glue target the Glue Strike slot.

**Consistency with group A** (`_schema_group_a.md` §5, generator `research/towers/_gen/gen_towers.py`): same model — weapon swaps first, then weapon ops in file order (path 1 t1→t4, then path 2), `RequiresMinUpgradeCounters` checked against the final combo, interval = Cooldown + FireDelay, combos from `UpgradeLevels`.
- Group-B data supports the model independently (the evidence above). I found **no contradiction**.
- I did not reuse the group-A generator. My engine (written before group A finished) produces the same resolution; only the notation differs.
- Minor difference: group A deep-merges a `Replace` given a nested dict; my engine replaces the whole value. No group-B upgrade uses a nested-dict `Replace`, so no numbers differ.

**Ambiguities that change numbers** (both listed per tower):
1. Order: file order (path 1 then path 2; engine and group A) vs purchase order. This only matters when two upgrades `Replace` the same field (Bloonchipper Suckier 0.75 vs Triple Barrel 0.33 multiplier).
2. `SelectByType` when several matching tasks are **siblings at the same depth**. The shallowest-depth rule selects all of them; a "first match only" engine would select one. It matters only for:
   - White Hot Spikes on SpikeBall/MOAB-SHREDR/Spike Storm: with all siblings, their Juggernaut/MOABMauler bonus becomes Plasma.
   - Enhanced Freeze on the Ice Tower: with all siblings, it also adds +0.57 s to the Permafrost and viral placeholder statuses.
   - Tables use the shallowest-all rule (consistent with group A).

## 8. Tower files covered by neither group A nor the powers agent
| File | What it is |
|---|---|
| `TowerDefinitions/TestTower.tower` + `WeaponDefinitions/TestTower/TestWeapon.weapon` | Developer test tower (`BaseCost` 9001, `RankToUnlock` 1337, all upgrade prices 0, old-style weapon fields `PierceValue`/`ProjectileSpeed`). It is in `TowerDefinitions/CacheList.json`, but it is not a real loadout tower. |
| `WeaponDefinitions/TestAircraft/` (`MonkeyAce.weapon`, `TestAircraft.weapon`) | Weapon folder with **no** `.tower` file. Test content. |
| `TowerDefinitions/HeliPilotAircraft.tower` (+ `WeaponDefinitions/HeliPilotAircraft/`) | Heli Pilot's aircraft sub-tower. Belongs with group A's Heli; listed here in case it was not assigned. |
| `MonkeyFarmer`, `RoboFarmer`, `MonkeyEngineerSentry`, `MonkeyEngineerSentryTier4` | Covered in this group (banana_farm.md, monkey_engineer.md). |

All other `.tower` files are group A (Dart, Tack, Boomerang, Bomb, Sniper, Ninja, Apprentice, Buccaneer/AircraftCarrier, Sub, Ace/AcePlane/PhoenixPlane, Heli) or powers (Power, TowerPower, BloonPower, EconomyPower, SabotagePower, TrackPower_*, RoadSpikes, ExplodingPineapple, SupplyDropPlane).

## 9. Derived columns used on tower pages
- **Total cost** = `BaseCost` + Σ `UpgradePrices` of the owned tiers. Multiply by the mode `PriceModifier` (1.0 in Default.mode; Easy 0.85 / Medium 1.0 / Hard 1.08 exist under `GameModeDefinitions/Difficulty/`; which applies to Assault is UNKNOWN). Multiply by 0.9 for each applicable Village discount; stacking is UNKNOWN.
- **Sell** = 0.8 × total spent (`SellPriceModifier`).
- **Ideal dmg/s** = Σ over Damage tasks of `Amount × hits-per-attack ÷ interval`. Hits per attack = FireCount × pierce, or AoE MaxTargets, for on-collision tasks; ×1 for on-expire tasks. It is an upper bound in layers per second: it assumes every pierce/AoE slot is filled and ignores travel time, immunities, `MultiLayerDamage` carry-over, DoT ticks, statuses and buffs. ∞ means unlimited pierce or targets.
