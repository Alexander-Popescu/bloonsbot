"""[fix-farm] Farm upgrades during a round vs the real Battles TV trace btdb_20261017_164552_swamp_Arena_m1.

``CWeapon::HandleEvent(CTowerUpgradedEvent)`` @0x10036ccb4 (engine.weapons.on_tower_upgraded): while the round is
active an AllowFiringOnlyOnRoundStart weapon of the upgraded tower rescales its shot count to the new MaxShots
(``roundf(shots / old MaxShots * new MaxShots)``) and, with SpreadCooldownOverRound, takes ``CooldownTime =
round duration / new MaxShots`` at once; phase and timer are kept.

* Farm 811 (field 0): placed mid-round 1 at tick 745 (cooldown 5.7207441 / 2), 1/0 and 2/0 before its first shot;
  its cooldown ends at tick 794 (0.8167 s = 5.7207441 / 7), then 7 shots 51 ticks apart and capped cycling until
  round 2 (tick 1363). Before the fix the sim kept 5.7207441 / 2 (first divergence, tick 794).
* Farm 762 (field 1): 1/0 with 3 of 3 shots in round 2, bought 2/0 at tick 2142: shots 3 -> 7 (= 3 / 3 * 7) and
  its cooldown 5.6757331 / 7 ends at once.
* Farm 799 (field 0): bought 1/0 between rounds (tick ~265) with 2 shots: no rescale (the round is not active).
"""

from __future__ import annotations

import pytest

from bloonsim.f32 import f32
from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
WINDOW_R1 = 5.7207441329956055  # the trace's round.window (CRound::GetDuration, rm+0x3c) in round 1
WINDOW_R2 = 5.6757330894470215


# ---------------------------------------------------------------------------------------------------------------
# unit tests (no trace needed)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("shots,total,mx,expected", [
    (3, -3, 7, 7),  # farm 762 in the trace
    (0, -2, 7, 0),  # farm 811
    (1, -2, 3, 2),  # 1.5 rounds half up (MATHS::roundf: ceil when frac >= 0.5)
    (2, -7, 3, 1),  # 0.857 -> 1
    (1, -7, 3, 0),  # 0.428 -> 0
    (6, -15, 6, 2),  # 2.4 -> 2 (3/x -> 4/x: MaxShots 15 -> 6)
    (0, -1, 45, 0),  # a weapon swapped in by this upgrade: ctor TotalAmmo -1
    (5, 0, 7, 0),  # +0xfc == 0: x / 0 = inf -> cvttss2si indefinite -> 0
    (1, 1, 0, 0),  # Wired Funds (TotalAmmo 1, MaxShots 0): -0.0 -> 0
])
def test_rescale_shots(shots, total, mx, expected):
    from bloonsim.engine.weapons import rescale_shots

    assert rescale_shots(shots, total, mx) == expected


def test_mid_round_upgrade_respreads_the_running_cooldown(vsim):
    from bloonsim.engine import towers as T
    from bloonsim.engine.towers import WeaponPhase

    sim = vsim()
    sim.side.round.active = True
    sim.side.round.spawn_window = f32(10.0)
    tw = sim.place("BananaFarm", 60.0, 160.0)
    ws = tw.weapons[0]
    assert ws.phase == WeaponPhase.COOLDOWN and ws.cooldown_override == f32(5.0)  # 10 / MaxShots 2
    sim.step(30)
    timer = ws.timer
    T.apply_upgrade(sim.side, sim.gd, sim.ctx(), tw, 0, 0.0)  # 1/0: MaxShots 3
    assert ws.cooldown_override == f32(f32(10.0) / 3) and ws.phase == WeaponPhase.COOLDOWN and ws.timer == timer
    ws.shots_this_round = 3
    T.apply_upgrade(sim.side, sim.gd, sim.ctx(), tw, 0, 0.0)  # 2/0: MaxShots 7
    assert ws.cooldown_override == f32(f32(10.0) / 7) and ws.shots_this_round == 7


def test_upgrade_between_rounds_changes_nothing(vsim):
    from bloonsim.engine import towers as T
    from bloonsim.engine.towers import WeaponPhase

    sim = vsim()
    sim.side.round.active = False
    tw = sim.place("BananaFarm", 60.0, 160.0)
    ws = tw.weapons[0]
    assert ws.phase == WeaponPhase.IDLE and ws.cooldown_override is None  # fires at once, 1 s apart (ES §6.4)
    ws.shots_this_round = 2
    T.apply_upgrade(sim.side, sim.gd, sim.ctx(), tw, 0, 0.0)
    assert ws.shots_this_round == 2 and ws.cooldown_override is None


# ---------------------------------------------------------------------------------------------------------------
# the real trace
# ---------------------------------------------------------------------------------------------------------------

_CACHE: dict = {}


