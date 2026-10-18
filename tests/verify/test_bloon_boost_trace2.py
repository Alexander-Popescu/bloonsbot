"""Bloon Boost on a spectator's mirror: the window's start tick and the statuses it puts on sent bloons.  [fix-sends]

Binary: ``CBloonManager::Add`` builds ``CModifySpeedStatusEffect(BloonSpeedBoost, SM, remaining)``
(0x1001097ba-0x100109838, duration = remaining = the modifier's remaining time, ctor @0x1001e1bea); its ``Process``
(@0x1001e1d54) subtracts dt and expires at remaining <= 0; ``GetCopy`` (@0x1001e1c90) gives a child the full duration.
A spectator receives the cast as one message and fires the power at once (``HandleActivatedBloonBoost`` @0x1004db6aa
-> ``ActivateBloonBoost`` @0x1004d4e46), so the window starts before the cast tick's BLOONS upkeep.

Real trace ``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`` (spectating), field 1: player 0's Bloon Boost
use appears in frame 1438; the Red 271 spawned in frame 1440 carries BloonSpeedBoost 11.950001 (= 12 - 3 dt) and the
whole group loses it in frame 2158 (720 frames after the cast). The Blue 308 (spawned in frame 1471, 11.433342) pops
into the Red 480 in frame 1705; the child gets BloonSpeedBoost 11.433342 (the parent's duration). With the window
started one tick late (the old spectator path through a bloon_boost message) every expiry came one tick late.
"""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"
SPEED = 1 << 20
CAST, FIRST, LOST = 1438, 1440, 2158
BLUE_SPAWN, BLUE_POP = 1471, 1705


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(1):
        if fr.tick > LOST:
            break
        if fr.slot == 1 and fr.tick in (CAST - 1, CAST, FIRST, BLUE_SPAWN, BLUE_POP, LOST - 1, LOST):
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def _bloon(fr, bid):
    return next(b for b in fr.bloons if b["id"] == bid and not b["removed"])


def _st(b, bit):
    return next((s for s in b["statuses"] if s["type"] == bit), None)


def test_trace_window_and_expiry(trace):
    F = trace[0]
    s = _st(_bloon(F[FIRST], 271), SPEED)
    assert s["remaining"] == pytest.approx(11.950001, abs=1e-6) and s["duration"] == s["remaining"]
    assert _st(_bloon(F[LOST - 1], 271), SPEED) is not None and _st(_bloon(F[LOST], 271), SPEED) is None
    child = _st(_bloon(F[BLUE_POP], 480), SPEED)
    assert child["remaining"] == pytest.approx(_st(_bloon(F[BLUE_SPAWN], 308), SPEED)["duration"], abs=1e-6)


@pytest.fixture(scope="module")
def sim(trace):
    """Spectator match on the trace's rules: player 0 casts Bloon Boost in the step that makes "frame 1438"; a sent Red
    appears after the step of frame 1440 and a sent Blue after the step of frame 1471; the Blue is popped in frame
    1705. Records the statuses of interest per frame."""
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    F, st, gd = trace
    los = tuple(Loadout(tuple(st.towers[i]), tuple(st.powers[i])) for i in (0, 1))
    m = Match.new(MatchConfig(map_name=st.map_name, loadouts=los, map_sides=st.map_sides, mode=st.mode,
                              ruleset=st.ruleset, spectator=True), gd)
    for t in m.state.players[0].powers:
        t.elapsed = 1000.0
    side = m.state.sides[1]
    frame = CAST - 1  # the frame the last step produced
    m.submit(0, [ActivatePower("BloonPower_Boost")])
    out: dict[str, dict[int, object]] = {"red": {}, "blue": {}, "child": {}}
    ids: dict[str, int] = {}

    def add(kind: str) -> int:
        ctx = StepContext(ms=m.state, gd=gd, tick=m.state.tick, slot=1)
        return eb.add_bloon(side, gd, ctx, kind, sent=True, camo=False, regrow=False)

    while frame < LOST:
        m.step()
        frame += 1
        if frame == FIRST:
            ids["red"] = add("Red")
        if frame == BLUE_SPAWN:
            ids["blue"] = add("Blue")
        if frame == BLUE_POP - 1:
            eb.mark_damage(side, side.bloons.row_of(ids["blue"]), 0.0)
        if frame == BLUE_POP:
            b = side.bloons
            ids["child"] = next(int(b.id[i]) for i in range(b.n) if b.alive[i] and int(b.id[i]) > ids["blue"])
        for k, bid in ids.items():
            try:
                row = side.bloons.row_of(bid)
            except KeyError:
                continue
            if side.bloons.alive[row]:
                out[k][frame] = {bit: (float(s.remaining), float(s.duration))
                                 for bit, s in (side.bloons.statuses.get(bid) or {}).items()}
    return out


def test_sim_window_starts_with_the_cast(sim):
    rem, dur = sim["red"][FIRST][SPEED]
    assert rem == dur == pytest.approx(11.950001, abs=1e-6)


def test_sim_group_expires_with_the_trace(sim):
    assert SPEED in sim["red"][LOST - 1] and SPEED not in sim["red"].get(LOST, {})


FX = 1 << 21  # BloonSpeedBoostEffect (CParticleEffectStatusEffect, ParticleEffect "bloon_boost_status.json")


def test_trace_visual_status(trace):
    """The visual status rides along: same remaining at spawn, lost with the group; a child's copy keeps the parent's
    *remaining* (GetCopy @0x1001fa830), not the full duration."""
    F = trace[0]
    red = _bloon(F[FIRST], 271)
    assert _st(red, FX)["remaining"] == _st(red, SPEED)["remaining"] and _st(red, FX)["layers"] == -1
    assert _st(_bloon(F[LOST], 271), FX) is None
    child = _st(_bloon(F[BLUE_POP], 480), FX)
    assert child["remaining"] == pytest.approx(7.533388, abs=1e-6) and child["duration"] == child["remaining"]


def test_sim_visual_status_matches_the_trace(trace, sim):
    F = trace[0]
    assert sim["red"][FIRST][FX] == sim["red"][FIRST][SPEED]
    assert FX in sim["red"][LOST - 1] and FX not in sim["red"].get(LOST, {})
    rem, dur = sim["child"][BLUE_POP][FX]
    real = _st(_bloon(F[BLUE_POP], 480), FX)
    assert rem == dur and rem == pytest.approx(real["remaining"], abs=1e-6)
    assert FX not in sim["child"].get(LOST, {SPEED: None}) and SPEED in sim["child"][LOST - 1]


def test_sim_child_gets_the_full_duration(trace, sim):
    F = trace[0]
    assert sim["blue"][BLUE_SPAWN][SPEED][1] == pytest.approx(_st(_bloon(F[BLUE_SPAWN], 308), SPEED)["duration"],
                                                             abs=1e-6)
    assert sim["child"][BLUE_POP][SPEED][0] == pytest.approx(_st(_bloon(F[BLUE_POP], 480), SPEED)["remaining"],
                                                             abs=1e-6)
