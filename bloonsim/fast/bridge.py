"""MatchState <-> the full-tick C++ state (``bloonsim._cfull.Sim``).  [perf]

* :func:`check_supported` refuses, with a :class:`~bloonsim.fast.FallbackReason`, a state the C++ engine does not
  simulate yet. The check is done up front on the whole state: the C++ engine never meets an unknown entity, task or
  status mid-run. A field is native only if every tower (its type in :data:`NATIVE_TOWER_TYPES` and its compiled
  spec supported), live task, status, spawn modifier and pending message on it is.
* :func:`to_sim` packs a ``MatchState`` (plain tuples, numpy buffers) and builds a ``Sim``.
* :func:`export_into` writes a ``Sim`` back into an existing ``MatchState`` **in place** (the same PlayerState /
  SideState objects; new lists, arrays and records inside), so callers holding references keep seeing the live
  state. New events and action results are appended to the existing logs.

The pack formats mirror bloonsim/cpp/full/fs_io.cpp (keep them in sync). Every exported value keeps the Python type
of the reference (int / float / bool / None / str, float32 numpy arrays), so ``state_digest`` is identical.
"""

from __future__ import annotations

import dataclasses
import os
import weakref
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim.constants import STATUS_FLAGS
from bloonsim.fast import FallbackReason, Unsupported, lib_or_raise
from bloonsim.fast.static import data_for, ensure_map

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

_ARR = (("id", np.int64), ("alive", np.bool_), ("popped", np.bool_), ("type_idx", np.int64),
        ("spawned_type_idx", np.int64), ("health", np.float32), ("max_health", np.float32), ("route", np.int64),
        ("distance", np.float32), ("x", np.float32), ("y", np.float32), ("camo", np.bool_), ("regrow", np.bool_),
        ("regrow_timer", np.float32), ("sent", np.bool_), ("natural", np.bool_), ("underground", np.bool_),
        ("spawn_round", np.int64), ("freeplay", np.bool_))

_SPEED_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
#: [status] every status type is native (fs_status.cpp); see _status_reason for the refused cases
_STATUS_BITS = frozenset(STATUS_FLAGS.values())
#: [pw-eco] SBloonSpawnModifier keys that match.sends.quote applies to the sender's price / eco (not in fs_match.cpp).
_SEND_FACTOR_KEYS = ("BloonCostMultiplier", "CamoCostMultiplier", "RegrowCostMultiplier", "IncomeNegativeMultiplier",
                     "IncomePositiveMultiplier")
from bloonsim.fast.powers import NET_KINDS as _PW_NET_KINDS, TASK_KINDS as _PW_TASK_KINDS  # noqa: E402 [package 8]
_NET_KINDS = frozenset({"sent_wave", "bloon_boost", "round_complete", "host_start_round", "net_tick", "lives",
                        "player_damage"})  # [sim-cobra] fs_match.cpp deliver_messages -> apply_player_damage
#: [package 4] live task kinds of engine.modifiers / powers_economy run by fs_modifiers.cpp
_MOD_TASK_KINDS = frozenset({"tower_modifier", "tower_modifier_round_duration"})


# ------------------------------------------------------------------------------------------------------------------
# support check
# ------------------------------------------------------------------------------------------------------------------

_UNK_MEMO: list[Any] = [None, False]  # (last UnknownsConfig checked, its verdict)


def _default_unknowns(unk: Any) -> bool:
    if _UNK_MEMO[0] is unk:
        return _UNK_MEMO[1]
    from bloonsim.unknowns import UnknownsConfig

    ok = dataclasses.replace(unk, network_latency_s=0.0) == UnknownsConfig()
    _UNK_MEMO[0], _UNK_MEMO[1] = unk, ok
    return ok


#: the state keys the C++ tower code models, and the re-synced tower types (bloonsim/fast/static.py, wave 1)
from bloonsim.fast.static import NATIVE_MV_TYPES as _MV_TYPES, PACKAGE2_TOWER_TYPES as _PKG2  # noqa: E402
from bloonsim.fast.static import (NATIVE_MV_KEYS as _MV_KEYS, NATIVE_PROJECTILE_PRIVATE as _PPRIV_KEYS,  # noqa: E402
                                  NATIVE_TOWER_FLAGS as _FLAG_KEYS, NATIVE_WEAPON_PRIVATE as _WPRIV_KEYS,
                                  PACKAGE3_TOWER_TYPES as _PKG3, PACKAGE4_TOWER_TYPES as _PKG4,
                                  PACKAGE5_TOWER_TYPES as _PKG5, PACKAGE6_TOWER_TYPES as _PKG6,
                                  PACKAGE7_TOWER_TYPES as _PKG7, NATIVE_SUBTOWER_FLAGS as _SUB_FLAG_KEYS,
                                  WAVE1_TOWER_TYPES as _WAVE1)

#: [C2] Tower types whose placed instances may run on the C++ engine (stage 2: fs_targeting / fs_tasks /
#: fs_projectiles / fs_weapons / fs_towers.cpp). A type belongs here once its C++ port is digest-equal to the Python
#: engine on the semantics snapshot (docs/simulator/PERFORMANCE.md §9, ``tests/fast``). [wave 1] The re-sync with the
#: 2026-10-17 trace fixes (sprite FirePosition launch points, weapon-sprite fire points, TargetsIndependently search
#: origin, float32 fire directions, MaxShots in Fire, CleanTargets, manual-mode fire) makes every compiling upgrade
#: sequence of Dart Monkey, Tack Tower, Dartling Gun, Super Monkey and Monkey Buccaneer digest-equal tick for tick
#: (tests/fast/test_full_tick.py native zoos, PERFORMANCE.md §9 "Wave 1 status"). A field with a tower (or a tower's
#: projectile) outside the set runs on Python, tick for tick, never a silent divergence; a type in the set still falls
#: back per tower when its compiled spec (``static.ensure_spec``) or its state is unsupported.
#: [wave 2, package 3] + Mortar Tower (RandomFire with package 1's statuses: every sequence digest-equal,
#: tests/fast/test_tasks_native.py).
#: ``BLOONSIM_NATIVE_TOWERS=all|none|Type1,Type2`` overrides it (read at every check; ``all`` = every type).
#: [package 4] + Monkey Village (the modifier stack, auras, TowerModifier tasks: fs_modifiers.cpp).
#: [package 5] + Banana Farm (every sequence, bank included) and the Monkey Farmer (fs_collectables.cpp).
#: [package 6] + Monkey Ace and Heli Pilot (list aircraft in fs_aircraft.cpp; every compiling sequence: Ace 0/0 1/0
#: 2/0 4/0, Heli 49 / 91 up to 3/x and x/3).
#: [package 2] + Boomerang, Bloonchipper, Monkey Sub, Monkey Apprentice (non-Forward movements, the bloon store);
#: the Target movement also opens Ace 3/0 and Heli 4/x aircraft (Ace 5 / 91, Heli 70 / 91 sequences compile).
#: [package 7] + static.PACKAGE7_TOWER_TYPES (CreateTower sub-towers, lifetimes, Overclock: fs_subtowers.cpp).
NATIVE_TOWER_TYPES: frozenset[str] = _WAVE1 | _PKG3 | _PKG4 | _PKG5 | _PKG6 | _PKG2 | _PKG7
#: [sweep] + static.PACKAGE9_TOWER_TYPES (Glue, Sniper, Mortar, Cobra: tools/sweep_towers.py, PERFORMANCE.md §9.11).
from bloonsim.fast.static import PACKAGE9_TOWER_TYPES as _PKG9  # noqa: E402

NATIVE_TOWER_TYPES = NATIVE_TOWER_TYPES | _PKG9
#: [pkg1+] + static.PACKAGE10_TOWER_TYPES (Ice Tower: weapon status fire, RemoveStatusEffect; PERFORMANCE.md §9.12).
from bloonsim.fast.static import PACKAGE10_TOWER_TYPES as _PKG10  # noqa: E402

NATIVE_TOWER_TYPES = NATIVE_TOWER_TYPES | _PKG10
NATIVE_TOWERS_ENV = "BLOONSIM_NATIVE_TOWERS"
_TOWERS_ROUTED = "towers/tasks run on Python (C++ tower engine not re-synced with the 2026-10-17 trace fixes)"
_ENV_MEMO: list[Any] = [None, None]  # (last env value, parsed)


def native_tower_types() -> frozenset[str] | None:
    """The effective native tower set: ``BLOONSIM_NATIVE_TOWERS`` when set (``all`` -> None = every type, ``none``
    -> empty, else the comma-separated type names), else :data:`NATIVE_TOWER_TYPES`."""
    env = os.environ.get(NATIVE_TOWERS_ENV)
    if env is None or not env.strip():
        return NATIVE_TOWER_TYPES
    if _ENV_MEMO[0] == env:
        return _ENV_MEMO[1]
    v = env.strip()
    parsed: frozenset[str] | None
    if v.lower() == "all":
        parsed = None
    elif v.lower() == "none":
        parsed = frozenset()
    else:
        parsed = frozenset(x.strip() for x in v.split(",") if x.strip())
    _ENV_MEMO[0], _ENV_MEMO[1] = env, parsed
    return parsed


def tower_type_native(type_name: str) -> bool:
    """Whether towers of ``type_name`` may run natively (in the effective native set)."""
    s = native_tower_types()
    return s is None or type_name in s


def tower_type_reason(type_name: str, tower_id: int | None = None) -> FallbackReason:
    """The ``tower_type`` reason for a tower outside the native set."""
    if not native_tower_types():
        return FallbackReason("tower_type", f"{_TOWERS_ROUTED}: {type_name}", tower_id)
    return FallbackReason("tower_type", f"{type_name}: not in the native tower set (bridge.NATIVE_TOWER_TYPES / "
                                        f"{NATIVE_TOWERS_ENV})", tower_id)


def spec_reason(gd: "GameData", type_name: str, seq: Any, tower_id: int | None = None) -> FallbackReason | None:
    """None when tower ``(type_name, seq)`` compiles into a C++ spec, else the ``spec`` reason."""
    from bloonsim.fast.static import SpecUnsupported, ensure_spec

    try:
        ensure_spec(gd, data_for(gd), type_name, tuple(seq))
    except SpecUnsupported as e:
        return FallbackReason("spec", f"{type_name}{tuple(seq)}: {e}", tower_id)
    return None


def _cobra_flags_reason(flags: dict) -> str | None:
    """[sim-cobra] The Cobra flags as engine.tasks.special writes them: ``bloon_adjustment`` an int,
    ``boost_reducer`` a dict of ``"Tower"`` / ``"Bloon"`` -> float, ``bloon_round_reducer`` a bool."""
    if "bloon_adjustment" in flags and type(flags["bloon_adjustment"]) is not int:
        return "bloon_adjustment type"
    red = flags.get("boost_reducer", {})
    if not (type(red) is dict and all(k in ("Tower", "Bloon") and type(v) is float for k, v in red.items())):
        return "boost_reducer type"
    if "bloon_round_reducer" in flags and type(flags["bloon_round_reducer"]) is not bool:
        return "bloon_round_reducer type"
    return None


