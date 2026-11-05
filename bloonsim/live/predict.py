"""The E5 prediction diff (branch ``live-predict``; docs/live/G3_PLAN_2026-10-21.md §3.6): the bot's predicted outcome
of every judged decision against what the recorded match did.

    python -m bloonsim.live.predict TRACE --decisions D.jsonl[.gz] [--guest G.btrace] --out R.json [--md R.md]
                                    [--player N] [--pad-s 2.0] [--min-rush-rbe 0] [--tol 0]

The trace is read with :mod:`bloonsim.trace` (read-only: :class:`~bloonsim.trace.reader.Trace` for the frames,
:func:`bloonsim.trace.inputs.derive_actions` for both players' actual actions and the opponent's actual sends); the
decision log with :mod:`bloonsim.decision.declog`. Nothing is simulated: every predicted number is read from the log,
every recorded number from the frames.

**Ticks.** A log tick is an engine state tick (``Observation.tick``, ``RushPlan.tick0``, a fork's start); the state at
engine tick ``t`` is the trace frame ``t - 1`` (``bloonsim.trace.format``: a frame is the state at the end of its
tick). A fork that starts at ``tick0`` and runs ``ticks`` ticks covers frames ``tick0 - 1`` .. ``tick0 + ticks - 1``.
A derived action's tick is the frame its effect is first seen in (= the engine tick it applied at); an opponent send's
tick is the frame its wave first appears in our sent queue.

Row kinds (§3.6 table):

* ``field`` (field verdict): every :class:`~bloonsim.decision.declog.ForkRecord` with role ``event`` whose plan has
  spacing ``seen`` (the rush on the field, ``SearchPlayer._field_plan``). Predicted ``answer.lives_lost`` over the
  fork's window; recorded: our lives (local slot, exact) at the window's first frame minus at its last. Flags
  (``contaminated``): ``opponent_wave`` (an opponent wave the fork did not have put its first bloon on our track
  before the fork end: the belief keeps only the sends a player sees, the waves whose first bloon is out at the fork
  point, so a wave still queued or in flight then counts as well as one sent later), ``our_actions`` (our actions in
  the window that can change our lives, eco towers left out, differ by action kind from the reactions the fork
  fired), ``beyond_trace`` (the window ends after the last frame of a match that goes on).
* ``kill`` (kill sent): every ``send_plan`` option whose end row says ``issued``; predicted: the gate fork's
  ``lives_taken`` (the kill or curve fork of the gate's query on that plan); recorded: the opponent's lives (mirror
  lives = network event 9) over the fork's window, its end moved by the order's delay (first actual send of the plan's
  first variant minus the plan's first purchase tick, when positive). The opponent's actual reactions in the window
  (placements, upgrades, sells, targeting, powers, abilities, from their field's frames) are listed in the row.
  [T1] The row also carries the gate fork's plan as logged (``gate_plan``), its ``attacker_cash`` and per-set
  verdicts (``gate_reactions``): ``tools/kill_truth.py`` re-forks it on the trace position, frozen and with the
  opponent's recorded inputs replayed.
* ``threat`` (threat checked): the opponent's actual rushes (their sends grouped by gaps of at most ``pad_s``, at least
  ``min_rush_rbe`` RBE) each matched to the latest periodic threat fork (role ``threat``, not the baseline) that was
  forked at or before the rush and whose plan has the rush's variant counts (bloonset + camo / regrow and count) with
  every actual send inside the plan's purchase window (moved by the fork's start offset) +- ``pad_s``; among that
  query's forks the armed reaction set's, else the no-reaction one; predicted that fork's ``lives_lost``, recorded our
  lives over its window (end moved by the rush's delay). The same contamination flags as ``field``. ``coverage`` =
  matched rushes / rushes; unmatched rushes are listed.
* ``belief``: ``state.them.cash_est`` (lo, hi, cash) of the decision records against the opponent's actual cash.
  Sources, first available: ``guest`` (``--guest``: the opponent account's own recording read in client mode, its
  authoritative local cash at the same engine tick, both recordings aligned on round 1); ``nettick`` (v6 ``nettick``
  records of the mirror slot, ``Frame.netticks``: exact at each arrival, paired with the last decision made before
  it); ``export`` (a bloonsim export, header ``match.source
  == "bloonsim"``: the opponent's field is the engine's own, exact on every frame). A v5 recording without a guest
  trace has no exact source: no belief rows (noted). Containment = rows with ``lo <= truth <= hi``; the signed error is
  ``cash - truth``.

A row is *clean* when it has no flag; a clean row whose ``|predicted - recorded| > tol`` is a *misprediction*
(:attr:`PredictReport.mispredicted`). Belief rows are judged by containment instead (``contained``).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Sequence

#: row kinds in report order
KINDS = ("field", "kill", "threat", "belief")
#: our / the opponent's action kinds that can change a field's lives (the rest: sends, cursor, collection, bank,
#: mirror sync inputs)
FIELD_ACTIONS = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "ActivatePower", "UseAbility",
                           "SetAimPoint", "TowerCommand"})
#: towers whose placement / upgrade / sale never changes lives (``decision.reactions.ECO_TOWERS``)
ECO_TOWERS = ("BananaFarm", "MonkeyBank")
TICKS_PER_S = 60.0


class GuestModeUnavailable(RuntimeError):
    """``--guest`` needs the client mode (``bloonsim.match.client``, branch ``sim-p-audit``), missing from this
    checkout."""


def guest_mode_available() -> bool:
    """Whether the client mode module ``bloonsim.match.client`` is on this checkout."""
    try:
        return importlib.util.find_spec("bloonsim.match.client") is not None
    except (ImportError, ValueError):
        return False


def require_guest_mode() -> None:
    if not guest_mode_available():
        raise GuestModeUnavailable(
            "--guest needs the client mode of branch sim-p-audit (bloonsim.match.client), missing from this checkout; "
            "run without --guest (belief rows then come from v6 nettick records or a bloonsim export only)")


def client_slot(tr: Any) -> int | None:
    """The recording player's own slot when ``tr`` is one client's view of an online match (the other slot a mirror):
    ``bloonsim.trace.diff.client_local_slot``, the rule the diff uses to run a trace in client mode."""
    from bloonsim.trace.diff import client_local_slot

    return client_local_slot(tr)


# ------------------------------------------------------------------------------------------------------------------
# rows and the report
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class PredictRow:
    """One prediction against its recorded outcome. Ticks are engine ticks (``window`` = [start, end) of the
    compared span; the frames read are ``start - 1`` and ``end - 1``)."""

    kind: str
    decision_id: str | None
    query_id: str | None = None
    fork_id: int | None = None
    plan: str | None = None
    window: tuple[int, int] | None = None
    predicted: float | None = None
    recorded: float | None = None
    flags: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def error(self) -> float | None:
        """``predicted - recorded`` (None when either side is missing)."""
        if self.predicted is None or self.recorded is None:
            return None
        return float(self.predicted) - float(self.recorded)

    @property
    def clean(self) -> bool:
        return not self.flags

    def key(self) -> str:
        """A stable id of the row: kind, decision, fork (or plan / tick)."""
        tail = f"#{self.fork_id}" if self.fork_id is not None else (f" {self.plan}" if self.plan else "")
        w = f" @{self.window[0]}" if self.window is not None and self.fork_id is None else ""
        return f"{self.kind} {self.decision_id}{tail}{w}"

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key(), "kind": self.kind, "decision_id": self.decision_id, "query_id": self.query_id,
                "fork_id": self.fork_id, "plan": self.plan, "window": list(self.window) if self.window else None,
                "predicted": self.predicted, "recorded": self.recorded, "error": self.error,
                "clean": self.clean, "flags": list(self.flags), "detail": self.detail}


@dataclass
class PredictReport:
    """Every row plus the per-kind summary (:meth:`summary`), the threat coverage, the belief containment and the
    versions of the decision log."""

    rows: list[PredictRow]
    trace: str
    decisions: str
    me: int
    tol: float = 0.0
    coverage: dict[str, Any] = field(default_factory=dict)
    belief_source: str | None = None
    versions: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def of(self, kind: str) -> list[PredictRow]:
        return [r for r in self.rows if r.kind == kind]

    @property
    def mispredicted(self) -> list[PredictRow]:
        """Clean field / kill / threat rows whose ``|error| > tol``."""
        return [r for r in self.rows if r.kind != "belief" and r.clean and r.error is not None
                and abs(r.error) > self.tol]

    @property
    def containment(self) -> float | None:
        b = [r for r in self.of("belief") if "contained" in r.detail]
        return sum(1 for r in b if r.detail["contained"]) / len(b) if b else None

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k in KINDS:
            rows = self.of(k)
            errs = [r.error for r in rows if r.error is not None]
            clean = [r.error for r in rows if r.clean and r.error is not None]
            s: dict[str, Any] = {"rows": len(rows), "clean": sum(1 for r in rows if r.clean),
                                 "flagged": sum(1 for r in rows if not r.clean),
                                 "mae": _mean([abs(e) for e in clean]), "mae_all": _mean([abs(e) for e in errs]),
                                 "mean_signed": _mean(clean)}
            if k == "belief":
                s["contained"] = sum(1 for r in rows if r.detail.get("contained"))
                s["containment"] = self.containment
                s["mean_signed"] = _mean(errs)
                s["mae"] = _mean([abs(e) for e in errs])
            else:
                s["mispredicted"] = sum(1 for r in self.mispredicted if r.kind == k)
            flags = Counter(f for r in rows for f in r.flags)
            s["flags"] = dict(sorted(flags.items()))
            out[k] = s
        return out

    def worst(self, n: int = 10, *, belief: bool = False) -> list[PredictRow]:
        """The ``n`` lives rows (field / kill / threat; ``belief``: the belief rows, in cash) with the largest
        ``|error|``, clean rows first, then flagged ones."""
        rows = [r for r in self.rows if (r.kind == "belief") == belief and r.error is not None and r.error != 0]
        rows.sort(key=lambda r: (not r.clean, -abs(r.error or 0.0), r.key()))
        return rows[:n]

    def to_json(self) -> dict[str, Any]:
        return {"format": "bloonsim-predict-diff", "version": 1, "trace": self.trace, "decisions": self.decisions,
                "me": self.me, "tol": self.tol, "versions": self.versions, "belief_source": self.belief_source,
                "summary": self.summary(), "coverage": self.coverage,
                "mispredicted": [r.key() for r in self.mispredicted],
                "worst": [r.to_dict() for r in self.worst()],
                "worst_belief": [r.to_dict() for r in self.worst(belief=True)], "notes": list(self.notes),
                "rows": [r.to_dict() for r in self.rows]}

    def markdown(self) -> str:
        s = self.summary()
        L = [f"# Prediction diff: {Path(self.trace).name}", "",
             f"Decision log `{Path(self.decisions).name}`; our slot {self.me}; misprediction tolerance {self.tol:g}.",
             ""]
        v = self.versions or {}
        if v:
            L.append("Log versions: " + ", ".join(f"{k} `{v[k]}`" for k in ("behaviour_hash", "compute_hash",
                                                                          "opponent_model_hash", "decider_hash",
                                                                          "code_commit", "schema") if k in v))
            L.append("")
        L += ["| kind | rows | clean | flagged | mispredicted | MAE (clean) | MAE (all) | mean signed |",
              "|---|---|---|---|---|---|---|---|"]
        for k in KINDS:
            x = s[k]
            mis = x.get("mispredicted", "-")
            L.append(f"| {k} | {x['rows']} | {x['clean']} | {x['flagged']} | {mis} | {_fmt(x['mae'])} | "
                     f"{_fmt(x['mae_all'])} | {_fmt(x['mean_signed'])} |")
        L.append("")
        b = s["belief"]
        L.append(f"Belief ({self.belief_source or 'no exact source'}): containment "
                 f"{b['contained']} / {b['rows']}" + (f" = {b['containment']:.3f}" if b["containment"] is not None
                                                      else "") + f", mean signed error {_fmt(b['mean_signed'])}.")
        cov = self.coverage or {}
        if cov:
            L.append(f"Threat coverage: {cov.get('matched', 0)} of {cov.get('rushes', 0)} opponent rushes matched by a "
                     f"periodic threat fork" + (f" = {cov['coverage']:.3f}" if cov.get("coverage") is not None
                                                else "") + ".")
            for u in cov.get("unmatched", []):
                L.append(f"* unmatched rush at frame {u['first']}: {u['composition']}")
        flags = {f for k in KINDS for f in s[k]["flags"]}
        if flags:
            L.append("Flags: " + ", ".join(f"{f} {sum(s[k]['flags'].get(f, 0) for k in KINDS)}" for f in sorted(flags))
                     + " (a flagged row is not a misprediction).")
        L.append("")
        mis = self.mispredicted
        L.append(f"## Mispredictions ({len(mis)})")
        L.append("")
        L += _row_table(mis) if mis else ["none"]
        L.append("")
        L.append("## Worst rows (lives)")
        L.append("")
        w = self.worst()
        L += _row_table(w) if w else ["none"]
        L.append("")
        L.append("## Worst rows (belief, cash)")
        L.append("")
        w = self.worst(belief=True)
        L += _row_table(w) if w else ["none"]
        if self.notes:
            L += ["", "## Notes", ""] + [f"* {n}" for n in self.notes]
        return "\n".join(L) + "\n"


def _row_table(rows: Sequence[PredictRow]) -> list[str]:
    out = ["| row | query | plan | window | predicted | recorded | error | flags |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        w = f"{r.window[0]}-{r.window[1]}" if r.window else ""
        out.append(f"| {_cell(r.key())} | {_cell(r.query_id)} | {_cell(r.plan)} | {w} | {_fmt(r.predicted)} | "
                   f"{_fmt(r.recorded)} | {_fmt(r.error)} | {','.join(r.flags)} |")
    return out


def _cell(x: Any) -> str:
    """A markdown table cell: plan keys carry "|" (``4xBlackSpaced1|allout``)."""
    return "" if x is None else str(x).replace("|", "\\|")


def _mean(xs: Sequence[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _fmt(x: Any) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.2f}" if not x.is_integer() else f"{int(x)}"
    return str(x)


# ------------------------------------------------------------------------------------------------------------------
# the recorded side
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class _Wave:
    """One sent wave seen in a field's queue: the frame it arrived in, the frame its first bloon spawned in (its
    remaining count below the send's quantity, or the frame it left the queue; None: still queued at the end), its
    variant key (bloonset + "+c" / "+r") and the send's quantity."""

    slot: int
    arrived: int
    variant: str
    spawned: int | None = None
    quantity: int | None = None


