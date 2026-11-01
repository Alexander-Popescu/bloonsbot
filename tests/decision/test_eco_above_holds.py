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


# ---------------------------------------------------------------------------------------------------- eco floor
# [dec-eco-floor] behaviour key ``eco.floor`` (PriorityArbiter._eco_floor): the eco window's sends up to its quota
# (EcoPolicy.sends_per_round) go out before every hold, except while sends are on our field

FLOOR = {"eco.floor": True}


def _quota(p, spr):
    """Give the player a per-round eco quota (``sends_per_round = spr``): every window of its line, or the base
    config's eco policy (the planted boards play the meta config without a line; the quota counts from round 0)."""
    line = p.line
    if line is not None:
        eco = tuple(replace(w, policy=replace(w.policy, sends_per_round=spr)) for w in line.eco)
        p.replace_line(line.with_(eco=eco))
    else:
        p.cfg = replace(p.cfg, eco=replace(p.cfg.eco, sends_per_round=spr))


#: round 18 from window 0: floor(0.06 x 19) = 1 eco send allowed
ONE = 0.06


def _floor_stats(p):
    return {k: v for k, v in p.spend_stats.items() if k.startswith("eco_floor")}


def _plain(gd, cash, keys=None):
    p, ms, obs = _H._setup(gd, 18, cash)
    if keys:
        p.behaviour = p.behaviour.with_params(keys)
    _quota(p, ONE)
    return p, obs


def _event_due(gd, p, obs, *, fix: bool):
    """A rush event's re-check (``_Due`` "vuln" with an event: sends on our field) whose one plan kills us: with
    ``fix`` the planted Bloonchipper fix (a need of source "event"), else none (the danger pause)."""
    from types import SimpleNamespace

    from bloonsim.decision.player import _Due
    from bloonsim.decision.search import DefenceCandidate, FixReport
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower

    t = int(obs.tick)
    plan = SimpleNamespace(key="10xCeramicGroup1|seen", spacing="seen", purchase_ticks=(), cost=3000.0)
    v = RushVuln(plan=plan, base=ForkOutcome(verdict="dead", set_key="none", lives_before=150, lives_lost=150),
                 verdict="dead")
    rep = VulnReport(tick=t, me=0, tolerance=5, armed=(), vulns=[v], plans_total=1)
    fr = None
    if fix:
        x, y = side_spots(load_book(), "park", p.info.my_map_side)["Bloonchipper"][0]
        cand = DefenceCandidate(actions=(PlaceTower("Bloonchipper", x, y),), cost=p.knowledge.place_cost("Bloonchipper"),
                                label="new:Bloonchi")
        fr = FixReport(choice=cand, held_all=True, lives_lost=0, baseline_lost=150)
    ev = SimpleNamespace(tick=t, first_tick=t)
    p._due = [_Due(t, "vuln", (rep, fr, ev, 5, False, t))]
    p._apply_due(obs)


@pytest.mark.needs_game_data
def test_floor_is_off_by_default_and_on_in_the_pro_behaviours(gd):
    from bloonsim.decision.behaviour import load_behaviour

    assert load_behaviour("default").get("eco.floor") is None
    assert load_behaviour("pro").get("eco.floor") is True and load_behaviour("pro_book").get("eco.floor") is True
    p, obs, _ = _board(gd, 2000.0)
    _quota(p, ONE)
    out = p._spend(obs, [], [])
    assert p.last_arbitration.fix == "hold" and not _sends(out) and not _floor_stats(p)
    assert all(ch.action.gate != _gate_floor() for ch in p.last_arbitration.choices)


def _gate_floor():
    from bloonsim.decision.actions import GATE_FLOOR

    return GATE_FLOOR


@pytest.mark.needs_game_data
def test_floor_sends_its_quota_above_a_fix_hold(gd):
    """Cash = the fix's price: the fix hold keeps all of it, yet the floor's one quota send goes out first (from the
    cash the hold would have kept) and nothing more (rung 6 is held, the quota is spent)."""
    p, obs, _ = _board(gd, 0.0, FLOOR)
    _quota(p, ONE)
    out = p._spend(obs, [], [])
    res = p.last_arbitration
    assert res.fix == "hold" and res.eco_held == "fix"
    assert len(_sends(out)) == 1 and out[0].kind == "send"
    assert [ch.action.gate for ch in res.choices if ch.action.kind == "eco_send"] == [_gate_floor()]
    assert _floor_stats(p) == {"eco_floor_fix": 1} and p.spend_stats["eco_held_fix"] == 1
    assert p._eco_quota_left(obs) == 0
    # the next decision of the round: the quota is spent, the floor sends nothing
    out = p._spend(replace(obs, tick=obs.tick + 6), [], [])
    assert not _sends(out) and _floor_stats(p) == {"eco_floor_fix": 1}


