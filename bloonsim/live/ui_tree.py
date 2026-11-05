"""The game's live UI widget tree: the recorder's ``/btdb_ui`` segment, the trace's R_UI2 records, JSON fixtures. [IO]

The enactment overhaul's A1. The recorder (``tools/trace/recorder.cpp`` + the walker ``tools/trace/ui_walk.h``) walks
the client's screen tree after every frame on the game thread (the DrawView hook) and publishes it here: every screen
of the CScreenManager (class, name, drawn state, the parent screen) and every widget under it (at most 2048 per frame,
popups walked first, the cap keeping buttons, then texts, then the rest; names cut at 47 bytes, texts too but up to 16
cut texts a frame come whole) with its parent,
depth, class, button name, text, world rect in game units, the flags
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

Layout 2 (ui-tree-2) adds, per widget: ``sprite`` (the CSprite's texture name), ``rgba`` (its vertex colour),
``upgrade_state`` (a tower-panel upgrade box: available / unaffordable / locked), ``disabled`` (a lobby card),
``availability`` / ``available`` (a shop card), ``locked`` (a send cell), ``grey`` (any of those, a disabled button,
or a greyed texture name: :attr:`Widget.grey`), ``text_len`` / ``text_whole`` (a cut text copied whole from the
long-text table: ``text`` is then the whole text); per screen widget: ``z``, ``popup`` (RTTI), ``cut`` (lost widgets
to the record cap), ``walk_order``; on ``CTowerPlacementScreen``: ``placement_valid`` (True / False / None),
``placement_rgba``, ``ghost_tower_id`` / ``ghost_tower_flag`` / ``ghost_tower_type`` / ``ghost_pos``; on
``CLobbyScreen``: ``lobby_module`` (the stage's class), ``lobby_state`` / ``lobby_phase`` / ``lobby_next``. And
:meth:`Snapshot.draw_order` / :meth:`Snapshot.top_at` / :meth:`Snapshot.covered_by` (z order: screens as the client
draws them, then the tree's draw order), :attr:`Snapshot.placement_valid`, :meth:`Snapshot.lobby_stage`,
:meth:`Snapshot.texts`, :attr:`Snapshot.truncated_screens`, and the window state on :class:`Geometry`
(``minimised`` / ``occluded`` / ``on_screen`` / ``key_window`` / ``app_active`` / ``overlay_active``: informational
only, :meth:`Geometry.window_notes`; :meth:`Geometry.usable` = the mapping is known and the window exists).

ui-walk-fix: the walker classifies from the RTTI base-class descriptors (``__dynamic_cast`` had dropped every
CSprite / CTextObject / button), a child it cannot prove is walked with ``F_UNCERTAIN``, and :attr:`Geometry.method`
says how the mapping was read (``GEOM_IVARS`` / ``GEOM_RESHAPE`` / ``GEOM_FRAMES``: frames only, no mapping). CLI:
``python -m bloonsim.live.ui_tree dump [--shm [NAME] | --file SEGMENT.bin | --record UI_RECORD.json] [--json OUT]
[--quiet]`` prints the header (a record: its screen / role), the geometry, the class table, the cut counts, the
per-glyph texts, per-class counts, the top screen's button-like widgets and the tree.

Layout 3 (ui-walk-text): a per-glyph text (CExplodedTextObject, e.g. the room cards' titles: the client makes one
CTextObject per letter, each wrapped in a CPoppingObject) is ONE widget whose ``text`` is the whole string (the
object's own CTextObject text, the source of its glyphs); its subtree is not walked (``F_FOLDED``, ``extra``:
``exploded``, ``folded`` = its descendants, ``glyphs``; :meth:`Snapshot.exploded_texts`). The record cap is 2048 and
keeps button-like widgets first, then texts and buttons' contents, then decoration; :attr:`Snapshot.cut` holds the
slot header's counts (:data:`CUT_KEYS`: walked, cut per class, the folded texts / nodes), :attr:`Snapshot.cut_buttons`.
Layout-2 real records (``btdb_ui_record/1`` written before) still decode (records are unchanged; ``cut`` is empty).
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
MAGIC = b"BTDBUI03"  # layout 3 (ui-walk-text): 2048 records, the 128-byte slot header with the cut counts
VERSION = 3
MAX_RECS = 2048
MAX_SCREENS = 24
MAX_CLASSES = 512
MAX_LONG = 16  # whole texts of cut text records per snapshot
LONG_LEN = 504  # bytes kept per long text (NUL included)
STR_LEN = 48  # name / text: 47 bytes + NUL
EXTRA_LEN = 32
CLASS_LEN = 64
HDR_BYTES = 4096
CLASSES_OFF = HDR_BYTES
SLOTS_OFF = CLASSES_OFF + MAX_CLASSES * CLASS_LEN  # 36864
N_SLOTS = 8

SEG_HDR = struct.Struct("<8s10I3Q6IQ24x")  # UiSegHdr up to the geometry (128 bytes)
GEOM = struct.Struct("<QQfffi9d6I")  # UiGeom (128 bytes, at 128)
GEOM_OFF = 128
SLOT_HDR = struct.Struct("<3Q10I8I32x")  # UiSlotHdr (128): layout 2's 64 bytes + the cut counts (CUT_KEYS) + pad
SCREEN = struct.Struct("<QHBBIIfHHHH32sQIBB2xffII")  # UiScreen (96)
REC = struct.Struct("<HBBHH6fQHBBBBBB4f48s48s32s32sQBBBxI32s")  # UiRec (272)
LONG = struct.Struct("<HHI504s")  # UiLongText (512)
UI_META = struct.Struct("<QQIIIIII")  # R_UI2 payload head (40)
SLOT_BYTES = (SLOT_HDR.size + MAX_SCREENS * SCREEN.size + MAX_RECS * REC.size + MAX_LONG * LONG.size
              + 4095) & ~4095  # 569344
SEG_BYTES = SLOTS_OFF + N_SLOTS * SLOT_BYTES  # 4591616
SCREENS_OFF = SLOT_HDR.size  # within a slot
RECS_OFF = SCREENS_OFF + MAX_SCREENS * SCREEN.size
LONG_OFF = RECS_OFF + MAX_RECS * REC.size
assert SEG_HDR.size == 128 and GEOM.size == 128 and SLOT_HDR.size == 128 and SCREEN.size == 96 and REC.size == 272
assert LONG.size == 512 and SLOT_BYTES == 569344 and SEG_BYTES == 4591616
#: the slot header's cut counts (UiSlotHdr.walked .. folded; R_UI2's trailer): ``walked`` records the walk produced,
#: the records the cap cut by class (``button`` / ``text`` / ``sprite`` / ``other``; ``unwalked``: never walked, the
#: walk scratch was full), ``folded_recs`` per-glyph texts published as one record and ``folded`` their descendants
CUT_KEYS = ("walked", "button", "text", "sprite", "other", "unwalked", "folded_recs", "folded")

#: trace record types (recorder.cpp; deliberately not in the trace schema: other readers skip them). R_UI (25) is
#: the layout-1 record (80-byte screens, 240-byte records) the recorder no longer writes: skipped.
R_UI = 25
R_UICLASS = 26
R_UI2 = 27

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
F_UNCERTAIN = 1 << 14  # walked although its positionable subobject was not proven (ui-walk-fix)
F_FOLDED = 1 << 15  # a per-glyph text (CExplodedTextObject): one record with the whole text, its subtree not walked
# screen flags
S_DRAWN = 1 << 0
S_NAME_CUT = 1 << 1
S_NO_BLOCK = 1 << 2
S_TOP = 1 << 3
S_POPUP = 1 << 4  # derives from CPopupScreenBase (RTTI)
S_CUT = 1 << 5  # lost widgets to the record cap
# record vflags (UiRec.vflags)
V_SPRITE = 1 << 0
V_COLOUR = 1 << 1
V_LONG = 1 << 2
V_SPRITE_CUT = 1 << 3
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
(X_NONE, X_TOWER_BUTTON, X_BLOON_BUTTON, X_SHOP_CARD, X_TOGGLE, X_INCOME_BOOST, X_POWER, X_TOWER_PANEL, X_PLACEMENT,
 X_LOBBY, X_EXPLODED_TEXT, X_ABILITY) = range(12)
PLACE_UNKNOWN, PLACE_OK, PLACE_BAD = 0, 1, 2
#: the ghost's CBaseTower +0x164 range indicator CRGBA (r in the low byte): update_tower_can_place / the ctor
RGBA_PLACE_OK, RGBA_PLACE_BAD, RGBA_NEVER_MOVED = 0x40000000, 0x400000FF, 0x80FFFFFF
# window state bits (UiGeom.win_state)
W_MINIATURIZED = 1 << 0
W_VISIBLE = 1 << 1
W_OCC_VISIBLE = 1 << 2
W_KEY = 1 << 3
W_MAIN = 1 << 4
W_APP_ACTIVE = 1 << 5
W_APP_HIDDEN = 1 << 6
W_ACTIVE_SPACE = 1 << 7
W_ON_SCREEN = 1 << 8
W_FULLY_ON_SCREEN = 1 << 9
W_READ = 1 << 31
OVERLAY_NONE, OVERLAY_INACTIVE, OVERLAY_ACTIVE = 0, 1, 2
# UiGeom.valid = the method (ui-walk-fix): the NSGLView ivars, the -[NSGLView reshape] formula, the frames only
GEOM_IVARS = 1
GEOM_RESHAPE = 2
GEOM_FRAMES = 3
GEOM_METHODS = {GEOM_IVARS: "ivars", GEOM_RESHAPE: "reshape formula", GEOM_FRAMES: "frames only"}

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
#: the placement ghost's screen (its validity: Snapshot.placement_valid)
PLACEMENT_CLASS = "CTowerPlacementScreen"
#: CTowerUpgradeButtons' box sprite per availability (its ctor loads in_game_hud upgrade_box_green / _red / _grey)
UPGRADE_BOX_STATES: dict[str, str] = {"upgrade_box_green": "available", "upgrade_box_red": "unaffordable",
                                      "upgrade_box_grey": "locked"}
#: the name tokens of the client's greyed-variant textures (the client greys by swapping the texture; derived_hud
#: sprites: shop cards / HUD buttons <icon>_greyed (round_button_greyed, ff_icon_greyed, ready_icon_greyed),
#: upgrade_box_grey, ready_button_disabled / button_tab_right_disabled, edit_deck_button_locked_*, the send cells'
#: bloon_padlock). Whole tokens only: a base texture tinted at run time such as upgrade_box_red_greyscale (the Tablet
#: upgrade button's own texture, ctor 0x1002e6429) or upgrade_box_greyscale is the button's normal look, not grey.
GREY_TOKENS: frozenset[str] = frozenset({"greyed", "grayed", "grey", "gray", "disabled", "locked", "inactive",
                                         "padlock"})
_TOKEN_SPLIT = re.compile(r"[^a-z]+")


def grey_sprite(name: str | None) -> bool:
    """A texture name that is a greyed / disabled / locked variant: one of its ``_``-separated tokens (letters only,
    case-insensitive) is in :data:`GREY_TOKENS`; ``greyscale`` never counts."""
    return any(t in GREY_TOKENS for t in _TOKEN_SPLIT.split(str(name or "").lower()))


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
    win_state: int = 0  # W_* bits (0: not read)
    overlay: int = OVERLAY_NONE  # the last Steam overlay callback (OVERLAY_*)
    overlay_events: int = 0
    method: int = GEOM_IVARS  # how the recorder got the input mapping (GEOM_*; GEOM_FRAMES: none, input_scale 0)

    @classmethod
    def unpack(cls, buf: Any, off: int = 0) -> "Geometry | None":
        (seq, wall, sc, ox, oy, th, wx, wy, ww, wh, vx, vy, vw, vh, bs, rf, wn, valid, ws, ov,
         ovn) = GEOM.unpack_from(buf, off)
        if seq & 1 or not valid:
            return None
        return cls(sc, ox, oy, th, wx, wy, ww, wh, vx, vy, vw, vh, bs, bool(rf), wn, bool(valid), wall, ws, ov, ovn,
                   int(valid))

    @property
    def method_name(self) -> str:
        return GEOM_METHODS.get(self.method, f"?{self.method}")

    # ---- the window's state (ui-tree-2; None while the bits were not read) ----
    def _bit(self, b: int) -> bool | None:
        return bool(self.win_state & b) if self.win_state & W_READ else None

    @property
    def minimised(self) -> bool | None:
        return self._bit(W_MINIATURIZED)

    @property
    def on_screen(self) -> bool | None:
        """The window frame meets a display (more than a 16 pt sliver)."""
        return self._bit(W_ON_SCREEN)

    @property
    def fully_on_screen(self) -> bool | None:
        return self._bit(W_FULLY_ON_SCREEN)

    @property
    def occluded(self) -> bool | None:
        """AppKit says no part of the window is visible (another Space, covered, minimised, off screen)."""
        v = self._bit(W_OCC_VISIBLE)
        return None if v is None else not v

    @property
    def key_window(self) -> bool | None:
        return self._bit(W_KEY)

    @property
    def app_active(self) -> bool | None:
        return self._bit(W_APP_ACTIVE)

    @property
    def app_hidden(self) -> bool | None:
        return self._bit(W_APP_HIDDEN)

    @property
    def on_active_space(self) -> bool | None:
        return self._bit(W_ACTIVE_SPACE)

    @property
    def overlay_active(self) -> bool | None:
        """The Steam overlay is open (None: no overlay callback seen since the recorder loaded)."""
        return None if self.overlay == OVERLAY_NONE else self.overlay == OVERLAY_ACTIVE

    def window_state(self) -> dict[str, Any]:
        return {"minimised": self.minimised, "visible": self._bit(W_VISIBLE), "occluded": self.occluded,
                "on_screen": self.on_screen, "fully_on_screen": self.fully_on_screen, "key": self.key_window,
                "main": self._bit(W_MAIN), "app_active": self.app_active, "app_hidden": self.app_hidden,
                "active_space": self.on_active_space, "overlay": self.overlay_active,
                "frame": (self.win_x, self.win_y, self.win_w, self.win_h), "input_scale": self.input_scale,
                "backing_scale": self.backing_scale}

    def unusable_reason(self) -> str | None:
        """Why no game point can be mapped to a window point, None when it can (see :meth:`usable`)."""
        if not self.valid:
            return "geometry not valid"
        if not (self.input_scale > 0):
            return f"no input mapping (method {self.method_name}, inputScale {self.input_scale})"
        if not (self.win_w > 0 and self.win_h > 0):
            return "no window frame"
        return None

    def usable(self) -> bool:
        """Clicks can land: the geometry is known (a method read the input mapping) and the window exists (a frame).

        ui-no-focus-hold: input goes through the in-process ring (InProcBackend), not OS events, so occlusion, the
        key / main window, app activity, the active Space, being off screen and the Steam overlay do not affect it
        (bench matches 1-2 played with the window hidden on another Space): those bits are informational only
        (:meth:`window_notes`). Minimised does not hold either: if the client stops drawing, the "no frame" rule
        handles the stall."""
        return self.unusable_reason() is None

    def window_notes(self) -> list[str]:
        """The informational window-state flags that are set now (``minimised``, ``occluded``, ``not key``, ...), for
        a log row when they change; never a reason to hold input."""
        out = []
        for name, v, bad in (("minimised", self.minimised, True), ("occluded", self.occluded, True),
                             ("off screen", self.on_screen, False), ("not key", self.key_window, False),
                             ("not main", self._bit(W_MAIN), False), ("app inactive", self.app_active, False),
                             ("app hidden", self.app_hidden, True), ("other space", self.on_active_space, False),
                             ("overlay", self.overlay_active, True)):
            if v is bad:
                out.append(name)
        return out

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
    screen_index: int = -1  # index of its screen widget in Snapshot.widgets (a screen widget: itself)

    @property
    def centre(self) -> tuple[float, float]:
        return self.rect.centre

    @property
    def grey(self) -> bool:
        """Greyed / disabled / locked / unavailable as the client shows it (``extra['grey']``; a disabled widget)."""
        return bool(self.extra.get("grey")) or not self.enabled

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
    long_dropped: int = 0  # cut texts the walker could not copy whole (more than MAX_LONG in the frame)
    #: layout 3: the slot header's cut counts (:data:`CUT_KEYS`; empty for layout-2 records / fixtures)
    cut: dict[str, int] = field(default_factory=dict)
    #: the walker's own bytes this snapshot was decoded from (segment slot / R_UI2 record: meta, geometry, screens,
    #: records, long texts, the class table): :func:`record_json` writes them as a real ui tree record
    raw: dict[str, Any] | None = field(default=None, repr=False)
    _draw: list[Widget] | None = field(default=None, repr=False)
    _srank: dict[int, int] = field(default_factory=dict, repr=False)

    @property
    def frame(self) -> int:
        return self.tick

    @property
    def truncated(self) -> bool:
        """The record cap was reached: some widgets are missing (the walker drops the bottom of the stack first:
        :attr:`truncated_screens` names the screens that lost widgets; popups are walked first)."""
        return bool(self.flags & SLOT_TRUNCATED)

    @property
    def truncated_screens(self) -> tuple[str, ...]:
        return tuple(w.cls for w in self.widgets if w.kind == "screen" and w.extra.get("cut"))

    @property
    def cut_buttons(self) -> int:
        """Button-like widgets the record cap cut (layout 3; the cap keeps buttons first, so 0 unless the buttons
        alone exceed it, or children were never walked: ``cut['unwalked']``)."""
        return int(self.cut.get("button", 0))

    def exploded_texts(self) -> list[Widget]:
        """The per-glyph texts (CExplodedTextObject: room card titles, ...), each one widget whose ``text`` is the
        whole string (``extra``: ``exploded``, ``folded`` descendants not walked, ``glyphs``)."""
        return [w for w in self.widgets if w.kind == "widget" and w.extra.get("exploded")]

    def top_screen(self) -> str | None:
        """The class of the top screen (the screen manager's last child)."""
        return self.top

    def screen_widgets(self) -> list[Widget]:
        return [w for w in self.widgets if w.kind == "screen"]

    def popups(self) -> list[Widget]:
        """The visible popup screen widgets (classes deriving from CPopupScreenBase: the static list or the walker's
        RTTI flag), in tree order (topmost last)."""
        return [w for w in self.widgets if w.kind == "screen" and w.visible
                and (w.cls in POPUP_CLASSES or w.extra.get("popup"))]

    # ---- ui-tree-2: draw order, hit test, placement ghost, lobby stage, window ----
    def draw_order(self) -> list[Widget]:
        """Every widget (not the screen widgets) in the client's draw order, bottom first. Screens as
        CBaseScreen::_DrawVector draws them: each screen's child screens in list order (sorted by z descending), the
        screen itself just before its first child with z < 0, else after all of them; a screen's widgets in their
        tree's pre-order (BaseDrawChildren's order). Several roots of one screen keep the walker's discovery order
        (the client's own Draw() may draw them in another order: the one approximation here)."""
        if self._draw is not None:
            return self._draw
        screens = [w for w in self.widgets if w.kind == "screen"]
        own: dict[int, list[Widget]] = {}
        loose: list[Widget] = []
        for w in self.widgets:
            if w.kind == "screen":
                continue
            if w.screen_index >= 0:
                own.setdefault(w.screen_index, []).append(w)
            else:
                loose.append(w)
        kids: dict[int | None, list[Widget]] = {}
        for s in screens:
            par = s.parent if s.parent is not None and self.widgets[s.parent].kind == "screen" else None
            kids.setdefault(par, []).append(s)
        out: list[Widget] = []
        rank: dict[int, int] = {}

        def emit(s: Widget) -> None:
            rank[s.index] = len(rank)
            out.extend(own.get(s.index, ()))

        def visit(s: Widget, depth: int = 0) -> None:
            drawn = False
            for c in (kids.get(s.index, ()) if depth < 32 else ()):
                if not drawn and float(c.extra.get("z", 0.0) or 0.0) < 0:
                    emit(s)
                    drawn = True
                visit(c, depth + 1)
            if not drawn:
                emit(s)
        for s in kids.get(None, ()):
            visit(s)
        out.extend(loose)  # flat fixtures: no screen membership, list order
        self._draw, self._srank = out, rank
        return out

    def screen_rank(self, w: Widget) -> int:
        """Where ``w``'s screen is drawn among the screens (0 = first, i.e. at the bottom); -1 unknown."""
        self.draw_order()
        return self._srank.get(w.screen_index if w.kind != "screen" else w.index, -1)

    def top_at(self, x: float, y: float, *, touch_only: bool = True) -> Widget | None:
        """The top-most shown widget whose rect holds the game point (x, y): the last one in :meth:`draw_order`
        (``touch_only``: touch targets only, i.e. IInput classes / buttons). None when nothing is there."""
        for w in reversed(self.draw_order()):
            if not w.visible or w.rect.w <= 0 or w.rect.h <= 0 or not w.rect.contains(x, y):
                continue
            if touch_only and not (w.touch or w.button):
                continue
            return w
        return None

    def covered_by(self, w: Widget, at: tuple[float, float] | None = None) -> Widget | None:
        """What would take a click on ``w`` (at its centre, or ``at``) instead of it: a drawn popup screen above w's
        screen that w is not inside (popups are modal), else the top-most touch target there when it is neither w,
        inside w, nor one of w's ancestors (a button's label is not covered by its button). None = free to click."""
        mine = self.screen_rank(w)
        for p in self.popups():
            if p is w or p.index == w.screen_index or w.under(p):
                continue
            if self.screen_rank(p) > mine >= 0:
                return p
        cx, cy = at if at is not None else w.centre
        top = self.top_at(cx, cy)
        if top is None or top is w or top.under(w) or w.under(top):
            return None
        return top

    def covered(self, w: Widget, at: tuple[float, float] | None = None) -> bool:
        return self.covered_by(w, at) is not None

    def placement(self) -> Widget | None:
        """The placement ghost's screen widget (CTowerPlacementScreen; extra: ``placement_valid``,
        ``ghost_tower_flag`` / ``ghost_tower_id`` / ``ghost_tower_type``, ``ghost_pos`` (field units),
        ``placement_rgba``), None when no tower is being placed."""
        cands = [w for w in self.widgets if w.kind == "screen" and w.cls == PLACEMENT_CLASS]
        return next((w for w in cands if w.visible), cands[0] if cands else None)

    @property
    def placement_valid(self) -> bool | None:
        """The client's own can-place verdict for the ghost where it stands now (cash and CMap::CanPlaceTower: mask,
        track, edge, other towers): True / False; None when no ghost is up or it has not been moved yet (the verdict
        is computed when the ghost follows the pointer: hover the point, wait a frame, read, then click)."""
        p = self.placement()
        return None if p is None else p.extra.get("placement_valid")

    def lobby_stage(self) -> str | None:
        """The lobby's current module class (``CLobbyModule_TowerSelect``, ``CLobbyModule_Loadout``,
        ``CLobbyModule_WaitForOpponent``, ...), None outside the lobby / unreadable."""
        lb = self.screen_widget("CLobbyScreen")
        return lb.extra.get("lobby_module") if lb is not None else None

    def texts(self, under: Widget | None = None, *, visible: bool | None = True) -> list[str]:
        """The non-empty texts (whole: long texts included) in tree order, optionally inside ``under``'s subtree."""
        return [w.text for w in self.widgets if w.kind == "widget" and w.text
                and (visible is None or w.visible == visible) and (under is None or w.under(under))]

    def window_state(self) -> dict[str, Any]:
        """The window / app / overlay state this snapshot's geometry carries (empty without a geometry)."""
        return self.geometry.window_state() if self.geometry is not None else {}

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
           source: str = "", long_dropped: int = 0, cut: Mapping[str, int] | None = None) -> Snapshot:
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
                    index=len(widgets), parent=par.index if par is not None else None, screen=s.cls,
                    screen_index=len(widgets))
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
                        touch=bool(r.flags & F_TOUCH), button=bool(r.flags & F_BUTTON), screen_index=sw.index)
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
                    walk_ns=int(walk_ns), seq=int(seq), drawn_known=bool(drawn), source=source,
                    long_dropped=int(long_dropped), cut={k: int(v) for k, v in (cut or {}).items()})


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


