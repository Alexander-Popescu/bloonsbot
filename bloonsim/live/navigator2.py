"""Navigator2: a goal-driven state machine over the game's own UI tree.  [IO through injected tree / input]

The enactment overhaul's navigation layer (design of record ``enactment_overhaul.md``, agent A2). Nothing about the
screen is assumed: every widget clicked is located in the live :class:`UITree` snapshot at click time (class, name,
text, rect, visible, enabled), so a moved window, a picker page nobody counted or a card order nobody measured cannot
send a click to the wrong place. The screen catalogue (:mod:`bloonsim.live.screens`) says which role a screen class
has, which widgets lead where, and which classes are popups.

**Goals** (each returns a :class:`GoalResult`; a stuck navigation raises :class:`NavigationStuck`):
:meth:`Navigator2.reach`, :meth:`~Navigator2.enter_arena`, :meth:`~Navigator2.pick_loadout`,
:meth:`~Navigator2.enter_practice`, :meth:`~Navigator2.wait_match_start`, :meth:`~Navigator2.leave_match`,
:meth:`~Navigator2.to_main_menu`, :meth:`~Navigator2.quit`.

**The loop** (:meth:`Navigator2.run`), the same for every goal: snapshot -> classify -> the goal's done check ->
(a popup: the goal's popup hook, else the catalogue's exits, else the generic recovery; an unknown screen: the generic
recovery; else the goal's one step) -> at most one click or key -> wait for the tree to change (bounded) -> repeat.
A step budget and a time limit per goal; every step is a log row (role, the widget with its rect and name, why).

**Generic recovery** (:meth:`Navigator2._recover`), for an unknown screen, a popup the catalogue has no working exit
for, or a known screen past its timeout: a round clicks the first widget (in the popup / unknown screen's subtree) that
matches the screen's catalogued exits, then Back / Close / X / OK / Cancel / Continue / Done / No (name token or whole
text), never the same widget twice on the same screen; with none left, Escape (once); then a 2 s wait. After 3 rounds
on the same screen the whole snapshot is logged and :class:`NavigationStuck` is raised. Never two inputs within 0.5 s.

**Tree not published yet** (the dylib loads before its UI ring has a frame): a snapshot is waited for up to
``tree_wait_s``; then :class:`TreeUnavailable`. With an injected ``fallback`` (``fallback(goal_name, *args)``: the
run's adapter around the old :class:`bloonsim.live.practice.Navigator`) and no match screen seen yet, the goal is
handed to it instead (one ``nav_fallback`` row; the result's ``via`` is ``"fallback"``); after the first match screen
the old navigator's fixed points are never used again and the error propagates.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, Sequence

from bloonsim.live.screens import (MATCH_ROLES, TRANSIENT_ROLES, Catalogue, Classified, Locator, centre,
                                   check_tower, clickable, default_catalogue, describe, rect_xywh, tower_of, wkey)


# ======================================================================================================================
# the interfaces (agent A1 builds the real UITree in bloonsim/live/ui_tree.py)
# ======================================================================================================================
class SnapshotLike(Protocol):
    tick: int
    widgets: Sequence[Any]

    def top_screen(self) -> str: ...

    def popups(self) -> list[Any]: ...


class UITreeLike(Protocol):
    def snapshot(self) -> SnapshotLike | None: ...


class InputLike(Protocol):
    def click(self, x: float, y: float) -> None: ...

    def key(self, name: str) -> None: ...

    def move(self, x: float, y: float) -> None: ...


class NavigationStuck(RuntimeError):
    """The navigation cannot make progress: ``role`` (the classified role), ``snapshot`` (the last tree read, logged
    whole), ``why``, ``goal``. The run reports it and quits the game instead of spinning."""

    def __init__(self, role: str, snapshot: Any, why: str = "", goal: str = "") -> None:
        super().__init__(f"{goal + ': ' if goal else ''}stuck on {role}: {why}")
        self.role = role
        self.snapshot = snapshot
        self.why = why
        self.goal = goal


class TreeUnavailable(NavigationStuck):
    """The UI tree did not publish a snapshot within ``tree_wait_s``."""


@dataclass
class NavConfig:
    min_click_gap_s: float = 0.5  # never two inputs closer than this in menus
    poll_s: float = 0.25
    change_timeout_s: float = 3.0  # after an input: wait this long at most for the tree to change
    exit_wait_s: float = 3.0  # a screen's exit widget missing this long (animating in): recovery
    recovery_rounds: int = 3
    recovery_wait_s: float = 2.0
    tree_wait_s: float = 30.0
    # the arena route
    queue_s: float = 300.0  # matchmaking longer than this: cancel, back to the rooms, retry
    matchmaking_tries: int = 3
    room_pages: int = 12  # chevron clicks per direction on the room carousel
    # the lobby
    picker_pages: int = 12
    pick_attempts: int = 3
    pick_verify_s: float = 1.5  # a card click shows in the slots within this
    picker_wait_s: float = 25.0  # the lobby's intro (no picker yet) longer than this: ready with what we have
    lobby_pick_budget_s: float = 22.0  # picking longer than this after the picker showed: ready (30 s countdown)
    ready_at_timer_s: float = 5.0  # the countdown at or below this: ready now
    loadout_size: int = 3
    ready_clicks: int = 2
    ready_verify_s: float = 2.0
    max_unpicks: int = 6
    # the match
    match_start_s: float = 180.0
    lobby_reready_s: float = 8.0
    # per-goal step budgets (inputs, not polls)
    steps: dict[str, int] = field(default_factory=lambda: {
        "reach": 30, "enter_arena": 80, "pick_loadout": 60, "enter_practice": 30, "wait_match_start": 20,
        "leave_match": 25, "to_main_menu": 40})


@dataclass
class GoalResult:
    goal: str
    ok: bool
    role: str
    why: str = ""
    steps: int = 0
    via: str = "tree"
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Act:
    kind: str  # click | key | wait | done | fail
    widget: Any = None
    key: str | None = None
    wait_s: float = 0.0
    why: str = ""
    detail: dict[str, Any] = field(default_factory=dict)


def _takes_touch(w: Any) -> bool:
    """A widget that takes a click (ui_tree: a button / IInput class); a widget without the flags counts as one."""
    if not hasattr(w, "touch") and not hasattr(w, "button"):
        return True
    return bool(getattr(w, "touch", False) or getattr(w, "button", False))


def _window_state(snap: Any) -> dict[str, Any] | None:
    """The snapshot's window state (ui-tree-2 ``Snapshot.window_state``) for a log row, None when unknown."""
    fn = getattr(snap, "window_state", None)
    try:
        st = fn() if callable(fn) else None
    except Exception:  # noqa: BLE001
        st = None
    return {k: v for k, v in st.items() if k != "frame"} if st else None


def _click(w: Any, why: str) -> Act:
    return Act("click", widget=w, why=why)


