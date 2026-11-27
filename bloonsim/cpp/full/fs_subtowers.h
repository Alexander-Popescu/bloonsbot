// Wave 2, package 7 (docs/simulator/cpp_resync_b.md section B7): sub-towers and abilities.
// State structs, task codes and the entry points; included by fs.h INSIDE `namespace fs` (after Val / Dict, before
// TaskNode / Tower / PendingAction, which embed or use these structs). The code is in fs_subtowers.cpp.
//
// Python reference: bloonsim/engine/subtowers.py (create_subtower, tick_lifetime), engine/towers.py (process_towers'
// pending join, tick_lifetime, _lifetime_runs, remove_tower), engine/abilities.py (use_ability: Overclock tap / pick,
// overclock_target_ok), engine/tasks/special.py (overclock_task, create_tower), engine/tasks/core.py
// (_random_fire_sub_tasks place_only / _placement_ok), engine/weapons.py (the target_screen tap branch, the
// ability_target pop, fire(count_shot=False)).
#pragma once

// TaskNode codes (bloonsim/fast/static.py TT_CREATE_TOWER / TT_OVERCLOCK)
enum SubTaskType : int { TT_CREATE_TOWER = 70, TT_OVERCLOCK = 71 };

// TaskNode.sub: the package-7 fields of a compiled node (static.py _node_pkg7 "sub" dict)
struct SubNode {
    // RandomFire with OnlyTargetPlacementLocations (core._random_fire_sub_tasks place_only)
    bool place_only = false;
    int place_type = -1;  // PlacementTowerType (interned), -1 = None (core._placement_ok: always true)
    // CreateTower (subtowers.create_subtower)
    int tower_type = -1;           // TowerType (interned); its specs are compiled by static.py (spec_for finds them)
    bool use_parent_level = false;  // UseParentTowerUpgradeLevel
    bool has_parent = false;        // HasParentTower (CCreateTowerTask +0x200)
    bool has_round_life = false;    // TowerLifetime -> round_lifetime_left = f32(TowerLifetime)
    double round_life = 0.0;
    bool has_life = false;  // the base spec's Duration > 0 -> lifetime_left = f32(Duration) (towers.create_tower)
    double life = 0.0;
};

// TowerState.lifetime_left (real time) / round_lifetime_left (TowerLifetime, round time)
struct SubSt {
    bool has_life = false;
    double life = 0.0;
    bool has_rlife = false;
    double rlife = 0.0;
};

namespace KS {  // interned by init_keys_sub
extern int pending_add, ability_target, target_screen, tap, open, bloon_round_reducer, CreateTower;
}

struct Ctx;
struct Side;
struct Tower;
struct TaskNode;
struct TCtx;
struct ColTask;
struct WeaponSt;
struct PendingAction;

void init_keys_sub();
// fs_towers.cpp process_tower: engine.towers.tick_lifetime; false when the tower expired (removed: do not touch it)
bool sub_tick_lifetime(Ctx& c, Side& side, Tower& t);
void sub_tick_round_lifetime(Side& side, Tower& t);  // towers.tick_round_lifetime
// fs_towers.cpp process_towers: flags["pending_add"] (skipped by the loop) and the join after it (flag dropped, draw sort)
bool sub_pending(const Tower& t);
void sub_join_pending(Ctx& c, Side& side);
// fs_tasks.cpp run_task: TT_CREATE_TOWER / TT_OVERCLOCK
void sub_run_task(Ctx& c, const TaskNode& node, TCtx& t);
// fs_collectables.cpp random_fire_sub_tasks: the OnlyTargetPlacementLocations retries (core._random_fire_sub_tasks)
void sub_place_search(Ctx& c, const TaskNode& n, TCtx& t, ColTask& st, double max_r, double ox, double oy,
                      double* offx, double* offy);
// fs_actions.cpp do_ability: a tower-targeted (OverclockTask) ability (abilities.use_ability begin=True); -2 = not
// tower-targeted (the caller begins firing as usual), -1 = applied, else the interned reject reason
int sub_use_ability(Ctx& c, const PendingAction& a, Tower& t, i64 slot);
// fs_weapons.cpp: the COOLDOWN branch's tap of a tower-targeted ability (target_screen "tap" -> "open", IDLE)
bool sub_tap_to_idle(WeaponSt& ws);
// fs_actions.cpp remove_tower: the BoostReducer flag (send_unlock_reducers -= 1) of engine.towers.remove_tower
void sub_on_remove(Ctx& c, const Tower& t);

// import / export hooks (fs_io.cpp)
bool sub_node_from(PyObject* d, TaskNode* n);      // the node pack's optional "sub" dict
bool sub_life_from(PyObject* o, Tower& t);         // tower tuple [22]: (lifetime_left|None, round_lifetime_left|None)
PyObject* sub_life_to(const Tower& t);
