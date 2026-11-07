"""Decision and fork logs: every decision and every fork of the decision player as versioned JSONL training data.

(Moved from ``decision/declog.py`` to ``live/declog.py``, 2026-11-07.)

Three record kinds, one JSONL file per game per player (gzip when the path ends in ``.gz``):

* :class:`DecisionRecord` (one per decision that thought, held or bought; cheap decisions sampled with
  ``sample_every``): ``ids`` / ``versions`` / ``state`` / ``thinks`` / ``candidates`` / ``choices`` / ``options`` /
  ``status`` / ``latency``, plus ``spend`` (the ``spend_trace`` record of the decision, verbatim) and ``events`` (the
  rush events detected on it);
* :class:`ForkRecord` (one per fork of every finder think: the kill finder, the kill curve, the vulnerability finder's
  periodic / event / survive thinks and the counter-rush race re-forks): ``ids`` / ``versions`` / ``question`` /
  ``answer`` / ``order`` / ``context``. Every key of the player's in-memory ``kill_trace`` / ``vuln_trace`` records
  maps to one field (:data:`KILL_MAP`, :data:`VULN_MAP`); :meth:`ForkRecord.to_trace` rebuilds the legacy dict
  exactly. ``question.rng_sample`` / ``question.rng_knob`` carry the RNG perturbation of the fork (0 / "reference"
  for the reference fork; ``rng_samples`` > 1 redraws), so a vote can be logged;
* :class:`PositionRecord` (the batch forker's input and the replay tool's position description).

The file starts with a ``header`` record (schema, versions, match ids, position) and ends with a ``summary`` record
(the complete rush-event records, the spend / kill-gate statistics). A player with a nonzero
``ScriptedPlayer.spot_margin`` (the live bot's scored-spot margin, ``players.scripted.SPOT_MARGIN_PX``) adds
``spot_margin`` to the header; a margin of 0 (every harness player) writes no such key, so those logs are unchanged.
:func:`spot_margin_of` reads it back (0.0 when absent) for a replay that must build the player the live run had.

**Determinism rule.** A record depends on (Observation, belief, behaviour hash, ComputeConfig, seed) only.
Wall times and worker ids are *volatile* fields (:data:`VOLATILE`): :func:`strip_volatile` nulls them, and the
fixtures under ``tests/decision/fixtures`` are written with ``volatile=False`` (also without per-record ``versions``,
whose ``code_commit`` / ``engine`` move with every commit and build). :func:`diff_records` compares two logs field by
field outside those; the same planted position on 0 and 8 fork workers and in two processes gives equal records.

**Version stamps** (:func:`versions`): ``behaviour_hash`` = hash of the ``SearchConfig`` behaviour fields
(:data:`BEHAVIOUR_FIELDS`) plus the policy blocks of ``decision/bounds.json`` (:data:`POLICY_BLOCKS`); ``compute_hash`` = hash of the whole ``SearchConfig``;
``opponent_model_hash`` = hash of the cash-model presets + fit of ``bounds.json`` and the opponent priors;
``engine`` = ``bloonsim.fast.build_info()`` + the ``semantics-v1`` commit; ``code_commit`` = ``HEAD``.

The player side is :class:`DecisionLogger` (``SearchPlayer.log``): the player's trace-append sites call
:meth:`DecisionLogger.fork_trace`, ``act`` calls :meth:`DecisionLogger.decision`, and a :class:`LogSink`
(:class:`FileSink`, :class:`MemorySink`) receives the cleaned dict of every record. The decision's ``candidates`` /
``choices`` come from the arbiter's rows (``SearchPlayer._record_decision`` keeps the latest decision's row in
``_arb_rec``, uncapped) and its ``options`` from the player's option rows (``_option_pending``, drained per record):
the log reads what the spend decision produced, it derives nothing from state transitions.
"""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import math
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Protocol, Sequence

SCHEMA = 1

#: fields whose value depends on wall time or on which worker ran a fork (never compared, nulled in fixtures)
VOLATILE = frozenset({"wall_ms", "wall_s", "worker", "act_wall_ms", "react_wall_ms", "kill_wall_ms",
                      "capture_to_issue_ms", "run_ms", "wait_ms"})

#: ``SearchConfig`` fields that decide what to do given the verdicts (ACTION_SPACE_SCOPING §2.1 "behaviour fields");
#: the compute fields (budgets, periods, caps) stay out of the behaviour hash
BEHAVIOUR_FIELDS = (
    "base", "planner", "kill_save_payouts", "kill_curve_plans", "kill_pending_reserve", "kill_order_s",
    "fix_candidates", "fix_plan_discount", "fix_threats", "fix_max_plan_steps", "fix_cash_payouts", "defence_order_s",
    "fix_lead_ticks", "counter_rush", "counter_rush_wait_s", "counter_rush_min_lives", "counter_rush_race",
    "counter_rush_race_margin_ticks", "counter_rush_race_forks", "early_defence_round", "react_gate_frac",
    "react_min_rbe", "react_window_s", "react_on_leak", "react_kinds", "react_default", "react_trigger",
    "react_eco_lookback_s", "leak_tolerance_lives", "vuln_tolerance_frac", "kill_defender_delay_q", "cash_bound",
)
#: ``decision/bounds.json`` blocks that are behaviour (the presets and the fit are the opponent model)
POLICY_BLOCKS = ("spend_policy", "power_policy", "lattice_policy", "leak_tolerance")


# ------------------------------------------------------------------------------------------------------------------
# JSON helpers
# ------------------------------------------------------------------------------------------------------------------

def clean(obj: Any) -> Any:
    """A JSON-able copy: tuples / sets -> lists (sets sorted), dataclasses -> dicts, numpy scalars -> Python,
    non-finite floats -> None, dict keys -> str. Deep: the result shares nothing with ``obj``."""
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted((clean(v) for v in obj), key=repr)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):  # [C10-1b] record=False fields stay out
        return {f.name: clean(getattr(obj, f.name)) for f in dataclasses.fields(obj) if f.metadata.get("record", True)}
    item = getattr(obj, "item", None)  # numpy scalars
    if callable(item):
        try:
            return clean(item())
        except (TypeError, ValueError):
            pass
    if isinstance(obj, Path):
        return str(obj)
    return repr(obj)


