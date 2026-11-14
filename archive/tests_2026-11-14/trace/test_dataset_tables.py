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
    assert (cov["ranked_matches"], cov["unranked_matches"], cov["ranked_players"]) == (0, 1, 0)


# ------------------------------------------------------------------------------------------------------------------
# pro extraction: placements, sequences, the rank filter, the session-log join (docs/strategy/
# PRO_DATA_TO_DEFAULTS_2026-10-25.md sections 1.3, 2.2, 3.1)
def _rich_record(mid="r1", winner=0, ranks=(5, None)):
    """``_record`` plus: player 0 upgrades the Dart Monkey (#1, round 2), targets it Strong (round 2) and Close
    (round 3), sells the farm (#0) in round 3; cash on two actions; ranks / names; player 1 has a lottery loadout
    (4th tower HeliPilot); ``winner`` as given."""
    rec = _record(mid)
    for a in rec["actions"]:
        if a["tick"] == 900:
            a["cash_before"], a["income_before"] = 650.0, 250.0
    rec["actions"] += [
        {"tick": 1550, "p": 0, "r": 2, "dt": 50, "type": "UpgradeTower", "tower": 1, "tower_type": "DartMonkey",
         "path": 0, "tier": 1, "tiers": [1, 0], "upgrade": "Sharp Shots", "cash_before": 700.0, "income_before": 260.0},
        {"tick": 1560, "p": 0, "r": 2, "dt": 60, "type": "SetTargeting", "tower": 1, "tower_type": "DartMonkey",
         "mode": "Strong"},
        {"tick": 3050, "p": 0, "r": 3, "dt": 50, "type": "SellTower", "tower": 0, "tower_type": "BananaFarm"},
        {"tick": 3060, "p": 0, "r": 3, "dt": 60, "type": "SetTargeting", "tower": 1, "tower_type": "DartMonkey",
         "mode": "Close"},
    ]
    rec["actions"].sort(key=lambda a: a["tick"])
    rec["lottery_tower"] = True
    rec["players"][1]["towers"] = ["NinjaMonkey", "GlueGunner", "TackTower", "HeliPilot"]
    for s in (0, 1):
        rec["players"][s].update(name=f"player{s}", rank=ranks[s], rank_date="2026-10-25", rank_board="global")
    rec["result"]["winner"] = winner
    rec["result"]["ended"] = "lives" if winner is not None else "trace_end"
    return rec


def test_placements_rows_stages_sale_targeting_and_weights():
    rows = DT.placements([_rich_record()])
    assert [(r["slot"], r["ordinal"], r["tower"]) for r in rows] == [
        (0, 0, "BananaFarm"), (0, 1, "DartMonkey"), (1, 0, "NinjaMonkey"), (1, 1, "GlueGunner")]
    assert all(set(r) == set(DT.PLACEMENT_COLUMNS) for r in rows)
    farm, dart, ninja, glue = rows
    # the farm: path-1 upgrade in round 1, sold in round 3 -> stages to round 3, not kept
    assert farm["stage_tiers_by_round"] == {"1": [0, 1], "2": [0, 1], "3": [0, 1]}
    assert (farm["sold_round"], farm["sold_tick"], farm["kept"], farm["final_tiers"]) == (3, 3050, False, [0, 1])
    # the dart: placed round 1 with 650 cash, path-0 tier 1 in round 2, two targeting changes, kept to round 3
    assert (dart["x"], dart["y"], dart["r"], dart["dt"], dart["cash_before"], dart["income_before"]) == (
        30.0, 40.0, 1, 540, 650.0, 250.0)
    assert dart["stage_tiers_by_round"] == {"1": [0, 0], "2": [1, 0], "3": [1, 0]}
    assert dart["targeting_modes"] == ["Strong", "Close"] and dart["targeting_rounds"] == [2, 3]
    assert dart["kept"] and dart["sold_round"] is None and dart["final_tiers"] == [1, 0]
    # weights: player 0 won (1.0), player 1 lost (0.25)
    assert [r["weight"] for r in rows] == [1.0, 1.0, 0.25, 0.25]
    assert [r["result"] for r in rows] == ["win", "win", "loss", "loss"]
    assert glue["stage_tiers_by_round"] == {"2": [0, 0], "3": [0, 0]} and glue["type_ordinal"] == 0
    # the lottery tower is not part of the loadout key
    assert ninja["loadout"] == ["GlueGunner", "NinjaMonkey", "TackTower"] and ninja["lottery"] == "HeliPilot"
    assert ninja["loadout_key"] == "GlueGunner+NinjaMonkey+TackTower"
    assert farm["loadout_key"] == "BananaFarm+DartMonkey" and farm["lottery"] is None
    assert (farm["name"], farm["rank"], ninja["rank"]) == ("player0", 5, None)
    # no winner: both players 0.5
    assert {r["weight"] for r in DT.placements([_rich_record(winner=None)])} == {0.5}


