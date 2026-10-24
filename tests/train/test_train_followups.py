"""Branch ``train-followups``: the training side of ``s2`` (``train/data.py load_dataset(features=)``, the self-play
shard meta).

* an ``s1`` shard loaded for an ``s2`` model is upgraded with ``features.upgrade_s1`` (the base rates by map, the
  ``p_rush3`` / cost tail), ``downgrade_s2`` of the rows is the shard's ``x`` byte for byte; without base rates, an
  unknown map or an unknown version it is refused, and an ``s2`` shard is refused for an ``s1`` model;
* without ``features`` the dataset is today's (s1, digest-equal to an explicit ``features="s1"``);
* a learner without ``optype.features`` still writes ``s1`` / F.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from bloonsim.decision.features import F, F2, G, downgrade_s2
from bloonsim.decision.options import MAX_OPTIONS as K
from bloonsim.train.data import load_dataset
from bloonsim.train.traj import TrajectoryWriter

RATES = {"park": [0.3, 0.2, 0.1, 0.1, 0.2, 0.1], "all": [1 / 6] * 6}


def _shard(root: Path, name: str, *, f: int, features: str | None, map_name: str = "park", rows: int = 5,
           seed: int = 0) -> Path:
    from numpy.random import PCG64, Generator

    g = Generator(PCG64(seed))
    meta = {"game": 0, "map": map_name, "side": 0, "policy": {"behaviour": "s", "hash": "h0", "policy": "net",
                                                              "model_hash": ""},
            "max_options": K, "F": f, "G": G, "temperature": 1.0, "epsilon": 0.0}
    if features is not None:
        meta["features"] = features
    w = TrajectoryWriter(root / name, meta)
    for t in range(rows):
        mask = np.zeros(K, bool)
        mask[:3] = True
        w.add(x=g.standard_normal(f).astype(np.float32), ox=np.zeros((K, G), np.float32), mask=mask, choice=1,
              logp=-1.0, prior_choice=0, refused=-1, tick=360 * t, round=1 + t, cash=100.0, lives_me=150,
              lives_opp=150)
    return w.close(1.0, end_tick=360 * rows, end_round=rows, lives_end=(150, 150))


def test_s1_shard_upgraded_for_an_s2_model(tmp_path):
    from bloonsim.train.traj import read_shard

    p1 = _shard(tmp_path / "a", "g0_s0.npz", f=F, features="s1")
    p0 = _shard(tmp_path / "a", "g1_s0.npz", f=F, features=None, map_name="the_rift", seed=1)  # pre-meta shard
    ds = load_dataset([tmp_path / "a"], features="s2", base_rates=RATES, p_rush3=0.25, cost_over_income=2.0)
    assert ds.games == 2 and ds.upgraded == 2 and ds.x.shape == (10, F2) and ds.x.dtype == np.float32
    by = {Path(s).name: b for s, b in zip(ds.shards, ds.bounds)}
    for path, rates in ((p1, RATES["park"]), (p0, RATES["all"])):
        a, b = by[path.name]
        x = read_shard(path).x
        assert downgrade_s2(ds.x[a:b]).tobytes() == np.asarray(x, np.float32).tobytes()
        want = np.asarray([*rates, 0.25, 0.5], np.float32)
        assert np.array_equal(ds.x[a:b, F:], np.repeat(want[None, :], b - a, axis=0))
    # a flat base-rate list serves every map
    flat = load_dataset([tmp_path / "a"], features="s2", base_rates=RATES["all"])
    assert flat.upgraded == 2 and np.allclose(flat.x[:, F:F + 6], 1 / 6) and np.all(flat.x[:, F + 6:] == 0.0)


def test_upgrade_refusals(tmp_path):
    _shard(tmp_path / "a", "g0_s0.npz", f=F, features="s1")
    with pytest.raises(ValueError, match="pass base_rates"):
        load_dataset([tmp_path / "a"], features="s2")
    with pytest.raises(ValueError, match="no base rates for map 'park'"):
        load_dataset([tmp_path / "a"], features="s2", base_rates={"offside": RATES["all"]})
    with pytest.raises(ValueError, match="features 's3'"):
        load_dataset([tmp_path / "a"], features="s3")
    _shard(tmp_path / "b", "g0_s0.npz", f=F2, features="s2")
    with pytest.raises(ValueError, match="holds s2 features and the model reads s1"):
        load_dataset([tmp_path / "b"])
    ds = load_dataset([tmp_path / "b"], features="s2")  # an s2 shard as is
    assert ds.games == 1 and ds.upgraded == 0 and ds.x.shape == (5, F2)


def test_s1_default_unchanged(tmp_path):
    _shard(tmp_path / "a", "g0_s0.npz", f=F, features="s1")
    _shard(tmp_path / "a", "g1_s0.npz", f=F, features=None, seed=2)
    a, b = load_dataset([tmp_path / "a"]), load_dataset([tmp_path / "a"], features="s1")
    assert a.digest() == b.digest() and a.x.shape == (10, F) and a.upgraded == 0
    assert load_dataset([tmp_path / "a"], f=F - 1).skipped == {"shape": 2}  # sizes still filtered


@pytest.mark.needs_game_data
def test_learner_without_optype_features_writes_s1(gd, tmp_path):
    from bloonsim.match.pool import PlayerSpec
    from bloonsim.train import selfplay

    params = {"behaviour": "default", "shard": str(tmp_path / "g0_s0.npz"), "temperature": 0.0, "epsilon": 0.0,
              "side": 0, "map": "park"}
    rec = selfplay.player(PlayerSpec(factory=selfplay.FACTORY, params=tuple(sorted(params.items()))), gd)
    assert rec.writer.meta["features"] == "s1" and rec.writer.meta["F"] == F
