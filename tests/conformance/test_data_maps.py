"""Maps, routes, masks and the mask placement rule: WORK_BREAKDOWN §2 WS1 "Maps", "Placement";
research/maps/_index.md, _schema.md, placement.md; tools/decode_mask.py (verified reference)."""

from __future__ import annotations

import importlib.util
import math
import sys

import pytest

from . import _oracle
from ._support import REPO
from .research_tables import MAPS

pytestmark = pytest.mark.conformance

MAP_NAMES = tuple(m[0] for m in MAPS)
FOOTPRINT_TOWERS = ("DartMonkey", "BananaFarm", "MonkeyBuccaneer", "RoadSpikes")


def _decode_mask_module():
    name = "ws8_decode_mask_reference"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / "decode_mask.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _ref_tower_info(raw, name: str) -> dict:
    d = raw(f"TowerDefinitions/{name}.tower")
    return {"in_water": bool(d.get("CanBePlacedInWater", False)), "on_land": bool(d.get("CanBePlacedOnLand", False)),
            "on_path": bool(d.get("CanBePlacedOnPath", False)), "anywhere": bool(d.get("CanBePlacedAnywhere", False)),
            "can_be_overlapped": bool(d.get("CanBeOverlapped", False)),
            "use_radius": bool(d.get("UseRadiusPlacement", False)), "radius": float(d.get("PlacementRadius", 0) or 0),
            "w": float(d.get("PlacementW", 0) or 0), "h": float(d.get("PlacementH", 0) or 0)}


def _footprint(gd, name: str):
    from bloonsim.data.mask import Footprint

    t = gd.towers[name]
    return Footprint(in_water=t.can_be_placed_in_water, on_land=t.can_be_placed_on_land,
                     on_path=t.can_be_placed_on_path, anywhere=t.can_be_placed_anywhere,
                     can_be_overlapped=t.can_be_overlapped, use_radius=t.use_radius_placement,
                     radius=t.placement_radius, w=t.placement_w, h=t.placement_h)


def _raw_route(raw, m: str, side: str, start: int) -> tuple[list, float]:
    p = raw(f"LevelDefinitions/{m}/{m}_{side}.path")
    nodes, links = p["Nodes"], {lk["Start"]: lk for lk in p.get("Links", [])}
    pts: list = []
    length = 0.0
    node = start
    seen = set()
    while node is not None and node not in seen:
        seen.add(node)
        np_ = [tuple(x) for x in nodes[node]["Points"]]
        if pts:
            length += math.dist(pts[-1], np_[0])
        length += _oracle.euclid(np_)
        pts += np_
        node = links[node]["End"] if node in links else None
    return pts, length


# ---------------------------------------------------------------------------------------------------------------
# research vs raw data
# ---------------------------------------------------------------------------------------------------------------


def test_raw_tracklist(raw):
    tracks = raw("tracklist.json")["Tracks"]
    assert len(tracks) == 66
    assert [t[1] for t in tracks] != []
    assert {t[1] for t in tracks} == set(MAP_NAMES)
    by = {t[1]: t for t in tracks}
    for name, display, *_rest, water in MAPS:
        assert by[name][2] == display and by[name][5] is water


@pytest.mark.parametrize("row", MAPS, ids=MAP_NAMES)
def test_raw_route_lengths_match_research(raw, row):
    name, _display, n_nat, nat_lengths, sent_len, send_node, _water = row
    mp = raw(f"LevelDefinitions/{name}/{name}_left.map")
    path = raw(f"LevelDefinitions/{name}/{name}_left.path")
    spawn = [i for i, n in enumerate(path["Nodes"]) if n["Flags"] & 1]
    if send_node is not None:
        assert mp["BloonSendPath"] == send_node
    _, sent = _raw_route(raw, name, "left", mp["BloonSendPath"])
    assert sent == pytest.approx(sent_len, abs=0.1)
    if n_nat == 1 and not mp.get("Modifiers"):
        _, nat = _raw_route(raw, name, "left", spawn[0])
        assert nat == pytest.approx(nat_lengths[0], abs=0.1)


@pytest.mark.needs_game_data
def test_reference_decoder_decodes_all_masks(game_data_root):
    dm = _decode_mask_module()
    n = 0
    for m in MAP_NAMES:
        for side in ("left", "right"):
            mask = dm.decode(game_data_root / "LevelDefinitions" / m / f"{m}_{side}.mask")
            assert (mask.w, mask.h) == (240, 320)
            n += 1
    assert n == 132


# ---------------------------------------------------------------------------------------------------------------
# WS1: maps
# ---------------------------------------------------------------------------------------------------------------


def test_map_list(gd):
    assert len(gd.map_list) == 66
    assert {r[0] for r in gd.map_list} == set(MAP_NAMES)


