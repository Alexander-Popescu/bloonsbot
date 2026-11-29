"""Navigator2: a goal-driven state machine over the game's own UI tree.  [IO through injected tree / input]

The enactment overhaul's navigation layer (design of record ``enactment_overhaul.md``, agent A2). Nothing about the
screen is assumed: every widget clicked is located in the live :class:`UITree` snapshot at click time (class, name,
text, rect, visible, enabled), so a moved window, a picker page nobody counted or a card order nobody measured cannot
send a click to the wrong place. The screen catalogue (:mod:`bloonsim.live.screens`) says which role a screen class
has, which widgets lead where, and which classes are popups.

**Goals** (each returns a :class:`GoalResult`; a stuck navigation raises :class:`NavigationStuck`):
:meth:`Navigator2.reach`, :meth:`~Navigator2.enter_arena`, :meth:`~Navigator2.pick_loadout`,
:meth:`~Navigator2.enter_practice`, :meth:`~Navigator2.wait_match_start`, :meth:`~Navigator2.leave_match`,
:meth:`~Navigator2.to_main_menu`, :meth:`~Navigator2.quit`, :meth:`~Navigator2.observe` (read-only).

**The loop** (:meth:`Navigator2.run`), the same for every goal: read the tree -> classify -> the goal's done check ->
(a popup: the goal's popup hook, else its catalogued dismiss meaning; an unknown screen: a close meaning; else the
goal's one step) -> at most one click -> wait for the tree to change (bounded) -> repeat. A step budget and a time
limit per goal; every step is a log row (role, the widget with its rect and name, why, the ranking that chose it).

**No blind input.** Every
click is the best-ranked widget of the real tree for the exit's meaning (:meth:`screens.Catalogue.rank` against the
derived table: the client's own buttons read from the binary). There is no key press, no position fallback, no
guessed name anywhere. When no widget carries the meaning on a KNOWN screen the tree is read again for up to
``exit_wait_s`` (it may lag one frame), then the screen's button-like widgets (class, name, text, sprite, rect) are
logged and :class:`NavigationStuck` is raised. A popup is closed only by a widget whose identity or name / text /
sprite tokens say back / close / no / cancel / ok / continue; none: stuck.

**Click effect** (bench_ui_2: QuickPlay and TrainingScreen each clicked twice 0.57 s apart; the second TrainingScreen
click landed on CTrainingScreen's CARD BATTLE HELP and opened a tutorial match). After a click no further input is
sent until its effect shows: the stack or the top screen's role changes, or the clicked widget leaves the tree /
stops being visible / its pressed flag cycles (an in-screen click: any change of the screen's content), the tree
re-read every ``effect_poll_s`` for up to ``click_effect_s``. Nothing: ``nav_click_no_effect`` (the top screen, its
buttons) and only then one more click on that widget; at most ``max_clicks_per_widget`` per widget per screen visit.
No click is ever sent while a CTransitionScreen is on the stack.

**An unexpected match** (a goal through the menus classifies a match, a tutorial included): :meth:`leave_match`
runs (the tutorial overlay's own Quit, else the HUD's Quit flag -> the confirmation's YES: the one place a YES is
pressed, since leaving is the intent), then the goal resumes; at most once per goal.

**Repeats** (the backstop): the same (screen state, action) pair 3 times within the goal's last 12 actions is
``nav_stuck`` + :class:`NavigationStuck` (an A-B oscillation trips after 3 cycles).

**The derived table.** Every screen class with derived rows (its own, its RTTI bases', its hosted components') is acted on by
looking its buttons up in the live tree; no real ui tree record is a precondition for a click on any screen (the
``require_observed`` / ``observed`` arguments are accepted and ignored). Every screen also resolves the generic
meanings (back / home / close / cancel / no / ok / continue: :meth:`screens.Catalogue.generic_exits`) through the
rows whose own words carry them, else the live widget's tokens; a screen with no catalogued exit toward the goal is
left by them. The read-only :meth:`observe` walk (route ``training``: menu -> select play -> training -> back ->
back; route ``arena``: menu -> select play -> BATTLE ARENAS -> the room carousel one page right and one left -> back
-> back, never a room card / enter / fee) writes each distinct screen's real tree to ``<record_dir>/<class>.json``
(memory reads, never screenshots) once the screen has SETTLED (its button rects held over two reads 250 ms apart, at
least 1 s after the stack changed / the last click), the carousel again after each page turn: just a walk.

**Settle before every click** (observe_1, tick 465: the main menu's buttons all in the tree, sliding in from beyond
the left edge, not visible yet). A derived button that EXISTS but is not clickable yet (not visible, no area, outside
the view: the ranking's ``pending``) is waited for, read every ``poll_s`` for up to ``settle_s``; a click goes only to
a widget in view whose rect is unchanged over ``settle_reads`` consecutive reads (a moving target is never clicked);
one that never settles is stuck, with the dump.

**Tree not published yet** (the dylib loads before its UI ring has a frame): the tree is waited for up to
``tree_wait_s``; then :class:`TreeUnavailable` (a clear stop; there is no other navigator and no capture). A
TRUNCATED tree (the walker's record cap cut it: observe_rooms_2 lost CRoomSelectScreen's Back) is read again for up to
``truncated_wait_s`` before a missing exit is a stop, logged ``nav_truncated_wait`` ("truncated: Back may be cut").

**The arena rooms** (observe_rooms_2's real tree, the binary's CRoomSelectScreen::CreateRoomList / CreateRoomCard /
HandleButton and CDeck): a card's enter button is named ``Room`` + the room's data name (``RoomYellow``; the club room
of a tier ``RoomYellow_Club``, its ad button ``RoomYellow_WATCHAD``), the carousel is paged by CDeck's PrevCard /
NextCard (one card per press, disabled at that end, no wrap). :meth:`enter_arena` finds the chosen room's enter button
by its exact name (:func:`room_button_name`), pages toward it until it is in view and enabled, and presses it: the one
click into a room card anywhere (:meth:`Navigator2.room_click_refused` refuses every other, in every goal).

**The rematch lobby** (e10_match4: CLobbyScreen alone after the end screen; its modules Setup -> WaitForOpponent ->
PayOut -> Rematch 'REMATCH?', the binary's CLobbyScreen::Process / CLobbyModule_Rematch::HandleButton /
CLobbyModule_BackOut, :data:`LOBBY_LIVE_PHASE`): left by the REMATCH? module's Quit (label BACK, derived
CLobbyModule_Rematch.Quit: CLobbyModule::Quit), never its Rematch, pressed only while the module is live (phase 2)
and settled; until then waited for (``rematch_exit_s``). After the press took, or when the lobby backs out by itself
(CLobbyModule_BackOut: no exit widget at all while it slides out; match 4 stopped there as 'no exit widget'), the
menu is waited for (``backout_s``): CLobbyScreen::ReturnToMenu shows the rooms and the goal is done.
"""

from __future__ import annotations

import copy
import json
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from bloonsim.live.screens import (GENERIC_MEANINGS, MATCH_ROLES, MEANING_WORDS, TRANSIENT_ROLES, Catalogue,
                                   Classified, Exit, Ranking, button_kind, button_like, centre, check_tower, clickable,
                                   default_catalogue, describe, in_view, labels_of, norm_text, pending_reason,
                                   rect_xywh, tokens, tower_of, view_bounds, wkey)


