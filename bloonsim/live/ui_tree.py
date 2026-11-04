"""The game's live UI widget tree: the recorder's ``/btdb_ui`` segment, the trace's R_UI records, JSON fixtures.  [IO]

The enactment overhaul's A1. The recorder (``tools/trace/recorder.cpp`` + the walker ``tools/trace/ui_walk.h``) walks
the client's screen tree after every frame on the game thread (the DrawView hook) and publishes it here: every screen
of the CScreenManager (class, name, drawn state, the parent screen) and every widget under it (at most 512 per frame,
strings cut at 47 bytes) with its parent, depth, class, button name, text, world rect in game units, the flags
visible / enabled / pressed / touch target, and class-specific fields (a lobby card's tower, a shop card's tower type,
a send cell's bloon type, a toggle's state, an income boost's cost, a power button's power, the tower panel's tower).
The binary layout of the client is documented with its evidence in ``ui_walk.h`` (generated constants:
``tools/trace/gen_layout.py`` EVIDENCE ``ui.*``); this module mirrors the segment layout (``SEG_*`` / ``REC`` below:
keep them equal to the ``static_assert`` s there).

Coordinates: a widget's ``rect`` is ``Rect(x, y, w, h)`` in game screen units, origin top-left, y down: the space of
the CInput touches (the trace's touch points) and of the CMap field rects. :func:`game_to_window` is the one mapping
to window points (top-left of the window frame, title bar included: the space of the dylib's ``/btdb_input`` ring);
it inverts the client's own ``-[NSGLView convertPoint:fromView:]`` + ``mouseDown:`` arithmetic with the geometry the
recorder reads on the main thread every 0.25 s (``inputScale``, ``inputOffset``, ``trueHeight``, the Mojave retina
fix, the window frame, the view's rect in the window).

Shapes (the interface ``live.screens`` / ``live.navigator2`` / ``live.enact_ui`` use):

* :class:`Widget` ``(path, cls, name, text, rect, visible, enabled, depth, extra, ...)``. ``path`` is a tuple of
  labels and a child's path starts with its parent's. Screens and popups are widgets too (``kind == "screen"``,
  ``cls`` = the screen class, e.g. ``CRuleSetPopup``), so a screen's subtree is every widget whose path starts with
  the screen widget's path (child screens included: the lobby is under the main menu). A label is the button name, else
  the class (``CSprite``); a repeated label among siblings gets ``#k`` (``CSprite#2``).
* :class:`Snapshot` ``(tick, widgets, screens, ...)``: :meth:`Snapshot.find`, :meth:`Snapshot.top_screen` (a class
  name), :meth:`Snapshot.popups` (the popup screen widgets: classes deriving from ``CPopupScreenBase``, RTTI),
  ``screens`` = the drawn screen classes in tree order.
* :class:`UITree` ``.attach()`` (the live segment) / ``.from_buffer()``: ``snapshot()`` (None before the first frame),
  ``to_window(x, y)`` (None while the window geometry is unknown). :class:`TraceUITree` reads a ``.btrace``,
  :class:`FakeUITree` a JSON fixture (``tests/live/fixtures/ui``).

``extra`` keys (present when the class has them): ``tower`` (the internal tower name: a shop card's type string, a
lobby card's icon through TowerIcons.json), ``tower_type`` (same), ``icon``, ``tower_flag``, ``empty`` (an empty
loadout slot), ``bloon_flag`` / ``bloon`` (a send cell's bloon type; the set name, e.g. RedGroup1, is not in the
object), ``on`` / ``locked`` (Camo / Regen toggles), ``cost`` / ``boost`` / ``index`` (income boost buttons,
IncomeBoostButtons.json order), ``power_flag`` / ``power`` (power buttons; ``power`` needs the trace's type names),
``tower_id`` / ``tower_flag`` / ``tower_type`` on the ``CTowerUpgradeScreen_Tablet`` screen widget (the selected
tower: ``tower_id`` is the trace's / memory feed's game tower id), and always ``obj`` (the object address),
``flags`` (the raw kF* bits), ``shown`` (own shown byte), ``onscreen``.
"""

from __future__ import annotations

import json
import mmap
import os
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from bloonsim.constants import BLOON_TYPE_FLAGS

# ======================================================================================================================
# the segment layout (tools/trace/ui_walk.h; keep equal to its static_asserts)
# ======================================================================================================================
SEGMENT_NAME = "btdb_ui"
MAGIC = b"BTDBUI01"
VERSION = 1
MAX_RECS = 512
MAX_SCREENS = 24
MAX_CLASSES = 512
STR_LEN = 48  # name / text: 47 bytes + NUL
EXTRA_LEN = 32
CLASS_LEN = 64
HDR_BYTES = 4096
CLASSES_OFF = HDR_BYTES
SLOTS_OFF = CLASSES_OFF + MAX_CLASSES * CLASS_LEN  # 36864
N_SLOTS = 8

SEG_HDR = struct.Struct("<8s10I3Q6IQ24x")  # UiSegHdr up to the geometry (128 bytes)
GEOM = struct.Struct("<QQfffi8ddIIIIQ")  # UiGeom (128 bytes, at 128)
GEOM_OFF = 128
SLOT_HDR = struct.Struct("<3Q8IQ")  # UiSlotHdr (64)
SCREEN = struct.Struct("<QHBBIIfHHHH32sQIB3x")  # UiScreen (80)
REC = struct.Struct("<HBBHH6fQHBBBBBB4f48s48s32s32sQB7x")  # UiRec (240)
UI_META = struct.Struct("<QQIIIIII")  # R_UI payload head (40)
SLOT_BYTES = (SLOT_HDR.size + MAX_SCREENS * SCREEN.size + MAX_RECS * REC.size + 4095) & ~4095  # 126976
SEG_BYTES = SLOTS_OFF + N_SLOTS * SLOT_BYTES  # 1052672
SCREENS_OFF = SLOT_HDR.size  # within a slot
RECS_OFF = SCREENS_OFF + MAX_SCREENS * SCREEN.size
assert SEG_HDR.size == 128 and GEOM.size == 128 and SLOT_HDR.size == 64 and SCREEN.size == 80 and REC.size == 240

