// [live-cpp-lattice] Native rushes.Lattice._build (included by fullsim.cpp; docs/live/G3_PLAN_2026-10-21.md §3.11):
//
//   _cfull.lattice_register(spec)   once per process (bloonsim/decision/rushes.py _native_build): the RushPlan /
//                                   SendOrder slots dataclasses and their field names, the PlanPrior class,
//                                   frozenset().union, constants.DT, the dispatch window's default end (ticks) and the
//                                   send queue size
//   _cfull.build_plans(lat, comp, counts, shares, frac, level, spacings, modes, skip)
//                                   Lattice._build(comp, counts, shares, frac, level, spacings, modes, skip) of the
//                                   lattice `lat` (its fast path): the same RushPlan list in the same order, and the same
//                                   writes of the plan cache's guards (lat._max_cost, _incomplete, _boost_excl,
//                                   _boost_incl). Returns None, having changed nothing, when an input is outside what it
//                                   reproduces exactly (a prior with a score function, a count that is not an int, an
//                                   empty send list, ...): the caller then runs the Python code.
//   _cfull.lattice_stats() / lattice_reset_stats()   {calls, fallbacks, plans} since the last reset (tests)
//
// Exactness: rushes.dispatch (the bisection on non-decreasing pops, else _dispatch_linear's count) on doubles where
// Python computes on floats (cash += income * mult, cash -= cost, the clamp with Python max / min tie rules), int64
// where Python computes on ints; first_spawn_ticks / runtime_ticks in float32 with the double -> float rounding after
// every operation as bloonsim.f32.f32 does; secs_to_ticks with round-half-even (nearbyint); behaviour.PlanPrior.score
// in the reference's operation order. The plan objects are the Python dataclasses (frozen, slots=True), allocated
// with tp_alloc and their slots written in place (offsets from the member descriptors, checked against the dataclass
// fields at registration), sharing the objects the Python fast path shares (sends / composition / cost / prior per
// call, the tick tuples per spacing). tests/decision/test_lattice_native.py compares every field with _build and
// _build_ref. The call holds the GIL throughout and touches no engine state.
#include <cstring>
#include <map>

