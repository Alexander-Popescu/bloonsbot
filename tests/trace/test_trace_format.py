"""The .btrace parser round-trips, and its schema table matches the C++ recorder (offline, no game needed)."""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path

import pytest

from bloonsim.trace import format as F
from bloonsim.trace.diff import group_ticks
from bloonsim.trace.reader import Frame, Trace, TraceFormatError, flag_name
from bloonsim.trace.view import Names, canonical, compare
from bloonsim.trace.writer import TraceWriter

ROOT = Path(__file__).resolve().parents[2]
RECORDER = ROOT / "tools" / "trace" / "recorder.cpp"


def _cpp_schemas() -> dict[str, tuple[str, tuple[str, ...]]]:
    src = RECORDER.read_text(encoding="utf-8")
    body = src[src.index("const Schema kSchemas[]"): src.index("};", src.index("const Schema kSchemas[]"))]
    out = {}
    for m in re.finditer(r'\{R_\w+,\s*"(\w+)",\s*"([^"]+)",\s*((?:"[^"]*"\s*)+)\}', body):
        fields = "".join(re.findall(r'"([^"]*)"', m.group(3)))
        out[m.group(1)] = (m.group(2), tuple(fields.split("(")[0].split()))
    return out


def test_python_schemas_match_recorder_cpp():
    cpp = _cpp_schemas()
    assert set(cpp) == {s.name for s in F.SCHEMAS.values()}
    for s in F.SCHEMAS.values():
        fmt, fields = cpp[s.name]
        assert fmt == s.fmt, s.name
        assert fields == s.fields, s.name


def _sample_frame(slot: int, tick: int) -> list[tuple[int, dict]]:
    flags = bytearray(8)
    flags[F.BLOON_FLAG_POPPED_BYTE] = 1
    return [
        (F.R_FRAME, {"slot": slot, "tick": tick, "recorded_every": 1, "clock": tick / 60.0, "step": 1 / 60,
                     "acc": 0.25, "speed": 1.0, "procmul": 1.0, "n_bloons": 2, "n_towers": 1, "n_tasks": 2}),
        (F.R_PLAYER, {"cash": 650.5, "income": 250.0, "income_mult": 1.0, "lives": 150, "income_timer": 1.5,
                      "net_income_timer": math.nan, "global_cd": 0.0, "clock_started": 1}),
        (F.R_ROUND, {"round": 3, "active": 1, "spawning": 1, "window": 12.5, "rbe": 40, "rf_round": 3,
                     "rf_rng": 12345, "bm_rng": 777, "cell_w": 20.0, "cell_h": 20.0, "n_sent": 1}),
        (F.R_TIMER, {"threshold": 4.5, "elapsed": 1.0, "round": 4}),
        (F.R_POWER, {"key": 1, "elapsed": 15.0, "uses": 1}),
        (F.R_WAVE, {"queue": 0, "camo": 1, "regen": 0, "sent": 1, "index": 0, "bloon_type": 0x2, "count": 8,
                    "raw_interval": 0.5, "duration": 4.0, "id": 9, "interval": 0.5, "timer": -0.25, "n_mods": 0,
                    "ptr": 0xDEADBEEF}),
        (F.R_BLOON, {"id": 45, "type": 0x4, "x": 10.5, "y": 20.25, "distance": 100.0, "health": 1.0,
                     "max_health": 1.0, "flags": bytes(flags), "removed": 0, "n_status": 1,
                     "status_mask": 1 << 11, "path_index": 0}),
        (F.R_STATUS, {"bloon_id": 45, "type": 1 << 11, "vtable": 0x100C00000, "duration": -1.0, "remaining": -1.0,
                      "layers": -1}),
        (F.R_BLOON, {"id": 46, "type": 0x1000, "x": 1.0, "y": 2.0, "distance": 5.0, "health": 200.0,
                     "max_health": 200.0, "flags": bytes(8), "removed": 1, "status_mask": 0}),
        (F.R_TOWER, {"id": 7, "type": 1 << 1, "x": 60.0, "y": 90.0, "ul0": 2, "ul1": 1, "spent": 450,
                     "target_mode": 0x1, "rng": 48271, "n_slots": 1, "vtable": 0x100C10000}),
        (F.R_WEAPON, {"tower_id": 7, "slot": 0, "slot_enabled": 1, "enabled": 1, "state": 1, "timer": 0.5,
                      "target_id": 45, "fire_delay": 0.0, "cooldown": 0.95, "range": 100.0, "ammo_cap": -1,
                      "ammo_left": 0, "max_shots": 0, "shots": 3}),
        (F.R_TASK, {"vtable": 0x100C20000, "owner_tower_id": 7, "is_projectile": 1, "id": 99, "x": 11.0, "y": 21.0,
                    "px": 9.0, "py": 19.0, "pierce": 2, "hits": 0, "target_id": 45, "elapsed": 0.1,
                    "lifetime": 1.0, "ptr": 0x1234}),
        (F.R_TASK, {"vtable": 0x100C30000, "owner_tower_id": 0, "is_projectile": 0, "ptr": 0x5678}),
        (F.R_FRAME_END, {"slot": slot, "tick": tick}),
    ]


