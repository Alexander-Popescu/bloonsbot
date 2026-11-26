"""The network: two hidden layers of :data:`HIDDEN` (ReLU), a policy head (a softmax over the unmasked moves) and a
value head (linear: a game's return can pass 1). Forward only (numpy, float32); weights in an ``.npz`` of the names in :data:`NAMES`."""

from __future__ import annotations

from pathlib import Path

import numpy as np

HIDDEN = 256
NAMES = ("w1", "b1", "w2", "b2", "wp", "bp", "wv", "bv")


class MLP:
    def __init__(self, **w: np.ndarray) -> None:
        self.w = {k: np.asarray(w[k], dtype=np.float32) for k in NAMES}

    @classmethod
    def random(cls, n_in: int, n_out: int, seed: int, hidden: int = HIDDEN) -> "MLP":
        """He-initialised layers, zero biases, small heads."""
        g = np.random.default_rng(int(seed))
        he = lambda a, b: g.standard_normal((a, b)) * np.sqrt(2.0 / a)  # noqa: E731
        return cls(w1=he(n_in, hidden), b1=np.zeros(hidden), w2=he(hidden, hidden), b2=np.zeros(hidden),
                   wp=he(hidden, n_out) * 0.01, bp=np.zeros(n_out), wv=he(hidden, 1) * 0.01, bv=np.zeros(1))

    @classmethod
    def load(cls, path: str | Path) -> "MLP":
        with np.load(path) as d:
            return cls(**{k: d[k] for k in NAMES})

    def save(self, path: str | Path) -> None:
        np.savez(path, **self.w)

    def forward(self, x: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, float]:
        """(the move probabilities, 0 on masked moves; the value) of one observation."""
        w = self.w
        h = np.maximum(x @ w["w1"] + w["b1"], 0.0)
        h = np.maximum(h @ w["w2"] + w["b2"], 0.0)
        z = np.where(mask, h @ w["wp"] + w["bp"], -np.inf)
        p = np.exp(z - z.max())
        return p / p.sum(), float((h @ w["wv"] + w["bv"])[0])


__all__ = ["HIDDEN", "MLP", "NAMES"]
