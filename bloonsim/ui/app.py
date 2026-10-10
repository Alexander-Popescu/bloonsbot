"""The pygame application loop.  [WS6]

Each frame: poll events -> ``HumanPlayer`` queue; ``RealtimePacer.ticks_due(wall_dt)`` -> ``runner.drive`` that
many ticks; draw the human's latest Observation (plus an opt-in debug overlay of the full state). Speed keys
change ``RealtimePacer.speed`` (pause, 1x, 2x, 4x, ...). Speed never changes results. Every session writes a
``ReplayLog``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.players.base import Player


@dataclass(slots=True)
class UiOptions:
    scale: float = 2.0  # window px per map px (two 240x320 sides side by side + HUD)
    speed: float = 1.0
    human_player: int = 0
    debug_overlay: bool = False  # draw full state (reveals hidden info: off by default)
    record_replay: str | None = None  # path for the session's ReplayLog
    fps: int = 60


def run_ui(config: "MatchConfig", opponent: "Player", gd: "GameData", options: UiOptions | None = None) -> None:
    raise NotImplementedError("WS6")


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m bloonsim.ui --map park --opponent scripted --towers DartMonkey,BananaFarm,...``."""
    raise NotImplementedError("WS6")
