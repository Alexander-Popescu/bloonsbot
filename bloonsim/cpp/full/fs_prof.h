// [C4a] FS_PROFILE: per-phase / per-kernel wall-clock timers (off by default; `tools/build_core.py --only full
// --profile` defines FS_PROFILE). `_cfull.prof_reset()` clears, `_cfull.prof_table()` returns the table (None when
// the build has no timers). Times are inclusive (a kernel inside a phase counts in both).
#pragma once
#include <cstdint>
#ifdef FS_PROFILE
#include <chrono>
#endif

namespace fs {

enum ProfId : int {
    PR_TICK,
    PR_APPLY,
    PR_NETWORK,
    PR_ROUND_TIMERS,
    PR_BLOONS,
    PR_TASKS,
    PR_TOWERS,
    PR_SPAWNING,
    PR_AIRCRAFT,
    PR_CLEAN,
    PR_REST,  // profile + round end check + income + end check
    // kernels
    PR_GRID,
    PR_SELECT,
    PR_ROWS,
    PR_FILTER,
    PR_FIND,
    PR_SCAN,
    PR_WEAPON,
    PR_FIRE,
    PR_PROJ,
    PR_MOVE,
    PR_COLLIDE,
    PR_DAMAGE,
    PR_STATUS,
    PR_BMOVE,
    PR_POP,
    PR_SPAWN_PROJ,
    PR_COMPACT,
    PR_FINDW,
    PR_CNT_CELLS,  // counters only (calls = count): scan cells visited, scan rows visited, eligibility tests
    PR_CNT_ROWS,
    PR_CNT_ELIG,
    PR_CNT_ALLOC,  // operator new calls inside the module (FS_PROFILE builds replace operator new to count them)
    // [C10-6] collision allocation attribution: counting scopes (FS_PROF_ALLOC: calls and allocations, no clock read,
    // so the timed rows around them keep their overhead); us/tick stays 0 for these rows
    PR_ONCOLL,       // on_collision (fs_projectiles.cpp), inclusive of its sub-tasks
    PR_HITMOABS,     // a hit_moabs push_back that grows the vector
    PR_RING,         // ring_add (fs_projectiles.cpp)
    PR_DMG_STATS,    // apply_damage_f's damage_by_tower / pops_by_tower stats (fs_status.cpp)
    PR_STATUS_TASK,  // do_status_task (fs_status.cpp), the status applied on a hit
    PR_PROJ_CHILD,   // run_proj_children (fs_projectiles.cpp): the sub-tasks of a hit / terminate
    PR_N
};

#ifdef FS_PROFILE
struct ProfAcc {
    double ns[PR_N] = {};
    uint64_t calls[PR_N] = {};
    uint64_t allocs[PR_N] = {};  // operator new calls inside the scope (inclusive)
    uint64_t ticks = 0;
    // [C10-1 step 0] per-slot time of step_tick, read directly (also in the --sample build, which has no scope
    // timers): slot_field_ns = BLOONS .. CLEAN_TARGETS of the slot, slot_rest_ns = its profile / round end / income;
    // tick_ns = the whole step_tick. `_cfull.prof_slots()`.
    double slot_field_ns[2] = {};
    double slot_rest_ns[2] = {};
    double tick_ns = 0;
};
inline ProfAcc g_prof;
inline uint64_t prof_now() {
    return (uint64_t)std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch())
        .count();
}
struct ProfScope {
    int id;
    uint64_t t0, a0;
    explicit ProfScope(int i) : id(i), t0(prof_now()), a0(g_prof.calls[PR_CNT_ALLOC]) {}
    ~ProfScope() {
        g_prof.ns[id] += (double)(prof_now() - t0);
        g_prof.calls[id]++;
        g_prof.allocs[id] += g_prof.calls[PR_CNT_ALLOC] - a0;
    }
};
// [C10-6] a counting scope: calls and the operator new calls inside it (inclusive), no timer
struct ProfAllocScope {
    int id;
    uint64_t a0;
    explicit ProfAllocScope(int i) : id(i), a0(g_prof.calls[PR_CNT_ALLOC]) {}
    ~ProfAllocScope() {
        g_prof.calls[id]++;
        g_prof.allocs[id] += g_prof.calls[PR_CNT_ALLOC] - a0;
    }
};
// [C4b] SIGPROF sampler (profile builds): the interrupted pc and the frame-pointer chain of return addresses
constexpr size_t SAMP_CAP = 1 << 18, SAMP_DEPTH = 12;
inline uintptr_t g_samp[SAMP_CAP][SAMP_DEPTH];
inline volatile size_t g_samp_n = 0;
inline volatile int g_samp_on = 0;
#define FS_PROF_CAT2(a, b) a##b
#define FS_PROF_CAT(a, b) FS_PROF_CAT2(a, b)
#ifdef FS_PROF_NOTIMERS
#define FS_PROF(id) ((void)0)
#else
#define FS_PROF(id) ::fs::ProfScope FS_PROF_CAT(fs_prof_, __LINE__)(id)
#endif
#define FS_COUNT(id, n) (::fs::g_prof.calls[id] += (uint64_t)(n))
#define FS_PROF_ALLOC(id) ::fs::ProfAllocScope FS_PROF_CAT(fs_profa_, __LINE__)(id)
#else
#define FS_PROF(id) ((void)0)
#define FS_COUNT(id, n) ((void)0)
#define FS_PROF_ALLOC(id) ((void)0)
#endif

}  // namespace fs
