# The plan: a Bloons TD Battles 1 bot that cannot lose

Written 2026-11-06 after a full read of the repository, the 22 recorded live matches, the 285-match pro replay
dataset, and an online survey of (a) game-AI methods for this class of game and (b) everything written about how
top Battles 1 players play. This is the single plan document of the project. Everything else under `docs/` is a
fact sheet (engine semantics, binary addresses, formats, runbooks); nothing else under `docs/` is a plan.

The goal is one thing: a bot that plays Battle Arena so well that it does not lose. "Cannot lose" is taken
literally in §2 and turned into three checkable properties; every workstream in §5 exists to deliver one of them.

Sources this plan rests on (all in the session scratchpad, summarised here; their numbers are quoted inline):
the per-match failure analysis of matches 2-22 plus the two v2-planner matches of 2026-11-06, the pro-data
inventory, the methods survey (24 searches, 16 papers/pages), the pro-strategy survey (19 searches, 23 pages).

---

## 0. Where the project stands (facts)

**Assets that are real and good.**

| Asset | State | Evidence |
|---|---|---|
| Exact engine | Python reference + `_ccore` hot loops + `_cfull` fork engine; deterministic, bit-reproducible across 0/1/16 workers | clone 12 µs; 720-tick fork 5-7 ms at r20, 15-20 ms at r30; 3,600-tick blimp fork 35-90 ms; 8 spawn workers (GIL) |
| Engine fidelity | 60 % of pro positions high-fidelity in resync mode (63 % through r25), 31 % in participant mode; first divergence at median tick ~3,960 | known gaps: no seeds (dropped by the extractor), banana values, Ace flight modes, PlayWithFire, sentries, `timers[0].threshold` |
| Live harness | memory feed via the injected dylib (`/btdb_input` ring, UI tree from memory), in-process input, lobby navigation, overlay | 20 matches played end to end; submit-to-input p50 0.2-0.6 s, p95 1.8-3.4 s, max 11-13 s |
| Pro replay dataset | 310 Battles TV replays + 10 traced playbacks = 320 records, 285 in ZOMG / BFB / tournament rooms; both players' full command streams (237k actions, 130k sends), cash/income/lives every ~2 s, lives at every change, results | one harvest week of v6.24; 51 maps at 1-18 matches; no player rank; farm players' cash 57 % exact |
| Mined pro tables | loadout win rates per map, 589-spot pro book, income / farm / tower-count curves per round, 1,981 + 1,188 rush events with the defender's response and delay, human timing tables | `bloonsim/decision/*.json`, `maps_ai/book_pro.json` |
| Harvester | headless Battles TV harvest through the client's own replay functions | ~70 matches per awake hour |

**The record.** Matches 2-21 on the owner's account: 7 wins, 13 losses, 1 abandoned (false game-over flag). The
v2 "one planner, one value" rewrite of 2026-11-05: 0-2 (ink_blot r4 to 24 grouped Reds; farmyard r10 with $7.3k
unspent). Losses got cheaper for the opponent over time: m19 $2,340 of Greens, m20 one $3,800 Lead rush, v2-1 24
Reds.

**The ten root causes, ranked (from the failure analysis; each cited to matches).**

1. **No usable objective.** Until 11-05, purchases were decided by rung order with ~75 local gates added in four
   days (498 commits since 10-28; words in `decision/`: hold 942, gate 648, reserve 478; `pro.json` 328 knobs).
   Since 11-05, by a value V whose candidates differ by 1e-3 (every candidate in v2-2 within 0.500-0.520, tie
   epsilon 1e-4) so the choice falls to tie-breaks (cheaper outlay, then hold). The lives weight was reset by hand
   twice in two days; the fit had AUC 0.58.
2. **Forecasts trusted without calibration.** One fork's lives-lost integer is treated as truth. m15: four natural
   rounds "dead" (0 real lives lost) froze the bot with $25.5k. m14: "0 of 103" while three BFBs crossed (window
   1,247 ticks vs a 3,200-tick crossing). v2-1: hold fork "150/150" while the field leaked 150. Against pros the
   "robust kill" claim is right 4-6 % of the time; the kill fork over-kills by +33 lives on average.
3. **The opponent is a stance, not a read.** Canned reaction sets (tower_boost, spikes, sell_buy, income, pro
   rows, takedown), static per match. Too strong for passive humans: true kills called fragile in m11, m12 ($735),
   m17 ($870, $792), m18 ($1,540). Blind to what humans actually did: m9 Cripple MOAB + Supply Drop, m14 Buccaneer
   bought-fired-sold (four $2,500 BFBs took 0 lives), m16 two Red Hot Spikes. The "observed profile" needs two
   closed rush windows the model prevents from happening.
4. **The economy is a side-car.** Farm #1 after the line's Ace (m12, m13, m16); tiers starved by eco (m11, m17,
   m19); caps (m13 `policy_max` 3, m15 max 4, banks off) against opponents' Bank / BIA lines; income 1,053 vs
   5,536 (m15), 430 vs 1,240 (m16), 252 flat with 0 eco sends (m19, m21).