def _wait(why: str, s: float = 0.0) -> Act:
    return Act("wait", wait_s=s, why=why)


def _done(why: str = "", **detail: Any) -> Act:
    return Act("done", why=why, detail=detail)


def _fail(why: str, **detail: Any) -> Act:
    return Act("fail", why=why, detail=detail)


@dataclass
class _Recovery:
    sig: tuple | None = None
    rounds: int = 0
    tried: set = field(default_factory=set)
    escaped: bool = False


MENU_ROLES = frozenset({"menu", "select_play", "room_select", "training", "menu_sub"})


# ======================================================================================================================
# goals
# ======================================================================================================================
class Goal:
    name = "goal"
    #: a disconnect popup ends this goal (the caller is in a flow that cannot continue)
    ends_on_disconnect = False

    def __init__(self, nav: "Navigator2", *args: Any) -> None:
        self.nav = nav
        self.args = args
        self.t0 = nav.clock()
        self.disconnects0 = nav.disconnects

    @property
    def timeout_s(self) -> float:
        return 180.0

    @property
    def max_steps(self) -> int:
        return self.nav.cfg.steps.get(self.name, 40)

    def done(self, snap: Any, c: Classified) -> Act | None:
        return None

    def popup(self, snap: Any, c: Classified) -> Act | None:
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        return _wait("nothing to do")

    def disconnected(self) -> bool:
        return self.ends_on_disconnect and self.nav.disconnects > self.disconnects0


class Reach(Goal):
    name = "reach"

    def __init__(self, nav: "Navigator2", role: str) -> None:
        super().__init__(nav, role)
        self.target = role

    @property
    def timeout_s(self) -> float:
        return 120.0

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role == self.target:
            return _done(f"on {self.target}")
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        return self.nav._route_act(snap, c, self.target)


class LeaveState:
    def __init__(self) -> None:
        self.quit_clicks = 0
        self.quit_t: float | None = None
        self.yes_clicks = 0


class LeaveMatch(Goal):
    name = "leave_match"

    def __init__(self, nav: "Navigator2", wait_end_s: float = 0.0) -> None:
        super().__init__(nav, wait_end_s)
        self.until = self.t0 + float(wait_end_s or 0.0)
        self.st = LeaveState()

    @property
    def timeout_s(self) -> float:
        return 150.0 + max(0.0, self.until - self.t0)

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role in MENU_ROLES:
            return _done(f"out of the match ({c.role})", quit_clicks=self.st.quit_clicks)
        return None

    def popup(self, snap: Any, c: Classified) -> Act | None:
        return self.nav._leave_popup(snap, c, self.st)

    def act(self, snap: Any, c: Classified) -> Act:
        if c.role == "game" and self.nav.clock() < self.until:
            return _wait("waiting for the match to end by itself")
        a = self.nav._leave_act(snap, c, self.st)
        return a if a is not None else self.nav._route_act(snap, c, "menu")


class ToMainMenu(LeaveMatch):
    name = "to_main_menu"

    def __init__(self, nav: "Navigator2") -> None:
        super().__init__(nav, 0.0)

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role == "menu":
            return _done("on the main menu")
        return None


class EnterPractice(Goal):
    name = "enter_practice"

    def __init__(self, nav: "Navigator2") -> None:
        super().__init__(nav)
        self.clicks = 0

    @property
    def timeout_s(self) -> float:
        return 150.0

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role == "lobby":
            return _done("in the practice lobby")
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        nav = self.nav
        if c.role == "training":
            w, _ = Catalogue.find(nav.scope(snap, c), nav.cat.locs("practice"))
            if w is not None and (self.clicks == 0 or nav.dwell() > nav.cfg.exit_wait_s):
                self.clicks += 1
                return _click(w, "Battle School's practice button")
        if c.role in ("matchmaking",) or c.role in TRANSIENT_ROLES:
            return _wait(f"{c.role}: connecting to the practice lobby")
        if c.role in MATCH_ROLES or c.role == "rematch_lobby":
            return _fail(f"in a match ({c.role}): leave it first")
        return nav._route_act(snap, c, "training")


class EnterArena(Goal):
    name = "enter_arena"

    def __init__(self, nav: "Navigator2", room: str) -> None:
        super().__init__(nav, room)
        self.room = room
        self.entered = 0
        self.cancelled = 0
        self.dir = "left"
        self.dir_pages = 0
        self.view_before_page: tuple | None = None
        self.pages = 0

    @property
    def timeout_s(self) -> float:
        cfg = self.nav.cfg
        return 180.0 + cfg.matchmaking_tries * (cfg.queue_s + 60.0)

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role == "lobby":
            return _done(f"in the {self.room} lobby", entered=self.entered, cancelled=self.cancelled,
                         page_turns=self.pages)
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        if c.role == "room_select":
            ws = nav.scope(snap, c)
            card = nav._room_card(snap, c, ws, self.room)
            if card is not None:
                if self.entered >= cfg.matchmaking_tries:
                    return _fail(f"no match after {self.entered} tries at {self.room}")
                self.entered += 1
                self.view_before_page = None
                a = _click(card, f"enter {self.room} (try {self.entered} of {cfg.matchmaking_tries}; card texts "
                                 f"{nav.last_card_texts})")
                a.detail["card_texts"] = list(nav.last_card_texts)
                return a
            view = nav._room_view(ws)
            if self.view_before_page is not None and view == self.view_before_page:
                if not self._turn():
                    return _fail(f"no {self.room} card in any view after {self.pages} page turns")
            elif self.dir_pages >= cfg.room_pages and not self._turn():
                return _fail(f"no {self.room} card after {self.pages} page turns")
            prev_w, next_w = nav._room_chevrons(ws)
            w = prev_w if self.dir == "left" else next_w
            if w is None:
                if self._turn():
                    return _wait("no chevron this way: the other way")
                if nav.dwell() > cfg.exit_wait_s:
                    return _fail(f"no {self.room} card and no chevrons on the room carousel")
                return _wait("room carousel: no chevron yet")
            self.view_before_page = view
            self.dir_pages += 1
            self.pages += 1
            return _click(w, f"page {self.dir} looking for {self.room} (turn {self.pages})")
        if c.role == "matchmaking":
            if nav.dwell() > cfg.queue_s:
                self.cancelled += 1
                for e in (c.spec.exits if c.spec else ()):
                    w, _ = Catalogue.find(nav.scope(snap, c), e.locators)
                    if w is not None:
                        return _click(w, f"matchmaking over {cfg.queue_s:g} s: cancel, retry")
                return Act("key", key="Escape", why=f"matchmaking over {cfg.queue_s:g} s: no cancel widget")
            return _wait("matchmaking: waiting for an opponent")
        if c.role in TRANSIENT_ROLES:
            return _wait(c.role)
        if c.role in MATCH_ROLES:
            return _fail(f"in a match ({c.role}): leave it first")
        return nav._route_act(snap, c, "room_select")

    def _turn(self) -> bool:
        if self.dir == "left":
            self.dir, self.dir_pages, self.view_before_page = "right", 0, None
            return True
        return False


