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
#: [portP2] CApplyStatusEffectTask::Apply (vtable store @0x1003961c9) builds AbsoluteZero (0x20000) as a CIceStatusEffect with the
#: CAbsoluteZeroStatusEffect vtable (Ice's Apply / Remove / Process; own GetType and GetCopy): it stops the bloon (+0x10),
#: adds Piercing immunity, expires IceShards on its timeout and ViralFrost on its Remove, like Ice.
_ABSZERO = STATUS_FLAGS["AbsoluteZero"]
_STOP_MASK = sum(STATUS_FLAGS[n] for n in STATUS_STOP) | _ABSZERO
_GLUE_MASK = sum(STATUS_FLAGS[n] for n in REGROW_GLUE_STATUSES)
#: [tv2-glue] statuses CApplyStatusEffectTask::Apply builds as CGlueStatusEffect (ctor calls @0x1003963d8 mask 2,
#: @0x10039679b / @0x100396a55 0x2000000000, @0x1003962ae / @0x100396aaa 0x4000000000)
_GLUE_CLASS_MASK = STATUS_FLAGS["Glue"] | STATUS_FLAGS["StrongGlueTop"] | STATUS_FLAGS["StrongGlueBottom"]
_PAUSE_MASK = sum(STATUS_FLAGS[n] for n in REGROW_PAUSE_STATUSES)
_ICE = STATUS_FLAGS["Ice"]
_NAPALM = STATUS_FLAGS["Napalm"]
_SPEED_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
#: [fix-sends] visual statuses of the spawn modifiers (engine.tasks.powers_bloon): no gameplay effect
_SPEED_FX = STATUS_FLAGS["BloonSpeedBoostEffect"]
_OVERKILL_MASK = sum(STATUS_FLAGS[n] for n in OVERKILL_STATUSES)
#: Statuses whose behaviour is a movement/holding effect not described in ES. [WS4b] BloonChipperSuck, ShredBloon
#: and MoveOnCurve are implemented (ES §5.8); [WS9] MoveToPath, TempestTornado, VacStatus, HoldBloon (ES §5.9).
_MOTION_UNIMPLEMENTED: frozenset[str] = frozenset()
#: [WS9] CApplyStatusEffectTask::Apply @0x100395b16 has no branch for these types: nothing is created and no RNG is
#: drawn (Misdirection is a marker added only by CTransferGameTask; 0x40000000 is the DR bookkeeping status).
_NO_APPLY_BRANCH = frozenset({"Misdirection", "DiminishingReturns"})
_MTP = STATUS_FLAGS["MoveToPath"]
_TORNADO = STATUS_FLAGS["TempestTornado"]
_VAC = STATUS_FLAGS["VacStatus"]
_HOLD = STATUS_FLAGS["HoldBloon"]
_DR = STATUS_FLAGS["DiminishingReturns"]
#: [seg-b] CFoamStatusEffect::GetType @0x1001bd31c and CSignalFlareStatusEffect::GetType @0x1001f26b8 both return
#: 0x10000: a Foam status lives under the SignalFlare type (one effect per type).
_FOAM_TYPE = STATUS_FLAGS["SignalFlare"]
_MOC_BIT = STATUS_FLAGS["MoveOnCurve"]
#: [WS9] CMoveToPathStatusEffect(mask 0x43, (min, max), layer, speed): MoveToPath (0.6, 0.9) @0x100396534,
#: TempestTornado (0.4, 0.7) @0x100395e16; mask 0x43 = Ice | Glue | Stun (removed on Apply).
_MTP_CLEARS = 0x43
_MTP_RANGE = {_MTP: (f32(0.6), f32(0.9)), _TORNADO: (f32(0.4), f32(0.7))}
#: [WS9] u = f32(state) * 4.656612873e-10f (CApplyStatusEffectTask chance roll, SelectTargetLocation, CVac jitter).
_U_SCALE = f32(4.656612873e-10)
#: [WS9] CVacStatusEffect: pull / jitter speed 50 u/s, arrival when |d|^2 <= 5, ReleaseBloon ranges.
_VAC_SPEED = f32(50.0)
_VAC_ARRIVE_D2 = f32(5.0)
#: [WS9] StrongGlue on MOAB-class (CApplyStatusEffectTask::Apply): Top x1.33 (@0x100b1e2a4), Bottom x1.2
#: (@0x100b0dfc0); duration x0.5 for both.
_STRONG_GLUE_MOAB_SPEED = {"StrongGlueTop": f32(1.33), "StrongGlueBottom": f32(1.2)}
_SHRED = STATUS_FLAGS["ShredBloon"]
_CURVE = STATUS_FLAGS["MoveOnCurve"]
_SUCK = STATUS_FLAGS["BloonChipperSuck"]
_STUN = STATUS_FLAGS["Stun"]
#: + DazeEffect: CDazeStatusEffect::GetCopy @0x100184802 gives the copy remaining = duration
_MODIFY_SPEED_COPY_RESET = frozenset(STATUS_FLAGS[n] for n in (
    "Slow", "Permafrost", "AbsoluteZeroPermafrost", "MOABSlow", "Sabotage", "DazeEffect"))
#: CDazeStatusEffect ctor @0x1001844b4: CModifySpeedStatusEffect(0x2000000, speed 0.5, ...); SpeedScale is not passed
_DAZE = STATUS_FLAGS["DazeEffect"]
_DAZE_SPEED = f32(0.5)
_ICESHARDS = STATUS_FLAGS["IceShards"]
_VIRAL = STATUS_FLAGS["ViralFrost"]
#: [tv2-ice] CApplyStatusEffectTask::Apply: the status types built as a CWeaponStatusEffect around a Clone() of the
#: user tower's weapon slot: IceShards 0x200 -> slot 3 (0x100395cbf), ViralFrost 0x100 -> slot 4 (CViralFrostStatusEffect,
#: 0x100396462). (GlueOnTrack 0x4 -> slot 2, 0x100396304, is not routed here.)
_WEAPON_STATUS_SLOT = {_ICESHARDS: 3, _VIRAL: 4}
#: [tv2-ice] FireMode names in their LoadCategory order (strings 0x100b4f8fe-0x100b4f948): bit 1 << index.
_FIRE_MODE_NAMES = ("FireOnApply", "FireOnPop", "FireOnRemove", "FireNormal", "FireOnCommand", "FireOnLastPop",
                    "RemoveOnLastApply")
_FM_APPLY, _FM_POP, _FM_REMOVE, _FM_NORMAL, _FM_LASTPOP, _FM_REMOVE_LAST = 0x1, 0x2, 0x4, 0x8, 0x20, 0x40
#: [tv2-ice] CStatusEffect::CStatusEffect @0x1001f3294: duration = remaining = 2.0 (constant 0x100b10790); a
#: CWeaponStatusEffect never changes it (Process @0x1001f90c0 has no timer).
_STATUS_DEFAULT_DURATION = f32(2.0)
#: [tv2-ice] CViralFrostStatusEffect::FireWeapon @0x1001f845c: GetLastBloon(position, 8.0) (constant 0x100b10814).
_VIRAL_RADIUS = f32(8.0)

# ---- [WS4b] engine flag bits kept in ``BloonTable.engine_flags`` (ES §5.8) ----
#: CBloon +0x2f8 set: no CBloon::Process (statuses, regrow, movement), skipped by targeting, collision and AoE.
BF_LOCKED = 0x1
#: CBloon +0x2f9 clear ("inactive"): skipped by targeting, collision and AoE (a shredding non-MOAB bloon).
BF_INACTIVE = 0x2
#: CBloon +0x2fa set: no movement this tick (shredding, MoveOnCurve).
BF_NOMOVE = 0x4
#: The Piercing bit of the bloon's immunity mask +0x2a0 set by an Ice-class status: CIceStatusEffect::Apply
#: @0x1001daffa saves the bit (+0x1b9) and sets it; Remove @0x1001db20a clears it unless the saved bit was set. So the
#: bit is set while the status that found it clear is on the bloon: BF_PIERCE_ICE / BF_PIERCE_ABSZERO name that one.
BF_PIERCE_ICE = 0x8
BF_PIERCE_ABSZERO = 0x10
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
        # [portP2] CDamageOverTimeStatusEffect::Process @0x1000900d6: range >= 0 and a user tower: r = range, through
        # the tower's Mod.TargetRange when UseTowerRangeModifier (+0x80); beyond it the effect is marked expired and
        # the damage below still runs this tick
        src = side.towers.get(st.source_tower)
        r = f32(float(rft))
        if src is not None and r >= 0.0:
            if st.params.get("UseTowerRangeModifier"):
                from bloonsim.engine.modifiers import effective_value

                r = f32(effective_value(src, "TargetRange", r))
            dx = f32(float(side.bloons.x[row]) - src.x)
            dy = f32(float(side.bloons.y[row]) - src.y)
            if f32(f32(dx * dx) + f32(dy * dy)) > f32(r * r):
                expired = True
    if st.damage_rate > 0:
        st.dot_timer = f32(st.dot_timer + dt)
        thr = f32(st.damage_rate - NAPALM_RATE_EPSILON) if st.bit == _NAPALM else st.damage_rate
        if st.dot_timer >= thr:  # at most one tick of damage per frame; the remainder carries over
            st.dot_timer = f32(st.dot_timer - st.damage_rate)
            _dot_damage(side, gd, ctx, row, st)
    if st.bit == _SPEED_BOOST and not st.permanent and not st.remaining > 0.0:
        # [boost-stale] a BloonSpeedBoost made from a spawn modifier in its last upkeep tick (the modifier's remaining
        # already < 0, removed at its next upkeep) carries that remaining and is never stepped nor expired: battle_sands
        # trace 131921 field 0, Black 1697 spawned in frame 7379 with BloonSpeedBoost -0.01666 (its
        # BloonSpeedBoostEffect expires at once), still listed with -0.01666 and moving boosted 1.665 px a tick after
        # 7386. CModifySpeedStatusEffect::Process steps and expires only a positive remaining (INFERRED from the trace)
        return False
    if not st.permanent:
        st.remaining = f32(st.remaining - dt)
        if st.bit == _SPEED_FX or st.bit == _NAPALM:
            # [fix-sends] CParticleEffectStatusEffect::Process @0x1001fa93a: expired only when 0 > remaining (0x1001fab45);
            # [portP2] CNapalmStatusEffect::Process @0x1001ea00e likewise (`remaining < 0.0`)
            expired = st.remaining < 0.0
        elif st.remaining <= 0.0:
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
    stun_seen = False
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
        elif cur in (_MTP, _TORNADO):
            expired = _mtp_process(side, gd, ctx, row, st)
        elif cur == _VAC:
            expired = _vac_process(side, gd, ctx, row, st)
        elif cur == _DR:
            expired = _dr_process(st, ctx.dt)
        elif cur == _HOLD:
            expired = False  # CHoldBloon::Process is empty
        elif cur in _WEAPON_STATUS_SLOT:
            expired = _wse_process(side, gd, ctx, row, st)
        else:
            expired = _process_one(side, gd, ctx, row, st)
            if expired and (cur == _ICE or cur == _ABSZERO) and _ICESHARDS in sts:
                # [tv2-ice] CIceStatusEffect::Process @0x1001db2b2-0x1001db2c2: the timeout calls RemoveIceShards
                # (@0x1001db4a4: an IceShards effect is marked expired; it goes later in this same walk)
                sts[_ICESHARDS].params["wse"]["expired"] = True
        if st.speed_scale != 1.0:
            scales.append(st.speed_scale)
        if cur == _STUN:  # type 0x40 sets the stop register before the expiry test (@0x1001730b3)
            stun_seen = True
        if expired:  # Remove() first, then erase; it contributed to this tick's speed
            _run_remove(side, gd, ctx, row, st)
            if sts.get(cur) is st:
                del sts[cur]
    # [merge] The [CHECK] change (main 46b8e47: "expired statuses are erased before the stop check, for Stun as for
    # Ice") is REVERTED: CBloon::Process @0x100173012 sets its stop register r14 when the status type == 0x40 (Stun,
    # 0x1001730b3-0x1001730c0) *before* testing the expired flag +0x58 (0x1001730c4) and erasing it, and skips
    # UpdateMotion when r14 | bloon+0x2fa (0x10017319d). So a Stun stops the bloon on the tick it expires. Every
    # other stop comes from the live-status flag +0x10 (r15, 0x100173142), which only non-expired statuses reach.
    stop = stun_seen or any(bit & _STOP_MASK for bit in sts)
    # [WS9] a live status with its "stop path movement" flag (+0x10: MoveToPath / Tornado in flight, an attached Vac)
    # suppresses UpdateMotion; an expired one was erased above, so the arrival tick moves (CBloon::Process).
    if not stop and any(s.params.get("stop_path") for s in sts.values()):
        stop = True
    fl = b.engine_flags.get(bid, 0) if b.engine_flags else 0
    if fl & BF_NOMOVE:
        stop = True
    extra = _ice_piercing(fl, sts)
    if not sts:
        b.statuses.pop(bid, None)
    if not scales and not stop and not extra:
        return NO_EFFECT
    factor = 1.0
    for k in scales:
        factor = f32(factor * k)
    return StatusTick(speed_factor=factor, stop=stop, extra_immunity=extra, speed_scales=tuple(scales))


