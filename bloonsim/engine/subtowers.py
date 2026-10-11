"""Sub-towers and aircraft (ES §6.3; partial).  [WS4]

* AIRCRAFT phase (``CAircraftManager``, run after ROUND_SPAWNING): each aircraft runs its weapons like a tower,
  then ``UpdateMotion``. Curve flight adds ``AircraftSpeed*dt`` of arc length per tick along cubic Beziers; path
  flight uses ``CPath::Move``; Heli pursuit uses a 40-unit stand-off with a x4.8 factor. Anything beyond that is
  UNKNOWN (``UnknownsConfig.return_to_sender_movement`` and later knobs).
* Lifetimes: real-time ``Duration`` always; round-time ``TowerLifetime`` only while a round is active.
* Aircraft target with the parent tower's mode through global getters (range 1000).

WS4 implementation status:
* Aircraft are ``TowerState(kind="aircraft")`` in ``side.towers`` with ``parent_id`` set and listed in the parent's
  ``children``. Their weapon specs come from ``GameData.resolved(parent).aircraft``. Weapons run through WS3's
  ``engine.weapons.process_weapon`` (which must use the parent's target mode with global getters for
  ``kind == "aircraft"``; proposed to WS3). **Motion is not simulated**: the flight paths (curves, Heli pursuit
  geometry) are not in ES, so aircraft stay where they were launched and ``return_to_sender_movement`` is reported.
* Sub-towers (sentries, ``CreateTower``) are ``TowerState(kind="subtower")`` processed by WS3's TOWERS phase like any
  tower (``round_lifetime_left`` = TowerLifetime counts only while a round is active).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import TaskSpec
    from bloonsim.data.upgrades import ResolvedTower
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.engine.tasks import TaskContext
    from bloonsim.engine.towers import TowerState
    from bloonsim.match.actions import RejectReason
    from bloonsim.match.state import MatchState


def aircraft_spec(gd: "GameData", side: "SideState", aircraft: "TowerState") -> "ResolvedTower | None":
    """Resolved aircraft definition: ``GameData.resolved(parent type, parent purchase sequence).aircraft``; a
    launched aircraft ([WS4b] ``flags["launched"]``) uses its own .tower (no upgrades)."""
    if aircraft.flags.get("launched"):
        return gd.resolved(aircraft.type_name, tuple(aircraft.upgrade_seq))
    parent = side.towers.get(aircraft.parent_id) if aircraft.parent_id is not None else None
    if parent is None:
        return None
    return gd.resolved(parent.type_name, parent.upgrade_seq).aircraft


def tower_ref_name(ref: Any) -> str:
    """``"AircraftCarrier.tower"`` -> ``"AircraftCarrier"`` (task data names towers with the file extension)."""
    s = str(ref)
    return s[:-6] if s.endswith(".tower") else s


def tick_lifetime(side: "SideState", ctx: "StepContext", tower: "TowerState") -> bool:
    """``CBaseTower::Process`` lifetimes (ES §6.3): the real-time ``Duration`` always runs; the round-time
    ``TowerLifetime`` only while a round is active. Returns True when the tower expired."""
    expired = False
    if tower.lifetime_left is not None:
        tower.lifetime_left = f32(tower.lifetime_left - ctx.dt)
        expired = expired or tower.lifetime_left <= 0.0
    if tower.round_lifetime_left is not None and side.round.active:
        tower.round_lifetime_left = f32(tower.round_lifetime_left - ctx.dt)
        expired = expired or tower.round_lifetime_left <= 0.0
    return expired


def update_motion(side: "SideState", gd: "GameData", ctx: "StepContext", aircraft: "TowerState") -> None:
    """``CAircraft::UpdateMotion``: not simulated (ES §6.3 gives only an outline; ES UNKNOWN 5)."""
    from bloonsim.unknowns import require

    if require(ctx.unknowns, "return_to_sender_movement", ctx.unknowns.return_to_sender_movement) is None:
        ctx.report_unknown("return_to_sender_movement", "aircraft motion")


def process_aircraft(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase AIRCRAFT for field ``ctx.slot``. Wave-1 seam default: a no-op while no aircraft exists."""
    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    aircraft = [t for t in side.towers.values() if t.kind == "aircraft"]
    if not aircraft:
        return
    from bloonsim.engine.modifiers import recombine_if_dirty
    from bloonsim.engine.towers import remove_tower
    from bloonsim.engine.weapons import process_weapon

    for a in aircraft:
        if a.id not in side.towers:
            continue
        if tick_lifetime(side, ctx, a):
            remove_tower(side, ctx, a.id)
            continue
        spec = aircraft_spec(gd, side, a)
        if spec is None:
            ctx.report_unimplemented("aircraft without parent")
            continue
        if a.enabled:
            recombine_if_dirty(side, gd, ctx, a)
            for ws in a.weapons:
                if ws is None or ws.slot >= len(spec.weapons):
                    continue
                w = spec.weapons[ws.slot]
                if w is not None:
                    process_weapon(side, gd, ctx, a, ws, w)
        update_motion(side, gd, ctx, a)


