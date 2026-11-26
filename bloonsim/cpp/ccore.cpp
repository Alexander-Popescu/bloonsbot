// bloonsim C++ hot loops (CPython extension "bloonsim._ccore").
//
// Every function here is a bit-exact port of a Python reference in bloonsim/engine (named in its comment). The
// Python code stays the reference; bloonsim/core.py selects the implementation (MatchConfig.core / BLOONSIM_CORE).
//
// Exactness rules (see docs/simulator/PERFORMANCE.md):
//  * float32 arithmetic in the same operation order as the numpy/f32 reference, one rounding per operation.
//    Built with -ffp-contract=off and without fast-math, so a*b+c is never fused into an FMA.
//  * Ordering follows numpy: lexsort keys, NaN sorts last, stable ties by index.
//  * No state lives here: inputs are the numpy columns of the Python BloonTable, outputs are new numpy arrays.

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#define NPY_NO_DEPRECATED_API NPY_2_0_API_VERSION
#include <numpy/arrayobject.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <utility>
#include <vector>

namespace {

using i64 = long long;
using u8 = unsigned char;

// ------------------------------------------------------------------------------------------------------------
// numpy helpers
// ------------------------------------------------------------------------------------------------------------

enum Kind { K_F32, K_I64, K_BOOL };

bool arr_ok(PyObject* o, Kind k, npy_intp need, const char* what) {
    if (!PyArray_Check(o)) {
        PyErr_Format(PyExc_TypeError, "%s: expected a numpy array", what);
        return false;
    }
    PyArrayObject* a = reinterpret_cast<PyArrayObject*>(o);
    PyArray_Descr* d = PyArray_DESCR(a);
    char kind = d->kind;
    npy_intp item = PyArray_ITEMSIZE(a);
    bool ok = (k == K_F32 && kind == 'f' && item == 4) || (k == K_I64 && kind == 'i' && item == 8) ||
              (k == K_BOOL && kind == 'b' && item == 1);
    if (!ok || PyArray_NDIM(a) != 1 || !PyArray_IS_C_CONTIGUOUS(a) || !PyArray_ISNOTSWAPPED(a)) {
        PyErr_Format(PyExc_TypeError, "%s: wrong dtype/shape/layout", what);
        return false;
    }
    if (PyArray_DIM(a, 0) < need) {
        PyErr_Format(PyExc_ValueError, "%s: length %zd < %zd", what, (Py_ssize_t)PyArray_DIM(a, 0), (Py_ssize_t)need);
        return false;
    }
    return true;
}

template <class T>
T* arr_data(PyObject* o) {
    return reinterpret_cast<T*>(PyArray_DATA(reinterpret_cast<PyArrayObject*>(o)));
}

npy_intp arr_len(PyObject* o) { return PyArray_DIM(reinterpret_cast<PyArrayObject*>(o), 0); }

// Column of a Python object (BloonTable attribute). The object keeps the array alive while we run (no Python code
// runs between this lookup and the use of the pointer).
template <class T>
bool column(PyObject* obj, PyObject* name, Kind k, npy_intp need, T** out) {
    PyObject* o = PyObject_GetAttr(obj, name);
    if (!o) return false;
    bool ok = arr_ok(o, k, need, PyUnicode_AsUTF8(name));
    if (ok) *out = arr_data<T>(o);
    Py_DECREF(o);
    return ok;
}

PyObject* new_arr(Kind k, npy_intp n) {
    int t = k == K_F32 ? NPY_FLOAT32 : (k == K_I64 ? NPY_INT64 : NPY_BOOL);
    return PyArray_SimpleNew(1, &n, t);
}

// float32 helpers with numpy semantics
inline bool lt_nan_last(float a, float b) {  // numpy sort order: NaN is the largest
    if (std::isnan(a)) return false;
    if (std::isnan(b)) return true;
    return a < b;
}
inline bool eq_nan(float a, float b) { return a == b || (std::isnan(a) && std::isnan(b)); }
inline float np_max(float a, float b) {  // np.maximum (NaN propagates)
    if (std::isnan(a) || std::isnan(b)) return std::numeric_limits<float>::quiet_NaN();
    return a >= b ? a : b;
}
inline float np_min(float a, float b) {
    if (std::isnan(a) || std::isnan(b)) return std::numeric_limits<float>::quiet_NaN();
    return a <= b ? a : b;
}
inline float np_clip01(float t) {  // np.clip(t, 0, 1) for float32 (NaN propagates)
    if (std::isnan(t)) return t;
    return t < 0.0f ? 0.0f : (t > 1.0f ? 1.0f : t);
}
inline i64 py_index(i64 i, i64 n) {  // numpy fancy-index semantics (negative wraps); -1 = out of range
    if (i < 0) i += n;
    return (i < 0 || i >= n) ? -1 : i;
}

// interned attribute names
PyObject *S_id, *S_alive, *S_popped, *S_type_idx, *S_spawned_type_idx, *S_route, *S_distance, *S_x, *S_y, *S_camo,
    *S_regrow, *S_regrow_timer, *S_underground;

bool intern_all() {
#define I(v, s) if (!(v = PyUnicode_InternFromString(s))) return false;
    I(S_id, "id") I(S_alive, "alive") I(S_popped, "popped") I(S_type_idx, "type_idx")
    I(S_spawned_type_idx, "spawned_type_idx") I(S_route, "route") I(S_distance, "distance") I(S_x, "x") I(S_y, "y")
    I(S_camo, "camo") I(S_regrow, "regrow") I(S_regrow_timer, "regrow_timer") I(S_underground, "underground")
#undef I
    return true;
}

// Sorted (key, value) view of a {int: int} dict (engine_flags) or {int: {bit: ...}} dict (statuses: OR of bits).
struct IdMap {
    std::vector<std::pair<i64, i64>> kv;
    bool load_flags(PyObject* d) {
        kv.clear();
        if (d == nullptr || d == Py_None) return true;
        if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "expected a dict"); return false; }
        Py_ssize_t pos = 0;
        PyObject *k, *v;
        kv.reserve(PyDict_GET_SIZE(d));
        while (PyDict_Next(d, &pos, &k, &v)) {
            i64 kk = PyLong_AsLongLong(k);
            i64 vv = PyLong_AsLongLong(v);
            if (PyErr_Occurred()) return false;
            kv.emplace_back(kk, vv);
        }
        std::sort(kv.begin(), kv.end());
        return true;
    }
    bool load_status_bits(PyObject* d) {
        kv.clear();
        if (d == nullptr || d == Py_None) return true;
        if (!PyDict_Check(d)) { PyErr_SetString(PyExc_TypeError, "expected a dict"); return false; }
        Py_ssize_t pos = 0;
        PyObject *k, *v;
        while (PyDict_Next(d, &pos, &k, &v)) {
            i64 kk = PyLong_AsLongLong(k);
            if (PyErr_Occurred()) return false;
            i64 bits = 0;
            if (PyDict_Check(v)) {
                Py_ssize_t p2 = 0;
                PyObject *k2, *v2;
                while (PyDict_Next(v, &p2, &k2, &v2)) {
                    unsigned long long b = PyLong_AsUnsignedLongLong(k2);
                    if (PyErr_Occurred()) return false;
                    bits |= (i64)b;
                }
            } else if (PyObject_IsTrue(v)) {
                PyErr_SetString(PyExc_TypeError, "statuses: expected dict values");
                return false;
            }
            kv.emplace_back(kk, bits);
        }
        std::sort(kv.begin(), kv.end());
        return true;
    }
    i64 get(i64 key) const {
        if (kv.empty()) return 0;
        auto it = std::lower_bound(kv.begin(), kv.end(), std::make_pair(key, std::numeric_limits<i64>::min()));
        return (it != kv.end() && it->first == key) ? it->second : 0;
    }
};

