"""E10 match 11 fixes 1 and 7: the farm tier reserved from eco, idle cash to the farm step first (stub players)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision import actions

# BananaFarm.tower UpgradePrices path 0: 400 / 1500 / 3200 / 12500; Bloonchipper 2-0 $400, 3-0 $4,000 (t16922 / t17093)
_PRICES = {"BananaFarm": (400.0, 1500.0, 3200.0, 12500.0), "Bloonchipper": (300.0, 400.0, 4000.0, 9000.0)}


class _B(dict):
    def get(self, k, d=None):  # noqa: D401 - the behaviour's dotted get
        return dict.get(self, k, d)


class _Budget:
    def __init__(self, cash):
        self.cash, self.reserve = float(cash), 0.0

    @property
    def free(self):
        return self.cash - self.reserve

    def spend(self, c):
        self.cash -= float(c)


def _price(obs, a, towers):
    t = towers[a.tower_id]
    tier = t.p1 if a.path == 0 else t.p2
    return _PRICES[t.type_name][tier]


def _player(towers, behaviour, **kw):
    p = NS(behaviour=_B(behaviour), knowledge=NS(place_cost=lambda t: 1100.0), _pending=[], spend_stats={},
           orders=[], _due=[], threat_reserve=None, cfg=NS(defence=NS(economy_towers=("BananaFarm",))),
           _my_towers=lambda obs: towers, _farm_defended=lambda obs, eco: True,
           _enact_spot=lambda obs, t: (100.0, 200.0), _action_cost=_price)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


_FARM = {"farm.first": True, "farm.first_tier": 2, "farm.reserve_eco": True, "farm.before_eco": True}


def test_eco_holds_the_farm_tier_then_the_tier_buys():
    """t5440-t5500 (r4): farm #1 at 1-0, cash $990, threat reserve $600 (plan:4); line step 3 = the farm's 2-0."""
    farm = NS(id=135, type_name="BananaFarm", p1=1, p2=0)
    chipper = NS(id=94, type_name="Bloonchipper", p1=0, p2=0)
    tr = NS(amount=600.0, until=None, round_=4, plan="plan:4", defence="new:Bloonchi")
    p = _player([farm, chipper], _FARM, threat_reserve=tr)
    c = NS(line=NS(open=True, step_kind="upgrade", tower="BananaFarm"))
    obs = NS(round=4, tick=5440, me=NS(cash=990.0))
    act = actions.Actuation(p, _Budget(990.0), [])
    assert actions.farm_first(p, obs, c, act) == ""  # $1,500 > $990: the tier waits
    with actions.eco_spend_held(obs, act, c) as held:
        assert held == 2100.0  # farm tier $1,500 + threat $600: the reserves add up
        assert act.budget.free < 0  # eco gets nothing
    assert {h.reason: h.text for h in act.holds} == {"farm": "farm reserve $1500",
                                                     "threat": "threat reserve $600 (new:Bloonchi)"}
    assert act.budget.reserve == 0.0
    line = [o for o in p.orders if "farm.reserve_eco" in o]
    assert line == ["t5440 r4 farm.reserve_eco: eco held $1500 (farm reserve: BananaFarm#135 path 0 tier 2, cash 990)"]
    # the next decision with the cash: the farm rung buys 2-0 before any eco
    obs = NS(round=5, tick=6500, me=NS(cash=2100.0))
    act = actions.Actuation(p, _Budget(2100.0), [])
    assert actions.farm_first(p, obs, c, act) == "upgrade"
    a = act.out[0].action
    assert (a.tower_id, a.path, act.out[0].cost) == (135, 0, 1500.0)


