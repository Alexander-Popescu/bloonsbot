"""Bloon status effects (ES §5.7, §3.1, §3.5, CONFIRMED unless noted).  [WS4]

* **One effect per type** (status bit, ``constants.STATUS_FLAGS``), stored per bloon as {bit: StatusInstance}
  and processed in **ascending bit order**. Re-applying the same type: if ``AllowTimeRemainingOverride`` the
  remaining time is reset to the new duration (it can shorten); otherwise the new effect is discarded.
  Statuses never stack.
* Application (``CApplyStatusEffectTask::Apply``): Duration and SpeedScale pass through the modifier stack;
  ``force = (CanPopAllBloons and non-MOAB) or IgnoreImmunity``; diminishing returns ``duration * base^n``.
  ``PercentageChance`` is rolled (tower RNG) only for MoveToPath/TempestTornado; for the other statuses see
  ``UnknownsConfig.percentage_chance_other_statuses``.
* Speed: ``s = status.CalculateBloonSpeed(s)`` per status; different slows multiply; ZOMG floor applied by WS2.
  Ice (stop), Stun -> no movement this tick. Expired statuses are removed after contributing to this tick.
* Freeze: ORs Piercing into the bloon's immunity mask while active. Glue/DoT/Napalm: 1 typeless damage per
  ``DamageRate`` (timer carried; at most one tick of damage per frame; DoT removed beyond RangeFromTower;
  Napalm threshold ``rate - 0.0001``). CrippleMOAB lasts x0.35 on a ZOMG. StrongGlue on MOAB-class: duration
  x0.5, speed scale x1.33 / x1.2.
* On pop (``ClearStatusEffects``): every status loses one layer (NumPersists; -1 never). The survivors are copied
  to the children whose filter accepts them (the child's immunities apply). Bloon Boost speed copies get the
  full original duration back (``GetCopy``; INFERRED inheritance path).
* Regrow (Regen 0x400): see ``constants.REGROW_*``; implemented by WS2 using :func:`regrow_rate`.

**Seam contract with WS2:** ``engine.bloons.process_bloons`` calls :func:`tick_statuses` once per tick for every
bloon row that is processed, before moving it. The wave-1 default returns "no effect" when the bloon has no
statuses.

WS4 additions for WS2/WS3 (all optional keyword-compatible):
* :meth:`StatusTick.scale_speed` applies the statuses' speed scales to the base speed one by one in float32
  (``CalculateBloonSpeed`` chain); ``speed_factor`` is their product for callers that only need an estimate.
* :func:`apply_spawn_modifiers` (``CBloonManager::Add``: Bloon Boost speed status) and :func:`tick_spawn_modifiers`
  (spawn-modifier upkeep at the start of the BLOONS phase) for WS2.
* :func:`extra_immunity`, :func:`damage_multiplier` and :func:`overkill_mode` for WS3 damage and WS2 pops.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping

from bloonsim.constants import (
    BLOON_TYPE_FLAGS,
    CRIPPLE_ZOMG_DURATION_MULT,
    DAMAGE_TYPE_FLAGS,
    FREEZE_EXTRA_IMMUNITY,
    NAPALM_RATE_EPSILON,
    OVERKILL_STATUSES,
    REGROW_GLUE_STATUSES,
    REGROW_GLUED_RATE,
    REGROW_PAUSE_STATUSES,
    SPAWN_MODIFIER_AFFECTS_FLAGS,
    STATUS_FLAGS,
    STATUS_STOP,
    STRONG_GLUE_MOAB_DURATION_MULT,
)
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState, SpawnModifierInstance


@dataclass(slots=True)
class StatusInstance:
    bit: int  # constants.STATUS_FLAGS value
    remaining: float  # float32 seconds; -1 = permanent
    layers_left: int  # NumPersists (-1 = all layers)
    speed_scale: float = 1.0
    damage_rate: float = -1.0  # seconds between DoT ticks; -1 = none
    dot_timer: float = 0.0
    source_tower: int | None = None
    source_player: int | None = None
    params: dict[str, Any] = field(default_factory=dict)  # remaining task fields verbatim
    permanent: bool = False  # [WS4] no timer (Duration absent); ``remaining`` is then meaningless
    duration: float = 0.0  # [WS4] float32 duration at application (GetCopy restores it on children)


@dataclass(frozen=True, slots=True)
class StatusTick:
    speed_factor: float = 1.0  # product of the statuses' speed scales
    stop: bool = False  # Ice / Stun / stop flags: no movement this tick
    extra_immunity: int = 0  # e.g. Piercing while frozen
    speed_scales: tuple[float, ...] = ()  # [WS4] per status, ascending bit (CalculateBloonSpeed chain)

    def scale_speed(self, s: float) -> float:
        """Apply ``CModifySpeedStatusEffect::CalculateBloonSpeed`` (``s * scale``) per status, float32 each step."""
        for k in self.speed_scales:
            s = f32(s * k)
        return s


NO_EFFECT = StatusTick()

_BIT_NAME: dict[int, str] = {v: k for k, v in STATUS_FLAGS.items()}
_STOP_MASK = sum(STATUS_FLAGS[n] for n in STATUS_STOP)
_GLUE_MASK = sum(STATUS_FLAGS[n] for n in REGROW_GLUE_STATUSES)
_PAUSE_MASK = sum(STATUS_FLAGS[n] for n in REGROW_PAUSE_STATUSES)
_ICE = STATUS_FLAGS["Ice"]
_NAPALM = STATUS_FLAGS["Napalm"]
_SPEED_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
_OVERKILL_MASK = sum(STATUS_FLAGS[n] for n in OVERKILL_STATUSES)
#: Statuses whose behaviour is a movement/holding effect not described in ES (ReturnToSender / Vac / curve motion).
_MOTION_UNIMPLEMENTED = frozenset({"MoveToPath", "TempestTornado", "MoveOnCurve", "VacStatus", "BloonChipperSuck",
                                   "HoldBloon", "Misdirection"})
#: Statuses with a PercentageChance roll on the tower RNG (ES §5.7).
_CHANCE_ROLLED = frozenset({"MoveToPath", "TempestTornado"})


def status_name(bit: int) -> str:
    return _BIT_NAME.get(bit, f"0x{bit:x}")


def _bloon_type_name(gd: "GameData", side: "SideState", row: int) -> str:
    return gd.bloon_order[int(side.bloons.type_idx[row])]


def _bloon_def(gd: "GameData", side: "SideState", row: int) -> Any:
    return gd.bloons[_bloon_type_name(gd, side, row)]


def _filter_ok(flt: Mapping[str, Any] | None, type_name: str, statuses: Mapping[int, Any] | None) -> bool:
    """TargetingFilter Include/Exclude by BloonType and StatusEffect (research/towers/_schema_group_b.md §3)."""
    if not flt:
        return True
    inc = flt.get("Include") or {}
    exc = flt.get("Exclude") or {}
    if "BloonType" in inc and type_name not in inc["BloonType"]:
        return False
    if "BloonType" in exc and type_name in exc["BloonType"]:
        return False
    names = {status_name(b) for b in (statuses or {})}
    if "StatusEffect" in inc and not any(n in names for n in inc["StatusEffect"]):
        return False
    if "StatusEffect" in exc and any(n in names for n in exc["StatusEffect"]):
        return False
    return True


# ------------------------------------------------------------------------------------------------------------------
# Per-tick processing (BLOONS phase, called by WS2)
# ------------------------------------------------------------------------------------------------------------------

def _dot_damage(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """One DoT tick: typeless damage (bypasses every immunity, ES §5.6) through engine.damage (WS3).
    ``damage_type=""`` means typeless (DAMAGE_TYPELESS)."""
    from bloonsim.engine.damage import apply_damage

    amount = int(st.params.get("Amount", 1))
    apply_damage(side, gd, ctx, row, amount, "", can_pop_all=True, source_tower=st.source_tower)


def _process_one(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``status->Process(dt)``. Returns True when the status expired this tick (it still contributes its speed)."""
    dt = ctx.dt
    expired = False
    rft = st.params.get("RangeFromTower")
    if rft is not None and st.source_tower is not None:
        src = side.towers.get(st.source_tower)
        if src is not None:
            dx = f32(float(side.bloons.x[row]) - src.x)
            dy = f32(float(side.bloons.y[row]) - src.y)
            r = f32(float(rft))
            if f32(f32(dx * dx) + f32(dy * dy)) > f32(r * r):
                return True
    if st.damage_rate > 0:
        st.dot_timer = f32(st.dot_timer + dt)
        thr = f32(st.damage_rate - NAPALM_RATE_EPSILON) if st.bit == _NAPALM else st.damage_rate
        if st.dot_timer >= thr:  # at most one tick of damage per frame; the remainder carries over
            st.dot_timer = f32(st.dot_timer - st.damage_rate)
            _dot_damage(side, gd, ctx, row, st)
    if not st.permanent:
        st.remaining = f32(st.remaining - dt)
        if st.remaining <= 0.0:
            expired = True
    return expired


