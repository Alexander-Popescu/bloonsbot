"""ROADMAP A6, gap G2: the first Tower Boost / Bloon Boost ready tick, read from a real trace (ES §9.1).

Trace 7 (``battles_tv/btdb_20261017_163720_mine_Arena_m1``, Battles TV, mine; the plan's measurement 3): slot 0's
Tower Boost and Bloon Boost trackers record ``elapsed`` = 29.96644 (frame 898), 29.98310 (899), 29.99977 (900),
30.01644 (901), then stay at 30.01644 (``PowerUseTracker::Update`` adds dt only while ``elapsed < duration``). Frame
``t`` shows exactly ``t`` float32 additions of dt to the initial 15.0, so the first update is in frame 1 and the
tracker is first ready (``IsReady``: ``elapsed >= 30``) after **901 updates**, in frame 901; "900" is wrong.

The sim, under the diff's standard offset for this trace (1: trace round 1 at frame 360, sim at 359), has the same
float32 values in the same frames and is first ready in frame 901. A use is applied before the tick's tracker update
(the mirror's Tower Boost use at frame 10817 shows ``elapsed`` = dt in its own frame), so the earliest accepted use is
the next tick: sim tick index 901 (frame 902), which ``tests/conformance/test_engine_powers.py`` pins as ES#13.
"""

from __future__ import annotations

import dataclasses

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
TB, BB = "TowerPower_Boost", "BloonPower_Boost"
FRAMES = range(896, 904)
#: measurement 3 of the Phase A plan (float32 values printed to 5 decimals)
RECORDED = {898: 29.96644, 899: 29.98310, 900: 29.99977, 901: 30.01644}


def _accumulated(n: int, start: float = 15.0) -> float:
    """``start`` plus ``n`` float32 additions of dt (``CCryptVar<float>::operator+=``)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    x = f32(start)
    for _ in range(n):
        x = f32(x + DT)
    return x


@pytest.fixture(scope="module")
def real() -> dict[int, dict[str, tuple[float, int]]]:
    """Slot 0's trackers in frames 896-903: {frame: {power: (elapsed, uses)}}."""
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(str(TRACE))
    nm = Names.of_trace(tr)
    out: dict[int, dict[str, tuple[float, int]]] = {}
    for fr in tr.frames(0):
        if fr.tick > FRAMES[-1]:
            break
        if fr.tick in FRAMES:
            out[fr.tick] = {nm.power(p["key"]): (float(p["elapsed"]), int(p["uses"])) for p in fr.powers}
    assert sorted(out) == list(FRAMES)
    return out


@pytest.fixture(scope="module")
def sim() -> tuple[dict[int, dict[str, tuple[float, int]]], int]:
    """The sim's slot 0 trackers at ``state.tick`` = frame - offset + 1, and the offset."""
    from bloonsim.match.match import Match

    from tests.trace_real._powers import trace_config

    cfg, gd, offset = trace_config(TRACE)
    m = Match.new(cfg, gd)
    out: dict[int, dict[str, tuple[float, int]]] = {}
    while m.tick < FRAMES[-1] - offset + 1:
        m.step()
        frame = m.tick + offset - 1
        if frame in FRAMES:
            out[frame] = {t.power: (float(t.elapsed), int(t.uses)) for t in m.state.players[0].powers}
    return out, offset


@needs_trace(TRACE)
def test_trace_shows_901_float32_updates(real):
    for frame, value in RECORDED.items():
        for power in (TB, BB):
            elapsed, uses = real[frame][power]
            assert uses == 0
            assert elapsed == pytest.approx(value, abs=5e-6)
    for frame in FRAMES:
        n = min(frame, 901)  # frame t holds t updates until the tracker is full
        assert real[frame][TB][0] == real[frame][BB][0] == _accumulated(n), frame
    assert _accumulated(900) < 30.0 <= _accumulated(901)
    ready = [f for f in FRAMES if real[f][TB][0] >= 30.0]
    assert ready[0] == 901
    assert real[902][TB] == real[903][TB] == real[901][TB]  # Update stops at elapsed >= duration


@needs_trace(TRACE)
def test_sim_trackers_match_the_trace_frame_for_frame(real, sim):
    simv, offset = sim
    assert offset == 1  # the diff's auto offset for this trace (round 1: trace frame 360, sim 359)
    for frame in FRAMES:
        for power in (TB, BB, "TrackPower_RedHotSpikes"):
            assert simv[frame][power] == real[frame][power], (frame, power)
    first_ready = {src: min(f for f in FRAMES if v[f][TB][0] >= 30.0) for src, v in (("real", real), ("sim", simv))}
    assert first_ready == {"real": 901, "sim": 901}


@needs_trace(TRACE)
def test_sim_first_accepted_use_is_the_tick_after_the_ready_frame():
    """Tick index 900 (frame 901) applies the use before its tracker update (29.99977 < 30): refused; tick index 901
    (frame 902) accepts it."""
    from bloonsim.match.actions import ActivatePower, RejectReason
    from bloonsim.match.match import Match

    from tests.trace_real._powers import trace_config

    cfg, gd, offset = trace_config(TRACE)
    m = Match.new(dataclasses.replace(cfg, spectator=False), gd)
    m.step(899)
    results = {}
    for _ in range(3):
        tick = m.tick
        m.submit(0, [ActivatePower(TB)])
        m.step()
        r = [r for r in m.state.action_results if r.tick == tick and isinstance(r.action, ActivatePower)][-1]
        results[tick] = r.reason if not r.accepted else "accepted"
        if r.accepted:
            break
    assert results == {899: RejectReason.POWER_NOT_READY, 900: RejectReason.POWER_NOT_READY, 901: "accepted"}
    assert 901 + offset == 902