def _write(path: Path, n_ticks: int = 5, chunk_bytes: int = 1 << 20) -> None:
    with TraceWriter(path, chunk_bytes=chunk_bytes, header_extra={"match": {"index": 1}}) as w:
        w.record(F.R_MATCH, {"match_index": 1, "local_slot": 0, "step": 1 / 60,
                             **{f"rect{s}_{c}": float(i) for s in (0, 1) for i, c in enumerate("abcd")}})
        w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "count": 2, "names": ["BananaFarm", "DartMonkey"]})
        w.record(F.R_TYPENAMES, {"category": F.CAT_POWERS, "count": 2, "names": ["Boost", "RedHotSpikes"]})
        w.record(F.R_CLASS, {"vtable": 0x100C20000, "name_len": 11, "name": "CProjectile"})
        w.record(F.R_NOTE, {"text": "unit test"})
        for t in range(n_ticks):
            for slot in (0, 1):
                w.records(_sample_frame(slot, t))


def test_round_trip(tmp_path):
    p = tmp_path / "a.btrace"
    _write(p)
    tr = Trace.open(p)
    frames = list(tr.frames())
    assert len(frames) == 10 and all(f.complete for f in frames)
    assert tr.header["format"] == "btdb-trace" and tr.header["match"] == {"index": 1}
    assert tr.match["match_index"] == 1 and tr.match["rect1_d"] == 3.0
    assert tr.typenames == {0: ["BananaFarm", "DartMonkey"], 1: ["Boost", "RedHotSpikes"]}
    assert tr.classes == {0x100C20000: "CProjectile"} and tr.notes == ["unit test"]
    fr = frames[3]
    assert (fr.slot, fr.tick) == (1, 1)
    assert fr.player["cash"] == 650.5 and fr.player["lives"] == 150 and math.isnan(fr.player["net_income_timer"])
    assert fr.round["rf_rng"] == 12345 and fr.timers[0]["threshold"] == 4.5
    assert fr.waves[0]["ptr"] == 0xDEADBEEF and fr.waves[0]["timer"] == -0.25
    assert [b["id"] for b in fr.bloons] == [45, 46]
    assert fr.bloons[0]["statuses"][0]["type"] == 1 << 11 and fr.bloons[1]["statuses"] == []
    assert fr.towers[0]["weapons"][0]["cooldown"] == pytest.approx(0.95)
    assert fr.tasks[0]["pierce"] == 2 and fr.tasks[1]["ptr"] == 0x5678
    assert tr.tower_name(2) == "DartMonkey" and tr.power_name(1) == "Boost"


def test_round_trip_many_chunks_and_view(tmp_path):
    p = tmp_path / "b.btrace"
    _write(p, n_ticks=40, chunk_bytes=256)
    tr = Trace.open(p)
    frames = list(tr.frames(slot=0))
    assert [f.tick for f in frames] == list(range(40))
    v = canonical(frames[0], Names.of_trace(tr))
    assert v["player"]["cash"] == 650.5
    assert [b["type"] for b in v["bloons"]] == ["Blue"]  # the removed MOAB is not part of the view
    assert v["bloons"][0]["popped"] == 1 and v["bloons"][0]["statuses"] == ("Camo",)
    assert v["towers"][0]["type"] == "DartMonkey" and v["towers"][0]["target_mode"] == "First"
    assert v["towers"][0]["weapons"][0]["target"] == 0
    # "dead": the game lists a dead projectile for one more frame; the view compares it (sim_export.DeadTaskRecorder)
    assert v["projectiles"] == [{"_id": 99, "_owner_type": "DartMonkey", "dead": 0, "x": 11.0, "y": 21.0, "px": 9.0,
                                 "py": 19.0, "pierce": 2, "hits": 0, "owner": 0, "target": 0}]
    assert v["powers"] == {"Boost": {"elapsed": 15.0, "uses": 1}}
    assert v["sent_queue"][0]["bloon"] == "Red"
    assert list(compare(v, canonical(frames[1], Names.of_trace(tr)))) == []


