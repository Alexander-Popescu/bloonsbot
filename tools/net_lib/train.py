"""Supervised training of :class:`~net_lib.mlp.MLP`'s policy (numpy): masked softmax cross-entropy, each row
weighted by ``1 / sqrt(its move's share of the rows)`` (normalised to a mean of 1: "wait" does not swamp the rest),
Adam, minibatches. The value head is left as initialised.

:func:`toy` is the check with a known answer: the move is the unmasked one of the first 8 with the largest input
(random masks; those 8 inputs a permutation of 0, 1/8, ... 7/8, the other 197 uniform noise), a rule the masked
softmax of a linear layer gets exactly; the network must reach 99%.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from net_lib.mlp import MLP


def logits(net: MLP, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    w = net.w
    h1 = np.maximum(x @ w["w1"] + w["b1"], 0.0)
    h2 = np.maximum(h1 @ w["w2"] + w["b2"], 0.0)
    return h1, h2, h2 @ w["wp"] + w["bp"]


def predict(net: MLP, x: np.ndarray, m: np.ndarray, batch: int = 8192) -> np.ndarray:
    out = np.zeros(len(x), dtype=np.int64)
    for i in range(0, len(x), batch):
        z = logits(net, x[i:i + batch])[2]
        out[i:i + batch] = np.where(m[i:i + batch], z, -np.inf).argmax(axis=1)
    return out


def weights_of(y: np.ndarray, n_moves: int, wait: float = 1.0) -> np.ndarray:
    """Row weights: ``1 / sqrt(the move's share)``, "wait" rows (move 0) times ``wait``, mean 1."""
    n = np.bincount(y, minlength=n_moves).astype(np.float64)
    w = 1.0 / np.sqrt(np.maximum(n, 1.0) / len(y))
    w[0] *= float(wait)
    rw = w[y]
    return (rw / rw.mean()).astype(np.float32)


def fit(x: np.ndarray, m: np.ndarray, y: np.ndarray, epochs: int = 10, lr: float = 1e-3, batch: int = 512,
        seed: int = 0, net: MLP | None = None, rw: np.ndarray | None = None, log: Any = print) -> MLP:
    """Train (a copy of ``net``, else a fresh one) on rows ``x``, masks ``m``, moves ``y``, row weights ``rw``."""
    y = y.astype(np.int64)
    net = MLP(**{k: v.copy() for k, v in net.w.items()}) if net is not None else MLP.random(x.shape[1], m.shape[1], seed)
    rw = np.ones(len(y), np.float32) if rw is None else rw
    keys = ("w1", "b1", "w2", "b2", "wp", "bp")
    mo = {k: np.zeros_like(net.w[k]) for k in keys}
    ve = {k: np.zeros_like(net.w[k]) for k in keys}
    g, t, b1, b2 = np.random.default_rng(seed), 0, 0.9, 0.999
    for ep in range(epochs):
        t0, tot, n = time.perf_counter(), 0.0, 0
        order = g.permutation(len(y))
        for i in range(0, len(y), batch):
            j = order[i:i + batch]
            xb, mb, yb, wb = x[j], m[j], y[j], rw[j]
            h1, h2, z = logits(net, xb)
            z = np.where(mb, z, -np.inf)
            z = z - z.max(axis=1, keepdims=True)
            p = np.exp(z)
            p /= p.sum(axis=1, keepdims=True)
            r = np.arange(len(yb))
            tot += float(-(wb * np.log(np.maximum(p[r, yb], 1e-12))).sum())
            n += len(yb)
            dz = p
            dz[r, yb] -= 1.0
            dz *= (wb / wb.sum())[:, None]
            w = net.w
            grads = {"wp": h2.T @ dz, "bp": dz.sum(axis=0)}
            dh = (dz @ w["wp"].T) * (h2 > 0)
            grads["w2"], grads["b2"] = h1.T @ dh, dh.sum(axis=0)
            dh = (dh @ w["w2"].T) * (h1 > 0)
            grads["w1"], grads["b1"] = xb.T @ dh, dh.sum(axis=0)
            t += 1
            for k in keys:
                mo[k] = b1 * mo[k] + (1 - b1) * grads[k]
                ve[k] = b2 * ve[k] + (1 - b2) * grads[k] ** 2
                w[k] -= (lr * (mo[k] / (1 - b1 ** t)) / (np.sqrt(ve[k] / (1 - b2 ** t)) + 1e-8)).astype(np.float32)
        log(f"  epoch {ep + 1}/{epochs}: loss {tot / max(1, n):.4f} ({time.perf_counter() - t0:.1f} s)")
    return net


def toy(n: int = 100000, seed: int = 0) -> float:
    """The known-answer check (module docstring): held-out accuracy."""
    g = np.random.default_rng(seed)
    x = g.random((n, 205), dtype=np.float32)
    x[:, :8] = g.permuted(np.tile(np.arange(8, dtype=np.float32) / 8, (n, 1)), axis=1)  # distinct by 1/8
    m = np.zeros((n, 48), dtype=bool)
    m[:, :8] = g.random((n, 8)) < 0.6
    m[np.arange(n), g.integers(0, 8, n)] = True
    y = np.where(m[:, :8], x[:, :8], -1.0).argmax(axis=1)
    k = n * 9 // 10
    net = fit(x[:k], m[:k], y[:k], epochs=60, lr=1e-3, seed=seed, log=lambda s: None)
    acc = float((predict(net, x[k:], m[k:]) == y[k:]).mean())
    print(f"toy: move = the unmasked one of the first 8 with the largest input; held-out accuracy {100 * acc:.2f}% "
          f"({'pass' if acc >= 0.99 else 'FAIL'}: 99% needed)")
    return acc


def report(net: MLP, x: np.ndarray, m: np.ndarray, y: np.ndarray, names: list[str], what: str) -> None:
    """Accuracy overall, without "wait" rows and per move kind (the name's first part, all-in and power whole)."""
    if not len(y):
        return
    pr = predict(net, x, m)
    ok = pr == y
    kind = np.array([nm.split("_")[0] for nm in names])
    act = y != 0
    print(f"{what}: {len(y)} rows, accuracy {100 * ok.mean():.1f}%; the bot acts on {int(act.sum())} "
          f"({100 * act.mean():.1f}%): exact {100 * ok[act].mean():.1f}%, the network waits on "
          f"{100 * (pr[act] == 0).mean():.1f}% of them; the bot waits, the network acts: "
          f"{100 * (pr[~act] != 0).mean():.1f}% of {int((~act).sum())}")
    for k in dict.fromkeys(kind):
        sel = kind[y] == k
        if sel.any():
            print(f"  {k:8s} {int(sel.sum()):7d} rows: {100 * ok[sel].mean():5.1f}% exact, "
                  f"{100 * (kind[pr[sel]] == k).mean():5.1f}% same kind, {100 * (pr[sel] == 0).mean():5.1f}% wait")


def missed(net: MLP, x: np.ndarray, m: np.ndarray, y: np.ndarray, names: list[str], n: int = 3) -> None:
    """The ``n`` most frequent situations where the network waits and the bot acts: (move kind, round, cash to the
    $250 below; the observation's round / ``env.ROUND_CAP`` and log1p(cash) / 10)."""
    from collections import Counter

    from net_lib.env import ROUND_CAP

    pr = predict(net, x, m)
    sel = (y != 0) & (pr == 0)
    c = Counter((names[int(v)].split("_")[0], int(round(float(r) * ROUND_CAP)), int(np.expm1(float(k) * 10) // 250 * 250))
                for v, r, k in zip(y[sel], x[sel, 0], x[sel, 2]))
    print(f"  waits where the bot acts: {int(sel.sum())}; most frequent (kind, round, cash from): "
          + ", ".join(f"{k} x{v}" for k, v in c.most_common(n)))


__all__ = ["missed","fit", "logits", "predict", "report", "toy", "weights_of"]
