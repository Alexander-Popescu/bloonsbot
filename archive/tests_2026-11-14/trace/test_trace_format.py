"""The .btrace parser round-trips, and its schema table matches the C++ recorder (offline, no game needed)."""

from __future__ import annotations

import json
import math
import re
import struct
from pathlib import Path

import pytest

from bloonsim.trace import format as F
from tests.conftest import needs_trace, trace_path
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


# ---- version 5: weapon ``balance`` (bank) ---------------------------------------------------------------------------
LAYOUT_JSON = ROOT / "tools" / "trace" / "btdb_layout.json"
LAYOUT_H = ROOT / "tools" / "trace" / "btdb_layout.h"
#: the v4 trace on disk (Sandbox, one Heli; PHASE_A_PLAN_2026-10-19 section 1 row 6)
V4_TRACE = "validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace"


def test_v5_weapon_balance_schema_version_and_layout_in_sync():
    """``balance`` is appended to ``weapon`` (so v1-v4 headers still decode), the recorder writes version 5, and the
    offsets it reads (WEAPON_MAX_MONEY +0x16c, WEAPON_BALANCE +0x174) are in the statically verified layout with their
    evidence (gen_layout.py EVIDENCE: CWeapon::AddFunds @0x10036e1d8, GivePlayerBankedMoney @0x10036e23c)."""
    s = F.SCHEMAS[F.R_WEAPON]
    assert s.fields[-1] == "balance" and s.fmt == "<IBBBBIfIfffiiIIQf"
    assert F.VERSION == 8 and F.SUPPORTED_VERSIONS == (1, 2, 3, 4, 5, 6, 7, 8)
    assert math.isnan(F.FIELD_DEFAULTS[F.R_WEAPON]["balance"])
    src = RECORDER.read_text(encoding="utf-8")
    m = re.search(r'\\"version\\":(\d+)', src)
    assert m is not None and int(m.group(1)) == F.VERSION
    assert "WEAPON_MAX_MONEY" in src and "crypt_u32(w + WEAPON_BALANCE)" in src
    lay = json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))
    assert lay["layout"]["WEAPON"]["BALANCE"] == 0x174 and lay["layout"]["WEAPON"]["MAX_MONEY"] == 0x16C
    ev = {e["name"]: e for e in lay["evidence"]}
    assert ev["weapon.balance_add"]["address"] == "0x10036e1eb"  # AddFunds: lea r14, [rdi + 0x174]
    assert ev["weapon.balance_pay"]["address"] == "0x10036e24e"  # GivePlayerBankedMoney: lea r14, [rdi + 0x174]
    assert ev["weapon.max_money"]["address"] == "0x1000ad67a"  # CWeaponFactory::Create: "MaxMoney" -> +0x16c
    assert lay["functions"]["CWeapon::AddFunds(unsigned int)"] == 0x10036E1D8
    assert lay["functions"]["CWeapon::GivePlayerBankedMoney()"] == 0x10036E23C
    hdr = LAYOUT_H.read_text(encoding="utf-8")
    assert "WEAPON_BALANCE = 0x174;" in hdr and "WEAPON_MAX_MONEY = 0x16c;" in hdr


def _weapon_v5(balance: float) -> dict:
    return {"tower_id": 7, "slot": 2, "slot_enabled": 1, "enabled": 1, "state": 2, "timer": 0.0, "target_id": 0,
            "fire_delay": 0.0, "cooldown": 1.0, "range": 0.0, "ammo_cap": -1, "ammo_left": 0, "max_shots": 0,
            "shots": 0, "balance": balance}


def _tower_frame(weapon: dict, tick: int = 0) -> list[tuple[int, dict]]:
    return [(F.R_FRAME, {"slot": 0, "tick": tick, "recorded_every": 1, "n_towers": 1}),
            (F.R_TOWER, {"id": 7, "type": 1, "x": 60.0, "y": 90.0, "ul1": 3, "target_mode": 0x1, "n_slots": 3}),
            (F.R_WEAPON, weapon), (F.R_FRAME_END, {"slot": 0, "tick": tick})]


