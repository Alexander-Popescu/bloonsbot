// Statuses <-> Python: StatusInstance tuples (bloonsim/fast/bridge.py _status_pack / _status_unpack) with their
// params dicts rebuilt key by key in Python's insertion order and value types, GoneTower objects (one Python object
// per Bloons::gone entry per export, so shared references stay shared), the compiled StatusEffect task
// (status_spec_from_py) and the Bloon Boost params.
#include "fs_decl.h"

namespace fs {

static const char* const kStatusNames[39] = {
    "Ice", "Glue", "GlueOnTrack", "Napalm", "MoveToPath", "TempestTornado", "Stun", "CrippleMOAB", "ViralFrost",
    "IceShards", "Regen", "Camo", "MultiLayerDamage", "Permafrost", "Slow", "Sabotage", "SignalFlare",
    "AbsoluteZero", "AbsoluteZeroPermafrost", "Foam", "BloonSpeedBoost", "BloonSpeedBoostEffect", "Freeplay",
    "ShredBloon", "MoveOnCurve", "DazeEffect", "VacStatus", "BloonChipperSuck", "DamageOverTime", "Misdirection",
    "DiminishingReturns", "RBEDamage", "HoldBloon", "DamageMultiplier", "MOABSlow", "MOABSpeedBoostEffect",
    "MOABHealthBoostEffect", "StrongGlueTop", "StrongGlueBottom"};

static u64 status_flag_of(const std::string& name) {  // STATUS_FLAGS.get(name, 0)
    for (int i = 0; i < 39; i++)
        if (name == kStatusNames[i]) return 1ull << i;
    return 0;
}

// ---- Python value helpers ----

static bool py_truthy(PyObject* o) {
    if (!o) return false;
    int r = PyObject_IsTrue(o);
    if (r < 0) { PyErr_Clear(); return false; }
    return r > 0;
}
static bool py_to_double(PyObject* o, double* out) {  // float(x)
    double v = PyFloat_AsDouble(o);
    if (v == -1.0 && PyErr_Occurred()) { PyErr_Clear(); return false; }
    *out = v;
    return true;
}
static bool py_to_int(PyObject* o, i64* out) {  // int(x) (floats truncate)
    if (PyFloat_Check(o)) {
        double v = PyFloat_AS_DOUBLE(o);
        if (!std::isfinite(v)) return false;
        *out = (i64)std::trunc(v);
        return true;
    }
    if (PyLong_Check(o)) {
        long long v = PyLong_AsLongLong(o);
        if (v == -1 && PyErr_Occurred()) { PyErr_Clear(); return false; }
        *out = v;
        return true;
    }
    return false;
}
static inline PyObject* dget_py(PyObject* d, const char* k) { return PyDict_GetItemString(d, k); }  // borrowed
static bool is_float(PyObject* o) { return o && PyFloat_CheckExact(o); }
static bool is_int(PyObject* o) { return o && PyLong_CheckExact(o); }
static bool is_bool(PyObject* o) { return o && PyBool_Check(o); }

// a list / tuple of str -> interned names (false on another shape)
static bool str_list(PyObject* o, std::vector<int>* out) {
    if (!(PyList_Check(o) || PyTuple_Check(o))) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(o);
    for (Py_ssize_t i = 0; i < n; i++) {
        PyObject* x = PySequence_Fast_GET_ITEM(o, i);
        if (!PyUnicode_Check(x)) return false;
        out->push_back(intern(x));
    }
    return true;
}
// status._filter_ok's view of a TargetingFilter; false = a shape it cannot evaluate exactly
static bool filter_from_py(PyObject* flt, StatusFilter* f, bool* has) {
    *has = py_truthy(flt);
    if (!*has) return true;
    if (!PyDict_Check(flt)) return false;
    for (int side = 0; side < 2; side++) {
        PyObject* part = dget_py(flt, side == 0 ? "Include" : "Exclude");
        if (!part || !py_truthy(part)) continue;
        if (!PyDict_Check(part)) return false;
        if (PyObject* bt = dget_py(part, "BloonType")) {
            std::vector<int>& v = side == 0 ? f->inc_types : f->exc_types;
            if (!str_list(bt, &v)) return false;
            (side == 0 ? f->has_inc_type : f->has_exc_type) = true;
        }
        if (PyObject* se = dget_py(part, "StatusEffect")) {
            std::vector<int> names;
            if (!str_list(se, &names)) return false;
            u64 bits = 0;
            for (int nm : names) bits |= status_flag_of(str_of(nm));
            (side == 0 ? f->inc_bits : f->exc_bits) = bits;
            (side == 0 ? f->has_inc_st : f->has_exc_st) = true;
        }
    }
    return true;
}

// the cached reads of a generic params dict (d already filled)
static void params_cache(PyObject* src, StatusParams* p) {
    PyObject* v;
    if ((v = dget_py(src, "RangeFromTower")) && v != Py_None) {
        p->has_rft = true;
        if (!py_to_double(v, &p->rft)) p->ok = false;
    }
    p->use_trm = py_truthy(dget_py(src, "UseTowerRangeModifier"));
    if ((v = dget_py(src, "Amount")) && !py_to_int(v, &p->amount)) p->ok = false;
    p->ignore_immunity = py_truthy(dget_py(src, "IgnoreImmunity"));
    p->allow_override = py_truthy(dget_py(src, "AllowTimeRemainingOverride"));
    v = dget_py(src, "RemoveOnPop");
    p->remove_on_pop = v ? py_truthy(v) : true;
    p->flag74 = py_truthy(dget_py(src, "flag_0x74"));
    p->stop_path = py_truthy(dget_py(src, "stop_path"));
    v = dget_py(src, "Status");
    p->is_foam = v && PyUnicode_Check(v) && PyUnicode_CompareWithASCIIString(v, "Foam") == 0;
    if (!filter_from_py(dget_py(src, "TargetingFilter"), &p->filter, &p->has_filter)) p->ok = false;
    PyObject* m = dget_py(src, "Multiplier");
    if (!m) m = dget_py(src, "Amount");
    if (m) {
        p->has_dm_mult = true;
        if (!py_to_double(m, &p->dm_mult)) p->ok = false;
    }
    if ((v = dget_py(src, "Add")) && !py_to_double(v, &p->dm_add)) p->ok = false;
}

// a StatusParams from a Python dict: every key except `skip1` / `skip2` (nullptr = none), then optional extra key
static std::shared_ptr<const StatusParams> params_from_dict(PyObject* src, const char* skip1, const char* skip2,
                                                           const char* extra_key, PyObject* extra_val) {
    auto p = std::make_shared<StatusParams>();
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    while (PyDict_Next(src, &pos, &k, &v)) {
        if (!PyUnicode_Check(k)) { p->ok = false; continue; }
        if (skip1 && PyUnicode_CompareWithASCIIString(k, skip1) == 0) continue;
        if (skip2 && PyUnicode_CompareWithASCIIString(k, skip2) == 0) continue;
        KV kv;
        kv.k = intern(k);
        val_from_py(v, &kv.v);
        p->d.push_back(std::move(kv));
    }
    PyObject* cache_src = src;
    PyObject* tmp = nullptr;
    if (extra_key) {
        KV kv;
        kv.k = intern(extra_key);
        val_from_py(extra_val, &kv.v);
        dset(p->d, kv.k, kv.v);
        tmp = PyDict_Copy(src);
        PyDict_SetItemString(tmp, extra_key, extra_val);
        cache_src = tmp;
    }
    params_cache(cache_src, p.get());
    Py_XDECREF(tmp);
    return p;
}

bool status_filter_from_py(PyObject* flt, StatusFilter* f, bool* has) { return filter_from_py(flt, f, has); }

std::shared_ptr<const StatusParams> boost_params(int source, i64 modifier_id) {
    auto p = std::make_shared<StatusParams>();
    p->d.push_back(KV{K::source, Val::st(source)});
    p->d.push_back(KV{K::modifier_id, Val::in(modifier_id)});
    return p;
}

// ---- the compiled StatusEffect task ----

bool status_spec_from_py(PyObject* params, StatusSpec* sp) {
    if (!PyDict_Check(params)) { PyErr_SetString(PyExc_TypeError, "status params must be a dict"); return false; }
    PyObject* v = dget_py(params, "Status");
    std::string name = (v && PyUnicode_Check(v)) ? PyUnicode_AsUTF8(v) : "";
    sp->name = intern(name);
    sp->name_bit = status_flag_of(name);
    sp->type_bit = name == "Foam" ? ST_SIGNALFLARE : sp->name_bit;
    sp->no_branch = name == "Misdirection" || name == "DiminishingReturns";
    sp->kill = py_truthy(dget_py(params, "Kill"));
    sp->can_pop_all = py_truthy(dget_py(params, "CanPopAllBloons"));
    sp->ignore_immunity = py_truthy(dget_py(params, "IgnoreImmunity"));
    sp->allow_override = py_truthy(dget_py(params, "AllowTimeRemainingOverride"));
    bool ok = true;
    double x;
    i64 n;
    if ((v = dget_py(params, "PercentageChance"))) { ok &= py_to_double(v, &x); sp->chance = f32(x); }
    if ((v = dget_py(params, "DiminishingReturnsDur")) && py_truthy(v)) {
        ok &= py_to_double(v, &x);
        sp->dr_dur = f32(x);
        sp->has_dr = sp->dr_dur > 0.0;
    }
    if ((v = dget_py(params, "DiminishingReturnsMult"))) { ok &= py_to_double(v, &x); sp->dr_mult = f32(x); }
    if ((v = dget_py(params, "DiminishingReturnsMax"))) { ok &= py_to_int(v, &n); sp->dr_max = n; }
    v = dget_py(params, "Duration");
    if (v && v != Py_None) {
        ok &= py_to_double(v, &x);
        sp->permanent = x < 0;
        sp->duration = f32(x);
    }
    if ((v = dget_py(params, "SpeedScale"))) { ok &= py_to_double(v, &x); sp->speed = f32(x); }
    if ((v = dget_py(params, "NumPersists"))) { ok &= py_to_int(v, &n); sp->num_persists = n; }
    if ((v = dget_py(params, "DamageRate"))) {
        ok &= py_to_double(v, &x);
        sp->damage_rate = f32(x);
        sp->shred_rate = f32(x);
    }
    if ((v = dget_py(params, "InitialTimer"))) { ok &= py_to_double(v, &x); sp->initial_timer = f32(x); }
    if ((v = dget_py(params, "Amount"))) { ok &= py_to_int(v, &n); sp->amount = n; }
    sp->shreds_multi = py_truthy(dget_py(params, "ShredsMultipleLayers"));
    // weapon statuses (status._fire_mode, _new_weapon_status)
    if ((v = dget_py(params, "FireMode")) && py_truthy(v)) {
        static const char* fm[] = {"FireOnApply", "FireOnPop", "FireOnRemove", "FireNormal", "FireOnCommand",
                                   "FireOnLastPop", "RemoveOnLastApply"};
        std::vector<int> names;
        if (PyUnicode_Check(v)) names.push_back(intern(v));
        else if (!str_list(v, &names)) ok = false;
        for (int nm : names)
            for (int i = 0; i < 7; i++)
                if (str_of(nm) == fm[i]) sp->fire_mode |= (1LL << i);
    }
    if ((v = dget_py(params, "ApplyDelay")) && py_truthy(v)) { ok &= py_to_int(v, &n); sp->apply_delay = n; }
    if ((v = dget_py(params, "MaxReapplies"))) { ok &= py_to_int(v, &n); sp->max_reapplies = n; }
    if ((v = dget_py(params, "ViralDepth")) && py_truthy(v)) { ok &= py_to_int(v, &n); sp->viral_depth = n; }
    if ((v = dget_py(params, "Duration")) && py_truthy(v)) { ok &= py_to_double(v, &x); sp->viral_duration = f32(x); }
    if (!filter_from_py(dget_py(params, "TargetingFilter"), &sp->filter, &sp->has_filter)) ok = false;
    sp->params = params_from_dict(params, "Tasks", nullptr, nullptr, nullptr);
    if (sp->type_bit == ST_MULTILAYER) {
        PyObject* kill = sp->kill ? Py_True : Py_False;
        sp->params_all = params_from_dict(params, nullptr, nullptr, "flag_0x74", kill);
    } else {
        sp->params_all = params_from_dict(params, nullptr, nullptr, nullptr, nullptr);
    }
    ok = ok && sp->params->ok && sp->params_all->ok;
    if (!ok) { PyErr_SetString(PyExc_ValueError, "StatusEffect params shape"); return false; }
    return true;
}

// ---- GoneTower objects ----

static PyObject* gone_tower_class() {
    static PyObject* cls = nullptr;
    if (!cls) {
        PyObject* m = PyImport_ImportModule("bloonsim.engine.status");
        if (!m) return nullptr;
        cls = PyObject_GetAttrString(m, "GoneTower");
        Py_DECREF(m);
    }
    return cls;
}
static int gone_from_py(PyObject* o, Bloons& b, std::vector<std::pair<PyObject*, int>>& memo) {
    for (auto& pr : memo)
        if (pr.first == o) return pr.second;
    PyObject* cls = gone_tower_class();
    if (!cls || !PyObject_IsInstance(o, cls)) { PyErr_SetString(PyExc_ValueError, "gone_tower type"); return -1; }
    GoneTower g;
    static const char* fields[] = {"id", "x", "y", "rng_state", "rotation_deg", "placement_radius",
                                   "last_weapon_timer"};
    for (int i = 0; i < 7; i++) {
        PyObject* a = PyObject_GetAttrString(o, fields[i]);
        if (!a) return -1;
        bool okv;
        if (i == 0 || i == 3) okv = is_int(a) && py_to_int(a, i == 0 ? &g.id : &g.rng_state);
        else {
            double* dst = i == 1 ? &g.x : i == 2 ? &g.y : i == 4 ? &g.rotation_deg : i == 5 ? &g.placement_radius
                                                                                            : &g.last_weapon_timer;
            okv = is_float(a) && py_to_double(a, dst);
        }
        Py_DECREF(a);
        if (!okv) { PyErr_Format(PyExc_ValueError, "gone_tower field %s", fields[i]); return -1; }
    }
    b.gone.push_back(g);
    int idx = (int)b.gone.size() - 1;
    memo.emplace_back(o, idx);
    return idx;
}
static PyObject* gone_to_py(const Bloons& b, int idx, std::vector<PyObject*>& cache) {
    if ((int)cache.size() < (int)b.gone.size()) cache.resize(b.gone.size(), nullptr);
    if (!cache[idx]) {
        const GoneTower& g = b.gone[idx];
        PyObject* cls = gone_tower_class();
        if (!cls) return nullptr;
        cache[idx] = PyObject_CallFunction(cls, "LddLddd", g.id, g.x, g.y, g.rng_state, g.rotation_deg,
                                           g.placement_radius, g.last_weapon_timer);
        if (!cache[idx]) return nullptr;
    }
    Py_INCREF(cache[idx]);
    return cache[idx];
}

// ---- StatusInstance tuples ----

// exactly these keys in this order (then an optional trailing "gone_tower")
static bool keys_are(PyObject* d, const std::vector<const char*>& keys, PyObject** gone) {
    *gone = nullptr;
    Py_ssize_t n = PyDict_Size(d);
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    size_t i = 0;
    while (PyDict_Next(d, &pos, &k, &v)) {
        if (i < keys.size()) {
            if (!PyUnicode_Check(k) || PyUnicode_CompareWithASCIIString(k, keys[i]) != 0) return false;
        } else if (i == keys.size() && PyUnicode_Check(k) && PyUnicode_CompareWithASCIIString(k, "gone_tower") == 0) {
            *gone = v;
        } else {
            return false;
        }
        i++;
    }
    return (size_t)n == keys.size() || ((size_t)n == keys.size() + 1 && *gone);
}
static bool f2(PyObject* o, double* out) {  // a tuple of two floats
    if (!PyTuple_CheckExact(o) || PyTuple_GET_SIZE(o) != 2) return false;
    PyObject* a = PyTuple_GET_ITEM(o, 0);
    PyObject* b = PyTuple_GET_ITEM(o, 1);
    if (!is_float(a) || !is_float(b)) return false;
    out[0] = PyFloat_AS_DOUBLE(a);
    out[1] = PyFloat_AS_DOUBLE(b);
    return true;
}
#define GF(key, dst) (is_float(dget_py(p, key)) && py_to_double(dget_py(p, key), &(dst)))
#define GI(key, dst) (is_int(dget_py(p, key)) && py_to_int(dget_py(p, key), &(dst)))
#define GB(key, dst) (is_bool(dget_py(p, key)) && ((dst) = dget_py(p, key) == Py_True, true))

static bool params_from_py(PyObject* p, StatusInst* st, Bloons& b, std::vector<std::pair<PyObject*, int>>& memo) {
    if (!PyDict_CheckExact(p)) return false;
    PyObject* gone = nullptr;
    bool ok = true;
    switch (st->bit) {
        case ST_SHRED:
            st->kind = SK_SHRED;
            ok = keys_are(p, {"rate0", "rate", "timer", "elapsed", "layers", "amount", "multi", "acc", "expired"},
                          &gone) &&
                 GF("rate0", st->rate0) && GF("rate", st->rate) && GF("timer", st->timer) &&
                 GF("elapsed", st->elapsed) && GI("layers", st->layers) && GI("amount", st->amount) &&
                 GB("multi", st->multi) && GF("acc", st->acc) && GB("expired", st->expired);
            break;
        case ST_MTP:
        case ST_TORNADO: {
            st->kind = SK_MTP;
            double rg[2];
            ok = keys_are(p, {"stop_path", "range", "speed", "init", "pos", "target", "dir"}, &gone) &&
                 GB("stop_path", st->stop_path) && f2(dget_py(p, "range"), rg) && GF("speed", st->speed) &&
                 GB("init", st->init) && f2(dget_py(p, "pos"), st->pos) && f2(dget_py(p, "target"), st->target) &&
                 f2(dget_py(p, "dir"), st->dir);
            st->rlo = rg[0];
            st->rhi = rg[1];
            break;
        }
        case ST_VAC:
            st->kind = SK_VAC;
            ok = keys_are(p, {"stop_path", "v", "arrived", "released", "hold", "expired"}, &gone) &&
                 GB("stop_path", st->stop_path) && f2(dget_py(p, "v"), st->v) && GB("arrived", st->arrived) &&
                 GB("released", st->released) && GF("hold", st->hold) && GB("expired", st->expired);
            break;
        case ST_CURVE: {
            st->kind = SK_CURVE;
            ok = keys_are(p, {"dist", "elapsed", "curve", "expired"}, &gone) && GF("dist", st->dist) &&
                 GF("elapsed", st->elapsed) && GB("expired", st->expired);
            PyObject* c = dget_py(p, "curve");
            if (ok && c != Py_None) {
                ok = PyTuple_CheckExact(c) && PyTuple_GET_SIZE(c) == 4;
                double p3[2];
                ok = ok && f2(PyTuple_GET_ITEM(c, 0), st->curve) && f2(PyTuple_GET_ITEM(c, 1), st->curve + 2) &&
                     f2(PyTuple_GET_ITEM(c, 2), st->curve + 4) && f2(PyTuple_GET_ITEM(c, 3), p3) &&
                     p3[0] == st->curve[4] && p3[1] == st->curve[5];
                st->curve[6] = st->curve[4];
                st->curve[7] = st->curve[5];
                st->has_curve = true;
            }
            break;
        }
        case ST_ICESHARDS:
        case ST_VIRAL: {
            st->kind = SK_WSE;
            PyObject* w = dget_py(p, "wse");
            ok = keys_are(p, {"wse"}, &gone) && w && PyDict_CheckExact(w);
            if (ok) {
                PyObject* g2;
                PyObject* p0 = p;
                p = w;
                ok = keys_are(w, {"fire_mode", "delay", "max_re", "popped_at_apply", "expired", "depth"}, &g2) &&
                     !g2 && GI("fire_mode", st->fire_mode) && GI("delay", st->delay) && GI("max_re", st->max_re) &&
                     GB("popped_at_apply", st->popped_at_apply) && GB("expired", st->expired) &&
                     GI("depth", st->depth);
                p = p0;
            }
            break;
        }
        case ST_DR: {
            st->kind = SK_DR;
            PyObject* tm = dget_py(p, "timers");
            PyObject* cn = dget_py(p, "counts");
            ok = keys_are(p, {"timers", "counts"}, &gone) && !gone && tm && cn && PyDict_CheckExact(tm) &&
                 PyDict_CheckExact(cn);
            Py_ssize_t pos = 0;
            PyObject *k, *v;
            while (ok && PyDict_Next(tm, &pos, &k, &v)) {
                i64 kb = 0;
                double x = 0;
                ok = is_int(k) && py_to_int(k, &kb) && is_float(v) && py_to_double(v, &x);
                st->dr_timers.emplace_back((u64)kb, x);
            }
            pos = 0;
            while (ok && PyDict_Next(cn, &pos, &k, &v)) {
                i64 kb = 0, x = 0;
                ok = is_int(k) && py_to_int(k, &kb) && is_int(v) && py_to_int(v, &x);
                st->dr_counts.emplace_back((u64)kb, x);
            }
            break;
        }
        default: {
            st->kind = SK_GENERIC;
            // "gone_tower" is the last key when present
            Py_ssize_t n = PyDict_Size(p), pos = 0, i = 0;
            PyObject *k, *v;
            bool has_gone = false;
            while (PyDict_Next(p, &pos, &k, &v)) {
                if (PyUnicode_Check(k) && PyUnicode_CompareWithASCIIString(k, "gone_tower") == 0) {
                    if (i != n - 1) ok = false;
                    gone = v;
                    has_gone = true;
                }
                i++;
            }
            st->P = params_from_dict(p, has_gone ? "gone_tower" : nullptr, nullptr, nullptr, nullptr);
            ok = ok && st->P->ok;
            break;
        }
    }
    if (!ok) return false;
    if (gone) {
        st->gone = gone_from_py(gone, b, memo);
        if (st->gone < 0) { PyErr_Clear(); return false; }
    }
    return true;
}

bool status_from_py(PyObject* o, StatusInst* st, Bloons& b, std::vector<std::pair<PyObject*, int>>& memo) {
    PyObject* t = PySequence_Fast(o, "status tuple");
    if (!t) return false;
    bool ok = PySequence_Fast_GET_SIZE(t) == 11;
    if (ok) {
        PyObject** it = PySequence_Fast_ITEMS(t);
        st->bit = PyLong_AsUnsignedLongLongMask(it[0]);
        ok = !PyErr_Occurred() && is_float(it[1]) && is_int(it[2]) && is_float(it[3]) && is_float(it[4]) &&
             is_float(it[5]) && is_float(it[10]) && is_bool(it[9]) && (it[6] == Py_None || is_int(it[6])) &&
             (it[7] == Py_None || is_int(it[7]));
        if (ok) {
            st->remaining = PyFloat_AS_DOUBLE(it[1]);
            py_to_int(it[2], &st->layers_left);
            st->speed_scale = PyFloat_AS_DOUBLE(it[3]);
            st->damage_rate = PyFloat_AS_DOUBLE(it[4]);
            st->dot_timer = PyFloat_AS_DOUBLE(it[5]);
            st->has_src_tower = it[6] != Py_None;
            if (st->has_src_tower) py_to_int(it[6], &st->source_tower);
            st->has_src_player = it[7] != Py_None;
            if (st->has_src_player) py_to_int(it[7], &st->source_player);
            st->permanent = it[9] == Py_True;
            st->duration = PyFloat_AS_DOUBLE(it[10]);
            ok = params_from_py(it[8], st, b, memo);
        }
    }
    Py_DECREF(t);
    if (!ok && !PyErr_Occurred()) PyErr_Format(PyExc_ValueError, "status %llx: unsupported field / params shape",
                                               (unsigned long long)st->bit);
    return ok;
}

static void put(PyObject* d, const char* k, PyObject* v) {  // d[k] = v (steals v)
    PyDict_SetItemString(d, k, v);
    Py_DECREF(v);
}
static PyObject* t2(const double* v) { return Py_BuildValue("(dd)", v[0], v[1]); }
static PyObject* pb(bool v) { return PyBool_FromLong(v); }

static PyObject* params_to_py(const StatusInst& st, const Bloons& b, std::vector<PyObject*>& cache) {
    PyObject* d;
    switch (st.kind) {
        case SK_SHRED:
            d = PyDict_New();
            put(d, "rate0", PyFloat_FromDouble(st.rate0)); put(d, "rate", PyFloat_FromDouble(st.rate));
            put(d, "timer", PyFloat_FromDouble(st.timer)); put(d, "elapsed", PyFloat_FromDouble(st.elapsed));
            put(d, "layers", PyLong_FromLongLong(st.layers)); put(d, "amount", PyLong_FromLongLong(st.amount));
            put(d, "multi", pb(st.multi)); put(d, "acc", PyFloat_FromDouble(st.acc)); put(d, "expired", pb(st.expired));
            break;
        case SK_MTP: {
            d = PyDict_New();
            double rg[2] = {st.rlo, st.rhi};
            put(d, "stop_path", pb(st.stop_path)); put(d, "range", t2(rg));
            put(d, "speed", PyFloat_FromDouble(st.speed)); put(d, "init", pb(st.init));
            put(d, "pos", t2(st.pos)); put(d, "target", t2(st.target)); put(d, "dir", t2(st.dir));
            break;
        }
        case SK_VAC:
            d = PyDict_New();
            put(d, "stop_path", pb(st.stop_path)); put(d, "v", t2(st.v)); put(d, "arrived", pb(st.arrived));
            put(d, "released", pb(st.released)); put(d, "hold", PyFloat_FromDouble(st.hold));
            put(d, "expired", pb(st.expired));
            break;
        case SK_CURVE:
            d = PyDict_New();
            put(d, "dist", PyFloat_FromDouble(st.dist)); put(d, "elapsed", PyFloat_FromDouble(st.elapsed));
            if (st.has_curve) {
                PyObject* end = t2(st.curve + 4);
                Py_INCREF(end);
                put(d, "curve", Py_BuildValue("(NNNN)", t2(st.curve), t2(st.curve + 2), end, end));
            } else {
                Py_INCREF(Py_None);
                put(d, "curve", Py_None);
            }
            put(d, "expired", pb(st.expired));
            break;
        case SK_WSE: {
            d = PyDict_New();
            PyObject* w = PyDict_New();
            put(w, "fire_mode", PyLong_FromLongLong(st.fire_mode)); put(w, "delay", PyLong_FromLongLong(st.delay));
            put(w, "max_re", PyLong_FromLongLong(st.max_re)); put(w, "popped_at_apply", pb(st.popped_at_apply));
            put(w, "expired", pb(st.expired)); put(w, "depth", PyLong_FromLongLong(st.depth));
            put(d, "wse", w);
            break;
        }
        case SK_DR: {
            d = PyDict_New();
            PyObject* tm = PyDict_New();
            for (auto& kv : st.dr_timers) {
                PyObject* k = PyLong_FromUnsignedLongLong(kv.first);
                PyObject* v = PyFloat_FromDouble(kv.second);
                PyDict_SetItem(tm, k, v);
                Py_DECREF(k); Py_DECREF(v);
            }
            PyObject* cn = PyDict_New();
            for (auto& kv : st.dr_counts) {
                PyObject* k = PyLong_FromUnsignedLongLong(kv.first);
                PyObject* v = PyLong_FromLongLong(kv.second);
                PyDict_SetItem(cn, k, v);
                Py_DECREF(k); Py_DECREF(v);
            }
            put(d, "timers", tm);
            put(d, "counts", cn);
            break;
        }
        default:
            d = st.P ? dict_to_py(st.P->d) : PyDict_New();
            break;
    }
    if (d && st.gone >= 0) {
        PyObject* g = gone_to_py(b, st.gone, cache);
        if (!g) { Py_DECREF(d); return nullptr; }
        put(d, "gone_tower", g);
    }
    return d;
}

PyObject* status_to_py(const StatusInst& st, const Bloons& b, std::vector<PyObject*>& cache) {
    PyObject* params = params_to_py(st, b, cache);
    if (!params) return nullptr;
    PyObject* src_t = st.has_src_tower ? PyLong_FromLongLong(st.source_tower) : (Py_INCREF(Py_None), Py_None);
    PyObject* src_p = st.has_src_player ? PyLong_FromLongLong(st.source_player) : (Py_INCREF(Py_None), Py_None);
    return Py_BuildValue("(KdLddNNNNOd)", (unsigned long long)st.bit, st.remaining, st.layers_left, st.speed_scale,
                         st.damage_rate, PyFloat_FromDouble(st.dot_timer), src_t, src_p, params,
                         st.permanent ? Py_True : Py_False, st.duration);
}

}  // namespace fs
