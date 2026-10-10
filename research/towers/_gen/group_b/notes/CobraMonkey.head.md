# COBRA (`CobraMonkey`)

Sources: `TowerDefinitions/CobraMonkey.tower`, `UpgradeDefinitions/CobraMonkey.upgrades`, `WeaponDefinitions/CobraMonkey/*.weapon`, `TowerSpriteUpgradeDefinitions/CobraMonkey.json`. Schema: `_schema_group_b.md`. Wiki: "Wired Funds", "Attrition", "Misdirection", "Monkey Stim" (multiplatform).

## Summary
- Costs $425. Land only. Radius 8. Unlocks at rank 3. Camo: no. Targeting `First`. Range 140.
- **Attack (slot 0):**
  - Interval **1.2346 s**. Instant hit with no projectile ("never misses"): **Piercing 2** + `MultiLayerDamage`, i.e. 2 layers on one bloon. Cannot pop lead or frozen.
- Mostly a **utility/economy/sabotage** tower. Several effects are hard-coded tasks (`BloonAdjustment`, `BoostReducer`, `PlayerDamage`, `TransferGame`); only their parameters are in the data.
- `UpgradeGateway` path 1 tier 1 = `{Rank 0, XP 5000}` (the only non-zero gateway).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Wired Funds ($400) | Slot 2: at each **round start**, an auto-collected cash pickup of **$70 + $1 per round** (`MoneyRangeIncreasePerRound` [1,1]). The wiki: $72 at the start of round 2, $73 at round 3… (so $70 + round number). `RemainingAmmo` 0 → nothing on the round it is bought (INFERRED). |
| P1T2 Bloon Adjustment ($650) | Slot 6 `BloonAdjustment` (fires once; passive). Description: every 5th neutral bloon on the opponent's side randomly gets regen, camo or +1 rank (max Ceramic). |
| P1T3 Monkey Stim ($400) | Slot 3 `BoostReducer` **Tower −5 s**. Description: tower-power cooldown −5 s (min 15 s). Wiki: applied once when bought, per COBRA. |
| P1T4 Offensive Push ($1750) | Slot 4 `BoostReducer` **BloonRound 1**: the next bloon-send tier unlocks 1 round earlier. Also adds a second gun (slot 1) with `FiresWeaponsInSequence`. |
| P2T1 Double Tap ($325) | Second gun in slot 1; both guns' cooldown → **0.5556 s**; `FiresWeaponsInSequence` true. Description: "Doubles COBRA's attack speed". |
| P2T2 Attrition ($400) | Slot 5 `CobraMonkeyLifeVampire`: every **15 s** (starts on cooldown), up to **3 times per round** (3 ammo, reloads at round start): the opponent loses **2 lives** (`PlayerDamage` 2, never below 1 — `MinHealth` 1). You get a **+2 lives** pickup (auto, `LimitHealth`) and a **$50** pickup (auto). The wiki says the $50 is only given if the opponent has ≤ 2 lives; the data lists both pickups under the task without a condition. |
| P2T3 Finish Him! ($400) | Slot 3 `BoostReducer` **Bloon −10 s** (bloon-power cooldown −10 s, min 10 s). **Removes the second gun** (slot 1 "") and sets `FiresWeaponsInSequence` false: x/3 and x/4 have one gun at 0.5556 s. |
| P2T4 Misdirection ($3500) | Ability slot 7 (starts on cooldown, **15 s**). Instantly sends the **strongest** non-ZOMG bloon within 140 (camo included) to the opponent. The cooldown after use depends on the bloon: **5 s** Red…Rainbow/Lead, **15 s** Ceramic, **30 s** MOAB, **60 s** BFB. Wiki says Ceramic 10 s — **discrepancy; data = 15**. |
