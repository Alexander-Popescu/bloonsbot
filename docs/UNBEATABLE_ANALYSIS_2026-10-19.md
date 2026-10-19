# Making the bot unbeatable at BTD Battles 1: game analysis and search design (2026-10-19)

Scope: Steam BTD Battles 1 v6.24, Assault, Boosts Only, the five competitive maps. State of the code: main `e698001`.
Companion documents written the same day: `docs/TRAINING_PLAN_2026-10-19.md` (training) and
`docs/REVIEW_PLAN_2026-10-19.md` (critical-path review). This file is the game-theoretic analysis and the search
and strategy design that follows from it. Every game number cites its source; nothing here was measured anew.

## Executive summary

1. The game is a two-player zero-sum real-time game with almost perfect information: both boards are visible, lives
   and power activations are visible, and the only private state is unspent cash (plus the 5-slot queue for a few
   seconds and bank balances). Unspent cash is inferable from the absence of eco sends within one payout (6 s), so
   the match is decided by evaluation and reaction time, not by bluffing. Nash mixing has little value here.
2. "Unbeatable" cannot mean 100 % against everything: a MOAB-class leak is a loss (616 lives > 150), and a sufficiently
   banked rush beats any eco line (every line near meta breaks 8-9 checkpoints under the worst-case bound, DESIGN §8.2).
   The end state (user, 2026-10-19) is **live ranked play against real players**: the target is a live win rate whose
   95 % lower bound stays above 95 % against the top of the ladder, with no death to a rush the sim judged held. Until
   live games exist, the interim yardstick is **bounded exploitability**: no best-response searcher with 10x the bot's
   fork budget, and no human-feasible policy, wins more than 5 % (Wilson 95 % upper bound), while the bot out-ecoes
   every non-best-response opponent. Strength and live play are one goal: a verdict the live loop cannot act on in
   time is not strength.
3. Matches are decided in four windows: round 4 (pinks), rounds 12-13 (camo / the boosted regrow all-out), rounds
   18-23 (MOAB and BFB, where the current bot dies: 28 of 40 losses to `br` at rounds 19-23) and round 22-24 (ZOMG,
   the first send whose cost exceeds one round of income for most lines).
4. What the search lacks for optimal play is not speed but scope: kills reachable by saving (today `kill_save_horizon_s`
   = 0), kills and defences funded by selling farms, the opponent's eco line as a variable (today fixed to `meta`),
   the shadow price of each power use, and an opponent model that updates in the match.
5. The opponent model should be conditional, not constant: the lenient cash preset caps a bank at 4 payouts of income;
   a human who banks 6 payouts beats it. A bank detector (payouts since the last eco send seen) must raise the cap
   toward the worst case; exploitation is allowed on the eco margin, never on the survival constraint.
6. The highest-value verification on the real client is what it shows of the opponent: the protocol delivers the
   opponent's cash and income to our client every 2 s and every sent wave on purchase (engine_semantics §1.3). If
   those may be read, the hidden-cash problem disappears; that is a question for the user (end of this file).
7. The operational order: close the round-18-23 hole, then widen the kill search (saving, sells), then the
   opponent-line matrix and power pricing, then the in-match opponent model; the live loop's guarantees (§2.1:
   end-to-end reaction under 0.5 s p95 for fast sends, perception confidence gates before any kill is sent) are built
   in parallel and gate online play, not the search work. Recordings refine priors later; nothing waits for them.
8. Evidence for the claim: exploitability against white-box best-response searchers per map and side, falling over
   league generations on held-out maps, then live ranked matches with every death replayed in the sim; never
   scripted mirrors.

## 1. The target: what "unbeatable" can mean here

**The game.** Zero-sum (lives at 0 or the lives lead at the limit), real time at 60 ticks/s (engine_semantics §1.1),
deterministic given both players' inputs (per-tower RNG reseeded every round from a fixed sequence, §1 summary).
Information: both fields visible to both players (`FEATURE_QUEUE.md` §2), opponent lives via network event 9 and power
activations via events 32/33/51 (engine_semantics §1.3). Private: unspent cash and income (not drawn on the HUD;
unverified, `docs/strategy/10` Q1), the queued sends against us until they spawn, bank balances
(`research/towers/banana_farm.md`), tower targeting of the opponent. So the game is *almost* perfect information with a
reaction delay; the private part is small and mostly inferable (DESIGN "Belief": hi - true cash median 199-420 $ over
whole matches, 6-9 k$ only against a bank user by round 22).

**The four candidate criteria.**

