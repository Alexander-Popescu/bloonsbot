"""Damage application (ES §5.6, §3.4, CONFIRMED).  [WS3]

* ``CApplyDamageTask::FireAt``: ``dmg = Mod.Damage(Amount)``: for each modifier ``trunc(d*a + b)`` (integer);
  then ``CBloon::ApplyDamage(dmg, type, canPopAll)``.
* ``ApplyDamage``:
  1. If immune (``type & immunity``) and not ``canPopAll``: nothing.
  2. DamageMultiplier status: ``d*m + a`` (float).
  3. ``health -= d`` (float32).
  4. ``health <= 0``: mark popped (``engine.bloons.mark_damage``). The pop and the children resolve in the
     next BLOONS phase. The overflow is used only with MultiLayerDamage / RBEDamage.
* Freeze ORs Piercing into the immunity mask while it lasts (WS4 status; read the effective mask here).
* Damage type 0 (typeless, DoT ticks) bypasses every immunity.
* Immunity masks come from ``BloonDef.damage_immunity`` mapped with ``constants.DAMAGE_TYPE_FLAGS``.

WS3 notes:
* Status-granted immunity, the frozen test and the DamageMultiplier pair come from WS4's
  ``status.extra_immunity`` / ``status.is_frozen`` / ``status.damage_multiplier`` (fallbacks: the Ice bit; the
  multiplier is then reported UNIMPLEMENTED).
* Every applied hit records ``BloonTable.last_damage_type[id]`` (WS2's MultiLayerDamage overflow type).
* Pops are counted per tower in ``side.stats["damage_by_tower"]`` (layers of damage dealt) and
  ``side.stats["pops_by_tower"]`` (bloons marked popped), for analyzers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from bloonsim import constants as C
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState

_ICE_BIT = C.STATUS_FLAGS["Ice"]
_DMG_MULT_BIT = C.STATUS_FLAGS["DamageMultiplier"]
_PIERCING = C.DAMAGE_TYPE_FLAGS["Piercing"]
_JUGGERNAUT = C.DAMAGE_TYPE_FLAGS["Juggernaut"]


@dataclass(frozen=True, slots=True)
class HitResult:
    damaged: bool  # False if immune
    marked_popped: bool  # health reached <= 0 (resolves next tick)
    bounce: bool  # Lead/frozen immune to a non-Juggernaut type -> the projectile's pierce becomes 0


def damage_flag(damage_type: str | None) -> int:
    """Bit of a damage type name; "" / None / unknown names are typeless (0)."""
    if not damage_type:
        return C.DAMAGE_TYPELESS
    return C.DAMAGE_TYPE_FLAGS.get(damage_type, C.DAMAGE_TYPELESS)


def is_frozen(side: "SideState", row: int) -> bool:
    from bloonsim.engine import status

    bid = int(side.bloons.id[row])
    fn = getattr(status, "is_frozen", None)
    if fn is not None:
        return bool(fn(side, bid))
    sts = side.bloons.statuses.get(bid)
    return bool(sts) and _ICE_BIT in sts


def immunity_mask(side: "SideState", gd: "GameData", row: int) -> int:
    """Type immunity mask plus status-granted bits (Freeze -> Piercing; WS4 ``status.extra_immunity``)."""
    from bloonsim.engine import status
    from bloonsim.engine.targeting import bloon_static

    st = bloon_static(gd)
    m = int(st.immunity[int(side.bloons.type_idx[row])])
    fn = getattr(status, "extra_immunity", None)
    if fn is not None:
        m |= int(fn(side, int(side.bloons.id[row])))
    elif is_frozen(side, row):
        m |= _PIERCING
    return m


def task_can_damage_bloon(side: "SideState", gd: "GameData", row: int, damage_type: str | None) -> bool:
    """``CProjectile::TaskCanDamageBloon``: False (-> the projectile bounces, pierce := 0) when the bloon is Lead
    or frozen, the type is not Juggernaut, and the bloon is immune to it. Ignores CanPopAllBloons (ES §5.4)."""
    from bloonsim.engine.targeting import bloon_static

    flag = damage_flag(damage_type)
    if flag == C.DAMAGE_TYPELESS or flag == _JUGGERNAUT:
        return True
    st = bloon_static(gd)
    lead = bool(st.is_lead[int(side.bloons.type_idx[row])])
    if not (lead or is_frozen(side, row)):
        return True
    return not (flag & immunity_mask(side, gd, row))


def _stat_add(side: "SideState", key: str, tower: int | None, v: float) -> None:
    if tower is None:
        return
    d = side.stats.setdefault(key, {})
    d[tower] = d.get(tower, 0) + v


_NO_HIT = HitResult(damaged=False, marked_popped=False, bounce=False)


def _excluded(side: "SideState", gd: "GameData", row: int) -> bool:
    from bloonsim.engine.targeting import type_mask

    return bool(type_mask(gd, side.damage_exclude_types)[int(side.bloons.type_idx[row])])


def apply_damage(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, amount: int,
                 damage_type: str, *, can_pop_all: bool = False, source_tower: int | None = None) -> HitResult:
    from bloonsim.engine import bloons as bloons_mod

    b = side.bloons
    if side.damage_exclude_types and _excluded(side, gd, row):
        return _NO_HIT  # analysis hook (SideState.damage_exclude_types): this type takes no damage on this field
    flag = damage_flag(damage_type)
    mask = immunity_mask(side, gd, row)
    bounce = not task_can_damage_bloon(side, gd, row, damage_type)
    if flag != C.DAMAGE_TYPELESS and (flag & mask) and not can_pop_all:
        return HitResult(damaged=False, marked_popped=False, bounce=bounce)
    from bloonsim.engine import status

    d = float(amount)
    bid = int(b.id[row])
    dm = getattr(status, "damage_multiplier", None)
    if dm is not None:
        ma = dm(side, bid)
        if ma is not None:
            d = f32(f32(d * float(ma[0])) + float(ma[1]))
    else:
        sts = b.statuses.get(bid)
        if sts and _DMG_MULT_BIT in sts:
            ctx.report_unimplemented("DamageMultiplier status")
    was_popped = bool(b.popped[row])
    new_health = f32(float(b.health[row]) - d)
    ldt = getattr(b, "last_damage_type", None)
    if ldt is not None:
        ldt[bid] = damage_type or ""  # WS2 reuses it for MultiLayerDamage overflow into children
    bloons_mod.mark_damage(side, row, new_health)
    marked = new_health <= 0.0
    _stat_add(side, "damage_by_tower", source_tower, d)
    if marked and not was_popped:
        _stat_add(side, "pops_by_tower", source_tower, 1)
    return HitResult(damaged=True, marked_popped=marked, bounce=bounce)
