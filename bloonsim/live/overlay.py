"""The live overlay: what the bot sees, decides and clicks, drawn over the game window (FEATURE_QUEUE §1).  [IO]

docs/backlog/FEATURE_QUEUE.md §1 ("Live play on the real game") is the design; this docstring is the summary.

**Read only.** A separate process that only reads what the bot's own infrastructure already publishes; it never
sends input (no ``CGEventPost``, nothing into ``/btdb_input``), never touches the game's memory and never writes a
segment or a log:

* ``/btdb_input`` (the dylib's in-process input ring, ``btv.inproc``), mapped ``PROT_READ``: every MOVE / CLICK /
  DOWN / UP / DRAG / KEY command the bot issued and the drain's result: the bot's cursor and its clicks;
* ``/btdb_screen`` (``btv.memscreen.ScreenReader``, read-only): which screen is up, whether the game draws;
* ``/btdb_live`` (the recorder's ring) through ``feed.open_live(channel="ring")`` + ``MemoryFeed`` on a thread
  (``--state ring``, the default; the read-only path of ``python -m bloonsim.live.feed watch``): our cash, income,
  lives, the round, the opponent's cash and income as last network-synced (with the age of that net tick), the
  waves on our track and the opponent's queue against us. ``--state logs`` takes them from the decision log instead
  (no import in this process; values as of the last decision record);
* the live runner's logs (``live.run`` ``--latency-log`` / ``--decision-log`` / ``--actuation-log`` /
  ``--summary``, tailed as they grow, the gzip decision log too; ``--session DIR`` finds them in one folder: the
  arena run's ``--session-dir`` names ``lat.jsonl`` / ``dec.jsonl.gz`` / ``act.jsonl`` / ``summary.json``, else
  the newest ``*latency*`` / ``*decision*`` / ``*actuation*`` / ``*summary*`` file): every decision (think latency vs
  the ``budgets.json`` budgets), the decision log's records (the line pick, the newest threat / event verdict, the
  analysis-table rows of ``bloonsim.ui.table``, rush events, the vulnerability forks' break ticks and threat
  classes, the fix need, the bot's own planned sends) and every action with its result (labels the clicks: place /
  upgrade / sell / target / send / power / aim); at the session's end ``<session>/reading.md``'s class and first fix;
* the game window's bounds (``screen.backends.find_game_window``, refreshed every second) and the stop file.

**Drawn** (window points: the capture frame's top-left, the input ring's own coordinates, so no mapping but the
window origin): the bot's cursor (crosshair + trail), every click / key as a fading ring with its action label, and a
side strip over the opponent's half (``--beside``: beside the window, with a mini view of the window for the cursor):
state, decision, rush status, a 15 s timeline; a red banner when the actuator is disarmed, the stop file exists, the
window is lost or the input is dormant.

    python -m bloonsim.live.overlay [--session DIR] [--pid PID] [--beside] [--state ring|logs]
    python -m bloonsim.live.overlay --session DIR --render out.png [--background shot.png] [--state logs]

The window itself (``live.overlay_mac``): a borderless, transparent, floating AppKit window through ctypes,
``ignoresMouseEvents`` (click-through), on the one Space it is created on (start it on the game's Space), never
activated (accessory app): the game keeps focus and never sees it.
"""

from __future__ import annotations

import json
import math
import mmap
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

TICKS_PER_S = 60
REPO = Path(__file__).resolve().parents[2]
DEFAULT_TRACE_DIR = REPO / "game_data" / "traces"
#: the strip over the opponent's half, as fractions of the window bounds (x0, y0, x1, y1): the right field of the
#: real HUD (screen_calibration/lobby/in_match.png: 0.52-0.92 x 0.08-0.84)
STRIP_FRAC = (0.53, 0.085, 0.925, 0.835)
#: the banner row (fraction of the height, below the title bar)
BANNER_Y = 0.045
#: beside mode: the strip's width (pt) and its gap to the window
BESIDE_W = 440.0
BESIDE_GAP = 6.0
TRAIL_S = 0.6
RING_S = 1.6
TIMELINE_S = 15.0
#: a decision record older than this (game s) is drawn dimmed
STALE_S = 15.0
#: window points of the newest input commands taken for the cursor at attach (no rings for them)
ATTACH_BACKLOG = 4
#: an input ring whose drain heartbeat is older than this (s) belongs to a game that is not running: no cursor
INPUT_STALE_S = 5.0
#: a click joins the actuation row whose [t_first_input, t_last_input] holds its issue time, give or take this
JOIN_SLACK_S = 0.02
#: the logs' kinds and the file name patterns ``--session DIR`` looks for (the newest match; after the exact names)
LOG_KINDS = {"latency": "*latency*.jsonl", "decision": "*decision*.jsonl", "actuation": "*actuation*.jsonl",
             "summary": "*summary*.json"}
#: the exact names of the arena run's session folder (``live.run arena --session-dir``: ``run.ARENA_SESSION_PATHS``,
#: ``run.READING_NAME``), taken first when present
SESSION_NAMES = {"latency": ("lat.jsonl",), "decision": ("dec.jsonl.gz", "dec.jsonl"), "actuation": ("act.jsonl",),
                 "summary": ("summary.json",), "reading": ("reading.md",)}
#: the panel text's advance per character (SF Mono / Menlo: 0.60 em) at :func:`render`'s default 10.5 pt
CHAR_PT = 0.61 * 10.5
LEVELS: dict[str, tuple[int, int, int]] = {
    "alert": (255, 85, 75), "warn": (255, 190, 60), "go": (120, 235, 110), "ok": (150, 210, 255),
    "info": (235, 235, 235), "idle": (150, 150, 150), "dim": (120, 120, 120)}
CURSOR_COLOUR = (0, 230, 255)


def label_of_kind(kind: str | None) -> str:
    """An action class name (an actuation row's ``kind``) -> its click label (``ui.overlay.LABELS``)."""
    if not kind:
        return "click"
    try:
        from bloonsim.ui.overlay import LABELS
    except Exception:  # noqa: BLE001 - a label is cosmetic
        return str(kind)
    for cls, lab in LABELS.items():
        if cls.__name__ == kind:
            return lab
    return str(kind)


def label_colour(label: str) -> tuple[int, int, int]:
    try:
        from bloonsim.ui.overlay import LABEL_COLOURS
    except Exception:  # noqa: BLE001
        return (230, 230, 230)
    return LABEL_COLOURS.get(label, (230, 230, 230))


def _money(x: Any) -> str:
    return f"${float(x):,.0f}" if x is not None else "$?"


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(0, n - 1)] + "~"


# ------------------------------------------------------------------------------------------------------------------
# geometry
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class WindowGeom:
    """The game window: CG global points, top-left origin (``find_game_window``'s ``x y w h``), title bar included."""

    x: float
    y: float
    w: float
    h: float
    scale: float = 2.0
    id: int | None = None

    @classmethod
    def of(cls, win: dict[str, Any] | None, scale: float = 2.0) -> "WindowGeom | None":
        if not win or not win.get("w") or not win.get("h"):
            return None
        return cls(float(win["x"]), float(win["y"]), float(win["w"]), float(win["h"]), float(scale), win.get("id"))


@dataclass(frozen=True)
class Layout:
    """Where everything goes, in overlay points (top-left origin of the overlay window).

    ``rect``: the overlay window in CG global points (top-left); ``strip``: the side strip (x0, y0, x1, y1);
    ``view``: where window points are drawn (x0, y0, k): overlay = view origin + k x window point (over the window:
    (0, 0, 1); beside: the mini view at the strip's top); ``banner_y``: the banner row."""

    rect: tuple[float, float, float, float]
    strip: tuple[float, float, float, float]
    view: tuple[float, float, float]
    view_size: tuple[float, float]
    banner_y: float
    beside: bool

    @property
    def size(self) -> tuple[float, float]:
        return self.rect[2], self.rect[3]

    def to_overlay(self, x: float, y: float) -> tuple[float, float]:
        """A window point (the input ring's coordinates) -> an overlay point."""
        ox, oy, k = self.view
        return ox + k * float(x), oy + k * float(y)


def layout(win: WindowGeom, *, beside: bool = False, screen: tuple[float, float, float, float] | None = None,
           strip_w: float = BESIDE_W) -> Layout:
    """The overlay's layout for the game window ``win``. Over the window: the overlay is the window's rectangle (window
    point = overlay point) and the strip covers the opponent's half. ``beside``: a strip ``strip_w`` wide right of the
    window (left of it when ``screen`` (x, y, w, h) has no room on the right), with a mini view of the window."""
    if not beside:
        # [owner 2026-11-05: "move the text part of the overlay off the game, I just want to see the clicks"] the
        # overlay spans the window plus a strip right of it (left when the screen has no room): the cursor, the click
        # rings and the banners over the game, every text panel in the strip outside it
        pad = 8.0
        sx = win.w + BESIDE_GAP  # the strip's x in overlay points (right of the window)
        vx = 0.0
        rx = win.x
        if screen is not None and win.x + win.w + BESIDE_GAP + strip_w > screen[0] + screen[2] \
                and win.x - BESIDE_GAP - strip_w >= screen[0]:
            sx, vx, rx = 0.0, strip_w + BESIDE_GAP, win.x - BESIDE_GAP - strip_w
        return Layout((rx, win.y, win.w + BESIDE_GAP + strip_w, win.h), (sx + pad, pad, sx + strip_w - pad, win.h - pad),
                      (vx, 0.0, 1.0), (win.w, win.h), BANNER_Y * win.h, False)
    x = win.x + win.w + BESIDE_GAP
    if screen is not None and x + strip_w > screen[0] + screen[2] and win.x - BESIDE_GAP - strip_w >= screen[0]:
        x = win.x - BESIDE_GAP - strip_w
    pad = 8.0
    k = (strip_w - 2 * pad) / win.w
    vh = win.h * k
    return Layout((x, win.y, strip_w, win.h), (pad, pad + vh + 34.0, strip_w - pad, win.h - pad), (pad, pad, k),
                  (win.w * k, vh), pad + vh + 4.0, True)


