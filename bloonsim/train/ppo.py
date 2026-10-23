"""The PPO update of the margin policy and its value heads (branch ``train-value``; G4 plan §3.8 "Targets and
update"; ``docs/training/VALUE.md``). torch inside functions only.

    net, stats = fit(ds, PPOCfg(seed=1, threads=1))           # a fresh MarginNet (or ``net=`` to continue one)
    arrays = model.export_arrays(net, trained=stats.trained)  # -> write_behaviour(..., arrays=arrays)

Loss per minibatch = PPO clip (``clip`` 0.2) on the masked policy + ``c_win`` 0.5 x BCE(win) + ``c_lives`` 0.1 x
MSE(lives60) - ``c_ent`` 0.01 x entropy; Adam (``lr`` 3e-4), ``epochs`` 3, ``minibatch`` 4 096, grad-norm clip 1.0.
The policy whose probability enters the ratio is the sampler's: ``(1 - eps) softmax(logits / T) + eps / n_valid``
with each row's ``T`` / ``eps`` (``SampledPolicy``), so the ratio is 1 when the weights are the behaviour's; the
entropy is the masked softmax's. Advantages: GAE on ``2 p_win - 1`` of the model before the update (``data``),
normalised over the set (mean 0, sd 1). A fresh model first fits its value heads alone for ``value_warmup`` epochs
(otherwise the first generation's advantages come from an untrained win head).

Determinism: ``torchio.set_determinism(seed, threads)`` before the model is built; the minibatch order is a
``torch.Generator`` seeded with ``seed``; with ``threads = 1`` two fits export identical npz bytes (tested).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from bloonsim.train.data import Dataset


@dataclass(frozen=True)
class PPOCfg:
    clip: float = 0.2
    c_win: float = 0.5
    c_lives: float = 0.1
    c_ent: float = 0.01
    lr: float = 3e-4
    epochs: int = 3
    minibatch: int = 4096
    grad_clip: float = 1.0
    lam: float = 0.95
    gamma: float = 1.0
    value_warmup: int = 1
    adv_norm: bool = True
    seed: int = 1
    threads: int = 1


@dataclass
class FitStats:
    rows: int = 0
    games: int = 0
    steps: int = 0
    epochs: list[dict[str, float]] = field(default_factory=list)
    before: dict[str, float] = field(default_factory=dict)
    after: dict[str, float] = field(default_factory=dict)
    trained: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tensors(ds: Dataset, idx: Any = None) -> dict[str, Any]:
    import torch

    sel = slice(None) if idx is None else idx
    mask = np.array(ds.mask[sel], dtype=bool, copy=True)
    ch = np.asarray(ds.choice[sel], dtype=np.int64)
    mask[np.arange(mask.shape[0]), ch] = True  # the taken option is valid by construction (guard the ratio)
    return {"x": torch.from_numpy(np.ascontiguousarray(ds.x[sel], dtype=np.float32)),
            "ox": torch.from_numpy(np.ascontiguousarray(ds.ox[sel], dtype=np.float32)),
            "mask": torch.from_numpy(mask), "choice": torch.from_numpy(ch),
            "logp": torch.from_numpy(np.asarray(ds.logp[sel], dtype=np.float32)),
            "win": torch.from_numpy(np.asarray(ds.win[sel], dtype=np.float32)),
            "lives60": torch.from_numpy(np.asarray(ds.lives60[sel], dtype=np.float32)),
            "t": torch.from_numpy(np.asarray(ds.temperature[sel], dtype=np.float32)),
            "eps": torch.from_numpy(np.asarray(ds.epsilon[sel], dtype=np.float32))}


def behaviour_logp(logits: Any, mask: Any, choice: Any, t: Any, eps: Any) -> Any:
    """log of the sampler's mixture probability of ``choice`` (``SampledPolicy.probs``; ``t <= 0``: the argmax)."""
    import torch

    n_valid = mask.sum(dim=1).clamp(min=1).to(logits.dtype)
    safe_t = torch.where(t > 0, t, torch.ones_like(t))
    z = torch.where(mask, logits / safe_t.unsqueeze(1), torch.full_like(logits, float("-inf")))
    soft = torch.softmax(z, dim=1)
    greedy = torch.nn.functional.one_hot(torch.argmax(z, dim=1), logits.shape[1]).to(logits.dtype)
    p = torch.where((t > 0).unsqueeze(1), soft, greedy)
    p = (1.0 - eps).unsqueeze(1) * p + (eps / n_valid).unsqueeze(1) * mask.to(logits.dtype)
    pc = p.gather(1, choice.unsqueeze(1)).squeeze(1)
    return torch.log(pc.clamp(min=1e-12))


def masked_entropy(logits: Any, mask: Any) -> Any:
    import torch

    z = torch.where(mask, logits, torch.full_like(logits, float("-inf")))
    lp = torch.where(mask, torch.log_softmax(z, dim=1), torch.zeros_like(z))  # 0 off the mask: no 0 x inf grads
    p = torch.where(mask, lp.exp(), torch.zeros_like(z))
    return -(p * lp).sum(dim=1)


