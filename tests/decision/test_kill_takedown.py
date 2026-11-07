"""[takedown] e10_match14_ceramic: four 1xBFB kill orders ($10,000; t24072 / t25341 / t27096 / t28045) were judged
robust 145/145 by every reaction set; each time he placed a Buccaneer at the spawn, took it to 0-4 (sold a 2-0 farm
for the first), fired the harpoon (slot 3) and sold the ship ~100 ticks later: 0 lives. The ``takedown`` defender set
(killfinder.TAKEDOWN_TOWERS) plays that cycle; t24072 (his cash $3,000+) must come out held by it, and a loadout
without a takedown tower has no such set."""

from __future__ import annotations

import pytest

from tests.conftest import game_data_path

TRACE = (game_data_path("live_sessions") / "e10_match14_ceramic" / "traces" / "validation"
         / "btdb_20261105_145045_battle_sands_Arena_m1.btrace")
GATE = 24072


def _plan():  # noqa: ANN202
    from tests.decision._kill_plans import plan_from_dict

    return plan_from_dict({"key": "1xBFBSpaced1|human|boost:first", "composition": [["BFBSpaced1", 1]],
                           "purchase_ticks": [GATE], "boost_tick": GATE, "first_spawn_tick": GATE,
                           "boost": "first", "spacing": "human", "tick0": GATE, "cost": 2500.0})


def test_plan_from_dict_rebuilds_the_logged_plan() -> None:
    """(from tests/decision/test_kill_truth.py at bbeff39a; the tool is archived, the helper is _kill_plans)"""
    from tests.decision._kill_plans import plan_from_dict

    pl = {"key": "2xBlackSpaced1+1xZebraSpaced1+c+r|human|boost:first", "boost": "first", "boost_tick": 100,
          "composition": [["BlackSpaced1", 2], ["ZebraSpaced1+c+r", 1]], "cost": 300.0, "first_spawn_tick": 150,
          "fraction": 1.0, "level": 0, "purchase_ticks": [101, 112, 123], "rbe": 99, "spacing": "human",
          "tick0": 100}
    p = plan_from_dict(pl)
    assert p.key == pl["key"]
    assert [s.key for s in p.sends] == ["BlackSpaced1", "BlackSpaced1", "ZebraSpaced1+c+r"]
    assert p.purchase_ticks == (101, 112, 123) and p.boost_tick == 100 and p.tick0 == 100
    with pytest.raises(ValueError):
        plan_from_dict({**pl, "purchase_ticks": [101]})


def test_takedown_sets_need_the_tower() -> None:
    from types import SimpleNamespace

    from bloonsim.decision.killfinder import KillFinder

    kf = KillFinder.__new__(KillFinder)
    kf.gd = SimpleNamespace(towers={"MonkeyBuccaneer": 1, "MonkeyApprentice": 1})
    kf._requested, kf.places = ("income",), True
    kf.defender_towers = ("MonkeyApprentice", "BananaFarm", "MonkeyBuccaneer", "MonkeyAce")
    assert kf.takedown_sets() == (("takedown",),)
    kf.defender_towers = ("MonkeyApprentice", "BananaFarm", "MonkeyAce")
    assert kf.takedown_sets() == ()


@pytest.mark.skipif(not TRACE.is_file(), reason="live session e10_match14_ceramic absent (git-ignored)")
def test_takedown_holds_t24072_bfb() -> None:
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.trace.position import position_at

    pos = position_at(TRACE, GATE)
    plan = _plan()
    kf = KillFinder(pos.fork(), pos.opponent, pos.gd, sim_s=60.0, reactions=("income", "tower_boost"),
                    robust_mode="single")
    try:
        assert ("takedown",) in kf.robust_sets()
        frozen = kf.run(plan, ())
        td = kf.run(plan, ("takedown",))
    finally:
        kf.close()
    assert frozen.verdict == "kill"
    assert td.verdict == "held", (td.verdict, td.lives_taken, td.choices)
    assert any(c.startswith("takedown:fire") for _, c in td.choices), td.choices