| Criterion | Achievable? | Verdict |
|---|---|---|
| (a) beats every scripted line in the catalogue | Yes, already close (95 % vs `checkpoint_banker`, `results/ablation_vs_checkpoint_banker.md`) | Necessary smoke test, not a target: scripts do not adapt |
| (b) beats the best response found by search in the bot's own action space | Measurable now (`br` harness) and currently false (12-0-28, Elo -147 [-263, -32], `results/baseline_319989b_vs_br.md`) | The core of the target, with the exploiter's budget stated |
| (c) no human-feasible policy wins more than X % | The real goal; "human-feasible" = reaction delay median 4.9 s, p10 1.2 s (DESIGN §7), one input stream, no simulation | Target: X = 5 %, shown by (b) with a human reaction model, then by the live ranked record (the end state) |
| (d) a Nash mixture over openings | Of little value: boards are visible from the first placement, so an opening cannot be hidden; only cash timing is private | Use a small mixture over eco cadences only to defeat a prepared bank timing (§3.1) |

**Chosen target.** End state (user decision 2026-10-19, authoritative): the bot plays online ranked matches against
real players, and that is where "unbeatable" is measured: over its live ranked record against opponents at the top of
the ladder, the win rate's Wilson 95 % lower bound is above 95 %, no game is lost to a rush the simulator judged held
on the perceived board (such a loss is a calibration or perception bug and stops online play until replayed and
fixed), and every loss is explained by a replay. Interim yardstick, until live games exist and alongside them: bounded
exploitability under stated budgets: (1) against a white-box best-response searcher with 10x the bot's fork budget and
the human reaction model, the bot's loss rate per map and side has a Wilson 95 % upper bound <= 5 %; (2) against every
exploiter the league produces (ROADMAP D3), the same; (3) against every scripted line, the bot wins with an eco lead at
every probe round (13 / 22 / 30). A MOAB-class leak is a loss, so (1) and (2) are survival statements first and eco
statements second. Strength and live play are one goal: every verdict in this file carries a time budget the live loop
must meet (§2.1), and a verdict that cannot be executed inside its window counts as "not held".

**What information asymmetry does to it.** Hidden cash only matters when the opponent stops eco-ing: with the eco
stream visible on our track, `sends_seen_lower` caps their cash at about one payout of income (DESIGN §9.1); once they
stop, the upper bound grows by their income every 6 s and both players know it. So the opponent's bank is a
*public threat with a private size*, bounded above. Reaction time is the asymmetry that favours the bot: the sim's
reaction decides 0-7 ms into the decision and applies 12 ticks (0.2 s) later (DESIGN "Rush events"), against a human
median of 297 ticks (4.9 s). Powers: activations visible, cooldowns derived exactly (DESIGN §3), uses left known.

**What a top human does that the bot cannot yet.**
- Eco sends chosen for pressure as well as income (spaced blacks into a bomb loadout, spaced whites into ice: all 1:25
  eco, `research/strategy/rushes.md` §2.3); the bot picks eco by eco per dollar only (`EcoPolicy.min_eco_per_dollar`).
- Bank for a kill they see coming two rounds ahead and sell farms to fund it ("sell farms, rush rainbows or zebras",
  rushes.md §2.7); the kill finder searches only what is affordable now (`docs/strategy/05` revision).
- Bait a Tower Boost with a cheap rush, then boost the real one 30 s later (`docs/strategy/02` "Power baiting"; cooldown
  30 s raw, engine_semantics powers row); the bot has no plan over power uses across the match.
- Choose the eco line against the opponent's visible loadout; the planner's adversary is `meta` only (planner.py docstring).

**The reverse.** The bot forks the exact engine (a 30 s fork 22-37 ms at round 13, DESIGN "Kill finder"); it never
misses a spawned wave (first bloon seen within 6 ticks); it tracks the cash interval to the dollar on purchases; it
can fire a reaction before a human has read the screen; and it never forgets a cooldown.

## 2. Where matches are decided

Numbers: send prices, eco and unlock rounds from `research/bloon_sends.md` Table 1 (HUD round = file unlock + 2);
RBE from Table 2; crossing times from DESIGN §1 (Park sent route 1046 px: red 22 s, BFB 77-87 s, ZOMG 101-113 s);
income 250 per 6 s from $650 and 150 lives (`research/economy_and_rules.md` §2); about 7 payouts per round
(`bounds.json` `round_payouts_ref`); eco payback 150 s (bloon_sends.md Table 2); Tower Boost x1.8 for 12 s, Bloon Boost
+20 % on bloons spawning in a 12 s window, Red Hot Spikes 20 pierce, each 3 uses, 30 s cooldown, half charged at start
(engine_semantics summary); sell refund 80 % (economy_and_rules §5). "Check" names the exact fork question.

