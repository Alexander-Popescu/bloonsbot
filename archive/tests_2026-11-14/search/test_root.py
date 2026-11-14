"""The root (``bloonsim/search/root.py``) over a stub fork pool: P1 filter, P3 trigger, the invariants, the seeded
regret mix. The pool answers ``run_jobs`` with planted fork end states, so the whole evaluate -> root path runs
without the engine (identity calibration, no P1 rush)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SetTargeting
from bloonsim.search import opponent_api, root
from bloonsim.search.calibration import Calibration
from bloonsim.search.candidates import Candidate, SearchContext, hold_candidate
from bloonsim.search.evaluate import Budget, Outcome
from bloonsim.search.value import SideRead


def _side(lives: int = 150, cash: float = 1000.0, income: float = 300.0, dead: bool = False) -> SideRead:
    return SideRead(lives=lives, cash=cash, income=income, dead=dead)


class StubPool:
    def __init__(self, fn):
        self.fn = fn
        self.calls = 0

    def run_jobs(self, ctx, jobs, H):
        self.calls += 1
        out = {}
        for c, b in jobs:
            ours, his = self.fn(c, b)
            out[(c.id, b.key)] = Outcome(b, ours, his, int(H), int(H) - int(ctx.tick), None)
        return out


def _ctx(gd, *, rnd: int = 20, towers: dict | None = None, free: float = 1000.0) -> SearchContext:
    st = NS(players=[NS(lives=150), NS(lives=150)], sides=[NS(towers=towers or {}), NS(towers={})])
    obs = NS(opponent=NS(cash=0.0, income=0.0, powers=()), me=NS(powers=()))
    return SearchContext(obs=obs, state=st, gd=gd, me=0, tick=1000, round=rnd, map_name="park", side="left",
                         loadout=(), his_loadout=(), cash=free, free=free, income=300.0, seed=7)


def _decide(gd, cands, fn, *, ctx=None, st=None):
    types = opponent_api.load_types()
    belief = opponent_api.Belief(types)
    ctx = ctx or _ctx(gd)
    return root.decide(ctx, belief, StubPool(fn), state=st or root.RootState.new(7), types=types,
                       calib=Calibration(None), priors=None, budget=Budget(), candidates=cands, p1=None,
                       horizon_tick=1720)


def _c(cid: str, kind: str, choice: str, actions=(), cost: float = 0.0, **kw) -> Candidate:
    return Candidate(id=cid, kind=kind, choice=choice, actions=tuple(actions), cost=cost, **kw)


ECO = _c("economy:farm.place", "economy", "farm.place", [(0, PlaceTower("BananaFarm", 50.0, 60.0))], 1000.0)
TIER = _c("defence:tier:3:0", "defence", "tier:3:0", [], 400.0, upgraded_ids=(3,))


def test_root_picks_hold_when_only_hold_passes_p1(gd):
    # proof_fixes2 B: P1 = "does not die" (lives below the floor max(25, 0.2 x 150) = 30), no per-round tolerance:
    # the old planted 12-life leak passes now, so every candidate but the hold leaks to 20 lives
    def fn(c, b):
        return (_side(150 if c.kind == "hold" else 20), _side())

    d = _decide(gd, [hold_candidate(), ECO, TIER], fn)
    assert d.how == "p2" and not d.lethal
    assert d.chosen is not None and d.chosen.candidate.kind == "hold"
    by = {e.candidate.id: e for e in d.evaluations}
    assert by["hold"].p1_ok and not by[ECO.id].p1_ok and not by[TIER.id].p1_ok
    assert d.transaction is None
    assert d.record["schema"] == "search/1" and d.record["chosen"] == "hold"
    assert any(line.startswith("search: chose hold") for line in d.lines)


def test_root_p3_sends_now_on_a_sure_kill(gd):
    plan = NS(family="Rainbow", cost=800.0, key="planted", composition=(("RainbowGroup1", 10),))
    atk = _c("attack:rush:Rainbow:planted", "attack", "rush:Rainbow", [], 800.0, plan=plan)

    def fn(c, b):  # the rush kills him on every belief branch; the economy move scores higher
        if c.kind == "attack":
            return _side(), _side(lives=0, dead=True)
        return _side(cash=5000.0 if c.kind == "economy" else 1000.0), _side()

    d = _decide(gd, [hold_candidate(), ECO, atk], fn)
    assert d.how == "p3", d.lines
    assert d.chosen.candidate.id == atk.id
    e = d.chosen
    assert e.p3_ok and e.verdict.p_kill_min >= root.P3_MIN
    assert all(o.branch.kind == "belief" for o in e.outcomes) and len(e.outcomes) >= 2
    assert d.transaction is not None and d.transaction.source == atk.id


def _kill_calib(pk: float) -> Calibration:
    """A non-identity table: the survive side the identity, P(kill | excess >= 0) = ``pk`` (0 below)."""
    from bloonsim.search.calibration import FORK_BINS, L_GRID

    cell = {"n": 100, "bins": list(FORK_BINS), "n_bin": [10] * len(FORK_BINS),
            "p_ge": {str(L): [1.0 if e >= L else 0.0 for e in FORK_BINS] for L in L_GRID},
            "q10": list(FORK_BINS), "q50": list(FORK_BINS), "q90": list(FORK_BINS), "bias": 0.0}
    ke = {"min_cell": 20, "pooled": {"n": 100, "p": [0.0, 0.0, 0.0, 0.0, pk, pk, pk, pk]}, "bands": {},
          "families": {}}
    return Calibration({"schema": "calibration/1", "cells": {}, "pooled": {"survive": cell, "survive|natural": cell,
                                                                         "kill": cell}, "kill_excess": ke})


def _rush(cid: str = "attack:rush:Rainbow:planted", actions=(), **kw) -> Candidate:
    plan = NS(family="Rainbow", cost=800.0, key="planted", composition=(("RainbowGroup1", 10),), eco=0.0)
    return _c(cid, "attack", "rush:Rainbow", actions, 800.0, plan=plan, **kw)


@pytest.mark.parametrize("pk,want", [(0.4, False), (0.6, True)])
def test_p3_drain_and_kill_needs_the_calibrated_p3_min(gd, pk, want):
    """PLAN §2 P3: every branch kills (a) but the calibrated P(kill) must reach P3_MIN (0.5 since 2026-11-09) (b),
    EV > 0 (c)."""
    atk = _rush()

    def fn(c, b):
        return (_side(), _side(lives=0, dead=True)) if c.kind == "attack" else (_side(), _side())

    types = opponent_api.load_types()
    d = root.decide(_ctx(gd), opponent_api.Belief(types), StubPool(fn), state=root.RootState.new(7), types=types,
                    calib=_kill_calib(pk), priors=None, candidates=[hold_candidate(), ECO, atk], p1=None,
                    horizon_tick=1720)
    e = next(x for x in d.evaluations if x.candidate.id == atk.id)
    assert e.verdict.all_kill and abs(e.verdict.p_kill_ev - pk) < 1e-9
    from bloonsim.search.value import dollars_to_v

    # no start reading on the stand-in state: forced spend / sales 0; the dollar terms are the drain (his lives the
    # send takes at value.LIFE_VALUE each, 2026-11-07) and the send's $800
    from bloonsim.search.value import LIFE_VALUE

    assert e.verdict.drain == pytest.approx(LIFE_VALUE * 150)
    assert e.verdict.ev == pytest.approx(pk + (1 - pk) * dollars_to_v(e.verdict.drain - 800.0, 20, gd))
    assert e.verdict.send_cost == 800.0 and e.verdict.ev > 0
    assert e.p3_ok is want
    assert (d.how == "p3") is want, d.lines
    row = next(r for r in d.record["candidates"] if r["id"] == atk.id)
    assert {"p_kill", "ev", "forced_spend", "all_kill"} <= set(row)


def test_kill_all_table_is_the_p3_probability_when_every_branch_kills(gd):
    """Step 3: with every belief branch killing, P(kill) = the rush-level kill_all row (here 0.8 against a
    per-branch 0.5): P3 fires; the fit is monotone in the excess and shrinks an empty bin to its parent."""
    from bloonsim.search.calibration import fit_kill_all

    ka = fit_kill_all([(18, 300.0, True, "DartMonkey")] * 8 + [(18, 5.0, False, "DartMonkey")] * 8)
    p = ka["bands"]["16-20"]["p"]
    assert p == sorted(p) and p[0] < 0.3 and p[5] > 0.7
    cal = _kill_calib(0.5)
    cal.kill_all = {"pooled": {"p": [0.8] * 7}, "bands": {}, "cells": {}}
    atk = _rush()

    def fn(c, b):
        return (_side(), _side(lives=0, dead=True)) if c.kind == "attack" else (_side(), _side())

    types = opponent_api.load_types()
    d = root.decide(_ctx(gd), opponent_api.Belief(types), StubPool(fn), state=root.RootState.new(7), types=types,
                    calib=cal, priors=None, candidates=[hold_candidate(), ECO, atk], p1=None, horizon_tick=1720)
    e = next(x for x in d.evaluations if x.candidate.id == atk.id)
    assert e.verdict.all_kill and e.verdict.p_kill_ev == pytest.approx(0.8)
    assert e.p3_ok and d.how == "p3", d.lines


def test_pressure_send_ranks_by_ev_and_never_sells(gd):
    """A rush whose belief-weighted P(kill) is below P3_MIN (only his slowest q 0.1 draws die; 2026-11-07: P3 no longer
    needs every branch to kill, it needs P(kill) >= p3_min) is no P3; it enters the P2 ranking at the hold's score +
    EV when EV > 0; the same rush funded by a farm sale is refused."""
    atk = _rush()
    sold = _rush("attack:rush:Rainbow:planteds", actions=[(0, SellTower(7))], sold_ids=(7,))

    def fn(c, b):
        if c.kind == "attack" and b.key.endswith("@q0.1"):
            return _side(), _side(lives=0, dead=True)
        return _side(), _side(lives=90)

    farm = NS(type_name="BananaFarm", x=100.0, y=100.0, kind="tower", upgrade_seq=())
    d = _decide(gd, [hold_candidate(), atk, sold], fn, ctx=_ctx(gd, towers={7: farm}))
    by = {e.candidate.id: e for e in d.evaluations}
    hold = by["hold"]
    e = by[atk.id]
    assert not e.verdict.all_kill and not e.p3_ok and 0.0 < e.verdict.p_kill_ev < root.P3_MIN
    assert e.score == pytest.approx(hold.score + e.verdict.ev)
    assert d.how != "p3" and d.chosen.candidate.id == atk.id, d.lines
    assert any(r.rule == "inv.pressure_sell" and r.candidate_id == sold.id for r in d.refusals)


def test_forced_spend_nets_the_hold_and_caps_at_3x_cost(gd):
    """Step 1 (2026-11-09): forced spend = his spend under the send - his spend in the hold fork (same window); the
    forced dollars are capped at 3 x the send's cost."""
    from bloonsim.search import evaluate as E
    from bloonsim.search.value import dollars_to_v

    ctx = _ctx(gd)
    ctx.cache[("start_reads", 1000)] = (SideRead(lives=150, cash=0.0, income=300.0),
                                        SideRead(lives=150, cash=0.0, income=300.0, def_value=0.0))
    atk = _rush()
    br = E.Branch("type:x@q0.5", "belief", 1.0, "x", 0, None, None)
    # the branch drains 10 of his lives (2026-11-07: a branch without a drain forces nothing; the drain is $50 a life)
    outs = (Outcome(br, _side(), SideRead(lives=140, cash=0.0, income=300.0, def_value=5000.0), 1720, 720, None),)
    ctx.cache[("hold_his_spend", 1000)] = 1000.0
    r = E.attack_ev(atk, outs, ctx, Calibration(None), 0.0)
    assert r["gross_spend"] == pytest.approx(5000.0) and r["forced_spend"] == pytest.approx(4000.0)
    assert r["drain"] == pytest.approx(500.0)
    assert r["ev"] == pytest.approx(dollars_to_v(3 * 800.0 + 500.0 - 800.0, 20, gd))  # capped at 3 x $800
    ctx.cache[("hold_his_spend", 1000)] = 4500.0
    r = E.attack_ev(atk, outs, ctx, Calibration(None), 0.0)
    assert r["forced_spend"] == pytest.approx(500.0)
    assert r["ev"] == pytest.approx(dollars_to_v(500.0 + 500.0 - 800.0, 20, gd))


