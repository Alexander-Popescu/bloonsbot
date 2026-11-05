"""e10_match15_ceramic (analysis sections 2 and 5, fixes 1 and 5): the scan said "loses 52 of 52 (dead)" on the
natural rounds 26-29 while the game lost 0 lives in each, and every rung stood down ($25,571 unspent at the r30
death). A dead forecast reality contradicts is "uncertain" (``scan.distrust_dead``): no cash hold, the planner does
not yield, eco does not freeze, no "still dies" buy. And the lethal candidate table at high cash
(``scan.lethal_table``): every chain and chain pairs. Planted stubs: no engine."""

from __future__ import annotations

from types import MethodType, SimpleNamespace

import bloonsim.analysis.eco as eco
import bloonsim.decision.reactions as reactions
from bloonsim.decision import vulnfinder as V
from bloonsim.decision.actions import econ_live, scan_freezes_eco
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.search import DefenceCandidate

_BOUND = ("_scan_param", "_scan_track", "_scan_distrusted", "_scan_hold_reason", "_scan_lethal_table",
          "_finish_scan")


def _player(**beh):
    b = {"scan.on": True, "scan.distrust_dead": True, "scan.dead_grace_ticks": 600, "econ.on": True, **beh}
    p = SimpleNamespace(behaviour=b, orders=[], spend_stats={}, thinks=[], _scan=None, _scan_busy=True,
                        _scan_sig=None, _need=None, _kill=None, _scan_on=lambda: True, _my_towers=lambda obs: (),
                        _econ=None, needs=[])
    p._set_need = lambda obs, cand, tick, source, plans: p.needs.append(cand.label)
    for name in _BOUND:
        setattr(p, name, MethodType(getattr(SearchPlayer, name), p))
    return p


def _dead(tick, lost=52, lives=52, leak=None):
    return V.FieldScan(tick=tick, lives=lives, lost=lost, dead=True, death_tick=tick + 447,
                       leak_tick=tick + 300 if leak is None else leak, horizon=3600, max_loss=10)


def _obs(tick, rnd, lives=52):
    return SimpleNamespace(tick=tick, round=rnd, me=SimpleNamespace(lives=lives, cash=17083.0), player=0)


def _step(p, tick, rnd, lives=52):
    p._scan = _dead(tick)
    obs = _obs(tick, rnd, lives)
    p._scan_track(obs, p._scan)
    p._econ = SimpleNamespace(tick=tick, sig=None)
    return obs


def test_two_dead_rounds_without_a_real_loss_are_distrusted():
    p = _player()
    obs = _step(p, 36856, 26)
    # inside the grace: trusted, the rule before (eco frozen, the planner yields, the search holds the cash)
    assert not p._scan_distrusted()
    assert scan_freezes_eco(p) and not econ_live(p, obs)
    assert p._scan_hold_reason() == "search"
    for t in (37100, 37300):
        _step(p, t, 26)
    assert not p._scan_distrusted()  # 444 ticks: still inside the grace
    obs = _step(p, 37500, 26)  # 644 ticks after the first dead forecast, past its leak tick, 0 real lives lost
    assert p._scan_distrusted()
    assert not scan_freezes_eco(p) and econ_live(p, obs)
    assert p._scan_hold_reason() == ""
    # round 27: the previous round's dead forecast lost 0 real lives: distrusted from its first decision
    obs = _step(p, 37900, 27)
    assert p._scan_distrusted() and econ_live(p, obs) and not scan_freezes_eco(p)
    lines = [o for o in p.orders if "scan.distrust_dead" in o]
    assert lines[0] == ("t37500 r26 scan.distrust_dead: scan: dead forecast distrusted (round 26: forecast 52 lost, "
                        "real 0; no leak in 600 ticks)")
    assert lines[1] == ("t37900 r27 scan.distrust_dead: scan: dead forecast distrusted (round 27: forecast 52 lost, "
                        "real 0; round 26's dead forecast (52 lost) lost 0 real)")
    assert len(lines) == 2  # one line per round
    # the kill rung: an uncertain dead forecast's "still dies" choice makes no fix need (the kill gate's "fix need")
    res = V.FieldScan(tick=37900, lives=52, lost=52, dead=True, death_tick=38347, leak_tick=38200, horizon=3600,
                      max_loss=10, choice=DefenceCandidate(actions=(), cost=600.0, kind="extra", label="new:MonkeyAc"),
                      choice_lost=52, choice_dead=True)
    inp = SimpleNamespace(tick=37900, round=27, fin={"t0": 0.0, "cash": 17083.0, "n": 3})
    p._finish_scan(_obs(37950, 27), inp, SimpleNamespace(answer=res), None)
    assert p.needs == [] and p._need is None
    assert any("still dies in the forecast: not bought (forecast distrusted)" in o for o in p.orders)


