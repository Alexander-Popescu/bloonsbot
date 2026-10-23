"""The corner analysis table (docs/backlog/FEATURE_QUEUE.md §3, simulator part).

A small always-on table over the opponent's field (``t`` toggles) that shows what the bot computed, refreshed as
it thinks. The data is the bot's decision log (``bloonsim/decision/declog.py``: the ``DecisionRecord`` its
``DecisionLogger`` writes after every decision that thought, held or bought; logging changes no decision) and the
cells are the row builders of ``tools/analysis_table.py`` (the same text as the offline table); nothing is
simulated for the table.

Rows (:func:`build_rows`): kill head (the latest kill think's answer, the kill order / pending kill / save-for-kill
hold with when it is affordable), threat head (the threat status, armed reactions, the latest threat / event / survive
think), opponent cash interval and income (the belief), reserve to the next checkpoint (the checkpoint hold or need;
"off" when the preset has no checkpoint reserve), our line step and the next eco send (the arbiter's eco candidate),
power readiness, the decision and why (holds and the gate of every emitted action), the kill curve K(C), the fix
need. Each row carries the tick it came from (the think's tick for the three heads, else the decision's) and shows
its age against the sim clock; a row older than :data:`STALE_S` is dimmed. Colour by urgency (:data:`LEVELS`).

Sources: :class:`UiLogSink` (a live bot: the player's ``log_sink``; thread-safe, keeps the decision records only,
optionally writes them to a ``.decisions.jsonl`` file) and :class:`TimelineSource` (a saved decision log replayed
against a replay's clock: the records up to the current tick).
"""

from __future__ import annotations

import importlib.util
import re
import sys
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

TICKS_PER_S = 60
#: a row whose data is older than this (sim s) is drawn dimmed and marked stale
STALE_S = 15.0
#: a fix needed within this many sim seconds is an alert (else a warning)
FIX_ALERT_S = 10.0
#: urgency -> colour
LEVELS: dict[str, tuple[int, int, int]] = {
    "alert": (255, 85, 75), "warn": (255, 190, 60), "go": (120, 235, 110), "ok": (150, 210, 255),
    "info": (235, 235, 235), "idle": (150, 150, 150)}
ROW_KEYS: tuple[tuple[str, str], ...] = (
    ("kill", "kill"), ("threat", "threat"), ("cash", "opp cash"), ("reserve", "reserve"), ("line", "line"),
    ("powers", "powers"), ("decision", "decision"), ("curve", "kill curve"), ("fix", "fix need"))
_AGE = re.compile(r" \(t\d+, -?[\d.]+s ago\)")


# --------------------------------------------------------------------------------------------------
# the row builders of tools/analysis_table.py
# --------------------------------------------------------------------------------------------------

_AT: dict[str, Any] = {}


