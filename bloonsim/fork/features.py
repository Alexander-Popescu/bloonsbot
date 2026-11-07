"""Feature vectors of the margin policy (branch ``train-macro``; G4 plan §4.3): ``s1`` (the state) and ``o1`` (one
option). Observation and belief only (B4a); numpy float32; the tower-type list is a frozen literal (never
``bridge.NATIVE_TOWER_TYPES``, which grows). The names are pinned by ``tests/behaviour/test_options.py`` (archived at ``archive/orphans/``); any change is
a new version string (``FEATURES_VERSION`` / ``OPTION_FEATURES_VERSION``) and a new pinned list.

``s1`` (``F = len(STATE_FEATURE_NAMES)``): time (round / 30, phase one-hot PRE_GAME / ROUND / BETWEEN / other,
``next_round_in`` / 60, next payout in / 6 s, tick / 36 000); per side (``me_`` then ``opp_``): cash (log1p / 10 and
/ 10 000 clipped to [0, 4]), income / 1 000, lives / 150, the queue of sends waiting to spawn on that side's track /
5, per power (Tower Boost, Red Hot Spikes, Bloon Boost) uses left / 3 and ready flag, per tower type of
:data:`TOWER_TYPES_V1` count / 4, max p1 / 4, max p2 / 4, total sell value / 10 000 (own towers; 0 for the
opponent: not shown), farm count / 4; ours only: the bloons on our track, RBE (log1p / 10) in 4 route-fraction bins x
{plain, camo, regrow, MOAB-class}, the opponent waves seen on our track in the last 8 s (count / 10, RBE log1p / 10);
theirs only: the belief's cash interval width / 1 000, payouts since their last eco send / 10; the map one-hot (the
five competitive maps + other), our side; the threat status one-hot (safe, accept, unheld, none) and the kill-hold
flag; the counter-table hit flags (ours / theirs at the round bucket; 0 without a table).

``o1`` (``G = 24``): kind one-hot (6, :data:`.options.OPTION_KINDS`), cost / max(cash, 1) clipped to 4, cost / 1 000,
eco income change / 100, income per dollar x 10, queue occupancy s / 10, bank payouts / 4, build: is-upgrade,
is-new, tier after / 5, from-counter-table, the row's lives margin / 150, save: plan cost / 1 000, payouts away / 4,
RBE / 1 000, line: step index / steps, urgent, is-defence; one reserved zero (§4.3 lists two reserved zeros and
G = 24, which count 25: the branch keeps G = 24 with one).

``s2`` (branch ``train-optype-hooks``, ``F2 = F + 8``): ``s1`` followed by the opponent-type posterior p (K = 6, the
order of ``optype.TYPES``), P(a rush within 3 payouts) and the expected rush cost over their income / 4
(:func:`state_features_s2`, :func:`upgrade_s1`); ``s1``'s names and sha stay pinned, ``o1`` is unchanged.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

from bloonsim.behaviour.options import MAX_OPTIONS, OPTION_KINDS, Option

if TYPE_CHECKING:
    from bloonsim.match.observation import Observation

FEATURES_VERSION = "s1"
OPTION_FEATURES_VERSION = "o1"

#: the frozen v1 tower-type list (the native types of 2026-10-23, sub-towers left out)
TOWER_TYPES_V1: tuple[str, ...] = (
    "DartMonkey", "TackTower", "DartlingGun", "SuperMonkey", "MonkeyBuccaneer", "MortarTower", "SpikeFactory",
    "GlueGunner", "MonkeyVillage", "BombTower", "BananaFarm", "MonkeyFarmer", "BoomerangThrower", "Bloonchipper",
    "MonkeySub", "MonkeyApprentice", "MonkeyAce", "HeliPilot", "NinjaMonkey", "MonkeyEngineer", "SniperMonkey",
    "CobraMonkey", "IceTower")
FARM_TYPES: tuple[str, ...] = ("BananaFarm", "MonkeyFarmer")
MAPS_V1: tuple[str, ...] = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")
PHASES_V1: tuple[str, ...] = ("PRE_GAME", "ROUND", "BETWEEN")
POWERS_V1: tuple[str, ...] = ("TowerPower_Boost", "TrackPower_RedHotSpikes", "BloonPower_Boost")
THREAT_V1: tuple[str, ...] = ("safe", "accept", "unheld", "none")
#: red bloon equivalents by bloon name prefix (lower case), MOAB-class marked
RBE_V1: tuple[tuple[str, float, bool], ...] = (
    ("red", 1.0, False), ("blue", 2.0, False), ("green", 3.0, False), ("yellow", 4.0, False), ("pink", 5.0, False),
    ("black", 11.0, False), ("white", 11.0, False), ("purple", 11.0, False), ("lead", 23.0, False),
    ("zebra", 23.0, False), ("rainbow", 47.0, False), ("ceramic", 104.0, False), ("moab", 616.0, True),
    ("bfb", 3164.0, True), ("zomg", 16656.0, True), ("ddt", 816.0, True), ("bad", 55760.0, True))
G = 24


def _names() -> tuple[str, ...]:
    n: list[str] = ["round", *(f"phase_{p.lower()}" for p in PHASES_V1), "phase_other", "next_round_in",
                    "next_payout_in", "tick"]
    for s in ("me", "opp"):
        n += [f"{s}_cash_log", f"{s}_cash_lin", f"{s}_income", f"{s}_lives", f"{s}_queue"]
        for p in ("tb", "rhs", "bb"):
            n += [f"{s}_{p}_uses", f"{s}_{p}_ready"]
        for t in TOWER_TYPES_V1:
            n += [f"{s}_{t}_n", f"{s}_{t}_p1", f"{s}_{t}_p2"]
        n += [f"{s}_sell_value", f"{s}_farms"]
    for b in range(4):
        for c in ("plain", "camo", "regrow", "moab"):
            n.append(f"track_rbe_b{b}_{c}")
    n += ["seen_waves_n", "seen_waves_rbe", "opp_cash_width", "opp_payouts_since_eco"]
    n += [f"map_{m}" for m in MAPS_V1] + ["map_other", "side"]
    n += [f"threat_{t}" for t in THREAT_V1] + ["kill_hold", "counter_hit_me", "counter_hit_opp"]
    return tuple(n)


STATE_FEATURE_NAMES: tuple[str, ...] = _names()
F = len(STATE_FEATURE_NAMES)
OPTION_FEATURE_NAMES: tuple[str, ...] = (
    *(f"kind_{k}" for k in OPTION_KINDS), "cost_per_cash", "cost", "eco_income", "eco_income_per_dollar",
    "eco_occupancy", "bank_payouts", "build_upgrade", "build_new", "build_tier_after", "build_counter",
    "build_lives_margin", "save_cost", "save_payouts", "save_rbe", "line_step", "line_urgent", "line_defence",
    "reserved0")
assert len(OPTION_FEATURE_NAMES) == G


def bloon_rbe(name: str) -> tuple[float, bool]:
    """(RBE, MOAB-class) of a bloon by its name (prefix match on the lower-case name; unknown: 1, not MOAB)."""
    low = str(name).lower()
    for pre, rbe, moab in RBE_V1:
        if low.startswith(pre):
            return rbe, moab
    return 1.0, False


def _log(v: float) -> float:
    return math.log1p(max(0.0, float(v))) / 10.0


def _side(obs: Any, me: bool) -> list[float]:
    pv = obs.me if me else obs.opponent
    board = obs.my_board if me else obs.opponent_board
    cash = float(pv.cash or 0.0)
    out = [_log(cash), min(4.0, max(0.0, cash / 10000.0)), float(pv.income or 0.0) / 1000.0,
           float(pv.lives or 0) / 150.0, float(len(board.incoming_sends or ())) / 5.0]
    pw = {p.power: p for p in (pv.powers or ())}
    for name in POWERS_V1:
        p = pw.get(name)
        out += [float(p.uses_left) / 3.0 if p is not None else 0.0,
                1.0 if p is not None and p.uses_left > 0 and float(p.ready_in) <= 0.0 else 0.0]
    towers = [t for t in (board.towers or ()) if getattr(t, "kind", "tower") == "tower"]
    for typ in TOWER_TYPES_V1:
        ts = [t for t in towers if t.type_name == typ]
        out += [len(ts) / 4.0, max((t.p1 for t in ts), default=0) / 4.0, max((t.p2 for t in ts), default=0) / 4.0]
    out += [sum(float(t.sell_value or 0) for t in towers) / 10000.0 if me else 0.0,
            sum(1 for t in towers if t.type_name in FARM_TYPES) / 4.0]
    return out


def state_features(obs: "Observation", belief: Any = None, *, map_name: str = "", side: int | None = None,
                   threat_status: str = "", kill_hold: bool = False,
                   counter_hits: tuple[bool, bool] = (False, False), sends: Sequence[Any] | None = None) -> np.ndarray:
    """The ``s1`` vector (module docstring). ``belief``: the player's ``OpponentBelief`` (None: its two features
    are 0); ``threat_status``: the player's ``_threat_status`` ("" = none, "unsafe" / "unresolved" = unheld);
    ``sends``: ``obs.own_field_sends`` read through the caller's ``reactions.IntervalHeads`` (a head of unknown first
    tick, an interval spawn modifier, then has its estimated tick: M6; the player's ``field_sends``), None = the
    observation's own entries."""
    v: list[float] = [float(obs.round) / 30.0]
    ph = str(obs.round_phase)
    v += [1.0 if ph == p else 0.0 for p in PHASES_V1] + [0.0 if ph in PHASES_V1 else 1.0]
    v += [float(obs.next_round_in or 0.0) / 60.0, float(obs.next_income_in or 0.0) / 6.0, float(obs.tick) / 36000.0]
    v += _side(obs, True) + _side(obs, False)
    bins = [[0.0] * 4 for _ in range(4)]
    for b in obs.my_board.bloons or ():
        rbe, moab = bloon_rbe(b.type_name)
        frac = float(b.distance) / float(b.route_length) if float(b.route_length or 0.0) > 0 else 0.0
        k = min(3, max(0, int(frac * 4.0)))
        c = 3 if moab else 1 if b.camo else 2 if b.regrow else 0
        bins[k][c] += rbe
    for row in bins:
        v += [_log(x) for x in row]
    now = int(obs.tick)
    recent = [e for e in ((obs.own_field_sends if sends is None else sends) or ()) if int(e[0]) >= now - 480]
    v += [len(recent) / 10.0, _log(sum(bloon_rbe(str(e[2]))[0] * float(e[4]) for e in recent))]
    width = since = 0.0
    if belief is not None:
        try:
            c = belief.cash()
            width = (float(c.hi) - float(c.lo)) / 1000.0
        except Exception:  # noqa: BLE001 - a belief without the interval API: 0
            width = 0.0
        fn = getattr(belief, "payouts_since_eco_send", None)
        if fn is not None:
            try:
                n = fn()
                since = float(n) / 10.0 if n is not None else 0.0
            except Exception:  # noqa: BLE001
                since = 0.0
    v += [width, since]
    mp = str(map_name)
    v += [1.0 if mp == m else 0.0 for m in MAPS_V1] + [0.0 if mp in MAPS_V1 else 1.0]
    v.append(float(obs.player if side is None else side))
    st = {"safe": "safe", "accept": "accept", "unsafe": "unheld", "unresolved": "unheld"}.get(str(threat_status), "none")
    v += [1.0 if st == t else 0.0 for t in THREAT_V1]
    v += [1.0 if kill_hold else 0.0, 1.0 if counter_hits[0] else 0.0, 1.0 if counter_hits[1] else 0.0]
    out = np.asarray(v, dtype=np.float32)
    assert out.shape == (F,), (out.shape, F)
    return out


