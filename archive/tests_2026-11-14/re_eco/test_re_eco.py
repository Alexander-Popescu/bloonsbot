"""[RE-ECO] Economy, collectables, powers and RNG behaviours settled from the 6.24 binary (ES §6.4, §6.4b, §9).

Every expectation here is a CONFIRMED binary rule; the addresses are in ``bloonsim/unknowns.py`` and ES."""

from __future__ import annotations

import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance._support import only_tower, scenario_match, step_ctx  # noqa: E402

from bloonsim.engine import collectables as col  # noqa: E402
from bloonsim.engine import weapons as W  # noqa: E402
from bloonsim.engine.tasks import TaskContext, run_task  # noqa: E402
from bloonsim.engine.towers import TowerState, WeaponPhase, WeaponState  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402
from bloonsim.match import powers as mp  # noqa: E402
from bloonsim.match.events import EventKind  # noqa: E402
from bloonsim.match.scenario import TowerSpec  # noqa: E402
from bloonsim.rng import minstd_next  # noqa: E402
from bloonsim.unknowns import UnknownsConfig  # noqa: E402

pytestmark = pytest.mark.needs_game_data


def _farm(gd, seq=(), round=1):  # noqa: ANN001, A002
    m = scenario_match(gd, round=round, towers=((TowerSpec("BananaFarm", 120.0, 160.0, upgrade_seq=tuple(seq)),), ()),
                       loadout=("BananaFarm", "DartMonkey", "MonkeyVillage"))
    return m, m.state.sides[0], only_tower(m.state.sides[0], "BananaFarm")


def _until_round(m, r, max_ticks=5000):  # noqa: ANN001
    for _ in range(max_ticks):
        if m.state.round.current >= r:
            return m.tick
        m.step()
    raise AssertionError(f"round {r} did not start")


# ---------------------------------------------------------------------------------------------------------------
# Bank: CWeapon::HandleEvent(CRoundStartedEvent) @0x10036c9b4
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("balance,after", [(4545, 4999), (4546, 5000), (4999, 5000), (1000, 1100), (3333, 3666)])
def test_interest_is_float32_trunc_then_capped(gd, balance, after):
    m, side, farm = _farm(gd, seq=(1, 1, 1))
    farm.bank = col.BankState(balance=float(balance))
    col.apply_bank_interest(side, gd, step_ctx(m), farm)
    assert farm.bank.balance == after
    assert after == min(math.trunc(float(np.float32(np.float32(balance) * np.float32(1.1)))), 5000)


def test_bank_interest_and_income_only_at_round_starts(gd):
    """Interest and the FiresOnRoundEnd IncomeChange (+30) happen on round-start ticks only, never at completion."""
    m, side, farm = _farm(gd, seq=(1, 1, 1))
    _until_round(m, 4, max_ticks=9000)
    ev = m.state.events.events
    starts = {e.tick for e in ev if e.kind is EventKind.ROUND_STARTED}
    interest = [e for e in ev if e.kind is EventKind.BANK_INTEREST and e.data["tower"] == farm.id]
    bank_income = [e for e in ev if e.kind is EventKind.INCOME_CHANGED and e.player == 0 and e.data["delta"] == 30.0]
    assert len(interest) >= 2 and len(bank_income) >= 2
    assert {e.tick for e in interest} <= starts and {e.tick for e in bank_income} <= starts
    completions = {e.tick for e in ev if e.kind is EventKind.ROUND_COMPLETED and 0 in (e.side, e.player)}
    assert not completions & ({e.tick for e in interest} - starts)


def _round_start_weapon(params):  # noqa: ANN001
    tower = TowerState(id=1, type_name="Bank", x=0.0, y=0.0, weapons=[WeaponState(slot=0)])
    spec = SimpleNamespace(params={"RequiresTargetToFire": False, "FiresOnRoundEnd": True, **params}, tasks=())
    return tower, tower.weapons[0], spec


