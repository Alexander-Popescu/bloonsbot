# AlphaGo-family methods for Bloons: scoping (2026-10-19)

Scope: how self-play RL, macro actions, counter tables, equilibrium play, opponent modelling, imitation of pro
players and league self-play apply to this bot. Scoping only; no implementation and no runs. Written against main
`bf0ade2` and designed against the `Action` / `Query` / `Behaviour` layer with a persisted decision log that
`docs/ACTION_SPACE_SCOPING_2026-10-19.md` is to deliver (not yet on disk at the time of writing), not against
today's `SearchPlayer` internals. Companion documents: `docs/TRAINING_PLAN_2026-10-19.md` (evaluated here as one option
among several, §2a), `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` (game-theoretic target), `docs/ROADMAP.md` Phase D.
"Measured" numbers cite a file and section; everything else is marked *estimate*. Agents working from this doc follow
`docs/AGENT_RULES.md` (unit tests and planted positions; one evaluation per wave by the coordinator; data-generation
runs are coordinator-scheduled jobs, never started by an agent on its own).

## Executive summary

1. Bloons is a two-player zero-sum, simultaneous-move, real-time game that is deterministic given inputs and, under the
   2026-10-19 memory-visibility decision, perfect-information up to a 2 s lag. It decomposes into a **tactical layer**
   (does this rush kill, does this board hold: binary, 30-110 s horizon, answered exactly by a fork) and a **strategic
   layer** (eco vs build vs farm vs bank, which tower when, when to save for a kill: a 10-25 minute economy race with no
   exact oracle). The tactical layer is already exact and should stay untrained. **The strategic layer is where the bot
   is weak and where AlphaGo-family methods have real value**: the only strength number that is not a mirror says the
   bot loses 12-0-28 to its own best-response rusher and dies at rounds 19-23 (`docs/decision/DESIGN.md` §5), and the
   diagnosis attributes the losses to over-defence before round 15, unaffordable fixes and the counter-rush race
   (ROADMAP B9 status, `dec-powers` / `dec-spend`), not to search order.
2. Therefore this doc **disagrees with the priority of `TRAINING_PLAN`** (plan-ordering surrogate first; "no net emits
   an action"). The first learned component should be a **strategic value and macro-action policy** trained by
   self-play at scripted speed (thinks off, sparse forks), acting only on the eco margin, with every macro action still
   gated by the exact vulnerability verdict and every kill still a fork's. The verdicts stay exact; what the net
   replaces is the planner's lexicographic key and the `meta` prior, which are the unverified heuristics today.
3. End-to-end self-play RL that bypasses the forks is **not** recommended: it would exploit the unverified economy
   (A2-A10), the start-offset chaos of the engine (a 6-36 tick shift flips 14-33 % of verdicts, ROADMAP B11 `dec-reuse`)
   and our own scripted opponents, and nothing would guarantee the survival constraint that defines the target.
4. The league (D3) is PSRO with a **search oracle for exploiters and a distilled champion**: the full champion plays at
   0.04-0.07 games/s (DESIGN §5), too slow for any RL opponent, so exploiters train against a behaviour-cloned copy of
   the champion (from the decision log) at scripted speed and are confirmed against the real one in 20-50 games.
   Exploitability = the best member's win rate with its Wilson upper bound on held-out maps (the B5 harness already
   reports it); this is the practical analogue of approximate exploitability (Timbers et al. 2022).
5. Equilibrium play here is mostly pure: with visible cash and boards there is nothing to hide except a few seconds of
   timing. "Zero-mistake" = never take a macro action after which the opponent's affordable lattice breaks us (the
   existing hard constraint) and always take a robust kill (existing); mixing matters only for kill start ticks against
   a Tower Boost that is ready. Capitalising on mistakes = the kill curve and threat leverage (UNBEATABLE §3.2) run
   against the opponent model's predicted play, exploited on the eco margin only (restricted-Nash-response discipline).
6. Human data (3 replays today, 50-100 later) is a **test set, a league seed and an opponent prior**, never policy
   training data: behavioural cloning from 10-30 k decisions compounds errors quadratically in the horizon and AlphaStar
   needed 971 k replays for an 84th-percentile imitator. The one new use proposed: recorded human eco/build sequences
   imported as `Line`s join the exploiter pool as "human lines".
7. Programme: instrumentation (decision + fork log, position dataset, batch forker, registry) -> exploiter class and
   counter table (search, no learning) -> strategic value / macro policy by fast self-play -> league generations ->
   opponent-type model with safe exploitation -> human validation. The two cheap experiments of `TRAINING_PLAN`
   (ordering surrogate, exploiter search v0) are kept; the ordering surrogate drops to third place.

## 1. Bloons as a learning problem

| Element | What it is here | Source |
|---|---|---|
| Players, payoff | Two, zero-sum; lives at 0 or the lives lead at the round / time limit (harness adjudicates by lives) | `bloonsim/eval/harness.py` docstring; UNBEATABLE §1 |
| Time | 60 ticks/s; a match 10-25 min = 36-90 k ticks; decision cadence 6 ticks (0.1 s) = 6-15 k primitive decisions per match; macro decisions (option boundaries plus events) ~200-600 per match (*estimate*: ~25 rounds x (7 payouts + 2-5 builds + events)) | ROADMAP Phase B; `PlayerSpec.decision_period_ticks` |
| Transitions | Deterministic given both input streams; per-tower RNG reseeded every round from a fixed sequence; the real game's RNG is unobservable, so a fork is one sample (REVIEW_PLAN item 8: flip rate across seeds unmeasured) | UNBEATABLE §1; REVIEW_PLAN §2 item 8 |
| Information | Both boards visible; the opponent's cash, income and send queue delivered every 2 s and read from memory (harness default `visibility="memory"`); hidden: opponent targeting, bank balances (deterministic from the purchase round until a withdrawal), intent | ROADMAP B4b `dec-bank` status; `observation.py` |
| Simultaneity and latency | Both act every tick; the sim applies a result `latency_ticks` later; rush events are seen 1-6 ticks after the first spawn; a human reacts after a median 4.9 s (p10 1.2 s) | DESIGN "Rush events"; DESIGN §7 |
| Action space (primitive) | Place (type, spot), upgrade (tower, path), sell, targeting, ability, send (bloonset, camo, regrow), power, bank withdraw: combinatorial but **enumerable**; the rush lattice enumerates every affordable send plan (960 before truncation to 256) | `decision/rushes.py` docstring |
| Exact oracle | Any contingent 30-110 s plan can be evaluated exactly on the C++ engine: a 30 s fork 22-37 ms at round 13, 50-113 ms at round 22 on one core; clone 12 µs | ROADMAP B1 status; `PERFORMANCE.md` §10.9 |

