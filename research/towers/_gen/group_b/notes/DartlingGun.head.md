# Dartling Gun (`DartlingGun`)

Sources: `TowerDefinitions/DartlingGun.tower`, `UpgradeDefinitions/DartlingGun.upgrades`, `WeaponDefinitions/DartlingGun/*.weapon`, `TowerSpriteUpgradeDefinitions/DartlingGun.json`. Schema: `_schema_group_b.md`.

## Summary
- Costs $750. Land only. Radius 12. Unlocks at rank 18. **Camo: yes** (`CanTargetCamo` true at base).
- **Targeting:** `ManualPassive` — fires toward the player's pointer/tap position (description "at any position you tap"). It fires whenever a round is in progress, even with no target. The bot must steer the aim point.
- **Attack (slot 0):**
  - Interval **0.2 s**. One dart: pierce 1, **Piercing 1**, speed 875, travels 1250.
  - Random spread cone **23°** (`SpreadAngle`; INFERRED as total or half-angle — UNKNOWN).
  - Slot 1 `Tripod.weapon` is cosmetic.

### Upgrade effects (exact)
| Upgrade | Effect |
|---|---|
| P1T1 Focused Firing ($250) | Spread 23° → **8°**. |
| P1T2 Faster Barrel Spin ($1000) | Cooldown −0.0857 → interval **0.1143 s** (×1.75 fire rate). |
| P1T3 Laser Cannon ($6000) | Interval **0.086 s**. Pierce +12 → **13** (16 with Powerful Darts). Damage → **Fire** (pops frozen, not lead). Hitbox radius 5. |
| P1T4 Ray Of Doom ($50000) | Slot 0 → `RayOfDoom.weapon`: a continuous beam (`RayIntersect`) dealing **Plasma 1** to every bloon on the line every **0.033333 s** (30 hits/s per bloon). Range 1000. |
| P2T1 Powerful Darts ($850) | Pierce +3 → **4**, speed +350 → 1225. |
| P2T2 Depleted Bloontonium ($800) | Damage → **Plasma** (all bloon types). |
| P2T3 Hydra Rocket Pods ($6500) | Slot 0 → `HydraRocketPods.weapon`: rocket (pierce 1, speed 1225 + 350 = 1575) exploding in AoE r 60, max 40. File damage Explosive 1, **but the rebuild model re-applies Depleted Bloontonium → Plasma**. |
| P2T4 Bloon Area Denial System ($16000) | Slot 0 → `BloonAreaDenialSystem.weapon`: 3 rockets per 0.2 s (15° apart), each AoE r 60 max 40 **Plasma 1**. Plus ability **Rocket Storm** (slot 2, **cooldown 30 s**): enables slot 3, which fires 6 volleys 1.5 s apart, each **100 missiles** (each AoE r 50, max 23, Plasma 1) at acquired targets. Description: "nearest 100 bloons". |

Note: Ray of Doom's own `Replace CooldownTime 0.033333` wins over Faster Barrel Spin / Laser Cannon cooldowns, which the rebuild re-applies to the new weapon.
