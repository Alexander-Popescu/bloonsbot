## 5. Abilities

| Upgrade | Weapon file | Cooldown | Effect (from data) |
|---|---|---|---|
| Super Monkey Fan Club (2-4 / x-4) | `WeaponDefinitions/DartMonkey/SuperMonkeyFanClub.weapon` | 45 s (`CooldownTime`) | `TowerModifier`: Range 1000 (whole map), `NumPersists` 7 = at most 7 Dart Monkeys (incl. itself, `ApplyToUserTower: true`; `ModifyNewlySpawnedTowers: true`), `Duration` 15 s. Filter: `TowerType` DartMonkey, **excluding** `TowerMinPath [3,0]` (path-1 tier ≥ 3, i.e. Spike-O-Pult/Juggernaut). Modifier `ActiveWeapon [[0,false],[1,true],[2,true]]`: disables slot 0 (normal dart) and enables slot 1 = `FanClubDart.weapon`. `TerminateOnUserUpgrade: false`. |

**Fan Club dart stats** (slot 1, `FanClubDart.weapon`): range 140, cooldown 0.05 s, fire delay 0 → 20 attacks/s, 1 dart, pierce 1, 1 Piercing damage, speed 700, CutOffDistance 500. Because Long Range Darts / Enhanced Eyesight / Sharp Shots / Razor Sharp Shots all target `SlotIndices [0, 1]`, the *transformed* monkey keeps its own upgrades: e.g. a 2-x dart gets range 190 and a x-2 dart gets pierce 5 (see "FanClubDart (inactive)" rows in section 4). Triple Darts does **not** apply to the Fan Club dart (it targets slot 0 only). Per transformed 2-2 monkey that is 20 × 5 = 100 layer-hits/s (crowd upper bound), 20 dmg/s single-target, for 15 s.

## 6. Special mechanics & quirks (bot-relevant)

- **Damage types**: base/Triple/Spike-O-Pult/Fan Club darts are `Piercing` → cannot damage Lead (`BloonDefinitions/Lead.bloon` DamageImmunity) and, per wiki, cannot pop frozen bloons. Juggernaut adds `1 Plasma` (pops everything incl. lead) **plus** `4 Juggernaut` (only Ceramic is not immune to `Juggernaut` type → +4 vs ceramics only).
- **Camo**: only Enhanced Eyesight (tier 1-2) grants `CanTargetCamo`. Everything at path1 ≥ 2 has camo.
- **Disabled explosion**: `DartMonkey.weapon` / `TripleDarts.weapon` contain an explosion (`AreaOfEffect` r36, 2 targets, 1 Explosive) listed in `DisabledTasks [1,2]` with `TasksToProcessOnTerminate [1,2]`; no upgrade enables it. Treat as inactive (probably a leftover / premium hook — UNKNOWN).
- **Triple Darts pierce**: centre dart keeps Sharp/Razor (+1, +3 → 5), side darts are explicitly set to 4 (`Replace NumPersists 4` at Location [1,0]); side darts also get +25 CutOffDistance per owned path-1 tier via `RequiresMinUpgradeCounters`. Spread: side darts at −15° and +15° (`InitialOffset -15`, `AngleIncrement 30`).
- **Spike-O-Pult / Juggernaut** keep the Long-Range/Enhanced-Eyesight `TargetRange` (+25 each) and CutOffDistance bonuses (rebuild model; the 3-x range 150 = 100 + 50).
- Projectile lifetime ≈ CutOffDistance / Speed (base dart 161/805 = 0.2 s).

## 7. Wiki cross-check (bloonswiki "… (Battles)" pages, multiplatform statements)

| Claim | Data | Status |
|---|---|---|
| Long Range Darts +25 range and +25 projectile distance | +25 / +25 | ✓ |
| Razor Sharp Shots +3 pierce (description says 2) | `NumPersists += 3` | ✓ (in-game description outdated) |
| Spike-O-Pult 50 pierce (description says 40) | `NumPersists 50` | ✓ |
| Juggernaut 100 pierce, +4 vs ceramic, pops lead & frozen | p100, `4 Juggernaut`, `1 Plasma` | ✓ |
| Triple Darts: side darts 4 pierce, centre 5; 15° apart | as above | ✓ (supports rebuild model) |
| Fan Club: up to 7 monkeys, cooldown set to 0.05 s, +40 range, 45 s CD, not Spike-O-Pult/Juggernaut | `NumPersists 7`, FanClubDart CD 0.05, range 140 vs 100, CD 45, exclude path1≥3 | ✓ |

## 8. Raw-field glossary (tower-specific)

- `ActiveWeapon` (TowerModifier.Modifier): list of `[slot, enabled]` pairs applied while the modifier lasts.
- `TowerMinPath [p1, p2]` (TargetingFilter): matches towers whose path tiers are ≥ these values.
- `ModifyNewlySpawnedTowers`: modifier also applies to towers placed while it is active (inferred from name).

## 9. Open questions

- Purpose of the disabled explosion tasks in `DartMonkey.weapon` / `TripleDarts.weapon` (UNKNOWN).
- How the 7 Fan-Club targets are chosen when more than 7 eligible Dart Monkeys exist (nearest? placement order?) — UNKNOWN.
- Meaning of `UpgradeGateway.XP` (35 / 55 for tiers 3/4) — UNKNOWN unit (tower-XP level?).
