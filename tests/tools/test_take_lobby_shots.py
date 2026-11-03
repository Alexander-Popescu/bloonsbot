"""``tools/take_lobby_shots.py`` autonomous mode, on a fake game (nothing launches, nothing reaches a game).

The fake game is a list of screens: each input (click / key) moves to the next one, a screen with ``polls`` also moves
on after that many reads of the screen segment; the fake ``locate`` answers from the current screen's ``finds``
(window points + score), the fake detector from its ``detect``; the fake trace reports our loadout and one placed
tower once the game has had ``place_after`` inputs. Captures are written to ``tmp_path`` (tiny frames).

The last test runs the real art locator on the real main-menu shots of ``screen_calibration/btv/shots/`` (git-ignored
real-client data: skipped where the folder or ``assets_local/`` is absent).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence

import numpy as np
import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "take_lobby_shots.py"
_spec = importlib.util.spec_from_file_location("_t_take_lobby_shots", _TOOL)
TL = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = TL  # the tool's dataclasses look their module up
_spec.loader.exec_module(TL)

WIN = SimpleNamespace(x_pt=0.0, y_pt=0.0, w_pt=1089.0, h_pt=770.0, backing_scale=2.0)
MM = ("CMainMenuScreen",)
GAME = ("CGameScreen",)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += max(0.0, float(s))


class FakeGame:
    """Process + backend + screen segment + capture of a planted screen sequence."""

    pid = 4242

    def __init__(self, steps: list[dict]) -> None:
        self.steps = steps
        self.i = 0
        self.reads = 0
        self.inputs: list[tuple] = []
        self.quit_calls = 0
        self._alive = True

    @property
    def cur(self) -> dict:
        return self.steps[self.i]

    def _next(self) -> None:
        if self.i < len(self.steps) - 1:
            self.i += 1
        self.reads = 0

    # backend
    def click(self, x: float, y: float, button: str = "left") -> None:
        self.inputs.append(("click", round(x, 1), round(y, 1)))
        self._next()

    def key(self, name: str) -> None:
        self.inputs.append(("key", name))
        self._next()

    # process
    def alive(self) -> bool:
        return self._alive

    def quit(self, grace_s: float = 10.0) -> str:
        self.quit_calls += 1
        self._alive = False
        return "term"

    # screen segment / capture / art
    def read(self):
        st = self.cur
        r = TL.ScreenRead(st.get("state", "UNKNOWN"), tuple(st.get("classes", ())))
        self.reads += 1
        if st.get("polls") is not None and self.reads >= st["polls"]:
            self._next()
        return r

    def grab(self):
        v = self.cur.get("frame", (self.i * 37) % 256)  # every screen a clearly different frame unless planted
        return np.full((8, 12, 3), v, np.uint8), WIN

    def locate(self, frame, win, template):
        return self.cur.get("finds", {}).get(template)

    def detect(self, frame) -> str:
        return self.cur.get("detect", "UNKNOWN")


class FakeTrace:
    def __init__(self, game: FakeGame, towers: list[str] | None, place_after: int) -> None:
        self.game, self._towers, self.place_after = game, towers, place_after

    def loadout(self):
        return self._towers

    def towers(self) -> int:
        return 1 if len(self.game.inputs) >= self.place_after else 0


class Log:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def row(self, kind: str, **kw) -> dict:
        r = {"kind": kind, **kw}
        self.rows.append(r)
        return r

    def kinds(self, kind: str) -> list[dict]:
        return [r for r in self.rows if r["kind"] == kind]


def world(game: FakeGame, clock: Clock, trace=None, lobby_points=None):
    return TL.World(proc=game, read_screen=game.read, grab=game.grab, backend=game, locate=game.locate,
                    detect=game.detect, popup_button=None, trace=trace, lobby_points=lobby_points or {},
                    sleep=clock.sleep, clock=clock)


def run(game: FakeGame, tmp_path: Path, wanted, trace=None, **kw):
    clock, log = Clock(), Log()
    kw.setdefault("echo", None)
    summary = TL.run_autonomous(world(game, clock, trace, kw.pop("lobby_points", None)), tmp_path, log,
                                wanted=wanted, **kw)
    return summary, log


def S(state: str = "UNKNOWN", classes=(), **kw) -> dict:
    return {"state": state, "classes": classes, **kw}


SETTINGS = (43.6, 628.9, 0.96)
QUICK = (340.9, 387.7, 0.9)
#: run 3 (2026-11-01): Quick Play opens CSelectPlayScreen; run 4: BATTLE ARENAS opens CRoomSelectScreen under the menu
SELECT_PLAY = ("CSelectPlayScreen",)
ARENA = ("CMainMenuScreen", "CRoomSelectScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen")
#: run 13: Training is Battle School (Quick Play's lowest button); its screen class is expected to be CTrainingScreen
SOCIAL = (341.0, 524.8, 0.86)
SCHOOL = ("CTrainingScreen",)
TRAINING = ("CTrainingLobbyScreen",)  # the screen after the practice click (a lobby with a ready button)


def offline_steps() -> list[dict]:
    return [
        S("MAIN_MENU", MM, detect="NEWS"),  # 0: the news panel over the menu -> its fixed BACK
        S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"shared_sheet/settings_icon": SETTINGS}),  # 1
        S("UNKNOWN", ("CSettingsScreen",), finds={"lobby_screen/back_icon": (60.0, 700.0, 0.9)}),  # 2
        S("MAIN_MENU", MM, detect="MAIN_MENU"),  # 3: weekly boards (fixed point)
        S("LEADERBOARD", ("CLeaderboardScreen",)),  # 4: back (fixed point)
        S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),  # 5: Quick Play
        S("UNKNOWN", SELECT_PLAY),  # 6: the mode menu; BATTLE SCHOOL by its fixed point
        S("UNKNOWN", SCHOOL, finds={"lobby_screen/practice_icon": (300.0, 650.0, 0.9)}),  # 7: Battle School
        S("UNKNOWN", TRAINING, finds={"lobby_screen/ready_icon": (900.0, 700.0, 0.92)}),  # 8: the lobby, CONFIRM
        S("UNKNOWN", TRAINING),  # 9: the loadout stage (same class): card, page, card, page, card ...
        S("UNKNOWN", TRAINING),  # 10
        S("UNKNOWN", TRAINING),  # 11
        S("UNKNOWN", TRAINING),  # 12
        S("UNKNOWN", TRAINING),  # 13
        S("UNKNOWN", TRAINING),  # 14: ... then READY! (fixed point: no ready art planted here)
        S("UNKNOWN", GAME),  # 15: in_match; the Mortar's shop card
        S("UNKNOWN", GAME + ("CTowerPlacementScreen",)),  # 16: the field click places it
        S("UNKNOWN", GAME),  # 17: select it
        S("UNKNOWN", GAME + ("CUpgradeScreen",)),  # 18: target panel shot; escape
        S("UNKNOWN", GAME),  # 19: the Quit? flag (fixed point)
        S("UNKNOWN", GAME + ("CQuitPopup",), finds={"lobby_screen/ready_icon": (600.0, 500.0, 0.9)}),  # 20
        S("MAIN_MENU", MM, detect="MAIN_MENU"),  # 21: end_training
    ]


def test_offline_route_happy_path(tmp_path):
    game = FakeGame(offline_steps())
    trace = FakeTrace(game, ["DartMonkey", "MortarTower", "DartlingGun"], place_after=17)
    summary, log = run(game, tmp_path, TL.OFFLINE_SHOTS, trace=trace)

    assert summary["ok"], summary
    assert summary["taken"] == ["settings_version.png", "weekly_leaderboard.png", "in_match.png",
                                "in_match_mortar_target.png", "end_training.png"]
    assert set(summary["skipped"]) == {"in_match_mortar_aim_screen.png"}  # no --mortar-target
    clicks = [(r["name"], r["source"]) for r in log.kinds("click")]
    assert clicks == [
        ("news.back", "fixed"), ("main_menu.settings", "discovered"), ("settings.back", "discovered"),
        ("main_menu.weekly_boards", "fixed"), ("leaderboard.back", "fixed"),
        ("main_menu.quick_play", "discovered"), ("quick_play.battle_school", "fixed"),
        ("battle_school.practice", "discovered"), ("training.confirm", "discovered"),
        ("training.tower_card[0]", "fixed"), ("training.picker_right", "fixed"), ("training.tower_card[1]", "fixed"),
        ("training.picker_right", "fixed"), ("training.tower_card[2]", "fixed"),
        ("training.ready", "fixed"), ("shop[1] MortarTower", "fixed"),
        ("place mortar", "fixed"), ("select mortar", "fixed"), ("hud.quit", "fixed"), ("quit.confirm", "discovered")]
    assert [r["name"] for r in log.kinds("key")] == ["escape"]
    # fixed points are REF_WINDOW points (identity at 1089 x 770); discovered ones are the art's window points
    pts = {r["name"]: (r["x"], r["y"]) for r in log.kinds("click")}
    assert pts["main_menu.weekly_boards"] == TL.WEEKLY_BOARDS and pts["main_menu.settings"] == SETTINGS[:2]
    assert pts["shop[1] MortarTower"] == TL.SHOP_CARDS[1] and pts["place mortar"] == TL.FIELD_POINTS[0]
    assert pts["select mortar"] == TL.FIELD_POINTS[0] and pts["quick_play.battle_school"] == TL.SCHOOL_FIXED
    assert TL.ARENAS_FIXED not in pts.values()
    caps = [r["file"] for r in log.kinds("capture")]
    assert caps == ["settings_version.png", "weekly_leaderboard.png", "nav_battle_school.png",
                    "nav_training_0.png", "nav_training_loadout.png", "in_match.png", "in_match_mortar_target.png", "nav_quit_popup.png",
                    "end_training.png"]
    for f in caps:
        assert (tmp_path / f).is_file()
    index = json.loads((tmp_path / "shots.json").read_text(encoding="utf-8"))
    assert index["in_match.png"]["classes"] == list(GAME) and index["in_match.png"]["frame_w"] == 12
    assert index["nav_battle_school.png"]["diagnostic"] is True
    assert index["nav_battle_school.png"]["classes"] == list(SCHOOL)
    assert log.kinds("school_screen")[0]["classes"] == list(SCHOOL) and log.kinds("school_screen")[0]["training"]
    ts = log.kinds("training_screen")
    assert ts[0]["classes"] == list(TRAINING)
    assert game.quit_calls == 1 and log.kinds("quit")


#: the first real run (2026-11-01, nav.jsonl): splash at 1.6 s, the menu with its two overlay children at 6.1 s, the
#: events panel alone on top at 10.1 s (memscreen state UNKNOWN then: the class was not in the table)
MENU_REAL = ("CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen")
EVENTS = ("CEventsPanelPopup",)


def test_events_panel_over_the_menu_is_dismissed_and_the_run_proceeds(tmp_path):
    steps = [
        S("UNKNOWN", ("CDGSplashScreen",), polls=4),
        S("MAIN_MENU", MENU_REAL, detect="MAIN_MENU", polls=1),  # the panel comes up while the tool settles
        S("UNKNOWN", EVENTS, detect="UNKNOWN", finds={"lobby_screen/back_icon": (68.0, 705.0, 0.93)}),
        S("MAIN_MENU", MENU_REAL, detect="MAIN_MENU", finds={"shared_sheet/settings_icon": SETTINGS}),
        S("UNKNOWN", ("CSettingsScreen",), finds={"lobby_screen/back_icon": (60.0, 700.0, 0.9)}),
        S("MAIN_MENU", MENU_REAL, detect="MAIN_MENU"),
    ]
    game = FakeGame(steps)
    lines: list[str] = []
    summary, log = run(game, tmp_path, ["settings_version.png"], echo=lines.append)
    assert summary["ok"], summary
    assert summary["taken"] == ["settings_version.png"]
    assert [(r["name"], r["source"]) for r in log.kinds("click")] == [
        ("news.back", "discovered"), ("main_menu.settings", "discovered"), ("settings.back", "discovered")]
    ov = log.kinds("overlay")
    assert len(ov) == 1 and ov[0]["classes"] == list(EVENTS) and ov[0]["overlay"] == "news"
    # every screen change is printed (the terminal never shows a stale line)
    assert any("CDGSplashScreen" in s for s in lines) and any("CEventsPanelPopup" in s for s in lines)
    assert any(s.startswith("  overlay on top (CEventsPanelPopup)") for s in lines)
    assert game.quit_calls == 1


def test_events_panel_as_memscreen_news_state():
    from bloonsim.btv import memscreen as M

    assert M.class_state("CEventsPanelPopup") == "NEWS" and M.class_state("CDGSplashScreen") == "LOADING"
    assert TL.Nav.overlay(TL.ScreenRead("NEWS", EVENTS)) and TL.Nav.overlay(TL.ScreenRead("UNKNOWN", EVENTS))
    assert not TL.Nav.overlay(TL.ScreenRead("MAIN_MENU", MENU_REAL))
    assert TL.Nav.overlay(TL.ScreenRead("MAIN_MENU", MENU_REAL), "NEWS")  # the detector's verdict counts too


def test_a_panel_that_never_closes_stops_within_the_menu_timeout(tmp_path):
    assert TL.Timeouts().menu_s <= 30.0
    game = FakeGame([S("UNKNOWN", EVENTS)])  # BACK does nothing
    clock, log, lines = Clock(), Log(), []
    summary = TL.run_autonomous(world(game, clock), tmp_path, log, wanted=["settings_version.png"],
                                echo=lines.append)
    assert not summary["ok"] and "after 4 dismissals" in summary["stop"]
    assert len(log.kinds("overlay")) == 4 and clock.now < 60.0
    assert any(f.name.startswith("unknown_CEventsPanelPopup_") for f in tmp_path.iterdir())
    assert game.quit_calls == 1


def test_waiting_prints_a_line_every_few_seconds(tmp_path):
    game = FakeGame([S("UNKNOWN", ("CDGSplashScreen",))])  # the menu never comes
    clock, log, lines = Clock(), Log(), []
    summary = TL.run_autonomous(world(game, clock), tmp_path, log, wanted=["settings_version.png"],
                                echo=lines.append)
    assert not summary["ok"] and "within 30 s" in summary["stop"]
    waits = [s for s in lines if s.startswith("  waiting for")]
    assert len(waits) >= 6 and "top screen CDGSplashScreen" in waits[0]
    assert clock.now <= 31.0


def test_window_size_scales_fixed_points(tmp_path):
    global WIN
    old = WIN
    WIN = SimpleNamespace(x_pt=0.0, y_pt=0.0, w_pt=1089.0 * 1.5, h_pt=770.0 * 1.5, backing_scale=2.0)
    try:
        game = FakeGame([S("MAIN_MENU", MM, detect="MAIN_MENU"), S("LEADERBOARD", ("CLeaderboardScreen",)),
                         S("MAIN_MENU", MM, detect="MAIN_MENU")])
        summary, log = run(game, tmp_path, ["weekly_leaderboard.png"])
    finally:
        WIN = old
    assert summary["ok"], summary
    c = log.kinds("click")[0]
    assert (c["x"], c["y"]) == (round(TL.WEEKLY_BOARDS[0] * 1.5, 1), round(TL.WEEKLY_BOARDS[1] * 1.5, 1))


def test_unknown_screen_saves_the_shot_and_quits(tmp_path):
    # the settings click changes nothing: the main menu stays -> timeout -> unknown shot, quit, no more input
    game = FakeGame([S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"shared_sheet/settings_icon": SETTINGS}),
                     S("MAIN_MENU", MM, detect="MAIN_MENU")])
    summary, log = run(game, tmp_path, ["settings_version.png", "weekly_leaderboard.png"])
    assert not summary["ok"] and "settings screen" in summary["stop"]
    unk = log.kinds("unknown")
    assert len(unk) == 1 and unk[0]["state"] == "MAIN_MENU"
    shot = unk[0]["screenshot"]
    assert shot.startswith("unknown_MAIN_MENU_") and (tmp_path / shot).is_file()
    assert game.quit_calls == 1
    assert len(game.inputs) == 1  # only the settings click
    assert summary["taken"] == [] and "weekly_leaderboard.png" in summary["missing"]


def test_unmapped_class_names_the_unknown_shot_and_disconnect_stops_at_once(tmp_path):
    game = FakeGame([S("UNKNOWN", ("CSomethingNewScreen",))])
    clock = Clock()
    Nav = TL.Nav(world(game, clock), tmp_path, Log(), wanted=["settings_version.png"], echo=None,
                 timeouts=TL.Timeouts(menu_s=5.0))
    summary = Nav.run()
    assert not summary["ok"]
    assert any(f.name.startswith("unknown_CSomethingNewScreen_") for f in tmp_path.iterdir())

    game = FakeGame([S("DISCONNECT", ("CDisconnectScreen",))])
    clock = Clock()
    summary, log = run(game, tmp_path, ["settings_version.png"])
    assert not summary["ok"] and "DISCONNECT" in summary["stop"]
    assert game.quit_calls == 1


def test_exception_and_ctrl_c_quit_the_game(tmp_path):
    game = FakeGame([S("MAIN_MENU", MM, detect="MAIN_MENU")])

    def boom(*_a):
        raise KeyboardInterrupt

    game.locate = boom  # Ctrl-C while the settings button is looked for
    summary, log = run(game, tmp_path, ["settings_version.png"])
    assert summary["stop"] == "interrupted (Ctrl-C)" and game.quit_calls == 1


def school_route(after=(), school_finds=None, menu_extra=()) -> list[dict]:
    """Main menu -> Quick Play -> (``menu_extra``) -> Battle School (practice art there by default: ``school_finds``
    names the school screen's finds)."""
    finds = {"lobby_screen/practice_icon": (300.0, 650.0, 0.9)} if school_finds is None else school_finds
    return [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),
            S("UNKNOWN", SELECT_PLAY), *menu_extra, S("UNKNOWN", SCHOOL, finds=finds), *after]


