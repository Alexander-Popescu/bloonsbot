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
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace fs {

using i64 = long long;
using u64 = unsigned long long;
using u8 = unsigned char;

// ------------------------------------------------------------------------------------------------------------
// numeric helpers (Python / numpy semantics)
// ------------------------------------------------------------------------------------------------------------

// bloonsim.f32.f32: round a Python float (double) to float32, returned as a double
inline double f32(double x) {
    volatile float y = (float)x;
    return (double)y;
}
inline float F(double x) {
    volatile float y = (float)x;
    return y;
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

// ------------------------------------------------------------------------------------------------------------
// dynamic values: event payloads, net message payloads, stats, generic params
// ------------------------------------------------------------------------------------------------------------

struct Val {
    enum T : u8 { NONE, BOOL, INT, FLT, STR, OBJ } t = NONE;
    bool b = false;
    i64 i = 0;
    double f = 0.0;
    int s = -1;
    PyObject* o = nullptr;  // OBJ: an immutable Python object (owned reference, see Val copy semantics)
    Val() = default;
    Val(const Val& v) : t(v.t), b(v.b), i(v.i), f(v.f), s(v.s), o(v.o) { Py_XINCREF(o); }
    Val& operator=(const Val& v) {
        if (this != &v) {
            Py_XINCREF(v.o);
            Py_XDECREF(o);
            t = v.t; b = v.b; i = v.i; f = v.f; s = v.s; o = v.o;
        }
        return *this;
    }
    ~Val() { Py_XDECREF(o); }
    static Val none() { return Val(); }
    static Val bo(bool x) { Val v; v.t = BOOL; v.b = x; return v; }
    static Val in(i64 x) { Val v; v.t = INT; v.i = x; return v; }
    static Val fl(double x) { Val v; v.t = FLT; v.f = x; return v; }
    static Val st(int x) { Val v; v.t = STR; v.s = x; return v; }
    static Val ob(PyObject* x) { Val v; v.t = OBJ; Py_XINCREF(x); v.o = x; return v; }
    static Val opt_int(bool has, i64 x) { return has ? in(x) : none(); }
};
struct KV {
    int k;
    Val v;
};
using Dict = std::vector<KV>;  // insertion-ordered (Python dict)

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
PyObject* dict_to_py(const Dict& d);             // new reference
bool dict_from_py(PyObject* o, Dict* out);

// ------------------------------------------------------------------------------------------------------------
// static data (GameData), compiled by bloonsim/fast/static.py
// ------------------------------------------------------------------------------------------------------------

struct Route {
    std::vector<float> xs, ys, cum;
    std::vector<std::pair<float, float>> ug;
    bool ug_left_open = false;
    float length = 0.0f;
};

struct MapSide {
    int map_name = -1, side_name = -1;
    std::vector<i64> node_to_route;  // start node -> index in routes (-1 none)
    std::vector<Route> routes;
    std::vector<i64> route_nodes;    // routes' start nodes, ascending
    std::vector<i64> spawn_nodes;
    std::vector<std::vector<i64>> spawn_pattern;  // empty = none
    i64 send_node = 0;
    std::vector<float> lut;  // route_length_lut: start node -> length (NaN = no route)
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
    i64 bloon_unlock_round_offset = 2;
    double bloon_unlock_round_multiplier = 1;
    i64 camo_unlock_round = 12, regen_unlock_round = 8;
    double camo_cost_mod = 2.2, regen_cost_mod = 1.8;
    double power_energy_cost = 0, power_global_cooldown = 0;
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
    Dict params;
    bool permanent = false;
    double duration = 0.0;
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

    void resize(i64 m);
    i64 row_of(i64 bid) const {  // ids ascending
        auto it = std::lower_bound(id.begin(), id.begin() + n, bid);
        if (it != id.begin() + n && *it == bid) return it - id.begin();
        return -1;
    }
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
    bool head_starts_next_tick = false;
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
    int kind = 0;             // 0 = unsupported natively, 1 = SendBloons, 2 = ActivatePower
    int bloonset = -1;
    bool camo = false, regrow = false;
    int power = -1;
    bool has_xy = false;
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

    State() = default;
    State(const State& o);
    State& operator=(const State&) = delete;
    ~State();

    double time() const { return players[0].game_time; }
    i64 new_id() { return next_id++; }
};

// ------------------------------------------------------------------------------------------------------------
// tick context and the engine entry points
// ------------------------------------------------------------------------------------------------------------

struct Ctx {
    State& s;
    const Data& d;
    i64 tick;
    int slot = -1;
    Ctx(State& st, i64 t) : s(st), d(*st.data), tick(t) {}
    void emit(int kind, int player, int side, Dict data);  // player/side -1 = None
    void report(int what_kind, int name);                  // report_unimplemented / report_unknown
};

// keys used in payloads / stats / events (interned at module init)
namespace K {
extern int amount, cash, source, income, lives, delta, round, delay, reason, generated, id, type, rbe, sent,
    natural, bloonset, starts_tick, camo, regrow, accepted, posted_tick, winner, start_time, game_time, power,
    caster, target, category, uses, x, y, cost, income_change, action, seq, modifier_id, what, knob, detail,
    map, seed;
// stats keys
extern int spawned, pops, children, leaks, leaked_rbe, regrows, cash_income, spent, income_delta, lives_lost,
    sends, send_cost, send_eco;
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

// engine (fs_*.cpp)
void step_tick(State& s, bool skip_apply);  // one Match._step_one (APPLY_ACTIONS natively unless skip_apply)
// returns false when a due pending action cannot be applied natively (the caller falls back to Python)
bool due_actions_native(const State& s);

// bloons
void process_bloons(Ctx& c);
i64 add_bloon(Ctx& c, Side& side, int type_name, bool sent, bool camo, bool regrow);
void route_point(const Route& r, float d, float* ox, float* oy, bool* ug);
float bloon_speed(const Data& d, int ti, i64 round);
double initial_health(const Data& d, int ti, i64 round, bool sent, bool freeplay);
void reset_pattern_on_round_end(Side& side);

// spawning / rounds
void process_spawning(Ctx& c);
void process_round_start_timers(Ctx& c);
void process_round_end_check(Ctx& c);
void handle_round_complete(Ctx& c, const NetMsg& m);
bool enqueue_sent_wave(Ctx& c, Side& side, int bloonset, bool camo, bool regrow, i64 sender);

// match level
void post(Ctx& c, i64 sender, int kind, Dict payload);
void lose_lives(Ctx& c, i64 player, i64 amount);
u64 stream_next_u64(State& s, int name);
i64 stream_minstd_seed(State& s, int name);

}  // namespace fs
