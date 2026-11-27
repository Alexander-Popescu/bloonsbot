// bloonsim full-tick C++ engine: the CPython module "bloonsim._cfull" (unity build of the fs_*.cpp files).
//
//   Data(pack)                    static GameData tables (bloonsim/fast/static.py)
//   Data.add_map(...)             one map side's routes
//   Data.add_mask(...)            [C3] one map side's placement mask; Data.set_spec_compiler(fn) upgrade specs
//   Sim(data, state_pack)         a MatchState imported by bloonsim/fast/bridge.py
//   Sim.step(n, skip_apply, stop) up to n ticks -> (ticks run, code): 0 done, 1 match over, 2 a due action needs
//                                 Python, 3 a stop condition holds ([C3] StopWhen), 4 [C10-1] a shadow fork became
//                                 invalid after the last tick run (Sim.shadow_reason)
//   Sim.record_reference / reference / set_shadow / side_fingerprint   [C10-1] the shadow attacker field (below)
//   Sim.clone() / Sim.dump()      copy / export pack
//   Sim.submit(...)               queue a natively applied action (SendBloons, Bloon Boost, [C3] tower actions)
//   Sim.state_hash(logs=False)    [C5] 64-bit hash of the exported state (fs_hash.cpp), for sampling checks
//   Sim.observation(...) / Sim.outcome()  [D] build_observation / the match outcome without an export (fs_obs.cpp)
//   accessors for rollouts: tick, lives(p), game_over(p), cash(p), result(), queue_len(side), ...
//   Sim.queue_head(side)          [C10-7] the send-queue head wave's spawn fields without an export
//   gil_stats() / set_release_gil(on) / PREWARMED   [C5] GIL-free stepping (see "GIL and threads" below)
//   lattice_register(spec) / build_plans(...)       [live-cpp-lattice] rushes.Lattice._build (fs_lattice.cpp)
#include "fs.h"

#include <atomic>
#include <mutex>
#ifdef FS_PROFILE
#include <dlfcn.h>
#include <signal.h>
#include <sys/time.h>
#include <sys/ucontext.h>
#endif

#include "fs_io.cpp"
#include "fs_bloons.cpp"
#include "fs_status.cpp"
#include "fs_status_io.cpp"
#include "fs_round.cpp"
#include "fs_match.cpp"
// stage 2 (towers / tasks): declarations in fs_decl.h, one file per subsystem
#include "fs_targeting.cpp"
#include "fs_tasks.cpp"
#include "fs_projectiles.cpp"
#include "fs_weapons.cpp"
#include "fs_towers.cpp"
// wave 2
#include "fs_modifiers.cpp"
#include "fs_collectables.cpp"
#include "fs_actions.cpp"  // [C3] native tower actions
#include "fs_aircraft.cpp"  // package 6: aircraft
#include "fs_subtowers.cpp"  // package 7: sub-towers, lifetimes, abilities
#include "fs_powers.cpp"    // package 8: powers
#include "fs_hash.cpp"  // [C5] Sim.state_hash
#include "fs_obs.cpp"   // [D] Sim.observation / Sim.outcome (native observation path)
#include "fs_lattice.cpp"  // [live-cpp-lattice] build_plans: rushes.Lattice._build (no engine state)

namespace fs {

u64 next_stamp() { return stamp(); }

// ------------------------------------------------------------------------------------------------------------
// [C5] GIL and threads
// ------------------------------------------------------------------------------------------------------------
//
// Sim.step releases the GIL only for runs of ticks that provably touch no Python object. The tick does call into
// Python (or changes Python reference counts, or writes engine-global tables) on these paths, which keep the GIL:
//   * due actions: apply_pending_actions takes PyObject_GetAttrString(action) for every result and moves owned
//     references of the StampedAction objects; do_power reads action.x / .y; TowerCommand reads its arguments; an
//     upgrade whose spec is not compiled yet calls the Python spec compiler (Data.set_spec_compiler), which adds to
//     the shared Data;
//   * tower removal (sale, sub-tower lifetime): make_gone_tower imports bloonsim.engine.status and builds a
//     GoneTower object stored in the private dict of the tower's projectiles;
//   * CreateTower: spec_for may call the Python spec compiler;
//   * projectiles: [C4a] a native spawn no longer copies the spec's Python tuples (the spawn-built private keys are
//     rebuilt from the TaskNode on export: Projectile::lazy_priv); imported projectiles still hold
//     them, and tower flags, weapon / projectile private dicts, status params, modifier values may hold OBJ Vals;
//   * interning a string not seen before (the global intern table and a new Python str), e.g. the first run of a
//     `static int k = intern("...")`;
//   * the speed-table memo of the shared Data (Data::speed_table, written on the first tick of a new round);
//   * (fixed in C4a: the dict-insertion stamp counter fs_bloons.cpp g_stamp is atomic, so parallel ticks draw
//     distinct per-thread increasing stamps).
// So a field with towers, live tasks or bloon statuses always steps with the GIL (removing the PyObject* from the
// live state is the C4 runtime-layout work). A run without them (bloons, rounds, spawning, sends, income, network)
// is stepped with the GIL released: the strings it may intern are interned at module init (PREWARMED), the speed
// tables of the reachable rounds are filled first, and the chunk ends before any tick that needs the GIL.
//
// Engine work is serialized by g_engine_mx (process-wide): every tick (GIL-free chunk or GIL-held tick) and every
// call that may write engine globals or a shared Data (imports, submit, Data.add_*) holds it, and waits for it with
// the GIL released (a thread holding the GIL never blocks on the lock, so the holder always gets the GIL back). So
// a GIL-free chunk lets other Python threads run (players, observations, I/O) while one Sim steps, but two Sims
// never tick at the same time: parallel engine threads need the rest of the C4 layout (the stamp counter is atomic
// since C4a; the FS_PROFILE timers of a profile build are not thread-safe). Training
// parallelism is processes (bloonsim/match/pool.py). Nested sections of one thread (a GIL-held tick calling the
// spec compiler, which calls Data.add_spec) do not relock. gil_stats() counts the ticks run each way and any
// string interned without the GIL (must stay 0).

static std::mutex g_engine_mx;
static thread_local int g_excl_depth = 0;
static std::atomic<bool> g_release_gil{true};
static std::atomic<long long> g_nogil_ticks{0}, g_gil_ticks{0}, g_nogil_chunks{0}, g_intern_violations{0};
constexpr long long NOGIL_MIN_TICKS = 16;    // shorter runs keep the GIL (the release costs more than it frees)
constexpr long long NOGIL_MAX_CHUNK = 4096;  // another thread waits at most one chunk (~5 ms on an idle field)

struct EngineWrite {
    bool locked = false;
    EngineWrite() {
        if (g_excl_depth++ > 0) return;
        if (!g_engine_mx.try_lock()) {
            Py_BEGIN_ALLOW_THREADS
            g_engine_mx.lock();
            Py_END_ALLOW_THREADS
        }
        locked = true;
    }
    ~EngineWrite() {
        --g_excl_depth;
        if (locked) g_engine_mx.unlock();
    }
    EngineWrite(const EngineWrite&) = delete;
    EngineWrite& operator=(const EngineWrite&) = delete;
};

// the literal strings the engine interns lazily (`intern("...")` outside the init_keys functions) plus the dynamic
// keys of the GIL-free paths (freeplay wave bloons, the round seed stream); interned at module init so a GIL-free
// tick only reads the intern table. tests/fast/test_pool.py checks that every `intern("literal")` of the engine
// sources is listed here.
static const char* const PREWARM[] = {
    "CollectIds", "hand", "switch_hand", "launch_mirror",  // [collects] [hand] [hand-launch]
    "HeliPilot",  // fs_weapons.cpp find_weapon_target (spotting through the helicopter)
    "left",       // [misdir] fs_tasks.cpp field_left (TransferGame)
    "SetCursor","action:UpgradeTower (native spec)", "air", "rotates_to_target", "AircraftSpeed", "parent_type",
    "child_spacing_px", "spawn_modifier_affects:", "ParticleEffect", "collectable_spawned", "collectable_expired",
    "collected", "bank_deposited", "bank_interest", "bank_withdrawn", "value", "tower", "balance", "before", "after",
    "lives", "collectable", "bank", "hover_collect", "randomfire", "lehmer", "path_only", "place_only", "full_range",
    "target_bloon", "Collectable without tower", "Collectable.Bank without MaxMoney weapon", "RemoveOnRoundEnd",
    "Collectable.Bank without tower", "CollectCollectables without tower", "ZOMG", "Ceramic", "Red", "Juggernaut",
    "rbe_max", "rbe_cur", "rbe_min_trav", "rbe_filter", "bloon_store", "dir", "target", "travelled", "acs",
    "term_no_target", "spot", "spot_r2", "point", "armed", "curves", "lens", "origin", "idx", "s", "waited", "delay",
    "center", "angle", "turned", "returning", "start_on_target", "speed", "return_speed", "carried",
    "host.round_seed", "flag_0x74", "move_to_path_without_tower", "SelectTargetLocation", "wse_src",
    "weapon_status_without_tower", "native:wse_src", "StatusEffect.Kill", "CrippleMOAB", "StrongGlueTop",
    "StrongGlueBottom", "Foam", "pending_add", "ability_target", "target_screen", "tap", "open",
    "bloon_round_reducer", "CreateTower", "CreateTower:spec",
    // [package 3] fs_tasks.cpp
    "Damage", "Duration", "MultiLayerDamage", "Plasma", "fire_modifiers", "prev_target_pos", "removed_slots",
    "sacrifice_bonus", "sacrificed", "sold", "tower_id", "tower_sold", "unsellable", "side0.libc_rand",
    "side1.libc_rand",
    // [package 6+] fs_aircraft.cpp
    "LaunchAircraft", "aircraft:RedeployTower", "launched",
    // [redeploy] fs_aircraft.cpp (the RedeployTower flight)
    "can_upgrade", "MonkeyVillage", "BananaFarm", "SuperMonkey",
    // [package 8] fs_match.cpp (Mega Boost's bloon modifier)
    "BloonPower_MegaBoost", "UpgradeBloon",
    // dynamic keys
    "Rainbow", "MOAB", "BFB", "side0.clock_seed", "side1.clock_seed", "cash_collectable", "cash_bank",
    // [D] fs_obs.cpp (powers.cooldown_of reducers)
    "boost_reducer",
    // [sim-cobra] fs_tasks.cpp / fs_round.cpp / fs_match.cpp (the Cobra tasks, RANK_UP)
    "bloon_adjustment", "player_damage", "min_health", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Zebra",
    "Lead",
};

static bool val_has_obj(const Val& v) {
    if (v.t == Val::OBJ) return true;
    for (auto& x : v.l)
        if (val_has_obj(x)) return true;
    for (auto& kv : v.d)
        if (val_has_obj(kv.v)) return true;
    return false;
}
static bool dict_has_obj(const Dict& d) {
    for (auto& kv : d)
        if (val_has_obj(kv.v)) return true;
    return false;
}
static bool stats_have_obj(const Stats& st) {
    for (auto& e : st.e) {
        if (val_has_obj(e.v)) return true;
        for (auto& m : e.map)
            if (val_has_obj(m.second)) return true;
    }
    return false;
}

// per tick (cheap): nothing on the field whose tick paths touch Python (see above)
static bool nogil_field_quick(const State& s) {
    for (auto& sd : s.sides)
        if (!sd.towers.empty() || !sd.tasks.empty() || !sd.pending_tasks.empty() || !sd.homing.empty() ||
            sd.bloons.statuses.any)
            return false;
    return true;
}

// once per chunk: also no OBJ Val that a tick of such a field could copy or drop (network payloads, spawn modifier
// params, stats), and no Bloon Boost message in flight (its delivery copies the power's spawn-modifier params from
// the shared Data; a new one is only posted by an action, which runs with the GIL)
static bool nogil_field(const State& s) {
    if (!nogil_field_quick(s)) return false;
    for (auto& sd : s.sides) {
        for (auto& m : sd.spawn_modifiers)
            if (dict_has_obj(m.params)) return false;
        if (stats_have_obj(sd.stats)) return false;
    }
    for (auto& p : s.players)
        if (stats_have_obj(p.stats)) return false;
    for (auto& m : s.network)
        if (m.kind == K::bloon_boost || pw_message_needs_gil(m) || dict_has_obj(m.payload)) return false;
    return true;
}

static inline bool action_due(const State& s) { return !s.pending.empty() && s.pending.front().tick <= s.tick; }

bool data_from_pack(PyObject* pack, Data* D);
bool data_add_map(Data* D, PyObject* args);
int data_add_spec(Data* D, PyObject* key, PyObject* pack);
bool state_from_pack(std::shared_ptr<const Data> data, PyObject* pack, State* s);
PyObject* state_to_pack(const State& s, bool light);

// ------------------------------------------------------------------------------------------------------------
// Data type
// ------------------------------------------------------------------------------------------------------------

struct PyData {
    PyObject_HEAD
    std::shared_ptr<Data>* d;
};

static PyObject* data_new(PyTypeObject* type, PyObject* args, PyObject*) {
    PyObject* pack;
    if (!PyArg_ParseTuple(args, "O", &pack)) return nullptr;
    PyData* self = (PyData*)type->tp_alloc(type, 0);
    if (!self) return nullptr;
    self->d = new std::shared_ptr<Data>(std::make_shared<Data>());
    EngineWrite xl;  // [C5] interns
    if (!data_from_pack(pack, self->d->get())) {
        Py_DECREF(self);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "bad static pack");
        return nullptr;
    }
    return (PyObject*)self;
}
static void data_dealloc(PyData* self) {
    delete self->d;
    Py_TYPE(self)->tp_free((PyObject*)self);
}
static PyObject* data_add_map_py(PyData* self, PyObject* args) {
    EngineWrite xl;  // [C5] the Data is shared by running Sims
    if (!data_add_map(self->d->get(), args)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "bad map pack");
        return nullptr;
    }
    Py_RETURN_NONE;
}
static PyObject* data_has_map(PyData* self, PyObject* args) {
    PyObject *m, *s;
    if (!PyArg_ParseTuple(args, "UU", &m, &s)) return nullptr;
    return PyBool_FromLong((*self->d)->map(intern(m), intern(s)) != nullptr);
}

