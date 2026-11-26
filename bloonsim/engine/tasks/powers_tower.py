"""Tower powers (category ``Tower``): activation and the task behaviour they need.  [pw-tower]

Reference: ``docs/simulator/powers/tower.md`` (per-power tables, evidence). Summary:

* **Activation** (:func:`activate_tower_power`) follows ``CGameScreen::ActivateTowerBoost`` @0x1004d44a8: the power
  with type id 0x25 (``TowerPower_MegaBoost``, 38th name of the CPowerFactory ctor list @0x100039bec) runs
  :func:`mega_boost` (``ActivateTowerMegaBoost`` @0x1004d3dde); then, unless the rule
  ``TowerBoostIgnoreDefaultBehaviour`` (CGameRules+0x9b, SGameRulesInfo+0x8b read @0x1000874f8) is set,
  ``CPowerFactory::FirePowerTasks`` @0x10012b5aa fires the power weapon from the transient TowerPower agent.
  FirePowerTasks first gives the weapon a target with the agent's TargetingMode (TowerPower.tower: Strong):
  ``CBloonManager::GetStrongestBloon`` @0x100107fbe (:func:`get_strongest_bloon`), then calls ``CWeapon::Fire``
  (vtable+0x70 @0x10036db8e), which does not test ``RequiresTargetToFire``: a Bloon Snipe with no bloon is spent
  and does nothing (CPowerButton::ButtonPressed @0x100464ee2 has no bloon test either).
* The boosts (Tower/Range/Pop/Damage/Improved/Long/Intense/Empowered, and the visual-only TowerModifier of the Big
  Bloon powers and Camo Shred) are plain ``TowerModifier`` tasks (``engine.modifiers``, ES §6.2, §9.2).
* **StatusEffect with TargetAll / ApplyOnSpawn / ApplyForDuration** (:func:`fire_status_effect`, called by
  ``engine.tasks.core.status_effect``): ``CApplyStatusEffectTask::FireAt`` @0x100395984 (keys read in
  CWeaponFactory::ReadTask: ApplyOnSpawn +0x2a8 @0x1000b2fc4, ApplyForDuration +0x2aa @0x1000b3002, ApplyToNatural
  +0x298 @0x1000b3040, ApplyToPlayerSent +0x299 @0x1000b307e, TargetAll +0x2a9 @0x1000b30bc, RemoveOnPop +0x2ab
  @0x1000b30fa; ctor @0x1003957c4 defaults: all false except ApplyToPlayerSent and RemoveOnPop true):

  - ``0 >= time``: ``time = Duration`` (+0x1e8 / +0x1f8);
  - ApplyOnSpawn: subscribe to ``CBloonSpawnedEvent`` (the caster's field);
  - TargetAll: ``GetBloonsInRange(position, Mod.TargetRange(weapon TargetRange))`` with the task's TargetingFilter,
    ``Apply`` on each (grid order); else ``Apply(bloon)``;
  - neither ApplyForDuration nor ApplyOnSpawn: Terminate.
  - ``Process`` @0x100395958: ``time > 0`` -> ``time -= dt``; else Terminate (live kind "status_on_spawn").
  - ``HandleEvent(CBloonSpawnedEvent)`` @0x100396bac: TargetingFilter, then a sent bloon needs ApplyToPlayerSent
    and a natural one ApplyToNatural; ``Apply``.
  - ``Apply`` @0x100395b16 builds the status with ``Mod.StatusDuration(time)``: the *remaining* task time, so a
    bloon spawned 5 s into a 20 s window gets a 15 s status.
* Status classes built here (``engine.status`` would read their keys differently):

  - ``DamageMultiplier``: ``CDamageMultiplierStatusEffect(dur, layers, m = DamageRate (+0x200, key read
    @0x1000b2b57), a = (float)Amount (+0x254 u32, @0x1000b2d09))`` (Apply 0x1003965b0-0x1003965eb; ctor @0x100496c9e
    with an empty CBloonTargetingFilter, so pop copies are unfiltered). ``CBloon::ApplyDamage`` @0x100173696:
    ``d = d * m + a`` (mulss/addss 0x100173704-0x10017370c). Process @0x100496e80: ``remaining -= dt``,
    expired at ``<= 0``. GetCopy @0x100496dce: the child gets the parent's remaining time.
  - ``MultiLayerDamage`` with a Duration: ``CMultiLayerDamageEffect(Kill, dur, RemoveOnPop)`` (0x100396630);
    Apply @0x1001e92aa expires it only when ``health >= 0 and 0 >= remaining``; Process @0x1001e92da counts a
    positive remaining down; GetCopy @0x1001e932c keeps the remaining time (``engine.status._overkill_copy_apply``).
  - Other statuses (MOABSlow, HoldBloon) go through ``engine.status.apply_status`` with ``Duration`` replaced by
    the remaining task time.
* **Tower Mega Boost**: :func:`mega_boost`.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim.engine.tasks import TaskContext, register_live
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.powers import PowerDef
    from bloonsim.data.towers import TaskSpec, WeaponSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.state import MatchState

F32 = np.float32

#: ``TowerPower_MegaBoost``: power type id 0x25 compared at ActivateTowerBoost 0x1004d46f1 / FirePower 0x10046590e.
MEGA_BOOST_POWER = "TowerPower_MegaBoost"
#: ``ActivateTowerMegaBoost`` 0x1004d406d-0x1004d4089 drops tower types 0x80000000 / 0x40000000 from the selection:
#: bits 31 / 30 of CTowerFactory's name list (strings @0x100b4e021, @0x100b4e036).
MEGA_BOOST_EXCLUDED_TYPES = frozenset({"MonkeyEngineerSentry", "MonkeyEngineerSentryTier4"})
#: GetStrongestBloon / GetBloonsInRange cell window: ``clamp(floor((p - r) / cell) + (-1.0f), ..)`` to
#: ``clamp(floor((p + r) / cell) + 1.0f, ..)`` (constants @0x100b0da80 = -1.0f, @0x100b0dfb0 = 1.0f).
_CELL_PAD = 1


# ----------------------------------------------------------------------------------------------------------
# Activation (CGameScreen::ActivateTowerBoost / CPowerFactory::FirePowerTasks)
# ----------------------------------------------------------------------------------------------------------


def _rules_raw(gd: "GameData", key: str, default: Any) -> Any:
    raw = getattr(gd.rules, "raw", None) or {}
    return (raw.get("Rules") or {}).get(key, default)


def activate_tower_power(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, pd: "PowerDef") -> None:
    """``CGameScreen::ActivateTowerBoost(info, player, ...)`` @0x1004d44a8 on the caster's own field (the button,
    tracker and global lock are ``match.powers.activate_power``'s)."""
    if pd.type_name == MEGA_BOOST_POWER:
        mega_boost(ms, gd, ctx, player, pd)  # 0x1004d46f1-0x1004d4730
    if bool(_rules_raw(gd, "TowerBoostIgnoreDefaultBehaviour", False)):
        return  # rules+0x9b set (0x1004d4783-0x1004d4791): no FirePowerTasks
    fire_tower_power_tasks(ms, gd, ctx, player, pd)


