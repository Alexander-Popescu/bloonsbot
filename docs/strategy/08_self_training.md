# 08 Self-training: the simulation practice environment

The bot improves by playing itself, and adversarial versions of itself, in the simulator. Simulator accuracy is maintained by checking against recordings of real games.

## 1. Practice environment

- **Two-sided match simulator.** Both halves of a map run in one process with the real rules:
  - natural rounds and the round-44+ generator;
  - income ticks, the send queue, unlocks and boosts.

  Each side is driven by a bot policy, so whole matches run headless and many times faster than real time.
- **Same code as live.** The live bot's World Model, analyzers and planner run unchanged inside the environment. Only Perception and the Executor are swapped for direct state access.
- **Gym-style interface.** `reset(map, loadouts, seed, side)` and `step(actions) → observations`, so search-based tuning and learned components can share it.

## 2. What gets trained

| Target | Method | Objective |
|---|---|---|
| Per-map build orders and spot choices (`03`) | Search over the playbook's sequence and timing parameters | Max economy at each checkpoint, subject to every checkpoint held against the worst rush |
| Policy parameters (`06`): reserve margins, phase boundaries, boost-holding values, pressure weights | Black-box optimisation (e.g. CMA-ES or Bayesian optimisation) over self-play win rate | Win rate against the league (below) |
| Analyzer speed | A **surrogate model** trained on millions of simulated rush outcomes, predicting margin from (board, rush) features | Replace most L0/L1 checks with a fast prediction; still confirm near-margin cases in the simulator |
| Micro timings (`07`) | Grid or local search per map | Cash per round, income at checkpoints |

## 3. Opponents to train against (the league)

1. **Scripted meta opponents.** Encodings of the documented strategies:
   - farm-first;
   - the round-13 all-out;
   - power baiting;
   - each loadout in `02`.
2. **The adversarial rush finder.** The threat analyzer from `04`, used as an opponent: every round it sends the single worst rush it can afford against the bot's board. A policy that survives it satisfies the coverage invariant by construction.
3. **Past versions of the bot** (self-play league), so improvements don't just exploit one opponent.
4. **Perturbed humans.** Recorded human matches (if available) replayed with noise in timing and choices.

## 4. Scenario library (exhaustive coverage)

The user requirement: anticipate every possible rush on every round, on every map. That is a fixed test suite, regenerated when the data changes:
- for each **map** × **side** × **round** × **loadout** × **board state from the playbook at that round**:
  - run the full rush search from `04` at several opponent cash levels;
  - record held or not held, the margin, and the failing segment.
- Any not-held result is a **bug in the playbook or policy** and feeds back into the step 2 search.
- The library doubles as a regression suite: no change ships if it reduces the number of held scenarios.

## 5. Calibration against the real game

The simulator is only useful if it matches the game:
- **Record real matches** in Sandbox, Training and private games: screen video, plus our own action log.
- **Replay them** in the simulator and compare pops over time, leak times, lives, cash and income.
- **Fix model errors** where they disagree. Expected hot spots:
  - attack interval semantics;
  - upgrade resolution edge cases;
  - frozen and immunity rules;
  - tick rate;
  - boost cooldown multiplier (`10`).
- **Error bands.** The measured disagreement sets the L1 and L2 error bands used in `01` to decide when a margin is trustworthy.
- **Targeted micro-tests.** Measure single unknowns in Sandbox, for example:
  - one tower vs one bloon type to confirm damage/immunity;
  - one Tower Boost to confirm duration and cooldown.

## 6. Avoiding false confidence

- Report win rate **per map and per opponent type**, never one aggregate.
- Keep a held-out set of maps and opponent scripts that tuning never sees.
- Any live-game loss is replayed in the simulator. If the simulator predicted a win, that's a calibration bug, and it goes to the top of the queue.

## Revision 2026-10-17

Corrections from `docs/review/strategic_review_2.md` §3 (plan: `docs/ROADMAP.md` Phases A, C, D, B5).

- **Calibration (§5) is now trace-based.** "Screen video plus our own action log" is replaced by the tick-level
  trace recorder and `bloonsim.trace.diff` (`docs/ground_truth/RUNBOOK.md`). Combat is verified; the economy,
  rounds, sends and powers are not, and nothing in §2 is tuned until ROADMAP A2-A10 land.
- **Training stack, in this order** (ROADMAP Phase D; needs the exact, fast C++ engine of Phase C):
  1. supervised hold-table surrogate (board features + rush -> lives lost, leak tick) from logged forks; full forks
     only near the margin (D1; replaces the "Analyzer speed" row of §2);
  2. per-map opening and eco plans by search over the scripted plan's parameters, with the adversarial rush finder
     (§3 item 2) as a hard constraint and permanent regression gate (D2);
  3. a league in the style of policy-space response oracles over the scripted + search knobs: exploiters vs the
     champion, the champion re-tuned against a mixture of past exploiters, exploitability tracked, the mixture
     sampled at match start, held-out maps and opponents (D3; refines §3 item 3);
  4. then a small RL policy on a factored action space (eco send, build step go/wait, rush go/hold/boost, Tower
     Boost, spikes) at about 1 s cadence, with the scripted plan as behaviour prior and a win reward plus a small
     annealed shaping term (D4);
  5. replays, once a real dump parses: opening books, rush-timing distributions, opponent priors; not imitation of
     the decision layer (D5; replaces "Perturbed humans" in §3 item 4).
- **Stochastic evaluation.** Scripted matches in the simulator are deterministic, so repeated games add no
  information. Every evaluation adds decision jitter, reaction delay and model noise, stratifies by map and side, and
  decides with sequential tests (SPRT, or Elo with confidence intervals), see `09` revision (B5).
- **Training never silently runs on Python.** The training entry point fails when a state falls back from the C++
  engine, and loadouts with towers the C++ engine does not run are not used in training (ROADMAP C2, C5).