def _rec_extra(xkind: int, extra: str, extra2: str, xval: int, obj: int, names: Names, *, xstate: int = 0,
               vflags: int = 0, colour: int = 0, sprite: str = "", flags: int = 0) -> dict[str, Any]:
    ex: dict[str, Any] = {"obj": obj}
    grey = False
    if vflags & V_SPRITE:
        ex["sprite"] = sprite
        if vflags & V_COLOUR:
            ex["rgba"] = (colour & 0xFF, (colour >> 8) & 0xFF, (colour >> 16) & 0xFF, (colour >> 24) & 0xFF)
        if sprite in UPGRADE_BOX_STATES:
            ex["upgrade_state"] = UPGRADE_BOX_STATES[sprite]
    if xkind == X_TOWER_BUTTON:
        ex["icon"] = extra2
        ex["tower_flag"] = xval
        ex["empty"] = xval == 0
        ex["disabled"] = bool(xstate)
        grey |= bool(xstate)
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
        ex["availability"] = xstate  # CheckTowerAvailability: 0 available, else unaffordable / none left / locked
        ex["available"] = xstate == 0
        grey |= xstate != 0
    elif xkind == X_BLOON_BUTTON:
        ex["bloon_flag"] = xval
        ex["locked"] = bool(xstate)
        grey |= bool(xstate)
        if xval in _BLOON_BY_FLAG:
            ex["bloon"] = _BLOON_BY_FLAG[xval]
    elif xkind == X_TOGGLE:
        ex["on"] = bool(xval & 1)
        ex["locked"] = bool(xval & 2)
        grey |= bool(xval & 2)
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
    elif xkind == X_EXPLODED_TEXT:  # one record for the whole text; its holder / poppers / glyphs were not walked
        ex["exploded"] = True
        ex["folded"] = xval & 0xFFFFFFFF
        ex["glyphs"] = xval >> 32
    elif xkind == X_ABILITY:  # CAbilityButton: the +0x258 icon CSprite's name; +0x270 ready weapons count
        if extra2:
            ex["icon"] = extra2
        ex["ability_ready"] = bool(xstate)
        ex["ability_count"] = xval & 0xFFFFFFFF
        ex["ability_cooling"] = bool(xval >> 32)  # the CAbilityCooldownIcon (+0x260) is shown
    if (flags & F_BUTTON) and not (flags & F_ENABLED):
        grey = True
    if sprite and grey_sprite(sprite) and ((flags & (F_BUTTON | F_TOUCH)) or xkind):
        grey = True
    ex["grey"] = grey
    return ex


