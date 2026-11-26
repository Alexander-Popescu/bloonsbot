"""GameData -> the static tables of the full-tick C++ engine (``bloonsim._cfull.Data``).  [perf]

Everything numeric is computed here with the Python reference functions where the reference precomputes it too
(wave timings, sprite bounds), so the C++ side copies values instead of re-deriving them. Memoized per GameData.
"""

from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim.constants import BLOON_TYPE_FLAGS, DAMAGE_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG, STATUS_FLAGS
from bloonsim.f32 import f32
from bloonsim.fast import lib_or_raise

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

_DATA: "weakref.WeakKeyDictionary[Any, Any]" = weakref.WeakKeyDictionary()

RULE_FLOATS = ("start_cash", "give_cash_amount", "give_cash_timer", "give_cash_amount_modifier", "min_give_cash_amount",
               "max_give_cash_amount", "bloon_spawn_income_mul", "monkey_town_income_multiplier",
               "initial_round_delay", "bloon_spawn_time_mul", "bloon_spawn_gap_mul", "speed_modifier",
               "difficulty_bloon_speed_increase_per_round", "difficulty_moab_health_increase_per_round",
               "bloon_unlock_round_multiplier", "camo_cost_mod", "regen_cost_mod", "power_energy_cost",
               "power_global_cooldown")
RULE_INTS = ("target_round", "difficulty_bloon_speed_round", "difficulty_moab_health_round",
             "difficulty_moab_full_strength_round", "bloon_unlock_round_offset", "camo_unlock_round",
             "regen_unlock_round", "health_limit")  # [sim-lives-native] health_limit: economy.give_lives
#: [sim-lives-native] use_single_life: collectables.collected_lives (health gain 0)
RULE_BOOLS = ("pause_between_rounds", "disable_regen_bloons", "can_send_bloons", "use_single_life",
              "bloon_spawn_send_to_self")  # [pwf] Play With Fire: a send also enters the sender's own field


def _scene(gd: "GameData", name: str, scene: str | None) -> tuple[str, Any]:
    from bloonsim.data.sprite_sizes import BLOON_SCENE_BOUNDS

    bb = BLOON_SCENE_BOUNDS.get(scene) if scene else None
    if bb is None:
        return (str(scene or ""), None)
    sc = getattr(gd.bloons[name], "scale", None)
    s = f32(sc if sc is not None else 1.0)
    return (str(scene), tuple(f32(s * f32(s * v)) for v in bb))


def _bloons(gd: "GameData") -> list[tuple]:
    order = tuple(gd.bloon_order)
    index = {n: i for i, n in enumerate(order)}
    mods = gd.rules.bloon_initial_health_modifier
    out = []
    for name in order:
        d = gd.bloons[name]
        imm = 0
        for t in d.damage_immunity:
            imm |= DAMAGE_TYPE_FLAGS.get(t, 0)
        sbits = 0
        for s in d.status_immunity:
            sbits |= STATUS_FLAGS.get(s, 0)
        raw = getattr(d, "raw", None) or {}
        sf = raw.get("SpriteFile")
        sprite_file = _scene(gd, name, str(sf)) if sf else None
        levels: tuple = ()
        if not sf and raw.get("SpriteFilesAtDamageLevels"):
            levels = tuple((float(thr),) + _scene(gd, name, str(sc)) for sc, thr in raw["SpriteFilesAtDamageLevels"])
        hm = float(mods[name]) if (mods and name in mods) else None
        out.append((name, int(d.rbe), int(BLOON_TYPE_FLAGS[name]), bool(d.is_moab_class),
                    tuple(index[c[:-6] if c.endswith(".bloon") else c] for c in d.children),
                    bool(d.can_go_underground), "Camo" in d.status_immunity, "Regen" in d.status_immunity,
                    float(d.base_speed), float(d.speed_multiplier), float(d.initial_health), hm, float(d.radius),
                    float(d.hit_addon), imm, name == "Lead", sbits, sprite_file, levels))
    return out


def _rounds(gd: "GameData") -> list[tuple]:
    from bloonsim.engine.spawning import natural_wave_runtime, spawn_window

    rules = gd.rules
    out = []
    for rnd in gd.rounds:
        waves = []
        for w in rnd.waves:
            rt = natural_wave_runtime(w, rules, generated=rnd.generated)
            waves.append((rt.bloon, int(rt.remaining_count), float(rt.interval), float(rt.timer), bool(rt.camo),
                          bool(rt.regrow)))
        out.append((bool(rnd.generated), float(spawn_window(rnd, rules)), waves))
    return out


def _powers(gd: "GameData") -> list[tuple]:
    from bloonsim.match.powers import power_weapon

    out = []
    for name, pd in gd.powers.items():
        sm = None
        w = power_weapon(gd, pd)
        if w is not None:
            for t in w.tasks:
                if t.type == "ApplyBloonSpawnModifier":
                    p = t.params
                    from bloonsim.engine.status import affects_flag

                    sm = (float(f32(float(p.get("Duration", 0.0)))), float(p.get("SpeedMultiplier", 1.0)),
                          float(p.get("IntervalMultiplier", 1.0)), float(p.get("HealthMultiplier", 1.0)),
                          bool(p.get("AffectsChildren", True)), int(p.get("Persists", -1)),
                          int(affects_flag(p.get("Affects", "PlayerSent"))),
                          {k: v for k, v in p.items() if k != "Tasks"})
                    break
        out.append((str(name), str(pd.category or ""), int(pd.count), float(pd.max_cooldown),
                    float(getattr(pd, "min_cooldown", 0.0)), str(pd.placement_mode or ""),
                    str(pd.targeting_side or ""), sm))
    return out


def build_pack(gd: "GameData") -> dict[str, Any]:
    from bloonsim.unknowns import UnknownsConfig

    r = gd.rules
    rules: dict[str, Any] = {k: float(getattr(r, k)) for k in RULE_FLOATS}
    rules.update({k: int(getattr(r, k)) for k in RULE_INTS})
    rules.update({k: bool(getattr(r, k)) for k in RULE_BOOLS})
    rules["bloons_forced_camo"] = tuple(str(b) for b in r.bloons_forced_camo)
    sends = [(s.name, s.bloon, int(s.quantity), float(s.interval), float(s.cost), float(s.income_change),
              int(s.unlock_round_file), BLOON_TYPE_FLAGS.get(s.bloon, 0) >= MOAB_CLASS_MIN_FLAG
              if s.bloon in BLOON_TYPE_FLAGS else bool(gd.bloons[s.bloon].is_moab_class))
             for s in gd.sends]
    mt = tuple(UnknownsConfig().monkey_town_upgrade)
    return {"bloons": _bloons(gd), "rules": rules, "rounds": _rounds(gd), "sends": sends, "powers": _powers(gd),
            "damage_flags": {str(k): int(v) for k, v in DAMAGE_TYPE_FLAGS.items()},
            "status_flags": {str(k): int(v) for k, v in STATUS_FLAGS.items()},
            "monkey_town": (str(mt[0]), int(mt[1]), int(mt[2])),
            "actions": _actions_pack(gd)}


# ---- [C3] native tower actions (bloonsim/cpp/full/fs_actions.cpp) -------------------------------------------------

#: rules the action validation reads (match.match._do_place / _do_upgrade / _do_sell, tower_price, sell_value)
ACTION_RULE_FLOATS = ("price_modifier", "round_price_modifier", "sell_price_modifier", "round_sell_price_modifier")
ACTION_RULE_BOOLS = ("compound_round_price", "can_upgrade_towers", "can_sell_any_towers", "should_allow_monkey_farmer")
ACTION_RULE_INTS = ("max_upgrade_path1", "max_upgrade_path2")


def _actions_pack(gd: "GameData") -> dict[str, Any]:
    """Per tower type: base cost, upgrade prices, legal combos, the placement footprint (engine.placement.footprint_of);
    the action rules; the valid target mode names (constants.TARGET_MODE_FLAGS)."""
    from bloonsim.constants import TARGET_MODE_FLAGS
    from bloonsim.engine.placement import footprint_of

    r = gd.rules
    rules: dict[str, Any] = {k: float(getattr(r, k)) for k in ACTION_RULE_FLOATS}
    rules.update({k: bool(getattr(r, k)) for k in ACTION_RULE_BOOLS})
    rules.update({k: int(getattr(r, k)) for k in ACTION_RULE_INTS})
    towers = []
    for name, td in gd.towers.items():
        fp = footprint_of(gd, name)
        prices = getattr(td, "upgrade_prices", ((), ()))
        towers.append((str(name), float(td.base_cost), tuple(float(p) for p in prices[0]),
                       tuple(float(p) for p in prices[1]),
                       sorted((int(a), int(b)) for a, b in (getattr(td, "legal_combos", None) or ())),
                       (bool(fp.in_water), bool(fp.on_land), bool(fp.on_path), bool(fp.anywhere),
                        bool(fp.can_be_overlapped), bool(fp.use_radius), float(fp.radius), float(fp.w), float(fp.h))))
    return {"rules": rules, "towers": towers, "target_modes": tuple(str(m) for m in TARGET_MODE_FLAGS)}


def _life(gd: "GameData", type_name: str, seq: tuple[int, ...], rt: Any, tf: Any) -> dict[str, Any]:
    """What PlaceTower / UpgradeTower / SetTargeting read from the resolved tower (engine.towers.create_tower,
    apply_upgrade, _sync_weapons, match.allowed_target_modes). ``reason`` (empty = native) lists the lifecycle parts
    fs_actions.cpp does not create: lifetimes, aircraft, CanBeOverlapped (draw sort order with several such types is
    not a strict weak order)."""
    from types import SimpleNamespace

    from bloonsim.engine.towers import _has_aura, _upgrade_sets_target_mode
    from bloonsim.match.match import allowed_target_modes
    from bloonsim.unknowns import UnknownsConfig

    td = gd.towers.get(type_name)
    reasons = []
    dur = tf("Duration", None)
    if dur is not None and float(dur) > 0:
        reasons.append("Duration")
    if tf("AircraftList", ()):
        reasons.append("AircraftList")
    has_aura = _has_aura(rt)  # [pkg4] auras are native (fs_modifiers.cpp)
    sets_mode = bool(seq) and _upgrade_sets_target_mode(gd, SimpleNamespace(type_name=type_name, upgrade_seq=tuple(seq)),
                                                         seq[-1])
    # [pkg3] an upgrade-set target mode on a tower with TowerModifier tasks is native (fs_actions.cpp apply_upgrade ->
    # fs_modifiers.cpp end_upgrade_modifiers: the tower's TerminateOnUserUpgrade modifiers end at the upgrade event)
    if td is not None and bool(getattr(td, "can_be_overlapped", False)):
        reasons.append("CanBeOverlapped")
    tower = SimpleNamespace(type_name=type_name, upgrade_seq=tuple(seq))
    fake_ms = SimpleNamespace(config=SimpleNamespace(unknowns=UnknownsConfig()))
    tfm = rt.tower_fields.get("TargetingMode")
    ammo = []
    for w in rt.weapons:
        p = w.params if w is not None else {}
        ammo.append(None if w is None or p.get("TotalAmmo") is None else int(p.get("RemainingAmmo", p["TotalAmmo"])))
    return {
        "reason": ";".join(reasons),
        "targeting": str(tf("TargetingMode", "First")),
        "tf_mode": None if tfm is None else str(tfm),
        "avail": [str(m) for m in (rt.tower_fields.get("AvailableTargetModes") or ())],
        "allowed": [str(m) for m in allowed_target_modes(fake_ms, gd, tower)],  # type: ignore[arg-type]
        "placement_seq": [int(s) for s in (tf("PlacementFiringSequence", ()) or ())],
        "rotates": bool(tf("RotatesToTarget", True)),
        "has_aura": bool(has_aura),
        "swapped_last": [int(s) for s in rt.swapped_slots_last],
        "active_slots": [bool(a) for a in rt.active_slots],
        "sets_target_mode": sets_mode,
        "placement_radius": float(tf("PlacementRadius", 0.0) or 0.0),
        "new_ammo": ammo,
    }


# ------------------------------------------------------------------------------------------------------------------
# stage 2: tower specs (ResolvedTower -> the C++ weapon / task-tree tables)
# ------------------------------------------------------------------------------------------------------------------