def button_dump(snap: Any, ws: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    """Every button-like widget (class, name, text with its labels', sprite with its icons', rect) for a log row."""
    out = []
    for w in (ws if ws is not None else getattr(snap, "widgets", ()) or ()):
        if not button_like(w):
            continue
        texts, sprites = labels_of(snap, w)
        d = describe(w)
        out.append({"cls": d["cls"], "name": d["name"], "texts": texts, "sprites": sprites, "rect": d["rect"],
                    "screen": getattr(w, "screen", "")})
    return out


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
    change_timeout_s: float = 3.0  # (the observe walk's grace; the click-effect rule below waits after a click)
    click_effect_s: float = 3.0  # after a click: no further input until its effect is seen, at most this long
    effect_poll_s: float = 0.1  # ... the tree re-read this often while waiting for it
    max_clicks_per_widget: int = 2  # a navigation widget is clicked at most this often per screen visit
    exit_wait_s: float = 3.0  # an exit's widget missing: the tree is read again this long, then stuck
    settle_s: float = 15.0  # an exit's widget in the tree but not clickable yet / moving: waited for this long
    settle_reads: int = 2  # a click goes to a widget whose rect is unchanged over this many consecutive reads
    stuck_repeats: int = 3  # the same (screen state, action) this often ...
    stuck_window: int = 12  # ... within the goal's last this many actions: stuck
    tree_wait_s: float = 30.0
    truncated_wait_s: float = 15.0  # a truncated tree missing an exit's widget: read again this long, then stuck
    # real ui tree records (the observe walk): written only once the screen has settled
    record_after_s: float = 1.0  # at least this long after the stack changed / the last click
    record_stable_s: float = 0.25  # the screen's button rects unchanged over two reads at least this far apart
    chevron_edge: float = 0.2  # a carousel chevron's centre lies in this outer fraction of the view's width
    # the arena route
    queue_s: float = 300.0  # matchmaking longer than this: cancel, back to the rooms, retry
    matchmaking_tries: int = 3
    room_pages: int = 12  # chevron clicks per direction on the room carousel
    enter_wait_s: float = 10.0  # after the enter press: a bare menu / select play is waited through this long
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
    lobby_dead_s: float = 45.0  # a lobby with no module change and no input this long: left by its quit exit
    # the rematch lobby (e10_match4): its exit not live yet (Setup / WaitForOpponent / PayOut / REMATCH? entering)
    # waited this long from the first read of it, then stuck; after the exit press took (or the lobby backs out by
    # itself: CLobbyModule_BackOut), the way out to the menu is waited for this long, then stuck
    rematch_exit_s: float = 45.0
    backout_s: float = 20.0
    # per-goal step budgets (inputs, not polls)
    steps: dict[str, int] = field(default_factory=lambda: {
        "reach": 30, "enter_arena": 80, "pick_loadout": 60, "enter_practice": 30, "wait_match_start": 20,
        "leave_match": 25, "to_main_menu": 40, "observe": 16})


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
    ranking: Ranking | None = None
    #: an in-screen click (a picker card / page, an unpick, READY, a carousel page): its effect is any change of
    #: the screen's content, and the goal counts its own repeats; a navigation click (False) expects the screen to
    #: change, at most ``max_clicks_per_widget`` per screen visit
    content: bool = False


#: the wipe between screens: no click is ever sent while it is on the stack (bench_ui_2: a click into the wipe)
TRANSITION_CLASS = "CTransitionScreen"
#: the Card Battle tutorial's overlay (bench_ui_2 tick 1479: a Battle School click that landed on CARD BATTLE HELP)
TUTORIAL_OVERLAY = "CardBattleTutorialOverlay"
#: BATTLE ARENAS' room carousel and its cards (the spec's room_select entry; observe_rooms_2's real tree):
#: CRoomSelectScreen > ... > CDeck > PrevCard / NextCard and CRoomScrollerItem(#n) > CFlipCard > ... > the card's
#: buttons: 'Room<name>' (enter: derived CRoomSelectScreen.Room), 'Room<name>_WATCHAD' (an ad), 'Help<name>' (flip)
ROOM_SCREEN = "CRoomSelectScreen"
ROOM_CARD = re.compile(r"CRoomScrollerItem")
ROOM_ENTER_ROW = "CRoomSelectScreen.Room"
#: the carousel's chevrons (CDeck::CDeck's literals; CDeck::Process disables PrevCard at the first card and NextCard
#: at the last: no wrap)
CHEVRON_ROWS = {"left": "CDeck.PrevCard", "right": "CDeck.NextCard"}
#: labels a click on the room carousel (or a popup over it) may never carry: an entry / fee / medallion count, a
#: join / play / battle prompt, any digit (a fee, a prize)
ROOM_NEVER_TEXT = re.compile(r"(?i)\benter|\bentry\b|\bfee\b|medal|\bjoin\b|\bplay\b|\bbattle|\bpay\b|\bbuy\b|\d")
#: the arena rooms' data names (RoomInfo's json 'name', server data: the replays' room_name values Yellow, White,
#: Lead, Ceramic, MOAB, BFB, ZOMG and their '_Club' rooms; Rainbow from the card art level_card_04_rainbow only, in
#: the level card order 01_yellow, 02_white, 03_lead, 04_rainbow, 05_ceramic, 06_moab, 07_bfb, ..., 31_zomg). The
#: enter button is 'Room' + the name (CreateRoomList's Format('Room%s') 0x1000c98ed)
ARENA_ROOMS: tuple[str, ...] = ("Yellow", "White", "Lead", "Rainbow", "Ceramic", "MOAB", "BFB", "ZOMG")
#: words of an owner's room name that are not the data name ('Yellow Stadium' -> Yellow)
ROOM_NAME_WORDS = re.compile(r"(?i)\b(stadium|arena|room|bloon|battle)s?\b")
#: the enter button's labels that do not enter (CreateCardEntryCost): 'Get More' (the medallions are short of the
#: fee: the press opens CStoreScreen, 0x1000ce0d9 / 0x1000cd576), 'Join Club' (a club room, 0x1000ce35f)
ENTER_REFUSED_LABELS = re.compile(r"(?i)\bget\s*more\b|\bjoin\s*club\b")
#: the ad prompt the enter press may raise (ShowVideoPrompt: CConfirmationScreen ids VideoMedallions / VideoEnergy):
#: its decline, whose HandleButton case calls GoToMatchMakingScreen(true) (0x1000cd054)
AD_DECLINES: tuple[str, ...] = ("ConfirmNoVideoMedallions", "ConfirmNoVideoEnergy")
#: the lobby's modules as the binary runs them (ui-tree-2 ``lobby_module`` / ``lobby_state`` / ``lobby_phase`` /
#: ``lobby_next`` of CLobbyScreen). CLobbyScreen::Process (0x100558572) hands a pending button press to
#: CLobbyScreen::HandleButton only while the current module's phase is 2 (0x1005585bb: ``cmpl $0x2, 0x8(module)``;
#: otherwise the press is dropped, 0x1005585c9); a module whose phase reaches 0 with no next module (-1) ends the
#: screen: state 7 -> EnterGame (the match), any other -> ReturnToMenu (0x100558600..0x100558629: the rooms).
#: CLobbyModule_Rematch::HandleButton: 'Quit' (label BACK) -> CLobbyModule::Quit() (0x100053752: the leave flag, then
#: PlayerDisconnected: the module exits, phase 3, next 8 = CLobbyModule_BackOut); 'Rematch' -> SendNetEvent(0x2d) +
#: SetRematchReady (0x1000538ed / 0x100053910: the rematch request, never pressed). CLobbyModule_BackOut::Exit sets
#: phase 3 and starts the slide-out transition, ::Process sets phase 0 once it ended (0x1003a7463)
LOBBY_LIVE_PHASE = 2
LOBBY_BACKOUT = "CLobbyModule_BackOut"
LOBBY_ENTER_GAME_STATE = 7


def buttons_cut(snap: Any) -> bool:
    """The tree may lack a button: the walker's record cap cut it and its counts say button-like widgets were cut or
    children never walked (layout 3: ``Snapshot.cut``; observe_rooms_3 cut sprites only), or it gives no counts
    (layout 2: observe_rooms_2 lost Back)."""
    if not getattr(snap, "truncated", False):
        return False
    cut = getattr(snap, "cut", None) or {}
    if "button" not in cut:
        return True
    return bool(cut.get("button") or cut.get("unwalked"))


def room_button_name(room: str) -> str:
    """The enter button's name of the owner's room ``room``: 'Room' + its data name (:data:`ARENA_ROOMS`, matched
    case-insensitively after dropping stadium / arena / room / bloon: 'Yellow Stadium' -> RoomYellow, 'zomg' ->
    RoomZOMG); 'RoomX' is taken as given; a single-word name the table does not hold is used verbatim (a server room
    the replays have not shown). A club room (a '_Club' / 'club' name) or an ad button is never entered: ValueError."""
    s = str(room or "").strip()
    if re.search(r"(?i)club|_watchad", s):
        raise ValueError(f"room {room!r}: a club room / an ad button is never entered")
    if re.fullmatch(r"Room[A-Za-z0-9_]+", s):
        return s
    key = "".join(ROOM_NAME_WORDS.sub(" ", s).split())
    name = next((r for r in ARENA_ROOMS if r.lower() == key.lower()), None)
    if name is None:
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            raise ValueError(f"room {room!r}: not an arena room name ({', '.join(ARENA_ROOMS)})")
        name = key
    return "Room" + name


def _window_state(snap: Any) -> dict[str, Any] | None:
    """The snapshot's window state (ui-tree-2 ``Snapshot.window_state``) for a log row, None when unknown."""
    fn = getattr(snap, "window_state", None)
    try:
        st = fn() if callable(fn) else None
    except Exception:  # noqa: BLE001
        st = None
    return {k: v for k, v in st.items() if k != "frame"} if st else None


def _click(w: Any, why: str, ranking: Ranking | None = None, *, content: bool = False) -> Act:
    return Act("click", widget=w, why=why, ranking=ranking, content=content)


def _wait(why: str, s: float = 0.0) -> Act:
    return Act("wait", wait_s=s, why=why)


def _done(why: str = "", **detail: Any) -> Act:
    return Act("done", why=why, detail=detail)


def _fail(why: str, **detail: Any) -> Act:
    return Act("fail", why=why, detail=detail)


MENU_ROLES = frozenset({"menu", "select_play", "room_select", "training", "menu_sub"})


# ======================================================================================================================
# goals
# ======================================================================================================================
class Goal:
    name = "goal"
    #: a disconnect popup ends this goal (the caller is in a flow that cannot continue)
    ends_on_disconnect = False
    #: a goal through the menus: a match found on the way (a tutorial a stray click opened) is left with
    #: :meth:`Navigator2.leave_match` and the goal resumes, at most once per goal
    expects_menus = False

    def __init__(self, nav: "Navigator2", *args: Any) -> None:
        self.nav = nav
        self.args = args
        self.t0 = nav.clock()
        self.disconnects0 = nav.disconnects
        self.matches_left = 0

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

    def unknown(self, snap: Any, c: Classified) -> Act | None:
        """An unknown screen: the goal's own step (None: :meth:`Navigator2._close`, the generic close)."""
        return None

    def disconnected(self) -> bool:
        return self.ends_on_disconnect and self.nav.disconnects > self.disconnects0


class Reach(Goal):
    name = "reach"

    def __init__(self, nav: "Navigator2", role: str) -> None:
        super().__init__(nav, role)
        self.target = role
        self.expects_menus = role not in MATCH_ROLES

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
        self.tutorial_clicks = 0
        self.placement_clicks = 0
        #: the rematch lobby: first read of it, the exit press, when it was seen leaving (BackOut / the press took)
        self.rematch_t0: float | None = None
        self.rematch_press_t: float | None = None
        self.rematch_left_t: float | None = None


class LeaveMatch(Goal):
    """Out of the match. An open tower placement is cancelled first by its own Trash button (it keeps the end screen
    from showing). ``wait_end_s`` > 0: the caller says the match ended by itself; the end screen is waited for that
    long, and after it the HUD's Quit? flag (the surrender button) is pressed only when ``over`` is given: the run's
    game-over read from the game's own state (``run.RunFeed._game_over``: a slot's over2, CGame+0xe16, risen 0 -> 1
    during the run or its lives at 0, held on 3 snapshots over 0.5 s). No ``over``: the goal fails, nothing pressed. A
    surrender dialog opening after that press says the match is live: YES is not pressed, the goal fails.
    ``wait_end_s`` 0: the caller abandons a match that is not over (a stop, an unexpected match): Quit? -> YES."""
    name = "leave_match"

    def __init__(self, nav: "Navigator2", wait_end_s: float = 0.0, over: str | None = None) -> None:
        super().__init__(nav, wait_end_s)
        self.until = self.t0 + float(wait_end_s or 0.0)
        self.ended = self.until > self.t0
        self.over = over
        self.st = LeaveState()

    @property
    def timeout_s(self) -> float:
        return 150.0 + max(0.0, self.until - self.t0)

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role in MENU_ROLES:
            return _done(f"out of the match ({c.role})", quit_clicks=self.st.quit_clicks)
        return None

    def popup(self, snap: Any, c: Classified) -> Act | None:
        a = self.nav._leave_popup(snap, c, self.st)
        if a is not None and self.ended:
            return _fail(f"the Quit? flag opened a surrender dialog ({c.popup_cls}): the match is not over, YES is "
                         f"not pressed")
        return a

    def act(self, snap: Any, c: Classified) -> Act:
        nav = self.nav
        why = "surrender: the caller leaves a match that is not over"
        if c.role == "game":
            a = nav._cancel_placement(snap, c, self.st)
            if a is not None:
                return a
            if self.ended:
                if nav.clock() < self.until:
                    return _wait("the match ended: waiting for the end screen")
                waited = self.until - self.t0
                if not self.over:
                    return _fail(f"no end screen within {waited:g} s and no game-over read from the game's state: "
                                 f"the Quit? flag (surrender) is not pressed")
                why = f"no end screen within {waited:g} s; the game's state says the match is over: {self.over}"
        a = nav._leave_act(snap, c, self.st, why)
        return a if a is not None else nav._route_act(snap, c, "menu")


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
    expects_menus = True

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
            rk = nav.rank_meaning(snap, c, "practice")
            if rk is None or rk.best is None:
                return nav.no_exit(snap, c, "Battle School: no derived Practice button (CTrainingScreen.Practice)"
                                            + (f" ({rk.why})" if rk is not None and rk.why else ""))
            if self.clicks == 0 or nav.dwell() > nav.cfg.exit_wait_s:
                self.clicks += 1
                return _click(rk.best, "Battle School's practice button (derived CTrainingScreen.Practice)", rk)
            return _wait("Battle School: the practice click has not moved the screen yet")
        if c.role in ("matchmaking",) or c.role in TRANSIENT_ROLES:
            return _wait(f"{c.role}: connecting to the practice lobby")
        if c.role in MATCH_ROLES or c.role == "rematch_lobby":
            return _fail(f"in a match ({c.role}): leave it first")
        return nav._route_act(snap, c, "training")


class EnterArena(Goal):
    name = "enter_arena"
    expects_menus = True

    """BATTLE ARENAS -> the chosen room's matchmaking -> its lobby. The room is identified by its enter button's NAME
    (:func:`room_button_name`: 'Yellow Stadium' -> RoomYellow; never a '_Club' or '_WATCHAD' button, never a title
    word, never a card position): :meth:`Navigator2.room_enter_button` places it against the view; off-view to the
    left the carousel is paged with PrevCard, to the right with NextCard (one card per press; a disabled chevron is
    that end), until it is in view, visible and enabled; then it is pressed (the one click
    :meth:`Navigator2.room_click_refused` allows inside a card, and only in this goal). Not in the tree (the walker's
    record cap cut the cards: observe_rooms_2): a sweep left to PrevCard's end, then right to NextCard's end. Its label
    'Get More' (the medallions are short of the fee: the press would open the store) or 'Join Club' is refused. After
    the press: the screen closes (a bare menu is waited through for ``enter_wait_s``), an ad prompt (CConfirmationScreen
    FREE MEDALLIONS / FREE ENERGY) is declined by its ConfirmNoVideo* (the binary's decline goes on to matchmaking), a
    store screen ends the goal; matchmaking longer than ``queue_s`` is cancelled and the room entered again, at most
    ``matchmaking_tries`` presses."""

    def __init__(self, nav: "Navigator2", room: str) -> None:
        super().__init__(nav, room)
        self.room = room
        self.button = room_button_name(room)
        #: the names this goal may press on the room screen (room_click_refused's allow-list)
        self.allow: tuple[str, ...] = (self.button,) + AD_DECLINES
        self.entered = 0
        self.t_entered: float | None = None
        self.cancelled = 0
        self.declined = 0
        self.pages = 0
        self.side_pages: dict[str, int] = {"left": 0, "right": 0}
        #: the target not in the (truncated) tree: the side being swept, then the other; the ends reached
        self.sweep: str | None = None
        self.ends: list[str] = []
        self.wait_key: tuple | None = None
        self.wait_t0 = 0.0

    @property
    def timeout_s(self) -> float:
        cfg = self.nav.cfg
        return 180.0 + cfg.matchmaking_tries * (cfg.queue_s + 60.0)

    def _waited(self, *key: Any) -> float:
        """Seconds the goal has been in the waiting state ``key`` (a new key starts the clock)."""
        if key != self.wait_key:
            self.wait_key, self.wait_t0 = key, self.nav.clock()
        return self.nav.clock() - self.wait_t0

    def detail(self) -> dict[str, Any]:
        return {"room": self.room, "button": self.button, "entered": self.entered, "cancelled": self.cancelled,
                "page_turns": self.pages, "declined": self.declined, "ends": list(self.ends)}

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.clean and c.role == "lobby":
            return _done(f"in the {self.room} lobby ({self.button})", **self.detail())
        return None

    def popup(self, snap: Any, c: Classified) -> Act | None:
        """The ad prompt the enter press may raise (ShowVideoPrompt): its ConfirmNoVideo* (the decline goes on to
        GoToMatchMakingScreen); any other popup: the catalogued dismiss."""
        if self.entered and c.popup_cls == "CConfirmationScreen" and self.declined < 2:
            ws = self.nav._popup_scope(snap, c)
            w = next((x for x in ws if button_like(x) and str(getattr(x, "name", "") or "") in AD_DECLINES), None)
            if w is not None:
                self.declined += 1
                return _click(w, f"the ad prompt after entering {self.button}: {w.name} (CRoomSelectScreen::"
                                 f"HandleButton's decline: GoToMatchMakingScreen)")
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        if c.role == "room_select":
            return self._rooms(snap, c)
        if self.entered and c.cls == "CStoreScreen":
            return _fail(f"{self.button} opened the store (not enough medallions for the fee: BuyMoreMedallions)",
                         **self.detail())
        if self.entered and c.role in ("menu", "select_play") and self.t_entered is not None and \
                nav.clock() - self.t_entered <= cfg.enter_wait_s:
            return _wait(f"{self.button} pressed: the room screen closed, waiting for matchmaking")
        if c.role == "matchmaking":
            if nav.dwell() > cfg.queue_s:
                for e in (c.spec.exits if c.spec else ()):
                    rk = nav.rank_exit(snap, c, e)
                    if rk.best is not None:
                        self.cancelled += 1
                        return _click(rk.best, f"matchmaking over {cfg.queue_s:g} s: {e.meaning}, retry", rk)
                return nav.no_exit(snap, c, f"matchmaking over {cfg.queue_s:g} s: no widget to leave the queue")
            return _wait("matchmaking: waiting for an opponent")
        if c.role in TRANSIENT_ROLES:
            return _wait(c.role)
        if c.role in MATCH_ROLES:
            return _fail(f"in a match ({c.role}): leave it first")
        return nav._route_act(snap, c, "room_select")

    def _rooms(self, snap: Any, c: Classified) -> Act:
        """One step on the carousel: press the target's enter button when it is in view and enabled, else page
        toward it (:class:`EnterArena`)."""
        nav, cfg = self.nav, self.nav.cfg
        w, rec = nav.room_enter_button(snap, c, self.button)
        st = rec["state"]
        if st == "ready":
            if self.entered >= cfg.matchmaking_tries:
                return _fail(f"no match after {self.entered} presses of {self.button}", **self.detail())
            refused = nav.room_click_refused(snap, c, w, allow=self.allow)
            if refused is not None:
                return _fail(f"{self.button}: refused ({refused})", **self.detail())
            self.entered += 1
            self.t_entered = nav.clock()
            self.sweep = None
            a = _click(w, f"enter {self.room}: its enter button {self.button} (press {self.entered} of "
                          f"{cfg.matchmaking_tries}; labels {rec['labels']})")
            a.detail.update(button=self.button, labels=list(rec["labels"]), card_texts=list(rec["card_texts"]))
            nav.last_card_texts = list(rec["card_texts"])
            return a
        if st == "refused":
            return _fail(f"{self.button}: {rec['why']}", **self.detail())
        if st in ("pending", "disabled"):
            if self._waited(st, self.button) <= cfg.settle_s:
                return _wait(f"{self.button} in view: {rec['why']}", cfg.poll_s)
            return _fail(f"{self.button} in view but {rec['why']} for {cfg.settle_s:g} s (the room is not available)",
                         **self.detail())
        if st in ("left", "right"):
            self.sweep = None
            return self._page(snap, c, st, rec, w)
        # missing: not in the tree
        if not rec["truncated"]:
            if self._waited(st, self.button) <= cfg.exit_wait_s:
                return _wait(f"no {self.button} in the tree: reading it again", cfg.poll_s)
            return _fail(f"no {self.button} on the room carousel (enter buttons in the tree: {rec['rooms']})",
                         **self.detail())
        if self.sweep is None:
            self.sweep = next((s for s in ("left", "right") if s not in self.ends), None)
            if self.sweep is None:
                return _fail(f"no {self.button} in the truncated tree after both ends ({self.pages} page turns; "
                             f"enter buttons seen: {rec['rooms']})", **self.detail())
        return self._page(snap, c, self.sweep, rec, None)

    def _page(self, snap: Any, c: Classified, side: str, rec: dict[str, Any], target: Any) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        w, ch = nav.room_chevron(snap, c, side)
        if ch["state"] == "end":
            if target is None and self.sweep == side:  # the sweep reached this end: the other way next
                if side not in self.ends:
                    self.ends.append(side)
                nav._row("nav_room_sweep_end", goal=self.name, side=side, button=self.button, why=ch["why"],
                         pages=self.pages)
                self.sweep = None
                return _wait(f"no {self.button} in the tree up to the {side} end ({ch['why']})", 0.0)
            if self._waited("end", side) <= cfg.settle_s:
                return _wait(f"{self.button} is to the {side} but {ch['why']}", cfg.poll_s)
            return _fail(f"{self.button} is to the {side} ({rec['why']}) but {ch['why']}", **self.detail())
        if w is None:
            limit = cfg.settle_s if ch["state"] == "pending" else \
                (cfg.truncated_wait_s if ch["truncated"] else cfg.exit_wait_s)
            if self._waited(ch["state"], side) <= limit:
                return _wait(f"paging {side} toward {self.button}: {ch['why']}", cfg.poll_s)
            return _fail(f"paging {side} toward {self.button}: {ch['why']}", **self.detail())
        if self.side_pages[side] >= cfg.room_pages:
            return _fail(f"{self.button}: {self.side_pages[side]} page turns {side} and it is not in view",
                         **self.detail())
        refused = nav.room_click_refused(snap, c, w, allow=self.allow)
        if refused is not None:
            return _fail(f"the {side} chevron {w.name!r}: refused ({refused})", **self.detail())
        self.side_pages[side] += 1
        self.pages += 1
        a = _click(w, f"page {side} toward {self.button} ({rec['why']}; {ch['name']}, turn {self.pages})",
                   content=True)
        # the repeat rule's progress (a truncated tree shows the same visible texts on every page) and the click's
        # effect (the target card moves)
        a.detail["progress"] = [rec.get("x"), self.pages if target is None else None]
        watch = wkey(target) if target is not None else rec.get("anchor")
        if watch is not None:
            a.detail["watch"] = watch
        return a


#: the observe walk's routes: (role, step, argument) in order. ``click``: the best-ranked widget of the meaning;
#: ``chevron``: the room carousel's chevron of that side (:meth:`Navigator2.room_chevron`), clicked once; ``record``:
#: the screen's record again under that suffix once it has settled (the carousel after a page turn). Every screen's
#: own record is written before the walk's first click on it (:meth:`Navigator2.record_unsettled`)
OBSERVE_ROUTES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "training": (("menu", "click", "play"), ("select_play", "click", "training"), ("training", "click", "back"),
                 ("select_play", "click", "back")),
    # menu -> QUICK PLAY -> BATTLE ARENAS -> the room carousel: one page right, one page left, BACK, BACK. Never a
    # room card, an enter button or a fee: no matchmaking, no lobby (offline-safe)
    "arena": (("menu", "click", "play"), ("select_play", "click", "arena"), ("room_select", "chevron", "right"),
              ("room_select", "record", "page_right_1"), ("room_select", "chevron", "left"),
              ("room_select", "record", "page_left_1"), ("room_select", "click", "back"),
              ("select_play", "click", "back")),
}
#: an online flow: the observe walk never goes there; reaching one ends it at once (the caller quits the game)
OBSERVE_STOP_ROLES = frozenset({"matchmaking", "lobby", "rematch_lobby"})


