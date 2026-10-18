"""Package 8: the powers the full-tick C++ engine applies natively (``bloonsim/cpp/full/fs_powers.cpp``).  [pkg8]

A power is native once its weapon (``match.powers.power_weapon``) compiles into a C++ spec (``static._weapon``, key
``power|<TypeName>``) carrying a ``"power"`` entry (``fs_powers.h`` PowSpec) and its activation path is ported:

* category **Tower**: ``powers_tower.fire_tower_power_tasks`` with no tower (the Tower Boost family; Bloon Snipe's
  weapon target from fs_powers.cpp ``strongest_bloon``, B-144); Tower Mega Boost's upgrade pass
  (``powers_tower.mega_boost``) first, native when fs_powers.cpp ``pw_precheck`` finds every upgrade of the pass
  native (:func:`mega_reason` names the refusal);
* category **Track** with ``PlacementMode: Tower`` (Red Hot Spikes, Bundles, Glue, Lots Of Glue, Acid, Exploding Mega
  Pineapples, Lightning Bolts) or ``InstantUse`` (Glue Storm, Spike Storm, Juggerlanche, Shield; B-147): the drop
  point check (placed) or ``powers_track.instant_use_position``, the transient power tower and
  ``powers_track.power_context``; FireOverTime / ScreenWipe / CreateAtPathPoint run in fs_powers.cpp, their live
  states keep the counted power tower (:func:`task_pack`).

Category **Bloon** (B-141): an Opponent power is applied by fs_match.cpp's ``bloon_boost`` message (Mega Boost's
hard-coded modifier, the weapon's ApplyBloonSpawnModifier) and fs_powers.cpp ``pw_apply_at_spawn`` (the
``CBloonManager::Add`` modifier loop); a Self power (Camo Regrow Efficiency) takes the generic branch. Their routing is
:func:`bloon_power_reason`.

Every other power (today: only the cards without a weapon) is refused with :func:`power_reason` (its ActivatePower tick runs on Python, a
``FallbackReason("action", ...)`` from ``bridge.due_action_reason``). Power projectiles in an imported state (task
reference ``("weapon", folder, file)``, or none with the TaskSpec in ``private["task"]``) map back to the power spec
(:func:`projectile_ref`).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

#: fs_powers.h PowKind
PW_TOWER, PW_TRACK_PLACED, PW_SABOTAGE, PW_ECONOMY, PW_ECO_OPP = 1, 2, 3, 4, 5
#: live-task kinds of power tasks run by fs_powers.cpp (bridge: _task_reason / _task_pack / _task_unpack)
TASK_KINDS: frozenset[str] = frozenset({"sabotage_profile", "income_over_time", "cash_per_pop", "cash_for_leaks",
                                        "status_on_spawn", "fireovertime", "screenwipe"})
#: [B-147] live kinds of powers_track (fs_powers.cpp pw_live_from / pw_live_to): they carry a task reference
TRACK_KINDS: frozenset[str] = frozenset({"fireovertime", "screenwipe"})
#: NetMessage kinds fs_powers.cpp delivers (bridge.check_supported)
NET_KINDS: frozenset[str] = frozenset({"sabotage_power", "power_effect", "opponent_bloon_leaks"})
#: weapon-target modes power_context scans with (other modes leave the weapon without a target)
_TARGET_MODES = ("First", "Last", "Close", "Strong")


def power_spec_key(name: str) -> str:
    return f"power|{name}"


def _memo(gd: "GameData") -> dict[str, Any]:
    from bloonsim.fast.static import _SPECS

    return _SPECS.setdefault(gd, {})


def _launch_offset(gd: "GameData", type_name: str) -> tuple[float, float] | None:
    """``weapons.launch_position``'s offset for a power tower (no upgrades, rotation 0), float32; None without a
    sprite FirePosition (the tower position itself)."""
    root = getattr(gd, "root", None)
    if root is None:
        return None
    from bloonsim.data.fire_position import fire_position

    tdef = gd.towers.get(type_name)
    upf = (getattr(tdef, "raw", None) or {}).get("SpriteUpgradeDefinition")
    fx, fy = fire_position(root, type_name, 0, 0, upf)
    if fx == 0.0 and fy == 0.0:
        return None
    fx, fy = f32(fx), f32(fy)
    a0 = f32(math.atan2(float(fy), float(fx)))
    if a0 < 0.0:
        a0 = f32(a0 + f32(2.0 * math.pi))
    a = f32(f32(f32(f32(0.0) * f32(math.pi)) / f32(180.0)) + a0)
    r = f32(math.sqrt(f32(f32(fx * fx) + f32(fy * fy))))
    return (f32(r * f32(math.cos(a))), f32(r * f32(math.sin(a))))


def compile_power_spec(gd: "GameData", name: str) -> dict[str, Any]:
    """The C++ spec pack of power ``name`` (weapon slot 0 + the ``"power"`` entry); SpecUnsupported when the native
    engine does not run it."""
    from types import SimpleNamespace

    from bloonsim.engine.tasks.powers_tower import MEGA_BOOST_POWER, _rules_raw, _uses_target
    from bloonsim.engine.tasks.powers_track import LEGACY_CONTEXT_POWERS
    from bloonsim.fast.static import SpecUnsupported, _weapon
    from bloonsim.match.powers import _power_tower_seed, power_weapon
    from bloonsim.unknowns import UnknownsConfig

    pd = gd.powers.get(name)
    if pd is None:
        raise SpecUnsupported(f"unknown power {name}")
    w = power_weapon(gd, pd)
    if w is None:
        raise SpecUnsupported(f"{name}: no weapon")
    cat, mode = pd.category, pd.placement_mode
    legacy = name in LEGACY_CONTEXT_POWERS
    tower_type = pd.tower_type or pd.type_name
    mega = None
    target = instant = False
    if cat == "Tower":
        if name == MEGA_BOOST_POWER:
            # [B-145] powers_tower.mega_boost: every tower (TowerBoostUpgradeTowerCount -1: no libc rand pick), the
            # seeded path draws, the free upgrades; fs_powers.cpp pw_precheck checks every upgrade's spec pre-tick
            count = int(_rules_raw(gd, "TowerBoostUpgradeTowerCount", -1))
            if count > 0:
                raise SpecUnsupported(f"{name}: TowerBoostUpgradeTowerCount {count} (libc rand selection) not ported")
            from bloonsim.engine.tasks.powers_tower import MEGA_BOOST_EXCLUDED_TYPES

            mega = {"rule": int(_rules_raw(gd, "TowerBoostUpgradePath", -1)),
                    "excluded": tuple(sorted(MEGA_BOOST_EXCLUDED_TYPES)),
                    "temple": tuple(sorted(n for n, td in gd.towers.items()
                                           if (getattr(td, "raw", None) or {}).get("ConfirmLevel4FirstUpgrade")))}
        # [B-144] a root task that reads the weapon target (Bloon Snipe): fs_powers.cpp strongest_bloon
        # (powers_tower.get_strongest_bloon) picks it before the tasks run
        target = _uses_target(w)
        kind, ref = PW_TOWER, ()
    elif cat == "Track" and mode in ("Tower", "InstantUse") and pd.targeting_side != "Opponent":
        # [B-147] InstantUse: the power tower at powers_track.instant_use_position (fs_powers.cpp instant_position),
        # no drop point check; the rest is the placed path
        kind = PW_TRACK_PLACED
        instant = mode == "InstantUse"
        if instant and legacy:
            raise SpecUnsupported(f"{name}: InstantUse with the legacy context")
        ref = () if legacy else ("weapon", w.folder, w.file)
        if legacy and not all(t.type == "Projectile" or t.type in ("Effect", "TextEffect", "AddChildSprite",
                                                                   "ParticleEffect") for t in w.tasks):
            raise SpecUnsupported(f"{name}: legacy context with non-projectile root tasks")
    elif cat == "Sabotage" and pd.targeting_side == "Opponent" and mode in ("InstantUse", "TargetTower"):
        kind, ref = PW_SABOTAGE, ()  # sab.post_activation; on_message -> _fire_power_tasks (no reference)
    elif cat == "Economy" and mode == "InstantUse" and pd.targeting_side in ("Self", "Opponent"):
        # Self: the generic branch (_fire_power_tasks on the caster's field, no tower); Opponent: "power_effect" +
        # _fire_mirror_tasks (match.powers.activate_power)
        kind, ref = (PW_ECONOMY if pd.targeting_side == "Self" else PW_ECO_OPP), ()
    elif cat == "Bloon" and pd.targeting_side == "Self" and mode == "InstantUse":
        # [pw-bloon] ActivateBloonBoost fires a TargetingSide Self power (Camo Regrow Efficiency) on the caster's own
        # field: the generic branch, like an Economy Self power (the ApplyBloonSpawnModifier node: TT_PW_SPAWN)
        kind, ref = PW_ECONOMY, ()
    else:
        raise SpecUnsupported(f"{name}: category {cat} / PlacementMode {mode} / TargetingSide {pd.targeting_side} "
                              f"not ported")
    from bloonsim.fast import static as _static

    _static.POWER_STACK.append(name)
    try:
        weapon = _weapon(gd, w, ref)  # SpecUnsupported for task types the C++ engine does not run
    except SpecUnsupported as e:
        raise SpecUnsupported(f"{name}: {e}") from None
    finally:
        _static.POWER_STACK.pop()
    unk = UnknownsConfig()
    seed = _power_tower_seed(SimpleNamespace(unknowns=unk, report_unknown=lambda *a: None), pd)
    fp = None
    target_mode = None
    target_range = 0.0
    fot_retarget = True

    def _types(tasks: Any) -> set[str]:
        return {t.type for t in tasks} | {x for t in tasks for x in _types(t.children)}

    track_types = _types(w.tasks) & {"CreateAtPathPoint", "FireOverTime", "ScreenWipe"}
    if track_types and (kind != PW_TRACK_PLACED or legacy):
        raise SpecUnsupported(f"{name}: {'/'.join(sorted(track_types))} without the power tower context")
    camo = ug = False
    launch = None
    if kind == PW_TRACK_PLACED:
        td = gd.towers.get(tower_type)
        if td is not None:  # (None: _track_power_placement_ok refuses every drop point; so does fs_powers.cpp)
            fp = (bool(td.can_be_placed_in_water), bool(td.can_be_placed_on_land), bool(td.can_be_placed_on_path),
                  bool(td.can_be_placed_anywhere), bool(td.can_be_overlapped), float(td.placement_radius),
                  float(td.placement_w), float(td.placement_h))
        if not legacy:
            from bloonsim.engine.towers import TowerState, tower_field
            from bloonsim.engine.weapons import weapon_camo, weapon_range

            tower = TowerState(id=0, type_name=tower_type, x=0.0, y=0.0, kind="power")
            m = w.params.get("SelfTargetMode") or tower_field(gd, tower, "TargetingMode", "First") or "First"
            target_mode = str(m) if m in _TARGET_MODES else None
            target_range = float(weapon_range(tower, w))
            camo = bool(weapon_camo(gd, tower, w))
            if unk.can_target_underground != "weapon_flag_only":
                raise SpecUnsupported("UnknownsConfig.can_target_underground")
            ug = bool(w.params.get("CanTargetUnderground", False))
            launch = _launch_offset(gd, tower_type)
            from bloonsim.engine.weapons import weapon_mode

            # powers_track.fire_over_time: no GetClosestBloon retarget for a ManualActive / ManualPassive weapon
            fot_retarget = weapon_mode(tower, w) not in ("ManualActive", "ManualPassive")
    pos = None if pd.placement_position is None else (float(pd.placement_position[0]),
                                                      float(pd.placement_position[1]))
    life = {"reason": "power", "targeting": "First", "tf_mode": None, "avail": [], "allowed": [], "placement_seq": [],
            "rotates": False, "has_aura": False, "swapped_last": [], "active_slots": [True], "sets_target_mode": False,
            "placement_radius": 0.0, "new_ammo": [None]}
    return {
        "type_name": tower_type, "can_target_camo": False, "target_is_weapon_origin": False,
        "fires_in_sequence": False, "firing_sequence": [], "can_spot_for_towers": False,
        "use_default_range_circle": False, "default_range_size": 0.0, "fire_pos": None, "placement_radius": 0.0,
        "weapons": [weapon], "life": life,
        "power": {"name": name, "category": str(cat), "kind": kind, "legacy": legacy,
                  "ignore_default": bool(_rules_raw(gd, "TowerBoostIgnoreDefaultBehaviour", False)),
                  "tower_type": tower_type, "seed": int(seed), "fp": fp, "pos": pos, "roots": tuple(w.tasks),
                  "launch": launch, "target_mode": target_mode, "target_range": target_range, "camo": camo,
                  "ug": ug, "pick_tower": kind == PW_SABOTAGE and mode == "TargetTower",
                  "fire_at": kind == PW_SABOTAGE and mode in ("TargetTower", "Tower"),
                  # fire_tower_power_tasks' extra["weapon_target_range"] (TargetAll statuses)
                  "wtr": float(w.params.get("TargetRange", math.inf)),
                  "mega": mega, "target": bool(target), "instant": bool(instant),
                  "fot_retarget": bool(fot_retarget)},
    }


def ensure_power_spec(gd: "GameData", data: Any, name: str) -> int:
    """The spec index of power ``name`` in ``data`` (compiled once); SpecUnsupported when it is not native."""
    from bloonsim.fast.static import SpecUnsupported

    memo = _memo(gd)
    key = power_spec_key(name)
    hit = memo.get(key)
    if isinstance(hit, int):
        return hit
    if isinstance(hit, str):
        raise SpecUnsupported(hit)
    try:
        pack = compile_power_spec(gd, name)
    except SpecUnsupported as e:
        memo[key] = str(e)
        raise
    idx = data.add_spec(key, pack)
    memo[key] = idx
    return idx


def power_reason(gd: "GameData", name: str) -> str | None:
    """None when ActivatePower(``name``) is applied natively, else why not."""
    from bloonsim.fast.static import SpecUnsupported, data_for

    try:
        ensure_power_spec(gd, data_for(gd), name)
    except SpecUnsupported as e:
        return str(e)
    return None


def native_power(gd: "GameData", name: str) -> bool:
    return power_reason(gd, name) is None


def _power_of_weapon(gd: "GameData", ref: tuple) -> str | None:
    """The native power whose weapon reference ``("weapon", folder, file)`` is ``ref``."""
    from bloonsim.match.powers import power_weapon

    memo = _memo(gd)
    key = ("power_ref", tuple(ref))
    if key in memo:
        return memo[key]
    out = None
    for name, pd in gd.powers.items():
        w = power_weapon(gd, pd)
        if w is not None and ("weapon", w.folder, w.file) == tuple(ref) and native_power(gd, name):
            out = name
            break
    memo[key] = out
    return out


def _embedded_root(gd: "GameData", task: Any) -> tuple[str, int] | None:
    """(power, root index) of a legacy power projectile's embedded TaskSpec (identity first, then equality)."""
    from bloonsim.engine.tasks.powers_track import LEGACY_CONTEXT_POWERS
    from bloonsim.match.powers import power_weapon

    for name in sorted(LEGACY_CONTEXT_POWERS):
        pd = gd.powers.get(name)
        w = power_weapon(gd, pd) if pd is not None else None
        if w is None or not native_power(gd, name):
            continue
        for i, t in enumerate(w.tasks):
            if t is task:
                return name, i
        for i, t in enumerate(w.tasks):
            if t == task:
                return name, i
    return None