def _write_v4(path: Path) -> None:
    """A trace as the version-4 recorder wrote it: the header's ``weapon`` schema has no ``balance``."""
    import zlib

    cur = F.SCHEMAS[F.R_WEAPON]
    old_w = F.Schema(F.R_WEAPON, "weapon", cur.fmt[:-1], cur.fields[:-1])
    schemas = {**F.SCHEMAS, F.R_WEAPON: old_w}
    hdr = {"format": F.FORMAT_NAME, "version": 4,
           "records": [{"type": s.type, "name": s.name, "fmt": s.fmt, "fields": " ".join(s.fields)}
                       for s in schemas.values()]}
    raw = b""
    for t, vals in _tower_frame(_weapon_v5(0.0)):
        s = schemas[t]
        payload = struct.pack(s.fmt, *[vals.get(f, 0) for f in s.fields])
        raw += struct.pack("<HHI", t, 0, len(payload)) + payload
    js = json.dumps(hdr).encode()
    comp = zlib.compress(raw)
    path.write_bytes(F.MAGIC + struct.pack("<I", len(js)) + js + F.CHUNK_MAGIC
                     + struct.pack("<II", len(raw), len(comp)) + comp)


def test_v5_balance_round_trip_view_and_compare(tmp_path):
    p = tmp_path / "v5.btrace"
    with TraceWriter(p) as w:
        w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": ["BananaFarm"]})
        w.records(_tower_frame(_weapon_v5(1234.0), 0))
        w.records(_tower_frame(_weapon_v5(1249.0), 1))
        w.records(_tower_frame({**_weapon_v5(0.0), "balance": math.nan}, 2))
        rec = _weapon_v5(0.0)
        del rec["balance"]  # writer default: NaN = not a bank
        w.records(_tower_frame(rec, 3))
    tr = Trace.open(p)
    assert tr.version == F.VERSION
    frs = list(tr.frames())
    assert [f.towers[0]["weapons"][0]["balance"] for f in frs[:2]] == [1234.0, 1249.0]
    assert all(math.isnan(f.towers[0]["weapons"][0]["balance"]) for f in frs[2:])
    names = Names.of_trace(tr)
    views = [canonical(f, names) for f in frs]
    assert views[0]["towers"][0]["weapons"][0]["balance"] == 1234.0
    d = list(compare(views[0], views[1]))
    assert [x.path for x in d] == ["towers[0].weapons[0].balance"] and d[0].generic == "towers.*.weapons.*.balance"
    assert "weapon slot #0" in d[0].label
    assert list(compare(views[0], views[2])) == [] and list(compare(views[3], views[1])) == []  # NaN: not recorded


def test_v4_header_decodes_without_balance(tmp_path):
    """A v4 trace (header schema without ``balance``) still decodes; its weapons have no ``balance`` key, the view
    reads NaN, and comparing it with a v5 frame that records a balance reports nothing for that field."""
    p = tmp_path / "v4.btrace"
    _write_v4(p)
    tr = Trace.open(p)
    assert tr.version == 4 and "balance" not in tr.schemas[F.R_WEAPON].fields
    (fr,) = list(tr.frames())
    w = fr.towers[0]["weapons"][0]
    assert "balance" not in w and (w["slot"], w["cooldown"]) == (2, 1.0)
    names = Names(["BananaFarm"], [])
    v4 = canonical(fr, names)
    assert math.isnan(v4["towers"][0]["weapons"][0]["balance"])
    v5 = Frame(slot=0, tick=0, frame={}, towers=[{**fr.towers[0], "weapons": [{**w, "balance": 1234.0}]}])
    assert list(compare(v4, canonical(v5, names))) == []


@needs_trace(trace_path(V4_TRACE))
def test_real_v4_trace_weapons_read_balance_as_nan():
    tr = Trace.open(trace_path(V4_TRACE))
    assert tr.version == 4 and "balance" not in tr.schemas[F.R_WEAPON].fields
    names = Names.of_trace(tr)
    n = 0
    for fr in tr.frames():
        recs = [w for t in fr.towers for w in t["weapons"]] + [w for a in fr.aircraft or () for w in a["weapons"]]
        assert all("balance" not in w for w in recs)
        v = canonical(fr, names)
        ws = [w for t in v["towers"] for w in t["weapons"]] + [w for a in v["aircraft"] or () for w in a["weapons"]]
        assert len(ws) == len(recs) and all(math.isnan(w["balance"]) for w in ws)
        n += len(ws)
        if n >= 500:
            break
    assert n > 0


