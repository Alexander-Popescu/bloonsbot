"""The network: two hidden layers of :data:`HIDDEN` (ReLU), a policy head (a softmax over the unmasked moves) and a
value head (linear: a game's return can pass 1). Forward only (numpy, float32); weights in an ``.npz`` of the names in
:data:`NAMES` and ``sig``, the signature of the env they were made for (``net_lib.env.Env.sig``; checked on load)."""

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
    def load(cls, path: str | Path, sig: str) -> "MLP":
        """The weights of ``path``; refused (``ValueError``) when their signature is not ``sig`` (``Env.sig``)."""
        with np.load(path) as d:
            check_sig(str(d["sig"]) if "sig" in d.files else None, sig, f"weights {path}")
            return cls(**{k: d[k] for k in NAMES})

    def save(self, path: str | Path, sig: str) -> None:
        save(path, self.w, sig)

    def forward(self, x: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, float]:
        """(the move probabilities, 0 on masked moves; the value) of one observation."""
        w = self.w
        h = np.maximum(x @ w["w1"] + w["b1"], 0.0)
        h = np.maximum(h @ w["w2"] + w["b2"], 0.0)
        z = np.where(mask, h @ w["wp"] + w["bp"], -np.inf)
        p = np.exp(z - z.max())
        return p / p.sum(), float((h @ w["wv"] + w["bv"])[0])


def save(path: str | Path, w: dict, sig: str) -> str:
    """The weights ``w`` with their signature ``sig`` to ``path``."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **w, sig=np.array(sig))
    return str(path)


_TAKEN: set = set()


def check_sig(found: str | None, want: str, what: str) -> None:
    """Refuse (``ValueError``) ``what`` unless its signature ``found`` is ``want`` (``Env.sig``), naming the parts
    that differ; one that differs only in ``"freeze"`` (and is not a ``--no-freeze`` check run's) is taken, one line
    printed per pair of freezes."""
    import json

    from net_lib.freeze import UNUSABLE

    if found == want:
        return
    if found is None:
        raise ValueError(f"{what}: no signature (made before signatures, or by other code): refused")
    a, b = json.loads(found), json.loads(want)
    if a.get("freeze") != UNUSABLE and {**a, "freeze": 0} == {**b, "freeze": 0}:  # the same env, another freeze
        if (a.get("freeze"), b.get("freeze")) not in _TAKEN:
            _TAKEN.add((a.get("freeze"), b.get("freeze")))
            print(f"signature: {what} (and the rest of freeze {str(a.get('freeze'))[:16]}) taken under freeze "
                  f"{str(b.get('freeze'))[:16]}: the env signature is the same", flush=True)
        return

    def part(k: str) -> str:
        x, y = a.get(k), b.get(k)
        if isinstance(x, list) and isinstance(y, list):
            return f"{k} (stored only {[v for v in x if v not in y]}, this code only {[v for v in y if v not in x]})"
        return f"{k} (stored {x}, this code {y})"

    diff = [part(k) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    raise ValueError(f"{what}: signature differs in {'; '.join(diff)}: refused")


__all__ = ["HIDDEN", "MLP", "NAMES", "check_sig", "save"]