#: trace record types (recorder.cpp; deliberately not in the trace schema: other readers skip them)
R_UI = 25
R_UICLASS = 26

# record flags (UiRec.flags)
F_VISIBLE = 1 << 0  # own shown byte
F_SHOWN = 1 << 1  # shown, every ancestor shown, its screen drawn
F_ENABLED = 1 << 2
F_PRESSED = 1 << 3
F_TOUCH = 1 << 4  # derives from IInput
F_BUTTON = 1 << 5  # derives from CBaseButton
F_TEXT = 1 << 6  # derives from CTextObject
F_NAME_CUT = 1 << 7
F_TEXT_CUT = 1 << 8
F_STALE = 1 << 9
F_BAD = 1 << 10
F_CHILDREN_CUT = 1 << 11
F_HELD = 1 << 12
F_EMBEDDED = 1 << 13
# screen flags
S_DRAWN = 1 << 0
S_NAME_CUT = 1 << 1
S_NO_BLOCK = 1 << 2
S_TOP = 1 << 3
# slot flags
SLOT_TRUNCATED = 1 << 0
SLOT_ROOTS_CUT = 1 << 1
SLOT_SCREENS_CUT = 1 << 2
SLOT_NO_MANAGER = 1 << 3
# header flags
HDR_ACTIVE = 1 << 0
HDR_DORMANT = 1 << 1
HDR_CLASSES_FULL = 1 << 2
# class-specific kinds (UiRec.xkind / UiScreen.xkind)
X_NONE, X_TOWER_BUTTON, X_BLOON_BUTTON, X_SHOP_CARD, X_TOGGLE, X_INCOME_BOOST, X_POWER, X_TOWER_PANEL = range(8)
NO_PARENT = 0xFFFF
NO_CLASS = 0xFFFF

# ======================================================================================================================
# static facts (RTTI / ScreenDefinitions of the 6.24 binary; tests/live/fixtures/ui/screen_definitions_index.json)
# ======================================================================================================================
#: every class deriving from CPopupScreenBase (the client's popup base; RTTI, the index's ``screens`` bases)
POPUP_CLASSES: frozenset[str] = frozenset({
    "BonusXpAdPopupScreen", "CAgeGatePromptPopup", "CAlertScreen", "CAlreadyOnlineScreen", "CBuyOneUseTowerPopup",
    "CChallengePopup", "CClubJoinPopup", "CConfirmationScreen", "CCrossPromoPopup", "CDisconnectScreen",
    "CEventInfoPopup", "CEventsPanelPopup", "CExistingAccountPopup", "CGenericInfoScreen", "CGiftScreen",
    "CGuildCreateScreen", "CGuildInfoScreen", "CGuildMigrationScreen", "CGuildOptionsScreen",
    "CGuildSymbolCreatorScreen", "CGuildTOCScreen", "CGuildWarChestRewardScreen", "CInputBlockScreen",
    "CJoinPrivateMatchPopup", "CLeaderboardRewardScreen", "CLinkAccountPopup", "CLoginScreen", "CMedallionBuyPopup",
    "CNewCardPopup", "CPlayerStatsScreen", "CPowerInfoPopup", "CPowerSelectPopup", "CPrivateGameInviteReceivedScreen",
    "CReportPlayerScreen", "CRuleSetPopup", "CSaveDataScreen", "CSharePopup", "CSignInPopup", "CStarterPackPopup",
    "CTipsScreen", "CTournamentGamePendingScreen", "CTutorialQuitConfirmationScreen", "CardInformationPopupScreen",
    "CardLockedPopupScreen", "CardPromotionPopup", "ConvertXpPopupScreen", "CustomClubAdvancedRulesScreen",
    "DailySpinPopup", "LinkPromptPopup", "OfferwallPromptPopup", "PowerUnlockPopupScreen",
    "TournamentAdvancedSettingsScreen", "TournamentRuleInfoPopup"})
#: ScreenDefinitions/TowerSelectionScreen/TowerIcons.json (the towers): tower -> its icon sprite
TOWER_ICONS: dict[str, str] = {
    "DartMonkey": "dart_monkey_icon", "SniperMonkey": "sniper_icon", "NinjaMonkey": "ninja_icon",
    "IceTower": "ice_icon", "MonkeyBuccaneer": "buccaneer_icon", "SuperMonkey": "supermonkey_icon",
    "MonkeyEngineer": "engineer_icon", "MonkeyVillage": "village_icon", "MortarTower": "mortar_icon",
    "SpikeFactory": "spike_factory_icon", "TackTower": "tack_shooter_icon", "BoomerangThrower": "boomerang_icon",
    "BombTower": "bomb_icon", "GlueGunner": "glue_gunner_icon", "MonkeyAce": "monkey_ace_icon",
    "MonkeyApprentice": "apprentice_icon", "BananaFarm": "banana_farm_icon", "DartlingGun": "dartling_gun_icon",
    "HeliPilot": "helicopter_icon", "RoadSpikes": "white_hot_tacks_icon", "Bloonchipper": "bloonchipper_icon",
    "MonkeySub": "monkeysub_icon", "CobraMonkey": "cobra_icon", "MonkeyFarmer": "farmer_icon",
    "RoboFarmer": "robo_farmer_icon"}
_ICON_TOWER: dict[str, str] = {}
for _t, _ic in TOWER_ICONS.items():
    _ICON_TOWER.setdefault(_ic, _t)
    _ICON_TOWER.setdefault(_ic[:-5] if _ic.endswith("_icon") else _ic, _t)
#: ScreenDefinitions/IncomeBoostButtons.json: (cost, boost) of the four buttons in order
INCOME_BOOSTS: tuple[tuple[int, int], ...] = ((50, 2), (300, 15), (1000, 70), (7500, 700))
_BLOON_BY_FLAG = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
#: the tower panel and the screens whose widgets are the in-match HUD (live.screens / live.enact_ui)
TOWER_PANEL_CLASS = "CTowerUpgradeScreen_Tablet"


