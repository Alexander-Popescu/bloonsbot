# 04 Threat analysis: our own field

**Coverage invariant.** At every moment: for every rush the opponent can afford to send before time T, our board, plus reactions we can complete before that rush reaches each tower, must lose 0 MOAB-class bloons and keep lives above 0. If it can't, fixing that outranks everything except an immediate knockout of the opponent (`06`).

## 1. What the opponent can afford (bounds)

We can't see the opponent's cash directly (open question in `10`), so we keep an interval:
- **Income.** Starts at 250, then changes with each send they make, by that send's eco value (`research/bloon_sends.md`). Their sends are observable as bloons arriving on our side. A Monkey Town tower changes eco by ±20%.
- **Cash.** Start $650 + income every 6 s + farm/bank revenue (their farms are visible on their board) − visible spending:
  - towers and upgrades are priced from the data;
  - sends are priced from the bloons we see;
  - sells add back 80%.
- **Uncertainty.** Comes from unseen events (banana collection efficiency, timing of their purchases). The **upper bound** is used for threats.

Once the bounds are calibrated, an observed-vs-predicted mismatch (e.g. they send something costing more than our upper bound) flags a perception or model error.

## 2. Enumerating rushes

A rush is a sequence of sends, each with a type, count, timing, and camo/regrow modifiers. Bloon Boost timing is included while the opponent has boosts left and they're off cooldown.

Constraints:
- **Cash:** total cost ≤ opponent cash upper bound at the time of each send.
- **Unlocks:** only sends unlocked at the current HUD round (file value + 2); camo from round 12, regrow from round 8; no modifiers on MOAB-class.
- **Queue:** at most 5 queued sends, processed in order. This caps rush density and is the main thing that keeps the search finite.
- **Natural round overlay:** the rush lands on top of the natural round already spawning, and the next round starts 4.5 s after spawning ends.

Search strategy:
1. **Dominance pruning.** For each round, keep only sends on the efficiency frontier for each threat axis:
   - RBE per $;
   - RBE per second of send;
   - camo, regrow, lead, MOAB-class;
   - speed.

   A send that is worse on every axis than another unlocked send is dropped.
2. **Adversarial search.** Fill the 5-slot queue from the frontier, scoring each candidate rush by L0 margin against our board. Use beam search or branch-and-bound on "least margin", since we want the worst rush, not all of them.
3. **Confirm** the k worst at L1, and at L2 if the margin is inside the calibrated error band.

## 3. Our reactions (what the defender can still do)

For each candidate rush, the check also simulates our best response, constrained by time. A response counts only if it lands before the rush reaches the tower it relies on.

| Reaction | Lead time | Notes |
|---|---|---|
| Tower Boost | instant | ×1.8 attack rate for 12 s; uses left and cooldown tracked |
| Red Hot Spikes | instant | 20 pierce at a chosen path point; best near the exit |
| Buy/upgrade tower | executor latency + placement | Cost from cash on hand only |
| Sell farm/bank for cash | instant (80% refund) | Costs future income; the decision layer prices it |
| Change targeting | instant | e.g. move MOAB damage to first or strong |

The threat check returns:
- `margin`: worst-case lives left, with any MOAB leak = −∞;
- `failing_point`: which segment or tower breaks;
- `required_reserve`: the cash that would turn every failing case into held, using the cheapest reactions.

## 4. Outputs used by the planner

- **Reserve requirement R(t):** cash to keep unspent, because reactions bought with it would hold all rushes. Eco and farm spending only uses cash above R(t).
- **Proactive fix list:** if no reserve level holds a rush (it arrives faster than any reaction), the fix must be built now. These are the cheapest placements or upgrades that raise the margin above 0.
- **Checkpoint status:** for each upcoming calendar round (`02`), the held or not-held result if the opponent banks from now until then. This catches "they're saving for round 13".

## 5. When it runs

- On every 6 s income tick.
- Immediately when:
  - we spend (our board or cash changes);
  - the opponent sells, upgrades or places (their cash bound changes);
  - a send is detected, in which case the actual incoming bloons are simulated first, then the rest of their possible queue on top;
  - the opponent uses a boost.
- The **natural-round baseline** for the current and next round is cached and reused across checks.

## Revision 2026-10-17

Corrections from `docs/review/strategic_review_2.md` §2.1-§2.3 (plan: `docs/ROADMAP.md` B1-B4). They override the
text above where they conflict.

- **Horizon from bloon speed, not a constant.** A rush check must simulate until the rush is resolved. The
  implementation (`decision/config.py` `threat_sim_s = 15` after the last spawn) stops long before a BFB (50-60 s on
  Park) or a ZOMG (65-80 s) reaches the exit, so blimp threats are judged held. The horizon is the slowest rush
  bloon's remaining path time plus its children's, and the stop condition is "every rush bloon and child gone" (B1).
- **Unresolved is a verdict.** A check that hits its time budget with rush bloons alive returns "unresolved", never
  "held". Unresolved escalates (longer fork, or the surrogate once it exists, ROADMAP D1); it is never treated as
  safe (B1).
- **Checkpoint threats are part of the check** (§4 "Checkpoint status" is not implemented yet). For each upcoming
  calendar round r: the opponent banks until r and then sends; the reserve R(t) is derived from it with
  `analysis/eco.py` `latest_safe_buy` / `max_cash_at` (B2).
- **The full reaction set of §3 is required.** The current fork only fires Tower Boost at first spawn
  (`analysis/_core.py:437-441`). Red Hot Spikes, farm sells, targeting changes and mid-rush buys must be in the
  fork, and its boost policy must equal the one the match player actually follows (the scripted layer withholds the
  last boost until round 14), otherwise "held with boost" is not held in the match (B3).
- **No privileged information.** The bounds of §1 come from the Observation only. Opponent lives, power state and
  send queue are read only if the real client shows them (`docs/backlog/FEATURE_QUEUE.md` §2 decides what is
  visible); the decision layer must not read the true match state (B4a). Queued opponent sends stay in the belief
  and are paid in the cash ledger; bank and village discounts belong in the upper bound (B4b).
- **The opponent field is a lagging mirror.** What we see of the opponent is delayed by network latency; the sim
  must model a latency distribution rather than read the authoritative field with zero latency, so the threat
  check does not over-trust fresh observations (B4b).
