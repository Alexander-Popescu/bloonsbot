"""The harness's scorecard at round R (``EvalConfig.score_round`` / ``--score-round``, ``bloonsim/eval/harness.py``
"Scorecard", ``match.pool.scorecard_of``): off by default (no ``scorecard`` key anywhere), a short in-process game with
it set (the shape, the round it is taken at, ``ended_before`` when the game ends first, the game itself unchanged),
and the aggregation (:func:`scorecard_summary`, :func:`scorecard_pairs`, the markdown) on hand-made records."""

from __future__ import annotations

import pytest

from bloonsim.eval.harness import (SCORECARD_FIELDS, EvalConfig, evaluate, fmt_scorecard, scorecard_pairs,
                                   scorecard_summary, to_markdown)

SEAT_KEYS = {"alive", "lives", "cash", "income", "tower_value", "towers", "tiers"}


@pytest.fixture(scope="module")
def cgd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _cfg(**kw) -> EvalConfig:
    return EvalConfig(**{**dict(bot="meta", opponent="easy", maps=("park",), seed=5, rounds=3, max_games=2, batch=2,
                                workers=0, sprt_stop=False), **kw})


@pytest.fixture(scope="module")
def plain(cgd):
    return evaluate(_cfg(), cgd)


@pytest.fixture(scope="module")
def at2(cgd):
    return evaluate(_cfg(score_round=2), cgd)


@pytest.mark.needs_game_data
def test_no_scorecard_without_the_option(plain) -> None:
    assert plain["config"]["score_round"] is None
    assert all("scorecard" not in r for r in plain["records"])
    assert "scorecard" not in plain
    assert "Scorecard" not in to_markdown(plain)


@pytest.mark.needs_game_data
def test_scorecard_at_round_and_ended_before(cgd, plain, at2) -> None:
    s = at2
    assert s["games"] == 2
    for r, p in zip(s["records"], plain["records"]):
        c = r["scorecard"]
        assert set(c) == {"score_round", "round", "tick", "ended_before", "bot", "opp"}
        assert (c["score_round"], c["round"], c["ended_before"]) == (2, 2, False)
        assert 0 < c["tick"] < r["end_tick"]
        for seat in ("bot", "opp"):
            assert set(c[seat]) == SEAT_KEYS
            assert c[seat]["alive"] is True and c[seat]["lives"] > 0
            assert c[seat]["towers"] >= 1 and c[seat]["tower_value"] > 0  # meta / easy build in round 1
            assert c[seat]["income"] >= 0 and c[seat]["cash"] >= 0
        # stopping at the round boundary does not change the game
        assert {k: v for k, v in r.items() if k != "scorecard"} == p
    assert s["scorecard"]["games"] == 2 and s["scorecard"]["score_round"] == 2
    assert s["scorecard"]["ended_before"] == 0 and s["scorecard"]["survival"] == 1.0
    assert s["scorecard"]["both_alive"] == 2 and s["scorecard"]["bot_dead_before"] == s["scorecard"]["opp_dead_before"] == 0
    assert "Scorecard at round 2" in to_markdown(s)

    late = evaluate(_cfg(score_round=10), cgd)  # the 3-round games end before round 10: their final state
    for r in late["records"]:
        c = r["scorecard"]
        assert c["ended_before"] is True and c["score_round"] == 10
        assert c["round"] == r["end_round"] < 10 and c["tick"] == r["end_tick"]
        assert c["bot"]["lives"] == r["bot_lives"] and c["opp"]["lives"] == r["opp_lives"]
    assert late["scorecard"]["ended_before"] == 2
    lc = late["scorecard"]  # each seat's dead-before count is its not-alive games among those
    assert lc["bot_dead_before"] == sum(not r["scorecard"]["bot"]["alive"] for r in late["records"])
    assert lc["opp_dead_before"] == sum(not r["scorecard"]["opp"]["alive"] for r in late["records"])


def _card(bot: dict, opp: dict, ended: bool = False) -> dict:
    base = {"alive": True, "lives": 100, "cash": 0.0, "income": 250.0, "tower_value": 0.0, "towers": 0, "tiers": 0}
    return {"scorecard": {"score_round": 14, "round": 14, "tick": 1000, "ended_before": ended,
                          "bot": {**base, **bot}, "opp": {**base, **opp}}}


