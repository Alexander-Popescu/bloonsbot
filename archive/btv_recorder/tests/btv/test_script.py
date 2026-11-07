"""The fixed-script dry run (session.run_script, 2026-10-27): steps in order through the guarded backend, the
detector only for ``expect`` (NEWS / POPUP dismissed), a failed expect stops before later clicks, the denylist and
the stop file still hold."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bloonsim.btv import __main__ as M
from bloonsim.btv import session_recorder as S  # [archive 2026-11-07] was bloonsim.btv.session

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

    def sleep(s):  # the panel slides away after the fixed-point click on its BACK button
        if rig.world.state == S.NEWS and any(e == "click left 68.0 705.0" for e in rig.backends[-1].log):
            rig.world.state = S.MAIN_MENU

    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc", armed=False, menu_wait_s=0.5), rig.comps(), steps,
                       sleep=sleep)
    assert rig.nav.clicks == []  # not the click map (it has no NEWS.back): the fixed point
    assert res["exit"] == S.EXIT_FAILED and res["done"] == 2 and "expected LEADERBOARD" in res["end"]
    assert [e for e in rig.backends[-1].log if e.startswith("click")] == ["click left 68.0 705.0",
                                                                           "click left 10.0 10.0"]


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


def _armed(rig, tmp_path, steps, lines, **cfg):
    """Runs ``steps`` armed; every ``sleep`` feeds the next recorder.log line of ``lines`` (the fake game)."""
    queue = list(lines)

    def sleep(s):
        if queue:
            rig.world.logline(queue.pop(0))

    return S.run_script(rig.cfg(dry_out=tmp_path / "sc", armed=True, **cfg), rig.comps(), steps, sleep=sleep)


DETECTED = "match 1 detected: local_slot=-1 spectating=1 online_flag=1 skip_connection=0 ghost=0"
ENDED = "match 1 ended (game objects changed) ticks=1,1 net_ticks=0 ring_commits=1 ring_overflows=0"


def test_script_armed_waits_for_the_recorder_events(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"category": "cfg"}, {"card": "cycle"}, {"wait_log": "match_detected", "timeout": 60},
             {"shot": "spectating"}, {"wait_log": "ended", "timeout": 60}, {"shot": "ended"}]
    res = _armed(rig, tmp_path, steps, [DETECTED, "recording match 1 to /t/x.btrace",
                                        "players slot 0: 'Vitality' vs 'Rec'", ENDED], category="trending")
    assert res["exit"] == S.EXIT_OK and res["done"] == 6 and res["armed"] is True
    assert rig.world.launch_calls == [True]
    assert [e["kind"] for e in res["recorder"]] == ["match_detected", "recording", "players", "ended"]
    assert len(res["shots"]) == 2 and res["runs"][0]["trace"] == "/t/x.btrace"
    b = rig.backends[-1]
    assert "click left 226.0 186.0" in b.log and "click left 314.0 329.0" in b.log  # trending, card 0


def test_script_wait_quiet_and_repeat_cycle_the_cards(rig_factory, tmp_path):
    rig = rig_factory()
    trace = tmp_path / "t.btrace"
    counts: dict[int, int] = {}

    def sleep_all(s):
        """Per iteration (keyed by the launch count): the first sleep brings the recorder lines, the trace file
        grows on the next two sleeps, then stays the same size (quiet)."""
        it = len(rig.world.launch_calls)
        k = counts.get(it, 0)
        counts[it] = k + 1
        if k == 0:
            trace.write_bytes(b"x")
            rig.world.logline(DETECTED.replace("match 1", f"match {it}"))
            rig.world.logline(f"recording match {it} to {trace}")
        elif k <= 2:
            trace.write_bytes(b"x" * (k + 1))

    steps = [{"card": "cycle"}, {"wait_log": "match_detected", "timeout": 60}, {"wait": 0},
             {"wait_quiet": 0.0, "timeout": 60}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=2)
    res = S.run_script(cfg, rig.comps(), steps, sleep=sleep_all)
    assert res["exit"] == S.EXIT_OK and len(res["runs"]) == 2 and rig.world.launch_calls == [True, True]
    assert res["runs"][0]["bytes"] == 3 and res["runs"][0]["end"] == "done"
    logs = [e for b in rig.backends for e in b.log if e.startswith("click")]
    assert logs[0] == "click left 314.0 329.0" and logs[1] == "click left 776.0 329.0"  # card 0 then card 1


def test_script_page_scrolls_the_list_one_page_per_four_cards(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"page": "cycle"}, {"card": "cycle"}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=6)
    res = S.run_script(cfg, rig.comps(), steps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and len(res["runs"]) == 6
    drags = [sum(e.startswith("down") for e in b.log) for b in rig.backends]
    assert drags == [0, 0, 0, 0, 1, 1]  # the fifth and sixth cards are on page 1
    b = rig.backends[4]
    assert b.log[0] == "down 500.0 640.0" and b.log[-2] == "up 500.0 320.0" and b.log[-1] == "click left 314.0 329.0"
    assert sum(e.startswith("move") for e in b.log) == S.LIST_DRAG_STEPS
    assert S.RECORD_SCRIPT.index({"page": "cycle"}) < S.RECORD_SCRIPT.index({"card": "cycle"})
    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc2", armed=False), rig.comps(),
                       [{"drag": [500, 640, 500, 240]}], sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and rig.backends[-1].log[0] == "down 500.0 640.0"


def test_script_sweeps_the_lists_eight_cards_each_round_after_round(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"category": "cfg"}, {"page": "cycle"}, {"card": "cycle"}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=False, matches=18, category="popular,trending")
    res = S.run_script(cfg, rig.comps(), steps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and len(rig.backends) == 18
    cats = [next(e for e in b.log if e.startswith("click")) for b in rig.backends]
    assert cats[:8] == ["click left 416.0 186.0"] * 8 and cats[8:16] == ["click left 226.0 186.0"] * 8
    assert cats[16:] == ["click left 416.0 186.0"] * 2  # round two: Popular again
    drags = [sum(e.startswith("down") for e in b.log) for b in rig.backends]
    assert drags[:8] == [0, 0, 0, 0, 1, 1, 1, 1] and drags[8:16] == [0, 0, 0, 0, 1, 1, 1, 1] and drags[16:] == [0, 0]
    assert rig.backends[16].log[-1] == "click left 314.0 329.0"  # card 0 again
    assert [r["card"] for r in res["runs"]][:9] == [0, 1, 2, 3, 4, 5, 6, 7, 0]
    with pytest.raises(ValueError):
        S.run_script(rig.cfg(dry_out=tmp_path / "x", armed=False, category="nope"), rig.comps(), steps,
                     sleep=lambda s: None)


def test_script_search_types_each_name_and_takes_per_name_cards(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"search": "cfg"}, {"page": "cycle"}, {"card": "cycle"}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=False, matches=None, names=["Ren.", "Vitality"], per_name=2)
    res = S.run_script(cfg, rig.comps(), steps, sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and res["repeat"] == 4 and res["names"] == 2 and len(rig.backends) == 4
    b0 = rig.backends[0].log
    assert b0[0] == "click left 521.0 125.0" and b0[1:5] == ["key r", "key e", "key n", "key period"]
    assert b0[5] == "click left 917.0 672.0" and b0[-1] == "click left 314.0 329.0"  # the panel's Search
    assert rig.backends[1].log[-1] == "click left 776.0 329.0"  # the name's second card
    b2 = rig.backends[2].log
    assert "key v" in b2 and b2[-1] == "click left 314.0 329.0" and not any(e.startswith("down") for e in b2)
    assert [r["name"] for r in res["runs"]] == ["Ren.", "Ren.", "Vitality", "Vitality"]
    assert S.name_keys("CLOCK ITTT") == (["c", "l", "o", "c", "k", "space", "i", "t", "t", "t"], [])
    assert S.name_keys("Ünï") == (["n"], ["Ü", "ï"])
    # --matches caps the name list; the step is a no-op without names
    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc2", armed=False, matches=1, names=["Rec"]), rig.comps(),
                       steps, sleep=lambda s: None)
    assert res["repeat"] == 1
    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc3", armed=False, matches=1), rig.comps(),
                       [{"search": "cfg"}], sleep=lambda s: None)
    assert res["exit"] == S.EXIT_OK and rig.backends[-1].log == []


def _quiet_rig(rig, trace):
    counts = {}

    def sleep_all(s):
        it = len(rig.world.launch_calls)
        k = counts.get(it, 0)
        counts[it] = k + 1
        if k == 0:
            trace.write_bytes(b"x")
            rig.world.logline(DETECTED)
            rig.world.logline(f"recording match 1 to {trace}")
        elif k <= 2:
            trace.write_bytes(b"x" * (k + 1))

    return sleep_all


def test_script_compact_ingests_the_match_and_deletes_the_raw_trace(rig_factory, tmp_path):
    rig = rig_factory()
    trace = tmp_path / "t.btrace"
    steps = [{"wait_log": "match_detected", "timeout": 60}, {"wait": 0}, {"wait_quiet": 0.0, "timeout": 60}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, compact=True)
    res = S.run_script(cfg, rig.comps(), steps, sleep=_quiet_rig(rig, trace))
    assert res["exit"] == S.EXIT_OK and rig.dataset_calls == [["--ingest", str(trace)]]
    assert not trace.exists() and res["runs"][0]["compact"]["ok"] is True
    assert res["runs"][0]["compact"]["raw_bytes"] == 3
    # a failed ingest keeps the raw trace; without the dataset component too
    rig = rig_factory()
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, compact=True)
    res = S.run_script(cfg, rig.comps(dataset=lambda argv: 1), steps, sleep=_quiet_rig(rig, trace))
    assert trace.exists() and res["runs"][0]["compact"] == {"ok": False, "raw_bytes": 3,
                                                           "seconds": res["runs"][0]["compact"]["seconds"],
                                                           "reason": "build_dataset exit 1"}
    rig = rig_factory()
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, compact=True)
    res = S.run_script(cfg, rig.comps(dataset=None), steps, sleep=_quiet_rig(rig, trace))
    assert trace.exists() and res["runs"][0]["compact"]["reason"] == "no dataset component"
    # not compact: nothing ingested, the trace stays
    rig = rig_factory()
    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1), rig.comps(), steps,
                       sleep=_quiet_rig(rig, trace))
    assert trace.exists() and rig.dataset_calls == [] and "compact" not in res["runs"][0]


def test_script_search_writes_the_attribution_sidecar(rig_factory, tmp_path):
    from bloonsim.btv import picker as PK

    rig = rig_factory()
    trace = tmp_path / "t.btrace"
    base = _quiet_rig(rig, trace)

    def sleep(s):
        base(s)
        seen = rig.world.logpath.read_text().count("players slot")
        if trace.exists() and seen < len(rig.world.launch_calls):  # one players line per launched match
            rig.world.logline("players slot 0: 'NOOBAS' vs 'vitality'")

    steps = [{"wait_log": "match_detected", "timeout": 60}, {"wait": 0}, {"wait_quiet": 0.0, "timeout": 60}]
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, names=["Ren.", "Vitality"], per_name=1,
                  compact=True)
    res = S.run_script(cfg, rig.comps(), steps, sleep=sleep)
    # Ren. is not one of the recorded players: no sidecar, and the run stops (the search did not work)
    assert res["exit"] == S.EXIT_FAILED and "search for 'Ren.'" in res["end"] and res["runs"][0]["name"] == "Ren."
    assert "attribution" not in res["runs"][0] and not PK.sidecar_path(trace).exists()
    rig = rig_factory()
    base = _quiet_rig(rig, trace)
    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, names=["Vitality", "Ren."], per_name=1,
                  compact=True)
    cfg.matches = None  # both names, one card each: Vitality's match records, Ren.'s stops the run
    res = S.run_script(cfg, rig.comps(), steps, sleep=sleep)
    assert [r["name"] for r in res["runs"]] == ["Vitality", "Ren."] and res["exit"] == S.EXIT_FAILED
    att = res["runs"][0]["attribution"]
    assert att["player"] == "Vitality" and att["rank"] == 1 and att["opponent"] == "NOOBAS"
    side = json.loads(Path(att["sidecar"]).read_text())
    assert side["t100_player"] == "Vitality" and side["picked_via"] == "search" and side["opponent"] == "NOOBAS"
    assert side["trace"] == trace.name and not trace.exists()  # the sidecar outlives the compacted raw trace
    assert rig.dataset_calls == [["--ingest", str(trace)]] * 2  # one ingest per iteration


def test_script_only_pro_rooms_are_ingested(rig_factory, tmp_path):
    assert S.pro_room({"recorder": []}) == (None, "")
    assert S.pro_room({"recorder": [{"kind": "room", "name": "ZOMG Superdome", "icon": "arena_zomg"}]})[0] is True
    assert S.pro_room({"recorder": [{"kind": "room", "name": "Yellow Stadium", "icon": "arena_yellow"}]})[0] is False
    assert S.pro_room({"recorder": [{"kind": "room", "name": "", "icon": ""}]}) == (None, "")
    assert S.pro_room({"recorder": [{"kind": "room", "name": "Mine", "icon": "x"}]}, "mine,zomg")[0] is True
    steps = [{"wait_log": "match_detected", "timeout": 60}, {"wait": 0}, {"wait_quiet": 0.0, "timeout": 60}]
    for room, want_ingest, pro in (("room slot 0: 'Yellow Stadium' crc 0x1 icon 'arena_yellow'", False, False),
                                   ("room slot 0: 'ZOMG Superdome' crc 0x2 icon 'arena_zomg'", True, True),
                                   (None, True, None)):
        rig = rig_factory()
        trace = tmp_path / f"{room is None}_{pro}.btrace"
        base = _quiet_rig(rig, trace)

        def sleep(s, room=room):
            base(s)
            if room and trace.exists() and room not in rig.world.logpath.read_text():
                rig.world.logline(room)

        cfg = rig.cfg(dry_out=tmp_path / "sc", armed=True, matches=1, compact=True)
        res = S.run_script(cfg, rig.comps(), steps, sleep=sleep)
        run = res["runs"][0]
        assert res["exit"] == S.EXIT_OK and run["pro"] is pro
        assert (rig.dataset_calls == [["--ingest", str(trace)]]) is want_ingest
        assert not trace.exists()  # compact: the raw trace goes either way
        if pro is False:
            assert run["compact"]["reason"].startswith("not pro") and "attribution" not in run


REPLAY_LINE = ("replay 6f1c2a bytes=48213 map=dreadbloon players='Vitality' vs 'Rec' room='ZOMG Superdome' "
               "icon='arena_zomg'")


def test_script_replay_posture_captures_the_file_and_quits(rig_factory, tmp_path):
    assert S.features_for(True, True) == S.REPLAY_FEATURES == "replay,screen,input"
    assert S.features_for(False, True) == S.REPLAY_FEATURES and S.features_for(True) == S.ARMED_FEATURES
    rig = rig_factory()
    queue = [REPLAY_LINE]

    def sleep(s):
        if queue:
            rig.world.logline(queue.pop(0))

    cfg = rig.cfg(dry_out=tmp_path / "sc", armed=False, replay=True, matches=1)
    res = S.run_script(cfg, rig.comps(), None, sleep=sleep)
    assert res["exit"] == S.EXIT_OK and res["steps"] == len(S.REPLAY_SCRIPT) and res["done"] == len(S.REPLAY_SCRIPT)
    assert rig.world.launch_calls == [True]  # the gate and the launcher's recorder flag as for an armed run
    run = res["runs"][0]
    assert run["replay"]["match_id"] == "6f1c2a" and run["replay"]["bytes"] == 48213
    assert run["replay"]["p0"] == "Vitality" and run["replay"]["room"] == "ZOMG Superdome"
    assert run["pro"] is True and run["room"] == "ZOMG Superdome arena_zomg"
    assert [e for e in run["recorder"] if e["kind"] == "players"][0]["p1"] == "Rec"
    assert run["trace"] is None and "compact" not in run and rig.dataset_calls == []
    b = rig.backends[-1].log
    assert "click left 314.0 329.0" in b and not any("544.0 629.0" in e for e in b)  # the card, no fast-forward
    # a replay from a low arena is flagged, the file kept
    rig = rig_factory()
    queue = [REPLAY_LINE.replace("ZOMG Superdome", "Yellow Stadium").replace("arena_zomg", "arena_yellow")]
    res = S.run_script(rig.cfg(dry_out=tmp_path / "sc", armed=False, replay=True, matches=1), rig.comps(), None,
                       sleep=sleep)
    assert res["runs"][0]["pro"] is False and res["exit"] == S.EXIT_OK
    assert any(r["kind"] == "not_pro" and r["replay"] == "6f1c2a" for r in rig.log_rows()) if hasattr(
        rig, "log_rows") else True
    a = M.build_parser().parse_args(["script", "--replay"])
    assert M.config_from_args(a).replay is True and M.config_from_args(M.build_parser().parse_args(["script"])).replay is False


def test_script_cli_every_compact_and_names(tmp_path):
    names = tmp_path / "names.txt"
    names.write_text("# board\nVitality\n\n  Ren.  \n")
    a = M.build_parser().parse_args(["script", "--armed", "--every", "3", "--compact", "--names", str(names),
                                     "--per-name", "2"])
    cfg = M.config_from_args(a)
    assert cfg.every == 3 and cfg.compact is True and cfg.names == ["Vitality", "Ren."] and cfg.per_name == 2
    assert cfg.matches is None
    cfg = M.config_from_args(M.build_parser().parse_args(["script"]))
    assert cfg.every == 1 and cfg.compact is False and cfg.names is None


def test_script_armed_stops_on_a_timeout_and_on_an_own_match(rig_factory, tmp_path):
    rig = rig_factory()
    steps = [{"wait_log": "match_detected", "timeout": 0}, {"shot": "never"}]
    res = _armed(rig, tmp_path, steps, [])
    assert res["exit"] == S.EXIT_FAILED and "match_detected" in res["end"] and res["shots"] == []
    own = "match 1 detected: local_slot=0 spectating=0 online_flag=1 skip_connection=0 ghost=0"
    res = _armed(rig, tmp_path, [{"wait_log": "match_detected", "timeout": 60}, {"shot": "never"}], [own])
    assert res["exit"] == S.EXIT_SAFETY and "not spectated" in res["end"] and res["shots"] == []


def test_script_armed_needs_the_approved_click_map(rig_factory, tmp_path):
    rig = rig_factory()
    cm = json.loads(rig.click_map.read_text())
    cm["approved"] = False
    rig.click_map.write_text(json.dumps(cm))
    res = _armed(rig, tmp_path, [{"wait": 1}], [])
    assert res["exit"] == S.EXIT_REFUSED and "not approved" in res["end"] and rig.world.launch_calls == []
    assert S.RECORD_SCRIPT[0] == {"expect": "MAIN_MENU"} and any("wait_log" in s for s in S.RECORD_SCRIPT)


def test_script_cli_parses_steps(tmp_path):
    p = tmp_path / "steps.json"
    p.write_text(json.dumps([{"wait": 1}]))
    a = M.build_parser().parse_args(["script", "--steps", str(p), "--out", str(tmp_path / "o")])
    cfg = M.config_from_args(a)
    assert a.cmd == "script" and cfg.dry_out == tmp_path / "o" and cfg.menu_wait_s == pytest.approx(90.0)
    assert cfg.armed is False
    assert M.config_from_args(M.build_parser().parse_args(["script", "--armed"])).armed is True
