"""The tick numbers of WORK_BREAKDOWN §2, re-derived from the ES model with float32 accumulation of dt.

These run without any workstream: they pin what the engine tests below must reproduce, and they would catch an
edit of the breakdown or of ES that changes a number. Tick convention used throughout the suite: "tick N" = the
N-th executed tick, i.e. ``MatchState.tick == N`` right after it (0-based index N-1).
"""

from __future__ import annotations

import math

import pytest

from bloonsim.constants import DT
from bloonsim.f32 import f32

from . import _oracle as O

pytestmark = pytest.mark.conformance


def test_dt_is_float32_sixtieth():
    assert DT == f32(1 / 60) == 0.01666666753590107


@pytest.mark.parametrize("seconds,start,ticks", [(6.0, 0.0, 360), (30.0, 15.0, 901), (12.0, 0.0, 721),
                                                 (3.0, 0.0, 181), (4.5, 0.0, 270), (4.0, 0.0, 241),
                                                 (2.0, 0.0, 121), (15.0, 0.0, 901)])
def test_float32_boundaries(seconds, start, ticks):
    """6 s -> 360 (income, round 1); 15 s from 15 -> 30: 901 (first boost); 12 s -> 721 (boost windows);
    3 s -> 181 (regrow); round-start timers 4.5/4.0/2.0; 15 s banana expiry."""
    assert O.ticks_until(seconds, start) == ticks


def test_income_payout_ticks():
    """ES §2.3: float32 timer, remainder carried; with no actions cash 650 -> 900 at tick 360, 3150 at 3600."""
    t, cash, paid = 0.0, 650.0, []
    for n in range(1, 3601):
        t = f32(t + DT)
        if t >= f32(6.0):
            t = f32(t - f32(6.0))
            cash += 250.0
            paid.append(n)
    assert paid[:3] == [360, 720, 1080]
    assert len(paid) == 10 and paid[-1] == 3600
    assert cash == 3150.0


@pytest.mark.parametrize("cd,fd,expected", [(0.75, 0.2, (46, 12)), (1.618, 0.2, (98, 12)), (0.8, 0.2, (49, 12))])
def test_weapon_interval_model(cd, fd, expected):
    """ES §6.1: Dart 0/0 58, Sniper 0/0 110, GlueGunner 0/0 61 ticks."""
    assert O.weapon_interval_ticks(cd, fd) == expected


def test_weapon_interval_from_raw_weapons(raw):
    def ticks(rel):
        w = raw(rel)
        return sum(O.weapon_interval_ticks(w["CooldownTime"], w["FireDelayTime"]))

    assert ticks("WeaponDefinitions/DartMonkey/DartMonkey.weapon") == 58
    assert ticks("WeaponDefinitions/SniperMonkey/SniperMonkey.weapon") == 110
    assert ticks("WeaponDefinitions/GlueGunner/GlueGunner.weapon") == 61


def test_tower_boost_dart_interval_model():
    """ES §9.2: Cooldown and FireDelay x0.55556 -> Dart 0/0 attacks every 26 + 7 = 33 ticks while boosted."""
    assert O.weapon_interval_ticks(O.boosted(0.75), O.boosted(0.2)) == (26, 7)


def test_reference_dart_fires_every_58_and_first_after_12():
    shots = O.ref_fire_ticks(400, lambda t: 0.75, lambda t: 0.2, target_from=10)
    assert shots[0] - 10 == 12
    assert set(O.diffs(shots) if hasattr(O, "diffs") else [b - a for a, b in zip(shots, shots[1:])]) == {58}


def test_reference_boost_shortens_running_cooldown():
    """A cooldown already running when the boost starts is shortened at once (ES §9.2, §6.1)."""
    boost_at = 12 + 20  # 20 ticks into the cooldown after the first shot (fired at tick 12)

    def cd(t):
        return O.boosted(0.75) if t >= boost_at else 0.75

    def fd(t):
        return O.boosted(0.2) if t >= boost_at else 0.2

    shots = O.ref_fire_ticks(200, cd, fd, target_from=0)
    assert shots[0] == 12
    assert shots[1] - shots[0] == 26 + 7  # the elapsed 20 ticks count against the boosted 26
    assert shots[2] - shots[1] == 33


