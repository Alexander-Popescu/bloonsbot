"""Numpy MLP inference for the behaviour's score functions (branch ``train-infer``; ``docs/training/G4_PLAN_2026-10-21.md``
§3.2, §4.5; ``docs/training/INFERENCE.md``). Numpy float32 only: torch trains (``bloonsim/train/``), this module
plays, and nothing under ``bloonsim/decision/`` imports torch (tested).

    net = MLP((Dense(w0, b0), Dense(w1, b1)), act="relu", out_act="sigmoid")
    net(x)                                   # float32[n, in] -> float32[n, out]: x @ w + b, act between layers
    MLPScoreFn(net, model_hash).score(f)     # the ScoreFn protocol: float32[n, k] -> float32[n] (one output)
    NetBundle(kind, spec, {"state": ..., "option": ...}, model_hash)["state"]   # several named nets of one hook

**npz format** (a behaviour's ``<name>.npz``, read by ``behaviour._fns_from_npz``): per net hook the keys
``<hook>/<net>/l<i>.w`` (float32[in, out]), ``<hook>/<net>/l<i>.b`` (float32[out]) for ``i = 0 .. L-1`` and one
``<hook>/__spec__`` (uint8: the bytes of a JSON object ``{"kind": "score" | "margin_v1" | ..., "nets": {"<net>":
{"act": "relu", "out_act": null}}, "features": "<feature version>", "trained": {...provenance...}}``). Kind ``score``
has exactly one net with one output and builds an :class:`MLPScoreFn`; any other kind builds a :class:`NetBundle`.
The legacy keys ``<hook>.w`` / ``<hook>.b`` keep building ``behaviour.LinearScoreFn``. :func:`net_fns_from_arrays`
parses the ``/`` keys and refuses anything it does not account for (an unknown hook, a net without a spec, a missing
or extra layer, a shape mismatch, an unknown activation).

**Hashing.** A net's ``model_hash`` is sha256[:16] over its hook's arrays sorted by name (name bytes, then the
``__spec__`` array's uint8 bytes or the float32 bytes of every other array): the same rule
:func:`weights_digest` applies to the whole file for ``Behaviour.hash``.

**Determinism.** ``x @ w + b`` in float32, the activations in float32 (sigmoid in the overflow-free form); no
``random`` / ``time`` / ``hash()``; the result depends only on the arrays and the input.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import numpy as np

#: hidden-layer activations and output activations a net may name
ACTS: tuple[str, ...] = ("relu", "tanh", "sigmoid")
OUT_ACTS: tuple[str | None, ...] = (None, "sigmoid", "tanh")
SPEC_KEY = "__spec__"
#: the nets of a known bundle kind (§4.5) and the structural rule they obey; other kinds are free-form
MARGIN_V1_NETS: tuple[str, ...] = ("joint", "option", "state", "v_lives", "v_win")


def _act(x: np.ndarray, kind: str | None) -> np.ndarray:
    if kind is None:
        return x
    if kind == "relu":
        return np.maximum(x, np.float32(0.0))
    if kind == "tanh":
        return np.tanh(x)
    if kind == "sigmoid":
        e = np.exp(-np.abs(x))
        one = np.float32(1.0)
        return np.where(x >= 0, one / (one + e), e / (one + e)).astype(np.float32)
    raise ValueError(f"unknown activation {kind!r}")


@dataclass(frozen=True, slots=True, eq=False)
class Dense:
    """One affine layer: ``x @ w + b`` with ``w`` float32[in, out] and ``b`` float32[out]."""

    w: np.ndarray
    b: np.ndarray

    def __post_init__(self) -> None:
        w = np.ascontiguousarray(np.asarray(self.w, dtype=np.float32))
        b = np.ascontiguousarray(np.asarray(self.b, dtype=np.float32).reshape(-1))
        if w.ndim != 2:
            raise ValueError(f"Dense weight must be 2-D [in, out], got shape {w.shape}")
        if b.shape != (w.shape[1],):
            raise ValueError(f"Dense bias shape {b.shape} does not match weight out dim {w.shape[1]}")
        if not (np.isfinite(w).all() and np.isfinite(b).all()):
            raise ValueError("Dense weights must be finite")
        w.setflags(write=False)
        b.setflags(write=False)
        object.__setattr__(self, "w", w)
        object.__setattr__(self, "b", b)

    @property
    def in_dim(self) -> int:
        return int(self.w.shape[0])

    @property
    def out_dim(self) -> int:
        return int(self.w.shape[1])

    def __call__(self, x: np.ndarray) -> np.ndarray:
        return (x @ self.w + self.b).astype(np.float32, copy=False)


@dataclass(frozen=True, slots=True, eq=False)
class MLP:
    """``layers`` applied in order, ``act`` between them, ``out_act`` (None | sigmoid | tanh) after the last."""

    layers: tuple[Dense, ...]
    act: str = "relu"
    out_act: str | None = None

    def __post_init__(self) -> None:
        layers = tuple(self.layers)
        if not layers:
            raise ValueError("an MLP needs at least one layer")
        if self.act not in ACTS:
            raise ValueError(f"unknown hidden activation {self.act!r} (one of {ACTS})")
        if self.out_act not in OUT_ACTS:
            raise ValueError(f"unknown output activation {self.out_act!r} (one of {OUT_ACTS})")
        for i in range(1, len(layers)):
            if layers[i].in_dim != layers[i - 1].out_dim:
                raise ValueError(f"layer {i} expects {layers[i].in_dim} inputs, layer {i - 1} gives "
                                 f"{layers[i - 1].out_dim}")
        object.__setattr__(self, "layers", layers)

    @property
    def in_dim(self) -> int:
        return self.layers[0].in_dim

    @property
    def out_dim(self) -> int:
        return self.layers[-1].out_dim

    @property
    def n_params(self) -> int:
        return sum(int(l.w.size + l.b.size) for l in self.layers)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        h = np.asarray(x, dtype=np.float32)
        if h.ndim == 1:
            h = h[None, :]
        if h.ndim != 2 or h.shape[1] != self.in_dim:
            raise ValueError(f"MLP expects float32[n, {self.in_dim}], got shape {np.shape(x)}")
        last = len(self.layers) - 1
        for i, layer in enumerate(self.layers):
            h = layer(h)
            h = _act(h, self.act if i < last else self.out_act)
        return h.astype(np.float32, copy=False)


@dataclass(frozen=True, slots=True, eq=False)
class MLPScoreFn:
    """The ``ScoreFn`` protocol over a one-output MLP: ``score(features float32[n, k]) -> float32[n]``."""

    net: MLP
    model_hash: str

    def __post_init__(self) -> None:
        if self.net.out_dim != 1:
            raise ValueError(f"a score net has one output, got {self.net.out_dim}")

    def score(self, features: np.ndarray) -> np.ndarray:
        return self.net(features)[:, 0].astype(np.float32, copy=False)


@dataclass(frozen=True, slots=True, eq=False)
class NetBundle:
    """Several named MLPs of one hook (e.g. the margin policy of §4.5, kind ``margin_v1``); ``spec`` is the decoded
    ``__spec__`` JSON. The consumer (``NetPolicy``, ``train-value``) composes the nets."""

    kind: str
    spec: Mapping[str, Any]
    nets: Mapping[str, MLP]
    model_hash: str
    features: str = field(default="")

    def __getitem__(self, name: str) -> MLP:
        return self.nets[name]

    def __contains__(self, name: object) -> bool:
        return name in self.nets

    @property
    def n_params(self) -> int:
        return sum(n.n_params for n in self.nets.values())


# ------------------------------------------------------------------------------------------------------------------
# the spec array and the hashing rule
# ------------------------------------------------------------------------------------------------------------------

def encode_spec(spec: Mapping[str, Any]) -> np.ndarray:
    """The ``__spec__`` array: uint8 bytes of the canonical JSON (sorted keys, no whitespace, ASCII)."""
    raw = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return np.frombuffer(raw.encode("ascii"), dtype=np.uint8).copy()


def decode_spec(arr: np.ndarray) -> dict[str, Any]:
    a = np.asarray(arr)
    if a.dtype != np.uint8 or a.ndim != 1:
        raise ValueError(f"a {SPEC_KEY} array is uint8[n], got {a.dtype}{list(a.shape)}")
    data = json.loads(a.tobytes().decode("ascii"))
    if not isinstance(data, dict):
        raise ValueError(f"a {SPEC_KEY} is a JSON object")
    return data


def is_spec_key(name: str) -> bool:
    return name.endswith("/" + SPEC_KEY)


def array_bytes(name: str, arr: np.ndarray) -> bytes:
    """The hashed bytes of one array: the spec's uint8 bytes, float32 bytes for everything else."""
    a = np.asarray(arr)
    if is_spec_key(name):
        return np.ascontiguousarray(a, dtype=np.uint8).tobytes()
    return np.ascontiguousarray(a.astype(np.float32)).tobytes()


