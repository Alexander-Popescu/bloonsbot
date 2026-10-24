"""Training targets from self-play shards (branch ``train-value``; G4 plan §3.8 "Targets and update", §4.4;
``docs/training/VALUE.md``). Numpy only (the PPO update in :mod:`.ppo` converts to torch).

    ds = load_dataset([run / "g0" / "shards"], policy_hash=b.hash)   # learner transitions of one policy
    adv, ret = gae(values, z, lam=0.95, gamma=1.0)                    # one game: values float[T], z = outcome
    y = lives60_targets(tick, lives_me, lives_end)                    # lives lost in the next 60 s / 150

**What is trained on.** Every shard is one learner side of one game (``past:`` opponents write none); a shard
counts when its ``meta.policy.hash`` equals ``policy_hash`` (the generation's behaviour: the hash of the margin
behaviour the learner played, ``selfplay.player``), its ``F`` / ``G`` / ``max_options`` match and it has rows. Rows:
the boundaries with >= 2 valid options (the arbiter's sink). The option a gate refused at that boundary
(``refused`` >= 0) is masked out (``effective_mask``): the choice was made among the others.

**Targets.** Reward: the terminal outcome ``z`` in {+1, 0, -1} from the shard's side (the harness's lives
adjudication at the limit), on the last transition; ``gamma`` 1 over boundaries. Advantages: GAE(``lam``) on the
value ``2 p_win - 1`` of the current model (:func:`gae`; the value after the last boundary is 0, the reward ``z``
arrives there). The win head's target is ``(z + 1) / 2`` (BCE), the lives head's target ``(lives_me[t] -
lives_me[j]) / 150`` with ``j`` the first boundary with ``tick >= tick[t] + 3600`` (else the side's lives at the end:
``lives_end[side]``), clipped at 0. The behaviour policy of every row (for the PPO ratio) is the sampler's mixture:
``temperature`` and ``epsilon`` from the shard's meta.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np

#: ticks of the lives head's horizon (60 s)
LIVES_HORIZON = 3600
LIVES_SCALE = 150.0


def gae(values: np.ndarray, z: float, *, lam: float = 0.95, gamma: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Advantages and returns of one game: ``delta_t = r_t + gamma V_{t+1} - V_t`` (``r`` 0 except ``z`` at the
    last row, ``V_T = 0``), ``A_t = sum_k (gamma lam)^k delta_{t+k}``, return = ``A + V``. float64 inside, float32
    out."""
    v = np.asarray(values, dtype=np.float64).reshape(-1)
    t = v.shape[0]
    adv = np.zeros(t, dtype=np.float64)
    last = 0.0
    for i in range(t - 1, -1, -1):
        nxt = v[i + 1] if i + 1 < t else 0.0
        r = float(z) if i == t - 1 else 0.0
        delta = r + gamma * nxt - v[i]
        last = delta + gamma * lam * last
        adv[i] = last
    return adv.astype(np.float32), (adv + v).astype(np.float32)


def lives60_targets(tick: np.ndarray, lives_me: np.ndarray, lives_end: int, *,
                    horizon: int = LIVES_HORIZON) -> np.ndarray:
    """``(lives_me[t] - lives_me[j]) / 150`` with ``j`` the first row at ``tick >= tick[t] + horizon`` (else
    ``lives_end``), clipped at 0; float32[T]."""
    tk = np.asarray(tick, dtype=np.int64).reshape(-1)
    lv = np.asarray(lives_me, dtype=np.float64).reshape(-1)
    out = np.zeros(tk.shape[0], dtype=np.float64)
    for i in range(tk.shape[0]):
        j = int(np.searchsorted(tk, tk[i] + horizon, side="left"))
        later = lv[j] if j < tk.shape[0] else float(lives_end)
        out[i] = max(0.0, lv[i] - later) / LIVES_SCALE
    return out.astype(np.float32)


def effective_mask(mask: np.ndarray, refused: np.ndarray) -> np.ndarray:
    """``mask`` with each row's refused option (``refused`` >= 0) off; a row left without a valid option keeps
    option 0 (``line_eco``, the arbiter's fallback)."""
    m = np.array(mask, dtype=bool, copy=True)
    r = np.asarray(refused, dtype=np.int64).reshape(-1)
    for i in np.flatnonzero(r >= 0):
        if r[i] < m.shape[1]:
            m[i, r[i]] = False
        if not m[i].any():
            m[i, 0] = True
    return m


