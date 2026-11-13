"""Match layer on the real data: start state, income, sends, network, observation (WORK_BREAKDOWN §2 WS5 "Start",
"Income", "Sends", "Network", "Observation"; ES §2.3, §8.1-8.2, §1.3; research/bloon_sends.md).
Tick convention: action/result ticks are 0-based tick indices (the tick in whose APPLY_ACTIONS they run)."""

from __future__ import annotations

import dataclasses

import pytest

from bloonsim.match.actions import RejectReason, SendBloons
from bloonsim.unknowns import UnknownsConfig

from . import _oracle as O
from ._support import new_match, run, scenario_match, submit_and_step

pytestmark = pytest.mark.conformance

FORCED_POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


def _round_match(gd, r: int, cash: float = 650.0, income: float = 250.0, **kw):
    return scenario_match(gd, round=r, cash=(cash, cash), income=(income, income), natural_waves="none", **kw)


def _send(m, player: int, *names: str, camo: bool = False, regrow: bool = False):
    tick = m.tick
    acts = [SendBloons(n, camo=camo, regrow=regrow) for n in names]
    m.submit(player, acts)
    m.step()
    return [r for r in m.state.action_results if r.tick == tick and r.player == player]


# ---------------------------------------------------------------------------------------------------------------
# Start state and income (rules: StartingCash 650, StartingIncome 250, Lives 150; ES §2.3)
# ---------------------------------------------------------------------------------------------------------------


def test_start_state(gd):
    m = new_match(gd)
    for p in m.state.players:
        assert (p.cash, p.income, p.lives) == (650.0, 250.0, 150)
        assert tuple(t.power for t in p.powers) == FORCED_POWERS


def test_income_first_payment_at_round_1_start(gd):
    """Income every 6 s from StartGame: the first payment lands with round 1 (tick 360): 650 + 250 = 900."""
    m = new_match(gd)
    run(m, 359)
    assert m.state.players[0].cash == 650.0
    run(m, 1)
    assert m.state.players[0].cash == 900.0


def test_income_after_one_minute(gd):
    m = new_match(gd)
    run(m, 3600)
    assert [p.cash for p in m.state.players] == [3150.0, 3150.0]  # 650 + 10 x 250


def _income_ticks_reference(n: int, ticks: int) -> list[int]:
    """ES §2.3: float32 ``timer += dt``; ``if timer >= 6: timer -= 6`` (remainder carried) -> pay."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    timer, out = f32(0.0), []
    for t in range(1, ticks + 1):
        timer = f32(timer + DT)
        if timer >= f32(6.0):
            timer = f32(timer - f32(6.0))
            out.append(t)
            if len(out) == n:
                break
    return out


def test_income_ticks_follow_float32_timer_with_carry(gd):
    """Payments land where the carried float32 timer reaches 6 s: 360, 720, 1080, ... (not the cumulative 6k s
    boundaries 360, 721, ... of an un-reset clock)."""
    m = new_match(gd)
    paid = []
    cash = m.state.players[0].cash
    for _ in range(2200):
        m.step()
        if m.state.players[0].cash != cash:
            paid.append(m.tick)
            cash = m.state.players[0].cash
    assert paid[:6] == _income_ticks_reference(6, 2200)
    assert paid[:2] == [360, 720]


# ---------------------------------------------------------------------------------------------------------------
# Sends (ES §8.1; bloon_sends.md)
# ---------------------------------------------------------------------------------------------------------------


def test_send_locked_in_round_1(gd):
    m = new_match(gd)
    run(m, 400)
    assert m.state.round.current == 1
    (r,) = _send(m, 0, "RedGroup1")
    assert not r.accepted and r.reason is RejectReason.SEND_LOCKED


def test_red_group_round_2_price_and_eco(gd):
    m = _round_match(gd, 2)
    (r,) = _send(m, 0, "RedGroup1")
    assert r.accepted
    p = m.state.players[0]
    assert (p.cash, p.income) == (625.0, 251.0)


@pytest.mark.parametrize("latency,delays", [(0.0, (1,)), (0.25, (15, 16))])
def test_send_arrival_latency(gd, latency, delays):
    """Latency 0: in the receiver's queue on the next tick; 0.25 s: 15-16 ticks later (ES §8.2)."""
    m = _round_match(gd, 2, unknowns=UnknownsConfig(network_latency_s=latency))
    (r,) = _send(m, 0, "RedGroup1")
    assert r.accepted and m.state.sides[1].spawner.send_queue == []
    for _ in range(40):
        if m.state.sides[1].spawner.send_queue:
            break
        m.step()
    assert m.state.sides[1].spawner.send_queue
    assert m.tick - 1 - r.tick in delays
    assert m.state.sides[0].spawner.send_queue == []