def _uses_target(w: "WeaponSpec") -> bool:
    """True when a root task can read the weapon's target (only then is GetStrongestBloon's result observable):
    anything but a TowerModifier, a childless (cosmetic) Effect or a TargetAll StatusEffect."""
    for t in w.tasks:
        if t.type == "TowerModifier":
            continue
        if t.type == "Effect" and not t.children:
            continue
        if t.type == "StatusEffect" and t.params.get("TargetAll"):
            continue
        return True
    return False


def fire_tower_power_tasks(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int,
                           pd: "PowerDef") -> None:
    """``CPowerFactory::FirePowerTasks(type, position, player, player, 0, false)`` @0x10012b5aa for an InstantUse
    tower power: the agent tower (TowerPower, TargetingMode Strong) gets the weapon; ``weapon+0xc8 =
    GetStrongestBloon(position, Mod.TargetRange(weapon TargetRange))`` (0x10012b9ab-0x10012b9de); ``Fire()``
    (0x10012b9eb). The TaskContext is the one ``match.powers._fire_power_tasks`` builds (no tower, origin (0, 0)),
    plus the target when a task can read it (:func:`_uses_target`)."""
    from bloonsim.engine.tasks import run_tasks
    from bloonsim.match.powers import power_weapon

    w = power_weapon(gd, pd)
    if w is None:
        ctx.report_unimplemented(f"power:{pd.type_name}:no_weapon")
        return
    side = ms.sides[player]
    rng = float(w.params.get("TargetRange", math.inf))
    tctx = TaskContext(side=side, gd=gd, ctx=ctx, owner_player=player, tower=None, weapon_slot=0, origin=(0.0, 0.0),
                       target_point=None, extra={"power": pd.type_name, "weapon_target_range": rng},
                       can_hit_camo=True)
    if _uses_target(w):
        bid = get_strongest_bloon(side, gd, ctx, 0.0, 0.0, rng)
        if bid is not None:
            from bloonsim.engine.targeting import row_of

            tctx.target_bloon = bid
            tctx.hit_row = row_of(side, bid)
    run_tasks(w.tasks, tctx)


