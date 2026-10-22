"""Torch <-> numpy for the behaviour weights (branch ``train-infer``; G4 plan §3.2, ``docs/training/INFERENCE.md``).
torch is imported inside functions only: importing this module never imports torch.

    set_determinism(1, threads=1)                       # torch.manual_seed, deterministic algorithms, threads
    arrays = export_mlp(seq, "plan_prior", "main")      # nn.Sequential(Linear, act, ..., Linear[, out act]) ->
                                                        #   {"plan_prior/main/l0.w": float32[in, out], ...}
    arrays = export_bundle({"state": s, ...}, "hold_value", kind="margin_v1", features="s1/o1", trained={...})
    save_npz(path, arrays)                              # deterministic bytes (sorted keys, fixed zip timestamps)
    max_abs_diff(seq, nets.MLP, x)                      # torch vs numpy on x float32[n, in]

The npz layout is ``decision/nets.py``'s (``<hook>/<net>/l<i>.w|b`` + ``<hook>/__spec__``).
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from bloonsim.decision.nets import SPEC_KEY, encode_spec, is_spec_key

#: torch module class name -> activation name of ``nets.MLP``
_ACT_OF = {"ReLU": "relu", "Tanh": "tanh", "Sigmoid": "sigmoid"}
#: modules that are the identity at inference
_SKIP = ("Identity", "Dropout")
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)


def set_determinism(seed: int, threads: int = 1) -> None:
    """``torch.manual_seed(seed)``, ``torch.use_deterministic_algorithms(True)``, ``torch.set_num_threads(threads)``."""
    import torch

    torch.manual_seed(int(seed))
    torch.use_deterministic_algorithms(True)
    torch.set_num_threads(int(threads))


def mlp_layout(seq: Any) -> tuple[list[Any], str, str | None]:
    """The Linear layers of ``seq`` and its (hidden act, out act): ``Linear (act Linear)* [out act]``, one hidden
    activation kind throughout (``relu`` when there is one layer). Anything else raises."""
    import torch

    mods = [m for m in seq.children() if type(m).__name__ not in _SKIP] if isinstance(seq, torch.nn.Sequential) \
        else [seq]
    linears: list[Any] = []
    acts: list[str] = []
    out_act: str | None = None
    for k, m in enumerate(mods):
        name = type(m).__name__
        if isinstance(m, torch.nn.Linear):
            if linears and len(acts) != len(linears):
                raise ValueError(f"two Linear layers without an activation between them (module {k})")
            linears.append(m)
        elif name in _ACT_OF:
            if not linears:
                raise ValueError(f"activation {name} before the first Linear")
            if len(acts) == len(linears):
                raise ValueError(f"two activations in a row (module {k})")
            acts.append(_ACT_OF[name])
        else:
            raise ValueError(f"unsupported module {name} (Linear, ReLU, Tanh, Sigmoid, Identity, Dropout)")
    if not linears:
        raise ValueError("no Linear layer")
    if len(acts) == len(linears):  # an activation after the last Linear: the output activation
        out_act = acts.pop()
        if out_act not in ("sigmoid", "tanh"):
            raise ValueError(f"output activation {out_act!r} (None, sigmoid or tanh)")
    hidden = sorted(set(acts))
    if len(hidden) > 1:
        raise ValueError(f"mixed hidden activations {hidden}")
    return linears, (hidden[0] if hidden else "relu"), out_act


def export_mlp(seq: Any, hook: str, net: str) -> dict[str, np.ndarray]:
    """The arrays of one net: ``<hook>/<net>/l<i>.w`` = ``Linear.weight.T`` (float32[in, out]) and ``.b`` (float32[out],
    zeros without a bias). The activations go in the spec (:func:`net_spec`)."""
    import torch

    _check_name(hook, net)
    linears, _, _ = mlp_layout(seq)
    out: dict[str, np.ndarray] = {}
    with torch.no_grad():
        for i, lin in enumerate(linears):
            w = lin.weight.detach().to(torch.float32).cpu().numpy().T
            b = lin.bias.detach().to(torch.float32).cpu().numpy() if lin.bias is not None \
                else np.zeros((w.shape[1],), dtype=np.float32)
            out[f"{hook}/{net}/l{i}.w"] = np.ascontiguousarray(w, dtype=np.float32)
            out[f"{hook}/{net}/l{i}.b"] = np.ascontiguousarray(b, dtype=np.float32)
    return out


def net_spec(seq: Any) -> dict[str, Any]:
    """``{"act": ..., "out_act": ...}`` of a Sequential (the spec's ``nets.<net>`` entry)."""
    _, act, out_act = mlp_layout(seq)
    return {"act": act, "out_act": out_act}


def export_bundle(nets: Mapping[str, Any], hook: str, *, kind: str = "score", features: str = "",
                  trained: Mapping[str, Any] | None = None) -> dict[str, np.ndarray]:
    """Every net's arrays plus ``<hook>/__spec__`` (``{"kind", "nets", "features", "trained"}``). Kind ``score``
    takes exactly one net (a one-output ``MLPScoreFn``)."""
    if not nets:
        raise ValueError("export_bundle needs at least one net")
    if kind == "score" and len(nets) != 1:
        raise ValueError(f"a 'score' hook has exactly one net, got {sorted(nets)}")
    out: dict[str, np.ndarray] = {}
    spec_nets: dict[str, Any] = {}
    for name in sorted(nets):
        out.update(export_mlp(nets[name], hook, name))
        spec_nets[name] = net_spec(nets[name])
    spec = {"kind": kind, "nets": spec_nets, "features": features, "trained": dict(trained or {})}
    out[f"{hook}/{SPEC_KEY}"] = encode_spec(spec)
    return out


def _check_name(hook: str, net: str) -> None:
    for s in (hook, net):
        if not s or "/" in s or s == SPEC_KEY or s.endswith((".w", ".b")):
            raise ValueError(f"bad hook / net name {s!r}")


# ------------------------------------------------------------------------------------------------------------------
# npz bytes
# ------------------------------------------------------------------------------------------------------------------

def normalise_arrays(arrays: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
    """``__spec__`` arrays as uint8[n], every other array as C-contiguous float32 (what the hash and the inference
    read)."""
    out: dict[str, np.ndarray] = {}
    for name in sorted(arrays):
        a = np.asarray(arrays[name])
        if is_spec_key(name):
            if a.dtype != np.uint8 or a.ndim != 1:
                raise ValueError(f"{name}: a spec array is uint8[n], got {a.dtype}{list(a.shape)}")
            out[name] = np.ascontiguousarray(a)
        else:
            if not np.issubdtype(a.dtype, np.number):
                raise ValueError(f"{name}: numeric array expected, got {a.dtype}")
            out[name] = np.ascontiguousarray(a, dtype=np.float32)
    return out


def npz_bytes(arrays: Mapping[str, np.ndarray]) -> bytes:
    """An ``np.load``-able npz of ``arrays`` (normalised) with deterministic bytes: sorted members, stored (no
    compression), fixed timestamps (``np.savez`` stamps the wall clock into the zip)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, a in normalise_arrays(arrays).items():
            member = io.BytesIO()
            np.lib.format.write_array(member, a, allow_pickle=False)
            info = zipfile.ZipInfo(name + ".npy", date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            zf.writestr(info, member.getvalue())
    return buf.getvalue()


def save_npz(path: str | Path, arrays: Mapping[str, np.ndarray],
             spec: Mapping[str, Mapping[str, Any]] | None = None) -> Path:
    """Write ``arrays`` (plus ``<hook>/__spec__`` for each ``hook -> spec`` of ``spec``) to ``path`` with
    :func:`npz_bytes`. A spec for a hook that already has a ``__spec__`` array raises."""
    allx = dict(arrays)
    for hook, sp in (spec or {}).items():
        key = f"{hook}/{SPEC_KEY}"
        if key in allx:
            raise ValueError(f"{key} given twice (arrays and spec)")
        allx[key] = encode_spec(sp)
    p = Path(path)
    p.write_bytes(npz_bytes(allx))
    return p


def max_abs_diff(torch_module: Any, np_net: Any, x: np.ndarray) -> float:
    """max |torch(x) - numpy(x)| on ``x`` float32[n, in] (``np_net``: an ``nets.MLP`` or any callable)."""
    import torch

    xa = np.ascontiguousarray(x, dtype=np.float32)
    was_training = bool(getattr(torch_module, "training", False))
    torch_module.eval()
    try:
        with torch.no_grad():
            t = torch_module(torch.from_numpy(xa.copy())).detach().to(torch.float32).cpu().numpy()
    finally:
        torch_module.train(was_training)
    n = np.asarray(np_net(xa), dtype=np.float32)
    if t.shape != n.shape:
        t = t.reshape(n.shape)
    return float(np.max(np.abs(t.astype(np.float64) - n.astype(np.float64)))) if n.size else 0.0


__all__ = ["export_bundle", "export_mlp", "max_abs_diff", "mlp_layout", "net_spec", "normalise_arrays",
           "npz_bytes", "save_npz", "set_determinism"]
