"""[dec-empty-board] The threat think buys a defence when no tower of ours pops the incoming bloons (behaviour key
``threat.empty_board``, ``player.empty_board_fix``).

E10 match 1 (``game_data/live_sessions/e10_match1``): the board stayed empty (the placements failed, fixed
elsewhere) and every threat think from t2652 ended "no fix" with $2,400-3,400 unspent: a broken fork stops at the
break, so every fix candidate that does not hold loses exactly the lives of no reaction (tolerance + allowance + 1;
threat@2652: none 19, buy:new:BombTower 19 on every plan) and ``fix_with_reactions`` drops a candidate no better than
none. t1679 ended "early-defence accept" the same way (every plan react-classed, no fix found).

Planted positions through ``thinks.run_threat`` (the THREAT and FIX answers planted as the decision log shows them),
the player's ``_finish_threat`` and ``_apply_due``, as ``test_threat_classes._planted_decision`` does.
"""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim.decision.config import preset
from bloonsim.match.config import Loadout, MatchConfig

#: match 1's random loadout (the fourth, Monkey Ace, came from the lottery slot) and the opponent's
US = ("BombTower", "SpikeFactory", "SniperMonkey")
THEM = ("MonkeyApprentice", "GlueGunner", "CobraMonkey")
#: the new-tower candidates of threat@2652 (the fork rows' buy:new:<tower> points, patch, left side)
SPOTS = {"SniperMonkey": (162.0, 14.0), "SpikeFactory": (122.0, 226.0), "BombTower": (126.0, 210.0)}


