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
#: Statuses whose behaviour is a movement/holding effect not described in ES (Vac / tornado / path motion).
#: [WS4b] BloonChipperSuck, ShredBloon and MoveOnCurve are implemented (ES §5.8).
_MOTION_UNIMPLEMENTED = frozenset({"MoveToPath", "TempestTornado", "VacStatus", "HoldBloon", "Misdirection"})
_SHRED = STATUS_FLAGS["ShredBloon"]
_CURVE = STATUS_FLAGS["MoveOnCurve"]
_SUCK = STATUS_FLAGS["BloonChipperSuck"]
_STUN = STATUS_FLAGS["Stun"]

# ---- [WS4b] engine flag bits kept in ``BloonTable.engine_flags`` (ES §5.8) ----
#: CBloon +0x2f8 set: no CBloon::Process (statuses, regrow, movement), skipped by targeting, collision and AoE.
BF_LOCKED = 0x1
#: CBloon +0x2f9 clear ("inactive"): skipped by targeting, collision and AoE (a shredding non-MOAB bloon).
BF_INACTIVE = 0x2
#: CBloon +0x2fa set: no movement this tick (shredding, MoveOnCurve).
BF_NOMOVE = 0x4
#: CShredBloon::Apply removes these statuses first (mask 0xC000031: Ice, MoveToPath, TempestTornado, VacStatus,
#: BloonChipperSuck).
_SHRED_CLEARS = 0xC000031
_F32_0_4 = f32(0.4)
_SHRED_EPS = f32(-0.0001)
_CURVE_DURATION = f32(0.8)
_CURVE_SAMPLES = 300
_TWO_M31 = 4.656613e-10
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

    Wave-1 seam default: ``NO_EFFECT`` when the bloon has no statuses.

    [WS4b] (``CBloon::Process`` @0x100173012, ES §5.8): a locked bloon (Bloonchipper grab) skips everything (no
    status ticks, no move). The walk follows the ``std::map`` order: an expired status runs its ``Remove`` before it
    is erased, and a status that ``Remove`` adds with a higher bit (ShredBloon -> MoveOnCurve) is processed in the
    same tick. ``BF_NOMOVE`` (read after the walk) stops movement."""
    b = side.bloons
    bid = int(b.id[row])
    fl = b.engine_flags.get(bid, 0) if b.engine_flags else 0
    if fl & BF_LOCKED:
        return StatusTick(stop=True)
    sts = b.statuses.get(bid)
    if not sts:
        return StatusTick(stop=True) if fl & BF_NOMOVE else NO_EFFECT
    scales: list[float] = []
    cur = -1
    while True:
        nxt = [k for k in sts if k > cur]
        if not nxt:
            break
        cur = min(nxt)
        st = sts[cur]
        if cur == _SHRED:
            expired = _shred_process(side, gd, ctx, row, st)
        elif cur == _CURVE:
            expired = _curve_process(side, gd, ctx, row, st)
        else:
            expired = _process_one(side, gd, ctx, row, st)
        if st.speed_scale != 1.0:
            scales.append(st.speed_scale)
        if expired:  # Remove() first, then erase; it contributed to this tick's speed
            _run_remove(side, gd, ctx, row, st)
            if sts.get(cur) is st:
                del sts[cur]
    # [CHECK] ES §3.1: expired statuses are erased (step 3) before the stop check (step 4), for Stun as for Ice; an
    # expired Stun used to stop the bloon one extra tick.
    stop = any(bit & _STOP_MASK for bit in sts)
    fl = b.engine_flags.get(bid, 0) if b.engine_flags else 0
    if fl & BF_NOMOVE:
        stop = True
    extra = DAMAGE_TYPE_FLAGS[FREEZE_EXTRA_IMMUNITY] if _ICE in sts else 0
    if not sts:
        b.statuses.pop(bid, None)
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
    if side.bloons.engine_flags and side.bloons.engine_flags.get(bid, 0) & BF_LOCKED:
        return 0.0  # [WS4b] CBloon::Process is skipped entirely while locked (the Regen status does not tick)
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
    if bit == _SHRED:
        inst = _new_shred(duration, f32(float(p.get("DamageRate", 0.0))), int(p.get("Amount", 1)),
                          bool(p.get("ShredsMultipleLayers", False)), source_tower, source_player)
    added = _add_instance(side, bid, inst, allow_override=bool(p.get("AllowTimeRemainingOverride", False)))
    if added and sts_has(side, bid, inst):
        _run_apply(side, gd, ctx, row, inst)
    return added


def sts_has(side: "SideState", bid: int, inst: StatusInstance) -> bool:
    """True when ``inst`` itself was inserted (not merged into an existing instance by a time override)."""
    sts = side.bloons.statuses.get(bid)
    return bool(sts) and sts.get(inst.bit) is inst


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
    if st.bit == _SHRED:
        return _shred_copy(st)
    if st.bit == _CURVE:
        return _curve_copy(st)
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
            new = _copy_for_child(st, ctx)
            if _add_instance(side, cid, new, allow_override=False) and gd is not None and ctx is not None:
                _run_apply(side, gd, ctx, side.bloons.row_of(cid), new)  # [WS4b] AddStatusEffect -> Apply()


#: [WS4b] identity marker: WS2 passes ``gd``/``ctx`` only to this implementation (not to test doubles of the seam)
on_pop_full = on_pop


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


# ------------------------------------------------------------------------------------------------------------------
# [WS4b] Engine flags, Remove hooks, RemoveStatusEffect (ES §5.8)
# ------------------------------------------------------------------------------------------------------------------

def bloon_flags(side: "SideState", bid: int) -> int:
    ef = side.bloons.engine_flags
    return ef.get(bid, 0) if ef else 0


def set_bloon_flags(side: "SideState", bid: int, *, on: int = 0, off: int = 0) -> None:
    ef = side.bloons.engine_flags
    v = (ef.get(bid, 0) | on) & ~off
    if v:
        ef[bid] = v
    else:
        ef.pop(bid, None)


def untouchable_mask(side: "SideState", rows: Any) -> Any:
    """Rows skipped by targeting, collision and AoE because of an engine flag: locked (+0x2f8 set) or inactive
    (+0x2f9 clear) (ES §4.3, §5.3, §5.5; ``GetBloonsInRange`` tests both, 0x100108db1-0x100108dd2)."""
    import numpy as np

    ef = side.bloons.engine_flags
    if not ef:
        return np.zeros(len(rows), dtype=np.bool_)
    ids = side.bloons.id[rows]
    bad = BF_LOCKED | BF_INACTIVE
    return np.fromiter((bool(ef.get(int(i), 0) & bad) for i in ids), dtype=np.bool_, count=len(rows))


def _run_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CStatusEffect::Apply`` (called by ``CBloon::AddStatusEffect`` on insertion)."""
    if st.bit == _SHRED:
        _shred_apply(side, gd, ctx, row, st)
    elif st.bit == _CURVE:
        _curve_apply(side, gd, ctx, row, st)


