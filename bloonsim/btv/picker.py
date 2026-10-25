"""Battles TV match picker: top-100 leaderboard players only (design ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md``
section 1c; branch ``btv-picker``).

User rule (2026-10-25): pro data comes only from T100 leaderboard players, selected by **leaderboard rank**. Medal,
badge, prestige and flag art is never read: this module matches no sprite at all (it reads text with the game's own
bitmap fonts through :class:`bloonsim.screen.readers.text.TextReader`), :data:`TEMPLATE_SET` is empty, and every
layout loaded from JSON is refused when it names such art (:func:`assert_no_rank_art`). When no T100 match is
available the picker answers :class:`NoneAvailable`, never an arbitrary match.

Pieces (all screen-free; the navigator clicks, the session loop watches, this module decides):

* **Step A, leaderboard reader.** :class:`ListLayout` (row rectangles + text columns, fitted on the D2 screenshot)
  and :func:`read_leaderboard_rows` read rank (digits) and name per row; :func:`scan_leaderboard` drives a
  duck-typed :class:`ListScroller` (``grab()`` / ``scroll()``) until rank 100 is seen or the rows stop changing and
  merges every screen into a :class:`T100Board` (``t100_<board>_<date>.json``, 24 h expiry). Rows with a read
  score below 0.7, a name shorter than 3 glyphs, or an inferred rank are kept and flagged ``uncertain``.
* **Step B / C, replay list.** :func:`read_replay_rows` reads both names, map, viewers, date and live / recorded per
  row; :class:`T100Index` matches a read name against the cache (case fold + glyph-confusable fold, then Levenshtein
  <= 1 for names of 6+ glyphs, a prefix of 5+ glyphs for ``uncertain`` entries); :class:`Picker` is the route
  strategy (B1 search by name, B2 the player's stats-screen list, C scan Popular / Recent) returning
  :class:`SearchName` / :class:`OpenStats` / :class:`ScanList` / :class:`OpenRow` / :class:`Scroll` /
  :class:`NextPlayer` / :class:`NoneAvailable`.
* **Attribution.** :class:`Pick` -> sidecar ``<trace stem>.meta.json`` (:func:`write_sidecar`) and the session-log
  row (:func:`session_log_row`, :func:`append_jsonl`) with ``t100_player, rank, board, board_date, opponent,
  picked_via, row_text, replay_kind, session_id``.
* **Acceptance.** :func:`early_rules_check` on the ring's ``setup`` records (accept / abort / wait, rules resolved by
  :func:`bloonsim.trace.setup.resolve_mode_ruleset`), :func:`accept_record` on a dataset match record and
  :func:`accept_trace` on a ``.btrace`` (a light scan with the repo's trace reader that yields the same ``result``
  as :func:`bloonsim.trace.dataset._result`).

Geometry, fonts and the route each client supports are only known after dry run D2; until then the defaults below
are placeholders and the layout comes from ``screen_calibration/btv/picker_layout.json`` (:func:`load_layouts`).
"""

from __future__ import annotations

import ast
import datetime as _dt
import json
import re
import string
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

import numpy as np

# ------------------------------------------------------------------------------------------------------------------
# constants

#: boards a T100 cache can come from (design 1c: a one-line config, default ``global``)
BOARDS = ("global", "weekly")
#: the top-N the user's rule names
TOP_N = 100
#: a cache file older than this is not used (the board changes daily / weekly)
CACHE_MAX_AGE_H = 24.0
#: below this mean glyph NCC a read name is flagged ``uncertain``
UNCERTAIN_SCORE = 0.7
#: names shorter than this many glyphs are flagged ``uncertain``
MIN_NAME_GLYPHS = 3
#: names of at least this many glyphs may match at Levenshtein distance 1
FUZZY_MIN_GLYPHS = 6
#: an ``uncertain`` cached name may match a read name by prefix when it has at least this many glyphs
PREFIX_MIN_GLYPHS = 5
#: route B1 is disabled for the session after this many empty searches in a row
B1_EMPTY_LIMIT = 3
#: route C gives up on a category after this many screens without a T100 row
C_SCREENS_PER_CATEGORY = 3
C_CATEGORIES = ("popular", "recent")
ROUTES = ("auto", "B1", "B2", "C")

#: name glyphs (the oetztype fonts hold all of ASCII; player names are mostly letters, digits, _ - .)
NAME_CHARSET = string.ascii_letters + string.digits + "_-."
DIGITS = "0123456789"
#: placeholder font (fitted on the D2 screenshot with ``TextReader.best_size``); the stroke variants read with the
#: masked NCC of ``TextReader``, the plain ones through :class:`PanelTextReader`
DEFAULT_FONT = "oetztype_22_black_stroke"

#: sprite templates this module matches: none (text only). The no-medal test asserts this and the AST scan.
TEMPLATE_SET: frozenset[str] = frozenset()
#: art the user's rule excludes from selection (medals / badges / prestige / flags say nothing about ranked play)
FORBIDDEN_ART = re.compile(r"medal|badge|prestige|flag", re.IGNORECASE)

CALIB_DIR = Path("screen_calibration") / "btv"
SIDECAR_SCHEMA = "bloonsim-btv-meta"
SIDECAR_VERSION = 1
CACHE_SCHEMA = "bloonsim-btv-t100"
CACHE_VERSION = 1

Rect = tuple[int, int, int, int]  # x, y, w, h in frame px


def assert_no_rank_art(names: Iterable[str], where: str = "") -> None:
    """Raise when any template / word / font name refers to medal, badge, prestige or flag art (user rule)."""
    bad = sorted({str(n) for n in names if FORBIDDEN_ART.search(str(n))})
    if bad:
        raise ValueError(f"medal / badge / prestige / flag art is never used by the picker{(' (' + where + ')') if where else ''}: {bad}")


# ------------------------------------------------------------------------------------------------------------------
# text reading

def _font_is_flat(fa: Any) -> bool:
    """True when the glyphs are one colour inside their alpha mask (plain ``oetztype_<n>``): masked NCC then has no
    variance to correlate, so those fonts are read with a filled glyph box (:class:`PanelTextReader`)."""
    from bloonsim.screen.imaging import gray

    stds = []
    for ch in "AaEe0":
        g = fa.glyphs.get(ch)
        if g is None or g.rgba.size == 0:
            continue
        m = g.rgba[..., 3] > 127
        if m.sum() >= 4:
            stds.append(float(gray(g.rgba)[m].std()))
    return bool(stds) and max(stds) < 2.0


def _make_reader() -> Any:
    from bloonsim.screen.readers.text import TextReader

    return PanelTextReader() if PanelTextReader is not None else TextReader()


