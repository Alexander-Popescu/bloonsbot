"""The practice match navigation (``bloonsim.live.practice``) and ``python -m bloonsim.live.run practice`` on a fake
game (``practice_fakes.py``: nothing launches, nothing reaches a game).

The picker table against the real shots' reading (``screen_calibration/lobby/nav_picker_*.png``,
``nav_private_loadout.png``); the walk in (a loadout picked by name across picker pages), the walk out (surrender,
an aim screen left open, a swallowed Quit? click, a match that ended by itself); an unknown screen saves its shot and
the game is quit once; the launch's refusals quit the game. Then the subcommand: launch -> enter -> the guard -> the
armed in-process backend -> the loop -> leave -> quit (the loop faked; the planted Training trace of ``test_run.py``
feeds the real session code), the dry run (navigation clicks, no backend), and the stop on an unknown screen.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from practice_fakes import (HUD, MM, Clock, FakeGame, FakeTrace, Log, S, leave_route, practice_route,  # noqa: E402
                            world)
from test_run import training  # noqa: E402,F401 - the planted offline Training trace (a module fixture)

from bloonsim.live import practice as PR  # noqa: E402


def game_over(steps, tmp_path, trace=None):
    fake = FakeGame(steps)
    clock = Clock()
    log = Log()
    pg = PR.PracticeGame(world(fake, clock, trace), tmp_path, log, echo=None)
    return fake, pg, log


def clicks(log):
    return [(r["name"], r["source"]) for r in log.kinds("click")]


# ------------------------------------------------------------------------------------------------------------------
# the picker table
# ------------------------------------------------------------------------------------------------------------------
def test_picker_table_matches_the_real_shots():
    P = PR.PICKER
    # the three picks of runs 16-17 (Dart, Mortar, Dartling: the trace's setup record held them) and of run 15
    # (Dart, Bomb, Tack on the first page)
    assert P["DartMonkey"] == (0, (193.0, 455.0)) and P["MortarTower"] == (1, (431.0, 455.0))
    assert P["DartlingGun"] == (2, (354.0, 455.0))
    assert P["BombTower"] == (0, (354.0, 455.0)) and P["TackTower"] == (0, (193.0, 556.0))
    # the pages as read off nav_private_loadout.png (page 0) and nav_picker_1..3.png
    page = {n: (p, PR.PICKER_X.index(pt[0]), PR.PICKER_Y.index(pt[1])) for n, (p, pt) in P.items()}
    assert page["SniperMonkey"] == (0, 1, 0) and page["MonkeyApprentice"] == (0, 3, 0)
    assert page["NinjaMonkey"] == (0, 1, 1) and page["BoomerangThrower"] == (0, 2, 1)
    assert page["MonkeyBuccaneer"] == (0, 3, 1)
    assert page["SpikeFactory"] == (1, 1, 0) and page["IceTower"] == (1, 2, 0) and page["GlueGunner"] == (1, 1, 1)
    assert page["MonkeyAce"] == (1, 2, 1) and page["BananaFarm"] == (1, 3, 1)
    assert page["SuperMonkey"] == (2, 1, 0) and page["MonkeyEngineer"] == (2, 3, 0)
    assert page["MonkeyVillage"] == (2, 1, 1) and page["HeliPilot"] == (2, 2, 1) and page["MonkeySub"] == (2, 3, 1)
    assert page["Bloonchipper"] == (3, 3, 0)  # the last page moved one column only
    assert PR.picker_page_start(3) == 7 and PR.picker_page_start(9) == 7
    # the lobby's tower list (``bloonsim.live.lobby.TOWERS`` at bbeff39a, archived: archive/orphans/bloonsim/live/lobby.py)
    TOWERS = ("BananaFarm", "Bloonchipper", "BombTower", "BoomerangThrower", "CobraMonkey", "DartMonkey", "DartlingGun",
              "GlueGunner", "HeliPilot", "IceTower", "MonkeyAce", "MonkeyApprentice", "MonkeyBuccaneer",
              "MonkeyEngineer", "MonkeySub", "MonkeyVillage", "MortarTower", "NinjaMonkey", "SniperMonkey",
              "SpikeFactory", "SuperMonkey", "TackTower")
    assert len(P) == 21 and set(P) <= set(TOWERS) and set(TOWERS) - set(P) == {"CobraMonkey"}


def test_loadout_picks_order_and_refusals():
    picks = PR.loadout_picks(["DartlingGun", "IceTower", "DartMonkey"])
    assert [(t, p) for t, p, _ in picks] == [("DartMonkey", 0), ("IceTower", 1), ("DartlingGun", 2)]
    for bad in (["DartMonkey"] * 2, ["Nope"], ["DartMonkey", "TackTower", "BombTower", "IceTower"]):
        with pytest.raises(ValueError):
            PR.loadout_picks(bad)
    assert PR.parse_loadout(" DartMonkey, MortarTower ,") == ("DartMonkey", "MortarTower")
    assert PR.parse_loadout(None) == PR.DEFAULT_LOADOUT


# ------------------------------------------------------------------------------------------------------------------
# in and out
# ------------------------------------------------------------------------------------------------------------------
def test_enter_picks_the_loadout_by_name_across_pages(tmp_path):
    steps = practice_route(n_picker_clicks=4)  # Dart card, right, right, Dartling card
    fake, pg, log = game_over(steps, tmp_path)
    fake_trace = FakeTrace(fake, ["DartMonkey", "DartlingGun", "TackTower", "NinjaMonkey"], place_after=999)
    pg.world.trace = fake_trace
    r = pg.enter_practice(["DartlingGun", "DartMonkey"])
    assert r.has(PR.CLASSES["game"]) and fake.cur["classes"] == HUD
    assert clicks(log) == [
        ("main_menu.quick_play", "discovered"), ("quick_play.battle_school", "fixed"),
        ("battle_school.practice", "discovered"), ("training.confirm", "discovered"),
        ("training.tower_card[0]", "fixed"), ("training.picker_right", "fixed"), ("training.picker_right", "fixed"),
        ("training.tower_card[1]", "fixed"), ("training.ready", "fixed")]
    cards = [r for r in log.kinds("click") if r["name"].startswith("training.tower_card")]
    assert [(c["tower"], c["page"], c["x"], c["y"]) for c in cards] == [
        ("DartMonkey", 0, 193.0, 455.0), ("DartlingGun", 2, 354.0, 455.0)]
    assert [r["page"] for r in log.kinds("click") if r["name"] == "training.picker_right"] == [1, 2]
    assert log.kinds("in_match")[0]["picks"] == ["DartMonkey", "DartlingGun"]
    assert log.kinds("loadout_check")[0]["ok"] is True and pg.loadout[:2] == ["DartMonkey", "DartlingGun"]
    for f in ("nav_battle_school.png", "nav_training_0.png", "nav_training_loadout.png"):
        assert (tmp_path / f).is_file()
    assert fake.quit_calls == 0


def test_an_unknown_tower_is_refused_before_any_click(tmp_path):
    fake, pg, log = game_over(practice_route(), tmp_path)
    with pytest.raises(ValueError):
        pg.enter_practice(["DartMonkey", "CobraMonkey"])
    assert fake.inputs == []


def test_leave_surrenders_and_goes_home(tmp_path):
    fake, pg, log = game_over([S("UNKNOWN", HUD)] + leave_route(), tmp_path)
    r = pg.leave_match()
    assert r.has(PR.CLASSES["main_menu"])
    assert clicks(log) == [("hud.quit", "fixed"), ("quit.confirm", "fixed"), ("end.home", "discovered")]
    pts = {c["name"]: (c["x"], c["y"]) for c in log.kinds("click")}
    assert pts["hud.quit"] == PR.QUIT_FIXED and pts["quit.confirm"] == PR.QUIT_YES
    assert (tmp_path / "nav_quit_popup.png").is_file() and log.kinds("left_match")


def test_leave_closes_an_open_aim_screen_and_clicks_quit_again_when_nothing_opened(tmp_path):
    aim = HUD[:4] + ("CManualTargetScreen", "CInGameBorders")
    # the aim screen closes on the field click; the first Quit? click is swallowed (the screen stays the HUD)
    steps = [S("UNKNOWN", aim), S("UNKNOWN", HUD), S("UNKNOWN", HUD)] + leave_route()
    fake, pg, log = game_over(steps, tmp_path)
    pg.leave_match()
    assert [n for n, _ in clicks(log)] == ["leave.close_aim", "hud.quit", "hud.quit", "quit.confirm", "end.home"]
    assert [c.get("attempt") for c in log.kinds("click") if c["name"] == "hud.quit"] == [1, 2]


def test_leave_after_the_match_ended_by_itself_only_goes_home(tmp_path):
    steps = [S("UNKNOWN", HUD, polls=6)] + leave_route()[1:]  # the end screen comes up a few reads later
    fake, pg, log = game_over(steps, tmp_path)
    pg.leave_match(wait_end_s=30.0)
    assert clicks(log) == [("end.home", "discovered")]


def test_quit_flag_that_never_opens_anything_stops(tmp_path):
    fake, pg, log = game_over([S("UNKNOWN", HUD)], tmp_path)
    with pytest.raises(PR.Abort):
        pg.leave_match()
    assert [n for n, _ in clicks(log)] == ["hud.quit", "hud.quit"]
    assert log.kinds("unknown") and pg.quit() == "term" and pg.quit() == "term" and fake.quit_calls == 1


def test_unknown_screen_while_entering_saves_the_shot_and_the_game_is_quit_once(tmp_path):
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (340.9, 387.7, 0.9)}),
             S("UNKNOWN", ("CSomethingNewScreen",))]
    fake, pg, log = game_over(steps, tmp_path)
    with pytest.raises(PR.Abort):
        pg.enter_practice()
    unk = log.kinds("unknown")
    assert len(unk) == 1 and (tmp_path / unk[0]["screenshot"]).is_file()
    assert unk[0]["screenshot"].startswith("unknown_CSomethingNewScreen_")
    assert clicks(log) == [("main_menu.quick_play", "discovered")]
    pg.quit()
    pg.quit()
    assert fake.quit_calls == 1 and len(log.kinds("quit_done")) == 1


def test_an_error_inside_a_step_becomes_an_abort_with_the_shot(tmp_path):
    fake, pg, log = game_over([S("UNKNOWN", HUD)] + leave_route(), tmp_path)

    def boom(x, y, button="left"):
        raise RuntimeError("input command 7 (click left) refused: stale")

    fake.click = boom
    with pytest.raises(PR.Abort, match="stale"):
        pg.leave_match()
    assert log.kinds("error") and log.kinds("unknown")


# ------------------------------------------------------------------------------------------------------------------
# launch
# ------------------------------------------------------------------------------------------------------------------
class Ready:
    def __init__(self, ok, reason=""):
        self.ok, self.reason = ok, reason

    def __bool__(self):
        return self.ok


class FakeProcess:
    """``bloonsim.btv.process`` stand-in."""

    def __init__(self, problems=(), ready=Ready(True)):
        self.problems = list(problems)
        self.ready = ready
        self.launched = []
        self.proc = None

    def preconditions(self, recorder, **kw):
        self.pre = (recorder, kw)
        return self.problems

    def launch(self, **kw):
        self.launched.append(kw)
        quits = []
        self.proc = SimpleNamespace(pid=77, quits=quits, alive=lambda: True,
                                    wait_recorder_ready=lambda t: self.ready,
                                    quit=lambda g: quits.append(g) or "term")
        return self.proc


def test_launch_refusals_and_the_ready_game(tmp_path):
    fp = FakeProcess(problems=["Steam is not running"])
    with pytest.raises(PR.LaunchRefused, match="Steam is not running"):
        PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None)
    assert fp.launched == [] and fp.pre[1]["features"] == "trace,ring,screen,input"

    fp = FakeProcess(ready=Ready(False, "recorder missing (Steam relaunch?)"))
    with pytest.raises(PR.LaunchRefused, match="recorder missing"):
        PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None)
    assert fp.proc.quits == [10.0]

    def not_ready(proc, *, stop_file, log, echo):
        return PR.World(proc=proc, read_screen=None, grab=None,
                        backend=SimpleNamespace(wait_ready=lambda t, alive=None: (False, "no heartbeat")))

    fp = FakeProcess()
    with pytest.raises(PR.LaunchRefused, match="no heartbeat"):
        PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None, world_factory=not_ready)
    assert fp.proc.quits == [10.0]

    fp = FakeProcess()
    made = {}

    def world_factory(proc, *, stop_file, log, echo):
        made["proc"] = proc
        return PR.World(proc=proc, read_screen=None, grab=None,
                        backend=SimpleNamespace(wait_ready=lambda t, alive=None: (True, "")))

    g = PR.PracticeGame.launch(tmp_path, log=Log(), process=fp, echo=lambda s: None, trace_dir=str(tmp_path),
                               ring="btdb_live", world_factory=world_factory)
    assert g.pid == 77 and made["proc"] is fp.proc
    kw = fp.launched[0]
    assert kw["recorder"] is True and kw["features"] == "trace,ring,screen,input" and kw["ring"] == "btdb_live"
    assert kw["dir"] == str(tmp_path.resolve()) and "allow_matchmaking" not in kw and "allow_private_match" not in kw


# ------------------------------------------------------------------------------------------------------------------
# python -m bloonsim.live.run practice
# ------------------------------------------------------------------------------------------------------------------
class Recorded(PR.PracticeGame):
    order: list = []

    def enter_practice(self, loadout=PR.DEFAULT_LOADOUT):
        Recorded.order.append("enter")
        return super().enter_practice(loadout)

    def leave_match(self, **kw):
        Recorded.order.append("leave")
        return super().leave_match(**kw)

    def quit(self):
        if self.quit_how is None:
            Recorded.order.append("quit")
        return super().quit()


def factory_for(steps, store):
    def factory(nav_dir, **kw):
        Recorded.order.append("launch")
        store["kw"] = kw
        fake = FakeGame(steps)
        trace = FakeTrace(fake, ["DartMonkey", "MortarTower", "DartlingGun", "SniperMonkey"], place_after=999)
        g = Recorded(world(fake, Clock(), trace), nav_dir, Log(), echo=None)
        store["fake"], store["game"] = fake, g
        return g

    return factory


def _practice_args(tmp_path, *extra):
    return ["practice", "--calib", str(tmp_path / "calib.json"), "--trace-dir", str(tmp_path), "--workers", "0",
            "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"),
            "--summary", str(tmp_path / "sum.json"), "--quiet", *extra]


def test_practice_stops_on_an_unknown_screen_and_quits(monkeypatch, tmp_path):
    import bloonsim.live.run as R

    Recorded.order = []
    store = {}
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (340.9, 387.7, 0.9)}),
             S("UNKNOWN", ("CSomethingNewScreen",))]

    def opener(*a, **kw):
        raise AssertionError("the feed was opened without a match")

    lines = []
    rc = R.main(_practice_args(tmp_path, "--armed"), opener=opener, out=lines.append,
                practice_game=factory_for(steps, store))
    assert rc == R.EXIT_NAV, lines
    assert Recorded.order == ["launch", "enter", "quit"] and store["fake"].quit_calls == 1
    nav = tmp_path / "practice_nav"
    assert any(p.name.startswith("unknown_CSomethingNewScreen_") for p in nav.iterdir())
    block = json.loads((tmp_path / "sum.json").read_text())["practice"]
    assert block["entered"] is False and "before the match" in block["stop"] and block["quit"] == "term"
    assert store["kw"]["stop_file"] == tmp_path / "STOP"


def test_practice_refuses_online_flags_and_a_stop_file_before_launching(tmp_path):
    import bloonsim.live.run as R

    Recorded.order = []
    for extra in (["--online"], ["--allow-private"], ["--allow-mode", "Assault"], ["--matches", "2"]):
        assert R.main(_practice_args(tmp_path, "--armed", *extra), out=lambda s: None,
                      practice_game=factory_for([], {})) == R.EXIT_REFUSED
    (tmp_path / "STOP").write_text("")
    assert R.main(_practice_args(tmp_path, "--armed"), out=lambda s: None,
                  practice_game=factory_for([], {})) == R.EXIT_REFUSED
    assert Recorded.order == []
    with pytest.raises(SystemExit):
        R.main(_practice_args(tmp_path, "--loadout", "DartMonkey,Nope"), out=lambda s: None)


@pytest.mark.needs_game_data
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "dry_run"])
def test_practice_launch_enter_guard_backend_loop_leave_quit(monkeypatch, gd, training, tmp_path, armed):
    """The real session code on the planted Training trace (test_run.py's), the loop faked: the guard runs after the
    match is entered, the in-process backend (armed) after the guard, then the loop with --max-ticks, then the leave
    and the quit."""
    import bloonsim.live.loop as L
    import bloonsim.live.run as R
    from test_run import WINDOW, FakeQuartz, _save_calib, _training_opener

    Recorded.order = []
    FakeQuartz.made, FakeQuartz.order = [], Recorded.order
    monkeypatch.setattr(R, "InProcBackend", FakeQuartz)
    inner_guard = R.guard_reader

    def guard(reader, **kw):
        Recorded.order.append("guard")
        return inner_guard(reader, **kw)

    monkeypatch.setattr(R, "guard_reader", guard)
    seen = {}

    class FakeLoop:
        def __init__(self, feed, player, act, clock, **kw):
            Recorded.order.append("loop")
            seen["dry_run"] = act.dry_run
            self.log = SimpleNamespace(session=None)
            self.first_tick = self.last_tick = None

        def run(self, *, seconds=None, max_ticks=None):
            seen["max_ticks"] = max_ticks
            self.first_tick, self.last_tick = 100, 100 + max_ticks
            return {}

        def summary(self):
            return {"decisions": 0}

    monkeypatch.setattr(L, "LiveLoop", FakeLoop)
    monkeypatch.setattr(L, "make_search_player", lambda *a, **kw: SimpleNamespace(forks=None))
    _save_calib(tmp_path / "calib_park.json")
    store = {}
    lines = []
    rc = R.main(_practice_args(tmp_path, "--armed" if armed else "--dry-run", "--calib",
                               str(tmp_path / "calib_{map}.json"), "--max-ticks", "120", "--loadout",
                               "DartMonkey,MortarTower,DartlingGun"),
                opener=_training_opener(gd, training, []), out=lines.append, window_finder=lambda: dict(WINDOW),
                practice_game=factory_for(practice_route(5) + leave_route(), store))
    assert rc == 0, lines
    want = ["launch", "enter", "guard"] + (["backend"] if armed else []) + ["loop", "leave", "quit"]
    assert Recorded.order == want
    assert seen["max_ticks"] == 120 and seen["dry_run"] is (not armed)
    assert FakeQuartz.made == ([True] if armed else [])
    fake = store["fake"]
    assert fake.quit_calls == 1 and fake.cur["classes"] == MM  # left through SURRENDER? and DEFEAT to the menu
    names = [n for n, _ in clicks(store["game"].log)]
    assert names[-3:] == ["hud.quit", "quit.confirm", "end.home"] and "training.ready" in names
    summ = json.loads((tmp_path / "sum.json").read_text())
    assert summ["guard"]["ok"] and summ["armed"] is armed and summ["ended"] == "max ticks 120"
    assert summ["calibration"] == str(tmp_path / "calib_park.json") and summ["calibration_problems"] == []
    assert summ["session"]["cmd"] == "practice"
    block = summ["practice"]
    assert block["entered"] and block["left"] == "ok" and block["quit"] == "term"
    assert block["loadout"] == ["DartMonkey", "MortarTower", "DartlingGun"]
    assert block["loadout_seen"][:3] == ["DartMonkey", "MortarTower", "DartlingGun"]


def test_blind_navigation_uses_fixed_points_when_captures_are_black(tmp_path):
    """E4 armed run 1 (2026-11-02 22:05): the owner on another Space, every capture black, activation refused.
    The practice button and confirm / ready fall back to their fixed points; the run still enters the match."""
    steps = practice_route(n_picker_clicks=4)
    for s in steps:
        s["frame"] = 0  # black
    fake, pg, log = game_over(steps, tmp_path)
    pg.world.trace = FakeTrace(fake, ["DartMonkey", "DartlingGun", "TackTower", "NinjaMonkey"], place_after=999)
    r = pg.enter_practice(["DartlingGun", "DartMonkey"])
    assert r.has(PR.CLASSES["game"]) and fake.cur["classes"] == HUD
    names = clicks(log)
    assert ("battle_school.practice", "fixed") in names and ("training.confirm", "fixed") in names
    pts = {r["name"]: (r["x"], r["y"]) for r in log.kinds("click")}
    assert pts["battle_school.practice"] == PR.PRACTICE_FIXED
    assert all(r.get("blind") for r in log.kinds("find"))