def analysis_table() -> Any:
    """``tools/analysis_table.py`` (the offline table's row builders), loaded from the checkout this package is in."""
    mod = _AT.get("mod")
    if mod is not None:
        return mod
    mod = sys.modules.get("analysis_table")
    if mod is None:
        path = Path(__file__).resolve().parents[2] / "tools" / "analysis_table.py"
        spec = importlib.util.spec_from_file_location("analysis_table", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"tools/analysis_table.py not found at {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["analysis_table"] = mod
        spec.loader.exec_module(mod)
    _AT["mod"] = mod
    return mod


@dataclass(frozen=True, slots=True)
class TableRow:
    key: str
    label: str
    text: str
    tick: int  # the tick the row's data came from
    level: str = "info"
    #: a future tick the row counts down to (a payout, a deadline), shown as "in N s" against the sim clock
    eta_tick: int | None = None
    eta_label: str = ""

    def age_s(self, now_tick: int) -> float:
        return max(0.0, (int(now_tick) - int(self.tick)) / TICKS_PER_S)

    def eta(self, now_tick: int) -> str:
        if self.eta_tick is None:
            return ""
        s = (int(self.eta_tick) - int(now_tick)) / TICKS_PER_S
        return f"{self.eta_label} in {s:.0f}s" if s > 0 else f"{self.eta_label} now"


def _strip_age(text: str) -> str:
    return _AGE.sub("", text)


def heads_update(rec: dict[str, Any], last: dict[str, dict[str, Any]]) -> None:
    """Carry the latest think of every head forward (``analysis_table.rows``)."""
    at = analysis_table()
    now = record_tick(rec)
    for t in rec.get("thinks") or []:
        role = t.get("role") or t.get("kind")
        for head, roles in at.HEAD_ROLES.items():
            if role in roles:
                last[head] = {"tick": int(t.get("tick", now) or now), "answer": str(t.get("answer") or ""),
                              "curve": t.get("curve")}


def record_tick(rec: dict[str, Any]) -> int:
    return int((rec.get("ids") or {}).get("tick", (rec.get("state") or {}).get("tick", 0)) or 0)


def build_rows(rec: dict[str, Any], last: dict[str, dict[str, Any]], compute: dict[str, Any] | None = None
               ) -> list[TableRow]:
    """The table rows of one decision record (``last``: the heads carried forward, already updated with this
    record's thinks by :func:`heads_update`; ``compute``: the header's ``compute`` block)."""
    at = analysis_table()
    now = record_tick(rec)
    st = rec.get("status") or {}
    compute = compute or {}

    def head_tick(head: str) -> int:
        h = last.get(head)
        return int(h["tick"]) if h else now

    rows: list[TableRow] = []
    # kill head: cheapest robust lethal plan, its cost, affordable now / in N s
    kill = _strip_age(at._kill(rec, now, last))
    k_ans = (last.get("kill") or {}).get("answer", "")
    lvl, eta, eta_label = "idle", None, ""
    if st.get("kill_order"):
        lvl, kill = "go", "SENDING " + kill
    elif st.get("kill_pending"):
        lvl, eta, eta_label = "go", st["kill_pending"].get("payout_tick"), "affordable"
    elif st.get("kill_hold"):
        lvl, eta, eta_label = "go", st["kill_hold"].get("ready"), "saving, ready"
    elif st.get("kill_hot") or k_ans.startswith(("lethal", "kill", "robust", "fragile")):
        lvl = "go"
    rows.append(TableRow("kill", "kill", kill, head_tick("kill"), lvl, eta, eta_label))
    # threat head: worst affordable enemy rush, held or not, the reaction / fix
    threat = _strip_age(at._threat(rec, now, last))
    ts = str(st.get("threat_status") or "")
    danger = int(st.get("danger_until", -1) or -1)
    if ts == "unsafe" or danger > now:
        lvl = "alert"
    elif ts in ("unresolved", "accept") or st.get("responding"):
        lvl = "warn"
    elif ts == "safe":
        lvl = "ok"
    else:
        lvl = "info"
    rows.append(TableRow("threat", "threat", threat, head_tick("threat"), lvl,
                         danger if danger > now else None, "danger ends" if danger > now else ""))
    # opponent cash interval and income (the belief), our cash
    rows.append(TableRow("cash", "opp cash", at._cash(rec), now, "info"))
    # reserve to the next checkpoint
    rows.append(_reserve_row(rec, now, compute))
    # our line step and the next eco send
    line = at._line(rec)
    eco = next((str(c.get("key")) for c in rec.get("candidates") or []
                if str(c.get("key") or "").startswith("eco:")), None)
    sp = rec.get("spend") or {}
    ch = rec.get("choices") or {}
    held = sp.get("eco_held") or ch.get("eco_held")
    tail = []
    if eco:
        tail.append(f"next eco {eco.split(':', 1)[1]}")
    if held:
        tail.append(f"eco held ({held})")
    rows.append(TableRow("line", "line", line + ("; " + ", ".join(tail) if tail else ""), now,
                         "warn" if held else "info"))
    # powers
    pw = ((rec.get("state") or {}).get("me") or {}).get("powers") or []
    ready = any(int(u) > 0 and not (r and float(r) > 0) for _n, u, r in pw)
    rows.append(TableRow("powers", "powers", at._powers(rec), now, "ok" if ready else "idle"))
    # the decision and why
    rows.append(TableRow("decision", "decision", at._decision(rec), now, "warn" if ch.get("holds") else "info"))
    # the kill curve K(C) and the save-for-kill hold
    h = st.get("kill_hold")
    rows.append(TableRow("curve", "kill curve", _strip_age(at._curve(rec, now, last)), head_tick("curve"),
                         "go" if h else ("info" if last.get("curve") else "idle"),
                         h.get("ready") if h else None, "ready" if h else ""))
    # the fix need
    need = st.get("need")
    if need:
        by = int(need.get("needed_by") or now)
        lvl = "alert" if (by - now) / TICKS_PER_S < FIX_ALERT_S else "warn"
        rows.append(TableRow("fix", "fix need", at._fix(rec), now, lvl, by, "needed"))
    else:
        rows.append(TableRow("fix", "fix need", "-", now, "idle"))
    return rows


def _reserve_row(rec: dict[str, Any], now: int, compute: dict[str, Any]) -> TableRow:
    holds = [h for h in (rec.get("choices") or {}).get("holds") or []
             if "checkpoint" in str(h.get("reason") or "") or "reserve" in str(h.get("reason") or "")
             or "checkpoint" in str(h.get("key") or "")]
    if holds:
        h = holds[0]
        amt = h.get("amount")
        return TableRow("reserve", "reserve", f"hold {h.get('key') or h.get('reason')}"
                        + (f" ${float(amt):.0f}" if amt is not None else ""), now, "warn",
                        h.get("until"), "until")
    need = (rec.get("status") or {}).get("need")
    if need and need.get("source") == "checkpoint":
        return TableRow("reserve", "reserve", f"{need.get('label')} ${float(need.get('cost') or 0):.0f}", now, "warn",
                        need.get("needed_by"), "by")
    cps = [o for o in rec.get("orders") or [] if " checkpoint " in o]
    if cps:
        return TableRow("reserve", "reserve", cps[-1].split(" ", 2)[-1], now, "warn")
    if compute and not compute.get("checkpoint_reserve", False):
        return TableRow("reserve", "reserve", "off (no checkpoint reserve in this preset)", now, "idle")
    return TableRow("reserve", "reserve", "none held", now, "ok")


# --------------------------------------------------------------------------------------------------
# the model
# --------------------------------------------------------------------------------------------------

class TableModel:
    """Folds decision records into the current rows (:func:`build_rows`). ``header``: the log's header record (its
    ``compute`` block and player name)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.header: dict[str, Any] | None = None
        self.last: dict[str, dict[str, Any]] = {}
        self.rows: list[TableRow] = []
        self.decision_tick: int | None = None
        self.decisions = 0

    def feed(self, rec: dict[str, Any]) -> None:
        kind = rec.get("type")
        if kind == "header":
            self.header = rec
            return
        if kind != "decision":
            return
        heads_update(rec, self.last)
        self.rows = build_rows(rec, self.last, (self.header or {}).get("compute") or {})
        self.decision_tick = record_tick(rec)
        self.decisions += 1

    def feed_many(self, recs: Iterable[dict[str, Any]]) -> None:
        for r in recs:
            self.feed(r)

    @property
    def player(self) -> str:
        h = self.header or {}
        return str(h.get("player") or (h.get("match") or {}).get("player") or "bot")


# --------------------------------------------------------------------------------------------------
# sources
# --------------------------------------------------------------------------------------------------

class UiLogSink:
    """The bot's ``log_sink`` in the UI: keeps the header, the decision records (the last ``maxlen``) and the summary;
    fork records are counted, not kept. Written on the sim thread, read on the render thread (a lock). ``path``:
    also write the kept records to a ``.decisions.jsonl`` file (``tools/analysis_table.py`` reads it; ``--replay
    --decisions`` shows it against the replay)."""

    def __init__(self, path: str | Path | None = None, *, maxlen: int = 4000) -> None:
        self._lock = threading.Lock()
        self.records: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self.header: dict[str, Any] | None = None
        self.summary: dict[str, Any] | None = None
        self.n = 0  # decision records written so far
        self.forks = 0
        self.closed = False
        self.path = Path(path) if path is not None else None
        self._writer: Any = None
        if self.path is not None:
            from bloonsim.decision.declog import JsonlWriter

            self._writer = JsonlWriter(self.path)

    def write(self, record: dict[str, Any]) -> None:
        from bloonsim.decision.declog import clean

        kind = record.get("type")
        if kind == "fork":
            self.forks += 1
            return
        rec = clean(record)
        with self._lock:
            if kind == "header":
                self.header = rec
            elif kind == "summary":
                self.summary = rec
            else:
                self.records.append(rec)
                self.n += 1
            if self._writer is not None:
                self._writer.write(rec)
                self._writer.flush()

    def close(self) -> None:
        with self._lock:
            self.closed = True
            if self._writer is not None:
                self._writer.close()
                self._writer = None

    def since(self, n: int) -> tuple[list[dict[str, Any]], int]:
        """The decision records after the first ``n`` written (those still kept) and the new count."""
        with self._lock:
            new = self.n - int(n)
            if new <= 0:
                return [], self.n
            items = list(self.records)[-min(new, len(self.records)):]
            return items, self.n


class LiveSource:
    """A live bot's records (:class:`UiLogSink`) as they are written."""

    def __init__(self, sink: UiLogSink) -> None:
        self.sink = sink
        self._n = 0
        self._header_sent = False

    def pull(self, now_tick: int, model: TableModel) -> None:
        if not self._header_sent and self.sink.header is not None:
            model.feed(self.sink.header)
            self._header_sent = True
        new, self._n = self.sink.since(self._n)
        model.feed_many(new)


class TimelineSource:
    """A saved decision log against a replay's clock: the records up to the current tick (a backward seek
    rebuilds the model from the start)."""

    def __init__(self, records: Sequence[dict[str, Any]]) -> None:
        self.header = next((r for r in records if r.get("type") == "header"), None)
        self.records = sorted((r for r in records if r.get("type") == "decision"), key=record_tick)
        self._i = 0
        self._tick = -1

    @classmethod
    def load(cls, path: str | Path) -> "TimelineSource":
        from bloonsim.decision.declog import read_log

        return cls(read_log(path))

    def pull(self, now_tick: int, model: TableModel) -> None:
        now = int(now_tick)
        if now < self._tick or (self._i == 0 and model.header is None):
            model.reset()
            self._i = 0
            if self.header is not None:
                model.feed(self.header)
        self._tick = now
        while self._i < len(self.records) and record_tick(self.records[self._i]) <= now:
            model.feed(self.records[self._i])
            self._i += 1


# --------------------------------------------------------------------------------------------------
# the overlay
# --------------------------------------------------------------------------------------------------

def wrap(text: str, width_px: int, size: int, max_lines: int = 2) -> list[str]:
    """``text`` in at most ``max_lines`` lines of ``width_px`` (split at ``; `` / spaces, the last line cut)."""
    from bloonsim.ui.overlay import fit, font

    f = font(size)
    words = [w for w in re.split(r"(?<= )", text) if w]
    lines: list[str] = []
    cur = ""
    for w in words:
        if f.size(cur + w)[0] <= width_px or not cur:
            cur += w
            continue
        lines.append(cur.rstrip())
        cur = w
        if len(lines) == max_lines:
            break
    if len(lines) < max_lines and cur:
        lines.append(cur.rstrip())
    elif len(lines) == max_lines and cur:
        lines[-1] = fit(lines[-1] + " " + cur, width_px, size)
    return [fit(ln, width_px, size) for ln in lines[:max_lines]] or [""]


class TableOverlay:
    """Draws the table over the bottom of the opponent's field (``t`` toggles). ``source``: a :class:`LiveSource`
    or :class:`TimelineSource`."""

    def __init__(self, source: Any, *, visible: bool = True, size: int = 15, max_lines: int = 2) -> None:
        self.source = source
        self.model = TableModel()
        self.visible = visible
        self.size = int(size)
        self.max_lines = int(max_lines)
        self.rect: tuple[int, int, int, int] | None = None

    def update(self, app: Any) -> int:
        now = int(app.driver.observation().tick)
        self.source.pull(now, self.model)
        return now

    def draw(self, surface: Any, app: Any) -> None:
        from bloonsim.ui.overlay import GREY, box, fit, small_text

        now = self.update(app)
        if not self.visible:
            return
        d = app.driver
        other = d.info(1 - int(d.human_index)).my_map_side
        fx, fy, fw, fh = app.hud.geo.field_rect(other)
        lh = self.size - 2
        x, w = fx + 4, fw - 8
        label_w, age_w = 64, 96
        text_w = w - label_w - age_w - 16
        body = []
        for r in self.model.rows:
            eta = r.eta(now)
            body.append((r, wrap((f"[{eta}] " if eta else "") + r.text, text_w, self.size, self.max_lines)))
        h = 10 + lh * (1 + (sum(len(ls) for _r, ls in body) if body else 1))
        y = fy + fh - h - 4
        self.rect = (x, y, w, h)
        box(surface, (x, y, w, h), (0, 0, 0, 175))
        head = f"ANALYSIS  {self.model.player}"
        if self.model.decision_tick is not None:
            head += (f"  |  decision t{self.model.decision_tick} "
                     f"({max(0, now - self.model.decision_tick) / TICKS_PER_S:.1f}s ago)  |  "
                     f"{self.model.decisions} decisions")
        busy = getattr(d, "busy", None)
        if busy is not None and busy[0] == int(d.human_index) and busy[1] >= 0.05:
            head += f"  |  thinking {busy[1]:.1f}s"
        small_text(surface, fit(head + "   [t] hide", w - 12, self.size), (x + 6, y + 4), GREY, size=self.size)
        yy = y + 4 + lh
        if not body:
            small_text(surface, "no decision record yet", (x + 6, yy), GREY, size=self.size)
            return
        for r, lines in body:
            colour = LEVELS.get(r.level, LEVELS["info"])
            age = r.age_s(now)
            stale = age > STALE_S
            if stale:
                colour = tuple(int(c * 0.55 + 60) for c in colour)  # type: ignore[assignment]
            small_text(surface, r.label, (x + 6, yy), colour, size=self.size)
            for i, ln in enumerate(lines):
                small_text(surface, ln, (x + 6 + label_w, yy + i * lh), colour, size=self.size)
            stamp = f"t{r.tick} {age:.1f}s" + (" stale" if stale else "")
            small_text(surface, fit(stamp, age_w, self.size), (x + w - 6, yy), GREY, size=self.size,
                       anchor="topright")
            yy += lh * len(lines)

    def key(self, name: str, app: Any) -> bool:
        if name == "t":
            self.visible = not self.visible
            return True
        return False
