"""Rendering with SDL_VIDEODRIVER=dummy: one frame for every map, art and shape fallback, asset lookups."""

from __future__ import annotations

import pytest
from ws6_helpers import bloon, make_obs, pickup, tower

from bloonsim.ui.assets import AssetStore
from bloonsim.ui.dev import sample_observation
from bloonsim.ui.hud import Hud, UiState
from bloonsim.ui.render import Layout, Renderer


def _frame(pg, assets, catalog, map_name, obs, ui=None):
    lay = Layout()
    canvas = pg.Surface(lay.size)
    ui = ui or UiState(selected_tower=None)
    Renderer(canvas, assets, lay.transform(), catalog=catalog, map_name=map_name, layout=lay).draw(obs, ui)
    hud = Hud(assets, catalog, lay)
    hud.observe(obs, ui)
    hud.draw(canvas, obs, ui)
    return canvas


def _distinct_colours(pg, surf, rect, step=23):
    x0, y0, w, h = rect
    return len({tuple(surf.get_at((x, y)))[:3] for x in range(x0, x0 + w, step) for y in range(y0, y0 + h, step)})


def test_one_frame_for_every_map(pg, assets, catalog):
    maps = catalog.map_names()
    assert len(maps) == 66
    lay = Layout()
    for m in maps:
        obs = sample_observation(catalog, m)
        canvas = _frame(pg, assets, catalog, m, obs)
        assert canvas.get_size() == lay.size
        for side in ("left", "right"):
            assert _distinct_colours(pg, canvas, lay.field_rect(side)) > 8, (m, side)


def test_shape_fallback_without_art(pg, catalog):
    bare = AssetStore(json_root=None, textures_root=None)
    lay = Layout()
    for m in ("park", "hydro_dam", "interchange"):
        obs = sample_observation(catalog, m)
        canvas = _frame(pg, bare, catalog, m, obs)
        assert _distinct_colours(pg, canvas, lay.field_rect("left")) > 3


def test_rich_scene_renders(pg, assets, catalog, tmp_path):
    towers = [tower(1, "DartMonkey", 130, 160, p1=4, p2=2), tower(2, "BananaFarm", 210, 260, p2=3, targeting=None),
              tower(3, "TackTower", 78, 150, p1=2)]
    bloons = [bloon(10 + i, t, 60 + 8 * i, 40 + 18 * i, camo=i % 3 == 1, regrow=i % 3 == 2, health=h)
              for i, (t, h) in enumerate([("Red", 1), ("Ceramic", 5), ("Ceramic", 9), ("MOAB", 39), ("BFB", 700),
                                          ("ZOMG", 2000), ("Rainbow", 1), ("Zebra", 1), ("Lead", 1)])]
    obs = make_obs(catalog, cash=12345, towers=towers, opp_towers=towers, bloons=bloons,
                   pickups=[pickup(50, 150, 200)])
    ui = UiState(selected_tower=1, hover=("left", 150.0, 120.0), placing="TackTower", mouse=(400, 300))
    canvas = _frame(pg, assets, catalog, "park", obs, ui)
    pg.image.save(canvas, str(tmp_path / "rich.png"))
    assert (tmp_path / "rich.png").stat().st_size > 10000


def test_game_over_overlay(pg, assets, catalog):
    obs = make_obs(catalog, match_over=True)
    _frame(pg, assets, catalog, "park", obs)


def test_asset_lookups(pg, assets):
    if not assets.available:
        pytest.skip("assets_local/ not extracted")
    for t in ("DartMonkey", "BananaFarm", "TackTower", "MonkeyVillage", "Bloonchipper"):
        for p1, p2 in ((0, 0), (4, 2), (2, 4)):
            assert assets.tower_sprite(t, p1, p2) is not None, (t, p1, p2)
    # damage bands: largest threshold <= (int)health, else the smallest (assets.md §3.2)
    assert assets.damage_stage("Ceramic", 10) == 0 and assets.damage_stage("Ceramic", 5) == 2
    assert assets.damage_stage("Ceramic", 0.5) == 4
    assert assets.damage_stage("MOAB", 200) == 0 and assets.damage_stage("MOAB", 39) == 3
    assert assets.damage_stage("Red", 1) == 0 and assets.damage_stage("MOAB", None) == 0
    for t in ("Red", "Pink", "Lead", "Zebra", "Rainbow", "Ceramic"):
        for camo in (False, True):
            for regrow in (False, True):
                assert assets.bloon_sprite(t, camo, regrow) is not None
    assert assets.bloon_sprite("ZOMG", False, False, 3) is not None
    assert assets.bloon_scale("Red") == pytest.approx(0.8)
    assert assets.frame("bananas") is not None and assets.frame("icon_tower_boost") is not None
    assert assets.map_layers("park", "left") is not None and assets.map_layers("airfield", "left") is None
    font = assets.font("oetztype_22_black_stroke")
    assert font.render("Round 12 $1,234").get_width() > 50
