"""Named scenarios ("zoos") for engine-vs-engine diffs: ``tools/diff_engines.py --zoo NAME`` and tests.  [C2/C6]

A zoo is a scenario state built with ``match.scenario`` (towers along the first route of each field, natural round
``round`` plus a full send queue on both fields, lives 10**6) and the actions submitted at its first tick (Bloon
Boost for ``boost`` zoos). Names:

* ``idle`` / ``idle_boost``: no towers (the stage 1 native path: bloons, spawning, rounds, cash, sends);
* ``stage2a_park`` / ``stage2a_rift`` / ``stage2a_hydro`` / ``stage2a_mine``: the stage 2a native zoos (as in
  ``tests/fast/test_full_tick.py``);
* ``meta``: the meta strategy's loadout towers;
* ``groupN``: the tower zoo groups of ``test_core_diff.py`` (every loadout tower, three per group);
* ``tower:<TypeName>``: four copies of one tower type (two per upgrade path), loadout filled with other towers;
* package 4 (modifiers): ``village`` / ``village_mix`` (Village auras over native towers), ``village_cta`` (Call To
  Arms used), ``tower_boost`` / ``village_boost`` (Tower Boost used on both fields), ``bucc_aura`` (Buccaneer x/2
  x/3 Crow's Nest), ``dart_fanclub`` (Super Monkey Fan Club used).
* package 7 (sub-towers): ``ninja`` / ``ninja_mix`` with the ``begin_shadow`` prelude (every inactive ability slot,
  the Ninja's Shadow Double, wound up in the state: no Python tick; its first TOWERS phase builds the shadows).

A tower entry ``Type@a/b`` places that crosspath (``a`` tiers on path 1, ``b`` on path 2, the higher path bought
first) instead of the ``tiers`` combo. A zoo's ``prelude`` runs one tick on the Python engine before the zoo starts
(the actions the C++ engine does not apply natively): ``tower_boost`` = ActivatePower(TowerPower_Boost) for both
players, ``abilities`` = UseAbility on every tower with an ability. ``--tiers`` / ``--round`` / ``--map`` override a
zoo's values.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from bloonsim.match.config import Loadout, MatchConfig

BLOON_BOOST = "BloonPower_Boost"
SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
_FILLERS = ("DartMonkey", "TackTower", "SuperMonkey", "BombTower")


@dataclass(frozen=True)
class Zoo:
    towers: tuple[str, ...]  # placed tower types (each placed twice per field, two upgrade paths)
    tiers: int = 2
    round: int = 25
    map: str = "park"
    boost: bool = False
    loadout: tuple[str, ...] | None = None  # None = ``towers`` (three distinct types)
    ticks: int = 600  # default length of a diff run
    prelude: tuple[str, ...] = ()  # "tower_boost" / "abilities": one Python tick before the zoo starts


TOWER_BOOST = "TowerPower_Boost"
_MODS_LOADOUT = ("MonkeyVillage", "DartMonkey", "TackTower")

FIXED: dict[str, Zoo] = {
    "idle": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, ticks=3000),
    "idle_boost": Zoo((), loadout=("DartMonkey", "TackTower", "BombTower"), round=28, boost=True, ticks=3000),
    "stage2a_park": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park"),
    "stage2a_rift": Zoo(("DartlingGun", "MonkeyBuccaneer", "DartMonkey"), 2, 20, "the_rift"),
    "stage2a_hydro": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 3, 32, "hydro_dam"),
    "stage2a_mine": Zoo(("TackTower", "SuperMonkey", "DartlingGun"), 3, 28, "mine"),
    # package 4 (fs_modifiers.cpp)
    "village": Zoo(("MonkeyVillage", "DartMonkey", "TackTower"), 2, 25, "park"),
    "village_mix": Zoo(("MonkeyVillage@2/2", "DartMonkey", "SuperMonkey", "MonkeyVillage@0/3", "DartMonkey@0/2"), 3,
                       28, "mine", loadout=("MonkeyVillage", "DartMonkey", "SuperMonkey")),
    "village_cta": Zoo(("MonkeyVillage@2/4", "DartMonkey", "TackTower"), 2, 25, "park", prelude=("abilities",)),
    "tower_boost": Zoo(("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park", prelude=("tower_boost",)),
    "village_boost": Zoo(("MonkeyVillage@2/2", "DartMonkey", "TackTower"), 2, 26, "interchange",
                         prelude=("tower_boost",), loadout=_MODS_LOADOUT),
    # Buccaneer x/2+ (Crow's Nest: a TowerModifier slot whose root task is in DisabledTasks, so it compiles and never
    # fires) next to Villages
    "bucc_aura": Zoo(("MonkeyBuccaneer@2/2", "MonkeyBuccaneer@0/3", "MonkeyVillage@2/2", "MonkeyBuccaneer@1/2"), 3,
                     26, "park", loadout=("MonkeyBuccaneer", "MonkeyVillage", "DartMonkey")),
    "dart_fanclub": Zoo(("DartMonkey@2/4", "DartMonkey@4/2", "TackTower"), 2, 25, "park", prelude=("abilities",),
                        loadout=("DartMonkey", "TackTower", "SuperMonkey")),
    # Villages over Banana Farms and Monkey Farmers (package 5): RandomFire snapshots, the farmer's CollectCollectables
    # range through Mod.TargetRange on its snapshot
    "village_farm": Zoo(("MonkeyVillage@2/2", "BananaFarm@2/2", "MonkeyFarmer", "MonkeyVillage@1/2"), 2, 24, "park",
                        loadout=("MonkeyVillage", "BananaFarm", "MonkeyFarmer")),
    # the abilities only begin (WINDUP) in the start state: the TowerModifier tasks fire in the zoo's first tick, on
    # each engine (the native fire-time handler)
    "ability_fire": Zoo(("DartMonkey@2/4", "MonkeyVillage@2/4", "TackTower"), 2, 27, "mine",
                        prelude=("begin_abilities",)),
    # package 2 (non-Forward movements, fs_projectiles.cpp): MOAB Takedown harpoons (Harpoon task, ReturnToSender
    # without StartOnTarget, CHarpoon::OnCutOffEnd) begun in the start state; Glaive ricochets (GoToTarget) next to
    # MotionCurve boomerangs; Subs (Target homing, the bloon events) and Bloonchipper grabs (ReturnToSender + the store)
    "bucc_harpoon": Zoo(("MonkeyBuccaneer@2/4", "MonkeyBuccaneer@0/4", "DartMonkey"), 2, 30, "park",
                        prelude=("begin_abilities",), loadout=("MonkeyBuccaneer", "DartMonkey", "TackTower")),
    "boomer_glaive": Zoo(("BoomerangThrower@3/2", "BoomerangThrower@3/0", "BoomerangThrower@1/3"), 2, 26, "mine",
                         loadout=("BoomerangThrower", "DartMonkey", "TackTower")),
    "sub_chipper": Zoo(("MonkeySub@2/2", "Bloonchipper@3/2", "MonkeySub@0/3", "Bloonchipper@4/2"), 2, 27,
                       "interchange", loadout=("MonkeySub", "Bloonchipper", "DartMonkey")),
    # package 6 (fs_aircraft.cpp): Monkey Ace FollowPath planes (figure-8 / circle paths; 4/0 Spectre fires in
    # sequence), Heli Pilot list aircraft in FollowPlayer (fixed movement target), Villages over aircraft
    "ace": Zoo(("MonkeyAce", "MonkeyAce@2/0", "MonkeyAce@1/0", "MonkeyAce@4/0"), 0, 25, "park",
               loadout=("MonkeyAce", "DartMonkey", "TackTower")),
    "heli": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                loadout=("HeliPilot", "DartMonkey", "TackTower")),
    "ace_paths": Zoo(("MonkeyAce", "MonkeyAce@2/0", "MonkeyAce@1/0", "MonkeyAce@4/0"), 0, 25, "park",
                     loadout=("MonkeyAce", "DartMonkey", "TackTower"), prelude=("warm:90", "ace_path")),
    "heli_cursor": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                       loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("cursor",)),
    "heli_pursuit": Zoo(("HeliPilot@2/0", "HeliPilot@2/1", "HeliPilot@3/2", "HeliPilot@0/2"), 0, 25, "park",
                        loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("pursuit",)),
    "heli_lock": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                     loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("lock",)),
    "heli_patrol": Zoo(("HeliPilot", "HeliPilot@2/0", "HeliPilot@3/2", "HeliPilot@1/3"), 0, 25, "park",
                       loadout=("HeliPilot", "DartMonkey", "TackTower"), prelude=("patrol",)),
    "air_village": Zoo(("MonkeyAce@2/0", "HeliPilot@2/1", "MonkeyVillage@2/2", "HeliPilot@0/2"), 0, 26, "mine",
                       loadout=("MonkeyAce", "HeliPilot", "MonkeyVillage")),
    # package 2 x 6: aircraft Target projectiles (Ace 3/0 Neva-Miss darts, Heli 4/x Apache missiles)
    "air_target": Zoo(("MonkeyAce@3/0", "HeliPilot@4/0", "MonkeyAce@3/0", "HeliPilot@4/2"), 0, 27, "park",
                      loadout=("MonkeyAce", "HeliPilot", "DartMonkey")),
    # package 6+ (fs_aircraft.cpp): LaunchAircraft planes. Phoenix (Apprentice x/4 ability, begun in the start state:
    # PathOrigin centre, circle path, Duration 23 s), Supply Drop (Sniper x/4 ability: custom path from two RNG draws per
    # node, RandomFire crates, TerminateAtEndOfPath), Aircraft Carrier (Buccaneer 4/x, launched on its own: curve
    # flight to the parent mode's target, MaxAircraft 3, removal without a target)
    "phoenix": Zoo(("MonkeyApprentice@0/4", "MonkeyApprentice@1/4", "DartMonkey"), 0, 25, "park",
                   loadout=("MonkeyApprentice", "DartMonkey", "TackTower"), prelude=("begin_abilities",), ticks=1800),
    "supply_drop": Zoo(("SniperMonkey@0/4", "SniperMonkey@2/4", "DartMonkey"), 0, 25, "park",
                       loadout=("SniperMonkey", "DartMonkey", "TackTower"), prelude=("begin_abilities",), ticks=1200),
    "carrier": Zoo(("MonkeyBuccaneer@4/0", "MonkeyBuccaneer@4/2", "DartMonkey"), 0, 25, "park",
                   loadout=("MonkeyBuccaneer", "DartMonkey", "TackTower"), ticks=1800),
    # status-applying aircraft whose towers the sale tests sell (GoneTower shared by statuses and projectiles): Heli
    # x/3 Downdraft (MoveToPath), Ace 4/0 Spectre, carriers (MultiLayerDamage strafes)
    "air_sale": Zoo(("HeliPilot@1/3", "MonkeyAce@4/0", "MonkeyBuccaneer@4/0"), 0, 26, "park",
                    loadout=("HeliPilot", "MonkeyAce", "MonkeyBuccaneer"), ticks=900),
    # package 7 (fs_subtowers.cpp): Ninjas whose inactive Shadow Double slot is wound up (begin_shadow): the first
    # TOWERS phase fires it (RandomFire placement search, CreateTower), the shadow Ninjas join after the loop
    # (pending_add, draw sort), shoot, and leave when their round-time TowerLifetime (10 s) runs out
    "ninja": Zoo(("NinjaMonkey@2/0", "NinjaMonkey@4/0", "NinjaMonkey@0/3", "NinjaMonkey@3/2"), 0, 25, "park",
                 loadout=("NinjaMonkey", "DartMonkey", "TackTower"), prelude=("begin_shadow",)),
    "ninja_mix": Zoo(("NinjaMonkey", "DartMonkey@2/2", "NinjaMonkey@3/0", "MonkeyVillage@2/2"), 0, 27, "mine",
                     loadout=("NinjaMonkey", "DartMonkey", "MonkeyVillage"), prelude=("begin_shadow",)),
    # package 1+ (fs_status.cpp weapon status fire, RemoveStatusEffect): Ice Towers of every path (Snap Freeze
    # layers, Arctic Wind, Viral Frost spreading through GetLastBloon, Ice Shards fired from frozen bloons as they
    # pop, Absolute Zero begun), Glue 3/x and x/3 (RemoveStatusEffect Glue + Strong Glue), Sub 3/x (decamo / degrow
    # aura); camo / regrow sent waves and MOABs behind the zoo sends
    "ice": Zoo(("IceTower@2/0", "IceTower@0/2", "IceTower@3/0", "IceTower@1/2"), 0, 25, "park",
               loadout=("IceTower", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_viral": Zoo(("IceTower@4/0", "IceTower@4/2", "DartMonkey@2/2", "IceTower@4/1"), 0, 27, "mine",
                     loadout=("IceTower", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_shards": Zoo(("IceTower@0/3", "IceTower@2/3", "TackTower@2/2", "IceTower@1/3"), 0, 28, "park",
                      loadout=("IceTower", "TackTower", "DartMonkey"), prelude=("camo_regrow",)),
    "ice_abs": Zoo(("IceTower@0/4", "IceTower@2/4", "SuperMonkey@2/2", "IceTower@4/2"), 0, 30, "interchange",
                   loadout=("IceTower", "SuperMonkey", "DartMonkey"), prelude=("begin_abilities", "camo_regrow")),
    "glue_rs": Zoo(("GlueGunner@3/0", "GlueGunner@4/2", "GlueGunner@0/3", "GlueGunner@2/3", "DartMonkey@2/2"), 0, 26,
                   "park", loadout=("GlueGunner", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "sub_rs": Zoo(("MonkeySub@3/0", "MonkeySub@4/2", "MonkeySub@3/2", "DartMonkey@2/2"), 0, 26, "mine",
                  loadout=("MonkeySub", "DartMonkey", "TackTower"), prelude=("camo_regrow",)),
    "ice_glue_sub": Zoo(("IceTower@4/0", "GlueGunner@3/2", "MonkeySub@3/0", "IceTower@0/3"), 0, 29, "hydro_dam",
                        loadout=("IceTower", "GlueGunner", "MonkeySub"), prelude=("camo_regrow",)),
    # package 3 (fs_tasks.cpp), abilities begun in the start state: MultiFire ShotDelay timers (Blade Maelstrom),
    # TimerFire (MOAB Assassin, Bloonchipper x/4), AoE Duration
    "tasks_timers": Zoo(("TackTower@2/4", "BombTower@2/4", "Bloonchipper@2/4", "BombTower@4/2"), 0, 27, "park",
                        loadout=("TackTower", "BombTower", "Bloonchipper"), prelude=("begin_abilities",)),
    # ChainTasks (Apprentice lightning, Energy Beacon), Effect with sub-tasks (Engineer sentries, 3/x foam
    # RandomFire path search)
    "tasks_chain": Zoo(("MonkeyApprentice@2/2", "MonkeyVillage@4/1", "MonkeyEngineer@3/2", "MonkeyApprentice@3/0"),
                       0, 26, "mine", loadout=("MonkeyApprentice", "MonkeyVillage", "MonkeyEngineer")),
    # weapon control (Rocket Storm EnableWeaponSlot, Boomerang 4/x RestoreAmmo), RayIntersect (Ray of Doom), Sub
    # RemoveStatusEffect (decamo); Sub x/4 First Strike (DamageSpread) needs a target to begin: tests/fast/
    # test_tasks_native.py fires it through UseAbility
    "tasks_weapons": Zoo(("DartlingGun@2/4", "BoomerangThrower@4/2", "MonkeySub@2/3", "DartlingGun@4/1"), 0, 28,
                         "interchange", loadout=("DartlingGun", "BoomerangThrower", "MonkeySub"),
                         prelude=("begin_abilities",)),
    # BloonSpawnedEvent (Sabotage Supply Lines), RandomFire OnlyTargetPathLocations (Spike Storm, spikes), Mortar
    "tasks_spawn": Zoo(("NinjaMonkey@2/4", "SpikeFactory@2/4", "MortarTower@2/4", "SpikeFactory@4/2"), 0, 25, "park",
                       loadout=("NinjaMonkey", "SpikeFactory", "MortarTower"), prelude=("begin_abilities",),
                       ticks=1200),
}


def zoo_names(gd: Any = None) -> list[str]:
    names = list(FIXED) + ["meta"]
    if gd is not None:
        names += [f"group{i}" for i in range(len(_groups(gd)))]
    return names + ["tower:<TypeName>"]


def _groups(gd: Any) -> list[tuple[str, ...]]:
    from .helpers import zoo_towers

    names = zoo_towers(gd)
    out = [tuple(names[i:i + 3]) for i in range(0, len(names), 3)]
    out[-1] = tuple((list(out[-1]) + names)[:3])
    return out


def get_zoo(gd: Any, name: str, **override: Any) -> Zoo:
    """The zoo called ``name`` (KeyError with the known names otherwise), with ``override`` fields applied."""
    if name in FIXED:
        z = FIXED[name]
    elif name == "meta":
        from .helpers import strategy

        z = Zoo(tuple(strategy("meta").towers), tiers=3, round=25)
    elif name.startswith("group") and name[5:].isdigit():
        z = Zoo(_groups(gd)[int(name[5:])], tiers=4, round=25)
    elif name.startswith("tower:"):
        t = name.split(":", 1)[1]
        if t not in gd.towers:
            raise KeyError(f"unknown tower type {t!r}")
        z = Zoo((t,), loadout=(t,) + tuple(f for f in _FILLERS if f != t)[:2])
    else:
        raise KeyError(f"unknown zoo {name!r}; known: {', '.join(zoo_names(gd))}")
    return replace(z, **{k: v for k, v in override.items() if v is not None})


def zoo_state(gd: Any, zoo: Zoo, core: str = "py", seed: int = 5) -> Any:
    """The zoo's start state (towers placed as ``tests/fast/helpers.zoo_state`` places them)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    from .helpers import _combo

    def seq_of(name: str, k: int, n: int) -> tuple[str, tuple[int, ...]]:
        if "@" not in name:
            return name, _combo(gd, name, (k * 2 // n) % 2, zoo.tiers)
        base, ab = name.split("@", 1)
        a, b = (int(x) for x in ab.split("/"))
        hi, lo_ = (0, 1) if a >= b else (1, 0)
        return base, (hi,) * max(a, b) + (lo_,) * min(a, b)

    lo = Loadout(tuple(dict.fromkeys(x.split("@")[0] for x in (zoo.loadout or zoo.towers))))
    cfg = MatchConfig(map_name=zoo.map, loadouts=(lo, lo), seed=seed, core=core)
    placed = zoo.towers + zoo.towers if len(zoo.towers) > 1 else zoo.towers * 4
    specs = []
    for side in cfg.map_sides:
        routes = side_routes(gd, zoo.map, side, UnknownsConfig().link_flag_underground_bit)
        r = routes[min(routes)]
        n = len(r.xs)
        out = []
        for k, name in enumerate(placed):
            j = int((k + 1) * (n - 1) / (len(placed) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            x = min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0)
            y = min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0)
            tname, seq = seq_of(name, k, len(placed))
            out.append(TowerSpec(tname, x, y, seq))
        specs.append(tuple(out))
    elapsed = {BLOON_BOOST: 1000.0} if zoo.boost else {}
    if "tower_boost" in zoo.prelude:
        elapsed[TOWER_BOOST] = 1000.0
    sc = Scenario(config=cfg, round=zoo.round, time_into_round=0.0,
                  players=tuple(PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i],
                                           power_elapsed=dict(elapsed)) for i in (0, 1)),
                  incoming_sends=((), ()) if "camo_regrow" in zoo.prelude else (SENDS, SENDS), trust_positions=True)
    st = build_state(sc, gd)
    if "begin_abilities" in zoo.prelude:
        _begin_abilities(gd, st)
    if "begin_shadow" in zoo.prelude:
        _begin_abilities(gd, st, inactive=True)
    if "camo_regrow" in zoo.prelude:
        _camo_regrow_sends(gd, st)
    state_only = {"begin_abilities", "begin_shadow", "camo_regrow"}
    return run_prelude(gd, st, zoo.prelude) if set(zoo.prelude) - state_only else st


