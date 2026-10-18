// Stage 2: projectiles as live tasks (engine.projectiles): FireAt, collision, movements, terminate.
#include "fs_decl.h"

namespace fs {

void ring_add(Bloons& b, i64 row, i64 hid) {
    if (!b.hit_ring.has(row)) {
        b.hit_ring.st[row] = stamp();
        b.hit_ring.v[row].clear();
        b.hit_ring.any = true;
    }
    auto& ring = b.hit_ring.v[row];
    ring.push_back(hid);
    if ((i64)ring.size() > HIT_MEMORY_RING) ring.erase(ring.begin());
}

static inline i64 hid_of(const Projectile& p) { return p.has_hid ? p.hid : p.id; }

static bool hit_before(const Data& d, const Bloons& b, const Projectile& p, i64 row) {
    i64 bid = b.id[row];
    if (d.bloons[b.type_idx[row]].is_moab) {
        if (std::find(p.hit_moabs.begin(), p.hit_moabs.end(), bid) != p.hit_moabs.end()) return true;
    } else if (b.hit_ring.has(row)) {
        const auto& ring = b.hit_ring.v[row];
        if (std::find(ring.begin(), ring.end(), hid_of(p)) != ring.end()) return true;
    }
    if (b.moab_ancestors.has(row) && !b.moab_ancestors.v[row].empty() && !p.hit_moabs.empty()) {
        for (i64 a : b.moab_ancestors.v[row])
            if (std::find(p.hit_moabs.begin(), p.hit_moabs.end(), a) != p.hit_moabs.end()) return true;
    }
    return false;
}

static void set_payload_fired(Projectile& p) {
    p.payload_fired = true;
    dset(p.priv, K2::payload_fired, Val::bo(true));
}

static void run_proj_children(Ctx& c, Side& side, Projectile& p, const std::vector<int>& indices, bool has_row,
                              i64 hit_row, double atx, double aty) {
    const TaskNode& task = *p.node;
    Tower* tw = p.owner_tower ? side.tower(p.owner_tower) : nullptr;
    bool has_tb = has_row || p.has_target;
    i64 tb = has_row ? side.bloons.id[hit_row] : p.target_bloon;
    // copy what the children need: `p` stays valid (tasks live in a deque) but its fields may change
    for (int i : indices) {
        TCtx t;
        t.side = &side;
        t.owner_player = p.owner_player;
        t.has_tower = tw != nullptr;
        t.tower_id = tw ? tw->id : 0;
        t.has_slot = p.has_weapon_slot;
        t.weapon_slot = p.weapon_slot;
        t.ox = atx; t.oy = aty;
        t.has_target = has_tb; t.target_bloon = tb;
        t.has_tp = true; t.tpx = atx; t.tpy = aty;
        t.has_row = has_row; t.hit_row = hit_row;
        t.spec = p.spec; t.ref_slot = p.ref_slot;
        t.path = p.path;
        t.path.push_back(i);
        t.has_heading = true; t.heading = p.heading;
        t.can_hit_camo = p.can_hit_camo;
        t.ug_ok = p.underground_ok;
        t.snap = p.snap;
        run_task(c, task.children[i], t);
    }
}

static void terminate(Ctx& c, Side& side, Projectile& p, Task& task, bool run_tasks = true) {
    if (!task.alive) return;
    task.alive = false;
    if (!run_tasks || p.payload_fired) return;
    const TaskNode& n = *p.node;
    if (n.term_tasks_only_at_zero && p.pierce_left != 0) return;
    if (n.on_term.empty()) return;
    set_payload_fired(p);
    // [tv2-apprentice] CProjectile::Terminate @0x10041ad98: the terminate tasks fire at the live target (+0x2e8)
    i64 r = p.has_target ? side.bloons.row_of(p.target_bloon) : -1;
    bool ok = r >= 0 && side.bloons.alive[(size_t)r] && !side.bloons.popped[(size_t)r];
    run_proj_children(c, side, p, n.on_term, ok, ok ? r : 0, p.x, p.y);
}

static void on_collision(Ctx& c, Side& side, Projectile& p, Task& task, i64 row) {
    const TaskNode& n = *p.node;
    if (p.pierce_left == 0) return;
    if (n.only_past_cutoff && !p.landed) return;
    Bloons& b = side.bloons;
    run_proj_children(c, side, p, n.on_hit, true, row, p.x, p.y);  // aoe_center_on_hit = "projectile"
    if (p.pierce_left > 0) {
        p.pierce_left -= 1;
        for (int t : n.dmg_types)
            if (!task_can_damage_bloon(c.d, b, row, t)) { p.pierce_left = 0; break; }
        if (p.pierce_left <= 0 && n.terminate_on_zero) {
            terminate(c, side, p, task);
            return;
        }
    }
    if (n.collision == COLL_ONCE && c.d.bloons[b.type_idx[row]].is_moab) p.hit_moabs.push_back(b.id[row]);
}

// CBloonManager::HandleCollision candidates (ccore.cpp collide_rows): cells around the current position, the
// overflow list, masks (underground always rejected), the circle test, then CircleToLine along the sweep
static void collide_rows(const Data& d, Side& side, const Projectile& p, double pr_radius, std::vector<i64>* out) {
    out->clear();
    Grid& g = get_grid(d, side);
    i64 ng = (i64)g.rows.size();
    if (ng == 0) return;
    const Bloons& b = side.bloons;
    std::vector<i64> cand;
    {
        float gox, goy;
        field_origin(side, &gox, &goy);
        float r = (float)pr_radius, fx = (float)p.x + gox, fy = (float)p.y + goy;  // world position (cells)
        float a0 = fx - r, a1 = fx + r, b0 = fy - r, b1 = fy + r;
        float qa0 = a0 / CELL_W, qa1 = a1 / CELL_W, qb0 = b0 / CELL_H, qb1 = b1 / CELL_H;
        i64 x0 = std::min(std::max((i64)std::floor((double)qa0) - 1, (i64)0), GRID_COLS - 1);
        i64 x1 = std::min(std::max((i64)std::floor((double)qa1) + 1, (i64)0), GRID_COLS - 1);
        i64 y0 = std::min(std::max((i64)std::floor((double)qb0) - 1, (i64)0), GRID_ROWS - 1);
        i64 y1 = std::min(std::max((i64)std::floor((double)qb1) + 1, (i64)0), GRID_ROWS - 1);
        const i64* gk = g.keys.data();
        for (i64 cx = x0; cx <= x1; cx++) {
            i64 lo = std::lower_bound(gk, gk + ng, cx * GRID_ROWS + y0) - gk;
            i64 hi = std::upper_bound(gk, gk + ng, cx * GRID_ROWS + y1) - gk;
            for (i64 j = lo; j < hi; j++) cand.push_back(g.rows[j]);
        }
        i64 lo = std::lower_bound(gk, gk + ng, GRID_COLS * GRID_ROWS) - gk;
        for (i64 j = lo; j < ng; j++) cand.push_back(g.rows[j]);
    }
    std::vector<i64> rows;
    rows.reserve(cand.size());
    for (i64 i : cand) {
        if (!b.alive[i] || b.popped[i]) continue;
        if (b.underground[i]) continue;
        if (!p.can_hit_camo && b.camo[i]) continue;
        if (untouchable(b, i)) continue;
        rows.push_back(i);
    }
    if (rows.empty()) return;
    const float fpx = (float)p.x, fpy = (float)p.y, fpr = (float)pr_radius;
    std::vector<u8> hit(rows.size());
    bool all = true;
    for (size_t k = 0; k < rows.size(); k++) {
        i64 i = rows[k];
        float rb = d.bloons[b.type_idx[i]].radius;
        float ex = b.x[i] - fpx, ey = b.y[i] - fpy;
        float rr = rb + fpr;
        float exx = ex * ex, eyy = ey * ey;
        float d2 = exx + eyy;
        float rr2 = rr * rr;
        hit[k] = d2 <= rr2;
        all = all && hit[k];
    }
    if (!all) {
        const float sx = fpx, sy = fpy;
        const float dx = (float)(p.prev_x - p.x), dy = (float)(p.prev_y - p.y);
        const float dyy = dy * dy, dxx = dx * dx;
        const float a = dyy + dxx;
        const float m4a = -4.0f * a;
        const float two_a = a + a;
        for (size_t k = 0; k < rows.size(); k++) {
            if (hit[k]) continue;
            i64 i = rows[k];
            float rb = d.bloons[b.type_idx[i]].radius;
            float fx = sx - b.x[i];
            float fy = sy - b.y[i];
            float dfx = dx * fx, dfy = dy * fy;
            float bq = dfx + dfy;
            bq = bq + bq;
            float fxx = fx * fx, fyy = fy * fy;
            float ff = fxx + fyy;
            float rr = rb * rb;
            float cc = ff - rr;
            float bb = bq * bq;
            float mc = m4a * cc;
            float disc = bb + mc;
            float dm = np_max(disc, 0.0f);
            float s = (float)std::sqrt((double)dm);
            float nb = -bq;
            float t0 = (nb - s) / two_a;
            float t1 = (nb + s) / two_a;
            float tt = t1 * t0;
            hit[k] = (disc >= 0.0f) && ((t1 >= 0.0f) || (tt < 0.0f)) && (t0 <= 1.0f) && ((t1 <= 1.0f) || (t0 >= 0.0f));
        }
    }
    for (size_t k = 0; k < rows.size(); k++)
        if (hit[k]) out->push_back(rows[k]);
}

static void collide(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    if (n.collision == COLL_NONE || !task.alive || p.pierce_left == 0) return;
    std::vector<i64> rows;
    collide_rows(c.d, side, p, p.radius, &rows);
    Bloons& b = side.bloons;
    for (i64 row : rows) {
        if (!task.alive || p.pierce_left == 0) break;
        if (!b.alive[row] || b.popped[row]) continue;
        i64 bid = b.id[row];
        if (n.only_target && p.has_target && bid != p.target_bloon) continue;
        if (n.has_ignore && filter_accepts_status_any(b, row, n.ignore)) continue;
        if (n.filter.active && !filter_accepts(b, row, n.filter)) continue;
        if (n.collision == COLL_ONCE && hit_before(c.d, b, p, row)) continue;
        on_collision(c, side, p, task, row);
        if (n.collision == COLL_ONCE && !c.d.bloons[b.type_idx[row]].is_moab) ring_add(b, row, hid_of(p));
    }
}

static void on_cutoff_end(Ctx& c, Side& side, Projectile& p) {
    const TaskNode& n = *p.node;
    if (n.collision == COLL_NONE && !p.payload_fired) {
        set_payload_fired(p);
        run_proj_children(c, side, p, n.on_term, false, 0, p.x, p.y);
    }
    p.landed = true;
}

static void cutoff_check(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    double co;
    if (p.has_cutoff) co = p.cutoff;
    else if (n.has_cutoff) co = n.cutoff_raw;
    else return;
    if (p.landed || co <= 0.0 || p.travelled < f32(co)) return;
    on_cutoff_end(c, side, p);
    if (n.terminate_on_cutoff_end) terminate(c, side, p, task);
    else if (n.move != MV_FORWARD) p.speed = 0.0;
}

static void keep_on_screen(Projectile& p) {
    double dx = std::sin(p.heading), dy = -std::cos(p.heading);
    bool flip = false;
    if (p.x < 0.0 || p.x > SIDE_W) {
        p.x = f32(p.x < 0.0 ? -p.x : 2 * SIDE_W - p.x);
        dx = -dx;
        flip = true;
    }
    if (p.y < 0.0 || p.y > SIDE_H) {
        p.y = f32(p.y < 0.0 ? -p.y : 2 * SIDE_H - p.y);
        dy = -dy;
        flip = true;
    }
    if (flip) p.heading = std::atan2(dx, -dy);
}

// [tv2-dart][verify2] engine.projectiles._step_world / _wpos / _set_wpos: pos += step on the WORLD position (side-local
// + field origin) on the world float32 grid; the exact world position is shadowed in private["wpos"] (state: kept in
// priv and mirrored in wx/wy), re-seeded from x/y whenever something else moved the projectile
static void step_world(Side& side, Projectile& p, double sx, double sy) {
    float gox, goy;
    field_origin(side, &gox, &goy);
    if (gox == 0.0f && goy == 0.0f) {
        p.x = f32(p.x + sx);
        p.y = f32(p.y + sy);
        return;
    }
    const double ox = gox, oy = goy;
    double wx, wy;
    if (!p.has_w || f32(p.wx - ox) != p.x || f32(p.wy - oy) != p.y) {
        wx = f32(p.x + ox);
        wy = f32(p.y + oy);
    } else {
        wx = p.wx;
        wy = p.wy;
    }
    p.wx = f32(wx + sx);
    p.wy = f32(wy + sy);
    p.has_w = true;
    dset(p.priv, K2::wpos, Val::tuple({Val::fl(p.wx), Val::fl(p.wy)}));
    p.x = f32(p.wx - ox);
    p.y = f32(p.wy - oy);
}

// CForwardMovement::Process @0x1003f4f3e (engine.projectiles._move_forward)
static void move_forward(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    double spd = f32(snap_value(p.snap, KM::ProjectileSpeed, p.speed));  // snap_value_p
    if (spd != 0.0) {
        double dx, dy;
        if (p.has_fdir && p.fdh == p.heading) {  // the stored game direction (spawn_projectile), unless re-aimed
            dx = p.fdx;
            dy = p.fdy;
        } else {
            dx = f32(std::sin(p.heading));
            dy = f32(-std::cos(p.heading));
        }
        double sx = f32(f32(spd * dx) * DT), sy = f32(f32(spd * dy) * DT);
        step_world(side, p, sx, sy);
        if (n.keep_on_screen) keep_on_screen(p);
        p.travelled = f32(p.travelled + f32(std::sqrt(f32(f32(sx * sx) + f32(sy * sy)))));
    }
    cutoff_check(c, side, p, task);
    if (!task.alive) return;
    if (n.has_speed_decay) p.speed = f32(p.speed * f32(n.speed_decay));
}

// engine.projectiles._move: the movement registry. Movement types other than Forward / none are refused when the
// spec is compiled (bloonsim/fast/static.py _node "movement:<type>").
// TODO(wave 2): Target (homing), GoToTarget, MotionCurve, RotateAroundTower, ReturnToSender, MoveToTouch
static void move(Ctx& c, Side& side, Projectile& p, Task& task) {
    switch (p.node->move) {
        case MV_NONE: return;
        case MV_FORWARD: move_forward(c, side, p, task); return;
        default: return;  // unreachable: refused by the spec compiler
    }
}

// CProjectile::Process (engine.projectiles.process_projectile)
void process_projectile(Ctx& c, Side& side, Task& task) {
    Projectile& p = task.p;
    Bloons& b = side.bloons;
    if (p.has_target) {
        i64 r = b.row_of(p.target_bloon);
        if (r < 0 || !b.alive[r] || b.popped[r]) p.has_target = false;
    }
    collide(c, side, p, task);
    // [verify1] prev = pos also when the collision killed it (the dead projectile is listed one more frame)
    p.prev_x = p.x;
    p.prev_y = p.y;
    if (!task.alive) return;
    move(c, side, p, task);
    if (!task.alive) return;
    p.elapsed = f32(p.elapsed + DT);
    if (p.has_lt && p.elapsed > p.lt) terminate(c, side, p, task);  // private["lifetime"] (strict >)
}

// engine.projectiles.on_round_ended (CProjectile::HandleEvent(CRoundEndedEvent))
void on_round_ended(Ctx& c, Side& side, Task& task) {
    Projectile& p = task.p;
    const TaskNode& n = *p.node;
    bool remove = n.remove_on_round_end, grows = n.grows_on_round_end;
    if (!(remove || grows) || !task.alive) return;
    if (grows) {
        u64 nn = ((u64)(p.pierce_left + n.amount_to_grow)) & 0xFFFFFFFFull;
        u64 mx = ((u64)n.max_growth) & 0xFFFFFFFFull;
        if (nn > mx) nn = mx;
        p.pierce_left = nn >= (1ull << 31) ? (i64)nn - (1ll << 32) : (i64)nn;
    }
    if (p.pierce_left > 0) {
        if (remove) terminate(c, side, p, task);
    } else if (n.terminate_on_zero || remove) {
        terminate(c, side, p, task);
    }
}

// engine.projectiles.spawn_projectile (CProjectile::FireAt; a Projectile task, Forward / no movement)
void spawn_projectile(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    double x = f32(t.ox), y = f32(t.oy);
    bool has_h = t.has_heading;
    double heading = t.heading;
    if (!has_h && t.has_tp) { heading = heading_to(x, y, t.tpx, t.tpy); has_h = true; }
    if (!has_h) heading = 0.0;
    // Spread, then the cosmetic random orientation (both advance the tower RNG). [VERIFY] CProjectile::FireAt
    // 0x10041a1d0-0x10041a23e: deg = f32(r) / (2^31 / s) + (-0.5 * s), float32. [tv2-apprentice][tv2-dartling] the
    // passed direction (fire_direction: the weapon's vector while it matches the heading) is rotated in float32
    // degrees: GetAngleFromVector2 @0x1008d7138, + spread, GetVector2FromAngle(angle, 1) @0x10041a239
    const bool spread = n.has_spread && n.spread != 0.0;
    bool has_sd = false;
    double sdx = 0.0, sdy = 0.0;
    if (spread) {
        i64 r;
        if (tower_rng_next(c, t, &r)) {
            double s = f32(n.spread);
            double deg = f32(f32(f32((double)r) / f32(2147483648.0 / s)) + f32(-0.5 * s));
            double dx, dy;
            fire_direction(t, &dx, &dy);
            double ang = f32(f32(f32(std::atan2(dy, dx)) * 180.0) / PI_F);
            vector_from_angle(f32(ang + deg), &sdx, &sdy);
            has_sd = true;
            heading = std::atan2(sdx, -sdy);
        }
    }
    // [WS9][merge] CProjectile::FireAt 0x10041a06c-0x10041a0b8: !ForcePersists -> CalculatePoppingPower (the
    // fire-time snapshot's Mod.PoppingPower, then max(p, 1)); ForcePersists keeps NumPersists verbatim
    i64 np = n.num_persists;
    if (np != -1) {
        if (!n.force_persists) np = std::max(py_int(snap_value(t.snap, KM::PoppingPower, (double)np)), (i64)1);
    }
    bool has_lt = n.has_lifetime;  // f32(Mod.ProjectileLifetime(LimitedDuration))
    double lt = has_lt ? f32(snap_value(t.snap, KM::ProjectileLifetime, n.lifetime_raw)) : 0.0;
    Task task;
    task.kind = TK_PROJECTILE;
    Projectile& p = task.p;
    p.id = c.s.new_id();
    Tower* tw = tctx_tower(t);
    p.owner_tower = tw ? tw->id : 0;
    p.owner_player = t.owner_player;
    p.spec = t.spec;
    p.ref_slot = t.ref_slot;
    p.path = t.path;
    p.node = &n;
    p.x = x; p.y = y; p.prev_x = x; p.prev_y = y;
    p.heading = heading;
    p.speed = n.move == MV_FORWARD ? n.speed : 0.0;
    p.pierce_left = np;
    p.has_target = t.has_target;
    p.target_bloon = t.target_bloon;
    p.can_hit_camo = t.can_hit_camo;
    p.radius = n.radius;
    p.underground_ok = t.ug_ok;
    p.snap = t.snap;
    p.has_lt = has_lt;
    p.lt = lt;
    p.has_weapon_slot = t.has_slot;
    p.weapon_slot = t.weapon_slot;
    Dict& pr = p.priv;
    pr.reserve(22);
    pr.push_back(KV{K2::radius, Val::fl(n.radius)});
    pr.push_back(KV{K2::collision, Val::in(n.collision)});
    pr.push_back(KV{K2::on_hit, n.on_hit_v});
    pr.push_back(KV{K2::on_term, n.on_term_v});
    pr.push_back(KV{K2::dmg_type, n.dmg_type_v});
    pr.push_back(KV{K2::dmg_types, n.dmg_types_v});
    pr.push_back(KV{K2::only_target, Val::bo(n.only_target)});
    pr.push_back(KV{K2::ignore_status, n.ignore_status_v});
    pr.push_back(KV{K2::filter, n.filter_v});
    pr.push_back(KV{K2::underground_ok, Val::bo(t.ug_ok)});
    pr.push_back(KV{K2::lifetime, Val::opt_fl(has_lt, lt)});
    pr.push_back(KV{K2::terminate_on_zero, Val::bo(n.terminate_on_zero)});
    pr.push_back(KV{K2::remove_on_round_end, Val::bo(n.remove_on_round_end)});
    pr.push_back(KV{K2::grows_on_round_end, Val::bo(n.grows_on_round_end)});
    pr.push_back(KV{K2::term_tasks_only_at_zero, Val::bo(n.term_tasks_only_at_zero)});
    pr.push_back(KV{K2::terminate_on_tower_removed, Val::bo(n.terminate_on_tower_removed)});
    pr.push_back(KV{K2::only_past_cutoff, Val::bo(n.only_past_cutoff)});
    pr.push_back(KV{K2::weapon_slot, Val::opt_int(t.has_slot, t.weapon_slot)});
    Dict m;
    m.push_back(KV{K::type, n.move_type_v});
    if (n.move == MV_FORWARD) {
        double fx, fy;
        if (n.has_direction) {
            p.heading = std::atan2(n.dir0, -n.dir1);
            fx = f32(n.dir0);
            fy = f32(n.dir1);
        } else if (has_sd) {
            fx = sdx;
            fy = sdy;
        } else if (!spread) {
            fire_direction(t, &fx, &fy);
        } else {
            fx = f32(std::sin(p.heading));
            fy = f32(-std::cos(p.heading));
        }
        // [verify1] CForwardMovement::OnWeaponFired @0x1003f4e76: dir = the fixed Direction or the passed vector,
        // divided by sqrtf(x*x + y*y) when non-zero (float32)
        double ln = f32(std::sqrt(f32(f32(fx * fx) + f32(fy * fy))));
        if (ln != 0.0) {
            fx = f32(fx / ln);
            fy = f32(fy / ln);
        }
        p.has_fdir = true;
        p.fdx = fx;
        p.fdy = fy;
        p.fdh = p.heading;
        m.push_back(KV{K2::fdir, Val::tuple({Val::fl(fx), Val::fl(fy), Val::fl(p.heading)})});
        if (n.has_cutoff) {
            p.has_cutoff = true;
            p.cutoff = f32(snap_value(t.snap, KM::ProjectileCutOff, f32(n.cutoff_raw)));  // Mod.ProjectileCutOff
            m.push_back(KV{K2::cutoff, Val::fl(p.cutoff)});
        }
    }
    pr.push_back(KV{K2::mv, Val::dict(std::move(m))});
    if (n.random_orientation) {
        i64 r;
        tower_rng_next(c, t, &r);
    }
    if (t.has_mark) {
        p.has_hid = true;
        p.hid = t.mark_id;
        pr.push_back(KV{K2::hid, Val::in(t.mark_id)});
        if (t.has_mark_moab) p.hit_moabs.push_back(t.mark_moab);
    }
    add_live_task(c, side, std::move(task));
}

}  // namespace fs
