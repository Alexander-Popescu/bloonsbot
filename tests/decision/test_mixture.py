"""The weighted mixture, the pool history and the duplicate test (branch ``train-mixture``;
docs/training/G4_STAGES45_PLAN_2026-10-23.md §3.2, §4.2, §4.3; docs/training/MIXTURE.md).

Schema-2 reads and every ``exploiters`` job byte-equal to main (pinned build_jobs hashes); a planted 3-member mixture
draws by weight per map, the same member for ``(seed, i)`` on two calls and in two processes, and the games' map,
side, seed and jitter equal the ``exploiters`` games; signatures of planted records are stable and find the planted
copy; ``build_mixture`` on the committed stage-1 rows; ``tools/exploitability.py --dry-run --resume`` after a planted
stop gives the uninterrupted report; the pool maintenance (history migration, dedupe from streams); ``tools/mixture.py``.
No match is played (AGENT_RULES §1).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

#: main 337ecc5: sha16 of ``repr(jobs) + repr(metas)`` of ``build_jobs(EvalConfig(bot="meta", opponent=X,
#: maps=("park", "the_rift"), seed=7), gd, 0, 12)``
MAIN_JOBS = {"exploiters:@v0": "b3c4419117a7dd29", "exploiters:@stage1": "be1a4ffeadb9bcf1",
             "exploiters:br_10x": "f3b4fbde3424c0aa", "br": "eaf209827f0d08aa"}
OLD_MEMBERS = {
    "eco_rush": "scripted:pool:eco_rush", "early_rush": "scripted:pool:early_rush",
    "greedy_farm": "scripted:pool:greedy_farm", "meta_v0": "scripted:pool:meta_v0",
    "checkpoint_banker": "scripted:checkpoint_banker", "bank_farmer": "scripted:bank_farmer",
    "br_killfinder": "br:killfinder", "br_killfinder_deep": "br:killfinder,kill_finder_forks=48,kill_period_s=2.0",
    "br_greedy": "br:greedy", "br_greedy_early": "br:greedy,from_round=4,every=2,min_count=2",
    "br_greedy_camo": "br:greedy,camo=1,from_round=8"}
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


def _jobs_sha(jobs, metas) -> str:
    # [dec-aim] MatchConfig.hand_aim (default "auto") postdates the pinned hashes: its repr is dropped, so the hashes
    # still say "the same jobs as main's"
    return hashlib.sha256((repr(jobs) + repr(metas)).replace(", hand_aim='auto'", "").encode()).hexdigest()[:16]


def _schema2(pool: dict) -> dict:
    """The committed pool as main's schema 2 (history, duplicate_of, budget dropped)."""
    out = {"schema": 2, "_doc": [], "members": {}}
    for k, v in pool["members"].items():
        out["members"][k] = {a: b for a, b in v.items() if a not in ("history", "duplicate_of", "budget")}
    return out


def _planted_mixture(tmp_path: Path) -> Path:
    from bloonsim.eval.mixture import Mixture, save_mixture

    return save_mixture(Mixture(name="planted3", champion_id=0, weights=PLANTED, by_map={"park": PLANTED_PARK}),
                        tmp_path / "planted3.json")


# ---------------------------------------------------------------------------------------------------- schema 2 / 3

