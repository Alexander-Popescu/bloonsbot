# archive/

Features the live bot no longer uses, moved here with their tests (relative paths kept under `archive/<feature>/`),
never deleted. Nothing here is imported, collected by pytest (`norecursedirs`) or packaged (`packages.find
exclude`). One line per feature: what it was, the last commit it ran in, what would revive it.

- `screen_perception/` -- the screen-reading path: `bloonsim/screen/{estimator,workers,sends,synth,annotate,bench,evaluate,__main__}.py` and `readers/{field,hud,towers,pursuit}.py` (pixels -> Observation: bloon / tower / HUD readers, opponent-send inference, synthetic frames, bench, `python -m bloonsim.screen`), superseded by the memory feed (`bloonsim/live`); last ran at bbeff39a; revive if the bot must play without the in-process memory reader (move the modules back, restore `tests/screen/` and the pygame app's `ui/hud.py`, which `synth.py` draws with).
- `pygame_app/` -- the pygame desktop app: `bloonsim/ui/{app,botgame,human,replay,dev,hud,__main__}.py` (`python -m bloonsim.ui`: play against a bot, watch a bot game, replay viewer, dev preview) and its tests (`tests/ws6/`, `tests/ui/test_ui_{botgame,replay}.py`, the bot-game parts of `test_ui_cursor.py` / `test_ui_table.py`); last ran at bbeff39a; revive to watch or play simulated matches in a window (move the modules back; `catalog`, `overlay`, `table`, `render`, `assets` still live in `bloonsim/ui/`).
- `dead_tables/`: `tools/fit_value.py` -> `bloonsim/decision/value_fit.json` (logistic value fit over pro positions;
  its reader `decision/plan/value.py` was deleted 2026-11-06) and `tools/eco_stream_stats.py` ->
  `bloonsim/decision/eco_stream.json` with its pin `tests/decision/test_eco_stream_stats.py` (the pro eco-stream
  window RBE stats behind `pro.json` `power_policy.eco_stream_max_rbe` = 620; the knob stays, only comments cite
  the table); last ran in bbeff39a; revive by moving the files back and pointing a live reader at the table.
- `learned_value/`: `bloonsim/search/value_model.{py,json,pkl}`, `tools/build_value_rows.py`, `tools/train_value.py`:
  GBM value V=P(win) on positions_v6 + live sessions, AUC 0.69; rc-build 33fa5588 (never merged: the paired test
  went 2-2 against main's 4-0); revive by restoring search/value.py from that branch.
- `docs/simulator/PERFORMANCE.md`: the 292 KB C++ port and benchmark log (2026-10-13..10-23: what is native, every
  wave's numbers, bridge, CI diffs, toolchain pin); last current in bbeff39a; its build / exactness / pin / fork-cost
  essentials live on in `docs/BUILD.md`; code comments citing "PERFORMANCE.md §N" refer to this file; revive by moving
  it back when a new engine performance wave needs its history.

## orphans (archived from bbeff39a: unreachable from `bloonsim/live/run.py`, `bloonsim/__main__.py`, `tools/proof.py`, `tools/replay_session.py`, `tools/build_*.py`)

- `bloonsim/decision/actions.py` + `tests/decision/test_actions.py`, the actions half of `tests/decision/test_boost_exit.py`, the fix-need stub of `tests/decision/test_react_cash.py`: the old player's action objects (`SendPlanAction`, `KillOrder`, `FixNeed`, `Actuation`) of the deleted `SearchPlayer`; last ran at bbeff39a; revive only with a player that issues multi-step orders through them.
- `bloonsim/decision/champions.py` + `champions.json` + the registry half of `tests/decision/test_optype_hooks.py`: the champion registry (behaviour hashes per registered champion id); nothing stamps it any more; last ran at bbeff39a; revive when evaluation registers champions again.
- `bloonsim/live/lobby.py` + `tests/live/test_lobby.py` + `tests/live/fixtures/lobby_happy|lobby_disconnect|lobby_table.json`, `tools/take_lobby_shots.py` + `tests/tools/test_take_lobby_shots.py`: the screenshot-click-map lobby state machine and its reference-shot tool; the live run navigates with `bloonsim/live/practice.py` (extracted from `take_lobby_shots.py`) instead; last ran at bbeff39a; revive only if the lobby must be driven from screenshots again.
- `bloonsim/analysis/selective_pop.py` + `tests/analysis/test_analysis_selective_pop.py` (from `test_analysis_weakness.py`): normal targeting vs leaving a bloon type alone, scored by who dies first; last ran at bbeff39a; revive (and re-export from `bloonsim/analysis/__init__.py`) for a selective-popping decision.
- `tests/behaviour/test_options.py` (`tests/decision/test_options.py` until 2026-11-07): the margin-option rows, mask, payout clock and priority policy tests; it loads its helpers from the archived `tests/decision/test_actions.py` (`Path(__file__).with_name("test_actions.py")`) and no longer collected; archived 2026-11-07 (prune B5b) from ee779033; revive with `test_actions.py`'s helpers beside it and the option modules (`bloonsim/behaviour/options.py`) it tests.
- `tools/kill_truth.py` + `tests/decision/test_kill_truth.py`: the per-session kill-order re-fork report, superseded by `tools/proof.py kill-truth`; its `plan_from_dict` / `best_plan_at` live on in `tests/decision/_kill_plans.py`; last ran at bbeff39a; revive for a single-session kill-order replay with the defender's recorded inputs.

## btv_recorder

- `btv_recorder/`: the Battles TV menu-walking auto-recorder (`bloonsim/btv/navigator.py`, the session loop / dry runs / click script of `btv/session.py` as `session_recorder.py`, the `dryrun` / `script` / `run` / `replay-nav` / `selfcheck` CLI `__main__.py`, and `tests/btv/test_navigator.py`, `test_session.py`, `test_script.py`), superseded by the headless harvester (`btv/harvest.py`); last ran in bbeff39a; revive by moving the files back under `bloonsim/btv/` and `tests/btv/` (the archived copies already import `bloonsim.live.session` for the log / stop switch / guarded backend and `bloonsim.btv.session` for the directories, exit codes and pro-room rule) and restoring the recorder subcommands in `bloonsim/btv/__main__.py`.

## eval_harness

| feature | what it was | last ran in | revive |
|---|---|---|---|
| `eval_harness` | the headless adversarial evaluation stack of the training era: `bloonsim/eval/` (harness, players, exploiters, mixtures, kill-finder opponent, observation noise, stats), `decision/arena.py` (head-to-head tournaments), `decision/planner.py` (offline line planner / `evaluate_lines`), `tools/evaluate.py`, `tools/diagnose_game.py`, the cut-out `prolines evaluate` section (`decision/prolines_evaluate.py`) and `loadouts.follow` (`decision/loadouts_follow.py`), and their tests (`tests/eval/`, `tests/decision/test_{evaluate,mixture,genome2,exploiters,planner}.py`, the harness halves of `test_{noise,decision,behaviour,followups,visible_cash,loadouts,prolines,bounds}.py`) | `bbeff39a` | `git mv` the tree back to the repo root paths; merge the two cut-out decision modules and the split test halves back into the files named in their headers; the opponent scripts the harness played moved to `bloonsim/players/opponents/` and stay there (`players.scripted.OPPONENT_DIR`) |

## search_core

- `search_core/`: `tools/replay_session.py` (re-decides a recorded session with `search.root.decide`) and `tools/prune_gate.py` (the identical-decision-records gate, also on the root), archived 2026-11-14 when the search core stopped being selectable (`--core search`, bot kind `search`); the table core is the only decision core. `bloonsim/search/` stays: the table player subclasses `RootPlayer` and the labs use its modules. Last ran in e8c5f68d; revive by moving the tools back and restoring the `core="search"` branch of `live.loop.make_search_player`.

## plans_old_search

- `plans_old_search/`: the 25 plan files of `bloonsim/decision_core/plans/` written by the plan search before its
  rewrite (the owner, 2026-11-24: invalid); last ran in d0f4a1f1; with no plan file the bot plays its reactions
  only (`plan.load` returns no steps); revive a file by moving it back to `bloonsim/decision_core/plans/`.

## ace_phase

- `ace_phase/pro_ace_phase.py`: rule (i) of `bloonsim/players/pro.py`, the phase-locked Ace re-path (held
  `flight_path` presses released when the sim's plane reached a reference point); the game applies event 24 at its
  tick (`HandleEvent<24>` @0x10021d16c), so the presses now play at their recorded ticks; last ran in bfdc34f1;
  revive by moving the pieces back into `ProReplayPlayer` (the file's docstring lists the hooks).

## slow_fork

- `slow_fork/slow_fork.py` (`tools/slow_fork.py` until 34ebc0c8): times the defended fork of the line search's rush
  test on snowy_castle boards with a Bloonchipper; it uses `Game.apply`, `Game.test` and `steps_of`, deleted from
  `tools/ladder_lib/search.py` in 34ebc0c8; last ran at 2b369f53; revive by porting it to `Game.value`'s games.

`eval_harness/bloonsim/eval/stats.py` moved to `bloonsim/league/stats.py` (2026-11-12, the league; `pair_wdl` and `bot_score` copied there from `harness.py`).
