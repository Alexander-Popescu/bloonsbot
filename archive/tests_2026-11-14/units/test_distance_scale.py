"""World units and the 0.625 load-time distance scale (ES §1.5).  [merge]

Pins, key by key, which data values the game reads with the 0.625 JSON-reader scale (``CWeaponFactory::Create``
@0x1000ad3a6, ``ApplyUpgrade`` @0x1000bb692, ``ReadTask``/``ReadMovement`` with the pair @0x100b10b10,
``CApplyTowerModifierTask::ReadJSON`` @0x1003984f1, ``CBloonFactory::Create`` @0x100082dfd) and which it reads
unscaled, and that the simulator applies the same conversion at load and to upgrade deltas.
"""

from __future__ import annotations

import os
from fractions import Fraction
from pathlib import Path

import pytest

from bloonsim.data import jsonc
from bloonsim.data.units import (GAME_DISTANCE_SCALE, MOVEMENT_SCALED_KEYS, TASK_SCALED_KEYS, scale_task_op,
                                 scale_weapon_raw, scaled, unscale_weapon_raw)
from bloonsim.f32 import f32

pytestmark = pytest.mark.needs_game_data


def _w(v: float) -> float:
    return f32(float(v) * 0.625)


def _raw_weapon(root, folder: str, file: str) -> dict:
    return jsonc.load(Path(root) / "WeaponDefinitions" / folder / file)


def _find(tasks, typ):
    out = []
    for t in tasks:
        if t.type == typ:
            out.append(t)
        out.extend(_find(t.children, typ))
    return out


def _mv(tasks, mtype):
    for t in tasks:
        mv = t.params.get("Movement")
        if isinstance(mv, dict) and mv.get("Type") == mtype:
            return t, mv
        hit = _mv(t.children, mtype)
        if hit is not None:
            return hit
    return None


# ---------------------------------------------------------------------------------------------------------------
# the scale itself
# ---------------------------------------------------------------------------------------------------------------


def test_scale_is_float32_of_double_product():
    assert GAME_DISTANCE_SCALE == 0.625
    assert scaled(100) == 62.5 and scaled(805) == 503.125 and scaled(45) == 28.125
    assert scaled(True) is True and scaled("x") == "x"  # non-numbers pass through
    assert scaled(10.4) == f32(10.4 * 0.625)  # JSON double x 0.625 in double, then cvtsd2ss


def test_every_scaled_value_in_the_data_is_exact(game_data_root):
    """Every base value and upgrade delta of a scaled key is a float32 x with 0.625 * x exact, so scaling the merged
    value (the sim) equals the game's per-read scaling (base scaled at Create, delta scaled at ApplyUpgrade)."""
    import json

    bad, n = [], 0
    keys = {k for ks in TASK_SCALED_KEYS.values() for k in ks} | {k for ks in MOVEMENT_SCALED_KEYS.values() for k in ks}
    keys |= {"TargetRange", "HitAddon"}

    def walk(o):
        nonlocal n
        if isinstance(o, dict):
            for k, v in o.items():
                if k in keys and isinstance(v, (int, float)) and not isinstance(v, bool):
                    n += 1
                    if not (f32(float(v)) == float(v) and Fraction(float(v)) * Fraction(5, 8) == Fraction(_w(v))):
                        bad.append((k, v))
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for sub in ("WeaponDefinitions", "UpgradeDefinitions", "BloonDefinitions"):
        for dp, _dn, fns in os.walk(Path(game_data_root) / sub):
            for f in fns:
                try:
                    walk(json.loads((Path(dp) / f).read_text(encoding="utf-8")))
                except ValueError:
                    continue
    assert n > 500 and bad == []


# ---------------------------------------------------------------------------------------------------------------
# scaled at load
# ---------------------------------------------------------------------------------------------------------------


def test_weapon_target_range_scaled(gd):
    assert gd.weapons[("DartMonkey", "DartMonkey.weapon")].params["TargetRange"] == 62.5  # 100
    assert gd.weapons[("TackTower", "TackTower.weapon")].params["TargetRange"] == 43.75  # 70


