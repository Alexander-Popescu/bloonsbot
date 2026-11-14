"""WS2: runtime routes (ES §3.2)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from bloonsim.data.maps import PathNode, RouteDef
from bloonsim.engine.paths import RuntimeRoute, route_length_lut, side_routes

pytestmark = pytest.mark.needs_game_data


@pytest.mark.conformance
def test_park_left_route_lengths(wgd):
    routes = side_routes(wgd, "park", "left", 2)
    assert sorted(routes) == [0, 1]
    assert routes[0].length == pytest.approx(1044.7, abs=0.1)  # natural (research/maps/park.md)
    assert routes[1].length == pytest.approx(1046.0, abs=0.1)  # sent (BloonSendPath 1)
    assert routes[0].cum.dtype == np.float32
    assert routes[0].underground == ()


@pytest.mark.conformance
@pytest.mark.parametrize("name,natural,sent", [("mine", 1581.5, 1497.8), ("interchange", 972.1, 972.1),
                                               ("off_piste", 454.4, 925.5)])
def test_linked_route_lengths_match_research(wgd, name, natural, sent):
    """Natural route = first spawn-flagged node (no pattern); sent route = BloonSendPath (research/maps/_index.md)."""
    msd = wgd.map(name).sides["left"]
    routes = side_routes(wgd, name, "left", 2)
    assert routes[msd.spawn_nodes[0]].length == pytest.approx(natural, abs=0.2)
    assert routes[msd.bloon_send_path].length == pytest.approx(sent, abs=0.2)


def test_underground_intervals_on_tunnel_maps(wgd):
    routes = side_routes(wgd, "mine", "left", 2)
    ug = routes[0].underground
    assert ug, "mine has Flags=3 links (tunnels)"
    for lo, hi in ug:
        assert 0 <= lo < hi <= routes[0].length


def test_position_interpolation_and_ends(wgd):
    r = side_routes(wgd, "park", "left", 2)[0]
    assert r.position_at(0.0) == (208.0, -47.0)
    assert r.position_at(r.length) == pytest.approx((152.0, 368.0))
    assert r.position_at(r.length + 50) == pytest.approx((152.0, 368.0))  # clamped
    assert r.position_at(-5.0) == (208.0, -47.0)
    # first segment (208,-47) -> (207,68): halfway
    seg = math.dist((208, -47), (207, 68))
    x, y = r.position_at(seg / 2)
    assert x == pytest.approx(207.5, abs=1e-3) and y == pytest.approx(10.5, abs=1e-3)
    d = np.array([0.0, 10.0, 500.5, r.length], dtype=np.float32)
    xs, ys = r.positions_at(d)
    assert xs.dtype == np.float32
    for i in range(len(d)):
        assert (xs[i], ys[i]) == pytest.approx(r.position_at(float(d[i])))
    # heading of the first segment: almost straight down (+y)
    assert r.heading_at(1.0) == pytest.approx(math.atan2(115, -1))


def test_teleport_link_adds_zero_length_and_underground_span():
    nodes = [PathNode(points=((0.0, 0.0), (10.0, 0.0)), flags=1),
             PathNode(points=((20.0, 0.0), (30.0, 0.0)), flags=0),
             PathNode(points=((30.0, 10.0), (30.0, 20.0)), flags=0)]
    rd = RouteDef(nodes=(0, 1, 2), link_flags=(0x4 | 1, 3), points=(), length=0.0)
    r = RuntimeRoute.from_def(rd, 2, nodes=nodes)
    # node0 10 + teleport gap 0 + node1 10 + gap 10 + node2 10
    assert r.length == pytest.approx(40.0)
    assert r.underground == ((20.0, 40.0),)  # gap before node 2 plus node 2 ("link_gap_and_node")
    assert RuntimeRoute.from_def(rd, 2, nodes=nodes, underground_span="node_only").underground == ((30.0, 40.0),)
    assert list(r.underground_mask(np.array([19.9, 20.0, 39.9, 40.0], dtype=np.float32))) == [False, True, True,
                                                                                           False]
    # teleport: distance 10 sits at the end of node 0 / start of node 1 (zero-length gap)
    assert r.position_at(10.0) in ((10.0, 0.0), (20.0, 0.0))
    assert r.position_at(15.0) == pytest.approx((25.0, 0.0))


def test_route_length_lut(wgd):
    routes = side_routes(wgd, "park", "left", 2)
    lut = route_length_lut(routes)
    assert lut.dtype == np.float32 and lut[1] == np.float32(routes[1].length)