def test_tier_reserve_off_without_knobs_or_at_tier_2():
    farm = NS(id=1, type_name="BananaFarm", p1=1, p2=0)
    obs, c = NS(round=4, tick=1), NS(line=None)
    assert actions.farm_step_reserve(_player([farm], _FARM), obs, c) == 1500.0
    assert actions.farm_step_reserve(_player([farm], {"farm.reserve_eco": True}), obs, c) == 0.0  # no farm.first
    assert actions.farm_step_reserve(_player([farm], {"farm.first": True}), obs, c) == 0.0  # no reserve_eco
    inflight = _player([farm], _FARM, _pending=[NS(kind="upgrade", action=NS(tower_id=1))])
    assert actions.farm_step_reserve(inflight, obs, c) == 0.0  # the tier already bought
    undefended = _player([farm], _FARM, _farm_defended=lambda obs, eco: False)
    assert actions.farm_step_reserve(undefended, obs, c) == 0.0
    farm.p1 = 2
    assert actions.farm_step_reserve(_player([farm], _FARM), obs, c) == 0.0  # 2-0: nothing below first_tier
    # the line's own eco place step keeps its place price (match 9b fix 1)
    place = NS(line=NS(open=True, step_kind="place", tower="BananaFarm"))
    assert actions.farm_step_reserve(_player([farm], _FARM), obs, place) == 1100.0


_IDLE = {"eco.idle_cash": True, "eco.idle_cash_min": 1000.0, "eco.idle_rounds": 1, "farm.first_tier": 2,
         "farm.idle_first_round": 20, "farm.policy_farms": True, "farm.policy_max": 3, "farm.policy_third_round": 9}


def _t16922():
    farms = [NS(id=i, type_name="BananaFarm", p1=2, p2=0) for i in (135, 4130, 4180)]
    return farms + [NS(id=4066, type_name="Bloonchipper", p1=1, p2=0), NS(id=94, type_name="Bloonchipper", p1=1, p2=0)]


def test_idle_cash_farm_before_chipper_tier_below_round_20():
    """t16922 (r15): 3 farms at 2-0, $4,400 free idle since r13: a farm tier, not Bloonchipper 2-0 / 3-0."""
    p = _player(_t16922(), _IDLE, _idle_since=13)
    act = actions.Actuation(p, _Budget(4400.0), [])
    assert actions.idle_cash(p, NS(round=15, tick=16922), act) is True
    a = act.out[0].action
    assert (a.tower_id, a.path, act.out[0].cost) == (135, 0, 3200.0)  # BananaFarm 3-0
    assert "farm first" in [o for o in p.orders if "eco.idle_cash" in o][0]
    # from round 20 on (and without the knob) the defence tiers first, as before
    for rnd, b in ((21, _IDLE), (15, {k: v for k, v in _IDLE.items() if k != "farm.idle_first_round"})):
        p = _player(_t16922(), b, _idle_since=13)
        act = actions.Actuation(p, _Budget(4400.0), [])
        assert actions.idle_cash(p, NS(round=rnd, tick=1), act) is True
        assert act.out[0].action.tower_id in (4066, 94)


def test_idle_cash_farm_below_tier_holds_and_policy_farm():
    farm = NS(id=135, type_name="BananaFarm", p1=1, p2=0)
    chipper = NS(id=4066, type_name="Bloonchipper", p1=1, p2=0)
    p = _player([farm, chipper], _IDLE, _idle_since=10)
    act = actions.Actuation(p, _Budget(1200.0), [])
    assert actions.idle_cash(p, NS(round=12, tick=1), act) is False and act.out == []  # 2-0 $1,500: held
    assert any("farm.idle_first: idle cash held for BananaFarm#135" in o for o in p.orders)
    act = actions.Actuation(p, _Budget(1600.0), [])
    assert actions.idle_cash(p, NS(round=12, tick=2), act) is True
    assert (act.out[0].action.tower_id, act.out[0].cost) == (135, 1500.0)
    # two farms at 2-0, round 10: farm #3 (policy_farm's count) before a Chipper tier
    farms = [NS(id=135, type_name="BananaFarm", p1=2, p2=0), NS(id=4130, type_name="BananaFarm", p1=2, p2=0)]
    p = _player(farms + [chipper], _IDLE, _idle_since=8)
    act = actions.Actuation(p, _Budget(1500.0), [])
    assert actions.idle_cash(p, NS(round=10, tick=3), act) is True
    assert type(act.out[0].action).__name__ == "PlaceTower" and act.out[0].action.tower == "BananaFarm"
    assert any("farm first: policy farm" in o for o in p.orders)