// ------------------------------------------------------------------------------------------------------------
// Routes (engine.paths.RuntimeRoute), packed once per routes dict
// ------------------------------------------------------------------------------------------------------------

struct Route {
    std::vector<float> xs, ys, cum;            // xs/ys: world points (RuntimeRoute.c_arrays)
    std::vector<std::pair<float, float>> ug;  // [lo, hi), or (lo, hi] when ug_left_open
    bool ug_left_open = false;                 // RuntimeRoute.underground_left_open ("node_only" span)
    float ox = 0.0f, oy = 0.0f;                // field origin: positions are world - origin (side-local)
};
struct RoutePack {
    std::vector<i64> node_to_route;  // node index -> route index (-1 = none)
    std::vector<Route> routes;
};

void routepack_free(PyObject* cap) {
    delete reinterpret_cast<RoutePack*>(PyCapsule_GetPointer(cap, "bloonsim.RoutePack"));
}

// make_routes(nodes: list[int], xs: list[f32 arr], ys: list[f32 arr], cum: list[f32 arr], ug: list[list[(lo, hi)]],
//             left_open: list[bool], origins: list[(ox, oy)] = none)
PyObject* make_routes(PyObject*, PyObject* args) {
    PyObject *nodes, *xs, *ys, *cum, *ug, *lopen, *origins = nullptr;
    if (!PyArg_ParseTuple(args, "O!O!O!O!O!O!|O!", &PyList_Type, &nodes, &PyList_Type, &xs, &PyList_Type, &ys,
                          &PyList_Type, &cum, &PyList_Type, &ug, &PyList_Type, &lopen, &PyList_Type, &origins))
        return nullptr;
    Py_ssize_t n = PyList_GET_SIZE(nodes);
    if (PyList_GET_SIZE(xs) != n || PyList_GET_SIZE(ys) != n || PyList_GET_SIZE(cum) != n ||
        PyList_GET_SIZE(ug) != n || PyList_GET_SIZE(lopen) != n) {
        PyErr_SetString(PyExc_ValueError, "make_routes: list lengths differ");
        return nullptr;
    }
    auto* rp = new RoutePack();
    i64 maxnode = -1;
    for (Py_ssize_t i = 0; i < n; i++) maxnode = std::max(maxnode, (i64)PyLong_AsLongLong(PyList_GET_ITEM(nodes, i)));
    if (PyErr_Occurred()) { delete rp; return nullptr; }
    rp->node_to_route.assign(maxnode + 1, -1);
    rp->routes.resize(n);
    for (Py_ssize_t i = 0; i < n; i++) {
        i64 node = PyLong_AsLongLong(PyList_GET_ITEM(nodes, i));
        if (node < 0) { delete rp; PyErr_SetString(PyExc_ValueError, "negative node"); return nullptr; }
        rp->node_to_route[node] = i;
        Route& r = rp->routes[i];
        PyObject* ax = PyList_GET_ITEM(xs, i);
        PyObject* ay = PyList_GET_ITEM(ys, i);
        PyObject* ac = PyList_GET_ITEM(cum, i);
        if (!arr_ok(ax, K_F32, 0, "xs") || !arr_ok(ay, K_F32, 0, "ys") || !arr_ok(ac, K_F32, 0, "cum")) {
            delete rp;
            return nullptr;
        }
        npy_intp m = arr_len(ac);
        if (arr_len(ax) != m || arr_len(ay) != m) { delete rp; PyErr_SetString(PyExc_ValueError, "len"); return nullptr; }
        r.xs.assign(arr_data<float>(ax), arr_data<float>(ax) + m);
        r.ys.assign(arr_data<float>(ay), arr_data<float>(ay) + m);
        r.cum.assign(arr_data<float>(ac), arr_data<float>(ac) + m);
        PyObject* u = PyList_GET_ITEM(ug, i);
        PyObject* seq = PySequence_Fast(u, "ug intervals");
        if (!seq) { delete rp; return nullptr; }
        for (Py_ssize_t j = 0; j < PySequence_Fast_GET_SIZE(seq); j++) {
            double lo, hi;
            if (!PyArg_ParseTuple(PySequence_Fast_GET_ITEM(seq, j), "dd", &lo, &hi)) { Py_DECREF(seq); delete rp; return nullptr; }
            r.ug.emplace_back((float)lo, (float)hi);  // np.float32(lo) / np.float32(hi)
        }
        Py_DECREF(seq);
        int lo_open = PyObject_IsTrue(PyList_GET_ITEM(lopen, i));
        if (lo_open < 0) { delete rp; return nullptr; }
        r.ug_left_open = lo_open != 0;
        if (origins && i < PyList_GET_SIZE(origins)) {
            double ox, oy;
            if (!PyArg_ParseTuple(PyList_GET_ITEM(origins, i), "dd", &ox, &oy)) { delete rp; return nullptr; }
            r.ox = (float)ox;
            r.oy = (float)oy;
        }
    }
    return PyCapsule_New(rp, "bloonsim.RoutePack", routepack_free);
}

// RuntimeRoute.positions_at for one distance (vectorized numpy semantics, float32)
inline void position_at(const Route& r, float d, float* ox, float* oy) {
    size_t n = r.cum.size();
    if (n == 0) { *ox = 0.0f; *oy = 0.0f; return; }
    if (n == 1) { *ox = r.xs[0] - r.ox; *oy = r.ys[0] - r.oy; return; }
    float dc = np_min(np_max(d, 0.0f), r.cum[n - 1]);
    // searchsorted(cum, dc, 'right') - 1   (NaN sorts last -> n)
    i64 k;
    if (std::isnan(dc)) {
        k = (i64)n - 1;
    } else {
        k = (i64)(std::upper_bound(r.cum.begin(), r.cum.end(), dc, [](float v, float e) { return lt_nan_last(v, e); }) -
                  r.cum.begin()) - 1;
    }
    if (k < 0) k = 0;
    if (k > (i64)n - 2) k = (i64)n - 2;
    float c0 = r.cum[k];
    float seg = r.cum[k + 1] - c0;
    float t = (seg > 0.0f) ? (dc - c0) / seg : 0.0f;
    float x0 = r.xs[k], y0 = r.ys[k], x1 = r.xs[k + 1], y1 = r.ys[k + 1];
    float dxs = x1 - x0;
    float dys = y1 - y0;
    float px = dxs * t;
    float py = dys * t;
    float wx = x0 + px;  // world (the game's own arithmetic)
    float wy = y0 + py;
    *ox = wx - r.ox;  // exact: world -> side-local
    *oy = wy - r.oy;
}

