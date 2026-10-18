// Stage 2: the task-tree interpreter (engine.tasks, engine.tasks.core) and damage (engine.damage).
//
// run_task is the fire-time registry (one case per TaskType compiled by bloonsim/fast/static.py _node);
// process_live_tasks is the live-task registry (one case per TaskKind). A task type the C++ engine does not run is
// refused when the spec is compiled (static.py SpecUnsupported), never met here.
#include "fs_decl.h"

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// damage (engine.damage)
// ------------------------------------------------------------------------------------------------------------

bool is_frozen(const Data& d, const Bloons& b, i64 row) {
    auto it = d.status_bits.find(K2::Ice);
    if (it == d.status_bits.end()) return false;
    return (status_bits_of(b, row) & it->second) != 0;
}
i64 immunity_mask(const Data& d, const Bloons& b, i64 row) {
    i64 m = d.bloons[b.type_idx[row]].immunity;
    if (is_frozen(d, b, row)) m |= d.damage_flag(K2::Piercing);  // FREEZE_EXTRA_IMMUNITY
    return m;
}
bool task_can_damage_bloon(const Data& d, const Bloons& b, i64 row, int dtype) {
    i64 flag = d.damage_flag(dtype);
    if (flag == 0 || flag == d.juggernaut_flag) return true;
    bool lead = d.bloons[b.type_idx[row]].is_lead;
    if (!(lead || is_frozen(d, b, row))) return true;
    return !(flag & immunity_mask(d, b, row));
}

static inline u64 stamp_next() { return stamp(); }  // fs_bloons.cpp (dict insertion stamps)

HitResult apply_damage(Ctx& c, Side& side, i64 row, i64 amount, int dtype, bool can_pop_all, bool has_src, i64 src) {
    const Data& d = c.d;
    Bloons& b = side.bloons;
    if (!side.damage_exclude_types.empty() && contains(side.damage_exclude_types, (int)b.type_idx[row]))
        return HitResult();
    i64 flag = d.damage_flag(dtype);
    i64 mask = immunity_mask(d, b, row);
    bool bounce = !task_can_damage_bloon(d, b, row, dtype);
    if (flag != 0 && (flag & mask) && !can_pop_all) {
        HitResult h;
        h.bounce = bounce;
        return h;
    }
    double dd = (double)amount;  // DamageMultiplier statuses are refused by the support check
    bool was_popped = b.popped[row];
    double new_health = f32((double)b.health[row] - dd);
    // last_damage_type[bid] = damage_type or ""
    if (!b.last_damage_type.has(row)) b.last_damage_type.st[row] = stamp_next();
    b.last_damage_type.v[row] = dtype;
    b.last_damage_type.any = true;
    // bloons.mark_damage
    b.health[row] = F(new_health);
    if (b.health[row] <= 0) b.popped[row] = 1;
    bool marked = new_health <= 0.0;
    if (has_src) {
        side.stats.map_add(K2::damage_by_tower, src, Val::fl(dd));
        if (marked && !was_popped) side.stats.map_add(K2::pops_by_tower, src, Val::in(1));
    }
    HitResult h;
    h.damaged = true;
    h.marked = marked;
    h.bounce = bounce;
    return h;
}

// ------------------------------------------------------------------------------------------------------------
// task context helpers (engine.tasks.TaskContext)
// ------------------------------------------------------------------------------------------------------------

Tower* tctx_tower(TCtx& t) { return t.has_tower ? t.side->tower(t.tower_id) : nullptr; }

// engine.projectiles.tower_rng_next: one MINSTD step of the firing tower's RNG; false when there is no tower
bool tower_rng_next(Ctx& c, TCtx& t, i64* out) {
    Tower* tw = tctx_tower(t);
    if (!tw) {
        c.report(K::unknown, K2::tower_rng_without_tower, K2::tower_rng_detail);
        return false;
    }
    tw->rng_state = minstd_next(tw->rng_state);
    *out = tw->rng_state;
    return true;
}

void add_live_task(Ctx& c, Side& side, Task&& task) {
    if (c.in_tasks) side.pending_tasks.push_back(std::move(task));
    else side.tasks.push_back(std::move(task));
}

// ------------------------------------------------------------------------------------------------------------
// fire-time task handlers (engine.tasks.core)
// ------------------------------------------------------------------------------------------------------------

static void run_children(Ctx& c, const TaskNode& task, const TCtx& t, const std::vector<int>* indices,
                         void (*change)(TCtx&, const void*), const void* arg) {
    auto one = [&](int i) {
        if (contains(task.disabled, i) || i < 0 || i >= (int)task.children.size()) return;
        TCtx ct = t;
        ct.path.push_back(i);
        if (change) change(ct, arg);
        run_task(c, task.children[i], ct);
    };
    if (indices) {
        for (int i : *indices) one(i);
    } else {
        for (int i = 0; i < (int)task.children.size(); i++) one(i);
    }
}