def tower_of_icon(icon: str | None) -> str | None:
    """A TowerIcons.json icon sprite (``banana_farm_icon``, or without ``_icon``) -> the internal tower name."""
    return _ICON_TOWER.get(str(icon or "")) if icon else None


def boost_index(cost: int, boost: int) -> int | None:
    for i, (c, b) in enumerate(INCOME_BOOSTS):
        if c == cost and b == boost:
            return i
    for i, (c, _b) in enumerate(INCOME_BOOSTS):
        if c == cost:
            return i
    return None


def demangle(name: str) -> str:
    """Itanium typeinfo name of a plain / nested class -> ``A::B`` (``15CMainMenuScreen`` -> ``CMainMenuScreen``,
    ``N7Replays19CReplaySelectScreenE`` -> ``Replays::CReplaySelectScreen``); anything else unchanged."""
    s = name
    nested = s.startswith("N") and s.endswith("E")
    if nested:
        s = s[1:-1]
    parts: list[str] = []
    i = 0
    while i < len(s):
        m = re.match(r"\d+", s[i:])
        if not m:
            return name
        n = int(m.group(0))
        i += len(m.group(0))
        if n <= 0 or i + n > len(s):
            return name
        parts.append(s[i:i + n])
        i += n
    if not parts or (len(parts) > 1 and not nested):
        return name
    return "::".join(parts)


def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


# ======================================================================================================================
# geometry: game units <-> window points
# ======================================================================================================================
@dataclass(frozen=True)
class Geometry:
    """The window mapping the recorder reads on the main thread (UiGeom). ``win_*``: the window frame (screen
    coordinates, points); ``view_*``: the GL view's rect in window base coordinates (points, bottom-left origin)."""

    input_scale: float
    input_off_x: float
    input_off_y: float
    true_height: int
    win_x: float
    win_y: float
    win_w: float
    win_h: float
    view_x: float
    view_y: float
    view_w: float
    view_h: float
    backing_scale: float = 1.0
    retina_fix: bool = False
    window_number: int = 0
    valid: bool = True
    wall_ns: int = 0

    @classmethod
    def unpack(cls, buf: Any, off: int = 0) -> "Geometry | None":
        (seq, wall, sc, ox, oy, th, wx, wy, ww, wh, vx, vy, vw, vh, bs, rf, wn, valid, _pad,
         _res) = GEOM.unpack_from(buf, off)
        if seq & 1 or not valid:
            return None
        return cls(sc, ox, oy, th, wx, wy, ww, wh, vx, vy, vw, vh, bs, bool(rf), wn, bool(valid), wall)

    def to_json(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Geometry":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def game_to_window(x: float, y: float, g: Geometry | None) -> tuple[float, float] | None:
    """Game units -> window points (top-left of the window frame, title bar included: the input ring's space).

    The client maps a mouse event (``-[NSGLView convertPoint:fromView:]`` 0x1008b8f4c, then ``mouseDown:`` 0x1008b9061)
    with q = the point in view coordinates (points, bottom-left origin): ``v = (q.x - off.x, trueHeight - q.y - off.y)``,
    or with the Mojave retina fix ``v = (0.5 q.x - off.x, trueHeight - 0.5 q.y - 0.5 off.y)`` (constants 0.5 at
    0x100b21430 / 0x100b0daa8), and game = v / inputScale. This inverts it; q = window base point - the view's origin;
    window point = (base.x, frame height - base.y). None when the geometry is unknown."""
    if g is None or not g.valid or not (g.input_scale > 0) or not (g.win_h > 0):
        return None
    vx, vy = float(x) * g.input_scale, float(y) * g.input_scale
    th = float(g.true_height)
    if g.retina_fix:
        qx = 2.0 * (vx + g.input_off_x)
        qy = 2.0 * (th - vy) - g.input_off_y
    else:
        qx = vx + g.input_off_x
        qy = th - g.input_off_y - vy
    bx, by = qx + g.view_x, qy + g.view_y
    return bx, g.win_h - by


def window_to_game(wx: float, wy: float, g: Geometry | None) -> tuple[float, float] | None:
    """Window points (the input ring's space) -> game units: the client's own arithmetic (see :func:`game_to_window`)."""
    if g is None or not g.valid or not (g.input_scale > 0):
        return None
    qx, qy = float(wx) - g.view_x, (g.win_h - float(wy)) - g.view_y
    th = float(g.true_height)
    if g.retina_fix:
        vx, vy = 0.5 * qx - g.input_off_x, th - 0.5 * qy - 0.5 * g.input_off_y
    else:
        vx, vy = qx - g.input_off_x, th - qy - g.input_off_y
    return vx / g.input_scale, vy / g.input_scale


def game_bounds(g: Geometry | None) -> tuple[float, float, float, float] | None:
    """The view's extent in game units (x0, y0, x1, y1), None when unknown."""
    if g is None:
        return None
    a = window_to_game(g.view_x, g.win_h - g.view_y, g)
    b = window_to_game(g.view_x + g.view_w, g.win_h - (g.view_y + g.view_h), g)
    if a is None or b is None:
        return None
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


# ======================================================================================================================
# the snapshot
# ======================================================================================================================
@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    def __iter__(self) -> Iterator[float]:
        return iter((self.x, self.y, self.w, self.h))

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x <= self.x + self.w and self.y <= y <= self.y + self.h

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)


@dataclass(eq=False)
class Widget:
    """One widget (or a screen: ``kind == "screen"``). ``rect`` in game units (top-left origin, y down)."""

    path: tuple[str, ...]
    cls: str
    name: str = ""
    text: str = ""
    rect: Rect = field(default_factory=lambda: Rect(0.0, 0.0, 0.0, 0.0))
    visible: bool = True
    enabled: bool = True
    depth: int = 0
    extra: dict[str, Any] = field(default_factory=dict)
    kind: str = "widget"
    index: int = -1  # in Snapshot.widgets
    parent: int | None = None  # index of the parent widget (a root's parent is its screen widget)
    screen: str = ""  # class of the screen it belongs to
    pressed: bool = False
    touch: bool = False  # handles touches (IInput)
    button: bool = False
    children: list[int] = field(default_factory=list)

    @property
    def centre(self) -> tuple[float, float]:
        return self.rect.centre

    def under(self, other: "Widget") -> bool:
        """Is this widget inside ``other``'s subtree (path prefix, not itself)?"""
        p = other.path
        return len(self.path) > len(p) and self.path[:len(p)] == p

    def describe(self) -> dict[str, Any]:
        return {"path": list(self.path), "cls": self.cls, "name": self.name, "text": self.text,
                "rect": [round(v, 2) for v in self.rect], "visible": self.visible, "enabled": self.enabled,
                "kind": self.kind}


