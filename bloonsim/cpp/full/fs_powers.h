// Package 8 (wave 2): powers (match.powers.activate_power, engine.tasks.powers_tower / powers_track). State and
// static structs; the code is in fs_powers.cpp.
//
// Included by fs.h at one line, inside namespace fs, after fs_actions.h (TowerDefA) and before TowerSpec (which holds
// a PowSpec for a compiled power weapon). Filled by bloonsim/fast/powers.py compile_power_spec (the "power" entry of
// a spec pack, read by power_spec_from from fs_io.cpp data_add_spec).
#pragma once

// how the power is fired (bloonsim/fast/powers.py PW_* codes)
enum PowKind : int {
    PW_NONE = 0,
    PW_TOWER = 1,         // category Tower: powers_tower.fire_tower_power_tasks (no tower, origin (0, 0), no target)
    PW_TRACK_PLACED = 2,  // category Track, PlacementMode Tower: a transient power tower at the drop point
};

// A compiled power (TowerSpec::pw; the spec's weapon slot 0 is the power weapon, match.powers.power_weapon)
struct PowSpec {
    int name = -1;      // interned PowerDef.type_name
    int category = -1;  // interned "Tower" / "Track" / ...
    int kind = PW_NONE;
    bool legacy = false;          // powers_track.LEGACY_CONTEXT_POWERS: no task reference, no camo, no weapon target
    bool ignore_default = false;  // Rules TowerBoostIgnoreDefaultBehaviour: no FirePowerTasks
    int tower_type = -1;          // the power tower's type (PowerDef.tower_type or the power name)
    i64 seed = 1;                 // match.powers._power_tower_seed (default UnknownsConfig)
    // match.powers._track_power_placement_ok: the radius footprint of data.mask.mask_allows (has_fp false = the type
    // is not in GameData.towers: every placement is refused)
    bool has_fp = false;
    TowerDefA fp;
    bool has_pos = false;  // PowerDef.placement_position
    double pos_x = 0.0, pos_y = 0.0;
    std::vector<Val> roots;  // the weapon's root TaskSpec objects (private["task"] of a legacy projectile)
    // powers_track.power_context (non-legacy)
    bool has_launch = false;  // weapons.launch_position offset at rotation 0 (float32)
    double launch_dx = 0.0, launch_dy = 0.0;
    int target_mode = -1;     // weapon SelfTargetMode / tower TargetingMode (-1: no weapon target)
    double target_range = 0.0;  // weapons.weapon_range (no modifiers on a power tower)
    bool camo = false, ug = false;  // weapons.weapon_camo, weapons._underground_ok
};

struct Ctx;
struct PendingAction;
struct ActionRes;
struct Data;
struct TowerSpec;
void init_keys_powers();
bool power_spec_from(PyObject* spec_pack, TowerSpec* ts);  // the "power" entry of a spec pack (absent = not a power)
bool pw_native(const Data& d, int power);                  // a compiled native power spec exists
ActionRes pw_activate(Ctx& c, const PendingAction& a);     // match.powers.activate_power (native powers)
