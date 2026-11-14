"""The importer's event log stays in nondecreasing tick order (the engine's invariant ``EventLog.since`` relies on).

``EventLog.since(t)`` scans back from the end and stops at the first event older than ``t``. The importer's
SEND_STARTED of a wave seen queued behind and promoted with one timer increment carries ``T - 2``, after the same
frame's TOWER_PLACED at ``T - 1``: appended last it hid that TOWER_PLACED from the Observation (``since(T - 1)``).
``Importer._emit`` inserts by tick instead, never before the current update's first event (``live.actuate`` reads the
log by position).
"""

from __future__ import annotations

import math

import pytest

pytestmark = pytest.mark.needs_game_data

TOWERS = ("Bloonchipper", "DartMonkey", "MonkeyApprentice")


def _importer(gd):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace.sim_export import SimExporter
    from bloonsim.trace.view import Names

    ex = SimExporter(gd)
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(TOWERS), Loadout(TOWERS)), seed=1)
    return Importer(LiveContext(gd=gd, config=cfg, names=Names(ex.tower_names, ex.power_names, 0, 1), local_slot=0,
                                offset=0, rects=None, path_index_is_route=True)), ex


def _wave(index, wid, flag, count, interval, timer):
    return {"queue": 0, "camo": 0, "regen": 0, "sent": 1, "index": index, "bloon_type": flag, "count": count,
            "raw_interval": interval, "duration": interval * count, "id": wid, "interval": interval, "timer": timer,
            "n_mods": 0, "ptr": 1000 + wid}


def _frame(slot, tick, waves=(), towers=()):
    from bloonsim.trace.reader import Frame

    return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "clock": math.nan}, waves=list(waves),
                 towers=list(towers), complete=True)


def _dart(ex):
    return {"id": 77, "type": 1 << ex.tower_names.index("DartMonkey"), "x": 100.0, "y": 150.0, "ul0": 0, "ul1": 0,
            "spent": 200, "target_mode": 0, "rng": 1, "removed": 0, "weapons": [], "manual_x": math.nan,
            "manual_y": math.nan, "angle": math.nan}


def test_send_started_behind_a_same_frame_event_keeps_the_order(gd):
    """Frame 11: wave 7 at the head, wave 8 queued behind (fresh). Frame 12: wave 7 gone, wave 8 the head with one
    timer increment (n = 1: SEND_STARTED at T - 2 = 11) and a tower placed (TOWER_PLACED at T - 1 = 12, emitted
    first). The log stays sorted and ``since(12)`` still holds the TOWER_PLACED; the Observation lists it."""
    from bloonsim.constants import BLOON_TYPE_FLAGS, DT
    from bloonsim.f32 import f32
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import build_observation, sent_step

    imp, ex = _importer(gd)
    red = gd.send("RedGroup1")
    q, iv = int(red.quantity), float(red.interval)
    step = sent_step(q, iv)
    flag = BLOON_TYPE_FLAGS[red.bloon]
    fresh = f32(-iv)
    frames = [
        (10, [], []),
        (11, [_wave(0, 7, flag, 1, step, f32(step - DT)), _wave(1, 8, flag, q, step, fresh)], []),
        (12, [_wave(0, 8, flag, q, step, f32(fresh + DT))], [_dart(ex)]),
    ]
    for i, (t, waves, towers) in enumerate(frames):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, waves, towers), 1: _frame(1, t)}, seq=i))
    ev = imp.ms.events.events
    ticks = [e.tick for e in ev]
    assert ticks == sorted(ticks), [(e.kind.value, e.tick) for e in ev]
    started = [e for e in ev if e.kind.value == "send_started" and e.data["starts_tick"] == 12]
    assert len(started) == 1 and started[0].tick == 11  # the n = 1 promotion of a wave seen behind: T - 2
    assert [e.kind.value for e in imp.ms.events.since(12)] == ["tower_placed"]
    obs = build_observation(imp.ms, gd, 0, VisibilityConfig.memory(), 12)
    assert [e.kind.value for e in obs.events if e.kind.value == "tower_placed"] == ["tower_placed"]
    assert not imp.ctx.notes


def test_planted_out_of_order_emit(gd):
    """A planted append older than the update's other events lands before them (stable for equal ticks); one older
    than an earlier update's events stays after them (a positional reader never sees an event twice or misses one)
    and is noted."""
    imp, _ex = _importer(gd)
    ev = imp.ms.events.events
    imp._ev_mark = 0
    imp._emit("tower_placed", 20, 0, 0, {"type": "DartMonkey"})
    imp._emit("tower_placed", 20, 0, 0, {"type": "Bloonchipper"})
    imp._emit("send_started", 19, 1, 0, {"bloonset": "RedGroup1", "starts_tick": 20})
    assert [(e.tick, e.kind.value) for e in ev] == [(19, "send_started"), (20, "tower_placed"), (20, "tower_placed")]
    assert [e.data["type"] for e in ev[1:]] == ["DartMonkey", "Bloonchipper"]  # emission order kept
    assert len(imp.ms.events.since(20)) == 2 and len(imp.ms.events.since(19)) == 3
    cursor = len(ev)  # a reader by position (live.actuate) has read everything so far
    imp._ev_mark = len(ev)  # the next update
    imp._emit("tower_placed", 22, 0, 0, {"type": "DartMonkey"})
    imp._emit("send_started", 21, 1, 0, {"bloonset": "RedGroup1", "starts_tick": 22})
    assert [e.tick for e in ev[cursor:]] == [21, 22]
    assert not imp.ctx.notes
    imp._ev_mark = len(ev)
    imp._emit("send_started", 18, 1, 0, {"bloonset": "RedGroup1", "starts_tick": 19})  # older than read events
    assert ev[-1].tick == 18 and len(ev) == cursor + 3 and imp.ctx.notes