**State for a net** (everything the `Observation` + belief give; nothing privileged, B4a): per tower on both boards
(type, p1 / p2, x / y normalised to the field, targeting, ability ready, sell value for ours) as a set; bloons on each
track binned by route fraction x class with RBE and camo / regrow / blimp flags; round, phase, round timer, income
timer; cash, income, lives of both sides (exact under memory visibility, aged <= 2 s); powers of both sides (uses left,
ready-in); both send queues; `own_field_sends` of the last 8 s; map and side embeddings; the opponent-type posterior
(§2e). A set network per board plus an MLP, 1-5 M parameters, numpy float32 inference under 1 ms (`TRAINING_PLAN` §5;
I agree with that encoding).

**Macro-action space** (the `Behaviour` layer's vocabulary; each is an option in the Sutton-Precup-Singh sense: an
initiation set, an internal policy, a termination condition, see §2b):

| Macro action | Parameters | Terminates | Exact check available |
|---|---|---|---|
| EcoSend | send class (eco per $ vs pressure), cadence (sends per payout), reserve kept | one payout | vuln finder on our board after the spend |
| BuildStep | tower type, upgrade path, spot (book slot / searched position), targeting | bought (or deadline) | vuln finder; counter table (§2c) |
| Sell | tower, purpose (fund fix / kill / rebuild) | at once | kill or vuln fork with the refund |
| Rush | a `RushPlan` from the lattice: family, cost fraction, spacing, boost mode, delay | dispatched | kill finder (robust / fragile / held) |
| SaveFor | target cash C at time T (kill curve K(C), fix need) | C reached or dropped | kill curve, FixNeed |
| Power | Tower Boost / Red Hot Spikes / Bloon Boost, now or hold | at once | shadow price (UNBEATABLE §3.5) |
| Bank | hold k payouts out of eco | k payouts | checkpoint reserve R(t) |

**Reward.** Terminal win / loss (+1 / -1, draw 0 at the limit). Shaped proxies are dangerous here in a specific way:
*lives lead* rewards exactly the over-defence that is the current loss mode (class c), *eco lead at probe rounds*
rewards the greed that dies to the round-18 MOAB, and *lives at +60 s* is already what the fork measures. The only
shaping worth keeping is a bootstrapped value target (n-step returns) and the harness's own adjudication at the round
limit, with the caveat that a round-30 cut-off teaches stalling for a lives lead unless matches run to a kill or a
long limit. Everything about survival is a constraint, not a reward term.

**What is special versus Go and StarCraft.**

| Property | Go / chess | StarCraft II | Bloons (this project) | Consequence |
|---|---|---|---|---|
| Oracle for a candidate action | none (needs value net or rollouts) | none | exact fork, 10-110 ms, binary verdict | learning orders and prices; it does not judge |
| Information | perfect | fog of war | perfect up to 2 s, intent hidden | no bluffing value; opponent model = intent model |
| Moves | alternating | simultaneous, real time | simultaneous, real time, 0.1 s cadence | reaction latency is the asymmetry; timing games are small |
| Action space | 361 / ~40 | ~10^26 per step | combinatorial but enumerable (lattice 960; builds tens) | no need for a net to *propose* candidates; it ranks them |
| Horizon of the decisive mechanism | whole game | minutes | 30-110 s tactics inside a 10-25 min economy | split: exact tactics, learned strategy |
| Game cost in training | ms | seconds (engine) | 30 ms scripted (32 matches/s on 16 workers at round 8) vs 15-25 s with thinks | self-play is cheap only if the thinks are off |
| Simulator fidelity | exact | exact | exact for combat, **economy unverified (A2-A10)**, RNG one sample | learned strategy must be re-trained after the economy gate |

## 2. Method-by-method assessment

Data rates used below (16 cores, machine otherwise idle): scripted / thinks-off matches 32.4 matches/s at round 8
(measured, `PERFORMANCE.md` §10.12), ~15/s to round 30 (`TRAINING_PLAN` "Data yield", *estimate*); batch forks 60-90
forks/s on 16 workers in the first run and 120-170 forks/s on 8 workers after C4b (DESIGN "Fork executor", both
measured) = 5-15 M forks per day; decision-player games 0.04-0.07 games/s = 3.5-6 k per day (DESIGN §5 throughput,
measured); planner 8-14 line evaluations per minute on 8 workers (DESIGN §8.3, measured).

### 2a. Self-play RL end to end vs policy-guided exact search vs priors-only