@pytest.mark.parametrize("folder,file,typ,key,file_value", [
    ("AcePlane", "GroundZero.weapon", "AreaOfEffect", "Range", 1000),
    ("MonkeySub", "MonkeySubFirstStrike.weapon", "DamageSpread", "Range", 150),
    ("BananaFarm", "BananaFarm.weapon", "RandomFire", "Range", 120),
    ("BombTower", "DoubleRange.weapon", "TowerModifier", "Range", 1000),
    ("MonkeySub", "MonkeySubRadioactive.weapon", "StatusEffect", "RangeFromTower", 125),
    ("MonkeyApprentice", "ChainLightning.weapon", "ChainTasks", "CutOffDistance", 240),
])
def test_task_keys_scaled(gd, folder, file, typ, key, file_value):
    hits = [t for t in _find(gd.weapons[(folder, file)].tasks, typ) if key in t.params]
    assert hits and hits[0].params[key] == _w(file_value)


@pytest.mark.parametrize("folder,file,mtype,scaled_vals,unscaled_vals", [
    ("AcePlane", "AircraftCarrier.weapon", "Forward", {"Speed": 280.0, "CutOffDistance": 320}, {}),
    ("BoomerangThrower", "GlaiveRiccochet.weapon", "GoToTarget", {"Speed": 500, "NextTargetRange": 180}, {}),
    ("BombTower", "MOABAssassin.weapon", "Target",
     {"Speed": 1000, "CutOffDistance": 1000, "TurnSpeed": 960, "TargetRange": 1000}, {"SeekAngle": 360}),
    ("BoomerangThrower", "BoomerangThrower.weapon", "MotionCurve", {"Speed": 360}, {"AngleOffset": -0.13}),
    ("Bloonchipper", "Bloonchipper.weapon", "ReturnToSender", {"Speed": 5000, "ReturnSpeed": 420}, {}),
    ("BoomerangThrower", "GlaiveLord.weapon", "RotateAroundTower", {}, {"Speed": 360, "Offset": 32, "InitialAngle": 0}),
])
def test_movement_keys(gd, folder, file, mtype, scaled_vals, unscaled_vals):
    hit = _mv(gd.weapons[(folder, file)].tasks, mtype)
    assert hit is not None
    _t, mv = hit
    for k, v in scaled_vals.items():
        assert mv[k] == _w(v), k
    for k, v in unscaled_vals.items():
        assert mv[k] == v, k


def test_motion_curve_points_unscaled(gd):
    _t, mv = _mv(gd.weapons[("BoomerangThrower", "BoomerangThrower.weapon")].tasks, "MotionCurve")
    assert mv["Curves"][0][2] == [71.68, 35.2]


def test_move_to_touch_speed_scaled():
    raw = {"TargetRange": 10, "Tasks": [{"Type": "Projectile", "Radius": 7,
                                         "Movement": {"Type": "MoveToTouch", "Speed": 400}}]}
    out = scale_weapon_raw(raw)
    assert out["Tasks"][0]["Movement"]["Speed"] == 250.0 and out["Tasks"][0]["Radius"] == 7
    assert raw["Tasks"][0]["Movement"]["Speed"] == 400  # the input is not modified


def test_hit_addon_scaled_radius_and_speed_not(gd):
    m = gd.bloons["MOAB"]
    assert m.hit_addon == 28.125 and gd.bloons["ZOMG"].hit_addon == 40.625 and gd.bloons["Red"].hit_addon == 0.0
    # BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3), not the 0.625 distance scale
    from bloonsim.data.units import scale_bloon_speed
    assert m.radius == float(m.raw["Radius"]) and m.base_speed == scale_bloon_speed(m.raw["BaseSpeed"]) == 45.0


# ---------------------------------------------------------------------------------------------------------------
# unscaled at load
# ---------------------------------------------------------------------------------------------------------------