def _tower_reason(gd: "GameData", side: Any, t: Any) -> FallbackReason | None:
    """Why the C++ engine cannot run tower ``t`` (None = it can). Sub-objects are gated by their root's type."""
    root = side.towers.get(t.parent_id, t) if t.parent_id is not None else t
    tid = t.id
    if not tower_type_native(root.type_name):
        return tower_type_reason(root.type_name, tid)
    if t.kind == "aircraft":
        return _aircraft_reason(gd, side, t, root)  # [package 6] fs_aircraft.cpp
    sub = t.kind == "subtower"  # [package 7] CreateTower sub-towers (fs_subtowers.cpp)
    if sub:
        # an orphan (its parent removed before a pending RandomFire of the removed tower built it: Python only until
        # package 3) is gated by its own type above
        if root is not t and (root.kind != "tower" or root.parent_id is not None or tid not in root.children):
            return FallbackReason("tower_state", "sub-tower of a non-tower parent", tid)
        if t.children:
            return FallbackReason("tower_state", "sub-tower children", tid)
    elif t.kind != "tower" or t.parent_id is not None:
        return FallbackReason("tower_state", f"tower kind {t.kind}", tid)
    for cid in t.children:  # [package 6] list aircraft, [package 7] CreateTower sub-towers (checked as towers)
        c = side.towers.get(cid)  # [package 6+] launched aircraft too (checked as aircraft)
        if c is None or c.kind not in ("aircraft", "subtower"):
            return FallbackReason("tower_state", "tower children", tid)
    # [package 4] the modifier stack and auras are native (fs_modifiers.cpp)
    if t.store is not None:
        return FallbackReason("tower_state", "tower store", tid)
    b = t.bank  # [package 5] the Monkey Bank is native (fs_collectables.cpp)
    if b is not None and not all(type(v) is float for v in (b.balance, b.max_money, b.interest_multiplier,
                                                              b.last_round_end_balance)):
        return FallbackReason("tower_state", "bank field types", tid)
    # [package 7] lifetimes are native (fs_subtowers.cpp sub_tick_lifetime)
    if not all(v is None or type(v) is float for v in (t.lifetime_left, t.round_lifetime_left)):
        return FallbackReason("tower_state", "tower lifetime types", tid)
    keys = _SUB_FLAG_KEYS if sub else _FLAG_KEYS
    if not set(t.flags) <= keys:
        return FallbackReason("tower_state", f"tower flags {sorted(set(t.flags) - keys)}", tid)
    at = t.flags.get("ability_target")  # [package 7] an Overclock target waiting for the Fire
    if "ability_target" in t.flags and type(at) is not int:
        return FallbackReason("tower_state", "ability_target type", tid)
    for k in ("hand", "launch_mirror"):  # [hand] fs_projectiles.cpp tower_left_hand reads an int or a bool
        if k in t.flags and type(t.flags[k]) not in (int, bool):
            return FallbackReason("tower_state", f"{k} type", tid)
    why = _cobra_flags_reason(t.flags)  # [sim-cobra] fs_tasks.cpp / fs_round.cpp / fs_match.cpp read them typed
    if why:
        return FallbackReason("tower_state", why, tid)
    if any(ws is not None and ws.private.get("target_screen", "tap") not in ("tap", "open") for ws in t.weapons):
        return FallbackReason("tower_state", "target_screen value", tid)
    # [tv2-dartling] manual-target firing (CWeapon::Fire 0x10036decb) is native since the wave-1 re-sync
    for ws in t.weapons:
        if ws is not None and not set(ws.private) <= _WPRIV_KEYS:
            return FallbackReason("tower_state", f"weapon private {sorted(set(ws.private) - _WPRIV_KEYS)}", tid)
    return spec_reason(gd, t.type_name, t.upgrade_seq, tid)


#: [wave 2, package 3] live-task kinds of engine.tasks.core the C++ engine runs besides projectiles (fs_tasks.cpp
#: process_live; state layout: fs_io.cpp live_from / live_to). "randomfire" is package 5's (fs_collectables.cpp).
LIVE_KINDS: frozenset[str] = frozenset({"timer", "timerfire", "effect", "aoe", "chain", "bloon_spawned_event"})
_TIMER_KINDS = ("timer", "timerfire", "effect")
_EFFECT_KEYS = ("has_duration", "anim_t", "loops", "stage", "anim_end")
_CHAIN_NODE_KEYS = ("timer", "jumps", "x", "y", "lines")


def _f(v: Any) -> bool:
    return type(v) is float


def _i(v: Any) -> bool:
    return type(v) is int


def _b(v: Any) -> bool:
    return type(v) is bool


def _pt(v: Any) -> bool:
    return type(v) is tuple and len(v) == 2 and _f(v[0]) and _f(v[1])


def _live_shape(t: Any) -> str | None:
    """None when the live task's fields have exactly the Python types the C++ export rebuilds, else what differs."""
    k = t.kind
    common = (_i(t.id) and _i(t.owner_tower) and _i(t.owner_player) and _b(t.alive) and _b(t.can_hit_camo)
              and (t.weapon_slot is None or _i(t.weapon_slot)) and _b(t.remove_on_round_end))
    if not common:
        return "field types"
    if k in _TIMER_KINDS:
        if not (_f(t.delay) and type(t.indices) is tuple and all(_i(i) for i in t.indices) and _pt(t.origin)
                and _f(t.elapsed) and _i(t.loops_left) and (t.heading is None or _f(t.heading))
                and (t.target_bloon is None or _i(t.target_bloon)) and (t.target_point is None or _pt(t.target_point))
                and (t.hit_bloon is None or _i(t.hit_bloon)) and _b(t.underground_ok)):
            return "timer field types"
        cd = t.child_dir
        if cd is not None and not (type(cd) is tuple and len(cd) == 3 and all(_f(x) for x in cd)):
            return "timer child_dir"
        e = t.effect
        if (e is None) != (k != "effect"):
            return "timer effect"
        if e is not None and not (type(e) is dict and tuple(e) == _EFFECT_KEYS and _b(e["has_duration"])
                                  and _f(e["anim_t"]) and _i(e["loops"]) and (e["stage"] is None or _f(e["stage"]))
                                  and (e["anim_end"] is None or _f(e["anim_end"]))):
            return "effect state"
        return None
    if k == "aoe":
        if not (_f(t.x) and _f(t.y) and _f(t.duration) and _f(t.elapsed) and _b(t.underground_ok)):
            return "aoe field types"
        return None
    if k == "bloon_spawned_event":  # [package 3] SpawnEventState
        if not (_f(t.remaining) and _i(t.count) and _pt(t.origin)):
            return "bloon_spawned_event field types"
        return None
    if k == "chain":
        if not (_pt(t.origin) and _i(t.chain_id) and type(t.nodes) is list and type(t.lit) is list
                and all(_i(x) for x in t.lit) and type(t.lines) is dict and _i(t.state) and _f(t.linger)):
            return "chain field types"
        for n in t.nodes:
            if not (type(n) is dict and tuple(n) == _CHAIN_NODE_KEYS and type(n["timer"]) is np.float32
                    and _i(n["jumps"]) and _f(n["x"]) and _f(n["y"]) and _i(n["lines"])):
                return "chain node"
        if tuple(t.lines) != tuple(range(len(t.lines))) or not all(_pt(p) for p in t.lines.values()):
            return "chain lines"
        return None
    return f"kind {k}"


def _live_reason(gd: "GameData", task: Any) -> FallbackReason | None:
    from bloonsim.fast.static import SpecUnsupported, ensure_ref_spec

    owner = getattr(task, "owner_tower", None)
    ref, path = task.task_ref
    if not ref or ref[0] == "weapon":  # [package 8] a power weapon's live task (bloonsim/fast/powers.py)
        from bloonsim.fast.powers import live_ref_reason

        why = live_ref_reason(gd, task) or _live_shape(task)
        return FallbackReason("task", f"live {task.kind}: {why}", owner) if why else None
    if ref[0] not in ("tower", "aircraft") or not path:  # [package 6] list-aircraft weapons too
        return FallbackReason("task", f"live {task.kind} reference", owner)
    if not tower_type_native(ref[1]):
        return tower_type_reason(ref[1], owner)
    if task.spec is not None:  # [package 4] the modifier snapshot is carried (fs_tasks.h LiveTask::snap)
        return FallbackReason("task", f"live {task.kind} embedded spec", owner)
    why = _live_shape(task)
    if why:
        return FallbackReason("task", f"live {task.kind}: {why}", owner)
    try:
        ensure_ref_spec(gd, data_for(gd), ref)
    except SpecUnsupported as e:
        return FallbackReason("spec", f"live {task.kind} spec: {e}", owner)
    return None


def _f2(v: Any) -> bool:
    return type(v) is tuple and len(v) == 2 and type(v[0]) is float and type(v[1]) is float


def _curves_ok(curves: Any) -> bool:
    """[package 6+] AirState.curves: a tuple of (300 cached (x, y) points as a tuple, length) pairs."""
    if type(curves) is not tuple:
        return False
    for c in curves:
        if type(c) is not tuple or len(c) != 2 or type(c[0]) is not tuple or type(c[1]) is not float:
            return False
        if len(c[0]) != 300 or not all(_f2(p) for p in c[0]):
            return False
    return True


def _custom_path_ok(cp: Any) -> bool:
    """[package 6+] AirState.custom_path: None or a FlightPath (tuples of float pairs / floats)."""
    from bloonsim.engine.aircraft import FlightPath

    if cp is None:
        return True
    if type(cp) is not FlightPath or type(cp.pts) is not tuple or type(cp.cum) is not tuple:
        return False
    return (len(cp.pts) == len(cp.cum) and len(cp.pts) >= 2 and all(_f2(p) for p in cp.pts)
            and all(type(v) is float for v in cp.cum))


def _air_state_ok(st: Any) -> str | None:
    """[package 6] The AirState shapes fs_aircraft.cpp imports and exports exactly. [package 6+] Curve flight
    (carriers), custom paths (Supply Drop), the RedeployTower mode and TerminateAtEndOfPath are native."""
    if not _curves_ok(st.curves) or not _custom_path_ok(st.custom_path):
        return "aircraft curve / custom path types"
    if st.remove:
        return "aircraft removal flag"  # set and acted upon in the same tick: never seen at a tick boundary
    ints = (st.mode, st.prev_mode, st.path_index, st.patrol_idx, st.curve_idx)
    if not all(type(v) is int for v in ints) or not all(type(v) is float for v in (st.dist, st.elapsed)):
        return "aircraft field types"
    if not all(type(v) is bool for v in (st.on_path, st.terminate_at_end, st.use_target_path, st.has_path, st.remove)):
        return "aircraft field types"
    if not all(_f2(v) for v in (st.vel, st.centre, st.move_target, st.join_t, st.join_d)):
        return "aircraft vector types"
    if type(st.patrol) is not tuple or len(st.patrol) != 2 or not all(_f2(p) for p in st.patrol):
        return "aircraft patrol types"
    if not all(v is None or type(v) is int for v in (st.pursuit, st.curve_target)):
        return "aircraft target types"
    if type(st.carry_id) is not int or not _f2(st.drop) or type(st.wait) is not float or \
            not all(type(v) is bool for v in (st.carrying, st.waiting, st.saved_flag)) or \
            not (st.mask_mod is None or _mask_mod_ok(st.mask_mod)):
        return "aircraft redeploy types"
    return None


