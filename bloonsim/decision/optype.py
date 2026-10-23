"""The opponent-type prior, online side (branch ``train-optype-data``; ``docs/training/G4_STAGES45_PLAN_2026-10-23.md``
§3.4 / §4.5, ``docs/training/OPTYPE.md``). **No decision path reads this module yet**: ``train-optype-hooks`` wires
the posterior into the cash model, the threat order, the margin features and the kill budget (§3.5).

    tracker = TypeTracker(me)                              # per match: what the features need beyond the belief
    tracker.observe(belief, obs)                           # every observation, after belief.update(obs)
    x = type_features(belief, obs, me, gd=gd, tracker=tracker)          # float32[T], names OPTYPE_FEATURE_NAMES
    post = TypePosterior(load_optype_fn("t1_data.npz"), alpha=0.3)      # fn None: the base rates forever
    p = post.update(x)                                     # float32[K] over TYPES; post.type(), post.p_rush(3)

**Types** (:data:`TYPES`, K = 6, pinned order): ``farmer`` (eco or farms first, thin defence, rushes late or never),
``banker`` (eco paused for a release rush), ``early_rusher`` (non-eco sends by rounds 4-8), ``trigger_rusher`` (rushes
within 30 s of our Tower Boost use or a large spend of ours), ``eco_rusher`` (continuous eco, a kill whenever its
finder sees one: the meta and the bot itself), ``heavy_rusher`` (saves several payouts and rushes boosted at the first
lethal round). The labels come from the pool member of each game (``bloonsim/train/optype.py`` ``MEMBER_TYPES``).

**Features** ``t1`` (:data:`OPTYPE_FEATURE_NAMES`, T = 36, every name pinned by a test): the Observation and the
belief only (DESIGN B4a), read through the belief's public attributes (``sends.waves``, ``rush_clusters``,
``towers``, ``activations``, ``payouts``, ``cash()``, ``income()``, ``payouts_since_eco_send()``, ``is_eco_send``)
and the game data's send table. Map and side are not features (a type is map-independent). Definitions:

* an **eco wave**: a closed, certain wave every candidate of which buys >= :data:`ECO_MIN_RATIO` income per dollar
  (``belief.is_eco_send``; the ``lenient`` preset's ``eco_send_min_ratio``);
* a **rush**: a ``belief.rush_clusters`` cluster (the ``reactions.RushDetector`` gap rule) whose waves of non-eco
  sets (file ``IncomeChange / Cost`` below :data:`ECO_MIN_RATIO`) cost at least ``max(RUSH_MIN_COST, RUSH_INCOME_MULT
  x their income when the cluster was first seen)``; its income, round and banked payouts are the tracker's values at
  the observation that first showed the cluster (without a tracker: the values now);
* the **regime** one-hot: ``banking`` from round :data:`REGIME_MIN_ROUND` once ``payouts_since_eco_send`` reaches
  :data:`REGIME_BANK_K` (the ``lenient`` preset's eco rule), else ``eco``. Not ``bounds.live_regime``: that reads
  ``exact`` whenever the opponent's cash is shown (every memory-visibility game) and would carry nothing;
* the two **trigger** flags: a rush first seen within :data:`TRIGGER_WINDOW_S` after our Tower Boost use / after our
  cash fell to at most ``1 - SPEND_FRAC`` of its highest value of the last :data:`SPEND_WINDOW_S` seconds (that value
  >= :data:`SPEND_MIN_CASH`): ``eval/exploit.py``'s ``tb_used`` / ``bot_spend`` triggers seen from our side.

**Posterior** (:class:`TypePosterior`, numpy float32, deterministic): ``l_0 = log(base rates)``; per update ``l_t =
(1 - alpha) l_{t-1} + alpha logits(x)``, ``p = softmax(l_t)``. Without weights ``p`` stays the base rates (uniform
without a spec). ``p_rush(k)`` and ``expected_rush_cost_over_income()`` mix the per-type tables of the npz spec
(``bloonsim/train/optype.py`` ``fit_tables``) by ``p`` at the current round bucket.

**The hook** (§4.5): npz keys ``optype/main/l<i>.w|b`` + ``optype/__spec__`` (``{"kind": "classify", "nets":
{"main": {"act": "relu", "out_act": null}}, "features": "t1", "types": [...], "base_rates": [...], "tables": {...},
"trained": {...}}``). :func:`load_optype_fn` builds the :class:`ClassifyFn` from a weights file without
``behaviour.py`` (which does not know the hook yet); ``train-optype-hooks`` adds ``"optype"`` to
``behaviour.HOOKS`` and wraps the ``NetBundle`` of kind ``classify`` with :meth:`ClassifyFn.from_bundle`.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.nets import MLP
    from bloonsim.match.observation import Observation

#: the opponent types, in the pinned order of the posterior's outputs
TYPES: tuple[str, ...] = ("farmer", "banker", "early_rusher", "trigger_rusher", "eco_rusher", "heavy_rusher")
K = len(TYPES)
OPTYPE_FEATURES_VERSION = "t1"
HOOK = "optype"
NET = "main"
SPEC_KIND = "classify"
#: the t1 feature names (pinned; T = 36)
OPTYPE_FEATURE_NAMES: tuple[str, ...] = (
    "round",                    # round / 30
    "payouts_since_eco",        # payouts since their last eco send / 10 (0 before any)
    "no_eco_yet",               # no eco send seen yet
    "eco_sends_last3",          # eco waves first seen in the last 3 payouts / 6
    "eco_per_dollar_last5",     # mean income per dollar of their last 5 waves x 25
    "income_lo",                # / 1000
    "income_hi",                # / 1000
    "income_gain_last5",        # the eco of the waves first seen in the last 5 payouts / 100
    "cash_lo",                  # / 5000 (measured when shown)
    "cash_hi",                  # / 5000
    "cash_width",               # / 5000
    "cash_shown",               # the cash is shown (memory / HUD)
    "regime_eco",               # the eco rule's regime one-hot
    "regime_banking",
    "waves_seen",               # closed certain waves / 20
    "eco_waves_seen",           # / 20
    "rush_waves_seen",          # closed certain non-eco waves / 20
    "send_spend",               # summed lowest price of the waves seen / 5000
    "rushes",                   # rush clusters seen / 4
    "first_rush_round",         # / 30 (0 before any)
    "last_rush_round",          # / 30
    "last_rush_cost_income",    # the last rush's non-eco cost over their income then / 4
    "rush_boosted",             # a rush ran under their Bloon Boost
    "max_wave_rbe",             # log1p(the largest wave RBE seen) / 10
    "defence_towers",           # non-eco towers / 8
    "max_tier",                 # their highest defence tier / 4
    "defence_spend",            # the defence's lowest price / 5000
    "farms",                    # BananaFarm + MonkeyBank / 4
    "bank",                     # a bank (MonkeyBank or a farm with path 2 >= 3)
    "rounds_since_first_farm",  # round starts their oldest farm has seen / 30
    "tower_boost_uses",         # their Tower Boost activations / 3
    "bloon_boost_uses",         # their Bloon Boost activations / 3
    "red_hot_spikes_uses",      # their Red Hot Spikes activations / 3
    "rush_after_our_boost",     # a rush first seen within 30 s after our Tower Boost use
    "rush_after_our_spend",     # a rush first seen within 30 s after a spend >= 50 % of our cash
    "lives",                    # their lives / 150 (1 when unknown)
)
T = len(OPTYPE_FEATURE_NAMES)
FEATURE_INDEX: dict[str, int] = {n: i for i, n in enumerate(OPTYPE_FEATURE_NAMES)}

#: ``bounds.json`` ``lenient``: eco_send_min_ratio, bank_k, bank_min_round (pinned equal by a test)
ECO_MIN_RATIO = 0.035
REGIME_BANK_K = 2.0
REGIME_MIN_ROUND = 6
#: ``reactions.RushDetector`` defaults (the belief's detector): min_cost, income_mult
RUSH_MIN_COST = 250.0
RUSH_INCOME_MULT = 1.0
#: ``eval/exploit.py`` triggers: ``tb_used`` window_s, ``bot_spend`` frac / window_s / min_cash
TRIGGER_WINDOW_S = 30.0
SPEND_FRAC = 0.5
SPEND_WINDOW_S = 6.0
SPEND_MIN_CASH = 100.0
TICKS_PER_S = 60
#: Bloon Boost lasts this long (``belief.powers``' active window)
BOOST_DURATION_S = 12.0
START_LIVES = 150.0
#: ``counters.CALENDAR`` (pinned equal by a test): the round buckets of the per-type tables
CALENDAR: tuple[int, ...] = (4, 8, 10, 12, 13, 15, 18, 20, 22, 25, 30)
#: the payout horizons of the tables' rush probabilities
RUSH_HORIZONS: tuple[int, ...] = (1, 3, 6)
ECO_TOWERS: tuple[str, ...] = ("BananaFarm", "MonkeyBank")


def round_bucket(r: int) -> int:
    """The largest :data:`CALENDAR` round <= ``r`` (0 before the first): ``counters.round_bucket``."""
    out = 0
    for c in CALENDAR:
        if c <= int(r):
            out = c
    return out


def _power_family(name: str) -> str:
    s = str(name)
    if s.startswith("TowerPower_"):
        return "tower_boost"
    if s.startswith("BloonPower_"):
        return "bloon_boost"
    if s == "TrackPower_RedHotSpikes":
        return "red_hot_spikes"
    return "other"


_ECO_RATIO: dict[tuple[int, str], float] = {}


def set_eco_ratio(gd: Any, bloonset: str) -> float:
    """``IncomeChange / Cost`` of a send set in the game data's file values (0 for an unknown set)."""
    key = (id(gd), str(bloonset))
    v = _ECO_RATIO.get(key)
    if v is None:
        try:
            d = gd.send(str(bloonset))
            v = float(d.income_change) / float(d.cost) if float(d.cost) > 0 else 0.0
        except (KeyError, AttributeError, TypeError, ValueError):
            v = 0.0
        _ECO_RATIO[key] = v
    return v


