## Derived (rough)
- **Grab rate** = 1 ÷ interval: 3.3/s (0/0), 4.4/s (1/x), 10.1/s (x/3).
- **Real throughput** is capped by:
  - travel time back to the tower (distance ÷ 420);
  - shred time per bloon (layers × `DamageRate` ÷ `Amount` — UNKNOWN exact formula);
  - `BloonStoreCap` (default UNKNOWN; 12 at x/2, 36 at x/3).
  - Shred estimate: a rainbow (5 layers to red) takes ~5 s at tick 1 s, ~2 s at 0.4 s.
- No `Damage` tasks, so the generic "ideal dmg/s" column is blank.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `UseBloonStore` / `BloonStoreCap` | Bloons held inside the chipper / max held | Upgrade "Faster Shred" + "Triple Barrel" raise the cap |
| `ShredBloon.Amount` / `DamageRate` / `ShredsMultipleLayers` | Layers removed per tick / seconds per tick / whether a tick may cross layers | Faster Shred lowers DamageRate ("decreases the time bloons take to shred") |
| `Movement.ReturnToSender` (`Speed` 5000 out, `ReturnSpeed` 420 back) | Suck animation: instant out, carry back at 420 | INFERRED |
| `VacStatus` | Supa-Vac pull/hold status | Description |

## Open questions (Bloonchipper)
1. Default `BloonStoreCap` (before Faster Shred), and what happens when the store is full.
2. Exact shred formula (layers per tick, children handling, `Duration` 1 meaning).
3. Order dependence of Suckier vs Triple Barrel multipliers.
4. What is spat out (remaining layers or nothing) and in which direction ("spitting what's left out the back").