def tick_statuses(side: "SideState", gd: "GameData", ctx: "StepContext", row: int) -> StatusTick:
    """Advance the statuses of one bloon (ascending bit), apply their DoT, expire them.

    Wave-1 seam default: ``NO_EFFECT`` when the bloon has no statuses."""
    bid = int(side.bloons.id[row])
    sts = side.bloons.statuses.get(bid)
    if not sts:
        return NO_EFFECT
    scales: list[float] = []
    expired: list[int] = []
    for bit in sorted(sts):
        st = sts[bit]
        if _process_one(side, gd, ctx, row, st):
            expired.append(bit)
        if st.speed_scale != 1.0:
            scales.append(st.speed_scale)
    for bit in expired:  # removed after contributing to this tick
        sts.pop(bit, None)
    stop = any(bit & _STOP_MASK for bit in sts)
    extra = DAMAGE_TYPE_FLAGS[FREEZE_EXTRA_IMMUNITY] if _ICE in sts else 0
    if not sts:
        side.bloons.statuses.pop(bid, None)
    if not scales and not stop and not extra:
        return NO_EFFECT
    factor = 1.0
    for k in scales:
        factor = f32(factor * k)
    return StatusTick(speed_factor=factor, stop=stop, extra_immunity=extra, speed_scales=tuple(scales))