_REGEN_BIT = STATUS_FLAGS["Regen"]


def regen_high_bits(side: "SideState", row: int) -> int:
    """[regen-walk] The status bits above Regen (0x400) a bloon carries before its status walk: the walk is the
    ``std::map`` order, so ``CRegenStatusEffect::Process`` tests its pause / glue masks while every higher status of
    the tick start is still there (one expiring this tick, a MoveOnCurve at its end, still pauses), and after every
    lower one (Ice, Glue) has run and, if expired, been erased. Pass the value to :func:`regrow_rate`."""
    sts = side.bloons.statuses.get(int(side.bloons.id[row]))
    out = 0
    if sts:
        for bit in sts:
            if bit > _REGEN_BIT:
                out |= bit
    return out


def regrow_rate(side: "SideState", row: int, high_bits: int | None = None) -> float:
    """Regrow timer rate: 1.0, 0.5 when glued, 0.0 when paused (Ice/Shred/MoveOnCurve/Vac/Misdirection).
    Wave-1 default 1.0 when the bloon has no statuses. ``high_bits`` (:func:`regen_high_bits`, taken before the walk):
    the statuses above Regen are read from the tick start, the ones below from now (after the walk).

    [regen-walk] CONFIRMED by trace (e10_match15 battle_sands 155657 field 0, Red 1694: shredded at 11068, MoveOnCurve
    11069-11116 (remaining 0.0 at 11116, erased in the 11117 walk), regrows at 11171; the pause read after the walk ran
    the timer in 11117 and regrew it at 11170)."""
    bid = int(side.bloons.id[row])
    if side.bloons.engine_flags and side.bloons.engine_flags.get(bid, 0) & BF_LOCKED:
        return 0.0  # [WS4b] CBloon::Process is skipped entirely while locked (the Regen status does not tick)
    sts = side.bloons.statuses.get(bid)
    bits = 0
    if sts:
        for bit in sts:
            if high_bits is None or bit < _REGEN_BIT:
                bits |= bit
    if high_bits is not None:
        bits |= high_bits
    if not bits:
        return 1.0
    if bits & _PAUSE_MASK:
        return 0.0
    if bits & _GLUE_MASK:
        return REGROW_GLUED_RATE
    return 1.0


def _ice_piercing(fl: int, sts: Mapping[int, Any] | None) -> int:
    """The Piercing bit an Ice-class status set in +0x2a0 (:data:`BF_PIERCE_ICE`), while that status is on."""
    if sts and ((fl & BF_PIERCE_ICE and _ICE in sts) or (fl & BF_PIERCE_ABSZERO and _ABSZERO in sts)):
        return DAMAGE_TYPE_FLAGS[FREEZE_EXTRA_IMMUNITY]
    return 0


def extra_immunity(side: "SideState", bloon_id: int) -> int:
    """Status-granted immunity bits (Freeze -> Piercing) for ``engine.damage.immunity_mask`` (WS3)."""
    return _ice_piercing(bloon_flags(side, bloon_id), side.bloons.statuses.get(bloon_id))


def is_frozen(side: "SideState", bloon_id: int) -> bool:
    """``CProjectile::TaskCanDamageBloon`` @0x10041ab04's frozen test: the status mask +0x290 & 1 (an Ice status;
    AbsoluteZero's type is 0x20000)."""
    sts = side.bloons.statuses.get(bloon_id)
    return bool(sts) and _ICE in sts


#: [seg-a] CONFIRMED: status classes whose ``GetType`` (the key of the bloon's status map, one effect per type) is not
#: the bit of their name in the flag table: ``CFoamStatusEffect::GetType`` @0x1001bd31c returns 0x10000, the same type
#: as ``CSignalFlareStatusEffect::GetType`` @0x1001f26b8 (real trace btdb_20261017_030424 tick 30930: an Engineer foam
#: puddle gives ZOMG 3558 status type 0x10000).
STATUS_TYPE_BITS: dict[str, int] = {"Foam": STATUS_FLAGS["SignalFlare"]}
_FLARE_TYPE = STATUS_FLAGS["SignalFlare"]


def status_type_bit(name: str) -> int | None:
    """The status map key (``CStatusEffect::GetType``) of a StatusEffect name."""
    return STATUS_TYPE_BITS.get(name, STATUS_FLAGS.get(name))


def has_status(side: "SideState", bloon_id: int, name: str) -> bool:
    sts = side.bloons.statuses.get(bloon_id)
    return bool(sts) and status_type_bit(name) in sts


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
                 *, source_tower: int | None, source_player: int, modifier_snapshot: tuple[Any, ...] = (),
                 gone_tower: "GoneTower | None" = None) -> bool:
    """Apply a StatusEffect task to one bloon; returns False if immune, discarded or the chance roll failed.
    ``gone_tower``: the removed source tower (a task outliving its tower), kept as the status's user tower."""
    from bloonsim.engine.modifiers import flag_from_snapshot

    p = task.params
    name = p.get("Status") or ""
    if not name:
        return False  # placeholder filled in by an upgrade
    bit = status_type_bit(name)
    if bit is None:
        ctx.report_unimplemented(f"status:{name}")
        return False
    if name in _MOTION_UNIMPLEMENTED:
        ctx.report_unimplemented(f"status:{name}")
    if name in _NO_APPLY_BRANCH:
        return False  # [WS9] CONFIRMED: no CApplyStatusEffectTask branch (ES §5.9)
    if p.get("Kill") and not (bit & _OVERKILL_MASK):
        ctx.report_unimplemented("StatusEffect.Kill")
        return False
    if p.get("PercentageChance") is not None and name not in _CHANCE_ROLLED:
        if ctx.unknowns.percentage_chance_other_statuses != "ignore":
            ctx.report_unknown("percentage_chance_other_statuses", name)
    bid = int(side.bloons.id[row])
    type_name = _bloon_type_name(gd, side, row)
    bdef = gd.bloons[type_name]
    can_pop_all = bool(p.get("CanPopAllBloons", False)) or flag_from_snapshot(modifier_snapshot, "CanPopAllBloons",
                                                                               False)
    force = (can_pop_all and not bdef.is_moab_class) or bool(p.get("IgnoreImmunity", False))
    if not _filter_ok(p.get("TargetingFilter"), type_name, side.bloons.statuses.get(bid)):
        return False
    if bit in (_MTP, _TORNADO):
        # [WS9] the chance roll (tower RNG) comes before the immunity test of AddStatusEffect
        return _apply_move_to_path(side, gd, ctx, row, bit, p, source_tower, source_player, force,
                                   name in bdef.status_immunity)
    immune = name in bdef.status_immunity and not force
    has_dr = f32(float(p.get("DiminishingReturnsDur", 0.0) or 0.0)) > 0.0
    if immune and not has_dr:
        return False
    if bit in _WEAPON_STATUS_SLOT:
        # [tv2-ice] CWeaponStatusEffect / CViralFrostStatusEffect (CApplyStatusEffectTask::Apply 0x100395c73,
        # 0x100396420); then CBloon::AddStatusEffect (immunity, one per type, Apply on insertion)
        if immune:
            return False
        inst = _new_weapon_status(bit, p, source_tower, source_player)
        bid = int(side.bloons.id[row])
        added = _add_instance(side, bid, inst, allow_override=bool(p.get("AllowTimeRemainingOverride", False)))
        if added and sts_has(side, bid, inst):
            _run_apply(side, gd, ctx, row, inst)
        return added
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
        if table is not None and type_name in table:
            speed = f32(speed * float(table[type_name]))
        else:  # [WS9] CONFIRMED per status (CApplyStatusEffectTask::Apply 0x10039672c / 0x10039623f)
            speed = f32(speed * _STRONG_GLUE_MOAB_SPEED[name])
    if bit == _DAZE:
        speed = _DAZE_SPEED
    inst = StatusInstance(
        bit=bit, remaining=duration, layers_left=int(p.get("NumPersists", -1)), speed_scale=speed,
        damage_rate=f32(float(p.get("DamageRate", -1.0))), dot_timer=f32(float(p.get("InitialTimer", 0.0))),
        source_tower=source_tower, source_player=source_player,
        params={k: v for k, v in p.items() if k not in ("Tasks",)}, permanent=permanent,
        duration=duration,
    )
    if name == "CrippleMOAB" and type_name in _CRIPPLE_CAP:
        # CCrippleMOABEffect::Apply @0x1001d6a8c: remaining (+0x18) = minss(remaining, 2.0 on a BFB / 0.5 on a ZOMG)
        cap = _CRIPPLE_CAP[type_name]
        inst.remaining = inst.remaining if inst.remaining < cap else cap
    if bit == _SHRED:
        inst = _new_shred(duration, f32(float(p.get("DamageRate", 0.0))), int(p.get("Amount", 1)),
                          bool(p.get("ShredsMultipleLayers", False)), source_tower, source_player)
    elif bit == _VAC:
        inst = _new_vac(duration, int(p.get("NumPersists", -1)), source_tower, source_player)
    elif bit == _HOLD:
        inst.permanent = True  # CHoldBloon::Process is empty: it never expires by time (ES §5.9)
    elif name == "Foam":
        # [seg-b] CONFIRMED CApplyStatusEffectTask::Apply @0x100395c1d-0x100395c39: the Foam enum (0x80000) builds
        # CFoamStatusEffect() with no task values: CStatusEffect::CStatusEffect @0x1001f3294 stores duration = remaining
        # = 2.0f (+0x14/+0x18, constant @0x100b10790); CFoamStatusEffect::GetType @0x1001bd31c returns 0x10000 (the
        # SignalFlare type, the type the bloon's status map and mask use); Process @0x1001bd328 is empty, so it never
        # counts down or expires. Real trace wattle_resorts tick 30930: a ZOMG in a Cleansing Foam puddle carries
        # status type 0x10000 (vtable CFoamStatusEffect) with duration = remaining = 2.0 while it lives.
        inst = dataclasses.replace(inst, bit=_FOAM_TYPE, remaining=f32(2.0), duration=f32(2.0), permanent=True,
                                   layers_left=-1)
    if gone_tower is not None:
        inst.params["gone_tower"] = gone_tower
    if has_dr:
        if ctx.unknowns.diminishing_returns not in (None, "confirmed"):
            ctx.report_unknown("diminishing_returns", str(ctx.unknowns.diminishing_returns))
        if not _diminishing_returns(side, gd, ctx, row, inst, p):
            return False
    if immune:
        # [tv2-ice] CONFIRMED CApplyStatusEffectTask::Apply 0x1003967b2-0x10039697e runs the diminishing returns (the
        # DR status is added with force = true, 0x100396953) before CBloon::AddStatusEffect, whose immunity test
        # (0x100172b4a-0x100172b66) then drops the effect. So an immune bloon still gets the DR status and its count
        # (real trace wattle_resorts tick 11022: the ZOMG carries DiminishingReturns 1.5 after every freeze).
        return False
    if name == "CrippleMOAB":  # CApplyStatusEffectTask::Apply: RemoveStatusEffect(0x80) before the new effect (0x10039613d)
        _remove_mask(side, gd, ctx, row, bit)
    added = _add_instance(side, bid, inst, allow_override=bool(p.get("AllowTimeRemainingOverride", False)))
    if added and sts_has(side, bid, inst):
        _run_apply(side, gd, ctx, row, inst)
    return added