static PyObject* data_add_spec_py(PyData* self, PyObject* args) {
    PyObject *key, *pack;
    if (!PyArg_ParseTuple(args, "UO", &key, &pack)) return nullptr;
    EngineWrite xl;
    int idx = data_add_spec(self->d->get(), key, pack);
    if (idx < 0) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "bad spec pack");
        return nullptr;
    }
    return PyLong_FromLong(idx);
}
static PyObject* data_spec_index(PyData* self, PyObject* key) {
    Py_ssize_t n;
    const char* p = PyUnicode_AsUTF8AndSize(key, &n);
    if (!p) return nullptr;
    auto& m = (*self->d)->spec_index;
    auto it = m.find(std::string(p, (size_t)n));
    if (it == m.end()) Py_RETURN_NONE;
    return PyLong_FromLong(it->second);
}

static PyObject* data_add_mask_py(PyData* self, PyObject* args) {
    EngineWrite xl;
    if (!data_add_mask(self->d->get(), args)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "bad mask pack");
        return nullptr;
    }
    Py_RETURN_NONE;
}
static PyObject* data_set_spec_compiler(PyData* self, PyObject* fn) {
    EngineWrite xl;
    ActData& A = (*self->d)->act;
    PyObject* old = A.spec_compiler;
    A.spec_compiler = nullptr;
    if (fn != Py_None) {
        Py_INCREF(fn);
        A.spec_compiler = fn;
    }
    Py_XDECREF(old);
    Py_RETURN_NONE;
}

static PyMethodDef DATA_METHODS[] = {
    {"add_spec", (PyCFunction)data_add_spec_py, METH_VARARGS, "Add a compiled tower spec -> index."},
    {"add_mask", (PyCFunction)data_add_mask_py, METH_VARARGS, "[C3] Add one map side's placement mask."},
    {"set_spec_compiler", (PyCFunction)data_set_spec_compiler, METH_O,
     "[C3] (type, seq) -> spec index or -1, called for an upgrade spec not compiled yet."},
    {"spec_index", (PyCFunction)data_spec_index, METH_O, "Index of a spec key, or None."},
    {"add_map", (PyCFunction)data_add_map_py, METH_VARARGS, "Add one map side (routes, spawn nodes)."},
    {"has_map", (PyCFunction)data_has_map, METH_VARARGS, "Whether a map side is loaded."},
    {nullptr, nullptr, 0, nullptr}};

static PyTypeObject DataType = {PyVarObject_HEAD_INIT(nullptr, 0)};

// ------------------------------------------------------------------------------------------------------------
// Sim type
// ------------------------------------------------------------------------------------------------------------

struct PySim {
    PyObject_HEAD
    State* s;
    int busy;  // [C5] 1 while a GIL-free chunk steps this Sim (read / written with the GIL held)
};
static PyTypeObject SimType = {PyVarObject_HEAD_INIT(nullptr, 0)};

// [C5] a Sim being stepped GIL-free by another thread must not be touched: RuntimeError instead of a data race
static bool sim_busy(PySim* self) {
    if (!self->busy) return false;
    PyErr_SetString(PyExc_RuntimeError, "this Sim is being stepped in another thread");
    return true;
}
#define SIM_GUARD(self, fail) \
    if (sim_busy(self)) return fail

static PyObject* sim_new(PyTypeObject* type, PyObject* args, PyObject*) {
    PyObject *data, *pack;
    if (!PyArg_ParseTuple(args, "O!O", &DataType, &data, &pack)) return nullptr;
    PySim* self = (PySim*)type->tp_alloc(type, 0);
    if (!self) return nullptr;
    self->s = new State();
    EngineWrite xl;  // [C5] interns
    if (!state_from_pack(*((PyData*)data)->d, pack, self->s)) {
        Py_DECREF(self);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "bad state pack");
        return nullptr;
    }
    return (PyObject*)self;
}
static void sim_dealloc(PySim* self) {
    delete self->s;
    Py_TYPE(self)->tp_free((PyObject*)self);
}

// [C3] native stop conditions of Sim.step (bloonsim/fast/rollout.py StopWhen): stop = (lives_below_0, lives_below_1,
// round_reached, queue_empty_side), each an int or None. Checked before every tick (also the first): a player's
// lives < N, round.current >= R, or field S has an empty send queue and no sent wave in flight toward it.
struct StopWhen {
    bool any = false;
    bool has_lives[2] = {false, false};
    i64 lives[2] = {0, 0};
    bool has_round = false;
    i64 round = 0;
    bool has_queue = false;
    i64 queue_side = 0;
};

static bool stop_from(PyObject* o, StopWhen* w) {
    if (!o || o == Py_None) return true;
    Seq t(o);
    if (!t.ok() || t.size() != 4) { PyErr_SetString(PyExc_ValueError, "stop must be a 4-tuple"); return false; }
    if (!opt_i64(t[0], &w->has_lives[0], &w->lives[0]) || !opt_i64(t[1], &w->has_lives[1], &w->lives[1]) ||
        !opt_i64(t[2], &w->has_round, &w->round) || !opt_i64(t[3], &w->has_queue, &w->queue_side))
        return false;
    w->any = w->has_lives[0] || w->has_lives[1] || w->has_round || w->has_queue;
    return true;
}

static bool stop_hit(const State& s, const StopWhen& w) {
    for (int p = 0; p < 2; p++)
        if (w.has_lives[p] && s.players[p].lives < w.lives[p]) return true;
    if (w.has_round && s.round.current >= w.round) return true;
    if (w.has_queue) {
        int side = (int)(w.queue_side & 1);
        if (!s.sides[side].spawner.send_queue.empty()) return false;
        for (auto& m : s.network)
            if (m.kind == K::sent_wave && m.sender == 1 - side) return false;
        return true;
    }
    return false;
}

// [C5] up to `budget` ticks with the GIL released (the caller checked nogil_field and that no action is due). Stops
// before a tick that would need the GIL (a due action, a tower / task / status on the field, a round whose speed
// table was not filled), at the match end or when a stop condition holds; returns the ticks run.
static long long run_nogil(State& s, const StopWhen& w, long long budget, int* busy) {
    EngineWrite xl;  // the engine lock for the whole chunk
    i64 rmax[2];
    for (int i = 0; i < 2; i++) {  // the Data memo of the rounds this chunk can reach
        i64 r = s.sides[(size_t)i].round.round;
        s.data->speed_table(r);
        s.data->speed_table(r + 1);
        rmax[i] = r + 1;
    }
    if (budget > NOGIL_MAX_CHUNK) budget = NOGIL_MAX_CHUNK;
    size_t nstr = g_strs.size();
    long long k = 0;
    *busy = 1;  // set and cleared with the GIL held: other threads see it in sim_busy
    Py_BEGIN_ALLOW_THREADS
    while (k < budget) {
        if (s.result.set || s.sh_bad) break;  // [C10-1] a shadow_bad tick ends the chunk
        if (w.any && stop_hit(s, w)) break;
        if (action_due(s) || !nogil_field_quick(s)) break;
        if (s.sides[0].round.round > rmax[0] || s.sides[1].round.round > rmax[1]) break;
        step_tick(s, false);
        k++;
    }
    Py_END_ALLOW_THREADS
    *busy = 0;
    if (g_strs.size() != nstr) g_intern_violations += (long long)(g_strs.size() - nstr);
    g_nogil_ticks += k;
    g_nogil_chunks += 1;
    return k;
}

