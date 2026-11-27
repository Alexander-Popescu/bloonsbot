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
//   fs_modifiers.cpp   modifier stack, TowerModifier task (fire + live kinds), auras, IsFunctionallyEnabled
//                      (state structs in fs_modifiers.h, included by fs.h)
// Planned (wave 2): fs_status.cpp, fs_collectables.cpp, fs_aircraft.cpp, fs_powers.cpp, fs_actions.cpp. A new file
// declares its cross-file functions here and is added to fullsim.cpp.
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
static const i64 BF_PIERCE_ICE = 0x8, BF_PIERCE_ABSZERO = 0x10;  // status.BF_PIERCE_ICE (+0x2a0 Piercing, Ice-class)

// [C4b] force-inline a hot lambda / helper (keeps the captured locals in registers instead of a closure in memory)
#define FS_INLINE __attribute__((always_inline))
// [C4b] the sampler build (build_core.py --sample) keeps these kernels out of line so samples attribute to them
#ifdef FS_PROF_NOTIMERS
#define FS_SPLIT __attribute__((noinline))
#define FS_INLINE_SPLIT __attribute__((noinline))
#else
#define FS_SPLIT
#define FS_INLINE_SPLIT __attribute__((always_inline))
#endif

// [C4a] a bloon's position / distance was written after the grid build; [C4b] the row, its build cell and that cell's
// column are marked, so the scans keep their shortcuts in the cells that hold no moved row
static inline void grid_mark_moved(Grid& g, i64 row) {
    g.moved = true;
    if (row < 0 || (size_t)row >= g.rkey.size()) return;
    g.rmoved[(size_t)row] = 1;
    const int k = g.rkey[(size_t)row];
    g.cell_moved[(size_t)k] = 1;
    if (k < GRID_COLS * GRID_ROWS) g.col_moved[(size_t)(k / GRID_ROWS)] = 1;
}

static inline double heading_to(double x0, double y0, double x1, double y1) {
    return std::atan2(x1 - x0, -(y1 - y0));
}
static inline i64 clip_i(i64 v, i64 lo, i64 hi) { return v < lo ? lo : (v > hi ? hi : v); }
static inline i64 f2i(float f) {
    volatile float g = f;
    return (i64)g;
}
static inline bool contains(const std::vector<int>& v, int x) { return std::find(v.begin(), v.end(), x) != v.end(); }

// the game's float32 angle helpers (engine.aircraft / engine.projectiles; Python floats = doubles here, f32() where
// the reference rounds; libm calls on doubles as CPython's math module makes them)
static const double PI_F = 3.1415927410125732;       // f32(pi) @0x100b1205c
static const double TWO_PI_F = 6.2831854820251465;   // f32(2 pi) @0x100b1119c
static const double HALF_PI_F = 1.5707963705062866;  // f32(pi / 2) @0x100b1fd18
static const double TENTH_F = 0.10000000149011612;   // f32(0.1) @0x100b1a000

