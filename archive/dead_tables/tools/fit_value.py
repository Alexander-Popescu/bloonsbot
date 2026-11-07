"""Fit the v2 planner's value V (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §1.1) from the pro replay dataset and
write ``bloonsim/decision/value_fit.json`` (schema ``value_fit/1``), which ``bloonsim/decision/plan/value.py`` reads.

Rows: every pro player-match (``propos.select_records(rooms="pro")``) with a known winner, one row per round start
of rounds 1-40 that both players' ``round_state`` carries (tick, cash, income, lives), the board rebuilt from the
record's ``actions`` before that tick (towers placed / tiered / sold, ``ActivatePower`` uses). Features are gaps
(ours minus his):

* ``lives``: lives;
* ``rate_x_rrem``: the economy rate x R_rem, rate = income x payouts in the round (``econ.round_ticks(gd, r)`` /
  (``give_cash_timer`` / DT)) + ``econ.farm_rate`` of the standing farms, R_rem = ``farm_curve.json``
  ``rounds[r].rem_rounds.p50`` at least ``econ.DEFAULTS["min_rem_rounds"]``;
* ``cash``: cash at the round start (fitted for the table only: V never uses its sign, spec §1.1 (iii));
* ``powers``: loadout powers minus ``ActivatePower`` uses (at least 0);
* ``def_steps``: non-farm tiers + non-farm towers.

Logistic regression of the win (Newton on standardised features, L2 1e-6), 5-fold cross-validation by match (fold =
index of the match id in the sorted id list mod 5). The table rows are the spec's four feature sets; row 3 is V's.
The V coefficients: ``beta_L`` = lives, ``beta_E`` = rate x R_rem (applied to the forward economy E), ``beta_P`` =
powers, ``beta_D`` = minus the def-steps coefficient (V subtracts ``beta_D x`` the step gap). When a refit lands
more than 5 % from the spec's row 3, the spec's numbers are written instead and ``deviation_note`` names the gap.

Usage: python3 -I tools/venv_run.py <repo> tools/fit_value.py [--out PATH] [--dry]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "bloonsim" / "decision" / "value_fit.json"
FARM = "BananaFarm"
MAX_ROUND = 40
L2 = 1e-6
ITERS = 80
FOLDS = 5
#: spec §1.1 row 3 (the committed contract the refit is checked against, tolerance 5 %)
SPEC_ROW3 = {"lives": 0.00576, "rate_x_rrem": 5.42e-06, "cash": -4.59e-06, "powers": 0.026, "def_steps": -0.00671}
TOLERANCE = 0.05
FEATURE_SETS: dict[str, list[str]] = {
    "1": ["lives"],
    "2": ["lives", "E"],
    "3": ["lives", "rate_x_rrem", "cash", "powers", "def_steps"],
    "4": ["lives", "E", "powers", "def_steps", "farms"],
}
BUCKETS = {"1-5": (1, 5), "6-10": (6, 10), "11-15": (11, 15), "16-20": (16, 20), "21+": (21, 99)}


def board_at(acts: list[dict[str, Any]], tick: int) -> tuple[dict[Any, list[Any]], int]:
    """towers {ordinal: [type, p1, p2, alive]} of one player from its actions before ``tick``; powers used."""
    towers: dict[Any, list[Any]] = {}
    powers = 0
    for a in acts:
        if int(a["tick"]) >= tick:
            break
        t = a["type"]
        if t == "PlaceTower":
            towers[a["tower"]] = [a["tower_type"], 0, 0, True]
        elif t == "UpgradeTower" and a.get("tower") in towers:
            tw = towers[a["tower"]]
            if a.get("tiers"):
                tw[1], tw[2] = int(a["tiers"][0]), int(a["tiers"][1])
            else:
                tw[1 + int(a.get("path", 0))] += 1
        elif t == "SellTower" and a.get("tower") in towers:
            towers[a["tower"]][3] = False
        elif t == "ActivatePower":
            powers += 1
    return towers, powers


def extract(sel: list[dict[str, Any]], gd: Any) -> list[dict[str, Any]]:
    from bloonsim.decision.econ import farm_rate

    rows = []
    for rec in sel:
        w = (rec.get("result") or {}).get("winner")
        if w is None:
            continue
        acts_by: dict[int, list[dict[str, Any]]] = {0: [], 1: []}
        for a in rec.get("actions") or ():
            acts_by[int(a["p"])].append(a)
        for p in (0, 1):
            acts_by[p].sort(key=lambda a: int(a["tick"]))
        rs = rec.get("round_state") or {}
        n_pow = [len((rec["players"][s] or {}).get("powers") or ()) for s in (0, 1)]
        for p in (0, 1):
            q = 1 - p
            rp, rq = rs.get(str(p)) or {}, rs.get(str(q)) or {}
            for k, st in rp.items():
                r = int(k)
                if r > MAX_ROUND or k not in rq:
                    continue
                sq = rq[k]
                if any(row.get(f) is None for row in (st, sq) for f in ("cash", "income", "lives", "tick")):
                    continue
                feats = {}
                for s, row in ((p, st), (q, sq)):
                    tw, used = board_at(acts_by[s], int(row["tick"]) + 1)
                    live = [v for v in tw.values() if v[3]]
                    farms = [(v[0], v[1], v[2]) for v in live if v[0] == FARM]
                    nf = [v for v in live if v[0] != FARM]
                    feats[s] = {"lives": int(row["lives"]), "cash": float(row["cash"]), "income": float(row["income"]),
                                "farms": len(farms), "farm_rate": float(farm_rate(gd, farms)),
                                "def_steps": sum(v[1] + v[2] for v in nf) + len(nf),
                                "powers_left": max(0, n_pow[s] - used)}
                rows.append({"match": rec["match_id"], "round": r, "win": int(int(w) == p), "me": feats[p],
                             "him": feats[q]})
    return rows


def features(rows: list[dict[str, Any]], gd: Any) -> list[dict[str, float]]:
    from bloonsim.constants import DT
    from bloonsim.decision import econ

    period = float(getattr(gd.rules, "give_cash_timer", 6.0) or 6.0) / float(DT)
    pays = {r: econ.round_ticks(gd, r) / period for r in range(1, MAX_ROUND + 1)}
    rows_fc = econ.load_farm_curve().get("rounds") or {}
    lo = float(econ.DEFAULTS["min_rem_rounds"])
    rem = {r: max(lo, float(rows_fc[str(r)]["rem_rounds"]["p50"])) if str(r) in rows_fc else lo
           for r in range(1, MAX_ROUND + 1)}
    out = []
    for x in rows:
        me, him, r = x["me"], x["him"], min(MAX_ROUND, x["round"])
        p, R = pays[r], rem[r]

        def rate(s: dict[str, Any]) -> float:
            return s["income"] * p + s["farm_rate"]

        out.append({"lives": me["lives"] - him["lives"], "rate_x_rrem": (rate(me) - rate(him)) * R,
                    "cash": me["cash"] - him["cash"], "E": (me["cash"] + rate(me) * R) - (him["cash"] + rate(him) * R),
                    "powers": me["powers_left"] - him["powers_left"], "def_steps": me["def_steps"] - him["def_steps"],
                    "farms": me["farms"] - him["farms"]})
    return out


def newton(Z: np.ndarray, y: np.ndarray) -> np.ndarray:
    sd = Z[:, 1:].std(0) + 1e-9
    Zs = Z.copy()
    Zs[:, 1:] /= sd
    w = np.zeros(Z.shape[1])
    for _ in range(ITERS):
        p = 1 / (1 + np.exp(-Zs @ w))
        g = Zs.T @ (p - y) / len(y) + L2 * np.r_[0, w[1:]]
        W = p * (1 - p)
        H = (Zs * W[:, None]).T @ Zs / len(y) + L2 * np.eye(len(w))
        w -= np.linalg.solve(H, g)
    w[1:] /= sd
    return w


def auc(p: np.ndarray, y: np.ndarray) -> float | None:
    o = np.argsort(p)
    r = np.empty(len(p))
    r[o] = np.arange(1, len(p) + 1)
    n1 = y.sum()
    n0 = len(y) - n1
    return float((r[y > 0.5].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else None


def cv(F: list[dict[str, float]], y: np.ndarray, fold: np.ndarray, rnd: np.ndarray, names: list[str]) -> dict[str, Any]:
    X = np.array([[f[n] for n in names] for f in F], dtype=float)
    Z = np.hstack([np.ones((len(X), 1)), X])
    p_all = np.zeros(len(X))
    for k in range(FOLDS):
        tr, te = fold != k, fold == k
        w = newton(Z[tr], y[tr])
        p_all[te] = 1 / (1 + np.exp(-Z[te] @ w))
    dec = np.abs(p_all - 0.5) > 0.05

    def acc(m: np.ndarray) -> float | None:
        return round(float(((p_all[m] > 0.5) == (y[m] > 0.5)).mean()), 3) if m.any() else None

    def r3(v: float | None) -> float | None:
        return None if v is None else round(v, 3)

    w = newton(Z, y)
    return {"features": names, "cv_acc": acc(np.ones(len(y), bool)), "cv_acc_decisive": acc(dec),
            "decisive_share": round(float(dec.mean()), 3), "cv_auc": r3(auc(p_all, y)),
            "cv_auc_by_round": {b: r3(auc(p_all[m], y[m])) if (m := (rnd >= lo) & (rnd <= hi)).any() else None
                                for b, (lo, hi) in BUCKETS.items()},
            "coefficients": {"bias": float(f"{w[0]:.4g}"), **{n: float(f"{v:.4g}") for n, v in zip(names, w[1:])}}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--dry", action="store_true", help="print, do not write")
    a = ap.parse_args(argv)
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.maps_ai.probook import manifest_sha256
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.propos import select_records

    w0 = time.perf_counter()
    gd = load_game_data()
    ds = DS.default_dataset_dir()
    sel, _ = select_records(DS.load_matches(ds), "pro")
    rows = extract(sel, gd)
    F = features(rows, gd)
    y = np.array([x["win"] for x in rows], dtype=float)
    rnd = np.array([x["round"] for x in rows])
    matches = sorted({x["match"] for x in rows})
    fold_of = {m: i % FOLDS for i, m in enumerate(matches)}
    fold = np.array([fold_of[x["match"]] for x in rows])
    table = {k: cv(F, y, fold, rnd, names) for k, names in FEATURE_SETS.items()}
    fit = table["3"]["coefficients"]
    dev = {n: round(abs(fit[n] - s) / abs(s), 4) for n, s in SPEC_ROW3.items()}
    ok = all(v <= TOLERANCE for v in dev.values())
    use = {n: fit[n] for n in SPEC_ROW3} if ok else dict(SPEC_ROW3)
    out = {
        "schema": "value_fit/1",
        "manifest_sha": manifest_sha256(ds),
        "dataset_dir": str(ds),
        "matches": len(sel),
        "matches_with_winner": len(matches),
        "n_rows": len(rows),
        "wins": int(y.sum()),
        "rows_by_round": {b: int(((rnd >= lo) & (rnd <= hi)).sum()) for b, (lo, hi) in BUCKETS.items()},
        "beta_L": use["lives"],
        "beta_E": use["rate_x_rrem"],
        "beta_P": use["powers"],
        "beta_D": -use["def_steps"],
        "coefficients": use,
        "coefficients_refit": {n: fit[n] for n in SPEC_ROW3},
        "spec_row3": SPEC_ROW3,
        "deviation_rel": dev,
        "within_tolerance": ok,
        "cv_table": table,
        "beta_note": ("V (spec §1.2): logit = beta_L x (L_worst - EV L') + beta_E x (EV E - EV E') + beta_P x (P - EV P')"
                      " - beta_D x (D - EV D'); beta_E is the rate x R_rem coefficient applied to the forward economy E"
                      " (cash enters only through E: the fitted negative cash coefficient is a dataset confound, never"
                      " used, spec §1.1 (iii)); beta_D is minus the fitted def-steps coefficient; the intercept is not"
                      " used (symmetric rows: every row has its mirror)."),
        "source_note": ("tools/fit_value.py over propos.select_records(rooms='pro') of the dataset at dataset_dir"
                        " (manifest sha256 manifest_sha): one row per player-match per round start r1-40 (both"
                        " round_state rows complete), board from the record's actions; logistic regression, Newton on"
                        f" standardised features, L2 {L2}, {ITERS} iterations, {FOLDS}-fold CV by match (sorted ids mod"
                        f" {FOLDS}); every row used (no subsampling). Re-creates the design fit (spec §1.1, scratch"
                        " v2_extract.py / v2_fit3.py)."),
        "deviation_note": ("" if ok else
                           "the refit is more than 5 % from the spec's row 3 on "
                           + ", ".join(f"{n} ({fit[n]:.4g} vs {SPEC_ROW3[n]:.4g})" for n in SPEC_ROW3
                                       if dev[n] > TOLERANCE)
                           + ": the spec's numbers are kept in beta_* / coefficients"),
        "wall_s": round(time.perf_counter() - w0, 1),
    }
    text = json.dumps(out, indent=1)
    print(json.dumps({k: out[k] for k in ("n_rows", "wins", "matches", "beta_L", "beta_E", "beta_P", "beta_D",
                                          "deviation_rel", "within_tolerance", "wall_s")}))
    for k, row in table.items():
        print(k, json.dumps({x: row[x] for x in ("cv_acc", "cv_acc_decisive", "cv_auc", "cv_auc_by_round",
                                                 "coefficients")}))
    if not a.dry:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
        print("wrote", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
