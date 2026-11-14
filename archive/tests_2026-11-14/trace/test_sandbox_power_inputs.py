"""[s-powers] / [s-bank] Sandbox inputs derived without tracker counts (``trace.inputs``).

A Sandbox field never counts a tracker's ``uses`` (session S trace: nine activations, every tracker at 0), so a
use is read from the frames: the first frame with tasks of an owner id that is no listed tower / aircraft and no
earlier power owner (the power tower, never recorded). The power is the tracker whose ``elapsed`` reset in that
frame, else the MaxCooldown-0 power whose root task classes and pile pierce match. The bank click is the v5
``balance`` dropping to 0 while the bank stays (S: 2162 -> 0 at frame 6328)."""

from __future__ import annotations

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame
from bloonsim.trace.view import Names

POWERS = ["TrackPower_RedHotSpikes", "TrackPower_LightningBolts", "TrackPower_MonkeyGlue",
          "TrackPower_EvenBetterBundles"]
RHS, LB, GLUE, BUNDLES = (1 << i for i in range(4))
#: vtable -> recorder class name
CLASSES = {1: "CProjectile", 2: "CEffectTask", 3: "CFireOverTimeTask"}


def _task(ptr: int, owner: int, vt: int, x: float = 0.0, y: float = 0.0, *, pierce: int | None = None) -> dict:
    d = {"ptr": ptr, "vtable": vt, "owner_tower_id": owner, "dead": 0, "is_projectile": int(pierce is not None),
         "x": x, "y": y, "px": x, "py": y, "pierce": pierce or 0, "hits": 0}
    return d


def _frame(t: int, elapsed: tuple[float, float, float, float], tasks: list[dict], towers: list[dict] = (),
           aircraft: list[dict] | None = None) -> Frame:
    powers = [{"key": k, "elapsed": e, "uses": 0} for k, e in zip((RHS, LB, GLUE, BUNDLES), elapsed)]
    return Frame(slot=0, tick=t, frame={}, towers=list(towers), powers=powers, tasks=tasks, complete=True,
                 aircraft=aircraft)


def _tower(tid: int, typ: int = 1, *, balance: float | None = None) -> dict:
    w = [] if balance is None else [{"slot": 2, "shots": 0, "balance": balance}]
    return {"id": tid, "type": typ, "x": 10.0, "y": 10.0, "removed": 0, "ul0": 0, "ul1": 0, "rng": 1,
            "target_mode": 0x1, "weapons": w}


def _names() -> Names:
    return Names(["DartMonkey", "BananaFarm"], POWERS, classes=dict(CLASSES))


