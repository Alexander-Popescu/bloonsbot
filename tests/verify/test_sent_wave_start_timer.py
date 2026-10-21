"""A sent wave's timer starts at the raw ``-Interval``, not at ``-interval`` (``duration / count``).  [VERIFY][p-wave]

ES §8.3: ``CBloonWave::CBloonWave`` @0x10034aaae sets ``interval = duration / count`` and ``timer = -Interval`` (the
``SWaveInfo`` value). The two are equal except where the float32 round trip ``f32(f32(q x Interval) / q)`` rounds:
in the game data only **YellowGroup1** (Quantity 5, Interval 0.06 -> interval 0.059999995). Session P
(``validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace``, frame 14507, slot 0): the local YellowGroup1
on the opponent mirror's queue records ``interval`` 0.059999994933605194 and ``timer`` -0.05999999865889549 =
``-f32(0.06)``. Before the fix the sim started at ``-0.059999994933605194`` (one float32 ulp off; the exact-compare
replay of P, ``test_private_park_economy.py::test_local_economy_diffs_clean_through_round_15``, diverged there). The
spawn ticks are unchanged (checked for every send below); the carried remainder moves by the ulp.
"""

from __future__ import annotations

import pytest

from bloonsim.f32 import f32

pytestmark = pytest.mark.needs_game_data


def test_yellow_group_starts_at_the_raw_interval(gd):
    from bloonsim.engine.spawning import sent_wave_runtime

    w = sent_wave_runtime(gd, "YellowGroup1", camo=False, regrow=False, sender=1)
    assert w.interval == 0.059999994933605194 and w.timer == -0.05999999865889549 == float(f32(-f32(0.06)))
    for s in gd.sends:  # every other send: the two agree, so nothing else moves
        r = sent_wave_runtime(gd, s.name, camo=False, regrow=False, sender=1)
        assert r.timer == float(f32(-f32(s.interval)))


def test_spawn_ticks_do_not_change(gd):
    """The fix moves no spawn tick for any send (the raw start is at most an ulp more negative)."""
    from bloonsim.constants import DT

    dt = f32(DT)

    def ticks(t: float, step: float, q: int) -> list[int]:
        out, n = [], 0
        while len(out) < q:
            n += 1
            t = f32(t + dt)
            if t >= step:
                t = f32(t - step)
                out.append(n)
        return out

    for s in gd.sends:
        q = int(s.quantity)
        iv = f32(s.interval)
        step = f32(f32(float(q) * iv) / float(q))
        assert ticks(f32(-iv), step, q) == ticks(f32(-step), step, q), s.name


def test_observation_head_lookup_finds_the_yellow_head(gd):
    """``observation._head_ticks`` walks the same recurrence from the raw start, so a YellowGroup1 head's
    ``(remaining_count, timer)`` is found (it is the key of the own-field send's first tick)."""
    from bloonsim.constants import DT
    from bloonsim.match.observation import _head_ticks, sent_first_delay, sent_start, sent_step

    d = gd.send("YellowGroup1")
    q = int(d.quantity)
    step, st0 = sent_step(q, float(d.interval)), sent_start(float(d.interval))
    t, rem, n = f32(st0), q, 0
    dt = f32(DT)
    while rem == q:
        n += 1
        t = f32(t + dt)
        if t >= step:
            t = f32(t - step)
            rem -= 1
    assert _head_ticks(step, q, st0)[(rem, float(t))] == n
    assert sent_first_delay(step, st0) == n - 1


def test_cpp_full_engine_agrees(gd):
    """The C++ full engine starts the wave at the same raw timer: the sends are bought during native ticks (C++
    ``fs_round.cpp`` ``sent_wave_runtime``), and the queue timers and the digests equal the Python engine's."""
    from bloonsim import fast
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.match.snapshot import state_digest

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")

    def build(core: str) -> Match:
        cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))), seed=0,
                          core=core)
        sc = Scenario(config=cfg, round=10, time_into_round=0.0,
                      players=(PlayerSpec(5000.0, 250.0, 100), PlayerSpec(5000.0, 250.0, 100)), natural_waves="none")
        return Match.from_state(build_state(sc, gd), gd)

    py, cf = build("py"), build("cpp_full")
    assert cf._full_tick(), "the scenario must run natively (no towers, sends only)"
    for m in (py, cf):
        m.submit(1, [SendBloons("RedGroup1"), SendBloons("YellowGroup1"), SendBloons("YellowGroup1")])
    timers = []
    for m in (py, cf):
        for _ in range(3):
            m.step()
        assert all(r.accepted for r in m.state.action_results), m.state.action_results
        q = m.state.sides[0].spawner.send_queue
        timers.append([(w.bloonset, w.timer) for w in q])
    assert timers[0] == timers[1]
    assert [t for b, t in timers[0] if b == "YellowGroup1"] == [-0.05999999865889549] * 2  # behind the head
    assert state_digest(py.state) == state_digest(cf.state)
    for _ in range(8):
        py.step(10)
        cf.step(10)
        assert state_digest(py.state) == state_digest(cf.state)