class Recorded:
    """What the trace says happened: per slot and frame tick the lives and cash, the sent waves of each field, the
    derived actions of both players and the v6 ``nettick`` records (read with ``getattr``: frames of a v5 trace have
    none)."""

    def __init__(self, path: str | Path, gd: Any, *, me: int | None = None) -> None:
        from bloonsim.trace.inputs import _find_send, derive_actions
        from bloonsim.trace.reader import Trace
        from bloonsim.trace.view import Names, bloon_name

        self.path = Path(path)
        tr = Trace.open(path)
        self.trace = tr
        self.header = tr.header
        mrec = tr.match or {}
        hm = tr.header.get("match") or {}
        self.local_slot = int(mrec.get("local_slot", hm.get("local_slot", 0)) or 0)
        self.me = self.local_slot if me is None else int(me)
        self.opp = 1 - self.me
        self.source = str(hm.get("source") or "")
        self.spectating = bool(mrec.get("spectating") or hm.get("spectating"))
        self.lives: list[dict[int, int]] = [{}, {}]
        self.cash: list[dict[int, float]] = [{}, {}]
        self.over: list[dict[int, bool]] = [{}, {}]
        self.netticks: list[dict[str, Any]] = []
        self.waves: list[_Wave] = []
        live: list[dict[Any, _Wave]] = [{}, {}]  # the waves in each field's queue, by identity
        type_flags: list[dict[int, int]] = [{}, {}]  # tower id -> type flag (first seen)
        for fr in tr.frames():
            s = fr.slot
            if s not in (0, 1):
                continue
            t = int(fr.tick)
            if fr.player is not None:
                self.lives[s][t] = int(fr.player["lives"])
                self.cash[s][t] = float(fr.player["cash"])
            self.over[s][t] = bool(fr.frame.get("over1"))
            for tw in fr.towers:
                type_flags[s].setdefault(int(tw["id"]), int(tw["type"]))
            for nt in fr.netticks:  # v6 nettick records (an empty list before v6)
                self.netticks.append({**nt, "frame_tick": t})
            seen: set[Any] = set()
            for w in fr.waves:
                if w.get("queue", 0) != 0:
                    continue
                wkey = ("id", w["id"]) if w.get("id") else ("ptr", w.get("ptr"))
                seen.add(wkey)
                wv = live[s].get(wkey)
                if wv is None:
                    send = _find_send(gd, bloon_name(w["bloon_type"]), w["count"], w["raw_interval"])
                    variant = send + ("+c" if w.get("camo") else "") + ("+r" if w.get("regen") else "")
                    try:
                        qty = int(gd.send(send).quantity)
                    except Exception:  # noqa: BLE001 - an unknown bloonset ("?..."): the first count stands
                        qty = int(w["count"])
                    wv = _Wave(slot=s, arrived=t, variant=variant, quantity=qty)
                    live[s][wkey] = wv
                    self.waves.append(wv)
                if wv.spawned is None and int(w["count"]) < int(wv.quantity or 0):
                    wv.spawned = t
            for wkey in [k for k in live[s] if k not in seen]:
                wv = live[s].pop(wkey)
                if wv.spawned is None:
                    wv.spawned = t  # left the queue: its bloons are all out
        self.last = [max(d) if d else -1 for d in self.lives]
        names = Names.of_trace(tr)
        #: tower id -> TypeName per slot. The fork's reactions name engine tower ids: equal to the trace's ids only in
        #: a bloonsim export (the live importer maps the game's ids to its own), so only an export resolves them
        self.tower_types: list[dict[int, str]] = [{i: names.tower(f) for i, f in d.items()} for d in type_flags]
        self.ids_are_engine_ids = self.source == "bloonsim"
        # [client] an online player's recording (the other slot a mirror) is derived in client mode, as the diff does
        self.client_slot = None if self.spectating else client_slot(tr)
        from bloonsim.unknowns import UnknownsConfig

        self.host_slot = int(UnknownsConfig().host_slot)
        acts, self.action_notes = derive_actions(
            tr.frames(), lambda: Names.of_trace(tr), gd, tick_offset=0, send_latency_ticks=0, xform=None,
            classes=lambda: tr.classes, local_slot=self.local_slot, spectator=self.spectating,
            client=self.client_slot is not None, host_slot=self.host_slot)
        self.actions = acts
        # the tower type of each placement ordinal per player (UpgradeTower / SellTower refer to placements)
        self._placed: list[list[str]] = [[], []]
        self._kinds: list[list[tuple[int, str, str, str | None]]] = [[], []]  # (tick, kind, repr, tower type)
        from bloonsim.trace.inputs import ref_ordinal

        for ta in acts:
            a = ta.action
            kind = type(a).__name__
            p = int(ta.player)
            if p not in (0, 1):
                continue
            tower = None
            if kind == "PlaceTower":
                tower = str(a.tower)
                self._placed[p].append(tower)
            else:
                tid = getattr(a, "tower_id", None)
                k = ref_ordinal(tid) if isinstance(tid, int) else None
                if k is not None and k < len(self._placed[p]):
                    tower = self._placed[p][k]
            self._kinds[p].append((int(ta.tick), kind, repr(a), tower))
        #: (tick = the frame the wave first appears in the receiver's queue, sender, SendBloons)
        self.sends = [(int(ta.tick), int(ta.player), ta.action) for ta in acts
                      if type(ta.action).__name__ == "SendBloons"]

    # ---- reads ----
    def value(self, table: list[dict[int, Any]], slot: int, frame: int) -> Any:
        """The slot's value at ``frame`` (the latest frame at or before it: a subsampled trace); None before the
        first frame or after the last one unless the match ended there."""
        d = table[slot]
        if not d:
            return None
        if frame in d:
            return d[frame]
        if frame > self.last[slot]:
            last = self.last[slot]
            return d[last] if self.over[slot].get(last) else None
        prev = [t for t in d if t <= frame]
        return d[max(prev)] if prev else None

    def lives_drop(self, slot: int, start: int, end: int) -> int | None:
        """Lives the slot lost over engine ticks [start, end): frame ``start - 1`` minus frame ``end - 1``."""
        a = self.value(self.lives, slot, start - 1)
        b = self.value(self.lives, slot, end - 1)
        if a is None or b is None:
            return None
        return int(a) - int(b)

    def death_tick(self, slot: int, start: int, end: int) -> int | None:
        """The engine tick of the slot's death in [start, end) (the first frame with 0 lives, + 1)."""
        for t in sorted(k for k in self.lives[slot] if start - 1 <= k <= end - 1):
            if self.lives[slot][t] <= 0:
                return t + 1
        return None

    def field_actions(self, player: int, start: int, end: int) -> list[tuple[int, str, str, str | None]]:
        """The player's actions in engine ticks [start, end) that can change their field's lives
        (:data:`FIELD_ACTIONS`, eco towers left out)."""
        return [x for x in self._kinds[player] if start <= x[0] < end and x[1] in FIELD_ACTIONS
                and x[3] not in ECO_TOWERS]

    def new_waves(self, slot: int, start: int, end: int, exclude: Iterable[_Wave] = ()) -> list[_Wave]:
        """Waves of ``slot``'s queue the fork did not have and that put their first bloon on the track inside the
        window: first spawn in frames ``start`` .. ``end - 1``. The fork's belief keeps of the sends against us only
        what a player sees (``belief.belief_from_match`` with the queue hidden, the default): the waves whose first
        bloon is out at the fork point; a wave still queued (or in flight) then is not in the fork."""
        ex = {id(w) for w in exclude}
        return [w for w in self.waves if w.slot == slot and id(w) not in ex and w.spawned is not None
                and start <= w.spawned <= end - 1]