def regrow_rate(side: "SideState", row: int) -> float:
    """Regrow timer rate: 1.0, 0.5 when glued, 0.0 when paused (Ice/Shred/MoveOnCurve/Vac/Misdirection).
    Wave-1 default 1.0 when the bloon has no statuses."""
    bid = int(side.bloons.id[row])
    sts = side.bloons.statuses.get(bid)
    if not sts:
        return 1.0
    if any(bit & _PAUSE_MASK for bit in sts):
        return 0.0
    if any(bit & _GLUE_MASK for bit in sts):
        return REGROW_GLUED_RATE
    return 1.0


def extra_immunity(side: "SideState", bloon_id: int) -> int:
    """Status-granted immunity bits (Freeze -> Piercing) for ``engine.damage.immunity_mask`` (WS3)."""
    sts = side.bloons.statuses.get(bloon_id)
    if sts and _ICE in sts:
        return DAMAGE_TYPE_FLAGS[FREEZE_EXTRA_IMMUNITY]
    return 0


def is_frozen(side: "SideState", bloon_id: int) -> bool:
    sts = side.bloons.statuses.get(bloon_id)
    return bool(sts) and _ICE in sts


def has_status(side: "SideState", bloon_id: int, name: str) -> bool:
    sts = side.bloons.statuses.get(bloon_id)
    return bool(sts) and STATUS_FLAGS[name] in sts


def damage_multiplier(side: "SideState", bloon_id: int) -> tuple[float, float] | None:
    """DamageMultiplier status ``(m, a)`` for ``CBloon::ApplyDamage`` step 2 (``d*m + a``), or None."""
    sts = side.bloons.statuses.get(bloon_id)
    if not sts:
        return None
    st = sts.get(STATUS_FLAGS["DamageMultiplier"])
    if st is None:
        return None
    return (float(st.params.get("Multiplier", st.params.get("Amount", 1.0))), float(st.params.get("Add", 0.0)))


def overkill_mode(side: "SideState", bloon_id: int) -> str | None:
    """"MultiLayerDamage" / "RBEDamage" when the bloon carries an overkill status (WS2 reads it at pop together with
    ``BloonTable.overflow``), else None."""
    sts = side.bloons.statuses.get(bloon_id)
    if not sts:
        return None
    for name in OVERKILL_STATUSES:
        if STATUS_FLAGS[name] in sts:
            return name
    return None


# ------------------------------------------------------------------------------------------------------------------
# Application
# ------------------------------------------------------------------------------------------------------------------

def _add_instance(side: "SideState", bid: int, inst: StatusInstance, *, allow_override: bool) -> bool:
    """``CBloon::AddStatusEffect``: one per type; re-application resets the time only with
    AllowTimeRemainingOverride (it may shorten), otherwise the new effect is discarded."""
    sts = side.bloons.statuses.setdefault(bid, {})
    cur = sts.get(inst.bit)
    if cur is not None:
        if allow_override and not inst.permanent:
            cur.remaining = inst.remaining
            cur.permanent = False
            return True
        return False
    sts[inst.bit] = inst
    return True


