"""The learned value (PLAN §3D, root-cause build section A): V = P(this side wins | the position), a gradient-boosted
classifier fitted on the pro replays (``positions_v6``, both sides of every decision tick of 285 matches) and the
six live arena sessions (``tools/build_value_rows.py`` -> ``tools/train_value.py``).

One feature definition serves the three sources, so the model sees at run time what it was trained on:

* a positions_v6 row (``side_from_row``: the row's ``me`` / ``them`` halves);
* a MatchState (``side_from_state``: the same helpers the v6 extractor used, ``trace.positions._queue`` /
  ``_in_flight`` / ``_powers`` / ``_abilities``; the live sessions' positions and every fork's end state, through
  ``value.features_at`` -> ``SideRead.vraw``);
* a bare ``SideRead`` without ``vraw`` (a test double): its cash / income / lives / bank / farms / defence value.

Per side (:data:`SIDE_KEYS`): cash, income, lives, bank balances, farm count and tier sum, the non-farm board value
(base + bought tiers) in total and per tower family (:data:`FAMILIES`) with the max tier per family, the RBE of
sends queued on / in flight toward the side's field, power uses left, abilities (all / ready), and the side's sends
in the last 30 s (the eco-stream rate). Global: the round and the seconds into it. Plus the our-minus-his
differences of :data:`DIFF_KEYS`. The model is monotone (``MONOTONE``) in the plainly signed features (more cash,
income, lives, farms, board for us; less for him; RBE on our field is bad), unconstrained in the rest.

The model file is ``bloonsim/search/value_model.pkl`` (``{"model", "features", "version"}``) with its card
``value_model.json`` (features, held-out AUCs, the logistic baseline's coefficients). Without scikit-learn or the
pickle the logistic baseline of the card is used (logged once in :data:`STATUS`).
"""

from __future__ import annotations

import json
import math
import pickle
from pathlib import Path
from typing import Any, Mapping, Sequence

MODEL_PATH = Path(__file__).resolve().parent / "value_model.pkl"
CARD_PATH = Path(__file__).resolve().parent / "value_model.json"
VERSION = "value/1"

ECO = ("BananaFarm", "MonkeyBank")
#: tower families (role groups of the arena loadouts); towers outside the map (sub-towers, sentries, the farmer,
#: planes) carry no family and no value
FAMILIES: dict[str, str] = {
    "DartMonkey": "primary", "TackTower": "primary", "BoomerangThrower": "primary", "NinjaMonkey": "primary",
    "SniperMonkey": "primary", "CobraMonkey": "primary",
    "BombTower": "splash", "MortarTower": "splash", "MonkeyBuccaneer": "splash",
    "Bloonchipper": "blimp", "DartlingGun": "blimp", "MonkeyAce": "blimp", "HeliPilot": "blimp", "MonkeySub": "blimp",
    "MonkeyApprentice": "magic", "SuperMonkey": "magic",
    "GlueGunner": "control", "IceTower": "control",
    "SpikeFactory": "support", "MonkeyEngineer": "support", "MonkeyVillage": "support",
}
FAM_NAMES = ("primary", "splash", "blimp", "magic", "control", "support")
SIDE_KEYS = (("cash", "income", "lives", "bank", "farms", "farm_tiers", "nf_value")
             + tuple(f"v_{f}" for f in FAM_NAMES) + tuple(f"t_{f}" for f in FAM_NAMES)
             + ("rbe_field", "powers_left", "abilities", "abilities_ready", "sends_30s"))
DIFF_KEYS = ("cash", "income", "lives", "bank", "farms", "farm_tiers", "nf_value", "rbe_field")
FEATURES = (("round", "round_s") + tuple(f"me_{k}" for k in SIDE_KEYS) + tuple(f"them_{k}" for k in SIDE_KEYS)
            + tuple(f"d_{k}" for k in DIFF_KEYS))
#: +1 for us (sign flipped for him); 0 = unconstrained
_SIGN = {"cash": 1, "income": 1, "lives": 1, "bank": 1, "farms": 1, "farm_tiers": 1, "nf_value": 1,
         **{f"v_{f}": 1 for f in FAM_NAMES}, "rbe_field": -1, "powers_left": 1, "abilities_ready": 1}
