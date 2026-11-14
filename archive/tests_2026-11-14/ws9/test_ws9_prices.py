"""[merge] Purchase prices as the binary computes them (ES §6.2a).

``CGameRules::CalculateTowerBuyPrice`` @0x10029cf38 / ``CalculateUpgradePrice`` @0x10029ce36: base x PriceModifier
(roundf for an upgrade), the RoundPriceModifier term, then the **buying tower's own** modifier stack
(``CModifierStack::CalculateCost`` @0x1002b70b0), then ``int(roundf(p / 5) * 5)``."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance._support import scenario_match  # noqa: E402

from bloonsim.f32 import f32  # noqa: E402
from bloonsim.match.match import _roundf, tower_price  # noqa: E402
from bloonsim.match.scenario import TowerSpec  # noqa: E402

pytestmark = pytest.mark.needs_game_data

VILLAGE = (140.0, 155.0)


def _r5(v: float) -> float:
    return _roundf(f32(f32(v) / f32(5.0))) * 5.0


def _match(gd, extra=()):  # noqa: ANN001
    towers = ((TowerSpec("MonkeyVillage", *VILLAGE), *extra), ())
    m = scenario_match(gd, towers=towers, loadout=("DartMonkey", "MonkeyVillage"), cash=(1e8, 1e8),
                       income=(0.0, 0.0), round=0)
    m.step(5)  # the village's aura weapon fires; recombined stacks
    return m


def _tower(m, type_name):  # noqa: ANN001
    return next(t for t in m.state.sides[0].towers.values() if t.type_name == type_name)


def test_roundf_is_half_away_from_zero():
    assert (_roundf(2.5), _roundf(3.5), _roundf(-2.5), _roundf(2.4999)) == (3.0, 4.0, -3.0, 2.0)


def test_placement_price_is_rounded_to_5(gd):
    m = _match(gd)
    base = 215.0  # 215 * 0.9 = 193.5 -> roundf(38.7) * 5 = 195
    p = tower_price(m.state, gd, 0, base, f32(VILLAGE[0] + 20), f32(VILLAGE[1]), type_name="DartMonkey")
    assert p == 195.0
    far = tower_price(m.state, gd, 0, base, f32(230.0), f32(310.0), type_name="DartMonkey")
    assert far == 215.0
    assert tower_price(m.state, gd, 0, 1.0, f32(230.0), f32(310.0), type_name="DartMonkey") == 0.0  # roundf(0.2)


def test_village_does_not_discount_its_own_upgrade(gd):
    m = _match(gd, extra=(TowerSpec("DartMonkey", VILLAGE[0] + 25, VILLAGE[1]),))
    v, dart = _tower(m, "MonkeyVillage"), _tower(m, "DartMonkey")
    up = float(gd.towers["MonkeyVillage"].upgrade_prices[0][0])
    # the village's own stack has no aura of its own (ApplyToUserTower false): list price, rounded
    assert tower_price(m.state, gd, 0, up, v.x, v.y, tower_id=v.id) == _r5(_roundf(up))
    dup = float(gd.towers["DartMonkey"].upgrade_prices[0][0])
    assert tower_price(m.state, gd, 0, dup, dart.x, dart.y, tower_id=dart.id) == _r5(f32(_roundf(dup)) * f32(0.9))


def test_placement_respects_the_aura_targeting_filter(gd):
    from bloonsim.engine import modifiers

    m = _match(gd)
    (aura,) = modifiers.live_auras(m.state.sides[0])
    at = (f32(VILLAGE[0] + 20), f32(VILLAGE[1]))
    assert tower_price(m.state, gd, 0, 400.0, *at, type_name="DartMonkey") == 360.0
    aura.tower_filter = {"Exclude": {"TowerType": ["DartMonkey"]}}
    assert tower_price(m.state, gd, 0, 400.0, *at, type_name="DartMonkey") == 400.0
    assert tower_price(m.state, gd, 0, 400.0, *at, type_name="TackTower") == 360.0


def test_upgrade_uses_non_aura_cost_modifiers(gd):
    from bloonsim.engine.modifiers import ModifierInstance

    m = _match(gd, extra=(TowerSpec("DartMonkey", 230.0, 300.0),))
    dart = _tower(m, "DartMonkey")
    assert not dart.modifiers
    dart.modifiers.append(ModifierInstance(insertion_id=7, level=5, source="test", values={"Cost": (0.5, 3.0)}))
    # p = roundf(400) * 0.5 + 3 = 203 -> roundf(40.6) * 5 = 205
    assert tower_price(m.state, gd, 0, 400.0, dart.x, dart.y, tower_id=dart.id) == 205.0


def test_match_charges_the_rounded_price(gd):
    from bloonsim.match.actions import PlaceTower

    import math

    from bloonsim.engine import placement

    m = _match(gd)
    base = float(gd.towers["DartMonkey"].base_cost)
    side = m.state.sides[0]
    spots = sorted(((float(x), float(y)) for x in range(10, 231, 5) for y in range(10, 311, 5)),
                   key=lambda c: math.dist(c, VILLAGE))
    x, y = next(c for c in spots if 20 <= math.dist(c, VILLAGE) <= 100
                and placement.can_place(side, gd, m.state.config.map_name, "DartMonkey", *c).ok)
    before = m.state.players[0].cash
    m.submit(0, [PlaceTower("DartMonkey", x, y)])
    m.step()
    res = m.state.action_results[-1]
    assert res.accepted, res
    assert before - m.state.players[0].cash == res.info["cost"] == _r5(f32(f32(base) * f32(0.9)))
