// Python <-> C++ conversion: interned strings, Val/Dict, the static Data pack and the state pack.
// The pack formats are defined by bloonsim/fast/static.py and bloonsim/fast/bridge.py (keep them in sync).
#include "fs.h"
#include "fs_decl.h"  // status_from_py / status_to_py (fs_status_io.cpp)

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// interning
// ------------------------------------------------------------------------------------------------------------

static std::vector<std::string> g_strs;
static std::vector<PyObject*> g_pystrs;
static std::unordered_map<std::string, int> g_idx;

int intern(const std::string& s) {
    auto it = g_idx.find(s);
    if (it != g_idx.end()) return it->second;
    int id = (int)g_strs.size();
    g_strs.push_back(s);
    PyObject* o = PyUnicode_FromStringAndSize(s.data(), (Py_ssize_t)s.size());
    if (o) PyUnicode_InternInPlace(&o);
    g_pystrs.push_back(o);
    g_idx.emplace(s, id);
    return id;
}
int intern(PyObject* str) {
    Py_ssize_t n;
    const char* p = PyUnicode_AsUTF8AndSize(str, &n);
    if (!p) return -1;
    return intern(std::string(p, (size_t)n));
}
const std::string& str_of(int id) { return g_strs[id]; }
PyObject* pystr(int id) { return g_pystrs[id]; }

// ------------------------------------------------------------------------------------------------------------
// Val / Dict
// ------------------------------------------------------------------------------------------------------------

PyObject* val_to_py(const Val& v) {
    switch (v.t) {
        case Val::NONE: Py_RETURN_NONE;
        case Val::BOOL: return PyBool_FromLong(v.b);
        case Val::INT: return PyLong_FromLongLong(v.i);
        case Val::FLT: return PyFloat_FromDouble(v.f);
        case Val::STR: { PyObject* o = pystr(v.s); Py_INCREF(o); return o; }
        case Val::OBJ: Py_INCREF(v.o); return v.o;
        case Val::LIST:
        case Val::TUPLE: {
            PyObject* o = v.t == Val::LIST ? PyList_New((Py_ssize_t)v.l.size()) : PyTuple_New((Py_ssize_t)v.l.size());
            if (!o) return nullptr;
            for (size_t i = 0; i < v.l.size(); i++) {
                PyObject* x = val_to_py(v.l[i]);
                if (!x) { Py_DECREF(o); return nullptr; }
                if (v.t == Val::LIST) PyList_SET_ITEM(o, (Py_ssize_t)i, x);
                else PyTuple_SET_ITEM(o, (Py_ssize_t)i, x);
            }
            return o;
        }
        case Val::DICT: return dict_to_py(v.d);
    }
    Py_RETURN_NONE;
}

bool val_from_py_deep(PyObject* o, Val* out) {
    if (o != nullptr && (PyList_CheckExact(o) || PyTuple_CheckExact(o))) {
        bool is_list = PyList_CheckExact(o);
        Py_ssize_t n = PySequence_Fast_GET_SIZE(o);
        std::vector<Val> xs((size_t)n);
        for (Py_ssize_t i = 0; i < n; i++)
            if (!val_from_py_deep(PySequence_Fast_GET_ITEM(o, i), &xs[(size_t)i])) return false;
        *out = is_list ? Val::list(std::move(xs)) : Val::tuple(std::move(xs));
        return true;
    }
    if (o != nullptr && PyDict_CheckExact(o)) {
        std::vector<KV> kvs;
        Py_ssize_t pos = 0;
        PyObject *k, *v;
        while (PyDict_Next(o, &pos, &k, &v)) {
            if (!PyUnicode_CheckExact(k)) { *out = Val::ob(o); return true; }  // non-str keys: keep the object
            KV kv;
            kv.k = intern(k);
            if (!val_from_py_deep(v, &kv.v)) return false;
            kvs.push_back(std::move(kv));
        }
        *out = Val::dict(std::move(kvs));
        return true;
    }
    return val_from_py(o, out);
}

bool val_eq(const Val& a, const Val& b) {
    auto num = [](const Val& v, double* x) {
        if (v.t == Val::INT) { *x = (double)v.i; return true; }
        if (v.t == Val::FLT) { *x = v.f; return true; }
        if (v.t == Val::BOOL) { *x = v.b ? 1.0 : 0.0; return true; }
        return false;
    };
    double x, y;
    if (num(a, &x) && num(b, &y)) {
        if (a.t == Val::INT && b.t == Val::INT) return a.i == b.i;
        return x == y;
    }
    if (a.t != b.t) {
        if (a.t == Val::OBJ || b.t == Val::OBJ) {
            PyObject* pa = val_to_py(a);
            PyObject* pb = val_to_py(b);
            int r = (pa && pb) ? PyObject_RichCompareBool(pa, pb, Py_EQ) : 0;
            Py_XDECREF(pa);
            Py_XDECREF(pb);
            if (r < 0) { PyErr_Clear(); return false; }
            return r == 1;
        }
        return false;
    }
    switch (a.t) {
        case Val::NONE: return true;
        case Val::STR: return a.s == b.s;
        case Val::OBJ: {
            if (a.o == b.o) return true;
            int r = PyObject_RichCompareBool(a.o, b.o, Py_EQ);
            if (r < 0) { PyErr_Clear(); return false; }
            return r == 1;
        }
        case Val::LIST:
        case Val::TUPLE:
            if (a.l.size() != b.l.size()) return false;
            for (size_t i = 0; i < a.l.size(); i++)
                if (!val_eq(a.l[i], b.l[i])) return false;
            return true;
        case Val::DICT:
            if (a.d.size() != b.d.size()) return false;
            for (auto& kv : a.d) {
                const Val* o = dget(b.d, kv.k);
                if (!o || !val_eq(kv.v, *o)) return false;
            }
            return true;
        default: return false;
    }
}

bool val_from_py(PyObject* o, Val* out) {
    if (o == nullptr || o == Py_None) { *out = Val::none(); return true; }
    if (PyBool_Check(o)) { *out = Val::bo(o == Py_True); return true; }
    if (PyLong_CheckExact(o)) {
        int overflow = 0;
        long long x = PyLong_AsLongLongAndOverflow(o, &overflow);
        if (overflow) { *out = Val::ob(o); return true; }
        *out = Val::in(x);
        return true;
    }
    if (PyFloat_CheckExact(o)) { *out = Val::fl(PyFloat_AS_DOUBLE(o)); return true; }
    if (PyUnicode_CheckExact(o)) { *out = Val::st(intern(o)); return true; }
    *out = Val::ob(o);
    return true;
}

PyObject* dict_to_py(const Dict& d) {
    PyObject* o = PyDict_New();
    if (!o) return nullptr;
    for (auto& kv : d) {
        PyObject* v = val_to_py(kv.v);
        if (!v || PyDict_SetItem(o, pystr(kv.k), v) < 0) { Py_XDECREF(v); Py_DECREF(o); return nullptr; }
        Py_DECREF(v);
    }
    return o;
}

