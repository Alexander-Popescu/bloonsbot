"""Which screen is the game on (detector), and where are its buttons (automatic discovery).  [IO]

Design: ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1b.2 (detector, screen route) and section 2 (discovery).

**Detector.** One screenshot (``QuartzCapture.grab``) -> :class:`Detection`. Each state has a template set
(:class:`StateSpec`): mandatory *groups* (a group is satisfied when any of its alternatives is found), templates
that must be *absent*, and a *priority* (overlays such as popups sit over another screen and win over it). A
template counts as found at masked NCC >= 0.6 (``layout.py:40``), searched multi-scale at 0.8-1.25 of the UI scale
(the client scales its UI with the window). The UI scale is frame px per canonical px (2 px per logical unit, the
art's resolution); by default it is guessed from the frame (the 480x320 logical screen fills the window) and can be
pinned from a discovered click map (:func:`ui_scale_of`). Matching runs on the frame reduced to ``work_k`` px per
canonical px (latency is irrelevant here, but a detection should stay under a second), discovery refines each
button at full resolution.

Decision: candidates = states whose groups are all satisfied and whose absent templates are not found; keep the
highest priority; drop a candidate whose groups are a strict subset of another candidate's (more evidence wins:
``SPECTATE_WAIT`` = spinner + back beats ``LOADING`` = spinner); exactly one left -> that state, else ``UNKNOWN``
(nothing found, or a tie). Word groups (``TemplateRef`` with a font: the game's bitmap fonts rendered like
``readers/text.py`` does) are the second vote where the art is shared between screens (``back_icon`` is on every
menu); they are only evaluated for a state whose sprite groups are already satisfied, or that has only words.

In ``SPECTATING`` the detector can also locate both map fields (``calibrate.calibrate_fields``) for the map the
ring's ``setup`` record names, as the sanity check that a match is on screen (``Detection.fields``).

**Templates.** Sprites resolve by ``atlas/name`` through ``assets_local/manifest.json`` (``frames``; the same name can
exist in several atlases: ``lobby_screen/play_icon`` is not ``in_game_hud/play_icon``), never across atlases. Today
only the gameplay atlases are extracted (``assets_local/hud``); ``lobby_screen`` and the other menu atlases appear
after the coordinator's one-off D0 dump (``extract_assets.py --all-atlases``). A state whose mandatory groups have
no resolvable template is simply never a candidate. User rule (2026-10-25): medals, badges, prestige and flag art
are never templates (``templates_index.is_forbidden``; :class:`TemplateRef` refuses them).

The state and button tables below are the design's first guess from the scene files and the binary's symbols;
D1 / D2 / D3 (section 5) confirm or correct them, and both tables round-trip through JSON
(:func:`specs_to_json` / :func:`specs_from_json`) so a correction is a data change.

**Discovery** (:func:`discover`): screenshots of one or more states -> a :class:`~bloonsim.btv.clickmap.ClickMap`
(entries in window points, ``frame_size``, the window, the template and score of each button) plus the denylist
(every match of the matchmaking buttons) and :func:`find_rows` / :func:`discover_rows` for the list screens'
row rectangles. :func:`draw_overlay` draws what was found for the reviewer. Nothing here captures, clicks or launches
anything: the caller passes frames.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence

import numpy as np

from bloonsim.btv.clickmap import ClickEntry, ClickMap, ClickMapError, DenyRegion, WindowSize
from bloonsim.btv.templates_index import SceneButton, TemplateRef, word
from bloonsim.screen.imaging import gray, resize
from bloonsim.screen.templates import Correlator, best, peaks

# ------------------------------------------------------------------------------------------------------------------
# states
# ------------------------------------------------------------------------------------------------------------------

MAIN_MENU = "MAIN_MENU"
LEADERBOARD = "LEADERBOARD"
PLAYER_STATS = "PLAYER_STATS"
REPLAY_LIST = "REPLAY_LIST"
SPECTATE_WAIT = "SPECTATE_WAIT"
SPECTATING = "SPECTATING"
END_GAME = "END_GAME"
POPUP = "POPUP"
NEWS = "NEWS"
DISCONNECT = "DISCONNECT"
LOADING = "LOADING"
LOGIN = "LOGIN"
UNKNOWN = "UNKNOWN"
STATES = (MAIN_MENU, LEADERBOARD, PLAYER_STATS, REPLAY_LIST, SPECTATE_WAIT, SPECTATING, END_GAME, POPUP, NEWS,
          DISCONNECT, LOADING, LOGIN)

#: canonical size of the client's 480x320 logical screen (2 px per unit)
CANON_SCREEN = (960.0, 640.0)
MIN_SCORE = 0.6  # layout.py:40
OVERLAY_SCORE = 0.75  # states of priority > 0 (popups, end screen, disconnect, login)
SCALE_MULTS = (0.8, 0.9, 1.0, 1.12, 1.25)  # design 1b.2: 0.8-1.25
#: the font menu words are matched in until D2 fits it (TextReader.best_size on the D2 screenshots)
WORD_FONT = "oetztype_24_black_stroke"
#: the "BATTLES NEWS" title of the news panel (dry run 0, 2026-10-26: 0.81-0.85 on the three news frames, <= 0.45 on
#: the menu frames; ``oetztype_24_black_stroke`` scores 0.76-0.85 / <= 0.59)
NEWS_FONT = "oetztype_30_black_stroke"
#: the UILayout scene the news title banner is drawn from (``templates_index`` checks the sprites in the tests)
NEWS_SCENE = "Notifications/notification_title"


def T(key: str) -> TemplateRef:
    return TemplateRef.parse(key)


@dataclass(frozen=True, slots=True)
class StateSpec:
    """How one screen state is recognised (see the module docstring for the decision rule)."""

    name: str
    groups: tuple[tuple[TemplateRef, ...], ...]
    absent: tuple[TemplateRef, ...] = ()
    priority: int = 0
    min_score: float | None = None
    #: an absent template vetoes the state only when clearly present (a smooth shape such as blue_hud_bg scores
    #: ~0.6 on a menu panel; the real one scores > 0.95)
    absent_score: float = 0.8

    def refs(self) -> list[TemplateRef]:
        out: list[TemplateRef] = []
        for g in self.groups:
            for r in g:
                if r not in out:
                    out.append(r)
        for r in self.absent:
            if r not in out:
                out.append(r)
        return out

    def to_json(self) -> dict:
        return {"groups": [[r.key for r in g] for g in self.groups], "absent": [r.key for r in self.absent],
                "priority": self.priority, "min_score": self.min_score, "absent_score": self.absent_score}

    @classmethod
    def from_json(cls, name: str, d: Mapping) -> "StateSpec":
        return cls(name, tuple(tuple(T(k) for k in g) for g in d.get("groups") or ()),
                   tuple(T(k) for k in d.get("absent") or ()), int(d.get("priority") or 0),
                   None if d.get("min_score") is None else float(d["min_score"]),
                   float(d.get("absent_score") if d.get("absent_score") is not None else 0.8))


_BTV = T("lobby_screen/battles_tv_icon")
_PLAY_LOBBY = T("lobby_screen/play_icon")
_BACK = T("lobby_screen/back_icon")
_SPINNER = T("shared_sheet/loading_spinner_shared")
_HUD_BG = T("in_game_hud/blue_hud_bg")
_HUD_PLAY = T("in_game_hud/play_icon")
_HUD_PAUSE = T("in_game_hud/pause_icon")
_HUD_HOME = T("in_game_hud/home_icon")
_HUD_FF = T("in_game_hud/ff_icon")
_WIN = T("in_game_pop_ups/winner_banner")
_LOSE = T("in_game_pop_ups/loser_banner")
_CLOSE = T("in_game_hud/close_button")
_OK_POP = T("in_game_pop_ups/ready_icon")
_OK_LOBBY = T("lobby_screen/ready_icon")
_NO_POP = T("in_game_pop_ups/quit_icon")
_BROKEN = T("in_game_hud/connection_broken_icon")
#: the leaderboard tab icons (strings in the binary; atlas unknown until the D0 dump -> resolved by name)
_LB_GLOBAL = T("leaderboard_global_icon")
_LB_FRIENDS = T("leaderboard_friends_icon")
_LB_LOCAL = T("leaderboard_local_icon")
_LB_WEEKLY = T("lobby_screen/weekly_icon")
#: the news panel's title banner (``Notifications/notification_title.json``: the mid slice stretched 15.5x between
#: two end caps; the stretched band is mostly covered by the title, so the unstretched slices are the templates)
_NEWS_MID = T("lobby_screen/news_title_banner_mid")
_NEWS_END = T("lobby_screen/news_title_banner_end")


def _words(*texts: str, font: str = WORD_FONT) -> tuple[TemplateRef, ...]:
    return tuple(word(t, font) for t in texts)


def default_states(font: str = WORD_FONT) -> dict[str, StateSpec]:
    """The design's state table (1b) as template sets. ``leaderboard_header`` (a 43.5x stretched slice) and the
    badge list of the stats screen are not used: the first is shape-less, the second is badge art (user rule)."""
    s = [
        StateSpec(MAIN_MENU, ((_BTV,), (_PLAY_LOBBY,)), (_HUD_BG,)),
        StateSpec(LEADERBOARD, ((_LB_GLOBAL, _LB_FRIENDS, _LB_LOCAL), (_BACK,)), (_HUD_BG,)),
        StateSpec(PLAYER_STATS, ((_BACK,), _words("Matches", "Replays", font=font)), (_HUD_BG,)),
        StateSpec(REPLAY_LIST, ((_BACK,), _words("Popular", "Recent", font=font)), (_HUD_BG,)),
        StateSpec(SPECTATE_WAIT, ((_BACK,), (_SPINNER,)), (_HUD_BG,)),
        StateSpec(SPECTATING, ((_HUD_BG,), (_HUD_PLAY, _HUD_PAUSE))),
        # both name banners (banner_name_winner / _loser): the red loser banner alone is a flat band that a
        # menu panel's edge can imitate
        # overlays win over the screen under them, so one look-alike would flip the state: they need 0.75
        # (synthetic sweep, 25 backgrounds x 3 scales: true matches >= 0.84, look-alikes <= 0.67)
        StateSpec(END_GAME, ((_WIN,), (_LOSE,)), priority=1, min_score=OVERLAY_SCORE),
        StateSpec(POPUP, ((_CLOSE, _OK_POP, _OK_LOBBY),), priority=2, min_score=OVERLAY_SCORE),
        # the "BATTLES NEWS" panel the client opens by itself ~3 s after the main menu appears (dry run 0,
        # 2026-10-26): an overlay over a MAIN_MENU that may still match underneath, so it wins like a popup. The
        # banner slices are plain blue strips (0.82-0.93 on menu buttons too) and back_icon is on every list screen:
        # the title word is the vote that tells the panel apart (design 1b.2, words as the second vote)
        StateSpec(NEWS, ((_NEWS_MID, _NEWS_END), (_BACK,), _words("BATTLES NEWS", font=NEWS_FONT)), priority=2,
                  min_score=OVERLAY_SCORE),
        StateSpec(DISCONNECT, ((_BROKEN,),), priority=3, min_score=OVERLAY_SCORE),
        StateSpec(LOADING, ((_SPINNER,),), (_HUD_BG,)),
        StateSpec(LOGIN, (_words("Sign In", "Log In", "Login", font=font),), priority=3, min_score=OVERLAY_SCORE),
    ]
    return {x.name: x for x in s}


DEFAULT_STATES: dict[str, StateSpec] = default_states()


@dataclass(frozen=True, slots=True)
class ButtonSpec:
    """A button to discover: the best of ``templates`` (alternatives) is its rectangle. ``scene`` names the
    UILayout scene the first template comes from (``templates_index`` checks it in the tests). ``region``: where
    the button's centre may lie, ``(x0, y0, x1, y1)`` as fractions of the frame (None = anywhere); a better match
    outside it is ignored (the popup's own buttons, not the same icon on the dimmed screen behind it)."""

    templates: tuple[TemplateRef, ...]
    scene: str | None = None
    region: tuple[float, float, float, float] | None = None

    def to_json(self) -> dict:
        d: dict = {"templates": [r.key for r in self.templates], "scene": self.scene}
        if self.region is not None:
            d["region"] = list(self.region)
        return d

    @classmethod
    def from_json(cls, d: Mapping) -> "ButtonSpec":
        reg = d.get("region")
        return cls(tuple(T(k) for k in d.get("templates") or ()), d.get("scene"),
                   None if reg is None else tuple(float(v) for v in reg))  # type: ignore[arg-type]


def B(*keys: str | TemplateRef, scene: str | None = None,
      region: tuple[float, float, float, float] | None = None) -> ButtonSpec:
    return ButtonSpec(tuple(T(k) if isinstance(k, str) else k for k in keys), scene, region)


#: where a popup's buttons may lie (fractions of the frame): the centred panel. Dry run 1 (2026-10-27, shot 0004,
#: the "Quit Bloons TD Battles?" prompt): ``quit_icon`` scored 0.91 on the main menu's crossed-hammers icon top-left
#: (dimmed behind the prompt) and 0.79 on the prompt's NO button; without the region POPUP.no was learned top-left.
POPUP_REGION = (0.15, 0.15, 0.85, 0.95)


def default_buttons(font: str = WORD_FONT) -> dict[str, dict[str, ButtonSpec]]:
    """Design 1b.1's buttons that a template finds. Rows (``row[i]``) and the list areas (``scroll_down``) come
    from :func:`discover_rows`; ``REPLAY_LIST.search_field`` has no known art (D2: hand entry or a word)."""
    back = B(_BACK, scene="Main Menu/back_button")
    ok = B(_OK_POP, _OK_LOBBY, scene="In Game Pop Ups/ingame_ok_button")
    return {
        MAIN_MENU: {"battles_tv": B(_BTV, scene="Main Menu/battles_tv_button"),
                    "leaderboards": B(_LB_WEEKLY, scene="Main Menu/leaderboards_button")},
        LEADERBOARD: {"tab[global]": B(_LB_GLOBAL), "tab[friends]": B(_LB_FRIENDS), "tab[local]": B(_LB_LOCAL),
                      "tab[weekly]": B(_LB_WEEKLY), "back": back},
        PLAYER_STATS: {"replays": B(*_words("Matches", "Replays", font=font)), "back": back},
        REPLAY_LIST: {"category[popular]": B(*_words("Popular", font=font)),
                      "category[recent]": B(*_words("Recent", font=font)), "back": back},
        SPECTATE_WAIT: {"back": back},
        SPECTATING: {"home": B(_HUD_HOME, scene="Battles TV/home_button"),
                     "fast_forward": B(_HUD_FF, scene="Battles TV/fast_forward_button"),
                     "play": B(_HUD_PLAY), "pause": B(_HUD_PAUSE, scene="Battles TV/play_pause_button")},
        END_GAME: {"home": B(T("in_game_pop_ups/home_icon"), scene="In Game Pop Ups/ingame_home_button"),
                   "continue": ok},
        # the quit prompt (escape on the main menu) is a POPUP: NO = the crossed-hammers ``quit_icon`` left of "NO",
        # YES = the tick (``ready_icon``, also ``ok`` / ``yes``); ``in_game_hud/close_button`` is the HUD's own X
        # button, a different sprite (0.64 on the NO button)
        POPUP: {"ok": B(*ok.templates, scene=ok.scene, region=POPUP_REGION),
                "yes": B(*ok.templates, scene=ok.scene, region=POPUP_REGION),
                "close": B(_CLOSE, region=POPUP_REGION),
                "no": B(_NO_POP, scene="In Game Pop Ups/ingame_no_button", region=POPUP_REGION)},
        NEWS: {"back": back},  # the big BACK button bottom-left (green arrow on a round button)
        DISCONNECT: {"ok": ok},
    }


DEFAULT_BUTTONS: dict[str, dict[str, ButtonSpec]] = default_buttons()


@dataclass(frozen=True, slots=True)
class DenySpec:
    """A matchmaking button no click may ever land on (design 1b.4)."""

    scene: str
    template: TemplateRef

    def to_json(self) -> dict:
        return {"scene": self.scene, "template": self.template.key}


#: the key sprite of each denylisted ``UILayout/Main Menu`` scene (from the scene files; test_screenstate checks
#: the table against them). Body-only scenes (``arena_button_left/right``) are found by their body.
DENY: tuple[DenySpec, ...] = (
    DenySpec("Main Menu/play_button", _PLAY_LOBBY),
    DenySpec("Main Menu/quick_play_button", _PLAY_LOBBY),
    DenySpec("Main Menu/join_battle_button", T("lobby_screen/join_battle_icon")),
    DenySpec("Main Menu/create_battle_button", T("lobby_screen/create_battle_icon")),
    DenySpec("Main Menu/arena_button", T("main_menu/icon_championship")),
    DenySpec("Main Menu/arena_button_left", T("main_menu/large_button_tab_championship")),
    DenySpec("Main Menu/arena_button_right", T("main_menu/large_button_tab_right_championship")),
    DenySpec("Main Menu/assault_mode_button", T("lobby_screen/assault_icon")),
    DenySpec("Main Menu/assault_mode_button_flip", T("lobby_screen/assault_icon")),
)


def specs_to_json(states: Mapping[str, StateSpec] | None = None,
                  buttons: Mapping[str, Mapping[str, ButtonSpec]] | None = None) -> dict:
    states = DEFAULT_STATES if states is None else states
    buttons = DEFAULT_BUTTONS if buttons is None else buttons
    return {"states": {k: v.to_json() for k, v in states.items()},
            "buttons": {s: {b: v.to_json() for b, v in bs.items()} for s, bs in buttons.items()}}


def specs_from_json(d: Mapping) -> tuple[dict[str, StateSpec], dict[str, dict[str, ButtonSpec]]]:
    states = {k: StateSpec.from_json(k, v) for k, v in (d.get("states") or {}).items()}
    buttons = {s: {b: ButtonSpec.from_json(v) for b, v in bs.items()} for s, bs in (d.get("buttons") or {}).items()}
    return states, buttons


# ------------------------------------------------------------------------------------------------------------------
# template sources
# ------------------------------------------------------------------------------------------------------------------

class TemplateSource(Protocol):
    def get(self, ref: TemplateRef) -> np.ndarray | None:
        """RGBA (HxWx4 uint8) at canonical scale (2 px per unit), without the ref's scene scale; None if absent."""


class ArtTemplates:
    """Templates from ``assets_local`` (``screen.art.Art``): sprites by ``atlas/name`` (no cross-atlas fallback),
    words rendered in the named bitmap font."""

    def __init__(self, art: Any = None) -> None:
        if art is None:
            from bloonsim.screen.art import default_art

            art = default_art()
        self.art = art
        self._cache: dict[str, np.ndarray | None] = {}

    def get(self, ref: TemplateRef) -> np.ndarray | None:
        k = TemplateRef(ref.name, ref.atlas, ref.font).key
        if k in self._cache:
            return self._cache[k]
        self._cache[k] = out = self._load(ref)
        return out

    def _load(self, ref: TemplateRef) -> np.ndarray | None:
        if ref.font is not None:
            from bloonsim.screen.readers.text import render_text

            fa = self.art.font(ref.font)
            if fa is None:
                return None
            rgba, _base = render_text(fa, ref.name)
            return rgba if rgba.size and (rgba[..., 3] > 127).sum() >= 4 else None
        m = self.art.manifest or {}
        frames = m.get("frames") or {}
        if ref.atlas:
            info = frames.get(f"{ref.atlas}/{ref.name}")
        else:
            fk = (m.get("frame_index") or {}).get(ref.name)
            info = frames.get(fk) if fk else None
        if not info or not info.get("file") or self.art.root is None:
            return None
        p = Path(self.art.root) / info["file"]
        if not p.is_file():
            return None
        from bloonsim.screen.imaging import load_png

        return load_png(p, "RGBA")

    def available(self, ref: TemplateRef) -> bool:
        return self.get(ref) is not None


class DictTemplates:
    """Templates from a mapping ``key -> RGBA`` (tests, hand-supplied crops); falls back to ``fallback``."""

    def __init__(self, items: Mapping[str, np.ndarray], fallback: TemplateSource | None = None) -> None:
        self.items = {T(k).key if isinstance(k, str) else k.key: v for k, v in items.items()}
        self.fallback = fallback

    def get(self, ref: TemplateRef) -> np.ndarray | None:
        v = self.items.get(TemplateRef(ref.name, ref.atlas, ref.font).key)
        if v is None and self.fallback is not None:
            v = self.fallback.get(ref)
        return v


# ------------------------------------------------------------------------------------------------------------------
# detection
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Hit:
    """A template match in frame px: top-left ``x, y``, size ``w, h``; ``scale`` = frame px per canonical px."""

    template: str
    x: float
    y: float
    w: float
    h: float
    score: float
    scale: float

    @classmethod
    def make(cls, template: str, x, y, w, h, score, scale) -> "Hit":
        return cls(str(template), float(x), float(y), float(w), float(h), float(score), float(scale))

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return self.x, self.y, self.w, self.h

    def to_json(self) -> dict:
        return {"template": self.template, "x": round(self.x, 2), "y": round(self.y, 2), "w": round(self.w, 2),
                "h": round(self.h, 2), "score": round(self.score, 4), "scale": round(self.scale, 4)}


@dataclass
class Detection:
    state: str
    reason: str
    candidates: tuple[str, ...]
    hits: dict[str, Hit]  # best hit of every template evaluated (found or not)
    found: frozenset[str]  # template keys at or above the threshold
    frame_size: tuple[int, int]
    ui_scale: float
    fields: Any = None  # FrameGeometry when SPECTATING and a map was given and both fields were found
    fields_error: str | None = None

    @property
    def known(self) -> bool:
        return self.state != UNKNOWN

    def score(self, ref: TemplateRef | str) -> float:
        h = self.hits.get(T(ref).key if isinstance(ref, str) else ref.key)
        return 0.0 if h is None else h.score

    def to_json(self) -> dict:
        """One JSONL row for the session log (design 1e: every detector vote)."""
        return {"state": self.state, "reason": self.reason, "candidates": list(self.candidates),
                "found": sorted(self.found), "scores": {k: round(h.score, 3) for k, h in sorted(self.hits.items())},
                "frame_size": list(self.frame_size), "ui_scale": round(self.ui_scale, 4),
                "fields": None if self.fields is None else self.fields.to_json(), "fields_error": self.fields_error}


def auto_ui_scale(frame_size: tuple[int, int]) -> float:
    """Frame px per canonical px if the 480x320 logical screen fills the frame (letterboxed: the smaller ratio)."""
    w, h = frame_size
    return max(1e-3, min(w / CANON_SCREEN[0], h / CANON_SCREEN[1]))


def ui_scale_of(click_map: ClickMap) -> float | None:
    """The UI scale the click map's buttons matched at (median), to pin a detector to it."""
    s = sorted(e.scale for st in click_map.entries.values() for e in st.values() if e.scale > 0)
    return None if not s else float(s[len(s) // 2])


@dataclass(frozen=True, slots=True)
class _Var:
    """One template at one scale: luma, mask, rgb (float32); ``pad`` px of ring around a flat silhouette."""

    lum: np.ndarray
    mask: np.ndarray
    rgb: np.ndarray
    pad: int
    flat: bool


class _Work:
    """One frame prepared for matching: full-res luma, the reduced copy, and its correlator."""

    def __init__(self, frame: np.ndarray, ui: float, work_k: float) -> None:
        self.frame = frame
        self.full = gray(frame) if frame.ndim == 3 else frame.astype(np.float32)
        self.H, self.W = self.full.shape
        self.ui = ui
        self.d = min(1.0, work_k / ui) if ui > 0 else 1.0
        self.small = self.full if self.d >= 0.999 else resize(
            self.full.astype(np.float32), (max(1, int(round(self.W * self.d))), max(1, int(round(self.H * self.d)))),
            "box")
        self.cor: Correlator | None = None
        self.cor_shape = (0, 0)
        self._rgb: np.ndarray | None = None

    @property
    def small_rgb(self) -> np.ndarray:
        """The frame's RGB at work resolution (float32), for the colour check."""
        if self._rgb is None:
            rgb = self.frame[..., :3].astype(np.float32) if self.frame.ndim == 3 else \
                np.repeat(self.frame.astype(np.float32)[..., None], 3, axis=2)
            self._rgb = rgb if self.d >= 0.999 else resize(rgb, (self.small.shape[1], self.small.shape[0]), "box")
        return self._rgb

    def correlator(self, max_shape: tuple[int, int]) -> Correlator:
        if self.cor is None or max_shape[0] > self.cor_shape[0] or max_shape[1] > self.cor_shape[1]:
            self.cor_shape = (max(max_shape[0], self.cor_shape[0]), max(max_shape[1], self.cor_shape[1]))
            self.cor = Correlator(self.small, self.cor_shape)
        return self.cor


class Detector:
    """Screen-state detector + template locator (see the module docstring).

    ``ui_scale``: frame px per canonical px (None: :func:`auto_ui_scale` per frame); ``mults``: the multi-scale
    band around it; ``work_k``: canonical px -> work px for the coarse search."""

    def __init__(self, states: Mapping[str, StateSpec] | None = None, templates: TemplateSource | None = None, *,
                 ui_scale: float | None = None, mults: Sequence[float] = SCALE_MULTS, min_score: float = MIN_SCORE,
                 work_k: float = 0.5, colour_check: bool = True) -> None:
        self.states = dict(DEFAULT_STATES if states is None else states)
        self.colour_check = bool(colour_check)
        self.templates = templates if templates is not None else ArtTemplates()
        self.ui_scale = ui_scale
        self.mults = tuple(float(m) for m in mults)
        self.min_score = float(min_score)
        self.work_k = float(work_k)
        self._var: dict[tuple[str, int, int], _Var | None] = {}

    # ---- templates ----
    def rgba(self, ref: TemplateRef) -> np.ndarray | None:
        return self.templates.get(ref)

    def resolvable(self, ref: TemplateRef) -> bool:
        return self.rgba(ref) is not None

    def _variant(self, ref: TemplateRef, scale: float) -> "_Var | None":
        """``ref`` resized by ``scale`` (template px -> image px, times the scene scale), ready to correlate.

        A flat silhouette (one colour inside its alpha: ``ready_icon``, ``quit_icon``) has no luma structure for a
        masked NCC; it is matched as its shape instead: the mask grows by a ring of ``pad`` px whose template value
        contrasts with the icon (dark around a light icon, light around a dark one), and the colour check is
        skipped for it."""
        rgba = self.rgba(ref)
        if rgba is None:
            return None
        h0, w0 = rgba.shape[:2]
        tw, th = int(round(w0 * ref.sx * scale)), int(round(h0 * ref.sy * scale))
        key = (ref.key, tw, th)
        if key in self._var:
            return self._var[key]
        out = None
        if tw >= 4 and th >= 4:
            t = resize(rgba, (tw, th), "box" if scale * min(ref.sx, ref.sy) < 1 else "bilinear")
            mask = t[..., 3] > 127
            if mask.sum() >= 8:
                lum = gray(t).astype(np.float32)
                rgb = t[..., :3].astype(np.float32)
                if float(lum[mask].std()) > 1.0:
                    out = _Var(lum, mask, rgb, 0, False)
                else:
                    from scipy.ndimage import binary_dilation

                    pad = max(2, int(round(0.12 * min(tw, th))))
                    inside = float(lum[mask].mean())
                    ring = 0.0 if inside >= 128 else 255.0
                    L = np.full((th + 2 * pad, tw + 2 * pad), ring, np.float32)
                    M = np.zeros(L.shape, bool)
                    M[pad:pad + th, pad:pad + tw] = mask
                    M = binary_dilation(M, iterations=pad)
                    L[pad:pad + th, pad:pad + tw][mask] = inside
                    R = np.repeat(L[..., None], 3, axis=2)
                    out = _Var(L, M, R, pad, True)
        if len(self._var) > 6000:
            self._var.clear()
        self._var[key] = out
        return out

    @staticmethod
    def _hit(ref: TemplateRef, x: float, y: float, v: "_Var", div: float, score: float, s_frame: float) -> Hit:
        """A hit of the sprite itself (the flat-silhouette ring removed), ``div`` = image px per frame px."""
        h, w = v.lum.shape
        p = v.pad
        return Hit.make(ref.key, (x + p) / div, (y + p) / div, (w - 2 * p) / div, (h - 2 * p) / div, score, s_frame)

    def _colour(self, img_rgb: np.ndarray, ref: TemplateRef, x: float, y: float, score: float,
                v: "_Var") -> float:
        """``min(luma NCC, joint-RGB NCC at the same place)`` for a sprite: luma NCC is blind to hue (the red
        ``loser_banner`` matches the blue ``blue_hud_bg``'s outline at 0.88); the joint NCC over the three channels,
        centred by one common mean, keeps brightness / contrast invariance but not hue. Words (the game tints
        fonts) and flat silhouettes (no colour structure) are exempt."""
        if not self.colour_check or ref.is_word or v.flat:
            return score
        mask, rgb = v.mask, v.rgb
        h, w = mask.shape
        xi, yi = int(round(x)), int(round(y))
        if xi < 0 or yi < 0 or yi + h > img_rgb.shape[0] or xi + w > img_rgb.shape[1]:
            return min(score, -1.0)
        p = img_rgb[yi:yi + h, xi:xi + w][mask].astype(np.float64)
        t = rgb[mask].astype(np.float64)
        p -= p.mean()
        t -= t.mean()
        den = math.sqrt(float((p * p).sum()) * float((t * t).sum()))
        c = float((p * t).sum()) / den if den > 1e-6 else -1.0
        return min(score, c)

    def _ui(self, frame: np.ndarray) -> float:
        return float(self.ui_scale) if self.ui_scale else auto_ui_scale((frame.shape[1], frame.shape[0]))

    def _coarse(self, wk: _Work, refs: Iterable[TemplateRef], mults: Sequence[float] | None = None) -> dict[str, Hit]:
        mults = self.mults if mults is None else mults
        jobs: list[tuple[TemplateRef, float, _Var]] = []
        for ref in refs:
            for m in mults:
                s_frame = wk.ui * m
                v = self._variant(ref, s_frame * wk.d)
                if v is None or v.lum.shape[0] > wk.small.shape[0] or v.lum.shape[1] > wk.small.shape[1]:
                    continue
                jobs.append((ref, s_frame, v))
        out: dict[str, Hit] = {}
        if not jobs:
            return out
        cor = wk.correlator((max(j[2].lum.shape[0] for j in jobs), max(j[2].lum.shape[1] for j in jobs)))
        for ref, s_frame, v in jobs:
            lum, mask = v.lum, v.mask
            sc = cor.ncc(lum, mask)
            m = best(sc)
            if m is None:
                continue
            x, y, score = m.x, m.y, float(m.score)
            if self.colour_check and not ref.is_word and not v.flat:
                # the luma peak may be a hue-mismatched look-alike: score the few best peaks with colour
                cands = peaks(sc, max(0.3, score - 0.3), max(3, int(0.5 * min(lum.shape))))[:4] or \
                    [(int(round(x)), int(round(y)), score)]
                x, y, score = max(((float(px), float(py), self._colour(wk.small_rgb, ref, px, py, s, v))
                                   for px, py, s in cands), key=lambda t: t[2])
            h = self._hit(ref, x, y, v, wk.d, score, s_frame)
            o = out.get(ref.key)
            if o is None or h.score > o.score:
                out[ref.key] = h
        return out

    def _refine(self, wk: _Work, ref: TemplateRef, hit: Hit) -> Hit:
        """The same match at full resolution: +-6 % scale around the coarse one, sub-pixel peak."""
        pad = max(4.0, 0.3 * max(hit.w, hit.h)) + 2.0 / max(wk.d, 1e-3)
        x0, y0 = max(0, int(hit.x - pad)), max(0, int(hit.y - pad))
        x1 = min(wk.W, int(math.ceil(hit.x + hit.w * 1.08 + pad)))
        y1 = min(wk.H, int(math.ceil(hit.y + hit.h * 1.08 + pad)))
        crop = wk.full[y0:y1, x0:x1]
        bestv = hit
        variants = []
        for f in np.arange(0.94, 1.0601, 0.015):
            v = self._variant(ref, hit.scale * float(f))
            if v is not None and v.lum.shape[0] <= crop.shape[0] and v.lum.shape[1] <= crop.shape[1]:
                variants.append((hit.scale * float(f), v))
        if not variants:
            return hit
        cor = Correlator(crop, (max(v.lum.shape[0] for _s, v in variants), max(v.lum.shape[1] for _s, v in variants)))
        rgb = self.frame_rgb(wk)
        first = True
        for s, v in variants:
            m = best(cor.ncc(v.lum, v.mask))
            if m is None:
                continue
            score = self._colour(rgb, ref, x0 + m.x, y0 + m.y, float(m.score), v)
            h = self._hit(ref, x0 + m.x, y0 + m.y, v, 1.0, score, s)
            if first or h.score > bestv.score:
                bestv, first = h, False
        return bestv

    @staticmethod
    def frame_rgb(wk: _Work) -> np.ndarray:
        f = wk.frame
        return f[..., :3] if f.ndim == 3 else np.repeat(f[..., None], 3, axis=2)

    # ---- public: locate ----
    def locate(self, frame: np.ndarray, ref: TemplateRef | str, *, refine: bool = True,
               _wk: _Work | None = None) -> Hit | None:
        """Best match of one template in the frame (any score; compare with ``min_score``)."""
        ref = T(ref) if isinstance(ref, str) else ref
        wk = _wk or _Work(frame, self._ui(frame), self.work_k)
        h = self._coarse(wk, [ref]).get(ref.key)
        if h is None:
            return None
        return self._refine(wk, ref, h) if refine else h

    def locate_all(self, frame: np.ndarray, ref: TemplateRef | str, *, threshold: float | None = None,
                   refine: bool = True, _wk: _Work | None = None) -> list[Hit]:
        """Every match at or above ``threshold`` (non-maximum suppressed across scales; IoU > 0.3 = same)."""
        ref = T(ref) if isinstance(ref, str) else ref
        thr = self.min_score if threshold is None else float(threshold)
        wk = _wk or _Work(frame, self._ui(frame), self.work_k)
        cands: list[Hit] = []
        for m in self.mults:
            s_frame = wk.ui * m
            v = self._variant(ref, s_frame * wk.d)
            if v is None or v.lum.shape[0] > wk.small.shape[0] or v.lum.shape[1] > wk.small.shape[1]:
                continue
            sc = wk.correlator(v.lum.shape).ncc(v.lum, v.mask)
            for x, y, s in peaks(sc, thr, max(3, int(0.6 * min(v.lum.shape)))):
                s = self._colour(wk.small_rgb, ref, x, y, s, v)
                if s >= thr:
                    cands.append(self._hit(ref, x, y, v, wk.d, s, s_frame))
        cands.sort(key=lambda h: -h.score)
        kept: list[Hit] = []
        for h in cands:
            if all(_iou(h.rect, k.rect) <= 0.3 for k in kept):
                kept.append(h)
        if refine:
            kept = [self._refine(wk, ref, h) for h in kept]
        return kept

    # ---- public: detect ----
    def detect(self, frame: np.ndarray, *, map_name: str | None = None, art: Any = None) -> Detection:
        """Classify one frame (RGB HxWx3). ``map_name``: in ``SPECTATING``, also locate both fields of that map."""
        ui = self._ui(frame)
        wk = _Work(frame, ui, self.work_k)
        sprite_refs: list[TemplateRef] = []
        for sp in self.states.values():
            for r in sp.refs():
                if not r.is_word and r not in sprite_refs:
                    sprite_refs.append(r)
        hits = self._coarse(wk, sprite_refs)

        def found(r: TemplateRef, thr: float) -> bool:
            h = hits.get(r.key)
            return h is not None and h.score >= thr

        cands: list[tuple[StateSpec, frozenset]] = []
        for sp in self.states.values():
            thr = self.min_score if sp.min_score is None else sp.min_score
            if not sp.groups or any(found(r, max(thr, sp.absent_score)) for r in sp.absent):
                continue
            sprite_groups = [g for g in sp.groups if not all(r.is_word for r in g)]
            word_groups = [g for g in sp.groups if all(r.is_word for r in g)]
            if not all(any(found(r, thr) for r in g) for g in sprite_groups):
                continue
            if word_groups:
                need = [r for g in word_groups for r in g if r.key not in hits]
                if need:
                    hits.update(self._coarse(wk, need))
                if not all(any(found(r, thr) for r in g) for g in word_groups):
                    continue
            cands.append((sp, frozenset(frozenset(r.key for r in g) for g in sp.groups)))
        thr_all = self.min_score
        found_keys = frozenset(k for k, h in hits.items() if h.score >= thr_all)
        names = tuple(sp.name for sp, _ in cands)
        if not cands:
            state, reason = UNKNOWN, "nothing found" if not found_keys else "no state's template set is complete"
        else:
            top = max(sp.priority for sp, _ in cands)
            pool = [(sp, g) for sp, g in cands if sp.priority == top]
            pool = [(sp, g) for sp, g in pool if not any(g < g2 for _s2, g2 in pool)]
            if len(pool) == 1:
                state, reason = pool[0][0].name, "ok"
            else:
                state, reason = UNKNOWN, "tie: " + ", ".join(sp.name for sp, _ in pool)
        det = Detection(state, reason, names, hits, found_keys, (frame.shape[1], frame.shape[0]), ui)
        if state == SPECTATING and map_name:
            try:
                from bloonsim.screen.calibrate import calibrate_fields

                kw = {"art": art} if art is not None else (
                    {"art": self.templates.art} if isinstance(self.templates, ArtTemplates) else {})
                det.fields, _scores = calibrate_fields(frame, map_name, **kw)
            except Exception as e:  # noqa: BLE001 - reported, the state stands
                det.fields_error = f"{type(e).__name__}: {e}"
        return det

    def calibrate_scale(self, frame: np.ndarray, refs: Sequence[TemplateRef], *, lo: float = 0.35,
                        hi: float = 3.0, step: float = 1.08) -> tuple[float, float]:
        """Wide sweep for the UI scale when the auto guess finds nothing (first discovery on an unknown window):
        the scale whose best ``refs`` have the highest mean score. Returns (ui_scale, mean score)."""
        best_s, best_v = self._ui(frame), -1.0
        n = int(math.ceil(math.log(hi / lo) / math.log(step)))
        for i in range(n + 1):
            s = lo * step ** i
            wk = _Work(frame, s, self.work_k)
            hs = self._coarse(wk, refs, mults=(1.0,))
            if not hs:
                continue
            v = float(np.mean([h.score for h in hs.values()]))
            if v > best_v:
                best_s, best_v = s, v
        return best_s, best_v


# ------------------------------------------------------------------------------------------------------------------
# discovery
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Discovery:
    click_map: ClickMap
    detections: list[Detection] = field(default_factory=list)
    missing: dict[str, list[str]] = field(default_factory=dict)  # state -> buttons not found
    merge: dict[str, list[str]] = field(default_factory=dict)  # ClickMap.merge result
    hits: dict[str, dict[str, Hit]] = field(default_factory=dict)  # state -> button -> best hit (frame px)

    def summary(self) -> dict:
        return {"states": [d.state for d in self.detections], "missing": self.missing, "merge": self.merge,
                "entries": {s: sorted(b) for s, b in self.click_map.entries.items()},
                "denylist": len(self.click_map.denylist)}


def _shots(shots: Iterable[Any]) -> list[tuple[np.ndarray, Any]]:
    out = []
    for s in shots:
        if isinstance(s, np.ndarray):
            out.append((s, None))
        else:
            fr, win = s
            out.append((fr, win))
    return out


def _deny_rect(det: Detector, hit: Hit, spec: DenySpec, scenes: Mapping[str, SceneButton] | None,
               pad: float) -> tuple[float, float, float, float]:
    """The whole button around a matched key sprite: the scene's body sprite when its art is known, else the hit
    padded by ``pad`` of its size on every side."""
    sb = (scenes or {}).get(spec.scene)
    if sb is not None and sb.key is not None and sb.body is not None:
        body = det.rgba(sb.body.ref)
        if body is not None:
            s = hit.scale
            kx, ky = sb.key.offset_px
            bx, by = sb.body.offset_px
            cx, cy = hit.centre
            bcx, bcy = cx - (kx - bx) * s, cy - (ky - by) * s
            bw, bh = body.shape[1] * sb.body.sx * s, body.shape[0] * sb.body.sy * s
            x0, y0 = min(hit.x, bcx - bw / 2), min(hit.y, bcy - bh / 2)
            x1, y1 = max(hit.x + hit.w, bcx + bw / 2), max(hit.y + hit.h, bcy + bh / 2)
            return x0, y0, x1 - x0, y1 - y0
    return hit.x - pad * hit.w, hit.y - pad * hit.h, hit.w * (1 + 2 * pad), hit.h * (1 + 2 * pad)


def _best_in_region(det: Detector, frame: np.ndarray, ref: TemplateRef, region: tuple[float, float, float, float],
                    wk: _Work) -> Hit | None:
    """The best refined match of ``ref`` whose centre lies in ``region`` (fractions of the frame), else None."""
    H, W = frame.shape[:2]
    x0, y0, x1, y1 = region[0] * W, region[1] * H, region[2] * W, region[3] * H
    out: Hit | None = None
    for h in det.locate_all(frame, ref, threshold=det.min_score, refine=True, _wk=wk):
        cx, cy = h.centre
        if x0 <= cx <= x1 and y0 <= cy <= y1 and (out is None or h.score > out.score):
            out = h
    return out


def discover(shots: Iterable[Any], *, detector: Detector | None = None,
             buttons: Mapping[str, Mapping[str, ButtonSpec]] | None = None,
             deny: Sequence[DenySpec] | None = None, expect_state: str | None = None,
             existing: ClickMap | None = None, overwrite: bool = False, scenes: Mapping[str, SceneButton] | None = None,
             deny_pad: float = 0.5, auto_scale: bool = True, button_min_score: float = 0.75,
             state: str | None = None, click_map: "ClickMap | str | Path | None" = None,
             window: Any = None) -> Discovery:
    """Fill a click map from screenshots (D1: several shots of the animated main menu; D2 / D3: one per state).

    ``shots``: frames, or ``(frame, WindowInfo)`` pairs (the window gives the backing scale: entries are in window
    points). Each shot is classified; the buttons of the detected state (or of ``expect_state``) are located and the
    best score over all shots wins; buttons not found at ``min_score`` are listed in ``missing``. Every match of the
    denylisted matchmaking buttons on any shot becomes a deny region tagged with that shot's state. ``existing``:
    the map to extend (``ClickMap.merge`` rules: approval, conflicts). ``scenes``: ``templates_index.build_index()``
    for the button bodies of the deny regions (default: located when the game data is present). With
    ``auto_scale`` and nothing found on the first shot at the guessed UI scale, a wide sweep sets it once.

    A click target is held to a higher bar than a state vote (``button_min_score``, 0.75: a wrong button is a
    wrong click), and two buttons of one state with different templates may not overlap: the lower-scoring one is
    dropped as missing (``in_game_hud/play_icon`` scores ~0.6 on the home icon when the replay is running).

    The session loop's call form (``bloonsim/btv/session.py`` ``_real_discoverer``, D3 ``--discover``) is also
    accepted: ``discover(frame, state=<detected state>, click_map=<path>)``. ``shots`` may be one frame; ``state``
    is ``expect_state`` (``UNKNOWN`` = classify the shot); ``click_map`` as a path is read when it exists, extended
    (``existing``) and written back; as a ``ClickMap`` it is extended in place. ``window``: the capture's
    ``WindowInfo`` for frames given without one (without it, and without an existing map to take the backing scale
    from, one window point = one frame px, which is wrong on a Retina display)."""
    det = detector or Detector()
    save_to: Path | None = None
    if state is not None and expect_state is None and state != UNKNOWN:
        expect_state = state
    if isinstance(click_map, ClickMap):
        existing = click_map if existing is None else existing
    elif click_map is not None:
        save_to = Path(click_map)
        if existing is None and save_to.is_file():
            from bloonsim.btv.clickmap import load as _load

            existing = _load(save_to)
        elif existing is None:
            existing = ClickMap()
    if isinstance(shots, np.ndarray):
        shots = [shots]
    if window is None and existing is not None:
        window = existing.window()
    if window is not None:
        shots = [(s, window) if isinstance(s, np.ndarray) else (s[0], s[1] if s[1] is not None else window)
                 for s in shots]
    buttons = DEFAULT_BUTTONS if buttons is None else buttons
    deny = DENY if deny is None else deny
    if scenes is None:
        from bloonsim.btv.templates_index import build_index

        scenes = build_index(folders=("Main Menu",))
    items = _shots(shots)
    if not items:
        raise ValueError("discover needs at least one screenshot")
    sizes = {(f.shape[1], f.shape[0]) for f, _w in items}
    if len(sizes) > 1:
        raise ClickMapError(f"screenshots of different sizes {sorted(sizes)}: the window changed during discovery")
    frame_size = next(iter(sizes))
    cm = existing if existing is not None else ClickMap()
    have = cm.frame_size()
    if have is not None and have != frame_size:
        raise ClickMapError(f"the existing click map is for {have}, the screenshots are {frame_size}: rediscover")
    out = Discovery(cm)
    best_hits: dict[str, dict[str, tuple[Hit, Any]]] = {}
    regions: list[DenyRegion] = []
    seen_states: set[str] = set()
    for i, (frame, win) in enumerate(items):
        d = det.detect(frame)
        if i == 0 and auto_scale and det.ui_scale is None and not d.found:
            refs = [r for st in buttons.values() for b in st.values() for r in b.templates if not r.is_word]
            refs = [r for r in dict.fromkeys(refs) if det.resolvable(r)]
            if refs:
                s, v = det.calibrate_scale(frame, refs)
                if v >= det.min_score:
                    det.ui_scale = s
                    d = det.detect(frame)
        out.detections.append(d)
        state = expect_state or d.state
        wk = _Work(frame, det._ui(frame), det.work_k)
        if state in buttons:
            seen_states.add(state)
            for bname, spec in buttons[state].items():
                for ref in spec.templates:
                    if not det.resolvable(ref):
                        continue
                    if spec.region is None:
                        h = det.locate(frame, ref, refine=True, _wk=wk)
                    else:
                        h = _best_in_region(det, frame, ref, spec.region, wk)
                    if h is None or h.score < max(det.min_score, button_min_score):
                        continue
                    cur = best_hits.setdefault(state, {}).get(bname)
                    if cur is None or h.score > cur[0].score:
                        best_hits[state][bname] = (h, win)
        for ds in deny:
            if not det.resolvable(ds.template):
                continue
            for h in det.locate_all(frame, ds.template, refine=True, _wk=wk):
                x, y, w, hh = _deny_rect(det, h, ds, scenes, deny_pad)
                bs = WindowSize.of(win, frame_size).backing_scale or 1.0
                regions.append(DenyRegion(float(x) / bs, float(y) / bs, float(w) / bs, float(hh) / bs,
                                          ds.template.key, float(h.score), None if state == UNKNOWN else state))
    new: dict[str, dict[str, ClickEntry]] = {}
    for state, bs in best_hits.items():
        kept: list[tuple[str, Hit]] = []
        for bname, (h, _win) in sorted(bs.items(), key=lambda kv: -kv[1][0].score):
            if any(o.template != h.template and (_iou(o.rect, h.rect) > 0.2 or _inside(o.centre, h.rect) or
                                                 _inside(h.centre, o.rect)) for _b, o in kept):
                continue
            kept.append((bname, h))
        keep = {b for b, _h in kept}
        for bname, (h, win) in bs.items():
            if bname not in keep:
                continue
            new.setdefault(state, {})[bname] = ClickEntry.from_px(h.rect, h.template, h.score, frame_size, win,
                                                                  scale=h.scale)
            out.hits.setdefault(state, {})[bname] = h
    for state in seen_states:
        miss = [b for b in buttons[state] if b not in (new.get(state) or {})]
        if miss:
            out.missing[state] = miss
    out.merge = cm.merge(new, overwrite=overwrite)
    cm.add_deny(regions)
    if save_to is not None:
        cm.save(save_to)
    return out


def find_rows(frame: np.ndarray, region: tuple[float, float, float, float] | None = None, *, min_rows: int = 3,
              min_pitch: int = 12, max_pitch: int | None = None,
              min_edge: float = 8.0) -> list[tuple[float, float, float, float]]:
    """Row rectangles (frame px) of a list: the band structure of the region (design D2 step 1). Horizontal edges
    are the rows' borders; the dominant period of the edge profile is the row pitch, its phase the first border;
    every period whose two borders are edges is a row (the longest consecutive run). Empty when fewer than
    ``min_rows`` rows are found."""
    H, W = frame.shape[:2]
    rx, ry, rw, rh = region if region is not None else (0, 0, W, H)
    x0, y0 = max(0, int(rx)), max(0, int(ry))
    x1, y1 = min(W, int(rx + rw)), min(H, int(ry + rh))
    g = gray(frame[y0:y1, x0:x1]) if frame.ndim == 3 else frame[y0:y1, x0:x1].astype(np.float32)
    if g.shape[0] < min_pitch * min_rows or g.shape[1] < 8:
        return []
    prof = np.abs(np.diff(g, axis=0)).mean(axis=1)  # edge strength between y and y+1
    n = len(prof)
    med = float(np.median(prof))
    mad = float(np.median(np.abs(prof - med))) + 1e-6
    # a border is a strong edge: well above the profile's noise, and an absolute step (luma levels averaged over
    # the width) so a smooth or empty region has none
    thr = max(med + 6.0 * mad, 0.25 * float(prof.max()), min_edge)
    pc = prof - prof.mean()
    max_pitch = max_pitch or n // min_rows
    lags = list(range(min_pitch, max(min_pitch + 1, max_pitch + 1)))
    if not lags or lags[-1] >= n:
        lags = [p for p in lags if p < n]
    if not lags:
        return []
    ac = np.array([float((pc[:-p] * pc[p:]).sum() / max(1, n - p)) for p in lags])
    vmax = float(ac.max())
    if vmax <= 0.2 * float((pc * pc).mean()):  # no periodic structure
        return []
    # the smallest period that is a local maximum with (nearly) the best autocorrelation: multiples of the pitch
    # score alike, so the first one is the pitch
    p = 0
    for i, v in enumerate(ac):
        if v >= 0.8 * vmax and (i == 0 or v >= ac[i - 1]) and (i == len(ac) - 1 or v >= ac[i + 1]):
            p = lags[i]
            break
    if p <= 0:
        return []
    strong = prof >= thr

    def edge_near(y: float) -> bool:
        a, b = max(0, int(round(y)) - 2), min(n, int(round(y)) + 3)
        return bool(strong[a:b].any())

    # phase: the offset whose comb hits the most strong edges
    best_o, best_c = 0, -1
    for o in range(p):
        c = int(sum(edge_near(y) for y in range(o, n, p)))
        if c > best_c:
            best_o, best_c = o, c
    borders = [y for y in range(best_o, n, p) if edge_near(y)]
    # refine each border to its local maximum
    ref = []
    for y in borders:
        a, b = max(0, y - 2), min(n, y + 3)
        ref.append(a + int(np.argmax(prof[a:b])))
    runs: list[list[int]] = []
    for y in ref:
        if runs and abs((y - runs[-1][-1]) - p) <= max(2, 0.08 * p):
            runs[-1].append(y)
        else:
            runs.append([y])
    run = max(runs, key=len) if runs else []
    if len(run) - 1 < min_rows:
        return []
    return [(float(x0), float(y0 + a + 1), float(x1 - x0), float(b - a)) for a, b in zip(run[:-1], run[1:])]


def discover_rows(frame: np.ndarray, state: str, *, window: Any = None,
                  region: tuple[float, float, float, float] | None = None, prefix: str = "row",
                  click_map: ClickMap | None = None, **kw) -> dict[str, ClickEntry]:
    """``row[i]`` entries of a list screen (plus ``scroll_down``, the list area for a drag) from
    :func:`find_rows`; merged into ``click_map`` when given (``ClickMap.merge`` rules)."""
    fs = (frame.shape[1], frame.shape[0])
    rows = find_rows(frame, region, **kw)
    out: dict[str, ClickEntry] = {}
    for i, r in enumerate(rows):
        out[f"{prefix}[{i}]"] = ClickEntry.from_px(r, "band", 1.0, fs, window)
    if rows:
        x0 = min(r[0] for r in rows)
        y0 = min(r[1] for r in rows)
        x1 = max(r[0] + r[2] for r in rows)
        y1 = max(r[1] + r[3] for r in rows)
        out["scroll_down"] = ClickEntry.from_px((x0, y0, x1 - x0, y1 - y0), "band", 1.0, fs, window)
    if click_map is not None and out:
        click_map.merge({state: out})
    return out


# ------------------------------------------------------------------------------------------------------------------
# overlay
# ------------------------------------------------------------------------------------------------------------------

def draw_overlay(frame: np.ndarray, detection: Detection | None = None, click_map: ClickMap | None = None,
                 state: str | None = None) -> np.ndarray:
    """The frame with what was found drawn on it (the D1 / D2 review image): found templates green, others above
    0.4 orange, click-map buttons of ``state`` (default: the detected one; all states when None) blue, denylisted
    regions red, the state and its reason top-left."""
    from PIL import Image, ImageDraw

    img = Image.fromarray(np.ascontiguousarray(frame[..., :3]).copy())
    dr = ImageDraw.Draw(img)
    if detection is not None:
        for k, h in detection.hits.items():
            if h.score < 0.4:
                continue
            col = (0, 255, 0) if k in detection.found else (255, 160, 0)
            dr.rectangle([h.x, h.y, h.x + h.w, h.y + h.h], outline=col, width=2)
            dr.text((h.x, max(0.0, h.y - 11)), f"{k} {h.score:.2f}", fill=col)
        dr.text((6, 6), f"{detection.state} ({detection.reason})", fill=(255, 255, 0))
    if click_map is not None:
        st = state or (detection.state if detection is not None else None)
        for s, bs in click_map.entries.items():
            if st is not None and s != st:
                continue
            for b, e in bs.items():
                x, y, w, h = e.rect_px()
                dr.rectangle([x, y, x + w, y + h], outline=(80, 160, 255), width=2)
                dr.text((x, y + h + 2), f"{s}.{b}", fill=(80, 160, 255))
        for r in click_map.denylist:
            bs = (click_map.window() or WindowSize()).backing_scale or 1.0
            dr.rectangle([r.x * bs, r.y * bs, (r.x + r.w) * bs, (r.y + r.h) * bs], outline=(255, 0, 0), width=3)
            dr.text((r.x * bs, r.y * bs - 11), f"DENY {r.template}", fill=(255, 0, 0))
    return np.asarray(img)


def write_overlay(path: str | Path, frame: np.ndarray, detection: Detection | None = None,
                  click_map: ClickMap | None = None, state: str | None = None) -> Path:
    from bloonsim.screen.imaging import save_png

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    save_png(p, draw_overlay(frame, detection, click_map, state))
    return p


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a[0], a[1], a[0] + a[2], a[1] + a[3]
    bx1, by1, bx2, by2 = b[0], b[1], b[0] + b[2], b[1] + b[3]
    iw, ih = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    u = a[2] * a[3] + b[2] * b[3] - inter
    return inter / u if u > 0 else 0.0


def _inside(p: tuple[float, float], r: tuple[float, float, float, float]) -> bool:
    return r[0] <= p[0] <= r[0] + r[2] and r[1] <= p[1] <= r[1] + r[3]