def test_no_practice_in_battle_school_stops_without_another_click(tmp_path):
    finds = {"lobby_screen/practice_icon": (300.0, 650.0, 0.45),
             "word:oetztype_30_yellow_grey_stroke:PRACTICE": (300.0, 650.0, 0.88)}
    game = FakeGame(school_route(school_finds=finds))
    summary, log = run(game, tmp_path, ["in_match.png"])
    assert not summary["ok"] and "no practice button in Battle School" in summary["stop"]
    assert [(r["name"], r["source"]) for r in log.kinds("click")] == [
        ("main_menu.quick_play", "discovered"), ("quick_play.battle_school", "fixed")]
    assert game.i == 2 and (tmp_path / "nav_battle_school.png").is_file()
    unk = log.kinds("unknown")[0]
    assert unk["classes"] == list(SCHOOL) and (tmp_path / unk["screenshot"]).is_file()
    assert game.quit_calls == 1


def test_practice_found_by_its_word_in_battle_school(tmp_path):
    finds = {"word:oetztype_30_yellow_grey_stroke:PRACTICE MODE": (300.0, 690.0, 0.95)}
    game = FakeGame(school_route([S("UNKNOWN", MM[:1] + ("CQuickMatchmakingScreen",))], school_finds=finds))
    summary, log = run(game, tmp_path, ["in_match.png"])
    c = log.kinds("click")[-1]
    assert c["name"] == "battle_school.practice" and c["template"] == "word:oetztype_30_yellow_grey_stroke:PRACTICE MODE"
    # Training must be offline: a (public) matchmaking screen after the practice click stops the run
    assert not summary["ok"] and "matchmaking" in summary["stop"] and game.quit_calls == 1


