"""Validation of the adversarial evaluation harness (bloonsim/eval, ROADMAP B5).

Fast: statistics, spec parsing, job determinism, a short meta-vs-easy SPRT run, worker-count independence.
Slow (``-m slow`` or ``BLOONSIM_RUN_SLOW=1``): self-play Elo interval covers 0, the best-response opponent finds a
planted weakness.
"""

from __future__ import annotations

import dataclasses
import math
import os

import pytest

from bloonsim.eval.harness import EvalConfig, Jitter, bot_score, build_jobs, evaluate, parse_spec, to_markdown
from bloonsim.eval.stats import SPRT, WDL, elo, elo_of, expected_score, quantiles, wilson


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


def test_key_family() -> None:
    from bloonsim.eval.players import key_family

    assert key_family("4xZebraGroup1+2xRainbowGroup1|spaced:2|boost:first") == "ZebraGroup+RainbowGroup spaced:2 +boost"
    assert key_family("12xCeramicSpaced1|allout") == "CeramicSpaced"
    assert key_family("ZebraGroup1x4+regrow+boost") == "ZebraGroup regrow +boost"


@pytest.mark.needs_game_data
def test_best_response_modes(gd) -> None:
    from bloonsim.eval.killfinder import GreedyKillFinder
    from bloonsim.eval.players import BestResponsePlayer, build_inner
    from bloonsim.eval.harness import player_spec

    kf = build_inner(player_spec(parse_spec("br,kill_finder_forks=8")[0][1], 6, 0, 0), gd)
    assert isinstance(kf, BestResponsePlayer) and kf.finder is None and kf.mode == "killfinder"
    assert kf.scfg.kill_finder and kf.scfg.attack and not kf.scfg.defence and kf.scfg.kill_finder_forks == 8
    assert not kf.cfg.rushes and not kf.scfg.vuln_finder and kf.scfg.kill_save_payouts == 0
    from bloonsim.decision.player import ScriptedBasePlayer

    assert isinstance(kf, ScriptedBasePlayer)  # its defence is the base script (unchanged by the spend decision)
    with pytest.raises(ValueError):
        build_inner(player_spec(parse_spec("br:legacy")[0][1], 6, 0, 0), gd)  # removed 2026-10-19
    gr =build_inner(player_spec(parse_spec("br:greedy")[0][1], 6, 0, 0), gd)
    assert isinstance(gr.finder, GreedyKillFinder) and not gr.scfg.attack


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
    s2 = evaluate(dataclasses.replace(cfg, ablate="name=off;kill_save_payouts=0"), gd)
    assert len(s2["ablations"]) == 2 and [_key(r) for r in s2["records"]] == [_key(r) for r in s["records"]]
    assert ab["pairs"]["d"] == 2 and ab["mean_score_diff"] == 0.0
    assert "Ablation" in to_markdown(s)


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