def projectile_reason(gd: "GameData", p: Any) -> str | None:
    """None when the power projectile ``p`` (reference ``("weapon", ...)`` or none) maps to a native power spec."""
    ref, path = p.task_ref
    if not ref:
        emb = p.private.get("task")
        if emb is None or tuple(path) != () or _embedded_root(gd, emb) is None:
            return "power projectile without a native power spec"
        return None
    if ref[0] != "weapon" or len(ref) != 3 or not path:
        return "projectile reference"
    name = _power_of_weapon(gd, ref)
    if name is None:
        return f"power projectile {ref[1]}/{ref[2]} (power not native)"
    return None


def projectile_ref(gd: "GameData", data: Any, p: Any) -> tuple[int, int, tuple[int, ...]]:
    """(spec index, weapon slot, task path) fs_io.cpp task_from reads for a power projectile (a legacy one: the root
    index as the path; fs_io.cpp task_to exports the empty reference's path as ())."""
    ref, path = p.task_ref
    if not ref:
        name, i = _embedded_root(gd, p.private["task"])
        return ensure_power_spec(gd, data, name), 0, (i,)
    name = _power_of_weapon(gd, ref)
    return ensure_power_spec(gd, data, name), 0, tuple(path)


# ---- package-3 live tasks of a power weapon (fs_io.cpp live_from: the spec index, slot 0, the embedded spec) -------