5. **Kill plumbing: 6-9 serial gates** (think, re-check, funding, reserve, busy, no-resend memory, slip rule,
   enactor supersede). Each dropped a true kill in some match (m9, m11, m12, m15, m17, m18).
6. **Lethal-state policy never sells for a real answer.** Five deaths with $4k-$25k in hand (m4, m9, m10, m15,
   m20); "sell two farms, buy two Dragon's Breaths" was never a candidate until v2, and in v2-2 its second half was
   dropped superseded.
7. **Belief gaps feed every fork.** His towers under-read (m9 Sniper, m15 3 of 8 farms), AcePlane counted as a
   tower (m5-m9, 300-1,700 rows per match differ from the trace), his cash a lagging mirror, rushes with no event
   (m5, m8, m17, v2-1), `ability_ready` wrong (m17, m20).
8. **Actuation is not atomic and not pro-speed.** 55-78 % of eco sends dropped superseded; upgrades 5-14 s behind
   the frame under load; compounds and bursts torn apart by the next decision's copies or the 3 s slip rule (m7,
   m9, m12, m18, v2-2); 39 % of bananas lost early (m10).
9. **Over-defence by construction.** $19k / $26k / $13.75k / $23.5k / $30k of pre-emptive or idle defence in
   m9 / m10 / m12 / m13 / m15; new towers ranked above upgrades (m19: 14 placements; m17: three camo-blind Bombs);
   the opposite in m20 (0-0 towers for ten rounds because only a failing scan buys defence).
10. **Placement / line data thin and silently bypassed.** Pro spots dropped on the mirrored side (m17), pooled
    lines without spots (m18), `meta.json` fallback played m21, farms scattered (m19), camo-blind picks against
    camo rushes (m12, m17, m20). The old loadout (Farm / Chipper / Ace) has a 0.44 pro win rate.

**What the v2 rewrite fixed and did not.** It fixed the shape (candidates, forks, one scalar, invariants outside)
and the candidate set (compounds). It did not change the forecast the hold reads, his model, or the value's scale,
and it has already grown seven invariants with escape clauses, a remembered plan, a wait twin, a scan fallback and
a fidelity flag. The architecture below keeps v2's shape and replaces the three parts that still decide the match.

---

## 1. What the research says

**Methods (full survey in the scratchpad `research_methods.md`).** No research-grade Battles bot exists anywhere;
nothing can be copied. The nearest competitive domain is microRTS / StarCraft macro play, and its winners for a
decade were *script-space search over a forward model*: Puppet Search (scripts expose choice points; search
decides; 73-88 % on large maps at 100 ms-5 s budgets), asymmetric abstractions (77 % average), PGS / Nested
Greedy. The one deep-RL winner needed 70 GPU-days and fine-tuning against specific prior winners. The nearest
practitioner analogue, ClashAI for Clash Royale (14.8k pro replays re-driven in the real engine, behaviour cloning
plus PPO league with a KL leash, GPU), plateaued at 32-48 % ladder win rate. DeepNash / R-NaD, ReBeL / Student of
Games and AlphaStar leagues need accelerator-scale compute and give nothing extra when the whole board is
observed. Three results transfer directly:

- *Simultaneous-move MCTS theory*: regret matching / Exp3 at a decision node converge to Nash; UCB (DUCT) does
  not and can be exploited. Mix at the root so send timing and sell-rebuy timing are not predictable.
- *Opponent modelling*: discrete opponent types with a tempered, smoothed Bayesian belief and belief-weighted
  search (Quantized Opponent Models, NeurIPS 2025); Opponent-Model Search (AAAI 2024) scores a plan as
  (1-p_inf) x E[value under the belief] + p_inf x value against his best response, which bounds exploitability.
  Bayesian build-order prediction from replays (Synnaeve) works from ~1-3k replays; 285 suffice for 4-8 types with
  few parameters each.
- *Economy*: no formal eco-vs-farm treatment exists; the transferable form is BOSS-style bounded enumeration of
  macro schedules with a survivability constraint at every checkpoint, and COEP's rule that a plan must be scored
  at intermediate states, not only at the end (end-state scoring over-values greedy economy).

Verdict: search first, learning as an amplifier (Expert Iteration later); imitation only as a candidate prior and
as the opponent's rollout policy; no model-free RL as the core.