bool dict_from_py(PyObject* o, Dict* out) {
    out->clear();
    if (o == nullptr || o == Py_None) return true;
    if (!PyDict_Check(o)) { PyErr_SetString(PyExc_TypeError, "expected a dict"); return false; }
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    while (PyDict_Next(o, &pos, &k, &v)) {
        if (!PyUnicode_Check(k)) { PyErr_SetString(PyExc_TypeError, "dict keys must be str"); return false; }
        KV kv;
        kv.k = intern(k);
        if (!val_from_py(v, &kv.v)) return false;
        out->push_back(kv);
    }
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// small parsing helpers
// ------------------------------------------------------------------------------------------------------------

struct Seq {  // PySequence_Fast wrapper
    PyObject* o = nullptr;
    explicit Seq(PyObject* x, const char* what = "sequence") { o = PySequence_Fast(x, what); }
    ~Seq() { Py_XDECREF(o); }
    bool ok() const { return o != nullptr; }
    Py_ssize_t size() const { return PySequence_Fast_GET_SIZE(o); }
    PyObject* operator[](Py_ssize_t i) const { return PySequence_Fast_GET_ITEM(o, i); }
};

static bool as_i64(PyObject* o, i64* out) {
    long long v = PyLong_AsLongLong(o);
    if (v == -1 && PyErr_Occurred()) return false;
    *out = v;
    return true;
}
static bool as_f64(PyObject* o, double* out) {
    double v = PyFloat_AsDouble(o);
    if (v == -1.0 && PyErr_Occurred()) return false;
    *out = v;
    return true;
}
static bool as_bool(PyObject* o, bool* out) {
    int t = PyObject_IsTrue(o);
    if (t < 0) return false;
    *out = t != 0;
    return true;
}
static bool opt_f64(PyObject* o, bool* has, double* out) {
    if (o == Py_None) { *has = false; *out = 0; return true; }
    *has = true;
    return as_f64(o, out);
}
static bool opt_i64(PyObject* o, bool* has, i64* out) {
    if (o == Py_None) { *has = false; *out = 0; return true; }
    *has = true;
    return as_i64(o, out);
}
static PyObject* opt_float_py(bool has, double v) {
    if (!has) Py_RETURN_NONE;
    return PyFloat_FromDouble(v);
}
static PyObject* opt_int_py(bool has, i64 v) {
    if (!has) Py_RETURN_NONE;
    return PyLong_FromLongLong(v);
}

template <class T>
static bool buf_copy(PyObject* o, std::vector<T>* out, i64 n, const char* what) {
    Py_buffer b;
    if (PyObject_GetBuffer(o, &b, PyBUF_C_CONTIGUOUS | PyBUF_FORMAT) < 0) return false;
    if ((b.itemsize != (Py_ssize_t)sizeof(T) && b.itemsize != 1) || b.len < (Py_ssize_t)(n * (i64)sizeof(T))) {
        PyBuffer_Release(&b);
        PyErr_Format(PyExc_ValueError, "%s: bad buffer (itemsize %zd, len %zd, n %lld)", what, b.itemsize, b.len, n);
        return false;
    }
    out->resize(n);
    if (n) std::memcpy(out->data(), b.buf, (size_t)n * sizeof(T));
    PyBuffer_Release(&b);
    return true;
}
template <class T>
static PyObject* to_bytes(const std::vector<T>& v, i64 n) {
    return PyBytes_FromStringAndSize(reinterpret_cast<const char*>(v.data()), (Py_ssize_t)(n * (i64)sizeof(T)));
}

static PyObject* ints_to_list(const std::vector<i64>& v) {
    PyObject* l = PyList_New((Py_ssize_t)v.size());
    for (size_t i = 0; i < v.size(); i++) PyList_SET_ITEM(l, i, PyLong_FromLongLong(v[i]));
    return l;
}
static PyObject* ints_to_tuple(const std::vector<i64>& v) {
    PyObject* l = PyTuple_New((Py_ssize_t)v.size());
    for (size_t i = 0; i < v.size(); i++) PyTuple_SET_ITEM(l, i, PyLong_FromLongLong(v[i]));
    return l;
}
static bool ints_from(PyObject* o, std::vector<i64>* out) {
    Seq s(o, "ints");
    if (!s.ok()) return false;
    out->resize(s.size());
    for (Py_ssize_t i = 0; i < s.size(); i++)
        if (!as_i64(s[i], &(*out)[i])) return false;
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// Data (static pack)
// ------------------------------------------------------------------------------------------------------------

static bool parse_scene(PyObject* name, PyObject* bounds, SpriteScene* sc) {
    sc->name = intern(name);
    if (bounds == Py_None) { sc->known = false; return true; }
    Seq b(bounds);
    if (!b.ok() || b.size() != 4) return false;
    for (int i = 0; i < 4; i++)
        if (!as_f64(b[i], &sc->b[i])) return false;
    sc->known = true;
    return true;
}

static PyObject* getk(PyObject* d, const char* k) {
    PyObject* v = PyDict_GetItemString(d, k);  // borrowed
    if (!v) PyErr_Format(PyExc_KeyError, "static pack: missing %s", k);
    return v;
}

#define RF(name) do { PyObject* _v = getk(rules, #name); if (!_v || !as_f64(_v, &R.name)) return false; } while (0)
#define RI(name) do { PyObject* _v = getk(rules, #name); if (!_v || !as_i64(_v, &R.name)) return false; } while (0)
#define RB(name) do { PyObject* _v = getk(rules, #name); if (!_v || !as_bool(_v, &R.name)) return false; } while (0)

bool data_from_pack(PyObject* pack, Data* D) {
    if (!PyDict_Check(pack)) { PyErr_SetString(PyExc_TypeError, "static pack must be a dict"); return false; }
    // bloons
    {
        PyObject* bl = getk(pack, "bloons");
        if (!bl) return false;
        Seq s(bl);
        if (!s.ok()) return false;
        D->bloons.resize(s.size());
        for (Py_ssize_t i = 0; i < s.size(); i++) {
            Seq t(s[i]);
            if (!t.ok() || t.size() != 19) { PyErr_SetString(PyExc_ValueError, "bloon tuple"); return false; }
            BloonType& b = D->bloons[i];
            b.name = intern(t[0]);
            bool ok = as_i64(t[1], &b.rbe) && as_i64(t[2], &b.flag) && as_bool(t[3], &b.is_moab);
            if (!ok) return false;
            std::vector<i64> ch;
            if (!ints_from(t[4], &ch)) return false;
            for (i64 c : ch) b.children.push_back((int)c);
            double tmp;
            ok = as_bool(t[5], &b.can_ug) && as_bool(t[6], &b.camo_immune) && as_bool(t[7], &b.regen_immune) &&
                 as_f64(t[8], &b.base_speed) && as_f64(t[9], &b.speed_mult) && as_f64(t[10], &b.initial_health);
            if (!ok) return false;
            if (!opt_f64(t[11], &b.has_health_mod, &b.health_mod)) return false;
            if (!as_f64(t[12], &tmp)) return false;
            b.radius = (float)tmp;
            if (!as_f64(t[13], &tmp)) return false;
            b.hit_addon = (float)tmp;
            if (!as_i64(t[14], &b.immunity) || !as_bool(t[15], &b.is_lead)) return false;
            unsigned long long bits = PyLong_AsUnsignedLongLongMask(t[16]);
            if (PyErr_Occurred()) return false;
            b.status_immunity_bits = bits;
            if (t[17] != Py_None) {
                Seq sf(t[17]);
                if (!sf.ok() || sf.size() != 2) return false;
                b.has_sprite_file = true;
                if (!parse_scene(sf[0], sf[1], &b.sprite_file)) return false;
            }
            Seq lv(t[18]);
            if (!lv.ok()) return false;
            for (Py_ssize_t j = 0; j < lv.size(); j++) {
                Seq e(lv[j]);
                if (!e.ok() || e.size() != 3) return false;
                double thr;
                if (!as_f64(e[0], &thr)) return false;
                SpriteScene sc;
                if (!parse_scene(e[1], e[2], &sc)) return false;
                b.levels.emplace_back(thr, sc);
            }
            D->bloon_index[b.name] = (int)i;
        }
        for (size_t i = 0; i < D->bloons.size(); i++) {
            i64 cr = 0;
            for (int c : D->bloons[i].children) cr += D->bloons[c].rbe;
            D->bloons[i].children_rbe = cr;
        }
        D->zomg_idx = D->type_of(intern("ZOMG"));
        D->ceramic_idx = D->type_of(intern("Ceramic"));
        D->red_idx = D->type_of(intern("Red"));
    }
    // rules
    {
        PyObject* rules = getk(pack, "rules");
        if (!rules) return false;
        Rules& R = D->rules;
        RF(start_cash); RF(give_cash_amount); RF(give_cash_timer); RF(give_cash_amount_modifier);
        RF(min_give_cash_amount); RF(max_give_cash_amount); RF(bloon_spawn_income_mul);
        RF(monkey_town_income_multiplier); RF(initial_round_delay); RB(pause_between_rounds); RI(target_round);
        RF(bloon_spawn_time_mul); RF(bloon_spawn_gap_mul); RF(speed_modifier); RI(difficulty_bloon_speed_round);
        RF(difficulty_bloon_speed_increase_per_round); RI(difficulty_moab_health_round);
        RF(difficulty_moab_health_increase_per_round); RI(difficulty_moab_full_strength_round);
        RB(disable_regen_bloons); RB(can_send_bloons); RI(bloon_unlock_round_offset);
        RF(bloon_unlock_round_multiplier); RI(camo_unlock_round); RI(regen_unlock_round); RF(camo_cost_mod);
        RF(regen_cost_mod); RF(power_energy_cost); RF(power_global_cooldown);
        RI(health_limit); RB(use_single_life);  // [sim-lives-native]
        RB(bloon_spawn_send_to_self);  // [pwf]
        PyObject* fc = getk(rules, "bloons_forced_camo");
        if (!fc) return false;
        Seq s(fc);
        if (!s.ok()) return false;
        for (Py_ssize_t i = 0; i < s.size(); i++) R.bloons_forced_camo.push_back(intern(s[i]));
    }
    // rounds
    {
        PyObject* rd = getk(pack, "rounds");
        if (!rd) return false;
        Seq s(rd);
        if (!s.ok()) return false;
        for (Py_ssize_t i = 0; i < s.size(); i++) {
            Seq t(s[i]);
            if (!t.ok() || t.size() != 3) return false;
            RoundTemplate rt;
            if (!as_bool(t[0], &rt.generated) || !as_f64(t[1], &rt.spawn_window)) return false;
            Seq ws(t[2]);
            if (!ws.ok()) return false;
            for (Py_ssize_t j = 0; j < ws.size(); j++) {
                Seq w(ws[j]);
                if (!w.ok() || w.size() != 6) return false;
                WaveTemplate wt;
                wt.bloon = intern(w[0]);
                if (!as_i64(w[1], &wt.count) || !as_f64(w[2], &wt.interval) || !as_f64(w[3], &wt.timer) ||
                    !as_bool(w[4], &wt.camo) || !as_bool(w[5], &wt.regrow))
                    return false;
                rt.waves.push_back(wt);
            }
            D->rounds.push_back(std::move(rt));
        }
    }
    // sends
    {
        PyObject* sd = getk(pack, "sends");
        if (!sd) return false;
        Seq s(sd);
        if (!s.ok()) return false;
        for (Py_ssize_t i = 0; i < s.size(); i++) {
            Seq t(s[i]);
            if (!t.ok() || t.size() != 8) return false;
            SendDef d;
            d.name = intern(t[0]);
            d.bloon = intern(t[1]);
            if (!as_i64(t[2], &d.quantity) || !as_f64(t[3], &d.interval) || !as_f64(t[4], &d.cost) ||
                !as_f64(t[5], &d.income_change) || !as_i64(t[6], &d.unlock_round_file) || !as_bool(t[7], &d.moab))
                return false;
            if (D->send_index.find(d.name) == D->send_index.end()) D->send_index[d.name] = (int)D->sends.size();
            D->sends.push_back(d);
        }
    }
    // powers
    {
        PyObject* pw = getk(pack, "powers");
        if (!pw) return false;
        Seq s(pw);
        if (!s.ok()) return false;
        for (Py_ssize_t i = 0; i < s.size(); i++) {
            Seq t(s[i]);
            if (!t.ok() || t.size() != 8) return false;
            PowerDef p;
            p.name = intern(t[0]);
            p.category = intern(t[1]);
            if (!as_i64(t[2], &p.count) || !as_f64(t[3], &p.max_cooldown) || !as_f64(t[4], &p.min_cooldown)) return false;
            p.placement_mode = intern(t[5]);
            p.targeting_side = intern(t[6]);
            if (t[7] != Py_None) {
                Seq m(t[7]);
                if (!m.ok() || m.size() != 8) return false;
                p.has_spawn_mod = true;
                if (!as_f64(m[0], &p.sm_duration) || !as_f64(m[1], &p.sm_speed) || !as_f64(m[2], &p.sm_interval) ||
                    !as_f64(m[3], &p.sm_health) || !as_bool(m[4], &p.sm_affects_children) ||
                    !as_i64(m[5], &p.sm_persists) || !as_i64(m[6], &p.sm_affects) || !dict_from_py(m[7], &p.sm_params))
                    return false;
            }
            D->power_index[p.name] = (int)D->powers.size();
            D->powers.push_back(std::move(p));
        }
    }
    // stage 2: damage type flags, status flags, Monkey Town
    {
        PyObject* df = getk(pack, "damage_flags");
        PyObject* sf = getk(pack, "status_flags");
        PyObject* mt = getk(pack, "monkey_town");
        if (!df || !sf || !mt) return false;
        Py_ssize_t pos = 0;
        PyObject *k, *v;
        while (PyDict_Next(df, &pos, &k, &v)) {
            i64 bit;
            if (!as_i64(v, &bit)) return false;
            D->damage_flags[intern(k)] = bit;
        }
        D->juggernaut_flag = D->damage_flag(intern("Juggernaut"));
        pos = 0;
        while (PyDict_Next(sf, &pos, &k, &v)) {
            unsigned long long bit = PyLong_AsUnsignedLongLongMask(v);
            if (PyErr_Occurred()) return false;
            D->status_bits[intern(k)] = bit;
        }
        Seq m(mt);
        if (!m.ok() || m.size() != 3) return false;
        D->mt_type = intern(m[0]);
        if (!as_i64(m[1], &D->mt_path) || !as_i64(m[2], &D->mt_tier)) return false;
    }
    return actions_data_from_pack(pack, D);  // [C3] fs_actions.cpp
}

// ------------------------------------------------------------------------------------------------------------
// tower specs (bloonsim/fast/static.py compile_spec): dicts, read once per resolved tower
// ------------------------------------------------------------------------------------------------------------

static bool dk_i64(PyObject* d, const char* k, i64* out) { PyObject* v = getk(d, k); return v && as_i64(v, out); }
static bool dk_f64(PyObject* d, const char* k, double* out) { PyObject* v = getk(d, k); return v && as_f64(v, out); }
static bool dk_bool(PyObject* d, const char* k, bool* out) { PyObject* v = getk(d, k); return v && as_bool(v, out); }
static bool dk_ints(PyObject* d, const char* k, std::vector<int>* out) {
    PyObject* v = getk(d, k);
    if (!v) return false;
    std::vector<i64> xs;
    if (!ints_from(v, &xs)) return false;
    out->clear();
    for (i64 x : xs) out->push_back((int)x);
    return true;
}
static bool dk_strs(PyObject* d, const char* k, std::vector<int>* out) {
    PyObject* v = getk(d, k);
    if (!v) return false;
    Seq s(v);
    if (!s.ok()) return false;
    out->clear();
    for (Py_ssize_t i = 0; i < s.size(); i++) out->push_back(intern(s[i]));
    return true;
}
static bool dk_opt_i64(PyObject* d, const char* k, bool* has, i64* out) {
    PyObject* v = getk(d, k);
    return v && opt_i64(v, has, out);
}
static bool dk_opt_f64(PyObject* d, const char* k, bool* has, double* out) {
    PyObject* v = getk(d, k);
    return v && opt_f64(v, has, out);
}
static bool dk_val(PyObject* d, const char* k, Val* out) {  // a private-dict value (immutable: shared object)
    PyObject* v = getk(d, k);
    return v && val_from_py(v, out);
}

// filter pack: None or (inc_types [bool]|None, inc_status (camo, regen, bits)|None, exc_types|None, exc_status|None)
static bool filter_from(PyObject* o, Filter* f) {
    *f = Filter();
    if (o == Py_None) return true;
    Seq t(o);
    if (!t.ok() || t.size() != 4) { PyErr_SetString(PyExc_ValueError, "filter pack"); return false; }
    f->active = true;
    auto types = [](PyObject* x, bool* has, std::vector<u8>* m) {
        if (x == Py_None) { *has = false; return true; }
        *has = true;
        Seq s(x);
        if (!s.ok()) return false;
        m->resize(s.size());
        for (Py_ssize_t i = 0; i < s.size(); i++) {
            bool b;
            if (!as_bool(s[i], &b)) return false;
            (*m)[i] = b;
        }
        return true;
    };
    auto stats = [](PyObject* x, bool* has, bool* camo, bool* regen, u64* bits) {
        if (x == Py_None) { *has = false; return true; }
        *has = true;
        Seq s(x);
        if (!s.ok() || s.size() != 3) return false;
        if (!as_bool(s[0], camo) || !as_bool(s[1], regen)) return false;
        *bits = PyLong_AsUnsignedLongLongMask(s[2]);
        return !PyErr_Occurred();
    };
    return types(t[0], &f->has_inc_type, &f->inc_type) &&
           stats(t[1], &f->has_inc_st, &f->inc_camo, &f->inc_regen, &f->inc_bits) &&
           types(t[2], &f->has_exc_type, &f->exc_type) &&
           stats(t[3], &f->has_exc_st, &f->exc_camo, &f->exc_regen, &f->exc_bits);
}

// package 3 node fields (bloonsim/fast/static.py _x3: every key present)
static bool x3_from(PyObject* d, NodeExt3* x) {
    if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "x3 must be a dict"); return false; }
    return dk_f64(d, "shot_delay", &x->shot_delay) && dk_f64(d, "duration", &x->duration) &&
           dk_i64(d, "tf_loops", &x->tf_loops) && dk_f64(d, "tf_delay", &x->tf_delay) &&
           dk_f64(d, "tf_remaining", &x->tf_remaining) && dk_i64(d, "num_jumps", &x->num_jumps) &&
           dk_f64(d, "chain_cutoff", &x->chain_cutoff) && dk_i64(d, "slot_index", &x->slot_index) &&
           dk_bool(d, "has_slot_index", &x->has_slot_index) && dk_bool(d, "enable", &x->enable) &&
           dk_bool(d, "round_robin", &x->round_robin) && dk_bool(d, "proxied", &x->proxied) &&
           dk_i64(d, "ammo_amount", &x->ammo_amount) && dk_bool(d, "fx_has_duration", &x->fx_has_duration) &&
           dk_f64(d, "fx_duration", &x->fx_duration) && dk_bool(d, "fx_use_direction", &x->fx_use_direction) &&
           dk_i64(d, "fx_loops", &x->fx_loops) && dk_bool(d, "fx_has_stage", &x->fx_has_stage) &&
           dk_f64(d, "fx_stage", &x->fx_stage) && dk_f64(d, "fx_anim_end", &x->fx_anim_end) &&
           dk_f64(d, "ray_range", &x->ray_range) && dk_bool(d, "removes_bloon", &x->removes_bloon) &&
           dk_i64(d, "rs_bit", &x->rs_bit) && dk_f64(d, "se_duration", &x->se_duration) &&
           dk_ints(d, "to_enable", &x->to_enable) && dk_ints(d, "to_disable", &x->to_disable);  // [C8-5]
}

