## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Supply Drop (x-4) | `WeaponDefinitions/SniperMonkey/SupplyDrop.weapon` (slot 1) | 30 s | `LaunchAircraft` `SupplyDropPlane.tower` along a fixed screen path; the plane's `SupplyDropPlane.weapon` (`RandomFire`, range 100, wait 1.5–2.5 s) drops one `Collectable` crate worth **$1750** (`MoneyRange [1750, 1750]`), lasting 10 s, collection radius 50. The crate must be collected (tapped/clicked) — UNKNOWN whether it auto-collects. |

Supply Drop also sets `CooldownTimeMultiplier 0.5` and `FireDelayTimeMultiplier 0.5` on slot 0 → the rifle attacks twice as fast (x-4 interval 0.0425 + 0.1 = 0.1425 s).

## 6. Special mechanics & quirks (bot-relevant)

- Hitscan: the weapon's tasks are directly `Damage` + `StatusEffect` (no projectile) — instant hit, infinite range (`TargetRange 100000`, `UseDefaultRangeCircle: true`).
- Damage: base **2 Piercing** with `MultiLayerDamage` (damage passes through layers, i.e. pops 2 layers) — MultiLayerDamage is excluded vs MOAB/BFB/ZOMG by its `TargetingFilter` (irrelevant there since MOAB HP absorbs it anyway). Piercing → cannot pop Lead (or frozen, per wiki) until Full Metal Jacket.
- Path 1 replaces damage: 4 Plasma (FMJ) → 7 → 30 → 45 (Cripple MOAB). Plasma pops everything.
- **Cripple MOAB** (4-x): the third task (Location [2], `Status ""`, `Duration 2`) becomes `CrippleMOAB` for 2 s. All non-MOAB bloons list `CrippleMOAB` in `StatusImmunity` → only MOAB/BFB/ZOMG are immobilised.
- Attack interval: 1.618 + 0.2 = 1.818 s → Faster Firing 1.218 s → Semi-Auto 0.285 s → Supply Drop 0.1425 s.
- Camo: Night Vision Goggles (x-2).
- One target per shot (no pierce) → crowd "layers/s" in section 4 equals single-target damage.

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Attack cooldown 1.818 → 1.218 (Faster Firing) → 0.285 (Semi-Auto) | Cooldown+FireDelay = 1.818 / 1.218 / 0.285 | ✓ (this is the evidence that the wiki's "attack cooldown" = CooldownTime + FireDelayTime) |
| Supply Drop doubles attack speed (mobile/multiplatform only) | `CooldownTimeMultiplier 0.5`, `FireDelayTimeMultiplier 0.5` | ✓ |
| Supply Drop $1750 crate, 1.5–2.5 s, 10 s life, 30 s CD | ✓ | ✓ |
| Damage 2→4→7→30→45 | ✓ | ✓ |
| Cripple stuns MOAB 2 s, BFB 2 s, **ZOMG 0.5 s** | only `Duration 2` in data; nothing bloon-specific found | ⚠ ZOMG 0.5 s not found in data (UNKNOWN; maybe hard-coded) |

## 8. Raw-field glossary (tower-specific)

- `CooldownTimeMultiplier` / `FireDelayTimeMultiplier` (weapon): multipliers on the respective times (introduced by Supply Drop's `Replace`).
- `MultiLayerDamage` status: the damage of the same hit is allowed to continue into child layers.
- `UseDefaultRangeCircle`: UI shows a default circle instead of the (infinite) range.

## 9. Open questions

- ZOMG cripple duration (wiki 0.5 s) — not in data.
- Does Supply Drop have an initial cooldown when bought? (wiki: none; no `StartsOnCooldown` field on `SupplyDrop.weapon`.)
- Crate collection mechanics for a bot (click target/radius 50) — UNKNOWN beyond `CollectionRadius`.