static inline double atan2_f(double y, double x) { return f32(std::atan2(y, x)); }        // aircraft._atan2
static inline double wrap_0_2pi(double a) { return a < 0.0 ? f32(a + TWO_PI_F) : a; }  // aircraft._wrap_0_2pi
static inline double rad_to_deg_f(double r) { return f32(f32(r * 180.0) / PI_F); }     // aircraft._rad_to_deg
// aircraft.angle_from_dir: RadToDeg(atan2 wrapped to [0, 2pi)) + 90
static inline double angle_from_dir(double dx, double dy) {
    return f32(rad_to_deg_f(wrap_0_2pi(atan2_f(dy, dx))) + 90.0);
}
// projectiles.vector_from_angle (GetVector2FromAngle(deg, 1) @0x1008d715a)
static inline void vector_from_angle(double deg, double* vx, double* vy) {
    double rad = f32(f32(deg / 180.0) * PI_F);
    *vx = f32(std::cos(rad));
    *vy = f32(std::sin(rad));
}
// weapons._world_add: local + d rounded on the world float32 grid (wo = the field origin coordinate)
static inline double world_add_w(double local, double d, double wo) {
    if (wo == 0.0) return f32(local + d);
    return f32(f32(f32(local + wo) + d) - wo);
}
// float(v) of a stored number (flags / private values)
static inline double val_num(const Val* v, double dflt) {
    if (!v) return dflt;
    if (v->t == Val::FLT) return v->f;
    if (v->t == Val::INT) return (double)v->i;
    if (v->t == Val::BOOL) return v->b ? 1.0 : 0.0;
    return dflt;
}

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
    // [package 3] a removed user tower (RandomFireState.user_tower: the pending task's counted reference); tctx_tower
    // returns it instead of looking `tower_id` up in side.towers
    Tower* tower_ptr = nullptr;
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
    // extra (TaskContext.extra): underground_ok, mark_id, mark_moab, dir = (dx, dy, heading) [verify1]
    bool ug_ok = false;
    bool has_mark = false;
    i64 mark_id = 0;
    bool has_mark_moab = false;
    i64 mark_moab = 0;
    bool has_dir = false;
    double dir_x = 0, dir_y = 0, dir_h = 0;
    ModSnap snap;  // modifier_snapshot (CWeapon::Fire's copy of the tower's stack; nullptr = empty)
    // [package 2] extra["inform_damage_amount"] (CRBELimitedProjectile::OnCollision -> InformDamageFromParentTask)
    bool has_inform = false;
    i64 inform_amount = 0;
    // [package 6+] TaskContext.projectile's private dict (its "gone_tower": a Bloons::gone index), nullptr outside a
    // projectile's collision / termination tasks
    const Dict* proj_priv = nullptr;
    // [package 8] extra["power"] (interned name, -1 = none) and the transient power tower (match.powers
    // _fire_power_tasks: kind "power", not in side.towers; tctx_tower returns it)
    int power = -1;
    Tower* ptower = nullptr;
    // [B-147] the counted owner of `ptower` (a live FireOverTime / ScreenWipe keeps the same power tower object)
    const std::shared_ptr<Tower>* psp = nullptr;
    bool mirror = false;  // extra["mirror"] (match.powers._fire_mirror_tasks: GiveCashForLeaks' paying copy)
    double wtr = HUGE_VAL;  // extra["weapon_target_range"] (powers_tower.fire_tower_power_tasks; inf = absent)
    // [C8-4] extra["rbe_money"] = float(rbe_cur) (CRBELimitedProjectile::Terminate @0x10038e23c: a Collectable child
    // gets MoneyRange = (cur, cur) before FireAt; collectables._values_at_fire)
    bool has_rbe_money = false;
    double rbe_money = 0;
    // [sim-lives-native] extra["lives_range_override"] = (lo, hi) (CApplyPlayerDamageTask sets the child
    // Collectable's LivesRange +0x248/+0x254 = (a, a) before FireAt; collectables._values_at_fire reads it before
    // LivesRange). Set by nobody yet: sim-cobra's PlayerDamage node sets it on the child's context.
    bool has_lives_range_override = false;
    double lives_range_override_lo = 0, lives_range_override_hi = 0;
};

// engine.projectiles.fire_direction: extra["dir"] while its heading is the context's heading, else the float32 unit
// vector of the heading (0 when there is none)
static inline void fire_direction(const TCtx& t, double* dx, double* dy) {
    if (t.has_dir && t.has_heading && std::fabs(t.dir_h - t.heading) < 1e-12) {
        *dx = t.dir_x;
        *dy = t.dir_y;
        return;
    }
    double h = t.has_heading ? t.heading : 0.0;
    *dx = f32(std::sin(h));
    *dy = f32(-std::cos(h));
}

bool is_frozen(const Data& d, const Bloons& b, i64 row);
i64 ice_piercing(const Data& d, const Bloons& b, i64 row);
i64 immunity_mask(const Data& d, const Bloons& b, i64 row);
bool task_can_damage_bloon(const Data& d, const Bloons& b, i64 row, int dtype);
HitResult apply_damage(Ctx& c, Side& side, i64 row, i64 amount, int dtype, bool can_pop_all, bool has_src, i64 src);

