"""Real-match dataset: tables, priors and storage on synthetic match records (no trace needed)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from bloonsim.trace import dataset as DS
from bloonsim.trace import dataset_tables as DT


def _send(p, tick, r, dt, bloon="Red", count=8, cost=25.0, eco=1.0, camo=False, regen=False, head=None, end=None,
          wid=0, income=250.0, cash=500.0):
    return {"tick": tick, "p": p, "r": r, "dt": dt, "bloonset": f"{bloon}Group1", "bloon": bloon, "count": count,
            "interval": 0.1, "camo": camo, "regen": regen, "cost": cost, "eco": eco, "arrive": tick + 1,
            "head": tick + 1 if head is None else head, "end": tick + 60 if end is None else end, "queue_pos": 0,
            "wave_id": wid, "cash_before": cash, "income_before": income}


def _record(mid="m1", map_name="park", ruleset="Default"):
    """Two players, rounds 1-3 (starts 360, 1500, 3000). Player 0 rushes 10 Yellows in round 2 (cost 750 >= income
    250 and >= 250), player 1 places a tower 120 ticks after the first rush bloon spawns and loses 5 lives."""
    sends = [_send(0, 1600 + 20 * i, 2, 100 + 20 * i, bloon="Yellow", count=5, cost=75.0, eco=3.0, wid=i)
             for i in range(10)]
    sends += [_send(1, 400, 1, 40, wid=50), _send(1, 3100, 3, 100, wid=51)]  # eco sends, not rushes
    sends.sort(key=lambda s: s["tick"])
    actions = [
        {"tick": 500, "p": 0, "r": 1, "dt": 140, "type": "PlaceTower", "tower": 0, "tower_type": "BananaFarm",
         "x": 10.0, "y": 20.0},
        {"tick": 520, "p": 1, "r": 1, "dt": 160, "type": "PlaceTower", "tower": 0, "tower_type": "NinjaMonkey",
         "x": 50.0, "y": 60.0},
        {"tick": 900, "p": 0, "r": 1, "dt": 540, "type": "PlaceTower", "tower": 1, "tower_type": "DartMonkey",
         "x": 30.0, "y": 40.0},
        {"tick": 1000, "p": 0, "r": 1, "dt": 640, "type": "UpgradeTower", "tower": 0, "tower_type": "BananaFarm",
         "path": 1, "tier": 1, "tiers": [0, 1], "upgrade": "Increased Production"},
        {"tick": 1601 + 120, "p": 1, "r": 2, "dt": 221, "type": "PlaceTower", "tower": 1, "tower_type": "GlueGunner",
         "x": 70.0, "y": 80.0},
        {"tick": 1900, "p": 1, "r": 2, "dt": 400, "type": "ActivatePower", "power": "TowerPower_Boost",
         "category": "Tower"},
        {"tick": 1650, "p": 0, "r": 2, "dt": 150, "type": "ActivatePower", "power": "BloonPower_Boost",
         "category": "Bloon"},
    ]
    actions.sort(key=lambda a: a["tick"])
    rs = {str(p): {"1": {"tick": 360, "cash": 900.0, "income": 250.0, "lives": 150, "board_spent": 0, "towers": 0,
                         "farms": 0},
                   "2": {"tick": 1500, "cash": 700.0, "income": 260.0, "lives": 150, "board_spent": 500, "towers": 2,
                         "farms": 1 - p},
                   "3": {"tick": 3000, "cash": 300.0, "income": 280.0, "lives": 150 - 5 * p, "board_spent": 900,
                         "towers": 2, "farms": 1 - p}} for p in (0, 1)}
    return {
        "schema": DS.SCHEMA, "schema_version": DS.SCHEMA_VERSION, "match_id": mid, "kind": "battles_tv",
        "map": map_name, "sides": ["left", "right"], "mode": "Arena", "ruleset": ruleset, "rules": [],
        "spectating": True, "tick_offset": 1, "ticks": [1, 4000],
        "players": [{"slot": 0, "side": "left", "towers": ["BananaFarm", "DartMonkey"], "powers": ["BloonPower_Boost"]},
                    {"slot": 1, "side": "right", "towers": ["NinjaMonkey", "GlueGunner"],
                     "powers": ["TowerPower_Boost"]}],
        "rounds": [{"round": 1, "start": [360, 360]}, {"round": 2, "start": [1500, 1500]},
                   {"round": 3, "start": [3000, 3000]}],
        "series": {"0": [], "1": []}, "round_state": rs,
        "lives": {"0": [[1, 150]], "1": [[1, 150], [1800, 147], [1850, 145]]},
        "actions": actions, "sends": sends,
        "counts": {"0": {"2": {"HoverCollect": 7, "CollectAt": 1}}, "1": {}},
        "result": {"final_lives": [150, 145], "final_round": 3, "winner": None, "ended": "trace_end", "leader": 0},
        "derive_notes": [], "fingerprint": {"inputs_sha256": "x", "actions_sha256": "y", "sends_sha256": "z"},
        "source": {"trace": mid + ".btrace", "format_version": 3},
    }


def test_family_and_buckets():
    assert DT.family_of("ZOMG") == "Blimp" and DT.family_of("Zebra") == "BWZ" and DT.family_of("Pink") == "YP"
    assert DT.round_bucket(13) == "11-15" and DT.round_bucket(40) == "31+"
    assert DT.income_bucket(250) == "<300" and DT.income_bucket(650) == "500-800"
    assert DT.cash_bucket(5000) == ">=4000"


def test_rush_event_composition_lives_and_reaction():
    ev = DT.rush_events(_record())
    assert len(ev) == 1
    e = ev[0]
    assert (e["sender"], e["defender"], e["round"], e["sends"]) == (0, 1, 2, 10)
    assert e["family"] == "YP" and e["cost"] == 750.0 and e["composition"] == {"YellowGroup1": 10}
    assert e["boosted"]  # the sender's Bloon power at 1650 lies inside the rush
    assert (e["lives_before"], e["lives_after"], e["lives_lost"], e["held"]) == (150, 145, 5, False)
    assert e["first_spawn"] == 1601
    assert e["reaction_delay"] == 120  # the GlueGunner placement
    assert e["power_delay"] == 1900 - 1601
    assert [r["type"] for r in e["response"]] == ["PlaceTower", "ActivatePower"]


def test_rush_threshold_follows_income():
    rec = _record()
    for s in rec["sends"]:
        s["income_before"] = 1000.0  # 750 < 1.0 x income: no longer a rush
    assert DT.rush_events(rec) == []


def test_tables_group_by_ruleset_and_skip_non_human():
    a, b, c = _record("a"), _record("b", ruleset="Speed_Bananza"), _record("c")
    c["kind"] = "sandbox"
    t = DT.build_tables([a, b, c])
    assert sorted(t["groups"]) == ["Arena/Default", "Arena/Speed_Bananza"]
    g = t["groups"]["Arena/Default"]
    assert g["matches"] == ["a"]
    st = g["send_timing"]["park"]["2"]
    assert st["sends"] == 10 and st["sender_rounds"] == 2 and st["first_dt"]["p50"] == 100
    assert st["spacing"]["p50"] == 20 and st["boosted_frac"] == 1.0
    assert g["openings"]["park"]["keys"] == {"BananaFarm>DartMonkey": 1, "NinjaMonkey>GlueGunner": 1}
    assert g["powers"]["powers"]["TowerPower_Boost"]["n"] == 1
    assert g["eco"]["park"]["3"]["lives"]["p50"] == 147.5
    fp = {x["slot"]: x for x in g["farms"]["players"]}
    assert fp[0]["farms"] == 1 and fp[0]["farm_tiers"] == ["0/1"] and fp[1]["farms"] == 0
    assert g["reaction"]["delay"]["n"] == 1


def test_priors_rates_sum_to_one_and_back_off():
    recs = [_record("a"), _record("b")]
    t = DT.build_tables(recs)
    pr = DT.build_priors(recs, t)
    g = pr["groups"]["Arena/Default"]
    assert g["rush_rate"]["r=2"] == {"exposure": 4, "rushes": {"YP": 2}}
    assert g["rush_rate"]["all"]["exposure"] == 12
    op = DT.OpponentPriors(g, "Arena/Default")
    p = op.p_rush(2, income=250, cash=700, alpha=0.5, min_exposure=4)
    assert abs(sum(p.values()) - 1.0) < 1e-12
    # cell rb=1-5|inc=<300|cash=500-1500 has 8 sender-rounds (rounds 1-2; round 3 starts with cash 300), 2 YP rushes
    assert g["rush_rate"]["rb=1-5|inc=<300|cash=500-1500"]["exposure"] == 8
    assert p["YP"] == pytest.approx((2 + 0.5) / (8 + 0.5 * 8))
    assert op.reaction_delay(0.5) == 120.0
    # 2 of 4 openings, two keys seen + one unseen outcome, smoothing 0.5
    assert op.opening_frequencies("park")["BananaFarm>DartMonkey"] == pytest.approx(2.5 / 5.5)
    rng = np.random.default_rng(0)
    assert op.sample_reaction_delay(rng) is not None


def test_store_roundtrip_manifest_and_independent_counts(tmp_path):
    rec = _record()
    rec["actions"] += [dict(s, type="SendBloons") for s in rec["sends"]]
    src = tmp_path / "m1.btrace"
    src.write_bytes(b"trace bytes")
    inputs = {"format": "bloonsim-timed-actions", "version": 1, "tower_ref": "placement_ordinal", "actions": [],
              "notes": []}
    rec["fingerprint"]["inputs_sha256"] = DS.sha256_json(inputs)
    ds = tmp_path / "ds"
    DS.store(ds, rec, inputs, src)
    DS.store(ds, rec, inputs, src)  # replaces, does not duplicate
    assert [r["match_id"] for r in DS.load_matches(ds)] == ["m1"]
    man = DS.load_manifest(ds)
    assert man["matches"]["m1"]["source_sha256"] == DS.sha256_file(src)
    assert json.loads((ds / "inputs" / "m1.json").read_text())["format"] == "bloonsim-timed-actions"
    ic = DS.independent_counts(rec)
    assert ic["0"] == {"derived_sends": 10, "queue_sends": 10, "identical": True}


def test_round_of_and_coverage():
    assert DS.round_of({1: 360, 2: 1500}, 1600) == (2, 100)
    assert DS.round_of({1: 360, 2: 1500}, 100) == (0, -260)
    recs = [_record()]
    cov = DT.coverage(recs, DT.build_tables(recs))
    assert cov["maps"]["park"]["matches"] == 1 and "park" not in cov["missing_maps"]
    assert cov["groups"]["Arena/Default"]["rush_events"] == 1
