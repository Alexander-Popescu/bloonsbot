"""Power trackers and activation (ES §9.1; WORK_BREAKDOWN WS4 "Power trackers").  [WS4]"""

from __future__ import annotations

import pytest

from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower, RejectReason
from bloonsim.match.events import EventKind
from ws4_helpers import FakeGD, ctx_for, make_state, patch_mask_allows, ticks_until

pytestmark = pytest.mark.needs_game_data

BOOSTS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


def _run_profile(ms, gd, slot, n):  # noqa: ANN001
    for _ in range(n):
        mp.process_profile(ms, gd, ctx_for(ms, gd, slot=slot))


def _first_ready_tick(ms, gd, power, slot=0):  # noqa: ANN001
    """Tick index (0 = first tick of the match) at whose PROFILE phase the tracker becomes ready, i.e. the first
    tick at whose APPLY_ACTIONS (next tick) it can be used is this + 1."""
    for k in range(5000):
        if mp.is_ready(ms, gd, slot, power):
            return k
        mp.process_profile(ms, gd, ctx_for(ms, gd, tick=k, slot=slot))
    raise AssertionError("never ready")


@pytest.mark.conformance
def test_loadout_is_forced_boosts_only(fgd):
    from bloonsim.match.config import Loadout

    assert mp.effective_powers(fgd, Loadout(("DartMonkey",), ("EconomyPower_EcoBoost",))) == BOOSTS


@pytest.mark.conformance
def test_trackers_from_data(fgd):
    tr = {t.power: t for t in mp.init_trackers(fgd, BOOSTS)}
    assert [tr[p].max_uses for p in BOOSTS] == [3, 3, 3]
    assert tr["TowerPower_Boost"].elapsed == 15.0 and tr["BloonPower_Boost"].elapsed == 15.0
    assert tr["TrackPower_RedHotSpikes"].elapsed == 0.0
    ms = make_state(fgd)
    assert mp.cooldown_of(ms, fgd, 0, "TowerPower_Boost") == 30.0
    assert mp.cooldown_of(ms, fgd, 0, "BloonPower_Boost") == 30.0
    assert mp.cooldown_of(ms, fgd, 0, "TrackPower_RedHotSpikes") == 0.0


@pytest.mark.conformance
def test_rhs_ready_on_tick_0(fgd):
    ms = make_state(fgd)
    assert mp.is_ready(ms, fgd, 0, "TrackPower_RedHotSpikes")


@pytest.mark.conformance
def test_boosts_first_ready_on_tick_901(fgd):
    ms = make_state(fgd)
    assert not mp.is_ready(ms, fgd, 0, "TowerPower_Boost")
    # 901 PROFILE updates (ticks 0..900) bring 15.0 to >= 30.0 with float32 accumulation.
    assert _first_ready_tick(ms, fgd, "TowerPower_Boost") == 901 == ticks_until(30.0, 15.0)
    ms2 = make_state(fgd)
    assert _first_ready_tick(ms2, fgd, "BloonPower_Boost", slot=1) == 901


@pytest.mark.pending
@pytest.mark.xfail(strict=True, reason="ES expects ~900 (lldb #13, ES UNKNOWN 12); float32 model gives 901")
def test_boosts_first_ready_on_tick_900_es_expectation(fgd):
    ms = make_state(fgd)
    assert _first_ready_tick(ms, fgd, "TowerPower_Boost") == 900


@pytest.mark.conformance
def test_cooldown_after_use_is_raw_30s(fgd, fakes):
    gd = FakeGD(fgd.root)  # PowerCooldownMultiplier 0.5556 in Default.mode must be ignored
    assert abs(gd.rules.power_cooldown_multiplier - 0.5555555556) < 1e-9
    ms = make_state(gd)
    _run_profile(ms, gd, 0, 901)
    r = mp.activate_power(ms, gd, ctx_for(ms, gd, tick=901), 0, ActivatePower("TowerPower_Boost"), 1)
    assert r.accepted
    t = mp.tracker(ms, 0, "TowerPower_Boost")
    assert t.uses == 1 and t.elapsed == 0.0
    n = 0
    while not mp.is_ready(ms, gd, 0, "TowerPower_Boost"):
        mp.process_profile(ms, gd, ctx_for(ms, gd, slot=0))
        n += 1
    assert n == ticks_until(30.0) and abs(n / 60 - 30.0) < 0.05


