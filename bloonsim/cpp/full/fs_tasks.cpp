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

static inline bool contains_i64(const std::vector<i64>& v, i64 x) { return std::find(v.begin(), v.end(), x) != v.end(); }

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

// engine.tasks.core._aoe_rows + _aoe_apply at the centre (cx, cy)
static void aoe_apply(Ctx& c, const TaskNode& n, TCtx& t, double cx, double cy) {
    Side& side = *t.side;
    const Data& d = c.d;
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
}

// the task_ref / owner fields every live task copies from its firing context (engine.tasks.core._schedule & co.)
static void live_head(Ctx& c, TCtx& t, LiveTask& l, const TaskNode& n) {
    l.id = c.s.new_id();
    Tower* tw = tctx_tower(t);
    l.owner_tower = tw ? tw->id : 0;
    l.owner_player = t.owner_player;
    l.spec = t.spec;
    l.ref_slot = t.ref_slot;
    l.path = t.path;
    l.node = &n;
    l.can_hit_camo = t.can_hit_camo;
    l.has_slot = t.has_slot;
    l.weapon_slot = t.weapon_slot;
}

// the live task just added by add_live_task (deque references stay valid while tasks are appended)
static Task& last_added(Ctx& c, Side& side) { return c.in_tasks ? side.pending_tasks.back() : side.tasks.back(); }

// engine.tasks.core.area_of_effect (CAreaOfEffectTask::FireAt): Duration > 0 adds a live "aoe" task
static void do_aoe(Ctx& c, const TaskNode& n, TCtx& t) {
    double cx = f32(t.ox), cy = f32(t.oy);
    aoe_apply(c, n, t, cx, cy);
    if (n.x.duration > 0.0) {
        Task task;
        task.kind = TK_AOE;
        LiveTask& l = task.l;
        live_head(c, t, l, n);
        l.ox = cx;
        l.oy = cy;
        l.duration = f32(n.x.duration);
        l.elapsed = 0.0;
        l.remove_on_round_end = true;
        l.ug_ok = t.ug_ok;  // [pw-track]
        add_live_task(c, *t.side, std::move(task));
    }
}

// engine.tasks.core._schedule: a TimerState (kinds timer / timerfire / effect) from the firing context
static Task make_timer(Ctx& c, const TaskNode& n, TCtx& t, int kind, double delay, std::vector<int> indices,
                       double ox, double oy, bool has_h, double h, bool has_tp, double tpx, double tpy, i64 loops,
                       double elapsed) {
    Task task;
    task.kind = kind;
    LiveTask& l = task.l;
    // hit_bloon is read before the id is drawn in Python, but neither draws anything else: same order of effects
    live_head(c, t, l, n);
    l.delay = f32(delay);
    l.indices = std::move(indices);
    l.ox = ox;
    l.oy = oy;
    l.elapsed = f32(elapsed);
    l.loops_left = loops;
    l.has_heading = has_h;
    l.heading = h;
    l.has_target = t.has_target;
    l.target_bloon = t.target_bloon;
    l.has_tp = has_tp;
    l.tpx = tpx;
    l.tpy = tpy;
    if (t.has_row) {
        l.has_hit = true;
        l.hit_bloon = t.side->bloons.id[t.hit_row];
    }
    l.ug_ok = t.ug_ok;
    l.remove_on_round_end = false;
    return task;
}

static TCtx ctx_from_live(Side& side, const LiveTask& l);
static void run_timer_children(Ctx& c, Side& side, LiveTask& l);

// engine.tasks.core._timerfire_step (CTimerFireTask::Process): remaining -= dt; 0 >= remaining fires the children,
// then re-arms TimeDelay while loops are left
static void timerfire_step(Ctx& c, Side& side, Task& task, double dt) {
    if (!task.alive) return;
    LiveTask& l = task.l;
    l.elapsed = f32(l.elapsed - f32(dt));
    if (!(0.0 >= l.elapsed)) return;
    l.elapsed = 0.0;
    run_timer_children(c, side, l);
    if (l.loops_left > 1) {
        l.loops_left -= 1;
        l.elapsed = l.delay;
    } else {
        task.alive = false;
    }
}

// engine.tasks.core.timer_fire (CTimerFireTask ctor + FireAt = Process(0))
static void do_timerfire(Ctx& c, const TaskNode& n, TCtx& t) {
    std::vector<int> idx;
    for (int i = 0; i < (int)n.children.size(); i++)
        if (!contains(n.disabled, i)) idx.push_back(i);
    Side& side = *t.side;
    Task task = make_timer(c, n, t, TK_TIMERFIRE, n.x.tf_delay, std::move(idx), t.ox, t.oy, t.has_heading, t.heading,
                           t.has_tp, t.tpx, t.tpy, 1 + std::max(n.x.tf_loops, (i64)0), n.x.tf_remaining);
    add_live_task(c, side, std::move(task));
    timerfire_step(c, side, last_added(c, side), 0.0);
}