def test_aggregation_on_hand_made_records() -> None:
    recs = [_card({"lives": 90, "cash": 500.0, "income": 400.0, "tower_value": 3000.0, "towers": 3, "tiers": 4},
                  {"lives": 100, "cash": 100.0, "income": 300.0, "tower_value": 2000.0, "towers": 2, "tiers": 2}),
            _card({"lives": 0, "alive": False, "income": 250.0}, {"lives": 50}, ended=True),
            _card({"lives": 80, "income": 600.0, "towers": 1}, {"lives": 20, "income": 200.0, "alive": True}),
            {"score": 1.0},  # a record without a scorecard is left out
            _card({"lives": 100, "income": 900.0}, {"lives": 0, "alive": False}, ended=True)]  # the rushed pro
    s = scorecard_summary(recs)
    assert s["games"] == 4 and s["score_round"] == 14 and s["ended_before"] == 2
    assert (s["bot_dead_before"], s["opp_dead_before"]) == (1, 1)
    assert (s["bot_alive"], s["opp_alive"], s["both_alive"]) == (3, 3, 2)
    assert s["survival"] == pytest.approx(3 / 4) and s["opp_survival"] == pytest.approx(3 / 4)
    assert set(s["diff"]) == set(SCORECARD_FIELDS)
    # over the two games with both alive only (games 1 and 3): lives -10, +60; income +100, +400; cash +400, 0;
    # tower_value +1000, 0; towers 1, 1; tiers 2, 0
    assert s["diff"]["lives"] == {"mean": pytest.approx(25.0), "median": 25.0}
    assert s["diff"]["income"] == {"mean": pytest.approx(250.0), "median": 250.0}
    assert s["diff"]["cash"] == {"mean": pytest.approx(200.0), "median": 200.0}
    assert s["diff"]["tower_value"]["mean"] == pytest.approx(500.0)
    assert s["diff"]["towers"] == {"mean": pytest.approx(1.0), "median": 1.0}
    assert s["diff"]["tiers"] == {"mean": pytest.approx(1.0), "median": 1.0}
    assert scorecard_summary([{"score": 0.5}]) is None
    none_alive = scorecard_summary([recs[1], recs[4]])  # every game has a dead seat: no field statistics
    assert none_alive["both_alive"] == 0 and all(v is None for v in none_alive["diff"].values())
    assert "| income | - | - |" in fmt_scorecard(none_alive)

    # the variant on the same games: survives game 1 (bot dead in the base), income difference +100 / +50 / +200
    var = [_card({"income": 300.0}, {"income": 300.0}),  # income diff 0 (base +100): worse
           _card({"income": 300.0}, {"income": 250.0}),  # alive (base dead): better; diff +50 (base 0): better
           _card({"income": 600.0}, {"income": 200.0}),  # equal on both
           {"score": 1.0}]
    p = scorecard_pairs(recs, var)
    assert p["games"] == 3
    assert p["survival"] == {"better": 1, "equal": 2, "worse": 0}
    assert {k: p["income_diff"][k] for k in ("better", "equal", "worse")} == {"better": 1, "equal": 1, "worse": 1}
    assert p["income_diff"]["mean"] == pytest.approx((-100 + 50 + 0) / 3)
    assert scorecard_pairs([{"score": 1.0}], [{"score": 1.0}]) is None

    md = fmt_scorecard(s)
    assert md[1].startswith("Scorecard at round 14 (4 games, 2 ended before the round: bot dead before it in 1, "
                            "opponent in 1): bot alive 3/4 (75%), opponent alive 3/4;")
    assert md[1].endswith("bot minus opponent over the 2 games with both alive at the round:")
    assert "| field | mean diff (n=2) | median diff (n=2) |" in md
    assert "| income | +250.0 | +250.0 |" in md and "| lives | +25.0 | +25.0 |" in md
    assert fmt_scorecard(None) == []


@pytest.mark.needs_game_data
def test_markdown_ablation_lines(at2) -> None:
    s = at2
    cp = scorecard_pairs(s["records"], s["records"])
    assert cp["survival"] == {"better": 0, "equal": 2, "worse": 0} and cp["income_diff"]["mean"] == 0.0
    ab = {"flag": "x=1", "variant": "meta", "variant_summary": s, "sprt": s["sprt"], "pairs": {"w": 0, "d": 2, "l": 0},
          "pair_elo": s["overall"]["elo"], "mean_score_diff": 0.0, "mean_score_diff_ci": [0.0, 0.0],
          "scorecard_pairs": cp}
    md = to_markdown({**s, "ablations": [ab]})
    assert "Scorecard at round 2 (2 games" in md and "variant minus opponent over the 2 games" in md
    assert "Scorecard pairs (variant vs bot on the same 2 games): survival better / equal / worse 0 / 2 / 0" in md
