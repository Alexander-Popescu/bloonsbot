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
    PW_SABOTAGE = 3,      // category Sabotage: a "sabotage_power" message; on arrival the tasks on the victim's field
    PW_ECONOMY = 4,       // TargetingSide Self, InstantUse: _fire_power_tasks on the caster's field (no tower)
    PW_ECO_OPP = 5,       // Economy, TargetingSide Opponent: a "power_effect" message + the caster-side mirror tasks
};

// task-node codes of this package (fs.h TaskType; bloonsim/fast/static.py TT_PW_*)
enum PwTaskType : int {
    TT_PW_PROFILE = 80,  // DisableUIFeature / AddCashMult / UITowerCostMult (powers_sabotage.sabotage_profile_task)
    TT_PW_INCOME = 81,   // IncomeChange with MoneyPerRound / CopyOpponentsEco (powers_economy.eco_income_change)
    TT_PW_MONEY = 82,    // MoneyChange (powers_economy.money_change)
    TT_PW_IOT = 83,      // IncomeOverTime (powers_economy.income_over_time)
    TT_PW_CPP = 84,      // GrantCashPerPop (powers_economy.grant_cash_per_pop)
    TT_PW_CFL = 85,      // GiveCashForLeaks (powers_economy.give_cash_for_leaks)
    TT_PW_BURST = 86,    // WeaponBurstFire (powers_economy.weapon_burst_fire)
    TT_PW_SPAWN = 87,    // ApplyBloonSpawnModifier (engine.tasks.powers.apply_bloon_spawn_modifier; Budget Bloons)
    TT_PW_STATUS = 88,   // StatusEffect TargetAll / ApplyOnSpawn / ApplyForDuration (powers_tower.fire_status_effect)
    // [B-147] the track powers' own task types (engine.tasks.powers_track; children run, unlike the codes above)
    TT_PW_PATHPOINT = 89,  // CreateAtPathPoint (Shield): the children at each MapSide::shield point
    TT_PW_FOT = 90,        // FireOverTime (Lightning Bolts): live "fireovertime"
    TT_PW_WIPE = 91,       // ScreenWipe (Juggerlanche): live "screenwipe"
};
// TT_PW_STATUS kinds (bloonsim/fast/static.py PS_*): powers_tower.apply_power_status
enum PwStatusKind : int { PS_GENERIC = 0, PS_DMG_MULT = 1, PS_TIMED_MLD = 2 };
struct Filter;
struct StatusSpec;
struct Tower;
struct TaskNode;
struct SmCache;  // fs_powers.cpp: SpawnModifier::cache (powers_bloon.apply_at_spawn's reads of the params)
// live-task kinds of this package (fs.h TaskKind; [C10-6] Task::id() reads Task::pw->id for these kinds)
enum PwTaskKind : int {
    TK_PW_PROFILE = 80,  // "sabotage_profile"
    TK_PW_IOT = 81,      // "income_over_time"
    TK_PW_CPP = 82,      // "cash_per_pop"
    TK_PW_CFL = 83,      // "cash_for_leaks"
    TK_PW_STATUS = 84,   // "status_on_spawn" (powers_tower.StatusTaskState)
    TK_PW_FOT = 85,      // "fireovertime" (powers_track.FireOverTimeState)
    TK_PW_WIPE = 86,     // "screenwipe" (powers_track.ScreenWipeState)
};
inline bool pw_task_kind(int k) { return k >= 80 && k < 90; }