#: TaskNode codes (bloonsim/cpp/full/fs.h TaskType; the run_task registry in fs_tasks.cpp)
TT_COSMETIC, TT_PROJECTILE, TT_DAMAGE, TT_MULTIFIRE, TT_AOE, TT_NOOP_STATUS, TT_STATUS = range(7)
#: [wave 2, package 3] TaskNode codes 30+ (fs_tasks.h TaskType3)
(TT3_TIMERFIRE, TT3_CHAIN, TT3_REMOVE_STATUS, TT3_RAY, TT3_ENABLE_SLOT, TT3_RESTORE_AMMO, TT3_EFFECT_SUB,
 TT3_DAMAGE_SPREAD, TT3_TRAP, TT3_SACRIFICE) = range(30, 40)
TT_TOWER_MODIFIER = 40  # package 4 (fs_modifiers.cpp)
TT3_SPAWN_EVENT = 45  # [package 3] BloonSpawnedEvent (fs_tasks.h TaskType3)
TT3_CHANGE_SUBTASK = 46  # [C8-5] ChangeSubtaskEnabled (fs_tasks.h TaskType3, fs_tasks.cpp do_change_subtask)
#: [status] spec keys whose weapon trees hold a StatusEffect task with a Status (bridge: a removed tower's
#: projectile carrying "gone_tower" would apply statuses with it, which stays on Python)
STATUS_SPECS: set[str] = set()
#: Projectile movement codes (fs.h MoveType; the movement registry in fs_projectiles.cpp)
MV_NONE, MV_FORWARD, MV_TARGET, MV_GOTO, MV_CURVE, MV_ROTATE, MV_RTS = range(7)
#: [package 2] Movement.Type -> code (MoveToTouch stays refused: no 6.24 data uses it)
MOVE_CODES: dict[Any, int] = {None: MV_NONE, "Forward": MV_FORWARD, "Target": MV_TARGET, "GoToTarget": MV_GOTO,
                              "MotionCurve": MV_CURVE, "RotateAroundTower": MV_ROTATE, "ReturnToSender": MV_RTS}
#: CTargetMovement::FindTarget modes (fs_move.h SeekMode)
SEEK_MODES: dict[str, int] = {"First": 1, "Last": 2, "Close": 4, "Strong": 8}

_SPECS: "weakref.WeakKeyDictionary[Any, dict[str, Any]]" = weakref.WeakKeyDictionary()


class SpecUnsupported(Exception):
    pass


# ---- what the C++ engine runs (wave 1; docs/simulator/PERFORMANCE.md section 9 "Wave 1 status") ----------------

#: Tower types re-synced in wave 1 (``bridge.NATIVE_TOWER_TYPES``). Every placed tower of such a type still passes
#: ``bridge._tower_reason`` (its upgrade path compiles, no modifiers, only the state keys below, ...).
WAVE1_TOWER_TYPES: frozenset[str] = frozenset({"DartMonkey", "TackTower", "DartlingGun", "SuperMonkey",
                                               "MonkeyBuccaneer"})
#: [wave 2, package 3] tower types made native by the remaining task types (with package 1's statuses): every
#: upgrade sequence compiles and is digest-equal (tests/fast/test_tasks_native.py test_package3_every_upgrade_sequence)
#: Mortar; Spike Factory (RandomFire path search, Spike Storm) and Glue Gunner: 91 / 91 sequences with abilities
PACKAGE3_TOWER_TYPES: frozenset[str] = frozenset({"MortarTower", "SpikeFactory", "GlueGunner"})
#: [package 4] tower types unlocked by the modifier stack (fs_modifiers.cpp): every compiling Village sequence (70 /
#: 91; 4/x Energy Beacon needs ChainTasks) is digest-equal with auras over native towers (tests/fast/
#: test_modifiers_native.py, PERFORMANCE.md §9 "Package 4 status")
#: Bomb Tower: every one of its 70 compiling upgrade sequences was digest-equal in the package-4 sweep (the 4/x
#: TimerFire tiers are refused by the spec and fall back per tower until package 3 lands).
PACKAGE4_TOWER_TYPES: frozenset[str] = frozenset({"MonkeyVillage", "BombTower"})
#: Wave 2 package 5 (fs_collectables.cpp): every Banana Farm sequence and the Monkey Farmer are digest-equal
#: (tests/fast/test_collect_native.py)
PACKAGE5_TOWER_TYPES: frozenset[str] = frozenset({"BananaFarm", "MonkeyFarmer"})
#: Wave 2 package 2 (non-Forward movements, fs_projectiles.cpp): every compiling sequence digest-equal
#: (tests/fast/test_move_native.py): Boomerang 70/91 (4/x RestoreAmmo refused), Bloonchipper 70/91 (x/4 TimerFire),
#: Sub 34/91 (RemoveStatusEffect, DamageSpread), Apprentice 14/91 (ChainTasks, LaunchAircraft)
PACKAGE2_TOWER_TYPES: frozenset[str] = frozenset({"BoomerangThrower", "Bloonchipper", "MonkeySub",
                                                  "MonkeyApprentice"})
#: TowerState.flags keys the C++ tower code reads / writes (fs_weapons.cpp, fs_towers.cpp)
NATIVE_TOWER_FLAGS: frozenset[str] = frozenset({"has_aura", "seq_groups", "seq_pos", "rotation_deg", "rot_game",
                                                "can_rotate", "facing", "sold",  # [C3] sold: fs_towers removal
                                                "prev_target_pos",  # [package 3] RandomFire path search
                                                "unsellable", "sacrificed", "removed_slots",  # [package 3] Temple
                                                "hand_aimed"})  # [dec-aim] fs_weapons.cpp wants_auto_aim
#: [package 6] TowerState.flags keys of a list aircraft (engine.towers.create_tower parent_type, engine.aircraft
#: _new_state air / rotates_to_target, set_rotation rotation_deg / facing): fs_aircraft.cpp
NATIVE_AIRCRAFT_FLAGS: frozenset[str] = frozenset({"parent_type", "has_aura", "air", "rotates_to_target", "rotation_deg",
                                                   "facing", "seq_groups", "seq_pos", "can_target_camo",
                                                   "launched"})  # [package 6+] LaunchAircraft planes
#: [package 6] tower types whose list aircraft fly natively (fs_aircraft.cpp): see PERFORMANCE.md §9 "Package 6 status"
PACKAGE6_TOWER_TYPES: frozenset[str] = frozenset({"MonkeyAce", "HeliPilot"})
#: WeaponState.private keys: FiresOnRoundEnd round count, [tv-super] weapon sprite angle and last fire direction
NATIVE_WEAPON_PRIVATE: frozenset[str] = frozenset({"rounds_since_shot", "sprite_rot", "aim_dir",
                                                   "bloon_store",  # [package 2] CBloonStore
                                                   "target_screen",  # [package 7] Overclock tap / pick
                                                   # [package 3] the Temple's per-fire modifier (fs_tasks.cpp
                                                   # with_fire_modifiers) and its bonus
                                                   "fire_modifiers", "sacrifice_bonus",
                                                   # [C8-5] ChangeSubtaskEnabled's runtime set (WeaponSt mirror)
                                                   "disabled_tasks"})
#: [package 7] (fs_subtowers.cpp) tower types made native by the sub-tower / ability port (PERFORMANCE.md §9.8); a
#: CreateTower sub-tower is gated by its parent's type; the Overclock target waits in flags["ability_target"]
#: Ninja: every sequence (91 / 91; [package 3] x/4 BloonSpawnedEvent) digest-equal with its Shadow Doubles created
#: natively (tests/fast/test_subtowers_native.py). [package 3] The Engineer and its sentry types: every compiling real
#: sequence (70 / 91: Effect with sub-tasks, TrapBloon) digest-equal; [C8-4] 91 / 91 with the 4/x Bloon Trap cash
#: (RBEProjectile > Collectable: MoneyRange = rbe_cur) native.
PACKAGE7_TOWER_TYPES: frozenset[str] = frozenset({"NinjaMonkey", "MonkeyEngineer", "MonkeyEngineerSentry",
                                                  "MonkeyEngineerSentryTier4"})
#: [sweep] ("package 9": tools/sweep_towers.py, PERFORMANCE.md §9.11) tower types no package claimed whose every
#: compiling upgrade sequence was digest-equal in the all-tower coverage sweep (both fields, park + another map, native
#: placements / upgrades / abilities / targeting / sends, digests every tick, no Python tick): Glue 19 / 91 (3/x, x/3
#: RemoveStatusEffect refused), Sniper 70 / 91 (x/4 LaunchAircraft), Mortar 91 / 91, Cobra 5 / 91 (BoostReducer,
#: PlayerDamage, BloonAdjustment: package 3). Their refused tiers fall back per tower (bridge.spec_reason).
#: [sim-cobra] Cobra 91 / 91: BloonAdjustment / BoostReducer / PlayerDamage / TransferGame are native (fs_tasks.cpp,
#: PERFORMANCE.md §9.17).
#: [package 3] RemoveStatusEffect is native: Glue compiles 91 / 91 (every sequence digest-equal with abilities,
#: test_package3_every_upgrade_sequence; Glue and Mortar are in PACKAGE3_TOWER_TYPES too).
PACKAGE9_TOWER_TYPES: frozenset[str] = frozenset({"GlueGunner", "SniperMonkey", "MortarTower", "CobraMonkey"})
#: [pkg1+] ("package 10", branch cpp-status2: the weapon status fire IceShards / ViralFrost and RemoveStatusEffect)
#: Ice Tower: every upgrade sequence (91 / 91) compiles and is digest-equal in the tower sweep (tools/sweep_towers.py,
#: PERFORMANCE.md §9.12) and tests/fast/test_ice_native.py
PACKAGE10_TOWER_TYPES: frozenset[str] = frozenset({"IceTower"})
NATIVE_TOWER_FLAGS = NATIVE_TOWER_FLAGS | {"ability_target"}
#: [sim-cobra] the Cobra's flags (fs_tasks.cpp BloonAdjustment / BoostReducer): bloon_adjustment (int), boost_reducer
#: ({"Tower" | "Bloon": float}), bloon_round_reducer (bool); bridge._tower_reason checks their types
NATIVE_TOWER_FLAGS = NATIVE_TOWER_FLAGS | {"bloon_adjustment", "boost_reducer", "bloon_round_reducer"}
#: [hand] [hand-launch] the hand (CBaseTower+0x33e, 0 right / 1 left) and the mirrored FirePosition a hand switch sets
#: until the next upgrade (engine.subtowers.tower_command switch_hand, engine.towers.apply_upgrade): carried in the
#: flags dict and read natively by fs_projectiles.cpp tower_left_hand, fs_weapons.cpp launch_position and
#: fs_actions.cpp do_command / apply_upgrade; bridge._tower_reason checks their types (int or bool)
NATIVE_TOWER_FLAGS = NATIVE_TOWER_FLAGS | {"hand", "launch_mirror"}
#: [redeploy] tower +0x146 as a RedeployTower flight leaves it (engine.aircraft.can_upgrade_flag, fs_aircraft.cpp)
NATIVE_TOWER_FLAGS = NATIVE_TOWER_FLAGS | {"can_upgrade"}
#: [package 7] TowerState.flags keys of a CreateTower sub-tower (pending until its first TOWERS loop ends)
NATIVE_SUBTOWER_FLAGS: frozenset[str] = NATIVE_TOWER_FLAGS | {"pending_add"}
#: ProjectileState.private keys of a native projectile (spawn_projectile's keys, then payload / hit id / the world
#: position shadow; "gone_tower" / "weapon_detached" are written by Python on a sale / weapon swap and only carried)
NATIVE_PROJECTILE_PRIVATE: frozenset[str] = frozenset({
    "radius", "collision", "on_hit", "on_term", "dmg_type", "dmg_types", "only_target", "ignore_status", "filter",
    "underground_ok", "lifetime", "terminate_on_zero", "remove_on_round_end", "grows_on_round_end",
    "term_tasks_only_at_zero", "terminate_on_tower_removed", "only_past_cutoff", "weapon_slot", "mv", "hid",
    "payload_fired", "wpos", "gone_tower", "weapon_detached",
    "rbe_max", "rbe_cur", "rbe_min_trav", "rbe_filter",  # [package 2] RBEProjectile
    "wse_src"})  # [pkg1+] fired by a weapon status effect (weapons.fire_from_bloon): (bloon id, status bit), carried
#: private["mv"] keys of a native movement (Forward: the normalised fire direction and the cut-off; [package 2] the
#: Target / GoToTarget / MotionCurve / RotateAroundTower / ReturnToSender keys of fs_move.h)
NATIVE_MV_KEYS: frozenset[str] = frozenset({
    "type", "fdir", "cutoff", "dir", "target", "travelled", "acs", "term_no_target", "spot", "spot_r2", "point",
    "armed", "curves", "lens", "origin", "idx", "s", "waited", "delay", "center", "angle", "turned", "returning",
    "start_on_target", "speed", "return_speed", "carried"})