def test_all_masks_decode_like_the_reference(gd, game_data_root):
    import numpy as np

    dm = _decode_mask_module()
    for m in MAP_NAMES:
        md = gd.map(m)
        for side in ("left", "right"):
            mask = md.sides[side].mask
            assert (mask.width, mask.height) == (240, 320)
            ref = dm.decode(game_data_root / "LevelDefinitions" / m / f"{m}_{side}.mask")
            assert np.array_equal(np.asarray(mask.px, dtype=np.uint8).reshape(320, 240),
                                  np.frombuffer(bytes(ref.px), dtype=np.uint8).reshape(320, 240)), (m, side)


def test_park_left(gd):
    s = gd.map("park").sides["left"]
    assert tuple(s.spawn_nodes) == (0, 1)
    assert s.bloon_send_path == 1
    assert s.route_from(0).length == pytest.approx(1044.7, abs=0.1)
    assert s.sent_route().length == pytest.approx(1046.0, abs=0.1)
    nat = s.natural_routes_for_round(1, "first_spawn_flagged")
    assert [r.nodes[0] for r in nat] == [0]


@pytest.mark.parametrize("name,node", [("interchange", 9), ("shapes", 6), ("park", 1), ("off_piste", 0)])
def test_bloon_send_path(gd, name, node):
    assert gd.map(name).sides["left"].bloon_send_path == node


@pytest.mark.parametrize("row", MAPS, ids=MAP_NAMES)
def test_map_matches_research(gd, row):
    name, display, n_nat, nat_lengths, sent_len, send_node, water = row
    md = gd.map(name)
    assert (md.display_name, md.has_water) == (display, water)
    s = md.sides["left"]
    assert s.sent_route().length == pytest.approx(sent_len, abs=0.1)
    if send_node is not None:
        assert s.bloon_send_path == send_node
    if n_nat == 1 and s.spawn_pattern is None:
        nat = s.natural_routes_for_round(1, "first_spawn_flagged")
        assert nat[0].length == pytest.approx(nat_lengths[0], abs=0.1)


def test_link_teleport_flag_constant():
    from bloonsim.constants import LINK_FLAG_TELEPORT

    assert LINK_FLAG_TELEPORT == 0x4


# ---------------------------------------------------------------------------------------------------------------
# WS1: mask placement rule (park left examples + agreement with tools/decode_mask.py)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tower,x,y,ok", [("MonkeyBuccaneer", 215, 170, True), ("DartMonkey", 208, 20, False),
                                          ("RoadSpikes", 208, 20, True)])
def test_park_left_placement_examples(gd, tower, x, y, ok):
    from bloonsim.data.mask import mask_allows

    assert mask_allows(gd.map("park").sides["left"].mask, _footprint(gd, tower), x, y) is ok


def _grid_agreement(gd, raw, game_data_root, maps, sides, step):
    from bloonsim.data.mask import mask_allows

    dm = _decode_mask_module()
    bad = []
    for m in maps:
        for side in sides:
            mask = gd.map(m).sides[side].mask
            ref = dm.decode(game_data_root / "LevelDefinitions" / m / f"{m}_{side}.mask")
            for tower in FOOTPRINT_TOWERS[:3] if step < 8 else FOOTPRINT_TOWERS:
                fp, info = _footprint(gd, tower), _ref_tower_info(raw, tower)
                for y in range(0, 320, step):
                    for x in range(0, 240, step):
                        if mask_allows(mask, fp, float(x), float(y)) != dm.mask_allows(ref, info, float(x), float(y)):
                            bad.append((m, side, tower, x, y))
    return bad


def test_placement_agrees_with_reference_left(gd, raw, game_data_root):
    assert _grid_agreement(gd, raw, game_data_root, ("park", "hydro_dam", "shipwreck"), ("left",), 4) == []


@pytest.mark.slow
def test_placement_agrees_with_reference_both_sides(gd, raw, game_data_root):
    assert _grid_agreement(gd, raw, game_data_root, ("park", "hydro_dam", "shipwreck"), ("left", "right"), 4) == []
    assert _grid_agreement(gd, raw, game_data_root, MAP_NAMES, ("left", "right"), 16) == []


def test_overlap_rule(gd):
    """placement.md §4 (CircleToCircleHitTest): circles may touch; only the EXISTING tower's CanBeOverlapped
    matters."""
    from bloonsim.data.mask import footprints_overlap

    dart = _footprint(gd, "DartMonkey")
    assert not footprints_overlap(dart, (100.0, 100.0), dart, (116.0, 100.0))
    assert footprints_overlap(dart, (100.0, 100.0), dart, (115.9, 100.0))
