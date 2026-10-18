// [C4a] Scratch buffers for the hot loops: a per-thread stack of reusable vectors, leased in LIFO order by scope.
// A lease hands out an empty vector whose capacity survives from earlier ticks, so the per-call allocations of the
// targeting / collision kernels disappear. Nested leases (a collision that spawns and processes another projectile,
// a spotter search inside a weapon) take the next vector of the stack, so a caller's buffer is never clobbered.
// thread_local keeps independent Sims on different threads apart (the GIL is held today; C4 wants to release it).
#pragma once
#include <deque>
#include <vector>

namespace fs {

template <class T>
struct Scratch {
    static std::deque<std::vector<T>>& pool() {
        static thread_local std::deque<std::vector<T>> p;
        return p;
    }
    static size_t& depth() {
        static thread_local size_t d = 0;
        return d;
    }
    std::vector<T>* v;
    Scratch() {
        auto& p = pool();
        size_t& d = depth();
        if (d == p.size()) p.emplace_back();
        v = &p[d++];
        v->clear();
    }
    ~Scratch() { depth()--; }
    Scratch(const Scratch&) = delete;
    Scratch& operator=(const Scratch&) = delete;
    std::vector<T>& operator*() { return *v; }
    std::vector<T>* operator->() { return v; }
};

}  // namespace fs
