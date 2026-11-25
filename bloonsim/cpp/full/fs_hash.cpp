// [C5] Sim.state_hash(logs=False): a cheap 64-bit hash of a C++ state, for sampling checks (included by fullsim.cpp).
//
// What it hashes: the export pack (state_to_pack, fs_io.cpp), i.e. exactly what bloonsim/fast/bridge.py export_into
// writes into the MatchState: every digested field the C++ engine owns, item by item in pack order (a tower's spec
// index, which depends on the process's compile order, is hashed as its spec key). The walk is
// type-tagged: ints by value, floats by their bit pattern, str / bytes by content, tuples / lists / dicts in order,
// sets and frozensets order-independently, dataclasses by type name and fields in declaration order, enums by type
// name and value, other objects by type name and __dict__ / __slots__, buffers by format, shape and bytes.
//
// What it is not: the Python state_digest (sha256 of the canonical MatchState walk, snapshot.py). The two are not
// comparable; compare state_hash with state_hash. It is stable across runs and processes (no hash(), no ids, no
// addresses; string hashing is by content) and equal across clones (Sim.clone copies the whole state).
//
// logs=False (default) leaves out the event / action-result logs collected since the last export (pack items 13
// and 14): they depend on when the caller exported, not on the state. logs=True includes them (equal only between
// Sims with the same export history, e.g. a Sim and its clones).
#include <cstring>

