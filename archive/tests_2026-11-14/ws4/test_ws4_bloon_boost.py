"""Bloon Boost: network arrival, spawn modifier window, speed status at spawn (ES §8.3, §9.3).  [WS4]"""

from __future__ import annotations

import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.engine import status
from bloonsim.engine.spawning import WaveRuntime
from bloonsim.f32 import f32
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower
from bloonsim.unknowns import UnknownsConfig
from ws4_helpers import ctx_for, make_state, put_bloons, ticks_until

pytestmark = pytest.mark.needs_game_data

BOOST = STATUS_FLAGS["BloonSpeedBoost"]


def _cast_and_deliver(ms, gd):  # noqa: ANN001
    for t in ms.players[0].powers:
        t.elapsed = 30.0
    r = mp.activate_power(ms, gd, ctx_for(ms, gd, slot=None), 0, ActivatePower("BloonPower_Boost"), 1)
    assert r.accepted
    msg = ms.network.pop()
    assert msg.kind == "bloon_boost" and msg.sender == 0 and msg.payload["target"] == 1
    mp.on_message(ms, gd, ctx_for(ms, gd, slot=None), msg)
    return ms.sides[1].spawn_modifiers[-1]


def test_cast_posts_message_one_latency_later(fgd, fakes):
    ms = make_state(fgd, unknowns=UnknownsConfig(network_latency_s=0.25))
    for t in ms.players[0].powers:
        t.elapsed = 30.0
    ms.players[0].game_time = ms.players[1].game_time = 20.0
    r = mp.activate_power(ms, fgd, ctx_for(ms, fgd, slot=None), 0, ActivatePower("BloonPower_Boost"), 1)
    assert r.accepted
    assert not ms.sides[0].spawn_modifiers and not ms.sides[1].spawn_modifiers  # nothing until arrival
    (msg,) = ms.network
    assert msg.kind == "bloon_boost" and msg.deliver_at == pytest.approx(20.25)
    mp.on_message(ms, fgd, ctx_for(ms, fgd, slot=None), msg)
    assert not ms.sides[0].spawn_modifiers
    (m,) = ms.sides[1].spawn_modifiers
    assert (m.remaining, m.speed_multiplier, m.affects, m.affects_children, m.persists) == (12.0, 1.2, 4, True, -1)
    assert m.source == "BloonPower_Boost" and m.owner_player == 0


@pytest.mark.conformance
def test_sent_bloon_spawning_10s_into_window(fgd, fakes):
    ms = make_state(fgd)
    m = _cast_and_deliver(ms, fgd)
    side = ms.sides[1]
    for _ in range(600):  # BLOONS phase upkeep, 10 s
        status.tick_spawn_modifiers(side, DT)
    assert m.remaining == pytest.approx(2.0, abs=1e-4)
    put_bloons(side, fgd, [(10, "Red"), (11, "Red")])
    side.bloons.sent[0], side.bloons.natural[0] = True, False
    ctx = ctx_for(ms, fgd, slot=1)
    status.apply_spawn_modifiers(side, fgd, ctx, 0, sent=True)
    status.apply_spawn_modifiers(side, fgd, ctx, 1, sent=False)  # natural bloon: never affected
    st = side.bloons.statuses[10][BOOST]
    assert st.speed_scale == f32(1.2) and st.remaining == m.remaining and st.layers_left == -1
    assert 11 not in side.bloons.statuses
    tick = status.tick_statuses(side, fgd, ctx, 0)
    assert tick.speed_scales == (f32(1.2),) and tick.scale_speed(f32(73.5)) == f32(f32(73.5) * f32(1.2))
    n = 1
    while BOOST in side.bloons.statuses.get(10, {}):
        status.tick_statuses(side, fgd, ctx, 0)
        n += 1
    assert n == ticks_until(float(m.remaining)) and 115 <= n <= 125  # ~2 s


def test_bloons_already_on_track_unaffected(fgd, fakes):
    ms = make_state(fgd)
    side = ms.sides[1]
    put_bloons(side, fgd, [(5, "Red")], sent=True)
    _cast_and_deliver(ms, fgd)
    for _ in range(10):
        status.tick_spawn_modifiers(side, DT)
        status.tick_statuses(side, fgd, ctx_for(ms, fgd, slot=1), 0)
    assert 5 not in side.bloons.statuses


def test_modifier_lives_one_tick_past_zero(fgd, fakes):
    ms = make_state(fgd)
    m = _cast_and_deliver(ms, fgd)
    side = ms.sides[1]
    for _ in range(ticks_until(12.0)):
        status.tick_spawn_modifiers(side, DT)
    assert m.remaining <= 0.0 and side.spawn_modifiers == [m]
    status.tick_spawn_modifiers(side, DT)
    assert side.spawn_modifiers == []


def test_queued_sent_waves_get_interval_modifier(fgd, fakes):
    ms = make_state(fgd)
    side = ms.sides[1]
    side.spawner.send_queue.append(WaveRuntime(bloon="Red", remaining_count=8, interval=0.1, timer=-0.1, sent=True))
    m = _cast_and_deliver(ms, fgd)
    (wm,) = side.spawner.send_queue[0].modifiers
    assert (wm.modifier_id, wm.interval_multiplier, wm.remaining) == (m.id, 1.0, 12.0)


@pytest.mark.parametrize("mode,expected", [("full_duration", 2.0), ("remaining", 1.0)])
def test_children_copy_boost_status(fgd, fakes, mode, expected):
    ms = make_state(fgd, unknowns=UnknownsConfig(bloon_boost_child_copy=mode))
    side = ms.sides[1]
    put_bloons(side, fgd, [(1, "Ceramic"), (2, "Rainbow"), (3, "Rainbow")], sent=True)
    side.spawn_modifiers.append(__import__("bloonsim.engine.state", fromlist=["x"]).SpawnModifierInstance(
        id=99, source="BloonPower_Boost", owner_player=0, remaining=2.0, affects=4, speed_multiplier=1.2))
    ctx = ctx_for(ms, fgd, slot=1)
    status.apply_spawn_modifiers(side, fgd, ctx, 0, sent=True)
    for _ in range(60):
        status.tick_statuses(side, fgd, ctx, 0)
    assert side.bloons.statuses[1][BOOST].remaining == pytest.approx(1.0, abs=1e-4)
    status.on_pop(side, 1, [2, 3], gd=fgd, ctx=ctx)
    assert 1 not in side.bloons.statuses
    for cid in (2, 3):
        assert side.bloons.statuses[cid][BOOST].remaining == pytest.approx(expected, abs=1e-4)