def test_a_send_he_absorbs_forces_nothing_and_kills_nothing(gd):
    """arena_20261107T000608Z (28 Blacks at 150 lives, EV +0.23): no belief branch drains a life -> no forced spend,
    no drain, P(kill) 0: the EV is the send's cost alone (negative)."""
    from bloonsim.search import evaluate as E
    from bloonsim.search.value import dollars_to_v

    ctx = _ctx(gd)
    ctx.cache[("start_reads", 1000)] = (SideRead(lives=150, cash=0.0, income=300.0),
                                        SideRead(lives=150, cash=0.0, income=300.0, def_value=0.0))
    atk = _rush()
    br = E.Branch("type:x@q0.5", "belief", 1.0, "x", 0, None, None)
    outs = (Outcome(br, _side(), SideRead(lives=150, cash=0.0, income=300.0, def_value=5000.0), 1720, 720, None),)
    r = E.attack_ev(atk, outs, ctx, Calibration(None), 0.0)
    assert r["forced_spend"] == 0.0 and r["drain"] == 0.0
    assert r["ev"] == pytest.approx(dollars_to_v(-800.0, 20, gd)) and r["ev"] < 0


def test_p_real_ge_is_monotone_in_the_fork_leak():
    """g1 interchange r7 t6931: a sparse high bin read a fork where we die (leak 120) at 0.131 against 0.307 for a
    4-life leak; P(real leak >= L | fork leak) never falls as the fork leak grows."""
    from bloonsim.search.calibration import FORK_BINS, L_GRID

    row = [0.0, 0.1, 0.307, 0.2, 0.2, 0.2, 0.2, 0.131, 0.131]
    cell = {"n": 100, "bins": list(FORK_BINS), "n_bin": [10] * len(FORK_BINS),
            "p_ge": {str(L): list(row) for L in L_GRID},
            "q10": list(FORK_BINS), "q50": list(FORK_BINS), "q90": list(FORK_BINS), "bias": 0.0}
    cal = Calibration({"schema": "calibration/1", "cells": {}, "pooled": {"survive": cell, "survive|natural": cell,
                                                                        "kill": cell}})
    ps = [cal.p_real_ge("survive", 7, "natural", f, 96) for f in (0, 1, 4, 10, 50, 120)]
    assert ps == sorted(ps) and ps[-1] >= 0.307