def test_unscaled_task_ranges_and_radii(gd, game_data_root):
    col = _find(gd.weapons[("Bloonchipper", "BloonchipperCollect.weapon")].tasks, "CollectCollectables")
    assert col and col[0].params["Range"] == 110  # CollectCollectables: scale 1.0 (ReadTask 0x1000b2256)
    raw = _raw_weapon(game_data_root, "DartMonkey", "DartMonkey.weapon")
    spec = gd.weapons[("DartMonkey", "DartMonkey.weapon")]
    assert spec.tasks[0].params.get("Radius") == raw["Tasks"][0].get("Radius")  # projectile Radius unscaled


def test_tower_placement_fields_unscaled(gd):
    t = gd.towers["DartMonkey"]
    assert t.placement_radius == float(t.raw["PlacementRadius"]) == 8.0
    farm = gd.towers["BananaFarm"]
    assert (farm.placement_w, farm.placement_h) == (float(farm.raw["PlacementW"]), float(farm.raw["PlacementH"]))


def test_sprite_and_literal_quantities_are_world_units():
    from bloonsim.constants import CHILD_SPACING_MAX_PX
    from bloonsim.data.sprite_sizes import default_projectile_radius
    from bloonsim.engine.bloons import RAY_RADIUS_OFFSET, RAY_RADIUS_OFFSET_MOAB

    assert default_projectile_radius("dart_monkey_dart") == 10.0  # 40 px / 4, no 0.625
    assert CHILD_SPACING_MAX_PX == 20.0 and (RAY_RADIUS_OFFSET_MOAB, RAY_RADIUS_OFFSET) == (-20.0, -3.0)


def test_every_weapon_file_matches_the_scale_table(gd, game_data_root):
    """Every loaded weapon equals its file with exactly the table's keys scaled (and nothing else changed)."""
    def norm(o):
        if isinstance(o, dict):
            return {k: norm(v) for k, v in o.items() if not (k == "Tasks" and not v)}
        if isinstance(o, (list, tuple)):
            return [norm(v) for v in o]
        return o

    n = 0
    for (folder, file), spec in gd.weapons.items():
        raw = _raw_weapon(game_data_root, folder, file)
        assert norm(spec.to_raw()) == norm(scale_weapon_raw(raw)), (folder, file)
        assert norm(unscale_weapon_raw(spec.to_raw())) == norm(raw), (folder, file)
        n += 1
    assert n >= 200  # 240 weapon files in 6.24


# ---------------------------------------------------------------------------------------------------------------
# upgrade deltas
# ---------------------------------------------------------------------------------------------------------------


def test_weapon_upgrade_target_range_delta_scaled(gd):
    # Dart (0,): Adjust TargetRange +25 -> 0.625 x (100 + 25)
    assert gd.resolved("DartMonkey", (0,)).weapons[0].params["TargetRange"] == _w(125)


def test_task_upgrade_ops_scaled_by_the_selected_task_type():
    aoe = {"Type": "AreaOfEffect", "Range": 37.5, "Movement": {"Type": "Forward", "Speed": 250.0}}
    op = {"Operation": "Adjust", "Range": 30, "MaxTargets": 2, "Movement": {"CutOffDistance": 10}}
    s = scale_task_op(aoe, op)
    assert (s["Range"], s["MaxTargets"]) == (18.75, 2)
    assert s["Movement"] == {"CutOffDistance": 6.25}  # type-less op movement: the task movement's type (Forward)
    tabr = {"Type": "TargetAllBloonsInRange", "Range": 10}
    assert scale_task_op(tabr, {"Range": 30})["Range"] == 30  # unscaled type
    rts = {"Type": "Projectile", "Movement": {"Type": "Forward", "Speed": 1}}
    assert scale_task_op(rts, {"Movement": {"Type": "Target", "TurnSpeed": 960}})["Movement"]["TurnSpeed"] == 600.0


def test_resolved_task_upgrade_values(gd):
    # Bomb Tower (0,): Bigger Bombs TaskUpgrade Movement CutOffDistance +20 on the bomb (Forward)
    base = _mv(gd.weapons[("BombTower", "BombTower.weapon")].tasks, "Forward")[1]
    up = _mv(gd.resolved("BombTower", (0,)).weapons[0].tasks, "Forward")[1]
    assert up["CutOffDistance"] == base["CutOffDistance"] + _w(20)
