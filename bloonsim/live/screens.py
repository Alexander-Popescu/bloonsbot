"""The screen catalogue: every known screen / popup class of the client -> a role, its exits, what it blocks.  [pure]

Code only (agent A2 of the enactment overhaul); the catalogue DATA is :data:`STARTER` (built from the session logs
``game_data/live_sessions/*/nav/nav.jsonl``: 3 arena matches, 4 benches, 4 armed / 1 dry run, the reference
calibration run ``screen_calibration/lobby/nav.jsonl`` and ``bloonsim.btv.memscreen``'s class table) merged with
``bloonsim/live/screens_spec.json`` when that file exists (agent A4 extends the catalogue there: an entry with the
same ``id`` replaces the starter's, a new ``id`` is added, ``"replace_starter": true`` drops the starter).

Schema (JSON; the same shape for :data:`STARTER` and the spec file)::

    {
      "version": 1,
      "replace_starter": false,                     # optional, the spec file only
      "screen_class_pattern": "(Screen|Popup)(_[A-Za-z]+)?$",
                                                    # a widget class matching this is a screen of the stack
      "recovery_words": ["back", "close", "x", "ok", "cancel", "continue", "done", "no"],
      "screens": [
        {"id": "lobby",                             # unique; the merge key
         "cls": "CLobbyScreen",                     # exact (demangled) class, or
         "cls_pattern": null,                       # a regex over the class (a family: "Reward\\w*Popup$")
         "role": "lobby",                           # one of ROLES
         "priority": 30,                            # the highest-priority known class present defines the role
         "requires": ["CMainMenuScreen"],           # classes that must be in the stack too (all of them)
         "excludes": [],                            # classes that must not be in the stack
         "decor": false,                            # never defines the role on its own (HUD children, overlays)
         "exits": [{"to": "menu",                   # a role, or "dismiss" (a popup closes)
                    "locators": [{"text": "^quit$"}, {"name": "quit"}],   # tried in order
                    "key": null,                    # or a key name ("Escape") when no locator is found
                    "why": "the lobby's QUIT"}],
         "timeout_s": 120,                          # longest dwell before the generic recovery (0: none)
         "stop": false,                             # reaching it ends the run (login / account screens)
         "hands_off": false,                        # a popup that must never get input (wait it out)
         "notes": "...", "seen": ["e10_match3"]}
      ],
      "widgets": {                                  # named locator lists the goals use (navigator2)
        "picker": [...], "picker_card": [...], "loadout_slot": [...], "picker_next": [...],
        "picker_prev": [...], "ready": [...], "confirm": [...], "lobby_timer": [...], "room_title": [...],
        "room_enter": [...], "room_next": [...], "room_prev": [...], "practice": [...], "quit_flag": [...],
        "quit_yes": [...], "end_home": [...], "end_continue": [...]
      },
      "room_exclude": "club"                        # a room card holding this text is never entered
    }

A locator ``{"name", "text", "cls", "word"}``: every field given must match (``name`` / ``text`` / ``cls``: a
case-insensitive regex search; ``word``: :func:`word_match`, a whole name token or the whole text). A class not in
the catalogue maps to ``unknown`` (:meth:`Catalogue.classify`); the navigator's generic recovery handles it.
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
#: the generic recovery's words, in order (navigator2: Back / Close / X / OK / Cancel / Continue / Done / No)
RECOVERY_WORDS: tuple[str, ...] = ("back", "close", "x", "ok", "cancel", "continue", "done", "no")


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
        bad = set(d) - {"name", "text", "cls", "word", "screen"}
        if bad:
            raise ValueError(f"locator {dict(d)}: unknown fields {sorted(bad)}")
        loc = cls(**{k: (None if v is None else str(v)) for k, v in d.items()})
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
    to: str
    locators: tuple[Locator, ...] = ()
    key: str | None = None
    why: str = ""

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "Exit":
        to = str(d["to"])
        if to not in EXIT_TARGETS:
            raise ValueError(f"exit to {to!r}: not a role ({EXIT_TARGETS})")
        return cls(to=to, locators=locators(d.get("locators", ())), key=d.get("key"), why=str(d.get("why", "")))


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
                 recovery_words: Sequence[str] = RECOVERY_WORDS, room_exclude: str | None = "club") -> None:
        ids = [s.id for s in screens]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"screen ids twice: {sorted(dup)}")
        self.screens = tuple(screens)
        self.widgets: dict[str, tuple[Locator, ...]] = {k: tuple(v) for k, v in (widgets or {}).items()}
        self.screen_class_pattern = screen_class_pattern
        self._screen_re = re.compile(screen_class_pattern)
        self.recovery_words = tuple(recovery_words)
        self.room_exclude = room_exclude

    # ---- loading ----
    @classmethod
    def from_dict(cls, d: Mapping[str, Any], base: Mapping[str, Any] | None = None) -> "Catalogue":
        """``d`` over ``base`` (the starter): screens merged by id, widget lists replaced by key."""
        merged = merge_spec(base, d) if base is not None else dict(d)
        screens = [ScreenSpec.from_json(s) for s in merged.get("screens", ())]
        widgets = {k: locators(v) for k, v in (merged.get("widgets") or {}).items()}
        return cls(screens, widgets, screen_class_pattern=merged.get("screen_class_pattern", SCREEN_CLASS_PATTERN),
                   recovery_words=merged.get("recovery_words", RECOVERY_WORDS),
                   room_exclude=merged.get("room_exclude", "club"))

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

    def recovery_locators(self) -> tuple[Locator, ...]:
        return tuple(Locator(word=w) for w in self.recovery_words)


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
# the starter data (session logs 2026-11-02 / 03 + memscreen's table; widget names are A1's to confirm)
# ======================================================================================================================
#: A1's inventory (ScreenDefinitions + the binary's button constructions, ui-tree-dylib hand-back 2026-11-04): the real
#: button names come first in every list; the older guesses stay behind them as fallbacks
_BACK = [{"name": "^Back$"}, {"word": "back"}]
#: the main menu's play button: the one unnamed CFlashingButton of CMainMenuScreen's own widgets (Store, Leaderboards,
#: Guilds are named)
MAIN_PLAY = {"cls": "^CFlashingButton$", "name": "^$", "screen": "^CMainMenuScreen$"}
_MENU_DECOR = "the main menu's overlays (title bar, player stats): children of CMainMenuScreen in every menu stack"
_HUD = "a match HUD child (CGameScreen's subtree)"

STARTER: dict[str, Any] = {
    "version": 1,
    "screen_class_pattern": SCREEN_CLASS_PATTERN,
    "recovery_words": list(RECOVERY_WORDS),
    "room_exclude": "club",
    "screens": [
        {"id": "splash", "cls": "CDGSplashScreen", "role": "splash", "priority": 5, "timeout_s": 60,
         "notes": "launch: 4 s to the main menu", "seen": ["e10_match1", "e10_match2", "e10_match3", "bench_1"]},
        {"id": "transition", "cls": "CTransitionScreen", "role": "loading", "priority": 5, "timeout_s": 90,
         "notes": "between every menu / lobby / match screen (memscreen LOADING)", "seen": ["e10_match3"]},
        {"id": "main_menu", "cls": "CMainMenuScreen", "role": "menu", "priority": 10,
         "exits": [{"to": "select_play", "locators": [{"text": r"^quick\s*play$"}, MAIN_PLAY, {"name": r"quick_?play"},
                                                      {"name": "^play_button"}, {"word": "play"}],
                    "why": "Quick Play: the unnamed CFlashingButton of CMainMenuScreen (nav.jsonl main_menu.quick_play)"}],
         "notes": "the top screen of every menu stack; sub-screens are its children", "seen": ["e10_match3"]},
        {"id": "title_overlay", "cls": "CTitleOverlayScreen", "role": "menu", "priority": 0, "decor": True,
         "notes": _MENU_DECOR},
        {"id": "player_stats_overlay", "cls": "CPlayerStatsOverlayScreen", "role": "menu", "priority": 0,
         "decor": True, "notes": _MENU_DECOR},
        {"id": "select_play", "cls": "CSelectPlayScreen", "role": "select_play", "priority": 20,
         "exits": [{"to": "room_select", "locators": [{"name": "^ArenaMode$"}, {"text": r"battle\s*arenas?"},
                                                      {"name": r"arena"}],
                    "why": "BATTLE ARENAS (ArenaMode, the top of five)"},
                   {"to": "training", "locators": [{"name": "^TrainingScreen$"}, {"text": r"battle\s*school"},
                                                   {"name": r"school|training"}],
                    "why": "BATTLE SCHOOL (TrainingScreen, the lowest of five)"},
                   {"to": "menu", "locators": _BACK, "key": "Escape", "why": "BACK bottom-left"}],
         "notes": "Quick Play's mode menu: BATTLE ARENAS / CARD BATTLES / ASSAULT / DEFENSE / BATTLE SCHOOL",
         "seen": ["e10_match3", "bench_1"]},
        {"id": "room_select", "cls": "CRoomSelectScreen", "role": "room_select", "priority": 20,
         "exits": [{"to": "select_play", "locators": _BACK, "key": "Escape", "why": "BACK bottom-left"}],
         "notes": "BATTLE ARENAS' room carousel (three cards per view, chevrons; opens on the room last used)",
         "seen": ["e10_match3"]},
        {"id": "training", "cls": "CTrainingScreen", "role": "training", "priority": 20,
         "exits": [{"to": "matchmaking", "locators": [{"name": "^Practice$"}, {"text": r"practice"},
                                                      {"name": r"practice"}],
                    "why": "the practice button (CONNECTING, then the practice lobby)"},
                   {"to": "select_play", "locators": _BACK, "key": "Escape", "why": "BACK"}],
         "notes": "BATTLE SCHOOL", "seen": ["bench_1"]},
        {"id": "matchmaking", "cls": "CLiNKMatchmakingScreen", "role": "matchmaking", "priority": 25,
         "timeout_s": 330,
         "exits": [{"to": "room_select", "locators": [{"word": "cancel"}, {"word": "back"}], "key": "Escape",
                    "why": "cancel the queue"}],
         "notes": "CONNECTING / the arena queue (43 s in e10_match3); a second in practice",
         "seen": ["e10_match3", "bench_1"]},
        {"id": "lobby", "cls": "CLobbyScreen", "role": "lobby", "priority": 30, "requires": ["CMainMenuScreen"],
         "timeout_s": 0,
         "exits": [{"to": "menu", "locators": [{"name": "^Quit$"}, {"text": r"^quit$"}, {"name": r"quit"}],
                    "why": "the lobby's QUIT (CFlashingButton Quit)"}],
         "notes": "the pre-match lobby (child of the main menu): intro ~10 s, then Choose Towers / Towers Loadout / "
                  "READY!; practice: a map stage with CONFIRM first", "seen": ["e10_match3", "bench_1"]},
        {"id": "rematch_lobby", "cls": "CLobbyScreen", "role": "rematch_lobby", "priority": 30,
         "excludes": ["CMainMenuScreen"],
         "exits": [{"to": "room_select", "locators": [{"name": "^Quit$"}] + _BACK + [{"word": "leave"}],
                    "key": "Escape",
                    "why": "the bottom-left button (A1: Quit; \"Opponent declined\"); never Rematch"}],
         "notes": "after an arena match: CLobbyScreen alone (memscreen UNKNOWN)", "seen": ["e10_match1", "e10_match3"]},
        {"id": "game", "cls": "CGameScreen", "role": "game", "priority": 40, "notes": "the match"},
        {"id": "hud", "cls": "CGameHudScreen_Tablet", "role": "game", "priority": 0, "decor": True, "notes": _HUD},
        {"id": "tower_selection", "cls": "CTowerSelectionScreen_Tablet", "role": "game", "priority": 0, "decor": True,
         "notes": _HUD},
        {"id": "bloon_spawning", "cls": "CBloonSpawningScreen_Tablet", "role": "game", "priority": 0, "decor": True,
         "notes": _HUD + " (arena: the send panel)"},
        {"id": "income_boost", "cls": "CIncomeBoostScreen_Tablet", "role": "game", "priority": 0, "decor": True,
         "notes": _HUD + " (practice: the income boost panel)"},
        {"id": "tower_upgrade", "cls": "CTowerUpgradeScreen_Tablet", "role": "game", "priority": 0, "decor": True,
         "notes": _HUD + " (a tower's panel is open)"},
        {"id": "canned_chat", "cls": "CCannedChatScreen", "role": "game", "priority": 0, "decor": True,
         "notes": _HUD},
        {"id": "borders", "cls": "CInGameBorders", "role": "game", "priority": 0, "decor": True, "notes": _HUD},
        {"id": "manual_target", "cls": "CManualTargetScreen", "role": "game", "priority": 41,
         "exits": [{"to": "game", "locators": [{"word": "ok"}, {"word": "done"}, {"word": "close"}],
                    "why": "close the aim screen (Escape does not, run 17)"}],
         "notes": "a Mortar's aim screen left open"},
        {"id": "end_game", "cls": "CEndGameScreen", "role": "end", "priority": 50,
         "exits": [{"to": "menu", "locators": [{"name": "^Home$"}, {"word": "home"}, {"name": r"home"}],
                    "why": "HOME (A1: the end screens have Home, no Continue)"},
                   {"to": "rematch_lobby", "locators": [{"word": "continue"}, {"word": "ok"}], "why": "continue"}],
         "notes": "DEFEAT / VICTORY over the HUD; in the arena it moves to the rematch lobby by itself"},
        {"id": "win", "cls": "CWinScreen", "role": "end", "priority": 50,
         "exits": [{"to": "menu", "locators": [{"name": "^Home$"}, {"word": "home"}]},
                   {"to": "rematch_lobby", "locators": [{"word": "continue"}, {"word": "ok"}]}]},
        {"id": "game_over", "cls": "CGameOverScreen", "role": "end", "priority": 50,
         "exits": [{"to": "menu", "locators": [{"name": "^Home$"}, {"word": "home"}]},
                   {"to": "rematch_lobby", "locators": [{"word": "continue"}, {"word": "ok"}]}]},
        {"id": "rules_popup", "cls": "CRuleSetPopup", "role": "popup_rules", "priority": 100,
         "exits": [{"to": "dismiss", "locators": [{"name": "^Continue$"}, {"word": "continue"}, {"word": "x"},
                                                  {"word": "close"}, {"name": r"close|exit"}, {"word": "ok"}],
                    "why": "its Continue (A1; never DontShowCheck; modal: swallows clicks)"}],
         "notes": "arena match start: FREE POWERUPS / USE WISELY", "seen": ["e10_match1", "e10_match3"]},
        {"id": "events_panel", "cls": "CEventsPanelPopup", "role": "popup_news", "priority": 100,
         "exits": [{"to": "dismiss", "locators": _BACK + [{"word": "close"}, {"word": "x"}], "key": "Escape",
                    "why": "its BACK"}],
         "notes": "opens by itself ~4 s after the main menu", "seen": ["e4_armed1"]},
        {"id": "cross_promo", "cls": "CCrossPromoPopup", "role": "popup_news", "priority": 100,
         "exits": [{"to": "dismiss", "locators": _BACK + [{"word": "close"}, {"word": "x"}], "key": "Escape",
                    "why": "its BACK"}],
         "notes": "after a match's HOME / BACK", "seen": ["e10_match3", "bench_1"]},
        {"id": "disconnect", "cls": "CDisconnectScreen", "role": "popup_disconnect", "priority": 110,
         "exits": [{"to": "menu", "locators": [{"name": "^Ok$"}, {"word": "ok"}, {"word": "continue"},
                                               {"word": "close"}],
                    "why": "Ok (A1; never its Quit), then the main menu"}],
         "notes": "connection lost (memscreen DISCONNECT)"},
        {"id": "login", "cls": "CLoginScreen", "role": "popup_disconnect", "priority": 120, "stop": True,
         "notes": "a login prompt: the run stops (memscreen LOGIN)"},
        {"id": "already_online", "cls": "CAlreadyOnlineScreen", "role": "popup_disconnect", "priority": 120,
         "stop": True, "notes": "another session online: the run stops (memscreen LOGIN)"},
        {"id": "confirmation", "cls": "CConfirmationScreen", "role": "popup_generic", "priority": 90,
         "exits": [{"to": "dismiss", "locators": [{"word": "no"}, {"word": "cancel"}, {"word": "close"},
                                                  {"word": "back"}], "key": "Escape",
                    "why": "a confirmation the goal did not ask for: NO"}],
         "notes": "SURRENDER? NO / YES (leave_match answers YES itself)"},
        {"id": "alert", "cls": "CAlertScreen", "role": "popup_generic", "priority": 90,
         "exits": [{"to": "dismiss", "locators": [{"word": "ok"}, {"word": "close"}, {"word": "continue"}],
                    "key": "Escape"}], "notes": "memscreen POPUP"},
        {"id": "generic_info", "cls": "CGenericInfoScreen", "role": "popup_generic", "priority": 90,
         "exits": [{"to": "dismiss", "locators": [{"word": "ok"}, {"word": "close"}, {"word": "continue"}],
                    "key": "Escape"}], "notes": "memscreen POPUP"},
        {"id": "reward_family", "cls_pattern": r"(Reward|LevelUp|RankUp|Medallion|Daily|Prize|Chest|Unlock)\w*(Popup|Screen)$",
         "role": "popup_reward", "priority": 95,
         "exits": [{"to": "dismiss", "locators": [{"word": "collect"}, {"word": "claim"}, {"word": "continue"},
                                                  {"word": "ok"}, {"word": "close"}, {"word": "x"}],
                    "key": "Escape"}],
         "notes": "level-up / medallion / daily reward popups (no class seen yet: a family pattern)"},
        {"id": "popup_family", "cls_pattern": r"Popup$", "role": "popup_generic", "priority": 80,
         "exits": [{"to": "dismiss", "locators": [{"word": w} for w in RECOVERY_WORDS], "key": "Escape"}],
         "notes": "any other *Popup class: the generic words"},
        {"id": "settings", "cls": "CSettingsScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK + [{"word": "close"}, {"word": "x"}], "key": "Escape"}],
         "notes": "settings left open (calibration run)"},
        {"id": "leaderboard", "cls": "CLeaderboardScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK, "key": "Escape"}]},
        {"id": "player_stats", "cls": "CPlayerStatsScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK, "key": "Escape"}]},
        {"id": "social_play", "cls": "CSocialPlayScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK, "key": "Escape"}], "notes": "friends / private lobby"},
        {"id": "replay_list", "cls": "Replays::CReplaySelectScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK, "key": "Escape"}], "notes": "Battles TV"},
        {"id": "spectate_wait", "cls": "CSpectateWaitScreen", "role": "menu_sub", "priority": 20,
         "exits": [{"to": "menu", "locators": _BACK, "key": "Escape"}]},
        {"id": "spectator_hud", "cls": "CSpectatorHudScreen", "role": "menu_sub", "priority": 45,
         "exits": [{"to": "menu", "locators": _BACK + [{"word": "exit"}, {"word": "home"}], "key": "Escape"}]},
    ],
    "widgets": {
        # the lobby (lobby_loadout.png; A1's inventory): the picker's cards are CTowerButton widgets whose inner
        # button is named "Tower" (the tower in the CTowerButton's extra.tower / extra.icon), the loadout slots the
        # same with "TowerLoadout" (an empty one: extra.empty, icon bonus_tower_question_mark); a card / slot is told
        # by its tower (navigator2: the inner button's parent), never by position. No picker container is named:
        # the cards are found directly. The chevrons NextPage / PrevPage, READY (CFlashingButton Ready of
        # CLobbyModule_Loadout), CONFIRM (CLobbyModule_MapSelect), QUIT
        "picker": [],
        "picker_card": [{"name": "^Tower$"}],
        "loadout_slot": [{"name": "^TowerLoadout$"}],
        "picker_next": [{"name": "^NextPage$"},
                        {"name": r"(right|next).*(arrow|chevron|button)|(arrow|chevron).*(right|next)"}],
        "picker_prev": [{"name": "^PrevPage$"},
                        {"name": r"(left|prev).*(arrow|chevron|button)|(arrow|chevron).*(left|prev)"}],
        "ready": [{"name": "^Ready$"}, {"text": r"^\s*ready!?\s*$"}, {"name": r"ready"}],
        "confirm": [{"name": "^Confirm$"}, {"text": r"^\s*confirm\s*$"}, {"name": r"confirm"}],
        # no countdown name is known (a bare number text would also match other labels: not guessed); the pick
        # budget (NavConfig.lobby_pick_budget_s) bounds the lobby instead
        "lobby_timer": [{"name": r"timer|countdown|clock"}],
        "room_title": [{"cls": "^CTextObject$"}],
        # the room carousel (CRoomSelectScreen): its chevrons and enter buttons are UNNAMED CSpriteChangeButtons
        # (named: Back, Leaderboard, Upgrades, Deck). navigator2 finds a card by its title text, the enter button
        # inside the title's card (else the unnamed button nearest below the title) and the chevrons by position
        # (the unnamed buttons left / right of every card); these locators come first when a build names them
        "room_enter": [{"cls": "^CSpriteChangeButton$", "name": "^$"}, {"text": r"enter|entry"},
                       {"name": r"enter|entry|play"}],
        "room_next": [{"name": r"(right|next).*(arrow|chevron|button)|(arrow|chevron).*(right|next)"}],
        "room_prev": [{"name": r"(left|prev).*(arrow|chevron|button)|(arrow|chevron).*(left|prev)"}],
        "practice": [{"name": "^Practice$"}, {"text": r"practice"}, {"name": r"practice"}],
        # the HUD's Quit flag (CColouredButton Quit of CGameHudScreen_Tablet)
        "quit_flag": [{"name": "^Quit$"}, {"text": r"^\s*quit\??\s*$"}, {"name": r"quit"}],
        # CConfirmationScreen's buttons have no static names: by text, else navigator2's position fallback (logged)
        "quit_yes": [{"word": "yes"}, {"word": "surrender"}, {"word": "ok"}],
        "end_home": [{"name": "^Home$"}, {"word": "home"}, {"name": r"home"}],
        "end_continue": [{"word": "continue"}, {"word": "ok"}],
        # never pressed by the generic recovery (screens_spec.json keeps the full list)
        "recovery_never": [{"text": r"buy|purchase|get\s*it|download|watch|spin|unlock|join|accept|yes|surrender|"
                                    r"upgrades"},
                           {"name": r"buy|purchase|store|download|get_now|ad_boost|spin_button|join_button|"
                                    r"accept_invite|^Open$|^Rematch$|^Quit$|^DontShowCheck$"}],
    },
}
