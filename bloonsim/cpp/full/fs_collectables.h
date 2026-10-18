// Wave 2, package 5 (docs/simulator/cpp_resync_b.md section B7): collectables, the Monkey Bank, RandomFire,
// IncomeChange and CollectCollectables. State structs and the import / export hooks; included by fs.h (before
// TaskNode / Tower / Task, which embed these structs). The code is in fs_collectables.cpp.
//
// Python reference: bloonsim/engine/collectables.py, engine/tasks/special.py (collectable, income_change,
// collect_collectables), engine/tasks/core.py (random_fire, live_random_fire), match/economy.py (add_cash).
//
// Included by fs.h INSIDE `namespace fs` (after Val / Dict, before TaskNode), so it opens no namespace itself.
#pragma once

// task-node codes of this package (fs.h TaskType; bloonsim/fast/static.py TT_* constants)
enum ColTaskType : int { TT_RANDOMFIRE = 50, TT_COLLECTABLE = 51, TT_INCOME_CHANGE = 52, TT_COLLECT_COLLECTABLES = 53 };
// live-task kinds of this package (fs.h TaskKind)
enum ColTaskKind : int { TK_COLLECTABLE = 50, TK_HOVER_COLLECT = 51, TK_RANDOMFIRE = 52 };

// compiled parameters of the four task types (bloonsim/fast/static.py _c_collectable / _c_randomfire / ...)
struct ColNode {
    // Collectable (engine.collectables.fire_collectable / _values_at_fire / _spawn_motion)
    double money_lo = 0, money_hi = 0;        // f32(MoneyRange)
    bool has_inc = false;
    double inc_lo = 0, inc_hi = 0;            // f32(MoneyRangeIncreasePerRound)
    double lives_lo = 0, lives_hi = 0;        // f32(LivesRange or (0, 0))
    double income_mul = 1.0;                  // f32(rules.collectable_income_mul)
    double money_multiplier = 1.0;            // float(MoneyMultiplier)
    bool bank = false, auto_collect = false;
    double duration = -1.0, collection_radius = 0.0;  // f32
    double speed = 0.0, speed_decay = 1.0;            // f32 (speed 0 unless a Forward movement)
    bool keep_on_screen = false, gives_cash_when_expired = false, limit_health = false, click_only = false;
    bool has_mv_dir = false;
    double mv_dir0 = 0, mv_dir1 = 0;           // f32(Movement.Direction)
    double lives_multiplier = 1.0, bonus_manual = 0.0;  // f32
    bool remove_on_round_end = false;          // params RemoveOnRoundEnd (engine.tasks.on_round_end)
    Val params;                                // CollectableState.params (deep: fresh containers on export)
    // RandomFire (engine.tasks.core.random_fire / _random_fire_sub_tasks)
    double rf_range = 10.0;                    // f32(Range)
    double wait_lo = 0, wait_hi = 0;           // float(WaitTimeRange)
    bool full_range = false, target_is_origin = false;
    double min_range = 0.0;                    // float(MinimumRange or 0)
    bool path_only = false;                    // [package 3] OnlyTargetPathLocations (fs_tasks.cpp rf_path_search)
    bool rf_urm = false;                       // UseRangeModifier (package 4: Mod.TargetRange on the snapshot)
    // IncomeChange (engine.tasks.special.income_change)
    double ic_lo = 0, ic_hi = 0, ic_mul = 1.0, bim = 1.0;
    // CollectCollectables (engine.collectables.fire_collect_collectables)
    double cc_range = 0, cc_speed = 0, cc_delay = 0;  // f32
};

// live state of a collectable / hover_collect / randomfire task (one struct; `Task::kind` says which fields count)
struct ColTask {
    i64 id = 0, owner_tower = 0, owner_player = 0;
    // task reference (collectable, randomfire): spec index, weapon slot, path; node = the task's TaskNode
    int spec = -1;
    i64 ref_slot = 0;
    std::vector<int> path;
    const struct TaskNode* node = nullptr;
    bool has_weapon_slot = false;
    i64 weapon_slot = 0;
    // collectable (engine.collectables.CollectableState)
    double x = 0, y = 0, value = 0, money_multiplier = 1.0;
    bool gives_lives = false;
    double elapsed = 0, duration = 15.0, collection_radius = 50.0, speed = 0, heading = 0;
    double speed_decay = 1.0;
    bool keep_on_screen = false, gives_cash_when_expired = false;
    i64 lives = 0;
    double lives_multiplier = 1.0;
    bool limit_health = false;
    double bonus_manual = 0.0;
    bool click_only = false;
    double dir_x = 0, dir_y = 0;
    bool uncollected = true, moving = true;
    // hover_collect (engine.collectables.HoverCollectState): target pickup, cursor / end point, delay, pull speed
    i64 target = 0;
    double cx = 0, cy = 0, delay = 0;
    bool follows_cursor = true;
    bool remove_on_round_end = false;
    // randomfire (engine.tasks.core.RandomFireState): origin, rf dict, wait, target
    double ox = 0, oy = 0;
    i64 lehmer = 1;
    bool path_only = false, place_only = false, full_range = false;
    bool has_rf_target = false;
    i64 rf_target = 0;
    double wait = 0;
    bool has_target = false;  // target_bloon (CLEAN_TARGETS clears it)
    i64 target_bloon = 0;
    bool can_hit_camo = false;
    ModSnap snap;  // randomfire: RandomFireState.modifier_snapshot (package 4)
    // [package 3] RandomFireState.user_tower: the removed owner (engine.towers.remove_tower), shared by every pending
    // RandomFire of that tower like the Python object (nullptr = None)
    std::shared_ptr<struct Tower> user_tower;
};

// engine.collectables.BankState (TowerState.bank)
struct BankSt {
    bool present = false;
    double balance = 0, max_money = 0, interest_multiplier = 1.0, last_round_end_balance = 0;
};

// bank parameters of a weapon (the weapon with MaxMoney: WeaponSpec)
struct BankParams {
    bool has_max_money = false;
    double max_money = 0, interest_multiplier = 1.0;  // float(MaxMoney), float(InterestMultiplier or 1.0)
};

struct Data;
struct State;
struct Task;
struct Tower;
struct Side;
struct Ctx;

// import / export hooks (fs_io.cpp)
bool col_node_from(PyObject* d, struct TaskNode* n);      // the node fields of the four task types
bool col_weapon_from(PyObject* d, BankParams* b);         // the weapon pack's "bank": None | (MaxMoney, Interest)
bool col_bank_from(PyObject* o, Tower& t);                // None | (balance, max_money, interest, last_balance)
PyObject* col_bank_to(const Tower& t);
bool col_task_from(const Data& d, PyObject* o, Task& task);  // ("collectable" | "hover_collect" | "randomfire", ...)
PyObject* col_task_to(const Data& d, const Task& task);
