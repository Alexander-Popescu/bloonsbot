"""The bots' cursor model and click overlay (FEATURE_QUEUE §1, simulator part): the action -> click point resolver
on the app's Hud, and the overlay drawn on a bot game (dummy video driver).

[archived at bbeff39a] The two tests of tests/ui/test_ui_cursor.py that need the archived pygame app
(``ui.hud.Hud``, ``ui.botgame.bot_match``), verbatim. The cursor-model tests stay in tests/ui/test_ui_cursor.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.match.actions import ActivatePower, HostStartRound, PlaceTower, SellTower, SendBloons, UpgradeTower


def test_resolver_points(pg):
    from bloonsim.ui.hud import Hud
    from bloonsim.ui.overlay import TargetResolver

    hud = Hud()
    r = TargetResolver(hud)
    tr = hud.transform
    assert r.point(PlaceTower("DartMonkey", 10.0, 20.0), "right") == tr.to_screen_f("right", 10.0, 20.0)
    assert r.point(UpgradeTower(5, 0), "left", towers={5: (30.0, 40.0)}) == tr.to_screen_f("left", 30.0, 40.0)
    assert r.point(SellTower(9), "left", towers={}) == r.field_centre("left")  # unknown tower: the field
    assert r.point(ActivatePower("TrackPower_RedHotSpikes", x=5.0, y=6.0), "left") == tr.to_screen_f("left", 5.0, 6.0)
    p0 = r.point(ActivatePower("TowerPower_Boost"), "left", powers=("TowerPower_Boost", "BloonPower_Boost"))
    p1 = r.point(ActivatePower("BloonPower_Boost"), "left", powers=("TowerPower_Boost", "BloonPower_Boost"))
    assert p0[0] == p1[0] and p1[1] - p0[1] == 74  # hud.Hud.buttons: one power button per 74 px
    obs = SimpleNamespace(send_menu=[SimpleNamespace(bloonset="RedGroup1"), SimpleNamespace(bloonset="BlueGroup1")])
    cells = dict(hud._send_cells(obs))
    x, y, w, h = cells["BlueGroup1"]
    assert r.point(SendBloons("BlueGroup1"), "left", obs=obs) == (x + w / 2.0, y + h / 2.0)
    assert r.point(HostStartRound(2), "left") is None


@pytest.mark.needs_game_data
def test_overlay_on_a_bot_game(pg, gd):
    """The overlay follows a short inline bot game: both cursors get the bots' clicks, the drawing runs."""
    from bloonsim.ui.botgame import bot_match
    from bloonsim.ui.hud import Hud, UiState
    from bloonsim.ui.overlay import CursorOverlay

    d = bot_match(gd, opponent="scripted", workers=0, threaded=False)
    surf = pg.Surface((1388, 790))
    app = SimpleNamespace(driver=d, hud=Hud(), ui=UiState())
    ov = CursorOverlay((0, 1))
    try:
        for _ in range(80):  # 20 s: the root's first farm lands when its schedule affords it (~t720)
            d.advance(15)
            ov.draw(surf, app)
        assert d.error is None
        clicks = {p: list(m.clicks) for p, m in ov.models.items()}
        assert clicks[0] and clicks[1]
        labels = {c.label for cs in clicks.values() for c in cs}
        assert "place" in labels
        # a placement click lands on the tower's field point
        place = next(c for c in clicks[0] if c.label == "place")
        side = d.map_side(0)
        x0, y0, w, h = ov.resolver.geo.field_rect(side)
        assert x0 <= place.x <= x0 + w and y0 <= place.y <= y0 + h
        assert ov.key("c", app) and not ov.visible
        ov.draw(surf, app)  # hidden: still follows the actions
    finally:
        d.close()
