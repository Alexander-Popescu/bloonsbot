"""e10_match15 (LOSS r30) economy fixes: banks in the planner, the farm count per round / the 2x rate gap, his
sell-to-fund cycle, the verdict freshness and the yield rule (analysis.md fixes 4 and 7). No forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from tests.decision.test_econ_planner import _act, _econ_player


def _gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


def test_bank_params_from_the_tier_data():
    """research/towers/banana_farm.md: 0-3 45 x $15 = 675 / cap 5,000 / +30; 0-4 100 x $15 / 20,000 / +80;
    2-3 63 deposits = 945; a 2-0 farm has no bank."""
    from bloonsim.decision import econ as E

    gd = _gd()
    assert E.bank_params(gd, "BananaFarm", 0, 3) == (675.0, 5000.0, 30.0)
    assert E.bank_params(gd, "BananaFarm", 0, 4) == (1500.0, 20000.0, 80.0)
    assert E.bank_params(gd, "BananaFarm", 2, 3)[0] == 945.0
    assert E.bank_params(gd, "BananaFarm", 2, 0) == (0.0, 0.0, 0.0)
    rate, bank = E.bank_split(gd, [("BananaFarm", 0, 3), ("BananaFarm", 2, 0)], r_rem=10, p_rem=50)
    assert rate == E.farm_rate(gd, [("BananaFarm", 2, 0)])
    assert bank == min(675.0 * 10, 5000.0) + 30.0 * 50 * 9 / 2


def test_bank_compounding_matches_the_engine_order():
    """The ledger and bank_split compound in the engine's order (tests/ws4/test_ws4_farm_bank: deposit, then
    interest trunc(f32(balance) x f32(1.1)), cap): a 0-3 from $0: 742, 1558, 2456, 3444, 4530, 5000 (cap); a 0-4
    the same with its 1,500 / 20,000 and its own InterestMultiplier; the engine's own functions agree."""
    from bloonsim.decision import econ as E
    from bloonsim.engine import collectables as col

    gd = _gd()
    for p2, seq0 in ((3, [742.0, 1558.0, 2456.0, 3444.0, 4530.0, 5000.0, 5000.0]), (4, None)):
        dep, cap, ic = E.bank_params(gd, "BananaFarm", 0, p2)
        mult = E.bank_interest(gd, "BananaFarm", 0, p2)
        eng, seq = 0.0, []
        for _ in range(7):  # the engine's two steps, deposit_then_interest
            eng = min(col._interest(min(eng + dep, cap), mult, "trunc"), cap)
            seq.append(eng)
        if seq0 is not None:
            assert seq == seq0
        led = E.BankLedger()
        farms = [(64, "BananaFarm", 0, p2)]
        led.update(gd, farms, 8)
        led.update(gd, farms, 9)  # r8 partial: nothing
        for k in range(7):
            led.update(gd, farms, 10 + k)
            assert led.balances[64] == seq[k], (p2, k)
            _rate, bank = E.bank_split(gd, [("BananaFarm", 0, p2)], r_rem=k + 1, p_rem=0.0)
            assert bank == seq[k], (p2, k)
        _rate, bank = E.bank_split(gd, [("BananaFarm", 0, p2)], r_rem=3, p_rem=0.0, held=seq[0])
        assert bank == seq[3] - seq[0]
    assert E.bank_params(gd, "BananaFarm", 0, 4)[:2] == (1500.0, 20000.0)