// RuntimeRoute.underground_mask for one distance: (lo, hi] when left-open (the confirmed "node_only" span), else
// [lo, hi)
inline bool in_underground(const Route& r, float d) {
    bool out = false;
    if (r.ug_left_open) {
        for (auto& iv : r.ug) out = out || (d > iv.first && d <= iv.second);
    } else {
        for (auto& iv : r.ug) out = out || (d >= iv.first && d < iv.second);
    }
    return out;
}

// route_point(pack, node, d) -> (x, y, underground): RuntimeRoute.position_at + underground_mask for one distance
PyObject* route_point(PyObject*, PyObject* args) {
    PyObject* cap;
    long long node;
    float d;
    if (!PyArg_ParseTuple(args, "OLf", &cap, &node, &d)) return nullptr;
    auto* rp = reinterpret_cast<RoutePack*>(PyCapsule_GetPointer(cap, "bloonsim.RoutePack"));
    if (!rp) return nullptr;
    i64 ri = (node >= 0 && node < (i64)rp->node_to_route.size()) ? rp->node_to_route[node] : -1;
    if (ri < 0) { PyErr_Format(PyExc_KeyError, "route %lld", node); return nullptr; }
    const Route& r = rp->routes[ri];
    float x, y;
    position_at(r, d, &x, &y);
    return Py_BuildValue("(ddO)", (double)x, (double)y, in_underground(r, d) ? Py_True : Py_False);
}

// ------------------------------------------------------------------------------------------------------------
// BLOONS phase (engine.bloons.process_bloons, vectorized part)
// ------------------------------------------------------------------------------------------------------------

// bloons_leak(bt, n0, lut) -> bool[n0]:  alive & (distance >= lut[route])
PyObject* bloons_leak(PyObject*, PyObject* args) {
    PyObject *bt, *lut;
    Py_ssize_t n0;
    if (!PyArg_ParseTuple(args, "OnO", &bt, &n0, &lut)) return nullptr;
    u8 *alive;
    i64* route;
    float* dist;
    if (!column(bt, S_alive, K_BOOL, n0, &alive) || !column(bt, S_route, K_I64, n0, &route) ||
        !column(bt, S_distance, K_F32, n0, &dist) || !arr_ok(lut, K_F32, 0, "lut"))
        return nullptr;
    const float* L = arr_data<float>(lut);
    i64 nl = arr_len(lut);
    PyObject* out = new_arr(K_BOOL, n0);
    if (!out) return nullptr;
    u8* o = arr_data<u8>(out);
    for (Py_ssize_t i = 0; i < n0; i++) {
        i64 j = py_index(route[i], nl);
        if (j < 0) { Py_DECREF(out); PyErr_SetString(PyExc_IndexError, "route out of lut range"); return nullptr; }
        o[i] = alive[i] && (dist[i] >= L[j]);
    }
    return out;
}

