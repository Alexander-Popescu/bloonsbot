"""Buying sends (WORK_BREAKDOWN §2 WS5 "Sends"; ES §8.1-8.2; research/bloon_sends.md)."""

from __future__ import annotations

import pytest

from bloonsim.match.actions import RejectReason, SendBloons
from bloonsim.match.events import EventKind
from bloonsim.match.sends import quote
from bloonsim.unknowns import UnknownsConfig

from . import _fakes
from .conftest import set_round


def _static(new_match, **over):  # noqa: ANN001, ANN003
    return new_match(match_options=_fakes.STATIC_ROUNDS, **over)


def _send(m, player, *actions):  # noqa: ANN001
    m.submit(player, list(actions))
    m.step()
    return m.state.action_results[-len(actions):]


def test_red_group_locked_in_round_1(new_match):
    m = _static(new_match)
    set_round(m, 1)
    (res,) = _send(m, 0, SendBloons("RedGroup1"))
    assert not res.accepted and res.reason is RejectReason.SEND_LOCKED
    assert m.state.players[0].cash == 650.0 and m.state.players[0].income == 250.0
    assert any(e.kind is EventKind.ACTION_REJECTED for e in m.state.events.events)


def test_red_group_round_2_cost_eco_and_latency_0(new_match):
    m = _static(new_match)
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step()  # purchase tick
    p0 = m.state.players[0]
    assert p0.cash == 625.0 and p0.income == 251.0
    (res,) = m.state.action_results
    assert res.accepted and res.info["cost"] == 25.0 and res.info["income_change"] == 1.0
    assert m.state.sides[1].spawner.send_queue == []  # not on the purchase tick
    m.step()
    q = m.state.sides[1].spawner.send_queue
    assert len(q) == 1 and q[0].bloonset == "RedGroup1" and q[0].sender == 0
    assert m.state.sides[0].spawner.send_queue == []  # never to one's own field


@pytest.mark.parametrize("latency", [0.25])
def test_latency_delays_arrival_15_to_16_ticks(new_match, latency):
    m = _static(new_match, unknowns=UnknownsConfig(network_latency_s=latency))
    set_round(m, 2)
    m.submit(0, [SendBloons("RedGroup1")])
    m.step()
    purchase_tick = m.tick - 1
    arrived = None
    for _ in range(40):
        m.step()
        if m.state.sides[1].spawner.send_queue:
            arrived = m.tick - 1
            break
    assert arrived is not None
    assert 15 <= arrived - purchase_tick <= 16


def test_camo_blue_group_round_12_and_11(new_match):
    m = _static(new_match)
    set_round(m, 12)
    (res,) = _send(m, 0, SendBloons("BlueGroup1", camo=True))
    assert res.accepted and res.info["cost"] == pytest.approx(92.4)
    assert m.state.players[0].cash == pytest.approx(650.0 - 92.4)
    assert m.state.players[0].income == pytest.approx(251.7)  # camo does not change eco

    m2 = _static(new_match)
    set_round(m2, 11)
    (res2,) = _send(m2, 0, SendBloons("BlueGroup1", camo=True))
    assert not res2.accepted and res2.reason is RejectReason.MODIFIER_LOCKED


def test_regrow_unlock_and_price(new_match):
    m = _static(new_match)
    set_round(m, 8)
    q = quote(m.state, m.gd, 0, "BlueGroup1", False, True)
    assert q.modifiers_allowed and q.cost == pytest.approx(42 * 1.8)
    qc = quote(m.state, m.gd, 0, "BlueGroup1", True, True)
    assert not qc.modifiers_allowed  # camo still locked at 8
    set_round(m, 12)
    qc = quote(m.state, m.gd, 0, "BlueGroup1", True, True)
    assert qc.modifiers_allowed and qc.cost == pytest.approx(42 * 2.2 * 1.8)
    set_round(m, 7)
    assert not quote(m.state, m.gd, 0, "BlueGroup1", False, True).modifiers_allowed


def test_camo_regrow_offset_knob(new_match):
    m = _static(new_match, unknowns=UnknownsConfig(camo_regrow_unlock_offset_applies=True))
    set_round(m, 12)
    assert not quote(m.state, m.gd, 0, "BlueGroup1", True, False).modifiers_allowed
    set_round(m, 14)
    assert quote(m.state, m.gd, 0, "BlueGroup1", True, False).modifiers_allowed


