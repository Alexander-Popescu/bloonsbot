// Wave 2, package 3 (remaining task types, docs/simulator/cpp_resync_b.md section B7): the task-node fields and the
// live-task state of the task types ported in fs_tasks.cpp. Included by fs.h (inside namespace fs, after Val / Filter).
//
// Codes 30+ are package 3's (bloonsim/fast/static.py TT3_* / TK3_*), so the other packages' codes never collide.
#pragma once

// TaskNode codes (the run_task registry in fs_tasks.cpp; static.py NODE_COMPILERS)
enum TaskType3 : int {
    TT_TIMERFIRE = 30,   // TimerFire (live "timerfire")
    TT_CHAIN,            // ChainTasks (live "chain")
    TT_REMOVE_STATUS,    // RemoveStatusEffect (fs_status.cpp remove_status_named); RandomFire is package 5's TT_RANDOMFIRE
    TT_RAY,              // RayIntersect (binary geometry)
    TT_ENABLE_SLOT,      // EnableWeaponSlot
    TT_RESTORE_AMMO,     // RestoreAmmo
    TT_EFFECT_SUB,       // Effect with sub-tasks (live "effect")
    TT_DAMAGE_SPREAD,    // DamageSpread (First Strike; the MultiLayerDamage overkill spec in TaskNode::status)
    TT_TRAP,             // TrapBloon (Bloon Trap)
    TT_SACRIFICE,        // Sacrifice (Temple of the Monkey God; live "sacrifice")
    TT_SPAWN_EVENT = 45, // BloonSpawnedEvent (Sabotage Supply Lines; live "bloon_spawned_event"; 40 = TT_TOWER_MODIFIER)
    TT_CHANGE_SUBTASK = 46,    // [C8-5] ChangeSubtaskEnabled (Heli x/4 Support Chinook crates; WeaponSt::disabled_tasks)
    // [sim-cobra] the Cobra's player-level tasks (engine.tasks.special)
    TT_BLOON_ADJUSTMENT = 47,  // BloonAdjustment (flags["bloon_adjustment"] += 1: the opponent's natural spawns)
    TT_BOOST_REDUCER = 48,     // BoostReducer (flags["boost_reducer"] / ["bloon_round_reducer"]: power cooldowns, sends)
    TT_PLAYER_DAMAGE = 49,     // PlayerDamage (the lives / cash crate and the "player_damage" net message)
    TT_TRANSFER_GAME = 55,     // TransferGame (50-53: fs_collectables.h) (Cobra x/4 Misdirection; live "transfer_game")
};
// live-task kinds besides TK_PROJECTILE (engine.tasks.LIVE_PROCESSORS)
enum TaskKind3 : int {
    TK_TIMER = 30,  // TimerState kind "timer" (MultiFire ShotDelay)
    TK_TIMERFIRE,   // TimerState kind "timerfire"
    TK_EFFECT,      // TimerState kind "effect"
    TK_AOE,         // AoeState (AreaOfEffect Duration > 0)
    TK_CHAIN,       // ChainState
    TK_SACRIFICE,   // SacrificeState (engine.tasks.special; no task reference)
    TK_SPAWN_EVENT, // SpawnEventState (engine.tasks.special, kind "bloon_spawned_event")
    TK_TRANSFER,    // TransferState (engine.tasks.special, kind "transfer_game"; no task reference)
    // (RandomFireState: package 5's TK_RANDOMFIRE, fs_collectables.h)
};