def weights_digest(arrays: Mapping[str, np.ndarray], names: Iterable[str] | None = None) -> bytes:
    """sha256 over ``names`` (default: every array) sorted: name bytes then :func:`array_bytes`."""
    h = hashlib.sha256()
    for name in sorted(arrays if names is None else names):
        h.update(name.encode("utf-8"))
        h.update(array_bytes(name, arrays[name]))
    return h.digest()


def hook_of(name: str) -> str:
    """The hook an npz key belongs to: ``<hook>/...`` or the legacy ``<hook>.w`` / ``<hook>.b``."""
    if "/" in name:
        return name.split("/", 1)[0]
    for suf in (".w", ".b"):
        if name.endswith(suf):
            return name[: -len(suf)]
    return name


# ------------------------------------------------------------------------------------------------------------------
# parsing the net keys of a weights file
# ------------------------------------------------------------------------------------------------------------------

def _check_margin_v1(hook: str, nets: Mapping[str, MLP]) -> None:
    if tuple(sorted(nets)) != MARGIN_V1_NETS:
        raise ValueError(f"{hook}: a margin_v1 bundle has nets {MARGIN_V1_NETS}, got {tuple(sorted(nets))}")
    s, o, j = nets["state"], nets["option"], nets["joint"]
    if j.in_dim != s.out_dim + o.out_dim:
        raise ValueError(f"{hook}: joint expects {j.in_dim} inputs, state + option give {s.out_dim + o.out_dim}")
    for head in ("v_win", "v_lives"):
        if nets[head].in_dim != s.out_dim:
            raise ValueError(f"{hook}: {head} expects {nets[head].in_dim} inputs, state gives {s.out_dim}")
    for one in ("joint", "v_win", "v_lives"):
        if nets[one].out_dim != 1:
            raise ValueError(f"{hook}: {one} has one output, got {nets[one].out_dim}")


