# Archive

Retired features, moved here with `git mv` (relative paths kept) together with their tests. Nothing here is imported,
packaged (`pyproject.toml`: `exclude = ["archive*"]`) or collected by pytest (`norecursedirs`). One line per feature:
what it was, the last commit it ran in, what would revive it.

- `btv_recorder/`: the Battles TV menu-walking auto-recorder (`bloonsim/btv/navigator.py`, the session loop / dry runs / click script of `btv/session.py` as `session_recorder.py`, the `dryrun` / `script` / `run` / `replay-nav` / `selfcheck` CLI `__main__.py`, and `tests/btv/test_navigator.py`, `test_session.py`, `test_script.py`), superseded by the headless harvester (`btv/harvest.py`); last ran in bbeff39a; revive by moving the files back under `bloonsim/btv/` and `tests/btv/` (the archived copies already import `bloonsim.live.session` for the log / stop switch / guarded backend and `bloonsim.btv.session` for the directories, exit codes and pro-room rule) and restoring the recorder subcommands in `bloonsim/btv/__main__.py`.
