"""[every-ab] / [every-send] Inputs derived from a subsampled trace (``BTDB_TRACE_EVERY`` = N > 1: one frame every N
ticks; docs/live/DATASET_2026-10-28.md section 2 and the data-ingest2 follow-up):

* an ability bought and fired between two kept frames (its ManuallyFired weapon first seen with its shot counted) is a
  use: the weapon starts from 0 shots on a tower listed before (dreadbloon 230343 ticks 61504-61553);
* a sent wave first seen after its queue count dropped (it started spawning) still names its BloonSetDef, by
  (bloon, interval): every interval is unique per bloon in ``gd.sends``.
"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

from bloonsim.data.sends import BloonSetDef
from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace import view
from bloonsim.trace.reader import Frame


def _names(tower: str = "SuperMonkey"):
    return lambda: SimpleNamespace(tower=lambda flag: tower, power=lambda key: "?", classes=None)


def _tower(ul1: int, weapons: list[dict]) -> dict:
    return {"id": 65, "type": 1, "removed": 0, "x": 100.0, "y": 100.0, "target_mode": 1, "ul0": 0, "ul1": ul1,
            "rng": 7, "weapons": weapons}


def _weapon(slot: int, manual: int, shots: int, state: int = 1) -> dict:
    return {"slot": slot, "manual": manual, "shots": shots, "state": state, "timer": 0.0}


def _uses(acts):
    return [(a.tick, a.action) for a in acts if isinstance(a.action, A.UseAbility)]


# ---- [every-ab] ---------------------------------------------------------------------------------------------------
def test_ability_bought_and_fired_between_two_frames_is_a_use():
    """Frame 0: the tower (no ability). Frame 4: the ability upgrade bought and its ability already fired once (shots
    1)."""
    ref = I.ordinal_ref(0)
    frames = [Frame(slot=1, tick=0, frame={"recorded_every": 4}, towers=[_tower(0, [_weapon(0, 0, 10)])]),
              Frame(slot=1, tick=4, frame={"recorded_every": 4},
                    towers=[_tower(1, [_weapon(0, 0, 12), _weapon(1, 1, 1)])]),
              Frame(slot=1, tick=8, frame={"recorded_every": 4},
                    towers=[_tower(1, [_weapon(0, 0, 14), _weapon(1, 1, 1)])])]
    acts, _ = I.derive_actions(frames, _names(), None)
    assert _uses(acts) == [(4, A.UseAbility(ref, 1))]
    ups = [a.tick for a in acts if isinstance(a.action, A.UpgradeTower)]
    assert ups == [4]  # the purchase in the same frame, before the use
    assert [(a.tick, type(a.action).__name__) for a in acts] == [(0, "PlaceTower"), (4, "UpgradeTower"),
                                                                 (4, "UseAbility")]


def test_ability_weapon_first_seen_unfired_is_no_use_and_counts_from_there():
    ref = I.ordinal_ref(0)
    frames = [Frame(slot=0, tick=0, frame={}, towers=[_tower(0, [_weapon(0, 0, 0)])]),
              Frame(slot=0, tick=1, frame={}, towers=[_tower(1, [_weapon(0, 0, 0), _weapon(1, 1, 0, state=2)])]),
              Frame(slot=0, tick=2, frame={}, towers=[_tower(1, [_weapon(0, 0, 0), _weapon(1, 1, 1)])])]
    acts, _ = I.derive_actions(frames, _names(), None)
    assert _uses(acts) == [(2, A.UseAbility(ref, 1))]


def test_ability_already_fired_on_a_tower_first_seen_is_no_use():
    """The trace starts mid-match (or the tower is new): an ability weapon with shots on a tower seen for the first
    time has no baseline, as before the fix."""
    frames = [Frame(slot=0, tick=0, frame={}, towers=[_tower(1, [_weapon(0, 0, 50), _weapon(1, 1, 3)])]),
              Frame(slot=0, tick=1, frame={}, towers=[_tower(1, [_weapon(0, 0, 51), _weapon(1, 1, 3)])])]
    acts, _ = I.derive_actions(frames, _names(), None)
    assert _uses(acts) == []


# ---- [every-send] -------------------------------------------------------------------------------------------------
def _sd(name, bloon, q, interval):
    return BloonSetDef(name, 0, bloon, q, interval, 25.0, 1.0, 0)


GD = SimpleNamespace(sends=(_sd("PinkGroup1", "Pink", 3, 0.05), _sd("PinkSpaced1", "Pink", 3, 0.5),
                            _sd("YellowGroup1", "Yellow", 5, 0.06), _sd("LeadGroup1", "Lead", 4, 0.2),
                            _sd("LeadSpaced1", "Lead", 2, 1.35)))


def test_find_send_falls_back_to_bloon_and_interval_when_the_count_dropped():
    assert I._find_send(GD, "Pink", 3, 0.05) == "PinkGroup1"  # the full count: unchanged
    assert I._find_send(GD, "Pink", 2, 0.05) == "PinkGroup1"  # was ?Pinkx2@0.05
    assert I._find_send(GD, "Pink", 1, 0.5) == "PinkSpaced1"
    assert I._find_send(GD, "Yellow", 3, 0.06) == "YellowGroup1"
    assert I._find_send(GD, "Lead", 1, 1.35) == "LeadSpaced1" and I._find_send(GD, "Lead", 3, 0.2) == "LeadGroup1"
    assert I._find_send(GD, "Pink", 2, 0.3) == "?Pinkx2@0.3"  # no interval within SEND_INTERVAL_RTOL
    assert I._find_send(GD, "Pink", 4, 0.05) == "?Pinkx4@0.05"  # more than any definition holds
    assert I._find_send(None, "Pink", 2, 0.05) == "?Pinkx2@0.05"


def test_sent_wave_first_seen_spawning_is_derived_with_its_definition():
    pink = next(f for f, n in view._BLOON_BY_FLAG.items() if n == "Pink")
    w = {"queue": 0, "id": 7, "ptr": 1, "bloon_type": pink, "count": 2, "raw_interval": 0.05, "camo": 0, "regen": 0}
    frames = [Frame(slot=0, tick=8, frame={"recorded_every": 4}, waves=[]),
              Frame(slot=0, tick=12, frame={"recorded_every": 4}, waves=[w])]
    acts, notes = I.derive_actions(frames, _names(), GD)
    assert [(a.tick, a.player, a.action) for a in acts] == [(11, 1, A.SendBloons("PinkGroup1", False, False))]
    assert not [n for n in notes if "no BloonSetDef" in n]


def test_every_send_interval_is_unique_per_bloon(gd):
    """The fallback's premise, on the game's own send definitions (6.24: 25 sets, 14 bloons)."""
    by = defaultdict(list)
    for s in (gd.sends.values() if isinstance(gd.sends, dict) else gd.sends):
        by[s.bloon].append(round(float(s.interval), 6))
    assert by and all(len(v) == len(set(v)) for v in by.values()), dict(by)
    # and no two intervals of one bloon lie within the fallback's tolerance of each other
    for v in by.values():
        v = sorted(v)
        assert all(b - a > I.SEND_INTERVAL_RTOL * b for a, b in zip(v, v[1:]))
