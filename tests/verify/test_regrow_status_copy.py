"""A glued regrow bloon regrows: its statuses go through ClearStatusEffects + GetCopy.  [VERIFY]

Binary (``CBloonManager::UpgradeBloon`` @0x10010bd22, ES §3.5): ``ClearStatusEffects(true)`` on the old bloon
(@0x10010be1f: an effect with a finite layer count loses one, at 0 it is removed), then every survivor's ``GetCopy``
goes through ``AddStatusEffect(copy, false, false)`` on the new bloon (@0x10010c07e-0x10010c0e1; StatusImmunity,
Apply, no TargetingFilter). ``CGlueStatusEffect::GetCopy`` @0x1001d894e restarts the DoT timer at 0.

Real trace ``battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace``, slot 0: the Blue 3702 (regrow, Corrosive glue,
DoT every 2.1 s) regrows into the Green 3858 at tick 10043; 3858 keeps its glue (remaining 18.5561, layers -1) and
loses its layer to the DoT at tick 10170, 127 ticks = 2.1167 s after the regrow. With the statuses moved as-is (the
old bug) the carried DoT timer popped it at 10069 (199 bloon differences in the spectator diff).
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"
LO, HI = 10042, 10171
OLD, NEW = 3702, 3858
GLUE = 1 << 1
REGROW_TICK, POP_TICK = 10043, 10170


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(0):
        if fr.tick > HI:
            break
        if fr.tick >= LO:
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def _real(fr, bid):
    return next((b for b in fr.bloons if b["id"] == bid and not b["removed"]), None)


def _glue(b):
    return next(s for s in b["statuses"] if s["type"] == GLUE)


def test_trace_regrow_keeps_glue_and_pops_127_ticks_later(trace):
    """The recorded facts the sim must reproduce."""
    from bloonsim.trace.view import bloon_name

    F = trace[0]
    old = _real(F[REGROW_TICK - 1], OLD)
    assert bloon_name(old["type"]) == "Blue" and _glue(old)["layers"] == -1
    assert _real(F[REGROW_TICK], OLD) is None
    new = _real(F[REGROW_TICK], NEW)
    assert bloon_name(new["type"]) == "Green" and _glue(new)["layers"] == -1
    assert all(_real(F[t], NEW) is not None for t in range(REGROW_TICK, POP_TICK))
    assert _real(F[POP_TICK], NEW) is None


@pytest.fixture(scope="module")
def sim(trace):
    """Bloon 3702 as recorded at 10042 (type, distance, glue remaining/duration), regrow history Green -> Blue, regrow
    timer one glued tick short of 3.0 (the trace regrows it on the next tick); the DoT timer is not recorded, so it is
    the value the old move carried (popping it at 10069). Steps to 10171 and records the bloon's state per tick."""
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.status import StatusInstance
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    F, st, gd = trace
    b0 = _real(F[LO], OLD)
    g0 = _glue(b0)
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("GlueGunner",), ()), Loadout(("GlueGunner",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(0, 0, 100), PlayerSpec(0, 0, 100))), gd)
    side = ms.sides[0]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    bid = eb.add_bloon(side, gd, ctx, "Blue", sent=False, camo=False, regrow=True)
    b = side.bloons
    row = b.row_of(bid)
    order = list(gd.bloon_order)
    b.spawned_type_idx[row] = order.index("Green")
    b.regrow_history[bid] = (order.index("Green"), order.index("Blue"))
    b.route[row] = int(b0["path_index"])
    b.distance[row] = f32(b0["distance"])
    eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
    b.regrow_timer[row] = f32(2.995)
    b.statuses[bid] = {GLUE: StatusInstance(
        bit=STATUS_FLAGS["Glue"], remaining=f32(g0["remaining"]), layers_left=-1, speed_scale=f32(0.5),
        damage_rate=f32(2.1), dot_timer=f32(1.6663), duration=f32(g0["duration"]), params={"Status": "Glue"})}
    m = Match.from_state(ms, gd)
    out = {}
    for t in range(LO + 1, HI + 1):
        m.step()
        live = [i for i in range(b.n) if b.alive[i]]
        out[t] = [(int(b.id[i]), gd.bloon_order[int(b.type_idx[i])], float(b.distance[i]),
                   {k: (float(v.remaining), v.layers_left, float(v.dot_timer)) for k, v in
                    (b.statuses.get(int(b.id[i])) or {}).items()}) for i in live]
    return out


def test_sim_regrow_resets_the_glue_dot_timer(sim):
    """The regrown Green keeps its glue (remaining and layers as recorded) with the DoT timer at 0."""
    (bid, name, _d, sts), = sim[REGROW_TICK]
    assert name == "Green"
    rem, layers, timer = sts[GLUE]
    assert layers == -1 and timer == 0.0
    assert rem == pytest.approx(18.5561, abs=1e-4)


def test_sim_glued_regrow_pops_with_the_trace(trace, sim):
    """Still a Green at 10069 (the old carried timer popped it there) and every tick to 10169, at the recorded
    distance with the recorded glue time; a Blue at 10170."""
    F = trace[0]
    for t in range(REGROW_TICK, POP_TICK):
        assert [x[1] for x in sim[t]] == ["Green"], t
        real = _real(F[t], NEW)
        assert sim[t][0][2] == pytest.approx(real["distance"], abs=1e-3), t
        assert sim[t][0][3][GLUE][0] == pytest.approx(_glue(real)["remaining"], abs=1e-4), t
    assert [x[1] for x in sim[POP_TICK]] == ["Blue"]
