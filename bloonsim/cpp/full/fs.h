// bloonsim full-tick C++ engine ("bloonsim._cfull"): shared types.
//
// The whole tick of bloonsim.match.match.Match._step_one, ported bit for bit from the Python reference engine
// (bloonsim/engine, bloonsim/match). The Python engine stays the reference; bloonsim/fast/bridge.py imports a
// MatchState into a Sim (this state) and exports it back, so state_digest() can compare the two engines.
//
// Design (docs/simulator/PERFORMANCE.md section 8):
//  * State = plain C++ structs and vectors mirroring the Python dataclasses field by field, so the export rebuilds
//    exactly the same objects (types, dict insertion orders). Clone = copy constructor (vector copies).
//  * Python dict insertion order is reproduced with per-entry "stamps" (a global insertion counter): a sparse dict
//    keyed by bloon id is a per-row column (absent = stamp 0) exported in stamp order.
//  * Static data (GameData) is compiled once into Data (bloonsim/fast/static.py).
//  * Exactness rules as in ccore.cpp: float32 ops in the reference order, no FMA (-ffp-contract=off), doubles where
//    Python computes in double (Python floats), f32() where Python calls bloonsim.f32.f32.
#pragma once

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <deque>
#include <limits>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "fs_prof.h"     // [C4a] FS_PROFILE timers (no-ops by default)
#include "fs_scratch.h"  // [C4a] reusable per-thread scratch vectors

