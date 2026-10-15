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
             "regen_unlock_round")
RULE_BOOLS = ("pause_between_rounds", "disable_regen_bloons", "can_send_bloons")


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
    r = gd.rules
    rules: dict[str, Any] = {k: float(getattr(r, k)) for k in RULE_FLOATS}
    rules.update({k: int(getattr(r, k)) for k in RULE_INTS})
    rules.update({k: bool(getattr(r, k)) for k in RULE_BOOLS})
    rules["bloons_forced_camo"] = tuple(str(b) for b in r.bloons_forced_camo)
    sends = [(s.name, s.bloon, int(s.quantity), float(s.interval), float(s.cost), float(s.income_change),
              int(s.unlock_round_file), BLOON_TYPE_FLAGS.get(s.bloon, 0) >= MOAB_CLASS_MIN_FLAG
              if s.bloon in BLOON_TYPE_FLAGS else bool(gd.bloons[s.bloon].is_moab_class))
             for s in gd.sends]
    return {"bloons": _bloons(gd), "rules": rules, "rounds": _rounds(gd), "sends": sends, "powers": _powers(gd)}


def data_for(gd: "GameData") -> Any:
    """The compiled ``_cfull.Data`` of ``gd`` (memoized)."""
    d = _DATA.get(gd)
    if d is None:
        d = lib_or_raise().Data(build_pack(gd))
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
        xs = np.ascontiguousarray(rt.xs, dtype=np.float32)
        ys = np.ascontiguousarray(rt.ys, dtype=np.float32)
        cum = np.ascontiguousarray(rt.cum, dtype=np.float32)
        packs.append((int(node), xs.tobytes(), ys.tobytes(), cum.tobytes(), int(len(cum)),
                      [(float(lo), float(hi)) for lo, hi in rt.underground], bool(rt.underground_left_open),
                      float(rt.length)))
    msd = gd.map(map_name).sides[side]
    pat = [tuple(int(i) for i in row) for row in msd.spawn_pattern] if msd.spawn_pattern else None
    lut = np.ascontiguousarray(route_length_lut(routes), dtype=np.float32)
    data.add_map(map_name, side, packs, [int(n) for n in msd.spawn_nodes], pat, int(msd.bloon_send_path),
                 lut.tobytes())