# ---- version 6: frame ``round_end`` / ``wall_ns`` and the ``nettick`` record (G3 plan section 4.2) -----------------
#: a v5 trace on disk (session S2, Sandbox; PHASE_A_PLAN_2026-10-19)
V5_TRACE = "validation/btdb_20261021_135056_park_Sandbox_m1.btrace"
V5_FRAME = F.Schema(F.R_FRAME, "frame", "<BBBBIdffffIII",
                    tuple("slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers "
                          "n_tasks".split()))


def test_v6_schemas_follow_the_plan_and_the_recorder():
    """Frame v6 appends ``round_end`` (u8) and ``wall_ns`` (u64) to the v5 frame; ``nettick`` (23) is the section 4.2
    struct; the recorder writes ``"version":6`` and both schemas (``test_python_schemas_match_recorder_cpp`` checks
    every record)."""
    fr = F.SCHEMAS[F.R_FRAME]
    assert fr.fmt == "<BBBBIdffffIIIBQ" and fr.fmt.startswith(V5_FRAME.fmt)
    assert fr.fields == V5_FRAME.fields + ("round_end", "wall_ns")
    nt = F.SCHEMAS[F.R_NETTICK]
    assert F.R_NETTICK == 23 and nt.name == "nettick" and nt.fmt == "<BBHIIQddffd" and nt.size == 52
    assert nt.fields == tuple("slot source pad local_tick mirror_tick wall_ns cash income process_mul ping "
                              "opp_game_time".split())
    assert (F.NETTICK_HOOK, F.NETTICK_DETECTED) == (0, 1)
    assert F.LEGACY_V5[F.R_FRAME] == V5_FRAME
    cpp = _cpp_schemas()
    assert cpp["frame"] == (fr.fmt, fr.fields) and cpp["nettick"] == (nt.fmt, nt.fields)
    src = RECORDER.read_text(encoding="utf-8")
    assert re.search(r"R_NETTICK = 23,", src)


def _nettick(slot: int, mirror_tick: int, cash: float, **kw) -> tuple[int, dict]:
    return (F.R_NETTICK, {"slot": slot, "source": F.NETTICK_HOOK, "local_tick": mirror_tick + 1,
                          "mirror_tick": mirror_tick, "wall_ns": 10**12 + mirror_tick, "cash": cash, "income": 260.0,
                          "process_mul": 1.0, **kw})


def _v6_frame(slot: int, tick: int, round_end: int, wall_ns: int) -> list[tuple[int, dict]]:
    return [(F.R_FRAME, {"slot": slot, "tick": tick, "recorded_every": 1, "round_end": round_end, "wall_ns": wall_ns}),
            (F.R_PLAYER, {"cash": 650.0, "lives": 150}), (F.R_FRAME_END, {"slot": slot, "tick": tick})]


def test_v6_round_trip_round_end_wall_ns_and_netticks(tmp_path):
    """``round_end`` / ``wall_ns`` read back exactly (u64 beyond 2^53 too); ``nettick`` records written between frames
    are attached, in order, to the next frame whatever its slot; one inside a frame joins that frame; unset ``ping`` /
    ``opp_game_time`` are NaN (the writer's defaults)."""
    p = tmp_path / "v6.btrace"
    big = (1 << 63) + 12345
    with TraceWriter(p) as w:
        w.records(_v6_frame(0, 0, 0, 111))
        w.records([_nettick(1, 0, 900.5, ping=0.042, opp_game_time=12.25), _nettick(1, 0, 901.0)])
        w.records(_v6_frame(1, 0, 1, big))  # the net ticks of mirror slot 1 land on the next frame (slot 1)
        w.records(_v6_frame(0, 1, 1, 222))
        w.record(*_nettick(0, 1, 50.0))  # slot-0 net tick, next frame is slot 1's: attached there (any slot)
        fr1 = _v6_frame(1, 1, 0, 333)
        w.records([fr1[0], _nettick(1, 1, 77.0), *fr1[1:]])  # inside a frame: joins it, after the earlier one
    tr = Trace.open(p)
    assert tr.version == F.VERSION == 8
    frs = list(tr.frames())
    assert [(f.slot, f.tick, f.frame["round_end"], f.frame["wall_ns"]) for f in frs] == [
        (0, 0, 0, 111), (1, 0, 1, big), (0, 1, 1, 222), (1, 1, 0, 333)]
    assert [[(n["slot"], n["cash"]) for n in f.netticks] for f in frs] == [[], [(1, 900.5), (1, 901.0)], [],
                                                                          [(0, 50.0), (1, 77.0)]]
    n0, n1 = frs[1].netticks
    assert n0["ping"] == pytest.approx(0.042) and n0["opp_game_time"] == 12.25 and n0["source"] == F.NETTICK_HOOK
    assert (n0["mirror_tick"], n0["local_tick"], n0["wall_ns"], n0["income"]) == (0, 1, 10**12, 260.0)
    assert math.isnan(n1["ping"]) and math.isnan(n1["opp_game_time"])
    # the reader's per-slot filter keeps each frame's own list
    assert [len(f.netticks) for f in tr.frames(slot=1)] == [2, 2]


