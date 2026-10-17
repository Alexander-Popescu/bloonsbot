"""Tower-to-tower placement overlap: Collide(AABoundingBox2D, BoundingCircle2D) is not the clamp test.  [VERIFY]

Binary (``CTowerManager::DoesTowerOverlap`` @0x10016cfa6, ES §5.3): a radius tower against a rect tower goes through
``Collide(AABoundingBox2D const*, BoundingCircle2D const*)`` @0x100852933 with the rect tower's
``GetPlacementRect`` @0x1002b3f3c box and ``BoundingCircle2D(GetX, GetY, PlacementRadius)``. That test returns false
when the centre distance exceeds ``max(W, H)/2 + r`` (the half of the longer side, not the half-diagonal), true when
it is below ``min(W, H)/2 + r``, else whether one of the four edges crosses the circle
(``LineCircleIntersection`` @0x100852bab as a segment). A circle off a box corner is therefore never blocked.

Real trace ``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace``: four placements the clamp test rejected and the
game accepted (world positions from the trace).
"""

from __future__ import annotations

import pytest

from bloonsim.data.mask import (Footprint, aabb_circle_collide, footprints_overlap, overlap_grid, placement_aabb,
                                segment_circle_intersects)
from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"
# (sim tick of the PlaceTower, slot, new tower type, real id of the tower it was rejected against)
CASES = [(1892, 0, "BananaFarm", 803), (2826, 0, "BananaFarm", 803), (4171, 0, "HeliPilot", 806),
         (27423, 1, "SuperMonkey", 927)]


def _fp(radius=0.0, w=0.0, h=0.0, use_radius=False, can_be_overlapped=False):
    return Footprint(in_water=False, on_land=True, on_path=False, anywhere=False,
                     can_be_overlapped=can_be_overlapped, use_radius=use_radius, radius=radius, w=w, h=h)


FARM = _fp(radius=20.0, w=39.9, h=39.9)
HELI = _fp(w=38.0, h=38.0)
FARMER = _fp(radius=10.0, use_radius=True)
SUPER = _fp(radius=12.0, w=20.0, h=20.0, use_radius=True)
DART = _fp(radius=8.0, use_radius=True)


def _clamp_overlap(box, c, r):
    """The old (wrong) rule: nearest box point closer than r."""
    nx = min(max(c[0], box[0]), box[1])
    ny = min(max(c[1], box[2]), box[3])
    return (c[0] - nx) ** 2 + (c[1] - ny) ** 2 < r * r


# ---------------------------------------------------------------------------------------------- unit: each pair

def test_circle_circle_touching_allowed():
    assert not footprints_overlap(DART, (116.0, 100.0), DART, (100.0, 100.0))
    assert footprints_overlap(DART, (115.9, 100.0), DART, (100.0, 100.0))
    assert not footprints_overlap(SUPER, (100.0, 124.0), FARMER, (100.0, 102.0))
    assert footprints_overlap(SUPER, (100.0, 123.9), FARMER, (100.0, 102.0))


def test_rect_rect_strict_on_both_axes():
    assert not footprints_overlap(HELI, (138.0, 100.0), HELI, (100.0, 100.0))  # edges touch
    assert footprints_overlap(HELI, (137.9, 100.0), HELI, (100.0, 100.0))
    assert not footprints_overlap(HELI, (130.0, 138.0), HELI, (100.0, 100.0))
    assert footprints_overlap(HELI, (130.0, 137.5), HELI, (100.0, 100.0))


def test_square_box_is_a_centre_distance_test():
    """A square box (W == H: farms, Heli) blocks a circle iff the centre distance is < W/2 + r: off a corner the
    circle may reach into the box's bounding square. HELI 38x38 at (100, 100) = [81, 119]^2, r = 10: limit 29."""
    box = placement_aabb(HELI, 100.0, 100.0)
    assert box == (81.0, 119.0, 81.0, 119.0)
    c = (121.0, 121.0)  # 29.70 from the centre, 2.83 from the corner (119, 119)
    assert _clamp_overlap(box, c, 10.0)
    assert not aabb_circle_collide(box, c, 10.0)
    assert not footprints_overlap(FARMER, c, HELI, (100.0, 100.0))
    assert not footprints_overlap(HELI, (100.0, 100.0), FARMER, c)
    assert footprints_overlap(FARMER, (120.0, 120.0), HELI, (100.0, 100.0))  # 28.28 < 29
    assert aabb_circle_collide(box, (100.0, 100.0), 10.0)
    assert aabb_circle_collide(box, (128.9, 100.0), 10.0)
    # d == 29 exactly: neither early test decides; the right edge is tangent (disc 0, t = 0.5): overlap
    assert aabb_circle_collide(box, (129.0, 100.0), 10.0)
    assert not aabb_circle_collide(box, (129.01, 100.0), 10.0)