# ----------------------------------------------------------------------------------------------------------
# CBloonManager::GetStrongestBloon (Bloon Snipe's target)
# ----------------------------------------------------------------------------------------------------------


def _grid_scope(side: "SideState", gd: "GameData", ctx: "StepContext") -> tuple[Any, bool]:
    """The field's grid; ``built`` tells the caller to drop it again (a query outside the BLOONS phase must not
    leave a grid that later phases of the tick would take for the BLOONS-phase one)."""
    from bloonsim.engine.targeting import get_grid

    key = ("grid", side.index)
    had = key in ctx.scratch
    return get_grid(side, gd, ctx), not had


def get_strongest_bloon(side: "SideState", gd: "GameData", ctx: "StepContext", x: float, y: float,
                        r: float) -> int | None:
    """``CBloonManager::GetStrongestBloon(position, r)`` @0x100107fbe (CONFIRMED):

    * eligible = not popped (+0x2fc), not locked (+0x2f8), active (+0x2f9), ``d^2 <= (r + HitAddon)^2`` (float32),
      the manager's filter (empty for a power); no camo or underground test;
    * it walks the *strength* grid: ``CBloonManager::RebuildGrid`` @0x10010c1f0 keeps a second hook per bloon whose
      cell lists (+0x1888) and overflow list (+0x3098) are stable-sorted by ``BloonCompare_StrengthThenDistance``
      @0x100109525 (0x10010c51a-0x10010c543, 0x10010c575-0x10010c580: higher ``GetRBE``, ties -> smaller distance
      to the path end), next to the First-sorted lists the tower targeting uses;
    * the overflow list first: its first eligible bloon is the starting best (0x100108178-0x10010822d);
    * then the cells of the window, x outer, y inner (0x100108252-0x100108361); in each cell list the first bloon
      that strictly beats the best and is eligible becomes the best and the scan moves to the next cell
      (0x100108340 -> 0x100108345).

    With strength-sorted lists this is the eligible bloon with the highest (RBE, -distToEnd); exact ties go to the
    first in scan order (overflow, then cells x-major, then list order = row order, the sort being stable). Returns
    a bloon id or None."""
    from bloonsim import constants as C
    from bloonsim.engine.targeting import (OVERFLOW_KEY, _eligible, bloon_static, dist_to_end, field_origin)

    g, built = _grid_scope(side, gd, ctx)
    try:
        rows = g.rows
        if rows.size == 0:
            return None
        b = side.bloons
        st = bloon_static(gd)
        ok = _eligible(side, rows, True, True)
        if not math.isinf(r):
            dx = (b.x[rows] - F32(x)).astype(F32)
            dy = (b.y[rows] - F32(y)).astype(F32)
            d2 = (dy * dy + dx * dx).astype(F32)
            rr = (F32(r) + st.hit_addon[b.type_idx[rows]]).astype(F32)
            ok &= d2 <= rr * rr
        rbe = st.rbe[b.type_idx[rows]]
        d2e = dist_to_end(side, gd, ctx, rows)
        keys = g.keys

        def beats(i: int, j: int) -> bool:
            if rbe[i] != rbe[j]:
                return bool(rbe[i] > rbe[j])
            return bool(d2e[j] > d2e[i])

        def first_best(idx: Any) -> int | None:
            """The first entry of a strength-sorted list (stable: row order on ties) that is eligible."""
            cand = [int(i) for i in sorted(idx, key=lambda i: int(rows[i])) if ok[i]]
            top = None
            for i in cand:
                if top is None or beats(i, top):
                    top = i
            return top

        best: int | None = first_best(np.flatnonzero(keys == OVERFLOW_KEY))
        cw, ch = C.GRID_CELL_PX
        ox, oy = field_origin(side)
        if math.isinf(r):
            x0, x1, y0, y1 = 0, C.GRID_COLS - 1, 0, C.GRID_ROWS - 1
        else:
            wx, wy, fr = F32(F32(x) + F32(ox)), F32(F32(y) + F32(oy)), F32(r)

            def cell(v: Any, size: float, hi: int, pad: int) -> int:
                return int(min(max(math.floor(F32(v) / F32(size)) + pad, 0), hi))

            x0, x1 = cell(wx - fr, cw, C.GRID_COLS - 1, -_CELL_PAD), cell(wx + fr, cw, C.GRID_COLS - 1, _CELL_PAD)
            y0, y1 = cell(wy - fr, ch, C.GRID_ROWS - 1, -_CELL_PAD), cell(wy + fr, ch, C.GRID_ROWS - 1, _CELL_PAD)
        x_major = g.x_major
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                k = cx * C.GRID_ROWS + cy if x_major else cy * C.GRID_COLS + cx
                lo = int(np.searchsorted(keys, k, "left"))
                hi = int(np.searchsorted(keys, k, "right"))
                top = first_best(range(lo, hi)) if hi > lo else None
                if top is not None and (best is None or beats(top, best)):
                    best = top
        return None if best is None else int(b.id[rows[best]])
    finally:
        if built:
            ctx.scratch.pop(("grid", side.index), None)