def _embedded_node(gd: "GameData", spec: Any) -> tuple[str, tuple[int, ...]] | None:
    """(power, node path from the weapon root) of the TaskSpec ``spec`` in a native power weapon fired without a task
    reference (identity first, then equality)."""
    from bloonsim.match.powers import power_weapon

    def walk(tasks: Any, base: tuple[int, ...], match: Any) -> tuple[int, ...] | None:
        for i, t in enumerate(tasks):
            if match(t, spec):
                return base + (i,)
            hit = walk(t.children, base + (i,), match)
            if hit is not None:
                return hit
        return None

    memo = _memo(gd)
    for match in (lambda a, b: a is b, lambda a, b: a == b):
        for name, pd in gd.powers.items():
            w = power_weapon(gd, pd)
            if w is None or not native_power(gd, name):
                continue
            key = ("power_noref", name)
            if key not in memo:
                memo[key] = compile_power_spec(gd, name)["weapons"][0]["ref"] == ()
            if not memo[key]:
                continue
            hit = walk(w.tasks, (), match)
            if hit is not None:
                return name, hit
    return None


def live_ref_reason(gd: "GameData", t: Any) -> str | None:
    """None when fs_io.cpp live_from can import the live task ``t`` of a power weapon: a ``("weapon", folder, file)``
    reference of a native power, or none with the TaskSpec embedded (``spec``) found in a native power weapon whose
    task path is the node's path without the root index (engine.tasks.run_tasks: no index for the roots)."""
    ref, path = t.task_ref
    if ref:
        if len(ref) != 3 or not path:
            return "power task reference"
        if _power_of_weapon(gd, ref) is None:
            return f"power task {ref[1]}/{ref[2]} (power not native)"
        return None if t.spec is None else "power task embedded spec with a reference"
    if t.spec is None:
        return "power task without a reference or an embedded spec"
    hit = _embedded_node(gd, t.spec)
    if hit is None:
        return "embedded spec outside the native power weapons"
    if tuple(path) != hit[1][1:]:
        return "embedded spec path"
    return None