// engine.tasks.core.effect_with_tasks (CEffectTask with sub-tasks): a TimerState of kind "effect"
static void do_effect(Ctx& c, const TaskNode& n, TCtx& t) {
    const NodeExt3& x = n.x;
    double d = x.fx_has_duration ? x.fx_duration : 0.0;
    double rot = 0.0;
    if (x.fx_use_direction) {
        double dx, dy;
        fire_direction(t, &dx, &dy);
        rot = f32(rad_to_deg_f(wrap_0_2pi(atan2_f(f32(dy), f32(dx)))) + 90.0);
    }
    double vx, vy;
    vector_from_angle(f32(f32(rot) + f32(-90.0)), &vx, &vy);
    double h = std::atan2(vx, -vy);
    double px = t.ox, py = t.oy;
    std::vector<int> all;
    for (int i = 0; i < (int)n.children.size(); i++) all.push_back(i);
    Task task = make_timer(c, n, t, TK_EFFECT, d, std::move(all), px, py, true, h, true, px, py, 1, d);
    LiveTask& l = task.l;
    l.has_child_dir = true;
    l.cdx = vx;
    l.cdy = vy;
    l.cdh = h;
    l.has_effect = true;
    l.e_has_duration = x.fx_has_duration;
    l.e_anim_t = 0.0;
    l.e_loops = x.fx_loops;
    l.e_has_stage = x.fx_has_stage;
    l.e_stage = x.fx_stage;
    l.e_has_anim_end = x.fx_has_stage;
    l.e_anim_end = x.fx_anim_end;
    add_live_task(c, *t.side, std::move(task));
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

// CMultiFireTask::FireAt @0x100417c10 / FireShots @0x100417dc4 (engine.tasks.core.multi_fire)
static void do_multifire(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 n0 = n.fire_count;
    i64 cnt = n0;  // Mod.FireCount: identity without modifiers
    if (cnt <= 0) return;
    double inc_deg = f32(n.angle_increment);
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
        if (n.x.shot_delay > 0.0 && i > 0) {
            // ShotDelay: shot i runs i * ShotDelay later from a live "timer" (the burst's own context: its target,
            // target point and hit row, not the acquired target; no "dir", so the children use the heading)
            Task tk = make_timer(c, n, t, TK_TIMER, f32(n.x.shot_delay * (double)i), idx, sx, sy, true, h, t.has_tp,
                                 t.tpx, t.tpy, 1, 0.0);
            add_live_task(c, side, std::move(tk));
            gdeg = f32(gdeg + f32(inc_deg * (double)(i64)idx.size()));
            continue;
        }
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

// ------------------------------------------------------------------------------------------------------------
// ChainTasks (engine.tasks.core: chain_tasks, _chain_path, _chain_noise, _chain_attack, live_chain)
// ------------------------------------------------------------------------------------------------------------

static const float CHAIN_NODE_DELAY = 0.05f;  // CChainWeaponTask::Process @0x1003a181e (strict >)
static const float CHAIN_LINGER = 0.65f;      // FireAt @0x1003a1686 (0x3f266666)
static const float CHAIN_NOISE_D2 = 200.0f;   // ProduceNoise @0x1003a10f2

// ProduceNoise @0x1003a10a4: 2 x 2 tower-RNG steps when |end - start|^2 >= 200 (a removed tower draws nothing)
static void chain_noise(Ctx& c, LiveTask& st, TCtx& t, i64 lines, double sx, double sy, double ex, double ey) {
    float dx = F(F((float)ex) - F((float)sx));
    float dy = F(F((float)ey) - F((float)sy));
    if (!(CHAIN_NOISE_D2 > F(F(dx * dx) + F(dy * dy))) && tctx_tower(t)) {
        i64 r;
        for (int k = 0; k < 4; k++) tower_rng_next(c, t, &r);
    }
    if (lines == (i64)st.lines.size()) st.lines.emplace_back(ex, ey);
    else st.lines[(size_t)lines] = std::make_pair(ex, ey);
}

// Path @0x1003a124a; node = index into st.nodes (-1 = none, from FireAt at pos)
static void chain_path(Ctx& c, LiveTask& st, const TaskNode& n, TCtx& t, i64 row, i64 node, double px, double py) {
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 bid = b.id[row];
    double bx = f32((double)b.x[row]), by = f32((double)b.y[row]);
    if (std::find(st.lit.begin(), st.lit.end(), bid) == st.lit.end()) {
        AoeChange ch{row, bid, bx, by};
        run_children(c, n, t, nullptr, aoe_change, &ch);
        if (!c.d.bloons[b.type_idx[row]].is_moab) ring_add(b, row, st.chain_id);
        st.lit.push_back(bid);
    }
    i64 jumps = node >= 0 ? st.nodes[(size_t)node].jumps : n.x.num_jumps;
    if (jumps < 0) return;
    i64 lines;
    if (node >= 0) {
        lines = st.nodes[(size_t)node].lines;
    } else {
        lines = (i64)st.lines.size();
        chain_noise(c, st, t, lines, px, py, bx, by);
    }
    ChainNode cn;
    cn.timer = 0.0;
    cn.jumps = jumps;
    cn.x = bx;
    cn.y = by;
    cn.lines = lines;
    st.nodes.push_back(cn);
}

// Attack @0x1003a0dcc under the firing weapon's filter (engine.tasks.core._chain_weapon_filter)
static void chain_attack(Ctx& c, Task& task, const TaskNode& n, TCtx& t, size_t node) {
    LiveTask& st = task.l;
    if (!st.owner_tower) {
        task.alive = false;
        return;
    }
    Side& side = *t.side;
    Bloons& b = side.bloons;
    const WeaponSpec* w = nullptr;
    if (st.spec >= 0 && st.spec < (int)c.d.specs.size() && c.d.specs[st.spec]) w = c.d.specs[st.spec]->weapon(st.ref_slot);
    bool ug_ok = w ? w->can_target_underground : false;
    std::vector<i64> rows;
    rows_in_range(c.d, side, st.nodes[node].x, st.nodes[node].y, n.x.chain_cutoff, t.can_hit_camo, ug_ok, &rows);
    i64 best = -1;
    for (i64 r : rows) {
        if (w && w->filter.active && !filter_accepts(b, r, w->filter)) continue;
        i64 bid = b.id[r];
        if (std::find(st.lit.begin(), st.lit.end(), bid) != st.lit.end()) continue;
        if (b.hit_ring.st[r] && contains_i64(b.hit_ring.v[r], st.chain_id)) continue;
        best = r;
    }
    if (best < 0) return;
    double ex = f32((double)b.x[best]), ey = f32((double)b.y[best]);
    i64 ln = st.nodes[node].lines;
    chain_noise(c, st, t, ln, st.lines[(size_t)ln].first, st.lines[(size_t)ln].second, ex, ey);
    for (i64 k = 0; k < n.x.num_jumps; k++) {
        st.nodes[node].jumps -= 1;
        chain_path(c, st, n, t, best, (i64)node, 0.0, 0.0);
    }
}

// CChainWeaponTask::FireAt @0x1003a1632
static void do_chain(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 row = -1;
    if (t.has_row) row = t.hit_row;
    else if (t.has_target) row = b.row_of(t.target_bloon);
    if (row < 0 || !b.alive[row]) return;
    Task task;
    task.kind = TK_CHAIN;
    LiveTask& st = task.l;
    live_head(c, t, st, n);  // id = new_id()
    st.ox = f32(t.ox);
    st.oy = f32(t.oy);
    st.chain_id = c.s.new_id();
    st.cstate = 0;
    st.linger = (double)CHAIN_LINGER;
    st.remove_on_round_end = false;
    for (i64 k = 0; k < n.num_persists; k++) chain_path(c, st, n, t, row, -1, st.ox, st.oy);
    add_live_task(c, side, std::move(task));
}

static void live_chain(Ctx& c, Side& side, Task& task) {
    LiveTask& st = task.l;
    if (st.cstate == 1) {
        st.linger = (double)F(F((float)st.linger) - F(DT_F));
        if (0.0f >= F((float)st.linger)) task.alive = false;
        return;
    }
    const TaskNode& n = *st.node;
    TCtx t = ctx_from_live(side, st);
    size_t i = 0;
    while (i < st.nodes.size()) {
        st.nodes[i].timer = (double)F(F(DT_F) + F((float)st.nodes[i].timer));
        if ((float)st.nodes[i].timer > CHAIN_NODE_DELAY) {
            chain_attack(c, task, n, t, i);
            st.nodes.erase(st.nodes.begin() + (long)i);
            if (!task.alive) return;
            continue;
        }
        i++;
    }
    if (st.nodes.empty()) st.cstate = 1;
}

// ------------------------------------------------------------------------------------------------------------
// RandomFire (engine.tasks.core: random_fire, _random_fire_sub_tasks, _random_point, live_random_fire)
// ------------------------------------------------------------------------------------------------------------

static const float LEHMER_UNIT = 4.656612873077393e-10f;  // @0x100b15710
static inline i64 lehmer16807_next(i64 x) { return (i64)(((u64)x * 16807ull) % 2147483647ull); }
static inline float lehmer_u(LiveTask& rf) {
    rf.lehmer = lehmer16807_next(rf.lehmer);
    return F(F((float)rf.lehmer) * LEHMER_UNIT);
}
// MATHS::lerp @0x1007db145: a + (b - a) * t (float32)
static inline float lerp_f(float a, float b, float t) { return F(F(F(b - a) * t) + a); }

// GenerateRandomPoint @0x10041beca
static void random_point(LiveTask& rf, float max_r, const NodeExt3& x, float* ox, float* oy) {
    float ang = lerp_f(0.0f, 359.0f, lehmer_u(rf));
    float base;
    if (rf.full_range) {
        base = max_r;
    } else {
        rf.lehmer = lehmer16807_next(rf.lehmer);
        i64 m = f2i(max_r);
        base = m > 0 ? F((float)(rf.lehmer % m)) : 0.0f;
    }
    float r = F(base + (float)x.rf_min_range);
    float rad = F(F(ang * (float)PI_F) / 180.0f);
    float rr = F((float)std::sqrt((double)F(r * r)));
    *ox = F(F((float)std::cos((double)rad)) * rr);
    *oy = F(F((float)std::sin((double)rad)) * rr);
}

// engine.tasks.core._find_nearest_path (CPathManager::FindNearestPath @0x100241e8c, tolerance 15, underground
// segments skipped; routes in start-node order); false = none within the tolerance
static bool find_nearest_path(const Side& side, float px, float py, double* hx, double* hy) {
    const MapSide* ms = side.ms;
    if (!ms) return false;
    std::vector<i64> nodes = ms->route_nodes;
    std::sort(nodes.begin(), nodes.end());
    float best_tol = 15.0f;
    bool found = false;
    for (i64 node : nodes) {
        const Route* rt = ms->route(node);
        if (!rt) continue;
        size_t n = rt->cum.size();
        if (rt->lxs.size() != n) continue;  // (never: static.py packs the local points)
        float best_d2 = 3.4028234663852886e38f;
        bool has_along = false;
        float along = 0.0f;
        for (size_t i = 0; i + 1 < n; i++) {
            float c0 = rt->cum[i], c1 = rt->cum[i + 1];
            if (c1 == c0 && (rt->lxs[i] != rt->lxs[i + 1] || rt->lys[i] != rt->lys[i + 1])) continue;  // teleport gap
            bool ug = false;
            for (auto& iv : rt->ug) {
                if (rt->ug_left_open ? (c0 > iv.first && c0 <= iv.second) : (c0 >= iv.first && c0 < iv.second)) {
                    ug = true;
                    break;
                }
            }
            if (ug) continue;
            float ax = rt->lxs[i], ay = rt->lys[i], bx = rt->lxs[i + 1], by = rt->lys[i + 1];
            float dx = F(bx - ax), dy = F(by - ay);
            float ll = F(F(dx * dx) + F(dy * dy));
            float tt = ll == 0.0f ? 0.0f : F(F(F(F(px - ax) * dx) + F(F(py - ay) * dy)) / ll);
            tt = std::min(std::max(tt, 0.0f), 1.0f);  // Python min(max(t, 0), 1) (t finite here)
            float cx = F(ax + F(dx * tt)), cy = F(ay + F(dy * tt));
            float ex = F(cx - px), ey = F(cy - py);
            float d2 = F(F(ex * ex) + F(ey * ey));
            if (best_d2 >= d2) {
                best_d2 = d2;
                float seg = F((float)std::sqrt((double)ll));
                float qx = F(cx - ax), qy = F(cy - ay);
                float part = F((float)std::sqrt((double)F(F(qx * qx) + F(qy * qy))));
                float frac = seg != 0.0f ? F(part / seg) : 0.0f;
                along = lerp_f(c0, c1, frac);
                has_along = true;
            }
        }
        if (!has_along) continue;
        float dist = F((float)std::sqrt((double)best_d2));
        if (best_tol > dist) {
            best_tol = dist;
            float wx, wy;
            bool u;
            route_point(*rt, along, &wx, &wy, &u);  // RuntimeRoute.position_at
            *hx = (double)wx;
            *hy = (double)wy;
            found = true;
        }
    }
    return found;
}

// bloonsim.rng.Stream.randbelow on the match stream `name` (uniform, rejection)
static i64 stream_randbelow(State& s, int name, u64 n) {
    u64 rem = (u64)(((unsigned __int128)1 << 64) % n);
    unsigned __int128 limit = ((unsigned __int128)1 << 64) - rem;
    for (;;) {
        u64 v = stream_next_u64(s, name);
        if ((unsigned __int128)v < limit) return (i64)(v % n);
    }
}

static int k_prev_target_pos() {
    static int k = -1;
    if (k < 0) k = intern("prev_target_pos");
    return k;
}

// FireSubTasks @0x10041c10a (the placement search is refused by the spec compiler)
static void random_fire_sub_tasks(Ctx& c, const TaskNode& n, TCtx& t, LiveTask& rf, double orx, double ory) {
    const NodeExt3& x = n.x;
    float rng = (float)x.rf_range;  // UseRangeModifier: identity without modifiers
    float max_r = F(rng + -15.0f);
    float ox = (float)orx, oy = (float)ory;
    float offx, offy;
    random_point(rf, max_r, x, &offx, &offy);
    if (rf.path_only) {
        Side& side = *t.side;
        double hx = 0, hy = 0;
        bool hit = find_nearest_path(side, F(offx + ox), F(offy + oy), &hx, &hy);
        int tries = 1;
        while (!hit && tries <= 101) {
            random_point(rf, max_r, x, &offx, &offy);
            hit = find_nearest_path(side, F(offx + ox), F(offy + oy), &hx, &hy);
            tries++;
        }
        Tower* tw = tctx_tower(t);
        if (hit) {
            offx = F(F((float)hx) - ox);
            offy = F(F((float)hy) - oy);
            if (tw) dset(tw->flags, k_prev_target_pos(), Val::tuple({Val::fl((double)offx), Val::fl((double)offy)}));
        } else {
            const Val* prev = tw ? dget(tw->flags, k_prev_target_pos()) : nullptr;
            if (prev && prev->l.size() == 2 && F((float)val_num(&prev->l[0], 0.0)) != -1.0f) {
                int name = intern("side" + std::to_string(side.index) + ".libc_rand");
                i64 jx = stream_randbelow(c.s, name, 10) - 5;  // rand() % 10 - 5 (@0x10041c3aa)
                i64 jy = stream_randbelow(c.s, name, 10) - 5;
                offx = F(F((float)val_num(&prev->l[0], 0.0)) + (float)jx);
                offy = F(F((float)val_num(&prev->l[1], 0.0)) + (float)jy);
            }
        }
    }
    double px = (double)F(ox + offx), py = (double)F(oy + offy);
    struct Ch {
        double ox, oy, px, py;
        bool has_h;
        double h;
        bool has_tb;
        i64 tb;
        bool weapon_origin;
        double dx, dy;
    } ch{(double)ox, (double)oy, px, py, false, 0.0, rf.rf_has_tb, rf.rf_tb, x.rf_target_is_origin, (double)offx,
         (double)offy};
    if (!ch.weapon_origin) {
        if (px != (double)ox || py != (double)oy) {
            ch.has_h = true;
            ch.h = heading_to((double)ox, (double)oy, px, py);
        } else {
            ch.has_h = t.has_heading;
            ch.h = t.heading;
        }
    }
    auto change = [](TCtx& ct, const void* a) {
        const Ch* q = (const Ch*)a;
        ct.has_tp = true;
        ct.tpx = q->px;
        ct.tpy = q->py;
        ct.has_target = q->has_tb;
        ct.target_bloon = q->tb;
        if (q->weapon_origin) {
            ct.ox = q->px;
            ct.oy = q->py;
        } else {
            ct.ox = q->ox;
            ct.oy = q->oy;
            ct.has_heading = q->has_h;
            ct.heading = q->h;
            // [tv2-farm] FireAt(origin, dir = the random offset itself)
            // (a None heading: fire_direction falls back to the unit vector of heading 0, as in Python)
            ct.has_dir = true;
            ct.dir_x = q->dx;
            ct.dir_y = q->dy;
            ct.dir_h = q->h;
        }
    };
    run_children(c, n, t, nullptr, change, &ch);
}

// CRandomFireTask::FireAt @0x10041bfe8
static void do_random_fire(Ctx& c, const TaskNode& n, TCtx& t) {
    const NodeExt3& x = n.x;
    i64 seed;
    if (!tower_rng_next(c, t, &seed)) seed = 1;
    Task task;
    task.kind = TK_RANDOMFIRE;
    LiveTask& rf = task.l;
    rf.lehmer = seed + (seed < 1 ? 1 : 0);
    rf.path_only = x.rf_path_only;
    rf.place_only = x.rf_place_only;
    rf.full_range = x.rf_full_range;
    rf.rf_has_tb = t.has_target;
    rf.rf_tb = t.target_bloon;
    float wait = lerp_f((float)x.rf_wait0, (float)x.rf_wait1, lehmer_u(rf));
    if (rf.full_range && rf.path_only) rf.full_range = false;
    double orx = t.ox, ory = t.oy;
    if (0.0f >= wait) {
        random_fire_sub_tasks(c, n, t, rf, orx, ory);
        return;
    }
    live_head(c, t, rf, n);
    rf.ox = orx;
    rf.oy = ory;
    rf.wait = (double)wait;
    rf.has_target = t.has_target;
    rf.target_bloon = t.target_bloon;
    rf.remove_on_round_end = false;
    add_live_task(c, *t.side, std::move(task));
}

// CRandomFireTask::Process @0x10041c562
static void live_random_fire(Ctx& c, Side& side, Task& task) {
    LiveTask& st = task.l;
    if (F((float)st.wait) > 0.0f) {
        st.wait = (double)F(F((float)st.wait) - DT_F);
        if (0.0f >= F((float)st.wait)) {
            Tower* tw = st.owner_tower ? side.tower(st.owner_tower) : nullptr;
            if (tw) {
                st.ox = tw->x;
                st.oy = tw->y;
            }
        }
        return;
    }
    TCtx t = ctx_from_live(side, st);
    t.has_target = st.has_target;
    t.target_bloon = st.target_bloon;
    random_fire_sub_tasks(c, *st.node, t, st, st.ox, st.oy);
    task.alive = false;
}

// ------------------------------------------------------------------------------------------------------------
// RayIntersect (engine.tasks.core.ray_intersect, model "binary_geometry")
// ------------------------------------------------------------------------------------------------------------

static void do_ray(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    double ox = t.ox, oy = t.oy;
    bool has_h = t.has_heading;
    double h = t.heading;
    if (!has_h && t.has_tp) {
        h = std::atan2(t.tpx - ox, -(t.tpy - oy));
        has_h = true;
    }
    if (!has_h) return;
    double dx = std::sin(h), dy = -std::cos(h);
    const WeaponSpec* w = nullptr;
    if (t.spec >= 0 && t.spec < (int)c.d.specs.size() && c.d.specs[t.spec]) w = c.d.specs[t.spec]->weapon(t.ref_slot);
    double rr = w ? n.x.ray_range : 0.0;
    if (w && tctx_tower(t)) rr = w->target_range;  // weapons.weapon_range (no modifiers)
    std::vector<i64> rows;
    rows_in_range(c.d, side, ox, oy, rr, true, false, &rows);
    if (rows.empty()) return;
    Bloons& b = side.bloons;
    double ex = ox + dx * rr, ey = oy + dy * rr;
    // projectiles._segment_hits (float32)
    float ax = F((float)ox), ay = F((float)oy), bx = F((float)ex), by = F((float)ey);
    float sdx = F(bx - ax), sdy = F(by - ay);
    float ll = F(F(sdx * sdx) + F(sdy * sdy));
    std::vector<i64> hit;
    for (i64 r : rows) {
        int ti = (int)b.type_idx[r];
        const BloonType& bt = c.d.bloons[ti];
        float rad;
        const SpriteScene* bb = sprite_bounds(c.d, ti, (double)b.health[r], (double)b.max_health[r]);
        if (bb) {
            double y = (double)b.y[r];
            double off = bt.is_moab ? -20.0 : -3.0;  // engine.bloons.ray_radius
            rad = (float)f32(f32(f32(y + bb->b[3]) - f32(y + bb->b[1])) + off);
        } else {
            rad = bt.radius;
        }
        float px = b.x[r], py = b.y[r];
        bool in;
        if (ll == 0.0f) {
            float qx = F(px - ax), qy = F(py - ay);
            in = F(F(qx * qx) + F(qy * qy)) <= F(rad * rad);
        } else {
            float tt = F(F(F(F(px - ax) * sdx) + F(F(py - ay) * sdy)) / ll);
            tt = std::isnan(tt) ? tt : (tt < 0.0f ? 0.0f : (tt > 1.0f ? 1.0f : tt));
            float cx = F(ax + F(tt * sdx)), cy = F(ay + F(tt * sdy));
            float qx = F(px - cx), qy = F(py - cy);
            in = F(F(qx * qx) + F(qy * qy)) <= F(rad * rad);
        }
        if (in) hit.push_back(r);
    }
    for (i64 r : hit) {
        AoeChange ch{r, b.id[r], (double)b.x[r], (double)b.y[r]};
        run_children(c, n, t, nullptr, aoe_change, &ch);
    }
}

// ------------------------------------------------------------------------------------------------------------
// weapon control (engine.tasks.special: enable_weapon_slot, restore_ammo)
// ------------------------------------------------------------------------------------------------------------

static void do_enable_slot(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!tw) return;
    u64 slot = (u64)n.x.slot_index & 0xFFFFFFFFull;
    if (slot < (u64)tw->weapons.size() && tw->weapons[(size_t)slot].present)
        tw->weapons[(size_t)slot].enabled = n.x.enable;
}

static i64 ammo_cap(Ctx& c, const Tower& tw, size_t slot) {
    const WeaponSpec* w = spec_of(c.s, tw).weapon((i64)slot);
    return (w && w->has_total_ammo) ? w->total_ammo : -1;
}

static void do_restore_ammo(Ctx& c, const TaskNode& n, TCtx& t) {
    const NodeExt3& x = n.x;
    Tower* tw = tctx_tower(t);
    i64 amount = x.ammo_amount;
    if (!tw || amount == 0) return;  // Proxied: C++ towers are never aircraft
    std::vector<WeaponSt>& weps = tw->weapons;
    size_t nw = weps.size();
    auto restock = [](WeaponSt& ws, i64 a) {
        if (ws.has_ammo) ws.ammo += a;
    };
    if (x.has_slot_index) {
        u64 slot = (u64)x.slot_index & 0xFFFFFFFFull;
        if (slot < (u64)nw && weps[(size_t)slot].present) {
            WeaponSt& ws = weps[(size_t)slot];
            if ((ws.has_ammo ? ws.ammo : 0) < ammo_cap(c, *tw, (size_t)slot)) restock(ws, amount);
        }
        return;
    }
    size_t start = 0;
    for (size_t i = 0; i < nw; i++)
        if (weps[i].present && weps[i].enabled) { start = i; break; }
    if (!x.round_robin) {
        if (start < nw && weps[start].present) restock(weps[start], amount);
        return;
    }
    if (nw == 0) return;
    std::vector<bool> full(nw, false);
    size_t i = start;
    while (amount > 0) {
        WeaponSt& ws = weps[i];
        if (ws.present && (ws.has_ammo ? ws.ammo : 0) < ammo_cap(c, *tw, i)) {
            restock(ws, 1);
            amount -= 1;
        } else {
            full[i] = true;
        }
        i = (i + 1) % nw;
        if (std::all_of(full.begin(), full.end(), [](bool v) { return v; })) break;
    }
}

// ------------------------------------------------------------------------------------------------------------
// DamageSpread / TrapBloon (engine.tasks.core.damage_spread, engine.tasks.special.trap_bloon)
// ------------------------------------------------------------------------------------------------------------

// CDamageSpreadTask::FireAt @0x1006eb370 + ApplyDamageWave @0x1006eb594 (model "binary")
static void do_damage_spread(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    const Data& d = c.d;
    Bloons& b = side.bloons;
    double cx = f32(t.ox), cy = f32(t.oy);
    std::vector<i64> rows;
    rows_in_range(d, side, cx, cy, n.range, t.can_hit_camo, true, &rows);
    if (rows.size() > 1) {  // _strength_then_distance: rbe descending, then distance descending (stable)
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
    u64 pool = (u64)n.amount & 0xFFFFFFFFull;
    Tower* tw = tctx_tower(t);
    bool hs = tw != nullptr;
    i64 src = tw ? tw->id : 0;
    bool did = true;
    while (did && !rows.empty() && pool != 0) {
        did = false;
        for (i64 r : rows) {
            if (!b.alive[r]) continue;
            if (untouchable(b, r)) continue;
            float dmg;
            float pf = (float)pool;
            if (b.popped[r]) {
                int ti = (int)b.type_idx[r];
                const BloonType& bt = d.bloons[ti];
                if (ti == d.red_idx || bt.children.empty()) continue;
                float hp = (float)initial_health(d, bt.children[0], side.round.round, false, false);
                dmg = pf < hp ? pf : hp;  // Python min(hp, pool)
                apply_damage_f(c, side, r, (double)dmg, n.damage_type, false, hs, src);
                if (!(bt.status_immunity_bits & ST_MULTILAYER) && n.status)
                    apply_status(c, side, r, *n.status, hs, src, t.owner_player, false, -1);
            } else {
                float h = b.health[r];
                dmg = pf < h ? pf : h;
                apply_damage_f(c, side, r, (double)dmg, n.damage_type, false, hs, src);
            }
            pool = (u64)f2i(F(pf - dmg)) & 0xFFFFFFFFull;
            did = true;
            if (pool == 0) break;
        }
    }
}

// CTrapBloonTask::FireAt @0x10037e742 (a sold tower's trap: its projectile carries the GoneTower, which the bridge
// keeps on Python for status trees)
static void do_trap(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!t.has_row || !tw || !n.x.removes_bloon) return;
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 row = t.hit_row;
    if (!b.alive[row]) return;
    i64 rbe = c.d.bloons[b.type_idx[row]].rbe;
    if (tw->has_parent && side.tower(tw->parent_id)) side.stats.map_add(K2::pops_by_tower, tw->parent_id, Val::in(rbe));
    side.stats.map_add(K2::pops_by_tower, tw->id, Val::in(rbe));
    set_bloon_flags(b, row, BF_LOCKED, 0);
    static int k_plasma = intern("Plasma");
    apply_damage(c, side, row, f2i(F(F((float)rbe) * 2000.0f)), k_plasma, true, false, 0);
}

// engine.tasks.run_task: the fire-time registry. Every TaskType code here is compiled by bloonsim/fast/static.py
// (_node); a type without a case is refused there (SpecUnsupported "task:<type>"), so the default is unreachable.
// TODO(wave 2): TowerModifier (fs_modifiers.cpp), Collectable / bank (fs_collectables.cpp), LaunchAircraft
// (fs_aircraft.cpp), CreateTower (fs_subtowers.cpp). Package 3 still refuses (static.py): DamageSpread, TrapBloon,
// ChangeSubtaskEnabled, Sacrifice, BloonAdjustment / BoostReducer / PlayerDamage, BloonSpawnedEvent, RandomFire with
// OnlyTargetPlacementLocations.
void run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_COSMETIC: return;     // Effect / TextEffect / AddChildSprite / ParticleEffect without sub-tasks
        case TT_NOOP_STATUS: return;  // StatusEffect with an empty Status (upgrade placeholder)
        case TT_PROJECTILE: spawn_projectile(c, node, t); return;
        case TT_DAMAGE: do_damage(c, node, t); return;
        case TT_MULTIFIRE: do_multifire(c, node, t); return;
        case TT_AOE: do_aoe(c, node, t); return;
        case TT_STATUS: do_status_task(c, node, t); return;  // StatusEffect with a Status (fs_status.cpp)
        // package 3
        case TT_TIMERFIRE: do_timerfire(c, node, t); return;
        case TT_CHAIN: do_chain(c, node, t); return;
        case TT_RANDOMFIRE: do_random_fire(c, node, t); return;
        case TT_RAY: do_ray(c, node, t); return;
        case TT_ENABLE_SLOT: do_enable_slot(c, node, t); return;
        case TT_RESTORE_AMMO: do_restore_ammo(c, node, t); return;
        case TT_EFFECT_SUB: do_effect(c, node, t); return;
        case TT_DAMAGE_SPREAD: do_damage_spread(c, node, t); return;
        case TT_TRAP: do_trap(c, node, t); return;
        default: return;  // unreachable: refused by the spec compiler
    }
}

