## Derived
- **Freeze uptime** on a bloon staying in range: freeze duration ÷ interval.
  - Base 1.43/2.43 = 59 %. 1/x: 2.0/2.43 = 82 %. With diminishing returns, repeated freezes get shorter (UNKNOWN exact formula).
- **Pop rate with Snap Freeze (2/x):** 1 layer per bloon per 2.43 s, up to 150 (450 at 3/x, 750 at 4/x) bloons in the burst. Ideal 150/2.43 = 62 layers/s at 2/0.
- **Arctic Wind:** a permanent ×0.25 speed field of radius 115 (non-MOAB). Very strong stall.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `StatusEffect.NumPersists` | Number of layers frozen/affected | Deep Freeze "+1 → freezes 2 layers" |
| `DiminishingReturnsDur/Mult/Max` | Re-freeze penalty window / factor / max count | INFERRED from names |
| `ViralDepth`, `MaxReapplies`, `FireMode`, `ApplyDelay` | Viral-spread parameters (status [3]) | INFERRED from names |
| `_TargetingFilter` | Leading underscore = commented-out field (not read) | INFERRED |

## Open questions (Ice Tower)
1. `SelectByType` all-vs-first for Enhanced Freeze (Permafrost getting a 0.57 s duration would make Permafrost nearly useless under all-select).
2. Permafrost duration and diminishing-returns formula.
3. Exact frozen-bloon damage immunity list (only Piercing? also Explosive?). Hard-coded; not in data.
4. IceShards and ViralFrost trigger rules (slots 3 and 4 are inactive and fired by status effects).
5. `SpeedScale` 0.25 for Arctic Wind: is it a ×0.25 speed multiplier (75 % slow) as for glue (×0.5)?
