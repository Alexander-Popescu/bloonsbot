"""Sabotage powers (category ``Sabotage``): task handlers, the cross-client message, and the effect queries the
match layer calls.  [pw-sabotage]

All 13 powers have ``TargetingSide: Opponent``. The caster's ``ActivatePower`` uses the power (tracker, global lock)
and posts a :data:`SABOTAGE_KIND` NetMessage; on arrival the power weapon's task tree runs on the **victim's field**
(the victim's authoritative ``CGame``, ``CNetworkGameController`` event 51 -> ``CPowerFactory::FirePowerTasks``), so
every effect starts one network latency after the cast, exactly like Bloon Boost (ES §9.3). Task types:

* ``TowerModifier`` (Slow, Long Slow, Extra Slow, Tower Blindness, Cripple, Knock Out, Team Tower Stun, Price
  Gouge): the generic ``engine.modifiers`` handler. The stat pairs are evaluated by the existing stack (Cooldown,
  FireDelay, TargetRange, ProjectileLifetime, ProjectileCutOff, PoppingPower, Cost). ``IsFunctionallyEnabled`` is
  evaluated here (:func:`functionally_enabled`) with the binary's boolean reading.
* ``DisableUIFeature`` (Sell Freeze, Deactivated Abilities, Power Lock), ``AddCashMult`` (Eco Nerf, Eco Choke) and
  ``UITowerCostMult`` (Price Gouge): live tasks of kind :data:`PROFILE_TASK_KIND` on the victim's field. Their effect
  lives on the victim's ``CGameProfile`` in the game; here it is **derived** from the alive tasks (no extra state),
  which gives the same result as the game's counters / vectors because every FireAt is paired with a Terminate.

Binary evidence (BTDB-Steam 6.24, x86_64):

* ``CDisableUIFeatureTask``: ReadJSON @0x10022d956 reads DurationRound (+0x1d8, int), DurationTime (+0x1e8, float),
  DisableAbilities (+0x218), DisablePowers (+0x219), DisableSellingTowers (+0x21a); DurationRound > 0 sets the end
  round (+0x1f8) = current round (systems+0xf8 -> +0x28) + DurationRound (0x10022db50-0x10022dba4). FireAt @0x10022dc0a
  sends ``CDisableUIFeatureEvent`` (bytes 8/9/10 = the three flags); ``CGame::HandleEvent`` @0x100218aec increments
  the profile counters +0x360 (abilities) / +0x364 (powers) / +0x368 (selling). Process @0x10022dc68: elapsed
  (+0x208) += dt; Terminate (vtable +0x1b0) when DurationTime > 0 and elapsed >= DurationTime, or when DurationRound
  > 0 and the current round == end round. Terminate @0x10022dd30 -> RestoreUI @0x10022dd4c sends
  ``CEnableUIFeatureEvent``; ``CGame::HandleEvent`` @0x100218b36 decrements each counter (not below 0).
  Readers (all UI gates): +0x360 ``CAbilityButton::Process`` @0x10033c2b8, ``CTowerSelectionScreen::ButtonPressed``
  @0x100576e30; +0x364 ``CPowerButton::Process`` @0x100464e5b (button disabled, ``ButtonPressed`` ignores it,
  0x100464f8a), ``CTowerTargetScreen::Init`` @0x1004a17d1, ``CTowerPlacementScreen::Init`` @0x100539eae; +0x368
  ``CTowerUpgradeScreen_{Phone,Tablet}::ButtonPressed`` ("Sell" only when 0, 0x100669920 / 0x1006cac3f).
* ``CAddCashMultTask``: ReadJSON @0x100152632 (DurationRound, DurationTime, Multiplier +0x218 (ctor 1.0),
  MoneySourceBlacklist -> mask +0x228 = 0xffff & ~flags, MoneySourceWhitelist -> 0xffff | flags; ctor mask 0).
  FireAt @0x100152bfa -> ``CGameProfile::AddMoneyMult(mask, mult)`` @0x10024eb0c (pushes the float onto a per-source
  vector); Terminate -> RestoreIncome @0x100152db4 -> ``RemoveMoneyMult`` @0x10024ec1c. ``AddMoney(amount, src)``
  @0x10024e97e adds ``amount * (double)GetMoneyMult(src)``; ``GetMoneyMult`` @0x10024e9bc = float32 product of the
  source's vector. eMoneySource flags (string table "Debug, SellTower, IncomeTick, Task, Tax, PerPop, PerLeak,
  FarmCollectable, PerRound, Tutorial" = 1 << i) and their AddMoney callers: SellTower 2 (sell buttons
  0x10066aad9 / 0x1006cbdc9, ForceSellTower), IncomeTick 4 (``CPlayerGameController::FixedProcess`` 0x10022336f),
  Task 8 (``CMoneyChangeTask::FireAt`` 0x100597779), Tax 0x10 (``CIncomeTax``), PerPop 0x20
  (``CGrantCashPerPopTask``), PerLeak 0x40 (``CGiveCashForLeaksTask``), FarmCollectable 0x80
  (``CGame::HandleEvent(CGiveMoneyEvent)`` @0x100217d70, sent by ``CCollectableTask::Collect`` 0x1003b6706 and
  ``CWeapon::GivePlayerBankedMoney`` 0x10036e281), PerRound 0x100 (``CGame::HandleEvent(CRoundEndedEvent)``).
* ``CUITowerCostMultTask``: ReadJSON @0x1000f2e8a (DurationRound, DurationTime, Multiplier); FireAt @0x1000f3102
  sends ``CAddUITowerMultEvent``; ``CGameProfile::HandleEvent`` @0x100247c56 pushes the float onto profile+0x370;
  Terminate -> ``CRemoveUITowerMultEvent`` (@0x100247cd4 removes it). Readers: ``CTowerSelectionScreen::GetTowerPrice``
  @0x100576f24 = ``(int)(float(CalculateTowerBuyPrice(prototype)) * product)``, used by ``CanAffordTower``
  @0x100576e96 (``cash >= price``) for the tower buttons, and ``tower_placement::can_place_another_tower``
  @0x10053d410. ``tower_placement::buy_tower`` @0x10053d749 does **not** use it: the price paid is
  ``CalculateTowerBuyPrice`` with the placing tower's stack, which holds Price Gouge's ``Cost`` x1.5 because
  ``tower_placement::move_tower`` @0x10053a031 sends ``CTowerMovedEvent`` (0x10053a149) every placement update and
  ``CApplyTowerModifierTask::HandleEvent(CTowerMovedEvent)`` @0x100399746 adds the modifier when ModifyMovingTowers
  (+0x24a) is set, the tower is in range (``IsInRange``, inclusive) and passes the filter.
* ``IsFunctionallyEnabled``: ``CTowerFactory::ReadTowerModifier`` 0x1000a0fab-0x1000a0fc7 stores the pair as
  (+0xd2 override, +0xd3 value); ``CTowerStatModifier::CalculateIsFunctionallyEnabled`` @0x1002b6d08 and
  ``CModifierStack::CalculateIsFunctionallyEnabled`` @0x1002b837c: ``x = value if override else x`` per modifier,
  levels in order. ``[true, false]`` therefore **disables** the tower (``modifiers.apply_flag``'s ``x and a or b``
  reading would leave it enabled). Readers: ``CBaseTower::ProcessWeapon`` @0x1002b2d96 returns before the weapon's
  Process (0x1002b2ddb: no targeting, no firing, no cooldown progress, abilities included) and skips a disabled
  spotter (0x1002b309d); ``CTowerManager::RecombineTowerModifiers`` @0x10016da5e skips auras whose source is disabled
  (0x10016db5c: villages stop buffing); ``CApplyTowerModifierTask::Process`` @0x10039a3c4 (0x10039a4b6-0x10039a4f4,
  +0x3fc = last state, ctor 1 @0x100398032): source disabled -> RemoveAllModifiers, re-enabled -> FireAt again at
  the stored point (vtable +0x1a0); the moved/spawned handlers (0x10039978d / 0x100399359) skip a disabled source.

Knock Out (``PlacementMode: TargetTower``): ``CPowerButton::HandleEvent(CPickedTowerTargetEvent)`` @0x1004664ee
calls ``UsePower(tower position)`` and ``FirePowerTasks(power, position, local slot, the tower's slot, seed 0, 1)``.
The target screen offers the opponent's non-aircraft towers (``CTowerTargetScreen::GetValidTowers`` @0x1004a193c
skips +0x100). The TowerModifier (Range 5 -> 3.125 world units, strict ``d^2 < r^2``) then hits the tower at that
point (and its aircraft, ``engine.modifiers._targets_in_range``). The message carries the position, as the game's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from bloonsim.engine.tasks import TaskContext, add_live_task, register, register_live
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.state import MatchState, NetMessage

#: NetMessage kind of a sabotage activation (payload ``{power, caster, target, x, y, target_tower_id}``).
SABOTAGE_KIND = "sabotage_power"
#: Live-task kind of the three profile tasks (``DisableUIFeature``, ``AddCashMult``, ``UITowerCostMult``).
PROFILE_TASK_KIND = "sabotage_profile"

#: eMoneySource flags (1 << index in the string table, see module doc).
MONEY_SOURCE_FLAGS: dict[str, int] = {
    "Debug": 0x1, "SellTower": 0x2, "IncomeTick": 0x4, "Task": 0x8, "Tax": 0x10, "PerPop": 0x20, "PerLeak": 0x40,
    "FarmCollectable": 0x80, "PerRound": 0x100, "Tutorial": 0x200,
}
#: ``economy.CashSource`` value -> the eMoneySource the game's AddMoney call passes (module doc). Sources without an
#: entry are never scaled.
CASH_SOURCE_FLAG: dict[str, int] = {
    "income": 0x4, "sell": 0x2, "collectable": 0x80, "bank": 0x80, "power": 0x8, "pop": 0x20,
    "tax": 0x10, "leak": 0x40, "per_leak": 0x40, "round": 0x100,
}
_ALL_SOURCES = 0xFFFF

#: UI features of ``DisableUIFeature`` (profile counter offsets in the game).
FEATURE_ABILITIES = "abilities"  # +0x360
FEATURE_POWERS = "powers"  # +0x364
FEATURE_SELLING = "selling"  # +0x368


@dataclass(slots=True)
class SabotageProfileTask:
    """Live task of kind :data:`PROFILE_TASK_KIND`: one ``CDisableUIFeatureTask`` / ``CAddCashMultTask`` /
    ``CUITowerCostMultTask`` on the victim's field. ``player`` is the profile it acts on (the field's owner)."""

    id: int
    task_type: str  # "DisableUIFeature" | "AddCashMult" | "UITowerCostMult"
    player: int
    power: str
    caster: int
    duration_time: float = 0.0  # float32 DurationTime (+0x1e8); <= 0: no time limit
    duration_round: int = 0  # DurationRound (+0x1d8)
    end_round: int = 0  # (+0x1f8) current round + DurationRound when DurationRound > 0
    elapsed: float = 0.0  # float32 (+0x208)
    disable_abilities: bool = False
    disable_powers: bool = False
    disable_selling: bool = False
    multiplier: float = 1.0  # float32 Multiplier (+0x218)
    source_mask: int = 0  # AddCashMult eMoneySource mask (+0x228)
    kind: str = PROFILE_TASK_KIND
    alive: bool = True


# ------------------------------------------------------------------------------------------------------------------
# Task handlers
# ------------------------------------------------------------------------------------------------------------------

def _source_mask(p: dict[str, Any]) -> int:
    """``CAddCashMultTask::ReadJSON`` 0x1001527c4-0x1001529c1: a present blacklist starts from 0xffff and clears its
    flags; a present whitelist starts (again) from 0xffff and ORs its flags; neither -> ctor 0."""
    mask = 0
    black = p.get("MoneySourceBlacklist")
    if black is not None:
        mask = _ALL_SOURCES
        for s in black:
            mask &= ~MONEY_SOURCE_FLAGS.get(str(s), 0)
    white = p.get("MoneySourceWhitelist")
    if white is not None:
        mask = _ALL_SOURCES
        for s in white:
            mask |= MONEY_SOURCE_FLAGS.get(str(s), 0)
    return mask & _ALL_SOURCES


@register("DisableUIFeature", "AddCashMult", "UITowerCostMult")
def sabotage_profile_task(task: "TaskSpec", tctx: TaskContext) -> SabotageProfileTask:
    """ReadJSON + FireAt of the three profile tasks: a live task on ``tctx.side`` (the victim's field)."""
    p = task.params
    ctx = tctx.ctx
    side = tctx.side
    dur_round = int(p.get("DurationRound", 0) or 0)
    t = SabotageProfileTask(
        id=ctx.new_id(), task_type=task.type, player=side.index, power=str(tctx.extra.get("power", "")),
        caster=tctx.owner_player, duration_time=f32(float(p.get("DurationTime", 0.0) or 0.0)),
        duration_round=dur_round, end_round=(int(side.round.round) + dur_round) if dur_round > 0 else 0)
    if task.type == "DisableUIFeature":
        t.disable_abilities = bool(p.get("DisableAbilities", False))
        t.disable_powers = bool(p.get("DisablePowers", False))
        t.disable_selling = bool(p.get("DisableSellingTowers", False))
    else:
        t.multiplier = f32(float(p.get("Multiplier", 1.0)))
        if task.type == "AddCashMult":
            t.source_mask = _source_mask(p)
    add_live_task(side, ctx, t)
    return t


@register_live(PROFILE_TASK_KIND)
def live_sabotage_profile_task(side: "SideState", gd: "GameData", ctx: "StepContext",
                               task: SabotageProfileTask) -> None:
    """``Process`` (0x10022dc68 / 0x100152cd0 / 0x1000f31f0): elapsed += dt; Terminate at elapsed >= DurationTime
    (only when DurationTime > 0), or when DurationRound > 0 and the current round equals the end round."""
    task.elapsed = f32(task.elapsed + ctx.dt)
    if task.duration_time > 0.0 and task.elapsed >= task.duration_time:
        _terminate(side, ctx, task)
        return
    if task.duration_round > 0 and int(side.round.round) == task.end_round:
        _terminate(side, ctx, task)


def _terminate(side: "SideState", ctx: "StepContext", task: SabotageProfileTask) -> None:
    from bloonsim.match.events import Event, EventKind

    if not task.alive:
        return
    task.alive = False
    ctx.emit(Event(kind=EventKind.POWER_EXPIRED, tick=ctx.tick, player=task.caster, side=side.index,
                   data={"power": task.power, "task": task.id, "task_type": task.task_type}))


def _profile_tasks(side: "SideState", task_type: str) -> list[SabotageProfileTask]:
    """Alive profile tasks of a type, in creation (= the profile vector's push) order."""
    out = [t for t in side.tasks.values() if getattr(t, "kind", None) == PROFILE_TASK_KIND and t.alive
           and t.task_type == task_type]
    out.extend(t for t in side.pending_tasks if getattr(t, "kind", None) == PROFILE_TASK_KIND and t.alive
               and t.task_type == task_type)
    return out


# ------------------------------------------------------------------------------------------------------------------
# Profile effects (queried by the match layer)
# ------------------------------------------------------------------------------------------------------------------

def ui_feature_disabled(ms: "MatchState", player: int, feature: str) -> bool:
    """Is ``feature`` (:data:`FEATURE_ABILITIES` / :data:`FEATURE_POWERS` / :data:`FEATURE_SELLING`) disabled for
    ``player``? The game's profile counter is > 0 exactly while a DisableUIFeature task with that flag is alive."""
    attr = {FEATURE_ABILITIES: "disable_abilities", FEATURE_POWERS: "disable_powers",
            FEATURE_SELLING: "disable_selling"}[feature]
    return any(getattr(t, attr) for t in _profile_tasks(ms.sides[player], "DisableUIFeature"))


def money_multiplier(ms: "MatchState", player: int, source: Any) -> float:
    """``CGameProfile::GetMoneyMult(source)``: float32 product (vector order) of the alive AddCashMult multipliers
    whose mask has the source's flag; 1.0 without any. ``source`` is an ``economy.CashSource``."""
    side = ms.sides[player]
    if not side.tasks and not side.pending_tasks:
        return 1.0
    flag = CASH_SOURCE_FLAG.get(getattr(source, "value", source), 0)
    mult = f32(1.0)
    if not flag:
        return mult
    for t in _profile_tasks(side, "AddCashMult"):
        if t.source_mask & flag:
            mult = f32(mult * t.multiplier)
    return mult


def ui_tower_cost_mult(ms: "MatchState", player: int) -> float | None:
    """Product (float32, vector order) of profile+0x370 (alive UITowerCostMult tasks); None when there is none."""
    tasks = _profile_tasks(ms.sides[player], "UITowerCostMult")
    if not tasks:
        return None
    mult = f32(1.0)
    for t in tasks:
        mult = f32(mult * t.multiplier)
    return mult


def ui_gate_price(ms: "MatchState", gd: "GameData", player: int, base: float) -> float | None:
    """``CTowerSelectionScreen::GetTowerPrice`` under a UITowerCostMult: ``trunc(f32(float(price) * product))`` with
    the prototype's price (no modifier stack: ``match.tower_price`` off the field). ``CanAffordTower`` greys the
    tower button unless ``cash >= it``. None without a UITowerCostMult (the gate is then the purchase price)."""
    mult = ui_tower_cost_mult(ms, player)
    if mult is None:
        return None
    from bloonsim.match.match import OFF_FIELD_COORD, tower_price

    proto = tower_price(ms, gd, player, base, OFF_FIELD_COORD, OFF_FIELD_COORD)
    return float(int(f32(f32(float(proto)) * mult)))


# ------------------------------------------------------------------------------------------------------------------
# IsFunctionallyEnabled and the TowerModifier hooks
# ------------------------------------------------------------------------------------------------------------------

def functionally_enabled(tower: "TowerState") -> bool:
    """``CModifierStack::CalculateIsFunctionallyEnabled(true)``: per modifier (levels, insertion order) with an
    ``IsFunctionallyEnabled`` pair ``[override, value]``: ``x = value if override else x``."""
    mods = tower.modifiers
    if not mods:
        return True
    x = True
    for m in mods:
        pair = m.values.get("IsFunctionallyEnabled")
        if pair is not None and bool(pair[0]):
            x = bool(pair[1])
    return x


def _in_range_inclusive(task: Any, tower: "TowerState") -> bool:
    """``CApplyTowerModifierTask::IsInRange`` (inclusive, ES §6.1c) for a power task (no source tower)."""
    from bloonsim.engine.modifiers import _d2, _tower_filter_ok

    r = f32(task.range)
    ox, oy = task.origin
    return _d2(tower.x, tower.y, ox, oy) <= f32(r * r) and _tower_filter_ok(task.tower_filter, tower.type_name)


def _moving_power_tasks(side: "SideState") -> list[Any]:
    """Alive timed power TowerModifier tasks with ModifyMovingTowers (Team Tower Stun, Price Gouge), task order.

    Restricted to power-sourced tasks: tower-sourced TowerModifiers default ModifyMovingTowers to true too (ctor
    @0x100397fa8) and would pick up moved / placed towers the same way, but that is outside the sabotage scope."""
    from bloonsim.engine.modifiers import _iter_live

    return [t for t in _iter_live(side, "tower_modifier")
            if t.moving_power and t.source_tower is None and not t.is_aura]


def placing_cost_pairs(side: "SideState", x: float, y: float, type_name: str | None) -> list[tuple[Any, Any]]:
    """Cost pairs the tower being placed at (x, y) holds from moving power modifiers (Price Gouge's ``Cost`` x1.5,
    level 8, ReplacesPriorityLevel): ``move_tower``'s CTowerMovedEvent -> AddModifier on the placing tower. Applied
    after the aura pair by ``match.tower_price`` (their levels are > 0)."""
    tasks = _moving_power_tasks(side)
    if not tasks:
        return []
    from types import SimpleNamespace

    probe = SimpleNamespace(x=f32(x), y=f32(y), type_name=type_name or "")
    stack: list[tuple[int, int, Any]] = []
    for n, t in enumerate(tasks):
        if not _in_range_inclusive(t, probe):
            continue
        if t.replaces_level or not t.stackable:
            stack = [e for e in stack if e[0] != t.level]
        pair = t.values.get("Cost")
        stack.append((t.level, n, pair))
    stack.sort(key=lambda e: (e[0], e[1]))
    return [e[2] for e in stack if e[2] is not None]


def on_tower_placed(side: "SideState", ctx: "StepContext", tower: "TowerState") -> None:
    """A tower placed while a moving power modifier is alive carries it (it was added to the placing tower by
    CTowerMovedEvent and the tower keeps its stack on completion). It is then "seen", so ModifyNewlySpawnedTowers
    does not add it twice (the spawned handler @0x10039931e removes before adding)."""
    from bloonsim.engine.modifiers import _add_to_tower

    for t in _moving_power_tasks(side):
        if tower.id in t.seen:
            continue
        if _in_range_inclusive(t, tower):
            _add_to_tower(side, ctx, t, tower)
        t.seen.append(tower.id)


def on_modifier_task_process(side: "SideState", ctx: "StepContext", task: Any) -> None:
    """Per-tick hook of ``engine.modifiers.process_tower_modifier_task`` (``CApplyTowerModifierTask::Process`` and its
    event handlers):

    * tower-sourced task: the source's IsFunctionallyEnabled transition (0x10039a4b6-0x10039a4f4). Disabled ->
      RemoveAllModifiers (an aura stops buffing: towers are re-combined without it); re-enabled -> FireAt again at
      the task's point (an aura is re-combined). +0x3fc = ``task.src_enabled``.
    * moving power task (Team Tower Stun, Price Gouge): an aircraft not yet modified that moves in range gets the
      modifier (CAircraft::UpdateMotion sends CTowerMovedEvent, 0x10029e8f9), e.g. one launched during the window.
    """
    from bloonsim.engine import modifiers as M

    if task.source_tower is not None:
        src = side.towers.get(task.source_tower)
        if src is None:
            return
        en = functionally_enabled(src)
        if en == task.src_enabled:
            return
        task.src_enabled = en
        if task.is_aura:
            M.mark_all_dirty(side)
            return
        if not en:
            for tid, iid in task.targets:
                t = side.towers.get(tid)
                if t is not None:
                    t.modifiers = [m for m in t.modifiers if m.insertion_id != iid]
            task.targets.clear()
        else:
            for t in M._targets_in_range(side, ctx, task):
                M._add_to_tower(side, ctx, task, t)
        return
    if task.is_aura or not task.moving_power:
        return
    have = {tid for tid, _ in task.targets}
    for t in list(side.towers.values()):
        if t.kind == "aircraft" and t.id not in have and _in_range_inclusive(task, t):
            M._add_to_tower(side, ctx, task, t)


# ------------------------------------------------------------------------------------------------------------------
# Activation (called by match.powers.activate_power) and arrival
# ------------------------------------------------------------------------------------------------------------------

def knock_out_target(ms: "MatchState", victim: int, tower_id: int | None) -> "TowerState | None":
    """The tower a TargetTower power may pick: one of the victim's towers, not an aircraft
    (``CTowerTargetScreen::GetValidTowers`` skips +0x100), not a transient power tower, not already sold."""
    if tower_id is None:
        return None
    t = ms.sides[victim].towers.get(int(tower_id))
    if t is None or t.kind in ("aircraft", "power") or t.flags.get("sold"):
        return None
    return t


def post_activation(ms: "MatchState", ctx: "StepContext", caster: int, power: str, x: float | None,
                    y: float | None, target_tower_id: int | None = None, latency: float | None = None) -> None:
    """Post the cross-client activation (event 51 ``SOpponentPlayedAPower`` with the fire position). ``latency``:
    [send-split] a recorded power's transit (None = the network latency)."""
    from bloonsim.match.network import post

    post(ms, ctx, caster, SABOTAGE_KIND, {"power": power, "caster": caster, "target": ms.opponent(caster),
                                          "x": x, "y": y, "target_tower_id": target_tower_id}, latency=latency)


def on_message(ms: "MatchState", gd: "GameData", ctx: "StepContext", msg: "NetMessage") -> None:
    """Arrival on the victim's client: ``FirePowerTasks`` on its own field. A TargetTower power fires at the
    position the caster picked (a transient power tower there, like the game's power tower instance)."""
    from bloonsim.match.powers import _fire_power_tasks

    p = msg.payload
    pd = gd.powers[p["power"]]
    target = int(p.get("target", ms.opponent(msg.sender)))
    caster = int(p.get("caster", msg.sender))
    x, y = p.get("x"), p.get("y")
    at = pd.placement_mode in ("TargetTower", "Tower") and x is not None and y is not None
    _fire_power_tasks(ms, gd, ctx, caster, target, pd, x if at else None, y if at else None)


def _register_net_handler() -> None:
    try:
        from bloonsim.match.network import register_handler
    except ImportError:
        return
    register_handler(SABOTAGE_KIND, replace=True)(on_message)


_register_net_handler()