def canonical_json(obj: Any) -> str:
    """One line, sorted keys, no spaces: the byte form of every record (two equal records are equal lines)."""
    return json.dumps(clean(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha(obj: Any, n: int = 16) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()[:n]


def strip_volatile(obj: Any, *, versions: bool = False) -> Any:
    """``obj`` with every :data:`VOLATILE` key set to None (and, with ``versions``, every ``versions`` group set to
    None): the comparable form of a record. Deep copy; the input is left as it is."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in VOLATILE or (versions and k == "versions"):
                out[k] = None
            else:
                out[k] = strip_volatile(v, versions=versions)
        return out
    if isinstance(obj, list):
        return [strip_volatile(v, versions=versions) for v in obj]
    return obj


# ------------------------------------------------------------------------------------------------------------------
# version stamps
# ------------------------------------------------------------------------------------------------------------------

_GIT: dict[str, str] = {}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def git_ref(ref: str, *, short: bool = False) -> str:
    """``git rev-parse [--short] <ref>`` of this checkout (cached per process; "unknown" when git is unavailable)."""
    key = f"{ref}:{int(short)}"
    if key not in _GIT:
        try:
            args = ["git", "-C", str(_repo_root()), "rev-parse"] + (["--short"] if short else []) + [ref]
            out = subprocess.run(args, capture_output=True, text=True, timeout=10)
            _GIT[key] = out.stdout.strip() or "unknown"
        except (OSError, subprocess.SubprocessError):
            _GIT[key] = "unknown"
    return _GIT[key]


def behaviour_hash(scfg: Any) -> str:
    """Placeholder behaviour hash for a bare ``SearchConfig`` (no :class:`~bloonsim.behaviour.spec.Behaviour`
    at hand): the behaviour fields of the config + the policy blocks ``bounds.load_bounds`` serves (the default
    behaviour's). A player stamps its real ``Behaviour.hash`` (:func:`versions` with ``behaviour=``)."""
    from bloonsim.opponent.cash_model import load_bounds

    b = load_bounds()
    return sha({"scfg": {k: getattr(scfg, k, None) for k in BEHAVIOUR_FIELDS},
                "bounds": {k: b.get(k) for k in POLICY_BLOCKS}})


def compute_hash(scfg: Any) -> str:
    """Hash of the whole ``SearchConfig`` (compute budgets included)."""
    return sha(dataclasses.asdict(scfg) if dataclasses.is_dataclass(scfg) else scfg)


def opponent_model_hash(priors: Any = None) -> str:
    """Hash of the opponent cash-model presets + fit (``bounds.json``) and the opponent priors (``OpponentPriors``
    data when the player has one)."""
    from bloonsim.opponent.cash_model import load_bounds

    b = load_bounds()
    pri = getattr(priors, "data", priors)
    return sha({"presets": b.get("presets"), "fit": b.get("fit"), "default_preset": b.get("default_preset"),
                "priors": pri if isinstance(pri, (dict, list)) or pri is None else repr(pri)})


def engine_stamp() -> dict[str, Any]:
    """``bloonsim.fast.build_info()`` (the C++ build stamp; {} on the Python engine) + the ``semantics-v1`` commit."""
    try:
        from bloonsim.fast import build_info

        info = build_info()
    except Exception:  # noqa: BLE001 - a stamp never stops a log
        info = {}
    return {"build": info, "semantics_v1": git_ref("semantics-v1")}


_VERSIONS: dict[tuple, dict[str, Any]] = {}


def versions(scfg: Any, priors: Any = None, behaviour: Any = None) -> dict[str, Any]:
    """The version group of every record for a player configuration (cached per ``(compute hash, priors id,
    behaviour hash)``). ``behaviour``: the player's :class:`~bloonsim.behaviour.spec.Behaviour`, whose ``hash``
    is the ``behaviour_hash``; None (a bare config) keeps the placeholder :func:`behaviour_hash`."""
    ch = compute_hash(scfg)
    bh = getattr(behaviour, "hash", None) if behaviour is not None else None
    key = (ch, id(priors) if priors is not None else None, bh)
    v = _VERSIONS.get(key)
    if v is None:
        v = {"behaviour_hash": str(bh) if bh else behaviour_hash(scfg), "compute_hash": ch,
             "opponent_model_hash": opponent_model_hash(priors), "engine": engine_stamp(),
             "code_commit": git_ref("HEAD", short=True), "schema": SCHEMA}
        _VERSIONS[key] = v
    return dict(v)


# ------------------------------------------------------------------------------------------------------------------
# records
# ------------------------------------------------------------------------------------------------------------------

#: legacy ``kill_trace`` key -> (group, field) or (group, "plan", field) of a :class:`ForkRecord`
KILL_MAP: dict[str, tuple[str, ...]] = {
    "tick": ("context", "tick"), "round": ("context", "round"), "think": ("context", "think"),
    "opp_lives": ("context", "opp_lives"), "plans_total": ("context", "plans_total"),
    "cash_regime": ("context", "cash_regime"), "cash": ("question", "attacker_cash"),
    "plan": ("question", "plan", "key"), "cost": ("question", "plan", "cost"), "rbe": ("question", "plan", "rbe"),
    "level": ("question", "plan", "level"), "sends": ("question", "plan", "sends"),
    "escalated": ("question", "escalated"), "reaction_delay": ("question", "defender_model", "delay"),
    "verdict": ("answer", "verdict"), "lives_before": ("answer", "lives_before"),
    "lives_taken": ("answer", "lives_taken"), "leak_tick": ("answer", "leak_tick"),
    "death_tick": ("answer", "death_tick"), "ticks": ("answer", "ticks"), "bought": ("answer", "bought"),
    "rejected": ("answer", "rejected"), "reactions": ("answer", "reactions"), "robust": ("answer", "robust"),
    "note": ("answer", "note"), "defender": ("answer", "defender"),
}
#: legacy ``vuln_trace`` key -> field
VULN_MAP: dict[str, tuple[str, ...]] = {
    "tick": ("context", "tick"), "round": ("context", "round"), "armed": ("context", "armed"),
    "safe": ("context", "safe"), "baseline_lost": ("context", "baseline_lost"),
    "cash_regime": ("context", "cash_regime"), "mode": ("context", "mode"), "rush_event": ("context", "rush_event"),
    "opp_cash": ("question", "attacker_cash"), "tolerance": ("question", "tolerance"),
    "plan": ("question", "plan", "key"), "cost": ("question", "plan", "cost"), "rbe": ("question", "plan", "rbe"),
    "set": ("question", "reaction_set"), "offset": ("question", "start_offset"),
    "escalated": ("question", "escalated"),
    "verdict": ("answer", "verdict"), "lives_lost": ("answer", "lives_lost"), "leak_tick": ("answer", "leak_tick"),
    "death_tick": ("answer", "death_tick"), "ticks": ("answer", "ticks"), "bought": ("answer", "bought"),
    "rejected": ("answer", "rejected"), "reactions": ("answer", "reactions"), "note": ("answer", "note"),
    "eco": ("answer", "eco"), "offsets": ("answer", "offsets"), "unjudged_offsets": ("answer", "unjudged_offsets"),
}
_MAPS = {"kill": KILL_MAP, "vuln": VULN_MAP}
#: fork roles (``ForkRecord.ids.role``): the kill finder, the kill curve, the vulnerability finder's periodic /
#: event / survive thinks, the counter-rush race, the fix search, the checkpoint judge, the anytime loop, the batch
#: forker, spot scoring, line evaluation
ROLES = ("kill", "curve", "threat", "event", "survive", "race", "fix", "checkpoint", "loop", "batch", "spot", "line")
_VULN_ROLE = {"periodic": "threat", "hold": "event", "survive": "survive", "race": "race"}


def _set_path(root: dict[str, Any], path: Sequence[str], value: Any) -> None:
    d = root
    for k in path[:-1]:
        d = d.setdefault(k, {})
    d[path[-1]] = value


def _get_path(root: dict[str, Any], path: Sequence[str]) -> Any:
    d: Any = root
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


@dataclass(slots=True)
class ForkRecord:
    """One fork (§2.5). Groups are plain dicts so new finder keys never break a reader; ``extra`` holds legacy trace
    keys outside :data:`KILL_MAP` / :data:`VULN_MAP` (none today: ``tests/decision/test_declog.py`` pins it)."""

    ids: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] | None = None
    question: dict[str, Any] = field(default_factory=dict)
    answer: dict[str, Any] = field(default_factory=dict)
    order: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    kind: str = "kill"  # which legacy trace it came from: "kill" | "vuln"

    def to_dict(self) -> dict[str, Any]:
        return {"type": "fork", "kind": self.kind, "ids": self.ids, "versions": self.versions,
                "question": self.question, "answer": self.answer, "order": self.order, "context": self.context,
                "extra": self.extra}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ForkRecord":
        return cls(ids=dict(d.get("ids") or {}), versions=d.get("versions"), question=dict(d.get("question") or {}),
                   answer=dict(d.get("answer") or {}), order=dict(d.get("order") or {}),
                   context=dict(d.get("context") or {}), extra=dict(d.get("extra") or {}), kind=d.get("kind", "kill"))

    @classmethod
    def from_trace(cls, kind: str, rec: dict[str, Any], *, ids: dict[str, Any] | None = None,
                   versions: dict[str, Any] | None = None, plan: Any = None,
                   order: dict[str, Any] | None = None) -> "ForkRecord":
        """A legacy ``kill_trace`` / ``vuln_trace`` record as a :class:`ForkRecord`. ``plan``: the ``RushPlan`` when
        the caller has it (its composition, spacing, boost, fraction, purchase ticks join ``question.plan``)."""
        m = _MAPS[kind]
        out = cls(kind=kind, ids=dict(ids or {}), versions=versions, order=dict(order or {}))
        groups = {"question": out.question, "answer": out.answer, "context": out.context}
        for k, v in rec.items():
            path = m.get(k)
            if path is None:
                out.extra[k] = v
            else:
                _set_path(groups[path[0]], path[1:], v)
        q = out.question
        q.setdefault("side", None)
        q.setdefault("rng_sample", 0)
        q.setdefault("rng_knob", "reference")
        if plan is not None:
            p = q.setdefault("plan", {})
            for name in ("composition", "spacing", "boost", "fraction", "purchase_ticks", "first_spawn_tick",
                         "boost_tick", "eco", "prior", "tick0"):
                if hasattr(plan, name):
                    p.setdefault(name, getattr(plan, name))
            if "prior_score" not in out.order and hasattr(plan, "prior"):
                out.order["prior_score"] = plan.prior
        if "role" not in out.ids:
            out.ids["role"] = cls.role_of(kind, rec)
        return out

    @staticmethod
    def role_of(kind: str, rec: dict[str, Any]) -> str:
        if kind == "kill":
            return "curve" if str(rec.get("think", "")).startswith("curve") else "kill"
        return _VULN_ROLE.get(str(rec.get("mode", "periodic")), "threat")

    def to_trace(self) -> dict[str, Any]:
        """The legacy trace dict (every mapped key present in the record, in the finder's key order, plus
        ``extra``)."""
        m = _MAPS[self.kind]
        groups = {"question": self.question, "answer": self.answer, "context": self.context}
        out: dict[str, Any] = {}
        for k, path in m.items():
            g = groups[path[0]]
            if _has_path(g, path[1:]):
                out[k] = _get_path(g, path[1:])
        out.update(self.extra)
        return out


def _has_path(root: dict[str, Any], path: Sequence[str]) -> bool:
    d: Any = root
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return False
        d = d[k]
    return True


@dataclass(slots=True)
class DecisionRecord:
    """One decision (§2.5). ``candidates``: the arbiter's candidate rows (``actions.Candidates.rows``: kind, key,
    cost, source, gate {kind, query_id, verdict}, score, rank, open; a hold's amount / until / reason);
    ``choices``: ``emitted`` (``actions.Choice.as_dict``: kind, key, cost, actions, gate), ``holds``
    (``HoldAction``: amount, until, reason, source, gate), ``eco_held``, ``held``; ``spend``: the ``spend_trace``
    record of the decision (None when nothing was bought or held); ``events``: the rush-event records opened on it
    (snapshots; the complete records are in the file's ``summary``); ``options``: option rows
    (ALPHAGO_METHODS_SCOPING §2b): a macro action's start with the verdict that gated it, and its termination with
    the outcome (the player's own rows, ``SearchPlayer._option_row``)."""

    ids: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] | None = None
    state: dict[str, Any] = field(default_factory=dict)
    thinks: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    choices: dict[str, Any] = field(default_factory=dict)
    options: list[dict[str, Any]] = field(default_factory=list)
    status: dict[str, Any] = field(default_factory=dict)
    latency: dict[str, Any] = field(default_factory=dict)
    spend: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    orders: list[str] = field(default_factory=list)
    #: ``think_mode="deferred"`` only: the query ids of the thinks this act launched (their
    #: ``thinks`` entries are in the record of the act that finishes them); None (and absent from the dict) inline
    thinks_launched: list[str] | None = None
    #: [train-macro] the margin arbiter's boundary decision (G4 plan §4.4: mode, policy, boundary, options, choice,
    #: priority_choice, value, refused, running); None (and absent from the dict) on every other record
    margin: dict[str, Any] | None = None
    #: [train-optype-hooks] the opponent-type posterior of a behaviour with ``optype.enabled`` (``SearchPlayer.
    #: _optype_record``: p, type, floor_types, consumers, overrides, kill_grant, cash typed / untyped); None (and
    #: absent from the dict) otherwise
    optype: dict[str, Any] | None = None
    #: [dec-rush] the always-on kill scan's row (``SearchPlayer._kill_scan_row``: the latest kill verdict against the
    #: opponent's board, cash and lives now, its best candidate, the lives it takes, affordable now, what was done);
    #: None (and absent from the dict) without the behaviour key ``kill.scan``
    kill_scan: dict[str, Any] | None = None
    #: [overhaul v2] the planner's decision (``SearchPlayer._record_plan``: chosen, V, V_hold, horizon, forks,
    #: wall_ms (volatile), cache_hits, refusals); None (and absent from the dict) on a decision that did not plan
    plan: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = {"type": "decision", "ids": self.ids, "versions": self.versions, "state": self.state,
             "thinks": self.thinks, "candidates": self.candidates, "choices": self.choices,
             "options": self.options, "status": self.status, "latency": self.latency, "spend": self.spend,
             "events": self.events, "orders": self.orders}
        if self.thinks_launched is not None:
            d["thinks_launched"] = self.thinks_launched
        if self.margin is not None:
            d["margin"] = self.margin
        if self.optype is not None:
            d["optype"] = self.optype
        if self.kill_scan is not None:
            d["kill_scan"] = self.kill_scan
        if self.plan is not None:
            d["plan"] = self.plan
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DecisionRecord":
        kw = {f.name: d.get(f.name) for f in dataclasses.fields(cls)}
        for f in dataclasses.fields(cls):
            if kw[f.name] is None and f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
                kw[f.name] = f.default_factory()  # type: ignore[misc]
        return cls(**kw)


@dataclass(slots=True)
class PositionRecord:
    """A position the batch forker labels or the replay tool re-plays (§2.5): ``kind`` ("b3": a B3 board of
    ``tests/decision/test_vulnfinder.py`` with the bench rush; "spend": a ``test_spend.py`` planted board; "match": a
    ``MatchJob`` action stream at a tick), ``params`` (kind-specific), ``config`` (the match configuration),
    ``source`` (action stream path or ``(match_id, tick)``), ``spec_hash`` (the belief snapshot blob,
    ``forker_spec``, when captured) and the ``behaviour_hash`` of the player that reached it."""

    kind: str
    map: str
    side: int
    params: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)
    tick: int | None = None
    spec_hash: str | None = None
    behaviour_hash: str | None = None

    @property
    def name(self) -> str:
        return ":".join(str(x) for x in [self.kind, *self.params.values()] if x not in (None, ""))

    def to_dict(self) -> dict[str, Any]:
        return {"type": "position", "kind": self.kind, "map": self.map, "side": self.side, "params": self.params,
                "config": self.config, "source": self.source, "tick": self.tick, "spec_hash": self.spec_hash,
                "behaviour_hash": self.behaviour_hash}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PositionRecord":
        return cls(kind=d["kind"], map=d.get("map", ""), side=int(d.get("side", 0)), params=dict(d.get("params") or {}),
                   config=dict(d.get("config") or {}), source=dict(d.get("source") or {}), tick=d.get("tick"),
                   spec_hash=d.get("spec_hash"), behaviour_hash=d.get("behaviour_hash"))


