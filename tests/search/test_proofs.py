"""The W9 pinned regressions (PLAN §4.4, SPEC §2.8) on recorded live positions.

Each position is rebuilt from the session's trace exactly as the live loop held it (``trace.position.position_at``:
the importer's Observation of our slot and its fork base); the session's ``dec.jsonl.gz`` must be present too (the
recorded decisions the readings were made from). The tick and the expected choice come from the session's
``reading.md`` / ``analysis.md``. A test whose session files are absent skips. The forks run in-process with a
60-fork budget and a wall cap that never binds (the verdict, not the latency, is under test).
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

import pytest

from tests.decision._live_positions import SESSIONS, position

BUDGET_FORKS = 60
WALL_S = 600.0

#: v2-1 (the first v2 arena match, ink_blot): not in ``_live_positions.SESSION_FILES``
V2_1 = ("arena_20261106T040549Z", "btdb_20261105_230724_ink_blot_Arena_m1.btrace")


def _compat() -> None:
    """[main @ 9abcc39b] ``search.value._band_row`` imports ``calibration.band_key``, absent from calibration.py
    (being fixed on main): alias it to ``calibration.band_of`` when absent (``tools/proof.py compat``)."""
    from bloonsim.search import calibration as CAL

    if not hasattr(CAL, "band_key"):
        CAL.band_key = CAL.band_of  # type: ignore[attr-defined]


@functools.lru_cache(maxsize=None)
def _tables() -> tuple[Any, Any, Any]:
    from bloonsim.search.calibration import Calibration
    from bloonsim.search.candidates import Priors
    from bloonsim.search.opponent_api import load_types

    _compat()
    return tuple(load_types()), Calibration.load(), Priors.load()


def _budget() -> Any:
    from bloonsim.search.evaluate import Budget

    return Budget(forks=BUDGET_FORKS, wall_s=WALL_S)


def _ctx(pos: Any) -> Any:
    from bloonsim.search.candidates import SearchContext

    return SearchContext.from_obs(pos.obs(), pos.fork(), pos.gd, pos.player, seed=1, cache={},
                                  budget_forks=BUDGET_FORKS, wall_s=WALL_S)


def _belief() -> Any:
    from bloonsim.search.opponent_api import Belief

    return Belief(_tables()[0])


def _hold(ctx: Any) -> Any:
    from bloonsim.search.candidates import hold_candidate
    from bloonsim.search.evaluate import evaluate

    types, calib, priors = _tables()
    e = evaluate([hold_candidate()], ctx, _belief(), None, _budget(), types=types, calib=calib, priors=priors)[0]
    assert "unread" not in e.flags, f"hold unread: {[o.error for o in e.outcomes]}"
    return e


def _why(e: Any, ctx: Any) -> str:
    """The evaluation's branches for an assertion message: key, our / his lives at the fork end, leak tick, error."""
    rows = [(o.branch.key, getattr(o.ours, "lives", None), getattr(o.his, "lives", None), o.leak_tick, o.error[:60])
            for o in e.outcomes]
    return (f"{e.candidate.id}: p1_ok {e.p1_ok} leak_p90 {e.verdict.leak_p90} margin {e.p1_margin}, lives now "
            f"{int(ctx.state.players[int(ctx.me)].lives)}, H t{ctx.cache.get('horizon')}, p1 rush "
            f"{getattr(ctx.cache.get('p1_rush'), 'key', None)}, branches {rows}")


def _decide(ctx: Any) -> Any:
    from bloonsim.search import root

    types, calib, priors = _tables()
    return root.decide(ctx, _belief(), None, state=root.RootState.new(1), types=types, calib=calib, priors=priors,
                       budget=_budget())


def _names(c: Any) -> list[str]:
    return [type(a).__name__ for _o, a in c.actions]


def _farm_tier(c: Any, ctx: Any) -> bool:
    from bloonsim.search.root import is_farm_action

    towers = ctx.state.sides[int(ctx.me)].towers
    return any(type(a).__name__ == "UpgradeTower" and is_farm_action(a, towers=towers) for _o, a in c.actions)


def _v2_1(tick: int) -> Any:
    folder = Path(SESSIONS) / V2_1[0]
    trace = folder / "traces" / "validation" / V2_1[1]
    if not (trace.is_file() and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"v2-1: live session absent (git-ignored): {trace}")
    from bloonsim.trace.position import position_at

    return position_at(trace, tick)