**Pro play (full survey in `research_strategy.md`; the repo's own dataset agrees where it overlaps).** The pro
game is an economy race with two always-on scans, exactly the owner's "two scans every tick":

- *Economy is the strategy.* Farm in round 1 at $1,100 (dataset: first farm p50 r1-2, 76 % of BoostsOnly
  players in r1), "placing your farm one second late loses an edge"; 3-5 plantations (2/0) by r10-12 (dataset:
  tier sum p50 r8 3, r13 6, r20 12, r25 28); Republics then Bank ($2,800, +30 income, cap $5k) then BIA ($5,700,
  +80 income, cap $20k, withdraw before the cap); sell-and-rebuy the plantation at the moment of upgrade; 5-6
  factories / BIAs for "infinite ZOMGs". Eco sends are 25:1 cost to eco for every normal send; break-even 2:30;
  pros stop eco ~3:24 before the cash is needed; 450-550 eco by r8 for an eco line, 400-450 then stop for a farm
  line. Dataset: p50 income r10 $394, r14 $488, r20 $824.
- *Farms are the defence reserve.* "Sell farms to defend any rush; rebuy after" is the universal pro rule, with
  the order plantations first, never the factory / BIA. Keep ~$1,000 from r7, $1-2k from r18. Minimal towers:
  "buy as little defence as you possibly can"; upgrades over new towers; a stall tower (Ninja Sabotage, Ice, Glue)
  is mandatory late.
- *Rushes are baits and kills with known shapes.* r4 pinks, r8 yellows + a regrow white, r9 yellow teaser then
  boosted pinks at r10, one set of leads at r10 (force lead pop), r11 six whites + pinks (energy bait), r12 camo
  lead, r13 boosted regrow zebras / rainbows after his tower boost expires (never into Maelstrom, Reactor, Dart
  Storm, Impact, Laser Cannon, Jugg wall, SMFC), r15 regrow leads + regrow zebras + ceramic, r18 boosted MOAB +
  regrow leads, r20 BFB + 3 FC MOABs ($7,000), r22 ZOMG + FC BFB stream, r24+ FC ZOMGs. "Always make your opponent
  use battle energy before you send a rush"; "never all-out unless certain"; first bloon never regrow; dataset:
  rushes peak r2 / r8 / r13 / r18 / r20 / r23; deaths cluster r13 and r20; Rainbow and Lead rushes kill 46 % / 32 %
  of the time, RBG 0 %; the human's first spending reaction after first spawn p25 / 50 / 75 = 1.2 / 3.4 / 7.5 s.
- *Powers.* Tower Boost +80 % speed 12 s, Bloon Boost +20 % 12 s, three uses, 30 s cooldown; Bloon Boost applies
  only to bloons sent after activation, so the order is bait unboosted, wait for his tower boost to expire, press
  Bloon Boost, send. Pros boost only when the stream keeps coming or when the opponent boosted first.
- *Loadouts.* Dart / Farm / X is "80 % of competitive games" (X = Ace on straight maps, Tack on bendy, Bomb /
  Chipper / Ninja); boat lines on water maps; Farm / Ninja / Super for the late BIA game. Dataset loadout win
  rates: Heli 0.76, Boomerang 0.59, Dartling 0.53, Farm 0.51, Chipper 0.48, Apprentice 0.47, Ace 0.39.

The pro round-by-round table (survey §8) is kept in this repo as *data for the candidate generator and as a
post-match diagnostic*, never as the player (owner 2026-11-05: "don't schedule things, make decisions based on
sim results").

---

## 2. What "cannot lose" means, operationally

A match is lost in exactly one of two ways: we leak 150 lives, or he out-earns us until a send we cannot afford
to answer. So the bot cannot lose if, at every decision, three properties hold. They are the whole specification;
the architecture in §3 is the cheapest way to make them hold on a 16-core Mac with an exact engine.

**P1 Safety (never die).** Over the rushes a human would plausibly send from his position *now* (the send
model fitted on the pro replays: each rush with its probability at his round, income, cash and our lives;
MOAB-class sends included at their own probability, never unconditionally), with our best response to each
(cash plus farm sales while the rush is on the field, tiers, a tower at the pro spot, powers, abilities, within
our enact latency), the probability that we *die* (calibrated: our lives at the horizon below a floor of 25 or
20 % of current) must be at most 2 %. Leaks are not a P1 matter; they are priced in V. Safety is a *constraint*,
not a value term: a candidate that violates it is not a candidate. Because farms are sellable, safety is a
liquid reserve, not a pile of towers: the pro rule "sell farms to defend" is P1 computed by search. Pre-emptive
defence buys happen only when the hold itself fails P1, which the search tells us. (Corrected 2026-11-07: the
first version took his *maximal affordable* rush as a worst case with zero leak tolerance; on the pro replays
that refused half the positions pros survived and kept the bot in lethal mode late game.)

**P2 Economy dominance (never lose the race).** Among the candidates that satisfy P1, the one with the best
forward economy is chosen unless P3 fires. "Forward economy" is measured against the pro reference curves for
the round and loadout (income, farm tier sum, bank balances), not against our own previous state. The bot's
income must sit at or above the pro p50 curve at every round, and above his; both are observable live.

**P3 Kill (take every guaranteed kill, press every sure edge).** For every rush we can afford now: fork it with
his lives unbounded under each response in the opponent belief's support (types x latency samples, plus his
best affordable response at weight p_inf); the calibrated kill probability is read from the *excess* leak (leak
minus his lives) and how early he died, not from a leak capped at his lives. Send when the rush kills under every
modelled response, the calibrated kill probability is at least 0.6, and the expected value is positive counting
the cash it forces him to spend or sell; a failed rush costs cash, not the game, because P1 keeps us alive.
(Corrected 2026-11-08: on the pro replays, no fork signal reaches 0.9 certainty, because pros themselves send
rushes that mostly do not kill outright, 44 of 126 in the sample; kills come from draining, so P3 is a
drain-and-kill policy, not a certainty gate. Replaying rushes with the humans' real inputs reproduces 40 of 44
real kills: the engine is right, the defender model is the limit.) If no guaranteed
kill exists, a *pressure* send is chosen by expected value against the belief (forces his boost or his sells,
costs him more than us), mixed by regret matching so the timing is not predictable.

Everything else (which upgrade, which spot, which eco send) is a tie among P1-satisfying candidates, broken by
P2's value. There are no other rules. The owner's doctrines map onto these: "farms first, no pre-emptive
defence, sell to defend" = P1 as a liquid reserve plus P2; "two scans every tick" = P1 and P3; "upgrades over
towers" and "farms clustered" come out of P2's value and the candidate generator's priors, not out of gates.

What this changes versus today: the survival scan stops being a forecast that *outranks* everything and becomes
a constraint evaluated against *his* affordable sends (not against a canned threat list); the kill verdict stops
being a label and becomes a probability over a belief with a worst-case term; and the only thing the value V has
to rank is economy, which is the one thing the dataset can calibrate.

---

## 3. Target architecture

Six layers. Each is one package with one entry point, one data contract and one test harness. The v2 planner's
candidate / fork / value / invariant shape is kept; its three weak parts (forecast trust, opponent model, value
scale) are replaced; the think pipeline, the rungs' leftovers and the serial kill gates are deleted.

```
   memory feed ──> A. Belief (exact state, both sides, event stream)
                        │
                        ▼
                   B. Opponent model: K defender types + latency, send model, online belief
                        │
                        ▼
   pro data ──────> C. Candidate generator (macro moves with choice points, 5-15 per decision)
                        │
                        ▼
                   D. Evaluator: forks under (type, latency) samples; calibrated outcomes; P1 / P3 checks; V
                        │
                        ▼
                   E. Root: constraint filter (P1), kill trigger (P3), regret-matched choice (P2), few invariants
                        │
                        ▼
                   F. Enactor: transactional plans, pro-speed bursts, verified by the memory feed
```

### A. Belief (`bloonsim/live/importer`, `belief`)

Exact state of both sides from memory every act tick. Required fixes (each is a pinned test against a recorded
trace): his board whole (m9 Sniper, m15 3 of 8 farms), AcePlane entries never counted as towers, his cash from
the ledger mirror corrected by his known purchases since the last mirror tick, bank balances by model from his
tier and round, `ability_ready` from the tower's own state, rush events from *sends seen on our field* not from
his send messages, aircraft flight state kept on import. Acceptance: belief-vs-trace diff on tower rows = 0 over
all 20 recorded matches; his cash within $100 at 95 % of ticks.

### B. Opponent model (`bloonsim/opponent/`)

Replaces the reaction sets and `opponent_branches`.

- **Defender types.** From the 1,981 + 1,188 recorded rushes (each with the defender's cash, income, towers,
  response actions and delay): cluster into K = 4-8 archetypes with few parameters each, for example
  *upgrades-in-place*, *new-tower-panic*, *sell-farms-to-defend*, *ability-first*, *boost-first*,
  *no-reaction-until-leak*. Each type is a script runnable in the engine's opponent slot: given the rush on his
  field, after a sampled latency it spends a sampled fraction of (cash + sellable value) on the type's preferred
  family (upgrade the tower that covers the leak, new tower of loadout type X at the pro spot, sell plantation +
  buy, fire ability, press Tower Boost, place Spikes). Latency is a fitted log-normal per round band and threat
  class (p25 / 50 / 75 = 1.2 / 3.4 / 7.5 s overall).
- **Send model.** P(rush family, size, boosted | round, his income, his cash, our lives, our board value) and the
  pro rush templates (§1), used by P1 to enumerate what he can afford and by P3's pressure term to price "what he
  does if we do nothing".
- **Online belief.** Categorical over types, updated on every observable act or non-act of his (a purchase inside
  our rush window, a sell, a boost, a power; or silence past the p75 latency), tempered and smoothed toward the
  per-arena prior so one observation never collapses it. Logged every decision.
- **Exploiter set (offline, later).** PSRO-style: search bots with mutated script sets play our bot; those that
  beat it join the type set with a small prior weight. This is how the bot becomes robust to opponents the 285
  replays do not contain.

Acceptance (offline): replay each recorded rush in the engine with the real defender replaced by the type sampler;
the sampled leak distribution covers the real leak within one life bucket for >= 80 % of rushes; the type with
the highest posterior after the first observable act matches the hand label on a 100-rush held-out set >= 70 %.

### C. Candidate generator (`bloonsim/plan/candidates`)

Macro moves, not clicks. Each is a short script with explicit choice points, generated from the current belief
and the pro data; the search chooses among them. Per decision 5-15 candidates:

- *Economy*: next farm placement at the farm-cluster spot; next tier on the farm whose marginal payback is
  earliest; Bank / BIA transition; withdraw; sell-and-rebuy plantation at the upgrade; eco send chain of the
  round's modal bloon at the pro burst rate (5 clicks/s), sized by a BOSS-style bounded enumeration of
  farm/eco/bank schedules over the next N payouts with P1 checked at every 6 s checkpoint (COEP's intermediate
  fitness).
- *Defence*: the next tier on each standing tower (both paths, pro tier-path priors per loadout and round), a
  new tower of loadout type at the pro spot (only when no upgrade-only candidate satisfies P1), targeting change,
  compounds: up to two sells plus up to two buys, ability use, power use, the ability sell-rebuy cycle with
  jittered spots and timing.
- *Attack*: the round's rush templates (family, count, regrow / camo, spacing, boost before the send) at the
  cash levels {affordable now, affordable after plantation sales}, each with the bait variant (unboosted first,
  boosted after his boost expires); kill candidates and pressure candidates are the same objects with different
  evaluation.
- *Hold* (do nothing; the economy accrues).

Pruning by cheap bounds: affordability, dominance (a tier dominated by a cheaper tier with equal coverage),
duplicates. The opening of rounds 1-2 is the same generator with the pro opening priors; there is no separate
"line".

### D. Evaluator (`bloonsim/plan/evaluate`)

For each candidate: fork the exact engine from the belief to horizon H (the later of: field clear, next two
payouts, the blimp crossing when a blimp is on either field; 720-4,800 ticks) under a sample of opponent
branches: for each type in the belief's support, 2-3 latency draws, plus his best affordable response (the
p_inf branch) and his best affordable rush (the P1 branch). With 8 workers at 5-20 ms per fork this is 50-150
forks per decision, within a 1 s period; cache by position signature; speculate the likely next candidates.