_CRIPPLE_CAP = {"BFB": f32(2.0), "ZOMG": f32(0.5)}  # CCrippleMOABEffect::Apply (@0x100b0f114 / @0x100b0daa8)


def _diminishing_returns(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, inst: StatusInstance,
                         p: Mapping[str, Any]) -> bool:
    """[WS9] CApplyStatusEffectTask::Apply 0x1003967b2-0x10039697e (ES §5.9), when DiminishingReturnsDur > 0:
    n = applications counted by the bloon's CDiminishingReturnsStatusEffect (0x40000000) for this type; n >= Max ->
    refused; the new remaining time is ``remaining * powf(Mult, n)``; an existing effect of the type that has at least
    that much time left wins (the new one is dropped, n unchanged); otherwise the old effect is removed
    (RemoveStatusEffect, whatever AllowTimeRemainingOverride says), the DR status is created if needed (force) and
    ``AddType(type, Dur)`` counts this application. Returns False when the new effect is dropped."""
    b = side.bloons
    bid = int(b.id[row])
    sts = b.statuses.get(bid) or {}
    dr_dur = f32(float(p.get("DiminishingReturnsDur", 0.0)))
    mult = f32(float(p.get("DiminishingReturnsMult", 1.0)))
    mx = int(p.get("DiminishingReturnsMax", 0))
    existing = sts.get(inst.bit)
    dr = sts.get(_DR)
    n = int(dr.params["counts"].get(inst.bit, 0)) if dr is not None else 0
    if n >= mx:
        return False
    if not inst.permanent:
        inst.remaining = f32(inst.remaining * f32(float(mult) ** n))
    if existing is not None and existing.remaining >= inst.remaining:
        return False
    _remove_mask(side, gd, ctx, row, inst.bit)
    if dr is None:
        dr = StatusInstance(bit=_DR, remaining=dr_dur, layers_left=1, duration=dr_dur,
                            params={"timers": {}, "counts": {}})
        _add_instance(side, bid, dr, allow_override=False)
    timers, counts = dr.params["timers"], dr.params["counts"]
    if inst.bit not in timers or dr_dur > timers[inst.bit]:
        timers[inst.bit] = dr_dur
    counts[inst.bit] = counts.get(inst.bit, 0) + 1
    if dr_dur > dr.remaining:
        dr.remaining = dr_dur
    if dr_dur > dr.duration:
        dr.duration = dr_dur
    return True


def _dr_process(st: StatusInstance, dt: float) -> bool:
    """[WS9] CDiminishingReturnsStatusEffect::Process @0x100677fa2: each type timer -= dt, erased (with its count)
    once below 0; its own remaining -= dt, expired at <= 0."""
    timers, counts = st.params["timers"], st.params["counts"]
    for t in sorted(timers):
        timers[t] = f32(timers[t] - dt)
        if timers[t] < 0.0:
            del timers[t]
            counts.pop(t, None)
    st.remaining = f32(st.remaining - dt)
    return st.remaining <= 0.0


def sts_has(side: "SideState", bid: int, inst: StatusInstance) -> bool:
    """True when ``inst`` itself was inserted (not merged into an existing instance by a time override)."""
    sts = side.bloons.statuses.get(bid)
    return bool(sts) and sts.get(inst.bit) is inst


def _apply_overkill(side: "SideState", bid: int, row: int, bit: int, p: Mapping[str, Any],
                    source_tower: int | None, source_player: int) -> bool:
    """MultiLayerDamage / RBEDamage (ES §3.4, §5.7): a 0-duration status carries the overkill only when applied
    *after* the Damage task of the hit (INFERRED from ``CMultiLayerDamageEffect::Apply``). The overflow is recorded in
    ``BloonTable.overflow`` for WS2's pop; the pop copies it to the children (:func:`_overkill_copy_apply`)."""
    health = float(side.bloons.health[row])
    cur = (side.bloons.statuses.get(bid) or {}).get(bit)
    if cur is not None:
        # [verify1] CBloon::AddStatusEffect @0x100172b26: one effect per type. A second one is discarded (no Apply);
        # with AllowTimeRemainingOverride the existing one gets remaining = duration and expired (+0x58) = 0, i.e.
        # it carries again. Real trace tick 6782: a Ceramic hit by a MultiLayer shot while alive (expired effect)
        # and then popped by a second one keeps the expired effect and its children get no overflow.
        if p.get("AllowTimeRemainingOverride") and not cur.permanent:
            cur.permanent = True
            cur.remaining = -1.0
            if health <= 0.0:
                side.bloons.overflow[bid] = -health
        return False
    if bit == STATUS_FLAGS["MultiLayerDamage"] and health >= 0.0:
        # [verify1] CMultiLayerDamageEffect::Apply @0x1001e92aa: health >= 0 and remaining <= 0 -> expired at once
        # (+0x58). It still sits in the bloon's status map (and mask) until that bloon's next CBloon::Process drops
        # expired effects, so it shows in this tick's frame only (real trace: BFB hit by a strafe, one frame) and
        # carries nothing into a later pop.
        # [seg-b] CONFIRMED the expired effect keeps its Kill flag (+0x74, set by the ctor @0x1006eb8bc whatever the
        # health): PopBloon @0x10010b188-0x10010b1fd tests mask bit 0x1000 and +0x74 only (no expired test), so a
        # pop later in the same tick (Bloon Trap: MultiLayerDamage Kill, then TrapBloon's ApplyDamage) makes no
        # children when -health > TrueRBE - maxHealth. Real trace wattle_resorts tick 33125: trapped Rainbows leave
        # no children.
        sts = side.bloons.statuses.setdefault(bid, {})
        if bit not in sts:
            params = dict(p)
            params["flag_0x74"] = bool(p.get("Kill", False))
            sts[bit] = StatusInstance(bit=bit, remaining=0.0, layers_left=1, source_tower=source_tower,
                                      source_player=source_player, params=params, duration=0.0)
        return False
    if health > 0.0:
        return False
    side.bloons.overflow[bid] = -health
    params = dict(p)
    if bit == STATUS_FLAGS["MultiLayerDamage"]:
        # [WS9] CMultiLayerDamageEffect(Kill, duration, RemoveOnPop) @0x1006eb8bc: +0x74 = Kill (no children when the
        # overflow exceeds their RBE, PopBloon @0x10010b1e1); +0x75 = RemoveOnPop (default true: the children drop
        # the copied effect, CBloonManager::Process @0x10010bb69).
        params["flag_0x74"] = bool(p.get("Kill", False))
    inst = StatusInstance(bit=bit, remaining=-1.0, layers_left=1, source_tower=source_tower,
                          source_player=source_player, params=params, permanent=True)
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
    if st.bit in (_MTP, _TORNADO):
        return _mtp_copy(st)
    if st.bit == _VAC:
        return _vac_copy(st)
    if st.bit in _WEAPON_STATUS_SLOT:
        return _wse_copy(st)
    new = dataclasses.replace(st, params=dict(st.params))
    if st.bit in _MODIFY_SPEED_COPY_RESET and not st.permanent and not (
            st.bit == STATUS_FLAGS["Sabotage"] and st.params.get("AllowTimeRemainingOverride")):
        # [tv2-ice] CONFIRMED CModifySpeedStatusEffect::GetCopy @0x1001e1d05-0x1001e1d24: the copy gets remaining =
        # duration unless its keep flag +0x84 is set; CApplyStatusEffectTask::Apply passes false for Slow
        # (0x1003965a3), Permafrost (0x100396087), AbsoluteZeroPermafrost (0x100396413), MOABSlow (0x100395f54) and
        # the task's AllowTimeRemainingOverride (+0x1fc) for Sabotage (0x100395ec1). Real trace wattle_resorts
        # tick 11607: the children of a slowed Lead get Slow 2.57 (the full duration), not the parent's remaining.
        new.remaining = st.duration
    if st.bit == _ABSZERO and not st.permanent:
        # [portP2] CAbsoluteZeroStatusEffect::GetCopy @0x1003971c4: a new Ice(duration, layers); layers and +0x1b9
        # copied, remaining not (Ice's GetCopy @0x1001db57a copies it): the copy has its full duration
        new.remaining = st.duration
    if st.bit & _GLUE_CLASS_MASK:
        # [tv2-glue] CONFIRMED CGlueStatusEffect::GetCopy @0x1001d894e: the copy is constructed with (duration +0x14,
        # speed +0x1d4, rate +0x1cc, timer 0.0: xorps xmm3 @0x1001d89ac), then remaining +0x18 is copied: a child's
        # DoT timer restarts at 0 (not the parent's remainder, not InitialTimer).
        new.dot_timer = f32(0.0)
    if st.bit == _SPEED_BOOST and not st.permanent:
        mode = ctx.unknowns.bloon_boost_child_copy if ctx is not None else "full_duration"
        if mode == "full_duration":
            new.remaining = st.duration  # CModifySpeedStatusEffect::GetCopy resets the remaining time
    if st.bit == _SPEED_FX:
        # [fix-sends] CParticleEffectStatusEffect::GetCopy @0x1001fa830: a new effect built with the parent's remaining
        # (+0x18) as its duration (ctor: duration = remaining). Swamp trace frame 1705: the Red 480 popped from the Blue
        # 308 gets BloonSpeedBoost 11.433342 (full) but BloonSpeedBoostEffect 7.533388 (the parent's remaining).
        new.duration = st.remaining
    return new