try:  # the screen layer is optional for the acceptance / attribution half of this module
    from bloonsim.screen.readers.text import GlyphSet, GlyphTemplate, TextReader

    @dataclass
    class PanelTextReader(TextReader):
        """:class:`TextReader` that also reads flat (stroke-less) fonts: their glyphs are composited over black and
        matched over the whole glyph box, so the template has the glyph-vs-panel contrast to correlate. Fonts with a
        stroke keep the parent's masked templates."""

        def glyphs(self, font: str, size: float, charset: str) -> GlyphSet:  # type: ignore[override]
            fa = self.art.font(font)
            if fa is None:
                raise FileNotFoundError(f"font {font!r} not in assets_local/fonts")
            if not _font_is_flat(fa):
                return super().glyphs(font, size, charset)
            key = (font + "#panel", round(float(size), 4), charset)
            gs = self._sets.get(key)
            if gs is None:
                gs = _panel_glyph_set(fa, size, charset)
                self._sets[key] = gs
            return gs

        def match_word(self, roi, font, size, words):  # type: ignore[override]
            fa = self.art.font(font)
            if fa is None or not _font_is_flat(fa):
                return super().match_word(roi, font, size, words)
            return _match_flat_word(self, roi, fa, size, words)

except Exception:  # pragma: no cover - screen layer absent
    PanelTextReader = None  # type: ignore[assignment,misc]


def _panel_glyph_set(fa: Any, size: float, charset: str) -> Any:
    from bloonsim.screen.imaging import gray, resize
    from bloonsim.screen.readers.text import GlyphSet, GlyphTemplate

    gs = GlyphSet(fa, size, "")  # empty shell, filled below
    gs.charset = charset
    for ch in charset:
        g = fa.glyphs.get(ch)
        if g is None or g.rgba.size == 0:
            continue
        h, w = g.rgba.shape[:2]
        sw, sh = max(2, int(round(w * size))), max(2, int(round(h * size)))
        rgba = resize(g.rgba, (sw, sh), "bilinear").astype(np.float32)
        a = rgba[..., 3] / 255.0
        alpha = a > 0.5
        if alpha.sum() < 4:
            continue
        lum = gray(rgba[..., :3] * a[..., None])
        ys, xs = np.nonzero(alpha)
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        box = lum[y0:y1, x0:x1].astype(np.float32)
        if float(box.std()) < 1.0:
            continue  # a solid block (e.g. "|" at small sizes): nothing to correlate
        gs.templates.append(GlyphTemplate(ch, box, np.ones_like(box, dtype=bool), g.yoffset * size + y0,
                                          g.xadvance * size, float(x1 - x0) * 0.8))
    gs.max_shape = (max((t.lum.shape[0] for t in gs.templates), default=1),
                    max((t.lum.shape[1] for t in gs.templates), default=1))
    return gs


def _match_flat_word(reader: Any, roi: np.ndarray, fa: Any, size: float, words: Sequence[str]) -> tuple[str | None, float]:
    from bloonsim.screen.imaging import gray, resize
    from bloonsim.screen.readers.text import render_text
    from bloonsim.screen.templates import Correlator

    img = gray(roi) if roi.ndim == 3 else roi.astype(np.float32)
    best_w, best_s = None, -1.0
    for w in words:
        rgba, _ = render_text(fa, w)
        rgba = resize(rgba, (max(2, int(round(rgba.shape[1] * size))), max(2, int(round(rgba.shape[0] * size)))))
        f = rgba.astype(np.float32)
        lum = gray(f[..., :3] * (f[..., 3:4] / 255.0))
        if lum.shape[0] > img.shape[0] or lum.shape[1] > img.shape[1]:
            continue
        sc = Correlator(img, lum.shape).ncc(lum, np.ones_like(lum, dtype=bool))
        s = float(sc.max()) if sc.size else 0.0
        if s > best_s:
            best_w, best_s = w, s
    return (best_w, best_s) if best_s >= reader.threshold else (None, best_s)


@dataclass(frozen=True)
class TextField:
    """One text column of a list row: ``rect`` relative to the row's top-left (frame px), the font and its scale,
    and either a charset (``read``) or a closed word list (``match_word``, e.g. LIVE / REPLAY)."""

    rect: Rect
    font: str = DEFAULT_FONT
    size: float = 1.0
    charset: str = NAME_CHARSET
    words: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"rect": list(self.rect), "font": self.font, "size": self.size}
        if self.words:
            d["words"] = list(self.words)
        else:
            d["charset"] = self.charset
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "TextField":
        return cls(tuple(int(v) for v in d["rect"]), str(d.get("font", DEFAULT_FONT)), float(d.get("size", 1.0)),
                   str(d.get("charset", NAME_CHARSET)), tuple(str(w) for w in d.get("words", ())))


@dataclass(frozen=True)
class ListLayout:
    """Rows of one list screen: row 0 at ``first_row`` (frame px), ``pitch`` px between row tops, ``rows`` visible
    rows, and the text columns. Leaderboard columns: ``rank`` (digits), ``name``, optional ``score``. Replay-list
    columns: ``left``, ``right`` (the two player names), optional ``map``, ``viewers``, ``date``, ``kind``."""

    first_row: Rect
    pitch: float
    rows: int
    fields: dict[str, TextField]
    frame_size: tuple[int, int] | None = None  # (w, h) of the screenshot the layout was fitted on

    def row_rect(self, i: int) -> Rect:
        x, y, w, h = self.first_row
        return (x, int(round(y + i * self.pitch)), w, h)

    def row_rects(self) -> list[Rect]:
        return [self.row_rect(i) for i in range(self.rows)]

    def field_rect(self, i: int, name: str) -> Rect:
        rx, ry, _w, _h = self.row_rect(i)
        fx, fy, fw, fh = self.fields[name].rect
        return (rx + fx, ry + fy, fw, fh)

    def names_used(self) -> list[str]:
        """Every font and word this layout reads (for the no-medal check)."""
        out = []
        for k, f in self.fields.items():
            out += [k, f.font, *f.words]
        return out

    def to_dict(self) -> dict[str, Any]:
        d = {"first_row": list(self.first_row), "pitch": self.pitch, "rows": self.rows,
             "fields": {k: f.to_dict() for k, f in self.fields.items()}}
        if self.frame_size:
            d["frame_size"] = list(self.frame_size)
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "ListLayout":
        lay = cls(tuple(int(v) for v in d["first_row"]), float(d["pitch"]), int(d["rows"]),
                  {k: TextField.from_dict(v) for k, v in d["fields"].items()},
                  tuple(int(v) for v in d["frame_size"]) if d.get("frame_size") else None)
        assert_no_rank_art(lay.names_used(), "layout")
        return lay


