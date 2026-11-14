"""[rhs] Red Hot Spikes placement derived from the spike pile (``trace.inputs.derive_actions``).

The power tower of a Track power fires once and is destroyed in its placement tick (FireWeaponAndDestroy), so a
trace never lists it; the use shows only as a tracker ``uses`` increment plus a new owner-less projectile with the
full 20 pierce (Battles TV trace btdb_20261017_164552_swamp_Arena_m1, tick 182: x 58, y 90)."""

from __future__ import annotations

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame
from bloonsim.trace.view import Names

POWERS = ["TrackPower_RedHotSpikes", "TowerPower_Boost", "BloonPower_Boost"]
RHS_KEY = 1 << 0
BOOST_KEY = 1 << 1


def _proj(ptr: int, x: float, y: float, *, owner: int = 77, pierce: int = 20, dead: int = 0) -> dict:
    return {"ptr": ptr, "vtable": 0, "owner_tower_id": owner, "dead": dead, "is_projectile": 1, "x": x, "y": y,
            "px": x, "py": y, "pierce": pierce, "hits": 0}


def _frame(t: int, uses: tuple[int, int], tasks: list[dict], towers: list[dict] = ()) -> Frame:
    powers = [{"key": RHS_KEY, "uses": uses[0]}, {"key": BOOST_KEY, "uses": uses[1]}]
    return Frame(slot=0, tick=t, frame={}, towers=list(towers), powers=powers, tasks=tasks, complete=True)


def _dart(tid: int) -> dict:
    return {"id": tid, "type": 1, "x": 10.0, "y": 10.0, "removed": 0, "ul0": 0, "ul1": 0, "rng": 1,
            "target_mode": 0x1, "weapons": []}


def test_rhs_position_from_new_pile(gd):
    dart = _dart(5)
    shot = _proj(100, 12.0, 11.0, owner=5, pierce=1)  # a tower's projectile: not a pile
    old_pile = _proj(101, 30.0, 30.0, owner=66)  # an earlier pile: not new
    frames = [
        _frame(0, (0, 0), [old_pile], [dart]),
        _frame(1, (1, 0), [old_pile, shot, _proj(102, 58.0, 90.0)], [dart]),  # RHS use, pile at (58, 90)
        _frame(2, (1, 1), [old_pile, shot], [dart]),  # Tower Boost: no position
        _frame(3, (2, 1), [old_pile, shot], [dart]),  # RHS use without a visible pile
    ]
    names = Names(["DartMonkey"], POWERS)
    acts, notes = I.derive_actions(frames, names, gd)
    pw = [(ta.tick, ta.action) for ta in acts if isinstance(ta.action, A.ActivatePower)]
    assert pw == [(1, A.ActivatePower("TrackPower_RedHotSpikes", 58.0, 90.0)),
                  (2, A.ActivatePower("TowerPower_Boost")),
                  (3, A.ActivatePower("TrackPower_RedHotSpikes"))]
    assert any("tick 3" in n and "no spike pile" in n for n in notes)
    # positions go through xform like tower positions
    acts, _ = I.derive_actions(frames, names, gd, xform=lambda s, x, y: (x - 8.0, y + 1.0))
    rhs = [ta.action for ta in acts if isinstance(ta.action, A.ActivatePower) and ta.action.x is not None]
    assert rhs == [A.ActivatePower("TrackPower_RedHotSpikes", 50.0, 91.0)]


def test_rhs_prefers_full_pierce_pile(gd):
    frames = [_frame(0, (0, 0), []),
              _frame(1, (1, 0), [_proj(200, 5.0, 5.0, pierce=3), _proj(201, 40.0, 41.0, pierce=20),
                                 _proj(202, 1.0, 1.0, dead=1)])]
    acts, _ = I.derive_actions(frames, Names([], POWERS), gd)
    assert [ta.action for ta in acts] == [A.ActivatePower("TrackPower_RedHotSpikes", 40.0, 41.0)]