@dataclass
class Dataset:
    """Concatenated learner transitions (row order: shards in sorted path order, rows in game order).
    ``game``: the shard index of each row; ``bounds``: ``(start, end)`` row range of each shard."""

    x: np.ndarray
    ox: np.ndarray
    mask: np.ndarray
    choice: np.ndarray
    logp: np.ndarray
    z: np.ndarray            # the row's game outcome (+1 / 0 / -1)
    win: np.ndarray          # (z + 1) / 2
    lives60: np.ndarray
    temperature: np.ndarray
    epsilon: np.ndarray
    game: np.ndarray
    bounds: list[tuple[int, int]] = field(default_factory=list)
    shards: list[str] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    #: [train-followups] shards upgraded from s1 to s2 (``load_dataset(features="s2")``)
    upgraded: int = 0

    def __len__(self) -> int:
        return int(self.choice.shape[0])

    @property
    def games(self) -> int:
        return len(self.bounds)

    def digest(self) -> str:
        """sha16 of every array's bytes (the training input's identity)."""
        h = hashlib.sha256()
        for name in ("x", "ox", "mask", "choice", "logp", "z", "lives60", "temperature", "epsilon", "game"):
            a = np.ascontiguousarray(getattr(self, name))
            h.update(name.encode())
            h.update(str(a.dtype).encode() + str(a.shape).encode())
            h.update(a.tobytes())
        return h.hexdigest()[:16]

    def advantages(self, values: np.ndarray, *, lam: float = 0.95, gamma: float = 1.0
                   ) -> tuple[np.ndarray, np.ndarray]:
        """GAE per game over ``values`` (float[N], aligned with the rows)."""
        adv = np.zeros(len(self), dtype=np.float32)
        ret = np.zeros(len(self), dtype=np.float32)
        v = np.asarray(values, dtype=np.float32).reshape(-1)
        for (a, b) in self.bounds:
            if b > a:
                adv[a:b], ret[a:b] = gae(v[a:b], float(self.z[a]), lam=lam, gamma=gamma)
        return adv, ret


def _shard_paths(sources: Iterable[str | Path]) -> list[Path]:
    out: list[Path] = []
    for s in sources:
        p = Path(s)
        if p.is_dir():
            out.extend(sorted(p.rglob("*.npz")))
        elif p.suffix == ".npz" and p.exists():
            out.append(p)
    return sorted(set(out))


def empty_dataset(f: int, g: int, k: int) -> Dataset:
    z32 = np.zeros(0, dtype=np.float32)
    return Dataset(x=np.zeros((0, f), np.float32), ox=np.zeros((0, k, g), np.float32), mask=np.zeros((0, k), bool),
                   choice=np.zeros(0, np.int64), logp=z32, z=z32, win=z32, lives60=z32, temperature=z32,
                   epsilon=z32, game=np.zeros(0, np.int32))


def _s1_tail(base_rates: Any, map_name: str) -> Sequence[float]:
    """The base rates an ``s1`` row of ``map_name`` is upgraded with: a sequence (every map), or a mapping by map
    with an optional ``"all"`` entry (the type-prior hook spec's ``base_rates_by_map`` / ``base_rates``)."""
    if isinstance(base_rates, Mapping):
        r = base_rates.get(map_name, base_rates.get("all"))
        if r is None:
            raise ValueError(f"load_dataset: no base rates for map {map_name!r} (have {sorted(base_rates)})")
        return r
    return base_rates