def _run_remove(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CStatusEffect::Remove`` (expiry in CBloon::Process, or RemoveStatusEffect)."""
    bit = getattr(st, "bit", None)
    if bit == _SHRED:
        _shred_remove(side, gd, ctx, row, st)
    elif bit == _CURVE:
        _curve_remove(side, gd, ctx, row, st)


def _remove_mask(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, mask: int) -> None:
    """``CBloon::RemoveStatusEffect(mask)`` @0x100172cb4: every status whose type is in ``mask`` runs ``Remove``
    and is erased (ascending bit)."""
    bid = int(side.bloons.id[row])
    sts = side.bloons.statuses.get(bid)
    if not sts:
        return
    for bit in sorted(k for k in sts if k & mask):
        st = sts.get(bit)
        if st is None:
            continue
        _run_remove(side, gd, ctx, row, st)
        if sts.get(bit) is st:
            del sts[bit]


def remove_status(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, name: str) -> None:
    """Hook for WS3's ``RemoveStatusEffect`` task: ``CBloon::RemoveStatusEffect`` of one type. Camo and Regen are
    WS2 columns (decamo clears ``camo``; Regen clears ``regrow``)."""
    b = side.bloons
    if name == "Camo":
        b.camo[row] = False
    elif name == "Regen":
        b.regrow[row] = False
    bit = STATUS_FLAGS.get(name)
    if bit is None:
        ctx.report_unimplemented(f"RemoveStatusEffect:{name}")
        return
    _remove_mask(side, gd, ctx, row, bit)


def _bloon_left_store(side: "SideState", bid: int) -> None:
    """``CBloonLeftStoreEvent``: every Bloonchipper store drops the bloon (``CBloonStore::HandleEvent``)."""
    for t in side.towers.values():
        for ws in t.weapons:
            if ws is None:
                continue
            store = ws.private.get("bloon_store")
            if store and bid in store:
                store[:] = [x for x in store if x != bid]


def _is_moab_row(gd: "GameData", side: "SideState", row: int) -> bool:
    return BLOON_TYPE_FLAGS[_bloon_type_name(gd, side, row)] >= 0x1000


def _speed_with_modifiers(side: "SideState", gd: "GameData", ctx: "StepContext", row: int) -> float:
    """``CBloon::GetBloonSpeedWithModifiers`` @0x100172a44: base speed through each status's speed scale, 0 when a
    stop status is present (no ZOMG floor, no late ramp)."""
    from bloonsim.engine.bloons import bloon_speed

    s = bloon_speed(gd, _bloon_type_name(gd, side, row), side.round.round)
    sts = side.bloons.statuses.get(int(side.bloons.id[row])) or {}
    stop = False
    for bit in sorted(sts):
        st = sts[bit]
        if st.speed_scale != 1.0:
            s = f32(s * st.speed_scale)
        if bit & _STOP_MASK:
            stop = True
    return 0.0 if stop else s


# ---- ShredBloon (CShredBloon, 0x1001bdb58-0x1001be61d) -------------------------------------------------------------

def _new_shred(duration: float, rate: float, amount: int, multi: bool, source_tower: int | None,
               source_player: int | None) -> StatusInstance:
    """``CShredBloon(duration, rate, amount, multi)``: 0x14 = 0x18 = duration, 0x98 = 0x9c = rate, timers 0."""
    return StatusInstance(
        bit=_SHRED, remaining=f32(duration), layers_left=-1, source_tower=source_tower, source_player=source_player,
        duration=f32(duration), damage_rate=-1.0,
        params={"rate0": f32(rate), "rate": f32(rate), "timer": 0.0, "elapsed": 0.0, "layers": 0,
                "amount": int(amount), "multi": bool(multi), "acc": 0.0, "expired": False})


def _shred_copy(st: StatusInstance) -> StatusInstance:
    """``CShredBloon::GetCopy``: a new effect (duration, original rate, current amount, multi) that keeps the
    remaining time (0x18); its Apply() then runs on the child."""
    p = st.params
    new = _new_shred(st.duration, p["rate0"], p["amount"], p["multi"], st.source_tower, st.source_player)
    new.remaining = st.remaining
    new.layers_left = st.layers_left
    return new


def _shred_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CShredBloon::Apply`` @0x1001bdda8: clear Ice/MoveToPath/Tornado/Vac/BloonChipperSuck; the bloon stops,
    is unlocked, inactive unless MOAB-class, and sits on the tower. Layer count and timing per type:
    rate > remaining -> 0 layers; Ceramic: trunc(health) layers of 1 damage, remaining = layers*rate; MOAB: 2 layers
    of 100, BFB/ZOMG: 6 layers of 65, with rate = max(rate, 0.4) and remaining = layers*rate; others: 1 layer,
    remaining = rate."""
    b = side.bloons
    bid = int(b.id[row])
    _remove_mask(side, gd, ctx, row, _SHRED_CLEARS)
    moab = _is_moab_row(gd, side, row)
    set_bloon_flags(side, bid, on=BF_NOMOVE | (0 if moab else BF_INACTIVE), off=BF_LOCKED | (BF_INACTIVE if moab else 0))
    tower = side.towers.get(st.source_tower) if st.source_tower is not None else None
    if tower is not None:
        b.x[row], b.y[row] = f32(tower.x), f32(tower.y)
    p = st.params
    rate0 = p["rate0"]
    if rate0 > st.remaining:
        p["layers"] = 0
        return
    flag = BLOON_TYPE_FLAGS[_bloon_type_name(gd, side, row)]
    if flag == BLOON_TYPE_FLAGS["Ceramic"]:
        layers = max(0, int(float(b.health[row])))  # cvttss2si: truncation
        p["layers"] = layers
        st.remaining = f32(f32(float(layers)) * rate0)
        p["amount"] = 1
    elif flag == BLOON_TYPE_FLAGS["MOAB"]:
        r = rate0
        if not (_F32_0_4 < r):
            p["rate"] = r = _F32_0_4
        p["layers"], p["amount"] = 2, 100
        st.remaining = f32(r + r)
    elif flag >= BLOON_TYPE_FLAGS["BFB"]:
        r = rate0
        if not (_F32_0_4 <= r):
            p["rate"] = r = _F32_0_4
        p["layers"], p["amount"] = 6, 65
        st.remaining = f32(r * f32(6.0))
    else:
        st.remaining = rate0
        p["layers"] = 1


def _shred_process(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``CShredBloon::Process`` @0x1001be28a. Returns the expired flag (+0x58)."""
    from bloonsim.engine.damage import apply_damage

    dt = ctx.dt
    b = side.bloons
    p = st.params
    st.remaining = f32(st.remaining - dt)
    p["elapsed"] = f32(p["elapsed"] + dt)
    if st.remaining < 0.0 and p["layers"] == 0:
        p["expired"] = True
    if p["rate"] >= 0.0 and not p["expired"] and p["layers"] != 0:
        p["timer"] = f32(p["timer"] + dt)
        if p["timer"] >= f32(p["rate"] + _SHRED_EPS):
            p["layers"] -= 1
            p["timer"] = f32(p["timer"] - p["rate"])
            moab = _is_moab_row(gd, side, row)
            if p["multi"] and not moab:
                _add_multilayer(side, gd, ctx, row, st)
            apply_damage(side, gd, ctx, row, int(p["amount"]), "Plasma", can_pop_all=False,
                         source_tower=st.source_tower)
            if (st.source_tower is not None and st.source_tower in side.towers and bool(b.popped[row]) and moab):
                p["layers"] = 0
                st.remaining = 0.0
    p["acc"] = f32(p["acc"] + f32(_speed_with_modifiers(side, gd, ctx, row) * dt))
    return bool(p["expired"])


def _add_multilayer(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``new CMultiLayerDamageEffect(false, 0, true)`` added before the shred damage (ShredsMultipleLayers). WS2's
    pop spends ``-health`` as the overflow. Flag +0x74: ``UnknownsConfig.shred_multilayer_flag74``."""
    bid = int(side.bloons.id[row])
    bit = STATUS_FLAGS["MultiLayerDamage"]
    type_name = _bloon_type_name(gd, side, row)
    if "MultiLayerDamage" in gd.bloons[type_name].status_immunity:
        return
    inst = StatusInstance(bit=bit, remaining=-1.0, layers_left=1, source_tower=st.source_tower,
                          source_player=st.source_player, permanent=True,
                          params={"flag_0x74": bool(ctx.unknowns.shred_multilayer_flag74)})
    _add_instance(side, bid, inst, allow_override=False)


def _shred_remove(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CShredBloon::Remove`` @0x1001be532 (not for a popped bloon): CBloonLeftStoreEvent; the bloon is unlocked and
    active again; BloonChipperSuck is removed and MoveOnCurve(0.8 s, MOAB-class ? 0.75 * distance accumulated while
    shredding : 0) is added (it carries the bloon back to the path)."""
    b = side.bloons
    if bool(b.popped[row]):
        return
    bid = int(b.id[row])
    _bloon_left_store(side, bid)
    set_bloon_flags(side, bid, off=BF_LOCKED | BF_INACTIVE)
    dist = f32(st.params["acc"] * f32(0.75)) if _is_moab_row(gd, side, row) else 0.0
    curve = _new_curve(dist, st.source_tower, st.source_player)
    _remove_mask(side, gd, ctx, row, _SUCK)
    if _add_instance(side, bid, curve, allow_override=False) and sts_has(side, bid, curve):
        _curve_apply(side, gd, ctx, row, curve)


def on_tower_removed(side: "SideState", tower_id: int) -> None:
    """``CShredBloon::HandleEvent(CTowerRemovedEvent)`` @0x1001be4e8: a shred whose tower is removed expires
    (layers 0, remaining 0); it is removed on the bloon's next Process (see ``chipper_release_without_tower``)."""
    for sts in side.bloons.statuses.values():
        st = sts.get(_SHRED)
        if st is not None and st.source_tower == tower_id:
            st.params["expired"] = True
            st.params["layers"] = 0
            st.remaining = 0.0


# ---- MoveOnCurve (CMoveOnCurveStatusEffect, 0x100185fb2-0x1001865ac) --------------------------------------------

def _new_curve(dist: float, source_tower: int | None, source_player: int | None) -> StatusInstance:
    return StatusInstance(bit=_CURVE, remaining=_CURVE_DURATION, layers_left=-1, source_tower=source_tower,
                          source_player=source_player, duration=_CURVE_DURATION,
                          params={"dist": f32(dist), "elapsed": 0.0, "curve": None, "expired": False})


def _curve_copy(st: StatusInstance) -> StatusInstance:
    """``GetCopy``: (duration, dist 0), remaining and elapsed copied; Apply() runs on the child."""
    new = _new_curve(0.0, st.source_tower, st.source_player)
    new.remaining = st.remaining
    new.params["elapsed"] = st.params["elapsed"]
    new.layers_left = st.layers_left
    return new


def _tower_rotation_deg(ctx: "StepContext", tower: Any) -> float:
    """CBaseTower rotation (+0xbc, degrees, 0 = up, clockwise) as set by ``CWeapon::RotateToFaceTarget``
    (``UnknownsConfig.move_on_curve_tower_rotation``)."""
    import math

    mode = ctx.unknowns.move_on_curve_tower_rotation
    if mode != "weapon_aim":
        ctx.report_unknown("move_on_curve_tower_rotation", mode)
    ws = next((w for w in tower.weapons if w is not None), None)
    return f32(math.degrees(ws.aim_angle) % 360.0) if ws is not None else 0.0


def _curve_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CMoveOnCurveStatusEffect::Apply`` @0x10018610a. With a user tower: the bloon's path distance += dist; the
    end point is the path position there; two tower-RNG (MINSTD) draws give r1 = lerp(60, 100, u1) and
    a = lerp(-40, 40, u2) (u = state * 2^-31); control points P0 = tower + 30 * dir(rot + 90),
    P1 = tower + sqrt(r1^2 + 25) * dir(rot + 90 + a), P2 = P3 = end (dir(deg) = (cos, sin), y down). The bloon is
    placed at curve(elapsed / 0.8) and stops (+0x2fa)."""
    import math

    from bloonsim.engine.bloons import field_routes
    from bloonsim.rng import minstd_next

    b = side.bloons
    bid = int(b.id[row])
    p = st.params
    tower = side.towers.get(st.source_tower) if st.source_tower is not None else None
    if tower is not None:
        nd = f32(float(b.distance[row]) + p["dist"])
        _remove_mask(side, gd, ctx, row, _SUCK)
        route = field_routes(side, gd, ctx)[int(b.route[row])]
        ex, ey = route.position_at(nd)
        b.distance[row] = nd
        tower.rng_state = minstd_next(tower.rng_state)
        u1 = f32(f32(float(tower.rng_state)) * _TWO_M31)
        r1 = f32(f32(60.0) + f32(f32(40.0) * u1))
        tower.rng_state = minstd_next(tower.rng_state)
        u2 = f32(f32(float(tower.rng_state)) * _TWO_M31)
        a = f32(f32(-40.0) + f32(f32(80.0) * u2))
        rot = _tower_rotation_deg(ctx, tower)
        ang1 = math.radians(f32(f32(f32(rot + 180.0) - 90.0) + a))
        ang2 = math.radians(f32(f32(180.0 + rot) - 90.0))
        rad1 = f32(math.sqrt(f32(f32(r1 * r1) + 25.0)))
        tx, ty = f32(tower.x), f32(tower.y)
        p0 = (f32(tx + f32(30.0 * f32(math.cos(ang2)))), f32(ty + f32(30.0 * f32(math.sin(ang2)))))
        p1 = (f32(tx + f32(rad1 * f32(math.cos(ang1)))), f32(ty + f32(rad1 * f32(math.sin(ang1)))))
        end = (f32(ex), f32(ey))
        p["curve"] = (p0, p1, end, end)
        b.x[row], b.y[row] = curve_point(p["curve"], f32(p["elapsed"] / _CURVE_DURATION))
    elif ctx.unknowns.chipper_release_without_tower != "stay_in_place":
        ctx.report_unknown("chipper_release_without_tower", ctx.unknowns.chipper_release_without_tower)
    set_bloon_flags(side, bid, on=BF_NOMOVE)


def _curve_process(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``CMoveOnCurveStatusEffect::Process`` @0x100186500: remaining -= dt, elapsed += dt, expired when remaining < 0;
    position = curve(elapsed / 0.8)."""
    p = st.params
    st.remaining = f32(st.remaining - ctx.dt)
    p["elapsed"] = f32(p["elapsed"] + ctx.dt)
    if st.remaining < 0.0:
        p["expired"] = True
    if p["curve"] is not None:
        b = side.bloons
        b.x[row], b.y[row] = curve_point(p["curve"], f32(p["elapsed"] / _CURVE_DURATION))
    return bool(p["expired"])


def _curve_remove(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``Remove`` @0x100186562 (expired and not popped only): drop BloonChipperSuck, clear +0x2fa (moves again; the
    position comes back from the path distance on this tick's move)."""
    b = side.bloons
    if bool(b.popped[row]) or not st.params.get("expired"):
        return
    _remove_mask(side, gd, ctx, row, _SUCK)
    set_bloon_flags(side, int(b.id[row]), off=BF_NOMOVE)


def _bezier(c: tuple[tuple[float, float], ...], t: float) -> tuple[float, float]:
    """``CCubicBezier::GetValue_internal`` @0x100706266 (float32, the binary's operation order)."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = c
    u = f32(1.0 - t)
    u2 = f32(u * u)
    u3 = f32(u2 * u)
    t2 = f32(t * t)
    t3 = f32(t2 * t)
    out = []
    for p0, p1, p2, p3 in ((x0, x1, x2, x3), (y0, y1, y2, y3)):
        s1 = f32(f32(u3 * p0) + f32(f32(f32(3.0 * p1) * t) * u2))
        s2 = f32(f32(u * f32(t2 * f32(3.0 * p2))) + s1)
        out.append(f32(f32(t3 * p3) + s2))
    return out[0], out[1]


def curve_point(c: tuple[tuple[float, float], ...], t: float) -> tuple[float, float]:
    """``CCubicBezier::GetValue`` -> ``GetPointAtValue`` @0x1007061f0: a 300-entry cache of B(i/300), i = 0..299;
    index = trunc(299 * clamp(t, 0, 1)); no interpolation."""
    t = min(max(t, 0.0), 1.0)
    idx = int(f32((_CURVE_SAMPLES - 1) * t))
    return _bezier(c, f32(f32(float(idx)) / f32(float(_CURVE_SAMPLES))))
