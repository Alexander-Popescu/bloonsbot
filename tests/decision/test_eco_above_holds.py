"""Behaviour-gated eco above the holds (branch ``dec-eco-above-holds``; DESIGN.md "The spend decision", rung 6):
``eco.above_fix_hold`` lets a fix need in its hold state stop blocking eco (eco spends only the free cash above the
fix ``HoldAction``), ``eco.in_danger`` lets the no-fix danger pause stop blocking it. Both default off; a fix being
bought blocks eco under both. Planted boards of ``test_spend.py``."""

from __future__ import annotations

import pathlib
from dataclasses import replace

import pytest

BOTH = {"eco.above_fix_hold": True, "eco.in_danger": True}


def _spend_helpers():
    import importlib.util

    path = pathlib.Path(__file__).with_name("test_spend.py")
    spec = importlib.util.spec_from_file_location("_test_spend_helpers_eco", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_H = _spend_helpers()


def _board(gd, extra, keys=None, *, buy_in=212):
    """Round 18 with the planted BFB threat whose fix (one Bloonchipper) is held: cash = the fix's price + ``extra``.
    ``keys``: behaviour params set on the player."""
    p, ms, obs = _H._setup(gd, 18, 0.0)
    price = p.knowledge.place_cost("Bloonchipper")
    p, ms, obs = _H._setup(gd, 18, price + extra)
    if keys:
        p.behaviour = p.behaviour.with_params(keys)
    _H._bfb_threat(gd, p, obs, buy_in=buy_in)
    assert p._need is not None
    return p, obs, price


def _sends(out):
    return [x for x in out if x.kind == "send"]


def _spent(out):
    return sum(float(q.cost) for q in out)


def _fix_hold(res):
    hs = [h for h in res.holds if h.reason == "fix"]
    assert len(hs) == 1
    return float(hs[0].amount)


@pytest.mark.needs_game_data
def test_default_fix_hold_blocks_eco(gd):
    p, obs, _ = _board(gd, 2000.0)
    assert not p.behaviour.get("eco.above_fix_hold", False) and not p.behaviour.get("eco.in_danger", False)
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.fix == "hold" and res.eco_held == "fix" and not _sends(out)
    assert p.spend_stats["eco_held_fix"] == 1 and "eco_above_fix" not in p.spend_stats


@pytest.mark.needs_game_data
def test_above_fix_hold_sends_eco_from_the_cash_above_the_hold(gd):
    cash_extra = 2000.0
    p, obs, price = _board(gd, cash_extra, {"eco.above_fix_hold": True})
    cash = float(obs.me.cash)
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.fix == "hold" and res.eco_held == "fix"  # the trace still says what was held
    hold = _fix_hold(res)
    assert hold > 0
    sends = _sends(out)
    assert sends and any(ch.action.kind == "eco_send" for ch in res.choices)
    # never into the hold: everything bought this decision fits in the cash above it
    assert _spent(out) <= cash - hold + 1e-6, (_spent(out), cash, hold)
    assert p.spend_stats["eco_above_fix"] == 1 and p.spend_stats["eco_held_fix"] == 0
    assert p._need is not None and p._need.state == "hold"


@pytest.mark.needs_game_data
def test_above_fix_hold_with_only_the_hold_amount_sends_nothing(gd):
    """Cash equal to the fix's price: the hold keeps it all (no payout before the due tick), eco has nothing."""
    p, obs, price = _board(gd, 0.0, {"eco.above_fix_hold": True})
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    hold = _fix_hold(res)
    assert not _sends(out) and _spent(out) <= float(obs.me.cash) - hold + 1e-6


@pytest.mark.needs_game_data
def test_in_danger_sends_eco_during_the_danger_pause(gd):
    def board(keys):
        p, ms, obs = _H._setup(gd, 18, 2000.0)
        if keys:
            p.behaviour = p.behaviour.with_params(keys)
        p._threat_status = "unsafe"
        p._danger_until = int(obs.tick) + 300  # an unsafe report without a fix
        return p, obs

    p, obs = board(None)
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "danger" and not _sends(out) and p.spend_stats["eco_held_danger"] == 1
    p, obs = board({"eco.in_danger": True})
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.eco_held == "danger" and _sends(out) and any(ch.action.kind == "eco_send" for ch in res.choices)
    assert p.spend_stats["eco_above_danger"] == 1 and p.spend_stats["eco_held_danger"] == 0
    # eco.above_fix_hold alone does not lift the danger pause
    p, obs = board({"eco.above_fix_hold": True})
    assert not _sends(p._spend(obs, [], [])) and p.last_arbitration.eco_held == "danger"


@pytest.mark.needs_game_data
def test_fix_hold_inside_a_danger_pause_needs_both_keys(gd):
    p, obs, _ = _board(gd, 2000.0, {"eco.above_fix_hold": True})
    p._danger_until = int(obs.tick) + 300
    assert not _sends(p._spend(obs, [], [])) and p.last_arbitration.eco_held == "fix"
    p, obs, _ = _board(gd, 2000.0, BOTH)
    p._danger_until = int(obs.tick) + 300
    assert _sends(p._spend(obs, [], [])) and p.spend_stats["eco_above_fix"] == 1


@pytest.mark.needs_game_data
@pytest.mark.parametrize("keys", [{"eco.above_fix_hold": True}, {"eco.in_danger": True}, BOTH])
def test_fix_being_bought_still_blocks_eco(gd, keys):
    p, obs, price = _board(gd, 2000.0, keys)
    due = p._need.needed_by - p.scfg.fix_lead_ticks
    out = p._spend(replace(obs, tick=due), [], [])
    res = p.last_arbitration
    assert res.fix == "buy" and res.eco_held == "fix" and not _sends(out)
    assert out and out[0].kind == "place"
    assert "eco_above_fix" not in p.spend_stats


def test_pro_behaviour_sets_both_keys_and_default_neither():
    from bloonsim.decision.behaviour import load_behaviour

    pro = load_behaviour("pro")
    assert pro.get("eco.above_fix_hold") is True and pro.get("eco.in_danger") is True
    assert pro.get("spot_rank.book") == "pro" and pro.get("spot_rank.targeting") is True
    d = load_behaviour("default")
    assert d.get("eco.above_fix_hold") is None and d.get("eco.in_danger") is None
