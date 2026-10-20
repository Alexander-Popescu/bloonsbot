"""Boosts Only powers: trackers, Tower Boost, Bloon Boost, Red Hot Spikes (WORK_BREAKDOWN §2 WS4; ES §9.1-9.4).
Tick convention: action/result ticks are 0-based tick indices (the tick in whose APPLY_ACTIONS they run)."""

from __future__ import annotations

import pytest

from bloonsim.constants import STATUS_FLAGS
from bloonsim.match.actions import ActivatePower, RejectReason
from bloonsim.unknowns import UnknownsConfig

from . import _oracle as O
from ._support import (ShotLog, assert_confirmed, bloon_ids, diffs, new_match, only_tower, pending, point_at,
                       projectiles, route_def, row_of, run, scenario_match, step_ctx, submit_and_step)

pytestmark = pytest.mark.conformance

TB, BB, RHS = "TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"
D_TOWER = 300.0
READY = ({TB: 30.0, BB: 30.0}, {TB: 30.0, BB: 30.0})


def _xy(gd, d, node=0):
    return point_at(route_def(gd, "park", "left", node).points, d)


def _dart_vs_zomg(gd, extra_towers=()):
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    x, y = _xy(gd, D_TOWER)
    m = scenario_match(gd, towers=((TowerSpec("DartMonkey", x, y),) + tuple(extra_towers), ()),
                       bloons=((BloonSpec("ZOMG", 0, D_TOWER - 60.0, health=1e6),), ()), power_elapsed=READY)
    side = m.state.sides[0]
    return m, side, [t for t in side.towers.values() if t.kind == "tower"]


def _first_accepted(m, player, action, until_tick):
    while m.tick <= until_tick:
        r = submit_and_step(m, player, action)
        if r.accepted:
            return r.tick
    return None


# ---------------------------------------------------------------------------------------------------------------
# Trackers (ES §9.1)
# ---------------------------------------------------------------------------------------------------------------


def test_trackers_start_half_charged(gd):
    from bloonsim.match.powers import effective_powers, init_trackers
    from bloonsim.match.config import Loadout

    powers = effective_powers(gd, Loadout(("DartMonkey", "BananaFarm", "MonkeyVillage")))
    assert powers == (TB, BB, RHS)
    tr = {t.power: t for t in init_trackers(gd, powers)}
    assert (tr[TB].elapsed, tr[BB].elapsed, tr[RHS].elapsed) == (15.0, 15.0, 0.0)
    assert all(t.max_uses == 3 and t.uses == 0 for t in tr.values())


@pytest.mark.parametrize("power", [TB, BB])
def test_boost_first_ready_on_tick_901(gd, power):
    m = new_match(gd)
    run(m, 880)
    assert _first_accepted(m, 0, ActivatePower(power), 950) == O.tracker_ready_tick(30.0) == 901


def test_boost_first_ready_game_confirmed(gd):
    """[sim-a-powers] G2 closed by trace 7 (mine): ready after 901 tracker updates (frame 901), the earliest use in
    tick index 901 (tests/trace_real/test_boost_ready_tick_mine.py)."""
    m = new_match(gd)
    run(m, 880)
    assert_confirmed("ES#13", _first_accepted(m, 0, ActivatePower(TB), 950))


def test_boost_cooldown_is_raw_30s(gd):
    """PowerCooldownMultiplier is never read (ES §9.1): the next use is 30 s after the previous one."""
    m = scenario_match(gd, power_elapsed=READY)
    u = _first_accepted(m, 0, ActivatePower(TB), m.tick + 5)
    run(m, O.ticks_until(30.0) - 30)
    assert _first_accepted(m, 0, ActivatePower(TB), u + O.ticks_until(30.0) + 5) == u + O.ticks_until(30.0)


def test_power_cooldown_multiplier_unused(gd):
    from bloonsim.match.powers import cooldown_of

    m = scenario_match(gd)
    assert gd.rules.power_cooldown_multiplier == pytest.approx(0.5555555556)
    assert cooldown_of(m.state, gd, 0, TB) == 30.0 and cooldown_of(m.state, gd, 0, BB) == 30.0