# ------------------------------------------------------------------------------------------------------------------
# [train-optype-hooks] s2 = s1 || the opponent-type posterior (plan §3.5 (c))
# ------------------------------------------------------------------------------------------------------------------

#: the ``s2`` version string (a behaviour with ``optype.features`` computes ``s2``; every other one ``s1``, which stays
#: :data:`FEATURES_VERSION`: a ``hold_value`` bundle built on ``s1/o1`` keeps receiving ``s1``)
FEATURES_VERSION_S2 = "s2"
#: what ``s2`` appends to ``s1`` (never reorders it): p over ``optype.TYPES`` (K = 6), P(a rush within 3 payouts),
#: the expected rush cost over their income / 4 (both mixed by p from the hook spec's per-type tables)
S2_EXTRA_NAMES: tuple[str, ...] = (
    "optype_p_farmer", "optype_p_banker", "optype_p_early_rusher", "optype_p_trigger_rusher", "optype_p_eco_rusher",
    "optype_p_heavy_rusher", "optype_p_rush3", "optype_rush_cost_income")
STATE_FEATURE_NAMES_S2: tuple[str, ...] = STATE_FEATURE_NAMES + S2_EXTRA_NAMES
F2 = len(STATE_FEATURE_NAMES_S2)


def type_extension(posterior: Any) -> np.ndarray:
    """The ``s2`` tail (float32[8], :data:`S2_EXTRA_NAMES`) of a ``TypePosterior`` (``p``, ``p_rush(3)``,
    ``expected_rush_cost_over_income()`` / 4)."""
    p = np.asarray(getattr(posterior, "p"), dtype=np.float32).reshape(-1)
    tail = [float(posterior.p_rush(3)), float(posterior.expected_rush_cost_over_income()) / 4.0]
    out = np.concatenate([p, np.asarray(tail, dtype=np.float32)]).astype(np.float32)
    assert out.shape == (len(S2_EXTRA_NAMES),), out.shape
    return out