static bool node_from(PyObject* d, TaskNode* n) {
    if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "task node must be a dict"); return false; }
    i64 tt;
    if (!dk_i64(d, "code", &tt)) return false;
    n->type = (int)tt;
    PyObject* x3 = PyDict_GetItemString(d, "x3");  // optional (borrowed)
    if (x3 && !x3_from(x3, &n->x)) return false;
    PyObject* tn = getk(d, "type");
    if (!tn) return false;
    n->type_name = intern(tn);
    PyObject* obj = PyDict_GetItemString(d, "obj");  // [package 8] optional (borrowed): a power node's TaskSpec
    if (obj && obj != Py_None) n->obj = Val::ob(obj);
    if (!dk_ints(d, "disabled", &n->disabled)) return false;
    PyObject* ch = getk(d, "children");
    if (!ch) return false;
    Seq cs(ch);
    if (!cs.ok()) return false;
    n->children.resize(cs.size());
    for (Py_ssize_t i = 0; i < cs.size(); i++)
        if (!node_from(cs[i], &n->children[i])) return false;
    if (!sub_node_from(d, n)) return false;  // package 7 "sub" (CreateTower, RandomFire placement): fs_subtowers.cpp
    if (!air_node_from(d, n)) return false;  // package 6+ "launch" (LaunchAircraft): fs_aircraft.cpp
    switch (n->type) {
        case TT_PROJECTILE: {
            i64 coll, mv;
            PyObject* flt = getk(d, "filter");
            PyObject* ign = getk(d, "ignore");
            if (!flt || !ign) return false;
            bool ok = dk_i64(d, "num_persists", &n->num_persists) && dk_bool(d, "force_persists", &n->force_persists) &&
                      dk_f64(d, "radius", &n->radius) && dk_i64(d, "collision", &coll) &&
                      dk_ints(d, "on_hit", &n->on_hit) && dk_ints(d, "on_term", &n->on_term) &&
                      dk_val(d, "on_hit_v", &n->on_hit_v) && dk_val(d, "on_term_v", &n->on_term_v) &&
                      dk_val(d, "dmg_type_v", &n->dmg_type_v) && dk_val(d, "dmg_types_v", &n->dmg_types_v) &&
                      dk_strs(d, "dmg_types", &n->dmg_types) && dk_bool(d, "only_target", &n->only_target) &&
                      dk_val(d, "ignore_status_v", &n->ignore_status_v) && filter_from(flt, &n->filter) &&
                      filter_from(ign, &n->ignore) &&
                      dk_opt_f64(d, "lifetime", &n->has_lifetime, &n->lifetime) &&
                      dk_bool(d, "terminate_on_zero", &n->terminate_on_zero) &&
                      dk_bool(d, "remove_on_round_end", &n->remove_on_round_end) &&
                      dk_bool(d, "grows_on_round_end", &n->grows_on_round_end) &&
                      dk_i64(d, "amount_to_grow", &n->amount_to_grow) && dk_i64(d, "max_growth", &n->max_growth) &&
                      dk_bool(d, "term_tasks_only_at_zero", &n->term_tasks_only_at_zero) &&
                      dk_bool(d, "terminate_on_tower_removed", &n->terminate_on_tower_removed) &&
                      dk_bool(d, "only_past_cutoff", &n->only_past_cutoff) &&
                      dk_opt_f64(d, "spread", &n->has_spread, &n->spread) &&
                      dk_bool(d, "random_orientation", &n->random_orientation) && dk_i64(d, "move", &mv) &&
                      dk_val(d, "move_type_v", &n->move_type_v) && dk_f64(d, "speed", &n->speed) &&
                      dk_opt_f64(d, "cutoff_raw", &n->has_cutoff, &n->cutoff_raw) &&
                      dk_bool(d, "terminate_on_cutoff_end", &n->terminate_on_cutoff_end) &&
                      dk_bool(d, "keep_on_screen", &n->keep_on_screen) &&
                      dk_opt_f64(d, "speed_decay", &n->has_speed_decay, &n->speed_decay);
            if (!ok) return false;
            bool has_raw;
            if (!dk_opt_f64(d, "lifetime_raw", &has_raw, &n->lifetime_raw)) return false;
            n->collision = (int)coll;
            n->move = (int)mv;
            n->has_ignore = n->ignore.active;
            PyObject* fv = getk(d, "filter_v");
            if (!fv) return false;
            n->filter_v = Val::ob(fv);
            if (fv == Py_None) n->filter_v = Val::none();
            PyObject* dir = getk(d, "direction");
            if (!dir) return false;
            if (dir != Py_None) {
                Seq ds(dir);
                if (!ds.ok() || ds.size() != 2 || !as_f64(ds[0], &n->dir0) || !as_f64(ds[1], &n->dir1)) return false;
                n->has_direction = true;
            }
            return move_node_from(d, n);  // [package 2] fs_projectiles.cpp
        }
        case TT_DAMAGE: {
            PyObject* dt = getk(d, "damage_type");
            if (!dt) return false;
            n->damage_type = intern(dt);
            return dk_i64(d, "amount", &n->amount) && dk_bool(d, "inform_from_parent", &n->inform_from_parent);
        }
        case TT_MULTIFIRE: {
            bool ok = dk_i64(d, "fire_count", &n->fire_count) && dk_f64(d, "angle_increment", &n->angle_increment) &&
                      dk_f64(d, "initial_offset", &n->initial_offset) && dk_bool(d, "aim_at_target", &n->aim_at_target) &&
                      dk_bool(d, "aim_offsets", &n->aim_offsets) && dk_bool(d, "acquire", &n->acquire) &&
                      dk_bool(d, "mark_id", &n->mark_id);
            if (!ok) return false;
            PyObject* offs = getk(d, "offsets");
            if (!offs) return false;
            Seq os(offs);
            if (!os.ok()) return false;
            for (Py_ssize_t i = 0; i < os.size(); i++) {
                Seq p(os[i]);
                double a, b;
                if (!p.ok() || p.size() != 2 || !as_f64(p[0], &a) || !as_f64(p[1], &b)) return false;
                n->offsets.emplace_back(a, b);
            }
            PyObject* al = getk(d, "offsets_al");
            if (!al) return false;
            Seq as(al);
            if (!as.ok() || as.size() != os.size()) return false;
            for (Py_ssize_t i = 0; i < as.size(); i++) {
                Seq p(as[i]);
                double a, b;
                if (!p.ok() || p.size() != 2 || !as_f64(p[0], &a) || !as_f64(p[1], &b)) return false;
                n->offsets_al.emplace_back(a, b);
            }
            return true;
        }
        case TT_AOE:
            return dk_f64(d, "range", &n->range) && dk_bool(d, "can_hit_lead", &n->can_hit_lead) &&
                   dk_bool(d, "sort", &n->sort) && dk_i64(d, "max_targets", &n->max_targets) &&
                   dk_bool(d, "use_range_modifier", &n->use_range_modifier);
        case TT_TOWER_MODIFIER: return modnode_from(d, n);  // fs_modifiers.cpp
        case TT_PW_PROFILE: case TT_PW_INCOME: case TT_PW_MONEY: case TT_PW_IOT: case TT_PW_CPP: case TT_PW_CFL:
        case TT_PW_BURST: case TT_PW_SPAWN: case TT_PW_STATUS: return pw_node_from(d, n);  // package 8 fs_powers.cpp
        case TT_PW_PATHPOINT: case TT_PW_FOT: case TT_PW_WIPE: return pw_node_from(d, n);  // [B-147]
        case TT_CHAIN: return dk_i64(d, "num_persists", &n->num_persists);
        case TT_SACRIFICE: {  // [package 3] SACRIFICE_CATEGORY as [(type, category)]
            PyObject* cats = getk(d, "sac_cats");
            if (!cats) return false;
            Seq cs2(cats);
            if (!cs2.ok()) return false;
            for (Py_ssize_t i = 0; i < cs2.size(); i++) {
                Seq q(cs2[i]);
                i64 cat;
                if (!q.ok() || q.size() != 2 || !as_i64(q[1], &cat)) return false;
                n->x.sac_cats.emplace_back(intern(q[0]), cat);
            }
            return true;
        }
        case TT_DAMAGE_SPREAD: {
            // [package 3] the pool, its damage type and range; the overkill status of a popped parent: Python passes
            // {"Kill": True} to status._apply_overkill (no "Status" key: the instance params are exactly
            // {"Kill": True, "flag_0x74": True}), so the spec is parsed from that dict and typed MultiLayerDamage here
            PyObject* dt = getk(d, "damage_type");
            PyObject* sp = getk(d, "spread_status");
            if (!dt || !sp) return false;
            n->damage_type = intern(dt);
            auto spec = std::make_shared<StatusSpec>();
            if (!status_spec_from_py(sp, spec.get())) return false;
            spec->name = intern("MultiLayerDamage");
            spec->name_bit = spec->type_bit = ST_MULTILAYER;
            spec->kill = true;
            n->status = spec;
            return dk_i64(d, "amount", &n->amount) && dk_f64(d, "range", &n->range);
        }
        case TT_STATUS: {  // fs_status_io.cpp status_spec_from_py (the task params) + the TargetingFilter
            PyObject* sp = getk(d, "status_params");
            PyObject* flt = getk(d, "filter");
            auto spec = std::make_shared<StatusSpec>();
            if (!sp || !flt || !status_spec_from_py(sp, spec.get()) || !filter_from(flt, &n->filter)) return false;
            n->status = spec;
            return true;
        }
        case TT_SPAWN_EVENT: {  // [package 3] BloonSpawnedEvent: its TargetingFilter (x3 se_duration above)
            PyObject* flt = getk(d, "filter");
            return flt && filter_from(flt, &n->filter);
        }
        case TT_BLOON_ADJUSTMENT: return true;  // [sim-cobra] no parameters
        case TT_BOOST_REDUCER:  // [sim-cobra] static.py _c_boost_reducer
            return dk_i64(d, "br_kind", &n->x.br_kind) && dk_f64(d, "br_amount", &n->x.br_amount);
        case TT_PLAYER_DAMAGE:  // [sim-cobra] static.py _c_player_damage
            return dk_i64(d, "pd_amount", &n->x.pd_amount) && dk_i64(d, "pd_min_health", &n->x.pd_min_health);
        case TT_TRANSFER_GAME: {  // static.py _c_transfer_game: tg_cd per type_idx
            PyObject* g = getk(d, "tg_cd");
            if (!g) return false;
            Seq cs(g);
            if (!cs.ok()) return false;
            for (Py_ssize_t i = 0; i < cs.size(); i++) {
                double v;
                if (!as_f64(cs[i], &v)) return false;
                n->x.tg_cd.push_back(v);
            }
            return true;
        }
        default: return col_node_from(d, n);  // fs_collectables.cpp (true for the other codes)
    }
}

static bool weapon_from(PyObject* d, WeaponSpec* w) {
    if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "weapon pack must be a dict"); return false; }
    PyObject* ref = getk(d, "ref");
    PyObject* flt = getk(d, "filter");
    PyObject* stm = getk(d, "self_target_mode");
    PyObject* sc = getk(d, "self_camo");
    if (!ref || !flt || !stm || !sc) return false;
    w->ref = Val::ob(ref);
    w->noref = PyTuple_Check(ref) && PyTuple_GET_SIZE(ref) == 0;
    if (stm == Py_None) w->self_target_mode = -1;
    else w->self_target_mode = intern(stm);
    if (sc == Py_None) w->has_self_camo = false;
    else { w->has_self_camo = true; if (!as_bool(sc, &w->self_camo)) return false; }
    bool ok = dk_f64(d, "base_cooldown", &w->base_cooldown) && dk_f64(d, "base_fire_delay", &w->base_fire_delay) &&
              dk_f64(d, "target_range", &w->target_range) && dk_bool(d, "requires_target", &w->requires_target) &&
              dk_bool(d, "can_fire_no_target_round", &w->can_fire_no_target_round) &&
              dk_opt_i64(d, "max_shots", &w->has_max_shots, &w->max_shots) &&
              dk_bool(d, "manually_fired", &w->manually_fired) && dk_bool(d, "starts_on_cooldown", &w->starts_on_cooldown) &&
              filter_from(flt, &w->filter) && dk_f64(d, "targeting_arc", &w->targeting_arc) &&
              dk_bool(d, "can_spot", &w->can_spot) &&
              dk_bool(d, "disable_slot_out_of_ammo", &w->disable_slot_out_of_ammo) &&
              dk_opt_i64(d, "total_ammo", &w->has_total_ammo, &w->total_ammo) &&
              dk_bool(d, "allow_firing_only_on_round_start", &w->allow_firing_only_on_round_start) &&
              dk_bool(d, "spread_cooldown", &w->spread_cooldown) &&
              dk_bool(d, "reload_on_round_start", &w->reload_on_round_start) &&
              dk_i64(d, "max_shots_or_1", &w->max_shots_or_1) && dk_strs(d, "disabled_on_modes", &w->disabled_on_modes) &&
              dk_ints(d, "disabled_tasks", &w->disabled_tasks) && dk_bool(d, "fires_on_round_end", &w->fires_on_round_end) &&
              dk_i64(d, "rounds_between_shots", &w->rounds_between_shots) &&
              dk_bool(d, "can_target_underground", &w->can_target_underground) && dk_bool(d, "show_range", &w->show_range) &&
              dk_bool(d, "targets_independently", &w->targets_independently) &&
              dk_bool(d, "sprite_draw", &w->sprite_draw) && col_weapon_from(d, &w->bank) &&
              dk_bool(d, "use_store", &w->use_store) && dk_i64(d, "store_cap", &w->store_cap);
    if (!ok) return false;
    if (PyObject* ff = PyDict_GetItemString(d, "forward_firing"))  // package 6 (absent = False)
        if (!as_bool(ff, &w->forward_firing)) return false;
    if (PyObject* ct = PyDict_GetItemString(d, "cooldown_time")) {  // [D] native observation (absent: not native)
        if (!as_f64(ct, &w->cooldown_time)) return false;
        w->has_cooldown_time = true;
    }
    PyObject* wfp = getk(d, "wfp");  // None or (a0, r)
    if (!wfp) return false;
    if (wfp != Py_None) {
        Seq s(wfp);
        if (!s.ok() || s.size() != 2 || !as_f64(s[0], &w->wfp_a0) || !as_f64(s[1], &w->wfp_r)) return false;
        w->has_wfp = true;
    }
    PyObject* ts = getk(d, "tasks");
    if (!ts) return false;
    Seq s(ts);
    if (!s.ok()) return false;
    w->tasks.resize(s.size());
    for (Py_ssize_t i = 0; i < s.size(); i++)
        if (!node_from(s[i], &w->tasks[i])) return false;
    return true;
}

// add_spec(key, pack) -> index (an existing key returns its index)
int data_add_spec(Data* D, PyObject* key, PyObject* d) {
    Py_ssize_t n;
    const char* p = PyUnicode_AsUTF8AndSize(key, &n);
    if (!p) return -1;
    std::string k(p, (size_t)n);
    auto it = D->spec_index.find(k);
    if (it != D->spec_index.end()) return it->second;
    if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "spec pack must be a dict"); return -1; }
    auto ts = std::make_unique<TowerSpec>();
    PyObject* tn = getk(d, "type_name");
    if (!tn) return -1;
    ts->type_name = intern(tn);
    bool ok = dk_bool(d, "can_target_camo", &ts->can_target_camo) &&
              dk_bool(d, "target_is_weapon_origin", &ts->target_is_weapon_origin) &&
              dk_bool(d, "fires_in_sequence", &ts->fires_in_sequence) &&
              dk_bool(d, "can_spot_for_towers", &ts->can_spot_for_towers) &&
              dk_bool(d, "use_default_range_circle", &ts->use_default_range_circle) &&
              dk_f64(d, "default_range_size", &ts->default_range_size);
    if (!ok) return -1;
    if (PyObject* pr = PyDict_GetItemString(d, "placement_radius"))  // [status] Vac pull / GoneTower snapshot
        if (!as_f64(pr, &ts->placement_radius)) return -1;
    PyObject* fp = getk(d, "fire_pos");  // None or (a0, r[, a0 of the left hand])
    if (!fp) return -1;
    if (fp != Py_None) {
        Seq s(fp);
        if (!s.ok() || (s.size() != 2 && s.size() != 3) || !as_f64(s[0], &ts->fp_a0) || !as_f64(s[1], &ts->fp_r))
            return -1;
        ts->fp_a0_left = ts->fp_a0;
        if (s.size() == 3 && !as_f64(s[2], &ts->fp_a0_left)) return -1;
        ts->has_fire_pos = true;
    }
    PyObject* fs_ = getk(d, "firing_sequence");
    if (!fs_) return -1;
    Seq fsq(fs_);
    if (!fsq.ok()) return -1;
    for (Py_ssize_t i = 0; i < fsq.size(); i++) {
        std::vector<i64> g;
        if (!ints_from(fsq[i], &g)) return -1;
        ts->firing_sequence.push_back(g);
    }
    PyObject* ws = getk(d, "weapons");
    if (!ws) return -1;
    Seq wsq(ws);
    if (!wsq.ok()) return -1;
    for (Py_ssize_t i = 0; i < wsq.size(); i++) {
        if (wsq[i] == Py_None) { ts->weapons.push_back(nullptr); continue; }
        auto w = std::make_unique<WeaponSpec>();
        if (!weapon_from(wsq[i], w.get())) return -1;
        ts->weapons.push_back(std::move(w));
    }
    if (!life_from(d, ts.get())) return -1;  // [C3] fs_actions.cpp
    if (!air_spec_from(d, &ts->air)) return -1;  // package 6 fs_aircraft.cpp
    if (!power_spec_from(d, ts.get())) return -1;  // package 8 fs_powers.cpp
    int idx = (int)D->specs.size();
    D->specs.push_back(std::move(ts));
    D->spec_index.emplace(k, idx);
    return idx;
}

