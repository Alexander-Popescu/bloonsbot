"""A fake game for the practice navigator (``bloonsim.live.practice``) and ``tools/take_lobby_shots.py``: nothing
launches, nothing reaches a game.

The fake game is a list of screens: each input (click / key) moves to the next one, a screen with ``polls`` also moves
on after that many reads of the screen segment; the fake ``locate`` answers from the current screen's ``finds``
(window points + score), the fake detector from its ``detect``; the fake trace reports our loadout and one placed
tower once the game has had ``place_after`` inputs. Captures are tiny frames.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from bloonsim.live.practice import ScreenRead, World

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

    def __init__(self, steps: list[dict], win: SimpleNamespace = WIN) -> None:
        self.steps = steps
        self.win = win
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
    def read(self) -> ScreenRead:
        st = self.cur
        r = ScreenRead(st.get("state", "UNKNOWN"), tuple(st.get("classes", ())))
        self.reads += 1
        if st.get("polls") is not None and self.reads >= st["polls"]:
            self._next()
        return r

    def grab(self):
        # every screen a clearly different frame unless planted; never black (mean < BLACK_MEAN = blind) unless
        # a test plants frame=0 on purpose
        v = self.cur.get("frame")
        v = 40 + (self.i * 37) % 200 if v is None else (0 if v == 0 else min(255, 40 + v))
        return np.full((8, 12, 3), v, np.uint8), self.win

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

    def close(self) -> None:
        pass


def world(game: FakeGame, clock: Clock, trace=None, lobby_points=None) -> World:
    return World(proc=game, read_screen=game.read, grab=game.grab, backend=game, locate=game.locate,
                 detect=game.detect, popup_button=None, trace=trace, lobby_points=lobby_points or {},
                 sleep=clock.sleep, clock=clock)


def S(state: str = "UNKNOWN", classes=(), **kw) -> dict:
    return {"state": state, "classes": classes, **kw}


QUICK = (340.9, 387.7, 0.9)
SELECT_PLAY = ("CSelectPlayScreen",)
SCHOOL = ("CTrainingScreen",)
READY_ART = {"lobby_screen/ready_icon": (900.0, 700.0, 0.92)}
#: the real classes of runs 13-17 (nav.jsonl 2026-11-02), the menu's two overlay children left out
LOBBY = MM + ("CLobbyScreen",)
CONNECTING = MM + ("CLiNKMatchmakingScreen",)
HUD = ("CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CIncomeBoostScreen_Tablet",
       "CInGameBorders")
SURRENDER = HUD[:4] + ("CConfirmationScreen", "CInGameBorders")
END = HUD[:4] + ("CEndGameScreen", "CInGameBorders")


def practice_route(n_picker_clicks: int = 5) -> list[dict]:
    """Main menu -> Quick Play -> Battle School -> practice -> CONNECTING -> the lobby (CONFIRM by its art) -> the
    loadout stage (``n_picker_clicks`` inputs: cards and page turns) -> READY! (fixed point) -> the HUD."""
    steps = [S("MAIN_MENU", MM, detect="MAIN_MENU", finds={"lobby_screen/play_icon": QUICK}),
             S("MAIN_MENU", SELECT_PLAY),
             S("MAIN_MENU", SCHOOL, finds={"lobby_screen/practice_icon": (319.8, 541.8, 0.82)}),
             S("MAIN_MENU", CONNECTING, polls=2),
             S("MAIN_MENU", LOBBY, finds=READY_ART)]
    steps += [S("MAIN_MENU", LOBBY) for _ in range(n_picker_clicks + 1)]
    return steps + [S("UNKNOWN", HUD)]


def leave_route() -> list[dict]:
    """The HUD's Quit? flag -> SURRENDER? (YES by its fixed point) -> DEFEAT (home art) -> the main menu."""
    return [S("POPUP", SURRENDER),
            S("END_GAME", END, finds={"in_game_pop_ups/home_icon": (136.8, 688.9, 0.83)}),
            S("MAIN_MENU", MM, detect="MAIN_MENU")]
