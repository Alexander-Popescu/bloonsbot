# ROADMAP audit, Phases B, C and D (2026-10-21)

Branch `roadmap-audit`, base main `6f6a84d`. Scope: every item of `docs/ROADMAP.md` Phases B, C and D (Phases A, E and
Hygiene are being edited by others today and are not touched). Method: each "done when" checked clause by clause
against the code, tests and recorded results on main (`git log` per file, the tests that pin the item, the DESIGN /
PERFORMANCE sections they cite). Targeted existing tests were run where they are the evidence (results below); no
evaluation, search or benchmark was run (`docs/AGENT_RULES.md`). Each item's status line in the ROADMAP starts with
"Audit 2026-10-21 (`roadmap-audit`)"; earlier status paragraphs are kept.

Legend: `[x]` done, `[~]` partial, `[ ]` open. "CCP" = criterion change proposed (the literal criterion is obsolete
after a later user / coordinator decision; the wording was not changed, the proposal is in the status line). "Eval" =
the open clause is a coordinator evaluation that was never run.

## Summary

| | Phase B | Phase C | Phase D | All |
|---|---|---|---|---|
| done `[x]` | 5 (B1, B3, B4a, B5, B11) | 8 (C1-C3, C5-C9) | 1 (D6) | 14 |
| partial `[~]` | 6 (B2, B4b, B7, B8, B9, B10) | 1 (C4) | 3 (D5, D10, D12) | 10 |
| open `[ ]` | 0 | 0 | 4 (D3, D4, D9, D11) | 4 |
| retired | B6 | | D1, D2 | 3 |

Changed by this audit: B5 and B11 `[ ]` -> `[x]`; B2, B4b, B7, B8, B9 `[ ]` -> `[~]`; D10, D12 `[ ]` -> `[~]`. No
tick was removed. Proposed criterion changes: B4b, B7, B9 (two clauses), B10, C4. Open clauses that are a coordinator
evaluation: B10 (planned player vs the meta line, paired B5), D10 (searched vs book spots, paired B5); D3 / D4 / D11
are evaluations by construction once built (G4 stages).