def _mask_mod_ok(m: Any) -> bool:
    """[redeploy] a data.mask modifier tuple: ("circle", x, y, r, flags) / ("area", x, y, w, h, flags)."""
    n = {"circle": 5, "area": 6}.get(m[0]) if type(m) is tuple and m else None
    return n == len(m) and all(type(v) is float for v in m[1:-1]) and type(m[-1]) is int


def _aircraft_reason(gd: "GameData", side: Any, t: Any, root: Any) -> FallbackReason | None:
    """[package 6] A placed tower's list aircraft (Monkey Ace, Heli Pilot) flies in fs_aircraft.cpp."""
    from bloonsim.engine.aircraft import AirState
    from bloonsim.fast.static import NATIVE_AIRCRAFT_FLAGS, SpecUnsupported, ensure_aircraft_spec, ensure_spec

    R = FallbackReason
    tid = t.id
    if root is t or root.kind != "tower" or root.parent_id is not None or tid not in root.children:
        return R("tower_state", "aircraft without a placed parent tower", tid)
    launched = bool(t.flags.get("launched"))  # [package 6+] a LaunchAircraft plane: its own .tower, no upgrades
    if launched:
        if t.flags.get("launched") is not True or "parent_type" in t.flags or tuple(t.upgrade_seq) != ():
            return R("tower_state", "launched aircraft shape", tid)
    elif t.flags.get("parent_type") != root.type_name or tuple(t.upgrade_seq) != tuple(root.upgrade_seq):
        return R("tower_state", "list aircraft of another parent sequence", tid)
    if t.children or t.store is not None or t.bank is not None:
        return R("tower_state", "aircraft children / store / bank", tid)
    # [package 6+] the real-time Duration lifetime is native (fs_aircraft.cpp process_flying)
    if not (t.lifetime_left is None or type(t.lifetime_left) is float) or t.round_lifetime_left is not None:
        return R("tower_state", "aircraft lifetime", tid)
    if not set(t.flags) <= NATIVE_AIRCRAFT_FLAGS:
        return R("tower_state", f"aircraft flags {sorted(set(t.flags) - NATIVE_AIRCRAFT_FLAGS)}", tid)
    st = t.flags.get("air")
    if not isinstance(st, AirState):
        return R("tower_state", "aircraft without flight state", tid)
    why = _air_state_ok(st)
    if why:
        return R("tower_state", why, tid)
    for ws in t.weapons:
        if ws is not None and not set(ws.private) <= _WPRIV_KEYS:
            return R("tower_state", f"weapon private {sorted(set(ws.private) - _WPRIV_KEYS)}", tid)
    try:
        if launched:
            ensure_spec(gd, data_for(gd), t.type_name, ())
        else:
            ensure_aircraft_spec(gd, data_for(gd), root.type_name, tuple(root.upgrade_seq))
    except SpecUnsupported as e:
        if launched:
            return R("spec", f"{t.type_name}() launched aircraft: {e}", tid)
        return R("spec", f"{root.type_name}{tuple(root.upgrade_seq)} aircraft: {e}", tid)
    return None


def _air_pack(st: Any) -> tuple:
    cp = st.custom_path  # [package 6+] curves (carriers) and the custom path (Supply Drop)
    return (st.mode, st.prev_mode, st.path_index, st.on_path, st.dist, st.vel, st.centre, st.terminate_at_end,
            st.move_target, st.patrol, st.patrol_idx, st.pursuit, st.use_target_path, st.curve_idx, st.curve_target,
            st.join_t, st.join_d, st.has_path, st.elapsed, st.remove, st.curves,
            None if cp is None else (cp.pts, cp.cum),
            (st.carry_id, st.drop, st.carrying, st.waiting, st.wait, st.mask_mod, st.saved_flag))  # [redeploy]


def _air_unpack(t: tuple) -> Any:
    from bloonsim.engine.aircraft import AirState, FlightPath

    cp = None if t[21] is None else FlightPath(t[21][0], t[21][1])
    return AirState(mode=t[0], prev_mode=t[1], path_index=t[2], on_path=t[3], dist=t[4], vel=t[5], centre=t[6],
                    terminate_at_end=t[7], move_target=t[8], patrol=t[9], patrol_idx=t[10], pursuit=t[11],
                    use_target_path=t[12], curve_idx=t[13], curves=t[20], curve_target=t[14], join_t=t[15],
                    join_d=t[16], custom_path=cp, has_path=t[17], elapsed=t[18], remove=t[19], carry_id=t[22][0],
                    drop=t[22][1], carrying=t[22][2], waiting=t[22][3], wait=t[22][4], mask_mod=t[22][5],
                    saved_flag=t[22][6])


def _ref_native(gd: "GameData", type_name: str) -> bool:
    """A task reference's tower type is native: in the native set, or [package 6+] a LaunchAircraft plane type of a
    native parent type (its tasks reference ``("tower", plane, (), slot)``; the plane is gated by its parent)."""
    if tower_type_native(type_name):
        return True
    from bloonsim.fast.static import launched_parents

    return any(tower_type_native(p) for p in launched_parents(gd).get(type_name, ()))


_COL_KINDS = ("collectable", "hover_collect", "randomfire")
_RF_KEYS = ("lehmer", "path_only", "place_only", "full_range", "target_bloon")


def _col_task_reason(gd: "GameData", task: Any) -> FallbackReason | None:
    """[package 5] Live collectables, cursor / farmer pulls and pending RandomFires (fs_collectables.cpp)."""
    from bloonsim.fast.static import SpecUnsupported, ensure_spec

    kind = task.kind
    owner = getattr(task, "owner_tower", None)
    if kind == "hover_collect":
        if not all(type(v) is float for v in (task.cx, task.cy, task.elapsed, task.delay, task.speed)):
            return FallbackReason("task", "hover_collect field types", owner)
        return None
    if kind == "collectable":
        ref, path = task.ref, task.path
        # [sim-lives-native] gives_lives / lives are native (do_collect -> give_lives, fs_match.cpp); an embedded
        # children tuple (no ref) is not
        if task.children:
            return FallbackReason("task", "collectable children", owner)
    else:
        ref, path = task.task_ref
        rf = task.rf
        if task.spec is not None:  # [package 4] the snapshot is carried
            return FallbackReason("task", "randomfire embedded spec", owner)
        ut = task.user_tower  # [package 3] a sold owner's TowerState is carried (ColTask::user_tower)
        if ut is not None:
            if ut.parent_id is not None:
                return FallbackReason("task", "randomfire of a removed sub-tower", owner)
            why = _tower_reason(gd, None, ut)
            if why:
                return FallbackReason("task", f"randomfire user tower: {why}", owner)
        # [package 3] path_only (OnlyTargetPathLocations, fs_tasks.cpp rf_path_search) and [package 7] place_only
        # (fs_subtowers.cpp sub_place_search) are native
        if tuple(rf) != _RF_KEYS or type(task.wait) is not float:
            return FallbackReason("task", "randomfire state", owner)
    if not ref or ref[0] != "tower" or not path:
        return FallbackReason("task", f"{kind} reference", owner)
    if not _ref_native(gd, ref[1]):
        return tower_type_reason(ref[1], owner)
    try:
        ensure_spec(gd, data_for(gd), ref[1], tuple(ref[2]))
    except SpecUnsupported as e:
        return FallbackReason("spec", f"{kind} spec: {e}", owner)
    return None


def _task_reason(gd: "GameData", task: Any) -> FallbackReason | None:
    from bloonsim.fast.static import SpecUnsupported, ensure_ref_spec

    kind = getattr(task, "kind", None)
    if kind in LIVE_KINDS and hasattr(task, "task_ref"):
        return _live_reason(gd, task)  # [package 3]
    if kind == "sacrifice":  # [package 3] the Temple's SacrificeState (no task reference)
        ok = (_i(task.id) and _i(task.owner_tower) and _i(task.owner_player) and type(task.totals) is list
              and len(task.totals) == 5 and all(_i(x) for x in task.totals) and _f(task.elapsed) and _b(task.alive)
              and _b(task.remove_on_round_end))
        return None if ok else FallbackReason("task", "sacrifice field types", task.owner_tower)
    if kind == "transfer_game":  # the Cobra's TransferState (no task reference; fs_io.cpp live_from)
        ok = (_i(task.id) and _i(task.owner_tower) and _i(task.owner_player) and _i(task.bloon)
              and _i(task.bloon_side) and _pt(task.pos) and _pt(task.target) and _pt(task.arrival)
              and _b(task.transferred) and _b(task.alive) and _b(task.remove_on_round_end))
        return None if ok else FallbackReason("task", "transfer_game field types", task.owner_tower)
    if kind in _MOD_TASK_KINDS:
        return None  # [package 4] TowerModifier live tasks (fs_modifiers.cpp); their towers are checked as towers
    if kind in _COL_KINDS:
        return _col_task_reason(gd, task)
    if kind in _PW_TASK_KINDS:  # [package 8] live power tasks (fs_powers.cpp)
        from bloonsim.fast import powers

        why = powers.task_reason(gd, task)
        return FallbackReason("task", why) if why else None
    if kind != "projectile":
        return FallbackReason("task", f"live task {getattr(task, 'kind', type(task).__name__)}")
    owner = getattr(task, "owner_tower", None)
    ref, path = task.task_ref
    pr = task.private
    power = not ref or ref[0] == "weapon"  # [package 8] power projectiles (bloonsim/fast/powers.py)
    if power:
        from bloonsim.fast.powers import projectile_reason

        why = projectile_reason(gd, task)
        if why:
            return FallbackReason("task", why, owner)
    else:
        if ref[0] not in ("tower", "aircraft") or not path:  # [package 6] list-aircraft weapons
            return FallbackReason("task", "projectile reference", owner)
        if not _ref_native(gd, ref[1]):  # [package 6+] launched plane types too
            return tower_type_reason(ref[1], owner)
        if "task" in pr:
            return FallbackReason("task", "projectile kind", owner)
    if not set(pr) - {"task"} <= _PPRIV_KEYS:
        return FallbackReason("task", f"projectile private {sorted(set(pr) - _PPRIV_KEYS - {'task'})}", owner)
    mv = pr.get("mv") or {}
    # [package 2] Target / GoToTarget / MotionCurve / RotateAroundTower / ReturnToSender are native (fs_projectiles.cpp)
    if mv.get("type") not in _MV_TYPES or set(mv) - _MV_KEYS:
        return FallbackReason("task", f"projectile movement {mv.get('type')}", owner)
    if power:
        return None
    try:
        ensure_ref_spec(gd, data_for(gd), ref)
    except SpecUnsupported as e:
        return FallbackReason("spec", f"projectile spec: {e}", owner)
    # [package 6+] a removed tower's projectile applies its statuses with its GoneTower natively (fs_status.cpp
    # do_status_task; the object shares its Bloons::gone entry with the statuses, fs_io.cpp)
    if "gone_tower" in pr and type(pr["gone_tower"]).__name__ != "GoneTower":
        return FallbackReason("task", "projectile gone_tower type", owner)
    return None


