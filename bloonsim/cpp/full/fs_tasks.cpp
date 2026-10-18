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

// engine.damage.apply_damage: fs_status.cpp apply_damage_f (float amounts, the DamageMultiplier status)
HitResult apply_damage(Ctx& c, Side& side, i64 row, i64 amount, int dtype, bool can_pop_all, bool has_src, i64 src) {
    return apply_damage_f(c, side, row, (double)amount, dtype, can_pop_all, has_src, src);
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
    // Mod.Damage(Amount) and the CanPopAllBloons flag on the fire-time snapshot (fs_modifiers.cpp)
    // [package 2] InformDamageFromParentTask: an RBEProjectile collision passes min(rbe, remaining) as the Amount
    i64 base = (n.inform_from_parent && t.has_inform) ? t.inform_amount : n.amount;
    i64 amount = py_int(snap_value(t.snap, KM::Damage, (double)base));
    bool can_pop_all = snap_flag(t.snap, KM::CanPopAllBloons, false);
    apply_damage(c, side, t.hit_row, amount, n.damage_type, can_pop_all, tw != nullptr, tw ? tw->id : 0);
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
    Scratch<i64> rows_s;  // [C4a] reused buffer
    std::vector<i64>& rows = *rows_s;
    double rng = n.range;  // float(Range)
    if (n.use_range_modifier) rng = snap_value(t.snap, KM::TargetRange, rng);  // Mod.TargetRange on the snapshot
    rows_in_range(d, side, cx, cy, rng, t.can_hit_camo, t.ug_ok, &rows);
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
        if (w) rng = f32(mod_value(tw->mods, KM::TargetRange, w->target_range));  // weapons.weapon_range
    }
    Scratch<i64> rows_s;  // [C4a] reused buffer
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, ax, ay, rng, t.can_hit_camo, t.ug_ok, &rows);
    if (!picked.empty() && !rows.empty()) {
        std::vector<i64> keep;
        for (i64 r : rows)
            if (std::find(picked.begin(), picked.end(), side.bloons.id[r]) == picked.end()) keep.push_back(r);
        rows.swap(keep);
    }
    return find_target(c, side, rows, K2::Close, ax, ay, 0.0, 0.0);
}

