"""The screen catalogue: every known screen / popup class of the client -> a role, its exits, what it blocks.  [pure]

The catalogue DATA is ``bloonsim/live/screens_spec.json`` over the minimal :data:`STARTER` (an entry with the same
``id`` replaces the starter's, a new ``id`` is added, ``"replace_starter": true`` drops the starter).

**Nothing is invented** (owner, 2026-11-04: "why are you inventing ANYTHING ... you have the game binary"). Every
widget the navigator may click is identified against the spec's ``derived`` table: the buttons the client's code
constructs, read from the binary (``game_data/bin/BTDB-Steam``) with their evidence (the constructor call, the name /
text / sprite / UILayout literals passed there, the handler's compare of the name). An exit states its MEANING
(``play``, ``training``, ``back``, ``no``, ...) and the derived rows that carry it; :meth:`Catalogue.rank` scores
every button-like widget actually present in the real tree (a button / touch target, visible, enabled, not grey)
by its name, its texts (own and its labels') and its sprites (own and its icons') against the screen's derived
rows, gives each widget the identity of the row it matches best (uniquely), and the exit's best widget is the one
clicked; the ranking is logged. A class's rows are its own, its RTTI bases' (the spec's ``screen_bases``) and its
hosted components'. The generic meanings (:data:`GENERIC_MEANINGS`: back / home / close / cancel / no / ok /
continue) resolve on EVERY screen (:meth:`Catalogue.generic_exits`): through the rows whose own literals end on the
word (:meth:`Catalogue.meaning_rows`), else through the live widget's name / text / sprite tokens
(:data:`MEANING_WORDS`). A button in the tree that is not clickable yet (not visible, no area, outside the view) is a
``pending`` candidate, never ignored. No key, no position, no guessed name: a meaning no widget matches is a stop
(navigator2).

Schema (JSON)::

    {
      "version": 1,
      "screens": [
        {"id": "lobby", "cls": "CLobbyScreen", "cls_pattern": null, "role": "lobby", "priority": 30,
         "requires": ["CMainMenuScreen"], "excludes": [], "decor": false,
         "exits": [{"to": "menu", "meaning": "quit", "derived": ["CLobbyModule_Loadout.Quit", ...], "why": "..."}],
         "timeout_s": 120, "stop": false, "hands_off": false, "notes": "...", "seen": ["e10_match3"]}
      ],
      "widgets": {"ready": [{"derived": "CLobbyModule_Loadout.Ready"}], ...,   # the goals' widget keys
                  "shop_card": [{"cls": "...", "name": "..."}]},              # enact_ui's (not yet derived)
      "derived": [{"id": "CMainMenuScreen.QuickPlay", "screen": "CMainMenuScreen", "type": "CFlashingButton",
                   "name": "QuickPlay", "text": "QUICK PLAY", "sprites": ["play_icon"], "evidence": {...}}, ...],
      "room_exclude": "club"
    }

A widget-key locator ``{"derived": id}`` expands to the row's identity (``name`` exact, ``name_prefix``, or an
unnamed row's class with an empty name; then its text exactly). A class not in the catalogue maps to ``unknown``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SPEC_PATH = Path(__file__).with_name("screens_spec.json")

ROLES: tuple[str, ...] = (
    "splash", "menu", "menu_sub", "select_play", "room_select", "training", "matchmaking", "lobby", "loading", "game",
    "end", "rematch_lobby", "popup_news", "popup_rules", "popup_disconnect", "popup_reward", "popup_generic",
    "unknown")
#: roles that cover the screen under them: input goes to them first (the navigator dismisses them in every goal)
POPUP_ROLES = frozenset({"popup_news", "popup_rules", "popup_disconnect", "popup_reward", "popup_generic"})
#: roles the navigator waits through (bounded by the screen's timeout)
TRANSIENT_ROLES = frozenset({"splash", "loading"})
#: the match itself: an unknown HUD child class there is logged, never recovered from (no Escape in a match)
MATCH_ROLES = frozenset({"game", "end"})
EXIT_TARGETS: tuple[str, ...] = ROLES + ("dismiss",)

SCREEN_CLASS_PATTERN = r"(Screen|Popup)(_[A-Za-z]+)?$"
#: the words that close a popup (owner, 2026-11-04: "a popup is closed only by a widget whose text/sprite says
#: Back/Close/No/Cancel/OK/Continue"); kept for the old field name only
RECOVERY_WORDS: tuple[str, ...] = ("back", "close", "no", "cancel", "ok", "continue")
#: a meaning -> the tokens a widget's name / text / sprite must hold to carry it when no derived row identifies it
#: (generic popups); a meaning not here needs a derived row
MEANING_WORDS: dict[str, frozenset[str]] = {
    "back": frozenset({"back"}),
    "home": frozenset({"home"}),
    "ok": frozenset({"ok", "okay", "continue"}),
    "continue": frozenset({"continue", "ok"}),
    "no": frozenset({"no", "cancel"}),
    "cancel": frozenset({"cancel"}),
    # "later": the binary's own dismiss name on offer popups (CClubJoinPopup / CStarterPackPopup / CEventInfoPopup)
    "close": frozenset({"close", "back", "no", "cancel", "ok", "continue", "later"}),
    # a popup that may be an offer: never its ok / continue (they may buy, watch, join)
    "close_offer": frozenset({"close", "back", "no", "cancel", "later"}),
}
#: the generic exit meanings every screen resolves (owner, 2026-11-04: "you have every possible button"): through the
#: screen's (and its RTTI bases') derived rows whose name / text / icon tokens say the word
#: (:meth:`Catalogue.meaning_rows`), else through the live widget's tokens. In the order a screen is left by them when
#: the catalogue gives it no exit toward the goal (navigator2's route fallback)
GENERIC_MEANINGS: tuple[str, ...] = ("back", "home", "close", "cancel", "no", "ok", "continue")
#: a generic meaning's words in preference order (after the meaning's own word): the tie-break of two buttons
WORD_ORDER: tuple[str, ...] = ("close", "back", "cancel", "no", "later", "home", "ok", "okay", "continue")
#: RTTI bases whose rows are helpers, not buttons of every screen (CBaseScreen::SetupButton / SetupColouredButton: the
#: caller's construction carries the name, and that caller's row is the identity)
HELPER_BASES = frozenset({"CBaseScreen"})
#: identity scores (Catalogue.rank): a derived row's name equal / prefix, its text equal (own or a label's), one of its
#: sprites (own or an icon's), its UILayout actors (each, at most 3); an identity needs MIN_IDENTITY and a unique best
SCORE_NAME, SCORE_PREFIX, SCORE_TEXT, SCORE_SPRITE, SCORE_LAYOUT, SCORE_TYPE = 100, 90, 60, 40, 10, 5
MIN_IDENTITY = 40
SCORE_WORD = 30  # a generic meaning word in the widget's tokens


# ======================================================================================================================
# widgets (duck-typed: bloonsim.live.ui_tree.Widget, or a test fake)
# ======================================================================================================================
def rect_xywh(r: Any) -> tuple[float, float, float, float]:
    """``Rect(x, y, w, h)`` or a 4-sequence -> floats (0s for None)."""
    if r is None:
        return 0.0, 0.0, 0.0, 0.0
    if hasattr(r, "x"):
        return float(r.x), float(r.y), float(r.w), float(r.h)
    x, y, w, h = r
    return float(x), float(y), float(w), float(h)


def centre(w: Any) -> tuple[float, float]:
    x, y, ww, hh = rect_xywh(getattr(w, "rect", None))
    return x + ww / 2.0, y + hh / 2.0


def clickable(w: Any) -> bool:
    """Visible, enabled and with an area."""
    _x, _y, ww, hh = rect_xywh(getattr(w, "rect", None))
    return bool(getattr(w, "visible", True)) and bool(getattr(w, "enabled", True)) and ww > 0 and hh > 0


def wkey(w: Any) -> tuple:
    """A widget's identity across snapshots (path, class, name)."""
    return (tuple(getattr(w, "path", ()) or ()), str(getattr(w, "cls", "") or ""), str(getattr(w, "name", "") or ""))