namespace fs {

using i64 = long long;
using u64 = unsigned long long;
using u8 = unsigned char;
using u32 = unsigned int;

// ------------------------------------------------------------------------------------------------------------
// numeric helpers (Python / numpy semantics)
// ------------------------------------------------------------------------------------------------------------

// bloonsim.f32.f32: round a Python float (double) to float32, returned as a double
// [C4a] a plain conversion: IEEE binary32 rounding (round to nearest even) on arm64 / x86-64 SSE, which have no
// excess precision; the compiler may not drop a double -> float -> double round trip (it changes the value), and
// -ffp-contract=off keeps it out of fused operations. (Was a volatile store / load, the same value, slower.)
inline double f32(double x) { return (double)(float)x; }
inline float F(double x) { return (float)x; }
#if defined(__FLT_EVAL_METHOD__) && __FLT_EVAL_METHOD__ != 0
#error "f32 / F need FLT_EVAL_METHOD 0 (no excess precision)"
#endif
// ClosestPointOnLine(a, b, p, clamp = true) @0x10085346c (engine.paths.closest_point_on_line): u = (b - a) / |b - a|
// ((1, 1) when the length is 0), proj = (p - a).u; proj < 0 -> a, proj <= |b - a| -> a + u * proj, else b
inline void closest_point_on_line(float ax, float ay, float bx, float by, float px, float py, float* cx, float* cy) {
    float dx = bx - ax, dy = by - ay;
    float ln = std::sqrt(dx * dx + dy * dy);
    float ux = ln == 0.0f ? dx : dx / ln, uy = ln == 0.0f ? dy : dy / ln;
    float proj = (px - ax) * ux + (py - ay) * uy;
    if (proj < 0.0f) { *cx = ax; *cy = ay; return; }
    if (proj <= ln) { *cx = ax + ux * proj; *cy = ay + uy * proj; return; }
    *cx = bx; *cy = by;
}
constexpr float DT_F = 0.016666668f;  // constants.DT
const double DT = (double)DT_F;

// Python float % (sign of the divisor)
inline double py_mod(double a, double b) {
    double m = std::fmod(a, b);
    if (m != 0.0) {
        if ((b < 0) != (m < 0)) m += b;
    } else {
        m = std::copysign(0.0, b);
    }
    return m;
}
// Python int(x) for a float (truncation toward 0)
inline i64 py_int(double x) { return (i64)std::trunc(x); }

// numpy sort order helpers
inline bool lt_nan_last(float a, float b) {
    if (std::isnan(a)) return false;
    if (std::isnan(b)) return true;
    return a < b;
}
inline bool eq_nan(float a, float b) { return a == b || (std::isnan(a) && std::isnan(b)); }
inline float np_max(float a, float b) {
    if (std::isnan(a) || std::isnan(b)) return std::numeric_limits<float>::quiet_NaN();
    return a >= b ? a : b;
}
inline float np_min(float a, float b) {
    if (std::isnan(a) || std::isnan(b)) return std::numeric_limits<float>::quiet_NaN();
    return a <= b ? a : b;
}

// MINSTD / Lehmer (bloonsim.rng)
constexpr i64 MINSTD_M = 2147483647LL;
inline i64 minstd_next(i64 x) { return (i64)(((unsigned __int128)(u64)x * 48271u) % (u64)MINSTD_M); }
inline i64 lehmer_next(i64 x) { return (i64)(((unsigned __int128)(u64)x * 16807u) % (u64)MINSTD_M); }
inline i64 minstd_seeded(i64 seed) {  // MinStdRand.seeded (Python % is non-negative for a positive modulus)
    i64 s = seed % MINSTD_M;
    if (s < 0) s += MINSTD_M;
    return s != 0 ? s : 1;
}

// ------------------------------------------------------------------------------------------------------------
// interned strings (bloon names, bloonsets, dict keys, ...)
// ------------------------------------------------------------------------------------------------------------

int intern(const std::string& s);
int intern(PyObject* str);  // a Python str
const std::string& str_of(int id);
PyObject* pystr(int id);  // borrowed reference to the interned Python str
inline bool g_empty_str(int id) { return str_of(id).empty(); }

// ------------------------------------------------------------------------------------------------------------
// dynamic values: event payloads, net message payloads, stats, generic params
// ------------------------------------------------------------------------------------------------------------

struct KV;
struct Val {
    // OBJ: an immutable Python object (owned reference). LIST / TUPLE / DICT: deep-copied containers (mutable
    // state such as TowerState.flags, ProjectileState.private); a DICT has str keys (interned) in insertion order.
    enum T : u8 { NONE, BOOL, INT, FLT, STR, OBJ, LIST, TUPLE, DICT } t = NONE;
    bool b = false;
    i64 i = 0;
    double f = 0.0;
    int s = -1;
    PyObject* o = nullptr;
    std::vector<Val> l;
    std::vector<KV> d;
    Val() = default;
    Val(const Val& v);
    Val(Val&& v) noexcept;
    Val& operator=(const Val& v);
    Val& operator=(Val&& v) noexcept;
    ~Val() { Py_XDECREF(o); }
    static Val none() { return Val(); }
    static Val bo(bool x) { Val v; v.t = BOOL; v.b = x; return v; }
    static Val in(i64 x) { Val v; v.t = INT; v.i = x; return v; }
    static Val fl(double x) { Val v; v.t = FLT; v.f = x; return v; }
    static Val st(int x) { Val v; v.t = STR; v.s = x; return v; }
    static Val ob(PyObject* x) { Val v; v.t = OBJ; Py_XINCREF(x); v.o = x; return v; }
    static Val opt_int(bool has, i64 x) { return has ? in(x) : none(); }
    static Val opt_fl(bool has, double x) { return has ? fl(x) : none(); }
    static Val list(std::vector<Val> xs) { Val v; v.t = LIST; v.l = std::move(xs); return v; }
    static Val tuple(std::vector<Val> xs) { Val v; v.t = TUPLE; v.l = std::move(xs); return v; }
    static Val dict(std::vector<KV> xs);
    static Val int_tuple(const std::vector<i64>& xs) {
        Val v; v.t = TUPLE;
        for (i64 x : xs) v.l.push_back(in(x));
        return v;
    }
    bool is_none() const { return t == NONE; }
    bool truthy() const;  // Python bool(v)
};
struct KV {
    int k;
    Val v;
};
using Dict = std::vector<KV>;  // insertion-ordered (Python dict)

inline Val::Val(const Val& v) : t(v.t), b(v.b), i(v.i), f(v.f), s(v.s), o(v.o), l(v.l), d(v.d) { Py_XINCREF(o); }
inline Val::Val(Val&& v) noexcept
    : t(v.t), b(v.b), i(v.i), f(v.f), s(v.s), o(v.o), l(std::move(v.l)), d(std::move(v.d)) { v.o = nullptr; v.t = NONE; }
inline Val& Val::operator=(const Val& v) {
    if (this != &v) {
        Py_XINCREF(v.o);
        Py_XDECREF(o);
        t = v.t; b = v.b; i = v.i; f = v.f; s = v.s; o = v.o; l = v.l; d = v.d;
    }
    return *this;
}
inline Val& Val::operator=(Val&& v) noexcept {
    if (this != &v) {
        Py_XDECREF(o);
        t = v.t; b = v.b; i = v.i; f = v.f; s = v.s; o = v.o; l = std::move(v.l); d = std::move(v.d);
        v.o = nullptr; v.t = NONE;
    }
    return *this;
}
inline Val Val::dict(std::vector<KV> xs) { Val v; v.t = DICT; v.d = std::move(xs); return v; }
inline bool Val::truthy() const {
    switch (t) {
        case NONE: return false;
        case BOOL: return b;
        case INT: return i != 0;
        case FLT: return f != 0.0;
        case STR: return s >= 0 && !g_empty_str(s);
        case OBJ: { int r = PyObject_IsTrue(o); return r > 0; }
        case LIST: case TUPLE: return !l.empty();
        case DICT: return !d.empty();
    }
    return false;
}

inline const Val* dget(const Dict& d, int k) {
    for (auto& kv : d)
        if (kv.k == k) return &kv.v;
    return nullptr;
}
inline void dset(Dict& d, int k, const Val& v) {  // d[k] = v (keeps the position of an existing key)
    for (auto& kv : d)
        if (kv.k == k) { kv.v = v; return; }
    d.push_back(KV{k, v});
}

PyObject* val_to_py(const Val& v);              // new reference
bool val_from_py(PyObject* o, Val* out);         // ints / floats / bools / str / None, else OBJ
bool val_from_py_deep(PyObject* o, Val* out);    // + lists / tuples / str-keyed dicts as LIST / TUPLE / DICT
bool val_eq(const Val& a, const Val& b);         // Python == for the scalar / container kinds (OBJ: identity or ==)
inline Val* dget_mut(Dict& d, int k) {
    for (auto& kv : d)
        if (kv.k == k) return &kv.v;
    return nullptr;
}
// [C4a] d[k] = float / bool: an existing value of the same kind is overwritten in place (no temporary Val)
inline void dset_fl(Dict& d, int k, double x) {
    for (auto& kv : d)
        if (kv.k == k) {
            if (kv.v.t == Val::FLT) kv.v.f = x;
            else kv.v = Val::fl(x);
            return;
        }
    d.push_back(KV{k, Val::fl(x)});
}
inline void dset_bo(Dict& d, int k, bool x) {
    for (auto& kv : d)
        if (kv.k == k) {
            if (kv.v.t == Val::BOOL) kv.v.b = x;
            else kv.v = Val::bo(x);
            return;
        }
    d.push_back(KV{k, Val::bo(x)});
}
inline bool dpop(Dict& d, int k) {  // d.pop(k, None); True when it was present
    for (size_t j = 0; j < d.size(); j++)
        if (d[j].k == k) { d.erase(d.begin() + (long)j); return true; }
    return false;
}
PyObject* dict_to_py(const Dict& d);             // new reference
bool dict_from_py(PyObject* o, Dict* out);

}  // namespace fs
#include "fs_modifiers.h"  // package 4: modifier stack state (ModList, ModTask, ...)
namespace fs {

// ------------------------------------------------------------------------------------------------------------
// static data (GameData), compiled by bloonsim/fast/static.py
// ------------------------------------------------------------------------------------------------------------

struct Route {
    std::vector<float> xs, ys, cum;  // xs/ys: world points (engine.paths RuntimeRoute.c_arrays)
    std::vector<std::pair<float, float>> ug;
    bool ug_left_open = false;
    std::vector<std::pair<float, float>> gaps, ug_raw;  // [ug-hold] RuntimeRoute.gaps / underground_raw, (lo, hi]
    float length = 0.0f;
    float ox = 0.0f, oy = 0.0f;  // field origin: route_point returns world - origin (side-local)
    // [C4a] segment search start per ROUTE_BUCKET_W of distance: bucket[b] = the segment index of distance b * w
    // (a lower bound of the searched index, then a forward walk); empty when cum is not sorted / finite
    std::vector<int> bucket;
    void build_bucket();
    std::vector<float> lxs, lys;  // [package 3] the side-local points (RuntimeRoute.xs / ys: RandomFire path search)
};
constexpr float ROUTE_BUCKET_W = 4.0f;

struct MapSide {
    int map_name = -1, side_name = -1;
    std::vector<i64> node_to_route;  // start node -> index in routes (-1 none)
    std::vector<Route> routes;
    std::vector<i64> route_nodes;    // routes' start nodes, ascending
    std::vector<i64> spawn_nodes;
    std::vector<std::vector<i64>> spawn_pattern;  // empty = none
    i64 send_node = 0;
    std::vector<float> lut;  // route_length_lut: start node -> length (NaN = no route)
    std::vector<float> lens;  // engine.targeting.route_lengths: start node -> length (0 = no route)
    // [B-147] powers_track.shield_points (side-local, computed in Python by static.ensure_map): CreateAtPathPoint
    std::vector<std::pair<double, double>> shield;
    const Route* route(i64 node) const {
        if (node < 0 || node >= (i64)node_to_route.size() || node_to_route[node] < 0) return nullptr;
        return &routes[node_to_route[node]];
    }
};

struct SpriteScene {  // a sprite scene's bounds after the double Scale (engine.bloons.sprite_bounds)
    int name = -1;
    bool known = false;
    double b[4] = {0, 0, 0, 0};
};

struct BloonType {
    int name = -1;
    i64 rbe = 0, flag = 0;
    bool is_moab = false;
    std::vector<int> children;
    bool can_ug = true, camo_immune = false, regen_immune = false;
    double base_speed = 0, speed_mult = 1, initial_health = 0;
    bool has_health_mod = false;
    double health_mod = 1.0;
    float radius = 0, hit_addon = 0;
    i64 immunity = 0;
    bool is_lead = false;
    u64 status_immunity_bits = 0;
    std::vector<int> status_immunity_names;  // interned names (for names without a status bit)
    i64 children_rbe = 0;
    // sprite scene (child spacing, ray radius)
    bool has_sprite_file = false;
    SpriteScene sprite_file;
    std::vector<std::pair<double, SpriteScene>> levels;  // SpriteFilesAtDamageLevels (threshold, scene)
};

struct WaveTemplate {  // natural_wave_runtime of a file round's wave (computed in Python)
    int bloon = -1;  // interned name
    i64 count = 0;
    double interval = 0, timer = 0;
    bool camo = false, regrow = false;
};
struct RoundTemplate {
    bool generated = false;
    double spawn_window = 0;
    std::vector<WaveTemplate> waves;
};

struct SendDef {
    int name = -1;
    int bloon = -1;  // interned bloon name
    i64 quantity = 0;
    double interval = 0, cost = 0, income_change = 0;
    i64 unlock_round_file = 0;
    bool moab = false;
};

struct PowerDef {
    int name = -1;
    int category = -1;  // interned "Tower" / "Bloon" / "Track"
    i64 count = 0;
    double max_cooldown = 0, min_cooldown = 0;
    int placement_mode = -1, targeting_side = -1;
    // Bloon Boost: the ApplyBloonSpawnModifier task of the power weapon
    bool has_spawn_mod = false;
    double sm_duration = 0, sm_speed = 1, sm_interval = 1, sm_health = 1;
    bool sm_affects_children = true;
    i64 sm_persists = -1, sm_affects = 4;
    Dict sm_params;
};

struct Rules {
    double start_cash = 0, give_cash_amount = 0, give_cash_timer = 6, give_cash_amount_modifier = 1;
    double min_give_cash_amount = 0, max_give_cash_amount = -1;
    double bloon_spawn_income_mul = 1, monkey_town_income_multiplier = 0.2;
    double initial_round_delay = 6;
    bool pause_between_rounds = true;
    i64 target_round = 43;
    double bloon_spawn_time_mul = 1, bloon_spawn_gap_mul = 1;
    double speed_modifier = 0;
    i64 difficulty_bloon_speed_round = 31;
    double difficulty_bloon_speed_increase_per_round = 0.2;
    i64 difficulty_moab_health_round = 31;
    double difficulty_moab_health_increase_per_round = 0.4;
    i64 difficulty_moab_full_strength_round = 30;
    std::vector<int> bloons_forced_camo;
    bool disable_regen_bloons = false;
    bool can_send_bloons = true;
    bool bloon_spawn_send_to_self = false;  // [pwf] Modes/PlayWithFire.mode
    i64 bloon_unlock_round_offset = 2;
    double bloon_unlock_round_multiplier = 1;
    i64 camo_unlock_round = 12, regen_unlock_round = 8;
    double camo_cost_mod = 2.2, regen_cost_mod = 1.8;
    double power_energy_cost = 0, power_global_cooldown = 0;
    // [sim-lives-native] economy.give_lives (HealthLimit) and collectables.collected_lives (UseSingleLife: gain 0)
    i64 health_limit = 150;
    bool use_single_life = false;
};

#include "fs_collectables.h"  // wave 2 package 5: collectables / bank / RandomFire state structs
#include "fs_aircraft.h"      // wave 2 package 6: aircraft flight state (AirSpec, AirSt)
#include "fs_subtowers.h"     // wave 2 package 7: sub-towers / lifetimes / abilities (SubNode, SubSt)

// ---- stage 2: towers, weapons, task trees (compiled per resolved tower by bloonsim/fast/static.py) ----

#include "fs_actions.h"  // [C3] native tower actions: tower table, masks, TowerLife
#include "fs_powers.h"   // wave 2 package 8: compiled powers (PowSpec)

// A TargetingFilter (engine.targeting.filter_accepts): Include/Exclude by BloonType and StatusEffect
struct Filter {
    bool active = false;
    bool has_inc_type = false, has_exc_type = false, has_inc_st = false, has_exc_st = false;
    std::vector<u8> inc_type, exc_type;  // per type_idx
    u64 inc_bits = 0, exc_bits = 0;
    bool inc_camo = false, inc_regen = false, exc_camo = false, exc_regen = false;
};

#include "fs_status.h"  // status state types (StatusInst, StatusSpec, GoneTower): fs_status.cpp
#include "fs_move.h"    // package 2: non-Forward movements (MoveSpec, MvState): fs_projectiles.cpp
struct TaskNode;
#include "fs_tasks.h"  // package 3: TaskType3 / TaskKind3 codes, NodeExt3, LiveTask

enum TaskType : int { TT_COSMETIC = 0, TT_PROJECTILE, TT_DAMAGE, TT_MULTIFIRE, TT_AOE, TT_NOOP_STATUS, TT_STATUS,
                      TT_TOWER_MODIFIER = 40 /* fs_modifiers.cpp */ };
// movement codes (bloonsim/fast/static.py MV_*; the registry in fs_projectiles.cpp move)
enum MoveType : int { MV_NONE = 0, MV_FORWARD, MV_TARGET, MV_GOTO, MV_CURVE, MV_ROTATE, MV_RTS };
enum Collision : int { COLL_ONCE = 1, COLL_CONTINUAL = 2, COLL_NONE = 4 };

struct TaskNode {
    int type = TT_COSMETIC;
    int type_name = -1;  // interned TaskSpec.type
    std::vector<TaskNode> children;
    std::vector<int> disabled;  // DisabledTasks
    std::shared_ptr<const StatusSpec> status;  // TT_STATUS (fs_status.cpp do_status_task)
    // [package 8] the TaskSpec of a power weapon's node (static.py "obj"): the embedded spec of a live task fired
    // without a task reference (engine.tasks.core: spec=None if tctx.ref else task)
    Val obj;
    // Projectile
    i64 num_persists = 1;
    bool force_persists = false;
    double radius = 0.0;  // f32: Radius, or the default radius of the graphic (computed in Python)
    int collision = COLL_ONCE;
    std::vector<int> on_hit, on_term;
    Val on_hit_v, on_term_v, dmg_type_v, dmg_types_v, ignore_status_v, filter_v;  // private-dict values
    std::vector<int> dmg_types;  // interned damage type names of the collision Damage tasks
    bool only_target = false;
    Filter ignore;  // IgnoreStatusEffect as an "Include StatusEffect" test (camo / regen / bits)
    bool has_ignore = false;
    Filter filter;  // TargetingFilter (projectile / weapon)
    bool has_lifetime = false;
    double lifetime = 0.0;      // f32(LimitedDuration)
    double lifetime_raw = 0.0;  // float(LimitedDuration) (the base of Mod.ProjectileLifetime)
    bool terminate_on_zero = true, remove_on_round_end = false, grows_on_round_end = false;
    i64 amount_to_grow = 0, max_growth = 0;
    bool term_tasks_only_at_zero = false, terminate_on_tower_removed = false, only_past_cutoff = false;
    bool has_spread = false;
    double spread = 0.0;
    bool random_orientation = false;
    int move = MV_NONE;
    Val move_type_v;  // mv["type"] (str or None)
    double speed = 0.0;  // f32(Movement.Speed)
    bool has_direction = false;
    double dir0 = 0.0, dir1 = 0.0;
    bool has_cutoff = false;
    double cutoff_raw = 0.0;  // float(CutOffDistance)
    bool terminate_on_cutoff_end = true, keep_on_screen = false, has_speed_decay = false;
    double speed_decay = 0.0;
    // package 2 (fs_projectiles.cpp): non-Forward movement parameters; Harpoon (CHarpoon) and RBEProjectile
    // (CRBELimitedProjectile: MaxRBE, MinRequiredPathTraversal, its own TargetingFilter)
    std::shared_ptr<const MoveSpec> mvs;
    bool harpoon = false, rbe = false;
    i64 rbe_max = 0;
    double rbe_min_trav = 0.0;
    Filter rbe_filter;
    Val rbe_filter_v;
    // Damage
    i64 amount = 0;
    int damage_type = -1;  // interned (may be "")
    bool inform_from_parent = false;  // InformDamageFromParentTask (RBEProjectile's min(rbe, remaining))
    // MultiFire
    i64 fire_count = 1;
    double angle_increment = 0.0, initial_offset = 0.0;
    bool aim_at_target = true, aim_offsets = false, acquire = false, mark_id = false;
    std::vector<std::pair<double, double>> offsets;
    // [tv2-bucc] per offset: (f32(atan2(f32 y, f32 x)), f32(sqrtf(x*x + y*y))) of engine.tasks.core._offset_vec
    std::vector<std::pair<double, double>> offsets_al;
    // AreaOfEffect
    double range = 0.0;
    bool use_range_modifier = false, can_hit_lead = true, sort = false;
    i64 max_targets = -1;
    NodeExt3 x;  // package 3 task types (fs_tasks.h)
    // TowerModifier (fs_modifiers.cpp)
    std::shared_ptr<const ModNodeSpec> mod;
    // Collectable / RandomFire / IncomeChange / CollectCollectables (fs_collectables.h)
    ColNode col;
    SubNode sub;  // package 7: CreateTower / RandomFire placement search (fs_subtowers.h)
    std::shared_ptr<const AirLaunch> launch;  // package 6+: LaunchAircraft (fs_aircraft.h)
    std::shared_ptr<const PwNode> pwn;  // package 8 power task nodes (fs_powers.h)
};

struct WeaponSpec {
    Val ref;  // ("tower", type, seq, slot): the task reference of live tasks
    bool noref = false;  // [package 8] ref == (): a power weapon fired without a task reference
    double base_cooldown = 0, base_fire_delay = 0, target_range = 0;  // f32, computed in Python
    bool has_cooldown_time = false;  // [D] f32(CooldownTime) (abilities.ability_cooldown's base; fs_obs.cpp)
    double cooldown_time = 0;
    bool requires_target = true;  // RequiresTargetToFire is not False
    bool can_fire_no_target_round = false;
    bool has_max_shots = false;
    i64 max_shots = 0;
    bool manually_fired = false, starts_on_cooldown = false;
    int self_target_mode = -1;  // interned, -1 = absent / empty
    bool has_self_camo = false, self_camo = false;
    Filter filter;
    double targeting_arc = 0.0;
    bool can_spot = false;
    bool disable_slot_out_of_ammo = false;  // DisableSlotWhenOutOfAmmo (+0x198)
    bool has_total_ammo = false;
    i64 total_ammo = 0, start_ammo = 0;
    bool allow_firing_only_on_round_start = false, spread_cooldown = true, reload_on_round_start = false;
    i64 max_shots_or_1 = 1;  // int(MaxShots or 1)
    std::vector<int> disabled_on_modes;  // interned target modes
    std::vector<int> disabled_tasks;
    bool fires_on_round_end = false;
    i64 rounds_between_shots = 0;
    bool can_target_underground = false;
    bool show_range = true;
    // [tv-super] TargetsIndependently (+0x12c); the weapon sprite's FirePosition (engine.weapons.weapon_fire_position)
    // as (a0, r): angle wrapped to [0, 2pi) and length, float32; sprite_draw: weapon_sprite_draw runs (DefaultSprite,
    // weapon RotatesToTarget, a FirePosition)
    bool targets_independently = false;
    bool has_wfp = false;
    double wfp_a0 = 0.0, wfp_r = 0.0;
    bool sprite_draw = false;
    // [package 2] UseBloonStore (CBloonStore, Bloonchipper): BloonStoreCap, else UnknownsConfig.bloon_store_default_cap
    bool use_store = false;
    i64 store_cap = 10;
    bool forward_firing = false;  // [RE-AIR] ForwardFiring (+0xf4): fire along the tower rotation (package 6)
    BankParams bank;  // MaxMoney / InterestMultiplier (fs_collectables.h)
    std::vector<TaskNode> tasks;
};

struct TowerSpec {
    int type_name = -1;
    bool can_target_camo = false, target_is_weapon_origin = false;
    bool fires_in_sequence = false;
    std::vector<std::vector<i64>> firing_sequence;
    bool can_spot_for_towers = true;
    bool use_default_range_circle = false;
    double default_range_size = 0.0;
    // [verify1] the tower sprite's FirePosition (engine.weapons.launch_position) as (a0, r), float32
    bool has_fire_pos = false;
    double fp_a0 = 0.0, fp_r = 0.0;
    double fp_a0_left = 0.0;  // [hand-launch] a0 of the mirrored FirePosition (-x, y) of a left-handed tower
    double placement_radius = 0.0;  // [status] float(tower_field PlacementRadius or 0.0): Vac pull, GoneTower
    AirSpec air;  // package 6: an aircraft spec's flight fields (fs_aircraft.h)
    std::vector<std::unique_ptr<WeaponSpec>> weapons;  // by slot (nullptr = empty)
    TowerLife life;  // [C3] fs_actions.cpp
    std::shared_ptr<const PowSpec> pw;  // package 8: a compiled power weapon's spec (fs_powers.h; null for towers)
    const WeaponSpec* weapon(i64 slot) const {
        return slot >= 0 && slot < (i64)weapons.size() ? weapons[slot].get() : nullptr;
    }
};

struct Data {
    std::vector<BloonType> bloons;  // by type_idx
    std::unordered_map<int, int> bloon_index;  // interned name -> type_idx
    int zomg_idx = -1, ceramic_idx = -1, red_idx = -1;
    std::vector<RoundTemplate> rounds;
    std::vector<SendDef> sends;
    std::unordered_map<int, int> send_index;
    std::vector<PowerDef> powers;
    std::unordered_map<int, int> power_index;
    Rules rules;
    std::vector<std::unique_ptr<MapSide>> maps;
    const MapSide* map(int map_name, int side_name) const {
        for (auto& m : maps)
            if (m->map_name == map_name && m->side_name == side_name) return m.get();
        return nullptr;
    }
    // stage 2: tower specs (keyed by bloonsim/fast/static.py), damage type flags, status bits by name
    std::vector<std::unique_ptr<TowerSpec>> specs;
    std::unordered_map<std::string, int> spec_index;
    std::unordered_map<int, i64> damage_flags;  // interned damage type -> DAMAGE_TYPE_FLAGS bit (absent = 0)
    i64 juggernaut_flag = 0;
    std::unordered_map<int, u64> status_bits;  // interned status name -> STATUS_FLAGS bit
    // UnknownsConfig.monkey_town_upgrade
    int mt_type = -1;
    i64 mt_path = 0, mt_tier = 3;
    ActData act;  // [C3] native tower actions (fs_actions.cpp)
    i64 damage_flag(int type_name) const {
        auto it = damage_flags.find(type_name);
        return it == damage_flags.end() ? 0 : it->second;
    }
    // memo of speed tables per round
    mutable std::unordered_map<i64, std::vector<float>> speed_by_round;
    const std::vector<float>& speed_table(i64 round) const;
    int type_of(int name) const {
        auto it = bloon_index.find(name);
        return it == bloon_index.end() ? -1 : it->second;
    }
};

// ------------------------------------------------------------------------------------------------------------
// state
// ------------------------------------------------------------------------------------------------------------

// A sparse dict keyed by bloon id, stored per row: stamp 0 = absent; export order = ascending stamp.
template <class T>
struct Sparse {
    std::vector<u64> st;
    std::vector<T> v;
    bool any = false;  // some row may be present (fast skip)
    bool has(i64 r) const { return st[r] != 0; }
};

// [ug-hold] BloonTable.ug_hold: the link-gap move flag a child took from its parent, kept until its first move
struct UgHold {
    u8 gap = 0;
};

// [pw-bloon] BloonTable.upgrade_to: a spawn-modifier rank-up not done yet (CBloon +0x288): the new type and health
struct UpgradeTo {
    i64 ti = 0;
    float health = 0.0f;
};

struct Bloons {
    i64 n = 0;
    std::vector<i64> id;
    std::vector<u8> alive, popped;
    std::vector<i64> type_idx, spawned_type_idx;
    std::vector<float> health, max_health;
    std::vector<i64> route;
    std::vector<float> distance, x, y;
    std::vector<u8> camo, regrow;
    std::vector<float> regrow_timer;
    std::vector<u8> sent, natural, underground;
    std::vector<i64> spawn_round;
    std::vector<u8> freeplay;
    // sparse dicts keyed by bloon id
    Sparse<std::vector<StatusInst>> statuses;  // {bit: StatusInstance} in insertion order
    Sparse<std::vector<i64>> hit_ring;
    Sparse<std::vector<i64>> moab_ancestors;
    Sparse<double> overflow;
    Sparse<int> last_damage_type;  // interned damage type name ("" allowed)
    Sparse<i64> engine_flags;
    Sparse<std::vector<i64>> regrow_history;  // tuple
    Sparse<UgHold> ug_hold;  // [ug-hold] the inherited gap flag
    Sparse<UpgradeTo> upgrade_to;  // [pw-bloon]
    std::vector<GoneTower> gone;  // removed towers still referenced by statuses (StatusInst::gone), fs_status.cpp
    // [C9-1] lazy compaction (fs_bloons.cpp purge_dead): a purged row is a dead row the reference's BloonTable.compact
    // has already dropped; it stays in the columns (alive 0, no sparse entries) until the real compaction runs
    // (n_purged above a threshold). Every reader that stands for the reference's table skips it: row_of, the grid
    // build, the export, the observation, the counts. Per row, n entries; all 0 after an import or a compaction
    std::vector<u8> purged;
    i64 n_purged = 0;
    // [C10-2] the live-row list: the ascending indices of the rows that are not purged (live.size() == n - n_purged).
    // Appended by every row append (fill_row), stable-filtered by purge_dead, rebuilt by compact and the import; every
    // per-row pass of the BLOONS phase and the grid build walks it instead of [0, n). Internal (not exported); a clone
    // copies it
    std::vector<i64> live;
    // [C10-3] the row space's identity: a fresh value whenever the row indices change (compact, the import), so the
    // grid's incremental build knows that its previous order still names the same rows (rows are only appended between)
    u64 row_epoch = 0;
    static u64 new_row_epoch() {
        static std::atomic<u64> c{0};
        return c.fetch_add(1, std::memory_order_relaxed) + 1;
    }