@dataclass(eq=False)
class Snapshot:
    """One frame's tree. ``widgets`` in tree order (a screen widget, then its widgets, then its child screens);
    ``screens`` = the drawn screen classes in tree order (every screen when none reads as drawn: ``drawn_known``)."""

    tick: int
    widgets: list[Widget]
    screens: tuple[str, ...] = ()
    all_screens: tuple[str, ...] = ()
    top: str | None = None
    wall_ns: int = 0
    geometry: Geometry | None = None
    flags: int = 0
    dropped: int = 0
    walk_ns: int = 0
    seq: int = 0
    drawn_known: bool = True
    source: str = ""

    @property
    def frame(self) -> int:
        return self.tick

    @property
    def truncated(self) -> bool:
        return bool(self.flags & SLOT_TRUNCATED)

    def top_screen(self) -> str | None:
        """The class of the top screen (the screen manager's last child)."""
        return self.top

    def screen_widgets(self) -> list[Widget]:
        return [w for w in self.widgets if w.kind == "screen"]

    def popups(self) -> list[Widget]:
        """The visible popup screen widgets (classes deriving from CPopupScreenBase), in tree order (topmost last)."""
        return [w for w in self.widgets if w.kind == "screen" and w.cls in POPUP_CLASSES and w.visible]

    def find(self, cls: str | None = None, name: str | None = None, text: str | None = None,
             pred: Callable[[Widget], bool] | None = None, *, visible: bool | None = None,
             under: Widget | None = None) -> list[Widget]:
        """Widgets matching every criterion given: ``cls`` equal, ``name`` / ``text`` regular expressions searched
        case-insensitively, ``pred``, ``visible``, inside ``under``'s subtree."""
        rn = re.compile(name, re.I) if name is not None else None
        rt = re.compile(text, re.I) if text is not None else None
        out = []
        for w in self.widgets:
            if cls is not None and w.cls != cls:
                continue
            if rn is not None and not rn.search(w.name):
                continue
            if rt is not None and not rt.search(w.text):
                continue
            if visible is not None and w.visible != visible:
                continue
            if under is not None and not w.under(under):
                continue
            if pred is not None and not pred(w):
                continue
            out.append(w)
        return out

    def first(self, *a: Any, **kw: Any) -> Widget | None:
        r = self.find(*a, **kw)
        return r[0] if r else None

    def subtree(self, w: Widget) -> list[Widget]:
        return [x for x in self.widgets if x.under(w)]

    def screen_widget(self, cls: str) -> Widget | None:
        return next((w for w in self.widgets if w.kind == "screen" and w.cls == cls), None)

    def to_window(self, x: float, y: float) -> tuple[float, float] | None:
        """Game units -> window points with this snapshot's geometry (:meth:`UITree.to_window` reads it fresh)."""
        return game_to_window(x, y, self.geometry)

    def describe(self) -> dict[str, Any]:
        return {"tick": self.tick, "top": self.top, "screens": list(self.screens),
                "widgets": [w.describe() for w in self.widgets], "dropped": self.dropped, "flags": self.flags}


# ---- the builder (shared by the segment, the trace and the fixtures) -------------------------------------------------
@dataclass
class _Scr:
    cls: str
    name: str
    drawn: bool
    top: bool
    depth: int
    parent: int | None
    extra: dict[str, Any]


@dataclass
class _Rec:
    parent: int | None  # record index
    screen: int
    cls: str
    name: str
    text: str
    rect: tuple[float, float, float, float]
    flags: int
    extra: dict[str, Any]


class _Labels:
    def __init__(self) -> None:
        self.seen: dict[tuple, int] = {}

    def label(self, parent_path: tuple[str, ...], base: str) -> tuple[str, ...]:
        k = (parent_path, base)
        n = self.seen.get(k, 0) + 1
        self.seen[k] = n
        return parent_path + ((base if n == 1 else f"{base}#{n}"),)