def _row_or_none(side: "SideState", bid: int) -> int | None:
    try:
        return side.bloons.row_of(bid)
    except KeyError:
        return None


def _clear_status_effects(side: "SideState", gd: "GameData | None", ctx: "StepContext | None", bid: int,
                          row: int | None, *, drop_all: bool) -> None:
    """[fix-popremove] CONFIRMED ``CBloon::ClearStatusEffects(bool keep_layers)`` @0x10017270c, in place on the
    bloon's status map:

    * pass 1, ascending type (@0x100172761-0x10017286e): every effect whose layer count +0x68 is not -1 loses a layer
      (``dec +0x6c``); one reaching 0 is collected, and with ``false`` (``drop_all``) every effect is collected.
    * pass 2, the collected types in ascending order (@0x100172881-0x100172904): looked up again (a ``Remove`` may
      have erased another one), ``Remove`` (vtable +0x28, @0x1001728bc), destroyed (+0x8), erased; the type bit is
      cleared from the mask +0x290.

    MultiLayerDamage (1000 layers in the game) and RBEDamage (-1) never reach 0 here (see :func:`on_pop`). Without
    ``gd``/``ctx``/``row`` the collected effects are erased without ``Remove``."""
    sts = side.bloons.statuses.get(bid)
    if not sts:
        return
    gone: list[int] = []
    for bit in sorted(sts):
        st = sts[bit]
        if not bit & _OVERKILL_MASK and st.layers_left != -1:
            st = dataclasses.replace(st, layers_left=st.layers_left - 1, params=dict(st.params))
            sts[bit] = st
            if st.layers_left <= 0:
                gone.append(bit)
                continue
        if drop_all:
            gone.append(bit)
    run = gd is not None and ctx is not None and row is not None
    for bit in gone:
        st = sts.get(bit)
        if st is None:
            continue
        if run:
            _run_remove(side, gd, ctx, row, st)  # type: ignore[arg-type]
        if sts.get(bit) is st:
            del sts[bit]


def on_delete(side: "SideState", bid: int, *, gd: "GameData | None" = None, ctx: "StepContext | None" = None) -> None:
    """[fix-popremove] CONFIRMED ``CBloonManager::DeleteBloon`` @0x10010ae58: SetToBeDeleted, queued for EmptyTrash,
    then (tail call @0x10010af68) ``ClearStatusEffects(false)``: every remaining effect loses a layer once more and
    runs ``Remove``, ascending type (:func:`_clear_status_effects`). Called for a popped bloon by
    ``RecursivePop`` @0x10010b05b (right after its PopBloon) and by ``CBloonManager::Process`` @0x10010bc08 (the
    top-level popped bloon after PopBloon + RecursivePop + RemoveOnPop; the old bloon after UpgradeBloon; a leaked
    bloon after CBloonEscapedEvent: not modelled, ES §3.3)."""
    b = side.bloons
    if b.statuses.get(bid):
        row = _row_or_none(side, bid) if gd is not None and ctx is not None else None
        _clear_status_effects(side, gd, ctx, bid, row, drop_all=True)
    b.statuses.pop(bid, None)


def on_pop(side: "SideState", parent_id: int, child_ids: list[int], *, gd: "GameData | None" = None,
           ctx: "StepContext | None" = None, delete: bool = True) -> None:
    """The status half of ``CBloonManager::PopBloon`` @0x10010b13c (called by engine.bloons, WS2): ClearStatusEffects
    and the copy of the survivors to the children; then (``delete``) the parent's ``DeleteBloon`` (:func:`on_delete`).
    Wave-1 seam default: nothing to do when the parent had no statuses.

    [fix-popremove] CONFIRMED order: ConstructChildren, CBloonPoppedEvent (0x10010b287); **no children: return**
    (0x10010b297, no ClearStatusEffects(true)); else ``ClearStatusEffects(true)`` (0x10010b2a5: a layer lost, 0 ->
    ``Remove`` + erase while the effect is still on the parent), then per child its placement, the overkill damage and
    the copy of the parent's remaining effects (0x10010b714-0x10010b80c). Then ``DeleteBloon`` runs
    ``ClearStatusEffects(false)`` on the parent: every survivor loses a layer again and runs ``Remove``. Only
    ``CWeaponStatusEffect::Remove`` @0x1001f9108 (FireOnPop / FireOnLastPop / FireOnRemove) acts beyond the popped bloon
    itself, and no 6.24 weapon uses those modes (IceShards: FireOnApply + RemoveOnLastApply; ViralFrost: FireNormal).
    engine.bloons passes ``delete=False`` for the top-level bloon of a RecursivePop and calls :func:`on_delete` after
    the recursion.

    Pass ``gd`` so the children's StatusImmunity and the status TargetingFilter are honoured (without it every
    survivor is copied); ``gd`` and ``ctx`` for the ``Remove`` calls."""
    sts = side.bloons.statuses.get(parent_id)
    if not sts:
        return
    vac = sts.get(_VAC)
    if vac is not None and gd is not None and ctx is not None and not vac.params.get("released"):
        # [WS9] PopBloon sends CBloonPoppedEvent (0x10010b287) before ClearStatusEffects: CVacStatusEffect::HandleEvent
        # @0x1001c59e6 releases the bloon (MoveToPath (1, 1) added to the parent, then copied to the children).
        prow = side.bloons.row_of(parent_id)
        if prow is not None:
            _vac_release(side, gd, ctx, prow, vac, (f32(1.0), f32(1.0)))
    shred = sts.get(_SHRED)
    if shred is not None and gd is not None:
        # CShredBloon::HandleEvent(CBloonPoppedEvent) @0x1001be48e: a MOAB-class bloon popped by any source ends its
        # shred (layers +0xa8 = 0, remaining +0x18 = 0) before the copy, so the children's copies spit them out
        prow = side.bloons.row_of(parent_id)
        if prow is not None and _is_moab_row(gd, side, prow):
            shred.params["layers"] = 0
            shred.remaining = 0.0
    survivors: list[StatusInstance] = []
    if child_ids:
        # [verify2] CONFIRMED: CBloon::ClearStatusEffects(true) @0x10017270c only drops an effect whose layer
        # counter +0x6c reaches 0. CMultiLayerDamageEffect has 1000 layers (ctor @0x1006eb8bc: +0x68 = +0x6c =
        # 1000), CRBEDamageEffect -1 (ctor @0x1004e404c): both survive and PopBloon copies them to every child
        # (GetCopy @0x1001e932c / @0x1004e416c, AddStatusEffect @0x10010b80c). See _overkill_copy_apply.
        prow = _row_or_none(side, parent_id) if gd is not None and ctx is not None else None
        _clear_status_effects(side, gd, ctx, parent_id, prow, drop_all=False)
        sts = side.bloons.statuses.get(parent_id) or {}
        survivors = [sts[bit] for bit in sorted(sts)]
    side.bloons.overflow.pop(parent_id, None)
    for cid in child_ids if survivors else ():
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
            if not _add_instance(side, cid, new, allow_override=False):
                continue
            if new.bit & _OVERKILL_MASK:
                _overkill_copy_apply(side, cid, new)
            elif gd is not None and ctx is not None:
                _run_apply(side, gd, ctx, side.bloons.row_of(cid), new)  # [WS4b] AddStatusEffect -> Apply()
    if delete:
        on_delete(side, parent_id, gd=gd, ctx=ctx)


def on_regrow(side: "SideState", old_id: int, new_id: int, *, gd: "GameData", ctx: "StepContext") -> None:
    """[fix-regrow] The status half of ``CBloonManager::UpgradeBloon`` @0x10010bd22 (the new bloon's row must be in the
    table):

    * ``ClearStatusEffects(true)`` on the old bloon (@0x10010be1f; body @0x10017270c): every effect whose layer count
      +0x68 is not -1 loses a layer (+0x6c); one reaching 0 runs ``Remove`` (vtable +0x28) and is erased, the others
      stay (the same rule as a pop, :func:`_clear_status_effects`).
    * @0x10010c07e-0x10010c0e1: for every survivor, ascending type, ``GetCopy`` (vtable +0x10) then
      ``AddStatusEffect(copy, false, false)`` on the new bloon (StatusImmunity mask +0x298, ``Apply`` on insertion).
      Unlike ``PopBloon`` (@0x10010b7bb) there is **no** TargetingFilter test, and the regen timer is not carried
      (``PopBloon`` copies +0xac to its first child only; ``CRegenStatusEffect::GetCopy`` zeroes it, @0x1001eab70).
    * [fix-popremove] then ``DeleteBloon`` of the old bloon (:func:`on_delete`): the survivors run ``Remove`` there.

    GetCopy is the per-type copy of ``_copy_for_child``: glue's DoT timer restarts at 0, Slow/BloonSpeedBoost get their
    full duration back, Napalm (@0x1001e9f82: remaining +0x18 and timer +0x22c) and DamageOverTime (@0x100090058:
    timer +0x78) keep their timers. Real trace mine_Arena_m1 tick 10043: a glued regrow Green regrows with its glue DoT
    timer at 0 (next layer at tick 10170, not 10069)."""
    b = side.bloons
    sts = b.statuses.get(old_id)
    if not sts:
        b.statuses.pop(old_id, None)
        return
    # ClearStatusEffects(true) @0x1001728bc: Remove() while the effect is still on the old bloon
    _clear_status_effects(side, gd, ctx, old_id, _row_or_none(side, old_id), drop_all=False)
    sts = b.statuses.get(old_id) or {}
    survivors = [sts[bit] for bit in sorted(sts)]
    row = b.row_of(new_id)
    type_name = _bloon_type_name(gd, side, row)
    bdef = gd.bloons[type_name]
    for st in survivors:
        if status_name(st.bit) in bdef.status_immunity and not bool(st.params.get("IgnoreImmunity", False)):
            continue
        new = _copy_for_child(st, ctx)
        if not _add_instance(side, new_id, new, allow_override=False):
            continue
        if new.bit & _OVERKILL_MASK:
            _overkill_copy_apply(side, new_id, new)
        else:
            _run_apply(side, gd, ctx, row, new)
    # [fix-popremove] CONFIRMED CBloonManager::Process deletes the old bloon right after UpgradeBloon (0x10010bbdb ->
    # DeleteBloon @0x10010bc08): ClearStatusEffects(false), so every survivor also runs Remove on the old (not popped)
    # bloon after the copies
    on_delete(side, old_id, gd=gd, ctx=ctx)