# ------------------------------------------------------------------------------------------------------------------


def test_m14_t31475_three_bfbs_crossing_hold_fails_p1() -> None:
    """m14 r23 $1,718, three BFBs crossing our field ('0 of 103'): P1 must fail the hold."""
    ctx = _ctx(position("m14:t31475"))
    hold = _hold(ctx)
    assert not hold.p1_ok, f"hold passed P1: {_why(hold, ctx)}"


@pytest.mark.parametrize("name", ["m15:t36856", "m15:t41110"])
def test_m15_natural_rounds_hold_not_dead_with_cash(name: str) -> None:
    """m15 r26-r29 natural rounds read 'dead' with $14k+ and 0 lost in truth: the hold passes P1."""
    ctx = _ctx(position(name))
    assert ctx.cash >= 7000.0, f"{name}: cash {ctx.cash} (the pinned position holds $7k+)"
    hold = _hold(ctx)
    assert hold.p1_ok, f"{name}: hold failed P1: {_why(hold, ctx)}"


def test_m18_t7801_450_need_is_a_p1_passing_candidate() -> None:
    """m18 r7 $369, the scan's $450 need (new:MonkeyEngineer) was dropped: a defence response of at most $450 must be
    a P1-passing candidate of the decision."""
    ctx = _ctx(position("m18:t7801"))
    d = _decide(ctx)
    resp = [e for e in d.evaluations if e.candidate.kind == "defence" and float(e.candidate.cost) <= 450.0 + 1e-6
            and not ({"budget", "wall", "unread"} & set(e.flags))]
    assert resp, f"no evaluated defence candidate <= $450: {[e.candidate.id for e in d.evaluations]}"
    assert any(e.p1_ok for e in resp), \
        f"no <= $450 defence passes P1: {[(e.candidate.id, e.verdict.leak_p90) for e in resp]}"


def test_m19_t7227_no_farm_tier_under_failing_p1() -> None:
    """m19 r6 $464: farm 1-0 $400 bought under a failing scan (lost 17): never a farm tier while P1 fails."""
    ctx = _ctx(position("m19:t7227"))
    d = _decide(ctx)
    assert d.chosen is not None
    c = d.chosen.candidate
    hold = next(e for e in d.evaluations if e.candidate.kind == "hold")
    assert not (_farm_tier(c, ctx) and not d.chosen.p1_ok), f"farm tier {c.id} chosen with P1 failing"
    if not hold.p1_ok:
        assert not _farm_tier(c, ctx), f"farm tier {c.id} chosen while the hold fails P1 ({d.how})"


def test_m21_t26570_compound_sell_and_two_upgrades_generated() -> None:
    """m21 r22 ~$2,410, 2xBFBGroup1 on our field, 141 lost: the lethal generation must hold a compound of a sale
    and two upgrades (farm sales + Dragon's Breath)."""
    from bloonsim.search.candidates import generate

    ctx = _ctx(position("m21:t26570"))
    cands = generate(ctx, _belief(), _tables()[2], lethal=True)
    comp = [c for c in cands if _names(c).count("SellTower") >= 1 and _names(c).count("UpgradeTower") >= 2]
    assert comp, f"no sell + 2 upgrades compound among {[c.id for c in cands]}"


def test_v2_1_r1_tower_bought_when_hold_leaks() -> None:
    """v2-1 (ink_blot) r1 t776 $1,150, the hold's fork lost 150 of 150 (first life lost t1527, all 150 in round 1)
    and the bot placed only a farm (open:BananaFarm, $50 left): the hold fails P1 and the decision buys a non-farm
    tower."""
    from bloonsim.decision.reactions import ECO_TOWERS

    ctx = _ctx(_v2_1(776))
    d = _decide(ctx)
    hold = next(e for e in d.evaluations if e.candidate.kind == "hold")
    assert not hold.p1_ok, f"hold passed P1 with an open round 1: {_why(hold, ctx)}"
    c = d.chosen.candidate
    new = [t for t in c.new_types if t not in ECO_TOWERS] + [str(a.tower) for _o, a in c.actions
                                                             if type(a).__name__ == "PlaceTower"
                                                             and str(a.tower) not in ECO_TOWERS]
    assert new, f"chosen {c.id} ({d.how}) buys no non-farm tower"