// ------------------------------------------------------------------------------------------------------------
// live tasks: phases TASKS / CLEAN_TARGETS, the round-end hook
// ------------------------------------------------------------------------------------------------------------

// engine.tasks.core._ctx_from_live: the context of a live task (no heading, no extra)
static TCtx ctx_from_live(Side& side, const LiveTask& l) {
    TCtx t;
    t.side = &side;
    t.owner_player = l.owner_player;
    if (l.owner_tower && side.tower(l.owner_tower)) {
        t.has_tower = true;
        t.tower_id = l.owner_tower;
    }
    t.has_slot = l.has_slot;
    t.weapon_slot = l.weapon_slot;
    t.ox = l.ox;
    t.oy = l.oy;
    t.spec = l.spec;
    t.ref_slot = l.ref_slot;
    t.path = l.path;
    t.can_hit_camo = l.can_hit_camo;
    return t;
}

// the children run of a TimerState (live_timer / _timerfire_step)
static void run_timer_children(Ctx& c, Side& side, LiveTask& l) {
    TCtx t = ctx_from_live(side, l);
    t.has_heading = l.has_heading;
    t.heading = l.heading;
    t.has_target = l.has_target;
    t.target_bloon = l.target_bloon;
    t.has_tp = l.has_tp;
    t.tpx = l.tpx;
    t.tpy = l.tpy;
    t.ug_ok = l.ug_ok;
    if (l.has_child_dir) {
        t.has_dir = true;
        t.dir_x = l.cdx;
        t.dir_y = l.cdy;
        t.dir_h = l.cdh;
    }
    if (l.has_hit) {
        i64 r = side.bloons.row_of(l.hit_bloon);
        if (r >= 0 && side.bloons.alive[r]) {
            t.has_row = true;
            t.hit_row = r;
        }
    }
    std::vector<int> idx = l.indices;  // (the task may be touched by the children)
    run_children(c, *l.node, t, &idx, nullptr, nullptr);
}