def test_sequences_steps_purchase_key_and_eco_sends():
    seqs = DT.sequences([_rich_record()])
    assert [s["slot"] for s in seqs] == [0, 1]
    s0 = seqs[0]
    assert set(s0) == set(DT.SEQUENCE_COLUMNS)
    assert [st["key"] for st in s0["steps"]] == ["T:BananaFarm", "T:DartMonkey", "U:0.1", "U:1.0", "M:1.Strong",
                                                 "S:0", "M:1.Close"]
    assert s0["purchase_key"] == ["T:BananaFarm", "T:DartMonkey", "U:0.1", "U:1.0"]
    up = s0["steps"][3]
    assert set(up) == set(DT.STEP_COLUMNS)
    assert (up["kind"], up["r"], up["dt"], up["tower"], up["path"], up["tier"], up["cash_before"]) == (
        "upgrade", 2, 50, 1, 0, 1, 700.0)
    assert s0["steps"][1]["cash_before"] == 650.0 and s0["steps"][0]["cash_before"] is None
    assert s0["steps"][5]["kind"] == "sell" and s0["steps"][5]["sacrificed"] is False
    # [pro-line-spots] a place step carries the recorded spot (on the row's side); the other kinds none
    assert (s0["steps"][1]["x"], s0["steps"][1]["y"]) == (30.0, 40.0)
    assert s0["side"] == _rich_record()["sides"][0]
    assert all(st["x"] is None and st["y"] is None for st in s0["steps"] if st["kind"] != "place")
    # player 0's ten Yellow sends are eco sends (3 / 75 = 0.04 >= 0.035)
    assert len(s0["eco_sends"]) == 10 and set(s0["eco_sends"][0]) == set(DT.ECO_SEND_COLUMNS)
    assert s0["sends_by_round"] == {"2": {"sends": 10, "cost": 750.0, "eco_sends": 10, "eco_cost": 750.0,
                                          "eco": 30.0}}
    assert (s0["weight"], s0["last_round"], s0["loadout_key"]) == (1.0, 3, "BananaFarm+DartMonkey")
    s1 = seqs[1]
    assert s1["purchase_key"] == ["T:NinjaMonkey", "T:GlueGunner"]
    assert list(s1["sends_by_round"]) == ["1", "3"] and s1["lottery"] == "HeliPilot"


def test_rank_filter_drops_the_unranked_player_and_unranked_matches():
    ranked = _rich_record("r1", ranks=(5, None))
    unranked = _rich_record("r2", ranks=(None, None))
    unranked["players"][1]["name"] = "someone else"  # another match, not a second recording of r1 (DT.duplicates)
    every = DT.build_tables([ranked, unranked])["groups"]["Arena/Default"]
    assert every["matches"] == ["r1", "r2"] and every["slots"] == {"r1": [0, 1], "r2": [0, 1]}
    assert {(r["match_id"], r["slot"]) for r in every["placements"]} == {("r1", 0), ("r1", 1), ("r2", 0), ("r2", 1)}
    assert len(every["sequences"]) == 4
    t = DT.build_tables([ranked, unranked], rank_max=100)
    assert t["rank_max"] == 100
    pro = t["groups"]["Arena/Default"]
    assert pro["matches"] == ["r1"] and pro["slots"] == {"r1": [0]}
    assert {(r["match_id"], r["slot"]) for r in pro["placements"]} == {("r1", 0)}
    assert [(s["match_id"], s["slot"], s["name"]) for s in pro["sequences"]] == [("r1", 0, "player0")]
    assert [p["slot"] for p in pro["openings"]["park"]["players"]] == [0]
    assert [x["slot"] for x in pro["farms"]["players"]] == [0]
    # player 0's rush is kept (sender ranked); player 1's reaction to it is not (defender unranked)
    assert len(pro["rushes"]) == 1 and pro["reaction"]["samples"] == []
    assert "TowerPower_Boost" not in pro["powers"]["powers"]  # player 1's power
    assert pro["send_timing"]["park"]["1"]["sender_rounds"] == 1
    pri = DT.build_priors([ranked, unranked], t)["groups"]["Arena/Default"]
    assert pri["rush_rate"]["all"]["exposure"] == 3  # player 0's three rounds only
    # a rank above the cut is dropped too
    assert DT.build_tables([_rich_record("r3", ranks=(150, None))], rank_max=100)["groups"] == {}
    cov = DT.coverage([ranked, unranked], DT.build_tables([ranked, unranked]))
    assert (cov["ranked_matches"], cov["unranked_matches"], cov["ranked_players"], cov["pro_players"]) == (1, 1, 1, 1)
    summ = DT.placement_summary(pro["placements"])
    assert summ["park/left/BananaFarm"] == {"n": 1, "kept": 0, "weight": 1.0, "matches": 1}
    assert DT.sequence_summary(every["sequences"])["GlueGunner+NinjaMonkey+TackTower"]["players"] == 2