def test_attack_best_says_why_the_best_attack_was_not_sent(gd):
    """2026-11-07: the record's ``attack`` column (P3 never fired): the best attack's P(kill), EV and the reason."""
    atk = _rush()

    def fn(c, b):  # the rush drains nothing: no kill on any branch
        return _side(), _side()

    d = _decide(gd, [hold_candidate(), atk], fn)
    row = d.record["attack"]
    assert row["id"] == atk.id and row["p_kill"] == 0.0 and not row["p3_ok"]
    assert row["why"].startswith("P(kill) 0.000 <") and not row["all_kill"]


def test_his_stream_is_read_and_continued_in_the_no_rush_fork(gd):
    """g1 interchange r6-7: one BlackSpaced1 every 144 ticks; the no-rush branch continues it at that gap to H."""
    from bloonsim.search import evaluate as E
    from bloonsim.search.player import his_stream

    rows = [(t, "BlackSpaced1") for t in (5994, 6138, 6282, 6426)] + [(6000, "RedGroup1")]
    assert his_stream(rows, 6500) == ("BlackSpaced1", 144, 6426, 5994)
    assert his_stream(rows, 7200) is None  # the stream stopped (last one more than two gaps ago)
    ctx = _ctx(gd)
    ctx.tick = 6500
    ctx.cache["his_stream"] = ("BlackSpaced1", 144, 6426, 5994)
    cost = float(gd.send("BlackSpaced1").cost) * float(gd.rules.price_modifier)
    object.__setattr__(ctx, "obs", NS(opponent=NS(cash=100.0 * cost, income=0.0, powers=()), me=NS(powers=())))
    sp = E.stream_plan(ctx, 7000)
    assert sp is not None and sp.purchase_ticks[0] == 6570 and all(
        b - a == 144 for a, b in zip(sp.purchase_ticks, sp.purchase_ticks[1:]))
    # 2026-11-07 (g3 yellow_brick r4): bounded by the observed duration (432 ticks -> the 600-tick minimum past the
    # last send) and by H + 600, never 3,000 ticks past H
    assert sp.purchase_ticks[-1] <= 6426 + E.STREAM_TAIL_MIN_TICKS
    # and by his cash: two sends' worth stops it after two
    object.__setattr__(ctx, "obs", NS(opponent=NS(cash=2.0 * cost, income=0.0, powers=()), me=NS(powers=())))
    assert len(E.stream_plan(ctx, 7000).purchase_ticks) == 2
    object.__setattr__(ctx, "obs", NS(opponent=NS(cash=100.0 * cost, income=0.0, powers=()), me=NS(powers=())))
    ctx.cache["stream_plan"] = sp
    br = E.branches_for(hold_candidate(), ctx, opponent_api.Belief(opponent_api.load_types()), (), seed=7)
    assert br[0].key == "none" and br[0].his_plan is sp


