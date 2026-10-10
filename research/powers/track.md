# Track Powers (category `Track`)

Part of [../powers.md](../powers.md). Sources: `PowerDefinitions/TrackPower_*.power`, `TowerDefinitions/TrackPower_*.tower`, `WeaponDefinitions/TrackPower_*/TrackPower_*.weapon`.

Common to all track powers:
- `TargetingSide: Self`.
- `PlacementMode: Tower` powers are dragged onto the map like a tower and use the placement flags of their `.tower` file. `InstantUse` powers fire immediately.
- Every track "tower" has `FireWeaponAndDestroy: true`: it fires its weapon once and the tower object disappears. Only the projectile, glue blob or lightning effect remains.
- Every track tower has `BaseCost: 1` and `RankToUnlock: 5`. Whether a $1 in-match charge actually applies is **UNKNOWN**; the wiki lists no cash cost.
- The tower files carry `LimitedAmount` values that do not match `Count`, e.g. Pineapples LimitedAmount 10 vs Count 15. Their meaning, possibly a cap on simultaneous objects, is **UNKNOWN**.

## Base stats

| Internal name | Display name | Tier (path) | Unlock XP | Requires | Uses | MaxCooldown | MinCooldown | x0.5556 | Placement | Tower `LimitedAmount` |
|---|---|---|---|---|---|---|---|---|---|---|
| `TrackPower_RedHotSpikes` | Red Hot Spikes | T1 (base) | n/a (no `UnlockCost`) | - | 3 | 0 | 0 | 0 | Tower: path only, radius 8 | 3 |
| `TrackPower_BetterBundles` | Better Bundles | T2 (path 1) | 500 | TrackPower_RedHotSpikes | 3 | 0 | 0 | 0 | path only | 3 |
| `TrackPower_EvenBetterBundles` | Even Better Bundles | T3 (path 1) | 2500 | TrackPower_BetterBundles | 3 | 0 | 0 | 0 | path only | 3 |
| `TrackPower_BestBundles` | Best Bundles | T4 (path 1) | 5000 | TrackPower_EvenBetterBundles | 3 | 0 | 0 | 0 | path only | 3 |
| `TrackPower_SpikeStorm` | Spike Storm | T5 (path 1) | 7500 | TrackPower_BestBundles | **2** | 30 | 15 | 16.67 | InstantUse (`PlacementPosition` [120, 160]) | 1 |
| `TrackPower_MonkeyGlue` | Monkey Glue | T2 (path 2) | 500 | TrackPower_RedHotSpikes | 3 | 0 | 0 | 0 | path only | 3 |
| `TrackPower_LotsOfGlue` | Lots of Glue | T3 (path 2) | 2500 | TrackPower_MonkeyGlue | **2** | 0 | 0 | 0 | path only | 5 |
| `TrackPower_MonkeyAcid` | Monkey Acid | T4 (path 2) | 5000 | TrackPower_LotsOfGlue | 3 | 0 | 0 | 0 | path only | 4 |
| `TrackPower_GlueStorm` | Glue Storm | T5 (path 2) | 7500 | TrackPower_MonkeyAcid | **2** | 20 | 10 | 11.11 | InstantUse | 1 |
| `TrackPower_ExplodingMegaPineapples` | Exploding Mega Pineapples | T2 (path 3) | 500 | TrackPower_RedHotSpikes | **15** | 0 | 0 | 0 | Tower: anywhere (land/water/path) | 10 |
| `TrackPower_LightningBolts` | Lightning Bolts | T3 (path 3) | 2500 | TrackPower_ExplodingMegaPineapples | 3 | 4 | 1 | 2.22 | Tower: flags `CanBePlacedOnLand: true`, `CanBePlacedOnPath: false`, `CanBePlacedInWater: false` but also `CanBePlacedAnywhere: true` (wiki: "placed anywhere on the player's side") | 2 |
| `TrackPower_Juggerlanche` | Juggerlanche | T4 (path 3) | 5000 | TrackPower_LightningBolts | **2** | 8 | 4 | 4.44 | InstantUse | 1 |
| `TrackPower_Shield` | Shield | T5 (path 3) | 7500 | TrackPower_Juggerlanche | **1** | 30 | 15 | 16.67 | InstantUse (`HasInitialCooldown: false`) | 1 |

`Modes/Assault.mode` sets `RedHotSpikesLimit: 5`. Its semantics are **UNKNOWN** (see powers.md).
Shield is banned in `Modes/SuddenDeath.mode`, not in our mode.

## Exact effects