| Round | What unlocks / changes | Initiative | Exact check | Best response | Pre-computation needed |
|---|---|---|---|---|---|
| 2-3 | RedGroup / BlueSpaced $25 +1 eco | Neither; eco race starts (eco bought at t pays back at t + 150 s) | Hold natural rounds with one tower | Max eco/s within the queue: PinkGroup1 later gives 24 eco per queue-second, early sends 1-3 | None |
| 4 | PinkSpaced $42, speed x3.5; GroupBlue | Attacker vs a one-tower board; the planner's worst plan is 19-26 pinks (DESIGN §8.3) | Hold N x Pink, N = their cash / 42, with Tower Boost or Red Hot Spikes | Second cheap pierce tower or hold one Red Hot Spikes for this window (rushes.md §2.2) | Hold table for the opening boards per map |
| 6-8 | Black (explosive-immune) $60; regrow x1.8 at 8; WhiteSpaced (ice-immune) $90 | Attacker vs a narrow loadout; `9xWhite+r boost` broke park r8 (§8.3) | Hold regrow whites / blacks + boost | Non-explosive, non-ice pierce; burst DPS at one choke | The loadout-vs-immunity matrix (`research/strategy/counters.md`) seeds the lattice order |
| 10-11 | LeadSpaced $90 (piercing/fire-immune), PinkGroup1 (densest), ZebraSpaced $125 | Attacker if no lead popper; `14xLead+r boost` on park | Hold leads + grouped pinks together (two different answers) | One lead popper covering the exit by round 10 start (rushes.md §3) | Same |
| 12 | Camo x2.2; ZebraGroup at 13 | Attacker vs no camo detection: `5-7 x Zebra+c+r boost` ($871 each) broke every line at 12 (§8.3) | Hold camo regrow zebras with the reaction set | Camo detection by round 12 start (Chipper 0/1 $300, `research/towers/bloonchipper.md`) | The round-12 bank size: income x payouts since their last eco send |
| 13 | ZebraGroup $220 +6, RainbowGroup $550 +3 | The player who banked rounds 11-12 (~3.5 k$ = one round of a 500 income, rushes.md §2.7) | **Kill**: their lattice at their bank vs our board; **hold**: ours at theirs | If they bank: build to hold and keep eco-ing (they lose 2 rounds of eco, +140-200 eco forgone, §2.7); if they eco: we bank and kill | Two-round-ahead hold tables; the attacker's eco deficit after a failed rush priced |
| 15 | LeadGroup $200, CeramicSpaced $300 (0 eco) | Spending on ceramics is a rush signal (0 eco) | Hold ceramics + leads with Tower Boost on cooldown | Ceramic damage; the first sell-farm reaction becomes relevant | Sell-and-rebuild options enumerated per board |
| 18 | MOABSpaced $1500, -24 eco, 616 RBE at half shell HP before round 30 (economy_and_rules §2) | **Attacker**: any MOAB leak is a loss; the current bot's deaths start here (`ZebraSpaced+MOABSpaced +boost`, baseline vs br) | **Kill / hold** with the B1 horizon (a MOAB needs the whole track) and children (4 ceramics at x2.5 speed, `docs/strategy/07`) | MOAB DPS before the last third of the track by round 18 start (Chipper 3/x $4000); never pop a blimp near the exit; Red Hot Spikes kept for the children | The round-18 reserve R(t) and which farm sells fund the fix (80 % refund) |
| 20 | MOABGroup -56, BFBSpaced $2500 -100, 3164 RBE | Attacker with 2.5 k$ vs a board without BFB DPS; 77-87 s crossing gives the defender time to sell and buy | Kill vs their best time-feasible reaction (sells + buys over 80 s); hold the same | Buy BFB damage from farm sells when the BFB spawns, not before (the fork decides) | The sell-and-buy response as a searched plan, not the fixed cheapest-upgrade policy |
| 22-24 | BFBGroup -140, ZOMGSpaced $9000 -400, ZOMGGroup $10000 -450 (income floor 0, farms keep paying) | Whoever reaches 9 k$ first with a board that holds the mirror threat; farm players send MOAB-class without losing farm income (rushes.md §2.9) | Kill / hold over 100-113 s with the opponent's whole liquidation (sells) as reaction cash | Hold ZOMG at round 22 start or keep cash to buy it on the spawn; leak tolerance 0 from 22 (`bounds.json`) | Liquidation value of their board; our own "cash to ZOMG" time |
| 27-30 | Natural MOABs from 27; sent MOAB-class at full HP from round 30 | Attacker at round 30: the same send is twice as strong as at 29 | Re-judge every held verdict at round 30 | Scale DPS before 30, not just cover | Round-30 hold tables |

### 2.1 What the live loop must guarantee in each window

The sim's verdicts assume a reaction decided within one decision (6 ticks) and applied 12 ticks later (DESIGN "Rush
events": event 1-6 ticks after the first spawn, verdicts 13-18 ticks after it). Live, the chain is capture -> perceive
-> decide -> click -> verify. Measured so far only on synthetic frames: observation latency 108-144 ms mean, p90
135-192 ms (ROADMAP E6); click-to-screen 43 ms mean, p95 109 ms; click-to-verified 171 ms mean, p95 234 ms (E2);
bloon recall 0.956, precision 0.928, type 0.993, with weak spots (White on the white path 0.65 recall, bloons under
30 % visible 0.54, E0); the real client's HUD layout and tower identification on real frames are unmeasured (E1).
Crossing times below use Park's 1046 px sent route at the engine speeds (DESIGN §1: red 47.25 px/s; bloon speed
ratios from `research/strategy/rushes.md` §1.2).

