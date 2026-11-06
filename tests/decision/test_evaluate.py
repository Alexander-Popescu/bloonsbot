"""Validation of the adversarial evaluation harness (bloonsim/eval, ROADMAP B5).

Fast: statistics, spec parsing, job determinism, a short meta-vs-easy SPRT run, worker-count independence.
Branch ``act-eval`` (DESIGN "Harness, registry and analysis table"): the behaviour in the bot spec
(``search[:preset]@<behaviour>``, ``EvalConfig.behaviour``), the version stamps of every summary and game record,
``--ablate b:<param>`` pairing, the champion registry round trip, the FEATURE_QUEUE §3 analysis table over every
fixture log, the behaviour comparison on a position set.
Slow (``-m slow`` or ``BLOONSIM_RUN_SLOW=1``): self-play Elo interval covers 0, the best-response opponent finds a
planted weakness.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import sys
from pathlib import Path

import pytest

from bloonsim.eval.harness import (EvalConfig, Jitter, bot_score, build_jobs, evaluate, game_versions, parse_spec,
                                   split_behaviour, stamp_spec, to_markdown, versions_of, with_behaviour)
from bloonsim.eval.stats import SPRT, WDL, elo, elo_of, expected_score, quantiles, wilson

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
FIXTURES = Path(__file__).with_name("fixtures")
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
STAMP_KEYS = {"behaviour_hash", "compute_hash", "opponent_model_hash", "decider_hash", "champion_id"}


@pytest.fixture
def slow_ok(request: pytest.FixtureRequest) -> None:
    if "slow" not in (request.config.getoption("-m", default="") or "") and os.environ.get("BLOONSIM_RUN_SLOW") != "1":
        pytest.skip("slow: run with -m slow or BLOONSIM_RUN_SLOW=1")


@pytest.fixture(scope="module")
def gd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _key(r: dict) -> tuple:
    return (r["index"], r["map"], r["bot_side"], r["seed"], r["winner"], r["end_tick"], r["bot_lives"],
            r["opp_lives"], r["state_hash"], r["score"])


# ---------------------------------------------------------------------------------------------------------------- stats

def test_wilson_and_elo() -> None:
    lo, hi = wilson(50, 100)
    assert lo < 0.5 < hi and abs((lo + hi) / 2 - 0.5) < 1e-12
    assert abs(lo - 0.4038) < 1e-3  # textbook value
    assert wilson(10, 10)[1] == 1.0 and wilson(10, 10)[0] > 0.69
    assert elo_of(0.5) == 0.0 and math.isinf(elo_of(1.0))
    assert abs(elo_of(expected_score(123.0)) - 123.0) < 1e-9
    e = elo(WDL(10, 0, 0))
    assert e["clamped"] and e["hi"] is None and e["lo"] > 0
    e = elo(WDL(30, 10, 30))
    assert abs(e["elo"]) < 1e-9 and e["lo"] < 0 < e["hi"]
    assert quantiles([3, 1, 2]) == [1, 2, 3]


def test_sprt() -> None:
    t = SPRT(0.0, 50.0, 0.05, 0.05)
    lo, hi = t.bounds
    assert abs(lo + hi) < 1e-12 and abs(hi - math.log(19)) < 1e-12
    assert t.decide(WDL(0, 0, 0)) is None
    assert t.decide(WDL(40, 0, 0)) == "H1"
    assert t.decide(WDL(0, 0, 40)) == "H0"
    assert t.decide(WDL(20, 0, 20)) is None or t.decide(WDL(20, 0, 20)) == "H0"
    # a draw is half a win and half a loss
    assert abs(t.llr(WDL(1, 2, 1)) - t.llr(WDL(2, 0, 2))) < 1e-12


def test_bot_score_adjudication() -> None:
    assert bot_score(0, "lives", (5, 0), 0) == (1.0, False)
    assert bot_score(0, "lives", (5, 0), 1) == (0.0, False)
    assert bot_score(None, "limit", (100, 90), 0, "lives") == (1.0, True)
    assert bot_score(None, "limit", (100, 90), 1, "lives") == (0.0, True)
    assert bot_score(None, "limit", (100, 100), 1, "lives") == (0.5, True)
    assert bot_score(None, "limit", (100, 90), 0, "draw") == (0.5, True)
    assert bot_score(None, "both_dead", (0, 0), 0) == (0.5, False)


def test_parse_spec() -> None:
    assert parse_spec("meta") == [("meta", {"kind": "scripted", "strategy": "meta"})]
    assert parse_spec("scripted:pool:eco_rush,build_until_round=5")[0][1] == {
        "kind": "scripted", "strategy": "pool:eco_rush", "build_until_round": 5}
    assert parse_spec("search")[0][1] == {"kind": "search", "preset": "default"}
    assert parse_spec("search:default,kill_lives_margin=0.3")[0][1]["preset"] == "default,kill_lives_margin=0.3"
    assert parse_spec("br")[0][1] == {"kind": "br", "finder": "killfinder"}
    assert parse_spec("br:greedy,camo=1")[0][1] == {"kind": "br", "finder": "greedy", "camo": 1}
    assert parse_spec("br,kill_finder_forks=8")[0][1] == {"kind": "br", "finder": "killfinder",
                                                           "kill_finder_forks": 8}
    ex = parse_spec("exploiters")
    assert len(ex) >= 3 and all(lab.startswith("exploiters:") for lab, _ in ex)
    assert parse_spec("exploiters:eco_rush")[0][1]["strategy"] == "pool:eco_rush"
    assert parse_spec("tests.x:make")[0][1] == {"kind": "factory", "factory": "tests.x:make"}
    with pytest.raises(ValueError):
        parse_spec("nonsense")


def test_analysis_table_renders_every_fixture_decision(tmp_path) -> None:
    import analysis_table as at

    from bloonsim.decision.declog import read_log

    files = sorted(FIXTURES.glob("decisions_*.jsonl*"))
    assert len(files) >= 5
    for path in files:
        recs = read_log(path)
        decs = [r for r in recs if r["type"] == "decision"]
        table = at.rows(recs)
        assert len(table) == len(decs) >= 1, path.name
        assert [r["decision_id"] for r in table] == [d["ids"]["decision_id"] for d in decs]
        for row in table:
            assert all(k in row and str(row[k]) for k, _ in at.COLUMNS), (path.name, row)
        md = at.render(table, "md", header=recs[0])
        assert md.count("\n") == len(table) + 3 and md.splitlines()[2].startswith("| t | r | kill head |")
        txt = at.render(table, "text", width=40)
        assert len(txt.splitlines()) == len(table) + 2 and txt.splitlines()[0].startswith("t ")
        assert len(json.loads(at.render(table, "json"))) == len(table)
    # the fixhold log: the fix hold with its deadline and reason, then the purchase (FEATURE_QUEUE §3 rows)
    table = at.rows(read_log(FIXTURES / "decisions_spend_fixhold.jsonl"))
    assert "hold fix new:Bloonchi $600 until t200" in table[0]["decision"] and "eco held: fix" in table[0]["decision"]
    assert table[0]["fix"].startswith("new:Bloonchi $600 by t212 (hold, threat)") and "1xBFBGroup1" in table[0]["fix"]
    assert "PlaceTower" in table[-1]["line"] and table[-1]["fix"] == "-" and table[-1]["decision"].startswith("bought")
    assert table[0]["powers"] == "TB3(15s) BB3(15s) RHS3" and table[0]["cash"].endswith("us $650 income $300 lives 150")
    # the B3 board: the heads carry the latest think forward with its age, the cash estimate is the belief's
    table = at.rows(read_log(FIXTURES / "decisions_b3_base.jsonl.gz"))
    assert any(r["thinks"].startswith(("kill", "threat")) for r in table)
    assert any("think: " in r["kill"] and "ago)" in r["kill"] for r in table)
    assert any(r["threat"].startswith("unsafe") and "think: armed" in r["threat"] for r in table)
    assert any(r["cash"].startswith("them $") and "banking" in r["cash"] and "(interval)" in r["cash"] for r in table)
    assert all(r["powers"].startswith("TB") for r in table) and all(r["round"] == 10 for r in table)
    out = tmp_path / "table.md"
    assert at.main([str(FIXTURES / "decisions_b3_base.jsonl.gz"), "--last", "5", "--every", "2", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").count("\n") == 5 + 3 + 1


@pytest.mark.needs_game_data
def test_compare_behaviours_on_a_position_set(gd) -> None:
    import replay_decisions as rd

    from bloonsim.decision.behaviour import load_behaviour

    cmp = rd.compare_behaviours("default", "test_alt", ["spend:fixhold", "spend:dropped"], gd)
    assert cmp["hashes"] == {"a": load_behaviour("default").hash, "b": load_behaviour("test_alt").hash}
    c = cmp["counts"]
    # test_alt's eco choice ranks the cheapest send first: a candidate diff on every decision; one choice diff (the
    # eco is held for the fix on every decision but spend:dropped's last, where the fix is dropped and the eco send
    # goes out: Pink vs Red; visible since act-candidates names the emitted MacroAction, not just SendBloons), no
    # verdict and no think diff (no fork on the planted boards)
    assert c["candidates"] == 5 and c["choices"] == 1 and c["verdicts"] == 0 and c["thinks"] == 0
    assert c["only_a"] == 0 and c["only_b"] == 0 and c["status"] == 0
    assert all("eco:PinkGroup1" in d and "eco:RedGroup1" in d for p in cmp["positions"] for d in p["candidates"])
    assert [p["decisions_a"] for p in cmp["positions"]] == [3, 2]
    assert [p["diverged_at"] for p in cmp["positions"]] == [None, "t270"]
    assert "eco:PinkGroup1" in cmp["positions"][1]["choices"][0] and "eco:RedGroup1" in cmp["positions"][1]["choices"][0]
    text = rd.format_comparison(cmp)
    assert "candidates 5" in text and "[candidates] t0 candidates" in text
    same = rd.compare_behaviours("default", "default", ["spend:fixhold"], gd)
    assert all(v == 0 for v in same["counts"].values())
    # --record --behaviour: the position record names the behaviour and its hash, the records stamp it
    recs = rd.record("spend:fixhold", gd, behaviour="test_alt", volatile=True)
    assert recs[0]["position"]["params"]["behaviour"] == "test_alt"
    assert recs[0]["position"]["behaviour_hash"] == load_behaviour("test_alt").hash
    assert recs[0]["versions"]["behaviour_hash"] == load_behaviour("test_alt").hash
    assert recs[0]["match"]["player"] == "search:default@test_alt"


def test_key_family() -> None:
    from bloonsim.eval.players import key_family

    assert key_family("4xZebraGroup1+2xRainbowGroup1|spaced:2|boost:first") == "ZebraGroup+RainbowGroup spaced:2 +boost"
    assert key_family("12xCeramicSpaced1|allout") == "CeramicSpaced"
    assert key_family("ZebraGroup1x4+regrow+boost") == "ZebraGroup regrow +boost"


@pytest.mark.needs_game_data
def test_jobs_deterministic_and_stratified(gd) -> None:
    cfg = EvalConfig(bot="meta", opponent="exploiters", maps=("park", "the_rift"), seed=7)
    a, ma = build_jobs(cfg, gd, 0, 8)
    b, mb = build_jobs(cfg, gd, 0, 8)
    assert a == b and ma == mb
    c, _ = build_jobs(cfg, gd, 4, 4)  # game i does not depend on the batch it is built in
    assert c == a[4:]
    d, _ = build_jobs(dataclasses.replace(cfg, seed=8), gd, 0, 8)
    assert [j.config.seed for j in d] != [j.config.seed for j in a]
    cells = [(m.map_name, m.bot_side) for m in ma[:4]]
    assert sorted(cells) == [("park", 0), ("park", 1), ("the_rift", 0), ("the_rift", 1)]
    for job, m in zip(a, ma):
        bot = job.players[m.bot_side]
        assert 4 <= bot.decision_period_ticks <= 8 and 0 <= bot.decision_offset_ticks < bot.decision_period_ticks
        assert 0 <= bot.reaction_delay_ticks <= 12
        assert dict(bot.params)["strategy"] == "meta"
    assert len({j.players[0].reaction_delay_ticks for j in a}) > 1  # jitter is drawn, not constant


# ---------------------------------------------------------------------------------------------------------------- runs

@pytest.mark.needs_game_data
def test_meta_beats_easy_sprt_h1(gd) -> None:
    cfg = EvalConfig(bot="meta", opponent="easy", maps=("park", "the_rift"), seed=1, max_games=40, batch=8,
                     workers=4, sprt=SPRT(0.0, 100.0, 0.05, 0.05))
    s = evaluate(cfg, gd)
    assert s["sprt"]["decision"] == "H1"
    assert s["games"] < 40  # stopped by the SPRT, at a block boundary
    assert s["games"] % cfg.block == 0
    assert s["overall"]["elo"]["lo"] > 100
    md = to_markdown(s)
    assert "H1" in md and "| park | 0 |" in md


@pytest.mark.needs_game_data
def test_deterministic_and_worker_independent(gd) -> None:
    cfg = EvalConfig(bot="meta", opponent="br:greedy", maps=("park",), seed=3, rounds=9, max_games=4, batch=4,
                     workers=0, sprt_stop=False)
    s0 = evaluate(cfg, gd)
    s2 = evaluate(dataclasses.replace(cfg, workers=2), gd)
    s1 = evaluate(dataclasses.replace(cfg, batch=2, workers=1), gd)
    k0 = [_key(r) for r in s0["records"]]
    assert k0 == [_key(r) for r in s2["records"]] == [_key(r) for r in s1["records"]]
    assert [r["br"] for r in s0["records"]] == [r["br"] for r in s2["records"]]
    other = evaluate(dataclasses.replace(cfg, seed=4), gd)
    assert [r["seed"] for r in other["records"]] != [r["seed"] for r in s0["records"]]


def test_variant_spec_and_pairs() -> None:
    from bloonsim.eval.harness import pair_wdl, variant_spec

    assert variant_spec("search", "belief=ledger") == "search:default,belief=ledger"
    assert variant_spec("search:worst_case", "kill_finder=1") == "search:worst_case,kill_finder=1"
    with pytest.raises(ValueError):
        variant_spec("meta", "belief=ledger")
    with pytest.raises(AttributeError):
        variant_spec("search", "no_such_flag=1")
    from bloonsim.eval.harness import _check_nested

    with pytest.raises(ValueError):
        _check_nested(EvalConfig(bot="search:pool", workers=16))
    _check_nested(EvalConfig(bot="search:pool", workers=0))
    _check_nested(EvalConfig(bot="search", workers=16, ablate="vuln_finder=0"))
    a = [{"score": s} for s in (1.0, 0.0, 0.5, 1.0)]
    b = [{"score": s} for s in (1.0, 1.0, 0.0, 0.5)]
    assert pair_wdl(a, b) == WDL(1, 1, 2)


@pytest.mark.needs_game_data
def test_ablation_pairs_identical_games(gd) -> None:
    # a no-op override (the preset's own name) must reproduce every game exactly: the pairing is on identical draws
    cfg = EvalConfig(bot="search:off", opponent="easy", maps=("park",), seed=5, rounds=6, max_games=2, batch=2,
                     workers=2, sprt_stop=False, ablate="name=off")
    s = evaluate(cfg, gd)
    (ab,) = s["ablations"]
    assert ab["variant"] == "search:off,name=off"
    assert [_key(r) for r in s["records"]] == [_key(r) for r in ab["records"]]
    # a behaviour parameter (b:) pairs the games exactly as a SearchConfig field does (same draws, same games)
    s2 = evaluate(dataclasses.replace(cfg, ablate="name=off;kill_save_payouts=0;b:kill_save_payouts=0"), gd)
    assert len(s2["ablations"]) == 3 and [_key(r) for r in s2["records"]] == [_key(r) for r in s["records"]]
    assert ab["pairs"]["d"] == 2 and ab["mean_score_diff"] == 0.0
    ab_b = s2["ablations"][2]
    assert ab_b["variant"] == "search:off,b:spend.kill_save_payouts=0"
    assert [_key(r) for r in ab_b["records"]] == [_key(r) for r in s["records"]] and ab_b["pairs"]["d"] == 2
    md = to_markdown(s)
    assert "Ablation" in md
    # version stamps: the summary names the bot's behaviour / compute / opponent model / decider / engine / champion,
    # every game record carries the hashes of the bot as it played that game
    v = s["versions"]
    assert v["bot"]["behaviour"] == "default" and v["bot"]["champion_id"] == 0 and v["bot"]["preset"] == "off"
    assert STAMP_KEYS <= set(v["bot"]) and v["engine_hash"] and v["code_commit"] and v["opponent"]["kind"] == "scripted"
    assert "Versions: behaviour `default`" in md and "(champion 0)" in md and f"engine `{v['engine_hash']}`" in md
    for r in s["records"]:
        assert set(r["versions"]) == STAMP_KEYS and r["versions"]["behaviour_hash"] == v["bot"]["behaviour_hash"]
        assert r["versions"]["champion_id"] == 0
        assert r["versions"]["compute_hash"] == game_versions(cfg.bot_spec, r["jitter"]["bot"][2])["compute_hash"]
    vb = ab_b["variant_summary"]["versions"]["bot"]
    assert vb["behaviour_hash"] != v["bot"]["behaviour_hash"] and vb["champion_id"] is None
    assert vb["behaviour"] == "default+spend.kill_save_payouts=0"
    assert all(r["versions"]["behaviour_hash"] == vb["behaviour_hash"] for r in ab_b["records"])
    assert s2["ablations"][1]["variant_summary"]["versions"]["bot"]["behaviour_hash"] == vb["behaviour_hash"]
    # the behaviour in the spec: the variant keeps it, the summary names it
    s3 = evaluate(dataclasses.replace(cfg, bot="search:off@test_alt", ablate="name=off"), gd)
    assert s3["ablations"][0]["variant"] == "search:off,name=off@test_alt"
    assert s3["versions"]["bot"]["behaviour"] == "test_alt" and s3["config"]["bot_spec"] == "search:off@test_alt"
    assert all(r["versions"]["behaviour_hash"] == s3["versions"]["bot"]["behaviour_hash"] for r in s3["records"])
    s4 = evaluate(dataclasses.replace(cfg, ablate=None, behaviour="test_alt"), gd)
    assert s4["config"]["bot_spec"] == "search:off@test_alt" and s4["versions"]["bot"] == s3["versions"]["bot"]
    assert [_key(r) for r in s4["records"]] == [_key(r) for r in s3["records"]]


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_self_play_elo_covers_zero(gd, slow_ok) -> None:
    cfg = EvalConfig(bot="meta", opponent="meta", maps=("park", "the_rift"), seed=1, max_games=48, batch=48,
                     sprt_stop=False)
    s = evaluate(cfg, gd)
    e = s["overall"]["elo"]
    assert s["games"] == 48
    assert e["lo"] < 0 < e["hi"]
    assert 0 < s["overall"]["rate"]["w"] < 48  # jitter makes the mirror non-deterministic across games


@pytest.mark.slow
@pytest.mark.needs_game_data
def test_best_response_finds_planted_weakness(gd, slow_ok) -> None:
    # planted weakness: the meta build order cut after round 5 (no defence for the mid game)
    # opponent: the exact kill finder aimed at the bot's board
    weak = EvalConfig(bot="scripted:meta,build_until_round=5", opponent="br", maps=("park", "the_rift"),
                      seed=1, max_games=8, batch=8, sprt_stop=False)
    s = evaluate(weak, gd)
    ex = s["exploitability"]
    assert ex is not None and ex["games"] == 8 and ex["finders"] == ["killfinder"]
    assert ex["br_wins"] >= 7
    assert ex["lethal_found_frac"] >= 0.5  # the finder predicted a robust kill in most games
    assert ex["kill_frac"] >= 0.5  # and the bot died to one of its rushes
    assert ex["killed_by"]  # the killing rush families are named
    assert ex["first_lethal_round_q"][1] <= 16  # the hole is found in the mid game, where it was planted
    # the full meta build holds the same opponent better, and its first predicted kill comes later
    full = evaluate(dataclasses.replace(weak, bot="meta"), gd)
    fx = full["exploitability"]
    assert fx["kill_frac"] < ex["kill_frac"]
    assert full["overall"]["rate"]["score"] > s["overall"]["rate"]["score"]
    assert fx["first_lethal_round_q"][1] > ex["first_lethal_round_q"][1]


def test_jitter_defaults() -> None:
    j = Jitter()
    assert j.period[0] <= j.period[1] and j.delay[0] <= j.delay[1] and j.latency_s == (0.0, 0.0)
