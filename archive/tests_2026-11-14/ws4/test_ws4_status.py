"""Bloon statuses (ES §3.1, §3.5, §5.7).  [WS4]"""

from __future__ import annotations

import pytest

from bloonsim.constants import DAMAGE_TYPE_FLAGS, DT, STATUS_FLAGS
from bloonsim.data.towers import TaskSpec
from bloonsim.engine import status
from bloonsim.f32 import f32
from bloonsim.match.events import EventKind
from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig
from ws4_helpers import ctx_for, make_state, patch_damage, put_bloons, ticks_until

pytestmark = pytest.mark.needs_game_data

GLUE, ICE, STUN = STATUS_FLAGS["Glue"], STATUS_FLAGS["Ice"], STATUS_FLAGS["Stun"]


def _glue(fgd, **over):  # noqa: ANN001
    """The Glue Gunner 0/0 glue status (WeaponDefinitions/GlueGunner/GlueGunner.weapon)."""
    t = fgd.weapon("GlueGunner", "GlueGunner.weapon").tasks[0].children[0]
    assert t.type == "StatusEffect" and t.params["Status"] == "Glue"
    return TaskSpec(type=t.type, params={**t.params, **over})


def _ice(fgd):  # noqa: ANN001
    t = fgd.weapon("IceTower", "IceTower.weapon").tasks[0].children[1]
    assert t.params["Status"] == "Ice"
    return t


def _st(name, **p):  # noqa: ANN001
    return TaskSpec(type="StatusEffect", params={"Status": name, **p})


def _apply(ms, fgd, row, task, slot=0):  # noqa: ANN001
    return status.apply_status(ms.sides[slot], fgd, ctx_for(ms, fgd, slot=slot), row, task, source_tower=None,
                               source_player=1 - slot)


@pytest.mark.conformance
@pytest.mark.parametrize("bloon", ["MOAB", "BFB", "ZOMG"])
def test_moab_class_ignore_glue_and_stun(fgd, bloon):
    ms = make_state(fgd)
    put_bloons(ms.sides[0], fgd, [(1, bloon)])
    assert not _apply(ms, fgd, 0, _glue(fgd))
    assert not _apply(ms, fgd, 0, _st("Stun", Duration=1.0))
    assert 1 not in ms.sides[0].bloons.statuses


@pytest.mark.conformance
@pytest.mark.parametrize("bloon,immune", [("White", True), ("Zebra", True), ("Red", False), ("Black", False)])
def test_white_zebra_ignore_ice(fgd, bloon, immune):
    ms = make_state(fgd, unknowns=UnknownsConfig(diminishing_returns="ignore"))
    put_bloons(ms.sides[0], fgd, [(1, bloon)])
    assert _apply(ms, fgd, 0, _ice(fgd)) is (not immune)


def test_glue_reapply_discarded_without_override(fgd):
    ms = make_state(fgd)
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Red")])
    assert _apply(ms, fgd, 0, _glue(fgd))
    for _ in range(60):
        status.tick_statuses(side, fgd, ctx_for(ms, fgd), 0)
    left = side.bloons.statuses[1][GLUE].remaining
    assert not _apply(ms, fgd, 0, _glue(fgd))
    assert side.bloons.statuses[1][GLUE].remaining == left
    # with AllowTimeRemainingOverride the remaining time is reset, and may shorten
    assert _apply(ms, fgd, 0, _glue(fgd, AllowTimeRemainingOverride=True, Duration=2.0))
    assert side.bloons.statuses[1][GLUE].remaining == 2.0