def _build(tick: int, screens: Sequence[_Scr], recs: Sequence[_Rec], *, geometry: Geometry | None = None,
           wall_ns: int = 0, flags: int = 0, dropped: int = 0, walk_ns: int = 0, seq: int = 0,
           source: str = "") -> Snapshot:
    bounds = game_bounds(geometry)
    labels = _Labels()
    widgets: list[Widget] = []
    by_screen: dict[int, list[int]] = {}
    for ri, r in enumerate(recs):
        by_screen.setdefault(r.screen, []).append(ri)
    # screens in tree order: a screen's records follow it, then its child screens (pre-order)
    kids: dict[int | None, list[int]] = {}
    for si, s in enumerate(screens):
        kids.setdefault(s.parent if s.parent is not None and 0 <= s.parent < len(screens) else None, []).append(si)
    order: list[int] = []

    def visit(si: int) -> None:
        order.append(si)
        for c in kids.get(si, []):
            visit(c)
    for si in kids.get(None, []):
        visit(si)
    seen_s = set(order)
    order.extend(si for si in range(len(screens)) if si not in seen_s)
    scr_widget: list[Widget] = [None] * len(screens)  # type: ignore[list-item]
    scr_vis: list[bool] = [False] * len(screens)
    rec_widget: dict[int, Widget] = {}
    for si in order:
        s = screens[si]
        par = scr_widget[s.parent] if s.parent is not None and 0 <= s.parent < len(screens) else None
        vis = s.drawn and (par is None or scr_vis[s.parent])  # type: ignore[index]
        scr_vis[si] = vis
        path = labels.label(par.path if par is not None else (), s.cls)
        sw = Widget(path=path, cls=s.cls, name=s.name, text="", visible=vis, enabled=True,
                    depth=(par.depth + 1) if par is not None else 0, extra=dict(s.extra), kind="screen",
                    index=len(widgets), parent=par.index if par is not None else None, screen=s.cls)
        if par is not None:
            par.children.append(sw.index)
        widgets.append(sw)
        scr_widget[si] = sw
        xs: list[tuple[float, float, float, float]] = []
        for ri in by_screen.get(si, []):
            r = recs[ri]
            pw = rec_widget.get(r.parent) if r.parent is not None else None
            base = pw if pw is not None else sw
            x, y, w, h = r.rect
            onscreen = True
            if bounds is not None:
                cx, cy = x + w / 2.0, y + h / 2.0
                onscreen = bounds[0] - 1 <= cx <= bounds[2] + 1 and bounds[1] - 1 <= cy <= bounds[3] + 1
            shown = bool(r.flags & F_SHOWN)
            ex = dict(r.extra)
            ex.setdefault("flags", r.flags)
            ex.setdefault("shown", bool(r.flags & F_VISIBLE))
            ex["onscreen"] = onscreen
            label = r.name or r.cls
            wd = Widget(path=labels.label(base.path, label), cls=r.cls, name=r.name, text=r.text,
                        rect=Rect(float(x), float(y), float(w), float(h)), visible=shown and onscreen and vis,
                        enabled=bool(r.flags & F_ENABLED), depth=base.depth + 1, extra=ex, kind="widget",
                        index=len(widgets), parent=base.index, screen=s.cls, pressed=bool(r.flags & F_PRESSED),
                        touch=bool(r.flags & F_TOUCH), button=bool(r.flags & F_BUTTON))
            base.children.append(wd.index)
            widgets.append(wd)
            rec_widget[ri] = wd
            if wd.visible and w > 0 and h > 0:
                xs.append((x, y, x + w, y + h))
        if xs:
            x0, y0 = min(a[0] for a in xs), min(a[1] for a in xs)
            x1, y1 = max(a[2] for a in xs), max(a[3] for a in xs)
            sw.rect = Rect(x0, y0, x1 - x0, y1 - y0)
    drawn = tuple(screens[si].cls for si in order if screens[si].drawn)
    alls = tuple(screens[si].cls for si in order)
    top = next((s.cls for s in screens if s.top), None)
    return Snapshot(tick=int(tick), widgets=widgets, screens=drawn or alls, all_screens=alls, top=top,
                    wall_ns=int(wall_ns), geometry=geometry, flags=int(flags), dropped=int(dropped),
                    walk_ns=int(walk_ns), seq=int(seq), drawn_known=bool(drawn), source=source)


# ---- raw records -> builder input ----------------------------------------------------------------------------------
@dataclass
class Names:
    """Optional flag -> name resolvers (``bloonsim.trace.view.Names`` has ``tower`` / ``power``)."""

    tower: Callable[[int], str] | None = None
    power: Callable[[int], str] | None = None

    @staticmethod
    def of(obj: Any) -> "Names":
        if obj is None or isinstance(obj, Names):
            return obj or Names()
        return Names(getattr(obj, "tower", None), getattr(obj, "power", None))


def _resolve(fn: Callable[[int], str] | None, flag: int) -> str | None:
    if fn is None:
        return None
    try:
        s = str(fn(int(flag)))
    except Exception:  # noqa: BLE001 - an unknown flag is "no name"
        return None
    return None if not s or s.startswith("?") else s


def _rec_extra(xkind: int, extra: str, extra2: str, xval: int, obj: int, names: Names) -> dict[str, Any]:
    ex: dict[str, Any] = {"obj": obj}
    if xkind == X_TOWER_BUTTON:
        ex["icon"] = extra2
        ex["tower_flag"] = xval
        ex["empty"] = xval == 0
        t = tower_of_icon(extra2) if xval else None
        if t is None and xval:
            t = _resolve(names.tower, xval)
        if t:
            ex["tower"] = t
            ex["tower_type"] = t
    elif xkind == X_SHOP_CARD:
        ex["tower"] = extra
        ex["tower_type"] = extra
        ex["icon"] = extra2
        ex["tower_flag"] = xval
    elif xkind == X_BLOON_BUTTON:
        ex["bloon_flag"] = xval
        if xval in _BLOON_BY_FLAG:
            ex["bloon"] = _BLOON_BY_FLAG[xval]
    elif xkind == X_TOGGLE:
        ex["on"] = bool(xval & 1)
        ex["locked"] = bool(xval & 2)
    elif xkind == X_INCOME_BOOST:
        cost, boost = xval & 0xFFFFFFFF, xval >> 32
        ex["cost"], ex["boost"] = cost, boost
        i = boost_index(cost, boost)
        if i is not None:
            ex["index"] = i
    elif xkind == X_POWER:
        ex["power_flag"] = xval
        p = _resolve(names.power, xval)
        if p:
            ex["power"] = p
    return ex


def _decode(meta: tuple, geom: Geometry | None, scr_buf: bytes, rec_buf: bytes, classes: Sequence[str],
            names: Names, *, source: str, seq: int = 0) -> Snapshot:
    frame, wall_ns, n_recs, n_screens, top_i, flags, walk_ns, dropped = meta

    def cname(i: int) -> str:
        return demangle(classes[i]) if 0 <= i < len(classes) and classes[i] else f"?class{i}"
    screens: list[_Scr] = []
    for i in range(n_screens):
        (_ptr, cls, depth, sflags, _state, _raw, _fade, _first, _nrec, _nroot, parent, name, xval, xid,
         xkind) = SCREEN.unpack_from(scr_buf, i * SCREEN.size)
        ex: dict[str, Any] = {"obj": _ptr, "state": _state, "screen_flags": sflags}
        if xkind == X_TOWER_PANEL and (xid or xval):
            ex["tower_id"] = xid
            ex["tower_flag"] = xval
            t = _resolve(names.tower, xval)
            if t:
                ex["tower_type"] = t
        screens.append(_Scr(cls=cname(cls), name=_cstr(name), drawn=bool(sflags & S_DRAWN),
                            top=bool(sflags & S_TOP) or i == top_i, depth=depth,
                            parent=None if parent == NO_PARENT else int(parent), extra=ex))
    recs: list[_Rec] = []
    for i in range(n_recs):
        (parent, _depth, screen, cls, rflags, x, y, w, h, _ox, _oy, obj, _nch, _ax, _ay, _bf, _bp, _bs2, _sr,
         _lw, _lh, _sx, _sy, name, text, extra, extra2, xval, xkind) = REC.unpack_from(rec_buf, i * REC.size)
        recs.append(_Rec(parent=None if parent == NO_PARENT else int(parent), screen=int(screen), cls=cname(cls),
                         name=_cstr(name), text=_cstr(text), rect=(x, y, w, h), flags=rflags,
                         extra=_rec_extra(xkind, _cstr(extra), _cstr(extra2), xval, obj, names)))
    return _build(frame, screens, recs, geometry=geom, wall_ns=wall_ns, flags=flags, dropped=dropped,
                  walk_ns=walk_ns, seq=seq, source=source)


