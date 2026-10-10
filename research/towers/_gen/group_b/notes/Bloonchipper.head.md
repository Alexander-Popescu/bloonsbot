# Bloonchipper (`Bloonchipper`)

Sources: `TowerDefinitions/Bloonchipper.tower`, `UpgradeDefinitions/Bloonchipper.upgrades`, `WeaponDefinitions/Bloonchipper/*.weapon`, `TowerSpriteUpgradeDefinitions/Bloonchipper.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $600. Land only. Radius 8. `RankToUnlock` 0. Camo: no (yes with Long Range Suck). Targeting `First`.
- **Mechanic (slot 0):**
  - Every **0.3 s** (0.27 + 0.03), grabs one eligible bloon in range 110. The grab "projectile" starts on the bloon and returns to the tower at **420 units/s** carrying it (`ReturnToSender`, `TargetShouldFaceWeapon`).
  - The bloon gets `BloonChipperSuck` while travelling.
  - On arrival it gets **`ShredBloon`**: `Amount` 1 layer per `DamageRate` 1 s, `Duration` 1, all layers, `ShredsMultipleLayers` false. The tower keeps it in its **bloon store** (`UseBloonStore`) and spits out what remains (description).
- **Eligible bloons (filter):** Red, Blue, Green, Yellow, Pink, Black, White, Zebra, Rainbow — **not Lead, Ceramic, MOAB-class** — and not already being sucked or shredded.
- **Unused content:**
  - Task [1] (a variant adding a 4.5 s `DazeEffect` on release) is disabled in every chipper weapon.
  - Slot 1 `BloonchipperCollect.weapon` (auto-collects pickups within 110) is inactive and never enabled.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Suckier ($250) | `CooldownTimeMultiplier` and `FireDelayTimeMultiplier` 0.75 → interval **0.225 s**. |
| P1T2 Heavy Duty Suction ($400) | Slot 0 → `BloonchipperLead.weapon`: filter adds **Lead and Ceramic**. |
| P1T3 Super Wide Funnel ($4000) | Slot 0 → `BloonchipperMoab.weapon`: filter = everything except **ZOMG** (so MOAB and BFB). Shred `Amount` → **3**, `ShredsMultipleLayers` true (desc "shreds them for up to 3 seconds"). |
| P1T4 Omni-Shredder ($6000) | Slot 0 → `BloonchipperZomg.weapon`: **any** bloon including ZOMG. Shred amount 2 in the file; the Super Wide Funnel op re-applies it → 3, multi-layer. |
| P2T1 Long Range Suck ($300) | Range +30 → **140** (slot 0 and the unused collect slot). Tower **camo detection**. |
| P2T2 Faster Shred ($450) | Shred `DamageRate` 1 → **0.4 s**. `BloonStoreCap` → **12**. |
| P2T3 Triple Barrel ($1600) | Interval multipliers → **0.33** (interval **0.099 s**). `BloonStoreCap` → **36**. |
| P2T4 Supa-Vac ($10000) | Ability slot 2, **cooldown 40 s**: for 8 s (`TimerFire` every 0.2 s × 40), every non-ZOMG bloon within **140** (camo included) gets `VacStatus` for 8 s (pulled in and held near the tower, description). |

**Order ambiguity:** Suckier (×0.75) and Triple Barrel (×0.33) both *Replace* the same multiplier.
- Engine (path 1 then path 2): 1/3 and 2/3 end at ×0.33.
- If the game applied Suckier last, the result would be ×0.75: UNKNOWN.
- The multipliers do not multiply together in either case.