def test_ice_stops_freeze_adds_piercing_and_speeds_multiply(fgd):
    ms = make_state(fgd, unknowns=UnknownsConfig(diminishing_returns="ignore"))
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Red")])
    ctx = ctx_for(ms, fgd)
    assert _apply(ms, fgd, 0, _glue(fgd))
    assert _apply(ms, fgd, 0, _st("Slow", Duration=5.0, SpeedScale=0.75))
    tick = status.tick_statuses(side, fgd, ctx, 0)
    assert tick.speed_scales == (f32(0.5), f32(0.75)) and not tick.stop  # ascending bit: Glue 0x2, Slow 0x4000
    assert tick.scale_speed(f32(73.5)) == f32(f32(f32(73.5) * f32(0.5)) * f32(0.75))
    assert _apply(ms, fgd, 0, _ice(fgd))
    tick = status.tick_statuses(side, fgd, ctx, 0)
    assert tick.stop and tick.extra_immunity == DAMAGE_TYPE_FLAGS["Piercing"]
    assert status.extra_immunity(side, 1) == DAMAGE_TYPE_FLAGS["Piercing"] and status.is_frozen(side, 1)
    n = 1
    while ICE in side.bloons.statuses[1]:
        tick = status.tick_statuses(side, fgd, ctx, 0)
        n += 1
    assert n == ticks_until(1.43)
    assert not tick.stop and tick.extra_immunity == 0  # removed after contributing; the bloon moves this tick


def test_stun_stops_movement(fgd):
    ms = make_state(fgd)
    put_bloons(ms.sides[0], fgd, [(1, "Red")])
    assert _apply(ms, fgd, 0, _st("Stun", Duration=1.0))
    assert status.tick_statuses(ms.sides[0], fgd, ctx_for(ms, fgd), 0).stop


def test_regrow_rate(fgd):
    ms = make_state(fgd, unknowns=UnknownsConfig(diminishing_returns="ignore"))
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Red"), (2, "Red")])
    assert status.regrow_rate(side, 0) == 1.0
    _apply(ms, fgd, 0, _glue(fgd))
    assert status.regrow_rate(side, 0) == 0.5
    _apply(ms, fgd, 0, _ice(fgd))
    assert status.regrow_rate(side, 0) == 0.0
    _apply(ms, fgd, 1, _st("Camo"))
    assert status.regrow_rate(side, 1) == 1.0


def test_dot_ticks_with_carry_and_napalm_threshold(fgd, monkeypatch):
    log = patch_damage(monkeypatch)
    ms = make_state(fgd)
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Ceramic"), (2, "Ceramic")])
    ctx = ctx_for(ms, fgd)
    assert _apply(ms, fgd, 0, _glue(fgd, DamageRate=0.1, Duration=11.0))
    assert _apply(ms, fgd, 1, _st("Napalm", Duration=11.0, DamageRate=0.1))
    hits = {1: [], 2: []}
    for k in range(60):
        before = len(log)
        status.tick_statuses(side, fgd, ctx, 0)
        status.tick_statuses(side, fgd, ctx, 1)
        for bid, amount, dtype in log[before:]:
            assert amount == 1 and dtype == ""
            hits[bid].append(k)
    t, glue_ticks = 0.0, []
    for k in range(60):  # float32 reference of the carried timer
        t = f32(t + DT)
        if t >= f32(0.1):
            t = f32(t - f32(0.1))
            glue_ticks.append(k)
    assert hits[1] == glue_ticks
    assert len(hits[2]) >= len(hits[1]) and hits[2][0] <= hits[1][0]  # threshold rate - 0.0001


@pytest.mark.conformance
def test_cripple_moab_on_zomg_lasts_x035(fgd):
    ms = make_state(fgd)
    put_bloons(ms.sides[0], fgd, [(1, "ZOMG"), (2, "MOAB")])
    assert _apply(ms, fgd, 0, _st("CrippleMOAB", Duration=10.0))
    assert _apply(ms, fgd, 1, _st("CrippleMOAB", Duration=10.0))
    cr = STATUS_FLAGS["CrippleMOAB"]
    assert ms.sides[0].bloons.statuses[1][cr].remaining == f32(f32(10.0) * f32(0.35))
    assert ms.sides[0].bloons.statuses[2][cr].remaining == 10.0