# ======================================================================================================================
# the live segment
# ======================================================================================================================
class UITree:
    """Read-only view of the recorder's ``/btdb_ui`` segment (or any buffer of its layout: tests, a saved copy).

    :meth:`snapshot` returns the newest consistent snapshot (seqlock per slot), the same object again while no new
    frame was published, None before the first frame / while the segment is not there. :meth:`to_window` maps game
    units to window points with the geometry as of the call."""

    def __init__(self, buf: Any, *, owner: Any = None, names: Any = None, source: str = "segment") -> None:
        self.buf = buf
        self._owner = owner
        self.names = Names.of(names)
        self.source = source
        self._classes: list[str] = []
        self._last: Snapshot | None = None
        self._last_ws = 0

    @classmethod
    def attach(cls, name: str = SEGMENT_NAME, *, names: Any = None) -> "UITree":
        """Map the live segment (FileNotFoundError when the recorder is not running with the UI tree)."""
        from bloonsim.btv.memscreen import _shm_open

        fd = _shm_open(name, os.O_RDONLY)
        try:
            size = os.fstat(fd).st_size
            if size < SEG_BYTES:
                raise ValueError(f"/{name}: {size} bytes, the layout needs {SEG_BYTES} (another recorder build?)")
            m = mmap.mmap(fd, SEG_BYTES, prot=mmap.PROT_READ)
        finally:
            os.close(fd)
        return cls(m, owner=m, names=names, source=f"/{name}")

    @classmethod
    def from_buffer(cls, buf: Any, *, names: Any = None) -> "UITree":
        return cls(buf, names=names, source="buffer")

    @classmethod
    def from_file(cls, path: str | Path, *, names: Any = None) -> "UITree":
        return cls(Path(path).read_bytes(), names=names, source=str(path))

    def close(self) -> None:
        if self._owner is not None and not self._owner.closed:
            self._owner.close()

    def __enter__(self) -> "UITree":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- header / geometry ----
    def ready(self) -> bool:
        return len(self.buf) >= SEG_BYTES and bytes(self.buf[0:8]) == MAGIC

    def header(self) -> dict[str, Any] | None:
        if not self.ready():
            return None
        (magic, version, size, n_slots, slot_bytes, max_recs, rec_size, max_screens, screen_size, max_classes,
         class_size, write_seq, frames, frame_wall_ns, flags, n_classes, classes_off, slots_off, walk_max, walk_last,
         walks) = SEG_HDR.unpack_from(self.buf, 0)
        return {"magic": magic, "version": version, "size": size, "n_slots": n_slots, "slot_bytes": slot_bytes,
                "max_recs": max_recs, "rec_size": rec_size, "max_screens": max_screens, "screen_size": screen_size,
                "max_classes": max_classes, "class_size": class_size, "write_seq": write_seq, "frames": frames,
                "frame_wall_ns": frame_wall_ns, "flags": flags, "n_classes": n_classes, "classes_off": classes_off,
                "slots_off": slots_off, "walk_ns_max": walk_max, "walk_ns_last": walk_last, "walks": walks}

    def _check_layout(self, h: Mapping[str, Any]) -> None:
        want = {"version": VERSION, "n_slots": N_SLOTS, "slot_bytes": SLOT_BYTES, "rec_size": REC.size,
                "screen_size": SCREEN.size, "max_recs": MAX_RECS, "max_screens": MAX_SCREENS,
                "classes_off": CLASSES_OFF, "slots_off": SLOTS_OFF, "class_size": CLASS_LEN}
        bad = {k: (h[k], v) for k, v in want.items() if h[k] != v}
        if bad:
            raise ValueError(f"btdb_ui layout mismatch (segment, expected): {bad}")

    def geometry(self, retries: int = 20) -> Geometry | None:
        if not self.ready():
            return None
        for _ in range(max(1, retries)):
            s1 = struct.unpack_from("<Q", self.buf, GEOM_OFF)[0]
            if s1 & 1:
                continue
            raw = bytes(self.buf[GEOM_OFF:GEOM_OFF + GEOM.size])
            s2 = struct.unpack_from("<Q", self.buf, GEOM_OFF)[0]
            if s1 == s2:
                return Geometry.unpack(raw)
        return None

    def to_window(self, x: float, y: float) -> tuple[float, float] | None:
        """Game units -> window points (top-left of the window frame) with the geometry as of now; None when the
        window geometry is unknown."""
        return game_to_window(x, y, self.geometry())

    def _class_table(self, n: int) -> list[str]:
        n = min(int(n), MAX_CLASSES)
        while len(self._classes) < n:
            i = len(self._classes)
            off = CLASSES_OFF + i * CLASS_LEN
            self._classes.append(_cstr(bytes(self.buf[off:off + CLASS_LEN])))
        return self._classes

    # ---- snapshots ----
    def snapshot(self, retries: int = 50) -> Snapshot | None:
        h = self.header()
        if h is None:
            return None
        self._check_layout(h)
        for _ in range(max(1, retries)):
            ws = struct.unpack_from("<Q", self.buf, 48)[0]
            if ws == 0:
                return None
            if ws == self._last_ws and self._last is not None:
                return self._last
            k = ws - 1
            base = SLOTS_OFF + (k % N_SLOTS) * SLOT_BYTES
            s1 = struct.unpack_from("<Q", self.buf, base)[0]
            if s1 != 2 * k + 2:
                continue  # the writer lapped this slot (or is in it): read the newer one
            shdr = bytes(self.buf[base:base + SLOT_HDR.size])
            (_seq, frame, wall_ns, n_recs, n_screens, flags, walk_ns, _n_roots, top, dropped, n_classes,
             _res) = SLOT_HDR.unpack(shdr)
            n_recs, n_screens = min(n_recs, MAX_RECS), min(n_screens, MAX_SCREENS)
            scr = bytes(self.buf[base + SCREENS_OFF:base + SCREENS_OFF + n_screens * SCREEN.size])
            recs = bytes(self.buf[base + RECS_OFF:base + RECS_OFF + n_recs * REC.size])
            s2 = struct.unpack_from("<Q", self.buf, base)[0]
            if s2 != s1:
                continue
            n_cls = max(n_classes, struct.unpack_from("<I", self.buf, 76)[0])
            snap = _decode((frame, wall_ns, n_recs, n_screens, top, flags, walk_ns, dropped), self.geometry(), scr,
                           recs, self._class_table(n_cls), self.names, source=self.source, seq=ws)
            self._last, self._last_ws = snap, ws
            return snap
        return None

    def wait(self, pred: Callable[[Snapshot], bool], timeout: float = 5.0, poll: float = 0.05) -> Snapshot | None:
        """The first snapshot for which ``pred`` holds within ``timeout`` s (None)."""
        end = time.monotonic() + float(timeout)
        while True:
            s = self.snapshot()
            if s is not None and pred(s):
                return s
            if time.monotonic() >= end:
                return None
            time.sleep(poll)

    def stats(self) -> dict[str, Any] | None:
        """Heartbeat and cost: frames seen, walks, the last / max walk in µs, the header flags."""
        h = self.header()
        if h is None:
            return None
        return {"frames": h["frames"], "walks": h["walks"], "snapshots": h["write_seq"],
                "walk_us_last": h["walk_ns_last"] / 1000.0, "walk_us_max": h["walk_ns_max"] / 1000.0,
                "active": bool(h["flags"] & HDR_ACTIVE), "dormant": bool(h["flags"] & HDR_DORMANT),
                "classes": h["n_classes"], "classes_full": bool(h["flags"] & HDR_CLASSES_FULL)}