def test_r8_bank_0_3_beats_wait_place():
    """A planted r8 position, $3,000, one 0-2 farm (his #1484 line: 0-3 at r8): the 0-3 Bank ($2,800, affordable)
    is a candidate and, valued by V (the fork's cash / income at H, the bank's deposits under its cap and the
    compounding +30), beats the wait-place / place / hold moves."""
    from bloonsim.decision import econ as E
    from bloonsim.decision import vulnfinder as V

    gd = _gd()
    price = {(5, 1): 2800.0}
    farms = [(5, "BananaFarm", 0, 2)]
    moves = E.candidates(farms, cost_of=lambda a: price.get((a.tower_id, a.path)),
                         place=("BananaFarm", 1100.0, "P"), max_farms=3, max_moves=4, bank=True)
    keys = [m.key for m in moves]
    assert "farm:up:5:1" in keys and "farm:place" in keys
    r_rem = E.rem_rounds(10, 19, 3, E.curve_rem_rounds(10))
    p_rem = E.rem_payouts(gd, 10, r_rem)
    inc, pays_h = 300.0, 2 * E.round_ticks(gd, 9) / 360.0

    def o(cash, income, bank=0.0):
        return V.EconOutcome(set_key="x", cash=cash, income=income, uncollected=0.0, expired=0.0, lives_lost=0,
                             dead=False, verdict="econ", bank=bank)

    def value(m, out):
        rate, bank = E.bank_split(gd, E.farms_after([("BananaFarm", 0, 2)], m), r_rem, p_rem)
        return E.terminal_value(out, rate=rate, r_rem=r_rem, p_rem=p_rem, collect_rate=0.98) + bank

    up = next(m for m in moves if m.key == "farm:up:5:1")
    pl = next(m for m in moves if m.key == "farm:place")
    wait = E.EconMove("wait", "wait:farm:place", 1100.0, "P", before=None, after=("BananaFarm", 0, 0))
    hold_o = o(3000.0 + inc * pays_h + 360.0, inc)
    vals = [E.MoveValue(E.EconMove("hold", "hold"), value(E.EconMove("hold", "hold"), hold_o), hold_o),
            E.MoveValue(up, value(up, o(200.0 + inc * pays_h, inc + 30.0, bank=675.0))),
            E.MoveValue(pl, value(pl, o(1900.0 + inc * pays_h + 480.0, inc))),
            E.MoveValue(wait, value(wait, o(1900.0 + inc * pays_h + 420.0, inc)))]
    best = E.choose(vals, 50.0)
    assert best.move.key == "farm:up:5:1", [(v.move.key, round(v.value)) for v in vals]
    assert best.value > max(v.value for v in vals if v.move.kind == "wait")


def test_bank_chain_and_sell_to_fund_candidates():
    """The bank chain of a 2-0 farm (2-1 + 2-2 + 2-3 at once, $6,550) and his cycle: farm C's x-4 ($5,700) not
    affordable with $3,000 is funded by selling the 2-0 and the 2-1 (tier sum <= 3): the fork sells then buys."""
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import SellTower, UpgradeTower

    tiers = {0: 250.0, 1: 3500.0, 2: 2800.0, 3: 5700.0}
    chain = E.candidates([(7, "BananaFarm", 2, 0)], cost_of=lambda a: 3200.0, place=None, max_farms=3,
                         max_moves=4, bank=True, tier_cost=lambda t, path, tier: tiers[tier] if path == 1 else None)
    b = next(m for m in chain if m.key == "farm:bank:7")
    assert b.cost == 6550.0 and b.after == ("BananaFarm", 2, 3) and len(b.then) == 2
    assert E.fork_plan(b, 100, 48) == ((148, UpgradeTower(7, 1)),) * 3
    farms = [(7, "BananaFarm", 2, 3), (3, "BananaFarm", 2, 0), (9, "BananaFarm", 2, 1)]
    sells = {3: 2400.0, 9: 2600.0}
    moves = E.candidates(farms, cost_of=lambda a: 5700.0 if a.tower_id == 7 and a.path == 1 else 3200.0,
                         place=None, max_farms=3, max_moves=4, bank=True, sell_of=sells.get, free=3000.0,
                         reserves=0.0)
    sf = next(m for m in moves if m.key.startswith("farm:sellfund:"))
    assert sf.key == "farm:sellfund:3+9:farm:up:7:1" and sf.cost == 700.0
    assert sf.action == SellTower(3) and sf.then == (SellTower(9), UpgradeTower(7, 1))
    assert E.farms_after([(t, a, b) for _, t, a, b in farms], sf) == [("BananaFarm", 2, 4)]
    assert E.sell_fund(moves, farms, sell_of=sells.get, free=9000.0, reserves=0.0) is None  # affordable: no sale