def test_committed_rows_are_the_rows_due_now(gd):
    """arena_20261107T000608Z (owner: "hoarding money at the beginning"): a decision commits the rows due within the
    enact latency + COMMIT_TICKS (a kill: every row); a wait twin commits nothing, so the live Runner is never held
    by a schedule's later payout steps."""
    ctx = _ctx(gd)
    lim = int(ctx.enact_ticks) + root.COMMIT_TICKS
    now, later = PlaceTower("BananaFarm", 50.0, 60.0), PlaceTower("BananaFarm", 90.0, 60.0)
    sched = _c("economy:sched:0", "economy", "sched:0", [(0, now), (lim + 600, later)], 2200.0)
    assert root.committed(sched, "p2", ctx) == ((0, now),)
    assert root.committed(sched, "p3", ctx) == ((0, now), (lim + 600, later))
    wait = _c("economy:farm.place:wait", "economy", "farm.place", [(lim + 1, later)], 1100.0)
    assert root.committed(wait, "p2", ctx) == ()


def test_lethal_ties_go_to_abilities_then_upgrades_then_new_towers():
    """arena_20261107T000608Z (owner: "didnt use tower boost or powers on the bfbs, just spams stupid towers"): at
    equal death probability and lives kept, a power / ability first, an upgrade before a new tower."""
    power = _c("defence:power:TowerPower_Boost", "defence", "power:TowerPower_Boost", power="TowerPower_Boost")
    ability = _c("defence:ability", "defence", "ability")
    up = _c("defence:tier:3:0", "defence", "tier:3:0", upgraded_ids=(3,))
    new = _c("defence:new:MonkeyApprentice", "defence", "new:MonkeyApprentice", new_types=("MonkeyApprentice",))
    eco = _c("economy:farm.place", "economy", "farm.place")
    ranks = [root._lethal_rank(c) for c in (power, ability, up, new, eco)]
    assert ranks[0] == ranks[1] == 0 and ranks[0] < ranks[2] < ranks[3] < ranks[4]


