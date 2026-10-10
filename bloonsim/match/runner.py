"""Run loops: headless (as fast as possible) and real-time pacing for the UI.  [WS5]

The sim never reads a wall clock. ``RealtimePacer`` is the only place where wall time turns into a number of
ticks; it is used by ``ui.app``. Speed changes how many ticks run per wall second, never the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchResult
    from bloonsim.players.base import Player


@dataclass(slots=True)
class PlayerSlot:
    player: "Player"
    decision_period_ticks: int = 1  # act() is called every N ticks
    reaction_delay_ticks: int = 0  # actions apply at obs.tick + delay
    next_decision_tick: int = 0
    last_observed_tick: int = 0


@dataclass(slots=True)
class RealtimePacer:
    """Turns wall-clock frame time into a number of sim ticks at ``speed`` x real time.

    At speed 1 it mirrors the game's frame loop (ES §1.1): ``acc += frameDt``, ``acc = min(acc, 6*dt)``, run whole
    ticks, and zero a remainder < 0.001. Faster speeds (a sim-only feature; the live game has no fast-forward)
    scale both the accumulation and the cap.
    """

    dt: float
    speed: float = 1.0
    max_ticks_per_frame: int = 6  # constants.MAX_TICKS_PER_FRAME at speed 1
    paused: bool = False
    _carry: float = field(default=0.0)

    def ticks_due(self, wall_dt: float) -> int:
        raise NotImplementedError("WS5")


def drive(match: "Match", slots: tuple[PlayerSlot, PlayerSlot], n_ticks: int) -> None:
    """Advance ``n_ticks``: before each tick, call every player whose decision is due and submit its actions.
    Shared by headless and UI loops, so both behave identically."""
    raise NotImplementedError("WS5")


def run_headless(config: "MatchConfig", slots: tuple[PlayerSlot, PlayerSlot], gd: "GameData",
                 max_ticks: int | None = None) -> "MatchResult":
    raise NotImplementedError("WS5")