def _parse_hook(hook: str, arrays: Mapping[str, np.ndarray], source: str) -> Any:
    keys = sorted(k for k in arrays if k.startswith(hook + "/"))
    spec_name = f"{hook}/{SPEC_KEY}"
    if spec_name not in arrays:
        raise ValueError(f"{source}: net arrays for hook {hook!r} without {spec_name!r}")
    spec = decode_spec(arrays[spec_name])
    kind = spec.get("kind")
    net_specs = spec.get("nets")
    if not isinstance(kind, str) or not kind:
        raise ValueError(f"{source}: {spec_name} needs a 'kind'")
    if not isinstance(net_specs, dict) or not net_specs:
        raise ValueError(f"{source}: {spec_name} needs a non-empty 'nets' object")
    features = spec.get("features", "")
    if not isinstance(features, str):
        raise ValueError(f"{source}: {spec_name} 'features' must be a string")
    used = {spec_name}
    nets: dict[str, MLP] = {}
    for net_name in sorted(net_specs):
        ns = net_specs[net_name]
        if not isinstance(net_name, str) or not net_name or "/" in net_name or net_name == SPEC_KEY:
            raise ValueError(f"{source}: bad net name {net_name!r} in {spec_name}")
        if not isinstance(ns, dict):
            raise ValueError(f"{source}: {spec_name} nets.{net_name} must be an object")
        layers = []
        i = 0
        while f"{hook}/{net_name}/l{i}.w" in arrays:
            wk, bk = f"{hook}/{net_name}/l{i}.w", f"{hook}/{net_name}/l{i}.b"
            if bk not in arrays:
                raise ValueError(f"{source}: {wk} without {bk}")
            try:
                layers.append(Dense(arrays[wk], arrays[bk]))
            except ValueError as e:
                raise ValueError(f"{source}: {wk}: {e}") from None
            used.update((wk, bk))
            i += 1
        if not layers:
            raise ValueError(f"{source}: net {hook}/{net_name} has no layers ({hook}/{net_name}/l0.w)")
        try:
            nets[net_name] = MLP(tuple(layers), act=ns.get("act", "relu"), out_act=ns.get("out_act"))
        except ValueError as e:
            raise ValueError(f"{source}: net {hook}/{net_name}: {e}") from None
    extra = [k for k in keys if k not in used]
    if extra:
        raise ValueError(f"{source}: arrays not accounted for by {spec_name}: {extra}")
    mh = weights_digest(arrays, keys).hex()[:16]
    if kind == "score":
        if len(nets) != 1:
            raise ValueError(f"{source}: a 'score' hook has exactly one net, got {sorted(nets)}")
        try:
            return MLPScoreFn(next(iter(nets.values())), model_hash=mh)
        except ValueError as e:
            raise ValueError(f"{source}: {hook}: {e}") from None
    if kind == "margin_v1":
        _check_margin_v1(hook, nets)
    return NetBundle(kind=kind, spec=spec, nets=dict(nets), model_hash=mh, features=features)


def net_fns_from_arrays(arrays: Mapping[str, np.ndarray], hooks: Iterable[str], source: str = "weights"
                        ) -> dict[str, Any]:
    """The net score functions of the ``/`` keys of ``arrays`` (one per hook; ``hooks`` = the known hook names).
    Legacy ``<hook>.w`` / ``<hook>.b`` keys are ignored here (``behaviour._fns_from_npz`` builds them); a hook with
    both forms is refused."""
    known = set(hooks)
    net_hooks = sorted({k.split("/", 1)[0] for k in arrays if "/" in k})
    out: dict[str, Any] = {}
    for hook in net_hooks:
        if hook not in known:
            raise ValueError(f"{source}: weights for unknown hook {hook!r}")
        if f"{hook}.w" in arrays or f"{hook}.b" in arrays:
            raise ValueError(f"{source}: hook {hook!r} has both linear ({hook}.w) and net ({hook}/...) weights")
        out[hook] = _parse_hook(hook, arrays, source)
    return out


__all__ = ["ACTS", "Dense", "MARGIN_V1_NETS", "MLP", "MLPScoreFn", "NetBundle", "OUT_ACTS", "SPEC_KEY",
           "array_bytes", "decode_spec", "encode_spec", "hook_of", "is_spec_key", "net_fns_from_arrays",
           "weights_digest"]