@pytest.mark.parametrize("nri,want", [(3.0, [21, 21]), (10.0, [20, 21]), (None, [20, 20])])
def test_future_rushes_read_the_next_round_when_it_starts_in_the_window(gd, monkeypatch, nri, want):
    """Step 2b (2026-11-09): a round start inside the k-payout window -> the send model at the NEXT round (the r1-3
    hold saw no rush: the r2-3 rush mass starts at the next round); the window stays two payouts (720 ticks)."""
    from bloonsim.search import evaluate as E

    seen: list[int] = []

    def dist(obs, state, gd_, **kw):
        seen.append(int(obs.round))
        return [], {"p_none": 1.0, "p_drop": 0.0}

    monkeypatch.setattr(opponent_api, "rush_distribution", dist)
    monkeypatch.setattr(E, "next_round_view", lambda ctx, him: (E._RoundObs(ctx.obs, int(ctx.round) + 1), ctx.state))
    ctx = _ctx(gd)
    object.__setattr__(ctx, "obs", NS(opponent=NS(cash=0.0, income=300.0, powers=()), me=NS(powers=()),
                                      next_round_in=nri, round=20))
    object.__setattr__(ctx, "cache", {})
    if nri is None:  # no pending timer and no readable round start (a stand-in state): this round
        monkeypatch.setattr(E, "next_round_start", lambda ctx: None)
    E.future_rushes(ctx, 1720, 1)
    assert seen == want, ctx.notes


def test_v_never_clips_behind_or_ahead(gd):
    from bloonsim.search.value import e_ref, win_curve

    s = e_ref(10, gd)  # the old linear default clipped at |lead| >= E_ref / 2
    lo = [win_curve(x * s, 10, gd)[0] for x in (-4.0, -2.0, -0.6)]
    hi = [win_curve(x * s, 10, gd)[0] for x in (0.6, 2.0, 4.0)]
    assert 0.0 < lo[0] < lo[1] < lo[2] < 0.5 < hi[0] < hi[1] < hi[2] < 1.0


def test_eco_set_sends_are_never_attack_candidates():
    from bloonsim.analysis._core import SendOrder
    from bloonsim.search.candidates import eco_set_plan

    assert eco_set_plan(NS(sends=(SendOrder("BlueGroup1"), SendOrder("RedGroup1"))))
    assert not eco_set_plan(NS(sends=(SendOrder("BlueGroup1", camo=True),)))
    assert not eco_set_plan(NS(sends=(SendOrder("BlueGroup1"), SendOrder("LeadGroup1"))))
    assert not eco_set_plan(NS(sends=()))