#: [pkg1+] camo / regrow sent waves queued on both fields by the ``camo_regrow`` prelude (state only, no Python tick)
#: in place of the zoo sends (the same bloonsets, with the SendBloons camo / regrow modifiers)
CAMO_REGROW_SENDS = (("CeramicGroup1", True, True), ("RainbowGroup1", True, False), ("ZebraGroup1", False, True),
                     ("MOABSpaced1", True, False), ("LeadGroup1", True, True))


def _camo_regrow_sends(gd: Any, state: Any) -> None:
    """Queue :data:`CAMO_REGROW_SENDS` behind the zoo's sends (``spawning.enqueue_sent_wave`` as a SendBloons with
    the camo / regrow modifiers; a full queue keeps what fits)."""
    from bloonsim.engine import spawning
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=state, gd=gd, tick=state.tick)
    for i, side in enumerate(state.sides):
        ctx.slot = i
        for name, camo, regrow in CAMO_REGROW_SENDS:
            if spawning.is_send_queue_full(side):
                break
            spawning.enqueue_sent_wave(side, gd, ctx, name, camo=camo, regrow=regrow, sender=1 - i)


def _begin_abilities(gd: Any, state: Any, inactive: bool = False) -> None:
    """What the UseAbility action does (engine.abilities.use_ability, ``begin=True``): BeginFiring on every ability
    slot, so the TOWERS phase of the next tick fires it. ``inactive``: only the slots that are not active (a Ninja's
    Shadow Double: a committed wind-up fires whatever the slot enable, engine.weapons._process_weapon)."""
    from bloonsim.engine.weapons import begin_firing

    for side in state.sides:
        for t in side.towers.values():
            rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
            for slot, w in enumerate(rt.weapons):
                ws = t.weapons[slot] if slot < len(t.weapons) else None
                if w is None or not w.params.get("ManuallyFired") or ws is None or (inactive and ws.enabled):
                    continue
                assert begin_firing(side, t, ws, w)




