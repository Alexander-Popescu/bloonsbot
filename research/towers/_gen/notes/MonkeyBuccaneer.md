## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Monkey Pirates (x-4) | `WeaponDefinitions/MonkeyBuccaneer/MOABTakedown.weapon` (slot 3) | 60 s | `Harpoon` (`ReturnToSender`, speed 1000, return 500) at the **Strong**est bloon (`SelfTargetMode: Strong`, range 1000, `TargetsIndependently`), `TargetingFilter` **excludes ZOMG**. On hit: 20000 Plasma + `MultiLayerDamage` with `Kill: true` (instant kill of the whole bloon). Wiki: can also grab non-MOAB bloons. Cooldown reduced ×0.85 by a nearby 4-x Monkey Sub (`AbilityCooldown [0.85, 0]` in `MonkeySubSupport.weapon`). |

## 6. Special mechanics & quirks (bot-relevant)

- **Water only** (`CanBePlacedInWater: true`, `CanBePlacedOnLand: false`). Footprint radius 10.
- Main gun (slot 0): heavy dart pierce 5, 1 Piercing, speed 525, CutOffDistance 300, range 180, cooldown 1.0 (no fire delay). A plasma fireball variant inside the same MultiFire is permanently disabled (`DisabledTasks [1]`).
- Faster Shooting: −0.23 s on slots 0, 1, 2 (main gun, Grape Shot, Cannon Ship). Longer Cannons: +30 range and +30 CutOffDistance on slots 0, 1, 2. Destroyer: −0.63 s on slot 0 only (0.77 → 0.14 s).
- Grape Shot (x-1): slot 1, 2 MultiFires × 2 grapes = 4 grapes (at −45°, −22.5°, +22.5°, +45°), pierce 2, 1 Piercing, speed 875, CutOffDistance 350, cooldown 0.75.
- Crows Nest (x-2): tower `CanTargetCamo: true`; also installs `CrowsNest.weapon` in slot 4 whose only task (camo-granting `TowerModifier`, range 180, `TerminateOnUserUpgrade`) is in `DisabledTasks` and `PlacementFiringSequence [4]` — net effect: the Buccaneer itself gets camo (wiki: does not grant camo to others).
- Cannon Ship (x-3): slot 2 bomb, `AreaOfEffect` r50 / 28 targets, 1 Explosive, cooldown 1.3 (−0.23 with Faster Shooting).
- **Aircraft Carrier** (4-x): slot 0 is **removed** (main gun gone; Destroyer bonus moot), tower stops rotating, and slot 5 `MonkeyBuccaneerAircraft.weapon` launches an `AircraftCarrier.tower` plane every 2 s, up to `MaxAircraft 3` alive, flying the target path (`UseTargetPath`). Each plane (`AircraftCarrier.tower`, `CanTargetCamo: false`, `AircraftRadius 150`, `AircraftSpeed 80`, `TerminateAtEndOfPath`) has two weapons: 8 radial darts every 1 s (pierce 10, 1 Piercing) and a forward strafe every 0.12 s (2 darts, 2 Piercing + `MultiLayerDamage`, pierce 1, range 140). Section-4 totals **exclude** the planes; add up to 3 × the plane numbers in the sub-tower table below (≈ 3 × (80 + 33.3) crowd layer-hits/s).
- Upgrades for the carrier planes listed in `AircraftCarrier.tower` (Rapid Fire…Ground Zero, all price 0) are copies of the Ace upgrade names and are not purchasable (UNKNOWN purpose).

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Longer Cannons +30 range and +30 travel for main, grape and cannon | ✓ | ✓ |
| Destroyer 0.77 → 0.14 s, no effect on Grape Shot | ✓ | ✓ |
| Grape Shot 4 grapes every 0.75 s, 2 pierce, benefits from Faster Shooting/Longer Cannons | ✓ | ✓ |
| Cannon Ship every 1.3 s, 28 pierce explosive | ✓ | ✓ |
| Monkey Pirates 60 s CD, strongest target, ignores ZOMG | ✓ | ✓ |

## 8. Raw-field glossary (tower-specific)

- `PlacementFiringSequence` (tower): slots fired once when the tower is placed/upgraded (inferred from name; CrowsNest/Sub submerge).
- `MaxShots` (weapon): maximum number of times the weapon fires (CrowsNest = 1) — inferred.
- `LaunchAircraft.MaxAircraft` / `UseTargetPath`: cap on simultaneously alive aircraft; aircraft follow the bloon track.
- `Harpoon` task + `ReturnToSender` movement: grappling projectile that returns to the tower.
- `StatusEffect.Kill: true`: destroy the bloon outright.
- `InitialAngle` (tower): initial facing in degrees.

## 9. Open questions

- Do carrier planes inherit the Buccaneer's camo (Crows Nest at 4-2)? `AircraftCarrier.tower` has `CanTargetCamo: false` — UNKNOWN in game.
- Are carrier planes' upgrade lists ever used? UNKNOWN.
- Exact delay before Monkey Pirates kills the target (wiki: "short delay") — not in data.