def describe(w: Any) -> dict[str, Any]:
    """A widget as a log record."""
    x, y, ww, hh = rect_xywh(getattr(w, "rect", None))
    return {"path": list(getattr(w, "path", ()) or ()), "cls": getattr(w, "cls", ""), "name": getattr(w, "name", ""),
            "text": getattr(w, "text", ""), "rect": [round(x, 1), round(y, 1), round(ww, 1), round(hh, 1)],
            "visible": bool(getattr(w, "visible", True)), "enabled": bool(getattr(w, "enabled", True))}


def tokens(s: str | None) -> list[str]:
    """Lower-case tokens of a name: ``btnBack`` -> btn, back; ``OKButton`` -> ok, button; ``x_close`` -> x, close."""
    return [t.lower() for t in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", str(s or ""))]


def norm_text(s: str | None) -> str:
    """Text for a whole-word comparison: lower case, letters / digits / spaces only (``BACK`` -> back, ``OK!`` -> ok,
    ``×`` / ``✕`` -> x)."""
    s = str(s or "").replace("×", "x").replace("✕", "x").replace("✖", "x")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", s.lower())).strip()


def word_match(w: Any, word: str) -> bool:
    """``word`` is a whole token of the widget's name or its whole text."""
    word = word.lower()
    return word in tokens(getattr(w, "name", "")) or norm_text(getattr(w, "text", "")) == word


def sprite_tokens(s: str | None) -> list[str]:
    """A texture / UILayout name's tokens: ``ingame_no_button`` -> ingame, no, button; ``play_icon`` -> play, icon."""
    return [t for part in re.split(r"[_\-./\s]+", str(s or "")) for t in tokens(part)]


def button_like(w: Any) -> bool:
    """A widget a click can be meant for: a button / touch target (ui_tree flags; a duck without the flags: its
    class ends in Button), visible, enabled, not grey, with an area; never a screen widget."""
    if getattr(w, "kind", "widget") == "screen" or not clickable(w):
        return False
    if hasattr(w, "button") or hasattr(w, "touch"):
        if not (getattr(w, "button", False) or getattr(w, "touch", False)):
            return False
    elif not str(getattr(w, "cls", "")).endswith("Button"):
        return False
    ex = getattr(w, "extra", None) or {}
    return not (ex.get("grey") or ex.get("available") is False or ex.get("locked") or ex.get("disabled"))


def button_kind(w: Any) -> bool:
    """A widget that IS a button / touch target, whatever its visibility (the tree has it: it is known). A screen
    widget never; a duck without the flags: its class ends in Button."""
    if getattr(w, "kind", "widget") == "screen":
        return False
    if hasattr(w, "button") or hasattr(w, "touch"):
        return bool(getattr(w, "button", False) or getattr(w, "touch", False))
    return str(getattr(w, "cls", "")).endswith("Button")


def view_bounds(snap: Any) -> tuple[float, float, float, float] | None:
    """The game view's extent in tree units (x0, y0, x1, y1) from the snapshot's published geometry, None unknown."""
    g = getattr(snap, "geometry", None)
    if g is None:
        return None
    try:
        from bloonsim.live.ui_tree import game_bounds

        return game_bounds(g)
    except Exception:  # noqa: BLE001 - a duck geometry: no bounds
        return None


def in_view(w: Any, bounds: tuple[float, float, float, float] | None, tol: float = 1.0) -> bool:
    """The widget's centre lies in the game view (``bounds``; unknown: true) and the walker did not mark it off
    screen (``extra.onscreen`` False: e.g. the main menu's buttons sliding in from beyond the left edge)."""
    if (getattr(w, "extra", None) or {}).get("onscreen") is False:
        return False
    if bounds is None:
        return True
    x, y = centre(w)
    return bounds[0] - tol <= x <= bounds[2] + tol and bounds[1] - tol <= y <= bounds[3] + tol


def pending_reason(w: Any, bounds: tuple[float, float, float, float] | None) -> str | None:
    """Why a button that exists in the tree cannot be clicked YET (None: it can, or it never will: greyed /
    disabled / locked are refusals, not waits): not visible, no area, off screen / outside the view."""
    if not button_kind(w):
        return None
    ex = getattr(w, "extra", None) or {}
    if ex.get("grey") or ex.get("available") is False or ex.get("locked") or ex.get("disabled") or \
            not getattr(w, "enabled", True):
        return None
    if not getattr(w, "visible", True):
        return "not visible yet"
    _x, _y, ww, hh = rect_xywh(getattr(w, "rect", None))
    if ww <= 0 or hh <= 0:
        return "no area yet"
    if not in_view(w, bounds):
        return "outside the view"
    return None


def row_tokens(row: "Derived") -> set[str]:
    """The word a derived row's own literals end on: its name's / name prefix's last token (``ConfirmNo`` -> no,
    ``SignIn_Back`` -> back, ``ReportPlayer_Cancel`` -> cancel; ``BackUpData`` -> data, not back) and its whole text
    (``BACK`` -> back). Never its UILayout compounds (a YES button's compound list holds ``ingame_ok_button``)."""
    out: set[str] = set()
    toks = tokens(row.name or row.name_prefix or "")
    if toks:
        out.add(toks[-1])
    if row.text:
        out.add(norm_text(row.text))
    return out


def labels_of(snap: Any, w: Any, depth: int = 3) -> tuple[list[str], list[str]]:
    """(texts, sprites) of a widget and its non-button descendants (its label CTextObject, its icon CSprite: the
    main menu's buttons carry both as children) down to ``depth`` levels."""
    texts = [str(getattr(w, "text", "") or "")]
    sprites = [str((getattr(w, "extra", None) or {}).get("sprite") or "")]
    ws = getattr(snap, "widgets", None) or ()
    p = tuple(getattr(w, "path", ()) or ())
    for x in ws:
        xp = tuple(getattr(x, "path", ()) or ())
        if x is w or len(xp) <= len(p) or len(xp) > len(p) + depth or xp[:len(p)] != p:
            continue
        if getattr(x, "button", False) or getattr(x, "kind", "widget") == "screen":
            continue
        texts.append(str(getattr(x, "text", "") or ""))
        sprites.append(str((getattr(x, "extra", None) or {}).get("sprite") or ""))
    return [t for t in texts if t], [s for s in sprites if s]


@dataclass(frozen=True)
class Derived:
    """One row of the spec's ``derived`` table: a button the client's code constructs (evidence: the binary)."""

    id: str
    screen: str
    type: str = ""
    name: str | None = None
    name_prefix: str | None = None
    #: a name the code builds at run time from data (``Room`` + the room's data name: ``RoomYellow``), as a regex
    #: over the whole name; the row's evidence says how it is built
    name_pattern: str | None = None
    text: str | None = None
    sprites: tuple[str, ...] = ()
    compounds: tuple[str, ...] = ()
    compound_sprites: tuple[str, ...] = ()
    host: str | None = None
    wrapper: bool = False
    opens: str | None = None
    evidence: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Derived":
        if not d.get("evidence"):
            raise ValueError(f"derived row {d.get('id')}: no evidence")
        if d.get("name_pattern"):
            re.compile(d["name_pattern"])
        return cls(id=str(d["id"]), screen=str(d["screen"]), type=str(d.get("type") or ""), name=d.get("name"),
                   name_prefix=d.get("name_prefix"), name_pattern=d.get("name_pattern"), text=d.get("text"),
                   sprites=tuple(d.get("sprites") or ()), compounds=tuple(d.get("compounds") or ()),
                   compound_sprites=tuple(d.get("compound_sprites") or ()), host=d.get("host"),
                   wrapper=bool(d.get("wrapper")), opens=d.get("opens"), evidence=dict(d.get("evidence") or {}))

    def on(self, cls: str | None) -> bool:
        return cls is not None and (self.screen == cls or self.host == cls)

    def locators(self) -> list["Locator"]:
        """The identity as locators (the goals' widget keys): name exact / prefix / pattern, or an unnamed row's
        class with an empty name; then the text exactly."""
        out: list[Locator] = []
        if self.name:
            out.append(Locator(name="^" + re.escape(self.name) + "$"))
        elif self.name_prefix:
            out.append(Locator(name="^" + re.escape(self.name_prefix)))
        elif self.name_pattern:
            out.append(Locator(name=self.name_pattern))
        elif self.type and not self.wrapper:
            out.append(Locator(cls="^" + re.escape(self.type) + "$", name="^$"))
        if self.text:
            out.append(Locator(text=r"^\s*" + re.escape(self.text) + r"\s*$"))
        return out


def identity_score(row: Derived, w: Any, texts: Sequence[str], sprites: Sequence[str],
                   common: frozenset[str] = frozenset()) -> tuple[int, list[str]]:
    """How strongly widget ``w`` (its ``texts`` / ``sprites`` with its labels') is the button of ``row``."""
    s, why = 0, []
    name = str(getattr(w, "name", "") or "")
    if row.name and name == row.name:
        s += SCORE_NAME
        why.append(f"name={row.name}")
    elif row.name_prefix and name.startswith(row.name_prefix):
        s += SCORE_PREFIX
        why.append(f"name^{row.name_prefix}")
    elif row.name_pattern and name and re.search(row.name_pattern, name):
        s += SCORE_PREFIX
        why.append(f"name~{row.name_pattern}")
    elif row.name is None and row.name_prefix is None and row.name_pattern is None and not name and row.type and \
            str(getattr(w, "cls", "")) == row.type and not row.wrapper:
        s += MIN_IDENTITY // 2  # an unnamed row: its class and no name (half an identity; sprites decide)
        why.append(f"unnamed {row.type}")
    if row.text and norm_text(row.text) in {norm_text(t) for t in texts}:
        s += SCORE_TEXT
        why.append(f"text={row.text}")
    sp = set(sprites)
    hit = [x for x in row.sprites if x in sp]
    if hit:
        s += SCORE_SPRITE
        why.append(f"sprite={hit[0]}")
    lay = [x for x in row.compound_sprites if x in sp and x not in common][:3]
    if lay:
        s += SCORE_LAYOUT * len(lay)
        why.append(f"layout={','.join(lay)}")
    if s and row.type and str(getattr(w, "cls", "")) == row.type:
        s += SCORE_TYPE
    return s, why


@dataclass
class Ranked:
    """One button-like widget of a :meth:`Catalogue.rank`: its identity (a derived row id, None), the score for the
    asked meaning, why."""

    widget: Any
    identity: str | None
    score: int
    why: list[str]
    pref: int = 0  # a generic meaning: its word's preference (WORD_ORDER), the tie-break of equal scores

    def record(self) -> dict[str, Any]:
        d = describe(self.widget)
        ex = getattr(self.widget, "extra", None) or {}
        return {"name": d["name"], "text": d["text"], "cls": d["cls"], "sprite": ex.get("sprite"), "rect": d["rect"],
                "identity": self.identity, "score": self.score, "why": self.why}


@dataclass
class Ranking:
    """:meth:`Catalogue.rank`'s answer: ``best`` (None: no widget carries the meaning, or two tie), every button-like
    widget ranked, the reason when there is no best."""

    meaning: str
    best: Any = None
    rows: list[Ranked] = field(default_factory=list)
    why: str = ""
    buttons: int = 0
    #: buttons that carry the meaning and EXIST in the tree but cannot be clicked yet (not visible / no area / off
    #: screen: a screen animating in); each Ranked's ``why`` ends with the reason. The navigator waits for them
    pending: list[Ranked] = field(default_factory=list)

    def record(self, top: int = 12) -> dict[str, Any]:
        return {"meaning": self.meaning, "picked": describe(self.best) if self.best is not None else None,
                "why": self.why, "buttons": self.buttons, "ranking": [r.record() for r in self.rows[:top]],
                "pending": [r.record() for r in self.pending[:top]]}


# ======================================================================================================================
# towers (picker cards and loadout slots are matched by name / text / icon, never by position)
# ======================================================================================================================
#: internal tower name -> aliases: the shop icon stem (``ScreenDefinitions/TowerSelectionScreen/TowerIcons.json``)
#: and display names. Single generic words (ace, farm, gun) are never aliases: "ice" is matched only as a whole token
TOWERS: dict[str, tuple[str, ...]] = {
    "DartMonkey": ("dart_monkey", "Dart Monkey"),
    "TackTower": ("tack_shooter", "Tack Shooter", "Tack Tower"),
    "SniperMonkey": ("sniper", "Sniper Monkey"),
    "NinjaMonkey": ("ninja", "Ninja Monkey"),
    "BombTower": ("bomb", "Bomb Tower", "Bomb Shooter"),
    "BoomerangThrower": ("boomerang", "Boomerang Thrower", "Boomerang Monkey"),
    "MonkeyApprentice": ("apprentice", "Monkey Apprentice", "Wizard Monkey"),
    "MonkeyBuccaneer": ("buccaneer", "Monkey Buccaneer"),
    "SpikeFactory": ("spike_factory", "Spike Factory"),
    "GlueGunner": ("glue_gunner", "Glue Gunner"),
    "IceTower": ("ice", "Ice Tower", "Ice Monkey"),
    "MonkeyAce": ("monkey_ace", "Monkey Ace"),
    "MortarTower": ("mortar", "Mortar Tower", "Mortar Monkey"),
    "BananaFarm": ("banana_farm", "Banana Farm"),
    "SuperMonkey": ("supermonkey", "Super Monkey"),
    "MonkeyVillage": ("village", "Monkey Village"),
    "DartlingGun": ("dartling_gun", "Dartling Gun", "Dartling Gunner"),
    "HeliPilot": ("helicopter", "Heli Pilot"),
    "MonkeyEngineer": ("engineer", "Monkey Engineer"),
    "MonkeySub": ("monkeysub", "Monkey Sub"),
    "Bloonchipper": ("bloonchipper", "Bloon Chipper"),
    "CobraMonkey": ("cobra", "Cobra"),
    "MonkeyFarmer": ("farmer", "Monkey Farmer"),
    "RoboFarmer": ("robo_farmer", "Robo Farmer"),
}


def _n(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


ALIASES: dict[str, str] = {}
for _t, _al in TOWERS.items():
    for _a in (_t, *_al):
        ALIASES.setdefault(_n(_a), _t)


def tower_in(s: str | None) -> str | None:
    """The tower a string names: a contiguous run of its tokens equals an alias (longest run first), so
    ``tower_card_BananaFarm``, ``banana_farm_icon`` and ``Banana Farm`` -> BananaFarm, ``apprentice_icon`` ->
    MonkeyApprentice (never IceTower: "ice" must be a whole token)."""
    toks = tokens(s)
    for size in range(len(toks), 0, -1):
        for i in range(0, len(toks) - size + 1):
            t = ALIASES.get("".join(toks[i:i + size]))
            if t is not None:
                return t
    return None


def tower_of(w: Any) -> str | None:
    """The tower a widget shows: ``extra["tower"]`` when the tree gives it, else its name, its text, then any string
    of ``extra`` (the sprite / icon name: A1 publishes it for image widgets)."""
    extra = getattr(w, "extra", None) or {}
    if isinstance(extra, Mapping):
        if extra.get("empty") is True:  # A1: an empty loadout slot (icon bonus_tower_question_mark, tower flag 0)
            return None
        for k in ("tower", "tower_type"):
            if isinstance(extra.get(k), str) and extra[k] in TOWERS:
                return extra[k]
        if isinstance(extra.get("icon"), str):
            t = tower_in(extra["icon"])
            if t is not None:
                return t
    for s in (getattr(w, "name", ""), getattr(w, "text", "")):
        t = tower_in(s)
        if t is not None:
            return t
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            if isinstance(v, str) and not str(k).startswith("_"):
                t = tower_in(v)
                if t is not None:
                    return t
    return None


def check_tower(name: str) -> str:
    """A tower name (internal, alias or display) -> the internal name; ``ValueError`` when unknown."""
    if name in TOWERS:
        return name
    t = ALIASES.get(_n(name)) or tower_in(name)
    if t is None:
        raise ValueError(f"unknown tower {name!r} (known: {sorted(TOWERS)})")
    return t


# ======================================================================================================================
# the schema
# ======================================================================================================================
@dataclass(frozen=True)
class Locator:
    """Find a widget: every field given must match (regex search, case-insensitive; ``word``: :func:`word_match`;
    ``screen``: the class of the screen the widget belongs to, ``ui_tree.Widget.screen``: its own widgets, not a
    child screen's; ``name: "^$"`` = an unnamed widget, e.g. the main menu's play button)."""

    name: str | None = None
    text: str | None = None
    cls: str | None = None
    word: str | None = None
    screen: str | None = None

    def matches(self, w: Any) -> bool:
        if self.cls is not None and not re.search(self.cls, str(getattr(w, "cls", "") or ""), re.I):
            return False
        if self.name is not None and not re.search(self.name, str(getattr(w, "name", "") or ""), re.I):
            return False
        if self.text is not None and not re.search(self.text, str(getattr(w, "text", "") or ""), re.I):
            return False
        if self.word is not None and not word_match(w, self.word):
            return False
        if self.screen is not None and not re.search(self.screen, str(getattr(w, "screen", "") or ""), re.I):
            return False
        if getattr(w, "kind", "widget") == "screen" and self.cls is None:
            return False  # a screen widget (ui_tree: its name is the screen's) is never a button
        return any(v is not None for v in (self.name, self.text, self.cls, self.word, self.screen))

    @classmethod
    def from_json(cls, d: Mapping[str, Any] | str) -> "Locator":
        if isinstance(d, str):
            return cls(word=d)
        bad = set(d) - {"name", "text", "cls", "word", "screen", "evidence"}
        if bad:
            raise ValueError(f"locator {dict(d)}: unknown fields {sorted(bad)}")
        loc = cls(**{k: (None if v is None else str(v)) for k, v in d.items() if k != "evidence"})
        for f in (loc.name, loc.text, loc.cls, loc.screen):
            if f is not None:
                re.compile(f)
        if not any(v is not None for v in (loc.name, loc.text, loc.cls, loc.word, loc.screen)):
            raise ValueError("an empty locator matches nothing")
        return loc

    def to_json(self) -> dict[str, str]:
        return {k: v for k, v in (("name", self.name), ("text", self.text), ("cls", self.cls), ("word", self.word),
                                  ("screen", self.screen)) if v is not None}


def locators(items: Iterable[Mapping[str, Any] | str]) -> tuple[Locator, ...]:
    return tuple(Locator.from_json(d) for d in items)


@dataclass(frozen=True)
class Exit:
    """A way out of a screen: its MEANING and the derived rows (the client's own buttons) that carry it. No locator
    list, no key: the widget is the best-ranked of the real tree (:meth:`Catalogue.rank`)."""

    to: str
    meaning: str
    derived: tuple[str, ...] = ()
    why: str = ""

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Exit":
        to = str(d["to"])
        if to not in EXIT_TARGETS:
            raise ValueError(f"exit to {to!r}: not a role ({EXIT_TARGETS})")
        if d.get("key"):
            raise ValueError(f"exit to {to!r}: a key ({d['key']!r}) is blind input: refused")
        if d.get("locators"):
            raise ValueError(f"exit to {to!r}: locator lists are not evidence; name the meaning and derived rows")
        meaning = str(d.get("meaning") or "")
        if not meaning:
            raise ValueError(f"exit to {to!r}: no meaning")
        derived = tuple(str(x) for x in d.get("derived") or ())
        if not derived and meaning not in MEANING_WORDS:
            raise ValueError(f"exit to {to!r}: meaning {meaning!r} has no derived row and no generic words")
        return cls(to=to, meaning=meaning, derived=derived, why=str(d.get("why", "")))


@dataclass(frozen=True)
class ScreenSpec:
    id: str
    role: str
    cls: str | None = None
    cls_pattern: str | None = None
    priority: int = 10
    requires: tuple[str, ...] = ()
    excludes: tuple[str, ...] = ()
    decor: bool = False
    exits: tuple[Exit, ...] = ()
    timeout_s: float = 0.0
    stop: bool = False
    hands_off: bool = False
    notes: str = ""
    seen: tuple[str, ...] = ()

    def applies(self, cls: str, stack: Sequence[str]) -> bool:
        if self.cls is not None:
            if cls != self.cls:
                return False
        elif self.cls_pattern is None or not re.search(self.cls_pattern, cls):
            return False
        return all(r in stack for r in self.requires) and not any(e in stack for e in self.excludes)

    @property
    def popup(self) -> bool:
        return self.role in POPUP_ROLES

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "ScreenSpec":
        known = {"id", "role", "cls", "cls_pattern", "priority", "requires", "excludes", "decor", "exits", "timeout_s",
                 "stop", "hands_off", "notes", "seen"}
        bad = set(d) - known
        if bad:
            raise ValueError(f"screen {d.get('id')}: unknown fields {sorted(bad)}")
        role = str(d["role"])
        if role not in ROLES:
            raise ValueError(f"screen {d.get('id')}: role {role!r} not in {ROLES}")
        if not d.get("cls") and not d.get("cls_pattern"):
            raise ValueError(f"screen {d.get('id')}: needs cls or cls_pattern")
        if d.get("cls_pattern"):
            re.compile(d["cls_pattern"])
        return cls(id=str(d["id"]), role=role, cls=d.get("cls") or None, cls_pattern=d.get("cls_pattern") or None,
                   priority=int(d.get("priority", 10)), requires=tuple(d.get("requires", ())),
                   excludes=tuple(d.get("excludes", ())), decor=bool(d.get("decor", False)),
                   exits=tuple(Exit.from_json(e) for e in d.get("exits", ())),
                   timeout_s=float(d.get("timeout_s", 0.0) or 0.0), stop=bool(d.get("stop", False)),
                   hands_off=bool(d.get("hands_off", False)), notes=str(d.get("notes", "")),
                   seen=tuple(d.get("seen", ())))


@dataclass(frozen=True)
class Classified:
    """One snapshot, classified. ``role``: the popup's role when a popup is up, else the screen's; ``screen_role``:
    the screen under any popup; ``unknown``: screen classes the catalogue does not know."""

    role: str
    screen_role: str
    cls: str | None
    spec: ScreenSpec | None
    stack: tuple[str, ...]
    top: str
    popup: Any = None
    popup_cls: str | None = None
    popup_spec: ScreenSpec | None = None
    unknown: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        """A known screen and no popup."""
        return self.popup_cls is None and self.role != "unknown"

    def signature(self) -> tuple:
        return (self.role, self.cls, self.popup_cls, self.stack)

    def record(self) -> dict[str, Any]:
        return {"role": self.role, "screen_role": self.screen_role, "cls": self.cls, "stack": list(self.stack),
                "top": self.top, "popup": self.popup_cls, "unknown": list(self.unknown)}


# ======================================================================================================================
# the catalogue
# ======================================================================================================================
class Catalogue:
    def __init__(self, screens: Sequence[ScreenSpec], widgets: Mapping[str, Sequence[Locator]] | None = None, *,
                 screen_class_pattern: str = SCREEN_CLASS_PATTERN,
                 recovery_words: Sequence[str] = RECOVERY_WORDS, room_exclude: str | None = "club",
                 derived: Sequence[Derived] = (), widget_derived: Mapping[str, Sequence[str]] | None = None,
                 bases: Mapping[str, Sequence[str]] | None = None,
                 components: Mapping[str, Sequence[str]] | None = None) -> None:
        #: screen class -> its RTTI base classes (the spec's ``screen_bases``): a class's buttons are its own rows and
        #: its bases' (CSpectatorHudScreen_Tablet shows CSpectatorHudScreen::Init's buttons)
        self.bases: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in (bases or {}).items()}
        #: screen class -> the component classes it builds whose buttons are its own (the spec's
        #: ``screen_components``: CRoomSelectScreen's CDeck carousel with PrevCard / NextCard)
        self.components: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in (components or {}).items()}
        ids = [s.id for s in screens]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"screen ids twice: {sorted(dup)}")
        self.derived: dict[str, Derived] = {r.id: r for r in derived}
        for s in screens:
            for e in s.exits:
                bad = [x for x in e.derived if x not in self.derived]
                if bad:
                    raise ValueError(f"screen {s.id} exit {e.to}: unknown derived rows {bad}")
        self.screens = tuple(screens)
        self.widgets: dict[str, tuple[Locator, ...]] = {k: tuple(v) for k, v in (widgets or {}).items()}
        #: widget key -> the derived rows it was expanded from (navigator2 logs them)
        self.widget_derived: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in (widget_derived or {}).items()}
        self.screen_class_pattern = screen_class_pattern
        self._screen_re = re.compile(screen_class_pattern)
        self.recovery_words = tuple(recovery_words)
        self.room_exclude = room_exclude

    # ---- loading ----
    @classmethod
    def from_dict(cls, d: Mapping[str, Any], base: Mapping[str, Any] | None = None) -> "Catalogue":
        """``d`` over ``base`` (the starter): screens merged by id, widget lists replaced by key; ``{"derived": id}``
        widget items expanded to the row's identity locators."""
        merged = merge_spec(base, d) if base is not None else dict(d)
        derived = [Derived.from_json(r) for r in merged.get("derived") or ()]
        by = {r.id: r for r in derived}
        screens = [ScreenSpec.from_json(s) for s in merged.get("screens", ())]
        widgets: dict[str, tuple[Locator, ...]] = {}
        wd: dict[str, list[str]] = {}
        for k, items in (merged.get("widgets") or {}).items():
            locs: list[Locator] = []
            for it in items:
                if isinstance(it, Mapping) and "derived" in it:
                    row = by.get(str(it["derived"]))
                    if row is None:
                        raise ValueError(f"widget key {k}: unknown derived row {it['derived']!r}")
                    locs.extend(row.locators())
                    wd.setdefault(k, []).append(row.id)
                else:
                    locs.append(Locator.from_json(it))
            widgets[k] = tuple(locs)
        return cls(screens, widgets, screen_class_pattern=merged.get("screen_class_pattern", SCREEN_CLASS_PATTERN),
                   recovery_words=merged.get("recovery_words", RECOVERY_WORDS),
                   room_exclude=merged.get("room_exclude", "club"), derived=derived, widget_derived=wd,
                   bases=merged.get("screen_bases") or {}, components=merged.get("screen_components") or {})

    # ---- the client's own buttons ----
    def ancestors(self, cls: str | None) -> list[str]:
        """``cls`` and its RTTI bases (transitively, breadth first; the helper bases left out)."""
        if not cls:
            return []
        out, todo = [cls], [cls]
        while todo:
            for b in self.bases.get(todo.pop(0), ()):
                if b not in out and b not in HELPER_BASES:
                    out.append(b)
                    todo.append(b)
        return out

    def derived_on(self, *classes: str | None) -> list[Derived]:
        """The derived rows of these screen classes: their own constructions, their RTTI bases', their hosted
        components' (a row's ``host``) and their built components' (``screen_components``)."""
        cl = [a for c in classes for a in self.ancestors(c)]
        cl += [k for a in list(cl) for k in self.components.get(a, ()) if k not in cl]
        return [r for r in self.derived.values() if any(r.on(c) for c in cl)]

    def meaning_rows(self, meaning: str, *classes: str | None) -> tuple[str, ...]:
        """The derived rows of these classes that carry a generic ``meaning`` by their own words (:func:`row_tokens`
        against :data:`MEANING_WORDS`): e.g. 'no' on CTutorialQuitConfirmationScreen is QuitNo, 'ok' on
        CDisconnectScreen is Ok, 'back' on CSignInPopup is SignIn_Back."""
        words = MEANING_WORDS.get(meaning, frozenset())
        if not words:
            return ()
        return tuple(r.id for r in self.derived_on(*classes) if not r.wrapper and row_tokens(r) & words)

    def generic_exits(self, *classes: str | None) -> list[Exit]:
        """Every generic meaning (:data:`GENERIC_MEANINGS`) as an exit of these classes (``to`` "dismiss": leave
        this screen); ranked, a meaning takes the rows that carry it by their own words (:meth:`meaning_rows`, named
        in ``why``) and, when no row carries it, the live widget's tokens alone. Every screen has them: nothing is
        left with 'nothing known'."""
        out = []
        for m in GENERIC_MEANINGS:  # the rows ride as rank's ``extra`` (the never-list still applies to them)
            rows = self.meaning_rows(m, *classes)
            out.append(Exit(to="dismiss", meaning=m,
                            why="generic: " + ("derived " + ", ".join(rows) if rows else "tokens of the live widget")))
        return out

    def rank(self, snap: Any, ws: Sequence[Any], meaning: str, derived: Sequence[str] = (),
             classes: Sequence[str | None] = (), exclude: Iterable[tuple] = (),
             never: Sequence[Locator] = (), extra: Sequence[str] = ()) -> Ranking:
        """Score every button-like widget of ``ws`` for ``meaning`` (module docstring). Each widget's identity: the
        derived row of ``classes`` (the screen / popup) it matches best, uniquely and with at least
        :data:`MIN_IDENTITY`. With ``derived`` rows (the catalogued exit's) and ``extra`` rows (the rows that carry a
        generic meaning by their own words, :meth:`meaning_rows`), the candidates are the widgets whose identity is
        one of them; a generic meaning (:data:`MEANING_WORDS`) also takes a widget whose name / text / sprite tokens
        hold one of its words and whose identity is not another derived row. ``never`` widgets (buy / rematch ...)
        never count unless their identity is one of the catalogued exit's ``derived`` rows (the lobby's own Quit).
        The best candidate; two different widgets with the same best score: none (ambiguous). A button outside the
        game view counts as not there yet; a candidate that exists but is not clickable yet (not visible, no area,
        off screen: :func:`pending_reason`) is listed in ``pending``, never ignored."""
        ex = set(exclude)
        bounds = view_bounds(snap)
        btns = [w for w in ws if button_like(w) and in_view(w, bounds) and wkey(w) not in ex]
        waiting = [(w, r) for w in ws if wkey(w) not in ex and (r := pending_reason(w, bounds)) is not None]
        rows = [r for r in self.derived_on(*classes) if not r.wrapper]
        trusted = set(derived)
        want = trusted | set(extra)
        want_order = {rid: i for i, rid in enumerate(dict.fromkeys([*derived, *extra]))}
        # UILayout actors several rows share (backgrounds, glows) identify nothing
        cnt: dict[str, int] = {}
        for r in rows:
            for x in set(r.compound_sprites):
                cnt[x] = cnt.get(x, 0) + 1
        common = frozenset(x for x, n in cnt.items() if n > 1)
        words = MEANING_WORDS.get(meaning, frozenset())
        # a generic meaning's words in preference order (its own word first): two buttons that both close a popup
        # (BACK and CANCEL) are not ambiguous, the preferred word wins
        order = [x for x in ((meaning,) + WORD_ORDER) if x in words]
        order = list(dict.fromkeys(order))

        def pref_of(toks: set[str]) -> int:
            return next((len(order) - i for i, x in enumerate(order) if x in toks), 0)

        def score_of(w: Any) -> Ranked:
            texts, sprites = labels_of(snap, w)
            scores = sorted(((identity_score(r, w, texts, sprites, common), r) for r in rows),
                            key=lambda t: -t[0][0])
            ident, iscore, iwhy, irow = None, 0, [], None
            tied = [(t, r) for t, r in scores if t[0] == scores[0][0][0]] if scores else []
            # a unique best; or rows whose literals the widget matches equally (one button, several construction
            # sites: the leaderboard reward's two 'Accept'; the lobby modules' 'Quit' of LoadOut / MapSelect /
            # WaitForOpponent / Rematch): the asked exit's row among them, in the exit's own order (the rematch
            # lobby's exit lists CLobbyModule_Rematch.Quit first: e10_match4's BACK-labelled Quit is that row, not
            # the loadout's QUIT), else none
            if scores and scores[0][0][0] >= MIN_IDENTITY:
                if len(tied) == 1:
                    (iscore, iwhy), irow = tied[0]
                else:
                    hit = sorted(((t, r) for t, r in tied if r.id in want), key=lambda tr: want_order.get(tr[1].id, 0))
                    if hit:
                        (iscore, iwhy), irow = hit[0]
                ident = irow.id if irow is not None else None
            toks = set(tokens(getattr(w, "name", ""))) | {norm_text(t) for t in texts} | \
                {t for s in sprites for t in sprite_tokens(s)} | {x for t in texts for x in norm_text(t).split()}
            score, why, pref = 0, [], 0
            if ident is not None and ident in want:
                score, why, pref = iscore, iwhy, pref_of(toks | row_tokens(irow))
            elif words and (ident is None or ident in want):
                hit = sorted(words & toks, key=lambda x: -pref_of({x}))
                if hit:
                    score, why, pref = SCORE_WORD, [f"word={hit[0]}"], pref_of(set(hit))
            if score and ident not in trusted and any(n.matches(w) for n in never):
                score, why = 0, why + ["never-list"]
            return Ranked(w, ident, score, why or ([f"identity {ident}"] if ident else []), pref)

        ranked = sorted((score_of(w) for w in btns), key=lambda r: (-r.score, -r.pref))
        pending = []
        for w, reason in waiting:
            r = score_of(w)
            if r.score > 0:
                r.why = r.why + [f"pending: {reason}"]
                pending.append(r)
        pending.sort(key=lambda r: (-r.score, -r.pref))
        out = Ranking(meaning=meaning, rows=ranked, buttons=len(btns), pending=pending)
        cands = [r for r in ranked if r.score > 0]
        if not cands and pending:
            p = pending[0]
            out.why = f"pending: {len(pending)} button(s) carry {meaning!r} but are not clickable yet " \
                      f"({describe(p.widget)['name']!r} {p.why[-1][len('pending: '):]})"
        elif not btns:
            out.why = "no button-like widget in the tree"
        elif not cands:
            out.why = f"no button carries {meaning!r} (derived {list(derived)})"
        else:
            top = [c for c in cands if (c.score, c.pref) == (cands[0].score, cands[0].pref)]
            order = list(derived)
            if len({wkey(c.widget) for c in top}) == 1 or (words and self._same_button(cands)):
                out.best = cands[0].widget
            elif all(c.identity in trusted for c in top):
                # several of the exit's own rows (the lobby's Quit and Back): equivalent by the catalogue; its order
                out.best = min(top, key=lambda c: order.index(c.identity)).widget
            else:
                out.why = f"ambiguous: {len(top)} buttons score {cands[0].score} for {meaning!r}"
        return out

    def _same_button(self, cands: Sequence[Ranked]) -> bool:
        """A generic meaning's tie between buttons that are the same button of the binary (identities whose rows
        share the name / prefix: CTextInputScreen's two 'Cancel' call sites) or carry the same word: not ambiguous,
        each one leaves the screen the same way (the first in tree order is taken)."""
        top = [c for c in cands if (c.score, c.pref) == (cands[0].score, cands[0].pref)]

        def key(c: Ranked) -> str:
            if c.identity is not None and c.identity in self.derived:
                r = self.derived[c.identity]
                return "row:" + str(r.name or r.name_prefix or r.name_pattern or r.id)
            return "|".join(c.why)

        return len({key(c) for c in top}) == 1

    @classmethod
    def load(cls, path: Path | None = SPEC_PATH) -> "Catalogue":
        """The starter plus the spec file (when it exists)."""
        if path is not None and Path(path).is_file():
            return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")), base=STARTER)
        return cls.from_dict(STARTER)

    # ---- lookups ----
    def by_id(self, sid: str) -> ScreenSpec | None:
        return next((s for s in self.screens if s.id == sid), None)

    def spec_for(self, cls: str, stack: Sequence[str] = ()) -> ScreenSpec | None:
        """The applicable spec of highest priority (exact classes before patterns)."""
        cands = [s for s in self.screens if s.applies(cls, stack or (cls,))]
        if not cands:
            return None
        return max(cands, key=lambda s: (s.cls is not None, s.priority))

    def locs(self, key: str) -> tuple[Locator, ...]:
        return self.widgets.get(key, ())

    def screen_like(self, cls: str) -> bool:
        return bool(cls) and (self._screen_re.search(cls) is not None
                              or any(s.cls == cls for s in self.screens))

    def roles_graph(self) -> dict[str, set[str]]:
        g: dict[str, set[str]] = {}
        for s in self.screens:
            for e in s.exits:
                if e.to != "dismiss":
                    g.setdefault(s.role, set()).add(e.to)
        return g

    def distance(self, src: str, dst: str) -> int | None:
        """Hops from role ``src`` to role ``dst`` over the exits (None: no route)."""
        if src == dst:
            return 0
        g = self.roles_graph()
        seen, frontier, d = {src}, [src], 0
        while frontier:
            d += 1
            nxt = []
            for r in frontier:
                for t in g.get(r, ()):
                    if t == dst:
                        return d
                    if t not in seen:
                        seen.add(t)
                        nxt.append(t)
            frontier = nxt
        return None

    # ---- classification ----
    def stack_of(self, snap: Any) -> tuple[str, tuple[str, ...]]:
        """(top screen, the screen classes present): ``snap.screens`` when the tree gives the stack, else the top
        screen plus every visible widget class that looks like a screen (:attr:`screen_class_pattern`)."""
        top = ""
        try:
            top = str(snap.top_screen() or "")
        except Exception:  # noqa: BLE001 - a tree without a top screen yet
            top = ""
        out: list[str] = [top] if top else []
        given = getattr(snap, "screens", None)
        if given:
            out.extend(str(c) for c in given)
        else:
            for w in getattr(snap, "widgets", ()) or ():
                c = str(getattr(w, "cls", "") or "")
                if getattr(w, "visible", True) and self.screen_like(c):
                    out.append(c)
        seen: set[str] = set()
        stack = tuple(c for c in out if not (c in seen or seen.add(c)))
        return top, stack

    def classify(self, snap: Any) -> Classified:
        top, stack = self.stack_of(snap)
        # popups: popup-role classes of the stack, then the tree's own popups() (classes the catalogue may not know)
        popup_w: Any = None
        popup_cls: str | None = None
        popup_spec: ScreenSpec | None = None
        best_p = None
        for c in stack:
            s = self.spec_for(c, stack)
            if s is not None and s.popup and (best_p is None or s.priority >= best_p.priority):
                best_p, popup_cls = s, c
        popup_spec = best_p
        try:
            tree_popups = [w for w in (snap.popups() or ()) if getattr(w, "visible", True)]
        except Exception:  # noqa: BLE001
            tree_popups = []
        if popup_cls is None and tree_popups:
            popup_w = tree_popups[-1]
            popup_cls = str(getattr(popup_w, "cls", "") or "") or "?"
            popup_spec = self.spec_for(popup_cls, stack)
            if popup_spec is not None and not popup_spec.popup:
                popup_spec = None
        elif popup_cls is not None:
            popup_w = next((w for w in reversed(tree_popups) if getattr(w, "cls", "") == popup_cls), None) or \
                next((w for w in getattr(snap, "widgets", ()) or () if getattr(w, "cls", "") == popup_cls), None)
        # the screen under it
        known: list[tuple[ScreenSpec, str]] = []
        unknown: list[str] = []
        for c in stack:
            if c == popup_cls:
                continue
            s = self.spec_for(c, stack)
            if s is None:
                unknown.append(c)
            elif not s.popup:
                known.append((s, c))
        main = [k for k in known if not k[0].decor] or known
        spec, cls = (max(main, key=lambda k: k[0].priority) if main else (None, None))
        screen_role = spec.role if spec is not None else "unknown"
        if unknown and screen_role not in MATCH_ROLES:
            screen_role = "unknown"
        if popup_cls is not None:
            role = popup_spec.role if popup_spec is not None else "popup_generic"
        else:
            role = screen_role
        return Classified(role=role, screen_role=screen_role, cls=cls, spec=spec, stack=stack, top=top, popup=popup_w,
                          popup_cls=popup_cls, popup_spec=popup_spec, unknown=tuple(unknown))

    # ---- widgets in a screen ----
    @staticmethod
    def scope(snap: Any, cls: str | None) -> list[Any]:
        """The widgets under the (first visible) widget of class ``cls`` by path prefix; every widget when the tree
        has no widget of that class (or ``cls`` is None)."""
        ws = list(getattr(snap, "widgets", ()) or ())
        if not cls:
            return ws
        roots = [w for w in ws if getattr(w, "cls", "") == cls and getattr(w, "visible", True)]
        if not roots:
            return ws
        out = []
        for r in roots:
            p = tuple(getattr(r, "path", ()) or ())
            out.extend(w for w in ws if tuple(getattr(w, "path", ()) or ())[:len(p)] == p and w is not r)
        return out

    @staticmethod
    def find(ws: Iterable[Any], locs: Sequence[Locator], exclude: Iterable[tuple] = (),
             pred: Any = None) -> tuple[Any, Locator] | tuple[None, None]:
        """The first locator (in order) that matches a clickable widget; among its matches the deepest."""
        ex = set(exclude)
        ws = [w for w in ws if clickable(w) and wkey(w) not in ex and (pred is None or pred(w))]
        for loc in locs:
            hits = [w for w in ws if loc.matches(w)]
            if hits:
                return max(hits, key=lambda w: int(getattr(w, "depth", 0) or 0)), loc
        return None, None


