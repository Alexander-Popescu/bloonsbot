"""[sim-chinook-ability] A Heli x/4 Vital Supplies use derived from its crate (``trace.inputs``;
docs/simulator/CHINOOK_ABILITY_2026-10-23.md).

A v1-v3 trace records no aircraft and no aircraft weapons (swamp Battles TV: the Heli tower has no weapon records), so
the use is the frame where a new ``CCollectableTask`` owned by the aircraft (the parent's id + 1) appears:
``UseAbility(parent, 8)``. Task memory is reused (swamp 8393: the crate sits at the address of another aircraft's
``CEffectTask`` of the frame before), so a crate is new by (pointer, owner), not by pointer.
"""

from __future__ import annotations

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame
from bloonsim.trace.view import Names

HELI = 1 << 0
CLASSES = {1: "16CCollectableTask", 2: "11CEffectTask", 3: "11CProjectile"}


def _tower(tid: int, ul1: int) -> dict:
    return {"id": tid, "type": HELI, "x": 70.0, "y": 280.0, "removed": 0, "ul0": 0, "ul1": ul1, "rng": 1,
            "target_mode": 0x1, "weapons": []}


def _task(ptr: int, owner: int, vt: int) -> dict:
    return {"ptr": ptr, "vtable": vt, "owner_tower_id": owner, "dead": 0, "is_projectile": int(vt == 3),
            "x": 60.0, "y": 270.0, "px": 60.0, "py": 270.0, "pierce": 0, "hits": 0, "elapsed": 0.0}


def _frame(t: int, towers: list[dict], tasks: list[dict]) -> Frame:
    return Frame(slot=0, tick=t, frame={}, towers=towers, tasks=tasks, complete=True)


def test_crate_of_a_list_aircraft_is_a_use(gd):
    frames = [_frame(0, [_tower(822, 0)], []), _frame(1, [_tower(822, 3)], []), _frame(2, [_tower(822, 4)], []),
              # the aircraft (823) fires a dart: no use; another owner's effect at the pointer the crate takes next
              _frame(3, [_tower(822, 4)], [_task(500, 823, 3), _task(700, 900, 2)]),
              _frame(4, [_tower(822, 4)], [_task(700, 823, 1), _task(701, 823, 2)]),  # the crate + its effect
              _frame(5, [_tower(822, 4)], [_task(700, 823, 1)]),  # the same crate: no second use
              _frame(6, [], [_task(700, 823, 1)])]  # sold, crate pending
    acts, _notes = I.derive_actions(frames, Names(["HeliPilot"], [], classes=dict(CLASSES)), gd,
                                    classes=dict(CLASSES))
    uses = [(a.tick, a.action) for a in acts if isinstance(a.action, A.UseAbility)]
    ref = next(a.action.tower_id for a in acts if isinstance(a.action, A.UpgradeTower))
    assert uses == [(4, A.UseAbility(ref, 8))]
    assert any(isinstance(a.action, A.SellTower) for a in acts)


def test_no_crate_ability_below_x4(gd):
    frames = [_frame(0, [_tower(822, 3)], []), _frame(1, [_tower(822, 3)], [_task(700, 823, 1)])]
    acts, _ = I.derive_actions(frames, Names(["HeliPilot"], [], classes=dict(CLASSES)), gd, classes=dict(CLASSES))
    assert not [a for a in acts if isinstance(a.action, A.UseAbility)]
    assert I.aircraft_crate_slot(gd, "HeliPilot", (1, 1, 1, 1)) == 8
    assert I.aircraft_crate_slot(gd, "HeliPilot", (1, 1, 1)) is None
    assert I.aircraft_crate_slot(gd, "MonkeyAce", (1, 1, 1, 1)) is None  # Ground Zero drops no crate
