"""Banana Farm pickups and the Monkey Bank (ES §6.4; research/towers/banana_farm.md).  [WS4]"""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import pytest

from bloonsim.constants import DT, MINSTD_MODULUS, SIDE_HEIGHT, SIDE_WIDTH
from bloonsim.data.towers import TaskSpec
from bloonsim.engine import collectables as col
from bloonsim.engine.tasks import TaskContext, process_live_tasks, run_task
from bloonsim.engine.towers import WeaponPhase, WeaponState
from bloonsim.f32 import f32
from bloonsim.match.actions import WithdrawBank  # noqa: F401  (action exists; WS5 dispatches it)
from bloonsim.match.events import EventKind
from bloonsim.rng import minstd_next
from bloonsim.unknowns import UnknownsConfig
from ws4_helpers import add_tower, ctx_for, fire_ticks, make_state, ticks_until

pytestmark = pytest.mark.needs_game_data


def _banana_task(fgd, **over):  # noqa: ANN001
    rf = fgd.weapon("BananaFarm", "BananaFarm.weapon").tasks[0]
    assert rf.type == "RandomFire"
    t = rf.children[0]
    assert t.type == "Collectable"
    return TaskSpec(type=t.type, params={**t.params, **over}, children=t.children)


def _spawn(ms, fgd, farm, point, task=None, slot=0):  # noqa: ANN001
    # [RE-ECO] FireAt(position = point, direction = point - farm): the pickup starts at the FireAt position and drifts
    # away from the farm (CForwardMovement::OnWeaponFired @0x1003f4e76; knob collectable_heading "fire_direction").
    away = (point[0] + (point[0] - farm.x), point[1] + (point[1] - farm.y))
    tctx = TaskContext(side=ms.sides[slot], gd=fgd, ctx=ctx_for(ms, fgd, slot=slot), owner_player=farm.owner,
                       tower=farm, weapon_slot=0, origin=point, target_point=away)
    run_task(task or _banana_task(fgd), tctx)
    return [t for t in ms.sides[slot].tasks.values() if t.kind == "collectable"][-1]


def _bank_spec(fgd, max_shots_add=0, money_add=0.0, interest_add=0.0):  # noqa: ANN001
    bank = fgd.weapon("BananaFarm", "MonkeyBank.weapon")
    p = dict(bank.params)
    p["MaxShots"] += max_shots_add
    p["MaxMoney"] += money_add
    p["InterestMultiplier"] += interest_add
    bank = dataclasses.replace(bank, params=p)
    return SimpleNamespace(weapons=(None, bank, fgd.weapon("BananaFarm", "MonkeyBankIncome.weapon")), aircraft=None)