// CMultiFireTask::FireAt @0x100417c10 / FireShots @0x100417dc4 (engine.tasks.core.multi_fire)
static void do_multifire(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 n0 = n.fire_count;
    i64 cnt = py_int(snap_value(t.snap, KM::FireCount, (double)n0));  // Mod.FireCount on the snapshot
    if (cnt <= 0) return;
    double inc_deg = f32(n.angle_increment);
    if (cnt != n0 && cnt >= 2) inc_deg = f32(f32(f32((double)n0) * inc_deg) / f32((double)(cnt - 1)));
    double base = n.aim_at_target ? (t.has_heading ? t.heading : 0.0) : PI_D / 2;  // sim heading of `local`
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
                // [verify1] FireAt 0x100417d71-0x100417d86 nulls a popped target before FireShots reads its MOAB flag
                if (!b.popped[row]) {
                    ex.has_mark_moab = true;
                    ex.mark_moab = bid;
                }
            } else {
                ring_add(b, row, mid);  // 0x100417d06-0x100417d6a: before the popped test
            }
        }
    }
    // [verify1] the game's float32 angle chain (FireShots @0x100417dc4): deg = RadToDeg(atan2 of the passed direction,
    // wrapped to [0, 2pi)) + InitialOffset when AimAtTarget, else InitialOffset; every child gets
    // GetVector2FromAngle(deg, 1), then deg += AngleIncrement
    double gdeg = f32(n.initial_offset);
    double local = 0.0;  // the wrapped float32 atan2 of the passed direction (radians), 0 when unaimed
    if (n.aim_at_target) {
        double vx, vy;
        fire_direction(t, &vx, &vy);
        local = wrap_0_2pi(atan2_f(vy, vx));
        gdeg = f32(rad_to_deg_f(local) + gdeg);
    }
    double fox, foy;
    {
        float a, bb;
        field_origin(side, &a, &bb);
        fox = a;
        foy = bb;
    }
    std::vector<i64> picked;
    i64 m = std::max((i64)idx.size(), (i64)1);
    for (i64 i = 0; i < cnt; i++) {
        double h = base + init + (double)i * inc * (double)m;
        double sx = ox, sy = oy;
        if (!n.offsets_al.empty()) {
            // [tv2-bucc] _offset_vec (FireShots 0x100417ec5-0x100417f6e): len * (cosf, sinf)(local + pi/2 + atan2(y, x)),
            // added to the world position (side frame + field origin)
            const auto& al = n.offsets_al[(size_t)(i % (i64)n.offsets_al.size())];
            double a = f32(f32(local + HALF_PI_F) + al.first);
            double dx = f32(al.second * f32(std::cos(a))), dy = f32(al.second * f32(std::sin(a)));
            sx = f32(f32(f32(ox + fox) + dx) - fox);
            sy = f32(f32(f32(oy + foy) + dy) - foy);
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
            if (r >= 0) {
                double ax = (double)b.x[r], ay = (double)b.y[r];
                h = heading_to(sx, sy, ax, ay);
                // FireShots 0x100417f7f-0x100418039: deg = RadToDeg(atan2 of the normalised (target - spawn))
                double ddx = f32(ax - sx), ddy = f32(ay - sy);
                double ln = f32(std::sqrt(f32(f32(ddx * ddx) + f32(ddy * ddy))));
                if (ln != 0.0) {
                    ddx = f32(ddx / ln);
                    ddy = f32(ddy / ln);
                }
                gdeg = rad_to_deg_f(wrap_0_2pi(atan2_f(ddy, ddx)));
            }
        }
        // ShotDelay > 0 (scheduled timers) is refused by the spec compiler. TODO(wave 2): live "timer" tasks
        for (size_t k = 0; k < idx.size(); k++) {
            int j = idx[k];
            double hk = h + (double)(i64)k * inc;
            TCtx ct = ex;
            ct.path = t.path;
            ct.path.push_back(j);
            ct.has_heading = true;
            ct.heading = hk;
            ct.ox = sx; ct.oy = sy;
            ct.has_target = has_tgt;
            ct.target_bloon = tgt;
            ct.has_dir = true;
            vector_from_angle(gdeg, &ct.dir_x, &ct.dir_y);
            ct.dir_h = hk;
            run_task(c, n.children[j], ct);
            gdeg = f32(gdeg + inc_deg);
        }
    }
}

// engine.tasks.run_task: the fire-time registry. Every TaskType code here is compiled by bloonsim/fast/static.py
// (_node); a type without a case is refused there (SpecUnsupported "task:<type>"), so the default is unreachable.
// TODO(wave 2): Collectable / bank (fs_collectables.cpp), LaunchAircraft (fs_aircraft.cpp), RandomFire / TimerFire / ChainTasks / DamageSpread /
// RayIntersect / Effect with sub-tasks, MultiFire ShotDelay, AreaOfEffect Duration (live "aoe" / "timer" kinds)
void run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_COSMETIC: return;     // Effect / TextEffect / AddChildSprite / ParticleEffect without sub-tasks
        case TT_NOOP_STATUS: return;  // StatusEffect with an empty Status (upgrade placeholder)
        case TT_PROJECTILE: spawn_projectile(c, node, t); return;
        case TT_DAMAGE: do_damage(c, node, t); return;
        case TT_MULTIFIRE: do_multifire(c, node, t); return;
        case TT_AOE: do_aoe(c, node, t); return;
        case TT_TOWER_MODIFIER: fire_tower_modifier(c, node, t); return;  // fs_modifiers.cpp
        case TT_RANDOMFIRE: case TT_COLLECTABLE: case TT_INCOME_CHANGE: case TT_COLLECT_COLLECTABLES:
            col_run_task(c, node, t); return;  // fs_collectables.cpp
        case TT_STATUS: do_status_task(c, node, t); return;  // StatusEffect with a Status (fs_status.cpp)
        case TT_CREATE_TOWER: case TT_OVERCLOCK: sub_run_task(c, node, t); return;  // package 7 (fs_subtowers.cpp)
        default: return;  // unreachable: refused by the spec compiler
    }
}

// ------------------------------------------------------------------------------------------------------------
// live tasks: phases TASKS / CLEAN_TARGETS, the round-end hook
// ------------------------------------------------------------------------------------------------------------

