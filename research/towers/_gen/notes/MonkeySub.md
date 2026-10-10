## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| First Strike Capability (x-4) | `WeaponDefinitions/MonkeySub/MonkeySubFirstStrike.weapon` (slot 3) | 60 s | Seeking missile at the **Strong**est bloon (`SelfTargetMode Strong`, range 1000, `CanSelfTargetCamo: true`, speed 500, turn 960°/s): `DamageSpread` **6000 Plasma** within r150, `MaxTargets -1`. Wiki: the target is fully destroyed if 6000 exceeds the summed HP of its MOAB-class layer chain (example: a ZOMG counts as 4000 + 700 + 200 = 4900 at base health), and the remainder is spread over other bloons within r150. |

Reactor's `MonkeySubSupport.weapon` (submerged 4-x) applies `AbilityCooldown [0.85, 0]` to MonkeySub and MonkeyBuccaneer towers within 125 → **−15 % ability cooldowns** (First Strike, Monkey Pirates; also the sub's own if in range — UNKNOWN whether self-applies).

## 6. Special mechanics & quirks (bot-relevant)

- **Water only**. `RankToUnlock 1` but also `PopsToUnlock 2000000`, `UnlocksInGame: false`, `HideWhenLocked: true` → unlocked by lifetime pops (inferred from field names).
- Base dart: homing (`Movement.Type Target`: speed 420, turn 360°/s, seek range 180, seek cone 144°, CutOffDistance 360, `ActivateCutOffFromSpotter`), pierce 2, 1 Piercing. Range 125, cooldown 0.76 s, `StartsOnCooldown: true`.
- Barbed Darts: +2 pierce on the main dart only (shallowest `Projectile`) → 4; airburst sub-darts unaffected.
- Advanced Intel: `CanSpotFromOtherTowers: true` on slots 0–2 → may target bloons inside other towers' ranges (wiki details: camo only if that tower has camo detection).
- Twin Guns: slot 1 gets a second `MonkeySub.weapon`, `FiresWeaponsInSequence: true` with group `[0,1]` → guns alternate; both cooldowns set to 0.38 s → overall 2.63 darts/s (2× base).
- Airburst Darts: main dart pierce **set to 1** (`ForcePersists`) and CutOffDistance −235 (360 → 125); on hit/expiry it releases 3 airburst darts (22° apart, aimed, pierce 3, speed 840, CutOffDistance 234, 1 Piercing, non-homing).
- Ballistic Missile (x-3): slot 2, interval 0.697049 + 0.302951 = 1.0 s, global range (1000), homing missile → `AreaOfEffect` r90 / 100 targets, **4 Explosive without MultiLayerDamage** (so effectively 1 layer per non-ceramic bloon; 4 vs ceramic/MOAB). `TargetsIndependently`.
- **Submerge and Support** (3-x): adds target mode `Submerged`. In Submerged mode slots 0–2 are disabled (`DisabledOnTargetModes [Submerged]`) and slot 4 `MonkeySubPulse` (r125, every 1.5 s; −0.5 s with Twin Guns, −0.33333 s more with Airburst) removes **Camo** from all bloons in range (`RemoveStatusEffect Camo`; a Regen-removal task is disabled). Slot 7 is a cosmetic submerge modifier. The pulse does no damage.
- **Reactor** (4-x): sets `TargetingMode Submerged` by default; adds `MonkeySubRadioactive` (status `DamageOverTime` with `DamageRate 0.5` on every bloon within 125 that doesn't already have it; wiki: 1 damage every 0.5 s) and `MonkeySubSupport` (ability-cooldown aura, above). Note: these use `UseRangeModifier` / `UseTowerRangeModifier`.
- Section 4b lists totals for both target modes (default mode first).
- No camo detection for the sub's own attacks on any upgrade (decamo pulse instead).

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Barbed 2→4, no effect with Airburst | +2 then `Replace NumPersists 1` | ✓ (supports file-order application) |
| Airburst sub-darts 3 pierce, unaffected by Barbed | ✓ under shallowest-match `SelectByType` | ✓ |
| Twin Guns 0.76 → 0.38 s, alternate guns | ✓ | ✓ |
| Pulse every 1.5 s; 1.0 s with Twin Guns; ≈0.666 s with Airburst | 1.5 / 1.0 / 0.6667 | ✓ |
| Ballistic missile every 1 s, 100 pierce, 4 explosive, not multi-layer | ✓ | ✓ |
| First Strike 6000 dmg, 60 s CD, camo | ✓ | ✓ |
| Reactor: 1 dmg / 0.5 s DoT, −15 % ability CD | `DamageRate 0.5`, `[0.85, 0]` | ✓ (damage amount per tick not in data) |

## 8. Raw-field glossary (tower-specific)

- `DisabledOnTargetModes` (weapon): weapon is off while the tower uses one of these targeting modes.
- `AvailableTargetModes` (tower): targeting options offered in the UI (`Submerged` added by Submerge and Support).
- `CanSpotFromOtherTowers` (weapon) / `ActivateCutOffFromSpotter` (movement): Advanced Intel spotting.
- `RemoveStatusEffect`: strips a bloon property (Camo, Regen).
- `DamageOverTime` status: `DamageRate` = seconds between ticks (inferred from wiki "every 0.5 s"); `RangeFromTower` = status ends outside this distance (inferred).
- `DamageSpread`: damage pool spread over bloons in `Range`.
- `StartsOnCooldown`: weapon begins on cooldown when built.
- `DefaultSprite` (weapon): cosmetic barrel sprite.

## 9. Open questions

- DoT damage amount per tick (not in data; wiki says 1).
- Is the sub's own ability cooldown reduced by its own Reactor aura? UNKNOWN.
- `PopsToUnlock` exact unlock rule (lifetime pops?) — UNKNOWN.
