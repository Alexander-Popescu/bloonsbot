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

import math

from bloonsim.constants import LINK_FLAG_TELEPORT
from bloonsim.data.mask import Mask, decode_mask
from bloonsim.f32 import add, f32, mul, sub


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
    #: [WS1] cumulative float32 distance at each point (len == len(points)); a teleport link (flag 0x4) adds 0,
    #: so the two points around it share one distance (the bloon jumps).
    cum: tuple[float, ...] = ()
    #: [WS1] index into ``points`` of the first point of each node in ``nodes``
    node_start: tuple[int, ...] = ()

    def node_at(self, distance: float) -> int:
        """Position k in ``nodes`` of the node holding ``distance``. Segment j runs from point j to j+1; the link
        segment between two nodes belongs to the node it enters (so ``link_flags[k-1]`` applies to it)."""
        import bisect

        if len(self.points) < 2:
            return 0
        j = min(max(bisect.bisect_right(self.cum, distance) - 1, 0), len(self.points) - 2)
        return max(bisect.bisect_right(self.node_start, j + 1) - 1, 0)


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
    #: [WS1] precomputed route for every node index (see :meth:`route_from`)
    routes: Mapping[int, RouteDef] = field(default_factory=dict)

    def route_from(self, node: int) -> RouteDef:
        """Follow links from ``node`` (no branching links exist in 6.24 data)."""
        r = self.routes.get(node)
        return r if r is not None else build_route(self.nodes, self.links, node)

    def sent_route(self) -> RouteDef:
        return self.route_from(self.bloon_send_path)

    def natural_spawn_nodes_for_round(self, round_index: int, policy: str) -> tuple[int, ...]:
        """Node indices natural bloons of ``round_index`` spawn from, in rotation order.

        With a pattern modifier (CPatternedPathModifier): row ``pattern[round_index % len(pattern)]`` (ES §3.2:
        the node resets to ``pattern[(r+1) % n][0]`` at the end of round r), entries = indices into
        ``spawn_nodes``; the engine rotates through the row per spawned bloon, sends included (WS2). Without a
        pattern: ``UnknownsConfig.natural_spawn_without_pattern`` (``"first_spawn_flagged"``).
        """
        if self.spawn_pattern:
            row = self.spawn_pattern[round_index % len(self.spawn_pattern)]
            return tuple(self.spawn_nodes[i] for i in row)
        if policy == "first_spawn_flagged":
            return (self.spawn_nodes[0],) if self.spawn_nodes else (0,)
        raise ValueError(f"unknown natural_spawn_without_pattern policy {policy!r}")

    def natural_routes_for_round(self, round_index: int, policy: str) -> tuple[RouteDef, ...]:
        """Natural spawn routes for a round (pattern modifier or fallback ``policy``)."""
        return tuple(self.route_from(n) for n in self.natural_spawn_nodes_for_round(round_index, policy))


@dataclass(frozen=True, slots=True)
class MapDef:
    name: str  # internal (directory) name, e.g. "park"
    display_name: str  # tracklist.json display name
    has_water: bool  # tracklist.json water flag
    sides: Mapping[str, MapSideDef]  # "left" / "right"


LEVEL_DIR = "LevelDefinitions"
SIDES: tuple[str, ...] = ("left", "right")


def _seg_len(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Euclidean segment length in float32 (UnknownsConfig.path_lengths_euclidean, ES UNKNOWN 2)."""
    dx, dy = sub(b[0], a[0]), sub(b[1], a[1])
    return f32(math.sqrt(add(mul(dx, dx), mul(dy, dy))))


def build_route(nodes: tuple[PathNode, ...], links: tuple[PathLink, ...], start: int) -> RouteDef:
    """Concatenate ``start`` and the nodes reached through links (each node: ``Points[0] -> Points[-1]``)."""
    out_link = {}
    for ln in links:
        out_link.setdefault(ln.start, ln)  # first link wins; no node has more than one in 6.24
    seq, flags = [start], []
    while seq[-1] in out_link and out_link[seq[-1]].end not in seq:
        ln = out_link[seq[-1]]
        flags.append(ln.flags)
        seq.append(ln.end)
    points: list[tuple[float, float]] = []
    cum: list[float] = []
    node_start: list[int] = []
    for k, n in enumerate(seq):
        node_start.append(len(points))
        for j, p in enumerate(nodes[n].points):
            if not points:
                cum.append(0.0)
            elif j == 0 and (flags[k - 1] & LINK_FLAG_TELEPORT):
                cum.append(cum[-1])  # teleport link: zero length (ES §3.2)
            else:
                cum.append(add(cum[-1], _seg_len(points[-1], p)))
            points.append(p)
    return RouteDef(nodes=tuple(seq), link_flags=tuple(flags), points=tuple(points),
                    length=cum[-1] if cum else 0.0, cum=tuple(cum), node_start=tuple(node_start))


def list_maps(root: Path) -> tuple[tuple[str, str, bool], ...]:
    """``tracklist.json`` rows as (internal name, display name, has_water); 66 in 6.24."""
    from bloonsim.data import jsonc

    rows = jsonc.load(Path(root) / "tracklist.json")["Tracks"]
    return tuple((str(r[1]), str(r[2]), bool(r[5])) for r in rows)


def parse_path(raw: Mapping[str, Any]) -> tuple[tuple[PathNode, ...], tuple[PathLink, ...]]:
    nodes = tuple(
        PathNode(points=tuple((f32(float(p[0])), f32(float(p[1]))) for p in n.get("Points", ())),
                 flags=int(n.get("Flags", 0)))
        for n in raw.get("Nodes", ())
    )
    links = tuple(PathLink(start=int(ln["Start"]), end=int(ln["End"]), flags=int(ln.get("Flags", 0)))
                  for ln in raw.get("Links", ()))
    return nodes, links


def _pattern(raw_map: Mapping[str, Any]) -> tuple[tuple[int, ...], ...] | None:
    for m in raw_map.get("Modifiers", ()) or ():
        if isinstance(m, dict) and m.get("type") == "pattern":
            return tuple(tuple(int(i) for i in row) for row in m.get("pattern", ()))
    return None


def load_side(root: Path, name: str, side: str) -> MapSideDef:
    from bloonsim.data import jsonc

    base = Path(root) / LEVEL_DIR / name / f"{name}_{side}"
    raw_map = jsonc.load(base.with_suffix(".map"))
    nodes, links = parse_path(jsonc.load(base.with_suffix(".path")))
    hw = raw_map.get("HasWater")
    return MapSideDef(
        map_name=name,
        side=side,
        nodes=nodes,
        links=links,
        bloon_send_path=int(raw_map.get("BloonSendPath", 0)),
        spawn_nodes=tuple(i for i, n in enumerate(nodes) if n.is_spawn),
        spawn_pattern=_pattern(raw_map),
        has_water=bool(hw) if hw is not None else None,
        mask=decode_mask(base.with_suffix(".mask")),
        raw_map=raw_map,
        routes={i: build_route(nodes, links, i) for i in range(len(nodes))},
    )


def load_map(root: Path, name: str) -> MapDef:
    rows = {r[0]: r for r in list_maps(root)}
    _, display, water = rows.get(name, (name, name, False))
    if not (Path(root) / LEVEL_DIR / name).is_dir():
        raise KeyError(f"unknown map {name!r}")
    return MapDef(name=name, display_name=display, has_water=water,
                  sides={s: load_side(root, name, s) for s in SIDES})
