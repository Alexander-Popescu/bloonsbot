## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| MOAB Assassin (x-4) | `WeaponDefinitions/BombTower/MOABAssassin.weapon` (slot 1) | 30 s | Seeking missile (`Movement.Type Target`, speed 1000, seek range 1000, `SelfTargetMode: Strong`, `CanSelfTargetCamo: true`, `TargetsIndependently`, `CollidesOnlyWithTarget`): **1000 Plasma** to the target, then 0.1 s later an `AreaOfEffect` r60 / 40 targets of **3 Explosive** with `MultiLayerDamage`. 1000 ≥ MOAB (200) and BFB (700) base health (`BloonDefinitions/*.bloon`), < ZOMG (4000). Late-game MOAB health scaling (`DifficultyMOABHealthIncreasePerRound` in Default.mode) can push MOAB/BFB above 1000 — see bloon research. |
| (none) | `DoubleRange.weapon` (default slot 2, `ActiveWeaponSlots` false) | 45 s | `TowerModifier` doubling `TargetRange [2, 0]` of up to 10 Bomb Towers for 10 s. **Not enabled by any upgrade** — the tower also has `"Specialty": "BombingRange.json"`, so this is probably the Monkey-Town *Bombing Range* specialty-building ability (UNKNOWN whether it exists in Battles). |

## 6. Special mechanics & quirks (bot-relevant)

- Base bomb: projectile (`ForcePersists`, pierce 1, `Radius` 5, speed 600, CutOffDistance 234) that on hit explodes: `AreaOfEffect` r60, **max 40 targets**, 1 **Explosive** damage (Black and Zebra are immune to Explosive; Lead is not). Frag `MultiFire` exists with `FireCount 0` until Frag Bombs.
- Frag Bombs: `FireCount 8` frags (pierce 1, 1 Piercing, speed 500, CutOffDistance 100, unaimed 45° ring). Its `Adjust Movement.CutOffDistance +10` targets the MultiFire node (which has no Movement) → no effect in our model (see 4c). +10 TargetRange does apply.
- Bigger Bombs: main AoE +30 radius (60→90), +10 max targets. Missile Launcher: +5 range, −0.2286 s cooldown, AoE +5 max targets, projectile speed 1000.
- **Cluster Bombs** (3-x): main AoE r85/40 + 2 s status `""` (no-op); `MultiFire` of secondary bombs — base `FireCount 1`, but Frag Bombs' `Replace FireCount 8` is applied to the swapped weapon (rebuild model) → **8 cluster bombs**, each `AreaOfEffect` r60/40 targets 1 Explosive after flying 100 units (`CollisionType None` → explode at end of flight). Bigger Bombs (+30 r/+10 max) only reaches the main AoE (shallowest `AreaOfEffect`).
- **Bloon Impact** (4-x): main and cluster AoEs +20 max targets; status becomes `Stun` (2 s main, 0.5 s cluster, `AllowTimeRemainingOverride` on the main one); damage type → **Plasma** (now pops Black/Zebra). MOAB-class bloons are immune to `Stun` (`StatusImmunity`).
- **MOAB Mauler** (x-3): `MOABMauler.weapon`: AoE r50 (+30 Bigger Bombs → 80) / 23 targets (+10 +5 → 38), 1 Explosive + **9 MOABMauler** (only MOAB/BFB/ZOMG are not immune → 10 per hit vs MOAB-class), base cooldown 1.2 − 0.2286 (Missile) − 0.2343 (Mauler) = 0.737 s + 0.2 delay. Frags (if path1 ≥ 2) 8 × pierce-1 Piercing.
- No camo detection on any upgrade (MOAB Assassin's own missile can self-target camo).
- `PlacementW/H` 20 × 20 are present but `UseRadiusPlacement: true` → circular radius 10 is used (inferred).

## 7. Wiki cross-check

| Claim | Data | Status |
|---|---|---|
| Mauler ×10 vs MOAB class | 1 Explosive + 9 MOABMauler | ✓ |
| MOAB Assassin "destroys nearest MOAB" | targets **Strong**est, 1000 Plasma | ✓ (wording) |
| Frag Bombs 8 fragments | ✓ | ✓ |
| (no numeric stats on the wiki Bomb pages) | — | — |

## 8. Raw-field glossary (tower-specific)

- `MarkIDForProjectiles` (MultiFire): spawned sub-projectiles share an ID (probably so the parent explosion and frags don't double-hit the same bloon — inferred).
- `StatusEffect.Status ""`: placeholder status slot that upgrades fill in (here `Stun`).
- `CollidesOnlyWithTarget`: projectile ignores bloons other than its target.
- `TimerFire.TimeDelay`: run child tasks after N seconds.

## 9. Open questions

- Is `DoubleRange.weapon` reachable in Battles (specialty building)? UNKNOWN.
- Whether `MarkIDForProjectiles` prevents frags from hitting bloons already hit by the explosion — UNKNOWN.
- Does Bigger Bombs affect the 8 cluster sub-bombs? Under the shallowest-match model no; not independently verified.