def test_on_pop_layers_and_child_immunity(fgd, fakes):
    ms = make_state(fgd)
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Ceramic"), (2, "Rainbow"), (3, "Rainbow"), (4, "BFB"), (5, "MOAB")])
    _apply(ms, fgd, 0, _glue(fgd))  # NumPersists 1: does not survive the pop
    _apply(ms, fgd, 0, _st("Slow", Duration=5.0, SpeedScale=0.5, NumPersists=-1))
    status.on_pop(side, 1, [2, 3], gd=fgd)
    for cid in (2, 3):
        assert set(side.bloons.statuses[cid]) == {STATUS_FLAGS["Slow"]}
    # Slow on a BFB (StrongGlue-like effects aside) is not copied to MOAB children (MOAB StatusImmunity has Slow)
    side.bloons.statuses[4] = {STATUS_FLAGS["Slow"]: status.StatusInstance(bit=STATUS_FLAGS["Slow"], remaining=5.0,
                                                                            layers_left=-1, speed_scale=0.5)}
    status.on_pop(side, 4, [5], gd=fgd)
    assert 5 not in side.bloons.statuses
    status.on_pop(side, 99, [])  # no statuses: no-op


def test_multilayer_overkill_recorded_only_after_damage(fgd):
    ms = make_state(fgd)
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Ceramic"), (2, "Ceramic")], health=[-3.0, 5.0])
    assert _apply(ms, fgd, 0, _st("MultiLayerDamage", Duration=0))
    assert side.bloons.overflow[1] == 3.0 and status.overkill_mode(side, 1) == "MultiLayerDamage"
    assert not _apply(ms, fgd, 1, _st("MultiLayerDamage", Duration=0))
    assert 2 not in side.bloons.overflow


def test_multilayer_one_effect_per_type(fgd):
    """[verify1] CBloon::AddStatusEffect @0x100172b26 keeps one effect per type (real trace tick 6782): an expired
    MultiLayerDamage from a hit that left the bloon alive blocks a second one, so the pop carries no overflow; with
    AllowTimeRemainingOverride the existing effect is re-armed and carries."""
    ms = make_state(fgd)
    side = ms.sides[0]
    put_bloons(side, fgd, [(1, "Ceramic"), (2, "Ceramic")], health=[5.0, 5.0])
    for row in (0, 1):
        assert not _apply(ms, fgd, row, _st("MultiLayerDamage", Duration=0))  # alive: expired at once
    side.bloons.health[0] = -3.0
    side.bloons.health[1] = -3.0
    assert not _apply(ms, fgd, 0, _st("MultiLayerDamage", Duration=0))
    assert 1 not in side.bloons.overflow
    assert not _apply(ms, fgd, 1, _st("MultiLayerDamage", Duration=0, AllowTimeRemainingOverride=True))
    assert side.bloons.overflow[2] == 3.0


def test_unknown_status_reports_unimplemented(fgd):
    ms = make_state(fgd)
    put_bloons(ms.sides[0], fgd, [(1, "Red")])
    assert not _apply(ms, fgd, 0, _st("StrongGlue", Duration=1.0))  # name not in the status enum
    assert not _apply(ms, fgd, 0, _st("", Duration=1.0))  # upgrade placeholder
    ev = [e.data["what"] for e in ms.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert ev == ["status:StrongGlue"]


def test_diminishing_returns_is_confirmed(fgd):
    """[WS9] Diminishing returns are CONFIRMED (ES §5.9): no UNKNOWN report, also in strict mode."""
    ms = make_state(fgd)
    put_bloons(ms.sides[0], fgd, [(1, "Red")])
    assert _apply(ms, fgd, 0, _ice(fgd))
    assert [e.data["knob"] for e in ms.events.events if e.kind is EventKind.UNKNOWN_FALLBACK] == []
    strict = make_state(fgd, unknowns=UnknownsConfig(strict=True))
    put_bloons(strict.sides[0], fgd, [(1, "Red")])
    assert _apply(strict, fgd, 0, _ice(fgd))
    assert UnknownBehaviourError  # still imported by the module