def _status_reason(side: Any) -> FallbackReason | None:
    """[status] Every status type runs in fs_status.cpp (typed params, exported key by key; engine flags too). Refused:
    shapes the typed import cannot hold (fs_status_io.cpp raises; checked cheaply here). [pkg1+] The weapon statuses'
    fire is native (IceShards from a live tower: fs_weapons.cpp fire_from_bloon; ViralFrost spread: fs_status.cpp
    viral_fire); the source tower is on the field, so _tower_reason has already checked its type and spec. [package
    6+] A GoneTower shared by statuses and live tasks is one Bloons::gone entry natively (fs_io.cpp imports / exports
    it by identity)."""
    R = FallbackReason
    b = side.bloons
    if not b.statuses:
        return None
    for sts in b.statuses.values():
        for bit, st in sts.items():
            if st.bit != bit or bit not in _STATUS_BITS:
                return R("status", f"status {bit:#x}")
            for v in (st.remaining, st.speed_scale, st.damage_rate, st.dot_timer, st.duration):
                if type(v) is not float:
                    return R("status", "status field type")
    return None


def config_reason(config: Any, gd: "GameData") -> FallbackReason | None:
    """None when the C++ engine runs matches of ``config`` (kind ``config`` otherwise)."""
    if not _default_unknowns(config.unknowns):
        return FallbackReason("config", "non-default UnknownsConfig")
    if config.mode != gd.rules.mode or config.ruleset != gd.rules.ruleset:
        return FallbackReason("config", "config mode/ruleset differs from GameData")
    if getattr(config, "sandbox", False):
        return FallbackReason("config", "sandbox match")  # [verify1] Sandbox weapon gates / spawning are Python-only
    if getattr(config, "spectator", False):
        return FallbackReason("config", "spectator match")  # [spectator] mirror round flow / lives are Python-only
    if getattr(config, "local_slot", None) is not None:
        return FallbackReason("config", "client match (local_slot)")  # [client] mirror field / guest round flow
    if getattr(config, "hand_aim", "auto") != "auto":
        # [dec-aim] fs_weapons.cpp always runs the auto-aim stand-in (MatchConfig.hand_aim "auto"); "off" (real-trace
        # replays) is Python-only
        return FallbackReason("config", "hand_aim off")
    return None


def check_supported(ms: "MatchState", gd: "GameData") -> FallbackReason | None:
    """None when the C++ engine simulates ``ms`` exactly, else the first reason it cannot (yet), a
    :class:`~bloonsim.fast.FallbackReason` (a ``str`` whose value is the human detail)."""
    from bloonsim.fast.powers import bloon_power_reason

    R = FallbackReason
    for side in ms.sides:
        # [package 2] SideState.homing is native state (fs_projectiles.cpp homing_event); only its shape is checked
        for bid, pids in side.homing.items():
            if type(bid) is not int or type(pids) is not list or not all(type(x) is int for x in pids):
                return R("homing", "homing entry types")
        if not all(_mask_mod_ok(m) for m in side.mask_mods):  # [redeploy] fs_aircraft.cpp mask_mod_from
            return R("tower_state", "mask modifier types")
        for t in side.towers.values():
            r = _tower_reason(gd, side, t)
            if r:
                return r
        for t in side.tasks.values():
            r = _task_reason(gd, t)
            if r:
                return r
        for t in side.pending_tasks:
            r = _task_reason(gd, t)
            if r:
                return r
    r = config_reason(_config_of(ms), gd)
    if r:
        return r
    for side in ms.sides:
        for sm in side.spawn_modifiers:  # [package 8] send price / eco factors: fs_powers.cpp pw_send_cost_mult / eco
            if any(type(sm.params.get(k, 1.0)) not in (int, float) for k in _SEND_FACTOR_KEYS):
                return R("spawn_modifier", "spawn modifier send price/eco factor types")
        b = side.bloons
        r = _status_reason(side)
        if r:
            return r
        for v in b.overflow.values():
            if type(v) is not float:
                return R("bloons", "overflow type")
        s = _bloon_power_reason(side, gd)
        if s:
            return R("spawn_modifier", s)
        s = _stats_ok(side.stats)
        if s:
            return R("stats", s)
    for i, p in enumerate(ms.players):
        s = _stats_ok(p.stats)
        if s:
            return R("stats", s)
        s = _bloon_loadout_reason(ms, gd, i)
        if s:
            return R("power", s)
    for m in ms.network:
        if m.kind in _PW_NET_KINDS:  # [package 8] power messages (fs_powers.cpp pw_on_message)
            from bloonsim.fast.powers import message_reason

            s = message_reason(gd, m)
            if s:
                return R("power", s)
            continue
        if m.kind not in _NET_KINDS:
            return R("network", f"net message {m.kind}")
        if m.kind == "bloon_boost":
            pd = gd.powers.get(m.payload.get("power"))
            if pd is None or pd.category != "Bloon" or "x" in m.payload or "y" in m.payload:
                return R("power", "bloon_boost payload")
            why = bloon_power_reason(gd, pd.type_name)  # [package 8] fs_match.cpp bloon_boost_arrival
            if why:
                return R("power", f"bloon power {why}")
        if m.kind == "player_damage" and not (  # [sim-cobra] {"amount": u32, "min_health": u32} (special.player_damage)
                type(m.payload) is dict and tuple(m.payload) == ("amount", "min_health")
                and all(type(v) is int for v in m.payload.values())):
            return R("network", "player_damage payload")
    if ms.round.round_seed and not isinstance(ms.round.round_seed, int):
        return R("round", "round seed type")
    return None


def _place_refusal(ms: "MatchState", gd: "GameData", sa: Any, extra: tuple) -> str | None:
    """[sweep] Why fs_actions.cpp ``tower_actions_precheck`` refuses this PlaceTower (None = it does not): the type is
    outside the native set / its base spec does not compile, the base spec's lifecycle is not native (``life.reason``
    non-empty after the list aircraft is attached), or the field's map has no placement mask."""
    from bloonsim.fast.static import SpecUnsupported, _attach_aircraft, compile_spec

    if extra[3] < 0:
        return "type not native or its spec does not compile"
    try:
        pack = compile_spec(gd, sa.action.tower, ())
        _attach_aircraft(gd, data_for(gd), sa.action.tower, (), pack)
        life = (pack.get("life") or {}).get("reason") or ""
    except (SpecUnsupported, LookupError, ValueError, TypeError):
        life = "?"
    if life:
        return f"lifecycle not native: compile_spec life reason {life!r}"
    side = ms.sides[sa.player & 1]
    try:
        mask = getattr(gd.map(side.map_name).sides[side.map_side], "mask", None)
    except (LookupError, ValueError, TypeError):
        mask = None
    if mask is None:
        return f"no placement mask for {side.map_name} / {side.map_side}"
    return None


def _upgrade_refused(gd: "GameData", t: Any, path: Any) -> bool:
    """[sweep] fs_actions.cpp's precheck of an UpgradeTower of an existing tower: a legal next purchase whose spec does
    not compile or whose lifecycle is not native is refused (an illegal one is rejected natively)."""
    from bloonsim.fast import _upgrade_sequences
    from bloonsim.fast.static import SpecUnsupported, _attach_aircraft, compile_spec

    nseq = tuple(t.upgrade_seq) + (path,)
    try:
        if nseq not in _upgrade_sequences(gd, t.type_name):
            return False
    except (LookupError, ValueError, TypeError):
        return True
    if spec_reason(gd, t.type_name, nseq) is not None:
        return True
    try:
        pack = compile_spec(gd, t.type_name, nseq)
        _attach_aircraft(gd, data_for(gd), t.type_name, nseq, pack)
    except (SpecUnsupported, LookupError, ValueError, TypeError):
        return True
    return bool((pack.get("life") or {}).get("reason"))


#: [dec-native-guard] gd -> {(type, seq, path): native} (:func:`upgrade_native`)
_UPGRADE_NATIVE: "weakref.WeakKeyDictionary[Any, dict[tuple, bool]]" = weakref.WeakKeyDictionary()


def upgrade_native(gd: "GameData", type_name: str, seq: Any, path: Any) -> bool:
    """[dec-native-guard] Whether an UpgradeTower of a ``type_name`` tower bought in purchase order ``seq`` on
    ``path`` leaves a tower the C++ engine runs: False exactly when fs_actions.cpp's precheck refuses it (the next
    purchase is legal and its spec does not compile or its lifecycle is not native: ``_upgrade_refused``; no loadout
    upgrade since [sim-cobra] (the Cobra 1/x -> 2/x, x/1 -> x/2) and [sim-heli-chinook] (Heli Pilot x/3 -> x/4) are
    native, docs/simulator/NATIVE_GAPS_2026-10-22.md §2.2 class C). An
    illegal upgrade is True (rejected natively, not refused). Memoised per (gd, type, seq, path); True without the
    extension (nothing forks natively then, so nothing is filtered)."""
    memo = _UPGRADE_NATIVE.get(gd)
    if memo is None:
        memo = _UPGRADE_NATIVE.setdefault(gd, {})
    key = (type_name, seq if type(seq) is tuple else tuple(seq), path)
    hit = memo.get(key)
    if hit is None:
        from bloonsim.fast import available

        t = SimpleNamespace(type_name=str(type_name), upgrade_seq=tuple(int(p) for p in seq))
        hit = memo[key] = (not available()) or not _upgrade_refused(gd, t, int(path))
    return hit