def test_max_farms_per_round_and_the_rate_gap():
    """The current round's pro p90 (farm_curve.json: r20 3, r25 7, r30 15, under farm_cap 9); his rate >= 2x ours:
    one farm more than ours each round, past the count and the cap (match 15: 29 farms vs our 5)."""
    from bloonsim.decision import econ as E

    k = dict(E.DEFAULTS)
    assert (E.curve_farms_p90(20), E.curve_farms_p90(25), E.curve_farms_p90(30)) == (3, 7, 15)
    assert E.max_farms_for(k, 900.0, 800.0, 20, rnd=20) == 3
    assert E.max_farms_for(k, 900.0, 800.0, 20, rnd=25) == 7
    assert E.max_farms_for(k, 900.0, 800.0, 20, rnd=30) == int(k["farm_cap"])
    assert E.max_farms_for(k, 5599.0, 12700.0, 3, rnd=20, own=5) == 6  # 2x: farm #6 this round
    assert E.max_farms_for(k, 5599.0, 12700.0, 3, rnd=20, own=5, placed_this_round=True) == 5
    assert E.max_farms_for(k, 5599.0, 12700.0, 13, rnd=28, own=12) == 13
    assert E.max_farms_for(k, 12473.0, 42127.0, 13, rnd=25, own=12) == 13  # past farm_cap 9
    assert E.max_farms_for(k, 9000.0, 12700.0, 5, rnd=20, own=4) == 5  # his rate ahead < 2x: his living count


def _v_4_0(tick, fresh=None):
    from bloonsim.decision import econ as E
    from bloonsim.match.actions import UpgradeTower

    m = E.EconMove("farm", "farm:up:1022:0", 12500.0, UpgradeTower(1022, 0), "BananaFarm#1022 4-0",
                   before=("BananaFarm", 3, 0), after=("BananaFarm", 4, 0))
    vals = [E.MoveValue(E.EconMove("hold", "hold"), 1000.0), E.MoveValue(m, 22547.0)]
    return E.EconVerdict(tick=tick, round=28, best=m, values=vals, horizon_tick=tick + 2400, sig=(13, ()),
                         rate_ours=884.0, rate_his=4600.0, fresh_tick=fresh)


def test_m15_t41055_buys_the_4_0_on_arrival_under_a_dead_forecast():
    """t41055: 'farm:up 4-0 #1022' best now (V +21,547) arrived 988 ticks after its position (the scan's forks
    starved the think) under a 'dead' forecast with nothing holding: the age counts from the finish tick and the
    planner does not yield: the 4-0 is bought."""
    from bloonsim.decision import actions as A

    farm = NS(id=1022, type_name="BananaFarm", p1=3, p2=0)
    obs = NS(tick=41055, round=28)
    ex = NS(responding=False, fix="", holding=False)
    dead = NS(failing=True, dead=True, lost=148, lives=148, tick=41000, leak_tick=43694, choice=None,
              choice_lost=None, max_loss=10, searched=True)
    p = _econ_player(_v_4_0(40067), [farm], scan_failing=True)
    p._scan = dead
    assert not A.econ_live(p, obs, ex) and p.spend_stats["econ_stale"] == 1  # old rule: stale (age 988)
    p = _econ_player(_v_4_0(40067, fresh=41040), [farm], scan_failing=True)
    p._scan = dead
    p.threat_reserve = None
    assert A.econ_live(p, obs, ex) and p.spend_stats.get("econ_yield_fix", 0) == 0
    assert p.spend_stats["econ_no_yield"] == 1
    act = _act(p, 13398.0)
    assert A.farm_rung(p, obs, NS(line=None), act, ex) == "upgrade" and act.out[0].action.tower_id == 1022
    assert any("econ: BananaFarm#1022 4-0 $12,500 now" in o for o in p.orders)


