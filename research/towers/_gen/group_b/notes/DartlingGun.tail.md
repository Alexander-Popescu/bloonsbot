## Derived
- **Ideal layers/s** (table): 0/0 5, 2/2 35, 3/2 186, 0/3 200 (AoE), 0/4 600 (+ Rocket Storm 6 × 100 × 23 per use).
- **Ray of Doom:** 30 layers/s *per bloon on the beam*. "30.0003/s" in the table is per bloon; the beam has no pierce cap (UNKNOWN).
- Because aiming is manual, effective DPS depends on the bot's aim point. Darts travel 1250 units, so practically the whole map in the aimed direction.

## Open questions (Dartling)
1. `SpreadAngle` semantics (± half-angle or full cone) and distribution.
2. Ray of Doom: unlimited pierce? Beam length (`TargetRange` 1000)?
3. BADS/Hydra: do they aim at the pointer (tower is `ManualPassive`) or auto-target? `TargetRange` 100000.
4. Rocket Storm target selection (`AcquireTarget`), and whether the 100 missiles per volley each choose a distinct bloon.
5. Hydra Rocket Pods damage type: Plasma via rebuild (engine) vs Explosive (if the game only applies upgrades once at purchase).