def due_action_reason(ms: "MatchState", gd: "GameData") -> FallbackReason:
    """The ``action`` reason for the tick at ``ms.tick``: the first due pending action the C++ engine does not apply
    (``pending_pack`` kind 0)."""
    due = [sa for sa in ms.pending_actions if sa.tick <= ms.tick]
    for sa in due:
        if pending_pack(sa, gd)[4] == 0:
            a = sa.action
            pd = gd.powers.get(a.power) if type(a).__name__ == "ActivatePower" else None
            if pd is not None and pd.category != "Bloon":  # [package 8] the power's refusal (bloonsim/fast/powers.py)
                return FallbackReason("action", f"ActivatePower {a.power}: {_power_action_reason(gd, a)}")
            if pd is not None:
                from bloonsim.fast.powers import bloon_power_reason

                return FallbackReason("action", f"ActivatePower {bloon_power_reason(gd, a.power)}")
            return FallbackReason("action", f"{type(sa.action).__name__} (applied by the Python engine)")
    for sa in due:  # [B-145] fs_powers.cpp pw_precheck: Tower Mega Boost's upgrade pass
        if type(sa.action).__name__ == "ActivatePower" and sa.action.power == "TowerPower_MegaBoost":
            from bloonsim.fast.powers import mega_reason

            why = mega_reason(ms, gd, sa.player & 1)
            if why:
                return FallbackReason("action", f"ActivatePower TowerPower_MegaBoost: {why}")
    # [C3] a tower action fs_actions.cpp refused in its pre-tick check (tower_actions_precheck)
    placed: set[int] = set()
    for sa in due:
        pk = pending_pack(sa, gd)
        kind, extra = pk[4], pk[9]
        name = type(sa.action).__name__
        if kind == PA_PLACE and (sa.action.tower in ms.config.loadouts[sa.player].towers
                                 or sa.action.tower == "MonkeyFarmer"):
            # [sweep] name the placement only when fs_actions.cpp refused the placement itself (a native type whose
            # base spec has a native lifecycle on a masked map passes; the refusal is then a later action's)
            what = _place_refusal(ms, gd, sa, extra)
            if what is not None:
                return FallbackReason("action", f"{name} {sa.action.tower} ({what})")
            placed.add(sa.player & 1)
            continue
        if kind == PA_UPGRADE:
            t = ms.sides[sa.player & 1].towers.get(sa.action.tower_id)
            if t is None:
                if (sa.player & 1) in placed:
                    return FallbackReason("action", "UpgradeTower of an unknown tower id in a tick with a placement on "
                                                    "that field (it may name the tower placed first)")
                continue  # [sweep] rejected natively (no_such_tower)
            if not _upgrade_refused(gd, t, sa.action.path):
                # [package 6+] a Temple's sacrifice of status-applying towers is native (shared GoneTower); [C8-1] so is
                # the upgrade of a Temple whose sacrifice removed weapon slots (flags["removed_slots"] kept None)
                continue  # [sweep] a legal upgrade to a native spec, or an illegal one (rejected natively)
            return FallbackReason("action", "UpgradeTower (the upgraded spec does not compile or its lifecycle is not "
                                            "native)")
        if kind == PA_SELL:
            side = ms.sides[sa.player & 1]
            t = side.towers.get(sa.action.tower_id)
            if t is None:
                continue  # [sweep] rejected natively
            # [package 6+] the GoneTower (statuses, projectiles) and [package 3] a pending RandomFire's user tower are
            # native: only a RoundSellPriceModifier (tower_actions_precheck) or a child fs_aircraft.cpp
            # air_action_native does not carry is left; otherwise the refusal is another due action's
            uncarried = any(c is None or not ((c.kind == "aircraft" and c.flags.get("air") is not None)
                                              or c.kind == "subtower")
                            for c in (side.towers.get(cid) for cid in t.children))
            if float(getattr(gd.rules, "round_sell_price_modifier", 0.0) or 0.0) != 0.0 or uncarried:
                return FallbackReason("action", "SellTower (RoundSellPriceModifier, or a child the C++ engine does "
                                                "not carry)")
            continue
    return FallbackReason("action", "a due action the C++ engine does not apply")


def __getattr__(name: str) -> Any:
    if name == "NATIVE_TOWERS":  # pre-C2 name: True when any tower type may run natively
        s = native_tower_types()
        return s is None or bool(s)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _bloon_power_reason(side: Any, gd: "GameData") -> str | None:
    """[pw-bloon] [package 8] fs_powers.cpp pw_apply_at_spawn applies every spawn modifier (filters, persists,
    rank-ups, health, the first speed status, visual statuses, natural / sent) and fs_bloons.cpp's upkeep removes
    the dropped IntervalMult copies from the sent queue; only the param shapes it cannot read are refused."""
    from bloonsim.fast.powers import spawn_modifier_reason

    for m in side.spawn_modifiers:
        why = spawn_modifier_reason(gd, m)
        if why:
            return f"spawn modifier {m.source}: {why}"
    for w in side.spawner.send_queue:
        for wm in w.modifiers:
            if type(wm.modifier_id) is not int or type(wm.interval_multiplier) is not float or \
                    type(wm.remaining) is not float:
                return "wave modifier field types"
    return None


def _bloon_loadout_reason(ms: "MatchState", gd: "GameData", player: int) -> str | None:
    """[pw-bloon] Every Bloon power's window may overlap another one natively now (package 8: the first speed status
    wins, as AddStatusEffect with refresh 0); a power the C++ engine does not apply is refused at its activation."""
    return None


def _stats_ok(st: dict) -> str | None:
    for k, v in st.items():
        if not isinstance(k, str):
            return "stats key"
        if type(v) in (int, float):
            continue
        if type(v) is dict:
            for kk, vv in v.items():
                if type(kk) is not int or type(vv) not in (int, float):
                    return "stats map"
            continue
        if type(v) is list:
            if not all(type(x) is int for x in v):
                return "stats list"
            continue
        return f"stats value {k}"
    return None


# ------------------------------------------------------------------------------------------------------------------
# import
# ------------------------------------------------------------------------------------------------------------------

def _stats_pack(st: dict) -> list:
    out = []
    for k, v in st.items():
        if type(v) is dict:
            out.append((k, 1, list(v.items())))
        elif type(v) is list:
            out.append((k, 2, list(v)))
        else:
            out.append((k, 0, v))
    return out


def _wave_pack(w: Any) -> tuple:
    return (w.bloon, int(w.remaining_count), w.interval, w.timer, bool(w.camo), bool(w.regrow), bool(w.sent),
            [(m.modifier_id, m.interval_multiplier, m.remaining) for m in w.modifiers], w.bloonset, w.sender,
            int(w.queued_tick))


def _status_pack(st: Any) -> tuple:
    return (st.bit, st.remaining, st.layers_left, st.speed_scale, st.damage_rate, st.dot_timer, st.source_tower,
            st.source_player, st.params, bool(st.permanent), st.duration)


def _bloons_pack(b: Any) -> tuple:
    n = int(b.n)
    arrs = []
    for name, dt in _ARR:
        a = getattr(b, name)
        if a.dtype != dt or a.ndim != 1 or a.shape[0] != n:
            raise Unsupported(f"bloon column {name}")
        arrs.append(np.ascontiguousarray(a))
    return (n, *arrs,
            [(bid, [_status_pack(st) for st in sts.values()]) for bid, sts in b.statuses.items()],
            list(b.hit_ring.items()), list(b.moab_ancestors.items()), list(b.overflow.items()),
            list(b.last_damage_type.items()), list(b.engine_flags.items()), list(b.regrow_history.items()),
            [(bid, (float(h), bool(f))) for bid, (h, f) in (getattr(b, "ug_hold", None) or {}).items()],  # [ug-hold]
            [(bid, (int(ti), float(h))) for bid, (ti, h) in (getattr(b, "upgrade_to", None) or {}).items()])


def _tower_pack(gd: "GameData", t: Any) -> tuple:
    from bloonsim.fast.static import ensure_aircraft_spec, ensure_spec

    flags, air = t.flags, None
    if t.kind == "aircraft":  # [package 6] the parent's list-aircraft spec; AirState as a tuple (None placeholder)
        if t.flags.get("launched"):  # [package 6+] a LaunchAircraft plane: its own .tower spec
            spec = ensure_spec(gd, data_for(gd), t.type_name, tuple(t.upgrade_seq))
        else:
            spec = ensure_aircraft_spec(gd, data_for(gd), t.flags["parent_type"], tuple(t.upgrade_seq))
        if "air" in flags:
            air = _air_pack(flags["air"])
            flags = dict(flags)
            flags["air"] = None
    else:
        spec = ensure_spec(gd, data_for(gd), t.type_name, tuple(t.upgrade_seq))
    weapons = [None if w is None else
               (w.slot, int(w.phase), w.timer, w.target, w.aim_angle, bool(w.enabled), w.ammo, w.shots_this_round,
                w.cooldown_override, w.sequence_pos, w.private) for w in t.weapons]
    b = t.bank
    bank = None if b is None else (b.balance, b.max_money, b.interest_multiplier, b.last_round_end_balance)
    return (t.id, t.type_name, t.x, t.y, tuple(t.upgrade_seq), t.kind, t.parent_id, list(t.children), t.owner,
            t.placed_tick, t.total_spent, t.targeting, t.aim_point, t.rng_state, weapons, bool(t.modifiers_dirty),
            bool(t.enabled), flags, spec, bank, _mods_pack(t.modifiers), air,
            (t.lifetime_left, t.round_lifetime_left))  # [package 7] lifetimes (fs_subtowers.cpp)


def _mods_pack(mods: Any) -> list:
    """engine.modifiers.ModifierInstance list / tuple -> fs_modifiers.cpp mod_from packs."""
    return [(m.insertion_id, m.level, m.source, m.values, bool(m.is_aura), bool(m.terminate_on_upgrade),
             bool(m.terminate_on_target_change), m.params, m.task_id) for m in mods]


def _mod_unpack(t: tuple) -> Any:
    from bloonsim.engine.modifiers import ModifierInstance

    return ModifierInstance(insertion_id=t[0], level=t[1], source=t[2], values=t[3], is_aura=t[4],
                            terminate_on_upgrade=t[5], terminate_on_target_change=t[6], params=t[7], task_id=t[8])


def _modtask_pack(t: Any) -> tuple:
    """TowerModifierTask / RoundDurationState -> fs_modifiers.cpp modtask_from packs."""
    if t.kind == "tower_modifier_round_duration":
        return (t.kind, t.id, t.modifier_task, t.end_round, t.power, bool(t.alive), bool(t.remove_on_round_end))
    return (t.kind, t.id, t.owner_player, t.source_name, t.source_tower, t.level, t.values, t.range, t.origin,
            t.duration, t.elapsed, bool(t.is_aura), bool(t.use_range_modifier), bool(t.replaces_level),
            bool(t.stackable), bool(t.terminate_on_upgrade), bool(t.terminate_on_target_change),
            bool(t.modify_new_towers), bool(t.apply_to_user), t.tower_filter, t.weapon_slot, tuple(t.task_path),
            t.created_upgrades, t.created_targeting, t.power, list(t.targets), float(t.range_now),
            bool(t.modify_moving), bool(t.src_enabled), bool(t.target_is_wto), bool(t.alive), int(t.persists))


def _modtask_unpack(t: tuple) -> Any:
    if t[0] == "tower_modifier_round_duration":
        from bloonsim.engine.tasks.powers_economy import RoundDurationState

        return RoundDurationState(id=t[1], modifier_task=t[2], end_round=t[3], power=t[4], alive=t[5],
                                  remove_on_round_end=t[6])
    from bloonsim.engine.modifiers import TowerModifierTask

    return TowerModifierTask(
        id=t[1], owner_player=t[2], source_name=t[3], source_tower=t[4], level=t[5], values=t[6], range=t[7],
        origin=t[8], duration=t[9], elapsed=t[10], is_aura=t[11], use_range_modifier=t[12], replaces_level=t[13],
        stackable=t[14], terminate_on_upgrade=t[15], terminate_on_target_change=t[16], modify_new_towers=t[17],
        apply_to_user=t[18], tower_filter=t[19], weapon_slot=t[20], task_path=t[21], created_upgrades=t[22],
        created_targeting=t[23], power=t[24], targets=t[25], range_now=t[26], modify_moving=t[27], src_enabled=t[28],
        target_is_wto=t[29], alive=t[30], persists=t[31])