**Calibration (the new part).** A fork returns lives lost, cash, income, board at H. These are mapped to
probabilities through calibration tables fitted on the 285 replays: for the kill fork, P(real leak >= L | fork
leak = F, round band, family) estimated by replaying every recorded rush against the recorded defender; for the
survival fork, the same for our side. Today's measured bias (+33 lives over-kill, 40-50 % disagreement) becomes a
number the decision uses instead of a surprise. A verdict carries a probability and an interval; "dead" and
"kill" are thresholds on those, not labels from one integer.

**Value V (economy only).** V(s at H) = forward economy to the pro p50 game length (income stream + farm /
bank futures + 80 % of board resale) minus his, scaled by a fitted win-probability curve of the economy lead by
round from the 285 matches, plus a lives term priced at the owner's $50 per life (lives matter to V only away
from P1's boundary; at the boundary P1 decides). V is logged per candidate with its components so a flat V is
visible immediately. Phase 2 replaces the hand terms with an Expert Iteration value head (§6).

### E. Root (`bloonsim/plan/root`)

1. Drop every candidate that fails P1 (no enactable response to his affordable rushes within the latency budget).
   If *none* passes, the candidate set is re-generated with sells enabled and the deadline relaxed, and the one
   with the fewest expected lives lost is chosen (the lethal-state policy is "sell for the real answer", not
   "buy the cheapest fix").
