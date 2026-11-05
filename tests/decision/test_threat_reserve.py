"""T6 (docs/decision/OVERHAUL_PLAN_2026-11-05.md): the next round's MOAB-class plans in the threat lattice when the
pro profile of that round rushes their family with >= 10 % and his cash affords them; the reserve rung that stops
eco at the reserve."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.actions import Actuation, EcoSendAction, threat_reserve_held
from bloonsim.decision.threats import (ReservePlan, ThreatReserve, due_families, plan_round, reserve_from_fix,
                                       reserve_plan)
from tests.decision._live_positions import decision_at, position, requires


def test_due_families_round_18_has_blimp_round_17_not():
    assert due_families(18)["Blimp"] == pytest.approx(100.0 * 56 / 108, abs=0.01)
    assert "Blimp" not in due_families(17)  # 4 of 48 = 8.3 %


def test_reserve_plan_round_18_is_the_blimp_p50():
    rp = reserve_plan(18)
    assert rp is not None and rp.family == "Blimp" and rp.p50_cost == 2100.0 and rp.rate == pytest.approx(0.675)


def test_reserve_from_fix_cheapest_holding_else_fewest_lost():
    rp = ReservePlan(18, "Blimp", 51.85, 2100.0, 0.675)
    t = [("up:Dart 3-2->4-2", 1900.0, True, 0), ("up:Chipper 2-1->2-3", 2050.0, True, 0), ("glue", 0.0, True, 0),
         ("tower:Ice", 500.0, False, 40)]
    r = reserve_from_fix(t, "1xMOABSpaced1|next:18", rp)
    assert r is not None and r.amount == 1900.0 and r.defence == "up:Dart 3-2->4-2"
    r = reserve_from_fix([("a", 800.0, False, 30), ("b", 600.0, False, 10)], "p", rp)
    assert r is not None and r.amount == 600.0
    assert reserve_from_fix([], "p", rp) is None


@requires("m6:t18537")
def test_m6_t18537_threat_lattice_has_a_moab_plan():
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.vulnfinder import opponent_plans

    pos = position("m6:t18537")
    them = decision_at("m6:t18537")["state"]["them"]
    assert float(them["cash"]) == 1975.0
    plans = opponent_plans(pos.fork(), pos.player, pos.gd, cash=1975.0, income=float(them["income"]),
                           spacing_options="allout", max_plans=12, max_variants=6, max_pairs=4, horizon_s=6.0,
                           minimal=True, cheap=4, prior=load_behaviour("pro").plan_prior, boost_variants=True)
    moab = [p for p in plans[:12] if any(s.bloonset.startswith("MOAB") for s in p.sends)]
    assert moab, [p.key for p in plans]
    p = moab[0]
    assert p.key == "1xMOABSpaced1|next:18" and p.cost <= 1975.0
    assert plan_round(p, 17) == 18
    assert min(p.purchase_ticks) > pos.state.tick  # bought at the round-18 start, not now (locked in round 17)


class _Player:
    """The reserve rung's player stand-in: ``_line_eco`` sends $90 pinks while the budget's free cash pays one."""

    def __init__(self, reserve: ThreatReserve | None) -> None:
        self.threat_reserve = reserve
        self.spend_stats: dict[str, int] = {}

    def _line_eco(self, obs, budget, out):  # noqa: ANN001
        while budget.free >= 90.0:
            budget.spend(90.0)
            out.append(SimpleNamespace(kind="send", cost=90.0, action=SimpleNamespace()))


def _eco_spend(reserve: ThreatReserve | None, cash: float) -> tuple[float, Actuation]:
    from bloonsim.players.scripted import _Budget

    b = _Budget(cash)
    act = Actuation(_Player(reserve), b, [])
    obs = SimpleNamespace(tick=17834, send_menu=())
    eco = EcoSendAction(bloonsets=("PinkGroup1",), choice="throughput", reserve=0.0, max_sends=99, open=True)
    with threat_reserve_held(obs, act):
        act.emit(obs, eco)
    return cash - b.cash, act


def test_r17_eco_stops_at_the_reserve():
    """m6 t17834, $3,803: without the rung the eco took the cash to $143 (r17 PinkGroup1 x50 = $4,500 over the
    round); with a $1,900 reserve (the cheapest MOAB-popping buy of finding (e): Dart 3-2 -> 4-2) eco stops above it."""
    spent, _ = _eco_spend(None, 3803.0)
    assert 3803.0 - spent < 90.0
    r = ThreatReserve(amount=1900.0, plan="1xMOABSpaced1|next:18", family="Blimp", round_=18,
                      defence="up:Dart 3-2->4-2")
    spent, act = _eco_spend(r, 3803.0)
    assert 3803.0 - spent >= 1900.0 and spent == 21 * 90.0
    assert act.budget.reserve == 0.0  # held for the eco block only
    assert [h.reason for h in act.holds] == ["threat"]
    # past its until the reserve no longer holds
    spent, _ = _eco_spend(ThreatReserve(1900.0, "p", "Blimp", 18, until=17000), 3803.0)
    assert 3803.0 - spent < 90.0
