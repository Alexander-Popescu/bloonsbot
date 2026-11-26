// Package 4 (wave 2): the tower modifier stack (engine.modifiers), its state structs. Included by fs.h (after the
// dynamic values, before the task nodes / towers / tasks that hold them); the logic is in fs_modifiers.cpp.
//
// Python reference: bloonsim/engine/modifiers.py (ModifierInstance, TowerModifierTask, apply_stack / apply_flag,
// fire_tower_modifier, process_tower_modifier_task, combine_auras, recombine_if_dirty),
// engine/tasks/powers_sabotage.py (functionally_enabled, on_modifier_task_process), engine/tasks/powers_economy.py
// (RoundDurationState / live_round_duration). docs/simulator/cpp_resync_b.md rows B-50..B-56, B-130.
#pragma once

namespace fs {

// One stat of a TowerModifier's "Modifier" dict, as engine.modifiers.parse_modifier_values keeps it: (a, b) with the
// Python types of the JSON values (a non-pair value v is kept as (v, v)). The digest walks a and b as they are.
struct ModPair {
    int stat = -1;                // interned stat name (dict key)
    Val a, b;                     // the tuple's elements (deep values)
    bool flag = false;            // modifiers._is_flag_pair: a or b is a bool
    double fa = 0.0, fb = 0.0;    // float(a), float(b) for numbers (bools as 0 / 1), 0 otherwise
    bool ba = false, bb = false;  // bool(a), bool(b)
};
// {stat: (a, b)} in dict insertion order (immutable once built; shared by a task and its ModifierInstances)
struct ModValues {
    std::vector<ModPair> pairs;
    const ModPair* get(int stat) const {
        for (auto& p : pairs)
            if (p.stat == stat) return &p;
        return nullptr;
    }
};
using ModValuesRef = std::shared_ptr<const ModValues>;

// engine.modifiers.ModifierInstance (never mutated after creation: snapshots share them)
struct ModInst {
    i64 iid = 0;    // insertion_id
    i64 level = 0;  // PriorityLevel
    std::string source;
    ModValuesRef values;
    bool is_aura = false, term_upg = false, term_tgt = false;
    Dict params;  // always {} in the reference; carried for the digest
    bool has_task = false;
    i64 task_id = 0;
};
using ModRef = std::shared_ptr<const ModInst>;
using ModList = std::vector<ModRef>;               // TowerState.modifiers (level, insertion id order)
using ModSnap = std::shared_ptr<const ModList>;    // a fire-time snapshot (nullptr = the empty tuple)

// TowerModifierTask.tower_filter as engine.modifiers._tower_filter_ok reads it (Include / Exclude TowerType and
// TowerMinPath: CreateUpgradeLevelMaskForMinUpgrades masks)
struct TowerFilter {
    bool has_inc = false, has_exc = false;
    std::vector<int> inc, exc;  // interned type names
    bool has_mp_inc = false, has_mp_exc = false;
    u32 mp_inc = 0, mp_exc = 0;
};

// A compiled TowerModifier task node (bloonsim/fast/static.py _c_tower_modifier)
struct ModNodeSpec {
    i64 level = 0;
    bool has_duration = false;
    double duration = 0.0;  // f32(Duration) (> 0)
    ModValuesRef values;
    double range = 0.0;  // f32(Range)
    bool target_is_wto = false;  // TargetIsWeaponTaskOrigin
    bool apply_to_user = false;  // ApplyToUserTower (default UnknownsConfig.apply_to_user_tower_default = False)
    bool replaces_level = false, stackable = true, term_upg = false, term_tgt = false, modify_new = true;
    bool modify_moving = true;  // ModifyMovingTowers (default true)
    i64 persists = -1;          // NumPersists (ctor -1)
    i64 round_duration = 0;     // [package 8] RoundDuration (> 0: powers_economy.attach_round_duration)
    Val tower_filter;  // dict(TargetingFilter or {})
    TowerFilter flt;
};

// engine.modifiers.TowerModifierTask (live kind "tower_modifier")
struct ModTask {
    i64 id = 0, owner_player = 0;
    int source_name = -1;
    bool has_src = false;
    i64 source_tower = 0;
    i64 level = 0;
    ModValuesRef values;
    double range = 0.0;
    Val origin;  // tuple (x, y) as the reference built it
    double ox = 0.0, oy = 0.0;
    bool has_duration = false;
    double duration = 0.0, elapsed = 0.0;
    bool is_aura = false, use_range_modifier = false, replaces_level = false, stackable = true;
    bool term_upg = false, term_tgt = false, modify_new = false, apply_to_user = false;
    Val tower_filter;  // dict
    TowerFilter flt;
    bool has_slot = false;
    i64 weapon_slot = 0;
    std::vector<i64> task_path;
    i64 created_upgrades = 0;
    int created_targeting = -1;  // interned str
    int power = -1;              // interned str, -1 = None
    std::vector<std::pair<i64, i64>> targets;  // (tower id, insertion id)
    double range_now = 0.0;  // +0x3f0: the modified Range (FireAt, then each CTowerModifierApplied of the user tower)
    bool modify_moving = false, src_enabled = true, target_is_wto = false;
    i64 persists = -1;  // NumPersists +0x244: AddModifier does nothing at 0, counts down while > 0
};

// engine.tasks.powers_economy.RoundDurationState (live kind "tower_modifier_round_duration")
struct RoundDurTask {
    i64 id = 0, modifier_task = 0, end_round = 0;
    int power = -1;  // interned str
    bool remove_on_round_end = false;
};

// a deep-copying owning pointer (live-task payloads that only some Task kinds carry)
template <class T>
struct Box {
    std::unique_ptr<T> p;
    Box() = default;
    Box(const Box& o) : p(o.p ? new T(*o.p) : nullptr) {}
    Box& operator=(const Box& o) {
        if (this != &o) p.reset(o.p ? new T(*o.p) : nullptr);
        return *this;
    }
    Box(Box&&) noexcept = default;
    Box& operator=(Box&&) noexcept = default;
    T* operator->() { return p.get(); }
    const T* operator->() const { return p.get(); }
    T& operator*() { return *p; }
    const T& operator*() const { return *p; }
    explicit operator bool() const { return (bool)p; }
    void make() { p.reset(new T()); }
};

// io (fs_modifiers.cpp; called by fs_io.cpp)
struct TaskNode;
struct Task;
struct Data;
bool mods_from(PyObject* o, ModList* out);
PyObject* mods_to(const ModList& m);
bool modsnap_from(PyObject* o, ModSnap* out);
PyObject* modsnap_to(const ModSnap& s);
bool modnode_from(PyObject* d, TaskNode* n);
bool modtask_from(PyObject* o, Task& task);  // a ("tower_modifier" | "tower_modifier_round_duration", ...) pack
PyObject* modtask_to(const Task& task);
void init_keys_mod();

}  // namespace fs