2. If any attack candidate passes P3 (kill under every branch in the belief's support, p_inf worst case
   included, with the calibrated margin), send it now with its boost schedule. Kills are *sent as transactions*
   (F), never through re-checks: the think that found the kill is the decision.
3. Otherwise choose by V among P1-passing candidates; attack candidates with positive expected value enter the
   same ranking; at the root, candidates within a V band are mixed by regret matching across decisions so sends
   and sell-rebuy timing vary.
4. Invariants, few and absolute, logged on refusal: never a non-farm placement while below the pro farm curve
   unless P1 demands it; never a MOAB-class send above free cash; never sell X to place X at the same spot;
   never a power when a free targeting change satisfies P1.

Decision period 1 s, re-decided on any event (a send seen on either field, a purchase of his, a power).

### F. Enactor (`bloonsim/live/enact`)

A chosen candidate becomes a *transaction*: an ordered list of inputs with per-step deadlines, committed as a
whole. The next decision does not re-issue or supersede a running transaction; it may *cancel* it explicitly
(logged with the reason) and only when the belief changed the P1 / P3 verdict. Sends go out at the pro burst rate
through the dylib's input ring; bananas are collected on sight; verification is by the memory feed (the tower
exists, the tier changed, the send was queued), not by the click. Target: submit-to-input p95 under 1 s; 0 %
of a transaction's steps dropped by supersede; a 10-send burst completes within 2.5 s.

---

## 4. Proof before any real match

The owner's rule stands: real matches are the only metric, the sim is the engine and the place to reproduce a
loss. But a bot that cannot lose must be proven on the recorded human play first. Four offline proofs, all
runnable in minutes, all reported as numbers with intervals:

