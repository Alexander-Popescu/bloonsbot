"""WS9: Cobra tasks from the binary (ES §6.1d): BloonAdjustment (ApplyBloonAdjustments @0x10010d2ea), BoostReducer
(@0x1003481e8), PlayerDamage (@0x1006978f0)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ws4"))

from bloonsim.data.towers import TaskSpec  # noqa: E402
from bloonsim.engine import spawning  # noqa: E402
from bloonsim.engine.tasks import TaskContext, run_task  # noqa: E402
from bloonsim.engine.tasks.special import player_damage_amount  # noqa: E402
from bloonsim.engine.towers import remove_tower  # noqa: E402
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


def test_adjustment_applies_only_on_matching_counter():
    s = minstd_next(5)  # seeded((5 + 0) mod 2^32) = 5, one draw for k = 0
    assert s % 3 == 2  # -> rank-up
    assert spawning.apply_bloon_adjustments(5, 1, 0, "Red", False, False) == ("Blue", False, False)
    assert spawning.apply_bloon_adjustments(6, 1, 0, "Red", False, False) == ("Red", False, False)  # 6 % 5 != 0


def test_adjustment_red_never_gets_regen():
    for counter in range(0, 200, 5):
        b, camo, regrow = spawning.apply_bloon_adjustments(counter, 1, 12345, "Red", False, False)
        assert not regrow  # pick 1 on a Red is a rank-up (0x10010d3cc)


def test_adjustment_count_from_opponent_cobras(fgd):
    ms = make_state(fgd)
    cobra = add_tower(ms.sides[1], 7, "CobraMonkey", 100, 100, owner=1)
    run_task(TaskSpec(type="BloonAdjustment", params={}),
             TaskContext(side=ms.sides[1], gd=fgd, ctx=ctx_for(ms, fgd, slot=1), owner_player=1, tower=cobra))
    assert spawning.adjustment_count(ms, 0) == 1 and spawning.adjustment_count(ms, 1) == 0


def test_player_damage_amount():
    assert player_damage_amount(150, 2, 1) == 2
    assert player_damage_amount(2, 2, 1) == 1  # clamped to lives - MinHealth
    assert player_damage_amount(1, 2, 1) == 0 and player_damage_amount(0, 2, 1) == 0


def test_boost_reducer_and_bloon_round_reducer(fgd):
    ms = make_state(fgd)
    t = add_tower(ms.sides[0], 3, "CobraMonkey", 100, 100)
    ctx = ctx_for(ms, fgd)
    tctx = TaskContext(side=ms.sides[0], gd=fgd, ctx=ctx, owner_player=0, tower=t)
    run_task(TaskSpec(type="BoostReducer", params={"Boost": "Tower", "Amount": 5}), tctx)
    run_task(TaskSpec(type="BoostReducer", params={"Boost": "Tower", "Amount": 7}), tctx)  # replaced, not added
    assert t.flags["boost_reducer"] == {"Tower": 7.0}
    run_task(TaskSpec(type="BoostReducer", params={"Boost": "BloonRound"}), tctx)
    run_task(TaskSpec(type="BoostReducer", params={"Boost": "BloonRound"}), tctx)  # unique per tower
    assert ms.players[0].send_unlock_reducers == 1
    remove_tower(ms.sides[0], ctx, t.id)
    assert ms.players[0].send_unlock_reducers == 0