# ------------------------------------------------------------------------------------------------------------------
# the diff
# ------------------------------------------------------------------------------------------------------------------

def _qtick(qid: Any) -> tuple[str, int | None]:
    """``"kill@t1234"`` / ``"kill@1234"`` -> ("kill", 1234)."""
    s = str(qid or "")
    role, _, t = s.partition("@")
    t = t[1:] if t.startswith("t") else t
    return role, int(t) if t.lstrip("-").isdigit() else None


def _fork_window(f: Any) -> tuple[int, int] | None:
    pl = (f.question or {}).get("plan") or {}
    t0 = pl.get("tick0")
    if t0 is None:
        t0 = (f.context or {}).get("tick")
    n = (f.answer or {}).get("ticks")
    if t0 is None or n is None:
        return None
    return int(t0), int(t0) + int(n)


def _kind_of(rep: str) -> str:
    return str(rep).split("(", 1)[0].strip()


_TOWER_ID = re.compile(r"\btower_id=(-?\d+)")


def _fork_reaction_kinds(f: Any, rec: Recorded, slot: int) -> Counter:
    """The fork's reactions (``answer.reactions``: [tick, repr]) that can change lives, by kind, eco-tower actions
    left out as on our side: a placement names its tower; an upgrade / sale names an engine tower id, resolved to its
    type only in a bloonsim export (:attr:`Recorded.ids_are_engine_ids`; live it counts, so a fork's eco sale flags
    the row)."""
    out: Counter = Counter()
    for x in (f.answer or {}).get("reactions") or ():
        rep = str(x[1] if isinstance(x, (list, tuple)) and len(x) > 1 else x)
        kind = _kind_of(rep)
        if kind not in FIELD_ACTIONS:
            continue
        if any(f"'{e}'" in rep for e in ECO_TOWERS):
            continue
        m = _TOWER_ID.search(rep)
        if m is not None and rec.ids_are_engine_ids and rec.tower_types[slot].get(int(m.group(1))) in ECO_TOWERS:
            continue
        out[kind] += 1
    return out


