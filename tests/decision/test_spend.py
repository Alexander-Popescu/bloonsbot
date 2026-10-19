"""The spend decision (``SearchPlayer._spend``, DESIGN.md "The spend decision"): one purchase path, save-for-fix
(the fix bought at its latest safe moment, its money held until then) and save-for-kill (the kill curve's robust kill
within N payouts, held while the vulnerability report says we survive the hold). Planted boards: a scenario state at a
fixed round, the reports planted where a finder would deliver them."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim.decision.config import preset
from bloonsim.match.config import Loadout, MatchConfig

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _setup(gd, rnd, cash, *, spec="default", cls=None):
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = (cls or SearchPlayer)(preset(spec), gd=gd)
    p.reset(match_info(ms, gd, 0))
    p.model = None  # payouts: one per 6 s (no belief schedule needed for the planted reports)
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return p, ms, obs


def _bfb_threat(gd, p, obs, *, buy_in: int):
    """A vulnerability report whose one failing plan is a boosted BFB the opponent can first buy in ``buy_in``
    ticks, and its fix: one Bloonchipper at the first book spot."""
    from bloonsim.decision.player import _Due
    from bloonsim.decision.search import DefenceCandidate, FixReport
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower

    t = int(obs.tick)
    plan = SimpleNamespace(key="1xBFBGroup1|allout|boost:first", spacing="allout", purchase_ticks=(t + buy_in,),
                           cost=3000.0)
    v = RushVuln(plan=plan, base=ForkOutcome(verdict="dead", set_key="none", lives_before=150, lives_lost=150),
                 verdict="dead")
    rep = VulnReport(tick=t, me=0, tolerance=5, armed=(), vulns=[v], plans_total=1)
    x, y = side_spots(load_book(), "park", p.info.my_map_side)["Bloonchipper"][0]
    cost = p.knowledge.place_cost("Bloonchipper")
    cand = DefenceCandidate(actions=(PlaceTower("Bloonchipper", x, y),), cost=cost, label="new:Bloonchi")
    fix = FixReport(choice=cand, held_all=True, lives_lost=0, baseline_lost=150)
    needed_by = p._needed_by(obs, [v])
    assert needed_by == t + buy_in  # the failing plan's first purchase
    p._due = [_Due(t, "vuln", (rep, fix, None, 5, False, needed_by))]
    p._apply_due(obs)
    return cand, rep


def _kinds(out):
    return [(p.kind, type(p.action).__name__) for p in out]


@pytest.mark.needs_game_data
def test_fix_money_is_held_until_the_latest_safe_moment(gd):
    """Round 18, a BFB the opponent can buy in 212 ticks breaks us, the fix is one Bloonchipper and our cash pays it
    with $50 to spare. The scripted order (no need) spends that cash now on the line's next step / eco; the spend
    decision holds the fix money (no eco send, no line step from it) until ``needed_by - fix_lead_ticks`` and buys
    the fix then; the scripted base (``ScriptedBasePlayer``, the rule before) buys it at once."""
    from bloonsim.decision.player import ScriptedBasePlayer

    p, ms, obs = _setup(gd, 18, 0.0)
    price = p.knowledge.place_cost("Bloonchipper")
    p, ms, obs = _setup(gd, 18, price + 50.0)
    # the scripted order: the same cash goes to the line (an urgent build step) and eco
    free, _, _ = _setup(gd, 18, price + 50.0)
    spent = free._spend(obs, [], [])
    assert any(k in ("place", "send") for k, _ in _kinds(spent)), _kinds(spent)
    # the spend decision: the fix need (needed by the BFB's first purchase) holds the money
    cand, _ = _bfb_threat(gd, p, obs, buy_in=212)
    need = p._need
    assert need is not None and need.needed_by == obs.tick + 212 and p._threat_status == "unsafe"
    out = p._spend(obs, [], [])
    assert not [k for k, _ in _kinds(out) if k in ("place", "upgrade", "send")], _kinds(out)
    assert p.spend_trace[-1]["eco_held"] == "fix" and p.spend_trace[-1]["held"][0].startswith("fix new:Bloonchi")
    assert any("fix hold new:Bloonchi" in o for o in p.orders)
    # still held one decision before the due tick
    due = need.needed_by - p.scfg.fix_lead_ticks
    out = p._spend(replace(obs, tick=due - 6), [], [])
    assert not [k for k, _ in _kinds(out) if k in ("place", "send")]
    # due: the fix is bought (and the need is done)
    out = p._spend(replace(obs, tick=due), [], [])
    assert _kinds(out)[:1] == [("place", "PlaceTower")] and out[0].action == cand.actions[0], _kinds(out)
    assert p._need is None and p.spend_stats["fix_bought"] == 1
    # the rule before (ScriptedBasePlayer): bought on the first decision that has the need
    b, _, obs_b = _setup(gd, 18, price + 50.0, cls=ScriptedBasePlayer)
    _bfb_threat(gd, b, obs_b, buy_in=212)
    out = b._spend(obs_b, [], [])
    assert _kinds(out)[:1] == [("place", "PlaceTower")], _kinds(out)


@pytest.mark.needs_game_data
def test_fix_need_dropped_when_a_later_report_holds(gd):
    """A fix not bought yet is dropped when the next report holds without it: the held money was never spent."""
    from bloonsim.decision.player import _Due
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport

    p, ms, obs = _setup(gd, 18, 2000.0)
    _bfb_threat(gd, p, obs, buy_in=600)
    assert p._need is not None
    p._spend(obs, [], [])
    held = SimpleNamespace(key="1xBFBGroup1|allout|boost:first", spacing="allout", purchase_ticks=(obs.tick,),
                           cost=3000.0)
    safe = VulnReport(tick=obs.tick + 240, me=0, tolerance=5, armed=(), plans_total=1,
                      vulns=[RushVuln(plan=held, base=ForkOutcome(verdict="held", set_key="none"), verdict="held")])
    later = replace(obs, tick=obs.tick + 270)
    p._due = [_Due(later.tick, "vuln", (safe, None, None, 5, False, None))]
    p._apply_due(later)
    assert p._need is None and p._threat_status == "safe" and p.spend_stats["fix_dropped"] == 1
    assert any("fix dropped new:Bloonchi" in o and "holds without it" in o for o in p.orders)
    out = p._spend(later, [], [])  # the cash is the line's again (its next step, eco)
    assert out and p.spend_trace[-1]["eco_held"] != "fix" and not p.spend_trace[-1]["held"]


def _fake_curve_kill(monkeypatch, seen):
    """The kill finder of the curve, planted: the cheapest plan offered is a robust kill."""
    import bloonsim.decision.killfinder as kf

    def fake(state, side, plans, budget=None, **kw):
        seen.append((list(plans), kw.get("attacker_cash")))
        pv = kf.PlanVerdict(plan=plans[0], verdict="kill", robust=True, lives_taken=150)
        return kf.KillResult(verdict="kill", best=pv, evaluated=[pv], tick=int(state.tick), side=side, lives=150,
                             forks=3, plans_total=len(plans))

    monkeypatch.setattr(kf, "find_kill", fake)


@pytest.mark.needs_game_data
def test_save_for_kill_holds_one_payout(gd, monkeypatch):
    """The kill curve: nothing our $300 affords now kills (the kill gate has nothing new), the cheapest plan our cash
    affords after one payout is a robust kill: the player holds (no eco, no line step), releases the kill think when
    the cash is there (the held plan forked first), and drops the hold when the vulnerability report stops
    clearing it."""
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.killfinder import KillGate
    from bloonsim.decision.rushes import lattice_for_state

    p, ms, obs = _setup(gd, 10, 300.0)
    p._threat_status = "safe"
    p._cycle = CycleBudget()
    p._kill_gate = KillGate(0.25)
    seen: list = []
    _fake_curve_kill(monkeypatch, seen)
    cash, income = 300.0, float(obs.me.income)
    p._kill_curve_step(obs, ms, cash)
    now = lattice_for_state(ms, 0, gd, cash=cash, income=income, spacing_options=p.scfg.kill_finder_spacings,
                            horizon_s=p.scfg.kill_horizon_s, max_pairs=p.scfg.kill_finder_pairs)
    plans, attacker = seen[0]
    assert plans and all(q.cost > now.avail for q in plans)  # only what our cash does not afford now
    assert [q.cost for q in plans] == sorted(q.cost for q in plans)  # cheapest first
    assert attacker == pytest.approx(cash + p.scfg.kill_save_payouts * income)
    h = p._kill_hold
    assert h is not None and h["level"] == 1 and h["key"] == plans[0].key and h["cost"] <= cash + income + 1e-6
    rec = p.kill_curve[-1]
    assert rec["kill"]["payouts"] == 1 and [lv["payouts"] for lv in rec["levels"]] == [1, 2]
    assert any("save-for-kill" in o for o in p.orders)
    # the hold: the line's next step and eco wait (the scripted order would spend the $300 now)
    out = p._spend(obs, [], [])
    assert not [k for k, _ in _kinds(out) if k in ("place", "upgrade", "send")], _kinds(out)
    assert p.spend_trace[-1]["eco_held"] == "kill" and p.spend_stats["kill_held"] == 1
    assert any(h["key"] in x for x in p.spend_trace[-1]["held"])
    # the payout came: the kill think runs at once, the held plan first in the gate's plans
    paid = replace(obs, tick=obs.tick + 400, me=replace(obs.me, cash=h["cost"] + 1.0))
    p._spend(paid, [], [])
    assert h.get("released") == paid.tick and p._next_kill == paid.tick and p.spend_stats["kill_released"] == 1
    gate = p._kill_gate_check(paid, ms, float(paid.me.cash))
    if gate.run:
        assert gate.plans[0].key == h["key"]
    # a vulnerability report that does not hold drops it
    p._threat_status = "unsafe"
    p._spend(paid, [], [])
    assert p._kill_hold is None and any("save-for-kill dropped" in o for o in p.orders)


@pytest.mark.needs_game_data
def test_no_kill_hold_without_a_survival_verdict(gd, monkeypatch):
    """The curve finds the kill but the latest vulnerability report is unsafe: the hold is dropped on the first
    decision (no hold while we may not survive it)."""
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.killfinder import KillGate

    p, ms, obs = _setup(gd, 10, 300.0)
    p._threat_status = "unsafe"
    p._cycle = CycleBudget()
    p._kill_gate = KillGate(0.25)
    _fake_curve_kill(monkeypatch, [])
    p._kill_curve_step(obs, ms, 300.0)
    assert p._kill_hold is not None
    p._spend(obs, [], [])
    assert p._kill_hold is None and p.spend_stats["kill_hold_dropped"] == 1 and p.spend_stats["kill_held"] == 0
    assert not any(r["held"] for r in p.spend_trace)


@pytest.mark.needs_game_data
def test_warm_up_fills_caches_and_changes_no_decision_state(gd):
    """warm_up (a live runner, before the match clock): the spot planner's coverage tables for the loadout's towers
    are built; no order, no think timer, no need, no note."""
    p, ms, obs = _setup(gd, 6, 600.0)
    before = (list(p.orders), p._next_think, p._need, dict(p.spend_stats))
    p.warm_up(obs)
    assert (list(p.orders), p._next_think, p._need, dict(p.spend_stats)) == before
    assert p.planner is not None and len(p.planner._cov) >= 1 and p.planner._min_dist is not None