def _overkill_copy_apply(side: "SideState", cid: int, st: StatusInstance) -> None:
    """[verify2] ``Apply`` of a MultiLayerDamage / RBEDamage copy on a child. PopBloon @0x10010b5f0-0x10010b6fe deals
    the child its overflow damage *before* copying the statuses (@0x10010b714), so the copy sees the child's health
    after that damage: CMultiLayerDamageEffect::Apply @0x1001e92aa (remaining <= 0) and CRBEDamageEffect::Apply
    @0x1004e4110 expire it when health >= 0; a child the overflow killed keeps a live copy, so its own pop
    (RecursivePop, same tick) carries the rest of the overflow to the grandchildren. Real trace wattle_resorts
    tick 25223: Zebras at -4 under SpikeMines end as Blues (Black -3, Pink -2, Yellow -1, Green 0)."""
    row = side.bloons.row_of(cid)
    health = float(side.bloons.health[row])
    if not st.permanent and st.remaining > 0.0:
        # [pw-tower] a timed MultiLayerDamage (Camo Shred, Damage Boost: engine.tasks.powers_tower): GetCopy keeps
        # the remaining time (+0x18) and Apply expires it only when 0 >= remaining, so the child's copy stays live
        if health < 0.0:
            side.bloons.overflow[cid] = -health
    elif health < 0.0:
        st.permanent = True
        st.remaining = -1.0
        side.bloons.overflow[cid] = -health
    else:
        st.permanent = False
        st.remaining = 0.0  # expired (+0x58): erased by the child's next CBloon::Process


def remove_on_pop(side: "SideState", child_ids: list[int]) -> None:
    """[verify2] CBloonManager::Process @0x10010bb2a-0x10010bb74: after PopBloon + RecursivePop, every surviving
    child whose MultiLayerDamage has RemoveOnPop (+0x75; the task key "RemoveOnPop", default true: task ctor
    @0x1003958ea, read @0x1000b30fa) loses it (RemoveStatusEffect(0x1000); Remove() is empty)."""
    b = side.bloons
    bit = STATUS_FLAGS["MultiLayerDamage"]
    for cid in child_ids:
        sts = b.statuses.get(cid)
        if not sts or bit not in sts:
            continue
        if sts[bit].params.get("RemoveOnPop", True):
            del sts[bit]
            b.overflow.pop(cid, None)
            if not sts:
                b.statuses.pop(cid, None)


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
    elif st.bit in (_MTP, _TORNADO):
        _mtp_apply(side, gd, ctx, row, st)
    elif st.bit == _VAC:
        _vac_apply(side, gd, ctx, row, st)
    elif st.bit == _HOLD:
        # CHoldBloon::Apply @0x1001249b6: +0x2f9 = 0 (inactive), +0x2fa = 1 (no movement)
        set_bloon_flags(side, int(side.bloons.id[row]), on=BF_INACTIVE | BF_NOMOVE)
    elif st.bit in _WEAPON_STATUS_SLOT:
        _wse_apply(side, gd, ctx, row, st)
    elif st.bit == _ICE or st.bit == _ABSZERO:
        # CIceStatusEffect::Apply @0x1001daffa: +0x1b9 = the Piercing bit of +0x2a0, then the bit set
        bid = int(side.bloons.id[row])
        if not bloon_flags(side, bid) & (BF_PIERCE_ICE | BF_PIERCE_ABSZERO):
            set_bloon_flags(side, bid, on=BF_PIERCE_ICE if st.bit == _ICE else BF_PIERCE_ABSZERO)
    elif st.bit == _FLARE_TYPE:
        # [seg-a] CONFIRMED CSignalFlareStatusEffect::Apply @0x1001f265c: RemoveStatusEffect(0x800 Camo);
        # CFoamStatusEffect::Apply @0x1001bd29c: RemoveStatusEffect(0x800 Camo) then (0x400 Regen). Camo / Regen are
        # BloonTable columns in the sim (decamo / degrow).
        b = side.bloons
        b.camo[row] = False
        _remove_mask(side, gd, ctx, row, STATUS_FLAGS["Camo"])
        if (st.params or {}).get("Status") == "Foam":
            b.regrow[row] = False
            _remove_mask(side, gd, ctx, row, STATUS_FLAGS["Regen"])


def _run_remove(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CStatusEffect::Remove`` (expiry in CBloon::Process, or RemoveStatusEffect)."""
    bit = getattr(st, "bit", None)
    if bit == _SHRED:
        _shred_remove(side, gd, ctx, row, st)
    elif bit == _CURVE:
        _curve_remove(side, gd, ctx, row, st)
    elif bit in (_MTP, _TORNADO):
        # CMoveToPathStatusEffect::Remove @0x1001e29ba: +0x2fa = +0x2fb = 0, unconditionally
        set_bloon_flags(side, int(side.bloons.id[row]), off=BF_NOMOVE)
    elif bit == _HOLD:
        # CHoldBloon::Remove @0x100124a40: +0x2f9 = 1, +0x2fa = 0
        set_bloon_flags(side, int(side.bloons.id[row]), off=BF_INACTIVE | BF_NOMOVE)
    elif bit in _WEAPON_STATUS_SLOT:
        _wse_remove(side, gd, ctx, row, st)
    elif bit == _ICE or bit == _ABSZERO:
        # CIceStatusEffect::Remove @0x1001db20a: the Piercing bit cleared unless its Apply found it set
        # [tv2-ice] @0x1001db232-0x1001db27f: a ViralFrost effect on the bloon is marked
        # expired (real trace wattle_resorts tick 11727: bloon 138 loses ViralFrost the tick its freeze ends)
        set_bloon_flags(side, int(side.bloons.id[row]), off=BF_PIERCE_ICE if bit == _ICE else BF_PIERCE_ABSZERO)
        vir = (side.bloons.statuses.get(int(side.bloons.id[row])) or {}).get(_VIRAL)
        if vir is not None:
            vir.params["wse"]["expired"] = True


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
    """``CBloon::GetBloonSpeedWithModifiers`` @0x100172a44 (only caller CShredBloon::Process): base speed through
    each status's speed scale; 0 when a live status has its stop flag +0x10 (Ice after Apply, MoveToPath /
    TempestTornado from the ctor, Vac until released: the Ice / Stun bits and ``stop_path``; Stun's own scale is
    0.0). Bloon +0x2fb is not modelled: CShredBloon::Apply writes it 0 and only CMoveToPath clears it."""
    from bloonsim.engine.bloons import bloon_speed

    s = bloon_speed(gd, _bloon_type_name(gd, side, row), side.round.round)
    sts = side.bloons.statuses.get(int(side.bloons.id[row])) or {}
    stop = False
    for bit in sorted(sts):
        st = sts[bit]
        if st.speed_scale != 1.0:
            s = f32(s * st.speed_scale)
        if bit & _STOP_MASK or (st.params or {}).get("stop_path"):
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
    if "gone_tower" in p:  # [tv2-chipper] the copy keeps the (removed) user tower pointer
        new.params["gone_tower"] = p["gone_tower"]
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
    # [tv2-chipper] the user tower may be a sold one (GoneTower): a grab still returning when its chipper was sold
    # shreds at the sold tower's position (real trace wattle_resorts m1 tick 33222/33230, tower 662)
    tower = _user_tower(side, st)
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
    """``new CMultiLayerDamageEffect(false, 0, true)`` added before the shred damage (ShredsMultipleLayers,
    ``CShredBloon::Process`` @0x1001be28a). WS2's pop spends ``-health`` as the overflow. Flag +0x74:
    ``UnknownsConfig.shred_multilayer_flag74``. ``CBloon::AddStatusEffect`` @0x100172b26 runs its Apply
    (@0x1001e92aa: health >= 0 before the damage, remaining 0 -> expired at once): a pop in this tick still sees it (the
    mask bit), the bloon's next CBloon::Process erases it (bit 12, walked before ShredBloon's bit 23). In_ruins trace
    014836 t27465: the shredded Ceramic lists MultiLayerDamage for that one frame."""
    bid = int(side.bloons.id[row])
    bit = STATUS_FLAGS["MultiLayerDamage"]
    type_name = _bloon_type_name(gd, side, row)
    if "MultiLayerDamage" in gd.bloons[type_name].status_immunity:
        return
    inst = StatusInstance(bit=bit, remaining=0.0, layers_left=1, source_tower=st.source_tower,
                          source_player=st.source_player, duration=0.0,
                          params={"flag_0x74": bool(ctx.unknowns.shred_multilayer_flag74)})  # CONFIRMED False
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
    if "gone_tower" in st.params:
        curve.params["gone_tower"] = st.params["gone_tower"]
    _remove_mask(side, gd, ctx, row, _SUCK)
    if _add_instance(side, bid, curve, allow_override=False) and sts_has(side, bid, curve):
        _curve_apply(side, gd, ctx, row, curve)


@dataclass(slots=True)
class GoneTower:
    """[WS9] What a status still reads from a removed tower: the CTowerRemovedEvent leaves the object alive while a
    status references it (@0x1001f33dc; freed only when unreferenced, @0x10016d408), so its last position, rotation
    and RNG state stay usable (ES §5.8)."""

    id: int
    x: float
    y: float
    rng_state: int
    rotation_deg: float
    placement_radius: float = 0.0
    last_weapon_timer: float = 0.0


def _gone_tower(gd: "GameData | None", tower: Any) -> GoneTower:
    from bloonsim.engine.towers import tower_field

    pr = 0.0
    if gd is not None:
        try:
            pr = float(tower_field(gd, tower, "PlacementRadius", 0.0) or 0.0)
        except Exception:  # noqa: BLE001 - a test double tower
            pr = 0.0
    ws = [w for w in getattr(tower, "weapons", ()) if w is not None]
    return GoneTower(id=tower.id, x=f32(tower.x), y=f32(tower.y), rng_state=int(tower.rng_state),
                     rotation_deg=_game_rotation(tower), placement_radius=pr,
                     last_weapon_timer=float(ws[-1].timer) if ws else 0.0)


def _user_tower(side: "SideState", st: StatusInstance) -> Any:
    """The status's user tower: live, or the removed tower kept alive by the reference (``GoneTower``)."""
    if st.source_tower is None:
        return None
    t = side.towers.get(st.source_tower)
    if t is not None:
        return t
    return st.params.get("gone_tower")