**Finding (regression):** `tests/decision/test_checkpoints.py::test_banking_opponent_kills_without_the_reserve_and_not_with_it`
(slow; B2's held test, unchanged since `c20c0a8`, 2026-10-18) **fails on main `6f6a84d`**: with
`checkpoint_reserve=1` the bot still dies on shipwreck, `MatchResult(winner=1, reason='lives', tick=16868, round=14)`
(the first half, the base plan dying without R(t) by round 15, still holds). Not bisected (read-only audit; unverified
candidates: the per-checkpoint cap of `dec-bound`, the cash-model changes of `dec-cashfix` / `dec-bank`). The test is
slow, so the non-slow gates never ran it.

## Tests run for this audit (main `6f6a84d`, native build `tools/build_core.py --only full`, ABI 17, pin ok)

| Tests | Result | Evidence for |
|---|---|---|
| `tests/decision/test_killfinder.py tests/decision/test_lattice_coverage.py -m "not slow"` | 13 passed, 2 deselected (45 s) | B7, B8 |
| `tests/decision/test_checkpoints.py::test_banking_opponent_kills_without_the_reserve_and_not_with_it` (slow) | **1 failed** (50 s) | B2 |
| `tests/decision/test_declog.py -m "not slow"` | 11 passed (81 s) | B11 |
| `tests/decision/test_vulnfinder.py test_robust.py test_forkpool.py test_spend.py -m "not slow"` | 40 passed, 1 deselected (224 s) | B3, B8, B9, B11 |
| `tests/decision/test_decision_horizon.py test_evaluate.py test_planner.py test_decision.py -m "not slow"` (B4a tests of `test_decision.py` only, by `-k`) | 33 passed, 8 deselected (712 s, shared machine) | B1, B4a, B5, B10 |

## Phase B

| Item | Before | After | Evidence (commit / test / doc) | Open clause |
|---|---|---|---|---|
| B7 Rush enumeration | `[ ]` | `[~]` CCP | `15aa43d`; `test_killfinder.py::test_lattice_bounded_ordered_and_exact`, `test_lattice_boost_modes_and_siblings`, `test_lattice_coverage.py` (`97652bc`, `59fb682`); time per call: DESIGN "Per-decision overhead" (256-plan kill lattice 14.8 -> 4.0 ms), "As of act-fast" (4.5 / 1.3 ms) | "none missing": the lattice is bounded by design (8 variants, 8 pairs, 5 fractions, 960 -> 256 plans); order is level first, not cheapest first. CCP: "every plan of the bounded lattice affordable, quote-priced, exactly dispatched; minimal MOAB-class and cheapest single-class plans always in it; time measured" |
| B3 Reactions, one policy | `[x]` | `[x]` | `018075e`..`a77ee13`; `test_vulnfinder.py` fork == play (boost-dependent, RHS, sell + upgrade) | none |
| B8 Kill finder | `[ ]` | `[~]` | `15aa43d`, `dd62f80`, `6b54082`, `decdcfa`; `test_finds_known_lethal_rush` (exhaustive confirm), `test_reactions_can_save_the_defender`, `test_defender_cash_decides_robustness`, `test_robust.py::test_placements_make_the_lone_bfb_fragile`, `test_forkpool.py::test_unresolved_fork_escalates_once_within_budget`, `test_frozen_defender_cap`; DESIGN "Fork executor and budgets" | a test that asserts a blimp kill under the default defender model; a test of a kill that needs Bloon Boost. (Outside the done-when: per-tick cadence, anytime loop off by default) |
| B4b Belief | `[ ]` | `[~]` CCP | `01ca7b0`, `c20c0a8`, `59fb682`; `test_belief.py::test_true_cash_inside_the_interval` (slow: bank to r19, farms to r12, eco sender to r16) | heavy-sender opponent, full-length matches; the sim's opponent view does not lag (`network_latency_s` delays commands only). CCP: interval clause for the hidden path only (since `dec-bank`), lag clause -> "visible cash aged by the measured mirror lag (E8 importer), sim test sampling that lag" |
| B9 Vulnerability finder | `[ ]` | `[~]` CCP | `a77ee13`, `6b54082`, `85b0833`; `test_vulnfinder.py` (RHS-only, sell_buy-only, nothing holds, boost-dependent), `test_robust.py` offsets; DESIGN "Fork executor and budgets" (shared cycle budget, off by default) | blimp hole forked and closed (no test); tolerance still in `SearchConfig` (`threat_tolerance_frac` 0.30, `vuln_tolerance_frac` 0.10) and the live rule is the per-round `bounds.json` table (user 2026-10-19); "two consecutive leaks cannot both pass" untested and false by design under the table. CCP for both |
| B2 Reserve schedule | `[ ]` | `[~]` | `01ca7b0`, `2ca12c0`, `c20c0a8`, `d50b461`; planner `respect_reserve` (`dec-plansearch`), spend decision eco above R(t) + unheld checkpoint -> `FixNeed`, `checkpoint_judge` | **banking-opponent test fails on main** (see Finding); R(t) off by default (`checkpoint_reserve` False) |
| B10 Lines and planner | `[~]` | `[~]` CCP, Eval | `decision/plans/park.json`, `the_rift.json`; `test_planner.py::test_stored_lines_pass_the_regression_gate` (slow), `test_incomplete_checkpoint_is_not_held`; DESIGN §9.5 | lines for offside / shipwreck / hydro_dam; no line feasible (2 broken each); in-match re-planning removed 2026-10-19 (`d50b461`): CCP "the spend decision closes the line's holes (`FixNeed`)" or move to D4; **Eval: B5 planned vs meta never run** |
| B11 Always-on decision player | `[ ]` | `[x]` | `d50b461` / `bf0ade2` (ScriptedPlayer actuation only), `e0980cf`, `70ff179` (DecisionRecord with candidates, gates, choice), `1e92495` (`tools/analysis_table.py`); `test_declog.py` 11 passed | none in the done-when. Outside it (coordinator may add a clause): per-tick cadence (3-4 s timers + events; `verdict_cache` off), think overhead (accepted 2026-10-21), verdict vote default |
| B5 Evaluation vs best response | `[ ]` | `[x]` | `df4c299`, `013a848`, `9504b45`, `6abd85d`, `1e92495`; `eval/harness.py` `summarize` (cells per map and side, sides, exploitability, SPRT); DESIGN §5; `test_evaluate.py` non-slow passed | none in the done-when. Outside it: belief noise and observation latency not randomised, delays per match, best response is one finder configuration (D3) |
| B1 Horizon | `[x]` | `[x]` | `a5a354b`, `c82bde5`; `test_decision_horizon.py` | none |
| B4a No privileged reads | `[x]` | `[x]` | `c82bde5`, `e0f849e`, `ad3a089`; `test_decision.py::test_b4a_static_audit`, `test_b4a_headless_match_reads_only_observations`, `test_verdicts.py::test_b4a_guard_with_the_verdict_cache` | none |
| B6 | retired | retired | | |

## Phase C

| Item | Before | After | Evidence | Open clause |
|---|---|---|---|---|
| C1 Semantics snapshot | `[x]` | `[x]` | `semantics-v1` at `1305318` (after `450b757`, `286bc6f`); rule in `PERFORMANCE` §9 item 1 | doc gap only: §9 item 1 lists moves up to `450b757`; the later two are in `CONFORMANCE.md` and ROADMAP A0 / A14 |
| C2 Per-tower native set | `[x]` | `[x]` | `05e801f`; `bridge.NATIVE_TOWER_TYPES`, `fast.training_check` | none |
| C3 Native actions | `[x]` | `[x]` | `8a3747b`, `e6b3dbd`; `bridge.due_action_reason` | none |
| C4 Runtime layout, hot loops | `[~]` | `[~]` CCP | `fca035b`..`d175e85` (C4a), `319989b` (C4b), `b414472`, `9637679` (C9 wave 1); `PERFORMANCE` §10.13, §10.16: zoo 88.6k, `dense` 88.8k, r20 91-105k, r30 53.9-59.2k, digests unchanged | 100k on a busy field not reached. CCP: close at C9's re-decided criterion (user 2026-10-20: r20 >= 90k, r30 >= 50k, 22.0 matches/s >= 15) |
| C5 Process pool | `[x]` | `[x]` | `bloonsim/match/pool.py` `run_matches`, `PoolError`; §10.10 | none |
| C6 Bot-stream diffs | `[x]` | `[x]` | `tools/diff_streams.py`, `tests/ci`; §12.1 | note: `check_fraction` defaults to 0.0 in `run_matches` / `EvalConfig`; the G4 runner must pass 0.01 |
| C7 Pinned toolchain | `[x]` | `[x]` | `TOOLCHAIN.json`; fresh build here: `pin ok`, `FMA check ok`, ABI 17 | none |
| C8 Remaining refusals | `[x]` | `[x]` | `e70909c`, `fe2c4e3`; §9.14 | none |
| C9 Round-30 boards | `[x]` | `[x]` | `b414472`, `9637679`; §10.16 (22.0 matches/s to r30 on 16 workers) | none (re-decided criterion met) |

## Phase D

| Item | Before | After | Evidence | Open clause |
|---|---|---|---|---|
| D5 Replays as data | `[~]` | `[~]` | `tools/build_dataset.py`, `bloonsim/trace/dataset*.py`; `tests/trace_real/test_dataset_real.py` (slow); priors now read by `killfinder.defender_delay` (via `Decider.opponent_model.priors`) and `bounds fit` | every extracted rush event replayed with its outcome (only park's first 3000 ticks are replayed); no Assault / Boosts Only data |
| D6 Native observation | `[x]` | `[x]` | merge `0d7a37a`; `tests/fast/test_observation_native.py`; §10.12 | none |
| D9 Human positions | `[ ]` | `[ ]` | none on main; `train-human` branch has no commits; reusable: `bloonsim/live/predict.py` (E5 diff) | everything |
| D10 Placements | `[ ]` | `[~]` Eval | `137ea8b` (`spot_rank` hook reads `book_sim.json` + targeting; default keeps `book`); `maps_ai/simscore.py` | planner position mutations; **Eval: paired B5 searched vs book on every competitive map never run**; pro-placement comparison needs D5 data |
| D3 League | `[ ]` | `[ ]` | static pool `eval/exploiters.json`, `br`, champion registry | everything (stage 1 not started) |
| D4 Learned policy / value | `[ ]` | `[ ]` | hooks `hold_value`, `line_proposal` declared, unread | everything |
| D11 Strategic value by self-play | `[ ]` | `[ ]` | inputs only: `decision/actions.py`, logs, batch forker | everything |
| D12 Log and distillation | `[ ]` | `[~]` | stage 0: `e0980cf`, `70ff179`, `ac2e882`..`07e11af`, `1e92495`; `plan_prior` hook with coverage floor and numpy score fn (`137ea8b`, `test_alt.npz`) | distillation (>= 95 % agreement), counter table (>= 95 % coverage), trained ordering surrogate |
| D1, D2 | retired | retired | | |