def test_connecting_after_the_practice_click_is_waited_through(tmp_path):
    """Run 13 (2026-11-02): practice -> CONNECTING (CLiNKMatchmakingScreen, a second) -> CLobbyScreen -> ready."""
    steps = school_route([S("UNKNOWN", MM[:1] + ("CLiNKMatchmakingScreen",), polls=2),
                          S("UNKNOWN", ("CLobbyScreen",), finds={"lobby_screen/ready_icon": (900.0, 700.0, 0.92)}),
                          S("UNKNOWN", GAME)])
    game = FakeGame(steps)
    summary, log = run(game, tmp_path, ["in_match.png"])
    assert "in_match.png" in summary["taken"], summary
    names = [r["name"] for r in log.kinds("click")]
    assert names.index("training.confirm") == names.index("battle_school.practice") + 1


def test_school_screen_is_a_new_screen_not_a_child_of_the_mode_menu(tmp_path):
    # a child appearing under CSelectPlayScreen (a highlight) is not the school screen: keep waiting
    game = FakeGame(school_route([S("UNKNOWN", TRAINING, finds={"lobby_screen/ready_icon": (900.0, 700.0, 0.92)}),
                                  S("UNKNOWN", GAME)],
                                 menu_extra=[S("UNKNOWN", SELECT_PLAY + ("CHighlight",), polls=3)]))
    summary, log = run(game, tmp_path, ["in_match.png"])
    assert log.kinds("school_screen")[0]["classes"] == list(SCHOOL)
    assert "in_match.png" in summary["taken"], summary


