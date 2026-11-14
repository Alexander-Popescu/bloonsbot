"""tools/replay/crosscheck.py on the synthetic replay (tests/replay/synth.py) and synthetic dataset records."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from bloonsim.replay import load_replay

from . import synth

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "replay"


@pytest.fixture(scope="module")
def cc():
    spec = importlib.util.spec_from_file_location("_replay_tool_crosscheck", TOOLS / "crosscheck.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dump(d: Path, name: str = "6a1f00c") -> Path:
    """A dump laid out as the dylib writes it: <id>.btdbreplay + <id>.btdbreplay.meta.json (source dylib)."""
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.btdbreplay"
    data = synth.scenario_bytes()
    p.write_bytes(data)
    meta = {"format": "btdb-replay-dump", "version": 1, "source": "dylib", "match_id": name, "map": "Park",
            "players": [{"name": "alice"}, {"name": "bob"}], "created_at_ms": 1, "room_name": "ZOMG Superdome",
            "room_crc": 3735928559, "room_icon": "zomg", "size": len(data)}
    (d / f"{name}.btdbreplay.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return p


OFFSET = {"alice": 312, "bob": 287}  # record tick - replay tick per player (the trace clock starts elsewhere)


def _record(dump: Path, *, swap: bool = True) -> dict:
    """The record a trace of the same match would give: the replay's decisions in trace ticks. ``swap``: alice is
    the record's slot 1 (the client -> slot mapping must come from the names, not the order)."""
    rep = load_replay(dump)
    slot = {0: 1, 1: 0} if swap else {0: 0, 1: 1}
    names = {0: "alice", 1: "bob"}
    actions = []
    for a in rep.actions:
        typ = type(a.action).__name__
        if typ == "SetAimPoint":  # a counted input, not a record decision
            continue
        e = {"tick": a.tick + OFFSET[names[a.player]], "p": slot[a.player], "type": typ}
        if typ == "PlaceTower":
            e.update(tower_type=a.action.tower, x=round(a.action.x, 2), y=round(a.action.y, 2))
        if typ == "SendBloons":
            e["bloonset"] = a.action.bloonset
        actions.append(e)
    actions.sort(key=lambda e: (e["tick"], e["p"]))
    players = [{"slot": slot[c], "name": names[c]} for c in (0, 1)]
    return {"match_id": "btdb_20261029_120000_Park_Assault_m1", "map": "Park",
            "players": sorted(players, key=lambda p: p["slot"]), "actions": actions}


def test_same_match_agrees_with_names_mapping_and_offsets(tmp_path, cc):
    dump = _dump(tmp_path / "replays")
    rec = _record(dump)
    other = dict(copy.deepcopy(rec), match_id="other", map="Logs")  # another map: never a candidate
    r = cc.check_dump(dump, [other, rec])
    assert r["status"] == "ok" and r["candidates"] == 1 and r["record"] == rec["match_id"], r
    assert r["mapping"] == {"0": 1, "1": 0}
    c = r["counts"]
    assert c["1"]["PlaceTower"] == [2, 2] and c["1"]["UpgradeTower"] == [3, 3] and c["1"]["SellTower"] == [1, 1]
    assert c["1"]["SendBloons"] == [1, 1] and c["0"]["SendBloons"] == [3, 3] and c["0"]["PlaceTower"] == [1, 1]
    assert r["timing"]["1"]["offset"] == OFFSET["alice"] and r["timing"]["0"]["offset"] == OFFSET["bob"]
    assert r["timing"]["1"]["pairs"] == 3 and r["timing"]["0"]["pairs"] == 4  # 2 + 1, 1 + 3
    assert r["timing"]["1"]["max_abs"] == 0 and r["timing"]["1"]["place_max_dist"] == 0.0
    text = cc.format_report(r)
    assert "OK" in text and "MISMATCH" not in text and "PlaceTower" in text


