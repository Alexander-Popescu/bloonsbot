# Mortar Tower (`MortarTower`)

Sources: `TowerDefinitions/MortarTower.tower`, `UpgradeDefinitions/MortarTower.upgrades`, `WeaponDefinitions/MortarTower/*.weapon`, `TowerSpriteUpgradeDefinitions/MortarTower.json`; reticule files `mortar_small_reticule.json` and `mortar_large_reticule.json` (UI). Schema: `_schema_group_b.md`.

## Summary
- Costs $750. Land only. **Rectangular footprint 40×20** (`UseRadiusPlacement` false; `PlacementRadius` 20). Unlocks at rank 17. Camo: no (yes at Signal Flare).
- **Targeting:** `ManualActive` / `TargetsManually`. The player places a target point anywhere (`TargetRange` 100000). The tower fires at it even with no bloons (`CanFireWithNoTargetsAndRoundInProgress`).
- **Attack:**
  - Interval **2.1 s** (cooldown 1.4 + fire delay 0.7).
  - Each shell lands at a random point within **60** of the target (`RandomFire Range`; accuracy).
  - Explodes: AoE radius **86.25**, max **40** bloons, **Explosive 1** + `MultiLayerDamage`. Explosive cannot pop **Black/Zebra**.
  - Placeholder statuses [2] (DoT, tick 2 s for 6 s → Napalm with Burny Stuff) and [3] (→ SignalFlare). [4] `Stun` 1 s is **disabled** and no upgrade enables it.
- **Slots:** 0 shell; 1 Pop and Awe ability (x/4).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Increased Accuracy ($200) | Scatter radius 60 → **30**. |
| P1T2 Bigger Blast ($400) | AoE radius +28.75 → **115**. |
| P1T3 Bloon Buster ($650) | AoE radius **replaced with 98** (smaller than Bigger Blast's 115). Damage +1 → **2** (pops 2 layers). |
| P1T4 The Big One ($7500) | AoE radius **150**, max **100** targets. Damage +3 → **5**, type → **Plasma** (black/zebra). Fire delay −0.3 → interval 1.8 s (1.31 s with Rapid Reload). |
| P2T1 Rapid Reload ($250) | Cooldown −0.49 → interval **1.61 s**. |
| P2T2 Burny Stuff ($750) | Status [2] → **Napalm**: DoT tick every 2 s for 6 s (≈3 extra pops per bloon, INFERRED). MOAB-class immune to Napalm. |
| P2T3 Signal Flare ($550) | Tower **camo detection**. Status [3] → **SignalFlare** (desc: camo bloons hit permanently lose camo). |
| P2T4 Artillery Battery ($8000) | Cooldown → 0, fire delay → 0.52 → interval **0.52 s**. Adds ability **Pop and Awe** (slot 1, **cooldown 45 s**), whole screen, all bloons: <ul><li>Napalm 5 s, tick 1 s, all layers, `IgnoreImmunity` (so MOABs burn too)</li><li>**Plasma 4** + MultiLayerDamage</li><li>**MOABMauler 36** (MOAB-class take 4 + 36 = 40)</li><li>**Stun 5 s** for non-BFB/ZOMG, **2 s** BFB, **0.5 s** ZOMG (all `IgnoreImmunity`)</li></ul>The description "immobilizes and bombards for 5 s" matches. |