class Slot:
    __slots__ = ("widget", "tower")

    def __init__(self, widget: Any, tower: str | None) -> None:
        self.widget = widget
        self.tower = tower


class PickLoadout(Goal):
    name = "pick_loadout"
    ends_on_disconnect = True

    def __init__(self, nav: "Navigator2", towers: Sequence[str]) -> None:
        wanted = [check_tower(t) for t in towers if str(t).strip()]
        if len(wanted) > nav.cfg.loadout_size:
            raise ValueError(f"loadout {wanted}: at most {nav.cfg.loadout_size} towers")
        if len(set(wanted)) != len(wanted):
            raise ValueError(f"loadout {wanted}: a tower named twice")
        super().__init__(nav, tuple(wanted))
        self.wanted = wanted
        self.i = 0
        self.attempts: dict[str, int] = {t: 0 for t in wanted}
        self.gave_up: list[str] = []
        self.pending: tuple[str, list[str], float] | None = None
        self.dir = "right"
        self.dir_pages = 0
        self.view_before_page: tuple | None = None
        self.readied = False
        self.ready_t: float | None = None
        self.ready_clicks = 0
        self.unpicks = 0
        self.confirms = 0
        self.lobby_t0: float | None = None
        self.picker_t0: float | None = None
        self.forced: str = ""
        self.picked: list[str | None] = []
        self.history: list[dict[str, Any]] = []

    @property
    def timeout_s(self) -> float:
        return 150.0

    def detail(self) -> dict[str, Any]:
        return {"wanted": list(self.wanted), "picked": list(self.picked), "attempts": dict(self.attempts),
                "gave_up": list(self.gave_up), "readied": self.readied, "ready_clicks": self.ready_clicks,
                "unpicks": self.unpicks, "forced": self.forced, "history": list(self.history)}

    def _ok(self) -> bool:
        return self.readied and set(self.wanted) <= {t for t in self.picked if t}

    def done(self, snap: Any, c: Classified) -> Act | None:
        if self.disconnected():
            return _fail("disconnected", **self.detail())
        if c.role in MATCH_ROLES or c.screen_role in MATCH_ROLES or (self.readied and c.role == "loading"):
            return self._finish(f"the match is starting ({c.role})")
        if self.readied and c.clean and c.role == "lobby":
            ws = self.nav.scope(snap, c)
            w = self.nav._find_any(ws, self.nav.cat.locs("ready"))
            if w is None or not getattr(w, "enabled", True):
                return self._finish("READY pressed (the button is gone / disabled)")
            if self.ready_clicks >= self.nav.cfg.ready_clicks and \
                    self.nav.clock() - (self.ready_t or 0.0) > self.nav.cfg.ready_verify_s:
                return self._finish("READY pressed (the button still shows)")
        return None

    def _finish(self, why: str) -> Act:
        d = self.detail()
        ok = self._ok()
        a = _done(why, **d) if ok else _fail(why if self.readied else f"{why} before READY", **d)
        return a

    def act(self, snap: Any, c: Classified) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        now = nav.clock()
        if c.role != "lobby":
            if c.role in ("matchmaking",) or c.role in TRANSIENT_ROLES:
                return _wait(f"{c.role} before the lobby")
            return _fail(f"the lobby closed ({c.role})", **self.detail())
        if self.lobby_t0 is None:
            self.lobby_t0 = now
        ws = nav.scope(snap, c)
        slots = nav._slots(ws)
        self.picked = [s.tower for s in slots]
        if self.readied:
            w = nav._find_any(ws, nav.cat.locs("ready"))
            if w is not None and clickable(w) and now - (self.ready_t or now) > cfg.ready_verify_s \
                    and self.ready_clicks < cfg.ready_clicks:
                return self._ready(ws, "READY still enabled: pressing it again")
            return _wait("READY pressed: waiting for the match")
        if self.pending is not None:
            a = self._verify(slots, now)
            if a is not None:
                return a
        cards = nav._cards(ws, {wkey(s.widget) for s in slots})
        if not cards:
            w, _ = Catalogue.find(ws, nav.cat.locs("confirm"))
            if w is not None and self.confirms < 3:
                self.confirms += 1
                return _click(w, "the practice lobby's map stage: CONFIRM")
            if now - self.lobby_t0 > cfg.picker_wait_s:
                self.forced = f"no picker after {cfg.picker_wait_s:g} s"
                return self._ready(ws, self.forced)
            return _wait("the lobby intro: no tower picker yet")
        if self.picker_t0 is None:
            self.picker_t0 = now
        timer = nav._lobby_timer(ws)
        if timer is not None and timer <= cfg.ready_at_timer_s:
            self.forced = f"the lobby countdown at {timer:g} s"
            return self._ready(ws, f"{self.forced}: READY with what we have")
        if now - self.picker_t0 > cfg.lobby_pick_budget_s:
            self.forced = f"picking took over {cfg.lobby_pick_budget_s:g} s"
            return self._ready(ws, f"{self.forced}: READY with what we have")
        picked = [t for t in self.picked if t]
        while self.i < len(self.wanted) and (self.wanted[self.i] in picked or self.wanted[self.i] in self.gave_up):
            self.i += 1
        if self.i >= len(self.wanted):
            return self._ready(ws, "every tower picked" if not self.gave_up else f"gave up on {self.gave_up}")
        free = [s for s in slots if s.tower is None]
        if not free and slots:
            wrong = [s for s in slots if s.tower not in self.wanted]
            if wrong and self.unpicks < cfg.max_unpicks:
                self.unpicks += 1
                self.history.append({"unpick": wrong[-1].tower, "why": "slots full"})
                return _click(wrong[-1].widget, f"unpick {wrong[-1].tower}: the slots are full and "
                                                f"{self.wanted[self.i]} is still missing")
        t = self.wanted[self.i]
        card = next((w for w, tw in cards if tw == t), None)
        if card is not None:
            self.pending = (t, picked, now)
            self.dir, self.dir_pages, self.view_before_page = "right", 0, None  # the next search: both ways again
            self.history.append({"pick": t, "card": getattr(card, "name", "")})
            return _click(card, f"pick {t} (attempt {self.attempts[t] + 1} of {cfg.pick_attempts})")
        return self._page(ws, cards, t)

    def _verify(self, slots: list[Slot], now: float) -> Act | None:
        cfg = self.nav.cfg
        t, before, t_click = self.pending  # type: ignore[misc]
        picked = [s.tower for s in slots if s.tower]
        if t in picked:
            self.pending = None
            self.history.append({"read_back": t, "slots": list(self.picked)})
            self.i += 1
            return None
        rest = list(before)
        new: list[Slot] = []
        for s in slots:
            if s.tower is None:
                continue
            if s.tower in rest:
                rest.remove(s.tower)
            else:
                new.append(s)
        if not new and now - t_click < cfg.pick_verify_s:
            return _wait(f"reading back the pick of {t}")
        self.pending = None
        self.attempts[t] += 1
        self.history.append({"read_back": t, "wrong": [s.tower for s in new], "slots": list(self.picked)})
        if self.attempts[t] >= cfg.pick_attempts:
            self.gave_up.append(t)
        bad = [s for s in new if s.tower not in self.wanted]
        if bad and self.unpicks < cfg.max_unpicks:
            self.unpicks += 1
            return _click(bad[0].widget, f"unpick {bad[0].tower}: the card for {t} picked it")
        return None

    def _page(self, ws: list[Any], cards: list[tuple[Any, str]], t: str) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        view = tuple(sorted(tw for _w, tw in cards))
        exhausted = (self.view_before_page is not None and view == self.view_before_page) \
            or self.dir_pages >= cfg.picker_pages
        if exhausted:
            if self.dir == "right":
                self.dir, self.dir_pages, self.view_before_page = "left", 0, None
            else:
                self.attempts[t] = cfg.pick_attempts
                self.gave_up.append(t)
                self.dir, self.dir_pages, self.view_before_page = "right", 0, None
                self.history.append({"not_found": t})
                return _wait(f"no {t} card on any picker page: skipped")
        loc = "picker_next" if self.dir == "right" else "picker_prev"
        w, _ = Catalogue.find(ws, nav.cat.locs(loc))
        if w is None:
            if self.dir == "right":
                self.dir, self.dir_pages, self.view_before_page = "left", 0, None
                return _wait("no right chevron: trying left")
            self.gave_up.append(t)
            self.history.append({"not_found": t, "why": "no chevrons"})
            return _wait(f"no {t} card and no chevrons: skipped")
        self.view_before_page = view
        self.dir_pages += 1
        return _click(w, f"page the picker {self.dir} looking for {t}")

    def _ready(self, ws: list[Any], why: str) -> Act:
        w, _ = Catalogue.find(ws, self.nav.cat.locs("ready"))
        if w is None:
            return _wait(f"{why}: no READY widget yet")
        ex = getattr(w, "extra", None) or {}
        if not clickable(w) or ex.get("grey") or ex.get("disabled"):  # ready-disabled: not pressed, waited for
            return _wait(f"{why}: READY is disabled / greyed")
        self.readied = True
        self.ready_t = self.nav.clock()
        self.ready_clicks += 1
        return _click(w, f"READY: {why}")


