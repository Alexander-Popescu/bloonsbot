"""[overhaul v2 B2] The swap: ``SearchPlayer._spend`` is the v2 planner (docs/decision/OVERHAUL_V2_2026-11-05.md).

(i) a SearchPlayer on park against the meta opponent to round 4 (decision period 6, a small fork budget so the test
stays under 60 s): the farm goes out at round 1 before any non-farm placement, every issued PlaceTower /
UpgradeTower / SellTower / SendBloons / ActivatePower carries a plan token when it leaves ``act``, the orders carry
"plan: chose" lines and no error line; (ii) ``planner_v2=False`` raises (the rung arbiter was deleted)."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from bloonsim.match.config import Loadout, MatchConfig

GUARDED = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower")
#: the fork budget per decision of the test (the live default is pro.json plan.budget_forks 320)
BUDGET = 6


def _play(gd, until_round=4):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.plan import invariants as INV
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    me = make_player(f"search:default,b:plan.budget_forks={BUDGET}", gd)
    opp = make_player("meta", gd)
    issued: list[tuple[int, int, str, str | None, object]] = []
    act0 = me.act

    def act(obs, *a, **kw):
        out = act0(obs, *a, **kw)
        for x in out:
            issued.append((int(obs.tick), int(obs.round), type(x).__name__, INV.token_of(x), x))
        return out

    me.act = act
    ps = [me, opp]
    cfg = MatchConfig(map_name="park", seed=7, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    me.bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < until_round:
        drive(m, slots, 600)
    return m, me, issued


@pytest.mark.needs_game_data
def test_the_planner_spends_farm_first_and_stamps_every_action(gd):
    from bloonsim.decision.reactions import ECO_TOWERS

    w0 = time.perf_counter()
    m, me, issued = _play(gd)
    wall = time.perf_counter() - w0
    print(f"park r4 vs meta: {len(issued)} actions, t{int(m.tick)}, {wall:.1f} s")
    assert wall < 60
    places = [(t, r, x) for t, r, n, _tok, x in issued if n == "PlaceTower"]
    assert places, "the planner placed nothing"
    first_farm = next(((t, r) for t, r, x in places if x.tower in ECO_TOWERS), None)
    assert first_farm is not None and first_farm[1] <= 1, places[:4]
    first_other = next((t for t, r, x in places if x.tower not in ECO_TOWERS), None)
    assert first_other is None or first_farm[0] <= first_other
    unstamped = [(t, n, x) for t, r, n, tok, x in issued if n in GUARDED and tok is None]
    assert not unstamped, unstamped[:5]
    assert any("plan: chose" in o for o in me.orders)
    assert not [o for o in me.orders if "error" in o], [o for o in me.orders if "error" in o][:5]
    assert me.last_decision is not None and me.spend_records and me.spend_records[-1]["arbiter"] == "plan_v2"


@pytest.mark.needs_game_data
def test_the_rung_arbiter_is_gone(gd):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    p = SearchPlayer(replace(preset("default"), planner_v2=False), gd=gd)
    with pytest.raises(NotImplementedError, match="rung arbiter was deleted"):
        p._spend(None, (), ())
