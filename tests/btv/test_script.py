"""The fixed-script dry run (session.run_script, 2026-10-27): steps in order through the guarded backend, the
detector only for ``expect`` (NEWS / POPUP dismissed), a failed expect stops before later clicks, the denylist and
the stop file still hold."""
from __future__ import annotations

import json

import pytest

from bloonsim.btv import __main__ as M
from bloonsim.btv import session as S

from tests.btv.test_session import mine, rig_factory, swamp  # noqa: F401  (fixtures)


def _run(rig, tmp_path, steps, **cfg):
    return S.run_script(rig.cfg(dry_out=tmp_path / "sc", armed=False, **cfg), rig.comps(), steps,
                        sleep=lambda s: None)


def test_script_runs_the_steps_in_order(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"expect": "MAIN_MENU"}, {"click": [743.8, 592.5], "name": "battles_tv"}, {"wait": 8},
             {"shot": "btv_live"}, {"key": "escape"}, {"shot": "after"}]
    res = _run(rig, tmp_path, steps)
    assert res["exit"] == S.EXIT_OK and res["done"] == 6 and res["end"] == "done"
    assert len(res["shots"]) == 2 and rig.world.launch_calls == [False]
    b = rig.backends[-1]
    assert "click left 743.8 592.5" in b.log and "key escape" in b.log
    assert rig.nav.clicks == []  # no click-map navigation: the script clicks points


def test_script_default_is_the_lists_and_the_board(rig_factory, tmp_path):
    rig = rig_factory()
    res = _run(rig, tmp_path, None)
    assert res["exit"] == S.EXIT_OK and res["done"] == len(S.DEFAULT_SCRIPT)
    tags = [s.rsplit("/", 1)[1].split("_", 1)[1].rsplit(".", 1)[0] for s in res["shots"]]
    assert tags == ["btv_live", "btv_popular", "btv_trending", "board_world"]


def test_script_expect_dismisses_news_and_stops_on_a_wrong_screen(rig_factory, tmp_path):
    rig = rig_factory()
    rig.world.start_state = S.NEWS  # the launch lands on the news panel over the menu
    steps = [{"expect": "MAIN_MENU"}, {"click": [10, 10], "name": "a"}, {"expect": "LEADERBOARD"},
             {"click": [20, 20], "name": "never"}]
    res = _run(rig, tmp_path, steps, menu_wait_s=0.01)
    assert (S.NEWS, "back") in rig.nav.clicks
    assert res["exit"] == S.EXIT_FAILED and res["done"] == 2 and "expected LEADERBOARD" in res["end"]
    assert sum(e.startswith("click") for e in rig.backends[-1].log) == 1


def test_script_denylist_and_stop_file_hold(rig_factory, tmp_path):
    rig = rig_factory()
    cm = json.loads(rig.click_map.read_text())
    cm["denylist"] = [{"x": 0, "y": 0, "w": 50, "h": 50, "template": "play_icon"}]
    rig.click_map.write_text(json.dumps(cm))
    res = _run(rig, tmp_path, [{"click": [5, 5], "name": "play"}, {"shot": "never"}])
    assert res["exit"] == S.EXIT_SAFETY and res["shots"] == []
    stop = rig.world.traces / S.STOP_NAME
    stop.write_text("")
    res = _run(rig, tmp_path, [{"click": [500, 500], "name": "x"}])
    assert res["exit"] == S.EXIT_REFUSED and "stop file" in res["end"]


def test_script_cli_parses_steps(tmp_path):
    p = tmp_path / "steps.json"
    p.write_text(json.dumps([{"wait": 1}]))
    a = M.build_parser().parse_args(["script", "--steps", str(p), "--out", str(tmp_path / "o")])
    cfg = M.config_from_args(a)
    assert a.cmd == "script" and cfg.dry_out == tmp_path / "o" and cfg.menu_wait_s == pytest.approx(90.0)