def test_a_dead_forecast_whose_round_really_leaks_stays_trusted():
    p = _player()
    _step(p, 36856, 26)
    obs = _step(p, 37500, 26, lives=30)  # 22 real lives lost (> the tolerance 10): the forecast is right
    assert not p._scan_distrusted()
    assert scan_freezes_eco(p) and not econ_live(p, obs)
    # the next round: the previous round's real loss was past the tolerance, so no carry-over
    _step(p, 37900, 27, lives=30)
    assert not p._scan_distrusted()
    assert not any("scan.distrust_dead" in o for o in p.orders)


def test_distrust_off_without_the_knob():
    p = _player(**{"scan.distrust_dead": False})
    _step(p, 36856, 26)
    obs = _step(p, 37500, 26)
    assert not p._scan_distrusted() and scan_freezes_eco(p) and not econ_live(p, obs)


# ------------------------------------------------------------------------------- the lethal candidate table

def _legal():
    return {(a, b) for a in range(5) for b in range(5) if min(a, b) <= 2}


def _tower(type_name, p1, p2):
    return SimpleNamespace(kind="tower", type_name=type_name, upgrade_seq=[0] * p1 + [1] * p2)


def test_lethal_table_forks_ace_4x_chain_and_chipper_pair(monkeypatch):
    """m15-like planted position (t41926, $19,000): Chipper 2-4 #616 (maxed), Chipper 1-2 #619, Chipper 2-1 #625,
    Ace 2-3 #700, Ace 1-0 #701. The match-15 table held only the cheap chains; the lethal table adds an Ace 4-x
    chain (#701 -> 4-0) and the Chipper 4-2 + 2-4 pair (#619 -> 4-2 with #625 -> 2-4). [unverified on the real
    positions_at(m15:t41926): the session is not in tests/decision/_live_positions.py]"""
    monkeypatch.setattr(eco, "step_cost", lambda st, me, acts, gd: 1000.0 * len(acts))
    monkeypatch.setattr(reactions, "upgrades_native", lambda st, gd, me, acts: True)
    tdef = SimpleNamespace(legal_combos=_legal(), upgrade_prices=[[1] * 4, [1] * 4])
    gd = SimpleNamespace(towers={"Bloonchipper": tdef, "MonkeyAce": tdef})
    belief = SimpleNamespace(sides=[SimpleNamespace(towers={
        616: _tower("Bloonchipper", 2, 4), 619: _tower("Bloonchipper", 1, 2), 625: _tower("Bloonchipper", 2, 1),
        700: _tower("MonkeyAce", 2, 3), 701: _tower("MonkeyAce", 1, 0)})])
    p = _player(**{"scan.lethal_table": True})
    p.cfg = SimpleNamespace(defence=SimpleNamespace(economy_towers=("BananaFarm",)))
    p._gd_ = lambda: gd
    p._note = lambda s: None
    obs = SimpleNamespace(player=0, tick=41926, round=29)
    base = [DefenceCandidate(actions=("x",), cost=4200.0, kind="extra", label="up:Bloonc#619.0->23")]
    out = p._scan_lethal_table(obs, belief, list(base), 19000.0, 19000.0)
    labels = [c.label for c in out]
    assert "up:Monkey#701.0->40" in labels  # the Ace 4-x chain
    assert "up:Bloonc#619.0->42+up:Bloonc#625.1->24" in labels  # the Chipper 4-2 + 2-4 pair
    assert not any("#616" in lb for lb in labels)  # the maxed 2-4 has no chain
    line = [o for o in p.orders if "scan.lethal_table" in o]
    assert line and "cut 0 by cap 48" in line[0]
    # the cap: the cut is logged; the chains come before the pairs
    p2 = _player(**{"scan.lethal_table": True, "scan.lethal_table_cap": 3})
    p2.cfg, p2._gd_, p2._note = p.cfg, p._gd_, p._note
    out2 = p2._scan_lethal_table(obs, belief, list(base), 19000.0, 19000.0)
    assert len(out2) == len(base) + 3
    assert any("cut " in o and "by cap 3" in o and " cut 0 " not in o for o in p2.orders)
    # low cash (not over 2x the dearest candidate): the table as before
    p3 = _player(**{"scan.lethal_table": True})
    p3.cfg, p3._gd_, p3._note = p.cfg, p._gd_, p._note
    assert p3._scan_lethal_table(obs, belief, list(base), 8000.0, 8000.0) == base