# ------------------------------------------------------------------------------------------------------------------
# the per-match tracker
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class ClusterNote:
    """What the tracker saw when a rush cluster first appeared: the observation tick, the round, their income
    (the interval's midpoint) and the payouts since their last eco send (None before any)."""

    tick: int
    round: int
    income: float
    banked: int | None


class TypeTracker:
    """The per-match state :func:`type_features` needs beyond the belief (module docstring): our Tower Boost uses
    and large spends (ticks) and a :class:`ClusterNote` per ``belief.rush_clusters`` entry. Call :meth:`observe`
    with every observation, after ``belief.update(obs)``. Reads only the Observation and the belief."""

    def __init__(self, me: int) -> None:
        self.me = int(me)
        self.boost_ticks: list[int] = []
        self.spend_ticks: list[int] = []
        self.notes: list[ClusterNote] = []
        self._uses: int | None = None
        self._last_boost = -10**9
        self._cash_hist: list[tuple[int, float]] = []

    def observe(self, belief: "OpponentBelief", obs: "Observation") -> None:
        t = int(obs.tick)
        # our Tower Boost: our POWER_ACTIVATED event or its uses_left fell (two sightings within 2 s are one use)
        hit = any(getattr(e.kind, "value", e.kind) == "power_activated" and e.player == self.me
                  and _power_family((e.data or {}).get("power", "")) == "tower_boost" for e in (obs.events or ()))
        uses = None
        for pv in obs.me.powers or ():
            if _power_family(pv.power) == "tower_boost":
                uses = int(pv.uses_left) + (uses or 0)
        if uses is not None:
            if self._uses is not None and uses < self._uses:
                hit = True
            self._uses = uses
        if hit and t - self._last_boost >= 2 * TICKS_PER_S:
            self._last_boost = t
            self.boost_ticks.append(t)
        # our large spend: the cash fell to <= (1 - frac) of its highest value of the last window_s seconds
        c = obs.me.cash
        if c is not None:
            lo = t - int(round(SPEND_WINDOW_S * TICKS_PER_S))
            self._cash_hist = [h for h in self._cash_hist if h[0] >= lo]
            prev = max((h[1] for h in self._cash_hist), default=None)
            self._cash_hist.append((t, float(c)))
            if prev is not None and prev >= SPEND_MIN_CASH and float(c) <= (1.0 - SPEND_FRAC) * prev:
                self.spend_ticks.append(t)
                self._cash_hist = [(t, float(c))]
        # the clusters that appeared since the last observation
        n = len(getattr(belief, "rush_clusters", ()) or ())
        if len(self.notes) < n:
            inc = belief.income()
            note = ClusterNote(tick=t, round=int(obs.round), income=0.5 * (float(inc.lo) + float(inc.hi)),
                               banked=belief.payouts_since_eco_send())
            while len(self.notes) < n:
                self.notes.append(note)