void run_task(Ctx& c, const TaskNode& node, TCtx& t);
Tower* tctx_tower(TCtx& t);
// [package 3] engine.weapons.with_fire_modifiers: ws.private["fire_modifiers"] entries due at this shot inserted at
// level 0 into the fire-time snapshot (the same snapshot when there are none)
ModSnap with_fire_modifiers(const ModSnap& snap, const WeaponSt& ws);
bool tower_rng_next(Ctx& c, TCtx& t, i64* out);
void add_live_task(Ctx& c, Side& side, Task&& task);

// ------------------------------------------------------------------------------------------------------------
// fs_projectiles.cpp (engine.projectiles)
// ------------------------------------------------------------------------------------------------------------

void ring_add(Bloons& b, i64 row, i64 hid);
void spawn_projectile(Ctx& c, const TaskNode& n, TCtx& t);
void process_projectile(Ctx& c, Side& side, Task& task);
void on_round_ended(Ctx& c, Side& side, Task& task);
// [package 2] movements: spec compile (fs_io node_from), private["mv"] import / export, the bloon events a Target
// movement observes (engine.projectiles.homing_event: kind 0 popped, 1 upgraded, 2 escaped; called from
// fs_bloons.cpp), SideState.homing import / export
bool move_node_from(PyObject* d, TaskNode* n);
bool mv_import(Projectile& p);
PyObject* proj_priv_to_py(const Projectile& p);
bool proj_term_on_tower_removed(const Projectile& p);  // bool(private.get("terminate_on_tower_removed"))
void proj_terminate(Ctx& c, Side& side, Task& task);  // engine.projectiles.terminate (CProjectile::Terminate)
void proj_priv_materialize(Projectile& p);  // [C4a] lazy private dict -> the full dict (for a key placed among them)
enum HomingEvent : int { HE_POPPED = 0, HE_UPGRADED = 1, HE_ESCAPED = 2 };
void homing_event(Ctx& c, Side& side, int kind, i64 bid, bool has_new, i64 new_bid);
bool homing_from_py(PyObject* o, Side& side);
PyObject* homing_to_py(const Side& side);
// engine.weapons.store_can_fire (CBloonStore::CanFire): drops dead bloons from ws.private["bloon_store"]
bool store_can_fire(const Data& d, Side& side, WeaponSt& ws, const WeaponSpec& w);

// ------------------------------------------------------------------------------------------------------------
// fs_weapons.cpp (engine.weapons)
// ------------------------------------------------------------------------------------------------------------

bool process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w);  // true: the wind-up fired
bool begin_firing(Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w);  // weapons.begin_firing
void fire(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w,
          bool count_shot = true);  // weapons.fire ([pkg7] count_shot=False: an Overclock pick)
// [pkg1+] weapons.fire_from_bloon (a weapon status effect's clone fire; src_status 0 = None)
bool fire_from_bloon(Ctx& c, Side& side, Tower& t, i64 slot, i64 row, u64 src_status);

// ------------------------------------------------------------------------------------------------------------
// fs_towers.cpp (engine.towers)
// ------------------------------------------------------------------------------------------------------------

void runnable_slots_into(Tower& t, const TowerSpec& ts, std::vector<i64>& out);  // [C4a] into `out`
// towers.run_weapon_slots (also the AIRCRAFT phase): run_fn(arg, slot) = one ProcessWeapon, 1 fired / 0 / -1 stop;
// `buf` a caller's scratch vector
void run_weapon_slots(Tower& t, const TowerSpec& ts, std::vector<i64>& buf, int (*run_fn)(void*, i64), void* arg);
void draw_weapon_sprites(Side& side, Tower& t, const TowerSpec& ts);

// ------------------------------------------------------------------------------------------------------------
// fs_aircraft.cpp (engine.aircraft, engine.subtowers aircraft phase; entry points in fs_aircraft.h) -- package 6
// ------------------------------------------------------------------------------------------------------------

namespace KAIR {  // interned by init_keys_air
extern int air, rotates_to_target, AircraftSpeed;
}
void air_set_rotation(Tower& a, double rot);  // aircraft.set_rotation (rotation_deg + facing)
// [p-pursuit] aircraft.on_bloon_upgraded: a pursuit target that regrew is replaced by the new bloon (fs_bloons.cpp
// do_regrow)
void air_on_bloon_upgraded(Side& side, i64 old_id, i64 new_id);