// step(n, skip_first=False, stop=None) -> (ticks run, code): 0 done, 1 match over, 2 a due action needs Python,
// 3 a stop condition holds. [C5] vectorcall (no tuple / kwargs parsing); GIL-free runs as described above.
static PyObject* sim_step(PySim* self, PyObject* const* args, Py_ssize_t nargs, PyObject* kwnames) {
    PyObject *o_n = nullptr, *o_skip = nullptr, *o_stop = nullptr;
    if (nargs > 3) {
        PyErr_SetString(PyExc_TypeError, "step() takes at most 3 arguments");
        return nullptr;
    }
    if (nargs > 0) o_n = args[0];
    if (nargs > 1) o_skip = args[1];
    if (nargs > 2) o_stop = args[2];
    if (kwnames) {
        Py_ssize_t nk = PyTuple_GET_SIZE(kwnames);
        for (Py_ssize_t i = 0; i < nk; i++) {
            PyObject* k = PyTuple_GET_ITEM(kwnames, i);
            PyObject** slot = nullptr;
            if (PyUnicode_CompareWithASCIIString(k, "n") == 0) slot = &o_n;
            else if (PyUnicode_CompareWithASCIIString(k, "skip_first") == 0) slot = &o_skip;
            else if (PyUnicode_CompareWithASCIIString(k, "stop") == 0) slot = &o_stop;
            if (!slot) {
                PyErr_Format(PyExc_TypeError, "step() got an unexpected keyword argument '%U'", k);
                return nullptr;
            }
            if (*slot) {
                PyErr_Format(PyExc_TypeError, "step() got multiple values for argument '%U'", k);
                return nullptr;
            }
            *slot = args[nargs + i];
        }
    }
    if (!o_n) {
        PyErr_SetString(PyExc_TypeError, "step() missing required argument 'n'");
        return nullptr;
    }
    long long n = PyLong_AsLongLong(o_n);
    if (n == -1 && PyErr_Occurred()) return nullptr;
    int skip_first = 0;
    if (o_skip) {
        skip_first = PyObject_IsTrue(o_skip);
        if (skip_first < 0) return nullptr;
    }
    StopWhen w;
    if (!stop_from(o_stop, &w)) return nullptr;
    SIM_GUARD(self, nullptr);
    State& s = *self->s;
    long long ran = 0;
    int code = 0;
    while (ran < n) {
        if (s.sh_bad) { code = 4; break; }  // [C10-1] the shadow fork is invalid (Sim.shadow_reason)
        if (s.result.set) { code = 1; break; }
        if (w.any && stop_hit(s, w)) { code = 3; break; }
        bool skip = skip_first && ran == 0;
        if (!skip && n - ran >= NOGIL_MIN_TICKS && g_release_gil.load(std::memory_order_relaxed) && g_excl_depth == 0 &&
            !action_due(s) && nogil_field(s)) {
            long long k = run_nogil(s, w, n - ran, &self->busy);
            ran += k;
            if (k > 0) continue;  // re-check the match end / stop / what the next tick needs
        }
        bool ok;
        {
            EngineWrite xl;  // GIL-held tick: may intern, compile a spec, fill the speed memo
            ok = skip || due_actions_native(s);
            if (ok) step_tick(s, skip);
            else if (s.sh_slot >= 0) s.shadow_mark(SB_PYTHON);  // [C10-1] a shadow fork never runs on Python
        }
        if (!ok) { code = s.sh_bad ? 4 : 2; break; }
        if (PyErr_Occurred()) return nullptr;
        g_gil_ticks += 1;
        ran++;
    }
    if (code == 0 && s.sh_bad) code = 4;
    if (code == 0 && s.result.set) code = 1;
    if (code == 0 && w.any && stop_hit(s, w)) code = 3;
    PyObject* r = PyTuple_New(2);
    if (!r) return nullptr;
    PyTuple_SET_ITEM(r, 0, PyLong_FromLongLong(ran));
    PyTuple_SET_ITEM(r, 1, PyLong_FromLong(code));
    return r;
}

static PyObject* sim_clone(PySim* self, PyObject*) {
    SIM_GUARD(self, nullptr);
    PySim* o = (PySim*)SimType.tp_alloc(&SimType, 0);
    if (!o) return nullptr;
    o->s = new State(*self->s);
    return (PyObject*)o;
}

// dump(light=False): light leaves out each side's bloons (None in their place)
static PyObject* sim_dump(PySim* self, PyObject* args) {
    int light = 0;
    if (!PyArg_ParseTuple(args, "|p", &light)) return nullptr;
    SIM_GUARD(self, nullptr);
    return state_to_pack(*self->s, light != 0);
}

static PyObject* sim_state_hash(PySim* self, PyObject* args, PyObject* kwargs) {
    static const char* kwlist[] = {"logs", nullptr};
    int logs = 0;
    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "|p", (char**)kwlist, &logs)) return nullptr;
    SIM_GUARD(self, nullptr);
    if (self->s->sh_slot >= 0) {  // [C10-1] the attacker's side is stale by design
        PyErr_SetString(PyExc_RuntimeError, "state_hash of a shadow fork (its attacker field is not stepped)");
        return nullptr;
    }
    u64 h = 0;
    if (!state_hash(*self->s, logs != 0, &h)) return nullptr;
    return PyLong_FromUnsignedLongLong((unsigned long long)h);
}

// [D] fs_obs.cpp: build_observation on the live state (holds the GIL, reads only), the outcome without an export
static PyObject* sim_observation(PySim* self, PyObject* const* args, Py_ssize_t nargs) {
    SIM_GUARD(self, nullptr);
    if (self->s->sh_slot >= 0) {  // [C10-1] either player's observation reads the stale attacker field / player
        PyErr_SetString(PyExc_RuntimeError, "observation of a shadow fork (its attacker field is not stepped)");
        return nullptr;
    }
    return obs_build(*self->s, args, nargs);
}
static PyObject* sim_outcome(PySim* self, PyObject*) {
    SIM_GUARD(self, nullptr);
    return obs_outcome(*self->s);
}

static PyObject* sim_clear_log(PySim* self, PyObject*) {
    SIM_GUARD(self, nullptr);
    State& s = *self->s;
    s.new_events.clear();
    for (auto& r : s.new_results) Py_XDECREF(r.action);
    s.new_results.clear();
    Py_RETURN_NONE;
}

// submit(stamped, tick, player, seq, kind, bloonset|None, camo, regrow, power|None)
static PyObject* sim_submit(PySim* self, PyObject* args) {
    PyObject *obj, *bs, *pw, *extra = Py_None;
    long long tick, player, seq;
    int kind, camo, regrow;
    if (!PyArg_ParseTuple(args, "OLLLiOppO|O", &obj, &tick, &player, &seq, &kind, &bs, &camo, &regrow, &pw, &extra))
        return nullptr;
    SIM_GUARD(self, nullptr);
    EngineWrite xl;  // [C5] interns
    PendingAction a;
    a.tick = tick; a.player = player; a.seq = seq; a.kind = kind;
    a.bloonset = bs == Py_None ? -1 : intern(bs);
    a.camo = camo; a.regrow = regrow;
    a.power = pw == Py_None ? -1 : intern(pw);
    if (!pending_extra_from(extra, &a)) return nullptr;  // [C3] tower action arguments
    a.obj = obj;
    Py_INCREF(obj);
    auto& v = self->s->pending;
    size_t pos = v.size();
    for (size_t i = 0; i < v.size(); i++) {
        const auto& b = v[i];
        if (std::make_tuple(b.tick, b.player, b.seq) > std::make_tuple(a.tick, a.player, a.seq)) { pos = i; break; }
    }
    v.insert(v.begin() + pos, a);
    Py_RETURN_NONE;
}

static PyObject* sim_lives(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(self->s->players[PyLong_AsLong(a) & 1].lives);
}
static PyObject* sim_game_over(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyBool_FromLong(self->s->players[PyLong_AsLong(a) & 1].game_over);
}
static PyObject* sim_cash(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyFloat_FromDouble(self->s->players[PyLong_AsLong(a) & 1].cash);
}
static PyObject* sim_income(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyFloat_FromDouble(self->s->players[PyLong_AsLong(a) & 1].income);
}
static PyObject* sim_queue_len(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromSize_t(self->s->sides[PyLong_AsLong(a) & 1].spawner.send_queue.size());
}
static PyObject* sim_inflight_sends(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    long sender = PyLong_AsLong(a);
    long long q = 0;
    for (auto& m : self->s->network)
        if (m.kind == K::sent_wave && m.sender == sender) q++;
    return PyLong_FromLongLong(q);
}
static PyObject* sim_queued_against(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(queued_against(*self->s, (int)(PyLong_AsLong(a) & 1)));
}
static PyObject* sim_sent_alive(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    const Bloons& b = self->s->sides[PyLong_AsLong(a) & 1].bloons;
    for (i64 i = 0; i < b.n; i++)
        if (b.sent[i] && b.alive[i]) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}
// the lives a side lost to sent bloons: its stats' leaked_sent_rbe (fs_bloons.cpp do_leak), 0 before the first
static PyObject* sim_sent_leaked(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    Stat* s = self->s->sides[PyLong_AsLong(a) & 1].stats.find(K::leaked_sent_rbe);
    if (!s || s->kind != Stat::NUM) return PyLong_FromLongLong(0);
    return PyLong_FromLongLong(s->v.t == Val::FLT ? (long long)s->v.f : (long long)s->v.i);
}
static PyObject* sim_n_bloons(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(self->s->sides[PyLong_AsLong(a) & 1].bloons.live_rows());  // [C9-1] len(BloonTable)
}
// [C9-1] (rows held in the columns, purged rows among them) of a side's bloon table: tests of the lazy compaction
static PyObject* sim_bloon_rows(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    const Bloons& b = self->s->sides[PyLong_AsLong(a) & 1].bloons;
    return Py_BuildValue("(LL)", b.n, b.n_purged);
}
// (type_idx, route, distance, camo, regrow) bytes of a side's alive bloons, the rows in the export's order
// (bloons_to): Rollout.alive_bloons, without an export
static PyObject* sim_alive_bloons(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    const Bloons& b = self->s->sides[PyLong_AsLong(a) & 1].bloons;
    std::vector<i64> rows;
    if (b.n_purged > 0) {
        for (i64 r : b.live)
            if (b.alive[(size_t)r]) rows.push_back(r);
    } else {
        for (i64 r = 0; r < b.n; r++)
            if (b.alive[(size_t)r]) rows.push_back(r);
    }
    auto g = [&](const auto& v) {
        using T = typename std::decay<decltype(v[0])>::type;
        std::vector<T> out(rows.size());
        for (size_t k = 0; k < rows.size(); k++) out[k] = v[(size_t)rows[k]];
        return to_bytes(out, (i64)rows.size());
    };
    return Py_BuildValue("(NNNNN)", g(b.type_idx), g(b.route), g(b.distance), g(b.camo), g(b.regrow));
}
static PyObject* sim_result(PySim* self, PyObject*) {
    SIM_GUARD(self, nullptr);
    const ResultRec& r = self->s->result;
    if (!r.set) Py_RETURN_NONE;
    PyObject* w = r.has_winner ? PyLong_FromLongLong(r.winner) : (Py_INCREF(Py_None), Py_None);
    return Py_BuildValue("(NOLL)", w, pystr(r.reason), r.tick, r.round);
}
static PyObject* sim_results_since(PySim* self, PyObject* a) {
    // (index -> (tick, player, seq, accepted, reason|None)) for new results from `index` on
    SIM_GUARD(self, nullptr);
    Py_ssize_t start = PyLong_AsSsize_t(a);
    const auto& v = self->s->new_results;
    PyObject* l = PyList_New(0);
    for (size_t i = (size_t)std::max<Py_ssize_t>(start, 0); i < v.size(); i++) {
        PyObject* reason = v[i].reason >= 0 ? pystr(v[i].reason) : Py_None;
        PyObject* t = Py_BuildValue("(LLLOO)", v[i].tick, v[i].player, v[i].seq, v[i].accepted ? Py_True : Py_False, reason);
        PyList_Append(l, t);
        Py_DECREF(t);
    }
    return l;
}