    void resize(i64 m);
    i64 row_of(i64 bid) const {  // ids ascending. [C4b] branchless lower bound (the same row)
        if (n <= 0) return -1;
        const i64* const p0 = id.data();
        const i64* base = p0;
        size_t len = (size_t)n;
        while (len > 1) {
            const size_t half = len >> 1;
            base = base[half] < bid ? base + half : base;
            len -= half;
        }
        const i64 r = (base - p0) + (*base < bid ? 1 : 0);
        return (r < n && p0[r] == bid && !purged[(size_t)r]) ? r : -1;  // [C9-1] a purged id is not in the table
    }
    i64 live_rows() const { return n - n_purged; }  // [C9-1] len(BloonTable): the rows the reference holds
};

struct WaveModifier {
    i64 modifier_id = 0;
    double interval_multiplier = 1.0;
    double remaining = 0.0;
};
struct WaveRuntime {
    int bloon = -1;
    i64 remaining_count = 0;
    double interval = 0, timer = 0;
    bool camo = false, regrow = false, sent = false;
    std::vector<WaveModifier> modifiers;
    int bloonset = -1;  // interned ("" for natural)
    bool has_sender = false;
    i64 sender = 0;
    i64 queued_tick = -1;
};
struct Spawner {
    std::vector<WaveRuntime> natural_waves;
    std::vector<WaveRuntime> send_queue;
    std::vector<WaveRuntime> self_queue;  // [pwf] the owner's own sends under BloonSpawnSendToSelf (queue 1)
    i64 spawn_counter = 0;
};

struct SpawnModifier {
    i64 id = 0;
    int source = -1;
    i64 owner_player = 0;
    double remaining = 0;
    i64 affects = 4;
    double speed_multiplier = 1, interval_multiplier = 1, health_multiplier = 1;
    bool affects_children = true;
    i64 persists = -1;
    Dict params;
    // [package 8] what engine.tasks.powers_bloon.apply_at_spawn reads from params (fs_powers.cpp, built on first use)
    std::shared_ptr<const SmCache> cache;
};

struct RoundSlot {
    i64 round = 0;
    bool active = false;
    i64 natural_alive = 0;
    bool has_completed_at = false;
    double completed_at = 0;
    double spawn_window = 0;
    i64 pattern_round = 0, pattern_pos = 0;
};

// one stats dict entry: a number (int or float), a {int: number} dict, or a list of ints
struct Stat {
    int key = -1;
    enum K : u8 { NUM, MAP, LIST } kind = NUM;
    Val v;
    std::vector<std::pair<i64, Val>> map;
    std::vector<i64> list;
};
struct Stats {
    std::vector<Stat> e;
    Stat* find(int key) {
        for (auto& s : e)
            if (s.key == key) return &s;
        return nullptr;
    }
    void bump_int(int key, i64 amount);      // stats[key] = stats.get(key, 0) + amount
    void bump_float(int key, double amount);
    void map_add(int key, i64 sub, const Val& amount);  // d = setdefault(key, {}); d[sub] = d.get(sub, 0) + amount
};

// [C9-2] a weapon slot's range window (fs_targeting.cpp win_build): a tower does not move, so the cells a First / Last
// scan from (x, y) with range r visits, and which of them lie wholly inside the range, depend only on (x, y, r, the
// field origin) and the bloon table's static hit-addon bounds. Per grid column cx, keep[cx] / in[cx] hold a run of
// cell rows as (lo << 4) | hi (empty when lo > hi): keep = the cells that survive the circle pruning, in = the cells
// every point of which is in range by a proven margin (never a border cell). Inline: a clone copies it with the
// weapon, no allocation. Not state, not exported; the import starts it empty (its bounds are the sim's Data's)
struct WinCache {
    double x = 0, y = 0, r = 0;
    float gox = 0, goy = 0;
    bool valid = false;
    bool prune = false;  // keep[] applies (else every window cell is walked, as without pruning)
    uint8_t wx0 = 0, wx1 = 0, wy0 = 0, wy1 = 0;
    uint8_t keep[24] = {}, in[24] = {};  // GRID_COLS columns of GRID_ROWS (16) rows (fs_decl.h; static_assert there)
};

// engine.towers.WeaponState
enum WeaponPhase : int { WP_WINDUP = 0, WP_COOLDOWN = 1, WP_IDLE = 2 };
struct WeaponSt {
    bool present = false;  // None in TowerState.weapons
    i64 slot = 0;
    int phase = WP_IDLE;
    double timer = 0.0;
    bool has_target = false;
    i64 target = 0;
    // WeaponState.aim_angle: read through aim(), written through set_aim(). [C4a] set_aim_to keeps the heading from
    // (x0, y0) to (x1, y1) unevaluated (weapons.process_weapon re-aims every tick; Fire and the export read it), the
    // same atan2 when it is read
    double aim_v = 0.0;
    bool aim_lazy = false;
    double aim_x0 = 0, aim_y0 = 0, aim_x1 = 0, aim_y1 = 0;
    double aim() const { return aim_lazy ? std::atan2(aim_x1 - aim_x0, -(aim_y1 - aim_y0)) : aim_v; }
    void set_aim(double a) {
        aim_v = a;
        aim_lazy = false;
    }
    void set_aim_to(double x0, double y0, double x1, double y1) {  // = set_aim(heading_to(x0, y0, x1, y1))
        aim_lazy = true;
        aim_x0 = x0; aim_y0 = y0; aim_x1 = x1; aim_y1 = y1;
    }
    bool enabled = true;
    bool has_ammo = false;
    i64 ammo = 0;
    i64 shots_this_round = 0;
    bool has_cd_override = false;
    double cd_override = 0.0;
    i64 sequence_pos = 0;
    Dict priv;  // WeaponState.private (stage 2a: rounds_since_shot only)
    // [C8-5] the runtime CEnabledSubtaskFilter (engine.weapons.disabled_root_tasks): the typed mirror of
    // priv["disabled_tasks"] (the exported value, a sorted list of ints written by ChangeSubtaskEnabled, fs_tasks.cpp
    // do_change_subtask; read from priv on import). has_disabled false = the spec's DisabledTasks
    bool has_disabled = false;
    std::vector<int> disabled_tasks;
    // [C9-3] dict slot shortcuts (internal, not exported): the index of priv["sprite_rot"] and of the tower's
    // flags["rot_game"] where weapon_sprite_draw last found them, used only after checking the key at that index (a
    // dict never holds a key twice, so the checked slot is the one dget / dset_fl would find)
    int sr_idx = -1, rg_idx = -1;
    WinCache win;  // [C9-2] this slot's own First / Last scan window (fs_weapons.cpp find_weapon_target)
    // [C10-5] row hint for `target` (fs_weapons.cpp target_row; internal, not exported): the row where row_of last
    // found it, used only after checking that the row holds the id and is not purged (ids are unique and ascending,
    // so that row is the one row_of returns); any value is safe, a stale one only costs the lookup
    i64 trow = -1;
};

// engine.towers.TowerState (stage 2a: kind "tower", no modifiers / bank / store / lifetimes)
struct Tower {
    i64 id = 0;
    int type_name = -1;
    double x = 0, y = 0;
    std::vector<i64> upgrade_seq;
    int kind = -1;  // interned
    bool has_parent = false;
    i64 parent_id = 0;
    std::vector<i64> children;
    i64 owner = 0, placed_tick = 0;
    double total_spent = 0.0;
    int targeting = -1;  // interned
    bool has_aim = false;
    double aim_x = 0, aim_y = 0;
    i64 rng_state = 1;
    std::vector<WeaponSt> weapons;
    bool modifiers_dirty = true;
    bool enabled = true;
    Dict flags;
    int spec = -1;  // Data::specs index of (type_name, upgrade_seq)
    ModList mods;   // TowerState.modifiers (fs_modifiers.cpp)
    BankSt bank;    // TowerState.bank (fs_collectables.h)
    AirSt air;      // TowerState.flags["air"] (fs_aircraft.h; the flags entry holds a None placeholder)
    SubSt sub;      // TowerState.lifetime_left / round_lifetime_left (fs_subtowers.h)
    // [C9-3] flags["spotter"] / flags["seq_groups"] may be present (internal, not exported): set wherever the key is
    // written (fs_weapons.cpp find_weapon_target, fs_towers.cpp runnable_slots_into, the import), cleared where it is
    // popped; false guarantees the key is absent, so the per-slot / per-tower pops skip the dict scan
    bool flag_spotter = false, flag_seq_groups = false;
    // weapons.tower_camo flags["spot_camo"]: set only while a weapon that found its target through a camo-detecting
    // spotter runs (fs_weapons.cpp find_weapon_target / process_weapon)
    bool spot_camo = false;
    // [sim-cobra] flags["boost_reducer"] / flags["bloon_adjustment"] may be present (internal, not exported): set by the
    // import and by fs_tasks.cpp do_boost_reducer / do_bloon_adjustment (nothing pops them), read by fs_match.cpp
    // cooldown_of and fs_round.cpp adjustment_count, which skip a tower without one (no dict scan per tick)
    bool flag_boost_reducer = false, flag_bloon_adjustment = false;
};

// engine.projectiles.ProjectileState (stage 2a: Forward / no movement)
struct Projectile {
    i64 id = 0, owner_tower = 0, owner_player = 0;
    int spec = -1;  // the task reference: spec index, weapon slot, task path
    i64 ref_slot = 0;
    std::vector<int> path;
    const TaskNode* node = nullptr;
    double x = 0, y = 0, prev_x = 0, prev_y = 0, heading = 0, speed = 0;
    double travelled = 0, elapsed = 0;
    i64 pierce_left = 1;
    bool landed = false;
    bool has_target = false;
    i64 target_bloon = 0;
    bool can_hit_camo = false;
    std::vector<i64> hit_moabs;
    Dict priv;  // ProjectileState.private, exactly as Python builds it (export order); see lazy_priv
    // [C4a] a natively spawned projectile stores no spawn-built private keys (radius .. weapon_slot, the RBE keys, mv):
    // their values are the compiled TaskNode's constants and the typed mirrors below, rebuilt on export
    // (fs_projectiles.cpp proj_priv_to_py) in the spawn's order; `priv` then holds only the keys added after "mv"
    // (hid, payload_fired, wpos, weapon_detached, gone_tower) in insertion order. An imported projectile keeps the
    // whole dict (lazy_priv false). Readers of a spawn-built key go through the typed mirror (rbe_cur: mv.rbe_cur,
    // terminate_on_tower_removed: proj_term_on_tower_removed)
    bool lazy_priv = false;
    // typed mirrors of priv
    double radius = 0;
    bool underground_ok = false;
    bool has_weapon_slot = false;
    i64 weapon_slot = 0;
    bool has_hid = false;
    i64 hid = 0;
    bool payload_fired = false;
    bool has_cutoff = false;
    double cutoff = 0;
    // [tv2-dart] exact world position (projectiles._step_world / _wpos / _set_wpos): mirrors private["wpos"] (kept in
    // priv too, it is state); re-seeded from x/y when it does not round to them
    bool has_w = false;
    double wx = 0, wy = 0;
    // [C4a] lazy_priv: priv holds the "wpos" key as a placeholder (its position), valued (wx, wy) on export
    bool wkey = false;
    // [verify1] mirrors private["mv"]["fdir"]: the normalised Forward direction and the heading it belongs to
    bool has_fdir = false;
    double fdx = 0, fdy = 0, fdh = 0;
    // ProjectileState.modifier_snapshot; private["lifetime"] (Mod.ProjectileLifetime at fire time, None = no limit)
    ModSnap snap;
    bool has_lt = false;
    double lt = 0;
    // [package 2] private["mv"] of the non-Forward movements and the RBE keys (fs_move.h)
    MvState mv;
};

enum TaskKind : int { TK_PROJECTILE = 0, TK_TOWER_MODIFIER = 1, TK_ROUND_DURATION = 2 };
struct Task {
    int kind = TK_PROJECTILE;
    bool alive = true;
    Projectile p;
    // [C10-6] the package-3 and collectable payloads are boxed like m / rd / pw (null until make(); a copy deep-copies
    // them): a projectile, the bulk of the tasks, no longer carries ~1 KB of unused inline state through every spawn,
    // move and CLEAN_TARGETS shift. The kinds that own a box make it where the task is built (the run-time builders and
    // the import); a reader of a box whose kind may not own it goes through the null-safe accessors below, which return
    // the values the inline default-constructed member had (id 0, remove_on_round_end false, ...).
    Box<LiveTask> l;  // package 3 kinds: TK_TIMER / TK_TIMERFIRE / TK_EFFECT / TK_AOE / TK_CHAIN / ... (fs_tasks.h)
    Box<ModTask> m;        // TK_TOWER_MODIFIER (fs_modifiers.cpp)
    Box<RoundDurTask> rd;  // TK_ROUND_DURATION
    Box<ColTask> c;  // kinds TK_COLLECTABLE / TK_HOVER_COLLECT / TK_RANDOMFIRE (fs_collectables.h)
    Box<PwTask> pw;  // package 8 power live kinds TK_PW_* (fs_powers.h; id() reads pw->id, which c.id mirrored before)
    bool is_live3() const { return kind >= TK_TIMER && kind <= TK_TRANSFER; }
    bool is_pw() const { return kind >= TK_PW_PROFILE && kind <= TK_PW_WIPE; }
    i64 id() const {
        if (kind == TK_PROJECTILE) return p.id;
        if (is_live3()) return l ? l->id : 0;
        if (kind == TK_TOWER_MODIFIER) return m->id;
        if (kind == TK_ROUND_DURATION) return rd->id;
        if (is_pw()) return pw->id;  // [C10-6] every TK_PW_* builder set c.id = pw->id; pw->id is never rewritten
        return c ? c->id : 0;
    }
    // the live task's target_bloon (engine.tasks.clean_targets): nullptr when the kind has none
    bool* has_target_bloon() {
        if (kind == TK_PROJECTILE) return &p.has_target;
        if (kind == TK_RANDOMFIRE) return &c->has_target;
        if (kind == TK_TIMER || kind == TK_TIMERFIRE || kind == TK_EFFECT) return &l->has_target;  // TimerState
        if (kind == TK_PW_FOT) return &pw->has_target;  // [B-147] FireOverTimeState
        return nullptr;
    }
    i64 target_bloon() const {
        if (kind == TK_PW_FOT) return pw->target_bloon;
        if (kind == TK_PROJECTILE) return p.target_bloon;
        if (is_live3()) return l ? l->target_bloon : 0;
        return c ? c->target_bloon : 0;
    }
};

// derived per-tick cache (engine.targeting.build_grid); not state
struct Grid {
    bool valid = false;
    i64 n = 0;
    std::vector<i64> rows, keys;
    // [C4a] cell_start[k] = first grid index of cell key k (k = 0 .. GRID_COLS * GRID_ROWS, the last one the overflow
    // list; cell_start[ovk + 1] = n), so a range query walks only the cells of its window, still in grid order.
    // `moved`: a bloon position was written after the build (statuses / ReturnToSender pull) -> windows are not safe,
    // the queries walk every row as the reference does.
    std::vector<i64> cell_start;
    // [C4a] per grid index: distance to the path end and RBE at the build (valid while !moved; type_idx of a grid row
    // does not change until the next build). [C4b] one record per grid index with the position and hit addon too
    // (the same values as b.x / b.y / the type's hit_addon while !moved), so a scan reads one line per row
    struct Rec {
        float d2e, x, y, addon;
        i64 rbe, row;
        float radius;  // [C9-4] the type's radius (the collision test of fs_projectiles.cpp collide_rows)
    };
    std::vector<Rec> rec;
    bool moved = false;
    // [C4b] which rows moved since the build (grid_mark_moved): per row, per cell key, per grid column, and the
    // overflow list. Built with the cell table only (rkey empty otherwise: then `moved` alone says it)
    std::vector<int> rkey;       // cell key of each row at the build
    std::vector<u8> rmoved;      // per row
    std::vector<u8> cell_moved;  // per cell key (overflow key included)
    std::vector<u8> col_moved;   // per grid column
    float max_addon = 0.0f;  // max(0, hit_addon) over the bloon table (window margin)
    u64 build_id = 0;        // [C4b] bumped by every build (the scan memo's grid identity)
    // [C10-3] incremental build (fs_targeting.cpp build_grid_impl): rows / keys / cell_start / rkey above are the next
    // build's starting point when the last build had a cell table (inc_ok) over the same row space (row_epoch ==
    // Bloons::row_epoch). A clone copies them with the grid
    bool inc_ok = false;
    u64 row_epoch = 0;
};

struct Side {
    i64 index = 0;
    int map_name = -1, map_side = -1;
    const MapSide* ms = nullptr;
    Bloons bloons;
    Spawner spawner;
    std::vector<SpawnModifier> spawn_modifiers;
    RoundSlot round;
    Stats stats;
    PyObject* target_exclude = nullptr;  // tuple (owned)
    PyObject* damage_exclude = nullptr;
    std::vector<int> target_exclude_types, damage_exclude_types;  // type_idx
    // stage 2
    // deques: references stay valid while tasks / towers are appended mid-tick
    std::deque<Tower> towers;  // insertion (placement) order
    std::deque<Task> tasks;    // live tasks, insertion order (dead ones dropped by CLEAN_TARGETS)
    std::deque<Task> pending_tasks;
    // [package 2] SideState.homing: bloon id -> ids of the Target projectiles observing it (insertion order; an entry is
    // removed by the bloon's event, engine.projectiles.homing_event)
    std::vector<std::pair<i64, std::vector<i64>>> homing;
    std::vector<MaskMod> mask_mods;  // [redeploy] SideState.mask_mods (CMapMask modifier list)
    Grid grid;  // scratch
    Tower* tower(i64 id) {
        for (auto& t : towers)
            if (t.id == id) return &t;
        return nullptr;
    }
};

struct PowerTracker {
    int power = -1;
    i64 max_uses = 0, uses = 0;
    double elapsed = 0;
    int pidx = -1;  // index into Data::powers
};

struct Player {
    i64 index = 0;
    PyObject* loadout = nullptr;  // owned (frozen)
    double cash = 0, income = 0;
    i64 lives = 0;
    double income_timer = 0, income_multiplier = 1, game_time = 0;
    std::vector<PowerTracker> powers;
    double global_power_lock = 0;
    i64 send_unlock_reducers = 0;
    bool game_over = false;
    bool has_sync_cash = false, has_sync_income = false, has_sync_lives = false;
    double synced_cash = 0, synced_income = 0;
    i64 synced_lives = 0;
    Stats stats;
    double net_tick_timer = 0;
    bool has_cursor = false;  // PlayerState.cursor (SetCursor; fs_aircraft.cpp apply_cursor)
    double cursor_x = 0, cursor_y = 0;
    std::vector<int> loadout_towers;  // [C3] MatchConfig.loadouts[index].towers (PlaceTower's loadout test)
    std::vector<i64> mirror_lag;      // [send-mirror] PlayerState.mirror_lag (match.sends.mirror_record)
    // [limited] PlayerState.limited: (interned tower name, placements left) in loadout order (fs_actions.cpp do_place)
    std::vector<std::pair<int, i64>> limited;
};

struct RoundTimer {
    double threshold = 0, elapsed = 0;
    i64 round = 0;
    int reason = -1;
};
struct RoundState {
    i64 current = 0;
    std::vector<RoundTimer> timers;
    i64 round_seed = 0;
    i64 round_rng = 1;
    bool has_host_completed = false, has_guest_completed = false;
    double host_completed_at = 0, guest_completed_at = 0;
    double round_started_at = 0;
};

enum MsgKind : int { MSG_SENT_WAVE, MSG_BLOON_BOOST, MSG_ROUND_COMPLETE, MSG_HOST_START_ROUND, MSG_NET_TICK, MSG_LIVES,
                     MSG_POWER_EFFECT, MSG_OTHER };
struct NetMsg {
    double deliver_at = 0;
    i64 seq = 0, sender = 0;
    int kind = -1;  // interned kind name
    Dict payload;
    i64 posted_tick = -1;
};

struct EvRec {
    int kind = -1;  // interned EventKind value ("round_started", ...)
    i64 tick = 0;
    bool has_player = false, has_side = false;
    i64 player = 0, side = 0;
    Dict data;
};

struct ResultRec {
    bool set = false;
    bool has_winner = false;
    i64 winner = 0;
    int reason = -1;
    i64 tick = 0, round = 0;
};

// An action pending in the native queue (Rollout mode). ``obj`` is the frozen StampedAction.
struct PendingAction {
    i64 tick = 0, player = 0, seq = 0;
    PyObject* obj = nullptr;  // owned
    // 0 = unsupported natively, 1 = SendBloons, 2 = ActivatePower; [C3] (fs_actions.cpp, PA_* codes) 3 PlaceTower,
    // 4 UpgradeTower, 5 SellTower, 6 SetTargeting, 7 SetAimPoint, 8 UseAbility, 9 TowerCommand, 10 CollectAt,
    // 11 WithdrawBank
    int kind = 0;
    int bloonset = -1;
    bool camo = false, regrow = false;
    int power = -1;
    bool has_xy = false;
    // [C3] tower actions (bridge.pending_pack "extra" tuple)
    int str_arg = -1;          // PlaceTower type / SetTargeting mode / TowerCommand command (interned)
    double x = 0, y = 0;       // PlaceTower / SetAimPoint / CollectAt
    i64 tower_id = 0;
    i64 path = 0;              // UpgradeTower
    bool has_rng = false;      // UpgradeTower.rng_state is not None
    bool has_slot = false;     // UseAbility.slot
    i64 slot = 0;
    bool has_target_tower = false;  // UseAbility.target_tower_id
    i64 target_tower = 0;
    int spec = -1;             // PlaceTower: the (type, ()) spec index, -1 = a type fs_actions.cpp cannot create
    i64 transit = -1;          // [send-split] SendBloons / ActivatePower .transit_ticks (-1 = None: the network latency)
    std::vector<i64> ids;      // [collects] CollectIds.ids
    bool claim = true;         // HoverCollect.claim
    // [send-split] match.network.transit_latency of transit (< 0: the network latency)
    double transit_latency() const { return transit < 0 ? -1.0 : ((double)(transit > 1 ? transit : 1) - 0.5) * DT; }
};
struct ActionRes {
    i64 tick = 0, player = 0, seq = 0;
    PyObject* action = nullptr;  // owned
    bool accepted = false;
    int reason = -1;  // interned RejectReason value, -1 = None
    Dict info;
};

struct Reported {  // MatchState.reported: {"unimplemented": set, "unknown": set} (insertion order of the kinds)
    std::vector<std::pair<int, std::vector<int>>> sets;
};

// [C10-1] the shadow attacker field (docs/simulator/C10_PLAN_2026-10-21.md §2.1; the argument and the audits:
// docs/simulator/PERFORMANCE.md §10.17; code: fs_round.cpp "shadow attacker field", Sim.record_reference / set_shadow
// in fullsim.cpp). A reference is what a two-field fork of a base B recorded about the attacker slot S: every round
// start (round, tick), every completion of S (round, tick) and S's Lehmer draw count at each start; it covers the
// ticks [t0, t_end). Immutable once taken (Sim.reference); shared by the shadow forks that use it.
struct ShadowRef {
    int slot = -1;
    u64 base_hash = 0;  // state_hash(B, logs=False)
    i64 t0 = 0, t_end = 0;
    std::vector<i64> start_round, start_tick, draws;  // per start (draws: S's reseed draws, 0 without a reseed)
    std::vector<i64> comp_round, comp_tick;           // per completion of S
};
// why a shadow fork is not the two-field fork (State::sh_bad; the names: fullsim.cpp SHADOW_REASONS)
enum ShadowBad : int {
    SB_NONE = 0,
    SB_CASH,       // a purchase of S refused for cash (S earns no field cash in shadow)
    SB_L_SEND,     // an accepted SendBloons of L (it would land on S's field)
    SB_S_ACTION,   // an action of S other than SendBloons / Bloon Boost (S's field is frozen)
    SB_ROUND,      // off the reference, S may complete a round now (deadline), or the oracle disagrees
    SB_REF_END,    // a tick at or past the reference's end while in step with it
    SB_NEW_ID,     // an action of L names a tower id created inside the fork (ids are relabelled in shadow)
    SB_RESEED,     // off the reference, S host, S's reseed draw count is not provably unchanged
    SB_L_BOOST,    // an accepted Bloon-category power of L (it would land on S's field)
    SB_L_FOREIGN,  // an action of L names a tower of S (its reject reason reads S's tower list)
    SB_PYTHON,     // a due action needs the Python engine (a shadow Sim never leaves C++)
    SB_N
};

struct State {
    std::shared_ptr<const Data> data;
    std::vector<Player> players;
    std::vector<Side> sides;
    // rng streams
    u64 rng_seed = 0;
    std::vector<std::pair<int, u64>> streams;  // name -> SplitMix64 state, insertion order
    i64 tick = 0;
    RoundState round;
    i64 next_id = 1;
    std::vector<PendingAction> pending;
    i64 action_seq = 0;
    std::vector<ActionRes> new_results;
    std::vector<NetMsg> network;
    i64 net_seq = 0;
    std::vector<EvRec> new_events;
    ResultRec result;
    Reported reported;
    // config (read-only copies)
    i64 max_round = -1, max_ticks = -1;  // -1 = None
    bool has_max_round = false, has_max_ticks = false;
    double network_latency = 0.0;
    i64 host_slot = 0;
    i64 rc_transit = 0;  // [rc-transit] MatchConfig.round_complete_transit_ticks (0 = the network latency)
    // [C10-1] reference recording (Sim.record_reference): ref_slot >= 0 records S = ref_slot into ref_rec
    int ref_slot = -1;
    ShadowRef ref_rec;
    // [C10-1] shadow (Sim.set_shadow): slot sh_slot's field is not stepped; its round completions come from sh_ref
    int sh_slot = -1;
    std::shared_ptr<const ShadowRef> sh_ref;
    int sh_bad = SB_NONE;      // the first ShadowBad reason (Sim.step stops after its tick: code 4)
    bool sh_off = false;       // a round start differed from the reference's (or one was missed)
    size_t sh_k = 0;           // reference starts matched so far
    size_t sh_ci = 0;          // the next reference completion
    i64 sh_cur = -1;           // reference index of the start in progress (-1: off the reference)
    i64 sh_deadline = 0;       // off the reference: S cannot complete a round before this tick (INT64_MAX: none)
    i64 sh_id0 = 0;            // next_id at set_shadow: tower ids >= it were created inside the fork
    bool sh_static = false;    // S's tower set cannot change without an action of S (fullsim.cpp shadow_static)
    // [C10-1] a recording fork whose S field followed something a shadow fork may not have (an action of S other
    // than a purchase, a send / Bloon Boost of the other player): its reference is refused by set_shadow (REF)
    int ref_taint = SB_NONE;
    // [C10-1] S's field cannot change S's cash or income without an action of S: the shadow's cash is exact and a
    // refusal for cash is no CASH reason (fullsim.cpp shadow_cash_exact)
    bool sh_cash_exact = false;