// add_map(map_name, side_name, routes, spawn_nodes, spawn_pattern, send_node, lut)
//   routes: [(node, xs bytes, ys bytes, cum bytes, n, ug [(lo, hi)], left_open, length[, ox, oy[, lxs, lys[,
//             gaps [(lo, hi)], ug_raw [(lo, hi)]]]])]
bool data_add_map(Data* D, PyObject* args) {
    PyObject *mname, *sname, *routes, *spawn_nodes, *pattern, *lut, *shield = nullptr;
    long long send_node;
    if (!PyArg_ParseTuple(args, "UUOOOLO|O", &mname, &sname, &routes, &spawn_nodes, &pattern, &send_node, &lut,
                          &shield))
        return false;
    auto m = std::make_unique<MapSide>();
    if (shield && shield != Py_None) {  // [B-147] [(x, y)] powers_track.shield_points
        Seq sp(shield);
        if (!sp.ok()) return false;
        for (Py_ssize_t i = 0; i < sp.size(); i++) {
            Seq q(sp[i]);
            double x, y;
            if (!q.ok() || q.size() != 2 || !as_f64(q[0], &x) || !as_f64(q[1], &y)) {
                if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "shield point");
                return false;
            }
            m->shield.emplace_back(x, y);
        }
    }
    m->map_name = intern(mname);
    m->side_name = intern(sname);
    m->send_node = send_node;
    Seq rs(routes);
    if (!rs.ok()) return false;
    i64 maxnode = -1;
    for (Py_ssize_t i = 0; i < rs.size(); i++) {
        Seq t(rs[i]);
        if (!t.ok() || (t.size() != 8 && t.size() != 10 && t.size() != 12 && t.size() != 14)) {
            PyErr_SetString(PyExc_ValueError, "route tuple");
            return false;
        }
        i64 node, n;
        if (!as_i64(t[0], &node) || !as_i64(t[4], &n)) return false;
        Route r;
        if (!buf_copy(t[1], &r.xs, n, "xs") || !buf_copy(t[2], &r.ys, n, "ys") || !buf_copy(t[3], &r.cum, n, "cum"))
            return false;
        auto ivs = [](PyObject* o, std::vector<std::pair<float, float>>* out) {
            Seq ug(o);
            if (!ug.ok()) return false;
            for (Py_ssize_t j = 0; j < ug.size(); j++) {
                Seq iv(ug[j]);
                double lo, hi;
                if (!iv.ok() || iv.size() != 2 || !as_f64(iv[0], &lo) || !as_f64(iv[1], &hi)) return false;
                out->emplace_back((float)lo, (float)hi);
            }
            return true;
        };
        if (!ivs(t[5], &r.ug)) return false;
        if (t.size() == 14 && (!ivs(t[12], &r.gaps) || !ivs(t[13], &r.ug_raw))) return false;  // [ug-hold]
        if (!as_bool(t[6], &r.ug_left_open)) return false;
        double L;
        if (!as_f64(t[7], &L)) return false;
        r.length = (float)L;
        if (t.size() >= 10) {
            double ox, oy;
            if (!as_f64(t[8], &ox) || !as_f64(t[9], &oy)) return false;
            r.ox = (float)ox;
            r.oy = (float)oy;
        }
        r.build_bucket();  // [C4a] route_point's segment search table
        if (t.size() >= 12) {  // [package 3] side-local points
            if (!buf_copy(t[10], &r.lxs, n, "lxs") || !buf_copy(t[11], &r.lys, n, "lys")) return false;
        }
        maxnode = std::max(maxnode, node);
        m->route_nodes.push_back(node);
        m->routes.push_back(std::move(r));
    }
    m->node_to_route.assign(maxnode + 1, -1);
    for (size_t i = 0; i < m->route_nodes.size(); i++) m->node_to_route[m->route_nodes[i]] = (i64)i;
    // engine.targeting.route_lengths: zeros of size max(node) + 1 (1 without routes), then the route lengths
    m->lens.assign(maxnode >= 0 ? maxnode + 1 : 1, 0.0f);
    for (size_t i = 0; i < m->route_nodes.size(); i++) m->lens[m->route_nodes[i]] = m->routes[i].length;
    if (!ints_from(spawn_nodes, &m->spawn_nodes)) return false;
    if (pattern != Py_None) {
        Seq ps(pattern);
        if (!ps.ok()) return false;
        for (Py_ssize_t i = 0; i < ps.size(); i++) {
            std::vector<i64> row;
            if (!ints_from(ps[i], &row)) return false;
            m->spawn_pattern.push_back(row);
        }
    }
    {
        Py_buffer b;
        if (PyObject_GetBuffer(lut, &b, PyBUF_C_CONTIGUOUS) < 0) return false;
        size_t n = (size_t)b.len / sizeof(float);
        m->lut.resize(n);
        if (n) std::memcpy(m->lut.data(), b.buf, n * sizeof(float));
        PyBuffer_Release(&b);
    }
    D->maps.push_back(std::move(m));
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// state import
// ------------------------------------------------------------------------------------------------------------

u64 next_stamp();

static bool stats_from(PyObject* o, Stats* st) {
    Seq s(o);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) {
        Seq t(s[i]);
        if (!t.ok() || t.size() != 3) return false;
        Stat e;
        e.key = intern(t[0]);
        i64 kind;
        if (!as_i64(t[1], &kind)) return false;
        if (kind == 0) {
            e.kind = Stat::NUM;
            if (!val_from_py(t[2], &e.v)) return false;
        } else if (kind == 1) {
            e.kind = Stat::MAP;
            Seq m(t[2]);
            if (!m.ok()) return false;
            for (Py_ssize_t j = 0; j < m.size(); j++) {
                Seq kv(m[j]);
                i64 k;
                Val v;
                if (!kv.ok() || kv.size() != 2 || !as_i64(kv[0], &k) || !val_from_py(kv[1], &v)) return false;
                e.map.emplace_back(k, v);
            }
        } else {
            e.kind = Stat::LIST;
            if (!ints_from(t[2], &e.list)) return false;
        }
        st->e.push_back(std::move(e));
    }
    return true;
}

static PyObject* stats_to(const Stats& st) {
    PyObject* l = PyList_New((Py_ssize_t)st.e.size());
    for (size_t i = 0; i < st.e.size(); i++) {
        const Stat& e = st.e[i];
        PyObject* v;
        if (e.kind == Stat::NUM) v = val_to_py(e.v);
        else if (e.kind == Stat::MAP) {
            v = PyList_New((Py_ssize_t)e.map.size());
            for (size_t j = 0; j < e.map.size(); j++)
                PyList_SET_ITEM(v, j, Py_BuildValue("(LN)", e.map[j].first, val_to_py(e.map[j].second)));
        } else v = ints_to_list(e.list);
        PyList_SET_ITEM(l, i, Py_BuildValue("(OiN)", pystr(e.key), (int)e.kind, v));
    }
    return l;
}

static bool wave_from(PyObject* o, WaveRuntime* w) {
    Seq t(o);
    if (!t.ok() || t.size() != 11) { PyErr_SetString(PyExc_ValueError, "wave tuple"); return false; }
    w->bloon = intern(t[0]);
    if (!as_i64(t[1], &w->remaining_count) || !as_f64(t[2], &w->interval) || !as_f64(t[3], &w->timer) ||
        !as_bool(t[4], &w->camo) || !as_bool(t[5], &w->regrow) || !as_bool(t[6], &w->sent))
        return false;
    Seq ms(t[7]);
    if (!ms.ok()) return false;
    for (Py_ssize_t i = 0; i < ms.size(); i++) {
        Seq m(ms[i]);
        WaveModifier wm;
        if (!m.ok() || m.size() != 3 || !as_i64(m[0], &wm.modifier_id) || !as_f64(m[1], &wm.interval_multiplier) ||
            !as_f64(m[2], &wm.remaining))
            return false;
        w->modifiers.push_back(wm);
    }
    w->bloonset = intern(t[8]);
    if (!opt_i64(t[9], &w->has_sender, &w->sender) || !as_i64(t[10], &w->queued_tick)) return false;
    return true;
}
static PyObject* wave_to(const WaveRuntime& w) {
    PyObject* mods = PyList_New((Py_ssize_t)w.modifiers.size());
    for (size_t i = 0; i < w.modifiers.size(); i++)
        PyList_SET_ITEM(mods, i, Py_BuildValue("(Ldd)", w.modifiers[i].modifier_id, w.modifiers[i].interval_multiplier,
                                               w.modifiers[i].remaining));
    return Py_BuildValue("(OLddOOONONL)", pystr(w.bloon), w.remaining_count, w.interval, w.timer,
                         w.camo ? Py_True : Py_False, w.regrow ? Py_True : Py_False, w.sent ? Py_True : Py_False, mods,
                         pystr(w.bloonset), opt_int_py(w.has_sender, w.sender), w.queued_tick);
}

// sparse dict import: [(bid, value)] in dict order -> rows (stamped in that order)
template <class T, class F>
static bool sparse_from(PyObject* o, Bloons& b, Sparse<T>& sp, F conv, const char* what) {
    Seq s(o);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) {
        Seq kv(s[i]);
        i64 bid;
        if (!kv.ok() || kv.size() != 2 || !as_i64(kv[0], &bid)) return false;
        i64 row = b.row_of(bid);
        if (row < 0) { PyErr_Format(PyExc_LookupError, "%s: bloon id %lld has no row", what, bid); return false; }
        T v;
        if (!conv(kv[1], &v)) return false;
        sp.st[row] = next_stamp();
        sp.v[row] = std::move(v);
        sp.any = true;
    }
    return true;
}
template <class T, class F>
static PyObject* sparse_to(const Bloons& b, const Sparse<T>& sp, F conv) {
    std::vector<std::pair<u64, i64>> rows;
    if (sp.any)
        for (i64 i = 0; i < b.n; i++)
            if (sp.st[i]) rows.emplace_back(sp.st[i], i);
    std::sort(rows.begin(), rows.end());
    PyObject* l = PyList_New((Py_ssize_t)rows.size());
    for (size_t k = 0; k < rows.size(); k++) {
        i64 i = rows[k].second;
        PyList_SET_ITEM(l, k, Py_BuildValue("(LN)", b.id[i], conv(sp.v[i])));
    }
    return l;
}

// fs_status_io.cpp (same unity build): GoneTower object <-> Bloons::gone index (memo / cache by identity)
static int gone_from_py(PyObject* o, Bloons& b, std::vector<std::pair<PyObject*, int>>& memo);
static PyObject* gone_to_py(const Bloons& b, int idx, std::vector<PyObject*>& cache);

static bool bloons_from(PyObject* o, Bloons& b, std::vector<std::pair<PyObject*, int>>& gone_memo) {
    Seq t(o);
    if (!t.ok() || t.size() != 29) { PyErr_SetString(PyExc_ValueError, "bloons tuple"); return false; }
    i64 n;
    if (!as_i64(t[0], &n)) return false;
    b.n = n;
    bool ok = buf_copy(t[1], &b.id, n, "id") && buf_copy(t[2], &b.alive, n, "alive") &&
              buf_copy(t[3], &b.popped, n, "popped") && buf_copy(t[4], &b.type_idx, n, "type_idx") &&
              buf_copy(t[5], &b.spawned_type_idx, n, "spawned") && buf_copy(t[6], &b.health, n, "health") &&
              buf_copy(t[7], &b.max_health, n, "max_health") && buf_copy(t[8], &b.route, n, "route") &&
              buf_copy(t[9], &b.distance, n, "distance") && buf_copy(t[10], &b.x, n, "x") &&
              buf_copy(t[11], &b.y, n, "y") && buf_copy(t[12], &b.camo, n, "camo") &&
              buf_copy(t[13], &b.regrow, n, "regrow") && buf_copy(t[14], &b.regrow_timer, n, "regrow_timer") &&
              buf_copy(t[15], &b.sent, n, "sent") && buf_copy(t[16], &b.natural, n, "natural") &&
              buf_copy(t[17], &b.underground, n, "underground") && buf_copy(t[18], &b.spawn_round, n, "spawn_round") &&
              buf_copy(t[19], &b.freeplay, n, "freeplay");
    if (!ok) return false;
    b.resize(n);
    b.purged.assign((size_t)n, 0);  // [C9-1] an imported table holds no purged rows
    b.n_purged = 0;
    b.live.resize((size_t)n);  // [C10-2] every row live, in row order
    for (i64 i = 0; i < n; i++) b.live[(size_t)i] = i;
    b.row_epoch = Bloons::new_row_epoch();  // [C10-3] a new row space (no previous grid order applies)
    b.gone.clear();  // gone_memo: GoneTower identity -> Bloons::gone index (shared with the side's projectiles)
    ok = sparse_from(t[20], b, b.statuses, [&b, &gone_memo](PyObject* v, std::vector<StatusInst>* out) {
             Seq s(v);
             if (!s.ok()) return false;
             out->resize(s.size());
             for (Py_ssize_t i = 0; i < s.size(); i++)
                 if (!status_from_py(s[i], &(*out)[i], b, gone_memo)) return false;
             return true;
         }, "statuses") &&
         sparse_from(t[21], b, b.hit_ring, [](PyObject* v, std::vector<i64>* out) { return ints_from(v, out); }, "hit_ring") &&
         sparse_from(t[22], b, b.moab_ancestors, [](PyObject* v, std::vector<i64>* out) { return ints_from(v, out); },
                     "moab_ancestors") &&
         sparse_from(t[23], b, b.overflow, [](PyObject* v, double* out) { return as_f64(v, out); }, "overflow") &&
         sparse_from(t[24], b, b.last_damage_type, [](PyObject* v, int* out) { *out = intern(v); return *out >= 0; },
                     "last_damage_type") &&
         sparse_from(t[25], b, b.engine_flags, [](PyObject* v, i64* out) { return as_i64(v, out); }, "engine_flags") &&
         sparse_from(t[26], b, b.regrow_history, [](PyObject* v, std::vector<i64>* out) { return ints_from(v, out); },
                     "regrow_history") &&
         sparse_from(t[27], b, b.ug_hold, [](PyObject* v, UgHold* out) {  // [ug-hold] the inherited gap flag
             bool f;
             if (!as_bool(v, &f)) return false;
             out->gap = f ? 1 : 0;
             return true;
         }, "ug_hold") &&
         sparse_from(t[28], b, b.upgrade_to, [](PyObject* v, UpgradeTo* out) {  // [pw-bloon] (type index, health)
             Seq p(v);
             double h;
             if (!p.ok() || p.size() != 2 || !as_i64(p[0], &out->ti) || !as_f64(p[1], &h)) return false;
             out->health = (float)h;
             return true;
         }, "upgrade_to");
    return ok;
}