| Window | Fastest decisive send and its crossing on Park | Guarantee the live loop needs | Perception confidence gate |
|---|---|---|---|
| Round 4 | PinkSpaced, x3.5: about 6 s from spawn to exit; 1.5 s spawn span | Reaction (Tower Boost / Red Hot Spikes) on screen <= 0.5 s p95 after the first pink is perceived; a buy that is the fix must be pre-placed (R(t)), never bought on the spawn | Pink count and type at >= 0.95 recall in the first 0.5 s; a miscount of 3 pinks is 15 lives, so the trigger uses the send's price class, not the exact count |
| Rounds 8-13 | ZebraGroup / RainbowGroup +regrow, x1.8-2.2: 10-12 s; Bloon Boost +20 % -> 8-10 s | Same 0.5 s p95; the sell-and-upgrade reaction (2 clicks + an upgrade) verified within 1.5 s; the Tower Boost window (12 s) must cover the densest 12 s, so the boost fires on the perceived first wave, not on the OCR'd lives drop | Regrow flag read from the bloon sprite is not required (the fork assumes regrow on any zebra plan of the lattice); camo detection status of our own towers is booked, not perceived |
| Round 18 | MOABSpaced x1.0: 22 s; its 4 ceramics x2.5: the children have 8.8 s of track each from where the MOAB pops | A fix bought on the spawn (sell farms + upgrade) verified within 3 s; Red Hot Spikes placed at the exit within 1 s of the first ceramic child | MOAB-class detection must be near-certain (drawn above other bloons, pursuit detector): a missed MOAB is a loss; the opponent's MOAB-DPS towers identified by majority vote before any kill is sent |
| Rounds 20-24 | BFBSpaced 77-87 s, ZOMGSpaced 101-113 s | Time is not the constraint; cash OCR is: our own cash must be exact to the dollar before a 9000 $ send (the action check allows one payout of slack, docs/io/README.md: tighten it to the predicted value) | Opponent tower tiers (chipper 3/x vs 4/x, $4000 vs $6000) decide kill vs held: an unidentified tier is assumed the stronger one (conservative for kills, pessimistic for holds) |

Rules that follow: (1) the reaction policy's live trigger reads the perceived wave at the price class, with the fork
modelling the same latency distribution (the `reaction_delay_ticks` hook, E6) instead of a constant; (2) a kill is sent
only when every opponent tower in the fork is identified with confidence above a threshold or assumed at its strongest
sprite-sharing tier (`readers/towers.py` returns the set of tiers that share a sprite); (3) a hold verdict that rests on
a reaction the loop cannot verify within the window's budget is "not held" and becomes a pre-placed fix; (4) the
end-to-end latency is logged every match and the budgets above are regression-tested against the log; a p95 above the
budget on a map disables online play on that map. These are the E-track items (E1, E3, E6, E7) stated as guarantees.

**Farm vs defence timing.** A 2/0 farm ($3000) returns 420 per round, payback 7.1 rounds (`banana_farm.md`); an eco
send returns its cost in 150 s, about 3.5 rounds at 7 payouts per round, but eco is throughput-capped (24 eco per
queue-second at best) and every eco dollar is also a bloon the opponent pops. Which earns more by round 17 is the open
economy question (ROADMAP gate, A12: the tuned plan says eco, every human source says farm first). The decisive
consequence for the search: a farm is a liquid reserve (sell = 80 %), so a farm player's reaction cash is their
visible board value x 0.8 plus cash; the belief has `liquidation_hi` for it and the kill finder's defender spends it
(sell-and-upgrade). Our own line must treat farms the same way (§3.6).

**Where the opponent can force a race the bot must have pre-computed.** Any send whose crossing time exceeds the
bot's think latency is handled live; the races that need pre-computation are the ones where the *fix* takes longer
than the rush: (1) round 4 pinks against a one-tower board (placement + 1.5 s spawn); (2) the round-13 all-out when
the bank was formed in rounds 11-12 (the defence must be on the field at the round-13 start: rushes.md §2.7 timing);
(3) the round-18 MOAB when no MOAB DPS exists (an upgrade of $4000 cannot be bought from reserve 0.2 s after the
spawn). These are the checkpoint reserves R(t) (DESIGN "Belief and checkpoints"); everything else is a live fork.

## 3. The two-sided search: what is missing for optimal play

Today: kill finder (can I kill now, against their reactions), vulnerability finder (can they break me now or at a
checkpoint, which reaction holds), planner (a line that holds the checkpoints against the lenient bound with max eco).
Budget facts: 6-9 forks per 0.1 s on 16 workers, a think 0.19-0.46 s (DESIGN "Fork executor"); rush forks 44-66 s
simulated each; the lattice is 960 plans cut to 256 (`rushes.py` docstring).

### 3.1 Minimax over the opponent's eco choices

