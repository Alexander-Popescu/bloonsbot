## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Ground Zero (x-4) | `WeaponDefinitions/AcePlane/GroundZero.weapon` (aircraft slot 5) | 45 s | `AreaOfEffect` range 1000, unlimited targets: **400 Plasma** + `MultiLayerDamage` with `Kill: true`; `CanTargetUnderground: true`. Kills every non-MOAB bloon on screen and deals 400 to MOAB-class (MOAB base HP 200, BFB 700, ZOMG 4000 — `BloonDefinitions`). |

## 6. Special mechanics & quirks (bot-relevant)

- The placed `MonkeyAce` tower is only a **runway** (rectangle 41 × 17, `UseRadiusPlacement: false`, `DefaultWeapons []`); it spawns one `AcePlane.tower` aircraft (`AircraftList`). All 8 upgrades are `IsAircraftUpgrade: true` and modify the plane.
- Plane: `AircraftRadius 120`, `AircraftSpeed 85` (flight-circle radius / speed — units UNKNOWN), `TargetingMode Close`, `CanTargetCamo false` until Spy Plane.
- Base attack (`MonkeyAce.weapon`): every 2.2857 s, 8 darts in a full ring (unaimed, 45° apart), pierce 5, `Radius` 3, speed 280, CutOffDistance 1000, 1 Piercing (no lead). Range 1000 = fires anywhere (`CanFireWithNoTargetsAndRoundInProgress: true` → keeps firing during a round even with no targets).
- Rapid Fire: −0.857 s on slot 0, −0.3 s on slot 1 (Dart Storm). Sharper Darts: +4 pierce on slots 0/1. Neva-Miss: −0.2286 s, darts become homing (`Target`, speed 280, turn 250, seek 900, cone 360°, CutOffDistance 650), 10 darts 36° apart.
- **Spectre** (4-x): removes slots 0/1, adds `SpectreDart` (pierce 50, 1 Piercing, speed 1100) and `SpectreBomb` (AoE r75 / 100 targets, **2 Plasma + MultiLayerDamage**), both cooldown 0.04 s, fired alternately (`FiresWeaponsInSequence`, `FiringSequence [[4],[2,3]]`) → 12.5 darts/s + 12.5 bombs/s. Path-1 tier 1–3 bonuses do not carry over (they target slots 0/1, now empty).
- Pineapple Present (x-1): slot 4, drops a pineapple every 2.5 s that explodes after 3 s: AoE r50 / 40 targets, 1 Explosive.
- Spy Plane (x-2): plane camo detection.
- **Operation: Dart Storm** (x-3): removes slot 0, slot 1 `DartStorm.weapon`: 16 darts (22.5° apart, unaimed) pierce 13 (+4 with Sharper Darts), every 1.0 s (0.7 with Rapid Fire).
- `MonkeyAceStrafe.weapon` (slot 6, range 140, 0.057 s) has its only task disabled → no effect. `AcePlane/AircraftCarrier.weapon` is not referenced by any tower → unused.

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Sharper Darts +4 → 9 pierce (description says 8) | 5 + 4 = 9 | ✓ |
| Neva-Miss 8 → 10 darts, seeking | ✓ | ✓ |
| Spectre: alternates darts/bombs; darts 50 pierce 1 dmg no lead; bombs 2 dmg 100 targets any type | ✓ | ✓ |
| Pineapple every 2.5 s (description says 3), 3 s fuse, 40 pierce, r50 | ✓ | ✓ |

## 8. Raw-field glossary (tower-specific)

- `IsAircraftUpgrade` (upgrade entry): upgrade is applied to the aircraft tower(s) in `AircraftList` instead of the placed tower.
- `IsAircraft`, `AircraftRadius`, `AircraftSpeed` (tower): aircraft movement parameters.
- `CanFireWithNoTargetsAndRoundInProgress` (weapon): fires blind during a round.
- `TargetingArc`, `SelfTargetMode Arc` (strafe weapon): target cone in radians (1.178 rad = 67.5°) — inferred.
- `TimerFire.CompoundSprite` / `SpriteList`: visual of the dropped pineapple.

## 9. Open questions

- Units/meaning of `AircraftRadius` and `AircraftSpeed` (circle radius in game units? speed in units/s or °/s?) — UNKNOWN; needed to model where the plane is.
- Ground Zero vs late-game MOAB health scaling — see bloon research.
- (Resolved from data) Spectre has camo only at 4-2, because Spy Plane's `CanTargetCamo` replace is what gives the plane camo.