def test_no_mortar_in_the_loadout_skips_the_mortar_shots(tmp_path):
    steps = school_route([
        S("UNKNOWN", TRAINING, finds={"lobby_screen/ready_icon": (900.0, 700.0, 0.92)}),
        S("UNKNOWN", GAME),
        S("UNKNOWN", GAME + ("CQuitPopup",), finds={"lobby_screen/ready_icon": (600.0, 500.0, 0.9)}),
        S("MAIN_MENU", MM, detect="MAIN_MENU")])
    game = FakeGame(steps)
    summary, log = run(game, tmp_path, ["in_match.png", "in_match_mortar_target.png", "end_training.png"],
                       trace=FakeTrace(game, ["DartMonkey", "BananaFarm", "TackTower"], place_after=99))
    assert summary["ok"], summary
    assert summary["taken"] == ["in_match.png", "end_training.png"]
    assert "no Mortar" in summary["skipped"]["in_match_mortar_target.png"]
    assert not [r for r in log.kinds("click") if "mortar" in r["name"].lower()]


def test_an_unexpected_matchmaking_screen_stops_at_once(tmp_path):
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),
             S("UNKNOWN", ("CLiNKMatchmakingScreen",))]
    game = FakeGame(steps)
    clock, log = Clock(), Log()
    summary = TL.run_autonomous(world(game, clock), tmp_path, log, wanted=["in_match.png"], echo=None)
    assert not summary["ok"] and "matchmaking" in summary["stop"]
    assert [r["name"] for r in log.kinds("click")] == ["main_menu.quick_play"]
    assert game.quit_calls == 1 and clock.now < 15.0  # no 25 s step timeout in the queue