// one live task's Process: the live-kind registry (engine.tasks.LIVE_PROCESSORS). Projectiles and the modifier kinds
// are imported (bloonsim/fast/bridge.py _task_reason refuses the other kinds).
// TODO(wave 2): "aoe", "timer", "collectable", "chain", "randomfire", ... (one TaskKind each)
static void process_live(Ctx& c, Side& side, Task& task) {
    switch (task.kind) {
        case TK_PROJECTILE: process_projectile(c, side, task); return;
        case TK_TOWER_MODIFIER: process_tower_modifier_task(c, side, task); return;  // fs_modifiers.cpp
        case TK_ROUND_DURATION: process_round_duration(c, side, task); return;
        case TK_COLLECTABLE: case TK_HOVER_COLLECT: case TK_RANDOMFIRE: col_process_live(c, side, task); return;
        default: return;  // unreachable
    }
}

// Phase TASKS (engine.tasks.process_live_tasks)
void process_live_tasks(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    c.in_tasks = true;
    size_t n = side.tasks.size();
    for (size_t i = 0; i < n; i++) {
        Task& task = side.tasks[i];
        if (!task.alive) continue;
        process_live(c, side, task);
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
    // [C4a] stable in-place removal of the dead tasks (no new deque per tick), shifting whichever side moves fewer live
    // tasks: toward the front (the live tasks after the first dead one) or toward the back (the live tasks before the
    // last dead one, then the freed front slots popped). The same survivors in the same order either way.
    std::deque<Task>& tq = side.tasks;
    const size_t nt = tq.size();
    size_t first = nt, last = 0, live_after_first = 0, live_before_last = 0, live_seen = 0;
    for (size_t i = 0; i < nt; i++) {
        if (tq[i].alive) {
            live_seen++;
            if (first < nt) live_after_first++;
            continue;
        }
        if (first == nt) first = i;
        last = i;
        live_before_last = live_seen;
    }
    if (first < nt) {
        if (live_before_last < live_after_first) {
            size_t w = last;  // the next slot to fill, from the back
            for (size_t i = last; i-- > 0;) {
                if (!tq[i].alive) continue;
                tq[w] = std::move(tq[i]);
                w--;
            }
            for (size_t k = 0; k <= w; k++) tq.pop_front();
        } else {
            size_t w = first;
            for (size_t i = first + 1; i < nt; i++) {
                if (!tq[i].alive) continue;
                tq[w] = std::move(tq[i]);
                w++;
            }
            tq.erase(tq.begin() + (long)w, tq.end());
        }
    }
    const Bloons& b = side.bloons;
    const std::vector<float>& lut = side.ms->lut;  // bloons._route_lut (route_length_lut, NaN = no route)
    for (auto& t : side.tasks) {
        bool* has = t.has_target_bloon();  // projectile / randomfire target_bloon (other kinds have none)
        if (!has || !*has) continue;
        i64 r = b.row_of(t.target_bloon());
        // [verify1] CBloonManager::NullifyTargetIfInvalid @0x10010cb50: removed, marked popped, or at its path end
        if (r < 0 || !b.alive[r] || b.popped[r]) {
            *has = false;
            continue;
        }
        i64 rt = b.route[r];
        if (rt >= 0 && rt < (i64)lut.size() && (double)b.distance[r] >= (double)lut[(size_t)rt]) *has = false;
    }
}

void tasks_on_round_end(Ctx& c, int slot) {
    Side& side = c.s.sides[slot];
    size_t n = side.tasks.size(), np = side.pending_tasks.size();
    // other kinds opt in with remove_on_round_end (silent): TowerModifierTask has none, RoundDurationState False,
    // the collectable kinds in fs_collectables.cpp col_on_round_end
    auto one = [&](Task& t) {
        if (!t.alive) return;
        if (t.kind == TK_PROJECTILE) on_round_ended(c, side, t);
        else if (t.kind == TK_ROUND_DURATION) { if (t.rd->remove_on_round_end) t.alive = false; }
        else if (t.kind != TK_TOWER_MODIFIER) col_on_round_end(t);
    };
    for (size_t i = 0; i < n; i++) one(side.tasks[i]);
    for (size_t i = 0; i < np; i++) one(side.pending_tasks[i]);
}

}  // namespace fs
