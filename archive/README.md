# Archive

Features nothing live uses, moved here with their tests (owner's rule: archived, never deleted). Each keeps its
repository-relative path under `archive/<feature>/`. Pytest never collects this directory (`pyproject.toml`
`norecursedirs`) and packaging never includes it (`bloonsim*` only).

| feature | what it was | last ran in | revive |
|---|---|---|---|
| `eval_harness` | the headless adversarial evaluation stack of the training era: `bloonsim/eval/` (harness, players, exploiters, mixtures, kill-finder opponent, observation noise, stats), `decision/arena.py` (head-to-head tournaments), `decision/planner.py` (offline line planner / `evaluate_lines`), `tools/evaluate.py`, `tools/diagnose_game.py`, the cut-out `prolines evaluate` section (`decision/prolines_evaluate.py`) and `loadouts.follow` (`decision/loadouts_follow.py`), and their tests (`tests/eval/`, `tests/decision/test_{evaluate,mixture,genome2,exploiters,planner}.py`, the harness halves of `test_{noise,decision,behaviour,followups,visible_cash,loadouts,prolines,bounds}.py`) | `bbeff39a` | `git mv` the tree back to the repo root paths; merge the two cut-out decision modules and the split test halves back into the files named in their headers; the opponent scripts the harness played moved to `bloonsim/players/opponents/` and stay there (`players.scripted.OPPONENT_DIR`) |