def load_dataset(sources: Sequence[str | Path], *, policy_hash: str | None = None, maps: Sequence[str] | None = None,
                 f: int | None = None, g: int | None = None, k: int | None = None, features: str | None = None,
                 base_rates: Any = None, p_rush3: float = 0.0, cost_over_income: float = 0.0) -> Dataset:
    """The learner transitions of the shards under ``sources`` (directories searched recursively, or shard
    paths), filtered by ``policy_hash`` (None = every shard) and ``maps`` (None = every map). ``f`` / ``g`` / ``k``
    default to ``features.F`` / ``features.G`` / ``options.MAX_OPTIONS``; shards of other sizes are skipped and
    counted (``skipped``).

    [train-followups] ``features``: the state features the model reads, ``"s1"`` (None: the default) or ``"s2"``
    (``f`` then defaults to ``features.F2``). A shard's own version is its ``meta.features`` (``"s1"`` when absent).
    An ``s1`` shard for an ``s2`` model is upgraded row by row with ``features.upgrade_s1(x, base_rates, p_rush3,
    cost_over_income)`` (``base_rates``: 6 floats in the type posterior's ``TYPES`` order, or a mapping by map with an optional
    ``"all"``; required then) and counted in ``upgraded``; an ``s2`` shard for an ``s1`` model is refused (the
    type tail would be dropped silently: train on ``s2`` or re-play)."""
    from bloonsim.decision.features import F, F2, FEATURES_VERSION, FEATURES_VERSION_S2, G, upgrade_s1
    from bloonsim.decision.options import MAX_OPTIONS
    from bloonsim.train.traj import read_shard

    want = FEATURES_VERSION if features is None else str(features)
    if want not in (FEATURES_VERSION, FEATURES_VERSION_S2):
        raise ValueError(f"load_dataset: features {want!r} (one of {FEATURES_VERSION!r}, {FEATURES_VERSION_S2!r})")
    if f is None:
        f = F2 if want == FEATURES_VERSION_S2 else F
    f = int(f)
    g = G if g is None else int(g)
    k = MAX_OPTIONS if k is None else int(k)
    cols: dict[str, list[np.ndarray]] = {n: [] for n in ("x", "ox", "mask", "choice", "logp", "z", "lives60",
                                                         "temperature", "epsilon", "game")}
    bounds: list[tuple[int, int]] = []
    shards: list[str] = []
    mp: list[str] = []
    skipped: dict[str, int] = {}
    n = 0
    upgraded = 0

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for path in _shard_paths(sources):
        sh = read_shard(path)
        meta = sh.meta
        if policy_hash is not None and str((meta.get("policy") or {}).get("hash", "")) != str(policy_hash):
            skip("policy")
            continue
        if maps is not None and str(meta.get("map")) not in set(maps):
            skip("map")
            continue
        t = len(sh)
        if t == 0:
            skip("empty")
            continue
        sv = str(meta.get("features", FEATURES_VERSION))
        x = np.asarray(sh.x, np.float32)
        if sv == FEATURES_VERSION_S2 and want == FEATURES_VERSION:
            raise ValueError(f"load_dataset: shard {path} holds s2 features and the model reads s1 (an s2 shard "
                             "is never downgraded for training)")
        if sv == FEATURES_VERSION and want == FEATURES_VERSION_S2 and x.shape[1] == F:
            if base_rates is None:
                raise ValueError(f"load_dataset: shard {path} holds s1 features and the model reads s2: pass "
                                 "base_rates to upgrade it (features.upgrade_s1)")
            x = upgrade_s1(x, _s1_tail(base_rates, str(meta.get("map"))), p_rush3, cost_over_income)
            up = True
        else:
            up = False
        if x.shape[1] != f or sh.ox.shape[1:] != (k, g):
            skip("shape")
            continue
        upgraded += int(up)
        side = int(meta.get("side", 0))
        z = float(sh.outcome)
        lives_end = int(np.asarray(sh.lives_end).reshape(-1)[side])
        gi = len(bounds)
        cols["x"].append(x)
        cols["ox"].append(np.asarray(sh.ox, np.float32))
        cols["mask"].append(effective_mask(sh.mask, sh.refused))
        cols["choice"].append(np.asarray(sh.choice, np.int64))
        cols["logp"].append(np.asarray(sh.logp, np.float32))
        cols["z"].append(np.full(t, z, np.float32))
        cols["lives60"].append(lives60_targets(sh.tick, sh.lives_me, lives_end))
        cols["temperature"].append(np.full(t, float(meta.get("temperature", 1.0)), np.float32))
        cols["epsilon"].append(np.full(t, float(meta.get("epsilon", 0.0)), np.float32))
        cols["game"].append(np.full(t, gi, np.int32))
        bounds.append((n, n + t))
        shards.append(str(path))
        mp.append(str(meta.get("map")))
        n += t
    if not bounds:
        ds = empty_dataset(f, g, k)
        ds.skipped = skipped
        return ds
    cat = {name: np.concatenate(v) for name, v in cols.items()}
    return Dataset(x=cat["x"], ox=cat["ox"], mask=cat["mask"], choice=cat["choice"], logp=cat["logp"], z=cat["z"],
                   win=((cat["z"] + 1.0) / 2.0).astype(np.float32), lives60=cat["lives60"],
                   temperature=cat["temperature"], epsilon=cat["epsilon"], game=cat["game"], bounds=bounds,
                   shards=shards, maps=mp, skipped=skipped, upgraded=upgraded)


def shard_digest(sources: Sequence[str | Path]) -> str:
    """sha16 over the shards' names and bytes (sorted): the self-play output's identity."""
    h = hashlib.sha256()
    for p in _shard_paths(sources):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


__all__ = ["Dataset", "LIVES_HORIZON", "effective_mask", "empty_dataset", "gae", "lives60_targets", "load_dataset",
           "shard_digest"]
_ = Any