def live_ref(gd: "GameData", data: Any, t: Any) -> tuple[int, int, tuple | None]:
    """(spec index, weapon slot, embedded spec pack) of a power weapon's live task (see :func:`live_ref_reason`)."""
    ref, path = t.task_ref
    if ref:
        return ensure_power_spec(gd, data, _power_of_weapon(gd, ref)), 0, None
    name, node = _embedded_node(gd, t.spec)
    return ensure_power_spec(gd, data, name), 0, (t.spec, node)


# ---- live power tasks (fs_powers.cpp pw_task_from / pw_task_to; keep in sync) --------------------------------------

_PROFILE_INTS = ("player", "caster", "duration_round", "end_round", "source_mask")
_PROFILE_FLOATS = ("duration_time", "elapsed", "multiplier")
_PROFILE_BOOLS = ("disable_abilities", "disable_powers", "disable_selling", "alive")


def _power_tower_shape(t: Any) -> bool:
    """A counted power tower fs_powers.cpp power_tower_from rebuilds exactly: every field but (id, type_name, x, y,
    owner, placed_tick, rng_state) at its TowerState default."""
    from bloonsim.engine.towers import TowerState

    if type(t) is not TowerState or t.kind != "power":
        return False
    if not (type(t.id) is int and type(t.type_name) is str and type(t.x) is float and type(t.y) is float
            and type(t.owner) is int and type(t.placed_tick) is int and type(t.rng_state) is int):
        return False
    return t == TowerState(id=t.id, type_name=t.type_name, x=t.x, y=t.y, kind="power", owner=t.owner,
                           placed_tick=t.placed_tick, rng_state=t.rng_state)


