// [C4a] Scratch buffers for the hot loops: a per-thread stack of reusable vectors, leased in LIFO order by scope.
// A lease hands out an empty vector whose capacity survives from earlier ticks, so the per-call allocations of the
// targeting / collision kernels disappear. Nested leases (a collision that spawns and processes another projectile,
// a spotter search inside a weapon) take the next vector of the stack, so a caller's buffer is never clobbered.
// thread_local keeps independent Sims on different threads apart (the GIL is held today; C4 wants to release it).
#pragma once
#include <memory>
#include <vector>

namespace fs {

// [C4a] one thread_local per element type holding the stack and its depth (one TLS lookup per lease; the lease keeps
// the pool pointer for its release); the vectors are heap-held so their addresses survive the stack's growth
template <class T>
struct ScratchPool {
    std::vector<std::unique_ptr<std::vector<T>>> p;
    size_t d = 0;
};

template <class T>
struct Scratch {
    static ScratchPool<T>& pool() {
        static thread_local ScratchPool<T> sp;
        return sp;
    }
    ScratchPool<T>* sp;
    std::vector<T>* v;
    Scratch() : sp(&pool()) {
        if (sp->d == sp->p.size()) sp->p.emplace_back(new std::vector<T>());
        v = sp->p[sp->d++].get();
        v->clear();
    }
    // [C4b] elements are destroyed at release, not at the next lease: a leased type that owns Python references
    // (StatusInst) must not outlive the interpreter in the thread_local pool (a crash at exit otherwise)
    ~Scratch() {
        v->clear();
        sp->d--;
    }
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

// [C10-6] lends a Scratch lease's buffer to a vector for a scope (a per-call TCtx's path): the vector, empty when the
// guard is built, takes the lease's capacity, and hands its buffer (possibly regrown) back when the guard is destroyed,
// so the context costs no allocation once the pool is warm. Only the storage moves: the vector's contents are whatever
// the code writes into it, as before. Declare the guard after the vector's owner, so it is destroyed first.
template <class T>
struct LentBuffer {
    Scratch<T> s;
    std::vector<T>& v;
    explicit LentBuffer(std::vector<T>& x) : v(x) { v.swap(*s); }
    ~LentBuffer() { v.swap(*s); }
    LentBuffer(const LentBuffer&) = delete;
    LentBuffer& operator=(const LentBuffer&) = delete;
};

}  // namespace fs
