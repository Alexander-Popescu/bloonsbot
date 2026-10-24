"""The distilled champion (branch ``train-distil``; G4 plan §3.9; ``docs/training/DISTIL.md``): labels from planted
decision logs aligned with synthetic shards, misalignment refused, the trainer, the export, the distilled player in a
headless match, the agreement report on planted pairs, the data run's jobs and per-game resume."""

from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

import numpy as np
import pytest

from bloonsim.decision.features import F, G
from bloonsim.decision.options import KIND_INDEX
from bloonsim.decision.options import MAX_OPTIONS as K
from bloonsim.train import distil
from bloonsim.train.distil import MisalignedLog, align, exact_events, load_distil, log_path_of
from bloonsim.train.traj import TrajectoryWriter, read_shard


# ------------------------------------------------------------------------------------------------------------------
# planted shards + decision logs
# ------------------------------------------------------------------------------------------------------------------

def _meta(game: int, side: int, map_name: str = "park") -> dict:
    return {"game": game, "map": map_name, "side": side, "policy": {"behaviour": "c", "hash": "hc",
                                                                    "policy": "net", "model_hash": "m"},
            "max_options": K, "F": F, "G": G, "temperature": 0.0, "epsilon": 0.0}


def _margin(options: list[tuple[str, str, bool]], choice: str, boundary: str = "start") -> dict:
    return {"mode": "shadow", "policy": {"name": "net", "model_hash": "m"}, "boundary": boundary,
            "options": [{"kind": k, "key": key, "cost": 0.0, "mask": m, "gate": None, "logit": 0.0}
                        for k, key, m in options],
            "choice": choice, "priority_choice": options[0][1], "value": None, "refused": [],
            "running": {"key": choice, "started": 0}}


def _dec(tick: int, *, margin: dict | None = None, emitted: list[dict] | None = None) -> dict:
    d = {"type": "decision", "ids": {"tick": tick, "decision_id": f"t{tick}"}, "choices": {"emitted": emitted or []}}
    if margin is not None:
        d["margin"] = margin
    return d


def _fix(label: str = "f") -> dict:
    return {"kind": "fix", "key": f"fix:{label}", "cost": 100.0, "actions": ["UpgradeTower"], "gate": None}


def _send(key: str, q: str) -> dict:
    return {"kind": "send_plan", "key": f"send:{key}", "cost": 50.0, "actions": ["SendBloons"],
            "gate": {"kind": "kill", "query_id": q, "verdict": "robust"}}