// ------------------------------------------------------------------------------------------------------------
// fs_actions.cpp ([C3] native tower actions: match.match._do_place / _do_upgrade / ..., engine.towers lifecycle,
// engine.placement, data.mask; entry points in fs.h)
// ------------------------------------------------------------------------------------------------------------

void init_keys_actions();
// [sim-chinook-ability] abilities.aircraft_ability_slots (fs_actions.cpp): an aircraft's ManuallyFired slots that
// UseAbility on its parent reaches (no RedeployTower root)
void aircraft_ability_slots(const TowerSpec& ts, std::vector<i64>& out);
int spec_for(const Data& d, int type_name, const std::vector<i64>& seq);  // static._spec_compiler, -1 = unsupported
void fire_placement_sequence(Ctx& c, Side& side, Tower& t, const TowerSpec& ts, const std::vector<i64>& seq);

// ------------------------------------------------------------------------------------------------------------
// fs_modifiers.cpp (engine.modifiers, powers_sabotage.functionally_enabled, the TowerModifier task)
// ------------------------------------------------------------------------------------------------------------

namespace KM {  // modifier stat names (interned by init_keys_mod)
extern int Cooldown, AbilityCooldown, FireDelay, TargetRange, CanTargetCamo, CanPopAllBloons, PoppingPower, Damage,
    FireCount, ProjectileLifetime, ProjectileCutOff, ProjectileSpeed, IsFunctionallyEnabled, CollectableMoney;
}
// modifiers.apply_stack over a stack (identity for an empty one): float32 x*a + b per pair, ints truncated per step
double mod_value(const ModList& mods, int stat, double base);
double snap_value(const ModSnap& s, int stat, double base);
bool mod_flag(const ModList& mods, int stat, bool base);
bool snap_flag(const ModSnap& s, int stat, bool base);
bool functionally_enabled(const Tower& t);
bool slot_enabled(const Tower& t, i64 slot);  // modifiers.slot_enabled (the weapon's +0x48)
ModSnap take_snapshot(const Tower& t);
void recombine_if_dirty(Ctx& c, Side& side, Tower& t);
void fire_tower_modifier(Ctx& c, const TaskNode& n, TCtx& t);
void process_tower_modifier_task(Ctx& c, Side& side, Task& task);
void process_round_duration(Ctx& c, Side& side, Task& task);
void end_upgrade_modifiers(Ctx& c, Side& side, i64 tower_id);
// CApplyTowerModifierTask's tower event handlers (modifiers.on_tower_spawned / on_tower_moved / on_tower_removed)
void on_tower_spawned(Ctx& c, Side& side, i64 tower_id);
void on_tower_moved(Ctx& c, Side& side, i64 tower_id);
void on_tower_removed(Ctx& c, Side& side, i64 tower_id);

// ------------------------------------------------------------------------------------------------------------
// fs_collectables.cpp (engine.collectables, tasks.special collectable / income_change / collect_collectables,
// tasks.core random_fire) -- wave 2 package 5
// ------------------------------------------------------------------------------------------------------------

void col_run_task(Ctx& c, const TaskNode& node, TCtx& t);    // TT_RANDOMFIRE / TT_COLLECTABLE / TT_INCOME_CHANGE / ...
void col_process_live(Ctx& c, Side& side, Task& task);       // TK_COLLECTABLE / TK_HOVER_COLLECT / TK_RANDOMFIRE
void col_on_round_end(Task& task);                           // engine.tasks.on_round_end, non-projectile kinds
// [package 3] fs_tasks.cpp: the OnlyTargetPathLocations branch of RandomFire's FireSubTasks (offset in/out; redraw =
// the next random point of the task's Lehmer stream)
void rf_path_search(Ctx& c, TCtx& t, double ox, double oy, double* offx, double* offy,
                    void (*redraw)(void*, double*, double*), void* arg);