def test_future_reserve_forks_the_hold_and_the_top3_economy(gd, monkeypatch):
    """Step 2: 25 % of the fork budget is reserved for p_death_future (the rushes after one / two payouts) on the
    hold and the first three economy candidates, ahead of the other candidates' own forks."""
    from bloonsim.search import evaluate as E

    plan = NS(family="Lead", rbe=100, key="fut", purchase_ticks=(), cost=500.0)
    monkeypatch.setattr(E, "p1_rushes", lambda ctx, max_rushes=3: ([], {"p_none": 1.0, "p_drop": 0.0}))
    monkeypatch.setattr(E, "future_rushes", lambda ctx, H, n=1: [("p1f:1:0", plan, 0.5, H + 360),
                                                                  ("p1f:2:0", plan, 0.5, H + 720)])
    monkeypatch.setattr(E, "self_policy", lambda ctx, types, rush, priors: (None, "stub"))
    econ = [_c(f"economy:e{i}", "economy", f"e{i}", [], 100.0) for i in range(5)]
    defs = [_c(f"defence:d{i}", "defence", f"d{i}", [], 100.0) for i in range(30)]

    def fn(c, b):  # the future rush kills the hold's board, never the others'
        return _side(10 if (b.kind == "p1f" and c.kind == "hold") else 150), _side()

    types = opponent_api.load_types()
    evs = E.evaluate([hold_candidate()] + econ + defs, _ctx(gd), opponent_api.Belief(types), StubPool(fn),
                     Budget(forks=40), types=types, calib=Calibration(None), priors=None, p1="auto",
                     horizon_tick=1720)
    by = {e.candidate.id: e for e in evs}
    fut = {cid for cid, e in by.items() if any(o.branch.kind == "p1f" for o in e.outcomes)}
    assert {"hold", "economy:e0", "economy:e1", "economy:e2"} <= fut
    assert sum(e.forks for e in evs if not e.cached and "budget" not in e.flags) <= 40
    assert any("budget" in e.flags for e in evs if e.candidate.kind == "defence")  # the reserve came first
    hold = by["hold"]
    assert hold.verdict.p_death_future == pytest.approx(0.75)  # 1 - (1 - 0.5) x (1 - 0.5)
    assert by["economy:e0"].verdict.p_death_future == 0.0


def test_threat_reserve_keeps_the_cheapest_fix(gd, monkeypatch):
    """2026-11-09: the hold's future-death risk > 0.02 is a threat; a tower answer forks the future death on the
    reserve; an economy candidate that would leave free cash below the cheapest P1-passing fix is refused."""
    from bloonsim.search import evaluate as E

    plan = NS(family="Lead", rbe=100, key="fut", purchase_ticks=(), cost=500.0)
    monkeypatch.setattr(E, "p1_rushes", lambda ctx, max_rushes=3: ([], {"p_none": 1.0, "p_drop": 0.0}))
    monkeypatch.setattr(E, "future_rushes", lambda ctx, H, n=1: [("p1f:1:0", plan, 0.5, H + 360)])
    monkeypatch.setattr(E, "self_policy", lambda ctx, types, rush, priors: (None, "stub"))

    def fn(c, b):  # the future rush kills every board but the tier's
        return _side(10 if (b.kind == "p1f" and c.kind != "defence") else 150), _side()

    types = opponent_api.load_types()
    d = root.decide(_ctx(gd, free=1000.0), opponent_api.Belief(types), StubPool(fn), state=root.RootState.new(7),
                    types=types, calib=Calibration(None), priors=None, candidates=[hold_candidate(), ECO, TIER],
                    p1="auto", horizon_tick=1720)
    by = {e.candidate.id: e for e in d.evaluations}
    assert by["hold"].verdict.p_death_future > 0.02 and by[TIER.id].verdict.p_death_future == 0.0
    assert d.record["threat"]["on"] and d.record["threat"]["reserve"]["fix"] == TIER.id
    assert any(r.rule == "inv.threat_reserve" and r.candidate_id == ECO.id for r in d.refusals)
    assert d.chosen.candidate.id != ECO.id


def test_attack_reads_the_holds_natural_death(gd):
    """2026-11-09 (g9 park r13): an attack's belief forks run on his field (our lives never move there); its no-rush
    death reads the hold's natural rounds, so a send never looks safer than the hold on a board the rounds kill."""
    atk = _rush()

    def fn(c, b):
        if c.kind == "attack":
            return _side(), _side(lives=120)
        return _side(10), _side()  # the natural rounds take our board to 10 lives

    d = _decide(gd, [hold_candidate(), atk], fn)
    by = {e.candidate.id: e for e in d.evaluations}
    assert by["hold"].verdict.p_death > 0.5
    assert by[atk.id].verdict.p_death == pytest.approx(by["hold"].verdict.p_death)
    assert d.how == "lethal" and d.chosen.candidate.kind != "attack", d.lines


