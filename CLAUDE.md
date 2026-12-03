# Repository Guide

## Core Principles

- **Code and verified benchmarks are the source of truth.** Keep `bloonsim/decision_core/` simple, deterministic, and fast.
- **Validate changes with `tools/smoke.py` and `tools/fast_eval.py`.**
  - Smoke check (always): `PYTHONHASHSEED=0 python tools/smoke.py`
  - Fast 36-game triage: `PYTHONHASHSEED=0 python tools/fast_eval.py --mode triage --workers 36`
  - Full 277-game suite: `PYTHONHASHSEED=0 python tools/fast_eval.py --mode full --workers 64`
  - Engine conformance (only when `bloonsim/engine/`, `bloonsim/cpp/`, `bloonsim/fast/`, or `bloonsim/match/` changes): `pytest -q tests/conformance tests/fast`
- **Primary offline objective:** Maximize `survival_win_score = main_wins - 5.0 * main_losses - 1.5 * push_deaths_vis` subject to `main_losses == 0` and `0` errors. Keep triage (36 games) and full (277 games) populations distinct.
- **Offline vs. Live boundary:** All cloud/agent work is offline. Launching the real game client (`bloonsim.live.run`, `bloonsim.btv`) happens locally on macOS with explicit owner approval (see `wave4.md`).

## Architecture Summary

See `docs/ARCHITECTURE.md` for the validated decision-core architecture (`PlanPlayer` + C++ simulator rollouts in `react.py`), benchmark history (`12.0` triage, `71.0` full 277-game suite, `0` main losses), and rejected approaches not to re-introduce.

## Key Entry Points

- **Build C++ extensions (`_ccore`, `_cfull`):** `python tools/build_core.py` (add `--allow-toolchain-drift` on Linux).
- **Smoke check:** `PYTHONHASHSEED=0 python tools/smoke.py`
- **Fast evaluation:** `PYTHONHASHSEED=0 python tools/fast_eval.py --mode triage|full --workers N`
- **GP-UCB parameter tuning:** `PYTHONHASHSEED=0 python tools/tune_params.py --mode screen --trials 8 --confirm-top 2 --workers 36`
- **Live match reading:** `python tools/match_reading.py --session game_data/live_sessions/<dir> --md <out.md>`
- **Live results ledger:** `python tools/league.py ledger` (writes `docs/RESULTS.md`)
- **Live bot (macOS only):** `python -m bloonsim.live.run practice|arena|live` (see `wave4.md`)
