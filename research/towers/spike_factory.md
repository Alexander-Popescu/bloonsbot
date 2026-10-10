# Spike Factory (`SpikeFactory`)

Sources: `TowerDefinitions/SpikeFactory.tower`, `UpgradeDefinitions/SpikeFactory.upgrades`, `WeaponDefinitions/SpikeFactory/*.weapon`, `TowerSpriteUpgradeDefinitions/SpikeFactory.json`. Schema, units, damage-type table: `_schema_group_b.md`.

## Summary
- Costs $500. Land only. Circular footprint, radius 12. Unlocks at rank 19. **Camo: yes** (spikes on the track). `TargetingMode` `Any`.
- **Attack (slot 0 `SpikeFactory.weapon`):**
  - Every 2.29 s, puts a pile of road spikes at a random **on-path** point within 100 units (`RandomFire Range 100`, `UseRangeModifier` true, so Village range buffs enlarge it).
  - It fires even with no bloons present (`CanFireWithNoTargetsAndRoundInProgress`).
  - Pile: pierce 5, **Piercing 1** (cannot pop lead or frozen), `CollisionType Continual`.
  - The pile flies to its spot (motion curve, speed 115) and only collides after landing (`OnlyCollidePastCutOff`).
  - It lasts 20 s (`LimitedDuration`) and is **not** removed at round end (`RemoveOnRoundEnd` false).
- **Slots:** 0 = SpikeFactory/SpikeBall (removed at 4/x and x/3+), 1 = MOAB-SHREDR (x/3+), 2 = Spike Mines (4/x), 3 = Spike Storm ability (x/4).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Bigger Stacks ($500) | +5 pierce on slots 0, 1, 3 (piles 10; spiked balls 15 → 20; SHREDR 10; Storm 10). Mines (slot 2) are not listed: 16. |
| P1T2 White Hot Spikes ($500) | Slots 0, 1, 3 damage → **Plasma** (lead and everything). See the multi-match ambiguity below. |
| P1T3 Spiked Ball Factory ($2400) | Slot 0 → `SpikeBall.weapon`: pierce 15 (+5 = 20), Plasma 1 + **Juggernaut 2** (Juggernaut damages only ceramics → 3 per hit on ceramics), range 105, 2.29 s. |
| P1T4 Spiked Mines ($9000) | Slot 0 removed; slot 2 `SpikeMines.weapon`: every 1.0 s, a mine with pierce 16, Plasma 1 per hit. **When used up or expired** (20 s): explosion AoE radius 86.25, max 40 bloons, **Plasma 5 + MultiLayerDamage + Napalm** (tick every 2 s for 6 s). |
| P2T1 Faster Production ($500) | Cooldown −0.861 (slot 0: 2.29 → 1.429), −0.7 (SHREDR), −0.3 (Mines: 1.0 → 0.7). The wiki says "~37.6 %" (= 0.861/2.29) ✔ and 30 % for mines ✔. |
| P2T2 Even Faster Production ($750) | Cooldown −0.569 (slot 0 → **0.86**), −0.35 (SHREDR → **0.675**), −0.2 (Mines → **0.5**). |
| P2T3 MOAB-SHREDR Spikes ($2400) | Slot 0 removed; slot 1 `MOABSHREDR.weapon` (file cooldown 1.725 → 0.675 after both speed tiers): pile pierce 5 (10 with Bigger Stacks), Piercing 1 + **MOABMauler 3** (4 per hit vs MOAB/BFB/ZOMG), 20 s. No `OnlyCollidePastCutOff` on these piles. |
| P2T4 Spike Storm ($6000) | Ability, **cooldown 30 s**, `ManuallyFired`: 180 piles at random on-path points over the whole map (range 1000). Each pile: pierce 5 (+5 with Bigger Stacks), radius 25, Piercing 1 + MOABMauler 3 (Plasma with White Hot), life 8 s, random landing delay up to 1 s, speed 155. |

**Multi-match ambiguity (White Hot Spikes):** the upgrade does `SelectByType Damage → Replace DamageType Plasma`.
- If the game applies it to **all** Damage tasks at the shallowest depth (engine and group-A rule; the two Damage tasks are siblings): SpikeBall's Juggernaut 2 and SHREDR/Storm's MOABMauler 3 become **Plasma**, so they hit every bloon (3 or 4 damage per hit to all).
- If it applies to the first Damage task only: the bonuses stay ceramic-only / MOAB-only.
- UNKNOWN; the tables below show the all-siblings result.