def on_tower_removed(side: "SideState", tower_id: int, *, ctx: "StepContext | None" = None,
                     tower: Any = None, gone: "GoneTower | None" = None) -> None:
    """``CShredBloon::HandleEvent(CTowerRemovedEvent)`` @0x1001be4e8: a shred whose tower is removed expires
    (layers 0, remaining 0) and keeps its tower pointer; on the bloon's next Process its Remove adds the normal
    MoveOnCurve spit-out from the removed tower's last position, rotation and RNG (CONFIRMED, ES §5.8).
    [WS9] ``CVacStatusEffect::HandleEvent(CTowerRemovedEvent)`` @0x1001c5a46: the Vac expires and, if still attached,
    releases the bloon (MoveToPath (1, 1))."""
    gd = ctx.gd if ctx is not None else None
    if gone is None:
        gone = _gone_tower(gd, tower) if tower is not None else None
    for bid, sts in list(side.bloons.statuses.items()):
        for st in list(sts.values()):
            if st.source_tower != tower_id:
                continue
            if gone is not None:
                st.params["gone_tower"] = gone
            if st.bit == _SHRED:
                st.params["expired"] = True
                st.params["layers"] = 0
                st.remaining = 0.0
            elif st.bit == _VAC:
                st.params["expired"] = True
                if not st.params.get("released") and gd is not None and ctx is not None:
                    row = side.bloons.row_of(bid)
                    if row is not None and bool(side.bloons.alive[row]):
                        _vac_release(side, gd, ctx, row, st, (f32(1.0), f32(1.0)))


# ---- MoveToPath / TempestTornado (CMoveToPathStatusEffect 0x1001e25a8-0x1001e2a40; ES §5.9) ------------------------

def _tower_u(tower: Any) -> float:
    """One MINSTD step of the tower RNG, ``u = f32(state) * 4.656612873e-10f``."""
    from bloonsim.rng import minstd_next

    tower.rng_state = minstd_next(tower.rng_state)
    return f32(f32(float(tower.rng_state)) * _U_SCALE)


def _lerp(a: float, b: float, t: float) -> float:
    """``MATHS::lerp(a, b, t) = a + (b - a) * t`` (float32)."""
    return f32(a + f32(f32(b - a) * t))


def _new_mtp(bit: int, rng: tuple[float, float], speed: float, source_tower: int | None,
             source_player: int | None) -> StatusInstance:
    """``CMoveToPathStatusEffect(0x43, range, layer, speed)``: NumPersists -1 (never loses layers on pop), no timer,
    "stop path movement" set."""
    return StatusInstance(bit=bit, remaining=-1.0, layers_left=-1, source_tower=source_tower,
                          source_player=source_player, permanent=True,
                          params={"stop_path": True, "range": (f32(rng[0]), f32(rng[1])), "speed": f32(speed),
                                  "init": False, "pos": (0.0, 0.0), "target": (0.0, 0.0), "dir": (0.0, 0.0)})


def _apply_move_to_path(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, bit: int,
                        p: Mapping[str, Any], source_tower: int | None, source_player: int | None, force: bool,
                        immune: bool) -> bool:
    """CApplyStatusEffectTask::Apply MoveToPath (0x10) / TempestTornado (0x20) branches (0x100395dec / 0x10039650a):
    one tower-RNG step ``u``; the effect exists only if ``PercentageChance (default 1.0) >= u``. Duration is not
    passed. Then AddStatusEffect (immunity, one per type: a second one is dropped and Apply does not run again)."""
    tower = side.towers.get(source_tower) if source_tower is not None else None
    if tower is None:
        ctx.report_unknown("move_to_path_without_tower", status_name(bit))
        return False
    u = _tower_u(tower)
    if not (f32(float(p.get("PercentageChance", 1.0))) >= u):
        return False
    if immune and not force:
        return False
    inst = _new_mtp(bit, _MTP_RANGE[bit], 0.0, source_tower, source_player)
    bid = int(side.bloons.id[row])
    added = _add_instance(side, bid, inst, allow_override=False)
    if added and sts_has(side, bid, inst):
        _run_apply(side, gd, ctx, row, inst)
    return added


def _mtp_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CMoveToPathStatusEffect::Apply`` @0x1001e26da: first time, ``SelectTargetLocation`` @0x1001e2754 (one
    user-tower RNG step: distance = f32(lerp(min, max, u) * distance), written at once; target = the path position
    there; dir = normalize(target - pos)) and RemoveStatusEffect(Ice | Glue | Stun); then SetXY(pos)."""
    from bloonsim.engine.bloons import field_routes, hold_move_gap

    b = side.bloons
    p = st.params
    if not p["init"]:
        pos = (f32(float(b.x[row])), f32(float(b.y[row])))
        tower = _user_tower(side, st)
        if tower is None:
            ctx.report_unknown("move_to_path_without_tower", "SelectTargetLocation")
            target = pos
        else:
            u = _tower_u(tower)
            lo, hi = p["range"]
            f = _lerp(lo, hi, u)
            nd = f32(f * float(b.distance[row]))
            hold_move_gap(side, gd, ctx, row)
            b.distance[row] = nd
            route = field_routes(side, gd, ctx)[int(b.route[row])]
            tx, ty = route.position_at(nd)
            target = (f32(tx), f32(ty))
        p["pos"] = pos
        p["target"] = target
        p["dir"] = _norm2(f32(target[0] - pos[0]), f32(target[1] - pos[1]))
        p["init"] = True
        # @0x1001e26da: RemoveStatusEffect(+0x98) only on the first Apply (a pop child's copy keeps Ice/Glue/Stun)
        _remove_mask(side, gd, ctx, row, _MTP_CLEARS)
    b.x[row], b.y[row] = p["pos"]


def _norm2(dx: float, dy: float) -> tuple[float, float]:
    import math

    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        return f32(dx), f32(dy)
    return f32(dx / ln), f32(dy / ln)


def _mtp_process(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``CMoveToPathStatusEffect::Process`` @0x1001e28fe: speed 0 -> ``CBloon::GetBloonSpeed()`` (no statuses, no
    late ramp) stored in +0xa4, but THIS tick moves with the old speed 0: xmm2 (+0xa4) is saved around the call
    (0x1001e2925 / 0x1001e292e) and the motion multiplies the restored value (0x1001e2946). So a status created with
    speed 0 (Distraction, Tornado, and every GetCopy @0x1001e285e on a pop) holds the bloon still on its first Process
    (real trace swamp m1 slot 1 ticks 10102-10104). Then pos += (dir * speed) * dt; SetXY; arrival when
    ``(target - pos) . dir <= 0`` -> SetXY(target), expired. The JSON Duration is never used."""
    from bloonsim.engine.bloons import bloon_speed

    b = side.bloons
    p = st.params
    sp = p["speed"]
    if sp == 0.0:
        p["speed"] = f32(bloon_speed(gd, _bloon_type_name(gd, side, row), side.round.round))
    dx, dy = p["dir"]
    px = f32(p["pos"][0] + f32(f32(dx * sp) * ctx.dt))
    py = f32(p["pos"][1] + f32(f32(dy * sp) * ctx.dt))
    p["pos"] = (px, py)
    b.x[row], b.y[row] = px, py
    tx, ty = p["target"]
    if f32(f32(f32(tx - px) * dx) + f32(f32(ty - py) * dy)) <= 0.0:
        p["pos"] = (tx, ty)
        b.x[row], b.y[row] = tx, ty
        p["stop_path"] = False
        return True
    return False


def _mtp_copy(st: StatusInstance) -> StatusInstance:
    """``GetCopy`` @0x1001e285e: a new effect (range not copied, layer 2, speed 0), then copies +0x68, the status's
    own pos / target (+0x74..+0x83), dir (+0x84), initialised (+0x8c), clear mask (+0x98) and the user tower. The
    child's Apply skips SelectTargetLocation (no RNG) and SetXY's the child to the copied status pos (the parent's
    flight position, not the parent's bloon x/y); with speed 0 its first Process does not move it."""
    new = _new_mtp(st.bit, st.params["range"], 0.0, st.source_tower, st.source_player)
    for k in ("pos", "target", "dir", "init", "gone_tower"):
        if k in st.params:
            new.params[k] = st.params[k]
    new.layers_left = st.layers_left
    return new


# ---- VacStatus (CVacStatusEffect 0x1001c52ce-0x1001c5a90; ES §5.9) ------------------------------------------------

def _new_vac(duration: float, persists: int, source_tower: int | None, source_player: int | None) -> StatusInstance:
    return StatusInstance(bit=_VAC, remaining=f32(duration), layers_left=persists, source_tower=source_tower,
                          source_player=source_player, duration=f32(duration),
                          params={"stop_path": True, "v": (0.0, 0.0), "arrived": False, "released": False,
                                  "hold": 0.0, "expired": False})


def _vac_copy(st: StatusInstance) -> StatusInstance:
    """``GetCopy`` @0x1001c5780: ``CVac(duration, persists)`` with the remaining time and tower; the rest is fresh
    (its Apply recomputes the pull vector and hold time on the child)."""
    new = _new_vac(st.duration, st.layers_left, st.source_tower, st.source_player)
    new.remaining = st.remaining
    if "gone_tower" in st.params:
        new.params["gone_tower"] = st.params["gone_tower"]
    return new