def _col_task_pack(gd: "GameData", c: Any) -> tuple:
    """[package 5] fs_collectables.cpp col_task_from tuples."""
    from bloonsim.fast.static import ensure_spec

    if c.kind == "hover_collect":
        return ("hover_collect", c.id, c.owner_player, c.target, c.cx, c.cy, c.elapsed, c.delay, c.owner_tower,
                bool(c.alive), bool(c.remove_on_round_end), c.speed, bool(c.follows_cursor))
    if c.kind == "collectable":
        ref, path = c.ref, c.path
        spec = ensure_spec(gd, data_for(gd), ref[1], tuple(ref[2]))
        return ("collectable", c.id, c.owner_tower, c.owner_player, spec, int(ref[3]), tuple(path), c.x, c.y, c.value,
                c.money_multiplier, bool(c.gives_lives), c.elapsed, c.duration, c.collection_radius, c.speed,
                c.heading, bool(c.alive), c.speed_decay, bool(c.keep_on_screen), bool(c.gives_cash_when_expired),
                c.lives, c.lives_multiplier, bool(c.limit_health), c.bonus_manual, bool(c.click_only),
                c.weapon_slot, c.dir_x, c.dir_y, bool(c.uncollected), bool(c.moving))
    ref, path = c.task_ref
    spec = ensure_spec(gd, data_for(gd), ref[1], tuple(ref[2]))
    rf = c.rf
    return ("randomfire", c.id, c.owner_tower, c.owner_player, spec, int(ref[3]), tuple(path), c.origin[0],
            c.origin[1], rf["lehmer"], bool(rf["path_only"]), bool(rf["place_only"]), bool(rf["full_range"]),
            rf["target_bloon"], c.wait, c.target_bloon, bool(c.can_hit_camo), c.weapon_slot, bool(c.alive),
            bool(c.remove_on_round_end), _mods_pack(c.modifier_snapshot),
            None if c.user_tower is None else _tower_pack(gd, c.user_tower))  # [package 3] the sold owner


def _col_task_unpack(t: tuple) -> Any:
    """[package 5] fs_collectables.cpp col_task_to tuples -> the live-task dataclasses."""
    if t[0] == "hover_collect":
        from bloonsim.engine.collectables import HoverCollectState

        return HoverCollectState(id=t[1], owner_player=t[2], target=t[3], cx=t[4], cy=t[5], elapsed=t[6], delay=t[7],
                                 owner_tower=t[8], kind="hover_collect", alive=t[9], remove_on_round_end=t[10],
                                 speed=t[11], follows_cursor=t[12])
    if t[0] == "collectable":
        from bloonsim.engine.collectables import CollectableState

        return CollectableState(id=t[1], owner_tower=t[2], owner_player=t[3], x=t[6], y=t[7], value=t[8],
                                money_multiplier=t[9], gives_lives=t[10], elapsed=t[11], duration=t[12],
                                collection_radius=t[13], speed=t[14], heading=t[15], kind="collectable", alive=t[16],
                                params=t[17], speed_decay=t[18], keep_on_screen=t[19], gives_cash_when_expired=t[20],
                                lives=t[21], lives_multiplier=t[22], limit_health=t[23], bonus_manual=t[24],
                                click_only=t[25], ref=t[4], path=t[5], weapon_slot=t[26], children=(), dir_x=t[27],
                                dir_y=t[28], uncollected=t[29], moving=t[30])
    from bloonsim.engine.tasks.core import RandomFireState

    return RandomFireState(id=t[1], owner_tower=t[2], owner_player=t[3], task_ref=(t[4], t[5]), origin=t[6], rf=t[7],
                           wait=t[8], target_bloon=t[9], can_hit_camo=t[10], weapon_slot=t[11],
                           modifier_snapshot=tuple(_mod_unpack(m) for m in t[14]),
                           kind="randomfire", alive=t[12], remove_on_round_end=t[13], spec=None,
                           user_tower=None if t[15] is None else _tower_unpack(t[15]))  # (shared: _side_unpack)


def _live_pack(gd: "GameData", t: Any) -> tuple:
    """A package-3 live task as the tagged tuple of ``fs_io.cpp live_from`` (the modifier_snapshot last)."""
    from bloonsim.fast.static import ensure_ref_spec

    ref, path = t.task_ref
    emb = None
    if not ref or ref[0] == "weapon":  # [package 8] a power weapon's task (bloonsim/fast/powers.py live_ref)
        from bloonsim.fast.powers import live_ref

        spec, slot, emb = live_ref(gd, data_for(gd), t)
    else:
        spec, slot = ensure_ref_spec(gd, data_for(gd), ref), int(ref[3])  # tower or list-aircraft weapon (package 6)
    head = (t.kind, t.id, t.owner_tower, t.owner_player, spec, slot, tuple(path), t.alive)
    tail = (_mods_pack(t.modifier_snapshot), emb)
    k = t.kind
    if k in _TIMER_KINDS:
        e = t.effect
        ef = None if e is None else (e["has_duration"], e["anim_t"], e["loops"], e["stage"], e["anim_end"])
        return head + (t.delay, t.indices, t.origin, t.elapsed, t.loops_left, t.heading, t.target_bloon,
                       t.target_point, t.hit_bloon, t.can_hit_camo, t.weapon_slot, t.underground_ok,
                       t.remove_on_round_end, t.child_dir, ef) + tail
    if k == "aoe":
        return head + (t.x, t.y, t.duration, t.elapsed, t.can_hit_camo, t.weapon_slot, t.remove_on_round_end,
                       t.underground_ok) + tail
    if k == "bloon_spawned_event":
        return head + (t.remaining, t.count, t.weapon_slot, t.can_hit_camo, t.origin, t.remove_on_round_end) + tail
    return head + (t.origin, t.chain_id,  # chain
                   [(float(n["timer"]), n["jumps"], n["x"], n["y"], n["lines"]) for n in t.nodes], t.lit,
                   list(t.lines.values()), t.state, t.linger, t.can_hit_camo, t.weapon_slot,
                   t.remove_on_round_end) + tail


def _live_unpack(t: tuple) -> Any:
    from bloonsim.engine.tasks.core import AoeState, ChainState, TimerState

    kind, tid, owner, player, ref, path, alive = t[:7]
    r = t[7:-2]
    snap = tuple(_mod_unpack(m) for m in t[-2])
    emb = t[-1]  # [package 8] the embedded TaskSpec of a no-reference power task (None with a reference)
    if kind in _TIMER_KINDS:
        (delay, indices, origin, elapsed, loops_left, heading, tb, tp, hb, camo, slot, ug, rore, cd, ef) = r
        effect = None if ef is None else dict(zip(_EFFECT_KEYS, ef))
        return TimerState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path), delay=delay,
                          indices=indices, origin=origin, elapsed=elapsed, loops_left=loops_left, heading=heading,
                          target_bloon=tb, target_point=tp, hit_bloon=hb, can_hit_camo=camo, weapon_slot=slot,
                          modifier_snapshot=snap, underground_ok=ug, kind=kind, alive=alive, remove_on_round_end=rore,
                          spec=emb, child_dir=cd, effect=effect)
    if kind == "aoe":
        x, y, duration, elapsed, camo, slot, rore, ug = r
        return AoeState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path), x=x, y=y,
                        duration=duration, elapsed=elapsed, can_hit_camo=camo, weapon_slot=slot,
                        modifier_snapshot=snap, kind=kind, alive=alive, remove_on_round_end=rore, spec=emb,
                        underground_ok=ug)
    if kind == "bloon_spawned_event":
        from bloonsim.engine.tasks.special import SpawnEventState

        remaining, count, slot, camo, origin, rore = r
        return SpawnEventState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path),
                               remaining=remaining, count=count, weapon_slot=slot, modifier_snapshot=snap,
                               can_hit_camo=camo, spec=emb, origin=origin, kind=kind, alive=alive,
                               remove_on_round_end=rore)
    origin, chain_id, nodes, lit, lines, state, linger, camo, slot, rore = r  # chain
    return ChainState(id=tid, owner_tower=owner, owner_player=player, task_ref=(ref, path), origin=origin,
                      chain_id=chain_id,
                      nodes=[{"timer": np.float32(a), "jumps": j, "x": x, "y": y, "lines": ln} for a, j, x, y, ln in nodes],
                      lit=lit, lines=dict(enumerate(lines)), state=state, linger=linger, can_hit_camo=camo,
                      weapon_slot=slot, modifier_snapshot=snap, kind=kind, alive=alive, remove_on_round_end=rore,
                      spec=emb)


def _task_pack(gd: "GameData", p: Any) -> tuple:
    from bloonsim.fast.static import ensure_ref_spec

    if p.kind in LIVE_KINDS:
        return _live_pack(gd, p)  # package 3
    if p.kind == "sacrifice":  # package 3 (fs_io.cpp live_from)
        return ("sacrifice", p.id, p.owner_tower, p.owner_player, list(p.totals), p.elapsed, p.alive,
                p.remove_on_round_end)
    if p.kind == "transfer_game":
        return ("transfer_game", p.id, p.owner_tower, p.owner_player, p.bloon, p.bloon_side, p.pos, p.target,
                p.arrival, p.transferred, p.alive, p.remove_on_round_end)
    if p.kind in _MOD_TASK_KINDS:
        return _modtask_pack(p)
    if p.kind in _PW_TASK_KINDS:  # [package 8]
        from bloonsim.fast.powers import task_pack

        return task_pack(p, gd)
    if p.kind != "projectile":
        return _col_task_pack(gd, p)  # package 5
    ref, path = p.task_ref
    if not ref or ref[0] == "weapon":  # [package 8] power projectiles (bloonsim/fast/powers.py)
        from bloonsim.fast.powers import projectile_ref

        spec, slot, path = projectile_ref(gd, data_for(gd), p)
    else:
        spec, slot = ensure_ref_spec(gd, data_for(gd), ref), int(ref[3])  # [package 6] tower / list-aircraft weapon
    return (p.id, p.owner_tower, p.owner_player, spec, slot, tuple(path), p.x, p.y, p.prev_x, p.prev_y,
            p.heading, p.speed, bool(p.alive), p.travelled, p.elapsed, p.pierce_left, bool(p.landed), p.target_bloon,
            bool(p.can_hit_camo), list(p.hit_moabs), p.private, _mods_pack(p.modifier_snapshot))


def _side_pack(side: Any, gd: "GameData") -> tuple:
    sp = side.spawner
    r = side.round
    return (side.index, side.map_name, side.map_side, _bloons_pack(side.bloons),
            ([_wave_pack(w) for w in sp.natural_waves], [_wave_pack(w) for w in sp.send_queue],
             int(sp.spawn_counter),
             # [pwf] self_queue (a state pickled before it has none)
             [_wave_pack(w) for w in (getattr(sp, "self_queue", None) or ())]),
            [(m.id, m.source, m.owner_player, m.remaining, m.affects, m.speed_multiplier, m.interval_multiplier,
              m.health_multiplier, bool(m.affects_children), m.persists, m.params) for m in side.spawn_modifiers],
            (r.round, bool(r.active), r.natural_alive, r.completed_at, r.spawn_window, r.pattern_round, r.pattern_pos),
            _stats_pack(side.stats), side.target_exclude_types, side.damage_exclude_types,
            [_tower_pack(gd, t) for t in side.towers.values()], [_task_pack(gd, t) for t in side.tasks.values()],
            [_task_pack(gd, t) for t in side.pending_tasks],
            [(int(b), list(p)) for b, p in side.homing.items()],  # [package 2] homing observers
            tuple(side.mask_mods))  # [redeploy] the map mask modifiers


