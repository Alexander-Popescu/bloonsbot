"""Red Hot Spikes placement and activation (ES §9.4).  [WS4]

The pile's collision (Continual, 1 pierce per bloon per tick) is WS3's projectile code; those end-to-end checks are
in test_ws4_integration.py and skip until WS2/WS3 land."""

from __future__ import annotations

import pytest

import bloonsim.engine.tasks as tasks
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower, RejectReason
from bloonsim.match.events import EventKind
from bloonsim.rng import MinStdRand, minstd_next
from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig
from ws4_helpers import ctx_for, make_state, patch_mask_allows

pytestmark = pytest.mark.needs_game_data

RHS = "TrackPower_RedHotSpikes"


def _capture(monkeypatch):  # noqa: ANN001
    fired = []
    monkeypatch.setitem(tasks.HANDLERS, "Projectile", lambda task, tctx: fired.append((task, tctx)))
    return fired


@pytest.mark.conformance
def test_accepted_only_on_path(fgd, fakes):
    patch_mask_allows(fakes)
    fired = _capture(fakes)
    ms = make_state(fgd)
    ok = mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208, 20), 1)
    assert ok.accepted
    bad = mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 120, 160), 2)  # grass
    assert not bad.accepted and bad.reason is RejectReason.POWER_INVALID_TARGET
    assert mp.tracker(ms, 0, RHS).uses == 1 and len(fired) == 1
    mask = fgd.map("park").sides["left"].mask
    assert mask.at(208, 20) & 2 and not any(mask.at(120 + dx, 160 + dy) & 2 for dx in range(-8, 9)
                                            for dy in range(-8, 9))


@pytest.mark.conformance
def test_activation_fires_continual_20_pierce_pile(fgd, fakes):
    patch_mask_allows(fakes)
    fired = _capture(fakes)
    ms = make_state(fgd)
    r = mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208, 20), 1)
    assert r.accepted
    ((task, tctx),) = fired
    assert task.params["NumPersists"] == 20 and task.params["CollisionType"] == "Continual"
    assert task.params["RemoveOnRoundEnd"] is False and task.params["SpreadAngle"] == 180
    assert task.children[0].type == "Damage" and task.children[0].params["DamageType"] == "Plasma"
    assert tctx.side is ms.sides[0] and tctx.origin == (208.0, 20.0) and tctx.target_point == (208.0, 20.0)
    assert tctx.tower.kind == "power" and tctx.tower.id not in ms.sides[0].towers  # FireWeaponAndDestroy
    assert tctx.tower.rng_state == minstd_next(1)  # [RE-ECO] seed 0 CONFIRMED (0x1004664a5): one step from 1
    assert [e.data["knob"] for e in ms.events.events if e.kind is EventKind.UNKNOWN_FALLBACK] == []
    act = [e for e in ms.events.events if e.kind is EventKind.POWER_ACTIVATED]
    assert act[0].data["x"] == 208 and act[0].side == 0


def test_seed_knob_and_strict(fgd, fakes):
    patch_mask_allows(fakes)
    fired = _capture(fakes)
    ms = make_state(fgd, unknowns=UnknownsConfig(track_power_seed=12345))
    assert mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208, 20), 1).accepted
    # [RE-ECO] FirePowerTasks' tower-factory path (PlacementMode Tower) keeps the ctor state 1 for a non-zero seed
    # (0x10012b7a0); only CreatePowerTowerInstance normalises it (was MinStdRand.seeded(12345).state).
    assert fired[0][1].tower.rng_state == 1
    assert MinStdRand.seeded(12345).state == 12345
    strict = make_state(fgd, unknowns=UnknownsConfig(strict=True, track_power_seed=None))
    with pytest.raises(UnknownBehaviourError):
        mp.activate_power(strict, fgd, ctx_for(strict, fgd), 0, ActivatePower(RHS, 208, 20), 1)


def test_limited_amount_knob(fgd, fakes):
    from types import SimpleNamespace

    patch_mask_allows(fakes)
    ms = make_state(fgd, unknowns=UnknownsConfig(track_power_limited_amount_cap=1))
    side = ms.sides[0]

    def proj(task, tctx):  # noqa: ANN001
        side.tasks[900 + len(side.tasks)] = SimpleNamespace(id=900, kind="projectile", alive=True,
                                                            owner_tower=tctx.tower.id)

    fakes.setitem(tasks.HANDLERS, "Projectile", proj)
    assert mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208, 20), 1).accepted
    r = mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208, 20), 2)
    assert r.reason is RejectReason.POWER_INVALID_TARGET


def test_point_placement_knob(fgd, fakes):
    patch_mask_allows(fakes)
    _capture(fakes)
    ms = make_state(fgd, unknowns=UnknownsConfig(track_power_uses_placement_radius=False))
    mask = fgd.map("park").sides["left"].mask
    assert mask.at(208, 20) & 2
    assert mp.activate_power(ms, fgd, ctx_for(ms, fgd), 0, ActivatePower(RHS, 208.5, 20.5), 1).accepted
