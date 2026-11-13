// [C3] Native tower actions (fs_actions.cpp): static tables and per-spec lifecycle data.
//
// Included by fs.h at one line, inside namespace fs, before TowerSpec / Data (which embed these structs). Filled by
// bloonsim/fast/static.py: build_pack()["actions"] (tower table, rules, target mode names), compile_spec()["life"]
// (TowerLife), ensure_map() -> Data.add_mask (MaskData), data_for() -> Data.set_spec_compiler.
#pragma once

// GameData.towers[type]: prices, legal combos, engine.placement.footprint_of
struct TowerDefA {
    int name = -1;
    double base_cost = 0.0;
    std::vector<double> prices[2];                 // upgrade_prices[path][tier - 1]
    std::vector<std::pair<i64, i64>> combos;       // legal_combos
    bool in_water = false, on_land = false, on_path = false, anywhere = false, can_be_overlapped = false,
         use_radius = false;
    double radius = 0.0, w = 0.0, h = 0.0;         // data.mask.Footprint (Python floats)
};

struct ActRules {
    double price_modifier = 1.0, round_price_modifier = 0.0, sell_price_modifier = 0.0, round_sell_price_modifier = 0.0;
    bool compound_round_price = false, can_upgrade_towers = true, can_sell_any_towers = true;
    bool should_allow_monkey_farmer = false;  // LobbyRules.ShouldAllowMonkeyFarmer (match.farmer_refusal)
    i64 max_upgrade_path1 = -1, max_upgrade_path2 = -1;
};

// data.mask.Mask of one map side (raw 4-bit values, row-major height x width)
struct MaskData {
    int map_name = -1, side_name = -1;
    i64 width = 0, height = 0;
    std::vector<u8> px;
    // engine.placement.route_segments (ax, ay, bx, by per segment) and UnknownsConfig.track_power_route_eps (< 0: off)
    std::vector<double> route_segs;
    double route_eps = -1.0;
    int at(i64 x, i64 y) const { return px[(size_t)(y * width + x)]; }
};

struct ActData {
    std::vector<TowerDefA> towers;
    std::unordered_map<int, int> tower_index;  // interned type name -> towers index
    ActRules rules;
    std::vector<int> target_modes;             // constants.TARGET_MODE_FLAGS keys
    std::vector<MaskData> masks;
    PyObject* spec_compiler = nullptr;         // owned: (type, seq) -> spec index or -1 (static._spec_compiler)
    ActData() = default;
    ActData(const ActData&) = delete;
    ActData& operator=(const ActData&) = delete;
    ~ActData() { Py_XDECREF(spec_compiler); }
    const TowerDefA* tower(int name) const {
        auto it = tower_index.find(name);
        return it == tower_index.end() ? nullptr : &towers[(size_t)it->second];
    }
    const MaskData* mask(int map_name, int side_name) const {
        for (auto& m : masks)
            if (m.map_name == map_name && m.side_name == side_name) return &m;
        return nullptr;
    }
};

// compile_spec()["life"]: what create_tower / apply_upgrade / SetTargeting read from the resolved tower
struct TowerLife {
    bool native = true;              // "reason" empty
    int reason = -1;                 // interned reason text
    int targeting = -1;              // initial target mode (tower field, base raw, "First")
    bool has_tf_mode = false;        // ResolvedTower.tower_fields["TargetingMode"]
    int tf_mode = -1;
    std::vector<int> avail;          // tower_fields["AvailableTargetModes"]
    std::vector<int> allowed;        // match.allowed_target_modes (default UnknownsConfig)
    std::vector<i64> placement_seq;  // PlacementFiringSequence
    bool rotates = true;             // RotatesToTarget
    bool has_aura = false;
    std::vector<i64> swapped_last;
    std::vector<u8> active_slots;
    bool sets_target_mode = false;   // the last upgrade's TowerUpgrade has a TargetingMode
    double placement_radius = 0.0;   // tower_field PlacementRadius (GoneTower)
    std::vector<std::pair<bool, i64>> new_ammo;  // per slot: TotalAmmo-gated -> RemainingAmmo / TotalAmmo
    bool slot_active(i64 slot) const { return slot < (i64)active_slots.size() ? active_slots[(size_t)slot] != 0 : true; }
};

struct Data;
struct TowerSpec;
struct PendingAction;
bool actions_data_from_pack(PyObject* pack, Data* D);      // build_pack()["actions"]
bool life_from(PyObject* spec_pack, TowerSpec* ts);         // compile_spec()["life"]
bool data_add_mask(Data* D, PyObject* args);                // Data.add_mask(map, side, w, h, bytes[, segs, eps])
bool pending_extra_from(PyObject* extra, PendingAction* a);  // bridge.pending_pack()[9] (tower action arguments)