def _player_pack(p: Any) -> tuple:
    return (p.index, p.loadout, p.cash, p.income, p.lives, p.income_timer, p.income_multiplier, p.game_time,
            [(t.power, t.max_uses, t.uses, t.elapsed) for t in p.powers], p.global_power_lock,
            p.send_unlock_reducers, bool(p.game_over), p.synced_opponent_cash, p.synced_opponent_income,
            _stats_pack(p.stats), p.net_tick_timer, p.synced_opponent_lives, p.cursor,
            [int(x) for x in getattr(p, "mirror_lag", ())],  # [send-mirror]
            tuple((str(k), int(v)) for k, v in p.limited.items()))  # [limited] fs_actions.cpp do_place


#: [C3] fs_actions.cpp PendingKind codes of the tower actions
PA_PLACE, PA_UPGRADE, PA_SELL, PA_TARGETING, PA_AIM, PA_ABILITY, PA_COMMAND, PA_COLLECT, PA_WITHDRAW, PA_HOVER, \
    PA_CURSOR, PA_COLLECT_IDS = range(3, 15)  # [package 6] PA_CURSOR: SetCursor; [collects] PA_COLLECT_IDS: CollectIds


def _int(v: Any) -> bool:
    return type(v) is int


def _num(v: Any) -> bool:
    return type(v) in (int, float) and abs(float(v)) < 1e30


def placeable_spec(gd: "GameData", type_name: str) -> int:
    """[C3] The (type, ()) spec index fs_actions.cpp creates a placed tower from, -1 when a placement of the type
    must run on Python: outside the native tower set or a base spec that does not compile (a lifecycle the C++
    engine does not create, ``compile_spec()["life"]["reason"]``, is refused by fs_actions.cpp itself)."""
    from bloonsim.fast.static import SpecUnsupported, ensure_spec

    if type_name not in gd.towers or not tower_type_native(type_name):
        return -1
    try:
        return ensure_spec(gd, data_for(gd), type_name, ())
    except (SpecUnsupported, LookupError, ValueError, TypeError):
        return -1


def _tower_extra(sa: Any, gd: "GameData | None") -> tuple[int, tuple] | None:
    """[C3] (kind, arguments) of a tower action fs_actions.cpp applies, None = Python (kind 0)."""
    from bloonsim.match import actions as A

    a = sa.action
    t = type(a)
    if t is A.PlaceTower:
        # the lobby Monkey Farmer (not a loadout tower): farmer_refusal in fs_actions.cpp
        if gd is None or type(a.tower) is not str or not (_num(a.x) and _num(a.y)):
            return None
        if getattr(a, "rng_state", None) is not None:  # [seeds] a mirror's event-15 seed: Python (spectator only)
            return None
        return PA_PLACE, (a.tower, float(a.x), float(a.y), placeable_spec(gd, a.tower))
    if t is A.UpgradeTower:
        if not (_int(a.tower_id) and _int(a.path)):
            return None
        return PA_UPGRADE, (a.tower_id, a.path, a.rng_state is not None)
    if t is A.SellTower:
        return (PA_SELL, (a.tower_id,)) if _int(a.tower_id) else None
    if t is A.SetTargeting:
        return (PA_TARGETING, (a.tower_id, a.mode)) if _int(a.tower_id) and type(a.mode) is str else None
    if t is A.SetAimPoint:
        return (PA_AIM, (a.tower_id, float(a.x), float(a.y))) if _int(a.tower_id) and _num(a.x) and _num(a.y) else None
    if t is A.UseAbility:
        if not _int(a.tower_id) or (a.slot is not None and not _int(a.slot)):
            return None
        if a.target_tower_id is not None and not _int(a.target_tower_id):
            return None
        return PA_ABILITY, (a.tower_id, a.slot, a.target_tower_id)
    if t is A.TowerCommand:
        if not (_int(a.tower_id) and type(a.command) is str):
            return None
        if a.command == "switch_hand":  # [hand] (tower_id, command[, new hand]): fs_actions.cpp do_command
            args = tuple(getattr(a, "args", ()) or ())
            if args and not _int(args[0]):
                return None
            return PA_COMMAND, (a.tower_id, a.command) + ((int(args[0]),) if args else ())
        return PA_COMMAND, (a.tower_id, a.command)
    if t is A.CollectAt:  # package 5 fs_collectables col_collect_at / col_hover_collect / bank_withdraw
        return (PA_COLLECT, (float(a.x), float(a.y))) if _num(a.x) and _num(a.y) else None
    if t is A.HoverCollect:
        return (PA_HOVER, (float(a.x), float(a.y), bool(a.claim))) if _num(a.x) and _num(a.y) else None
    if t is A.WithdrawBank:
        return (PA_WITHDRAW, (a.tower_id,)) if _int(a.tower_id) else None
    if t is A.CollectIds:  # [collects] fs_collectables col_collect_ids
        return (PA_COLLECT_IDS, (tuple(int(i) for i in a.ids),)) if all(_int(i) for i in a.ids) else None
    if t is A.SetCursor:  # [package 6]
        return (PA_CURSOR, (float(a.x), float(a.y))) if _num(a.x) and _num(a.y) else None
    return None


def _power_action_reason(gd: "GameData", a: Any) -> str | None:
    """[package 8] None when fs_powers.cpp applies ActivatePower ``a`` (a non-Bloon power), else why not."""
    from bloonsim.fast.powers import power_reason

    if not all(v is None or type(v) in (int, float) for v in (a.x, a.y)):
        return "non-numeric position"
    if a.target_tower_id is not None and type(a.target_tower_id) is not int:
        return "non-int target_tower_id"
    return power_reason(gd, a.power)


def pending_pack(sa: Any, gd: "GameData | None" = None) -> tuple:
    from bloonsim.match.actions import ActivatePower, SendBloons

    a = sa.action
    if type(a) is SendBloons:
        tt = getattr(a, "transit_ticks", None)  # [send-split] fs_actions.cpp pending_extra_from kind 1
        return (sa, sa.tick, sa.player, sa.seq, 1, a.bloonset, bool(a.camo), bool(a.regrow), None,
                None if tt is None else (int(tt),))
    if type(a) is ActivatePower:
        kind = 2
        if gd is not None:
            # [pw-bloon] [package 8] fs_match.cpp do_power posts an Opponent Bloon power's bloon_boost message, a Self
            # one runs on the generic branch (fs_powers.cpp); the rest are applied by Python (kind 0 = not native)
            from bloonsim.fast.powers import bloon_power_reason

            pd = gd.powers.get(a.power)
            if pd is not None and pd.category == "Bloon" and bloon_power_reason(gd, a.power) is not None:
                kind = 0
            elif pd is not None and pd.category != "Bloon" and _power_action_reason(gd, a) is not None:
                kind = 0  # [package 8] only the powers fs_powers.cpp ports (bloonsim/fast/powers.py)
        tt = getattr(a, "transit_ticks", None)  # [send-split] fs_actions.cpp pending_extra_from kind 2
        return (sa, sa.tick, sa.player, sa.seq, kind, None, False, False, a.power,
                None if tt is None or kind != 2 else (int(tt),))
    tx = _tower_extra(sa, gd)
    if tx is not None:
        return (sa, sa.tick, sa.player, sa.seq, tx[0], None, False, False, None, tx[1])
    return (sa, sa.tick, sa.player, sa.seq, 0, None, False, False, None, None)


def _config_of(ms: "MatchState") -> Any:
    """``ms.config``, never None: ``snapshot.clone_state`` parks the config of the state it pickles (None) for the
    pickle's duration, and a think thread cloning a shared belief state (the deferred thinks, the speculation forks)
    let another thread pack that state in the gap (e10_match11: 5 'speculate items error ... max_round' and 5
    search_error AttributeError). Wait for the clone to put it back (bounded), then fail as before. The race is
    closed at the source now (``clone_state`` pickles a shallow copy and never touches the original); this guard
    stays as a harmless backstop."""
    cfg = ms.config
    if cfg is not None:
        return cfg
    import threading

    pause = threading.Event()  # never set: wait() is a bounded sleep (1000 x 0.5 ms; no wall-clock read)
    for _ in range(1000):
        if cfg is not None:
            break
        pause.wait(0.0005)
        cfg = ms.config
    if cfg is None:
        raise AttributeError("state_pack: MatchState.config is None (not restored by a concurrent clone)")
    return cfg


def state_pack(ms: "MatchState", gd: "GameData") -> tuple:
    rs = ms.round
    cfg = _config_of(ms)
    return (ms.tick, ms.ids.next_id, ms.action_seq, ms.net_seq, ms.rng.seed,
            [(k, s.state) for k, s in ms.rng.streams.items()],
            (rs.current, [(t.threshold, t.elapsed, t.round, t.reason) for t in rs.timers], int(rs.round_seed),
             int(rs.round_rng.state), rs.host_completed_at, rs.guest_completed_at, rs.round_started_at),
            [_player_pack(p) for p in ms.players], [_side_pack(s, gd) for s in ms.sides],
            [pending_pack(sa, gd) for sa in ms.pending_actions],
            [(m.deliver_at, m.seq, m.sender, m.kind, m.payload, m.posted_tick) for m in ms.network],
            None if ms.result is None else (ms.result.winner, ms.result.reason, ms.result.tick, ms.result.round),
            [(k, sorted(v)) for k, v in ms.reported.items()],
            (cfg.max_round, cfg.max_ticks, float(cfg.unknowns.network_latency_s), int(cfg.unknowns.host_slot),
             tuple(tuple(str(t) for t in lo.towers) for lo in cfg.loadouts),  # [C3] PlaceTower's loadout test
             int(getattr(cfg, "round_complete_transit_ticks", 0) or 0)),  # [rc-transit]
            None)


def to_sim(ms: "MatchState", gd: "GameData", *, check: bool = True) -> Any:
    """A ``Sim`` holding ``ms`` (raises :class:`Unsupported` when the C++ engine cannot simulate it)."""
    if check:
        why = check_supported(ms, gd)
        if why is not None:
            raise Unsupported(why)
    lib = lib_or_raise()
    data = data_for(gd)
    for side in ms.sides:
        ensure_map(gd, data, side.map_name, side.map_side, _config_of(ms).unknowns)
    from bloonsim.fast.static import SpecUnsupported

    try:
        return lib.Sim(data, state_pack(ms, gd))
    except (LookupError, ValueError, TypeError, SpecUnsupported) as e:
        raise Unsupported(FallbackReason("import", f"import: {e}")) from e


# ------------------------------------------------------------------------------------------------------------------
# export (in place)
# ------------------------------------------------------------------------------------------------------------------

def _stats_unpack(packed: list) -> dict:
    out: dict = {}
    for k, kind, v in packed:
        if kind == 0:
            out[k] = v
        elif kind == 1:
            out[k] = dict(v)
        else:
            out[k] = list(v)
    return out


def _wave_unpack(t: tuple) -> Any:
    from bloonsim.engine.spawning import WaveModifier, WaveRuntime

    return WaveRuntime(bloon=t[0], remaining_count=t[1], interval=t[2], timer=t[3], camo=t[4], regrow=t[5], sent=t[6],
                       modifiers=[WaveModifier(modifier_id=a, interval_multiplier=b, remaining=c) for a, b, c in t[7]],
                       bloonset=t[8], sender=t[9], queued_tick=t[10])


def _status_unpack(t: tuple) -> Any:
    from bloonsim.engine.status import StatusInstance

    return StatusInstance(bit=t[0], remaining=t[1], layers_left=t[2], speed_scale=t[3], damage_rate=t[4],
                          dot_timer=t[5], source_tower=t[6], source_player=t[7], params=t[8], permanent=t[9],
                          duration=t[10])


