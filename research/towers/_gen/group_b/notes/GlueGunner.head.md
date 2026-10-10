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
