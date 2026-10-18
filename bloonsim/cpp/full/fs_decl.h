// Stage 2 (towers, weapons, targeting, projectiles, task trees): declarations shared by the subsystem files.
//
// The unity build (fullsim.cpp) includes, in order: fs_io, fs_bloons, fs_round, fs_match, then the stage-2 files
// fs_targeting, fs_tasks, fs_projectiles, fs_weapons, fs_towers. Every cross-file function is declared here, so the
// include order of the stage-2 files does not matter; they may use fs_bloons.cpp internals (stamp(), BF_LOCKED,
// HIT_MEMORY_RING), which are included before them.
//
// File ownership (docs/simulator/PERFORMANCE.md section 9, "Wave 1 status"):
//   fs_targeting.cpp   grid, eligibility, TargetingFilter, find_target / scan_distance_grid / select_target
//   fs_tasks.cpp       task-tree interpreter (run_task registry), Damage, MultiFire, AreaOfEffect, live-task pass,
//                      CLEAN_TARGETS, round-end hook
//   fs_projectiles.cpp projectile tasks: spawn (FireAt), collision, movements (registry), terminate
//   fs_weapons.cpp     weapon state machine, Fire, launch positions, round-start hook
//   fs_towers.cpp      tower lifecycle (TOWERS phase, firing sequences, reseed), stage-2 keys
// Planned (wave 2): fs_status.cpp, fs_modifiers.cpp, fs_collectables.cpp, fs_aircraft.cpp, fs_powers.cpp,
// fs_actions.cpp. A new file declares its cross-file functions here and is added to fullsim.cpp.
#pragma once

#include "fs.h"

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// constants and small helpers
// ------------------------------------------------------------------------------------------------------------

static const double PI_D = 3.141592653589793;
static const double DEG_TO_RAD = PI_D / 180.0;  // CPython math.radians: x * (pi / 180)
static const double RAD_TO_DEG = 180.0 / PI_D;  // math.degrees
static const float CELL_W = 21.0f, CELL_H = 24.0f;  // constants.GRID_CELL_PX (512x384 layout)
static const i64 GRID_COLS = 24, GRID_ROWS = 16;
static const double SIDE_W = 240.0, SIDE_H = 320.0;
static const i64 BF_INACTIVE = 0x2;  // BF_LOCKED, HIT_MEMORY_RING: fs_bloons.cpp

static inline double heading_to(double x0, double y0, double x1, double y1) {
    return std::atan2(x1 - x0, -(y1 - y0));
}
static inline i64 clip_i(i64 v, i64 lo, i64 hi) { return v < lo ? lo : (v > hi ? hi : v); }
static inline i64 f2i(float f) {
    volatile float g = f;
    return (i64)g;
}
static inline bool contains(const std::vector<int>& v, int x) { return std::find(v.begin(), v.end(), x) != v.end(); }

const TowerSpec& spec_of(const State& s, const Tower& t);

// ------------------------------------------------------------------------------------------------------------
// fs_targeting.cpp (engine.targeting)
// ------------------------------------------------------------------------------------------------------------

u64 status_bits_of(const Bloons& b, i64 row);
bool untouchable(const Bloons& b, i64 row);
bool filter_accepts(const Bloons& b, i64 row, const Filter& f);
bool filter_accepts_status_any(const Bloons& b, i64 row, const Filter& f);
void field_origin(const Side& side, float* ox, float* oy);
void build_grid(const Data& d, Side& side);
Grid& get_grid(const Data& d, Side& side);
float dist_to_end(const Side& side, i64 row);
void rows_in_range(const Data& d, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                   std::vector<i64>* out, std::vector<float>* d2s = nullptr);
bool is_global_mode(int m);
bool is_no_target_mode(int m);
i64 find_target(Ctx& c, Side& side, const std::vector<i64>& rows, int mode, double ox, double oy, double facing,
                double arc);
i64 scan_distance_grid(Ctx& c, Side& side, const std::vector<i64>& elig, bool last, bool glob, double x, double y,
                       double r);
i64 select_target(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok, const Filter& flt,
                  int mode, double ox, double oy, double facing, double arc);

// ------------------------------------------------------------------------------------------------------------
// fs_tasks.cpp (engine.tasks, engine.tasks.core, engine.damage)
// ------------------------------------------------------------------------------------------------------------

struct HitResult {
    bool damaged = false, marked = false, bounce = false;
};

// engine.tasks.TaskContext
struct TCtx {
    Side* side = nullptr;
    i64 owner_player = 0;
    bool has_tower = false;
    i64 tower_id = 0;
    bool has_slot = false;
    i64 weapon_slot = 0;
    double ox = 0, oy = 0;
    bool has_target = false;
    i64 target_bloon = 0;
    bool has_tp = false;
    double tpx = 0, tpy = 0;
    bool has_row = false;
    i64 hit_row = 0;
    int spec = -1;  // task reference (weapon of spec `spec`, slot ref_slot)
    i64 ref_slot = 0;
    std::vector<int> path;
    bool has_heading = false;
    double heading = 0;
    bool can_hit_camo = false;
    // extra
    bool ug_ok = false;
    bool has_mark = false;
    i64 mark_id = 0;
    bool has_mark_moab = false;
    i64 mark_moab = 0;
};

bool is_frozen(const Data& d, const Bloons& b, i64 row);
i64 immunity_mask(const Data& d, const Bloons& b, i64 row);
bool task_can_damage_bloon(const Data& d, const Bloons& b, i64 row, int dtype);
HitResult apply_damage(Ctx& c, Side& side, i64 row, i64 amount, int dtype, bool can_pop_all, bool has_src, i64 src);

void run_task(Ctx& c, const TaskNode& node, TCtx& t);
Tower* tctx_tower(TCtx& t);
bool tower_rng_next(Ctx& c, TCtx& t, i64* out);
void add_live_task(Ctx& c, Side& side, Task&& task);

// ------------------------------------------------------------------------------------------------------------
// fs_projectiles.cpp (engine.projectiles)
// ------------------------------------------------------------------------------------------------------------

void ring_add(Bloons& b, i64 row, i64 hid);
void spawn_projectile(Ctx& c, const TaskNode& n, TCtx& t);
void process_projectile(Ctx& c, Side& side, Task& task);
void on_round_ended(Ctx& c, Side& side, Task& task);

// ------------------------------------------------------------------------------------------------------------
// fs_weapons.cpp (engine.weapons)
// ------------------------------------------------------------------------------------------------------------

void process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w);

// ------------------------------------------------------------------------------------------------------------
// fs_towers.cpp (engine.towers)
// ------------------------------------------------------------------------------------------------------------

void advance_sequence(Tower& t, i64 slot);

}  // namespace fs