def state_features_s2(obs: "Observation", belief: Any = None, *, posterior: Any, **kw: Any) -> np.ndarray:
    """The ``s2`` vector: :func:`state_features` (``kw`` as there) followed by :func:`type_extension`."""
    return np.concatenate([state_features(obs, belief, **kw), type_extension(posterior)]).astype(np.float32)


def upgrade_s1(x: np.ndarray, base_rates: Sequence[float], p_rush3: float = 0.0,
               cost_over_income: float = 0.0) -> np.ndarray:
    """``s1`` rows (float32[F] or [n, F]) as ``s2`` for training: the base rates and the base-rate mixture's
    ``(p_rush(3), cost / income)`` appended to every row (plan §3.5 (c); ``train/data.py`` calls this, the decision
    side owns the layout). ``downgrade_s2`` of the result is ``x`` (bytes)."""
    a = np.asarray(x, dtype=np.float32)
    one = a.ndim == 1
    rows = a[None, :] if one else a
    if rows.shape[1] != F:
        raise ValueError(f"upgrade_s1: {F} features per row expected, got {rows.shape[1]}")
    br = np.asarray(base_rates, dtype=np.float32).reshape(-1)
    if br.shape[0] != len(S2_EXTRA_NAMES) - 2:
        raise ValueError(f"upgrade_s1: {len(S2_EXTRA_NAMES) - 2} base rates expected, got {br.shape[0]}")
    tail = np.concatenate([br, np.asarray([p_rush3, cost_over_income / 4.0], dtype=np.float32)])
    out = np.concatenate([rows, np.repeat(tail[None, :], rows.shape[0], axis=0)], axis=1).astype(np.float32)
    return out[0] if one else out


