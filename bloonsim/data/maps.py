"""Map definitions (``LevelDefinitions/<map>/<map>_<side>.{map,path,mask}``, ``tracklist.json``).  [WS1]

Research: research/maps/_schema.md, _index.md, placement.md, per-map files.
* ``.path``: ``Nodes`` (polylines, ``Flags`` bit0 = spawn node), ``Links`` (Start -> End, Flags 1 or 3).
  Bloons walk ``Points[0] -> Points[-1]`` and, at a node's end, continue at the linked node's start.
  Link-flag semantics are a hypothesis (bit1 underground?): ``UnknownsConfig.link_flag_underground_bit``.
* ``.map``: ``BloonSendPath`` = node index where the opponent's sends spawn; ``Modifiers`` pattern
  (CPatternedPathModifier) picks natural spawn nodes per round (indices into the spawn-flagged node list;
  outer array advances on round end). Without a pattern: ``UnknownsConfig.natural_spawn_without_pattern``.
* ``.props``/animation JSON: visual only (used by the UI, not loaded here).

Route lengths here use the research convention (sum of polyline lengths plus straight gaps between linked
nodes). Example: Park left natural route = node 0 = 1044.7 px; the sent route = node 1 = 1046 px.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from bloonsim.data.mask import Mask


@dataclass(frozen=True, slots=True)
class PathNode:
    points: tuple[tuple[float, float], ...]
    flags: int  # bit0 = spawn node

    @property
    def is_spawn(self) -> bool:
        return bool(self.flags & 1)


@dataclass(frozen=True, slots=True)
class PathLink:
    start: int
    end: int
    flags: int


@dataclass(frozen=True, slots=True)
class RouteDef:
    """A walkable route: a start node followed through links until a node without an outgoing link."""

    nodes: tuple[int, ...]
    link_flags: tuple[int, ...]  # flags of the link entering nodes[k+1]
    points: tuple[tuple[float, float], ...]  # concatenated polyline (gaps become straight segments)
    length: float  # research convention (polyline + link gaps)


@dataclass(frozen=True, slots=True)
class MapSideDef:
    map_name: str
    side: str  # "left" | "right"
    nodes: tuple[PathNode, ...]
    links: tuple[PathLink, ...]
    bloon_send_path: int  # node index for opponent sends
    spawn_nodes: tuple[int, ...]  # node indices with Flags & 1, in node order
    spawn_pattern: tuple[tuple[int, ...], ...] | None  # pattern modifier (indices into spawn_nodes) or None
    has_water: bool | None
    mask: Mask
    raw_map: Mapping[str, Any] = field(default_factory=dict)

    def route_from(self, node: int) -> RouteDef:
        """Follow links from ``node`` (no branching links exist in 6.24 data)."""
        raise NotImplementedError("WS1")

    def sent_route(self) -> RouteDef:
        raise NotImplementedError("WS1")

    def natural_routes_for_round(self, round_index: int, policy: str) -> tuple[RouteDef, ...]:
        """Natural spawn routes for a round (pattern modifier or fallback ``policy``)."""
        raise NotImplementedError("WS1")


@dataclass(frozen=True, slots=True)
class MapDef:
    name: str  # internal (directory) name, e.g. "park"
    display_name: str  # tracklist.json display name
    has_water: bool  # tracklist.json water flag
    sides: Mapping[str, MapSideDef]  # "left" / "right"


def list_maps(root: Path) -> tuple[tuple[str, str, bool], ...]:
    """``tracklist.json`` rows as (internal name, display name, has_water); 66 in 6.24."""
    raise NotImplementedError("WS1")


def load_map(root: Path, name: str) -> MapDef:
    raise NotImplementedError("WS1")