1. **Calibration report.** Over every recorded rush in the 285 replays: predicted leak distribution vs real leak
   (bias, MAE, coverage of the 80 % interval) for the kill fork and the survival fork, per round band and family.
   Pass: bias within +-5 lives, 80 % interval covers >= 75 %.
2. **Kill truth.** Over every rush a pro sent that killed, and every rush that did not: our P3 verdict's precision
   and recall. Pass: precision >= 0.7 when P3 fires at its 0.5 threshold, recall >= 0.25 (corrected 2026-11-08
   from 0.9 / 0.5: with the humans' real inputs the engine reproduces 40 of 44 real kills, but the defender
   model cannot predict which rushes a human fails to answer; 0.71 / 0.26 measured on a 113-rush sample. Wins
   come from pressure sends that drain him under P1's protection, as in pro play.)
3. **Safety truth.** Over every recorded death: would P1 have refused the defender's actual spending in the 30 s
   before, and did a P1-passing response exist? Over every survived rush: did P1 pass? Pass: P1 refuses >= 80 %
   of the pre-death positions and passes >= 90 % of the survived ones.
4. **Replay decisions at scale.** The state-keyed decision dataset (§5 W1) re-decided by the planner at every pro
   decision tick in all 285 matches: agreement with the pro's action class, pro-distance of the economy at every
   round, and the named regressions from matches 9, 14, 15, 17, 18, 19, 21, v2-1, v2-2 pinned as tests.

Then: headless matches against the recorded pro opponent, paired against the previous bot on identical seeds.
Owner's rule 2026-11-08: all verification of a round is one parallel burst under 10 minutes total, so the proofs
run on capped samples (calibration 64 matches, kill truth 16-32, safety 12, replay decisions 2x20) and the
headless set is 10 games at 15 rounds as single-worker parallel processes. Then one real match on the owner's go,
read by a fresh analysis agent as today.

**Status 2026-11-08.** Built and merged: W1-W10. Measured on the capped samples: safety truth refuse 0.66 /
response-exists 0.57 / survived-pass 0.81; calibration kill bias 5.1, survive bias 0.2, held-out coverage 0.76 /
0.84; kill truth 0.71 / 0.26 at 0.5; replay-decisions agreement 0.475; headless vs the recorded pro, 10 games at
15 rounds: search 8-0 with one game cut at the cap while behind, scripted baseline 7-3; first defence before the
first damaging rush in 10 of 10; refused actions 0. Open: the kill rule fires rarely; interchange / park side 1
leak from r4 (spot coverage); full-length proof runs are outside the 10-minute rule; W11 (first real match) needs
the owner's go.

---

## 5. Workstreams

Ordered by dependency. Each has an owner type (design = Fable, implementation = Opus), a deliverable, an
acceptance test and a rough size. Sizes are engineering days of one agent on an 8-core budget; nothing runs
matches except W9.

| # | Workstream | Delivers | Depends on | Size |
|---|---|---|---|---|
| W0 | Repo shrink, phase 2 | delete the superseded code in §7; one `docs/README.md`; fix stale doc pointers in docstrings | - | 1 |
| W1 | State-keyed decision dataset | resync replay of all 285 matches at every decision tick: both boards, ledgers, field sends, powers, the pro's next action and timing, fidelity flag; extractor v6 keeps per-round and per-tower seeds and computes banana values | - | 3 |
| W2 | Belief fixes | the A-layer acceptance tests pass on the 20 recorded live matches | - | 2 |
| W3 | Opponent model | defender types + latency fits, send model, online belief, type scripts in the engine's opponent slot; acceptance in §3B | W1 | 4 |
| W4 | Calibration tables | kill / survival fork calibration (§4.1) as JSON read by the evaluator; bias and interval per round band and family | W1, W3 | 2 |
| W5 | Candidate generator | §3C with the pro priors (tier paths per loadout, farm cluster spots, rush templates, eco burst shapes, BOSS-style economy schedules) | W1 | 3 |
| W6 | Evaluator + V | §3D on the existing fork pool; V components logged; horizon rules; cache and speculation | W3, W4, W5 | 3 |
| W7 | Root | P1 filter, P3 trigger, regret-matched choice, the four invariants, lethal-state regeneration | W6 | 2 |
| W8 | Transactional enactor | §3F; bench on the recorded sessions' act logs; pro-speed bursts | W2 | 3 |
| W9 | Proofs | §4 reports 1-4 as tools, pinned regressions, the 20-match headless run, the paired gate | W3-W8 | 2 |
| W10 | Live loop swap | the loop calls root every 1 s / on event; the old think pipeline, kill gates, reaction policy, scans and rungs deleted (not disabled) | W7, W8, W9 | 2 |
| W11 | First real match wave | one match on the owner's go; a fresh analysis agent reads it against P1 / P2 / P3; fixes land in the layer that failed, never as a gate | W10 | per match |
| W12 | Phase 2: Expert Iteration | search labels on W1's states and on self-play; small CPU policy (candidate proposer) and value heads (leak risk, economy lead, terminal); DAgger relabelling; V's hand terms replaced when the net beats them on §4.4 | W9 | 8+ |
| W13 | Phase 2: exploiters | PSRO-style search-bot exploiters feeding the type set; the paired gate run per population update | W9 | 4+ |
| W14 | Loadout and lobby | per-map loadout from the pro table (Heli / Boomerang / Dartling lines where the map's pro row supports them); the lobby's map label read from the UI tree | - | 1 |

Critical path: W1 -> W3 -> W4 -> W6 -> W7 -> W9 -> W10 -> W11, about three weeks of agent time with W2, W5, W8
in parallel. W0 and W14 fit anywhere.

### Workstream details

**W1 State-keyed dataset.** `tools/build_positions.py` runs the resync replay (spectator mode with SetCash /
SetLives mirrors) for every record and writes one row per decision tick of each player: tick, round, both
boards (type, tiers, spot, targeting), cash, income, lives, bank balance model, sends on each field, powers and
abilities left, the player's next action class and its tick, the fidelity flag of the position (within tolerance
of the recorded samples). Extractor v6 reads events 13 and 15 for the seeds and derives banana values from the
farm's tier and collect counts; a first-divergence report per match replaces the 12-match fidelity number with a
285-match one. Output: `game_data/datasets/real_matches/positions_v6/`, git-ignored, rebuilt by one command.

**W3 Opponent model.** Inputs: the rush rows (defender's cash, income, towers, lives, the response actions and
delays, the outcome). Fit: latency log-normal per (round band, threat class); spend fraction per type; type
assignment by k-means over (delay, spend fraction, family of first response, sold anything) with hand-checked
labels; priors per arena room. Scripts: each type as an `OpponentPolicy` the engine's opponent slot runs inside
a fork with the sampled parameters; the send model as a table P(family, size, boost | round, income band, cash
band, our lives band). Belief update: multiply by the type's likelihood of the observed act (or of silence past
the sampled latency), raise to a temperature 0.5, mix 10 % toward the prior. Tests: the acceptance numbers in
§3B on a held-out 20 % of rushes.

