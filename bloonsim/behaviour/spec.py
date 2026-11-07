"""Behaviour: the decision player's versioned parameter vector plus optional numpy score functions, one immutable
object per match (branch ``act-behaviour``; action space scoping §1.3, §2.1, §2.3, §2.4 (doc removed 2026-11-06);
DESIGN.md "Behaviour").

    b = load_behaviour("default")            # behaviour/behaviours/default.json (+ default.npz weights when present)
    b.params["plan_prior.speed_w"]           # every block of the file flattened to dotted keys -> scalar
    b.fns.get("plan_prior")                  # a ScoreFn (numpy float32) when the weights file has one, else absent:
                                             # LinearScoreFn (<hook>.w/.b), nets.MLPScoreFn / nets.NetBundle
                                             # (<hook>/<net>/l<i>.w|b + <hook>/__spec__; doc removed 2026-11-06)
    b.hash                                   # sha256 of the canonical JSON (doc / note keys dropped) + weight bytes
    b.hooks.fix_rank(candidates)             # the nine hooks (CheapPrior): today's rules unless a param / fn says else
    b.lines                                  # map -> hash of loadout/plans/<map>.json (stamped, not in b.hash)

**What is a behaviour** (scoping §1.3 classes): the *behaviour* parameters, i.e. what the player does given the
verdicts: the spend arbitration scalars, the early defence / counter-rush rules, the leak tolerance table, the
reaction preference prices and the power policy, the plan / threat ordering priors, the eco choice, the fix candidate
order, the placement source, the arbiter kind. **What is not**: the compute budgets and cadences (``SearchConfig``,
``ComputeConfig`` in the docs), the opponent model (``bounds.json`` presets + fit, the dataset priors) and the exact
semantics (the engine, ``rushes.dispatch``, the verdict rules, the gates, B4a). A behaviour can reorder what a
finder tries and reprice what the arbiter prefers; it cannot create an ungated action, skip a think, lower a budget
or raise the tolerance from round 22 above 0 (:func:`load_behaviour` refuses that file).

**Hooks** (one method each on :class:`CheapPrior`, reached as ``behaviour.hooks``; the default reproduces today's
rule exactly, so the default behaviour changes no decision):

| hook | read by | default |
|---|---|---|
| ``plan_prior`` | ``rushes.Lattice`` (``prior=``: the kill gate, kill / curve thinks, threat lattices, the anytime loop) | ``rushes._score`` with ``speed_w`` 0.25, ``boost_mult`` 1.15 |
| ``threat_prior`` | ``player._vc_threat_list`` (anytime loop) | ``verdicts.order_threats`` (p_rush, then cost) |
| ``reaction_price`` | ``reactions.reaction_catalogue`` through the ``ReactionConfig`` price fields | 10 + rank + scarcity / 1 / 2 / 50 + n / 20 + cost / 100 + 10 n |
| ``fix_rank`` | ``player._defence_candidates`` | (cost, label) |
| ``eco_choice`` | ``scripted._eco_sends``, ``actions.eco_options`` | the line's ``EcoPolicy`` (throughput, 0.035, 5 per decision) |
| ``hold_value`` | ``margin_policy()``: ``actions.MarginArbiter.get_policy`` (train-value: a :class:`NetPolicy` over the ``margin_v1`` bundle; the priority arbiter *is* the rung order) | the rung numbers (``PriorityPolicy``) |
| ``power_value`` | ``reactions.power_price`` | the catalogue price (keep-last / reserve stay gates) |
| ``spot_rank`` | ``scripted._choose_spot`` (+ ``spot_rank.book`` picks the book file, ``spot_rank.targeting`` the mode) | the first legal candidate: explicit, book, SpotPlanner |
| ``line_proposal`` | offline: ``planner.search_lines(behaviour=)`` (``planner.mutate``'s ops; empty = the ``ops`` argument) | ``OPS_SMALL`` |
| ``optype`` | ``SearchPlayer`` (train-optype-hooks: the type posterior, ``optype.*`` params; ``optype_hooks``) | off (``optype.enabled`` absent) |

**Plain keys** (read with ``behaviour.get(key, default)``; absent from ``default.json``, so champion 0 is unchanged):

| key | read by | default |
|---|---|---|
| ``eco.above_fix_hold`` | ``actions.PriorityArbiter._margin``: a fix need in its ``hold`` state no longer blocks eco (rung 6 sends from the free cash above the fix ``HoldAction``; a fix being bought still blocks) | False |
| ``eco.in_danger`` | ``actions.PriorityArbiter._margin``: the no-fix danger pause no longer blocks eco | False |
| ``eco.floor`` | ``actions.PriorityArbiter._eco_floor``: the eco window's sends up to its quota (``EcoPolicy.sends_per_round``) go out right after the reactions, before every hold, except while sends are on our field (an event re-check's danger pause or fix need) or a kill order is out; no quota, no floor | False |
| ``threat.classes`` | ``player._prep_threat`` -> ``thinks.run_threat`` (``decision/threats.py``): the failing plans of a threat think are classed *watch* (outside the pro rush profile: no hold), *must* (the opponent's cash now affords it: pre-empt, or react with ``threat.react``) or *hold_by* (affordable only after more payouts: the fix deadline moves to that payout); the fix search runs for the pre-empted and later plans, nothing to act on = no fix and no danger pause; one ``mode: class`` vuln trace row per failing plan | False |
| ``threat.react`` | ``threats.classify``: a *must* plan whose no-reaction fork first leaks at least ``latency_ticks`` + ``threat.react_margin_ticks`` after its first spawn is *react*: its fix need waits in the ``react`` state (no hold, no buy) until a rush event makes it due | False |
| ``threat.react_margin_ticks`` | ``threats.classify``: the react window's margin over ``SearchConfig.latency_ticks`` | 60 |
| ``threat.profile_pct`` | ``threats.classify`` -> ``profiles.RushProfile.outside``: *watch* when fewer than this % of the round's pro rushes are of the plan's family or reach its size (cost / opponent income) | 10.0 |
| ``threat.profile_min_rushes`` | ``profiles.RushProfile.pooled``: a round with fewer pro rushes is pooled with its neighbours; never enough = never *watch* | 20 |
| ``threat.profile`` | ``profiles.load_profile``: the rush profile file (``""`` = ``rush/rush_profile.json``) | "" |
| ``leak_tolerance.source`` | ``player._tolerance``, ``propos.score_vuln``: ``"profile"`` = the per-round p75 of the lives pros lose (``RushProfile.tolerance_table``, 0 from round 22) replaces ``leak_tolerance.lives`` | "table" |
| ``threat.rng_samples`` | ``thinks.run_query`` (THREAT / THREAT_EVENT / SURVIVE), ``propos.score_vuln``, the harness ``versions`` stamp: the threat verdicts' vote size; 0 = the compute preset's ``rng_samples`` | 0 |
| ``threat.vote`` | ``queries._vote_threat``: ``"strict"`` (a hold holds in K - 1 of K samples and dies in none) or ``"majority"`` (held / not held by the majority, the failing plans re-forked too) | "strict" |
| ``eco.target`` | ``actions.PriorityArbiter._eco_floor`` (``_eco_target_floor``): ``"p25"`` / ``"p50"`` / ``"p75"`` turns the floor on with the licence ``max(quota left, income deficit)``, the deficit = the eco sends that bring ``income`` to that quantile of the pro income curve (``decision/income_curve.json``) at the next round's start, flat from the file's ``flat_from_round``; quota sends gate ``eco/floor/quota``, the rest ``eco/floor/target`` (the window's first option, or with the window off the round's pro ``eco_send`` / the best income per dollar); same stand-downs as ``eco.floor`` | absent (off: the quota floor alone) |

**Aliases.** The behaviour-class fields of ``SearchConfig`` (:data:`ALIASES`) are pass-through aliases:
:func:`behaviour_for` loads ``SearchConfig.behaviour`` and overlays every alias field whose value differs from the
dataclass default (so ``preset("default,kill_save_payouts=0")`` and ``--ablate kill_save_payouts=0`` keep working)
plus the ``b:<param>=<value>`` overrides of ``preset``; :func:`apply_behaviour` writes the behaviour's values back
into those fields, so every ``cfg.<field>`` read in the player sees the behaviour. An overlaid behaviour is a new
object with a new hash and the name ``<name>+<k>=<v>,...``.

**Determinism (§2.3).** The file is read once per path, float32 numpy inference only, no ``random`` / ``time``, no
``hash()``; the hash is the same in every process (tested).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.behaviour.config import SearchConfig

#: the behaviour files (``behaviour/behaviours``; in ``decision/behaviours`` until 2026-11-07)
BEHAVIOURS_DIR = Path(__file__).with_name("behaviours")
#: the stored lines (``loadout/plans``, ``loadout.lines.PLANS_DIR``; in ``decision/plans`` until 2026-11-07)
PLANS_DIR = Path(__file__).parent.parent / "loadout" / "plans"
HOOKS: tuple[str, ...] = ("plan_prior", "threat_prior", "reaction_price", "fix_rank", "eco_choice", "hold_value",
                          "power_value", "spot_rank", "line_proposal", "optype")
#: keys of the JSON that are documentation, not behaviour (dropped from the hash)
DOC_KEYS: frozenset[str] = frozenset({"doc", "note", "notes"})
#: the round from which the leak tolerance must be 0 (scoping §2.4: a MOAB-class leak is a loss; never learnable)
TOLERANCE_ZERO_FROM_ROUND = 22
#: ``SearchConfig`` field -> behaviour param (scoping §2.1 "SearchConfig behaviour fields")
ALIASES: dict[str, str] = {
    "kill_save_payouts": "spend.kill_save_payouts", "kill_curve_plans": "spend.kill_curve_plans",
    "kill_pending_reserve": "spend.kill_pending_reserve", "kill_order_s": "spend.kill_order_s",
    "fix_candidates": "spend.fix_candidates", "fix_plan_discount": "spend.fix_plan_discount",
    "fix_max_plan_steps": "spend.fix_max_plan_steps", "fix_cash_payouts": "spend.fix_cash_payouts",
    "fix_lead_ticks": "spend.fix_lead_ticks", "defence_order_s": "spend.defence_order_s",
    "counter_rush": "spend.counter_rush", "counter_rush_wait_s": "spend.counter_rush_wait_s",
    "counter_rush_min_lives": "spend.counter_rush_min_lives", "counter_rush_race": "spend.counter_rush_race",
    "counter_rush_race_margin_ticks": "spend.counter_rush_race_margin_ticks",
    "early_defence_round": "spend.early_defence_round", "kill_defender_delay_q": "spend.kill_defender_delay_q",
    "react_gate_frac": "react.gate_frac", "react_min_rbe": "react.min_rbe", "react_window_s": "react.window_s",
    "react_on_leak": "react.on_leak", "react_kinds": "react.kinds", "react_default": "react.default",
    "react_trigger": "react.trigger", "react_eco_lookback_s": "react.eco_lookback_s",
    "leak_tolerance_lives": "leak_tolerance.lives",
}
#: the ``bounds.json`` blocks that moved into the behaviour file (``bounds.load_bounds`` still serves them)
POLICY_BLOCKS: tuple[str, ...] = ("leak_tolerance", "spend_policy", "power_policy", "lattice_policy")


# ------------------------------------------------------------------------------------------------------------------
# score functions (numpy float32 only)
# ------------------------------------------------------------------------------------------------------------------

class ScoreFn(Protocol):
    """``score(features: float32[n, k]) -> float32[n]``; ``model_hash`` identifies the weights."""

    model_hash: str

    def score(self, features: np.ndarray) -> np.ndarray: ...


@dataclass(frozen=True, slots=True)
class LinearScoreFn:
    """``features @ w + b`` in float32 (the one ScoreFn kind of this branch; a net is another class with the same
    protocol). Weights come from the behaviour's ``.npz`` as ``<hook>.w`` (float32[k]) and ``<hook>.b`` (scalar)."""

    w: np.ndarray
    b: float
    model_hash: str

    def score(self, features: np.ndarray) -> np.ndarray:
        x = np.asarray(features, dtype=np.float32)
        if x.ndim == 1:
            x = x[None, :]
        if x.shape[1] != self.w.shape[0]:
            raise ValueError(f"score function expects {self.w.shape[0]} features, got {x.shape[1]}")
        return (x @ self.w + np.float32(self.b)).astype(np.float32)


