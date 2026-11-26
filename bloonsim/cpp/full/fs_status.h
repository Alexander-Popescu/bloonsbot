// Statuses (engine.status): the state types. Included by fs.h INSIDE namespace fs (after Data, before Bloons); the
// functions are declared in fs_decl.h and defined in fs_status.cpp.
//
// A StatusInstance is a typed struct: the common dataclass fields, then per kind the mutable state that Python keeps
// in StatusInstance.params (Shred / MoveToPath / Vac / MoveOnCurve / weapon statuses / DiminishingReturns). The
// generic statuses keep their verbatim task params (immutable after creation) in a shared StatusParams with the
// values the hot path reads cached. fs_status.cpp status_params_to_py rebuilds Python's params dict key by key, in
// Python's insertion order ("gone_tower" is always the last key).
#pragma once

// STATUS_FLAGS bits (constants._STATUS_NAMES order)
constexpr u64 ST_ICE = 1ull << 0, ST_GLUE = 1ull << 1, ST_GLUE_ON_TRACK = 1ull << 2, ST_NAPALM = 1ull << 3,
              ST_MTP = 1ull << 4, ST_TORNADO = 1ull << 5, ST_STUN = 1ull << 6, ST_CRIPPLE = 1ull << 7,
              ST_VIRAL = 1ull << 8, ST_ICESHARDS = 1ull << 9, ST_REGEN = 1ull << 10, ST_CAMO = 1ull << 11,
              ST_MULTILAYER = 1ull << 12, ST_PERMAFROST = 1ull << 13, ST_SLOW = 1ull << 14,
              ST_SABOTAGE = 1ull << 15, ST_SIGNALFLARE = 1ull << 16, ST_ABSZERO = 1ull << 17,
              ST_ABSZERO_PERMA = 1ull << 18, ST_FOAM_NAME = 1ull << 19, ST_BLOON_SPEED_BOOST = 1ull << 20,
              ST_SPEED_FX = 1ull << 21, ST_FREEPLAY = 1ull << 22, ST_SHRED = 1ull << 23, ST_CURVE = 1ull << 24,
              ST_DAZE = 1ull << 25, ST_VAC = 1ull << 26, ST_SUCK = 1ull << 27, ST_DOT = 1ull << 28,
              ST_MISDIRECTION = 1ull << 29, ST_DR = 1ull << 30, ST_RBEDAMAGE = 1ull << 31, ST_HOLD = 1ull << 32,
              ST_DMG_MULT = 1ull << 33, ST_MOABSLOW = 1ull << 34, ST_STRONG_GLUE_TOP = 1ull << 37,
              ST_STRONG_GLUE_BOTTOM = 1ull << 38;
// STATUS_STOP + AbsoluteZero (a CIceStatusEffect, CApplyStatusEffectTask::Apply @0x1003961c9)
constexpr u64 ST_STOP_MASK = ST_ICE | ST_STUN | ST_ABSZERO;
constexpr u64 ST_ICE_CLASS = ST_ICE | ST_ABSZERO;  // Ice's Apply / Remove / Process
constexpr u64 ST_OVERKILL_MASK = ST_MULTILAYER | ST_RBEDAMAGE;                  // OVERKILL_STATUSES
constexpr u64 ST_GLUE_MASK = ST_GLUE | ST_STRONG_GLUE_TOP | ST_STRONG_GLUE_BOTTOM;  // REGROW_GLUE / glue class
constexpr u64 ST_PAUSE_MASK = ST_ICE | ST_SHRED | ST_CURVE | ST_VAC | ST_MISDIRECTION;  // REGROW_PAUSE_STATUSES

// status.GoneTower: what a status still reads from a removed tower (shared by every status that references it, so
// Bloons::gone holds one entry per removed tower and the statuses point at it by index)
struct GoneTower {
    i64 id = 0;
    double x = 0, y = 0;
    i64 rng_state = 1;
    double rotation_deg = 0, placement_radius = 0, last_weapon_timer = 0;
};

// status._filter_ok on a parsed TargetingFilter (Include / Exclude by BloonType names and StatusEffect names)
struct StatusFilter {
    bool has_inc_type = false, has_exc_type = false, has_inc_st = false, has_exc_st = false;
    std::vector<int> inc_types, exc_types;  // interned bloon type names
    u64 inc_bits = 0, exc_bits = 0;         // STATUS_FLAGS bits of the StatusEffect names
};