def test_sent_wave_timing_model():
    """ES §8.3: RedGroup1 bloon k at ~(k+1) x 0.1 s after the wave becomes head (first 0.2 s, last 0.9 s), rounded
    up to whole ticks; sends never use BloonSpawnTimeMul."""
    offs = O.sent_wave_offsets(8, 0.1)
    assert len(offs) == 8
    for k, n in enumerate(offs, start=1):
        assert math.ceil((k + 1) * 0.1 * 60 - 1e-6) <= n <= math.ceil((k + 1) * 0.1 * 60) + 1
    # float32: -0.1 + 12 dt stays just below 0.1, so "0.2 s" is the 13th increment; the remainder then carries
    assert offs == [13, 19, 25, 31, 37, 43, 49, 55]


def test_natural_round1_model():
    offs = O.natural_wave_offsets(20, 0.0, 17.5125, 0.666666)
    assert offs[0] == 36  # 0.58375 s
    assert offs[-1] in (700, 701)  # 11.675 s


def test_boost_tracker_model():
    """ES §9.1: elapsed starts at MaxCooldown x 0.5 = 15 and is updated every tick -> ready after 901 ticks."""
    assert O.tracker_ready_tick(30.0) == 901
    assert O.tracker_ready_tick(0.0) == 0  # Red Hot Spikes


@pytest.mark.parametrize("r,expected", [(1, 73.5), (31, 73.5), (32, 74.2), (36, 77.0)])
def test_speed_formula_model(r, expected):
    """ES §3.1 with SpeedModifier 0.05: 70 x (1 + max(1, 1 + (r-31) x 0.2) x 0.05)."""
    assert O.bloon_speed(70, 1, 0.05, r) == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize("r,expected", [(85, 1.0), (102, 1.0), (103, 1.0330), (120, 2.00870)])
def test_late_speed_ramp_model(r, expected):
    assert O.late_speed_factor(r) == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize("bloon,r,hp", [("MOAB", 40, 920), ("ZOMG", 43, 23200), ("BFB", 35, 1820), ("MOAB", 31, 200)])
def test_moab_health_model(bloon, r, hp):
    base = {"MOAB": 200, "BFB": 700, "ZOMG": 4000}[bloon]
    assert O.moab_health(base, r) == pytest.approx(hp)


def test_lives_after_idle_rounds_model():
    """Idle vs idle: 150 -> 130 after round 1; cumulative RBE 105 through r3 and 190 through r4 -> both dead in r4."""
    from .research_tables import ROUNDS

    cum = [sum(r[5] for r in ROUNDS[1:k + 1]) for k in range(1, 5)]
    assert cum == [20, 50, 105, 190]
    assert 150 - cum[0] == 130 and 150 - cum[2] > 0 and 150 - cum[3] <= 0


@pytest.mark.parametrize("x", range(1, 31))
def test_freeplay_weights_model_matches_research(x):
    """rounds.md §6 table: percent chances per group for x = r - 43."""
    table = {1: (22, 23, 24, 24, 7), 2: (20, 21, 23, 23, 13), 3: (18, 19, 22, 23, 18), 4: (15, 18, 21, 22, 24),
             5: (13, 16, 20, 22, 29), 6: (11, 14, 19, 21, 35), 7: (9, 13, 19, 21, 38), 8: (6, 11, 18, 20, 45),
             9: (4, 9, 17, 19, 51), 10: (2, 8, 16, 19, 55), 11: (0, 6, 15, 18, 61), 12: (0, 4, 14, 18, 64),
             13: (0, 3, 14, 17, 66), 14: (0, 1, 13, 17, 69), 15: (0, 0, 12, 16, 72), 16: (0, 0, 11, 16, 73),
             17: (0, 0, 10, 15, 75), 18: (0, 0, 9, 14, 77), 19: (0, 0, 9, 14, 77), 20: (0, 0, 8, 13, 79),
             21: (0, 0, 7, 13, 80), 22: (0, 0, 6, 12, 82), 23: (0, 0, 5, 12, 83), 24: (0, 0, 4, 11, 85),
             25: (0, 0, 4, 11, 85), 26: (0, 0, 3, 10, 87), 27: (0, 0, 2, 9, 89), 28: (0, 0, 1, 9, 90),
             29: (0, 0, 0, 8, 92), 30: (0, 0, 0, 8, 92)}
    w = O.freeplay_weights(x)
    assert (w["Rainbow"], w["Ceramic"], w["MOAB"], w["BFB"], w["ZOMG"]) == table[x]


@pytest.mark.parametrize("r,groups", [(44, 3), (48, 4), (53, 5), (58, 6), (63, 7), (68, 8), (73, 9)])
def test_freeplay_group_count_model(r, groups):
    assert O.freeplay_group_count(r) == groups
