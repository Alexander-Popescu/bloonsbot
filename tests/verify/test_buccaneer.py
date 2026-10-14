"""Monkey Buccaneer measured behaviour.  [VERIFY]

Binary: CHarpoon::OnCollision @0x1003c8056 (no sub-tasks on contact), CHarpoon::OnCutOffEnd @0x1003c8200 (all
sub-tasks at the harpoon's target), CReturnToSenderMovement::Process @0x100403a9a (OnCutOffEnd + Terminate at the
origin without StartOnTarget). Data: MOABTakedown.weapon (Harpoon, ReturnToSender 1000 / 500, Damage 20000 Plasma
+ MultiLayerDamage Kill).
"""

from __future__ import annotations

import vharness as V

from bloonsim.engine import tasks
from bloonsim.engine.tasks import TaskContext


def test_base_shot(vsim):
    s, ticks, first = V.volley(vsim, "MonkeyBuccaneer", (), target=(60.0, 0.0))
    assert len(first) == 1 and first[0].speed == 525.0 * 0.625 and first[0].private["radius"] == 10.0
    assert s.spawn_state[first[0].id][3] == 5


def test_moab_takedown_harpoon_hits_only_its_target_on_return(vsim, gd):
    s = vsim()
    tw = s.place("MonkeyBuccaneer", 100.0, 900.0, (1, 1, 1, 1))  # out of range: its own guns stay quiet
    red = s.bloon("Red", 200.0, 160.0, health=1000.0)  # on the harpoon's line
    moab = s.bloon("MOAB", 300.0, 160.0)
    task = gd.weapons[("MonkeyBuccaneer", "MOABTakedown.weapon")].tasks[0]
    assert task.type == "Harpoon"
    tc = TaskContext(side=s.side, gd=s.gd, ctx=s.ctx(), owner_player=0, origin=(100.0, 160.0), tower=tw,
                     ref=("weapon", "MonkeyBuccaneer", "MOABTakedown.weapon"), path=(0,), heading=1.5707963,
                     target_bloon=moab)
    tasks.run_task(task, tc)
    hp0 = s.health(moab)
    s.step(5)  # flying out at 1000 u/s through the Red
    assert s.health(red) == 1000.0  # contact fires nothing
    assert s.health(moab) == hp0
    s.step(60)  # back at 500 u/s, dragging the MOAB; at the origin every sub-task fires on it
    b = s.side.bloons
    row = b.id.tolist().index(moab)
    assert s.health(red) == 1000.0
    assert bool(b.popped[row]) or not bool(b.alive[row])