def _fns_from_npz(path: Any) -> tuple[dict[str, Any], bytes]:
    """The score functions of a weights file (a path or a binary file object) and the bytes hashed for them (every
    array sorted by name: name + float32 data, a ``<hook>/__spec__`` array as its uint8 bytes). Legacy ``<hook>.w`` /
    ``<hook>.b`` keys build a :class:`LinearScoreFn`; ``<hook>/<net>/l<i>.w|b`` + ``<hook>/__spec__`` build an
    ``nets.MLPScoreFn`` (kind ``score``) or an ``nets.NetBundle`` (any other kind; ``behaviour/nets.py``)."""
    from bloonsim.behaviour.nets import net_fns_from_arrays, weights_digest

    source = Path(path).name if isinstance(path, (str, Path)) else str(getattr(path, "name", "<weights>"))
    with np.load(path, allow_pickle=False) as z:
        arrays = {str(k): np.asarray(z[k]) for k in z.files}
    digest = weights_digest(arrays)
    out: dict[str, Any] = dict(net_fns_from_arrays(arrays, HOOKS, source=source))
    if "optype" in out:  # [train-optype-hooks] the classify bundle as the posterior's ClassifyFn (plan §4.5)
        from bloonsim.behaviour.optype import ClassifyFn

        out["optype"] = ClassifyFn.from_bundle(out["optype"])
    for name, arr in arrays.items():
        if "/" in name or not name.endswith(".w"):
            continue
        hook = name[:-2]
        if hook not in HOOKS:
            raise ValueError(f"{source}: weights for unknown hook {hook!r}")
        w = np.asarray(arr, dtype=np.float32).reshape(-1)
        b = float(np.asarray(arrays.get(hook + ".b", 0.0), dtype=np.float32).reshape(-1)[0])
        mh = hashlib.sha256(w.tobytes() + np.float32(b).tobytes()).hexdigest()[:16]
        out[hook] = LinearScoreFn(w=w, b=b, model_hash=mh)
    return out, digest