namespace fslat {

using i64 = long long;

const char* const PLAN_FIELDS[] = {"sends",  "purchase_ticks", "wave_starts", "wave_pops", "first_spawn_tick",
                                   "boost_tick", "composition", "spacing",  "boost",     "fraction",
                                   "level",  "cost",           "eco",         "rbe",       "prior",
                                   "tick0",  "family",         "tags"};
enum PlanField { P_SENDS, P_PURCHASE, P_STARTS, P_POPS, P_FIRST, P_BOOST_TICK, P_COMP, P_SPACING, P_BOOST, P_FRAC,
                 P_LEVEL, P_COST, P_ECO, P_RBE, P_PRIOR, P_TICK0, P_FAMILY, P_TAGS, P_N };
const char* const ORDER_FIELDS[] = {"bloonset", "camo", "regrow"};
constexpr int O_N = 3;

struct Reg {
    bool ok = false;
    PyTypeObject* plan_t = nullptr;   // owned
    PyTypeObject* order_t = nullptr;  // owned
    PyObject* prior_t = nullptr;      // owned: behaviour.PlanPrior
    PyObject* union_fn = nullptr;     // owned: frozenset().union
    Py_ssize_t plan_off[P_N] = {};
    Py_ssize_t order_off[O_N] = {};
    double dt = 0.0;
    i64 window_ticks = 0;
    i64 queue_size = 5;
};
Reg g_reg;

// interned attribute names
struct Names {
    PyObject *view, *powers, *pays, *prior, *max_cost, *incomplete, *boost_excl, *boost_incl;
    PyObject *tick, *cash, *income, *income_multiplier, *min_income, *max_income, *latency_ticks, *queue_pops;
    PyObject *ready_in, *speed_w, *boost_mult, *fn;
    PyObject *cost, *eco, *occupancy_ticks, *rbe, *speed, *tags, *bloonset, *camo, *regrow, *quantity, *interval;
    PyObject *name, *start_delay_s, *gap_s;
};
Names g_n;
bool g_names_ok = false;

long long g_calls = 0, g_fallbacks = 0, g_plans = 0;

bool init_names() {
    if (g_names_ok) return true;
    struct { PyObject** slot; const char* s; } tab[] = {
        {&g_n.view, "view"}, {&g_n.powers, "powers"}, {&g_n.pays, "pays"}, {&g_n.prior, "prior"},
        {&g_n.max_cost, "_max_cost"}, {&g_n.incomplete, "_incomplete"}, {&g_n.boost_excl, "_boost_excl"},
        {&g_n.boost_incl, "_boost_incl"}, {&g_n.tick, "tick"}, {&g_n.cash, "cash"}, {&g_n.income, "income"},
        {&g_n.income_multiplier, "income_multiplier"}, {&g_n.min_income, "min_income"},
        {&g_n.max_income, "max_income"}, {&g_n.latency_ticks, "latency_ticks"}, {&g_n.queue_pops, "queue_pops"},
        {&g_n.ready_in, "bloon_boost_ready_in"}, {&g_n.speed_w, "speed_w"}, {&g_n.boost_mult, "boost_mult"},
        {&g_n.fn, "fn"}, {&g_n.cost, "cost"}, {&g_n.eco, "eco"}, {&g_n.occupancy_ticks, "occupancy_ticks"},
        {&g_n.rbe, "rbe"}, {&g_n.speed, "speed"}, {&g_n.tags, "tags"}, {&g_n.bloonset, "bloonset"},
        {&g_n.camo, "camo"}, {&g_n.regrow, "regrow"}, {&g_n.quantity, "quantity"}, {&g_n.interval, "interval"},
        {&g_n.name, "name"}, {&g_n.start_delay_s, "start_delay_s"}, {&g_n.gap_s, "gap_s"},
    };
    for (auto& e : tab) {
        *e.slot = PyUnicode_InternFromString(e.s);
        if (!*e.slot) return false;
    }
    g_names_ok = true;
    return true;
}

// an owned reference, released at scope exit
struct Ref {
    PyObject* p = nullptr;
    Ref() = default;
    explicit Ref(PyObject* o) : p(o) {}
    ~Ref() { Py_XDECREF(p); }
    Ref(const Ref&) = delete;
    Ref& operator=(const Ref&) = delete;
    Ref(Ref&& o) noexcept : p(o.p) { o.p = nullptr; }
    void reset(PyObject* o) { Py_XDECREF(p); p = o; }
    PyObject* get() const { return p; }
    PyObject* release() { PyObject* r = p; p = nullptr; return r; }
    explicit operator bool() const { return p != nullptr; }
};
inline PyObject* inc(PyObject* o) {
    Py_INCREF(o);
    return o;
}

// ---- exact value readers: false (and no pending error) when the object is not of the accepted types --------------

// a Python float, or an int converted as Python's int -> float conversion does (correctly rounded)
bool num(PyObject* o, double* out) {
    if (PyFloat_CheckExact(o)) { *out = PyFloat_AS_DOUBLE(o); return true; }
    if (PyLong_CheckExact(o)) {
        double d = PyLong_AsDouble(o);
        if (d == -1.0 && PyErr_Occurred()) { PyErr_Clear(); return false; }
        *out = d;
        return true;
    }
    return false;
}
// an exact float only (a value whose type reaches a plan field: int arithmetic would give ints)
bool flt(PyObject* o, double* out) {
    if (!PyFloat_CheckExact(o)) return false;
    *out = PyFloat_AS_DOUBLE(o);
    return true;
}
bool int64(PyObject* o, i64* out) {
    if (!PyLong_CheckExact(o)) return false;
    int ovf = 0;
    long long v = PyLong_AsLongLongAndOverflow(o, &ovf);
    if (ovf != 0 || (v == -1 && PyErr_Occurred())) { PyErr_Clear(); return false; }
    *out = v;
    return true;
}
// getattr, clearing the error (the caller falls back to Python, which raises it itself)
PyObject* ga(PyObject* o, PyObject* name) {
    PyObject* r = PyObject_GetAttr(o, name);
    if (!r) PyErr_Clear();
    return r;
}
bool ints_of(PyObject* seq, std::vector<i64>* out) {
    if (!PyTuple_CheckExact(seq) && !PyList_CheckExact(seq)) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    PyObject** it = PySequence_Fast_ITEMS(seq);
    out->resize((size_t)n);
    for (Py_ssize_t i = 0; i < n; i++)
        if (!int64(it[i], &(*out)[(size_t)i])) return false;
    return true;
}
bool utf8(PyObject* s, std::string* out) {
    if (!PyUnicode_CheckExact(s)) return false;
    Py_ssize_t n = 0;
    const char* p = PyUnicode_AsUTF8AndSize(s, &n);
    if (!p) { PyErr_Clear(); return false; }
    out->assign(p, (size_t)n);
    return true;
}

// ---- the reference's arithmetic ----------------------------------------------------------------------------------

inline double f32(double x) { return (double)(float)x; }

// builtin sum() of a non-empty generator of floats (start 0): the first item is added to the int 0 (0 + x0 = 0.0 + x0),
// then CPython's float path (3.12+) accumulates with Neumaier compensation and adds the compensation at the end when
// it is non-zero and finite
struct PySum {
    bool any = false;
    double f = 0.0, c = 0.0;
    void add(double x) {
        if (!any) {
            f = 0.0 + x;
            any = true;
            return;
        }
        double t = f + x;
        if (std::fabs(f) >= std::fabs(x))
            c += (f - t) + x;
        else
            c += (x - t) + f;
        f = t;
    }
    double result() const { return (c != 0.0 && std::isfinite(c)) ? f + c : f; }
};

// analysis._core.secs_to_ticks: max(0, int(round(float(s) / float(DT)))) (round half to even)
bool secs_to_ticks(double s, i64* out) {
    double q = s / g_reg.dt;
    if (!std::isfinite(q) || std::fabs(q) > 9.0e15) return false;
    double r = std::nearbyint(q);
    i64 v = (i64)r;
    *out = v > 0 ? v : 0;
    return true;
}

// analysis.sends.runtime_ticks(step, timer, left) (float32 timer += dt; a spawn when timer >= step)
i64 runtime_ticks(double step, double timer, i64 left) {
    if (left <= 0) return 0;
    double t = f32(timer);
    double thr = f32(step);
    i64 ticks = 0;
    const double dt = g_reg.dt;
    while (left > 0) {
        ticks += 1;
        t = f32(t + dt);
        if (t >= thr) {
            t = f32(t - thr);
            left -= 1;
        }
        if (ticks > 10000000) break;  // the reference's defensive bound
    }
    return ticks;
}

// rushes.first_spawn_ticks (memoised by (quantity, interval) as the reference)
std::map<std::pair<i64, double>, i64> g_first_spawn;
i64 first_spawn_ticks(i64 quantity, double interval) {
    auto k = std::make_pair(quantity, interval);
    auto it = g_first_spawn.find(k);
    if (it != g_first_spawn.end()) return it->second;
    double iv = f32(interval);
    double step = quantity > 0 ? f32(f32((double)quantity * iv) / (double)quantity) : f32(0.0);
    i64 out = runtime_ticks(step, f32(-iv), 1);
    if (g_first_spawn.size() < 4096) g_first_spawn.emplace(k, out);
    return out;
}

struct View {
    i64 tick = 0, latency = 0;
    double cash = 0, income = 0, mult = 0, mn = 0, mx = 0;
    std::vector<i64> pops;
    bool sorted = true;
};

struct Var {
    PyObject* obj = nullptr;  // borrowed (the comp sequence holds it)
    double cost = 0, eco = 0, speed = 0;
    i64 occ = 0, rbe = 0;
    Ref tags, bloonset, camo, regrow;
    std::string key;
    bool plain = true;  // no "+c" / "+r": SendVariant.key is the bloonset object itself (str + "" + "")
    // a new reference to what one evaluation of SendVariant.key returns
    PyObject* key_obj() const {
        if (plain) return inc(bloonset.get());
        return PyUnicode_FromStringAndSize(key.data(), (Py_ssize_t)key.size());
    }
};

struct Disp {
    std::vector<i64> bought, starts, ends;
    bool complete = false;
};

// rushes.dispatch: the pop ticks non-decreasing -> the waves still spawning are a suffix (bisection); otherwise the
// linear count of rushes._dispatch_linear (the same schedule either way)
void dispatch(const View& v, const std::vector<const Var*>& seq, i64 start_tick, i64 gap, const std::vector<i64>& pays,
              Disp* d) {
    const i64 Q = g_reg.queue_size;
    i64 end = pays.empty() ? v.tick + g_reg.window_ticks : pays.back() + 1;
    i64 t = std::max(v.tick, start_tick);
    size_t pi = 0, np = pays.size();
    double cash = v.cash, income = v.income;
    const double mult = v.mult;
    std::vector<i64> pops(v.pops);
    d->bought.clear();
    d->starts.clear();
    d->ends.clear();
    const i64 lat = v.latency;
    size_t i = 0, n = seq.size();
    auto still = [&](i64 arrive) -> i64 {  // waves still spawning on the arrival tick
        if (v.sorted) return (i64)(pops.end() - std::lower_bound(pops.begin(), pops.end(), arrive));
        i64 c = 0;
        for (i64 p : pops) c += p >= arrive;
        return c;
    };
    auto first_still = [&](i64 arrive) -> i64 {  // the earliest pop among them (there is one: room <= 0)
        if (v.sorted) return *std::lower_bound(pops.begin(), pops.end(), arrive);
        bool have = false;
        i64 m = 0;
        for (i64 p : pops)
            if (p >= arrive && (!have || p < m)) { m = p; have = true; }
        return m;
    };
    while (i < n && t <= end) {
        while (pi < np && pays[pi] < t) {
            cash += income * mult;
            pi++;
        }
        i64 arrive = t + lat;
        i64 room = Q - still(arrive);
        while (i < n && room > 0 && seq[i]->cost <= cash &&
               (d->bought.empty() || gap <= 0 || t >= d->bought.back() + gap)) {
            const Var* s = seq[i];
            cash -= s->cost;
            double x = income + s->eco;  // max(income + eco, mn), then min(income, mx) when mx > 0 (Python ties)
            income = v.mn > x ? v.mn : x;
            if (v.mx > 0) income = v.mx < income ? v.mx : income;
            i64 start = std::max(arrive, pops.empty() ? arrive : pops.back() + 1);
            i64 pop = start + s->occ - 1;
            pops.push_back(pop);
            d->bought.push_back(t);
            d->starts.push_back(start);
            d->ends.push_back(pop);
            room -= 1;
            i++;
        }
        if (i == n) break;
        i64 nx = t + 1;
        if (room <= 0) nx = std::max(nx, first_still(arrive) + 1 - lat);
        if (gap > 0 && !d->bought.empty() && t < d->bought.back() + gap) nx = std::max(nx, d->bought.back() + gap);
        if (seq[i]->cost > cash) {
            if (pi >= np) break;
            nx = std::max(nx, pays[pi] + 1);
        }
        t = nx;
    }
    d->complete = (i == n);
}

PyObject* int_tuple(const std::vector<i64>& v) {
    PyObject* t = PyTuple_New((Py_ssize_t)v.size());
    if (!t) return nullptr;
    for (size_t k = 0; k < v.size(); k++) {
        PyObject* x = PyLong_FromLongLong(v[k]);
        if (!x) { Py_DECREF(t); return nullptr; }
        PyTuple_SET_ITEM(t, (Py_ssize_t)k, x);
    }
    return t;
}

// a slots-dataclass instance with every slot set (steals the references; nullptr if any is nullptr)
PyObject* mk(PyTypeObject* t, const Py_ssize_t* off, PyObject** vals, int n) {
    bool bad = false;
    for (int k = 0; k < n; k++) bad = bad || vals[k] == nullptr;
    PyObject* o = bad ? nullptr : t->tp_alloc(t, 0);
    if (!o) {
        for (int k = 0; k < n; k++) Py_XDECREF(vals[k]);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_SystemError, "build_plans: object construction failed");
        return nullptr;
    }
    for (int k = 0; k < n; k++) *(PyObject**)((char*)o + off[k]) = vals[k];
    return o;
}

