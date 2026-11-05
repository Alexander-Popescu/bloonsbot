"""Decision overhaul T5: the survival scan's table (1-3 tier purchases within the cash + the window's income,
damage-class ranked) and the eco freeze during a lethal forecast (``docs/decision/OVERHAUL_PLAN_2026-11-05.md``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import vulnfinder as V
from bloonsim.decision.actions import PriorityArbiter, scan_freezes_eco
from tests.decision._live_positions import position, requires


# ---------------------------------------------------------------------------------------------------- pure rules

def test_scan_budget_is_cash_plus_window_income_plus_sale():
    assert V.scan_budget(770.0, 670.0, 3.0) == pytest.approx(2780.0)
    assert V.scan_budget(770.0, 670.0, 0.0, sell_value=880.0) == pytest.approx(1650.0)
    assert V.scan_budget(-5.0, -1.0, 2.0) == 0.0


def test_leaker_class_moab_before_camo():
    assert V.leaker_class([("BlueSpaced1", False)]) == "plain"
    assert V.leaker_class([("LeadGroup1", True), ("Red", False)]) == "camo"
    assert V.leaker_class([("LeadGroup1", True), ("MOABSpaced1", True)]) == "moab"


class _Scan:
    def __init__(self, failing: bool) -> None:
        self.failing = failing


def _stub_player(*, scan_on: bool, failing: bool) -> SimpleNamespace:
    return SimpleNamespace(behaviour={"eco.floor": True, "eco.in_danger": True}, _scan_on=lambda: scan_on,
                           _scan=_Scan(failing), spend_stats={}, _eco_quota_left=lambda obs: 5,
                           _field_danger=lambda obs: False, _kill=None)


def test_eco_freeze_follows_the_lethal_forecast_only_with_the_scan_on():
    assert scan_freezes_eco(_stub_player(scan_on=True, failing=True))
    assert not scan_freezes_eco(_stub_player(scan_on=True, failing=False))
    assert not scan_freezes_eco(_stub_player(scan_on=False, failing=True))
    assert not scan_freezes_eco(SimpleNamespace())  # champion 0 / a player without the scan


def test_eco_floor_stands_down_under_a_lethal_forecast_despite_in_danger():
    p = _stub_player(scan_on=True, failing=True)
    c = SimpleNamespace(eco=SimpleNamespace(open=True, bloonsets=("PinkGroup1",)))
    act = SimpleNamespace(player=p, out=[])
    assert PriorityArbiter._eco_floor(SimpleNamespace(), c, act) == 0
    assert p.spend_stats == {"eco_floor_off_scan": 1}


# ------------------------------------------------------------------------------------- real positions (match 6)

#: the MOAB-popping buys the old table (cash on hand, 24 cheapest, 1-2 steps) never forked at t19209
BLIMP_ANSWERS = {("DartMonkey", 0, (4, 2)): 1900.0, ("Bloonchipper", 1, (2, 3)): 2050.0,
                 ("MonkeyAce", 0, (3, 1)): 2300.0}


def _answers(st, me, cands):
    out = {}
    towers = st.sides[me].towers
    for c in cands:
        t = towers[c.actions[0].tower_id]
        tiers = [t.upgrade_seq.count(0), t.upgrade_seq.count(1)]
        for a in c.actions:
            tiers[a.path] += 1
        k = (t.type_name, c.actions[0].path, tuple(tiers))
        if k in BLIMP_ANSWERS:
            out.setdefault(k, float(c.cost))
    return out


@requires("m6:t19209")
def test_m6_t19209_table_reaches_the_blimp_answers_ranked_first():
    pos = position("m6:t19209")
    st, me, gd = pos.state, pos.player, pos.gd
    o = pos.obs()
    cash, income = float(st.players[me].cash), float(st.players[me].income)
    assert cash < 1000.0  # $770 on hand: the old table's cap
    budget = V.scan_budget(cash, income, 3.0)  # three payouts before the leak (forecast leak t20430)
    cands = V.path_chains(st, me, gd, cap=budget, exclude=("BananaFarm",))
    found = _answers(st, me, cands)
    assert found == BLIMP_ANSWERS
    cls = V.leaker_class([(s.bloonset, s.camo) for s in (o.my_board.incoming_sends or ())])
    assert cls == "moab"
    ranked = V.rank_scan_table(st, me, cands, cls)
    first = {id(c) for c in ranked[:8]}
    assert all(any(id(c) in first and abs(float(c.cost) - v) < 1e-6 for c in cands)
               for v in BLIMP_ANSWERS.values())


@requires("m6:t19209")
def test_m6_t19209_blimp_answers_are_forked_with_the_pink_cash():
    """$3,185 (the pinks unsent) granted at t19209: every blimp answer is forked. The engine's verdict (2026-11-05):
    none of the 1-3 tier upgrades within $3,185 holds his MOAB (each loses 146, death t20555, as the match did);
    the first purchase that lives is Bloonchipper 3-0 at $4,000 (loses 135). Pinned so a change in the verdict is
    seen; a holding purchase within $3,185 needs a new tower (the player's table) or a defensive power."""
    pos = position("m6:t19209")
    st = pos.fork()
    me, gd = pos.player, pos.gd
    st.players[me].cash = 3185.0
    base = V.scan_field(st, me, gd, horizon=3600, max_loss=10)
    assert base.dead and base.lost == 146
    cands = V.path_chains(st, me, gd, cap=3185.0, exclude=("BananaFarm",))
    res = V.scan_fix(st, me, gd, cands, horizon=3600, max_loss=10, cash=3185.0, base=base, budget=3185.0,
                     cls="moab", max_forks=40)
    forked = {lb for lb, *_ in res.table if "+" not in lb}
    assert sum(1 for lb in forked if "->42" in lb) == 3 and sum(1 for lb in forked if "->23" in lb) == 2
    assert any("->31" in lb and lb.startswith("up:Monkey") for lb in forked)
    assert res.choice is None  # the engine: no upgrade-only hold within $3,185


@requires("m6:t1583")
def test_m6_t1583_fix_cost_within_three_sends():
    """His BlueSpaced1 x9 ($225): the scan's choice costs at most 3x the send ($675; the sale path bought $1,035)."""
    pos = position("m6:t1583")
    st, me, gd = pos.state, pos.player, pos.gd
    o = pos.obs()
    cash, income = float(st.players[me].cash), float(st.players[me].income)
    base = V.scan_field(st, me, gd, horizon=3600, max_loss=10)
    assert base.failing
    budget = V.scan_budget(cash, income, 0.0)
    cands = V.path_chains(st, me, gd, cap=budget, exclude=("BananaFarm",))
    cls = V.leaker_class([(s.bloonset, s.camo) for s in (o.my_board.incoming_sends or ())])
    res = V.scan_fix(st, me, gd, cands, horizon=3600, max_loss=10, cash=cash, base=base, budget=budget, cls=cls)
    assert res.choice is not None
    assert float(res.choice.cost) <= 3 * 225.0
