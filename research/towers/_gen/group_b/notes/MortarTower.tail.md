## Derived
- **Ideal layers/s** = MaxTargets × damage ÷ interval: 0/0 19, 0/4 76.9, 4/0 277.8, 4/2 381.7.
  - Real values are much lower unless 40/100 bloons sit inside the blast. The scatter radius (60/30) also matters: the blast centre is uniformly random within the scatter circle (INFERRED).
- The bot must **choose the target point** for this tower (manual targeting).

## Open questions (Mortar)
1. Shell flight time (fire delay 0.7 s = wind-up; is there additional flight time?).
2. Napalm damage per tick (1 layer assumed) and whether `MultiLayerDamage` carries over.
3. SignalFlare: does it decamo only bloons popped by the flare, or every bloon hit?
4. Pop and Awe Napalm `IgnoreImmunity`: does it really burn MOAB-class?
5. Scatter distribution (uniform in disc vs other).
