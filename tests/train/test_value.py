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


# ------------------------------------------------------------------------------------------------------------------
# the death audit (planted summary + log pair)
# ------------------------------------------------------------------------------------------------------------------

def _fork(tick, plan, verdict, role="threat", rset="joint"):
    return {"type": "fork", "kind": "vuln", "ids": {"role": role, "query_id": f"{role}@{tick}"},
            "context": {"tick": tick}, "question": {"plan": {"key": plan}, "reaction_set": rset},
            "answer": {"verdict": verdict}}


def test_death_audit_planted(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import death_audit as da

    logs = tmp_path / "logs"
    logs.mkdir()

    def write(name, recs):
        (logs / f"{name}.decisions.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")

    # g0: killed by a family the last threat think judged held (both of its plans held under some set): a held-death
    write("g0_park_bot0", [{"type": "header"},
                           _fork(900, "4xZebraGroup1+2xRainbowGroup1|allout", "dead"),
                           _fork(1500, "4xZebraGroup1+2xRainbowGroup1|allout", "dead", rset="none"),
                           _fork(1500, "4xZebraGroup1+2xRainbowGroup1|allout", "held"),
                           _fork(1500, "6xZebraGroup1+3xRainbowGroup1|allout", "held"),
                           _fork(1500, "1xBFBGroup1|allout", "dead"),
                           _fork(2500, "4xZebraGroup1+2xRainbowGroup1|allout", "dead")])  # after the death: ignored
    # g1: no br row, the last rush event's family (BFB), last verdict not held
    write("g1_park_bot1", [{"type": "decision", "events": [{"tick": 700, "waves": ["BFBGroup1"]}]},
                           _fork(800, "1xBFBGroup1|allout", "dead", role="event")])
    # g3 (variant 1): matched on the bloon-set part only (the verdict was on the all-out plan, the kill spaced)
    write("g3_park_bot1_v1", [_fork(400, "8xZebraGroup1|allout", "held")])
    rec = lambda i, side, score, reason, rnd, tick, br=None: {  # noqa: E731
        "index": i, "map": "park", "bot_side": side, "score": score, "reason": reason, "end_round": rnd,
        "end_tick": tick, "opponent": "br", **({"br": {"killed_by": br}} if br is not None else {})}
    summary = {"config": {"bot": "search", "opponent": "br"},
               "records": [rec(0, 0, 0.0, "lives", 20, 2000, "ZebraGroup+RainbowGroup"),
                           rec(1, 1, 0.0, "lives", 21, 1000), rec(2, 0, 1.0, "lives", 25, 9000)],
               "ablations": [{"flag": "behaviour=s3_x", "records": [rec(0, 0, 1.0, "lives", 25, 9000),
                                                                   rec(3, 1, 0.0, "lives", 13, 600,
                                                                       "ZebraGroup spaced:2"),
                                                                   rec(4, 0, 0.0, "lives", 8, 300, "RedGroup")]}]}
    (tmp_path / "eval.json").write_text(json.dumps(summary))
    out = da.audit(summary, logs)
    base, var = out["arms"]["base"], out["arms"]["v1:behaviour=s3_x"]
    assert base["deaths"] == 2 and base["late_deaths"] == 2 and base["by_round"] == {20: 1, 21: 1}
    held = base["held_deaths"]
    assert [d["index"] for d in held] == [0]
    v = held[0]["verdict"]
    assert v["tick"] == 1500 and v["match"] == "exact" and v["held"] and len(v["plans"]) == 2
    g1 = next(d for d in base["rows"] if d["index"] == 1)
    assert g1["family"] == "BFBGroup" and g1["family_source"] == "rush event t700" and not g1["held_death"]
    assert g1["verdict"]["role"] == "event" and not g1["verdict"]["held"]
    assert var["deaths"] == 2 and var["no_log"] == 1 and var["late_deaths"] == 0
    assert [d["index"] for d in var["held_deaths"]] == [3] and var["held_deaths"][0]["verdict"]["match"] == "base"
    md = da.to_md(out)
    assert "| base | 3 | 2 | 2 | 1 |" in md and "Held-deaths (base)" in md
    assert da.main(["--eval", str(tmp_path / "eval.json"), "--logs", str(logs), "--out",
                    str(tmp_path / "audit.md")]) == 0
    assert json.loads((tmp_path / "audit.json").read_text())["arms"]["base"]["deaths"] == 2


# ------------------------------------------------------------------------------------------------------------------
# the loop
# ------------------------------------------------------------------------------------------------------------------

#: a thinner ``selfplay`` preset for the integration test only (about 6 s per game to round 6 instead of 22 s)
LIGHT = "selfplay,kill_period_s=60.0,kill_finder_forks=2,vuln_forks=4,gate_forks=2,kill_curve_forks=1"


def test_expand_opponents(tmp_path):
    from bloonsim.train.loop import LoopCfg, behaviour_path, expand_opponents, policy_of

    cfg = LoopCfg(run_dir=str(tmp_path / "r"), name="x")
    assert expand_opponents("self:0.5,past:0.2,meta:0.3", cfg, 0) == "self:0.5,past:s3_base:0.2,meta:0.3"
    assert expand_opponents("self:0.5,past:0.2,meta:0.3", cfg, 1) == "self:0.5,past:s3_base:0.2,meta:0.3"
    g3 = expand_opponents("self:0.5,past:0.3,past:default:0.1", cfg, 3)
    assert g3 == (f"self:0.5,past:s3_base:0.1,past:{behaviour_path(cfg, 0)}:0.1,past:{behaviour_path(cfg, 1)}:0.1,"
                  "past:default:0.1")
    assert policy_of(cfg, 0) == "s3_base" and policy_of(cfg, 2) == str(behaviour_path(cfg, 1))
    assert behaviour_path(cfg, 2).name == "s3_x_g2.json"


def _loop_cfg(run_dir, **kw):
    from bloonsim.train.loop import LoopCfg
    from bloonsim.train.ppo import PPOCfg

    base = dict(run_dir=str(run_dir), generations=2, games=2, maps=("park",), holdout_maps=("offside",),
                opponents="self:0.5,meta:0.5", workers=0, seed=3, max_round=4, batch=2, quick_games=1,
                holdout_games=1, preset=LIGHT, name="it", ppo=PPOCfg(epochs=1, minibatch=64))
    base.update(kw)
    return LoopCfg(**base)


@pytest.mark.needs_game_data
def test_loop_end_to_end_twice_equal(gd, tmp_path):
    """``loop``: 2 generations of 2 games to round 4 (park; the light preset; quick 1 game, holdout 1 game on
    offside), inline: every step runs, two behaviours are exported, generation 1 plays generation 0's export, a
    second run of the same config (another directory) gives the same hashes, and a resumed run plays nothing. The
    plan's size (4 games to round 6, the ``selfplay`` preset, 1 worker) is the slow test below: 2 runs of 2 x 8
    games at about 13 s per game measured here would take 3.5 minutes even with the light preset."""
    pytest.importorskip("torch")
    import time

    from bloonsim.decision.behaviour import NetPolicy, load_behaviour
    from bloonsim.train.loop import behaviour_path, digests, loop, policy_hash, read_rows

    t0 = time.perf_counter()
    cfg_a = _loop_cfg(tmp_path / "a")
    rows = loop(cfg_a, gd=gd, log=lambda *_: None)
    wall = time.perf_counter() - t0
    assert [r["generation"] for r in rows] == [0, 1] and read_rows(tmp_path / "a") == rows
    for g, r in enumerate(rows):
        assert r["selfplay"]["games"] == 2 and r["train"]["rows"] > 0 and r["train"]["games"] >= 2
        assert np.isfinite(r["train"]["after"]["total"])
        p = behaviour_path(cfg_a, g)
        assert p.exists() and p.with_suffix(".npz").exists() and (tmp_path / "a" / f"g{g}" / "model.pt").exists()
        b = load_behaviour(p)
        assert isinstance(b.hooks.margin_policy(), NetPolicy) and b.hash == r["behaviour"]["hash"]
        assert r["quick"]["games"] == 1 and r["holdout"]["games"] == 1 and r["holdout"]["rows"] > 0
        assert 0.0 <= r["holdout"]["brier"] <= 1.0
    assert rows[0]["policy"]["hash"] == policy_hash("s3_base")
    assert rows[1]["policy"]["hash"] == rows[0]["behaviour"]["hash"]  # g1 played g0's export
    assert rows[1]["train"]["data"] != rows[0]["train"]["data"]
    rows_b = loop(_loop_cfg(tmp_path / "b"), gd=gd, log=lambda *_: None)
    assert digests(rows_b) == digests(rows)
    played = []
    again = loop(cfg_a, gd=gd, log=played.append)
    assert again == rows and played == []
    # tools/train_value.py export: the same behaviour (name, data, weights) elsewhere has the same hash
    sys.path.insert(0, str(ROOT / "tools"))
    import train_value as tv

    assert tv.main(["export", "--run", str(tmp_path / "a"), "--name", "it", "--generation", "1",
                    "--out-dir", str(tmp_path / "exp")]) == 0
    assert load_behaviour(tmp_path / "exp" / "s3_it_g1.json").hash == rows[1]["behaviour"]["hash"]
    print(f"loop 2 x (2 + 1 + 1) games to round 4, light preset: {wall:.1f} s; digests {digests(rows)}")


@pytest.mark.needs_game_data
def test_branch_ranking_on_a_planted_board(gd):
    """(b) on one planted board (round 13, $150): the probe finds the first boundary, every valid option is forced
    and branched (10 s, one seed), the target ranks them, the report gives a tau for the priority ranking; two
    calls are equal."""
    from bloonsim.train.econ import branch_position, econ_state, planted_linear_policy, rank_report

    ms = econ_state(gd, 13, 150.0, 250.0)
    a = branch_position(ms, 0, gd, name="r13", horizon_s=10.0, seeds=(0,), probe_s=6.0)
    assert a is not None and len(a.target) >= 2 and a.keys[0] == "line_eco"
    assert all(a.mask[a.keys.index(k)] for k in a.target)
    assert all(r[0]["forced_taken"] for r in a.results.values())
    b = branch_position(ms, 0, gd, name="r13", horizon_s=10.0, seeds=(0,), probe_s=6.0)
    assert a.as_dict() == b.as_dict()
    rep = rank_report([a], {"priority": "priority", "linear": planted_linear_policy(1.0)}, seed=1)
    assert rep["positions"] == 1 and set(rep["policies"]) == {"priority", "linear"}
    print("branch ranking r13:", a.as_dict()["target"], rep["policies"]["priority"]["tau"])


@pytest.mark.needs_game_data
def test_rank_check_cli_planted(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import train_value as tv

    out = tmp_path / "rank.md"
    assert tv.main(["rank-check", "--behaviour", "s3_base", "--planted", "--out", str(out)]) == 0
    d = json.loads(out.with_suffix(".json").read_text())
    assert d["policy"]["name"] == "priority" and d["planted"]["policy"]["positions"] == 6
    assert d["planted"]["policy"]["accuracy"] == d["planted"]["priority"]["accuracy"]
    assert "Planted economy set" in out.read_text()


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_loop_spec_size_twice_equal(gd, tmp_path):
    """The plan's integration size: 2 generations, 4 games each to round 6, 1 worker, the ``selfplay`` preset
    (about 6 minutes for the two runs at the measured 22 s per game)."""
    pytest.importorskip("torch")
    from bloonsim.train.loop import digests, loop

    kw = dict(games=4, workers=1, preset="selfplay", quick_games=2, holdout_games=2, batch=4, max_round=6)
    a = loop(_loop_cfg(tmp_path / "a", **kw), gd=gd, log=lambda *_: None)
    b = loop(_loop_cfg(tmp_path / "b", **kw), gd=gd, log=lambda *_: None)
    assert digests(a) == digests(b) and len(a) == 2