def apply_status(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, task: "TaskSpec",
                 *, source_tower: int | None, source_player: int, modifier_snapshot: tuple[Any, ...] = ()) -> bool:
    """Apply a StatusEffect task to one bloon; returns False if immune, discarded or the chance roll failed."""
    from bloonsim.engine.modifiers import flag_from_snapshot

    p = task.params
    name = p.get("Status") or ""
    if not name:
        return False  # placeholder filled in by an upgrade
    bit = STATUS_FLAGS.get(name)
    if bit is None:
        ctx.report_unimplemented(f"status:{name}")
        return False
    if name in _MOTION_UNIMPLEMENTED:
        ctx.report_unimplemented(f"status:{name}")
    if p.get("Kill"):
        ctx.report_unimplemented("StatusEffect.Kill")
        return False
    if p.get("DiminishingReturnsMult") is not None and ctx.unknowns.diminishing_returns is None:
        ctx.report_unknown("diminishing_returns", name)
    if p.get("PercentageChance") is not None and name not in _CHANCE_ROLLED:
        if ctx.unknowns.percentage_chance_other_statuses != "ignore":
            ctx.report_unknown("percentage_chance_other_statuses", name)
    bid = int(side.bloons.id[row])
    type_name = _bloon_type_name(gd, side, row)
    bdef = gd.bloons[type_name]
    can_pop_all = bool(p.get("CanPopAllBloons", False)) or flag_from_snapshot(modifier_snapshot, "CanPopAllBloons",
                                                                               False)
    force = (can_pop_all and not bdef.is_moab_class) or bool(p.get("IgnoreImmunity", False))
    if name in bdef.status_immunity and not force:
        return False
    if not _filter_ok(p.get("TargetingFilter"), type_name, side.bloons.statuses.get(bid)):
        return False
    if bit & _OVERKILL_MASK:
        return _apply_overkill(side, bid, row, bit, p, source_tower, source_player)

    raw_dur = p.get("Duration")
    permanent = raw_dur is None or float(raw_dur) < 0
    duration = -1.0 if permanent else f32(float(raw_dur))
    speed = f32(float(p.get("SpeedScale", 1.0)))
    if not permanent:
        if name == "CrippleMOAB" and type_name == "ZOMG":
            duration = f32(duration * CRIPPLE_ZOMG_DURATION_MULT)
        if name in ("StrongGlueTop", "StrongGlueBottom") and bdef.is_moab_class:
            duration = f32(duration * STRONG_GLUE_MOAB_DURATION_MULT)
    if name in ("StrongGlueTop", "StrongGlueBottom") and bdef.is_moab_class:
        table = ctx.unknowns.strong_glue_moab_speed_mult
        if table is None or type_name not in table:
            ctx.report_unknown("strong_glue_moab_speed_mult", type_name)
        else:
            speed = f32(speed * float(table[type_name]))
    inst = StatusInstance(
        bit=bit, remaining=duration, layers_left=int(p.get("NumPersists", -1)), speed_scale=speed,
        damage_rate=f32(float(p.get("DamageRate", -1.0))), dot_timer=f32(float(p.get("InitialTimer", 0.0))),
        source_tower=source_tower, source_player=source_player,
        params={k: v for k, v in p.items() if k not in ("Tasks",)}, permanent=permanent,
        duration=duration,
    )
    return _add_instance(side, bid, inst, allow_override=bool(p.get("AllowTimeRemainingOverride", False)))


def _apply_overkill(side: "SideState", bid: int, row: int, bit: int, p: Mapping[str, Any],
                    source_tower: int | None, source_player: int) -> bool:
    """MultiLayerDamage / RBEDamage (ES §3.4, §5.7): a 0-duration status carries the overkill only when applied
    *after* the Damage task of the hit (INFERRED from ``CMultiLayerDamageEffect::Apply``). The overflow is recorded in
    ``BloonTable.overflow`` for WS2's pop; the status lasts until that pop (one layer)."""
    health = float(side.bloons.health[row])
    if health > 0.0:
        return False
    side.bloons.overflow[bid] = -health
    inst = StatusInstance(bit=bit, remaining=-1.0, layers_left=1, source_tower=source_tower,
                          source_player=source_player, params=dict(p), permanent=True)
    sts = side.bloons.statuses.setdefault(bid, {})
    sts[bit] = inst
    return True


# ------------------------------------------------------------------------------------------------------------------
# Pops (called by WS2)
# ------------------------------------------------------------------------------------------------------------------

def _copy_for_child(st: StatusInstance, ctx: "StepContext | None") -> StatusInstance:
    new = dataclasses.replace(st, params=dict(st.params))
    if st.bit == _SPEED_BOOST and not st.permanent:
        mode = ctx.unknowns.bloon_boost_child_copy if ctx is not None else "full_duration"
        if mode == "full_duration":
            new.remaining = st.duration  # CModifySpeedStatusEffect::GetCopy resets the remaining time
    return new