def _frames(slot: int, tid: int, lo: int, hi: int) -> dict[int, dict]:
    key = (slot, tid, lo, hi)
    if key not in _CACHE:
        from bloonsim.trace.reader import Trace

        out = {}
        for fr in Trace.open(TRACE).frames(slot):
            if fr.tick < lo:
                continue
            if fr.tick > hi:
                break
            t = next((t for t in fr.towers if t["id"] == tid and not t["removed"]), None)
            if t is not None:
                out[fr.tick] = dict(ul0=t["ul0"], ul1=t["ul1"],
                                    w=[(w["slot"], w["state"], round(w["timer"], 5), w["shots"]) for w in t["weapons"]],
                                    timers=[w["timer"] for w in t["weapons"]],
                                    round=fr.round["round"], active=fr.round["active"])
        _CACHE[key] = out
    return _CACHE[key]


def _replay(vsim, frames: dict[int, dict], window: float, t0: int, t1: int, *, place_at_t0: bool):  # noqa: ANN001, ANN202
    """Drive one farm through the real frames t0..t1 (path-0 upgrades applied in the tick they appear, before the
    TOWERS phase as APPLY_ACTIONS does). ``place_at_t0``: the farm is created in tick t0 (placement); otherwise it
    starts from the real weapon state of frame t0. Returns the ticks whose weapon state differs from the trace."""
    from bloonsim.engine import towers as T
    from bloonsim.engine.towers import WeaponPhase

    sim = vsim()
    sim.side.round.active = True
    sim.side.round.spawn_window = f32(window)
    sim.ms.tick = t0 - 1
    f0 = frames[t0]
    bad = []
    if place_at_t0:
        tw = sim.place("BananaFarm", 60.0, 160.0)
        start = t0
    else:
        tw = sim.place("BananaFarm", 60.0, 160.0, seq=(0,) * f0["ul0"])
        for (slot, state, _, shots), timer in zip(f0["w"], f0["timers"]):
            ws = tw.weapons[slot]
            ws.phase, ws.timer, ws.shots_this_round = WeaponPhase(state), f32(timer), shots
            ws.cooldown_override = f32(f32(window) / int(sim.gd.resolved("BananaFarm", (0,) * f0["ul0"])
                                                         .weapons[slot].params["MaxShots"]))
        start = t0 + 1
    for t in range(start, t1 + 1):
        prev = frames.get(t - 1)
        if prev is not None:
            for _ in range(frames[t]["ul0"] - prev["ul0"]):
                T.apply_upgrade(sim.side, sim.gd, sim.ctx(), tw, 0, 0.0)
        sim.step(1)
        got = [(w.slot, int(w.phase), round(float(w.timer), 5), w.shots_this_round) for w in tw.weapons if w is not None]
        if got != frames[t]["w"]:
            bad.append((t, frames[t]["w"], got))
    return bad


@pytest.mark.slow
@needs_trace(TRACE)
def test_farm_811_placed_mid_round_and_upgraded_matches_the_trace(vsim):
    fr = _frames(0, 811, 744, 1362)
    assert min(fr) == 745 and fr[745]["w"] == [(0, 1, 0.01667, 0)] and fr[745]["round"] == 1
    assert (fr[749]["ul0"], fr[750]["ul0"], fr[1362]["ul0"]) == (0, 1, 2)
    assert fr[794]["w"] == [(0, 0, 0.0, 0)] and fr[795]["w"] == [(0, 1, 0.0, 1)]  # cooldown 5.7207 / 7 ended
    assert fr[1101]["w"][0][3] == 7 and fr[1152]["w"][0][3] == 7  # capped: Fire refused, the weapon keeps cycling
    assert _replay(vsim, fr, WINDOW_R1, 745, 1362, place_at_t0=True) == []


@pytest.mark.slow
@needs_trace(TRACE)
def test_farm_762_upgrade_with_all_shots_fired_rescales_the_count(vsim):
    fr = _frames(1, 762, 2125, 2200)
    assert fr[2141]["ul0"] == 1 and fr[2141]["w"][0][3] == 3 and fr[2142]["ul0"] == 2 and fr[2142]["round"] == 2
    assert fr[2142]["w"] == [(0, 0, 0.0, 7)]  # shots 3 -> 7, the cooldown 5.6757 / 7 ended in the upgrade tick
    assert _replay(vsim, fr, WINDOW_R2, 2125, 2200, place_at_t0=False) == []


@pytest.mark.slow
@needs_trace(TRACE)
def test_farm_799_upgrade_between_rounds_keeps_its_shots():
    fr = _frames(0, 799, 255, 330)
    up = next(t for t in sorted(fr) if fr[t]["ul0"] == 1)
    assert fr[up]["active"] == 0 and fr[up - 1]["w"][0][3] == 2 and fr[up]["w"][0][3] == 2
    assert fr[321]["w"] == [(0, 1, 0.0, 3)]  # the third (new MaxShots 3) bunch, data CooldownTime 1.0 apart
