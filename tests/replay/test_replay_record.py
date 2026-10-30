"""Replay files as dataset records (bloonsim.replay.record), the replay / trace dedupe and the pro-room filter
(bloonsim.trace.dataset_tables), tools/build_dataset.py --ingest-replay, on the synthetic replay of synth.py; the
two cross-checked real matches when their files are present."""

from __future__ import annotations

import copy
import importlib.util
import json
import struct
from pathlib import Path

import pytest

from bloonsim.replay import load_replay
from bloonsim.replay import record as RR
from bloonsim.trace import dataset as DS
from bloonsim.trace import dataset_tables as DT

from . import synth

ROOT = Path(__file__).resolve().parents[2]


def _load_tool(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cc():
    return _load_tool("tools/replay/crosscheck.py", "_rr_crosscheck")


@pytest.fixture(scope="module")
def bd():
    return _load_tool("tools/build_dataset.py", "_rr_build_dataset")


def _messages() -> list:
    """synth's scenario plus a host round schedule (round 2 at the start of round 1, tick 150 of client 0) and the
    relay's PD pair (client 1 died: flag 1 on client 0's copy)."""
    m = synth.scenario_messages()
    m.append((12.6, 0, synth.ev(13, "dII", 28.66, 2, 7)))  # HostStartingARound: round 2 scheduled, normal speed
    pd = lambda flag: synth.lstr("PD") + struct.pack("<BB", 3, flag)  # noqa: E731
    m += [(30.2, 1, pd(0)), (30.2, 0, pd(1))]
    m.sort(key=lambda x: x[0])
    return m


def _dump(d: Path, name: str = "DUSYNTH", room: str = "ZOMG_Club", icon: str = "rules_zomg") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.btdbreplay"
    data = synth.container(_messages())
    p.write_bytes(data)
    meta = {"format": "btdb-replay-dump", "version": 1, "source": "dylib", "match_id": name, "map": "Park",
            "players": [{"name": "alice"}, {"name": "bob"}], "created_at_ms": 1793000000000, "room_name": room,
            "room_crc": 1234, "room_icon": icon, "game_version": "6.24", "size": len(data)}
    (d / f"{name}.btdbreplay.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return p


def test_record_of_a_synthetic_replay(tmp_path):
    p = _dump(tmp_path / "replays")
    rec, inputs = RR.extract(load_replay(p), p)
    assert rec["schema"] == DS.SCHEMA and rec["kind"] == RR.KIND and rec["match_id"] == "DUSYNTH"
    assert rec["map"] == "park" and rec["mode"] == "Arena" and rec["ruleset"] == "Default"
    assert rec["room"] == {"name": "ZOMG_Club", "crc": 1234, "icon": "rules_zomg"}
    assert [pl["name"] for pl in rec["players"]] == ["alice", "bob"] and rec["players"][0]["rank"] is None
    assert rec["players"][0]["towers"] == ["DartMonkey", "BananaFarm", "MortarTower"]
    assert rec["recorded_every"] is None and rec["sends_attributed"] is True
    # round 1 starts where the host scheduled round 2 (client 0's tick at t=12.6: GT 2.0 at 12.5 -> 2.1 s)
    assert rec["rounds"][0] == {"round": 1, "start": [126, 126]}
    acts = rec["actions"]
    kinds = [a["type"] for a in acts]
    assert kinds.count("PlaceTower") == 3 and kinds.count("UpgradeTower") == 4 and kinds.count("SellTower") == 1
    assert kinds.count("SendBloons") == 4 and kinds.count("SetTargeting") == 1 and kinds.count("ActivatePower") == 2
    sell = next(a for a in acts if a["type"] == "SellTower")
    assert sell["p"] == 0 and sell["tower"] == 0 and sell["tower_type"] == "DartMonkey"
    up = [a for a in acts if a["type"] == "UpgradeTower" and a["p"] == 0]
    assert [a["tiers"] for a in up] == [[1, 0], [2, 0], [2, 1]] and all(a.get("upgrade") for a in up)
    assert all(a.get("cash_before") is None for a in acts)  # not known from a replay (NULL_FIELDS)
    boost = next(a for a in acts if a["type"] == "ActivatePower" and a["power"].startswith("TowerPower"))
    assert boost["power"] == "TowerPower_Boost" and boost["category"] == "Tower"
    assert [s["p"] for s in rec["sends"]] == [0, 1, 1, 1] and rec["sends"][1]["bloonset"] == "MOABSpaced1"
    assert rec["sends"][1]["wave_id"] == 10 and rec["sends"][1]["head"] is None
    assert rec["counts"]["0"]  # the aim point is counted, not a decision
    assert rec["lives"]["1"] == [[0, 150], [804, 120], [1164, 0]]
    assert rec["result"]["winner"] == 0 and rec["result"]["ended"] == "lives"
    assert rec["result"]["final_lives"] == [150, 0]
    assert rec["fingerprint"]["inputs_sha256"] == DS.sha256_json(inputs)
    # the inputs file: placement-ordinal tower refs, the sim's format
    acts_in, ref = DS.I.from_json(inputs)
    assert ref == DS.I.REF_ORDINAL and any(type(a.action).__name__ == "SellTower" and a.action.tower_id == -1
                                           for a in acts_in)


def test_mirror_inputs_of_a_replay_record(tmp_path):
    """[resync] The spectator mirror inputs rebuilt from what a replay carries: a HostStartRound per round start, a
    HostRoundScheduled per host schedule message (``host_schedule``), SetLives at every event-9 change, SetCash at
    every GT sample (both players), in that order inside a tick."""
    from bloonsim.match import actions as A

    p = _dump(tmp_path / "replays")
    rec, _ = RR.extract(load_replay(p), p)
    assert rec["host_schedule"] == [[126, 2, 0]]
    m = RR.mirror_inputs(rec)
    by = lambda typ: [(a.tick, a.player, a.action) for a in m if isinstance(a.action, typ)]  # noqa: E731
    assert by(A.HostStartRound) == [(126, 0, A.HostStartRound(1))]
    assert by(A.HostRoundScheduled) == [(126, 0, A.HostRoundScheduled(2))]
    want = sorted((t, s, A.SetLives(v)) for s in (0, 1) for t, v in rec["lives"][str(s)][1:])
    assert by(A.SetLives) == want and (804, 1, A.SetLives(120)) in want and (1164, 1, A.SetLives(0)) in want
    cash = by(A.SetCash)
    assert len(cash) == sum(len(rec["series"][s]) for s in ("0", "1")) and cash
    row = rec["series"]["0"][0]
    assert (row[0], 0, A.SetCash(float(row[1]), float(row[2]))) in cash
    assert [a.tick for a in m] == sorted(a.tick for a in m)
    t = [a for a in m if a.tick == 126]
    kinds = [type(a.action).__name__ for a in t]
    assert kinds.index("HostStartRound") < kinds.index("HostRoundScheduled")
    # a record of extractor version 1 (no host_schedule): one schedule per round start, for the next round
    old = {k: v for k, v in rec.items() if k != "host_schedule"}
    assert [(a.tick, a.action) for a in RR.mirror_inputs(old) if isinstance(a.action, A.HostRoundScheduled)] == [
        (126, A.HostRoundScheduled(2))]


def test_mode_and_ruleset_inference():
    assert RR.mode_of_room({"name": "Assault_Custom_Club", "icon": ""})[0] == "Assault"
    assert RR.mode_of_room({"name": "CardBattle_Yellow_Club", "icon": "rules_yellow"})[0] == "CardBattle"
    assert RR.mode_of_room({"name": "Defense", "icon": ""})[0] == "Defense"
    assert RR.mode_of_room({"name": "Lead_Club", "icon": "rules_lead"})[0] == "Arena"
    assert RR.mode_of_room(None)[0] is None and RR.mode_of_room({"name": "", "icon": ""})[0] is None
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.replay import parse_replay

    gd = load_game_data()

    def ruleset(msgs, mode="Arena"):
        return RR.infer_ruleset(parse_replay(synth.container(msgs)), mode, gd)

    base = [(1.0, c, synth.gt(1.0, rnd=1, cash=650.0, income=250.0)) for c in (0, 1)]
    assert ruleset(base)["ruleset"] == "Default"
    bananza = [(1.0, c, synth.gt(1.0, rnd=1, cash=200.0 if c else 1300.0, income=500.0)) for c in (0, 1)]
    speed = [(1.1, 0, synth.ev(13, "dII", 22.7, 2, 7))]
    r = ruleset(bananza + speed)
    assert r["ruleset"] == "Speed_Bananza" and r["flags"]["PlayWithFire"] is None
    # PlayWithFire: income doubles per eco send (GreenGroup1 +? from the definitions)
    eco = {s.name: s.income_change for s in gd.sends}
    green = 1 << 5  # GreenGroup1
    msgs = list(base)
    inc = 250.0
    for k in range(4):
        t = 2.0 + 2 * k
        msgs.append((t + 0.5, 0, synth.ev(18, "IIBB", green, k, 0, 0)))
        inc += 2 * eco["GreenGroup1"]
        msgs.append((t + 1.0, 0, synth.gt(t + 1.0, rnd=1, cash=500.0, income=inc)))
    r = ruleset(sorted(msgs, key=lambda x: x[0]))
    assert r["flags"]["PlayWithFire"] is True and r["ruleset"] == "PlayWithFire" and r["eco_ratio"] == 2.0
    assert ruleset(base, "CardBattle")["ruleset"] == "CardBattle"


def _trace_twin(rec: dict, swap: bool = True) -> dict:
    """The record a trace of the same match would give (kind battles_tv, the slots swapped, ticks shifted)."""
    t = copy.deepcopy(rec)
    t.update(match_id="btdb_20261029_120000_park_Arena_m1", kind="battles_tv", room=None, ticks=[1, 5000],
             source={"trace": "x.btrace", "unix_time": 1})
    if swap:
        t["players"] = [dict(pl, slot=1 - pl["slot"]) for pl in reversed(t["players"])]
        for a in t["actions"]:
            a["p"] = 1 - a["p"]
        for s in t["sends"]:
            s["p"] = 1 - s["p"]
    for a in t["actions"]:
        a["tick"] += 7
    return t


def test_replay_of_a_traced_match_is_its_duplicate_and_compares(tmp_path, cc):
    p = _dump(tmp_path / "replays")
    rec, _ = RR.extract(load_replay(p), p)
    twin = _trace_twin(rec)
    other = dict(copy.deepcopy(twin), match_id="btdb_other", players=[dict(pl, name="carol" if pl["slot"] else
                                                                           pl["name"]) for pl in twin["players"]])
    assert DT.replay_twin(rec, twin) and not DT.replay_twin(rec, other)
    assert DT.duplicates([rec, twin, other]) == {"DUSYNTH": twin["match_id"]}
    t = DT.build_tables([rec, twin])
    assert t["duplicates"] == {"DUSYNTH": twin["match_id"]}
    assert [m for g in t["groups"].values() for m in g["matches"]] == [twin["match_id"]]
    # less than DUP_MIN_OVERLAP of the behaviour in common: two different matches
    thin = copy.deepcopy(twin)
    thin["actions"] = [a for a in thin["actions"] if a["type"] != "UpgradeTower"]
    assert not DT.replay_twin(rec, thin)
    # the record-level cross-check: slots paired by name, the 7-tick offset found
    r = cc.compare_records(rec, twin)
    assert r["ok"] and r["mapping"] == {"0": 1, "1": 0}, r
    assert r["timing"]["1"]["offset"] == 7 and r["counts"]["1"]["SellTower"] == [1, 1]
    late = copy.deepcopy(twin)
    late["ticks"] = [1, 300]  # the trace stopped early: the replay's later actions are not counted
    r = cc.compare_records(rec, late)
    assert r["timing"]["0"]["after_record_end"] == 3 and r["counts"]["0"]["SendBloons"][0] == 0


def test_pro_room_filter(tmp_path):
    from bloonsim.btv.session import PRO_ROOM_WORDS

    assert DT.PRO_ROOM_WORDS == PRO_ROOM_WORDS
    p = _dump(tmp_path / "replays")
    zomg, _ = RR.extract(load_replay(p), p)
    lead = dict(copy.deepcopy(zomg), match_id="DULEAD", room={"name": "Lead_Club", "crc": 1, "icon": "rules_lead"},
                players=[dict(pl, name=pl["name"] + "2") for pl in zomg["players"]])
    unknown = dict(copy.deepcopy(zomg), match_id="DUNONE", room=None,
                   players=[dict(pl, name=pl["name"] + "3") for pl in zomg["players"]])
    assert DT.room_is_pro(zomg) is True and DT.room_is_pro(lead) is False and DT.room_is_pro(unknown) is None
    assert DT.room_is_pro({"room": {"name": "", "icon": ""}}) is None
    assert DT.room_is_pro({"room": {"name": "Arena", "icon": "rules_BFB"}}) is True  # icon, any case
    cards = dict(copy.deepcopy(zomg), match_id="DUCARD", mode="CardBattle", ruleset="CardBattle",
                 room={"name": "CardBattle_Ceramic", "crc": 2, "icon": ""},
                 players=[dict(pl, name=pl["name"] + "4") for pl in zomg["players"]])
    t = DT.build_tables([zomg, lead, unknown, cards], pro_rooms=DT.PRO_ROOM_WORDS)
    # pro only by construction: a known non-pro room, an unknown room and a Card Battle match in a "Ceramic" room
    # are all left out of the pro tables
    assert sorted(m for g in t["groups"].values() for m in g["matches"]) == ["DUSYNTH"]
    assert sorted(t["room_excluded"]) == ["DUCARD", "DULEAD", "DUNONE"] and t["pro_rooms"] == DT.PRO_ROOM_WORDS
    assert len([m for g in DT.build_tables([zomg, lead, unknown])["groups"].values() for m in g["matches"]]) == 3
    rc = DT.room_counts([zomg, lead, unknown])
    assert rc["(room unknown)"]["pro"] is None and rc["Lead_Club rules_lead"]["pro"] is False
    # a trace with no room (before recorder v8) is judged by its replay twin's room
    traced = _trace_twin(lead)
    t = DT.build_tables([lead, traced], pro_rooms=DT.PRO_ROOM_WORDS)
    assert t["duplicates"] == {"DULEAD": traced["match_id"]} and t["room_excluded"] == [traced["match_id"]]
    assert DT.known_rooms([lead, traced])[traced["match_id"]]["name"] == "Lead_Club"


def test_build_dataset_ingests_replays_up_to_date_and_check(tmp_path, bd, capsys):
    traces = tmp_path / "game_data" / "traces"
    _dump(traces / "replays")
    _dump(traces / "replays", name="DULEAD", room="Lead_Club", icon="rules_lead")
    out = tmp_path / "ds"
    assert bd.main(["--traces", str(traces), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "ingested replay DUSYNTH" in text and "ingested replay DULEAD" in text
    assert "pro tables" in text and "1 left out by room" in text
    man = DS.load_manifest(out)["matches"]
    assert man["DUSYNTH"]["source_kind"] == "replay" and man["DUSYNTH"]["sidecar_sha256"]
    assert bd.main(["--traces", str(traces), "--out", str(out)]) == 0
    assert "up to date: DUSYNTH.btdbreplay" in capsys.readouterr().out
    assert bd.main(["--traces", str(traces), "--out", str(out), "--check"]) == 0
    text = capsys.readouterr().out
    assert "ZOMG_Club rules_zomg: 1 matches, pro" in text and "Lead_Club rules_lead: 1 matches, not pro" in text
    pro = json.loads((out / "pro_tables.json").read_text(encoding="utf-8"))
    assert pro["room_excluded"] == ["DULEAD"]
    # a changed sidecar is stale; --ingest-replay re-extracts it
    meta = traces / "replays" / "DULEAD.btdbreplay.meta.json"
    meta.write_text(meta.read_text(encoding="utf-8").replace("Lead_Club", "ZOMG_Club"), encoding="utf-8")
    assert bd.main(["--traces", str(traces), "--out", str(out), "--check"]) == 1
    assert "DULEAD: replay metadata (.meta.json) changed" in capsys.readouterr().out
    assert bd.main(["--traces", str(traces), "--out", str(out), "--ingest-replay",
                    str(traces / "replays" / "DULEAD.btdbreplay")]) == 0
    assert "0 left out by room" in capsys.readouterr().out
    # an unparsable replay file is reported and fails the build, the others still go in
    (traces / "replays" / "BAD.btdbreplay").write_bytes(b"\x01\x00")
    assert bd.main(["--traces", str(traces), "--out", str(out)]) == 1
    assert "FAILED BAD.btdbreplay" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------------------------
# the two matches that were both traced and captured as replay files (2026-10-27 traces, 2026-10-29 replays)
REAL = ((("DUAHLFW", "btdb_20261027_230748_offside_Assault_m1")),
        (("DUCURTR", "btdb_20261027_230913_interchange_Arena_m1")))


@pytest.mark.parametrize("rid,mid", REAL)
def test_real_replay_records_agree_with_the_trace_records(rid, mid, cc):
    replay = DS.default_traces_root() / "replays" / f"{rid}.btdbreplay"
    recs = {r["match_id"]: r for r in DS.load_matches(DS.default_dataset_dir())}
    if not replay.is_file() or mid not in recs:
        pytest.skip(f"{replay.name} or the trace record {mid} is not here")
    rec, _ = RR.extract(load_replay(replay), replay)
    tr = recs[mid]
    r = cc.compare_records(rec, tr)
    assert r["ok"], r["problems"]
    for s in ("0", "1"):
        for k in ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "UseAbility"):
            a, b = r["counts"][s][k]
            assert a == b, (s, k, a, b)
    assert (rec["mode"], rec["ruleset"]) == (tr["mode"], tr["ruleset"])
    assert DT.replay_twin(rec, tr) and DT.duplicates([tr, rec]) == {rid: mid}