def on_pop(side: "SideState", parent_id: int, child_ids: list[int], *, gd: "GameData | None" = None,
           ctx: "StepContext | None" = None) -> None:
    """ClearStatusEffects + copy the survivors to the children (called by engine.bloons, WS2).
    Wave-1 seam default: nothing to do when the parent had no statuses.

    Pass ``gd`` so the children's StatusImmunity and the status TargetingFilter are honoured (without it every
    survivor is copied)."""
    sts = side.bloons.statuses.get(parent_id)
    if not sts:
        return
    survivors: list[StatusInstance] = []
    for bit in sorted(sts):
        st = sts[bit]
        if bit & _OVERKILL_MASK:
            continue  # consumed by this pop
        if st.layers_left == -1:
            survivors.append(st)
        elif st.layers_left - 1 > 0:
            survivors.append(dataclasses.replace(st, layers_left=st.layers_left - 1, params=dict(st.params)))
    side.bloons.statuses.pop(parent_id, None)
    side.bloons.overflow.pop(parent_id, None)
    if not survivors:
        return
    for cid in child_ids:
        type_name = None
        bdef = None
        if gd is not None:
            row = side.bloons.row_of(cid)
            type_name = _bloon_type_name(gd, side, row)
            bdef = gd.bloons[type_name]
        for st in survivors:
            name = status_name(st.bit)
            if bdef is not None:
                force = bool(st.params.get("IgnoreImmunity", False))
                if name in bdef.status_immunity and not force:
                    continue
                if not _filter_ok(st.params.get("TargetingFilter"), type_name or "", None):
                    continue
            _add_instance(side, cid, _copy_for_child(st, ctx), allow_override=False)


# ------------------------------------------------------------------------------------------------------------------
# Spawn modifiers (Bloon Boost etc.; ES §8.3, §9.3). Called by WS2.
# ------------------------------------------------------------------------------------------------------------------

def tick_spawn_modifiers(side: "SideState", dt: float) -> None:
    """Spawn-modifier upkeep (``CBloonManager::Process`` step 1): ``if remaining > 0: remaining -= dt`` else remove.
    The test is "> 0 before subtracting", so a modifier lives one tick past zero."""
    keep = []
    for m in side.spawn_modifiers:
        if m.remaining > 0.0:
            m.remaining = f32(m.remaining - dt)
            keep.append(m)
    side.spawn_modifiers[:] = keep


def _modifier_applies(m: "SpawnModifierInstance", type_name: str, sent: bool) -> bool:
    if m.persists == 0:
        return False
    if m.affects & SPAWN_MODIFIER_AFFECTS_FLAGS["PlayerSent"] and not sent:
        return False
    return _filter_ok(m.params.get("TargetingFilter"), type_name, None)


def apply_spawn_modifiers(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, *, sent: bool) -> None:
    """``CBloonManager::Add`` (0x1001097ba-0x100109838): a sent bloon that spawns while a spawn modifier is alive gets
    ``CModifySpeedStatusEffect(BloonSpeedBoost, xSpeedMultiplier, duration = RemainingTime, layers = AffectsChildren ?
    -1 : 1)``. Bloons already on the track are never touched. Health multipliers are WS2's (``initial_health``)."""
    if not side.spawn_modifiers:
        return
    bid = int(side.bloons.id[row])
    type_name = _bloon_type_name(gd, side, row)
    for m in side.spawn_modifiers:
        if not _modifier_applies(m, type_name, sent):
            continue
        if m.speed_multiplier != 1.0:
            rem = f32(m.remaining)
            inst = StatusInstance(bit=_SPEED_BOOST, remaining=rem, layers_left=-1 if m.affects_children else 1,
                                  speed_scale=f32(m.speed_multiplier), source_player=m.owner_player,
                                  params={"source": m.source, "modifier": m.id}, duration=rem)
            _add_instance(side, bid, inst, allow_override=False)
        if m.persists > 0:
            m.persists -= 1


def affects_flag(name: str) -> int:
    """``Affects`` string -> flag (only "PlayerSent" = 4 exists in 6.24 data)."""
    return SPAWN_MODIFIER_AFFECTS_FLAGS.get(name, 0)


def is_moab_class_name(type_name: str) -> bool:
    from bloonsim.constants import MOAB_CLASS_MIN_FLAG

    return BLOON_TYPE_FLAGS.get(type_name, 0) >= MOAB_CLASS_MIN_FLAG
