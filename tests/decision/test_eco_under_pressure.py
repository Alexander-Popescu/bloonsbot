"""[E10 match 16] The economy under his spaced sends (e10_match16_ceramic: eco held 'response' at 8-9 decisions of r2 /
r4 / r6 and 'danger' through r14-r19 while the scan of the real field said 'loses 1..11 -> holds'; his income ran
250 -> 1,240 by r20, ours 250 -> 430). A reaction window or a danger pause while the latest scan forecast holds within
the round's tolerance freezes nothing: ``Exact.responding`` is "the policy responds AND the scan does not hold", the
eco rung sends above the reserves, the planner stays live. A failing scan holds eco 'response' as before. Planted
boards of ``test_eco_above_holds.py``."""

from __future__ import annotations

import pathlib
from dataclasses import replace
from types import SimpleNamespace

import pytest


def _helpers():
    import importlib.util

    path = pathlib.Path(__file__).with_name("test_eco_above_holds.py")
    spec = importlib.util.spec_from_file_location("_test_eco_above_holds_pressure", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_E = _helpers()


def _scan(p, obs, lost, *, dead=False, max_loss=10):
    from bloonsim.decision.vulnfinder import FieldScan

    p._scan_on = lambda: True
    p._scan = FieldScan(tick=int(obs.tick), lives=int(obs.me.lives), lost=lost, dead=dead, death_tick=None,
                        leak_tick=None, horizon=1800, max_loss=max_loss)


def _board(gd, *, lost, responding=True, danger=False, dead=False):
    p, obs = _E._plain(gd, 2000.0)
    if responding:
        p._responding = lambda now: True  # the reaction policy responds to his spaced sends
    if danger:
        p._threat_status = "unsafe"
        p._danger_until = int(obs.tick) + 300
    _scan(p, obs, lost, dead=dead)
    return p, obs


def _econ_live_after(p, obs):
    """The planner's gate with the arbiter's Exact of the decision just made (a fresh verdict on an unchanged
    board; ``econ.on``)."""
    from bloonsim.decision.actions import Exact, _econ_live

    res = p.last_arbitration
    p.behaviour = p.behaviour.with_params({"econ.on": True})
    p._econ = SimpleNamespace(tick=int(obs.tick), fresh_tick=None, sig=None,
                              best=SimpleNamespace(kind="eco", cost=0.0))
    ex = Exact(responding=res.responding, fix=res.fix, holding=res.holding, save=None, danger=True,
               scan_holds=not res.responding)
    return _econ_live(p, obs, ex)


@pytest.mark.needs_game_data
def test_reaction_window_with_the_scan_holding_keeps_eco_and_the_planner(gd):
    p, obs = _board(gd, lost=8)
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert not res.responding and res.eco_held == ""
    assert _E._sends(out) and any(ch.action.kind == "eco_send" for ch in res.choices)
    assert p.spend_stats.get("eco_held_response", 0) == 0
    assert any("eco: reaction window, scan holds (loses 8 <= 10): eco / farms / line stay on" in o
               for o in p.orders)
    assert p.spend_stats.get("eco_scan_holds") == 1
    assert _econ_live_after(p, obs) is True
    # one line per round: the next decision of the round logs nothing more
    n = len(p.orders)
    p._spend(replace(obs, tick=obs.tick + 6), [], [])
    assert sum("eco_scan_holds" in o for o in p.orders[n:]) == 0


@pytest.mark.needs_game_data
def test_reaction_window_with_the_scan_failing_holds_eco_as_before(gd):
    p, obs = _board(gd, lost=11)  # 11 > 10: fails
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.responding and res.eco_held == "response" and not _E._sends(out)
    assert p.spend_stats["eco_held_response"] == 1 and "eco_scan_holds" not in p.spend_stats
    assert _econ_live_after(p, obs) is False
    p, obs = _board(gd, lost=0, dead=True)  # a dead forecast fails too
    p._spend(obs, [], [])
    assert p.last_arbitration.responding and p.last_arbitration.eco_held == "response"


@pytest.mark.needs_game_data
def test_danger_pause_with_the_scan_holding_keeps_eco(gd):
    p, obs = _board(gd, lost=8, responding=False, danger=True)
    assert not p.behaviour.get("eco.in_danger", False)
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.eco_held == "" and _E._sends(out)
    assert p.spend_stats.get("eco_held_danger", 0) == 0
    assert any("eco: danger pause, scan holds (loses 8 <= 10)" in o for o in p.orders)
    # the same pause with the scan failing: held 'danger' as before (the scan freeze names it first)
    p, obs = _board(gd, lost=12, responding=False, danger=True)
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "danger" and not _E._sends(out)


@pytest.mark.needs_game_data
def test_stale_or_lives_lost_scan_does_not_lift(gd):
    p, obs = _board(gd, lost=8)
    p._scan = replace(p._scan, tick=int(obs.tick) - 5000)  # older than refresh_ticks x 2
    p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "response"
    p, obs = _board(gd, lost=8)
    p._scan = replace(p._scan, lives=int(obs.me.lives) + 5)  # a life lost since the forecast
    p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "response"
