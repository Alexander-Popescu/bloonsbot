"""Observation builder: visibility, NET_SYNCED, immutability, events and results."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from bloonsim.match.actions import SendBloons
from bloonsim.match.config import Visibility, VisibilityConfig
from bloonsim.match.events import EventKind

from . import _fakes
from .conftest import set_round


def _vis(**kw):  # noqa: ANN003
    return VisibilityConfig(**kw)


def test_opponent_cash_hidden_by_default(new_match):
    m = new_match()
    m.step(500)
    obs = m.observe(0)
    assert obs.opponent.cash is None and obs.opponent.income is None
    # lives: EXACT by default (the HUD shows both lives bars; verify in-game)
    assert obs.opponent.lives == m.state.players[1].lives
    assert obs.opponent.powers is None and obs.opponent.loadout_towers is None
    assert obs.me.cash == m.state.players[0].cash and obs.me.lives == 150


def test_net_synced_equals_synced_value(new_match):
    vis = (_vis(opponent_cash=Visibility.NET_SYNCED, opponent_income=Visibility.NET_SYNCED,
                opponent_lives=Visibility.NET_SYNCED), VisibilityConfig())
    m = new_match(visibility=vis, match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 2)
    m.step(400)
    m.submit(1, [SendBloons("RedGroup1")])
    m.step(3)
    obs = m.observe(0)
    p0 = m.state.players[0]
    assert obs.opponent.cash == p0.synced_opponent_cash is not None
    assert obs.opponent.cash != m.state.players[1].cash  # the live value moved since the last net tick
    assert obs.opponent.income == p0.synced_opponent_income


def test_exact_visibility(new_match):
    m = new_match(visibility=(VisibilityConfig.full(), VisibilityConfig()))
    m.step(10)
    obs = m.observe(0)
    assert obs.opponent.cash == m.state.players[1].cash
    assert obs.opponent.loadout_towers == ("DartMonkey",)
    assert [p.power for p in obs.opponent.powers] == list(_fakes.FORCED)


def test_observation_is_immune_to_later_steps(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step(2)
    obs = m.observe(0, since_tick=0)
    snap = dataclasses.asdict(obs)
    m.step(800)
    assert dataclasses.asdict(obs) == snap
    with pytest.raises(dataclasses.FrozenInstanceError):
        obs.me.cash = 1.0  # type: ignore[misc]
    # mutating copied event data cannot reach the state
    ev = next(e for e in obs.events if e.data)
    ev.data["poison"] = 1
    assert all("poison" not in e.data for e in m.state.events.events)


def test_events_and_results_since_previous_observation(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 1)
    m.observe(0)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step()
    o1 = m.observe(0)
    assert len(o1.action_results) == 1 and not o1.action_results[0].accepted
    assert any(e.kind is EventKind.ACTION_REJECTED for e in o1.events)
    m.step()
    o2 = m.observe(0)
    assert o2.action_results == () and all(e.kind is not EventKind.ACTION_REJECTED for e in o2.events)
    # the opponent never sees my rejected actions
    o_opp = m.observe(1, since_tick=0)
    assert all(e.kind is not EventKind.ACTION_REJECTED for e in o_opp.events) and o_opp.action_results == ()


def test_send_queue_visibility(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step()
    o0 = m.observe(0)
    assert [s.bloonset for s in o0.opponent_board.incoming_sends] == ["RedGroup1"]  # in flight, I bought it
    m.step()
    o0 = m.observe(0)
    o1 = m.observe(1)
    assert [s.bloonset for s in o0.opponent_board.incoming_sends] == ["RedGroup1"]  # now queued on their side
    assert o1.my_board.incoming_sends is None  # opponent_send_queue HIDDEN by default
    assert all(e.kind is not EventKind.SEND_QUEUED for e in o1.events)


def test_send_menu(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 8)
    menu = {s.bloonset: s for s in m.observe(0).send_menu}
    assert [s.bloonset for s in m.observe(0).send_menu] == [s[0] for s in _fakes.SENDS]
    red = menu["RedGroup1"]
    assert red.unlocked and red.cost == 25.0 and red.income_change == 1.0
    assert red.camo_cost is None and red.regrow_cost == pytest.approx(45.0)
    assert not menu["ZOMGGroup1"].unlocked and menu["ZOMGGroup1"].regrow_cost is None


def test_round_phase_and_timers(new_match):
    m = new_match()
    o = m.observe(0)
    assert o.round_phase == "PRE_GAME" and o.round == 0 and o.next_income_in == pytest.approx(6.0)
    m.step(_fakes.ROUND1_TICK + 1)
    o = m.observe(0)
    assert o.round == 1 and o.round_phase == "ROUND"
    assert o.time == m.state.players[0].game_time and o.tick == m.tick


def test_boards_with_bloons_and_collectables(new_match, monkeypatch):
    from types import SimpleNamespace

    from bloonsim.match import observation

    monkeypatch.setattr(observation, "_route_lengths", lambda ms, gd, side_idx: {})  # the fake data has no maps
    m = new_match()
    b = m.state.sides[1].bloons
    b.n = 2
    b.id = np.array([5, 6], dtype=np.int64)
    b.alive = np.array([True, False])
    b.type_idx = np.array([0, 11], dtype=np.int64)
    for col in ("camo", "regrow"):
        setattr(b, col, np.array([True, False]))
    for col in ("x", "y", "distance", "health"):
        setattr(b, col, np.array([1.5, 2.5], dtype=np.float32))
    b.route = np.array([1, 0], dtype=np.int64)
    m.state.sides[0].tasks[9] = SimpleNamespace(id=9, kind="collectable", alive=True, x=3.0, y=4.0, value=60.0,
                                                duration=15.0, elapsed=5.0)
    o = m.observe(0)
    (bv,) = o.opponent_board.bloons
    assert (bv.id, bv.type_name, bv.camo, bv.route, bv.health) == (5, "Red", True, 1, None)
    (cv,) = o.my_board.collectables
    assert (cv.value, cv.expires_in) == (60.0, 10.0)
    assert o.opponent_board.collectables is None  # opponent_collectables HIDDEN
    m2 = new_match(visibility=(VisibilityConfig.full(), VisibilityConfig()))
    m2.state.sides[1].bloons = b
    assert m2.observe(0).opponent_board.bloons[0].health == 1.5
