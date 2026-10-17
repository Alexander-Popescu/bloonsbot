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
PARK = trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace")
MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
WINDOW_R1 =5.7207441329956055  # the trace's round.window (CRound::GetDuration, rm+0x3c) in round 1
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


def _frames(slot: int, tid: int, lo: int, hi: int, trace=TRACE) -> dict[int, dict]:  # noqa: ANN001
    key = (str(trace), slot, tid, lo, hi)
    if key not in _CACHE:
        from bloonsim.trace.reader import Trace

        out = {}
        for fr in Trace.open(trace).frames(slot):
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
@needs_trace(MINE)
@pytest.mark.parametrize("t0,t1,up,window,before,after", [
    # round 4: 0/0 -> 1/0 with 2 of 2 shots: shots 2 -> 3, timer carries on (0.85), cooldown 17.8746 / 3
    (4770, 4800, 4792, 17.87464714050293, (0, 1, 2), (0, 1, 0.85, 3)),
    # round 6: 1/0 -> 2/0 with 3 of 3 shots (in place, not a new weapon): shots 3 -> 7; the running cooldown (3.18 s)
    # is past 12.13 / 7 = 1.7329, so it ends in the upgrade tick (WINDUP), the refused Fire follows at 6935, then the
    # weapon cycles every 105 ticks (7039, 7144)
    (6900, 7150, 6934, 12.129986763000488, (0, 1, 3), (0, 0, 0.0, 7)),
])
def test_mine_farm_935_upgrades_match_the_trace(vsim, t0, t1, up, window, before, after):
    fr = _frames(0, 935, t0, t1, MINE)
    assert fr[up]["ul0"] == fr[up - 1]["ul0"] + 1 and fr[up]["active"] == 1
    assert (fr[up - 1]["w"][0][0], fr[up - 1]["w"][0][1], fr[up - 1]["w"][0][3]) == before
    assert fr[up]["w"] == [after]
    assert _replay(vsim, fr, window, t0, t1, place_at_t0=False) == []


@pytest.mark.slow
@needs_trace(PARK)
@pytest.mark.parametrize("slot,tid,t0,t1,window", [
    # round 1, 0/0 with 1 of 2 shots, bought 1/0 between 1440 and 1463: shots 1 -> roundf(1.5) = 2, the running
    # cooldown (5.08 s) is past 11.675 / 3 = 3.89 s: WINDUP in the upgrade tick, third and last shot at 1464
    (1, 712, 1440, 1710, 11.674988746643066),
    # round 2, 0/0 with 0 shots, 1/0 bought between 1800 and 1830: cooldown 9.136 / 3 ends at timer 3.05 (tick 1902)
    (0, 1079, 1800, 1910, 9.13598918914795),
])
def test_park_farm_upgrades_match_the_trace(vsim, slot, tid, t0, t1, window):
    fr = _frames(slot, tid, t0, t1, PARK)
    assert fr[t0]["ul0"] == 0 and fr[t1]["ul0"] == 1 and all(fr[t]["active"] == 1 for t in fr)
    if tid == 712:
        assert fr[1463]["w"] == [(0, 0, 0.0, 2)] and fr[1464]["w"] == [(0, 1, 0.0, 3)]
    else:
        assert fr[1902]["w"] == [(0, 0, 0.0, 0)] and fr[1903]["w"] == [(0, 1, 0.0, 1)]
    assert _replay(vsim, fr, window, t0, t1, place_at_t0=False) == []


@pytest.mark.slow
@pytest.mark.parametrize("name", ["btdb_20261017_163720_mine_Arena_m1", "btdb_20261017_164552_swamp_Arena_m1",
                                  "btdb_20261017_170603_park_Arena_m1"])
def test_round_active_never_clears_after_round_1_outside_sandbox(name):
    """[fix-farm] CRoundManager+0x40 (round.active) is cleared at a round end only when SandboxGame == 1
    (CGame::HandleEvent(CRoundEndedEvent) 0x100217994-0x1002179a0): on every Battles TV trace it is 0 before round 1
    and 1 on every frame from the round-1 start on, through every round end."""
    from tests.conftest import require_trace

    from bloonsim.trace.reader import Trace

    path = require_trace(trace_path(f"battles_tv/{name}.btrace"))
    for slot in (0, 1):
        seen_r1, rounds = False, set()
        for fr in Trace.open(path).frames(slot):
            r = fr.round
            if r["round"] >= 1:
                seen_r1 = True
                rounds.add(r["round"])
                assert r["active"] == 1, (slot, fr.tick, r)
            else:
                assert r["active"] == 0, (slot, fr.tick, r)
        assert seen_r1 and len(rounds) >= 3


@pytest.mark.slow
@needs_trace(TRACE)
def test_farm_799_upgrade_between_rounds_keeps_its_shots():
    fr = _frames(0, 799, 255, 330)
    up = next(t for t in sorted(fr) if fr[t]["ul0"] == 1)
    assert fr[up]["active"] == 0 and fr[up - 1]["w"][0][3] == 2 and fr[up]["w"][0][3] == 2
    assert fr[321]["w"] == [(0, 1, 0.0, 3)]  # the third (new MaxShots 3) bunch, data CooldownTime 1.0 apart