## Base stats — `SpikeFactory` (TowerDefinitions/SpikeFactory.tower)

| Field | Value |
|---|---|
| TypeName | "SpikeFactory" |
| Description | "Each round generates piles of road spikes that can pop 5 bloons each." |
| BaseCost | 500 |
| RankToUnlock | 19 |
| DefaultWeapons | ["SpikeFactory.weapon"] |
| TargetingMode | "Any" |
| TargetsManually | false |
| TargetIsWeaponOrigin | false |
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

## Weapon files (WeaponDefinitions/SpikeFactory/), un-upgraded

Notation: `interval` = CooldownTime + FireDelayTime (seconds); `pierce` = NumPersists (∞ = -1); `**Type N**` = Damage task (layers per hit); `layers` on a status = NumPersists of the status (how many bloon layers it survives); `tick` = DamageRate (seconds between DoT pops); `(on-expire)` = runs when the projectile is used up/expires; `(NOT processed)` = sub-task not listed in TasksToProcessOnCollision.

- `MOABSHREDR.weapon` — range 105, interval 1.725s (cd 1.725 + delay 0)<br>RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}}
- `SpikeBall.weapon` — range 105, interval 2.29s (cd 2.29 + delay 0)<br>RandomFire[r=100, onPath] → {Proj[pierce=15, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Juggernaut 2**}}
- `SpikeFactory.weapon` — range 100, interval 2.29s (cd 2.29 + delay 0)<br>RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}}
- `SpikeMines.weapon` — range 105, interval 1s (cd 1 + delay 0)<br>RandomFire[r=100, onPath] → {Proj[pierce=16, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; (on-expire)AoE[r=86.25, max=40] → {**Plasma 5**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]}}}
- `SpikeStorm.weapon` — range 1000, interval 30s (cd 30 + delay 0); ManuallyFired=true<br>MultiFire[x180] → {RandomFire[r=1000, onPath] → {Proj[pierce=5, spd=155, life=8s, radius=25, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}}}

## Upgrades (UpgradeDefinitions/SpikeFactory.upgrades; prices & gateways from TowerDefinitions/SpikeFactory.tower)

| Path | Tier | Name | Price | Path cum. | Gateway Rank | Gateway XP | In-game description |
|---|---|---|---|---|---|---|---|
| 1 | 1 | Bigger Stacks | 500 | 500 | 40 | 10 | Generates larger piles of Spikes per shot. |
| 1 | 2 | White Hot Spikes | 500 | 1000 | 0 | 0 | Cuts through lead like a hot spike through... lead. |
| 1 | 3 | Spiked Ball Factory | 2400 | 3400 | 240 | 55 | Produces sharp spiked balls that do extra damage to ceramics. |
| 1 | 4 | Spiked Mines | 9000 | 12400 | 600 | 75 | Spiked balls explode when they lose all their spikes. |
| 2 | 1 | Faster Production | 500 | 500 | 0 | 0 | Increases the rate of Spike production. |
| 2 | 2 | Even Faster Production | 750 | 1250 | 0 | 0 | Rate of spike production increases even more. |
| 2 | 3 | MOAB-SHREDR Spikes | 2400 | 3650 | 0 | 0 | Super-Hard-Rending-Engine-Driven-Razors shred MOAB class bloons. |
| 2 | 4 | Spike Storm | 6000 | 9650 | 0 | 0 | Ability: Lays down a thick carpet of Spikes over the whole track. |

### Raw upgrade operations (verbatim, sprite-only fields omitted)