def _bloons_unpack(b: Any, t: tuple) -> None:
    n = t[0]
    b.n = n
    for k, (name, dt) in enumerate(_ARR):
        setattr(b, name, np.frombuffer(t[1 + k], dtype=dt).copy())
    b.statuses = {bid: {st[0]: _status_unpack(st) for st in sts} for bid, sts in t[20]}
    b.hit_ring = dict(t[21])
    b.moab_ancestors = dict(t[22])
    b.overflow = dict(t[23])
    b.last_damage_type = dict(t[24])
    b.engine_flags = dict(t[25])
    b.regrow_history = dict(t[26])
    b.ug_hold = {bid: (h, f) for bid, (h, f) in t[27]}  # [ug-hold]
    b.upgrade_to = {bid: (ti, h) for bid, (ti, h) in t[28]}  # [pw-bloon]


def _side_unpack(side: Any, t: tuple, light: bool = False) -> None:
    from bloonsim.engine.state import SpawnModifierInstance

    if not light:  # light: the bloons are left as they were (``Rollout.light_state``)
        _bloons_unpack(side.bloons, t[3])
    nw, sq, counter, selfq = t[4]
    sp = side.spawner
    sp.natural_waves = [_wave_unpack(w) for w in nw]
    sp.send_queue = [_wave_unpack(w) for w in sq]
    sp.self_queue = [_wave_unpack(w) for w in selfq]  # [pwf]
    sp.spawn_counter = counter
    side.spawn_modifiers = [SpawnModifierInstance(id=m[0], source=m[1], owner_player=m[2], remaining=m[3], affects=m[4],
                                                  speed_multiplier=m[5], interval_multiplier=m[6],
                                                  health_multiplier=m[7], affects_children=m[8], persists=m[9],
                                                  params=m[10]) for m in t[5]]
    r = side.round
    (r.round, r.active, r.natural_alive, r.completed_at, r.spawn_window, r.pattern_round, r.pattern_pos) = t[6]
    side.stats = _stats_unpack(t[7])
    side.towers = {tw.id: tw for tw in (_tower_unpack(x) for x in t[10])}
    side.tasks = {p.id: p for p in (_task_unpack(x) for x in t[11])}
    side.pending_tasks = [_task_unpack(x) for x in t[12]]
    side.homing = {b: p for b, p in t[13]}
    side.mask_mods = tuple(t[14])  # [redeploy]
    # [package 3] the pending RandomFires of one removed tower share one TowerState (engine.towers.remove_tower)
    shared: dict[int, Any] = {}
    for k in list(side.tasks.values()) + side.pending_tasks:
        ut = getattr(k, "user_tower", None) if getattr(k, "kind", None) == "randomfire" else None
        if ut is not None:
            k.user_tower = shared.setdefault(ut.id, ut)


def _tower_unpack(t: tuple) -> Any:
    from bloonsim.engine.towers import TowerState, WeaponPhase, WeaponState

    weapons = [None if w is None else
               WeaponState(slot=w[0], phase=WeaponPhase(w[1]), timer=w[2], target=w[3], aim_angle=w[4], enabled=w[5],
                           ammo=w[6], shots_this_round=w[7], cooldown_override=w[8], sequence_pos=w[9],
                           private=w[10]) for w in t[14]]
    bank = None
    if t[19] is not None:
        from bloonsim.engine.collectables import BankState

        bank = BankState(balance=t[19][0], max_money=t[19][1], interest_multiplier=t[19][2],
                         last_round_end_balance=t[19][3])
    if t[21] is not None:  # [package 6] the flags entry holds a None placeholder: same key position
        t[17]["air"] = _air_unpack(t[21])
    return TowerState(id=t[0], type_name=t[1], x=t[2], y=t[3], upgrade_seq=t[4], kind=t[5], parent_id=t[6],
                      children=t[7], owner=t[8], placed_tick=t[9], total_spent=t[10], targeting=t[11], aim_point=t[12],
                      rng_state=t[13], weapons=weapons, modifiers=[_mod_unpack(m) for m in t[20]],
                      modifiers_dirty=t[15], enabled=t[16], bank=bank, store=None, lifetime_left=t[22][0],
                      round_lifetime_left=t[22][1], flags=t[17])


def _task_unpack(t: tuple) -> Any:
    from bloonsim.engine.projectiles import ProjectileState

    if isinstance(t[0], str) and t[0] in _PW_TASK_KINDS:  # [package 8]
        from bloonsim.fast.powers import task_unpack

        return task_unpack(t)
    if isinstance(t[0], str):
        if t[0] in LIVE_KINDS:
            return _live_unpack(t)  # package 3
        if t[0] == "sacrifice":
            from bloonsim.engine.tasks.special import SacrificeState

            return SacrificeState(id=t[1], owner_tower=t[2], owner_player=t[3], totals=t[4], elapsed=t[5],
                                  kind="sacrifice", alive=t[6], remove_on_round_end=t[7])
        if t[0] == "transfer_game":
            from bloonsim.engine.tasks.special import TransferState

            return TransferState(id=t[1], owner_tower=t[2], owner_player=t[3], bloon=t[4], bloon_side=t[5], pos=t[6],
                                 target=t[7], arrival=t[8], transferred=t[9], alive=t[10], remove_on_round_end=t[11])
        return _modtask_unpack(t) if t[0].startswith("tower_modifier") else _col_task_unpack(t)
    return ProjectileState(id=t[0], owner_tower=t[1], owner_player=t[2], task_ref=(t[3], t[4]), x=t[5], y=t[6],
                           prev_x=t[7], prev_y=t[8], heading=t[9], speed=t[10], kind="projectile", alive=t[11],
                           travelled=t[12], elapsed=t[13], pierce_left=t[14], landed=t[15], target_bloon=t[16],
                           can_hit_camo=t[17], hit_moabs=t[18], modifier_snapshot=tuple(_mod_unpack(m) for m in t[20]),
                           private=t[19])


def _player_unpack(p: Any, t: tuple) -> None:
    from bloonsim.match.state import PowerTrackerState

    (_, _, p.cash, p.income, p.lives, p.income_timer, p.income_multiplier, p.game_time) = t[:8]
    trackers = []
    for i, (name, mx, uses, el) in enumerate(t[8]):
        cur = p.powers[i] if i < len(p.powers) and p.powers[i].power == name else None
        if cur is None:
            cur = PowerTrackerState(power=name, max_uses=mx)
        cur.max_uses, cur.uses, cur.elapsed = mx, uses, el
        trackers.append(cur)
    p.powers = trackers
    (p.global_power_lock, p.send_unlock_reducers, p.game_over, p.synced_opponent_cash,
     p.synced_opponent_income) = t[9:14]
    p.stats = _stats_unpack(t[14])
    p.net_tick_timer = t[15]
    p.synced_opponent_lives = t[16]
    p.cursor = t[17]  # [package 6] SetCursor position (fs_aircraft.cpp apply_cursor)
    p.mirror_lag = [int(x) for x in t[18]] if len(t) > 18 else []  # [send-mirror]
    p.limited = {k: v for k, v in t[19]}  # [limited]


def template_like(ms: "MatchState") -> "MatchState":
    """A fresh MatchState to export a cloned Sim into: the fields no export writes (config, identities of the
    players / sides, the logs as of now, fingerprint) copied from ``ms``; everything else default (overwritten)."""
    return template_from_spec(template_spec(ms))


def template_spec(ms: "MatchState") -> tuple:
    """[C4a] What :func:`template_like` reads from ``ms``, captured now (the logs copied as of now) without building
    the dataclasses; :func:`template_from_spec` builds the template later (``Rollout.clone`` defers it until the
    clone's state is needed)."""
    return (ms.config, tuple((p.index, p.loadout) for p in ms.players),
            tuple((s.index, s.map_name, s.map_side, s.target_exclude_types, s.damage_exclude_types) for s in ms.sides),
            ms.rng.seed, list(ms.action_results), list(ms.events.events), ms.events.keep_all, ms.data_fingerprint)


def template_from_spec(spec: tuple) -> "MatchState":
    from bloonsim.engine.state import SideState
    from bloonsim.match.events import EventLog
    from bloonsim.match.state import MatchState, PlayerState
    from bloonsim.rng import RngStreams

    config, players, sides, seed, results, events, keep_all, fingerprint = spec
    return MatchState(
        config=config,
        players=[PlayerState(index=i, loadout=lo, cash=0.0, income=0.0, lives=0) for i, lo in players],
        sides=[SideState(index=i, map_name=mn, map_side=msd, target_exclude_types=te, damage_exclude_types=de)
               for i, mn, msd, te, de in sides],
        rng=RngStreams(seed=seed), action_results=results,
        events=EventLog(events=events, keep_all=keep_all),
        data_fingerprint=fingerprint)


def export_into(sim: Any, ms: "MatchState", light: bool = False) -> None:
    """Write ``sim`` into ``ms`` in place and append its new events / action results to the logs (the caller then
    calls ``sim.clear_log()`` if the Sim keeps running). ``light``: every field but each side's bloons."""
    from bloonsim.match.actions import ActionResult, RejectReason
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import MatchResult, NetMessage, RoundTimer
    from bloonsim.rng import MinStdRand, Stream

    d = sim.dump(light)
    (tick, next_id, action_seq, net_seq, _seed, streams, rnd, players, sides, pending, net, result, reported, events,
     results) = d
    ms.tick = tick
    ms.ids.next_id = next_id
    ms.action_seq = action_seq
    ms.net_seq = net_seq
    old = ms.rng.streams
    ms.rng.streams = {}
    for k, st in streams:
        s = old.get(k)
        if s is None:
            s = Stream(state=st)
        else:
            s.state = st
        ms.rng.streams[k] = s
    rs = ms.round
    rs.current = rnd[0]
    rs.timers = [RoundTimer(threshold=a, elapsed=b, round=c, reason=r) for a, b, c, r in rnd[1]]
    rs.round_seed = rnd[2]
    rs.round_rng = MinStdRand(state=rnd[3])
    rs.host_completed_at, rs.guest_completed_at, rs.round_started_at = rnd[4], rnd[5], rnd[6]
    for p, t in zip(ms.players, players):
        _player_unpack(p, t)
    for s, t in zip(ms.sides, sides):
        _side_unpack(s, t, light)
    ms.pending_actions = list(pending)
    ms.network = [NetMessage(deliver_at=a, seq=b, sender=c, kind=k, payload=pl, posted_tick=pt)
                  for a, b, c, k, pl, pt in net]
    ms.result = None if result is None else MatchResult(winner=result[0], reason=result[1], tick=result[2],
                                                        round=result[3])
    ms.reported = {k: set(v) for k, v in reported}
    ev = ms.events
    for kind, etick, player, side, data in events:
        ev.append(Event(kind=EventKind(kind), tick=etick, player=player, side=side, data=data))
    for rtick, player, seq, action, accepted, reason, info in results:
        ms.action_results.append(ActionResult(tick=rtick, player=player, seq=seq, action=action, accepted=accepted,
                                              reason=RejectReason(reason) if reason is not None else None, info=info))