// [C10-7] queue_head(side) -> (bloonset, remaining_count, quantity, timer, interval, any_interval_modifier) | None:
// the head wave of a side's send queue without an export (decision/vulnfinder.py run_vuln.head_spawned). Read-only.
// bloonset: the interned name (None when unset); quantity: the send's SendDef quantity (None when the bloonset is not
// a send, as gd.send raising KeyError); timer / interval: the wave's float32 values as stored; any_interval_modifier:
// a wave modifier or one of the side's spawn modifiers has interval_multiplier != 1.0.
static PyObject* sim_queue_head(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    long side = PyLong_AsLong(a);
    if (side == -1 && PyErr_Occurred()) return nullptr;
    const State& s = *self->s;
    const Side& sd = s.sides[side & 1];
    const auto& q = sd.spawner.send_queue;
    if (q.empty()) Py_RETURN_NONE;
    const WaveRuntime& w = q[0];
    PyObject* bs = w.bloonset >= 0 ? pystr(w.bloonset) : Py_None;
    PyObject* qty = Py_None;
    bool own_qty = false;
    if (w.bloonset >= 0 && s.data) {
        auto it = s.data->send_index.find(w.bloonset);
        if (it != s.data->send_index.end()) {
            qty = PyLong_FromLongLong(s.data->sends[(size_t)it->second].quantity);
            if (!qty) return nullptr;
            own_qty = true;
        }
    }
    bool mod = false;
    for (const auto& m : w.modifiers)
        if (m.interval_multiplier != 1.0) { mod = true; break; }
    if (!mod)
        for (const auto& m : sd.spawn_modifiers)
            if (m.interval_multiplier != 1.0) { mod = true; break; }
    PyObject* t = Py_BuildValue("(OLOddO)", bs, (long long)w.remaining_count, qty, w.timer, w.interval,
                                mod ? Py_True : Py_False);
    if (own_qty) Py_DECREF(qty);
    return t;
}

// [status] apply_status(slot, bloon id, StatusEffect params dict, source tower | None, source player) -> bool:
// engine.status.apply_status on the native state (tests: tests/fast/test_status_native.py)
static PyObject* sim_apply_status(PySim* self, PyObject* args) {
    int slot;
    long long bid, player;
    PyObject *params, *src;
    if (!PyArg_ParseTuple(args, "iLOOL", &slot, &bid, &params, &src, &player)) return nullptr;
    SIM_GUARD(self, nullptr);
    EngineWrite xl;
    StatusSpec sp;
    if (!status_spec_from_py(params, &sp)) return nullptr;
    State& s = *self->s;
    Side& side = s.sides[slot & 1];
    i64 row = side.bloons.row_of(bid);
    if (row < 0) { PyErr_SetString(PyExc_KeyError, "bloon id"); return nullptr; }
    Ctx c(s, s.tick);
    c.slot = slot & 1;
    bool hs = src != Py_None;
    long long st = hs ? PyLong_AsLongLong(src) : 0;
    bool r = apply_status(c, side, row, sp, hs, st, player, false, -1);
    return PyBool_FromLong(r);
}

static PyObject* sim_get_tick(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(self->s->tick);
}
static PyObject* sim_get_action_seq(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(self->s->action_seq);
}
static int sim_set_action_seq(PySim* self, PyObject* v, void*) {
    SIM_GUARD(self, -1);
    long long x = PyLong_AsLongLong(v);
    if (x == -1 && PyErr_Occurred()) return -1;
    self->s->action_seq = x;
    return 0;
}
static PyObject* sim_get_round(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLongLong(self->s->round.current);
}
static PyObject* sim_get_n_results(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromSize_t(self->s->new_results.size());
}
static PyObject* sim_get_n_pending(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromSize_t(self->s->pending.size());
}
static PyObject* sim_get_next_pending_tick(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    if (self->s->pending.empty()) Py_RETURN_NONE;
    return PyLong_FromLongLong(self->s->pending.front().tick);
}

// ------------------------------------------------------------------------------------------------------------
// [C10-1] shadow attacker field: the reference, the shadow fork, the defender fingerprint
// ------------------------------------------------------------------------------------------------------------
//
// Sim.record_reference(slot)      start recording slot S's reference on this (two-field) fork: base hash, t0
// Sim.reference() -> tuple        (1, slot, base_hash, t0, t_end, ((round, tick), ...) starts,
//                                  ((round, tick), ...) completions of S, (S's reseed draws per start, ...), taint);
//                                  t_end = this Sim's tick (the reference covers [t0, t_end)); taint None, or the
//                                  reason the reference fork's S field is not every fork's (S_ACTION, L_SEND, L_BOOST)
// Sim.set_shadow(slot, ref)       make this fresh clone of the base a shadow fork of attacker S (ValueError "<CODE>:
//                                  why" when refused: STATE, REF, HASH, ALIVE, POWER, ECO, STATIC)
// Sim.shadow_reason               None while valid (or not a shadow), else the ShadowBad name; Sim.step code 4
// Sim.shadow_slot / shadow_id0    S (-1 = not a shadow) / next_id at set_shadow
// Sim.shadow_progress             (off the reference, starts matched, completions replayed, deadline | None,
//                                  sh_static, sh_cash_exact) (tests)
// Sim.shadow_mark(name)           set a reason from Python (Rollout.submit's NEW_ID check)
// Sim.side_fingerprint(slot)      a 64-bit hash of side and player `slot` without ids (tests)

static const char* const SHADOW_REASONS[SB_N] = {nullptr,  "CASH",    "L_SEND", "S_ACTION",  "ROUND", "REF_END",
                                                  "NEW_ID", "RESEED", "L_BOOST", "L_FOREIGN", "PYTHON"};

static bool sim_slot_arg(PyObject* a, int* out) {
    long v = PyLong_AsLong(a);
    if (v == -1 && PyErr_Occurred()) return false;
    if (v != 0 && v != 1) {
        PyErr_SetString(PyExc_ValueError, "slot must be 0 or 1");
        return false;
    }
    *out = (int)v;
    return true;
}

static PyObject* sim_record_reference(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    int slot;
    if (!sim_slot_arg(a, &slot)) return nullptr;
    State& s = *self->s;
    if (s.sh_slot >= 0) {
        PyErr_SetString(PyExc_ValueError, "STATE: a shadow fork cannot record a reference");
        return nullptr;
    }
    u64 h = 0;
    if (!state_hash(s, false, &h)) return nullptr;
    s.ref_rec = ShadowRef();
    s.ref_rec.slot = slot;
    s.ref_rec.base_hash = h;
    s.ref_rec.t0 = s.tick;
    s.ref_slot = slot;
    s.ref_taint = SB_NONE;
    Py_RETURN_NONE;
}

static PyObject* pairs_tuple(const std::vector<i64>& a, const std::vector<i64>& b) {
    PyObject* t = PyTuple_New((Py_ssize_t)a.size());
    if (!t) return nullptr;
    for (size_t i = 0; i < a.size(); i++) PyTuple_SET_ITEM(t, (Py_ssize_t)i, Py_BuildValue("(LL)", a[i], b[i]));
    return t;
}

static PyObject* sim_reference(PySim* self, PyObject*) {
    SIM_GUARD(self, nullptr);
    const State& s = *self->s;
    if (s.ref_slot < 0) {
        PyErr_SetString(PyExc_RuntimeError, "this Sim records no reference (record_reference)");
        return nullptr;
    }
    const ShadowRef& R = s.ref_rec;
    PyObject* draws = PyTuple_New((Py_ssize_t)R.draws.size());
    if (!draws) return nullptr;
    for (size_t i = 0; i < R.draws.size(); i++) PyTuple_SET_ITEM(draws, (Py_ssize_t)i, PyLong_FromLongLong(R.draws[i]));
    PyObject* taint = s.ref_taint > SB_NONE && s.ref_taint < SB_N ? PyUnicode_FromString(SHADOW_REASONS[s.ref_taint])
                                                                     : (Py_INCREF(Py_None), Py_None);
    return Py_BuildValue("(iiKLLNNNN)", 1, R.slot, (unsigned long long)R.base_hash, R.t0, s.tick,
                         pairs_tuple(R.start_round, R.start_tick), pairs_tuple(R.comp_round, R.comp_tick), draws, taint);
}

static bool ref_pairs_from(PyObject* o, std::vector<i64>* a, std::vector<i64>* b) {
    Seq t(o);
    if (!t.ok()) return false;
    for (Py_ssize_t i = 0; i < t.size(); i++) {
        Seq p(t[i]);
        i64 x, y;
        if (!p.ok() || p.size() != 2 || !as_i64(p[0], &x) || !as_i64(p[1], &y)) return false;
        a->push_back(x);
        b->push_back(y);
    }
    return true;
}

static bool ref_from(PyObject* o, ShadowRef* R, bool* tainted) {
    Seq t(o);
    i64 ver = 0, slot = -1;
    if (!t.ok() || t.size() != 9 || !as_i64(t[0], &ver) || ver != 1 || !as_i64(t[1], &slot) || slot < 0 || slot > 1)
        return false;
    *tainted = t[8] != Py_None;
    unsigned long long h = PyLong_AsUnsignedLongLong(t[2]);
    if (PyErr_Occurred()) return false;
    R->slot = (int)slot;
    R->base_hash = (u64)h;
    if (!as_i64(t[3], &R->t0) || !as_i64(t[4], &R->t_end)) return false;
    if (!ref_pairs_from(t[5], &R->start_round, &R->start_tick)) return false;
    if (!ref_pairs_from(t[6], &R->comp_round, &R->comp_tick)) return false;
    Seq d(t[7]);
    if (!d.ok() || d.size() != (Py_ssize_t)R->start_tick.size()) return false;
    for (Py_ssize_t i = 0; i < d.size(); i++) {
        i64 v;
        if (!as_i64(d[i], &v)) return false;
        R->draws.push_back(v);
    }
    return true;
}