def _track_reason(gd: "GameData", t: Any) -> str | None:
    """[B-147] None when fs_powers.cpp carries the FireOverTimeState / ScreenWipeState ``t`` exactly."""
    from bloonsim.engine.tasks import lookup_task

    ref, path = t.task_ref
    if not ref or ref[0] != "weapon" or len(ref) != 3 or not path or t.spec is not None:
        return f"{t.kind} reference"
    if _power_of_weapon(gd, ref) is None:
        return f"{t.kind} of {ref[1]} (power not native)"
    try:
        node = lookup_task(gd, ref, path, None)
    except Exception:  # noqa: BLE001 - any lookup failure is a refusal
        return f"{t.kind} task path"
    if node.type != ("FireOverTime" if t.kind == "fireovertime" else "ScreenWipe"):
        return f"{t.kind} task path"
    f = lambda v: type(v) is float  # noqa: E731
    ok = (type(t.id) is int and type(t.owner_tower) is int and type(t.owner_player) is int and type(t.origin) is tuple
          and len(t.origin) == 2 and all(f(v) for v in t.origin) and f(t.duration) and f(t.elapsed)
          and type(t.can_hit_camo) is bool and type(t.underground_ok) is bool
          and (t.weapon_slot is None or type(t.weapon_slot) is int) and type(t.alive) is bool
          and t.remove_on_round_end is False)
    if ok and t.kind == "fireovertime":
        ok = (f(t.tick) and f(t.timer) and (t.target_bloon is None or type(t.target_bloon) is int)
              and type(t.retarget) is bool and f(t.range))
    elif ok:
        ok = (type(t.offsets) is list and type(t.multipliers) is list and all(f(v) for v in t.offsets)
              and all(f(v) for v in t.multipliers))
    if not ok:
        return f"{t.kind} field types"
    if t.user_tower is not None and not _power_tower_shape(t.user_tower):
        return f"{t.kind} user tower"
    return None


def task_reason(gd: "GameData", t: Any) -> str | None:
    """None when fs_powers.cpp carries the live power task ``t`` exactly."""
    if t.kind in TRACK_KINDS:
        return _track_reason(gd, t)
    if t.kind == "sabotage_profile":
        if t.task_type not in ("DisableUIFeature", "AddCashMult", "UITowerCostMult") or type(t.power) is not str:
            return "sabotage_profile fields"
        if not all(type(getattr(t, k)) is int for k in ("id",) + _PROFILE_INTS):
            return "sabotage_profile field types"
        if not all(type(getattr(t, k)) is float for k in _PROFILE_FLOATS):
            return "sabotage_profile field types"
        if not all(type(getattr(t, k)) is bool for k in _PROFILE_BOOLS):
            return "sabotage_profile field types"
        return None
    if t.kind == "status_on_spawn":
        if type(t.id) is not int or type(t.owner_player) is not int or type(t.remaining) is not float or \
                type(t.owner_tower) is not int or type(t.alive) is not bool or t.remove_on_round_end is not False:
            return "status_on_spawn field types"
        if not isinstance(t.power, str):
            return "status_on_spawn without a power"
        return None if _status_root(gd, t) is not None else "status_on_spawn task spec (not a native power root)"
    fields = _ECO_FIELDS.get(t.kind)
    if fields is None:
        return f"live task {t.kind}"
    for name, typ in fields:
        if type(getattr(t, name)) is not typ:
            return f"{t.kind} field types"
    if t.remove_on_round_end:
        return f"{t.kind} remove_on_round_end"
    if t.kind == "cash_per_pop":
        if t.children != ():
            return "cash_per_pop sub-tasks"
        if type(t.origin) is not tuple or len(t.origin) != 2 or not all(type(v) is float for v in t.origin):
            return "cash_per_pop origin"
    return None


#: powers_economy live states: the fields fs_powers.cpp carries (with their Python types), tuple order after the kind
_ECO_FIELDS: dict[str, tuple[tuple[str, type], ...]] = {
    "income_over_time": (("id", int), ("owner_player", int), ("num_persists", int), ("duration_time", float),
                         ("end_round", int), ("multiplier", float), ("power", str), ("elapsed", float),
                         ("alive", bool), ("remove_on_round_end", bool)),
    "cash_per_pop": (("id", int), ("owner_player", int), ("amount", float), ("duration", float), ("cap", float),
                     ("given", float), ("elapsed", float), ("capped", bool), ("power", str), ("origin", tuple),
                     ("alive", bool), ("remove_on_round_end", bool)),
    "cash_for_leaks": (("id", int), ("owner_player", int), ("reporter", bool), ("duration_leaks", int),
                       ("duration_time", float), ("end_round", int), ("money_per_leak", float),
                       ("money_per_rbe", float), ("money_cap", float), ("income_per_leak", float),
                       ("income_per_rbe", float), ("income_cap", float), ("power", str), ("money_given", float),
                       ("income_given", float), ("batch_leaks", int), ("batch_rbe", int), ("timer", float),
                       ("elapsed", float), ("total_leaks", int), ("alive", bool), ("remove_on_round_end", bool)),
}