def test_number_of_rounds_between_shots(monkeypatch):
    """Counter +0x168 counts round starts while IDLE; fire once it reaches NumberOfRoundsBetweenShots (+0x164,
    default 0 = every round), then restart at 0 (0x10036ca68-0x10036caa3)."""
    fired = []
    monkeypatch.setattr(W, "fire", lambda *a, **k: fired.append(1))
    side = SimpleNamespace(round=SimpleNamespace(active=True))
    tower, ws, spec = _round_start_weapon({"NumberOfRoundsBetweenShots": 2})
    for _ in range(4):
        ws.phase = WeaponPhase.IDLE  # the 1 s cooldown of a shot ends long before the next round start
        W._fire_on_round_start(side, None, None, tower, ws, spec)
    # [fix-weapons2] Fire + EnterCooldown (0x10036ca98-0x10036ca9e)
    assert fired == [1, 1] and ws.phase == WeaponPhase.COOLDOWN and ws.timer == 0.0
    tower, ws, spec = _round_start_weapon({})
    for _ in range(3):
        ws.phase = WeaponPhase.IDLE
        W._fire_on_round_start(side, None, None, tower, ws, spec)
    assert len(fired) == 5
    ws.phase = WeaponPhase.COOLDOWN  # only an IDLE weapon fires (0x10036ca62)
    W._fire_on_round_start(side, None, None, tower, ws, spec)
    ws.phase, ws.enabled = WeaponPhase.IDLE, False  # nor a disabled one (0x10036ca5c)
    W._fire_on_round_start(side, None, None, tower, ws, spec)
    assert len(fired) == 5


def test_farm_placed_between_rounds_fires_at_once(gd):
    """No round active: CWeapon::HandleEvent(CTowerSpawnedEvent) does nothing, the fresh IDLE weapon fires its
    MaxShots (2) shots, CooldownTime (1.0 s) + one wind-up tick apart, and no more until the next round start."""
    m, side, farm = _farm(gd, round=0)
    assert not side.round.active
    shots, last = [], farm.weapons[0].shots_this_round
    for _ in range(240):
        if side.round.active:
            break
        t = m.tick
        m.step()
        if farm.weapons[0].shots_this_round > last:
            shots.append(t)
        last = farm.weapons[0].shots_this_round
    cd, fd = W.interval_ticks(f32(1.0), f32(0.0), m.state.dt if hasattr(m.state, "dt") else f32(1 / 60))
    assert len(shots) == 2 and shots[1] - shots[0] == cd + fd == 62  # CooldownTime 1.0 s (float32: 61) + wind-up


# ---------------------------------------------------------------------------------------------------------------
# Collectables: CForwardMovement::OnWeaponFired @0x1003f4e76 / Process @0x1003f4f3e
# ---------------------------------------------------------------------------------------------------------------


def _banana(gd):  # noqa: ANN001
    return gd.weapons[("BananaFarm", "BananaFarm.weapon")].tasks[0].children[0]


