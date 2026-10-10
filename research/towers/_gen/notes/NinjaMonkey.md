## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Sabotage Supply Lines (x-4) | `WeaponDefinitions/NinjaMonkey/SabotageSupplyLines.weapon` (slot 2) | 60 s | (a) `BloonSpawnedEvent` for 15 s: every bloon spawned in that window gets status `Sabotage` with `SpeedScale 0.6`, `Duration -1` (persists), `NumPersists -1`; (b) `AreaOfEffect` range 1000 (whole map), unlimited targets: existing bloons get `Sabotage` `SpeedScale 0.6` for 15 s (`BloonLifetime 10` — meaning UNKNOWN). Net: bloons move at 60 % speed. Also buffs Flash Bomb (pierce 150, stun +0.8 s). |
| (none) | `ShadowDouble.weapon` (default slot 4, `ActiveWeaponSlots` false) | 75 s | `RandomFire` → `CreateTower` NinjaMonkey copy for 10 s. **Not enabled by any upgrade** in this file — inactive (UNKNOWN source, possibly a specialty/premium). |

`Sabotage` is in no bloon's `StatusImmunity` list, so it slows MOAB-class too.

## 6. Special mechanics & quirks (bot-relevant)

- Base: 1 shuriken, pierce 2, `Radius` 4, speed 630, CutOffDistance 360, 1 Piercing (no lead/frozen), camo detection **built in** (`CanTargetCamo: true`).
- Ninja Discipline: +20 range, −0.125 s cooldown, applied to slots 0 and 1 (so Flash Bomb benefits too).
- Sharp Shurikens: pierce +2 (→ 4) — also on Double Shot / Bloonjitsu shurikens (rebuild model).
- Double Shot (3-x): 2 shurikens 10° apart; Bloonjitsu (4-x): 5 shurikens, 11° apart, −0.1 s cooldown.
- Seeking Shuriken: movement becomes `Target` (homing, speed 630, turn 1440°/s, seek range 180, seek cone 144°, CutOffDistance 500).
- Distraction: the shuriken's status slot becomes `MoveToPath` with `PercentageChance 0.1` (10 % per hit to knock the bloon back along the path; Lead and MOAB-class are immune to `MoveToPath`). The base status slot has `PercentageChance 0.15` with `Status ""` (no effect). Note Double Shot's shuriken has `Status ""` with no chance field → 3-x/4-x shurikens only gain Distraction at 3-2/4-2 (Replace sets `PercentageChance 0.1`).
- **Flash Bomb** (x-3): `FiresWeaponsInSequence: true` with `FiringSequence [[0,0,0,1]]` → every 4th throw is a flash bomb (slot 1) instead of a shuriken. Flash bomb: projectile → `AreaOfEffect` r120, 60 targets (150 with Sabotage), 1 **Plasma** + `Stun` 1 s (1.8 s with Sabotage) + `MultiLayerDamage`. MOAB-class immune to Stun.
- Section 4 rates for x-3/x-4 reflect the 3:1 sequence (e.g. 0-3: 1.25 shuriken throws/s + 0.42 bombs/s).

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Discipline: range 120→140, −0.125 s | ✓ | ✓ |
| Sharp Shurikens 2→4 pierce | ✓ | ✓ |
| Double Shot 10° apart; Bloonjitsu 11°, −0.1 s | ✓ | ✓ |
| Sabotage: flash pierce 150, stun 1.8 s, all bloons 40 % slower for 15 s, 60 s CD | ✓ | ✓ |

## 8. Raw-field glossary (tower-specific)

- `FiringSequence` (tower): list of groups; within a group the listed slots fire in turn (one shot per step). Only honoured when `FiresWeaponsInSequence` is true (inferred from Flash Bomb behaviour + wiki "sometimes throws").
- `PercentageChance` (StatusEffect): probability (0–1) the status is applied per hit.
- `MoveToPath`: knock-back status (bloon moves back along the track — inferred from upgrade text "move the wrong way").
- `BloonSpawnedEvent`: applies its tasks to bloons spawned during `Duration`.
- `SpeedScale`: speed multiplier of a slow status.

## 9. Open questions

- `BloonLifetime 10` on the Sabotage AoE status — UNKNOWN meaning.
- Knock-back distance/duration of `MoveToPath` — not in tower data (UNKNOWN).
- Does the FiringSequence step use the cooldown of the weapon in that step? (assumed yes; both slots share the same 0.6/0.475 s cooldown anyway).