def appkit_frame(rect: tuple[float, float, float, float], primary_h: float) -> tuple[float, float, float, float]:
    """A CG global rectangle (top-left origin of the primary screen, y down) -> an AppKit frame (bottom-left, y up)."""
    x, y, w, h = rect
    return float(x), float(primary_h) - float(y) - float(h), float(w), float(h)


# ------------------------------------------------------------------------------------------------------------------
# sources (read only)
# ------------------------------------------------------------------------------------------------------------------
def _map_readonly(name: str, size: int | None = None) -> mmap.mmap:
    """A POSIX shared-memory segment mapped read only (``FileNotFoundError`` when absent). No resource tracker: the
    segment is never unlinked by this process."""
    import _posixshmem

    fd = _posixshmem.shm_open("/" + name.lstrip("/"), os.O_RDONLY, mode=0o600)
    try:
        n = size if size is not None else os.fstat(fd).st_size
        return mmap.mmap(fd, n, prot=mmap.PROT_READ)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class InputEvent:
    """One finished command of the input ring: ``t`` on this process's ``time.monotonic`` (the dylib stamps
    ``CLOCK_UPTIME_RAW``, the same clock on macOS)."""

    seq: int
    kind: str  # move / down / up / click / drag_move / key_down / key_up / key
    x: float
    y: float
    button: int
    key: str
    t: float
    result: str


class InputTap:
    """The bot's cursor and clicks from ``/btdb_input`` (``btv.inproc`` layout), read only: new commands once the
    drain finished them (``done_seq``), each once. ``InputTap(buf=...)`` reads any buffer of the layout (tests)."""

    def __init__(self, name: str | None = None, *, buf: Any = None, offset_s: float | None = None) -> None:
        from bloonsim.btv import inproc

        self.name = name or inproc.DEFAULT_NAME
        self.buf = buf
        self._own = buf is None
        self.last: int | None = None
        self.pid: int | None = None
        self.offset_s = offset_s
        self.backlog: list[InputEvent] = []  # the newest commands before attach (cursor only)

    def _offset(self) -> float:
        if self.offset_s is None:
            from bloonsim.live.ring import uptime_to_monotonic

            self.offset_s = uptime_to_monotonic()
        return self.offset_s

    def _attach(self) -> bool:
        from bloonsim.btv import inproc

        if self.buf is not None:
            return True
        try:
            self.buf = _map_readonly(self.name, inproc.SIZE)
        except (FileNotFoundError, OSError, ValueError):
            self.buf = None
            return False
        return True

    def close(self) -> None:
        if self._own and isinstance(self.buf, mmap.mmap) and not self.buf.closed:
            self.buf.close()
        if self._own:
            self.buf = None

    def _event(self, c: Any) -> InputEvent:
        from bloonsim.btv import inproc
        from bloonsim.screen.backends import KEYCODES

        key = ""
        if c.kind in (inproc.KEY, inproc.KEY_DOWN, inproc.KEY_UP):
            key = next((k for k, v in KEYCODES.items() if v == c.keycode), "") or repr(c.chars)
        t = c.issued_wall_ns / 1e9 + self._offset() if c.issued_wall_ns else time.monotonic()
        return InputEvent(int(c.seq), inproc.KIND_NAMES.get(c.kind, str(c.kind)), float(c.x), float(c.y),
                          int(c.button), key, t, inproc.RESULT_NAMES.get(c.result, "pending" if c.result ==
                                                                          inproc.PENDING else str(c.result)))

    def poll(self, now_ns: int | None = None) -> tuple[dict[str, Any], list[InputEvent]]:
        """(status, new finished commands)."""
        from bloonsim.btv import inproc

        if not self._attach():
            return {"attached": False, "why": f"no /{self.name.lstrip('/')} (game not running with the input "
                                              f"feature)"}, []
        seg = inproc.InputSeg(self.buf)
        if not seg.ready():
            return {"attached": True, "ready": False, "why": "input segment not initialised"}, []
        h = seg.header()
        st = {"attached": True, "ready": True, "active": h.active, "dormant": h.dormant, "pid": h.pid,
              "cmd_seq": h.cmd_seq, "done_seq": h.done_seq, "heartbeat_age_s": h.age_s(now_ns),
              "last_error": inproc.RESULT_NAMES.get(h.last_error, str(h.last_error)) if h.last_err_seq else None,
              "last_err_seq": h.last_err_seq}
        if self.pid != h.pid or self.last is None or h.cmd_seq < self.last:  # a new game launch: start over
            self.pid = h.pid
            self.last = h.done_seq
            self.backlog = []
            for seq in range(max(1, h.done_seq - ATTACH_BACKLOG + 1), h.done_seq + 1):
                c = seg.command(seq)
                if c.seq == seq:
                    self.backlog.append(self._event(c))
            return st, []
        out: list[InputEvent] = []
        if h.done_seq - self.last > inproc.N_SLOTS:  # lapped: the oldest slots are rewritten
            self.last = h.done_seq - inproc.N_SLOTS
        seq = self.last + 1
        while seq <= h.done_seq:
            raw = bytes(self.buf[inproc.OFF_CMDS + ((seq - 1) % inproc.N_SLOTS) * inproc.CMD_SIZE:][:inproc.CMD_SIZE])
            c = inproc.unpack_command(raw)
            if c.seq != seq or not c.crc_ok(raw):
                break  # being rewritten: retried at the next poll
            out.append(self._event(c))
            self.last = seq
            seq += 1
        return st, out


class ScreenTap:
    """Which screen is up (``/btdb_screen``, read only; ``memscreen.memory_vote``)."""

    def __init__(self, name: str | None = None, *, reader: Any = None) -> None:
        from bloonsim.btv import memscreen

        self.name = name or memscreen.DEFAULT_NAME
        self.reader = reader

    def poll(self, now_ns: int | None = None) -> dict[str, Any]:
        from bloonsim.btv import memscreen

        if self.reader is None:
            try:
                self.reader = memscreen.ScreenReader(_map_readonly(self.name, memscreen.SIZE))
            except (FileNotFoundError, OSError, ValueError):
                return {"state": None, "why": f"no /{self.name.lstrip('/')}"}
        snap = self.reader.read()
        state, why = memscreen.memory_vote(snap, now_ns=now_ns)
        return {"state": state, "why": why, "top": snap.top_class_name if snap is not None else "",
                "age_s": snap.age_s(now_ns) if snap is not None else None}


