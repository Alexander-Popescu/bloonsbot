## Derived
- **Glue throughput:** bloons glued per second = hits per shot ÷ interval.
  - 0/0: 2/1.0 = 2. 0/2: 7/1.0 = 7. 0/3, 1/3, 2/3: (1 + 5)/0.2857 = 21. 4/2: (1 + 9)/1.0 = 10.
- **DoT pop rate per glued bloon** = 1 ÷ tick: 2/x 0.48/s, 3/x 2/s, 4/x 10/s, for the glue duration (11.4 or 22.9 s).
  - Example 4/2: one glob on a ceramic tree pops 10 layers/s on each of up to 10 bloons → ideal 100 layers/s.
- Glue does not stack on already-glued bloons for tier 0–2 guns (filter and `IgnoreStatusEffect`).
- The wiki notes tier-3 glue replaces normal glue, and normal glue applied after tier-3 glue stacks with it (multiplatform). The data supports the "replace" part (`RemoveStatusEffect Glue`).

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `StatusEffect.NumPersists` (Glue) | Number of layers the glue survives (-1 = all) | Glue Soak "soaks through all layers" sets -1 |
| `DamageRate` | Seconds between DoT pops; -1 = none | Corrosive 2.1 "every few seconds"; Dissolver 0.5 "two layers every second" |
| `InitialTimer` | Time to the first DoT tick | Liquefier "pops once instantly" (0.1) |
| `SpeedScale` | Speed multiplier while glued | "slows" ×0.5 |
| `StrongGlueTop` / `StrongGlueBottom` | Tier-3 glue statuses (path 1 / path 2); MOAB-class not immune | `BloonDefinitions` StatusImmunity lists |

## Open questions (Glue Gunner)
1. Does glue (normal or strong) slow MOAB-class at the full ×0.5? The wiki says "reduced effectiveness", but no data field shows a reduction.
2. DoT ticks: damage type and amount per tick (assumed 1 layer); do they pop lead/black/white?
3. `GlueStrike` AoE `Duration` 3: does it keep gluing newly entering bloons for 3 s?
4. `GlueOnTrack.weapon` (inactive slot 2): is it used anywhere (e.g. a power or card)?
