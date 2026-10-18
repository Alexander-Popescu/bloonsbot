"""Trace format version 3: tower manual target point / facing / launch offset and the player's cursor (recaim).

Round trip of the new fields, version-1/2 traces still read (with and without a header schema), and
``derive_actions`` takes SetAimPoint straight from a recorded target point."""

from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path

from bloonsim.constants import TARGET_MODE_FLAGS
from bloonsim.match import actions as A
from bloonsim.trace import format as F
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame, Trace
from bloonsim.trace.view import Names
from bloonsim.trace.writer import TraceWriter


def _frame(path: Path, tower: dict, player: dict) -> None:
    with TraceWriter(path) as w:
        w.record(F.R_FRAME, {"slot": 0, "tick": 5})
        w.record(F.R_PLAYER, {"cash": 650.0, "lives": 150, **player})
        w.record(F.R_TOWER, {"id": 7, "type": 1, "x": 60.0, "y": 90.0, **tower})
        w.record(F.R_FRAME_END, {"slot": 0, "tick": 5})


def test_v3_round_trip(tmp_path):
    p = tmp_path / "v3.btrace"
    _frame(p, {"manual_x": 120.5, "manual_y": 33.25, "angle": 135.0, "launch_x": 12.0, "launch_y": -3.0,
               "launch_rot": 0.5, "manual_dirty": 1},
           {"has_input": 1, "touch_state": 6, "touch0_x": 1.0, "touch0_y": 2.0, "cursor_x": 200.25,
            "cursor_y": 150.5, "touch2_x": 3.0, "touch2_y": 4.0})
    tr = Trace.open(p)
    assert tr.version == F.VERSION == 4  # the v3 fields are still written by the v4 writer
    (fr,) = list(tr.frames())
    tw = fr.towers[0]
    assert (tw["manual_x"], tw["manual_y"], tw["angle"], tw["manual_dirty"]) == (120.5, 33.25, 135.0, 1)
    assert (tw["launch_x"], tw["launch_y"], tw["launch_rot"]) == (12.0, -3.0, 0.5)
    pl = fr.player
    assert (pl["has_input"], pl["touch_state"], pl["cursor_x"], pl["cursor_y"]) == (1, 6, 200.25, 150.5)
    assert (pl["touch0_x"], pl["touch2_y"]) == (1.0, 4.0)
    assert I.recorded_aim(tw) == (120.5, 33.25)


def test_v3_unrecorded_fields_default_to_nan(tmp_path):
    p = tmp_path / "nan.btrace"
    _frame(p, {}, {})
    (fr,) = list(Trace.open(p).frames())
    assert math.isnan(fr.towers[0]["manual_x"]) and math.isnan(fr.player["cursor_x"])
    assert fr.player["has_input"] == 0 and I.recorded_aim(fr.towers[0]) is None


def _old_trace(path: Path, version: int, with_schema: bool) -> None:
    """A trace as the version-1/2 recorder wrote it (old player / tower layouts)."""
    old = {**F.SCHEMAS, **F.LEGACY_V2}
    hdr = {"format": F.FORMAT_NAME, "version": version}
    if with_schema:
        hdr["records"] = [{"type": s.type, "name": s.name, "fmt": s.fmt, "fields": " ".join(s.fields)}
                          for s in old.values()]
    raw = b""
    for t, vals in ((F.R_FRAME, {"slot": 1, "tick": 9}), (F.R_PLAYER, {"cash": 800.0, "lives": 140}),
                    (F.R_TOWER, {"id": 3, "type": 2, "x": 10.0, "y": 20.0, "target_mode": 0x80}),
                    (F.R_FRAME_END, {"slot": 1, "tick": 9})):
        s = old[t]
        payload = struct.pack(s.fmt, *[vals.get(f, 0) for f in s.fields])
        raw += struct.pack("<HHI", t, 0, len(payload)) + payload
    js = json.dumps(hdr).encode()
    comp = zlib.compress(raw)
    path.write_bytes(F.MAGIC + struct.pack("<I", len(js)) + js + F.CHUNK_MAGIC
                     + struct.pack("<II", len(raw), len(comp)) + comp)


def test_old_traces_still_read(tmp_path):
    for version in (1, 2):
        for with_schema in (True, False):
            p = tmp_path / f"v{version}_{with_schema}.btrace"
            _old_trace(p, version, with_schema)
            tr = Trace.open(p)
            (fr,) = list(tr.frames())
            assert fr.player["cash"] == 800.0 and fr.player["lives"] == 140
            tw = fr.towers[0]
            assert (tw["id"], tw["x"], tw["target_mode"]) == (3, 10.0, 0x80)
            assert "manual_x" not in tw and "cursor_x" not in fr.player
            assert I.recorded_aim(tw) is None


def _tw(tid: int, mode: str, x: float, y: float, aim: tuple[float, float] | None) -> dict:
    d = {"id": tid, "type": 1, "x": x, "y": y, "removed": 0, "ul0": 0, "ul1": 0, "rng": 1,
         "target_mode": TARGET_MODE_FLAGS[mode], "weapons": []}
    if aim is not None:
        d["manual_x"], d["manual_y"] = aim
    return d


def test_derive_aim_from_recorded_point():
    aims = [(101.0, 100.0), (150.0, 120.0), (150.0, 120.0), (90.0, 80.0)]  # (101, 100) = placement default
    frames = []
    for t, a in enumerate(aims):
        towers = [_tw(1, "ManualPassive", 100.0, 100.0, a), _tw(2, "ManualActive", 50.0, 50.0, (70.0, 40.0)),
                  _tw(3, "ManualPassive", 10.0, 10.0, None)]  # no recorded point: fallback (needs gd: none)
        frames.append(Frame(slot=0, tick=t, frame={}, towers=towers, complete=True))
    acts, _ = I.derive_actions(frames, Names(["DartlingGun"], []))
    aimed = [(ta.tick, ta.action) for ta in acts if isinstance(ta.action, A.SetAimPoint)]
    assert aimed == [(0, A.SetAimPoint(-2, 70.0, 40.0)), (1, A.SetAimPoint(-1, 150.0, 120.0)),
                     (3, A.SetAimPoint(-1, 90.0, 80.0))]
    assert sum(isinstance(ta.action, A.PlaceTower) for ta in acts) == 3
    # xform maps the recorded point like tower positions
    acts, _ = I.derive_actions(frames, Names(["DartlingGun"], []), xform=lambda s, x, y: (x - 1.0, y))
    assert [ta.action for ta in acts if isinstance(ta.action, A.SetAimPoint)][1] == A.SetAimPoint(-1, 149.0, 120.0)