// bloons_move(bt, n0, leak, routes, speed_tab, zomg_idx, zomg_frac, late, dt, ov_rows, ov_factor, ov_stop, ov_rate,
//             ov_has_s, ov_s, can_ug, regrow_needs_change, regrow_interval) -> (todo int64[], due bool[n0])
// Per status row j: factor/stop/regrow rate from the Python status seam; ov_has_s[j] replaces base*factor by ov_s[j]
// (a speed computed in Python, e.g. the per-status float32 chain StatusTick.scale_speed).
PyObject* bloons_move(PyObject*, PyObject* args) {
    PyObject *bt, *leak, *routes_cap, *speed_tab, *ov_rows, *ov_factor, *ov_stop, *ov_rate, *ov_has_s, *ov_s, *can_ug;
    Py_ssize_t n0;
    long long zomg_idx;
    float zomg_frac, late, dt, regrow_interval;
    int regrow_needs_change;
    if (!PyArg_ParseTuple(args, "OnOOOLfffOOOOOOOpf", &bt, &n0, &leak, &routes_cap, &speed_tab, &zomg_idx,
                          &zomg_frac, &late, &dt, &ov_rows, &ov_factor, &ov_stop, &ov_rate, &ov_has_s, &ov_s, &can_ug,
                          &regrow_needs_change, &regrow_interval))
        return nullptr;
    auto* rp = reinterpret_cast<RoutePack*>(PyCapsule_GetPointer(routes_cap, "bloonsim.RoutePack"));
    if (!rp) return nullptr;
    u8 *alive, *popped, *regrow, *ug, *lk;
    i64 *type_idx, *spawned, *route;
    float *dist, *x, *y, *rtimer;
    if (!column(bt, S_alive, K_BOOL, n0, &alive) || !column(bt, S_popped, K_BOOL, n0, &popped) ||
        !column(bt, S_regrow, K_BOOL, n0, &regrow) || !column(bt, S_underground, K_BOOL, n0, &ug) ||
        !column(bt, S_type_idx, K_I64, n0, &type_idx) || !column(bt, S_spawned_type_idx, K_I64, n0, &spawned) ||
        !column(bt, S_route, K_I64, n0, &route) || !column(bt, S_distance, K_F32, n0, &dist) ||
        !column(bt, S_x, K_F32, n0, &x) || !column(bt, S_y, K_F32, n0, &y) ||
        !column(bt, S_regrow_timer, K_F32, n0, &rtimer) || !arr_ok(leak, K_BOOL, n0, "leak") ||
        !arr_ok(speed_tab, K_F32, 0, "speed_tab") || !arr_ok(can_ug, K_BOOL, 0, "can_ug") ||
        !arr_ok(ov_rows, K_I64, 0, "ov_rows"))
        return nullptr;
    lk = arr_data<u8>(leak);
    npy_intp nov = arr_len(ov_rows);
    if (!arr_ok(ov_factor, K_F32, nov, "ov_factor") || !arr_ok(ov_stop, K_BOOL, nov, "ov_stop") ||
        !arr_ok(ov_rate, K_F32, nov, "ov_rate") || !arr_ok(ov_has_s, K_BOOL, nov, "ov_has_s") ||
        !arr_ok(ov_s, K_F32, nov, "ov_s"))
        return nullptr;
    const float* stab = arr_data<float>(speed_tab);
    i64 nst = arr_len(speed_tab);
    const u8* cug = arr_data<u8>(can_ug);
    i64 ncug = arr_len(can_ug);

    std::vector<float> factor(n0, 1.0f), rate(n0, 1.0f), s_over(n0, 0.0f);
    std::vector<u8> stop(n0, 0), has_s(n0, 0);
    const i64* orows = arr_data<i64>(ov_rows);
    for (npy_intp j = 0; j < nov; j++) {
        i64 i = py_index(orows[j], n0);
        if (i < 0) { PyErr_SetString(PyExc_IndexError, "ov row"); return nullptr; }
        factor[i] = arr_data<float>(ov_factor)[j];
        stop[i] = arr_data<u8>(ov_stop)[j];
        rate[i] = arr_data<float>(ov_rate)[j];
        has_s[i] = arr_data<u8>(ov_has_s)[j];
        s_over[i] = arr_data<float>(ov_s)[j];
    }
    bool any_regrow = false;
    for (Py_ssize_t i = 0; i < n0; i++) any_regrow = any_regrow || regrow[i];

    PyObject* due_arr = new_arr(K_BOOL, n0);
    if (!due_arr) return nullptr;
    u8* due = arr_data<u8>(due_arr);
    std::memset(due, 0, n0);
    std::vector<i64> todo;
    for (Py_ssize_t i = 0; i < n0; i++) {
        bool active = alive[i] && !lk[i];
        i64 ti = py_index(type_idx[i], nst);
        if (ti < 0) { Py_DECREF(due_arr); PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
        float base = stab[ti];
        float s = has_s[i] ? s_over[i] : base * factor[i];
        if (zomg_idx >= 0 && type_idx[i] == zomg_idx) s = np_max(s, base * zomg_frac);
        float ls = late * s;
        float step = ls * dt;
        if (active && !stop[i]) {
            dist[i] = dist[i] + step;
            i64 node = route[i];
            i64 ri = (node >= 0 && node < (i64)rp->node_to_route.size()) ? rp->node_to_route[node] : -1;
            if (ri < 0) { Py_DECREF(due_arr); PyErr_Format(PyExc_KeyError, "route %lld", node); return nullptr; }
            const Route& r = rp->routes[ri];
            position_at(r, dist[i], &x[i], &y[i]);
            if (!r.ug.empty()) {
                i64 ci = py_index(type_idx[i], ncug);
                if (ci < 0) { Py_DECREF(due_arr); PyErr_SetString(PyExc_IndexError, "can_ug"); return nullptr; }
                ug[i] = in_underground(r, dist[i]) && cug[ci];
            } else {
                ug[i] = 0;
            }
        }
        if (any_regrow && active && regrow[i] && (!regrow_needs_change || type_idx[i] != spawned[i])) {
            float inc = rate[i] * dt;
            rtimer[i] = rtimer[i] + inc;
            if (rtimer[i] >= regrow_interval) {
                rtimer[i] = rtimer[i] - regrow_interval;
                due[i] = 1;
            }
        }
        if (lk[i] || (active && popped[i]) || due[i]) todo.push_back(i);
    }
    PyObject* todo_arr = new_arr(K_I64, (npy_intp)todo.size());
    if (!todo_arr) { Py_DECREF(due_arr); return nullptr; }
    if (!todo.empty()) std::memcpy(arr_data<i64>(todo_arr), todo.data(), todo.size() * sizeof(i64));
    return Py_BuildValue("(NN)", todo_arr, due_arr);
}

// ------------------------------------------------------------------------------------------------------------
// Grid (engine.targeting.build_grid)
// ------------------------------------------------------------------------------------------------------------

inline i64 clip_i(i64 v, i64 lo, i64 hi) { return v < lo ? lo : (v > hi ? hi : v); }

// float32 -> int64 the way numpy's astype(int64) does it on this machine (C cast; arm64 fcvtzs saturates, NaN -> 0)
inline i64 f2i(float f) {
    volatile float g = f;
    return (i64)g;
}

// build_grid(bt, n, radius_tab, rbe_tab, lens, cw, ch, cols, rows, x_major) -> (rows int64[n], keys int64[n])
PyObject* build_grid(PyObject*, PyObject* args) {
    PyObject *bt, *radius_tab, *rbe_tab, *lens;
    Py_ssize_t n;
    float cw, ch, gox = 0.0f, goy = 0.0f;  // field origin: cells are taken on world coordinates
    long long cols, nrows;
    int x_major;
    if (!PyArg_ParseTuple(args, "OnOOOffLLp|ff", &bt, &n, &radius_tab, &rbe_tab, &lens, &cw, &ch, &cols, &nrows,
                          &x_major, &gox, &goy))
        return nullptr;
    i64 *type_idx, *route;
    float *x, *y, *dist;
    if (!column(bt, S_type_idx, K_I64, n, &type_idx) || !column(bt, S_route, K_I64, n, &route) ||
        !column(bt, S_x, K_F32, n, &x) || !column(bt, S_y, K_F32, n, &y) ||
        !column(bt, S_distance, K_F32, n, &dist) || !arr_ok(radius_tab, K_F32, 0, "radius") ||
        !arr_ok(rbe_tab, K_I64, 0, "rbe") || !arr_ok(lens, K_F32, 1, "lens"))
        return nullptr;
    const float* rad = arr_data<float>(radius_tab);
    const i64* rbe = arr_data<i64>(rbe_tab);
    const float* L = arr_data<float>(lens);
    i64 nrad = arr_len(radius_tab), nrbe = arr_len(rbe_tab), nl = arr_len(lens);
    const i64 overflow_key = cols * nrows;
    // CBloonManager::RebuildGrid: overflow when Radius > min(cellW, cellH) (f32(min(doubles)) == min of the f32s)
    const float cmin = std::min(cw, ch);
    std::vector<i64> keys(n), rk(n), idx(n);
    std::vector<float> d2e(n);
    for (Py_ssize_t i = 0; i < n; i++) {
        i64 t1 = py_index(type_idx[i], nrad), t2 = py_index(type_idx[i], nrbe);
        if (t1 < 0 || t2 < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
        float wx = x[i] + gox, wy = y[i] + goy;
        float qx = wx / cw;
        float qy = wy / ch;
        i64 cx = clip_i(f2i(std::floor(qx)), 0, cols - 1);
        i64 cy = clip_i(f2i(std::floor(qy)), 0, nrows - 1);
        i64 k = x_major ? cx * nrows + cy : cy * cols + cx;
        if (rad[t1] > cmin) k = overflow_key;
        keys[i] = k;
        i64 r = clip_i(route[i], 0, nl - 1);
        d2e[i] = L[r] - dist[i];
        rk[i] = -rbe[t2];
        idx[i] = i;
    }
    // np.lexsort((rows, -rbe, d2e, keys)): keys, then d2e (NaN last), then -rbe, then row
    std::sort(idx.begin(), idx.end(), [&](i64 a, i64 b) {
        if (keys[a] != keys[b]) return keys[a] < keys[b];
        if (!eq_nan(d2e[a], d2e[b])) return lt_nan_last(d2e[a], d2e[b]);
        if (rk[a] != rk[b]) return rk[a] < rk[b];
        return a < b;
    });
    PyObject* orows = new_arr(K_I64, n);
    PyObject* okeys = new_arr(K_I64, n);
    if (!orows || !okeys) { Py_XDECREF(orows); Py_XDECREF(okeys); return nullptr; }
    i64* pr = arr_data<i64>(orows);
    i64* pk = arr_data<i64>(okeys);
    for (Py_ssize_t j = 0; j < n; j++) {
        pr[j] = idx[j];
        pk[j] = keys[idx[j]];
    }
    return Py_BuildValue("(NN)", orows, okeys);
}

// ------------------------------------------------------------------------------------------------------------
// Targeting (engine.targeting: rows_in_range + apply_filter + find_target)
// ------------------------------------------------------------------------------------------------------------

constexpr i64 BF_LOCKED = 0x1, BF_INACTIVE = 0x2;

struct Filter {  // compiled TargetingFilter (engine.targeting.compile_filter)
    bool active = false;
    bool has_inc_type = false, has_exc_type = false, has_inc_st = false, has_exc_st = false;
    std::vector<u8> inc_type, exc_type;  // per type_idx
    i64 inc_bits = 0, exc_bits = 0;
    bool inc_camo = false, inc_regen = false, exc_camo = false, exc_regen = false;
    bool needs_status() const { return (has_inc_st && inc_bits) || (has_exc_st && exc_bits); }
};

bool parse_types(PyObject* o, std::vector<u8>* out) {
    if (!arr_ok(o, K_BOOL, 0, "filter types")) return false;
    out->assign(arr_data<u8>(o), arr_data<u8>(o) + arr_len(o));
    return true;
}

// flt = None or (inc_types|None, inc_status|None, exc_types|None, exc_status|None)
//   *_types: bool[n_types]; *_status: (camo: bool, regen: bool, bits: int)
bool parse_filter(PyObject* flt, Filter* f) {
    if (flt == Py_None) return true;
    PyObject *it, *is, *et, *es;
    if (!PyArg_ParseTuple(flt, "OOOO", &it, &is, &et, &es)) return false;
    f->active = true;
    if (it != Py_None) { f->has_inc_type = true; if (!parse_types(it, &f->inc_type)) return false; }
    if (et != Py_None) { f->has_exc_type = true; if (!parse_types(et, &f->exc_type)) return false; }
    if (is != Py_None) {
        int c, r;
        unsigned long long b;
        if (!PyArg_ParseTuple(is, "ppK", &c, &r, &b)) return false;
        f->has_inc_st = true; f->inc_camo = c; f->inc_regen = r; f->inc_bits = (i64)b;
    }
    if (es != Py_None) {
        int c, r;
        unsigned long long b;
        if (!PyArg_ParseTuple(es, "ppK", &c, &r, &b)) return false;
        f->has_exc_st = true; f->exc_camo = c; f->exc_regen = r; f->exc_bits = (i64)b;
    }
    return true;
}

enum Mode { M_FIRST = 0, M_LAST = 1, M_CLOSE = 2, M_STRONG = 3, M_ROWS = 4 };

// target_scan(bt, grid_rows, hit_addon, rbe_tab, lens, x, y, r, camo_ok, ug_ok, engine_flags, statuses, flt, mode)
//   mode 0..3 -> bloon id (int) or None; mode 4 -> int64 rows (rows_in_range + filter, scan order)
PyObject* target_scan(PyObject*, PyObject* args) {
    PyObject *bt, *grows, *hit_addon, *rbe_tab, *lens, *eflags, *statuses, *flt;
    PyObject *gkeys = Py_None, *win = Py_None;  // [fix-weapons2] engine.targeting.scan_distance_grid (First / Last)
    double xd, yd, rd;
    int camo_ok, ug_ok, mode, x_major = 1;
    long long gcols = 24, grows_n = 16;
    if (!PyArg_ParseTuple(args, "OOOOOdddppOOOi|OOpLL", &bt, &grows, &hit_addon, &rbe_tab, &lens, &xd, &yd, &rd,
                          &camo_ok, &ug_ok, &eflags, &statuses, &flt, &mode, &gkeys, &win, &x_major, &gcols, &grows_n))
        return nullptr;
    if (!arr_ok(grows, K_I64, 0, "grid rows")) return nullptr;
    npy_intp ng = arr_len(grows);
    const i64* gr = arr_data<i64>(grows);
    i64 nmax = 0;
    for (npy_intp j = 0; j < ng; j++) nmax = std::max(nmax, gr[j] + 1);
    i64 *bid, *type_idx, *route;
    u8 *alive, *popped, *camo, *ug, *regrow;
    float *x, *y, *dist;
    if (!column(bt, S_id, K_I64, nmax, &bid) || !column(bt, S_type_idx, K_I64, nmax, &type_idx) ||
        !column(bt, S_alive, K_BOOL, nmax, &alive) || !column(bt, S_popped, K_BOOL, nmax, &popped) ||
        !column(bt, S_camo, K_BOOL, nmax, &camo) || !column(bt, S_underground, K_BOOL, nmax, &ug) ||
        !column(bt, S_x, K_F32, nmax, &x) || !column(bt, S_y, K_F32, nmax, &y))
        return nullptr;
    Filter f;
    if (!parse_filter(flt, &f)) return nullptr;
    bool need_d2e = mode == M_FIRST || mode == M_LAST || mode == M_STRONG;
    if (need_d2e || f.active) {
        if (!column(bt, S_route, K_I64, nmax, &route) || !column(bt, S_distance, K_F32, nmax, &dist) ||
            !column(bt, S_regrow, K_BOOL, nmax, &regrow))
            return nullptr;
    }
    if (!arr_ok(hit_addon, K_F32, 0, "hit_addon") || !arr_ok(rbe_tab, K_I64, 0, "rbe") || !arr_ok(lens, K_F32, 1, "lens"))
        return nullptr;
    const float* ha = arr_data<float>(hit_addon);
    const i64* rbe = arr_data<i64>(rbe_tab);
    const float* L = arr_data<float>(lens);
    i64 nha = arr_len(hit_addon), nrbe = arr_len(rbe_tab), nl = arr_len(lens);

    IdMap ef, st;
    bool have_ef = eflags != Py_None && PyDict_Check(eflags) && PyDict_GET_SIZE(eflags) > 0;
    if (have_ef && !ef.load_flags(eflags)) return nullptr;
    if (f.active && f.needs_status() && statuses != Py_None && PyDict_GET_SIZE(statuses) > 0) {
        if (!st.load_status_bits(statuses)) return nullptr;
    }

    const float fx = (float)xd, fy = (float)yd;
    const bool no_range = std::isinf(rd);
    const float fr = (float)rd;

    std::vector<i64> rows;
    std::vector<float> d2s;
    rows.reserve(ng);
    d2s.reserve(ng);
    for (npy_intp j = 0; j < ng; j++) {
        i64 i = gr[j];
        if (!alive[i] || popped[i]) continue;
        if (!camo_ok && camo[i]) continue;
        if (!ug_ok && ug[i]) continue;
        if (have_ef && (ef.get(bid[i]) & (BF_LOCKED | BF_INACTIVE))) continue;
        float dx = x[i] - fx;
        float dy = y[i] - fy;
        float dxx = dx * dx;
        float dyy = dy * dy;
        float d2 = dxx + dyy;
        if (!no_range) {
            i64 t = py_index(type_idx[i], nha);
            if (t < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
            float rr = fr + ha[t];
            float rr2 = rr * rr;
            if (!(d2 <= rr2)) continue;
        }
        if (f.active) {
            i64 t = type_idx[i];
            auto type_in = [&](const std::vector<u8>& m) { return t >= 0 && t < (i64)m.size() && m[t]; };
            if (f.has_inc_type && !type_in(f.inc_type)) continue;
            i64 bits = (f.needs_status() ? st.get(bid[i]) : 0);
            if (f.has_inc_st) {
                bool any = (f.inc_camo && camo[i]) || (f.inc_regen && regrow[i]) || (bits & f.inc_bits);
                if (!any) continue;
            }
            if (f.has_exc_type && type_in(f.exc_type)) continue;
            if (f.has_exc_st) {
                bool any = (f.exc_camo && camo[i]) || (f.exc_regen && regrow[i]) || (bits & f.exc_bits);
                if (any) continue;
            }
        }
        rows.push_back(i);
        d2s.push_back(d2);
    }
    if (mode == M_ROWS) {
        PyObject* out = new_arr(K_I64, (npy_intp)rows.size());
        if (out && !rows.empty()) std::memcpy(arr_data<i64>(out), rows.data(), rows.size() * sizeof(i64));
        return out;
    }
    if (rows.empty()) Py_RETURN_NONE;
    if ((mode == M_FIRST || mode == M_LAST) && gkeys != Py_None) {
        // [fix-weapons2] CBloonManager::GetFirstBloon(pos, r) @0x10010781c / GetFirstBloon() @0x10010837a (win None) /
        // GetLastBloon(pos, r) @0x100107be2: cell lists in rebuild order, live BloonCompare_DistanceThenStrength
        // @0x100109397 before the eligibility tests (mirrors engine.targeting.scan_distance_grid)
        if (!arr_ok(gkeys, K_I64, 0, "grid keys") || arr_len(gkeys) != ng) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "grid keys");
            return nullptr;
        }
        const i64* gk = arr_data<i64>(gkeys);
        bool glob = win == Py_None;
        long long wx0 = 0, wx1 = 0, wy0 = 0, wy1 = 0;
        if (!glob && !PyArg_ParseTuple(win, "LLLL", &wx0, &wx1, &wy0, &wy1)) return nullptr;
        std::vector<u8> ok((size_t)nmax, 0);
        for (i64 i : rows) ok[(size_t)i] = 1;
        std::vector<float> dd((size_t)nmax, 0.0f);
        std::vector<i64> rb((size_t)nmax, 0);
        for (npy_intp j = 0; j < ng; j++) {
            i64 i = gr[j];
            dd[(size_t)i] = L[clip_i(route[i], 0, nl - 1)] - dist[i];
            i64 t = py_index(type_idx[i], nrbe);
            if (t < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
            rb[(size_t)i] = rbe[t];
        }
        auto beats = [&](i64 a, i64 c) -> bool {  // BloonCompare_DistanceThenStrength(a, c)
            float da = dd[(size_t)a], dc = dd[(size_t)c];
            if (da == dc) return rb[(size_t)a] > rb[(size_t)c];
            return dc > da;
        };
        const bool last = mode == M_LAST;
        const i64 ovk = gcols * grows_n;
        npy_intp ncell = std::lower_bound(gk, gk + ng, ovk) - gk;
        i64 best = -1;
        npy_intp lo = 0;
        while (lo < ncell) {
            npy_intp hi = lo;
            while (hi < ncell && gk[hi] == gk[lo]) hi++;
            bool in = true;
            if (!glob) {
                i64 k = gk[lo];
                i64 cx = x_major ? k / grows_n : k % gcols, cy = x_major ? k % grows_n : k / gcols;
                in = cx >= wx0 && cx <= wx1 && cy >= wy0 && cy <= wy1;
            }
            if (in) {
                for (npy_intp s = 0; s < hi - lo; s++) {
                    i64 j = gr[last ? hi - 1 - s : lo + s];
                    if (!alive[j]) continue;
                    if (best >= 0 && beats(j, best) == last) {
                        if (glob) continue;
                        break;
                    }
                    if (ok[(size_t)j]) { best = j; break; }
                }
            }
            lo = hi;
        }
        for (npy_intp s = 0; s < ng - ncell; s++) {
            i64 j = gr[last ? ng - 1 - s : ncell + s];
            if (!alive[j]) continue;
            if (best >= 0 && beats(j, best) == last) continue;
            if (ok[(size_t)j]) return PyLong_FromLongLong(bid[j]);
        }
        if (best < 0) Py_RETURN_NONE;
        return PyLong_FromLongLong(bid[best]);
    }
    if (mode == M_STRONG && gkeys != Py_None) {
        // CBloonManager::GetStrongestBloon(pos, r) @0x100107fbe (mirrors engine.targeting.scan_strength_window): the
        // RBE-sorted overflow list first (first passing node, no compare), then the window cells x outer, y inner: a
        // node beating the best by the live BloonCompare_StrengthThenDistance @0x100109525 and passing becomes the
        // best and ends the cell
        if (!arr_ok(gkeys, K_I64, 0, "grid keys") || arr_len(gkeys) != ng) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "grid keys");
            return nullptr;
        }
        const i64* gk = arr_data<i64>(gkeys);
        long long wx0 = 0, wx1 = 0, wy0 = 0, wy1 = 0;
        if (!PyArg_ParseTuple(win, "LLLL", &wx0, &wx1, &wy0, &wy1)) return nullptr;
        std::vector<u8> ok((size_t)nmax, 0);
        for (i64 i : rows) ok[(size_t)i] = 1;
        std::vector<float> dd((size_t)nmax, 0.0f);
        std::vector<i64> rb((size_t)nmax, 0);
        for (npy_intp j = 0; j < ng; j++) {
            i64 i = gr[j];
            dd[(size_t)i] = L[clip_i(route[i], 0, nl - 1)] - dist[i];
            i64 t = py_index(type_idx[i], nrbe);
            if (t < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
            rb[(size_t)i] = rbe[t];
        }
        auto beats = [&](i64 a, i64 c) -> bool {  // BloonCompare_StrengthThenDistance(a, c)
            if (rb[(size_t)a] == rb[(size_t)c]) return dd[(size_t)c] > dd[(size_t)a];
            return rb[(size_t)a] > rb[(size_t)c];
        };
        std::vector<i64> seq;
        auto strength = [&](npy_intp lo, npy_intp hi) {  // stable: First order within equal RBE
            seq.assign(gr + lo, gr + hi);
            std::stable_sort(seq.begin(), seq.end(), [&](i64 a, i64 c) { return rb[(size_t)a] > rb[(size_t)c]; });
        };
        const i64 ovk = gcols * grows_n;
        npy_intp ncell = std::lower_bound(gk, gk + ng, ovk) - gk;
        i64 best = -1;
        strength(ncell, ng);
        for (i64 j : seq)
            if (alive[j] && ok[(size_t)j]) { best = j; break; }
        for (long long cx = wx0; cx <= wx1; cx++)
            for (long long cy = wy0; cy <= wy1; cy++) {
                i64 k = x_major ? cx * grows_n + cy : cy * gcols + cx;
                npy_intp lo = std::lower_bound(gk, gk + ncell, k) - gk, hi = std::upper_bound(gk, gk + ncell, k) - gk;
                strength(lo, hi);
                for (i64 j : seq)
                    if (alive[j] && (best < 0 || beats(j, best)) && ok[(size_t)j]) { best = j; break; }
            }
        if (best < 0) Py_RETURN_NONE;
        return PyLong_FromLongLong(bid[best]);
    }
    size_t best = 0;
    if (mode == M_CLOSE) {
        // m = d2.min(); idx = flatnonzero(d2 == m)[-1]   (a NaN makes numpy raise: no match)
        for (float v : d2s)
            if (std::isnan(v)) { PyErr_SetString(PyExc_IndexError, "Close: NaN distance"); return nullptr; }
        float m = d2s[0];
        for (float v : d2s) m = std::min(m, v);
        for (size_t k = 0; k < d2s.size(); k++)
            if (d2s[k] == m) best = k;
    } else {
        std::vector<float> d2e(rows.size());
        std::vector<i64> rb(rows.size());
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            d2e[k] = L[clip_i(route[i], 0, nl - 1)] - dist[i];
            i64 t = py_index(type_idx[i], nrbe);
            if (t < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
            rb[k] = rbe[t];
        }
        // "is k better than best" with the lexsort keys of engine.targeting.find_target
        auto better = [&](size_t k, size_t b) -> bool {
            if (mode == M_FIRST) {  // (d2e asc, rbe desc, index)
                if (!eq_nan(d2e[k], d2e[b])) return lt_nan_last(d2e[k], d2e[b]);
                return rb[k] > rb[b];
            }
            if (mode == M_LAST) {  // (-d2e asc, rbe asc, index)
                float a = -d2e[k], c = -d2e[b];
                if (!eq_nan(a, c)) return lt_nan_last(a, c);
                return rb[k] < rb[b];
            }
            // M_STRONG: (-rbe asc, d2e asc, index)
            if (rb[k] != rb[b]) return rb[k] > rb[b];
            if (!eq_nan(d2e[k], d2e[b])) return lt_nan_last(d2e[k], d2e[b]);
            return false;
        };
        for (size_t k = 1; k < rows.size(); k++)
            if (better(k, best)) best = k;
    }
    return PyLong_FromLongLong(bid[rows[best]]);
}

// ------------------------------------------------------------------------------------------------------------
// Projectile collision prefilter (engine.projectiles._collide: collision_candidates + masks + circle, CircleToLine)
// ------------------------------------------------------------------------------------------------------------

inline npy_intp lower_bound_i(const i64* a, npy_intp n, i64 v) { return std::lower_bound(a, a + n, v) - a; }
inline npy_intp upper_bound_i(const i64* a, npy_intp n, i64 v) { return std::upper_bound(a, a + n, v) - a; }

// collide_rows(bt, grid_rows, grid_keys, radius_tab, px, py, prev_x, prev_y, pr, ug_ok, camo_ok, engine_flags,
//              cw, ch, cols, rows, x_major) -> int64 rows (hit candidates, scan order)
PyObject* collide_rows(PyObject*, PyObject* args) {
    PyObject *bt, *grows, *gkeys, *radius_tab, *eflags;
    double pxd, pyd, prevxd, prevyd, prd;
    int ug_ok, camo_ok, x_major;
    float cw, ch, gox = 0.0f, goy = 0.0f;
    long long cols, nrows;
    if (!PyArg_ParseTuple(args, "OOOOdddddppOffLLp|ff", &bt, &grows, &gkeys, &radius_tab, &pxd, &pyd, &prevxd, &prevyd,
                          &prd, &ug_ok, &camo_ok, &eflags, &cw, &ch, &cols, &nrows, &x_major, &gox, &goy))
        return nullptr;
    if (!arr_ok(grows, K_I64, 0, "grid rows") || !arr_ok(gkeys, K_I64, arr_len(grows), "grid keys") ||
        !arr_ok(radius_tab, K_F32, 0, "radius"))
        return nullptr;
    npy_intp ng = arr_len(grows);
    const i64* gr = arr_data<i64>(grows);
    const i64* gk = arr_data<i64>(gkeys);
    std::vector<i64> cand;
    if (ng == 0) return new_arr(K_I64, 0);
    // collision_candidates(radius=...)
    {
        float r = (float)prd, fx = (float)pxd + gox, fy = (float)pyd + goy;  // world position (cells)
        float a0 = fx - r, a1 = fx + r, b0 = fy - r, b1 = fy + r;
        float qa0 = a0 / cw, qa1 = a1 / cw, qb0 = b0 / ch, qb1 = b1 / ch;
        i64 x0 = std::min(std::max((i64)std::floor((double)qa0) - 1, (i64)0), cols - 1);
        i64 x1 = std::min(std::max((i64)std::floor((double)qa1) + 1, (i64)0), cols - 1);
        i64 y0 = std::min(std::max((i64)std::floor((double)qb0) - 1, (i64)0), nrows - 1);
        i64 y1 = std::min(std::max((i64)std::floor((double)qb1) + 1, (i64)0), nrows - 1);
        if (x_major) {
            for (i64 cx = x0; cx <= x1; cx++) {
                npy_intp lo = lower_bound_i(gk, ng, cx * nrows + y0);
                npy_intp hi = upper_bound_i(gk, ng, cx * nrows + y1);
                for (npy_intp j = lo; j < hi; j++) cand.push_back(gr[j]);
            }
        } else {
            for (i64 cy = y0; cy <= y1; cy++) {
                npy_intp lo = lower_bound_i(gk, ng, cy * cols + x0);
                npy_intp hi = upper_bound_i(gk, ng, cy * cols + x1);
                for (npy_intp j = lo; j < hi; j++) cand.push_back(gr[j]);
            }
        }
        npy_intp lo = lower_bound_i(gk, ng, cols * nrows);
        for (npy_intp j = lo; j < ng; j++) cand.push_back(gr[j]);
    }
    i64 nmax = 0;
    for (i64 i : cand) nmax = std::max(nmax, i + 1);
    i64 *bid, *type_idx;
    u8 *alive, *popped, *camo, *ug;
    float *x, *y;
    if (!column(bt, S_id, K_I64, nmax, &bid) || !column(bt, S_type_idx, K_I64, nmax, &type_idx) ||
        !column(bt, S_alive, K_BOOL, nmax, &alive) || !column(bt, S_popped, K_BOOL, nmax, &popped) ||
        !column(bt, S_camo, K_BOOL, nmax, &camo) || !column(bt, S_underground, K_BOOL, nmax, &ug) ||
        !column(bt, S_x, K_F32, nmax, &x) || !column(bt, S_y, K_F32, nmax, &y))
        return nullptr;
    const float* rad = arr_data<float>(radius_tab);
    i64 nrad = arr_len(radius_tab);
    IdMap ef;
    bool have_ef = eflags != Py_None && PyDict_Check(eflags) && PyDict_GET_SIZE(eflags) > 0;
    if (have_ef && !ef.load_flags(eflags)) return nullptr;
    std::vector<i64> rows;
    rows.reserve(cand.size());
    for (i64 i : cand) {
        if (!alive[i] || popped[i]) continue;
        if (!ug_ok && ug[i]) continue;
        if (!camo_ok && camo[i]) continue;
        if (have_ef && (ef.get(bid[i]) & (BF_LOCKED | BF_INACTIVE))) continue;
        rows.push_back(i);
    }
    std::vector<i64> out;
    if (!rows.empty()) {
        const float fpx = (float)pxd, fpy = (float)pyd, fpr = (float)prd;
        std::vector<u8> hit(rows.size());
        bool all = true;
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            i64 t = py_index(type_idx[i], nrad);
            if (t < 0) { PyErr_SetString(PyExc_IndexError, "type_idx"); return nullptr; }
            float rb = rad[t];
            float ex = x[i] - fpx, ey = y[i] - fpy;
            float rr = rb + fpr;
            float exx = ex * ex, eyy = ey * ey;
            float d2 = exx + eyy;
            float rr2 = rr * rr;
            hit[k] = d2 <= rr2;
            all = all && hit[k];
        }
        if (!all) {
            // projectiles.circle_to_line(bx, by, p.x, p.y, f32(prev_x - p.x), f32(prev_y - p.y), rb)
            // (CCollisionFunctions::CircleToLine, float32, one rounding per numpy operation)
            const float sx = fpx, sy = fpy;
            const float dx = (float)(prevxd - pxd), dy = (float)(prevyd - pyd);
            const float dyy = dy * dy, dxx = dx * dx;
            const float a = dyy + dxx;
            const float m4a = -4.0f * a;
            const float two_a = a + a;
            for (size_t k = 0; k < rows.size(); k++) {
                if (hit[k]) continue;  // hit |= ...: the line test cannot clear a circle hit
                i64 i = rows[k];
                float rb = rad[py_index(type_idx[i], nrad)];
                float fx = sx - x[i];
                float fy = sy - y[i];
                float dfx = dx * fx, dfy = dy * fy;
                float bq = dfx + dfy;
                bq = bq + bq;
                float fxx = fx * fx, fyy = fy * fy;
                float ff = fxx + fyy;
                float rr = rb * rb;
                float c = ff - rr;
                float bb = bq * bq;
                float mc = m4a * c;
                float disc = bb + mc;
                float dm = np_max(disc, 0.0f);
                float s = (float)std::sqrt((double)dm);
                float nb = -bq;
                float t0 = (nb - s) / two_a;
                float t1 = (nb + s) / two_a;
                float tt = t1 * t0;
                hit[k] = (disc >= 0.0f) && ((t1 >= 0.0f) || (tt < 0.0f)) && (t0 <= 1.0f) && ((t1 <= 1.0f) || (t0 >= 0.0f));
            }
        }
        for (size_t k = 0; k < rows.size(); k++)
            if (hit[k]) out.push_back(rows[k]);
    }
    PyObject* arr = new_arr(K_I64, (npy_intp)out.size());
    if (arr && !out.empty()) std::memcpy(arr_data<i64>(arr), out.data(), out.size() * sizeof(i64));
    return arr;
}