# ------------------------------------------------------------------------------------------------------------------
# the plan prior (a hashable value the lattice memo can key on)
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class PlanPrior:
    """The ``plan_prior`` hook as a value: the formula's parameters, or a score function (``fn``; ``fn_hash`` keeps
    two priors with different weights apart in the lattice memo). ``score(pairs, boost)`` is what
    ``rushes.Lattice`` writes into ``RushPlan.prior``; ``order_plans`` sorts by it under the coverage floor.

    The learned fork order (``train-prior``, ``behaviour/forkprior.py``, prior notes (doc removed 2026-11-06)): ``mode``
    ``"formula"`` (main's order: the fields below are at their defaults), ``"learned"`` (``Lattice.plans`` reorders
    the cut list by ``net`` over ``plan_features || ctx`` below the ``floor``) or ``"shadow"`` (the order kept, the
    learned score logged in ``RushPlan.prior``). ``net`` is the learned score function (``fns["plan_prior"]``, an
    ``nets.MLPScoreFn``); in those modes ``fn`` is None, so the cheap order is the formula's (and the native lattice
    build still runs). ``ctx`` is the board context (``forkprior.context_features``) set by :meth:`bind`; it is
    compared and hashed, so the lattice memo and the plan cache key on it. Unbound (``ctx`` None) = ``formula``.

    [train-optype-hooks] ``mode`` ``"typed"`` (the threat lattice only, ``optype.order``; :meth:`CheapPrior.
    typed_prior`): ``net`` is an ``optype_hooks.TypedOrder`` (the per-type rush family tables mixed by the posterior),
    ``ctx`` the posterior's top type and ``p`` rounded to 2 decimals (set at construction: :meth:`bind` keeps it),
    ``fn_hash`` the tables' sha16; the formula fields are main's, so the cheap order and the cut list are the
    untyped ones and ``Lattice.plans`` reorders the cut list under ``floor``."""

    speed_w: float = 0.25
    boost_mult: float = 1.15
    fn_hash: str = ""
    fn: Any = field(default=None, compare=False, hash=False, repr=False)
    mode: str = field(default="formula", repr=False)
    floor: str = field(default="tags", repr=False)
    ctx: tuple[float, ...] | None = field(default=None, repr=False)
    net: Any = field(default=None, compare=False, hash=False, repr=False)

    def bind(self, ctx: Sequence[float] | None) -> "PlanPrior":
        """This prior with the board context ``ctx`` (a ``formula`` prior is returned as is: nothing reads it; a
        ``typed`` one too: its ``ctx`` is the posterior's, not the board's)."""
        if self.mode in ("formula", "typed"):
            return self
        c = None if ctx is None else tuple(float(x) for x in ctx)
        if c == self.ctx:
            return self
        from dataclasses import replace

        return replace(self, ctx=c)

    def score(self, pairs: Sequence[tuple[Any, int]], boost: str) -> float:
        rbe = sum(v.rbe * n for v, n in pairs)
        cost = sum(v.cost * n for v, n in pairs)
        speed = sum(v.speed * v.rbe * n for v, n in pairs) / max(1, rbe)
        if self.fn is not None:
            return float(self.fn.score(plan_features(pairs, boost))[0])
        s = (rbe / max(cost, 1.0)) * (1.0 + self.speed_w * (speed - 1.0)) * math.sqrt(max(rbe, 1))
        return s * (self.boost_mult if boost != "none" else 1.0)


def plan_features(pairs: Sequence[tuple[Any, int]], boost: str) -> np.ndarray:
    """The ``plan_prior`` feature row (float32): RBE per $, RBE-weighted speed, sqrt(RBE), boosted, cost / 1000,
    sends, camo share, regrow share."""
    rbe = sum(v.rbe * n for v, n in pairs)
    cost = sum(v.cost * n for v, n in pairs)
    n_sends = sum(n for _, n in pairs)
    speed = sum(v.speed * v.rbe * n for v, n in pairs) / max(1, rbe)
    camo = sum(n for v, n in pairs if getattr(v, "camo", False)) / max(1, n_sends)
    regrow = sum(n for v, n in pairs if getattr(v, "regrow", False)) / max(1, n_sends)
    return np.array([[rbe / max(cost, 1.0), speed, math.sqrt(max(rbe, 1)), 1.0 if boost != "none" else 0.0,
                      cost / 1000.0, float(n_sends), camo, regrow]], dtype=np.float32)


