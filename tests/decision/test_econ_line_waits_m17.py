"""[E10 match 17] The line's defence step waits for the farm reserve's tier while the planner is not live
(game_data/live_sessions/e10_match17_ceramic, cards: farm #1 1-0 at t1484, its 2-0 $1,500 best 'wait:farm:up:64:0'
from t1721, but the line's Bloonchipper $600 at t4070 r4 (cash 730, 'farm reserve $1500', threat 'unsafe', scan
'loses 9 of 141 -> holds') and Ace $850 at t5942 r5 took the cash; the 2-0 came at t11558 r10). Stub players, no
forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from bloonsim.decision import actions as A


class _Budget:
    def __init__(self, cash):
        self.cash, self.reserve = float(cash), 0.0

    @property
    def free(self):
        return self.cash - self.reserve

    def spend(self, c):
        self.cash -= float(c)


def _verdict(kind, key, cost, tick):
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import UpgradeTower

    m = E.EconMove(kind, key, float(cost), UpgradeTower(64, 0) if kind in ("farm", "wait") else None,
                   "BananaFarm#64 2-0" if kind in ("farm", "wait") else kind,
                   before=("BananaFarm", 1, 0), after=("BananaFarm", 2, 0), afford_tick=tick + 1500)
    vals = [E.MoveValue(E.EconMove("hold", "hold"), 15358.0), E.MoveValue(E.EconMove("eco", "eco"), 15446.0),
            E.MoveValue(m, 18586.0)]
    return E.EconVerdict(tick=tick, round=4, best=m, values=vals, horizon_tick=tick + 2400, sig=(4, ()),
                         rate_ours=250.0, rate_his=302.9, eco_send="BlueGroup1", eco_quota=2)


def _player(tick, *, kind="wait", key="wait:farm:up:64:0", failing=False, lost=9, max_loss=20):
    farm = NS(id=64, type_name="BananaFarm", p1=1, p2=0)
    bombs = [NS(id=i, type_name="BombTower", p1=0, p2=0) for i in (70, 71, 72)]
    towers = [farm] + bombs
    scan = NS(failing=failing, error="", tick=tick, lives=141, lost=lost, max_loss=max_loss)
    return NS(behaviour={"econ.on": True, "farm.reserve_eco": True, "farm.first": True, "farm.first_tier": 2},
              _econ=_verdict(kind, key, 1500.0, tick - 100), _pending=[], spend_stats={}, orders=[], _kill=None,
              threat_reserve=None, _scan=scan, _scan_on=lambda: True, _scan_param=lambda k, d=None: d,
              _my_towers=lambda obs: towers, _farm_defended=lambda obs, eco: True,
              _action_cost=lambda obs, a, tw: 1500.0, knowledge=None,
              cfg=NS(defence=NS(economy_towers=("BananaFarm",))))


def _obs(tick, cash):
    return NS(tick=tick, round=4, me=NS(cash=cash, lives=141))


CHIPPER = NS(open=True, step_kind="place", tower="Bloonchipper", key="line:1:place:Bloonchipper")


@pytest.fixture
def not_live(monkeypatch):
    monkeypatch.setattr(A, "econ_live", lambda *a, **k: False)  # threat 'unsafe': the planner is not live


def test_m17_t4070_line_waits_for_the_reserved_tier_while_the_scan_holds(not_live):
    p, obs = _player(4070), _obs(4070, 730.0)
    assert A.econ_line_waits(p, obs, NS(line=CHIPPER))
    assert p.spend_stats["farm_tier_line_waits"] == 1
    assert any("farm.tier_line: line step line:1:place:Bloonchipper waits for BananaFarm#64 2-0 $1,500 "
               "(scan holds, loses 9 <= 20)" in o for o in p.orders)
    assert A.econ_line_waits(p, obs, NS(line=CHIPPER))  # one line per round, every wait counted
    assert p.spend_stats["farm_tier_line_waits"] == 2 and sum("farm.tier_line" in o for o in p.orders) == 1
    farm_line = NS(open=True, step_kind="place", tower="BananaFarm", key="line:0:place:BananaFarm")
    assert not A.econ_line_waits(p, obs, NS(line=farm_line))  # a farm placement step never waits


def test_m17_scan_failing_opens_the_line(not_live):
    p, obs = _player(4070, failing=True, lost=40), _obs(4070, 730.0)
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))
    p, obs = _player(4070), _obs(4070, 730.0)
    p._scan = None  # no forecast: the rule before
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))


def test_m17_hold_verdict_opens_the_line(not_live):
    p, obs = _player(4070, kind="hold", key="hold"), _obs(4070, 730.0)
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))


def test_m17_bought_this_decision_opens_the_line(not_live):
    p, obs = _player(4070), _obs(4070, 730.0)
    p._econ_bought = 4070
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))
    p, obs = _player(4070), _obs(4070, 730.0)
    p._pending = [NS(kind="upgrade", action=NS(tower_id=64))]  # in flight
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))


def test_m17_affordable_tier_bought_by_the_farm_rung_then_the_line_goes_on(not_live):
    p, obs = _player(5942), _obs(5942, 1600.0)
    act = NS(player=p, out=[], holds=[], budget=_Budget(1600.0), emit=lambda o, a: None)
    ex = NS(responding=False, fix="", holding=False)
    assert A.farm_rung(p, obs, NS(line=CHIPPER), act, ex) == "upgrade"
    assert act.out[0].action.tower_id == 64 and act.budget.free == 100.0
    assert not A.econ_line_waits(p, obs, NS(line=CHIPPER))  # the tier bought on this decision


def test_m17_live_planner_path_unchanged():
    p, obs = _player(4070), _obs(4070, 730.0)
    p._scan = NS(failing=True, error="", tick=4070, lives=141, lost=40, max_loss=20)
    # live (no monkeypatch): the planner's own wait rule, the scan not consulted
    p._econ.sig = (4, A._econ_board(p, obs))
    assert A.econ_live(p, obs)
    assert A.econ_line_waits(p, obs, NS(line=CHIPPER)) and p.spend_stats["econ_line_waits"] == 1