# ----------------------------------------------------------------------------------------------------------
# StatusEffect: TargetAll / ApplyOnSpawn / ApplyForDuration (CApplyStatusEffectTask)
# ----------------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class StatusTaskState:
    """Live ``CApplyStatusEffectTask`` after FireAt (ApplyForDuration / ApplyOnSpawn): ``remaining`` = +0x1e8."""

    id: int
    owner_player: int
    remaining: float  # float32
    spec: Any  # the TaskSpec (power weapons carry no task reference)
    power: str | None = None
    owner_tower: int = 0
    kind: str = "status_on_spawn"
    alive: bool = True
    remove_on_round_end: bool = False


def is_broadcast_status(task: "TaskSpec") -> bool:
    """A StatusEffect whose FireAt differs from the plain ``Apply(bloon)`` path."""
    p = task.params
    return bool(p.get("TargetAll") or p.get("ApplyOnSpawn") or p.get("ApplyForDuration"))


def fire_status_effect(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CApplyStatusEffectTask::FireAt`` @0x100395984 for a task with TargetAll / ApplyOnSpawn /
    ApplyForDuration (module docstring)."""
    from bloonsim.engine.tasks import add_live_task

    p = task.params
    if not p.get("Status"):
        return
    side, gd, ctx = tctx.side, tctx.gd, tctx.ctx
    remaining = f32(float(p.get("Duration", 0.0) or 0.0))  # 0 >= time -> time = Duration (0x10039599e-0x1003959af)
    if p.get("TargetAll"):
        rng = float(tctx.extra.get("weapon_target_range", math.inf))
        if tctx.tower is not None and tctx.weapon_slot is not None:
            from bloonsim.engine import modifiers

            rng = float(modifiers.effective_value(tctx.tower, "TargetRange", f32(rng)))
        for bid in _bloons_in_range(side, gd, ctx, tctx.origin, rng, p.get("TargetingFilter")):
            from bloonsim.engine.targeting import row_of

            row = row_of(side, bid)
            if row is not None:
                apply_power_status(side, gd, ctx, row, task, remaining, tctx.owner_player)
    elif tctx.hit_row is not None and bool(side.bloons.alive[tctx.hit_row]):
        apply_power_status(side, gd, ctx, tctx.hit_row, task, remaining, tctx.owner_player)
    if p.get("ApplyForDuration") or p.get("ApplyOnSpawn"):
        st = StatusTaskState(id=ctx.new_id(), owner_player=tctx.owner_player, remaining=remaining, spec=task,
                             power=tctx.extra.get("power"))
        add_live_task(side, ctx, st)


def _bloons_in_range(side: "SideState", gd: "GameData", ctx: "StepContext", origin: tuple[float, float], r: float,
                     flt: Any) -> list[int]:
    """``CBloonManager::GetBloonsInRange(out, position, r)`` @0x100108af6 with the task's filter set on the manager
    (+0x48, FireAt 0x100395a2d-0x100395a48): not popped / locked, active, ``d^2 <= (r + HitAddon)^2``, filter; no
    camo or underground test; grid order (``engine.targeting.rows_in_range``)."""
    from bloonsim.engine.targeting import filter_accepts, rows_in_range

    _, built = _grid_scope(side, gd, ctx)
    try:
        rows = rows_in_range(side, gd, ctx, float(origin[0]), float(origin[1]), r, camo_ok=True, underground_ok=True)
        b = side.bloons
        return [int(b.id[int(rw)]) for rw in rows if not flt or filter_accepts(side, gd, int(rw), flt)]
    finally:
        if built:
            ctx.scratch.pop(("grid", side.index), None)


@register_live("status_on_spawn")
def live_status_task(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CApplyStatusEffectTask::Process`` @0x100395958: ``0 >= time`` -> Terminate (vtable+0x1b0, unsubscribes),
    else ``time -= dt`` (float32)."""
    if not 0.0 >= task.remaining:
        task.remaining = f32(task.remaining - f32(ctx.dt))
        return
    task.alive = False


def status_task_on_spawn(side: "SideState", gd: "GameData", ctx: "StepContext", task: StatusTaskState,
                         bloon_id: int) -> None:
    """``CApplyStatusEffectTask::HandleEvent(CBloonSpawnedEvent)`` @0x100396bac (called from
    ``engine.tasks.special.on_bloon_spawned`` in subscription order): the task's TargetingFilter (0x100396bc4),
    then the event's sent flag (+0x10) needs ApplyToPlayerSent (+0x299, default true), a natural bloon
    ApplyToNatural (+0x298, default false); ``Apply`` with the remaining time."""
    from bloonsim.engine.targeting import filter_accepts, row_of

    if not task.alive:
        return
    p = task.spec.params
    if not p.get("ApplyOnSpawn"):
        return
    row = row_of(side, bloon_id)
    if row is None or not bool(side.bloons.alive[row]):
        return
    flt = p.get("TargetingFilter")
    if flt and not filter_accepts(side, gd, row, flt):
        return
    sent = bool(side.bloons.sent[row])
    if sent and not p.get("ApplyToPlayerSent", True):
        return
    if not sent and not p.get("ApplyToNatural", False):
        return
    apply_power_status(side, gd, ctx, row, task.spec, task.remaining, task.owner_player)


def apply_power_status(side: "SideState", gd: "GameData", ctx: "StepContext", row: int, task: "TaskSpec",
                       remaining: float, owner_player: int) -> bool:
    """``CApplyStatusEffectTask::Apply(bloon)`` @0x100395b16 with ``Mod.StatusDuration(time)`` = ``remaining`` (the
    power agent's modifier stack is empty). Returns True when the status was added."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.targeting import filter_accepts

    p = task.params
    name = p.get("Status") or ""
    flt = p.get("TargetingFilter")
    if flt and not filter_accepts(side, gd, row, flt):  # Apply re-tests the filter (0x100395b39-0x100395b4a)
        return False
    if name == "DamageMultiplier":
        return _apply_damage_multiplier(side, gd, row, p, remaining, owner_player)
    if name == "MultiLayerDamage" and p.get("Duration") is not None:
        return _apply_timed_multilayer(side, gd, row, p, remaining, owner_player)
    params = dict(p)
    params["Duration"] = max(float(remaining), 0.0)  # Apply's duration is the task time, not the Duration key
    for k in ("TargetAll", "ApplyOnSpawn", "ApplyForDuration"):
        params.pop(k, None)
    return status_mod.apply_status(side, gd, ctx, row, dataclasses.replace(task, params=params), source_tower=None,
                                   source_player=owner_player)


def _immune(gd: "GameData", side: "SideState", row: int, name: str, p: Any) -> bool:
    """``CBloon::AddStatusEffect`` immunity: StatusImmunity unless ``force`` (CanPopAllBloons on a non-MOAB, or
    IgnoreImmunity; ES §5.7). A power's stack has no CanPopAllBloons."""
    from bloonsim.engine.status import _bloon_def

    bdef = _bloon_def(gd, side, row)
    force = (bool(p.get("CanPopAllBloons", False)) and not bdef.is_moab_class) or bool(p.get("IgnoreImmunity", False))
    return name in bdef.status_immunity and not force


def _layers(p: Any) -> int:
    """NumPersists (+0x208, ctor default 0). ``CBloon::ClearStatusEffects`` @0x10017270c drops an effect only when
    its decremented counter reaches 0, so 0 never drops it, like -1."""
    n = int(p.get("NumPersists", 0) or 0)
    return -1 if n <= 0 else n


def _apply_damage_multiplier(side: "SideState", gd: "GameData", row: int, p: Any, remaining: float,
                             owner_player: int) -> bool:
    """``CDamageMultiplierStatusEffect`` (module docstring). Stored as ``params["Multiplier"/"Add"]``, the pair
    ``engine.status.damage_multiplier`` returns to ``engine.damage.apply_damage`` (``f32(f32(d*m) + a)``); no
    TargetingFilter is kept (the effect's own filter is empty, so pop copies reach every child)."""
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine.status import StatusInstance, _add_instance

    if _immune(gd, side, row, "DamageMultiplier", p):
        return False
    m = f32(float(p.get("DamageRate", -1.0)))  # +0x200, ctor default -1.0 (0x10039582a)
    a = f32(float(int(p.get("Amount", 0)) & 0xFFFFFFFF))  # +0x254 u32 -> cvtsi2ss (0x1003965cd-0x1003965d4)
    rem = f32(remaining)
    inst = StatusInstance(bit=STATUS_FLAGS["DamageMultiplier"], remaining=rem, layers_left=_layers(p),
                          source_player=owner_player, duration=rem,
                          params={"Status": "DamageMultiplier", "Multiplier": float(m), "Add": float(a),
                                  "NumPersists": p.get("NumPersists", 0)})
    bid = int(side.bloons.id[row])
    return _add_instance(side, bid, inst, allow_override=bool(p.get("AllowTimeRemainingOverride", False)))


def _apply_timed_multilayer(side: "SideState", gd: "GameData", row: int, p: Any, remaining: float,
                            owner_player: int) -> bool:
    """``CMultiLayerDamageEffect(Kill, remaining, RemoveOnPop)`` then ``CBloon::AddStatusEffect`` (one per type: an
    existing MultiLayerDamage, even an expired one still in the map, keeps its place) and ``Apply``
    @0x1001e92aa: expired at once only when ``health >= 0`` and ``0 >= remaining``. A live effect makes every pop
    of the bloon carry its overflow (``engine.bloons``: ``ml`` + ``flag_0x74`` = Kill)."""
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine.status import StatusInstance

    if _immune(gd, side, row, "MultiLayerDamage", p):
        return False
    bit = STATUS_FLAGS["MultiLayerDamage"]
    b = side.bloons
    bid = int(b.id[row])
    if bit in (b.statuses.get(bid) or {}):
        return False  # one effect per type; the power tasks have no AllowTimeRemainingOverride
    sts = b.statuses.setdefault(bid, {})
    rem = f32(remaining)
    health = float(b.health[row])
    expired = health >= 0.0 and 0.0 >= rem
    params = {"Status": "MultiLayerDamage", "Kill": bool(p.get("Kill", False)), "flag_0x74": bool(p.get("Kill", False)),
              "RemoveOnPop": bool(p.get("RemoveOnPop", True)), "timed": True}
    inst = StatusInstance(bit=bit, remaining=f32(0.0) if expired else rem, layers_left=1, source_player=owner_player,
                          params=params, duration=rem)
    sts[bit] = inst
    if health <= 0.0 and not expired:
        b.overflow[bid] = -health
    return True


# ----------------------------------------------------------------------------------------------------------
# Tower Mega Boost (CGameScreen::ActivateTowerMegaBoost)
# ----------------------------------------------------------------------------------------------------------


def _levels(t: "TowerState") -> tuple[int, int]:
    return t.upgrade_seq.count(0), t.upgrade_seq.count(1)


def mega_path(t: "TowerState", path_rule: int, fallback: int, blocked: bool = False) -> int:
    """``CGameScreen::GetTowerUpgradePathForTowerBoostActivation(tower, rule, fallback)`` @0x1004d3b8e (CONFIRMED):
    -1 when the tower's +0x101 flag is set (``blocked``); with ``a, b`` = path levels (+0x190, +0x1a0):

    * ``rule >= 0`` -> rule;
    * a or b == 4 -> ``1 if a > b else 0``;  3/2 -> 0;  2/3 -> 1;
    * ``rule == -1`` or ``a == b`` -> fallback;  ``rule == -2`` -> ``1 if a < b else 0`` (the higher path);
      other negative -> ``1 if a >= b else 0``;

    then -1 when the chosen level is above 3, or at least 2 while the other path is at least 3."""
    if blocked:
        return -1
    a, b = _levels(t)
    lv = (a, b)
    if path_rule >= 0:
        path = path_rule
    elif a == 4 or b == 4:
        path = 1 if a > b else 0
    elif a == 3 and b == 2:
        path = 0
    elif a == 2 and b == 3:
        path = 1
    elif path_rule == -1 or a == b:
        path = fallback
    elif path_rule == -2:
        path = 1 if a < b else 0
    else:
        path = 1 if a >= b else 0
    if path not in (0, 1):
        return -1
    d = lv[path]
    if d > 3:
        return -1
    if d >= 2 and lv[1 - path] >= 3:
        return -1
    return path


def _is_temple_candidate(gd: "GameData", t: "TowerState") -> bool:
    """``STowerInfo+0x1c8`` = ``ConfirmLevel4FirstUpgrade`` (CTowerFactory::Create 0x10009caa8-0x10009cac2; the
    Super Monkey) and path-1 level (+0x190) == 3."""
    tdef = gd.towers.get(t.type_name)
    raw = getattr(tdef, "raw", None) or {}
    return bool(raw.get("ConfirmLevel4FirstUpgrade", False)) and _levels(t)[0] == 3


def _can_upgrade_flag(gd: "GameData", t: "TowerState") -> bool:
    """Tower +0x146 (tested by Can/UpgradeTowerFromTowerBoostActivation). INFERRED: true for a tower type with
    upgrade levels (RoadSpikes, farmers, pineapples have none). CCreateTowerTask::FireAt @0x1003b8980 sets it to 0 on
    every tower it creates (sentries, Shadow Double)."""
    tdef = gd.towers.get(t.type_name)
    return bool(t.kind != "subtower" and tdef is not None and getattr(tdef, "legal_combos", None))


def _mega_seed(ms: "MatchState", ctx: "StepContext", player: int) -> int:
    v = ctx.unknowns.mega_boost_seed
    if isinstance(v, int) and not isinstance(v, bool):
        return int(v) & 0xFFFFFFFF
    ctx.report_unknown("mega_boost_seed", str(v))  # "stream" stand-in (any other value falls back to it too)
    return int(ms.rng.get(f"player{player}.mega_boost_seed").minstd_seed()) & 0xFFFFFFFF


def mega_boost(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, pd: "PowerDef") -> list[int]:
    """``CGameScreen::ActivateTowerMegaBoost(player, seed, flag)`` @0x1004d3dde (CONFIRMED unless noted). Returns
    the ids of the towers upgraded.

    1. Selection: the player's tower-manager list. With ``TowerBoostUpgradeTowerCount`` (rules+0xa0) in
       ``1 .. len-1``, libc ``rand() % size`` picks that many towers that can be upgraded (0x1004d3eaa-0x1004d4041;
       ``UnknownsConfig.libc_rand_source`` stand-in); else all of them (-1 in every mode). Engineer sentries are
       dropped (:data:`MEGA_BOOST_EXCLUDED_TYPES`).
    2. A selected Super Monkey at 3/x makes the activating client ask "Temple Sacrifice"
       (``UnknownsConfig.mega_boost_temple_choice``); the answer is the ``flag`` below.
    3. ``UpgradeTowersFromBoostActivation(selection, flag, seed)`` @0x1004cfea0: with flag the selected temple
       candidates' sell flag (+0x145) is cleared for the pass (0x1004cff86-0x1004cff95; restored at 0x1004d0181), so
       a Temple bought in the pass does not sacrifice them (``flags["unsellable"]``); its victims are only flagged
       for removal (+0x184) and are still upgraded later in the pass (no +0x184 test); state =
       ``seed mod (2^31 - 1)`` (0 -> 1); per tower (a temple candidate is skipped without flag, before the draw):
       state = MINSTD(state), fallback = state & 1, ``UpgradeTowerFromTowerBoostActivation(tower,
       TowerBoostUpgradePath (rules+0xa4), fallback)`` @0x1004d3cc2: a path from :func:`mega_path` and the +0x146
       flag -> ``CTowerManager::UpgradeTower(tower, path, 0, 0, 1)`` @0x10016e70e: free (no cash, total spent
       unchanged: +0x1b4 is only raised with the third argument), CTowerUpgradedEvent, placement sequence.
    4. ``FirePowerTasks`` of the player's Tower-category power (the visual Effect only, 0x1004d4146-0x1004d41d4).
    """
    from bloonsim.engine import towers as towers_mod
    from bloonsim.match.events import Event, EventKind
    from bloonsim.rng import minstd_next

    side = ms.sides[player]
    path_rule = int(_rules_raw(gd, "TowerBoostUpgradePath", -1))
    count = int(_rules_raw(gd, "TowerBoostUpgradeTowerCount", -1))
    pool = [t for t in side.towers.values() if t.kind not in ("aircraft", "power")]
    if 0 < count < len(pool):
        if ctx.unknowns.libc_rand_source != "stream":
            ctx.report_unknown("libc_rand_source", str(ctx.unknowns.libc_rand_source))
        stream = ms.rng.get(f"side{side.index}.libc_rand")
        chosen: list[TowerState] = []
        cand = list(pool)
        while len(chosen) < count and cand:
            t = cand[(stream.next_u64() & 0x7FFFFFFF) % len(cand)]
            if mega_path(t, path_rule, 0) != -1 and _can_upgrade_flag(gd, t):
                chosen.append(t)
            cand = [c for c in cand if c is not t]
        selection = chosen
    else:
        selection = pool
    selection = [t for t in selection if t.type_name not in MEGA_BOOST_EXCLUDED_TYPES]
    flag = False
    if any(_is_temple_candidate(gd, t) for t in selection):
        choice = ctx.unknowns.mega_boost_temple_choice
        if choice not in ("decline", "accept"):
            ctx.report_unknown("mega_boost_temple_choice", str(choice))
        flag = choice == "accept"
    state = _mega_seed(ms, ctx, player) % (2**31 - 1) or 1
    upgraded: list[int] = []
    shielded = [t for t in selection if flag and _is_temple_candidate(gd, t) and not t.flags.get("unsellable")]
    for t in shielded:
        t.flags["unsellable"] = True
    for t in selection:
        if _is_temple_candidate(gd, t) and not flag:
            continue
        state = minstd_next(state)
        fallback = state & 1
        if t.id not in side.towers:
            continue  # gone: the game's call does nothing visible (a Temple's victim is only flagged, still here)
        if mega_path(t, path_rule, 0) == -1 or not _can_upgrade_flag(gd, t):
            continue
        path = mega_path(t, path_rule, fallback)
        if path == -1:
            continue
        tdef = gd.towers[t.type_name]
        lv = list(_levels(t))
        lv[path] += 1
        if lv[path] > len(tdef.upgrade_prices[path]) or (lv[0], lv[1]) not in tdef.legal_combos:
            continue  # CTowerFactory::ApplyUpgrade fails (no such upgrade)
        towers_mod.apply_upgrade(side, gd, ctx, t, path, 0.0)
        upgraded.append(t.id)
        ctx.emit(Event(kind=EventKind.TOWER_UPGRADED, tick=ctx.tick, player=player, side=player,
                       data={"tower_id": t.id, "path": path, "tier": lv[path], "cost": 0.0,
                             "upgrade_seq": tuple(t.upgrade_seq), "mega_boost": True}))
    for t in shielded:  # 0x1004d0181: +0x145 = 1 again
        t.flags.pop("unsellable", None)
    fire_tower_power_tasks(ms, gd, ctx, player, pd)
    return upgraded