def load_layouts(path: str | Path) -> dict[str, ListLayout]:
    """``{"leaderboard": ListLayout, "replay_list": ListLayout, ...}`` from the D2-fitted JSON."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    assert_no_rank_art(raw.keys(), "layout file")
    return {k: ListLayout.from_dict(v) for k, v in raw.items() if isinstance(v, dict) and "first_row" in v}


def _rgb(frame: np.ndarray) -> np.ndarray:
    return frame[..., :3] if frame.ndim == 3 and frame.shape[2] == 4 else frame


def _read_field(reader: Any, frame: np.ndarray, rect: Rect, f: TextField) -> tuple[str, float]:
    from bloonsim.screen.imaging import crop

    roi = crop(_rgb(frame), rect)
    if roi.size == 0:
        return "", 0.0
    if f.words:
        w, s = reader.match_word(roi, f.font, f.size, f.words)
        return (w or ""), float(max(s, 0.0))
    r = reader.read(roi, f.font, f.size, f.charset)
    return r.text, float(r.score)


# ------------------------------------------------------------------------------------------------------------------
# name matching

_CONFUSABLE = str.maketrans({"i": "l", "1": "l", "|": "l", "!": "l", "0": "o", "u": "v"})


def name_key(name: str) -> str:
    """Matching key: case fold, no whitespace, glyph-confusable characters folded (I / l / 1 / | -> l, 0 -> o, u -> v;
    the bitmap fonts draw I and l with identical pixels, and with the stroke of the neighbouring glyphs overlapping,
    ``oetztype_22_black_stroke`` reads "gum" as "gvm": a read cannot tell them apart)."""
    return "".join(str(name).casefold().split()).translate(_CONFUSABLE)


def levenshtein(a: str, b: str, cap: int | None = None) -> int:
    """Edit distance (insert / delete / substitute); stops early above ``cap`` (returns cap + 1)."""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    if cap is not None and len(a) - len(b) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if cap is not None and min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


# ------------------------------------------------------------------------------------------------------------------
# step A: leaderboard rows -> T100 cache

@dataclass
class LeaderRow:
    """One read leaderboard row (screen ``screen``, row ``row``)."""

    rank: int | None
    name: str
    read_score: float
    rank_score: float = 0.0
    score_text: str = ""
    uncertain: bool = False
    rank_inferred: bool = False
    screen: int = 0
    row: int = 0
    crop: np.ndarray | None = field(default=None, repr=False, compare=False)
    read_rank: int | None = None  # the digits as read when ``rank`` was inferred (None = unreadable)

    @property
    def text(self) -> str:
        return f"{self.rank}|{self.name}|{self.score_text}"


def read_leaderboard_rows(frame: np.ndarray, layout: ListLayout, reader: Any | None = None, *,
                          screen: int = 0, keep_crops: bool = False) -> list[LeaderRow]:
    """Rank and name of every visible row (rows whose name and rank are both empty are skipped). A row with an
    unreadable rank gets the rank implied by the screen's other rows (ranks are consecutive down the list), flagged
    ``uncertain`` + ``rank_inferred``."""
    from bloonsim.screen.imaging import crop
    from bloonsim.screen.readers.text import parse_int

    reader = reader or _make_reader()
    rows: list[LeaderRow] = []
    for i in range(layout.rows):
        rk_txt, rk_s = _read_field(reader, frame, layout.field_rect(i, "rank"), layout.fields["rank"])
        nm, nm_s = _read_field(reader, frame, layout.field_rect(i, "name"), layout.fields["name"])
        sc = ""
        if "score" in layout.fields:
            sc, _ = _read_field(reader, frame, layout.field_rect(i, "score"), layout.fields["score"])
        if not nm and not rk_txt:
            continue
        rank = parse_int(rk_txt)
        r = LeaderRow(rank, nm, nm_s, rk_s, sc, screen=screen, row=i)
        if keep_crops:
            r.crop = crop(_rgb(frame), layout.row_rect(i)).copy()
        rows.append(r)
    # ranks are consecutive down the list: the offset (rank - row) most rows agree on fixes an unread rank, and
    # overrides a read that disagrees with at least two agreeing rows (a misread digit, "100" read as "10")
    offs = [r.rank - r.row for r in rows if r.rank is not None]
    if offs:
        vals, counts = np.unique(np.asarray(offs), return_counts=True)
        off = int(vals[int(np.argmax(counts))])
        for r in rows:
            if r.rank is None or (r.rank - r.row != off and counts.max() >= 2):
                r.read_rank = r.rank
                r.rank = r.row + off
                r.rank_inferred = True
    for r in rows:
        if r.read_score < UNCERTAIN_SCORE or len(r.name) < MIN_NAME_GLYPHS or r.rank_inferred:
            r.uncertain = True
    return [r for r in rows if r.rank is not None]


@dataclass
class T100Entry:
    rank: int
    name: str
    score_text: str = ""
    read_score: float = 0.0
    uncertain: bool = False
    #: where it was read (for route B2: scroll ``screen`` times, then row ``row``)
    screen: int = 0
    row: int = 0
    alt_names: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class T100Board:
    """The cached top-N of one board (``t100_<board>_<date>.json``)."""

    board: str
    board_date: str
    read_at: float
    entries: dict[int, T100Entry] = field(default_factory=dict)
    screens: int = 0
    limit: int = TOP_N
    crop_files: dict[int, str] = field(default_factory=dict)
    _crops: dict[int, np.ndarray] = field(default_factory=dict, repr=False)

    def merge(self, rows: Iterable[LeaderRow]) -> int:
        """Add one screen's rows; returns how many ranks were new or improved. Ranks above ``limit`` are dropped:
        only the top ``limit`` are ever cached."""
        changed = 0
        for r in rows:
            if r.rank is None or not (1 <= r.rank <= self.limit):
                continue
            e = self.entries.get(r.rank)
            new = T100Entry(r.rank, r.name, r.score_text, round(r.read_score, 4), r.uncertain, r.screen, r.row)
            if e is None:
                self.entries[r.rank] = new
                changed += 1
            else:
                # a read replaces the cached one when it is better and its rank was read, not inferred
                better = not r.rank_inferred and (r.read_score > e.read_score + 0.02 or (e.uncertain and not r.uncertain))
                differ = bool(r.name) and name_key(e.name) != name_key(r.name)
                if better:
                    alts = [a for a in e.alt_names if name_key(a) != name_key(r.name)]
                    if differ and e.name not in alts:
                        alts.append(e.name)
                    new.alt_names = alts
                    self.entries[r.rank] = new
                    changed += 1
                elif differ and r.name not in e.alt_names:
                    e.alt_names.append(r.name)
                cur = self.entries[r.rank]
                if cur.alt_names:
                    cur.uncertain = True  # two different names were read for one rank
            if r.crop is not None and self.entries[r.rank].screen == r.screen:
                self._crops[r.rank] = r.crop
        return changed

    @property
    def max_rank(self) -> int:
        return max(self.entries, default=0)

    def complete(self) -> bool:
        return all(k in self.entries for k in range(1, self.limit + 1))

    def missing(self) -> list[int]:
        return [k for k in range(1, self.max_rank + 1) if k not in self.entries]

    def sorted_entries(self) -> list[T100Entry]:
        return [self.entries[k] for k in sorted(self.entries)]

    def age_h(self, now: float | None = None) -> float:
        return ((time.time() if now is None else now) - self.read_at) / 3600.0

    def fresh(self, now: float | None = None, max_age_h: float = CACHE_MAX_AGE_H) -> bool:
        return self.age_h(now) <= max_age_h and bool(self.entries)

    # ---- file ----
    def to_dict(self) -> dict[str, Any]:
        return {"schema": CACHE_SCHEMA, "version": CACHE_VERSION, "board": self.board, "board_date": self.board_date,
                "read_at": self.read_at, "screens": self.screens, "limit": self.limit,
                "complete": self.complete(), "missing": self.missing(),
                "entries": [e.to_dict() for e in self.sorted_entries()], "crops": {str(k): v for k, v in
                                                                                  sorted(self.crop_files.items())}}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "T100Board":
        if d.get("schema") != CACHE_SCHEMA:
            raise ValueError(f"not a T100 cache: schema {d.get('schema')!r}")
        b = cls(str(d["board"]), str(d["board_date"]), float(d["read_at"]), screens=int(d.get("screens", 0)),
                limit=int(d.get("limit", TOP_N)))
        for e in d.get("entries", []):
            b.entries[int(e["rank"])] = T100Entry(**{k: e[k] for k in T100Entry.__dataclass_fields__ if k in e})
        b.crop_files = {int(k): v for k, v in (d.get("crops") or {}).items()}
        return b

    def save(self, directory: str | Path, *, crops: bool = True) -> Path:
        """Write ``t100_<board>_<date>.json`` (+ ``t100_<board>_<date>/rank_<n>.png`` row crops when kept)."""
        from bloonsim.screen.imaging import save_png

        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        stem = f"t100_{self.board}_{self.board_date.replace('-', '')}"
        if crops and self._crops:
            cd = d / stem
            cd.mkdir(exist_ok=True)
            for k, img in sorted(self._crops.items()):
                p = cd / f"rank_{k:03d}.png"
                save_png(p, img)
                self.crop_files[k] = f"{stem}/{p.name}"
        out = d / f"{stem}.json"
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")
        tmp.replace(out)
        return out

    @classmethod
    def load(cls, path: str | Path) -> "T100Board":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def cache_path(directory: str | Path, board: str, date: str) -> Path:
    return Path(directory) / f"t100_{board}_{date.replace('-', '')}.json"


def load_fresh_board(directory: str | Path, board: str, *, now: float | None = None,
                     max_age_h: float = CACHE_MAX_AGE_H) -> T100Board | None:
    """The newest ``t100_<board>_*.json`` in ``directory`` if it was read within ``max_age_h`` hours, else None
    (the session then re-reads the board; a stale board is never used)."""
    best: T100Board | None = None
    for p in sorted(Path(directory).glob(f"t100_{board}_*.json")):
        try:
            b = T100Board.load(p)
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        if b.board == board and (best is None or b.read_at > best.read_at):
            best = b
    return best if best is not None and best.fresh(now, max_age_h) else None


class ListScroller(Protocol):
    """What :func:`scan_leaderboard` needs from the navigator: the current screenshot and one scroll step (a drag
    of the list area, ``backends.py`` move / down / up). The navigator asserts the state before each."""

    def grab(self) -> np.ndarray: ...

    def scroll(self) -> None: ...


def scan_leaderboard(scroller: ListScroller, layout: ListLayout, board: str = "global", *,
                     reader: Any | None = None, max_screens: int = 15, now: float | None = None,
                     keep_crops: bool = True, limit: int = TOP_N) -> T100Board:
    """Read the visible rows, scroll, re-read, until rank ``limit`` is seen or the rows stop changing (two equal
    screens) or ``max_screens``; merge every screen into one :class:`T100Board`."""
    if board not in BOARDS:
        raise ValueError(f"board must be one of {BOARDS}, not {board!r}")
    reader = reader or _make_reader()
    t = time.time() if now is None else now
    b = T100Board(board, _dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d"), t, limit=limit)
    prev: list[str] | None = None
    for s in range(max_screens):
        rows = read_leaderboard_rows(scroller.grab(), layout, reader, screen=s, keep_crops=keep_crops)
        b.screens = s + 1
        texts = [r.text for r in rows]
        b.merge(rows)
        if b.max_rank >= limit or (prev is not None and texts == prev):
            break
        prev = texts
        scroller.scroll()
    return b


class T100Index:
    """Name -> cached entry. ``lookup`` tries the exact key, then Levenshtein <= 1 for names of
    ``FUZZY_MIN_GLYPHS``+ glyphs, then (``uncertain`` entries only) a prefix of ``PREFIX_MIN_GLYPHS``+ glyphs. A read
    name that matches none of these is not a T100 player."""

    def __init__(self, board: T100Board) -> None:
        self.board = board
        self.by_key: dict[str, T100Entry] = {}
        for e in board.sorted_entries():
            for n in [e.name, *e.alt_names]:
                k = name_key(n)
                if k and k not in self.by_key:
                    self.by_key[k] = e

    def lookup(self, name: str) -> tuple[T100Entry, str] | None:
        k = name_key(name)
        if not k:
            return None
        e = self.by_key.get(k)
        if e is not None:
            return e, "exact"
        best: tuple[int, int, T100Entry] | None = None
        if len(k) >= FUZZY_MIN_GLYPHS:
            for ck, ce in self.by_key.items():
                if len(ck) < FUZZY_MIN_GLYPHS:
                    continue
                d = levenshtein(k, ck, cap=1)
                if d <= 1 and (best is None or (d, ce.rank) < (best[0], best[1])):
                    best = (d, ce.rank, ce)
        if best is not None:
            return best[2], "fuzzy"
        for ck, ce in self.by_key.items():
            if ce.uncertain and len(ck) >= PREFIX_MIN_GLYPHS and len(k) >= PREFIX_MIN_GLYPHS and (
                    k.startswith(ck) or ck.startswith(k)):
                return ce, "prefix"
        return None


# ------------------------------------------------------------------------------------------------------------------
# replay-list rows

@dataclass
class ReplayRow:
    index: int
    left: str
    right: str
    map: str = ""
    viewers: int | None = None
    date: str = ""
    kind: str | None = None  # "live" | "recorded" | None (not shown / not read)
    score: float = 0.0  # mean read score of the two names
    left_score: float = 0.0
    right_score: float = 0.0

    @property
    def row_text(self) -> str:
        """The key a recorded match is remembered by (never recorded twice)."""
        return " | ".join([self.left, self.right, self.map, self.date])

    @property
    def names_readable(self) -> bool:
        return (len(self.left) >= MIN_NAME_GLYPHS and self.left_score >= UNCERTAIN_SCORE) or (
            len(self.right) >= MIN_NAME_GLYPHS and self.right_score >= UNCERTAIN_SCORE)


def _kind_of(word: str) -> str | None:
    w = word.casefold()
    if not w:
        return None
    return "live" if "live" in w else "recorded"


def read_replay_rows(frame: np.ndarray, layout: ListLayout, reader: Any | None = None) -> list[ReplayRow]:
    """Both names (+ map, viewers, date, live / recorded when the layout has those columns) of each visible row;
    rows with no readable text are skipped."""
    from bloonsim.screen.readers.text import parse_int

    reader = reader or _make_reader()
    out = []
    for i in range(layout.rows):
        vals: dict[str, tuple[str, float]] = {}
        for k in ("left", "right", "map", "viewers", "date", "kind"):
            if k in layout.fields:
                vals[k] = _read_field(reader, frame, layout.field_rect(i, k), layout.fields[k])
        (lt, ls), (rt, rs) = vals.get("left", ("", 0.0)), vals.get("right", ("", 0.0))
        if not lt and not rt:
            continue
        out.append(ReplayRow(i, lt, rt, vals.get("map", ("", 0))[0],
                             parse_int(vals["viewers"][0]) if "viewers" in vals else None,
                             vals.get("date", ("", 0))[0], _kind_of(vals.get("kind", ("", 0))[0]),
                             float(np.mean([ls, rs])), ls, rs))
    return out


# ------------------------------------------------------------------------------------------------------------------
# attribution

@dataclass
class Pick:
    """A selected match: the sidecar ``<trace stem>.meta.json`` and the session-log row hold these fields."""

    t100_player: str
    rank: int
    board: str
    board_date: str
    picked_via: str  # "B1" | "B2" | "C"
    row_text: str
    opponent: str | None = None
    replay_kind: str | None = None  # "live" | "recorded" | None
    session_id: str = ""
    opponent_rank: int | None = None  # the other side is T100 too
    matched_by: str = ""  # "exact" | "fuzzy" | "prefix" | "list filter" (B2 row without readable names)
    row_index: int = 0
    category: str | None = None  # route C: "popular" | "recent"
    picked_at: float = 0.0

    REQUIRED = ("t100_player", "rank", "board", "board_date", "opponent", "picked_via", "row_text", "replay_kind",
                "session_id")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sidecar_path(trace: str | Path) -> Path:
    """``<dir>/<trace stem>.meta.json`` next to the ``.btrace`` (``build_dataset.py`` globs ``*.btrace`` only)."""
    p = Path(trace)
    return p.with_name(p.stem + ".meta.json")


def write_sidecar(trace: str | Path, pick: Pick, extra: Mapping[str, Any] | None = None) -> Path:
    """Write the sidecar at the moment the recorder's ``recording match N to <path>`` line names the trace."""
    out = sidecar_path(trace)
    d = {"schema": SIDECAR_SCHEMA, "version": SIDECAR_VERSION, "trace": Path(trace).name, **pick.to_dict()}
    if extra:
        d.update({k: v for k, v in extra.items() if k not in d})
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1, sort_keys=False), encoding="utf-8")
    tmp.replace(out)
    return out