// a task tree: no node that adds towers to the field (CreateTower, LaunchAircraft)
static bool node_static(const TaskNode& n) {
    if (n.type == TT_CREATE_TOWER || n.launch) return false;
    for (auto& ch : n.children)
        if (!node_static(ch)) return false;
    return true;
}
// a task tree: no node that can lower its owner's cash or income (IncomeChange / Collectable ranges below 0)
static bool node_eco_ok(const TaskNode& n) {
    const ColNode& cn = n.col;
    if (n.type == TT_INCOME_CHANGE && (cn.ic_lo * cn.ic_mul < 0.0 || cn.ic_hi * cn.ic_mul < 0.0 || cn.bim < 0.0))
        return false;
    if (n.type == TT_COLLECTABLE && (cn.money_lo < 0.0 || cn.money_hi < 0.0 || cn.money_multiplier < 0.0 ||
                                     cn.income_mul < 0.0 || (cn.has_inc && (cn.inc_lo < 0.0 || cn.inc_hi < 0.0))))
        return false;
    for (auto& ch : n.children)
        if (!node_eco_ok(ch)) return false;
    return true;
}
static const TaskNode* task_node(const Task& k) {
    if (k.kind == TK_PROJECTILE) return k.p.node;
    if (k.is_live3()) return k.l->node;  // [C10-6] the kinds that own the box
    if (k.kind == TK_COLLECTABLE || k.kind == TK_HOVER_COLLECT || k.kind == TK_RANDOMFIRE) return k.c->node;
    if (k.kind >= TK_PW_PROFILE && k.kind <= TK_PW_WIPE && k.pw) return k.pw->node;
    return nullptr;
}
// every task tree S's field can run: its towers' specs and its live tasks' nodes
template <class F>
static bool s_trees_all(const State& s, int S, F f) {
    const Side& side = s.sides[(size_t)S];
    for (auto& t : side.towers) {
        if (t.spec < 0 || (size_t)t.spec >= s.data->specs.size()) return false;
        const TowerSpec& ts = *s.data->specs[(size_t)t.spec];
        for (auto& w : ts.weapons)
            if (w)
                for (auto& n : w->tasks)
                    if (!f(n)) return false;
    }
    for (const std::deque<Task>* q : {&side.tasks, &side.pending_tasks})
        for (auto& k : *q) {
            const TaskNode* n = task_node(k);
            if (n && !f(*n)) return false;
        }
    return true;
}
// sh_static: S's tower set (kinds, children, lifetimes) cannot change without an action of S, so S's reseed draw
// count, send_unlock_reducers and owns_monkey_town are those of the frozen field: no aircraft / sub-towers, no
// children, no lifetimes, no pending joins, no tree that creates towers
static bool shadow_static(const State& s, int S) {
    for (auto& t : s.sides[(size_t)S].towers) {
        if (t.kind != K2::k_tower && t.kind != K2::k_power) return false;
        if (!t.children.empty() || t.sub.has_life || t.sub.has_rlife || sub_pending(t)) return false;
    }
    return s_trees_all(s, S, [](const TaskNode& n) { return node_static(n); });
}

// what a task tree can do to its owner's cash without an action: an IncomeChange or a Collectable that pays by
// itself (AutoCollect, GivesCashWhenExpired) pays; a plain Collectable pays only when collected, which without an
// action only a collector does (CollectCollectables: farmers, Bloonchipper; HoverCollect tasks)
struct CashFlags {
    bool pays = false, collectable = false, collector = false;
};
static void node_cash(const TaskNode& n, CashFlags* f) {
    if (n.type == TT_INCOME_CHANGE) f->pays = true;
    if (n.type == TT_COLLECT_COLLECTABLES) f->collector = true;
    if (n.type == TT_COLLECTABLE) {
        f->collectable = true;
        if (n.col.auto_collect || n.col.gives_cash_when_expired) f->pays = true;
    }
    for (auto& ch : n.children) node_cash(ch, f);
}
// sh_cash_exact: S's field cannot change S's cash or income without an action of S (Battles pays nothing per pop;
// the field's money comes from collectables, banks and IncomeChange, PERFORMANCE §10.19 A2), so the shadowed
// attacker's cash is its two-field cash and a refusal for cash is exact
static bool shadow_cash_exact(const State& s, int S) {
    CashFlags f;
    for (const std::deque<Task>* q : {&s.sides[(size_t)S].tasks, &s.sides[(size_t)S].pending_tasks})
        for (auto& k : *q) {
            if (!k.alive) continue;
            if (k.kind == TK_HOVER_COLLECT) f.collector = true;
            if (k.kind == TK_COLLECTABLE) {
                f.collectable = true;
                if (k.c->gives_cash_when_expired && k.c->uncollected) f.pays = true;
            }
        }
    const bool walked = s_trees_all(s, S, [&](const TaskNode& n) {  // false only for a tower without a spec
        node_cash(n, &f);
        return true;
    });
    return walked && !f.pays && !(f.collectable && f.collector);
}

static bool shadow_refuse(const char* code, const std::string& why) {
    PyErr_Format(PyExc_ValueError, "%s: %s", code, why.c_str());
    return false;
}

// the guards of set_shadow beyond the hash (C10_PLAN §2.1 table "powers"; PERFORMANCE §10.19 A2 / A3)
static bool shadow_guards(const State& s, int S, bool st) {
    static const char* const BOOSTS[] = {"BloonPower_Boost", "TowerPower_Boost", "TrackPower_RedHotSpikes"};
    auto boost = [](int name) {
        const std::string n = str_of(name);
        for (const char* b : BOOSTS)
            if (n == b) return true;
        return false;
    };
    // Boosts Only: no other power in a loadout, no live power task of another power, no other power's message
    for (auto& p : s.players)
        for (auto& tr : p.powers)
            if (!boost(tr.power)) return shadow_refuse("POWER", "loadout power " + str_of(tr.power));
    for (auto& sd : s.sides) {
        for (const std::deque<Task>* q : {&sd.tasks, &sd.pending_tasks})
            for (auto& k : *q)
                if (k.kind >= TK_PW_PROFILE && k.kind <= TK_PW_STATUS)
                    return shadow_refuse("POWER", "a sabotage / economy power task");
        for (auto& m : sd.spawn_modifiers)
            if (str_of(m.source) != "BloonPower_Boost")
                return shadow_refuse("POWER", "spawn modifier of " + str_of(m.source));
    }
    for (auto& m : s.network)
        if (m.kind == K::power_effect || str_of(m.kind) == "opponent_bloon_leaks")
            return shadow_refuse("POWER", "a power message in flight");
    // S's purchases read S's spawn modifiers' cost / eco multipliers (fs_powers.cpp pw_send_cost_mult,
    // pw_send_eco): frozen in shadow, expiring in the two-field fork; exact only without such a key
    static const char* const COST_KEYS[] = {"BloonCostMultiplier", "CamoCostMultiplier", "RegrowCostMultiplier",
                                            "IncomeNegativeMultiplier", "IncomePositiveMultiplier"};
    for (auto& m : s.sides[(size_t)S].spawn_modifiers)
        for (const char* k : COST_KEYS)
            if (dget(m.params, intern(std::string(k))))
                return shadow_refuse("POWER", std::string("an attacker spawn modifier with ") + k);
    // the cash argument needs S's field never to lower S's cash or income
    if (!s_trees_all(s, S, [](const TaskNode& n) { return node_eco_ok(n); }))
        return shadow_refuse("ECO", "an attacker task can lower its cash or income");
    for (auto& k : s.sides[(size_t)S].tasks)
        if (k.kind == TK_COLLECTABLE && k.c->value < 0.0) return shadow_refuse("ECO", "a negative collectable");
    // [sim-cobra] an attacker Cobra's tasks reach the defender (PlayerDamage: its lives every 15 s; BloonAdjustment:
    // its natural spawns) and the attacker's power cooldowns / send unlocks (BoostReducer) when they fire, which the
    // frozen field never does
    if (!s_trees_all(s, S, [](const TaskNode& n) {
            std::vector<const TaskNode*> st2{&n};
            while (!st2.empty()) {
                const TaskNode* x = st2.back();
                st2.pop_back();
                if (x->type == TT_PLAYER_DAMAGE || x->type == TT_BLOON_ADJUSTMENT || x->type == TT_BOOST_REDUCER)
                    return false;
                for (auto& ch : x->children) st2.push_back(&ch);
            }
            return true;
        }))
        return shadow_refuse("COBRA", "an attacker tree with PlayerDamage / BloonAdjustment / BoostReducer");
    // a Misdirection (TransferGame) of either field moves bloons between the fields: the frozen field would give or
    // receive one
    for (int f = 0; f < 2; f++) {
        if (!s_trees_all(s, f, [](const TaskNode& n) {
                std::vector<const TaskNode*> st2{&n};
                while (!st2.empty()) {
                    const TaskNode* x = st2.back();
                    st2.pop_back();
                    if (x->type == TT_TRANSFER_GAME) return false;
                    for (auto& ch : x->children) st2.push_back(&ch);
                }
                return true;
            }))
            return shadow_refuse("COBRA", "a tree with TransferGame");
        for (const std::deque<Task>* q : {&s.sides[(size_t)f].tasks, &s.sides[(size_t)f].pending_tasks})
            for (auto& k : *q)
                if (k.kind == TK_TRANSFER) return shadow_refuse("COBRA", "a live TransferGame");
    }
    // S's send_unlock_reducers (a removed BoostReducer tower gives one back) and owns_monkey_town (do_send's eco)
    // follow S's tower set: frozen in shadow
    if (!st) {
        const Data& d = *s.data;
        for (auto& t : s.sides[(size_t)S].towers) {
            const Val* v = dget(t.flags, KS::bloon_round_reducer);
            if (v && v->truthy()) return shadow_refuse("STATIC", "a BoostReducer tower on a changing field");
            if (t.type_name == d.mt_type) return shadow_refuse("STATIC", "a Monkey Town candidate on a changing field");
        }
        bool mt = !s_trees_all(s, S, [&](const TaskNode& n) {
            std::vector<const TaskNode*> st2{&n};
            while (!st2.empty()) {
                const TaskNode* x = st2.back();
                st2.pop_back();
                if (x->type == TT_CREATE_TOWER && x->sub.tower_type == d.mt_type) return false;
                for (auto& ch : x->children) st2.push_back(&ch);
            }
            return true;
        });
        if (mt) return shadow_refuse("STATIC", "a tree creating Monkey Town candidates");
    }
    return true;
}

static PyObject* sim_set_shadow(PySim* self, PyObject* args) {
    int slot;
    PyObject* ref;
    if (!PyArg_ParseTuple(args, "iO", &slot, &ref)) return nullptr;
    SIM_GUARD(self, nullptr);
    if (slot != 0 && slot != 1) {
        PyErr_SetString(PyExc_ValueError, "STATE: slot must be 0 or 1");
        return nullptr;
    }
    State& s = *self->s;
    auto R = std::make_shared<ShadowRef>();
    bool tainted = false;
    if (!ref_from(ref, R.get(), &tainted)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "STATE: not a Sim.reference() tuple");
        return nullptr;
    }
    if (R->slot != slot) return shadow_refuse("STATE", "the reference is of the other slot"), nullptr;
    if (tainted) return shadow_refuse("REF", "the reference fork had an attacker action or a defender send"), nullptr;
    if (s.sh_slot >= 0) return shadow_refuse("STATE", "already a shadow fork"), nullptr;
    if (s.ref_slot >= 0) return shadow_refuse("STATE", "a recording fork cannot be a shadow fork"), nullptr;
    if (s.result.set) return shadow_refuse("STATE", "the match is over"), nullptr;
    if (s.tick != R->t0) return shadow_refuse("HASH", "the fork is not at the reference's base tick"), nullptr;
    u64 h = 0;
    if (!state_hash(s, false, &h)) return nullptr;
    if (h != R->base_hash) return shadow_refuse("HASH", "the fork is not the reference's base"), nullptr;
    if (s.players[(size_t)slot].lives < 100000000)
        return shadow_refuse("ALIVE", "the attacker is not kept alive"), nullptr;
    bool st = shadow_static(s, slot);
    if (!shadow_guards(s, slot, st)) return nullptr;
    s.sh_ref = std::move(R);
    s.sh_slot = slot;
    s.sh_bad = SB_NONE;
    s.sh_off = false;
    s.sh_k = 0;
    s.sh_ci = 0;
    s.sh_cur = -1;
    s.sh_deadline = INT64_MAX;
    s.sh_id0 = s.next_id;
    s.sh_static = st;
    s.sh_cash_exact = shadow_cash_exact(s, slot);
    Py_RETURN_NONE;
}