def test_pro_slots_is_the_room_gate_with_an_optional_rank_rule():
    """[pro-rooms] pro = a match in a pro arena room (2026-10-31): both slots in a ZOMG room whatever the ranks;
    none in a Ceramic room, in a Card Battle match or without a room; ``rank_max`` adds the rank rule;
    ``pro_rooms=None`` is ``kept_slots``."""
    def rec(room, mode="Arena", ranks=(None, None)):
        r = _record()
        r["mode"] = mode
        r["room"] = None if room is None else {"name": room, "icon": "arena_icon"}
        for s in (0, 1):
            r["players"][s]["rank"] = ranks[s]
        return r

    assert DT.pro_slots(rec("ZOMG Superdome")) == (0, 1)
    assert DT.pro_slots(rec("Tournament Finals")) == (0, 1)
    assert DT.pro_slots(rec("Ceramic Crucible")) == ()
    assert DT.pro_slots(rec("Ceramic", mode="CardBattle")) == ()
    assert DT.pro_slots(rec("ZOMG Superdome", mode="CardBattle")) == ()
    assert DT.pro_slots(rec(None)) == ()
    assert DT.pro_slots(rec("ZOMG Superdome", ranks=(5, None)), rank_max=100) == (0,)
    assert DT.pro_slots(rec("Ceramic Crucible", ranks=(5, 6)), rank_max=100) == ()
    assert DT.pro_slots(rec("Ceramic Crucible", ranks=(5, 150)), rank_max=100, pro_rooms=None) == (0,)
    assert DT.pro_slots(rec(None), pro_rooms=None) == (0, 1) == DT.kept_slots(rec(None), None)
    assert DT.pro_slots(rec("MOAB Pit"), pro_rooms="moab") == (0, 1)


def test_pro_tables_feed_the_book_without_a_rank():
    """[pro-rooms] The pro tables of an unranked ZOMG-room match and a Ceramic-room one: only the ZOMG match's
    placements reach the pro book's rows (``probook.pro_rows``, no rank gate by default)."""
    from bloonsim.maps_ai import probook as PB

    zomg = _rich_record("z1", ranks=(None, None))
    zomg["room"] = {"name": "ZOMG Superdome", "icon": ""}
    low = _rich_record("c1", ranks=(None, None))
    low["players"][1]["name"] = "someone else"  # another match (DT.duplicates)
    low["room"] = {"name": "Ceramic Crucible", "icon": ""}
    t = DT.build_tables([zomg, low], pro_rooms=DT.PRO_ROOM_WORDS)
    rows = PB.pro_rows(PB.placement_rows(t))
    assert {r.match_id for r in rows} == {"z1"} and len(rows) == 4
    assert PB.pro_rows(PB.placement_rows(t), 100) == []  # the old leaderboard gate would drop everything
    assert t["room_excluded"] == ["c1"]