def test_yield_only_to_a_fix_purchase_or_a_trusted_lethal():
    from bloonsim.decision import actions as A

    base = dict(failing=True, dead=True, lost=148, lives=148, tick=41000, max_loss=10, choice=None,
                choice_lost=None, searched=True)
    p = NS(behaviour={}, _pending=[])
    assert A.econ_yield_reason(p, NS(**{**base, "leak_tick": 43694})) == ""  # dead, leak 2,694 ticks out: no
    assert A.econ_yield_reason(p, NS(**{**base, "leak_tick": 41300})).startswith("lethal")  # trusted
    assert A.econ_yield_reason(p, NS(**{**base, "leak_tick": 41300, "distrusted": True})) == ""
    hold = {**base, "dead": False, "leak_tick": None, "choice": NS(label="Ace 3-0"), "choice_lost": 0}
    assert A.econ_yield_reason(p, NS(**hold)) == "fix Ace 3-0 holds"
    assert A.econ_yield_reason(p, NS(**{**hold, "choice_lost": 40})) == ""  # the choice does not hold
    assert A.econ_yield_reason(NS(behaviour={}, _pending=[NS(ref="fix:Ace")]), NS(**{**hold, "choice": None})) \
        == "fix purchase in flight"


def test_finish_econ_counts_the_age_from_the_finish_on_an_unchanged_position():
    from bloonsim.decision.player import SearchPlayer

    def player(pos):
        p = NS(spend_stats={}, thinks=[], orders=[], _note=lambda s: None)
        p._econ_position = lambda obs: ("key",)
        p._econ_launch_pos = lambda obs: pos
        return p

    launch = (((1022, "BananaFarm", 3, 0),), (), 13000.0)
    ti = NS(fin=dict(t0=0.0, key=("key",), parts=({"total": 1.0}, {"total": 2.0}), n_max=3, launch=launch))
    v = _v_4_0(40067)
    p = player((launch[0], launch[1], 13398.0))  # cash moved $398 < the 4-0's $12,500
    SearchPlayer._finish_econ(p, NS(tick=41040), ti, NS(answer=v), None)
    assert p._econ.fresh_tick == 41040
    v = _v_4_0(40067)
    p = player((launch[0], ((5, "DartMonkey", 0, 0),), 13398.0))  # his board changed
    SearchPlayer._finish_econ(p, NS(tick=41040), ti, NS(answer=v), None)
    assert p._econ.fresh_tick == 40067


# ---------------------------------------------------------------------------------------------- e10_match16 item 5

def test_bank_growth_with_withdraw_continues_past_the_cap():
    """[e10_match16] econ.withdraw (pro.json on; bank_rung withdraws a full bank, enact_ui enacts it): a 2-3 from $0
    (945 / x1.1 / cap 5,000) 1039, 2182, 3439, 4822, then 5,000 cashed out and 1039 again: 6 rounds 6,039 (5,000
    without the withdrawal, the cap stopping the deposits)."""
    from bloonsim.decision import econ as E

    seq = [E.bank_growth(0.0, 945.0, 1.1, 5000.0, n, withdraw=True) for n in range(1, 9)]
    assert seq == [1039.0, 2182.0, 3439.0, 4822.0, 5000.0, 6039.0, 7182.0, 8439.0]
    assert E.bank_growth(0.0, 945.0, 1.1, 5000.0, 6) == 5000.0