static PyObject* sim_shadow_mark(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    const char* name = PyUnicode_AsUTF8(a);
    if (!name) return nullptr;
    State& s = *self->s;
    if (s.sh_slot < 0) {
        PyErr_SetString(PyExc_RuntimeError, "not a shadow fork");
        return nullptr;
    }
    for (int i = 1; i < SB_N; i++)
        if (std::strcmp(name, SHADOW_REASONS[i]) == 0) {
            s.shadow_mark(i);
            Py_RETURN_NONE;
        }
    PyErr_Format(PyExc_ValueError, "unknown shadow reason %s", name);
    return nullptr;
}

static PyObject* sim_get_shadow_reason(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    const State& s = *self->s;
    if (s.sh_bad <= SB_NONE || s.sh_bad >= SB_N) Py_RETURN_NONE;
    return PyUnicode_FromString(SHADOW_REASONS[s.sh_bad]);
}
static PyObject* sim_get_shadow_slot(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    return PyLong_FromLong(self->s->sh_slot);
}
static PyObject* sim_get_shadow_id0(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    if (self->s->sh_slot < 0) Py_RETURN_NONE;
    return PyLong_FromLongLong(self->s->sh_id0);
}
static PyObject* sim_get_shadow_progress(PySim* self, void*) {
    SIM_GUARD(self, nullptr);
    const State& s = *self->s;
    if (s.sh_slot < 0) Py_RETURN_NONE;
    PyObject* dl = s.sh_off && s.sh_deadline != INT64_MAX ? PyLong_FromLongLong(s.sh_deadline)
                                                         : (Py_INCREF(Py_None), Py_None);
    return Py_BuildValue("(ONnNOO)", s.sh_off ? Py_True : Py_False, PyLong_FromSize_t(s.sh_k), (Py_ssize_t)s.sh_ci,
                         dl, s.sh_static ? Py_True : Py_False, s.sh_cash_exact ? Py_True : Py_False);
}

// side_fingerprint: a hash of side `slot` and player `slot` that leaves out every id (a shadow fork relabels them):
// bloon rows in row order, towers in vector order (targets as row indices), live tasks in order, the spawner, the
// spawn modifiers, the round slot, the player, the shared round state, the slot's named RNG streams and the network
// messages (without seq; without the attacker-leak `lives` messages and net_tick payloads, which a shadow fork does
// not reproduce: observation only)
static inline void hf(Hash64& H, double v) {
    u64 w;
    std::memcpy(&w, &v, 8);
    H.u(w);
}
static u64 side_fingerprint(const State& s, int slot) {
    Hash64 H(0x5ad0f1e1d0c10a1ull);
    const Side& sd = s.sides[(size_t)slot];
    const Player& p = s.players[(size_t)slot];
    const Bloons& b = sd.bloons;
    auto row = [&](bool has, i64 id) -> i64 { return has ? b.row_of(id) : -2; };
    H.tag('B');
    H.u((u64)b.live_rows());
    for (i64 i = 0; i < b.n; i++) {
        if (b.purged[(size_t)i]) continue;
        H.u((u64)i);
        H.u(b.alive[i]); H.u(b.popped[i]); H.u((u64)b.type_idx[i]); H.u((u64)b.spawned_type_idx[i]);
        hf(H, b.health[i]); hf(H, b.max_health[i]); H.u((u64)b.route[i]); hf(H, b.distance[i]);
        hf(H, b.x[i]); hf(H, b.y[i]); H.u(b.camo[i]); H.u(b.regrow[i]); hf(H, b.regrow_timer[i]);
        H.u(b.sent[i]); H.u(b.natural[i]); H.u(b.underground[i]); H.u((u64)b.spawn_round[i]); H.u(b.freeplay[i]);
        if (b.ug_hold.any && (size_t)i < b.ug_hold.st.size() && b.ug_hold.st[(size_t)i]) {  // [ug-hold] only when held
            H.tag('U');
            H.u(b.ug_hold.v[(size_t)i].gap);
        }
        if (b.upgrade_to.any && (size_t)i < b.upgrade_to.st.size() && b.upgrade_to.st[(size_t)i]) {  // [pw-bloon]
            H.tag('P');
            H.u((u64)b.upgrade_to.v[(size_t)i].ti);
            hf(H, b.upgrade_to.v[(size_t)i].health);
        }
        if (b.statuses.any && (size_t)i < b.statuses.st.size() && b.statuses.st[(size_t)i])
            for (auto& si : b.statuses.v[(size_t)i]) {
                H.u(si.bit); hf(H, si.remaining); H.u((u64)si.layers_left); hf(H, si.speed_scale);
                hf(H, si.damage_rate); hf(H, si.dot_timer); H.u(si.permanent); hf(H, si.duration); H.u(si.kind);
                H.u(si.has_src_player); H.u((u64)si.source_player);
            }
    }
    H.tag('T');
    H.u((u64)sd.towers.size());
    for (auto& t : sd.towers) {
        H.u((u64)t.type_name); hf(H, t.x); hf(H, t.y);
        for (i64 u : t.upgrade_seq) H.u((u64)u);
        H.u((u64)t.kind); H.u((u64)t.owner); H.u((u64)t.placed_tick); hf(H, t.total_spent); H.u((u64)t.targeting);
        H.u((u64)t.rng_state); H.u(t.enabled); H.u((u64)t.children.size()); H.u((u64)t.mods.size());
        H.u(t.bank.present); hf(H, t.bank.balance); H.u(t.sub.has_life); hf(H, t.sub.life);
        for (auto& ws : t.weapons) {
            H.u(ws.present); H.u((u64)ws.slot); H.u((u64)ws.phase); hf(H, ws.timer); H.u((u64)row(ws.has_target, ws.target));
            H.u(ws.enabled); H.u(ws.has_ammo); H.u((u64)ws.ammo); H.u((u64)ws.shots_this_round);
            H.u(ws.has_cd_override); hf(H, ws.cd_override); H.u((u64)ws.sequence_pos);
        }
    }
    H.tag('K');
    for (const std::deque<Task>* q : {&sd.tasks, &sd.pending_tasks}) {
        H.u((u64)q->size());
        for (auto& k : *q) {
            H.u((u64)k.kind); H.u(k.alive);
            if (k.kind == TK_PROJECTILE) {
                const Projectile& pr = k.p;
                hf(H, pr.x); hf(H, pr.y); hf(H, pr.heading); hf(H, pr.speed); hf(H, pr.travelled); hf(H, pr.elapsed);
                H.u((u64)pr.pierce_left); H.u(pr.landed); H.u((u64)row(pr.has_target, pr.target_bloon));
            } else if (k.is_live3()) {
                hf(H, k.l->ox); hf(H, k.l->oy); hf(H, k.l->elapsed); hf(H, k.l->delay);  // [C10-6] boxed
                H.u((u64)row(k.l->has_target, k.l->target_bloon));
            } else if (k.kind == TK_COLLECTABLE || k.kind == TK_HOVER_COLLECT || k.kind == TK_RANDOMFIRE) {
                hf(H, k.c->x); hf(H, k.c->y); hf(H, k.c->value); hf(H, k.c->elapsed);
            }
        }
    }
    H.tag('S');
    for (const std::vector<WaveRuntime>* q : {&sd.spawner.natural_waves, &sd.spawner.send_queue}) {
        H.u((u64)q->size());
        for (auto& w : *q) {
            H.u((u64)w.bloon); H.u((u64)w.remaining_count); hf(H, w.interval); hf(H, w.timer); H.u(w.camo);
            H.u(w.regrow); H.u(w.sent); H.u((u64)w.bloonset); H.u(w.has_sender); H.u((u64)w.sender);
            H.u((u64)w.queued_tick);
            for (auto& m : w.modifiers) { hf(H, m.interval_multiplier); hf(H, m.remaining); }
        }
    }
    H.u((u64)sd.spawner.spawn_counter);
    if (!sd.spawner.self_queue.empty()) {  // [pwf] hashed only when used (digests without it unchanged)
        H.tag('Q');
        H.u((u64)sd.spawner.self_queue.size());
        for (auto& w : sd.spawner.self_queue) {
            H.u((u64)w.bloon); H.u((u64)w.remaining_count); hf(H, w.interval); hf(H, w.timer); H.u(w.camo);
            H.u(w.regrow); H.u((u64)w.bloonset); H.u((u64)w.sender); H.u((u64)w.queued_tick);
        }
    }
    for (auto& m : sd.spawn_modifiers) {
        H.u((u64)m.source); H.u((u64)m.owner_player); hf(H, m.remaining); H.u((u64)m.affects);
        hf(H, m.speed_multiplier); hf(H, m.interval_multiplier); hf(H, m.health_multiplier); H.u((u64)m.persists);
    }
    H.tag('R');
    const RoundSlot& rs = sd.round;
    H.u((u64)rs.round); H.u(rs.active); H.u((u64)rs.natural_alive); H.u(rs.has_completed_at); hf(H, rs.completed_at);
    hf(H, rs.spawn_window); H.u((u64)rs.pattern_round); H.u((u64)rs.pattern_pos);
    H.tag('P');
    hf(H, p.cash); hf(H, p.income); H.u((u64)p.lives); hf(H, p.income_timer); hf(H, p.income_multiplier);
    hf(H, p.game_time);
    for (auto& tr : p.powers) { H.u((u64)tr.power); H.u((u64)tr.uses); H.u((u64)tr.max_uses); hf(H, tr.elapsed); }
    hf(H, p.global_power_lock); H.u((u64)p.send_unlock_reducers); H.u(p.game_over); hf(H, p.net_tick_timer);
    H.u(p.has_cursor); hf(H, p.cursor_x); hf(H, p.cursor_y);
    for (i64 f : p.mirror_lag) H.u((u64)f);  // [send-mirror]
    for (auto& e : p.limited) { H.u((u64)e.first); H.u((u64)e.second); }  // [limited]
    H.tag('G');
    const RoundState& g = s.round;
    H.u((u64)g.current); H.u((u64)g.round_seed); H.u((u64)g.round_rng); H.u(g.has_host_completed);
    H.u(g.has_guest_completed); hf(H, g.host_completed_at); hf(H, g.guest_completed_at); hf(H, g.round_started_at);
    for (auto& t : g.timers) { hf(H, t.threshold); hf(H, t.elapsed); H.u((u64)t.round); H.u((u64)t.reason); }
    const std::string pre = "side" + std::to_string(slot) + ".";
    for (auto& st : s.streams)
        if (str_of(st.first).compare(0, pre.size(), pre) == 0) { H.u((u64)st.first); H.u(st.second); }
    H.tag('N');
    for (auto& m : s.network) {
        if (m.sender != slot && m.kind == K::lives) continue;  // the other side's leaks (absent in a shadow fork)
        hf(H, m.deliver_at); H.u((u64)m.sender); H.u((u64)m.kind); H.u((u64)m.posted_tick);
        if (m.kind == K::sent_wave || m.kind == K::bloon_boost || m.kind == K::round_complete)
            for (auto& kv : m.payload) {
                H.u((u64)kv.k);
                if (kv.v.t == Val::INT) H.u((u64)kv.v.i);
                else if (kv.v.t == Val::STR) H.u((u64)kv.v.s);
                else if (kv.v.t == Val::BOOL) H.u(kv.v.b);
            }
    }
    return H.h;
}

