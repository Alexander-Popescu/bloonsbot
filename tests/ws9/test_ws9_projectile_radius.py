"""WS9: projectile Radius default (CWeaponFactory::ReadTask @0x1000b61d1-0x1000b6241; ES §5.3a).

[merge] The radius is 0.5 * SSpriteInfo+0x2c = 0.5 * |ah * 0.5| with ah the *untrimmed* InGame frame height
(SpriteInformation::GetSpriteInfo overwrites +0x2c on its exit path @0x1008eae87), so ah_px / 4 logical units."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance._support import point_at, route_def, scenario_match  # noqa: E402

from bloonsim.data.sprite_sizes import DEFAULT_PROJECTILE_RADIUS, default_projectile_radius  # noqa: E402


@pytest.mark.parametrize("graphic,expected", [
    ("dart_monkey_dart", 10.0),  # ah 40 px -> 20 units -> radius 10
    ("boomerang", 5.0),
    ("glaive", 13.25),
    ("buccaneer_monkey_pirates_harpoon", 3.75),
    ("engineer_nail", 4.75),
    ("bomb_tower_bomb_01", 12.75),  # untrimmed ah 51 (the trimmed h 41 would give 10.25)
])
def test_radius_is_a_quarter_of_the_untrimmed_frame_height(graphic, expected):
    assert default_projectile_radius(graphic) == expected


def test_no_graphic_name_gives_5():
    assert default_projectile_radius(None) == DEFAULT_PROJECTILE_RADIUS == 5.0
    assert default_projectile_radius("") == 5.0


def test_sprites_shim_forwards():
    from bloonsim.data import sprites

    assert sprites.default_projectile_radius({"GraphicName": "bomb_tower_bomb_01"}) == 12.75
    assert sprites.default_projectile_radius({"SpriteFile": "BombTowerBomb.json"}) == sprites.NO_SPRITE_RADIUS


@pytest.mark.needs_game_data
def test_dart_monkey_dart_spawns_with_radius_10(gd):
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    x, y = point_at(route_def(gd, "park", "left", 0).points, 300.0)
    m = scenario_match(gd, towers=((TowerSpec(type_name="DartMonkey", x=x + 20.0, y=y),), ()),
                       bloons=((BloonSpec(type_name="Red", route=0, distance=260.0),), ()))
    side = m.state.sides[0]
    for _ in range(120):
        m.step()
        projs = [t for t in side.tasks.values() if getattr(t, "kind", "") == "projectile"]
        if projs:
            assert projs[0].private["radius"] == 10.0
            return
    raise AssertionError("no dart fired")
