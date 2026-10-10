"""Read-only game data loaded from ``game_data/Assets/JSON``.  [WS1]

Contract (docs/simulator/ARCHITECTURE.md §13):
* Every game number comes from the files; this package holds no engine logic and the engine does no I/O.
* Every definition keeps its ``raw`` JSON, so data updates that add fields never break loading.
* :func:`bloonsim.data.gamedata.load_game_data` is the single entry point.
"""

from bloonsim.data.gamedata import GameData, load_game_data

__all__ = ["GameData", "load_game_data"]
