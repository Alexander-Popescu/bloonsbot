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

bool is_frozen(const Data& d, const Bloons& b, i64 row) {  // Ice or AbsoluteZero (a CIceStatusEffect)
    (void)d;
    return (status_bits_of(b, row) & ST_ICE_CLASS) != 0;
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

Tower* tctx_tower(TCtx& t) {
    if (t.ptower) return t.ptower;  // [package 8] the transient power tower
    if (t.tower_ptr) return t.tower_ptr;  // a removed user tower (RandomFire)
    return t.has_tower ? t.side->tower(t.tower_id) : nullptr;
}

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
    // [C4b] one context reused across the children: copy-assigning `t` keeps the path buffer's capacity, so a child
    // costs no allocation (each child still starts from a fresh copy of `t`)
    TCtx ct;
    LentBuffer<int> ct_path(ct.path);  // [C10-6] the path buffer from the scratch pool (one allocation per call before)
    ct.path.reserve(t.path.size() + 1);
    auto one = [&](int i) {
        if (contains(task.disabled, i) || i < 0 || i >= (int)task.children.size()) return;
        ct = t;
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

// engine.tasks.core._aoe_rows + _aoe_apply at the centre (cx, cy)
static void aoe_apply(Ctx& c, const TaskNode& n, TCtx& t, double cx, double cy) {
    Side& side = *t.side;
    const Data& d = c.d;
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
        if (w && w->filter.active && !rows.empty()) {  // [C4b] in-place stable filter
            size_t wq = 0;
            for (size_t k = 0; k < rows.size(); k++)
                if (filter_accepts(b, rows[k], w->filter)) rows[wq++] = rows[k];
            rows.resize(wq);
        }
    }
    if (!rows.empty()) {
        if (!n.can_hit_lead) {  // [C4b] in-place stable filter
            size_t wq = 0;
            for (size_t k = 0; k < rows.size(); k++)
                if (!d.bloons[b.type_idx[rows[k]]].is_lead) rows[wq++] = rows[k];
            rows.resize(wq);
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
    Scratch<i64> ids_s;  // [C4b] a lease (the children may lease their own)
    std::vector<i64>& ids = *ids_s;
    for (i64 r : rows) ids.push_back(b.id[r]);
    Scratch<int> one_s;  // [C10-6] a lease: the one-index list without an allocation per child index
    std::vector<int>& one = *one_s;
    for (int j = 0; j < (int)n.children.size(); j++) {
        if (contains(n.disabled, j)) continue;
        one.assign(1, j);  // [C4b] one per child index, not per bloon
        for (i64 bid : ids) {
            i64 r = side.bloons.row_of(bid);
            if (r < 0) continue;
            AoeChange ch{r, bid, cx, cy};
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
    l.snap = t.snap;  // modifier_snapshot=tctx.modifier_snapshot
    // [package 8] spec=None if tctx.ref else task: a power weapon fired without a reference embeds the TaskSpec
    if (t.spec >= 0 && t.spec < (int)c.d.specs.size() && c.d.specs[t.spec]) {
        const WeaponSpec* w = c.d.specs[t.spec]->weapon(t.ref_slot);
        if (w && w->noref) l.emb = n.obj;
    }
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
        task.l.make();  // [C10-6]
        LiveTask& l = *task.l;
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
    task.l.make();  // [C10-6]
    LiveTask& l = *task.l;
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
    LiveTask& l = *task.l;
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
    LiveTask& l = *task.l;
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
    // [ida-proj] FireAt 0x100417d71-0x100417d86: a popped target is nulled before FireShots, so the shots,
    // AimOffsetsAtTarget and the ShotDelay shots get no bloon (engine.tasks.core.multi_fire)
    TCtx tn;
    TCtx* tp = &t;
    {
        i64 pr = t.has_row ? t.hit_row : (t.has_target ? b.row_of(t.target_bloon) : -1);
        if (pr >= 0 && b.popped[pr]) {
            tn = t;
            tn.has_target = false;
            tn.has_row = false;
            ex.has_target = false;
            ex.has_row = false;
            tp = &tn;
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
        bool has_tgt = tp->has_target;
        i64 tgt = tp->target_bloon;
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
            Task tk = make_timer(c, n, *tp, TK_TIMER, f32(n.x.shot_delay * (double)i), idx, sx, sy, true, h, t.has_tp,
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
    LiveTask& st = *task.l;
    if (!st.owner_tower) {
        task.alive = false;
        return;
    }
    Side& side = *t.side;
    Bloons& b = side.bloons;
    const WeaponSpec* w = nullptr;
    if (st.spec >= 0 && st.spec < (int)c.d.specs.size() && c.d.specs[st.spec]) w = c.d.specs[st.spec]->weapon(st.ref_slot);
    bool ug_ok = w ? w->can_target_underground : false;
    Scratch<i64> rows_s;  // [C4b] a lease (rows_in_range leases nothing of this type)
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, st.nodes[node].x, st.nodes[node].y, n.x.chain_cutoff, t.can_hit_camo, ug_ok, &rows);
    // the last row that passes (every test is pure): [C4b] walked from the back, the first that passes
    i64 best = -1;
    for (size_t k = rows.size(); k-- > 0;) {
        const i64 r = rows[k];
        if (w && w->filter.active && !filter_accepts(b, r, w->filter)) continue;
        i64 bid = b.id[r];
        if (std::find(st.lit.begin(), st.lit.end(), bid) != st.lit.end()) continue;
        if (b.hit_ring.st[r] && contains_i64(b.hit_ring.v[r], st.chain_id)) continue;
        best = r;
        break;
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
    task.l.make();  // [C10-6]
    LiveTask& st = *task.l;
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
    LiveTask& st = *task.l;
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
// RandomFire: ONE implementation, package 5's (fs_collectables.cpp random_fire / random_fire_sub_tasks /
// process_random_fire). Package 3 adds the OnlyTargetPathLocations search here: rf_path_search (engine.tasks.core
// _random_fire_sub_tasks path branch, _find_nearest_path), called by random_fire_sub_tasks.
// ------------------------------------------------------------------------------------------------------------

// MATHS::lerp @0x1007db145: a + (b - a) * t (float32)
static inline float lerp_f(float a, float b, float t) { return F(F(F(b - a) * t) + a); }

// numpy `np.float32 ** 2`: libm powf(x, 2.0f), which is NOT always the correctly rounded x * x (about 0.6% of
// inputs differ by one ulp). The exponent is volatile so LLVM cannot rewrite powf(x, 2) into a multiply.
static inline float np_square_pow(float x) {
    volatile float two = 2.0f;
    return powf(x, two);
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
                // Python: F32(F32(cx - ax) ** 2) (np.float32 power, see np_square_pow), not qx * qx
                float part = F((float)std::sqrt((double)F(np_square_pow(qx) + np_square_pow(qy))));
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

// the path branch of core._random_fire_sub_tasks (CRandomFireTask::FireSubTasks @0x10041c10a): up to 102 random
// points snapped to the nearest track point within 15 (redraw: the next random point); found -> the offset to it,
// kept in flags["prev_target_pos"]; none -> the previous one jittered by rand() % 10 - 5 (side libc_rand stream)
void rf_path_search(Ctx& c, TCtx& t, double ox, double oy, double* offx, double* offy,
                    void (*redraw)(void*, double*, double*), void* arg) {
    Side& side = *t.side;
    float fox = (float)ox, foy = (float)oy;
    double hx = 0, hy = 0;
    bool hit = find_nearest_path(side, F((float)*offx + fox), F((float)*offy + foy), &hx, &hy);
    int tries = 1;
    while (!hit && tries <= 101) {
        redraw(arg, offx, offy);
        hit = find_nearest_path(side, F((float)*offx + fox), F((float)*offy + foy), &hx, &hy);
        tries++;
    }
    Tower* tw = tctx_tower(t);
    if (hit) {
        *offx = (double)F(F((float)hx) - fox);
        *offy = (double)F(F((float)hy) - foy);
        // SetPreviousTargetPosition only when the firing weapon is not ManuallyFired (+0xf7, FireSubTasks @0x10041c10a): the
        // Spike Storm ability's spikes leave the remembered point alone
        const WeaponSpec* w = (tw && t.has_slot) ? spec_of(c.s, *tw).weapon(t.weapon_slot) : nullptr;
        if (tw && !(w && w->manually_fired))
            dset(tw->flags, k_prev_target_pos(), Val::tuple({Val::fl(*offx), Val::fl(*offy)}));
        return;
    }
    const Val* prev = tw ? dget(tw->flags, k_prev_target_pos()) : nullptr;
    if (prev && prev->l.size() == 2 && F((float)val_num(&prev->l[0], 0.0)) != -1.0f) {
        int name = intern("side" + std::to_string(side.index) + ".libc_rand");
        i64 jx = stream_randbelow(c.s, name, 10) - 5;  // rand() % 10 - 5 (@0x10041c3aa)
        i64 jy = stream_randbelow(c.s, name, 10) - 5;
        *offx = (double)F(F((float)val_num(&prev->l[0], 0.0)) + (float)jx);
        *offy = (double)F(F((float)val_num(&prev->l[1], 0.0)) + (float)jy);
    }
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
    if (w && tctx_tower(t)) rr = f32(mod_value(tctx_tower(t)->mods, KM::TargetRange, w->target_range));  // weapon_range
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

// [C8-5] engine.tasks.special.change_subtask_enabled (CChangeSubtaskEnabledTask::FireAt @0x1003b1440): on the firing
// tower's firing slot (the Support Chinook: the aircraft's slot 8, run as a crate's collect sub-task), cur =
// disabled_root_tasks(ws, spec slot), discard ToEnable, add ToDisable, ws.private["disabled_tasks"] = sorted(cur)
static void do_change_subtask(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!tw || !t.has_slot || t.weapon_slot < 0 || t.weapon_slot >= (i64)tw->weapons.size() ||
        !tw->weapons[(size_t)t.weapon_slot].present)
        return;
    const WeaponSpec* w = spec_of(c.s, *tw).weapon(t.weapon_slot);
    if (!w) return;
    WeaponSt& ws = tw->weapons[(size_t)t.weapon_slot];
    std::vector<int> cur = ws.has_disabled ? ws.disabled_tasks : w->disabled_tasks;
    for (int i : n.x.to_enable) cur.erase(std::remove(cur.begin(), cur.end(), i), cur.end());
    for (int i : n.x.to_disable) cur.push_back(i);
    std::sort(cur.begin(), cur.end());
    cur.erase(std::unique(cur.begin(), cur.end()), cur.end());
    std::vector<Val> vs;
    vs.reserve(cur.size());
    for (int i : cur) vs.push_back(Val::in(i));
    dset(ws.priv, K2::disabled_tasks, Val::list(std::move(vs)));
    ws.disabled_tasks = std::move(cur);
    ws.has_disabled = true;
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

// engine.tasks.core.remove_status_effect -> status.remove_status (Camo / Regen columns, CBloon::RemoveStatusEffect)
static void do_remove_status(Ctx& c, const TaskNode& n, TCtx& t) {
    if (!n.x.rs_bit || !t.has_row) return;
    Side& side = *t.side;
    if (!side.bloons.alive[t.hit_row]) return;
    remove_status_named(c, side, t.hit_row, (u64)n.x.rs_bit);
}

// ---- BloonSpawnedEvent (engine.tasks.special: bloon_spawned_event, live_spawn_event, on_bloon_spawned) ----

// CBloonSpawnedEventWeaponTask::FireAt @0x1003a00f4: a live "bloon_spawned_event" for Duration seconds (not ended by
// a sale: the bridge keeps a sold owner's task on Python, see bridge._live_reason)
static void do_spawn_event(Ctx& c, const TaskNode& n, TCtx& t) {
    Task task;
    task.kind = TK_SPAWN_EVENT;
    task.l.make();  // [C10-6]
    LiveTask& l = *task.l;
    live_head(c, t, l, n);
    l.remaining = f32(n.x.se_duration);
    l.count = -1;
    l.ox = 0.0;  // SpawnEventState.origin default (0, 0)
    l.oy = 0.0;
    l.remove_on_round_end = false;
    add_live_task(c, *t.side, std::move(task));
}

// CBloonSpawnedEventWeaponTask::Process @0x1003a0286
static void live_spawn_event(Task& task) {
    LiveTask& l = *task.l;
    l.remaining = f32(l.remaining - DT);
    if (0.0 >= l.remaining) task.alive = false;
}

// a StatusEffect child with AllowTimeRemainingOverride: {**params, "Duration": float(remaining)} (status_effect)
static void spawn_event_status(Ctx& c, const TaskNode& child, TCtx& t, double remaining) {
    if (!child.status || !t.has_row) return;
    Side& side = *t.side;
    if (!side.bloons.alive[t.hit_row]) return;
    if (child.filter.active && !filter_accepts(side.bloons, t.hit_row, child.filter)) return;
    static const int k_dur = intern("Duration");
    StatusSpec sp = *child.status;
    sp.permanent = remaining < 0;
    sp.duration = f32(remaining);
    for (auto* pp : {&sp.params, &sp.params_all}) {
        if (!*pp) continue;
        auto np = std::make_shared<StatusParams>(**pp);
        dset(np->d, k_dur, Val::fl(remaining));
        *pp = np;
    }
    Tower* tw = tctx_tower(t);
    apply_status(c, side, t.hit_row, sp, tw != nullptr, tw ? tw->id : 0, t.owner_player,
                 snap_flag(t.snap, KM::CanPopAllBloons, false), -1);
}

static TCtx ctx_from_live(Side& side, const LiveTask& l);

// CBloonManager::Add's CBloonSpawnedEvent -> CBloonSpawnedEventWeaponTask::HandleEvent @0x1003a0154, per live task
// (tasks then pending, as listed before the first handler runs); [package 8] a "status_on_spawn" power task in the
// same list runs powers_tower.status_task_on_spawn (fs_powers.cpp pw_status_on_spawn)
void on_bloon_spawned(Ctx& c, Side& side, i64 bid) {
    std::vector<Task*> subs;
    for (auto& tk : side.tasks)
        if ((tk.kind == TK_SPAWN_EVENT || tk.kind == TK_PW_STATUS) && tk.alive) subs.push_back(&tk);
    for (auto& tk : side.pending_tasks)
        if ((tk.kind == TK_SPAWN_EVENT || tk.kind == TK_PW_STATUS) && tk.alive) subs.push_back(&tk);
    for (Task* tp : subs) {
        if (tp->kind == TK_PW_STATUS) {
            pw_status_on_spawn(c, side, *tp, bid);
            continue;
        }
        LiveTask& l = *tp->l;
        l.count -= 1;
        i64 row = side.bloons.row_of(bid);
        const TaskNode& n = *l.node;
        if (row >= 0 && side.bloons.alive[row] && !side.bloons.popped[row] &&
            (!n.filter.active || filter_accepts(side.bloons, row, n.filter))) {
            TCtx t = ctx_from_live(side, l);
            t.ox = (double)side.bloons.x[row];
            t.oy = (double)side.bloons.y[row];
            t.has_row = true;
            t.hit_row = row;
            t.has_target = true;
            t.target_bloon = bid;
            for (int i = 0; i < (int)n.children.size(); i++) {
                TCtx ct = t;
                ct.path.push_back(i);
                const TaskNode& ch = n.children[i];
                if (ch.type == TT_STATUS && ch.status && ch.status->allow_override)
                    spawn_event_status(c, ch, ct, l.remaining);
                else
                    run_task(c, ch, ct);
            }
        }
        if (l.count == 0) tp->alive = false;
    }
}

// CTrapBloonTask::FireAt @0x10037e742 (engine.tasks.special.trap_bloon). [C8-4] A sold Engineer's trap: the user
// tower pointer stays set (@0x10037e754), the reference falls back to the projectile's private["gone_tower"] (a
// Bloons::gone index natively, written by fs_actions.cpp remove_tower); a GoneTower has no parent_id, so only its
// own pops_by_tower entry is bumped.
static void do_trap(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    int gidx = -1;
    if (!tw && t.proj_priv) {
        const Val* g = dget(*t.proj_priv, K2::gone_tower);
        if (g && g->t == Val::INT && g->i >= 0 && g->i < (i64)t.side->bloons.gone.size()) gidx = (int)g->i;
    }
    if (!t.has_row || (!tw && gidx < 0) || !n.x.removes_bloon) return;
    Side& side = *t.side;
    Bloons& b = side.bloons;
    i64 row = t.hit_row;
    if (!b.alive[row]) return;
    i64 rbe = c.d.bloons[b.type_idx[row]].rbe;
    if (tw) {
        if (tw->has_parent && side.tower(tw->parent_id))
            side.stats.map_add(K2::pops_by_tower, tw->parent_id, Val::in(rbe));
        side.stats.map_add(K2::pops_by_tower, tw->id, Val::in(rbe));
    } else {
        side.stats.map_add(K2::pops_by_tower, b.gone[(size_t)gidx].id, Val::in(rbe));
    }
    set_bloon_flags(b, row, BF_LOCKED, 0);
    static int k_plasma = intern("Plasma");
    apply_damage(c, side, row, f2i(F(F((float)rbe) * 2000.0f)), k_plasma, true, false, 0);
}

// ------------------------------------------------------------------------------------------------------------
// Sacrifice (engine.tasks.special: sacrifice, live_sacrifice, sacrifice_level, sacrifice_enable_weapons)
// ------------------------------------------------------------------------------------------------------------

static const i64 SAC_TH[5] = {0, 1500, 4000, 10000, 30000};  // SACRIFICE_THRESHOLDS (static.py checks them)
static double sac_till() { return f32(f32(1.5) + f32(-0.005)); }  // SACRIFICE_ANIM_TILL

static i64 sacrifice_level(i64 total) {
    for (int k = 4; k >= 0; k--)
        if (((u64)total & 0xFFFFFFFFull) > (u64)SAC_TH[k]) return k;
    return -1;
}

// engine.weapons.with_fire_modifiers (CWeapon::Fire 0x10036dc93-0x10036dcf8): every (period, {stat: (a, b)}) of
// ws.private["fire_modifiers"] with shots % period == 0 -> ModifierInstance(insertion_id 1 << 62, level 0,
// source "fire:slot<n>") inserted after the level <= 0 entries
ModSnap with_fire_modifiers(const ModSnap& snap, const WeaponSt& ws) {
    static const int k_fm = intern("fire_modifiers");
    const Val* fm = dget(ws.priv, k_fm);
    if (!fm || !fm->truthy()) return snap;
    ModList out;
    if (snap) out = *snap;
    for (const Val& e : fm->l) {
        if (e.l.size() != 2) continue;
        i64 period = e.l[0].t == Val::INT ? e.l[0].i : (i64)val_num(&e.l[0], 0.0);
        if (!period || ws.shots_this_round % period != 0) continue;
        auto vals = std::make_shared<ModValues>();
        for (const KV& kv : e.l[1].d) {
            ModPair p;
            p.stat = kv.k;
            p.a = kv.v.l.size() == 2 ? kv.v.l[0] : kv.v;
            p.b = kv.v.l.size() == 2 ? kv.v.l[1] : kv.v;
            p.flag = p.a.t == Val::BOOL || p.b.t == Val::BOOL;
            p.fa = val_num(&p.a, 0.0);
            p.fb = val_num(&p.b, 0.0);
            p.ba = p.a.truthy();
            p.bb = p.b.truthy();
            vals->pairs.push_back(std::move(p));
        }
        auto mi = std::make_shared<ModInst>();
        mi->iid = (i64)1 << 62;
        mi->level = 0;
        mi->source = "fire:slot" + std::to_string(ws.slot);
        mi->values = vals;
        size_t idx = 0;
        for (auto& m : out)
            if (m->level <= 0) idx++;
        out.insert(out.begin() + (long)idx, mi);
    }
    if (out.empty()) return nullptr;  // () (nothing due on an empty stack)
    return std::make_shared<const ModList>(std::move(out));
}

// CSacrificeTask::EnableWeapons @0x10048499c
static i64 sacrifice_enable_weapons(Tower& tw, const std::vector<i64>& totals) {
    std::vector<WeaponSt>& weps = tw.weapons;
    i64 bonus = 0;
    auto enable = [&](size_t i) {
        if (i < weps.size() && weps[i].present) weps[i].enabled = true;
    };
    for (int c = 0; c < 5; c++) {
        i64 k = sacrifice_level(totals[(size_t)c]);
        if (k >= 0) {
            enable((size_t)(10 + 5 * c + k));
            bonus += k + 1;
        }
    }
    enable(7);
    if (weps.size() > 19 && weps[19].present && weps[19].enabled) enable(18);
    static const int k_fm = intern("fire_modifiers"), k_sb = intern("sacrifice_bonus"), k_dmg = intern("Damage"),
                     k_rs = intern("removed_slots");
    if (weps.size() > 7 && weps[7].present) {
        // [(1, {"Damage": (1.0, float(f32(bonus)))})]: the per-fire modifier (CWeapon::AddFireCountModifier)
        Val pair = Val::tuple({Val::fl(1.0), Val::fl(f32((double)bonus))});
        Val vals = Val::dict({KV{k_dmg, pair}});
        dset(weps[7].priv, k_fm, Val::list({Val::tuple({Val::in(1), vals})}));
        dset(weps[7].priv, k_sb, Val::in(bonus));
    }
    if (weps.size() >= 10) {
        std::vector<i64> removed;
        if (const Val* r = dget(tw.flags, k_rs))
            for (auto& v : r->l) removed.push_back(v.i);
        for (size_t i = 9; i < weps.size(); i++) {
            if (weps[i].present && !weps[i].enabled) {
                weps[i] = WeaponSt();  // None (CWeaponSlot::RemoveWeapon)
                weps[i].present = false;
                if (!contains_i64(removed, (i64)i)) removed.push_back((i64)i);
            }
        }
        std::sort(removed.begin(), removed.end());
        dset(tw.flags, k_rs, Val::int_tuple(removed));
    }
    return bonus;
}

// CSacrificeTask::FireAt @0x100484556 (authoritative field: the sim never runs a spectator natively)
static void do_sacrifice(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!tw) return;
    Side& side = *t.side;
    for (auto& ws : tw->weapons)
        if (ws.present) ws.enabled = false;
    const WeaponSpec* w = t.has_slot ? spec_of(c.s, *tw).weapon(t.weapon_slot) : nullptr;
    double r = w ? f32(mod_value(tw->mods, KM::TargetRange, w->target_range)) : 0.0;  // weapon_range
    float r2 = F((float)r * (float)r);
    double cx = t.ox, cy = t.oy;
    std::vector<i64> totals(5, 0);
    static const int k_uns = intern("unsellable"), k_sold = intern("sold"), k_sac = intern("sacrificed"),
                     k_ev = intern("tower_sold"), k_tid = intern("tower_id"), k_value = intern("value");
    i64 self = tw->id;
    std::vector<i64> ids;
    for (auto& o : side.towers) ids.push_back(o.id);  // list(side.towers.values())
    for (i64 id : ids) {
        Tower* o = side.tower(id);
        if (!o || o->id == self || !(o->kind == K2::k_tower || o->kind == K2::k_subtower)) continue;
        const Val* u = dget(o->flags, k_uns);
        if (u && u->truthy()) continue;
        float dx = F((float)f32(o->x - cx)), dy = F((float)f32(o->y - cy));
        if (!(r2 > F(F(dx * dx) + F(dy * dy)))) continue;
        i64 cat = 3;
        for (auto& sc : n.x.sac_cats)
            if (sc.first == o->type_name) cat = sc.second;
        totals[(size_t)cat] = (i64)(((u64)totals[(size_t)cat] + (u64)(i64)o->total_spent) & 0xFFFFFFFFull);
        dset(o->flags, k_uns, Val::bo(true));
        const Val* s = dget(o->flags, k_sold);
        if (!(s && s->truthy())) {
            dset(o->flags, k_sold, Val::bo(true));  // CTowerManager::Process removes it after its own Process
            dset(o->flags, k_sac, Val::bo(true));
            Dict data;
            data.push_back(KV{k_tid, Val::in(o->id)});
            data.push_back(KV{K::type, Val::st(o->type_name)});
            data.push_back(KV{k_value, Val::in(0)});
            data.push_back(KV{k_sac, Val::bo(true)});
            c.emit(k_ev, (int)o->owner, (int)side.index, std::move(data));
        }
    }
    Task task;
    task.kind = TK_SACRIFICE;
    task.l.make();  // [C10-6]
    LiveTask& st = *task.l;
    st.id = c.s.new_id();
    st.owner_tower = self;
    st.owner_player = t.owner_player;
    st.totals = totals;
    st.elapsed = 0.0;
    st.remove_on_round_end = false;
    add_live_task(c, side, std::move(task));  // sacrifice_enable_delay "animation"
}

// CSacrificeTask::Process @0x100484bca
static void live_sacrifice(Ctx& c, Side& side, Task& task) {
    LiveTask& st = *task.l;
    Tower* tw = side.tower(st.owner_tower);
    if (!tw) {
        task.alive = false;
        return;
    }
    st.elapsed = f32(st.elapsed + f32(DT));
    if (st.elapsed < sac_till()) return;
    sacrifice_enable_weapons(*tw, st.totals);
    task.alive = false;
}

// ------------------------------------------------------------------------------------------------------------
// [sim-cobra] the Cobra's player-level tasks (engine.tasks.special 368-467; docs/simulator/NATIVE_GAPS_2026-10-22.md
// §4.2). Their effects are read elsewhere: flags["bloon_adjustment"] by fs_round.cpp tick_wave (the opponent's natural
// spawns), flags["boost_reducer"] by fs_match.cpp cooldown_of / fs_obs.cpp power_cooldown, send_unlock_reducers by
// fs_match.cpp do_send (given back by fs_subtowers.cpp on removal), the "player_damage" message by fs_match.cpp
// deliver_messages
// ------------------------------------------------------------------------------------------------------------

// CApplyBloonAdjustmentTask::FireAt (special.bloon_adjustment): flags["bloon_adjustment"] = int(get(.., 0)) + 1
static void do_bloon_adjustment(Ctx& c, const TaskNode& n, TCtx& t) {
    (void)c; (void)n;
    Tower* tw = tctx_tower(t);
    if (!tw) return;
    static const int k_ba = intern("bloon_adjustment");
    Val* v = dget_mut(tw->flags, k_ba);
    if (v && v->t == Val::INT) v->i += 1;
    else if (v) *v = Val::in((v->t == Val::BOOL ? (i64)v->b : 0) + 1);  // (the bridge admits only an int)
    else tw->flags.push_back(KV{k_ba, Val::in(1)});
    tw->flag_bloon_adjustment = true;
}

// CBoostReducerTask::FireAt (special.boost_reducer): Tower / Bloon -> flags["boost_reducer"][category] = f32(Amount)
// (a copy of the dict, the key kept in place); BloonRound -> once per tower flags["bloon_round_reducer"] = True and
// players[tower.owner].send_unlock_reducers += 1
static void do_boost_reducer(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!tw) return;
    const i64 b = n.x.br_kind;
    if (b == 1 || b == 2) {
        static const int k_br = intern("boost_reducer");
        const int cat = b == 1 ? K::Tower : K::Bloon;
        Val* r = dget_mut(tw->flags, k_br);
        if (r && r->t == Val::DICT) {
            dset(r->d, cat, Val::fl(n.x.br_amount));  // dict(red); red[cat] = ...: an existing key keeps its place
        } else {
            Dict d;  // dict(None or {})
            d.push_back(KV{cat, Val::fl(n.x.br_amount)});
            if (r) *r = Val::dict(std::move(d));
            else tw->flags.push_back(KV{k_br, Val::dict(std::move(d))});
        }
        tw->flag_boost_reducer = true;
    } else if (b == 4) {
        const Val* v = dget(tw->flags, KS::bloon_round_reducer);
        if (v && v->truthy()) return;
        dset_bo(tw->flags, KS::bloon_round_reducer, true);
        c.s.players[(size_t)tw->owner].send_unlock_reducers += 1;
    }
}

// special.player_damage_amount: CApplyPlayerDamageTask::FireAt 0x1006979a2-0x1006979e6 (unsigned compares)
static i64 player_damage_amount(i64 lives, i64 amount, i64 min_health) {
    const u64 m32 = 0xFFFFFFFFull;
    if (((u64)lives & m32) <= ((u64)min_health & m32)) return 0;
    i64 a = (i64)((u64)amount & m32);
    if (((u64)(lives - a) & m32) < ((u64)min_health & m32)) a = lives - min_health;
    a = (i64)((u64)a & m32);
    if (a >= (1LL << 31)) a -= (1LL << 32);
    return a > 0 ? a : 0;
}

// the victim's CGame::ApplyPlayerDamage with the amount recomputed from its real lives (special._apply_player_damage;
// fs_match.cpp deliver_messages, the "player_damage" handler)
void apply_player_damage(Ctx& c, i64 victim, i64 amount, i64 min_health) {
    i64 a = player_damage_amount(c.s.players[(size_t)victim].lives, amount, min_health);
    if (a > 0) lose_lives(c, victim, a);
}

// CApplyPlayerDamageTask::FireAt (special.player_damage): CanSendBloons -> a = player_damage_amount(the opponent's
// lives as this client knows them: synced_opponent_lives, else their lives); a > 0: sub-task 0 (the lives crate,
// LivesRange (a, a)) and the "player_damage" message (UnknownsConfig.player_damage_victim_timing "network", the only
// value the bridge runs); else sub-task 1 (the cash crate). The child runs through run_task (no DisabledTasks test)
static void do_player_damage(Ctx& c, const TaskNode& n, TCtx& t) {
    const i64 amt = n.x.pd_amount, mh = n.x.pd_min_health;
    size_t idx = 0;
    TCtx ct = t;
    if (c.d.rules.can_send_bloons) {
        const Player& me = c.s.players[(size_t)t.owner_player];
        const i64 seen = me.has_sync_lives ? me.synced_lives : c.s.players[(size_t)(1 - t.owner_player)].lives;
        const i64 a = player_damage_amount(seen, amt, mh);
        idx = a > 0 ? 0 : 1;
        if (a > 0) {
            // extra["lives_range_override"] = (float(a), float(a)): the lives crate's LivesRange (fs_collectables.cpp
            // fire_collectable f32's it at the read; sim-lives-native)
            ct.has_lives_range_override = true;
            ct.lives_range_override_lo = ct.lives_range_override_hi = (double)a;
            static const int k_pd = intern("player_damage"), k_mh = intern("min_health");
            Dict pl;
            pl.push_back(KV{K::amount, Val::in(amt)});
            pl.push_back(KV{k_mh, Val::in(mh)});
            post(c, t.owner_player, k_pd, std::move(pl));
        }
    }
    if (idx < n.children.size()) {
        ct.path.push_back((int)idx);
        run_task(c, n.children[idx], ct);
    }
}

// ---- Cobra x/4 Misdirection (engine.tasks.special transfer_game / live_transfer_game; docs/simulator/ida/misdirection.md)
static const u64 TRANSFER_STRIP = 0xFFFFFFFFFFFFF3FFull;  // RemoveStatusEffect(~0xc00): all but Regen / Camo

static bool field_left(const Side& side) {
    static const int k_left = intern("left");
    return side.map_side == k_left;
}
// special._path_start: the first (screen) point of the field's natural path
static void transfer_path_start(Side& side, double* x, double* y) {
    const Route* r = side.ms->route(natural_spawn_node(side));
    *x = (double)r->xs[0];
    *y = (double)r->ys[0];
}
static void transfer_set_local(Side& side, i64 row, double wx, double wy) {  // special._set_local
    float ox, oy;
    field_origin(side, &ox, &oy);
    side.bloons.x[row] = F(f32(wx - (double)ox));
    side.bloons.y[row] = F(f32(wy - (double)oy));
    grid_mark_moved(side.grid, row);
}
// special._transfer_step: d = q - p, dir = d / sqrtf(|d|^2) ((1, 1) at length 0), p + step * dir
static void transfer_step(double px, double py, double qx, double qy, double step, double* nx, double* ny, double* ux,
                          double* uy) {
    const double dx = f32(qx - px), dy = f32(qy - py);
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) ln = 1.0;
    *ux = f32(dx / ln);
    *uy = f32(dy / ln);
    *nx = f32(px + f32(step * *ux));
    *ny = f32(py + f32(step * *uy));
}

// CTransferGameTask::FireAt @0x100615e38 (special.transfer_game)
static void do_transfer_game(Ctx& c, const TaskNode& n, TCtx& t) {
    if (!t.has_row) return;
    Side& side = *t.side;
    Bloons& b = side.bloons;
    const i64 row = t.hit_row;
    const i64 bid = b.id[row];
    for (auto& a : side.towers)  // SPursuitInfo::HandleEvent(CBloonMisdirectedEvent) @0x1002b0804
        if (a.kind == K2::k_aircraft && a.air.present && a.air.has_pursuit && a.air.pursuit == bid) a.air.has_pursuit = false;
    Side& other = c.s.sides[(size_t)(1 - side.index)];
    double sx, sy;
    transfer_path_start(other, &sx, &sy);
    float ox, oy;
    field_origin(side, &ox, &oy);
    const bool left = field_left(side);
    const double x0 = (double)ox, edge = left ? f32(x0 + SIDE_W) : x0;
    const double tx = left ? std::max(sx, edge) : std::min(sx, edge);
    status_remove_mask(c, side, row, TRANSFER_STRIP);
    b.freeplay[row] = 0;
    status_add_misdirection(b, row);
    Tower* tw = tctx_tower(t);
    const i64 ti = b.type_idx[row];
    if (tw && t.has_slot && t.weapon_slot >= 0 && t.weapon_slot < (i64)tw->weapons.size() &&
        tw->weapons[(size_t)t.weapon_slot].present && ti < (i64)n.x.tg_cd.size() && n.x.tg_cd[(size_t)ti] >= 0.0) {
        WeaponSt& ws = tw->weapons[(size_t)t.weapon_slot];
        ws.has_cd_override = true;  // weapon +0x194 = CooldownTimes[type]
        ws.cd_override = n.x.tg_cd[(size_t)ti];
    }
    status_set_flags(b, row, BF_INACTIVE | BF_NOMOVE, 0);
    Task task;
    task.kind = TK_TRANSFER;
    task.l.make();
    LiveTask& l = *task.l;
    l.id = c.s.new_id();
    l.owner_tower = tw ? tw->id : 0;
    l.owner_player = t.owner_player;
    l.has_target = true;
    l.target_bloon = bid;
    l.bside = side.index;
    l.px = f32((double)b.x[row] + (double)ox);
    l.py = f32((double)b.y[row] + (double)oy);
    l.tpx = tx;
    l.tpy = sy;
    l.ox = sx;
    l.oy = sy;
    add_live_task(c, side, std::move(task));
}

// CTransferGameTask::Process @0x10061611a (special.live_transfer_game)
static void live_transfer(Ctx& c, Side& side, Task& task) {
    LiveTask& l = *task.l;
    Side& bs = c.s.sides[(size_t)l.bside];
    const i64 row = bs.bloons.row_of(l.target_bloon);
    if (row < 0 || !bs.bloons.alive[row]) {
        task.alive = false;
        return;
    }
    const double step = f32(f32(DT) * 315.0);
    double nx, ny, ux, uy;
    if (!l.transferred) {
        transfer_step(l.px, l.py, l.tpx, l.tpy, step, &nx, &ny, &ux, &uy);
        l.px = nx;
        l.py = ny;
        transfer_set_local(bs, row, nx, ny);
        float ox, oy;
        field_origin(side, &ox, &oy);
        const bool cross = field_left(side) ? nx >= f32((double)ox + SIDE_W) : nx <= (double)ox;
        if (cross) {
            Side& dst = c.s.sides[(size_t)(1 - side.index)];
            l.target_bloon = transfer_bloon(c, bs, row, dst, l.px, l.py, &l.ox, &l.oy);
            l.bside = dst.index;
            l.transferred = true;
        }
        return;
    }
    transfer_step(l.px, l.py, l.ox, l.oy, step, &nx, &ny, &ux, &uy);
    l.px = nx;
    l.py = ny;
    transfer_set_local(bs, row, nx, ny);
    const double rx = f32(l.ox - nx), ry = f32(l.oy - ny);
    if (f32(f32(rx * ux) + f32(uy * ry)) < 0.0) {
        l.px = l.ox;
        l.py = l.oy;
        transfer_set_local(bs, row, l.ox, l.oy);
        status_set_flags(bs.bloons, row, 0, BF_INACTIVE | BF_NOMOVE);
        status_remove_mask(c, bs, row, TRANSFER_STRIP);
        task.alive = false;
    }
}

// engine.tasks.run_task: the fire-time registry. Every TaskType code here is compiled by bloonsim/fast/static.py
// (_node); a type without a case is refused there (SpecUnsupported "task:<type>"), so the default is unreachable.
// Still refused by static.py: LaunchAircraft (launched aircraft). RedeployTower (binary_only in the reference) is a
// TT_AIR_REPORT node (a report). [C8-5] ChangeSubtaskEnabled: TT_CHANGE_SUBTASK.
void run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    c.task_epoch++;  // [C4b] the TOWERS scan memo is stale once any task runs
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
        // package 3
        case TT_TIMERFIRE: do_timerfire(c, node, t); return;
        case TT_CHAIN: do_chain(c, node, t); return;
        case TT_RAY: do_ray(c, node, t); return;
        case TT_ENABLE_SLOT: do_enable_slot(c, node, t); return;
        case TT_RESTORE_AMMO: do_restore_ammo(c, node, t); return;
        case TT_EFFECT_SUB: do_effect(c, node, t); return;
        case TT_DAMAGE_SPREAD: do_damage_spread(c, node, t); return;
        case TT_TRAP: do_trap(c, node, t); return;
        case TT_SACRIFICE: do_sacrifice(c, node, t); return;
        case TT_REMOVE_STATUS: do_remove_status(c, node, t); return;
        case TT_SPAWN_EVENT: do_spawn_event(c, node, t); return;
        case TT_CHANGE_SUBTASK: do_change_subtask(c, node, t); return;  // [C8-5]
        case TT_CREATE_TOWER: case TT_OVERCLOCK: sub_run_task(c, node, t); return;  // package 7 (fs_subtowers.cpp)
        case TT_LAUNCH_AIRCRAFT: case TT_AIR_REPORT: air_run_task(c, node, t); return;  // package 6+ (fs_aircraft.cpp)
        case TT_PW_PROFILE: case TT_PW_INCOME: case TT_PW_MONEY: case TT_PW_IOT: case TT_PW_CPP: case TT_PW_CFL:
        case TT_PW_BURST: case TT_PW_SPAWN: case TT_PW_STATUS:
        case TT_PW_PATHPOINT: case TT_PW_FOT: case TT_PW_WIPE:
            pw_run_task(c, node, t); return;  // package 8 power tasks (fs_powers.cpp)
        case TT_BLOON_ADJUSTMENT: do_bloon_adjustment(c, node, t); return;  // [sim-cobra]
        case TT_BOOST_REDUCER: do_boost_reducer(c, node, t); return;
        case TT_PLAYER_DAMAGE: do_player_damage(c, node, t); return;
        case TT_TRANSFER_GAME: do_transfer_game(c, node, t); return;  // [misdir]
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
    t.snap = l.snap;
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
FS_SPLIT static void live_timer(Ctx& c, Side& side, Task& task) {
    LiveTask& l = *task.l;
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
FS_SPLIT static void live_effect(Ctx& c, Side& side, Task& task) {
    if (!task.alive) return;
    LiveTask& l = *task.l;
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

// engine.tasks.core.live_aoe (CAreaOfEffectTask::Process @0x10039be72): elapsed += dt, fire, then end when
// elapsed >= Duration (the last tick fires)
FS_SPLIT static void live_aoe(Ctx& c, Side& side, Task& task) {
    LiveTask& l = *task.l;
    l.elapsed = f32(l.elapsed + DT);
    TCtx t = ctx_from_live(side, l);
    t.ug_ok = l.ug_ok;  // [pw-track]
    aoe_apply(c, *l.node, t, l.ox, l.oy);
    if (l.elapsed >= l.duration) task.alive = false;
}

// one live task's Process: the live-kind registry (engine.tasks.LIVE_PROCESSORS). Kinds the C++ engine does not
// model are refused by bloonsim/fast/bridge.py _task_reason.
static void process_live(Ctx& c, Side& side, Task& task) {
    switch (task.kind) {
        case TK_PROJECTILE: process_projectile(c, side, task); return;
        case TK_TOWER_MODIFIER: process_tower_modifier_task(c, side, task); return;  // fs_modifiers.cpp
        case TK_ROUND_DURATION: process_round_duration(c, side, task); return;
        // package 3
        case TK_TIMER: live_timer(c, side, task); return;
        case TK_TIMERFIRE: timerfire_step(c, side, task, DT); return;
        case TK_EFFECT: live_effect(c, side, task); return;
        case TK_AOE: live_aoe(c, side, task); return;
        case TK_CHAIN: live_chain(c, side, task); return;
        case TK_SACRIFICE: live_sacrifice(c, side, task); return;
        case TK_SPAWN_EVENT: live_spawn_event(task); return;
        case TK_TRANSFER: live_transfer(c, side, task); return;  // [misdir]
        case TK_COLLECTABLE: case TK_HOVER_COLLECT: case TK_RANDOMFIRE: col_process_live(c, side, task); return;
        case TK_PW_PROFILE: case TK_PW_IOT: case TK_PW_CPP: case TK_PW_CFL: case TK_PW_STATUS:
        case TK_PW_FOT: case TK_PW_WIPE:
            pw_process_live(c, side, task); return;  // package 8 (fs_powers.cpp)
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
        bool* has = t.has_target_bloon();  // projectile / timer / randomfire target_bloon (other kinds have none)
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

// engine.tasks.on_round_end for a non-projectile live task: remove_on_round_end -> silent removal
static void live_on_round_end(Task& t) {
    if (t.l->remove_on_round_end) t.alive = false;  // [C10-6] every live3 kind owns its box
}

void tasks_on_round_end(Ctx& c, int slot) {
    Side& side = c.s.sides[slot];
    size_t n = side.tasks.size(), np = side.pending_tasks.size();
    // other kinds opt in with remove_on_round_end (silent): TowerModifierTask has none, RoundDurationState False,
    // the collectable kinds in fs_collectables.cpp col_on_round_end
    auto one = [&](Task& t) {
        if (!t.alive) return;
        if (t.kind == TK_PROJECTILE) on_round_ended(c, side, t);
        else if (t.is_live3()) live_on_round_end(t);  // package 3
        else if (t.kind == TK_ROUND_DURATION) { if (t.rd->remove_on_round_end) t.alive = false; }
        else if (t.kind != TK_TOWER_MODIFIER) col_on_round_end(t);
    };
    for (size_t i = 0; i < n; i++) one(side.tasks[i]);
    for (size_t i = 0; i < np; i++) one(side.pending_tasks[i]);
}

}  // namespace fs
