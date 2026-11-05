"""[T2] The pro response set of the kill finder's defender and the drip rule (OVERHAUL_PLAN_2026-11-05 T2)."""

from types import SimpleNamespace

import pytest

from bloonsim.decision import humanreact as HR
from bloonsim.decision.killfinder import KillFinder, _insert_event

TABLE = {"schema": HR.RESPONSE_SCHEMA, "burst_window_ticks": 1922, "classes": {
    "BWZ": [[500.0, ["Bloonchipper", "IceTower"], [[100, "upgrade", "Bloonchipper", 1, ""]], "m1", 0, False],
            [5000.0, ["Bloonchipper"], [[50, "place", "Bloonchipper", -1, ""]], "m2", 0, False],
            [600.0, ["Ninja"], [[80, "upgrade", "Ninja", 0, ""]], "m3", 0, False],
            [550.0, ["Bloonchipper"], [], "m4", 3, False]],
    "Blimp": [[700.0, ["DartMonkey"], [[10, "power", "", -1, "TowerPower_Boost"]], "m5", 0, False]]}}


def test_select_responses_nearest_cash_and_loadout_first_and_no_empty():
    got = HR.select_responses(TABLE, "BWZ", 520.0, ("Bloonchipper", "IceTower"), n=2)
    assert got == [[[100, "upgrade", "Bloonchipper", 1, ""]], [[80, "upgrade", "Ninja", 0, ""]]]
    # a class with fewer non-empty rows than n pools every class
    assert len(HR.select_responses(TABLE, "Blimp", 700.0, (), n=4)) == 4


def test_response_sets_per_class_and_pooled():
    rs = HR.response_sets(TABLE, 520.0, ("Bloonchipper",), n=2)
    assert set(rs) == {"BWZ", "Blimp", ""}
    assert all(len(v) == 2 for v in rs.values())
    assert HR.response_sets(None, 1.0) == {}


def test_response_entry_ops():
    assert HR.response_entry({"type": "UpgradeTower", "tick": 120, "tower_type": "Ninja", "path": 1}, 100) == \
        [20, "upgrade", "Ninja", 1, ""]
    assert HR.response_entry({"type": "SellTower", "tick": 100, "tower_type": "BananaFarm"}, 100)[1] == "sell_eco"
    assert HR.response_entry({"type": "SellTower", "tick": 100, "tower_type": "Ninja"}, 100) is None
    assert HR.response_entry({"type": "SetTargeting", "tick": 100}, 100) is None


def test_insert_event_keeps_the_pending_part_sorted():
    ev = [(5, 0, 0, None, "a"), (10, 1, 0, None, "b"), (30, 2, 0, None, "c")]
    _insert_event(ev, 1, (20, 9, 0, None, "x"))
    assert [e[4] for e in ev] == ["a", "b", "x", "c"]


def test_drip_rule_and_pro_sets_without_a_base():
    kf = KillFinder.__new__(KillFinder)
    kf.burst_window = 1922
    kf.pro_responses = {"": ((("1",),),) * 4}
    kf.reactions = ("sell_buy", "income")
    assert kf.is_drip(SimpleNamespace(purchase_ticks=(0, 11, 2736)))
    assert not kf.is_drip(SimpleNamespace(purchase_ticks=(0, 130)))
    kf.burst_window = None
    assert not kf.is_drip(SimpleNamespace(purchase_ticks=(0, 99999)))
    assert kf.pro_sets() == tuple((f"pro:{i}", "income") for i in range(4))


def test_committed_table_loads():
    t = HR.load_responses()
    if t is None:
        pytest.skip("human_responses.json absent")
    assert t["schema"] == HR.RESPONSE_SCHEMA and t["burst_window_ticks"] > 0
    assert sum(len(v) for v in t["classes"].values()) > 1000


@pytest.mark.parametrize("name,key,drip", [("m6:t9804", "20xBlackSpaced1+4xWhiteSpaced1|human|boost:first", True),
                                           ("m6:t14576", "6xZebraSpaced1+c+r|human|boost:first", False)])
def test_m6_kill_orders_are_not_robust_against_the_pro_responses(name, key, drip):
    lp = pytest.importorskip("tests.decision._live_positions")
    try:
        pos = lp.position(name)
    except Exception as e:  # noqa: BLE001 - the session is absent on this machine
        pytest.skip(f"{name}: {e}")
    from bloonsim.analysis._core import get_gd
    from bloonsim.decision.rushes import lattice_for_state

    fork, gd = pos.state, (getattr(pos, "gd", None) or get_gd(None))  # the match's own game data (ruleset)
    cash, income = float(fork.players[0].cash), float(fork.players[0].income)
    plan = None
    for c in (cash, 1560, 2970):
        lat = lattice_for_state(fork, 0, gd, cash=c, income=income, spacing_options="human,allout,spaced:2",
                                horizon_s=6.0, max_pairs=8, order="pro", boost_variants=True)
        plan = next((p for p in lat.plans(4096) if p.key == key), None)
        if plan is None:
            plan = next((q for p0 in lat.plans(4096) for q in lat.siblings(p0) if q.key == key), None)
        if plan is not None:
            break
    if plan is None:
        pytest.skip(f"{key} not in the lattice")
    reacts = ("tower_boost", "red_hot_spikes", "sell_buy", "income", "powers", "abilities")
    kf = KillFinder(fork, 1, gd, sim_s=60.0, reactions=reacts, attacker_cash=cash, reaction_delay=72,
                    robust_mode="single")
    assert kf.is_drip(plan) is drip
    f0 = kf.run(plan, ())
    assert f0.verdict == "kill"
    verdicts = [kf.run(plan, rs, leak_hint=f0.leak_tick).verdict for rs in kf.pro_sets()]
    assert len(verdicts) >= 4 and any(v != "kill" for v in verdicts)