**What they are.** End-to-end: a policy net emits actions, trained by self-play RL (OpenAI Five: existing PPO scaled
to ~2 M frames every 2 s for 10 months, [arXiv 1912.06680](https://arxiv.org/abs/1912.06680); DeepNash: model-free
R-NaD to an approximate Nash in Stratego, [arXiv 2206.15378](https://arxiv.org/pdf/2206.15378)). Policy-guided exact
search: a net proposes and values, a search verifies (AlphaGo: SL policy from 30 M human positions then RL and MCTS,
[Nature 2016](https://research.google/pubs/mastering-the-game-of-go-with-deep-neural-networks-and-tree-search/);
AlphaZero: self-play with MCTS as the policy improvement operator, [Science 2018](https://discovery.ucl.ac.uk/id/eprint/10069050/);
MuZero adds a learned model, [arXiv 1911.08265](https://arxiv.org/abs/1911.08265); Gumbel MuZero makes the improvement
sound at few simulations, [ICLR 2022](https://iclr.cc/virtual/2022/poster/6418)). Priors-only: a net only reorders the
search (`TRAINING_PLAN`).

| | End-to-end self-play RL | Policy-guided exact search (recommended, "hybrid") | Priors-only (`TRAINING_PLAN`) |
|---|---|---|---|
| What the net does | emits every action | proposes and values **macro actions on the eco margin**; forks verify survival and kills | reorders plans / reactions / mutations; never acts |
| Training speed | scripted speed if no forks: 0.5-1 M games/day (*estimate*: 15 matches/s to round 30 with ~1-5 s CPU of numpy inference per game) | same self-play speed with sparse forks only at events (100-300 forks per game at 10-20 ms: 2-5 games/s, 150-400 k/day, *estimate*); exact verdicts at play time | fork logs: 5-15 M labelled forks/day (measured rates); decision games 3.5-6 k/day |
| Missing code | macro-action env wrapper, self-play trainer, league | the same plus the gate (macro proposal -> vuln verdict), value inference in the spend decision | fork-log format, batch forker, numpy inference hooks (listed in `TRAINING_PLAN` §7) |
| Main risks | exploits the unverified economy and the start-offset chaos; survival constraint unenforced; overfits to its own population; reward hacking at the round limit | same economy risk for the *strategic* part (re-train after A2-A10); net proposes a dominated line and the forks only keep it safe, not strong (needs the exploiter yardstick) | does not touch the loss mode (strategy); value head starves at 3.5-6 k games/day |
| Verdict | **do not do** as the player; acceptable as a cheap *exploiter oracle* inside the league (§2g) | **do first** among learned components (stage 3) | **do, later and smaller**: the ordering surrogate as a latency lever once the anytime loop is the consumer |

Where I agree with `TRAINING_PLAN`: the engine, `rushes.dispatch`, the three verdicts, the belief invariant and the
fork == live reaction semantics stay exact; fork logs are the richest free data; replays are never policy training
data; the rollout order shadow -> ordering -> truncation with a coverage floor; the league is a search problem first.
Where I disagree, with reasons: (1) "no network emits an action" is too strong. The eco-margin decisions (eco vs
build vs bank; which line step; when to save) are *already* taken by unverified heuristics: the planner's lexicographic
key, `ECO_PAYOUTS = 20`, the `meta` prior, a (1+8) local search against a fixed `meta` adversary (`planner.py`
docstring; DESIGN §8.3). A learned policy over the same macro actions, under the same survival gate, is more principled,
not less safe. (2) The ordering surrogate addresses latency, and the design's own numbers say latency is no longer the
binding constraint for the loss mode: event thinks run 44-169 ms p50 on 8 workers and the verdict cache answers 88 %
of decisions within one tick at 2 forks (DESIGN "Verdict cache"). (3) Decision-player games cannot feed a value head
(3.5-6 k/day); thinks-off self-play with a learned macro policy can (hundreds of thousands per day), and
`TRAINING_PLAN` dismisses those games as "a position generator, not a decision dataset" only because today's scripted
players take no decisions worth learning. (4) The league champion's oracle must cover the whole behaviour vector, not
only `search_lines`.

### 2b. Macro actions / options

**What it is.** Options ([Sutton, Precup, Singh 1999](https://people.cs.umass.edu/~barto/courses/cs687/Sutton-Precup-Singh-AIJ99.pdf))
turn an MDP over primitive actions into a semi-MDP over temporally extended behaviours; planning and learning work
unchanged over options; option-critic learns the internal policies too ([arXiv 1609.05140](https://arxiv.org/abs/1609.05140)).
RTS work uses scripts as action abstractions and a learned selector over them, with search for tactics
(Puppet Search + CNN, [Barriga, Stanescu, Buro](https://webdocs.cs.ualberta.ca/~santanad/papers/2018/moraesMLN18.pdf)).

**Mapping.** The table in §1 is the option set; the `Behaviour` layer should expose exactly (a) the initiation set
(affordable, unlocked, a free spot, power ready), (b) the internal policy (the existing actuation: `rushes.dispatch`
for a Rush, the scripted purchase path for a BuildStep, the eco policy for one payout), (c) termination (bought /
dispatched / payout / dropped by a verdict). The decision log records one row per option start and end with the
`Observation` hash, the verdict that gated it, and the outcome at termination; that row is the training example.
Parameterisation: discrete heads (which option, which family / tower / spot index among the enumerated candidates)
plus small continuous heads (cost fraction, reserve, delay). The policy never emits a primitive; it picks among
candidates the layer enumerated, so every played action is still one the actuation can execute.

**How a learned policy stays verifiable.** Every option carries a *verification query* (last column of the §1
table), and the gate is the existing spend decision: a Rush is sent only on a robust kill verdict; a BuildStep,
EcoSend, Sell or Bank is executed only if the vulnerability report on the board *after* the option stays within the
leak table; SaveFor only while the report is safe. A proposal the gate refuses is logged as refused with the verdict,
and the policy sees the refusal cost in training (a masked action, not a penalty). The net's freedom is the ranking
among options that all pass; this is the eco margin.

**Data / compute.** Options are what make self-play cheap: 200-600 macro decisions per match instead of 6-15 k, so a
numpy policy costs 0.1-0.5 s CPU per game (*estimate*). **Missing code:** the option interface over the action layer
(initiation / termination / query binding), the decision-log schema, an env wrapper that steps the pool between option
boundaries. **Risks:** an option set that cannot express a human line (today's `Line` has no sell step and no
sell-funded kill: UNBEATABLE §3.6) caps the policy; include Sell and SaveFor from the start. **Verdict: do first**
(it is the substrate of every other method here); it is largely the action-layer work.

### 2c. Counters

**What it is.** A table (defender loadout x send class x round -> best response: tower / upgrade / power, cost, by
when) found by exhaustive forks offline, replacing today's per-think fix search order and the hand-written matrix
in `research/strategy/counters.md`.

**Mapping.** Rows = board families (loadout, tiers present, farm count, cash level); columns = the lattice's plan
families per round (pink, black/white/zebra, lead, camo-regrow zebra, ceramic, MOAB / BFB / ZOMG, with and without
boost); cell = the cheapest fix set that holds under the reaction policy, found by the batch forker running
`fix_with_reactions` over the candidate fixes (upgrades, placements at coverage spots, powers, sells), plus the
margin (lives lost, leak tick). Consumers: `reaction_sets` and `fix_candidates` ordering (first fix tried is the
table's), the planner / macro policy's BuildStep candidates per round ("MOAB DPS by round 18 start" becomes a row
with a price), the checkpoint reserve R(t) (the fix's cost is the reserve), and the kill finder's defender model
(the opponent's likely fix, the top-3 of the table instead of the cheapest upgrade: UNBEATABLE §3.6).

**Data / compute.** Per map: ~200 board families x 9 rounds x 16 plan families x 5-10 fix candidates = 150-300 k
forks = half a day to a day at the measured batch rates (*estimate*); stratified sampling of board families from
decision-game and self-play positions. **Missing code:** the batch forker and position dataset (shared with §2a), a
table format and a lookup keyed by board-family signature, the three consumer hooks. **Relation to `counters.md`:**
the human table is qualitative (immunities, "needs camo by 12") and covers towers the engine does not run natively
(C8: Cobra, Heli x/4, Engineer 4/x); the searched table is quantitative and only covers native towers. Keep both: the
human table as the fallback row and as a test (every human-table counter must appear in the searched table with a
price; a missing one is an engine or lattice gap). **Risks:** the table is exact for the sampled boards only; a lookup
on an unseen family must fall back to the live fix search, never to the nearest row. **Verdict: do** (stage 2; search,
no learning; cheap and it directly attacks the "fix unaffordable" loss class).

### 2d. Nash equilibrium / zero-mistake bot that capitalises on mistakes

**What equilibrium means here.** In a finite two-player zero-sum game a Nash strategy guarantees the game value; the
question is where this game needs mixing at all. With boards and cash visible, the only private state is intent and
a few seconds of timing, so the minimax over macro-action lines with the fork as the leaf evaluator is almost a
perfect-information game of alternating *threats*: at every moment each side's affordable lattice is a public threat,
and a strategy is "zero-mistake" when (i) no macro action it takes is followed by a state in which the opponent's
affordable lattice breaks it (the vuln finder's hard constraint), and (ii) it takes a robust kill whenever one exists
(the kill finder). Both are implemented at the tactical horizon; what is missing is the **strategic minimax**: the
opponent's eco line as a variable (today fixed to `meta`), sells, saving for kills, power pricing (UNBEATABLE §3.1-3.6).
Mixing matters in three places only, and they are small: the start tick of a kill relative to the opponent's Tower
Boost readiness (a window of a few seconds), the bank timing against an opponent who pre-places (visible, so they can
read it, so mix), and the eco cadence against a prepared counter-rush trigger. I agree with UNBEATABLE §1(d): a Nash
mixture over openings has no value because boards are visible from the first placement.

**Exploitability as the metric.** True exploitability is intractable; the practical metric is an approximate best
response found by search or RL ([Timbers et al. 2022](https://arxiv.org/abs/2004.09677)), which is exactly what the
harness does with `br` (an eco line plus the exact kill finder aimed at the bot) and will do with the exploiter pool:
report the best member's win rate with its Wilson 95 % upper bound per map and side; the target of UNBEATABLE is
<= 5 % against a searcher with 10x the bot's fork budget and the human reaction model.

**Safe exploitation.** Restricted Nash response pins the opponent to a model with probability p and plays the
equilibrium otherwise, trading exploitation against exploitability; data-biased response does it per information set
([Johanson & Bowling 2009](https://webdocs.cs.ualberta.ca/~bowling/papers/09aistats.pdf); RNR is an ε-safe best
response, [safe equilibrium](https://arxiv.org/pdf/2201.04266)). Pluribus chose no adaptation at all because
exploitation "opens oneself up to exploitation" and existing methods need too many samples
([Science 2019](https://par.nsf.gov/servlets/purl/10119653)). The Bloons form of RNR is structural rather than
probabilistic, and it is the right one: **the survival constraint is always evaluated against the worst case the
opponent can afford (p = 0 there); the opponent model acts only in the objective** (how much eco to risk inside the
leak table, which checkpoint to insure first, when to save for a kill the model predicts the opponent will not
pre-empt). The bank detector that ramps the lenient cash estimate to the worst case when the opponent visibly banks
(DESIGN §9.1) is the confidence schedule of this RNR: the model's weight falls when its prediction fails.

**Capitalising on mistakes.** A mistake is a state where a robust kill exists now (taken already), one payout away
(kill curve, `kill_save_payouts` 2), or k payouts away if the opponent keeps eco-ing as the model predicts (threat
leverage, UNBEATABLE §3.2; the value of holding is model-based, the hold is exact). The strategic value net (§2a) is
what prices "keep eco-ing vs save now"; the kill finder confirms before anything is sent.

**PSRO / double oracle on the existing league.** PSRO generalises double oracle to full policies with a pluggable
meta-solver ([Lanctot et al. 2017](https://arxiv.org/pdf/1711.00832); [survey 2024](https://arxiv.org/html/2403.02227v2)).
Mapping: population = champion versions + `br` variants + searched exploiters + scripted pool + human lines; the
empirical payoff matrix comes from the harness (complete map x side blocks); meta-solver = Nash or a regularised
mixture over the opponent population (the harness already draws one member per game); oracles = the exploiter search
(§2g) for the opponent side and the champion update (re-plan lines, re-tune `bounds.json`, retrain the value /
policy against the mixture) for ours. `br` is the degenerate exploiter (no bank, no trigger) and stays in the
population forever as the external yardstick. **Verdict: do** (it is the frame of stages 1 and 4); the Nash mixing
itself is a small item (kill start-tick randomisation inside the verified window).

### 2e. Opponent behaviour modelling

**What it is.** Type-based reasoning keeps a small set of behavioural types, a prior over them and a Bayesian update
from observed actions, then plans against the posterior ([Albrecht & Stone 2018](https://arxiv.org/pdf/1709.08071)
§4.2); RTS build-order prediction from replays is the classic instance ([Synnaeve & Bessière 2011](https://arxiv.org/pdf/1111.3735)).

**Online, in the match.** Types: eco player, early farmer, banker, rusher (and the exploiter families the league
finds). We already own executable models of every type: the scripted strategies, the stored lines, the exploiters,
so the likelihood of an observation under a type is computable by replaying the type's policy on the observed
history (what would an early farmer have bought by round 6 with this cash?) rather than hand-set. Inputs: builds
seen (farm count, tiers), sends seen (eco classes, cadence, payouts since the last eco send), power uses, observed
reaction delay. Outputs consumed: the `bounds.json` behaviour prior (`bank_frac`, `rush_income_mult`,
`horizon_rounds`) chosen per type instead of one preset; the vulnerability lattice order (a rusher type forks the
boosted all-out first); the kill finder's defender reaction delay (the observed posterior replaces the p10 prior);
the strategic value's input (the type posterior is a state feature). With memory visibility the model predicts
**intent, not cash**: whether the bank will be spent at 13 or kept, whether a seen sell funds a rush.

**Offline, from replays.** Agree with `TRAINING_PLAN` §3's sample table: `rush_income_mult` and `bank_frac` need
5-8 Assault matches, `p_rush` at round x income resolution ~25, reaction delays 20-30 with the per-player baseline
gap (today's median 297 ticks is indistinguishable from the 335-tick build cadence, DESIGN §7). With 3 replays
(Arena, not Assault): nothing is fitted; types come from our own strategies. With 50-100: fit the type priors and the
per-type `bounds` presets, validate leave-one-match-out.

**Data / compute.** Online inference is a likelihood over a handful of types: no forks, microseconds. **Missing
code:** the type set and likelihood (replay-the-type), the posterior in the belief, per-type presets in
`bounds.json`, the hooks above. **Risks:** a strong human switches type on purpose (the exploitation is bounded to
the eco margin by §2d, and the bank detector is the fallback); overfitting the types to our own scripts (the human
replays are the held-out check). **Verdict: do later** (stage 5), after the league produces types worth telling apart.

### 2f. Training on pro players

**What it is.** Behavioural cloning or inverse RL from human games. AlphaStar's supervised agent used 971 k replays
above 3500 MMR and reached the 84th percentile; it then needed the league ([DeepMind 2019](https://deepmind.google/blog/alphastar-grandmaster-level-in-starcraft-ii-using-multi-agent-reinforcement-learning/);
[AlphaStar Unplugged](https://arxiv.org/pdf/2308.03526)). BC suboptimality scales as ε H² for horizon H and the
worst case is |S| H² / N in the number of demonstrations N, even with expert queries
([Ross & Bagnell 2010; Rajaraman et al. 2020](https://arxiv.org/pdf/2009.05990)).

**What 50-100 games can and cannot give.** 10-30 k decisions over a horizon of hundreds of macro steps is far below
the regime where a cloned policy generalises; it would learn those players' habits on those maps. Feasible and
valuable: opening books (first 5 placements, 20-30 per map), rush timing and size distributions, reaction delay
quantiles, placement reference positions per map and side (D10), and **human lines**: a recorded player's eco cadence
and build order converted into a `Line` (the format already expresses eco windows, reserves, build steps with
triggers; `lines.py`) and added to the exploiter pool, so the champion is measured against what humans actually do.

**Recommended uses, in order:** (1) the D9 test set: positions before recorded rushes, the finders' verdicts against
what happened (agree with `TRAINING_PLAN` stage 1); (2) human lines as league members; (3) priors for §2e and
`bounds.json`; (4) the AlphaStar "z-statistic" idea in miniature: condition the strategic policy on an opening key
drawn from the human book during self-play so it does not collapse to one opening per map; never a loss term towards
human actions. **How to avoid learning the replayed humans:** the acting policy is trained on sim self-play only;
humans enter as opponents, test positions and conditioning variables; every human-derived number is validated
leave-one-match-out and reported per ruleset (Arena data never pooled with Assault). **Verdict: do (as test set and
league seed) / do not do (as policy training data).**

### 2g. Self-play to discover optimal behaviours: the league

**What it is.** AlphaStar's league: main agents trained against everyone, main exploiters against the main agents
only, league exploiters against all past players, both exploiters reset to the supervised start when they add a
snapshot; the point is to expose weaknesses, not to win ([DeepMind 2019](https://deepmind.google/blog/alphastar-grandmaster-level-in-starcraft-ii-using-multi-agent-reinforcement-learning/)).
Fictitious-play and CFR families (NFSP [arXiv 1603.01121](https://arxiv.org/abs/1603.01121), Deep CFR
[arXiv 1811.00164](https://arxiv.org/pdf/1811.00164)) target imperfect-information games and are **not** the fit here:
their machinery exists to average over hidden information that Bloons mostly lacks; PSRO with a search oracle is.

**Design for a search-based champion.** A *champion* is a behaviour parameter vector θ = (commit, `Behaviour`
preset, `plans/<map>.json` per map, `bounds.json` presets, counter table version, policy / value weights, model
hashes), registered with an id. A *generation* is one accepted θ update: accepted when it beats the previous champion
in the paired harness with an interval excluding zero **and** the best exploiter's upper bound against it does not
rise on the held-out maps (AlphaGo Zero's 55 % gate, made a statistical test). *Exploiters* come from three oracles
of increasing cost: (i) `br` variants (bank-until-round r, trigger conditions, 2-10x fork budget); (ii) searched
exploiters: line mutation (`planner.mutate`) x bank schedule x rush trigger x reaction config with the kill finder as
the inner oracle (`TRAINING_PLAN` §4, agreed); (iii) RL exploiters: a macro policy trained by self-play against a
**distilled champion** (a policy net behaviour-cloned from the champion's own decision log: 100-500 k logged macro
decisions from 500-2 000 champion games, cheap because the champion's decisions are deterministic functions of the
state), confirmed against the real champion in 20-50 games before joining the pool. Held-out maps (offside,
shipwreck, hydro_dam) and held-out exploiter families measure generalisation; a past-mixture of champions prevents
cycling. **Exploitability report (B5):** per generation, per map and side, the best member's win rate with the Wilson
upper bound, first-kill rounds and killing families, the kill-regret and hole-regret statistics of REVIEW_PLAN §1.

**Compute per generation** (16 cores): exploiter search 20 candidates x 10 games at 0.02-0.06 games/s = 1-3 h;
RL exploiter vs the distilled champion 1-3 h at scripted speed (*estimate*); confirmation 5 x 30 games = 1-2 h;
champion update (re-plan ~230 line evaluations 3-5 h, or value / policy retrain minutes to an hour on CPU);
exploitability 6-8 members x 50 games on 5 maps = 2-4 h. About half to one machine-day; one generation a day is the
realistic cadence (`TRAINING_PLAN` says two; I expect one once the RL exploiter and the confirmation runs are in).
**Risks:** the champion overfits the pool (held-out families and `br` with 10x budget stay outside the training
mixture); the distilled champion diverges from the real one (confirm every exploit on the real champion; measure
the distillation's agreement rate per generation); generations that "improve" by exploiting the economy's errors
(economy gate: every θ is re-evaluated after A2-A10). **Verdict: do** (stages 1 and 4).

## 3. Recommended programme

Each stage: inputs from the action layer, the validating experiment (agents: unit tests and planted positions;
coordinator: the wave's one evaluation and any data-generation run), success metric, stop rule.

| Stage | Content | Needs from the action layer | Validating experiment | Success metric | Stop rule |
|---|---|---|---|---|---|
| 0 Instrumentation | decision log (one row per option start / end with the gating verdict), fork-log format, position dataset with replay-to-tick, pool-level batch forker, champion registry | the `Behaviour` option interface and log schema | unit tests: a logged game replays to the same decisions; 1 k batch forks equal the live finder's verdicts on planted boards | 100 % agreement batch forker vs live finder; log overhead < 2 % of match wall | none: prerequisite of everything |
| 1 Exploiter class v0 (TRAINING_PLAN 0b, endorsed) | banking `br` (bank until r in {13,15,18,20,22}), trigger `br`, 10x-budget `br`, searched lines + triggers vs the stored lines on park / the_rift; `exploiters.json` entries with champion id | `Query` for the kill finder usable by an opponent player | coordinator: one run, best-exploiter table, 50 games per member on 2 search + 3 held-out maps | the baseline exploitability of champion 0 with intervals; the killing families per window | stop searching when two generations add no member whose lower bound beats the current best |
| 2 Counter table + ordering surrogate (TRAINING_PLAN 0, endorsed, demoted) | batch forks: fix tables per board family x plan family x round; plan / reaction ordering model on fork logs (trees or MLP, numpy inference) | `Query` bindings for fix candidates and plan lists | agents: planted boards (verdict unchanged, forks per think before / after); coordinator: one shadow-mode match set | table covers >= 95 % of positions sampled from stage-1 games; decisive fork median rank <= 2 (cheap prior: measure, expected 4-8) | if the table changes no verdict and the surrogate saves < 30 % forks, stop at the table |
| 3 Strategic value + macro policy (the departure) | semi-MDP env over options with thinks off and sparse event forks; self-play with jitter and seed variation against the stage-1 pool mixture; value (P(win), lives at +60 s) and policy heads over enumerated options; the gate (vuln verdict after the option) in the spend decision; shadow -> acting on the eco margin | the option interface, candidate enumeration per option, the gate hook, the log | agents: determinism test (0 / 16 workers, two processes), gate refusal test, planted economy positions (value ranks eco-now vs save-for-kill as the fork curve does); coordinator: paired B5 vs `br`, `meta`, exploiters, 100-200 games per arm, SPRT | paired Elo vs the planner line with interval excluding zero on held-out maps; deaths at rounds 19-23 halved; no death to a rush the finder judged held | if after two training cycles the value's held-out ranking of options does not beat the planner key, keep the planner and record why |
| 4 League generations (D3) | PSRO loop: exploiter oracles (i)-(iii), distilled champion, meta-solver mixture, acceptance gate, exploitability report on held-out maps | the registry and log from stage 0 | coordinator: one generation per wave | best-exploiter upper bound falls over 5 generations on held-out maps; champion Elo vs the generation-0 pool rises with interval excluding zero | plateau for two generations while a held-out family still wins: move to stage 5 / widen the option set |
| 5 Opponent-type model + safe exploitation | types from the pool and the league, replay-the-type likelihood, posterior in the belief, per-type `bounds` presets, kill start-tick mixing, threat leverage | opponent-history access in `Query` | agents: planted histories (posterior converges to the planted type in <= 2 rounds); coordinator: `search` vs `banker:k` family and vs the pool, paired | no death for k <= 8 payouts at an eco cost vs `meta` under 5 %; eco advantage vs passive types up with survival unchanged | if the type posterior changes no decision in 100 games, retire the online model and keep the presets |
| 6 Human validation | D9 builder, human lines as league members, placement reference (D10), priors refit when 10-15 Assault matches exist | none beyond stage 0 | agents: D9 positions replayed, agreement report; coordinator: pool with human lines | finders agree with recorded outcomes on >= 90 % of reproducible positions; human lines do not beat the champion more than `br` does | continuous |

ROADMAP Phase D disposition: **D1** retire as a separate item (its content is stage 2's ordering surrogate, a
latency lever, not a hold table); **D3** survives, changed to PSRO with a search oracle and a distilled champion
(stage 4); **D4** changes from "orders and prunes, never overrides" to "proposes and values macro actions on the eco
margin; the fork gates survival and every kill" (stage 3); **D5** survives unchanged; **D9** survives (stage 6);
**D10** survives and its searched spots become BuildStep candidates (stage 3's option enumeration); add **D11**
strategic value / macro policy by fast self-play and **D12** decision log + champion distillation.

## 4. Infrastructure gaps

Sizes are Python lines including tests and agent-days (*estimates*). Branch names `train-*`; one Opus agent per
branch in its own worktree; Fable designs and reviews.

| Component | Exists? | Needed by stage | Size (lines / agent-days) | Branch |
|---|---|---|---|---|
| Decision log (option rows with gating verdict, outcome at termination, JSONL per game via `MatchOutcome.reports`) | no (in-memory `spend_trace`, `kill_trace` capped at 4 000) | 0 | 300-400 / 2 | `train-log` |
| Fork-log format `ForkRecord` (position id, role, plan key, reaction set, verdict, lives, leak tick, pruned / escalated flags, model version) | no | 0, 2 | 300-400 / 2 | `train-log` |
| Position dataset (map, side, `MatchJob` action stream, tick; replay-to-tick on the pool; sampler by round bucket) | **done 2026-10-21** (branch `act-batch`: `bloonsim/decision/positions.py`, `tools/batch_forks.py record / sample`; DESIGN "Batch forker and positions") | 0 | 250-350 / 2 | `act-batch` (was `train-positions`) |
| Pool-level batch forker `run_forks(positions, lattice spec, reaction sets)` with the exhaustive option | **done 2026-10-21** (branch `act-batch`: `bloonsim/match/forks.py` `run_forks` with `KillSpec` / `VulnSpec`, `forkpool.ForkBatch`, `tools/batch_forks.py label --exhaustive`; records == the in-match finders' on planted positions; first label set `meta256`: 1 000 positions x 33 forks on 16 workers, 72 forks/s in the run whose scheduler was then fixed, 333 forks/s at r13 on 8 workers in the smoke after it, **534 forks/s on 16 workers in the coordinator's 1 000-position rerun on the merged main**; DESIGN "Batch forker and positions") | 0, 2 | 300-400 / 2-3 | `act-batch` (was `train-positions`) |
| Champion registry `champions.json` (id -> commit, presets, hashes of plans / bounds / tables / weights) | **done 2026-10-21** (branch `act-eval`: `bloonsim/decision/champions.py` + `decision/champions.json`; id -> commit, behaviour name / version / hash, weights per hook, compute preset, bounds preset hashes, plan hashes, counter table (null until one exists); champion 0 = the default behaviour of main `e3d526a`; `register` / `lookup` / `current` / `champion_of`; `Decider.hashes["champion_id"]` stamps it into every record and harness summary; DESIGN "Harness, registry and analysis table") | 0, 4 | 150-200 / 1 | `act-eval` (was `train-registry`) |
| Banking / trigger / 10x `br`; decision opponents in `planner.play_trajectory`; exploiter search runner | partly (`br`, `exploiters.json`, `mutate`) | 1 | 500-700 / 3-4 | `train-exploiters` |
| Counter table builder, format, lookup, three consumer hooks | no | 2 | 400-500 / 3 | `train-counter` |
| Ordering surrogate: trainer (trees / MLP), numpy inference, `plan_prior` hook with coverage floor, determinism test | no | 2 | 500-700 / 3 | `train-prior` |
| Option interface over the action layer (initiation, termination, query binding), semi-MDP env wrapper stepping the pool between option boundaries, thinks-off player with sparse event forks | no (depends on the action-layer branch) | 3 | 600-900 / 4-5 | `train-macro` |
| Self-play trainer (value + policy heads, n-step targets, jitter and seed variation, opponent mixture sampling), numpy-only or torch (user decision pending, `TRAINING_PLAN` question 1) | no | 3 | 600-1 000 / 4-6 | `train-value` |
| Gate in the spend decision (option proposal -> vuln verdict after the option; refusal logged), shadow mode | partly (FixNeed / line-step path) | 3 | 200-300 / 2 | `train-value` |
| Champion distillation (BC of the champion's log into a fast policy; agreement metric) | no | 4 | 250-350 / 2 | `train-distil` |
| League runner (generation loop, PSRO meta-solver, acceptance gate, exploitability report on held-out maps) | no | 4 | 500-700 / 4 | `train-league` |
| Opponent-type model (types, replay-the-type likelihood, posterior in the belief, per-type presets, start-tick mixing) | no (bank detector exists) | 5 | 400-500 / 3 | `train-opp` |
| D9 builder (positions before recorded rushes, re-sync after the first divergence, agreement report); human-line importer (`Line` from a match record) | no (dataset pipeline exists) | 6 | 400-500 / 3 | `train-human` |
| Belief / observation noise hook for robustness training and B5 | no (DESIGN §5: not randomised) | 3, 4 | 100-150 / 1 | `train-noise` |

Total about 6-8 k lines and 40-50 agent-days; stages 0-2 (about 2.5 k lines) are the same gaps `TRAINING_PLAN` §7
lists, so nothing there is wasted if stage 3 is later dropped.

## 5. Goals

Goal: Every decision of the bot is a logged option with its gating verdict, and any fork can be reproduced offline from a position dataset by a pool-level batch forker.
Done when: a logged game replays to identical decisions on 0 and 16 workers; 1 000 batch forks on planted positions equal the live finders' verdicts; the log adds < 2 % to match wall time; `champions.json` identifies the player that produced every log.
Owner: Opus implements / Fable designs-reviews
Depends on: the action-layer `Behaviour` interface and log schema (`docs/ACTION_SPACE_SCOPING_2026-10-19.md`).

Goal: An exploiter class (banking, trigger and 10x-budget `br`, searched lines + triggers) gives champion 0 a measured exploitability on the two search maps and three held-out maps.
Done when: `exploiters.json` holds the members with their champion id and the coordinator's one run reports the best member's win rate with a Wilson 95 % interval per map and side, first-kill rounds and killing families.
Owner: Opus implements / Fable designs-reviews
Depends on: goal 1 (registry); `planner.play_trajectory` accepting decision opponents.

Goal: A searched counter table (board family x plan family x round -> cheapest holding fix with margin) seeds the fix candidates, the reaction sets, the checkpoint reserve and the kill finder's defender model.
Done when: the table covers >= 95 % of positions sampled from the exploiter-class games; every counter in `research/strategy/counters.md` for a native tower appears with a price or is reported as a lattice / engine gap; on planted boards the first fix tried is the table's and no verdict changes.
Owner: Opus implements / Fable designs-reviews
Depends on: goal 1 (batch forker, position dataset).

Goal: A strategic value and macro-action policy, trained by thinks-off self-play with sparse event forks against the exploiter mixture, chooses among gate-approved options on the eco margin; every kill is still a fork's verdict and every option passes the vulnerability gate.
Done when: thinks are identical on 0 / 16 workers and across processes; the gate refuses an unsafe option in a unit test and logs it; on planted economy positions the value ranks eco-now vs save-for-kill as the exact kill curve does; in the coordinator's paired evaluation (100-200 games per arm, SPRT) the policy beats the planner line against `br`, `meta` and the exploiter pool on held-out maps with an interval excluding zero, deaths at rounds 19-23 are at least halved, and no death is to a rush the finder judged held.
Owner: Opus implements / Fable designs-reviews
Depends on: goals 1-3; the option interface of the action layer; user decision on torch vs numpy-only training.

Goal: A league loop (PSRO with search and RL exploiter oracles against a distilled champion, acceptance gate, past mixture) lowers exploitability generation over generation on held-out maps.
Done when: five generations are run by the coordinator (one per wave); the best exploiter's Wilson upper bound on offside / shipwreck / hydro_dam falls across them; the champion's Elo against the generation-0 pool rises with an interval excluding zero; the distilled champion's decision agreement with the real champion is reported per generation and every RL exploit is confirmed on the real champion before it joins the pool.
Owner: Opus implements / Fable designs-reviews
Depends on: goals 1, 2, 4.

Goal: An opponent-type posterior (types from the pool and the league, likelihood by replaying the type) conditions the cash-model preset, the lattice order and the defender's reaction delay, and exploits only on the eco margin; human recordings enter as the D9 test set, as human lines in the pool and as priors, never as policy training data.
Done when: on planted histories the posterior reaches the planted type within two rounds; against `banker:k` for k <= 8 the bot does not die while its eco cost against `meta` stays under 5 %; the finders agree with recorded outcomes on >= 90 % of reproducible D9 positions with every disagreement listed; human lines beat the champion no more often than `br` does.
Owner: Opus implements / Fable designs-reviews
Depends on: goals 4-5; the user's Assault / Boosts Only recordings (10-15 matches) for the priors, none for the online model.

## 6. Where this departs from existing docs

- `TRAINING_PLAN` rule "no network emits an action": relaxed to "no network emits a kill or overrides a survival
  verdict; a network may choose among gate-approved options on the eco margin", because those choices are already
  taken by unverified heuristics (planner key, `meta` prior) and the loss mode is strategic (DESIGN §5, DIAG_BR classes).
- `TRAINING_PLAN` stage order (ordering surrogate first, value head "last and slowest"): reversed; the value / macro
  policy is the first learned component, the surrogate a latency lever behind the anytime loop (DESIGN "Verdict
  cache": 88 % of decisions answered within one tick at 2 forks).
- `TRAINING_PLAN` data yield ("scripted matches are a position generator, nothing about play is learned from them"):
  thinks-off self-play with a learned macro policy makes those games decision data at 15-30 matches/s, which is the
  only rate at which a value function can be trained here.
- `TRAINING_PLAN` §4 champion oracle (`search_lines` only): the champion update covers the whole behaviour vector
  (lines, bounds, counter table, weights), and exploiters include RL policies trained against a distilled champion.
- `TRAINING_PLAN` §4 cadence (two generations a day): one, once confirmation runs and the RL oracle are counted.
- `UNBEATABLE_ANALYSIS` §1 "Nash mixing has little value": agreed, with one addition: mix the start tick of a kill
  inside its verified window against an opponent whose Tower Boost is ready.
- `UNBEATABLE_ANALYSIS` §4 opponent model (conditional cash cap): with memory visibility the cash is measured; the
  model becomes an intent / type model that conditions presets, order and the defender's delay, and the bank detector
  is its confidence schedule.
- `UNBEATABLE_ANALYSIS` §6 order (steps 1-8 before the league at step 11): the exploiter class moves to the front as
  the yardstick that every later step is measured by (REVIEW_PLAN item 7 says the same).
- `ROADMAP` D1: retired as a hold table; D4 re-scoped from "orders and prunes" to "proposes and values options under
  the gate"; D3 re-scoped to PSRO with a distilled champion; D11 and D12 added (above).
- `ROADMAP` D5 / D9 "human data as training data for D4": human data is a test set, a league seed and a prior only;
  the acting policy trains on sim self-play.
- Both docs assume the hidden-cash interval machinery in the learning design; this doc designs for the visible path
  (DESIGN §9.0) and treats the interval as the screen fallback only.