# ======================================================================================================================
# the trace (R_UICLASS / R_UI records of a .btrace)
# ======================================================================================================================
def iter_trace_snapshots(path: str | Path, *, names: Any = None) -> Iterator[Snapshot]:
    """Every UI snapshot a trace file holds, in order (the recorder writes one when the tree changed: structure /
    names / texts / flags at most every 100 ms, rects alone at most every 1 s). ``names`` defaults to the trace's own
    type tables (tower / power names)."""
    from bloonsim.trace.reader import iter_raw_records, read_header

    if names is None:
        try:
            from bloonsim.trace.reader import Trace
            from bloonsim.trace.view import Names as ViewNames

            names = ViewNames.of_trace(Trace(path))
        except Exception:  # noqa: BLE001 - names are optional
            names = None
    nm = Names.of(names)
    classes: list[str] = []
    with Path(path).open("rb") as fh:
        read_header(fh)
        for t, payload in iter_raw_records(fh):
            if t == R_UICLASS:
                i, n = struct.unpack_from("<HH", payload, 0)
                while len(classes) <= i:
                    classes.append("")
                classes[i] = payload[4:4 + n].decode("utf-8", "replace")
            elif t == R_UI:
                meta = UI_META.unpack_from(payload, 0)
                n_recs, n_screens = meta[2], meta[3]
                off = UI_META.size
                geom = Geometry.unpack(payload, off)
                off += GEOM.size
                need = off + n_screens * SCREEN.size + n_recs * REC.size
                if len(payload) < need:
                    continue  # a damaged record
                scr = payload[off:off + n_screens * SCREEN.size]
                off += n_screens * SCREEN.size
                recs = payload[off:off + n_recs * REC.size]
                yield _decode(meta, geom, scr, recs, classes, nm, source=str(path))


class TraceUITree:
    """A trace's UI snapshots as a tree source: :meth:`snapshot` returns the snapshot at the cursor (:meth:`seek`,
    :meth:`at_wall`), :meth:`to_window` maps with that snapshot's geometry."""

    def __init__(self, path: str | Path, *, names: Any = None) -> None:
        self.path = Path(path)
        self.snapshots: list[Snapshot] = list(iter_trace_snapshots(path, names=names))
        self.cursor = len(self.snapshots) - 1

    def __len__(self) -> int:
        return len(self.snapshots)

    def seek(self, i: int) -> Snapshot | None:
        self.cursor = max(-1, min(int(i), len(self.snapshots) - 1))
        return self.snapshot()

    def at_wall(self, wall_ns: int) -> Snapshot | None:
        """The last snapshot taken at or before ``wall_ns`` (the recorder's uptime clock)."""
        best = -1
        for i, s in enumerate(self.snapshots):
            if s.wall_ns <= wall_ns:
                best = i
        return self.seek(best) if best >= 0 else None

    def snapshot(self) -> Snapshot | None:
        return self.snapshots[self.cursor] if 0 <= self.cursor < len(self.snapshots) else None

    def to_window(self, x: float, y: float) -> tuple[float, float] | None:
        s = self.snapshot()
        return game_to_window(x, y, s.geometry if s is not None else None)