// [package 3] fs_tasks.cpp: CBloonSpawnedEvent for the live BloonSpawnedEvent tasks (add_bloon's last step)
void on_bloon_spawned(Ctx& c, Side& side, i64 bid);
void bank_apply_interest(Ctx& c, Side& side, Tower& t);      // collectables.apply_bank_interest
// match.economy.add_cash for a non-income source ("collectable", "bank", ...): float64 cash, cash_<source> stat
double add_cash_source(Ctx& c, i64 player, double amount, int source);
// the player-action entry points (match.match _do_collect / HoverCollect / _do_withdraw); actions run on Python
// until package 0b (cpp-actions) wires them: returns as the Python functions
double col_collect_at(Ctx& c, i64 player, double x, double y);  // collectables.collect_at
double col_collect_ids(Ctx& c, i64 player, const std::vector<i64>& ids);  // [collects] collectables.collect_ids
bool col_hover_collect(Ctx& c, i64 player, double x, double y, bool claim);  // collectables.hover_collect
double bank_withdraw(Ctx& c, i64 player, i64 tower_id);           // collectables.withdraw_bank

// ------------------------------------------------------------------------------------------------------------
// fs_status.cpp (engine.status, engine.damage.apply_damage); Python conversion in fs_status_io.cpp
// ------------------------------------------------------------------------------------------------------------

StatusInst* st_find(Bloons& b, i64 row, u64 bit);
bool status_filter_ok(const StatusFilter& f, int type_name, u64 bits);
// engine.damage.apply_damage with a float amount and the DamageMultiplier status (apply_damage forwards here)
HitResult apply_damage_f(Ctx& c, Side& side, i64 row, double amount, int dtype, bool can_pop_all, bool has_src,
                         i64 src);
StatusTick tick_statuses(Ctx& c, Side& side, i64 row);
u64 regen_high_bits(Side& side, i64 row);
float regrow_rate(Side& side, i64 row, u64 high_bits = 0, bool split = false);
bool needs_interleave(const Bloons& b);
void status_on_delete(Ctx& c, Side& side, i64 row);
// [misdir] CBloon::RemoveStatusEffect(mask), status.set_bloon_flags, the Misdirection marker (TransferGame)
void status_remove_mask(Ctx& c, Side& side, i64 row, u64 mask);
void status_set_flags(Bloons& b, i64 row, i64 on, i64 off);
void status_add_misdirection(Bloons& b, i64 row);
// [misdir] special._transfer_bloon (fs_bloons.cpp): the row moves from `src` to `dst` as Add(b, false, false) puts it
// there, at the screen point (wx, wy); returns its new id, *ax / *ay = the start of its new path (screen)
i64 transfer_bloon(Ctx& c, Side& src, i64 row, Side& dst, double wx, double wy, double* ax, double* ay);
void status_on_pop(Ctx& c, Side& side, i64 prow, const std::vector<i64>& child_ids, bool del);
void status_on_regrow(Ctx& c, Side& side, i64 old_row, i64 new_row);
void status_remove_on_pop(Side& side, const std::vector<i64>& child_ids);
bool status_mld_kill(const Bloons& b, i64 row, bool* has_mld, bool* has_rbe);
// CTowerRemovedEvent: the tower layer snapshots the removed tower once (GoneTower, shared with its tasks) and
// notifies the statuses
int status_make_gone_tower(Side& side, const Tower& t, double placement_radius);
void status_on_tower_removed(Ctx& c, Side& side, i64 tower_id, int gone_idx);
bool apply_status(Ctx& c, Side& side, i64 row, const StatusSpec& sp, bool has_src, i64 src, i64 player,
                  bool snapshot_can_pop_all, int gone_idx);
void do_status_task(Ctx& c, const TaskNode& node, TCtx& t);  // run_task TT_STATUS
std::shared_ptr<const StatusParams> boost_params(int source, i64 modifier_id);
// fs_status_io.cpp
// [package 8] status._filter_ok's view of a TargetingFilter object (false = a shape it cannot evaluate exactly)
bool status_filter_from_py(PyObject* flt, StatusFilter* f, bool* has);
bool status_spec_from_py(PyObject* params, StatusSpec* out);
bool status_from_py(PyObject* tup, StatusInst* st, Bloons& b, std::vector<std::pair<PyObject*, int>>& memo);
PyObject* status_to_py(const StatusInst& st, const Bloons& b, std::vector<PyObject*>& cache);

}  // namespace fs