def test_state_scan_cash_until_keeps_the_whole_history():
    from types import SimpleNamespace

    scan = DS.StateScan(lambda: None)
    for t, cash in ((10, 600.0), (11, 600.0), (12, 450.0), (5000, 900.0)):
        scan.feed(SimpleNamespace(slot=0, tick=t, frame={}, player={"cash": cash, "income": 250.0, "lives": 150},
                                  round=None, towers=[], waves=[]))
    assert scan.cash_until(0, 10) is None
    assert scan.cash_until(0, 12) == (600.0, 250.0)  # the frame before the purchase
    assert scan.cash_until(0, 13) == (450.0, 250.0)
    assert scan.cash_until(0, 4000) == (450.0, 250.0)  # long after the pruned recent-ticks window
    assert scan.cash_until(1, 100) is None


def _pick(name, rank, **kw):
    from bloonsim.btv import picker as PK

    base = dict(board="global", board_date="2026-10-25", picked_via="B1", row_text=f"{name} | x | park | today",
                replay_kind="recorded", session_id="s1")
    base.update(kw)
    return PK.Pick(t100_player=name, rank=rank, **base)


def test_session_log_join_by_match_id_and_slot(tmp_path):
    """The auto-recorder's own writers (picker sidecar, session ``match`` row) -> ``read_session_log``; the slot
    of each name comes from the trace's ``players`` names."""
    from bloonsim.btv import picker as PK
    from bloonsim.btv import session as SS

    root = tmp_path / "traces"
    (root / "battles_tv").mkdir(parents=True)
    a = root / "btdb_A.btrace"  # the auto-recorder writes into the root
    a.write_bytes(b"trace")
    PK.write_sidecar(a, _pick("ProGuy", 7, opponent="someone"))
    log = SS.SessionLog(root / "session_20261025_120000.jsonl")
    pb = _pick("Top1", 1, opponent="Top3", opponent_rank=3, picked_via="C", session_id="s2")
    # the archived recorder's session.pick_row(pick) was pick.to_dict() for a picker.Pick (archive/btv_recorder/)
    log.row("pick", **pb.to_dict())  # no trace yet: ignored
    log.row("match", **pb.to_dict(), trace=str(root / "btdb_B.btrace"), result={"outcome": "finished"})
    # a log row for A too: the sidecar wins
    log.row("match", **_pick("ProGuy", 50).to_dict(), trace=str(a), result={"outcome": "finished"})
    log.close()
    ent = DS.session_entries(root)
    assert sorted(ent) == ["btdb_A", "btdb_B"]
    assert (ent["btdb_A"]["source"], ent["btdb_A"]["rank"]) == ("sidecar", 7)
    assert (ent["btdb_B"]["source"], ent["btdb_B"]["rank"], ent["btdb_B"]["opponent_rank"]) == ("session_log", 1, 3)
    # names as the trace's players record holds them (slot order); the leaderboard read folds 0/O, 1/l, case
    names = {"btdb_A": ["someone", "Pr0Guy"], "btdb_B": ["Top3", "top1"]}
    got = DS.read_session_log(root, names=names)
    assert got["btdb_A"] == {1: {"name": "Pr0Guy", "rank": 7, "date": "2026-10-25", "board": "global"},
                             0: {"name": "someone", "rank": None, "date": "2026-10-25", "board": "global"}}
    assert got["btdb_B"][1]["rank"] == 1 and got["btdb_B"][0] == {"name": "Top3", "rank": 3, "date": "2026-10-25",
                                                                 "board": "global"}
    # no players record (traces before recorder v7): nothing attributed
    assert DS.read_session_log(root, names={})["btdb_A"] == {}
    # the root-level trace with a sidecar is a human trace; one without a sidecar is not
    (root / "btdb_C.btrace").write_bytes(b"own session")
    assert [p.name for p in DS.human_traces(root)] == ["btdb_A.btrace"]
    assert DS.traces_root_of(root / "battles_tv" / "x.btrace") == root and DS.traces_root_of(a) == root


