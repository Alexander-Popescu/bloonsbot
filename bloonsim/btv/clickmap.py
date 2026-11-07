"""The Battles TV click map: where each button of each screen state is, in window points.  [IO]

File ``screen_calibration/btv/click_map.json`` (design ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1b.1)::

    {
      "MAIN_MENU": {"battles_tv": {"x": .., "y": .., "w": .., "h": .., "template": "lobby_screen/battles_tv_icon",
                                   "score": 0.93, "frame_size": [W, H],
                                   "window": {"w_pt": .., "h_pt": .., "backing_scale": 2.0, "x_pt": .., "y_pt": ..},
                                   "source": "discovered", "scale": 1.0}, ...},
      "LEADERBOARD": {"row[0]": {...}, "tab[global]": {...}, ...},
      ...,
      "denylist": [{"x", "y", "w", "h", "template", "score", "state", "source"}, ...],
      "approved": false, "approved_by": null, "added_after_approval": [], "version": 1
    }

State names are upper case (``screenstate.STATES``), everything lower case is metadata. ``x, y, w, h`` is the
button's rectangle in **window points relative to the window's top-left** (frame px / the capture's backing
scale, ``backends.py:222-224``); the navigator adds the window's current origin when it clicks
(:meth:`ClickEntry.to_screen`), so a moved window needs no rediscovery, a resized one does: :func:`load` refuses a
map whose ``frame_size`` differs from the current capture (the same rule as ``bloonsim/live/run.py:124`` /
the archived ``archive/screen_perception/bloonsim/screen/__main__.py:194-197``).

``approved`` is written by the user only (gate 2, design section 7): nothing in this module sets it. The armed
backend is refused unless :attr:`ClickMap.approved` (``approved`` true **and** a non-empty ``approved_by`` line).
Entries added after approval (D3 ``--discover``) are listed in ``added_after_approval`` for the reviewer; moving
an approved entry revokes the approval (:meth:`ClickMap.merge`). Every state falls under that one approval, the news
panel's ``NEWS.back`` included (the "BATTLES NEWS" panel the client opens over the main menu, discovered in dry run
phase 0): its entry is reviewed and approved like the menu buttons before an armed run may click it.

The denylist holds every match of the matchmaking buttons (``play_button``, ``quick_play_button``,
``join_battle_button``, ``create_battle_button``, ``arena_button*``, ``assault_mode_button*``), tagged with the state
they were seen in; the navigator refuses a click inside any of them (:meth:`ClickMap.denied`).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping

DEFAULT_PATH = Path("screen_calibration") / "btv" / "click_map.json"
VERSION = 1
SOURCES = ("discovered", "hand")
_META = ("denylist", "approved", "approved_by", "added_after_approval", "version", "notes")


class ClickMapError(ValueError):
    """The click map does not fit the current window (size), is malformed, or is not approved when it must be."""


@dataclass(frozen=True, slots=True)
class WindowSize:
    """The window a map was discovered in (points; ``backing_scale`` = frame px per point)."""

    w_pt: float = 0.0
    h_pt: float = 0.0
    backing_scale: float = 1.0
    x_pt: float = 0.0
    y_pt: float = 0.0

    @classmethod
    def of(cls, window: Any, frame_size: tuple[int, int] | None = None) -> "WindowSize":
        """From a ``geometry.WindowInfo`` / mapping / None (then 1 pt per px over ``frame_size``)."""
        if window is None:
            fw, fh = frame_size or (0, 0)
            return cls(float(fw), float(fh), 1.0)
        if isinstance(window, WindowSize):
            return window
        g = window.get if isinstance(window, Mapping) else (lambda k, d=None: getattr(window, k, d))
        bs = float(g("backing_scale", 1.0) or 1.0)
        w, h = float(g("w_pt", 0.0) or 0.0), float(g("h_pt", 0.0) or 0.0)
        if (not w or not h) and frame_size:
            w, h = frame_size[0] / bs, frame_size[1] / bs
        return cls(w, h, bs, float(g("x_pt", 0.0) or 0.0), float(g("y_pt", 0.0) or 0.0))

    def to_json(self) -> dict:
        return {"w_pt": self.w_pt, "h_pt": self.h_pt, "backing_scale": self.backing_scale, "x_pt": self.x_pt,
                "y_pt": self.y_pt}


@dataclass(frozen=True, slots=True)
class ClickEntry:
    """One button: rectangle in window points (top-left ``x, y``), the template that found it and its score."""

    x: float
    y: float
    w: float
    h: float
    template: str
    score: float
    frame_size: tuple[int, int]
    window: WindowSize = field(default_factory=WindowSize)
    source: str = "discovered"
    scale: float = 1.0  # frame px per canonical px the template matched at

    @property
    def centre(self) -> tuple[float, float]:
        """Centre in window points (the click point)."""
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    def centre_px(self) -> tuple[float, float]:
        """Centre in frame px of a capture at the discovery size."""
        cx, cy = self.centre
        return cx * self.window.backing_scale, cy * self.window.backing_scale

    def rect_px(self) -> tuple[float, float, float, float]:
        s = self.window.backing_scale
        return self.x * s, self.y * s, self.w * s, self.h * s

    def contains(self, x_pt: float, y_pt: float) -> bool:
        """Is a window point inside the rectangle?"""
        return self.x <= x_pt <= self.x + self.w and self.y <= y_pt <= self.y + self.h

    def to_screen(self, window: Any) -> tuple[float, float]:
        """Global screen points of the centre for a window whose top-left is now at ``window.x_pt, y_pt``."""
        cx, cy = self.centre
        g = window.get if isinstance(window, Mapping) else (lambda k, d=None: getattr(window, k, d))
        return float(g("x_pt", 0.0) or 0.0) + cx, float(g("y_pt", 0.0) or 0.0) + cy

    @classmethod
    def from_px(cls, rect_px: tuple[float, float, float, float], template: str, score: float,
                frame_size: tuple[int, int], window: Any = None, *, source: str = "discovered",
                scale: float = 1.0) -> "ClickEntry":
        """From a rectangle in frame px (``x, y, w, h``) of a capture with ``window`` (``WindowInfo``)."""
        ws = WindowSize.of(window, frame_size)
        s = ws.backing_scale or 1.0
        x, y, w, h = (round(float(v) / s, 3) for v in rect_px)  # the file's precision: a reload is equal
        return cls(x, y, w, h, str(template), round(float(score), 4), (int(frame_size[0]), int(frame_size[1])), ws,
                   source, round(float(scale), 5))

    def to_json(self) -> dict:
        return {"x": round(self.x, 3), "y": round(self.y, 3), "w": round(self.w, 3), "h": round(self.h, 3),
                "template": self.template, "score": round(self.score, 4), "frame_size": list(self.frame_size),
                "window": self.window.to_json(), "source": self.source, "scale": round(self.scale, 5)}

    @classmethod
    def from_json(cls, d: Mapping) -> "ClickEntry":
        try:
            fs = d.get("frame_size") or (0, 0)
            src = str(d.get("source") or "hand")
            if src not in SOURCES:
                raise ClickMapError(f"unknown source {src!r}")
            return cls(float(d["x"]), float(d["y"]), float(d["w"]), float(d["h"]), str(d.get("template") or ""),
                       float(d.get("score") or 0.0), (int(fs[0]), int(fs[1])),
                       WindowSize.of(d.get("window"), (int(fs[0]), int(fs[1]))), src,
                       float(d.get("scale") or 1.0))
        except (KeyError, TypeError, IndexError) as e:
            raise ClickMapError(f"malformed click-map entry {dict(d)!r}: {e}") from e


@dataclass(frozen=True, slots=True)
class DenyRegion:
    """A rectangle (window points) no click may land in; ``state`` = the screen it was seen on (None: any)."""

    x: float
    y: float
    w: float
    h: float
    template: str
    score: float
    state: str | None = None
    source: str = "discovered"

    def contains(self, x_pt: float, y_pt: float) -> bool:
        return self.x <= x_pt <= self.x + self.w and self.y <= y_pt <= self.y + self.h

    def to_json(self) -> dict:
        return {"x": round(self.x, 3), "y": round(self.y, 3), "w": round(self.w, 3), "h": round(self.h, 3),
                "template": self.template, "score": round(self.score, 4), "state": self.state,
                "source": self.source}

    @classmethod
    def from_json(cls, d: Mapping) -> "DenyRegion":
        try:
            return cls(float(d["x"]), float(d["y"]), float(d["w"]), float(d["h"]), str(d.get("template") or ""),
                       float(d.get("score") or 0.0), d.get("state"), str(d.get("source") or "hand"))
        except (KeyError, TypeError) as e:
            raise ClickMapError(f"malformed denylist region {dict(d)!r}: {e}") from e


def _is_state(k: str) -> bool:
    return k not in _META and k.upper() == k and not k.startswith("_")


@dataclass
class ClickMap:
    """``entries[state][button] -> ClickEntry`` + the denylist + the user's approval."""

    entries: dict[str, dict[str, ClickEntry]] = field(default_factory=dict)
    denylist: list[DenyRegion] = field(default_factory=list)
    approved_flag: bool = False
    approved_by: str | None = None
    added_after_approval: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    # ---- queries ----
    @property
    def approved(self) -> bool:
        """Gate 2 (design section 7): ``"approved": true`` with a non-empty ``"approved_by"`` line."""
        return bool(self.approved_flag) and bool(str(self.approved_by or "").strip())

    def get(self, state: str, button: str) -> ClickEntry | None:
        return (self.entries.get(state) or {}).get(button)

    def buttons(self, state: str) -> dict[str, ClickEntry]:
        return dict(self.entries.get(state) or {})

    def states(self) -> tuple[str, ...]:
        return tuple(sorted(self.entries))

    def rows(self, state: str, prefix: str = "row") -> list[ClickEntry]:
        """``row[0], row[1], ...`` of a list screen, in index order."""
        out = []
        for k, v in (self.entries.get(state) or {}).items():
            if k.startswith(prefix + "[") and k.endswith("]"):
                try:
                    out.append((int(k[len(prefix) + 1:-1]), v))
                except ValueError:
                    continue
        return [v for _i, v in sorted(out, key=lambda t: t[0])]

    def frame_size(self) -> tuple[int, int] | None:
        """The one frame size of every entry (None for an empty map); raises when entries disagree."""
        sizes = {e.frame_size for st in self.entries.values() for e in st.values()}
        if not sizes:
            return None
        if len(sizes) > 1:
            raise ClickMapError(f"click map mixes frame sizes {sorted(sizes)}: rediscover")
        return next(iter(sizes))

    def window(self) -> WindowSize | None:
        for st in self.entries.values():
            for e in st.values():
                return e.window
        return None

    def check_window(self, frame_size: tuple[int, int] | None, window: Any = None) -> list[str]:
        """What does not fit the current capture (empty: fine): a frame size other than the discovered one, or a
        window of another size in points (more than 1 pt off)."""
        out: list[str] = []
        try:
            fs = self.frame_size()
        except ClickMapError as e:
            return [str(e)]
        if fs is None:
            return out
        if frame_size is not None and (int(frame_size[0]), int(frame_size[1])) != fs:
            out.append(f"frame size {tuple(frame_size)} != the click map's {fs}: the window was resized, rediscover")
        if window is not None:
            have = self.window()
            now = WindowSize.of(window, frame_size)
            if have is not None and have.w_pt and have.h_pt and now.w_pt and now.h_pt and \
                    (abs(have.w_pt - now.w_pt) > 1.0 or abs(have.h_pt - now.h_pt) > 1.0):
                out.append(f"window {now.w_pt:.0f}x{now.h_pt:.0f} pt != the click map's "
                           f"{have.w_pt:.0f}x{have.h_pt:.0f} pt: rediscover")
        return out

    def denied(self, x_pt: float, y_pt: float, state: str | None = None) -> DenyRegion | None:
        """The denylisted region a window point lies in (None: allowed). With ``state``, only the regions seen on
        that state or on no known state (``None`` / ``UNKNOWN``) count; without, every region counts."""
        for r in self.denylist:
            if state is not None and r.state not in (None, "UNKNOWN", state):
                continue
            if r.contains(x_pt, y_pt):
                return r
        return None

    def target(self, state: str, button: str) -> ClickEntry:
        """The entry the navigator may click: present, and its centre not inside a denylisted region."""
        e = self.get(state, button)
        if e is None:
            raise ClickMapError(f"{state}.{button} is not in the click map")
        r = self.denied(*e.centre, state=state)
        if r is not None:
            raise ClickMapError(f"{state}.{button} lies inside the denylisted {r.template} region")
        return e

    # ---- edits ----
    def set(self, state: str, button: str, entry: ClickEntry) -> None:
        if not _is_state(state):
            raise ClickMapError(f"{state!r} is not a state name (upper case)")
        self.entries.setdefault(state, {})[button] = entry

    def merge(self, entries: Mapping[str, Mapping[str, ClickEntry]], *, overwrite: bool = False,
              tol_pt: float = 2.0) -> dict[str, list[str]]:
        """Add discovered entries. New keys are added (listed in ``added_after_approval`` when the map is
        approved). An existing key that moved by more than ``tol_pt`` is kept unless ``overwrite``; overwriting a
        moved entry of an approved map revokes the approval. Returns ``{"added", "updated", "conflicts"}``."""
        fs = self.frame_size()
        res: dict[str, list[str]] = {"added": [], "updated": [], "conflicts": []}
        for st, bs in entries.items():
            for b, e in bs.items():
                if fs is not None and e.frame_size != fs:
                    raise ClickMapError(f"{st}.{b}: frame size {e.frame_size} != the map's {fs}: rediscover")
                old = self.get(st, b)
                name = f"{st}.{b}"
                if old is None:
                    self.set(st, b, e)
                    res["added"].append(name)
                    if self.approved:
                        self.added_after_approval.append(name)
                    continue
                (ox, oy), (nx, ny) = old.centre, e.centre
                moved = math.hypot(ox - nx, oy - ny) > tol_pt or abs(old.w - e.w) > tol_pt or \
                    abs(old.h - e.h) > tol_pt
                if not moved:
                    if e.score > old.score and old.source != "hand":
                        self.set(st, b, e)
                    continue
                if not overwrite:
                    res["conflicts"].append(name)
                    continue
                self.set(st, b, e)
                res["updated"].append(name)
                if self.approved_flag:
                    self.approved_flag = False
                    self.notes.append(f"approval revoked: {name} moved on rediscovery")
        return res

    def add_deny(self, regions: Iterable[DenyRegion], *, iou: float = 0.3) -> int:
        """Add regions, merging those that overlap an existing one of the same template (IoU > ``iou``)."""
        n = 0
        for r in regions:
            dup = False
            for i, o in enumerate(self.denylist):
                if o.template == r.template and _iou((o.x, o.y, o.w, o.h), (r.x, r.y, r.w, r.h)) > iou:
                    if r.score > o.score:
                        self.denylist[i] = replace(r, state=o.state if o.state == r.state else None)
                    elif o.state != r.state:
                        self.denylist[i] = replace(o, state=None)
                    dup = True
                    break
            if not dup:
                self.denylist.append(r)
                n += 1
        return n

    # ---- (de)serialization ----
    def to_json(self) -> dict:
        d: dict[str, Any] = {st: {b: e.to_json() for b, e in sorted(bs.items())}
                             for st, bs in sorted(self.entries.items())}
        d["denylist"] = [r.to_json() for r in self.denylist]
        d["approved"] = bool(self.approved_flag)
        d["approved_by"] = self.approved_by
        d["added_after_approval"] = list(self.added_after_approval)
        d["version"] = VERSION
        if self.notes:
            d["notes"] = list(self.notes)
        return d

    @classmethod
    def from_json(cls, d: Mapping) -> "ClickMap":
        if not isinstance(d, Mapping):
            raise ClickMapError("click map must be a JSON object")
        cm = cls()
        for k, v in d.items():
            if k in _META:
                continue
            if not _is_state(k) or not isinstance(v, Mapping):
                raise ClickMapError(f"unexpected key {k!r} in the click map")
            cm.entries[k] = {str(b): ClickEntry.from_json(e) for b, e in v.items()}
        cm.denylist = [DenyRegion.from_json(r) for r in (d.get("denylist") or [])]
        cm.approved_flag = d.get("approved") is True
        cm.approved_by = d.get("approved_by")
        cm.added_after_approval = [str(x) for x in (d.get("added_after_approval") or [])]
        cm.notes = [str(x) for x in (d.get("notes") or [])]
        # a hand-typed entry may leave out frame_size / window: it inherits the discovered entries' ones
        known = [e for st in cm.entries.values() for e in st.values() if e.frame_size != (0, 0)]
        if known:
            ref = known[0]
            for st in cm.entries.values():
                for b, e in list(st.items()):
                    if e.frame_size == (0, 0):
                        st[b] = replace(e, frame_size=ref.frame_size, window=ref.window)
        cm.frame_size()  # raises on mixed sizes
        return cm

    def save(self, path: str | Path = DEFAULT_PATH) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_json(), indent=1) + "\n", encoding="utf-8")
        return p


def load(path: str | Path = DEFAULT_PATH, *, frame_size: tuple[int, int] | None = None, window: Any = None,
         require_approved: bool = False) -> ClickMap:
    """Read a click map (read-only for the navigator). Refuses (``ClickMapError``) a map discovered at another
    frame size / window size than ``frame_size`` / ``window`` (when given), and, with ``require_approved``, a map
    the user has not approved."""
    p = Path(path)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ClickMapError(f"{p}: not JSON: {e}") from e
    cm = ClickMap.from_json(d)
    problems = cm.check_window(frame_size, window)
    if problems:
        raise ClickMapError(f"{p}: " + "; ".join(problems))
    if require_approved and not cm.approved:
        raise ClickMapError(f"{p}: not approved (gate 2: the user sets \"approved\": true and \"approved_by\")")
    return cm


def save(cm: ClickMap, path: str | Path = DEFAULT_PATH) -> Path:
    return cm.save(path)


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a[0], a[1], a[0] + a[2], a[1] + a[3]
    bx1, by1, bx2, by2 = b[0], b[1], b[0] + b[2], b[1] + b[3]
    iw, ih = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    u = a[2] * a[3] + b[2] * b[3] - inter
    return inter / u if u > 0 else 0.0
