"""Spike Factory measured behaviour (the spike's flight; the RandomFire target point is another workstream's knob).

[VERIFY] Binary: CMotionCurveMovement::OnWeaponFired @0x1003fcbdc (scale by |fire dir|, one tower-RNG draw),
::Process @0x1003fcd82 (300-sample cache, a skipped tick when t reaches 1, OnCutOffEnd -> landed the tick after).
Data: SpikeFactory.weapon spike, curve [(0,0),(0.9,0),(1,0),(1,0)], Speed 115 (read x 0.625 = 71.875, ES §1.5),
OnlyCollidePastCutOff.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.engine import tasks
from bloonsim.engine.tasks import TaskContext
from bloonsim.rng import minstd_next


def _spike(gd):
    w = gd.weapons[("SpikeFactory", "SpikeFactory.weapon")]
    proj = w.tasks[0].children[0]
    assert proj.type == "Projectile"
    return proj


def test_spike_eases_out_and_lands_at_its_last_sample(vsim, gd):
    s = vsim()
    tw = s.place("SpikeFactory", 100.0, 900.0)
    rng0 = tw.rng_state
    tc = TaskContext(side=s.side, gd=s.gd, ctx=s.ctx(), owner_player=0, origin=(100.0, 160.0), tower=tw,
                     ref=("weapon", "SpikeFactory", "SpikeFactory.weapon"), path=(0, 0), heading=math.pi / 2,
                     target_point=(160.0, 160.0))
    tasks.run_task(_spike(gd), tc)
    p = [q for q in list(s.side.tasks.values()) + s.side.pending_tasks if q.kind == "projectile"][0]
    # the delay draw (RandomDelay absent) and HasRandomOrientation: two tower-RNG steps at fire
    assert tw.rng_state == minstd_next(minstd_next(rng0))
    xs = []
    for _ in range(52):
        s.step()
        xs.append((p.x, p.landed))
    assert xs[0][0] == pytest.approx(102.6602, abs=1e-3)  # eased: the first step is 2.66 u, not 1.20
    assert [lnd for _x, lnd in xs].index(True) == 51  # moves 50 ticks, skips 1, lands on the 52nd
    assert xs[-1][0] == pytest.approx(159.9992, abs=1e-3)