def _status_root(gd: "GameData", t: Any) -> tuple[int, int] | None:
    """(power spec index, root index) of a status_on_spawn task's TaskSpec (identity, then equality)."""
    from bloonsim.fast.static import SpecUnsupported, data_for
    from bloonsim.match.powers import power_weapon

    pd = gd.powers.get(t.power)
    w = power_weapon(gd, pd) if pd is not None else None
    if w is None:
        return None
    try:
        idx = ensure_power_spec(gd, data_for(gd), t.power)
    except SpecUnsupported:
        return None
    for match in (lambda a, b: a is b, lambda a, b: a == b):
        for i, root in enumerate(w.tasks):
            if match(root, t.spec) and root.type == "StatusEffect":
                return idx, i
    return None


def task_pack(t: Any, gd: "GameData | None" = None) -> tuple:
    if t.kind in TRACK_KINDS:  # [B-147] fs_powers.cpp pw_live_from (the power spec index in place of the reference)
        from bloonsim.fast.bridge import _mods_pack
        from bloonsim.fast.static import data_for

        ref, path = t.task_ref
        spec = ensure_power_spec(gd, data_for(gd), _power_of_weapon(gd, ref))
        u = t.user_tower
        ut = None if u is None else (u.id, u.type_name, u.x, u.y, u.owner, u.placed_tick, u.rng_state)
        head = (t.kind, t.id, t.owner_tower, t.owner_player, spec, tuple(path), t.origin, t.duration)
        if t.kind == "fireovertime":
            return head + (t.tick, t.timer, t.elapsed, t.target_bloon, t.retarget, t.range, t.can_hit_camo,
                           t.underground_ok, t.weapon_slot, _mods_pack(t.modifier_snapshot), ut, t.alive,
                           t.remove_on_round_end)
        return head + (list(t.offsets), list(t.multipliers), t.elapsed, t.can_hit_camo, t.underground_ok,
                       t.weapon_slot, _mods_pack(t.modifier_snapshot), ut, t.alive, t.remove_on_round_end)
    if t.kind == "status_on_spawn":
        idx, root = _status_root(gd, t)
        return (t.kind, t.id, t.owner_player, t.remaining, t.spec, t.power, t.owner_tower, t.alive,
                t.remove_on_round_end, idx, root)
    if t.kind != "sabotage_profile":
        return (t.kind,) + tuple(getattr(t, name) for name, _ in _ECO_FIELDS[t.kind])
    return (t.kind, t.id, t.task_type, t.player, t.power, t.caster, t.duration_time, t.duration_round, t.end_round,
            t.elapsed, t.disable_abilities, t.disable_powers, t.disable_selling, t.multiplier, t.source_mask, t.alive)


def task_unpack(t: tuple) -> Any:
    from bloonsim.engine.tasks import powers_economy as eco
    from bloonsim.engine.tasks.powers_sabotage import SabotageProfileTask

    if t[0] in TRACK_KINDS:  # [B-147] fs_powers.cpp pw_live_to
        from bloonsim.engine.tasks.powers_track import FireOverTimeState, ScreenWipeState
        from bloonsim.engine.towers import TowerState
        from bloonsim.fast.bridge import _mod_unpack

        kind, tid, owner, player, ref, path, origin, duration = t[:8]
        r = t[8:]
        ut = r[-3]
        user = None if ut is None else TowerState(id=ut[0], type_name=ut[1], x=ut[2], y=ut[3], kind="power",
                                                  owner=ut[4], placed_tick=ut[5], rng_state=ut[6])
        if kind == "fireovertime":
            tick, timer, elapsed, tb, retarget, rng, camo, ug, slot, snap = r[:10]
            return FireOverTimeState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path),
                                     origin=origin, duration=duration, tick=tick, timer=timer, elapsed=elapsed,
                                     target_bloon=tb, retarget=retarget, range=rng, can_hit_camo=camo,
                                     underground_ok=ug, weapon_slot=slot,
                                     modifier_snapshot=tuple(_mod_unpack(m) for m in snap), user_tower=user,
                                     kind=kind, alive=r[-2], remove_on_round_end=r[-1], spec=None)
        offs, mults, elapsed, camo, ug, slot, snap = r[:7]
        return ScreenWipeState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path), origin=origin,
                               duration=duration, offsets=offs, multipliers=mults, elapsed=elapsed, can_hit_camo=camo,
                               underground_ok=ug, weapon_slot=slot,
                               modifier_snapshot=tuple(_mod_unpack(m) for m in snap), user_tower=user, kind=kind,
                               alive=r[-2], remove_on_round_end=r[-1], spec=None)
    if t[0] == "status_on_spawn":
        from bloonsim.engine.tasks.powers_tower import StatusTaskState

        return StatusTaskState(id=t[1], owner_player=t[2], remaining=t[3], spec=t[4], power=t[5], owner_tower=t[6],
                               kind="status_on_spawn", alive=t[7], remove_on_round_end=t[8])
    if t[0] != "sabotage_profile":
        cls = {"income_over_time": eco.IncomeOverTimeState, "cash_per_pop": eco.CashPerPopState,
               "cash_for_leaks": eco.CashForLeaksState}[t[0]]
        kw = {name: v for (name, _), v in zip(_ECO_FIELDS[t[0]], t[1:])}
        if t[0] == "cash_per_pop":
            kw["children"] = ()
        return cls(kind=t[0], **kw)
    return SabotageProfileTask(id=t[1], task_type=t[2], player=t[3], power=t[4], caster=t[5], duration_time=t[6],
                               duration_round=t[7], end_round=t[8], elapsed=t[9], disable_abilities=t[10],
                               disable_powers=t[11], disable_selling=t[12], multiplier=t[13], source_mask=t[14],
                               kind="sabotage_profile", alive=t[15])