| Power | Weapon values | Plain meaning |
|---|---|---|
| Red Hot Spikes | Projectile `NumPersists` 20, Damage Plasma 1, `CollisionType: Continual`, `RemoveOnRoundEnd: false`, `RemoveAfterRoundStart: 2` | a pile of 20 spikes, each pops 1 layer. Plasma pops lead and all types. `CanTargetCamo` is set on the tower. The wiki says "does not expire on its own", but `RemoveAfterRoundStart: 2` suggests removal after 2 round starts; **UNKNOWN**. |
| Better / Even Better / Best Bundles | same, `NumPersists` 30 / 40 / 50 | 30 / 40 / 50 spikes |
| Spike Storm | `MultiFire` `FireCount` 200 x `RandomFire` (`OnlyTargetPathLocations`, range 1000). Each pile: `NumPersists` 3, `LimitedDuration` 7.5 s, radius 25, Damage Plasma 1 + `MOABMauler` 2 | 200 piles of 3 spikes scattered randomly over your whole track, lasting 7.5 s. Extra damage vs MOAB-class: data says MOABMauler 2, wiki says "+3"; **discrepancy**. |
| Monkey Glue | Projectile `NumPersists` 40, `IgnoreStatusEffect: [Glue]`. StatusEffect Glue: `Duration` 11.428, `DamageRate` 2.29, `SpeedScale` 0.5. `LimitedDuration` 70 but `HasLimitedDuration: false` | a blob with 40 pierce. Glued bloons move at 50% and take 1 damage every 2.29 s for 11.428 s (about 5 damage). It skips already-glued bloons. The wiki says non-MOAB only and lasts 70 s; data has the 70 s limit disabled, **UNKNOWN**. |
| Lots of Glue | same as Monkey Glue, `NumPersists` 80 | 80-pierce blob, 2 uses |
| Monkey Acid | `NumPersists` 35, glue `DamageRate` 0.5 | 35-pierce blob. Damage every 0.5 s for 11.428 s (about 22 damage) |
| Glue Storm | `AreaOfEffect` range 1000, `Duration` 3, `MaxTargets` -1. Glue `Duration` 22.86, `DamageRate` 2.29, `SpeedScale` 0.5. Weapon filter: Red..Ceramic only, not already glued, `CanSelfTargetCamo`, `CanTargetUnderground` | every non-MOAB bloon on your side, plus any entering in the next 3 s, is glued: 50% speed, 1 damage per 2.29 s for 22.86 s (about 10 damage). Hits camo and tunnelled bloons. |
| Exploding Mega Pineapples | `TimerFire` `TimeDelay` 1.0 s, then `AreaOfEffect` range 100, `MaxTargets` 40: Damage Explosive 2 + `MultiLayerDamage` | explodes 1 s after placement, 2 damage to up to 40 bloons in a radius of 100. The tower description says "after 3 seconds", but the weapon says 1.0 s (wiki agrees with 1 s). Explosive type: the wiki says it cannot damage Black bloons. |
| Lightning Bolts | `FireOverTime` `Duration` 7, `Tick` 0.5. `ChainTasks` `NumPersists` 4, `NumJumps` 3, `CutOffDistance` 240. Damage Plasma 2 (no MultiLayer). Range 10000 | 14 bolts over 7 s, each hitting a chain of up to 4 bloons for 2 damage, targeting First. No layer soak: effectively 1 damage per hit except on Ceramic/MOAB-class (wiki). |
| Juggerlanche | `ScreenWipe` `Count` 15 over `Duration` 0.5 s. Projectile `NumPersists` 10000, radius 23, speed 560 x [0.75–1.25], `CutOffDistance` 500, Damage Plasma 1 + `Juggernaut` 4, `CollisionType: Once` | 15 near-unlimited-pierce juggernauts sweep the screen. What the extra "Juggernaut 4" damage type does is **UNKNOWN**. |
| Shield | `CreateAtPathPoint` → `RBEProjectile` `MaxRBE` 200, `MinRequiredPathTraversal` 0.8, `CollisionType: Once`, filter all types incl. MOAB/BFB/ZOMG. Damage Plasma 1 + `RBEDamage` status | one shield per exit absorbs up to 200 RBE, then breaks. It only hits bloons at ≥80% of path traversal, i.e. about to exit (wiki: ignores bloons that are leaving an entrance on overlapping maps). It does not expire. How a single bloon worth more than 200 RBE is handled (partially damaged?) is **UNKNOWN**. |

## Counter-play

Analysis, not data.

| Opponent uses | Counter (as attacker) |
|---|---|
| Spikes / Bundles (20–50 pierce, 1 dmg each) | Spikes are pierce-limited. Ceramics (many layers each) and MOAB-class soak a pile fast. Send a cheap "pile-clearing" wave first. Spikes persist across rounds, so assume they are there until you see them gone. |
| Spike Storm | 7.5 s of track-wide spikes: delay the send 8 s. 2 uses. |
| Glue / Lots of Glue / Monkey Acid / Glue Storm | Glue never affects MOAB-class. Glue skips already-glued bloons, so a lead-in wave wastes pierce. Glue Storm lasts 3 s of application; send after it. |
| Exploding Mega Pineapples (15 uses) | 40 targets, 2 damage, explosive (no Black). Black/Zebra or spread-out sends reduce it. |
| Lightning Bolts | Low damage per hit (1 effective on non-ceramic). Dense Ceramic/MOAB sends are mostly unaffected. |
| Juggerlanche | A full-screen wipe with 2 uses. Bait it with a medium send, then commit the big one. |
| Shield (1 use, 200 RBE per exit) | Their first ≈200 RBE of leaks per exit is absorbed. Pad the rush with 200+ RBE extra, or bait it with a cheap leak first. |

Using them ourselves: place spikes or glue near the end of the track or at chokepoints. Pineapples are anywhere-placeable with a 1 s fuse, so drop them in front of a dense group. Lightning Bolts: the placement flags conflict (land-only vs `CanBePlacedAnywhere`). The wiki says anywhere; land is the safe choice. Shield is a single-use "save the game" at the exit. Fire it when a leak is imminent.