def _decode(meta: tuple, geom: Geometry | None, scr_buf: bytes, rec_buf: bytes, classes: Sequence[str],
            names: Names, *, source: str, seq: int = 0, long_buf: bytes = b"", n_long: int = 0,
            long_dropped: int = 0, cut: Mapping[str, int] | None = None) -> Snapshot:
    frame, wall_ns, n_recs, n_screens, top_i, flags, walk_ns, dropped = meta
    cut_counts = dict(cut or {})  # (``cut`` is reused below for a long text's cut bit)

    def cname(i: int) -> str:
        return demangle(classes[i]) if 0 <= i < len(classes) and classes[i] else f"?class{i}"
    screens: list[_Scr] = []
    for i in range(n_screens):
        (_ptr, cls, depth, sflags, _state, _raw, z, _first, _nrec, _nroot, parent, name, xval, xid, xkind, xstate,
         xf0, xf1, xaux, order) = SCREEN.unpack_from(scr_buf, i * SCREEN.size)
        ex: dict[str, Any] = {"obj": _ptr, "state": _state, "screen_flags": sflags, "z": z,
                              "popup": bool(sflags & S_POPUP), "cut": bool(sflags & S_CUT), "walk_order": order}
        if xkind == X_TOWER_PANEL and (xid or xval):
            ex["tower_id"] = xid
            ex["tower_flag"] = xval
            t = _resolve(names.tower, xval)
            if t:
                ex["tower_type"] = t
        elif xkind == X_PLACEMENT:
            # the ghost's own can-place verdict (CBaseTower +0x164: black = ok, red = refused, white = not moved)
            ex["placement_valid"] = {PLACE_OK: True, PLACE_BAD: False}.get(xstate)
            ex["placement_rgba"] = xaux
            if xid or xval:
                ex["ghost_tower_id"] = xid
                ex["ghost_tower_flag"] = xval
                ex["ghost_pos"] = (xf0, xf1)
                t = _resolve(names.tower, xval)
                if t:
                    ex["ghost_tower_type"] = t
        elif xkind == X_LOBBY:
            ex["lobby_module"] = cname(int(xval) - 1) if xval else None
            ex["lobby_state"] = xid
            ex["lobby_phase"] = xstate
            ex["lobby_next"] = xaux - (1 << 32) if xaux >= 1 << 31 else xaux
        screens.append(_Scr(cls=cname(cls), name=_cstr(name), drawn=bool(sflags & S_DRAWN),
                            top=bool(sflags & S_TOP) or i == top_i, depth=depth,
                            parent=None if parent == NO_PARENT else int(parent), extra=ex))
    longs: dict[int, tuple[str, int, bool]] = {}
    for i in range(min(int(n_long), MAX_LONG, len(long_buf) // LONG.size)):
        rec_i, ln, cut, txt = LONG.unpack_from(long_buf, i * LONG.size)
        longs[int(rec_i)] = (_cstr(txt), int(ln), bool(cut))
    recs: list[_Rec] = []
    for i in range(n_recs):
        (parent, _depth, screen, cls, rflags, x, y, w, h, _ox, _oy, obj, _nch, _ax, _ay, _bf, _bp, _bs2, _sr,
         _lw, _lh, _sx, _sy, name, text, extra, extra2, xval, xkind, xstate, vflags, colour,
         sprite) = REC.unpack_from(rec_buf, i * REC.size)
        ex = _rec_extra(xkind, _cstr(extra), _cstr(extra2), xval, obj, names, xstate=xstate, vflags=vflags,
                        colour=colour, sprite=_cstr(sprite), flags=rflags)
        txt = _cstr(text)
        if i in longs:
            txt, ln, cut = longs[i]
            ex["text_len"] = ln
            ex["text_whole"] = not cut
        recs.append(_Rec(parent=None if parent == NO_PARENT else int(parent), screen=int(screen), cls=cname(cls),
                         name=_cstr(name), text=txt, rect=(x, y, w, h), flags=rflags, extra=ex))
    return _build(frame, screens, recs, geometry=geom, wall_ns=wall_ns, flags=flags, dropped=dropped,
                  walk_ns=walk_ns, seq=seq, source=source, long_dropped=long_dropped, cut=cut_counts)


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
            magic = bytes(self.buf[0:8]) if len(self.buf) >= 8 else b""
            if magic.startswith(b"BTDBUI") and magic != MAGIC:  # an older / newer recorder build: never silent
                raise ValueError(f"btdb_ui layout mismatch (segment, expected): magic {magic!r} != {MAGIC!r}")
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
            (_seq, frame, wall_ns, n_recs, n_screens, flags, walk_ns, _n_roots, top, dropped, n_classes, n_long,
             long_dropped, *cut_vals) = SLOT_HDR.unpack(shdr)
            cut = dict(zip(CUT_KEYS, (int(v) for v in cut_vals)))
            n_recs, n_screens, n_long = min(n_recs, MAX_RECS), min(n_screens, MAX_SCREENS), min(n_long, MAX_LONG)
            scr = bytes(self.buf[base + SCREENS_OFF:base + SCREENS_OFF + n_screens * SCREEN.size])
            recs = bytes(self.buf[base + RECS_OFF:base + RECS_OFF + n_recs * REC.size])
            longs = bytes(self.buf[base + LONG_OFF:base + LONG_OFF + n_long * LONG.size])
            s2 = struct.unpack_from("<Q", self.buf, base)[0]
            if s2 != s1:
                continue
            n_cls = max(n_classes, struct.unpack_from("<I", self.buf, 76)[0])
            meta = (frame, wall_ns, n_recs, n_screens, top, flags, walk_ns, dropped)
            geom = self.geometry()
            classes = self._class_table(n_cls)
            snap = _decode(meta, geom, scr, recs, classes, self.names, source=self.source, seq=ws, long_buf=longs,
                           n_long=n_long, long_dropped=long_dropped, cut=cut)
            snap.raw = {"meta": list(meta), "geometry": geom.to_json() if geom is not None else None, "screens": scr,
                        "recs": recs, "longs": longs, "n_long": n_long, "long_dropped": long_dropped,
                        "classes": list(classes[:n_cls]), "seq": ws, "cut": dict(cut)}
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
# the trace (R_UICLASS / R_UI2 records of a .btrace)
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
            elif t == R_UI2:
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
                off += n_recs * REC.size
                n_long = struct.unpack_from("<I", payload, off)[0] if len(payload) >= off + 4 else 0
                longs = payload[off + 4:off + 4 + min(n_long, MAX_LONG) * LONG.size]
                # layout 3: u32 n_cut, then n_cut u32 cut counts (CUT_KEYS order) after the long texts
                off += 4 + n_long * LONG.size
                cut: dict[str, int] = {}
                if len(payload) >= off + 4:
                    n_cut = struct.unpack_from("<I", payload, off)[0]
                    vals = struct.unpack_from(f"<{min(n_cut, len(CUT_KEYS))}I", payload, off + 4) \
                        if len(payload) >= off + 4 + 4 * min(n_cut, len(CUT_KEYS)) else ()
                    cut = dict(zip(CUT_KEYS, (int(v) for v in vals)))
                snap = _decode(meta, geom, scr, recs, classes, nm, source=str(path), long_buf=longs, n_long=n_long,
                               cut=cut)
                snap.raw = {"meta": list(meta), "geometry": geom.to_json() if geom is not None else None,
                            "screens": bytes(scr), "recs": bytes(recs), "longs": bytes(longs), "n_long": n_long,
                            "long_dropped": 0, "classes": list(classes), "seq": 0}
                if cut:
                    snap.raw["cut"] = dict(cut)
                yield snap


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
# real ui tree records (the walker's own bytes, JSON: tests/live/fixtures/ui/real_*.json, <session>/ui/*.json)
# ======================================================================================================================
RECORD_FORMAT = "btdb_ui_record/1"


def widget_record(w: Widget) -> dict[str, Any]:
    """Every field of a widget as a JSON row (a human reads the record through these; the snapshot is rebuilt from
    the raw bytes)."""
    ex = {k: (list(v) if isinstance(v, tuple) else v) for k, v in w.extra.items()}
    return {"index": w.index, "kind": w.kind, "path": list(w.path), "cls": w.cls, "name": w.name, "text": w.text,
            "rect": [round(v, 2) for v in w.rect], "visible": w.visible, "enabled": w.enabled, "grey": w.grey,
            "touch": w.touch, "button": w.button, "pressed": w.pressed, "depth": w.depth, "screen": w.screen,
            "parent": w.parent, "extra": ex}


def record_json(snap: Snapshot, **info: Any) -> dict[str, Any]:
    """A real ui tree record of ``snap`` (it must come from the walker: :attr:`Snapshot.raw`): the raw slot bytes
    (base64), the decoded widget rows, ``real: true`` and ``info`` (session, why, ...). ``ValueError`` for a snapshot
    without raw bytes (a fixture built by hand is never written as a real record)."""
    import base64

    raw = snap.raw
    if not raw:
        raise ValueError("not a walker snapshot (no raw bytes): only trees read from the game are real records")
    b64 = {k: base64.b64encode(bytes(raw[k])).decode("ascii") for k in ("screens", "recs", "longs")}
    return {"format": RECORD_FORMAT, "real": True, **info, "tick": snap.tick, "top": snap.top,
            "screens": list(snap.screens), "all_screens": list(snap.all_screens), "flags": snap.flags,
            "dropped": snap.dropped, "source": snap.source,
            "raw": {"meta": list(raw["meta"]), "geometry": raw.get("geometry"), "n_long": int(raw.get("n_long", 0)),
                    "long_dropped": int(raw.get("long_dropped", 0)), "classes": list(raw["classes"]),
                    "seq": int(raw.get("seq", 0) or 0), **b64,
                    # layout 3: the slot header's cut counts (absent in a layout-2 record)
                    **({"cut": {k: int(v) for k, v in raw["cut"].items()}} if raw.get("cut") else {})},
            "widgets": [widget_record(w) for w in snap.widgets]}


def snapshot_from_record(d: Mapping[str, Any], *, names: Any = None, source: str = "") -> Snapshot:
    """The snapshot a real ui tree record holds, decoded from its raw bytes exactly as the live reader decodes the
    segment (``ValueError`` for a file that is not a real record)."""
    import base64

    if d.get("format") != RECORD_FORMAT or not d.get("real") or not isinstance(d.get("raw"), Mapping):
        raise ValueError("not a real ui tree record (format / real / raw)")
    raw = d["raw"]
    parts = {k: base64.b64decode(str(raw[k])) for k in ("screens", "recs", "longs")}
    g = Geometry.from_json(raw["geometry"]) if raw.get("geometry") else None
    meta = tuple(int(v) for v in raw["meta"])
    snap = _decode(meta, g, parts["screens"], parts["recs"], list(raw["classes"]), Names.of(names),
                   source=source or str(d.get("source") or ""), seq=int(raw.get("seq", 0) or 0),
                   long_buf=parts["longs"], n_long=int(raw.get("n_long", 0)),
                   long_dropped=int(raw.get("long_dropped", 0)), cut=raw.get("cut") or None)
    snap.raw = {**{k: v for k, v in raw.items() if k not in parts}, **parts, "meta": list(meta)}
    return snap


def load_record(path: str | Path, *, names: Any = None) -> Snapshot:
    """:func:`snapshot_from_record` of a JSON file."""
    return snapshot_from_record(json.loads(Path(path).read_text(encoding="utf-8")), names=names, source=str(path))


class RecordTree:
    """A tree source over real ui tree records (a sequence of snapshots: :meth:`advance` / :meth:`seek`), the same
    interface as :class:`FakeUITree`; ``to_window`` with the record's own geometry (None when the walker had none)."""

    synthetic = False

    def __init__(self, snapshots: Sequence[Snapshot]) -> None:
        self.snapshots = list(snapshots)
        self.cursor = 0 if self.snapshots else -1

    @classmethod
    def load(cls, *paths: str | Path) -> "RecordTree":
        return cls([load_record(p) for p in paths])

    def snapshot(self) -> Snapshot | None:
        return self.snapshots[self.cursor] if 0 <= self.cursor < len(self.snapshots) else None

    def advance(self) -> Snapshot | None:
        if self.cursor < len(self.snapshots) - 1:
            self.cursor += 1
        return self.snapshot()

    def seek(self, i: int) -> Snapshot | None:
        self.cursor = max(-1, min(int(i), len(self.snapshots) - 1))
        return self.snapshot()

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
                if w.get("touch"):
                    fl |= F_TOUCH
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
            ex = dict(s.get("extra") or {})
            for k in ("z", "popup", "cut"):  # the screen's z value, RTTI popup flag, record-cap cut (live fields)
                if k in s:
                    ex[k] = s[k]
            screens.append(_Scr(cls=str(s["cls"]), name=str(s.get("name") or ""), drawn=bool(s.get("drawn", True)),
                                top=bool(s.get("top", False)), depth=depth, parent=parent, extra=ex))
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


# ======================================================================================================================
# dump CLI: python -m bloonsim.live.ui_tree dump [--shm [NAME] | --file SEGMENT.bin] [--json OUT]
# ======================================================================================================================
BUTTON_LIKE = re.compile(r"(?i)button")


def flag_names(flags: int) -> list[str]:
    """The kF* bits of a record as names (``F_SHOWN`` -> ``shown``)."""
    names = [("visible", F_VISIBLE), ("shown", F_SHOWN), ("enabled", F_ENABLED), ("pressed", F_PRESSED),
             ("touch", F_TOUCH), ("button", F_BUTTON), ("text", F_TEXT), ("name_cut", F_NAME_CUT),
             ("text_cut", F_TEXT_CUT), ("stale", F_STALE), ("bad", F_BAD), ("children_cut", F_CHILDREN_CUT),
             ("held", F_HELD), ("embedded", F_EMBEDDED), ("uncertain", F_UNCERTAIN), ("folded", F_FOLDED)]
    return [n for n, b in names if flags & b]


def is_button_like(w: Widget) -> bool:
    """A widget a click could target: a CBaseButton, a touch handler, or a class named like a button."""
    return w.kind == "widget" and (w.button or w.touch or bool(BUTTON_LIKE.search(w.cls)))


def dump_dict(tree: UITree) -> dict[str, Any]:
    """The tree as one JSON-ready dict: header stats, geometry, the class table, screens, widgets, per-class counts."""
    h = tree.header()
    out: dict[str, Any] = {"source": tree.source, "header": None, "geometry": None, "classes": [], "snapshot": None}
    if h is None:
        return out
    out["header"] = {k: (v.decode("ascii", "replace") if isinstance(v, bytes) else v) for k, v in h.items()}
    g = tree.geometry()
    out["geometry"] = dict(g.to_json(), method_name=g.method_name) if g is not None else None
    out["classes"] = [demangle(c) for c in tree._class_table(h["n_classes"])]
    s = tree.snapshot()
    if s is None:
        return out
    out["snapshot"] = snapshot_dump(s, tree.to_window)
    return out


def record_dump_dict(path: str | Path) -> dict[str, Any]:
    """:func:`dump_dict` of a real ui tree record (``<session>/ui/*.json``): no segment header; the record's own
    geometry and class table."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    s = snapshot_from_record(d, source=str(path))
    g = s.geometry
    return {"source": str(path), "header": None, "record": {k: d.get(k) for k in ("screen", "role", "why", "key",
                                                                                   "settled", "session")},
            "geometry": dict(g.to_json(), method_name=g.method_name) if g is not None else None,
            "classes": [demangle(c) for c in (d.get("raw") or {}).get("classes", [])],
            "snapshot": snapshot_dump(s, s.to_window)}


def snapshot_dump(s: Snapshot, to_window: Callable[[float, float], Any] | None = None) -> dict[str, Any]:
    """One snapshot as a JSON-ready dict (the ``snapshot`` part of :func:`dump_dict`): widgets, per-class counts,
    the cut counts, the per-glyph texts, the top screen's button-like widgets."""
    per_cls: dict[str, dict[str, int]] = {}
    widgets = []
    for w in s.widgets:
        fl = int(w.extra.get("flags", 0)) if w.kind == "widget" else 0
        d = {"index": w.index, "kind": w.kind, "path": "/".join(w.path), "cls": w.cls, "name": w.name,
             "text": w.text, "sprite": w.extra.get("sprite", ""), "rect": [round(v, 2) for v in w.rect],
             "visible": w.visible, "enabled": w.enabled, "screen": w.screen, "parent": w.parent,
             "flags": fl, "flag_names": flag_names(fl), "obj": hex(int(w.extra.get("obj", 0) or 0))}
        if w.kind == "screen":
            d["screen_name"] = w.name
            d["drawn"] = w.visible
            d["z"] = w.extra.get("z")
            d["popup"] = w.extra.get("popup")
        else:
            c = per_cls.setdefault(w.cls, {"records": 0, "name": 0, "text": 0, "sprite": 0, "bad": 0,
                                           "uncertain": 0})
            c["records"] += 1
            c["name"] += bool(w.name)
            c["text"] += bool(w.text)
            c["sprite"] += bool(w.extra.get("sprite"))
            c["bad"] += bool(fl & F_BAD)
            c["uncertain"] += bool(fl & F_UNCERTAIN)
        widgets.append(d)
    top_buttons = [w for w in s.widgets if w.screen == s.top and is_button_like(w)]
    tw = to_window or (lambda x, y: None)
    return {"frame": s.frame, "seq": s.seq, "top": s.top, "screens": list(s.all_screens),
                       "drawn": list(s.screens), "flags": s.flags, "dropped": s.dropped, "walk_ns": s.walk_ns,
                       "cut": dict(s.cut), "truncated_screens": list(s.truncated_screens),
                       "exploded_texts": [{"path": "/".join(w.path), "text": w.text, "folded": w.extra.get("folded"),
                                           "glyphs": w.extra.get("glyphs"), "rect": [round(v, 2) for v in w.rect],
                                           "visible": w.visible} for w in s.exploded_texts()],
                       "n_widgets": sum(1 for w in s.widgets if w.kind == "widget"), "per_class": per_cls,
                       "top_buttons": [{"path": "/".join(w.path), "cls": w.cls, "name": w.name, "text": w.text,
                                        "sprite": w.extra.get("sprite", ""), "rect": [round(v, 2) for v in w.rect],
                                        "visible": w.visible, "enabled": w.enabled,
                                        "window": tw(*w.rect.centre)} for w in top_buttons],
                       "widgets": widgets}


def format_dump(d: Mapping[str, Any]) -> str:
    lines = [f"source {d['source']}"]
    h = d.get("header")
    rec = d.get("record")
    if not h and not rec:
        return "\n".join(lines + [f"no segment header (not {MAGIC.decode()})"])
    if h:
        lines.append(f"header: frames {h['frames']} walks {h['walks']} snapshots {h['write_seq']} classes "
                     f"{h['n_classes']} flags {h['flags']:#x} walk_us last {h['walk_ns_last'] / 1000:.1f} max "
                     f"{h['walk_ns_max'] / 1000:.1f}")
    else:
        lines.append("record: " + ", ".join(f"{k} {v!r}" for k, v in rec.items() if v is not None))
    g = d.get("geometry")
    lines.append("geometry: none" if not g else
                 "geometry ({method_name}): inputScale {input_scale:.4f} inputOffset ({input_off_x:.2f}, {input_off_y:.2f}) "
                 "trueHeight {true_height} window #{window_number} frame ({win_x:.1f}, {win_y:.1f}, {win_w:.1f}, "
                 "{win_h:.1f}) view ({view_x:.1f}, {view_y:.1f}, {view_w:.1f}, {view_h:.1f}) backing "
                 "{backing_scale:.1f} retina_fix {retina_fix}".format(**g))
    lines.append(f"classes ({len(d['classes'])}): " + ", ".join(d["classes"]))
    s = d.get("snapshot")
    if not s:
        return "\n".join(lines + ["no snapshot yet"])
    lines.append(f"snapshot frame {s['frame']} seq {s['seq']}: {s['n_widgets']} widgets, top {s['top']}, flags "
                 f"{s['flags']:#x} dropped {s['dropped']} walk {s['walk_ns'] / 1000:.1f} us")
    c = s.get("cut") or {}
    if c:
        lines.append(f"cut: walked {c.get('walked', 0)}, cut button {c.get('button', 0)} text {c.get('text', 0)} "
                     f"sprite {c.get('sprite', 0)} other {c.get('other', 0)} unwalked {c.get('unwalked', 0)}; "
                     f"folded {c.get('folded_recs', 0)} per-glyph texts ({c.get('folded', 0)} nodes not walked)"
                     + (f"; cut screens {', '.join(s['truncated_screens'])}" if s.get("truncated_screens") else ""))
    if s.get("exploded_texts"):
        lines.append("per-glyph texts (one widget each): " + ", ".join(
            f"{e['text']!r} ({e['glyphs']} glyphs)" for e in s["exploded_texts"]))
    lines.append("per class (records / name / text / sprite / bad / uncertain):")
    for c, v in sorted(s["per_class"].items(), key=lambda kv: -kv[1]["records"]):
        lines.append(f"  {c:32s} {v['records']:4d} {v['name']:4d} {v['text']:4d} {v['sprite']:4d} {v['bad']:4d} "
                     f"{v['uncertain']:4d}")
    lines.append(f"button-like widgets on the top screen ({len(s['top_buttons'])}):")
    for b in s["top_buttons"]:
        lines.append(f"  {b['path']}  cls={b['cls']} name={b['name']!r} text={b['text']!r} sprite={b['sprite']!r} "
                     f"rect={b['rect']} visible={b['visible']} window={b['window']}")
    lines.append("tree:")
    for w in s["widgets"]:
        ind = "  " * (w["path"].count("/") + 1)
        if w["kind"] == "screen":
            lines.append(f"{ind}[screen] {w['cls']} name={w['screen_name']!r} drawn={w['drawn']} z={w['z']} "
                         f"popup={w['popup']} rect={w['rect']} obj={w['obj']}")
        else:
            lines.append(f"{ind}{w['cls']} name={w['name']!r} text={w['text']!r} sprite={w['sprite']!r} "
                         f"rect={w['rect']} flags={w['flags']}[{','.join(w['flag_names'])}] obj={w['obj']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m bloonsim.live.ui_tree", description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    dp = sub.add_parser("dump", help="print the live or saved UI tree")
    src = dp.add_mutually_exclusive_group()
    src.add_argument("--shm", nargs="?", const=SEGMENT_NAME, default=None, metavar="NAME",
                     help=f"the live segment (default /{SEGMENT_NAME})")
    src.add_argument("--file", type=Path, help="a saved copy of the segment")
    src.add_argument("--record", type=Path, help="a real ui tree record (<session>/ui/<screen>.json)")
    dp.add_argument("--json", type=Path, help="also write the dump as JSON here")
    dp.add_argument("--quiet", action="store_true", help="summary only (no tree)")
    a = ap.parse_args(argv)
    if a.record:
        d = record_dump_dict(a.record)
    else:
        tree = UITree.from_file(a.file) if a.file else UITree.attach(a.shm or SEGMENT_NAME)
        try:
            d = dump_dict(tree)
        finally:
            tree.close()
    text = format_dump(d)
    if a.quiet:
        text = text.split("\ntree:", 1)[0]
    print(text)
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
        print(f"wrote {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
