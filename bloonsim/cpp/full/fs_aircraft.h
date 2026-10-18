// Wave 2, package 6 (docs/simulator/cpp_resync_b.md section B7): aircraft (Monkey Ace, Heli Pilot list aircraft).
// State structs and the import / export hooks; included by fs.h INSIDE `namespace fs` (after Val / Dict, before
// TowerSpec / Tower / Player, which embed these structs). The code is in fs_aircraft.cpp.
//
// Python reference: bloonsim/engine/aircraft.py (flight), engine/subtowers.py (_process_flying / process_aircraft),
// match/match.py (apply_cursor), engine/weapons.py (the aircraft / ForwardFiring branches, in fs_weapons.cpp).
#pragma once

// CAircraft flight modes (+0x340; engine.aircraft.MODE_BITS)
enum AirMode : int { AM_FOLLOW_PATH = 1, AM_PATROL = 2, AM_FOLLOW_PLAYER = 4, AM_LOCK_IN_PLACE = 8, AM_REDEPLOY = 0x10,
                     AM_PURSUIT = 0x20 };

// [package 6+] task codes (bloonsim/fast/static.py TT_LAUNCH_AIRCRAFT / TT_AIR_REPORT; fs_tasks.cpp run_task)
enum AirTaskType : int { TT_LAUNCH_AIRCRAFT = 60, TT_AIR_REPORT = 61 };

// the aircraft fields of a compiled aircraft spec (bloonsim/fast/static.py _air_fields, "air" dict)
struct AirSpec {
    bool present = false;
    double radius = 0.0, speed = 0.0;  // f32(float(AircraftRadius)), f32(float(AircraftSpeed)) (aircraft.radius / speed)
    bool rotates = false;              // bool(RotatesToTarget) (flags["rotates_to_target"], every tick)
    i64 init_mode = AM_FOLLOW_PATH;    // InitialFlightMode (aircraft._new_state)
    i64 default_path = 0;              // DefaultFlightPath
    bool terminate_at_end = false;     // TerminateAtEndOfPath
    i64 modes = 0;                     // aircraft.available_modes bits (TowerCommand flight_mode / patrol)
    // [package 6+] Duration > 0: f32(float(Duration)) (lifetime_left at creation, _process_flying's removal)
    bool has_duration = false;
    double duration = 0.0;
    // a placed tower's spec: the spec index of its list aircraft (static.ensure_spec "aircraft_spec"), -1 = none
    int child_spec = -1;
};

// [package 6+] a LaunchAircraft task (static._c_launch_aircraft "launch" dict; engine.aircraft.launch)
struct AirLaunch {
    int spec = -1;  // the plane's own .tower spec (Aircraft, ())
    bool has_origin = false;
    double origin_x = 0.0, origin_y = 0.0;  // float(PathOrigin)
    i64 max_aircraft = -1;
    bool has_path = false;
    std::vector<std::array<double, 4>> path;  // Path entries ((x0, x1), (y0, y1)) as floats
    bool use_target_path = false;
    i64 path_index = 0;
};

// aircraft.FlightPath: a CPath polyline with its float32 cumulative lengths (unit paths, [package 6+] custom paths)
struct FPath {
    std::vector<double> xs, ys, cum;
    double length() const { return cum.back(); }
};

// [package 6+] one CCubicBezier cache of a carrier's curve flight (aircraft._bez_cache: 300 points, length)
struct AirCurve {
    std::vector<double> xs, ys;
    double length = 0.0;
};

// engine.aircraft.AirState (TowerState.flags["air"]); [package 6+] curves / custom_path are immutable once built
// (shared between clones)
struct AirSt {
    bool present = false;
    i64 mode = AM_FOLLOW_PATH, prev_mode = AM_FOLLOW_PATH, path_index = 0;
    bool on_path = true;
    double dist = 0.0, vel_x = 0.0, vel_y = 0.0, cx = 0.0, cy = 0.0;
    bool terminate_at_end = false;
    double mtx = 0.0, mty = 0.0;                          // move_target
    double pax = 0.0, pay = 0.0, pbx = 0.0, pby = 0.0;   // patrol points
    i64 patrol_idx = 0;
    bool has_pursuit = false;
    i64 pursuit = 0;
    bool use_target_path = false;
    i64 curve_idx = 0;
    bool has_curve_target = false;
    i64 curve_target = 0;
    double jtx = 0.0, jty = 0.0, jdx = 0.0, jdy = 0.0;   // join_t / join_d
    bool has_path = true;
    double elapsed = 0.0;
    bool remove = false;
    std::shared_ptr<const std::vector<AirCurve>> curves;  // () when null
    std::shared_ptr<const FPath> custom_path;              // None when null
};

struct Tower;
struct State;
struct Ctx;

// engine entry points (fullsim.cpp module init, fs_match.cpp step_tick)
void init_keys_air();
void apply_cursor(State& s);    // match.match.apply_cursor (end of APPLY_ACTIONS)
void process_aircraft(Ctx& c);  // the AIRCRAFT phase (engine.subtowers.process_aircraft) of field c.slot
struct PendingAction;
// fs_actions.cpp tower_actions_precheck: false when a due tower action touches an aircraft or a tower with aircraft
// in a way fs_actions.cpp does not apply (the tick then runs on Python)
bool air_action_native(const State& s, const PendingAction& a);
struct Side;
struct ActionRes;
// fs_actions.cpp create_tower: spawn the placed tower's list aircraft (engine.subtowers.spawn_aircraft +
// aircraft.init_list_aircraft) when its spec names one
void air_spawn_list_aircraft(Ctx& c, Side& side, i64 parent_id);
// fs_actions.cpp do_command: the flight commands of engine.subtowers.tower_command / aircraft.command; returns false
// when the tower has no flying aircraft (the caller keeps its UNSUPPORTED rejection)
bool air_tower_command(Ctx& c, const PendingAction& a, Tower& t, ActionRes* out);
// fs_actions.cpp apply_tower_action: SetCursor (match.match._do_set_cursor)
ActionRes air_set_cursor(Ctx& c, const PendingAction& a);
struct TowerSpec;
// fs_actions.cpp remove_tower: remove the children (recursively) and unlink from the parent (engine.towers.remove_tower)
void air_remove_children(Ctx& c, Side& side, const Tower& t);
// fs_actions.cpp apply_upgrade: the child loop of engine.towers.apply_upgrade (RNG copy, aircraft spec / weapon sync)
void air_on_parent_upgraded(Ctx& c, Side& side, Tower& parent, const TowerSpec& nw);

struct TaskNode;
struct TCtx;
// [package 6+] fs_tasks.cpp run_task: TT_LAUNCH_AIRCRAFT (aircraft.launch), TT_AIR_REPORT (binary_only RedeployTower)
void air_run_task(Ctx& c, const TaskNode& node, TCtx& t);
// [package 6+] fs_actions.cpp tower_actions_precheck: false when an aircraft may be removed this tick while something
// the removal hands over is not carried natively (a pending RandomFire's user_tower, the GoneTower of status-applying
// projectiles): the tick then runs on Python
bool air_tick_native(const State& s);

// import / export hooks (fs_io.cpp)
bool air_node_from(PyObject* d, TaskNode* n);  // [package 6+] the node pack's "launch" (LaunchAircraft)
bool air_spec_from(PyObject* d, AirSpec* a);  // the spec pack's "air": absent / None | dict
bool air_from(PyObject* o, Tower& t);         // tower tuple [21]: None | AirState fields tuple
PyObject* air_to(const Tower& t);             // None | AirState fields tuple (bridge builds the dataclass)
