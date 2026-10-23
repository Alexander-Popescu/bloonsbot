"""Self-play trajectory shards (branch ``train-macro``; G4 plan §4.4): one ``.npz`` per learner side per game.

    w = TrajectoryWriter(path, meta)          # attached to a decision player as ``margin_sink``
    w.add(x=..., ox=..., mask=..., choice=..., logp=..., prior_choice=..., refused=..., tick=..., round=...,
          cash=..., lives_me=..., lives_opp=...)   # by the margin arbiter, one row per boundary with >= 2 options
    w.close(outcome, end_tick=..., end_round=..., lives_end=(a, b))
    sh = read_shard(path); sh.x, sh.mask, sh.meta, ...

Arrays: ``x`` float32[T, F], ``ox`` float32[T, K, G], ``mask`` bool[T, K], ``choice`` int16[T], ``logp`` float32[T],
``prior_choice`` int16[T], ``refused`` int16[T] (-1 = none), ``tick`` int32[T], ``round`` int16[T], ``cash``
float32[T], ``lives_me`` / ``lives_opp`` int16[T], ``outcome`` float32[] (+1 / 0 / -1 from the shard's side),
``end_tick`` int32[], ``end_round`` int16[], ``lives_end`` int16[2], ``meta`` uint8 (canonical JSON).

**Bytes are reproducible**: the zip is written here with fixed entry timestamps and sorted entry names (numpy's
``savez_compressed`` stamps the wall clock into every entry), so the same game gives the same file in any process.
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

import numpy as np

#: the row arrays and their dtypes (in the order of the shard)
ROW_DTYPES: dict[str, Any] = {"x": np.float32, "ox": np.float32, "mask": np.bool_, "choice": np.int16,
                              "logp": np.float32, "prior_choice": np.int16, "refused": np.int16, "tick": np.int32,
                              "round": np.int16, "cash": np.float32, "lives_me": np.int16, "lives_opp": np.int16}
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


def canonical(meta: Mapping[str, Any]) -> bytes:
    return json.dumps(meta, sort_keys=True, separators=(",", ":"), default=str).encode()


def save_npz(path: str | Path, arrays: Mapping[str, np.ndarray]) -> Path:
    """``np.savez_compressed`` with reproducible bytes (fixed timestamps, sorted names); ``np.load`` reads it."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(arrays):
            b = io.BytesIO()
            np.lib.format.write_array(b, np.asanyarray(arrays[name]), allow_pickle=False)
            info = zipfile.ZipInfo(f"{name}.npy", date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            zf.writestr(info, b.getvalue())
    p.write_bytes(buf.getvalue())
    return p


class TrajectoryWriter:
    """Collects a learner side's boundary rows (the margin arbiter's ``margin_sink``) and writes the shard."""

    def __init__(self, path: str | Path, meta: Mapping[str, Any]) -> None:
        self.path = Path(path)
        self.meta = dict(meta)
        self.rows: dict[str, list[Any]] = {k: [] for k in ROW_DTYPES}
        self.closed = False

    def __len__(self) -> int:
        return len(self.rows["tick"])

    def add(self, **row: Any) -> None:
        if self.closed:
            raise RuntimeError("TrajectoryWriter.add after close")
        missing = set(ROW_DTYPES) - set(row)
        if missing:
            raise KeyError(f"trajectory row without {sorted(missing)}")
        for k in ROW_DTYPES:
            self.rows[k].append(np.asarray(row[k], dtype=ROW_DTYPES[k]))

    def arrays(self, outcome: float, *, end_tick: int, end_round: int, lives_end: tuple[int, int]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        meta = self.meta
        k = int(meta.get("max_options", 10))
        f = int(meta.get("F", 0))
        g = int(meta.get("G", 0))
        empty = {"x": (0, f), "ox": (0, k, g), "mask": (0, k)}
        for name, dt in ROW_DTYPES.items():
            rows = self.rows[name]
            out[name] = np.stack(rows).astype(dt) if rows else np.zeros(empty.get(name, (0,)), dtype=dt)
        out["outcome"] = np.asarray(float(outcome), dtype=np.float32)
        out["end_tick"] = np.asarray(int(end_tick), dtype=np.int32)
        out["end_round"] = np.asarray(int(end_round), dtype=np.int16)
        out["lives_end"] = np.asarray([int(lives_end[0]), int(lives_end[1])], dtype=np.int16)
        out["meta"] = np.frombuffer(canonical(meta), dtype=np.uint8)
        return out

    def close(self, outcome: float, *, end_tick: int, end_round: int, lives_end: tuple[int, int]) -> Path:
        """Write the shard (``outcome`` from this side: +1 win, 0 draw, -1 loss) and return its path."""
        arrays = self.arrays(outcome, end_tick=end_tick, end_round=end_round, lives_end=lives_end)
        self.closed = True
        return save_npz(self.path, arrays)


@dataclass
class Shard:
    path: Path
    meta: dict[str, Any]
    arrays: dict[str, np.ndarray] = field(repr=False)

    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__["arrays"][name]
        except KeyError:
            raise AttributeError(name) from None

    def __len__(self) -> int:
        return int(self.arrays["tick"].shape[0])


def read_shard(path: str | Path) -> Shard:
    p = Path(path)
    with np.load(p, allow_pickle=False) as z:
        arrays = {k: np.array(z[k]) for k in z.files}
    meta = json.loads(bytes(arrays.pop("meta")).decode())
    return Shard(path=p, meta=meta, arrays=arrays)


def iter_shards(directory: str | Path) -> Iterator[Shard]:
    """Every shard under ``directory`` in sorted path order."""
    for p in sorted(Path(directory).rglob("*.npz")):
        yield read_shard(p)


__all__ = ["ROW_DTYPES", "Shard", "TrajectoryWriter", "canonical", "iter_shards", "read_shard", "save_npz"]