def _write_v5(path: Path, with_schema: bool = True) -> None:
    """A trace as the version-5 recorder wrote it: the v5 frame layout, no nettick record (``with_schema=False``: a
    header without the schema list, so the reader falls back to its built-in layouts)."""
    import zlib

    schemas = {t: s for t, s in F.SCHEMAS.items() if t != F.R_NETTICK}
    schemas[F.R_FRAME] = V5_FRAME
    hdr = {"format": F.FORMAT_NAME, "version": 5}
    if with_schema:
        hdr["records"] = [{"type": s.type, "name": s.name, "fmt": s.fmt, "fields": " ".join(s.fields)}
                          for s in schemas.values()]
    raw = b""
    for t, vals in _v6_frame(0, 7, 1, 999) + _v6_frame(1, 7, 0, 999):
        s = schemas[t]
        payload = struct.pack(s.fmt, *[vals.get(f, 0) for f in s.fields])
        raw += struct.pack("<HHI", t, 0, len(payload)) + payload
    js = json.dumps(hdr).encode()
    comp = zlib.compress(raw)
    path.write_bytes(F.MAGIC + struct.pack("<I", len(js)) + js + F.CHUNK_MAGIC
                     + struct.pack("<II", len(raw), len(comp)) + comp)


@pytest.mark.parametrize("with_schema", [True, False])
def test_v5_trace_decodes_unchanged(tmp_path, with_schema):
    """A v5 trace (header schema, or none: the built-in v5 frame layout) decodes as before: frames without
    ``round_end`` / ``wall_ns`` keys and with no net ticks."""
    p = tmp_path / "v5.btrace"
    _write_v5(p, with_schema)
    tr = Trace.open(p)
    assert tr.version == 5 and tr.schemas[F.R_FRAME].fmt == V5_FRAME.fmt
    frs = list(tr.frames())
    assert [(f.slot, f.tick) for f in frs] == [(0, 7), (1, 7)]
    for f in frs:
        assert "round_end" not in f.frame and "wall_ns" not in f.frame and f.frame.get("round_end") is None
        assert f.netticks == [] and f.player["cash"] == 650.0 and f.complete


@needs_trace(trace_path(V5_TRACE))
def test_real_v5_trace_has_no_v6_fields():
    tr = Trace.open(trace_path(V5_TRACE))
    assert tr.version == 5 and tr.schemas[F.R_FRAME].fmt == V5_FRAME.fmt and F.R_NETTICK not in F.schema_from_header(
        tr.header)
    n = 0
    for fr in tr.frames():
        assert "round_end" not in fr.frame and "wall_ns" not in fr.frame and fr.netticks == []
        n += 1
        if n >= 400:
            break
    assert n == 400