class Observe(Goal):
    """The read-only walk that makes real ui tree records, over one of :data:`OBSERVE_ROUTES` (``training``: main menu
    -> select play -> training -> back -> back; ``arena``: main menu -> select play -> BATTLE ARENAS -> the room
    carousel, one page right and one left, back -> back), each click the best-ranked widget for the exit's meaning (the
    derived table, like every goal). Each distinct screen's tree is written once it has SETTLED
    (:meth:`Navigator2.record_unsettled`: its buttons' rects held over two reads 250 ms apart, at least 1 s after the
    stack changed / the last click; observe_rooms_1's records were written while the screens slid in, every button
    visible=False), and before the walk clicks anything on it; the carousel is recorded again after each page turn
    (``<class>_page_<side>_1.json``). On the arena route a popup / unknown screen is closed only by a widget whose
    identity is a derived row (its close), and no click ever goes to a room card, an enter button or a widget whose
    labels say enter / fee / medallions (:meth:`Navigator2.room_click_refused`). The chevrons are CDeck's PrevCard /
    NextCard by name (:meth:`Navigator2.room_chevron`); a disabled one (the carousel's end) or a missing one skips
    that page turn (logged, in the result's ``skipped``), the walk goes on back to the menu. Just a walk: no other
    goal depends on it."""

    name = "observe"
    expects_menus = True

    def __init__(self, nav: "Navigator2", route: str = "training") -> None:
        if route not in OBSERVE_ROUTES:
            raise ValueError(f"observe route {route!r}: one of {sorted(OBSERVE_ROUTES)}")
        super().__init__(nav, route)
        self.route = route
        self.plan = OBSERVE_ROUTES[route]
        self.i = 0
        self.t_click = nav.clock()
        self.t_step = nav.clock()
        self.written: list[str] = []
        #: record keys whose screen settled (written, or a tree without the walker's bytes: nothing to write)
        self.done_keys: set[str] = set()
        self.skipped: list[dict[str, Any]] = []
        self.views: list[dict[str, Any]] = []  # the carousel's records: key, the room cards' texts
        self.after: str = ""  # the chevron click a page record follows (its effect)

    @property
    def timeout_s(self) -> float:
        return 90.0 if self.route == "training" else 180.0

    def detail(self) -> dict[str, Any]:
        return {"route": self.route, "records": list(self.written), "skipped": list(self.skipped),
                "views": list(self.views)}

    def _advance(self) -> None:
        self.i += 1
        self.t_step = self.nav.clock()

    def _record(self, snap: Any, c: Classified, suffix: str = "", *, force: bool = False) -> bool:
        """The screen's record (``suffix``: a second one) once it has settled; True when that step is done."""
        nav = self.nav
        key = nav.record_key(c, suffix)
        if key in self.done_keys:
            return True
        unsettled = nav.record_unsettled(snap, c)
        if unsettled is not None and not force:
            return False
        info: dict[str, Any] = {}
        if c.cls == ROOM_SCREEN and c.popup_cls is None:
            info["view"] = nav.room_view_texts(snap, c)
            if suffix:
                info["after"] = {"click": self.after, "effect": nav.last_effect}
        p = nav.write_record(snap, c, suffix=suffix, force=force, why=f"observe ({self.route}): the read-only walk",
                             **info) or nav.records.get(key)  # written already (a held click undid this step)
        self.done_keys.add(key)
        if p is not None and p not in self.written:
            self.written.append(p)
        nav._row("nav_observe_record", goal=self.name, route=self.route, key=key, role=c.role, path=p,
                 settled=unsettled is None, why=unsettled, since_change_s=round(nav.since_change(), 2),
                 note="written" if p is not None else "nothing written (no record_dir / not a walker snapshot)",
                 **{k: v for k, v in info.items() if k in ("view", "after")})
        if "view" in info and key not in {v["key"] for v in self.views}:
            prev = self.views[-1]["view"] if self.views else None
            self.views.append({"key": key, "view": info["view"], "same_as_before": prev == info["view"]})
        return True

    def _settle_or_force(self, snap: Any, c: Classified, suffix: str, what: str) -> Act | None:
        """None when the record step is done; else a wait while the screen settles, up to ``settle_s`` after the
        stack change / the last click, then the record is written flagged unsettled (``settled: false`` with why)."""
        nav = self.nav
        if self._record(snap, c, suffix):
            return None
        why = nav.record_unsettled(snap, c) or ""
        if nav.since_change() > nav.cfg.settle_s:
            nav._row("nav_ui_record_unsettled", goal=self.name, screen=nav.record_key(c, suffix), why=why,
                     note=f"never settled within {nav.cfg.settle_s:g} s: written flagged settled=false")
            self._record(snap, c, suffix, force=True)
            return None
        return _wait(f"observe: {what} settling before its record ({why})", nav.cfg.poll_s)

    def done(self, snap: Any, c: Classified) -> Act | None:
        if c.role in OBSERVE_STOP_ROLES or c.screen_role in OBSERVE_STOP_ROLES:
            return _fail(f"observe: an online screen ({c.role} {list(c.stack)}): the walk never goes there",
                         **self.detail())
        self._record(snap, c)  # every distinct screen once, once it has settled
        if self.i >= len(self.plan) and c.clean and c.role == "menu":
            sk = f" ({len(self.skipped)} step(s) skipped: {[s['step'] for s in self.skipped]})" if self.skipped else ""
            return _done(f"observed ({self.route}): back on the main menu{sk}", **self.detail())
        return None

    def act(self, snap: Any, c: Classified) -> Act:
        nav = self.nav
        if c.role in TRANSIENT_ROLES:
            return _wait(f"{c.role}")
        if self.i >= len(self.plan):
            return nav.no_exit(snap, c, f"observe: the walk ended on {c.role}, not the main menu")
        role, kind, arg = self.plan[self.i]
        if c.role != role:
            prev = next((p for p in reversed(self.plan[:self.i]) if p[1] != "record"), None)
            if prev is not None and c.role == prev[0] and \
                    nav.clock() - self.t_click <= nav.cfg.change_timeout_s + nav.cfg.exit_wait_s:
                return _wait(f"observe: the {prev[2]} click has not moved the screen yet")
            return nav.no_exit(snap, c, f"observe: expected {role}, on {c.role}")
        a = self._settle_or_force(snap, c, "", nav.record_key(c))  # the screen's own record before any click on it
        if a is not None:
            return a
        if kind == "record":
            a = self._settle_or_force(snap, c, arg, nav.record_key(c, arg))
            if a is not None:
                return a
            self._advance()
            return _wait(f"observe: recorded {nav.record_key(c, arg)}", 0.0)
        if kind == "chevron":
            return self._chevron(snap, c, arg)
        rk = nav.rank_meaning(snap, c, arg)
        if rk is not None and rk.best is not None:
            self._guard(snap, c, rk.best, f"{role} ({arg})")
            self._advance()
            self.t_click = nav.clock()
            return _click(rk.best, f"observe: {role} ({arg})", rk)
        return nav.no_exit(snap, c, f"observe: no widget for {arg!r} on {role}"
                                    + (f" ({rk.why})" if rk is not None and rk.why else ""),
                           missing=nav.exit_names(c, arg))

    def _guard(self, snap: Any, c: Classified, w: Any, what: str) -> None:
        """Never a click on a room card / an enter button / an entry fee: stuck instead (belt and braces: no step
        of the walk ranks one)."""
        why = self.nav.room_click_refused(snap, c, w)
        if why is not None:
            self.nav._stuck(self, snap, c, f"observe: refused to click {describe(w)['name']!r} for {what}: {why}")

    def _chevron(self, snap: Any, c: Classified, side: str) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        w, rec = nav.room_chevron(snap, c, side)
        waited = nav.clock() - max(self.t_step, nav._dwell_t0)
        if w is None:
            # pending: coming into view; missing: read again (a truncated tree longer: it may be cut); the end (the
            # chevron disabled: CDeck::Process at the first / last card): no page that way, skipped at once
            if rec["state"] == "pending" and waited <= cfg.settle_s:
                return _wait(f"observe: the {side} chevron is not clickable yet", cfg.poll_s)
            limit = cfg.truncated_wait_s if rec["truncated"] else cfg.exit_wait_s
            if rec["state"] == "missing" and waited <= limit:
                if rec["truncated"]:
                    nav.truncated_note(snap, c, [rec["name"]])
                return _wait(f"observe: no {side} chevron ({rec['why']}): reading the tree again", cfg.poll_s)
            skip = [f"chevron {side}"]
            self._advance()
            if self.i < len(self.plan) and self.plan[self.i][1] == "record":
                skip.append(f"record {self.plan[self.i][2]}")
                self._advance()
            self.skipped.append({"step": f"chevron {side}", "why": rec["why"], "skipped": skip})
            nav._row("nav_observe_skip", goal=self.name, steps=skip, why=rec["why"], buttons=button_dump(snap))
            self.nav.echo(f"  observe: no {side} chevron ({rec['why']}): skipped")
            return _wait(f"observe: no {side} chevron: skipped {skip}", 0.0)
        self._guard(snap, c, w, f"the {side} chevron")
        self._advance()
        self.t_click = nav.clock()
        self.after = f"the {side} chevron"
        a = _click(w, f"observe: the room carousel's {side} chevron {rec['name']!r} (derived {rec['row']})",
                   content=True)
        a.detail["chevron"] = {k: rec[k] for k in ("side", "name", "row", "cards")}
        cards = nav._room_cards(nav.scope(snap, c))
        if cards:  # the page turn's effect: the first card moves (off-view cards keep their texts and flags)
            a.detail["watch"] = wkey(cards[0])
        return a

    def popup(self, snap: Any, c: Classified) -> Act | None:
        if self.route == "training":
            return None  # the catalogued dismiss / generic close (_popup_step), as before
        ps = c.popup_spec
        if ps is not None and ps.hands_off:
            return None
        if c.screen_role in OBSERVE_STOP_ROLES:
            return None
        a = self._settle_or_force(snap, c, "", self.nav.record_key(c))
        return a if a is not None else self._derived_close(snap, c, f"popup {c.popup_cls}")

    def unknown(self, snap: Any, c: Classified) -> Act | None:
        if self.route == "training":
            return None
        a = self._settle_or_force(snap, c, "", self.nav.record_key(c))
        return a if a is not None else self._derived_close(snap, c, f"unknown screen {list(c.unknown) or [c.top]}")

    def _derived_close(self, snap: Any, c: Classified, why: str) -> Act:
        """Close it by a widget whose identity is one of its derived rows (its close / back / no / ok ...), never a
        word match on an unknown widget, never a room / fee widget; none: :meth:`Navigator2.no_exit`."""
        nav = self.nav
        rk = nav.rank_close(snap, c)
        reason = rk.why if rk is not None else "no close exit"
        if rk is not None and rk.best is not None:
            top = next(r for r in rk.rows if r.widget is rk.best)
            if top.identity is None:
                reason = f"its best close {describe(rk.best)['name']!r} has no derived identity ({top.why})"
            else:
                refused = nav.room_click_refused(snap, c, rk.best)
                if refused is None:
                    return _click(rk.best, f"{why}: its derived close {top.identity} ({rk.meaning})", rk)
                reason = f"its close {describe(rk.best)['name']!r} is refused: {refused}"
        return nav.no_exit(snap, c, f"observe: {why}: no derived close ({reason})")


#: the POWERS & TOWERS route (screens_spec: powers_towers_bloons_menu, powers_management): the main menu's button
#: (derived CMainMenuScreen.PowersTowersBloonsMenu, next screen PowersTowersBloonsMenuScreen), that menu, the powers page
POWERS_MENU_EXIT = Exit(to="menu_sub", meaning="powers_towers", derived=("CMainMenuScreen.PowersTowersBloonsMenu",),
                        why="CMainMenuScreen.PowersTowersBloonsMenu: POWERS & TOWERS")
POWERS_MENU = "CPowersTowersBloonsMenuScreen"
POWERS_PAGE = "CPowersManagementScreen"
#: labels the powers walk never taps (a spend, a shop, an unlock, an upgrade, an XP converter, a price)
POWERS_NEVER = re.compile(r"(?i)buy|purchase|medal|coin|unlock|upgrade|store|shop|price|cost|\bxp\b|convert|\$")


class PowersExplore(Goal):
    """The read-only POWERS & TOWERS walk (``powers --explore``): main menu -> POWERS & TOWERS (its derived button) ->
    the one button of that menu whose name / text tokens say power and whose labels carry no :data:`POWERS_NEVER`
    word -> the powers page. Each screen of the route (and a popup / unknown screen over it) is dumped once it has
    settled (:meth:`Navigator2.record_unsettled`; forced after ``settle_s``): every widget (path, class, name, text,
    sprite, rect, visible / enabled, flags, ``extra``) into ``out`` (one JSON, rewritten after each dump) and a
    ``nav_powers_dump`` log row. Done when the powers page is dumped; no single powers button, a popup / unknown
    screen over the route or any other screen: fail (the caller backs out to the main menu and quits). The power
    names the page shows (``extra.power`` or a ``<Category>Power_<Name>`` word) are the result's ``powers_seen``."""

    name = "powers"
    expects_menus = True

    def __init__(self, nav: "Navigator2", out: str | Path, want: Sequence[str] = ()) -> None:
        super().__init__(nav, str(out))
        self.out = Path(out)
        self.want = list(want)
        self.dumps: dict[str, dict[str, Any]] = {}
        self.menu_clicks = 0
        self.tab_clicks = 0
        self.powers_seen: list[str] = []
        self.equipped: list[str | None] = []  # the loadout slots' icon sprites (powers_monkey_glue, ...)
        self.slot_clicked = False
        self.titles: list[str] = []  # the category pages seen (TOWER POWERS, ...)
        self.page_clicks = 0
        self.prev_title: str | None = None
        self.closed: set[str] = set()

    @property
    def timeout_s(self) -> float:
        return 180.0

    def detail(self) -> dict[str, Any]:
        return {"tree": str(self.out), "dumped": list(self.dumps), "want": self.want, "powers_seen": self.powers_seen,
                "equipped": self.equipped, "categories": self.titles}

    def _slot_icons(self, snap: Any, c: Classified) -> list[Any]:
        """The POWERS LOADOUT slots' icons: per ``change_category_slot_<i>`` (a hit-area CColouredButton the tree
        flags invisible) the visible ``powers_*`` CSprite beside it (not the recess), None when the slot shows none."""
        ws = self.nav.scope(snap, c)
        out = []
        for i in range(3):
            slot = next((w for w in ws if getattr(w, "name", "") == f"change_category_slot_{i}"), None)
            if slot is None:
                break
            up = tuple(getattr(slot, "path", ()) or ())[:-1]
            icons = [w for w in ws if tuple(getattr(w, "path", ()) or ())[:-1] == up and clickable(w)
                     and re.match(r"powers_(?!recess)", str((getattr(w, "extra", None) or {}).get("sprite") or ""))]
            out.append(icons[-1] if icons else None)
        return out

    def _title(self, snap: Any, c: Classified) -> str | None:
        """The category page's title (``TOWER POWERS``)."""
        return next((str(w.text) for w in self.nav.scope(snap, c) if getattr(w, "visible", True)
                     and re.fullmatch(r"[A-Z ]+ POWERS", str(getattr(w, "text", "") or ""))), None)

    def _page(self, snap: Any, c: Classified, late: bool) -> Act:
        """The powers page: dumped; the first slot tapped at its icon (one exploratory tap), the result dumped; then
        each category page by ``next_category`` (the page's own arrow), dumped under its title, until a title repeats
        (at most 8 pages)."""
        nav = self.nav
        a = self._dump(snap, c, POWERS_PAGE)
        if a is not None:
            return a
        if not self.slot_clicked:
            icons = self._slot_icons(snap, c)
            self.equipped = [str((getattr(w, "extra", None) or {}).get("sprite")) if w is not None else None
                             for w in icons]
            nav._row("nav_powers_equipped", goal=self.name, equipped=self.equipped)
            if not icons or icons[0] is None:
                return _fail("powers: no loadout slot 0 icon on the page", **self.detail())
            self.slot_clicked = True
            return _click(icons[0], "powers: explore: the first loadout slot (change_category_slot_0) at its icon",
                          content=True)
        a = self._dump(snap, c, "after_slot_0")
        if a is not None:
            return a
        title = self._title(snap, c) or "untitled"
        if title == self.prev_title and not late:
            return _wait("powers: the category page has not turned yet")
        if title in self.titles or self.page_clicks >= 8:
            return _done(f"powers: explored ({len(self.titles)} categories)", **self.detail())
        a = self._dump(snap, c, f"category_{title}")
        if a is not None:
            return a
        self.titles.append(title)
        w = next((x for x in nav.scope(snap, c) if getattr(x, "name", "") == "next_category" and button_like(x)), None)
        if w is None:
            return _done(f"powers: explored ({len(self.titles)} categories; no next_category)", **self.detail())
        self.page_clicks += 1
        self.prev_title = title
        return _click(w, f"powers: the next category page (after {title})", content=True)

    def _dump(self, snap: Any, c: Classified, key: str) -> Act | None:
        """None once ``key`` is dumped; else a wait while the screen settles (up to ``settle_s``)."""
        nav = self.nav
        if key in self.dumps:
            return None
        why = nav.record_unsettled(snap, c)
        if why is not None and nav.since_change() <= nav.cfg.settle_s:
            return _wait(f"powers: {key} settling before its dump ({why})", nav.cfg.poll_s)
        from bloonsim.live.ui_tree import snapshot_dump

        ws = list(getattr(snap, "widgets", ()) or ())
        d = snapshot_dump(snap, nav.to_window)
        for row, w in zip(d["widgets"], ws):
            row["extra"] = {k: v for k, v in (getattr(w, "extra", None) or {}).items() if k != "obj"}
        seen = []
        for w in ws:
            ex = getattr(w, "extra", None) or {}
            p = ex.get("power") or (m.group(0) if (m := _POWER_NAME.search(
                f"{getattr(w, 'name', '') or ''} {getattr(w, 'text', '') or ''}")) else None)
            if p and p not in seen:
                seen.append(str(p))
        if key == POWERS_PAGE:
            self.powers_seen = seen
        self.dumps[key] = {"key": key, "role": c.role, "stack": list(c.stack), "popup": c.popup_cls,
                           "settled": why is None, "why": why, "tick": getattr(snap, "tick", None),
                           "powers_named": seen, "buttons": button_dump(snap), "snapshot": d}
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.out.write_text(json.dumps({"want": self.want, "screens": self.dumps}, indent=1, default=str) + "\n",
                            encoding="utf-8")
        nav._row("nav_powers_dump", goal=self.name, key=key, path=str(self.out), settled=why is None, why=why,
                 powers_named=seen, buttons=self.dumps[key]["buttons"], snapshot=[describe(w) for w in ws])
        nav.echo(f"  powers: dumped {key} ({len(ws)} widgets; powers named {seen})")
        return None

    def _tabs(self, snap: Any, c: Classified) -> list[Any]:
        """The powers menu's own buttons whose name / text tokens say power and whose labels say no spend."""
        out = []
        for w in self.nav.scope(snap, c):
            if not button_like(w) or str(getattr(w, "screen", "") or POWERS_MENU) != POWERS_MENU:
                continue
            texts, sprites = labels_of(snap, w)
            words = " ".join([str(getattr(w, "name", "") or ""), *texts])
            toks = set(tokens(str(getattr(w, "name", "") or ""))) | {x for t in texts for x in norm_text(t).split()}
            if toks & {"power", "powers"} and not POWERS_NEVER.search(words + " " + " ".join(sprites)):
                out.append(w)
        return out

    def _on_route(self, c: Classified) -> bool:
        return POWERS_MENU in c.stack or POWERS_PAGE in c.stack

    def act(self, snap: Any, c: Classified) -> Act:
        nav, cfg = self.nav, self.nav.cfg
        if c.role in TRANSIENT_ROLES:
            return _wait(f"powers: {c.role}")
        late = nav.clock() - max(nav._dwell_t0, nav._last_input or 0.0) > cfg.click_effect_s + cfg.exit_wait_s
        if POWERS_PAGE in c.stack:
            return self._page(snap, c, late)
        if c.cls == POWERS_MENU:
            a = self._dump(snap, c, POWERS_MENU)
            if a is not None:
                return a
            if self.tab_clicks:
                return _wait("powers: the powers click has not moved the screen yet") if not late else \
                    _fail("powers: the powers click did not open the powers page", **self.detail())
            tabs = self._tabs(snap, c)
            if len(tabs) != 1:
                if not late:
                    return _wait(f"powers: {len(tabs)} powers button(s) on {POWERS_MENU}: reading the tree again")
                return _fail(f"powers: {len(tabs)} powers buttons on {POWERS_MENU} "
                             f"({[describe(w)['name'] for w in tabs]}): dumped, backing out", **self.detail())
            self.tab_clicks += 1
            return _click(tabs[0], f"powers: {POWERS_MENU}'s powers button (its tokens say power, no spend word)")
        if c.role == "menu" and c.clean:
            if self.menu_clicks:
                return _wait("powers: the POWERS & TOWERS click has not moved the screen yet") if not late else \
                    _fail("powers: the POWERS & TOWERS click did not open its menu", **self.detail())
            rk = nav.rank_exit(snap, c, POWERS_MENU_EXIT)
            if rk.best is None:
                return nav.no_exit(snap, c, f"main menu: no POWERS & TOWERS button ({rk.why})",
                                   missing=["PowersTowersBloonsMenu"])
            self.menu_clicks += 1
            return _click(rk.best, "main menu -> POWERS & TOWERS (derived CMainMenuScreen.PowersTowersBloonsMenu)", rk)
        return _fail(f"powers: unexpected screen {c.role} {list(c.stack)}", **self.detail())

    def popup(self, snap: Any, c: Classified) -> Act | None:
        if not self._on_route(c):
            return None  # before the route (the news panel at launch): the catalogued dismiss, as every goal
        key = str(c.popup_cls)
        a = self._dump(snap, c, key)
        if a is not None:
            return a
        if self.slot_clicked and key not in self.closed:
            # the slot tap's popup: closed only by a close / back / no / cancel / later word, never ok / continue
            rk = self.nav.rank_exit(snap, c, Exit(to="dismiss", meaning="close_offer"))
            if rk.best is not None:
                self.closed.add(key)
                return _click(rk.best, f"powers: close {key} (close / back / no / cancel / later)", rk)
        return self._hands_off(f"powers: popup {key} over the route: dumped")

    def unknown(self, snap: Any, c: Classified) -> Act | None:
        if not self._on_route(c):
            return None
        key = str(c.top or "unknown")
        return self._dump(snap, c, key) or self._hands_off(f"powers: unknown screen {list(c.unknown)} over the "
                                                           f"route: dumped")

    def _hands_off(self, why: str) -> Act:
        """Stop with nothing more tapped: the caller quits the game without walking back (no popup's ok / continue
        is ever pressed by a generic close)."""
        self.nav.hands_off_quit = True
        return _fail(why + "; quitting without another tap", **self.detail())