# ---- --arena without --arena-room: the room carousel is paged and saved, nothing else is clicked ----
def carousel(frames: Sequence[int], after=()) -> list[dict]:
    """Main menu -> Quick Play -> the carousel; each left turn shows the next ``frames`` value as its picture."""
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),
             S("UNKNOWN", SELECT_PLAY)]
    steps += [S("UNKNOWN", ARENA, frame=v) for v in frames]
    return steps + list(after)


def test_arena_carousel_stops_when_it_wraps(tmp_path):
    # five pages, then the carousel shows the first one again (run 6): a match with ANY earlier page stops paging
    game = FakeGame(carousel([10, 60, 110, 160, 210, 10, 60]))
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True)
    assert not summary["ok"] and "--arena-room" in summary["stop"] and "5 carousel page(s)" in summary["stop"]
    names = [r["name"] for r in log.kinds("click")]
    assert names == ["main_menu.quick_play", "quick_play.battle_arenas"] + ["arena.page_left"] * 5
    assert all((r["x"], r["y"]) == TL.ARENA_LEFT for r in log.kinds("click")[2:])
    assert log.kinds("arena_wrap")[0]["same_as"] == 0
    for f in ["nav_arena.png"] + [f"nav_arena_{k}.png" for k in range(1, 6)]:
        assert (tmp_path / f).is_file()
    assert game.quit_calls == 1