def prelude_actions(gd: Any, state: Any, prelude: tuple[str, ...]) -> list[tuple[int, Any]]:
    """(player, action) of a zoo prelude (see the module docstring)."""
    from bloonsim.match.actions import ActivatePower, UseAbility

    acts: list[tuple[int, Any]] = []
    if "tower_boost" in prelude:
        acts += [(p, ActivatePower(TOWER_BOOST)) for p in (0, 1)]
    if "abilities" in prelude:
        for p, side in enumerate(state.sides):
            for t in side.towers.values():
                rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
                if any(w is not None and w.params.get("ManuallyFired") for w in rt.weapons):
                    acts.append((p, UseAbility(t.id)))
    acts += _flight_actions(gd, state, prelude)
    return acts


def _flight_actions(gd: Any, state: Any, prelude: tuple[str, ...]) -> list[tuple[int, Any]]:
    """[package 6] Flight preludes (engine.aircraft.command through TowerCommand, match.apply_cursor via SetCursor):

    * ``cursor``: SetCursor(120, 100) for both players (FollowPlayer aircraft fly to it);
    * ``pursuit``: flight mode Pursuit on every aircraft that has it (Heli x/2+ path 1), LockInPlace on the others;
    * ``lock``: flight mode LockInPlace and a movement target per aircraft;
    * ``patrol``: a two-point patrol per aircraft (Heli);
    * ``ace_path``: flight_path +1 / +2 on Ace planes (they leave their path: UpdateMotionOffPath, then rejoin)."""
    from bloonsim.engine import aircraft as air
    from bloonsim.match.actions import SetCursor, TowerCommand

    acts: list[tuple[int, Any]] = []
    if "cursor" in prelude:
        acts += [(p, SetCursor(120.0, 100.0)) for p in (0, 1)]
    for p, side in enumerate(state.sides):
        k = 0
        for t in side.towers.values():
            if t.kind != "tower" or not t.children:
                continue
            plane = side.towers.get(t.children[0])
            st = air.state(plane) if plane is not None else None
            if st is None:
                continue
            modes = air.available_modes(gd, plane)
            if "pursuit" in prelude and air.LOCK_IN_PLACE in modes:
                mode = "Pursuit" if air.PURSUIT in modes else "LockInPlace"
                acts.append((p, TowerCommand(t.id, "flight_mode", (mode,))))
            if "lock" in prelude and air.LOCK_IN_PLACE in modes:
                acts.append((p, TowerCommand(t.id, "flight_mode", ("LockInPlace",))))
                acts.append((p, TowerCommand(t.id, "move_target", (40.0 + 50.0 * k, 80.0 + 40.0 * k))))
            if "patrol" in prelude and air.PATROL in modes:
                acts.append((p, TowerCommand(t.id, "patrol", (30.0 + 20.0 * k, 50.0, 210.0 - 20.0 * k, 280.0))))
            if "ace_path" in prelude and st.mode == air.FOLLOW_PATH:
                acts.append((p, TowerCommand(t.id, "flight_path", (1 + k % 2,))))
            k += 1
    return acts