// per-node parameters of the package-3 task types (TaskNode::x)
struct NodeExt3 {
    double shot_delay = 0.0;  // MultiFire: float(ShotDelay or 0)
    double duration = 0.0;    // AreaOfEffect: float(Duration or 0)
    // TimerFire
    i64 tf_loops = 0;          // NumLoops when Loops, else 0
    double tf_delay = 1.0;     // f32(TimeDelay, 1.0)
    double tf_remaining = 1.0; // f32(InitialTime) when present, else tf_delay
    // ChainTasks (NumPersists: TaskNode::num_persists)
    i64 num_jumps = 0;
    double chain_cutoff = 0.0;  // float(CutOffDistance)
    // (RandomFire: TaskNode::col, fs_collectables.h)
    // EnableWeaponSlot / RestoreAmmo
    i64 slot_index = 0;  // & 0xFFFFFFFF
    bool has_slot_index = false, enable = true, round_robin = false, proxied = false;
    i64 ammo_amount = 0;
    // RayIntersect: float(the weapon's TargetRange) (the range without a tower; with one: weapon_range)
    double ray_range = 0.0;
    // TrapBloon
    bool removes_bloon = false;
    // RemoveStatusEffect: STATUS_FLAGS[Status] (0 = an empty Status: no-op)
    i64 rs_bit = 0;
    // BloonSpawnedEvent: f32(Duration) (its TargetingFilter: TaskNode::filter)
    double se_duration = 0.0;
    // Sacrifice: engine.tasks.special.SACRIFICE_CATEGORY (the thresholds / animation end are fs_tasks.cpp constants,
    // checked against the Python ones by static.py _c_sacrifice)
    std::vector<std::pair<int, i64>> sac_cats;  // interned tower type -> category (else 3)
    // Effect with sub-tasks (engine.tasks.core.effect_with_tasks, computed in Python)
    bool fx_has_duration = false;
    double fx_duration = 0.0;  // f32(Duration) or 0
    bool fx_use_direction = false;
    i64 fx_loops = 1;
    bool fx_has_stage = false;
    double fx_stage = 0.0, fx_anim_end = 0.0;
    // [C8-5] ChangeSubtaskEnabled: int(ToEnable), int(ToDisable) (root-task indices of the firing weapon)
    std::vector<int> to_enable, to_disable;
    // [sim-cobra] BoostReducer: special._BOOST_FLAGS[Boost] (1 Tower, 2 Bloon, 4 BloonRound, 0 other), f32(Amount);
    // PlayerDamage: Amount, MinHealth (& 0xFFFFFFFF). Read by fs_io.cpp node_from for those codes only
    i64 br_kind = 0;
    double br_amount = 0.0;
    i64 pd_amount = 0, pd_min_health = 0;
    // TransferGame: f32(CooldownTimes[type]) per type_idx, -1 = no key (static.py _c_transfer_game "tg_cd")
    std::vector<double> tg_cd;
};

// ChainState.nodes entry {"timer" (numpy float32), "jumps", "x", "y", "lines"}
struct ChainNode {
    double timer = 0.0;
    i64 jumps = 0;
    double x = 0.0, y = 0.0;
    i64 lines = 0;
};

// The state of a package-3 live task (Task::l): the fields of engine.tasks.core TimerState / AoeState / ChainState
// that the C++ engine models (spec None: the bridge refuses embedded specs).
struct LiveTask {
    i64 id = 0, owner_tower = 0, owner_player = 0;
    int spec = -1;  // task_ref = (weapon ref of spec `spec` slot ref_slot, path)
    i64 ref_slot = 0;
    std::vector<int> path;
    const TaskNode* node = nullptr;  // the node at path
    bool can_hit_camo = false;
    bool has_slot = false;
    i64 weapon_slot = 0;
    bool remove_on_round_end = false;
    ModSnap snap;  // modifier_snapshot (the firing context's fire-time stack; nullptr = ())
    double ox = 0.0, oy = 0.0;  // origin (timer / chain), x / y (aoe)
    // TimerState (timer / timerfire / effect)
    double delay = 0.0, elapsed = 0.0;  // aoe: elapsed too
    std::vector<int> indices;
    i64 loops_left = 1;
    bool has_heading = false;
    double heading = 0.0;
    bool has_target = false;
    i64 target_bloon = 0;
    bool has_tp = false;
    double tpx = 0.0, tpy = 0.0;
    bool has_hit = false;
    i64 hit_bloon = 0;
    bool ug_ok = false;
    bool has_child_dir = false;
    double cdx = 0.0, cdy = 0.0, cdh = 0.0;
    // TimerState.effect (kind "effect"): {"has_duration", "anim_t", "loops", "stage", "anim_end"}
    bool has_effect = false, e_has_duration = false, e_has_stage = false, e_has_anim_end = false;
    double e_anim_t = 0.0, e_stage = 0.0, e_anim_end = 0.0;
    i64 e_loops = 0;
    // AoeState
    double duration = 0.0;
    // ChainState
    i64 chain_id = 0;
    std::vector<ChainNode> nodes;
    std::vector<i64> lit;
    std::vector<std::pair<double, double>> lines;  // lines id (0..n-1, insertion order) -> last point
    i64 cstate = 0;
    double linger = 0.0;
    // SacrificeState: totals (u32 per category), elapsed (above); node = the Sacrifice node (constants)
    std::vector<i64> totals;
    // SpawnEventState: remaining (f32), count (CBloonSpawnedEventWeaponTask +0x1f0, starts at -1); origin = ox / oy
    double remaining = 0.0;
    i64 count = -1;
    // TransferState: the bloon (target_bloon) on field bside; pos (px, py), target (tpx, tpy), arrival (ox, oy):
    // screen points; transferred (task +0x210)
    i64 bside = 0;
    double px = 0.0, py = 0.0;
    bool transferred = false;
    // [package 8] `spec`: the embedded TaskSpec (TaskNode::obj) of a task fired without a reference (a power weapon
    // fired with task_ref ((), path)); NONE otherwise
    Val emb;
};
