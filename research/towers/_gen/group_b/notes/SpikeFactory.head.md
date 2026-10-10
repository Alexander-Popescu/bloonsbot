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
