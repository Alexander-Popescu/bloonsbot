# archive/

Features the live bot no longer uses, moved here with their tests (relative paths kept under `archive/<feature>/`),
never deleted. Nothing here is imported, collected by pytest (`norecursedirs`) or packaged (`packages.find
exclude`). One line per feature: what it was, the last commit it ran in, what would revive it.

- `screen_perception/` -- the screen-reading path: `bloonsim/screen/{estimator,workers,sends,synth,annotate,bench,evaluate,__main__}.py` and `readers/{field,hud,towers,pursuit}.py` (pixels -> Observation: bloon / tower / HUD readers, opponent-send inference, synthetic frames, bench, `python -m bloonsim.screen`), superseded by the memory feed (`bloonsim/live`); last ran at bbeff39a; revive if the bot must play without the in-process memory reader (move the modules back, restore `tests/screen/` and the pygame app's `ui/hud.py`, which `synth.py` draws with).
- `pygame_app/` -- the pygame desktop app: `bloonsim/ui/{app,botgame,human,replay,dev,hud,__main__}.py` (`python -m bloonsim.ui`: play against a bot, watch a bot game, replay viewer, dev preview) and its tests (`tests/ws6/`, `tests/ui/test_ui_{botgame,replay}.py`, the bot-game parts of `test_ui_cursor.py` / `test_ui_table.py`); last ran at bbeff39a; revive to watch or play simulated matches in a window (move the modules back; `catalog`, `overlay`, `table`, `render`, `assets` still live in `bloonsim/ui/`).