def test_moab_class_accepts_camo_regrow_at_the_base_price(new_match):
    """[fix-sends] CalculateSetCost skips camo/regrow for types > 0xfff; the send is accepted (swamp trace: 17 ZOMGGroup1
    with camo and regen)."""
    m = _static(new_match)
    set_round(m, 30)
    m.state.players[0].cash = 10_000.0
    base = quote(m.state, m.gd, 0, "MOABGroup1", False, False).cost
    (res,) = _send(m, 0, SendBloons("MOABGroup1", camo=True, regrow=True))
    assert res.accepted and res.info["cost"] == base
    assert m.state.players[0].cash == 10_000.0 - base


def test_moab_class_toggles_still_need_their_unlock_round(new_match):
    m = _static(new_match)
    set_round(m, 11)
    m.state.players[0].cash = 10_000.0
    assert not quote(m.state, m.gd, 0, "MOABGroup1", True, False).modifiers_allowed


def test_float32_cost_knob(new_match):
    m = _static(new_match, unknowns=UnknownsConfig(send_cost_arithmetic="float32"))
    set_round(m, 12)
    from bloonsim.f32 import f32

    assert quote(m.state, m.gd, 0, "BlueGroup1", True, False).cost == f32(f32(42.0) * 2.2)


def test_queue_full_counts_queued_and_in_flight(new_match):
    m = _static(new_match, unknowns=UnknownsConfig(network_latency_s=1.0))
    set_round(m, 2)
    results = _send(m, 0, *[SendBloons("RedGroup1") for _ in range(6)])
    assert [r.accepted for r in results] == [True] * 5 + [False]
    assert results[-1].reason is RejectReason.QUEUE_FULL
    assert m.state.players[0].cash == 650.0 - 5 * 25.0
    # the receiver's queue (here: still empty, all 5 in flight) plus in-flight sends count
    assert m.state.sides[1].spawner.send_queue == []


def test_queue_full_against_receiver_queue(new_match):
    m = _static(new_match)
    set_round(m, 2)
    _send(m, 0, *[SendBloons("RedGroup1") for _ in range(3)])
    m.step()
    assert len(m.state.sides[1].spawner.send_queue) == 3
    results = _send(m, 0, *[SendBloons("RedGroup1") for _ in range(3)])
    assert [r.reason for r in results] == [None, None, RejectReason.QUEUE_FULL]


def _fill_receiver_queue(m, head_timer: float, head_left: int = 1) -> None:  # noqa: ANN001
    """Five RedGroup1 waves in field 1's queue; the head has ``head_left`` bloons left and timer ``head_timer``."""
    from bloonsim.engine.spawning import sent_wave_runtime

    q = m.state.sides[1].spawner.send_queue
    q.clear()
    for i in range(5):
        w = sent_wave_runtime(m.gd, "RedGroup1", camo=False, regrow=False, sender=0)
        if i == 0:
            w.remaining_count, w.timer = head_left, head_timer
        q.append(w)


