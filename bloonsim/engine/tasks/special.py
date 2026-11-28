"""Special-tower task handlers: buffs, sub-towers, economy, utility.  [WS4]

Parameters are documented per tower in research/towers/*.md. Many of these task types are implemented only
in the game binary; the data holds just their parameters (_schema_group_b.md §4: TrapBloon, Sacrifice,
BloonAdjustment, BoostReducer, PlayerDamage, TransferGame, OverclockTask, ...). Each handler's docstring must
cite its source. Behaviour not in research stays NotImplementedError or an UNKNOWN knob.

WS4: handlers whose behaviour is not documented report ``UNIMPLEMENTED`` once per match through
``StepContext.report_unimplemented`` (strict mode raises) instead of crashing the sim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from bloonsim.engine import collectables as _collectables  # noqa: F401  (registers live kind "collectable")
from bloonsim.engine import modifiers as _modifiers
from bloonsim.engine.tasks import TaskContext, register, register_live
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.towers import TowerState, WeaponState


@register("TowerModifier")
def tower_modifier(task: "TaskSpec", tctx: TaskContext) -> None:
    """Aura (level 0, recombined by engine.modifiers) or timed modifier (creates a live "tower_modifier" task)
    on towers in range; pairs [a, b] => x*a + b (ES §6.2)."""
    _modifiers.fire_tower_modifier(task, tctx)


@register_live("tower_modifier")
def live_tower_modifier(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``elapsed += dt``; at ``elapsed >= Duration`` remove its ModifierInstances from the towers (Tower Boost: 12 s,
    i.e. 721 ticks with float32 accumulation)."""
    _modifiers.process_tower_modifier_task(side, gd, ctx, task)


@register("LaunchAircraft")
def launch_aircraft(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CLaunchAircraftTask`` (ES §6.3, §7.1): spawn the aircraft sub-tower (engine.subtowers)."""
    from bloonsim.engine.subtowers import launch_aircraft as _launch

    _launch(task, tctx)


@register("CreateTower")
def create_tower(task: "TaskSpec", tctx: TaskContext) -> None:
    """Temporary sub-tower (sentries; TowerLifetime; UseParentTowerUpgradeLevel)."""
    from bloonsim.engine.subtowers import create_subtower

    create_subtower(task, tctx)


@register("Collectable")
def collectable(task: "TaskSpec", tctx: TaskContext) -> None:
    """Banana/crate pickup or bank deposit (Bank: true) (engine.collectables)."""
    _collectables.fire_collectable(task, tctx)


@register("IncomeChange")
def income_change(task: "TaskSpec", tctx: TaskContext) -> None:
    """Owner income += MoneyRange (match.economy.update_income).

    ``CIncomeChangeTask`` draws ``u`` from the tower RNG (ES §7.1, @0x10062e376): ``delta = lerp(MoneyRange, u) *
    MoneyMultiplier``. Bank income (+30/+80, ``FiresOnRoundEnd``) fires at this field's ROUND START ([RE-ECO]
    CONFIRMED, ``engine.weapons._fire_on_round_start``); UpdateIncome @0x10024edd0 adds it (cumulative).
    ``UnknownsConfig.bank_income_change_cumulative`` False applies it once per tower."""
    from bloonsim.match.economy import update_income

    p = task.params
    ctx = tctx.ctx
    if p.get("CopyOpponentsEco") or p.get("MoneyPerRound") is not None:
        from bloonsim.engine.tasks.powers_economy import eco_income_change  # [pw-eco] Economy powers

        eco_income_change(task, tctx)
        return
    tower = tctx.tower
    if tower is not None and not ctx.unknowns.bank_income_change_cumulative:
        if tower.flags.get("income_change_applied"):
            return
        tower.flags["income_change_applied"] = True
    u = _collectables.draw_unit(tower, ctx) if tower is not None else 0.0
    delta = float(_collectables.lerp_range(p.get("MoneyRange", [0, 0]), u)) * float(p.get("MoneyMultiplier", 1.0))
    bim = float(tctx.gd.rules.bonus_income_mul)
    if bim != 1.0:
        # [tv-bananza] x BonusIncomeMul (CGameRules+0xec, mulss @0x10062e476; Bananza.mode 2.0)
        delta = f32(f32(delta) * f32(bim))
    update_income(ctx.ms, tctx.gd, ctx, tctx.owner_player, delta)


@register("CollectCollectables")
def collect_collectables(task: "TaskSpec", tctx: TaskContext) -> None:
    """Farmers / the chipper's unused slot: ``CCollectCollectableTask`` (ES §6.4b; engine.collectables)."""
    _collectables.fire_collect_collectables(task, tctx)


@dataclass(slots=True)
class SpawnEventState:
    """[tv2-ninja] Live ``CBloonSpawnedEventWeaponTask`` (ctor @0x10039fd8e: active +0x1e8 = 0, remaining +0x1ec,
    count +0x1f0 = -1; ReadTask 0x1000b3b00-0x1000b3b58: ``Duration`` (required float) -> +0x1ec, then an optional
    targeting filter -> +0x200)."""

    id: int
    owner_tower: int
    owner_player: int
    task_ref: tuple
    remaining: float
    count: int = -1
    weapon_slot: int | None = None
    modifier_snapshot: tuple = ()
    can_hit_camo: bool = False
    spec: object = None
    origin: tuple = (0.0, 0.0)
    kind: str = "bloon_spawned_event"
    alive: bool = True
    remove_on_round_end: bool = False