# ------------------------------------------------------------------------------------------------------------------
# sinks, writer, reader
# ------------------------------------------------------------------------------------------------------------------

class LogSink(Protocol):
    """What the player writes to: one cleaned dict per record (``header`` first, ``summary`` last)."""

    def write(self, record: dict[str, Any]) -> None: ...

    def close(self) -> None: ...


class MemorySink:
    """Records kept in memory (tests, the replay tool). ``volatile=False`` strips the volatile fields and the
    per-record versions as the fixture writer does."""

    def __init__(self, *, volatile: bool = True) -> None:
        self.records: list[dict[str, Any]] = []
        self.volatile = volatile
        self.closed = False

    def write(self, record: dict[str, Any]) -> None:
        rec = clean(record)
        if not self.volatile:
            rec = _fixture_form(rec)
        self.records.append(rec)

    def close(self) -> None:
        self.closed = True

    def by_type(self, kind: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r.get("type") == kind]


def _fixture_form(rec: dict[str, Any]) -> dict[str, Any]:
    """The comparable form written to fixtures: volatile fields nulled, per-record ``versions`` dropped (the header
    keeps its own for information)."""
    out = strip_volatile(rec, versions=rec.get("type") != "header")
    if rec.get("type") == "header":
        out["volatile"] = False
    return out


