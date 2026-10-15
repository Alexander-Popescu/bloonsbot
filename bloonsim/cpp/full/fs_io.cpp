// Python <-> C++ conversion: interned strings, Val/Dict, the static Data pack and the state pack.
// The pack formats are defined by bloonsim/fast/static.py and bloonsim/fast/bridge.py (keep them in sync).
#include "fs.h"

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
    }
    Py_RETURN_NONE;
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
    return true;
}

// add_map(map_name, side_name, routes, spawn_nodes, spawn_pattern, send_node, lut)
//   routes: [(node, xs bytes, ys bytes, cum bytes, n, ug [(lo, hi)], left_open, length)]
bool data_add_map(Data* D, PyObject* args) {
    PyObject *mname, *sname, *routes, *spawn_nodes, *pattern, *lut;
    long long send_node;
    if (!PyArg_ParseTuple(args, "UUOOOLO", &mname, &sname, &routes, &spawn_nodes, &pattern, &send_node, &lut)) return false;
    auto m = std::make_unique<MapSide>();
    m->map_name = intern(mname);
    m->side_name = intern(sname);
    m->send_node = send_node;
    Seq rs(routes);
    if (!rs.ok()) return false;
    i64 maxnode = -1;
    for (Py_ssize_t i = 0; i < rs.size(); i++) {
        Seq t(rs[i]);
        if (!t.ok() || t.size() != 8) { PyErr_SetString(PyExc_ValueError, "route tuple"); return false; }
        i64 node, n;
        if (!as_i64(t[0], &node) || !as_i64(t[4], &n)) return false;
        Route r;
        if (!buf_copy(t[1], &r.xs, n, "xs") || !buf_copy(t[2], &r.ys, n, "ys") || !buf_copy(t[3], &r.cum, n, "cum"))
            return false;
        Seq ug(t[5]);
        if (!ug.ok()) return false;
        for (Py_ssize_t j = 0; j < ug.size(); j++) {
            Seq iv(ug[j]);
            double lo, hi;
            if (!iv.ok() || iv.size() != 2 || !as_f64(iv[0], &lo) || !as_f64(iv[1], &hi)) return false;
            r.ug.emplace_back((float)lo, (float)hi);
        }
        if (!as_bool(t[6], &r.ug_left_open)) return false;
        double L;
        if (!as_f64(t[7], &L)) return false;
        r.length = (float)L;
        maxnode = std::max(maxnode, node);
        m->route_nodes.push_back(node);
        m->routes.push_back(std::move(r));
    }
    m->node_to_route.assign(maxnode + 1, -1);
    for (size_t i = 0; i < m->route_nodes.size(); i++) m->node_to_route[m->route_nodes[i]] = (i64)i;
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

static bool status_from(PyObject* o, StatusInst* st) {
    Seq t(o);
    if (!t.ok() || t.size() != 11) { PyErr_SetString(PyExc_ValueError, "status tuple"); return false; }
    unsigned long long bit = PyLong_AsUnsignedLongLongMask(t[0]);
    if (PyErr_Occurred()) return false;
    st->bit = bit;
    return as_f64(t[1], &st->remaining) && as_i64(t[2], &st->layers_left) && as_f64(t[3], &st->speed_scale) &&
           as_f64(t[4], &st->damage_rate) && as_f64(t[5], &st->dot_timer) &&
           opt_i64(t[6], &st->has_src_tower, &st->source_tower) &&
           opt_i64(t[7], &st->has_src_player, &st->source_player) && dict_from_py(t[8], &st->params) &&
           as_bool(t[9], &st->permanent) && as_f64(t[10], &st->duration);
}
static PyObject* status_to(const StatusInst& st) {
    return Py_BuildValue("(KdLddNNNNOd)", (unsigned long long)st.bit, st.remaining, st.layers_left, st.speed_scale,
                         st.damage_rate, PyFloat_FromDouble(st.dot_timer), opt_int_py(st.has_src_tower, st.source_tower),
                         opt_int_py(st.has_src_player, st.source_player), dict_to_py(st.params),
                         st.permanent ? Py_True : Py_False, st.duration);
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

static bool bloons_from(PyObject* o, Bloons& b) {
    Seq t(o);
    if (!t.ok() || t.size() != 27) { PyErr_SetString(PyExc_ValueError, "bloons tuple"); return false; }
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
    ok = sparse_from(t[20], b, b.statuses, [](PyObject* v, std::vector<StatusInst>* out) {
             Seq s(v);
             if (!s.ok()) return false;
             out->resize(s.size());
             for (Py_ssize_t i = 0; i < s.size(); i++)
                 if (!status_from(s[i], &(*out)[i])) return false;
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
                     "regrow_history");
    return ok;
}

static PyObject* bloons_to(const Bloons& b) {
    i64 n = b.n;
    PyObject* sts = sparse_to(b, b.statuses, [](const std::vector<StatusInst>& v) {
        PyObject* l = PyList_New((Py_ssize_t)v.size());
        for (size_t i = 0; i < v.size(); i++) PyList_SET_ITEM(l, i, status_to(v[i]));
        return l;
    });
    PyObject* ring = sparse_to(b, b.hit_ring, [](const std::vector<i64>& v) { return ints_to_list(v); });
    PyObject* anc = sparse_to(b, b.moab_ancestors, [](const std::vector<i64>& v) { return ints_to_list(v); });
    PyObject* ovf = sparse_to(b, b.overflow, [](double v) { return PyFloat_FromDouble(v); });
    PyObject* ldt = sparse_to(b, b.last_damage_type, [](int v) { PyObject* o = pystr(v); Py_INCREF(o); return o; });
    PyObject* ef = sparse_to(b, b.engine_flags, [](i64 v) { return PyLong_FromLongLong(v); });
    PyObject* hist = sparse_to(b, b.regrow_history, [](const std::vector<i64>& v) { return ints_to_tuple(v); });
    return Py_BuildValue("(LNNNNNNNNNNNNNNNNNNNNNNNNNN)", n, to_bytes(b.id, n), to_bytes(b.alive, n), to_bytes(b.popped, n),
                         to_bytes(b.type_idx, n), to_bytes(b.spawned_type_idx, n), to_bytes(b.health, n),
                         to_bytes(b.max_health, n), to_bytes(b.route, n), to_bytes(b.distance, n), to_bytes(b.x, n),
                         to_bytes(b.y, n), to_bytes(b.camo, n), to_bytes(b.regrow, n), to_bytes(b.regrow_timer, n),
                         to_bytes(b.sent, n), to_bytes(b.natural, n), to_bytes(b.underground, n),
                         to_bytes(b.spawn_round, n), to_bytes(b.freeplay, n), sts, ring, anc, ovf, ldt, ef, hist);
}

static bool int_list_types(const Data& d, PyObject* tup, std::vector<int>* out) {
    Seq s(tup);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) out->push_back(d.type_of(intern(s[i])));
    return true;
}

static bool side_from(const Data& d, PyObject* o, Side& sd) {
    Seq t(o);
    if (!t.ok() || t.size() != 10) { PyErr_SetString(PyExc_ValueError, "side tuple"); return false; }
    if (!as_i64(t[0], &sd.index)) return false;
    sd.map_name = intern(t[1]);
    sd.map_side = intern(t[2]);
    sd.ms = d.map(sd.map_name, sd.map_side);
    if (!sd.ms) { PyErr_SetString(PyExc_LookupError, "map side not loaded in Data"); return false; }
    if (!bloons_from(t[3], sd.bloons)) return false;
    {
        Seq sp(t[4]);
        if (!sp.ok() || sp.size() != 4) return false;
        Seq nw(sp[0]), sq(sp[1]);
        if (!nw.ok() || !sq.ok()) return false;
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
        if (!as_bool(sp[2], &sd.spawner.head_starts_next_tick) || !as_i64(sp[3], &sd.spawner.spawn_counter)) return false;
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
    return true;
}

static PyObject* side_to(const Side& sd) {
    PyObject* nw = PyList_New((Py_ssize_t)sd.spawner.natural_waves.size());
    for (size_t i = 0; i < sd.spawner.natural_waves.size(); i++) PyList_SET_ITEM(nw, i, wave_to(sd.spawner.natural_waves[i]));
    PyObject* sq = PyList_New((Py_ssize_t)sd.spawner.send_queue.size());
    for (size_t i = 0; i < sd.spawner.send_queue.size(); i++) PyList_SET_ITEM(sq, i, wave_to(sd.spawner.send_queue[i]));
    PyObject* sp = Py_BuildValue("(NNOL)", nw, sq, sd.spawner.head_starts_next_tick ? Py_True : Py_False,
                                 sd.spawner.spawn_counter);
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
    return Py_BuildValue("(LOONNNNNOO)", sd.index, pystr(sd.map_name), pystr(sd.map_side), bloons_to(sd.bloons), sp, mods,
                         rnd, stats_to(sd.stats), sd.target_exclude, sd.damage_exclude);
}

static bool player_from(const Data& d, PyObject* o, Player& p) {
    Seq t(o);
    if (!t.ok() || t.size() != 17) { PyErr_SetString(PyExc_ValueError, "player tuple"); return false; }
    if (!as_i64(t[0], &p.index)) return false;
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
    return Py_BuildValue("(LOddLdddNdLONNNdN)", p.index, p.loadout, p.cash, p.income, p.lives, p.income_timer,
                         p.income_multiplier, p.game_time, pw, p.global_power_lock, p.send_unlock_reducers,
                         p.game_over ? Py_True : Py_False, opt_float_py(p.has_sync_cash, p.synced_cash),
                         opt_float_py(p.has_sync_income, p.synced_income), stats_to(p.stats), p.net_tick_timer,
                         opt_int_py(p.has_sync_lives, p.synced_lives));
}

static bool pending_from(PyObject* o, PendingAction* a) {
    Seq t(o);
    if (!t.ok() || t.size() != 9) { PyErr_SetString(PyExc_ValueError, "pending tuple"); return false; }
    a->obj = t[0];
    Py_INCREF(a->obj);
    i64 kind;
    if (!as_i64(t[1], &a->tick) || !as_i64(t[2], &a->player) || !as_i64(t[3], &a->seq) || !as_i64(t[4], &kind)) return false;
    a->kind = (int)kind;
    a->bloonset = t[5] == Py_None ? -1 : intern(t[5]);
    if (!as_bool(t[6], &a->camo) || !as_bool(t[7], &a->regrow)) return false;
    a->power = t[8] == Py_None ? -1 : intern(t[8]);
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
        if (!cf.ok() || cf.size() != 4) return false;
        if (!opt_i64(cf[0], &s->has_max_round, &s->max_round) || !opt_i64(cf[1], &s->has_max_ticks, &s->max_ticks) ||
            !as_f64(cf[2], &s->network_latency) || !as_i64(cf[3], &s->host_slot))
            return false;
    }
    (void)t[14];
    return true;
}

PyObject* state_to_pack(const State& s) {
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
    PyObject* sides = Py_BuildValue("(NN)", side_to(s.sides[0]), side_to(s.sides[1]));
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
