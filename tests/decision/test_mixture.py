"""The weighted mixture and the duplicate test (``bloonsim/eval/mixture.py``).

A planted 3-member mixture draws by weight per map, the same member for ``(seed, i)`` on two calls and in two
processes, and the games' map, side, seed and jitter equal the ``exploiters`` games; signatures of planted records
are stable and find the planted copy; ``build_mixture`` on the committed stage-1 rows. No match is played.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]

PLANTED = {"br_10x": 0.5, "br_bank18": 0.3, "br_killfinder": 0.2}
PLANTED_PARK = {"br_10x": 0.1, "br_bank18": 0.1, "br_killfinder": 0.8}


@pytest.fixture(scope="module")
def gd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _planted_mixture(tmp_path: Path) -> Path:
    from bloonsim.eval.mixture import Mixture, save_mixture

    return save_mixture(Mixture(name="planted3", champion_id=0, weights=PLANTED, by_map={"park": PLANTED_PARK}),
                        tmp_path / "planted3.json")


# ---------------------------------------------------------------------------------------------------- the draw

@pytest.mark.needs_game_data
def test_mixture_draws_by_weight_per_map(gd, tmp_path) -> None:
    from bloonsim.eval import harness
    from bloonsim.eval.mixture import file_sha16, load_mixture, mixture_spec

    path = _planted_mixture(tmp_path)
    m = load_mixture(path)
    spec = mixture_spec(m)
    assert spec == f"mixture:{path.resolve()}" and m.members == sorted(PLANTED)
    assert [lab for lab, _ in harness.parse_spec(spec)] == [f"exploiters:{k}" for k in sorted(PLANTED)]
    cfg = harness.EvalConfig(bot="meta", opponent=spec, maps=("park", "the_rift"), seed=5)
    n = 2000
    _, metas = harness.build_jobs(cfg, gd, 0, n)
    for mp, table in (("park", PLANTED_PARK), ("the_rift", PLANTED)):
        games = [g for g in metas if g.map_name == mp]
        assert len(games) == n // 2
        for k, w in table.items():
            c = sum(1 for g in games if g.opponent == f"exploiters:{k}")
            sigma = math.sqrt(len(games) * w * (1 - w))
            assert abs(c - len(games) * w) <= 2 * sigma, (mp, k, c, len(games) * w)
    # the same (seed, i): the same member on two calls; map, side, seed, jitter = the exploiters game of that index
    _, again = harness.build_jobs(cfg, gd, 0, 40)
    assert again == metas[:40]
    _, ex = harness.build_jobs(dataclasses.replace(cfg, opponent="exploiters:@stage1"), gd, 0, 40)
    for a, b in zip(metas, ex):
        assert (a.index, a.map_name, a.bot_side, a.seed, a.jitter, a.latency_s) == \
            (b.index, b.map_name, b.bot_side, b.seed, b.jitter, b.latency_s)
    # ... and in a second process
    code = ("import sys; from bloonsim.data.gamedata import load_game_data; from bloonsim.eval import harness; "
            f"c = harness.EvalConfig(bot='meta', opponent={spec!r}, maps=('park', 'the_rift'), seed=5); "
            "print(','.join(m.opponent for m in harness.build_jobs(c, load_game_data(), 0, 40)[1]))")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(ROOT),
                         timeout=300)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().split(",") == [g.opponent for g in metas[:40]]
    # the summary's opponent stamp
    v = harness.versions_of(cfg)["opponent"]
    assert v["kind"] == "mixture" and v["name"] == "planted3" and v["mixture_sha16"] == file_sha16(m)
    assert v["members"] == [f"exploiters:{k}" for k in sorted(PLANTED)] and len(v["members_sha16"]) == 16
    # a mixture naming a member the pool lacks is refused
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**m.to_dict(), "weights": {"nope": 1.0}, "by_map": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        harness.parse_spec(f"mixture:{bad}")


def test_mixture_file_and_draw_function(tmp_path) -> None:
    from bloonsim.eval.mixture import Mixture, load_mixture, save_mixture

    p = _planted_mixture(tmp_path)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["schema"] == 1 and d["weights"] == PLANTED and d["by_map"] == {"park": PLANTED_PARK}
    m = load_mixture(p)
    assert load_mixture(str(p)).to_dict() == m.to_dict() and save_mixture(m, tmp_path / "b.json").read_bytes() == \
        p.read_bytes()
    # cumulative draw over the sorted members: br_10x [0, .5), br_bank18 [.5, .8), br_killfinder [.8, 1)
    assert [m.draw("the_rift", u) for u in (0.0, 0.49, 0.5, 0.79, 0.8, 0.999999)] == [0, 0, 1, 1, 2, 2]
    assert [m.draw("park", u) for u in (0.05, 0.15, 0.25, 0.99)] == [0, 1, 2, 2]
    z = Mixture(name="z", champion_id=None, weights={"a": 0.0, "b": 1.0})
    assert {z.draw(None, u / 10) for u in range(10)} == {1}
    with pytest.raises(ValueError):
        Mixture(name="bad", champion_id=0, weights={"a": 0.5})
    with pytest.raises(ValueError):
        Mixture(name="bad", champion_id=0, weights={"a": 1.0}, by_map={"park": {"b": 1.0}})
    with pytest.raises(ValueError):
        Mixture.from_dict({**m.to_dict(), "schema": 2})


# ---------------------------------------------------------------------------------------------------- signatures

def _records(n: int, seed: int) -> list[dict]:
    return [{"index": i, "map": "park", "bot_side": i % 2, "winner": (i + seed) % 2, "reason": "lives",
             "end_tick": 1000 + 37 * i + seed, "end_round": 10 + i % 7, "bot_lives": 0, "opp_lives": 50 + i,
             "score": 0.0} for i in range(n)]


def test_game_signature_and_duplicates() -> None:
    from bloonsim.eval.mixture import (common_signature, find_duplicates, game_signature, game_tuple, head_signature,
                                       near_duplicates, stream_records)

    a = _records(20, 1)
    assert game_tuple(a[3]) == [3, 0, "lives", 1112, 13, [0, 53]]
    s = game_signature(a)
    assert s == game_signature(list(reversed(a))) == game_signature([dict(r) for r in a]) and len(s) == 16
    assert s == "%s" % game_signature(a)  # stable across calls
    copy_ = [dict(r) for r in a]
    one_off = [dict(r) for r in a]
    one_off[7]["end_tick"] += 1
    other = _records(20, 2)
    assert game_signature(one_off) != s and head_signature(one_off, 7) == head_signature(a, 7)
    assert common_signature(a, a[:12]) == (12, game_signature(a[:12]), game_signature(a[:12]))
    key = [0, 7, ["park"]]
    group = {"br_10x": {"key": key, "records": a}, "xs_g1_8": {"key": key, "records": copy_},
             "xs_near": {"key": key, "records": one_off}, "zz_other": {"key": key, "records": other},
             "elsewhere": {"key": [1, 7, ["park"]], "records": copy_}}
    added = {"xs_g1_8": "2026-10-22", "xs_near": "2026-10-23"}
    assert find_duplicates(group, added=added) == {"xs_g1_8": "br_10x"}
    near = near_duplicates(group)
    assert {(x["a"], x["b"], x["same"]) for x in near} == {("br_10x", "xs_g1_8", 20), ("br_10x", "xs_near", 19),
                                                            ("xs_g1_8", "xs_near", 19)}
    assert find_duplicates(group, added=added, exact=False) == {"xs_g1_8": "br_10x", "xs_near": "br_10x"}
    # the older member is the canonical one, whatever the names
    assert find_duplicates({"aa_new": {"key": key, "records": a}, "zz_old": {"key": key, "records": copy_}},
                           added={"aa_new": "2026-11-01"}) == {"aa_new": "zz_old"}
    # fewer common games than min_games: not compared
    assert find_duplicates({"p": {"key": key, "records": a[:11]}, "q": {"key": key, "records": a}}) == {}
    # streams: equal action streams are one opponent
    acts = ((60, 0, ("a", 1)), (120, 1, ("b", 2)))
    streams = [SimpleNamespace(tag=f"{mem}|g{i}:park:bot{i % 2}:spec", actions=acts if mem != "c" or i else (),
                               end_tick=100 + i, end_round=5) for mem in ("a", "b", "c") for i in range(12)]
    recs = stream_records(streams)
    assert sorted(recs) == ["a", "b", "c"] and [r["index"] for r in recs["a"]] == list(range(12))
    g = {k: {"key": ["streams"], "records": v} for k, v in recs.items()}
    assert find_duplicates(g) == {"b": "a"}


# ---------------------------------------------------------------------------------------------------- meta-solver

def test_build_mixture_on_the_stage1_rows() -> None:
    import copy

    from bloonsim.eval.harness import load_exploiter_entries
    from bloonsim.eval.mixture import build_mixture

    from bloonsim.eval.mixture import load_mixture

    rows = load_exploiter_entries()
    # §5.1 step 0 (the coordinator's --dedupe --dedupe-frac 0.95 on the stage-1 streams, 59 of 60 games equal)
    assert rows["xs_g1_8"]["duplicate_of"] == "br_10x" and rows["br_10x"]["duplicate_of"] is None
    assert all(r["duplicate_of"] is None for n, r in rows.items() if n != "xs_g1_8")
    # without the mark the duplicate would be weighted twice; with it (the committed pool) it is excluded
    nd = copy.deepcopy(rows)
    nd["xs_g1_8"]["duplicate_of"] = None
    assert "xs_g1_8" in build_mixture(nd, 0, name="t").weights
    assert "xs_g1_8" in build_mixture(rows, 0, name="t", exclude_duplicates=False).weights
    dd = rows
    m = build_mixture(dd, 0, name="lg_t")
    active = ["br_10x", "br_bank18", "br_bank22", "br_killfinder", "br_killfinder_deep", "br_trig_tb", "xs_g3_8"]
    assert m.members == active and m.built["active"] == active and m.built["excluded_duplicates"] == ["xs_g1_8"]
    assert round(sum(m.weights.values()), 6) == 1.0 and m.weights["br_killfinder"] >= 0.15
    assert max(m.weights, key=lambda k: m.weights[k]) == "br_10x"
    # lb weights before the yardstick floor: eps / n + (1 - eps) lb / sum lb; br_killfinder (lb 0.18 < floor) is in
    # as the yardstick only
    lbs = {k: dd[k]["stats"]["wilson"][0] for k in active}
    raw = {k: 0.2 / 7 + 0.8 * v / sum(lbs.values()) for k, v in lbs.items()}
    scale = (1 - 0.15) / (1 - raw["br_killfinder"])
    for k in active:
        want = 0.15 if k == "br_killfinder" else raw[k] * scale
        assert abs(m.weights[k] - want) <= 2e-6, k
    assert m.by_map == {}  # only br_10x has >= 12 games per map
    m4 = build_mixture(dd, 0, name="t4", min_cell_games=4)
    assert sorted(m4.by_map) == sorted(["park", "the_rift", "offside", "shipwreck", "hydro_dam"])
    assert all(round(sum(t.values()), 6) == 1.0 for t in m4.by_map.values())
    assert max(m4.by_map["hydro_dam"], key=lambda k: m4.by_map["hydro_dam"][k]) == "br_10x"
    # lg0: uniform over the same active set
    lg0 = build_mixture(dd, 0, name="lg0", meta="uniform")
    assert lg0.members == active and all(abs(w - 1 / 7) <= 1e-6 for w in lg0.weights.values())
    assert round(sum(lg0.weights.values()), 6) == 1.0 and lg0.by_map == {}
    # the committed generation-0 reference mixture is that one: 7 members, uniform, the duplicate excluded
    c = load_mixture("lg0")
    assert c.name == "lg0" and c.meta == "uniform" and c.champion_id == 0 and len(c.members) == 7
    assert c.members == active and c.weights == lg0.weights and c.by_map == {}
    assert c.built["excluded_duplicates"] == ["xs_g1_8"] and c.built["active"] == active
    # include: the newest members whatever their bound (br_4x has no row yet)
    mi = build_mixture(dd, 0, name="ti", include=("br_4x",))
    assert "br_4x" in mi.members and mi.weights["br_4x"] == min(mi.weights.values())
    with pytest.raises(NotImplementedError):
        build_mixture(dd, 0, meta="nash")
    with pytest.raises(ValueError):
        build_mixture(dd, 0, include=("nope",))
    with pytest.raises(ValueError):
        build_mixture(dd, 5, yardstick=None)  # nothing measured against champion 5