Missing: the planner's adversary is `meta` with best-response rushes at checkpoints; the opponent's *line* (eco cadence,
farms, bank timing) is not a variable. Against a farm-first or a bank-at-11 line the stored line's eco advantage and
its holds are unmeasured. Compute: a line set per map (eco-greedy, meta, farm-first, bank-13, bank-18, ZOMG-saver; the
`checkpoint_banker` script is one), the payoff matrix our lines x their lines (win, eco advantage at the probes), both
sides, 3 seeds, and the maximin line or a small mixture over eco cadences (the one place mixing pays: a prepared bank
timing against a known cadence). Cost: lines with the thinks off run near scripted speed (32 matches/s pooled,
ROADMAP D6); an 8 x 8 matrix x 2 sides x 3 seeds = 384 games, minutes. With thinks on (the real player) 0.05 games/s:
run the matrix only for the final gate. This is the first iteration of the double-oracle loop (D3): the best-response
searcher adds a column, the planner adds a row. Needs no learned value.

### 3.2 Threat as leverage (eco advantage without sending)

A rational opponent must hold cash or defence against our *affordable* lattice; our unspent cash is their R(t).
Value of holding k payouts instead of eco-ing: their forced spend (the cheapest defence or reserve that holds our
lattice at cash_now + k x income, found by the vulnerability finder run on their board: the kill finder's lattice at a
future cash, `kill_save_horizon_s` > 0) minus our eco forgone (k x income x 0.04 eco per dollar x the payouts left in
the match). Compute: one kill-finder lattice per k in {1..5 payouts} on the pool every few seconds (5 x a kill think,
about 1-2 s on 16 workers; not per tick). Against humans this only pays if they respond; use the recorded prior
(`reaction`, `rushes` tables, DESIGN §7) to weight it, so the value is model-based but the holds are exact forks.

### 3.3 When to stop eco-ing and bank

Exact arithmetic, no learning: an eco dollar spent at time t returns t' / 150 s of itself by time t' later. For a target
cash C at time T (a kill window at a checkpoint, or a fix deadline) the last profitable eco purchase is at T - 150 s,
and the planner's `latest_safe_buy` / `max_cash_at` (`analysis/eco.py`) already compute the feasible bank. What is
missing is the *target*: a predicted kill at T. Compute: the kill finder on their projected board (their board plus
their estimated cash spent by the pessimistic sell-and-upgrade policy) at T = next checkpoint, every checkpoint period
(10 s); if a robust kill exists at C, the line's eco window gets `reserve = C` from T - 150 s (a line mutation the
planner can already express). The remaining uncertainty is whether they react before T; that is the opponent model
(§4), not a learned value.

### 3.4 Counter-rush timing against their reaction delay