// engine.tasks.core.live_timer (MultiFire ShotDelay): count up, fire at elapsed >= delay
static void live_timer(Ctx& c, Side& side, Task& task) {
    LiveTask& l = task.l;
    l.elapsed = f32(l.elapsed + DT);
    if (l.elapsed < l.delay) return;
    run_timer_children(c, side, l);
    if (l.loops_left > 1) {
        l.loops_left -= 1;
        l.elapsed = f32(l.elapsed - l.delay);
    } else {
        task.alive = false;
    }
}

// engine.tasks.core.live_effect (CEffectTask::Process)
static void live_effect(Ctx& c, Side& side, Task& task) {
    if (!task.alive) return;
    LiveTask& l = task.l;
    if (l.e_has_anim_end && l.e_loops > 0) {
        l.e_anim_t = f32(l.e_anim_t + f32(f32(DT) * 1.0));
        if (l.e_anim_t >= l.e_anim_end) {
            l.e_loops -= 1;
            if (l.e_loops == 0) {
                l.elapsed = 0.0;
                timerfire_step(c, side, task, 0.0);  // Terminate: the sub-tasks fire
                return;
            }
            l.e_anim_t = 0.0;
            l.e_has_anim_end = l.e_has_stage;  // replayed with PlayTill(StageLength)
            l.e_anim_end = l.e_stage;
        }
    }
    if (l.e_has_duration) timerfire_step(c, side, task, DT);
}