# ------------------------------------------------------------------------------------------------------------------
# rushes and features
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class SeenRush:
    """One ``belief.rush_clusters`` cluster as the features and the tables read it."""

    index: int
    first_tick: int
    end_tick: int
    seen_tick: int
    round: int
    cost: float  # the non-eco waves' price
    total: float  # every wave's price
    income: float  # their income when first seen
    banked: int | None  # payouts since their last eco send when first seen
    max_rbe: float
    boosted: bool
    sets: tuple[str, ...]  # the non-eco sets in order (no duplicates)
    is_rush: bool


def seen_rushes(belief: "OpponentBelief", gd: Any, tracker: TypeTracker | None = None) -> list[SeenRush]:
    """Every cluster of ``belief.rush_clusters`` with its rush test (module docstring)."""
    out: list[SeenRush] = []
    clusters = list(getattr(belief, "rush_clusters", ()) or ())
    boosts = sorted(int(t) for t, p in (belief.activations or ()) if _power_family(p) == "bloon_boost")
    dur = int(round(BOOST_DURATION_S * TICKS_PER_S))
    inc_now = belief.income()
    inc_mid = 0.5 * (float(inc_now.lo) + float(inc_now.hi))
    for i, cl in enumerate(clusters):
        if not cl:
            continue
        note = tracker.notes[i] if tracker is not None and i < len(tracker.notes) else None
        income = float(note.income) if note is not None else inc_mid
        cost = total = 0.0
        sets: list[str] = []
        rbe = 0.0
        boosted = False
        for entry in cl:
            first, _end, name, c, r = int(entry[0]), int(entry[1]), str(entry[2]), float(entry[3]), float(entry[4])
            total += c
            rbe = max(rbe, r)
            if set_eco_ratio(gd, name) < ECO_MIN_RATIO:
                cost += c
                if name not in sets:
                    sets.append(name)
            j = bisect.bisect_right(boosts, first) - 1
            if j >= 0 and first - boosts[j] <= dur:
                boosted = True
        thr = max(RUSH_MIN_COST, RUSH_INCOME_MULT * income)
        out.append(SeenRush(index=i, first_tick=int(cl[0][0]), end_tick=int(cl[-1][1]),
                            seen_tick=int(note.tick) if note is not None else int(belief.last_tick),
                            round=int(note.round) if note is not None else int(belief.round), cost=cost, total=total,
                            income=income, banked=note.banked if note is not None else None, max_rbe=rbe,
                            boosted=boosted, sets=tuple(sets), is_rush=cost >= thr and cost > 0.0))
    return out