def _write_log(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def _ox(kinds: list[str], rng=None) -> np.ndarray:
    ox = np.zeros((K, G), np.float32)
    for k, kind in enumerate(kinds):
        ox[k, KIND_INDEX[kind]] = 1.0
        if rng is not None:
            ox[k, 6:] = rng.standard_normal(G - 6).astype(np.float32) * 0.5
    return ox


def hand_game(root: Path) -> Path:
    """One shard of 3 boundaries (ticks 100, 300, 700) and its log (module docstring of the test below)."""
    w = TrajectoryWriter(root / "shards" / "g00000_s0.npz", _meta(0, 0))
    rows = [(100, ["line_eco", "eco"], 0), (300, ["line_eco", "eco", "bank"], 2), (700, ["line_eco", "save"], 1)]
    for tick, kinds, ch in rows:
        mask = np.zeros(K, bool)
        mask[: len(kinds)] = True
        w.add(x=np.full(F, tick / 1000.0, np.float32), ox=_ox(kinds), mask=mask, choice=ch, logp=0.0,
              prior_choice=0, refused=-1, tick=tick, round=1, cash=0.0, lives_me=150, lives_opp=150)
    shard = w.close(1.0, end_tick=900, end_round=3, lives_end=(150, 140))
    recs = [{"type": "header", "match": {"side": 0}},
            _dec(50, emitted=[_fix()]),                                                      # before the first boundary
            _dec(100, margin=_margin([("line_eco", "line_eco", True), ("eco", "eco:a", True),
                                      ("bank", "bank:1", False)], "line_eco")),
            _dec(150, emitted=[_send("k1", "kill@t150")]),                                   # row 0: kill
            _dec(200, margin=_margin([("line_eco", "line_eco", True), ("eco", "eco:a", False)], "line_eco",
                                     "terminated")),                                         # one valid option
            _dec(250, emitted=[_fix()]),                                                     # its segment: unassigned
            _dec(300, margin=_margin([("line_eco", "line_eco", True), ("eco", "eco:a", True),
                                      ("bank", "bank:1", True)], "bank:1", "terminated")),
            _dec(350, emitted=[_fix()]),                                                     # row 1: fix
            _dec(400, emitted=[_send("k1", "kill@t150")]),                                   # the same order: not new
            _dec(450, emitted=[_send("k2", "kill@t450")]),                                   # row 1: kill
            _dec(700, margin=_margin([("line_eco", "line_eco", True), ("save", "save:p", True)], "save:p",
                                     "kill_hold")),
            _dec(800, emitted=[_send("k1", "kill@t150")]),                                   # not new: row 2 none
            {"type": "summary"}]
    _write_log(log_path_of(shard), recs)
    return shard


def test_labels_hand_computed(tmp_path):
    shard = hand_game(tmp_path)
    assert log_path_of(shard) == tmp_path / "logs" / "g00000_s0.decisions.jsonl.gz"
    from bloonsim.decision.declog import read_log

    recs = read_log(log_path_of(shard))
    bounds, events = exact_events(recs)
    assert [t for t, _ in bounds] == [100, 200, 300, 700]
    assert events == [(50, True, False), (150, False, True), (250, True, False), (350, True, False),
                      (450, False, True)]
    lab = align(read_shard(shard), recs)
    assert lab.fix.tolist() == [False, True, False] and lab.kill.tolist() == [True, True, False]
    assert lab.reason == ["start", "terminated", "kill_hold"] and lab.choice_key == ["line_eco", "bank:1", "save:p"]
    assert lab.stats["events_before_first_boundary"] == 1 and lab.stats["events_in_single_option_segments"] == 1
    assert lab.stats["events_assigned"] == 3 and lab.stats["fix_rows"] == 1 and lab.stats["kill_rows"] == 2
    ds = load_distil([tmp_path])
    assert len(ds) == 3 and ds.games == 1 and ds.fix.tolist() == [0, 1, 0] and ds.kill.tolist() == [1, 1, 0]
    assert ds.kind.tolist() == [KIND_INDEX["line_eco"], KIND_INDEX["bank"], KIND_INDEX["save"]]
    assert ds.win.tolist() == [1.0, 1.0, 1.0] and ds.game_id.tolist() == [0, 0, 0]
    assert ds.digest() == load_distil([tmp_path]).digest()


def _edit_log(shard: Path, fn) -> None:
    from bloonsim.decision.declog import read_log

    p = log_path_of(shard)
    recs = read_log(p)
    _write_log(p, fn(recs))


@pytest.mark.parametrize("break_it", ["drop_margin", "mask", "choice", "side", "extra_boundary", "no_log"])
def test_misaligned_logs_are_refused(tmp_path, break_it):
    shard = hand_game(tmp_path)

    def at(recs, tick):
        return next(r for r in recs if r.get("ids", {}).get("tick") == tick)

    if break_it == "drop_margin":
        _edit_log(shard, lambda rs: [r for r in rs if r.get("ids", {}).get("tick") != 300])
    elif break_it == "mask":
        def f(rs):
            at(rs, 300)["margin"]["options"][2]["mask"] = False  # shard says 3 valid, log 2 (still >= 2)
            return rs
        _edit_log(shard, f)
    elif break_it == "choice":
        def f(rs):
            at(rs, 700)["margin"]["choice"] = "line_eco"
            return rs
        _edit_log(shard, f)
    elif break_it == "side":
        def f(rs):
            rs[0]["match"]["side"] = 1
            return rs
        _edit_log(shard, f)
    elif break_it == "extra_boundary":
        def f(rs):
            return rs[:-1] + [_dec(850, margin=_margin([("line_eco", "line_eco", True), ("eco", "eco:a", True)],
                                                        "line_eco")), rs[-1]]
        _edit_log(shard, f)
    else:
        log_path_of(shard).unlink()
    with pytest.raises(MisalignedLog):
        load_distil([tmp_path])


def synthetic_set(root: Path, *, games: int = 10, rows: int = 24, seed: int = 0) -> None:
    """``games`` planted games: the champion picks the valid option with the largest ``ox[:, 6]`` (learnable),
    a fix is bought in the segment when ``x[0] > 0.5``, a kill started when ``x[1] > 0.8``."""
    from numpy.random import PCG64, Generator

    g = Generator(PCG64(seed))
    kinds_all = ["eco", "line", "build", "bank"]
    for i in range(games):
        side = i % 2
        w = TrajectoryWriter(root / "shards" / f"g{i:05d}_s{side}.npz", _meta(i, side, "park" if i % 3 else "the_rift"))
        recs: list[dict] = [{"type": "header", "match": {"side": side}}]
        for t in range(rows):
            tick = 360 * (t + 1)
            nv = 2 + (t % 4)
            kinds = ["line_eco"] + [kinds_all[(t + k) % 4] for k in range(1, nv)]
            ox = _ox(kinds, g)
            x = g.standard_normal(F).astype(np.float32) * 0.6
            mask = np.zeros(K, bool)
            mask[:nv] = True
            ch = int(np.argmax(np.where(mask, ox[:, 6], -np.inf)))
            keys = ["line_eco"] + [f"{kinds[k]}:{k}" for k in range(1, nv)]
            w.add(x=x, ox=ox, mask=mask, choice=ch, logp=0.0, prior_choice=0, refused=-1, tick=tick,
                  round=1 + t // 4, cash=10.0 * t, lives_me=150 - t, lives_opp=150)
            recs.append(_dec(tick, margin=_margin([(kinds[k], keys[k], True) for k in range(nv)], keys[ch])))
            em = ([_fix(str(t))] if x[0] > 0.5 else []) + ([_send(f"k{t}", f"kill@t{tick}")] if x[1] > 0.8 else [])
            if em:
                recs.append(_dec(tick + 60, emitted=em))
        recs.append({"type": "summary"})
        z = 1.0 if i % 3 == 0 else -1.0
        shard = w.close(z, end_tick=360 * (rows + 1), end_round=1 + rows // 4, lives_end=(140, 130))
        _write_log(log_path_of(shard), recs)


@pytest.fixture(scope="module")
def syn_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("distil_syn")
    synthetic_set(d)
    return d


def test_dataset_split_by_game(syn_dir):
    ds = load_distil([syn_dir])
    assert ds.games == 10 and len(ds) == 240 and ds.x.shape == (240, F) and ds.ox.shape == (240, K, G)
    assert 0 < ds.fix.sum() < len(ds) and 0 < ds.kill.sum() < len(ds)
    tr, ho = ds.split(holdout_frac=0.2, seed=1)
    assert ho.games == 2 and tr.games == 8 and len(tr) + len(ho) == len(ds)
    assert not set(tr.game_id.tolist()) & set(ho.game_id.tolist())
    tr2, ho2 = ds.split(holdout_frac=0.2, seed=1)
    assert ho2.digest() == ho.digest() and tr2.digest() == tr.digest()
    assert distil.split_games([3, 3, 1, 2], holdout_frac=0.5, seed=4) == distil.split_games([1, 2, 3], holdout_frac=0.5,
                                                                                               seed=4)
    assert load_distil([syn_dir], maps=("the_rift",)).games == 4 and load_distil([syn_dir], policy_hash="x").games == 0


# ------------------------------------------------------------------------------------------------------------------
# torch: the trainer and the export
# ------------------------------------------------------------------------------------------------------------------

def _torch():
    return pytest.importorskip("torch")


def test_one_epoch_lowers_the_cross_entropy(syn_dir):
    _torch()
    ds, _ = load_distil([syn_dir]).split(holdout_frac=0.2, seed=1)
    t0 = time.perf_counter()
    net, st = distil.fit(ds, distil.DistilCfg(epochs=1, minibatch=32, seed=3, threads=1))
    wall = time.perf_counter() - t0
    assert st.steps == 6 and st.rows == 192
    assert st.after["ce"] < st.before["ce"], (st.before, st.after)
    assert st.after["total"] < st.before["total"]
    assert np.isfinite([v for v in st.after.values()]).all()
    print(f"one distil epoch on {len(ds)} rows: ce {st.before['ce']} -> {st.after['ce']}, {wall * 1000:.0f} ms")


def test_two_fits_export_identical_bytes(syn_dir):
    _torch()
    from bloonsim.train.torchio import npz_bytes

    ds = load_distil([syn_dir])
    cfg = distil.DistilCfg(epochs=2, minibatch=64, seed=5, threads=1)
    a, sa = distil.fit(ds, cfg)
    b, sb = distil.fit(ds, cfg)
    pa, ha = distil.export_arrays(a, trained=sa.trained)
    pb, hb = distil.export_arrays(b, trained=sb.trained)
    assert npz_bytes(pa) == npz_bytes(pb) and npz_bytes(ha) == npz_bytes(hb)
    c, sc = distil.fit(ds, distil.DistilCfg(epochs=2, minibatch=64, seed=6, threads=1))
    assert npz_bytes(distil.export_arrays(c, trained=sc.trained)[0]) != npz_bytes(pa)


def test_init_from_a_champion_bundle(syn_dir):
    _torch()
    from bloonsim.train.model import export_arrays, margin_net
    from bloonsim.train.torchio import set_determinism

    set_determinism(11, 1)
    arrays = export_arrays(margin_net(F, G))
    net, _ = distil.fit(load_distil([syn_dir]), distil.DistilCfg(epochs=0, seed=2, threads=1), init=arrays)
    play, _ = distil.export_arrays(net)
    for k, v in arrays.items():
        if not k.endswith("__spec__"):
            assert np.array_equal(play[k], v), k


@pytest.fixture(scope="module")
def exported(syn_dir, tmp_path_factory):
    _torch()
    out = tmp_path_factory.mktemp("distil_beh")
    tr, _ = load_distil([syn_dir]).split(holdout_frac=0.2, seed=1)
    t0 = time.perf_counter()
    net, st = distil.fit(tr, distil.DistilCfg(epochs=30, minibatch=64, seed=1, threads=1))
    wall = time.perf_counter() - t0
    print(f"fit: {len(tr)} rows x 30 epochs = {st.steps} steps in {wall:.2f} s; ce {st.before['ce']} -> "
          f"{st.after['ce']}, acc {st.after['acc']}")
    path, heads = distil.export(net, st, name="d_test", champion="default", out_dir=out)
    return net, st, path, heads


def test_export_loads_as_margin_v1_and_heads_sidecar(exported, syn_dir):
    torch = _torch()
    from bloonsim.decision.behaviour import NetPolicy, load_behaviour

    net, st, path, heads_path = exported
    b = load_behaviour(path)
    fn = b.fns["hold_value"]
    assert fn.kind == "margin_v1" and sorted(fn.nets) == ["joint", "option", "state", "v_lives", "v_win"]
    pol = b.hooks.margin_policy()
    assert isinstance(pol, NetPolicy) and pol.model_hash == fn.model_hash
    assert b.get("arbiter.kind") == "margin" and b.get("arbiter.margin_mode") == "act"
    heads = distil.load_heads(heads_path)
    assert heads.kind == "margin_v1d" and sorted(heads.nets) == ["fix_now", "joint", "kill_now", "option", "state",
                                                                 "v_lives", "v_win"]
    assert heads.spec["trained"]["policy_model_hash"] == fn.model_hash
    assert heads.spec["trained"]["champion"]["name"] == "default"
    side_pol = NetPolicy(heads)  # NetPolicy scores the sidecar too (it reads the five nets)
    ds = load_distil([syn_dir])
    net.eval()
    with torch.no_grad():
        lt, _, _, fl, kl = net(torch.from_numpy(ds.x), torch.from_numpy(ds.ox), torch.from_numpy(ds.mask))
    pr = distil.predict(pol, ds, heads)
    worst = 0.0
    for i in range(0, len(ds), 5):
        a, _ = pol.score(ds.x[i], ds.ox[i], ds.mask[i])
        c, _ = side_pol.score(ds.x[i], ds.ox[i], ds.mask[i])
        m = ds.mask[i]
        assert np.array_equal(a, c)
        worst = max(worst, float(np.max(np.abs(a[m] - lt[i].numpy()[m]))))
    worst = max(worst, float(np.max(np.abs(pr["fix_p"] - torch.sigmoid(fl).numpy()))),
                float(np.max(np.abs(pr["kill_p"] - torch.sigmoid(kl).numpy()))))
    assert worst < 1e-5, worst
    with pytest.raises(FileExistsError):
        distil.export(net, st, name="d_test", champion="default", out_dir=path.parent)


def test_agreement_on_held_out_games(exported, syn_dir):
    from bloonsim.decision.behaviour import load_behaviour

    _, _, path, heads_path = exported
    _, ho = load_distil([syn_dir]).split(holdout_frac=0.2, seed=1)
    rep = distil.agree_on(ho, load_behaviour(path), distil.load_heads(heads_path))
    print("held-out agreement:", json.dumps({k: rep[k] for k in ("margin", "fix_now", "kill_now")})[:600])
    assert rep["rows"] == len(ho) == 48 and rep["margin"]["n"] == 48
    assert rep["margin"]["rate"] > rep["margin"]["priority"]["rate"]  # it learned the planted rule, not line_eco
    assert set(rep["margin"]["by_kind"]) <= {"line_eco", "eco", "line", "build", "bank"}
    assert rep["fix_now"]["n"] == 48 and rep["kill_now"]["positives"] == int(ho.kill.sum())


def test_agreement_planted_pairs_by_hand():
    rep = distil.agreement(np.array([0, 1, 2, 0, 1]), np.array([0, 1, 1, 0, 2]),
                           kinds=["line_eco", "eco", "eco", "line_eco", "bank"],
                           reasons=["start", "start", "rush_event", "terminated", "start"],
                           prior=np.zeros(5, int),
                           fix_p=np.array([0.9, 0.2, 0.6, 0.1, 0.4]), fix_y=np.array([1, 0, 0, 0, 1]),
                           kill_p=np.zeros(5), kill_y=np.zeros(5))
    m = rep["margin"]
    assert (m["n"], m["agree"], m["rate"], m["meets_target"]) == (5, 3, 0.6, False)
    assert m["by_kind"] == {"bank": {"n": 1, "agree": 0, "rate": 0.0}, "eco": {"n": 2, "agree": 1, "rate": 0.5},
                            "line_eco": {"n": 2, "agree": 2, "rate": 1.0}}
    assert m["by_reason"] == {"rush_event": {"n": 1, "agree": 0, "rate": 0.0},
                              "start": {"n": 3, "agree": 2, "rate": 0.6667},
                              "terminated": {"n": 1, "agree": 1, "rate": 1.0}}
    assert m["priority"] == {"agree": 2, "rate": 0.4}
    f = rep["fix_now"]
    assert (f["tp"], f["positives"], f["predicted"], f["accuracy"], f["recall"], f["precision"]) == \
        (1, 2, 2, 0.6, 0.5, 0.5)
    assert f["balanced_accuracy"] == round((0.5 + 2 / 3) / 2, 4) and f["base_rate_accuracy"] == 0.6
    k = rep["kill_now"]
    assert (k["accuracy"], k["recall"], k["precision"], k["balanced_accuracy"], k["meets_target"]) == \
        (1.0, None, None, None, True)


def _tool():
    import importlib.util

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("train_distil_tool", root / "tools" / "train_distil.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_fit_and_agree(syn_dir, tmp_path):
    _torch()
    tool = _tool()
    out = tmp_path / "beh"
    assert tool.main(["fit", "--data", str(syn_dir), "--champion", "default", "--name", "d_cli", "--out-dir", str(out),
                      "--epochs", "3", "--minibatch", "64", "--seed", "2"]) == 0
    fj = json.loads((out / "d_cli.fit.json").read_text())
    assert fj["games"] == 8 and fj["holdout_games"] == 2 and (out / "d_cli.json").exists()
    assert (out / f"d_cli{distil.SIDECAR_SUFFIX}").exists()
    res = tmp_path / "res" / "agree"
    assert tool.main(["agree", "--data", str(syn_dir), "--behaviour", str(out / "d_cli.json"), "--bench-games", "0",
                      "--out", str(res)]) == 0
    rep = json.loads(res.with_suffix(".json").read_text())
    assert rep["rows"] == 48 and "fix_now" in rep and "kill_now" in rep and "bench" not in rep
    md = res.with_suffix(".md").read_text()
    assert "| margin choice | 48 |" in md and "By boundary reason" in md
    # a second fit to the same name is refused without --overwrite
    with pytest.raises(FileExistsError):
        tool.main(["fit", "--data", str(syn_dir), "--champion", "default", "--name", "d_cli", "--out-dir", str(out),
                   "--epochs", "1"])


def test_distilled_player_plays_as_selfplay_spec(exported, gd, tmp_path):
    """``search:selfplay@<json path>`` (the RL oracle's pool member spec, stages 4-5 plan §3.6) builds through the
    harness and plays a headless match with the distilled ``NetPolicy``; games / s on 2 short games printed."""
    _torch()
    from bloonsim.decision.declog import read_log
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.eval.harness import parse_spec
    from bloonsim.match.pool import run_matches

    _, _, path, _ = exported
    spec = distil.distilled_spec(path)
    assert spec == f"search:selfplay@{path}"
    (_, params), = parse_spec(spec)
    assert params == {"kind": "search", "preset": f"selfplay,behaviour={path}"}
    jobs = distil.bench_jobs(spec, gd, opponent="meta", maps=("park",), games=2, seed=3, rounds=4,
                             log_dir=str(tmp_path / "logs"))
    t0 = time.perf_counter()
    outs = run_matches(jobs, workers=0, gd=gd)
    wall = time.perf_counter() - t0
    print(f"distilled player (selfplay preset) vs meta, 2 games to round 4: {wall:.1f} s, "
          f"{len(outs) / wall:.3f} games/s inline")
    assert len(outs) == 2 and all(o.end_round >= 4 for o in outs)
    want = load_behaviour(path).fns["hold_value"].model_hash
    logs = sorted((tmp_path / "logs").glob("*.decisions.jsonl"))
    assert logs
    margins = [r["margin"] for p in logs for r in read_log(p) if r.get("type") == "decision" and r.get("margin")]
    assert margins and all(m["policy"] == {"name": "net", "model_hash": want} and m["mode"] == "act"
                           for m in margins)


# ------------------------------------------------------------------------------------------------------------------
# the data run: jobs, per-game resume, one real shadow game
# ------------------------------------------------------------------------------------------------------------------

def test_data_jobs_and_per_game_resume(gd, tmp_path):
    from bloonsim.train.selfplay import FACTORY as SP_FACTORY

    cfg = distil.DataCfg(champion="default", preset="selfplay", games=4, seed=3, maps=("park",),
                         opponents="self:0.5,meta:0.5", max_round=5, out_dir=str(tmp_path / "run"))
    jobs, metas = distil.data_jobs(cfg, gd)
    assert len(jobs) == 4
    for job, m in zip(jobs, metas):
        learners = [dict(ps.params) for ps in job.players if dict(ps.params).get("factory") == distil.FACTORY]
        assert len(learners) == (2 if m["self"] else 1)
        assert not any(dict(ps.params).get("factory") == SP_FACTORY for ps in job.players)
        for lp in learners:
            assert lp["mode"] == "shadow" and lp["sp_preset"] == "selfplay" and lp["behaviour"] == "default"
            assert lp["temperature"] == 0.0 and lp["epsilon"] == 0.0
            assert lp["label_log"] == str(log_path_of(lp["shard"])) and lp["label_log"] in m["outputs"]
        assert len(m["outputs"]) == 2 * len(learners)
    assert distil.done_games(metas) == [False] * 4
    for o in metas[1]["outputs"]:
        Path(o).parent.mkdir(parents=True, exist_ok=True)
        Path(o).write_bytes(b"x")
    assert distil.done_games(metas) == [False, True, False, False]
    # every game done: run_data plays nothing, records the run, refuses a second run without resume / another config
    for m in metas:
        for o in m["outputs"]:
            Path(o).parent.mkdir(parents=True, exist_ok=True)
            Path(o).write_bytes(b"x")
    row = distil.run_data(cfg, workers=0, gd=gd)
    assert (row["played"], row["skipped"], row["total"]) == (0, 4, 4)
    with pytest.raises(FileExistsError):
        distil.run_data(cfg, workers=0, gd=gd)
    import dataclasses

    with pytest.raises(ValueError):
        distil.run_data(dataclasses.replace(cfg, maps=("the_rift",)), workers=0, gd=gd, resume=True)
    row = distil.run_data(dataclasses.replace(cfg, commit="abc"), workers=0, gd=gd, resume=True)
    assert row["skipped"] == 4
    doc = json.loads((tmp_path / "run" / "data.json").read_text())
    assert len(doc["runs"]) == 2 and doc["config"]["mode"] == "shadow"
    with pytest.raises(ValueError):
        distil.data_jobs(dataclasses.replace(cfg, mode="greedy"), gd)


def test_one_shadow_game_aligns(gd, tmp_path):
    """A real champion game (``default`` in shadow mode, the ``selfplay`` preset for speed, to round 5): the shard
    and the fork-free decision log align, the shard names the shadow behaviour."""
    cfg = distil.DataCfg(champion="default", preset="selfplay", games=1, seed=5, maps=("park",), opponents="meta:1",
                         max_round=5, out_dir=str(tmp_path / "run"))
    row = distil.run_data(cfg, workers=0, gd=gd)
    assert row["played"] == 1 and row["learner_sides"] == 1
    ds = load_distil([tmp_path / "run"])
    assert ds.games == 1 and len(ds) > 5 and ds.labels["boundaries"] >= len(ds)
    sh = read_shard(ds.shards[0])
    assert sh.meta["policy"]["hash"] == distil.shadow_behaviour("default").hash and sh.meta["distil"]["mode"] == "shadow"
    from bloonsim.decision.declog import read_log

    recs = read_log(log_path_of(ds.shards[0]))
    assert recs[0]["type"] == "header" and recs[-1]["type"] == "summary"
    assert not any(r.get("type") == "fork" for r in recs)
    assert all(r["margin"]["mode"] == "shadow" for r in recs if r.get("margin"))
    # champion 0's margin choice is the priority option (G4 plan §3.9)
    assert np.array_equal(ds.choice, ds.prior_choice)
    print("one shadow game to round 5:", len(ds), "rows, labels", ds.labels)
