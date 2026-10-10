## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Blade Maelstrom (x-4) | `WeaponDefinitions/TackTower/BladeMaelstrom.weapon` (slot 1) | 20 s | Two `MultiFire` streams (offset 0° and 180°), each 60 shots, `ShotDelay` 0.03333 s between shots (≈2.0 s total), angle advancing 12° per shot (`AngleIncrement 12`), unaimed. Each blade: pierce ∞ (`NumPersists -1`), 1 Piercing damage, speed 400, CutOffDistance 1000. 120 blades per activation. |

The upgrade text's tower-level effects (Faster Shooting etc.) target slot 0 only (no `SlotIndex` → default slot 0), so they do **not** shorten the Maelstrom cooldown.

## 6. Special mechanics & quirks (bot-relevant)

- Base attack: 8 tacks in a ring (`AimAtTarget: false`, 45° apart, spawn offsets 21 units from centre), each pierce 1, speed 350, CutOffDistance 49, `Radius` 1. `TargetingMode: AnyInRange` and `RotatesToTarget: false` — the tower fires whenever any bloon is in range (70).
- Tack Sprayer: 16 tacks (22.5° apart) and −0.122 s cooldown.
- **Ring of Fire** (4-x): replaces slot 0 with `RingOfFire.weapon`: `AreaOfEffect` radius 80 (+10 with Extra Range Tacks, +8 more with Super Range Tacks via `RequiresMinUpgradeCounters`), max 80 targets, 1 **Plasma** (pops lead/frozen), cooldown 1.3242857151 − 0.4285714286 − 0.571428571 − 0.122 = **0.2024 s** (path-1 cooldown reductions apply to the swapped weapon — the wiki's 0.202 s confirms the rebuild model). `UseRangeModifier: true` on the AoE (probably scales with range buffs, e.g. village — UNKNOWN).
- Blade Shooter: blades pierce 3, `Radius` 5, cooldown −0.15 s. Still `Piercing` (no lead).
- Extra/Super Range Tacks also add +70 projectile speed each (350 → 420 → 490) and +10/+8 to CutOffDistance.
- No camo detection on any upgrade.

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Even Faster Shooting −0.57 s (≈ +86.5 % speed; ≈ +112 % for Blade Shooter) | −0.571428571; 1.2314→0.66 (1.866×), 1.0814→0.51 (2.12×) | ✓ |
| Tack Sprayer 16 tacks, −0.122 s | ✓ | ✓ |
| Ring of Fire AoE 80, 80 targets, plasma, fires every 0.202 s | 80 / 80 / Plasma / 0.2024 | ✓ |
| Extra Range Tacks +10 range, +20 % speed; Super Range +8, +16.6 % | +10/+70 (20 %), +8/+70 (16.7 %) | ✓ |
| Blade Shooter 3 pierce, −0.15 s | ✓ | ✓ |
| Maelstrom: 2 blades per shot, 0.333 s between shots(sic), 12°, 60 shots, ∞ pierce/distance, 20 s CD | `ShotDelay 0.03333` (wiki writes 0.333 — likely a typo), rest ✓ | ⚠ wiki typo |

## 8. Raw-field glossary (tower-specific)

- `Offsets` (MultiFire): per-shot spawn offset `[x, y]` in game units relative to the tower.
- `ShotDelay` (MultiFire): seconds between successive shots of one MultiFire burst.
- `UseRangeModifier` (AreaOfEffect): AoE radius follows tower range modifiers (inferred).

## 9. Open questions

- Does `UseRangeModifier` make Ring of Fire's AoE grow with external range buffs? UNKNOWN.
- CutOffDistance 1000 for Maelstrom blades is "whole screen"; map dimensions are documented elsewhere (not in tower files).