def _payout_tick_back(payouts: Sequence[int], now: int, k: int) -> int:
    """The tick of the ``k``-th latest payout before ``now`` (0 when fewer)."""
    n = bisect.bisect_left(payouts, int(now))
    return int(payouts[n - k]) if n >= k and k > 0 else 0


def _after(ticks: Sequence[int], rushes: Sequence[SeenRush], window: int) -> bool:
    for r in rushes:
        if not r.is_rush:
            continue
        for t in ticks:
            if t < r.first_tick <= t + window:
                return True
    return False


def type_features(belief: "OpponentBelief", obs: "Observation", me: int, *, gd: Any,
                  tracker: TypeTracker | None = None) -> np.ndarray:
    """The ``t1`` feature vector (float32[T], :data:`OPTYPE_FEATURE_NAMES`) of the opponent of ``me`` from the
    belief (updated with ``obs``) and the Observation; ``tracker`` gives the trigger flags and the clusters'
    incomes (without it the flags are 0 and the incomes the current one)."""
    del me  # the belief is ours (``belief.me``); kept in the signature of the plan
    x = np.zeros(T, dtype=np.float32)
    f = FEATURE_INDEX
    now = int(belief.last_tick)
    rnd = int(obs.round)
    x[f["round"]] = rnd / 30.0
    pse = belief.payouts_since_eco_send()
    x[f["payouts_since_eco"]] = (float(pse) / 10.0) if pse is not None else 0.0
    x[f["no_eco_yet"]] = 1.0 if pse is None else 0.0
    waves = [w for w in belief.sends.waves if w.closed and w.certain and w.candidates]
    eco = [w for w in waves if belief.is_eco_send(w, ECO_MIN_RATIO)]
    t3 = _payout_tick_back(belief.payouts, now, 3)
    t5 = _payout_tick_back(belief.payouts, now, 5)
    x[f["eco_sends_last3"]] = sum(1 for w in eco if int(w.first_tick) >= t3) / 6.0
    last5 = waves[-5:]
    ratios = [(0.5 * (w.eco_lo + w.eco_hi)) / max(1e-6, 0.5 * (w.cost_lo + w.cost_hi)) for w in last5]
    x[f["eco_per_dollar_last5"]] = (sum(ratios) / len(ratios) * 25.0) if ratios else 0.0
    inc = belief.income()
    x[f["income_lo"]] = float(inc.lo) / 1000.0
    x[f["income_hi"]] = float(inc.hi) / 1000.0
    x[f["income_gain_last5"]] = sum(0.5 * (w.eco_lo + w.eco_hi) for w in waves if int(w.first_tick) >= t5) / 100.0
    cash = belief.cash()
    x[f["cash_lo"]] = float(cash.lo) / 5000.0
    x[f["cash_hi"]] = float(cash.hi) / 5000.0
    x[f["cash_width"]] = (float(cash.hi) - float(cash.lo)) / 5000.0
    x[f["cash_shown"]] = 1.0 if belief.cash_seen is not None else 0.0
    banking = rnd >= REGIME_MIN_ROUND and pse is not None and float(pse) >= REGIME_BANK_K
    x[f["regime_banking"]] = 1.0 if banking else 0.0
    x[f["regime_eco"]] = 0.0 if banking else 1.0
    x[f["waves_seen"]] = len(waves) / 20.0
    x[f["eco_waves_seen"]] = len(eco) / 20.0
    x[f["rush_waves_seen"]] = (len(waves) - len(eco)) / 20.0
    x[f["send_spend"]] = sum(float(w.cost_lo) for w in waves) / 5000.0
    rs = seen_rushes(belief, gd, tracker)
    rush = [r for r in rs if r.is_rush]
    x[f["rushes"]] = len(rush) / 4.0
    if rush:
        x[f["first_rush_round"]] = rush[0].round / 30.0
        x[f["last_rush_round"]] = rush[-1].round / 30.0
        x[f["last_rush_cost_income"]] = rush[-1].cost / max(1.0, rush[-1].income) / 4.0
        x[f["rush_boosted"]] = 1.0 if any(r.boosted for r in rush) else 0.0
    x[f["max_wave_rbe"]] = math.log1p(max((r.max_rbe for r in rs), default=0.0)) / 10.0
    defence = [t for t in belief.towers.values() if t.type_name not in ECO_TOWERS]
    farms = [t for t in belief.towers.values() if t.type_name in ECO_TOWERS]
    x[f["defence_towers"]] = len(defence) / 8.0
    x[f["max_tier"]] = max((max(int(t.p1), int(t.p2)) for t in defence), default=0) / 4.0
    x[f["defence_spend"]] = sum(float(t.spent_lo) for t in defence) / 5000.0
    x[f["farms"]] = len(farms) / 4.0
    x[f["bank"]] = 1.0 if any(t.type_name == "MonkeyBank" or int(t.p2) >= 3 for t in farms) else 0.0
    x[f["rounds_since_first_farm"]] = max((int(t.round_starts_seen) for t in farms), default=0) / 30.0
    fam = [_power_family(p) for _, p in belief.activations or ()]
    x[f["tower_boost_uses"]] = fam.count("tower_boost") / 3.0
    x[f["bloon_boost_uses"]] = fam.count("bloon_boost") / 3.0
    x[f["red_hot_spikes_uses"]] = fam.count("red_hot_spikes") / 3.0
    if tracker is not None:
        win = int(round(TRIGGER_WINDOW_S * TICKS_PER_S))
        x[f["rush_after_our_boost"]] = 1.0 if _after(tracker.boost_ticks, rs, win) else 0.0
        x[f["rush_after_our_spend"]] = 1.0 if _after(tracker.spend_ticks, rs, win) else 0.0
    x[f["lives"]] = (float(belief.lives) / START_LIVES) if belief.lives is not None else 1.0
    return x