def mega_reason(ms: Any, gd: "GameData", player: int) -> str | None:
    """[B-145] Why fs_powers.cpp pw_precheck refuses a due Tower Mega Boost of ``player`` (None = native): the
    upgrade pass of powers_tower.mega_boost planned on the pre-tick state (the seed drawn from a copy of the
    player's stream), each upgrade's spec checked as an UpgradeTower's (bridge._upgrade_refused)."""
    from bloonsim.engine.tasks.powers_tower import (MEGA_BOOST_EXCLUDED_TYPES, _can_upgrade_flag,
                                                    _is_temple_candidate, _levels, _rules_raw, mega_path)
    from bloonsim.fast.bridge import _upgrade_refused, pending_pack
    from bloonsim.rng import MINSTD_MODULUS, Stream, fnv1a64, minstd_next, splitmix64

    for sa in ms.pending_actions:
        if sa.tick <= ms.tick and (sa.player & 1) == player and pending_pack(sa, gd)[4] >= 3:
            return f"a tower action of player {player} in the same tick ({type(sa.action).__name__})"
    name = f"player{player}.mega_boost_seed"
    s = ms.rng.streams.get(name)
    st = Stream(state=s.state if s is not None else splitmix64((ms.rng.seed ^ fnv1a64(name)) & 0xFFFFFFFFFFFFFFFF))
    state = (st.minstd_seed() & 0xFFFFFFFF) % MINSTD_MODULUS or 1
    rule = int(_rules_raw(gd, "TowerBoostUpgradePath", -1))
    side = ms.sides[player]
    for t in list(side.towers.values()):
        if t.kind in ("aircraft", "power") or t.type_name in MEGA_BOOST_EXCLUDED_TYPES or _is_temple_candidate(gd, t):
            continue
        state = minstd_next(state)
        if mega_path(t, rule, 0) == -1 or not _can_upgrade_flag(gd, t):
            continue
        path = mega_path(t, rule, state & 1)
        if path == -1:
            continue
        tdef = gd.towers[t.type_name]
        lv = list(_levels(t))
        lv[path] += 1
        if lv[path] > len(tdef.upgrade_prices[path]) or (lv[0], lv[1]) not in tdef.legal_combos:
            continue
        if t.kind != "tower":
            return f"upgrade of the {t.kind} {t.type_name} {t.id}"
        if any((c := side.towers.get(cid)) is None or c.kind not in ("aircraft", "subtower") for cid in t.children):
            return f"upgrade of {t.type_name} {t.id} with children"
        if _upgrade_refused(gd, t, path):
            return f"{t.type_name} {tuple(t.upgrade_seq)} + path {path}: the upgraded spec is not native"
    return None


# ---- Bloon powers (fs_powers.cpp pw_apply_at_spawn, fs_match.cpp bloon_boost_arrival) ------------------------------

#: childless task types a bloon power weapon may hold besides ApplyBloonSpawnModifier (cosmetic: run_tasks skips them)
_BLOON_COSMETIC = frozenset({"Effect", "TextEffect", "AddChildSprite", "ParticleEffect"})
#: SpawnModifierInstance params fs_powers.cpp reads (powers_bloon.apply_at_spawn / send_cost_multiplier, the eco
#: factors of match.sends.quote); every other key is stored verbatim and never read
_SPAWN_NUM_KEYS = ("BloonCostMultiplier", "CamoCostMultiplier", "RegrowCostMultiplier", "IncomeNegativeMultiplier",
                   "IncomePositiveMultiplier")


def _filter_shape_ok(flt: Any) -> bool:
    """fs_status_io.cpp filter_from_py reads ``flt`` exactly (status._filter_ok's view: Include / Exclude dicts with
    BloonType / StatusEffect lists of str)."""
    if not flt:
        return True
    if not isinstance(flt, dict):
        return False
    for side in ("Include", "Exclude"):
        part = flt.get(side)
        if not part:
            continue
        if not isinstance(part, dict):
            return False
        for k in ("BloonType", "StatusEffect"):
            if k in part:
                v = part[k]
                if not isinstance(v, (list, tuple)) or not all(isinstance(x, str) for x in v):
                    return False
    return True


