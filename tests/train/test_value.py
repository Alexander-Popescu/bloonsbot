"""The strategic value and margin policy trainer (branch ``train-value``; G4 plan §3.8 tests): data targets (GAE,
lives60) hand-computed on a synthetic shard set, one PPO epoch lowers the loss, two fits with threads=1 export
identical npz bytes, ``NetPolicy`` (numpy) == ``MarginNet`` (torch) within 1e-5, masked options never chosen, a
behaviour with the bundle loads and ``margin_policy()`` returns ``NetPolicy``, and the loop end to end (twice
equal)."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from bloonsim.decision.features import F, G
from bloonsim.decision.options import MAX_OPTIONS as K
from bloonsim.train.data import effective_mask, gae, lives60_targets, load_dataset
from bloonsim.train.traj import TrajectoryWriter

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------------------------------------------------------
# a synthetic shard set (hand-built arrays)
# ------------------------------------------------------------------------------------------------------------------

def _meta(game: int, side: int, map_name: str = "park", policy_hash: str = "h0", t: float = 1.0, e: float = 0.05):
    return {"game": game, "map": map_name, "side": side, "policy": {"behaviour": "s", "hash": policy_hash,
                                                                    "policy": "priority", "model_hash": ""},
            "max_options": K, "F": F, "G": G, "temperature": t, "epsilon": e}


def synthetic_shards(root: Path, *, games: int = 6, rows: int = 16, seed: int = 0, policy_hash: str = "h0",
                     map_name: str = "park") -> list[Path]:
    """``games`` shards of ``rows`` boundaries: the outcome is +1 when option 2 (``bank``-like column) is chosen
    more than option 0 (a learnable signal), the lives fall by 5 every 3 boundaries."""
    from numpy.random import PCG64, Generator

    g = Generator(PCG64(seed))
    out = []
    for i in range(games):
        w = TrajectoryWriter(root / f"g{i:05d}_s{i % 2}.npz", _meta(i, i % 2, map_name, policy_hash))
        lives = 150
        n_bank = 0
        for t in range(rows):
            x = g.standard_normal(F).astype(np.float32) * 0.5
            ox = np.zeros((K, G), np.float32)
            nv = 3 + (t % 4)
            for k in range(nv):
                ox[k, min(k, 5)] = 1.0
                ox[k, 6:] = g.standard_normal(G - 6).astype(np.float32) * 0.1
            mask = np.zeros(K, bool)
            mask[:nv] = True
            choice = int(g.integers(0, nv))
            n_bank += 1 if choice == 2 else -1 if choice == 0 else 0
            if t % 3 == 2:
                lives -= 5
            w.add(x=x, ox=ox, mask=mask, choice=choice, logp=float(-np.log(nv)), prior_choice=0,
                  refused=(1 if t == 5 else -1), tick=360 * t, round=1 + t // 4, cash=100.0 * t, lives_me=lives,
                  lives_opp=150)
        z = 1.0 if n_bank > 0 else -1.0 if n_bank < 0 else 0.0
        lv = [150, 150]
        lv[i % 2] = lives - 3
        out.append(w.close(z, end_tick=360 * rows + 60, end_round=1 + rows // 4, lives_end=tuple(lv)))
    return out


@pytest.fixture(scope="module")
def shard_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("value_shards")
    synthetic_shards(d)
    synthetic_shards(d / "other", games=2, policy_hash="other")
    return d


# ------------------------------------------------------------------------------------------------------------------
# targets (no torch)
# ------------------------------------------------------------------------------------------------------------------

def test_gae_hand_computed():
    adv, ret = gae(np.array([0.1, -0.2, 0.3]), 1.0, lam=0.95, gamma=1.0)
    # t2: 1 - 0.3 = 0.7; t1: 0.3 + 0.2 + 0.95 x 0.7 = 1.165; t0: -0.2 - 0.1 + 0.95 x 1.165 = 0.80675
    assert np.allclose(adv, [0.80675, 1.165, 0.7], atol=1e-6)
    assert np.allclose(ret, [0.90675, 0.965, 1.0], atol=1e-6)
    adv0, ret0 = gae(np.zeros(4), -1.0, lam=0.95)
    assert np.allclose(adv0, [-0.95 ** 3, -0.95 ** 2, -0.95, -1.0]) and np.allclose(ret0, adv0)
    a1, _ = gae(np.array([0.5]), 0.0)
    assert np.allclose(a1, [-0.5])


def test_lives60_hand_computed():
    y = lives60_targets(np.array([0, 1800, 3600, 7200]), np.array([150, 140, 120, 100]), 90)
    assert np.allclose(y, [30 / 150, 40 / 150, 20 / 150, 10 / 150], atol=1e-7)
    assert y.dtype == np.float32
    assert lives60_targets(np.array([0]), np.array([10]), 20)[0] == 0.0  # clipped at 0


def test_effective_mask():
    m = np.array([[True, True, True], [True, False, False], [True, True, False]])
    e = effective_mask(m, np.array([1, 0, -1]))
    assert e.tolist() == [[True, False, True], [True, False, False], [True, True, False]]


def test_dataset_filters_and_targets(shard_dir):
    ds = load_dataset([shard_dir], policy_hash="h0")
    assert ds.games == 6 and len(ds) == 96 and ds.skipped == {"policy": 2}
    assert ds.x.shape == (96, F) and ds.ox.shape == (96, K, G) and ds.mask.shape == (96, K)
    assert set(np.unique(ds.win).tolist()) <= {0.0, 0.5, 1.0}
    assert np.allclose(ds.win, (ds.z + 1) / 2)
    a, b = ds.bounds[0]
    assert (a, b) == (0, 16) and not ds.mask[5, 1]  # the refused option is off the mask
    # lives60 of the first shard: boundaries every 360 ticks, a 3600-tick horizon = 10 rows ahead
    from bloonsim.train.traj import read_shard

    sh = read_shard(ds.shards[0])
    want = lives60_targets(sh.tick, sh.lives_me, int(sh.lives_end[int(sh.meta["side"])]))
    assert np.array_equal(ds.lives60[a:b], want)
    assert abs(float(ds.lives60[0]) - (150 - int(sh.lives_me[10])) / 150) < 1e-7
    assert abs(float(ds.lives60[15]) - (int(sh.lives_me[15]) - int(sh.lives_end[int(sh.meta["side"])])) / 150) < 1e-7
    assert load_dataset([shard_dir], policy_hash="h0", maps=("the_rift",)).games == 0
    assert load_dataset([shard_dir]).games == 8
    assert ds.digest() == load_dataset([shard_dir], policy_hash="h0").digest()


# ------------------------------------------------------------------------------------------------------------------
# torch: the model, PPO, the export
# ------------------------------------------------------------------------------------------------------------------

def _torch():
    return pytest.importorskip("torch")


def test_one_ppo_epoch_lowers_the_loss(shard_dir):
    _torch()
    from bloonsim.train.ppo import PPOCfg, fit

    ds = load_dataset([shard_dir], policy_hash="h0")
    net, st = fit(ds, PPOCfg(epochs=1, minibatch=16, value_warmup=0, seed=3, threads=1))
    assert st.steps == 6 and st.rows == 96
    assert st.after["total"] < st.before["total"], (st.before, st.after)
    assert np.isfinite(list(st.after.values())).all()
    print("one PPO epoch on 96 rows:", st.before["total"], "->", st.after["total"])


def test_two_fits_export_identical_bytes(shard_dir):
    _torch()
    from bloonsim.train.model import export_arrays
    from bloonsim.train.ppo import PPOCfg, fit
    from bloonsim.train.torchio import npz_bytes

    ds = load_dataset([shard_dir], policy_hash="h0")
    cfg = PPOCfg(epochs=2, minibatch=32, seed=5, threads=1)
    a, sa = fit(ds, cfg)
    b, sb = fit(ds, cfg)
    ba, bb = npz_bytes(export_arrays(a, trained=sa.trained)), npz_bytes(export_arrays(b, trained=sb.trained))
    assert ba == bb
    c, sc = fit(ds, PPOCfg(epochs=2, minibatch=32, seed=6, threads=1))
    assert npz_bytes(export_arrays(c, trained=sc.trained)) != ba


def _bundle_policy(arrays):
    from bloonsim.decision.behaviour import NetPolicy, _fns_from_npz
    from bloonsim.train.torchio import npz_bytes

    fns, _ = _fns_from_npz(io.BytesIO(npz_bytes(arrays)))
    return NetPolicy(fns["hold_value"])


def test_netpolicy_equals_torch_and_masks(shard_dir):
    torch = _torch()
    from bloonsim.decision.options import argmax_choice
    from bloonsim.train.model import export_arrays, margin_net, n_params, net_from_arrays
    from bloonsim.train.selfplay import SampledPolicy
    from bloonsim.train.torchio import set_determinism

    set_determinism(2, 1)
    net = margin_net(F, G)
    print("MarginNet parameters:", n_params(net))
    arrays = export_arrays(net)
    pol = _bundle_policy(arrays)
    ds = load_dataset([shard_dir], policy_hash="h0")
    net.eval()
    with torch.no_grad():
        lt, wl, lv = net(torch.from_numpy(ds.x), torch.from_numpy(ds.ox), torch.from_numpy(ds.mask))
    worst = 0.0
    for i in range(len(ds)):
        logits, value = pol.score(ds.x[i], ds.ox[i], ds.mask[i])
        assert logits.dtype == np.float32 and value.dtype == np.float32
        assert np.all(np.isneginf(logits[~ds.mask[i]]))
        m = ds.mask[i]
        worst = max(worst, float(np.max(np.abs(logits[m] - lt[i].numpy()[m]))))
        worst = max(worst, abs(float(value[0]) - float(torch.sigmoid(wl[i]))), abs(float(value[1]) - float(lv[i])))
        assert m[argmax_choice(logits, m)]
    assert worst < 1e-5, worst
    assert np.allclose(pol.win_prob(ds.x), torch.sigmoid(wl).numpy(), atol=1e-5)
    # masked options are never chosen by the sampler either
    sp = SampledPolicy(pol, temperature=1.0, epsilon=0.2, seed=9)
    for i in range(0, len(ds), 7):
        lg, _ = pol.score(ds.x[i], ds.ox[i], ds.mask[i])
        for t in range(40):
            idx, lp = sp.choose(lg, ds.mask[i], key=(i, t, 0))
            assert ds.mask[i][idx] and np.isfinite(lp)
    # round trip into torch
    back = net_from_arrays(arrays)
    back.eval()
    with torch.no_grad():
        lt2, _, _ = back(torch.from_numpy(ds.x[:4]), torch.from_numpy(ds.ox[:4]), torch.from_numpy(ds.mask[:4]))
    m4 = torch.from_numpy(ds.mask[:4])
    assert torch.allclose(lt2[m4], lt[:4][m4], atol=1e-6)  # batch size changes the float order only


def test_behaviour_with_bundle_gives_netpolicy(tmp_path):
    _torch()
    from bloonsim.decision.behaviour import NetPolicy, load_behaviour
    from bloonsim.decision.options import PriorityPolicy
    from bloonsim.train.behaviours import write_behaviour
    from bloonsim.train.model import export_arrays, margin_net
    from bloonsim.train.torchio import set_determinism

    set_determinism(4, 1)
    arrays = export_arrays(margin_net(F, G), trained={"test": True})
    p = write_behaviour("t_value_net", base="s3_base", overrides={}, arrays=arrays, doc="test", out_dir=tmp_path)
    b = load_behaviour(p)
    pol = b.hooks.margin_policy()
    assert isinstance(pol, NetPolicy) and pol.model_hash == b.fns["hold_value"].model_hash
    assert b.hooks.margin_policy() is pol
    assert b.get("arbiter.kind") == "margin" and b.get("arbiter.margin_mode") == "act"
    # the arbiter resolves it through the hook
    from types import SimpleNamespace

    from bloonsim.decision.actions import MarginArbiter

    arb = MarginArbiter()
    assert arb.get_policy(SimpleNamespace(behaviour=b)) is pol
    assert isinstance(MarginArbiter().get_policy(SimpleNamespace(behaviour=load_behaviour("s3_base"))),
                      PriorityPolicy)
    # a second process loads the same hash
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); from bloonsim.decision.behaviour import load_behaviour; "
            f"b = load_behaviour({str(p)!r}); print(b.hash, b.hooks.margin_policy().model_hash)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), check=True)
    assert r.stdout.split() == [b.hash, pol.model_hash]
    _ = json