MONOTONE = tuple(0 if f in ("round", "round_s") else
                 _SIGN.get(f[3:], 0) if f.startswith("me_") else
                 -_SIGN.get(f[5:], 0) if f.startswith("them_") else
                 _SIGN.get(f[2:], 0) for f in FEATURES)
#: the eco-stream window (30 s)
STREAM_TICKS = 1800
ROUND_S_MAX = 120.0

STATUS: dict[str, Any] = {}


# ------------------------------------------------------------------------------------------------------------------
# features
# ------------------------------------------------------------------------------------------------------------------

_RBE: dict[tuple[int, str], int] = {}


def set_rbe(gd: Any, bloonset: str) -> int:
    """RBE of one send of ``bloonset`` (quantity x the bloon's RBE; 0 for an unknown set), cached per game data."""
    k = (id(gd), str(bloonset))
    hit = _RBE.get(k)
    if hit is None:
        try:
            d = gd.send(str(bloonset))
            hit = int(gd.bloons[d.bloon].rbe)
        except Exception:  # noqa: BLE001 - an unknown set
            hit = 0
        _RBE[k] = hit
    return hit


def tower_value(gd: Any, typ: str, p0: int, p1: int) -> float:
    """Base cost + the bought tiers' list prices (``tools/build_defence_curve.py``'s rule)."""
    td = gd.towers.get(typ)
    if td is None:
        return 0.0
    v = float(td.base_cost)
    for path, n in ((0, int(p0)), (1, int(p1))):
        prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
        v += sum(float(x) for x in tuple(prices)[:n])
    return v


def _board_part(gd: Any, board: Sequence[Sequence[Any]]) -> dict[str, float]:
    """Farm count / tiers and the non-farm family values / max tiers of ``board`` rows ``[type, p0, p1, ...]``."""
    out: dict[str, float] = {"farms": 0.0, "farm_tiers": 0.0, "nf_value": 0.0}
    for f in FAM_NAMES:
        out[f"v_{f}"] = 0.0
        out[f"t_{f}"] = 0.0
    for t in board:
        typ, a, b = str(t[0]), int(t[1]), int(t[2])
        if typ in ECO:
            out["farms"] += 1.0
            out["farm_tiers"] += float(a + b)
            continue
        fam = FAMILIES.get(typ)
        if fam is None:
            continue
        v = tower_value(gd, typ, a, b)
        out["nf_value"] += v
        out[f"v_{fam}"] += v
        out[f"t_{fam}"] = max(out[f"t_{fam}"], float(max(a, b)))
    return out


def _sends_rbe(gd: Any, queue: Sequence[Sequence[Any]], flight: Sequence[Sequence[Any]], where: str) -> float:
    rbe = sum(float(q[4]) * set_rbe(gd, str(q[1])) for q in queue or ())
    rbe += sum(float(m[4]) * set_rbe(gd, str(m[1])) for m in flight or () if str(m[5]) == where)
    return float(rbe)


def side_from_row(row: Mapping[str, Any], who: str, gd: Any, sends_30s: float) -> dict[str, float]:
    """One side (``who`` "me" / "them") of a positions_v6 row."""
    s = row.get("sends") or {}
    out = {"cash": float((row.get("cash") or {}).get(who) or 0.0),
           "income": float((row.get("income") or {}).get(who) or 0.0),
           "lives": float((row.get("lives") or {}).get(who) or 0.0),
           "bank": float(sum(float(b[1] or 0.0) for b in (row.get("bank") or {}).get(who) or ()))}
    out.update(_board_part(gd, (row.get("boards") or {}).get(who) or ()))
    out["rbe_field"] = _sends_rbe(gd, s.get("on_me" if who == "me" else "on_them") or (), s.get("in_flight") or (),
                                  "on_me" if who == "me" else "on_them")
    out["powers_left"] = float(sum(int(p[1] or 0) for p in (row.get("powers") or {}).get(who) or ()))
    ab = (row.get("abilities") or {}).get(who) or ()
    out["abilities"] = float(len(ab))
    out["abilities_ready"] = float(sum(1 for a in ab if float(a[2] or 0.0) <= 0.0))
    out["sends_30s"] = float(sends_30s)
    return out