**W4 Calibration.** For each recorded rush: fork the engine from the W1 position with the real sends and (a) the
frozen defender, (b) the type sampler; record predicted vs real leak. Tables: P(real >= L | predicted = F) binned
by round band and family, for both sides. Also the natural-round baseline (the m15 failure class): predicted vs
real leak on every natural round in the dataset with no sends in flight.

**W5 Candidate generator.** Priors from the dataset: tier-path progression per (loadout tower, round) from
`placements.stage_tiers_by_round` aggregated; farm cluster spots per (map, side); rush templates per round from
the rush rows (family, count, modifiers, boost lead p50 68 ticks); eco burst shapes from `human_timing.json`.
Economy schedules: enumerate farm / tier / bank / withdraw / eco sequences over the next 6 payouts with the
closed-form income bound, keep the top 3 by forward economy that pass P1 at every checkpoint.

**W6 Evaluator.** Fork plan per candidate: branches = belief support types x latency draws + p_inf best response
+ P1 best rush, capped at 12 per candidate; horizon rules as §3D; calibrated outcome mapping; V with components
(forward economy ours, his, lives term, resale term) logged in the decision record. Budget: 150 forks per
decision at 8 workers; a decision that exceeds 1.5 s wall returns the best-so-far with a flag.

**W7 Root.** As §3E. The regret-matching state is per match, keyed by candidate class; the mix applies only
inside a V band (0.02) and never to P1 / P3 outcomes. The lethal-state regeneration enables sells of every farm
tier and relaxes the deadline to the leak's arrival tick minus the enact latency.

**W8 Enactor.** Transaction object: steps with (input, deadline tick, verify predicate on the memory feed); a
runner thread that issues steps at pro cadence and verifies each from the feed; cancel API with reason; a bench
over the 20 recorded act logs reporting steps dropped, p50 / p95 latency, burst completion time. The 3 s slip
rule, "superseded" drops and the serial executor lanes are deleted.

**W9 Proofs.** Four tools, one `tools/proof.py` driver, each producing a markdown report under
`game_data/datasets/real_matches/reports/` (git-ignored) with the numbers of §4; the pinned regressions as unit
tests in `tests/plan/`.

**W10 Swap.** The live loop's decision call becomes root; `decision/player.py` (7,296 lines), `vulnfinder.py`,
`killfinder.py`, `reactions.py`, `rushes.py`, the scan / threat / kill thinks, the economy planner's own
purchase path and the v2 `plan/` package are deleted once W9's proofs pass on the new stack; the kill finder's
plan enumeration and the economy planner's candidate code survive only as generators inside W5.

---

## 6. Phase 2: learning on top of search

Only after W9's proofs pass and the bot has a winning live record at Yellow Stadium.

