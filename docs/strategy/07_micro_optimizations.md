# 07 Micro-optimizations

Small timing and placement wins that add up over a match. Each one is a parameter the training harness can tune per map.

## Banana Farms

Facts (`research/towers/banana_farm.md`):
- A farm costs $1100.
- **Bananas spawn only at round start** (`AllowFiringOnlyOnRoundStart`), spread over 0–2 s, and vanish after 15 s (25 s with the Long Life upgrade) unless collected.
- A full banana farm makes $120 to $3600 per round.
- The bank paths deposit into a balance and add +30 or +80 income per round end.

Micro:
- **Buy and upgrade just before round start.** A farm or upgrade bought before the round starts pays out that round. Bought after, it waits a whole round. The executor schedules farm purchases and upgrades a short margin before the next round starts. That's predictable: 4.5 s after the current round's last spawn (`research/rounds.md`).
- **Collection route.** Bananas are clicked in a planned order (the farm spots from `03` are clustered for this). Collection runs at a lower priority than placements and boosts, but before the 15 s expiry.
- **Bank path timing.** Interest compounds per round up to the cap, so the bank should be emptied when near the cap and then re-filled. The exact order of interest, deposits and the cap is an open question (`10`).
- **Farm vs eco sends.** Eco sends pay back in about 150 s through income. The projector compares that with farm payback per round at the current round length. Round length varies by round, so the comparison does too.

## Eco sends

- Income changes the moment a send is bought, so **eco as early as cash allows**. Every second a send waits costs income.
- **Keep the queue full but not stuck.** The 5-slot queue is processed in order, so eco sends shouldn't be queued behind an attack that must go out now.
- **Pick the best send by eco per second of queue time**, not just eco/$, since queue throughput limits eco. Grouped pinks are the classic choice once unlocked.
- **Stop eco** when the threat analyzer's reserve requirement needs the cash, or before our own push.
- Eco sends are also bloons the opponent must pop. In the search they double as weak pressure.

## Selective popping (don't pop what kills you)

Bloon speeds relative to red (`research/bloons.md`): MOAB 1.0, BFB 0.25, ZOMG 0.18, Ceramic 2.5, Rainbow 2.2.

- Popping a **BFB** releases **4 MOABs at 4× its speed**.
- Popping a **ZOMG** releases **4 BFBs**.
- Popping a **MOAB** releases **4 Ceramics at 2.5× its speed**.

If that happens too close to our exit, the faster children leak, and one MOAB leak loses the game.

Controls the bot actually has (the game has no "hold fire"):
1. **Placement order along the path.** Put MOAB-class damage early on the path, so children spawn with the most path left to cover. The playbook spot scoring (`03`) weights this.
2. **Targeting mode** per tower. For example, have late-path towers target strong or last only when they can finish the children.
3. **Late-path damage budget.** The simulator checks, per MOAB-class bloon, where it will pop and whether the children will clear before the exit. If not, the fix is more early-path damage or child cleanup near the exit, not more late-path MOAB damage.
4. **Red Hot Spikes** near the exit to catch ceramic/MOAB children that slip through.

The same logic applies offensively: a rush that makes the opponent pop a BFB near their exit can leak MOABs, so the opportunity search (`05`) simulates children, not just the parent.

## Other micro

- **Sell and rebuy.** Selling refunds 80% instantly with no decay, so moving or respeccing a tower costs 20%. The planner may sell a farm to fund an emergency reaction, priced as cash now vs income lost.
- **Ability timing.** Abilities (e.g. Village Call To Arms, Supa-Vac) are fired by the threat logic like Tower Boost: when a rush needs them, never on cooldown for nothing.
- **Tower Boost overlap.** Fire it so its 12 s covers the densest part of the incoming rush in our range, not when the first bloon appears.
- **Placement precision.** The executor snaps every placement to a mask-valid position (`tools/decode_mask.py check`). It verifies the placement happened before spending more.
- **Round-start alignment.** Several actions (farm buys, pushes stacked on a natural round) are timed from the predictable next-round start time.