def _create(tctx: "TaskContext", type_name: str, x: float, y: float, kind: str, *,
            own_definition: bool = False) -> "TowerState":
    from bloonsim.engine.towers import create_tower

    parent = tctx.tower
    assert parent is not None
    import inspect

    kw = {}
    if own_definition and "own_definition" in inspect.signature(create_tower).parameters:
        kw["own_definition"] = True  # (test doubles of create_tower may predate the keyword)
    t = create_tower(tctx.side, tctx.gd, tctx.ctx, type_name, x, y, owner=parent.owner, price_paid=0.0, kind=kind,
                     parent_id=parent.id, **kw)
    if t.id not in parent.children:
        parent.children.append(t.id)
    t.rng_state = parent.rng_state  # the tower RNG is copied to sub-objects (ES §7.1)
    return t


def launch_aircraft(task: "TaskSpec", tctx: "TaskContext") -> "TowerState | None":
    """``CLaunchAircraftTask``: create the aircraft (``Aircraft`` type, its own .tower; the data names it with the
    ``.tower`` extension) at the parent, up to ``MaxAircraft`` alive. The launch RNG draws (ES §7.1) and the flight
    path (``Path``/``PathIndex``/``UseTargetPath``) are not modelled (``UnknownsConfig.aircraft_motion``)."""
    p = task.params
    parent = tctx.tower
    ctx = tctx.ctx
    if parent is None or not p.get("Aircraft"):
        ctx.report_unimplemented("LaunchAircraft")
        return None
    type_name = tower_ref_name(p["Aircraft"])
    alive = [c for c in parent.children if (t := tctx.side.towers.get(c)) is not None and t.type_name == type_name]
    max_n = int(p.get("MaxAircraft", 1))
    if max_n >= 0 and len(alive) >= max_n:
        return None
    a = _create(tctx, type_name, parent.x, parent.y, "aircraft", own_definition=True)
    td = tctx.gd.towers.get(type_name)
    if td is not None and td.duration is not None and a.lifetime_left is None:
        a.lifetime_left = f32(float(td.duration))
    ctx.report_unknown("return_to_sender_movement", "aircraft launch RNG/path")
    return a


def spawn_aircraft(side: "SideState", gd: "GameData", ctx: "StepContext", tower: "TowerState") -> list["TowerState"]:
    """WS3 hook for a placed tower with an ``AircraftList`` (Monkey Ace, Heli Pilot): one aircraft per entry, at the
    tower, defined by the parent's resolved aircraft body (``ResolvedTower.aircraft``, IsAircraftUpgrade ops; only
    ``AircraftList[0]`` is modelled by WS1). Flight is not simulated (``UnknownsConfig.aircraft_motion``)."""
    from bloonsim.engine.towers import create_tower, tower_field

    names = [tower_ref_name(n) for n in (tower_field(gd, tower, "AircraftList", ()) or ())]
    out = []
    for i, name in enumerate(names):
        if i > 0 or name not in gd.towers:
            ctx.report_unimplemented(f"AircraftList:{name}")
            continue
        a = create_tower(side, gd, ctx, name, tower.x, tower.y, owner=tower.owner, price_paid=0.0, kind="aircraft",
                         parent_id=tower.id)
        out.append(a)
    if out and ctx.unknowns.aircraft_motion == "stay":
        ctx.report_unknown("return_to_sender_movement", "aircraft motion (aircraft_motion='stay')")
    return out


def create_subtower(task: "TaskSpec", tctx: "TaskContext") -> "TowerState | None":
    """``CreateTower`` (sentries): a temporary sub-tower at the task point, with ``TowerLifetime`` (round time) and,
    with ``UseParentTowerUpgradeLevel``, the parent's purchase sequence (research/towers/monkey_engineer.md). The
    child ``Tasks`` run on the new tower."""
    from bloonsim.engine.tasks import TaskContext, run_tasks

    p = task.params
    parent = tctx.tower
    if parent is None or not p.get("TowerType"):
        tctx.ctx.report_unimplemented("CreateTower")
        return None
    x, y = tctx.target_point if tctx.target_point is not None else tctx.origin
    t = _create(tctx, str(p["TowerType"]), f32(x), f32(y), "subtower")
    if p.get("UseParentTowerUpgradeLevel"):
        t.upgrade_seq = tuple(parent.upgrade_seq)
        t.modifiers_dirty = True
    if p.get("TowerLifetime") is not None:
        t.round_lifetime_left = f32(float(p["TowerLifetime"]))
    if task.children:
        sub = TaskContext(side=tctx.side, gd=tctx.gd, ctx=tctx.ctx, owner_player=tctx.owner_player, tower=t,
                          weapon_slot=None, origin=(t.x, t.y), target_point=(t.x, t.y), extra=dict(tctx.extra))
        run_tasks(task.children, sub)
    return t


def tower_command(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, tower_id: int, command: str,
                  args: tuple[Any, ...] = ()) -> "RejectReason | None":
    """``TowerCommand`` actions (heli flight mode, redeploy, ...). None is modelled yet (aircraft motion is not
    simulated, ES UNKNOWN 5): reports UNIMPLEMENTED and returns ``RejectReason.UNSUPPORTED`` (None = accepted)."""
    from bloonsim.match.actions import RejectReason

    side = ms.sides[player]
    t = side.towers.get(tower_id)
    if t is None:
        return RejectReason.NO_SUCH_TOWER
    if t.owner != player:
        return RejectReason.NOT_OWNER
    ctx.report_unimplemented(f"TowerCommand:{command}")
    return RejectReason.UNSUPPORTED