Exists since `dec-react`: a kill found on the event's lowered cash is sent once we are judged to survive. Missing: the
timing lever. Their reaction budget is lowest in the first seconds after their purchase (cash refills by income every
6 s; a human's first defensive action comes 4.9 s median, 1.2 s p10 after the first spawn, DESIGN §7). Compute: the
kill fork with the opponent's reaction delay sampled from the recorded distribution at its 25 % quantile (robust),
instead of the fixed "Tower Boost at first spawn, sell-and-upgrade at once" rules of the kill finder's defender; and a
`delay:D` plan whose D places our first spawn inside their refill gap and after their Bloon Boost window (their boost
is on cooldown for 30 s, so a counter-rush within 30 s meets no boosted response: no, Bloon Boost is theirs on offence;
the relevant one is their Tower Boost, visible when used). Fork budget unchanged (same plan count); the delay options
already exist in the lattice.

### 3.5 Powers as a match-long resource

Missing: a value of holding. Compute the **shadow price** of each remaining use: for each future checkpoint r, the
vulnerability finder's reserve with and without the power (checkpoint_judge with the power count decremented); the
shadow price of a Tower Boost = the largest reserve increase over the checkpoints ahead; use it now only if the fix it
replaces costs more. Bloon Boost: the kill finder already searches boost modes; its shadow price = cheapest robust kill
without boost minus with boost (0 when no kill exists either way). Red Hot Spikes: the same on the children of blimps
(§2, round 18). Cost: 2 x 9 checkpoints x a few forks per line, offline per stored line, refreshed live at each
checkpoint think (already periodic). No learning needed; the keep-last rule (`ReactionConfig`, DESIGN "Reaction
catalogue") becomes a priced rule.

### 3.6 Sell-and-rebuild lines

Missing on both sides. Ours: the line format has no sell step; the base behaviour "sell 4 farms for a 4/0 at 18-20"
(`docs/strategy/02`) cannot be expressed, and a kill funded by selling farms (cash + 0.8 x farm value, the eco loss
priced as in §3.2) is never enumerated. Theirs: the kill finder's defender sells eco towers and buys the cheapest legal
upgrades; a human sells to buy the *right* upgrade, so "fragile" kills are over-reported as fragile only when the
policy picks well, and under-reported when the cheapest upgrade is the wrong one. Compute: add `sell` steps and
sell-funded send plans to the lattice (one extra cash level: cash + liquidation), and let the defender's reaction search
try the top 3 upgrades by the fix search instead of the cheapest (3x the reaction forks of a fragile kill, bounded by the
existing `vuln_fix_forks` style budget). Line search cost unchanged (mutation operators).

### 3.7 Cadence

The design-of-record cadence (both finders every 0.1 s) is out of reach for full thinks (11-24 dependent forks); the
lever named in DESIGN is an anytime search that reuses verdicts across ticks. The game analysis says that is enough:
the board changes on events (a purchase, a send, a power), not every tick, and the signature skip already covers the
unchanged case. A learned value (D1 surrogate) is only needed if the §3.1-3.6 additions push an event think above the
0.2 s modelled latency on round-22 boards (today 0.19-0.46 s on 16 workers).

## 4. Opponent model: humans are not best responders

**What the data says** (DESIGN §7, 28 rush events from two Arena matches, not Assault): rush size median 2.4 x the
sender's income; reaction delay median 4.9 s, p10 1.2 s, p90 15 s; 13 of 28 rushes held with no life lost, none
killed; the round-13 rush was 11 zebra groups ($2420) held at 46 lives. The lenient preset encodes this as
`rush_income_mult` 4.0 (a placeholder for the p75), `bank_frac` 0.6, slack 15 % (`bounds.json`).

**How priors should change play versus the pure worst case.**
- *Defence sizing*: hold the rush a human of this income actually sends (p75-p90 of `rush_size`), not the worst case;
  the gap funds eco. This is the user's decision and it is correct against the recorded population.
- *The failure mode*: the cap is constant. A human who banks 6-8 payouts (the "3.5 k$ at round 13" pattern, rushes.md
  §2.7) is outside it, and the bot has no signal-dependent rule. Fix: a **bank detector**, payouts since the last eco
  send seen on our track (the belief has the purchase windows); when it exceeds `rush_income_mult`, the cap rises
  linearly to the worst case over the next few payouts. Then "lenient" is the estimate for an opponent who is visibly
  eco-ing and the worst case for one who is visibly banking, which is what a top human does by eye.
- *Deviation from Nash to exploit*: allowed on the eco margin (eco harder than the maximin line says when the opponent
  type is a passive farmer; skip insurance that only a rusher type needs), never on the survival constraint (a death is
  the match; a MOAB-class leak is a death). Rule: an exploit may raise lives lost within the tolerance table, never
  touch the hold verdicts. Risk: a strong human who learns the bot's cap banks past it once; the bank detector bounds
  that to one round of eco.

**In-match updates** (all from the Observation; the belief already holds the raw events):
- *Sends seen* -> rush families and sizes they use (`p_rush` by round / income / cash), their eco cadence (payouts
  between eco sends), whether they stop eco-ing before checkpoints (a banker signature).
- *Builds seen* -> type (eco player / early farmer / banker / rusher, `docs/strategy/06` revision) and loadout
  immunities (the counter matrix seeds the lattice order); farm count -> their liquidation reserve.
- *Reaction speed observed* -> the time from our rush's first spawn to their first defensive action (the dataset's
  definition, `dataset_tables.py`); a posterior over their delay replaces the population prior in the kill finder's
  defender; a slow reactor makes "fragile" kills robust.
- *Powers* -> uses left exact, cooldown exact from the activation (DESIGN §3); a used Tower Boost opens a 30 s window.

The priors order the search and size the estimate; they never license a leak beyond the table (ROADMAP B6 note).

## 5. Information and perception

**What the client shows is unverified** (`docs/strategy/10` Q1, `FEATURE_QUEUE.md` §2, ROADMAP E1): the HUD layout of the
real client is unknown (`docs/io/README.md`); nothing has run against the real client. Engine facts that bound the
answer (engine_semantics §1.3): our client holds a mirror of the opponent's field; the opponent's cash and income arrive
every 2 s (`CGameNetTickMessage`) and lives on every change; each sent wave arrives as event 18 on purchase and is
queued on our side before it spawns; towers, upgrades, sells, targeting and power uses arrive as events. So the
information is in our client; only the UI decides what a screen reader can see.

**Value per item for the decisive windows.**

| Information | Round 4 / 13 | Round 18-24 | Today's substitute and its error |
|---|---|---|---|
| Opponent board (towers, tiers) | Essential: the kill check is a fork on it | Essential | Visible per FEATURE_QUEUE §2; perception type accuracy 0.99 on synthetic bloons, towers unmeasured on real frames (ROADMAP E0/E1) |
| Opponent cash | Decides the round-13 bank size | Decides whether a ZOMG is affordable | Interval: hi - true 199-420 $ median, 6-9 k$ vs a bank user by r22 (DESIGN "Belief"); the lenient estimate cuts it (3051 vs bound 4628, true 3953 at park r18) |
| Queued sends against us | 0.15-2 s of warning (grouped sends) | 5-12 s (MOABSpaced first delay 5 s, ZOMGSpaced 719 ticks, DESIGN §3) | Seen at the first spawn (6 ticks); worth most for blimps |
| Opponent lives | Needed for the kill verdict | Same | HUD, `EXACT` default, verify in-game (DESIGN §3) |
| Power uses and cooldowns | Tower Boost window at 13 | Tower Boost / Red Hot Spikes before a blimp kill | Activations visible, cooldown replayed exactly (DESIGN §3) |
| View latency | Reaction timing | Same | 0 in the sim; the belief has `latency_s`; real value from E1/E6 |

**What to verify first on the real client** (in this order): (1) which opponent values the HUD draws (cash, income,
queued sends, boost icons) and their text boxes (LIVE_CALIBRATION §4); (2) the observation latency distribution
(`live --latency-log`, E6) because the modelled 12-tick event latency assumes it; (3) whether a player can tell sent
bloons from natural ones on every frame (the send inference assumes per-tick observation, DESIGN "Belief"); (4) tower
identification accuracy on real frames (E1). Items (1) and (2) change the target; (3) and (4) change the belief width.

**What can be done with cash intervals only.** Everything in §2 except bank users: against a visible Monkey Bank the
balance is deterministic given its purchase round (675 per round x 1.1, cap 5000, `banana_farm.md`) until a withdrawal,
which is invisible; treat the bank as spendable cash from the first round it could hold a rush's price. The remaining
width is the 5-slot queue (at most 5 unseen purchases) and banana collection; both are bounded and short-lived.

## 6. Operational plan

Each step: the decision it improves, how it is computed on the exact engine, its fork budget, the evidence, and what
it depends on. Throughput references: decision player 0.05 games/s (`baseline_319989b_vs_br.md`), scripted and
thinks-off lines about 32 games/s pooled (ROADMAP D6). 100 decision-player games is about 35 min on 16 workers.

1. **Diagnose and close the round-18-23 hole.** Decision: the line's defence by round 18 start and the reaction to a
   boosted MOAB + spaced zebra push. Compute: replay the 28 `br` losses' positions at the last think before the killing
   rush through the vulnerability finder with the worst-case preset; classify each as (a) not enumerated (lattice miss),
   (b) enumerated but over the budget / unresolved, (c) held in the fork but not in play (policy mismatch), (d) judged
   within tolerance. Then the fix per class (lattice order, budget, policy, table). Budget: offline, 28 x 24 forks.
   Evidence: `search` vs `br`, 100 games, paired with the current default on the same seeds; target: deaths at rounds
   19-23 halved and pair Elo CI excluding zero; also explain why `vuln_finder=0` wins 27/40 against `br` (pair Elo
   +137 [+23, +251]) before anything else is tuned. Depends on: nothing (sim only).
2. **Kill search over saving and selling.** Decision: bank for a kill at the next checkpoint; sell farms to fund a
   kill or a fix. Compute: lattice at cash levels {now, now + k payouts (k = 1..5), now + liquidation}; a saving plan is
   checked against our own holds for every payout of the window (the `docs/strategy/05` revision). Budget: one extra
   lattice per cash level, run on the checkpoint period (10 s), not per tick; about 5 kill thinks on the pool.
   Evidence: kill round median vs `meta` and vs `checkpoint_banker` falls (today the first predicted kill against a full
   meta build is round 17+, DESIGN §5); 50 games each. Depends on: step 1 (so the saving window is safe).
3. **Opponent-line matrix and the maximin line per map** (§3.1). Decision: which eco line, and whether to mix two
   cadences. Compute: 8 x 8 lines x 2 sides x 3 seeds per map with thinks off (minutes), the maximin line re-judged by
   the full evaluation (`planner.evaluate_lines`, 25-35 CPU-s per line). Evidence: the chosen line's worst column is
   no worse than the stored line's against every opponent line; then `search:planner` vs `br` and vs `meta`, 100
   games each, Elo CI excluding the current -147 / 0. Depends on: step 1; re-run after A2-A10 (economy gate).
4. **Bank detector and conditional cash model** (§4). Decision: how much the opponent can rush with when they stop
   eco-ing. Compute: belief statistic (payouts since the last eco send seen) -> cap interpolated from lenient to worst
   case; no forks. Evidence: `search` vs a new `banker:k` script family (bank k payouts before 13 / 18 / 22) for
   k = 2..10, 20 games each at 0.05 games/s; target: no death for k <= 8 at a measured eco cost vs `meta` under 5 %.
   Depends on: nothing; fit from recordings later (FEATURE_QUEUE §4).
5. **Power shadow prices** (§3.5). Decision: fire or hold a Tower Boost / Red Hot Spikes; spend the Bloon Boost on this
   kill. Compute: checkpoint judge with and without each power, per stored line offline and at each checkpoint think
   live; 2 x 9 x 2-4 forks per line. Evidence: `search` vs `br` paired, 100 games; the trace shows no Tower Boost spent
   on an eco wave (today an insurance boost fired twice by round 4, DESIGN "Vulnerability finder"). Depends on: step 1.
6. **Counter-rush timing and the in-match opponent model** (§3.4, §4). Decision: when the counter-rush leaves. Compute:
   the kill finder's defender takes a reaction-delay distribution (population prior, then the observed posterior) and
   the plan's `delay:D` is searched over their refill gap; same plan count. Evidence: counter-rush kills per game vs
   `meta` and vs an exploiter that rushes then defends late. Depends on: nothing; the prior is hand-set from DESIGN §7
   (median 4.9 s, p10 1.2 s) and later the bot's own live matches replace it (the live loop logs every opponent
   reaction it sees).
