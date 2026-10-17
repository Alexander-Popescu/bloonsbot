# 06 Decision layer

The planner turns analyzer outputs into actions. It runs the map playbook by default and deviates when the situation demands, in strict priority order.

## Priority order (each sweep)

1. **Survive.** If `04` reports a rush that isn't held:
   - first apply the fixes that must be built now;
   - then raise the reserve requirement.

   A MOAB-class leak path is always handled first.
2. **Kill.** If `05` confirms a knockout whose window is open and which keeps our coverage invariant intact, execute it now.
3. **Checkpoint readiness.** Fund the defense steps due before the next calendar round (`02`), if not already held.
4. **Economy.** Spend cash above the reserve on the best eco action (send, farm, upgrade, bank), as chosen by the Economy Projector over the planning horizon.
5. **Pressure.** Cheap pressure sends (`05` §5) when the expected gain beats the eco action.
6. **Position.** Spend leftover cash on playbook steps that aren't urgent yet.

## Phases (playbook context, not hard modes)

| Phase | Typical rounds | Focus |
|---|---|---|
| Opening | 1–~6 | Maximum eco sends, minimum defense that holds natural rounds and early rushes |
| Build-up | ~6–13 | Farms, camo/regrow readiness, reserve for the round-13 all-out |
| Transition | ~13–20 | Farm upgrades (4/0 or bank), lead and ceramic defense, MOAB readiness by round 18 |
| Late | 20+ | MOAB-class defense, ZOMG readiness, big pushes using MOAB-class sends |

Phase boundaries are trained parameters, not fixed rounds.

## Reacting to opponent decisions

| Opponent behaviour (observed or inferred) | Reaction |
|---|---|
| Heavy eco (income bound rising fast, few towers) | Run the knockout search every tick; their board is thin. If none exists, pressure sends to force spending. |
| Early farms | Same as heavy eco; also expect a sell-to-rush later, so keep the reserve |
| Banking (cash bound rising, no spending) | Assume a big rush is coming; threat analysis at their full banked cash; build ahead of the next checkpoint |
| Sells towers or farms | Urgent opportunity sweep (`05` §3); also urgent threat sweep (the sell cash may be for a rush) |
| Uses Tower Boost | Opens an attack window for its duration plus cooldown; re-rank the knockout search |
| Uses Bloon Boost | They're pushing now; Tower Boost if the threat check says it's needed |
| Sends a rush we hold comfortably | Their eco took a hit; consider a counter-push while their cash is low |
| Defends with a narrow loadout (e.g. no camo, or explosive-only vs lead/black) | The counter matrix (`research/strategy/counters.md`) seeds the rush search with those bloon properties |

## Boost management

Boosts are a scarce shared resource: 3 of each, free to use, with no global cooldown in Boosts Only.

- **Value of holding.** The planner keeps an estimate of each remaining boost's insurance value against future checkpoints. A boost is used only when its immediate value (a rush held, or a kill made) exceeds what holding it is worth.
- **Tower Boost and threats.** The threat check (`04`) counts a ready Tower Boost as a reaction. With 0 boosts left, the required reserve rises.
- **Bloon Boost** belongs to pushes: knockouts, the round-13-style all-out, or baiting.
- **Red Hot Spikes** at the exit protect against a near-leak. Pre-placing one when greedily farming early is cheap insurance.

## Commitment and re-planning

- Every multi-step plan (an attack, or a farm transition with sells) is checked as a whole before step 1. Analysis results are discarded if the snapshot they used is outdated.
- If perception shows the world diverging from the plan (placement refused, cash lower than expected, an unexpected send), the plan is dropped and the next sweep re-plans from the new state.

## Revision 2026-10-17

Corrections from `docs/review/strategic_review_2.md` §2.2 (plan: `docs/ROADMAP.md` B3, B6).

- **Priced insurance, not a lives tolerance.** "Survive" (priority 1) does not mean "hold every rush at any cost",
  and the implementation's replacement, accepting a leak of up to 30 % of current lives, is a hand-set gamble that
  compounds (150 -> 105 -> 74 after two acceptable leaks). The rule is: buy insurance against a rush when
  P(rush) x cost(rush) exceeds the cost of the insurance (eco lost, tempo lost). P(rush) comes from an
  **opponent-type prior** (eco player, early farmer, banker, rusher; hand-set first, later from replays, ROADMAP D5)
  updated by what we observe (`Reacting to opponent decisions`). MOAB-class leaks that end the match keep cost = the
  match (B6).
- **One boost policy.** The value-of-holding rule in "Boost management" must be the same in the analysis forks and
  in the layer that actually presses the button. Today the threat fork fires Tower Boost at the first spawn while
  the scripted layer withholds the last boost until round 14, so a rush "held with boost" in the fork may not be
  held in the match. Either the fork follows the policy, or the policy follows the fork's verdict (B3).
- The analyzers' verdicts used here may be "unresolved" (`04`/`05` revisions); an unresolved threat ranks as not
  held for priority 1, an unresolved kill does not qualify for priority 2.