static PyObject* sim_side_fingerprint(PySim* self, PyObject* a) {
    SIM_GUARD(self, nullptr);
    int slot;
    if (!sim_slot_arg(a, &slot)) return nullptr;
    return PyLong_FromUnsignedLongLong((unsigned long long)side_fingerprint(*self->s, slot));
}

static PyMethodDef SIM_METHODS[] = {
    {"step", (PyCFunction)(void (*)(void))sim_step, METH_FASTCALL | METH_KEYWORDS,
     "step(n, skip_first=False, stop=None) -> (ticks run, code): 0 done, 1 match over, 2 needs Python, 3 stopped, "
     "4 [C10-1] the shadow fork became invalid (shadow_reason)."},
    {"state_hash", (PyCFunction)(void (*)(void))sim_state_hash, METH_VARARGS | METH_KEYWORDS,
     "[C5] state_hash(logs=False) -> 64-bit hash of the exported state (fs_hash.cpp; not the Python state_digest)."},
    {"observation", (PyCFunction)(void (*)(void))sim_observation, METH_FASTCALL,
     "[D] observation(player, vis, since_tick, pre_events, pre_results) -> Observation | str (fs_obs.cpp)."},
    {"outcome", (PyCFunction)sim_outcome, METH_NOARGS,
     "[D] (tick, round, result|None, lives, cash, income, rejected) without an export."},
    {"clone", (PyCFunction)sim_clone, METH_NOARGS, "Independent copy."},
    {"dump", (PyCFunction)sim_dump, METH_VARARGS, "Export pack (bloonsim/fast/bridge.py); dump(True): without bloons."},
    {"clear_log", (PyCFunction)sim_clear_log, METH_NOARGS, "Forget the new events / action results."},
    {"submit", (PyCFunction)sim_submit, METH_VARARGS, "Queue a natively applied action."},
    {"lives", (PyCFunction)sim_lives, METH_O, ""},
    {"game_over", (PyCFunction)sim_game_over, METH_O, ""},
    {"cash", (PyCFunction)sim_cash, METH_O, ""},
    {"income", (PyCFunction)sim_income, METH_O, ""},
    {"queue_len", (PyCFunction)sim_queue_len, METH_O, ""},
    {"inflight_sends", (PyCFunction)sim_inflight_sends, METH_O, ""},
    {"queued_against", (PyCFunction)sim_queued_against, METH_O, "match.sends.queued_against (the sender's mirror)."},
    {"sent_alive", (PyCFunction)sim_sent_alive, METH_O, ""},
    {"sent_leaked", (PyCFunction)sim_sent_leaked, METH_O, "the lives a side lost to sent bloons (stats leaked_sent_rbe)"},
    {"n_bloons", (PyCFunction)sim_n_bloons, METH_O, ""},
    {"bloon_rows", (PyCFunction)sim_bloon_rows, METH_O, "[C9-1] (rows in the columns, purged rows) of a side (tests)"},
    {"alive_bloons", (PyCFunction)sim_alive_bloons, METH_O, "(type_idx, route, distance, camo, regrow) bytes of a side's alive bloons"},
    {"result", (PyCFunction)sim_result, METH_NOARGS, ""},
    {"results_since", (PyCFunction)sim_results_since, METH_O, ""},
    {"apply_status", (PyCFunction)sim_apply_status, METH_VARARGS, "engine.status.apply_status (tests)."},
    {"queue_head", (PyCFunction)sim_queue_head, METH_O,
     "[C10-7] (bloonset, remaining_count, quantity, timer, interval, any_interval_modifier) of the side's send-queue "
     "head, or None (no export)."},
    {"record_reference", (PyCFunction)sim_record_reference, METH_O,
     "[C10-1] record_reference(slot): record slot S's round flow on this two-field fork (the shadow reference)."},
    {"reference", (PyCFunction)sim_reference, METH_NOARGS,
     "[C10-1] (1, slot, base_hash, t0, t_end, starts, completions, draws): the reference recorded so far."},
    {"set_shadow", (PyCFunction)sim_set_shadow, METH_VARARGS,
     "[C10-1] set_shadow(slot, ref): do not step slot S's field (ValueError 'CODE: why' when refused)."},
    {"shadow_mark", (PyCFunction)sim_shadow_mark, METH_O, "[C10-1] shadow_mark(reason): invalidate the shadow fork."},
    {"side_fingerprint", (PyCFunction)sim_side_fingerprint, METH_O,
     "[C10-1] side_fingerprint(slot) -> 64-bit hash of side / player slot without ids (tests)."},
    {nullptr, nullptr, 0, nullptr}};

static PyGetSetDef SIM_GETSET[] = {
    {"tick", (getter)sim_get_tick, nullptr, nullptr, nullptr},
    {"action_seq", (getter)sim_get_action_seq, (setter)sim_set_action_seq, nullptr, nullptr},
    {"round", (getter)sim_get_round, nullptr, nullptr, nullptr},
    {"n_results", (getter)sim_get_n_results, nullptr, nullptr, nullptr},
    {"n_pending", (getter)sim_get_n_pending, nullptr, nullptr, nullptr},
    {"next_pending_tick", (getter)sim_get_next_pending_tick, nullptr, nullptr, nullptr},
    {"shadow_reason", (getter)sim_get_shadow_reason, nullptr, nullptr, nullptr},  // [C10-1]
    {"shadow_slot", (getter)sim_get_shadow_slot, nullptr, nullptr, nullptr},
    {"shadow_id0", (getter)sim_get_shadow_id0, nullptr, nullptr, nullptr},
    {"shadow_progress", (getter)sim_get_shadow_progress, nullptr, nullptr, nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr}};

// [C5] module functions
static PyObject* mod_gil_stats(PyObject*, PyObject*) {
    return Py_BuildValue("{s:L,s:L,s:L,s:L,s:O}", "nogil_ticks", (long long)g_nogil_ticks.load(), "gil_ticks",
                         (long long)g_gil_ticks.load(), "nogil_chunks", (long long)g_nogil_chunks.load(),
                         "intern_violations", (long long)g_intern_violations.load(), "release",
                         g_release_gil.load() ? Py_True : Py_False);
}
static PyObject* mod_set_release_gil(PyObject*, PyObject* on) {
    int v = PyObject_IsTrue(on);
    if (v < 0) return nullptr;
    bool old = g_release_gil.exchange(v != 0);
    return PyBool_FromLong(old);
}
static PyObject* mod_reset_gil_stats(PyObject*, PyObject*) {
    g_nogil_ticks = 0;
    g_gil_ticks = 0;
    g_nogil_chunks = 0;
    g_intern_violations = 0;
    Py_RETURN_NONE;
}

static PyObject* mod_obs_register(PyObject*, PyObject* spec) {
    EngineWrite xl;  // [D] interns the event kind / reject reason values
    return obs_register(spec);
}

static PyObject* mod_prof_reset(PyObject*, PyObject*);  // [C4a] FS_PROFILE timers (defined below)
static PyObject* mod_prof_table(PyObject*, PyObject*);
static PyObject* mod_prof_sample(PyObject*, PyObject*);  // [C4b] FS_PROFILE sampler
static PyObject* mod_prof_samples(PyObject*, PyObject*);
static PyObject* mod_prof_slots(PyObject*, PyObject*);  // [C10-1] per-slot accumulators (defined below)

static PyMethodDef MODULE_METHODS[] = {
    {"prof_sample", (PyCFunction)mod_prof_sample, METH_O, "[C4b] start (hz > 0) / stop (0) the SIGPROF sampler"},
    {"prof_samples", (PyCFunction)mod_prof_samples, METH_NOARGS, "[C4b] (module base, [stack tuples]) and clear"},
    {"prof_reset", (PyCFunction)mod_prof_reset, METH_NOARGS, "[C4a] clear the FS_PROFILE timers"},
    {"prof_table", (PyCFunction)mod_prof_table, METH_NOARGS, "[C4a] FS_PROFILE timer table (None without FS_PROFILE)"},
    {"gil_stats", (PyCFunction)mod_gil_stats, METH_NOARGS,
     "[C5] {nogil_ticks, gil_ticks, nogil_chunks, intern_violations, release}: ticks stepped without / with the GIL."},
    {"set_release_gil", (PyCFunction)mod_set_release_gil, METH_O,
     "[C5] Enable / disable GIL-free runs of Sim.step (process-wide); returns the previous setting."},
    {"reset_gil_stats", (PyCFunction)mod_reset_gil_stats, METH_NOARGS, "[C5] Zero the gil_stats counters."},
    {"obs_register", (PyCFunction)mod_obs_register, METH_O,
     "[D] Register the Observation dataclasses for Sim.observation (bloonsim/fast/obs.py)."},
    {"lattice_register", (PyCFunction)fslat::mod_lattice_register, METH_O,
     "[live-cpp-lattice] Register RushPlan / SendOrder / PlanPrior for build_plans (bloonsim/decision/rushes.py)."},
    {"build_plans", (PyCFunction)(void (*)(void))fslat::mod_build_plans, METH_FASTCALL,
     "[live-cpp-lattice] build_plans(lat, comp, counts, shares, frac, level, spacings, modes, skip) -> "
     "rushes.Lattice._build's plans (fs_lattice.cpp), or None: run the Python code."},
    {"lattice_stats", (PyCFunction)fslat::mod_lattice_stats, METH_NOARGS,
     "[live-cpp-lattice] {calls, fallbacks, plans} of build_plans since the last reset."},
    {"lattice_reset_stats", (PyCFunction)fslat::mod_lattice_reset_stats, METH_NOARGS,
     "[live-cpp-lattice] Zero the build_plans counters."},
    {"prof_slots", (PyCFunction)mod_prof_slots, METH_NOARGS,
     "[C10-1] (ticks, tick_ns, (field_ns0, rest_ns0), (field_ns1, rest_ns1)) per-slot step_tick time (None without "
     "FS_PROFILE)"},
    {nullptr, nullptr, 0, nullptr}};

}  // namespace fs

// ------------------------------------------------------------------------------------------------------------
// module
// ------------------------------------------------------------------------------------------------------------

#ifdef FS_PROFILE
// [C4a] count the module's heap allocations (profile builds only; -fvisibility=hidden keeps the replacement local)
void* operator new(size_t n) {
    fs::g_prof.calls[fs::PR_CNT_ALLOC]++;
    void* p = std::malloc(n ? n : 1);
    if (!p) throw std::bad_alloc();
    return p;
}
void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, size_t) noexcept { std::free(p); }
#endif