def spawn_params_reason(gd: "GameData", p: dict) -> str | None:
    """None when fs_powers.cpp applies a spawn modifier with params ``p`` exactly (pw_apply_at_spawn, the send price
    and eco factors)."""
    from bloonsim.constants import BLOON_TYPE_FLAGS
    from bloonsim.engine.tasks.powers_bloon import RANK_INCREASES

    if not isinstance(p, dict) or not all(isinstance(k, str) for k in p):
        return "params shape"
    for k in _SPAWN_NUM_KEYS:
        if type(p.get(k, 1.0)) not in (int, float):
            return f"{k} type"
    if not _filter_shape_ok(p.get("TargetingFilter")):
        return "TargetingFilter shape"
    up = p.get("UpgradeBloon")
    if up is not None and type(up) not in (int, float, bool):
        return "UpgradeBloon type"
    if up:
        mx = p.get("UpgradeBloonMax")
        if mx is not None and type(mx) is not str:
            return "UpgradeBloonMax type"
        names = set(gd.bloon_order)
        if mx and (mx not in BLOON_TYPE_FLAGS or mx not in names):
            return f"UpgradeBloonMax {mx!r}"
        flag_names = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
        if not all(flag_names.get(f) in names for f in RANK_INCREASES.values()) or "ZOMG" not in names:
            return "rank table type outside GameData"
    for k in ("ParticleEffect", "CompoundEffect"):
        if type(p.get(k)) not in (str, bool, type(None)):
            return f"{k} type"
    return None


def bloon_power_reason(gd: "GameData", name: str) -> str | None:
    """None when the C++ engine applies Bloon power ``name`` exactly: Opponent ones by the ``bloon_boost`` message
    (fs_match.cpp do_power / bloon_boost_arrival: Mega Boost's hard-coded modifier, the weapon's one
    ApplyBloonSpawnModifier), Self ones by the generic branch (compile_power_spec)."""
    from bloonsim.engine.status import affects_flag
    from bloonsim.engine.tasks.powers_bloon import MEGA_BOOST_POWER
    from bloonsim.match.powers import power_weapon

    pd = gd.powers.get(name)
    if pd is None or pd.category != "Bloon":
        return f"{name}: not a Bloon power"
    if pd.targeting_side == "Self":
        return power_reason(gd, name)
    w = power_weapon(gd, pd)
    if w is None:
        return f"{name}: no weapon"
    asm = [t for t in w.tasks if t.type == "ApplyBloonSpawnModifier"]
    other = sorted({t.type for t in w.tasks if t.type != "ApplyBloonSpawnModifier"
                    and (t.type not in _BLOON_COSMETIC or t.children)})
    if other:
        return f"{name}: weapon tasks {'/'.join(other)}"
    if len(asm) > 1 or (name == MEGA_BOOST_POWER and asm):
        return f"{name}: {len(asm)} ApplyBloonSpawnModifier tasks"
    if asm:
        t = asm[0]
        if t.children:
            return f"{name}: ApplyBloonSpawnModifier sub-tasks"
        if affects_flag(t.params.get("Affects", "PlayerSent")) == 0:
            return f"{name}: ApplyBloonSpawnModifier.Affects"
        why = spawn_params_reason(gd, {k: v for k, v in t.params.items() if k != "Tasks"})
        if why:
            return f"{name}: {why}"
    return None


def spawn_modifier_reason(gd: "GameData", m: Any) -> str | None:
    """None when fs_powers.cpp carries the live spawn modifier ``m`` exactly."""
    if not all(type(getattr(m, k)) is int for k in ("id", "owner_player", "affects", "persists")):
        return "spawn modifier field types"
    if not all(type(getattr(m, k)) is float for k in ("remaining", "speed_multiplier", "interval_multiplier",
                                                        "health_multiplier")) or type(m.affects_children) is not bool:
        return "spawn modifier field types"
    if not isinstance(m.source, str):
        return "spawn modifier source"
    return spawn_params_reason(gd, m.params)


def native_price_modifier(m: Any) -> bool:
    """A live spawn modifier of a power-fired ApplyBloonSpawnModifier fs_powers.cpp creates (Budget Bloons:
    PlayerSent, unlimited, speed / interval / health 1.0, only the send price / eco factor keys besides the
    native ones); match.sends.quote's factors run in fs_match.cpp do_send."""
    from bloonsim.fast.static import SPAWN_MOD_KEYS

    return (m.affects == 4 and m.persists == -1 and m.speed_multiplier == 1.0 and m.interval_multiplier == 1.0
            and m.health_multiplier == 1.0 and m.affects_children is True and set(m.params) <= SPAWN_MOD_KEYS)


def message_reason(gd: "GameData", m: Any) -> str | None:
    """None when fs_powers.cpp delivers the power NetMessage ``m`` exactly."""
    p = m.payload
    if m.kind == "opponent_bloon_leaks":
        if not isinstance(p, dict) or list(p) != ["leaks", "rbe"] or not all(type(v) is int for v in p.values()):
            return f"net message {m.kind} payload"
        return None
    name = p.get("power") if isinstance(p, dict) else None
    pd = gd.powers.get(name) if isinstance(name, str) else None
    if pd is None or pd.category != ("Sabotage" if m.kind == "sabotage_power" else "Economy"):
        return f"net message {m.kind} payload"
    keys = ["power", "caster", "target", "x", "y"] + (["target_tower_id"] if m.kind == "sabotage_power" else [])
    if list(p) != keys:
        return f"net message {m.kind} payload keys"
    if not all(type(p[k]) is int for k in ("caster", "target")) or \
            not all(p[k] is None or type(p[k]) in (int, float) for k in ("x", "y")):
        return f"net message {m.kind} payload types"
    why = power_reason(gd, name)
    return None if why is None else f"net message {m.kind}: {why}"