def merge_spec(base: Mapping[str, Any] | None, over: Mapping[str, Any]) -> dict[str, Any]:
    """``over`` (the spec file) on ``base`` (the starter): screens by id, widgets by key, scalars replaced."""
    if base is None or over.get("replace_starter"):
        out = {k: v for k, v in over.items() if k != "replace_starter"}
        return out
    out: dict[str, Any] = {k: v for k, v in base.items()}
    for k, v in over.items():
        if k in ("screens", "widgets", "replace_starter"):
            continue
        out[k] = v
    screens = {s["id"]: s for s in base.get("screens", ())}
    order = [s["id"] for s in base.get("screens", ())]
    for s in over.get("screens", ()):
        if s["id"] not in screens:
            order.append(s["id"])
        screens[s["id"]] = s
    out["screens"] = [screens[i] for i in order]
    w = dict(base.get("widgets") or {})
    w.update(over.get("widgets") or {})
    out["widgets"] = w
    return out


@lru_cache(maxsize=1)
def default_catalogue() -> Catalogue:
    return Catalogue.load()


# ======================================================================================================================
# the starter: classification only (roles from the session logs and RTTI). Without the spec file there is no derived
# table, so there is no exit and no widget key: nothing can be clicked without evidence
# ======================================================================================================================
_MENU_DECOR = "the main menu's overlays (title bar, player stats): children of CMainMenuScreen in every menu stack"
_HUD = "a match HUD child (CGameScreen's subtree)"