namespace fs {

struct Hash64 {
    u64 h;
    explicit Hash64(u64 seed = 0x6a09e667f3bcc909ull) : h(seed) {}
    static inline u64 mix(u64 x) {  // splitmix64 finalizer
        x ^= x >> 30;
        x *= 0xbf58476d1ce4e5b9ull;
        x ^= x >> 27;
        x *= 0x94d049bb133111ebull;
        x ^= x >> 31;
        return x;
    }
    inline void u(u64 x) { h = mix(h * 0x9e3779b97f4a7c15ull + x + 0x632be59bd9b4e019ull); }
    inline void tag(char c) { u(0x7400000000000000ull | (u64)(unsigned char)c); }
    void bytes(const void* p, size_t n) {
        u((u64)n);
        const unsigned char* b = static_cast<const unsigned char*>(p);
        size_t i = 0;
        for (; i + 8 <= n; i += 8) {
            u64 w;
            std::memcpy(&w, b + i, 8);
            u(w);
        }
        if (i < n) {
            u64 w = 0;
            std::memcpy(&w, b + i, n - i);
            u(w);
        }
    }
    void cstr(const char* s) { bytes(s, std::strlen(s)); }
};

static bool hash_py(Hash64& H, PyObject* o, int depth);

static bool hash_str(Hash64& H, PyObject* o) {
    Py_ssize_t n;
    const char* p = PyUnicode_AsUTF8AndSize(o, &n);
    if (!p) return false;
    H.tag('s');
    H.bytes(p, (size_t)n);
    return true;
}

static bool hash_repr(Hash64& H, PyObject* o) {
    PyObject* r = PyObject_Repr(o);
    if (!r) return false;
    H.tag('R');
    H.cstr(Py_TYPE(o)->tp_name);
    bool ok = hash_str(H, r);
    Py_DECREF(r);
    return ok;
}

static bool hash_int(Hash64& H, PyObject* o) {
    int overflow = 0;
    long long v = PyLong_AsLongLongAndOverflow(o, &overflow);
    if (v == -1 && PyErr_Occurred()) return false;
    if (!overflow) {
        H.tag('i');
        H.u((u64)v);
        return true;
    }
    PyObject* s = PyObject_Str(o);  // a big int: its decimal digits
    if (!s) return false;
    H.tag('I');
    bool ok = hash_str(H, s);
    Py_DECREF(s);
    return ok;
}

static bool hash_buffer(Hash64& H, PyObject* o, int depth) {
    Py_buffer view;
    if (PyObject_GetBuffer(o, &view, PyBUF_RECORDS_RO) < 0) {
        PyErr_Clear();
        return hash_repr(H, o);
    }
    const char* fmt = view.format ? view.format : "B";
    bool ok = true;
    if (std::strchr(fmt, 'O')) {  // an object array: its items
        PyBuffer_Release(&view);
        PyObject* l = PyObject_CallMethod(o, "tolist", nullptr);
        if (!l) return false;
        H.tag('a');
        ok = hash_py(H, l, depth + 1);
        Py_DECREF(l);
        return ok;
    }
    H.tag('A');
    H.cstr(fmt);
    H.u((u64)view.ndim);
    for (int i = 0; i < view.ndim; i++) H.u((u64)(view.shape ? view.shape[i] : 0));
    if (PyBuffer_IsContiguous(&view, 'C')) {
        H.bytes(view.buf, (size_t)view.len);
    } else {
        std::vector<char> tmp((size_t)view.len);
        if (PyBuffer_ToContiguous(tmp.data(), &view, view.len, 'C') < 0) ok = false;
        else H.bytes(tmp.data(), tmp.size());
    }
    PyBuffer_Release(&view);
    return ok;
}

// the fields of a dataclass instance (declaration order), else None
static bool hash_dataclass(Hash64& H, PyObject* o, PyObject* fields, int depth) {
    H.tag('D');
    H.cstr(Py_TYPE(o)->tp_name);
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    H.u((u64)PyDict_Size(fields));
    while (PyDict_Next(fields, &pos, &k, &v)) {
        if (!PyUnicode_Check(k) || !hash_str(H, k)) return PyErr_Occurred() ? false : hash_repr(H, o);
        PyObject* x = PyObject_GetAttr(o, k);
        if (!x) {  // a field without a value (InitVar / not set): tag it
            PyErr_Clear();
            H.tag('-');
            continue;
        }
        bool ok = hash_py(H, x, depth + 1);
        Py_DECREF(x);
        if (!ok) return false;
    }
    return true;
}

static bool hash_slots(Hash64& H, PyObject* o, int depth) {
    PyObject* mro = Py_TYPE(o)->tp_mro;
    H.tag('O');
    H.cstr(Py_TYPE(o)->tp_name);
    if (!mro || !PyTuple_Check(mro)) return true;
    for (Py_ssize_t i = PyTuple_GET_SIZE(mro) - 1; i >= 0; i--) {  // base classes first
        PyObject* cls = PyTuple_GET_ITEM(mro, i);
        // only the class's own __slots__ (an attribute lookup would return a base's again)
        PyObject* cd = PyObject_GetAttrString(cls, "__dict__");
        if (!cd) {
            PyErr_Clear();
            continue;
        }
        PyObject* slots = PyMapping_HasKeyString(cd, "__slots__") ? PyMapping_GetItemString(cd, "__slots__") : nullptr;
        Py_DECREF(cd);
        if (!slots) {
            PyErr_Clear();
            continue;
        }
        PyObject* seq = PyUnicode_Check(slots) ? PyTuple_Pack(1, slots) : PySequence_Tuple(slots);
        Py_DECREF(slots);
        if (!seq) return false;
        for (Py_ssize_t j = 0; j < PyTuple_GET_SIZE(seq); j++) {
            PyObject* name = PyTuple_GET_ITEM(seq, j);
            if (!PyUnicode_Check(name)) continue;
            PyObject* x = PyObject_GetAttr(o, name);
            if (!x) {
                PyErr_Clear();
                continue;
            }
            bool ok = hash_str(H, name) && hash_py(H, x, depth + 1);
            Py_DECREF(x);
            if (!ok) {
                Py_DECREF(seq);
                return false;
            }
        }
        Py_DECREF(seq);
    }
    return true;
}

static bool hash_py(Hash64& H, PyObject* o, int depth) {
    if (depth > 64) {
        PyErr_SetString(PyExc_RecursionError, "state_hash: nesting too deep");
        return false;
    }
    if (o == Py_None) { H.tag('N'); return true; }
    if (o == Py_True) { H.tag('T'); return true; }
    if (o == Py_False) { H.tag('F'); return true; }
    if (PyLong_CheckExact(o)) return hash_int(H, o);
    if (PyFloat_CheckExact(o)) {
        double d = PyFloat_AS_DOUBLE(o);
        u64 b;
        std::memcpy(&b, &d, 8);
        H.tag('f');
        H.u(b);
        return true;
    }
    if (PyUnicode_CheckExact(o)) return hash_str(H, o);
    if (PyBytes_CheckExact(o)) {
        H.tag('b');
        H.bytes(PyBytes_AS_STRING(o), (size_t)PyBytes_GET_SIZE(o));
        return true;
    }
    if (PyTuple_CheckExact(o) || PyList_CheckExact(o)) {
        bool tup = PyTuple_CheckExact(o);
        Py_ssize_t n = tup ? PyTuple_GET_SIZE(o) : PyList_GET_SIZE(o);
        H.tag(tup ? 'U' : 'L');
        H.u((u64)n);
        for (Py_ssize_t i = 0; i < n; i++)
            if (!hash_py(H, tup ? PyTuple_GET_ITEM(o, i) : PyList_GET_ITEM(o, i), depth + 1)) return false;
        return true;
    }
    if (PyDict_CheckExact(o)) {
        H.tag('M');
        H.u((u64)PyDict_Size(o));
        Py_ssize_t pos = 0;
        PyObject *k, *v;
        while (PyDict_Next(o, &pos, &k, &v))
            if (!hash_py(H, k, depth + 1) || !hash_py(H, v, depth + 1)) return false;
        return true;
    }
    if (PyAnySet_Check(o)) {  // order-independent
        u64 sum = 0, x = 0;
        PyObject* it = PyObject_GetIter(o);
        if (!it) return false;
        PyObject* item;
        while ((item = PyIter_Next(it)) != nullptr) {
            Hash64 e;
            bool ok = hash_py(e, item, depth + 1);
            Py_DECREF(item);
            if (!ok) {
                Py_DECREF(it);
                return false;
            }
            sum += e.h;
            x ^= Hash64::mix(e.h);
        }
        Py_DECREF(it);
        if (PyErr_Occurred()) return false;
        H.tag('S');
        H.u((u64)PySet_GET_SIZE(o));
        H.u(sum);
        H.u(x);
        return true;
    }
    // objects: enums by value, dataclasses by fields, then the generic kinds
    PyObject* tp = (PyObject*)Py_TYPE(o);
    if (PyObject_HasAttrString(tp, "_member_map_") && PyObject_HasAttrString(o, "_value_")) {
        PyObject* v = PyObject_GetAttrString(o, "_value_");
        if (!v) return false;
        H.tag('E');
        H.cstr(Py_TYPE(o)->tp_name);
        bool ok = hash_py(H, v, depth + 1);
        Py_DECREF(v);
        return ok;
    }
    if (PyLong_Check(o)) {  // an int subclass
        H.tag('e');
        H.cstr(Py_TYPE(o)->tp_name);
        return hash_int(H, o);
    }
    if (PyFloat_Check(o) || PyUnicode_Check(o) || PyTuple_Check(o) || PyList_Check(o) || PyDict_Check(o)) {
        // subclasses of the builtins: tag the type, then hash as the builtin
        H.tag('X');
        H.cstr(Py_TYPE(o)->tp_name);
        PyObject* base = nullptr;
        if (PyFloat_Check(o)) base = PyFloat_FromDouble(PyFloat_AsDouble(o));
        else if (PyUnicode_Check(o)) base = PyUnicode_FromObject(o);
        else if (PyTuple_Check(o)) base = PySequence_Tuple(o);
        else if (PyList_Check(o)) base = PySequence_List(o);
        else base = PyDict_Copy(o);
        if (!base) return false;
        bool ok = hash_py(H, base, depth + 1);
        Py_DECREF(base);
        return ok;
    }
    PyObject* fields = PyObject_GetAttrString(tp, "__dataclass_fields__");
    if (fields) {
        bool ok = PyDict_Check(fields) ? hash_dataclass(H, o, fields, depth) : hash_repr(H, o);
        Py_DECREF(fields);
        return ok;
    }
    PyErr_Clear();
    if (PyObject_CheckBuffer(o)) return hash_buffer(H, o, depth);
    if (Py_TYPE(o)->tp_dictoffset != 0) {
        PyObject* d = PyObject_GetAttrString(o, "__dict__");
        if (d && PyDict_Check(d)) {
            H.tag('O');
            H.cstr(Py_TYPE(o)->tp_name);
            bool ok = hash_py(H, d, depth + 1) && hash_slots(H, o, depth);
            Py_DECREF(d);
            return ok;
        }
        Py_XDECREF(d);
        PyErr_Clear();
    }
    if (PyObject_HasAttrString(tp, "__slots__")) return hash_slots(H, o, depth);
    return hash_repr(H, o);
}

// The tower tuple carries its compiled spec as an index into the Data (item 18), and indices depend on the order the
// process compiled specs in: hash the spec key (static.spec_key, "tower|Type|0,1") instead. The pack is freshly built
// and owned here (tuples with a single reference), so the item is replaced in place.
static bool normalize_spec_indices(const State& s, PyObject* pack) {
    if (PyTuple_GET_SIZE(pack) < 9) return true;
    PyObject* sides = PyTuple_GET_ITEM(pack, 8);
    if (!PyTuple_Check(sides)) return true;
    std::vector<const std::string*> key_of(s.data->specs.size(), nullptr);
    for (auto& kv : s.data->spec_index)
        if (kv.second >= 0 && (size_t)kv.second < key_of.size()) key_of[(size_t)kv.second] = &kv.first;
    for (Py_ssize_t si = 0; si < PyTuple_GET_SIZE(sides); si++) {
        PyObject* side = PyTuple_GET_ITEM(sides, si);
        if (!PyTuple_Check(side) || PyTuple_GET_SIZE(side) <= 10) continue;
        PyObject* towers = PyTuple_GET_ITEM(side, 10);
        if (!PyList_Check(towers)) continue;
        for (Py_ssize_t ti = 0; ti < PyList_GET_SIZE(towers); ti++) {
            PyObject* t = PyList_GET_ITEM(towers, ti);
            if (!PyTuple_Check(t) || PyTuple_GET_SIZE(t) <= 18 || Py_REFCNT(t) != 1) continue;
            PyObject* v = PyTuple_GET_ITEM(t, 18);
            if (!PyLong_CheckExact(v)) continue;
            long idx = PyLong_AsLong(v);
            PyObject* key = (idx >= 0 && (size_t)idx < key_of.size() && key_of[(size_t)idx])
                                ? PyUnicode_FromStringAndSize(key_of[(size_t)idx]->data(),
                                                              (Py_ssize_t)key_of[(size_t)idx]->size())
                                : PyUnicode_FromString("?");
            if (!key) return false;
            Py_DECREF(v);
            PyTuple_SET_ITEM(t, 18, key);
        }
    }
    return true;
}

// [C5] the hash of the export pack (see the top of this file); false with a Python error set on failure
bool state_hash(const State& s, bool logs, u64* out) {
    PyObject* pack = state_to_pack(s, false);
    if (!pack) return false;
    if (!PyTuple_Check(pack)) {
        Py_DECREF(pack);
        PyErr_SetString(PyExc_TypeError, "state_hash: export pack is not a tuple");
        return false;
    }
    if (!normalize_spec_indices(s, pack)) {
        Py_DECREF(pack);
        return false;
    }
    Hash64 H;
    Py_ssize_t n = PyTuple_GET_SIZE(pack);
    H.u((u64)n);
    for (Py_ssize_t i = 0; i < n; i++) {
        if (!logs && (i == 13 || i == 14)) {  // new_events, new_results (the logs since the last export)
            H.tag('-');
            continue;
        }
        if (!hash_py(H, PyTuple_GET_ITEM(pack, i), 0)) {
            Py_DECREF(pack);
            return false;
        }
    }
    Py_DECREF(pack);
    *out = H.h;
    return true;
}

}  // namespace fs