class JsonlTail:
    """A JSON-lines file being written: the complete new lines since the last poll (a partial last line waits).
    A file that shrank or was replaced is read from its start again (``restarted`` set). ``.gz`` is tailed too: the
    decision log's writer (``declog.JsonlWriter``) sync-flushes after every decision, so the bytes on disk inflate up
    to that record; the new bytes go through one streaming inflater per gzip member (an appended log adds members)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.pos = 0
        self.buf = b""
        self.ino: int | None = None
        self.restarted = False
        self._z: Any = None  # the gzip member being inflated
        self._bad = False  # a corrupt gzip stream: nothing more until the file is replaced

    def poll(self) -> list[dict[str, Any]]:
        self.restarted = False
        try:
            st = self.path.stat()
        except OSError:
            return []
        if self.ino is not None and (st.st_ino != self.ino or st.st_size < self.pos):
            self.pos, self.buf, self.restarted, self._z, self._bad = 0, b"", True, None, False
        self.ino = st.st_ino
        if st.st_size == self.pos:
            return []
        with self.path.open("rb") as fh:
            fh.seek(self.pos)
            data = fh.read()
        self.pos += len(data)
        if self.path.suffix == ".gz":
            data = self._inflate(data)
        lines = (self.buf + data).split(b"\n")
        self.buf = lines.pop()
        return _parse_lines(lines)

    def _inflate(self, data: bytes) -> bytes:
        import zlib

        out = []
        while data and not self._bad:
            if self._z is None:
                self._z = zlib.decompressobj(16 + zlib.MAX_WBITS)
            try:
                out.append(self._z.decompress(data))
            except zlib.error:
                self._bad, self._z = True, None
                break
            if self._z.eof:  # the member ended: the rest is the next member's
                data, self._z = self._z.unused_data, None
            else:
                data = b""
        return b"".join(out)


def _parse_lines(lines: Iterable[bytes]) -> list[dict[str, Any]]:
    out = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


class SessionFiles:
    """The runner's logs: the explicit paths, else in the folder ``session`` the arena run's names
    (:data:`SESSION_NAMES`: ``lat.jsonl``, ``dec.jsonl.gz``, ``act.jsonl``, ``summary.json``, ``reading.md``), else
    the newest ``*latency*.jsonl`` / ``*decision*.jsonl`` / ``*actuation*.jsonl`` / ``*summary*.json`` (re-resolved
    on every :meth:`resolve`: files appear when the run starts)."""

    def __init__(self, session: str | Path | None = None, **paths: str | Path | None) -> None:
        self.session = Path(session) if session else None
        self.explicit = {k: Path(v) for k, v in paths.items() if v}
        self.tails: dict[str, JsonlTail] = {}
        self._reading: tuple[Path, float, dict[str, Any]] | None = None

    def path(self, kind: str) -> Path | None:
        if kind in self.explicit:
            return self.explicit[kind]
        if self.session is None or not self.session.is_dir():
            return None
        for name in SESSION_NAMES.get(kind, ()):
            if (self.session / name).is_file():
                return self.session / name
        if kind not in LOG_KINDS:
            return None
        files = [p for p in self.session.glob(LOG_KINDS[kind]) if p.is_file()]
        if kind != "summary":
            files += [p for p in self.session.glob(LOG_KINDS[kind] + ".gz") if p.is_file()]
        return max(files, key=lambda p: p.stat().st_mtime) if files else None

    def resolve(self) -> list[str]:
        """Re-resolve the log paths; returns the kinds whose file changed (their tails start over)."""
        changed = []
        for kind in ("latency", "decision", "actuation"):
            p = self.path(kind)
            cur = self.tails.get(kind)
            if p is not None and (cur is None or cur.path != p):
                self.tails[kind] = JsonlTail(p)
                changed.append(kind)
        return changed

    def poll(self) -> dict[str, list[dict[str, Any]]]:
        out = {}
        for kind, tail in self.tails.items():
            rows = tail.poll()
            if tail.restarted:
                out[kind + ":restart"] = []
            out[kind] = rows
        return out

    def summary(self) -> dict[str, Any] | None:
        p = self.path("summary")
        if p is None or not p.is_file():
            return None
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) else None

    def reading(self) -> dict[str, Any] | None:
        """``<session>/reading.md`` (written at the end of an arena session) parsed by :func:`parse_reading`, plus
        its ``path``; None until it exists. Re-read when it changes."""
        p = self.path("reading")
        if p is None:
            return None
        try:
            mt = p.stat().st_mtime
            if self._reading is not None and self._reading[:2] == (p, mt):
                return self._reading[2]
            info = {**parse_reading(p.read_text(encoding="utf-8", errors="replace")), "path": str(p)}
        except OSError:
            return None
        self._reading = (p, mt, info)
        return info


def parse_reading(text: str) -> dict[str, Any]:
    """The class and the first fix of a match reading (``tools/match_reading.markdown`` section 6: ``Class:
    **<class>**.`` and ``**First fix:** <fix>.``; ``Nothing to classify: no life lost.``), or the failure the arena
    run's header names (``live.run.write_reading``: ``> The reading failed: <error>``)."""
    import re

    out: dict[str, Any] = {"class": None, "fix": None, "error": None, "no_loss": False}
    m = re.search(r"Class: \*\*([^*]+)\*\*", text)
    if m:
        out["class"] = m.group(1).strip()
    m = re.search(r"^\*\*First fix:\*\*\s*(.*)$", text, re.M)
    if m:
        out["fix"] = m.group(1).strip().removesuffix(".")
    m = re.search(r"^> The reading failed: (.*)$", text, re.M)
    if m:
        out["error"] = m.group(1).strip()
    out["no_loss"] = "Nothing to classify: no life lost" in text
    return out


def compact_verdict(answer: str) -> tuple[str, str]:
    """A threat / event think's outcome (``player._threat_think``: ``armed <key>; break:<plan>:<verdict> (<n>
    failing) -> <fix> [tags]``) with the actionable part first: ``<fix> [tags] | break:<plan>... [classes ...]``
    (``; armed <key>`` when one is armed), and its level (alert: no held fix or an empty-board buy)."""
    import re

    s = str(answer or "").strip()
    armed = ""
    if s.startswith("armed ") and "; " in s:
        armed, s = s[len("armed "):].split("; ", 1)
    classes = ""
    m = re.search(r" \[classes [^\]]*\]", s)
    if m:
        classes, s = m.group(0), s[:m.start()] + s[m.end():]
    empty = None
    i = s.find(" [empty-board: ")
    if i >= 0:  # the tag's own text may hold brackets: up to its matching one
        depth, j = 0, i + 1
        for j in range(i + 1, len(s)):
            depth += {"[": 1, "]": -1}.get(s[j], 0)
            if depth == 0:
                break
        empty, s = s[i + len(" [empty-board: "):j], s[:i] + s[j + 1:]
    if " -> " in s:
        brk, fix = s.split(" -> ", 1)
        if empty is not None:  # the buy first: "EMPTY-BOARD BUY new:<tower> $<cost> (<why>)"
            fix = re.sub(r"^fix (.*?)(?: held=\w+)?(?= \[|$)", lambda g: f"EMPTY-BOARD BUY {g.group(1)} ({empty})",
                         fix, count=1)
        s = f"{fix} | {brk}"
    elif empty is not None:
        s = f"EMPTY-BOARD BUY ({empty}) {s}"
    s += classes + (f"; armed {armed}" if armed and armed != "none" else "")
    if empty is not None or "held=False" in s or s.startswith("no fix"):
        lvl = "alert"
    elif s.startswith("safe"):
        lvl = "ok"
    else:
        lvl = "warn"
    return s, lvl


def obs_state(st: Any, *, channel: str = "ring") -> dict[str, Any]:
    """The state panel's values of one stamped Observation of the feed (memory: the truth): ours, the opponent's as
    last network-synced with the age of that net tick, the waves on our track and the opponent's queue against us."""
    o = st.observation
    est = getattr(st, "estimate", None)
    a = getattr(est, "ages", None)
    me, opp = o.me, o.opponent
    q = getattr(o.my_board, "incoming_sends", None)
    return {"source": "memory", "channel": channel, "tick": int(o.tick), "round": int(o.round),
            "phase": str(o.round_phase), "next_round_in": o.next_round_in,
            "me": {"cash": me.cash, "income": me.income, "lives": me.lives},
            "them": {"cash": opp.cash, "income": opp.income, "lives": opp.lives},
            "net_age_ticks": getattr(a, "opponent_cash_age_ticks", None),
            "net_exact": bool(getattr(a, "opponent_cash_exact", False)),
            "frame_age_ticks": getattr(est, "age_ticks", None),
            "waves": [list(e[:5]) for e in (o.own_field_sends or ())],
            "queue": None if q is None else [s.bloonset + ("c" if s.camo else "") + ("r" if s.regrow else "") for s in q],
            "t": time.monotonic()}


class StateTap:
    """The live game state from the recorder's ring, on a thread (``feed.open_live(channel="ring")`` +
    ``MemoryFeed``, both read only: the segment is mapped ``PROT_READ``, the trace file only read). The thread
    imports every frame and builds an Observation at ``hz``; :meth:`latest` is the newest :func:`obs_state`."""

    def __init__(self, *, ring_name: str = "btdb_live", trace_dir: str | Path = DEFAULT_TRACE_DIR,
                 trace: str | None = None, hz: float = 4.0) -> None:
        self.ring_name = ring_name
        self.trace_dir = str(trace_dir)
        self.trace = trace
        self.period = 1.0 / max(0.5, float(hz))
        self.status = "starting"
        self._latest: dict[str, Any] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="overlay-state", daemon=True)

    def start(self) -> "StateTap":
        self._t.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def latest(self) -> dict[str, Any] | None:
        with self._lock:
            return self._latest

    def _run(self) -> None:
        from bloonsim.live.feed import MemoryFeed, open_live
        from bloonsim.live.ring import RingError, RingGap
        from bloonsim.screen.live import FreshnessLog

        while not self._stop.is_set():
            try:
                reader, imp, slot = open_live(self.trace, channel="ring", ring_name=self.ring_name, wait_s=2.0,
                                              trace_dir=self.trace_dir)
            except (FileNotFoundError, TimeoutError, ValueError, OSError, RingError) as e:
                self.status = f"no ring match ({type(e).__name__}: {_cut(str(e), 80)})"
                self._stop.wait(3.0)
                continue
            feed = MemoryFeed(reader, imp, slot, freshness=FreshnessLog(every=0))
            self.status = f"ring ({feed.channel})"
            try:
                while not self._stop.is_set():
                    try:
                        st = feed.step(timeout=2.0)
                    except TimeoutError:
                        if getattr(reader, "ended", False):
                            self.status = "match ended (ring flag)"
                            break
                        continue
                    with self._lock:
                        self._latest = obs_state(st, channel=str(feed.channel))
                    self._stop.wait(self.period)
            except RingGap as g:
                self.status = f"new match on the ring ({g.kind})"
            except Exception as e:  # noqa: BLE001 - shown, retried
                self.status = f"state error {type(e).__name__}: {_cut(str(e), 80)}"
            finally:
                close = getattr(reader, "close", None)
                if close is not None:
                    close()
            self._stop.wait(1.0)


# ------------------------------------------------------------------------------------------------------------------
# the model
# ------------------------------------------------------------------------------------------------------------------
@dataclass
class Click:
    t: float
    x: float
    y: float
    kind: str  # click / key / down / up
    seq: int = 0
    label: str = ""  # the action it belongs to, once its actuation row arrived
    ok: bool | None = None
    result: str = "ok"  # the drain's result
    key: str = ""


@dataclass
class TimelineEntry:
    t: float  # arrival, monotonic
    text: str
    level: str = "info"
    tick: int | None = None


