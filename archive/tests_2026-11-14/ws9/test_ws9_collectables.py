"""WS9: CCollectableTask from the binary (ES §6.4a).

FireAt @0x1003b6218 (two tower-RNG draws; MoneyRangeIncreasePerRound; LivesRange; Bank -> AddFunds; AutoCollect),
Process @0x1003b67f8 (Duration > 0 only; expiry before movement), Collect @0x1003b6650 (bonus, money, lives,
CreateSubTasks @0x1003b6a08), CGame::HandleEvent(CGiveLivesEvent) @0x100217dd0 (HealthLimit cap)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws4"))

from bloonsim.data.towers import TaskSpec  # noqa: E402
from bloonsim.engine import collectables as col  # noqa: E402
from bloonsim.engine.tasks import TaskContext, run_task  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402
from bloonsim.match import economy  # noqa: E402
from bloonsim.rng import minstd_next  # noqa: E402
from ws4_helpers import FakeGD, add_tower, ctx_for, make_state, patch_economy, patch_network  # noqa: E402

pytestmark = pytest.mark.needs_game_data


@pytest.fixture(scope="module")
def fgd(game_data_root):  # noqa: ANN001
    return FakeGD(game_data_root)


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):  # noqa: ANN001
    patch_economy(monkeypatch)
    patch_network(monkeypatch)


def _task(**params) -> TaskSpec:  # noqa: ANN003
    children = params.pop("children", ())
    base = {"Duration": 10, "CollectionRadius": 50,
            "Movement": {"Type": "Forward", "Speed": 0, "SpeedDecay": 0.95}}
    return TaskSpec(type="Collectable", params={**base, **params}, children=tuple(children))


def _fire(ms, fgd, tower, task):  # noqa: ANN001
    ctx = ctx_for(ms, fgd)
    run_task(task, TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx, owner_player=tower.owner, tower=tower,
                               weapon_slot=0, origin=(tower.x, tower.y), target_point=(tower.x, tower.y + 10)))
    cs = [t for t in list(ms.sides[0].tasks.values()) + ms.sides[0].pending_tasks if t.kind == "collectable"]
    return cs[-1], ctx


def _unit(state: int) -> float:
    return f32(f32(float(state)) * f32(4.656613e-10))


def test_two_draws_money_then_lives(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    tw.rng_state = 16807
    c, _ = _fire(ms, fgd, tw, _task(MoneyRange=[0, 100], LivesRange=[50, 75]))
    s1 = minstd_next(16807)
    s2 = minstd_next(s1)
    assert tw.rng_state == s2
    u1, u2 = _unit(s1), _unit(s2)
    assert c.value == float(int(f32(f32(f32(100.0) * u1) + 0.0)))
    assert c.lives == int(f32(f32(f32(25.0) * u2) + 50.0))


def test_money_range_increase_per_round(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    ms.sides[0].round.round = 12
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    c, _ = _fire(ms, fgd, tw, _task(MoneyRange=[70, 70], MoneyRangeIncreasePerRound=[1, 1]))
    assert c.value == 82.0  # 70 + 12 * 1 (profile+0x148 = round at the last round start)


def test_lives_on_collect_and_health_limit(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    ms.players[0].lives = 140
    c, ctx = _fire(ms, fgd, tw, _task(LivesRange=[20, 20], LimitHealth=True))
    assert col.collect_at(ms, fgd, ctx, 0, c.x, c.y) == 0.0
    assert ms.players[0].lives == 150  # capped at HealthLimit (default 150)
    c2, ctx = _fire(ms, fgd, tw, _task(LivesRange=[20, 20]))
    col.collect_at(ms, fgd, ctx, 0, c2.x, c2.y)
    assert ms.players[0].lives == 170  # no LimitHealth: uncapped


def test_limit_above_cap_lowers_lives(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    ms.players[0].lives = 200
    assert economy.give_lives(ms, fgd, ctx_for(ms, fgd), 0, 2, True) == -50  # n = HealthLimit - lives
    assert ms.players[0].lives == 150
    assert economy.give_lives(ms, fgd, ctx_for(ms, fgd), 0, 1001, False) == -2  # AddHealth anti-cheat


def test_auto_collect_pays_at_fire(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    cash = ms.players[0].cash
    c, _ = _fire(ms, fgd, tw, _task(MoneyRange=[50, 50], MoneyMultiplier=1.0, AutoCollect=True))
    assert not c.alive and ms.players[0].cash == cash + 50.0


def test_bonus_multiplier_for_manual_collection(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    cash = ms.players[0].cash
    c, ctx = _fire(ms, fgd, tw, _task(MoneyRange=[100, 100], BonusMultiplierForManualCollection=0.1))
    col.collect_at(ms, fgd, ctx, 0, c.x, c.y)
    assert ms.players[0].cash == cash + 110.0  # trunc(100 * f32(1.0 + 0.1))


def test_never_expires_without_duration(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    c, ctx = _fire(ms, fgd, tw, _task(Duration=-1, MoneyRange=[5, 5]))
    for _ in range(3000):
        col.process_collectable(ms.sides[0], fgd, ctx, c)
    assert c.alive and c.elapsed == 0.0


def test_collect_runs_subtasks(fgd):  # noqa: ANN001
    ms = make_state(fgd)
    tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
    from bloonsim.engine.towers import WeaponState

    if not tw.weapons:
        tw.weapons = [WeaponState(slot=0)]
    child = TaskSpec(type="ChangeSubtaskEnabled", params={"ToEnable": [1], "ToDisable": [0]})
    c, ctx = _fire(ms, fgd, tw, _task(MoneyRange=[5, 5], children=[child]))
    assert "disabled_tasks" not in tw.weapons[0].private
    col.collect_at(ms, fgd, ctx, 0, c.x, c.y)
    assert tw.weapons[0].private["disabled_tasks"] == [0]


def test_bank_deposit_ignores_money_multiplier(fgd):  # noqa: ANN001
    calls = []
    orig = col.deposit_to_bank
    try:
        col.deposit_to_bank = lambda side, gd, ctx, tower, amount, **kw: calls.append(amount)  # noqa: E731
        ms = make_state(fgd)
        tw = add_tower(ms.sides[0], 1, "BananaFarm", 100, 150)
        ctx = ctx_for(ms, fgd)
        run_task(_task(MoneyRange=[15, 15], MoneyMultiplier=2.0, Bank=True),
                 TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx, owner_player=0, tower=tw, weapon_slot=0,
                             origin=(tw.x, tw.y)))
    finally:
        col.deposit_to_bank = orig
    assert calls == [15.0]