// ------------------------------------------------------------------------------------------------------------
// Pure helpers (bloonsim.f32.f32, engine.targeting.row_of)
// ------------------------------------------------------------------------------------------------------------

// f32(x): round to float32 exactly like struct.pack('<f') + unpack (PyFloat_Pack4: overflow of a finite value raises)
PyObject* f32(PyObject*, PyObject* o) {
    double x = PyFloat_AsDouble(o);
    if (x == -1.0 && PyErr_Occurred()) return nullptr;
    float y = (float)x;
    if (std::isinf(y) && !std::isinf(x)) {
        PyErr_SetString(PyExc_OverflowError, "float too large to pack with f format");
        return nullptr;
    }
    return PyFloat_FromDouble((double)y);
}

// row_of(ids, n, bloon_id) -> row or None  (searchsorted(ids[:n], id) and an equality check)
PyObject* row_of(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 3) { PyErr_SetString(PyExc_TypeError, "row_of(ids, n, bloon_id)"); return nullptr; }
    if (args[2] == Py_None) Py_RETURN_NONE;
    Py_ssize_t n = PyLong_AsSsize_t(args[1]);
    if (n == -1 && PyErr_Occurred()) return nullptr;
    if (n <= 0) Py_RETURN_NONE;
    if (!arr_ok(args[0], K_I64, n, "ids")) return nullptr;
    i64 bid = PyLong_AsLongLong(args[2]);
    if (bid == -1 && PyErr_Occurred()) return nullptr;
    const i64* ids = arr_data<i64>(args[0]);
    const i64* p = std::lower_bound(ids, ids + n, bid);
    if (p != ids + n && *p == bid) return PyLong_FromSsize_t(p - ids);
    Py_RETURN_NONE;
}