#: the record types after which :class:`JsonlWriter` flushes (a live reader, the overlay or the session report, sees
#: a decision as soon as it is written; the fork rows before it ride along, one flush per decision, not per fork)
FLUSH_TYPES = frozenset({"header", "decision", "summary"})


class JsonlWriter:
    """Append-only JSONL writer (``.gz`` paths are gzip-compressed); ``volatile=False`` writes the fixture form.
    ``append=True`` keeps an existing file and adds to it (a ``.gz`` file gains a new gzip member, which
    :func:`iter_log` reads transparently); the default truncates. Flushed after every :data:`FLUSH_TYPES` record
    (gzip: a sync flush, so the bytes on disk decompress up to that record; ``iter_log(path, live=True)`` reads a
    file still being written)."""

    def __init__(self, path: str | Path, *, volatile: bool = True, append: bool = False) -> None:
        self.path = Path(path)
        self.volatile = volatile
        self.path.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        self._fh: Any = gzip.open(self.path, mode + "t", encoding="utf-8") if self.path.suffix == ".gz" \
            else open(self.path, mode, encoding="utf-8")
        self.lines = 0

    def write(self, record: dict[str, Any]) -> None:
        rec = clean(record)
        if not self.volatile:
            rec = _fixture_form(rec)
        self._fh.write(canonical_json(rec))
        self._fh.write("\n")
        self.lines += 1
        if rec.get("type") in FLUSH_TYPES:
            self._fh.flush()  # gzip text mode: TextIOWrapper -> GzipFile.flush (Z_SYNC_FLUSH) -> the file

    def flush(self) -> None:
        self._fh.flush()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "JsonlWriter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


FileSink = JsonlWriter  # the player's file sink is the writer itself


def iter_log(path: str | Path, *, live: bool = False) -> Iterator[dict[str, Any]]:
    """The records of a log file in order. ``live``: the file may still be written (:class:`JsonlWriter` flushes
    per decision): a gzip stream without its end marker ends the iteration and a cut last line is skipped, instead
    of raising."""
    p = Path(path)
    opener = gzip.open if p.suffix == ".gz" else open
    with opener(p, "rt", encoding="utf-8") as fh:  # type: ignore[operator]
        it = iter(fh)
        while True:
            try:
                line = next(it)
            except StopIteration:
                return
            except EOFError:
                if live:
                    return
                raise
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                if not live:
                    raise
                return  # the writer's next bytes complete it


def read_log(path: str | Path, *, live: bool = False) -> list[dict[str, Any]]:
    """Every record of a log file, in order (``live``: :func:`iter_log`'s, for a file still being written)."""
    return list(iter_log(path, live=live))