# ------------------------------------------------------------------------------------------------------------------
# the classify hook
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True, eq=False)
class ClassifyFn:
    """The ``optype`` hook (kind ``classify``, §4.5): one ``nets.MLP`` with K outputs; ``score(x float32[n, T]) ->
    float32[n, K]`` logits; ``spec`` is the decoded ``__spec__`` (``types``, ``base_rates``, ``tables``,
    ``trained``)."""

    net: "MLP"
    model_hash: str
    spec: Mapping[str, Any]

    def __post_init__(self) -> None:
        types = tuple(self.spec.get("types") or ())
        if types != TYPES:
            raise ValueError(f"optype: spec types {types} differ from {TYPES}")
        if str(self.spec.get("features", "")) != OPTYPE_FEATURES_VERSION:
            raise ValueError(f"optype: features {self.spec.get('features')!r}, this code computes "
                             f"{OPTYPE_FEATURES_VERSION!r}")
        if self.net.out_dim != K or self.net.in_dim != T:
            raise ValueError(f"optype: net {self.net.in_dim} -> {self.net.out_dim}, expected {T} -> {K}")
        if self.net.out_act is not None:
            raise ValueError("optype: the classify net outputs logits (out_act None)")

    @property
    def w(self) -> np.ndarray:
        """The first layer's weights (float32): ``tests/decision/test_behaviour.py`` reads ``fn.w.dtype`` of every
        behaviour's functions."""
        return self.net.layers[0].w

    @property
    def types(self) -> tuple[str, ...]:
        return TYPES

    @property
    def base_rates(self) -> np.ndarray:
        return normalised(self.spec.get("base_rates"))

    @property
    def tables(self) -> Mapping[str, Any]:
        return self.spec.get("tables") or {}

    def score(self, features: np.ndarray) -> np.ndarray:
        return self.net(np.asarray(features, dtype=np.float32))

    @classmethod
    def from_bundle(cls, bundle: Any) -> "ClassifyFn":
        """A ``nets.NetBundle`` of kind ``classify`` (what ``behaviour._fns_from_npz`` builds for the hook once
        ``"optype"`` is in ``behaviour.HOOKS``) as a :class:`ClassifyFn`."""
        if isinstance(bundle, ClassifyFn):
            return bundle
        if getattr(bundle, "kind", None) != SPEC_KIND:
            raise ValueError(f"optype: a {SPEC_KIND!r} bundle expected, got kind {getattr(bundle, 'kind', None)!r}")
        nets = dict(bundle.nets)
        if sorted(nets) != [NET]:
            raise ValueError(f"optype: one net {NET!r} expected, got {sorted(nets)}")
        return cls(net=nets[NET], model_hash=str(bundle.model_hash), spec=dict(bundle.spec))