def test_t19409_values_past_h():
    """[e10_match16 t19409 r17] four 2-0 farms, H at the r19 start (farm_curve p50: 4 rounds left, 17.2 payouts),
    the bank holding 2,182 at H: the part of V past H (bananas x R_rem x 0.98 + bank_split). The cap under-counted
    the sell-fund 2-3 by 1,039 (5,239.4 -> 6,278.4 with the withdrawal); the 3-0 (+480/round for $3,200) still
    beats selling two 2-0s (-840/round) for a 2-3 on these terms, the direct chain (no sale) beats the 3-0."""
    from bloonsim.decision import econ as E

    gd = _gd()
    F = "BananaFarm"
    r_rem = E.rem_rounds(19, 19, 3, E.curve_rem_rounds(19))
    p_rem = E.rem_payouts(gd, 19, r_rem)
    assert r_rem == 4 and round(p_rem, 1) == 17.2

    def past_h(farms, held, wd):
        rate, bank = E.bank_split(gd, farms, r_rem, p_rem, held=held, withdraw=wd)
        return round(rate * r_rem * 0.98 + bank, 1)

    three = [(F, 3, 0)] + [(F, 2, 0)] * 3
    sellfund = [(F, 2, 3), (F, 2, 0)]
    chain = [(F, 2, 3)] + [(F, 2, 0)] * 3
    assert past_h([(F, 2, 0)] * 4, 0.0, True) == 6585.6
    assert past_h(three, 0.0, True) == 8467.2
    assert past_h(sellfund, 2182.0, False) == 5239.4 and past_h(sellfund, 2182.0, True) == 6278.4
    assert past_h(chain, 2182.0, False) == 8532.2 and past_h(chain, 2182.0, True) == 9571.2


def _fake_forker(outs):
    class VF:
        def econ_job(self, buys, end, key):
            return key

        def prefetch(self, jobs):
            return None

        def fork(self, key):
            return outs[key]

        def close(self):
            return None

    return VF()


def _out(**kw):
    base = dict(verdict="econ", dead=False, death_tick=None, lives_lost=0, cash=1000.0, uncollected=0.0, expired=0.0,
                bank=0.0, income=400.0, sell=0.0, rejected=(), end_tick=26101, ticks=100, note="",
                round_starts=(20000, 26101), payouts=(19500, 19860), cash_at_payouts=(5400.0, 5800.0))
    base.update(kw)
    return NS(**base)


def test_a_farm_fork_dying_while_hold_survives_is_not_excluded(monkeypatch):
    """[e10_match16 t21301] 'wait:farm:bank:1539 46583 x dies t25003' with hold 43214 alive at the same H: a farm
    changes no defence (§1 (c)), the move is valued (a note says the fork diverged); with hold failing too, or a
    defence tower's tier dying, the move stays excluded."""
    from bloonsim.decision import econ as E
    from bloonsim.decision import vulnfinder as V
    from bloonsim.match.actions import UpgradeTower

    gd = _gd()
    farm = E.EconMove("farm", "farm:up:1539:0", 3200.0, UpgradeTower(1539, 0), "BananaFarm#1539 3-0",
                      before=("BananaFarm", 2, 0), after=("BananaFarm", 3, 0))
    ace = E.EconMove("farm", "farm:up:65:0", 1800.0, UpgradeTower(65, 0), "Ace", before=None, after=None)
    inp = E.EconInput(tick=21301, round=19, me=0, cash=5456.0, free=5456.0, reserves=0.0, income=415.0,
                      income_mult=1.0, farms=((758, "BananaFarm", 3, 0), (1539, "BananaFarm", 2, 0)),
                      moves=(farm, ace), max_loss=12, knobs={"moves": ("hold", "farm")})

    def run(hold, moved):
        outs = {"econ:probe": _out(), "econ:hold": hold, "econ:farm:up:1539:0": moved, "econ:farm:up:65:0": moved}
        monkeypatch.setattr(V, "_scan_forker", lambda *a, **k: _fake_forker(outs))
        return E.plan(None, gd, inp)

    v = run(_out(cash=5456.0, lives_lost=3), _out(cash=2256.0, dead=True, death_tick=25003))
    by = {x.move.key: x for x in v.values}
    assert by["farm:up:1539:0"].ok and not by["farm:up:65:0"].ok and by["farm:up:65:0"].why == "dies t25003"
    assert any("farm:up:1539:0: fork dies t25003 while hold loses 3 <= 12" in n for n in v.notes)
    v = run(_out(cash=5456.0, lives_lost=40), _out(cash=2256.0, dead=True, death_tick=25003))  # hold fails too
    assert not {x.move.key: x for x in v.values}["farm:up:1539:0"].ok