static PyObject* bloons_to(const Bloons& b, std::vector<PyObject*>& gone_cache) {
    // gone_cache: one GoneTower object per Bloons::gone entry in this export (shared with projectiles).
    // [C9-1] purged rows are not in the reference's table and hold no sparse entries (the sparse lists below are
    // unchanged by them); the dense columns of the kept rows are exported through a gather when any is present
    PyObject* sts = sparse_to(b, b.statuses, [&b, &gone_cache](const std::vector<StatusInst>& v) {
        PyObject* l = PyList_New((Py_ssize_t)v.size());
        for (size_t i = 0; i < v.size(); i++) PyList_SET_ITEM(l, i, status_to_py(v[i], b, gone_cache));
        return l;
    });
    PyObject* ring = sparse_to(b, b.hit_ring, [](const std::vector<i64>& v) { return ints_to_list(v); });
    PyObject* anc = sparse_to(b, b.moab_ancestors, [](const std::vector<i64>& v) { return ints_to_list(v); });
    PyObject* ovf = sparse_to(b, b.overflow, [](double v) { return PyFloat_FromDouble(v); });
    PyObject* ldt = sparse_to(b, b.last_damage_type, [](int v) { PyObject* o = pystr(v); Py_INCREF(o); return o; });
    PyObject* ef = sparse_to(b, b.engine_flags, [](i64 v) { return PyLong_FromLongLong(v); });
    PyObject* hist = sparse_to(b, b.regrow_history, [](const std::vector<i64>& v) { return ints_to_tuple(v); });
    PyObject* ugh = sparse_to(b, b.ug_hold, [](const UgHold& v) {  // [ug-hold]
        PyObject* o = v.gap ? Py_True : Py_False;
        Py_INCREF(o);
        return o;
    });
    PyObject* upt = sparse_to(b, b.upgrade_to, [](const UpgradeTo& v) {  // [pw-bloon]
        return Py_BuildValue("(Ld)", (long long)v.ti, (double)v.health);
    });
    if (b.n_purged > 0) {  // [C9-1] the kept rows in row order (export only); [C10-2] the live-row list
        const std::vector<i64>& keep = b.live;
        const i64 m = (i64)keep.size();
        auto g = [&](const auto& v) {
            using T = typename std::decay<decltype(v[0])>::type;
            std::vector<T> out((size_t)m);
            for (i64 k = 0; k < m; k++) out[(size_t)k] = v[(size_t)keep[(size_t)k]];
            return to_bytes(out, m);
        };
        return Py_BuildValue("(LNNNNNNNNNNNNNNNNNNNNNNNNNNNN)", m, g(b.id), g(b.alive), g(b.popped), g(b.type_idx),
                             g(b.spawned_type_idx), g(b.health), g(b.max_health), g(b.route), g(b.distance), g(b.x),
                             g(b.y), g(b.camo), g(b.regrow), g(b.regrow_timer), g(b.sent), g(b.natural),
                             g(b.underground), g(b.spawn_round), g(b.freeplay), sts, ring, anc, ovf, ldt, ef, hist, ugh,
                             upt);
    }
    i64 n = b.n;
    return Py_BuildValue("(LNNNNNNNNNNNNNNNNNNNNNNNNNNNN)", n, to_bytes(b.id, n), to_bytes(b.alive, n), to_bytes(b.popped, n),
                         to_bytes(b.type_idx, n), to_bytes(b.spawned_type_idx, n), to_bytes(b.health, n),
                         to_bytes(b.max_health, n), to_bytes(b.route, n), to_bytes(b.distance, n), to_bytes(b.x, n),
                         to_bytes(b.y, n), to_bytes(b.camo, n), to_bytes(b.regrow, n), to_bytes(b.regrow_timer, n),
                         to_bytes(b.sent, n), to_bytes(b.natural, n), to_bytes(b.underground, n),
                         to_bytes(b.spawn_round, n), to_bytes(b.freeplay, n), sts, ring, anc, ovf, ldt, ef, hist, ugh,
                         upt);
}

static bool int_list_types(const Data& d, PyObject* tup, std::vector<int>* out) {
    Seq s(tup);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) out->push_back(d.type_of(intern(s[i])));
    return true;
}

// ---- towers (engine.towers.TowerState) ----
// (id, type_name, x, y, upgrade_seq, kind, parent_id|None, children, owner, placed_tick, total_spent, targeting,
//  aim_point|None, rng_state, weapons [None | weapon], modifiers_dirty, enabled, flags, spec_index, bank|None,
//  modifiers)
// weapon: (slot, phase, timer, target|None, aim_angle, enabled, ammo|None, shots_this_round, cooldown_override|None,
//          sequence_pos, private)
static bool tower_from(const Data& d, PyObject* o, Tower& t) {
    Seq s(o);
    if (!s.ok() || s.size() != 23) { PyErr_SetString(PyExc_ValueError, "tower tuple"); return false; }
    if (!sub_life_from(s[22], t)) return false;  // package 7 fs_subtowers.cpp (lifetime_left, round_lifetime_left)
    if (!air_from(s[21], t)) return false;  // package 6 fs_aircraft.cpp (flags["air"] holds a None placeholder)
    if (!col_bank_from(s[19], t)) return false;  // fs_collectables.cpp
    if (!mods_from(s[20], &t.mods)) return false;  // fs_modifiers.cpp
    i64 spec;
    bool ok = as_i64(s[0], &t.id) && as_f64(s[2], &t.x) && as_f64(s[3], &t.y) && ints_from(s[4], &t.upgrade_seq) &&
              opt_i64(s[6], &t.has_parent, &t.parent_id) && ints_from(s[7], &t.children) && as_i64(s[8], &t.owner) &&
              as_i64(s[9], &t.placed_tick) && as_f64(s[10], &t.total_spent) && as_i64(s[13], &t.rng_state) &&
              as_bool(s[15], &t.modifiers_dirty) && as_bool(s[16], &t.enabled) && as_i64(s[18], &spec);
    if (!ok) return false;
    t.type_name = intern(s[1]);
    t.kind = intern(s[5]);
    t.targeting = intern(s[11]);
    if (s[12] != Py_None) {
        Seq a(s[12]);
        if (!a.ok() || a.size() != 2 || !as_f64(a[0], &t.aim_x) || !as_f64(a[1], &t.aim_y)) return false;
        t.has_aim = true;
    }
    if (spec < 0 || spec >= (i64)d.specs.size()) { PyErr_SetString(PyExc_LookupError, "tower spec index"); return false; }
    t.spec = (int)spec;
    Seq ws(s[14]);
    if (!ws.ok()) return false;
    t.weapons.resize(ws.size());
    for (Py_ssize_t i = 0; i < ws.size(); i++) {
        WeaponSt& w = t.weapons[i];
        if (ws[i] == Py_None) { w.present = false; continue; }
        Seq q(ws[i]);
        if (!q.ok() || q.size() != 11) { PyErr_SetString(PyExc_ValueError, "weapon tuple"); return false; }
        i64 phase;
        w.present = true;
        ok = as_i64(q[0], &w.slot) && as_i64(q[1], &phase) && as_f64(q[2], &w.timer) &&
             opt_i64(q[3], &w.has_target, &w.target) && as_f64(q[4], &w.aim_v) && as_bool(q[5], &w.enabled) &&
             opt_i64(q[6], &w.has_ammo, &w.ammo) && as_i64(q[7], &w.shots_this_round) &&
             opt_f64(q[8], &w.has_cd_override, &w.cd_override) && as_i64(q[9], &w.sequence_pos);
        if (!ok) return false;
        w.phase = (int)phase;
        w.aim_lazy = false;  // aim_v holds the imported aim_angle
        Val pv;
        if (!val_from_py_deep(q[10], &pv) || pv.t != Val::DICT) { PyErr_SetString(PyExc_TypeError, "weapon private"); return false; }
        w.priv = std::move(pv.d);
        w.sr_idx = w.rg_idx = -1, w.win.valid = false;  // [C9-2] [C9-3] internal caches start empty
        // [C8-5] the runtime disabled-task set (engine.weapons.disabled_root_tasks: a None value = the spec's)
        w.has_disabled = false;
        w.disabled_tasks.clear();
        if (const Val* dv = dget(w.priv, K2::disabled_tasks); dv && (dv->t == Val::LIST || dv->t == Val::TUPLE)) {
            w.has_disabled = true;
            for (const Val& e : dv->l) w.disabled_tasks.push_back((int)(e.t == Val::INT ? e.i : (i64)e.f));
        }
    }
    Val fv;
    if (!val_from_py_deep(s[17], &fv) || fv.t != Val::DICT) { PyErr_SetString(PyExc_TypeError, "tower flags"); return false; }
    t.flags = std::move(fv.d);
    t.flag_spotter = dget(t.flags, K2::spotter) != nullptr, t.flag_seq_groups = dget(t.flags, K2::seq_groups) != nullptr;  // [C9-3]
    static const int k_br = intern("boost_reducer"), k_ba = intern("bloon_adjustment");  // [sim-cobra]
    t.flag_boost_reducer = dget(t.flags, k_br) != nullptr, t.flag_bloon_adjustment = dget(t.flags, k_ba) != nullptr;
    return true;
}

static PyObject* tower_to(const Tower& t) {
    PyObject* ws = PyList_New((Py_ssize_t)t.weapons.size());
    for (size_t i = 0; i < t.weapons.size(); i++) {
        const WeaponSt& w = t.weapons[i];
        if (!w.present) { Py_INCREF(Py_None); PyList_SET_ITEM(ws, i, Py_None); continue; }
        PyList_SET_ITEM(ws, i, Py_BuildValue("(LidNdONLNLN)", w.slot, w.phase, w.timer, opt_int_py(w.has_target, w.target),
                                             w.aim(), w.enabled ? Py_True : Py_False, opt_int_py(w.has_ammo, w.ammo),
                                             w.shots_this_round, opt_float_py(w.has_cd_override, w.cd_override),
                                             w.sequence_pos, dict_to_py(w.priv)));
    }
    PyObject* aim;
    if (t.has_aim) aim = Py_BuildValue("(dd)", t.aim_x, t.aim_y);
    else { aim = Py_None; Py_INCREF(aim); }
    return Py_BuildValue("(LOddNONNLLdONLNOONiNNNN)", t.id, pystr(t.type_name), t.x, t.y, ints_to_tuple(t.upgrade_seq),
                         pystr(t.kind), opt_int_py(t.has_parent, t.parent_id), ints_to_list(t.children), t.owner,
                         t.placed_tick, t.total_spent, pystr(t.targeting), aim, t.rng_state, ws,
                         t.modifiers_dirty ? Py_True : Py_False, t.enabled ? Py_True : Py_False, dict_to_py(t.flags), t.spec,
                         col_bank_to(t), mods_to(t.mods), air_to(t), sub_life_to(t));
}

// ---- live tasks (projectiles) ----
// (id, owner_tower, owner_player, spec_index, slot, path, x, y, prev_x, prev_y, heading, speed, alive, travelled,
//  elapsed, pierce_left, landed, target_bloon|None, can_hit_camo, hit_moabs, private, modifier_snapshot); other live
// kinds: a tuple starting with the kind name (fs_modifiers.cpp modtask_from)
static const TaskNode* node_at(const Data& d, int spec, i64 slot, const std::vector<int>& path) {
    if (spec < 0 || spec >= (int)d.specs.size() || path.empty()) return nullptr;
    const WeaponSpec* w = d.specs[spec]->weapon(slot);
    if (!w) return nullptr;
    const std::vector<TaskNode>* level = &w->tasks;
    const TaskNode* node = nullptr;
    for (int i : path) {
        if (i < 0 || i >= (int)level->size()) return nullptr;
        node = &(*level)[i];
        level = &node->children;
    }
    return node;
}

// ---- live tasks of package 3 (engine.tasks.core TimerState / AoeState / ChainState / RandomFireState) ----
// Tagged tuples (bloonsim/fast/bridge.py _live_pack / _live_unpack), common head:
//   (kind, id, owner_tower, owner_player, spec_index, slot, path, alive, ...)
// timer / timerfire / effect: delay, indices, origin, elapsed, loops_left, heading|None, target_bloon|None,
//   target_point|None, hit_bloon|None, can_hit_camo, weapon_slot|None, underground_ok, remove_on_round_end,
//   child_dir|None, effect (has_duration, anim_t, loops, stage|None, anim_end)|None                       (23)
// aoe: x, y, duration, elapsed, can_hit_camo, weapon_slot|None, remove_on_round_end, underground_ok      (16)
// chain: origin, chain_id, nodes [(timer, jumps, x, y, lines)], lit, lines [(x, y)], state, linger, can_hit_camo,
//   weapon_slot|None, remove_on_round_end                                                                 (18)
// bloon_spawned_event: remaining, count, weapon_slot|None, can_hit_camo, origin, remove_on_round_end         (15)
// randomfire: origin, (lehmer, path_only, place_only, full_range, target_bloon|None), wait, target_bloon|None,
//   can_hit_camo, weapon_slot|None, remove_on_round_end                                                   (15)
static bool pt_from(PyObject* o, double* x, double* y) {
    Seq s(o);
    return s.ok() && s.size() == 2 && as_f64(s[0], x) && as_f64(s[1], y);
}
static bool opt_pt_from(PyObject* o, bool* has, double* x, double* y) {
    if (o == Py_None) { *has = false; return true; }
    *has = true;
    return pt_from(o, x, y);
}
static PyObject* pt_py(double x, double y) { return Py_BuildValue("(dd)", x, y); }
static PyObject* opt_pt_py(bool has, double x, double y) {
    if (!has) Py_RETURN_NONE;
    return pt_py(x, y);
}
static PyObject* bool_py(bool b) {
    PyObject* o = b ? Py_True : Py_False;
    Py_INCREF(o);
    return o;
}
static PyObject* ints_tuple_i(const std::vector<int>& v) {
    PyObject* l = PyTuple_New((Py_ssize_t)v.size());
    for (size_t i = 0; i < v.size(); i++) PyTuple_SET_ITEM(l, i, PyLong_FromLong(v[i]));
    return l;
}

static const TaskNode* node_at(const Data& d, int spec, i64 slot, const std::vector<int>& path);

