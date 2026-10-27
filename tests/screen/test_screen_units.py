"""Screen layer, pure parts: coordinate frames, layouts, template matching, filters, planning, backend helpers.
No pygame, no game data (except where a fixture says so), never the real screen or input."""

from __future__ import annotations

import numpy as np
import pytest

from bloonsim.screen.geometry import (FrameGeometry, WindowInfo, game_logical_to_side, side_to_game_logical,
                                      side_to_wire, sim_ui_geometry, wire_to_side)


# ---- coordinate frames ----

def test_window_point_pixel_round_trip():
    w = WindowInfo(100.0, 60.0, 800.0, 500.0, 2.0, 7, "BTDB", "Bloons TD Battles")
    px, py = w.screen_to_frame(*w.frame_to_screen(321.0, 123.0))
    assert (px, py) == pytest.approx((321.0, 123.0))
    assert w.frame_to_screen(0, 0) == (100.0, 60.0)
    assert w.frame_to_screen(200, 100) == (200.0, 110.0)  # 2 px per point (Retina)


def test_frame_geometry_round_trips():
    win = WindowInfo(10.0, 20.0, 700.0, 400.0, 2.0)
    geo = sim_ui_geometry(1.3, (17.0, 33.0), win)
    assert geo.px_per_unit == pytest.approx(2 * 1.3)
    for side in ("left", "right"):
        for x, y in ((0.0, 0.0), (120.0, 160.0), (239.5, 319.5)):
            cx, cy = geo.side_to_canon(side, x, y)
            got = geo.canon_to_side(cx, cy)
            assert got is not None and got[0] == side and got[1:] == pytest.approx((x, y))
            fx, fy = geo.side_to_frame(side, x, y)
            assert geo.frame_to_canon(fx, fy) == pytest.approx((cx, cy))
            sx, sy = geo.side_to_screen(side, x, y)
            assert geo.screen_to_canon(sx, sy) == pytest.approx((cx, cy))
    assert geo.screen_left_side == "left"
    assert geo.canon_to_side(-50.0, -50.0) is None
    back = FrameGeometry.from_json(geo.to_json())
    assert back.side_to_screen("right", 33, 44) == pytest.approx(geo.side_to_screen("right", 33, 44))


def test_game_logical_and_wire_frames():
    assert game_logical_to_side(10, 20) == ("left", 10, 20)
    assert game_logical_to_side(250, 20) == ("right", 10, 20)
    assert side_to_game_logical("right", 10, 20) == (250, 20)
    assert wire_to_side(*side_to_wire(31.0, 47.0)) == pytest.approx((31.0, 47.0))
    assert wire_to_side(0.0, 0.0) == pytest.approx((120.0, 160.0))


# ---- layouts ----

def test_layout_json_round_trip(tmp_path):
    from bloonsim.screen.layout import HudLayout, get_layout

    for name in ("sim_ui", "live_guess"):
        lay = get_layout(name)
        p = tmp_path / f"{name}.json"
        lay.save(p)
        back = HudLayout.load(p)
        assert back.to_json() == lay.to_json()
        assert get_layout(str(p)).to_json() == lay.to_json()
    assert get_layout("live_guess").provisional and not get_layout("sim_ui").provisional


# ---- template matching ----

def test_ncc_locates_a_template_with_mask():
    from bloonsim.screen.templates import Correlator, locate, ncc_at, peaks

    rng = np.random.default_rng(0)
    img = rng.uniform(0, 255, (120, 160)).astype(np.float32)
    tmpl = img[40:60, 70:95].copy()
    m = locate(img, tmpl)
    assert m is not None and (round(m.x), round(m.y)) == (70, 40) and m.score > 0.99
    mask = np.ones_like(tmpl)
    mask[:5] = 0
    assert ncc_at(img, tmpl, mask, 70, 40) == pytest.approx(1.0, abs=1e-3)
    score = Correlator(img, tmpl.shape).ncc(tmpl, mask)
    assert [(x, y) for x, y, _ in peaks(score, 0.9, 5)] == [(70, 40)]


def test_parse_numbers():
    from bloonsim.screen.readers.text import parse_int, parse_signed

    assert parse_int("12,345") == 12345
    assert parse_int("") is None
    assert parse_signed("+402") == 402


# ---- estimator pieces ----

def test_number_filter_monotone_and_confirm():
    from bloonsim.screen.estimator import NumberFilter

    f = NumberFilter(150.0, monotone=-1, max_jump=60, confirm=2)
    assert f.read(148, 0.9) and f.value == 148
    assert not f.read(149, 0.9)  # lives never go up
    assert not f.read(40, 0.9) and f.value == 148  # a big jump needs confirmation...
    assert f.read(40, 0.9) and f.value == 40  # ...by a second identical reading
    assert not f.read(10, 0.3)  # low OCR score


def test_opponent_economy_bounds():
    from bloonsim.screen.estimator import OpponentEconomy

    e = OpponentEconomy(650, 650, 250, 250, period=6.0, start_t=0.0)
    e.advance(13.0)  # two payouts
    assert e.cash_bounds == (1150, 1150)
    e.spend(13.0, 400, "tower")
    e.eco(+10)
    e.farm_bonus_hi = 100
    e.advance(18.5)
    lo, hi = e.cash_bounds
    assert lo == 750 + 260 and hi == 750 + 260 + 100
    assert e.income_bounds == (260, 260)