def test_attribute_slots_status():
    e = {"t100_player": "LongPlayerName", "rank": 12, "opponent_rank": None, "board": "global",
         "board_date": "2026-10-25", "source": "sidecar"}
    assert DS.attribute_slots(None, ["a", "b"])[1]["status"] == "no_entry"
    assert DS.attribute_slots(e, None)[1]["status"] == "no_players_record"
    assert DS.attribute_slots(e, ["", ""])[1]["status"] == "no_players_record"
    assert DS.attribute_slots(e, ["Other", "Nobody"])[1]["status"] == "unmatched"
    assert DS.attribute_slots(e, ["LongPlayerName", "LongPlayerName"])[1]["status"] == "ambiguous"
    slots, summ = DS.attribute_slots(e, ["Rival", "LongPlayerNam"])  # one glyph dropped by the read: fuzzy
    assert (summ["status"], summ["t100_slot"], summ["slot_match"]) == ("matched", 1, "fuzzy")
    assert slots[1]["rank"] == 12 and slots[0] == {"name": "Rival", "rank": None, "date": "2026-10-25",
                                                    "board": "global"}
    assert summ["entry_sha256"] == DS.entry_sha256(e)


def test_store_manifest_carries_ranks_and_attribution(tmp_path):
    rec = _rich_record()
    rec["attribution"] = {"status": "matched", "source": "sidecar", "entry_sha256": "abc"}
    src = tmp_path / "r1.btrace"
    src.write_bytes(b"trace bytes")
    inputs = {"format": "bloonsim-timed-actions", "version": 1, "tower_ref": "placement_ordinal", "actions": [],
              "notes": []}
    e = DS.store(tmp_path / "ds", rec, inputs, src)
    assert e["ranks"] == [5, None] and e["attribution"] == "matched" and e["attribution_entry_sha256"] == "abc"
    assert e["extractor_version"] == DS.EXTRACTOR_VERSION == 3 and DS.SCHEMA_VERSION == 3


def _named(mid, unix_time, names=("Alice", "Bob")):
    """``_record`` with player names, the header time and 20 more eco sends of player 1 (a longer behaviour list)."""
    rec = _record(mid)
    for pl, n in zip(rec["players"], names):
        pl["name"] = n
    rec["source"]["unix_time"] = unix_time
    rec["sends"] += [_send(1, 3200 + 30 * i, 3, 200 + 30 * i, wid=60 + i) for i in range(20)]
    return rec


def test_duplicates_keep_the_first_recording_and_leave_later_ones_out_of_the_tables():
    """[dedupe] the same replay recorded twice: events a few ticks apart, the last placement missing in the second
    recording (dreadbloon 152830 / 230343 shape); the earlier recording is kept, whatever the match ids sort as."""
    first, again = _named("z_first", 100), _named("a_again", 200)
    again["ticks"] = [1, 4001]
    for e in again["actions"] + again["sends"]:
        e["tick"] += 3
    again["actions"] = [a for a in again["actions"] if a.get("tower_type") != "GlueGunner"]
    # different players, a different map, or a far tick span: never a duplicate
    other_players = _named("other_players", 300, names=("Carol", "Bob"))
    other_map = _named("other_map", 400)
    other_map["map"] = "swamp"
    longer = _named("longer", 500)
    longer["ticks"] = [1, 4000 + DT.DUP_TICK_TOL + 1]
    recs = [again, other_players, other_map, first, longer]
    assert DT.duplicates(recs) == {"a_again": "z_first"}
    t = DT.build_tables(recs)
    assert t["duplicates"] == {"a_again": "z_first"}
    assert t["groups"]["Arena/Default"]["matches"] == ["longer", "other_map", "other_players", "z_first"]
    assert all(r["match_id"] != "a_again" for r in t["groups"]["Arena/Default"]["placements"])
    assert DT.coverage(recs, t)["duplicates"] == {"a_again": "z_first"}


def test_duplicates_need_names_battles_tv_and_shared_behaviour():
    # unnamed records (traces before recorder v7) and played matches (recorded once) are never folded together
    assert DT.duplicates([_record("a"), _record("b")]) == {}
    a, b = _named("a", 1), _named("b", 2)
    assert DT.duplicates([a, b]) == {"b": "a"}
    b["kind"] = "private"
    assert DT.duplicates([a, b]) == {}
    b["kind"] = "battles_tv"
    # a different send plan with the same players, map and span: below DUP_MIN_OVERLAP
    for s in b["sends"]:
        s["bloonset"] = "PinkGroup1"
    assert DT.bag_overlap(DT.behaviour_bag(a), DT.behaviour_bag(b)) < DT.DUP_MIN_OVERLAP
    assert DT.duplicates([a, b]) == {}


