"""The live loop's per-window budgets as checks over its logs.  [IO]

``docs/UNBEATABLE_ANALYSIS_2026-10-19.md`` §2.1 states what the live loop must guarantee in each window of a match
(round 4 pinks, the rounds 8-13 regrow / camo rushes, the round-18 MOAB, the 9000 $ sends of rounds 20-24); rule (4)
there: "the end-to-end latency is logged every match and the budgets above are regression-tested against the log".
This module is that test (``docs/live/G3_PLAN_2026-10-21.md`` §3.5): the windows live in ``budgets.json`` (§4.5) and
are judged over three logs:

* the **latency log** (``live/loop.py`` ``LatencyLog``, one row per decision, :data:`bloonsim.live.loop.LATENCY_FIELDS`
  plus the G3 additions of §4.3: ``round``, ``think_mode``, ``send_t_source``, ``thinks_launched``,
  ``thinks_finished``, ``pool``);
* the **decision log** (``decision/declog.py``: ``DecisionRecord`` lines, joined to a latency row by
  ``decision_id``);
* the **actuation log** (``live/actuate.py``, §4.4: one row per action with ``decision`` = the latency row's ``seq``,
  ``t_submit``, ``t_verified``, ``verify_source_t``, ``ok``, ``dry_run``, ...).

Every field is read only where it exists, so an inline-mode log (no ``thinks_finished``), a dry run (no actuation
rows: action effect times are *modelled* as issue time + the E2 click-to-verified mean, 171 ms) and a log without the
decision log are all still checked; a window without samples is ``n/a``.

API: :func:`load_budgets`, :func:`read_logs`, :func:`metrics` (one :class:`DecisionMetrics` per latency row, plus one
per decision record no latency row joined), :func:`check` -> :class:`BudgetReport` (``ok``, ``to_json``,
``markdown``).

    python -m bloonsim.live.budgets check --latency L.jsonl [--decisions D.jsonl.gz] [--actuation A.jsonl]
                                          [--channel ring|file] [--out R.json] [--budgets B.json] [--map NAME]

prints the table and exits 1 when a window fails.

**Metric definitions** (where they differ from a literal reading of §3.5, the reason is given):

* ``send_to_effect_ms``: the send frame's source time -> the verifying frame's source time of the decision's first
  action. With ``send_t_source`` and an actuation row: ``verify_source_t - send_t_source``; without
  ``send_t_source`` (logs before ``live-async``): ``send_to_action_ms`` + (verify - submit of the first action).
  Without a verified actuation row: modelled, ``send_to_action_ms`` + 171 ms. An armed actuation row that never
  verified counts as an infinite time (the reaction did not happen inside any window).
* ``send_to_verified_ms`` of an action set: the same, for the set's last verified action (sell-and-upgrade: the
  reaction's actions; fix: the fix choice's actions).
* ``event_fix`` rows: a decision emitting a ``fix`` choice that is either an event decision itself (its own send
  frame is the origin) or whose gate names an event-type think (``event@t<T>`` / ``survive@`` / ``counter@``: the
  fix was decided by the rush event at tick T, bought at its apply tick, a later decision under the deferred thinks of
  ``live-async``). Its origin is the event row ``t<T>``. A fix that was held in between (a ``holds`` row with reason
  ``fix`` for the same label: bought later on purpose, at its due tick) is not "bought on the spawn" and is left out.
  Between two rows without absolute times the origin -> issue time is modelled from the ticks at 60 ticks/s.
* ``cash_violations``: a decision record's ``state.me.pending_cost`` is taken *after* the act and already includes
  the costs the decision emitted (fixture ``decisions_b3_base`` t11550: cash 570.2, one 300 $ fix emitted,
  ``pending_cost`` 300), so the cash left for the decision's choices is ``cash - (pending_cost - emitted total)``;
  the choices are summed in emission order and each one that takes the running total above that cash by more than
  1e-6 is a violation. Choices from the first one that sells a tower on are not checkable (the sale's refund is not
  in the record) and are counted as ``unchecked``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Sequence

TICKS_PER_SECOND = 60
BUDGETS_PATH = Path(__file__).with_name("budgets.json")
#: E2's click-to-verified mean (ROADMAP E2, synthetic frames): the modelled effect time after an action's issue
CLICK_TO_VERIFIED_MS = 171.0
CASH_EPS = 1e-6

#: row selectors of ``budgets.json`` (§4.5); ``event_power:<Name>`` takes a power name (a substring of the power's
#: type name, e.g. ``RedHotSpikes``)
SELECTORS = ("all", "periodic_thinks", "event_thinks", "rush_with_reaction", "reaction_sell_upgrade", "event_fix",
             "event_power", "records", "actuation", "bursts")
METRICS = ("think_ms", "frame_age_ms", "late_ticks", "send_to_effect_ms", "send_to_verified_ms", "cash_violations",
           "submit_to_input_ms", "burst_ms")
#: the metric each selector may be judged on ([W8] ``actuation``: every armed actuation row but collects;
#: ``bursts:<n>``: a decision's SendBloons rows when there are at least n, first submit -> last verified)
_PAIRS = {"all": {"think_ms", "frame_age_ms"}, "periodic_thinks": {"late_ticks"}, "event_thinks": {"late_ticks"},
          "rush_with_reaction": {"send_to_effect_ms", "send_to_verified_ms"},
          "reaction_sell_upgrade": {"send_to_effect_ms", "send_to_verified_ms"},
          "event_fix": {"send_to_verified_ms"}, "event_power": {"send_to_effect_ms", "send_to_verified_ms"},
          "records": {"cash_violations"}, "actuation": {"submit_to_input_ms"}, "bursts": {"burst_ms"}}
#: think kinds (``ThinkTicket.kind``, §3.1) judged by the event window; every other kind is periodic
EVENT_THINK_KINDS = frozenset({"event", "survive", "counter"})
#: fields of one ``thinks_finished`` entry (§4.3)
THINK_FIELDS = ("query_id", "kind", "launch_tick", "ready_tick", "finish_tick", "late_ticks", "run_ms", "wait_ms",
                "forks", "ticks", "stopped", "cancelled")
#: the query-id roles of the event-type thinks (a fix whose gate names one was decided by a rush event)
_EVENT_QUERY_ROLES = ("event", "survive", "counter")


# ------------------------------------------------------------------------------------------------------------------
# budgets
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Window:
    """One window of ``budgets.json``: the rows it selects (``rows``, HUD ``rounds`` [lo, hi] or None = all, an
    optional delivery ``channel``), the ``metric`` judged, its percentile ``p`` (None: the window judges the
    ``count``, the sum of the metric), the budget ``max`` and ``min_n`` (fewer samples: n/a)."""

    id: str
    rows: str
    metric: str
    max: float
    p: float | None = 95.0
    rounds: tuple[int, int] | None = None
    min_n: int = 1
    channel: str | None = None
    source: str = ""

    @property
    def count(self) -> bool:
        return self.p is None

    @property
    def selector(self) -> str:
        return self.rows.split(":", 1)[0]

    @property
    def arg(self) -> str | None:
        return self.rows.split(":", 1)[1] if ":" in self.rows else None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Window":
        p = d.get("p", 95)
        r = d.get("rounds")
        w = cls(id=str(d["id"]), rows=str(d.get("rows", "all")), metric=str(d["metric"]), max=float(d["max"]),
                p=None if p in ("count", None) else float(p),
                rounds=None if r is None else (int(r[0]), int(r[1])), min_n=int(d.get("min_n", 1)),
                channel=d.get("channel"), source=str(d.get("source", "")))
        if w.selector not in SELECTORS:
            raise ValueError(f"window {w.id}: unknown row selector {w.rows!r} (one of {SELECTORS})")
        if w.selector == "event_power" and not w.arg:
            raise ValueError(f"window {w.id}: event_power needs a power name (event_power:<Name>)")
        if w.metric not in METRICS:
            raise ValueError(f"window {w.id}: unknown metric {w.metric!r} (one of {METRICS})")
        if w.metric not in _PAIRS[w.selector]:
            raise ValueError(f"window {w.id}: rows {w.rows!r} cannot be judged on {w.metric!r}")
        if w.p is not None and not 0.0 <= w.p <= 100.0:
            raise ValueError(f"window {w.id}: percentile {w.p} outside [0, 100]")
        return w

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "rounds": list(self.rounds) if self.rounds else None, "rows": self.rows,
                "metric": self.metric, "p": "count" if self.p is None else self.p, "max": self.max,
                "min_n": self.min_n, "channel": self.channel, "source": self.source}


@dataclass(frozen=True, slots=True)
class Budgets:
    version: int
    windows: tuple[Window, ...]
    click_to_verified_ms: float = CLICK_TO_VERIFIED_MS
    path: str | None = None

    def get(self, wid: str) -> Window:
        for w in self.windows:
            if w.id == wid:
                return w
        raise KeyError(wid)

    @property
    def ids(self) -> list[str]:
        return [w.id for w in self.windows]


def load_budgets(path: str | Path | None = None) -> Budgets:
    """The windows of ``budgets.json`` (this package's by default), validated: known selectors and metrics, a
    metric that fits its selector, unique ids, ``version`` 1."""
    p = Path(path) if path is not None else BUDGETS_PATH
    d = json.loads(p.read_text(encoding="utf-8"))
    if int(d.get("version", 0)) != 1:
        raise ValueError(f"{p}: budgets version {d.get('version')!r}, expected 1")
    ws = tuple(Window.from_dict(w) for w in d.get("windows", ()))
    ids = [w.id for w in ws]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{p}: duplicate window ids")
    model = d.get("model") or {}
    return Budgets(version=1, windows=ws,
                   click_to_verified_ms=float(model.get("click_to_verified_ms", CLICK_TO_VERIFIED_MS)), path=str(p))


# ------------------------------------------------------------------------------------------------------------------
# logs
# ------------------------------------------------------------------------------------------------------------------
def _iter_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    p = Path(path)
    opener: Any = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


@dataclass(slots=True)
class Logs:
    """The three logs of one run: latency rows (dicts, file order), decision records (``declog.DecisionRecord``),
    the decision log's header, actuation rows (dicts)."""

    latency: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[Any] = field(default_factory=list)
    actuation: list[dict[str, Any]] = field(default_factory=list)
    header: dict[str, Any] | None = None
    paths: dict[str, str | None] = field(default_factory=dict)
    has_actuation: bool = False


def search_record(row: dict[str, Any]) -> Any:
    """A ``search/1`` row (``search.record``, the root player's decision log) as a ``DecisionRecord`` the windows
    join by ``decision_id`` (``t<tick>``, the latency row's id): tick and round only (the row carries no emitted
    choices, so its cash is not judged by the ``records`` windows)."""
    from bloonsim.decision.declog import DecisionRecord

    tick = int(row.get("tick") or 0)
    return DecisionRecord(ids={"decision_id": f"t{tick}", "tick": tick, "schema": row.get("schema")},
                          state={"tick": tick, "round": row.get("round")})


def read_logs(latency_path: str | Path, decisions_path: str | Path | None = None,
              actuation_path: str | Path | None = None) -> Logs:
    """Read the logs (JSON lines, ``.gz`` allowed; the decision log through ``declog.read_log`` / ``typed``)."""
    lat = [r for r in _iter_jsonl(latency_path) if isinstance(r, dict) and "seq" in r]
    decs: list[Any] = []
    header = None
    if decisions_path is not None:
        from bloonsim.decision.declog import read_log, typed

        raw = read_log(decisions_path)
        t = typed(raw)
        decs, header = t["decisions"] + [search_record(r) for r in raw if r.get("type") == "search"], t["header"]
    act: list[dict[str, Any]] = []
    if actuation_path is not None:
        act = [r for r in _iter_jsonl(actuation_path) if isinstance(r, dict)]
    return Logs(latency=lat, decisions=decs, actuation=act, header=header,
                paths={"latency": str(latency_path), "decisions": None if decisions_path is None
                       else str(decisions_path), "actuation": None if actuation_path is None else str(actuation_path)},
                has_actuation=actuation_path is not None)


# ------------------------------------------------------------------------------------------------------------------
# per-decision metrics
# ------------------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class ActionTiming:
    """One action of a decision: its class name, what names it (the actuation row's ``action`` repr, else the
    emitting choice's key), whether it left before the thinks (``early``: the reaction policy), the emitting
    choice's kind when known, the time after the decision's first issue at which its effect was seen
    (``after_issue_ms``: verified - first submit, or the modelled click-to-verified time), the absolute loop-clock
    time of the effect (``t_effect``; actuation rows only) and whether the value is modelled / never verified."""

    kind: str
    action: str
    early: bool
    choice: str | None = None
    after_issue_ms: float | None = None
    t_effect: float | None = None
    modelled: bool = True
    unverified: bool = False
    submit_to_input_ms: float | None = None  # [W8] an armed actuation row's submit -> first input


@dataclass(slots=True)
class DecisionMetrics:
    """What the windows read of one decision (one latency row, joined to its ``DecisionRecord`` and its actuation
    rows). ``seq`` None: a decision record no latency row joined (judged only by the ``records`` windows)."""

    seq: int | None
    decision_id: str | None
    tick: int | None
    round: int | None
    kind: str | None
    think_ms: float | None = None
    frame_age_ms: float | None = None
    #: finished (not cancelled) thinks applied in this act: (query_id, kind, late_ticks)
    thinks: list[tuple[str, str, int]] = field(default_factory=list)
    rush_event: bool = False
    reaction: bool = False
    actions: list[str] = field(default_factory=list)
    timings: list[ActionTiming] = field(default_factory=list)
    #: send frame source -> the first action's issue (the row's ``send_to_action_ms``; event rows)
    send_to_issue_ms: float | None = None
    #: send frame source time on the loop clock (``send_t_source``, §4.3)
    send_t_source: float | None = None
    send_tick: int | None = None
    #: absolute loop-clock time of the first issue (the first actuation row's ``t_submit``)
    t_issue: float | None = None
    issue_delay_ms: float | None = None
    send_to_effect_ms: float | None = None
    effect_modelled: bool = False
    cash_violations: int | None = None
    cash_unchecked: int = 0
    #: ``event_fix``: the fix's send -> verified time (None: not an event fix), modelled flag, origin decision id
    fix_ms: float | None = None
    fix_modelled: bool = False
    fix_origin: str | None = None
    event_fix: bool = False
    #: [W8] the decision's SendBloons actuation rows and first submit -> last verified (ms; inf: one never verified)
    burst_n: int = 0
    burst_ms: float | None = None
    record: Any = field(default=None, repr=False)
    row: dict[str, Any] | None = field(default=None, repr=False)

    @property
    def late_ticks(self) -> list[int]:
        return [lt for _q, _k, lt in self.thinks]

    def effect_ms(self, t: ActionTiming) -> float | None:
        """Send frame source -> ``t``'s effect (math.inf when it never verified; None without a send origin)."""
        if t.unverified:
            return math.inf
        if self.send_t_source is not None and t.t_effect is not None:
            return 1000.0 * (t.t_effect - self.send_t_source)
        if self.send_to_issue_ms is not None and t.after_issue_ms is not None:
            return self.send_to_issue_ms + t.after_issue_ms
        return None

    def send_to_verified_ms(self, kinds: Sequence[str] | None = None, *, early: bool | None = None,
                            name: str | None = None) -> tuple[float | None, bool]:
        """Send frame source -> the last verified action of a set (``kinds``: action class names; ``early``: only
        the reaction's / only the others; ``name``: a substring of the action text). (ms, modelled); None when the
        set is empty or there is no send origin."""
        sel = [t for t in self.timings if (kinds is None or t.kind in kinds) and (early is None or t.early == early)
               and (name is None or name in t.action)]
        vals = [self.effect_ms(t) for t in sel]
        if not sel or any(v is None for v in vals):
            return None, any(t.modelled for t in sel)
        return max(vals), any(t.modelled for t in sel)  # type: ignore[type-var]


def _f(x: Any) -> float | None:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if not math.isnan(v) else None


def _finished_thinks(row: dict[str, Any] | None, rec: Any) -> list[tuple[str, str, int]]:
    """The finished, not cancelled thinks of an act: the latency row's ``thinks_finished`` (§4.3) when the row has
    the field, else the decision record's thinks that carry ``late_ticks`` (deferred records, §3.1)."""
    out: list[tuple[str, str, int]] = []
    if row is not None and row.get("thinks_finished") is not None:
        for e in row["thinks_finished"]:
            d = dict(zip(THINK_FIELDS, e)) if isinstance(e, (list, tuple)) else dict(e)
            if d.get("cancelled") or d.get("finish_tick") is None:
                continue
            out.append((str(d.get("query_id", "")), str(d.get("kind", "")), int(d.get("late_ticks") or 0)))
        return out
    for t in (getattr(rec, "thinks", None) or ()):
        if "late_ticks" not in t or t.get("cancelled") or t.get("finish_tick", 0) is None:
            continue
        role = str(t.get("role") or t.get("kind") or "")
        out.append((str(t.get("query_id", "")), role, int(t.get("late_ticks") or 0)))
    return out


def _emitted(rec: Any) -> list[dict[str, Any]]:
    if rec is None:
        return []
    return [c for c in ((rec.choices or {}).get("emitted") or ()) if c.get("kind") != "collect"]


def _cash_violations(rec: Any) -> tuple[int | None, int]:
    """(violations, unchecked choices) of a decision record (module docstring); None when the record has no cash."""
    me = ((rec.state or {}).get("me") or {}) if rec is not None else {}
    cash = _f(me.get("cash"))
    if cash is None:
        return None, 0
    em = _emitted(rec)
    total = sum(_f(c.get("cost")) or 0.0 for c in em)
    avail = cash - ((_f(me.get("pending_cost")) or 0.0) - total)
    run, bad = 0.0, 0
    for i, c in enumerate(em):
        if "SellTower" in (c.get("actions") or ()):
            return bad, len(em) - i
        run += _f(c.get("cost")) or 0.0
        if run > avail + CASH_EPS:
            bad += 1
    return bad, 0


def _record_power(rec: Any, name: str) -> bool:
    """Without actuation rows: did this decision activate the power ``name``? An ``ActivatePower`` in an emitted
    reaction while the armed set names the power, or the reaction policy's ``powers <set> on`` order line naming it
    (the record keeps class names only, not the power: an approximation for dry runs)."""
    if rec is None:
        return False
    for o in rec.orders or ():
        if " react powers " in f" {o} " and name in o and " on " in o:
            return True
    acts = any("ActivatePower" in (c.get("actions") or ()) for c in _emitted(rec) if c.get("kind") == "reaction")
    if not acts:
        return False
    armed = [str((rec.status or {}).get("armed") or "")] + [str(e.get("armed") or "") for e in rec.events or ()]
    return any(name in a for a in armed)


def _timings(m: DecisionMetrics, acts: list[dict[str, Any]], rec: Any, c2v: float) -> None:
    """The decision's action timings: from its actuation rows (verified: exact; dry run / not yet verified rows:
    modelled), else from the record's emitted choices (modelled, every action issued with the first)."""
    if acts:
        acts = sorted(acts, key=lambda a: (a.get("seq") is None, a.get("seq") or 0))
        t0 = _f(acts[0].get("t_submit"))
        m.t_issue = t0
        for a in acts:
            ts = _f(a.get("t_submit"))
            tv = _f(a.get("verify_source_t"))
            if tv is None:
                tv = _f(a.get("t_verified"))
            t = ActionTiming(kind=str(a.get("kind") or ""), action=str(a.get("action") or a.get("kind") or ""),
                             early=bool(a.get("early")))
            if not a.get("dry_run") and tv is not None:
                t.t_effect, t.modelled = tv, False
                t.after_issue_ms = None if t0 is None else 1000.0 * (tv - t0)
            elif not a.get("dry_run") and a.get("ok") is False:
                t.unverified, t.modelled = True, False
            else:  # a dry run, or a row written before its verification: issue + the click-to-verified mean
                t.after_issue_ms = (0.0 if t0 is None or ts is None else 1000.0 * (ts - t0)) + c2v
                t.t_effect = None if ts is None else ts + c2v / 1000.0
            ti = _f(a.get("t_first_input"))
            if not a.get("dry_run") and ts is not None and ti is not None and t.kind != "CollectAt":
                t.submit_to_input_ms = 1000.0 * (ti - ts)
            m.timings.append(t)
        m.actions = [t.kind for t in m.timings]
        sends = [a for a in acts if a.get("kind") == "SendBloons" and not a.get("dry_run")]
        m.burst_n = len(sends)
        subs = [_f(a.get("t_submit")) for a in sends]
        if sends and all(s is not None for s in subs):
            ver = [_f(a.get("t_verified")) for a in sends]
            m.burst_ms = math.inf if any(v is None for v in ver) else \
                1000.0 * (max(ver) - min(subs))  # type: ignore[type-var,arg-type]
        return
    for c in _emitted(rec):
        for a in c.get("actions") or ():
            m.timings.append(ActionTiming(kind=str(a), action=str(c.get("key") or a), early=c.get("kind") == "reaction",
                                          choice=str(c.get("kind")), after_issue_ms=c2v))
    m.actions = [t.kind for t in m.timings]


def _one(row: dict[str, Any] | None, rec: Any, acts: list[dict[str, Any]], c2v: float) -> DecisionMetrics:
    st = (rec.state or {}) if rec is not None else {}
    rnd = row.get("round") if row is not None else None
    if rnd is None:
        rnd = st.get("round")
    tick = row.get("tick") if row is not None else st.get("tick")
    did = row.get("decision_id") if row is not None else (rec.ids or {}).get("decision_id")
    m = DecisionMetrics(seq=None if row is None else row.get("seq"), decision_id=did,
                        tick=None if tick is None else int(tick), round=None if rnd is None else int(rnd),
                        kind=None if row is None else row.get("kind"), record=rec, row=row)
    if row is not None:
        m.think_ms = _f(row.get("think_ms"))
        m.frame_age_ms = _f(row.get("frame_age_ms"))
        m.rush_event = bool(row.get("rush_event"))
        m.send_to_issue_ms = _f(row.get("send_to_action_ms"))
        m.send_t_source = _f(row.get("send_t_source"))
        m.send_tick = row.get("send_tick")
        m.issue_delay_ms = _f(row.get("issue_delay_ms"))
    m.thinks = _finished_thinks(row, rec)
    _timings(m, acts, rec, c2v)
    m.reaction = bool((row or {}).get("early")) or any(c.get("kind") == "reaction" for c in _emitted(rec)) \
        or any(t.early for t in m.timings)
    if m.timings:
        v = m.effect_ms(m.timings[0])
        m.send_to_effect_ms, m.effect_modelled = v, m.timings[0].modelled
    elif m.send_to_issue_ms is not None:  # actions issued, none known by kind (no record, no actuation row)
        m.send_to_effect_ms, m.effect_modelled = m.send_to_issue_ms + c2v, True
    if rec is not None:
        m.cash_violations, m.cash_unchecked = _cash_violations(rec)
    return m


def _origin_tick(qid: str) -> tuple[str, int] | None:
    """``event@t123`` -> ("event", 123)."""
    if "@" not in qid:
        return None
    role, _, rest = qid.partition("@")
    rest = rest[1:] if rest.startswith("t") else rest
    try:
        return role, int(rest)
    except ValueError:
        return None


def _event_fixes(ms: list[DecisionMetrics]) -> None:
    """Mark the ``event_fix`` decisions and their send -> verified times (module docstring)."""
    by_id: dict[str, list[DecisionMetrics]] = {}
    for m in ms:
        if m.decision_id is not None and m.seq is not None:
            by_id.setdefault(str(m.decision_id), []).append(m)
    for i, m in enumerate(ms):
        fixes = [c for c in _emitted(m.record) if c.get("kind") == "fix"]
        if not fixes or m.seq is None:
            continue
        fix_kinds = {str(a) for c in fixes for a in (c.get("actions") or ())}
        if any(t.choice is not None for t in m.timings):  # record timings: the fix choice's own actions
            sel = [t for t in m.timings if t.choice == "fix"]
        else:  # actuation rows: the non-reaction actions of the fix's classes
            sel = [t for t in m.timings if not t.early and (not fix_kinds or t.kind in fix_kinds)]
        has_origin = m.send_to_issue_ms is not None or m.send_t_source is not None
        if m.kind == "event" and has_origin:
            vals = [m.effect_ms(t) for t in sel]
            m.event_fix, m.fix_origin = True, m.decision_id
            if sel and all(v is not None for v in vals):
                m.fix_ms, m.fix_modelled = max(vals), any(t.modelled for t in sel)  # type: ignore[type-var]
            continue
        origin: DecisionMetrics | None = None
        for c in fixes:
            o = _origin_tick(str((c.get("gate") or {}).get("query_id") or ""))
            if o is None or o[0] not in _EVENT_QUERY_ROLES:
                continue
            cands = [x for x in by_id.get(f"t{o[1]}", ()) if x.kind == "event" and x.seq is not None
                     and x.seq < m.seq]
            if not cands:
                m.event_fix, m.fix_origin = True, f"t{o[1]}"  # selected, no origin row: a missing sample
                break
            label = str(c.get("key", ""))[len("fix:"):]
            held = any(h.get("reason") == "fix" and str(h.get("source")) == label
                       for x in ms[:i] if x.record is not None and x.tick is not None and x.tick >= o[1]
                       for h in ((x.record.choices or {}).get("holds") or ()))
            if not held:
                origin = cands[-1]
                m.event_fix, m.fix_origin = True, origin.decision_id
            break
        if origin is None or not sel:
            continue
        if any(t.unverified for t in sel):
            m.fix_ms, m.fix_modelled = math.inf, False
            continue
        if origin.send_t_source is not None and all(t.t_effect is not None for t in sel):
            m.fix_ms = 1000.0 * (max(t.t_effect for t in sel) - origin.send_t_source)  # type: ignore[type-var]
            m.fix_modelled = any(t.modelled for t in sel)
            continue
        # no absolute times: send frame -> this decision's frame from the ticks (60/s), + frame age + issue delay
        st = origin.send_tick if origin.send_tick is not None else origin.tick
        if st is None or m.tick is None or any(t.after_issue_ms is None for t in sel):
            continue
        m.fix_ms = (1000.0 * (m.tick - int(st)) / TICKS_PER_SECOND + (m.frame_age_ms or 0.0)
                    + (m.issue_delay_ms or 0.0) + max(t.after_issue_ms for t in sel))  # type: ignore[type-var]
        m.fix_modelled = True


def metrics(logs: Logs, *, click_to_verified_ms: float = CLICK_TO_VERIFIED_MS) -> list[DecisionMetrics]:
    """One :class:`DecisionMetrics` per latency row (file order), joined to its ``DecisionRecord`` by
    ``decision_id`` (records with the same id are taken in order; a row with ``decision_logged`` False takes none)
    and to its actuation rows by ``decision`` (= the row's ``seq``); then one per decision record no row joined
    (``seq`` None: the ``records`` windows still judge it)."""
    recs: dict[str, list[Any]] = {}
    for r in logs.decisions:
        recs.setdefault(str((r.ids or {}).get("decision_id")), []).append(r)
    acts: dict[int, list[dict[str, Any]]] = {}
    for a in logs.actuation:
        if a.get("decision") is not None:
            acts.setdefault(int(a["decision"]), []).append(a)
    out: list[DecisionMetrics] = []
    for row in logs.latency:
        rec = None
        if row.get("decision_logged") is not False:
            q = recs.get(str(row.get("decision_id")))
            if q:
                rec = q.pop(0)
        out.append(_one(row, rec, acts.get(int(row["seq"]), []) if row.get("seq") is not None else [],
                        click_to_verified_ms))
    for q in recs.values():
        for rec in q:
            out.append(_one(None, rec, [], click_to_verified_ms))
    _event_fixes(out)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the check
# ------------------------------------------------------------------------------------------------------------------
def _quantile(xs: Sequence[float], q: float) -> float | None:
    """Linear interpolation between the closest ranks (``live/loop.py`` ``_q``); inf stays inf."""
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * q
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    if math.isinf(s[hi]) or math.isinf(s[lo]):
        return s[hi] if k > lo else s[lo]
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass(slots=True)
class Sample:
    value: float
    decision_id: str | None
    modelled: bool = False


@dataclass(slots=True)
class WindowResult:
    id: str
    status: str  # ok | fail | n/a
    n: int
    budget: float
    p: float | None
    value: float | None  # the judged number: the percentile, or the count
    p50: float | None = None
    p95: float | None = None
    max: float | None = None
    modelled: bool = False
    unverified: int = 0
    missing: int = 0
    worst: list[tuple[str | None, float]] = field(default_factory=list)
    note: str = ""
    window: Window | None = field(default=None, repr=False)

    @property
    def ok(self) -> bool:
        return self.status != "fail"

    def to_json(self) -> dict[str, Any]:
        def j(x: float | None) -> float | str | None:
            if x is None:
                return None
            return "inf" if math.isinf(x) else round(float(x), 3)

        w = self.window
        return {"id": self.id, "status": self.status, "ok": self.ok, "n": self.n, "value": j(self.value),
                "budget": self.budget, "p": "count" if self.p is None else self.p, "p50": j(self.p50),
                "p95": j(self.p95), "max": j(self.max), "modelled": self.modelled, "unverified": self.unverified,
                "missing": self.missing, "worst": [[d, j(v)] for d, v in self.worst], "note": self.note,
                "rounds": list(w.rounds) if w is not None and w.rounds else None,
                "rows": w.rows if w is not None else None, "metric": w.metric if w is not None else None,
                "channel": w.channel if w is not None else None, "source": w.source if w is not None else ""}


@dataclass(slots=True)
class BudgetReport:
    windows: list[WindowResult]
    channel: str | None = None
    map_name: str | None = None
    inputs: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(w.ok for w in self.windows)

    @property
    def failed(self) -> list[str]:
        return [w.id for w in self.windows if w.status == "fail"]

    def window(self, wid: str) -> WindowResult:
        for w in self.windows:
            if w.id == wid:
                return w
        raise KeyError(wid)

    def to_json(self) -> dict[str, Any]:
        return {"version": 1, "ok": self.ok, "failed": self.failed, "channel": self.channel, "map": self.map_name,
                "inputs": self.inputs, "windows": [w.to_json() for w in self.windows]}

    def markdown(self) -> str:
        def f(x: float | None) -> str:
            if x is None:
                return "-"
            if math.isinf(x):
                return "inf"
            return f"{x:.1f}" if abs(x - round(x)) > 1e-9 else f"{int(round(x))}"

        head = (f"Live budgets ({'OK' if self.ok else 'FAIL: ' + ', '.join(self.failed)}; channel "
                f"{self.channel or 'not given'}{'; map ' + self.map_name if self.map_name else ''})")
        lines = [head, "",
                 "| window | rounds | rows | metric | n | p50 | p95 | max | judged | budget | status | worst |",
                 "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in self.windows:
            w = r.window
            rounds = "all" if w is None or w.rounds is None else f"{w.rounds[0]}-{w.rounds[1]}"
            judged = ("count " if r.p is None else f"p{f(r.p)} ") + f(r.value)
            status = r.status + (" (modelled)" if r.modelled else "") + (f" {r.unverified} unverified"
                                                                          if r.unverified else "")
            worst = ", ".join(f"{d}={f(v)}" for d, v in r.worst) or "-"
            lines.append(f"| {r.id} | {rounds} | {w.rows if w else ''} | {w.metric if w else ''} | {r.n} | "
                         f"{f(r.p50)} | {f(r.p95)} | {f(r.max)} | {judged} | {f(r.budget)} | {status} | {worst} |")
        notes = [f"* {r.id}: {r.note}" for r in self.windows if r.note]
        if notes:
            lines += ["", *notes]
        return "\n".join(lines)


def _in_rounds(m: DecisionMetrics, w: Window) -> bool:
    if w.rounds is None:
        return True
    return m.round is not None and w.rounds[0] <= m.round <= w.rounds[1]


def _samples(w: Window, ms: Sequence[DecisionMetrics]) -> tuple[list[Sample], int]:
    """(samples, selected rows without a value) of a window."""
    out: list[Sample] = []
    missing = 0
    sel, arg = w.selector, w.arg
    for m in ms:
        if not _in_rounds(m, w):
            continue
        if sel == "records":
            if m.record is None or m.cash_violations is None:
                continue
            out.append(Sample(float(m.cash_violations), m.decision_id))
            continue
        if m.seq is None:
            continue
        if sel == "all":
            v = m.think_ms if w.metric == "think_ms" else m.frame_age_ms
            if v is not None:
                out.append(Sample(v, m.decision_id))
            continue
        if sel == "actuation":
            for t in m.timings:
                if t.submit_to_input_ms is not None:
                    out.append(Sample(float(t.submit_to_input_ms), m.decision_id))
            continue
        if sel == "bursts":
            if m.burst_n >= int(arg or 10) and m.burst_ms is not None:
                out.append(Sample(float(m.burst_ms), m.decision_id))
            continue
        if sel in ("periodic_thinks", "event_thinks"):
            want_event = sel == "event_thinks"
            for _q, kind, lt in m.thinks:
                if (kind in EVENT_THINK_KINDS) == want_event:
                    out.append(Sample(float(lt), m.decision_id))
            continue
        v: float | None = None
        mod = False
        if sel == "rush_with_reaction":
            if not (m.rush_event and m.reaction):
                continue
            if w.metric == "send_to_effect_ms":
                v, mod = m.send_to_effect_ms, m.effect_modelled
            else:
                v, mod = m.send_to_verified_ms(early=True if any(t.early for t in m.timings) else None)
        elif sel == "reaction_sell_upgrade":
            early = [t for t in m.timings if t.early]
            kinds = {t.kind for t in early}
            if not {"SellTower", "UpgradeTower"} <= kinds:
                continue
            if w.metric == "send_to_effect_ms":
                v, mod = m.send_to_effect_ms, m.effect_modelled
            else:
                v, mod = m.send_to_verified_ms(early=True)
        elif sel == "event_fix":
            if not m.event_fix:
                continue
            v, mod = m.fix_ms, m.fix_modelled
        elif sel == "event_power":
            if m.kind != "event":
                continue
            named = [t for t in m.timings if arg and arg in t.action]
            if not named:
                if not _record_power(m.record, str(arg)):
                    continue
                named = [t for t in m.timings if t.kind == "ActivatePower" and t.early] or m.timings
            if not named:
                missing += 1
                continue
            if w.metric == "send_to_effect_ms":
                vals = [m.effect_ms(t) for t in named]
                v = None if any(x is None for x in vals) else min(vals)  # type: ignore[type-var]
            else:
                vals = [m.effect_ms(t) for t in named]
                v = None if any(x is None for x in vals) else max(vals)  # type: ignore[type-var]
            mod = any(t.modelled for t in named)
        if v is None:
            missing += 1
        else:
            out.append(Sample(float(v), m.decision_id, mod))
    return out, missing


def check(ms: Sequence[DecisionMetrics], budgets: Budgets | None = None, *, channel: str | None = None,
          map_name: str | None = None, inputs: dict[str, Any] | None = None) -> BudgetReport:
    """Judge every window of ``budgets`` (the package's by default) over ``ms``: per window n, p50, p95, max, the
    judged value (the window's percentile, or the count), ``ok`` / ``fail`` / ``n/a`` (fewer than ``min_n``
    samples, or a window of another delivery ``channel`` than the log's), the modelled flag and the five worst
    decision ids."""
    b = budgets or load_budgets()
    res: list[WindowResult] = []
    for w in b.windows:
        r = WindowResult(id=w.id, status="n/a", n=0, budget=w.max, p=w.p, value=None, window=w)
        if w.channel is not None and channel != w.channel:
            r.note = f"{w.channel} channel only (log channel: {channel or 'not given'})"
            res.append(r)
            continue
        samples, missing = _samples(w, ms)
        vals = [s.value for s in samples]
        r.n, r.missing = len(samples), missing
        r.modelled = any(s.modelled for s in samples)
        r.unverified = sum(1 for v in vals if math.isinf(v))
        if vals:
            r.p50, r.p95, r.max = _quantile(vals, 0.5), _quantile(vals, 0.95), max(vals)
            worst = sorted(samples, key=lambda s: -s.value)
            if w.count:
                worst = [s for s in worst if s.value > 0]
            r.worst = [(s.decision_id, s.value) for s in worst[:5]]
        if missing:
            r.note = f"{missing} selected decision(s) without a value (no send origin or no matching action)"
        if r.n < max(1, w.min_n):
            r.note = (r.note + "; " if r.note else "") + f"n {r.n} < min_n {w.min_n}"
            res.append(r)
            continue
        r.value = sum(vals) if w.count else _quantile(vals, w.p / 100.0)  # type: ignore[operator]
        r.status = "fail" if r.value is not None and r.value > w.max + 1e-9 else "ok"
        res.append(r)
    return BudgetReport(windows=res, channel=channel, map_name=map_name, inputs=dict(inputs or {}))


def check_logs(latency_path: str | Path, decisions_path: str | Path | None = None,
               actuation_path: str | Path | None = None, *, budgets: Budgets | None = None,
               channel: str | None = None, map_name: str | None = None) -> BudgetReport:
    """:func:`read_logs` -> :func:`metrics` -> :func:`check` (the CLI's path)."""
    b = budgets or load_budgets()
    logs = read_logs(latency_path, decisions_path, actuation_path)
    ms = metrics(logs, click_to_verified_ms=b.click_to_verified_ms)
    if map_name is None and logs.header is not None:
        map_name = ((logs.header.get("match") or {}).get("map"))
    inputs = {**logs.paths, "budgets": b.path, "latency_rows": len(logs.latency), "records": len(logs.decisions),
              "joined": sum(1 for m in ms if m.seq is not None and m.record is not None),
              "unjoined_records": sum(1 for m in ms if m.seq is None), "actuation_rows": len(logs.actuation)}
    return check(ms, b, channel=channel, map_name=map_name, inputs=inputs)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.live.budgets",
                                 description="the UNBEATABLE 2.1 live budgets over the loop's logs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="judge every window; exit 1 when one fails")
    c.add_argument("--latency", required=True, help="latency log (JSON lines, .gz ok)")
    c.add_argument("--decisions", default=None, help="decision log (declog JSON lines, .gz ok)")
    c.add_argument("--actuation", default=None, help="actuation log (JSON lines, .gz ok)")
    c.add_argument("--channel", choices=("ring", "file"), default=None, help="the feed's delivery channel")
    c.add_argument("--budgets", default=None, help="budgets file (default: bloonsim/live/budgets.json)")
    c.add_argument("--map", default=None, help="map name for the report (default: the decision log's)")
    c.add_argument("--out", default=None, help="write the report JSON here")
    a = ap.parse_args(argv)
    b = load_budgets(a.budgets)
    rep = check_logs(a.latency, a.decisions, a.actuation, budgets=b, channel=a.channel, map_name=a.map)
    if a.out:
        Path(a.out).write_text(json.dumps(rep.to_json(), indent=1) + "\n", encoding="utf-8")
    print(rep.markdown())
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
