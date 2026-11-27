"""Runtime routes: distance along a route -> position.  [WS2]

Built from ``bloonsim.data.maps.RouteDef`` (ES §3.2):
* ``CPath::Setup`` builds per-node cumulative distances. Segment lengths are Euclidean ([RE-BLOONS] CONFIRMED,
  ``UnknownsConfig.path_lengths_euclidean``). Links flagged 0x4 (teleport) add zero length.
* ``CPath::Move`` places a bloon by linear interpolation between the two bracketing waypoints.
* Path length = the last cumulative value. A bloon leaks when ``distance >= length``.
* Underground: non-MOAB bloons on a link flagged underground (bit 2, CONFIRMED
  ``UnknownsConfig.link_flag_underground_bit``). [RE-BLOONS] CONFIRMED span (``CBloon::IsUnderground``
  @0x100173460, ``CPath::LocatePositionOnPath`` @0x10024040a): the entered node only, ``(cum[first], cum[last]]``
  (``UnknownsConfig.underground_span = "node_only"``); in the link gap the move flags carry 0x200, which cancels it.
Units are map units (= mask px). Everything is float32 (``cum`` is a float32 array).

Implementation notes (WS2):
* Segment lengths: ``sqrtf(dx*dx + dy*dy)`` with float32 rounding after each operation (MATHS::sqrtf goes through
  double and rounds to float). [RE-BLOONS] ``cum`` follows CPath::Setup exactly: per-node sequential float32
  cumulative plus the running offset R (see ``RuntimeRoute.from_def``). The engine's node points are
  ``f32(json) * CGlobalVariables+0x2c + side offset`` (JSONToNode @0x100234ce1, CSparseGraphHelper::Load
  @0x1002349b2); [merge] +0x2c is 1.0 (never written, ES §1.5), so only the side offset remains: the sim uses
  side-local map units, so float rounding may differ by an ulp (OPEN, dynamic).
* A link gap (end of node k -> start of node k+1) is a straight segment with Euclidean length, or zero length when
  the link has the teleport flag (``constants.LINK_FLAG_TELEPORT``).
* Interpolation: ``p = p0 + (p1 - p0) * ((d - cum0) / seg)`` in float32. Distances outside ``[0, length]`` clamp to
  the end points (a child placed before the start, or a bloon past the end that leaks next tick).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Sequence

import numpy as np

from bloonsim import core as _core
from bloonsim.constants import FIELD_ORIGIN, LINK_FLAG_TELEPORT
from bloonsim.data.maps import RouteDef

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.maps import PathNode

_F32 = np.float32


def closest_point_on_line(ax: float, ay: float, bx: float, by: float, px: float, py: float) -> tuple[float, float]:
    """``ClosestPointOnLine(a, b, p, clamp = true)`` @0x10085346c in float32 (fs.h ``closest_point_on_line``):
    ``u = (b - a) / |b - a|`` (divided by (1, 1) when the length is 0), ``proj = (p - a).u``; ``proj < 0`` -> a,
    ``proj <= |b - a|`` -> ``a + u * proj``, else b."""
    from bloonsim.f32 import f32

    ax, ay, bx, by, px, py = f32(ax), f32(ay), f32(bx), f32(by), f32(px), f32(py)
    dx, dy = f32(bx - ax), f32(by - ay)
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    ux, uy = (dx, dy) if ln == 0.0 else (f32(dx / ln), f32(dy / ln))
    proj = f32(f32(f32(px - ax) * ux) + f32(f32(py - ay) * uy))
    if proj < 0.0:
        return ax, ay
    if proj <= ln:
        return f32(ax + f32(ux * proj)), f32(ay + f32(uy * proj))
    return bx, by


def _seg_len(x0: float, y0: float, x1: float, y1: float) -> float:
    """float32 Euclidean length, rounding after every operation."""
    dx = _F32(_F32(x1) - _F32(x0))
    dy = _F32(_F32(y1) - _F32(y0))
    sq = _F32(_F32(dx * dx) + _F32(dy * dy))
    return float(_F32(math.sqrt(float(sq))))


@dataclass(slots=True)
class RuntimeRoute:
    """Polyline with cumulative lengths for O(log n) / vectorized lookup."""

    xs: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    ys: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    cum: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))  # cumulative length at each point
    length: float = 0.0
    underground: tuple[tuple[float, float], ...] = ()  # [start, end) distance intervals
    # [WS2] start node of the route (key in side_routes) and per-point node index (-1 = gap end point)
    start_node: int = -1
    #: [RE-BLOONS] True: intervals are ``(start, end]`` (the "node_only" span, CONFIRMED); False: ``[start, end)``
    underground_left_open: bool = False
    #: [ug-hold] the link gaps ``(last point of node k-1, first point of node k]`` (``CPath::Move`` @0x100240866 sets
    #: the move flag 0x200 there: located a4 node != a5 node), and per underground node ``(last point of node k-1,
    #: last point of node k]``: the distances whose located link (``LocatePositionOnPath`` a6, the link into node k)
    #: carries the underground bit, the gap before the node included
    gaps: tuple[tuple[float, float], ...] = ()
    underground_raw: tuple[tuple[float, float], ...] = ()
    #: [verify1] the points in world units (``f32(local + origin)``) and the field origin: lengths and interpolation
    #: run in world units like the game; positions are returned side-local (``f32(world - origin)``, exact)
    wxs: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    wys: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))
    ox: float = 0.0
    oy: float = 0.0

    @classmethod
    def from_def(cls, route: RouteDef, underground_bit: int, *, nodes: Sequence["PathNode"] | None = None,
                 underground_span: str = "link_gap_and_node",
                 origin: tuple[float, float] = (0.0, 0.0)) -> "RuntimeRoute":
        """Build the runtime polyline.

        With ``nodes`` (the side's ``PathNode`` list) the route is rebuilt node by node, so teleport links get zero
        length and underground links become distance intervals. Without it, ``route.points`` is used as one
        polyline (correct when no link carries the teleport or underground bit). ``origin``: the field's world
        origin (``constants.FIELD_ORIGIN``); segment lengths are measured between world points.
        """
        ox, oy = _F32(origin[0]), _F32(origin[1])

        def w(p: tuple[float, float]) -> tuple[float, float]:
            return float(_F32(_F32(p[0]) + ox)), float(_F32(_F32(p[1]) + oy))

        pts: list[tuple[float, float]] = []
        # (segment index range, entered via underground link) bookkeeping
        node_ranges: list[tuple[int, int, int]] = []  # (first point index, last point index, link flags entering)
        cum_l: list[float] = []
        if nodes is not None and route.nodes:
            # [RE-BLOONS] CONFIRMED game-exact cumulative distances (all float32):
            # * CSparseGraph::AddNode @0x1002335c3-0x10023360c: per-node cumulative, sequential from 0 with
            #   sqrtf(dx*dx + dy*dy) per segment;
            # * CSparseGraph::AddLink @0x100233755-0x1002337b1: link length = distance from the last point of the
            #   from-node to the first point of the to-node;
            # * CPath::Setup @0x100240d32: point value = f32(nodeCum + R); after node k,
            #   R = f32(f32(R + nodeLast_k) + linkLen), the link adding 0 (const @0x100b10aa0) when it has flag 0x4.
            r_acc = _F32(0.0)
            prev_last = _F32(0.0)
            for k, node_idx in enumerate(route.nodes):
                npts = [(float(x), float(y)) for x, y in nodes[node_idx].points]
                link_flags = route.link_flags[k - 1] if k > 0 else 0
                if pts and npts:
                    link_len = _F32(0.0) if (link_flags & LINK_FLAG_TELEPORT) else _F32(
                        _seg_len(*w(pts[-1]), *w(npts[0])))
                    r_acc = _F32(_F32(r_acc + _F32(prev_last)) + link_len)
                first = len(pts)
                node_cum = _F32(0.0)
                for i, p in enumerate(npts):
                    if i > 0:
                        node_cum = _F32(node_cum + _F32(_seg_len(*w(npts[i - 1]), *w(p))))
                    cum_l.append(float(_F32(node_cum + r_acc)))
                prev_last = node_cum
                pts.extend(npts)
                node_ranges.append((first, len(pts) - 1, link_flags))
        else:
            pts = [(float(x), float(y)) for x, y in route.points]
            if any(f & (LINK_FLAG_TELEPORT | underground_bit) for f in route.link_flags):
                raise ValueError("route has teleport/underground links: pass nodes= to RuntimeRoute.from_def")
            acc = _F32(0.0)
            for i, p in enumerate(pts):
                if i > 0:
                    acc = _F32(acc + _F32(_seg_len(*w(pts[i - 1]), *w(p))))
                cum_l.append(float(acc))
        n = len(pts)
        xs = np.array([p[0] for p in pts], dtype=np.float32)
        ys = np.array([p[1] for p in pts], dtype=np.float32)
        cum = np.array(cum_l, dtype=np.float32)
        length = float(cum[-1]) if n else 0.0
        ug: list[tuple[float, float]] = []
        gaps: list[tuple[float, float]] = []
        ug_raw: list[tuple[float, float]] = []
        left_open = underground_span == "node_only"
        for k, (first, last, flags) in enumerate(node_ranges):
            if k > 0 and cum[first] > cum[first - 1]:
                gaps.append((float(cum[first - 1]), float(cum[first])))
            if k > 0 and (flags & underground_bit) and cum[last] > cum[first - 1]:
                ug_raw.append((float(cum[first - 1]), float(cum[last])))
            if k > 0 and (flags & underground_bit):
                if underground_span == "link_gap_and_node":
                    lo = float(cum[first - 1])
                    hi = float(cum[last])
                elif underground_span == "node_only":
                    lo, hi = float(cum[first]), float(cum[last])
                elif underground_span == "link_gap_only":
                    lo, hi = float(cum[first - 1]), float(cum[first])
                else:
                    raise ValueError(f"unknown underground_span {underground_span!r}")
                if hi > lo:
                    ug.append((lo, hi))
        start = route.nodes[0] if route.nodes else -1
        wpts = [w(p) for p in pts]
        wxs = np.array([p[0] for p in wpts], dtype=np.float32)
        wys = np.array([p[1] for p in wpts], dtype=np.float32)
        return cls(xs=xs, ys=ys, cum=cum, length=length, underground=tuple(ug), start_node=start,
                   underground_left_open=left_open, wxs=wxs, wys=wys, ox=float(ox), oy=float(oy), gaps=tuple(gaps),
                   underground_raw=tuple(ug_raw))

    def position_at(self, distance: float) -> tuple[float, float]:
        if _core.PURE_FAST:  # [perf] ccore.cpp route_point: the same float32 interpolation for one distance
            x, y, _ug = _core.lib.route_point(_pack(self), 0, distance)
            return x, y
        x, y = self.positions_at(np.array([distance], dtype=np.float32))
        return float(x[0]), float(y[0])

    def point_at(self, distance: float) -> tuple[float, float, bool]:
        """[perf] ``(*position_at(d), underground_mask([d])[0])`` in one call."""
        if _core.PURE_FAST:
            return _core.lib.route_point(_pack(self), 0, distance)
        d = np.array([distance], dtype=np.float32)
        x, y = self.positions_at(d)
        return float(x[0]), float(y[0]), bool(self.underground_mask(d)[0])

    def positions_at(self, distances: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Vectorized ``CPath::Move`` (linear interpolation between the bracketing waypoints, float32)."""
        d = np.asarray(distances, dtype=np.float32)
        n = len(self.cum)
        if n == 0:
            return np.zeros_like(d), np.zeros_like(d)
        if n == 1:
            return np.full_like(d, self.xs[0]), np.full_like(d, self.ys[0])
        wx, wy, ox, oy = self._world()
        dc = np.minimum(np.maximum(d, _F32(0.0)), self.cum[-1])
        # segment k such that cum[k] <= d < cum[k+1] (last segment for d == length)
        k = np.searchsorted(self.cum, dc, side="right") - 1
        k = np.minimum(np.maximum(k, 0), n - 2)
        c0 = self.cum[k]
        seg = self.cum[k + 1] - c0
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(seg > 0, (dc - c0) / np.where(seg > 0, seg, _F32(1.0)), _F32(0.0)).astype(np.float32)
        x0, y0 = wx[k], wy[k]
        x1, y1 = wx[k + 1], wy[k + 1]
        x = (x0 + ((x1 - x0) * t).astype(np.float32)).astype(np.float32)
        y = (y0 + ((y1 - y0) * t).astype(np.float32)).astype(np.float32)
        if ox or oy:  # [verify1] world -> side-local (exact: subtracting the field origin)
            x = (x - ox).astype(np.float32)
            y = (y - oy).astype(np.float32)
        return x, y

    def _world(self) -> tuple[np.ndarray, np.ndarray, np.float32, np.float32]:
        """[verify1] World points and origin (the local points with origin 0 for routes built without one)."""
        if len(self.wxs) == len(self.xs) and len(self.wxs):
            return self.wxs, self.wys, _F32(self.ox), _F32(self.oy)
        return self.xs, self.ys, _F32(0.0), _F32(0.0)

    def c_arrays(self) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
        """[perf] The arrays and origin the C++ cores interpolate with (world points + field origin)."""
        wx, wy, ox, oy = self._world()
        return (np.ascontiguousarray(wx, dtype=np.float32), np.ascontiguousarray(wy, dtype=np.float32),
                (float(ox), float(oy)))

    def heading_at(self, distance: float) -> float:
        """Direction of travel in radians (MOAB rotation, UI)."""
        n = len(self.cum)
        if n < 2:
            return 0.0
        d = min(max(float(distance), 0.0), float(self.cum[-1]))
        k = int(np.searchsorted(self.cum, np.float32(d), side="right")) - 1
        k = min(max(k, 0), n - 2)
        # skip zero-length segments forward (teleports / duplicate points)
        j = k
        while j < n - 2 and self.cum[j + 1] == self.cum[j]:
            j += 1
        return math.atan2(float(self.ys[j + 1] - self.ys[j]), float(self.xs[j + 1] - self.xs[j]))

    def gap_at(self, distance: float) -> bool:
        """[ug-hold] Whether a distance lies in a link gap (:attr:`gaps`)."""
        return any(lo < distance <= hi for lo, hi in self.gaps)

    def raw_underground_at(self, distance: float) -> bool:
        """[ug-hold] Whether the located link at a distance carries the underground bit (:attr:`underground_raw`)."""
        return any(lo < distance <= hi for lo, hi in self.underground_raw)

    def underground_mask(self, distances: np.ndarray) -> np.ndarray:
        """[WS2] True where a distance lies inside an underground interval (``(start, end]`` when
        ``underground_left_open``, else ``[start, end)``)."""
        d = np.asarray(distances, dtype=np.float32)
        out = np.zeros(d.shape, dtype=np.bool_)
        for lo, hi in self.underground:
            if self.underground_left_open:
                out |= (d > np.float32(lo)) & (d <= np.float32(hi))
            else:
                out |= (d >= np.float32(lo)) & (d < np.float32(hi))
        return out


_PACK_CACHE: dict[int, tuple[RuntimeRoute, object]] = {}


def _pack(route: RuntimeRoute) -> object:
    """[perf] The C++ copy of one route (memoized; routes are immutable process-level memos)."""
    hit = _PACK_CACHE.get(id(route))
    if hit is not None and hit[0] is route:
        return hit[1]
    wx, wy, org = route.c_arrays()
    pack = _core.lib.make_routes([0], [wx], [wy], [np.ascontiguousarray(route.cum, dtype=np.float32)],
                                 [[(float(lo), float(hi)) for lo, hi in route.underground]],
                                 [bool(route.underground_left_open)], [org])
    _PACK_CACHE[id(route)] = (route, pack)
    return pack


#: process-level memo: (fingerprint, id(gd), map, side, bit, span) -> routes
_ROUTE_CACHE: dict[tuple[str, int, str, str, int, str], dict[int, RuntimeRoute]] = {}


def side_routes(gd: "GameData", map_name: str, side: str, underground_bit: int, *,
                underground_span: str = "link_gap_and_node") -> dict[int, RuntimeRoute]:
    """Runtime routes of one map side, keyed by **start node index**.

    ``BloonTable.route`` stores that start node, so routes are static data and are never copied into a
    ``MatchState``. Memoized per (gd.fingerprint, map, side, underground_bit) in a process-level cache.
    Routes are built for every spawn-flagged node and for the ``BloonSendPath`` node.
    """
    key = (gd.fingerprint, id(gd), map_name, side, underground_bit, underground_span)
    hit = _ROUTE_CACHE.get(key)
    if hit is not None:
        return hit
    msd = gd.map(map_name).sides[side]
    starts = list(msd.spawn_nodes)
    if msd.bloon_send_path not in starts:
        starts.append(msd.bloon_send_path)
    routes: dict[int, RuntimeRoute] = {}
    for node in sorted(starts):
        rd = msd.route_from(node)
        routes[node] = RuntimeRoute.from_def(rd, underground_bit, nodes=msd.nodes, underground_span=underground_span,
                                             origin=FIELD_ORIGIN.get(side, (0.0, 0.0)))
    _ROUTE_CACHE[key] = routes
    return routes


def route_length_lut(routes: dict[int, RuntimeRoute]) -> np.ndarray:
    """[WS2] float32 array indexed by start node -> route length (NaN for nodes without a route)."""
    size = (max(routes) + 1) if routes else 0
    lut = np.full(size, np.nan, dtype=np.float32)
    for node, r in routes.items():
        lut[node] = np.float32(r.length)
    return lut