def test_sandbox_power_uses_from_the_power_towers_tasks(gd):
    dart = _tower(5)
    frames = [
        _frame(0, (0, 4, 0, 0), [_task(100, 5, 1, 12.0, 11.0, pierce=1)], [dart]),  # the Dart's own dart: no use
        # a pile of 20 pierce from an unknown owner, no tracker moved: Red Hot Spikes at the pile
        _frame(1, (0, 4, 0, 0), [_task(101, 600, 1, 58.0, 90.0, pierce=20)], [dart]),
        # Lightning Bolts: the tracker's elapsed resets; drop point = the first positioned task (the effect)
        _frame(2, (0, 0.0167, 0, 0), [_task(101, 600, 1, 58.0, 90.0, pierce=20), _task(102, 602, 2, 30.0, 40.0),
                                      _task(103, 602, 3, 30.0, 40.0)], [dart]),
        # Projectile 40 + Effect: Monkey Glue (two roots) over Even Better Bundles (Projectile 40 alone)
        _frame(3, (0, 0.05, 0, 0), [_task(104, 604, 2, 70.0, 70.0), _task(105, 604, 1, 70.0, 70.0, pierce=40)],
               [dart]),
        # Projectile 40 alone: Even Better Bundles
        _frame(4, (0, 0.0667, 0, 0), [_task(106, 606, 1, 80.0, 81.0, pierce=40)], [dart]),
        # pierce 7 from an unknown owner matches no power: a note, no use; an aircraft's task is no power
        _frame(5, (0, 0.0833, 0, 0), [_task(107, 608, 1, 1.0, 1.0, pierce=7), _task(108, 9, 1, 2.0, 2.0, pierce=1)],
               [dart], aircraft=[{"id": 9, "type": 1, "x": 0.0, "y": 0.0}]),
    ]
    acts, notes = I.derive_actions(frames, _names(), gd, sandbox=True, classes=dict(CLASSES))
    pw = [(ta.tick, ta.action, ta.late) for ta in acts if isinstance(ta.action, A.ActivatePower)]
    assert pw == [(1, A.ActivatePower("TrackPower_RedHotSpikes", 58.0, 90.0), True),
                  (2, A.ActivatePower("TrackPower_LightningBolts", 30.0, 40.0), True),
                  (3, A.ActivatePower("TrackPower_MonkeyGlue", 70.0, 70.0), True),
                  (4, A.ActivatePower("TrackPower_EvenBetterBundles", 80.0, 81.0), True)]
    assert any("tick 5" in n and "owner 608" in n and "no use derived" in n for n in notes)
    assert any("4 power uses derived from the power towers' tasks" in n for n in notes)
    # the standalone reader gives the same uses with their owners; xform applies like tower positions
    uses = I.sandbox_power_uses(frames, _names(), gd, dict(CLASSES))
    assert uses == [(1, 0, "TrackPower_RedHotSpikes", 600, 58.0, 90.0),
                    (2, 0, "TrackPower_LightningBolts", 602, 30.0, 40.0),
                    (3, 0, "TrackPower_MonkeyGlue", 604, 70.0, 70.0),
                    (4, 0, "TrackPower_EvenBetterBundles", 606, 80.0, 81.0)]
    acts, _ = I.derive_actions(frames, _names(), gd, sandbox=True, classes=dict(CLASSES),
                               xform=lambda s, x, y: (x - 8.0, y + 1.0))
    assert [ta.action for ta in acts if isinstance(ta.action, A.ActivatePower)][0] == \
        A.ActivatePower("TrackPower_RedHotSpikes", 50.0, 91.0)


def test_sandbox_power_uses_only_in_sandbox(gd):
    """Outside Sandbox the trackers count: no tracker increment, no use (the uses path is unchanged)."""
    frames = [_frame(0, (0, 4, 0, 0), []), _frame(1, (0, 4, 0, 0), [_task(101, 600, 1, 58.0, 90.0, pierce=20)])]
    acts, notes = I.derive_actions(frames, _names(), gd, classes=dict(CLASSES))
    assert [ta.action for ta in acts if isinstance(ta.action, A.ActivatePower)] == []
    assert not any("power uses derived" in n for n in notes)


def test_bank_withdrawal_from_the_recorded_balance(gd):
    bank = _tower(7, typ=2, balance=500.0)
    frames = [
        _frame(0, (0, 4, 0, 0), [], [bank]),
        _frame(1, (0, 4, 0, 0), [], [_tower(7, typ=2, balance=750.0)]),  # deposits: no click
        _frame(2, (0, 4, 0, 0), [], [_tower(7, typ=2, balance=0.0)]),  # the click: balance to 0, bank stays
        _frame(3, (0, 4, 0, 0), [], [_tower(7, typ=2, balance=0.0)]),  # still 0: nothing
        _frame(4, (0, 4, 0, 0), [], [_tower(7, typ=2, balance=120.0)]),
        _frame(5, (0, 4, 0, 0), [], []),  # sold with 120 in it: a sale, not a withdrawal
    ]
    acts, _ = I.derive_actions(frames, _names(), gd, sandbox=True, classes=dict(CLASSES))
    kinds = [(ta.tick, ta.action) for ta in acts if not isinstance(ta.action, A.PlaceTower)]
    ref = I.ordinal_ref(0)
    assert kinds == [(2, A.WithdrawBank(ref)), (5, A.SellTower(ref))]