def typed(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """``{"header": dict | None, "decisions": [DecisionRecord], "forks": [ForkRecord], "summary": dict | None}``."""
    header = next((r for r in records if r.get("type") == "header"), None)
    summary = next((r for r in records if r.get("type") == "summary"), None)
    return {"header": header, "summary": summary,
            "decisions": [DecisionRecord.from_dict(r) for r in records if r.get("type") == "decision"],
            "forks": [ForkRecord.from_dict(r) for r in records if r.get("type") == "fork"]}


def _player_spot_margin(player: Any) -> float:
    """The player's ``spot_margin`` as a float (0.0 when it has none or it is not a number)."""
    v = getattr(player, "spot_margin", 0.0)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else 0.0


def spot_margin_of(log: Any) -> float:
    """[live-log-gaps] The scored-spot margin the logged player placed with: the ``header`` record's ``spot_margin``
    of ``log`` (a log path, a list of records or the header dict itself); 0.0 when the header has none (a harness
    log, a log written before the key existed) or there is no header."""
    if isinstance(log, (str, Path)):
        head = next((r for r in iter_log(log, live=True) if r.get("type") == "header"), None)
    elif isinstance(log, dict):
        head = log
    else:
        head = next((r for r in log or () if isinstance(r, dict) and r.get("type") == "header"), None)
    if not isinstance(head, dict):
        return 0.0
    try:
        return float(head.get("spot_margin") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def record_key(rec: dict[str, Any]) -> str:
    """A stable name of a record for diffs: its type and ids."""
    t = rec.get("type")
    ids = rec.get("ids") or {}
    if t == "fork":
        return f"fork#{ids.get('fork_id')} {ids.get('query_id')}"
    if t == "decision":
        return f"decision {ids.get('decision_id')}"
    return str(t)


def diff_records(a: Sequence[dict[str, Any]], b: Sequence[dict[str, Any]], *, ignore: Sequence[str] = ()) \
        -> list[str]:
    """Field-by-field differences of two record lists outside the volatile fields, the per-record versions and the
    ``header`` (compared only on its ``match`` / ``position``). One line per differing leaf, ``a`` first."""
    out: list[str] = []
    ka = [_fixture_form(r) for r in a]
    kb = [_fixture_form(r) for r in b]
    if len(ka) != len(kb):
        out.append(f"record count: {len(ka)} vs {len(kb)}")
    for i, (x, y) in enumerate(zip(ka, kb)):
        if x.get("type") == "header" and y.get("type") == "header":
            x = {k: x.get(k) for k in ("type", "match", "position", "schema")}
            y = {k: y.get(k) for k in ("type", "match", "position", "schema")}
        _diff_leaf(f"[{i}] {record_key(x)}", x, y, out, set(ignore))
        if len(out) > 200:
            out.append("... (truncated)")
            break
    return out


def _diff_leaf(path: str, x: Any, y: Any, out: list[str], ignore: set[str]) -> None:
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y)):
            if k in ignore:
                continue
            if k not in x or k not in y:
                out.append(f"{path}.{k}: {'missing' if k not in x else canonical_json(x[k])} vs "
                           f"{'missing' if k not in y else canonical_json(y[k])}")
            else:
                _diff_leaf(f"{path}.{k}", x[k], y[k], out, ignore)
        return
    if isinstance(x, list) and isinstance(y, list):
        if len(x) != len(y):
            out.append(f"{path}: {len(x)} items vs {len(y)}")
        for i, (p, q) in enumerate(zip(x, y)):
            _diff_leaf(f"{path}[{i}]", p, q, out, ignore)
        return
    if x != y:
        out.append(f"{path}: {canonical_json(x)} vs {canonical_json(y)}")


# ------------------------------------------------------------------------------------------------------------------
# the player-side logger
# ------------------------------------------------------------------------------------------------------------------

def _r(x: Any, nd: int = 2) -> Any:
    """Round a float for the state block (None stays None)."""
    if x is None:
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return x


def _powers(pv: Any) -> list[list[Any]] | None:
    if pv is None:
        return None
    return [[p.power, int(p.uses_left), _r(p.ready_in)] for p in pv]


def _board(bv: Any) -> list[list[Any]] | None:
    towers = getattr(bv, "towers", None)
    if towers is None:
        return None
    # [W2 belief fix 2] an Ace's plane (kind "aircraft", AcePlane) is never a tower row (e10 m5-m9: one AcePlane row
    # per Ace in every record's board, counted as a tower by every reader of the log)
    return [[t.type_name, int(t.p1), int(t.p2), _r(t.x, 1), _r(t.y, 1), t.targeting] for t in towers
            if getattr(t, "kind", "tower") != "aircraft"]


