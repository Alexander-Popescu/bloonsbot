"""The pro timing tables of the live bot's human-timing layer (``tools/timing_tables.py`` ->
``bloonsim/decision/human_timing.json``, ``docs/strategy/results/pro_timing_2026-11-01.md``): each table's
quantiles on a hand-built record, and the committed file's schema."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "timing_tables.py"
_spec = importlib.util.spec_from_file_location("_t_timing_tables", _TOOL)
TT = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(TT)

_QKEYS = {"p10", "p25", "p50", "p75", "p90", "mean", "n"}


def _send(tick, bloonset, bloon, cost, eco):
    return {"p": 0, "tick": tick, "cost": cost, "eco": eco, "income_before": 300.0, "cash_before": 2500.0,
            "bloon": bloon, "bloonset": bloonset, "camo": False, "regen": False, "r": 5, "dt": 100}


def _act(p, tick, typ, r=5, **kw):
    return {"p": p, "tick": tick, "type": typ, "r": r, **kw}


def _rec(mid="M1", room="ZOMG Superdome"):
    """Player 0 rushes player 1 with one MOAB at tick 1000 (window 1001..2801), then sends eco: three Red groups
    12 ticks apart and a Blue group 276 ticks later."""
    sends = [_send(1000, "MOABGroup1", "MOAB", 2000.0, 0.0), _send(3000, "RedGroup1", "Red", 25.0, 1.0),
             _send(3012, "RedGroup1", "Red", 25.0, 1.0), _send(3024, "RedGroup1", "Red", 25.0, 1.0),
             _send(3300, "BlueGroup1", "Blue", 50.0, 2.0)]
    actions = [
        _act(0, 500, "PlaceTower", r=1, tower=0, tower_type="BananaFarm"),
        _act(0, 530, "UpgradeTower", r=1, tower=0, tower_type="BananaFarm"),
        _act(0, 600, "PlaceTower", r=1, tower=1, tower_type="MonkeyFarmer"),  # never upgraded
        # the defender's window: spends at 1061 / 1091 / 1151 / 1391 -> gaps 0.5, 1.0, 4.0 s
        _act(1, 1061, "PlaceTower", tower=0, tower_type="DartlingGun"),
        _act(1, 1091, "UpgradeTower", tower=0, tower_type="DartlingGun"),
        _act(1, 1151, "UpgradeTower", tower=0, tower_type="DartlingGun"),
        _act(1, 1160, "TowerCommand", tower=0, tower_type="DartlingGun"),  # control input, not a spend
        _act(1, 1271, "ActivatePower", power="EconomyPower_EcoBoost", category="Economy"),  # not defensive
        _act(1, 1391, "UseAbility", tower=0, tower_type="DartlingGun"),
        # outside the window
        _act(1, 3000, "PlaceTower", tower=1, tower_type="TackTower"),
        _act(1, 3120, "UpgradeTower", tower=1, tower_type="TackTower"),
    ]
    return {"match_id": mid, "map": "park", "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": room}, "ticks": [0, 20000], "rules": [], "sides": ["left", "right"],
            "players": [{"slot": 0, "powers": []}, {"slot": 1, "powers": []}],
            "sends": sends, "lives": {"0": [[0, 150]], "1": [[0, 150]]}, "actions": actions}


_AIMS = [{"tick": t, "player": 1, "type": "SetAimPoint", "args": {"tower_id": -1, "x": x, "y": y}}
         for t, x, y in ((1100, 0.0, 0.0), (1112, 3.0, 4.0), (1124, 6.0, 8.0), (2000, 6.0, 20.0))]
_AIMS.append({"tick": 2100, "player": 1, "type": "SetAimPoint", "args": {"tower_id": 7, "x": 0.0, "y": 0.0}})


def test_tables_on_a_planted_record():
    data = TT.build([_rec(), _rec("X1", room="MOAB Pit")], lambda mid: _AIMS if mid == "M1" else None)
    assert data["meta"]["matches"] == 1  # MOAB Pit is not a pro room

    sg = data["spend_gaps_in_rush"]
    blimp = sg["classes"]["Blimp"]
    assert set(sg["classes"]) == {"Blimp"} and set(blimp) == _QKEYS
    assert blimp["n"] == 3 and blimp["p50"] == 1.0
    assert blimp["p10"] == pytest.approx(0.6) and blimp["p90"] == pytest.approx(3.4)  # numpy linear
    assert sg["all"] == blimp
    # outside: player 0's 500 / 530 / 600 (0.5 s, 1.167 s), player 1's 3000 / 3120 (2.0 s)
    assert sg["outside_rush"]["n"] == 3 and sg["outside_rush"]["p50"] == pytest.approx(1.167)

    pu = data["place_to_first_upgrade"]
    assert pu["towers"]["MonkeyFarmer"] == {"n": 0, "placed": 1, "upgraded_share": 0.0}
    assert pu["towers"]["TackTower"]["p50"] == 2.0 and pu["towers"]["DartlingGun"]["p50"] == 0.5
    assert pu["all"]["n"] == 3 and pu["all"]["p50"] == 0.5 and pu["all"]["upgraded_share"] == 0.75

    eco = data["eco_sends"]
    assert eco["eco_sends"] == 4  # the MOAB is not an eco send
    assert eco["gap_same_set"]["n"] == 2 and eco["gap_same_set"]["p50"] == 0.2
    assert eco["gap_different_set"]["n"] == 1 and eco["gap_different_set"]["p50"] == 4.6
    assert eco["burst_share"] == 0.75 and eco["gap_under_burst_share"] == pytest.approx(0.6667, abs=1e-4)

    aim = data["aim"]
    d = aim["towers"]["DartlingGun"]
    assert aim["available"] and aim["unmatched_messages"] == 1
    assert d["towers"] == 1 and d["aim_messages"] == 4 and d["aimed_share"] == 1.0
    minutes = (20000 - 1061) / 60.0 / 60.0
    assert d["per_minute"]["p50"] == pytest.approx(round(4 / minutes, 3))
    assert d["gestures_per_minute"]["p50"] == pytest.approx(round(2 / minutes, 3))
    assert d["move_px"]["n"] == 3 and d["move_px"]["p50"] == 5.0 and d["move_px"]["p90"] == pytest.approx(10.6)
    assert d["gesture_px"]["n"] == 1 and d["gesture_px"]["p50"] == 12.0
    assert d["messages_per_gesture"]["p50"] == 2.0 and d["gesture_s"]["p50"] == pytest.approx(0.2)
    assert aim["towers"]["MortarTower"]["towers"] == 0 and aim["towers"]["MortarTower"]["per_minute"] is None


def test_no_inputs_means_no_aim_table():
    data = TT.build([_rec()])
    assert data["aim"]["available"] is False and data["aim"]["towers"]["DartlingGun"]["aim_messages"] == 0


def test_committed_file_schema():
    data = json.loads(TT.OUT_FILE.read_text(encoding="utf-8"))
    meta = data["meta"]
    assert meta["schema"] == TT.SCHEMA and meta["version"] == TT.VERSION and meta["matches"] > 200
    sections = ("spend_gaps_in_rush", "place_to_first_upgrade", "eco_sends", "aim",
                # version 2 (live-human-timing): the executor's per-input gaps and the placement scatter
                "send_bursts", "placement", "upgrade", "pairs", "reaction", "powers", "placement_scatter", "executor",
                "rate_caps")  # [live-caps-pro] the pro rate caps (an addition)
    assert set(meta["keys"]) == set(sections) and set(data) == {"meta", *sections}
    for k, src in meta["executor_sources"].items():  # every executor table names the measured row it is
        assert k in data["executor"] and data["executor"][k]["source"] == src["source"]
        assert len(data["executor"][k]["q"]) == len(TT.GRID)
    rows = [data["spend_gaps_in_rush"]["all"], data["spend_gaps_in_rush"]["outside_rush"],
            *data["spend_gaps_in_rush"]["classes"].values(), data["place_to_first_upgrade"]["all"],
            data["eco_sends"]["gap_same_set"], data["eco_sends"]["gap_different_set"]]
    for r in rows:
        assert _QKEYS <= set(r) and r["n"] > 0
        assert r["p10"] <= r["p25"] <= r["p50"] <= r["p75"] <= r["p90"]
    assert set(data["spend_gaps_in_rush"]["classes"]) >= {"RBG", "YP", "BWZ", "Blimp"}
    assert 0.0 < data["eco_sends"]["burst_share"] <= 1.0
    if data["aim"]["available"]:
        assert set(data["aim"]["towers"]) == set(TT.AIM_TOWERS)


# ---- version 2 (live-human-timing) ----
def test_fast_mode_splits_a_click_run_from_the_waits():
    import numpy as np

    rng = np.random.default_rng(3)
    fast = np.round(np.exp(rng.normal(np.log(11.0), 0.2, 3000)))  # ~0.18 s clicks
    slow = np.round(np.exp(rng.normal(np.log(300.0), 0.8, 1000)))  # ~5 s waits
    fit = TT.fast_mode(list(fast) + list(slow))
    assert 20 <= fit["cutoff_ticks"] <= 80 and 0.7 <= fit["share"] <= 0.8
    assert fit["fast_median_s"] == pytest.approx(11.0 / 60.0, rel=0.05)
    assert TT.fast_mode([10.0] * 5) is None


def test_burst_upgrade_and_reaction_tables_on_a_planted_record():
    rec = _rec()
    # a nine-send burst of one set, 11 ticks apart, then a different set
    rec["sends"] += [_send(5000 + 11 * i, "PinkGroup1", "Pink", 30.0, 1.5) for i in range(9)]
    rec["sends"] += [_send(5200, "BlackGroup1", "Black", 60.0, 2.5)]
    rec["sends"].sort(key=lambda s: s["tick"])
    sb = TT.send_bursts([rec])
    assert sb["runs_ge_9"] == 1 and sb["nine_sends_s"]["p50"] == pytest.approx(88 / 60.0, abs=1e-3)
    up = TT.upgrade_gaps([rec])
    assert up["same_path"]["all"]["n"] == 1 and up["same_path"]["all"]["p50"] == pytest.approx(1.0)  # 1091 -> 1151
    rt = TT.reaction_times([rec])
    r = rt["reaction"]["first_input"]["classes"]["Blimp"]
    assert r["n"] == 1 and r["p50"] == pytest.approx((1061 - 1001) / 60.0)  # first spawn = send tick + 1
    assert rt["powers"]["all"]["power_share"] == 0.0  # the eco power is not defensive
    pairs = TT.pair_gaps([rec])
    assert pairs["PlaceTower->UpgradeTower"]["all"]["n"] >= 2


def test_placement_scatter_recovers_a_planted_spread():
    import numpy as np

    rng = np.random.default_rng(5)
    recs = []
    for m in range(160):
        acts = []
        for cx, cy in ((40.0, 60.0), (120.0, 200.0), (200.0, 100.0)):  # three spots, sigma 1.5
            x, y = rng.normal(cx, 1.5), rng.normal(cy, 1.5)
            acts.append({"p": 0, "tick": 100, "type": "PlaceTower", "tower_type": "DartMonkey", "x": x, "y": y})
        acts.append({"p": 0, "tick": 100, "type": "PlaceTower", "tower_type": "DartMonkey",
                     "x": rng.uniform(0, 240), "y": rng.uniform(0, 320)})  # background
        recs.append({"match_id": f"M{m}", "map": "park", "actions": acts, "players": [{"name": f"P{m}"}, {}]})
    sc = TT.placement_scatter(recs, lambda t: 16.0)
    assert sc["small"]["sigma"] == pytest.approx(1.5, rel=0.15)
    assert sc["small"]["radial_p50"] == pytest.approx(1.1774 * sc["small"]["sigma"], rel=1e-3)
