## Derived notes
- **Spikes per second and max layers/s** (ideal, all pierce used): pile pierce × damage ÷ interval.
  - 0/0: 5/2.29 = 2.18. 2/2: 10/0.86 = 11.6. 2/3 SHREDR vs MOAB: 10 × 4 / 0.675 = 59.3.
  - 4/2 mines: 16/0.5 = 32 by contact, plus up to 40 × 5 = 200 per explosion every 0.5 s.
- **Standing stock:** with a 20 s life, at most life ÷ interval piles exist at once (0/0: ~8.7 piles = 43.7 pierce on the track). Fewer if piles are used up.
- Spikes persist between rounds within their 20 s life (`RemoveOnRoundEnd` false). The wiki's flash text "unused spikes disappear at the end of each round" does not apply to this version.

## Raw-field glossary (specific)
| Field | Meaning | Evidence |
|---|---|---|
| `OnlyCollidePastCutOff` | Projectile collides only after reaching its destination | INFERRED (spikes land, then work) |
| `GraphicsAtPierceLevels` | Sprite per remaining-pierce fraction | cosmetic |
| `Movement.Type MotionCurve` / `Curves` | Arc to the landing point | INFERRED |
| `RandomDelay` (Spike Storm) | Random 0–1 s delay before each pile lands | INFERRED |

## Open questions (Spike Factory)
1. White Hot Spikes: all-select vs first-select (changes SpikeBall/SHREDR/Storm damage types, see above).
2. Does the Spike Mines explosion trigger on expiry (20 s) as well as on pierce exhaustion? Data: `TasksToProcessOnTerminate`. "Terminate" presumably includes expiry (INFERRED).
3. Napalm tick damage per tick (assumed 1 layer per `DamageRate` = 2 s).
4. Do spikes hit camo bloons without camo detection? (The tower has `CanTargetCamo` true anyway.)
