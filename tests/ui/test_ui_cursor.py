"""The bots' cursor model and click overlay (FEATURE_QUEUE §1, simulator part): pure-Python model tests, the
action -> click point resolver, and the overlay drawn on a bot game (dummy video driver)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.match.actions import (ActivatePower, CollectAt, HostStartRound, PlaceTower, SellTower, SendBloons,
                                    SetAimPoint, SetCursor, SetTargeting, UpgradeTower)
from bloonsim.ui.overlay import CURSOR_SPEED, CursorModel, action_detail, action_label


def test_labels_cover_the_queue_list():
    assert action_label(PlaceTower("DartMonkey", 1, 2)) == "place"
    assert action_label(UpgradeTower(3, 1)) == "upgrade"
    assert action_label(SellTower(3)) == "sell"
    assert action_label(SetTargeting(3, "Last")) == "target"
    assert action_label(SendBloons("RedGroup1")) == "send"
    assert action_label(ActivatePower("TowerPower_Boost")) == "power"
    assert action_label(CollectAt(1, 1)) == "collect"
    assert action_label(SetAimPoint(3, 1, 1)) == "aim"
    assert action_label(SetCursor(1, 1)) == "move"
    assert action_label(HostStartRound(3)) is None  # a mirror message, not a mouse action
    assert action_detail(UpgradeTower(7, 1)) == "#7 path 2"
    assert action_detail(SendBloons("PinkGroup1", camo=True)) == "PinkGroup1 camo"
    assert action_detail(ActivatePower("BloonPower_Boost")) == "Bloon Boost"


def test_cursor_travels_at_speed_and_clicks_on_arrival():
    m = CursorModel(x=0.0, y=0.0, speed=1500.0, dwell_s=0.0)
    m.push(1.0, (300.0, 400.0), "place", "DartMonkey")  # 500 px away: 1/3 s of travel
    m.update(0.5)  # not seen before it was due: the cursor leaves early to land at t = 1.0
    assert m.pos == (0.0, 0.0)
    m.update(1.0 - 500.0 / 1500.0 + 0.1)
    assert 0.0 < m.x < 300.0 and abs(m.y / m.x - 4.0 / 3.0) < 1e-9  # in flight on the straight line
    m.update(1.0)
    assert m.pos == (300.0, 400.0)
    assert len(m.clicks) == 1
    c = m.clicks[0]
    assert c.label == "place" and abs(c.t - 1.0) < 1e-9 and c.late_s < 1e-9 and not c.jumped


def test_cursor_seen_late_clicks_late_by_its_travel_time():
    m = CursorModel(x=0.0, y=0.0, speed=CURSOR_SPEED, dwell_s=0.0)
    m.update(2.0)
    m.push(2.0, (1500.0, 0.0), "send")  # known only at its own time (a bot game): 1 s of travel
    m.update(2.5)
    assert abs(m.x - 750.0) < 1e-6 and not m.clicks
    m.update(3.2)
    assert m.pos == (1500.0, 0.0) and abs(m.clicks[0].t - 3.0) < 1e-9 and abs(m.clicks[0].late_s - 1.0) < 1e-9


def test_cursor_visits_targets_in_time_order_with_dwell():
    m = CursorModel(x=0.0, y=0.0, speed=1000.0, dwell_s=0.1)
    m.push(0.0, (100.0, 0.0), "upgrade")
    m.push(0.0, (200.0, 0.0), "upgrade")
    m.push(-0.5, (0.0, 50.0), "sell")  # earlier: first
    m.update(1.0)
    assert [c.label for c in m.clicks] == ["sell", "upgrade", "upgrade"]
    t = [c.t for c in m.clicks]
    assert t == sorted(t) and t[1] - t[0] >= 0.1 and t[2] - t[1] >= 0.1


def test_cursor_jumps_when_far_behind_or_queue_full():
    m = CursorModel(x=0.0, y=0.0, speed=100.0, dwell_s=0.0, max_queue=3)
    for i in range(5):
        m.push(0.0, (100.0 * (i + 1), 0.0), "collect")
    assert len(m.queue) == 3 and sum(c.jumped for c in m.clicks) == 2 and m.pos == (200.0, 0.0)
    m.update(5.0)  # 1 s per target: clicks at 1.0 and 2.0, then the third is > 1 s behind: clicked where it is
    assert not m.queue and m.pos == (500.0, 0.0)
    travelled = [c for c in m.clicks if not c.jumped]
    assert [c.t for c in travelled] == [1.0, 2.0]
    last = m.clicks[-1]
    assert last.jumped and last.t == 2.0 and last.late_s == 2.0


def test_move_is_not_a_click_and_rings_fade():
    m = CursorModel(x=0.0, y=0.0, speed=1e9, dwell_s=0.0)
    m.push(0.0, (10.0, 10.0), "move", click=False)
    m.push(0.0, (20.0, 10.0), "place")
    m.update(1e-6)
    assert [c.label for c in m.clicks] == ["place"]
    assert len(m.rings(0.4, ring_s=0.8)) == 1 and abs(m.rings(0.4, ring_s=0.8)[0][1] - 0.5) < 1e-6
    assert m.rings(0.9, ring_s=0.8) == []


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