def test_bloon_tracker_keeps_ids():
    from bloonsim.screen.estimator import BloonTracker
    from bloonsim.screen.readers.field import BloonDetection

    def det(d: float) -> BloonDetection:
        return BloonDetection("Red", False, False, "normal", 10 + d, 20, 0.9, {0: (d, 0.5)}, 0, d)

    tr = BloonTracker(lambda t: 30.0)
    a = tr.update([det(10.0), det(60.0)], 0.0)
    b = tr.update([det(13.0), det(63.0)], 0.1)
    assert sorted(x.id for x in a) == sorted(x.id for x in b)
    c = tr.update([det(16.0)], 0.2)  # one occluded: it coasts, ids stay
    assert len(c) == 1 and len(tr.tracks) == 2


# ---- input ----

def test_dry_run_backend_logs_only():
    from bloonsim.screen.actuator import DryRunBackend

    b = DryRunBackend()
    b.click(10, 20)
    b.key("escape")
    b.sleep(0.1)
    assert b.log == ["click left 10.0 20.0", "key escape", "sleep 0.100"]


def test_quartz_backend_refuses_unless_armed():
    from bloonsim.screen.backends import NotArmed, QuartzBackend

    b = QuartzBackend()
    with pytest.raises(NotArmed):
        b.click(1, 1)
    with pytest.raises(NotArmed):
        b.key("1")


def test_game_window_is_matched_by_owner_or_pid_never_by_title():
    """2026-10-26: a terminal window titled after this project must never be the "game window" (cherry-picked from
    btv-window-guard)."""
    from bloonsim.screen.backends import is_game_window, pick_window
    from bloonsim.screen.__main__ import doctor_window_lines

    wins = [{"id": 1, "owner": "iTerm2", "title": "Bloons TD Battles plan", "layer": 0, "pid": 10,
             "x": 0, "y": 33, "w": 1728, "h": 1084},
            {"id": 2, "owner": "BTDB-Steam", "title": "Bloons TD Battles", "layer": 0, "pid": 20,
             "x": 639, "y": 281, "w": 1089, "h": 770},
            {"id": 3, "owner": "Control Center", "title": "", "layer": 25, "pid": 30, "x": 0, "y": 0, "w": 40, "h": 33}]
    assert pick_window(wins)["id"] == 2  # owner only, although the terminal's window is larger and titled "Battles"
    assert pick_window(wins, pid=20)["id"] == 2 and pick_window(wins, pid=10)["id"] == 1
    assert pick_window(wins, pid=99) is None and pick_window(wins, pid=30) is None  # layer 25 never
    assert is_game_window(wins[1]) and not is_game_window(wins[0]) and not is_game_window(None)
    # doctor: only the game window by default; --all-windows never prints a non-game window's title
    assert doctor_window_lines(wins) == []
    assert doctor_window_lines(wins[:1])[0].startswith("    (no game window on screen")
    lines = doctor_window_lines(wins, all_windows=True)
    assert lines[0] == "    other 'iTerm2' 1728x1084" and "plan" not in "".join(lines)
    assert lines[1].startswith("    game  'BTDB-Steam' 1089x770") and lines[2] == "    other 'Control Center' 40x33"


def test_backend_pure_helpers():
    from bloonsim.screen.actuator import HOTKEYS
    from bloonsim.screen.backends import KEYCODES, bgra_to_rgb, pick_window

    w, h, bpr = 3, 2, 16  # 4 bytes of row padding
    raw = np.zeros((h, bpr), np.uint8)
    raw[0, 0:4] = (10, 20, 30, 255)  # B G R A
    rgb = bgra_to_rgb(raw.tobytes(), w, h, bpr)
    assert rgb.shape == (2, 3, 3) and tuple(rgb[0, 0]) == (30, 20, 10)
    wins = [{"owner": "Finder", "title": "", "layer": 0, "w": 900, "h": 900},
            {"owner": "BTDB", "title": "Bloons TD Battles", "layer": 0, "w": 800, "h": 500},
            {"owner": "BTDB", "title": "", "layer": 3, "w": 2000, "h": 2000}]
    assert pick_window(wins)["w"] == 800
    assert pick_window(wins[:1]) is None
    for keys in HOTKEYS.values():
        for k in (keys if isinstance(keys, tuple) else (keys,)):
            assert k in KEYCODES


def test_parse_action():
    from bloonsim.match import actions as A
    from bloonsim.screen.__main__ import parse_action

    assert parse_action("PlaceTower:DartMonkey:120:200") == A.PlaceTower("DartMonkey", 120.0, 200.0)
    assert parse_action("SendBloons:PinkGroup1:camo") == A.SendBloons("PinkGroup1", camo=True, regrow=False)
    assert parse_action("UpgradeTower:3:1") == A.UpgradeTower(3, 1)
    with pytest.raises(ValueError):
        parse_action("Dance:1")


def test_score_bloons_matching():
    from bloonsim.match.observation import BloonView
    from bloonsim.screen.evaluate import score_bloons
    from bloonsim.screen.readers.field import BloonDetection

    truth = [BloonView(1, "Red", False, False, 50, 50, 0, 10, 300, None),
             BloonView(2, "Blue", True, False, 90, 50, 0, 50, 300, None)]
    dets = [BloonDetection("Red", False, False, "normal", 51, 50, 0.9, {}, 0, 10),
            BloonDetection("Green", False, False, "normal", 90, 52, 0.9, {}, 0, 50),
            BloonDetection("Red", False, False, "normal", 200, 200, 0.9, {}, 0, 50)]
    s = score_bloons(truth, dets)
    assert s.recall == 1.0 and s.precision == pytest.approx(2 / 3) and s.type_accuracy == 0.5