def test_rect_circle_edge_zone():
    """A non-square box (40 x 20, a power's footprint) at (100, 100) = [80, 120] x [90, 110], r = 10: d > 30 is
    clear, d < 20 blocked, in between the edges decide."""
    box = placement_aabb(_fp(w=40.0, h=20.0), 100.0, 100.0)
    assert box == (80.0, 120.0, 90.0, 110.0)
    assert aabb_circle_collide(box, (100.0, 119.5), 10.0)  # d 19.5 < 20
    assert not aabb_circle_collide(box, (100.0, 121.0), 10.0)  # d 21: bottom edge 11 away
    assert aabb_circle_collide(box, (115.0, 119.0), 10.0)  # d 24.2: crosses the bottom edge
    assert aabb_circle_collide(box, (125.0, 112.0), 10.0)  # d 27.7: crosses the right edge
    assert _clamp_overlap(box, (127.0, 115.0), 10.0)  # 8.6 from the corner (120, 110) ...
    assert not aabb_circle_collide(box, (127.0, 115.0), 10.0)  # ... but d 30.89 > 30


def test_segment_circle_roots():
    assert segment_circle_intersects((0.0, 0.0), (10.0, 0.0), (5.0, 3.0), 4.0)  # crosses
    assert not segment_circle_intersects((0.0, 0.0), (10.0, 0.0), (5.0, 5.0), 4.0)  # misses the line
    assert not segment_circle_intersects((0.0, 0.0), (10.0, 0.0), (5.0, 0.0), 20.0)  # segment inside the circle
    assert segment_circle_intersects((0.0, 0.0), (10.0, 0.0), (12.0, 0.0), 3.0)  # one root at t = 0.9
    assert not segment_circle_intersects((3.0, 3.0), (3.0, 3.0), (3.0, 3.0), 5.0)  # degenerate: NaN roots


def test_can_be_overlapped_only_for_the_existing_tower():
    sentry = _fp(radius=8.0, use_radius=True, can_be_overlapped=True)
    assert not footprints_overlap(DART, (100.0, 100.0), sentry, (100.0, 100.0))
    assert footprints_overlap(sentry, (100.0, 100.0), DART, (100.0, 100.0))


@pytest.mark.parametrize("a,b", [(FARMER, HELI), (HELI, FARMER), (SUPER, FARM), (FARM, SUPER), (FARM, HELI),
                                 (DART, SUPER)])
def test_overlap_grid_matches_scalar_near_the_tower(a, b):
    import numpy as np

    xs = np.arange(60.0, 140.0, 0.37)
    X, Y = np.meshgrid(xs, np.arange(60.0, 140.0, 0.41))
    for origin in ((0.0, 0.0), (256.0, 0.0)):
        got = overlap_grid(X, Y, a, b, (100.0, 100.0), origin)
        want = np.array([[footprints_overlap(a, (float(x), float(y)), b, (100.0, 100.0), origin)
                          for x, y in zip(rx, ry)] for rx, ry in zip(X, Y)])
        assert (got == want).all()


# ---------------------------------------------------------------------------------------------- real trace

@pytest.fixture(scope="module")
def cases(game_data_root):
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine.placement import footprint_of
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(require_trace(trace_path(TRACE)))
    gd = load_game_data(game_data_root)
    nm = Names.of_trace(tr)
    out = []
    for slot in (0, 1):
        want = [c for c in CASES if c[1] == slot]
        prev, wi = None, 0
        for fr in tr.frames(slot):
            if fr.slot != slot:
                continue
            if wi >= len(want):
                break
            t, _, typ, blocker = want[wi]
            if fr.tick >= t - 3 and prev is not None:
                pids = {tw["id"] for tw in prev.towers if not tw["removed"]}
                new = [tw for tw in fr.towers if not tw["removed"] and tw["id"] not in pids
                       and nm.tower(tw["type"]) == typ]
                if new:
                    own = [(nm.tower(tw["type"]), tw["id"], (tw["x"], tw["y"])) for tw in prev.towers
                           if not tw["removed"]]
                    out.append((t, typ, footprint_of(gd, typ), (new[0]["x"], new[0]["y"]), blocker,
                                [(n, i, footprint_of(gd, n), p) for n, i, p in own]))
                    wi += 1
            prev = fr
    assert [c[0] for c in out] == [c[0] for c in CASES]
    return out


def test_trace_placements_do_not_overlap(cases):
    """Every recorded placement is clear of every tower already on its field (world positions)."""
    for t, typ, fp, p, _blocker, own in cases:
        for name, tid, ofp, op in own:
            assert not footprints_overlap(fp, p, ofp, op), (t, typ, name, tid)


def test_trace_placements_the_clamp_test_rejected(cases):
    """The tower each one was wrongly rejected against: the clamp distance is below r, the binary rule allows it."""
    for t, typ, fp, p, blocker, own in cases:
        name, _tid, ofp, op = next(o for o in own if o[1] == blocker)
        if fp.use_radius:
            box, c, r = placement_aabb(ofp, *op), p, fp.radius
        else:
            box, c, r = placement_aabb(fp, *p), op, ofp.radius
        assert _clamp_overlap(box, c, r), (t, name)
        assert not aabb_circle_collide(box, c, r), (t, name)


def test_trace_placements_side_local(cases):
    """Same verdicts from side-local positions plus the field origin (what engine.placement passes)."""
    from bloonsim import constants as C

    for t, typ, fp, p, _blocker, own in cases:
        o = C.FIELD_ORIGIN["right" if p[0] >= 256.0 else "left"]
        for name, tid, ofp, op in own:
            assert not footprints_overlap(fp, (p[0] - o[0], p[1]), ofp, (op[0] - o[0], op[1]), o), (t, name, tid)