// a compiled power-only task node (bloonsim/fast/static.py _node_powers; the fields of its type)
struct PwNode {
    int code = -1;                // TT_PW_*
    int task_type = -1;           // interned TaskSpec.type
    double duration_time = 0.0;   // f32(DurationTime) (profile default 0, GiveCashForLeaks default 1.0)
    i64 duration_round = 0;       // int(DurationRound or 0)
    bool disable_abilities = false, disable_powers = false, disable_selling = false;
    double multiplier = 1.0;      // f32(Multiplier / IncomeMultiplier / MaxShotsMult)
    i64 source_mask = 0;          // powers_sabotage._source_mask (AddCashMult)
    // IncomeChange / MoneyChange
    double lo = 0.0, hi = 0.0;    // MoneyRange
    double money_mul = 1.0, mpr = 0.0, bim = 1.0, copy_cap = 10000.0, money_eco = 0.0, max_money = -1.0;
    bool copy = false, never_reduce = false;
    // IncomeOverTime / GrantCashPerPop / GiveCashForLeaks
    i64 num_persists = 0, duration_leaks = 0;
    double amount = 0.0, duration = 0.0;
    double cfl[6] = {0, 0, 0, 0, 0, 0};  // MoneyPerLeak, MoneyPerRBE, MoneyCap, IncomePerLeak, IncomePerRBE, IncomeCap
    // WeaponBurstFire
    TowerFilter flt;
    // ApplyBloonSpawnModifier (remaining = f32(Duration)); broadcast StatusEffect (remaining = the task time)
    double remaining = 0.0;
    Dict sm_params;
    i64 sm_affects = 4, sm_persists = -1;  // affects_flag(Affects), int(Persists)
    double sm_speed = 1.0, sm_interval = 1.0, sm_health = 1.0;  // float(SpeedMultiplier / IntervalMultiplier / ...)
    bool sm_children = true;               // bool(AffectsChildren)
    int ps_kind = PS_GENERIC;
    i64 root = 0;  // the root index of the task in the power weapon (its live task maps back by it)
    Val spec_obj;  // the TaskSpec (StatusTaskState.spec)
    bool target_all = false, on_spawn = false, for_duration = false, to_natural = false, to_sent = true;
    std::shared_ptr<const Filter> filter;  // the targeting filter (engine.targeting.filter_accepts)
    u64 name_bit = 0;
    bool can_pop_all = false, ignore_immunity = false, allow_override = false, kill = false, remove_on_pop = true;
    double dm_mult = -1.0, dm_add = 0.0;
    i64 layers = -1;
    Val num_persists_raw;  // p.get("NumPersists", 0) (the DamageMultiplier params value)
    std::shared_ptr<const StatusSpec> sspec;  // PS_GENERIC: apply_status's spec (Duration replaced per Apply)
    // [B-147] FireOverTime: f32(Duration), f32(Tick); ScreenWipe: Count & 0xFFFF, f32(Duration) (above: duration),
    // SpeedMultiplierRange (f32 lo, hi), UnknownsConfig.screen_wipe_oob_slot_value
    double tick = 0.0;
    i64 count = 0;
    double sm_lo = 1.0, sm_hi = 1.0, oob = 0.0;
};

// the live power tasks: engine.tasks.powers_sabotage.SabotageProfileTask ("sabotage_profile") and
// engine.tasks.powers_economy IncomeOverTimeState / CashPerPopState / CashForLeaksState (their fields)
struct PwTask {
    i64 id = 0;
    int task_type = -1;  // interned (profile)
    i64 player = 0;      // profile: the field's owner; economy: owner_player
    int power = -1;      // interned str
    i64 caster = 0;
    double duration_time = 0.0;
    i64 duration_round = 0, end_round = 0;
    double elapsed = 0.0;
    bool disable_abilities = false, disable_powers = false, disable_selling = false;
    double multiplier = 1.0;
    i64 source_mask = 0;
    i64 num_persists = 0;                                   // income_over_time
    double amount = 0.0, duration = 0.0, cap = 50000.0, given = 0.0;  // cash_per_pop
    bool capped = false;
    double ox = 0.0, oy = 0.0;                              // cash_per_pop origin (children () only)
    bool reporter = false;                                  // cash_for_leaks
    i64 duration_leaks = 0, batch_leaks = 0, batch_rbe = 0, total_leaks = 0;
    double cfl[6] = {0, 0, 0, 0, 0, 0};
    double money_given = 0.0, income_given = 0.0, timer = 1.0;
    // status_on_spawn: remaining, the power spec and root of its TaskSpec, the TaskSpec itself, owner_tower
    double remaining = 0.0;
    int spec = -1;
    i64 root = 0, owner_tower = 0;
    Val spec_obj;
    // [B-147] fireovertime / screenwipe: task_ref (power spec `spec`, slot 0, path; node = the task's TaskNode), origin
    // (ox / oy above), duration / elapsed / timer (above), Tick, the target, retarget / range, can_hit_camo,
    // underground_ok, weapon_slot, modifier_snapshot, the counted power tower, ScreenWipe's offsets and multipliers
    std::vector<int> path;
    const TaskNode* node = nullptr;
    double tick = 0.0;
    bool has_target = false;
    i64 target_bloon = 0;
    bool retarget = true;
    double range = 0.0;
    bool can_hit_camo = false, ug_ok = false;
    bool has_slot = false;
    i64 weapon_slot = 0;
    ModSnap snap;
    std::shared_ptr<Tower> user_tower;
    std::vector<double> offsets, mults;
};