    State() = default;
    State(const State& o);
    State& operator=(const State&) = delete;
    ~State();

    double time() const { return players[0].game_time; }
    i64 new_id() { return next_id++; }
    void shadow_mark(int why) {  // [C10-1] the first reason wins
        if (!sh_bad) sh_bad = why;
    }
};

// ------------------------------------------------------------------------------------------------------------
// tick context and the engine entry points
// ------------------------------------------------------------------------------------------------------------

// [C4b] the last select_target of the TOWERS phase (fs_targeting.cpp): a weapon slot's scan with the inputs of the
// previous one returns its answer while no task ran and no tower was removed since (TOWERS mutates bloons only
// through run_task / remove_tower) and the grid is the same build
struct ScanMemo {
    bool valid = false;
    const void* side = nullptr;
    const void* flt = nullptr;  // nullptr: an inactive filter
    u64 epoch = 0, build = 0;
    i64 tick = 0;
    double x = 0, y = 0, r = 0, ox = 0, oy = 0, facing = 0, arc = 0;
    bool camo = false, ug = false;
    int mode = -1;
    i64 result = -1;
};

struct Ctx {
    State& s;
    const Data& d;
    i64 tick;
    int slot = -1;
    Ctx(State& st, i64 t) : s(st), d(*st.data), tick(t) {}
    void emit(int kind, int player, int side, Dict data);  // player/side -1 = None
    void report(int what_kind, int name, int detail = -1);  // report_unimplemented / report_unknown (detail str)
    bool in_tasks = false;  // inside the TASKS pass (engine.tasks.add_live_task goes to pending_tasks)
    // [C4b] bumped by run_task and remove_tower; the scan memo is used inside process_towers only
    u64 task_epoch = 0;
    bool scan_memo_on = false;
    ScanMemo memo;
    // [sim-audit r9] (tower id, slot) of the weapons created this tick (placement / upgrade swap):
    // UnknownsConfig.fresh_round_end_weapon "skip_creation_tick" (weapons_on_round_start)
    std::vector<std::pair<i64, i64>> fresh_weapons;
};

// keys used in payloads / stats / events (interned at module init)
namespace K {
extern int amount, cash, source, income, lives, delta, round, delay, reason, generated, id, type, rbe, sent,
    natural, bloonset, starts_tick, camo, regrow, accepted, posted_tick, winner, start_time, game_time, power,
    caster, target, category, uses, x, y, cost, income_change, action, seq, modifier_id, what, knob, detail,
    map, seed;
// stats keys
extern int spawned, pops, children, leaks, leaked_rbe, leaked_sent_rbe, regrows, cash_income, spent, income_delta,
    lives_lost, sends, send_cost, send_eco;
// event kinds
extern int EV_ROUND_STARTED, EV_ROUND_COMPLETED, EV_ROUND_SCHEDULED, EV_INCOME_PAID, EV_INCOME_CHANGED,
    EV_CASH_CHANGED, EV_SEND_QUEUED, EV_SEND_STARTED, EV_BLOON_LEAKED, EV_LIVES_LOST, EV_POWER_ACTIVATED,
    EV_ACTION_REJECTED, EV_MATCH_ENDED, EV_SEND_PURCHASED, EV_UNKNOWN_FALLBACK, EV_UNIMPLEMENTED;
// message kinds
extern int sent_wave, bloon_boost, round_complete, host_start_round, net_tick, power_effect;
// timer reasons
extern int initial, host_complete, guest_complete, both_host_last, failsafe;
// names
extern int Tower, Bloon, Track, Ceramic, MOAB, ZOMG, BFB, Red, empty, both_dead, lives_reason, limit,
    unimplemented, unknown, SendBloons, ActivatePower, Opponent, InstantUse, TowerMode, TargetTower, Plasma;
// reject reasons
extern int R_MATCH_OVER, R_UNKNOWN_SEND, R_SEND_LOCKED, R_MODIFIER_LOCKED, R_QUEUE_FULL, R_INSUFFICIENT_CASH,
    R_NOT_IN_LOADOUT, R_POWER_NO_USES, R_POWER_LOCKED, R_POWER_NOT_READY, R_UNSUPPORTED;
}  // namespace K
void init_keys();
// stage-2 keys (fs_towers.cpp)
namespace K2 {
extern int radius, collision, on_hit, on_term, dmg_type, dmg_types, only_target, ignore_status, filter, underground_ok,
    lifetime, terminate_on_zero, remove_on_round_end, grows_on_round_end, term_tasks_only_at_zero,
    terminate_on_tower_removed, only_past_cutoff, weapon_slot, mv, cutoff, hid, payload_fired;
extern int has_aura, seq_groups, seq_pos, rotation_deg, can_rotate, facing, spotter, rounds_since_shot, can_target_camo;
extern int damage_by_tower, pops_by_tower;
extern int tower_rng_without_tower, tower_rng_detail;
extern int First, Last, Close, AnyInRange, Strong, Any, ManualActive, ManualPassive, Arc, None_, Submerged;
extern int k_tower, k_subtower, k_aircraft, k_power, Forward;
extern int Ice, Piercing;
extern int rot_game, sprite_rot, aim_dir, wpos, fdir, hand_aimed;  // [dec-aim] flags["hand_aimed"]
extern int sold, gone_tower, weapon_detached;
extern int disabled_tasks;  // [C8-5] ws.private["disabled_tasks"] (ChangeSubtaskEnabled)
}  // namespace K2

// engine (fs_*.cpp)
void step_tick(State& s, bool skip_apply);  // one Match._step_one (APPLY_ACTIONS natively unless skip_apply)
// returns false when a due pending action cannot be applied natively (the caller falls back to Python)
bool due_actions_native(const State& s);
// [C3] native tower actions (fs_actions.cpp): the pre-tick check of the due PlaceTower / UpgradeTower / ... actions,
// their application in APPLY_ACTIONS, the action type name of a PendingAction kind (ACTION_REJECTED events)
bool tower_actions_precheck(const State& s);
ActionRes apply_tower_action(Ctx& c, const PendingAction& a);
int pending_action_name(int kind);
// [C3] the sold-tower removal after its Process in the TOWERS phase (engine.towers.remove_tower)
void remove_tower(Ctx& c, Side& side, i64 tower_id);

// towers / tasks (fs_targeting / fs_tasks / fs_projectiles / fs_weapons / fs_towers.cpp; internals: fs_decl.h)
void init_keys2();
void grid_hook(Ctx& c, Side& side);
void process_towers(Ctx& c);
void process_live_tasks(Ctx& c);
void clean_targets(Ctx& c);
void weapons_on_round_start(Ctx& c, int slot);
void tasks_on_round_end(Ctx& c, int slot);
void reseed_all_towers_impl(State& s);
bool owns_monkey_town(const State& s, int player);

// bloons
void process_bloons(Ctx& c);
i64 add_bloon(Ctx& c, Side& side, int type_name, bool sent, bool camo, bool regrow);
void route_point(const Route& r, float d, float* ox, float* oy, bool* ug);
void hold_move_gap(Side& side, i64 row);  // [ug-hold] fs_bloons.cpp
float bloon_speed(const Data& d, int ti, i64 round);
double initial_health(const Data& d, int ti, i64 round, bool sent, bool freeplay);
void reset_pattern_on_round_end(Side& side);

// spawning / rounds
void process_spawning(Ctx& c);
void process_round_start_timers(Ctx& c);
void process_round_end_check(Ctx& c);
void handle_round_complete(Ctx& c, const NetMsg& m);
bool enqueue_sent_wave(Ctx& c, Side& side, int bloonset, bool camo, bool regrow, i64 sender);
void enqueue_self_wave(Ctx& c, Side& side, int bloonset, bool camo, bool regrow, i64 sender);  // [pwf]
// match.sends.queued_against ("mirror"); latency < 0: the network latency ([send-split] else the purchase's transit)
i64 queued_against(const State& s, int sender, double latency = -1.0);
// [send-mirror] match.sends.mirror_record: a purchase now enters the sender's mirror (Player::mirror_lag); latency < 0:
// the network latency, else the purchase's transit
void mirror_record(State& s, int sender, int bloonset, bool camo, bool regrow, double latency);

// match level
void post(Ctx& c, i64 sender, int kind, Dict payload, double latency = -1.0);  // latency < 0: the network latency
void lose_lives(Ctx& c, i64 player, i64 amount);
// [sim-lives-native] match.economy.give_lives (LimitHealth cap, n >= 1001 -> -2, LIVES_GAINED, event 9); returns n
i64 give_lives(Ctx& c, int player, i64 amount, bool limit_health);
// [sim-cobra] the "player_damage" arrival on `victim` (fs_tasks.cpp; special._apply_player_damage)
void apply_player_damage(Ctx& c, i64 victim, i64 amount, i64 min_health);
u64 stream_next_u64(State& s, int name);
i64 stream_minstd_seed(State& s, int name);

}  // namespace fs