// the verbatim params dict of a task-built (generic) status, immutable, with the values the engine reads cached
struct StatusParams {
    Dict d;
    bool has_rft = false;  // RangeFromTower
    double rft = 0;
    bool use_trm = false;  // UseTowerRangeModifier
    i64 amount = 1;  // int(params.get("Amount", 1))
    bool ignore_immunity = false, allow_override = false, remove_on_pop = true, flag74 = false, stop_path = false;
    bool is_foam = false;  // params.get("Status") == "Foam"
    bool has_filter = false;
    StatusFilter filter;
    bool has_dm_mult = false;  // "Multiplier" or "Amount" present (DamageMultiplier)
    double dm_mult = 1.0, dm_add = 0.0;
    bool ok = true;  // false: a value shape fs_status.cpp does not read (the bridge refuses it)
};

enum StKind : u8 { SK_GENERIC = 0, SK_SHRED, SK_MTP, SK_VAC, SK_CURVE, SK_WSE, SK_DR };

struct StatusInst {
    u64 bit = 0;
    double remaining = 0;
    i64 layers_left = -1;
    double speed_scale = 1.0;
    double damage_rate = -1.0;
    double dot_timer = 0.0;
    bool has_src_tower = false;
    i64 source_tower = 0;
    bool has_src_player = false;
    i64 source_player = 0;
    bool permanent = false;
    double duration = 0.0;
    u8 kind = SK_GENERIC;
    int gone = -1;  // params["gone_tower"]: index into Bloons::gone (-1 = absent)
    std::shared_ptr<const StatusParams> P;  // SK_GENERIC params (never null for SK_GENERIC)
    // SK_SHRED: rate0, rate, timer, elapsed, layers, amount, multi, acc, expired
    // SK_MTP: stop_path, range (lo, hi), speed, init, pos, target, dir
    // SK_VAC: stop_path, v, arrived, released, hold, expired
    // SK_CURVE: dist, elapsed, curve (None or 4 points), expired
    // SK_WSE: wse = {fire_mode, delay, max_re, popped_at_apply, expired, depth}
    double rate0 = 0, rate = 0, timer = 0, elapsed = 0, acc = 0;
    i64 layers = 0, amount = 0;
    bool multi = false, expired = false, stop_path = false, init = false, arrived = false, released = false;
    bool popped_at_apply = false, has_curve = false;
    double rlo = 0, rhi = 0, speed = 0, hold = 0, dist = 0;
    double pos[2] = {0, 0}, target[2] = {0, 0}, dir[2] = {0, 0}, v[2] = {0, 0};
    double curve[8] = {0, 0, 0, 0, 0, 0, 0, 0};  // p0, p1, end (p2 = p3 = end)
    i64 fire_mode = 0, delay = 0, max_re = -1, depth = 0;
    // SK_DR: params {"timers": {bit: float}, "counts": {bit: int}} in insertion order
    std::vector<std::pair<u64, double>> dr_timers;
    std::vector<std::pair<u64, i64>> dr_counts;
};

// status.StatusTick (the result of one bloon's status walk)
struct StatusTick {
    double factor = 1.0;
    bool stop = false;
    i64 extra = 0;
    SmallVec<double, 8> scales;  // [C4a] inline storage (was a std::vector: one allocation per status bloon per tick)
    bool no_effect = true;
};

// A compiled StatusEffect task (CApplyStatusEffectTask, engine.status.apply_status): fs_status.cpp
// status_spec_from_py builds it from TaskSpec.params (bloonsim/fast/static.py "status_params").
struct StatusSpec {
    int name = -1;            // interned Status name ("" = upgrade placeholder)
    u64 type_bit = 0;         // status_type_bit(name) (Foam -> SignalFlare), 0 = unknown name
    u64 name_bit = 0;         // STATUS_FLAGS[name] (StatusImmunity test by name)
    bool no_branch = false;   // Misdirection / DiminishingReturns
    bool kill = false;
    bool can_pop_all = false, ignore_immunity = false, allow_override = false;
    double chance = 1.0;      // f32(PercentageChance), MoveToPath / TempestTornado
    bool has_dr = false;
    double dr_dur = 0, dr_mult = 1;
    i64 dr_max = 0;
    bool permanent = true;    // Duration absent or < 0
    double duration = -1.0;   // f32(Duration)
    double speed = 1.0;       // f32(SpeedScale)
    double damage_rate = -1.0, initial_timer = 0.0, shred_rate = 0.0;
    i64 num_persists = -1, amount = 1;
    bool shreds_multi = false;
    i64 fire_mode = 0, apply_delay = 0, max_reapplies = -1, viral_depth = 0;
    double viral_duration = 0;
    bool has_filter = false;
    StatusFilter filter;
    std::shared_ptr<const StatusParams> params;      // task fields minus "Tasks" (generic instances)
    std::shared_ptr<const StatusParams> params_all;  // dict(task.params) (overkill instances)
};