#: the owner's powers on the POWERS & TOWERS page: power type -> (its icon sprite, its category page's title)
#: (powers_20261126b: TRACK POWERS power_10, BLOON POWERS power_24, TOWER POWERS power_38, each on round_button)
POWER_ICONS: dict[str, tuple[str, str]] = {"TrackPower_RedHotSpikes": ("powers_red_hot_spikes", "TRACK POWERS"),
                                           "BloonPower_Boost": ("powers_bloon_boost", "BLOON POWERS"),
                                           "TowerPower_Boost": ("powers_tower_boost", "TOWER POWERS")}
#: the category of each icon the loadout slots have shown (the page that holds its node)
ICON_CATEGORY: dict[str, str] = {"powers_monkey_glue": "TRACK POWERS", "powers_eco_boost": "ECO POWERS",
                                 "powers_improved_bloon_boost": "BLOON POWERS", **dict(POWER_ICONS.values())}
#: a popup carrying one of these (visible text, name or sprite) may spend: closed, the walk stops
POWERS_SPEND = re.compile(r"(?i)\bxp\b|xp_|unlock|cost|buy|purchase|price|medal|coin|\$")


class PowersEquip(PowersExplore):
    """``powers --equip``: the route of :class:`PowersExplore`, then for each wanted power not equipped (in
    :data:`POWER_ICONS` order): tap the loadout slot it replaces (a slot of the same category, else the first slot
    holding no wanted power) at its icon; page by ``next_category`` to the power's category; tap its node (a
    ``LobbyPowerTree_power_<n>`` on ``round_button`` showing the power's icon: unlocked; never a green / greyed node);
    in the popup that opens tap the ``EquipPower_<n>`` showing that slot's icon, only when nothing shown in it says XP /
    unlock / cost / buy / price / medallions / coins (else it is closed by its Close and the walk stops: :meth:`popup`);
    read the slots back (the slot must show the power). Done when the slots show exactly the wanted icons."""

    name = "powers_equip"

    def __init__(self, nav: "Navigator2", out: str | Path, want: Sequence[str]) -> None:
        bad = [p for p in want if p not in POWER_ICONS]
        if bad:
            raise ValueError(f"powers --equip: {bad} not in {list(POWER_ICONS)}")
        super().__init__(nav, out, want)
        self.todo = [p for p in POWER_ICONS if p in self.want]
        self.step = "slot"
        self.slot: int | None = None
        self.stop_after: str | None = None
        self.close_t: float | None = None  # a popup's Close tapped at (None: no popup closing)

    def _node(self, snap: Any, c: Classified, icon: str) -> Any:
        """The unlocked tree node showing ``icon`` (its own sprite round_button, not greyed), None when not one."""
        ns = [w for w in self.nav.scope(snap, c) if re.fullmatch(r"LobbyPowerTree_power_\d+", str(w.name or ""))
              and button_like(w) and (w.extra or {}).get("sprite") == "round_button"
              and icon in labels_of(snap, w)[1]]
        return ns[0] if len(ns) == 1 else None

    def _page(self, snap: Any, c: Classified, late: bool) -> Act:
        nav = self.nav
        a = self._dump(snap, c, POWERS_PAGE)
        if a is not None:
            return a
        self.close_t = None  # no popup up
        if self.stop_after:
            return _fail(self.stop_after, **self.detail())
        if nav.record_unsettled(snap, c) is not None and not late:
            return _wait("powers: the page settling")
        icons = self._slot_icons(snap, c)
        self.equipped = [str((w.extra or {}).get("sprite")) if w is not None else None for w in icons]
        wanted = [POWER_ICONS[p][0] for p in self.want]
        if self.step == "verify":
            p = self.todo[0]
            if self.slot is None or self.slot >= len(self.equipped) or self.equipped[self.slot] != POWER_ICONS[p][0]:
                if not late:
                    return _wait(f"powers: slot {self.slot} has not shown {p} yet")
                return _fail(f"powers: {p} not in slot {self.slot} after the equip: {self.equipped}", **self.detail())
            a = self._dump(snap, c, f"after_{p}")
            if a is not None:
                return a
            nav._row("nav_powers_equipped", goal=self.name, after=p, equipped=self.equipped)
            self.todo.pop(0)
            self.step, self.slot = "slot", None
        while self.todo and POWER_ICONS[self.todo[0]][0] in self.equipped:
            self.todo.pop(0)  # equipped already
        if not self.todo:
            ok = sorted(e for e in self.equipped if e) == sorted(wanted)
            return (_done if ok else _fail)(f"powers: the slots show {self.equipped}", **self.detail())
        p = self.todo[0]
        icon, cat = POWER_ICONS[p]
        title = self._title(snap, c)
        if self.step == "slot":
            free = [i for i, s in enumerate(self.equipped) if s not in wanted]
            if not free or icons[free[0]] is None:
                return _fail(f"powers: no slot to replace for {p}: {self.equipped}", **self.detail())
            same = [i for i in free if ICON_CATEGORY.get(self.equipped[i] or "") == cat]
            self.slot = (same or free)[0]
            self.step, self.prev_title, self.page_clicks = "page", title, 0
            return _click(icons[self.slot], f"powers: loadout slot {self.slot} ({self.equipped[self.slot]}) for {p}",
                          content=True)
        if self.step == "page":
            if title != cat:
                if title == self.prev_title and not late:
                    return _wait("powers: the category page has not turned yet")
                w = next((x for x in nav.scope(snap, c) if x.name == "next_category" and button_like(x)), None)
                if w is None or self.page_clicks >= 6:
                    return _fail(f"powers: {cat} not reached (on {title})", **self.detail())
                self.page_clicks += 1
                self.prev_title = title
                return _click(w, f"powers: next category toward {cat} (on {title})", content=True)
            node = self._node(snap, c, icon)
            if node is None:
                return _fail(f"powers: no single unlocked {icon} node on {cat}", **self.detail())
            self.step = "node"
            return _click(node, f"powers: the unlocked {p} node {node.name!r}", content=True)
        if self.step == "node" and not late:
            return _wait(f"powers: waiting for the {p} node's popup")
        return _fail(f"powers: {self.step} for {p}: nothing opened", **self.detail())

    def popup(self, snap: Any, c: Classified) -> Act | None:
        """The node's PowerUnlockPopupScreen (powers_20261126c, an unlocked power): Close, the power's name and
        description, and three CPoppingObject groups of which only the live one has an area: UNLOCK + UnlockPower
        '0 XP' (collapsed for an unlocked power), 'Replace' + EquipPower_<n> showing the icon of the slot it replaces,
        '<power> is currently equipped' (collapsed). Spend words are tested on the popup's shown widgets only (visible,
        with an area; no screen widget); the EquipPower button showing the chosen slot's icon is tapped. After the
        equip a popup still up is closed by its Close; any other case: Close, then stop."""
        nav = self.nav
        if not self._on_route(c):
            return None
        p = self.todo[0] if self.todo else ""
        a = self._dump(snap, c, f"{c.popup_cls}_{p}_{self.step}")
        if a is not None:
            return a
        if self.close_t is not None:  # a Close was tapped: the popup animates out
            if nav.clock() - self.close_t <= nav.cfg.settle_s:
                return _wait(f"powers: {c.popup_cls} closing")
            return self._hands_off(f"powers: {c.popup_cls} still up {nav.cfg.settle_s:g} s after its close")
        if nav.record_unsettled(snap, c) is not None and nav.since_change() <= nav.cfg.settle_s:
            return _wait(f"powers: {c.popup_cls} settling")
        ws = [w for w in nav._popup_scope(snap, c) if getattr(w, "kind", "widget") != "screen" and clickable(w)]
        spend = POWERS_SPEND.search(" ".join(f"{w.name or ''} {w.text or ''} {(w.extra or {}).get('sprite') or ''}"
                                             for w in ws))
        why = f"powers: {c.popup_cls} at step {self.step} for {p}: "
        if spend is not None:
            why += f"spend word {spend.group(0)!r} shown"
        elif self.step == "verify":
            return self._close(snap, c, why + "the equip tapped, the popup still up: Close")
        elif self.step == "node" and self.stop_after is None:
            target = self.equipped[self.slot] if self.slot is not None else None
            eq = [w for w in ws if re.fullmatch(r"EquipPower_\d+", str(w.name or "")) and button_like(w)
                  and target in labels_of(snap, w)[1]]
            if len(eq) == 1:
                self.step = "verify"
                return _click(eq[0], f"powers: equip {p}: {eq[0].name!r} replacing slot {self.slot} ({target})")
            why += f"{len(eq)} EquipPower buttons show {target}"
        else:
            why += "not expected"
        self.stop_after = why + ": closed, stopped"
        return self._close(snap, c, why)

    def _close(self, snap: Any, c: Classified, why: str) -> Act:
        """The popup's Close (close / back / no / cancel / later, never ok / continue); then wait for it to leave."""
        rk = self.nav.rank_exit(snap, c, Exit(to="dismiss", meaning="close_offer"))
        if rk.best is None:
            return self._hands_off(why + ": no close / back / no / cancel / later button")
        self.close_t = self.nav.clock()
        return _click(rk.best, f"{why} ({rk.meaning} {rk.best.name!r})", rk)


class Slot:
    __slots__ = ("widget", "tower")

    def __init__(self, widget: Any, tower: str | None) -> None:
        self.widget = widget
        self.tower = tower


#: a power type name inside a widget's name / text (``TowerPower_Boost``)
_POWER_NAME = re.compile(r"\b[A-Z][A-Za-z]*Power_[A-Za-z0-9]+\b")


class PickLoadout(Goal):
    name = "pick_loadout"
    ends_on_disconnect = True

    def __init__(self, nav: "Navigator2", towers: Sequence[str], powers: Sequence[str] = ()) -> None:
        from bloonsim.loadout.loadouts import check_powers

        #: [t9-powers-loadout] the powers wanted (read back only: the arena lobby builds no power picker, the
        #: powers loadout is the profile's, set in POWERS & TOWERS; :meth:`_read_powers`)
        self.powers_wanted = check_powers(powers)
        self.powers_seen: list[str] | None = None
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
                "unpicks": self.unpicks, "forced": self.forced, "history": list(self.history),
                **self.powers_detail()}

    def powers_detail(self) -> dict[str, Any]:
        """The power read-back: wanted, what the lobby's power slots show (None: no power slot widget read), the
        wanted ones they lack, and the note for the owner (a mismatch never blocks READY: the lobby cannot change
        powers, the profile's powers loadout can)."""
        seen = self.powers_seen
        missing = [p for p in self.powers_wanted if seen is None or p not in seen]
        if not self.powers_wanted:
            note = ""
        elif seen is None:
            note = "no power slot read in the lobby: the powers are the profile's loadout (POWERS & TOWERS)"
        elif missing:
            note = (f"the profile's powers {seen} lack {missing}: set them in POWERS & TOWERS (the lobby has no "
                    f"power picker)")
        else:
            note = "the lobby's power slots show every wanted power"
        return {"powers_wanted": list(self.powers_wanted), "powers_seen": None if seen is None else list(seen),
                "powers_missing": missing, "powers_note": note}

    def _read_powers(self, ws: Sequence[Any]) -> list[str] | None:
        """The powers the lobby's power slots show (``power_slot`` widgets left to right: the power type name in
        ``extra.power`` or as a ``<Category>Power_<Name>`` word of the name / text); None: no slot shows one."""
        locs = self.nav.cat.locs("power_slot")
        out: list[tuple[float, str]] = []
        for w in ws:
            if not getattr(w, "visible", True) or not any(l.matches(w) for l in locs):
                continue
            ex = getattr(w, "extra", None) or {}
            p = ex.get("power") if isinstance(ex, dict) else None
            if not p:
                m = _POWER_NAME.search(f"{getattr(w, 'name', '') or ''} {getattr(w, 'text', '') or ''}")
                p = m.group(0) if m else None
            if p and all(p != q for _x, q in out):
                out.append((rect_xywh(w.rect)[0], str(p)))
        if not out:
            return None
        return [p for _x, p in sorted(out)]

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
        if why.startswith("the match is starting"):
            # [e10_match10] the match is on whatever was picked (the lobby clock ran out before READY was found):
            # the goal is done, the picks / READY state go in the detail; the game is never left for it
            return _done(why + ("" if ok else f" (picked {d.get('picked')}, readied {self.readied})"), **d)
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
        dead = nav.lobby_dead(snap, c)
        if dead is not None:
            return dead
        stage_fn = getattr(snap, "lobby_stage", None)
        stage = stage_fn() if callable(stage_fn) else None
        if stage is not None and stage != "CLobbyModule_TowerSelect" and self.picker_t0 is not None \
                and not self.readied:
            # [arena_20261126a] the lobby left the tower select after the picker showed (MapRandomise phase 2): the
            # slots are cleared; the search starts over when the picker is back (direction, pages, give-ups, clock)
            self.picker_t0, self.pending = None, None
            self.dir, self.dir_pages, self.view_before_page = "right", 0, None
            self.gave_up, self.attempts = [], {t: 0 for t in self.wanted}
            self.history.append({"restart": stage})
        ws = nav.scope(snap, c)
        slots = nav._slots(ws)
        self.picked = [s.tower for s in slots]
        seen = self._read_powers(ws)
        if seen is not None:
            self.powers_seen = seen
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
                return _click(w, "the practice lobby's map stage: CONFIRM", content=True)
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
        # the next wanted tower from the slots read now, never a monotonic index: a lobby restart (MapRandomise phase 2
        # mid-pick, e10_match10) clears the slots, and a tower picked before it must be picked again (READY is built
        # only once every slot is filled)
        self.i = next((k for k, tw in enumerate(self.wanted) if tw not in picked and tw not in self.gave_up),
                      len(self.wanted))
        if self.i >= len(self.wanted):
            return self._ready(ws, "every tower picked" if not self.gave_up else f"gave up on {self.gave_up}")
        free = [s for s in slots if s.tower is None]
        if not free and slots:
            wrong = [s for s in slots if s.tower not in self.wanted]
            if wrong and self.unpicks < cfg.max_unpicks:
                self.unpicks += 1
                self.history.append({"unpick": wrong[-1].tower, "why": "slots full"})
                return _click(wrong[-1].widget, f"unpick {wrong[-1].tower}: the slots are full and "
                                                f"{self.wanted[self.i]} is still missing", content=True)
        t = self.wanted[self.i]
        card = next((w for w, tw in cards if tw == t), None)
        if card is not None:
            self.pending = (t, picked, now)
            self.dir, self.dir_pages, self.view_before_page = "right", 0, None  # the next search: both ways again
            self.history.append({"pick": t, "card": getattr(card, "name", "")})
            return _click(card, f"pick {t} (attempt {self.attempts[t] + 1} of {cfg.pick_attempts})", content=True)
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
            return _click(bad[0].widget, f"unpick {bad[0].tower}: the card for {t} picked it", content=True)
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
            if self.nav.clock() - (self.picker_t0 or 0.0) < cfg.pick_verify_s:
                # [arena_20261126a] the picker was up 0.3 s: its chevrons not built yet
                self.dir = "right"
                return _wait(f"no chevrons yet for {t}: the picker is settling")
            self.gave_up.append(t)
            self.history.append({"not_found": t, "why": "no chevrons"})
            return _wait(f"no {t} card and no chevrons: skipped")
        self.view_before_page = view
        self.dir_pages += 1
        return _click(w, f"page the picker {self.dir} looking for {t}", content=True)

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
        return _click(w, f"READY: {why}", content=True)


