"""A regrow bloon popped in the tick its regen timer comes due: the children copy the shortened history.  [VERIFY]

Binary (ES §3.5): ``CRegenStatusEffect::Process`` @0x1001eaba2 runs inside ``CBloon::Process`` (CBloonManager::Process
@0x10010baaa); at ``timer >= 3.0`` it subtracts 3.0 and tail-calls ``CRegenStatusEffect::UpgradeBloon`` @0x1001eac20,
which (history size >= 2) pops the back of the type deque (+0x78) and stores the new back in the bloon's upgrade type
(+0x288). CBloonManager::Process then tests the popped flag first (@0x10010baad -> PopBloon) and the upgrade type only
for an unpopped bloon (@0x10010bbc1 -> CBloonManager::UpgradeBloon). PopBloon's GetCopy (@0x10010b7ce, deque copy
@0x1001eab5e) gives the child the shortened history plus its own type (Apply @0x1001eaa99-0x1001eaaed) and the first
child the timer remainder (@0x10010b7e8).

Real trace ``battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace``, slot 0: the regrow Yellow 4713 (spawned 10608)
pops at 10953 into the Green 5183 (history Yellow, Green; inherited timer ~2.75 s). 5183 is marked popped at 10968 and
pops at 10969, the tick its timer comes due: the Blue 5213 gets (Yellow, Blue), its Red 5215 (10970) (Yellow, Blue,
Red). 5215 regrows into the Blue 5295 at 11149 and that into the Yellow 5435 at 11330. The old sim let the pop keep the
full history: (Yellow, Green, Blue, Red) regrew Blue, then Green (a Green at 11330: the survey's first bloon diff).
"""

from __future__ import annotations

import numpy as np
import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"
SPAWN, LO, HI = 10608, 10952, 11331
YELLOW0, GREEN, BLUE, RED, BLUE2, YELLOW2 = 4713, 5183, 5213, 5215, 5295, 5435
POP_GREEN, POP_BLUE, REGROW1, REGROW2 = 10969, 10970, 11149, 11330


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


def _popped(b):
    return bool(b["flags"][4])


def test_trace_lineage(trace):
    """The recorded facts: Green 5183 marked popped at 10968 and gone at 10969 with the Blue 5213 in its place, ...,
    the Red 5215 regrows (not popped) into a Blue at 11149, that Blue into a Yellow at 11330."""
    from bloonsim.trace.view import bloon_name

    F = trace[0]

    def name(t, bid):
        return bloon_name(_real(F[t], bid)["type"])

    assert name(LO, YELLOW0) == "Yellow" and _popped(_real(F[LO], YELLOW0))
    assert name(POP_GREEN - 1, GREEN) == "Green" and _popped(_real(F[POP_GREEN - 1], GREEN))
    assert _real(F[POP_GREEN], GREEN) is None and name(POP_GREEN, BLUE) == "Blue"
    assert _real(F[POP_BLUE], BLUE) is None and name(POP_BLUE, RED) == "Red"
    assert name(REGROW1 - 1, RED) == "Red" and not _popped(_real(F[REGROW1 - 1], RED))
    assert _real(F[REGROW1], RED) is None and name(REGROW1, BLUE2) == "Blue"
    assert name(REGROW2 - 1, BLUE2) == "Blue" and _real(F[REGROW2], BLUE2) is None
    assert name(REGROW2, YELLOW2) == "Yellow"


@pytest.fixture(scope="module")
def sim(trace):
    """The Yellow 4713 as recorded at 10952 (marked popped, history (Yellow,), timer = its 344 float32 DT increments
    since the spawn, wrapped at 3.0); the towers' pops are replayed by marking the Green after 10968 and the Blue after
    10969. Steps to 11331; records (id, type, distance, history) of the live bloons per tick."""
    from bloonsim.constants import DT, REGROW_INTERVAL_S
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    F, st, gd = trace
    b0 = _real(F[LO], YELLOW0)
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("DartMonkey",), ()), Loadout(("DartMonkey",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(0, 0, 100), PlayerSpec(0, 0, 100))), gd)
    side = ms.sides[0]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    bid = eb.add_bloon(side, gd, ctx, "Yellow", sent=True, camo=False, regrow=True)
    b = side.bloons
    row = b.row_of(bid)
    order = list(gd.bloon_order)
    assert b.regrow_history[bid] == (order.index("Yellow"),)
    b.route[row] = int(b0["path_index"])
    b.distance[row] = f32(b0["distance"])
    eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
    timer = f32(0.0)
    for _ in range(LO - SPAWN):
        timer = f32(timer + f32(DT))
        if timer >= f32(REGROW_INTERVAL_S):
            timer = f32(timer - f32(REGROW_INTERVAL_S))
    b.regrow_timer[row] = timer
    eb.mark_damage(side, row, 0.0)
    m = Match.from_state(ms, gd)
    out = {}
    for t in range(LO + 1, HI + 1):
        m.step()
        live = [i for i in range(b.n) if b.alive[i]]
        out[t] = [(int(b.id[i]), gd.bloon_order[int(b.type_idx[i])], float(b.distance[i]),
                   tuple(gd.bloon_order[k] for k in b.regrow_history.get(int(b.id[i]), ()))) for i in live]
        if t in (POP_GREEN - 1, POP_GREEN):
            (row,) = live
            eb.mark_damage(side, row, 0.0)
    return out


def test_sim_children_copy_the_shortened_history(sim):
    """The Green pops in its due tick: the Blue carries (Yellow, Blue), its Red (Yellow, Blue, Red)."""
    assert [x[1:4:2] for x in sim[POP_GREEN - 1]] == [("Green", ("Yellow", "Green"))]
    assert [x[1:4:2] for x in sim[POP_GREEN]] == [("Blue", ("Yellow", "Blue"))]
    assert [x[1:4:2] for x in sim[POP_BLUE]] == [("Red", ("Yellow", "Blue", "Red"))]


def test_sim_regrows_with_the_trace(trace, sim):
    """Red until 11148, Blue from 11149 to 11329, Yellow (not Green) at 11330, each at the recorded distance."""
    F = trace[0]
    for t, real_id, name in ((POP_BLUE, RED, "Red"), (REGROW1 - 1, RED, "Red"), (REGROW1, BLUE2, "Blue"),
                             (REGROW2 - 1, BLUE2, "Blue"), (REGROW2, YELLOW2, "Yellow"), (HI, YELLOW2, "Yellow")):
        (x,) = sim[t]
        assert x[1] == name, t
        assert x[2] == pytest.approx(_real(F[t], real_id)["distance"], abs=1e-3), t
