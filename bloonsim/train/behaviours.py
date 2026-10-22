"""Writing new behaviour files (branch ``train-infer``; G4 plan §3.2, §4.2; ``docs/training/INFERENCE.md``).

    write_behaviour("c1", overrides={"counter.table": "v1", "counter.seed_fixes": True}, arrays=arrays,
                    doc="stage-2 candidate: ...")
    # -> decision/behaviours/c1.json (+ c1.npz), loaded back through load_behaviour; returns the .json path

The new file is the base behaviour's data (default ``default``) with the dotted ``overrides`` set (new keys are
allowed: every new parameter is read with ``behaviour.get(key, <today's value>)``), ``name``, ``version`` and ``doc``.
Weights: ``arrays=None`` keeps the base's ``.npz`` arrays (``inherit_weights``); given arrays replace the base's
per hook (a hook in ``arrays`` drops every base array of that hook) and are normalised (float32, the ``__spec__``
arrays uint8) and written with deterministic bytes (``torchio.npz_bytes``). The result is validated in memory first
(the tolerance-from-round-22 rule, finite scalars, the weights' hooks and shapes: nothing is written when it fails)
and then loaded through ``load_behaviour`` from disk; its hash must equal the in-memory one.

Refusals (``ValueError`` / ``FileExistsError``): the name ``default`` or any path resolving to
``decision/behaviours/default.json`` (champion 0, never edited: §4.2); a name that is not ``[A-Za-z0-9_-]+``; an
existing file without ``overwrite=True``; an override of ``name`` / ``version`` (use the arguments), of a block by a
scalar or of a scalar by a block; a non-JSON or non-finite value; weights for an unknown hook or of a bad shape.
No torch here.
"""

from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from bloonsim.decision import behaviour as _bh
from bloonsim.decision.behaviour import BEHAVIOURS_DIR, DOC_KEYS, load_behaviour, resolve_path
from bloonsim.decision.nets import hook_of
from bloonsim.train.torchio import normalise_arrays, npz_bytes

NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]*$")
#: behaviour names write_behaviour never writes
PROTECTED: frozenset[str] = frozenset({"default"})


def _jsonable(v: Any, key: str) -> Any:
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, (tuple, list)):
        return [_jsonable(x, key) for x in v]
    if isinstance(v, Mapping):
        return {str(k): _jsonable(x, f"{key}.{k}") for k, x in v.items()}
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError(f"override {key}: {v} is not finite")
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    raise ValueError(f"override {key}: {type(v).__name__} is not a JSON value")


def _apply_override(data: dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    if not key or any(not p for p in parts):
        raise ValueError(f"bad override key {key!r}")
    if parts[0] in ("name", "version"):
        raise ValueError(f"override {key!r}: set the name / version with the write_behaviour arguments")
    cur = data
    for i, p in enumerate(parts[:-1]):
        nxt = cur.get(p)
        if nxt is None:
            nxt = cur[p] = {}
        elif not isinstance(nxt, dict):
            raise ValueError(f"override {key!r}: {'.'.join(parts[:i + 1])} is a scalar, not a block")
        cur = nxt
    old = cur.get(parts[-1])
    new = _jsonable(value, key)
    if isinstance(old, dict) and not isinstance(new, dict):
        raise ValueError(f"override {key!r} would replace the block {key} by a scalar")
    if old is not None and not isinstance(old, dict) and isinstance(new, dict):
        raise ValueError(f"override {key!r} would replace the scalar {key} by a block")
    cur[parts[-1]] = new


def _base_arrays(base: str | Path) -> dict[str, np.ndarray]:
    npz = resolve_path(base).with_suffix(".npz")
    if not npz.exists():
        return {}
    with np.load(npz, allow_pickle=False) as z:
        return {str(k): np.asarray(z[k]) for k in z.files}


def write_behaviour(name: str, *, base: str | Path = "default", overrides: Mapping[str, Any],
                    arrays: Mapping[str, np.ndarray] | None = None, doc: str, version: int | None = None,
                    out_dir: str | Path | None = None, overwrite: bool = False,
                    inherit_weights: bool = True) -> Path:
    """Write ``<out_dir>/<name>.json`` (+ ``<name>.npz`` when there are weights; default ``out_dir`` =
    ``decision/behaviours``) from ``base`` with ``overrides`` and return the ``.json`` path (module docstring)."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ValueError(f"bad behaviour name {name!r} ([A-Za-z0-9_-]+)")
    if name in PROTECTED:
        raise ValueError(f"write_behaviour never writes {name!r} (champion 0's file is never edited)")
    if not isinstance(doc, str) or not doc.strip():
        raise ValueError("write_behaviour needs a doc string")
    out = Path(out_dir) if out_dir is not None else BEHAVIOURS_DIR
    json_path = out / f"{name}.json"
    npz_path = json_path.with_suffix(".npz")
    for prot in PROTECTED:
        if json_path.resolve() == (BEHAVIOURS_DIR / f"{prot}.json").resolve():
            raise ValueError(f"write_behaviour never writes {json_path}")
    if not overwrite and (json_path.exists() or npz_path.exists()):
        raise FileExistsError(f"{json_path} (or its .npz) exists; pass overwrite=True")

    b0 = load_behaviour(base)
    data: dict[str, Any] = json.loads(json.dumps(dict(b0.data)))
    for k in DOC_KEYS:
        data.pop(k, None)
    data["name"] = name
    data["version"] = int(b0.version if version is None else version)
    data["doc"] = doc
    data["note"] = f"written by bloonsim.train.behaviours.write_behaviour from {b0.name} ({b0.hash[:16]})"
    for k in sorted(overrides):
        _apply_override(data, k, overrides[k])

    weights_in: dict[str, np.ndarray] = _base_arrays(base) if (inherit_weights and arrays is None) else {}
    if arrays is not None:
        new = normalise_arrays(arrays)
        new_hooks = {hook_of(k) for k in new}
        if inherit_weights:
            weights_in = {k: v for k, v in _base_arrays(base).items() if hook_of(k) not in new_hooks}
        weights_in.update(new)
    final = normalise_arrays(weights_in) if weights_in else {}
    blob = npz_bytes(final) if final else b""

    # validate in memory: nothing is written when the behaviour would not load
    fns, weights = _bh._fns_from_npz(io.BytesIO(blob)) if blob else ({}, b"")
    built = _bh._build(name, data, fns, weights, _bh.line_hashes())

    out.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, indent=1, ensure_ascii=True, allow_nan=False) + "\n", encoding="utf-8")
    if blob:
        npz_path.write_bytes(blob)
    elif npz_path.exists():
        npz_path.unlink()  # overwrite=True without weights: a stale weights file would be loaded with the new json
    _bh._LOADED.pop(str(json_path.resolve()), None)
    loaded = load_behaviour(json_path)
    if loaded.hash != built.hash:
        raise RuntimeError(f"{json_path}: the loaded hash {loaded.hash} differs from the written {built.hash}")
    return json_path


__all__ = ["NAME_RE", "PROTECTED", "write_behaviour"]