PyMethodDef METHODS[] = {
    {"f32", f32, METH_O, "Round to float32 (struct.pack('<f') semantics)."},
    {"row_of", (PyCFunction)(void (*)(void))row_of, METH_FASTCALL, "Row of a bloon id in ascending ids[:n]."},
    {"make_routes", make_routes, METH_VARARGS, "Pack runtime routes into a capsule."},
    {"route_point", route_point, METH_VARARGS, "Position and underground flag at a distance on a packed route."},
    {"bloons_leak", bloons_leak, METH_VARARGS, "BLOONS phase leak mask."},
    {"bloons_move", bloons_move, METH_VARARGS, "BLOONS phase: speed, move, positions, regrow timers."},
    {"build_grid", build_grid, METH_VARARGS, "Spatial grid (rows, keys) in scan order."},
    {"target_scan", target_scan, METH_VARARGS, "rows_in_range + filter + find_target."},
    {"collide_rows", collide_rows, METH_VARARGS, "Projectile collision candidates that touch the projectile."},
    {nullptr, nullptr, 0, nullptr}};

PyModuleDef MODULE = {PyModuleDef_HEAD_INIT, "_ccore", "bloonsim C++ hot loops", -1, METHODS};

}  // namespace

PyMODINIT_FUNC PyInit__ccore(void) {
    import_array();
    if (!intern_all()) return nullptr;
    PyObject* m = PyModule_Create(&MODULE);
    if (!m) return nullptr;
    // bump with every signature change; bloonsim/core.py ignores a stale build (falls back to Python)
    PyModule_AddIntConstant(m, "ABI", 5);
    return m;
}
