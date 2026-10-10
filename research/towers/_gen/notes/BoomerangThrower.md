## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Turbo Charge (x-4) | `WeaponDefinitions/BoomerangThrower/TurboCharge.weapon` (slot 2) | 45 s | `TowerModifier` on itself only (`Range 0`, `ApplyToUserTower`), `Duration` 8 s: `Cooldown [0.2, 0]`, `FireDelay [0.2, 0]` (→ attack interval ×0.2 = 5× attack speed), `CanTargetCamo [true, true]` (camo while active). |

During Turbo Charge a 2-4 thrower attacks every 0.2329 × 0.2 = 0.0466 s (≈21.5 attacks/s, 12 pierce each) — ≈ 258 crowd layer-hits/s for 8 s.

## 6. Special mechanics & quirks (bot-relevant)

- Boomerang flight is a `MotionCurve` (two cubic Bézier segments in tower-local units, Speed 360, terminates at curve end); it returns towards the tower. Each boomerang can hit a bloon once (`CollisionType: Once`).
- `BoomerangThrower.weapon` has a **second boomerang** (Tasks[1], `AngleOffset -0.63`) listed in weapon-level `DisabledTasks [1]`; nothing enables it → inactive.
- Pierce: base 3 → Multi-Target +4 = 7 → Glaive Thrower +5 = 12 (both on Location [0]; the disabled second boomerang gets +1 / glaive graphic only).
- **Damage type progression** (path 2): Piercing → Sonic Boom `Fire` (pops frozen per wiki; still not lead: Lead is immune to Fire) → Red Hot Rangs `Plasma` (pops lead & frozen).
- **Glaive Riccochet** (3-x): slot 0 becomes `GlaiveRiccochet.weapon`: the thrown glaive (pierce 1, `ForcePersists`) on its first hit spawns a ricochet glaive (pierce 100, `GoToTarget`, speed 500, jumps to next bloon within 180 units, `DestroyWhenNoTarget`). Its damage type is re-derived via `RequiresMinUpgradeCounters`: Fire if path2 ≥ 1, Plasma if path2 ≥ 2. The Glaive Thrower −0.0857 s cooldown still applies (rebuild model) → cooldown 1.1429 + 0.2 delay.
- **Glaive Lord** (4-x): adds slot 1 `GlaiveLord.weapon`: two glaives orbiting at radius 32 (`RotateAroundTower` Offset 32, Speed 360 — presumably °/s → 1 revolution/s), infinite pierce, 1 damage per contact; each glaive terminates after one revolution and `RestoreAmmo` (Amount 2) re-arms the weapon (`TotalAmmo 1`), i.e. a glaive can hit the same bloon again only after a full revolution (wiki agrees). Approximate: every bloon touching the orbit takes ≤ 2 hits/s (both glaives). Also grants tower camo. Sonic Boom / Red Hot Rangs explicitly retype the orbiting glaives (their `WeaponUpgrades` include `SlotIndex 1`).
- The DPS tables exclude Glaive Lord (ammo-gated, not cooldown-driven).
- Bionic Boomer: cooldown −0.91 and fire delay −0.2 (→ 0); 0-3 interval 0.3186 s vs base 1.4286 s (4.48× faster).
- `CanSwitchHand: true` — the player can mirror the throwing hand (wiki: also reverses Glaive Lord orbit).
- No camo except Glaive Lord (permanent) and Turbo Charge (temporary).

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Glaive Thrower pierce 7→12, cooldown −0.086 s | +5, −0.085714285 | ✓ |
| Glaive Riccochet 100 pierce, bounce range 180 | ✓ | ✓ |
| Glaive Lord needs Sonic/Red Hot to pop frozen/lead (multiplatform) | glaives are Piercing unless retyped by path 2 | ✓ |
| Sonic Boom piercing→fire; Red Hot fire→plasma | ✓ | ✓ |
| **Bionic Boomer reduces cooldown by 1.01 s (~3.4×)** | −0.91 cooldown and −0.2 fire delay = −1.11 s total (4.48×) | ⚠ discrepancy — data wins (wiki number probably from an older version) |
| Turbo Charge 5× speed, 8 s, camo while active, 45 s CD | ✓ | ✓ |

## 8. Raw-field glossary (tower-specific)

- `MotionCurve.Curves`: list of cubic Bézier segments `[[p0],[p1],[p2],[p3]]` (game units, tower-local, scaled/rotated toward target); `AngleOffset` radians(?) rotation of the curve; `SpinRate` cosmetic rotation °/s.
- `GoToTarget.NextTargetRange`: max distance to the next bloon for a ricochet.
- `RotateAroundTower.Offset` (orbit radius), `InitialAngle` (degrees), `TerminateOnCompletedRevolution`.
- `RestoreAmmo` / `TotalAmmo` / `RemainingAmmo`: ammo-gated weapon re-armed by its own projectiles.
- `TowerModifier.Modifier.Cooldown/FireDelay [a, b]`: inferred `[multiplier, additive]`.

## 9. Open questions

- Units of `RotateAroundTower.Speed` (assumed °/s) and `MotionCurve.Speed` (units/s along curve?) — UNKNOWN.
- `AngleOffset` unit (−0.13 / −0.63; radians?) — UNKNOWN.
- Whether Turbo Charge's `[0.2, 0]` also multiplies Glaive Lord — irrelevant (Glaive Lord cooldown 0) but UNKNOWN in general.