def _contamination(rec: Recorded, f: Any, window: tuple[int, int], *, exclude: Iterable[_Wave] = ()) \
        -> tuple[list[str], dict[str, Any]]:
    """The field / threat rows' flags: other opponent waves on our track, our actions vs the fork's reactions, a
    window beyond the trace."""
    start, end = window
    flags: list[str] = []
    detail: dict[str, Any] = {}
    nw = rec.new_waves(rec.me, start, end, exclude)
    if nw:
        flags.append("opponent_wave")
        detail["other_waves"] = [[w.arrived, w.spawned, w.variant] for w in nw]
    ours = rec.field_actions(rec.me, start, end)
    mine = Counter(k for _t, k, _r, _tw in ours)
    fork = _fork_reaction_kinds(f, rec, rec.me)
    detail["our_actions"] = [[t, r] for t, _k, r, _tw in ours]
    detail["fork_reactions"] = [list(x) if isinstance(x, (list, tuple)) else x
                                for x in (f.answer or {}).get("reactions") or ()]
    if mine != fork:
        flags.append("our_actions")
    if end - 1 > rec.last[rec.me] and not rec.over[rec.me].get(rec.last[rec.me]):
        flags.append("beyond_trace")
    return flags, detail


def _field_rows(rec: Recorded, forks: Sequence[Any]) -> list[PredictRow]:
    rows = []
    for f in forks:
        pl = (f.question or {}).get("plan") or {}
        if (f.ids or {}).get("role") != "event" or pl.get("spacing") != "seen":
            continue
        w = _fork_window(f)
        row = PredictRow(kind="field", decision_id=(f.ids or {}).get("decision_id"),
                         query_id=(f.ids or {}).get("query_id"), fork_id=(f.ids or {}).get("fork_id"),
                         plan=pl.get("key"), window=w, predicted=(f.answer or {}).get("lives_lost"))
        row.detail["verdict"] = (f.answer or {}).get("verdict")
        row.detail["set"] = (f.question or {}).get("reaction_set")
        if w is None:
            row.flags.append("no_window")
        else:
            row.recorded = rec.lives_drop(rec.me, *w)
            flags, det = _contamination(rec, f, w)
            row.flags += flags
            row.detail.update(det)
        rows.append(row)
    return rows


