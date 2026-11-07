"""Train the learned value (``bloonsim/search/value_model.py``) on ``value_rows.npz`` (``tools/build_value_rows.py``).

    python3 -I tools/venv_run.py . tools/train_value.py [--rows PATH] [--max-rows N] [--iters 300] [--no-refit]

Split by match (crc32 of the match id mod 5 == 0 -> held out, the live sessions included by the same rule). Each
match weighs the same (a row weighs 1 / its match's rows). A gradient-boosted classifier
(``HistGradientBoostingClassifier``, monotone in ``value_model.MONOTONE``) against a logistic baseline (standardised
features): held-out AUC overall and per round band (r1-5, 6-10, 11-15, 16-20, 21+), log-loss. The saved classifier
is refitted on every row (``--no-refit``: the train split's), ``bloonsim/search/value_model.pkl``, with the card
``value_model.json`` (features, the held-out table, the logistic baseline's coefficients: the fallback without
scikit-learn).
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BANDS = (("r1-5", 0, 5), ("r6-10", 6, 10), ("r11-15", 11, 15), ("r16-20", 16, 20), ("r21+", 21, 10 ** 6))


def _metrics(y, p, w, rounds) -> dict:
    import numpy as np
    from sklearn.metrics import log_loss, roc_auc_score

    out = {"n": int(len(y)), "auc": round(float(roc_auc_score(y, p, sample_weight=w)), 4),
           "logloss": round(float(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6), sample_weight=w)), 4), "bands": {}}
    for name, lo, hi in BANDS:
        m = (rounds >= lo) & (rounds <= hi)
        if m.sum() >= 50 and len(set(y[m].tolist())) == 2:
            out["bands"][name] = {"n": int(m.sum()), "auc": round(float(roc_auc_score(y[m], p[m], sample_weight=w[m])), 4)}
    return out


def main(argv: list[str] | None = None) -> int:
    import numpy as np
    import sklearn
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score

    from bloonsim.search import value_model as VM
    from bloonsim.trace.dataset import default_dataset_dir

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--rows", default=str(default_dataset_dir() / "value_rows.npz"))
    ap.add_argument("--max-rows", type=int, default=None, help="a seeded uniform subsample (the burst's cap)")
    # 2026-11-08: 300 / 0.05 / 31 / 200 held out AUC 0.686 at log-loss 0.724 (worse than a coin: the rows of one
    # match share its outcome, 231 train matches); these keep the AUC at log-loss 0.649
    ap.add_argument("--iters", type=int, default=150)
    ap.add_argument("--lr", type=float, default=0.03)
    ap.add_argument("--leaves", type=int, default=8)
    ap.add_argument("--min-leaf", type=int, default=2000)
    ap.add_argument("--no-refit", action="store_true")
    ap.add_argument("--out", default=str(VM.MODEL_PATH))
    a = ap.parse_args(argv)
    t0 = time.time()
    d = np.load(a.rows, allow_pickle=False)
    feats = tuple(str(f) for f in d["features"])
    if feats != VM.FEATURES:
        raise SystemExit("value_rows.npz features differ from value_model.FEATURES: rebuild the rows")
    X, y, match, rounds, source = d["X"].astype(np.float64), d["y"].astype(int), d["match"], d["round"], d["source"]
    ids = [str(s) for s in d["match_ids"]]
    if a.max_rows is not None and len(y) > a.max_rows:
        keep = np.sort(np.random.default_rng(1).choice(len(y), size=int(a.max_rows), replace=False))
        X, y, match, rounds, source = X[keep], y[keep], match[keep], rounds[keep], source[keep]
    counts = np.bincount(match, minlength=len(ids)).astype(float)
    w = 1.0 / counts[match]
    w *= len(w) / w.sum()
    held = np.array([zlib.crc32(m.encode()) % 5 == 0 for m in ids])
    te = held[match]
    tr = ~te
    print(f"rows {len(y)} (train {int(tr.sum())}, held out {int(te.sum())}; matches {int((~held).sum())} / "
          f"{int(held.sum())}; live rows {int(source.sum())}, held out {int((source[te] == 1).sum())})", flush=True)

    def gbm():
        return HistGradientBoostingClassifier(max_iter=int(a.iters), learning_rate=float(a.lr),
                                              max_leaf_nodes=int(a.leaves), min_samples_leaf=int(a.min_leaf),
                                              l2_regularization=1.0,
                                              monotonic_cst=list(VM.MONOTONE), early_stopping=False, random_state=1)

    g = gbm().fit(X[tr], y[tr], sample_weight=w[tr])
    pg = g.predict_proba(X[te])[:, 1]
    mu, sc = X[tr].mean(axis=0), X[tr].std(axis=0)
    sc[sc <= 1e-9] = 1.0
    lg = LogisticRegression(C=1.0, max_iter=2000).fit((X[tr] - mu) / sc, y[tr], sample_weight=w[tr])
    pl = lg.predict_proba((X[te] - mu) / sc)[:, 1]
    res = {"gbm": _metrics(y[te], pg, w[te], rounds[te]), "logistic": _metrics(y[te], pl, w[te], rounds[te])}
    live = te & (source == 1)
    if live.sum() >= 20 and len(set(y[live].tolist())) == 2:
        res["gbm"]["live_auc"] = round(float(roc_auc_score(y[live], g.predict_proba(X[live])[:, 1])), 4)
    for k in ("gbm", "logistic"):
        r = res[k]
        bands = " ".join(f"{b} {v['auc']:.3f}" for b, v in r["bands"].items())
        print(f"{k:9s} AUC {r['auc']:.4f} logloss {r['logloss']:.4f} | {bands}", flush=True)
    model = g
    if not a.no_refit:
        model = gbm().fit(X, y, sample_weight=w)
    out = Path(a.out)
    with open(out, "wb") as fh:
        pickle.dump({"model": model, "features": VM.FEATURES, "version": VM.VERSION,
                     "sklearn": sklearn.__version__}, fh, protocol=pickle.HIGHEST_PROTOCOL)
    card = {"schema": VM.VERSION, "features": list(VM.FEATURES), "monotone": list(VM.MONOTONE),
            "rows": int(len(y)), "matches": len(ids), "live_rows": int(source.sum()),
            "split": "crc32(match_id) % 5 == 0 held out; a row weighs 1 / its match's rows",
            "gbm": {"max_iter": int(a.iters), "learning_rate": float(a.lr), "max_leaf_nodes": int(a.leaves),
                    "min_samples_leaf": int(a.min_leaf), "l2_regularization": 1.0, "refit_on_all": not a.no_refit},
            "heldout": res, "sklearn": sklearn.__version__,
            "logistic": {"coef": [round(float(c), 6) for c in lg.coef_[0]], "intercept": round(float(lg.intercept_[0]), 6),
                         "mean": [round(float(x), 4) for x in mu], "scale": [round(float(x), 4) for x in sc]},
            "built_s": round(time.time() - t0, 1)}
    out.with_suffix(".json").write_text(json.dumps(card, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB) and {out.with_suffix('.json').name}, "
          f"{time.time() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
