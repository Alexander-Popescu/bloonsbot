# Plan of action (2026-10-19): foundation first, then training only

Status: scoped, no implementation started. Base: main `bf0ade2`. User decisions 2026-10-19: a learned policy may
choose among gate-approved options on the eco margin; torch for training, numpy-only inference in play; league
generations may use unattended machine time scheduled by the coordinator. Order of work (user): **finish every piece
of tooling, simulation accuracy and optimisation first, so that afterwards the work is purely training.**

The vision and the detailed designs live in the two scoping docs and are not repeated here:
- `docs/ACTION_SPACE_SCOPING_2026-10-19.md`: the action / query / behaviour layer, decision and fork logs, batch
  forker, speed targets, the eight `act-*` branches with acceptance tests (goal 2 below).
- `docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`: the training programme (exploiter class, counter table, strategic value
  and macro policy by thinks-off self-play under the vulnerability gate, PSRO league with a distilled champion,
  opponent types, human validation), the `train-*` branches (goal 4 below).

Rules for every agent: `docs/AGENT_RULES.md`. Fable designs, reviews each branch before merge and runs the one
evaluation per wave; Opus 5.5 implements, one agent per branch in `wt/<branch>`. Exact stays exact (engine, verdicts,
fork == live reactions, belief, B4a, the gates); behaviour becomes versioned data.

## Goals

Four goals. Goals 1 to 3 are the foundation and run in parallel where their inputs allow (goal 1 and goal 3 need the
user's recording sessions; goal 2 does not). Goal 4 starts only when 1 to 3 are ticked, and then nothing but training
remains.

**G1. The simulator is exact to the game and fast enough for training.**
Done when: (a) the Battles-layer economy is verified against real traces: ROADMAP A0 to A14 ticked (income timer, send
cost and eco, round start, boosts, camo / regrow unlock, farm and bank payouts, farm vs eco in Sandbox, the R1 to R8
recordings), `semantics-v1` moved and goldens regenerated under the H4 policy; (b) every tower the loadouts, the
exploiter pool or the human lines can use runs natively or is written down as refused on purpose (C8), and round-30
meta boards reach 100k ticks/s on one core (C9); (c) verdict robustness is measured: the flip rate of planted kill and
hold verdicts across round seeds and start offsets is reported and a margin rule follows from it. User-run parts:
the recording sessions of `docs/ground_truth/RUNBOOK.md`. Agents prepare, diff and fix; unit and trace tests only.

**G2. All tooling is abstracted into parameterizable actions, queries and behaviours, logged, fast, with no change of
play.**
Done when: the eight `act-*` branches are merged in their four waves (log; queries + actions; behaviour; batch, fast,
live, eval): every decision and fork is a versioned JSONL record (option start, gating verdict, termination outcome,
behaviour / compute / opponent-model / engine hashes) that replays byte-equal on 0 and 8 workers; the spend decision
chooses among typed, gated `MacroAction` candidates through the default arbiter with all `tests/decision` matches
digest-equal to `bf0ade2`; behaviour is a data object (`decision/behaviours/*.json` + weights) selectable per bot spec
and by `--ablate`, `bounds.json` keeps only the opponent model; the batch forker labels positions at pool scale with
the same records as play (>= 150 forks/s at r13 on 16 workers); decision-without-think <= 5 ms p50 and the anytime
step fits 0.1 s p50 on 8 workers; harness and live loop drive one `Decider`; the coordinator's single paired
evaluation vs `br` shows the refactor changed no result. Also folded in here, because training consumes them:
`book_sim.json` placements and targeting modes reach play through the `spot_rank` hook (D10), and the FEATURE_QUEUE §3
analysis table reads the decision log.

**G3. The live chain is validated end to end on the real client, offline, before any online match.**
Done when: the memory feed passes the read-only validation on a Training match (E8, `docs/io/LIVE_MEMORY.md` §7) and
the recorder gaps that block live play are closed per the user's decision (armed in matchmaking, low-latency channel,
net-tick and round-ended hooks); the real observation-to-click latency is measured (E1 / E6) and the per-window budgets
of `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` §2.1 are regression tests on the log; the bot completes an offline match
with every action verified (E4) and a private match against the user's second account is played, recorded and diffed
against the bot's own predictions (E5). User-run parts: every session on the real client. Agents prepare the tools,
the dry runs and the tests; no agent ever sends input to an online match.

**G4. Training: the bot becomes unexploitable to the measured limit and ready for ranked play.**
Done when, stage by stage (each stage = one wave, one coordinator evaluation; details and stop rules in the
AlphaGo-methods doc §3): (1) the exploiter class gives champion 0 a measured exploitability per map and side with
Wilson intervals on two search maps and three held-out maps; (2) the searched counter table seeds fixes, reaction
sets, the reserve and the defender model with no verdict change; (3) the strategic value and macro-action policy,
trained by thinks-off self-play under the vulnerability gate, beats the planner line against `br`, `meta` and the
exploiter pool on held-out maps with an interval excluding zero, deaths at rounds 19-23 at least halved, no death to
a rush the finder judged held; (4) five league generations lower the best exploiter's upper bound on held-out maps
while the champion's Elo against the generation-0 pool rises; (5) the opponent-type posterior exploits only on the
eco margin and the D9 human positions agree with the finders on >= 90 % of reproducible positions. Every stage is
re-run after any `semantics-v1` move. Exit: the live ranked record of `docs/UNBEATABLE_ANALYSIS_2026-10-19.md` §1.

## Sequencing

| Order | Work | Who | Gate |
|---|---|---|---|
| now | G2 waves A1-A4 (`act-*`), G1 (b) C8 / C9, G1 (c) seed-flip bench | Opus agents, Fable review | per-branch unit tests; one eval after A4 |
| when recordings exist | G1 (a) economy diffs and fixes; G3 memory feed validation, latency, offline inputs, private match | user sessions + agents | trace tests; LIVE_MEMORY §7; RUNBOOK checklist |
| after G1-G3 | G4 stages 1-5 (`train-*`) | Opus agents, Fable review, coordinator runs | one evaluation per wave |

ROADMAP edits when confirmed: Phase D becomes G4 (D1 retired; D3 -> stage 4; D4 -> stage 3; D5, D9, D10 kept; D11
strategic policy and D12 decision log added); B11's logging requirement is met by G2; Phase A, C8 / C9 and Phase E are
G1 and G3 unchanged in content, re-ordered ahead of training.
