# Super Monkey (`SuperMonkey`)

Sources: `TowerDefinitions/SuperMonkey.tower`, `UpgradeDefinitions/SuperMonkey.upgrades`, `WeaponDefinitions/SuperMonkey/*.weapon` (37 files), `TowerSpriteUpgradeDefinitions/SuperMonkey.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $1700. Land only. Radius 12. Unlocks at rank 13. Camo: no (Temple sets camo detection). Targeting `First`.
- **Attack (slot 0):**
  - Interval **0.068 s** (≈14.7 shots/s), range **140**.
  - Dart: pierce 1, **Piercing 1**, speed 700, travels 500.
- **Slot map:** 0 base/laser/plasma gun; 1 Sun God; 2–3 Robo arms; 4–5 Tech Terror arms; 6 Bloon Annihilation; 7 Temple main; 8 Evil Temple ability; 9 Temple sacrifice; 10–34 Temple sub-weapons (5 categories × 5 levels).
  - `ActiveWeaponSlots` marks 7, 8 and 10–34 inactive. They are presumably switched on by the sacrifice (UNKNOWN).

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Laser Blasts ($2200) | Slot 0: twin shots (`FireCount` 2, offsets ±5), pierce +1 → 2, damage → **Fire** (pops frozen, not lead). Robo/TT arms: pierce +1. |
| P1T2 Plasma Blasts ($2000) | Slots 0, 2, 3, 4, 5: cooldown −0.034 (base → **0.034 s**), pierce +1, damage → **Plasma**, single shot. |
| P1T3 Sun God ($17000) | Slot 0 removed; slot 1 `SunGod.weapon`: **3 beams** (7.3° apart) every **0.068 s**, each pierce **15**, radius 15, **Plasma 1**, speed 875. The −0.034 from Plasma Blasts does not target slot 1. |
| P1T4 Temple Of The Monkey God ($100000) | Removes Sun God (slot 1 ""). Adds slots 7–34; tower gets camo detection; `PlacementFiringSequence [9]` fires the **Sacrifice** once. <br>Main temple attack (slot 7): range 240, interval 0.068 s, projectile pierce **∞**, radius 20, **Plasma 4 + MultiLayerDamage**. <br>Evil Temple (slot 8, ability, cooldown 60 s): for 10 s the Temple gets range ×1.5, attack speed ×2, pierce ×2, and switches to the twin-projectile sub-attack. <br>Sacrifice mapping (which sacrificed towers unlock which category and level): **not in data, UNKNOWN**. |
| P2T1 Super Range ($700) | +40 range and +40 projectile travel on slots 0–5, 7, 9–34 (140 → 180). |
| P2T2 Epic Range ($1000) | +30 range and travel (→ 210), +1 pierce on slots 0–5. |
| P2T3 Robo Monkey ($11000) | Slot 0 removed; slots 2–3 arms (`RoboMonkeyLeft/Right`), each **independently targeting**, interval **0.06 s**, pierce 3 (+1 Epic, +1 Laser, +1 Plasma), radius 5, **Plasma 1**, speed 720, travel 400. (`RoboMonkey.weapon` is an unused file.) |
| P2T4 Technological Terror ($20000) | Arms → `TechTerrorLeft/Right` (slots 4–5): interval **0.017 s**, pierce 5 (+1/+1/+1), Plasma 1, speed 500, travel 210. Ability **Bloon Annihilation** (slot 6, **cooldown 60 s**): every bloon within **80** takes **Plasma 1000 + MultiLayerDamage(Kill)** — destroys everything in that radius. With Plasma Blasts (2/4) the arm cooldown becomes **−0.017**, i.e. every game tick. |

### Temple sub-weapons (un-upgraded file values; +40/+30 range and travel with Super/Epic Range)
| Category | Lv1 | Lv2 | Lv3 | Lv4 | Lv5 |
|---|---|---|---|---|---|
| Explosion (1 s, range 240) | 1 bomb, AoE r200 max 200, Explosive 1 | AoE r200, Explosive 2 + MLD | 3 bombs, AoE r150 max 150, Explosive 2 + MLD | 3 bombs + MOABMauler 8 | 6 bombs + MOABMauler 8 |
| Freeze | 2 s: AoE r200, Plasma 1 + Ice 1.5 s | 2 s: r250, Ice 2 s | 2 s: r250, Ice 2 s, 2 layers | 2 s: r300, same | 0.5 s: aura r60 max 40, Slow ×0.5 for 2 s |
| Glue (0.5 s) | glue r30 max 150, ×0.5, 22.86 s, all layers | + tick 2.29 s | tick 1 s | tick 0.5 s | tick 0.5 s, first tick 0.1 s |
| Sharp (0.8 s) | 16 darts, pierce 20, Piercing 2 + MLD | pierce 30, Piercing 3 | pierce 40, Piercing 4 | same as 3 | Plasma 4 |
| Wind (1.25 s) | tornado pierce 60, MoveToPath (blow back) | pierce 90 | pierce 120 + Plasma 1 | pierce 150 | Plasma 2 + MLD |

(MLD = MultiLayerDamage. Lv5 Freeze replaces the freeze shot with a slow aura in the data.)