def load_optype_fn(source: Any) -> ClassifyFn | None:
    """The ``optype`` hook of a weights file (a path, a binary file object or a mapping of arrays); None when it
    has no ``optype/`` arrays. The other hooks' arrays are ignored here (``behaviour._fns_from_npz`` reads them)."""
    from bloonsim.decision.nets import net_fns_from_arrays

    if isinstance(source, Mapping):
        arrays = {str(k): np.asarray(v) for k, v in source.items()}
        name = "<arrays>"
    else:
        with np.load(source, allow_pickle=False) as z:
            arrays = {str(k): np.asarray(z[k]) for k in z.files}
        name = str(getattr(source, "name", source))
    mine = {k: v for k, v in arrays.items() if k.startswith(HOOK + "/")}
    if not mine:
        return None
    fns = net_fns_from_arrays(mine, (HOOK,), source=name)
    return ClassifyFn.from_bundle(fns[HOOK])


def optype_fn_of(fns: Mapping[str, Any]) -> ClassifyFn | None:
    """``fns["optype"]`` of a behaviour (a ``NetBundle`` or a :class:`ClassifyFn`) as a :class:`ClassifyFn`."""
    fn = fns.get(HOOK)
    return None if fn is None else ClassifyFn.from_bundle(fn)


# ------------------------------------------------------------------------------------------------------------------
# the posterior
# ------------------------------------------------------------------------------------------------------------------

def normalised(rates: Any) -> np.ndarray:
    """``rates`` (K numbers) as float32 probabilities (uniform when absent or not positive)."""
    if rates is None:
        return np.full(K, 1.0 / K, dtype=np.float32)
    a = np.asarray(rates, dtype=np.float64).reshape(-1)
    if a.shape != (K,) or not np.isfinite(a).all() or (a < 0).any() or a.sum() <= 0:
        raise ValueError(f"optype: base rates must be {K} non-negative numbers, got {rates!r}")
    a = np.maximum(a, 1e-6)
    return (a / a.sum()).astype(np.float32)