def test_banana_starts_at_the_fire_position_and_flies_along_the_offset(gd):
    m, side, farm = _farm(gd)
    tctx = TaskContext(side=side, gd=gd, ctx=step_ctx(m), owner_player=0, tower=farm, weapon_slot=0,
                       origin=(farm.x, farm.y), target_point=(farm.x, farm.y + 105.0))
    run_task(_banana(gd), tctx)
    c = [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable"][-1]
    # [merge] Forward Speed 250 is read x 0.625 (ReadMovement @0x1000b9eff, ES §1.5): 156.25 world units/s
    assert (c.x, c.y) == (farm.x, farm.y) and c.heading == f32(math.pi / 2) and c.speed == 156.25
    total = 0.0
    for _ in range(400):
        y0 = c.y
        col.process_collectable(side, gd, step_ctx(m), c)
        total += c.y - y0
    assert 50.0 < total < 53.0  # 156.25 x dt x 1/(1-0.95) = 52.1: the offset length (105) does not matter


def test_zero_direction_pickup_does_not_move(gd):
    """TargetIsWeaponTaskOrigin passes FireAt(origin + off, 0): a zero direction is not normalised, no motion."""
    m, side, farm = _farm(gd)
    p = (farm.x + 30.0, farm.y)
    tctx = TaskContext(side=side, gd=gd, ctx=step_ctx(m), owner_player=0, tower=farm, weapon_slot=0, origin=p,
                       target_point=p)
    run_task(_banana(gd), tctx)
    c = [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable"][-1]
    for _ in range(10):
        col.process_collectable(side, gd, step_ctx(m), c)
    assert (c.x, c.y) == (f32(p[0]), f32(p[1]))


def test_keep_on_screen_clamps_and_flips():
    assert col._reflect(-3.0, -0.5, 240.0) == (0.0, 0.5)
    assert col._reflect(243.0, 1.0, 240.0) == (240.0, -1.0)
    assert col._reflect(120.0, 1.0, 240.0) == (120.0, 1.0)


def test_old_from_tower_model_still_selectable(gd):
    m = scenario_match(gd, round=1, towers=((TowerSpec("BananaFarm", 120.0, 160.0),), ()),
                       loadout=("BananaFarm", "DartMonkey", "MonkeyVillage"),
                       unknowns=UnknownsConfig(collectable_heading="from_tower"))
    side = m.state.sides[0]
    farm = only_tower(side, "BananaFarm")
    tctx = TaskContext(side=side, gd=gd, ctx=step_ctx(m), owner_player=0, tower=farm, weapon_slot=0,
                       origin=(farm.x, farm.y), target_point=(farm.x + 40.0, farm.y))
    run_task(_banana(gd), tctx)
    c = [t for t in side.tasks.values() if getattr(t, "kind", None) == "collectable"][-1]
    assert (c.x, c.y) == (f32(farm.x + 40.0), farm.y)


# ---------------------------------------------------------------------------------------------------------------
# Powers
# ---------------------------------------------------------------------------------------------------------------


def test_power_tower_seed_paths():
    """FirePowerTasks seed 0 (CONFIRMED): Tower placement -> one MINSTD step from 1; non-zero seed -> 1 on that path;
    CreatePowerTowerInstance normalises any seed (0 -> one step from 1)."""
    ctx = SimpleNamespace(unknowns=UnknownsConfig())
    rhs = SimpleNamespace(placement_mode="Tower")
    tgt = SimpleNamespace(placement_mode="TargetTower")
    assert mp._power_tower_seed(ctx, rhs) == minstd_next(1) == 48271
    assert mp._power_tower_seed(SimpleNamespace(unknowns=UnknownsConfig(track_power_seed=7)), rhs) == 1
    assert mp._power_tower_seed(ctx, tgt) == 48271
    assert mp._power_tower_seed(SimpleNamespace(unknowns=UnknownsConfig(track_power_seed=2**31 - 1)), tgt) == 1
    assert mp._power_tower_seed(SimpleNamespace(unknowns=UnknownsConfig(track_power_seed=5)), tgt) == 5


def test_rhs_placement_rejects_overlap_with_own_tower(gd):
    """CMap::CanPlaceTower(CBaseTower*) ends with !DoesTowerOverlap (0x10022746a) for power towers too."""
    from bloonsim.engine.placement import can_place
    from bloonsim.match.actions import ActivatePower, RejectReason

    m = scenario_match(gd, round=1)
    side = m.state.sides[0]
    x, y = next((x, y) for y in range(20, 300, 3) for x in range(20, 220, 3)
                if can_place(side, gd, "park", "TrackPower_RedHotSpikes", float(x), float(y)).ok
                and can_place(side, gd, "park", "DartMonkey", float(x + 14), float(y)).ok)
    m2 = scenario_match(gd, round=1, towers=((TowerSpec("DartMonkey", float(x + 14), float(y)),), ()))
    ctx = step_ctx(m2)
    r = mp.activate_power(m2.state, gd, ctx, 0, ActivatePower("TrackPower_RedHotSpikes", float(x), float(y)), 1)
    assert not r.accepted and r.reason is RejectReason.POWER_INVALID_TARGET
    m3 = scenario_match(gd, round=1, unknowns=UnknownsConfig(track_power_checks_overlap=False),
                        towers=((TowerSpec("DartMonkey", float(x + 14), float(y)),), ()))
    r3 = mp.activate_power(m3.state, gd, step_ctx(m3), 0,
                           ActivatePower("TrackPower_RedHotSpikes", float(x), float(y)), 1)
    assert r3.accepted


def test_rhs_costs_no_cash(gd):
    from bloonsim.match.actions import ActivatePower

    m = scenario_match(gd, round=1)
    side = m.state.sides[0]
    from bloonsim.engine.placement import can_place

    x, y = next((x, y) for y in range(20, 300, 3) for x in range(20, 220, 3)
                if can_place(side, gd, "park", "TrackPower_RedHotSpikes", float(x), float(y)).ok)
    cash = m.state.players[0].cash
    r = mp.activate_power(m.state, gd, step_ctx(m), 0, ActivatePower("TrackPower_RedHotSpikes", float(x), float(y)), 1)
    assert r.accepted and m.state.players[0].cash == cash


def test_bloon_boost_child_copy_resets_to_creation_duration():
    """GetCopy @0x1001e1c90: copy.remaining (+0x18) = original duration (+0x14) when +0x84 is clear (Bloon Boost)."""
    from bloonsim.engine import status as S

    st = S.StatusInstance(bit=0x100000, remaining=f32(2.0), layers_left=-1, source_tower=None, source_player=0,
                          params={}, duration=f32(7.5))
    new = S._copy_for_child(st, SimpleNamespace(unknowns=UnknownsConfig()))
    assert new.remaining == f32(7.5) and st.remaining == f32(2.0)