@pytest.mark.conformance
def test_bunch_worth_60_and_pays_60_or_90(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    farm.rng_state = 16807
    c = _spawn(ms, fgd, farm, (130.0, 150.0))
    assert c.value == 60.0 and c.money_multiplier == 1.0
    # [WS9] two tower-RNG draws per collectable: money then lives (CCollectableTask::FireAt 0x1003b6328, 0x1003b63fd)
    assert farm.rng_state == minstd_next(minstd_next(16807))
    assert (c.x, c.y, c.duration, c.collection_radius) == (130.0, 150.0, 15.0, 50.0)
    assert col.collect_at(ms, fgd, ctx_for(ms, fgd), 0, 130.0, 150.0) == 60.0
    assert ms.players[0].cash == 650.0 + 60.0 and not c.alive
    valuable = _banana_task(fgd, MoneyMultiplier=1.5)  # Valuable Bananas (0/2)
    c2 = _spawn(ms, fgd, farm, (130.0, 150.0), valuable)
    assert col.collect_at(ms, fgd, ctx_for(ms, fgd), 0, 130.0, 150.0) == 90.0
    assert [e.data["amount"] for e in ms.events.events if e.kind is EventKind.COLLECTED] == [60.0, 90.0]
    assert not c2.alive


def test_value_uses_lerp_of_tower_rng(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    farm.rng_state = 1
    c = _spawn(ms, fgd, farm, (100.0, 150.0), _banana_task(fgd, MoneyRange=[10, 20]))
    u = f32(minstd_next(1) / MINSTD_MODULUS)
    assert c.value == math.trunc(f32(10.0 + f32(10.0 * u)))


@pytest.mark.conformance
def test_uncollected_bunch_vanishes_after_15s(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    c = _spawn(ms, fgd, farm, (120.0, 160.0))
    n = 0
    while c.alive:
        process_live_tasks(ms, fgd, ctx_for(ms, fgd))
        n += 1
    assert n == ticks_until(15.0)
    assert ms.players[0].cash == 650.0
    assert [e.data["id"] for e in ms.events.events if e.kind is EventKind.COLLECTABLE_EXPIRED] == [c.id]


def test_long_life_bananas_25s(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    c = _spawn(ms, fgd, farm, (120.0, 160.0), _banana_task(fgd, Duration=25))
    n = 0
    while c.alive:
        process_live_tasks(ms, fgd, ctx_for(ms, fgd))
        n += 1
    assert n == ticks_until(25.0)


def test_pickup_drifts_out_decays_and_stays_on_screen(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 200, 160)
    c = _spawn(ms, fgd, farm, (225.0, 160.0))  # heading away from the farm, towards the right edge
    assert c.speed == 250.0 and c.heading == 0.0
    process_live_tasks(ms, fgd, ctx_for(ms, fgd))
    assert c.speed == f32(250.0 * f32(0.95)) and c.x > 225.0
    # [tv2-farm] field 0's inner (right) edge is 10 inside the side rect and the top is +30 (col.screen_bounds)
    for _ in range(120):
        process_live_tasks(ms, fgd, ctx_for(ms, fgd))
        assert 0.0 <= c.x <= SIDE_WIDTH - 10 and 30.0 <= c.y <= SIDE_HEIGHT
    assert c.speed < 1.0


def test_collect_radius_inclusive(fgd, fakes):
    ms = make_state(fgd)
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    c = _spawn(ms, fgd, farm, (100.0, 150.0))
    ctx = ctx_for(ms, fgd)
    assert col.collect_at(ms, fgd, ctx, 0, 100.0, 200.1) == 0.0 and c.alive
    assert col.collect_at(ms, fgd, ctx, 1, 100.0, 150.0) == 0.0 and c.alive  # not the opponent's
    assert col.collect_at(ms, fgd, ctx, 0, 100.0, 200.0) == 60.0 and not c.alive


def test_assist_auto_collect(fgd, fakes):
    ms = make_state(fgd, unknowns=UnknownsConfig(assist_auto_collect=True))
    farm = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    _spawn(ms, fgd, farm, (100.0, 150.0))
    process_live_tasks(ms, fgd, ctx_for(ms, fgd))
    assert ms.players[0].cash == 710.0


@pytest.mark.conformance
def test_two_shots_per_round_at_half_window_and_window(fgd):
    """Farm timing model (ES §6.4): at round start CooldownTime = window / MaxShots and the weapon enters cooldown;
    FireDelay 0 costs one wind-up tick. Round 1 window 11.675 s (WS1 acceptance)."""
    window, max_shots = 11.675, int(fgd.weapon("BananaFarm", "BananaFarm.weapon").params["MaxShots"])
    assert max_shots == 2
    cd = col.spread_cooldown(window, max_shots)
    assert cd == f32(f32(11.675) / 2)
    from bloonsim.engine.towers import TowerState

    farm = TowerState(id=1, type_name="BananaFarm", x=0.0, y=0.0,
                      weapons=[WeaponState(slot=0, phase=WeaponPhase.COOLDOWN)])
    shots = fire_ticks(farm, farm.weapons[0], cd, 0.0, 800)[:max_shots]
    per_shot = ticks_until(cd) + 1  # ceil(CD'/dt) cooldown ticks + one wind-up tick (ES §6.1)
    assert per_shot == 352
    for k, s in enumerate(shots, start=1):
        assert s + 1 == k * per_shot  # tick count since round start
        assert abs((s + 1) * DT - k * window / max_shots) <= 2 * k * DT  # "about window/2 and window, plus wind-up"


@pytest.mark.conformance
def test_bank_deposits_675_per_round_then_interest(fgd, fakes):
    ms = make_state(fgd)
    bank = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150, seq=(1, 1, 1), slots=3)
    fgd.resolved_table[("BananaFarm", (1, 1, 1))] = _bank_spec(fgd)
    w = fgd.weapon("BananaFarm", "MonkeyBank.weapon")
    deposit = w.tasks[0]
    assert deposit.params["Bank"] is True and w.params["MaxShots"] == 45
    tctx = TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=bank, weapon_slot=1)
    for _ in range(w.params["MaxShots"]):
        run_task(deposit, tctx)
    assert bank.bank.balance == 675.0 and bank.bank.max_money == 5000.0 and bank.bank.interest_multiplier == 1.1
    assert ms.players[0].cash == 650.0  # into the balance, not the wallet
    assert not [t for t in ms.sides[0].tasks.values() if t.kind == "collectable"]
    # [RE-ECO] the next ROUND START (engine.weapons.on_round_start): interest, then the FiresOnRoundEnd IncomeChange +30
    income = fgd.weapon("BananaFarm", "MonkeyBankIncome.weapon")
    assert income.params["FiresOnRoundEnd"] is True
    run_task(income.tasks[0], TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0,
                                          tower=bank, weapon_slot=2))
    assert ms.players[0].income == 280.0
    col.apply_bank_interest(ms.sides[0], fgd, ctx_for(ms, fgd, slot=0), bank)
    assert bank.bank.balance == 742.0  # [RE-ECO] trunc(f32(675) * 1.1f), was 742.5 (float64, no rounding)
    # withdraw
    got = col.withdraw_bank(ms, fgd, ctx_for(ms, fgd), 0, 1)
    assert got == 742.0 and bank.bank.balance == 0.0 and ms.players[0].cash == pytest.approx(1392.0)
    assert col.withdraw_bank(ms, fgd, ctx_for(ms, fgd), 0, 1) == 0.0
    assert col.withdraw_bank(ms, fgd, ctx_for(ms, fgd), 1, 1) == 0.0  # not the owner's field


def test_bank_cap_and_bia(fgd, fakes):
    ms = make_state(fgd)
    b = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150, seq=(1, 1, 1), slots=3)
    fgd.resolved_table[("BananaFarm", (1, 1, 1))] = _bank_spec(fgd)
    ctx = ctx_for(ms, fgd)
    col.deposit_to_bank(ms.sides[0], fgd, ctx, b, 4990.0)
    col.deposit_to_bank(ms.sides[0], fgd, ctx, b, 15.0)
    assert b.bank.balance == 5000.0
    col.apply_bank_interest(ms.sides[0], fgd, ctx, b)  # [RE-ECO] at round start (was col.on_round_end)
    assert b.bank.balance == 5000.0
    # Banana Investments Advisory: +15000 capacity, +0.1 interest
    b.upgrade_seq = (1, 1, 1, 1)
    fgd.resolved_table[("BananaFarm", (1, 1, 1, 1))] = _bank_spec(fgd, 55, 15000.0, 0.1)
    col.apply_bank_interest(ms.sides[0], fgd, ctx, b)
    assert b.bank.max_money == 20000.0 and b.bank.balance == pytest.approx(6000.0)