def test_rhs_ready_on_tick_0_and_three_uses(gd):
    m = new_match(gd)
    res = [submit_and_step(m, 0, ActivatePower(RHS, x=208.0, y=20.0)) for _ in range(4)]
    assert [r.accepted for r in res] == [True, True, True, False]
    assert res[0].tick == 0
    assert res[3].reason is RejectReason.POWER_NO_USES


def test_both_boosts_same_tick(gd):
    """PowerGlobalCooldown 0 in Boosts Only: Tower Boost and Bloon Boost activate on the same tick."""
    m = scenario_match(gd, power_elapsed=READY)
    tick = m.tick
    m.submit(0, [ActivatePower(TB), ActivatePower(BB)])
    m.step()
    rs = [r for r in m.state.action_results if r.tick == tick and r.player == 0]
    assert [r.accepted for r in rs] == [True, True]


# ---------------------------------------------------------------------------------------------------------------
# Tower Boost (ES §9.2)
# ---------------------------------------------------------------------------------------------------------------


def test_tower_boost_dart_interval_33(gd):
    m, side, (dart,) = _dart_vs_zomg(gd)
    log = ShotLog(side, dart.id)
    run(m, 200, log)  # unboosted shots
    assert set(diffs(log.ticks)) == {58}
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    log.ticks.clear()
    run(m, 300, log)
    assert set(diffs(log.ticks)) == {33}


def test_tower_boost_shortens_running_cooldown(gd):
    m, side, (dart,) = _dart_vs_zomg(gd)
    start = m.tick
    log = ShotLog(side, dart.id)
    run(m, 12 + 20 + 1, log)  # first shot at +12, then 20 ticks of cooldown
    boost_at = m.tick
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    log(boost_at)
    run(m, 120, log)
    ref = O.ref_fire_ticks(boost_at - start + 121, lambda t: O.boosted(0.75) if t >= boost_at - start else 0.75,
                           lambda t: O.boosted(0.2) if t >= boost_at - start else 0.2)
    assert [t - start for t in log.ticks] == ref


def _boosted_ticks(m, tower, n):
    count = 0
    for _ in range(n):
        m.step()
        if tower.modifiers:
            count += 1
    return count


def test_tower_boost_lasts_12s(gd):
    m, side, (dart,) = _dart_vs_zomg(gd)
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    n = 1 + _boosted_ticks(m, dart, 800)
    assert n in (O.ticks_until(12.0) - 1, O.ticks_until(12.0))


def test_tower_boost_boosts_exactly_720_tower_phases(gd):
    """[sim-a-powers] G3 closed by trace 7 (mine, frames 10817-11537): the modifier task is updated 721 times
    (activation tick included) and removed in its 721st update, in TASKS before TOWERS, so 720 TOWERS phases are
    boosted (the activation tick's included) (tests/trace_real/test_tower_boost_window_mine.py)."""
    m, side, (dart,) = _dart_vs_zomg(gd)
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    n = 1 + _boosted_ticks(m, dart, 800)
    assert n == O.ticks_until(12.0) - 1 == 720
    assert_confirmed("ES#12", n)


def test_tower_placed_during_boost_is_not_boosted(gd):
    from bloonsim.engine.towers import create_tower

    m, side, (dart,) = _dart_vs_zomg(gd)
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    x, y = _xy(gd, D_TOWER + 10)
    new = create_tower(side, gd, step_ctx(m, 0), "DartMonkey", x, y, owner=0, price_paid=200.0)
    log = ShotLog(side, new.id)
    run(m, 300, log)
    assert not new.modifiers
    assert set(diffs(log.ticks)) == {58}


def test_projectile_keeps_fire_time_snapshot(gd):
    m, side, (dart,) = _dart_vs_zomg(gd)
    log = ShotLog(side, dart.id)
    run(m, 13, log)
    assert len(log.ticks) == 1
    p = [q for q in projectiles(side, dart.id) if q.alive][0]
    snap = p.modifier_snapshot
    assert submit_and_step(m, 0, ActivatePower(TB)).accepted
    assert p.modifier_snapshot == snap and dart.modifiers


