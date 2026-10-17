"""MoveToPath (Ninja Distraction) on a pop: the child starts at the status's flight position and holds still one tick.
[VERIFY]

Binary: ``CMoveToPathStatusEffect::Process`` @0x1001e28fe reads the speed +0xa4; when it is 0 it stores
``CBloon::GetBloonSpeed()`` there, but xmm2 (the old 0) is saved around the call (0x1001e2925 / 0x1001e292e) and the
motion multiplies the restored value (0x1001e2946): the first Process of a speed-0 effect does not move the bloon.
``GetCopy`` @0x1001e285e builds the copy with speed 0 and copies the status's own pos / target (+0x74..+0x83), dir
(+0x84), initialised (+0x8c), mask (+0x98) and user tower; the child's ``Apply`` @0x1001e26da skips
SelectTargetLocation and SetXY's the child to the copied pos.

Real trace ``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace``, slot 1: Blue 3881 is distracted and popped at
tick 10101 (status pos = its x/y there, distance cut to 5.6036). Its first Process (10102, before PopBloon) holds it,
so the Red child 3886 appears at that same point, holds again at 10103 (its own first Process), moves 1.05 px at
10104 and arrives at 10105 (status gone, back on the path at distance 6.6536). The sim moved the parent at 10102 and
put the child 1.35 px back, where the status ended at once (6757 bloon differences in the spectator diff).
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"
SLOT, OX = 1, 256.0
PARENT, CHILD = 3881, 3886
POP_TICK, HI = 10101, 10107
MTP = 1 << 4


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(SLOT):
        if fr.slot != SLOT:
            continue
        if fr.tick > HI:
            break
        if fr.tick >= POP_TICK:
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def _real(fr, bid):
    return next((b for b in fr.bloons if b["id"] == bid and not b["removed"]), None)


def test_trace_child_holds_then_moves(trace):
    F = trace[0]
    p = _real(F[POP_TICK], PARENT)
    assert p["health"] == 0.0 and p["status_mask"] == MTP
    for t in (10102, 10103):
        c = _real(F[t], CHILD)
        assert (c["x"], c["y"]) == (p["x"], p["y"]) and c["status_mask"] == MTP
    c4, c5 = _real(F[10104], CHILD), _real(F[10105], CHILD)
    assert c4["status_mask"] == MTP and c4["x"] != p["x"]
    assert c5["status_mask"] == 0 and c5["distance"] == pytest.approx(6.65357, abs=1e-4)


@pytest.fixture(scope="module")
def sim(trace):
    """Blue 3881 as recorded at 10101 (popped, distance 5.6036, at its x/y) with the Distraction status of that
    tick (pos = x/y, target = the path point at 5.6036, initialised, speed 0); steps to 10107."""
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.status import _new_mtp, _norm2
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    F, st, gd = trace
    p0 = _real(F[POP_TICK], PARENT)
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("NinjaMonkey",), ()), Loadout(("NinjaMonkey",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset)
    rnd = int((F[POP_TICK].round or {}).get("round", 0))
    ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(0, 0, 100), PlayerSpec(0, 0, 100))), gd)
    side = ms.sides[SLOT]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    bid = eb.add_bloon(side, gd, ctx, "Blue", sent=False, camo=False, regrow=False)
    b = side.bloons
    row = b.row_of(bid)
    b.route[row] = int(p0["path_index"])
    b.distance[row] = f32(p0["distance"])
    pos = (f32(p0["x"] - OX), f32(p0["y"]))
    b.x[row], b.y[row] = pos
    tx, ty = eb.field_routes(side, gd, ctx)[int(p0["path_index"])].position_at(float(b.distance[row]))
    inst = _new_mtp(MTP, (0.6, 0.9), 0.0, None, None)
    inst.params.update(init=True, pos=pos, target=(f32(tx), f32(ty)),
                       dir=_norm2(f32(f32(tx) - pos[0]), f32(f32(ty) - pos[1])))
    b.statuses[bid] = {MTP: inst}
    eb.mark_damage(side, row, 0.0)
    m = Match.from_state(ms, gd)
    out = {}
    for t in range(POP_TICK + 1, HI + 1):
        m.step()
        live = [i for i in range(b.n) if b.alive[i]]
        out[t] = [(gd.bloon_order[int(b.type_idx[i])], float(b.x[i]), float(b.y[i]), float(b.distance[i]),
                   MTP in (b.statuses.get(int(b.id[i])) or {})) for i in live]
    return out


def test_sim_child_follows_the_trace(trace, sim):
    """Red child at the recorded x/y, distance and MoveToPath presence on every tick 10102-10107."""
    F = trace[0]
    for t in range(POP_TICK + 1, HI + 1):
        real = _real(F[t], CHILD)
        reds = [x for x in sim[t] if x[0] == "Red"]
        assert len(reds) == 1, (t, sim[t])
        name, x, y, d, has = reds[0]
        assert x + OX == pytest.approx(real["x"], abs=1e-4), t
        assert y == pytest.approx(real["y"], abs=1e-4), t
        assert d == pytest.approx(real["distance"], abs=1e-4), t
        assert has == bool(real["status_mask"] & MTP), t


def test_first_process_of_a_speed_zero_effect_holds_the_bloon(trace):
    """Unit: a fresh speed-0 MoveToPath does not move on its first Process, caches the speed, then moves."""
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.status import _mtp_copy, _mtp_process, _new_mtp
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.engine import bloons as eb

    _F, st, gd = trace
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("NinjaMonkey",), ()), Loadout(("NinjaMonkey",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset)
    ms = build_state(Scenario(config=cfg, round=5, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(0, 0, 100), PlayerSpec(0, 0, 100))), gd)
    side = ms.sides[0]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    bid = eb.add_bloon(side, gd, ctx, "Red", sent=False, camo=False, regrow=False)
    row = side.bloons.row_of(bid)
    inst = _new_mtp(MTP, (0.6, 0.9), 0.0, None, None)
    inst.params.update(init=True, pos=(100.0, 100.0), target=(90.0, 100.0), dir=(-1.0, 0.0))
    assert not _mtp_process(side, gd, ctx, row, inst)
    assert inst.params["pos"] == (100.0, 100.0) and inst.params["speed"] > 0.0
    assert not _mtp_process(side, gd, ctx, row, inst)
    assert inst.params["pos"][0] == pytest.approx(100.0 - inst.params["speed"] * ctx.dt, abs=1e-4)
    cp = _mtp_copy(inst)
    assert cp.params["pos"] == inst.params["pos"] and cp.params["speed"] == 0.0 and cp.params["init"]
    assert np.isclose(cp.params["target"][0], 90.0)