@register("BloonSpawnedEvent")
def bloon_spawned_event(task: "TaskSpec", tctx: TaskContext) -> None:
    """[tv2-ninja] ``CBloonSpawnedEventWeaponTask::FireAt`` @0x1003a00f4 (Sabotage Supply Lines): once, set active,
    subscribe to ``CBloonSpawnedEvent`` and build the sub-tasks. The task stays alive for ``Duration`` seconds
    (:func:`live_spawn_event`); every bloon ``CBloonManager::Add`` spawns meanwhile goes through
    :func:`on_bloon_spawned`. It is not ended by selling the tower (real trace wattle_resorts m1: Ninja 615 sold at
    tick 9898, its task lived until 10647)."""
    from bloonsim.engine.tasks import add_live_task

    st = SpawnEventState(id=tctx.ctx.new_id(), owner_tower=tctx.tower.id if tctx.tower is not None else 0,
                         owner_player=tctx.owner_player, task_ref=(tctx.ref, tctx.path),
                         remaining=f32(float(task.params.get("Duration", 0.0))), weapon_slot=tctx.weapon_slot,
                         modifier_snapshot=tctx.modifier_snapshot, can_hit_camo=tctx.can_hit_camo,
                         spec=None if tctx.ref else task)
    add_live_task(tctx.side, tctx.ctx, st)


