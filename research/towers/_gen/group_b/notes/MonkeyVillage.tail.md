## Derived
- **Village discount:** a tower placed in radius costs 0.9 × price. Upgrades bought while in radius cost 0.9 × upgrade price. Rounding and stacking of several Villages are UNKNOWN.
  - Break-even: a $1250 Village saves $125 per $1250 spent in radius, so ≥ $12 500 of purchases inside the radius to pay for itself (ignoring its other buffs).
- **Attack speed:** Jungle Drums → interval ÷ 1.15. Call to Arms → interval × 0.5 for 10 s every 60 s. Energy Beacon makes the CTA cooldown 60 × 0.7 = 42 s only for a *different* Village's CTA in radius; whether a Village buffs itself is UNKNOWN.
- **Range buff:** a tower's `TargetRange` × 1.15. Spike Factory and Ice Tower use `UseRangeModifier`, so their spike-placement and freeze radii should also scale (INFERRED).

## Raw-field glossary (Village specific)
| Field | Meaning | Evidence |
|---|---|---|
| `TowerModifier.Range` | Aura radius (game units) | Upgrades "+15/+25 Range" match descriptions of larger radius |
| `Modifier.Cost` | Price multiplier | Tower description "Reduces cost … by 10%" |
| `Modifier.TargetRange` | Range multiplier | Beacon "+15%" |
| `Modifier.Cooldown` / `FireDelay` | Interval multipliers | Jungle Drums "15% faster" (1/1.15) |
| `Modifier.PoppingPower` | Pierce (×a + b) | Fort "+1", CTA "increases pierce" |
| `Modifier.AbilityCooldown` | Ability cooldown multiplier | Energy Beacon "reduced by 30%" |
| `Modifier.CanPopAllBloons` | Ignore damage immunities | MIB "pop all bloon types" |
| `PriorityLevel` / `ReplacesPriorityLevel` | Modifier conflict resolution (a higher level replaces lower?) | INFERRED, UNKNOWN details |
| `TerminateOnUserUpgrade` | Modifier is removed/re-created when the Village is upgraded | INFERRED |

## Open questions (Village)
1. Do multiple Villages' buffs (discount, drums, beacon) stack? What is the priority-level conflict rule?
2. Exact meaning of Monkey Town's `CashPerPop [1.0,0]`, and whether `MonkeyTownIncomeMultiplier` 0.2 is per Monkey Town or global.
3. Does MIB `CanPopAllBloons` let sharp attacks hit frozen bloons? Does it cover the Foam/Juggernaut/MOABMauler special damage types (which would make them hit everything)?
4. Does Call to Arms' radius grow with MIB/CTA (+25)? Does the CTA modifier stack with Overclock (PriorityLevel 3 vs 4, both `ReplacesPriorityLevel`)?
5. Game tick rate (needed for Energy Beacon DPS).
6. Village discount rounding.
