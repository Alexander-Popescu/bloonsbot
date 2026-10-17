"""Monkey Farmer (ES §6.4b): data, lobby-rule placement, and its CollectCollectables pull.

Trace btdb_20261017_164552_swamp_Arena_m1 (Battles TV, field 1): the farmer placed at tick 250 fires every 2 ticks
from 251, claims the pickups within 100 and collects them CollectionDelay 0.5 s + flight at 300 u/s later (claims at
frames 251 / 259, collections at 296 / 294; the sim matches tick for tick)."""

from __future__ import annotations

import pytest

from bloonsim.f32 import f32
from bloonsim.match.actions import PlaceTower, RejectReason

LOADOUT = ("DartMonkey", "BananaFarm", "MonkeyVillage")


def _match(gd, loadouts=(LOADOUT, LOADOUT)):  # noqa: ANN001, ANN202
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(loadouts[0]), Loadout(loadouts[1])), seed=1)
    return Match.new(cfg, gd)


def _spot(m, gd, player=0, avoid=None):  # noqa: ANN001, ANN202
    """A point where a MonkeyFarmer can stand, at least 40 from ``avoid``."""
    from bloonsim.engine import placement

    side = m.state.sides[player]
    for y in range(40, 300, 10):
        for x in range(30, 220, 10):
            if avoid is not None and (x - avoid[0]) ** 2 + (y - avoid[1]) ** 2 < 40 ** 2:
                continue
            if placement.can_place(side, gd, m.state.config.map_name, "MonkeyFarmer", float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no free spot")


def _place(m, player, action):  # noqa: ANN001, ANN202
    tick = m.tick
    m.submit(player, [action], at_tick=tick)
    m.step()
    (r,) = [r for r in m.state.action_results if r.tick == tick and r.player == player]
    return r


def test_farmer_data(gd):
    td = gd.towers["MonkeyFarmer"]
    assert td.base_cost == 1.0
    rt = gd.resolved("MonkeyFarmer", ())
    (task,) = rt.weapons[0].tasks
    assert task.type == "CollectCollectables"
    # Range / Speed / CollectionDelay are read raw (ReadTask 0x1000b2256-0x1000b2303; data.units); TargetRange is scaled
    assert (task.params["Range"], task.params["Speed"], task.params["CollectionDelay"]) == (100, 300, 0.5)
    assert rt.weapons[0].params["TargetRange"] == pytest.approx(100.0)  # 160 x 0.625 (trace: weapon range 100)
    assert gd.rules.should_allow_monkey_farmer  # Default.mode LobbyRules


def test_farmer_placement_is_free_needs_a_farm_and_has_no_count_limit(gd):
    m = _match(gd, (LOADOUT, ("DartMonkey", "TackTower", "MonkeyVillage")))
    x, y = _spot(m, gd)
    cash = m.state.players[0].cash
    r = _place(m, 0, PlaceTower("MonkeyFarmer", x, y))
    assert r.accepted and r.info["cost"] == 0.0 and m.state.players[0].cash == cash
    x2, y2 = _spot(m, gd, avoid=(x, y))
    r = _place(m, 0, PlaceTower("MonkeyFarmer", x2, y2))  # the trace has three farmers on field 0
    assert r.accepted and m.state.players[0].cash == cash
    x1, y1 = _spot(m, gd, player=1)
    r = _place(m, 1, PlaceTower("MonkeyFarmer", x1, y1))
    assert not r.accepted and r.reason is RejectReason.NOT_IN_LOADOUT  # no BananaFarm in player 1's loadout


def test_farmer_refused_when_the_lobby_rule_is_off(gd, monkeypatch):
    import dataclasses

    from bloonsim.match import match as M

    m = _match(gd)
    x, y = _spot(m, gd)
    monkeypatch.setattr(gd, "rules", dataclasses.replace(gd.rules, should_allow_monkey_farmer=False))
    assert M.farmer_refusal(m.state, gd, 0) == "LobbyRules.ShouldAllowMonkeyFarmer is false"
    r = _place(m, 0, PlaceTower("MonkeyFarmer", x, y))
    assert not r.accepted and r.reason is RejectReason.NOT_IN_LOADOUT


def test_farmer_collects_a_pickup_in_range_and_not_one_out_of_range(gd):
    from bloonsim.engine import collectables as col
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.tasks import add_live_task

    m = _match(gd)
    x, y = _spot(m, gd)
    assert _place(m, 0, PlaceTower("MonkeyFarmer", x, y)).accepted
    side = m.state.sides[0]
    farmer = next(t for t in side.towers.values() if t.type_name == "MonkeyFarmer")
    ctx = StepContext(ms=m.state, gd=gd, tick=m.tick)
    near = col.CollectableState(id=m.state.ids.next_id + 100, owner_tower=farmer.id, owner_player=0,
                                x=f32(x + 60.0), y=f32(y), value=40.0, duration=-1.0)
    far = col.CollectableState(id=m.state.ids.next_id + 101, owner_tower=farmer.id, owner_player=0,
                               x=f32(x), y=f32(y + 101.0), value=40.0, duration=-1.0)
    for c in (near, far):
        add_live_task(side, ctx, c)
    cash = m.state.players[0].cash
    claimed_at = collected_at = None
    for _ in range(120):
        t = m.tick
        m.step()
        if claimed_at is None and not near.uncollected:
            claimed_at = t
        if collected_at is None and not near.alive:
            collected_at = t
            break
    assert claimed_at is not None and collected_at is not None
    assert (near.x, near.y) == (f32(x), f32(y))  # pulled onto the farmer
    assert m.state.players[0].cash >= cash + 40.0
    # 0.5 s delay (30 float32 ticks, the claim tick included), then 60 at 300 u/s = 12 ticks (the last one snaps)
    delay_ticks = next(n for n in range(1, 100) if _acc(n) >= f32(0.5))
    assert collected_at - claimed_at == delay_ticks - 1 + 12
    assert far.alive and far.uncollected  # 101 > Range 100


def _acc(n: int) -> float:
    from bloonsim.constants import DT

    e = f32(0.0)
    for _ in range(n):
        e = f32(e + DT)
    return e