// ---- registration ------------------------------------------------------------------------------------------------

bool slot_offsets(PyObject* ent, const char* const* want, int nw, const char* what, PyTypeObject** t_out,
                  Py_ssize_t* off) {
    if (!ent || !PyTuple_Check(ent) || PyTuple_GET_SIZE(ent) != 2 || !PyType_Check(PyTuple_GET_ITEM(ent, 0))) {
        PyErr_Format(PyExc_ValueError, "lattice_register: %s: (cls, fields) expected", what);
        return false;
    }
    PyTypeObject* t = (PyTypeObject*)PyTuple_GET_ITEM(ent, 0);
    PyObject* names = PyTuple_GET_ITEM(ent, 1);
    if (t->tp_new != PyBaseObject_Type.tp_new || t->tp_dictoffset != 0 || t->tp_itemsize != 0 ||
        !PyTuple_Check(names) || PyTuple_GET_SIZE(names) != nw) {
        PyErr_Format(PyExc_ValueError, "lattice_register: %s is not the expected slots dataclass", what);
        return false;
    }
    for (Py_ssize_t j = 0; j < nw; j++) {  // the dataclass fields are exactly ours
        const char* nm = PyUnicode_AsUTF8(PyTuple_GET_ITEM(names, j));
        if (!nm) return false;
        bool found = false;
        for (int k = 0; k < nw; k++) found = found || std::strcmp(want[k], nm) == 0;
        if (!found) {
            PyErr_Format(PyExc_ValueError, "lattice_register: %s has an unknown field %s", what, nm);
            return false;
        }
    }
    for (int k = 0; k < nw; k++) {
        PyObject* d = PyObject_GetAttrString((PyObject*)t, want[k]);
        if (!d) return false;
        bool ok = PyObject_TypeCheck(d, &PyMemberDescr_Type) &&
                  ((PyMemberDescrObject*)d)->d_member->type == Py_T_OBJECT_EX &&
                  !(((PyMemberDescrObject*)d)->d_member->flags & Py_READONLY);
        off[k] = ok ? ((PyMemberDescrObject*)d)->d_member->offset : 0;
        Py_DECREF(d);
        if (!ok) {
            PyErr_Format(PyExc_ValueError, "lattice_register: %s.%s is not a slot member", what, want[k]);
            return false;
        }
    }
    *t_out = t;
    return true;
}