def _s(id_: str, cls: str, role: str, priority: int, **kw: Any) -> dict[str, Any]:
    return {"id": id_, "cls": cls, "role": role, "priority": priority, **kw}


STARTER: dict[str, Any] = {
    "version": 1,
    "screen_class_pattern": SCREEN_CLASS_PATTERN,
    "recovery_words": list(RECOVERY_WORDS),
    "room_exclude": "club",
    "screens": [
        _s("splash", "CDGSplashScreen", "splash", 5, timeout_s=60),
        _s("transition", "CTransitionScreen", "loading", 5, timeout_s=90),
        _s("main_menu", "CMainMenuScreen", "menu", 10),
        _s("title_overlay", "CTitleOverlayScreen", "menu", 0, decor=True, notes=_MENU_DECOR),
        _s("player_stats_overlay", "CPlayerStatsOverlayScreen", "menu", 0, decor=True, notes=_MENU_DECOR),
        _s("select_play", "CSelectPlayScreen", "select_play", 20),
        _s("room_select", "CRoomSelectScreen", "room_select", 20),
        _s("training", "CTrainingScreen", "training", 20),
        _s("matchmaking", "CLiNKMatchmakingScreen", "matchmaking", 25, timeout_s=330),
        _s("lobby", "CLobbyScreen", "lobby", 30, requires=["CMainMenuScreen"]),
        _s("rematch_lobby", "CLobbyScreen", "rematch_lobby", 30, excludes=["CMainMenuScreen"]),
        _s("game", "CGameScreen", "game", 40),
        _s("hud", "CGameHudScreen_Tablet", "game", 0, decor=True, notes=_HUD),
        _s("end_game", "CEndGameScreen", "end", 50),
        _s("rules_popup", "CRuleSetPopup", "popup_rules", 100),
        _s("confirmation", "CConfirmationScreen", "popup_generic", 90),
        _s("disconnect", "CDisconnectScreen", "popup_disconnect", 110),
        _s("login", "CLoginScreen", "popup_disconnect", 120, stop=True),
        _s("already_online", "CAlreadyOnlineScreen", "popup_disconnect", 120, stop=True),
    ],
    "widgets": {},
    "derived": [],
}
