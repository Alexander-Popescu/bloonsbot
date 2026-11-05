"""The economy planner (docs/decision/ECONOMY_PLANNER_2026-11-05.md §5): the econ fork (``VulnForker.econ_job``,
``EconOutcome``), the pure values of ``decision.econ``, the think and the rung."""

from __future__ import annotations

from bloonsim.decision import vulnfinder as V
from tests.decision._live_positions import position, requires


def _farms(st, me):
    return sorted((t for t in st.sides[me].towers.values() if getattr(t, "type_name", "") == "BananaFarm"),
                  key=lambda t: t.id)


# ---- (c) the fork: determinism, the analytic eco, a tier's bananas -----------------------------------------------

@requires("m13:t13860")
def test_econ_job_is_deterministic_across_fresh_forkers():
    from bloonsim.match.actions import UpgradeTower

    pos = position("m13:t13860")
    st, me, gd = pos.state, pos.player, pos.gd
    f = _farms(st, me)[0]
    buys = ((st.tick + 48, UpgradeTower(f.id, 0)),)
    outs = []
    for _ in range(2):
        vf = V._scan_forker(st, me, gd, 3000)
        try:
            outs.append((vf.fork(vf.econ_job((), st.tick + 3000, "hold")),
                         vf.fork(vf.econ_job(buys, st.tick + 3000, "up"))))
        finally:
            vf.close()
    assert outs[0][0] == outs[1][0] and outs[0][1] == outs[1][1]
    hold, up = outs[0]
    assert up.bought == 1 and not up.rejected
    assert hold.forks == 1 and hold.ticks == 3000 and len(hold.cash_at_payouts) == len(hold.payouts)
    assert hold.round_starts and up.round_starts == hold.round_starts
    assert up.uncollected + up.expired > hold.uncollected + hold.expired  # the 3-0 pays more bananas


@requires("m13:t13860")
def test_analytic_eco_equals_the_engine_income():
    """An eco send bought in the fork: cash at H differs from the baseline by n x (income_change x payouts after the
    send - cost), within $1 (``econ.eco_value`` with P_rem 0)."""
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import SendBloons

    pos = position("m13:t13860")
    st, me, gd = pos.state, pos.player, pos.gd
    from bloonsim.analysis.sends import catalogue

    v = next(v for v in catalogue(st, me, gd, modifiers=((False, False),)) if v.eco > 0 and v.cost > 0)
    name, cost, inc = v.bloonset, float(v.cost), float(v.eco)
    t_send, H = st.tick + 30, st.tick + 2400
    vf = V._scan_forker(st, me, gd, 2400)
    try:
        base = vf.fork(vf.econ_job((), H, "hold"))
        eco = vf.fork(vf.econ_job(((t_send, SendBloons(name)),), H, "eco"))
    finally:
        vf.close()
    assert eco.bought == 1
    mult = float(st.players[me].income_multiplier)
    pays = E.payouts_between(base.payouts, t_send, H)
    want = E.eco_value(1, cost=cost, income_change=inc * mult, payouts=pays, p_rem=0.0)
    assert abs((eco.cash - base.cash) - want) <= 1.0, (eco.cash - base.cash, want)


@requires("m13:t13860")
def test_a_tier_bought_before_the_round_start_pays_the_full_round():
    """The 3-0 bought one tick before a round start: the bananas of that round (to the next round start) grow by the
    game data's per-round value difference (MaxShots x MoneyRange x MoneyMultiplier, 3-0 vs 2-0)."""
    from bloonsim.decision.opponent import _farm_value_per_round
    from bloonsim.match.actions import UpgradeTower

    pos = position("m13:t13860")
    st, me, gd = pos.state, pos.player, pos.gd
    f = _farms(st, me)[0]
    vf = V._scan_forker(st, me, gd, 4800)
    try:
        probe = vf.fork(vf.econ_job((), st.tick + 4800, "probe"))
        rs = [t for t in probe.round_starts if t > st.tick + 2]
        assert len(rs) >= 2
        H = rs[1]
        hold = vf.fork(vf.econ_job((), H, "hold"))
        up = vf.fork(vf.econ_job(((rs[0] - 1, UpgradeTower(f.id, 0)),), H, "up"))
    finally:
        vf.close()
    gain = (up.uncollected + up.expired) - (hold.uncollected + hold.expired)
    want = _farm_value_per_round(id(gd), gd, "BananaFarm", 3, 0) - _farm_value_per_round(id(gd), gd, "BananaFarm",
                                                                                          2, 0)
    assert want > 0
    assert abs(gain - want) <= 0.15 * want, (gain, want)