def test_v6_layout_evidence_and_recorder_in_sync():
    """The v6 offsets are in the statically verified layout with their evidence rows (gen_layout.py), and the
    recorder reads exactly them: CGame+0xe17 (round end), the net-tick hook on CGameScreen's INetworkEventDelegate
    vtable entry 0x100c2fd40 (the thunk 0x1004dc8f8 -> HandleGameNetTick 0x1004dc122), the message's ping +0x64 and
    sender clock +0x58."""
    lay = json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))
    L = lay["layout"]
    assert L["GAME"]["ROUND_END"] == 0xE17 and L["GS"]["NET_DELEGATE"] == 0x2D8 and L["GS"]["PROCMUL"] == 0x112C
    assert L["NETTICK"] == {"GAME_TIME": 0x58, "PING": 0x64}
    ev = {e["name"]: e["address"] for e in lay["evidence"]}
    assert ev["game.round_end"] == "0x100214828" and ev["game.round_end_set"] == "0x10021795b"
    assert ev["game.round_end_clear"] == "0x1002178af"
    assert ev["net.thunk_jump"] == "0x1004dc904" and ev["net.thunk_adjust"] == "0x1004dc8fc"
    assert ev["net.event_vcall"] == "0x10021dbe0" and ev["net.event_delegate"] == "0x10021dbc3"
    assert ev["net.delegate_player"] == "0x1004c94a0" and ev["net.delegate_spectate"] == "0x1004c9222"
    assert ev["net.ping"] == "0x1004dc1e8" and ev["net.game_time"] == "0x1004dc266"
    hooks = {h["name"]: (h["entry"], h["function"]) for h in lay["vtable_hooks"]}
    assert hooks["CGameScreen::HandleGameNetTick_thunk"] == (0x100C2FD40, 0x1004DC8F8)
    assert lay["functions"]["CGameScreen::HandleGameNetTick(int, LegacyNet::CGameNetTickMessage const&)"] == 0x1004DC122
    assert lay["constants"]["nettick_ping_scale"] == 1000.0 and lay["constants"]["gs_net_delegate_offset_to_top"] == -0x2D8
    hdr = LAYOUT_H.read_text(encoding="utf-8")
    assert "GAME_ROUND_END = 0xe17;" in hdr and "NETTICK_PING = 0x64;" in hdr and "GS_NET_DELEGATE = 0x2d8;" in hdr
    assert "VT_CGameScreen__HandleGameNetTick_thunk = 0x100c2fd40ULL" in hdr
    src = RECORDER.read_text(encoding="utf-8")
    assert "rd<uint8_t>(game, GAME_ROUND_END)" in src and "r.u64(wall_ns);" in src
    assert "rd<uint32_t>(msg, NETTICK_PING)" in src and "rd<double>(msg, NETTICK_GAME_TIME)" in src
    assert "VT_CGameScreen__HandleGameNetTick_thunk" in src and "delegate - GS_NET_DELEGATE" in src
    assert "clock_gettime_nsec_np(CLOCK_UPTIME_RAW)" in src
    # one header JSON for both channels; the online rule is untouched (dormant unless =private)
    assert src.count("std::string js = header_json(extra);") == 1 and "ring_begin_match(js, g_match.index);" in src
    assert 'g_allow_online = ao && strcmp(ao, "private") == 0;' in src
    assert "if (live_online && !g_allow_online) {" in src


def test_sim_export_writes_round_end_from_completed_at(gd, tmp_path):
    """``sim_export`` writes v6 frames: ``round_end`` = the engine's ``completed_at is not None`` (CGame+0xe17) for
    each slot at every tick, through a round end and the next round start; ``wall_ns`` 0."""
    from bloonsim.trace.sim_export import SimExporter
    from tests.conformance._support import scenario_match

    m = scenario_match(gd, round=1)
    ex = SimExporter(gd)
    want: dict[tuple[int, int], int] = {}
    p = tmp_path / "rounds.btrace"
    started2 = ended2 = None
    with TraceWriter(p) as w:
        for _ in range(8000):
            m.step()
            for slot in (0, 1):
                want[(slot, m.state.tick - 1)] = int(m.state.sides[slot].round.completed_at is not None)
                w.records(ex.frame_records(m.state, slot))
            if started2 is None and m.state.round.current >= 2:
                started2 = m.state.tick
            if started2 is not None and ended2 is None and m.state.sides[0].round.completed_at is not None:
                ended2 = m.state.tick
            if ended2 is not None and m.state.tick >= ended2 + 5:
                break
    assert started2 is not None and ended2 is not None
    frs = list(Trace.open(p).frames())
    got = {(f.slot, f.tick): f.frame["round_end"] for f in frs}
    assert got == want and all(f.frame["wall_ns"] == 0 and f.netticks == [] for f in frs)
    seq = [got[(0, t)] for t in sorted(t for s, t in got if s == 0)]
    pairs = set(zip(seq, seq[1:]))
    assert (1, 0) in pairs  # the round-2 start clears the flag
    assert (0, 1) in pairs  # a round end sets it