def run_prelude(gd: Any, state: Any, prelude: tuple[str, ...]) -> Any:
    """One tick on the Python engine with the prelude's actions (every one must be accepted)."""
    from bloonsim.match.match import Match

    m = Match.from_state(state, gd)
    # "warm:N": N Python ticks before the prelude's actions (aircraft already in flight)
    warm = sum(int(x.split(":", 1)[1]) for x in prelude if x.startswith("warm:"))
    if warm:
        m.step(warm)
        state = m.state
    acts = prelude_actions(gd, state, prelude)
    for p, a in acts:
        m.submit(p, [a])
    n0 = len(m.state.action_results)
    m.step(1)
    res = m.state.action_results[n0:]
    bad = [r for r in res if not r.accepted]
    assert len(res) == len(acts) and not bad, f"prelude {prelude}: rejected {bad}"
    return m.state


def zoo_actions(zoo: Zoo, tick: int) -> list[tuple[int, Any]]:
    """``(submit tick, StampedAction)`` of the zoo's opening actions (Bloon Boost on both fields)."""
    from bloonsim.match.actions import ActivatePower, StampedAction

    if not zoo.boost:
        return []
    return [(tick, StampedAction(tick=tick, player=p, seq=-1, action=ActivatePower(BLOON_BOOST))) for p in (0, 1)]