namespace fs {
// [C4a] FS_PROFILE timers (fs_prof.h): prof_reset() clears them, prof_table() -> str (None without FS_PROFILE)
static PyObject* mod_prof_reset(PyObject*, PyObject*) {
#ifdef FS_PROFILE
    fs::g_prof = fs::ProfAcc{};
#endif
    Py_RETURN_NONE;
}
static PyObject* mod_prof_table(PyObject*, PyObject*) {
#ifdef FS_PROFILE
    static const char* names[fs::PR_N] = {
        "tick", "apply_actions", "network", "round_start_timers", "BLOONS", "TASKS", "TOWERS", "ROUND_SPAWNING",
        "AIRCRAFT", "CLEAN_TARGETS", "rest (profile/round end/income)", "  build_grid", "  select_target",
        "  rows_in_range", "  filter", "  find_target", "  scan_distance_grid", "  process_weapon", "  fire",
        "  process_projectile", "  projectile move", "  projectile collide", "  apply_damage", "  tick_statuses",
        "  bloon move", "  pops / leaks / regrows", "  spawn_projectile", "  bloon compaction", "  find_weapon_target", "  # scan cells", "  # scan rows", "  # eligibility tests", "  # operator new",
        "  (count) on_collision", "  (count) hit_moabs growth", "  (count) ring_add", "  (count) apply_damage stats",
        "  (count) status task", "  (count) projectile sub-tasks"};
    const fs::ProfAcc& a = fs::g_prof;
    double ticks = a.ticks ? (double)a.ticks : 1.0;
    std::string out;
    char line[200];
    std::snprintf(line, sizeof line, "%-34s %10s %10s %12s %11s\n", "phase / kernel", "us/tick", "calls/tick", "ns/call",
                  "allocs/tick");
    out += line;
    for (int i = 0; i < fs::PR_N; i++) {
        if (!a.calls[i]) continue;
        std::snprintf(line, sizeof line, "%-34s %10.3f %10.2f %12.1f %11.2f\n", names[i], a.ns[i] / ticks / 1000.0,
                      (double)a.calls[i] / ticks, a.ns[i] / (double)a.calls[i], (double)a.allocs[i] / ticks);
        out += line;
    }
    std::snprintf(line, sizeof line,
                  "ticks: %llu (sizeof Task %zu, Projectile %zu, LiveTask %zu, ColTask %zu, Tower %zu, Val %zu)\n",
                  (unsigned long long)a.ticks, sizeof(fs::Task), sizeof(fs::Projectile), sizeof(fs::LiveTask),
                  sizeof(fs::ColTask), sizeof(fs::Tower), sizeof(fs::Val));
    out += line;
    return PyUnicode_FromString(out.c_str());
#else
    Py_RETURN_NONE;
#endif
}
#ifdef FS_PROFILE
static void prof_sig(int, siginfo_t*, void* ucv) {
    if (!g_samp_on) return;
    size_t i = g_samp_n;
    if (i >= SAMP_CAP) return;
    ucontext_t* u = (ucontext_t*)ucv;
    uintptr_t* o = g_samp[i];
    o[0] = (uintptr_t)u->uc_mcontext->__ss.__pc;
    o[1] = (uintptr_t)u->uc_mcontext->__ss.__lr;
    uintptr_t fp = (uintptr_t)u->uc_mcontext->__ss.__fp;
    size_t k = 2;
    for (; k < SAMP_DEPTH; k++) {
        if (fp == 0 || (fp & 7)) break;
        uintptr_t nfp = ((uintptr_t*)fp)[0];
        o[k] = ((uintptr_t*)fp)[1];
        if (nfp <= fp || nfp - fp > (1u << 20)) { k++; break; }
        fp = nfp;
    }
    for (; k < SAMP_DEPTH; k++) o[k] = 0;
    g_samp_n = i + 1;
}
#endif
static PyObject* mod_prof_sample(PyObject*, PyObject* hz) {
#ifdef FS_PROFILE
    long v = PyLong_AsLong(hz);
    if (v < 0 && PyErr_Occurred()) return nullptr;
    struct itimerval it = {};
    if (v > 0) {
        struct sigaction sa = {};
        sa.sa_sigaction = prof_sig;
        sa.sa_flags = SA_SIGINFO | SA_RESTART;
        sigemptyset(&sa.sa_mask);
        sigaction(SIGPROF, &sa, nullptr);
        it.it_interval.tv_usec = it.it_value.tv_usec = 1000000 / v;
        g_samp_on = 1;
        setitimer(ITIMER_PROF, &it, nullptr);
    } else {
        setitimer(ITIMER_PROF, &it, nullptr);
        g_samp_on = 0;
    }
#endif
    Py_RETURN_NONE;
}
static PyObject* mod_prof_samples(PyObject*, PyObject*) {
#ifdef FS_PROFILE
    Dl_info di;
    dladdr((void*)&mod_prof_samples, &di);
    PyObject* lst = PyList_New(0);
    for (size_t i = 0; i < g_samp_n; i++) {
        PyObject* t = PyTuple_New(SAMP_DEPTH);
        for (size_t k = 0; k < SAMP_DEPTH; k++) PyTuple_SET_ITEM(t, k, PyLong_FromUnsignedLongLong(g_samp[i][k]));
        PyList_Append(lst, t);
        Py_DECREF(t);
    }
    g_samp_n = 0;
    return Py_BuildValue("(KN)", (unsigned long long)(uintptr_t)di.dli_fbase, lst);
#else
    Py_RETURN_NONE;
#endif
}
static PyObject* mod_prof_slots(PyObject*, PyObject*) {
#ifdef FS_PROFILE
    const fs::ProfAcc& a = fs::g_prof;
    return Py_BuildValue("(Kd(dd)(dd))", (unsigned long long)a.ticks, a.tick_ns, a.slot_field_ns[0],
                         a.slot_rest_ns[0], a.slot_field_ns[1], a.slot_rest_ns[1]);
#else
    Py_RETURN_NONE;
#endif
}
}  // namespace fs

static PyModuleDef MODULE = {PyModuleDef_HEAD_INIT, "_cfull", "bloonsim full-tick C++ engine", -1, fs::MODULE_METHODS};

PyMODINIT_FUNC PyInit__cfull(void) {
    using namespace fs;
    init_keys();
    init_keys2();
    init_keys_mod();
    init_keys_actions();
    init_keys_air();
    init_keys_sub();  // package 7
    init_keys_powers();
    for (const char* p : PREWARM) intern(std::string(p));  // [C5] GIL-free ticks only read the intern table
    DataType.tp_name = "bloonsim._cfull.Data";
    DataType.tp_basicsize = sizeof(PyData);
    DataType.tp_flags = Py_TPFLAGS_DEFAULT;
    DataType.tp_new = data_new;
    DataType.tp_dealloc = (destructor)data_dealloc;
    DataType.tp_methods = DATA_METHODS;
    if (PyType_Ready(&DataType) < 0) return nullptr;
    SimType.tp_name = "bloonsim._cfull.Sim";
    SimType.tp_basicsize = sizeof(PySim);
    SimType.tp_flags = Py_TPFLAGS_DEFAULT;
    SimType.tp_new = sim_new;
    SimType.tp_dealloc = (destructor)sim_dealloc;
    SimType.tp_methods = SIM_METHODS;
    SimType.tp_getset = SIM_GETSET;
    if (PyType_Ready(&SimType) < 0) return nullptr;
    PyObject* m = PyModule_Create(&MODULE);
    if (!m) return nullptr;
    Py_INCREF(&DataType);
    PyModule_AddObject(m, "Data", (PyObject*)&DataType);
    Py_INCREF(&SimType);
    PyModule_AddObject(m, "Sim", (PyObject*)&SimType);
    {
        const size_t np = sizeof(PREWARM) / sizeof(PREWARM[0]);
        PyObject* pw = PyTuple_New((Py_ssize_t)np);
        if (!pw) return nullptr;
        for (size_t i = 0; i < np; i++) PyTuple_SET_ITEM(pw, (Py_ssize_t)i, PyUnicode_FromString(PREWARM[i]));
        PyModule_AddObject(m, "PREWARMED", pw);
    }
    PyModule_AddIntConstant(m, "NOGIL_MIN_TICKS", (long)NOGIL_MIN_TICKS);
    // bump with every pack-format change; bloonsim/fast ignores a stale build
    // 3: spawner tuple without head_starts_next_tick (G4); 4: tower spec packs with fire positions, TargetsIndependently,
    // MultiFire offset angles (wave 1 re-sync); 5: typed status params (fs_status_io.cpp), TT_STATUS nodes, spec
    // placement_radius; 6: tower tuple + bank, collectable / hover_collect / randomfire task tuples (package 5);
    // 7: tower / projectile packs carry modifiers / snapshots, modifier live-task packs, TowerModifier nodes, AoE
    // use_range_modifier, projectile lifetime_raw (package 4); 8: [C3] native tower actions (pending extra tuple,
    // loadouts in the config tuple, the actions pack, spec "life", Data.add_mask / set_spec_compiler, Sim.step stop);
    // 9: package 6 aircraft (tower tuple + AirState tuple, player tuple + cursor, spec "air", ForwardFiring weapons);
    // 10: [package 2] side tuple + homing, projectile nodes mvs / harpoon / rbe, Damage inform_from_parent, weapon
    // use_store / store_cap; 11: [package 7] tower tuple + (lifetime_left, round_lifetime_left), node "sub" (CreateTower,
    // OverclockTask, RandomFire placement search); 12: [package 3] live tuples timer / timerfire / effect / aoe / chain /
    // sacrifice, node "x3", route local points, randomfire path_only + user_tower; 14: [pkg1+] weapon-status nodes
    // (IceShards / ViralFrost) compiled, projectile private "wse_src" (RemoveStatusEffect: package 3's
    // TT3_REMOVE_STATUS); 15: [package 8] spec "power" entry (+ "mega" / "target" / "instant" / "fot_retarget"),
    // TowerModifier modify_moving, ("sabotage_profile" / "fireovertime" / "screenwipe", ...) live tasks, power node
    // fields and "obj", the live tuples' embedded spec, add_map's shield points (fs_powers.cpp); 16: [package 6+]
    // AirState curves / custom_path, AirSpec duration, node "launch", projectile gone_tower as a shared GoneTower;
    // 17: [C4a] projectile private dict built on export (lazy_priv), weapon aim kept unevaluated (aim_v / aim()),
    // the hot-loop work of PERFORMANCE.md 10.9; 18: [sim-cobra] node codes 47-49 (BloonAdjustment / BoostReducer /
    // PlayerDamage: "br_kind" / "br_amount" / "pd_amount" / "pd_min_health"), TransferGame as TT_AIR_REPORT, the tower
    // flags bloon_adjustment / boost_reducer / bloon_round_reducer and the "player_damage" message run natively;
    // 19: [C8-5] weapon private "disabled_tasks" carried and read (the WeaponSt mirror: a build without it would
    // ignore the runtime set), node code 46 (ChangeSubtaskEnabled) with x3 "to_enable" / "to_disable"
    // 21: [pwf] the spawner pack carries the self queue (4 items); [ug-hold] the bloons pack carries ug_hold (28 items)
    // 23: [portP7] the tower modifier task pack carries persists (32 items), TowerModifier nodes "persists"
    // 24: [redeploy] the side pack's mask modifiers, the AirState pack's redeploy tuple
    // 25: the "transfer_game" live tuple (TransferState) and node code 55 (TransferGame, "tg_cd") run natively
    // 26: [limited] the player pack carries PlayerState.limited (20 items), PlayerView.limited_towers
    // 27: [pw-bloon] the bloons pack carries upgrade_to (29 items)
    // 28: [ug-hold] ug_hold values are the inherited gap flag (a bool), the route tuple carries gaps / ug_raw (14 items)
    PyModule_AddIntConstant(m, "ABI", 28);
    return m;
}
