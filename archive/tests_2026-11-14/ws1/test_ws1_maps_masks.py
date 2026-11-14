"""WS1: maps, routes, masks and the placement test (WORK_BREAKDOWN §2 WS1 "Maps", "Placement")."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from bloonsim.constants import SIDE_HEIGHT, SIDE_WIDTH
from bloonsim.data.maps import PathLink, PathNode, build_route
from bloonsim.data.mask import decode_bytes, decode_mask, footprints_overlap, mask_allows

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def dm(game_data_root):
    """tools/decode_mask.py (the verified reference), pointed at the located game data."""
    spec = importlib.util.spec_from_file_location("_ws1_decode_mask_ref", REPO / "tools" / "decode_mask.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.JSON_DIR = str(game_data_root)
    mod.LEVEL_DIR = str(game_data_root / "LevelDefinitions")
    mod.TOWER_DIR = str(game_data_root / "TowerDefinitions")
    return mod


def test_map_list(gd):
    assert len(gd.map_list) == 66
    names = [m[0] for m in gd.map_list]
    assert len(set(names)) == 66 and "park" in names
    assert dict((m[0], (m[1], m[2])) for m in gd.map_list)["park"] == ("Park", True)


@pytest.mark.needs_game_data
def test_all_masks_decode(gd):
    n = 0
    for name, _, water in gd.map_list:
        m = gd.map(name)
        for side in ("left", "right"):
            mk = m.sides[side].mask
            assert (mk.width, mk.height) == (SIDE_WIDTH, SIDE_HEIGHT)
            assert mk.px.shape == (SIDE_HEIGHT, SIDE_WIDTH) and mk.px.dtype == np.uint8
            assert int(mk.px.max()) <= 0xF
            assert bool((mk.px & 4).any()) == water  # water bit agrees with tracklist (maps/_index.md)
            n += 1
    assert n == 132


def test_mask_decoder_rejects_bad_streams():
    hdr = np.array([2, 2], dtype="<u4").tobytes()
    ok = decode_bytes(hdr + bytes([2, 0x21]))
    assert ok.px.tolist() == [[1, 2], [1, 2]]
    with pytest.raises(ValueError):
        decode_bytes(hdr + bytes([1, 0x21]))  # truncated
    with pytest.raises(ValueError):
        decode_bytes(hdr + bytes([3, 0x21]))  # overrun
    with pytest.raises(ValueError):
        decode_bytes(hdr + bytes([2, 0x21, 1, 0]))  # trailing data


@pytest.mark.needs_game_data
def test_mask_matches_reference_decoder(gd, dm, game_data_root):
    for name in ("park", "hydro_dam", "shipwreck", "mine"):
        for side in ("left", "right"):
            ref = dm.decode(str(game_data_root / "LevelDefinitions" / name / f"{name}_{side}.mask"))
            ours = gd.map(name).sides[side].mask
            assert bytes(ours.px.ravel()) == bytes(ref.px)


@pytest.mark.conformance
def test_park_routes(gd):
    left = gd.map("park").sides["left"]
    assert left.spawn_nodes == (0, 1)
    assert left.bloon_send_path == 1
    nat = left.natural_routes_for_round(1, "first_spawn_flagged")
    assert len(nat) == 1 and nat[0].nodes == (0,)
    assert nat[0].length == pytest.approx(1044.7, abs=0.1)
    assert left.sent_route().length == pytest.approx(1046, abs=0.1)
    r = left.sent_route()
    assert len(r.cum) == len(r.points) and r.cum[0] == 0.0 and r.cum[-1] == r.length
    assert all(b >= a for a, b in zip(r.cum, r.cum[1:]))


@pytest.mark.conformance
def test_bloon_send_path_node_indices(gd):
    assert gd.map("interchange").sides["left"].bloon_send_path == 9
    assert gd.map("shapes").sides["left"].bloon_send_path == 6


def test_spawn_patterns(gd):
    shapes = gd.map("shapes").sides["left"]
    # raw pattern [[0, 1]] = indices into the spawn-flagged list -> nodes 0 and 3 (node 1 is not spawn-flagged)
    assert shapes.spawn_pattern == ((0, 1),)
    assert shapes.natural_spawn_nodes_for_round(5, "first_spawn_flagged") == (0, 3)
    assert not shapes.nodes[1].is_spawn
    assert gd.map("interchange").sides["left"].spawn_pattern is None  # "Modifiers": []
    with pytest.raises(ValueError):
        gd.map("park").sides["left"].natural_spawn_nodes_for_round(1, "no_such_policy")


def test_linked_routes(gd):
    inter = gd.map("interchange").sides["left"]
    r = inter.sent_route()
    assert r.nodes[0] == 9 and len(r.nodes) > 1 and len(r.link_flags) == len(r.nodes) - 1
    assert set(r.link_flags) <= {1, 3}
    assert r.node_start[0] == 0 and r.node_at(0.0) == 0 and r.node_at(r.length) == len(r.nodes) - 1
    assert r.length == pytest.approx(972.1, abs=0.1)  # research/maps/_index.md (polyline + link gaps)


def test_teleport_link_adds_zero_length():
    nodes = (PathNode(points=((0.0, 0.0), (10.0, 0.0)), flags=1), PathNode(points=((50.0, 0.0), (60.0, 0.0)), flags=0))
    walk = build_route(nodes, (PathLink(0, 1, 1),), 0)
    tele = build_route(nodes, (PathLink(0, 1, 4),), 0)
    assert walk.length == pytest.approx(60.0) and tele.length == pytest.approx(20.0)
    assert tele.cum == (0.0, 10.0, 10.0, 20.0)


@pytest.mark.conformance
def test_park_placement(gd):
    m = gd.map("park").sides["left"].mask
    assert mask_allows(m, gd.towers["MonkeyBuccaneer"].footprint(), 215, 170)
    assert not mask_allows(m, gd.towers["DartMonkey"].footprint(), 208, 20)
    assert mask_allows(m, gd.towers["RoadSpikes"].footprint(), 208, 20)


GRID_TOWERS = ("DartMonkey", "SuperMonkey", "MonkeyBuccaneer", "BananaFarm", "MonkeyAce", "RoadSpikes",
               "TrackPower_ExplodingMegaPineapples")


@pytest.mark.needs_game_data
@pytest.mark.parametrize("name", ["park", "hydro_dam", "shipwreck"])
def test_placement_matches_reference_on_4px_grid(gd, dm, name):
    side = gd.map(name).sides["left"]
    ref_mask = dm.decode(str(Path(gd.root) / "LevelDefinitions" / name / f"{name}_left.mask"))
    for tower in GRID_TOWERS:
        fp = gd.towers[tower].footprint()
        info = dm.tower_info(tower)
        bad = [(x, y) for y in range(0, SIDE_HEIGHT + 1, 4) for x in range(0, SIDE_WIDTH + 1, 4)
               if mask_allows(side.mask, fp, x, y) != dm.mask_allows(ref_mask, info, x, y)]
        assert bad == [], (tower, bad[:5])
        # off-grid points exercise the trunc / corner-coordinate rules
        bad = [(x, y) for y in np.arange(0.5, SIDE_HEIGHT, 7.75) for x in np.arange(-0.5, SIDE_WIDTH, 6.3)
               if mask_allows(side.mask, fp, float(x), float(y)) != dm.mask_allows(ref_mask, info, float(x), float(y))]
        assert bad == [], (tower, bad[:5])


def test_overlap_matches_reference(gd, dm):
    names = ("DartMonkey", "SuperMonkey", "BananaFarm", "MonkeyAce", "MonkeyEngineerSentry")
    offsets = [(0, 0), (15.9, 0), (16.0, 0), (20, 0), (24, 0), (19.95, 19.95), (30, 10), (41, 0), (0, 40)]
    for a in names:
        for b in names:
            for dx, dy in offsets:
                p_new, p_old = (100.0 + dx, 100.0 + dy), (100.0, 100.0)
                ours = footprints_overlap(gd.towers[a].footprint(), p_new, gd.towers[b].footprint(), p_old)
                ref = dm.overlaps(dm.tower_info(a), p_new, dm.tower_info(b), p_old)
                assert ours == ref, (a, b, dx, dy)
    dart = gd.towers["DartMonkey"].footprint()
    assert not footprints_overlap(dart, (116.0, 100.0), dart, (100.0, 100.0))  # 16.0 apart: touching allowed
    assert footprints_overlap(dart, (115.9, 100.0), dart, (100.0, 100.0))


def test_decode_mask_path(game_data_root):
    m = decode_mask(game_data_root / "LevelDefinitions" / "park" / "park_left.mask")
    assert m.at(208, 20) & 2  # path pixel