def _composition(pl: dict[str, Any]) -> Counter:
    return Counter({str(k): int(n) for k, n in (pl.get("composition") or ())})


def _first_variant(pl: dict[str, Any]) -> str | None:
    comp = pl.get("composition") or ()
    return str(comp[0][0]) if comp else None


def _variant(a: Any) -> str:
    return str(a.bloonset) + ("+c" if getattr(a, "camo", False) else "") + ("+r" if getattr(a, "regrow", False) else "")


def _kill_rows(rec: Recorded, decisions: Sequence[Any], forks: Sequence[Any]) -> list[PredictRow]:
    by_query: dict[tuple[str, int | None], list[Any]] = {}
    for f in forks:
        if (f.ids or {}).get("role") in ("kill", "curve"):
            by_query.setdefault(_qtick((f.ids or {}).get("query_id")), []).append(f)
    starts: dict[str, dict[str, Any]] = {}
    rows = []
    for d in decisions:
        for o in d.options or ():
            if o.get("kind") != "send_plan":
                continue
            key = str(o.get("key") or "")
            if o.get("event") == "start":
                starts[key] = o
                continue
            if o.get("event") != "end" or not str(o.get("outcome") or "").startswith("issued"):
                continue
            start = starts.get(key) or {}
            gate = o.get("gate") or start.get("gate") or {}
            plan_key = key.split(":", 1)[1] if key.startswith("send:") else key
            q = _qtick(gate.get("query_id"))
            cand = [f for f in by_query.get(q, []) if ((f.question or {}).get("plan") or {}).get("key") == plan_key]
            row = PredictRow(kind="kill", decision_id=(d.ids or {}).get("decision_id"), query_id=gate.get("query_id"),
                             plan=plan_key)
            row.detail["order_start"] = start.get("tick")
            row.detail["order_end"] = o.get("tick")
            if not cand:
                row.flags.append("no_gate_fork")
                rows.append(row)
                continue
            f = cand[0]
            row.fork_id = (f.ids or {}).get("fork_id")
            row.detail["gate_forks"] = len(cand)
            row.predicted = (f.answer or {}).get("lives_taken")
            row.detail["predicted_death_tick"] = (f.answer or {}).get("death_tick")
            row.detail["verdict"] = (f.answer or {}).get("verdict")
            w = _fork_window(f)
            if w is None:
                row.flags.append("no_window")
                rows.append(row)
                continue
            pl = (f.question or {}).get("plan") or {}
            # [T1] what tools/kill_truth.py needs to re-fork the gate's plan: the plan as logged, the attacker cash
            # the fork was given and its per-reaction-set verdicts
            row.detail["gate_plan"] = dict(pl)
            row.detail["attacker_cash"] = (f.question or {}).get("attacker_cash")
            row.detail["gate_reactions"] = dict((f.answer or {}).get("reactions") or {})
            row.detail["gate_robust"] = (f.answer or {}).get("robust")
            pts = list(pl.get("purchase_ticks") or ())
            first = _first_variant(pl)
            t_order = int(start.get("tick", w[0]) if start.get("tick") is not None else w[0])
            actual = next((t for t, p, a in rec.sends if p == rec.me and t >= t_order and _variant(a) == first), None)
            shift = max(0, int(actual) - int(pts[0])) if actual is not None and pts else 0
            win = (w[0], w[1] + shift)
            row.window = win
            row.detail["shift"] = shift
            row.detail["first_send"] = actual
            row.recorded = rec.lives_drop(rec.opp, *win)
            row.detail["recorded_death_tick"] = rec.death_tick(rec.opp, *win)
            reacts = rec.field_actions(rec.opp, *win)
            row.detail["opponent_reactions"] = [[t, r] for t, _k, r, _tw in reacts]
            if win[1] - 1 > rec.last[rec.opp] and not rec.over[rec.opp].get(rec.last[rec.opp]):
                row.flags.append("beyond_trace")
            rows.append(row)
    return rows