def test_arena_carousel_page_cap(tmp_path):
    game = FakeGame(carousel([5 + 20 * k for k in range(12)]))
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True)
    assert not summary["ok"] and f"{TL.MAX_ARENA_PAGES} carousel page(s)" in summary["stop"]
    names = [r["name"] for r in log.kinds("click")]
    assert names.count("arena.page_left") == TL.MAX_ARENA_PAGES - 1
    assert set(names) == {"main_menu.quick_play", "quick_play.battle_arenas", "arena.page_left"}
    assert game.quit_calls == 1


def test_arena_page_turn_that_leaves_the_screen_stops(tmp_path):
    game = FakeGame(carousel([10], after=[S("UNKNOWN", ("CLiNKMatchmakingScreen",))]))
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True)
    assert not summary["ok"] and "left the arena screen" in summary["stop"]
    assert [r["name"] for r in log.kinds("click")][-1] == "arena.page_left" and game.quit_calls == 1


def test_quick_play_that_queues_stops_before_battle_arenas(tmp_path):
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),
             S("UNKNOWN", ("CLiNKMatchmakingScreen",))]
    game = FakeGame(steps)
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True)
    assert not summary["ok"] and "matchmaking" in summary["stop"]
    assert [r["name"] for r in log.kinds("click")] == ["main_menu.quick_play"]
    assert game.quit_calls == 1


def test_arena_is_off_by_default(tmp_path):
    assert not set(TL.ARENA_SHOTS) & set(TL.OFFLINE_SHOTS)
    game = FakeGame([S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (341.0, 388.0, 0.9)})])
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS))  # arena shots wanted, but arena=False
    assert summary["ok"] and summary["taken"] == []
    assert game.inputs == [] and game.quit_calls == 1