def round_s_of(ms: Any) -> float:
    try:
        return max(0.0, min(ROUND_S_MAX, float(ms.time) - float(ms.round.round_started_at)))
    except Exception:  # noqa: BLE001 - a stand-in state
        return 0.0


def round_of(ms: Any) -> int:
    try:
        return int(ms.round.current)
    except Exception:  # noqa: BLE001
        return 0


def sends_recent(ms: Any, side: int, window: int = STREAM_TICKS) -> int:
    """``side``'s sends bought in the last ``window`` ticks of ``ms`` (SEND_PURCHASED events, newest first)."""
    from bloonsim.match.events import EventKind

    try:
        evs = ms.events.events
        lo = int(ms.tick) - int(window)
    except Exception:  # noqa: BLE001 - a stand-in state
        return 0
    n = 0
    for e in reversed(evs):
        if e.tick < lo:
            break
        if e.kind is EventKind.SEND_PURCHASED and e.player == side:
            n += 1
    return n


def side_from_state(ms: Any, side: int, gd: Any) -> dict[str, float]:
    """One side of a MatchState, by the v6 extractor's own helpers (module docstring)."""
    from bloonsim.trace import positions as POS

    d = int(side)
    pl = ms.players[d]
    out = {"cash": float(pl.cash), "income": float(pl.income), "lives": float(pl.lives),
           "bank": float(sum(float(t.bank.balance) for t in ms.sides[d].towers.values()
                             if getattr(t, "bank", None) is not None))}
    out.update(_board_part(gd, POS._board(ms, d)))
    try:
        out["rbe_field"] = _sends_rbe(gd, POS._queue(ms, d), POS._in_flight(ms, gd, d), "on_me")
    except Exception:  # noqa: BLE001 - no network / queue on a stand-in
        out["rbe_field"] = 0.0
    out["powers_left"] = float(sum(int(p[1] or 0) for p in POS._powers(ms, gd, d)))
    try:
        ab = POS._abilities(ms, gd, d)
    except Exception:  # noqa: BLE001
        ab = []
    out["abilities"] = float(len(ab))
    out["abilities_ready"] = float(sum(1 for a in ab if float(a[2] or 0.0) <= 0.0))
    out["sends_30s"] = float(sends_recent(ms, d))
    return out


def side_from_read(read: Any) -> dict[str, float]:
    """A ``value.SideRead``: its ``vraw`` (:data:`SIDE_KEYS` order) when it has one, else the bare fields."""
    raw = tuple(getattr(read, "vraw", ()) or ())
    if len(raw) == len(SIDE_KEYS):
        return dict(zip(SIDE_KEYS, (float(x) for x in raw)))
    out = {k: 0.0 for k in SIDE_KEYS}
    out.update(cash=float(read.cash), income=float(read.income), lives=float(read.lives),
               bank=float(getattr(read, "bank", 0.0) or 0.0), farms=float(getattr(read, "farms", 0) or 0),
               farm_tiers=float(getattr(read, "farm_tiers", 0) or 0),
               nf_value=float(getattr(read, "def_value", 0.0) or 0.0),
               powers_left=float(getattr(read, "powers_left", 0) or 0))
    return out


def vector(me: Mapping[str, float], them: Mapping[str, float], rnd: int, round_s: float) -> list[float]:
    """The :data:`FEATURES` row."""
    return ([float(rnd), float(round_s)] + [float(me[k]) for k in SIDE_KEYS] + [float(them[k]) for k in SIDE_KEYS]
            + [float(me[k]) - float(them[k]) for k in DIFF_KEYS])