@dataclass
class _Rush:
    sends: list[tuple[int, str, _Wave | None]]  # (tick, variant, the wave on our field)

    @property
    def first(self) -> int:
        return self.sends[0][0]

    @property
    def last(self) -> int:
        return self.sends[-1][0]

    @property
    def counts(self) -> Counter:
        return Counter(v for _t, v, _w in self.sends)

    def label(self) -> str:
        c = self.counts
        return "+".join(f"{n}x{k}" for k, n in c.items())


def _rushes(rec: Recorded, gd: Any, pad: int, min_rbe: float) -> list[_Rush]:
    """The opponent's actual sends (``trace.inputs.derive_actions``: a new wave in our sent queue, stamped with the
    frame it appears in) grouped by gaps of at most ``pad`` ticks; a group with at least ``min_rbe`` RBE is a rush.
    Each send keeps its wave record (first-spawn frame) so the rush's own waves are not "other" waves of its fork."""
    from bloonsim.decision.reactions import send_rbe

    free = [w for w in rec.waves if w.slot == rec.me]
    sends: list[tuple[int, str, _Wave | None]] = []
    for t, p, a in sorted((x for x in rec.sends if x[1] == rec.opp), key=lambda x: x[0]):
        v = _variant(a)
        w = next((x for x in free if x.arrived == t and x.variant == v), None)
        if w is not None:
            free.remove(w)
        sends.append((t, v, w))
    groups: list[list[tuple[int, str, _Wave | None]]] = []
    for s in sends:
        if groups and s[0] - groups[-1][-1][0] <= pad:
            groups[-1].append(s)
        else:
            groups.append([s])
    out = []
    for g in groups:
        rbe = 0.0
        for _t, v, _w in g:
            try:
                rbe += float(send_rbe(gd, v.split("+", 1)[0]))
            except Exception:  # noqa: BLE001 - an unknown bloonset counts 0
                pass
        if rbe >= min_rbe:
            out.append(_Rush(sends=list(g)))
    return out


def _threat_rows(rec: Recorded, forks: Sequence[Any], rushes: Sequence[_Rush], pad: int) \
        -> tuple[list[PredictRow], dict[str, Any]]:
    threat = [f for f in forks if (f.ids or {}).get("role") == "threat"
              and ((f.question or {}).get("plan") or {}).get("key") not in (None, "baseline")
              and ((f.question or {}).get("plan") or {}).get("purchase_ticks")]
    def purchases(f: Any) -> list[int]:
        """The fork's purchase ticks: the plan's, moved by the fork's start offset (``question.start_offset``)."""
        q = f.question or {}
        off = int(q.get("start_offset") or 0)
        return [int(x) + off for x in (q.get("plan") or {}).get("purchase_ticks") or ()]

    rows = []
    unmatched = []
    for r in rushes:
        cand = []
        for f in threat:
            pl = (f.question or {}).get("plan") or {}
            w = _fork_window(f)
            pts = purchases(f)
            if w is None or w[0] > r.first or _composition(pl) != r.counts:
                continue
            if all(pts[0] - pad <= t <= pts[-1] + pad for t, _v, _w in r.sends):
                cand.append(f)
        if not cand:
            unmatched.append({"first": r.first, "last": r.last, "composition": r.label()})
            continue
        latest = max(_fork_window(f)[0] for f in cand)  # type: ignore[index]
        same = [f for f in cand if _fork_window(f)[0] == latest]  # type: ignore[index]
        armed = str((same[0].context or {}).get("armed") or "none")
        f = next((x for x in same if str((x.question or {}).get("reaction_set") or "none") == armed), None) or \
            next((x for x in same if str((x.question or {}).get("reaction_set") or "none") == "none"), same[0])
        pl = (f.question or {}).get("plan") or {}
        w = _fork_window(f)
        assert w is not None
        pts = purchases(f)
        shift = max(0, r.first - pts[0])
        win = (w[0], w[1] + shift)
        row = PredictRow(kind="threat", decision_id=(f.ids or {}).get("decision_id"),
                         query_id=(f.ids or {}).get("query_id"), fork_id=(f.ids or {}).get("fork_id"),
                         plan=pl.get("key"), window=win, predicted=(f.answer or {}).get("lives_lost"))
        row.recorded = rec.lives_drop(rec.me, *win)
        row.detail.update(rush=r.label(), rush_first=r.first, shift=shift, candidates=len(cand),
                          set=(f.question or {}).get("reaction_set"), verdict=(f.answer or {}).get("verdict"))
        flags, det = _contamination(rec, f, win, exclude=[x for _t, _v, x in r.sends if x is not None])
        row.flags += flags
        row.detail.update(det)
        rows.append(row)
    cov = {"rushes": len(rushes), "matched": len(rushes) - len(unmatched),
           "coverage": (len(rushes) - len(unmatched)) / len(rushes) if rushes else None, "unmatched": unmatched}
    return rows, cov