- **Bigger Stacks**: `{"WeaponUpgrade":{"SlotIndices":[0,1,3],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Adjust","NumPersists":5}]}}`
- **White Hot Spikes**: `{"WeaponUpgrade":{"SlotIndices":[0,1,3],"TaskUpgrade":[{"Operation":"SelectByType","Type":"Damage"},{"Operation":"Replace","DamageType":"Plasma"},{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","SpriteFile":"HotTacks.json"}]}}`
- **Spiked Ball Factory**: `{"TowerUpgrade":{"Weapons":{"0":"SpikeBall.weapon"}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","SpriteFile":"SpikedBalls.json"}]}}`
- **Spiked Mines**: `{"TowerUpgrade":{"Weapons":{"0":"","2":"SpikeMines.weapon"}},"WeaponUpgrade":{"TaskUpgrade":[{"Operation":"SelectByType","Type":"Projectile"},{"Operation":"Replace","SpriteFile":"SpikedMines.json"}]}}`
- **Faster Production**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"CooldownTime":-0.861}},{"SlotIndex":1,"Adjust":{"CooldownTime":-0.7}},{"SlotIndex":2,"Adjust":{"CooldownTime":-0.3}}]}`
- **Even Faster Production**: `{"WeaponUpgrades":[{"SlotIndex":0,"Adjust":{"CooldownTime":-0.569}},{"SlotIndex":1,"Adjust":{"CooldownTime":-0.35}},{"SlotIndex":2,"Adjust":{"CooldownTime":-0.2}}]}`
- **MOAB-SHREDR Spikes**: `{"TowerUpgrade":{"Weapons":{"0":"","1":"MOABSHREDR.weapon"}}}`
- **Spike Storm**: `{"TowerUpgrade":{"Weapons":{"3":"SpikeStorm.weapon"}}}`

## Every allowed upgrade combination (generated by applying the upgrade files)

Allowed combinations come from `TowerSpriteUpgradeDefinitions/SpikeFactory.json` → `UpgradeLevels` keys. Cost = BaseCost + Σ purchased tier prices (no Village discount). Sell = 0.8 × cost (`SellPriceModifier` 0.8 in GameModeDefinitions/Default/Default.mode). "Ideal dmg/s" = Σ(Damage.Amount × hits per attack) / interval, assuming every pierce/AoE target slot is filled; it ignores travel time, immunities and DoT ticks. Abilities are listed per use.

| Combo | Total cost | Sell | Active weapons after upgrades (slot: file — stats) | Ideal dmg/s |
|---|---|---|---|---|
| 0/0 | 500 | 400 | 0: `SpikeFactory.weapon` (unchanged from file) | 0: Piercing 2.1834/s |
| 0/1 | 1000 | 800 | 0: `SpikeFactory.weapon` — range 100, interval 1.429s (cd 1.429 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}} | 0: Piercing 3.499/s |
| 0/2 | 1750 | 1400 | 0: `SpikeFactory.weapon` — range 100, interval 0.86s (cd 0.86 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}} | 0: Piercing 5.814/s |
| 0/3 | 4150 | 3320 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}} | 1: Piercing 7.4074/s, MOABMauler 22.2222/s |
| 0/4 | 10150 | 8120 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=5, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}}<br>3: `SpikeStorm.weapon` (unchanged from file) | 1: Piercing 7.4074/s, MOABMauler 22.2222/s<br>3: Piercing 900/use, MOABMauler 2700/use |
| 1/0 | 1000 | 800 | 0: `SpikeFactory.weapon` — range 100, interval 2.29s (cd 2.29 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}} | 0: Piercing 4.3668/s |
| 1/1 | 1500 | 1200 | 0: `SpikeFactory.weapon` — range 100, interval 1.429s (cd 1.429 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}} | 0: Piercing 6.9979/s |
| 1/2 | 2250 | 1800 | 0: `SpikeFactory.weapon` — range 100, interval 0.86s (cd 0.86 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**}} | 0: Piercing 11.6279/s |
| 1/3 | 4650 | 3720 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}} | 1: Piercing 14.8148/s, MOABMauler 44.4444/s |
| 1/4 | 10650 | 8520 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}}<br>3: `SpikeStorm.weapon` — range 1000, interval 30s (cd 30 + delay 0); ManuallyFired=true; MultiFire[x180] → {RandomFire[r=1000, onPath] → {Proj[pierce=10, spd=155, life=8s, radius=25, coll=Continual, persistsAcrossRounds] → {**Piercing 1**; **MOABMauler 3**}}} | 1: Piercing 14.8148/s, MOABMauler 44.4444/s<br>3: Piercing 1800/use, MOABMauler 5400/use |
| 2/0 | 1500 | 1200 | 0: `SpikeFactory.weapon` — range 100, interval 2.29s (cd 2.29 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**}} | 0: Plasma 4.3668/s |
| 2/1 | 2000 | 1600 | 0: `SpikeFactory.weapon` — range 100, interval 1.429s (cd 1.429 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**}} | 0: Plasma 6.9979/s |
| 2/2 | 2750 | 2200 | 0: `SpikeFactory.weapon` — range 100, interval 0.86s (cd 0.86 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**}} | 0: Plasma 11.6279/s |
| 2/3 | 5150 | 4120 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 3**}} | 1: Plasma 59.2593/s |
| 2/4 | 11150 | 8920 | 1: `MOABSHREDR.weapon` — range 105, interval 0.675s (cd 0.675 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=10, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 3**}}<br>3: `SpikeStorm.weapon` — range 1000, interval 30s (cd 30 + delay 0); ManuallyFired=true; MultiFire[x180] → {RandomFire[r=1000, onPath] → {Proj[pierce=10, spd=155, life=8s, radius=25, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 3**}}} | 1: Plasma 59.2593/s<br>3: Plasma 7200/use |
| 3/0 | 3900 | 3120 | 0: `SpikeBall.weapon` — range 105, interval 2.29s (cd 2.29 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=20, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 2**}} | 0: Plasma 26.2009/s |
| 3/1 | 4400 | 3520 | 0: `SpikeBall.weapon` — range 105, interval 1.429s (cd 1.429 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=20, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 2**}} | 0: Plasma 41.9874/s |
| 3/2 | 5150 | 4120 | 0: `SpikeBall.weapon` — range 105, interval 0.86s (cd 0.86 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=20, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; **Plasma 2**}} | 0: Plasma 69.7674/s |
| 4/0 | 12900 | 10320 | 2: `SpikeMines.weapon` (unchanged from file) | 2: Plasma 216/s |
| 4/1 | 13400 | 10720 | 2: `SpikeMines.weapon` — range 105, interval 0.7s (cd 0.7 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=16, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; (on-expire)AoE[r=86.25, max=40] → {**Plasma 5**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]}}} | 2: Plasma 308.5714/s |
| 4/2 | 14150 | 11320 | 2: `SpikeMines.weapon` — range 105, interval 0.5s (cd 0.5 + delay 0); RandomFire[r=100, onPath] → {Proj[pierce=16, spd=115, life=20s, coll=Continual, persistsAcrossRounds] → {**Plasma 1**; (on-expire)AoE[r=86.25, max=40] → {**Plasma 5**; Status:MultiLayerDamage; Status:Napalm[dur=6, tick=2]}}} | 2: Plasma 432/s |

## Derived notes
- **Spikes per second and max layers/s** (ideal, all pierce used): pile pierce × damage ÷ interval.
  - 0/0: 5/2.29 = 2.18. 2/2: 10/0.86 = 11.6. 2/3 SHREDR vs MOAB: 10 × 4 / 0.675 = 59.3.
  - 4/2 mines: 16/0.5 = 32 by contact, plus up to 40 × 5 = 200 per explosion every 0.5 s.
- **Standing stock:** with a 20 s life, at most life ÷ interval piles exist at once (0/0: ~8.7 piles = 43.7 pierce on the track). Fewer if piles are used up.
- Spikes persist between rounds within their 20 s life (`RemoveOnRoundEnd` false). The wiki's flash text "unused spikes disappear at the end of each round" does not apply to this version.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `OnlyCollidePastCutOff` | Projectile collides only after reaching its destination | INFERRED (spikes land, then work) |
| `GraphicsAtPierceLevels` | Sprite per remaining-pierce fraction | cosmetic |
| `Movement.Type MotionCurve` / `Curves` | Arc to the landing point | INFERRED |
| `RandomDelay` (Spike Storm) | Random 0–1 s delay before each pile lands | INFERRED |

## Open questions (Spike Factory)
1. White Hot Spikes: all-select vs first-select (changes SpikeBall/SHREDR/Storm damage types, see above).
2. Does the Spike Mines explosion trigger on expiry (20 s) as well as on pierce exhaustion? Data: `TasksToProcessOnTerminate`. "Terminate" presumably includes expiry (INFERRED).
3. Napalm tick damage per tick (assumed 1 layer per `DamageRate` = 2 s).
4. Do spikes hit camo bloons without camo detection? (The tower has `CanTargetCamo` true anyway.)