static void do_damage(Ctx& c, const TaskNode& n, TCtx& t) {
    if (!t.has_row) return;
    Side& side = *t.side;
    if (!side.bloons.alive[t.hit_row]) return;
    Tower* tw = tctx_tower(t);
    apply_damage(c, side, t.hit_row, n.amount, n.damage_type, false, tw != nullptr, tw ? tw->id : 0);
}

struct AoeChange {
    i64 row, bid;
    double cx, cy;
};
static void aoe_change(TCtx& t, const void* a) {
    const AoeChange* ch = (const AoeChange*)a;
    t.has_row = true; t.hit_row = ch->row;
    t.has_target = true; t.target_bloon = ch->bid;
    t.ox = ch->cx; t.oy = ch->cy;
}

static void do_aoe(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    const Data& d = c.d;
    double cx = f32(t.ox), cy = f32(t.oy);
    std::vector<i64> rows;
    rows_in_range(d, side, cx, cy, n.range, t.can_hit_camo, t.ug_ok, &rows);  // UseRangeModifier: identity
    const Bloons& b = side.bloons;
    // [tv2-glue] engine.tasks.core._aoe_weapon_filter: the owning weapon's TargetingFilter, before Sort / MaxTargets
    // (CAreaOfEffectTask::FireAt 0x10039bb0f-0x10039bc4b)
    {
        const WeaponSpec* w = nullptr;
        if (t.spec >= 0) {
            if (t.spec < (int)d.specs.size() && d.specs[t.spec]) w = d.specs[t.spec]->weapon(t.ref_slot);
        } else {
            Tower* tw = tctx_tower(t);
            if (tw && t.has_slot) w = spec_of(c.s, *tw).weapon(t.weapon_slot);
        }
        if (w && w->filter.active && !rows.empty()) {
            std::vector<i64> keep;
            for (i64 r : rows)
                if (filter_accepts(b, r, w->filter)) keep.push_back(r);
            rows.swap(keep);
        }
    }
    if (!rows.empty()) {
        if (!n.can_hit_lead) {
            std::vector<i64> keep;
            for (i64 r : rows)
                if (!d.bloons[b.type_idx[r]].is_lead) keep.push_back(r);
            rows.swap(keep);
        }
        if (n.sort && rows.size() > 1) {
            // np.lexsort((-distance (float64), -rbe)): rbe descending, then distance descending, stable
            std::stable_sort(rows.begin(), rows.end(), [&](i64 a, i64 q) {
                i64 ra = d.bloons[b.type_idx[a]].rbe, rq = d.bloons[b.type_idx[q]].rbe;
                if (ra != rq) return ra > rq;
                double da = -(double)b.distance[a], dq = -(double)b.distance[q];
                if (!(da == dq || (std::isnan(da) && std::isnan(dq)))) {
                    if (std::isnan(da)) return false;
                    if (std::isnan(dq)) return true;
                    return da < dq;
                }
                return false;
            });
        }
        if (n.max_targets >= 0 && (i64)rows.size() > n.max_targets) rows.resize(n.max_targets);
    }
    std::vector<i64> ids;
    for (i64 r : rows) ids.push_back(b.id[r]);
    for (int j = 0; j < (int)n.children.size(); j++) {
        if (contains(n.disabled, j)) continue;
        for (i64 bid : ids) {
            i64 r = side.bloons.row_of(bid);
            if (r < 0) continue;
            AoeChange ch{r, bid, cx, cy};
            std::vector<int> one{j};
            run_children(c, n, t, &one, aoe_change, &ch);
        }
    }
    // Duration > 0 (a live "aoe" task) is refused by the support check
}

// CMultiFireTask::FindTarget: the closest bloon within the weapon range not picked by this burst
static i64 acquire_target(Ctx& c, TCtx& t, double ax, double ay, const std::vector<i64>& picked) {
    Side& side = *t.side;
    double rng = 0.0;
    Tower* tw = tctx_tower(t);
    if (tw && t.has_slot) {
        const WeaponSpec* w = spec_of(c.s, *tw).weapon(t.weapon_slot);
        if (w) rng = w->target_range;
    }
    std::vector<i64> rows;
    rows_in_range(c.d, side, ax, ay, rng, t.can_hit_camo, t.ug_ok, &rows);
    if (!picked.empty() && !rows.empty()) {
        std::vector<i64> keep;
        for (i64 r : rows)
            if (std::find(picked.begin(), picked.end(), side.bloons.id[r]) == picked.end()) keep.push_back(r);
        rows.swap(keep);
    }
    return find_target(c, side, rows, K2::Close, ax, ay, 0.0, 0.0);
}