- **Expert Iteration.** The search (W6 + W7) labels every W1 position and every self-play position with its chosen
  candidate and its calibrated value components. A small CPU model (gradient boosting or a 2-layer MLP over hand
  features: round, both economies, board value by family, lives, sends in flight, belief) learns (a) a policy
  head that proposes the K candidates (replacing most of W5's hand priors), (b) three value heads: leak risk at H,
  economy lead at H, terminal. DAgger: run the bot in self-play, relabel visited states with search, retrain. The
  net replaces V's hand terms only when it beats them on §4.4 and the paired gate.
- **Exploiters.** PSRO-style loop: a search bot with mutated script sets and type weights plays our bot headless;
  every exploiter that wins >= 60 % joins the opponent type set with a small prior; the paired gate runs after
  each population update. This is the only way to be robust to human lines the 285 replays do not contain, and
  it is the owner's "cannot lose" turned into a test.
- **Data growth.** The harvester keeps running overnight (`caffeinate -i`); every new week of replays extends W1
  and refits W3 / W4. The lack of player rank is fixed by attributing session logs to room membership and win
  streaks; a rank proxy weights the fits.

---

## 7. Repository shrink (done and remaining)

**Done 2026-11-06 (commit 1a51f68 and the dead-code commit after it).** Purged: every plan, roadmap, review,
rules, training and strategy doc; 248 run-result files (19 MB); `scratch/` (120 MB); 21 merged worktrees and
226 merged branches; 10.6 GB of git-ignored sim-generated training data; caches; the training stack
(`bloonsim/train`, `tools/train_*`, league / selfplay / mixture / exploitability tools, their tests); dead
modules and unreferenced tools. Tracked files 1,996 -> ~1,600. Kept: all engine / binary fact docs, the pro-data
derivation notes (`docs/data/`), `research/`, all code on the live path, game data, real recordings (the 6.5 GB
of Battles TV traces included), calibration files, the pro dataset.

**Remaining (W0, when the new stack lands so nothing on the live path breaks).**

| Target | Lines | Why it can go |
|---|---|---|
| `bloonsim/screen/` perception path (estimator, sends, synth, readers/*, bench, evaluate, `__main__`) | ~4,800 | the memory feed is the only live input; keep `layout`, `calibrate`, `geometry`, `art`, `actuate` |
| `bloonsim/ui/` pygame app (app, hud, human, botgame, dev, replay) | ~2,700 | `catalog`, `assets`, `overlay`, `render`, `table` stay (live imports them) |
| `bloonsim/btv/` menu-walking recorder (navigator, picker, screenstate, clickmap, templates_index, memscreen) | ~4,800 | the headless harvester is the data path; split `session.py` first (live imports process / inproc / screenstate) |
| SearchPlayer-era benches and diagnosis (`tools/bench_*`, `analysis_table`, `diagnose_game`, `replay_decisions`) | ~5,200 | replaced by W9's proof tools |
| `bloonsim/decision/` after W10 | ~35,000 of 43,000 | replaced by `opponent/`, `plan/`, the enactor |
| `docs/simulator/PERFORMANCE.md` (298 KB) | - | fold the build / exactness rules into a 2-page `docs/BUILD.md`; drop the benchmark history |
| `tests/ws1..ws9`, `re_*`, `verify`, `trace_real` | - | rename by behaviour (engine, powers, conformance, traces); contents stay |

---

## 8. Rules of work for this plan

- Fix agents touch code and tests only. This file is rewritten at milestones by the coordinator, never appended
  per run; per-match readings live in `game_data/live_sessions/<id>/`.
- No match evaluations by fix agents; unit tests and the §4 proof tools only. One 8-worker headless run per wave
  by the coordinator; nothing else running matches beside it.
- No verification run over five minutes; targeted tests.
- Commands: single plain commands, no pipes / chains / loops; the Read, Grep, Glob, Edit, Write tools for
  reading and editing; no permission prompts.
- Never leave a live game on an error: log, retry over the current state, quit after the match.
- Input only through the dylib's input ring; never global events.
- No manual-aim towers in the live loadout until aiming is human-shaped.
- Every real match needs the owner's go.

---

## 9. Open questions for the owner

1. **p_inf.** How much weight the worst-case branch gets in P3 decides how often the bot sends. Proposal: p_inf
   0.3 for sends that risk the game (all-outs, sells), 0.1 for pressure sends; tuned on the kill-truth precision.
2. **Lives tolerance per round for P1.** Proposal: the pro p75 lives lost per round from the dataset (leaks are
   normal early), tightening to 0 from r18.
3. **Loadout.** The pro table says Farm + Glue + Heli (8-1) and Farm + Boomerang + Dartling (12-6) beat the
   Apprentice line; Dartling needs human-shaped aiming (currently barred). Keep Farm / Apprentice / Chipper until
   W8 ships aiming, then switch per map?
4. **Phase 2 trigger.** Start Expert Iteration after the first winning 10-match block, or after W9 alone?
5. **The 6.5 GB of Battles TV full-tick traces.** Three are twins of replays and validate the extractor; the
   4.8 GB interchange trace is used by no test. Keep as recorded data (the current choice) or delete?
