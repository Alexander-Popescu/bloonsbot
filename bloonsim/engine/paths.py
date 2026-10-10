"""Runtime routes: distance along a route -> position.  [WS2]

Built from ``bloonsim.data.maps.RouteDef`` (ES §3.2):
* ``CPath::Setup`` builds per-node cumulative distances. Segment lengths are Euclidean (INFERRED;
  ``UnknownsConfig.path_lengths_euclidean``). Links flagged 0x4 (teleport) add zero length.
* ``CPath::Move`` places a bloon by linear interpolation between the two bracketing waypoints.
* Path length = the last cumulative value. A bloon leaks when ``distance >= length``.
* Underground: non-MOAB bloons on a link flagged underground (bit: ``UnknownsConfig.link_flag_underground_bit``).
  These are exposed as distance intervals.
Units are map units (= mask px). Everything is float32 (``cum`` is a float32 array).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from bloonsim.data.maps import RouteDef

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData


@dataclass(slots=True)
class RuntimeRoute:
    """Polyline with cumulative lengths for O(log n) / vectorized lookup."""

    xs: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ys: np.ndarray = field(default_factory=lambda: np.zeros(0))
    cum: np.ndarray = field(default_factory=lambda: np.zeros(0))  # cumulative length at each point
    length: float = 0.0
    underground: tuple[tuple[float, float], ...] = ()  # [start, end) distance intervals

    @classmethod
    def from_def(cls, route: RouteDef, underground_bit: int) -> "RuntimeRoute":
        raise NotImplementedError("WS2")

    def position_at(self, distance: float) -> tuple[float, float]:
        raise NotImplementedError("WS2")

    def positions_at(self, distances: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Vectorized version (np.interp on ``cum``)."""
        raise NotImplementedError("WS2")

    def heading_at(self, distance: float) -> float:
        """Direction of travel in radians (MOAB rotation, UI)."""
        raise NotImplementedError("WS2")


def side_routes(gd: "GameData", map_name: str, side: str, underground_bit: int) -> dict[int, RuntimeRoute]:
    """Runtime routes of one map side, keyed by **start node index**.

    ``BloonTable.route`` stores that start node, so routes are static data and are never copied into a
    ``MatchState``. Memoized per (gd.fingerprint, map, side, underground_bit) in a process-level cache.
    """
    raise NotImplementedError("WS2")