class _GoalCopy:
    """A nested goal's saved state (:meth:`Navigator2._goal_state`): the goal itself plus a copy of its fields."""

    __slots__ = ("goal", "state")

    def __init__(self, goal: "Goal", state: dict[str, Any]) -> None:
        self.goal, self.state = goal, state


def _stable_hash(x: Any) -> int:
    """FNV-1a of ``repr(x)`` (equal in every process, unlike the salted builtin ``hash``)."""
    from bloonsim.rng import fnv1a64

    return fnv1a64(repr(x))


def _same_place(a: tuple, b: tuple) -> bool:
    """Two xywh rects of one widget read twice are the same place when the centres are within 3 units and the sizes
    within 25 % (a pulsing button is not moving)."""
    if a == b:
        return True
    if len(a) < 4 or len(b) < 4:
        return False
    ax, ay, aw, ah = (float(v) for v in a[:4])
    bx, by, bw, bh = (float(v) for v in b[:4])
    if abs((ax + aw / 2) - (bx + bw / 2)) > 3.0 or abs((ay + ah / 2) - (by + bh / 2)) > 3.0:
        return False
    return abs(aw - bw) <= 0.25 * max(aw, bw, 1.0) and abs(ah - bh) <= 0.25 * max(ah, bh, 1.0)


