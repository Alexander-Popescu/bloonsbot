# 05 Opportunity analysis: the opponent's field

The mirror image of `04`. We continuously simulate **our** affordable rushes against a **copy of the opponent's board**, with their towers in the same spots, to find a knockout. Their weakest moments come from events we can observe:
- selling to fund a big push;
- spending everything on farm upgrades;
- having just used their Tower Boost.

## 1. Modelling the opponent's board

- **Towers.** Perception reads tower type, position and upgrade tier from their half of the screen. Positions snap to valid placements using their side's mask (`tools/decode_mask.py`).
- **Targeting.** Unknown, so assume their best targeting for the threat in question. That is conservative for us.
- **Boosts.** Tower Boosts left, plus whether one is on cooldown (activation is visible: `research/powers.md` §9 lists the visual and audio cues). Red Hot Spikes left, and any spike piles already on their path.
- **Their reactive cash.** From our estimate of their economy. Here we use the **upper** bound, because it's conservative when deciding to attack: assume they can afford the best reaction.

## 2. Searching for a knockout

A knockout is a rush that, after the opponent's best time-feasible reaction, either:
- leaks a MOAB-class bloon (616+ lives > 150); or
- takes their lives to 0.

Search:
- **Our constraints are exact:** our cash, our unlocks, the 5-slot queue, our Bloon Boosts left, camo/regrow costs.
- **Prune with dominance**, the same frontier as in `04`. Then search for the **cheapest** rush that is lethal under their best reaction. The cheapest kill keeps the most eco if it fails or is held.
- **Parallel by design.** Each candidate rush is an independent simulation of the same board snapshot, so the pool runs hundreds per sweep. L0 to prune, L1 to rank, L2 to confirm before committing cash.
- **Bloon Boost timing** is part of the search: boost to cover the moment the rush hits their weakest segment.

## 3. Triggers that make a sweep urgent

| Observed event | Why it matters |
|---|---|
| Opponent sells towers | Board weaker now; often a sign they're funding their own rush |
| Opponent buys an expensive farm or bank upgrade | Cash low, so their reaction budget is low |
| Opponent uses Tower Boost | Their strongest reaction is on cooldown for its duration and recharge |
| Opponent's Red Hot Spikes are used up | Removes their last-ditch leak stopper |
| A natural round with a weakness their board shows (camo, lead, MOAB) is about to spawn | Our rush stacks on top of it |
| A calendar checkpoint is close (e.g. round 13, MOAB unlock at round 18) | New, stronger sends become available to us |

## 4. Deciding to push

A found knockout isn't automatically sent. The decision layer (`06`) compares:
- **P(kill):** confirmed lethal under their best reaction, with the margin outside the L2 error band. Treat it as ~1 when confirmed, lower when it rests on assumptions (unknown targeting, uncertain cash).
- **Cost of failure:** eco lost by spending on non-eco sends, plus our own coverage. **A push may never break our own coverage invariant** (`04`).
- **Window.** Many windows close in seconds, e.g. their Tower Boost comes off cooldown, or their sell cash is re-spent. The executor must start the send within the window.

## 5. Pressure without a kill

When no knockout exists, the same search ranks **pressure rushes**: cheap sends that force the opponent to spend reaction resources. Their purpose is to:
- bait their Tower Boost (sets up a later window);
- make them spend reserve cash, which shrinks their next reaction budget;
- push them into selling farms.

These are scored by expected damage to the opponent's economy minus our eco loss. Weighting them is a training question (`08`).

## Revision 2026-10-17

Corrections from `docs/review/strategic_review_2.md` §2.1-§2.2 (plan: `docs/ROADMAP.md` B1-B3).

- **Saving for a kill.** The search must also look at rushes we can afford after saving: "cheapest lethal rush at
  time t + s" with the eco given up while saving priced in. The implementation searches only what we can afford now
  (`kill_save_horizon_s = 0`). A saving plan is checked against our own coverage invariant (`04`) for every second
  of the saving window.
- **Blimp kills.** A MOAB, BFB or ZOMG rush takes 30-80 s to cross a map; a kill check with a fixed 30 s horizon
  (`kill_sim_s`) never sees it leak and calls it not lethal. Use the same speed-derived horizon and "unresolved"
  verdict as `04` (B1); an unresolved kill is not a kill and is not "not lethal" either.
- **Opponent reactions.** "Their best time-feasible reaction" (§2) means the full set: Tower Boost, Red Hot Spikes
  at the exit, selling farms for cash, targeting changes and buying towers mid-rush, bounded by the upper bound of
  their cash. The current kill check plays against a static board plus a 15 % lives margin, which overstates
  P(kill) (B3).
- **Visible information only.** Their lives, boosts left and cash come from what the client shows and from our
  estimate, never from the true match state (`04` revision, B4a).