def _vac_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CVacStatusEffect::Apply`` @0x1001c54f2: pull point = tower + normalize(bloon - tower) * 2 * PlacementRadius;
    RemoveStatusEffect(MoveOnCurve); remaining = max(0, Duration - timer of the tower's last weapon slot); hold = that
    (BFB: min(0.5 * Duration, it), ZOMG: min(0.25 * Duration, it)); hold 0 -> released at once (MoveToPath (1, 1));
    else remaining += 1.0."""
    from bloonsim.engine.towers import tower_field

    b = side.bloons
    p = st.params
    tower = _user_tower(side, st)
    if tower is None:
        return
    if isinstance(tower, GoneTower):
        p["expired"] = True
        return
    pr = f32(float(tower_field(gd, tower, "PlacementRadius", 0.0) or 0.0))
    n = _norm2(f32(float(b.x[row]) - tower.x), f32(float(b.y[row]) - tower.y))
    k = f32(f32(2.0) * pr)
    p["v"] = (f32(n[0] * k), f32(n[1] * k))
    _remove_mask(side, gd, ctx, row, _MOC_BIT)
    ws = [w for w in tower.weapons if w is not None]
    timer = float(ws[-1].timer) if ws else 0.0
    rem = f32(st.duration - f32(timer))
    if rem < 0.0:
        rem = f32(0.0)
    type_name = _bloon_type_name(gd, side, row)
    hold = rem
    if type_name == "BFB":
        hold = min(f32(f32(0.5) * st.duration), rem)
    elif type_name == "ZOMG":
        hold = min(f32(f32(0.25) * st.duration), rem)
    p["hold"] = f32(hold)
    if hold == 0.0:
        st.remaining = f32(0.0)
        p["expired"] = True
        _vac_release(side, gd, ctx, row, st, (f32(1.0), f32(1.0)))
        p["stop_path"] = False
    else:
        st.remaining = f32(rem + f32(1.0))


def _vac_release(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance,
                 rng: tuple[float, float]) -> None:
    """``ReleaseBloon(range)`` @0x1001c56dc: add MoveToPath(0x43, range, speed 50) on the same user tower (force,
    no override; its Apply draws one RNG step), detach, released = 1."""
    p = st.params
    bid = int(side.bloons.id[row])
    mtp = _new_mtp(_MTP, rng, _VAC_SPEED, st.source_tower, st.source_player)
    if "gone_tower" in p:
        mtp.params["gone_tower"] = p["gone_tower"]
    if _add_instance(side, bid, mtp, allow_override=False) and sts_has(side, bid, mtp):
        _mtp_apply(side, gd, ctx, row, mtp)
    p["released"] = True
    p["stop_path"] = False


def _vac_process(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``CVacStatusEffect::Process`` @0x1001c57f0: remaining and hold -= dt (expired at remaining < 0); released ->
    no stop; hold < 0 -> ReleaseBloon((0.95, 1.0)); else pull toward tower + v at 50 u/s until |d|^2 <= 5 (arrived,
    no move that tick), then jitter both axes by lerp(-1, 1, u) * 50 * dt (one tower-RNG step per tick)."""
    p = st.params
    if p["expired"]:
        return True
    dt = ctx.dt
    st.remaining = f32(st.remaining - dt)
    p["hold"] = f32(p["hold"] - dt)
    if st.remaining < 0.0:
        p["expired"] = True
    if p["released"]:
        p["stop_path"] = False
        return bool(p["expired"])
    if p["hold"] < 0.0:
        _vac_release(side, gd, ctx, row, st, (f32(0.95), f32(1.0)))
        return bool(p["expired"])
    tower = _user_tower(side, st)
    if tower is None:
        return bool(p["expired"])
    b = side.bloons
    tx = f32(tower.x + p["v"][0])
    ty = f32(tower.y + p["v"][1])
    if p["arrived"]:
        u = _tower_u(tower)
        f = f32(f32(_lerp(f32(-1.0), f32(1.0), u) * _VAC_SPEED) * dt)
        b.x[row], b.y[row] = f32(tx + f), f32(ty + f)
    else:
        dx, dy = f32(tx - float(b.x[row])), f32(ty - float(b.y[row]))
        if f32(f32(dx * dx) + f32(dy * dy)) > _VAC_ARRIVE_D2:
            n = _norm2(dx, dy)
            b.x[row] = f32(float(b.x[row]) + f32(f32(n[0] * _VAC_SPEED) * dt))
            b.y[row] = f32(float(b.y[row]) + f32(f32(n[1] * _VAC_SPEED) * dt))
        else:
            p["arrived"] = True
    return bool(p["expired"])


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
    if "gone_tower" in st.params:  # [tv2-chipper] the copy keeps the (removed) user tower pointer
        new.params["gone_tower"] = st.params["gone_tower"]
    return new


def _game_rotation(tower: Any) -> float:
    """The game's CBaseTower rotation (+0xbc): ``flags["rot_game"]`` (RadToDeg(atan2 wrapped to [0, 2pi)) + 90, so
    in [90, 450), as ``CWeapon::RotateToFaceTarget`` @0x10036cee6 and SetManualTargetPosition write it); an aircraft
    keeps the game value in ``rotation_deg`` (``aircraft.set_rotation``)."""
    fl = tower.flags
    if getattr(tower, "kind", "tower") != "aircraft" and "rot_game" in fl:
        return f32(float(fl["rot_game"]))
    return f32(float(fl.get("rotation_deg", 0.0)))


def _tower_rotation_deg(ctx: "StepContext", tower: Any) -> float:
    """CBaseTower rotation (+0xbc, degrees) as set by ``CWeapon::RotateToFaceTarget``
    (``UnknownsConfig.move_on_curve_tower_rotation``)."""
    import math

    if isinstance(tower, GoneTower):
        return f32(tower.rotation_deg)
    mode = ctx.unknowns.move_on_curve_tower_rotation
    if mode == "face_target":  # [WS9] CONFIRMED: CBaseTower+0xbc as written by CWeapon::RotateToFaceTarget
        # the game's value (mine trace 035532 t12798: Bloonchipper +0xbc read by the release curve)
        return _game_rotation(tower)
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

    from bloonsim.engine.bloons import field_routes, hold_move_gap
    from bloonsim.rng import minstd_next

    b = side.bloons
    bid = int(b.id[row])
    p = st.params
    tower = _user_tower(side, st)  # [WS9] a sold chipper's object stays alive while referenced (GoneTower)
    if isinstance(tower, GoneTower) and ctx.unknowns.chipper_release_without_tower != "curve_from_sold_tower":
        ctx.report_unknown("chipper_release_without_tower", ctx.unknowns.chipper_release_without_tower)
        tower = None
    if tower is not None:
        nd = f32(float(b.distance[row]) + p["dist"])
        _remove_mask(side, gd, ctx, row, _SUCK)
        route = field_routes(side, gd, ctx)[int(b.route[row])]
        ex, ey = route.position_at(nd)
        hold_move_gap(side, gd, ctx, row)
        b.distance[row] = nd
        tower.rng_state = minstd_next(tower.rng_state)
        u1 = f32(f32(float(tower.rng_state)) * _TWO_M31)
        r1 = f32(f32(60.0) + f32(f32(40.0) * u1))
        tower.rng_state = minstd_next(tower.rng_state)
        u2 = f32(f32(float(tower.rng_state)) * _TWO_M31)
        a = f32(f32(-40.0) + f32(f32(80.0) * u2))
        rot = _tower_rotation_deg(ctx, tower)
        # [exact] 0x100186293-0x1001863a0: MATHS::DegToRad (f32(f32(d * pi) / 180)) of the float32 angles, MATHS::cosf
        # / sinf, (cos, sin) * r + the tower's world position (GetXYConcat) in float32; the curve lives in world
        # coordinates (the end point is CPath::Move's world position) and the bloon's local position is world - origin
        from bloonsim.engine.aircraft import _deg_to_rad
        from bloonsim.engine.targeting import field_origin

        ox, oy = field_origin(side)
        ang1 = _deg_to_rad(f32(f32(f32(rot + 180.0) - 90.0) + a))
        ang2 = _deg_to_rad(f32(f32(rot + 180.0) - 90.0))
        rad1 = f32(math.sqrt(f32(f32(r1 * r1) + 25.0)))
        tx, ty = f32(f32(tower.x) + ox), f32(f32(tower.y) + oy)
        p0 = (f32(f32(f32(math.cos(ang2)) * 30.0) + tx), f32(f32(f32(math.sin(ang2)) * 30.0) + ty))
        p1 = (f32(f32(f32(math.cos(ang1)) * rad1) + tx), f32(f32(f32(math.sin(ang1)) * rad1) + ty))
        end = (f32(f32(ex) + ox), f32(f32(ey) + oy))
        p["curve"] = (p0, p1, end, end)
        b.x[row], b.y[row] = _curve_local(side, p, f32(p["elapsed"] / _CURVE_DURATION))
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
        b.x[row], b.y[row] = _curve_local(side, p, f32(p["elapsed"] / _CURVE_DURATION))
    return bool(p["expired"])


def _curve_local(side: "SideState", p: dict[str, Any], t: float) -> tuple[float, float]:
    """The curve point at ``t`` (the curve is in world coordinates) as the bloon's side-local position
    (world - field origin, exact)."""
    from bloonsim.engine.targeting import field_origin

    x, y = curve_point(p["curve"], t)
    ox, oy = field_origin(side)
    return f32(x - ox), f32(y - oy)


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


# ---- [tv2-ice] Weapon status effects: IceShards (CWeaponStatusEffect) and ViralFrost (CViralFrostStatusEffect) -----
#
# CWeaponStatusEffect @0x1001f8dac holds a Clone() of the user tower's weapon slot and, per FireMode, fires it from
# the bloon (+0x88 FireMode, +0x8c ApplyDelay, +0x90 MaxReapplies, +0x94 "bloon popped at Apply"). The status timer is
# the CStatusEffect default 2.0 and never runs; layers (NumPersists) are lost on pops as for any status. Apply runs on
# insertion only (CBloon::AddStatusEffect @0x100172bfe): the tower's AoE and every child copy on a pop (GetCopy keeps
# ApplyDelay / MaxReapplies), which is how Ice Shards fire when a frozen bloon pops. ViralFrost: FireMode FireNormal
# (every Process), a depth counter, and a fire that passes the freeze to the last bloon behind it.
# Kept in ``StatusInstance.params["wse"]``: fire_mode, delay, max_re, popped_at_apply, expired (+0x58), depth.


def _fire_mode(p: Mapping[str, Any]) -> int:
    fm = p.get("FireMode") or ()
    if isinstance(fm, str):
        fm = (fm,)
    bits = 0
    for n in fm:
        if n in _FIRE_MODE_NAMES:
            bits |= 1 << _FIRE_MODE_NAMES.index(n)
    return bits


def _new_weapon_status(bit: int, p: Mapping[str, Any], source_tower: int | None,
                       source_player: int | None) -> StatusInstance:
    if bit == _VIRAL:
        # CViralFrostStatusEffect(factory, weapon, duration, depth) @0x1001f8206: CWeaponStatusEffect(0x100, FireMode 8,
        # NumPersists -1, ApplyDelay 0, MaxReapplies -1); duration = remaining = the task's Duration, read raw
        # (0x100396474, no modifier stack); +0x98 = ViralDepth (0x10039647d)
        dur = f32(float(p.get("Duration", 0.0) or 0.0))
        w = {"fire_mode": _FM_NORMAL, "delay": 0, "max_re": -1, "popped_at_apply": False, "expired": False,
             "depth": int(p.get("ViralDepth", 0) or 0)}
        return StatusInstance(bit=bit, remaining=dur, layers_left=-1, duration=dur, source_tower=source_tower,
                              source_player=source_player, params={"wse": w})
    # CWeaponStatusEffect(type, factory, FireMode +0x220, clone, NumPersists +0x208, ApplyDelay +0x224,
    # MaxReapplies +0x228) (0x100395c73-0x100395d00). Defaults when absent (ApplyDelay 0, MaxReapplies -1): INFERRED.
    w = {"fire_mode": _fire_mode(p), "delay": int(p.get("ApplyDelay", 0) or 0),
         "max_re": int(p.get("MaxReapplies", -1)), "popped_at_apply": False, "expired": False, "depth": 0}
    return StatusInstance(bit=bit, remaining=_STATUS_DEFAULT_DURATION, layers_left=int(p.get("NumPersists", -1)),
                          duration=_STATUS_DEFAULT_DURATION, source_tower=source_tower, source_player=source_player,
                          params={"wse": w})


def _wse_copy(st: StatusInstance) -> StatusInstance:
    """``CWeaponStatusEffect::GetCopy`` @0x1001f8ff8: a new effect (same type, FireMode, weapon clone) with +0x68/+0x6c
    (layers), +0x14 (duration, remaining) and +0x8c (ApplyDelay, MaxReapplies) copied; not expired, +0x94 = 0.
    ``CViralFrostStatusEffect::GetCopy`` @0x1001f8372: a new effect (duration +0x14, depth): remaining = duration,
    ApplyDelay 0, MaxReapplies -1; layers copied."""
    w = dict(st.params["wse"])
    w["popped_at_apply"] = False
    w["expired"] = False
    if st.bit == _VIRAL:
        w["delay"], w["max_re"] = 0, -1
        return dataclasses.replace(st, remaining=st.duration, params={"wse": w})
    return dataclasses.replace(st, params={"wse": w})


def _wse_apply(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CWeaponStatusEffect::Apply`` @0x1001f8f70 (``CViralFrostStatusEffect::Apply`` @0x1001f8350 then removes
    Camo, 0x800)."""
    w = st.params["wse"]
    if not w["expired"] and w["max_re"] != 0:
        popped = bool(side.bloons.popped[row])  # bloon +0x2fc
        w["popped_at_apply"] = popped
        if w["delay"] != 0:
            w["delay"] -= 1
        elif not popped and w["fire_mode"] & _FM_APPLY:
            _wse_fire(side, gd, ctx, row, st)
            if w["max_re"] > 0:
                w["max_re"] -= 1
        if w["fire_mode"] & _FM_REMOVE_LAST and st.layers_left == 1:
            w["expired"] = True
    if st.bit == _VIRAL:
        remove_status(side, gd, ctx, row, "Camo")


def _wse_process(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> bool:
    """``CViralFrostStatusEffect::Process`` @0x1001f83e2 (remaining -= dt; depth 0 -> expired) and
    ``CWeaponStatusEffect::Process`` @0x1001f90c0 (MaxReapplies 0 -> expired; else the clone's CWeapon::Process, then
    FireNormal -> fire). Not modelled: the clone's own state machine (the copied slot-3/4 weapons are disabled
    slots, so it never begins firing by itself). Returns the expired flag (+0x58)."""
    w = st.params["wse"]
    if st.bit == _VIRAL:
        st.remaining = f32(st.remaining - ctx.dt)
        if w["depth"] == 0:
            w["expired"] = True
            return True
        if w["expired"]:
            return True
    if w["max_re"] == 0:
        w["expired"] = True
    elif w["fire_mode"] & _FM_NORMAL:
        _wse_fire(side, gd, ctx, row, st)
    return bool(w["expired"])


def _wse_remove(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CWeaponStatusEffect::Remove`` @0x1001f9108: FireOnPop (popped now, not at Apply), FireOnLastPop (also no
    layer left), FireOnRemove (always)."""
    w = st.params["wse"]
    fm = w["fire_mode"]
    popped = bool(side.bloons.popped[row])
    if fm & _FM_POP and popped and not w["popped_at_apply"]:
        _wse_fire(side, gd, ctx, row, st)
    if fm & _FM_LASTPOP and popped and not w["popped_at_apply"] and st.layers_left == 0:
        _wse_fire(side, gd, ctx, row, st)
    if fm & _FM_REMOVE:
        _wse_fire(side, gd, ctx, row, st)


def _wse_tower(side: "SideState", ctx: "StepContext", st: StatusInstance) -> Any:
    t = side.towers.get(st.source_tower) if st.source_tower is not None else None
    if t is None:
        # the clone keeps the removed tower referenced (AddRef @0x1001f8e98) and still fires in the game
        ctx.report_unknown("weapon_status_without_tower", status_name(st.bit))
    return t


def _wse_fire(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``FireWeapon`` (vtable +0x50): CWeaponStatusEffect @0x1001f918a fires the clone at this bloon;
    CViralFrostStatusEffect @0x1001f8410 passes the freeze on (:func:`_viral_fire`)."""
    if st.bit == _VIRAL:
        _viral_fire(side, gd, ctx, row, st)
        return
    from bloonsim.engine.weapons import fire_from_bloon

    tower = _wse_tower(side, ctx, st)
    if tower is not None:
        fire_from_bloon(side, gd, ctx, tower, _WEAPON_STATUS_SLOT[st.bit], row, src_status=st.bit)


def _last_bloon(side: "SideState", gd: "GameData", ctx: "StepContext", x: float, y: float, r: float,
                immune_to: str) -> int | None:
    """``CBloonManager::GetLastBloon(pos, r)`` @0x100107be2 with the bloon manager filter set to the ViralFrost one:
    grid cells around pos then the overflow list; skipped: popped (+0x2fc), locked (+0x2f8), inactive (+0x2f9 clear),
    ``d^2 > (r + HitAddon)^2``, and the filter (``g_pTargetingFilter``, 0x1001f82c2: term {immunity mask (type 4),
    0x100, exclude} = immune to ViralFrost). No camo / underground test. The best is replaced unless the candidate is
    strictly ahead (``BloonCompare_DistanceThenStrength``, the First order): the last one, ties -> scanned later."""
    import numpy as np

    from bloonsim.engine import targeting as TG

    rows = TG.rows_in_range(side, gd, ctx, x, y, r, camo_ok=True, underground_ok=True)
    if rows.size == 0:
        return None
    stc = TG.bloon_static(gd)
    b = side.bloons
    keep = [int(i) for i in rows.tolist()
            if immune_to not in gd.bloons[stc.names[int(b.type_idx[int(i)])]].status_immunity]
    if not keep:
        return None
    karr = np.array(keep, dtype=np.int64)
    d2e = TG.dist_to_end(side, gd, ctx, karr)
    rbe = stc.rbe[b.type_idx[karr]]
    best = -1
    for k in range(len(keep)):
        if best >= 0 and (d2e[k] < d2e[best] or (d2e[k] == d2e[best] and rbe[k] > rbe[best])):
            continue
        best = k
    return keep[best]


def _viral_fire(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, st: StatusInstance) -> None:
    """``CViralFrostStatusEffect::FireWeapon`` @0x1001f8410: depth 0 -> nothing. Target = GetLastBloon(position, 8)
    among the bloons not immune to ViralFrost; it must be strictly behind (+0x340 distance smaller). A target that
    already has ViralFrost (mask +0x291 bit 0) ends the chain (depth = 0). Otherwise the clone of slot 4
    (``ViralFrost.weapon``: Ice + ViralFrost statuses) is fired at it, then its Ice (type 1) gets this remaining time,
    its ViralFrost gets depth - 1 and this remaining time, and this effect's depth = 0 (it expires next Process)."""
    from bloonsim.engine.weapons import fire_from_bloon

    w = st.params["wse"]
    if w["depth"] == 0:
        return
    b = side.bloons
    tgt = _last_bloon(side, gd, ctx, float(b.x[row]), float(b.y[row]), _VIRAL_RADIUS, "ViralFrost")
    if tgt is None:
        return
    if not f32(float(b.distance[row])) > f32(float(b.distance[tgt])):
        return
    tid = int(b.id[tgt])
    tsts = b.statuses.get(tid) or {}
    if _VIRAL not in tsts:
        tower = _wse_tower(side, ctx, st)
        if tower is None:
            return
        fire_from_bloon(side, gd, ctx, tower, _WEAPON_STATUS_SLOT[_VIRAL], tgt)
        tsts = b.statuses.get(tid) or {}
        ice = tsts.get(_ICE)
        if ice is not None:
            ice.remaining = st.remaining
            ice.permanent = False
        vir = tsts.get(_VIRAL)
        if vir is not None:
            vir.params["wse"]["depth"] = w["depth"] - 1
            vir.remaining = st.remaining
    w["depth"] = 0


def needs_interleave(b: Any) -> bool:
    """[tv2-ice] True when a bloon carries ViralFrost (its Process reads the other bloons' positions)."""
    return any(_VIRAL in s for s in b.statuses.values())


def iter_status_ids(b: Any, n0: int, active: Any) -> Any:
    """[tv2-ice] Bloon ids with statuses or engine flags in ascending id (vector) order, for ``CBloonManager::Process``
    (each CBloon::Process runs its statuses before the next bloon). A bloon given a status by an earlier bloon's status
    in the same pass (ViralFrost spread) is processed in this pass when it comes later in the vector."""
    import numpy as np

    done: set[int] = set()
    todo = sorted(set(b.statuses) | set(b.engine_flags))
    k = 0
    while k < len(todo):
        bid = todo[k]
        k += 1
        done.add(bid)
        if not b.statuses.get(bid) and not b.engine_flags.get(bid):
            continue
        i = int(np.searchsorted(b.id[:n0], bid))
        if i >= n0 or int(b.id[i]) != bid or not active[i]:
            continue
        had = bid in b.statuses
        seen = len(b.statuses)
        yield i
        grew = len(b.statuses) - seen + (1 if had and bid not in b.statuses else 0)
        if grew > 0:
            rest = set(todo[k:])
            later = [x for x in b.statuses if x > bid and x not in done and x not in rest]
            if later:
                todo = todo[:k] + sorted(rest | set(later))


def curve_point(c: tuple[tuple[float, float], ...], t: float) -> tuple[float, float]:
    """``CCubicBezier::GetValue`` -> ``GetPointAtValue`` @0x1007061f0: a 300-entry cache of B(i/300), i = 0..299;
    index = trunc(299 * clamp(t, 0, 1)); no interpolation."""
    t = min(max(t, 0.0), 1.0)
    idx = int(f32((_CURVE_SAMPLES - 1) * t))
    return _bezier(c, f32(f32(float(idx)) / f32(float(_CURVE_SAMPLES))))