// engine.tasks.core.live_aoe: AreaOfEffect Duration > 0 refires every tick until its duration ends
static void live_aoe(Ctx& c, Side& side, Task& task) {
    LiveTask& l = task.l;
    l.elapsed = f32(l.elapsed + DT);
    if (l.elapsed >= l.duration) {
        task.alive = false;
        return;
    }
    TCtx t = ctx_from_live(side, l);
    t.ug_ok = l.ug_ok;  // [pw-track]
    aoe_apply(c, *l.node, t, l.ox, l.oy);
}

// one live task's Process: the live-kind registry (engine.tasks.LIVE_PROCESSORS). Kinds the C++ engine does not
// model are refused by bloonsim/fast/bridge.py _task_reason.
// TODO(wave 2): "tower_modifier", "collectable", "sacrifice", ... (one TaskKind each)
static void process_live(Ctx& c, Side& side, Task& task) {
    switch (task.kind) {
        case TK_PROJECTILE: process_projectile(c, side, task); return;
        case TK_TIMER: live_timer(c, side, task); return;
        case TK_TIMERFIRE: timerfire_step(c, side, task, DT); return;
        case TK_EFFECT: live_effect(c, side, task); return;
        case TK_AOE: live_aoe(c, side, task); return;
        case TK_CHAIN: live_chain(c, side, task); return;
        case TK_RANDOMFIRE: live_random_fire(c, side, task); return;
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
    const std::vector<float>& lut = side.ms->lut;  // bloons._route_lut (route_length_lut, NaN = no route)
    for (auto& t : side.tasks) {
        // the live dataclasses with a target_bloon: ProjectileState, TimerState, RandomFireState
        bool* has;
        i64 tb;
        if (t.kind == TK_PROJECTILE) {
            has = &t.p.has_target;
            tb = t.p.target_bloon;
        } else if (t.kind == TK_TIMER || t.kind == TK_TIMERFIRE || t.kind == TK_EFFECT || t.kind == TK_RANDOMFIRE) {
            has = &t.l.has_target;
            tb = t.l.target_bloon;
        } else {
            continue;
        }
        if (!*has) continue;
        i64 r = b.row_of(tb);
        // [verify1] CBloonManager::NullifyTargetIfInvalid @0x10010cb50: removed, marked popped, or at its path end
        if (r < 0 || !b.alive[r] || b.popped[r]) {
            *has = false;
            continue;
        }
        i64 rt = b.route[r];
        if (rt >= 0 && rt < (i64)lut.size() && (double)b.distance[r] >= (double)lut[(size_t)rt]) *has = false;
    }
}

// engine.tasks.on_round_end for a non-projectile live task: remove_on_round_end -> silent removal
static void live_on_round_end(Task& t) {
    if (t.l.remove_on_round_end) t.alive = false;
}

void tasks_on_round_end(Ctx& c, int slot) {
    Side& side = c.s.sides[slot];
    size_t n = side.tasks.size(), np = side.pending_tasks.size();
    for (size_t i = 0; i < n; i++) {
        Task& t = side.tasks[i];
        if (!t.alive) continue;
        if (t.kind == TK_PROJECTILE) on_round_ended(c, side, t);
        else live_on_round_end(t);
    }
    for (size_t i = 0; i < np; i++) {
        Task& t = side.pending_tasks[i];
        if (!t.alive) continue;
        if (t.kind == TK_PROJECTILE) on_round_ended(c, side, t);
        else live_on_round_end(t);
    }
}

}  // namespace fs