def _setup(gd, cash, towers=()):
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="patch", loadouts=(Loadout(US), Loadout(THEM)), seed=1)
    sc = Scenario(config=cfg, round=2, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=130, towers=tuple(towers)),
                           PlayerSpec(cash=1150.0, income=250.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = SearchPlayer(preset("default,behaviour=pro"), gd=gd)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return p, obs


def _cands(p):
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import PlaceTower

    return [DefenceCandidate(actions=(PlaceTower(t, x, y),), cost=p.knowledge.place_cost(t), label=f"new:{t[:8]}")
            for t, (x, y) in SPOTS.items()]


def _report(gd, t, *, sizes=(9, 15, 23, 35, 40), travel=60, lost=19, bloonsets=("BlueSpaced1", "RedGroup1")):
    """threat@2652's report: every n x RedGroup1 / BlueSpaced1 all-out plan broken at ``lost`` lives (tolerance 8,
    allowance 10); ``travel`` = first spawn to first leak of the no-reaction fork (60: pre-empted, 400: react)."""
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport

    vulns = []
    for n in sorted(sizes, reverse=True):
        for bs in bloonsets:
            d = gd.send(bs)
            plan = SimpleNamespace(key=f"{n}x{bs}|allout", cost=float(d.cost) * n, spacing="allout",
                                   sends=tuple(SimpleNamespace(bloonset=bs, camo=False) for _ in range(n)),
                                   purchase_ticks=tuple(t + 6 + k for k in range(n)), tick0=t,
                                   first_spawn_tick=t + 12, rbe=n)
            o = ForkOutcome(verdict="broken", set_key="none", lives_before=130, lives_lost=lost,
                            leak_tick=t + 12 + travel)
            vulns.append(RushVuln(plan=plan, base=o, verdict="broken"))
    return VulnReport(tick=t, me=0, tolerance=8, armed=(), vulns=vulns, plans_total=len(vulns), baseline_lost=10)


def _no_fix(cands, lost):
    """The FIX answer of a truncated grid: every candidate loses ``lost[label]`` over the two worst plans, none
    better than no reaction (``lost['none']``): no choice."""
    from bloonsim.decision.search import FixReport

    return FixReport(choice=None, held_all=False, lives_lost=lost["none"], baseline_lost=lost["none"],
                     table=[(c.label, c.cost, False, lost[c.label]) for c in cands])


def _decide(gd, p, obs, rep, fix, cands, *, opp_cash=1150.0):
    """One planted threat think: run (THREAT / FIX planted), finish, apply; returns the think's outcome line."""
    from bloonsim.decision import thinks
    from bloonsim.decision import threats as TH
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.thinks import ThinkContext, ThinkInput, run_threat

    p._cycle = CycleBudget(max_forks=None, max_ticks=None)
    t = int(obs.tick)

    def fake_query(ctx, kind, state, params, budget=None, **kw):
        return SimpleNamespace(answer=rep if kind == "THREAT" else fix)

    pays = (t + 120, t + 480, t + 840)
    early = {"round_limit": 15, "round_": 2, "cash": opp_cash, "income": 250.0, "now": t, "payouts": pays}
    x = {"survive": False, "event": False, "allowance": 10, "early": early, "cands": cands, "fix_forks": 14,
         "cycle": None, "vuln_fix_forks": 14, "me": 0, "policy": None, "fix_threats": 2, "plan_discount": 0.5,
         "common": {}, "race_ok": False, "race": {},
         "classes": TH.ThreatInputs(round_=2, now=t, opp_cash=opp_cash, opp_income=250.0, payouts=pays,
                                    latency_ticks=int(p.scfg.latency_ticks),
                                    margin_ticks=int(p.behaviour.get("threat.react_margin_ticks", 60)),
                                    react=bool(p.behaviour.get("threat.react", False)))}
    inp = ThinkInput(kind="threat", tick=t, round=2, state=None, qkind="THREAT", params={}, budget=None,
                     applies_at=t + 84, extra=x,
                     fin=dict(t0=time.perf_counter(), event=None, survive=False, tol=8, latency=84, opp_cash=opp_cash,
                              regime="measured:exact", lives=130, rec=None, counter=None, base=None,
                              empty_board=p._empty_board_inputs(obs, cands)))
    orig = thinks.run_query
    thinks.run_query = fake_query
    try:
        out = run_threat(inp, None, ThinkContext(gd=gd, behaviour=p.behaviour, forks=None))
    finally:
        thinks.run_query = orig
    p._finish_threat(obs, inp, out, None)
    p._apply_due(replace(obs, tick=t + 84))
    return p.thinks[-1].outcome


TABLE_2652 = {"none": 38, "new:SniperMo": 38, "new:SpikeFac": 38, "new:BombTowe": 38}
#: threat@1679's two worst plans (40 x BlueSpaced1 / RedGroup1) under each new-tower set: Bomb 18 + 18 = none's
TABLE_1679 = {"none": 36, "new:SniperMo": 37, "new:SpikeFac": 38, "new:BombTowe": 36}


@pytest.mark.needs_game_data
def test_match1_threat_2652_empty_board_buys_a_bomb(gd):
    """threat@2652: round 2, an empty board, $2,400, every plan broken at 19 lives under every candidate and none:
    before, "no fix" (a danger pause, nothing bought); now the empty-board rule buys. The candidates tie in the
    table, so the cheapest that pops Red / Blue wins: the Sniper ($350); with the earlier thinks' Bomb need still
    pending it keeps the Bomb (the need's tower first)."""
    p, obs = _setup(gd, 2400.0)
    cands = _cands(p)
    rep = _report(gd, int(obs.tick))
    p0, obs0 = _setup(gd, 2400.0)
    p0.behaviour = p0.behaviour.with_params({"threat.empty_board": False})
    out0 = _decide(gd, p0, obs0, rep, _no_fix(cands, TABLE_2652), cands)
    assert out0.endswith("-> no fix [classes preempt:10]") and p0._need is None and p0._threat_status == "unsafe"
    out = _decide(gd, p, obs, rep, _no_fix(cands, TABLE_2652), cands)
    assert "-> fix new:SniperMo $350 held=False [empty-board: empty board Blue,Red, $2400 held]" in out, out
    # threat.buy_preemptive false (E10 match 10b): the empty-board fix is the cash reserve in the react state, bought
    # when his sends are on the field (the reaction / survival scan), never before
    assert p._need is not None and p._need.cand.label == "new:SniperMo" and p._need.state == "react"
    assert p._need.needed_by >= int(obs.tick)  # the reserve's deadline: the reaction margin, no longer "due now"
    assert p.spend_stats["empty_board_buys"] == 1
    assert any("empty-board buy new:SniperMo $350" in o for o in p.orders)
    # the earlier thinks' fix (t1922-t2410: new:BombTower) pending as the need: it is kept
    p2, obs2 = _setup(gd, 2400.0)
    from bloonsim.decision.actions import FixNeed

    bomb = next(c for c in cands if c.label == "new:BombTowe")
    p2._need = FixNeed(cand=bomb, created=0, expires=int(obs2.tick) + 1200, needed_by=int(obs2.tick), source="threat",
                       plans=())
    out2 = _decide(gd, p2, obs2, rep, _no_fix(cands, TABLE_2652), cands)
    assert "-> fix new:BombTowe $550 held=False [empty-board:" in out2 and p2._need.cand.label == "new:BombTowe"
    # the spend decision: the reserve is not bought before his sends (threat.buy_preemptive false) and no farm goes
    # down (BananaFarm is not in this loadout: farm_first checks info.my_towers); the need stays
    later = replace(obs, tick=int(obs.tick) + 84)
    bought = p._spend(later, [], [])
    assert [b.action.tower for b in bought if b.kind == "place"] == []
    assert p._need is not None and p._need.cand.label == "new:SniperMo" and p._need.state == "react"


@pytest.mark.needs_game_data
def test_match1_threat_1679_accept_becomes_a_buy(gd):
    """threat@1679: $1,650, empty board, every plan react-classed (the leak comes after the live latency) and no fix
    found: before, "early-defence accept" (no hold, no pause, nothing bought); now the rule buys the table's best
    (Bomb: 36 = none's, Sniper 37) at once, not as a react need."""
    p0, obs0 = _setup(gd, 1650.0)
    p0.behaviour = p0.behaviour.with_params({"threat.empty_board": False})
    cands = _cands(p0)
    rep = _report(gd, int(obs0.tick), sizes=(11, 18, 28, 40), travel=400, lost=18)
    out0 = _decide(gd, p0, obs0, rep, _no_fix(cands, TABLE_1679), cands)
    assert "early-defence accept" in out0 and "[classes react:8]" in out0 and p0._need is None
    p, obs = _setup(gd, 1650.0)
    out = _decide(gd, p, obs, rep, _no_fix(cands, TABLE_1679), cands)
    assert "-> fix new:BombTowe $550 held=False [empty-board: empty board Blue,Red, $1650 held]" in out, out
    assert p._need.cand.label == "new:BombTowe" and p._need.state == "react" and p._threat_status == "unsafe"


@pytest.mark.needs_game_data
def test_adequate_board_keeps_its_decision(gd):
    """A Bomb on the board pops Red / Blue: the same report and FIX answer end "no fix" with the rule on, exactly as
    with it off; a pending Bomb placement counts the same (one buy in flight, never a second)."""
    from bloonsim.match.scenario import TowerSpec

    outs = []
    for on in (False, True):
        p, obs = _setup(gd, 2400.0, towers=(TowerSpec("BombTower", 126.0, 210.0),))
        assert [t.type_name for t in p._my_towers(obs)] == ["BombTower"]
        if not on:
            p.behaviour = p.behaviour.with_params({"threat.empty_board": False})
        cands = _cands(p)
        rep = _report(gd, int(obs.tick))
        outs.append((_decide(gd, p, obs, rep, _no_fix(cands, TABLE_2652), cands), p._need, p._threat_status))
    assert outs[0] == outs[1] and outs[1][0].endswith("-> no fix [classes preempt:10]") and outs[1][1] is None
    # an empty board with a Bomb placement pending: covered
    from bloonsim.match.actions import PlaceTower
    from bloonsim.players.scripted import _Pending

    p, obs = _setup(gd, 2400.0)
    p._pending.append(_Pending(PlaceTower("BombTower", 126.0, 210.0), int(obs.tick) - 120, "place", cost=550.0))
    cands = _cands(p)
    out = _decide(gd, p, obs, _report(gd, int(obs.tick)), _no_fix(cands, TABLE_2652), cands)
    assert out.endswith("-> no fix [classes preempt:10]") and p._need is None


@pytest.mark.needs_game_data
def test_no_affordable_covering_tower_still_no_fix(gd):
    """No candidate within the cash we hold (the cheapest, the Sniper, is $350; $300 held), or none that pops the
    bloons (a camo Red rush against Bomb / Sniper candidates, no camo detection), or the reserve: still "no fix"."""
    from bloonsim.decision.player import empty_board_fix, pops, tower_damage

    p, obs = _setup(gd, 300.0)
    cands = _cands(p)
    rep = _report(gd, int(obs.tick))
    out = _decide(gd, p, obs, rep, _no_fix(cands, TABLE_2652), cands)
    assert out.endswith("-> no fix [classes preempt:10]") and p._need is None
    # the reserve: $2,400 held, $2,100 kept
    p, obs = _setup(gd, 2400.0)
    p.behaviour = p.behaviour.with_params({"threat.empty_board_reserve": 2100.0})
    out = _decide(gd, p, obs, rep, _no_fix(cands, TABLE_2652), cands)
    assert out.endswith("-> no fix [classes preempt:10]") and p._need is None
    # camo: only the Spike Factory sees camo among the candidates; without it nothing covers
    p, obs = _setup(gd, 2400.0)
    inp = p._empty_board_inputs(obs, [c for c in cands if c.label != "new:SpikeFac"])
    camo = _report(gd, int(obs.tick), bloonsets=("RedGroup1",))
    for v in camo.vulns:
        v.plan.sends = tuple(SimpleNamespace(bloonset=s.bloonset, camo=True) for s in v.plan.sends)
    fix = _no_fix(cands, TABLE_2652)
    assert empty_board_fix(gd, inp, camo, camo, fix, None) is None
    got = empty_board_fix(gd, p._empty_board_inputs(obs, cands), camo, camo, fix, None)
    assert got is not None and got[0].label == "new:SpikeFac" and "Red+camo" in got[1]
    # the pop table the rule reads: a farm / the base Glue pop nothing, the base Dart / Sniper no Lead, Bomb pops Lead
    red, lead = gd.bloons["Red"], gd.bloons["Lead"]
    assert not pops(tower_damage(gd, "BananaFarm"), red, False)
    assert not pops(tower_damage(gd, "GlueGunner"), red, False)
    assert not pops(tower_damage(gd, "DartMonkey"), lead, False) and not pops(tower_damage(gd, "SniperMonkey"), lead, False)
    assert pops(tower_damage(gd, "BombTower"), lead, False) and pops(tower_damage(gd, "Bloonchipper"), red, False)