# ---------------------------------------------------------------------------------------------------------------
# Bloon Boost (ES §9.3)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("latency,delays", [(0.0, (1,)), (0.25, (15, 16))])
def test_bloon_boost_arrives_one_latency_later(gd, latency, delays):
    m = scenario_match(gd, power_elapsed=READY, unknowns=UnknownsConfig(network_latency_s=latency))
    r = submit_and_step(m, 0, ActivatePower(BB))
    assert r.accepted
    assert m.state.sides[0].spawn_modifiers == []  # never on the caster's own field
    for _ in range(30):
        if m.state.sides[1].spawn_modifiers:
            break
        m.step()
    arrived = m.tick - 1
    assert arrived - r.tick in delays
    sm = m.state.sides[1].spawn_modifiers[0]
    assert sm.speed_multiplier == pytest.approx(1.2) and sm.affects == 4


def _boost_status(side, bid):
    return side.bloons.statuses.get(bid, {}).get(STATUS_FLAGS["BloonSpeedBoost"])


def test_bloon_boost_status_only_for_sends_spawning_in_window(gd):
    from bloonsim.engine.spawning import enqueue_sent_wave

    m = scenario_match(gd, power_elapsed=READY, round=20, natural_waves="from_round")
    recv = m.state.sides[1]
    # both sends are bought *before* the cast; the reds spawn before it, the MOAB (first bloon 2 x 5 s after it
    # becomes head) spawns inside the 12 s window
    for s in ("RedGroup1", "MOABSpaced1"):
        assert enqueue_sent_wave(recv, gd, step_ctx(m, 1), s, camo=False, regrow=False, sender=0)
    run(m, 80)
    early = [i for i in bloon_ids(recv) if bool(recv.bloons.sent[row_of(recv, i)])]
    assert len(early) == 8
    assert submit_and_step(m, 0, ActivatePower(BB)).accepted
    run(m, 1)
    arrived = m.tick
    assert recv.spawn_modifiers
    moab = None
    for _ in range(721):
        m.step()
        new = [i for i in bloon_ids(recv) if bool(recv.bloons.sent[row_of(recv, i)]) and i not in early]
        if new:
            moab = new[0]
            break
    assert moab is not None and m.tick - arrived < 721
    st = _boost_status(recv, moab)
    assert st is not None and st.speed_scale == pytest.approx(1.2)
    natural = [i for i in bloon_ids(recv) if bool(recv.bloons.natural[row_of(recv, i)])]
    assert natural and all(_boost_status(recv, i) is None for i in natural)  # PlayerSent only
    assert all(_boost_status(recv, i) is None for i in early if row_of(recv, i) is not None)  # already on track


def test_bloon_boost_duration_is_window_remaining(gd):
    """A sent bloon spawning 10 s into the window gets x1.2 for only the remaining ~2 s."""
    from bloonsim.engine.spawning import enqueue_sent_wave

    m = scenario_match(gd, power_elapsed=READY)
    recv = m.state.sides[1]
    assert submit_and_step(m, 0, ActivatePower(BB)).accepted
    run(m, 1)
    arrived = m.tick
    run(m, 600 - O.sent_wave_offsets(8, 0.1)[0])
    assert enqueue_sent_wave(recv, gd, step_ctx(m, 1), "RedGroup1", camo=False, regrow=False, sender=0)
    for _ in range(20):
        m.step()
        ids = [i for i in bloon_ids(recv) if bool(recv.bloons.sent[row_of(recv, i)])]
        if ids:
            break
    spawned_at = m.tick
    st = _boost_status(recv, ids[0])
    assert st is not None
    assert st.remaining == pytest.approx(12.0 - (spawned_at - arrived) / 60.0, abs=3 / 60)
    assert 1.8 < st.remaining < 2.2