# ======================================================================================================================
# fixtures (tests/live/fixtures/ui/*.json)
# ======================================================================================================================
def snapshot_from_json(d: Mapping[str, Any], *, geometry: Geometry | None = None, source: str = "") -> Snapshot:
    """One snapshot from the fixture shape. Nested (``screens``: each ``{cls, name, drawn, top, extra, widgets:
    [{cls, name, text, rect: [x, y, w, h], visible, enabled, pressed, extra, children: [...]}], children: [screens]}``)
    builds the same paths as the live tree; flat (``widgets``: ``{path, cls, name, text, rect, visible, enabled,
    extra, kind}``, the A2 / A3 test shape) is taken as given."""
    g = geometry
    if d.get("geometry"):
        g = Geometry.from_json(d["geometry"])
    if "screens" in d and d["screens"] and isinstance(d["screens"][0], Mapping):
        screens: list[_Scr] = []
        recs: list[_Rec] = []

        def add_widgets(items: Iterable[Mapping[str, Any]], si: int, parent: int | None, shown: bool = True) -> None:
            for w in items:
                fl = F_ENABLED if w.get("enabled", True) else 0
                own = bool(w.get("visible", True))
                if own:
                    fl |= F_VISIBLE
                if own and shown:  # like the walker: shown = own flag and every ancestor's
                    fl |= F_SHOWN
                if w.get("pressed"):
                    fl |= F_PRESSED
                if w.get("button", bool(w.get("name"))):
                    fl |= F_BUTTON | F_TOUCH
                if w.get("text"):
                    fl |= F_TEXT
                r = w.get("rect") or [0, 0, 0, 0]
                recs.append(_Rec(parent=parent, screen=si, cls=str(w.get("cls") or "CSprite"),
                                 name=str(w.get("name") or ""), text=str(w.get("text") or ""),
                                 rect=(float(r[0]), float(r[1]), float(r[2]), float(r[3])), flags=fl,
                                 extra=dict(w.get("extra") or {})))
                add_widgets(w.get("children") or (), si, len(recs) - 1, own and shown)

        def add_screen(s: Mapping[str, Any], parent: int | None, depth: int) -> None:
            si = len(screens)
            screens.append(_Scr(cls=str(s["cls"]), name=str(s.get("name") or ""), drawn=bool(s.get("drawn", True)),
                                top=bool(s.get("top", False)), depth=depth, parent=parent,
                                extra=dict(s.get("extra") or {})))
            add_widgets(s.get("widgets") or (), si, None)
            for c in s.get("children") or ():
                add_screen(c, si, depth + 1)
        for s in d["screens"]:
            add_screen(s, None, 0)
        if not any(s.top for s in screens):
            tops = [s for s in screens if s.depth == 0]
            if tops:
                tops[-1].top = True
        return _build(int(d.get("tick", 0)), screens, recs, geometry=g, source=source)
    widgets: list[Widget] = []
    for i, w in enumerate(d.get("widgets") or ()):
        r = w.get("rect") or [0, 0, 0, 0]
        widgets.append(Widget(path=tuple(w.get("path") or (w.get("name") or w.get("cls"),)), cls=str(w.get("cls", "")),
                              name=str(w.get("name") or ""), text=str(w.get("text") or ""),
                              rect=Rect(float(r[0]), float(r[1]), float(r[2]), float(r[3])),
                              visible=bool(w.get("visible", True)), enabled=bool(w.get("enabled", True)),
                              depth=int(w.get("depth", len(w.get("path") or ()) - 1)), extra=dict(w.get("extra") or {}),
                              kind=str(w.get("kind") or "widget"), index=i))
    stack = tuple(d.get("stack") or d.get("screens") or [w.cls for w in widgets if w.kind == "screen"])
    return Snapshot(tick=int(d.get("tick", 0)), widgets=widgets, screens=stack, all_screens=stack,
                    top=d.get("top") or (stack[0] if stack else None), geometry=g, source=source)


class FakeUITree:
    """A tree source over JSON fixtures: ``FakeUITree.load(path)`` (a file with ``snapshots: [...]`` or one
    snapshot), :meth:`snapshot` the current one (:meth:`advance` / :meth:`seek` / :meth:`set`), ``to_window`` with
    the fixture's geometry (default: the 512 x 384 game in a 1024 x 768 point view, input scale 2, a 1024 x 796 point
    window: 28 pt title bar).
    ``synthetic`` / ``notes`` come from the file (a fixture written by hand, not read from the game)."""

    DEFAULT_GEOMETRY = Geometry(input_scale=2.0, input_off_x=0.0, input_off_y=0.0, true_height=768, win_x=0.0,
                                win_y=0.0, win_w=1024.0, win_h=796.0, view_x=0.0, view_y=0.0, view_w=1024.0,
                                view_h=768.0, backing_scale=2.0, retina_fix=False)

    def __init__(self, snapshots: Sequence[Snapshot], *, geometry: Geometry | None = None, synthetic: bool = True,
                 notes: str = "", source: str = "") -> None:
        self.snapshots = list(snapshots)
        self.cursor = 0 if self.snapshots else -1
        self.geometry_ = geometry
        self.synthetic = synthetic
        self.notes = notes
        self.source = source

    @classmethod
    def from_json(cls, d: Mapping[str, Any], *, source: str = "") -> "FakeUITree":
        g = Geometry.from_json(d["geometry"]) if d.get("geometry") else cls.DEFAULT_GEOMETRY
        items = d.get("snapshots") if "snapshots" in d else [d]
        snaps = [snapshot_from_json(s, geometry=g, source=source) for s in items]
        return cls(snaps, geometry=g, synthetic=bool(d.get("synthetic", True)), notes=str(d.get("notes") or ""),
                   source=source)

    @classmethod
    def load(cls, path: str | Path) -> "FakeUITree":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf-8")), source=str(path))

    def snapshot(self) -> Snapshot | None:
        return self.snapshots[self.cursor] if 0 <= self.cursor < len(self.snapshots) else None

    def advance(self) -> Snapshot | None:
        if self.cursor < len(self.snapshots) - 1:
            self.cursor += 1
        return self.snapshot()

    def seek(self, i: int) -> Snapshot | None:
        self.cursor = max(-1, min(int(i), len(self.snapshots) - 1))
        return self.snapshot()

    def set(self, snap: Snapshot) -> None:
        self.snapshots.append(snap)
        self.cursor = len(self.snapshots) - 1

    def to_window(self, x: float, y: float) -> tuple[float, float] | None:
        return game_to_window(x, y, self.geometry_)