# [RE-ECO] "deposit_then_interest" is CONFIRMED and the product is truncated: trunc(f32(1675) * 1.1f) = 1842 (was 1842.5)
@pytest.mark.parametrize("order,expected", [("deposit_then_interest", 1842.0), ("interest_then_deposit", 1775.0)])
def test_bank_interest_order_knob(fgd, fakes, order, expected):
    ms = make_state(fgd, unknowns=UnknownsConfig(bank_interest_order=order))
    b = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150, seq=(1, 1, 1), slots=3)
    fgd.resolved_table[("BananaFarm", (1, 1, 1))] = _bank_spec(fgd)
    b.bank = col.BankState(balance=1000.0, max_money=5000.0, interest_multiplier=1.1, last_round_end_balance=1000.0)
    col.deposit_to_bank(ms.sides[0], fgd, ctx_for(ms, fgd), b, 675.0)
    col.apply_bank_interest(ms.sides[0], fgd, ctx_for(ms, fgd), b)
    assert b.bank.balance == pytest.approx(expected)


def test_income_change_cumulative_knob(fgd, fakes):
    income = fgd.weapon("BananaFarm", "MonkeyBankIncome.weapon").tasks[0]
    for cumulative, expected in ((True, 310.0), (False, 280.0)):
        ms = make_state(fgd, unknowns=UnknownsConfig(bank_income_change_cumulative=cumulative))
        b = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150, seq=(1, 1, 1), slots=3)
        for _ in range(2):
            run_task(income, TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx_for(ms, fgd), owner_player=0, tower=b,
                                         weapon_slot=2))
        assert ms.players[0].income == expected