class WaitMatchStart(Goal):
    """Wait for the match after READY. [e10_match7] A map skip sends the lobby back to CLobbyModule_TowerSelect with
    the picks reset: then the loadout is picked again (a fresh :class:`PickLoadout` over the towers of the last
    ``pick_loadout``) and READY pressed again. A lobby with no module change and no input for ``lobby_dead_s`` is
    left by its quit exit (:meth:`Navigator2.lobby_dead`); once it is gone the goal fails with 'the lobby closed'."""

    name = "wait_match_start"
    ends_on_disconnect = True

    def __init__(self, nav: "Navigator2") -> None:
        super().__init__(nav)
        self.ready_clicks = 0
        self.picker: PickLoadout | None = None
        self.repicks = 0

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
            stage_fn = getattr(snap, "lobby_stage", None)
            stage = stage_fn() if callable(stage_fn) else None
            wanted = getattr(nav, "last_loadout", None)
            dead = nav.lobby_dead(snap, c)
            if dead is not None:
                return dead
            if stage is not None and stage != "CLobbyModule_TowerSelect":
                self.picker = None  # the lobby left the tower select: nothing to pick there
            if self.picker is None and wanted and stage == "CLobbyModule_TowerSelect" \
                    and set(wanted) - {s.tower for s in nav._slots(ws) if s.tower}:
                # the picks are gone (a map skip): pick the loadout again
                self.repicks += 1
                self.picker = PickLoadout(nav, wanted, getattr(nav, "last_powers", ()) or ())
                nav._row("nav_lobby_repick", goal=self.name, stage=stage, wanted=list(wanted), n=self.repicks)
                nav.echo(f"  lobby back at tower select (map skip): picking {list(wanted)} again")
            if self.picker is not None:
                d = self.picker.done(snap, c)
                if d is None:
                    return self.picker.act(snap, c)
                self.picker = None
                return _wait(f"loadout picked again: {d.why}")
            w, _ = Catalogue.find(ws, nav.cat.locs("ready"))
            if w is not None and nav.dwell() > nav.cfg.lobby_reready_s and self.ready_clicks < 2:
                self.ready_clicks += 1
                return _click(w, "still in the lobby with READY enabled", content=True)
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
    """Goals over the live UI tree (module docstring). ``tree``: ``snapshot()``; ``input``: ``click / move`` in
    window points; ``to_window(x, y)``: tree units -> window points (default: the tree's own ``to_window`` when it
    has one, else unchanged); ``log``: a ``SessionLog`` (``row(kind, **fields)``) or None (rows kept in
    :attr:`rows`); ``quit_game()``: ends the process (:meth:`quit`). ``require_observed`` / ``observed``: accepted
    for the callers and ignored (no record is a precondition for a click: the derived table is the authority);
    ``record_dir``: where :meth:`observe` writes the real ui tree records (:attr:`observed`: class -> the record
    written)."""

    def __init__(self, tree: UITreeLike, input: InputLike, *, catalogue: Catalogue | None = None, log: Any = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 config: NavConfig | None = None, to_window: Callable[[float, float], tuple[float, float]] | None = None,
                 quit_game: Callable[[], Any] | None = None, echo: Callable[[str], None] | None = None,
                 require_observed: bool = False, observed: dict[str, str] | None = None,
                 record_dir: str | Path | None = None) -> None:
        self.tree = tree
        self.input = input
        self.cat = catalogue or default_catalogue()
        self.log = log
        self.clock = clock
        self._sleep = sleep
        self.cfg = config or NavConfig()
        tw = to_window or getattr(tree, "to_window", None)
        self.to_window: Callable[[float, float], tuple[float, float]] = tw if callable(tw) else (lambda x, y: (x, y))
        self.quit_game = quit_game
        self.echo = echo or (lambda s: None)
        del require_observed  # ignored (class docstring)
        self.observed: dict[str, str] = dict(observed or {})
        self.record_dir = Path(record_dir) if record_dir is not None else None
        self.records: dict[str, str] = {}
        self.rows: list[dict[str, Any]] = []
        self.match_seen = False
        self.tree_seen = False
        self.disconnects = 0
        self._disconnect_sig: tuple | None = None
        self._last_input: float | None = None
        self._actions: deque = deque(maxlen=self.cfg.stuck_window)
        self._dwell_sig: tuple | None = None
        self._dwell_t0 = 0.0
        self._state_sig: tuple | None = None
        self._wait_note: tuple | None = None
        self._rank_note: tuple | None = None
        self._unknown_logged: set[str] = set()
        self.last: Classified | None = None
        self.last_snapshot: Any = None
        self.last_card_texts: list[str] = []
        self._lobby_stage: str | None = None
        self._lobby_stage_t = 0.0
        self._truncated_logged = False
        self._trunc_note: tuple | None = None
        #: the informational window flags last logged (``Geometry.window_notes``; never a hold)
        self._window_notes: tuple | None = None
        self._goal_now: Goal = Goal(self)
        #: widget key -> (its rect, consecutive reads it has kept it) over the loop's reads (the settle rule)
        self._rects: dict[tuple, tuple[tuple, int]] = {}
        self._settle_key: tuple | None = None
        self._settle_t0 = 0.0
        #: this loop iteration's rankings had a candidate that exists but is not clickable yet
        self._pending_now: list[str] = []
        #: the click-effect rule: this screen visit's navigation clicks, widget key -> {n, t, effect}; a visit is one
        #: classified screen (role, class, popup, stack), so the record starts afresh when the screen changes
        self._clicks: dict[tuple, dict[str, Any]] = {}
        self._visit_sig: tuple | None = None
        #: the record-settle rule (:meth:`record_unsettled`): when the classified screen (stack, popup) last changed;
        #: the record screen's button rects, since when they hold, over how many reads, which moved last
        self._stack_sig: tuple | None = None
        self._stack_t = 0.0
        self._rec_sig: tuple | None = None
        self._rec_rects: dict[tuple, tuple] = {}
        self._rec_t = 0.0
        self._rec_reads = 0
        self._rec_moved: list[str] = []
        #: the last click's effect (:meth:`_await_effect`; None: nothing seen)
        self.last_effect: str | None = None
        #: the route :meth:`observe` walks when none is given (``OBSERVE_ROUTES``; the bench's ``--observe-route``)
        self.observe_route = "training"

    # ---- goals ----
    def reach(self, role: str) -> GoalResult:
        return self._goal(Reach(self, role))

    def enter_arena(self, room_name: str) -> GoalResult:
        return self._goal(EnterArena(self, room_name))

    def pick_loadout(self, towers: Sequence[str], powers: Sequence[str] | None = None) -> GoalResult:
        """Pick ``towers`` by name with read-back, then READY; ``powers`` (default ``league.game.BOT_POWERS``) are
        read back from the lobby's power slots into the result's detail (``powers_*``), never clicked."""
        if powers is None:
            from bloonsim.league.game import BOT_POWERS

            powers = BOT_POWERS
        self.last_loadout, self.last_powers = tuple(towers), tuple(powers)  # wait_match_start re-picks after a map skip
        return self._goal(PickLoadout(self, towers, powers))

    def enter_practice(self) -> GoalResult:
        return self._goal(EnterPractice(self))

    def wait_match_start(self) -> GoalResult:
        return self._goal(WaitMatchStart(self))

    def leave_match(self, wait_end_s: float = 0.0, over: str | None = None) -> GoalResult:
        return self._goal(LeaveMatch(self, wait_end_s, over))

    def to_main_menu(self) -> GoalResult:
        return self._goal(ToMainMenu(self))

    def observe(self, route: str | None = None) -> GoalResult:
        """The read-only walk (:class:`Observe`) over ``route`` (default :attr:`observe_route`): writes the real ui
        tree records to ``record_dir``."""
        if self.record_dir is None:
            raise ValueError("observe needs a record_dir")
        return self._goal(Observe(self, route or self.observe_route))

    def powers(self, out: str | Path, want: Sequence[str] = (), *, equip: bool = False) -> GoalResult:
        """The POWERS & TOWERS walk: read-only (:class:`PowersExplore`) or ``equip`` the wanted powers
        (:class:`PowersEquip`); the route's trees dumped to ``out``."""
        return self._goal((PowersEquip if equip else PowersExplore)(self, out, want))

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
        r = self.run(g)
        if not r.ok and r.why == "disconnected":
            self._row("nav_disconnect_menu", goal=g.name)
            self._goal(ToMainMenu(self))
        return r

    # ---- the loop ----
    def run(self, g: Goal) -> GoalResult:
        steps = 0
        self._actions = deque(maxlen=self.cfg.stuck_window)
        self._goal_now = g
        self._row("nav_goal", goal=g.name, args=[str(a) for a in g.args])
        while True:
            snap = self._snapshot(g)
            c = self.cat.classify(snap)
            self._observe(g, snap, c)
            self._pending_now = []
            for s in (c.spec, c.popup_spec):
                if s is not None and s.stop:
                    self._stuck(g, snap, c, f"stop screen {s.id} ({s.notes})")
            saved: dict[str, Any] | None = None
            a = g.done(snap, c)
            if a is None:
                if self.clock() - g.t0 > g.timeout_s:
                    self._stuck(g, snap, c, f"goal timeout {g.timeout_s:g} s")
                saved = self._goal_state(g)
                if g.expects_menus and (c.screen_role in MATCH_ROLES or c.screen_role == "rematch_lobby"):
                    a = self._leave_unexpected_match(g, snap, c)
                elif c.popup_cls is not None:
                    a = g.popup(snap, c) or self._popup_step(g, snap, c)
                elif c.role == "unknown":
                    a = g.unknown(snap, c) or self._close(g, snap, c, f"unknown screen {list(c.unknown) or [c.top]}")
                else:
                    a = g.act(snap, c)
                    to = c.spec.timeout_s if c.spec is not None else 0.0
                    if a.kind == "wait" and to and self.dwell() > to:
                        self._stuck(g, snap, c, f"{c.role} for over {to:g} s")
                if a.kind == "click" and TRANSITION_CLASS in c.stack:
                    # never into the wipe between screens (bench_ui_2 tick 1368: the menu under a CTransitionScreen)
                    self._restore(g, saved)
                    a = self._transition_wait(g, c, a)
                if a.kind == "click":
                    hold = self._unsettled(snap, a.widget)
                    if hold is not None:  # not sent: the goal's bookkeeping of it is undone
                        self._restore(g, saved)
                        a = self._settle_wait(g, snap, c, a, hold)
                    else:
                        self._settle_key = None
                        held = self._click_held(snap, a.widget)
                        if held is not None:  # not sent either: undone, a wait (the repeat rule never counts it)
                            self._restore(g, saved)
                            a = self._held_wait(g, snap, c, a, held)
                if a.kind == "click" and not a.content:
                    gate = self._click_gate(g, snap, c, a)
                    if gate is not None:  # the last click's effect is still due: undone, a wait
                        self._restore(g, saved)
                        a = gate
            if a.kind in ("done", "fail"):
                r = GoalResult(g.name, a.kind == "done", c.role, a.why, steps, detail=a.detail)
                self._row("nav_goal_end", goal=g.name, ok=r.ok, why=r.why, role=c.role, steps=steps,
                          detail=a.detail)
                return r
            if a.kind == "key":  # no goal makes one; refused all the same (no blind input)
                self._stuck(g, snap, c, f"a key press ({a.key}) is blind input: refused ({a.why})")
            if a.kind == "click" and (c.cls == ROOM_SCREEN or c.screen_role == "room_select"):
                # every goal: no click into a room card / on a fee, but the one enter_arena allows (its room's)
                refused = self.room_click_refused(snap, c, a.widget, allow=getattr(g, "allow", ()))
                if refused is not None:
                    self._stuck(g, snap, c, f"refused to click {describe(a.widget)['name']!r} on the room screen: "
                                            f"{refused} ({a.why})")
            if a.kind == "click":
                self._check_click(g, snap, c, a)
                steps += 1
                if steps > g.max_steps:
                    self._stuck(g, snap, c, f"step budget {g.max_steps} spent")
            if not self._do(g, snap, c, a) and a.kind == "click":
                # the click was not sent (no window point): not an action for the repeat rule or the step budget
                if self._actions:
                    self._actions.pop()
                steps -= 1
                if saved is not None:
                    self._restore(g, saved)

    def state_key(self, snap: Any, c: Classified) -> tuple:
        """The screen state for the repeat rule: the stack, the popup, the lobby stage and what the visible buttons
        and texts say (a picker page turn changes it; an A-B oscillation does not)."""
        ws = getattr(snap, "widgets", ()) or ()
        seen = tuple(sorted({(str(getattr(w, "name", "") or ""), str(getattr(w, "text", "") or ""))
                             for w in ws if getattr(w, "visible", True)
                             and (button_like(w) or str(getattr(w, "text", "") or ""))}))
        stage_fn = getattr(snap, "lobby_stage", None)
        stage = stage_fn() if callable(stage_fn) else None
        return (c.stack, c.popup_cls, stage, _stable_hash(seen))

    @staticmethod
    def _goal_state(g: Goal) -> dict[str, Any]:
        """The goal's own fields (not the navigator), copied: restored when its click is held for the settle rule,
        so a click that was not sent is not counted by the goal (attempts, READY pressed, the walk's step)."""
        out: dict[str, Any] = {}
        for k, v in g.__dict__.items():
            if k == "nav":
                continue
            # a nested goal (wait_match_start's re-pick PickLoadout) holds the navigator and its mmap tree: never
            # deep-copied (e10_match7b: "cannot pickle 'mmap.mmap' object" ended the run); its own fields are saved
            out[k] = _GoalCopy(v, Navigator2._goal_state(v)) if isinstance(v, Goal) else copy.deepcopy(v)
        return out

    @staticmethod
    def _restore(g: Goal, saved: dict[str, Any]) -> None:
        """Undo the goal's bookkeeping of a click that was not sent (:meth:`_goal_state`)."""
        for k, v in saved.items():
            if isinstance(v, _GoalCopy):
                Navigator2._restore(v.goal, v.state)
                g.__dict__[k] = v.goal
            else:
                g.__dict__[k] = v

    def _unsettled(self, snap: Any, w: Any) -> str | None:
        """Why ``w`` must not be clicked yet (None: click it): not visible / no area, outside the game view, or its
        rect not yet the same over ``settle_reads`` consecutive reads (it is moving: a screen animating in)."""
        if not clickable(w):
            return "not visible yet"
        if not in_view(w, view_bounds(snap)):
            return "outside the view"
        r = self._rects.get(wkey(w))
        n = r[1] if r is not None and _same_place(r[0], tuple(rect_xywh(getattr(w, "rect", None)))) else 0
        if n < self.cfg.settle_reads:
            return f"moving (its rect held {n} of {self.cfg.settle_reads} reads)"
        return None

    def _settle_wait(self, g: Goal, snap: Any, c: Classified, a: Act, hold: str) -> Act:
        """The click's widget is not settled: wait (``poll_s``) for up to ``settle_s``, then stuck with the dump."""
        k = wkey(a.widget)
        if self._settle_key != k:
            self._settle_key, self._settle_t0 = k, self.clock()
        name = describe(a.widget)["name"]
        if self.clock() - self._settle_t0 > self.cfg.settle_s:
            if c.role == "lobby" and in_view(a.widget, view_bounds(snap)) and clickable(a.widget):
                # a live lobby is never left for a widget that keeps pulsing: clicked where it is now
                self._row("nav_settle_forced", goal=g.name, widget=name, hold=hold, why=a.why)
                self._settle_key = None
                return a
            self._stuck(g, snap, c, f"{name!r} never settled within {self.cfg.settle_s:g} s ({hold}): {a.why}")
        return _wait(f"settling: {name!r} {hold} ({a.why})", self.cfg.poll_s)

    def _check_click(self, g: Goal, snap: Any, c: Classified, a: Act) -> None:
        """Before a click: the repeat rule (module docstring). A goal's ``progress`` detail (the carousel's target
        position: a truncated tree shows the same visible texts on every page) is part of the state."""
        prog = a.detail.get("progress")
        pair = (self.state_key(snap, c), "click", wkey(a.widget), repr(prog) if prog is not None else None)
        n = sum(1 for p in self._actions if p == pair) + 1
        self._actions.append(pair)
        if n >= self.cfg.stuck_repeats:
            self._stuck(g, snap, c, f"the same action on the same screen state {n} times within the last "
                                    f"{self.cfg.stuck_window} actions: {describe(a.widget)['name']!r} ({a.why})")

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
                why = f"no UI tree published within {self.cfg.tree_wait_s:g} s" + (f" ({err})" if err else "")
                self._row("nav_tree_unavailable", goal=g.name if g else "", why=why, tree_seen=self.tree_seen)
                raise TreeUnavailable("unknown", s, why, g.name if g else "")
            self._sleep(self.cfg.poll_s)

    def _observe(self, g: Goal, snap: Any, c: Classified) -> None:
        self.last = c
        rects: dict[tuple, tuple[tuple, int]] = {}  # the settle rule: reads in view with the same rect
        bounds = view_bounds(snap)
        for w in getattr(snap, "widgets", ()) or ():
            k, r = wkey(w), tuple(rect_xywh(getattr(w, "rect", None)))
            if not (clickable(w) and in_view(w, bounds)):
                rects[k] = (r, 0)
                continue
            old = self._rects.get(k)
            # the same place: centre within 3 units and size within 25 % (a CFlashingButton such as the lobby's
            # READY pulses its scale every frame: e10_match7 held it "moving" for 15 s and the run quit)
            rects[k] = (r, old[1] + 1 if old is not None and _same_place(old[0], r) else 1)
        self._rects = rects
        sig = c.signature()
        if sig != self._visit_sig:  # a new screen visit: the click-effect rule's per-widget counts start afresh
            self._visit_sig = sig
            self._clicks = {}
        if sig != self._state_sig:
            self._state_sig = sig
            self._row("nav_state", goal=g.name, tick=getattr(snap, "tick", None), **c.record())
            self.echo(f"  screen: {c.role} {list(c.stack)}" + (f" popup {c.popup_cls}" if c.popup_cls else ""))
        if sig != self._dwell_sig:
            self._dwell_sig, self._dwell_t0 = sig, self.clock()
        self._track_record_settle(snap, c, sig)
        stage_fn = getattr(snap, "lobby_stage", None)
        stage = stage_fn() if callable(stage_fn) else None
        if stage != self._lobby_stage:  # ui-tree-2: the lobby's module (TowerSelect, WaitForOpponent, ...)
            self._lobby_stage, self._lobby_stage_t = stage, self.clock()
            if stage is not None:
                lb = snap.screen_widget("CLobbyScreen") if callable(getattr(snap, "screen_widget", None)) else None
                ex = getattr(lb, "extra", None) or {}
                self._row("nav_lobby_stage", goal=g.name, stage=stage, state=ex.get("lobby_state"),
                          phase=ex.get("lobby_phase"), next=ex.get("lobby_next"))
        geo = getattr(snap, "geometry", None)
        notes_fn = getattr(geo, "window_notes", None)
        if callable(notes_fn):  # ui-no-focus-hold: informational only, logged once per change, never a hold
            try:
                notes = tuple(notes_fn())
            except Exception:  # noqa: BLE001
                notes = ()
            if notes != self._window_notes:
                first = self._window_notes is None
                self._window_notes = notes
                if notes or not first:
                    self._row("nav_window_state", goal=g.name, notes=list(notes), window_state=_window_state(snap),
                              note="informational: the in-process input ring needs no focus, input is not held")
                if "minimised" in notes:
                    self.echo("  warning: the game window is minimised (input is not held; a stalled frame ring "
                              "is the no-frame rule's case)")
        if getattr(snap, "truncated", False) and not self._truncated_logged:
            self._truncated_logged = True
            self._row("nav_tree_truncated", goal=g.name, screens=list(getattr(snap, "truncated_screens", ()) or ()),
                      note="the record cap cut widgets: a missing widget may be cut, not absent")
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

        def ex(w: Any) -> tuple:
            e = getattr(w, "extra", None) or {}
            return tuple(str(e.get(x, "")) for x in ("tower", "icon", "empty", "sprite"))  # a slot / card's tower

        return _stable_hash((top, tuple((wkey(w), str(getattr(w, "text", "")), bool(getattr(w, "visible", True)),
                                         bool(getattr(w, "enabled", True)), ex(w)) for w in ws)))

    # ---- real ui tree records ----
    @staticmethod
    def record_screen(c: Classified) -> str:
        """The class a record of this screen is of: the popup's when one is up, else the screen's (the top's)."""
        return str(c.popup_cls or c.cls or c.top or "")

    def record_key(self, c: Classified, suffix: str = "") -> str:
        """The record's name: its class (:meth:`record_screen`), ``_<suffix>`` for a second record of it."""
        cls = self.record_screen(c)
        return f"{cls}_{suffix}" if suffix and cls else cls

    def _record_buttons(self, snap: Any, c: Classified) -> dict[tuple, tuple]:
        """The record screen's buttons (every button widget of its subtree, visible or not) -> (rect, visible,
        enabled): the settle rule's signature."""
        out: dict[tuple, tuple] = {}
        for w in Catalogue.scope(snap, self.record_screen(c) or None):
            if not button_kind(w):
                continue
            r = tuple(round(v, 1) for v in rect_xywh(getattr(w, "rect", None)))
            out[wkey(w)] = (r, bool(getattr(w, "visible", True)), bool(getattr(w, "enabled", True)))
        return out

    def _track_record_settle(self, snap: Any, c: Classified, sig: tuple) -> None:
        """Each loop read: the stack-change time and the record screen's button signature with since when it holds
        (:meth:`record_unsettled`)."""
        now = self.clock()
        if sig != self._stack_sig:
            self._stack_sig, self._stack_t = sig, now
        rects = self._record_buttons(snap, c)
        key = (self.record_screen(c), tuple(sorted(rects.items())))
        if key != self._rec_sig:
            old = self._rec_rects
            self._rec_moved = sorted({str(k[2] or k[1]) for k in set(old) | set(rects) if old.get(k) != rects.get(k)})
            self._rec_sig, self._rec_rects, self._rec_t, self._rec_reads = key, rects, now, 1
        else:
            self._rec_reads += 1

    def since_change(self) -> float:
        """Seconds since the stack / popup last changed or the last click, whichever is later."""
        t = self._stack_t if self._last_input is None else max(self._stack_t, self._last_input)
        return self.clock() - t

    def record_unsettled(self, snap: Any, c: Classified) -> str | None:
        """Why a record of the current screen must not be written yet (None: it has settled): less than
        ``record_after_s`` since the stack changed / the last click, or its buttons' rects (and visible / enabled
        flags) not yet the same over two reads ``record_stable_s`` apart, or none of the screen's own buttons visible
        in the view yet (the screen sliding in: observe_rooms_1's CSelectPlayScreen record, ArenaMode at x -377 and
        visible=False)."""
        cfg = self.cfg
        since = self.since_change()
        if since < cfg.record_after_s:
            what = "the last click" if self._last_input is not None and self._last_input >= self._stack_t \
                else "the stack changed"
            return f"{since:.2f} s since {what} (at least {cfg.record_after_s:g} s)"
        held = self.clock() - self._rec_t
        if self._rec_reads < 2 or held < cfg.record_stable_s:
            moved = f"; moved: {self._rec_moved[:6]}" if self._rec_moved else ""
            return (f"its button rects held {held:.2f} s over {self._rec_reads} read(s) (2 reads "
                    f"{cfg.record_stable_s:g} s apart{moved})")
        cls = self.record_screen(c)
        bounds = view_bounds(snap)
        own = [w for w in Catalogue.scope(snap, cls or None)
               if button_kind(w) and str(getattr(w, "screen", "") or cls) == cls]
        if own and not any(clickable(w) and in_view(w, bounds) for w in own):
            return f"none of its {len(own)} buttons is visible in the view yet (sliding in)"
        return None

    def write_record(self, snap: Any, c: Classified, *, suffix: str = "", force: bool = False,
                     why: str = "observe: the read-only walk", **info: Any) -> str | None:
        """Write the snapshot's real ui tree record to ``record_dir/<key>.json`` (:meth:`record_key`: the popup's
        class when one is up, ``_<suffix>`` for a second record) once per key, and only once the screen has settled
        (:meth:`record_unsettled`; ``force``: written all the same, flagged ``settled: false`` with why). None when
        already written, not settled, no ``record_dir``, or not a walker snapshot."""
        if self.record_dir is None:
            return None
        cls, key = self.record_screen(c), self.record_key(c, suffix)
        if not cls or key in self.records or getattr(snap, "raw", None) is None:
            return None
        unsettled = self.record_unsettled(snap, c)
        if unsettled is not None and not force:
            return None
        from bloonsim.live.ui_tree import record_json

        self.record_dir.mkdir(parents=True, exist_ok=True)
        p = self.record_dir / (re.sub(r"[^A-Za-z0-9_]+", "_", key) + ".json")
        settle = {"settled": unsettled is None, "why": unsettled, "since_change_s": round(self.since_change(), 2),
                  "rects_held_s": round(self.clock() - self._rec_t, 2), "reads": self._rec_reads}
        rec = record_json(snap, screen=cls, role=c.role, stack=list(c.stack), buttons=button_dump(snap), why=why,
                          key=key, settled=unsettled is None, settle=settle, **info)
        p.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
        self.records[key] = str(p)
        self.observed.setdefault(key, str(p))
        self._row("nav_ui_record", screen=cls, key=key, role=c.role, path=str(p), widgets=len(rec["widgets"]),
                  buttons=len(rec["buttons"]), settle=settle, **({"view": info["view"]} if "view" in info else {}),
                  note="a real ui tree record (a memory read, not a screenshot)")
        return str(p)

    # ---- the room carousel (the observe walk's arena route) ----
    def _room_cards(self, ws: Sequence[Any]) -> list[Any]:
        return [w for w in ws if ROOM_CARD.search(str(getattr(w, "cls", "") or ""))]

    @staticmethod
    def _under(w: Any, roots: Sequence[Any]) -> bool:
        p = tuple(getattr(w, "path", ()) or ())
        for r in roots:
            rp = tuple(getattr(r, "path", ()) or ())
            if len(p) > len(rp) and p[:len(rp)] == rp:
                return True
        return False

    def room_view_texts(self, snap: Any, c: Classified) -> list[list[str]]:
        """What the carousel shows: each room card's visible texts (title, fee, prize), left to right; no card class
        in the tree: the screen's visible texts as one list."""
        ws = self.scope(snap, c)
        cards = sorted(self._room_cards(ws), key=lambda w: rect_xywh(w.rect)[0])
        out = []
        for card in cards:
            p = tuple(getattr(card, "path", ()) or ())
            t = [str(w.text) for w in ws if getattr(w, "text", "") and getattr(w, "visible", True)
                 and tuple(getattr(w, "path", ()) or ())[:len(p)] == p]
            if t:
                out.append(t)
        if not cards:
            t = [str(w.text) for w in ws if getattr(w, "text", "") and getattr(w, "visible", True)]
            out = [t] if t else []
        return out

    def room_click_refused(self, snap: Any, c: Classified, w: Any, allow: Sequence[str] = ()) -> str | None:
        """Why no goal may click ``w`` on the room carousel (or a popup over it), None when it may. ``allow``: the
        exact widget names the asking goal may press (enter_arena: its room's enter button, e.g. RoomYellow, and the
        ad prompt's decline ConfirmNoVideo*; every other goal: none): such a widget is refused only when it is a club
        room's / an ad button ('_Club' / '_WATCHAD') or its label says Get More / Join Club (CreateCardEntryCost: the
        press would open the store / the club popup). Every other widget is refused when it is inside a room card
        (an enter / ad / help button) or its own / its labels' texts or name say enter / entry / fee / medallions /
        join / play / battle / pay / buy or hold a digit (a fee, a prize). Other screens: None."""
        if c.cls != ROOM_SCREEN and c.screen_role != "room_select":
            return None
        name = str(getattr(w, "name", "") or "")
        texts, _sprites = labels_of(snap, w)
        if name and name in set(allow):
            if re.search(r"(?i)_club$|_watchad", name):
                return f"{name!r} is a club room's / an ad button: never pressed"
            bad = [t for t in texts if ENTER_REFUSED_LABELS.search(t)]
            if bad:
                return f"{name!r}'s label says {bad} (the press would not enter: the store / the club popup)"
            return None
        if self._under(w, self._room_cards(self.scope(snap, c))):
            return "inside a room card"
        bad = [t for t in texts + [name] if t and ROOM_NEVER_TEXT.search(t)]
        if bad:
            return f"its labels say {bad}"
        return None

    @staticmethod
    def _view_of(snap: Any, c: Classified) -> tuple[float, float, float, float]:
        """The game view's extent (the snapshot's geometry; none: the screen's own rect, else 512 x 384)."""
        bounds = view_bounds(snap)
        if bounds is None:
            root = next((w for w in getattr(snap, "widgets", ()) or () if getattr(w, "cls", "") == c.cls), None)
            bx, by, bw, bh = rect_xywh(getattr(root, "rect", None))
            bounds = (bx, by, bx + bw, by + bh) if bw > 0 and bh > 0 else (0.0, 0.0, 512.0, 384.0)
        return bounds

    def room_chevron(self, snap: Any, c: Classified, side: str) -> tuple[Any, dict[str, Any]]:
        """The room carousel's ``side`` ("left" / "right") chevron: CDeck's PrevCard / NextCard by its derived name
        (:data:`CHEVRON_ROWS`; observe_rooms_2's real tree: CSpriteButton 'PrevCard' / 'NextCard', sprite
        scroll_arrow_shared, children of CDeck) and its record (logged ``nav_chevron``). ``state``: ``ready`` (the
        widget, clickable in view), ``end`` (it is disabled: CDeck::Process disables PrevCard at the first card and
        NextCard at the last; no wrap), ``pending`` (not visible / not in view yet), ``missing`` (not in the tree;
        ``truncated``: the walker's cap may have cut it)."""
        rid = CHEVRON_ROWS[side]
        row = self.cat.derived.get(rid)
        name = row.name if row is not None and row.name else ("PrevCard" if side == "left" else "NextCard")
        ws = self.scope(snap, c)
        bounds = self._view_of(snap, c)
        cards = self._room_cards(ws)
        cands = [w for w in ws if button_kind(w) and str(getattr(w, "name", "") or "") == name]
        truncated = buttons_cut(snap)
        rec: dict[str, Any] = {"side": side, "row": rid, "name": name, "found": len(cands), "state": "missing",
                               "pending": False, "truncated": truncated, "cards": len(cards), "picked": None,
                               "why": ""}
        best = None
        if not cands:
            rec["why"] = f"no {name} in the tree" + (" (the tree is truncated: it may be cut)" if truncated else "")
        else:
            w = next((x for x in cands if clickable(x) and in_view(x, bounds)), cands[0])
            rec["widget"] = describe(w)
            ex = getattr(w, "extra", None) or {}
            pend = pending_reason(w, bounds)
            if not getattr(w, "enabled", True) or ex.get("disabled"):
                rec["state"], rec["why"] = "end", f"{name} is disabled: the carousel's {side} end (CDeck::Process)"
            elif pend is not None:
                rec["state"], rec["pending"], rec["why"] = "pending", True, f"{name} {pend}"
            else:
                rec["state"], rec["picked"], best = "ready", describe(w), w
        note = (c.signature(), side, wkey(best) if best is not None else None, rec["state"], rec["why"])
        if note != self._rank_note:
            self._rank_note = note
            self._row("nav_chevron", goal=self._goal_now.name, role=c.role, **rec)
        return best, rec

    def room_enter_button(self, snap: Any, c: Classified, button: str) -> tuple[Any, dict[str, Any]]:
        """The carousel's enter button named ``button`` (exactly: 'RoomYellow', never 'RoomYellow_Club' /
        'RoomYellow_WATCHAD') and where it is (logged ``nav_room_target`` once per change). ``state``: ``ready``
        (in view, visible, enabled, its label one that enters), ``refused`` (its label says Get More / Join Club),
        ``left`` / ``right`` (its centre beyond that edge of the view: page that way), ``disabled`` (in view and
        visible, not enabled: CRoomScrollerItem::SetAvailable / SetButtonsDisabled), ``pending`` (in view, not
        visible / no area / moving in), ``missing`` (not in the tree; ``truncated``: it may be cut). ``rooms``: every
        enter button name in the tree (the derived CRoomSelectScreen.Room pattern)."""
        ws = self.scope(snap, c)
        x0, y0, x1, y1 = bounds = self._view_of(snap, c)
        row = self.cat.derived.get(ROOM_ENTER_ROW)
        pat = re.compile(row.name_pattern if row is not None and row.name_pattern else r"^Room(?!.*_WATCHAD$).+$")
        enters = [w for w in ws if button_kind(w) and pat.search(str(getattr(w, "name", "") or ""))]
        hits = [w for w in enters if str(getattr(w, "name", "") or "") == button]
        truncated = buttons_cut(snap)
        rec: dict[str, Any] = {"button": button, "state": "missing", "why": "", "found": len(hits),
                               "rooms": sorted({str(w.name) for w in enters}), "truncated": truncated, "x": None,
                               "view": [round(x0, 1), round(x1, 1)], "labels": [], "card_texts": []}
        #: an enter button in the tree whose move shows a page turn (the target, else the first: a sweep)
        anchor = wkey(hits[0] if hits else enters[0]) if enters else None
        w = None
        if not hits:
            rec["why"] = f"no {button} in the tree" + (" (the tree is truncated: it may be cut)" if truncated else "")
        else:
            mid = (x0 + x1) / 2.0
            w = min(hits, key=lambda h: (not clickable(h), abs(centre(h)[0] - mid)))
            cx, cy = centre(w)
            rec["x"] = round(cx, 1)
            rec["widget"] = describe(w)
            texts, _sprites = labels_of(snap, w)
            rec["labels"] = texts
            card = next((k for k in self._room_cards(ws) if self._under(w, [k])), None)
            if card is not None:
                kp = tuple(getattr(card, "path", ()) or ())
                rec["card_texts"] = [str(t.text) for t in ws if str(getattr(t, "text", "") or "").strip()
                                     and (len(str(t.text)) > 1 or str(t.text).isdigit())  # not a layout-2 glyph
                                     and tuple(getattr(t, "path", ()) or ())[:len(kp)] == kp]
            if cx < x0:
                rec["state"], rec["why"] = "left", f"{button} off the view to the left (x {cx:.0f} < {x0:.0f})"
            elif cx > x1:
                rec["state"], rec["why"] = "right", f"{button} off the view to the right (x {cx:.0f} > {x1:.0f})"
            elif getattr(w, "visible", True) and not getattr(w, "enabled", True):
                rec["state"], rec["why"] = "disabled", f"{button} is disabled"
            elif not clickable(w) or not in_view(w, bounds):
                rec["state"], rec["why"] = "pending", f"{button} {pending_reason(w, bounds) or 'not clickable yet'}"
            elif any(ENTER_REFUSED_LABELS.search(t) for t in texts):
                rec["state"], rec["why"] = "refused", f"its label says {texts} (CreateCardEntryCost: Get More = " \
                                                      f"the medallions are short of the fee; Join Club = a club room)"
            else:
                rec["state"], rec["why"] = "ready", f"{button} in view and enabled"
        note = ("target", c.signature(), button, rec["state"], rec["x"])
        if note != self._rank_note:
            self._rank_note = note
            self._row("nav_room_target", goal=self._goal_now.name, role=c.role,
                      **{k: v for k, v in rec.items() if k != "card_texts"})
        rec["anchor"] = anchor
        return w, rec

    def exit_names(self, c: Classified, meaning: str) -> list[str]:
        """The names of the derived rows of the current screen's exit of ``meaning`` (the spec's): what a log row
        says may be missing ('Back')."""
        spec = c.popup_spec if c.popup_cls is not None else c.spec
        e = next((x for x in (spec.exits if spec is not None else ()) if x.meaning == meaning), None)
        out = []
        for rid in (e.derived if e is not None else ()):
            r = self.cat.derived.get(rid)
            if r is not None:
                n = r.name or r.name_prefix or r.name_pattern or r.id
                if n not in out:
                    out.append(n)
        return out

    def truncated_note(self, snap: Any, c: Classified, missing: Sequence[str]) -> str:
        """The truncated tree's note ("truncated: Back may be cut"), logged ``nav_truncated_wait`` once per screen
        state and missing set."""
        what = " / ".join(missing) if missing else "the widget"
        why = f"truncated: {what} may be cut"
        note = (self._goal_now.name, c.signature(), tuple(missing))
        if note != self._trunc_note:
            self._trunc_note = note
            self._row("nav_truncated_wait", goal=self._goal_now.name, role=c.role, why=why, missing=list(missing),
                      screens=list(getattr(snap, "truncated_screens", ()) or ()), limit_s=self.cfg.truncated_wait_s,
                      note="the walker's record cap cut the tree: read again before the stop")
            self.echo(f"  {why}: reading the tree again (up to {self.cfg.truncated_wait_s:g} s)")
        return why

    # ---- acting ----
    def _pace(self) -> None:
        if self._last_input is not None:
            gap = self.cfg.min_click_gap_s - (self.clock() - self._last_input)
            if gap > 0:
                self._sleep(gap)

    def _held_wait(self, g: Goal, snap: Any, c: Classified, a: Act, held: str) -> Act:
        """A click :meth:`_click_held` holds (geometry unknown, greyed, covered): logged once per hold, then a wait of
        ``poll_s``. A wait is no action, so the repeat rule never counts a held click (bench_ui_1: three holds had
        counted as three identical clicks -> ``nav_stuck``)."""
        note = (g.name, c.role, held)
        if note != self._wait_note:
            self._wait_note = note
            self._row("nav_click_held", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why,
                      held=held, window_state=_window_state(snap))
            self.echo(f"  not clicking {getattr(a.widget, 'name', '')!r}: {held}")
        return Act("wait", wait_s=self.cfg.poll_s, why=f"held: {held} ({a.why})", widget=a.widget,
                   detail={"held": held})

    def _do(self, g: Goal, snap: Any, c: Classified, a: Act) -> bool:
        """Send ``a``; False when a click was not sent (no window point), so the loop uncounts it."""
        if a.kind == "click":
            cx, cy = centre(a.widget)
            p = self.to_window(cx, cy)
            if p is None:  # the window geometry is unknown (not read yet, no frame): no input
                note = (g.name, c.role, "no window")
                if note != self._wait_note:
                    self._wait_note = note
                    self._row("nav_no_window", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why)
                self._sleep(self.cfg.poll_s)
                return False
            self._pace()
            x, y = p
            self._row("nav_step", goal=g.name, role=c.role, cls=c.cls, popup=c.popup_cls, action="click",
                      widget=describe(a.widget), point=[round(x, 1), round(y, 1)], why=a.why,
                      **({"ranking": a.ranking.record()} if a.ranking is not None else {}),
                      **({"detail": dict(a.detail)} if a.detail else {}))
            self.echo(f"  click {getattr(a.widget, 'name', '')!r} {getattr(a.widget, 'text', '')!r} at "
                      f"({x:.1f}, {y:.1f}): {a.why}")
            self.input.click(x, y)
            self._last_input = self.clock()
            self._wait_note = None
            self._await_effect(g, snap, c, a)
        else:
            note = (g.name, c.role, a.why)
            if "held" not in a.detail and note != self._wait_note:  # a held click logged its own row
                self._wait_note = note
                self._row("nav_wait", goal=g.name, role=c.role, why=a.why)
            self._sleep(a.wait_s if a.wait_s > 0 else self.cfg.poll_s)
        return True

    def _click_held(self, snap: Any, w: Any) -> str | None:
        """Why a click on ``w`` must not be sent now (ui-tree-2), None to send it: the window geometry unknown
        (``Geometry.usable`` / ``unusable_reason``: no valid mapping or no window frame), the widget greyed
        (``Widget.grey``, ``available`` False, ``locked`` / ``disabled``), or another widget / a modal popup drawn over
        it (``Snapshot.covered_by``). Each is a wait, not an action (the repeat rule does not count it): the goal's
        timeout ends a state that never clears. The window's occlusion / key / main / app-active / Space / overlay
        state is never a hold (ui-no-focus-hold: the in-process ring needs no focus; logged by :meth:`_observe`)."""
        g = getattr(snap, "geometry", None)
        why_fn = getattr(g, "unusable_reason", None)
        if callable(why_fn):
            why = why_fn()
            if why is not None:
                return f"the window geometry is unknown ({why})"
        else:
            usable = getattr(g, "usable", None)
            if callable(usable) and not usable():
                return "the window geometry is unknown"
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

    # ---- the click-effect rule (bench_ui_2: QuickPlay clicked again 0.57 s after the first, TrainingScreen again
    # 0.56 s after the first; the second landed on CTrainingScreen's CARD BATTLE HELP and opened a tutorial match) ----
    def _effect_of(self, s: Any, c2: Classified, k: tuple, stack0: tuple, role0: str, st: dict[str, Any],
                   content_sig: int | None, watch: tuple | None = None) -> str | None:
        """What a read shows of the click's effect (None: nothing yet): the screen stack / the top screen's role
        changed, the clicked widget left the tree / is not visible (or disabled) any more / its pressed flag cycled,
        or (an in-screen click) the screen's content changed or the watched widget (``watch``: its key and rect, the
        carousel's target card) moved."""
        if c2.stack != stack0:
            return "screen: the stack changed"
        if c2.role != role0:
            return f"screen: the role changed ({role0} -> {c2.role})"
        w2 = next((w for w in getattr(s, "widgets", ()) or () if wkey(w) == k), None)
        if w2 is None:
            return "widget: it left the tree"
        if not clickable(w2) or not in_view(w2, view_bounds(s)):
            return "widget: it is not visible / enabled any more"
        if bool(getattr(w2, "pressed", False)):
            st["pressed"] = True
        elif st.get("pressed"):
            return "widget: its pressed flag cycled"
        if content_sig is not None and self._sig(s) != content_sig:
            return "content: the screen's widgets changed"
        if watch is not None:
            wk, r0 = watch
            ww = next((w for w in getattr(s, "widgets", ()) or () if wkey(w) == wk), None)
            if ww is not None and tuple(rect_xywh(getattr(ww, "rect", None))) != r0:
                return f"content: {wk[2]!r} moved"
        return None

    def _await_effect(self, g: Goal, snap: Any, c: Classified, a: Act) -> str | None:
        """After a click: no further input until its effect shows (:meth:`_effect_of`), the tree re-read every
        ``effect_poll_s`` for up to ``click_effect_s``. Nothing: ``nav_click_no_effect`` with the tree's top screen and
        its buttons (only then may the goal click the same widget a second time). The click is recorded for this
        screen visit (:meth:`_click_gate`)."""
        cfg = self.cfg
        k = wkey(a.widget)
        t_click = self.clock()
        st: dict[str, Any] = {}
        content_sig = self._sig(snap) if a.content else None
        watch = None
        wk = a.detail.get("watch")
        if wk is not None:
            w0 = next((w for w in getattr(snap, "widgets", ()) or () if wkey(w) == tuple(wk)), None)
            watch = (tuple(wk), tuple(rect_xywh(getattr(w0, "rect", None)))) if w0 is not None else None
        last, last_c = snap, c
        eff: str | None = None
        deadline = t_click + cfg.click_effect_s
        while eff is None and self.clock() < deadline:
            self._sleep(cfg.effect_poll_s)
            try:
                s = self.tree.snapshot()
            except Exception:  # noqa: BLE001 - the ring between frames: read again
                s = None
            if s is None or not self._has_content(s):
                continue
            last, last_c = s, self.cat.classify(s)
            eff = self._effect_of(s, last_c, k, c.stack, c.role, st, content_sig, watch)
        waited = round(self.clock() - t_click, 2)
        self.last_effect = eff
        name = describe(a.widget)["name"]
        if not a.content:
            rec = self._clicks.setdefault(k, {"n": 0})
            rec.update(n=rec["n"] + 1, t=t_click, effect=eff, noted=eff is None)
        if eff is not None:
            self._row("nav_click_effect", goal=g.name, role=c.role, widget=name, effect=eff, after_s=waited)
            return eff
        self._row("nav_click_no_effect", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why,
                  waited_s=waited, top=last_c.top, stack=list(last_c.stack), now_role=last_c.role,
                  buttons=button_dump(last), note=f"nothing changed within {cfg.click_effect_s:g} s of the click")
        self.echo(f"  no effect of the click on {name!r} within {cfg.click_effect_s:g} s")
        return None

    def _click_gate(self, g: Goal, snap: Any, c: Classified, a: Act) -> Act | None:
        """Before a navigation click: None to send it, else a wait. A widget already clicked on this screen visit is
        clicked again only after its first click showed no effect for ``click_effect_s`` (``nav_click_no_effect``;
        a click that showed only a widget effect, the screen not changing, is waited for until then), and at most
        ``max_clicks_per_widget`` times per visit: one more is ``nav_stuck``."""
        cfg = self.cfg
        k = wkey(a.widget)
        rec = self._clicks.get(k)
        if rec is None:
            return None
        name = describe(a.widget)["name"]
        if rec["n"] >= cfg.max_clicks_per_widget:
            self._stuck(g, snap, c, f"{name!r} clicked {rec['n']} times on this screen with no screen change (at most "
                                    f"{cfg.max_clicks_per_widget} per widget per screen visit): {a.why}")
        if rec.get("effect") is not None and not rec.get("noted"):
            if self.clock() - rec["t"] < cfg.click_effect_s:
                return _wait(f"the click on {name!r} showed {rec['effect']}: waiting for the screen to change",
                             cfg.effect_poll_s)
            rec["noted"] = True
            self._row("nav_click_no_effect", goal=g.name, role=c.role, widget=describe(a.widget), why=a.why,
                      waited_s=round(self.clock() - rec["t"], 2), top=c.top, stack=list(c.stack), now_role=c.role,
                      buttons=button_dump(snap), note=f"the click showed {rec['effect']} but the screen did not change "
                                                      f"within {cfg.click_effect_s:g} s")
        return None

    def _transition_wait(self, g: Goal, c: Classified, a: Act) -> Act:
        """A click while a CTransitionScreen is on the stack: not sent, a wait (logged once per screen state)."""
        note = (g.name, c.signature(), "transition")
        if note != self._wait_note:
            self._wait_note = note
            self._row("nav_wait", goal=g.name, role=c.role, why=f"{TRANSITION_CLASS} on the stack: no click "
                                                                 f"({describe(a.widget)['name']!r}: {a.why})")
        return Act("wait", wait_s=self.cfg.effect_poll_s, why=f"{TRANSITION_CLASS} on the stack ({a.why})",
                   detail={"held": "transition"})

    def _leave_unexpected_match(self, g: Goal, snap: Any, c: Classified) -> Act:
        """A goal through the menus found a match (bench_ui_2: the Card Battle tutorial a stray click opened):
        :class:`LeaveMatch` runs (the HUD's Quit flag -> the surrender / quit confirmation's YES, the one place a YES
        is pressed, since leaving is the intent; the tutorial overlay's own Quit first), then the goal resumes with
        its clock moved past the leave. At most once per goal; a second match is the goal's failure."""
        if g.matches_left >= 1:
            return _fail(f"in a match ({c.role}) again after leaving one: leave it first")
        self._row("nav_unexpected_match", goal=g.name, role=c.role, screen_role=c.screen_role, stack=list(c.stack),
                  unknown=list(c.unknown), note="a goal through the menus found a match: leave_match, then resume")
        self.echo(f"  unexpected match ({c.role} {list(c.stack)}): leaving it, then {g.name} resumes")
        g.matches_left += 1
        t0 = self.clock()
        actions, goal_now = self._actions, self._goal_now
        try:
            r = self.run(LeaveMatch(self))
        finally:
            self._actions, self._goal_now = actions, goal_now
            self._row("nav_goal", goal=g.name, args=[str(x) for x in g.args], resumed=True)
        g.t0 += self.clock() - t0
        self._row("nav_unexpected_match_left", goal=g.name, ok=r.ok, why=r.why, role=r.role, steps=r.steps,
                  took_s=round(self.clock() - t0, 2))
        if not r.ok:
            return _fail(f"an unexpected match ({c.role}) could not be left: {r.why}")
        return _wait(f"left the unexpected match ({r.why}): {g.name} resumes", 0.0)

    def _row(self, kind: str, **kw: Any) -> None:
        r = {"kind": kind, **kw}
        self.rows.append(r)
        if self.log is not None:
            try:
                self.log.row(kind, **kw)
            except Exception:  # noqa: BLE001 - logging never stops the navigation
                pass

    def _stuck(self, g: Goal, snap: Any, c: Classified, why: str) -> None:
        ws = list(getattr(snap, "widgets", ()) or ())
        dump = [describe(w) for w in ws]
        bounds = view_bounds(snap)
        waiting = [dict(describe(w), pending=r) for w in ws if (r := pending_reason(w, bounds)) is not None]
        self._row("nav_stuck", goal=g.name, why=why, **c.record(), buttons=button_dump(snap), pending=waiting,
                  snapshot=dump)
        self.echo(f"  stuck: {why}")
        raise NavigationStuck(c.role, snap, why, g.name)

    # ---- exits: the ranking ----
    def _classes(self, c: Classified) -> list[str]:
        return [x for x in (c.popup_cls, c.cls, *(c.unknown or ())) if x]

    def rank_exit(self, snap: Any, c: Classified, e: Exit, *, ws: Sequence[Any] | None = None) -> Ranking:
        """:meth:`Catalogue.rank` of exit ``e`` over the current screen (the popup's subtree when one is up). A
        generic meaning also takes the screen's rows whose own words carry it (:meth:`Catalogue.meaning_rows`).
        A candidate that exists but is not clickable yet is noted (``pending``: :meth:`no_exit` waits for it)."""
        if ws is None:
            ws = self._popup_scope(snap, c) if c.popup_cls is not None else self.scope(snap, c)
        classes = self._classes(c)
        extra = tuple(x for x in self.cat.meaning_rows(e.meaning, *classes) if x not in e.derived) \
            if e.meaning in MEANING_WORDS else ()
        never = self.cat.locs("recovery_never")
        rk = self.cat.rank(snap, ws, e.meaning, e.derived, classes=classes, never=never, extra=extra)
        if rk.best is None and rk.pending:
            self._pending_now.append(f"{e.meaning}: {rk.why}")
        note = (c.signature(), e.to, e.meaning, wkey(rk.best) if rk.best is not None else None, rk.why)
        if note != self._rank_note:
            self._rank_note = note
            self._row("nav_rank", goal=self._goal_now.name, role=c.role, to=e.to, **rk.record())
        return rk

    def rank_meaning(self, snap: Any, c: Classified, meaning: str) -> Ranking | None:
        """The current screen's exit of ``meaning`` ranked (the catalogued one, else the generic one of
        :meth:`Catalogue.generic_exits`); None when the screen has neither."""
        spec = c.popup_spec if c.popup_cls is not None else c.spec
        e = next((x for x in (spec.exits if spec is not None else ()) if x.meaning == meaning), None)
        if e is None and meaning in GENERIC_MEANINGS:
            e = next(x for x in self.cat.generic_exits(*self._classes(c)) if x.meaning == meaning)
        return self.rank_exit(snap, c, e) if e is not None else None

    def rank_close(self, snap: Any, c: Classified) -> Ranking | None:
        """The popup's / unknown screen's catalogued close exit ranked (its derived rows, else the generic words of
        its meaning); a screen the catalogue gives no close exit: the generic close (rows of the class whose own
        words say back / close / no / cancel / ok / continue / later, else the live widget's tokens)."""
        spec = c.popup_spec if c.popup_cls is not None else (c.spec if c.role != "unknown" else None)
        exits = [e for e in (spec.exits if spec is not None else ()) if e.to == "dismiss" or c.popup_cls is None]
        if not exits:
            exits = [Exit(to="dismiss", meaning="close")]
        best: Ranking | None = None
        for e in exits:
            rk = self.rank_exit(snap, c, e)
            if rk.best is not None:
                return rk
            best = best or rk
        return best

    def no_exit(self, snap: Any, c: Classified, why: str, *, missing: Sequence[str] = ()) -> Act:
        """No widget carries what the goal needs on this screen: the tree is read again for ``exit_wait_s`` (it may
        lag), then the screen's buttons are logged and the navigation stops. When the needed button EXISTS in the
        tree but is not clickable yet (this read's rankings had it ``pending``: a screen animating in) the wait is
        ``settle_s``. A TRUNCATED tree (the walker's record cap cut widgets: observe_rooms_2's room screen lost its
        Back) is read again for ``truncated_wait_s``, logged ``nav_truncated_wait`` ("truncated: Back may be cut";
        ``missing``: the exit's row names). Never a blind input."""
        limit = self.cfg.settle_s if self._pending_now else self.cfg.exit_wait_s
        trunc = ""
        if buttons_cut(snap):
            limit = max(limit, self.cfg.truncated_wait_s)
            trunc = self.truncated_note(snap, c, list(missing))
        # counted from the screen's arrival or the last click, whichever is later (powers_20261126b: the page's Back
        # pressed, the page sliding out with its Back gone, stuck at once after 8 s on the page)
        if self.clock() - max(self._dwell_t0, self._last_input or 0.0) <= limit:
            return _wait(f"{why}: " + ("waiting for it to come into view" if self._pending_now
                                       else f"{trunc}: reading the tree again" if trunc else "reading the tree again"))
        self._stuck(self._goal_now, snap, c, why + (f" (never came into view within {limit:g} s)"
                                                    if self._pending_now else "")
                    + (f" ({trunc}; the tree stayed truncated for {limit:g} s)" if trunc else ""))
        raise AssertionError("unreachable")

    def _popup_step(self, g: Goal, snap: Any, c: Classified) -> Act:
        ps = c.popup_spec
        if ps is not None and ps.hands_off:
            return _wait(f"{c.popup_cls}: hands off (no input while it is up)")
        if ps is not None and ps.role == "popup_disconnect" and self._disconnect_sig != c.signature():
            self._disconnect_sig = c.signature()
            self.disconnects += 1
            self._row("nav_disconnect", goal=g.name, popup=c.popup_cls, screen=c.screen_role)
        if ps is not None and ps.role == "popup_disconnect":  # its catalogued exit (Ok -> the main menu)
            for e in ps.exits:
                rk = self.rank_exit(snap, c, e)
                if rk.best is not None:
                    return _click(rk.best, f"popup {c.popup_cls}: {e.meaning}", rk)
        return self._close(g, snap, c, f"popup {c.popup_cls} ({c.role})")

    def _close(self, g: Goal, snap: Any, c: Classified, why: str) -> Act:
        """Close a popup / leave an unknown screen: the best widget of its close meaning (module docstring); none:
        :meth:`no_exit` (stuck)."""
        rk = self.rank_close(snap, c)
        if rk is not None and rk.best is not None:
            return _click(rk.best, f"{why}: {rk.meaning}", rk)
        return self.no_exit(snap, c, f"{why}: no button says back / close / no / cancel / ok / continue"
                                     + (f" ({rk.why})" if rk is not None and rk.why else ""))

    # ---- routes ----
    def _route_act(self, snap: Any, c: Classified, target: str) -> Act:
        """One step toward role ``target`` over the catalogue's exits (the exit whose role is closest first), each
        exit's widget the best-ranked one of the real tree; none: :meth:`no_exit`."""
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
        if not ranked and c.role == "matchmaking":
            return _wait("matchmaking")
        whys = []
        for _d, e in ranked:
            rk = self.rank_exit(snap, c, e)
            if rk.best is not None:
                return _click(rk.best, f"{c.role} -> {e.to} toward {target} ({e.meaning})", rk)
            whys.append(f"{e.meaning}: {rk.why}")
        # no catalogued exit toward the target (or the closest one is itself a way back): the screen is left by the
        # generic meanings (its rows that carry them, else the widget's tokens); never while a needed button is
        # still coming into view
        if not self._pending_now and (not ranked or ranked[0][1].meaning in GENERIC_MEANINGS):
            done = {e.meaning for _d, e in ranked}
            for e in self.cat.generic_exits(*self._classes(c)):
                if e.meaning in done:
                    continue
                rk = self.rank_exit(snap, c, e)
                if rk.best is not None:
                    return _click(rk.best, f"{c.role}: leave by its {e.meaning} toward {target} ({e.why})", rk)
                if rk.pending:
                    break
            if not ranked and not self._pending_now:
                return self.no_exit(snap, c, f"no route from {c.role} to {target}: no catalogued exit and no "
                                             f"generic back / home / close / cancel / no / ok / continue button")
        return self.no_exit(snap, c, f"{c.role}: no exit widget toward {target} ({'; '.join(whys)})",
                            missing=self.exit_names(c, ranked[0][1].meaning) if ranked else ())

    def _cancel_placement(self, snap: Any, c: Classified, st: LeaveState) -> Act | None:
        """A tower placement left open on the match HUD (the actuator was disarmed between the shop card and the
        field click): its own Trash button (derived CTowerPlacementScreen.Trash), at most twice. None: no placement
        up / no Trash in the tree / both clicks spent."""
        tp = self.cat.by_id("tower_placement")
        if tp is None or tp.cls not in c.stack or st.placement_clicks >= 2:
            return None
        w, _ = Catalogue.find(Catalogue.scope(snap, tp.cls), self.cat.locs("placement_cancel"))
        if w is None:
            return None
        st.placement_clicks += 1
        return _click(w, "cancel the open tower placement (derived CTowerPlacementScreen.Trash)")

    def _leave_act(self, snap: Any, c: Classified, st: LeaveState, why: str) -> Act | None:
        cfg = self.cfg
        if c.role == "game":
            ws = list(getattr(snap, "widgets", ()) or ())
            mt = self.cat.by_id("manual_target")
            if mt is not None and mt.cls in c.stack:
                for e in mt.exits:
                    rk = self.rank_exit(snap, c, e, ws=Catalogue.scope(snap, mt.cls))
                    if rk.best is not None:
                        return _click(rk.best, "close the aim screen before quitting", rk)
            if TUTORIAL_OVERLAY in c.stack and st.tutorial_clicks < 2:
                # the Card Battle tutorial's own exit: its one button, 'Quit' (label GOT IT!), whose handler sends
                # a CLostGameEvent (the tutorial ends as a loss; derived CardBattleTutorialOverlay.Quit)
                tw, _ = Catalogue.find(Catalogue.scope(snap, TUTORIAL_OVERLAY), self.cat.locs("tutorial_quit"))
                if tw is not None:
                    st.tutorial_clicks += 1
                    return _click(tw, "the Card Battle tutorial's own exit (derived CardBattleTutorialOverlay.Quit, "
                                      "GOT IT!: HandleButton('Quit') sends CLostGameEvent)")
            if st.quit_t is not None and self.clock() - st.quit_t < 5.0:
                return _wait("the Quit? flag was pressed: waiting for its dialog")
            if st.quit_clicks >= 3:
                return _fail("the Quit? flag opened nothing (3 presses)")
            w, _ = Catalogue.find(ws, self.cat.locs("quit_flag"))
            if w is None:
                return _wait("no Quit? flag in the HUD yet")
            st.quit_clicks += 1
            st.quit_t = self.clock()
            return _click(w, f"the HUD's Quit? flag (derived CGameHudScreen_Tablet.Quit): {why}")
        if c.role == "end":
            ws = self.scope(snap, c)
            w, _ = Catalogue.find(ws, self.cat.locs("end_home"))
            if w is not None:
                return _click(w, "the end screen's Home (derived)")
            if self.dwell() <= cfg.exit_wait_s:
                return _wait("the end screen: no Home yet (it may move on by itself)")
            return self.no_exit(snap, c, "the end screen: no derived Home button")
        if c.role == "rematch_lobby":
            return self._rematch_act(snap, c, st)
        return None

    @staticmethod
    def lobby_info(snap: Any) -> dict[str, Any]:
        """The lobby's current module (ui-tree-2: CLobbyScreen's ``lobby_module`` / ``lobby_state`` / ``lobby_phase``
        / ``lobby_next``); empty when the tree does not carry them (an older dylib, a generated tree)."""
        fn = getattr(snap, "screen_widget", None)
        lb = fn("CLobbyScreen") if callable(fn) else None
        ex = getattr(lb, "extra", None) or {}
        return {k: ex.get(k) for k in ("lobby_module", "lobby_state", "lobby_phase", "lobby_next")
                if ex.get(k) is not None}

    def lobby_dead(self, snap: Any, c: Classified) -> Act | None:
        """The lobby goals' leave rule: on the lobby for over ``lobby_dead_s`` with no module change and no input
        sent, its catalogued quit exit is pressed (only while the module is live, phase 2: the only phase
        CLobbyScreen::Process hands a press on). The goal then fails with 'the lobby closed' when the screen is
        left, and the caller enters the arena again. None: not that long yet / no live quit exit in the tree."""
        idle = self.clock() - max(self._dwell_t0, self._lobby_stage_t, self._last_input or 0.0)
        info = self.lobby_info(snap)
        if idle <= self.cfg.lobby_dead_s or info.get("lobby_phase") not in (None, LOBBY_LIVE_PHASE):
            return None
        e = next((x for x in (c.spec.exits if c.spec is not None else ()) if x.meaning == "quit"), None)
        rk = self.rank_exit(snap, c, e) if e is not None else None
        if rk is None or rk.best is None:
            return None
        return _click(rk.best, f"lobby: no module change and no input for {idle:.0f} s "
                               f"({info.get('lobby_module')}): its quit exit", rk)

    def _rematch_act(self, snap: Any, c: Classified, st: LeaveState) -> Act:
        """The rematch lobby (e10_match4: Setup -> WaitForOpponent -> PayOut -> CLobbyModule_Rematch 'REMATCH?'):
        left by the catalogue's quit exit, the REMATCH? module's Quit (label BACK; derived CLobbyModule_Rematch.Quit,
        never its Rematch, never a never-list widget), pressed only while the lobby's module is live (phase 2: the
        only phase CLobbyScreen::Process hands a press on; a tree without the lobby fields: the buttons decide) and
        settled (the settle rule). Not live yet / no exit in the tree: waited for, up to ``rematch_exit_s`` from the
        first read, then stuck with the dump. Once the press took (the exit left the tree / the module is no longer
        live) or the lobby backs out by itself (CLobbyModule_BackOut: the opponent declined / left, the offer ran
        out), the way out is waited for, up to ``backout_s``: CLobbyScreen::ReturnToMenu shows the rooms (done), or
        a rematch both accepted starts a match (the goal surrenders it)."""
        cfg = self.cfg
        now = self.clock()
        if st.rematch_t0 is None:
            st.rematch_t0 = now
        info = self.lobby_info(snap)
        stage, phase, state, nxt = (info.get("lobby_module"), info.get("lobby_phase"), info.get("lobby_state"),
                                    info.get("lobby_next"))
        where = f"{stage} (state {state}, phase {phase}, next {nxt})" if stage else "no lobby module read"
        live = phase is None or phase == LOBBY_LIVE_PHASE
        e = next((x for x in (c.spec.exits if c.spec is not None else ()) if x.meaning == "quit"), None)
        rk = self.rank_exit(snap, c, e) if e is not None and stage != LOBBY_BACKOUT else None
        best = rk.best if rk is not None else None
        if stage == LOBBY_BACKOUT or st.rematch_press_t is not None and not (live and best is not None):
            # leaving: the press took, or the lobby backs out by itself; CLobbyScreen::Process ends the screen when
            # the module's transition ended (ReturnToMenu, or EnterGame for state 7)
            if st.rematch_left_t is None:
                st.rematch_left_t = now
                self._row("nav_rematch_leaving", goal=self._goal_now.name, stage=stage, state=state, phase=phase,
                          next=nxt, pressed=st.rematch_press_t is not None,
                          note="the rematch lobby is leaving: waiting for the menu (CLobbyScreen::ReturnToMenu)")
            if now - st.rematch_left_t > cfg.backout_s:
                self._stuck(self._goal_now, snap, c, f"rematch_lobby: still on it {cfg.backout_s:g} s after it began "
                                                     f"leaving ({where})")
            to = "a match (both accepted a rematch)" if stage == LOBBY_BACKOUT and state == LOBBY_ENTER_GAME_STATE \
                else "the menu"
            why = "the exit press took" if st.rematch_press_t is not None else "the lobby backs out by itself"
            return _wait(f"rematch_lobby: {why}: {where}: waiting for {to}", cfg.poll_s)
        if live and best is not None:
            never = self.cat.locs("rematch_accept_never")
            ident = next((r.identity for r in rk.rows if r.widget is best), None)
            if any(loc.matches(best) for loc in never) or (ident or "").endswith(".Rematch"):
                self._stuck(self._goal_now, snap, c, f"refused: the rematch lobby's exit ranked "
                                                     f"{describe(best)['name']!r} ({ident}), a rematch accept")
            st.rematch_press_t = now
            return _click(best, f"rematch_lobby: its exit ({ident or 'quit'}; {where}): no rematch", rk)
        if now - st.rematch_t0 > cfg.rematch_exit_s:
            self._stuck(self._goal_now, snap, c, f"rematch_lobby: no live exit within {cfg.rematch_exit_s:g} s "
                                                 f"({where}; quit: {rk.why if rk is not None else 'no quit exit'})")
        why = (f"the module is not live yet (a press is handed on in phase {LOBBY_LIVE_PHASE} only)" if not live
               else f"no exit yet ({rk.why if rk is not None else 'no quit exit'})")
        return _wait(f"rematch_lobby: {where}: {why}: waiting for its exit", cfg.poll_s)

    def _leave_popup(self, snap: Any, c: Classified, st: LeaveState) -> Act | None:
        """The surrender dialog the Quit? flag opened: its derived ConfirmYes button (no position fallback)."""
        if st.quit_clicks == 0 or st.yes_clicks >= 2 or c.screen_role != "game":
            return None
        ws = self._popup_scope(snap, c)
        w, _ = Catalogue.find(ws, self.cat.locs("quit_yes"))
        if w is None:
            return None
        st.yes_clicks += 1
        return _click(w, f"{c.popup_cls}: YES (surrender; derived CConfirmationScreen.ConfirmYes)")

    # ---- the lobby / rooms ----
    @staticmethod
    def _find_any(ws: Sequence[Any], locs: Sequence[Any]) -> Any:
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
