"""Closed loop offline: SimGameWindow (a real Match drawn by the bloonsim UI, degraded frames, clicks handled by the
UI's own input code) <- actuator <- estimator <- calibration. Plus the CLI's offline commands on a saved frame.
Nothing touches the real screen or input."""

from __future__ import annotations

import pytest

from bloonsim.screen.synth import SIM_UI_OCCLUDERS

pytestmark = pytest.mark.needs_game_data


@pytest.fixture(scope="module")
def loop(spg, gd):
    from bloonsim.screen.actuator import ActionPlanner, Executor
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.estimator import StateEstimator
    from bloonsim.screen.layout import sim_ui_layout
    from bloonsim.screen.simgame import SimGameWindow

    win = SimGameWindow(gd)
    frame, w = win.grab()
    cal = calibrate(frame, "park", sim_ui_layout(), my_map_side="left", window=w)
    est = StateEstimator(gd, cal, win.loadouts[0], start_t=0.0, field_occluders=SIM_UI_OCCLUDERS, parallel=False)

    def read():
        f, _ = win.grab()
        return est.update(f, win.now(), full=True)

    ex = Executor(win, ActionPlanner(cal, gd, win.loadouts[0], est.powers), read=read, estimator=est, clock=win.now)
    yield win, cal, est, ex, read
    est.close()


def test_calibrated_clicks_land_on_the_true_points(loop):
    win, cal, _est, _ex, _read = loop
    truth = win.true_geometry
    for side in ("left", "right"):
        for x, y in ((20.0, 30.0), (200.0, 290.0)):
            a = cal.geometry.side_to_screen(side, x, y)
            b = truth.side_to_screen(side, x, y)
            assert abs(a[0] - b[0]) < 1.0 and abs(a[1] - b[1]) < 1.0  # screen points


def test_actions_round_trip_through_the_screen(loop, gd):
    from bloonsim.match.actions import (ActivatePower, PlaceTower, SellTower, SendBloons, SetTargeting,
                                        UpgradeTower)
    from bloonsim.screen.synth import free_spots

    win, _cal, est, ex, read = loop
    m = win.match
    e = read()
    assert e.observation.me.cash == pytest.approx(m.state.players[0].cash, abs=1)
    win.advance(8.0)
    e = read()
    sm = est.sides["left"]
    spot = free_spots(gd, "park", "left", "DartMonkey", 1, seed=5, avoid=sm.occluded | sm.path_mask,
                      avoid_radius=10)[0]
    r = ex.execute(PlaceTower("DartMonkey", *spot), e)
    assert r.ok, r.reason
    towers = list(m.state.sides[0].towers.values())
    assert len(towers) == 1 and towers[0].type_name == "DartMonkey"
    assert abs(towers[0].x - spot[0]) < 2 and abs(towers[0].y - spot[1]) < 2
    tid = r.tower_id
    for act in (UpgradeTower(tid, 0), UpgradeTower(tid, 1), SetTargeting(tid, "Strong")):
        r = ex.execute(act, read())
        assert r.ok, (act, r.reason)
    t = towers[0]
    assert (t.p1, t.p2) == (1, 1) and t.targeting == "Strong"
    win.advance(20.0)
    income0 = m.state.players[0].income
    r = ex.execute(SendBloons("RedGroup1"), read())
    assert r.ok, r.reason
    assert m.state.players[0].income > income0
    r = ex.execute(ActivatePower("TowerPower_Boost"), read())
    assert r.ok, r.reason
    r = ex.execute(SellTower(tid), read())
    assert r.ok, r.reason and not m.state.sides[0].towers
    e = read()
    assert e.observation.me.cash == pytest.approx(m.state.players[0].cash, abs=1)
    assert e.observation.round == m.state.round.current


def test_unplannable_actions_fail_cleanly(loop):
    from bloonsim.match.actions import UpgradeTower

    _win, _cal, _est, ex, read = loop
    r = ex.execute(UpgradeTower(999, 0), read())
    assert not r.ok and r.reason.startswith("plan")


def test_cli_offline_commands(spg, gd, renderer, tmp_path, capsys):
    from bloonsim.screen.__main__ import main
    from bloonsim.screen.imaging import save_png
    from bloonsim.screen.synth import Degrade, embed, make_observation

    frame, _geo = embed(renderer.render(make_observation(gd, cash=777, lives=150, rnd=4)),
                        Degrade(1.2, (11, 22), (5, 5), noise=2.0))
    shot, calib, overlay = tmp_path / "shot.png", tmp_path / "calib.json", tmp_path / "overlay.png"
    save_png(shot, frame)
    assert main(["calibrate", "--frame", str(shot), "--map", "park", "--layout", "sim_ui", "--side", "left",
                 "--out", str(calib), "--overlay", str(overlay)]) == 0
    assert calib.is_file() and overlay.is_file()
    capsys.readouterr()
    assert main(["read", "--calib", str(calib), "--frame", str(shot)]) == 0
    out = capsys.readouterr().out
    assert "round=4" in out and "cash=777" in out and "lives=150" in out
    assert main(["dryrun", "--calib", str(calib), "--frame", str(shot), "--action", "SendBloons:RedGroup1",
                 "--action", "UpgradeTower:5:0"]) == 0
    out = capsys.readouterr().out
    assert "click left" in out and "not planned" in out
