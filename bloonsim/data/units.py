"""World units and the 0.625 load-time distance scale (ES §1.5).  [merge]

The simulator works in **world units**: the coordinates of the map files (``.path`` node points, placement masks,
the 240 x 320 side). ``CSparseGraphHelper::JSONToNode`` @0x100234ce1 multiplies node points by
``CGlobalVariables+0x2c``, which the constructor sets to 1.0 (``CGlobalVariables::CGlobalVariables`` @0x100821782:
+0x24..+0x33 = {7, 0, 1.0, 1.0} from 0x100b40840) and no code ever writes (the only stores to the instance are the
screen size +0/+4 and +0x30/+0x44/+0x48 in ``OSXRenderLayer::BeginFrame`` / ``-[NSGLView reshape]``). Sprite bounds
and frame sizes are logical units (High atlas px x 0.5), the same units. So map, sprite and literal quantities need no
conversion.

Some data keys are scaled by 0.625 when the game reads them. ``JSON_PropertyReader::ReadFromObject<double>``
@0x10008b75c computes ``primary * (double)scale_p`` (reader +0x28) and ``+= adjust * (double)scale_a`` (reader
+0x24), then ``Read<float>`` @0x1008066c4 rounds to float32. The scale is 1.0 except around these reads:

* ``CWeaponFactory::Create`` @0x1000ad3a6: weapon ``TargetRange`` (primary scale only);
* ``CWeaponFactory::ApplyUpgrade`` @0x1000bb692: WeaponUpgrade ``TargetRange`` (adjust scale only; a primary
  ``TargetRange`` in a WeaponUpgrade map would stay unscaled, no 6.24 data has one);
* ``CWeaponFactory::ReadTask`` (both scales, literal (0.625, 0.625) @0x100b10b10): ``Range`` of DamageSpread
  @0x1000b1660, AreaOfEffect @0x1000b244a and RandomFire @0x1000b26ed; ``RangeFromTower`` of StatusEffect
  @0x1000b3125; ``CutOffDistance`` of ChainTasks @0x1000b48af;
* ``CApplyTowerModifierTask::ReadJSON`` @0x1003984f1: TowerModifier ``Range``;
* ``CWeaponFactory::ReadMovement``: Forward ``Speed``/``CutOffDistance`` @0x1000b9eff, MoveToTouch ``Speed``
  @0x1000ba121, GoToTarget ``Speed``/``NextTargetRange`` @0x1000ba1b3, Target ``Speed``/``CutOffDistance``/
  ``TurnSpeed``/``TargetRange`` @0x1000ba30b, MotionCurve ``Speed`` @0x1000ba6d4, ReturnToSender ``Speed``/
  ``ReturnSpeed`` @0x1000ba8ad;
* ``CBloonFactory::Create`` @0x100082dfd: bloon ``HitAddon``.
* [verify1] ``CBloonFactory::Create`` @0x100082bb3: bloon ``BaseSpeed`` with a *different* primary scale,
  float32 9/14 (0x3f249249), so the 70 of every bloon file is 45 px/s in the game (:func:`scale_bloon_speed`;
  confirmed by a real Sandbox trace). ES §1.5 listed BaseSpeed as unscaled: wrong.

Everything else is read unscaled: bloon ``Radius``, projectile ``Radius``, TargetAllBloonsInRange /
CollectCollectables / ForceSellTower ``Range``, RotateAroundTower ``Offset``/``Speed``, MotionCurve ``Curves``,
Forward ``SpeedDecay``/``Direction``, tower ``PlacementRadius``/``PlacementW``/``PlacementH``, ``AircraftSpeed``,
``AircraftRadius``, Collectable ``CollectionRadius``, modifier pairs. C++ constructor defaults (keys absent) are
never scaled.

The simulator applies the same conversion once, when the data is loaded (:func:`scale_weapon_raw` from
``data.towers.load_weapon``, :func:`scale_hit_addon` from ``data.bloons``) and to upgrade deltas when they are
applied (:func:`scale_weapon_upgrade_adjust`, :func:`scale_task_op`). Every scaled value in the 6.24 data
(base and delta) is a dyadic number for which ``0.625 * x`` is exact in float32 (``tests/units``), so
``f32(0.625 * (base + delta))`` and the game's ``f32(f32(0.625 * base) + 0.625 * delta)`` agree bit for bit.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

from bloonsim.f32 import f32

#: The load-time distance scale (0x3f200000; the double pair @0x100b10b10).
GAME_DISTANCE_SCALE = 0.625

#: Task type -> keys ReadTask scales (both primary and adjust).
TASK_SCALED_KEYS: dict[str, tuple[str, ...]] = {
    "DamageSpread": ("Range",),
    "AreaOfEffect": ("Range",),
    "RandomFire": ("Range",),
    "TowerModifier": ("Range",),
    "StatusEffect": ("RangeFromTower",),
    "ChainTasks": ("CutOffDistance",),
}

#: Movement type -> keys ReadMovement scales.
MOVEMENT_SCALED_KEYS: dict[str, tuple[str, ...]] = {
    "Forward": ("Speed", "CutOffDistance"),
    "MoveToTouch": ("Speed",),
    "GoToTarget": ("Speed", "NextTargetRange"),
    "Target": ("Speed", "CutOffDistance", "TurnSpeed", "TargetRange"),
    "MotionCurve": ("Speed",),
    "ReturnToSender": ("Speed", "ReturnSpeed"),
}

#: Weapon-level keys scaled by CWeaponFactory::Create.
WEAPON_SCALED_KEYS: tuple[str, ...] = ("TargetRange",)


def scaled(v: Any) -> Any:
    """``f32((double)v * 0.625)``: a JSON number as the game reads a scaled key. Non-numbers pass through."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    return f32(float(v) * GAME_DISTANCE_SCALE)


