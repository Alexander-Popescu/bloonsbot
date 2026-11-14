"""The two-client network model (ES §1.3): post/deliver with latency, the 2 s net tick, handlers."""

from __future__ import annotations

import pytest

from bloonsim.engine.phases import StepContext
from bloonsim.match import network
from bloonsim.match.actions import SendBloons
from bloonsim.match.events import EventKind
from bloonsim.unknowns import UnknownsConfig

from . import _fakes
from .conftest import set_round


def test_synced_cash_is_last_net_tick_value(new_match):
    """players[1].synced_opponent_cash == player 0's cash as of the last 2 s net tick."""
    m = new_match(match_options=_fakes.STATIC_ROUNDS)
    set_round(m, 2)
    posted: list[tuple[int, float]] = []
    for i in range(1300):
        if i in (100, 500, 700):
            m.submit(0, [SendBloons("RedGroup1")])
        n_before = m.state.net_seq
        m.step()
        for msg in m.state.network:
            if msg.kind == "net_tick" and msg.sender == 0 and msg.seq >= n_before:
                posted.append((m.tick - 1, msg.payload["cash"]))
        if posted and m.tick - 1 > posted[-1][0]:
            # after the delivery tick, the mirror holds the last posted value
            assert m.state.players[1].synced_opponent_cash == posted[-1][1]
    assert len(posted) >= 9
    # the synced value differs from the live value between net ticks (income and sends changed it)
    assert any(c != posted[0][1] for _, c in posted)


def test_messages_delivered_in_deliver_at_then_seq_order(new_match):
    m = new_match()
    ms = m.state
    seen = []

    @network.register_handler("_test_kind")
    def _h(ms_, gd, ctx, msg):  # noqa: ANN001
        seen.append((ctx.tick, msg.payload["i"]))

    try:
        ctx = StepContext(ms=ms, gd=m.gd, tick=0)
        for i in range(3):
            network.post(ms, ctx, 0, "_test_kind", {"i": i})
        m.step(2)
        assert seen == [(1, 0), (1, 1), (1, 2)]
    finally:
        del network.HANDLERS["_test_kind"]


def test_posting_tick_never_delivers(new_match):
    m = new_match()
    ctx = StepContext(ms=m.state, gd=m.gd, tick=5)
    network.post(m.state, ctx, 0, "net_tick", {"cash": 1.0, "income": 2.0})
    msg = m.state.network[0]
    assert msg.posted_tick == 5 and msg.deliver_at == m.state.time


def test_unknown_kind_reported_once(new_match):
    m = new_match()
    ctx = StepContext(ms=m.state, gd=m.gd, tick=0)
    network.post(m.state, ctx, 0, "no_such_kind", {})
    network.post(m.state, ctx, 0, "no_such_kind", {})
    m.step(2)
    ev = [e for e in m.state.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert [e.data["what"] for e in ev] == ["net:no_such_kind"]
    assert m.state.network == [] or all(x.kind == "net_tick" for x in m.state.network)


def test_duplicate_handler_registration_rejected():
    with pytest.raises(ValueError):
        network.register_handler("net_tick")(lambda *a: None)


@pytest.mark.skip(reason="superseded: WS4 replaces the default bloon_boost handler (payload {power, source, caster, "
                         "target}); delivery of Bloon Boost is covered by tests/ws4")
def test_default_bloon_boost_handler_adds_spawn_modifier(new_match):
    m = new_match(unknowns=UnknownsConfig(network_latency_s=0.1))
    ctx = StepContext(ms=m.state, gd=m.gd, tick=0)
    network.post(m.state, ctx, 0, "bloon_boost", {"source": "BloonPower_Boost", "remaining": 12.0, "affects": 4,
                                                   "speed_multiplier": 1.2})
    m.step(6)
    assert m.state.sides[1].spawn_modifiers == []
    m.step(2)
    (mod,) = m.state.sides[1].spawn_modifiers
    assert (mod.source, mod.owner_player, mod.remaining, mod.affects, mod.speed_multiplier) == (
        "BloonPower_Boost", 0, 12.0, 4, 1.2)
    assert m.state.sides[0].spawn_modifiers == []


def test_in_flight_listing(new_match):
    m = new_match(match_options=_fakes.STATIC_ROUNDS, unknowns=UnknownsConfig(network_latency_s=0.5))
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1"), SendBloons("RedGroup1")])
    m.step()
    assert len(network.in_flight(m.state, "sent_wave", 0)) == 2
    assert network.in_flight(m.state, "sent_wave", 1) == []