static bool live_from(const Data& d, const Seq& s, Task& task) {
    PyObject* tag = s[0];
    task.l.make();  // [C10-6] (a refused tuple raises; the task is then discarded)
    LiveTask& l = *task.l;
    int kind;
    Py_ssize_t want;
    if (PyUnicode_CompareWithASCIIString(tag, "sacrifice") == 0) {
        // ("sacrifice", id, owner_tower, owner_player, totals, elapsed, alive, remove_on_round_end): no reference
        if (s.size() != 8) { PyErr_SetString(PyExc_ValueError, "sacrifice tuple"); return false; }
        task.kind = TK_SACRIFICE;
        return as_i64(s[1], &l.id) && as_i64(s[2], &l.owner_tower) && as_i64(s[3], &l.owner_player) &&
               ints_from(s[4], &l.totals) && as_f64(s[5], &l.elapsed) && as_bool(s[6], &task.alive) &&
               as_bool(s[7], &l.remove_on_round_end);
    }
    if (PyUnicode_CompareWithASCIIString(tag, "transfer_game") == 0) {
        // ("transfer_game", id, owner_tower, owner_player, bloon, bloon_side, pos, target, arrival, transferred, alive,
        // remove_on_round_end): no reference
        if (s.size() != 12) { PyErr_SetString(PyExc_ValueError, "transfer_game tuple"); return false; }
        task.kind = TK_TRANSFER;
        l.has_target = true;
        return as_i64(s[1], &l.id) && as_i64(s[2], &l.owner_tower) && as_i64(s[3], &l.owner_player) &&
               as_i64(s[4], &l.target_bloon) && as_i64(s[5], &l.bside) && pt_from(s[6], &l.px, &l.py) &&
               pt_from(s[7], &l.tpx, &l.tpy) && pt_from(s[8], &l.ox, &l.oy) && as_bool(s[9], &l.transferred) &&
               as_bool(s[10], &task.alive) && as_bool(s[11], &l.remove_on_round_end);
    }
    // (+2: the modifier_snapshot, then [package 8] the embedded spec: None | (TaskSpec, node path in the spec))
    if (PyUnicode_CompareWithASCIIString(tag, "timer") == 0) { kind = TK_TIMER; want = 25; }
    else if (PyUnicode_CompareWithASCIIString(tag, "timerfire") == 0) { kind = TK_TIMERFIRE; want = 25; }
    else if (PyUnicode_CompareWithASCIIString(tag, "effect") == 0) { kind = TK_EFFECT; want = 25; }
    else if (PyUnicode_CompareWithASCIIString(tag, "aoe") == 0) { kind = TK_AOE; want = 18; }
    else if (PyUnicode_CompareWithASCIIString(tag, "chain") == 0) { kind = TK_CHAIN; want = 20; }
    else if (PyUnicode_CompareWithASCIIString(tag, "bloon_spawned_event") == 0) { kind = TK_SPAWN_EVENT; want = 16; }
    else { PyErr_SetString(PyExc_ValueError, "live task kind"); return false; }
    if (s.size() != want) { PyErr_SetString(PyExc_ValueError, "live task tuple"); return false; }
    task.kind = kind;
    if (!modsnap_from(s[want - 2], &l.snap)) return false;
    i64 spec;
    std::vector<i64> path;
    if (!(as_i64(s[1], &l.id) && as_i64(s[2], &l.owner_tower) && as_i64(s[3], &l.owner_player) &&
          as_i64(s[4], &spec) && as_i64(s[5], &l.ref_slot) && ints_from(s[6], &path) && as_bool(s[7], &task.alive)))
        return false;
    l.spec = (int)spec;
    for (i64 x : path) l.path.push_back((int)x);
    if (s[want - 1] != Py_None) {  // [package 8] embedded spec: the node is found by its path in the power spec
        Seq e(s[want - 1]);
        std::vector<i64> np;
        if (!e.ok() || e.size() != 2 || !ints_from(e[1], &np)) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "live task embedded spec");
            return false;
        }
        l.emb = Val::ob(e[0]);
        std::vector<int> npi(np.begin(), np.end());
        l.node = node_at(d, l.spec, l.ref_slot, npi);
    } else {
        l.node = node_at(d, l.spec, l.ref_slot, l.path);
    }
    if (!l.node) { PyErr_SetString(PyExc_LookupError, "live task path"); return false; }
    if (kind == TK_TIMER || kind == TK_TIMERFIRE || kind == TK_EFFECT) {
        std::vector<i64> idx;
        bool ok = as_f64(s[8], &l.delay) && ints_from(s[9], &idx) && pt_from(s[10], &l.ox, &l.oy) &&
                  as_f64(s[11], &l.elapsed) && as_i64(s[12], &l.loops_left) &&
                  opt_f64(s[13], &l.has_heading, &l.heading) && opt_i64(s[14], &l.has_target, &l.target_bloon) &&
                  opt_pt_from(s[15], &l.has_tp, &l.tpx, &l.tpy) && opt_i64(s[16], &l.has_hit, &l.hit_bloon) &&
                  as_bool(s[17], &l.can_hit_camo) && opt_i64(s[18], &l.has_slot, &l.weapon_slot) &&
                  as_bool(s[19], &l.ug_ok) && as_bool(s[20], &l.remove_on_round_end);
        if (!ok) return false;
        for (i64 x : idx) l.indices.push_back((int)x);
        if (s[21] != Py_None) {
            Seq cd(s[21]);
            if (!cd.ok() || cd.size() != 3 || !as_f64(cd[0], &l.cdx) || !as_f64(cd[1], &l.cdy) ||
                !as_f64(cd[2], &l.cdh))
                return false;
            l.has_child_dir = true;
        }
        if (s[22] != Py_None) {
            Seq e(s[22]);
            if (!e.ok() || e.size() != 5 || !as_bool(e[0], &l.e_has_duration) || !as_f64(e[1], &l.e_anim_t) ||
                !as_i64(e[2], &l.e_loops) || !opt_f64(e[3], &l.e_has_stage, &l.e_stage) ||
                !opt_f64(e[4], &l.e_has_anim_end, &l.e_anim_end))
                return false;
            l.has_effect = true;
        }
        return true;
    }
    if (kind == TK_SPAWN_EVENT) {
        return as_f64(s[8], &l.remaining) && as_i64(s[9], &l.count) && opt_i64(s[10], &l.has_slot, &l.weapon_slot) &&
               as_bool(s[11], &l.can_hit_camo) && pt_from(s[12], &l.ox, &l.oy) && as_bool(s[13], &l.remove_on_round_end);
    }
    if (kind == TK_AOE) {
        return as_f64(s[8], &l.ox) && as_f64(s[9], &l.oy) && as_f64(s[10], &l.duration) && as_f64(s[11], &l.elapsed) &&
               as_bool(s[12], &l.can_hit_camo) && opt_i64(s[13], &l.has_slot, &l.weapon_slot) &&
               as_bool(s[14], &l.remove_on_round_end) && as_bool(s[15], &l.ug_ok);
    }
    {  // chain
        if (!(pt_from(s[8], &l.ox, &l.oy) && as_i64(s[9], &l.chain_id))) return false;
        Seq ns(s[10]);
        if (!ns.ok()) return false;
        for (Py_ssize_t i = 0; i < ns.size(); i++) {
            Seq q(ns[i]);
            ChainNode cn;
            if (!q.ok() || q.size() != 5 || !as_f64(q[0], &cn.timer) || !as_i64(q[1], &cn.jumps) ||
                !as_f64(q[2], &cn.x) || !as_f64(q[3], &cn.y) || !as_i64(q[4], &cn.lines))
                return false;
            l.nodes.push_back(cn);
        }
        if (!ints_from(s[11], &l.lit)) return false;
        Seq ls(s[12]);
        if (!ls.ok()) return false;
        for (Py_ssize_t i = 0; i < ls.size(); i++) {
            double x, y;
            if (!pt_from(ls[i], &x, &y)) return false;
            l.lines.emplace_back(x, y);
        }
        return as_i64(s[13], &l.cstate) && as_f64(s[14], &l.linger) && as_bool(s[15], &l.can_hit_camo) &&
               opt_i64(s[16], &l.has_slot, &l.weapon_slot) && as_bool(s[17], &l.remove_on_round_end);
    }
}

// the tag of a package-3 live tuple (else the tuple belongs to fs_collectables.cpp col_task_from)
static bool is_live3_tag(PyObject* tag) {
    static const char* tags[] = {"timer", "timerfire", "effect", "aoe", "chain", "sacrifice", "bloon_spawned_event",
                                 "transfer_game"};
    for (const char* x : tags)
        if (PyUnicode_CompareWithASCIIString(tag, x) == 0) return true;
    return false;
}

static PyObject* live_to(const Data& d, const Task& task) {
    const LiveTask& l = *task.l;
    if (task.kind == TK_SACRIFICE)
        return Py_BuildValue("(sLLLNdNN)", "sacrifice", l.id, l.owner_tower, l.owner_player, ints_to_list(l.totals),
                             l.elapsed, bool_py(task.alive), bool_py(l.remove_on_round_end));
    if (task.kind == TK_TRANSFER)
        return Py_BuildValue("(sLLLLLNNNNNN)", "transfer_game", l.id, l.owner_tower, l.owner_player, l.target_bloon,
                             l.bside, pt_py(l.px, l.py), pt_py(l.tpx, l.tpy), pt_py(l.ox, l.oy),
                             bool_py(l.transferred), bool_py(task.alive), bool_py(l.remove_on_round_end));
    const char* tag = task.kind == TK_TIMER ? "timer" : task.kind == TK_TIMERFIRE ? "timerfire"
                      : task.kind == TK_EFFECT ? "effect" : task.kind == TK_AOE ? "aoe"
                      : task.kind == TK_SPAWN_EVENT ? "bloon_spawned_event" : "chain";
    const WeaponSpec* w = d.specs[l.spec]->weapon(l.ref_slot);
    PyObject* head = Py_BuildValue("(sLLLNNN)", tag, l.id, l.owner_tower, l.owner_player, val_to_py(w->ref),
                                   ints_tuple_i(l.path), bool_py(task.alive));
    PyObject* rest = nullptr;
    if (task.kind == TK_TIMER || task.kind == TK_TIMERFIRE || task.kind == TK_EFFECT) {
        PyObject* cd = l.has_child_dir ? Py_BuildValue("(ddd)", l.cdx, l.cdy, l.cdh) : (Py_INCREF(Py_None), Py_None);
        PyObject* ef = l.has_effect ? Py_BuildValue("(NdLNN)", bool_py(l.e_has_duration), l.e_anim_t, l.e_loops,
                                                    opt_float_py(l.e_has_stage, l.e_stage),
                                                    opt_float_py(l.e_has_anim_end, l.e_anim_end))
                                    : (Py_INCREF(Py_None), Py_None);
        rest = Py_BuildValue("(dNNdLNNNNNNNNNN)", l.delay, ints_tuple_i(l.indices), pt_py(l.ox, l.oy), l.elapsed,
                             l.loops_left, opt_float_py(l.has_heading, l.heading),
                             opt_int_py(l.has_target, l.target_bloon), opt_pt_py(l.has_tp, l.tpx, l.tpy),
                             opt_int_py(l.has_hit, l.hit_bloon), bool_py(l.can_hit_camo),
                             opt_int_py(l.has_slot, l.weapon_slot), bool_py(l.ug_ok), bool_py(l.remove_on_round_end),
                             cd, ef);
    } else if (task.kind == TK_AOE) {
        rest = Py_BuildValue("(ddddNNNN)", l.ox, l.oy, l.duration, l.elapsed, bool_py(l.can_hit_camo),
                             opt_int_py(l.has_slot, l.weapon_slot), bool_py(l.remove_on_round_end), bool_py(l.ug_ok));
    } else if (task.kind == TK_SPAWN_EVENT) {
        rest = Py_BuildValue("(dLNNNN)", l.remaining, l.count, opt_int_py(l.has_slot, l.weapon_slot),
                             bool_py(l.can_hit_camo), pt_py(l.ox, l.oy), bool_py(l.remove_on_round_end));
    } else {  // chain
        PyObject* ns = PyList_New((Py_ssize_t)l.nodes.size());
        for (size_t i = 0; i < l.nodes.size(); i++) {
            const ChainNode& cn = l.nodes[i];
            PyList_SET_ITEM(ns, i, Py_BuildValue("(dLddL)", cn.timer, cn.jumps, cn.x, cn.y, cn.lines));
        }
        PyObject* ls = PyList_New((Py_ssize_t)l.lines.size());
        for (size_t i = 0; i < l.lines.size(); i++) PyList_SET_ITEM(ls, i, pt_py(l.lines[i].first, l.lines[i].second));
        rest = Py_BuildValue("(NLNNNLdNNN)", pt_py(l.ox, l.oy), l.chain_id, ns, ints_to_list(l.lit), ls, l.cstate,
                             l.linger, bool_py(l.can_hit_camo), opt_int_py(l.has_slot, l.weapon_slot),
                             bool_py(l.remove_on_round_end));
    }
    // modifier_snapshot, [package 8] the embedded spec (the TaskSpec itself; None with a reference)
    PyObject* tail = Py_BuildValue("(NN)", modsnap_to(l.snap), val_to_py(l.emb));
    if (!head || !rest || !tail) { Py_XDECREF(head); Py_XDECREF(rest); Py_XDECREF(tail); return nullptr; }
    PyObject* hr = PySequence_Concat(head, rest);
    PyObject* out = hr ? PySequence_Concat(hr, tail) : nullptr;
    Py_DECREF(head);
    Py_DECREF(rest);
    Py_DECREF(tail);
    Py_XDECREF(hr);
    return out;
}