7. **Sell-and-rebuild on both sides** (§3.6). Decision: our farm-to-defence transition; their best sell response in the
   kill fork. Compute: `sell` line steps and sell-funded plans; the defender's top-3 fix search in fragile re-checks
   (3x those forks). Evidence: `planner gate` on all five maps feasible under the lenient preset with eco advantage
   above the stored lines; fragile-vs-robust agreement on the D9 positions. Depends on: steps 2 and 3.
8. **Anytime finders** (§3.7). Decision: every tick sees a fresh verdict. Compute: verdict cache keyed by board
   signature with incremental invalidation on events; a think continues across ticks within a per-cycle budget
   (`CycleBudget` exists). Evidence: event-think p90 under the 12-tick modelled latency on round-22 boards on 16 workers
   (today 225-305 ms p90 on 8 workers); identical verdicts on 0 / 16 workers. Depends on: steps 1-7 fixing the scope.
9. **The live loop's guarantees** (§2.1), in parallel with steps 1-8 and gating online play: E1 calibration and the
   four checks of §5 (user: a handful of stills and clips, not match recordings); E6 real latency distribution fed to
   the forks; the perception confidence gates and the price-class trigger; the tightened cash check; E7 dry run on
   the real client with verdicts compared to the sim on the same positions; E4 offline inputs; E5 one private match.
   Evidence: per map, end-to-end p95 under the window budgets of §2.1 and dry-run verdict agreement >= 99 %. Depends on:
   the user's live sessions, not on match recordings.