def read_sidecar(trace: str | Path) -> dict[str, Any] | None:
    p = sidecar_path(trace)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def session_log_row(pick: Pick, event: str = "picked", *, trace: str | Path | None = None,
                    now: float | None = None) -> dict[str, Any]:
    row = {"ts": time.time() if now is None else now, "event": event, **pick.to_dict()}
    if trace is not None:
        row["trace"] = str(trace)
    return row


def append_jsonl(path: str | Path, row: Mapping[str, Any]) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=False) + "\n")


# ------------------------------------------------------------------------------------------------------------------
# route strategy

@dataclass(frozen=True)
class SearchName:
    """B1: type ``name`` into ``REPLAY_LIST.search_field``, return, then :meth:`Picker.choose` the result rows."""
    name: str
    rank: int


@dataclass(frozen=True)
class OpenStats:
    """B2: ``LEADERBOARD`` -> scroll ``screen`` times -> the row of ``rank`` (verify with :meth:`Picker.locate_rank`)
    -> ``PLAYER_STATS`` -> replays -> :meth:`Picker.choose` the filtered list."""
    name: str
    rank: int
    screen: int
    row: int


@dataclass(frozen=True)
class ScanList:
    """C: open the ``category`` tab of ``REPLAY_LIST`` and :meth:`Picker.choose` its rows."""
    category: str


