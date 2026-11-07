"""The asset store's lookups (sprites, damage bands, frames, map layers, fonts) on the dummy video driver.

Moved from tests/ws6/test_render.py when the pygame app was archived (the frame-rendering tests there drew the
archived Hud and dev observations: archive/pygame_app/tests/ws6/test_render.py).
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def assets(game_data_root, pg):
    from bloonsim.ui.assets import make_asset_store

    return make_asset_store(game_data_root)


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
