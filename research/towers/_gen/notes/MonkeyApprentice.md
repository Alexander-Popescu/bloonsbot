## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Summon Phoenix (x-4) | `WeaponDefinitions/MonkeyApprentice/SummonPhoenix.weapon` (slot 5) | 60 s | `LaunchAircraft` `PhoenixPlane.tower` (`PathOrigin [0.5,0.5]` = screen centre, `PathIndex 2`). Phoenix lives `Duration` **23 s** (`TowerDefinitions/PhoenixPlane.tower`), flies (`AircraftRadius 150`, `AircraftSpeed 80`), and fires `PhoenixPlane.weapon`: range 320, cooldown 0.04285714285 s (≈23.3 attacks/s), each a flame projectile (pierce 5, speed 460, CutOffDistance 320, limited life 0.8 s) dealing **1 Plasma + 1 MOABMauler** (= 2 per hit vs MOAB-class). Phoenix `CanTargetCamo: false` (UNKNOWN whether it inherits the Apprentice's camo). |
| (none) | `SeekingBolt.weapon` (default slot 6, `ActiveWeaponSlots` false) | 2.8 s | homing bolt pierce 7 — **not enabled by any upgrade** → inactive (UNKNOWN origin). |

See the PhoenixPlane sub-tower table below for per-second numbers (≈116 crowd layer-hits/s, ≈46.7 dmg/s single-target vs MOAB if every flame hits).

## 6. Special mechanics & quirks (bot-relevant)

- The Apprentice is a **multi-weapon** tower: each upgrade adds an independent weapon slot that fires on its own cooldown — slot 0 magic bolt (always), slot 1 Chain Lightning (1-2+), slot 2 Whirlwind/Tempest (1-3+), slot 3 Fireball (x-1+), slot 4 Dragon's Breath (x-3+), slot 5 Phoenix ability.
- Base bolt: pierce 3, 1 **Plasma** (pops lead/frozen from the start), range 120, cooldown 0.8857 + 0.2 delay.
- Intense Magic: +6 pierce (→ 9), slot 0 only.
- Lightning Bolt: `ChainTasks` — `NumPersists 4`, `NumJumps 3`, `CutOffDistance 240`, 1 Plasma per bloon (exact chaining semantics UNKNOWN: probably 1 + 3 jumps = 4 bloons).
- Summon Whirlwind: projectile pierce 30, `Radius` 30, damage **0** Piercing + status `MoveToPath` (blows bloons back; Lead and MOAB-class immune). A 3-way split (`MultiFire` 3×10) is in `DisabledTasks`. No pops.
- Tempest Tornado (4-x): Whirlwind cooldown set to 1.55 s, pierce 70, radius 40, damage 0→**1 Plasma**, status `TempestTornado` (MOAB-class immune).
- Fireball (x-1): `AreaOfEffect` r72, 30 targets, 1 Explosive, cooldown 2.1 + 0.2.
- Monkey Sense (x-2): camo.
- Dragon's Breath (x-3): cooldown 0.07 s (≈14.3 flames/s), flame pierce 5, life 0.4 s, speed 185, `SpreadAngle` 30°, 1 Plasma.
- Upgrades on one path never touch the other path's weapons (all `SlotIndex 0` or slot-specific), so crosspath value is purely additive.

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Summon Phoenix lasts 23 s (description says 20) | `PhoenixPlane.tower` `Duration 23.0` | ✓ |
| (other Apprentice wiki pages have no numbers) | — | — |

## 8. Raw-field glossary (tower-specific)

- `ChainTasks` (`NumPersists`, `NumJumps`, `CutOffDistance`): chain-lightning task; jumps between bloons within CutOffDistance.
- `HasLimitedDuration` / `LimitedDuration`: projectile lifetime cap in seconds.
- `TerminateOnCutOffEnd: false`: projectile does not die at CutOffDistance (it stops/lingers until LimitedDuration — inferred).
- `SpreadAngle`: random angular spread (°) of each shot (inferred).
- `HasFixedAngle`: projectile sprite does not rotate (inferred).
- `LaunchAircraft.PathOrigin` / `PathIndex`: where/which flight path the summoned aircraft uses.
- Tower `Duration` (PhoenixPlane): lifetime of a temporary tower in seconds.

## 9. Open questions

- Chain Lightning exact target count (4 vs 1+3) — UNKNOWN.
- `SeekingBolt.weapon` purpose — UNKNOWN (inactive).
- Does the Phoenix get camo detection from Monkey Sense? (`PhoenixPlane.tower` says false; no upgrade touches it) — UNKNOWN in-game behaviour.
- Knock-back distance of Whirlwind/Tempest `MoveToPath`/`TempestTornado` — not in tower data.