@pytest.mark.needs_game_data
def test_floor_runs_above_a_fix_being_bought(gd):
    p, obs, _ = _board(gd, 2000.0, FLOOR)
    _quota(p, ONE)
    due = p._need.needed_by - p.scfg.fix_lead_ticks
    out = p._spend(replace(obs, tick=due), [], [])
    res = p.last_arbitration
    assert res.fix == "buy" and [q.kind for q in out][:2] == ["send", "place"]  # the floor first, then the fix
    assert len(_sends(out)) == 1 and _floor_stats(p) == {"eco_floor_fix": 1}


@pytest.mark.needs_game_data
def test_floor_runs_above_the_rush_response(gd):
    def board(keys):
        p, obs = _plain(gd, 2000.0, keys)
        p._responding = lambda now: True  # the reaction policy responds to a rush
        return p, obs

    p, obs = board(None)
    assert not _sends(p._spend(obs, [], [])) and p.last_arbitration.eco_held == "response"
    p, obs = board(FLOOR)
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "response" and len(_sends(out)) == 1
    assert _floor_stats(p) == {"eco_floor_response": 1}


@pytest.mark.needs_game_data
def test_floor_runs_above_the_cash_only_danger_pause(gd):
    """The periodic threat think's danger pause (no event: the opponent could afford a kill) does not stop the
    floor; ``eco.in_danger`` is not needed for it."""
    p, obs = _plain(gd, 2000.0, FLOOR)
    p._threat_status = "unsafe"
    p._danger_until = int(obs.tick) + 300
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "danger" and len(_sends(out)) == 1
    assert _floor_stats(p) == {"eco_floor_danger": 1} and p.spend_stats["eco_held_danger"] == 1


@pytest.mark.needs_game_data
def test_floor_stands_down_on_the_field_danger_pause(gd):
    """A rush event's re-check without a fix sets the danger pause *and* marks it a field danger: no floor."""
    p, obs = _plain(gd, 2000.0, FLOOR)
    _event_due(gd, p, obs, fix=False)
    assert p._danger_until > int(obs.tick) and p._danger_field_until == p._danger_until
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "danger" and not _sends(out)
    assert _floor_stats(p) == {"eco_floor_off_field": 1}
    # the same pause set by a periodic think (no event): the floor runs above it again
    p._danger_field_until = -1
    out = p._spend(replace(obs, tick=obs.tick + 6), [], [])
    assert len(_sends(out)) == 1 and _floor_stats(p) == {"eco_floor_off_field": 1, "eco_floor_danger": 1}


@pytest.mark.needs_game_data
def test_floor_stands_down_for_a_fix_the_rush_on_our_field_needs(gd):
    p, obs = _plain(gd, 2000.0, FLOOR)
    _event_due(gd, p, obs, fix=True)
    assert p._need is not None and p._need.source == "event" and p._field_danger(obs)
    out = p._spend(obs, [], [])
    assert not _sends(out) and _floor_stats(p) == {"eco_floor_off_field": 1}


@pytest.mark.needs_game_data
def test_floor_without_a_hold_goes_first_and_never_above_the_quota(gd):
    """No hold: the floor's quota send goes out before the line step and rung 6 adds nothing (the quota is the cap
    of both); a window without a quota has no floor."""
    p, obs = _plain(gd, 5000.0, FLOOR)
    out = p._spend(obs, [], [])
    assert p.last_arbitration.eco_held == "" and len(_sends(out)) == 1 and out[0].kind == "send"
    assert _floor_stats(p) == {"eco_floor_none": 1}
    p, ms, obs = _H._setup(gd, 18, 5000.0)
    p.behaviour = p.behaviour.with_params(FLOOR)
    assert p._eco_quota_left(obs) is None
    p._spend(obs, [], [])
    assert not _floor_stats(p)