@register_live("bloon_spawned_event")
def live_spawn_event(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CBloonSpawnedEventWeaponTask::Process`` @0x1003a0286: remaining (+0x1ec) -= dt; ``0 >= remaining`` ->
    Terminate (vfunc +0x1b0)."""
    task.remaining = f32(task.remaining - ctx.dt)
    if 0.0 >= task.remaining:
        task.alive = False


def on_bloon_spawned(side: "SideState", gd: "GameData", ctx: "StepContext", bloon_id: int) -> None:
    """``CBloonManager::Add`` @0x100109612 ends by sending ``CBloonSpawnedEvent`` (bloon +0x8, 0x10010a1ea-0x10010a223;
    natural and sent bloons alike, after the spawn modifiers). ``CBloonSpawnedEventWeaponTask::HandleEvent``
    @0x1003a0154, per live task (subscription order): skipped once terminated (+0xf0); count (+0x1f0) -= 1; a bloon
    that is not popped (+0x2fc) and passes the filter (+0x200) gets every sub-task: Clone, ``TimeRemaining(remaining)``
    (vfunc +0x1a8; ``CApplyStatusEffectTask::TimeRemaining`` @0x100396b94 sets the task time +0x1e8 only with
    ``AllowTimeRemainingOverride`` +0x1fc, and ``FireAt`` @0x100395984 keeps a positive +0x1e8 instead of
    ``Duration`` +0x1f8, which ``Apply`` @0x100395b16 passes to ``Mod.StatusDuration``), then
    ``FireAt(bloon, bloon position, 0)``; count 0 -> Terminate. So a Sabotage Supply Lines status lasts the rest of the
    15 s window."""
    import dataclasses

    from bloonsim.engine.targeting import filter_accepts, row_of
    from bloonsim.engine.tasks import run_task
    from bloonsim.engine.tasks.core import _ctx_from_live, _live_spec

    subs = [t for t in list(side.tasks.values()) + list(side.pending_tasks)
            if getattr(t, "kind", None) in ("bloon_spawned_event", "status_on_spawn") and t.alive]
    for st in subs:
        if st.kind == "status_on_spawn":
            # [pw-tower] CApplyStatusEffectTask::HandleEvent(CBloonSpawnedEvent) @0x100396bac (tower powers)
            from bloonsim.engine.tasks.powers_tower import status_task_on_spawn

            status_task_on_spawn(side, gd, ctx, st, bloon_id)
            continue
        st.count -= 1
        row = row_of(side, bloon_id)
        spec = _live_spec(gd, ctx, st)
        flt = spec.params.get("TargetingFilter")
        if (row is not None and bool(side.bloons.alive[row]) and not bool(side.bloons.popped[row])
                and (not flt or filter_accepts(side, gd, row, flt))):
            tctx = _ctx_from_live(side, gd, ctx, st)
            tctx.origin = (float(side.bloons.x[row]), float(side.bloons.y[row]))
            tctx.hit_row = row
            tctx.target_bloon = bloon_id
            for i, child in enumerate(spec.children):
                if child.type == "StatusEffect" and child.params.get("AllowTimeRemainingOverride"):
                    child = dataclasses.replace(child, params={**child.params, "Duration": float(st.remaining)})
                run_task(child, dataclasses.replace(tctx, path=tctx.path + (i,), extra=dict(tctx.extra)))
        if st.count == 0:
            st.alive = False


@register("EnableWeaponSlot")
def enable_weapon_slot(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CEnableWeaponSlotTask::FireAt`` @0x1003c71da (CONFIRMED, ES §6.1a): with a weapon whose user tower
    exists, ``slots[SlotIndex]+0x10 = Enable`` when SlotIndex < the slot count (ReadTask 0x1000b4789: SlotIndex
    +0x1dc required; Enable +0x1d8, ctor default true @0x1003c7100), then Terminate. The slot flag is what
    ``CModifierStack::CalculateWeaponSlotEnabled`` turns into the weapon's per-tick enabled flag (+0x48,
    CBaseTower::Process 0x1002b27bf-0x1002b27c7): ``WeaponState.enabled`` here."""
    tower = tctx.tower
    if tower is None:
        return
    slot = int(task.params.get("SlotIndex", 0)) & 0xFFFFFFFF
    if slot < len(tower.weapons) and tower.weapons[slot] is not None:
        tower.weapons[slot].enabled = bool(task.params.get("Enable", True))


def _ammo_cap(tctx: TaskContext, tower: "TowerState", slot: int) -> int:
    """``CWeapon+0xfc`` TotalAmmo of a slot's weapon (ctor default -1 @0x10036c67e = unlimited)."""
    from bloonsim.engine.towers import ctx_policy, spec as tower_spec

    ws_specs = tower_spec(tctx.gd, tower, ctx_policy(tctx.ctx)).weapons
    w = ws_specs[slot] if slot < len(ws_specs) else None
    total = None if w is None else w.params.get("TotalAmmo")
    return -1 if total is None else int(total)


def _restock(tctx: TaskContext, tower: "TowerState", ws: "WeaponState", amount: int) -> None:
    """``ammo(+0x10c) += amount`` on a weapon; an unlimited weapon (``ammo is None``, TotalAmmo -1) keeps None."""
    if ws.ammo is not None:
        ws.ammo = int(ws.ammo) + int(amount)


@register("RestoreAmmo")
def restore_ammo(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CRestoreAmmoTask::FireAt`` @0x100483ac4 + ``RestockWeapons`` @0x100483b5c (CONFIRMED, ES §6.1a).

    Keys (ReadTask 0x1000b28eb-0x1000b29d6): Proxied +0x1d8, Amount +0x1dc (int), RoundRobin +0x1e0, SlotIndex
    +0x1e4 (has-SlotIndex +0x1e1). FireAt: no user tower or Amount == 0 -> nothing; Proxied and the user tower an
    aircraft -> restock its parent tower (+0x428). RestockWeapons(tower), on the slots' weapons (ammo +0x10c, max
    TotalAmmo +0xfc):

    * SlotIndex: if SlotIndex < slots and ammo < max: ``ammo += Amount`` (no cap) (0x100483b7c-0x100483bd5);
    * else start = the first slot whose weapon is enabled this tick (+0x48), 0 if none (0x100483bda-0x100483c33);
      RoundRobin: while Amount > 0 and some slot is not full: ammo < max -> ammo += 1, Amount -= 1, else mark the
      slot full; next slot (mod n) (0x100483c65-0x100483d45); otherwise ``slots[start].ammo += Amount`` uncapped
      (0x100483d47-0x100483d60)."""
    p = task.params
    tower = tctx.tower
    amount = int(p.get("Amount", 0))
    if tower is None or amount == 0:
        return
    if p.get("Proxied") and tower.kind == "aircraft" and tower.parent_id is not None:
        parent = tctx.side.towers.get(tower.parent_id)
        if parent is not None:
            tower = parent
    weps = tower.weapons
    n = len(weps)
    if "SlotIndex" in p:
        slot = int(p["SlotIndex"]) & 0xFFFFFFFF
        if slot < n and weps[slot] is not None:
            ws = weps[slot]
            cap = _ammo_cap(tctx, tower, slot)
            if int(ws.ammo or 0) < cap:
                _restock(tctx, tower, ws, amount)
        return
    start = 0
    for i, ws in enumerate(weps):
        if ws is not None and ws.enabled:
            start = i
            break
    if not p.get("RoundRobin"):
        if start < n and weps[start] is not None:
            _restock(tctx, tower, weps[start], amount)
        return
    if n == 0:
        return
    full = [False] * n
    i = start
    while amount > 0:
        ws = weps[i]
        if ws is not None and int(ws.ammo or 0) < _ammo_cap(tctx, tower, i):
            _restock(tctx, tower, ws, 1)
            amount -= 1
        else:
            full[i] = True
        i = (i + 1) % n
        if all(full):
            break


@register("ChangeSubtaskEnabled")
def change_subtask_enabled(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CChangeSubtaskEnabledTask::FireAt`` @0x1003b1440 (CONFIRMED, ES §6.1a): for each index in ToEnable
    (+0x1d8) ``CWeapon::EnableTaskAtIndex`` @0x10036da0e, then for each in ToDisable (+0x1f0)
    ``DisableTaskAtIndex`` @0x10036da4a, on the firing weapon (+0xd8): they remove / add the term ``1 << i`` of the
    weapon's ``CEnabledSubtaskFilter`` (+0x90), i.e. which of its root tasks fire (the weapon's own
    ``DisabledTasks`` seeds it). Kept as ``WeaponState.private["disabled_tasks"]`` (read by ``weapons.fire``)."""
    tower = tctx.tower
    slot = tctx.weapon_slot
    if tower is None or slot is None or not (0 <= slot < len(tower.weapons)) or tower.weapons[slot] is None:
        return
    from bloonsim.engine.towers import ctx_policy, spec as tower_spec
    from bloonsim.engine.weapons import disabled_root_tasks

    ws = tower.weapons[slot]
    specs = tower_spec(tctx.gd, tower, ctx_policy(tctx.ctx)).weapons
    if slot >= len(specs) or specs[slot] is None:
        return
    cur = set(disabled_root_tasks(ws, specs[slot]))
    for i in task.params.get("ToEnable") or ():
        cur.discard(int(i))
    for i in task.params.get("ToDisable") or ():
        cur.add(int(i))
    ws.private["disabled_tasks"] = sorted(cur)


@register("TrapBloon")
def trap_bloon(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CTrapBloonTask::FireAt`` @0x10037e742 (CONFIRMED, ES §5.6g; key RemovesBloon +0x1d8, ReadTask
    0x1000b2a0a, ctor default false). With a bloon, a user tower and RemovesBloon: ``tower->IncPopCount(file RBE)``
    (@0x1002b1bc8: parent tower first; kept as the ``pops_by_tower`` statistic), bloon +0x2f8 = 1 (locked),
    +0x2fd = 0 (meaning open: ``UnknownsConfig.trap_bloon_flag_2fd``), then ``ApplyDamage(f32(RBE * 2000.0f)
    @0x100b1d838, Plasma, ignore immunity)``; Terminate. The Bloon Trap fires MultiLayerDamage Kill just before, so
    the pop makes no children. The RBEProjectile itself is a projectile (engine.projectiles._rbe_on_collision)."""
    from bloonsim.engine import status as status_mod
    from bloonsim.engine.bloons import tables
    from bloonsim.engine.damage import _stat_add, apply_damage

    row = tctx.hit_row
    tower = tctx.tower
    if tower is None:
        # [seg-b] CONFIRMED @0x10037e754: the test is the task's user-tower pointer (+0xe8), which a sold tower leaves
        # set (the trap outlives its Engineer; IncPopCount @0x10037e77c goes to the removed tower). Real trace
        # wattle_resorts tick 33125: Engineer 648 sold at 30703, its trap 4222 still kills a Rainbow (health
        # 1 - 47 * 2000 = -93999) and fills at 33142.
        tower = (getattr(tctx.projectile, "private", None) or {}).get("gone_tower")
    if row is None or tower is None or not task.params.get("RemovesBloon", False):
        return
    side = tctx.side
    b = side.bloons
    if not bool(b.alive[row]):
        return
    rbe = int(tables(tctx.gd).rbe[int(b.type_idx[row])])
    if getattr(tower, "parent_id", None) is not None and tower.parent_id in side.towers:
        _stat_add(side, "pops_by_tower", tower.parent_id, rbe)
    _stat_add(side, "pops_by_tower", tower.id, rbe)
    status_mod.set_bloon_flags(side, int(b.id[row]), on=status_mod.BF_LOCKED)
    if tctx.ctx.unknowns.trap_bloon_flag_2fd != "ignore":
        tctx.ctx.report_unknown("trap_bloon_flag_2fd", tctx.ctx.unknowns.trap_bloon_flag_2fd)
    # source_tower None: the pop is already counted by IncPopCount above
    apply_damage(side, tctx.gd, tctx.ctx, row, int(f32(f32(float(rbe)) * f32(2000.0))), "Plasma",
                 can_pop_all=True, source_tower=None)


@register("OverclockTask")
def overclock_task(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``COverclockTowerTask`` (CONFIRMED, ES §6.1c; ReadTask 0x1000b12c1, no keys). FireAt @0x10038caf4 opens
    the TowerTargetScreen; a pick stores the picked tower's position (+0x1dc) and enters cooldown, a cancel spends
    nothing (``engine.abilities.use_ability`` validates the pick). Process @0x10038cc7a then fires the children (the
    two TowerModifiers: Cooldown/FireDelay x0.5, Village TargetRange x1.25; Range 20, level 3, 60 s) at that point.
    The modifiers skip their user tower (0x10039a218), so overclocking the Engineer itself does nothing.
    ``UnknownsConfig.overclock_apply_tick`` "action": applied in the action's tick (the game: the task's next
    Process, at most one tick later)."""
    import dataclasses

    from bloonsim.engine.tasks import run_tasks

    tower = tctx.tower
    tid = tower.flags.get("ability_target") if tower is not None else None
    t = tctx.side.towers.get(tid) if tid is not None else None
    if t is None:
        return
    if tctx.ctx.unknowns.overclock_apply_tick != "action":
        tctx.ctx.report_unknown("overclock_apply_tick", tctx.ctx.unknowns.overclock_apply_tick)
    pt = (t.x, t.y)
    run_tasks(task.children, dataclasses.replace(tctx, origin=pt, target_point=pt, extra=dict(tctx.extra)))


@register("BloonAdjustment")
def bloon_adjustment(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CApplyBloonAdjustmentTask::FireAt`` @0x100145c96 (CONFIRMED, ES §6.1d; no keys): the opponent's
    ``CBloonManager+0x314c`` += 1 until the Cobra is removed (Terminate @0x100145d5a on CTowerRemovedEvent). Kept on
    the tower (``flags["bloon_adjustment"]``) and summed by ``engine.spawning.adjustment_count``; removal drops it.
    The game drives the victim's counter from its mirror of the Cobra (one latency later); the sim applies it at
    once."""
    t = tctx.tower
    if t is not None:
        t.flags["bloon_adjustment"] = int(t.flags.get("bloon_adjustment", 0)) + 1


_BOOST_FLAGS = {"Tower": 1, "Bloon": 2, "BloonRound": 4}  # LoadCategory(9, ...) @0x1000bef0f


@register("BoostReducer")
def boost_reducer(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CBoostReducerTask::FireAt`` @0x1003481e8 (CONFIRMED, ES §6.1d; Boost +0x1e8 default Tower, Amount
    +0x1ec float default 0, ReadTask 0x1000b1c71). Tower / Bloon: ``AddCooldownReducer(tower, Amount)`` on the
    owner's PowerUseTracker of that category (@0x100246de0: one entry per tower, replaced on refire); BloonRound:
    ``AddBloonRoundReducer(tower)`` (@0x10024f244, unique towers; each one unlocks sends a round earlier, Amount
    unused). Both end with the tower (Terminate @0x10034829c)."""
    t = tctx.tower
    if t is None:
        return
    b = _BOOST_FLAGS.get(str(task.params.get("Boost", "Tower")), 0)
    if b in (1, 2):
        red = dict(t.flags.get("boost_reducer") or {})
        red["Tower" if b == 1 else "Bloon"] = f32(float(task.params.get("Amount", 0.0)))
        t.flags["boost_reducer"] = red
    elif b == 4 and not t.flags.get("bloon_round_reducer"):
        t.flags["bloon_round_reducer"] = True
        tctx.ctx.ms.players[t.owner].send_unlock_reducers += 1


def player_damage_amount(lives: int, amount: int, min_health: int) -> int:
    """``CApplyPlayerDamageTask::FireAt`` 0x1006979a2-0x1006979e6 (unsigned compares): 0 when ``lives <=
    MinHealth``; else Amount, clamped to ``lives - MinHealth`` when ``lives - Amount < MinHealth``; <= 0 -> 0."""
    m32 = 0xFFFFFFFF
    if (int(lives) & m32) <= (min_health & m32):
        return 0
    a = amount & m32
    if ((int(lives) - a) & m32) < (min_health & m32):
        a = int(lives) - min_health
    a &= m32
    a = a - (1 << 32) if a >= (1 << 31) else a
    return a if a > 0 else 0


@register("PlayerDamage")
def player_damage(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CApplyPlayerDamageTask::FireAt`` @0x1006978f0 (CONFIRMED, ES §6.1d; Amount +0x1d8, MinHealth +0x1e8,
    u32, ReadTask 0x1000b4914). Without CanSendBloons (rules+3): sub-task 0 as is. Else with the opponent's lives as
    this client knows them (``synced_opponent_lives``, event 9): ``a = player_damage_amount``; a > 0 -> sub-task 0
    with LivesRange = (a, a), and the victim's own game applies ``ApplyPlayerDamage(a)`` when its mirror of the
    Cobra fires (net message ``player_damage``; ``UnknownsConfig.player_damage_victim_timing``); else sub-task 1."""
    import dataclasses

    from bloonsim.engine.tasks import run_task
    from bloonsim.match import network

    p = task.params
    ctx = tctx.ctx
    ms = ctx.ms
    amt = int(p.get("Amount", 0)) & 0xFFFFFFFF
    mh = int(p.get("MinHealth", 0)) & 0xFFFFFFFF
    extra = dict(tctx.extra)
    if not tctx.gd.rules.can_send_bloons:
        idx = 0
    else:
        seen = ms.players[tctx.owner_player].synced_opponent_lives
        if seen is None:
            seen = ms.players[1 - tctx.owner_player].lives  # before the first event 9 the mirror holds the start value
        a = player_damage_amount(int(seen), amt, mh)
        idx = 0 if a > 0 else 1
        if a > 0:
            extra["lives_range_override"] = (float(a), float(a))
            # [client] the victim's own client (local_slot) holds the firing mirror: it applies the loss at once
            if ctx.unknowns.player_damage_victim_timing == "network" and ms.config.local_slot != 1 - tctx.owner_player:
                network.post(ms, ctx, tctx.owner_player, "player_damage", {"amount": amt, "min_health": mh})
            else:
                _apply_player_damage(ms, ctx, 1 - tctx.owner_player, amt, mh)
    if idx < len(task.children):
        run_task(task.children[idx], dataclasses.replace(tctx, path=tctx.path + (idx,), extra=extra))


def _apply_player_damage(ms, ctx, victim: int, amount: int, min_health: int) -> None:  # noqa: ANN001
    """The victim's ``CGame::ApplyPlayerDamage`` @0x100216e76 with ``a`` recomputed from its real lives."""
    from bloonsim.match import economy

    a = player_damage_amount(int(ms.players[victim].lives), amount, min_health)
    if a > 0:
        economy.lose_lives(ms, ctx, victim, a)


def _register_player_damage_handler() -> None:
    from bloonsim.match.network import register_handler

    @register_handler("player_damage", replace=True)
    def _on_player_damage(ms, gd, ctx, m) -> None:  # noqa: ANN001
        _apply_player_damage(ms, ctx, 1 - m.sender, int(m.payload["amount"]), int(m.payload["min_health"]))


_register_player_damage_handler()


#: ``CSacrificeTask::EnableWeapons`` thresholds @0x100b21390 (u32, compared with ``ja``)
SACRIFICE_THRESHOLDS = (0, 1500, 4000, 10000, 30000)
#: tower-type flag (+0x118, ``1 << index`` of CTowerFactory's names) -> counter (+0x1e0 + 4c), FireAt 0x100484681:
#: Bomb/Mortar 0 (Explosion slots 10-14), Ice 1 (Freeze 15-19), Glue 2 (20-24), Apprentice 4 (Wind 30-34), else 3
#: (Sharp 25-29)
SACRIFICE_CATEGORY = {"BombTower": 0, "MortarTower": 0, "IceTower": 1, "GlueGunner": 2, "MonkeyApprentice": 4}
#: ``StartAnimation`` @0x1004848ce: ``PlayTill(length + (-0.005f))``; SuperMonkeyTempleSpawn.json StageLength 1.5
SACRIFICE_ANIM_TILL = f32(f32(1.5) + f32(-0.005))


@dataclass(slots=True)
class SacrificeState:
    """Live ``CSacrificeTask`` between FireAt and EnableWeapons (counters +0x1e0..+0x1f0, u32)."""

    id: int
    owner_tower: int
    owner_player: int
    totals: list[int]
    elapsed: float = 0.0  # float32 animation time
    kind: str = "sacrifice"
    alive: bool = True
    remove_on_round_end: bool = False


@register("Sacrifice")
def sacrifice(task: "TaskSpec", tctx: TaskContext) -> None:
    """[WS9] ``CSacrificeTask::FireAt`` @0x100484556 (CONFIRMED, ES §6.1e; key SpriteFile only). Temple of the Monkey
    God, fired by ``PlacementFiringSequence [9]`` when the upgrade is bought:

    * all weapon slots of the tower are disabled (slot+0x10 = 0, 0x1004845ca);
    * ``GetTowersInRange(fire point, Mod.TargetRange(weapon TargetRange))`` @0x10016e580 (strict ``d² < r²``, in
      the manager's order); each tower other than the Temple whose sell flag (+0x145) is set adds its total spent
      (+0x1b4, u32) to its category counter and is made unsellable (+0x145 = 0). The sub-tasks (two Effects) are
      cosmetic;
    * [fix-place] the remove flag (+0x184 = 1, no refund) is set only when the task's player (game+0x1d0 -> +0x9c)
      is the screen's local slot (``CGameScreen+0x308`` = +0x1070, -1 for a spectator; 0x1004847b9-0x1004847cb).
      Like a sale, ``CTowerManager::Process`` then removes the tower after its own Process (0x10016dede): in the
      upgrade's tick, the victim still runs. Its +0x185 is the constructor's 1 (``CBaseTower::CBaseTower``
      0x1002b1188), so the owner's ``CGame::HandleEvent(CTowerRemovedEvent)`` @0x1002188a0 sends
      SOpponentSoldATower (network event 16). A mirror (every field of a spectator, ``MatchConfig.spectator``)
      removes the victim only when that event arrives (@0x10021c7e4: +0x184 = 1), i.e. a ``SellTower`` input one
      latency later (real trace swamp m1, slot 1: Temple 924 bought at 12249, victim 926 still listed at 12249 and
      gone at 12250);
    * ``StartAnimation``; the live task's Process enables the bonus weapons when it ends
      (``UnknownsConfig.sacrifice_enable_delay``).

    Sim: an authoritative field sets ``flags["sold"]`` (+0x184) and emits TOWER_SOLD with value 0 (``sacrificed``);
    a spectator's mirror only marks the tower unsellable."""
    from bloonsim.engine import towers as towers_mod
    from bloonsim.engine.tasks import add_live_task
    from bloonsim.engine.weapons import weapon_range
    from bloonsim.match.events import Event, EventKind

    tower = tctx.tower
    if tower is None:
        return
    side, ctx = tctx.side, tctx.ctx
    for ws in tower.weapons:
        if ws is not None:
            ws.enabled = False
    specs = towers_mod.spec(tctx.gd, tower, towers_mod.ctx_policy(ctx)).weapons
    slot = tctx.weapon_slot
    w = specs[slot] if slot is not None and slot < len(specs) else None
    r = weapon_range(tower, w) if w is not None else f32(0.0)
    r2 = f32(r * r)
    cx, cy = tctx.origin
    kinds = ctx.unknowns.sacrifice_candidate_kinds
    if tuple(kinds) != ("tower", "subtower"):
        ctx.report_unknown("sacrifice_candidate_kinds", kinds)
    totals = [0, 0, 0, 0, 0]
    from bloonsim.match.client import is_mirror

    # the sim's fields are authoritative unless replaying a spectator or [client] the other field of local_slot
    local = not is_mirror(ctx.ms.config, int(tctx.owner_player))
    for t in list(side.towers.values()):
        if t.id == tower.id or t.kind not in kinds or t.id not in side.towers or t.flags.get("unsellable"):
            continue
        dx, dy = f32(t.x - cx), f32(t.y - cy)
        if not r2 > f32(f32(dx * dx) + f32(dy * dy)):
            continue
        c = SACRIFICE_CATEGORY.get(t.type_name, 3)
        totals[c] = (totals[c] + int(t.total_spent)) & 0xFFFFFFFF
        t.flags["unsellable"] = True  # +0x145 = 0
        if local and not t.flags.get("sold"):
            t.flags["sold"] = True  # +0x184: CTowerManager::Process removes it after its own Process
            t.flags["sacrificed"] = True
            ctx.emit(Event(kind=EventKind.TOWER_SOLD, tick=ctx.tick, player=t.owner, side=side.index,
                           data={"tower_id": t.id, "type": t.type_name, "value": 0, "sacrificed": True}))
    st = SacrificeState(id=ctx.new_id(), owner_tower=tower.id, owner_player=tctx.owner_player, totals=totals)
    if ctx.unknowns.sacrifice_enable_delay == "immediate":
        sacrifice_enable_weapons(tower, totals)
        return
    if ctx.unknowns.sacrifice_enable_delay != "animation":
        ctx.report_unknown("sacrifice_enable_delay", ctx.unknowns.sacrifice_enable_delay)
    add_live_task(side, ctx, st)


@register_live("sacrifice")
def live_sacrifice(side, gd, ctx, st) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CSacrificeTask::Process`` @0x100484bca: the sprite's animation advances ``time += dt * 1.0`` and ends at
    ``time >= till`` (CAnimationSystem::Process state 4 @0x100721e76); then EnableWeapons and Terminate."""
    tower = side.towers.get(st.owner_tower)
    if tower is None:
        st.alive = False
        return
    st.elapsed = f32(st.elapsed + f32(ctx.dt))
    if st.elapsed < SACRIFICE_ANIM_TILL:
        return
    sacrifice_enable_weapons(tower, st.totals)
    st.alive = False


def sacrifice_level(total: int) -> int:
    """Highest ``k`` with ``total > SACRIFICE_THRESHOLDS[k]`` (unsigned), -1 for none (0x1004849e3-0x1004849f4)."""
    for k in range(4, -1, -1):
        if (total & 0xFFFFFFFF) > SACRIFICE_THRESHOLDS[k]:
            return k
    return -1


def sacrifice_enable_weapons(tower: "TowerState", totals: list[int]) -> int:
    """[WS9] ``CSacrificeTask::EnableWeapons`` @0x10048499c (CONFIRMED, ES §6.1e). Per category c with level k:
    enable slot ``10 + 5c + k`` (only the highest level) and add ``k + 1`` to the bonus. Enable slot 7 (the Temple
    weapon); slot 18 too when slot 19 is enabled. Slot 7's weapon gets the per-fire modifier ``Damage x1 + bonus``
    on every shot (``AddFireCountModifier(1, ...)``, +0x80/+0x84 are the Damage pair; ``weapon+0x184 = bonus``).
    Slot 8 (EvilTemple) is enabled only when the task's fire-time stack enables it (vtable+0xd8
    CalculateWeaponSlotEnabled); no arena data sets a slot override, so it stays off. Finally every slot from 9 on
    that is still disabled loses its weapon (``CWeaponSlot::RemoveWeapon``), the sacrifice slot 9 included.
    Returns the bonus."""
    weps = tower.weapons
    bonus = 0

    def _enable(i: int) -> None:
        if i < len(weps) and weps[i] is not None:
            weps[i].enabled = True

    for c in range(5):
        k = sacrifice_level(totals[c])
        if k >= 0:
            _enable(10 + 5 * c + k)
            bonus += k + 1
    _enable(7)
    if len(weps) > 19 and weps[19] is not None and weps[19].enabled:
        _enable(18)
    if len(weps) > 7 and weps[7] is not None:
        weps[7].private["fire_modifiers"] = [(1, {"Damage": (1.0, float(f32(float(bonus))))})]
        weps[7].private["sacrifice_bonus"] = bonus
    if len(weps) >= 10:
        removed = set(tower.flags.get("removed_slots") or ())
        for i in range(9, len(weps)):
            if weps[i] is not None and not weps[i].enabled:
                weps[i] = None
                removed.add(i)
        tower.flags["removed_slots"] = tuple(sorted(removed))
    return bonus


@register("RedeployTower")
def binary_only(task: "TaskSpec", tctx: TaskContext) -> None:
    """Behaviour coded in the binary; implement each only from research (else keep raising)."""
    tctx.ctx.report_unimplemented(task.type)


# ---- Cobra x/4 Misdirection (docs/simulator/ida/misdirection.md) ----------------------------------------------------
#: CBloon::RemoveStatusEffect(~0xc00) of FireAt / the arrival: every status but Regen (0x400) and Camo (0x800)
TRANSFER_STRIP = 0xFFFFFFFFFFFFF3FF
TRANSFER_SPEED = f32(315.0)  # f32(dt * 315) per tick (Process @0x10061611a)


@dataclass(slots=True)
class TransferState:
    """Live ``CTransferGameTask`` (owner's field). ``bloon``: the bloon's id on field ``bloon_side`` (a new id once it
    moved: the receiving table is in ascending-id order); ``pos`` / ``target`` / ``arrival``: screen (world) points,
    float32 (task +0x1f8 / +0x200 / +0x208); ``transferred``: +0x210."""

    id: int
    owner_tower: int
    owner_player: int
    bloon: int
    bloon_side: int
    pos: tuple
    target: tuple
    arrival: tuple
    transferred: bool = False
    kind: str = "transfer_game"
    alive: bool = True
    remove_on_round_end: bool = False


def _world(side: "SideState", x: float, y: float) -> tuple[float, float]:
    from bloonsim.constants import FIELD_ORIGIN

    ox, oy = FIELD_ORIGIN[side.map_side]
    return f32(f32(x) + f32(ox)), f32(f32(y) + f32(oy))


def _set_local(side: "SideState", row: int, wx: float, wy: float) -> None:
    from bloonsim.constants import FIELD_ORIGIN

    ox, oy = FIELD_ORIGIN[side.map_side]
    side.bloons.x[row] = f32(wx - f32(ox))
    side.bloons.y[row] = f32(wy - f32(oy))


def _path_start(side: "SideState", gd: "GameData", ctx: "StepContext") -> tuple[float, float]:
    """``CPath::GetStartPosition`` of the field's natural path (CBloonManager +0x30d8): its first world point."""
    from bloonsim.engine.bloons import field_routes, natural_spawn_node

    r = field_routes(side, gd, ctx)[natural_spawn_node(side, gd, ctx)]
    wx, wy, _ox, _oy = r._world()
    return float(wx[0]), float(wy[0])


@register("TransferGame")
def transfer_game(task: "TaskSpec", tctx: TaskContext) -> None:
    """``CTransferGameTask::FireAt`` @0x100615e38 on the AoE's bloon (docs/simulator/ida/misdirection.md):
    CBloonMisdirectedEvent (``SPursuitInfo::HandleEvent`` @0x1002b0804 drops the bloon as an aircraft's pursuit
    target); target = arrival = the other field's natural path start, its x clamped to the owner's field edge (left
    field: max(x, rect x1); right field: min(x, rect x0)); RemoveStatusEffect(~0xc00); the Misdirection marker
    (CEffectStatusEffect 0x20000000, layers -1, duration -1: never expires); the weapon's CooldownTime +0x194 =
    CooldownTimes[bloon type] when the type is a key; +0x2f9 = 0 (inactive), +0x2fa = 1 (no movement)."""
    from bloonsim.constants import FIELD_ORIGIN, SIDE_WIDTH, STATUS_FLAGS
    from bloonsim.engine import aircraft as air
    from bloonsim.engine import status as S
    from bloonsim.engine.tasks import add_live_task

    side, gd, ctx, row = tctx.side, tctx.gd, tctx.ctx, tctx.hit_row
    if row is None:
        return
    b = side.bloons
    bid = int(b.id[row])
    for t in side.towers.values():
        if t.kind == "aircraft":
            st = air.state(t)
            if st is not None and st.pursuit == bid:
                st.pursuit = None
    other = ctx.ms.sides[1 - side.index]
    sx, sy = _path_start(other, gd, ctx)
    x0 = f32(FIELD_ORIGIN[side.map_side][0])
    edge = f32(x0 + SIDE_WIDTH) if side.map_side == "left" else x0
    tx = max(sx, edge) if side.map_side == "left" else min(sx, edge)
    S._remove_mask(side, gd, ctx, row, TRANSFER_STRIP)
    b.freeplay[row] = False  # the Freeplay status (0x400000) is among the stripped ones
    sts = b.statuses.setdefault(bid, {})
    bit = STATUS_FLAGS["Misdirection"]
    if bit not in sts:
        sts[bit] = S.StatusInstance(bit=bit, remaining=-1.0, layers_left=-1, permanent=True, duration=-1.0)
    cd = (task.params.get("CooldownTimes") or {}).get(gd.bloon_order[int(b.type_idx[row])])
    tw = tctx.tower
    if cd is not None and tw is not None and tctx.weapon_slot is not None and tw.weapons[tctx.weapon_slot] is not None:
        tw.weapons[tctx.weapon_slot].cooldown_override = f32(float(cd))
    S.set_bloon_flags(side, bid, on=S.BF_INACTIVE | S.BF_NOMOVE)
    add_live_task(side, ctx, TransferState(
        id=ctx.new_id(), owner_tower=tw.id if tw is not None else 0, owner_player=tctx.owner_player, bloon=bid,
        bloon_side=side.index, pos=_world(side, float(b.x[row]), float(b.y[row])), target=(tx, sy),
        arrival=(sx, sy)))


def _transfer_step(p: tuple, q: tuple, step: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """(new position, direction): ``d = q - p``, ``dir = d / sqrtf(|d|^2)`` ((1, 1) divisor at length 0),
    ``p + step * dir`` (float32 lanes)."""
    import math

    dx, dy = f32(q[0] - p[0]), f32(q[1] - p[1])
    ln = f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
    if ln == 0.0:
        ln = 1.0
    ux, uy = f32(dx / ln), f32(dy / ln)
    return (f32(p[0] + f32(step * ux)), f32(p[1] + f32(step * uy))), (ux, uy)


def _transfer_bloon(ms, gd, ctx, task: TransferState, src: "SideState", row: int, dst: "SideState") -> None:  # noqa: ANN001
    """``CTransferGameTask::TransferGame`` @0x1006164f4: off the owner's CBloonManager and its lists (the natural list
    among them), ``Add(b, false, false)`` @0x100109612 on the other one (its natural spawn modifiers without the rank
    increase, the Misdirection marker being present; its natural path at distance 0; the natural list; the
    CBloonSpawnedEvent), the position kept; arrival = the start of that path."""
    from bloonsim.engine import bloons as B
    from bloonsim.engine.tasks.powers_bloon import apply_at_spawn

    b, nb = src.bloons, dst.bloons
    oid = int(b.id[row])
    B.remove_bloon(src, row, counts_as_popped=True)
    node = B.natural_spawn_node(dst, gd, ctx)
    B._advance_pattern(dst, gd)
    nid = ctx.new_id()
    ti = int(b.type_idx[row])
    health, mx = float(b.health[row]), float(b.max_health[row])
    sts = b.statuses.pop(oid, {})
    if dst.spawn_modifiers:
        _t, h2, new, _up = apply_at_spawn(dst, gd, ctx, gd.bloon_order[ti], sent=False, health=mx,
                                          round_index=dst.round.round, rank_up=False)
        if h2 != mx:  # HealthMultiplier: health = max health = f32(HM * max health)
            health = mx = h2
        for k, v in new.items():
            sts.setdefault(k, v)  # AddStatusEffect refresh 0: a present type keeps its status
    r = B.field_routes(dst, gd, ctx)[node]
    _x, _y, ug_here = r.point_at(0.0)
    t = B.tables(gd)
    nb.append(id=nid, alive=True, popped=False, type_idx=ti, spawned_type_idx=int(b.spawned_type_idx[row]),
              health=health, max_health=mx, route=node, distance=0.0, x=0.0, y=0.0, camo=bool(b.camo[row]),
              regrow=bool(b.regrow[row]), regrow_timer=float(b.regrow_timer[row]), sent=False, natural=True,
              underground=bool(t.can_go_underground[ti]) and ug_here, spawn_round=int(b.spawn_round[row]),
              freeplay=bool(b.freeplay[row]))
    _set_local(dst, nb.n - 1, *task.pos)
    if sts:
        nb.statuses[nid] = sts
    for name in ("hit_ring", "moab_ancestors", "overflow", "last_damage_type", "engine_flags", "regrow_history"):
        d = getattr(b, name)
        if oid in d:
            getattr(nb, name)[nid] = d.pop(oid)
    b.ug_hold.pop(oid, None)
    dst.round.natural_alive += 1
    if dst.tasks or dst.pending_tasks:
        on_bloon_spawned(dst, gd, ctx, nid)
    wx, wy, _ox, _oy = r._world()
    task.bloon, task.bloon_side, task.transferred = nid, dst.index, True
    task.arrival = (float(wx[0]), float(wy[0]))


@register_live("transfer_game")
def live_transfer_game(side, gd, ctx, task) -> None:  # noqa: ANN001 - LiveProcessor signature
    """``CTransferGameTask::Process`` @0x10061611a (docs/simulator/ida/misdirection.md): the bloon flies
    ``f32(dt * 315)`` a tick toward the target; past the owner's field edge (left field: x >= rect x1, right field:
    x <= rect x0) it moves to the other field (:func:`_transfer_bloon`), then flies to the start of its new path; when
    the step passes it (``(arrival - p) . dir < 0``) it is put there, made active and movable again, its statuses but
    Regen / Camo removed (the Misdirection marker with them), and the task ends."""
    from bloonsim.constants import FIELD_ORIGIN, SIDE_WIDTH
    from bloonsim.engine import status as S
    from bloonsim.engine.targeting import row_of

    ms = ctx.ms
    bs = ms.sides[task.bloon_side]
    row = row_of(bs, task.bloon)
    if row is None or not bool(bs.bloons.alive[row]):
        task.alive = False
        return
    step = f32(f32(ctx.dt) * TRANSFER_SPEED)
    if not task.transferred:
        p, _u = _transfer_step(task.pos, task.target, step)
        task.pos = p
        _set_local(bs, row, *p)
        x0 = f32(FIELD_ORIGIN[side.map_side][0])
        if (p[0] >= f32(x0 + SIDE_WIDTH)) if side.map_side == "left" else (p[0] <= x0):
            _transfer_bloon(ms, gd, ctx, task, bs, row, ms.sides[1 - side.index])
        return
    p, (ux, uy) = _transfer_step(task.pos, task.arrival, step)
    task.pos = p
    _set_local(bs, row, *p)
    rx, ry = f32(task.arrival[0] - p[0]), f32(task.arrival[1] - p[1])
    if f32(f32(rx * ux) + f32(uy * ry)) < 0.0:
        task.pos = task.arrival
        _set_local(bs, row, *task.arrival)
        S.set_bloon_flags(bs, task.bloon, off=S.BF_INACTIVE | S.BF_NOMOVE)
        S._remove_mask(bs, gd, ctx, row, TRANSFER_STRIP)
        task.alive = False