def softmax(l: np.ndarray) -> np.ndarray:
    z = np.asarray(l, dtype=np.float32)
    z = z - np.max(z, axis=-1, keepdims=True)
    e = np.exp(z)
    return (e / np.sum(e, axis=-1, keepdims=True)).astype(np.float32)


class TypePosterior:
    """The smoothed type posterior (module docstring). ``fn``: a :class:`ClassifyFn` (None: the base rates
    forever); ``base_rates``: overrides the spec's (``base_rates_by_map[map_name]`` when the spec has one);
    ``alpha``: the smoothing per update (``optype.alpha``, 0.3)."""

    def __init__(self, fn: ClassifyFn | None = None, *, alpha: float = 0.3, base_rates: Any = None,
                 map_name: str | None = None, tables: Mapping[str, Any] | None = None) -> None:
        self.fn = fn
        self.alpha = float(alpha)
        if not 0.0 <= self.alpha <= 1.0:
            raise ValueError(f"optype: alpha {alpha} outside [0, 1]")
        spec = fn.spec if fn is not None else {}
        if base_rates is None:
            by_map = spec.get("base_rates_by_map") or {}
            base_rates = by_map.get(map_name) if map_name is not None and map_name in by_map else \
                spec.get("base_rates")
        self.base = normalised(base_rates)
        self.tables = tables if tables is not None else (spec.get("tables") or {})
        self.reset()

    def reset(self) -> None:
        self.l = np.log(self.base).astype(np.float32)
        self.p = self.base.copy()
        self.updates = 0
        self.round = 0

    def update(self, x: np.ndarray) -> np.ndarray:
        """One think's features (float32[T]) -> the posterior p (float32[K])."""
        xa = np.asarray(x, dtype=np.float32).reshape(-1)
        if xa.shape != (T,):
            raise ValueError(f"optype: {T} features expected, got {xa.shape}")
        self.round = int(round(float(xa[FEATURE_INDEX["round"]]) * 30.0))
        self.updates += 1
        if self.fn is None:
            return self.p
        logits = self.fn.score(xa[None, :])[0].astype(np.float32)
        a = np.float32(self.alpha)
        self.l = ((np.float32(1.0) - a) * self.l + a * logits).astype(np.float32)
        self.p = softmax(self.l)
        return self.p

    def type(self) -> str:
        return TYPES[int(np.argmax(self.p))]

    def _cell(self, t: str) -> Mapping[str, Any]:
        per = ((self.tables.get("types") or {}).get(t)) or {}
        return per.get(str(round_bucket(self.round))) or per.get("all") or {}

    def p_rush(self, k: int) -> float:
        """P(a rush within ``k`` payouts) at the current round bucket, the per-type tables mixed by ``p`` (0 for a
        type without a table entry)."""
        s = 0.0
        for i, t in enumerate(TYPES):
            v = (self._cell(t).get("p_rush") or {}).get(str(int(k)))
            s += float(self.p[i]) * float(v or 0.0)
        return s

    def expected_rush_cost_over_income(self) -> float:
        """The per-type median rush cost over the sender's income at the current round bucket, mixed by ``p``."""
        s = 0.0
        for i, t in enumerate(TYPES):
            v = (self._cell(t).get("cost_over_income") or {}).get("p50")
            s += float(self.p[i]) * float(v or 0.0)
        return s

    def row(self) -> dict[str, Any]:
        """The decision record's ``optype`` group (``train-optype-hooks``)."""
        return {"p": [round(float(v), 4) for v in self.p], "type": self.type(), "updates": int(self.updates),
                "alpha": self.alpha, "model_hash": getattr(self.fn, "model_hash", "") if self.fn is not None else ""}


__all__ = ["CALENDAR", "ClassifyFn", "ClusterNote", "ECO_MIN_RATIO", "FEATURE_INDEX", "HOOK", "K", "NET",
           "OPTYPE_FEATURES_VERSION", "OPTYPE_FEATURE_NAMES", "REGIME_BANK_K", "REGIME_MIN_ROUND", "RUSH_HORIZONS",
           "RUSH_INCOME_MULT", "RUSH_MIN_COST", "SPEC_KIND", "SeenRush", "T", "TYPES", "TypePosterior", "TypeTracker",
           "load_optype_fn", "normalised", "optype_fn_of", "round_bucket", "seen_rushes", "set_eco_ratio", "softmax",
           "type_features"]