def test_eco_chain_burst_is_the_pro_run_length():
    from bloonsim.search.candidates import pro_burst_size

    assert pro_burst_size() == 5  # human_timing.json send_bursts.run_length p90


def test_root_lethal_when_nothing_passes(gd):
    sell = _c("defence:compound:x", "defence", "compound", [(0, SellTower(9))], 0.0, sold_ids=(9,))

    # proof_fixes2 B: every candidate falls below the 30-life floor (was 146 / 120, which pass the new P1); the
    # compound leaks least
    def fn(c, b):
        return _side(25 if c.id == sell.id else 10), _side()

    towers = {9: NS(type_name="Bloonchipper", x=10.0, y=10.0, kind="tower", upgrade_seq=())}
    ctx = _ctx(gd, towers=towers)
    types = opponent_api.load_types()
    d = root.decide(ctx, opponent_api.Belief(types), StubPool(fn), state=root.RootState.new(1), types=types,
                    calib=Calibration(None), priors=None, candidates=[hold_candidate(), ECO],
                    lethal_candidates=[hold_candidate(), sell], p1=None, horizon_tick=1720)
    assert d.lethal and d.how == "lethal"
    assert d.chosen.candidate.id == sell.id


def test_invariants_refuse_the_planted_violations(gd):
    farm = NS(type_name="BananaFarm", x=100.0, y=100.0, kind="tower", upgrade_seq=())
    ctx = _ctx(gd, rnd=15, towers={7: farm}, free=1000.0)
    below, _why = root.below_farm_curve(ctx)
    new_ace = _c("defence:new:MonkeyAce", "defence", "new:MonkeyAce", [(0, PlaceTower("MonkeyAce", 80.0, 90.0))],
                 900.0, new_types=("MonkeyAce",))
    moab = _c("attack:rush:Blimp:z", "attack", "rush:Blimp", [], 5000.0,
              plan=NS(family="Blimp", cost=5000.0, key="z", composition=(("ZOMGGroup1", 1),)))
    churn = _c("defence:compound:churn", "defence", "compound",
               [(0, SellTower(7)), (48, PlaceTower("BananaFarm", 104.0, 100.0))], 1000.0, sold_ids=(7,))
    tgt = _c("defence:target:3:Strong", "defence", "target:3:Strong", [(0, SetTargeting(3, "Strong"))], 0.0)
    power = _c("defence:power:TowerPower_Boost", "defence", "power:TowerPower_Boost",
               [(0, ActivatePower("TowerPower_Boost"))], 0.0, power="TowerPower_Boost")

    def fn(c, b):  # everything passes P1; the violations score best
        rich = c.id in (new_ace.id, moab.id, churn.id, power.id)
        return _side(cash=9000.0 if rich else 1000.0), _side()

    d = _decide(gd, [hold_candidate(), tgt, new_ace, moab, churn, power], fn, ctx=ctx)
    rules = {r.candidate_id: r.rule for r in d.refusals}
    assert rules.get(moab.id) == "inv.moab_cash"
    assert rules.get(churn.id) == "inv.churn"
    assert rules.get(power.id) == "inv.power"
    if below:
        assert rules.get(new_ace.id) == "inv.farm"
    assert d.chosen.candidate.id not in rules
    assert all(r.line.startswith(f"search: {r.rule} refused ") for r in d.refusals)
    assert {r["rule"] for r in d.record["refusals"]} >= {"inv.moab_cash", "inv.churn", "inv.power"}


def test_farm_sales_prices_a_non_eco_sale_through_engine_towers(gd):
    """A candidate selling a non-eco tower (``any_tower``) reads the engine's sell value (``engine.towers.sell_value``:
    trunc(total spent x SellPriceModifier)), not 0: the old ``match.towers`` import never existed and priced it at 0."""
    dart = NS(id=7, kind="tower", type_name="DartMonkey", total_spent=200.0, x=100.0, y=100.0, upgrade_seq=())
    farm = NS(id=8, kind="tower", type_name="BananaFarm", total_spent=1000.0, x=150.0, y=100.0, upgrade_seq=())
    ctx = _ctx(gd, towers={7: dart, 8: farm})
    ctx.state.sides[0].round = NS(round=20)
    ctx.state.config = NS(unknowns=None)
    sale = _c("defence:compound:sell", "defence", "compound", [(0, SellTower(7)), (0, SellTower(8))], 0.0,
              sold_ids=(7, 8))
    assert root.farm_sales(sale, ctx, any_tower=True) == [(7, 160.0), (8, 800.0)]
    assert root.farm_sales(sale, ctx) == [(8, 800.0)]