def test_camo_blue_group_round_12(gd):
    m = _round_match(gd, 12)
    (r,) = _send(m, 0, "BlueGroup1", camo=True)
    assert r.accepted and r.info["cost"] == pytest.approx(92.4)  # 42 x CamoCostMod 2.2
    assert m.state.players[0].cash == pytest.approx(650.0 - 92.4)


def test_camo_locked_in_round_11(gd):
    m = _round_match(gd, 11)
    (r,) = _send(m, 0, "BlueGroup1", camo=True)
    assert not r.accepted and r.reason is RejectReason.MODIFIER_LOCKED


def test_camo_regen_zomg_send_costs_the_base_price_and_spawns_plain(gd):
    """ES §8.1 [fix-sends]: the camo/regen toggles reach a MOAB-class send (price unchanged, CalculateSetCost type
    > 0xfff) and the spawned blimp gets neither status (StatusImmunity). Swamp trace tick 31348: plain ZOMG."""
    m = _round_match(gd, 30, cash=100_000.0)
    (r,) = _send(m, 0, "ZOMGGroup1", camo=True, regrow=True)
    assert r.accepted and r.info["cost"] == 10000.0
    side = m.state.sides[1]
    for _ in range(300):  # ZOMGGroup1: one ZOMG, Interval 1.0 -> about 2 s after the arrival
        m.step()
        side = m.state.sides[1]
        if side.bloons.n:
            break
    b = side.bloons
    assert b.n == 1 and not b.camo[0] and not b.regrow[0] and int(b.id[0]) not in b.statuses


def test_seventh_send_is_queue_full(gd):
    # [send-head] the spawning head is not counted (match.sends.queued_against): five waves behind it fit
    m = _round_match(gd, 2, cash=10_000.0)
    rs = _send(m, 0, *["RedGroup1"] * 7)
    assert [r.accepted for r in rs] == [True] * 6 + [False]
    assert rs[-1].reason is RejectReason.QUEUE_FULL


def test_five_moab_groups_clamp_income_to_zero(gd):
    m = _round_match(gd, 20, cash=7500.0)
    rs = _send(m, 0, *["MOABGroup1"] * 5)
    assert all(r.accepted for r in rs)
    assert (m.state.players[0].income, m.state.players[0].cash) == (0.0, 0.0)


# ---------------------------------------------------------------------------------------------------------------
# Network (ES §1.3) and observation (ARCHITECTURE §9)
# ---------------------------------------------------------------------------------------------------------------


def test_synced_opponent_cash_is_at_most_one_net_tick_old(gd):
    """players[1].synced_opponent_cash is player 0's cash as of a 2 s net tick (NET_TICK_INTERVAL_S)."""
    m = _round_match(gd, 2)
    history: list[float] = []
    checked = 0
    for i in range(900):
        if i in (100, 400):
            m.submit(0, [SendBloons("RedGroup1")])
        m.step()
        history.append(m.state.players[0].cash)
        synced = m.state.players[1].synced_opponent_cash
        if synced is not None and i > 130:
            assert synced in history[-(O.ticks_until(2.0) + 2):]
            checked += 1
    assert checked > 700


def test_opponent_cash_hidden_by_default(gd):
    m = new_match(gd)
    run(m, 400)
    obs = m.observe(0)
    assert obs.opponent.cash is None and obs.me.cash == m.state.players[0].cash


def test_net_synced_visibility(gd):
    from bloonsim.match.config import Visibility, VisibilityConfig

    vis = (VisibilityConfig(opponent_cash=Visibility.NET_SYNCED), VisibilityConfig())
    m = new_match(gd, visibility=vis)
    run(m, 800)
    obs = m.observe(0)
    assert obs.opponent.cash == m.state.players[0].synced_opponent_cash is not None


def test_observation_is_immutable_and_detached(gd):
    m = _round_match(gd, 2)
    _send(m, 0, "RedGroup1")
    obs = m.observe(0, since_tick=0)
    snap = dataclasses.asdict(obs)
    run(m, 300)
    assert dataclasses.asdict(obs) == snap
    with pytest.raises(dataclasses.FrozenInstanceError):
        obs.me.cash = 1.0  # type: ignore[misc]


def test_submit_and_step_helper_reports_acceptance(gd):
    m = _round_match(gd, 2)
    assert submit_and_step(m, 0, SendBloons("RedGroup1")).accepted