// lattice_register({"RushPlan": (cls, fields), "SendOrder": (cls, fields), "PlanPrior": cls,
//                   "union": frozenset().union, "dt": DT, "window_ticks": int, "queue_size": int})
PyObject* mod_lattice_register(PyObject*, PyObject* spec) {
    if (!init_names()) return nullptr;
    if (!PyDict_Check(spec)) {
        PyErr_SetString(PyExc_TypeError, "lattice_register: dict expected");
        return nullptr;
    }
    Reg reg;
    if (!slot_offsets(PyDict_GetItemString(spec, "RushPlan"), PLAN_FIELDS, P_N, "RushPlan", &reg.plan_t, reg.plan_off))
        return nullptr;
    if (!slot_offsets(PyDict_GetItemString(spec, "SendOrder"), ORDER_FIELDS, O_N, "SendOrder", &reg.order_t,
                      reg.order_off))
        return nullptr;
    PyObject* pt = PyDict_GetItemString(spec, "PlanPrior");
    PyObject* un = PyDict_GetItemString(spec, "union");
    PyObject* dt = PyDict_GetItemString(spec, "dt");
    PyObject* wt = PyDict_GetItemString(spec, "window_ticks");
    PyObject* qs = PyDict_GetItemString(spec, "queue_size");
    if (!pt || !PyType_Check(pt) || !un || !PyCallable_Check(un) || !dt || !flt(dt, &reg.dt) || !(reg.dt > 0.0) ||
        !wt || !int64(wt, &reg.window_ticks) || !qs || !int64(qs, &reg.queue_size)) {
        PyErr_SetString(PyExc_ValueError, "lattice_register: PlanPrior / union / dt / window_ticks / queue_size");
        return nullptr;
    }
    Py_XDECREF((PyObject*)g_reg.plan_t);
    Py_XDECREF((PyObject*)g_reg.order_t);
    Py_XDECREF(g_reg.prior_t);
    Py_XDECREF(g_reg.union_fn);
    Py_INCREF((PyObject*)reg.plan_t);
    Py_INCREF((PyObject*)reg.order_t);
    Py_INCREF(pt);
    Py_INCREF(un);
    reg.prior_t = pt;
    reg.union_fn = un;
    reg.ok = true;
    g_reg = reg;
    g_first_spawn.clear();  // DT may differ from a previous registration
    Py_RETURN_NONE;
}