static bool task_from(const Data& d, PyObject* o, Task& task) {
    Seq s(o);
    if (s.ok() && s.size() > 0 && PyUnicode_Check(s[0])) {  // ("<kind>", ...)
        if (is_live3_tag(s[0])) return live_from(d, s, task);  // package 3 (fs_tasks.cpp)
        const char* k = PyUnicode_AsUTF8(s[0]);
        if (k && std::strncmp(k, "tower_modifier", 14) == 0) return modtask_from(o, task);  // fs_modifiers.cpp
        if (k && (std::strcmp(k, "fireovertime") == 0 || std::strcmp(k, "screenwipe") == 0))
            return pw_live_from(d, o, task);  // [B-147] fs_powers.cpp
        if (k && pw_task_kind_of(k) >= 0) return pw_task_from(o, task);                    // package 8 fs_powers.cpp
        return col_task_from(d, o, task);                                                  // fs_collectables.cpp
    }
    if (!s.ok() || s.size() != 22) { PyErr_SetString(PyExc_ValueError, "task tuple"); return false; }
    Projectile& p = task.p;
    if (!modsnap_from(s[21], &p.snap)) return false;
    task.kind = TK_PROJECTILE;
    i64 spec;
    std::vector<i64> path;
    bool ok = as_i64(s[0], &p.id) && as_i64(s[1], &p.owner_tower) && as_i64(s[2], &p.owner_player) &&
              as_i64(s[3], &spec) && as_i64(s[4], &p.ref_slot) && ints_from(s[5], &path) && as_f64(s[6], &p.x) &&
              as_f64(s[7], &p.y) && as_f64(s[8], &p.prev_x) && as_f64(s[9], &p.prev_y) && as_f64(s[10], &p.heading) &&
              as_f64(s[11], &p.speed) && as_bool(s[12], &task.alive) && as_f64(s[13], &p.travelled) &&
              as_f64(s[14], &p.elapsed) && as_i64(s[15], &p.pierce_left) && as_bool(s[16], &p.landed) &&
              opt_i64(s[17], &p.has_target, &p.target_bloon) && as_bool(s[18], &p.can_hit_camo) &&
              ints_from(s[19], &p.hit_moabs);
    if (!ok) return false;
    p.spec = (int)spec;
    for (i64 x : path) p.path.push_back((int)x);
    p.node = node_at(d, p.spec, p.ref_slot, p.path);
    if (!p.node || p.node->type != TT_PROJECTILE) { PyErr_SetString(PyExc_LookupError, "projectile task path"); return false; }
    Val pv;
    if (!val_from_py_deep(s[20], &pv) || pv.t != Val::DICT) { PyErr_SetString(PyExc_TypeError, "projectile private"); return false; }
    p.priv = std::move(pv.d);
    // typed mirrors of the dynamic private entries
    namespace X = K2;
    const Val* v;
    if ((v = dget(p.priv, X::radius)) && v->t == Val::FLT) p.radius = v->f;
    else { PyErr_SetString(PyExc_TypeError, "projectile radius"); return false; }
    if ((v = dget(p.priv, X::underground_ok))) p.underground_ok = v->truthy();
    if ((v = dget(p.priv, X::weapon_slot)) && v->t == Val::INT) { p.has_weapon_slot = true; p.weapon_slot = v->i; }
    if ((v = dget(p.priv, X::hid))) { p.has_hid = true; p.hid = v->i; }
    if ((v = dget(p.priv, X::payload_fired))) p.payload_fired = v->truthy();
    if ((v = dget(p.priv, X::lifetime)) && v->t != Val::NONE) {
        if (v->t != Val::FLT && v->t != Val::INT) { PyErr_SetString(PyExc_TypeError, "projectile lifetime"); return false; }
        p.has_lt = true;
        p.lt = v->t == Val::FLT ? v->f : (double)v->i;
    }
    if ((v = dget(p.priv, X::mv)) && v->t == Val::DICT) {
        const Val* co = dget(v->d, X::cutoff);
        if (co && co->t == Val::FLT) { p.has_cutoff = true; p.cutoff = co->f; }
        const Val* fd = dget(v->d, X::fdir);
        if (fd && (fd->t == Val::TUPLE || fd->t == Val::LIST) && fd->l.size() == 3 && fd->l[0].t == Val::FLT &&
            fd->l[1].t == Val::FLT && fd->l[2].t == Val::FLT) {
            p.has_fdir = true;
            p.fdx = fd->l[0].f;
            p.fdy = fd->l[1].f;
            p.fdh = fd->l[2].f;
        }
    }
    if ((v = dget(p.priv, X::wpos)) && (v->t == Val::TUPLE || v->t == Val::LIST) && v->l.size() == 2 &&
        v->l[0].t == Val::FLT && v->l[1].t == Val::FLT) {
        p.has_w = true;
        p.wx = v->l[0].f;
        p.wy = v->l[1].f;
    }
    return mv_import(p);  // [package 2] private["mv"] of the other movements, the RBE keys (fs_projectiles.cpp)
}

// [package 6+] private["gone_tower"] holds a Bloons::gone index natively: exported as the side's shared GoneTower
// object (the one its statuses get), imported back to the index through the same identity memo
static PyObject* proj_priv_export(const Projectile& p, const Bloons& b, std::vector<PyObject*>& gone_cache) {
    const Val* g = dget(p.priv, K2::gone_tower);
    if (!g || g->t != Val::INT) return proj_priv_to_py(p);
    PyObject* obj = gone_to_py(b, (int)g->i, gone_cache);
    if (!obj) return nullptr;
    Projectile q = p;
    dset(q.priv, K2::gone_tower, Val::ob(obj));
    Py_DECREF(obj);
    return proj_priv_to_py(q);
}

static PyObject* task_to(const Data& d, const Task& task, const Bloons& b, std::vector<PyObject*>& gone_cache) {
    if (task.is_live3()) return live_to(d, task);                 // fs_tasks.cpp
    if (task.kind == TK_TOWER_MODIFIER || task.kind == TK_ROUND_DURATION) return modtask_to(task);  // fs_modifiers.cpp
    if (task.kind == TK_PW_FOT || task.kind == TK_PW_WIPE) return pw_live_to(d, task);  // [B-147] fs_powers.cpp
    if (pw_task_kind(task.kind)) return pw_task_to(task);  // package 8 fs_powers.cpp
    if (task.kind != TK_PROJECTILE) return col_task_to(d, task);  // fs_collectables.cpp
    const Projectile& p = task.p;
    std::vector<i64> path(p.path.begin(), p.path.end());
    const WeaponSpec* w = d.specs[p.spec]->weapon(p.ref_slot);
    PyObject* ref = val_to_py(w->ref);
    if (PyTuple_Check(ref) && PyTuple_GET_SIZE(ref) == 0) path.clear();  // [package 8] no reference: task_ref ((), ())
    return Py_BuildValue("(LLLNNddddddOddLONONNN)", p.id, p.owner_tower, p.owner_player, ref, ints_to_tuple(path), p.x,
                         p.y, p.prev_x, p.prev_y, p.heading, p.speed, task.alive ? Py_True : Py_False, p.travelled,
                         p.elapsed, p.pierce_left, p.landed ? Py_True : Py_False,
                         opt_int_py(p.has_target, p.target_bloon), p.can_hit_camo ? Py_True : Py_False,
                         ints_to_list(p.hit_moabs), proj_priv_export(p, b, gone_cache), modsnap_to(p.snap));
}

static bool side_from(const Data& d, PyObject* o, Side& sd) {
    Seq t(o);
    if (!t.ok() || t.size() != 15) { PyErr_SetString(PyExc_ValueError, "side tuple"); return false; }
    if (!homing_from_py(t[13], sd)) return false;  // [package 2] SideState.homing (fs_projectiles.cpp)
    {
        Seq mm(t[14]);  // [redeploy] SideState.mask_mods (fs_aircraft.cpp)
        if (!mm.ok()) return false;
        for (Py_ssize_t i = 0; i < mm.size(); i++) {
            MaskMod m;
            if (!mask_mod_from(mm[i], &m)) return false;
            sd.mask_mods.push_back(m);
        }
    }
    if (!as_i64(t[0], &sd.index)) return false;
    sd.map_name = intern(t[1]);
    sd.map_side = intern(t[2]);
    sd.ms = d.map(sd.map_name, sd.map_side);
    if (!sd.ms) { PyErr_SetString(PyExc_LookupError, "map side not loaded in Data"); return false; }
    std::vector<std::pair<PyObject*, int>> gone_memo;  // GoneTower identity -> Bloons::gone index (statuses, tasks)
    if (!bloons_from(t[3], sd.bloons, gone_memo)) return false;
    {
        Seq sp(t[4]);
        if (!sp.ok() || sp.size() != 4) return false;
        Seq nw(sp[0]), sq(sp[1]), selfq(sp[3]);  // [pwf] sp[3] = the self queue
        if (!nw.ok() || !sq.ok() || !selfq.ok()) return false;
        for (Py_ssize_t i = 0; i < selfq.size(); i++) {
            WaveRuntime w;
            if (!wave_from(selfq[i], &w)) return false;
            sd.spawner.self_queue.push_back(std::move(w));
        }
        for (Py_ssize_t i = 0; i < nw.size(); i++) {
            WaveRuntime w;
            if (!wave_from(nw[i], &w)) return false;
            sd.spawner.natural_waves.push_back(std::move(w));
        }
        for (Py_ssize_t i = 0; i < sq.size(); i++) {
            WaveRuntime w;
            if (!wave_from(sq[i], &w)) return false;
            sd.spawner.send_queue.push_back(std::move(w));
        }
        if (!as_i64(sp[2], &sd.spawner.spawn_counter)) return false;
    }
    {
        Seq ms(t[5]);
        if (!ms.ok()) return false;
        for (Py_ssize_t i = 0; i < ms.size(); i++) {
            Seq m(ms[i]);
            if (!m.ok() || m.size() != 11) return false;
            SpawnModifier sm;
            if (!as_i64(m[0], &sm.id)) return false;
            sm.source = intern(m[1]);
            if (!as_i64(m[2], &sm.owner_player) || !as_f64(m[3], &sm.remaining) || !as_i64(m[4], &sm.affects) ||
                !as_f64(m[5], &sm.speed_multiplier) || !as_f64(m[6], &sm.interval_multiplier) ||
                !as_f64(m[7], &sm.health_multiplier) || !as_bool(m[8], &sm.affects_children) ||
                !as_i64(m[9], &sm.persists) || !dict_from_py(m[10], &sm.params))
                return false;
            sd.spawn_modifiers.push_back(std::move(sm));
        }
    }
    {
        Seq r(t[6]);
        if (!r.ok() || r.size() != 7) return false;
        RoundSlot& rs = sd.round;
        if (!as_i64(r[0], &rs.round) || !as_bool(r[1], &rs.active) || !as_i64(r[2], &rs.natural_alive) ||
            !opt_f64(r[3], &rs.has_completed_at, &rs.completed_at) || !as_f64(r[4], &rs.spawn_window) ||
            !as_i64(r[5], &rs.pattern_round) || !as_i64(r[6], &rs.pattern_pos))
            return false;
    }
    if (!stats_from(t[7], &sd.stats)) return false;
    sd.target_exclude = t[8];
    Py_INCREF(sd.target_exclude);
    sd.damage_exclude = t[9];
    Py_INCREF(sd.damage_exclude);
    if (!int_list_types(d, t[8], &sd.target_exclude_types) || !int_list_types(d, t[9], &sd.damage_exclude_types))
        return false;
    {
        Seq tw(t[10]), tk(t[11]), pt(t[12]);
        if (!tw.ok() || !tk.ok() || !pt.ok()) return false;
        for (Py_ssize_t i = 0; i < tw.size(); i++) {
            sd.towers.emplace_back();
            if (!tower_from(d, tw[i], sd.towers.back())) return false;
        }
        for (Py_ssize_t i = 0; i < tk.size(); i++) {
            sd.tasks.emplace_back();
            if (!task_from(d, tk[i], sd.tasks.back())) return false;
        }
        for (Py_ssize_t i = 0; i < pt.size(); i++) {
            sd.pending_tasks.emplace_back();
            if (!task_from(d, pt[i], sd.pending_tasks.back())) return false;
        }
        // [package 3] the pending RandomFires of one removed tower share its TowerState (engine.towers.remove_tower
        // hands every one the same object): one shared Tower per id
        std::vector<std::shared_ptr<Tower>> shared;
        auto share = [&](Task& k) {
            if (k.kind != TK_RANDOMFIRE || !k.c->user_tower) return;
            for (auto& u : shared)
                if (u->id == k.c->user_tower->id) { k.c->user_tower = u; return; }
            shared.push_back(k.c->user_tower);
        };
        for (auto& k : sd.tasks) share(k);
        for (auto& k : sd.pending_tasks) share(k);
    }
    // [package 6+] a projectile's GoneTower object -> the Bloons::gone index its statuses share (same identity memo)
    auto gone_in = [&](Task& k) {
        if (k.kind != TK_PROJECTILE) return true;
        Val* g = dget_mut(k.p.priv, K2::gone_tower);
        if (!g || g->t != Val::OBJ) return true;
        int idx = gone_from_py(g->o, sd.bloons, gone_memo);
        if (idx < 0) return false;
        *g = Val::in(idx);
        return true;
    };
    for (auto& k : sd.tasks)
        if (!gone_in(k)) return false;
    for (auto& k : sd.pending_tasks)
        if (!gone_in(k)) return false;
    return true;
}

// light: the bloons are None (bridge.export_into(light=True) leaves them as they were)
static PyObject* side_to(const Data& d, const Side& sd, bool light) {
    PyObject* nw = PyList_New((Py_ssize_t)sd.spawner.natural_waves.size());
    for (size_t i = 0; i < sd.spawner.natural_waves.size(); i++)
        PyList_SET_ITEM(nw, i, wave_to(sd.spawner.natural_waves[i]));
    PyObject* sq = PyList_New((Py_ssize_t)sd.spawner.send_queue.size());
    for (size_t i = 0; i < sd.spawner.send_queue.size(); i++) PyList_SET_ITEM(sq, i, wave_to(sd.spawner.send_queue[i]));
    PyObject* selfq = PyList_New((Py_ssize_t)sd.spawner.self_queue.size());  // [pwf]
    for (size_t i = 0; i < sd.spawner.self_queue.size(); i++)
        PyList_SET_ITEM(selfq, i, wave_to(sd.spawner.self_queue[i]));
    PyObject* sp = Py_BuildValue("(NNLN)", nw, sq, sd.spawner.spawn_counter, selfq);
    PyObject* mods = PyList_New((Py_ssize_t)sd.spawn_modifiers.size());
    for (size_t i = 0; i < sd.spawn_modifiers.size(); i++) {
        const SpawnModifier& m = sd.spawn_modifiers[i];
        PyList_SET_ITEM(mods, i, Py_BuildValue("(LOLdLdddOLN)", m.id, pystr(m.source), m.owner_player, m.remaining,
                                               m.affects, m.speed_multiplier, m.interval_multiplier,
                                               m.health_multiplier, m.affects_children ? Py_True : Py_False,
                                               m.persists, dict_to_py(m.params)));
    }
    const RoundSlot& rs = sd.round;
    PyObject* rnd = Py_BuildValue("(LOLNdLL)", rs.round, rs.active ? Py_True : Py_False, rs.natural_alive,
                                  opt_float_py(rs.has_completed_at, rs.completed_at), rs.spawn_window, rs.pattern_round,
                                  rs.pattern_pos);
    PyObject* tw = PyList_New((Py_ssize_t)sd.towers.size());
    for (size_t i = 0; i < sd.towers.size(); i++) PyList_SET_ITEM(tw, i, tower_to(sd.towers[i]));
    std::vector<PyObject*> gone_cache;  // [package 6+] one GoneTower object per Bloons::gone entry (statuses, tasks)
    PyObject* bl = Py_None;
    if (light) Py_INCREF(bl);
    else bl = bloons_to(sd.bloons, gone_cache);
    PyObject* tk = PyList_New((Py_ssize_t)sd.tasks.size());
    for (size_t i = 0; i < sd.tasks.size(); i++) PyList_SET_ITEM(tk, i, task_to(d, sd.tasks[i], sd.bloons, gone_cache));
    PyObject* pt = PyList_New((Py_ssize_t)sd.pending_tasks.size());
    for (size_t i = 0; i < sd.pending_tasks.size(); i++)
        PyList_SET_ITEM(pt, i, task_to(d, sd.pending_tasks[i], sd.bloons, gone_cache));
    for (PyObject* o : gone_cache) Py_XDECREF(o);
    PyObject* mm = PyTuple_New((Py_ssize_t)sd.mask_mods.size());  // [redeploy]
    for (size_t i = 0; i < sd.mask_mods.size(); i++) PyTuple_SET_ITEM(mm, i, mask_mod_to(sd.mask_mods[i]));
    return Py_BuildValue("(LOONNNNNOONNNNN)", sd.index, pystr(sd.map_name), pystr(sd.map_side), bl, sp,
                         mods, rnd, stats_to(sd.stats), sd.target_exclude, sd.damage_exclude, tw, tk, pt,
                         homing_to_py(sd), mm);
}

