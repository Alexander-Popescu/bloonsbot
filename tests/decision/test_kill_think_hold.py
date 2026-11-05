"""E10 match 11 (t16020-t17129): a running kill think's launch hold keeps its cheapest affordable candidate from eco and
``eco.idle_cash`` (12xZebraGroup1+r $4,752 dropped "$360 spent since the think" by Pink sends during the think;
"$1,120" / "$4,540" by idle_cash Chipper 2-0 / 3-0), bounded (never the whole cash, nothing without a kill in
sight); a kill dropped for "spent since the think" relaunches its think at once."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision import actions
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.thinks import ticket


class _B(dict):
    def get(self, k, d=None):  # noqa: D401 - the behaviour's dotted get
        return dict.get(self, k, d)


class _Budget:
    def __init__(self, free):
        self.cash, self.reserve = free, 0.0

    @property
    def free(self):
        return self.cash - self.reserve

    def spend(self, c):
        self.cash -= c


PINK = NS(bloonset="PinkGroup1", cost=90.0, unlocked=True)


def _player(running_hold=None):
    p = NS(behaviour=_B({"eco.kill_due_reserve": True, "eco.idle_cash": True, "eco.idle_cash_min": 1000,
                         "eco.idle_rounds": 1}),
           _due=[], spend_stats={}, orders=[], _kill=None, _kill_pending=None, _think_pending={},
           threat_reserve=NS(amount=360.0, round=None, defence="new:TackTowe"), _pending=[], _idle_since=12,
           cfg=NS(defence=NS(economy_towers=("BananaFarm",)), eco=NS(max_sends_per_decision=4), eco_reserve=0.0),
           _eco_quota_sent=0, _farm_defended=lambda obs, eco: True, knowledge=NS(place_cost=lambda t: 1100.0))
    if running_hold is not None:
        tk = ticket("kill", 16020, 16104)
        p._think_pending[tk.query_id] = (tk, NS(fin={"hold": running_hold, "hold_src": "cheapest x"}), None)
    p._apply_window = lambda obs: None
    p._queue_capacity = lambda obs: 8
    p._eco_quota_left = lambda obs: None

    def issue(obs, opt, a, b, cost, out):  # noqa: ANN001
        out.append(NS(kind="send", action=NS(bloonset=opt.bloonset), cost=cost))

    p._issue_send = issue
    chip = NS(id=4066, type_name="Bloonchipper", p1=1, p2=0)
    p._my_towers = lambda obs: [chip]
    p._action_cost = lambda obs, a, tw: 400.0
    return p


def _eco(p, obs, cash):
    act = NS(player=p, budget=_Budget(cash), holds=[], out=[])
    a = actions.EcoOneAction(bloonsets=("PinkGroup1",), choice="PinkGroup1", reserve=0.0, max_sends=4, open=True)
    with actions.eco_spend_held(obs, act, NS(line=None)):
        a.emit(obs, act)
    return act


def test_running_kill_think_holds_eco_and_idle_cash():
    obs = NS(tick=16081, round=14, send_menu=[PINK])
    p = _player(running_hold=4752.0)
    assert actions.kill_due_reserve(p) == 4752.0
    act = _eco(p, obs, 4962.0)
    assert act.out == []  # 4,962 - 4,752 - 360 < $90: no Pink during the think
    assert "kill reserve $4752 (think running)" in [h.text for h in act.holds]
    idle = NS(player=p, budget=_Budget(4962.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=16081, round=14), idle) is False and idle.out == []
    notes = [o for o in p.orders if "eco.kill_due_reserve" in o]
    assert len(notes) == 2 and "eco send: kill reserve $4752 (think running): $210 free" in notes[0]
    assert "idle purchase: kill reserve $4752 (think running): $-150 free" in notes[1]
    assert "kill@16020" in notes[0]
    _eco(p, obs, 4962.0)  # one line per think and kind
    assert len([o for o in p.orders if "eco.kill_due_reserve" in o]) == 2


def test_no_think_no_due_eco_and_idle_as_before():
    obs = NS(tick=16081, round=14, send_menu=[PINK])
    p = _player()
    assert actions.kill_due_reserve(p) == 0.0
    act = _eco(p, obs, 4962.0)
    assert len(act.out) == 4  # the window's per-decision limit
    idle = NS(player=p, budget=_Budget(4962.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=16081, round=14), idle) is True
    assert not [o for o in p.orders if "eco.kill_due_reserve" in o]


def test_a_think_without_a_launch_hold_blocks_nothing():
    obs = NS(tick=1801, round=3, send_menu=[PINK])
    p = _player(running_hold=0.0)  # the continuous kill scan, no kill in sight
    assert actions.kill_due_reserve(p) == 0.0
    assert len(_eco(p, obs, 900.0).out) == 4
    idle = NS(player=p, budget=_Budget(4962.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=1801, round=14), idle) is True


def test_kill_pending_blocks_idle_cash():
    p = _player()
    p._kill_pending = {"plan": NS(key="5xRainbowGroup1+r"), "cost": 4950.0}
    idle = NS(player=p, budget=_Budget(4962.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=18056, round=16), idle) is False and idle.out == []
    # a pending kill / an order out keeps its own cost, nothing beyond it
    p = _player()
    p._kill = NS(cost=4950.0)
    idle = NS(player=p, budget=_Budget(8000.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=18056, round=16), idle) is True and idle.out[0].cost == 400.0


def _plans(*costs):
    return {"plans": [NS(key=f"p{int(c)}", cost=float(c)) for c in costs]}


def test_launch_hold_bounded():
    hot = NS(_kill_hot=True)
    inp = NS(params=_plans(4752, 3960, 6050))
    assert SearchPlayer._kill_launch_hold(hot, inp, 4251.0) == (3960.0, "cheapest p3960")
    assert SearchPlayer._kill_launch_hold(hot, inp, 3000.0) == (0.0, "no plan affordable now")  # never the cash
    assert SearchPlayer._kill_launch_hold(hot, NS(params={}), 4251.0)[0] == 0.0  # no table: nothing
    assert SearchPlayer._kill_launch_hold(NS(_kill_hot=False), inp, 4251.0)[0] == 0.0  # no kill in sight


def test_m11_previous_verdict_held_from_eco_and_idle():
    # t16020-t16140: the finder already tracked 12xZebraGroup1+r $4,752 among cheaper candidates; cash $4,962
    zebra = NS(key="12xZebraGroup1+r|human|boost:mid", cost=4752.0)
    table = {"plans": [NS(key="4xWhiteSpaced1+r", cost=648.0), NS(key="4xRainbowGroup1+r", cost=3960.0), zebra,
                       NS(key="11xRainbowGroup1", cost=6050.0)]}
    me = NS(_kill_hot=True, _kill_last=NS(verdict="kill", best=NS(plan=zebra), fragile=None))
    hold = SearchPlayer._kill_launch_hold(me, NS(params=table), 4962.0)
    assert hold == (4752.0, "previous verdict 12xZebraGroup1+r|human|boost:mid")
    frag = NS(_kill_hot=True, _kill_last=NS(verdict="fragile", best=None, fragile=NS(plan=zebra)))
    assert SearchPlayer._kill_launch_hold(frag, NS(params=table), 4962.0)[0] == 4752.0
    assert SearchPlayer._kill_launch_hold(me, NS(params=table), 4500.0) == (648.0, "cheapest 4xWhiteSpaced1+r")
    none = NS(_kill_hot=False, _kill_last=NS(verdict="none", best=None, fragile=None))
    assert SearchPlayer._kill_launch_hold(none, NS(params=table), 4962.0)[0] == 0.0
    obs = NS(tick=16081, round=14, send_menu=[PINK])
    p = _player(running_hold=hold[0])
    assert _eco(p, obs, 4962.0).out == []  # 4,962 - 4,752 - 360 < $90
    idle = NS(player=p, budget=_Budget(4962.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=16081, round=14), idle) is False and idle.out == []  # free $210 < any price
    # the hold is a reserve, not a freeze: the same hold with $8,000 leaves $3,248 for the $3,200 farm tier
    p = _farms_player(hold[0], tier_cost=3200.0)
    idle = NS(player=p, budget=_Budget(8000.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=16081, round=14), idle) is True
    assert [(q.kind, q.cost) for q in idle.out] == [("upgrade", 3200.0)]


def _farms_player(hold, tier_cost):
    p = _player(running_hold=hold)
    p.threat_reserve = None
    farms = [NS(id=i, type_name="BananaFarm", p1=2, p2=0) for i in (101, 102, 103)]
    p._my_towers = lambda obs: farms
    p._action_cost = lambda obs, a, tw: tier_cost
    return p


def test_m13_kill_think_reserve_leaves_the_farm_tier():
    # e10_match13_ceramic r12-r19: "idle purchase held: kill reserve $1680 (think running)" every decision while the
    # cash climbed $3.4k -> $9.9k with three farms at 2-0 (3-0 $3,200): $5,015 - $1,680 = $3,335 free buys the 3-0
    p = _farms_player(1680.0, tier_cost=3200.0)
    idle = NS(player=p, budget=_Budget(5015.0), holds=[], out=[])
    assert actions.idle_cash(p, NS(tick=14000, round=14), idle) is True
    assert [(q.kind, q.cost) for q in idle.out] == [("upgrade", 3200.0)]
    assert idle.budget.cash == 5015.0 - 3200.0
    notes = [o for o in p.orders if "eco.kill_due_reserve" in o]
    assert notes and "idle purchase: kill reserve $1680 (think running): $3335 free" in notes[0]
    assert any("eco.idle_cash: upgrade BananaFarm#101 path 0 $3200" in o for o in p.orders)


def _drop_stub(think_tick):
    p = NS(kill_gate_stats={}, orders=[], _kill_sig=("s",), _next_kill=99999, _think_tick=think_tick,
           _cycle=NS(exhausted=False), _kill_relaunch=None, launched=[])
    p._kill_step = lambda obs, event=None: p.launched.append(obs.tick)
    return p


def test_spent_since_the_think_relaunches():
    why = "$360 spent since the think at t16020: $4422 of its funding left"
    p = _drop_stub(think_tick=16080)  # dropped by the due kill before this decision's _think: _think relaunches it
    SearchPlayer._drop_kill(p, NS(tick=16140, round=14), "12xZebraGroup1+r", why)
    assert p._next_kill == 16140 and p._kill_sig is None and p.launched == []
    assert p._kill_relaunch == {"tick": 16140, "spent": 360.0, "think": 16020}
    p = _drop_stub(think_tick=16140)  # dropped after this decision's _think (the counter-rush path): at once
    SearchPlayer._drop_kill(p, NS(tick=16140, round=14), "12xZebraGroup1+r", f"counter-rush unaffordable ({why})")
    assert p.launched == [16140]
    p = _drop_stub(think_tick=16140)
    SearchPlayer._drop_kill(p, NS(tick=16140, round=14), "x", "its Bloon Boost is no longer available")
    assert p._kill_relaunch is None and p.launched == []


def test_relaunched_think_logs_one_line():
    tk = ticket("kill", 16140, 16224)
    launched = []
    p = NS(scfg=NS(kill_finder=True, attack=True, kill_from_round=0, kill_gate="none", kill_min_cash=0.0,
                   counter_rush=False),
           _dt=lambda: 1.0 / 60.0, _cycle=NS(exhausted=False), _stopped=lambda: False, _kill_busy=False, _kill=None,
           _next_kill=16140, _pending=[], _react_spend=0.0, _kill_signature=lambda obs, cash: ("s",), _kill_sig=None,
           kill_gate_stats={"due": 0, "ran": 0, "ran_event": 0, "skipped": {}}, _belief=lambda k: None,
           _native_refusal=lambda b: None, _deferred=True, _kill_period_s=lambda: 1.8, orders=[],
           _kill_relaunch={"tick": 16140, "spent": 360.0, "think": 16020}, _event_rec=None)
    p._prep_kill = lambda obs, belief, cash, gate, event, sig: (tk, NS(fin={}))
    p._launch = lambda obs, t, inp, run, fin: launched.append(t.query_id)
    p._finish_kill = None
    SearchPlayer._kill_step(p, NS(tick=16140, round=14, me=NS(cash=4962.4)))
    assert launched == ["kill@16140"] and p._kill_busy and p._kill_relaunch is None
    assert p.orders == ["t16140 r14 kill think relaunched: $360 spent since the think at t16020"]
    assert p.kill_gate_stats["relaunched_spent"] == 1
