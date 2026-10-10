## Derived
- **Ideal layers/s:** 0/0 14.7; 1/0 58.8; 2/2 117.6; 3/2 705.9; 0/3 133 (two arms); 2/3 461.5; 0/4 705.9 (two arms).
  - TT + Plasma (2/4): 8 per arm per tick → 480/s at 30 Hz, 960/s at 60 Hz (tick rate UNKNOWN).
  - Temple main attack: unlimited pierce, 4 layers with carry-over, every 0.068 s.
- **Cost cliffs:** 3/x costs ≥ $22 900; 4/x costs $122 900 before sacrifices; 0/4 costs $34 400.

## Open questions (Super Monkey)
1. **Temple sacrifice rules:** which tower types feed Explosion/Freeze/Glue/Sharp/Wind; how the sacrificed value maps to levels 1–5; radius of the sacrifice (`TempleSacrifice.weapon` TargetRange 140 → 180/210 with range upgrades, INFERRED to be the sacrifice radius); how slots 7/8/10–34 get activated; Evil Temple activation. Hard-coded — not in data.
2. Game tick length (TT 0.017 s; Plasma + TT negative cooldown).
3. Does Bloon Annihilation (`Kill`) destroy ZOMGs and children outright (no children released)?
4. `RoboMonkey.weapon` exists but no upgrade uses it.