class DecisionLogger:
    """The player's log adapter (``SearchPlayer.log``): builds the records from the player's state and traces and
    hands cleaned dicts to the sink. ``sample_every``: also log every n-th decision that neither thought, held nor
    bought (0 = none). ``wall_s`` accumulates the logger's own wall time (the overhead measurement of
    ``tests/decision/test_declog.py``)."""

    def __init__(self, sink: LogSink, scfg: Any, *, priors: Any = None, match_id: str | None = None,
                 seed: int | None = None, position: PositionRecord | None = None, sample_every: int = 0,
                 gd: Any = None, behaviour: Any = None) -> None:
        self.sink = sink
        self.scfg = scfg
        self.gd = gd
        self.behaviour = behaviour
        self.versions = versions(scfg, priors, behaviour)
        self.match_id = match_id
        self.seed = seed
        self.position = position
        self.sample_every = int(sample_every)
        self.wall_s = 0.0
        self.n_forks = 0
        self.n_decisions = 0
        self.n_acts = 0
        self._info: Any = None
        self._player: Any = None
        self._base_hash: int | None = None
        self._n_thinks = 0
        self._n_curve = 0
        self._n_events = 0
        self._n_orders = 0
        self._n_cancelled = 0  # deferred thinks cancelled (``SearchPlayer.think_cancelled``) already logged
        self._options_prev: dict[str, dict[str, Any]] = {}  # the open options' parameters as of the last act
        self._queries: dict[str, int] = {}  # query id -> forks logged (prior_rank)
        #: reactions.IntervalHeads (M6: waves of unknown first tick, an interval spawn modifier; made at the first
        #: act, on ``gd`` or the player's) and the last act's ``own_field_sends`` read through it (``_state``)
        self._heads: Any = None
        self._sends: Any = None
        self._closed = False

    # ---- lifecycle ----
    def begin(self, info: Any, player: Any = None) -> None:
        """At ``reset``: the match ids and the header record."""
        t0 = time.perf_counter()
        self._info = info
        self._player = player
        if player is not None:  # a reused player object: no spend / arbiter / option record of an earlier match
            player._spend_rec = None
            player._spend_tick = None
            player._arb_rec = None
            player._option_pending = []
        if self.match_id is None:
            self.match_id = f"{info.map_name}:p{info.player}" + (f":s{self.seed}" if self.seed is not None else "")
        head = {"type": "header", "schema": SCHEMA, "versions": self.versions, "volatile": True,
                "match": self.match_ids(),
                "position": self.position.to_dict() if self.position is not None else None,
                "compute": clean(dataclasses.asdict(self.scfg)) if dataclasses.is_dataclass(self.scfg) else None,
                "player": getattr(player, "name", None)}
        margin = _player_spot_margin(player)
        if margin:  # [live-log-gaps] only when set: a margin-0 log stays byte-identical
            head["spot_margin"] = margin
        self.sink.write(head)
        self.wall_s += time.perf_counter() - t0

    def match_ids(self) -> dict[str, Any]:
        info = self._info
        return {"match_id": self.match_id, "player": getattr(self._player, "name", None),
                "side": int(info.player) if info is not None else None,
                "map": getattr(info, "map_name", None), "map_side": getattr(info, "my_map_side", None),
                "seed": self.seed}

    def close(self) -> None:
        """At the end of the match: the ``summary`` record (complete rush-event records, statistics), then the
        sink is closed. Idempotent."""
        if self._closed:
            return
        self._closed = True
        t0 = time.perf_counter()
        p = self._player
        summ: dict[str, Any] = {"type": "summary", "match": self.match_ids(), "decisions": self.n_decisions,
                                "acts": self.n_acts, "forks": self.n_forks}
        if p is not None:
            summ.update(rush_events=list(getattr(p, "rush_events", ())),
                        spend_stats=dict(getattr(p, "spend_stats", {})),
                        kill_gate_stats=dict(getattr(p, "kill_gate_stats", {})),
                        thinks=len(getattr(p, "thinks", ())), orders=list(getattr(p, "orders", ())),
                        kill_curve=list(getattr(p, "kill_curve", ())))
        self.sink.write(summ)
        self.sink.close()
        self.wall_s += time.perf_counter() - t0

    # ---- forks ----
    def note_base(self, state: Any) -> None:
        """The belief state the next forks run on: its native ``Sim.state_hash`` (``versions.base_state_hash``);
        None when the engine cannot hash it."""
        t0 = time.perf_counter()
        try:
            from bloonsim.fast import state_hash

            self._base_hash = int(state_hash(state, self.gd))
        except Exception:  # noqa: BLE001 - no hash rather than no log
            self._base_hash = None
        self.wall_s += time.perf_counter() - t0

    def fork_trace(self, kind: str, rec: dict[str, Any], plan: Any = None, base_hash: Any = ...) -> None:
        """One legacy ``kill_trace`` / ``vuln_trace`` record -> a :class:`ForkRecord` to the sink. ``base_hash``: the
        ``base_state_hash`` of the belief the think ran on when it is not the last one noted (a deferred think,
        finished at a later act: the hash its prep noted); omitted = the last :meth:`note_base`."""
        t0 = time.perf_counter()
        role = ForkRecord.role_of(kind, rec)
        tick = rec.get("tick")
        qid = f"{role}@{tick}"
        rank = self._queries.get(qid, 0)
        self._queries[qid] = rank + 1
        self.n_forks += 1
        ids = {"fork_id": self.n_forks, "query_id": qid, "decision_id": f"t{tick}", "position_id": None,
               "role": role, "match_id": self.match_id}
        ver = {**self.versions, "base_state_hash": self._base_hash if base_hash is ... else base_hash}
        fr = ForkRecord.from_trace(kind, rec, ids=ids, versions=ver, plan=plan,
                                   order={"prior_rank": rank, "model_hash": None})
        fr.question["side"] = int(self._info.player) if self._info is not None else None
        fr.answer.setdefault("source", "think")
        fr.answer.setdefault("worker", None)
        fr.answer.setdefault("wall_ms", None)
        self.sink.write(fr.to_dict())
        self.wall_s += time.perf_counter() - t0

    # ---- decisions ----
    def decision(self, player: Any, obs: Any, out: Sequence[Any], dt: float) -> None:
        """After ``act``: the decision's record when it thought, held, bought, changed an option or saw a rush
        event (else sampled every ``sample_every`` acts)."""
        t0 = time.perf_counter()
        self._player = player
        self.n_acts += 1
        try:
            self._decision(player, obs, out, dt)
        finally:
            self.wall_s += time.perf_counter() - t0

    def _decision(self, p: Any, obs: Any, out: Sequence[Any], dt: float) -> None:
        now = int(obs.tick)
        if self._heads is None:
            from bloonsim.opponent.instant import IntervalHeads

            self._heads = IntervalHeads(self.gd if self.gd is not None else getattr(p, "_gd", None))
        self._sends = self._heads.entries(obs) if hasattr(obs, "own_field_sends") else ()  # every act, tick order
        # a decision ran at this act: _act set the next think tick from now (an early return leaves it), or the
        # spend decision stamped the tick (ScriptedBasePlayer's spend path does not call _trace_spend)
        decided = (getattr(p, "_spend_tick", None) == now
                   or int(getattr(p, "_next_think", -1)) == now + max(1, int(p.cfg.think_every_ticks)))
        thinks = list(p.thinks[self._n_thinks:])
        self._n_thinks = len(p.thinks)
        curve = list(p.kill_curve[self._n_curve:])
        self._n_curve = len(p.kill_curve)
        events = [dict(e) for e in p.rush_events[self._n_events:]]
        self._n_events = len(p.rush_events)
        orders = list(p.orders[self._n_orders:])
        self._n_orders = len(p.orders)
        # think_mode="deferred" (branch live-async): the thinks this act launched and those it cancelled
        launched = list(getattr(p, "act_launched", ()) or ())
        gone = getattr(p, "think_cancelled", None) or []
        cancelled = list(gone[self._n_cancelled:])
        self._n_cancelled = len(gone)
        spend = getattr(p, "_spend_rec", None)
        if spend is not None and spend.get("tick") != now:
            spend = None
        # the arbiter's rows of this decision (candidates / choices / holds; ``SearchPlayer._record_decision``):
        # None for a player without the candidate list (``ScriptedBasePlayer``) or when no decision ran
        arb = getattr(p, "_arb_rec", None)
        if arb is not None and arb.get("tick") != now:
            arb = None
        pending = getattr(p, "_option_pending", None)
        options = self._options(p, orders, list(pending or ()))
        margin = arb.get("margin") if arb is not None else None  # [train-macro] boundary decisions only
        # [dec-rush] the always-on kill scan's row of this decision (behaviour ``kill.scan``; None otherwise): every
        # decision with one is recorded (one line per decision: the best candidate, lives it takes, the verdict)
        scan = getattr(p, "_kill_scan_row", None)
        if scan is not None and scan.get("tick") != now:
            scan = None
        plan = arb.get("plan") if arb is not None else None  # [overhaul v2] a planning decision
        worth = bool(thinks or spend or events or options or launched or cancelled or margin is not None
                     or scan is not None or plan is not None or (decided and any(getattr(x, "kind", "") != "collect" for x in out)))
        if not decided or (not worth and not (self.sample_every and self.n_acts % self.sample_every == 0)):
            return
        if pending:
            pending.clear()  # drained into this record (rows of a skipped act wait for the next record)
        rec = DecisionRecord(ids={"match_id": self.match_id, "decision_id": f"t{now}", "tick": now,
                                  "player": getattr(p, "name", None), "side": int(obs.player),
                                  "map": getattr(self._info, "map_name", None), "seed": self.seed},
                             versions=dict(self.versions), state=self._state(p, obs),
                             thinks=[self._think(t, curve) for t in thinks] + [self._cancelled(t) for t in cancelled],
                             candidates=[dict(c) for c in arb["candidates"]] if arb is not None else [],
                             choices=self._choices(p, obs, out, spend, arb), options=options,
                             status=self._status(p, obs), latency={"act_wall_ms": round(dt * 1000.0, 3)},
                             spend=dict(spend) if spend is not None else None, events=events, orders=orders,
                             thinks_launched=[t.query_id for t in launched] if launched else None,
                             margin=margin, optype=arb.get("optype") if arb is not None else None,
                             kill_scan=dict(scan) if scan is not None else None,
                             plan=dict(plan) if plan is not None else None)
        self.n_decisions += 1
        self.sink.write(rec.to_dict())

    def _state(self, p: Any, obs: Any) -> dict[str, Any]:
        now = int(obs.tick)
        me, opp = obs.me, obs.opponent
        # M6: a head of unknown first tick (an interval spawn modifier) read through the logger's IntervalHeads
        sends = self._sends if self._sends is not None else getattr(obs, "own_field_sends", ())
        recent = [list(e) for e in sends if int(e[0]) >= now - 480]
        est = None
        model = getattr(p, "model", None)
        if model is not None:
            try:
                from bloonsim.opponent.cash_model import live_estimate

                e = live_estimate(model, p.scfg)
                if e is not None:
                    est = {"cash": _r(e.cash), "lo": _r(e.lo), "hi": _r(e.hi), "income": _r(e.income),
                           "regime": e.regime, "source": e.source, "preset": e.preset}
            except Exception:  # noqa: BLE001 - reporting only
                est = None
        pend = sum(float(x.cost) for x in getattr(p, "_pending", ()))
        return {"tick": now, "round": int(obs.round), "phase": obs.round_phase,
                "next_round_in": _r(obs.next_round_in), "next_income_in": _r(obs.next_income_in),
                "me": {"cash": _r(me.cash), "pending_cost": _r(pend), "income": _r(me.income), "lives": me.lives,
                       "powers": _powers(me.powers), "board": _board(obs.my_board),
                       "queue_len": len(obs.opponent_board.incoming_sends or ())
                       if obs.opponent_board.incoming_sends is not None else None},
                "them": {"cash": _r(opp.cash), "income": _r(opp.income), "lives": opp.lives, "cash_est": est,
                         "powers": _powers(opp.powers), "board": _board(obs.opponent_board),
                         "queue_len": len(obs.my_board.incoming_sends or ())
                         if obs.my_board.incoming_sends is not None else None},
                "own_field_sends": recent, "waves_recent_classes": sorted({str(e[1]) for e in recent})}

    @staticmethod
    def _role(t: Any) -> str:
        """A ``ThinkRecord``'s fork role: its kind, with a threat think split into threat / event / survive."""
        if t.kind != "threat":
            return str(t.kind)
        return "survive" if "[survive check" in t.outcome else "event" if "[rush event" in t.outcome else "threat"

    @classmethod
    def _think(cls, t: Any, curve: Sequence[dict[str, Any]]) -> dict[str, Any]:
        kind = t.kind
        role = cls._role(t)
        d = {"kind": kind, "role": role, "query_id": f"{role}@{t.tick}", "tick": t.tick, "round": t.round,
             "forks": t.forks, "ticks": t.ticks, "max_fork_ticks": t.max_fork_ticks,
             "wall_ms": round(t.wall_s * 1000.0, 3), "complete": not ("unresolved (" in t.outcome
                                                                       or "exhausted" in t.outcome),
             "stopped_by_deadline": None, "applies_at": None, "answer": t.outcome, "cash_regime": t.cash_regime}
        if kind == "curve":
            d["curve"] = [{k: v for k, v in c.items() if k != "forks"} for c in curve if c.get("tick") == t.tick]
        if kind == "econ" and getattr(t, "econ", None):  # the economy planner (ECONOMY_PLANNER §4)
            d.update({k: v for k, v in t.econ.items() if k not in ("tick", "round", "forks")})
        if getattr(t, "ready_tick", None) is not None:  # think_mode="deferred": the ticket's ticks (live-async)
            d.update(query_id=t.query_id or d["query_id"], launch_tick=t.launch_tick, ready_tick=t.ready_tick,
                     finish_tick=t.finish_tick, late_ticks=t.late_ticks, cancelled=False, run_ms=t.run_ms,
                     wait_ms=t.wait_ms, applies_at=t.ready_tick)
        return d

    @staticmethod
    def _cancelled(tk: Any) -> dict[str, Any]:
        """A deferred think cancelled by a rush event before it was applied (``thinks.ThinkTicket``)."""
        kind = {"event": "threat", "survive": "threat", "counter": "kill"}.get(tk.kind, tk.kind)
        return {"kind": kind, "role": {"counter": "kill"}.get(tk.kind, tk.kind), "query_id": tk.query_id, "tick": tk.launch_tick,
                "launch_tick": tk.launch_tick, "ready_tick": tk.ready_tick, "finish_tick": None, "late_ticks": None,
                "cancelled": True}

    @staticmethod
    def _choices(p: Any, obs: Any, out: Sequence[Any], spend: dict[str, Any] | None,
                 arb: dict[str, Any] | None = None) -> dict[str, Any]:
        """``emitted`` and ``holds`` from the arbiter's rows of this decision (``Choice.as_dict`` with the action's
        gate; ``HoldAction`` rows: amount, until, reason, source, gate); without an arbiter row (a player with its
        own spend path) the legacy derivation: one row per issued match action, the holds from the option state."""
        if arb is not None:
            return {"emitted": [dict(c) for c in arb["choices"] if c.get("kind") != "collect"],
                    "holds": [dict(h) for h in arb["holds"]], "eco_held": spend.get("eco_held") if spend else "",
                    "held": list(spend.get("held", ())) if spend else []}
        emitted = [{"kind": getattr(x, "kind", None), "key": type(getattr(x, "action", x)).__name__,
                    "cost": _r(getattr(x, "cost", 0.0)), "actions": [type(getattr(x, "action", x)).__name__],
                    "gate": None}
                   for x in out if getattr(x, "kind", "") != "collect"]
        holds: list[dict[str, Any]] = []
        need = getattr(p, "_need", None)
        if need is not None and need.state == "hold":
            holds.append({"amount": _r(max(0.0, float(need.cand.cost) - float(need.spent))),
                          "until": int(need.needed_by) - int(p.scfg.fix_lead_ticks), "reason": "fix",
                          "source": need.source, "key": need.cand.label})
        h = getattr(p, "_kill_hold", None)
        if h is not None:
            holds.append({"amount": _r(h.get("cost")), "until": h.get("ready"), "reason": "save_for_kill",
                          "source": "curve", "key": h.get("key")})
        kp = getattr(p, "_kill_pending", None)
        if kp is not None:
            holds.append({"amount": _r(kp.get("cost")), "until": kp.get("payout_tick"), "reason": "kill_pending",
                          "source": "kill", "key": kp["plan"].key})
        k = getattr(p, "_kill", None)
        if k is not None and k.sends:
            holds.append({"amount": None, "until": k.expires, "reason": "kill_order_rest", "source": "kill",
                          "key": k.label})
        return {"emitted": emitted, "holds": holds, "eco_held": spend.get("eco_held") if spend else "",
                "held": list(spend.get("held", ())) if spend else []}

    @staticmethod
    def _status(p: Any, obs: Any) -> dict[str, Any]:
        need = getattr(p, "_need", None)
        h = getattr(p, "_kill_hold", None)
        kp = getattr(p, "_kill_pending", None)
        c = getattr(p, "_counter", None)
        k = getattr(p, "_kill", None)
        pol = getattr(p, "reactions", None)
        now = int(obs.tick)
        return {
            "threat_status": getattr(p, "_threat_status", ""), "threat_safe": bool(getattr(p, "_threat_safe", False)),
            "kill_hot": bool(getattr(p, "_kill_hot", False)),
            "responding": bool(pol.responding_at(now)) if pol is not None else False,
            "armed": "+".join(r.key for r in pol.armed) if pol is not None and pol.armed else "none",
            "danger_until": int(getattr(p, "_danger_until", -1)),
            "need": {"label": need.cand.label, "cost": _r(need.cand.cost), "needed_by": int(need.needed_by),
                     "state": need.state, "source": need.source, "plans": list(need.plans),
                     "spent": _r(need.spent)} if need is not None else None,
            "kill_hold": {"key": h["key"], "cost": _r(h["cost"]), "level": h["level"], "ready": h["ready"],
                          "released": h.get("released")} if h is not None else None,
            "kill_pending": {"key": kp["plan"].key, "cost": _r(kp["cost"]), "payout_tick": kp["payout_tick"]}
            if kp is not None else None,
            "counter": {"key": c["res"].best.plan.key, "mode": c.get("mode"), "verified": bool(c.get("verified")),
                        "expires": c.get("expires")} if c is not None and c.get("res") is not None
            and c["res"].best is not None else None,
            "kill_order": {"label": k.label, "cost": _r(k.cost), "issued": k.issued, "remaining": len(k.sends),
                           "expires": k.expires, "boosted": k.boosted} if k is not None else None,
            "next_threat": int(getattr(p, "_next_threat", 0)), "next_kill": int(getattr(p, "_next_kill", 0)),
        }

    # ---- option rows (ALPHAGO_METHODS_SCOPING §2b) ----
    @staticmethod
    def _snapshot(p: Any) -> dict[str, dict[str, Any]]:
        """The parameters of the options open on the player now, by option key (the key of the player's option
        rows: ``fix:<label>``, ``send:<label>``, ``hold:kill:<plan>``, ``pending:<plan>``)."""
        snap: dict[str, dict[str, Any]] = {}
        need = getattr(p, "_need", None)
        if need is not None:
            snap[f"fix:{need.cand.label}"] = {"cost": _r(need.cand.cost), "needed_by": int(need.needed_by),
                                              "source": need.source, "plans": list(need.plans),
                                              "created": int(need.created), "kind_": need.cand.kind}
        k = getattr(p, "_kill", None)
        if k is not None:
            snap[f"send:{k.label}"] = {"cost": _r(k.cost), "created": int(k.created), "expires": int(k.expires),
                                       "boost": bool(k.boost), "sends": k.issued + len(k.sends),
                                       "sells": len(k.sells), "source": k.source}
        h = getattr(p, "_kill_hold", None)
        if h is not None:
            snap[f"hold:kill:{h['key']}"] = {"cost": _r(h["cost"]), "level": h["level"], "ready": h["ready"],
                                             "created": h["created"], "source": "curve"}
        kp = getattr(p, "_kill_pending", None)
        if kp is not None:
            snap[f"pending:{kp['plan'].key}"] = {"cost": _r(kp["cost"]), "payout_tick": kp["payout_tick"],
                                                 "created": kp["created"], "source": "pending"}
        return snap

    def _options(self, p: Any, orders: Sequence[str], pending: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """The option rows of this decision: the player's own rows (``SearchPlayer._option_row``: written at the
        exact start / end of a fix need, a kill order, a save-for-kill hold, a pending kill, with the ``GateRef``
        that licensed the option and the outcome text at termination), each with the option's parameters from the
        state snapshot (the current one for a start, the previous one for an end; a fix's gate also lists the
        failing plans) and the order lines of this decision that name it."""
        cur = self._snapshot(p)
        prev = self._options_prev
        self._options_prev = cur
        rows: list[dict[str, Any]] = []
        for o in pending:
            key = str(o.get("key"))
            label = key.split(":", 1)[-1] if o.get("kind") != "hold" else key.split(":", 2)[-1]
            snap = (cur.get(key) if o.get("event") == "start" else prev.get(key)) or cur.get(key) or prev.get(key)
            params = {**(snap or {}), **(o.get("params") or {})} or None  # the row's own parameters win
            gate = dict(o["gate"]) if o.get("gate") else None
            if params is not None:
                if gate is not None:
                    gate.setdefault("source", params.get("source"))
                    if o.get("kind") == "fix":
                        gate["plans"] = params.get("plans")
                params = {k: v for k, v in params.items() if k != "source"}
            rows.append({"event": o.get("event"), "kind": o.get("kind"), "key": key, "tick": o.get("tick"),
                         "round": o.get("round"), "params": params, "gate": gate, "outcome": o.get("outcome") or "",
                         "cost": o.get("cost"), "orders": [x for x in orders if label in x]})
        return rows


__all__ = ["BEHAVIOUR_FIELDS", "DecisionLogger", "DecisionRecord", "FileSink", "ForkRecord", "JsonlWriter",
           "KILL_MAP", "LogSink", "MemorySink", "POLICY_BLOCKS", "PositionRecord", "ROLES", "SCHEMA", "VOLATILE",
           "VULN_MAP", "behaviour_hash", "canonical_json", "clean", "compute_hash", "diff_records", "engine_stamp",
           "git_ref", "iter_log", "opponent_model_hash", "read_log", "record_key", "spot_margin_of", "strip_volatile",
           "typed", "versions"]