PyObject* mod_lattice_stats(PyObject*, PyObject*) {
    return Py_BuildValue("{s:L,s:L,s:L}", "calls", g_calls, "fallbacks", g_fallbacks, "plans", g_plans);
}
PyObject* mod_lattice_reset_stats(PyObject*, PyObject*) {
    g_calls = g_fallbacks = g_plans = 0;
    Py_RETURN_NONE;
}

// ---- build_plans -------------------------------------------------------------------------------------------------

enum ModeKind { M_NONE, M_FIRST, M_MID, M_OTHER };

struct Spacing {
    i64 idx = 0;
    PyObject* name = nullptr;  // borrowed from the SpacingOption (held by `spacings`)
    std::string name_s;
    i64 start = 0, gap = 0;
};

PyObject* fallback() {
    if (PyErr_Occurred()) PyErr_Clear();
    g_fallbacks++;
    Py_RETURN_NONE;
}

// build_plans(lat, comp, counts, shares, frac, level, spacings, modes, skip) -> list[RushPlan] | None
PyObject* mod_build_plans(PyObject*, PyObject* const* args, Py_ssize_t nargs) {
    if (nargs != 9) {
        PyErr_SetString(PyExc_TypeError, "build_plans takes 9 arguments");
        return nullptr;
    }
    if (!g_reg.ok) {
        PyErr_SetString(PyExc_RuntimeError, "build_plans: call _cfull.lattice_register first");
        return nullptr;
    }
    g_calls++;
    PyObject *lat = args[0], *comp_o = args[1], *counts_o = args[2], *shares = args[3], *frac_o = args[4],
             *level_o = args[5], *spacings_o = args[6], *modes_o = args[7], *skip = args[8];
    const Names& N = g_n;

    // ---- read and check every input before any side effect ----
    Ref view(ga(lat, N.view)), powers(ga(lat, N.powers)), pays_o(ga(lat, N.pays)), prior(ga(lat, N.prior));
    Ref mc_o(ga(lat, N.max_cost)), be_o(ga(lat, N.boost_excl)), bi_o(ga(lat, N.boost_incl));
    if (!view || !powers || !pays_o || !prior || !mc_o || !be_o || !bi_o) return fallback();
    double max_cost0, boost_excl, boost_incl;
    if (!num(mc_o.get(), &max_cost0) || !num(be_o.get(), &boost_excl) || !num(bi_o.get(), &boost_incl))
        return fallback();
    // the prior: behaviour.PlanPrior's formula (a score function -> the Python code)
    if ((PyObject*)Py_TYPE(prior.get()) != g_reg.prior_t) return fallback();
    double speed_w, boost_mult;
    {
        Ref fn(ga(prior.get(), N.fn)), sw(ga(prior.get(), N.speed_w)), bm(ga(prior.get(), N.boost_mult));
        if (!fn || fn.get() != Py_None || !sw || !bm || !num(sw.get(), &speed_w) || !num(bm.get(), &boost_mult))
            return fallback();
    }
    // the sender view
    View v;
    Ref tick_o(ga(view.get(), N.tick));
    {
        Ref c(ga(view.get(), N.cash)), in(ga(view.get(), N.income)), mu(ga(view.get(), N.income_multiplier)),
            mn(ga(view.get(), N.min_income)), mx(ga(view.get(), N.max_income)), la(ga(view.get(), N.latency_ticks)),
            qp(ga(view.get(), N.queue_pops));
        if (!tick_o || !c || !in || !mu || !mn || !mx || !la || !qp || !int64(tick_o.get(), &v.tick) ||
            !num(c.get(), &v.cash) || !num(in.get(), &v.income) || !num(mu.get(), &v.mult) ||
            !num(mn.get(), &v.mn) || !num(mx.get(), &v.mx) || !int64(la.get(), &v.latency) ||
            !ints_of(qp.get(), &v.pops))
            return fallback();
        for (size_t k = 0; k + 1 < v.pops.size(); k++)
            if (v.pops[k] > v.pops[k + 1]) v.sorted = false;
    }
    std::vector<i64> pays;
    if (!ints_of(pays_o.get(), &pays)) return fallback();
    bool has_ready = false;
    double ready = 0.0;
    {
        Ref r(ga(powers.get(), N.ready_in));
        if (!r) return fallback();
        if (r.get() != Py_None) {
            if (!num(r.get(), &ready)) return fallback();
            has_ready = true;
        }
    }
    // the composition and the counts (zip of equal lengths; at least one send)
    if (!PyTuple_CheckExact(comp_o) && !PyList_CheckExact(comp_o)) return fallback();
    if (!PyTuple_CheckExact(counts_o) && !PyList_CheckExact(counts_o)) return fallback();
    Py_ssize_t nc = PySequence_Fast_GET_SIZE(comp_o);
    if (nc < 1 || PySequence_Fast_GET_SIZE(counts_o) != nc) return fallback();
    PyObject** comp_items = PySequence_Fast_ITEMS(comp_o);
    PyObject** count_items = PySequence_Fast_ITEMS(counts_o);
    std::vector<Var> vars((size_t)nc);
    std::vector<i64> counts((size_t)nc);
    i64 nseq = 0;
    for (Py_ssize_t k = 0; k < nc; k++) {
        Var& x = vars[(size_t)k];
        x.obj = comp_items[k];
        if (!int64(count_items[k], &counts[(size_t)k]) || counts[(size_t)k] < 0) return fallback();
        nseq += counts[(size_t)k];
        Ref co(ga(x.obj, N.cost)), ec(ga(x.obj, N.eco)), sp(ga(x.obj, N.speed)), oc(ga(x.obj, N.occupancy_ticks)),
            rb(ga(x.obj, N.rbe));
        x.tags.reset(ga(x.obj, N.tags));
        x.bloonset.reset(ga(x.obj, N.bloonset));
        x.camo.reset(ga(x.obj, N.camo));
        x.regrow.reset(ga(x.obj, N.regrow));
        if (!co || !ec || !sp || !oc || !rb || !x.tags || !x.bloonset || !x.camo || !x.regrow ||
            !flt(co.get(), &x.cost) || !flt(ec.get(), &x.eco) || !flt(sp.get(), &x.speed) ||
            !int64(oc.get(), &x.occ) || !int64(rb.get(), &x.rbe) || !utf8(x.bloonset.get(), &x.key))
            return fallback();
        int cm = PyObject_IsTrue(x.camo.get()), rg = PyObject_IsTrue(x.regrow.get());
        if (cm < 0 || rg < 0) return fallback();
        if (cm) x.key += "+c";
        if (rg) x.key += "+r";
        x.plain = !cm && !rg;
    }
    if (nseq < 1 || nseq > 100000) return fallback();
    std::vector<const Var*> seq;
    seq.reserve((size_t)nseq);
    for (Py_ssize_t k = 0; k < nc; k++)
        for (i64 j = 0; j < counts[(size_t)k]; j++) seq.push_back(&vars[(size_t)k]);
    // seq[0]'s first spawn (only read when a dispatch completes; read here, before any side effect)
    i64 first_spawn = 0;
    {
        Ref q(ga(seq[0]->obj, N.quantity)), iv(ga(seq[0]->obj, N.interval));
        double qd, ivd;
        // int(quantity), float(interval): an exact int / a number
        i64 qi;
        if (!q || !iv || !num(iv.get(), &ivd)) return fallback();
        if (!int64(q.get(), &qi)) {
            if (!num(q.get(), &qd) || qd != std::floor(qd)) return fallback();
            qi = (i64)qd;
        }
        first_spawn = first_spawn_ticks(qi, ivd);
    }
    // frac, level
    Ref frac;
    if (PyFloat_CheckExact(frac_o)) {
        frac.reset(inc(frac_o));
    } else if (PyLong_CheckExact(frac_o)) {
        frac.reset(PyNumber_Float(frac_o));
        if (!frac) return fallback();
    } else {
        return fallback();
    }
    i64 level;
    if (!int64(level_o, &level)) return fallback();
    // the spacings: (index, SpacingOption) pairs
    if (!PyTuple_CheckExact(spacings_o) && !PyList_CheckExact(spacings_o)) return fallback();
    Py_ssize_t ns = PySequence_Fast_GET_SIZE(spacings_o);
    std::vector<Spacing> sps((size_t)ns);
    std::vector<Ref> sp_names((size_t)ns);
    for (Py_ssize_t k = 0; k < ns; k++) {
        PyObject* e = PySequence_Fast_ITEMS(spacings_o)[k];
        if (!PyTuple_CheckExact(e) || PyTuple_GET_SIZE(e) != 2) return fallback();
        Spacing& s = sps[(size_t)k];
        PyObject* so = PyTuple_GET_ITEM(e, 1);
        if (!int64(PyTuple_GET_ITEM(e, 0), &s.idx)) return fallback();
        sp_names[(size_t)k].reset(ga(so, N.name));
        Ref sd(ga(so, N.start_delay_s)), gp(ga(so, N.gap_s));
        double sdv, gpv;
        if (!sp_names[(size_t)k] || !sd || !gp || !utf8(sp_names[(size_t)k].get(), &s.name_s) ||
            !num(sd.get(), &sdv) || !num(gp.get(), &gpv) || !secs_to_ticks(sdv, &s.start) ||
            !secs_to_ticks(gpv, &s.gap))
            return fallback();
        s.name = sp_names[(size_t)k].get();
    }
    // the boost modes
    if (!PyTuple_CheckExact(modes_o) && !PyList_CheckExact(modes_o)) return fallback();
    Py_ssize_t nm = PySequence_Fast_GET_SIZE(modes_o);
    PyObject** mode_items = PySequence_Fast_ITEMS(modes_o);
    std::vector<int> mk_kind((size_t)nm);
    std::vector<std::string> mode_s((size_t)nm);
    for (Py_ssize_t k = 0; k < nm; k++) {
        PyObject* m = mode_items[k];
        if (!utf8(m, &mode_s[(size_t)k])) return fallback();
        const std::string& s = mode_s[(size_t)k];
        mk_kind[(size_t)k] = s == "none" ? M_NONE : s == "first" ? M_FIRST : s == "mid" ? M_MID : M_OTHER;
    }
    const bool use_skip = skip != Py_None;
    if (use_skip && !PyDict_CheckExact(skip)) return fallback();
    // keep the mode objects alive while used (the list could be mutated by nothing here, but be safe)
    Ref modes_hold(inc(modes_o)), comp_hold(inc(comp_o)), counts_hold(inc(counts_o)), sp_hold(inc(spacings_o));

    // ---- compute ----
    // the composition key (RushPlan.key's prefix) and the dearest-plan guard
    std::string comp_key;
    PySum total_sum;
    for (Py_ssize_t k = 0; k < nc; k++) {
        if (k) comp_key += "+";
        comp_key += std::to_string(counts[(size_t)k]);
        comp_key += "x";
        comp_key += vars[(size_t)k].key;
        total_sum.add(vars[(size_t)k].cost * (double)counts[(size_t)k]);
    }
    const double total = total_sum.result();
    bool max_cost_changed = total > max_cost0;
    bool incomplete = false, excl_changed = false, incl_changed = false;

    Ref out(PyList_New(0));
    if (!out) return nullptr;
    // the per-call fields (built at the first plan, as the Python fast path's `common`)
    Ref c_sends, c_comp, c_cost, c_eco, c_rbe, c_tags, c_score, c_boosted, c_comp_keys;
    bool common = false;
    auto build_common = [&]() -> bool {
        PyObject* st = PyTuple_New((Py_ssize_t)seq.size());
        if (!st) return false;
        c_sends.reset(st);
        for (size_t k = 0; k < seq.size(); k++) {  // SendOrder(bloonset, camo, regrow), one per send (v.order)
            PyObject* vals[O_N] = {inc(seq[k]->bloonset.get()), inc(seq[k]->camo.get()), inc(seq[k]->regrow.get())};
            PyObject* o = mk(g_reg.order_t, g_reg.order_off, vals, O_N);
            if (!o) return false;
            PyTuple_SET_ITEM(st, (Py_ssize_t)k, o);
        }
        PyObject* ct = PyTuple_New(nc);
        if (!ct) return false;
        c_comp.reset(ct);
        PyObject* kt = PyTuple_New(nc);
        if (!kt) return false;
        c_comp_keys.reset(kt);
        i64 rbe = 0;
        PySum cost_s, eco_s, spd_s;  // sum(v.cost * c), sum(v.eco * c), sum(v.speed * v.rbe * n): the same sums
        for (Py_ssize_t k = 0; k < nc; k++) {
            const Var& x = vars[(size_t)k];
            const double c = (double)counts[(size_t)k];
            PyObject* ks = x.key_obj();
            if (!ks) return false;
            PyObject* pair = PyTuple_Pack(2, ks, count_items[k]);
            Py_DECREF(ks);
            if (!pair) return false;
            PyTuple_SET_ITEM(ct, k, pair);
            PyObject* ks2 = x.key_obj();
            if (!ks2) return false;
            PyTuple_SET_ITEM(kt, k, ks2);
            cost_s.add(x.cost * c);
            eco_s.add(x.eco * c);
            rbe += x.rbe * counts[(size_t)k];
            spd_s.add((x.speed * (double)x.rbe) * c);
        }
        const double cost = cost_s.result(), eco = eco_s.result(), spd = spd_s.result();
        c_cost.reset(PyFloat_FromDouble(cost));
        c_eco.reset(PyFloat_FromDouble(eco));
        c_rbe.reset(PyLong_FromLongLong(rbe));
        // behaviour.PlanPrior.score(pairs, boost): RBE/$ x (1 + speed_w (speed - 1)) x sqrt(RBE), x boost_mult
        double speed = spd / (double)(rbe > 1 ? rbe : 1);
        double s = ((double)rbe / (1.0 > cost ? 1.0 : cost)) * (1.0 + speed_w * (speed - 1.0)) *
                   std::sqrt((double)(1 > rbe ? 1 : rbe));
        c_score.reset(PyFloat_FromDouble(s * 1.0));
        c_boosted.reset(PyFloat_FromDouble(s * boost_mult));
        // frozenset().union(*(v.tags for v in comp))
        std::vector<PyObject*> targs((size_t)nc);
        for (Py_ssize_t k = 0; k < nc; k++) targs[(size_t)k] = vars[(size_t)k].tags.get();
        c_tags.reset(PyObject_Vectorcall(g_reg.union_fn, targs.data(), (size_t)nc, nullptr));
        if (!c_cost || !c_eco || !c_rbe || !c_score || !c_boosted || !c_tags) return false;
        common = true;
        return true;
    };

    Disp d;
    std::vector<Ref> keys((size_t)nm);
    for (Py_ssize_t si = 0; si < ns; si++) {
        const Spacing& sp = sps[(size_t)si];
        if (use_skip) {
            bool all_in = true;
            for (Py_ssize_t k = 0; k < nm; k++) {
                std::string ks = comp_key + "|" + sp.name_s;
                if (mk_kind[(size_t)k] != M_NONE) ks += "|boost:" + mode_s[(size_t)k];
                keys[(size_t)k].reset(PyUnicode_FromStringAndSize(ks.data(), (Py_ssize_t)ks.size()));
                if (!keys[(size_t)k]) return nullptr;
                if (all_in) {
                    int r = PyDict_Contains(skip, keys[(size_t)k].get());
                    if (r < 0) return nullptr;
                    all_in = r == 1;
                }
            }
            if (all_in) continue;
        }
        dispatch(v, seq, v.tick + sp.start, sp.gap, pays, &d);
        if (!d.complete) {
            incomplete = true;  // ran into the dispatch window's end (the plan cache's guard)
            continue;
        }
        const i64 first = d.starts[0] + first_spawn;
        Ref pt, ws, wp, first_o, level_o2;
        for (Py_ssize_t k = 0; k < nm; k++) {
            if (use_skip) {
                int r = PyDict_Contains(skip, keys[(size_t)k].get());
                if (r < 0) return nullptr;
                if (r == 1) continue;
            }
            const int kind = mk_kind[(size_t)k];
            bool has_bt = false;
            size_t bt_idx = 0;
            if (kind == M_FIRST) {
                has_bt = true;
                bt_idx = 0;
            } else if (kind == M_MID) {
                has_bt = true;
                bt_idx = seq.size() / 2;
                if (d.bought[bt_idx] == d.bought[0]) continue;  // the same plan as "first"
            }
            if (has_bt && has_ready) {
                double rel = (double)(d.bought[bt_idx] - v.tick) * g_reg.dt;
                if (rel + 1e-9 < ready) {
                    if (rel > boost_excl) {
                        boost_excl = rel;  // the plan cache's guard: excluded by the readiness
                        excl_changed = true;
                    }
                    continue;
                }
                if (rel < boost_incl) {
                    boost_incl = rel;  // included by it
                    incl_changed = true;
                }
            }
            if (!common && !build_common()) return nullptr;
            if (!pt) {
                pt.reset(int_tuple(d.bought));
                ws.reset(int_tuple(d.starts));
                wp.reset(int_tuple(d.ends));
                first_o.reset(PyLong_FromLongLong(first));
                level_o2.reset(PyLong_FromLongLong(level + sp.idx));  // spacing variants: one level finer
                if (!pt || !ws || !wp || !first_o || !level_o2) return nullptr;
            }
            PyObject* mode = mode_items[k];
            PyObject* fam = PyTuple_Pack(4, c_comp_keys.get(), shares, sp.name, mode);
            if (!fam) return nullptr;
            PyObject* bt = has_bt ? PyTuple_GET_ITEM(pt.get(), (Py_ssize_t)bt_idx) : Py_None;
            PyObject* vals[P_N];
            vals[P_SENDS] = inc(c_sends.get());
            vals[P_PURCHASE] = inc(pt.get());
            vals[P_STARTS] = inc(ws.get());
            vals[P_POPS] = inc(wp.get());
            vals[P_FIRST] = inc(first_o.get());
            vals[P_BOOST_TICK] = inc(bt);
            vals[P_COMP] = inc(c_comp.get());
            vals[P_SPACING] = inc(sp.name);
            vals[P_BOOST] = inc(mode);
            vals[P_FRAC] = inc(frac.get());
            vals[P_LEVEL] = inc(level_o2.get());
            vals[P_COST] = inc(c_cost.get());
            vals[P_ECO] = inc(c_eco.get());
            vals[P_RBE] = inc(c_rbe.get());
            vals[P_PRIOR] = inc(kind != M_NONE ? c_boosted.get() : c_score.get());
            vals[P_TICK0] = inc(tick_o.get());
            vals[P_FAMILY] = fam;
            vals[P_TAGS] = inc(c_tags.get());
            PyObject* plan = mk(g_reg.plan_t, g_reg.plan_off, vals, P_N);
            if (!plan) return nullptr;
            int r = PyList_Append(out.get(), plan);
            Py_DECREF(plan);
            if (r < 0) return nullptr;
            g_plans++;
        }
    }
    // the plan cache's guards, as the Python fast path leaves them
    if (max_cost_changed) {
        Ref x(PyFloat_FromDouble(total));
        if (!x || PyObject_SetAttr(lat, N.max_cost, x.get()) < 0) return nullptr;
    }
    if (incomplete && PyObject_SetAttr(lat, N.incomplete, Py_True) < 0) return nullptr;
    if (excl_changed) {
        Ref x(PyFloat_FromDouble(boost_excl));
        if (!x || PyObject_SetAttr(lat, N.boost_excl, x.get()) < 0) return nullptr;
    }
    if (incl_changed) {
        Ref x(PyFloat_FromDouble(boost_incl));
        if (!x || PyObject_SetAttr(lat, N.boost_incl, x.get()) < 0) return nullptr;
    }
    return out.release();
}

}  // namespace fslat