#: [package 2] private["mv"]["type"] values of a native projectile
NATIVE_MV_TYPES: frozenset[Any] = frozenset({None, "Forward", "Target", "GoToTarget", "MotionCurve",
                                             "RotateAroundTower", "ReturnToSender"})
#: Task types the spec compiler refuses today, by the wave-2 file expected to port them (documentation; any other
#: unknown type is refused too)
WAVE2_TASK_TYPES: dict[str, str] = {
    "StatusEffect TargetAll / ApplyOnSpawn / ApplyForDuration": "fs_status.cpp + fs_tasks.cpp",
    "TowerModifier.Area / RoundDuration": "fs_modifiers.cpp",
    "IncomeChange (Economy powers)": "fs_powers.cpp",
    "Movement MoveToTouch": "fs_projectiles.cpp",
    # [package 3] the fs_tasks.cpp ones are all native now: [sim-cobra] the Cobra tasks BloonAdjustment /
    # BoostReducer / PlayerDamage and TransferGame (Misdirection, live "transfer_game"); [C8-5] ChangeSubtaskEnabled (Heli x/4 aircraft:
    # runtime disabled_tasks, TT3_CHANGE_SUBTASK)
}


def compile_filter(gd: "GameData", flt: Any) -> Any:
    """``targeting.compile_filter`` as plain lists (None = no filter); SpecUnsupported for other shapes."""
    from bloonsim.engine import targeting as T

    cf = T.compile_filter(gd, flt)
    if cf is T._UNSUPPORTED:
        raise SpecUnsupported("TargetingFilter shape")
    if cf is None:
        return None
    it, ist, et, est = cf
    return (None if it is None else [bool(x) for x in it], ist, None if et is None else [bool(x) for x in et], est)


def _status_names_filter(names: Any) -> Any:
    """IgnoreStatusEffect names as an Include-StatusEffect filter (camo, regen, bits)."""
    names = tuple(names or ())
    if not names:
        return None
    if not all(isinstance(s, str) for s in names):
        raise SpecUnsupported("IgnoreStatusEffect shape")
    bits = 0
    for s in names:
        bits |= STATUS_FLAGS.get(s, 0)
    return (None, ("Camo" in names, "Regen" in names, bits), None, None)


def _default_radius(gd: "GameData", weapon: Any, path: tuple[int, ...], task: Any) -> float:
    """``projectiles._default_radius`` for a task reached by ``path`` in ``weapon`` (the reference's weapon)."""
    from bloonsim.data.sprite_sizes import default_projectile_radius

    graphic = task.params.get("GraphicName")
    base = getattr(gd, "weapons", {}).get((weapon.folder, weapon.file)) if hasattr(gd, "weapons") else None
    node: Any = None
    if base is not None:
        tasks = base.tasks
        try:
            for i in path:
                node = tasks[i]
                tasks = node.children
        except (IndexError, TypeError):
            node = None
    if node is not None and node.type == task.type:
        return default_projectile_radius(node.params.get("GraphicName"))
    return default_projectile_radius(graphic)


def _angle_len(fx: float, fy: float) -> tuple[float, float]:
    """``(a0, r)`` of a sprite FirePosition as CBaseTower::SetSprite / CWeapon::SetSprite store it (float32):
    ``a0 = atan2(y, x)`` (+ 2pi when negative), ``r = sqrtf(x*x + y*y)`` (engine.weapons.launch_position /
    weapon_launch_position)."""
    import math

    fx, fy = f32(fx), f32(fy)
    a0 = f32(math.atan2(float(fy), float(fx)))
    if a0 < 0.0:
        a0 = f32(a0 + f32(2.0 * math.pi))
    return (a0, f32(math.sqrt(f32(f32(fx * fx) + f32(fy * fy)))))


def _offset_al(v: Any) -> tuple[float, float]:
    """[tv2-bucc] The stored form of a MultiFire offset (engine.tasks.core._offset_vec): (f32 atan2(y, x), sqrtf)."""
    import math

    x, y = f32(float(v[0])), f32(float(v[1]))
    return (f32(math.atan2(y, x)), f32(math.sqrt(f32(f32(x * x) + f32(y * y)))))


def _tower_fire_pos(gd: "GameData", type_name: str, seq: tuple[int, ...]) -> Any:
    """[verify1] The tower sprite's FirePosition as ``(a0, r, a0 of the left hand)``, None without one
    (engine.weapons.launch_position; [hand-launch] a left-handed tower holds (-x, y))."""
    from bloonsim.data.fire_position import fire_position

    root = getattr(gd, "root", None)
    if root is None:  # test doubles without a data root: no sprite data
        return None
    ul0 = sum(1 for p in seq if p == 0)
    tdef = gd.towers.get(type_name)
    upf = (getattr(tdef, "raw", None) or {}).get("SpriteUpgradeDefinition")
    fx, fy = fire_position(root, type_name, ul0, len(seq) - ul0, upf)
    if fx == 0.0 and fy == 0.0:
        return None
    a0, r = _angle_len(fx, fy)
    return (a0, r, _angle_len(-fx, fy)[0])


# ---- the task-type registry: one compiler per TaskType code (fs_tasks.cpp run_task) -----------------------------