10. **Online ranked play, instrumented.** Every match is recorded by the live loop itself (frames, perceived state,
    decisions, latency); every loss is replayed in the sim; a loss to a rush judged held halts online play on that map
    until fixed. The matches are also the real-match dataset (D5, `bounds fit --write`, the D9 position set): the data
    comes from playing, not before it. Depends on: step 9.
11. **The league** (D3): exploiters searched against the champion (lines, send timing, power use), exploitability per
    generation on held-out maps; the live opponents' lines (from step 10) join the exploiter pool. Depends on: B11
    and step 8.

**The "unbeatable" proof at the end.** The claim is justified when all of the following hold, per map and side:
(1) interim: against a white-box best-response searcher with 10x the bot's fork budget and the human reaction model,
>= 400 games, the bot's loss rate has a Wilson 95 % upper bound <= 5 % and no loss is a death before round 22; (2)
interim: league exploitability (the best exploiter's score) falls over >= 5 generations and ends under 10 % on
held-out maps; (3) live: the loop meets the §2.1 budgets (p95 end-to-end latency per window, perception gates) on
every map it plays online, logged per match; (4) live, the end state: over >= 100 ranked matches against opponents at
the top of the ladder, the win rate's Wilson 95 % lower bound is above 95 %, every loss is replayed in the sim and
explained, and none is a death to a rush the sim judged held on the perceived board (such a death is a calibration or
perception bug, `docs/strategy/08` §6, and halts online play until fixed); (5) the engine economy items A2-A10 are
verified so (1)-(2) are statements about the game, not the Python spec. Deterministic mirror tables are not evidence
(DESIGN §5 caveat). "Unbeatable" then means: on the live ladder nobody beats it more than one game in twenty, and no
policy anyone has found, with more compute than the bot and the bot's own code in hand, does better in the simulator.

## 7. Questions for the user (only those that change the target)

1. **May the live bot use the opponent's cash and income that the client receives every 2 s** (a memory read, as the
   lldb ground-truth tooling does), or must it play from the screen only? With it the game is perfect information up to
   latency and the whole bound machinery becomes a check; without it the target keeps the interval model and bank users
   stay the hard case.
2. **How much eco may the bot give up for safety against banks beyond the lenient cap?** The plan assumes a
   conditional model (lenient while they visibly eco, worst case once they visibly bank) and exploitation only on the
   eco margin. If online losses to over-cap banks are unacceptable even at an eco cost, the stored lines must be
   searched against the bank detector's worst case instead of the lenient preset.
3. **The exploiter's budget in the claim**: 10x the bot's forks and white-box access, as proposed, or equal compute?
   Equal compute is a weaker and cheaper claim; 10x is what "no human-feasible policy" needs, since humans do not search.