@dataclass
class Panel:
    title: str
    lines: list[tuple[str, str]] = field(default_factory=list)  # (text, level)


@dataclass
class Frame:
    """One frame to draw (overlay points; see :class:`Layout`)."""

    layout: Layout
    cursor: tuple[float, float] | None = None
    trail: list[tuple[float, float, float]] = field(default_factory=list)  # x, y, alpha 0..1
    rings: list[tuple[float, float, float, str, tuple[int, int, int]]] = field(default_factory=list)
    banners: list[tuple[str, str]] = field(default_factory=list)
    badge: tuple[str, str] | None = None
    panels: list[Panel] = field(default_factory=list)
    timeline: list[tuple[str, str]] = field(default_factory=list)
    window_lost: bool = False


class OverlayModel:
    """Folds everything read into what is drawn. Every ``on_*`` takes what one source delivered; :meth:`frame` builds
    the :class:`Frame` for a layout at ``now`` (monotonic s)."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, stop_file: str | Path | None = None,
                 budgets: Any = None) -> None:
        from bloonsim.ui.table import TableModel

        self.clock = clock
        self.stop_file = Path(stop_file) if stop_file else None
        self.cursor: tuple[float, float] | None = None
        self.cursor_t: float | None = None
        self.trail: deque[tuple[float, float, float]] = deque(maxlen=64)
        self.clicks: deque[Click] = deque(maxlen=64)
        self.timeline: deque[TimelineEntry] = deque(maxlen=200)
        self.table = TableModel()
        self.input_status: dict[str, Any] = {}
        self.screen: dict[str, Any] = {}
        self.ring_state: dict[str, Any] | None = None
        self.state_status = ""
        self.decision: dict[str, Any] | None = None  # the newest decision record
        self.decision_t: float | None = None
        self.latency: dict[str, Any] | None = None  # the newest latency row
        self.latency_t: float | None = None
        self.latency_n = 0
        self.think_ms: deque[float] = deque(maxlen=200)
        self.rush: dict[str, Any] | None = None  # the newest rush event record
        self.vuln: dict[int, list[dict[str, Any]]] = {}  # think tick -> its vuln fork records
        self.vuln_tick: int | None = None
        self.fix_outcomes: dict[str, str] = {}  # fix label -> how the option ended
        self.actions: deque[dict[str, Any]] = deque(maxlen=50)
        self.counts = {"rows": 0, "ok": 0, "failed": 0}
        self.dry_run: bool | None = None
        self.disarmed: str | None = None
        self.summary: dict[str, Any] | None = None
        self.line_pick: dict[str, Any] | None = None  # the decision log's {"type": "line"} record
        self.verdict: dict[str, Any] | None = None  # the newest threat / event think: query_id, tick, answer
        self.reading: dict[str, Any] | None = None  # <session>/reading.md (parse_reading)
        self.window: WindowGeom | None = None
        self.window_problem: str | None = None
        self.max_tick: int | None = None
        self.max_tick_t: float | None = None
        self.budgets = budgets if budgets is not None else _budgets()

    # ---- the clock of the game ----
    def _see_tick(self, tick: Any, t: float) -> None:
        if tick is None:
            return
        tick = int(tick)
        if self.max_tick is None or tick >= self.max_tick:
            self.max_tick, self.max_tick_t = tick, t

    def now_tick(self, now: float | None = None) -> int | None:
        """The game's tick now: the newest tick read (the ring's frame, a log row) plus the time since, at 60/s."""
        now = self.clock() if now is None else now
        rs = self.ring_state
        if rs is not None and rs.get("tick") is not None:
            return int(rs["tick"] + max(0.0, now - float(rs.get("t", now))) * TICKS_PER_S)
        if self.max_tick is None or self.max_tick_t is None:
            return None
        return int(self.max_tick + max(0.0, min(5.0, now - self.max_tick_t)) * TICKS_PER_S)

    def _tl(self, text: str, level: str = "info", tick: int | None = None, t: float | None = None) -> None:
        self.timeline.append(TimelineEntry(self.clock() if t is None else t, text, level, tick))

    # ---- sources ----
    def on_input(self, status: dict[str, Any], events: Sequence[InputEvent], backlog: Sequence[InputEvent] = ()) \
            -> None:
        self.input_status = dict(status)
        for e in backlog:
            if e.kind not in ("key", "key_down", "key_up"):
                self.cursor, self.cursor_t = (e.x, e.y), e.t
        for e in events:
            if e.kind in ("key", "key_down"):
                c = Click(e.t, *(self.cursor or (0.0, 0.0)), kind="key", seq=e.seq, result=e.result, key=e.key)
                self.clicks.append(c)
                continue
            if e.kind == "key_up":
                continue
            self.cursor, self.cursor_t = (e.x, e.y), e.t
            self.trail.append((e.t, e.x, e.y))
            if e.kind in ("click", "down"):
                self.clicks.append(Click(e.t, e.x, e.y, kind=e.kind, seq=e.seq, result=e.result))
            if e.result not in ("ok", "pending"):
                self._tl(f"input {e.kind} refused: {e.result}", "alert", t=e.t)

    def on_screen(self, snap: dict[str, Any]) -> None:
        old = self.screen.get("state")
        self.screen = dict(snap)
        if snap.get("state") and snap.get("state") != old and old is not None:
            self._tl(f"screen {snap.get('state')} ({snap.get('top') or '?'})", "idle")

    def on_state(self, state: dict[str, Any] | None, status: str = "") -> None:
        self.state_status = status
        if state is not None:
            self.ring_state = state
            self._see_tick(state.get("tick"), float(state.get("t", self.clock())))

    def on_window(self, win: WindowGeom | None, problem: str | None = None) -> None:
        if win is None and self.window is not None:
            self._tl(f"game window lost{': ' + problem if problem else ''}", "alert")
        self.window, self.window_problem = win, problem

    def on_latency(self, row: dict[str, Any]) -> None:
        now = self.clock()
        self.latency, self.latency_t = row, now
        self.latency_n += 1
        self._see_tick(row.get("tick"), now)
        if row.get("think_ms") is not None:
            self.think_ms.append(float(row["think_ms"]))
        if row.get("send_waves"):
            waves = [str(w[1]) if isinstance(w, (list, tuple)) and len(w) > 1 else str(w) for w in row["send_waves"]]
            self._tl(f"opponent send on our track: {', '.join(waves[:4])}" + (" ..." if len(waves) > 4 else ""),
                     "warn", row.get("send_tick"))
        if row.get("error"):
            self._tl(f"decision error: {_cut(str(row['error']), 80)}", "alert", row.get("tick"))

    def on_decision_record(self, rec: dict[str, Any]) -> None:
        kind = rec.get("type")
        if kind == "header":
            self.table.reset()
            self.table.feed(rec)
            self.vuln.clear()
            self.line_pick = self.verdict = None
            return
        if kind == "line":
            self.line_pick = dict(rec)
            self._tl(f"line: {rec.get('line')} ({rec.get('source')})", "info")
            return
        if kind == "fork":
            self._on_fork(rec)
            return
        if kind == "summary":
            return
        if kind != "decision":
            return
        now = self.clock()
        self.table.feed(rec)
        self.decision, self.decision_t = rec, now
        tick = int((rec.get("ids") or {}).get("tick") or (rec.get("state") or {}).get("tick") or 0)
        self._see_tick(tick, now)
        for t in rec.get("thinks") or []:
            role = t.get("role") or t.get("kind")
            if t.get("kind") != "threat" and role not in ("threat", "event") or t.get("answer") is None:
                continue
            ttick = int(t.get("tick") or tick)
            if self.verdict is None or ttick >= int(self.verdict["tick"]):
                self.verdict = {"tick": ttick, "role": role, "query_id": t.get("query_id") or f"{role}@{ttick}",
                                "answer": str(t.get("answer"))}
                if "[empty-board" in self.verdict["answer"]:
                    self._tl(f"empty-board buy ({self.verdict['query_id']})", "alert", ttick)
        for ev in rec.get("events") or []:
            self.rush = dict(ev)
            waves = list(ev.get("waves") or [])
            self._tl(f"RUSH {len(waves)} waves {'+'.join(waves[-3:])} {_money(ev.get('cost'))} "
                     f"({ev.get('reason')})", "alert", ev.get("tick"))
        for o in rec.get("options") or []:
            key = str(o.get("key") or "")
            if o.get("event") == "end" and key.startswith("fix:"):
                self.fix_outcomes[key[4:]] = str(o.get("outcome") or "ended")
            if o.get("event") == "start" and key.startswith("fix:"):
                self.fix_outcomes.pop(key[4:], None)
            if o.get("event") in ("start", "end") and o.get("kind") in ("send", "fix", "hold"):
                self._tl(f"{o.get('event')} {key}" + (f": {_cut(str(o.get('outcome')), 50)}" if o.get("outcome")
                                                      else ""), "go" if key.startswith("send:") else "info",
                         o.get("tick"))
        for h in (rec.get("choices") or {}).get("holds") or []:
            self._tl(f"hold {h.get('reason')} {h.get('key') or ''} "
                     + (_money(h.get("amount")) if h.get("amount") is not None else ""), "warn", tick)

    def _on_fork(self, rec: dict[str, Any]) -> None:
        if rec.get("kind") != "vuln":
            return
        ctx = rec.get("context") or {}
        tick = ctx.get("tick")
        if tick is None:
            return
        tick = int(tick)
        self.vuln.setdefault(tick, []).append(rec)
        if self.vuln_tick is None or tick >= self.vuln_tick:
            self.vuln_tick = tick
        for k in sorted(self.vuln)[:-4]:  # the newest four thinks are enough
            del self.vuln[k]

    def on_actuation(self, row: dict[str, Any]) -> None:
        self.actions.append(row)
        self.counts["rows"] += 1
        self.counts["ok" if row.get("ok") else "failed"] += 1
        if row.get("dry_run") is not None:
            self.dry_run = bool(row["dry_run"])
        reason = str(row.get("reason") or "")
        if reason.startswith("disarmed:") and self.disarmed is None:
            self.disarmed = reason[len("disarmed:"):].strip()
        lab = label_of_kind(row.get("kind"))
        t0, t1 = row.get("t_first_input"), row.get("t_last_input")
        if t0 is not None and t1 is not None:  # the loop clock is time.monotonic live: the input ring's clock
            for c in self.clicks:  # the commands were stamped between the row's first and last input
                if c.kind != "key" and not c.label and float(t0) - JOIN_SLACK_S <= c.t <= float(t1) + JOIN_SLACK_S:
                    c.label, c.ok = lab, bool(row.get("ok"))
        status = "ok" if row.get("ok") else ("refused" if reason.startswith("disarmed") else
                                               "plan error" if row.get("plan_error") else
                                               f"rejected {row.get('rejected')}" if row.get("rejected") else
                                               "FAILED")
        ms = row.get("frame_to_verified_ms") or row.get("frame_to_input_ms")
        self._tl(f"{lab} {_short_action(row.get('action'))}: {status}"
                 + (f" ({_cut(reason, 40)})" if reason and not row.get("ok") else "")
                 + (f" {float(ms):.0f} ms" if ms is not None else ""),
                 "go" if row.get("ok") else "alert", row.get("tick"))

    def on_summary(self, summ: dict[str, Any] | None) -> None:
        if summ is None or self.summary is not None:
            return
        self.summary = summ
        ended = summ.get("ended") or (summ.get("session") or {}).get("stop")
        self._tl(f"run over: {ended or 'summary written'}", "alert")

    def on_reading(self, info: dict[str, Any] | None) -> None:
        if info is None or info == self.reading:
            return
        self.reading = dict(info)
        self._tl(f"reading.md written: {self.reading_lines()[0][0].removeprefix('reading: ')}", "warn")

    def reading_lines(self) -> list[tuple[str, str]]:
        """The status panel's lines of ``reading.md``: the class, then the first fix."""
        r = self.reading
        if r is None:
            return []
        if r.get("error"):
            return [(f"reading FAILED: {r['error']}", "alert")]
        if r.get("class") is None:
            return [("reading: no life lost (nothing to classify)" if r.get("no_loss") else
                     "reading: no class found in reading.md", "ok" if r.get("no_loss") else "warn")]
        out = [(f"reading: class {r['class']}", "alert")]
        if r.get("fix"):
            out.append((f"first fix: {r['fix']}", "warn"))
        return out

    # ---- the frame ----
    def frame(self, lay: Layout, now: float | None = None, *, live: bool = True) -> Frame:
        now = self.clock() if now is None else now
        fr = Frame(lay, window_lost=live and self.window is None)
        hb = self.input_status.get("heartbeat_age_s")
        stale = hb is not None and not hb < INPUT_STALE_S  # the drain stopped: the game is not running
        if not fr.window_lost and not stale:
            if self.cursor is not None:
                fr.cursor = lay.to_overlay(*self.cursor)
            for t, x, y in self.trail:
                a = 1.0 - (now - t) / TRAIL_S
                if 0.0 < a <= 1.0:
                    fr.trail.append((*lay.to_overlay(x, y), a))
            for c in self.clicks:
                age = now - c.t
                if 0.0 <= age <= RING_S or (not live and age < 0):
                    lab = c.label or ("key " + c.key if c.kind == "key" else "click")
                    if c.result not in ("ok", "pending"):
                        lab += f" REFUSED {c.result}"
                    elif c.ok is False:
                        lab += " FAILED"
                    col = (255, 85, 75) if (c.ok is False or c.result not in ("ok", "pending")) else \
                        label_colour(c.label) if c.label else (230, 230, 230)
                    fr.rings.append((*lay.to_overlay(c.x, c.y), max(0.0, age) / RING_S, lab, col))
        fr.banners = self.banners(now, live=live)
        fr.badge = self.badge()
        fr.panels = [self.state_panel(now), self.decision_panel(now, width_chars=panel_chars(lay)),
                     self.rush_panel(now)]
        fr.timeline = self.timeline_lines(now)
        return fr

    def badge(self) -> tuple[str, str] | None:
        if self.dry_run is None:
            return None
        return ("DRY RUN: no input reaches the game", "warn") if self.dry_run else ("ARMED: real input", "go")

    def banners(self, now: float, *, live: bool = True) -> list[tuple[str, str]]:
        out = []
        if self.disarmed:
            out.append((f"ACTUATOR DISARMED: {self.disarmed}", "alert"))
        if self.stop_file is not None and self.stop_file.exists():
            out.append((f"STOP FILE {self.stop_file.name} present: the bot will not act", "alert"))
        if live and self.window is None:
            out.append((f"GAME WINDOW LOST{': ' + self.window_problem if self.window_problem else ''}", "alert"))
        ist = self.input_status
        if ist.get("dormant"):
            out.append(("INPUT DORMANT: every command is refused (live online match detected)", "alert"))
        elif ist.get("last_error") and ist.get("last_err_seq") and ist.get("last_err_seq", 0) > ist.get(
                "done_seq", 0) - 5:
            out.append((f"input refused: {ist['last_error']} (command {ist['last_err_seq']})", "alert"))
        if self.screen.get("state") == "DISCONNECT":
            out.append(("DISCONNECTED", "alert"))
        if self.summary is not None:
            ended = self.summary.get("ended") or (self.summary.get("session") or {}).get("stop")
            out.append((f"RUN OVER: {ended or 'summary written'}", "warn"))
        elif live and self.latency_t is not None and now - self.latency_t > 10.0:
            out.append((f"bot idle: no decision for {now - self.latency_t:.0f} s", "warn"))
        return out

    def state_panel(self, now: float) -> Panel:
        p = Panel("state")
        p.lines.extend(self.reading_lines())  # the session is over: its reading first
        scr = self.screen
        if scr.get("state") is not None:
            p.lines.append((f"screen {scr['state']} ({scr.get('top') or '-'})"
                            + (f"  {scr['why']}" if scr.get("why") else ""),
                            "idle" if scr.get("why") else "info"))
        rs = self.ring_state
        rec = self.decision
        st = (rec or {}).get("state") or {}
        if rs is not None:
            src_age = now - float(rs.get("t", now))
            p.lines.append((f"round {rs['round']} {rs['phase']}  tick {rs['tick']}"
                            + (f"  next round {float(rs['next_round_in']):.0f}s" if rs.get("next_round_in") else ""),
                            "info"))
            me, them = rs["me"], rs["them"]
            p.lines.append((f"us   {_money(me['cash'])}  +{_money(me['income'])}  lives {me['lives']}", "info"))
            age = rs.get("net_age_ticks")
            age_txt = "no net tick yet" if age is None else (
                f"net tick {age / TICKS_PER_S:.1f}s ago{'' if rs.get('net_exact') else ' (upper bound)'}")
            p.lines.append((f"them {_money(them['cash'])}  +{_money(them['income'])}  lives {them['lives']}  "
                            f"({age_txt})", "info"))
            p.lines.append((f"memory {rs.get('channel')}, read {src_age:.1f}s ago"
                            + (f", frame {rs['frame_age_ticks']} t old" if rs.get("frame_age_ticks") is not None
                               else ""), "dim" if src_age < 2 else "warn"))
        elif st:
            me, them = st.get("me") or {}, st.get("them") or {}
            age = (now - self.decision_t) if self.decision_t is not None else 0.0
            p.lines.append((f"round {st.get('round')} {st.get('phase')}  tick {st.get('tick')}", "info"))
            p.lines.append((f"us   {_money(me.get('cash'))}  +{_money(me.get('income'))}  lives {me.get('lives')}",
                            "info"))
            p.lines.append((f"them {_money(them.get('cash'))}  +{_money(them.get('income'))}  lives "
                            f"{them.get('lives')}  (last net-synced, net tick age not logged)", "info"))
            p.lines.append((f"memory as read by the bot at t{st.get('tick')} (decision log, {age:.1f}s ago)"
                            + (f"; {self.state_status}" if self.state_status else ""), "dim"))
        else:
            p.lines.append(("no game state yet" + (f" ({self.state_status})" if self.state_status else ""), "idle"))
        est = ((st.get("them") or {}).get("cash_est")) if st else None
        if est and est.get("cash") is not None:
            p.lines.append((f"  bot projection at t{st.get('tick')}: {_money(est.get('cash'))} "
                            f"[{_money(est.get('lo'))}-{_money(est.get('hi'))}] +{_money(est.get('income'))}",
                            "dim"))
        ist = self.input_status
        if ist.get("ready"):
            hb = ist.get("heartbeat_age_s")
            hb = math.inf if hb is None else float(hb)
            if hb < INPUT_STALE_S:
                p.lines.append((f"input ring {'active' if ist.get('active') else 'INACTIVE'}, pid {ist.get('pid')}, "
                                f"{ist.get('cmd_seq')} commands, drain {hb:.2f}s ago", "dim"))
            else:
                p.lines.append((f"input ring of pid {ist.get('pid')}: drain "
                                + ("never ran" if not math.isfinite(hb) else f"stopped {hb:.0f}s ago")
                                + " (game not running): no cursor", "idle"))
        elif ist:
            p.lines.append((f"input: {ist.get('why')}", "idle"))
        c = self.counts
        if c["rows"]:
            p.lines.append((f"actions {c['rows']} (ok {c['ok']}, failed {c['failed']})", "dim"))
        return p

    def decision_panel(self, now: float, *, width_chars: int = 66) -> Panel:
        """The latency row, the line pick (``line: <name> (<source>)``, the decision log's line record; no line
        without one), the newest threat / event verdict (:func:`compact_verdict`, cut to two strip lines of
        ``width_chars``), then the
        analysis-table rows (the table's ``line`` row, this decision's purchases, is labelled ``bought``)."""
        p = Panel("decision")
        row = self.latency
        if row is not None:
            b = self.budgets
            act_b = b.get("root_wall") or b.get("loop_act")
            p95 = _q(list(self.think_ms), 0.95)
            parts = [f"d{row.get('seq')} {row.get('kind')} t{row.get('tick')}: act {float(row.get('think_ms') or 0):.0f}"
                     f" ms (p95 {p95:.0f}" + (f" / {act_b:.0f} budget)" if act_b else ")") if p95 is not None else
                     f"d{row.get('seq')} {row.get('kind')} t{row.get('tick')}"]
            fa = row.get("frame_age_ms")
            if fa is not None:
                parts.append(f"frame age {float(fa):.0f} ms")
            late = [x for x in row.get("thinks_finished") or [] if isinstance(x, list) and len(x) > 6]
            if late:
                worst = max(late, key=lambda x: (x[5] or 0))
                lb = b.get("event_think_late" if worst[1] in ("event", "survive", "counter") else "think_late")
                parts.append(f"think {worst[1]} {float(worst[6] or 0):.0f} ms late {worst[5]} t"
                             + (f" (budget {lb:g})" if lb is not None else ""))
            over = (p95 is not None and act_b is not None and p95 > act_b) or any(
                (x[5] or 0) > (b.get("think_late") or 0) for x in late)
            p.lines.append(("; ".join(parts), "warn" if over else "info"))
        lp = self.line_pick
        if lp is not None:
            p.lines.append((_cut(f"line: {lp.get('line') or '-'} ({lp.get('source') or '?'})", width_chars), "info"))
        v = self.verdict
        if v is not None:
            text, lvl = compact_verdict(v["answer"])
            p.lines.append((_cut(f"verdict {v['query_id']}: {text}", 2 * width_chars), lvl))  # two strip lines
        rows = {r.key: r for r in self.table.rows}
        dtick = self.table.decision_tick
        nt = self.now_tick(now)
        for key in ("decision", "kill", "threat", "line", "fix", "powers"):
            r = rows.get(key)
            if r is None:
                continue
            age = r.age_s(nt) if nt is not None else 0.0
            lvl = "dim" if age > STALE_S else r.level
            eta = r.eta(nt) if nt is not None else ""
            label = "bought" if key == "line" else r.label
            p.lines.append((f"{label}: {r.text}" + (f" [{eta}]" if eta else ""), lvl))
        if not self.table.rows:
            p.lines.append(("no decision record yet" if dtick is None else "-", "idle"))
        return p

    def rush_panel(self, now: float) -> Panel:
        p = Panel("rush")
        nt = self.now_tick(now)

        def eta(tick: Any) -> str:
            if tick is None or nt is None:
                return ""
            s = (int(tick) - nt) / TICKS_PER_S
            return f" (in {s:.0f}s)" if s >= 0 else f" ({-s:.0f}s ago)"

        rs = self.ring_state
        st = ((self.decision or {}).get("state") or {})
        if rs is not None:
            waves = rs.get("waves") or []
            q = rs.get("queue")
            p.lines.append((f"on our track: {', '.join(str(w[1]) for w in waves[-4:]) or 'none'}"
                            + (f"; queued vs us: {len(q)}" + (f" ({', '.join(q[:4])})" if q else "")
                               if q is not None else ""), "warn" if waves else "idle"))
        elif st.get("own_field_sends") is not None:
            ws = st.get("own_field_sends") or []
            p.lines.append((f"recent waves on our track (t{st.get('tick')}): "
                            f"{', '.join(str(w[1]) for w in ws[-4:]) or 'none'}", "warn" if ws else "idle"))
        ev = self.rush
        if ev:
            waves = list(ev.get("waves") or [])
            p.lines.append((f"RUSH t{ev.get('tick')}{eta(ev.get('tick'))} r{ev.get('round')}: {_money(ev.get('cost'))} "
                            f"rbe {ev.get('rbe')} ({ev.get('reason')}, threshold {_money(ev.get('threshold'))}), "
                            f"{len(waves)} waves {'+'.join(waves[-3:])}", "alert"))
            react = ev.get("reaction")
            p.lines.append(((f"  reaction {react} at t{ev.get('reaction_tick')}" if react else "  no reaction issued")
                            + f"; armed {ev.get('armed')}", "go" if react else "warn"))
        # the newest vulnerability think: failing plans, their break ticks, the threat classes
        rows = self.vuln.get(self.vuln_tick) if self.vuln_tick is not None else None
        if rows:
            classes = [r for r in rows if (r.get("context") or {}).get("mode") == "class"]
            failing = [r for r in rows if (r.get("answer") or {}).get("verdict") in ("broken", "dead")
                       and (r.get("context") or {}).get("mode") != "class"]
            failing.sort(key=lambda r: (r.get("answer") or {}).get("leak_tick") or 1 << 30)
            for r in failing[:2]:
                a, q = r.get("answer") or {}, r.get("question") or {}
                plan = (q.get("plan") or {}).get("key")
                p.lines.append((f"breaks us: {_cut(str(plan), 34)} {a.get('verdict')} -{a.get('lives_lost')} lives, "
                                f"leak t{a.get('leak_tick')}{eta(a.get('leak_tick'))}"
                                + (f", dead t{a.get('death_tick')}" if a.get("death_tick") is not None else ""),
                                "alert"))
            if not failing:
                p.lines.append((f"think t{self.vuln_tick}: no affordable rush breaks us", "ok"))
            for r in classes[:3]:
                x = r.get("extra") or {}
                plan = ((r.get("question") or {}).get("plan") or {}).get("key")
                p.lines.append((f"  class {x.get('class')}/{x.get('action')} {_cut(str(plan), 30)}"
                                + (f" window {x.get('window')} t" if x.get("window") is not None else "")
                                + (f" affordable t{x.get('affordable_at')}" if x.get("affordable_at") else ""),
                                "warn" if x.get("class") == "must" else "info"))
        stt = ((self.decision or {}).get("status") or {})
        need = stt.get("need")
        if need:
            cash = ((rs or {}).get("me") or {}).get("cash") if rs else (st.get("me") or {}).get("cash")
            left = float(need.get("cost") or 0) - float(need.get("spent") or 0)
            aff = "?" if cash is None else ("yes" if float(cash) >= left else f"no, short {_money(left - float(cash))}")
            p.lines.append((f"fix {need.get('label')} {_money(need.get('cost'))} by t{need.get('needed_by')}"
                            f"{eta(need.get('needed_by'))} [{need.get('state')}]; affordable: {aff}", "alert"
                            if need.get("state") != "react" else "warn"))
        for lab, out in list(self.fix_outcomes.items())[-2:]:
            p.lines.append((f"fix {lab}: {_cut(out, 60)}", "ok"))
        du = stt.get("danger_until")
        if du is not None and nt is not None and int(du) > nt:
            p.lines.append((f"danger until t{du}{eta(du)}", "alert"))
        k = stt.get("kill_order")
        if k:
            p.lines.append((f"OUR SEND {k.get('label')} {_money(k.get('cost'))}: {k.get('issued')} sent, "
                            f"{k.get('remaining')} left" + (" +boost" if k.get("boosted") else "")
                            + f", until t{k.get('expires')}", "go"))
        kp = stt.get("kill_pending")
        if kp:
            p.lines.append((f"our send pending {kp.get('key')} {_money(kp.get('cost'))} at payout "
                            f"t{kp.get('payout_tick')}{eta(kp.get('payout_tick'))}", "go"))
        kh = stt.get("kill_hold")
        if kh:
            p.lines.append((f"saving for {kh.get('key')} {_money(kh.get('cost'))}, ready t{kh.get('ready')}"
                            f"{eta(kh.get('ready'))}", "go"))
        c = stt.get("counter")
        if c:
            p.lines.append((f"counter-rush {c.get('key')} {c.get('mode')}"
                            + (" verified" if c.get("verified") else " waiting for a held verdict"), "go"))
        if len(p.lines) == 0:
            p.lines.append(("nothing seen yet", "idle"))
        return p

    def timeline_lines(self, now: float) -> list[tuple[str, str]]:
        """The last :data:`TIMELINE_S` seconds of events, newest first. An entry's age is game time when it names a
        tick (the logs' rows), else the time since it was read."""
        nt = self.now_tick(now)
        aged = []
        for i, e in enumerate(self.timeline):
            age = now - e.t
            if e.tick is not None and nt is not None and nt >= int(e.tick):  # (a later tick: another match)
                age = (nt - int(e.tick)) / TICKS_PER_S
            if age <= TIMELINE_S:
                aged.append((max(0.0, age), -i, e))
        aged.sort(key=lambda x: (x[0], x[1]))
        return [(f"{age:4.1f}s ago  {e.text}", e.level if age < TIMELINE_S * 0.6 else "dim") for age, _i, e in aged]