# ---- (a) the real positions -----------------------------------------------------------------------------------------

def econ_input(pos, *, reserves: float = 0.0, quota: int = 5, knobs=None, place: bool = False):
    """The planner's input at a real position without a player: the farms and their tier prices from the engine's
    quote (``analysis.eco.step_cost``), the eco send = the unlocked send with the best income per dollar (the
    window-off floor's fallback), ``quota`` sends."""
    from bloonsim.analysis.eco import step_cost
    from bloonsim.analysis.sends import catalogue
    from bloonsim.decision import econ as E

    st, me, gd = pos.state, pos.player, pos.gd
    pl = st.players[me]
    farms = tuple((int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in _farms(st, me))

    def cost_of(a):
        try:
            return float(step_cost(st, me, [a], gd))
        except Exception:  # noqa: BLE001
            return None

    moves = E.candidates(farms, cost_of=cost_of, place=None, max_farms=3, max_moves=4)
    cat = [v for v in catalogue(st, me, gd, modifiers=((False, False),)) if v.eco > 0 and v.cost > 0]
    best = max(cat, key=lambda v: (v.eco / v.cost, -v.cost)) if cat else None
    eco = (best.bloonset, float(best.cost), float(best.eco)) if best is not None else None
    return E.EconInput(tick=int(st.tick), round=int(st.round.current), me=me, cash=float(pl.cash),
                       free=float(pl.cash), reserves=float(reserves), income=float(pl.income),
                       income_mult=float(pl.income_multiplier), farms=farms, moves=tuple(moves), eco=eco,
                       eco_quota=int(quota), max_loss=10_000, knobs=dict(knobs or {}), latency=48)


def run_plan(name: str, **kw):
    from bloonsim.decision import econ as E

    pos = position(name)
    inp = econ_input(pos, **kw)
    return E.plan(pos.state, pos.gd, inp), inp


@requires("m13:t13860")
def test_m13_t13860_buys_the_3_0_now():
    v, _ = run_plan("m13:t13860")
    assert v.best.key.startswith("farm:up:") and v.best.cost == 3200.0
    assert v.forks <= 6 and all(mv.outcome is None or mv.outcome.ticks <= 4800 for mv in v.values)


@requires("m13:t26000")
def test_m13_t26000_never_holds():
    v, _ = run_plan("m13:t26000")
    assert v.best.kind in ("farm", "wait") and v.best.key != "hold"


@requires("m12:t14100")
def test_m12_t14100_waits_for_the_3_0():
    v, _ = run_plan("m12:t14100")
    assert v.best.kind == "wait" and v.best.cost == 3200.0 and v.best.afford_tick is not None


@requires("m11:t7740")
def test_m11_t7740_wait_2_0_beats_eco():
    v, _ = run_plan("m11:t7740", reserves=600.0)
    assert v.best.kind == "wait" and v.best.cost == 1500.0
    assert v.value_of(v.best.key) > v.value_of("eco")


@requires("m13:t17700")
def test_m13_t17700_buys_the_3_0_now():
    """With the sell-back in V (``econ.sell_value``) the 3-0's downside is the sell loss: 3-0 (or wait 3-0), not
    eco; without it (the step-2 value) eco won by $378 at R_rem 5."""
    v, _ = run_plan("m13:t17700")
    assert v.best.kind in ("farm", "wait") and v.best.cost == 3200.0, v.answer()
    hold = next(mv for mv in v.values if mv.move.key == "hold")
    assert hold.outcome.sell > 0  # three 2-0 farms: trunc(spent x SellPriceModifier) each


@requires("m11:t4080")
def test_m11_t4080_waits_for_the_2_0():
    import pytest

    v, inp = run_plan("m11:t4080", reserves=850.0)
    if v.best.kind != "wait":
        pytest.xfail(f"open: the trace position holds ${inp.cash:.0f} (not ~$950) at r{inp.round}: the 2-0 above the "
                     f"$850 reserve is not reached within one round ({v.answer()})")


# ---- (d) the think: budget, the cache ---------------------------------------------------------------------------

@requires("m13:t13860")
def test_econ_think_budget_on_8_workers():
    """``thinks.run_econ`` on the 8-worker pool: at most 6 forks, each within ``horizon_max_ticks``, under 1,000 ms
    (cap 2,000 ms on a loaded machine: §5 (d)); the verdict equals the inline plan's."""
    import time

    from bloonsim.decision.forkpool import ForkPool
    from bloonsim.decision.thinks import ThinkContext, ThinkInput, run_econ

    pos = position("m13:t13860")
    inp = econ_input(pos)
    ti = ThinkInput(kind="econ", tick=inp.tick, round=inp.round, state=pos.state, qkind="ECON",
                    params={"inp": inp}, budget=None, applies_at=inp.tick)
    with ForkPool(pos.gd, 8) as pool:
        ctx = ThinkContext(gd=pos.gd, behaviour=None, forks=pool)
        run_econ(ti, None, ctx)  # warm the workers (the base recipe)
        t0 = time.perf_counter()
        out = run_econ(ti, None, ctx)
        ms = (time.perf_counter() - t0) * 1000.0
    v = out.answer
    assert out.forks == v.forks <= 6 and all(mv.outcome is None or mv.outcome.ticks <= 4800 for mv in v.values)
    assert ms < 2000.0, ms
    inline, _ = run_plan("m13:t13860")
    assert v.best.key == inline.best.key and [round(m.value, 3) for m in v.values] == \
        [round(m.value, 3) for m in inline.values]


def test_econ_step_reuses_a_fresh_verdict_on_the_same_position():
    """``SearchPlayer._econ_step``: an unchanged position with a verdict younger than ``econ.max_age_ticks`` costs 0
    forks (no launch, ``econ_cache_hits``); a changed position or an aged verdict launches; off without ``econ.on``."""
    from types import SimpleNamespace as NS

    from bloonsim.decision.player import SearchPlayer

    launched = []
    key = (5, (), 300.0, (), None)
    p = NS(behaviour={"econ.on": True, "econ.period_ticks": 600, "econ.max_age_ticks": 900}, searching=True,
           _forks=object(), _think_pending={}, spend_stats={}, _econ=NS(tick=1000), _econ_key=key,
           _econ_launched=1000, _scan=None, _scan_on=lambda: False, _finish_econ=None)
    p._econ_on = lambda: SearchPlayer._econ_on(p)
    p._econ_busy = lambda: SearchPlayer._econ_busy(p)
    p._econ_knobs = lambda: SearchPlayer._econ_knobs(p)
    p._econ_position = lambda obs: obs.key
    p._belief = lambda: "belief"
    p._native_refusal = lambda b: None
    p._prep_econ = lambda obs, b, k: ("tk", "inp")
    p._launch = lambda obs, tk, inp, run, fin: launched.append(int(obs.tick))
    obs = lambda t, k=key: NS(tick=t, round=5, match_over=False, key=k)  # noqa: E731
    SearchPlayer._econ_step(p, obs(1300))  # within the period: nothing
    SearchPlayer._econ_step(p, obs(1700))  # same position, verdict age 700 < 900: the cache
    assert launched == [] and p.spend_stats["econ_cache_hits"] == 1
    SearchPlayer._econ_step(p, obs(1700, (5, (), 360.0, (), None)))  # the income changed: a think
    assert launched == [1700] and p._econ_launched == 1700
    p._econ = NS(tick=1700)
    SearchPlayer._econ_step(p, obs(2400, (5, (), 360.0, (), None)))  # unchanged, verdict age 700: the cache
    assert launched == [1700] and p.spend_stats["econ_cache_hits"] == 2
    SearchPlayer._econ_step(p, obs(2600, (5, (), 360.0, (), None)))  # unchanged, verdict age 900: a think
    assert launched == [1700, 2600]
    p.behaviour = {}
    SearchPlayer._econ_step(p, obs(9000, (6,)))
    assert launched == [1700, 2600]


# ---- (b) / (e) the rung (stub players, no forks) ----------------------------------------------------------------

class _Budget:
    def __init__(self, cash):
        self.cash, self.reserve = float(cash), 0.0

    @property
    def free(self):
        return self.cash - self.reserve

    def spend(self, c):
        self.cash -= float(c)


def _verdict(kind, key, cost, tick=1000, before=("BananaFarm", 2, 0), board=None, afford=None):
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import UpgradeTower

    m = E.EconMove(kind, key, float(cost), UpgradeTower(7, 0) if kind in ("farm", "wait") else None, "BananaFarm#7 3-0",
                   before=before, after=("BananaFarm", 3, 0), afford_tick=afford)
    vals = [E.MoveValue(E.EconMove("hold", "hold"), 1000.0), E.MoveValue(E.EconMove("eco", "eco"), 1100.0),
            E.MoveValue(m, 1500.0)]
    return E.EconVerdict(tick=tick, round=13, best=m, values=vals, horizon_tick=tick + 2400, sig=(13, board or ()),
                         rate_ours=612.0, rate_his=1580.0, eco_send="PinkGroup1", eco_quota=4)


def _econ_player(verdict, towers, *, scan_failing=False, on=True):
    from types import SimpleNamespace as NS

    board = tuple(sorted((t.id, t.type_name, t.p1, t.p2) for t in towers))
    if verdict is not None and verdict.sig == (13, ()):
        verdict.sig = (13, board)
    return NS(behaviour={"econ.on": on}, _econ=verdict, _pending=[], spend_stats={}, orders=[], _kill=None,
              threat_reserve=NS(amount=600.0, until=None, round_=13), _due=[], _think_pending={},
              _scan=NS(failing=scan_failing, lost=88, lives=148), _scan_on=lambda: True,
              _my_towers=lambda obs: towers, cfg=NS(defence=NS(economy_towers=("BananaFarm",))))


def _act(p, cash):
    from types import SimpleNamespace as NS

    return NS(player=p, out=[], holds=[], budget=_Budget(cash), emit=lambda obs, a: None)


def test_econ_rung_buys_the_farm_above_the_reserves_and_holds_below():
    from types import SimpleNamespace as NS

    from bloonsim.decision import actions as A

    farm = NS(id=7, type_name="BananaFarm", p1=2, p2=0)
    obs = NS(tick=1100, round=13)
    ex = NS(responding=False, fix="", holding=False)
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm])
    assert A.econ_live(p, obs, ex)
    act = _act(p, 4000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "upgrade"
    assert act.out[0].action.tower_id == 7 and act.budget.free == 800.0 and p._econ_bought == 1100
    assert any("econ: BananaFarm#7 3-0 $3,200 now" in o for o in p.orders)
    assert A.econ_reserve(p, obs, 800.0) == 0.0  # bought: the eco rungs spend the rest
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm])
    act = _act(p, 3500.0)  # 3,500 - 3,200 < the 600 threat reserve: held, eco keeps above it
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "" and act.out == []
    assert act.holds[0].reason == "econ" and act.holds[0].amount == 3200.0
    assert A.econ_reserve(p, obs, 3500.0) == 3200.0
    p = _econ_player(_verdict("wait", "wait:farm:up:7:0", 3200, afford=1400), [farm])
    act = _act(p, 2000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "" and act.holds[0].source == "wait"
    assert p.spend_stats["econ_waits"] == 1 and any("wait BananaFarm#7" in o for o in p.orders)
    # [e10_match14 t762] a wait move whose cash has come is bought, not held again (the stale "wait" verdict only
    # held eco while the line's Ace took the cash)
    p = _econ_player(_verdict("wait", "wait:farm:up:7:0", 3200, afford=1400), [farm])
    act = _act(p, 4000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "upgrade" and act.out[0].action.tower_id == 7
    # the line's non-eco step waits while the planner's farm move is not bought this decision
    p = _econ_player(_verdict("wait", "wait:farm:up:7:0", 3200, afford=1400), [farm])
    line = NS(open=True, step_kind="place", tower="MonkeyAce", key="line:0:place:MonkeyAce")
    assert A.econ_line_waits(p, obs, NS(line=line)) and p.spend_stats["econ_line_waits"] == 1
    assert any("econ: line step line:0:place:MonkeyAce waits for BananaFarm#7 3-0 $3,200" in o for o in p.orders)
    farm_line = NS(open=True, step_kind="place", tower="BananaFarm", key="line:2:place:BananaFarm")
    assert not A.econ_line_waits(p, obs, NS(line=farm_line))  # the farm placement step itself never waits
    p._econ_bought = 1100
    assert not A.econ_line_waits(p, obs, NS(line=line))  # bought this decision: the line goes on
    p = _econ_player(_verdict("eco", "eco", 0), [farm])
    p._econ.best = p._econ.values[1].move
    act = _act(p, 2000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "" and act.holds == [] and A.econ_reserve(p, obs, 2000) == 0


def test_econ_yields_to_the_fix_stale_and_fallback():
    """(b) a failing scan: not live, one "yields to the fix" line, the farm rule path instead; a stale verdict, a
    changed board, a kill order, a fix buy: not live; (e) no verdict / econ.on off: farm_first unchanged."""
    from types import SimpleNamespace as NS

    from bloonsim.decision import actions as A

    farm = NS(id=7, type_name="BananaFarm", p1=2, p2=0)
    obs = NS(tick=1100, round=13)
    ex = NS(responding=False, fix="", holding=False)
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm], scan_failing=True)
    # [e10_match15 fix 7] the planner yields only to a fix purchase (the scan's choice holds) or a trusted lethal
    p._scan = NS(failing=True, lost=88, lives=148, choice=NS(label="Chipper 0->23"), choice_lost=0, max_loss=10)
    assert not A.econ_live(p, obs, ex) and p.spend_stats["econ_yield_fix"] == 1
    assert any("econ: yields to the fix (scan loses 88 of 148: fix Chipper 0->23 holds)" in o for o in p.orders)
    assert A.econ_reserve(p, obs, 5000.0) == 0.0
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200, tick=100), [farm])
    assert not A.econ_live(p, NS(tick=1100, round=13), ex) and p.spend_stats["econ_stale"] == 1
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm])
    assert not A.econ_live(p, obs, NS(responding=False, fix="buy", holding=False))
    farm.p1 = 3  # the board changed since the think
    assert not A.econ_live(p, obs, ex)
    farm.p1 = 2
    p._kill = object()
    assert not A.econ_live(p, obs, ex)
    p = _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm])
    p._econ.values = None  # a broken verdict: one error line, nothing emitted, the farm rules (farm.first off: "")
    act = _act(p, 4000.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "" and act.out == [] and act.budget.free == 4000.0
    assert p.spend_stats["econ_error"] == 1
    for p in (_econ_player(None, [farm]), _econ_player(_verdict("farm", "farm:up:7:0", 3200), [farm], on=False)):
        assert not A.econ_live(p, obs, ex)
        p.behaviour = {}  # farm.first off: farm_first returns "" exactly as before
        assert A.farm_rung(p, obs, NS(line=None), _act(p, 4000.0), ex) == ""


# ---- the economy rate per side ------------------------------------------------------------------------------------

@requires("m13:t26000")
def test_economy_rate_m13_t26000_his_farms_outpace_ours():
    """r19 of match 13 (t26000): three farms each, his at higher tiers (farms $4,485 vs our $1,740 per round; nine
    farms at 2-4 only by r25); his rate above ours, so ``econ.match_his_farms`` lifts the candidates' farm count to
    his (capped by ``econ.farm_cap``)."""
    from bloonsim.decision import econ as E

    pos = position("m13:t26000")
    st, me, gd = pos.state, pos.player, pos.gd
    rnd = int(st.round.current)
    ours = E.economy_parts(st.sides[me].towers.values(), st.players[me].income, gd, rnd)
    his = E.economy_parts(st.sides[1 - me].towers.values(), st.players[1 - me].income, gd, rnd)
    assert ours["farm_count"] == 3 and his["farm_count"] >= ours["farm_count"], (ours, his)
    assert his["farms"] > ours["farms"] and his["total"] > ours["total"] > 0, (ours, his)
    assert ours["farms"] == E.farm_rate(gd, [(t.type_name, t.p1, t.p2) for t in _farms(st, me)])
    k = dict(E.DEFAULTS)
    n = E.max_farms_for(k, ours["total"], his["total"], int(his["farm_count"]))
    assert n == min(int(k["farm_cap"]), max(int(k["max_farms"]), int(his["farm_count"])))
    assert E.max_farms_for(k, ours["total"], his["total"], 9) == min(9, int(k["farm_cap"]))  # his nine of r25
    assert E.max_farms_for(k, ours["total"], his["total"], 30) == int(k["farm_cap"])  # the cap stands
    assert E.max_farms_for(k, his["total"], ours["total"], 9) == int(k["max_farms"])  # ours ahead: the p90
    assert E.max_farms_for({**k, "match_his_farms": False}, ours["total"], his["total"], 9) == int(k["max_farms"])


def test_economy_rate_planted_board():
    """A planted board: two 2-0 farms + a non-eco tower, income 300 at r10 = 300 x the payouts of r10 + 2 x the
    2-0's bananas per round; a bank's interest counts balance x (multiplier - 1) under its cap."""
    from types import SimpleNamespace as NS

    from bloonsim.constants import DT
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision import econ as E
    from bloonsim.decision.opponent import _farm_value_per_round

    gd = load_game_data()
    board = [NS(type_name="BananaFarm", p1=2, p2=0, kind="tower"), NS(type_name="BananaFarm", p1=2, p2=0,
                                                                        kind="tower"),
             NS(type_name="DartMonkey", p1=2, p2=2, kind="tower")]
    pays = E.round_ticks(gd, 10) / (float(gd.rules.give_cash_timer) / DT)
    got = E.economy_parts(board, 300.0, gd, 10)
    f20 = _farm_value_per_round(id(gd), gd, "BananaFarm", 2, 0)
    assert got["farm_count"] == 2 and f20 > 0
    assert abs(got["income"] - 300.0 * pays) < 1e-6 and abs(got["farms"] - 2 * f20) < 1e-6
    assert got["bank"] == 0.0 and abs(got["total"] - (300.0 * pays + 2 * f20)) < 1e-6
    bank = NS(type_name="BananaFarm", p1=2, p2=3, kind="tower",
              bank=NS(balance=1000.0, max_money=1100.0, interest_multiplier=1.15))
    assert abs(E.economy_parts([bank], 0.0, gd, 10)["bank"] - 100.0) < 1e-6  # capped at MaxMoney
    assert E.economy_rate(None, None, gd, 10) == 0.0


# ---- the pure values (no forks) -----------------------------------------------------------------------------------

def _o(cash=0.0, income=0.0, unc=0.0, exp=0.0, lost=0, dead=False):
    return V.EconOutcome(set_key="x", cash=cash, income=income, uncollected=unc, expired=exp, lives_lost=lost,
                         dead=dead, verdict="dead" if dead else "econ")


def test_eco_value_and_chain():
    from bloonsim.decision import econ as E

    assert E.eco_value(2, cost=100, income_change=5, payouts=4, p_rem=36) == 2 * (5 * 40 - 100)
    assert E.eco_chain(1000, 300, 100, 10) == 7 and E.eco_chain(1000, 300, 100, 3) == 3
    assert E.eco_chain(250, 300, 100, 5) == 0
    assert E.payouts_between([359, 719, 1079], 360, 1079) == 1


def test_terminal_value_counts_the_rate_for_the_rest():
    from bloonsim.decision import econ as E

    o = _o(cash=1000, income=300, unc=100, exp=200)
    v = E.terminal_value(o, rate=180, r_rem=10, p_rem=50, collect_rate=0.5)
    assert v == 1000 + 300 * 0.5 + 300 * 50 + 180 * 10 * 0.5
    o.sell = 2240.0
    assert E.terminal_value(o, rate=180, r_rem=10, p_rem=50, collect_rate=0.5, sell=True) == v + 2240.0
    assert E.terminal_value(o, rate=180, r_rem=10, p_rem=50, collect_rate=0.5) == v


def test_candidates_dedupe_levels_and_order_by_cost():
    from bloonsim.decision import econ as E

    farms = [(7, "BananaFarm", 2, 0), (3, "BananaFarm", 2, 0), (9, "BananaFarm", 1, 0)]
    price = {(3, 0): 3200.0, (9, 0): 1500.0}
    moves = E.candidates(farms, cost_of=lambda a: price.get((a.tower_id, a.path)), place=("BananaFarm", 1100.0, "P"),
                         max_farms=4, max_moves=4)
    assert [m.key for m in moves] == ["farm:place", "farm:up:9:0", "farm:up:3:0"]
    assert moves[2].before == ("BananaFarm", 2, 0) and moves[2].after == ("BananaFarm", 3, 0)
    assert E.candidates(farms, cost_of=lambda a: 1.0, place=("BananaFarm", 1100.0, "P"), max_farms=3,
                        max_moves=4)[0].key != "farm:place"
    assert E.next_tier(2, 0) == [(0, 3, 0)] and E.next_tier(4, 2) == [] and E.next_tier(2, 2, bank=True)[-1] == (1, 2, 3)


def test_reserve_constraint_splits_now_and_wait():
    from bloonsim.decision import econ as E

    m1 = E.EconMove("farm", "farm:up:1:0", 1500.0)
    m2 = E.EconMove("farm", "farm:up:2:0", 3200.0)
    now, later = E.split_moves([m1, m2], free=2400.0, reserves=850.0)
    assert now == [m1] and later == [m2]
    at = E.afford_tick(m2, pays=[100, 460, 820], cash_at=[2800.0, 3200.0, 4100.0], cash0=2400.0, free=2400.0,
                       reserves=850.0, limit=900)
    assert at == 821  # free 2400 + 1700 = 4100 >= 3200 + 850 at the third payout
    assert E.afford_tick(m2, pays=[100, 460, 820], cash_at=[2800.0, 3200.0, 4100.0], cash0=2400.0, free=2400.0,
                         reserves=850.0, limit=800) is None


def test_choose_orders_farm_eco_hold_and_drops_unsafe():
    from bloonsim.decision import econ as E

    hold = E.MoveValue(E.EconMove("hold", "hold"), 1000.0)
    eco = E.MoveValue(E.EconMove("eco", "eco"), 980.0)
    farm = E.MoveValue(E.EconMove("farm", "farm:up:1:0"), 1500.0)
    assert E.choose([hold, eco, farm], 50).move.key == "farm:up:1:0"
    assert E.choose([hold, eco], 50).move.key == "eco"  # hold must beat eco by more than the margin
    assert E.choose([E.MoveValue(E.EconMove("hold", "hold"), 1100.0), eco], 50).move.key == "hold"
    bad = E.MoveValue(E.EconMove("farm", "farm:place"), 9e9, ok=False, why="dies")
    assert E.choose([hold, eco, bad], 50).move.key == "eco"
    w = E.MoveValue(E.EconMove("wait", "wait:farm:up:2:0", 3200.0, afford_tick=900), 1200.0)
    assert E.choose([hold, eco, w], 50).move.kind == "wait"