def test_mirror_drops_the_head_finishing_this_tick(new_match):
    """[fix-sends] ES §8.1: the sender tests its mirror, which holds the receiver's queue one latency ahead. At
    latency 0 a head whose last bloon spawns in this tick is gone when the purchase arrives (swamp trace tick 1457:
    BlueGroup1 accepted against 5 queued waves, head 1 bloon left)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32
    from bloonsim.match.sends import queued_against

    m = _static(new_match)
    set_round(m, 2)
    _fill_receiver_queue(m, head_timer=f32(f32(0.1) - DT))  # timer + dt >= interval: last spawn this tick
    assert queued_against(m.state, 0, m.gd) == 4
    (res,) = _send(m, 0, SendBloons("RedGroup1"))
    assert res.accepted


def test_mirror_keeps_a_head_still_spawning(new_match):
    from bloonsim.match.sends import queued_against

    m = _static(new_match)
    set_round(m, 2)
    _fill_receiver_queue(m, head_timer=-0.1)  # its last bloon is 12 ticks away
    assert queued_against(m.state, 0, m.gd) == 5
    (res,) = _send(m, 0, SendBloons("RedGroup1"))
    assert res.reason is RejectReason.QUEUE_FULL


def test_mirror_with_latency_counts_heads_done_before_arrival(new_match):
    """With latency L the purchase arrives ~L later: waves finishing before that are not in the mirror."""
    from bloonsim.match.sends import queued_against

    m = _static(new_match, unknowns=UnknownsConfig(network_latency_s=0.5))  # 30 ticks
    set_round(m, 2)
    _fill_receiver_queue(m, head_timer=-0.1, head_left=1)  # head done in 12 ticks, the next one ~54 later
    assert queued_against(m.state, 0, m.gd) == 4


def test_old_sender_queue_check_knob(new_match):
    from bloonsim.constants import DT
    from bloonsim.f32 import f32
    from bloonsim.match.sends import queued_against

    m = _static(new_match, unknowns=UnknownsConfig(sender_queue_check="queue_plus_in_flight"))
    set_round(m, 2)
    _fill_receiver_queue(m, head_timer=f32(f32(0.1) - DT))
    assert queued_against(m.state, 0, m.gd) == 5


def test_spectator_never_runs_the_queue_check(new_match):
    """[spectator] a spectator only receives sends (event 18 -> HandleSentBloonWave, no queue test)."""
    m = _static(new_match, spectator=True)
    set_round(m, 2)
    _fill_receiver_queue(m, head_timer=-0.1)
    (res,) = _send(m, 0, SendBloons("RedGroup1"))
    assert res.accepted


def test_five_moab_groups_clamp_income_to_zero(new_match):
    m = _static(new_match)
    set_round(m, 20)
    m.state.players[0].cash = 7500.0
    results = _send(m, 0, *[SendBloons("MOABGroup1") for _ in range(5)])
    assert all(r.accepted for r in results)
    assert m.state.players[0].income == 0.0 and m.state.players[0].cash == 0.0


def test_insufficient_cash_after_queue_check(new_match):
    m = _static(new_match)
    set_round(m, 30)
    (res,) = _send(m, 0, SendBloons("ZOMGGroup1"))
    assert res.reason is RejectReason.INSUFFICIENT_CASH and res.info["cost"] == 10000.0


def test_unknown_send(new_match):
    m = _static(new_match)
    (res,) = _send(m, 0, SendBloons("PurpleGroup9"))
    assert res.reason is RejectReason.UNKNOWN_SEND


def test_monkey_town_scales_eco(new_match):
    from bloonsim.engine.towers import TowerState

    m = _static(new_match)
    set_round(m, 20)
    m.state.sides[0].towers[99] = TowerState(id=99, type_name="MonkeyVillage", x=0.0, y=0.0, upgrade_seq=(0, 0, 0),
                                             owner=0)
    assert quote(m.state, m.gd, 0, "RedGroup1", False, False).income_change == pytest.approx(1.2)
    assert quote(m.state, m.gd, 0, "MOABGroup1", False, False).income_change == pytest.approx(-56 * 0.8)
    assert quote(m.state, m.gd, 1, "RedGroup1", False, False).income_change == 1.0


def test_send_menu_unlock_formula(fgd):
    from bloonsim.match.sends import unlock_round

    by = {s.name: s for s in fgd.sends}
    assert unlock_round(fgd, by["RedGroup1"]) == 2
    assert unlock_round(fgd, by["BlueGroup1"]) == 4
    assert unlock_round(fgd, by["CeramicGroup1"]) == 18
    assert unlock_round(fgd, by["ZOMGGroup1"]) == 24
    assert unlock_round(fgd, by["ZOMGGroup1"], reducers=30) == 0


def test_send_events_and_stats(new_match):
    m = _static(new_match)
    set_round(m, 2)
    _send(m, 0, SendBloons("RedGroup1"))
    m.step()
    kinds = [e.kind for e in m.state.events.events]
    assert EventKind.SEND_PURCHASED in kinds and EventKind.SEND_QUEUED in kinds
    st = m.state.players[0].stats
    assert st["sends"] == 1 and st["send_cost"] == 25.0 and st["send_eco"] == 1.0


def test_can_send_bloons_rule(fakes):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    gd = _fakes.make_gd(can_send_bloons=False)
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2), gd,
                  **_fakes.STATIC_ROUNDS)
    set_round(m, 30)
    (res,) = _send(m, 0, SendBloons("RedGroup1"))
    assert res.reason is RejectReason.SEND_LOCKED


@pytest.mark.needs_game_data
@pytest.mark.conformance
def test_real_data_send_quotes(gd, fakes):
    """With the real data (after WS1 merges): research/bloon_sends.md Table 1 numbers."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)),) * 2), gd,
                  **_fakes.STATIC_ROUNDS)
    set_round(m, 12)
    q = quote(m.state, gd, 0, "RedGroup1", False, False)
    assert (q.cost, q.income_change, q.unlocked) == (25.0, 1.0, True)
    assert quote(m.state, gd, 0, "BlueGroup1", True, False).cost == pytest.approx(92.4)
    set_round(m, 1)
    assert not quote(m.state, gd, 0, "RedGroup1", False, False).unlocked
