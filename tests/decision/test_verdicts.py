"""Verdict cache and the anytime loop (decision/verdicts.py; DESIGN.md "Verdict cache and the anytime loop").

Checked:

* the signature rules: a board change drops the verdicts of that board's kind (ours: threats; theirs: kills), cash
  inside its bucket keeps every verdict, a new opponent wave on our track drops threats but not kills, a power use
  (ours or theirs) drops both, the defender's cash only matters to a kill verdict that is a kill, our cash to a
  threat verdict only under a reaction set that spends it (and then through "the fix is still affordable");
* a re-validation keeps the previous verdict readable until the new one is usable (latency);
* on a planted board: every cached verdict equals a fresh full fork from the same state; the loop reaches full
  coverage of a static board's plans within a few ticks; the verdicts are identical on 0 and 2 workers;
* in a match: a rush event's decision runs the event thinks and no loop fork; the B4a guard (the cache and the loop
  read only the Observation and the belief).
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from bloonsim.decision.verdicts import (KILL, THREAT, Buckets, ForkParams, LoopState, Signature, Verdict,
                                        VerdictCache, cash_need, free_fields, fresh_verdict, kill_signature,
                                        log_bucket, threat_signature)

sys.path.insert(0, str(Path(__file__).resolve().parent))

BB = "BloonPower_BloonBoost"


# ------------------------------------------------------------------------------------------------------------------
# signatures (no game data)
# ------------------------------------------------------------------------------------------------------------------

def _tower(name, p1=0, p2=0, x=100.0, y=100.0, sell=50):
    return NS(type_name=name, p1=p1, p2=p2, x=x, y=y, kind="tower", targeting="First", sell_value=sell)


def _obs(*, tick=600, rnd=8, cash=1000.0, opp_towers=None, my_towers=None, my_powers=None, sends=(), opp_queue=(),
         lives=150, opp_lives=150):
    my_powers = my_powers if my_powers is not None else (NS(power=BB, uses_left=2, ready_in=0.0),
                                                         NS(power="TowerPower_TowerBoost", uses_left=2, ready_in=0.0))
    return NS(tick=tick, round=rnd, round_phase="ROUND",
              me=NS(cash=cash, lives=lives, powers=my_powers, income=300.0),
              opponent=NS(lives=opp_lives),
              my_board=NS(towers=tuple(my_towers or (_tower("DartMonkey"),)), incoming_sends=()),
              opponent_board=NS(towers=tuple(opp_towers or (_tower("Bloonchipper"),)), incoming_sends=tuple(opp_queue)),
              own_field_sends=tuple(sends))


class _Cache:
    """Signatures of an Observation as the player computes them (``SearchPlayer._verdict_sigs``)."""

    def __init__(self):
        self.vc = VerdictCache(gd=None, buckets=Buckets(), latency=6)

    def sigs(self, obs, *, opp_cash=2000.0, acts=(), need=None, policy=(), regime="eco"):
        b = self.vc.buckets
        return {KILL: kill_signature(obs, opp_lives=obs.opponent.lives, opp_activations=acts, opp_cash=opp_cash,
                                     own_cash=obs.me.cash, bloon_boost=BB, buckets=b, regime=regime),
                THREAT: threat_signature(obs, opp_activations=acts, opp_cash=opp_cash, opp_income=500.0,
                                         own_cash=obs.me.cash, waves_seen=self.vc.waves_seen, policy_state=policy,
                                         tolerance=5, allowance=0, buckets=b, need=need, regime=regime)}


def _plan(key, cost=500.0):
    return NS(key=key, cost=cost)


def _fill(c, sigs, *, kill_cls=("held", "robust"), threat_spends=False):
    for i, cls in enumerate(kill_cls):
        c.vc.put(Verdict(KILL, (f"k{i}",), _plan(f"k{i}"), cls, 600, 606, sigs[KILL], free=free_fields(KILL, cls)))
    c.vc.put(Verdict(THREAT, ("t0", "none", 60), _plan("t0"), "held", 600, 606, sigs[THREAT],
                     free=free_fields(THREAT, "held", False)))
    c.vc.put(Verdict(THREAT, ("t1", "buy:x", 60), _plan("t1"), "held", 600, 606, sigs[THREAT],
                     free=free_fields(THREAT, "held", threat_spends)))


def _kinds(c):
    return sorted((v.kind, v.key[0]) for v in c.vc.entries.values())


def test_log_bucket():
    assert log_bucket(1050, 1.25) == log_bucket(1200, 1.25) == 31  # 1.25^31 = 1010, 1.25^32 = 1262
    assert log_bucket(1050, 1.25) != log_bucket(1300, 1.25)
    assert log_bucket(None, 1.25) is None and log_bucket(0.0, 1.25) == 0


def test_cash_within_bucket_keeps_every_verdict():
    c = _Cache()
    _fill(c, c.sigs(_obs(cash=1050.0)), threat_spends=True)
    n = len(c.vc.entries)
    # our cash 1050 -> 1200 (same 25 % band), the opponent's estimate 2000 -> 2100 (same band), 54 ticks later
    assert c.vc.invalidate(c.sigs(_obs(cash=1200.0, tick=654), opp_cash=2100.0)) == 0
    assert len(c.vc.entries) == n
    # our cash out of the band: only the threat under a cash-spending set depends on it
    c.vc.invalidate(c.sigs(_obs(cash=3000.0, tick=660), opp_cash=2100.0))
    assert ("threat", "t1") not in _kinds(c) and ("threat", "t0") in _kinds(c) and ("kill", "k0") in _kinds(c)


def test_spending_set_depends_on_the_fix_being_affordable():
    c = _Cache()
    obs = _obs(cash=1000.0)
    s = c.sigs(obs, need=800.0)
    c.vc.put(Verdict(THREAT, ("t1", "buy:x", 60), _plan("t1"), "held", 600, 606, s[THREAT],
                     free=free_fields(THREAT, "held", True)))
    assert c.vc.invalidate(c.sigs(_obs(cash=2400.0), need=800.0)) == 0  # still affordable: kept, whatever the band
    assert c.vc.invalidate(c.sigs(_obs(cash=700.0), need=800.0)) == 1  # not affordable any more: dropped


def test_cash_need_of_the_armed_set():
    pol = NS(cfg=NS(eco_types=("BananaFarm",)),
             armed=(NS(kind="buy", cost=400.0), NS(kind="sell_buy", cost=900.0), NS(kind="power", cost=0.0)))
    obs = _obs(my_towers=(_tower("DartMonkey"), _tower("BananaFarm", sell=300)))
    assert cash_need(pol, obs) == pytest.approx(400.0 + 600.0)
    assert cash_need(NS(cfg=pol.cfg, armed=(NS(kind="power", cost=0.0),)), obs) is None
    assert cash_need(None, obs) is None


def test_board_change_drops_its_kind_only():
    c = _Cache()
    _fill(c, c.sigs(_obs()))
    c.vc.invalidate(c.sigs(_obs(opp_towers=(_tower("Bloonchipper", p1=1),))))  # their upgrade
    assert _kinds(c) == [("threat", "t0"), ("threat", "t1")]
    assert c.vc.stats["drops"][KILL] == {"opp_board": 2}
    c = _Cache()
    _fill(c, c.sigs(_obs()))
    c.vc.invalidate(c.sigs(_obs(my_towers=(_tower("DartMonkey"), _tower("TackShooter", x=200.0)))))  # our build
    assert _kinds(c) == [("kill", "k0"), ("kill", "k1")]


def test_new_wave_drops_threats_not_kills():
    c = _Cache()
    _fill(c, c.sigs(_obs()))
    c.vc.observe(_obs(tick=606, sends=((603, "RedGroup1", "Red", 1, 6, True),)))
    assert c.vc.waves_seen == 1
    c.vc.invalidate(c.sigs(_obs(tick=606)))
    assert _kinds(c) == [("kill", "k0"), ("kill", "k1")]
    # the same wave listed again (not new) and a repeated observation change nothing
    c.vc.observe(_obs(tick=612, sends=((603, "RedGroup1", "Red", 3, 6, False),)))
    c.vc.observe(_obs(tick=612, sends=((603, "RedGroup1", "Red", 3, 6, True),)))
    assert c.vc.waves_seen == 1
    # our send toward them is a kill input
    c.vc.invalidate(c.sigs(_obs(tick=618, opp_queue=(NS(bloonset="RedGroup1", camo=False, regrow=False,
                                                        queued_tick=615),))))
    assert _kinds(c) == []


def test_power_use_drops_both():
    c = _Cache()
    _fill(c, c.sigs(_obs()))
    used = (NS(power=BB, uses_left=2, ready_in=0.0), NS(power="TowerPower_TowerBoost", uses_left=1, ready_in=40.0))
    c.vc.invalidate(c.sigs(_obs(my_powers=used)))
    assert _kinds(c) == []
    c = _Cache()
    _fill(c, c.sigs(_obs()))
    c.vc.invalidate(c.sigs(_obs(), acts=((590, "TowerPower_TowerBoost"),)))  # theirs (a banner)
    assert _kinds(c) == []


def test_cash_regime_switch_drops_both():
    c = _Cache()
    _fill(c, c.sigs(_obs(), regime="eco"))
    assert c.vc.invalidate(c.sigs(_obs(tick=660), regime="eco")) == 0
    c.vc.invalidate(c.sigs(_obs(tick=666), regime="banking"))  # the opponent stopped eco sends: banking
    assert _kinds(c) == []
    assert c.vc.stats["drops"][KILL] == {"regime": 2} and c.vc.stats["drops"][THREAT] == {"regime": 2}


def test_defender_cash_matters_to_kills_only():
    c = _Cache()
    _fill(c, c.sigs(_obs(), opp_cash=2000.0))
    c.vc.invalidate(c.sigs(_obs(), opp_cash=5000.0))
    # the robust kill (their sell-and-upgrade reaction spends their cash) is dropped; the held one and the threats
    # (the opponent's cash shapes their plans' schedules: re-validated, soft) stay
    assert _kinds(c) == [("kill", "k0"), ("threat", "t0"), ("threat", "t1")]


def test_revalidation_keeps_the_previous_verdict_readable():
    c = _Cache()
    s = c.sigs(_obs())
    p = _plan("t0")
    c.vc.put(Verdict(THREAT, ("t0", "none", 60), p, "held", 600, 606, s[THREAT], free=frozenset({"own_cash"})))
    c.vc.put(Verdict(THREAT, ("t0", "none", 60), p, "broken", 606, 612, s[THREAT], lives=9,
                     free=frozenset({"own_cash"})))
    assert c.vc.get(THREAT, ("t0", "none", 60), 606).verdict == "held"  # the new one is not usable yet
    assert c.vc.get(THREAT, ("t0", "none", 60), 612).verdict == "broken"
    assert c.vc.revals == [(6, THREAT, "held", "broken", 0, 9)]
    head = c.vc.threat_head("none", 60, True, 612)
    assert head is not None and head.verdict == "broken" and head.age(612) == 6


def test_signature_has_no_python_hash():
    s1 = c1 = _Cache()
    a = s1.sigs(_obs())
    b = c1.sigs(_obs())
    assert a[KILL] == b[KILL] and a[THREAT] == b[THREAT]
    assert isinstance(a[KILL].hard, tuple) and all(isinstance(k, str) for k, _ in a[KILL].hard)
    assert Signature((("x", 1),)).changed(Signature((("x", 2),))) == ["x"]


# ------------------------------------------------------------------------------------------------------------------
# planted board: cached == fresh, coverage, workers
# ------------------------------------------------------------------------------------------------------------------

def _setup(gd):
    from test_rush_reactions import ME, OPP, _board

    from bloonsim.decision.killfinder import REACTIONS
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state

    ms = _board(gd, 8, my_cash=400.0, opp_cash=1500.0, opp_board="chip+wiz")
    pol = ReactionPolicy(gd, ME, ReactionConfig())
    params = ForkParams(me=ME, kill=dict(sim_s=30.0, reactions=REACTIONS),
                        vuln=dict(sim_s=15.0, attacker_cash=1500.0, tolerance=5, next_decision=ms.tick + 6, period=6),
                        allowance=0, policy=pol.fork_copy(), set_key="none", gate=60)
    klat = lattice_for_state(ms, ME, gd, cash=400.0, income=300.0, spacing_options="allout", horizon_s=2.0,
                             max_pairs=0, max_variants=4)
    tlat = lattice_for_state(ms, OPP, gd, cash=1500.0, income=300.0, spacing_options="allout", horizon_s=6.0,
                             max_pairs=0, max_variants=3)
    return ms, params, klat, tlat


def _loop(gd, ms, params, klat, tlat, executor, ticks=8):
    vc = VerdictCache(gd, latency=6)
    sigs = {KILL: Signature((("board", 1),)), THREAT: Signature((("board", 1),))}
    kplans, tplans = klat.plans(6), tlat.plans(4)
    cov = []
    for _ in range(ticks):
        st = LoopState(now=int(ms.tick), kill_ok=True, threat_ok=True, kill_plans=kplans, threat_plans=tplans,
                       kill_lat=klat, threat_lat=tlat, set_key="none", gate=60, kill_top=3)
        tasks = vc.select_tasks(st)
        # three forks: the threat head and one kill task take two every tick while the kill question is open
        vc.run_tasks(tasks, state=ms, params=params, sigs=sigs, max_forks=3, max_ticks=None, executor=executor)
        st.now = int(ms.tick) + 6
        cov.append(vc.coverage(st))
    return vc, cov


@pytest.mark.needs_game_data
def test_exhausted_report_seeds_no_safe_answer(gd):
    """B1 (REVIEW_CORRECTNESS_2026-10-19) through the cache: the verdicts of an exhausted think (park r10 board, 12
    plans, 3 forks) are seeded per forked plan only, and the cache's answer for the whole lattice is not "safe"
    (plans without a verdict are unresolved, never held)."""
    from test_vulnfinder import ME as VME, board

    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    ms = board(gd, "base")
    pol = ReactionPolicy(gd, VME, ReactionConfig())
    plans = lattice_for_state(ms, 1 - VME, gd, cash=6000.0, max_variants=6, max_pairs=2,
                              spacing_options="allout").plans(12)
    rep = find_vulnerabilities(ms, VME, plans, pol, VulnBudget(max_forks=3), gd=gd, opp_cash=6000.0, tolerance=15)
    assert not rep.complete and not rep.safe
    vc = VerdictCache(gd, latency=6)
    vc.seed_threat(rep, sig=Signature((("board", 1),)), tick=int(ms.tick), ready=int(ms.tick))
    gate = int(round(float(rep.gate_rbe)))
    keys = [p.key for p in plans]
    assert vc.threat_status(keys, rep.armed_key, gate, True, int(ms.tick)) != "safe"
    forked = {v.plan.key for v in rep.vulns if v.base is not None}
    assert {v.plan_key for v in vc.entries.values()} <= forked  # nothing seeded for an unjudged plan
    if all(vc.threat_for(k, rep.armed_key, gate, True, int(ms.tick)) is not None and
           vc.threat_for(k, rep.armed_key, gate, True, int(ms.tick)).verdict == "held" for k in forked):
        assert vc.threat_status(sorted(forked), rep.armed_key, gate, True, int(ms.tick)) == "safe"


@pytest.mark.needs_game_data
def test_cached_equals_fresh_and_full_coverage_on_a_static_board(gd):
    ms, params, klat, tlat = _setup(gd)
    vc, cov = _loop(gd, ms, params, klat, tlat, None)
    assert cov[-1] == (1.0, 1.0), cov  # every top kill plan and every opponent plan has a verdict
    first = next(i for i, c in enumerate(cov) if c == (1.0, 1.0))
    assert first <= 5, cov
    assert vc.stats["forks"] > 0
    for v in vc.entries.values():
        lat = klat if v.kind == KILL else tlat
        assert fresh_verdict(v, ms, params, lat, gd) == (v.verdict, v.lives), v.as_dict()


@pytest.mark.needs_game_data
def test_loop_identical_on_0_and_2_workers(gd):
    from bloonsim.decision.forkpool import shared_pool

    ms, params, klat, tlat = _setup(gd)
    a, ca = _loop(gd, ms, params, klat, tlat, None, ticks=4)
    b, cb = _loop(gd, ms, params, klat, tlat, shared_pool(2, gd), ticks=4)

    def rows(vc):
        return [(k, v.verdict, v.lives, v.leak_tick, v.plan.purchase_ticks) for k, v in vc.entries.items()]

    assert rows(a) == rows(b) and ca == cb
    assert a.stats["forks"] == b.stats["forks"] and a.stats["ticks"] == b.stats["ticks"]


# ------------------------------------------------------------------------------------------------------------------
# in a match
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_rush_event_preempts_the_loop(gd):
    from test_rush_reactions import _REACT, _board, _first_event, _play
    from test_rush_reactions import _plan as rush_plan

    from bloonsim.decision.config import preset

    ms = _board(gd, 6, my_cash=600.0, opp_cash=1200.0)
    plan = rush_plan(gd, ms, 1200.0)
    p, _ = _play(gd, ms, plan, preset(_REACT + ",verdict_cache=1"))
    ev = _first_event(p, plan)["tick"]
    rec = {r.tick: r for r in p.verdicts.records}
    assert rec[ev].event and rec[ev].forks == 0  # the event's thinks own the decision
    assert any(t.tick == ev and t.kind == "threat" for t in p.thinks)
    assert sum(r.forks for r in p.verdicts.records if not r.event) > 0  # the loop runs on the other decisions
    loop = [s for _t, spent in p.cycle_log for s in spent if s[0] == "verdicts"]
    # the budget, plus the rest of the last started task: a threat verdict over every start offset (DESIGN.md "Start
    # offsets"), a kill verdict's no-reaction fork and its two robustness forks ("Defender model")
    from bloonsim.decision.vulnfinder import parse_offsets

    task = max(len(parse_offsets(p.scfg.threat_start_offsets)), 3)
    assert loop and all(f <= p.scfg.tick_forks - 1 + task for _k, f, _x in loop), loop


@pytest.mark.needs_game_data
def test_b4a_guard_with_the_verdict_cache(gd):
    from test_decision import _GuardedMatch

    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ps = [make_player("search:anytime", gd), make_player("meta", gd)]
    cfg = MatchConfig(map_name="park", seed=1, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    guard = _GuardedMatch(m)
    ps[0].bind_match(guard, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < 4:
        drive(m, slots, 600)
    p = ps[0]
    assert not guard.violations, guard.violations[:5]
    assert not [o for o in p.orders if "error" in o], p.orders
    assert p.verdicts is not None and p.verdicts.stats["forks"] > 0
    assert any(r.threat_age is not None and r.threat_age >= 0 for r in p.verdicts.records)