def test_compare_reports_field_and_entity():
    a = Frame(slot=0, tick=0, frame={})
    b = Frame(slot=0, tick=0, frame={})
    for fr, x in ((a, 10.0), (b, 10.5)):
        fr.bloons.append({"id": 3, "type": 2, "x": x, "y": 1.0, "distance": 1.0, "health": 1.0, "max_health": 1.0,
                          "flags": bytes(8), "removed": 0, "status_mask": 0, "statuses": []})
    names = Names([], [])
    d = list(compare(canonical(a, names), canonical(b, names)))
    assert len(d) == 1 and d[0].path == "bloons[0].x" and d[0].generic == "bloons.*.x"
    assert "bloon #0 (Red" in d[0].label
    assert list(compare(canonical(a, names), canonical(b, names), tol=0.1)) == []
    assert list(compare(canonical(a, names), canonical(b, names), ignore=["bloons.*.x"])) == []


def test_projectile_labels_name_the_owner_type():
    """[fix-tool2] A projectile's label carries its owner's tower type, or "aircraft of <type>" for an aircraft (not a
    listed tower: id = parent id + 1, parent with sub-objects), so ``--ignore-label`` globs can select them."""
    import fnmatch  # (trace.diff applies --ignore-label globs with fnmatchcase, as below)

    def tower(tid, flag, n_children=0):
        return {"id": tid, "type": flag, "x": 0.0, "y": 0.0, "ul0": 0, "ul1": 0, "target_mode": 1, "rng": 1,
                "removed": 0, "n_children": n_children, "weapons": []}

    def proj(pid, owner, pierce):
        return {"id": pid, "is_projectile": 1, "dead": 0, "x": 1.0, "y": 1.0, "px": 1.0, "py": 1.0, "pierce": pierce,
                "hits": 0, "owner_tower_id": owner, "target_id": 0}

    names = Names(["DartMonkey", "HeliPilot"], [], tower_mode=1)
    frs = []
    for pierce in (1, 2):
        frs.append(Frame(slot=0, tick=0, frame={}, towers=[tower(5, 0), tower(7, 1, n_children=1)],
                         tasks=[proj(1, 5, pierce), proj(2, 8, pierce), proj(3, 0, pierce)]))
    d = list(compare(canonical(frs[0], names), canonical(frs[1], names)))
    assert [x.label for x in d] == ["projectile #0 (DartMonkey, real id 1 / sim id 1)",
                                    "projectile #1 (aircraft of HeliPilot, real id 2 / sim id 2)",
                                    "projectile #2 (real id 3 / sim id 3)"]
    assert [x.path for x in d if fnmatch.fnmatchcase(x.label, "*HeliPilot*")] == ["projectiles[1].pierce"]


def test_truncated_trace_reads_complete_chunks(tmp_path):
    p = tmp_path / "c.btrace"
    _write(p, n_ticks=40, chunk_bytes=256)
    data = p.read_bytes()
    q = tmp_path / "d.btrace"
    q.write_bytes(data[:-50])  # game killed mid-write: last chunk incomplete
    n_full = len(list(Trace.open(p).frames()))
    n_cut = len(list(Trace.open(q).frames()))
    assert 0 < n_cut < n_full
    bad = tmp_path / "e.btrace"
    bad.write_bytes(b"NOTATRACE" + data[9:])
    with pytest.raises(TraceFormatError):
        Trace.open(bad)


def test_flag_names_and_grouping():
    assert flag_name(["A", "B", "C"], 4) == "C" and flag_name(["A"], 8) == "?0x8" and flag_name([], 0) == "?0x0"
    assert flag_name(["A", "B", "C"], 2, mode=1) == "C" and flag_name(["A"], 3, mode=1) == "?0x3"
    fr = [Frame(slot=s, tick=t, frame={}) for t, s in ((0, 0), (0, 1), (1, 0), (2, 0), (1, 1), (2, 1), (3, 0))]
    got = [(t, sorted(d)) for t, d in group_ticks(fr)]
    assert got == [(0, [0, 1]), (1, [0, 1]), (2, [0, 1]), (3, [0])]


def test_header_schema_is_self_describing(tmp_path):
    p = tmp_path / "f.btrace"
    _write(p, n_ticks=1)
    tr = Trace.open(p)
    for t, s in F.SCHEMAS.items():
        assert tr.schemas[t].fmt == s.fmt and tr.schemas[t].fields == s.fields
        assert struct.calcsize(s.fmt) == s.size