def _belief_row(d: Any, truth: float, src: str, **detail: Any) -> PredictRow | None:
    est = ((d.state or {}).get("them") or {}).get("cash_est")
    if not est or est.get("cash") is None:
        return None
    lo = est.get("lo")
    hi = est.get("hi")
    contained = lo is not None and hi is not None and float(lo) - 1e-6 <= truth <= float(hi) + 1e-6
    row = PredictRow(kind="belief", decision_id=(d.ids or {}).get("decision_id"), predicted=float(est["cash"]),
                     recorded=float(truth))
    tick = int((d.ids or {}).get("tick"))
    row.window = (tick, tick)
    row.detail.update(lo=lo, hi=hi, contained=contained, source=src, regime=est.get("regime"), **detail)
    return row


def _belief_rows(rec: Recorded, decisions: Sequence[Any], guest: "_Guest | None") -> tuple[list[PredictRow], str | None,
                                                                                           list[str]]:
    rows: list[PredictRow] = []
    notes: list[str] = []
    ds = sorted(decisions, key=lambda d: int((d.ids or {}).get("tick", 0)))
    if guest is not None:
        for d in ds:
            t = int(d.ids["tick"])
            truth = guest.cash_at(t - 1)
            if truth is None:
                continue
            r = _belief_row(d, truth, "guest", frame=t - 1, guest_frame=t - 1 + guest.offset)
            if r is not None:
                rows.append(r)
        return rows, "guest", notes
    nts = [n for n in rec.netticks if int(n.get("slot", -1)) == rec.opp]
    if nts:
        for n in nts:
            arrival = int(n.get("local_tick", n["frame_tick"]))
            before = [d for d in ds if int(d.ids["tick"]) - 1 < arrival]
            if not before:
                continue
            d = before[-1]
            r = _belief_row(d, float(n["cash"]), "nettick", arrival=arrival,
                            age_ticks=arrival - (int(d.ids["tick"]) - 1), net_source=n.get("source"))
            if r is not None:
                rows.append(r)
        return rows, "nettick", notes
    if rec.source == "bloonsim":
        for d in ds:
            t = int(d.ids["tick"])
            truth = rec.value(rec.cash, rec.opp, t - 1)
            if truth is None:
                continue
            r = _belief_row(d, float(truth), "export", frame=t - 1)
            if r is not None:
                rows.append(r)
        return rows, "export", notes
    notes.append("belief: no exact opponent cash in this trace (no v6 nettick records, not a bloonsim export, no "
                 "--guest trace): no belief rows")
    return rows, None, notes


@dataclass
class _Guest:
    path: Path
    slot: int
    offset: int  # guest frame = host frame + offset
    cash: dict[int, float]

    def cash_at(self, host_frame: int) -> float | None:
        return self.cash.get(host_frame + self.offset)


def _load_guest(path: str | Path, rec: Recorded) -> tuple[_Guest, list[str]]:
    """The opponent account's own recording in client mode (``bloonsim.match.client``; the rule of
    ``trace.diff.client_local_slot``): its local slot is authoritative, so its cash there is the opponent's exact cash
    (the other slot, its mirror of us, is not read). It must be a client recording of the opponent's field. Alignment:
    the diff maps every recording's frames onto the engine's timeline by its first frame of round 1 (``trace.diff``
    auto offset: round 1 against the scheduler's round-1 tick, guest clients included), so a guest frame is a host
    frame plus ``round-1 frame (guest) - round-1 frame (host)``. Returns (guest, notes)."""
    require_guest_mode()
    from bloonsim.match import client as C
    from bloonsim.trace.diff import trace_round_start_tick
    from bloonsim.trace.reader import Trace

    g = Trace.open(path)
    slot = client_slot(g)
    if slot is None:
        raise ValueError(f"--guest {Path(path).name}: not a client recording of an online match (its match record "
                         f"has no local slot whose other field is a mirror)")
    if slot != rec.opp:
        raise ValueError(f"--guest {Path(path).name}: its local slot {slot} is our slot {rec.me}, not the opponent's")
    cfg = SimpleNamespace(local_slot=slot, spectator=False)
    role = "guest" if C.is_guest(cfg, rec.host_slot) else "host"
    rh = trace_round_start_tick(rec.trace.frames(rec.local_slot))
    rg = trace_round_start_tick(g.frames(slot))
    if rh is None or rg is None:
        raise ValueError(f"--guest: no round 1 in {'the host' if rh is None else 'the guest'} trace to align on")
    cash = {int(fr.tick): float(fr.player["cash"]) for fr in g.frames(slot) if fr.player is not None}
    guest = _Guest(path=Path(path), slot=slot, offset=int(rg) - int(rh), cash=cash)
    notes = [f"belief: opponent recording {guest.path.name} in client mode (local slot {slot}, the {role} client; "
             f"host slot {rec.host_slot}), aligned on round 1 (offset {guest.offset} frames: round 1 at its frame "
             f"{rg}, at ours {rh})"]
    return guest, notes