def _c_damage(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    p = task.params
    d.update(code=TT_DAMAGE, amount=int(p.get("Amount", 0)), damage_type=str(p.get("DamageType", "")),
             inform_from_parent=bool(p.get("InformDamageFromParentTask")))  # [package 2] RBEProjectile amount


_X3_DEFAULTS: dict[str, Any] = {
    "shot_delay": 0.0, "duration": 0.0, "tf_loops": 0, "tf_delay": 1.0, "tf_remaining": 1.0, "num_jumps": 0,
    "chain_cutoff": 0.0, "slot_index": 0, "has_slot_index": False, "enable": True, "round_robin": False, "proxied": False,
    "ammo_amount": 0, "fx_has_duration": False, "fx_duration": 0.0, "fx_use_direction": False, "fx_loops": 1,
    "fx_has_stage": False, "fx_stage": 0.0, "fx_anim_end": 0.0, "ray_range": 0.0, "removes_bloon": False,
    "rs_bit": 0, "se_duration": 0.0, "to_enable": (), "to_disable": (),
}


def _x3(**kw: Any) -> dict[str, Any]:
    """[package 3] The ``x3`` node dict (fs_tasks.h NodeExt3; fs_io.cpp x3_from reads every key)."""
    unknown = set(kw) - set(_X3_DEFAULTS)
    assert not unknown, unknown
    return {**_X3_DEFAULTS, **kw}


def _c_multifire(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    p = task.params
    offs = p.get("Offsets") or ()
    # [package 3] ShotDelay > 0: shots 1.. run from live "timer" tasks (fs_tasks.cpp make_timer / live_timer)
    d["x3"] = _x3(shot_delay=float(p.get("ShotDelay", 0.0) or 0.0))
    d.update(code=TT_MULTIFIRE, fire_count=int(p.get("FireCount", 1)),
             angle_increment=float(p.get("AngleIncrement", 0.0)), initial_offset=float(p.get("InitialOffset", 0.0)),
             aim_at_target=bool(p.get("AimAtTarget", True)), aim_offsets=bool(p.get("AimOffsetsAtTarget", False)),
             acquire=bool(p.get("AcquireTarget", False)), mark_id=bool(p.get("MarkIDForProjectiles")),
             offsets=[(float(o[0]), float(o[1])) for o in offs], offsets_al=[_offset_al(o) for o in offs])


def _c_aoe(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    p = task.params
    # [package 3] Duration > 0: a live "aoe" task refires every tick (fs_tasks.cpp do_aoe / live_aoe)
    d["x3"] = _x3(duration=float(p.get("Duration", 0.0) or 0.0))
    d.update(code=TT_AOE, range=float(p.get("Range", 0.0)), can_hit_lead=p.get("CanHitLead", True) is not False,
             sort=bool(p.get("Sort")), max_targets=int(p.get("MaxTargets", -1)),
             use_range_modifier=bool(p.get("UseRangeModifier")))


def _c_tower_modifier(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.modifiers.fire_tower_modifier's task parameters (fs_modifiers.cpp fire_tower_modifier). The child tasks
    (Effects) are not run by the handler."""
    from bloonsim.engine.modifiers import parse_modifier_values

    p = task.params
    if "Area" in p:
        raise SpecUnsupported("TowerModifier.Area")  # report_unimplemented in the reference
    raw = p.get("Duration")
    atu = p.get("ApplyToUserTower")
    d.update(code=TT_TOWER_MODIFIER, level=int(p.get("PriorityLevel", 0)),
             duration=f32(float(raw)) if raw is not None and float(raw) > 0 else None,
             values=parse_modifier_values(p.get("Modifier")), range=f32(float(p.get("Range", 0.0))),
             target_is_wto=bool(p.get("TargetIsWeaponTaskOrigin")), persists=int(p.get("NumPersists", -1)),
             apply_to_user=bool(atu) if atu is not None else False,  # UnknownsConfig.apply_to_user_tower_default
             replaces_level=bool(p.get("ReplacesPriorityLevel", False)), stackable=bool(p.get("Stackable", True)),
             term_upg=bool(p.get("TerminateOnUserUpgrade", False)),
             term_tgt=bool(p.get("TerminateOnUserTargetChange", False)),
             modify_new=bool(p.get("ModifyNewlySpawnedTowers", True)),
             modify_moving=bool(p.get("ModifyMovingTowers", True)),
             # [package 8] powers_economy.attach_round_duration (power tasks only; anchor "cast")
             round_duration=int(p.get("RoundDuration", 0)) if p.get("RoundDuration") is not None else 0,
             tower_filter=dict(p.get("TargetingFilter") or {}))


# ---- [wave 2, package 3] the remaining task types (fs_tasks.cpp; docs/simulator/cpp_resync_b.md B5.1 / B5.2) ----

def _c_timerfire(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.timer_fire: fires 1 + NumLoops times, f32 countdown from InitialTime or TimeDelay."""
    p = task.params
    loops = int(p.get("NumLoops", 0) or 0) if p.get("Loops") else 0
    delay = f32(float(p.get("TimeDelay", 1.0)))
    remaining = f32(float(p["InitialTime"])) if p.get("InitialTime") is not None else delay
    d["x3"] = _x3(tf_loops=loops, tf_delay=delay, tf_remaining=remaining)
    d["code"] = TT3_TIMERFIRE


def _c_chain(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.chain_tasks (model "binary": the bridge only runs default UnknownsConfig)."""
    p = task.params
    d["x3"] = _x3(num_jumps=int(p.get("NumJumps", 0)), chain_cutoff=float(p.get("CutOffDistance", 0.0)))
    d.update(code=TT3_CHAIN, num_persists=int(p.get("NumPersists", 1)))


def _c_ray(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.ray_intersect, model "binary_geometry" (the default ``ray_intersect_model``)."""
    d["x3"] = _x3(ray_range=float(weapon.params.get("TargetRange", 0.0)))
    d["code"] = TT3_RAY


def _c_enable_slot(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    p = task.params
    d["x3"] = _x3(slot_index=int(p.get("SlotIndex", 0)) & 0xFFFFFFFF, enable=bool(p.get("Enable", True)))
    d["code"] = TT3_ENABLE_SLOT


def _c_restore_ammo(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    p = task.params
    has = "SlotIndex" in p
    d["x3"] = _x3(has_slot_index=has, slot_index=(int(p["SlotIndex"]) & 0xFFFFFFFF) if has else 0,
                  ammo_amount=int(p.get("Amount", 0)), round_robin=bool(p.get("RoundRobin")),
                  proxied=bool(p.get("Proxied")))
    d["code"] = TT3_RESTORE_AMMO


def _c_damage_spread(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.damage_spread (model "binary"); the popped-parent overkill status of fs_status.cpp."""
    p = task.params
    d["x3"] = _x3()
    d.update(code=TT3_DAMAGE_SPREAD, amount=int(p.get("Amount", 0)), damage_type=str(p.get("DamageType", "")),
             range=float(p.get("Range", 0.0)), spread_status={"Kill": True, "flag_0x74": True})


def _c_trap(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.trap_bloon (trap_bloon_flag_2fd "ignore": the bridge runs default UnknownsConfig)."""
    d["x3"] = _x3(removes_bloon=bool(task.params.get("RemovesBloon", False)))
    d["code"] = TT3_TRAP


def _c_spawn_event(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.bloon_spawned_event / on_bloon_spawned (Sabotage Supply Lines): Duration (required), the
    optional TargetingFilter; the children run on every bloon spawned while it lives (a StatusEffect child with
    AllowTimeRemainingOverride gets Duration = the time remaining, fs_tasks.cpp spawn_event_status)."""
    p = task.params
    for c in task.children:
        if c.type != "StatusEffect" or c.children:
            raise SpecUnsupported(f"BloonSpawnedEvent child {c.type}")  # only StatusEffect children are ported
    d["x3"] = _x3(se_duration=f32(float(p.get("Duration", 0.0))))
    d.update(code=TT3_SPAWN_EVENT, filter=compile_filter(gd, p.get("TargetingFilter")))


def _c_remove_status(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.remove_status_effect -> status.remove_status (fs_status.cpp remove_status_named); a Status
    without a STATUS_FLAGS bit is only reported by the reference: refused."""
    name = task.params.get("Status", "")
    bit = 0
    if name:
        if name not in STATUS_FLAGS:
            raise SpecUnsupported(f"RemoveStatusEffect:{name}")
        bit = int(STATUS_FLAGS[name])
    d["x3"] = _x3(rs_bit=bit)
    d["code"] = TT3_REMOVE_STATUS


def _c_sacrifice(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.sacrifice (authoritative field, the default sacrifice_candidate_kinds /
    sacrifice_enable_delay "animation" knobs); fs_tasks.cpp keeps SACRIFICE_THRESHOLDS / SACRIFICE_ANIM_TILL as
    constants: refuse if the Python ones ever differ."""
    from bloonsim.engine.tasks import special as S

    if tuple(S.SACRIFICE_THRESHOLDS) != (0, 1500, 4000, 10000, 30000) or \
            float(S.SACRIFICE_ANIM_TILL) != f32(f32(1.5) + f32(-0.005)):
        raise SpecUnsupported("Sacrifice constants changed (fs_tasks.cpp SAC_TH / sac_till)")
    d["x3"] = _x3()
    d.update(code=TT3_SACRIFICE, sac_cats=[(str(k), int(v)) for k, v in S.SACRIFICE_CATEGORY.items()])


def _c_change_subtask(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """[C8-5] engine.tasks.special.change_subtask_enabled: on the firing tower's firing slot, the runtime
    disabled-task set (weapons.disabled_root_tasks) minus ToEnable plus ToDisable, stored sorted in
    ``ws.private["disabled_tasks"]`` (fs_tasks.cpp do_change_subtask; WeaponSt::disabled_tasks)."""
    p = task.params
    d["x3"] = _x3(to_enable=[int(i) for i in (p.get("ToEnable") or ())],
                  to_disable=[int(i) for i in (p.get("ToDisable") or ())])
    d["code"] = TT3_CHANGE_SUBTASK


def _effect_sub(task: Any, d: dict[str, Any]) -> None:
    """engine.tasks.core.effect_with_tasks: the Duration / animation-end state computed once (EFFECT_STAGE_LENGTH);
    the cases the reference only reports (no Duration and no known animation end, animation speed != 1) refuse."""
    from bloonsim.data.sprite_sizes import EFFECT_STAGE_LENGTH

    p = task.params
    dur = p.get("Duration")
    has_dur = dur is not None and float(dur) > 0.0
    stage = EFFECT_STAGE_LENGTH.get(str(p.get("SpriteFile", "")))
    loop_forever = bool(p.get("LoopForever", False))
    if not has_dur and (stage is None or loop_forever):
        raise SpecUnsupported("Effect:animation_end")
    speed1 = f32(float(p.get("PlaySpeed", 1.0))) == 1.0  # CEffectTask::ReadJSON @0x1003b9b38: PlaySpeed -> +0x244
    st = None if (stage is None or loop_forever or not speed1) else f32(stage)
    if st is None and stage is not None and not loop_forever:
        raise SpecUnsupported("Effect:animation_speed")
    d["x3"] = _x3(fx_has_duration=has_dur, fx_duration=f32(float(dur)) if has_dur else 0.0,
                  fx_use_direction=bool(p.get("UseDirection")), fx_loops=int(p.get("LoopCount", 1)),
                  fx_has_stage=st is not None, fx_stage=st if st is not None else 0.0,
                  fx_anim_end=f32(st + f32(-0.004999999888241291)) if st is not None else 0.0)
    d["code"] = TT3_EFFECT_SUB


def _c_projectile(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    from bloonsim.constants import COLLISION_TYPES
    from bloonsim.engine.projectiles import _child_lists, _damage_types, _first_damage_type

    p = task.params
    mv = dict(p.get("Movement") or {})
    mtype = mv.get("Type")
    if mtype not in MOVE_CODES:
        raise SpecUnsupported(f"movement:{mtype}")  # MoveToTouch: no 6.24 data uses it
    mvs = _move_spec(mtype, mv)
    rbe = None
    if task.type == "RBEProjectile":
        # [WS9] CRBELimitedProjectile: MaxRBE (uint), MinRequiredPathTraversal (f32), its own TargetingFilter.
        # [C8-4] a Collectable terminate child (Engineer 4/x Bloon Trap cash) gets MoneyRange = (rbe_cur, rbe_cur)
        # natively (fs_projectiles.cpp terminate -> TCtx.rbe_money -> fs_collectables.cpp fire_collectable)
        rbe =(int(p.get("MaxRBE", 0)) & 0xFFFFFFFF, f32(float(p.get("MinRequiredPathTraversal", 0.0))),
               compile_filter(gd, p.get("TargetingFilter")), p.get("TargetingFilter"))
    on_hit, on_term = _child_lists(task)
    radius = p.get("Radius")
    if radius is None:
        radius = _default_radius(gd, weapon, path, task)
    lifetime = lifetime_raw = None
    if p.get("HasLimitedDuration", "LimitedDuration" in p) and "LimitedDuration" in p:
        lifetime_raw = float(p["LimitedDuration"])  # the base of Mod.ProjectileLifetime
        lifetime = f32(lifetime_raw)
    spread = p.get("SpreadAngle")
    direction = None
    if mtype == "Forward" and "Direction" in mv:
        direction = (float(mv["Direction"][0]), float(mv["Direction"][1]))
    dtypes = _damage_types(task, on_hit)
    d.update(code=TT_PROJECTILE, num_persists=int(p.get("NumPersists", 1)),
             force_persists=bool(p.get("ForcePersists")), radius=f32(float(radius)),
             collision=COLLISION_TYPES.get(p.get("CollisionType", "Once"), COLLISION_TYPES["Once"]),
             on_hit=list(on_hit), on_term=list(on_term), on_hit_v=tuple(on_hit), on_term_v=tuple(on_term),
             dmg_type_v=_first_damage_type(task, on_hit), dmg_types_v=tuple(dtypes),
             dmg_types=[str(x) for x in dtypes], only_target=bool(p.get("CollidesOnlyWithTarget", False)),
             ignore_status_v=tuple(p.get("IgnoreStatusEffect") or ()),
             ignore=_status_names_filter(p.get("IgnoreStatusEffect")),
             filter=None if rbe else compile_filter(gd, p.get("TargetingFilter")),
             filter_v=None if rbe else p.get("TargetingFilter"),
             lifetime=lifetime, lifetime_raw=lifetime_raw,
             terminate_on_zero=bool(p.get("TerminateOnZeroPersists", True)),
             remove_on_round_end=bool(p.get("RemoveOnRoundEnd", False)),
             grows_on_round_end=bool(p.get("GrowsOnRoundEnd", False)),
             amount_to_grow=int(p.get("AmountToGrow", 0)), max_growth=int(p.get("MaxGrowth", 0)),
             term_tasks_only_at_zero=bool(p.get("OnlyFireTerminateTasksOnZeroPersists", False)),
             terminate_on_tower_removed=bool(p.get("TerminateOnTowerRemoved", False)),
             only_past_cutoff=bool(p.get("OnlyCollidePastCutOff", False)),
             spread=float(spread) if spread else None, random_orientation=bool(p.get("HasRandomOrientation")),
             move=MOVE_CODES[mtype], move_type_v=mtype,
             speed=f32(float(mv.get("Speed", 0.0))) if mtype is not None else 0.0, direction=direction,
             cutoff_raw=float(mv["CutOffDistance"]) if (mtype == "Forward" and "CutOffDistance" in mv) else None,
             terminate_on_cutoff_end=bool(mv.get("TerminateOnCutOffEnd", True)),
             keep_on_screen=bool(mv.get("KeepOnScreen")),
             speed_decay=float(mv["SpeedDecay"]) if "SpeedDecay" in mv else None,
             mvs=mvs, harpoon=task.type == "Harpoon", rbe=rbe)


def _move_spec(mtype: Any, mv: dict[str, Any]) -> dict[str, Any] | None:
    """[package 2] The movement parameters fs_projectiles.cpp reads (fs_move.h MoveSpec); None for Forward / none."""
    from bloonsim.unknowns import UnknownsConfig

    if mtype in (None, "Forward"):
        return None
    mode = mv.get("TargetMode", "First")
    if mtype == "Target" and mode not in SEEK_MODES:
        raise SpecUnsupported(f"seek_mode:{mode}")
    unk = UnknownsConfig()
    curves = []
    for c in mv.get("Curves") or []:
        pts = [(float(x), float(y)) for x, y in c]
        if len(pts) != 4:
            raise SpecUnsupported("MotionCurve curve shape")
        curves.append(pts)
    return {
        "turn_speed": float(mv.get("TurnSpeed", 0.0)), "target_range": float(mv.get("TargetRange", 0.0)),
        "seek_angle": float(mv.get("SeekAngle", 0.0)), "cutoff": float(mv.get("CutOffDistance", -1.0)),
        "seek_new_target": bool(mv.get("SeekNewTarget", False)),
        "acs": bool(mv.get("ActivateCutOffFromSpotter", False)), "term_no_target": bool(mv.get("TerminateOnNoTarget", False)),
        "seek_mode": SEEK_MODES.get(mode, 1), "next_target_range": float(mv.get("NextTargetRange", 0.0)),
        "destroy_when_no_target": bool(mv.get("DestroyWhenNoTarget")), "curves": curves,
        "angle_offset": float(mv.get("AngleOffset", 0.0)), "random_delay": float(mv.get("RandomDelay", 0.0)),
        "scale_by_dir": bool(mv.get("ScaleCurvesByDirection", True)) and unk.motion_curve_scale == "auto",
        "terminate_at_end": bool(mv.get("TerminateAtEndOfCurve")), "initial_angle": float(mv.get("InitialAngle", 0.0)),
        "offset": float(mv.get("Offset", 0.0)), "terminate_on_rev": bool(mv.get("TerminateOnCompletedRevolution")),
        "start_on_target": bool(mv.get("StartOnTarget", False)),
        "return_speed": f32(float(mv.get("ReturnSpeed", mv.get("Speed", 0.0)))),
        "speed_raw": float(mv.get("Speed", 0.0)),
    }


# ---- wave 2 package 5 (bloonsim/cpp/full/fs_collectables.cpp; codes = fs_collectables.h ColTaskType) ----------
TT_RANDOMFIRE, TT_COLLECTABLE, TT_INCOME_CHANGE, TT_COLLECT_COLLECTABLES = 50, 51, 52, 53


def _pair_f32(v: Any) -> tuple[float, float]:
    return (f32(float(v[0])), f32(float(v[1])))


def _c_collectable(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.collectables.fire_collectable / _values_at_fire / _spawn_motion (default knobs). [sim-lives-native]
    LivesRange is native: the crate's lives go through economy.give_lives at collection (fs_match.cpp; UseSingleLife's
    health gain 0 and the LimitHealth cap read the pack's rules)."""
    p = task.params
    lr = p.get("LivesRange") or (0, 0)
    mv = p.get("Movement") or {}
    inc = p.get("MoneyRangeIncreasePerRound")
    mvd = mv.get("Direction")
    d.update(code=TT_COLLECTABLE, params={k: v for k, v in p.items() if k not in ("Tasks", "Movement")},
             money_lo=f32(float(p.get("MoneyRange", [0, 0])[0])), money_hi=f32(float(p.get("MoneyRange", [0, 0])[1])),
             inc=None if inc is None else _pair_f32(inc), lives_lo=f32(float(lr[0])), lives_hi=f32(float(lr[1])),
             income_mul=f32(float(getattr(gd.rules, "collectable_income_mul", 1.0))),
             money_multiplier=float(p.get("MoneyMultiplier", 1.0)), bank=bool(p.get("Bank")),
             auto_collect=bool(p.get("AutoCollect")), duration=f32(float(p.get("Duration", -1.0))),
             collection_radius=f32(float(p.get("CollectionRadius", 0.0))),
             speed=f32(float(mv.get("Speed", 0.0))) if mv.get("Type", "Forward") == "Forward" else 0.0,
             speed_decay=f32(float(mv.get("SpeedDecay", 1.0))), keep_on_screen=bool(mv.get("KeepOnScreen", False)),
             gives_cash_when_expired=bool(p.get("GivesCashWhenExpired", False)),
             limit_health=bool(p.get("LimitHealth", False)), click_only=bool(p.get("ClickOnly", False)),
             mv_dir=None if mvd is None else _pair_f32(mvd),
             lives_multiplier=f32(float(p.get("LivesMultiplier", 1.0))),
             bonus_manual=f32(float(p.get("BonusMultiplierForManualCollection", 0.0))),
             remove_on_round_end=bool(p.get("RemoveOnRoundEnd")))


def _c_randomfire(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.core.random_fire (random_fire_model None), the one RandomFire implementation
    (fs_collectables.cpp); [package 3] OnlyTargetPathLocations snaps to the track (fs_tasks.cpp rf_path_search:
    Spike Factory, Engineer foam / trap, Spike Storm). The placement search (OnlyTargetPlacementLocations: Engineer
    sentries, Ninja Shadow Double, both CreateTower) stays on Python."""
    p = task.params
    if p.get("OnlyTargetPlacementLocations"):
        raise SpecUnsupported("RandomFire.OnlyTargetPlacementLocations")  # placement test (sub-towers, package 7)
    w = p.get("WaitTimeRange") or (0.0, 0.0)
    d.update(code=TT_RANDOMFIRE, rf_range=f32(float(p.get("Range", 10.0))), wait_lo=float(w[0]),
             wait_hi=float(w[1]) if len(w) > 1 else 0.0, full_range=bool(p.get("FireFullRange", False)),
             target_is_origin=bool(p.get("TargetIsWeaponTaskOrigin")),
             min_range=float(p.get("MinimumRange", 0.0) or 0.0),
             path_only=bool(p.get("OnlyTargetPathLocations")),  # [package 3]
             use_range_modifier=bool(p.get("UseRangeModifier")))  # [package 4]


def _c_income_change(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.income_change (bank income); the Economy-power forms stay on Python."""
    p = task.params
    if p.get("CopyOpponentsEco") or p.get("MoneyPerRound") is not None:
        raise SpecUnsupported("IncomeChange.power")  # powers_economy.eco_income_change (package 8)
    rng = p.get("MoneyRange", [0, 0])
    d.update(code=TT_INCOME_CHANGE, ic_lo=float(rng[0]), ic_hi=float(rng[1]),
             ic_mul=float(p.get("MoneyMultiplier", 1.0)), bim=float(gd.rules.bonus_income_mul))


def _c_collect_collectables(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.collectables.fire_collect_collectables (Monkey Farmer)."""
    p = task.params
    d.update(code=TT_COLLECT_COLLECTABLES, cc_range=f32(float(p.get("Range", 0.0))),
             cc_speed=f32(float(p.get("Speed", 0.0))), cc_delay=f32(float(p.get("CollectionDelay", 0.0))))


#: TaskSpec.type -> compiler (fills the node dict). A type missing here is refused ("task:<type>"): WAVE2_TASK_TYPES.
NODE_COMPILERS: dict[str, Any] = {"Damage": _c_damage, "MultiFire": _c_multifire, "AreaOfEffect": _c_aoe,
                                  "Projectile": _c_projectile, "Harpoon": _c_projectile,
                                  "RBEProjectile": _c_projectile, "TowerModifier": _c_tower_modifier,
                                  "Collectable": _c_collectable, "RandomFire": _c_randomfire,
                                  "IncomeChange": _c_income_change, "CollectCollectables": _c_collect_collectables}
# [wave 2, package 3] (RandomFire: package 5's compiler + the path search)
NODE_COMPILERS.update({"TimerFire": _c_timerfire, "ChainTasks": _c_chain, "RayIntersect": _c_ray,
                       "EnableWeaponSlot": _c_enable_slot, "RestoreAmmo": _c_restore_ammo,
                       "DamageSpread": _c_damage_spread, "TrapBloon": _c_trap, "Sacrifice": _c_sacrifice,
                       "RemoveStatusEffect": _c_remove_status, "BloonSpawnedEvent": _c_spawn_event,
                       "ChangeSubtaskEnabled": _c_change_subtask})  # [C8-5]

# ---- wave 2 package 8 (bloonsim/cpp/full/fs_powers.cpp; codes = fs_powers.h PwTaskType) --------------------------
TT_PW_PROFILE, TT_PW_INCOME, TT_PW_MONEY, TT_PW_IOT, TT_PW_CPP, TT_PW_CFL, TT_PW_BURST, TT_PW_SPAWN, TT_PW_STATUS = \
    range(80, 89)
#: power names whose weapon is being compiled (bloonsim/fast/powers.py compile_power_spec): the power-only branches
#: of shared task types (StatusEffect TargetAll / ApplyOnSpawn / ApplyForDuration) compile only there
POWER_STACK: list[str] = []
#: TT_PW_STATUS kinds: engine.status.apply_status with Duration = the task time / CDamageMultiplierStatusEffect /
#: the timed CMultiLayerDamageEffect (powers_tower.apply_power_status)
PS_GENERIC, PS_DMG_MULT, PS_TIMED_MLD = 0, 1, 2
#: task types only power weapons use, compiled by :func:`_node_powers` (fs_powers.h PwTaskType)
POWER_NODE_TYPES: dict[str, int] = {
    "DisableUIFeature": TT_PW_PROFILE, "AddCashMult": TT_PW_PROFILE, "UITowerCostMult": TT_PW_PROFILE,
    "MoneyChange": TT_PW_MONEY, "IncomeOverTime": TT_PW_IOT, "GrantCashPerPop": TT_PW_CPP,
    "GiveCashForLeaks": TT_PW_CFL, "WeaponBurstFire": TT_PW_BURST, "ApplyBloonSpawnModifier": TT_PW_SPAWN}
#: SpawnModifierInstance params fs_match.cpp / fs_bloons.cpp apply for a power-fired ApplyBloonSpawnModifier
#: (send price / eco factors of match.sends.quote, the ParticleEffect status; speed 1.0 only)
SPAWN_MOD_KEYS = frozenset({"Type", "Duration", "SpeedMultiplier", "Affects", "ParticleEffect", "BloonCostMultiplier",
                            "CamoCostMultiplier", "RegrowCostMultiplier", "IncomeNegativeMultiplier",
                            "IncomePositiveMultiplier"})


#: [B-147] the track powers' own task types (engine.tasks.powers_track; fs_powers.cpp track_run_task)
TT_PW_PATHPOINT, TT_PW_FOT, TT_PW_WIPE = 89, 90, 91
TRACK_NODE_TYPES: dict[str, int] = {"CreateAtPathPoint": TT_PW_PATHPOINT, "FireOverTime": TT_PW_FOT,
                                    "ScreenWipe": TT_PW_WIPE}


def _node_track(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> dict[str, Any]:
    """[B-147] CreateAtPathPoint / FireOverTime / ScreenWipe in a power weapon (their live states keep the power tower;
    a tower weapon with one is refused)."""
    from bloonsim.unknowns import UnknownsConfig

    t = task.type
    if not POWER_STACK:
        raise SpecUnsupported(f"task:{t} outside a power weapon")
    p = task.params
    d["children"] = [_node(gd, weapon, c, path + (i,)) for i, c in enumerate(task.children)]
    d.update(code=TRACK_NODE_TYPES[t], pw_type=t)
    if t == "FireOverTime":
        d.update(duration=f32(float(p.get("Duration", 0.0))), tick=f32(float(p.get("Tick", 0.0))))
    elif t == "ScreenWipe":
        sm = p.get("SpeedMultiplierRange") or (1.0, 1.0)
        d.update(count=int(p.get("Count", 0)) & 0xFFFF, duration=f32(float(p.get("Duration", 0.0))),
                 sm_lo=f32(float(sm[0])), sm_hi=f32(float(sm[1]) if len(sm) > 1 else 1.0),
                 oob=float(UnknownsConfig().screen_wipe_oob_slot_value))
    return d


def is_power_node(t: str, p: Any) -> bool:
    """[package 8] A task node compiled by :func:`_node_powers` (IncomeChange: its Economy-power form only)."""
    if t == "IncomeChange":
        return bool(p.get("CopyOpponentsEco")) or p.get("MoneyPerRound") is not None
    return t in POWER_NODE_TYPES


def _node_powers(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> dict[str, Any]:
    """[package 8] The power-only task types (fs_powers.cpp pw_node_from): the sabotage profile tasks
    (powers_sabotage.sabotage_profile_task), the Economy tasks of powers_economy (IncomeChange with MoneyPerRound /
    CopyOpponentsEco, MoneyChange, IncomeOverTime, GrantCashPerPop, GiveCashForLeaks, WeaponBurstFire) and
    ApplyBloonSpawnModifier (Budget Bloons). Their children are not run by the handlers (GrantCashPerPop's would be:
    refused)."""
    from bloonsim.engine.status import affects_flag
    from bloonsim.engine.tasks.powers_sabotage import _source_mask

    p = task.params
    t = task.type
    if t == "StatusEffect":  # powers_tower.fire_status_effect / apply_power_status (broadcast statuses)
        return _node_power_status(gd, task, path, d)
    if t == "IncomeChange":
        rng = p.get("MoneyRange", [0, 0])
        d.update(code=TT_PW_INCOME, pw_type=t, lo=float(rng[0]), hi=float(rng[1]),
                 money_mul=f32(float(p.get("MoneyMultiplier", 1.0))), mpr=f32(float(p.get("MoneyPerRound", 0.0))),
                 bim=f32(float(gd.rules.bonus_income_mul)), copy=bool(p.get("CopyOpponentsEco")),
                 copy_cap=float(p.get("CopyCap", 10000.0)), never_reduce=bool(p.get("NeverReduce")))
        return d
    code = POWER_NODE_TYPES[t]
    d.update(code=code, pw_type=t)
    if code == TT_PW_PROFILE:
        dis = t == "DisableUIFeature"
        d.update(duration_time=f32(float(p.get("DurationTime", 0.0) or 0.0)),
                 duration_round=int(p.get("DurationRound", 0) or 0),
                 disable_abilities=dis and bool(p.get("DisableAbilities", False)),
                 disable_powers=dis and bool(p.get("DisablePowers", False)),
                 disable_selling=dis and bool(p.get("DisableSellingTowers", False)),
                 multiplier=1.0 if dis else f32(float(p.get("Multiplier", 1.0))),
                 source_mask=_source_mask(p) if t == "AddCashMult" else (1 if t == "UITowerCostMult" else 0))
    elif code == TT_PW_MONEY:
        rng = p.get("MoneyRange", [0, 0])
        d.update(lo=float(rng[0]), hi=float(rng[1]), money_mul=f32(float(p.get("MoneyMultiplier", 1.0))),
                 mpr=f32(float(p.get("MoneyPerRound", 0.0))), money_eco=f32(float(p.get("MoneyEcoMult", 0.0))),
                 max_money=f32(float(p.get("MaxMoney", -1.0))))
    elif code == TT_PW_IOT:
        d.update(num_persists=int(p.get("NumPersists", 0)), duration_time=f32(float(p.get("DurationTime", 0.0))),
                 duration_round=int(p.get("DurationRound", 0)), multiplier=f32(float(p.get("IncomeMultiplier", 1.0))))
    elif code == TT_PW_CPP:
        if task.children:
            raise SpecUnsupported("GrantCashPerPop sub-tasks (powers_economy.on_bloon_popped run_tasks)")
        d.update(amount=f32(float(p.get("Amount", 0.0))), duration=f32(float(p.get("Duration", 0.0))))
    elif code == TT_PW_CFL:
        d.update(duration_leaks=int(p.get("DurationLeaks", 0)), duration_time=f32(float(p.get("DurationTime", 1.0))),
                 duration_round=int(p.get("DurationRound", 0)),
                 cfl=[f32(float(p.get(k, 0.0))) for k in ("MoneyPerLeak", "MoneyPerRBE", "MoneyCap", "IncomePerLeak",
                                                          "IncomePerRBE", "IncomeCap")])
    elif code == TT_PW_BURST:
        d.update(multiplier=f32(float(p.get("MaxShotsMult", 1.0))), tower_filter=dict(p.get("TargetingFilter") or {}))
    else:  # TT_PW_SPAWN: engine.tasks.powers.apply_bloon_spawn_modifier (+ powers_bloon.apply_at_spawn)
        from bloonsim.fast.powers import spawn_params_reason

        params = {k: v for k, v in p.items() if k != "Tasks"}
        why = spawn_params_reason(gd, params)
        if why:
            raise SpecUnsupported(f"ApplyBloonSpawnModifier: {why}")
        affects = affects_flag(p.get("Affects", "PlayerSent"))
        if affects == 0:
            raise SpecUnsupported("ApplyBloonSpawnModifier.Affects (report_unimplemented)")
        d.update(remaining=f32(float(p.get("Duration", 0.0))), sm_params=params, sm_affects=int(affects),
                 sm_persists=int(p.get("Persists", -1)), sm_speed=float(p.get("SpeedMultiplier", 1.0)),
                 sm_interval=float(p.get("IntervalMultiplier", 1.0)),
                 sm_health=float(p.get("HealthMultiplier", 1.0)), sm_children=bool(p.get("AffectsChildren", True)))
    return d


def _node_power_status(gd: "GameData", task: Any, path: tuple[int, ...], d: dict[str, Any]) -> dict[str, Any]:
    """[package 8] A StatusEffect with TargetAll / ApplyOnSpawn / ApplyForDuration in a power weapon
    (powers_tower.fire_status_effect; fs_powers.cpp pw_status_fire): its own fields, the targeting filter, and per
    status kind what apply_power_status builds (``status_params``: the params engine.status.apply_status sees, the
    Duration replaced per application)."""
    p = task.params
    name = p.get("Status") or ""
    if len(path) != 1:
        raise SpecUnsupported("broadcast StatusEffect below a root task")  # its live task maps back by root index
    if not name:
        raise SpecUnsupported("broadcast StatusEffect without a Status")
    if name == "DamageMultiplier":
        kind = PS_DMG_MULT
    elif name == "MultiLayerDamage" and p.get("Duration") is not None:
        kind = PS_TIMED_MLD
    elif name in ("IceShards", "ViralFrost", "MoveToPath", "TempestTornado") or name not in STATUS_FLAGS:
        raise SpecUnsupported(f"broadcast StatusEffect:{name}")
    else:
        kind = PS_GENERIC
    sp = dict(p)
    sp["Duration"] = 0.0  # replaced by max(remaining, 0.0) at each Apply (its key position kept)
    for k in ("TargetAll", "ApplyOnSpawn", "ApplyForDuration"):
        sp.pop(k, None)
    flags = STATUS_FLAGS.get(name, 0)
    d.update(code=TT_PW_STATUS, pw_type="StatusEffect", ps_kind=kind, root=int(path[0]), spec_obj=task,
             remaining=f32(float(p.get("Duration", 0.0) or 0.0)), target_all=bool(p.get("TargetAll")),
             on_spawn=bool(p.get("ApplyOnSpawn")), for_duration=bool(p.get("ApplyForDuration")),
             to_natural=bool(p.get("ApplyToNatural", False)), to_sent=bool(p.get("ApplyToPlayerSent", True)),
             filter=compile_filter(gd, p.get("TargetingFilter")), name_bit=int(flags),
             can_pop_all=bool(p.get("CanPopAllBloons", False)), ignore_immunity=bool(p.get("IgnoreImmunity", False)),
             dm_mult=f32(float(p.get("DamageRate", -1.0))), dm_add=f32(float(int(p.get("Amount", 0)) & 0xFFFFFFFF)),
             layers=-1 if int(p.get("NumPersists", 0) or 0) <= 0 else int(p.get("NumPersists", 0) or 0),
             num_persists_raw=p.get("NumPersists", 0), allow_override=bool(p.get("AllowTimeRemainingOverride", False)),
             kill=bool(p.get("Kill", False)), remove_on_pop=bool(p.get("RemoveOnPop", True)),
             status_params=sp if kind == PS_GENERIC else None)
    return d


# ---- package 6+ (bloonsim/cpp/full/fs_aircraft.cpp; codes = fs_aircraft.h AirTaskType) -------------------------
TT_LAUNCH_AIRCRAFT, TT_AIR_REPORT = 60, 61


def _c_launch_aircraft(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.aircraft.launch (CLaunchAircraftTask: MaxAircraft, the RNG draws, custom path / curve flight / unit path
    set-up). The plane's own .tower spec ``(Aircraft, ())`` is compiled with the node (fs_aircraft.cpp creates it from
    that index); its weapons reference ``("tower", Aircraft, (), slot)`` (engine.towers.weapon_ref of a launched
    plane). The task's children are not run by the reference."""
    from bloonsim.engine.subtowers import tower_ref_name

    p = task.params
    if not p.get("Aircraft"):
        raise SpecUnsupported("LaunchAircraft.Aircraft")  # reported unimplemented by the reference
    typ = tower_ref_name(p["Aircraft"])
    if typ not in gd.towers:
        raise SpecUnsupported("LaunchAircraft.Aircraft type")
    idx = ensure_spec(gd, data_for(gd), typ, ())
    po = p.get("PathOrigin")
    pth = p.get("Path")
    d["children"] = []
    d.update(code=TT_LAUNCH_AIRCRAFT, launch={
        "spec": idx, "path_origin": None if po is None else (float(po[0]), float(po[1])),
        "max_aircraft": int(p.get("MaxAircraft", -1)),
        "path": [(float(e[0][0]), float(e[0][1]), float(e[1][0]), float(e[1][1])) for e in pth] if pth else None,
        "use_target_path": bool(p.get("UseTargetPath")), "path_index": int(p.get("PathIndex", 0))})


def _c_air_report(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """tasks.special.binary_only for RedeployTower (Heli x/4 Redeploy): ``report_unimplemented(task.type)``."""
    d["children"] = []
    d["code"] = TT_AIR_REPORT


NODE_COMPILERS.update({"LaunchAircraft": _c_launch_aircraft, "RedeployTower": _c_air_report})

# ---- [sim-cobra] the Cobra's player-level tasks (fs_tasks.cpp; codes = fs_tasks.h TaskType3) --------------------
TT3_BLOON_ADJUSTMENT, TT3_BOOST_REDUCER, TT3_PLAYER_DAMAGE = 47, 48, 49


def _c_bloon_adjustment(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.bloon_adjustment: flags["bloon_adjustment"] += 1 (read by fs_round.cpp tick_wave on the
    opponent's natural spawns, UnknownsConfig.bloon_adjustment_seed "current"); its children are not run."""
    d["children"] = []
    d["code"] = TT3_BLOON_ADJUSTMENT


def _c_boost_reducer(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.boost_reducer: Boost Tower / Bloon -> flags["boost_reducer"][category] = f32(Amount)
    (fs_match.cpp cooldown_of), BloonRound -> flags["bloon_round_reducer"] and send_unlock_reducers += 1; its children
    are not run."""
    from bloonsim.engine.tasks import special as S

    p = task.params
    d["children"] = []
    d.update(code=TT3_BOOST_REDUCER, br_kind=int(S._BOOST_FLAGS.get(str(p.get("Boost", "Tower")), 0)),
             br_amount=f32(float(p.get("Amount", 0.0))))


def _c_player_damage(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.player_damage (UnknownsConfig.player_damage_victim_timing "network": the bridge runs the
    default knobs only): child 0 (the lives crate) or child 1 (the cash crate), the "player_damage" message."""
    p = task.params
    d.update(code=TT3_PLAYER_DAMAGE, pd_amount=int(p.get("Amount", 0)) & 0xFFFFFFFF,
             pd_min_health=int(p.get("MinHealth", 0)) & 0xFFFFFFFF)


TT3_TRANSFER_GAME = 55  # fs_tasks.h TT_TRANSFER_GAME (50-53 are package 5's)


def _c_transfer_game(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> None:
    """engine.tasks.special.transfer_game (Cobra x/4 Misdirection): ``tg_cd`` = f32(CooldownTimes[type]) per type_idx,
    -1.0 for a type without a key (the values are positive); its children are not run."""
    cds = task.params.get("CooldownTimes") or {}
    if any(not float(v) > 0.0 for v in cds.values()):
        raise SpecUnsupported("TransferGame.CooldownTimes value")
    d["children"] = []
    d.update(code=TT3_TRANSFER_GAME,
             tg_cd=[f32(float(cds[n])) if n in cds else -1.0 for n in gd.bloon_order])


NODE_COMPILERS.update({"BloonAdjustment": _c_bloon_adjustment, "BoostReducer": _c_boost_reducer,
                       "PlayerDamage": _c_player_damage, "TransferGame": _c_transfer_game})
_LAUNCHED: "weakref.WeakKeyDictionary[Any, dict[str, frozenset[str]]]" = weakref.WeakKeyDictionary()


def launched_parents(gd: "GameData") -> dict[str, frozenset[str]]:
    """Plane type -> the tower types whose LaunchAircraft tasks (any legal combo) launch it (bridge: a launched
    plane's tasks are gated by its parent's type)."""
    memo = _LAUNCHED.get(gd)
    if memo is None:
        from bloonsim.engine.subtowers import tower_ref_name

        out: dict[str, set[str]] = {}

        def walk(tasks: Any, parent: str) -> None:
            for t in tasks:
                if t.type == "LaunchAircraft" and t.params.get("Aircraft"):
                    out.setdefault(tower_ref_name(t.params["Aircraft"]), set()).add(parent)
                walk(t.children, parent)

        for name, td in gd.towers.items():
            for a, b in list(td.legal_combos or [(0, 0)]):
                for w in gd.resolved(name, (0,) * a + (1,) * b).weapons:
                    if w is not None:
                        walk(w.tasks, name)
        memo = {k: frozenset(v) for k, v in out.items()}
        _LAUNCHED[gd] = memo
    return memo


# ---- wave 2 package 7 (bloonsim/cpp/full/fs_subtowers.cpp; codes = fs_subtowers.h SubTaskType) ----------------
TT_CREATE_TOWER, TT_OVERCLOCK = 70, 71
PKG7_NODE_TYPES: frozenset[str] = frozenset({"CreateTower", "OverclockTask"})
_PKG7_STACK: set[str] = set()  # sub-tower spec keys being compiled (a Ninja's Shadow Double is a NinjaMonkey)
_CT_COMBOS: "weakref.WeakKeyDictionary[Any, dict[str, set[tuple[int, int]]]]" = weakref.WeakKeyDictionary()


def _create_tower_combos(gd: "GameData", sub_type: str) -> set[tuple[int, int]]:
    """Every (p1, p2) a CreateTower with UseParentTowerUpgradeLevel can give a ``sub_type`` tower: the legal combos of
    each tower type with such a task (subtowers.create_subtower reads the parent's live tiers)."""
    memo = _CT_COMBOS.get(gd)
    if memo is None:
        memo = {}

        def walk(tasks: Any, out: set[str]) -> None:
            for t in tasks:
                if t.type == "CreateTower" and t.params.get("UseParentTowerUpgradeLevel") and t.params.get("TowerType"):
                    out.add(str(t.params["TowerType"]))
                walk(t.children, out)

        for name, td in gd.towers.items():
            combos = list(td.legal_combos or [(0, 0)])
            subs: set[str] = set()
            for a, b in combos:
                for w in gd.resolved(name, (0,) * a + (1,) * b).weapons:
                    if w is not None:
                        walk(w.tasks, subs)
            for s in subs:
                memo.setdefault(s, set()).update((int(a), int(b)) for a, b in combos)
        _CT_COMBOS[gd] = memo
    return memo.get(sub_type, set())


def _ensure_sub_spec(gd: "GameData", type_name: str, seq: tuple[int, ...]) -> None:
    """Compile a sub-tower spec with the node that creates it (fs_subtowers.cpp finds it through spec_for)."""
    key = spec_key(type_name, seq)
    if key in _PKG7_STACK:
        return  # compiled further up this stack (a self-creating type)
    _PKG7_STACK.add(key)
    try:
        ensure_spec(gd, data_for(gd), type_name, seq)
    finally:
        _PKG7_STACK.discard(key)


def _node_pkg7(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...], d: dict[str, Any]) -> dict[str, Any]:
    """[package 7] CreateTower (subtowers.create_subtower), OverclockTask (special.overclock_task) and RandomFire with
    OnlyTargetPlacementLocations (core._random_fire_sub_tasks place_only: the placement search, else _c_randomfire)."""
    import dataclasses

    p = task.params
    t = task.type
    d["children"] = [_node(gd, weapon, c, path + (i,)) for i, c in enumerate(task.children)]
    if t == "RandomFire":
        plain = dataclasses.replace(task, params={k: v for k, v in p.items() if k != "OnlyTargetPlacementLocations"})
        _c_randomfire(gd, weapon, plain, path, d)
        pt = p.get("PlacementTowerType")
        if pt is not None and str(pt) not in gd.towers:
            raise SpecUnsupported("RandomFire.PlacementTowerType")  # can_place would raise in the reference
        d["sub"] = {"place_type": None if pt is None else str(pt)}
        return d
    if t == "OverclockTask":
        d["code"] = TT_OVERCLOCK
        return d
    typ = p.get("TowerType")
    if not typ or str(typ) not in gd.towers:
        raise SpecUnsupported("CreateTower.TowerType")  # reported unimplemented by the reference
    typ = str(typ)
    if any(c["code"] != TT_COSMETIC for c in d["children"]):
        raise SpecUnsupported("CreateTower children")  # run on the sub-tower without a task reference
    _ensure_sub_spec(gd, typ, ())
    upl = bool(p.get("UseParentTowerUpgradeLevel"))
    if upl:
        for a, b in sorted(_create_tower_combos(gd, typ)):
            _ensure_sub_spec(gd, typ, (0,) * a + (1,) * b)
    rt = gd.resolved(typ, ())
    dur = rt.tower_fields.get("Duration", gd.towers[typ].raw.get("Duration"))
    tl = p.get("TowerLifetime")
    d.update(code=TT_CREATE_TOWER, sub={
        "tower_type": typ, "use_parent_level": upl, "has_parent": bool(p.get("HasParentTower", False)),
        "round_life": None if tl is None else f32(float(tl)),
        "life": f32(float(dur)) if dur is not None and float(dur) > 0 else None})
    return d


def _node(gd: "GameData", weapon: Any, task: Any, path: tuple[int, ...]) -> dict[str, Any]:
    from bloonsim.engine.tasks import COSMETIC_TYPES

    p = task.params
    t = task.type
    d: dict[str, Any] = {"type": t, "disabled": [int(i) for i in (p.get("DisabledTasks") or ())], "children": []}
    if POWER_STACK:  # [package 8] fs.h TaskNode::obj: the embedded spec of a live task of a no-reference power
        d["obj"] = task
    if t in COSMETIC_TYPES:
        if task.children and t == "Effect":
            # [tv2-engineer] engine.tasks.core.effect_with_tasks: a live "effect" fires the children at its end
            d["children"] = [_node(gd, weapon, c, path + (i,)) for i, c in enumerate(task.children)]
            _effect_sub(task, d)
            return d
        d["code"] = TT_COSMETIC
        return d
    if t == "StatusEffect":
        name = p.get("Status", "")
        if not name:
            d["code"] = TT_NOOP_STATUS
            return d
        # [status] fs_status.cpp apply_status (engine.tasks.core.status_effect); not native: the powers_tower
        # branches outside a power weapon. [pkg1+] the weapon statuses (IceShards / ViralFrost) fire their clone
        # natively (fs_weapons.cpp fire_from_bloon, fs_status.cpp viral_fire)
        if (p.get("TargetAll") or p.get("ApplyOnSpawn") or p.get("ApplyForDuration")) and POWER_STACK:
            return _node_powers(gd, weapon, task, path, d)  # [package 8] powers_tower.fire_status_effect
        if p.get("TargetAll") or p.get("ApplyOnSpawn") or p.get("ApplyForDuration"):
            raise SpecUnsupported(f"StatusEffect:{name} (TargetAll / ApplyOnSpawn / ApplyForDuration)")
        d.update(code=TT_STATUS, status_params=dict(p), filter=compile_filter(gd, p.get("TargetingFilter")))
        return d
    if t in PKG7_NODE_TYPES or (t == "RandomFire" and p.get("OnlyTargetPlacementLocations")):
        return _node_pkg7(gd, weapon, task, path, d)  # [package 7] fs_subtowers.cpp
    if is_power_node(t, p):
        return _node_powers(gd, weapon, task, path, d)  # [package 8] fs_powers.cpp
    if t in TRACK_NODE_TYPES:
        return _node_track(gd, weapon, task, path, d)  # [B-147] fs_powers.cpp track_run_task
    comp = NODE_COMPILERS.get(t)
    if comp is None:
        raise SpecUnsupported(f"task:{t}")
    d["children"] = [_node(gd, weapon, c, path + (i,)) for i, c in enumerate(task.children)]
    comp(gd, weapon, task, path, d)
    return d


def _weapon(gd: "GameData", w: Any, ref: tuple) -> dict[str, Any]:
    from bloonsim.engine.weapons import base_cooldown, base_fire_delay

    p = w.params
    # [package 6] ForwardFiring (Heli Pilot): fs_weapons.cpp fires along flags["rotation_deg"] (weapons.fire)
    # [package 2] UseBloonStore (engine.weapons.store_can_fire): BloonStoreCap, else the UnknownsConfig default
    from bloonsim.unknowns import UnknownsConfig

    cap = p.get("BloonStoreCap")
    store_cap = int(cap) if cap is not None else int(UnknownsConfig().bloon_store_default_cap)
    # [package 5] the bank weapon (collectables._bank_params: "MaxMoney" in params)
    bank = (float(p.get("MaxMoney", 0.0)), float(p.get("InterestMultiplier", 1.0))) if "MaxMoney" in p else None
    mx = p.get("MaxShots")
    stm = p.get("SelfTargetMode") or None
    wfp = None
    if p.get("DefaultSprite"):
        from bloonsim.engine.weapons import weapon_fire_position

        fp = weapon_fire_position(gd, w)  # [tv-super] CWeapon::SetSprite @0x10036e2e4
        wfp = None if fp is None else _angle_len(fp[0], fp[1])
    return {
        "targets_independently": bool(p.get("TargetsIndependently")), "wfp": wfp,
        "use_store": bool(p.get("UseBloonStore")), "store_cap": store_cap,
        # engine.weapons.weapon_sprite_draw runs only for DefaultSprite + RotatesToTarget + a FirePosition
        "sprite_draw": bool(p.get("DefaultSprite")) and bool(p.get("RotatesToTarget", True)) and wfp is not None,
        "ref": ref, "base_cooldown": base_cooldown(w), "base_fire_delay": base_fire_delay(w),
        # [D] abilities.ability_cooldown's base (TowerView.ability_ready in the native observation, fs_obs.cpp)
        "cooldown_time": f32(float(p.get("CooldownTime", 0.0))),
        "target_range": f32(float(p.get("TargetRange", 0.0))),
        "requires_target": p.get("RequiresTargetToFire", True) is not False,
        "can_fire_no_target_round": bool(p.get("CanFireWithNoTargetsAndRoundInProgress")),
        "max_shots": None if mx is None else int(mx), "manually_fired": bool(p.get("ManuallyFired")),
        "starts_on_cooldown": bool(p.get("StartsOnCooldown")), "self_target_mode": stm,
        "self_camo": bool(p["CanSelfTargetCamo"]) if "CanSelfTargetCamo" in p else None,
        "filter": compile_filter(gd, p.get("TargetingFilter")), "targeting_arc": float(p.get("TargetingArc", 0.0)),
        "can_spot": bool(p.get("CanSpotFromOtherTowers")),
        "disable_slot_out_of_ammo": bool(p.get("DisableSlotWhenOutOfAmmo")),
        "total_ammo": None if p.get("TotalAmmo") is None else int(p["TotalAmmo"]),
        "allow_firing_only_on_round_start": bool(p.get("AllowFiringOnlyOnRoundStart")),
        "spread_cooldown": bool(p.get("SpreadCooldownOverRound", True)),
        "reload_on_round_start": bool(p.get("ReloadOnRoundStart")),
        "max_shots_or_1": int(p.get("MaxShots", 1) or 1),
        "disabled_on_modes": [str(m) for m in (p.get("DisabledOnTargetModes") or ())],
        "disabled_tasks": [int(i) for i in (p.get("DisabledTasks") or ())],
        "fires_on_round_end": bool(p.get("FiresOnRoundEnd")),
        "rounds_between_shots": int(p.get("NumberOfRoundsBetweenShots", 0) or 0),
        "can_target_underground": bool(p.get("CanTargetUnderground", False)),
        "show_range": bool(p.get("ShowRange", True)), "bank": bank,
        "forward_firing": bool(p.get("ForwardFiring")),
        "tasks": [_node(gd, w, t, (i,)) for i, t in enumerate(w.tasks)],
    }


def spec_key(type_name: str, seq: tuple[int, ...]) -> str:
    return f"tower|{type_name}|{','.join(str(int(s)) for s in seq)}"


def ensure_spec(gd: "GameData", data: Any, type_name: str, seq: tuple[int, ...]) -> int:
    """Index of the compiled spec of tower ``(type_name, seq)`` in ``data`` (compiled once); SpecUnsupported when
    the C++ engine cannot run it."""
    memo = _SPECS.setdefault(gd, {})
    key = spec_key(type_name, seq)
    hit = memo.get(key)
    if isinstance(hit, int):
        return hit
    if isinstance(hit, str):
        raise SpecUnsupported(hit)
    try:
        pack = compile_spec(gd, type_name, tuple(seq))
    except SpecUnsupported as e:
        memo[key] = str(e)
        raise
    _attach_aircraft(gd, data, type_name, tuple(seq), pack)
    idx = data.add_spec(key, pack)
    memo[key] = idx
    if _has_status_node(pack["weapons"]):
        STATUS_SPECS.add(key)
    return idx


def _has_status_node(x: Any) -> bool:
    if isinstance(x, dict):
        if x.get("code") == TT_STATUS and "status_params" in x:
            return True
        if x.get("code") == TT3_TRAP:  # [package 3] a sold tower's trap counts its pops on the GoneTower (Python)
            return True
        return any(_has_status_node(v) for k, v in x.items() if k in ("tasks", "children"))
    if isinstance(x, list):
        return any(_has_status_node(v) for v in x)
    return False


def compile_spec(gd: "GameData", type_name: str, seq: tuple[int, ...]) -> dict[str, Any]:
    rt = gd.resolved(type_name, seq)
    td = gd.towers.get(type_name)
    raw = td.raw if td is not None else {}

    def tf(name: str, default: Any) -> Any:
        return rt.tower_fields[name] if name in rt.tower_fields else raw.get(name, default)

    weapons: list[Any] = []
    for slot, w in enumerate(rt.weapons):
        weapons.append(None if w is None else _weapon(gd, w, ("tower", type_name, tuple(seq), slot)))
    extra: dict[str, Any] = {}
    if raw.get("IsAircraft"):
        # [package 6+] a LaunchAircraft plane (Phoenix, Supply Drop, carrier) is defined by its own .tower
        # (engine.subtowers.aircraft_spec, flags["launched"]): its flight fields (aircraft._field maps None to the
        # default)
        def tfn(name: str, default: Any) -> Any:
            v = tf(name, default)
            return default if v is None else v

        extra["air"] = _air_fields(tfn)
    return {
        **extra,
        "type_name": type_name, "can_target_camo": bool(tf("CanTargetCamo", False)),
        "target_is_weapon_origin": bool(tf("TargetIsWeaponOrigin", False)),
        "fires_in_sequence": bool(tf("FiresWeaponsInSequence", False)),
        "firing_sequence": [tuple(int(s) for s in g) for g in (tf("FiringSequence", ()) or ())],
        "can_spot_for_towers": bool(tf("CanSpotForTowers", True)),
        "use_default_range_circle": bool(tf("UseDefaultRangeCircle", False)),
        "default_range_size": float(tf("DefaultRangeSize", 0.0)),
        "fire_pos": _tower_fire_pos(gd, type_name, tuple(seq)),
        "placement_radius": float(tf("PlacementRadius", 0.0) or 0.0),  # [status] Vac pull, GoneTower
        "weapons": weapons,
        "life": _life(gd, type_name, tuple(seq), rt, tf),
    }


def aircraft_type_of(gd: "GameData", parent_type: str, seq: tuple[int, ...]) -> str:
    """The list aircraft's type (``AircraftList[0]`` of the resolved parent, engine.subtowers.spawn_aircraft)."""
    from bloonsim.engine.subtowers import tower_ref_name

    prt = gd.resolved(parent_type, tuple(seq))
    td = gd.towers.get(parent_type)
    names = prt.tower_fields.get("AircraftList", (td.raw if td is not None else {}).get("AircraftList", ())) or ()
    if not names:
        raise SpecUnsupported(f"{parent_type}: no AircraftList")
    return tower_ref_name(names[0])


def aircraft_spec_key(parent_type: str, seq: tuple[int, ...]) -> str:
    return f"aircraft|{parent_type}|{','.join(str(int(s)) for s in seq)}"


def compile_aircraft_spec(gd: "GameData", parent_type: str, seq: tuple[int, ...]) -> dict[str, Any]:
    """[package 6] The spec of a placed tower's list aircraft: ``gd.resolved(parent, seq).aircraft`` with the
    aircraft type's own raw fields as the fallback (engine.towers.tower_field on ``kind == "aircraft"``), weapon
    references ``("aircraft", parent, seq, slot)`` (engine.towers.weapon_ref), the sprite FirePosition of the aircraft
    type at the parent's tiers (engine.weapons.launch_position) and the flight fields (engine.aircraft.radius /
    speed, RotatesToTarget, [package 6+] the real-time Duration: removal by lifetime)."""
    from bloonsim.engine.towers import _has_aura

    type_name = aircraft_type_of(gd, parent_type, seq)
    rt = gd.resolved(parent_type, tuple(seq)).aircraft
    if rt is None:
        raise SpecUnsupported(f"{parent_type}{tuple(seq)}: no aircraft body")
    td = gd.towers.get(type_name)
    raw = td.raw if td is not None else {}

    def tf(name: str, default: Any) -> Any:
        v = rt.tower_fields[name] if name in rt.tower_fields else raw.get(name, default)
        return default if v is None else v

    weapons: list[Any] = []
    for slot, w in enumerate(rt.weapons):
        weapons.append(None if w is None else _weapon(gd, w, ("aircraft", parent_type, tuple(seq), slot)))
    tfm = rt.tower_fields.get("TargetingMode")
    ammo = []
    for w in rt.weapons:
        p = w.params if w is not None else {}
        ammo.append(None if w is None or p.get("TotalAmmo") is None else int(p.get("RemainingAmmo", p["TotalAmmo"])))
    life = {"reason": "aircraft", "targeting": str(tf("TargetingMode", "First")),
            "tf_mode": None if tfm is None else str(tfm), "avail": [], "allowed": [],
            "placement_seq": [int(s) for s in (tf("PlacementFiringSequence", ()) or ())],
            "rotates": bool(tf("RotatesToTarget", True)), "has_aura": bool(_has_aura(rt)),
            "swapped_last": [int(s) for s in rt.swapped_slots_last], "active_slots": [bool(a) for a in rt.active_slots],
            "sets_target_mode": False, "placement_radius": float(tf("PlacementRadius", 0.0) or 0.0), "new_ammo": ammo}
    return {
        "type_name": type_name, "can_target_camo": bool(tf("CanTargetCamo", False)),
        "target_is_weapon_origin": bool(tf("TargetIsWeaponOrigin", False)),
        "fires_in_sequence": bool(tf("FiresWeaponsInSequence", False)),
        "firing_sequence": [tuple(int(s) for s in g) for g in (tf("FiringSequence", ()) or ())],
        "can_spot_for_towers": bool(tf("CanSpotForTowers", True)),
        "use_default_range_circle": bool(tf("UseDefaultRangeCircle", False)),
        "default_range_size": float(tf("DefaultRangeSize", 0.0)),
        "fire_pos": _tower_fire_pos(gd, type_name, tuple(seq)),
        "placement_radius": float(tf("PlacementRadius", 0.0) or 0.0),
        "weapons": weapons,
        "life": life,
        "air": _air_fields(tf),
    }


def _air_fields(tf: Any) -> dict[str, Any]:
    """The flight fields of an aircraft spec (fs_aircraft.h AirSpec): engine.aircraft.radius / speed,
    _new_state (InitialFlightMode, DefaultFlightPath, TerminateAtEndOfPath), available_modes (AvailableFlightModes;
    an upgrade FlightMode Pursuit appends the four modes), subtowers._process_flying (RotatesToTarget, [package 6+]
    Duration: lifetime_left and the removal; towers.create_tower sets lifetime_left from the same value). ``tf`` maps
    None to the default (aircraft._field)."""
    from bloonsim.engine import aircraft as air

    modes = 0
    for m in (tf("AvailableFlightModes", ()) or ()):
        modes |= air.MODE_BITS.get(m, 0)
    fm = tf("FlightMode", None)
    if fm == "Pursuit":
        modes |= air.FOLLOW_PLAYER | air.LOCK_IN_PLACE | air.PURSUIT | air.PATROL
    elif fm in air.MODE_BITS:
        modes |= air.FOLLOW_PLAYER | air.LOCK_IN_PLACE | air.PATROL | air.MODE_BITS[fm]
    dur = tf("Duration", None)
    return {"radius": f32(float(tf("AircraftRadius", 0.0))), "speed": f32(float(tf("AircraftSpeed", 0.0))),
            "rotates": bool(tf("RotatesToTarget", False)),
            "init_mode": air.MODE_BITS.get(str(tf("InitialFlightMode", "FollowPath")), air.FOLLOW_PATH),
            "default_path": int(tf("DefaultFlightPath", 0)),
            "terminate_at_end": bool(tf("TerminateAtEndOfPath", False)), "modes": modes,
            "duration": f32(float(dur)) if dur is not None and float(dur) > 0.0 else None}


def ensure_aircraft_spec(gd: "GameData", data: Any, parent_type: str, seq: tuple[int, ...]) -> int:
    """Index of the compiled list-aircraft spec of the placed tower ``(parent_type, seq)`` (compiled once)."""
    memo = _SPECS.setdefault(gd, {})
    key = aircraft_spec_key(parent_type, seq)
    hit = memo.get(key)
    if isinstance(hit, int):
        return hit
    if isinstance(hit, str):
        raise SpecUnsupported(hit)
    try:
        pack = compile_aircraft_spec(gd, parent_type, tuple(seq))
    except SpecUnsupported as e:
        memo[key] = str(e)
        raise
    idx = data.add_spec(key, pack)
    memo[key] = idx
    if _has_status_node(pack["weapons"]):
        STATUS_SPECS.add(key)
    return idx


def _attach_aircraft(gd: "GameData", data: Any, type_name: str, seq: tuple[int, ...], pack: dict[str, Any]) -> None:
    """[package 6] A tower with one list aircraft whose spec compiles is created natively (fs_actions.cpp create_tower
    -> fs_aircraft.cpp air_spawn_list_aircraft): ``pack["aircraft_spec"]`` = the aircraft spec index and the
    TowerLife reason "AircraftList" dropped. Kept: several AircraftList entries, an aircraft spec that does not
    compile, AllowFiringOnlyOnRoundStart aircraft weapons ([package 6+] the RedeployTower flight mode, the
    TerminateAtEndOfPath and Duration removals are native)."""
    life = pack.get("life")
    if not life or "AircraftList" not in life["reason"].split(";"):
        return
    td = gd.towers.get(type_name)
    prt = gd.resolved(type_name, seq)
    names = prt.tower_fields.get("AircraftList", (td.raw if td is not None else {}).get("AircraftList", ())) or ()
    if len(names) != 1:
        return
    try:
        if aircraft_type_of(gd, type_name, seq) not in gd.towers:
            return
        idx = ensure_aircraft_spec(gd, data, type_name, seq)
        apack = compile_aircraft_spec(gd, type_name, seq)  # memoized parts only: cheap enough at compile time
    except SpecUnsupported:
        return
    if any(w is not None and w["allow_firing_only_on_round_start"] for w in apack["weapons"]):
        return
    pack["aircraft_spec"] = idx
    life["reason"] = ";".join(r for r in life["reason"].split(";") if r != "AircraftList")


def ref_spec_key(ref: Any) -> str:
    """The spec key of a task reference ``("tower" | "aircraft", type, seq, slot)``."""
    if ref[0] == "aircraft":
        return aircraft_spec_key(ref[1], tuple(ref[2]))
    return spec_key(ref[1], tuple(ref[2]))


def ensure_ref_spec(gd: "GameData", data: Any, ref: Any) -> int:
    """The spec index of a task reference (tower or list-aircraft weapon); SpecUnsupported otherwise."""
    if ref[0] == "aircraft":
        return ensure_aircraft_spec(gd, data, ref[1], tuple(ref[2]))
    if ref[0] != "tower":
        raise SpecUnsupported(f"reference {ref[0]}")
    return ensure_spec(gd, data, ref[1], tuple(ref[2]))


def _spec_compiler(gd_ref: "weakref.ref[Any]") -> Any:
    """[C3] The callback fs_actions.cpp calls for the spec of an upgrade it has not seen: ``(type, seq) -> index``,
    -1 when the spec does not compile (the tick then runs on Python)."""

    def compile_cb(type_name: str, seq: tuple[int, ...]) -> int:
        gd = gd_ref()
        if gd is None:
            return -1
        try:
            return ensure_spec(gd, data_for(gd), type_name, tuple(seq))
        except (SpecUnsupported, LookupError, ValueError, TypeError):
            return -1

    return compile_cb


def data_for(gd: "GameData") -> Any:
    """The compiled ``_cfull.Data`` of ``gd`` (memoized)."""
    d = _DATA.get(gd)
    if d is None:
        d = lib_or_raise().Data(build_pack(gd))
        d.set_spec_compiler(_spec_compiler(weakref.ref(gd)))
        _DATA[gd] = d
    return d


def ensure_map(gd: "GameData", data: Any, map_name: str, side: str, unknowns: Any) -> None:
    """Load one map side's routes into ``data`` (the routes of ``engine.bloons.field_routes``)."""
    if data.has_map(map_name, side):
        return
    from bloonsim.engine.paths import route_length_lut, side_routes

    routes = side_routes(gd, map_name, side, unknowns.link_flag_underground_bit,
                         underground_span=unknowns.underground_span)
    packs = []
    for node in sorted(routes):
        rt = routes[node]
        xs, ys, (ox, oy) = rt.c_arrays()  # [verify1] world points + field origin
        cum = np.ascontiguousarray(rt.cum, dtype=np.float32)
        packs.append((int(node), xs.tobytes(), ys.tobytes(), cum.tobytes(), int(len(cum)),
                      [(float(lo), float(hi)) for lo, hi in rt.underground], bool(rt.underground_left_open),
                      float(rt.length), float(ox), float(oy),
                      # [package 3] the side-local points (RandomFire path search: core._find_nearest_path)
                      np.ascontiguousarray(rt.xs, dtype=np.float32).tobytes(),
                      np.ascontiguousarray(rt.ys, dtype=np.float32).tobytes(),
                      [(float(lo), float(hi)) for lo, hi in rt.gaps],  # [ug-hold]
                      [(float(lo), float(hi)) for lo, hi in rt.underground_raw]))
    msd = gd.map(map_name).sides[side]
    pat = [tuple(int(i) for i in row) for row in msd.spawn_pattern] if msd.spawn_pattern else None
    lut = np.ascontiguousarray(route_length_lut(routes), dtype=np.float32)
    # [B-147] powers_track.shield_points (CreateAtPathPoint): a function of the map side and the unknowns only
    from types import SimpleNamespace

    from bloonsim.engine.tasks.powers_track import shield_points

    shield = shield_points(SimpleNamespace(map_name=map_name, map_side=side), gd,
                           SimpleNamespace(unknowns=unknowns, report_unknown=lambda *a, **k: None))
    data.add_map(map_name, side, packs, [int(n) for n in msd.spawn_nodes], pat, int(msd.bloon_send_path),
                 lut.tobytes(), [(float(x), float(y)) for x, y in shield])
    mask = getattr(msd, "mask", None)  # [C3] engine.placement.can_place (data.mask.mask_allows)
    if mask is not None:
        px = np.ascontiguousarray(mask.px, dtype=np.uint8)
        # [track-route] engine.placement.track_power_mask_ok: path polylines, UnknownsConfig.track_power_route_eps
        from bloonsim.engine.placement import route_segments

        eps = getattr(unknowns, "track_power_route_eps", None)
        segs = np.ascontiguousarray(route_segments(gd, map_name, side), dtype=np.float64).reshape(-1)
        data.add_mask(map_name, side, int(mask.width), int(mask.height), px.tobytes(), segs.tobytes(),
                      -1.0 if eps is None else float(eps))