static void do_multifire(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 n0 = n.fire_count;
    i64 cnt = n0;  // Mod.FireCount: identity without modifiers
    if (cnt <= 0) return;
    double inc_deg = f32(n.angle_increment);
    double base = n.aim_at_target ? (t.has_heading ? t.heading : 0.0) : PI_D / 2;
    double init = n.initial_offset * DEG_TO_RAD;
    double inc = inc_deg * DEG_TO_RAD;
    std::vector<int> idx;
    for (int i = 0; i < (int)n.children.size(); i++)
        if (!contains(n.disabled, i)) idx.push_back(i);
    double ox = t.ox, oy = t.oy;
    TCtx ex = t;  // carries the "extra" (mark id)
    if (n.mark_id) {
        i64 mid = c.s.new_id();
        ex.has_mark = true;
        ex.mark_id = mid;
        bool has_r = t.has_row;
        i64 row = t.hit_row;
        if (!has_r && t.has_target) {
            row = b.row_of(t.target_bloon);
            has_r = row >= 0;
        }
        if (has_r && b.alive[row]) {
            i64 bid = b.id[row];
            if (c.d.bloons[b.type_idx[row]].is_moab) {
                ex.has_mark_moab = true;
                ex.mark_moab = bid;
            } else {
                ring_add(b, row, mid);
            }
        }
    }
    std::vector<i64> picked;
    i64 m = std::max((i64)idx.size(), (i64)1);
    for (i64 i = 0; i < cnt; i++) {
        double h = base + init + (double)i * inc * (double)m;
        double sx = ox, sy = oy;
        if (!n.offsets.empty()) {
            const auto& off = n.offsets[(size_t)(i % (i64)n.offsets.size())];
            double cc = std::cos(base), ss = std::sin(base);
            double dx = off.first * cc - off.second * ss, dy = off.first * ss + off.second * cc;
            // [tv2-bucc] added to the world position (engine.tasks.core.multi_fire); the Python float32 offset chain
            // (_offset_vec, from the fire direction) is not ported: like the rest of verify1's direction chain
            float fox, foy;
            field_origin(side, &fox, &foy);
            sx = f32(f32(f32(ox + (double)fox) + dx) - (double)fox);
            sy = f32(f32(f32(oy + (double)foy) + dy) - (double)foy);
        }
        bool has_tgt = t.has_target;
        i64 tgt = t.target_bloon;
        if (n.acquire) {
            i64 a = acquire_target(c, t, sx, sy, picked);
            if (a < 0) break;
            has_tgt = true;
            tgt = a;
            picked.push_back(a);
        }
        if (has_tgt && (n.aim_offsets || n.acquire)) {
            i64 r = b.row_of(tgt);
            if (r >= 0) h = heading_to(sx, sy, (double)b.x[r], (double)b.y[r]);
        }
        // ShotDelay > 0 (scheduled timers) is refused by the support check
        for (size_t k = 0; k < idx.size(); k++) {
            int j = idx[k];
            TCtx ct = ex;
            ct.path = t.path;
            ct.path.push_back(j);
            ct.has_heading = true;
            ct.heading = h + (double)(i64)k * inc;
            ct.ox = sx; ct.oy = sy;
            ct.has_target = has_tgt;
            ct.target_bloon = tgt;
            run_task(c, n.children[j], ct);
        }
    }
}

void run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_PROJECTILE: spawn_projectile(c, node, t); return;
        case TT_DAMAGE: do_damage(c, node, t); return;
        case TT_MULTIFIRE: do_multifire(c, node, t); return;
        case TT_AOE: do_aoe(c, node, t); return;
        default: return;  // cosmetic, empty StatusEffect
    }
}

// ------------------------------------------------------------------------------------------------------------
// live tasks: phases TASKS / CLEAN_TARGETS, the round-end hook
// ------------------------------------------------------------------------------------------------------------

// Phase TASKS (engine.tasks.process_live_tasks)
void process_live_tasks(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    c.in_tasks = true;
    size_t n = side.tasks.size();
    for (size_t i = 0; i < n; i++) {
        Task& task = side.tasks[i];
        if (!task.alive) continue;
        process_projectile(c, side, task);
    }
    c.in_tasks = false;
    if (!side.pending_tasks.empty()) {
        for (auto& t : side.pending_tasks) side.tasks.push_back(std::move(t));
        side.pending_tasks.clear();
    }
}

// Phase CLEAN_TARGETS (engine.tasks.clean_targets)
void clean_targets(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    bool any_dead = false;
    for (auto& t : side.tasks)
        if (!t.alive) { any_dead = true; break; }
    if (any_dead) {
        std::deque<Task> keep;
        for (auto& t : side.tasks)
            if (t.alive) keep.push_back(std::move(t));
        side.tasks.swap(keep);
    }
    const Bloons& b = side.bloons;
    for (auto& t : side.tasks) {
        Projectile& p = t.p;
        if (!p.has_target) continue;
        i64 r = b.row_of(p.target_bloon);
        if (r < 0 || !b.alive[r]) p.has_target = false;
    }
}

void tasks_on_round_end(Ctx& c, int slot) {
    Side& side = c.s.sides[slot];
    size_t n = side.tasks.size(), np = side.pending_tasks.size();
    for (size_t i = 0; i < n; i++) {
        Task& t = side.tasks[i];
        if (!t.alive) continue;
        on_round_ended(c, side, t);
    }
    for (size_t i = 0; i < np; i++) {
        Task& t = side.pending_tasks[i];
        if (!t.alive) continue;
        on_round_ended(c, side, t);
    }
}

}  // namespace fs