def downgrade_s2(x: np.ndarray) -> np.ndarray:
    """``s2`` rows sliced to ``s1`` (a ``hold_value`` bundle on ``s1/o1`` reads ``x[..., :F]``)."""
    a = np.asarray(x, dtype=np.float32)
    if a.shape[-1] != F2:
        raise ValueError(f"downgrade_s2: {F2} features per row expected, got {a.shape[-1]}")
    return np.ascontiguousarray(a[..., :F])


def margin_features_version(behaviour: Any) -> str:
    """[train-followups] The state features the margin arbiter feeds for ``behaviour``: ``s2`` with
    ``optype.enabled`` and ``optype.features``, else ``s1`` (:data:`FEATURES_VERSION`)."""
    on = getattr(getattr(behaviour, "hooks", None), "optype_on", None)
    return FEATURES_VERSION_S2 if on is not None and on("features") else FEATURES_VERSION


def margin_state(player: Any, obs: "Observation", belief: Any = None, **kw: Any) -> np.ndarray:
    """[train-followups] The margin arbiter's state vector of ``player`` (its behaviour picks the version,
    :func:`margin_features_version`): :func:`state_features_s2` with the player's type posterior
    (``player.optype``, built at reset), else :func:`state_features` (``kw`` as there)."""
    if margin_features_version(getattr(player, "behaviour", None)) != FEATURES_VERSION_S2:
        return state_features(obs, belief, **kw)
    post = getattr(player, "optype", None)
    if post is None:
        raise RuntimeError(f"behaviour {player.behaviour.name!r}: optype.features without a type posterior (the "
                           "player builds it at reset)")
    return state_features_s2(obs, belief, posterior=post, **kw)


