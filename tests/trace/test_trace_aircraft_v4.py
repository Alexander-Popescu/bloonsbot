"""Trace format version 4: aircraft records (rec-v4).

* the ``aircraft`` record and its weapons round-trip, and the canonical view compares aircraft as their own entity;
* a trace whose header declares no aircraft record (v1-v3) reads with ``Frame.aircraft`` None and its aircraft are
  not compared (the diff says so);
* ``derive_actions`` takes ``SetCursor`` straight from the recorded movement target (one tick later on a mirror
  field when the recorded step still flew toward the old target);
* a sim run with FollowPlayer Helis exported in the v4 layout, read back, its inputs re-derived and replayed shows no
  divergence, aircraft included; a delayed cursor is caught on the aircraft (needs the decrypted game data).
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.match import actions as A
from bloonsim.trace import format as F
from bloonsim.trace import inputs as I
from bloonsim.trace.diff import aircraft_note, diff_traces, run_diff
from bloonsim.trace.reader import Frame, Trace
from bloonsim.trace.view import Names, aircraft_compared, canonical, compare
from bloonsim.trace.writer import TraceWriter

AIR = {"id": 12, "parent_id": 11, "child_index": 0, "type": 1 << 2, "vtable": 0x100C0CA68, "x": 130.5, "y": 77.25,
       "angle": 211.5, "mode": 4, "prev_mode": 4, "target_x": 140.0, "target_y": 60.5, "target_dirty": 0,
       "on_path": 1, "use_target_path": 0, "removed": 0, "rotates_to_target": 1, "has_path": 0, "n_slots": 1,
       "path_index": 0, "dist": 0.0, "vel_x": 0.0, "vel_y": 0.0, "centre_x": 0.0, "centre_y": 0.0, "radius": 0.0,
       "speed": 85.0, "patrol_ax": 120.0, "patrol_ay": 70.0, "patrol_bx": 120.0, "patrol_by": 70.0,
       "patrol_idx": 0, "pursuit_id": 0, "curve_idx": 0, "curve_target_id": 0, "join_x": 0.0, "join_y": 0.0,
       "join_dx": 0.0, "join_dy": 0.0, "rng": 48271, "shots": 5, "ptr": 0xABC}


def _frame_records(slot: int, tick: int, air: dict | None = AIR) -> list[tuple[int, dict]]:
    flags = bytearray(8)
    recs = [
        (F.R_FRAME, {"slot": slot, "tick": tick, "n_bloons": 1, "n_towers": 1}),
        (F.R_PLAYER, {"cash": 650.0, "lives": 150}),
        (F.R_BLOON, {"id": 45, "type": 0x4, "x": 10.5, "y": 20.25, "distance": 100.0, "health": 1.0,
                     "max_health": 1.0, "flags": bytes(flags), "removed": 0, "status_mask": 0}),
        (F.R_TOWER, {"id": 11, "type": 1 << 1, "x": 120.0, "y": 70.0, "target_mode": 0x1, "rng": 7, "n_slots": 0,
                     "n_children": 1}),
    ]
    if air is not None:
        recs.append((F.R_AIRCRAFT, air))
        recs.append((F.R_WEAPON, {"tower_id": air["id"], "slot": 0, "slot_enabled": 1, "enabled": 1, "state": 1,
                                  "timer": 0.25, "target_id": 45, "shots": 5}))
    recs.append((F.R_FRAME_END, {"slot": slot, "tick": tick}))
    return recs


def _write_v4(path: Path, frames: list[list[tuple[int, dict]]]) -> None:
    with TraceWriter(path) as w:
        w.record(F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": ["DartMonkey", "HeliPilot", "HeliPilotAircraft"]})
        for recs in frames:
            w.records(recs)


def _write_v3(path: Path) -> None:
    """A trace as the version-3 recorder wrote it: the header declares every record type but ``aircraft``."""
    old = {t: s for t, s in F.SCHEMAS.items() if t != F.R_AIRCRAFT}
    hdr = {"format": F.FORMAT_NAME, "version": 3,
           "records": [{"type": s.type, "name": s.name, "fmt": s.fmt, "fields": " ".join(s.fields)}
                       for s in old.values()]}
    from bloonsim.trace.writer import encode_record

    names = (F.R_TYPENAMES, {"category": F.CAT_TOWERS, "names": ["DartMonkey", "HeliPilot", "HeliPilotAircraft"]})
    raw = b"".join(encode_record(t, v) for t, v in [names] + _frame_records(0, 3, air=None))
    js = json.dumps(hdr).encode()
    comp = zlib.compress(raw)
    path.write_bytes(F.MAGIC + struct.pack("<I", len(js)) + js + F.CHUNK_MAGIC
                     + struct.pack("<II", len(raw), len(comp)) + comp)


# ---- format / reader / view --------------------------------------------------------------------------------------
def test_aircraft_record_round_trip_and_view(tmp_path):
    p = tmp_path / "v4.btrace"
    _write_v4(p, [_frame_records(0, 3)])
    tr = Trace.open(p)
    assert tr.version == F.VERSION == 6 and tr.has_aircraft
    (fr,) = list(tr.frames())
    (a,) = fr.aircraft
    for k in ("id", "parent_id", "child_index", "x", "y", "angle", "mode", "target_x", "target_y", "speed",
              "patrol_ax", "rng", "shots", "ptr"):
        assert a[k] == AIR[k], k
    assert [w["timer"] for w in a["weapons"]] == [0.25] and fr.towers[0]["weapons"] == []  # weapons by tower_id
    v = canonical(fr, Names.of_trace(tr))
    assert math.isnan(v["aircraft"][0]["weapons"][0]["balance"])  # v5 field: NaN = not a bank
    nobal = [{**a, "weapons": [{k: x for k, x in w.items() if k != "balance"} for w in a["weapons"]]}
             for a in v["aircraft"]]
    assert nobal == [{"_id": 12, "type": "HeliPilotAircraft", "parent": 0, "x": 130.5, "y": 77.25,
                              "angle": 211.5, "mode": "FollowPlayer", "target_x": 140.0, "target_y": 60.5,
                              "pursuit": -1, "weapons": [{"slot": 0, "state": 1, "timer": 0.25, "target": 0,
                                                          "shots": 5}]}]
    # a moved target is reported on the aircraft entity
    fr2 = list(Trace.open(p).frames())[0]
    fr2.aircraft[0]["target_x"] = 141.0
    d = list(compare(v, canonical(fr2, Names.of_trace(tr))))
    assert [x.path for x in d] == ["aircraft[0].target_x"] and "aircraft #0 (HeliPilotAircraft" in d[0].label


def test_aircraft_defaults_and_pursuit_target(tmp_path):
    p = tmp_path / "d.btrace"
    _write_v4(p, [_frame_records(1, 0, air={"id": 5, "parent_id": 0, "type": 1 << 2, "mode": F.FLIGHT_PURSUIT,
                                             "pursuit_id": 45})])
    (fr,) = list(Trace.open(p).frames())
    a = fr.aircraft[0]
    assert a["child_index"] == -1 and math.isnan(a["target_x"]) and math.isnan(a["speed"])
    v = canonical(fr, Names(["DartMonkey", "HeliPilot", "HeliPilotAircraft"], []))
    assert v["aircraft"][0]["pursuit"] == 0 and v["aircraft"][0]["mode"] == "Pursuit"
    assert v["aircraft"][0]["parent"] == -1


def test_v3_trace_records_no_aircraft_and_is_not_compared(tmp_path):
    p3, p4 = tmp_path / "v3.btrace", tmp_path / "v4.btrace"
    _write_v3(p3)
    _write_v4(p4, [_frame_records(0, 3)])
    t3, t4 = Trace.open(p3), Trace.open(p4)
    assert t3.version == 3 and not t3.has_aircraft
    (f3,) = list(t3.frames())
    assert f3.aircraft is None and f3.towers[0]["id"] == 11
    v3, v4 = canonical(f3, Names.of_trace(t4)), canonical(list(t4.frames())[0], Names.of_trace(t4))
    assert v3["aircraft"] is None and not aircraft_compared(v3, v4)
    assert list(compare(v3, v4)) == [] and list(compare(v4, v3)) == []
    assert aircraft_note(t4).startswith("aircraft: compared")
    assert aircraft_note(t3).startswith("aircraft: NOT compared") and "version 3" in aircraft_note(t3)
    assert aircraft_note(t4, t3).startswith("aircraft: NOT compared")
    rep = diff_traces(t3, t4)
    assert not rep.diverged and any(n.startswith("aircraft: NOT compared") for n in rep.notes)


# ---- derive_actions: SetCursor from the recorded targets ------------------------------------------------------------
def _names():
    return lambda: SimpleNamespace(tower=lambda flag: "?", power=lambda key: "?", classes=None)


def _air(aid: int, x: float, y: float, tx: float, ty: float, mode: int = 4) -> dict:
    return {"id": aid, "x": x, "y": y, "target_x": tx, "target_y": ty, "mode": mode, "removed": 0, "speed": 85.0,
            "weapons": []}


def _fly(x: float, y: float, tx: float, ty: float) -> tuple[float, float]:
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    return I._follow_step(x, y, tx, ty, f32(85.0), f32(DT), (-1e9, 1e9, -1e9, 1e9))


def test_set_cursor_from_recorded_targets_local_and_mirror():
    """Slot 0 (local): a new target in frame t is SetCursor at t. Slot 1 (mirror): the target changes in frame 12
    but the step 11 -> 12 still flew toward the old one -> SetCursor at 13; a change whose step already fits the new
    target stays at its frame."""
    old, new = (100.0, 100.0), (180.0, 40.0)
    frames = []
    pos = {0: (140.0, 150.0), 1: (140.0, 150.0)}
    for t in range(10, 16):
        for s in (0, 1):
            tgt = old if t < 12 else new
            fly_to = tgt if s == 0 or t != 12 else old  # the mirror's event came after tick 12's motion
            pos[s] = _fly(*pos[s], *fly_to)
            frames.append(Frame(slot=s, tick=t, frame={}, aircraft=[_air(7 + s, *pos[s], *tgt),
                                                                   _air(9 + s, 10.0, 10.0, 0.0, 0.0, mode=1)]))
    acts, notes = I.derive_actions(frames, _names(), None, local_slot=0, xform=lambda s, x, y: (x - 16.0, y))
    cur = [(a.tick, a.player, a.action) for a in acts if isinstance(a.action, A.SetCursor)]
    assert cur == [(10, 0, A.SetCursor(84.0, 100.0)), (10, 1, A.SetCursor(84.0, 100.0)),
                   (12, 0, A.SetCursor(164.0, 40.0)), (13, 1, A.SetCursor(164.0, 40.0))]
    assert any("aircraft (trace v4): 2 / 2 SetCursor" in n and "1 one tick later" in n for n in notes)


def test_v4_frames_replace_the_v3_cursor_and_disagreeing_followers_are_noted():
    pl = {"cursor_x": 50.0, "cursor_y": 60.0}
    frames = [Frame(slot=0, tick=1, frame={}, player=pl, aircraft=[_air(1, 5.0, 5.0, 20.0, 30.0),
                                                                    _air(2, 5.0, 5.0, 21.0, 30.0)]),
              Frame(slot=0, tick=2, frame={}, player=pl, aircraft=[])]
    acts, notes = I.derive_actions(frames, _names(), None, local_slot=0)
    assert [(a.tick, a.action) for a in acts if isinstance(a.action, A.SetCursor)] == [(1, A.SetCursor(20.0, 30.0))]
    assert any("1 frames where the FollowPlayer aircraft of one field had different movement targets" in n
               for n in notes)
    # the same frames without aircraft records (v3): the recorded local cursor is used
    v3 = [Frame(slot=0, tick=1, frame={}, player=pl)]
    acts, _ = I.derive_actions(v3, _names(), None, local_slot=0)
    assert [a.action for a in acts if isinstance(a.action, A.SetCursor)] == [A.SetCursor(50.0, 60.0)]


# ---- [fix-air] TowerCommand from the recorded flight state -------------------------------------------------------
def _cmd_frames(states: list[dict]) -> list[Frame]:
    """One local-slot (1) frame per state; the HeliPilot tower 11 with its aircraft 12 (child 0)."""
    out = []
    for t, st in enumerate(states, start=20):
        a = {"id": 12, "parent_id": 11, "child_index": 0, "x": 100.0, "y": 100.0, "target_x": 90.0,
             "target_y": 80.0, "mode": 4, "removed": 0, "speed": 85.0, "patrol_ax": 0.0, "patrol_ay": 0.0,
             "patrol_bx": 0.0, "patrol_by": 0.0, "path_index": 0, "use_target_path": 0, "weapons": []}
        a.update(st)
        tw = {"id": 11, "type": 1 << 1, "x": 120.0, "y": 70.0, "ul0": 0, "ul1": 0, "target_mode": 0x1, "rng": 7,
              "removed": 0, "weapons": []}
        out.append(Frame(slot=1, tick=t, frame={}, towers=[tw], aircraft=[a]))
    return out


def test_tower_commands_from_flight_state():
    names = lambda: SimpleNamespace(tower=lambda flag: "HeliPilot", power=lambda key: "?", classes=None)  # noqa: E731
    lock = {"mode": 8, "patrol_ax": 100.0, "patrol_ay": 100.0, "patrol_bx": 100.0, "patrol_by": 100.0}
    frames = _cmd_frames([{}, {}, lock, lock, {**lock, "target_x": 150.0, "target_y": 60.0},
                          {**lock, "target_x": 150.0, "target_y": 60.0},
                          {"mode": 2, "patrol_ax": 100.0, "patrol_ay": 100.0, "patrol_bx": 100.0, "patrol_by": 100.0},
                          {"mode": 2, "patrol_ax": 40.0, "patrol_ay": 50.0, "patrol_bx": 160.0, "patrol_by": 200.0},
                          {"mode": 4}])
    acts, notes = I.derive_actions(frames, names, None, local_slot=1, xform=lambda s, x, y: (x - 16.0, y),
                                   loadouts=((), ("HeliPilot",)))
    ref = I.ordinal_ref(0)
    cmds = [(a.tick, a.action) for a in acts if isinstance(a.action, A.TowerCommand)]
    assert cmds == [(22, A.TowerCommand(ref, "flight_mode", ("LockInPlace",))),
                    (24, A.TowerCommand(ref, "move_target", (134.0, 60.0))),
                    (26, A.TowerCommand(ref, "flight_mode", ("Patrol",))),
                    (27, A.TowerCommand(ref, "patrol", (24.0, 50.0, 144.0, 200.0))),
                    (28, A.TowerCommand(ref, "flight_mode", ("FollowPlayer",)))]
    assert any("TowerCommand from the recorded flight state: 3 flight_mode, 1 move_target, 1 patrol" in n
               for n in notes)
    # FollowPlayer targets stay SetCursor (no TowerCommand), the first frame carries the initial state
    assert [a.tick for a in acts if isinstance(a.action, A.SetCursor)] == [20]


# ---- a sim run with Helis, exported as v4, re-derived and replayed -------------------------------------------------
TICKS = 1900
TOWERS = ("DartMonkey", "HeliPilot")


def _config():
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=2)


def _spot(gd, side) -> tuple[float, float]:
    from bloonsim.engine import placement

    for y in range(60, 300, 20):
        for x in range(30, 220, 20):
            if placement.can_place(side, gd, "park", "HeliPilot", float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no HeliPilot spot on park")


CURSORS = {0: [(40.0, 250.0), (200.0, 60.0), (120.0, 160.0)], 1: [(200.0, 280.0), (30.0, 40.0)]}


def _scripted(gd):
    from bloonsim.match.match import Match

    m = Match.new(_config(), gd)
    spots = {p: _spot(gd, m.state.sides[p]) for p in (0, 1)}
    placed: dict[int, int] = {}
    script: dict[int, list[tuple[int, A.Action]]] = {}

    def before_step(match) -> None:
        t = match.tick
        for p in (0, 1):
            if p not in placed and match.state.players[p].cash >= 1200.0:
                match.submit(p, [A.PlaceTower("HeliPilot", *spots[p])])
                placed[p] = t
                for k, c in enumerate(CURSORS[p]):  # cursor moves after the placement
                    script.setdefault(t + 40 + 150 * k + 7 * p, []).append((p, A.SetCursor(*c)))
        for p, act in script.get(t, ()):
            match.submit(p, [act])

    return m, before_step, placed, script


@pytest.fixture(scope="module")
def heli_trace(gd, tmp_path_factory):
    from bloonsim.trace.sim_export import export_match

    m, before, placed, script = _scripted(gd)
    path = tmp_path_factory.mktemp("trace_v4") / "heli.btrace"
    export_match(m, path, TICKS, before_step=before)
    assert set(placed) == {0, 1} and all(r.accepted for r in m.state.action_results)
    assert max(script) < TICKS - 50
    return path, script


def test_sim_export_writes_aircraft(heli_trace):
    path, _ = heli_trace
    tr = Trace.open(path)
    assert tr.version == F.VERSION == 6 and tr.has_aircraft
    n = 0
    for fr in tr.frames():
        assert fr.aircraft is not None
        for a in fr.aircraft:
            n += 1
            assert a["mode"] == F.FLIGHT_FOLLOW_PLAYER and a["child_index"] == 0 and a["speed"] > 0
            assert a["parent_id"] in {t["id"] for t in fr.towers} and a["n_slots"] >= 1
    assert n > 1000


def test_cursor_derived_from_targets_replays_without_divergence(gd, heli_trace):
    path, script = heli_trace
    tr = Trace.open(path)
    acts, notes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd, local_slot=0)
    cur = [(a.tick, a.player, a.action) for a in acts if isinstance(a.action, A.SetCursor)]
    want = sorted((t, p, act) for t, lst in script.items() for p, act in lst)
    # plus one SetCursor per field at the placement frame: the aircraft's initial target pos + (0, -15)
    assert [c for c in cur if c in want] == want and len(cur) == len(want) + 2
    assert any("aircraft (trace v4)" in n and "(0 one tick later" in n for n in notes)
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(), acts, tol=0.0)
    assert not rep.diverged, rep.format()
    assert rep.frames_compared == 2 * TICKS and not rep.rejected


def test_delayed_cursor_is_caught_on_the_aircraft(gd, heli_trace):
    path, script = heli_trace
    tr = Trace.open(path)
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd, local_slot=0)
    t1 = min(t for t, lst in script.items() if any(p == 0 for p, _ in lst))
    i = next(k for k, a in enumerate(acts) if isinstance(a.action, A.SetCursor) and a.tick == t1 and a.player == 0)
    acts[i] = I.TimedAction(t1 + 5, 0, acts[i].action)
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(), acts, tol=0.0)
    assert rep.diverged and rep.tick == t1 and rep.slot == 0
    paths = [d.path for d in rep.differences]
    assert "aircraft[0].target_x" in paths and rep.first.path.startswith("aircraft[0].")