// UI features of DisableUIFeature (powers_sabotage.FEATURE_*)
enum PwFeature : int { PWF_ABILITIES = 0, PWF_POWERS = 1, PWF_SELLING = 2 };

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
    // PW_SABOTAGE: PlacementMode TargetTower (ActivatePower.target_tower_id picks one of the victim's towers:
    // powers_sabotage.knock_out_target) / the arrival fires at the payload position (TargetTower, Tower)
    bool pick_tower = false, fire_at = false;
    double wtr = HUGE_VAL;  // fire_tower_power_tasks' extra["weapon_target_range"] (weapon TargetRange, inf)
    // Tower Mega Boost (powers_tower.mega_boost): TowerBoostUpgradePath, the excluded types (Engineer sentries), the
    // ConfirmLevel4FirstUpgrade types (temple candidates at 3/x)
    bool mega = false;
    i64 mega_rule = -1;
    std::vector<int> mega_excluded, mega_temple;
    // [B-144] category Tower with a root task reading the weapon target (powers_tower._uses_target: Bloon Snipe):
    // GetStrongestBloon((0, 0), wtr) picks it (fs_powers.cpp strongest_bloon)
    bool target = false;
    // [B-147] PW_TRACK_PLACED with PlacementMode InstantUse: the power tower at powers_track.instant_use_position
    bool instant = false;
    // [B-147] FireOverTime on the power tower: weapon_mode(power tower, weapon) not ManualActive / ManualPassive
    bool fot_retarget = true;
};

struct Ctx;
struct PendingAction;
struct ActionRes;
struct Data;
struct State;
struct TowerSpec;
struct TaskNode;
struct Task;
struct Side;
struct NetMsg;
struct TCtx;
void init_keys_powers();
bool power_spec_from(PyObject* spec_pack, TowerSpec* ts);  // the "power" entry of a spec pack (absent = not a power)
bool pw_native(const Data& d, int power);                  // a compiled native power spec exists
ActionRes pw_activate(Ctx& c, const PendingAction& a);     // match.powers.activate_power (native powers)
bool pw_on_message(Ctx& c, const NetMsg& m);               // a power NetMessage (true = handled)
// [C5] a power message whose delivery fires a power weapon (the tick keeps the GIL: fullsim.cpp nogil_field)
bool pw_message_needs_gil(const NetMsg& m);
// fs_match.cpp due_actions_native: a due native ActivatePower whose effect the pre-tick state decides (Tower Mega
// Boost: every upgrade of its pass has a native spec; no tower action of the caster in the same tick)
bool pw_precheck(const State& s, const PendingAction& a);
// task layer (fs_tasks.cpp / fs_io.cpp hooks)
bool pw_node_from(PyObject* d, TaskNode* n);               // TT_PW_* node fields
void pw_run_task(Ctx& c, const TaskNode& node, TCtx& t);   // TT_PW_* fire-time handlers
void pw_process_live(Ctx& c, Side& side, Task& task);      // TK_PW_* live processors
int pw_task_kind_of(const char* name);                     // the TK_PW_* of a live-kind name, -1 = not ours
bool pw_task_from(PyObject* o, Task& task);                // ("sabotage_profile", ...) packs
PyObject* pw_task_to(const Task& task);
// [B-147] ("fireovertime" | "screenwipe", ...) packs (they carry a task reference: the Data is needed)
bool pw_live_from(const Data& d, PyObject* o, Task& task);
PyObject* pw_live_to(const Data& d, const Task& task);
// profile effects (powers_sabotage.ui_feature_disabled / money_multiplier / ui_gate_price)
bool pw_ui_disabled(const State& s, int player, int feature);
double pw_money_mult(const State& s, i64 player, int source);  // source: the interned economy.CashSource value
// Price Gouge's UI gate in PlaceTower: true (and *res filled) when the gate rejects the purchase
bool pw_place_gate(Ctx& c, const PendingAction& a, int player, double base, ActionRes* res);
// economy hooks (one line each at the reference's call sites)
struct Rules;
void pw_on_pop(Ctx& c, Side& side);               // engine.bloons._pop: pop_observers -> on_bloon_popped
void pw_on_leak(Ctx& c, Side& side, i64 row);     // engine.bloons._leak: leak_observers -> on_bloon_escaped
void pw_on_cash_bonus(Ctx& c, int player);        // match.economy.process_income: on_cash_bonus_given
struct Task;
// fs_tasks.cpp on_bloon_spawned -> status_task_on_spawn for one live "status_on_spawn" task
void pw_status_on_spawn(Ctx& c, Side& side, Task& task, i64 bid);
// modifiers.fire_tower_modifier -> powers_economy.attach_round_duration (RoundDuration > 0)
void pw_attach_round_duration(Ctx& c, Side& side, i64 modifier_task, const TCtx& t, i64 round_duration);
// match.sends.quote with the sender's spawn modifiers: powers_bloon.send_cost_multiplier / the eco factors
double pw_send_cost_mult(const Side& side, const Rules& r, bool camo, bool regrow, bool moab);
double pw_send_eco(const Side& side, double eco);
// engine.tasks.powers_bloon.apply_at_spawn (the CBloonManager::Add modifier loop): returns the (possibly upgraded)
// type index; *health and *statuses updated, the modifiers' persists used up; rank_up false: no rank increase (a
// Misdirected bloon's Add)
struct StatusInst;
int pw_apply_at_spawn(Ctx& c, Side& side, int ti, bool sent, double* health, std::vector<StatusInst>* statuses,
                      bool rank_up = true);