class WaitMatchStart(Goal):
    name = "wait_match_start"
    ends_on_disconnect = True

    def __init__(self, nav: "Navigator2") -> None:
        super().__init__(nav)
        self.ready_clicks = 0

    @property
    def timeout_s(self) -> float:
        return self.nav.cfg.match_start_s

    def done(self, snap: Any, c: Classified) -> Act | None:
        if self.disconnected():
            return _fail("disconnected")
        if c.clean and c.role == "game":
            return _done("the match is on, no popup over it")
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        nav = self.nav
        if c.role == "lobby":
            ws = nav.scope(snap, c)
            w, _ = Catalogue.find(ws, nav.cat.locs("ready"))
            if w is not None and nav.dwell() > nav.cfg.lobby_reready_s and self.ready_clicks < 2:
                self.ready_clicks += 1
                return _click(w, "still in the lobby with READY enabled")
            return _wait("lobby: waiting for the match")
        if c.role in ("matchmaking",) or c.role in TRANSIENT_ROLES:
            return _wait(f"{c.role}: waiting for the match")
        if c.role == "end":
            return _fail("the match ended before it was seen running")
        if c.role == "game":
            return _wait("game")
        return _fail(f"the lobby closed ({c.role}): the opponent left / declined")


# ======================================================================================================================
# the navigator
# ======================================================================================================================
class Navigator2:
    """Goals over the live UI tree (module docstring). ``tree``: ``snapshot()``; ``input``: ``click / key / move`` in
    window points; ``to_window(x, y)``: tree units -> window points (default: the tree's own ``to_window`` when it
    has one, else unchanged); ``log``: a ``SessionLog`` (``row(kind, **fields)``) or None (rows kept in
    :attr:`rows`); ``fallback(goal, *args)``: the old navigator before the first match screen; ``quit_game()``: ends
    the process (:meth:`quit`)."""

    def __init__(self, tree: UITreeLike, input: InputLike, *, catalogue: Catalogue | None = None, log: Any = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 config: NavConfig | None = None, to_window: Callable[[float, float], tuple[float, float]] | None = None,
                 fallback: Callable[..., Any] | None = None, quit_game: Callable[[], Any] | None = None,
                 echo: Callable[[str], None] | None = None) -> None:
        self.tree = tree
        self.input = input
        self.cat = catalogue or default_catalogue()
        self.log = log
        self.clock = clock
        self._sleep = sleep
        self.cfg = config or NavConfig()
        tw = to_window or getattr(tree, "to_window", None)
        self.to_window: Callable[[float, float], tuple[float, float]] = tw if callable(tw) else (lambda x, y: (x, y))
        self.fallback = fallback
        self.quit_game = quit_game
        self.echo = echo or (lambda s: None)
        self.rows: list[dict[str, Any]] = []
        self.match_seen = False
        self.tree_seen = False
        self.disconnects = 0
        self._disconnect_sig: tuple | None = None
        self._last_input: float | None = None
        self._rec = _Recovery()
        self._dwell_sig: tuple | None = None
        self._dwell_t0 = 0.0
        self._state_sig: tuple | None = None
        self._wait_note: tuple | None = None
        self._unknown_logged: set[str] = set()
        self.last: Classified | None = None
        self.last_snapshot: Any = None
        self.last_card_texts: list[str] = []
        self._lobby_stage: str | None = None
        self._truncated_logged = False
        self._goal_now: Goal = Goal(self)

    # ---- goals ----
    def reach(self, role: str) -> GoalResult:
        return self._goal(Reach(self, role))

    def enter_arena(self, room_name: str) -> GoalResult:
        return self._goal(EnterArena(self, room_name))

    def pick_loadout(self, towers: Sequence[str]) -> GoalResult:
        return self._goal(PickLoadout(self, towers))

    def enter_practice(self) -> GoalResult:
        return self._goal(EnterPractice(self))

    def wait_match_start(self) -> GoalResult:
        return self._goal(WaitMatchStart(self))

    def leave_match(self, wait_end_s: float = 0.0) -> GoalResult:
        return self._goal(LeaveMatch(self, wait_end_s))

    def to_main_menu(self) -> GoalResult:
        return self._goal(ToMainMenu(self))

    def quit(self) -> GoalResult:
        """Back to the main menu when possible (a stuck navigation is logged, not raised), then ``quit_game()``."""
        why = ""
        ok = True
        try:
            r = self.to_main_menu()
            ok, why = r.ok, r.why
        except NavigationStuck as e:
            ok, why = False, f"not at the main menu: {e}"
        how = None
        if self.quit_game is not None:
            try:
                how = self.quit_game()
            except Exception as e:  # noqa: BLE001 - the report says so
                how = f"failed: {type(e).__name__}: {e}"
        self._row("nav_quit", menu_ok=ok, why=why, how=how)
        return GoalResult("quit", ok, self.last.role if self.last else "?", why, detail={"how": how})

    def _goal(self, g: Goal) -> GoalResult:
        try:
            r = self.run(g)
        except TreeUnavailable as e:
            if self.fallback is None or self.match_seen:
                raise
            self._row("nav_fallback", goal=g.name, args=list(g.args), why=str(e))
            self.echo(f"  UI tree unavailable: {g.name} handed to the old navigator")
            out = self.fallback(g.name, *g.args)
            if isinstance(out, GoalResult):
                out.via = "fallback"
                return out
            return GoalResult(g.name, out is not False, "?", "the old navigator", via="fallback",
                              detail={"result": repr(out)[:200]})
        if not r.ok and r.why == "disconnected":
            self._row("nav_disconnect_menu", goal=g.name)
            self._goal(ToMainMenu(self))
        return r

    # ---- the loop ----
    def run(self, g: Goal) -> GoalResult:
        steps = 0
        self._rec = _Recovery()
        self._goal_now = g
        self._row("nav_goal", goal=g.name, args=[str(a) for a in g.args])
        while True:
            snap = self._snapshot(g)
            c = self.cat.classify(snap)
            self._observe(g, snap, c)
            for s in (c.spec, c.popup_spec):
                if s is not None and s.stop:
                    self._stuck(g, snap, c, f"stop screen {s.id} ({s.notes})")
            a = g.done(snap, c)
            if a is None:
                if self.clock() - g.t0 > g.timeout_s:
                    self._stuck(g, snap, c, f"goal timeout {g.timeout_s:g} s")
                if c.popup_cls is not None:
                    a = g.popup(snap, c) or self._popup_step(g, snap, c)
                elif c.role == "unknown":
                    a = self._recover(g, snap, c, f"unknown screen {list(c.unknown) or [c.top]}")
                else:
                    a = g.act(snap, c)
                    to = c.spec.timeout_s if c.spec is not None else 0.0
                    if a.kind == "wait" and to and self.dwell() > to:
                        a = self._recover(g, snap, c, f"{c.role} for over {to:g} s")
            if a.kind in ("done", "fail"):
                r = GoalResult(g.name, a.kind == "done", c.role, a.why, steps, detail=a.detail)
                self._row("nav_goal_end", goal=g.name, ok=r.ok, why=r.why, role=c.role, steps=steps,
                          detail=a.detail)
                return r
            if a.kind in ("click", "key"):
                steps += 1
                if steps > g.max_steps:
                    self._stuck(g, snap, c, f"step budget {g.max_steps} spent")
            self._do(g, snap, c, a)

    # ---- tree reads ----
    @staticmethod
    def _has_content(s: Any) -> bool:
        try:
            return bool(getattr(s, "widgets", None)) or bool(s.top_screen())
        except Exception:  # noqa: BLE001
            return False

    def _snapshot(self, g: Goal | None = None) -> Any:
        t0 = self.clock()
        err = ""
        while True:
            s = None
            try:
                s = self.tree.snapshot()
            except Exception as e:  # noqa: BLE001 - the ring not up yet
                err = f"{type(e).__name__}: {e}"
            if s is not None and self._has_content(s):
                self.tree_seen = True
                self.last_snapshot = s
                return s
            if self.clock() - t0 >= self.cfg.tree_wait_s:
                why = f"no UI tree snapshot within {self.cfg.tree_wait_s:g} s" + (f" ({err})" if err else "")
                self._row("nav_tree_unavailable", goal=g.name if g else "", why=why, tree_seen=self.tree_seen)
                raise TreeUnavailable("unknown", s, why, g.name if g else "")
            self._sleep(self.cfg.poll_s)

    def _observe(self, g: Goal, snap: Any, c: Classified) -> None:
        self.last = c
        sig = c.signature()
        if sig != self._state_sig:
            self._state_sig = sig
            self._row("nav_state", goal=g.name, tick=getattr(snap, "tick", None), **c.record())
            self.echo(f"  screen: {c.role} {list(c.stack)}" + (f" popup {c.popup_cls}" if c.popup_cls else ""))
        if sig != self._dwell_sig:
            self._dwell_sig, self._dwell_t0 = sig, self.clock()
        stage_fn = getattr(snap, "lobby_stage", None)
        stage = stage_fn() if callable(stage_fn) else None
        if stage != self._lobby_stage:  # ui-tree-2: the lobby's module (TowerSelect, WaitForOpponent, ...)
            self._lobby_stage = stage
            if stage is not None:
                lb = snap.screen_widget("CLobbyScreen") if callable(getattr(snap, "screen_widget", None)) else None
                ex = getattr(lb, "extra", None) or {}
                self._row("nav_lobby_stage", goal=g.name, stage=stage, state=ex.get("lobby_state"),
                          phase=ex.get("lobby_phase"), next=ex.get("lobby_next"))
        if getattr(snap, "truncated", False) and not self._truncated_logged:
            self._truncated_logged = True
            self._row("nav_tree_truncated", goal=g.name, screens=list(getattr(snap, "truncated_screens", ()) or ()),
                      note="the record cap cut widgets: a missing widget may be cut, not absent")
        if self._rec.sig is not None and sig != self._rec.sig:
            self._rec = _Recovery()
        if c.role in MATCH_ROLES or c.screen_role in MATCH_ROLES:
            self.match_seen = True
        if c.unknown and c.screen_role in MATCH_ROLES:
            new = [u for u in c.unknown if u not in self._unknown_logged]
            if new:
                self._unknown_logged.update(new)
                self._row("nav_unknown_class", goal=g.name, classes=new, role=c.screen_role,
                          note="an unknown class in the match: logged, not recovered from")

    def dwell(self) -> float:
        """Seconds on the current classified screen."""
        return self.clock() - self._dwell_t0

    def scope(self, snap: Any, c: Classified) -> list[Any]:
        """The current screen's widgets (the defining class's subtree; the whole tree when it has no widget)."""
        return Catalogue.scope(snap, c.cls)

    def _popup_scope(self, snap: Any, c: Classified) -> list[Any]:
        ws = list(getattr(snap, "widgets", ()) or ())
        root = c.popup
        if root is not None:
            p = tuple(getattr(root, "path", ()) or ())
            sub = [w for w in ws if tuple(getattr(w, "path", ()) or ())[:len(p)] == p and w is not root]
            if sub:
                return sub
        return Catalogue.scope(snap, c.popup_cls)

    @staticmethod
    def _sig(snap: Any) -> int:
        if snap is None:
            return 0
        try:
            top = snap.top_screen()
        except Exception:  # noqa: BLE001
            top = ""
        ws = getattr(snap, "widgets", ()) or ()
        return hash((top, tuple((wkey(w), str(getattr(w, "text", "")), bool(getattr(w, "visible", True)),
                                 bool(getattr(w, "enabled", True))) for w in ws)))

    # ---- acting ----
    def _pace(self) -> None:
        if self._last_input is not None:
            gap = self.cfg.min_click_gap_s - (self.clock() - self._last_input)
            if gap > 0:
                self._sleep(gap)

    def _do(self, g: Goal, snap: Any, c: Classified, a: Act) -> None:
        if a.kind == "click":
            held = self._click_held(snap, a.widget)
            if held is not None:  # ui-tree-2: no input while the window is unusable / the widget greyed or covered
                note = (g.name, c.role, held)
                if note != self._wait_note:
                    self._wait_note = note
                    self._row("nav_click_held", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why,
                              held=held, window_state=_window_state(snap))
                    self.echo(f"  not clicking {getattr(a.widget, 'name', '')!r}: {held}")
                self._sleep(self.cfg.poll_s)
                return
            cx, cy = centre(a.widget)
            p = self.to_window(cx, cy)
            if p is None:  # the window geometry is unknown (moved off-screen, minimised, not read yet): no input
                note = (g.name, c.role, "no window")
                if note != self._wait_note:
                    self._wait_note = note
                    self._row("nav_no_window", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why)
                self._sleep(self.cfg.poll_s)
                return
            self._pace()
            x, y = p
            self._row("nav_step", goal=g.name, role=c.role, cls=c.cls, popup=c.popup_cls, action="click",
                      widget=describe(a.widget), point=[round(x, 1), round(y, 1)], why=a.why,
                      **({"detail": dict(a.detail)} if a.detail else {}))
            self.echo(f"  click {getattr(a.widget, 'name', '')!r} {getattr(a.widget, 'text', '')!r} at "
                      f"({x:.1f}, {y:.1f}): {a.why}")
            self.input.click(x, y)
            self._last_input = self.clock()
            self._wait_note = None
            self._settle(snap)
        elif a.kind == "key":
            self._pace()
            self._row("nav_step", goal=g.name, role=c.role, cls=c.cls, popup=c.popup_cls, action="key",
                      key=a.key, why=a.why)
            self.echo(f"  key {a.key}: {a.why}")
            self.input.key(a.key or "Escape")
            self._last_input = self.clock()
            self._wait_note = None
            self._settle(snap)
        else:
            note = (g.name, c.role, a.why)
            if note != self._wait_note:
                self._wait_note = note
                self._row("nav_wait", goal=g.name, role=c.role, why=a.why)
            self._sleep(a.wait_s if a.wait_s > 0 else self.cfg.poll_s)

    def _click_held(self, snap: Any, w: Any) -> str | None:
        """Why a click on ``w`` must not be sent now (ui-tree-2), None to send it: the window not usable
        (``Geometry.usable``: minimised, occluded, off screen, the Steam overlay), the widget greyed (``Widget.grey``,
        ``available`` False, ``locked`` / ``disabled``), or another widget / a modal popup drawn over it
        (``Snapshot.covered_by``). Each is a wait: the goal's timeout ends a state that never clears."""
        g = getattr(snap, "geometry", None)
        usable = getattr(g, "usable", None)
        if callable(usable) and not usable():
            return "the game window is not usable for input"
        ex = getattr(w, "extra", None) or {}
        if ex.get("available") is False or ex.get("locked") or ex.get("disabled") or ex.get("grey"):
            return "the widget is greyed / locked"
        cov_fn = getattr(snap, "covered_by", None)
        if callable(cov_fn) and hasattr(w, "screen_index") and getattr(w, "visible", False):
            try:
                cov = cov_fn(w)
            except Exception:  # noqa: BLE001 - no draw order: send as before
                cov = None
            if cov is not None:
                return f"{getattr(cov, 'cls', '?')} {getattr(cov, 'name', '')!r} is drawn over it"
        return None

    def _settle(self, before: Any) -> None:
        """After an input: poll until the tree changes, at most ``change_timeout_s``."""
        sig0 = self._sig(before)
        deadline = self.clock() + self.cfg.change_timeout_s
        while self.clock() < deadline:
            self._sleep(self.cfg.poll_s)
            try:
                s = self.tree.snapshot()
            except Exception:  # noqa: BLE001
                s = None
            if s is not None and self._sig(s) != sig0:
                return

    def _row(self, kind: str, **kw: Any) -> None:
        r = {"kind": kind, **kw}
        self.rows.append(r)
        if self.log is not None:
            try:
                self.log.row(kind, **kw)
            except Exception:  # noqa: BLE001 - logging never stops the navigation
                pass

    def _stuck(self, g: Goal, snap: Any, c: Classified, why: str) -> None:
        dump = [describe(w) for w in (getattr(snap, "widgets", ()) or ())]
        self._row("nav_stuck", goal=g.name, why=why, **c.record(), snapshot=dump)
        raise NavigationStuck(c.role, snap, why, g.name)

    # ---- recovery ----
    def _popup_step(self, g: Goal, snap: Any, c: Classified) -> Act:
        ps = c.popup_spec
        if ps is not None and ps.hands_off:
            return _wait(f"{c.popup_cls}: hands off (no input while it is up)")
        if ps is not None and ps.role == "popup_disconnect" and self._disconnect_sig != c.signature():
            self._disconnect_sig = c.signature()
            self.disconnects += 1
            self._row("nav_disconnect", goal=g.name, popup=c.popup_cls, screen=c.screen_role)
        return self._recover(g, snap, c, f"popup {c.popup_cls} ({c.role})")

    def _recover(self, g: Goal, snap: Any, c: Classified, why: str) -> Act:
        """One round of the generic recovery (module docstring)."""
        sig = c.signature()
        if self._rec.sig != sig:
            self._rec = _Recovery(sig=sig)
        r = self._rec
        if r.rounds >= self.cfg.recovery_rounds:
            self._stuck(g, snap, c, f"{why}: {r.rounds} recovery rounds without a change")
        r.rounds += 1
        if c.popup_cls is not None:
            ws = self._popup_scope(snap, c)
            spec = c.popup_spec
        else:
            spec = c.spec if c.role != "unknown" else None
            root = c.unknown[-1] if c.unknown else c.cls
            ws = Catalogue.scope(snap, root)
        locs: list[Locator] = []
        key = None
        for e in (spec.exits if spec is not None else ()):
            locs.extend(e.locators)
            key = key or e.key
        w, loc = Catalogue.find(ws, locs, exclude=r.tried)
        if w is None:  # the generic words never press a recovery_never widget (buy / rematch / quit / open ...)
            never = self.cat.locs("recovery_never")
            w, loc = Catalogue.find(ws, self.cat.recovery_locators(), exclude=r.tried,
                                    pred=lambda x: not any(n.matches(x) for n in never))
        if w is not None:
            r.tried.add(wkey(w))
            return _click(w, f"recovery round {r.rounds}: {why}: {loc.to_json() if loc else ''}")
        if not r.escaped:
            r.escaped = True
            return Act("key", key=key or "Escape", why=f"recovery round {r.rounds}: {why}: no button, {key or 'Escape'}")
        return _wait(f"recovery round {r.rounds}: {why}: waiting", self.cfg.recovery_wait_s)

    # ---- routes ----
    def _route_act(self, snap: Any, c: Classified, target: str) -> Act:
        """One step toward role ``target`` over the catalogue's exits (the exit whose role is closest first)."""
        if c.role in TRANSIENT_ROLES:
            return _wait(f"{c.role}: on the way to {target}")
        if c.role in MATCH_ROLES:
            return _fail(f"in a match ({c.role}): leave_match / to_main_menu first")
        exits = list(c.spec.exits) if c.spec is not None else []
        ranked = []
        for e in exits:
            d = self.cat.distance(e.to, target) if e.to != "dismiss" else None
            if d is not None:
                ranked.append((d, e))
        ranked.sort(key=lambda de: de[0])
        if not ranked:
            if c.role == "matchmaking":
                return _wait("matchmaking")
            return _fail(f"no route from {c.role} to {target}")
        ws = self.scope(snap, c)
        for _d, e in ranked:
            w, _ = Catalogue.find(ws, e.locators)
            if w is not None:
                return _click(w, f"{c.role} -> {e.to} toward {target}" + (f" ({e.why})" if e.why else ""))
        if self.dwell() <= self.cfg.exit_wait_s:
            return _wait(f"{c.role}: no exit widget toward {target} yet")
        return self._recover(self._goal_now, snap, c, f"{c.role}: no exit widget toward {target}")

    def _leave_act(self, snap: Any, c: Classified, st: LeaveState) -> Act | None:
        cfg = self.cfg
        if c.role == "game":
            ws = list(getattr(snap, "widgets", ()) or ())
            mt = self.cat.by_id("manual_target")
            if mt is not None and mt.cls in c.stack:
                for e in mt.exits:
                    w, _ = Catalogue.find(Catalogue.scope(snap, mt.cls), e.locators)
                    if w is not None:
                        return _click(w, "close the aim screen before quitting")
            if st.quit_t is not None and self.clock() - st.quit_t < 5.0:
                return _wait("the Quit? flag was pressed: waiting for its dialog")
            if st.quit_clicks >= 3:
                return _fail("the Quit? flag opened nothing (3 presses)")
            w, _ = Catalogue.find(ws, self.cat.locs("quit_flag"))
            if w is None:
                return _wait("no Quit? flag in the HUD yet")
            st.quit_clicks += 1
            st.quit_t = self.clock()
            return _click(w, "the HUD's Quit? flag (surrender)")
        if c.role == "end":
            ws = self.scope(snap, c)
            for key in ("end_home", "end_continue"):
                w, _ = Catalogue.find(ws, self.cat.locs(key))
                if w is not None:
                    return _click(w, f"the end screen: {key}")
            if self.dwell() <= cfg.exit_wait_s:
                return _wait("the end screen: no button yet (it may move on by itself)")
            return self._recover(self._goal_now, snap, c, "the end screen: no home / continue button")
        if c.role == "rematch_lobby":
            return None  # the catalogue's BACK
        return None

    def _leave_popup(self, snap: Any, c: Classified, st: LeaveState) -> Act | None:
        """The surrender dialog the Quit? flag opened: YES."""
        if st.quit_clicks == 0 or st.yes_clicks >= 2 or c.screen_role != "game":
            return None
        ws = self._popup_scope(snap, c)
        w, _ = Catalogue.find(ws, self.cat.locs("quit_yes"))
        how = "text"
        if w is None:
            w = self._confirm_yes_fallback(g_name="leave_match", ws=ws, c=c)
            how = "position"
        if w is None:
            return None
        st.yes_clicks += 1
        return _click(w, f"{c.popup_cls}: YES (surrender; located by {how})")

    def _confirm_yes_fallback(self, *, g_name: str, ws: Sequence[Any], c: Classified) -> Any:
        """CConfirmationScreen's buttons have no static names (A1) and the live texts may not be YES / NO: the
        popup's buttons (clickable, button-flagged or a ``*Button`` class, no screen widget) in tree order; YES = the
        right one of the pair (the old navigator's measured QUIT_YES (690, 540) is right of NO in the 1089 pt
        window). Logged with the tree order. None unless exactly two buttons stand side by side."""
        btns = [w for w in ws if clickable(w) and getattr(w, "kind", "widget") != "screen"
                and (getattr(w, "button", False) or str(getattr(w, "cls", "")).endswith("Button"))]
        self._row("nav_confirm_fallback", goal=g_name, popup=c.popup_cls, buttons=[describe(w) for w in btns])
        if len(btns) != 2:
            return None
        a, b = sorted(btns, key=lambda w: centre(w)[0])
        if abs(centre(a)[1] - centre(b)[1]) > max(rect_xywh(a.rect)[3], rect_xywh(b.rect)[3]):
            return None  # not side by side: not the YES / NO pair
        return b

    # ---- the lobby / rooms ----
    @staticmethod
    def _find_any(ws: Sequence[Any], locs: Sequence[Locator]) -> Any:
        """The first widget a locator matches, clickable or not (the READY button after the press)."""
        for loc in locs:
            for w in ws:
                if getattr(w, "visible", True) and loc.matches(w):
                    return w
        return None

    @staticmethod
    def _tower_with_parent(w: Any, by_path: dict[tuple, Any]) -> str | None:
        """The tower a card / slot shows: the widget's own (name / text / extra), else its parent's: A1's lobby cards
        are CTowerButton widgets (the tower in their ``extra.tower`` / ``extra.icon``, ``extra.empty`` for an empty
        slot) around the inner button that takes the touch ("Tower" / "TowerLoadout")."""
        parent = by_path.get(tuple(getattr(w, "path", ()) or ())[:-1])
        pex = getattr(parent, "extra", None) or {}
        if isinstance(pex, dict) and pex.get("empty") is True:
            return None
        t = tower_of(w)
        if t is None and parent is not None:
            t = tower_of(parent)
        return t

    def _slots(self, ws: Sequence[Any]) -> list[Slot]:
        """The loadout slots (``loadout_slot`` widgets, left to right, the first ``loadout_size``: the fourth is the
        random bonus), each with the tower it shows (None: empty)."""
        locs = self.cat.locs("loadout_slot")
        by_path = {tuple(getattr(w, "path", ()) or ()): w for w in ws}
        out = [w for w in ws if getattr(w, "visible", True) and any(l.matches(w) for l in locs)
               and not any(l.matches(w) for l in self.cat.locs("picker_card"))]
        out.sort(key=lambda w: (rect_xywh(w.rect)[0], rect_xywh(w.rect)[1]))
        return [Slot(w, self._tower_with_parent(w, by_path)) for w in out[:self.cfg.loadout_size]]

    def _cards(self, ws: Sequence[Any], slot_keys: set) -> list[tuple[Any, str]]:
        """The picker's visible cards with their towers (inside the ``picker`` widget's subtree when there is one)."""
        by_path = {tuple(getattr(w, "path", ()) or ()): w for w in ws}
        pick = self._find_any(ws, self.cat.locs("picker"))
        if pick is not None:
            p = tuple(getattr(pick, "path", ()) or ())
            sub = [w for w in ws if tuple(getattr(w, "path", ()) or ())[:len(p)] == p and w is not pick]
            ws = sub or ws
        locs = self.cat.locs("picker_card")
        out = []
        for w in ws:
            if wkey(w) in slot_keys or not clickable(w) or not any(l.matches(w) for l in locs):
                continue
            t = self._tower_with_parent(w, by_path)
            if t is not None:
                out.append((w, t))
        return out

    def _lobby_timer(self, ws: Sequence[Any]) -> float | None:
        w = self._find_any(ws, self.cat.locs("lobby_timer"))
        if w is None:
            return None
        m = re.search(r"\d+(\.\d+)?", str(getattr(w, "text", "") or ""))
        return float(m.group(0)) if m else None

    def _room_view(self, ws: Sequence[Any]) -> tuple:
        return tuple(sorted((str(getattr(w, "text", "")), round(rect_xywh(w.rect)[0])) for w in ws
                            if clickable(w) and str(getattr(w, "text", "")).strip()))

    def _room_card(self, snap: Any, c: Classified, ws: Sequence[Any], room: str) -> Any:
        """The enter widget of the card titled ``room`` (whole-text match, case-insensitive) in view; a card holding
        the catalogue's ``room_exclude`` text (the timed Club Arena of the same name) is never entered."""
        pat = re.compile(r"^\s*" + re.escape(room.strip()) + r"\s*$", re.I)
        bounds = None
        root = next((w for w in getattr(snap, "widgets", ()) or () if getattr(w, "cls", "") == c.cls), None)
        if root is not None:
            bx, by, bw, bh = rect_xywh(root.rect)
            if bw > 0 and bh > 0:
                bounds = (bx, by, bx + bw, by + bh)
        excl = re.compile(self.cat.room_exclude, re.I) if self.cat.room_exclude else None
        for t in ws:
            if not clickable(t) or not pat.search(str(getattr(t, "text", "") or "")):
                continue
            if bounds is not None:
                x, y = centre(t)
                if not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]):
                    continue
            card_path = tuple(getattr(t, "path", ()) or ())[:-1]
            card = [w for w in ws if tuple(getattr(w, "path", ()) or ())[:len(card_path)] == card_path]
            if excl is not None and any(excl.search(str(getattr(w, "text", "") or "")) for w in card):
                continue
            # ui-tree-2: the card's whole texts (title, entry fee, prize) go into the enter click's log row
            self.last_card_texts = [str(getattr(w, "text", "") or "") for w in card
                                    if getattr(w, "text", "") and getattr(w, "visible", True)]
            w = self._room_enter(ws, card, t)
            return w if w is not None else t
        return None

    @staticmethod
    def _unnamed_buttons(ws: Sequence[Any]) -> list[Any]:
        """CRoomSelectScreen's unnamed buttons (A1: chevrons and enter buttons are unnamed CSpriteChangeButtons)."""
        return [w for w in ws if clickable(w) and not str(getattr(w, "name", "") or "")
                and getattr(w, "kind", "widget") != "screen"
                and (getattr(w, "button", False) or str(getattr(w, "cls", "")).endswith("Button"))]

    def _room_chevrons(self, ws: Sequence[Any]) -> tuple[Any, Any]:
        """(prev, next) of the room carousel. The catalogue's ``room_prev`` / ``room_next`` first (a build that names
        them); else the position rule: an unnamed button no text widget above it spans in x (a card's enter button
        sits under its title; a chevron beside the cards), the leftmost such one in the left half = prev, the
        rightmost in the right half = next."""
        pw, _ = Catalogue.find(ws, self.cat.locs("room_prev"))
        nw, _ = Catalogue.find(ws, self.cat.locs("room_next"))
        if pw is not None and nw is not None:
            return pw, nw
        texts = [w for w in ws if clickable(w) and re.search(r"[A-Za-z]", str(getattr(w, "text", "") or ""))]
        xs = [rect_xywh(w.rect) for w in ws if clickable(w)]
        if not xs:
            return pw, nw
        mid = (min(r[0] for r in xs) + max(r[0] + r[2] for r in xs)) / 2.0

        def under_text(b: Any) -> bool:
            bx, by = centre(b)
            for t in texts:
                tx, ty, tw, _th = rect_xywh(t.rect)
                if tx <= bx <= tx + tw and centre(t)[1] < by - 1e-6:
                    return True
            return False
        free = [b for b in self._unnamed_buttons(ws) if not under_text(b)]
        left = [b for b in free if centre(b)[0] < mid]
        right = [b for b in free if centre(b)[0] > mid]
        if pw is None and left:
            pw = min(left, key=lambda b: centre(b)[0])
        if nw is None and right:
            nw = max(right, key=lambda b: centre(b)[0])
        return pw, nw

    def _room_enter(self, ws: Sequence[Any], card: Sequence[Any], title: Any) -> Any:
        """The enter button of the card titled ``title``: a ``room_enter`` match inside the card (the title's
        parent's subtree), else among the screen's unnamed buttons (not a chevron); of several, the one nearest
        below the title (smallest |dx|, then dy)."""
        locs = self.cat.locs("room_enter")
        chev = {wkey(w) for w in self._room_chevrons(ws) if w is not None}
        tx, ty = centre(title)

        def pick(cands: Sequence[Any]) -> Any:
            cands = [w for w in cands if wkey(w) not in chev and w is not title]
            # a touch target over a plain label (ui-tree-2: the card's 'ENTRY 50' fee text matches 'entry' too)
            cands = [w for w in cands if _takes_touch(w)] or cands
            if not cands:
                return None
            below = [w for w in cands if centre(w)[1] > ty] or cands
            return min(below, key=lambda w: (abs(centre(w)[0] - tx), abs(centre(w)[1] - ty)))
        for loc in locs:  # the locators in their priority order
            w = pick([w for w in card if clickable(w) and loc.matches(w)])
            if w is not None:
                return w
        return pick([b for b in self._unnamed_buttons(ws)])