def _short_action(rep: Any) -> str:
    """``PlaceTower(tower='DartMonkey', x=120.0, y=88.5)`` -> ``DartMonkey 120,88``."""
    s = str(rep or "")
    if "(" not in s:
        return _cut(s, 40)
    body = s[s.index("(") + 1:].rstrip(")")
    vals = []
    for part in body.split(","):
        k, _eq, v = part.partition("=")
        if not _eq:
            k, v = "", k
        k, v = k.strip(), v.strip().strip("'\"")
        if v in ("False", "None", ""):
            continue
        if v == "True":
            vals.append(k)
            continue
        try:
            v = f"{float(v):.0f}"
        except ValueError:
            pass
        vals.append(v)
    return _cut(" ".join(vals), 40)


def panel_chars(lay: Layout) -> int:
    """The characters of panel text one strip line holds (:func:`render`'s 8 pt padding, :data:`CHAR_PT`)."""
    return max(20, int((lay.strip[2] - lay.strip[0] - 16.0) / CHAR_PT))


def _q(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def _budgets() -> dict[str, float]:
    """``live/budgets.json``'s budgets by window id (the ones the panel compares against)."""
    try:
        from bloonsim.live.budgets import BUDGETS_PATH

        d = json.loads(Path(BUDGETS_PATH).read_text(encoding="utf-8"))
        return {w["id"]: float(w["max"]) for w in d.get("windows", []) if isinstance(w.get("max"), (int, float))}
    except (OSError, ValueError, KeyError, ImportError):
        return {}


# ------------------------------------------------------------------------------------------------------------------
# rendering (PIL, RGBA)
# ------------------------------------------------------------------------------------------------------------------
_FONT_PATHS = ("/System/Library/Fonts/SFNSMono.ttf", "/System/Library/Fonts/Menlo.ttc",
               "/System/Library/Fonts/Monaco.ttf")
_FONTS: dict[int, Any] = {}


def font(px: int) -> Any:
    from PIL import ImageFont

    f = _FONTS.get(px)
    if f is None:
        for p in _FONT_PATHS:
            try:
                f = ImageFont.truetype(p, px)
                break
            except OSError:
                continue
        if f is None:
            f = ImageFont.load_default(px)
        _FONTS[px] = f
    return f


def wrap(text: str, width_px: float, fnt: Any, max_lines: int = 2) -> list[str]:
    """``text`` in lines no wider than ``width_px`` (words, then hard cuts), at most ``max_lines`` (``~`` marks a
    cut)."""
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = w if not cur else cur + " " + w
        if fnt.getlength(cand) <= width_px:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        cur = w
        while fnt.getlength(cur) > width_px and len(cur) > 1:
            n = max(1, int(len(cur) * width_px / max(1.0, fnt.getlength(cur))))
            lines.append(cur[:n])
            cur = cur[n:]
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "~" if lines[-1] else "~"
    return lines or [""]


def render(fr: Frame, *, scale: float = 2.0, text_pt: float = 10.5, background: Any = None) -> Any:
    """The frame as an RGBA image of the overlay's size x ``scale`` (transparent where nothing is drawn).
    ``background``: an image drawn first (a screenshot of the game: ``--render --background``)."""
    from PIL import Image, ImageDraw

    lay = fr.layout
    W, H = int(round(lay.size[0] * scale)), int(round(lay.size[1] * scale))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0)) if background is not None else None
    if background is not None:
        bg = background.convert("RGBA")
        if lay.beside:
            vx, vy, _k = lay.view
            bw, bh = int(lay.view_size[0] * scale), int(lay.view_size[1] * scale)
            img.paste(bg.resize((bw, bh)), (int(vx * scale), int(vy * scale)))
        else:
            img.paste(bg.resize((W, H)), (0, 0))
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    s = float(scale)
    fpx = int(round(text_pt * s))
    fn, fb, fs = font(fpx), font(int(round((text_pt + 1.5) * s))), font(int(round((text_pt - 1.0) * s)))
    lh = fpx * 1.22
    if lay.beside:  # the mini view's frame
        vx, vy, _k = lay.view
        d.rectangle([vx * s, vy * s, (vx + lay.view_size[0]) * s, (vy + lay.view_size[1]) * s],
                    fill=(10, 10, 14, 120) if background is None else None, outline=(200, 200, 200, 200),
                    width=max(1, int(s)))
    # the strip: a translucent panel
    x0, y0, x1, y1 = (v * s for v in lay.strip)
    d.rounded_rectangle([x0, y0, x1, y1], radius=int(8 * s), fill=(8, 10, 16, 208))
    pad = 8 * s
    tw = (x1 - x0) - 2 * pad
    y = y0 + pad
    if fr.badge is not None:
        txt, lvl = fr.badge
        d.text((x0 + pad, y), txt, font=fb, fill=LEVELS[lvl] + (255,))
        y += lh * 1.15
    budget_lines = int((y1 - y - pad) / lh)
    tl_lines = min(len(fr.timeline), max(3, budget_lines // 4))
    avail = budget_lines - tl_lines - 1
    for panel in fr.panels:
        if avail <= 1:
            break
        d.text((x0 + pad, y), panel.title.upper(), font=fs, fill=(140, 170, 200, 255))
        y += lh * 0.95
        avail -= 1
        for text, lvl in panel.lines:
            for ln in wrap(text, tw, fn, 2):
                if avail <= 0:
                    break
                d.text((x0 + pad, y), ln, font=fn, fill=LEVELS.get(lvl, LEVELS["info"]) + (255,))
                y += lh
                avail -= 1
        y += lh * 0.3
    # the timeline at the bottom of the strip
    ty = y1 - pad - tl_lines * lh
    if fr.timeline and tl_lines > 0:
        d.line([x0 + pad, ty - lh * 0.4, x1 - pad, ty - lh * 0.4], fill=(120, 140, 160, 200), width=max(1, int(s)))
        for text, lvl in fr.timeline[:tl_lines]:
            d.text((x0 + pad, ty), wrap(text, tw, fs, 1)[0], font=fs, fill=LEVELS.get(lvl, LEVELS["info"]) + (235,))
            ty += lh
    # banners
    by = lay.banner_y * s
    for text, lvl in fr.banners:
        col = LEVELS[lvl]
        bw = fb.getlength(text) + 2 * pad
        bx = (lay.view[0] * s + (lay.view_size[0] * s - bw) / 2) if not lay.beside else pad  # centred over the game
        d.rounded_rectangle([bx, by, bx + bw, by + lh * 1.35], radius=int(6 * s),
                            fill=(150, 20, 20, 225) if lvl == "alert" else (120, 80, 0, 215))
        d.text((bx + pad, by + lh * 0.12), text, font=fb, fill=(255, 255, 255, 255) if lvl == "alert" else col + (255,))
        by += lh * 1.5
    # clicks: fading rings with their label
    for x, y_, age, lab, col in fr.rings:
        r = (10 + 22 * age) * s * (lay.view[2] if lay.beside else 1.0) ** 0.5
        a = int(255 * (1.0 - age))
        cx, cy = x * s, y_ * s
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col + (a,), width=max(2, int(2.5 * s)))
        d.text((cx + r + 3 * s, cy - fpx * 0.6), lab, font=fb, fill=col + (a,), stroke_width=max(1, int(s)),
               stroke_fill=(0, 0, 0, a))
    # the cursor: trail and crosshair
    pts = [(x * s, y_ * s, a) for x, y_, a in fr.trail]
    for (ax, ay, aa), (bx_, by_, _ba) in zip(pts, pts[1:]):
        d.line([ax, ay, bx_, by_], fill=CURSOR_COLOUR + (int(200 * aa),), width=max(1, int(2 * s)))
    if fr.cursor is not None:
        cx, cy = fr.cursor[0] * s, fr.cursor[1] * s
        k = 9 * s
        for w_, col in ((int(4 * s), (0, 0, 0, 200)), (max(1, int(1.6 * s)), CURSOR_COLOUR + (255,))):
            d.line([cx - k, cy, cx - 3 * s, cy], fill=col, width=w_)
            d.line([cx + 3 * s, cy, cx + k, cy], fill=col, width=w_)
            d.line([cx, cy - k, cx, cy - 3 * s], fill=col, width=w_)
            d.line([cx, cy + 3 * s, cx, cy + k], fill=col, width=w_)
        d.ellipse([cx - 2 * s, cy - 2 * s, cx + 2 * s, cy + 2 * s], fill=CURSOR_COLOUR + (255,))
    return Image.alpha_composite(img, ov) if img is not None else ov


# ------------------------------------------------------------------------------------------------------------------
# the app
# ------------------------------------------------------------------------------------------------------------------
class Overlay:
    """The sources, the model and the poll cadences (the window is separate: :meth:`frame` is what it draws)."""

    def __init__(self, a: Any, *, window_finder: Callable[[], Any] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.a = a
        self.clock = clock
        stop = a.stop_file or str(Path(a.trace_dir) / "STOP")
        self.model = OverlayModel(clock=clock, stop_file=stop)
        self.files = SessionFiles(a.session, latency=a.latency_log, decision=a.decision_log,
                                  actuation=a.actuation_log, summary=a.summary)
        self.input = InputTap(a.input_name) if a.input_name != "off" else None
        self.screen = ScreenTap(a.screen_name) if a.screen_name != "off" else None
        self.state: StateTap | None = None
        if a.state == "ring":
            self.state = StateTap(ring_name=a.ring_name, trace_dir=a.trace_dir, trace=a.trace).start()
        self.window_finder = window_finder
        self.scale = 2.0
        self._next: dict[str, float] = {}

    def _due(self, key: str, period: float, now: float) -> bool:
        if now >= self._next.get(key, 0.0):
            self._next[key] = now + period
            return True
        return False

    def poll(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        m = self.model
        if self.input is not None and self._due("input", 1 / 60, now):
            st, evs = self.input.poll()
            m.on_input(st, evs, self.input.backlog)
            self.input.backlog = []
        if self.screen is not None and self._due("screen", 0.25, now):
            m.on_screen(self.screen.poll())
        if self._due("logs", 0.1, now):
            if self._due("resolve", 1.0, now):
                for kind in self.files.resolve():
                    if kind == "decision":
                        m.table.reset()
            got = self.files.poll()
            for row in got.get("latency", ()):
                m.on_latency(row)
            for rec in got.get("decision", ()):
                m.on_decision_record(rec)
            for row in got.get("actuation", ()):
                m.on_actuation(row)
            if self._due("summary", 1.0, now):
                m.on_summary(self.files.summary())
                m.on_reading(self.files.reading())
        if self.state is not None and self._due("state", 0.1, now):
            m.on_state(self.state.latest(), self.state.status)
        if self.window_finder is not None and self._due("window", 1.0, now):
            self.refresh_window()

    def refresh_window(self) -> None:
        try:
            win = self.window_finder()
        except Exception as e:  # noqa: BLE001 - shown
            self.model.on_window(None, f"{type(e).__name__}: {e}")
            return
        g = WindowGeom.of(win, self.scale)
        self.model.on_window(g, None if g is not None else "not on screen")

    def close(self) -> None:
        if self.state is not None:
            self.state.stop()
        if self.input is not None:
            self.input.close()


def _window_finder(a: Any, tap: InputTap | None) -> Callable[[], Any]:
    from bloonsim.screen.backends import find_game_window

    if a.window_rect:  # a fixed rectangle (a dry run without the game)
        x, y, w, h = (float(v) for v in a.window_rect.split(","))
        return lambda: {"x": x, "y": y, "w": w, "h": h, "id": None}

    def find() -> Any:
        pid = a.pid
        if pid is None and tap is not None and tap.pid:
            pid = tap.pid  # the input ring names the game's pid
        return find_game_window(pid=pid)

    return find


def cmd_render(a: Any, out: Callable[[str], None] = print) -> int:
    """``--render PATH.png``: one frame from what the sources hold now (the logs read to their end)."""
    from PIL import Image

    a.state = a.state if a.state != "auto" else "logs"
    ov = Overlay(a)
    try:
        ov.poll(0.0)
        if ov.state is not None:  # give the ring import a moment
            t_end = time.monotonic() + a.state_wait
            while time.monotonic() < t_end and ov.state.latest() is None:
                time.sleep(0.1)
            ov.model.on_state(ov.state.latest(), ov.state.status)
        m = ov.model
        w, h = (float(v) for v in a.size.lower().split("x"))
        win = WindowGeom(0.0, 0.0, w, h, a.scale)
        m.window = win
        lay = layout(win, beside=a.beside)
        bg = Image.open(a.background) if a.background else None
        now = ov.clock()
        img = render(m.frame(lay, now, live=False), scale=a.scale, background=bg)
        Path(a.render).parent.mkdir(parents=True, exist_ok=True)
        img.save(a.render)
        fr = m.frame(lay, now, live=False)
        out(json.dumps({"render": a.render, "size": img.size, "panels": {p.title: len(p.lines) for p in fr.panels},
                        "timeline": len(fr.timeline), "banners": [b for b, _l in fr.banners],
                        "logs": {k: str(t.path) for k, t in ov.files.tails.items()},
                        "decisions": m.table.decisions, "actions": m.counts["rows"],
                        "line": (m.line_pick or {}).get("line"), "verdict": (m.verdict or {}).get("query_id"),
                        "reading": None if m.reading is None else m.reading.get("class")}))
    finally:
        ov.close()
    return 0


def cmd_live(a: Any, out: Callable[[str], None] = print) -> int:
    from bloonsim.live.overlay_mac import OverlayWindow

    ov = Overlay(a)
    ov.window_finder = _window_finder(a, ov.input)
    win = OverlayWindow()
    out(f"overlay window {win.window_number()}: click-through {'on' if win.click_through else 'OFF (use --beside)'}; "
        f"Ctrl-C ends it", )
    t_end = None if a.seconds is None else time.monotonic() + float(a.seconds)
    period = 1.0 / max(1.0, float(a.fps))
    last_draw = 0.0
    draw_ms: list[float] = []
    was_active = False
    try:
        while t_end is None or time.monotonic() < t_end:
            t0 = time.monotonic()
            ov.poll(t0)
            m = ov.model
            g = m.window
            if g is not None:
                ov.scale = win.backing_scale or ov.scale
                lay = layout(g, beside=a.beside, screen=win.screen_rect())
                busy = any(t0 - c.t < RING_S for c in m.clicks) or (m.cursor_t is not None and t0 - m.cursor_t < 1)
                if busy or t0 - last_draw > 0.5:
                    win.show(lay.rect)
                    win.draw(render(m.frame(lay, t0), scale=ov.scale))
                    last_draw = t0
                    draw_ms.append(1000.0 * (time.monotonic() - t0))
            else:  # no window: a small banner where the window was last seen is pointless; hide
                win.hide()
            win.pump()
            was_active = was_active or win.active
            rest = period - (time.monotonic() - t0)
            if rest > 0:
                time.sleep(rest)
    except KeyboardInterrupt:
        pass
    finally:
        m = ov.model
        out(json.dumps({"frames": len(draw_ms), "draw_ms_p50": _q(draw_ms, 0.5), "draw_ms_p95": _q(draw_ms, 0.95),
                        "click_through": win.click_through, "ever_active": was_active,
                        "decisions": m.latency_n, "actions": m.counts["rows"],
                        "panels": {p.title: len(p.lines) for p in m.frame(layout(m.window or WindowGeom(
                            0, 0, 1089, 770)), live=False).panels}}))
        win.close()
        ov.close()
    return 0


def build_parser() -> Any:
    import argparse

    ap = argparse.ArgumentParser(description="the live overlay: read-only view of the bot over the game window")
    ap.add_argument("--session", default=None,
                    help="the run's session folder (live.run arena --session-dir): lat.jsonl, dec.jsonl.gz, "
                         "act.jsonl, summary.json, reading.md, tailed while the run writes them (else the newest "
                         "*latency*.jsonl / *decision*.jsonl / *actuation*.jsonl / *summary*.json in it); the path "
                         "arguments below override")
    ap.add_argument("--latency-log", default=None, help="default <session>/lat.jsonl")
    ap.add_argument("--decision-log", default=None, help="default <session>/dec.jsonl.gz")
    ap.add_argument("--actuation-log", default=None, help="default <session>/act.jsonl")
    ap.add_argument("--summary", default=None, help="default <session>/summary.json")
    ap.add_argument("--pid", type=int, default=None, help="the game's pid (default: the input ring's)")
    ap.add_argument("--beside", action="store_true", help="the strip beside the window, not over it")
    ap.add_argument("--window-rect", default=None, help="x,y,w,h (global pt): a fixed rectangle instead of the game "
                                                         "window (a dry run without the game)")
    ap.add_argument("--state", choices=("ring", "logs"), default="ring",
                    help="game state from the recorder's ring (memory, default) or from the decision log")
    ap.add_argument("--ring-name", default="btdb_live")
    ap.add_argument("--input-name", default="btdb_input", help="'off': no cursor")
    ap.add_argument("--screen-name", default="btdb_screen", help="'off': no screen state")
    ap.add_argument("--trace", default=None, help="the trace file the ring records (default: found in --trace-dir)")
    ap.add_argument("--trace-dir", default=str(DEFAULT_TRACE_DIR))
    ap.add_argument("--stop-file", default=None, help="default <trace dir>/STOP (the runner's)")
    ap.add_argument("--fps", type=float, default=15.0, help="frames per second while the cursor moves or a ring "
                                                             "fades (2 per second otherwise)")
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--render", default=None, help="headless: draw one frame to this PNG and exit")
    ap.add_argument("--background", default=None, help="--render: a screenshot of the game drawn under the overlay")
    ap.add_argument("--size", default="1089x770", help="--render: the window size in points")
    ap.add_argument("--scale", type=float, default=2.0, help="--render: the backing scale")
    ap.add_argument("--state-wait", type=float, default=0.0, help="--render --state ring: wait this long for a frame")
    return ap


def main(argv: list[str] | None = None, *, out: Callable[[str], None] = print) -> int:
    a = build_parser().parse_args(argv)
    if a.render:
        return cmd_render(a, out)
    return cmd_live(a, out)


if __name__ == "__main__":
    raise SystemExit(main())