def test_p1_death_probability_weights_the_rushes(gd):
    """P1 (proof_fixes2 B): sum_i p_i x P(death_i) + p_none x P(death | no rush) <= 0.02, death = lives below
    max(25, 0.2 x lives); identity calibration."""
    from bloonsim.search.evaluate import Branch, death_prob, lives_floor

    assert lives_floor(150) == 30 and lives_floor(60) == 25 and lives_floor(40) == 20 and lives_floor(1) == 1
    ctx = _ctx(gd)
    cal = Calibration(None)
    nat = Outcome(Branch("none", "belief", 1.0, None, 0, None, None), _side(150), _side(), 2000, 1000, None)

    def rush(i: int, p: float, lives: int) -> Outcome:
        return Outcome(Branch(f"p1:{i}", "p1", p, "self", 0, None, NS(family="Lead", rbe=100)), _side(lives),
                       _side(), 2000, 1000, None)

    ctx.cache["p1_dist"] = {"p_none": 0.9, "p_drop": 0.0, "keys": {"p1:0": 0.08, "p1:1": 0.02}}
    p, rows = death_prob([nat, rush(0, 0.08, 140), rush(1, 0.02, 10)], ctx, cal)
    assert abs(p - 0.02) < 1e-9 and rows[0] == ("p1:0", 0.08, 0.0) and rows[1] == ("p1:1", 0.02, 1.0)
    p2, _ = death_prob([nat, rush(0, 0.08, 10)], ctx, cal)  # p1:1 has no reading: counted as a death
    assert abs(p2 - 0.10) < 1e-9


def test_regret_mix_is_seeded():
    def ev(cid, score):
        c = _c(cid, "economy", cid, [], 0.0)
        return NS(candidate=c, score=score)

    rows = [ev("a", 0.50), ev("b", 0.495), ev("c", 0.40)]
    picks = [root.regret_mix(rows, root.RootState.new(3)).candidate.id for _ in range(2)]
    assert picks[0] == picks[1] and picks[0] in ("a", "b")
    st = root.RootState.new(3)
    seq = [root.regret_mix(rows, st).candidate.id for _ in range(20)]
    assert set(seq) <= {"a", "b"} and "a" in seq
    assert set(st.last_mix["band"]) == {"a", "b"}


@pytest.mark.parametrize("fork_leak,L,want", [(0, 1, 0.0), (5, 5, 1.0), (5, 6, 0.0), (0, 0, 1.0)])
def test_identity_calibration(fork_leak, L, want):
    cal = Calibration(None)
    assert cal.identity and cal.p_real_ge("survive", 10, "Lead", fork_leak, L) == want
    assert cal.interval("kill", 10, None, fork_leak) == (fork_leak, fork_leak)


def test_calibration_lookup_monotone():
    cell = {"n": 50, "bins": [0, 1, 3, 6, 11], "p_ge": {"1": [0.1, 0.5, 0.8, 0.9, 1.0], "5": [0.0, 0.1, 0.4, 0.7, 0.9],
                                                         "20": [0.0, 0.0, 0.1, 0.2, 0.5]},
            "q10": [0, 0, 1, 3, 6], "q90": [1, 4, 8, 15, 30], "bias": 2.0}
    cal = Calibration({"schema": "calibration/1", "cells": {"survive|11-15|Lead": cell}})
    assert not cal.identity
    for f in (0, 2, 4, 8, 12):
        ps = [cal.p_real_ge("survive", 12, "Lead", f, L) for L in (1, 3, 5, 10, 20, 40)]
        assert all(a >= b - 1e-12 for a, b in zip(ps, ps[1:])), ps
    for L in (1, 5, 20):
        ps = [cal.p_real_ge("survive", 12, "Lead", f, L) for f in (0, 2, 4, 8, 12)]
        assert all(a <= b + 1e-12 for a, b in zip(ps, ps[1:])), ps
    assert cal.interval("survive", 12, "Lead", 4) == (1, 8)
    assert cal.p50("survive", 12, "Lead", 4) == 2.0