# ---------------------------------------------------------------------------------------------------------------
# Red Hot Spikes (ES §9.4)
# ---------------------------------------------------------------------------------------------------------------


def _path_point(gd, d0):
    mask = gd.map("park").sides["left"].mask
    for d in range(int(d0), int(d0) + 200, 2):
        x, y = _xy(gd, float(d))
        if 0 <= x < 240 and 0 <= y < 320 and mask.at(int(x), int(y)) & 2:
            return float(d), (x, y)
    raise AssertionError("no path pixel")


def test_rhs_only_on_path_pixels(gd):
    from bloonsim.data.mask import mask_allows
    from bloonsim.engine.placement import footprint_of

    m = new_match(gd)
    mask = gd.map("park").sides["left"].mask
    land = next((float(x), float(y)) for y in range(30, 300, 3) for x in range(30, 210, 3)
                if mask_allows(mask, footprint_of(gd, "DartMonkey"), float(x), float(y)))
    r = submit_and_step(m, 0, ActivatePower(RHS, x=land[0], y=land[1]))
    assert not r.accepted and r.reason is RejectReason.POWER_INVALID_TARGET
    assert submit_and_step(m, 0, ActivatePower(RHS, x=208.0, y=20.0)).accepted


def _rhs_scenario(gd, bloons, d0=450.0):
    d, (x, y) = _path_point(gd, d0)
    m = scenario_match(gd, bloons=(tuple(bloons(d)), ()))
    assert submit_and_step(m, 0, ActivatePower(RHS, x=x, y=y)).accepted
    side = m.state.sides[0]
    piles = [p for p in projectiles(side) if p.alive]
    # Pierce 20; a bloon already on the pile is hit in the activation tick (actions apply before the task phase)
    assert len(piles) == 1 and piles[0].pierce_left <= 20
    return m, side, piles[0], d


def test_rhs_pile_has_pierce_20(gd):
    m, side, pile, d = _rhs_scenario(gd, lambda d: [])
    assert pile.pierce_left == 20


def test_rhs_25_reds_20_pop_5_pass(gd):
    from bloonsim.match.scenario import BloonSpec

    # reds spaced 15 apart behind a pile at ~700: all of them reach the end before the next round's
    # natural bloons can leak (only red leaks are counted)
    m, side, pile, d = _rhs_scenario(gd, lambda d: [BloonSpec("Red", 0, d - 40.0 - 15.0 * i) for i in range(25)],
                                     d0=700.0)
    lives0 = m.state.players[0].lives
    run(m, 975)  # was 650 (last red leaks at 945, first natural at 1006): BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3)
    assert lives0 - m.state.players[0].lives == 5
    assert not pile.alive or pile.pierce_left == 0


def test_rhs_continual_ceramic_consumes_pierce_every_tick(gd):
    from bloonsim.match.scenario import BloonSpec

    from ._support import make_status

    m, side, pile, d = _rhs_scenario(gd, lambda d: [BloonSpec("Ceramic", 0, d, health=1e6)])
    bid = bloon_ids(side)[0]
    side.bloons.statuses[bid] = {STATUS_FLAGS["Stun"]: make_status("Stun")}
    seen = [pile.pierce_left]
    for _ in range(8):
        m.step()
        seen.append(pile.pierce_left)
    assert diffs(seen) == [-1] * 8


def test_rhs_pile_survives_round_change(gd):
    m, side, pile, d = _rhs_scenario(gd, lambda d: [])
    cur = m.state.round.current
    for _ in range(600):
        m.step()
        if m.state.round.current != cur:
            break
    assert m.state.round.current == cur + 1
    assert pile.alive and pile.pierce_left == 20 and pile in side.tasks.values()


@pending("ES#30", "knob:track_power_seed", "knob:track_power_limited_amount_cap",
         reason="RHS persistence, spread seed and LimitedAmount checked in-game")
def test_rhs_game_confirmed(gd):
    m, side, pile, d = _rhs_scenario(gd, lambda d: [])
    assert_confirmed("ES#30", (pile.x, pile.y))