def _pwf(mid="pwf", flag=None):
    """``_rich_record`` recorded under Play With Fire: every wave also entered the sender's field, so each send is in
    both players' lists (``flag``: the record's ``sends_attributed``; None = a record before the field)."""
    rec = _rich_record(mid)
    rec["ruleset"] = "PlayWithFire"
    rec["rules"] = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Arena.mode", "Modes/FreePowerups.mode",
                    "Modes/PlayWithFire.mode"]
    rec["sends"] += [dict(s, p=1 - s["p"], wave_id=s["wave_id"] + 1000) for s in rec["sends"]]
    rec["sends"].sort(key=lambda s: (s["tick"], s["p"]))
    if flag is not None:
        rec["sends_attributed"] = flag
    return rec


@pytest.mark.parametrize("flag", [None, False])
def test_play_with_fire_sends_stay_out_of_send_rush_and_reaction_tables(flag):
    """[pwf] sends credited to both players: no send timing, rush, reaction, eco send columns, sequence sends or
    rush-rate exposure from such a match; its placements, upgrades, abilities and powers stay in."""
    assert DT.rules_attribute_sends(["Modes/Arena.mode"]) and not DT.rules_attribute_sends(["Modes/PlayWithFire"])
    assert not DT.rules_attribute_sends(["Modes/PlayWithFire.mode"]) and DT.rules_attribute_sends(None)
    from types import SimpleNamespace as NS

    # the extractor's flag: the recorded rules, or the loaded ruleset's BloonSpawnSendToSelf
    assert not DS.sends_attributed_of(NS(rules=_pwf()["rules"], gd=NS(rules=NS(bloon_spawn_send_to_self=False))))
    assert not DS.sends_attributed_of(NS(rules=["Modes/Arena.mode"], gd=NS(rules=NS(bloon_spawn_send_to_self=True))))
    assert DS.sends_attributed_of(NS(rules=["Modes/Arena.mode"], gd=NS(rules=NS(bloon_spawn_send_to_self=False))))
    pwf, ok = _pwf(flag=flag), _rich_record("ok")
    ok["players"][1]["name"] = "someone else"
    assert not DT.sends_attributed(pwf) and DT.sends_attributed(ok)
    assert DT.rush_events(pwf) == [] and DT.rush_events(ok)
    # an explicit field wins over the rules
    assert DT.sends_attributed({**pwf, "sends_attributed": True})
    t = DT.build_tables([pwf])
    g = t["groups"]["Arena/PlayWithFire"]
    assert g["matches"] == ["pwf"] and g["sends_unattributed"] == ["pwf"]
    assert g["send_timing"] == {} and g["rushes"] == []
    assert g["reaction"]["samples"] == [] and g["reaction"]["baseline_gap"] is None
    eco = g["eco"]["park"]["2"]
    assert "sends" not in eco and "send_cost" not in eco and "eco_gained" not in eco and eco["income"]["n"] == 2
    seq = {s["slot"]: s for s in g["sequences"]}
    assert seq[0]["eco_sends"] is None and seq[0]["sends_by_round"] is None
    assert seq[0]["purchase_key"] == ["T:BananaFarm", "T:DartMonkey", "U:0.1", "U:1.0"]
    assert len(g["placements"]) == 4 and g["powers"]["powers"]["TowerPower_Boost"]["n"] == 1
    assert g["openings"]["park"]["keys"] == {"BananaFarm>DartMonkey": 1, "NinjaMonkey>GlueGunner": 1}
    pri = DT.build_priors([pwf], t)["groups"]["Arena/PlayWithFire"]
    assert pri["rush_rate"] == {} and pri["held"]["rushes"] == 0
    # pooled with an attributed match of the same group: only that one's sends count
    ok["ruleset"] = "PlayWithFire"
    t2 = DT.build_tables([pwf, ok])
    g2 = t2["groups"]["Arena/PlayWithFire"]
    assert g2["sends_unattributed"] == ["pwf"] and {e["match_id"] for e in g2["rushes"]} == {"ok"}
    assert g2["send_timing"]["park"]["2"]["sends"] == 10
    pri2 = DT.build_priors([pwf, ok], t2)["groups"]["Arena/PlayWithFire"]
    assert pri2["rush_rate"]["all"]["exposure"] == 6  # ok's two players x three rounds
