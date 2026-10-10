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