def vector_of_reads(ours: Any, his: Any, round_h: int) -> list[float]:
    """The row of a fork end state's two SideReads (their own round / seconds into it when read from a state, else
    ``round_h`` and 0)."""
    rnd = int(getattr(ours, "round", 0) or 0) or int(round_h)
    return vector(side_from_read(ours), side_from_read(his), rnd, float(getattr(ours, "round_s", 0.0) or 0.0))


# ------------------------------------------------------------------------------------------------------------------
# the model
# ------------------------------------------------------------------------------------------------------------------

_MODEL: dict[str, Any] | None = None
_CACHE: dict[tuple, float] = {}
CACHE_MAX = 200_000


def load(path: Path | None = None) -> dict[str, Any]:
    """{"kind": "gbm" | "logistic" | "none", ...}: the pickle's classifier, else the card's logistic baseline."""
    global _MODEL
    if path is None and _MODEL is not None:
        return _MODEL
    p = Path(path) if path is not None else MODEL_PATH
    out: dict[str, Any] = {"kind": "none"}
    try:
        with open(p, "rb") as fh:
            d = pickle.load(fh)  # noqa: S301 - the repository's own model file
        if tuple(d.get("features") or ()) != FEATURES:
            raise ValueError("feature list differs from value_model.FEATURES")
        out = {"kind": "gbm", "model": d["model"]}
    except Exception as e:  # noqa: BLE001 - no sklearn / no pickle: the card's logistic baseline
        STATUS["gbm_error"] = f"{type(e).__name__}: {e}"[:200]
        try:
            card = json.loads((p.with_suffix(".json")).read_text(encoding="utf-8"))
            lg = card["logistic"]
            if tuple(card.get("features") or ()) != FEATURES:
                raise ValueError("card features differ")
            out = {"kind": "logistic", "coef": [float(x) for x in lg["coef"]], "intercept": float(lg["intercept"]),
                   "mean": [float(x) for x in lg["mean"]], "scale": [float(x) or 1.0 for x in lg["scale"]]}
        except Exception as e2:  # noqa: BLE001 - nothing fitted: a neutral lives / income logistic
            STATUS["card_error"] = f"{type(e2).__name__}: {e2}"[:200]
    STATUS["kind"] = out["kind"]
    if path is None:
        _MODEL = out
    return out


def _sig(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0 else math.exp(z) / (1.0 + math.exp(z))


def predict(rows: Sequence[Sequence[float]]) -> list[float]:
    """P(win) of each :data:`FEATURES` row (cached by row)."""
    if not rows:
        return []
    m = load()
    keys = [tuple(round(float(x), 3) for x in r) for r in rows]
    todo = [i for i, k in enumerate(keys) if k not in _CACHE]
    if todo:
        if len(_CACHE) > CACHE_MAX:
            _CACHE.clear()
        if m["kind"] == "gbm":
            import numpy as np

            X = np.asarray([rows[i] for i in todo], dtype=float)
            ps = m["model"].predict_proba(X)[:, 1]
            for i, p in zip(todo, ps):
                _CACHE[keys[i]] = float(p)
        else:
            for i in todo:
                _CACHE[keys[i]] = _linear(m, rows[i])
    return [_CACHE[k] for k in keys]


def _linear(m: Mapping[str, Any], row: Sequence[float]) -> float:
    if m["kind"] == "logistic":
        z = float(m["intercept"]) + sum(c * (float(x) - mu) / sc
                                        for c, x, mu, sc in zip(m["coef"], row, m["mean"], m["scale"]))
        return _sig(z)
    f = dict(zip(FEATURES, row))
    # no fit at all (a fresh checkout without the model files): lives and income leads only
    return _sig(0.05 * f["d_lives"] + 0.004 * f["d_income"])


def p_win(ours: Any, his: Any, round_h: int) -> float:
    return predict([vector_of_reads(ours, his, round_h)])[0]


__all__ = ["CARD_PATH", "DIFF_KEYS", "FAMILIES", "FEATURES", "MODEL_PATH", "MONOTONE", "SIDE_KEYS", "STATUS", "load",
           "p_win", "predict", "round_of", "round_s_of", "side_from_read", "side_from_row", "side_from_state",
           "sends_recent", "vector", "vector_of_reads"]