@dataclass(frozen=True)
class OpenRow:
    """Click ``REPLAY_LIST.row[index]``; ``pick`` is the attribution for the sidecar."""
    index: int
    pick: Pick


@dataclass(frozen=True)
class Scroll:
    """Scroll the current list one screen and :meth:`Picker.choose` again."""
    category: str | None = None


@dataclass(frozen=True)
class NextPlayer:
    """This target gave nothing: back out and ask :meth:`Picker.plan` again."""
    reason: str


@dataclass(frozen=True)
class NoneAvailable:
    """No T100 match is available: the session records nothing more (never an arbitrary match)."""
    reason: str


Action = SearchName | OpenStats | ScanList | OpenRow | Scroll | NextPlayer | NoneAvailable


@dataclass
class Capabilities:
    """What D2 showed this client supports (None = not known yet)."""

    stats_replays: bool | None = None  # PLAYER_STATS has a replays / view-matches button (route B2)
    user_search: bool | None = None  # the Battles TV search finds a player's matches by name (route B1)
    newest_first: bool = True  # list rows are ordered newest first


class SeenRows:
    """Row texts already picked (persisted JSON list), so the same match is never recorded twice."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.rows: set[str] = set()
        if self.path and self.path.is_file():
            self.rows = set(json.loads(self.path.read_text(encoding="utf-8")).get("rows", []))

    def __contains__(self, text: str) -> bool:
        return text in self.rows

    def add(self, text: str) -> None:
        self.rows.add(text)
        self._save()

    def discard(self, text: str) -> None:
        self.rows.discard(text)
        self._save()

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"rows": sorted(self.rows)}, indent=1), encoding="utf-8")


class Picker:
    """Route strategy over a fresh T100 cache. ``plan()`` says what to open next; ``choose(rows, action)`` picks a
    row of the list that action opened (or scrolls / moves on / gives up). Only rows whose names match a cached
    T100 entry are ever opened (route B2 also trusts the player-filtered list when its rows carry no readable
    names); with none left the answer is :class:`NoneAvailable`.

    Rotation: targets round-robin from rank 1; a player whose list is empty or fully recorded is skipped for the
    rest of the session. Route ``auto``: B2 when D2 showed the stats-screen replays button, else B1 (disabled after
    ``B1_EMPTY_LIMIT`` empty searches in a row: the search is then a match-ID search), else C."""

    def __init__(self, board: T100Board | None, *, route: str = "auto", caps: Capabilities | None = None,
                 seen: SeenRows | None = None, session_id: str = "", prefer_recorded: bool = False,
                 now: Callable[[], float] = time.time, max_age_h: float = CACHE_MAX_AGE_H,
                 log: Callable[[dict[str, Any]], None] | None = None) -> None:
        if route not in ROUTES:
            raise ValueError(f"route must be one of {ROUTES}, not {route!r}")
        self.board = board
        self.index = T100Index(board) if board is not None else None
        self.route = route
        self.caps = caps or Capabilities()
        self.seen = seen if seen is not None else SeenRows()
        self.session_id = session_id
        self.prefer_recorded = prefer_recorded
        self.now = now
        self.max_age_h = max_age_h
        self.log = log
        self.exhausted: set[int] = set()
        self.cursor = 0
        self.b1_empty = 0
        self.b1_disabled = route == "auto" and self.caps.user_search is False
        self.c_misses = {c: 0 for c in C_CATEGORIES}
        self.c_category = 0
        self.picks: list[Pick] = []

    # ---- helpers ----
    def _emit(self, **row: Any) -> None:
        if self.log is not None:
            self.log({"ts": self.now(), "component": "picker", **row})

    def _targets(self) -> list[T100Entry]:
        return [e for e in self.board.sorted_entries() if e.rank not in self.exhausted] if self.board else []

    def active_route(self) -> str | None:
        if self.route != "auto":
            if self.route == "B1" and self.b1_disabled:
                return None
            return self.route
        if self.caps.stats_replays:
            return "B2"
        if not self.b1_disabled and self.caps.user_search is not False:
            return "B1"
        return "C"

    def _next_target(self) -> T100Entry | None:
        ts = self._targets()
        if not ts:
            return None
        # round-robin: the first not-exhausted rank after the last target, wrapping to the top
        after = [e for e in ts if e.rank > self.cursor]
        e = after[0] if after else ts[0]
        self.cursor = e.rank
        return e

    # ---- plan ----
    def plan(self) -> Action:
        if self.board is None or not self.board.entries:
            return self._none("leaderboard not read: no T100 names cached")
        if not self.board.fresh(self.now(), self.max_age_h):
            return self._none(f"T100 cache is {self.board.age_h(self.now()):.1f} h old (> {self.max_age_h:g} h)")
        route = self.active_route()
        if route is None:
            return self._none("route B1 disabled (search returned nothing for "
                              f"{B1_EMPTY_LIMIT} names: a match-ID search on this client)")
        if route == "C":
            while self.c_category < len(C_CATEGORIES):
                cat = C_CATEGORIES[self.c_category]
                if self.c_misses[cat] < C_SCREENS_PER_CATEGORY:
                    return ScanList(cat)
                self.c_category += 1
            return self._none(f"no T100 match available ({C_SCREENS_PER_CATEGORY} screens of "
                              f"{' / '.join(C_CATEGORIES)} without a T100 row)")
        e = self._next_target()
        if e is None:
            return self._none("every T100 player's list is empty or already recorded this session")
        if route == "B1":
            return SearchName(e.name, e.rank)
        return OpenStats(e.name, e.rank, e.screen, e.row)

    def _none(self, reason: str) -> NoneAvailable:
        self._emit(event="none_available", reason=reason)
        return NoneAvailable(reason)

    # ---- choose ----
    def _order(self, rows: Sequence[ReplayRow]) -> list[ReplayRow]:
        rs = list(rows) if self.caps.newest_first else list(reversed(rows))
        if self.prefer_recorded:
            rs.sort(key=lambda r: {"recorded": 0, None: 1, "live": 2}[r.kind])  # stable: keeps newest first
        return rs

    def _match_row(self, r: ReplayRow) -> tuple[T100Entry, str, str | None, int | None, str] | None:
        """(entry, player name as read, opponent, opponent rank, how) when a side of ``r`` is a T100 name."""
        assert self.index is not None
        hits = []
        for side, other in ((r.left, r.right), (r.right, r.left)):
            h = self.index.lookup(side)
            if h is not None:
                hits.append((h[0], side, other, h[1]))
        if not hits:
            return None
        hits.sort(key=lambda h: ({"exact": 0, "fuzzy": 1, "prefix": 2}[h[3]], h[0].rank))
        e, side, other, how = hits[0]
        orank = None
        if len(hits) > 1:
            orank = hits[1][0].rank
        return e, side, (other or None), orank, how

    def _pick(self, r: ReplayRow, e: T100Entry, opponent: str | None, orank: int | None, how: str, via: str,
              category: str | None = None) -> OpenRow:
        assert self.board is not None
        p = Pick(t100_player=e.name, rank=e.rank, board=self.board.board, board_date=self.board.board_date,
                 picked_via=via, row_text=r.row_text, opponent=opponent, replay_kind=r.kind,
                 session_id=self.session_id, opponent_rank=orank, matched_by=how, row_index=r.index,
                 category=category, picked_at=self.now())
        self.seen.add(r.row_text)
        self.picks.append(p)
        self._emit(event="picked", **p.to_dict())
        return OpenRow(r.index, p)

    def choose(self, rows: Sequence[ReplayRow], after: Action) -> Action:
        """The rows of the list ``after`` opened (``SearchName`` results, ``OpenStats`` filtered list, ``ScanList``
        category) -> the row to open, or what to do instead."""
        if isinstance(after, SearchName):
            return self._choose_b1(rows, after)
        if isinstance(after, OpenStats):
            return self._choose_b2(rows, after)
        if isinstance(after, ScanList):
            return self._choose_c(rows, after.category)
        raise TypeError(f"choose() follows SearchName / OpenStats / ScanList, not {type(after).__name__}")

    def _choose_b1(self, rows: Sequence[ReplayRow], a: SearchName) -> Action:
        if not rows:
            self.b1_empty += 1
            self.exhausted.add(a.rank)
            if self.b1_empty >= B1_EMPTY_LIMIT:
                self.b1_disabled = True
                self._emit(event="b1_disabled", empty_searches=self.b1_empty)
            return NextPlayer(f"search for {a.name!r} returned nothing")
        self.b1_empty = 0
        target_first = []
        others = []
        for r in self._order(rows):
            if r.row_text in self.seen:
                continue
            m = self._match_row(r)
            if m is None:
                continue  # neither name is a T100 player: never opened
            (target_first if m[0].rank == a.rank else others).append((r, m))
        for r, (e, _side, opp, orank, how) in target_first + others:
            return self._pick(r, e, opp, orank, how, "B1")
        self.exhausted.add(a.rank)
        return NextPlayer(f"no new T100 row in the search results for {a.name!r}")

    def _choose_b2(self, rows: Sequence[ReplayRow], a: OpenStats) -> Action:
        assert self.board is not None
        target = self.board.entries.get(a.rank)
        for r in self._order(rows):
            if r.row_text in self.seen:
                continue
            m = self._match_row(r)
            if m is not None:
                e, _side, opp, orank, how = m
                return self._pick(r, e, opp, orank, how, "B2")
            if not r.names_readable and target is not None:
                # the list was opened from this player's stats screen (filtered to them); no readable name contradicts it
                opp = None
                return self._pick(r, target, opp, None, "list filter", "B2")
            self._emit(event="row_skipped", reason="readable names, none in the T100 cache", row_text=r.row_text)
        self.exhausted.add(a.rank)
        return NextPlayer(f"{a.name!r}: list empty or fully recorded")

    def _choose_c(self, rows: Sequence[ReplayRow], category: str) -> Action:
        for r in self._order(rows):
            if r.row_text in self.seen:
                continue
            m = self._match_row(r)
            if m is not None:
                e, _side, opp, orank, how = m
                self.c_misses[category] = 0
                return self._pick(r, e, opp, orank, how, "C", category)
        self.c_misses[category] = self.c_misses.get(category, 0) + 1
        if self.c_misses[category] < C_SCREENS_PER_CATEGORY:
            return Scroll(category)
        return self.plan()  # the next category, or NoneAvailable after the last one

    def skip(self, rank: int, reason: str = "") -> None:
        """Skip the player of ``rank`` for the rest of the session without counting an empty search (e.g. a name the
        search field cannot type)."""
        self.exhausted.add(int(rank))
        self._emit(event="skipped", rank=int(rank), reason=reason)

    def release(self, pick: Pick, reason: str = "") -> None:
        """The opened row never started recording (spectate failed): forget it so a later visit may retry."""
        self.seen.discard(pick.row_text)
        self._emit(event="released", reason=reason, row_text=pick.row_text)

    def locate_rank(self, rows: Sequence[LeaderRow], rank: int, name: str | None = None) -> int | None:
        """B2 helper: the on-screen row index that shows ``rank`` (and, when given, a name with the same key or
        within the fuzzy distance), else None (the navigator scrolls and retries, never clicks a guess)."""
        for r in rows:
            if r.rank != rank:
                continue
            if name is None:
                return r.row
            a, b = name_key(r.name), name_key(name)
            if a == b or (min(len(a), len(b)) >= FUZZY_MIN_GLYPHS and levenshtein(a, b, cap=1) <= 1):
                return r.row
        return None


# ------------------------------------------------------------------------------------------------------------------
# acceptance

#: (mode, ruleset) groups a useful trace may belong to (the dataset's grouping, dataset_tables.py)
ACCEPT_GROUPS: tuple[tuple[str, str], ...] = (("Arena", "Default"),)
MIN_ROUND = 12


@dataclass
class RulesCheck:
    action: str  # "accept" | "abort" | "wait"
    mode: str | None = None
    ruleset: str | None = None
    rules: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def early_rules_check(setups: Mapping[int, Mapping[str, Any]] | Sequence[Mapping[str, Any]], *,
                      groups: Sequence[tuple[str, str]] = ACCEPT_GROUPS, root: str | Path | None = None) -> RulesCheck:
    """Within the first seconds of ``SPECTATING``: the ring's ``setup`` records (``game_mode_name``, ``rules``)
    -> ``accept`` (a wanted group), ``abort`` (anything else: quit spectating, next match) or ``wait`` (no setup
    record yet). Both slots must agree; rules that resolve to no ruleset abort."""
    from bloonsim.trace.setup import resolve_mode_ruleset

    recs = list(setups.values()) if isinstance(setups, Mapping) else list(setups)
    recs = [r for r in recs if r]
    if not recs:
        return RulesCheck("wait", notes=["no setup record yet"])
    res = []
    for r in recs:
        mode, rs, notes = resolve_mode_ruleset(r.get("game_mode_name"), list(r.get("rules", [])), root)
        res.append((mode, rs, list(r.get("rules", [])), notes))
    mode, rs, rules, notes = res[0]
    if any((m, s) != (mode, rs) for m, s, _r, _n in res[1:]):
        return RulesCheck("abort", mode, rs, rules, notes + [f"slots disagree: {[(m, s) for m, s, _r, _n in res]}"])
    ok = (mode, rs) in {tuple(g) for g in groups}
    return RulesCheck("accept" if ok else "abort", mode, rs, rules, notes)


def head_meta(path: str | Path, max_records: int = 20000) -> tuple[dict[str, Any] | None, dict[int, dict[str, Any]]]:
    """(match record, first setup record per slot) from the start of a trace: stops at the first frame once both
    setups were read (they precede the frames), so a 180 MB trace answers in milliseconds."""
    from bloonsim.trace import format as F
    from bloonsim.trace.reader import Trace, TraceFormatError, iter_raw_records, read_header

    tr = Trace(path)
    match = None
    setups: dict[int, dict[str, Any]] = {}
    try:
        with Path(path).open("rb") as fh:
            read_header(fh)
            for n, (t, payload) in enumerate(iter_raw_records(fh)):
                if t == F.R_MATCH and match is None:
                    match = tr.decode(t, payload)
                elif t == F.R_SETUP:
                    d = tr.decode(t, payload)
                    setups.setdefault(int(d["slot"]), d)
                elif t == F.R_FRAME and match is not None and len(setups) >= 2:
                    break
                if n >= max_records:
                    break
    except TraceFormatError:
        pass
    return match, setups


def scan_result(path: str | Path) -> dict[str, Any]:
    """The dataset's ``result`` (:func:`bloonsim.trace.dataset._result`: final lives / round per slot, winner,
    ``ended`` = ``lives`` | ``trace_end``) from one pass that decodes only the frame, player and round records."""
    from bloonsim.trace import format as F
    from bloonsim.trace.reader import Trace, TraceFormatError, iter_raw_records, read_header

    tr = Trace(path)
    last: list[tuple[int, int] | None] = [None, None]
    slot = None
    pl = rd = None
    ticks = [None, 0]
    truncated = False
    try:
        with Path(path).open("rb") as fh:
            read_header(fh)
            for t, payload in iter_raw_records(fh):
                if t == F.R_FRAME:
                    d = tr.decode(t, payload)
                    slot, pl, rd = int(d["slot"]), None, None
                    if slot in (0, 1):
                        ticks[0] = d["tick"] if ticks[0] is None else ticks[0]
                        ticks[1] = max(ticks[1], int(d["tick"]))
                elif slot is None:
                    continue
                elif t == F.R_PLAYER:
                    pl = tr.decode(t, payload)
                elif t == F.R_ROUND:
                    rd = tr.decode(t, payload)
                elif t == F.R_FRAME_END:
                    if slot in (0, 1) and pl is not None:
                        last[slot] = (int(pl["lives"]), int(rd["round"]) if rd is not None else 0)
                    slot = None
    except TraceFormatError:
        truncated = True
    final = [v[0] if v else None for v in last]
    rnd = max((v[1] if v else 0) for v in last)
    dead = [s for s in (0, 1) if final[s] is not None and final[s] <= 0]
    winner = (1 - dead[0]) if len(dead) == 1 else None
    leader = None
    if None not in final and final[0] != final[1]:
        leader = 0 if final[0] > final[1] else 1
    out = {"final_lives": final, "final_round": rnd, "winner": winner, "ended": "lives" if dead else "trace_end",
           "leader": leader}
    if truncated:
        out["truncated"] = True
    out["ticks"] = ticks
    return out


def trace_summary(path: str | Path, *, scan_frames: bool = True) -> dict[str, Any]:
    """The fields of a dataset match record that acceptance reads (``kind, mode, ruleset, rules, result``), from
    the trace itself; ``scan_frames=False`` skips the frame pass (``result`` is then None)."""
    from bloonsim.trace.dataset import classify_kind

    p = Path(path)
    match, setups = head_meta(p)
    rc = early_rules_check(setups)
    # classify_kind reads only ``.match`` (spectating / online_flag): the head's match record, no full-file scan
    kind = classify_kind(SimpleNamespace(match=match), rc.mode or "", p)  # type: ignore[arg-type]
    return {"match_id": p.stem, "kind": kind, "mode": rc.mode, "ruleset": rc.ruleset, "rules": rc.rules,
            "spectating": bool((match or {}).get("spectating")), "local_slot": (match or {}).get("local_slot"),
            "rules_check": rc.action, "result": scan_result(p) if scan_frames else None}


@dataclass
class Verdict:
    useful: bool
    reasons: list[str]
    kind: str | None = None
    group: str | None = None
    ended: str | None = None
    final_round: int | None = None
    winner: int | None = None


def accept_record(rec: Mapping[str, Any], *, min_round: int = MIN_ROUND,
                  groups: Sequence[tuple[str, str]] = ACCEPT_GROUPS) -> Verdict:
    """Post-hoc acceptance of a dataset match record (or :func:`trace_summary`): ``kind = battles_tv``, the group
    (``mode/ruleset``) wanted, ``result.ended = lives`` with a winner, ``final_round >= min_round``."""
    reasons = []
    kind = rec.get("kind")
    group = f"{rec.get('mode')}/{rec.get('ruleset')}"
    if kind != "battles_tv":
        reasons.append(f"kind {kind} (not battles_tv)")
    if (rec.get("mode"), rec.get("ruleset")) not in {tuple(g) for g in groups}:
        reasons.append(f"rules {group} (not {', '.join('/'.join(g) for g in groups)})")
    res = rec.get("result") or {}
    ended, fr, win = res.get("ended"), res.get("final_round"), res.get("winner")
    if rec.get("result") is None:
        reasons.append("result not scanned")
    else:
        if ended != "lives":
            reasons.append(f"ended {ended} (no game over in the trace)")
        elif win is None:
            reasons.append("no winner")
        if fr is None or fr < min_round:
            reasons.append(f"final round {fr} < {min_round}")
    return Verdict(not reasons, reasons, kind, group, ended, fr, win)


def accept_trace(path: str | Path, *, min_round: int = MIN_ROUND,
                 groups: Sequence[tuple[str, str]] = ACCEPT_GROUPS, full: bool = False) -> tuple[Verdict, dict[str, Any]]:
    """(verdict, summary) of a trace. The frame pass runs only when the cheap checks (kind, rules) pass, unless
    ``full``."""
    s = trace_summary(path, scan_frames=False)
    pre = accept_record({**s, "result": {"ended": "lives", "winner": 0, "final_round": min_round}},
                        min_round=min_round, groups=groups)
    if pre.useful or full:
        s["result"] = scan_result(path)
    v = accept_record(s, min_round=min_round, groups=groups)
    return v, s


# ------------------------------------------------------------------------------------------------------------------
# self-check for the user's rule (the test calls it; cheap enough to run at import in a session too)

def string_constants(path: str | Path | None = None) -> list[str]:
    """Every string literal of this module except docstrings (what code could pass to a template lookup)."""
    src = Path(path or __file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            b = node.body
            if b and isinstance(b[0], ast.Expr) and isinstance(getattr(b[0], "value", None), ast.Constant):
                docs.add(id(b[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


__all__ = [
    "BOARDS", "TOP_N", "TEMPLATE_SET", "FORBIDDEN_ART", "assert_no_rank_art", "TextField", "ListLayout",
    "load_layouts", "PanelTextReader", "name_key", "levenshtein", "LeaderRow", "read_leaderboard_rows", "T100Entry",
    "T100Board", "cache_path", "load_fresh_board", "ListScroller", "scan_leaderboard", "T100Index", "ReplayRow",
    "read_replay_rows", "Pick", "sidecar_path", "write_sidecar", "read_sidecar", "session_log_row", "append_jsonl",
    "SearchName", "OpenStats", "ScanList", "OpenRow", "Scroll", "NextPlayer", "NoneAvailable", "Capabilities",
    "SeenRows", "Picker", "RulesCheck", "early_rules_check", "head_meta", "scan_result", "trace_summary", "Verdict",
    "accept_record", "accept_trace", "string_constants",
]
