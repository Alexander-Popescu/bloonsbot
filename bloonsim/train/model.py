"""The margin policy / value network (branch ``train-value``; G4 plan §3.8 "Model", §4.5; ``docs/training/VALUE.md``).
torch is imported inside functions only: importing this module never imports torch.

    net = margin_net(F, G)                      # torch.nn.Module; F = features.F (206), G = features.G (24)
    logits, win_logit, lives = net(x, ox, mask) # x [N, F], ox [N, K, G], mask bool [N, K] -> [N, K] (-inf off the
                                                #   mask), [N] P(win) logit, [N] lives lost in the next 60 s / 150
    arrays = export_arrays(net, trained={...})  # the hold_value bundle (kind margin_v1, features "s1/o1")
    net2 = net_from_arrays(arrays)              # the same weights back in torch (warm start of the next generation)

**Layout** (the numpy twin is ``behaviour.NetPolicy`` over the five nets of the bundle; ``decision/nets.py`` checks
the shapes): ``state`` = Linear(F, 256) ReLU Linear(256, 128), ``option`` = Linear(G, 64), ``joint`` = Linear(192,
64) ReLU Linear(64, 1) on ``[relu(state(x)) || relu(option(o))]`` per option (the logit), ``v_win`` = Linear(128, 64)
ReLU Linear(64, 1) Sigmoid, ``v_lives`` = Linear(128, 64) ReLU Linear(64, 1), both on ``relu(state(x))``. The two
embeddings' ReLU is applied by the composer (here and in ``NetPolicy``), because a net of the npz format ends in no
activation, sigmoid or tanh (``torchio.mlp_layout``). Parameters: 116 k at F = 206, G = 24 (the plan's "~80 k" was
written for F ~ 170 and without the option encoder's bias count; the shapes are the plan's).
"""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

HOOK = "hold_value"
KIND = "margin_v1"
FEATURES = "s1/o1"
STATE_HIDDEN = (256, 128)
OPTION_DIM = 64
JOINT_HIDDEN = 64
HEAD_HIDDEN = 64
NETS = ("joint", "option", "state", "v_lives", "v_win")

_CLASS: dict[str, Any] = {}


def _margin_class() -> Any:
    if "MarginNet" in _CLASS:
        return _CLASS["MarginNet"]
    import torch
    from torch import nn

    class MarginNet(nn.Module):
        """See the module docstring."""

        def __init__(self, f: int, g: int) -> None:
            super().__init__()
            self.f, self.g = int(f), int(g)
            h1, h2 = STATE_HIDDEN
            self.state = nn.Sequential(nn.Linear(self.f, h1), nn.ReLU(), nn.Linear(h1, h2))
            self.option = nn.Sequential(nn.Linear(self.g, OPTION_DIM))
            self.joint = nn.Sequential(nn.Linear(h2 + OPTION_DIM, JOINT_HIDDEN), nn.ReLU(), nn.Linear(JOINT_HIDDEN, 1))
            self.v_win = nn.Sequential(nn.Linear(h2, HEAD_HIDDEN), nn.ReLU(), nn.Linear(HEAD_HIDDEN, 1), nn.Sigmoid())
            self.v_lives = nn.Sequential(nn.Linear(h2, HEAD_HIDDEN), nn.ReLU(), nn.Linear(HEAD_HIDDEN, 1))

        def embed(self, x: Any) -> Any:
            return torch.relu(self.state(x))

        def win_logit(self, hs: Any) -> Any:
            """The P(win) logit (``v_win`` without its sigmoid: BCE with logits in training)."""
            return self.v_win[2](self.v_win[1](self.v_win[0](hs))).squeeze(-1)

        def forward(self, x: Any, ox: Any, mask: Any) -> tuple[Any, Any, Any]:
            hs = self.embed(x)                                   # [N, 128]
            ho = torch.relu(self.option(ox))                     # [N, K, 64]
            k = ox.shape[1]
            j = torch.cat([hs.unsqueeze(1).expand(-1, k, -1), ho], dim=-1)
            logits = self.joint(j).squeeze(-1)                   # [N, K]
            logits = logits.masked_fill(~mask, float("-inf"))
            return logits, self.win_logit(hs), self.v_lives(hs).squeeze(-1)

    _CLASS["MarginNet"] = MarginNet
    return MarginNet


def margin_net(f: int, g: int) -> Any:
    """A fresh :class:`MarginNet` (torch's default init under the current ``torch.manual_seed``)."""
    return _margin_class()(f, g)


def n_params(net: Any) -> int:
    return int(sum(p.numel() for p in net.parameters()))


def export_arrays(net: Any, *, trained: Mapping[str, Any] | None = None) -> dict[str, np.ndarray]:
    """The ``hold_value`` bundle of ``net`` (``torchio.export_bundle``: kind ``margin_v1``, features ``s1/o1``)."""
    from bloonsim.train.torchio import export_bundle

    nets = {name: getattr(net, name) for name in NETS}
    return export_bundle(nets, HOOK, kind=KIND, features=FEATURES, trained=dict(trained or {}))


def net_from_arrays(arrays: Mapping[str, np.ndarray]) -> Any:
    """A :class:`MarginNet` with the weights of a ``hold_value`` bundle (the inverse of :func:`export_arrays`)."""
    import torch

    w0 = np.asarray(arrays[f"{HOOK}/state/l0.w"])
    wo = np.asarray(arrays[f"{HOOK}/option/l0.w"])
    net = margin_net(int(w0.shape[0]), int(wo.shape[0]))
    with torch.no_grad():
        for name in NETS:
            seq = getattr(net, name)
            lins = [m for m in seq.children() if isinstance(m, torch.nn.Linear)]
            for i, lin in enumerate(lins):
                w = np.asarray(arrays[f"{HOOK}/{name}/l{i}.w"], dtype=np.float32)
                b = np.asarray(arrays[f"{HOOK}/{name}/l{i}.b"], dtype=np.float32)
                if tuple(lin.weight.shape) != (w.shape[1], w.shape[0]):
                    raise ValueError(f"{name}/l{i}: shape {w.shape} does not fit {tuple(lin.weight.shape)}")
                lin.weight.copy_(torch.from_numpy(np.ascontiguousarray(w.T)))
                lin.bias.copy_(torch.from_numpy(np.ascontiguousarray(b)))
    return net


def load_arrays(path: Any) -> dict[str, np.ndarray]:
    """The ``hold_value`` arrays of a behaviour's npz (or any npz with them)."""
    with np.load(path, allow_pickle=False) as z:
        return {str(k): np.asarray(z[k]) for k in z.files if str(k).startswith(HOOK + "/")}


__all__ = ["FEATURES", "HOOK", "KIND", "NETS", "export_arrays", "load_arrays", "margin_net", "n_params",
           "net_from_arrays"]