def predict_diff(trace_path: str | Path, decisions_path: str | Path, *, player: int | None = None,
                 guest_trace: str | Path | None = None, pad_s: float = 2.0, gd: Any = None,
                 min_rush_rbe: float = 0.0, tol: float = 0.0) -> PredictReport:
    """The prediction diff of one recorded match and the decision log the bot wrote on it (module docstring).
    ``player``: our slot (default: the log's ``match.side``, else the trace's local slot); ``guest_trace``: the
    opponent's own recording, a client recording of their field (:class:`GuestModeUnavailable` only without
    ``bloonsim.match.client``; ``ValueError`` for a recording that is not one); ``pad_s``: the
    slack of the rush grouping and of the threat plans' purchase windows; ``gd``: the game data (default
    ``load_game_data()``); ``min_rush_rbe``: the RBE a group of sends needs to count as a rush; ``tol``: the
    misprediction tolerance in lives."""
    from bloonsim.decision.declog import read_log, typed

    if guest_trace is not None:
        require_guest_mode()
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    log = typed(read_log(decisions_path))
    head = log["header"] or {}
    notes: list[str] = []
    side = (head.get("match") or {}).get("side")
    me = player if player is not None else (int(side) if side is not None else None)
    rec = Recorded(trace_path, gd, me=me)
    if side is not None and int(side) != rec.local_slot and player is None:
        notes.append(f"the log's side {side} is not the trace's local slot {rec.local_slot}: slot {side} used")
    pad = int(round(float(pad_s) * TICKS_PER_S))
    decisions, forks = log["decisions"], log["forks"]
    rows = _field_rows(rec, forks)
    rows += _kill_rows(rec, decisions, forks)
    t_rows, cov = _threat_rows(rec, forks, _rushes(rec, gd, pad, float(min_rush_rbe)), pad)
    rows += t_rows
    guest = None
    if guest_trace is not None:
        guest, g_notes = _load_guest(guest_trace, rec)
        notes += g_notes
    b_rows, src, b_notes = _belief_rows(rec, decisions, guest)
    rows += b_rows
    notes += b_notes
    if rec.spectating:
        notes.append("spectating trace: both fields are mirrors; 'our' lives are the mirror's")
    versions = dict(head.get("versions") or {})
    versions["schema"] = head.get("schema", versions.get("schema"))
    rep = PredictReport(rows=rows, trace=str(trace_path), decisions=str(decisions_path), me=rec.me, tol=float(tol),
                        coverage=cov, belief_source=src, versions=versions, notes=notes)
    return rep


# ------------------------------------------------------------------------------------------------------------------
# command line
# ------------------------------------------------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bloonsim.live.predict", description=__doc__.split("\n")[0],
                                 epilog="exit code 0 = report written, 2 = usage / input error")
    ap.add_argument("trace", help="the recorded match (.btrace)")
    ap.add_argument("--decisions", required=True, help="the bot's decision log on it (.jsonl or .jsonl.gz)")
    ap.add_argument("--guest", help="the opponent account's own recording (a client recording of their field)")
    ap.add_argument("--out", required=True, help="the JSON report")
    ap.add_argument("--md", help="the markdown report")
    ap.add_argument("--player", type=int, default=None, help="our slot (default: the log's side)")
    ap.add_argument("--pad-s", type=float, default=2.0, help="rush grouping / purchase window slack (seconds)")
    ap.add_argument("--min-rush-rbe", type=float, default=0.0, help="RBE a group of sends needs to be a rush")
    ap.add_argument("--tol", type=float, default=0.0, help="lives an outcome may differ by without a misprediction")
    a = ap.parse_args(argv)
    try:
        rep = predict_diff(a.trace, a.decisions, player=a.player, guest_trace=a.guest, pad_s=a.pad_s,
                           min_rush_rbe=a.min_rush_rbe, tol=a.tol)
    except GuestModeUnavailable as e:
        print(f"bloonsim.live.predict: {e}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:
        print(f"bloonsim.live.predict: {e}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep.to_json(), indent=1, default=_json_default) + "\n", encoding="utf-8")
    if a.md:
        md = Path(a.md)
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(rep.markdown(), encoding="utf-8")
    s = rep.summary()
    print(" ".join(f"{k}: {s[k]['rows']} rows ({s[k]['clean']} clean"
                   + (f", {s[k]['mispredicted']} mispredicted" if "mispredicted" in s[k] else "") + ")" for k in KINDS))
    if rep.containment is not None:
        print(f"belief containment {rep.containment:.3f} ({rep.belief_source})")
    if rep.coverage:
        print(f"threat coverage {rep.coverage.get('matched')} / {rep.coverage.get('rushes')}")
    print(f"report -> {out}" + (f", {a.md}" if a.md else ""))
    return 0


def _json_default(o: Any) -> Any:
    if isinstance(o, float) and not math.isfinite(o):
        return None
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    return repr(o)


__all__ = ["ECO_TOWERS", "FIELD_ACTIONS", "GuestModeUnavailable", "KINDS", "PredictReport", "PredictRow", "Recorded",
           "client_slot", "guest_mode_available", "main", "predict_diff", "require_guest_mode"]


if __name__ == "__main__":
    raise SystemExit(main())
