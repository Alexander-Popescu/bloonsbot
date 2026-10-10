"""Sub-towers and aircraft (ES §6.3; partial).  [WS4]

* AIRCRAFT phase (``CAircraftManager``, run after ROUND_SPAWNING): each aircraft runs its weapons like a tower,
  then ``UpdateMotion``. Curve flight adds ``AircraftSpeed*dt`` of arc length per tick along cubic Beziers; path
  flight uses ``CPath::Move``; Heli pursuit uses a 40-unit stand-off with a x4.8 factor. Anything beyond that is
  UNKNOWN (``UnknownsConfig.return_to_sender_movement`` and later knobs).
* Lifetimes: real-time ``Duration`` always; round-time ``TowerLifetime`` only while a round is active.
* Aircraft target with the parent tower's mode through global getters (range 1000).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


def process_aircraft(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase AIRCRAFT for field ``ctx.slot``. Wave-1 seam default: a no-op while no aircraft exists."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    if any(t.kind == "aircraft" for t in side.towers.values()):
        raise NotImplementedError("WS4")