def test_fourth_use_rejected_no_uses(fgd, fakes):
    patch_mask_allows(fakes)
    ms = make_state(fgd)
    import bloonsim.engine.tasks as tasks

    fired = []
    fakes.setitem(tasks.HANDLERS, "Projectile", lambda task, tctx: fired.append(task))
    for k in range(3):
        r = mp.activate_power(ms, fgd, ctx_for(ms, fgd, tick=k), 0, ActivatePower("TrackPower_RedHotSpikes", 208, 20),
                              k)
        assert r.accepted, r
    r = mp.activate_power(ms, fgd, ctx_for(ms, fgd, tick=3), 0, ActivatePower("TrackPower_RedHotSpikes", 208, 20), 3)
    assert not r.accepted and r.reason is RejectReason.POWER_NO_USES
    assert len(fired) == 3


def test_tower_and_bloon_boost_same_tick(fgd, fakes):
    ms = make_state(fgd)
    _run_profile(ms, fgd, 0, 901)
    ctx = ctx_for(ms, fgd, tick=901, slot=None)
    r1 = mp.activate_power(ms, fgd, ctx, 0, ActivatePower("TowerPower_Boost"), 1)
    r2 = mp.activate_power(ms, fgd, ctx, 0, ActivatePower("BloonPower_Boost"), 2)
    assert r1.accepted and r2.accepted
    assert ms.players[0].global_power_lock == 0.0
    acts = [e for e in ms.events.events if e.kind is EventKind.POWER_ACTIVATED]
    assert [e.data["power"] for e in acts] == ["TowerPower_Boost", "BloonPower_Boost"]
    assert [e.side for e in acts] == [0, 1]


def test_rejections(fgd, fakes):
    ms = make_state(fgd)
    ctx = ctx_for(ms, fgd)
    r = mp.activate_power(ms, fgd, ctx, 0, ActivatePower("TowerPower_Boost"), 1)
    assert r.reason is RejectReason.POWER_NOT_READY
    r = mp.activate_power(ms, fgd, ctx, 0, ActivatePower("EconomyPower_EcoBoost"), 2)
    assert r.reason is RejectReason.NOT_IN_LOADOUT
    patch_mask_allows(fakes)
    r = mp.activate_power(ms, fgd, ctx, 0, ActivatePower("TrackPower_RedHotSpikes"), 3)
    assert r.reason is RejectReason.POWER_INVALID_TARGET  # no position
    # a global cooldown (Default.mode 4.0 s, not Boosts Only) locks every power after a use
    gd4 = FakeGD(fgd.root, power_global_cooldown=4.0)
    ms4 = make_state(gd4)
    _run_profile(ms4, gd4, 0, 901)
    assert mp.activate_power(ms4, gd4, ctx_for(ms4, gd4), 0, ActivatePower("TowerPower_Boost"), 1).accepted
    r = mp.activate_power(ms4, gd4, ctx_for(ms4, gd4), 0, ActivatePower("BloonPower_Boost"), 2)
    assert r.reason is RejectReason.POWER_LOCKED
    _run_profile(ms4, gd4, 0, ticks_until(4.0))
    assert mp.activate_power(ms4, gd4, ctx_for(ms4, gd4), 0, ActivatePower("BloonPower_Boost"), 3).accepted


def test_profile_advances_clock_and_trackers_per_slot(fgd):
    ms = make_state(fgd)
    _run_profile(ms, fgd, 1, 10)
    assert ms.players[0].powers[0].elapsed == 15.0
    assert ms.players[1].powers[0].elapsed > 15.0
    from bloonsim.constants import DT

    assert abs(ms.players[1].game_time - 10 * DT) < 1e-12  # float64 clock, float32 dt


def test_round_start_hook_is_noop(fgd):
    ms = make_state(fgd)
    assert mp.on_round_start(ms, fgd, ctx_for(ms, fgd)) is None