def test_wanted_list_of_main(monkeypatch):
    seen = {}

    def fake_autonomous(a, wanted):
        seen["wanted"], seen["arena"] = wanted, a.arena
        return 0

    monkeypatch.setattr(TL, "autonomous", fake_autonomous)
    assert TL.main([]) == 0
    assert set(seen["wanted"]) == set(TL.OFFLINE_SHOTS) and seen["arena"] is False
    assert TL.main(["--arena"]) == 0
    assert set(seen["wanted"]) == set(TL.OFFLINE_SHOTS) | set(TL.ARENA_SHOTS)
    assert TL.main(["--only", "end_win.png"]) == 2  # guided only: nothing autonomous


def arena_steps() -> list[dict]:
    return [
        S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": (341.0, 388.0, 0.9)}),  # 0
        S("UNKNOWN", SELECT_PLAY, finds={"main_menu/icon_championship": (540.0, 364.0, 0.88)}),  # 1
        S("UNKNOWN", ARENA),  # 2: the room (--arena-room)
        S("UNKNOWN", ("CLiNKMatchmakingScreen",), polls=3),  # 3: queue
        S("UNKNOWN", ("CLobbyScreen",), finds={"lobby_screen/ready_icon": (900.0, 700.0, 0.9)}),  # 4
        S("UNKNOWN", ("CLobbyScreen", "CCountdown"), polls=2),  # 5: lobby_wait
        S("UNKNOWN", (), polls=4, detect="UNKNOWN"),  # 6: the recorder went dormant: no classes
        S("UNKNOWN", (), detect="END_GAME"),  # 7: the defeat screen (detector)
    ]


def test_arena_route_sends_no_input_after_ready(tmp_path):
    game = FakeGame(arena_steps())
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True, arena_room=(300.0, 650.0))
    assert summary["ok"], summary
    assert summary["taken"] == ["lobby_loadout.png", "lobby_wait.png", "end_loss.png"]
    assert set(summary["skipped"]) == {"lobby_tower_select.png", "lobby_power_select.png"}
    names = [r["name"] for r in log.kinds("click")]
    assert names == ["main_menu.quick_play", "quick_play.battle_arenas", "arena.room", "lobby.ready"]
    ready_at = [i for i, r in enumerate(log.rows) if r["kind"] == "click" and r["name"] == "lobby.ready"][0]
    after = [r for r in log.rows[ready_at + 1:] if r["kind"] in ("click", "key")]
    assert after == [] and len(game.inputs) == 4
    assert log.kinds("input_closed")
    assert game.quit_calls == 1


def test_arena_lobby_slots_from_the_click_map_then_closed_input(tmp_path):
    steps = arena_steps()
    lobby = steps[4]
    steps[4:5] = [lobby, S("UNKNOWN", ("CLobbyScreen", "CTowerList")), dict(lobby),
                  S("UNKNOWN", ("CLobbyScreen", "CPowerList")), dict(lobby)]
    game = FakeGame(steps)
    pts = {"slot[0]": (200.0, 500.0), "power_slot[0]": (600.0, 500.0)}
    summary, log = run(game, tmp_path, list(TL.ARENA_SHOTS), arena=True, arena_room=(300.0, 650.0),
                       lobby_points=pts)
    assert summary["ok"], summary
    assert summary["taken"] == ["lobby_loadout.png", "lobby_tower_select.png", "lobby_power_select.png",
                                "lobby_wait.png", "end_loss.png"]
    seq = [(r["kind"], r.get("name")) for r in log.rows if r["kind"] in ("click", "key")]
    assert seq[-5:] == [("click", "lobby.slot[0]"), ("key", "escape"), ("click", "lobby.power_slot[0]"),
                        ("key", "escape"), ("click", "lobby.ready")]


def test_input_after_close_is_refused(tmp_path):
    game = FakeGame([S("MAIN_MENU", MM)])
    nav = TL.Nav(world(game, Clock()), tmp_path, Log(), wanted=[], echo=None)
    nav.input_closed = True
    with pytest.raises(TL.InputClosed):
        nav.click(1.0, 2.0, "x", "option")
    with pytest.raises(TL.InputClosed):
        nav.key("escape")
    assert game.inputs == []


