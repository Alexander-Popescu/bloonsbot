"""Screen layer, pure parts: coordinate frames, layouts, template matching, filters, planning, backend helpers.
No pygame, no game data (except where a fixture says so), never the real screen or input.

[archived at bbeff39a] The tests of tests/screen/test_screen_units.py that exercised the archived perception
modules (estimator, readers.field, evaluate, ``python -m bloonsim.screen``), verbatim. The others stay in
tests/screen/test_screen_units.py.
"""

from __future__ import annotations

import pytest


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
