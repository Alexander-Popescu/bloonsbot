"""Real-match dataset on the three Battles TV traces: concrete counts of the extracted records, the independent
send cross-check, derived tables, and a simulator replay of the stored inputs (spectator mode)."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.conftest import require_trace, trace_path

MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
SWAMP = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
PARK = trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace")

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    from bloonsim.trace import dataset as DS

    ds = tmp_path_factory.mktemp("real_matches")
    recs = {}
    for p in (MINE, PARK):
        if p.exists():
            recs[p.stem] = DS.ingest(p, ds)
    return ds, recs


def _rec(dataset, path):
    require_trace(path)
    return dataset[1][path.stem]


def _types(rec):
    return Counter((a["p"], a["type"]) for a in rec["actions"])


def test_mine_record(dataset):
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT

    rec = _rec(dataset, MINE)
    assert (rec["kind"], rec["map"], rec["mode"], rec["ruleset"]) == ("battles_tv", "mine", "Arena", "Default")
    assert rec["tick_offset"] == 1 and rec["ticks"] == [1, 21249]
    assert len(rec["rounds"]) == 19 and rec["rounds"][1] == {"round": 2, "start": [1543, 1543]}
    assert len(rec["actions"]) == 245 and len(rec["sends"]) == 180
    t = _types(rec)
    assert (t[(0, "SendBloons")], t[(1, "SendBloons")]) == (48, 132)
    assert (t[(0, "PlaceTower")], t[(1, "PlaceTower")], t[(0, "UpgradeTower")], t[(1, "UpgradeTower")]) == (6, 5, 20, 21)
    a0 = rec["actions"][0]
    assert (a0["tick"], a0["p"], a0["tower_type"], a0["r"], a0["dt"]) == (504, 1, "NinjaMonkey", 1, 144)
    # player 1's Range Boost is not in player 0's loadout: tracker only on the mirror (RUNBOOK §4)
    rb = [a for a in rec["actions"] if a["type"] == "ActivatePower" and a["p"] == 1]
    assert [(a["tick"], a["power"], a.get("tracker_only")) for a in rb] == [(21218, "TowerPower_RangeBoost", True)]
    assert rec["result"] == {"final_lives": [65, 47], "final_round": 19, "winner": None, "ended": "trace_end",
                             "leader": 0}
    ic = DS.independent_counts(rec)
    assert ic["0"]["identical"] and ic["1"]["identical"]
    ev = DT.rush_events(rec)
    assert len(ev) == 15
    # round 18: player 0's Ceramic + regrow MOAB rush with a Bloon Boost takes player 1 from 125 to 47 lives
    e = next(e for e in ev if e["round"] == 18 and e["sender"] == 0 and e["cost"] == 3150.0)
    assert e["boosted"] and (e["lives_before"], e["lives_after"]) == (125, 47) and e["family"] == "Ceramic"


def test_park_record_and_round_13_rush(dataset):
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT

    rec = _rec(dataset, PARK)
    assert (rec["map"], rec["ruleset"], len(rec["rounds"])) == ("park", "Default", 20)
    assert len(rec["actions"]) == 402 and len(rec["sends"]) == 292
    t = _types(rec)
    assert (t[(0, "SendBloons")], t[(1, "SendBloons")], t[(1, "SetTargeting")]) == (243, 49, 4)
    assert rec["actions"][0]["tower_type"] == "MonkeyFarmer" and rec["actions"][0]["tick"] == 297
    pw = [(a["tick"], a["p"], a["power"]) for a in rec["actions"] if a["type"] == "ActivatePower"]
    assert pw[0] == (1965, 0, "TrackPower_MonkeyAcid") and len(pw) == 8
    assert rec["result"]["final_lives"] == [139, 1] and rec["result"]["leader"] == 0
    assert all(v["identical"] for v in DS.independent_counts(rec).values())
    ev = DT.rush_events(rec)
    assert len(ev) == 13
    r13 = [e for e in ev if e["round"] == 13]
    assert len(r13) == 1
    e = r13[0]
    assert (e["sender"], e["family"], e["cost"], e["composition"], e["held"]) == (0, "BWZ", 2420.0,
                                                                                  {"ZebraGroup1": 11}, True)
    assert e["reaction_delay"] == 310 and e["response"][0]["tower_type"] == "GlueGunner"


def test_tables_and_priors_over_mine_and_park(dataset):
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT

    require_trace(MINE)
    require_trace(PARK)
    recs = DS.load_matches(dataset[0])
    tables = DT.build_tables(recs)
    g = tables["groups"]["Arena/Default"]
    assert len(g["rushes"]) == 28 and len(g["reaction"]["samples"]) == 28
    assert g["send_timing"]["*"]["2"]["sends"] == 24 and g["send_timing"]["*"]["2"]["sender_rounds"] == 4
    assert g["openings"]["park"]["keys"] == {"BananaFarm>NinjaMonkey>MonkeyFarmer": 1,
                                             "MonkeyFarmer>BananaFarm>DartlingGun": 1}
    pri = DT.build_priors(recs, tables)["groups"]["Arena/Default"]
    assert pri["rush_rate"]["all"]["exposure"] == 78  # 2 matches x 2 players x (19 or 20) rounds
    op = DT.OpponentPriors(pri, "Arena/Default")
    assert abs(sum(op.p_rush(13, income=550, cash=2000).values()) - 1.0) < 1e-12
    assert op.reaction_delay(0.5) == pytest.approx(296.5)


def test_park_stored_inputs_replay_in_spectator_mode(dataset):
    """The stored inputs reproduce the trace in the simulator (spectator mode) over the first 3000 ticks, exactly as
    the freshly derived inputs do (the full park replay first diverges at trace tick 16158, a Dartling projectile)."""
    from bloonsim.trace import dataset as DS

    rec = _rec(dataset, PARK)
    rep = DS.validate(rec, dataset[0], PARK, max_ticks=3000, rederive=True, sim=True)
    assert rep["integrity"] and all(rep["rederive"].values())
    assert rep["sim_stored"]["diverged"] is False and rep["sim_stored"]["frames"] == 2 * 3000
    assert rep["sim_same"] and rep["ok"]


def test_swamp_speed_bananza_record(tmp_path):
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT

    require_trace(SWAMP)
    rec = DS.ingest(SWAMP, tmp_path)
    assert (rec["map"], rec["ruleset"], len(rec["rounds"])) == ("swamp", "Speed_Bananza", 34)
    assert len(rec["actions"]) == 1302 and len(rec["sends"]) == 163
    t = _types(rec)
    assert (t[(0, "PlaceTower")], t[(1, "PlaceTower")], t[(0, "SellTower")], t[(1, "SellTower")]) == (97, 90, 78, 53)
    # Temple sacrifices on field 1 are sells on the mirror, flagged from the deriver's notes
    assert sum(1 for a in rec["actions"] if a.get("sacrificed")) == 7
    # sends before round 1 (round 0) from tick 37
    assert rec["sends"][0]["tick"] == 37 and rec["sends"][0]["r"] == 0
    assert all(v["identical"] for v in DS.independent_counts(rec).values())
    assert len(DT.rush_events(rec)) == 10
    assert rec["result"]["final_lives"] == [14, 59]