@pytest.mark.needs_game_data
def test_exploiters_jobs_byte_equal_to_main_and_schema2_reads(gd, tmp_path, monkeypatch) -> None:
    from bloonsim.eval import harness
    from bloonsim.eval.exploit_search import read_pool, write_pool

    for opp, want in MAIN_JOBS.items():
        cfg = harness.EvalConfig(bot="meta", opponent=opp, maps=("park", "the_rift"), seed=7)
        assert _jobs_sha(*harness.build_jobs(cfg, gd, 0, 12)) == want, opp
    committed = Path(harness.EXPLOITERS)
    assert write_pool(tmp_path / "rt.json", read_pool(committed)).read_bytes() == committed.read_bytes()
    pool = read_pool(committed)
    assert pool["schema"] == 3
    s2 = tmp_path / "schema2.json"
    s2.write_text(json.dumps(_schema2(pool)), encoding="utf-8")
    s1 = tmp_path / "schema1.json"
    s1.write_text(json.dumps({"_doc": [], "members": OLD_MEMBERS}), encoding="utf-8")
    cfg = harness.EvalConfig(bot="meta", opponent="exploiters", maps=("park", "the_rift"), seed=7)
    new_all = harness.build_jobs(cfg, gd, 0, 24)
    new_v0 = harness.build_jobs(dataclasses.replace(cfg, opponent="exploiters:@v0"), gd, 0, 24)
    specs = harness.load_exploiters()
    monkeypatch.setattr(harness, "EXPLOITERS", s2)
    assert harness.load_exploiters() == specs
    assert harness.build_jobs(cfg, gd, 0, 24) == new_all
    monkeypatch.setattr(harness, "EXPLOITERS", s1)
    assert harness.build_jobs(cfg, gd, 0, 24) == new_v0  # main's plain exploiters = the v0 tag
    bad = tmp_path / "schema9.json"
    bad.write_text(json.dumps({"schema": 9, "members": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        harness.load_exploiter_entries(bad)


def test_history_keeps_the_stage1_rows() -> None:
    import copy

    from bloonsim.eval.exploit_search import best_member, read_pool
    from bloonsim.eval.harness import EXPLOITERS, load_exploiter_entries
    from bloonsim.eval.mixture import append_history, history_row, migrate_history, same_stats

    rows = load_exploiter_entries()
    measured = sorted(n for n, r in rows.items() if r.get("stats"))
    assert len(measured) == 15 and "br_4x" not in measured
    for n, r in rows.items():
        assert "duplicate_of" in r
        if n not in measured:
            assert not r.get("history")
            continue
        (h,) = r["history"]
        assert same_stats(h, r["stats"]) and h["champion_id"] == r["champion_id"] == 0
        assert (h["seed"], h["maps"], h["commit"], h["source"]) == \
            (7, ["park", "the_rift", "offside", "shipwreck", "hydro_dam"], "9d87cf1", "migrated")
    assert rows["br_10x"]["budget"] == {"forks": 240, "period_s": 1.0}
    assert rows["br_killfinder"]["budget"] == {"forks": 24, "period_s": 3.0} and "budget" not in rows["greedy_farm"]
    assert rows["xs_g3_8"]["budget"] == {"forks": 24, "period_s": 3.0}
    # the migration is idempotent
    members = copy.deepcopy(read_pool(EXPLOITERS)["members"])
    assert migrate_history(members, seed=7, maps=[], commit=None, date=None) == []
    # best_member reads the champion's history rows, not stats (which may be a later champion's)
    assert best_member(rows, 0) == {"name": "br_10x", "lb": rows["br_10x"]["stats"]["wilson"][0], "source": "pool"}
    later = copy.deepcopy(rows)
    st = {"games": 12, "member_wdl": [12, 0, 0], "rate": 1.0, "wilson": [0.75, 1.0], "by_map": {},
          "killing_families": {}}
    append_history(later["br_bank13"], history_row(st, champion_id=1, seed=9, maps=["park"], source="league-measure"))
    assert later["br_bank13"]["champion_id"] == 1 and later["br_bank13"]["stats"]["wilson"] == [0.75, 1.0]
    assert best_member(later, 0)["name"] == "br_10x" and best_member(later, 1) == \
        {"name": "br_bank13", "lb": 0.75, "source": "pool"}
    # a schema-2 row (no history) still counts through stats
    s2 = {"x": {"spec": "br", "champion_id": 0, "stats": {"wilson": [0.5, 0.9]}}}
    assert best_member(s2, 0)["lb"] == 0.5 and best_member(s2, 1)["name"] is None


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


# ---------------------------------------------------------------------------------------------------- tools

def _plain_rep(rep: dict) -> dict:
    """The report as its JSON file holds it, without the command line and the stream paths (they name the run's
    directory)."""
    return json.loads(json.dumps({k: v for k, v in rep.items() if k not in ("command", "streams")}, sort_keys=True,
                                 default=str))


def _ex_argv(tmp_path: Path, name: str, pool: Path, *extra: str) -> list[str]:
    return ["--bot", "search", "--members", "br_bank13,br_trig_tb,checkpoint_banker,xs_g3_8",
            "--maps", "park,the_rift", "--games", "8", "--top", "1", "--top-games", "16", "--seed", "7",
            "--batch", "4", "--out", str(tmp_path / name / "x"), "--streams-out", str(tmp_path / name / "s"),
            "--dry-run", "--pool", str(pool), "--maps-report", "held_out=the_rift", *extra]


@pytest.mark.needs_game_data
def test_exploitability_resume_after_a_planted_stop(gd, tmp_path) -> None:
    import exploitability as ex

    from bloonsim.decision.positions import read_streams, write_streams
    from bloonsim.eval import harness
    from bloonsim.eval.exploit_search import read_pool, write_pool

    def run(name: str, *extra: str) -> dict:
        pool = write_pool(tmp_path / f"{name}.pool.json", read_pool(harness.EXPLOITERS))
        argv = _ex_argv(tmp_path, name, pool, *extra)
        return _plain_rep(ex.run(ex._args(argv), argv=argv, gd=gd, say=lambda _m: None))

    plain = run("plain")
    full = run("full", "--resume")
    assert full == plain  # the batched resumable path = the one-call path
    sp = read_streams(tmp_path / "plain" / "s.streams.pkl")
    assert [s.tag for s in read_streams(tmp_path / "full" / "s.streams.pkl")] == [s.tag for s in sp]
    top = plain["top"]
    assert len(top) == 1 and plain["members"][top[0]]["stats"]["games"] == 16
    blk = plain["blocks"]["held_out"]
    assert blk["maps"] == ["the_rift"] and blk["members"][top[0]]["games"] == 8
    assert blk["best_upper_bound"]["member"] in plain["members"]
    for st in (m["stats"] for m in plain["members"].values()):
        assert len(st["signature"]) == 16 and st["signature_head"][0] == 8
    # the planted stop: one member never started, one stopped after a batch, the top member before its extra games
    d = tmp_path / "full" / "x.members"
    os.remove(d / "checkpoint_banker.json")
    for name, keep in (("br_trig_tb", 4), (top[0], 8)):
        doc = json.loads((d / f"{name}.json").read_text(encoding="utf-8"))
        doc["records"] = doc["records"][:keep]
        (d / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
        write_streams(d / f"{name}.streams.pkl", read_streams(d / f"{name}.streams.pkl")[:keep])
    for f in ("x.json", "x.md", "s.streams.pkl"):
        os.remove(tmp_path / "full" / f)
    pool = write_pool(tmp_path / "again.pool.json", read_pool(harness.EXPLOITERS))
    argv = _ex_argv(tmp_path, "full", pool, "--resume")
    again = _plain_rep(ex.run(ex._args(argv), argv=argv, gd=gd, say=lambda _m: None))
    assert again == plain
    assert [s.tag for s in read_streams(tmp_path / "full" / "s.streams.pkl")] == [s.tag for s in sp]
    # a member file of another configuration is refused
    bad = _ex_argv(tmp_path, "full", pool, "--resume")
    bad[bad.index("--seed") + 1] = "8"
    with pytest.raises(ValueError):
        ex.run(ex._args(bad), argv=bad, gd=gd, say=lambda _m: None)


@pytest.mark.needs_game_data
def test_exploitability_history_and_dedupe_rows(gd, tmp_path) -> None:
    import exploitability as ex

    from bloonsim.eval import harness
    from bloonsim.eval.exploit_search import read_pool, write_pool

    pool = write_pool(tmp_path / "pool.json", read_pool(harness.EXPLOITERS))
    before = read_pool(pool)["members"]
    argv = _ex_argv(tmp_path, "h", pool, "--update-pool", "--dedupe", "--dedupe-min-games", "8", "--champion-id", "4")
    rep = ex.run(ex._args(argv), argv=argv, gd=gd, say=lambda _m: None)
    after = read_pool(pool)
    assert after["schema"] == 3 and rep["champion_id"] == 4
    # planted outcomes depend on the game's seed only: every member played the same games -> one opponent
    assert rep["duplicates"] == {"br_trig_tb": "br_bank13", "checkpoint_banker": "br_bank13", "xs_g3_8": "br_bank13"}
    for n in rep["members"]:
        row = after["members"][n]
        assert len(row["history"]) == len(before[n].get("history") or ()) + 1
        h = row["history"][-1]
        assert h["champion_id"] == 4 and h["source"] == "exploitability" and h["seed"] == 7
        assert h["signature"] == rep["members"][n]["stats"]["signature"] and row["champion_id"] == 4
        assert row["stats"]["wilson"] == h["wilson"] and row["duplicate_of"] == rep["duplicates"].get(n)
        assert row["history"][:-1] == (before[n].get("history") or [])
    assert {k: v for k, v in after["members"].items() if k not in rep["members"]} == \
        {k: v for k, v in before.items() if k not in rep["members"]}
    assert "Duplicates" in (tmp_path / "h" / "x.md").read_text(encoding="utf-8")


def test_pool_maintenance_history_and_stream_dedupe(tmp_path) -> None:
    import exploitability as ex

    from bloonsim.decision.positions import Stream, write_streams
    from bloonsim.eval import harness
    from bloonsim.eval.exploit_search import read_pool, write_pool

    committed = read_pool(harness.EXPLOITERS)
    p = write_pool(tmp_path / "pool.json", {**_schema2(committed), "_doc": committed["_doc"]})
    ex.run(ex._args(["--history", "--measured-commit", "9d87cf1", "--pool", str(p)]), say=lambda _m: None)
    # the committed schema 3 = this migration, but for duplicate_of (written after it by the coordinator's
    # --dedupe --dedupe-streams on the stage-1 streams, which the test does not have)
    def no_dup(members: dict) -> dict:
        return {k: {a: b for a, b in v.items() if a != "duplicate_of"} for k, v in members.items()}

    migrated = read_pool(p)["members"]
    assert no_dup(migrated) == no_dup(committed["members"])
    assert all(v["duplicate_of"] is None for v in migrated.values())
    assert [k for k, v in committed["members"].items() if v.get("duplicate_of")] == ["xs_g1_8"]
    assert read_pool(p)["schema"] == 3
    acts = ((60, 0, "x"),)
    # br_bank15 differs from br_10x in one game of 12 (the stage-1 xs_g1_8 / br_10x case: 59 of 60 streams equal)
    streams = [Stream(config=None, tag=f"{m}|g{i}:park:bot{i % 2}:spec",
                      actions=() if m == "br_bank13" or (m == "br_bank15" and i == 5) else acts,
                      end_tick=500 + i, end_round=9) for m in ("br_10x", "xs_g1_8", "br_bank13", "br_bank15")
               for i in range(12)]
    sp = write_streams(tmp_path / "t.streams.pkl", streams)
    out = ex.run(ex._args(["--dedupe", "--dedupe-streams", str(sp), "--pool", str(p)]), say=lambda _m: None)
    assert out["duplicates"] == {"xs_g1_8": "br_10x"}
    assert {(x["a"], x["b"], x["same"]) for x in out["near_duplicates"]} >= {("br_10x", "br_bank15", 11)}
    rows = read_pool(p)["members"]
    assert rows["xs_g1_8"]["duplicate_of"] == "br_10x" and rows["br_10x"]["duplicate_of"] is None
    assert rows["br_bank13"]["duplicate_of"] is None and rows["br_bank15"]["duplicate_of"] is None
    out = ex.run(ex._args(["--dedupe", "--dedupe-streams", str(sp), "--dedupe-frac", "0.9", "--pool", str(p)]),
                 say=lambda _m: None)
    assert out["duplicates"] == {"br_bank15": "br_10x", "xs_g1_8": "br_10x"}
    assert read_pool(p)["members"]["br_bank15"]["duplicate_of"] == "br_10x"
    with pytest.raises(SystemExit):
        ex._args(["--dedupe"])  # without --members it needs --dedupe-streams


@pytest.mark.needs_game_data
def test_mixture_tool_build_show_check(gd, tmp_path, capsys) -> None:
    import mixture as mt

    from bloonsim.eval import harness
    from bloonsim.eval.exploit_search import read_pool, write_pool

    pool = read_pool(harness.EXPLOITERS)
    pool["members"]["xs_g1_8"]["duplicate_of"] = "br_10x"
    pp = write_pool(tmp_path / "pool.json", pool)
    out = tmp_path / "lg0.json"
    assert mt.main(["build", "--champion", "0", "--name", "lg0", "--meta", "uniform", "--pool", str(pp),
                    "--out", str(out)]) == 0
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["meta"] == "uniform" and len(d["weights"]) == 7 and d["built"]["excluded_duplicates"] == ["xs_g1_8"]
    assert d["built"]["pool_sha16"] == hashlib.sha256(pp.read_bytes()).hexdigest()[:16]
    assert mt.main(["show", str(out)]) == 0
    r = mt.check(str(out), jobs=1000, maps="park,the_rift", seed=1)
    assert r["worst_z"] <= 3.0 and sum(x["count"] for x in r["maps"]["park"].values()) == 500
    assert "worst |z|" in capsys.readouterr().out
