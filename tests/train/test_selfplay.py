"""Thinks-off self-play, shards and the macro environment (branch ``train-macro``; G4 plan §3.7 tests): shard round
trip and reproducible bytes, the sampling policy, the seeded jobs, ``selfplay.run`` equal shards on 0 and 2 workers
and in a second process, the ``selfplay`` preset's sparse threat thinks, ``MacroEnv.branch`` forced and repeatable."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.train.selfplay import SampledPolicy, SelfPlayCfg, build_jobs, parse_opponents
from bloonsim.train.traj import TrajectoryWriter, read_shard

ROOT = Path(__file__).resolve().parents[2]


def _row(i, k=10, f=7, g=24):
    mask = np.zeros(k, bool)
    mask[: 2 + i % 3] = True
    return dict(x=np.full(f, i, np.float32), ox=np.full((k, g), i, np.float32), mask=mask, choice=i % 2,
                logp=-0.5 * i, prior_choice=0, refused=-1, tick=6 * i, round=1 + i, cash=100.0 * i, lives_me=150,
                lives_opp=149)


def test_shard_round_trip_and_bytes(tmp_path):
    meta = {"game": 3, "map": "park", "max_options": 10, "F": 7, "G": 24}
    paths = []
    for name in ("a.npz", "b.npz"):
        w = TrajectoryWriter(tmp_path / name, meta)
        for i in range(5):
            w.add(**_row(i))
        paths.append(w.close(1.0, end_tick=900, end_round=8, lives_end=(150, 0)))
    assert paths[0].read_bytes() == paths[1].read_bytes()  # reproducible bytes (no zip timestamps)
    sh = read_shard(paths[0])
    assert len(sh) == 5 and sh.meta == meta and sh.x.dtype == np.float32 and sh.ox.shape == (5, 10, 24)
    assert sh.mask.dtype == bool and sh.choice.dtype == np.int16 and sh.tick.dtype == np.int32
    assert float(sh.outcome) == 1.0 and int(sh.end_tick) == 900 and list(sh.lives_end) == [150, 0]
    assert list(sh.tick) == [0, 6, 12, 18, 24]
    empty = TrajectoryWriter(tmp_path / "e.npz", meta).close(0.0, end_tick=1, end_round=1, lives_end=(1, 1))
    e = read_shard(empty)
    assert len(e) == 0 and e.x.shape == (0, 7) and e.ox.shape == (0, 10, 24) and e.mask.shape == (0, 10)
    with pytest.raises(KeyError):
        TrajectoryWriter(tmp_path / "x.npz", meta).add(x=np.zeros(7))


def test_sampled_policy():
    logits = np.array([0.0, -1.0, -1.0, -np.inf, -1.0], np.float32)
    mask = np.array([True, True, True, False, True])
    sp = SampledPolicy(None, temperature=1.0, epsilon=0.05, seed=7)
    picks = [sp.choose(logits, mask, key=(t, 0, 0)) for t in range(400)]
    assert picks == [sp.choose(logits, mask, key=(t, 0, 0)) for t in range(400)]  # deterministic per key
    assert all(mask[i] for i, _ in picks) and len({i for i, _ in picks}) == 4
    p = sp.probs(logits, mask)
    assert abs(p.sum() - 1.0) < 1e-9 and p[3] == 0.0
    i, lp = picks[0]
    assert abs(lp - np.log(p[i])) < 1e-9
    greedy = SampledPolicy(None, temperature=0.0, epsilon=0.0, seed=1)
    assert all(greedy.choose(logits, mask, key=(t,))[0] == 0 for t in range(50))


def test_opponent_mix_and_jobs(gd):
    mix = parse_opponents("self:0.5,past:default:0.2,meta:0.3")
    assert [s for s, _ in mix] == ["self", "past:default", "meta"] and abs(sum(w for _, w in mix) - 1) < 1e-12
    with pytest.raises(ValueError):
        parse_opponents("self")
    cfg = SelfPlayCfg(maps=("park", "the_rift"), games=12, seed=3, opponents="self:0.5,past:default:0.2,meta:0.3",
                      max_round=6, out_dir="/nonexistent/sp")
    a, ma = build_jobs(cfg, gd)
    b, mb = build_jobs(cfg, gd)
    assert ma == mb and [j.tag for j in a] == [j.tag for j in b] and [j.config for j in a] == [j.config for j in b]
    assert {m["opponent"] for m in ma} <= {"self", "past:default", "meta"} and len({m["map"] for m in ma}) == 2
    for j, m in zip(a, ma):
        lp = dict(j.players[m["side"]].params)
        assert lp["factory"] == "bloonsim.train.selfplay:player" and lp["sp_preset"] == "selfplay"
        assert lp["shard"].endswith(f"g{m['game']:05d}_s{m['side']}.npz") and j.config.max_round == 6
        op = dict(j.players[1 - m["side"]].params)
        if m["opponent"] == "self":
            assert op["shard"].endswith(f"_s{1 - m['side']}.npz")
        elif m["opponent"] == "past:default":
            assert op["shard"] == "" and op["temperature"] == 0.0
        else:
            assert op["kind"] == "scripted"


def _shards(stats):
    out = {}
    for s in sorted(stats.shards):
        sh = read_shard(s)
        out[Path(s).name] = ({k: v.tolist() for k, v in sorted(sh.arrays.items())}, sh.meta)
    return out


@pytest.mark.needs_game_data
def test_selfplay_run_equal_on_0_and_2_workers_and_in_two_processes(gd, tmp_path):
    from bloonsim.train.selfplay import run

    kw = dict(maps=("park",), games=2, seed=11, opponents="self:0.5,meta:0.5", max_round=5)
    s0 = run(SelfPlayCfg(out_dir=str(tmp_path / "w0"), **kw), workers=0, gd=gd)
    s2 = run(SelfPlayCfg(out_dir=str(tmp_path / "w2"), **kw), workers=2, gd=gd)
    a, b = _shards(s0), _shards(s2)
    assert a and a == b
    assert s0.as_dict()["forks_per_game_by_kind"] == s2.as_dict()["forks_per_game_by_kind"]
    assert all(len(read_shard(p)) > 0 for p in s0.shards)
    first = sorted(s0.shards)[0]
    out3 = tmp_path / "w3"
    code = (f"import sys; sys.path.insert(0, {str(ROOT)!r}); from bloonsim.train.selfplay import SelfPlayCfg, run; "
            f"run(SelfPlayCfg(out_dir={str(out3)!r}, **{kw!r}), workers=0)")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=str(ROOT))
    again = out3 / "shards" / Path(first).name
    assert again.read_bytes() == Path(first).read_bytes()


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_selfplay_run_4_games_round_8(gd, tmp_path):
    from bloonsim.train.selfplay import run

    kw = dict(maps=("park",), games=4, seed=5, opponents="self:0.5,meta:0.5", max_round=8)
    a = _shards(run(SelfPlayCfg(out_dir=str(tmp_path / "w0"), **kw), workers=0, gd=gd))
    b = _shards(run(SelfPlayCfg(out_dir=str(tmp_path / "w2"), **kw), workers=2, gd=gd))
    assert a and a == b


@pytest.mark.needs_game_data
def test_selfplay_preset_threat_thinks_only_at_calendar_rounds(gd):
    """A park match to round 8 (the ``selfplay`` decision player vs ``meta``): every periodic THREAT query is at the
    first decision of a calendar round (4 and 8 here; once each), the rest of the threat forks are rush events'
    re-checks; the counts by query kind are the latency numbers of the report."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.decider import Decider
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.train.selfplay import margin_behaviour

    p0 = Decider.from_preset("selfplay", behaviour=margin_behaviour("default")).build(gd)
    p1 = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=3, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(p0)), Loadout(loadout_towers(p1))))
    m = Match.new(cfg, gd)
    p0.bind_match(m, 0)
    slots = (PlayerSlot(player=p0, decision_period_ticks=6), PlayerSlot(player=p1, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None and m.state.round.current < 9:
        drive(m, slots, 600)
    threat = [t for t in p0.thinks if t.kind == "threat"]
    periodic = [t for t in threat if "rush event" not in t.outcome and "survive" not in t.outcome]
    assert periodic and sorted({t.round for t in periodic}) == [r for r in (4, 8) if r >= 2]
    assert len(periodic) == len({t.round for t in periodic})
    by = {}
    for q in p0.queries:
        by[q["kind"]] = by.get(q["kind"], 0) + int(q["forks"])
    assert by.get("THREAT", 0) <= 2 * 12 + 14 * 2  # two calendar thinks of vuln_forks 12 (+ their fix searches)
    print("selfplay preset to round 8: forks by query kind", dict(sorted(by.items())),
          "thinks", {k: sum(1 for t in p0.thinks if t.kind == k) for k in ("threat", "kill", "curve")},
          "ticks per think", {k: round(float(np.mean([t.ticks for t in p0.thinks if t.kind == k] or [0])), 1)
                              for k in ("threat", "kill", "curve")})


@pytest.mark.needs_game_data
def test_macro_env_branch_forced_and_repeatable(gd):
    from bloonsim.decision.positions import record_streams
    from bloonsim.match.pool import meta_jobs
    from bloonsim.train.env import MacroEnv

    streams = record_streams(meta_jobs(1, maps=("park",), max_round=7, seed=2), workers=0, gd=gd)
    pos = SimpleNamespace(tick=6 * ((streams[0].end_tick * 2 // 3) // 6), source={"index": 0})
    env = MacroEnv(gd)
    a = env.branch(pos, streams, side=0, forced="bank:1", horizon_s=15.0, seeds=(0, 1))
    b = env.branch(pos, streams, side=0, forced="bank:1", horizon_s=15.0, seeds=(0, 1))
    assert [r.as_dict() for r in a] == [r.as_dict() for r in b]
    assert all(r.forced_taken and r.start_tick == pos.tick and r.end_tick > pos.tick for r in a)
    c = env.branch(pos, streams, side=0, forced="line_eco", horizon_s=15.0, seeds=(0,))
    assert c[0].forced_taken and c[0].as_dict() != a[0].as_dict()