def option_features(opt: Option, obs: "Observation", knowledge: Any = None) -> np.ndarray:
    """The ``o1`` vector of one option (module docstring)."""
    v = np.zeros(G, dtype=np.float32)
    v[OPTION_KINDS.index(opt.kind)] = 1.0
    cash = float(obs.me.cash or 0.0)
    cost = float(opt.cost)
    v[6] = min(4.0, cost / max(cash, 1.0))
    v[7] = cost / 1000.0
    if opt.kind == "eco":
        v[8] = opt.income / 100.0
        v[9] = (opt.income / cost * 10.0) if cost > 0 else 0.0
        v[10] = opt.occupancy_s / 10.0
    if opt.kind == "bank":
        v[11] = opt.payouts / 4.0
    if opt.kind == "build":
        v[12] = 1.0 if opt.is_upgrade else 0.0
        v[13] = 0.0 if opt.is_upgrade else 1.0
        v[14] = opt.tier_after / 5.0
        v[15] = 1.0 if opt.counter else 0.0
        v[16] = opt.lives_margin / 150.0
    if opt.kind == "save":
        v[17] = cost / 1000.0
        v[18] = opt.payouts / 4.0
        v[19] = opt.plan_rbe / 1000.0
    if opt.kind == "line":
        v[20] = (opt.step_index / opt.steps) if opt.steps > 0 else 0.0
        v[21] = 1.0 if opt.urgent else 0.0
        v[22] = 1.0 if opt.is_defence else 0.0
    return v


def option_matrix(opts: Sequence[Option], obs: "Observation", knowledge: Any = None) -> np.ndarray:
    """float32[MAX_OPTIONS, G]: the options' rows, zero padding."""
    ox = np.zeros((MAX_OPTIONS, G), dtype=np.float32)
    for i, o in enumerate(opts[:MAX_OPTIONS]):
        ox[i] = option_features(o, obs, knowledge)
    return ox


__all__ = ["F", "F2", "FEATURES_VERSION", "FEATURES_VERSION_S2", "G", "OPTION_FEATURES_VERSION", "OPTION_FEATURE_NAMES",
           "S2_EXTRA_NAMES", "STATE_FEATURE_NAMES", "STATE_FEATURE_NAMES_S2", "TOWER_TYPES_V1", "bloon_rbe",
           "downgrade_s2", "margin_features_version", "margin_state", "option_features", "option_matrix", "state_features", "state_features_s2", "type_extension",
           "upgrade_s1"]