# ----------------------------------------------------------------------------------------------------------------------
# the art locator on the real main-menu shots (git-ignored real-client data)
# ----------------------------------------------------------------------------------------------------------------------
def _shots_dir() -> Path | None:
    root = Path(__file__).resolve().parents[2]
    for base in (root, root.parents[1]):  # the checkout, or the main checkout of a wt/<branch> worktree
        d = base / "screen_calibration" / "btv" / "shots"
        if d.is_dir() and list(d.glob("*_state_MAIN_MENU.png")):
            return d
    return None


#: (template, window point) on the 1089 x 770 main menu: the art the run clicks, at the fixed fallback points
MENU_BUTTONS = (("shared_sheet/settings_icon", TL.SETTINGS_FIXED), ("lobby_screen/play_with_friends_icon",
                TL.SOCIAL_FIXED), ("lobby_screen/play_icon", TL.QUICK_FIXED),
                ("lobby_screen/battles_tv_icon", (743.8, 592.5)))


def test_real_main_menu_buttons_are_found_by_their_art():
    d = _shots_dir()
    if d is None:
        pytest.skip("screen_calibration/btv/shots (real main-menu shots) absent")
    from bloonsim.btv import screenstate as ss
    from bloonsim.screen.art import default_art
    from bloonsim.screen.imaging import load_png

    if not default_art().available:
        pytest.skip("assets_local/ not extracted")
    det = ss.Detector()
    for p in sorted(d.glob("*_state_MAIN_MENU.png")):
        frame = load_png(p, "RGB")
        k = frame.shape[1] / TL.REF_WINDOW[0]
        assert det.detect(frame).state == "MAIN_MENU", p.name
        for tpl, (x, y) in MENU_BUTTONS:
            h = det.locate(frame, tpl)
            assert h is not None and h.score >= TL.FIND_SCORE, (p.name, tpl, h)
            cx, cy = h.centre
            assert abs(cx / k - x) < 6 and abs(cy / k - y) < 6, (p.name, tpl, cx / k, cy / k)
        # the practice button is not on the main menu (run 3: it is on the Battle Arenas screen)
        h = det.locate(frame, "lobby_screen/practice_icon")
        assert h is None or h.score < TL.FIND_SCORE


def test_wait_window_onscreen_activates_once_then_finds_the_window():
    """Run 2 (2026-11-01 23:16): the main menu was reached but the on-screen window list had no game window (the
    game on another Space). The helper brings the game to the front once after 2 s, then keeps polling."""
    clock = Clock()
    seen: list = []
    acts: list = []

    def find(pid=None):
        seen.append(clock.now)
        return {"id": 7, "w": 1089.0} if acts and clock.now >= acts[0] + 1.0 else None

    def sleep(s):
        clock.now += s

    w = TL.wait_window_onscreen(4242, find, timeout_s=20.0, activate=lambda pid: acts.append(clock.now), sleep=sleep,
                                clock=clock)
    assert w["id"] == 7
    assert len(acts) == 1 and 2.0 <= acts[0] < 3.0
    assert clock.now < 5.0


def test_wait_window_onscreen_times_out_with_a_clear_reason():
    clock = Clock()
    acts: list = []

    def sleep(s):
        clock.now += s

    with pytest.raises(RuntimeError, match="not on screen after 20 s"):
        TL.wait_window_onscreen(1, lambda pid=None: None, timeout_s=20.0, activate=lambda pid: acts.append(pid),
                                sleep=sleep, clock=clock)
    assert acts == [1]


def test_wait_window_onscreen_without_pid_never_activates():
    clock = Clock()
    calls: list = []

    def sleep(s):
        clock.now += s

    with pytest.raises(RuntimeError):
        TL.wait_window_onscreen(None, lambda: None, timeout_s=3.0, activate=lambda pid: calls.append(pid), sleep=sleep,
                                clock=clock)
    assert calls == []


def test_wait_window_onscreen_falls_back_to_a_window_that_exists_off_screen():
    """Run 5 (2026-11-02 16:04): the menu was reached but the on-screen list never showed the window; it existed in
    the all-windows list (other Space / off-screen position). After 6 s that window is returned for capture."""
    clock = Clock()
    acts: list = []

    def sleep(s):
        clock.now += s

    w = TL.wait_window_onscreen(9, lambda pid=None: None, timeout_s=20.0, activate=lambda pid: acts.append(pid),
                                sleep=sleep, clock=clock,
                                find_all=lambda pid=None: {"id": 3, "x": -1800.0, "y": 50.0, "w": 1089.0, "h": 770.0})
    assert w["id"] == 3
    assert acts == [9]
    assert 6.0 <= clock.now < 8.0

