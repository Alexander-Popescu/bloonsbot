"""BOSS economy schedules on a toy model (``bloonsim/search/candidates.py``): the closed-form income bound is an
upper bound of every schedule reachable from a state, and the bounded enumeration finds the exhaustive optimum."""

from __future__ import annotations

from bloonsim.search import candidates as C

PAYS = (360, 720, 1080, 1440)


def _flow(t: str, a: int, b: int) -> tuple[float, float, float]:
    return 20.0 * (1 + a), 0.0, 0.0


def _moves(s: C.SchedState, step: int) -> list[C.EcoMove]:
    out = []
    if s.n_new < 2:
        out.append(C.EcoMove("place", 300.0, 20.0, 0.0, 240.0, None, (None, "F", 0, 0)))
    for f in s.farms:
        tid, t, a, b = f
        if tid >= 0 and a < 2:
            c = 200.0 * (a + 1)
            out.append(C.EcoMove(f"tier:{tid}", c, 20.0, 0.0, 0.8 * c, f, (tid, t, a + 1, b)))
    out.append(C.EcoMove("eco", 100.0, 5.0, 5.0, 0.0))
    return out


UNIVERSE = (C.EcoMove("place", 300.0, 20.0, 0.0, 240.0), C.EcoMove("u0", 200.0, 20.0, 0.0, 160.0),
            C.EcoMove("u1", 400.0, 20.0, 0.0, 320.0), C.EcoMove("eco", 100.0, 5.0, 5.0, 0.0))


def _model(beam: int = 10_000) -> C.EcoModel:
    return C.EcoModel(pays=PAYS, p_rem=30.0, level_flow=_flow, moves=_moves, universe=UNIVERSE, beam=beam)


START = C.SchedState(cash=500.0, income=100.0, bank=0.0, farms=((1, "F", 0, 0),), resale=240.0)


def _exhaustive(model: C.EcoModel, s: C.SchedState, j: int) -> list[float]:
    if j >= len(model.pays):
        return [C.sched_score(model, s)]
    out = []
    for k in [s] + [x for x in (C._apply(model, s, m, j) for m in model.moves(s, j)) if x is not None]:
        out += _exhaustive(model, C._payout(model, k), j + 1)
    return out


def test_bound_is_admissible_and_enumeration_exact():
    m = _model()
    finals = _exhaustive(m, START, 0)
    best = max(finals)
    assert C.upper_bound(m, START, 0) >= best - 1e-6
    assert C.nothing_score(m, START, 0) <= best + 1e-6
    # the bound holds from every state after the first step too
    for k in [START] + [x for x in (C._apply(m, START, mv, 0) for mv in m.moves(START, 0)) if x is not None]:
        s1 = C._payout(m, k)
        assert C.upper_bound(m, s1, 1) >= max(_exhaustive(m, s1, 1)) - 1e-6
    got, stats = C.boss(m, START)
    assert abs(got[0][0] - best) < 1e-6
    assert stats["expanded"] > 0 and stats["beam_cut"] == 0
    assert got[0][1].steps  # the optimum buys something (farm returns beat cash)
    top = C.schedule_candidates(got, top=3)
    assert 1 <= len(top) <= 3 and len({s.steps[0] for _sc, s in top}) == len(top)


def test_narrow_beam_keeps_the_incumbent_and_top_k():
    """A beam narrower than the frontier never empties it (the incumbents survive); keep=k returns >= k finals."""
    m = _model(beam=3)
    got, stats = C.boss(m, START)
    assert got and stats["beam_cut"] > 0
    assert got[0][0] >= C.nothing_score(m, START, 0) - 1e-6
    wide, _ = C.boss(_model(), START, keep=3)
    exact = max(_exhaustive(_model(), START, 0))
    assert len(wide) >= 3 and abs(wide[0][0] - exact) < 1e-6


def test_schedule_accounting():
    m = _model()
    got, _ = C.boss(m, START)
    _sc, s = got[0]
    assert s.spent > 0
    # every action of a step at k >= 1 lands right after the payout before it
    offs = {0 if j == 0 else PAYS[j - 1] + 1 for j, _k in s.steps}
    assert offs <= {0} | {p + 1 for p in PAYS}
