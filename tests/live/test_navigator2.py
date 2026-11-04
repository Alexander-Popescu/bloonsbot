"""Navigator2 over a fake UI tree (tests/live/fixtures/ui/nav_*.json): every goal's happy path, popups interrupting
every goal, wrong picks, picker paging, unknown screens, stuck, pacing, and a replay of E10 match 3's route."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from bloonsim.btv.session import SessionLog
from bloonsim.live import navigator2 as N
from bloonsim.live import screens as S
from bloonsim.live.practice import PICKER_COLUMNS

ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "game_data" / "live_sessions").is_dir() and (ROOT.parents[1] / "game_data" / "live_sessions").is_dir():
    ROOT = ROOT.parents[1]  # a worktree under wt/: the session logs are git-ignored, read the main checkout's
FIX = Path(__file__).parent / "fixtures" / "ui"
MENUS = json.loads((FIX / "nav_menus.json").read_text(encoding="utf-8"))["screens"]
POPUPS = json.loads((FIX / "nav_popups.json").read_text(encoding="utf-8"))["popups"]
LOBBY = json.loads((FIX / "nav_lobby.json").read_text(encoding="utf-8"))
MATCH3 = json.loads((FIX / "nav_match3_sequence.json").read_text(encoding="utf-8"))
ICON = {t: S.TOWERS[t][0] + "_icon" for t in S.TOWERS}
LOADOUT = ["BananaFarm", "Bloonchipper", "MonkeyAce"]
ROOMS = [("Yellow Stadium", False), ("Yellow Stadium", True), ("White Wasteland", False), ("Purple Palace", False),
         ("Silver Sanctum", False), ("Gold Garden", False), ("Diamond Dome", False)]


# ======================================================================================================================
# the fake tree (the interface of bloonsim/live/ui_tree.py: Snapshot(tick, widgets), Widget(...), top_screen, popups)
# ======================================================================================================================
@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.x + self.w and self.y <= y <= self.y + self.h


@dataclass
class W:
    path: tuple
    cls: str
    name: str
    text: str
    rect: Rect
    visible: bool = True
    enabled: bool = True
    depth: int = 2
    extra: dict = field(default_factory=dict)
    on: Any = None  # the fake's click handler (not part of the interface)


class Snap:
    def __init__(self, tick: int, widgets: list[W], top: str, popups: list[W]) -> None:
        self.tick = tick
        self.widgets = widgets
        self._top = top
        self._popups = popups

    def find(self, cls=None, name=None, text=None, pred=None) -> list[W]:
        return [w for w in self.widgets if (cls is None or w.cls == cls) and (name is None or w.name == name)
                and (text is None or w.text == text) and (pred is None or pred(w))]

    def top_screen(self) -> str:
        return self._top

    def popups(self) -> list[W]:
        return list(self._popups)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += max(0.0, float(s))


class FakeLobby:
    def __init__(self, columns=PICKER_COLUMNS, intro_s: float = 3.0, timer_s: float = 30.0, misroute=None,
                 misroute_always=None, prefill=()) -> None:
        self.columns = list(columns)
        self.intro_s, self.timer_s = intro_s, timer_s
        self.misroute0 = dict(misroute or {})
        self.always = dict(misroute_always or {})
        self.prefill = list(prefill)
        self.g = LOBBY["card_grid"]

    def enter(self, t: float, practice: bool) -> None:
        self.t0, self.practice = t, practice
        self.stage = "map" if practice else "pick"
        self.page = 0
        self.slots: list[str | None] = (self.prefill + [None, None, None])[:3]
        self.ready_t: float | None = None
        self.misroute = dict(self.misroute0)
        self.picks: list[str] = []

    def picker_up(self, now: float) -> bool:
        return self.stage == "pick" and now - self.t0 >= (0.5 if self.practice else self.intro_s)

    def remaining(self, now: float) -> float:
        return self.timer_s - (now - self.t0)

    def start_col(self) -> int:
        return min(self.g["step"] * self.page, len(self.columns) - self.g["view"])

    def max_page(self) -> int:
        return math.ceil((len(self.columns) - self.g["view"]) / self.g["step"])

    def widgets(self, now: float) -> list[W]:
        base = ("root", "CLobbyScreen")
        out: list[W] = []
        for b in LOBBY["buttons"]:
            if b.get("practice_map_stage") and self.stage != "map":
                continue
            if b["name"] == "ready_button" and self.stage != "pick":
                continue
            en = not (b["name"] == "ready_button" and self.ready_t is not None)
            out.append(W(base + (b["name"],), "CButton", b["name"], b["text"], Rect(*b["rect"]), enabled=en,
                         on=b.get("on_click")))
        if not self.practice:
            t = LOBBY["timer"]
            out.append(W(base + (t["name"],), "CLabel", t["name"], str(max(0, math.ceil(self.remaining(now)))),
                         Rect(*t["rect"])))
        if self.stage != "pick":
            return out
        for i, s in enumerate(LOBBY["slots"]):
            tower = self.slots[i] if i < 3 else None
            out.append(W(base + (s["name"],), "CButton", s["name"], "" if tower else ("?" if i == 3 else str(i + 1)),
                         Rect(*s["rect"]), extra={"icon": ICON[tower]} if tower else {}, on=f"@slot:{i}"))
        if not self.picker_up(now):
            return out
        p = LOBBY["panel"]
        panel = base + (p["name"],)
        out.append(W(panel, "CPanel", p["name"], "", Rect(*p["rect"]), depth=2))
        for side in ("left", "right"):
            a = LOBBY["arrows"][side]
            out.append(W(panel + (a["name"],), "CButton", a["name"], "", Rect(*a["rect"]), depth=3,
                         on=f"@picker_{side}"))
        start = self.start_col()
        for c, col in enumerate(self.columns):
            for r, tower in enumerate(col):
                if tower is None:
                    continue
                vis = start <= c < start + self.g["view"]
                x = self.g["x0"] + self.g["dx"] * (c - start) if vis else -500.0
                name = f"tower_card_{2 * c + r}"
                out.append(W(panel + (name,), "CButton", name, "", Rect(x, self.g["y"][r], self.g["w"], self.g["h"]),
                             visible=vis, depth=3, extra={"icon": ICON[tower]}, on=f"@card:{tower}"))
        return out

    def pick(self, tower: str) -> None:
        tower = self.always.get(tower) or self.misroute.pop(tower, tower)
        self.picks.append(tower)
        if tower in self.slots or None not in self.slots:
            return
        self.slots[self.slots.index(None)] = tower

    def unpick(self, i: int) -> None:
        if i < 3:
            self.slots[i] = None


class FakeGame:
    """The game behind the fake tree: screens from the fixtures, a modal popup slot, timed transitions, the lobby and
    the room carousel. It is both the tree (``snapshot``) and the input (``click / key / move``)."""

    def __init__(self, start: str, clock: Clock, *, queue_s: Any = 40.0, rules: bool = True, rooms=ROOMS,
                 room_view: int = 4, lobby: FakeLobby | None = None, available_after: float = 0.0) -> None:
        self.clock = clock
        self.queue = list(queue_s) if isinstance(queue_s, (list, tuple)) else None
        self.queue_s = queue_s if self.queue is None else 0.0
        self.rules = rules
        self.rooms = list(rooms)
        self.room_view = room_view
        self.lobby = lobby or FakeLobby()
        self.available_after = available_after
        self.popup: str | None = None
        self.scheduled: list[tuple[float, str]] = []
        self.clicks: list[tuple[float, float, float, str]] = []
        self.keys: list[tuple[float, str]] = []
        self.visited: list[list[str]] = []
        self.entered_rooms: list[str] = []
        self.offset = (0.0, 0.0)
        self.tick = 0
        self.goto(start)

    # ---- state ----
    def stack(self) -> list[str]:
        return list(LOBBY["stack"]) if self.screen.startswith("lobby") else list(MENUS[self.screen]["stack"])

    def goto(self, sid: str) -> None:
        self.screen = sid
        self.entered_t = self.clock()
        st = self.stack()
        if not self.visited or self.visited[-1] != st:
            self.visited.append(st)
        if sid.startswith("lobby"):
            self.lobby.enter(self.clock(), practice=(sid == "lobby_practice"))
        if sid == "matchmaking" and self.queue is not None:
            self.queue_s = self.queue.pop(0) if self.queue else 5.0
        if sid == "game" and self.rules:
            self.popup = "rules"

    def inject(self, popup: str, at: float) -> None:
        self.scheduled.append((at, popup))

    def _advance(self) -> None:
        now = self.clock()
        for item in list(self.scheduled):
            if now >= item[0] and self.popup is None:
                self.popup = item[1]
                self.scheduled.remove(item)
        for _ in range(4):
            spec = MENUS.get(self.screen, {})
            after = spec.get("after")
            if after is not None:
                s = self.queue_s if after["s"] == "queue" else after["s"]
                if now - self.entered_t >= s:
                    self.goto(after["goto"])
                    continue
            if self.screen.startswith("lobby"):
                lb = self.lobby
                if lb.ready_t is not None and now - lb.ready_t >= 2.0:
                    self.goto("loading")
                    continue
                if not lb.practice and lb.remaining(now) <= 0:
                    self.goto("loading")
                    continue
            break

    # ---- the tree ----
    def widgets(self) -> list[W]:
        out: list[W] = []
        for cls in self.stack():
            out.append(W(("root", cls), cls, cls, "", Rect(0, 0, 1089, 770), depth=1))
        spec = MENUS.get(self.screen)
        if spec is not None:
            for b in spec["widgets"]:
                out.append(W(("root", b["under"], b["name"]), "CButton", b["name"], b["text"], Rect(*b["rect"]),
                             on=b.get("on_click")))
        if self.screen == "rooms":
            out.extend(self.room_widgets())
        if self.screen.startswith("lobby"):
            out.extend(self.lobby.widgets(self.clock()))
        out.extend(self.popup_widgets())
        dx, dy = self.offset
        if dx or dy:
            for w in out:
                w.rect = Rect(w.rect.x + dx, w.rect.y + dy, w.rect.w, w.rect.h)
        return out

    def popup_widgets(self) -> list[W]:
        if self.popup is None:
            return []
        p = POPUPS[self.popup]
        root = ("popup", p["cls"])
        out = [W(root, p["cls"], p["cls"], "", Rect(150, 120, 800, 560), depth=1)]
        for b in p["widgets"]:
            out.append(W(root + (b["name"],), "CButton", b["name"], b["text"], Rect(*b["rect"]), on=b.get("on_click")))
        return out

    def room_widgets(self) -> list[W]:
        out = []
        for k, (name, club) in enumerate(self.rooms):
            j = k - self.room_view
            vis = 0 <= j < 3
            x = 40.0 + 368.0 * j if vis else -2000.0
            card = ("root", "CRoomSelectScreen", f"room_card_{k}")
            out.append(W(card, "CPanel", f"room_card_{k}", "", Rect(x, 100, 330, 450), visible=vis))
            out.append(W(card + ("room_title",), "CLabel", "room_title", name, Rect(x + 20, 150, 290, 40),
                         visible=vis, depth=3))
            if club:
                out.append(W(card + ("club_label",), "CLabel", "club_label", "CLUB ARENA", Rect(x + 20, 110, 290, 30),
                             visible=vis, depth=3))
            out.append(W(card + ("enter_button",), "CButton", "enter_button", "Entry Cost 5",
                         Rect(x + 60, 430, 200, 50), visible=vis, depth=3, on=f"@enter:{k}"))
        return out

    def snapshot(self) -> Snap | None:
        if self.clock() < self.available_after:
            return None
        self._advance()
        self.tick += 1
        ws = self.widgets()
        pops = [w for w in ws if w.path[0] == "popup" and len(w.path) == 2]
        top = self.stack()[0]
        if self.popup is not None and POPUPS[self.popup]["screen_like"]:
            top = POPUPS[self.popup]["cls"]
        if self.popup is not None and not POPUPS[self.popup]["screen_like"]:
            pops = [w for w in pops]  # reported by popups() only (its class is not screen-like)
        return Snap(self.tick, ws, top, pops)

    # ---- the input ----
    def click(self, x: float, y: float) -> None:
        self._advance()
        ws = self.widgets()
        if self.popup is not None:
            cands = [w for w in ws if w.path[0] == "popup" and len(w.path) > 2]
        else:
            cands = [w for w in ws if w.path[0] == "root" and len(w.path) > 2]
        hit = [w for w in cands if w.visible and w.enabled and w.rect.contains(x, y)]
        hit = [w for w in hit if w.on is not None] or hit  # buttons are drawn over their panels
        name = hit[-1].name if hit else ""
        self.clicks.append((self.clock(), x, y, name))
        if hit:
            self.apply(hit[-1].on)

    def key(self, name: str) -> None:
        self.keys.append((self.clock(), name))
        if self.popup is None and name == "Escape":
            esc = MENUS.get(self.screen, {}).get("on_escape")
            if esc:
                self.goto(esc)

    def move(self, x: float, y: float) -> None:
        pass

    def apply(self, on: Any) -> None:
        if on is None:
            return
        if on == "dismiss":
            self.popup = None
        elif on.startswith("goto:"):
            self.popup = None
            self.goto(on[5:])
        elif on == "@ready":
            self.lobby.ready_t = self.clock()
        elif on == "@confirm":
            self.lobby.stage, self.lobby.t0 = "pick", self.clock()
        elif on in ("@picker_left", "@picker_right"):
            lb = self.lobby
            lb.page = max(0, min(lb.max_page(), lb.page + (1 if on.endswith("right") else -1)))
        elif on.startswith("@card:"):
            self.lobby.pick(on[6:])
        elif on.startswith("@slot:"):
            self.lobby.unpick(int(on[6:]))
        elif on in ("@room_left", "@room_right"):
            self.room_view = max(0, min(len(self.rooms) - 3, self.room_view + (1 if on.endswith("right") else -1)))
        elif on.startswith("@enter:"):
            k = int(on[7:])
            self.entered_rooms.append(f"{self.rooms[k][0]}{' (club)' if self.rooms[k][1] else ''}")
            self.goto("matchmaking")
        elif on.startswith("@popup:"):
            self.popup = on[7:]
        else:
            self.goto(on)


def make(start: str = "splash", *, cfg: N.NavConfig | None = None, fallback=None, quit_game=None, **kw: Any):
    clock = Clock()
    game = FakeGame(start, clock, **kw)
    log = SessionLog(None)
    nav = N.Navigator2(game, game, clock=clock, sleep=clock.sleep, log=log, config=cfg or N.NavConfig(),
                       fallback=fallback, quit_game=quit_game)
    return game, nav, log


def paced(game: FakeGame) -> bool:
    times = sorted([c[0] for c in game.clicks] + [k[0] for k in game.keys])
    return all(b - a >= 0.5 - 1e-9 for a, b in zip(times, times[1:]))


def clicked(game: FakeGame) -> list[str]:
    return [c[3] for c in game.clicks]


# ======================================================================================================================
# the catalogue
# ======================================================================================================================
def snap_of(stack: list[str], popups: list[str] = ()) -> Snap:
    ws = [W(("root", c), c, c, "", Rect(0, 0, 1089, 770), depth=1) for c in stack]
    pw = [W(("popup", c), c, c, "", Rect(100, 100, 500, 400), depth=1) for c in popups]
    return Snap(1, ws + pw, stack[0] if stack else "", pw)


@pytest.mark.parametrize("stack,role", [
    (["CDGSplashScreen"], "splash"),
    (["CTransitionScreen"], "loading"),
    (["CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "menu"),
    (["CMainMenuScreen", "CSelectPlayScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "select_play"),
    (["CMainMenuScreen", "CRoomSelectScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "room_select"),
    (["CMainMenuScreen", "CTrainingScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "training"),
    (["CMainMenuScreen", "CLiNKMatchmakingScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "matchmaking"),
    (["CMainMenuScreen", "CLiNKMatchmakingScreen", "CLobbyScreen", "CTitleOverlayScreen",
      "CPlayerStatsOverlayScreen"], "lobby"),
    (["CMainMenuScreen", "CLobbyScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"], "lobby"),
    (["CLobbyScreen"], "rematch_lobby"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CIncomeBoostScreen_Tablet",
      "CInGameBorders"], "game"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
      "CTowerUpgradeScreen_Tablet", "CEndGameScreen", "CInGameBorders"], "end"),
    (["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
      "CCannedChatScreen", "CRuleSetPopup", "CInGameBorders"], "popup_rules"),
    (["CCrossPromoPopup"], "popup_news"),
    (["CMainMenuScreen", "CEventsPanelPopup"], "popup_news"),
    (["CMainMenuScreen", "CStoreScreen"], "unknown"),
    (["CWeirdScreen"], "unknown"),
    (["CMainMenuScreen", "CLevelUpPopup"], "popup_reward"),
    (["CMainMenuScreen", "CSomeNewPopup"], "popup_generic"),
    (["CMainMenuScreen", "CDisconnectScreen"], "popup_disconnect"),
    (["CMainMenuScreen", "CSettingsScreen", "CTitleOverlayScreen"], "menu_sub"),
])
def test_classify_every_logged_stack(stack, role):
    c = S.default_catalogue().classify(snap_of(stack))
    assert c.role == role, c.record()


def test_classify_popup_over_screen_keeps_the_screen_role():
    c = S.default_catalogue().classify(snap_of(["CGameScreen", "CGameHudScreen_Tablet", "CRuleSetPopup"]))
    assert (c.role, c.screen_role, c.popup_cls) == ("popup_rules", "game", "CRuleSetPopup")
    c = S.default_catalogue().classify(snap_of(["CMainMenuScreen"], popups=["CMysteryDialog"]))
    assert (c.role, c.popup_cls, c.popup_spec) == ("popup_generic", "CMysteryDialog", None)


def test_unknown_hud_child_in_a_match_is_not_unknown():
    c = S.default_catalogue().classify(snap_of(["CGameScreen", "CGameHudScreen_Tablet", "CNewThingScreen_Tablet"]))
    assert c.role == "game" and c.unknown == ("CNewThingScreen_Tablet",)


def test_every_class_of_the_session_logs_is_known():
    logs = sorted((ROOT / "game_data" / "live_sessions").glob("*/nav/nav.jsonl"))
    if not logs:
        pytest.skip("no session logs in this checkout")
    cat = S.default_catalogue()
    for p in logs:
        for line in p.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row.get("kind") == "state" and row.get("classes"):
                c = cat.classify(snap_of(row["classes"]))
                assert c.role != "unknown", (p, row["classes"])


def test_tower_names_from_names_icons_and_text():
    assert S.tower_in("tower_card_BananaFarm") == "BananaFarm"
    assert S.tower_in("banana_farm_icon") == "BananaFarm"
    assert S.tower_in("Banana Farm") == "BananaFarm"
    assert S.tower_in("apprentice_icon") == "MonkeyApprentice"  # not IceTower
    assert S.tower_in("ice_icon") == "IceTower"
    assert S.tower_in("dartling_gun_icon") == "DartlingGun"  # not DartMonkey
    assert S.tower_in("monkey_ace_icon") == "MonkeyAce"
    assert S.tower_in("tower_card_7") is None
    assert S.tower_of(W(("a",), "CButton", "tower_card_3", "", Rect(0, 0, 1, 1), extra={"icon": "bloonchipper_icon"})) \
        == "Bloonchipper"
    assert S.check_tower("Farm".join(["Banana", ""])) == "BananaFarm"
    with pytest.raises(ValueError):
        S.check_tower("Catapult")


def test_word_match_tokens():
    b = W(("p",), "CButton", "btnBack", "", Rect(0, 0, 1, 1))
    assert S.word_match(b, "back") and not S.word_match(b, "no")
    n = W(("p",), "CButton", "notification", "", Rect(0, 0, 1, 1))
    assert not S.word_match(n, "no")
    assert S.word_match(W(("p",), "CButton", "", "X", Rect(0, 0, 1, 1)), "x")
    assert S.word_match(W(("p",), "CButton", "OKButton", "", Rect(0, 0, 1, 1)), "ok")


def test_spec_file_merges_over_the_starter(tmp_path):
    spec = {"version": 1, "screens": [
        {"id": "store", "cls": "CStoreScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": [{"word": "back"}]}]},
        {"id": "matchmaking", "cls": "CLiNKMatchmakingScreen", "role": "matchmaking", "priority": 25, "timeout_s": 99}],
        "widgets": {"ready": [{"name": "go_button"}]}}
    p = tmp_path / "screens_spec.json"
    p.write_text(json.dumps(spec), encoding="utf-8")
    cat = S.Catalogue.load(p)
    assert cat.classify(snap_of(["CMainMenuScreen", "CStoreScreen"])).role == "menu_sub"
    assert cat.by_id("matchmaking").timeout_s == 99
    assert cat.locs("ready") == (S.Locator(name="go_button"),)
    assert cat.by_id("lobby") is not None  # the starter is kept
    with pytest.raises(ValueError):
        S.Catalogue.from_dict({"screens": [{"id": "x", "cls": "C", "role": "nowhere"}]})


def test_role_distances():
    cat = S.default_catalogue()
    assert cat.distance("menu", "room_select") == 2
    assert cat.distance("rematch_lobby", "menu") == 3
    assert cat.distance("end", "menu") == 1
    assert cat.distance("game", "menu") is None


# ======================================================================================================================
# happy paths
# ======================================================================================================================
def test_reach_room_select_from_launch():
    game, nav, log = make("splash")
    r = nav.reach("room_select")
    assert r.ok and r.role == "room_select"
    assert clicked(game) == ["quick_play_button", "battle_arenas_button"]
    steps = log.kinds("nav_step")
    assert steps[0]["widget"]["name"] == "quick_play_button" and steps[0]["role"] == "menu"
    assert steps[0]["widget"]["rect"] == [290, 360, 110, 55] and steps[0]["why"]
    assert paced(game)


def test_enter_arena_finds_the_room_by_name_and_skips_the_club_card():
    game, nav, log = make("menu", queue_s=20)
    r = nav.enter_arena("Yellow Stadium")
    assert r.ok and r.role == "lobby", r
    assert game.entered_rooms == ["Yellow Stadium"]
    assert r.detail["page_turns"] == 4
    assert paced(game)


def test_pick_loadout_reads_back_and_readies():
    game, nav, log = make("lobby")
    r = nav.pick_loadout(LOADOUT)
    assert r.ok, r
    assert set(r.detail["picked"]) == set(LOADOUT) and r.detail["readied"]
    assert game.lobby.slots == LOADOUT
    card_times = [c[0] for c in game.clicks if c[3].startswith("tower_card")]
    assert min(card_times) >= game.lobby.intro_s  # nothing clicked during the lobby intro
    assert paced(game)


def test_practice_route_pick_match_and_leave():
    game, nav, log = make("menu", rules=False)
    assert nav.enter_practice().ok
    assert game.screen == "lobby_practice"
    r = nav.pick_loadout(["DartMonkey", "MortarTower", "DartlingGun"])
    assert r.ok and "confirm_button" in clicked(game), r
    assert nav.wait_match_start().ok
    r = nav.leave_match()
    assert r.ok and r.role == "menu", r
    assert clicked(game)[-3:] == ["quit_flag", "yes_button", "home_button"]
    assert paced(game)


def test_wait_match_start_closes_the_rules_popup():
    game, nav, log = make("loading")
    r = nav.wait_match_start()
    assert r.ok and game.popup is None
    assert clicked(game) == ["close_x"]


def test_to_main_menu_from_the_rematch_lobby_and_quit():
    quits = []
    game, nav, log = make("rematch", quit_game=lambda: quits.append(1) or "term")
    r = nav.quit()
    assert r.ok and quits == [1] and r.detail["how"] == "term"
    assert game.screen == "menu"
    assert clicked(game)[:2] == ["back_button", "back_button"]


def test_leave_match_after_the_arena_end_screen_moves_on_by_itself():
    game, nav, log = make("end_arena")
    r = nav.leave_match()
    assert r.ok and r.role == "room_select", r
    assert clicked(game) == ["back_button"]


# ======================================================================================================================
# popups at any moment, in every goal
# ======================================================================================================================
GOALS = {
    "reach": ("menu", lambda nav: nav.reach("room_select"), {}),
    "enter_arena": ("menu", lambda nav: nav.enter_arena("Yellow Stadium"), {"queue_s": 10}),
    "pick_loadout": ("lobby", lambda nav: nav.pick_loadout(LOADOUT), {}),
    "enter_practice": ("menu", lambda nav: nav.enter_practice(), {}),
    "wait_match_start": ("loading", lambda nav: nav.wait_match_start(), {}),
    "leave_match": ("game", lambda nav: nav.leave_match(), {"rules": False}),
    "to_main_menu": ("end", lambda nav: nav.to_main_menu(), {}),
}
POPUP_BUTTON = {"news": "back_button", "promo": "back_button", "reward": "continue_button", "alert": "ok_button",
                "mystery": "closeButton"}


@pytest.mark.parametrize("popup", sorted(POPUP_BUTTON))
@pytest.mark.parametrize("goal", sorted(GOALS))
def test_a_popup_interrupts_every_goal(goal, popup):
    start, run, kw = GOALS[goal]
    game, nav, log = make(start, **kw)
    game.inject(popup, at=0.6)
    r = run(nav)
    assert r.ok, (r, clicked(game))
    assert game.popup is None and not game.scheduled
    assert POPUP_BUTTON[popup] in clicked(game)
    assert "share_button" not in clicked(game) and "get_it_button" not in clicked(game)
    assert any(row.get("popup") == POPUPS[popup]["cls"] for row in log.kinds("nav_step"))
    assert paced(game)


def test_disconnect_ends_the_lobby_goal_and_goes_to_the_main_menu():
    game, nav, log = make("lobby")
    game.inject("disconnect", at=0.6)
    r = nav.pick_loadout(LOADOUT)
    assert not r.ok and r.why == "disconnected"
    assert nav.disconnects == 1 and game.screen == "menu"
    assert log.kinds("nav_disconnect") and log.kinds("nav_disconnect_menu")


def test_disconnect_while_routing_continues_the_route():
    game, nav, log = make("menu")
    game.inject("disconnect", at=0.6)
    r = nav.reach("room_select")
    assert r.ok and nav.disconnects == 1


# ======================================================================================================================
# the lobby picker
# ======================================================================================================================
def test_wrong_pick_is_unpicked_and_picked_again():
    game, nav, log = make("lobby", lobby=FakeLobby(misroute={"BananaFarm": "MortarTower"}))
    r = nav.pick_loadout(LOADOUT)
    assert r.ok, r
    assert game.lobby.picks[0] == "MortarTower" and "MortarTower" not in game.lobby.slots
    assert r.detail["attempts"]["BananaFarm"] == 1 and r.detail["unpicks"] == 1
    assert set(game.lobby.slots) == set(LOADOUT)


def test_a_wrong_pick_that_is_wanted_later_is_kept():
    game, nav, log = make("lobby", lobby=FakeLobby(misroute={"BananaFarm": "MonkeyAce"}))
    r = nav.pick_loadout(LOADOUT)
    assert r.ok and r.detail["unpicks"] == 0, r
    assert set(game.lobby.slots) == set(LOADOUT)


def test_three_wrong_picks_give_up_and_ready_with_the_rest():
    game, nav, log = make("lobby", lobby=FakeLobby(misroute_always={"BananaFarm": "MortarTower"}))
    r = nav.pick_loadout(LOADOUT)
    assert not r.ok and r.detail["readied"]
    assert r.detail["gave_up"] == ["BananaFarm"] and r.detail["attempts"]["BananaFarm"] == 3
    assert game.lobby.picks.count("MortarTower") == 3
    assert set(t for t in game.lobby.slots if t) == {"Bloonchipper", "MonkeyAce"}


def test_card_on_a_later_page_is_found_by_paging():
    game, nav, log = make("lobby")
    r = nav.pick_loadout(["Bloonchipper"])
    assert r.ok, r
    assert clicked(game).count("picker_arrow_right") == 3 and game.lobby.slots[0] == "Bloonchipper"


def test_card_order_does_not_matter():
    cols = list(reversed(PICKER_COLUMNS))
    game, nav, log = make("lobby", lobby=FakeLobby(columns=cols))
    r = nav.pick_loadout(LOADOUT)
    assert r.ok and game.lobby.slots == LOADOUT, r


def test_prefilled_slots_are_cleared():
    game, nav, log = make("lobby", lobby=FakeLobby(prefill=["DartMonkey", "SniperMonkey", "BombTower"]))
    r = nav.pick_loadout(LOADOUT)
    assert r.ok, r
    assert set(game.lobby.slots) == set(LOADOUT) and r.detail["unpicks"] == 3


def test_prefilled_wanted_tower_is_kept():
    game, nav, log = make("lobby", lobby=FakeLobby(prefill=["MonkeyAce"]))
    r = nav.pick_loadout(LOADOUT)
    assert r.ok and r.detail["unpicks"] == 0 and game.lobby.picks == ["BananaFarm", "Bloonchipper"], r


def test_lobby_countdown_readies_with_what_we_have():
    game, nav, log = make("lobby", lobby=FakeLobby(timer_s=10.0))
    r = nav.pick_loadout(LOADOUT)
    assert r.detail["readied"] and "countdown" in r.detail["forced"], r
    assert not r.ok  # not every tower made it in time
    assert "ready_button" in clicked(game)


def test_no_picker_ever_readies_after_the_wait():
    game, nav, log = make("lobby", lobby=FakeLobby(intro_s=1000.0, timer_s=1000.0),
                          cfg=N.NavConfig(picker_wait_s=5.0))
    r = nav.pick_loadout(LOADOUT)
    assert r.detail["readied"] and "no picker" in r.detail["forced"]


def test_unknown_tower_is_refused_before_any_click():
    game, nav, log = make("lobby")
    with pytest.raises(ValueError):
        nav.pick_loadout(["Catapult"])
    with pytest.raises(ValueError):
        nav.pick_loadout(["DartMonkey", "DartMonkey"])
    assert game.clicks == []


# ======================================================================================================================
# matchmaking edge cases
# ======================================================================================================================
def test_matchmaking_timeout_cancels_and_retries_then_gives_up():
    game, nav, log = make("rooms", queue_s=1000.0, room_view=0, cfg=N.NavConfig(queue_s=20.0))
    r = nav.enter_arena("Yellow Stadium")
    assert not r.ok and "no match after 3 tries" in r.why, r
    assert game.entered_rooms == ["Yellow Stadium"] * 3
    assert clicked(game).count("cancel_button") == 3


def test_no_opponent_popup_goes_back_and_retries():
    game, nav, log = make("rooms", queue_s=[1000.0, 5.0], room_view=0)
    game.inject("no_opponent", at=2.0)
    r = nav.enter_arena("Yellow Stadium")
    assert r.ok and game.entered_rooms == ["Yellow Stadium"] * 2, r


def test_room_not_on_the_carousel_fails_without_entering_anything():
    game, nav, log = make("rooms", room_view=2)
    r = nav.enter_arena("Moon Base")
    assert not r.ok and "no Moon Base card" in r.why
    assert game.entered_rooms == []


def test_lobby_closed_while_waiting_for_the_match():
    game, nav, log = make("rematch")
    r = nav.wait_match_start()
    assert not r.ok and "lobby closed" in r.why


# ======================================================================================================================
# recovery, stuck, pacing, the tree
# ======================================================================================================================
def test_unknown_screen_recovers_through_back():
    game, nav, log = make("store_unknown")
    r = nav.reach("menu")
    assert r.ok and clicked(game) == ["back_button"]
    assert "buy_button" not in clicked(game)


def test_unknown_screen_recovers_through_escape():
    game, nav, log = make("weird_escape")
    r = nav.reach("menu")
    assert r.ok and game.clicks == [] and [k[1] for k in game.keys] == ["Escape"]


def test_stuck_raises_with_the_snapshot():
    game, nav, log = make("weird_stuck")
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("menu")
    assert e.value.role == "unknown" and e.value.snapshot is not None
    assert any(w.name == "help_button" for w in e.value.snapshot.widgets)
    row = log.kinds("nav_stuck")[0]
    assert any(w["name"] == "help_button" for w in row["snapshot"])
    assert [k[1] for k in game.keys] == ["Escape"] and game.clicks == []
    assert game.clock() >= 4.0  # Escape, then two 2 s waits: three rounds


def test_a_popup_that_never_closes_is_stuck():
    game, nav, log = make("menu")
    game.popup = "stuck_popup"
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("room_select")
    assert e.value.role == "popup_generic"


def test_login_screen_stops_at_once():
    game, nav, log = make("login")
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("menu")
    assert "stop screen" in e.value.why and game.clicks == []


def test_no_two_inputs_within_half_a_second():
    game, nav, log = make("splash", queue_s=5)
    nav.enter_arena("Yellow Stadium")
    nav.pick_loadout(LOADOUT)
    nav.wait_match_start()
    nav.leave_match()
    assert len(game.clicks) > 15 and paced(game)


def test_window_moved_clicks_follow_the_live_tree():
    game, nav, log = make("menu")
    game.offset = (160.0, 90.0)
    r = nav.reach("select_play")
    assert r.ok
    t, x, y, name = game.clicks[0]
    assert name == "quick_play_button" and (x, y) == (290 + 55 + 160, 360 + 27.5 + 90)


def test_tree_not_published_yet_is_waited_for():
    game, nav, log = make("menu", available_after=5.0)
    assert nav.reach("select_play").ok


def test_tree_unavailable_falls_back_before_the_match_only():
    calls = []
    game, nav, log = make("menu", available_after=1e9, cfg=N.NavConfig(tree_wait_s=2.0),
                          fallback=lambda goal, *a: calls.append((goal, a)) or True)
    r = nav.enter_arena("Yellow Stadium")
    assert r.via == "fallback" and r.ok and calls == [("enter_arena", ("Yellow Stadium",))]
    assert log.kinds("nav_fallback")
    nav.match_seen = True
    with pytest.raises(N.TreeUnavailable):
        nav.leave_match()


def test_tree_unavailable_without_fallback_raises():
    game, nav, log = make("menu", available_after=1e9, cfg=N.NavConfig(tree_wait_s=2.0))
    with pytest.raises(N.TreeUnavailable):
        nav.reach("menu")


def test_step_budget_is_bounded():
    cfg = N.NavConfig()
    cfg.steps["reach"] = 1
    game, nav, log = make("menu", cfg=cfg)
    with pytest.raises(N.NavigationStuck) as e:
        nav.reach("room_select")
    assert "step budget" in e.value.why


# ======================================================================================================================
# E10 match 3, replayed
# ======================================================================================================================
def _log_stacks(path: Path) -> list[list[str]]:
    out: list[list[str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("kind") == "arena_lobby":
            break
        if row.get("kind") == "state" and (not out or out[-1] != row["classes"]):
            out.append(row["classes"])
    return out


def test_match3_fixture_is_the_logged_route():
    p = ROOT / MATCH3["source"]
    if not p.is_file():
        pytest.skip("e10_match3 session log not in this checkout")
    assert _log_stacks(p) == MATCH3["stacks"]


def test_match3_replay_reaches_the_lobby_and_picks_by_name():
    """The same screen classes as match 3 from launch to the lobby; the picker's card order is not the measured one
    (match 3's fixed points got MonkeyApprentice / MortarTower); the picks are found by name and read back."""
    cols = list(PICKER_COLUMNS)
    cols[3], cols[6] = cols[6], cols[3]  # Wizard / Buccaneer and Mortar / Farm swapped: the old table is wrong
    game, nav, log = make("splash", queue_s=43.0, lobby=FakeLobby(columns=cols, intro_s=10.0))
    r = nav.enter_arena("Yellow Stadium")
    assert r.ok, r
    assert game.visited == MATCH3["stacks"]
    r = nav.pick_loadout(MATCH3["loadout"])
    assert r.ok, r
    assert game.lobby.slots == MATCH3["loadout"]
    assert sorted(t for t in r.detail["picked"] if t) == sorted(MATCH3["loadout"])
    assert not set(MATCH3["got_by_fixed_points"]) - set(MATCH3["loadout"]) & set(game.lobby.picks)
    assert clicked(game)[-1] == "ready_button"
    assert nav.wait_match_start().ok
    assert paced(game)