def loss_terms(net: Any, b: dict[str, Any], adv: Any, cfg: PPOCfg, *, policy: bool = True) -> dict[str, Any]:
    """The loss of one minibatch ``b`` (``_tensors``) with advantages ``adv``: ``total``, ``policy``, ``win``,
    ``lives``, ``entropy``, ``kl`` (mean old - new log p), ``clip_frac``."""
    import torch
    import torch.nn.functional as fn

    logits, win_logit, lives = net(b["x"], b["ox"], b["mask"])
    l_win = fn.binary_cross_entropy_with_logits(win_logit, b["win"])
    l_lives = fn.mse_loss(lives, b["lives60"])
    if policy:
        lp = behaviour_logp(logits, b["mask"], b["choice"], b["t"], b["eps"])
        ratio = torch.exp(lp - b["logp"])
        s1 = ratio * adv
        s2 = torch.clamp(ratio, 1.0 - cfg.clip, 1.0 + cfg.clip) * adv
        l_pol = -torch.min(s1, s2).mean()
        ent = masked_entropy(logits, b["mask"]).mean()
        kl = (b["logp"] - lp).mean()
        clip_frac = ((ratio - 1.0).abs() > cfg.clip).to(torch.float32).mean()
        total = l_pol + cfg.c_win * l_win + cfg.c_lives * l_lives - cfg.c_ent * ent
    else:
        l_pol = ent = kl = clip_frac = torch.zeros(())
        total = cfg.c_win * l_win + cfg.c_lives * l_lives
    return {"total": total, "policy": l_pol, "win": l_win, "lives": l_lives, "entropy": ent, "kl": kl,
            "clip_frac": clip_frac}


def values_of(net: Any, ds: Dataset, *, chunk: int = 8192) -> np.ndarray:
    """``2 p_win - 1`` of every row (float32)."""
    import torch

    out = []
    net.eval()
    with torch.no_grad():
        for a in range(0, len(ds), chunk):
            x = torch.from_numpy(np.ascontiguousarray(ds.x[a:a + chunk], dtype=np.float32))
            out.append((2.0 * torch.sigmoid(net.win_logit(net.embed(x))) - 1.0).numpy())
    net.train()
    return np.concatenate(out).astype(np.float32) if out else np.zeros(0, np.float32)


def advantages(net: Any, ds: Dataset, cfg: PPOCfg) -> np.ndarray:
    adv, _ = ds.advantages(values_of(net, ds), lam=cfg.lam, gamma=cfg.gamma)
    if cfg.adv_norm and adv.shape[0] > 1:
        sd = float(adv.std())
        adv = ((adv - float(adv.mean())) / (sd if sd > 1e-8 else 1.0)).astype(np.float32)
    return adv


def evaluate_loss(net: Any, ds: Dataset, adv: np.ndarray, cfg: PPOCfg) -> dict[str, float]:
    """The loss terms on the whole set (no gradient)."""
    import torch

    net.eval()
    with torch.no_grad():
        t = loss_terms(net, _tensors(ds), torch.from_numpy(np.asarray(adv, np.float32)), cfg)
    net.train()
    return {k: round(float(v), 6) for k, v in t.items()}


def fit(ds: Dataset, cfg: PPOCfg = PPOCfg(), *, net: Any = None, f: int | None = None, g: int | None = None
        ) -> tuple[Any, FitStats]:
    """PPO on ``ds`` (module docstring); returns the net and the statistics. ``net`` None = a fresh
    ``model.margin_net(f, g)`` (``f`` / ``g`` default to the set's shapes)."""
    import torch

    from bloonsim.train.model import margin_net
    from bloonsim.train.torchio import set_determinism

    set_determinism(cfg.seed, cfg.threads)
    fresh = net is None
    if fresh:
        net = margin_net(int(f or ds.x.shape[1]), int(g or ds.ox.shape[2]))
    st = FitStats(rows=len(ds), games=ds.games)
    st.trained = {"rows": len(ds), "games": ds.games, "data": ds.digest(), "cfg": asdict(cfg)}
    if len(ds) == 0:
        return net, st
    opt = torch.optim.Adam(net.parameters(), lr=cfg.lr)
    gen = torch.Generator().manual_seed(int(cfg.seed))
    n = len(ds)
    mb = max(1, min(int(cfg.minibatch), n))

    def epoch(adv: np.ndarray, policy: bool) -> dict[str, float]:
        perm = torch.randperm(n, generator=gen).numpy()
        acc: dict[str, float] = {}
        k = 0
        for a in range(0, n, mb):
            idx = np.sort(perm[a:a + mb])
            b = _tensors(ds, idx)
            terms = loss_terms(net, b, torch.from_numpy(adv[idx]), cfg, policy=policy)
            opt.zero_grad()
            terms["total"].backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), cfg.grad_clip)
            opt.step()
            st.steps += 1
            for key, v in terms.items():
                acc[key] = acc.get(key, 0.0) + float(v.detach())
            k += 1
        return {key: round(v / max(1, k), 6) for key, v in acc.items()}

    zeros = np.zeros(n, np.float32)
    if fresh:
        for _ in range(int(cfg.value_warmup)):
            row = epoch(zeros, policy=False)
            row["phase"] = "value_warmup"  # type: ignore[assignment]
            st.epochs.append(row)
    adv = advantages(net, ds, cfg)
    st.before = evaluate_loss(net, ds, adv, cfg)
    for _ in range(int(cfg.epochs)):
        st.epochs.append(epoch(adv, policy=True))
    st.after = evaluate_loss(net, ds, adv, cfg)
    return net, st


def brier(net_or_policy: Any, ds: Dataset) -> float | None:
    """Mean ``(p_win - win)^2`` over the rows (a torch net or a numpy ``NetPolicy``); None without rows."""
    if len(ds) == 0:
        return None
    if hasattr(net_or_policy, "win_prob"):
        p = net_or_policy.win_prob(ds.x)
    else:
        v = values_of(net_or_policy, ds)
        p = (v + 1.0) / 2.0
    return float(np.mean((np.asarray(p, np.float64) - ds.win.astype(np.float64)) ** 2))


__all__ = ["FitStats", "PPOCfg", "advantages", "behaviour_logp", "brier", "evaluate_loss", "fit", "loss_terms",
           "masked_entropy", "values_of"]
