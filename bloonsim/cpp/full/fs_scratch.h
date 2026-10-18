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

// [C4a] a vector with N inline elements (push_back / size / empty / iteration in insertion order); spills to the heap
// past N. For short per-call lists (a bloon's status speed scales).
template <class T, size_t N>
struct SmallVec {
    T buf[N];
    size_t n = 0;
    std::vector<T> heap;  // used once n > N (then holds every element)
    void push_back(const T& x) {
        if (n < N) {
            buf[n++] = x;
            return;
        }
        if (n == N) heap.assign(buf, buf + N);
        heap.push_back(x);
        n++;
    }
    size_t size() const { return n; }
    bool empty() const { return n == 0; }
    const T* begin() const { return n <= N ? buf : heap.data(); }
    const T* end() const { return begin() + n; }
};

}  // namespace fs
