# Monkey Engineer (`MonkeyEngineer`) — incl. sentries

Sources: `TowerDefinitions/MonkeyEngineer.tower`, `MonkeyEngineerSentry.tower`, `MonkeyEngineerSentryTier4.tower`; matching `.upgrades`; `WeaponDefinitions/MonkeyEngineer*/`; `TowerSpriteUpgradeDefinitions/MonkeyEngineer*.json`. Schema: `_schema_group_b.md`. Wiki: "Sentry Gun (Battles)", "Fast Engineering (Battles)".

## Summary
- Costs $450. Land only. Radius 10. Unlocks at rank 20. Camo: no. Targeting `First`.
- **Nail gun (slot 1):**
  - Interval **0.645 s** (0.445 + 0.2), range 130.
  - Nail: pierce **3**, **Piercing 1**, speed 1050, travels 600.
- **Slots:**
  - 0 `SpawnTurret` (inactive until Sentry Gun).
  - 1 nail gun.
  - 2 Cleansing Foam.
  - 3 Bloon Trap.
  - 4 Overclock ability.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Sentry Gun ($500) | `EnableSlot 0`. Every **10 s** (`StartsOnCooldown`, so the first comes after 10 s) it builds a `MonkeyEngineerSentry` at a random **placeable** spot 20–130 from the Engineer. The sentry lasts **25 s**. <br>Sentry: range 161, interval **0.86 s** (0.66 + 0.2), nail pierce 2, Piercing 1, speed 805, travel 161; no camo; footprint radius 8, `CanBeOverlapped`. The wiki confirms 1 per 10 s. |
| P1T2 Fast Engineering ($350) | Spawn cooldown −5 → **every 5 s** (wiki ✔). |
| P1T3 Cleansing Foam ($550) | Slot 2: every **2.1 s** (1.9 + 0.2) lobs foam to a random on-path point within 130. The puddle lasts **8.2 s**, pierce 30, applies `Foam` status (description: removes camo and regen) + **Foam 1** damage. Foam can only damage **Lead** (every other bloon is immune). `CanSelfTargetCamo`. |
| P1T4 Bloon Trap ($3800) | Slot 3 (1 ammo): places a trap at a random on-path point within 130 (interval 2.8 s while ammo is available). It captures (kills and removes) non-MOAB bloons until **250 RBE** is absorbed. Then it becomes a **click-only cash pickup**: lasts 15 s, pays even if it expires (`GivesCashWhenExpired`), **+10 %** if clicked manually (`BonusMultiplierForManualCollection` 0.1). Collecting it restores the trap. Cash amount: `MoneyRange [0,0]`, so it is computed in code (presumably from the captured bloons' value; UNKNOWN). |
| P2T1 9-inch nails ($450) | Nail pierce +5 → **8**, damage → **Fire** (pops frozen, not lead). |
| P2T2 Larger Service Area ($200) | Nail range and travel +32.5 (→ 162.5). Foam/Trap placement radius +32.5. SpawnTurret `TargetRange` +32.5. **The sentry spawn ring itself (`RandomFire Range` 130) is not changed in the data**, despite the description. |
| P2T3 Sprockets ($550) | Nail cooldown −0.2225 → interval **0.4225 s**. Sentry cooldown −0.33 → interval **0.53 s** (sentries use the parent's upgrade level). |
| P2T4 Overclock ($5200) | Ability slot 4, **cooldown 45 s**: target a tower within 195. For **60 s** it gets attack interval ×0.5 (cooldown and fire delay ×0.5); a Village target instead gets range ×1.25. `PriorityLevel` 3, `ReplacesPriorityLevel`. Can target the Engineer itself (`CanApplyToUserTower`). |

### Tier-4 sentry (`MonkeyEngineerSentryTier4`)
- Defined but its spawn task (SpawnTurret task [1]) is in `DisabledTasks`, and no upgrade in the data enables it.
- If used: lifetime 37.5 s, footprint 12, interval 0.43 s (0.33 + 0.1), Sprockets −0.27 → 0.16 s, pierce 2, Piercing 1.
- Whether it appears in v6.24: **UNKNOWN**.