def _scale_keys(d: dict, keys: tuple[str, ...]) -> None:
    for k in keys:
        if k in d:
            d[k] = scaled(d[k])


def scale_movement(mv: dict, mtype: str | None = None) -> None:
    """Scale a Movement dict in place (``mtype`` overrides its own ``Type``, e.g. for a type-less upgrade delta)."""
    t = mtype if mtype is not None else mv.get("Type")
    if isinstance(t, str):
        _scale_keys(mv, MOVEMENT_SCALED_KEYS.get(t, ()))


def scale_task(node: dict) -> None:
    """Scale one raw task dict in place, with its Movement and nested ``Tasks``."""
    t = node.get("Type")
    if isinstance(t, str):
        _scale_keys(node, TASK_SCALED_KEYS.get(t, ()))
    mv = node.get("Movement")
    if isinstance(mv, dict):
        scale_movement(mv)
    for c in node.get("Tasks") or ():
        if isinstance(c, dict):
            scale_task(c)


def scale_weapon_raw(raw: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of a raw ``.weapon`` dict in world units (weapon TargetRange, every task and movement)."""
    out = copy.deepcopy(dict(raw))
    _scale_keys(out, WEAPON_SCALED_KEYS)
    for t in out.get("Tasks") or ():
        if isinstance(t, dict):
            scale_task(t)
    return out


def scale_weapon_upgrade_adjust(adj: Mapping[str, Any]) -> dict[str, Any]:
    """A WeaponUpgrade ``Adjust`` map with its ``TargetRange`` delta scaled (ApplyUpgrade adjust scale)."""
    out = dict(adj)
    _scale_keys(out, WEAPON_SCALED_KEYS)
    return out


def scale_task_op(node: Mapping[str, Any], op: Mapping[str, Any]) -> dict[str, Any]:
    """A TaskUpgrade Adjust/Replace op scaled for the task ``node`` it is applied to (ReadTask sets both scales, so
    deltas and replacements scale alike). The op's Movement scales by its own Type, else the node movement's."""
    out = dict(op)
    t = node.get("Type")
    if isinstance(t, str):
        _scale_keys(out, TASK_SCALED_KEYS.get(t, ()))
    mv = out.get("Movement")
    if isinstance(mv, Mapping):
        mv2 = dict(mv)
        cur = node.get("Movement")
        mtype = mv2.get("Type") if isinstance(mv2.get("Type"), str) else (
            cur.get("Type") if isinstance(cur, Mapping) else None)
        scale_movement(mv2, mtype)
        out["Movement"] = mv2
    return out


def _unscaled(v: Any) -> Any:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    x = float(v) / GAME_DISTANCE_SCALE
    return int(x) if x.is_integer() else x


def unscale_weapon_raw(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Inverse of :func:`scale_weapon_raw` (file units again; exact for the 6.24 data). For reports that compare
    against file-level tables (``data.upgrade_diff``)."""
    out = copy.deepcopy(dict(raw))

    def keys(d: dict, ks: tuple[str, ...]) -> None:
        for k in ks:
            if k in d:
                d[k] = _unscaled(d[k])

    def task(node: dict) -> None:
        t = node.get("Type")
        if isinstance(t, str):
            keys(node, TASK_SCALED_KEYS.get(t, ()))
        mv = node.get("Movement")
        if isinstance(mv, dict) and isinstance(mv.get("Type"), str):
            keys(mv, MOVEMENT_SCALED_KEYS.get(mv["Type"], ()))
        for c in node.get("Tasks") or ():
            if isinstance(c, dict):
                task(c)

    keys(out, WEAPON_SCALED_KEYS)
    for t in out.get("Tasks") or ():
        if isinstance(t, dict):
            task(t)
    return out


def scale_hit_addon(v: Any) -> float:
    """Bloon ``HitAddon`` as CBloonFactory::Create stores it."""
    return float(scaled(float(v)))


#: [verify1] Primary scale ``CBloonFactory::Create`` stores into the reader (+0x28) right before reading
#: ``BaseSpeed`` (``mov dword [factory+0x30], 0x3f249249`` @0x100082bb3, reset to 1.0 @0x100082bf9): float32 9/14.
BLOON_SPEED_SCALE = f32(0.6428571343421936)  # bit pattern 0x3f249249


def scale_bloon_speed(v: Any) -> float:
    """Bloon ``BaseSpeed`` as CBloonFactory::Create stores it: ``f32((double)v * (double)f32(9/14))`` (Red 70 -> 45;
    Sandbox trace: a fresh Red moves 45 x 1.05 / 60 = 0.7875 px in its first tick)."""
    return f32(float(v) * float(BLOON_SPEED_SCALE))