def threat_features(plans: Sequence[Any]) -> np.ndarray:
    """The ``threat_prior`` feature rows: cost / 1000, RBE / 1000, level, boosted, sends."""
    return np.array([[float(p.cost) / 1000.0, float(p.rbe) / 1000.0, float(p.level),
                      1.0 if p.boost != "none" else 0.0, float(len(p.sends))] for p in plans], dtype=np.float32)


def eco_features(options: Sequence[Any], knowledge: Any) -> np.ndarray:
    """The ``eco_choice`` feature rows: cost / 100, income change, queue occupancy s, income per $."""
    rows = []
    for o in options:
        occ = knowledge.send_occupancy_s.get(o.bloonset, 1.0) if knowledge is not None else 1.0
        rows.append([float(o.cost) / 100.0, float(o.income_change), float(occ),
                     float(o.income_change) / max(float(o.cost), 1e-6)])
    return np.array(rows, dtype=np.float32)


# ------------------------------------------------------------------------------------------------------------------
# the behaviour
# ------------------------------------------------------------------------------------------------------------------

def _flatten(d: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if k in DOC_KEYS or k in ("version", "name"):
            continue
        key = f"{prefix}{k}"
        if isinstance(v, Mapping):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = tuple(v) if isinstance(v, list) else v
    return out


def _strip_docs(d: Any) -> Any:
    if isinstance(d, Mapping):
        return {k: _strip_docs(v) for k, v in d.items() if k not in DOC_KEYS}
    if isinstance(d, (list, tuple)):
        return [_strip_docs(v) for v in d]
    return d


def canonical_json(data: Mapping[str, Any]) -> str:
    """The hashed form: doc / note keys dropped, sorted keys, no whitespace, ASCII."""
    return json.dumps(_strip_docs(data), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _set_nested(d: dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    cur = d
    for p in parts[:-1]:
        nxt = cur.get(p)
        if not isinstance(nxt, dict):
            nxt = cur[p] = {}
        cur = nxt
    cur[parts[-1]] = value


def _coerce(value: Any, like: Any) -> Any:
    """A string override typed like the current value (None: bool / int / float / str by its spelling)."""
    if not isinstance(value, str):
        return value
    s = value.strip()
    if isinstance(like, bool) or (like is None and s.lower() in ("true", "false", "yes", "no", "on", "off")):
        return s.lower() in ("1", "true", "yes", "on")
    if isinstance(like, int) and not isinstance(like, bool):
        return int(s)
    if isinstance(like, float):
        return float(s)
    if like is None:
        if s.lower() in ("none", "null"):
            return None
        for conv in (int, float):
            try:
                return conv(s)
            except ValueError:
                pass
    return s


@dataclass(frozen=True, eq=False, slots=True)
class Behaviour:
    """See the module docstring. Build with :func:`load_behaviour` / :func:`behaviour_for`."""

    name: str
    version: int
    params: Mapping[str, Any]
    fns: Mapping[str, Any]
    lines: Mapping[str, str]
    hash: str
    #: the nested data the hash was computed from (for :meth:`with_params`; a private copy, treated as read-only)
    data: dict[str, Any] = field(repr=False)
    weights: bytes = field(default=b"", repr=False)
    hooks: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "hooks", CheapPrior(self))

    # ---- access ----
    def get(self, key: str, default: Any = None) -> Any:
        return self.params.get(key, default)

    def block(self, prefix: str) -> dict[str, Any]:
        """The params under ``prefix`` as a nested dict (``block("power_policy")``)."""
        out: dict[str, Any] = {}
        pre = prefix + "."
        for k, v in self.params.items():
            if k.startswith(pre):
                _set_nested(out, k[len(pre):], v)
        return out

    @property
    def plan_prior(self) -> PlanPrior:
        return self.hooks.plan_prior

    def with_params(self, overrides: Mapping[str, Any], name: str | None = None) -> "Behaviour":
        """A new behaviour with ``overrides`` (dotted keys; strings typed like the current value) and a new hash."""
        if not overrides:
            return self
        data = json.loads(json.dumps(dict(self.data)))
        for k, v in overrides.items():
            _set_nested(data, k, _coerce(v, self.params.get(k)))
        nm = name or self.name + "+" + ",".join(f"{k}={data_get(data, k)}" for k in sorted(overrides))
        return _build(nm, data, dict(self.fns), self.weights, self.lines)

    def book(self) -> Mapping[str, Any] | None:
        """The opening book the placements come from: None = the packaged ``book.json`` (the player's default),
        the ``book_sim.json`` mapping for ``spot_rank.book = "simscore"``, the ``book_pro.json`` mapping (pro spots,
        ``maps_ai/probook.py``) for ``"pro"``; a missing pro book is an error, never a silent fallback."""
        src = str(self.get("spot_rank.book", "book"))
        if src == "book":
            return None
        from bloonsim.maps_ai import book as B

        if src == "pro":
            if not B.BOOK_PRO_PATH.is_file():
                raise FileNotFoundError(f"behaviour {self.name!r}: spot_rank.book = 'pro' but {B.BOOK_PRO_PATH} "
                                        f"is not built (python -m bloonsim.maps_ai.book build --pro)")
            return B.load_book(B.BOOK_PRO_PATH)
        return B.load_book(B.BOOK_SIM_PATH)

    def policy_blocks(self) -> dict[str, Any]:
        """The former ``bounds.json`` policy blocks in their old shape (``bounds.load_bounds`` compatibility)."""
        return {"leak_tolerance": self.block("leak_tolerance"),
                "spend_policy": {"early_defence_round": self.get("spend.early_defence_round"),
                                 "counter_rush_race_margin_ticks": self.get("spend.counter_rush_race_margin_ticks")},
                "power_policy": self.block("power_policy"), "lattice_policy": self.block("lattice_policy")}

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "hash": self.hash,
                "fns": {k: getattr(v, "model_hash", "") for k, v in self.fns.items()}, "lines": dict(self.lines)}


def data_get(data: Mapping[str, Any], key: str) -> Any:
    cur: Any = data
    for p in key.split("."):
        cur = cur[p]
    return cur


def _validate(name: str, data: Mapping[str, Any], params: Mapping[str, Any]) -> None:
    from bloonsim.behaviour.config import leak_tolerance as parse

    v = data.get("version")
    if not isinstance(v, int):
        raise ValueError(f"behaviour {name!r}: 'version' must be an int")
    table = params.get("leak_tolerance.lives")
    if table is not None and str(table).strip():
        for r in (TOLERANCE_ZERO_FROM_ROUND, TOLERANCE_ZERO_FROM_ROUND + 10, 60):
            if parse(str(table), r) != 0:
                raise ValueError(f"behaviour {name!r}: the leak tolerance from round {TOLERANCE_ZERO_FROM_ROUND} "
                                 f"must be 0 (got {parse(str(table), r)} at round {r}); not a learnable choice")
    if str(params.get("spot_rank.book", "book")) not in ("book", "simscore", "pro"):
        raise ValueError(f"behaviour {name!r}: spot_rank.book must be 'book', 'simscore' or 'pro'")
    for key, val in params.items():
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError(f"behaviour {name!r}: {key} is not finite")


def _build(name: str, data: Mapping[str, Any], fns: Mapping[str, Any], weights: bytes,
           lines: Mapping[str, str]) -> Behaviour:
    params = _flatten(data)
    _validate(name, data, params)
    h = hashlib.sha256(canonical_json(data).encode("utf-8"))
    if weights:
        h.update(b"\0npz\0")
        h.update(weights)
    return Behaviour(name=name, version=int(data["version"]), params=MappingProxyType(dict(params)),
                     fns=MappingProxyType(dict(fns)), lines=MappingProxyType(dict(lines)), hash=h.hexdigest(),
                     data=json.loads(json.dumps(dict(data))), weights=weights)


def line_hashes(plans_dir: Path = PLANS_DIR) -> dict[str, str]:
    """map -> sha256[:16] of ``loadout/plans/<map>.json`` (the stored lines a behaviour plays; stamped in the
    records, not part of the behaviour hash: a re-searched line is a different line, not a different behaviour)."""
    out: dict[str, str] = {}
    if plans_dir.is_dir():
        for p in sorted(plans_dir.glob("*.json")):
            out[p.stem] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out


_LOADED: dict[str, Behaviour] = {}


def resolve_path(name: str | Path) -> Path:
    """``"default"`` -> ``behaviour/behaviours/default.json``; a path (with a separator or ``.json``) as given."""
    s = str(name)
    if s.endswith(".json") or "/" in s or "\\" in s:
        return Path(s)
    return BEHAVIOURS_DIR / f"{s}.json"


def load_behaviour(name: str | Path = "default") -> Behaviour:
    """The behaviour of ``name`` (cached per resolved path; the weights file ``<stem>.npz`` next to it is optional)."""
    path = resolve_path(name)
    key = str(path.resolve()) if path.exists() else str(path)
    b = _LOADED.get(key)
    if b is not None:
        return b
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise FileNotFoundError(f"no behaviour {name!r} ({path}); have {sorted(available())}") from None
    fns: dict[str, Any] = {}
    weights = b""
    npz = path.with_suffix(".npz")
    if npz.exists():
        fns, weights = _fns_from_npz(npz)
    b = _build(str(data.get("name", path.stem)), data, fns, weights, line_hashes())
    _LOADED[key] = b
    return b


def available() -> list[str]:
    return sorted(p.stem for p in BEHAVIOURS_DIR.glob("*.json"))


def clear_cache() -> None:
    _LOADED.clear()


def behaviour_source(source: Any = None) -> Behaviour:
    """None -> the default behaviour; a :class:`Behaviour` as is; a name / path -> :func:`load_behaviour`."""
    if source is None:
        return load_behaviour("default")
    if isinstance(source, Behaviour):
        return source
    return load_behaviour(source)


# ------------------------------------------------------------------------------------------------------------------
# SearchConfig aliases
# ------------------------------------------------------------------------------------------------------------------

def behaviour_for(scfg: "SearchConfig") -> Behaviour:
    """The behaviour a ``SearchConfig`` names (``scfg.behaviour``) with its alias overrides (every alias field that
    differs from the dataclass default) and its ``b:`` overrides (``scfg.behaviour_overrides``) applied."""
    from bloonsim.behaviour.config import SearchConfig

    b = load_behaviour(getattr(scfg, "behaviour", "default") or "default")
    default = SearchConfig()
    over: dict[str, Any] = {}
    for fld, key in ALIASES.items():
        v = getattr(scfg, fld, None)
        if v != getattr(default, fld):
            over[key] = v
    for k, v in getattr(scfg, "behaviour_overrides", ()) or ():
        if k not in b.params:
            raise KeyError(f"behaviour {b.name!r} has no parameter {k!r}")
        over[k] = v
    return b.with_params(over) if over else b


def apply_behaviour(scfg: "SearchConfig", b: Behaviour) -> "SearchConfig":
    """``scfg`` with every alias field set from the behaviour (the player's view: ``cfg.<field>`` reads the
    behaviour). A field whose value is None (``early_defence_round``, ``counter_rush_race_margin_ticks``,
    ``leak_tolerance_lives``: "ask the behaviour") stays None and is resolved where it is read
    (``SearchPlayer._spend_policy`` / ``_tolerance``), so the default behaviour leaves a config equal to itself."""
    from dataclasses import replace

    kw = {fld: b.params[key] for fld, key in ALIASES.items()
          if key in b.params and getattr(scfg, fld) is not None and getattr(scfg, fld) != b.params[key]}
    return replace(scfg, **kw) if kw else scfg


# ------------------------------------------------------------------------------------------------------------------
# the nine hooks (CheapPrior: today's rules)
# ------------------------------------------------------------------------------------------------------------------

class CheapPrior:
    """The default implementation of the hooks over a behaviour's params / fns (module docstring table)."""

    def __init__(self, b: Behaviour) -> None:
        self.b = b
        fn = b.fns.get("plan_prior")
        mode = str(b.get("plan_prior.mode", "formula"))
        if mode == "formula":  # main's prior exactly (absent keys: the default behaviour is byte-equal)
            self.plan_prior = PlanPrior(float(b.get("plan_prior.speed_w", 0.25)),
                                        float(b.get("plan_prior.boost_mult", 1.15)),
                                        fn_hash=getattr(fn, "model_hash", "") if fn is not None else "", fn=fn)
        else:
            from bloonsim.behaviour.forkprior import MODES, N_FEATURES, floor_slots

            if mode not in MODES:
                raise ValueError(f"behaviour {b.name!r}: plan_prior.mode {mode!r} (one of {MODES})")
            floor = str(b.get("plan_prior.floor", "tags"))
            floor_slots((), floor)  # validates the spelling
            net = getattr(fn, "net", None)
            if fn is None or net is None:
                raise ValueError(f"behaviour {b.name!r}: plan_prior.mode {mode!r} needs a plan_prior net in its "
                                 f"weights (an MLPScoreFn over plan_features || context_features)")
            if int(net.in_dim) != N_FEATURES:
                raise ValueError(f"behaviour {b.name!r}: the plan_prior net takes {net.in_dim} features, the learned "
                                 f"order gives {N_FEATURES} (plan_v1 + ctx_v1)")
            self.plan_prior = PlanPrior(float(b.get("plan_prior.speed_w", 0.25)),
                                        float(b.get("plan_prior.boost_mult", 1.15)),
                                        fn_hash=str(getattr(fn, "model_hash", "")), fn=None, mode=mode, floor=floor,
                                        net=fn)

    # ---- threat_prior ----
    def threat_prior(self, plans: Sequence[Any], gd: Any, p_rush: Mapping[str, float] | None) -> list[Any]:
        """The opponent plan order of the anytime loop."""
        fn = self.b.fns.get("threat_prior")
        if fn is not None and plans:
            sc = fn.score(threat_features(plans))
            return [p for _, p in sorted(zip(sc.tolist(), plans), key=lambda x: (-x[0], x[1].key))]
        kind = str(self.b.get("threat_prior.kind", "p_rush_cost"))
        if kind == "cheapest":
            return sorted(plans, key=lambda p: (float(p.cost), p.key))
        from bloonsim.trace.dataset_tables import family_of

        def fams(p: Any) -> set[str]:
            out = set()
            for s in p.sends:
                try:
                    out.add(family_of(gd.send(s.bloonset).bloon))
                except KeyError:
                    continue
            return out

        def k(p: Any) -> tuple:  # the dataset prior of its most likely family, then cost (strongest first), key
            pr = max((p_rush.get(f, 0.0) for f in fams(p)), default=0.0) if p_rush else 0.0
            return (-pr, -float(p.cost), p.key)

        return sorted(plans, key=k)

    # ---- reaction_price / power_value ----
    def reaction_config_fields(self) -> dict[str, Any]:
        """The ``ReactionConfig`` price fields of this behaviour (``reactions.power_policy`` adds them)."""
        g = self.b.get
        ranks = (float(g("reaction_price.power_rank.tower_boost", 0.0)),
                 float(g("reaction_price.power_rank.red_hot_spikes", 1.0)),
                 float(g("reaction_price.power_rank.other", 2.0)))
        out: dict[str, Any] = {
            "price_power": float(g("reaction_price.power", 10.0)), "price_power_ranks": ranks,
            "price_target": float(g("reaction_price.target", 1.0)),
            "price_ability": float(g("reaction_price.ability", 2.0)),
            "price_sell_buy": float(g("reaction_price.sell_buy", 50.0)),
            "price_sell_buy_per_sell": float(g("reaction_price.sell_buy_per_sell", 1.0)),
            "price_buy": float(g("reaction_price.buy", 20.0)),
            "price_buy_cost_div": float(g("reaction_price.buy_cost_div", 100.0)),
            "price_buy_per_sell": float(g("reaction_price.buy_per_sell", 10.0))}
        modes = g("reaction_price.target_modes")
        if modes is not None:
            out["target_modes"] = tuple(m.strip() for m in str(modes).split(",") if m.strip())
        return out

    def reaction_price(self, kind: str, *, cost: float = 0.0, sells: int = 0, power: str | None = None,
                       scarcity: float | None = None) -> float:
        """The preference price of a reaction of ``kind`` (``reactions.reaction_catalogue``'s formula)."""
        f = self.reaction_config_fields()
        if kind == "power":
            return self.power_value(power or "", scarcity=scarcity)
        if kind == "target":
            return f["price_target"]
        if kind == "ability":
            return f["price_ability"]
        if kind == "sell_buy":
            return f["price_sell_buy"] + f["price_sell_buy_per_sell"] * sells
        if kind == "buy":
            return f["price_buy"] + cost / f["price_buy_cost_div"] + f["price_buy_per_sell"] * sells
        raise KeyError(f"reaction kind {kind!r}")

    def power_value(self, power: str, *, scarcity: float | None = None) -> float:
        """The shadow price of a power use: the catalogue price (power + rank + the scarcity price)."""
        from bloonsim.analysis._core import TOWER_BOOST
        from bloonsim.opponent.instant import RED_HOT_SPIKES

        f = self.reaction_config_fields()
        rank = f["price_power_ranks"][0 if power == TOWER_BOOST else 1 if power == RED_HOT_SPIKES else 2]
        if scarcity is None:
            scarcity = float(self.b.get("power_policy.power_scarcity_price", 0.0))
        return f["price_power"] + rank + float(scarcity)

    # ---- fix_rank ----
    def fix_rank(self, candidates: Sequence[Any]) -> list[Any]:
        """The defence candidates' order before the fix search."""
        kind = str(self.b.get("fix_rank.kind", "cost"))
        if kind == "plan_first":
            return sorted(candidates, key=lambda c: (0 if getattr(c, "kind", "") == "plan" else 1, c.cost, c.label))
        return sorted(candidates, key=lambda c: (c.cost, c.label))

    # ---- eco_choice ----
    def eco_choice(self, obs: Any, pol: Any, knowledge: Any) -> list[Any]:
        return rank_eco_options(obs, pol, knowledge, behaviour=self.b)

    def eco_limit(self, pol: Any) -> int:
        return eco_sends_limit(pol, self.b)

    # ---- hold_value ----
    def hold_value(self, reason: str) -> float:
        """The value of holding cash for ``reason`` (fix / order / kill / danger / reserve / pending) against eco."""
        return float(self.b.get(f"hold_value.{reason}", 0.0))

    def margin_policy(self) -> Any:
        """[train-value] The margin arbiter's policy (G4 plan §4.5 ``MarginPolicy``; ``actions.MarginArbiter.
        get_policy`` calls this): a :class:`NetPolicy` over ``fns["hold_value"]`` when the behaviour's weights
        carry the ``margin_v1`` bundle, else ``options.PriorityPolicy`` (the ``hold_value.*`` rung numbers' order:
        the priority-equivalent option first). One object per behaviour (stateless; cached)."""
        pol = getattr(self, "_margin_policy", None)
        if pol is not None:
            return pol
        fn = self.b.fns.get("hold_value")
        if fn is None:
            from bloonsim.behaviour.options import PriorityPolicy

            pol = PriorityPolicy()
        elif getattr(fn, "kind", None) == "margin_v1":
            pol = NetPolicy(fn, s2=self.optype_on("features"))  # [train-followups] s2 with optype.features
        else:
            raise ValueError(f"behaviour {self.b.name!r}: hold_value weights of kind "
                             f"{getattr(fn, 'kind', type(fn).__name__)!r}; the margin policy needs a margin_v1 bundle")
        self._margin_policy = pol
        return pol

    # ---- spot_rank ----
    def spot_rank(self, step: Any, candidates: Sequence[tuple[str, tuple[float, float]]]) -> tuple[float, float] | None:
        """The spot of a place step among the legal candidates ``(source, point)`` in today's order (explicit,
        book); None = ask the SpotPlanner."""
        if not candidates:
            return None
        kind = str(self.b.get("spot_rank.kind", "first"))
        if kind == "last":
            return candidates[-1][1]
        return candidates[0][1]

    def book_targeting(self) -> bool:
        return bool(self.b.get("spot_rank.targeting", False))

    # ---- line_proposal ----
    def line_proposal(self, line: Any = None, map_name: str | None = None, last_key: Any = None) -> tuple[str, ...]:
        """The planner's mutation op distribution (offline)."""
        ops = str(self.b.get("line_proposal.ops", ""))
        return tuple(o.strip() for o in ops.split(",") if o.strip())

    # ---- optype (train-optype-hooks; plan §3.5, behaviour/optype_hooks.py) ----
    def optype(self, map_name: str | None = None) -> Any:
        """The opponent-type posterior of this behaviour (None when ``optype.enabled`` is off)."""
        if not bool(self.b.get("optype.enabled", False)):
            return None
        from bloonsim.behaviour.optype import TypePosterior, optype_fn_of

        return TypePosterior(optype_fn_of(self.b.fns), alpha=float(self.b.get("optype.alpha", 0.3)),
                             map_name=map_name)

    def optype_on(self, consumer: str) -> bool:
        """``optype.enabled`` and ``optype.<consumer>`` (``bounds`` / ``order`` / ``features``; ``compute`` is a
        table: :meth:`optype_compute_table`)."""
        return bool(self.b.get("optype.enabled", False)) and bool(self.b.get(f"optype.{consumer}", False))

    def optype_floor(self) -> float:
        return float(self.b.get("optype.floor", 0.15))

    def optype_view(self, posterior: Any) -> Any:
        """The cash model's view of ``posterior`` (``optype_hooks.TypeView``) when ``optype.bounds`` is on, else
        None (the untyped estimate)."""
        if posterior is None or not self.optype_on("bounds"):
            return None
        from bloonsim.behaviour.optype_hooks import view_of

        return view_of(posterior, self.optype_floor())

    def typed_prior(self, posterior: Any) -> "PlanPrior | None":
        """The threat lattice's ``typed`` plan prior for ``posterior`` when ``optype.order`` is on, else None
        (the lattice's default prior, as today). The formula fields are main's (the threat lattice never took the
        behaviour's ``plan_prior``), so the cut list is the untyped one."""
        if posterior is None or not self.optype_on("order"):
            return None
        from bloonsim.behaviour.forkprior import floor_slots
        from bloonsim.behaviour.optype_hooks import TypedOrder, tables_sha, typed_ctx

        floor = str(self.b.get("optype.order_floor", "tags"))
        floor_slots((), floor)  # validates the spelling
        ctx = typed_ctx(posterior.p)
        tables = dict(getattr(posterior, "tables", None) or {})
        return PlanPrior(fn_hash=f"typed:{tables_sha(tables)}", fn=None, mode="typed", floor=floor, ctx=ctx,
                         net=TypedOrder(p=tuple(ctx[1:]), tables=tables))

    def optype_compute_table(self) -> dict[str, dict[str, float]]:
        """``optype.compute`` as a table (``optype_hooks.compute_table``; {} when off)."""
        if not bool(self.b.get("optype.enabled", False)):
            return {}
        from bloonsim.behaviour.optype_hooks import compute_table

        return compute_table(self.b.get("optype.compute"), self.b.block("optype.compute"))


# ------------------------------------------------------------------------------------------------------------------
# the margin policy over a margin_v1 bundle (train-value; G4 plan §3.8, §4.5)
# ------------------------------------------------------------------------------------------------------------------

class NetPolicy:
    """The learned margin policy (``options.MarginPolicy``) over a ``margin_v1`` ``nets.NetBundle`` (hook
    ``hold_value``; features ``s1/o1``): ``h = relu(state(x))``, ``e_k = relu(option(ox_k))``, logit_k =
    ``joint([h || e_k])`` for all K options in one batch call, ``-inf`` off the mask; value = ``(v_win(h),
    v_lives(h))`` (P(win), lives lost in the next 60 s / 150). numpy float32; the torch twin is
    ``train.model.MarginNet`` (equal within 1e-5, tested).

    [train-followups] ``s2``: a behaviour with ``optype.enabled`` and ``optype.features`` feeds the ``s2`` state
    vector (``features.state_features_s2``, F2 = F + 8; ``actions.MarginArbiter``) and builds this with ``s2=True``:
    the bundle must then be built on ``s2/o1`` with a state input of F2; either flag without the other is refused
    (an ``s1`` bundle never receives ``s2``, an ``s2`` bundle never ``s1``)."""

    name = "net"

    def __init__(self, bundle: Any, *, s2: bool = False) -> None:
        from bloonsim.decision.features import F, F2, FEATURES_VERSION, FEATURES_VERSION_S2, G, OPTION_FEATURES_VERSION

        sv, f = (FEATURES_VERSION_S2, F2) if s2 else (FEATURES_VERSION, F)
        want = f"{sv}/{OPTION_FEATURES_VERSION}"
        feats = str(getattr(bundle, "features", ""))
        if feats != want:
            flag = "on" if s2 else "off"
            raise ValueError(f"hold_value bundle built on features {feats!r}; this player computes {want!r} "
                             f"(behaviour optype.features {flag})")
        if bundle["state"].in_dim != f or bundle["option"].in_dim != G:
            raise ValueError(f"hold_value bundle takes F={bundle['state'].in_dim}, G={bundle['option'].in_dim}; "
                             f"the features give F={f}, G={G}")
        #: the state features this policy reads (``s1`` / ``s2``)
        self.features = sv
        self.bundle = bundle
        self.model_hash = str(bundle.model_hash)
        self._state, self._option, self._joint = bundle["state"], bundle["option"], bundle["joint"]
        self._win, self._lives = bundle["v_win"], bundle["v_lives"]

    def _embed(self, x: np.ndarray) -> np.ndarray:
        return np.maximum(self._state(np.asarray(x, dtype=np.float32).reshape(-1, self._state.in_dim)),
                          np.float32(0.0))

    def score(self, x: np.ndarray, ox: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        h = self._embed(x)                                                     # [1, 128]
        o = np.asarray(ox, dtype=np.float32)
        e = np.maximum(self._option(o), np.float32(0.0))                       # [K, 64]
        j = np.concatenate([np.repeat(h, o.shape[0], axis=0), e], axis=1)      # [K, 192]
        raw = self._joint(j)[:, 0]
        m = np.asarray(mask, dtype=bool)
        logits = np.where(m, raw, np.float32(-np.inf)).astype(np.float32)
        value = np.array([self._win(h)[0, 0], self._lives(h)[0, 0]], dtype=np.float32)
        return logits, value

    def win_prob(self, x: np.ndarray) -> np.ndarray:
        """P(win) of each row of ``x`` float32[n, F]."""
        return self._win(self._embed(x))[:, 0].astype(np.float32)


# ------------------------------------------------------------------------------------------------------------------
# eco ranking (shared by ScriptedPlayer._eco_sends and actions.eco_options)
# ------------------------------------------------------------------------------------------------------------------

def rank_eco_options(obs: Any, pol: Any, knowledge: Any, behaviour: Behaviour | None = None) -> list[Any]:
    """The eco policy's send options on ``obs``, ranked: the filter ``income_change / cost >= min_eco_per_dollar``,
    then ``list`` (the policy's ``prefer`` order), ``throughput`` (income per second of queue time, then menu
    position), ``cheapest`` or ``income``; a behaviour's ``eco_choice`` params override the policy's, its
    ``eco_choice`` score function ranks instead. ``behaviour`` None = exactly the policy (the scripted players)."""
    min_ratio = float(pol.min_eco_per_dollar)
    choice = str(pol.choice)
    fn = None
    if behaviour is not None:
        v = behaviour.get("eco_choice.min_eco_per_dollar")
        if v is not None:
            min_ratio = float(v)
        v = behaviour.get("eco_choice.choice")
        if v is not None:
            choice = str(v)
        fn = behaviour.fns.get("eco_choice")
    options = [o for o in obs.send_menu if o.unlocked and o.cost > 0 and o.income_change > 0
               and o.income_change / o.cost >= min_ratio]
    menu_pos = {o.bloonset: i for i, o in enumerate(obs.send_menu)}
    if fn is not None and options:
        sc = fn.score(eco_features(options, knowledge)).tolist()
        return [o for _, o in sorted(zip(sc, options), key=lambda x: (-x[0], menu_pos[x[1].bloonset]))]
    if choice == "list":
        rank = {name: i for i, name in enumerate(pol.prefer)}
        return sorted((o for o in options if o.bloonset in rank), key=lambda o: rank[o.bloonset])
    if choice == "cheapest":
        return sorted(options, key=lambda o: (float(o.cost), menu_pos[o.bloonset]))
    if choice == "income":
        return sorted(options, key=lambda o: (-float(o.income_change), menu_pos[o.bloonset]))

    def throughput(o: Any) -> float:
        occ = knowledge.send_occupancy_s.get(o.bloonset, 1.0) if knowledge is not None else 1.0
        return o.income_change / max(occ, 1e-6)

    return sorted(options, key=lambda o: (-throughput(o), menu_pos[o.bloonset]))


def eco_sends_limit(pol: Any, behaviour: Behaviour | None = None) -> int:
    """``max_sends_per_decision``: the behaviour's when set, else the policy's."""
    if behaviour is not None:
        v = behaviour.get("eco_choice.max_sends_per_decision")
        if v is not None:
            return int(v)
    return int(pol.max_sends_per_decision)


__all__ = ["ALIASES", "BEHAVIOURS_DIR", "Behaviour", "CheapPrior", "DOC_KEYS", "HOOKS", "LinearScoreFn",
           "NetPolicy", "POLICY_BLOCKS", "PlanPrior", "ScoreFn", "TOLERANCE_ZERO_FROM_ROUND", "apply_behaviour", "available",
           "behaviour_for", "behaviour_source", "canonical_json", "clear_cache", "eco_features", "eco_sends_limit",
           "line_hashes", "load_behaviour", "plan_features", "rank_eco_options", "resolve_path", "threat_features"]