static bool player_from(const Data& d, PyObject* o, Player& p) {
    Seq t(o);
    if (!t.ok() || t.size() < 18 || t.size() > 20) { PyErr_SetString(PyExc_ValueError, "player tuple"); return false; }
    if (!as_i64(t[0], &p.index)) return false;
    if (t.size() == 20) {  // [limited] PlayerState.limited ((name, left), ...)
        Seq lt(t[19]);
        if (!lt.ok()) return false;
        for (Py_ssize_t i = 0; i < lt.size(); i++) {
            Seq e(lt[i]);
            i64 n;
            if (!e.ok() || e.size() != 2 || !as_i64(e[1], &n)) return false;
            p.limited.push_back({intern(e[0]), n});
        }
    }
    if (t.size() >= 19) {  // [send-mirror] PlayerState.mirror_lag
        Seq mf(t[18]);
        if (!mf.ok()) return false;
        for (Py_ssize_t i = 0; i < mf.size(); i++) {
            i64 v;
            if (!as_i64(mf[i], &v)) return false;
            p.mirror_lag.push_back(v);
        }
    }
    if (t[17] != Py_None) {  // package 6: PlayerState.cursor (x, y)
        Seq cu(t[17]);
        if (!cu.ok() || cu.size() != 2 || !as_f64(cu[0], &p.cursor_x) || !as_f64(cu[1], &p.cursor_y)) return false;
        p.has_cursor = true;
    }
    p.loadout = t[1];
    Py_INCREF(p.loadout);
    if (!as_f64(t[2], &p.cash) || !as_f64(t[3], &p.income) || !as_i64(t[4], &p.lives) ||
        !as_f64(t[5], &p.income_timer) || !as_f64(t[6], &p.income_multiplier) || !as_f64(t[7], &p.game_time))
        return false;
    Seq pw(t[8]);
    if (!pw.ok()) return false;
    for (Py_ssize_t i = 0; i < pw.size(); i++) {
        Seq q(pw[i]);
        PowerTracker tr;
        if (!q.ok() || q.size() != 4) return false;
        tr.power = intern(q[0]);
        if (!as_i64(q[1], &tr.max_uses) || !as_i64(q[2], &tr.uses) || !as_f64(q[3], &tr.elapsed)) return false;
        auto it = d.power_index.find(tr.power);
        if (it == d.power_index.end()) { PyErr_SetString(PyExc_LookupError, "power not in Data"); return false; }
        tr.pidx = it->second;
        p.powers.push_back(tr);
    }
    return as_f64(t[9], &p.global_power_lock) && as_i64(t[10], &p.send_unlock_reducers) && as_bool(t[11], &p.game_over) &&
           opt_f64(t[12], &p.has_sync_cash, &p.synced_cash) && opt_f64(t[13], &p.has_sync_income, &p.synced_income) &&
           stats_from(t[14], &p.stats) && as_f64(t[15], &p.net_tick_timer) &&
           opt_i64(t[16], &p.has_sync_lives, &p.synced_lives);
}

static PyObject* player_to(const Player& p) {
    PyObject* pw = PyList_New((Py_ssize_t)p.powers.size());
    for (size_t i = 0; i < p.powers.size(); i++)
        PyList_SET_ITEM(pw, i, Py_BuildValue("(OLLd)", pystr(p.powers[i].power), p.powers[i].max_uses, p.powers[i].uses,
                                             p.powers[i].elapsed));
    PyObject* cur;
    if (p.has_cursor) cur = Py_BuildValue("(dd)", p.cursor_x, p.cursor_y);
    else { cur = Py_None; Py_INCREF(cur); }
    PyObject* mf = PyList_New((Py_ssize_t)p.mirror_lag.size());  // [send-mirror]
    for (size_t i = 0; i < p.mirror_lag.size(); i++) PyList_SET_ITEM(mf, i, PyLong_FromLongLong(p.mirror_lag[i]));
    PyObject* lt = PyTuple_New((Py_ssize_t)p.limited.size());  // [limited]
    for (size_t i = 0; i < p.limited.size(); i++)
        PyTuple_SET_ITEM(lt, i, Py_BuildValue("(OL)", pystr(p.limited[i].first), p.limited[i].second));
    return Py_BuildValue("(LOddLdddNdLONNNdNNNN)", p.index, p.loadout, p.cash, p.income, p.lives, p.income_timer,
                         p.income_multiplier, p.game_time, pw, p.global_power_lock, p.send_unlock_reducers,
                         p.game_over ? Py_True : Py_False, opt_float_py(p.has_sync_cash, p.synced_cash),
                         opt_float_py(p.has_sync_income, p.synced_income), stats_to(p.stats), p.net_tick_timer,
                         opt_int_py(p.has_sync_lives, p.synced_lives), cur, mf, lt);
}

static bool pending_from(PyObject* o, PendingAction* a) {
    Seq t(o);
    if (!t.ok() || (t.size() != 9 && t.size() != 10)) { PyErr_SetString(PyExc_ValueError, "pending tuple"); return false; }
    a->obj = t[0];
    Py_INCREF(a->obj);
    i64 kind;
    if (!as_i64(t[1], &a->tick) || !as_i64(t[2], &a->player) || !as_i64(t[3], &a->seq) || !as_i64(t[4], &kind)) return false;
    a->kind = (int)kind;
    a->bloonset = t[5] == Py_None ? -1 : intern(t[5]);
    if (!as_bool(t[6], &a->camo) || !as_bool(t[7], &a->regrow)) return false;
    a->power = t[8] == Py_None ? -1 : intern(t[8]);
    if (t.size() == 10 && !pending_extra_from(t[9], a)) return false;  // [C3] tower action arguments
    return true;
}

bool state_from_pack(std::shared_ptr<const Data> data, PyObject* pack, State* s) {
    s->data = data;
    const Data& d = *data;
    Seq t(pack);
    if (!t.ok() || t.size() != 15) { PyErr_SetString(PyExc_ValueError, "state tuple"); return false; }
    if (!as_i64(t[0], &s->tick) || !as_i64(t[1], &s->next_id) || !as_i64(t[2], &s->action_seq) ||
        !as_i64(t[3], &s->net_seq))
        return false;
    s->rng_seed = PyLong_AsUnsignedLongLongMask(t[4]);
    if (PyErr_Occurred()) return false;
    {
        Seq st(t[5]);
        if (!st.ok()) return false;
        for (Py_ssize_t i = 0; i < st.size(); i++) {
            Seq kv(st[i]);
            if (!kv.ok() || kv.size() != 2) return false;
            u64 v = PyLong_AsUnsignedLongLongMask(kv[1]);
            if (PyErr_Occurred()) return false;
            s->streams.emplace_back(intern(kv[0]), v);
        }
    }
    {
        Seq r(t[6]);
        if (!r.ok() || r.size() != 7) return false;
        RoundState& rs = s->round;
        if (!as_i64(r[0], &rs.current)) return false;
        Seq tm(r[1]);
        if (!tm.ok()) return false;
        for (Py_ssize_t i = 0; i < tm.size(); i++) {
            Seq q(tm[i]);
            RoundTimer rt;
            if (!q.ok() || q.size() != 4 || !as_f64(q[0], &rt.threshold) || !as_f64(q[1], &rt.elapsed) ||
                !as_i64(q[2], &rt.round))
                return false;
            rt.reason = intern(q[3]);
            rs.timers.push_back(rt);
        }
        if (!as_i64(r[2], &rs.round_seed) || !as_i64(r[3], &rs.round_rng) ||
            !opt_f64(r[4], &rs.has_host_completed, &rs.host_completed_at) ||
            !opt_f64(r[5], &rs.has_guest_completed, &rs.guest_completed_at) || !as_f64(r[6], &rs.round_started_at))
            return false;
    }
    {
        Seq ps(t[7]);
        if (!ps.ok() || ps.size() != 2) return false;
        s->players.resize(2);
        for (int i = 0; i < 2; i++)
            if (!player_from(d, ps[i], s->players[i])) return false;
    }
    {
        Seq ss(t[8]);
        if (!ss.ok() || ss.size() != 2) return false;
        s->sides.resize(2);
        for (int i = 0; i < 2; i++)
            if (!side_from(d, ss[i], s->sides[i])) return false;
    }
    {
        Seq pa(t[9]);
        if (!pa.ok()) return false;
        for (Py_ssize_t i = 0; i < pa.size(); i++) {
            PendingAction a;
            if (!pending_from(pa[i], &a)) return false;
            s->pending.push_back(a);
        }
    }
    {
        Seq nw(t[10]);
        if (!nw.ok()) return false;
        for (Py_ssize_t i = 0; i < nw.size(); i++) {
            Seq q(nw[i]);
            NetMsg m;
            if (!q.ok() || q.size() != 6 || !as_f64(q[0], &m.deliver_at) || !as_i64(q[1], &m.seq) ||
                !as_i64(q[2], &m.sender))
                return false;
            m.kind = intern(q[3]);
            if (!dict_from_py(q[4], &m.payload) || !as_i64(q[5], &m.posted_tick)) return false;
            s->network.push_back(std::move(m));
        }
    }
    if (t[11] != Py_None) {
        Seq r(t[11]);
        if (!r.ok() || r.size() != 4) return false;
        s->result.set = true;
        if (!opt_i64(r[0], &s->result.has_winner, &s->result.winner)) return false;
        s->result.reason = intern(r[1]);
        if (!as_i64(r[2], &s->result.tick) || !as_i64(r[3], &s->result.round)) return false;
    }
    {
        Seq rp(t[12]);
        if (!rp.ok()) return false;
        for (Py_ssize_t i = 0; i < rp.size(); i++) {
            Seq kv(rp[i]);
            if (!kv.ok() || kv.size() != 2) return false;
            std::vector<int> names;
            Seq ns(kv[1]);
            if (!ns.ok()) return false;
            for (Py_ssize_t j = 0; j < ns.size(); j++) names.push_back(intern(ns[j]));
            s->reported.sets.emplace_back(intern(kv[0]), names);
        }
    }
    {
        Seq cf(t[13]);
        if (!cf.ok() || cf.size() < 4 || cf.size() > 6) return false;
        if (cf.size() == 6 && !as_i64(cf[5], &s->rc_transit)) return false;  // [rc-transit]
        if (!opt_i64(cf[0], &s->has_max_round, &s->max_round) || !opt_i64(cf[1], &s->has_max_ticks, &s->max_ticks) ||
            !as_f64(cf[2], &s->network_latency) || !as_i64(cf[3], &s->host_slot))
            return false;
        if (cf.size() >= 5) {  // [C3] MatchConfig.loadouts[i].towers
            Seq lo(cf[4]);
            if (!lo.ok() || lo.size() != 2) return false;
            for (int i = 0; i < 2; i++) {
                Seq names(lo[i]);
                if (!names.ok()) return false;
                for (Py_ssize_t j = 0; j < names.size(); j++) s->players[i].loadout_towers.push_back(intern(names[j]));
            }
        }
    }
    (void)t[14];
    return true;
}

PyObject* state_to_pack(const State& s, bool light) {
    PyObject* streams = PyList_New((Py_ssize_t)s.streams.size());
    for (size_t i = 0; i < s.streams.size(); i++)
        PyList_SET_ITEM(streams, i, Py_BuildValue("(OK)", pystr(s.streams[i].first), (unsigned long long)s.streams[i].second));
    const RoundState& rs = s.round;
    PyObject* timers = PyList_New((Py_ssize_t)rs.timers.size());
    for (size_t i = 0; i < rs.timers.size(); i++)
        PyList_SET_ITEM(timers, i, Py_BuildValue("(ddLO)", rs.timers[i].threshold, rs.timers[i].elapsed, rs.timers[i].round,
                                                 pystr(rs.timers[i].reason)));
    PyObject* rnd = Py_BuildValue("(LNLLNNd)", rs.current, timers, rs.round_seed, rs.round_rng,
                                  opt_float_py(rs.has_host_completed, rs.host_completed_at),
                                  opt_float_py(rs.has_guest_completed, rs.guest_completed_at), rs.round_started_at);
    PyObject* players = Py_BuildValue("(NN)", player_to(s.players[0]), player_to(s.players[1]));
    PyObject* sides = Py_BuildValue("(NN)", side_to(*s.data, s.sides[0], light), side_to(*s.data, s.sides[1], light));
    PyObject* pending = PyList_New((Py_ssize_t)s.pending.size());
    for (size_t i = 0; i < s.pending.size(); i++) {
        Py_INCREF(s.pending[i].obj);
        PyList_SET_ITEM(pending, i, s.pending[i].obj);
    }
    PyObject* results = PyList_New((Py_ssize_t)s.new_results.size());
    for (size_t i = 0; i < s.new_results.size(); i++) {
        const ActionRes& r = s.new_results[i];
        PyObject* reason = r.reason >= 0 ? pystr(r.reason) : Py_None;
        PyList_SET_ITEM(results, i, Py_BuildValue("(LLLOOON)", r.tick, r.player, r.seq, r.action,
                                                  r.accepted ? Py_True : Py_False, reason, dict_to_py(r.info)));
    }
    PyObject* net = PyList_New((Py_ssize_t)s.network.size());
    for (size_t i = 0; i < s.network.size(); i++) {
        const NetMsg& m = s.network[i];
        PyList_SET_ITEM(net, i, Py_BuildValue("(dLLONL)", m.deliver_at, m.seq, m.sender, pystr(m.kind),
                                              dict_to_py(m.payload), m.posted_tick));
    }
    PyObject* events = PyList_New((Py_ssize_t)s.new_events.size());
    for (size_t i = 0; i < s.new_events.size(); i++) {
        const EvRec& e = s.new_events[i];
        PyList_SET_ITEM(events, i, Py_BuildValue("(OLNNN)", pystr(e.kind), e.tick, opt_int_py(e.has_player, e.player),
                                                 opt_int_py(e.has_side, e.side), dict_to_py(e.data)));
    }
    PyObject* result;
    if (s.result.set)
        result = Py_BuildValue("(NOLL)", opt_int_py(s.result.has_winner, s.result.winner), pystr(s.result.reason),
                               s.result.tick, s.result.round);
    else {
        result = Py_None;
        Py_INCREF(result);
    }
    PyObject* rep = PyList_New((Py_ssize_t)s.reported.sets.size());
    for (size_t i = 0; i < s.reported.sets.size(); i++) {
        const auto& p = s.reported.sets[i];
        PyObject* names = PyList_New((Py_ssize_t)p.second.size());
        for (size_t j = 0; j < p.second.size(); j++) {
            Py_INCREF(pystr(p.second[j]));
            PyList_SET_ITEM(names, j, pystr(p.second[j]));
        }
        PyList_SET_ITEM(rep, i, Py_BuildValue("(ON)", pystr(p.first), names));
    }
    return Py_BuildValue("(LLLLKNNNNNNNNNN)", s.tick, s.next_id, s.action_seq, s.net_seq, (unsigned long long)s.rng_seed,
                         streams, rnd, players, sides, pending, net, result, rep, events, results);
}

}  // namespace fs