def test_count_and_time_mismatches_are_reported(tmp_path, cc):
    dump = _dump(tmp_path / "replays")
    rec = _record(dump)
    missing = copy.deepcopy(rec)
    drop = next(i for i, e in enumerate(missing["actions"]) if e["type"] == "SendBloons" and e["p"] == 0)
    del missing["actions"][drop]
    r = cc.check_dump(dump, [missing])
    assert r["status"] == "mismatch" and any("slot 0 SendBloons: replay 3 vs record 2" in p for p in r["problems"])
    assert cc.check_dump(dump, [missing], count_tol=1)["status"] == "ok"  # the tolerance is honoured
    late = copy.deepcopy(rec)
    for e in late["actions"]:
        if e["type"] == "PlaceTower" and e["p"] == 1 and e["tower_type"] == "MortarTower":
            e["tick"] += 100  # one of alice's three paired actions 100 ticks late
    r = cc.check_dump(dump, [late])
    t = r["timing"]["1"]
    assert r["status"] == "mismatch" and t["outliers"] + t["unpaired_excess"] >= 1 and t["offset"] == OFFSET["alice"]
    assert any(p.startswith("slot 1: of 3 timed actions") for p in r["problems"]), r["problems"]
    r = cc.check_dump(dump, [late], tick_tol=150)
    assert r["status"] == "ok" and r["timing"]["1"]["max_abs"] == 100 and r["timing"]["1"]["pairs"] == 3
    # a missing send leaves one replay send unpaired; the others keep their pairs (no shifted pairing)
    t = cc.check_dump(dump, [missing], count_tol=1)["timing"]["0"]
    assert (t["pairs"], t["unpaired"], t["unpaired_excess"], t["max_abs"]) == (3, 1, 0, 0)
    # two candidates (a rematch on the same map): the agreeing one is kept
    r = cc.check_dump(dump, [late, rec])
    assert r["status"] == "ok" and r["candidates"] == 2


def test_unmatched_and_exit_codes(tmp_path, cc, capsys):
    dump = _dump(tmp_path / "replays")
    rec = _record(dump)
    ds = tmp_path / "ds"
    ds.mkdir()
    stranger = dict(copy.deepcopy(rec), players=[{"slot": 0, "name": "bob"}, {"slot": 1, "name": "carol"}])
    (ds / "matches.jsonl").write_text(json.dumps(stranger) + "\n", encoding="utf-8")
    assert cc.check_dump(dump, [stranger])["status"] == "unmatched"
    assert cc.main([str(dump), "--dataset", str(ds)]) == 2
    assert "no dataset record with this map" in capsys.readouterr().out
    (ds / "matches.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    assert cc.main(["--dumps-dir", str(tmp_path / "replays"), "--dataset", str(ds)]) == 0
    out = capsys.readouterr().out
    assert "6a1f00c.btdbreplay: OK" in out and "1 dump(s), 1 dataset record(s): ok 1" in out
    bad = copy.deepcopy(rec)
    bad["actions"] = [e for e in bad["actions"] if e["type"] != "UpgradeTower"]
    (ds / "matches.jsonl").write_text(json.dumps(bad) + "\n", encoding="utf-8")
    assert cc.main([str(dump), "--dataset", str(ds), "--json"]) == 1
    (rep,) = json.loads(capsys.readouterr().out)
    assert rep["status"] == "mismatch" and rep["counts"]["1"]["UpgradeTower"] == [3, 0]
    (tmp_path / "replays" / "junk.btdbreplay").write_bytes(b"\x01\x00")
    assert cc.check_dump(tmp_path / "replays" / "junk.btdbreplay", [rec])["status"] == "parse_error"
    assert cc.main(["--dumps-dir", str(tmp_path / "empty"), "--dataset", str(ds)]) == 2


def test_dylib_layout_is_read_by_capture_list_and_load_replay(tmp_path):
    """The dylib's file names are the ones capture.py lists and load_replay reads (sidecar match id / names)."""
    from bloonsim.replay.parser import iter_dumps

    dump = _dump(tmp_path / "replays")
    assert list(iter_dumps(tmp_path / "replays")) == [dump]
    rep = load_replay(dump)
    assert rep.metadata.match_id == "6a1f00c" and rep.metadata.map == "Park"
    assert rep.metadata.source["source"] == "dylib" and rep.metadata.source["room_name"] == "ZOMG Superdome"
