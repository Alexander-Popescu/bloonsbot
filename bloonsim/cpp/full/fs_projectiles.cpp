// Stage 2: projectiles as live tasks (engine.projectiles): FireAt, collision, movements, terminate.
#include "fs_decl.h"

namespace fs {

void ring_add(Bloons& b, i64 row, i64 hid) {
    FS_PROF_ALLOC(PR_RING);
    if (!b.hit_ring.has(row)) {
        b.hit_ring.st[row] = stamp();
        b.hit_ring.v[row].clear();
        b.hit_ring.any = true;
    }
    auto& ring = b.hit_ring.v[row];
    // engine.projectiles.ring_add: the 20 slots in slot order, then (all used) one entry -1 - write index
    // (CBloonManager::HandleCollision @0x10010c8e4)
    if (ring.capacity() < (size_t)HIT_MEMORY_RING + 1) ring.reserve((size_t)HIT_MEMORY_RING + 1);
    const i64 n = HIT_MEMORY_RING;
    if ((i64)ring.size() < n) {
        ring.push_back(hid);
        if ((i64)ring.size() == n) ring.push_back(-1);
        return;
    }
    i64 i = -1 - ring[n];
    ring[i] = hid;
    ring[n] = -1 - (i + 1) % n;
}

static inline i64 hid_of(const Projectile& p) { return p.has_hid ? p.hid : p.id; }

// [C10-6] p.hit_moabs.push_back(bid); a profile build counts the pushes that grow the vector (PR_HITMOABS)
static inline void hit_moab_add(Projectile& p, i64 bid) {
#ifdef FS_PROFILE
    if (p.hit_moabs.size() == p.hit_moabs.capacity()) {
        FS_PROF_ALLOC(PR_HITMOABS);
        p.hit_moabs.push_back(bid);
        return;
    }
#endif
    p.hit_moabs.push_back(bid);
}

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
                              i64 hit_row, double atx, double aty, bool has_inform = false, i64 inform = 0,
                              bool has_rbe_money = false, double rbe_money = 0) {
    FS_PROF_ALLOC(PR_PROJ_CHILD);
    const TaskNode& task = *p.node;
    Tower* tw = p.owner_tower ? side.tower(p.owner_tower) : nullptr;
    bool has_tb = has_row || p.has_target;
    i64 tb = has_row ? side.bloons.id[hit_row] : p.target_bloon;
    // copy what the children need: `p` stays valid (tasks live in a deque) but its fields may change. [C4a] each child
    // gets a fresh copy of the same context (fields as read at its turn), its path buffer reused across the loop
    TCtx t;
    LentBuffer<int> t_path(t.path);  // [C10-6] the buffer from the scratch pool (its first fill allocated per call)
    for (int i : indices) {
        std::vector<int> pbuf = std::move(t.path);  // [C4b] the path buffer kept across the reset (no allocation)
        t = TCtx();
        t.path = std::move(pbuf);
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
        t.path.assign(p.path.begin(), p.path.end());
        t.path.push_back(i);
        t.has_heading = true; t.heading = p.heading;
        t.can_hit_camo = p.can_hit_camo;
        t.ug_ok = p.underground_ok;
        t.snap = p.snap;
        t.has_inform = has_inform;
        t.inform_amount = inform;
        t.proj_priv = &p.priv;  // [package 6+] tctx.projectile (gone_tower: fs_status.cpp do_status_task)
        t.has_rbe_money = has_rbe_money;  // [C8-4] extra.update({"rbe_money": ...}) (RBE terminate only)
        t.rbe_money = rbe_money;
        run_task(c, task.children[i], t);
    }
}

static void terminate(Ctx& c, Side& side, Projectile& p, Task& task, bool run_tasks = true) {
    if (!task.alive) return;
    task.alive = false;
    const TaskNode& n = *p.node;
    if (n.rbe) {
        // [WS9] CRBELimitedProjectile::Terminate @0x10038e23c: every terminate task at the projectile (no pierce /
        // payload tests), with extra["rbe_money"] = float(private["rbe_cur"]) (mv.rbe_cur: the typed mirror, always
        // current): a Collectable child gets MoneyRange = (cur, cur) (fs_collectables.cpp fire_collectable) [C8-4]
        if (run_tasks && !n.on_term.empty())
            run_proj_children(c, side, p, n.on_term, false, 0, p.x, p.y, false, 0, true, (double)p.mv.rbe_cur);
        return;
    }
    if (!run_tasks || p.payload_fired) return;
    if (n.term_tasks_only_at_zero && p.pierce_left != 0) return;
    if (n.on_term.empty()) return;
    bool ok = false;
    i64 r = -1;
    if (n.move == MV_RTS && p.mv.has_carried) {
        // ReturnToSender: the terminate tasks run on the carried bloon (Bloonchipper ShredBloon)
        r = side.bloons.row_of(p.mv.carried);
        ok = r >= 0 && side.bloons.alive[(size_t)r];
    } else if (p.has_target) {
        // [tv2-apprentice] CProjectile::Terminate @0x10041acea: the terminate tasks fire at the target (+0x2e8),
        // [ida-proj] also one popped in this Process (cleared only at the start of Process @0x10041a738)
        r = side.bloons.row_of(p.target_bloon);
        ok = r >= 0 && side.bloons.alive[(size_t)r];
    }
    set_payload_fired(p);
    run_proj_children(c, side, p, n.on_term, ok, ok ? r : 0, p.x, p.y);
}

static void goto_retarget(Ctx& c, Side& side, Projectile& p, Task& task);
static void target_on_collision(Projectile& p);
static void rbe_on_collision(Ctx& c, Side& side, Projectile& p, Task& task, i64 row);

// the movement's OnCollision (CGoToTargetMovement retargets, CTargetMovement clears its target)
static inline void movement_on_collision(Ctx& c, Side& side, Projectile& p, Task& task) {
    if (p.node->move == MV_GOTO && task.alive) goto_retarget(c, side, p, task);
    else if (p.node->move == MV_TARGET) target_on_collision(p);
}

// CProjectile::OnCollision @0x10041a932 (engine.projectiles.on_collision)
static void on_collision(Ctx& c, Side& side, Projectile& p, Task& task, i64 row) {
    FS_PROF_ALLOC(PR_ONCOLL);
    const TaskNode& n = *p.node;
    if (n.rbe) {
        rbe_on_collision(c, side, p, task, row);
        return;
    }
    if (p.pierce_left == 0) return;
    Bloons& b = side.bloons;
    if (n.harpoon) {
        // [VERIFY] CHarpoon::OnCollision @0x1003c8056: no sub-tasks on contact, no bounce test, then the hit list
        // (the movement hook of a ReturnToSender harpoon does nothing)
        if (p.pierce_left > 0) {
            p.pierce_left -= 1;
            if (p.pierce_left <= 0 && n.terminate_on_zero) {
                terminate(c, side, p, task);
                return;
            }
        }
        if (n.collision == COLL_ONCE && c.d.bloons[b.type_idx[row]].is_moab) hit_moab_add(p, b.id[row]);
        return;
    }
    if (n.only_past_cutoff && !p.landed) return;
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
    if (n.collision == COLL_ONCE && c.d.bloons[b.type_idx[row]].is_moab) hit_moab_add(p, b.id[row]);
    movement_on_collision(c, side, p, task);
}

// CBloonManager::HandleCollision candidates (ccore.cpp collide_rows): cells around the current position, the
// overflow list, masks (underground always rejected), the circle test, then CircleToLine along the sweep
FS_SPLIT static void collide_rows(const Data& d, Side& side, const Projectile& p, double pr_radius, std::vector<i64>* out) {
    out->clear();
    Grid& g = get_grid(d, side);
    i64 ng = (i64)g.rows.size();
    if (ng == 0) return;
    const Bloons& b = side.bloons;
    // [C4a] one pass over the candidate cells: the masks, the circle test, then (circle missed) CircleToLine along
    // the sweep, each a pure test of the row, so the hits come out in the candidates' order as the three-pass
    // reference (candidates, masks, circle for all + line for the misses) gives them
    const float fpx = (float)p.x, fpy = (float)p.y, fpr = (float)pr_radius;
    const float sx = fpx, sy = fpy;
    const float dx = (float)(p.prev_x - p.x), dy = (float)(p.prev_y - p.y);
    const float dyy = dy * dy, dxx = dx * dx;
    const float a = dyy + dxx;
    const float m4a = -4.0f * a;
    const float two_a = a + a;
    const BloonType* bt = d.bloons.data();
    const bool camo_ok = p.can_hit_camo;
    const bool ef_any = b.engine_flags.any;
    const i64* grow = g.rows.data();
    // [C9-4] the position and radius of a row that has not moved since the build come from its grid record (the same
    // values: the per-row moved marks, as the scans use them, PERFORMANCE 10.13); a moved row reads the columns
    const bool has_rec = g.rec.size() == g.rows.size();
    const bool any_moved = g.moved;
    const u8* rmv = g.rkey.empty() ? nullptr : g.rmoved.data();
    const Grid::Rec* rec = g.rec.data();
    auto test = [&](i64 j) FS_INLINE {
        const i64 i = grow[j];
        if (!b.alive[i] || b.popped[i]) return;
        if (b.underground[i]) return;
        if (!camo_ok && b.camo[i]) return;
        if (ef_any && untouchable(b, i)) return;
        float rb, bxi, byi;
        if (has_rec && (!any_moved || (rmv && !rmv[i]))) {
            const Grid::Rec& rw = rec[j];
            rb = rw.radius;
            bxi = rw.x;
            byi = rw.y;
        } else {
            rb = bt[b.type_idx[i]].radius;
            bxi = b.x[i];
            byi = b.y[i];
        }
        float ex = bxi - fpx, ey = byi - fpy;
        float rr = rb + fpr;
        float exx = ex * ex, eyy = ey * ey;
        float d2 = exx + eyy;
        float rr2 = rr * rr;
        if (d2 <= rr2) {
            out->push_back(i);
            return;
        }
        float fx = sx - bxi;
        float fy = sy - byi;
        float dfx = dx * fx, dfy = dy * fy;
        float bq = dfx + dfy;
        bq = bq + bq;
        float fxx = fx * fx, fyy = fy * fy;
        float ff = fxx + fyy;
        float rrl = rb * rb;
        float cc = ff - rrl;
        float bb = bq * bq;
        float mc = m4a * cc;
        float disc = bb + mc;
        float dm = np_max(disc, 0.0f);
        float s = (float)std::sqrt((double)dm);
        float nb = -bq;
        float t0 = (nb - s) / two_a;
        float t1 = (nb + s) / two_a;
        float tt = t1 * t0;
        if ((disc >= 0.0f) && ((t1 >= 0.0f) || (tt < 0.0f)) && (t0 <= 1.0f) && ((t1 <= 1.0f) || (t0 >= 0.0f)))
            out->push_back(i);
    };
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
    const i64* cs = g.cell_start.empty() ? nullptr : g.cell_start.data();  // [C4a] the same ranges by table
    for (i64 cx = x0; cx <= x1; cx++) {
        i64 lo = cs ? cs[cx * GRID_ROWS + y0] : std::lower_bound(gk, gk + ng, cx * GRID_ROWS + y0) - gk;
        i64 hi = cs ? cs[cx * GRID_ROWS + y1 + 1] : std::upper_bound(gk, gk + ng, cx * GRID_ROWS + y1) - gk;
        for (i64 j = lo; j < hi; j++) test(j);
    }
    i64 lo = cs ? cs[GRID_COLS * GRID_ROWS] : std::lower_bound(gk, gk + ng, GRID_COLS * GRID_ROWS) - gk;
    for (i64 j = lo; j < ng; j++) test(j);
}

FS_SPLIT static void collide(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    if (n.collision == COLL_NONE || !task.alive || p.pierce_left == 0) return;
    Scratch<i64> rows_s;  // [C4a] a lease: a nested collision (a spawned projectile) takes another buffer
    std::vector<i64>& rows = *rows_s;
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
// private["wpos"] = (p.wx, p.wy). [C4a] a lazy dict keeps a placeholder at the key's position (proj_priv_to_py
// values it (wx, wy)); a full dict overwrites the stored float pair in place (same key position, same value)
static void priv_set_wpos(Projectile& p) {
    if (p.lazy_priv) {
        if (!p.wkey) {
            p.priv.push_back(KV{K2::wpos, Val()});
            p.wkey = true;
        }
        return;
    }
    Val* wv = dget_mut(p.priv, K2::wpos);
    if (wv && wv->t == Val::TUPLE && wv->l.size() == 2 && wv->l[0].t == Val::FLT && wv->l[1].t == Val::FLT) {
        wv->l[0].f = p.wx;
        wv->l[1].f = p.wy;
    } else {
        dset(p.priv, K2::wpos, Val::tuple({Val::fl(p.wx), Val::fl(p.wy)}));
    }
}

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
    priv_set_wpos(p);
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

// ------------------------------------------------------------------------------------------------------------
// [package 2] the other movements (engine.projectiles; float32 in the reference's order, libm on doubles)
// ------------------------------------------------------------------------------------------------------------

// [verify2] engine.projectiles._wpos: (world x, world y, field origin): the world shadow while it still rounds to
// x / y, else x / y + origin (float32)
static void get_wpos(const Side& side, const Projectile& p, double* wx, double* wy, double* ox, double* oy) {
    float fx, fy;
    field_origin(side, &fx, &fy);
    *ox = fx;
    *oy = fy;
    if (fx == 0.0f && fy == 0.0f) {
        *wx = p.x;
        *wy = p.y;
        return;
    }
    if (!p.has_w || f32(p.wx - *ox) != p.x || f32(p.wy - *oy) != p.y) {
        *wx = f32(p.x + *ox);
        *wy = f32(p.y + *oy);
    } else {
        *wx = p.wx;
        *wy = p.wy;
    }
}
// [verify2] engine.projectiles._set_wpos: SetPosition on the world grid (shadow + side-local rounding)
static void set_wpos(Projectile& p, double wx, double wy, double ox, double oy) {
    if (ox != 0.0 || oy != 0.0) {
        p.wx = wx;
        p.wy = wy;
        p.has_w = true;
        priv_set_wpos(p);
        p.x = f32(wx - ox);
        p.y = f32(wy - oy);
    } else {
        p.x = wx;
        p.y = wy;
    }
}

// engine.projectiles._cutoff_now: CProjectile::OnCutOffEnd (land; CollisionType None fires its payload);
// [VERIFY] CHarpoon::OnCutOffEnd @0x1003c8200: every sub-task fires at the harpoon's (carried) bloon, else terminate
static void cutoff_now(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    if (n.harpoon) {
        bool has_tb = n.move == MV_RTS ? p.mv.has_carried : p.has_target;
        i64 tb = n.move == MV_RTS ? p.mv.carried : p.target_bloon;
        Bloons& b = side.bloons;
        i64 r = has_tb ? b.row_of(tb) : -1;
        if (r < 0 || !b.alive[r]) {
            terminate(c, side, p, task);
            return;
        }
        p.landed = true;
        std::vector<int> idx;
        for (int i = 0; i < (int)n.children.size(); i++)
            if (!contains(n.disabled, i)) idx.push_back(i);
        run_proj_children(c, side, p, idx, true, r, (double)b.x[r], (double)b.y[r]);
        return;
    }
    p.landed = true;
    if (n.collision == COLL_NONE && !p.payload_fired) {
        set_payload_fired(p);
        run_proj_children(c, side, p, n.on_term, false, 0, p.x, p.y);
    }
}

// ---- Target (CTargetMovement) ----

static inline double w0f(double a) { return a < 0.0 ? f32(a + TWO_PI_F) : a; }  // projectiles._w0
static inline double wrap_ff(double a) {                                          // projectiles._wrap_f
    while (-PI_F > a) a = f32(a + TWO_PI_F);
    while (a > PI_F) a = f32(a - TWO_PI_F);
    return a;
}

// projectiles._angle_off (GetAngleBetweenVectors @0x1008d720a): degrees between the heading and bloon - pos
static double angle_off(const Projectile& p, double x, double y) {
    double dx = f32(x - p.x), dy = f32(y - p.y);
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) return 0.0;
    double hx = std::sin(p.heading), hy = -std::cos(p.heading);
    double cc = f32(f32(f32(hx * f32(dx / ln)) + f32(hy * f32(dy / ln))));
    cc = std::min(1.0, std::max(-1.0, cc));
    return f32((f32(std::acos(cc)) * 180.0) / PI_F);
}

// projectiles.homing_set: the movement's own target (+0x48), registered in SideState.homing
static void homing_set(Side& side, Projectile& p, bool has, i64 bid) {
    p.mv.has_tt = has;
    p.mv.tt = has ? bid : 0;
    if (!has) return;
    for (auto& e : side.homing)
        if (e.first == bid) {
            e.second.push_back(p.id);
            return;
        }
    side.homing.push_back({bid, std::vector<i64>{p.id}});
}

static Task* live_task(Side& side, i64 tid) {  // projectiles._live_task
    for (auto& t : side.tasks)
        if (t.id() == tid) return &t;
    for (auto& t : side.pending_tasks)
        if (t.id() == tid) return &t;
    return nullptr;
}

// engine.projectiles.homing_event (CTargetMovement::HandleEvent @0x100411656 / @0x100411686 / OnTargetLost)
void homing_event(Ctx& c, Side& side, int kind, i64 bid, bool has_new, i64 new_bid) {
    std::vector<i64> pids;
    bool found = false;
    for (size_t i = 0; i < side.homing.size(); i++)
        if (side.homing[i].first == bid) {
            pids = std::move(side.homing[i].second);
            side.homing.erase(side.homing.begin() + (long)i);
            found = true;
            break;
        }
    if (!found || pids.empty()) return;
    for (i64 pid : pids) {
        Task* t = live_task(side, pid);
        if (!t || !t->alive || t->kind != TK_PROJECTILE) continue;
        Projectile& p = t->p;
        if (p.node->move != MV_TARGET || !p.mv.has_tt || p.mv.tt != bid) continue;
        if (kind == HE_ESCAPED) {
            p.mv.has_tt = false;
            p.mv.tt = 0;
            if (p.mv.acs) p.mv.ttrav = 0.0;
            if (p.mv.term_no_target) terminate(c, side, p, *t);
        } else {
            homing_set(side, p, has_new, new_bid);
        }
    }
}

// CTargetMovement::OnCollision @0x100411776
static void target_on_collision(Projectile& p) {
    p.mv.has_tt = false;
    p.mv.tt = 0;
    if (p.mv.acs) p.mv.ttrav = 0.0;
}

// projectiles._seek (CTargetMovement::FindTarget @0x100411d0c): -1 or the row of this tick's target
static i64 seek(Ctx& c, Side& side, const Projectile& p, const MoveSpec& ms) {
    Scratch<i64> rows_s;  // [C4a] reused buffer
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, p.x, p.y, ms.target_range, p.can_hit_camo, false, &rows);
    if (rows.empty()) return -1;
    const Bloons& b = side.bloons;
    const double half = f32(ms.seek_angle);  // seek_angle_is_full_cone = False
    const bool cone = ms.seek_angle < 180.0;
    i64 best = -1;
    double bk = 0.0;
    for (i64 r : rows) {
        if (b.popped[r] || hit_before(c.d, b, p, r)) continue;
        if (cone && !(angle_off(p, (double)b.x[r], (double)b.y[r]) <= half)) continue;
        // ties: the last qualifying bloon in list order
        switch (ms.seek_mode) {
            case SEEK_FIRST: {  // max distance travelled, best starts at -1.0
                double d = (double)b.distance[r];
                if (d >= -1.0 && (best < 0 || d >= bk)) { best = r; bk = d; }
                break;
            }
            case SEEK_LAST: {
                double d = (double)b.distance[r];
                if (best < 0 || d <= bk) { best = r; bk = d; }
                break;
            }
            case SEEK_CLOSE: {
                float dx = b.x[r] - (float)p.x, dy = b.y[r] - (float)p.y;
                float xx = dx * dx, yy = dy * dy;
                float d2 = xx + yy;
                if (best < 0 || (double)d2 <= bk) { best = r; bk = (double)d2; }
                break;
            }
            default: {  // SEEK_STRONG: max file RBE
                double k = (double)c.d.bloons[b.type_idx[r]].rbe;
                if (best < 0 || k >= bk) { best = r; bk = k; }
                break;
            }
        }
    }
    return best;
}

// [WS9] engine.weapons.draw_target_range (CBaseTower::GetDrawTargetRange @0x1002b373a): the spotter's range for
// ActivateCutOffFromSpotter
static double draw_target_range(Ctx& c, const Tower& t) {
    const TowerSpec& ts = spec_of(c.s, t);
    if (ts.use_default_range_circle) return f32(mod_value(t.mods, KM::TargetRange, f32(ts.default_range_size)));
    double best = 0.0;
    for (size_t i = 0; i < ts.weapons.size(); i++) {
        const WeaponSpec* w = ts.weapons[i].get();
        if (!w || i >= t.weapons.size() || !slot_enabled(t, (i64)i)) continue;
        double r = f32(mod_value(t.mods, KM::TargetRange, w->target_range));
        if (r > best && !w->manually_fired && w->show_range) best = r;
    }
    return best;
}

// CTargetMovement::Process @0x10041195c (engine.projectiles._move_target)
static void move_target(Ctx& c, Side& side, Projectile& p, Task& task) {
    const MoveSpec& ms = *p.node->mvs;
    MvState& m = p.mv;
    Bloons& b = side.bloons;
    i64 row = -1;
    if (m.has_tt) {
        i64 r = b.row_of(m.tt);
        if (r < 0 || !b.alive[r] || b.popped[r] || hit_before(c.d, b, p, r)) {
            m.has_tt = false;  // 0x1004119bc
            m.tt = 0;
        } else {
            row = r;
        }
    }
    if (row < 0) {
        row = seek(c, side, p, ms);  // used, not stored
        if (row < 0 && m.term_no_target) {
            terminate(c, side, p, task);  // no move this tick
            return;
        }
    }
    double dx = m.tdx, dy = m.tdy;
    if (row >= 0) {
        double lim = f32(f32(f32(f32(ms.turn_speed) * DT) * PI_F) / 180.0);
        // 0x100411a0e: atan2f(bloon GetXY - projectile GetXY), world positions, float32
        double wx, wy, ox, oy;
        get_wpos(side, p, &wx, &wy, &ox, &oy);
        double want = std::atan2((float)f32(f32((double)b.y[row] + oy) - wy), (float)f32(f32((double)b.x[row] + ox) - wx));
        double cur = w0f(f32(std::atan2(dy, dx)));
        double diff = wrap_ff(f32(want - cur));
        double nl = f32(-lim);
        double lo = diff > nl ? diff : nl;  // max(f32(-lim), diff)
        double delta = lim < diff ? lim : lo;
        double ang = wrap_ff(f32(cur + delta));
        double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
        dx = f32(f32(std::cos(ang)) * ln);
        dy = f32(f32(std::sin(ang)) * ln);
        m.tdx = dx;
        m.tdy = dy;
    }
    double s = f32(f32(snap_value(p.snap, KM::ProjectileSpeed, p.speed)) * DT);
    double tr = m.ttrav;
    if (tr >= 0.0) {
        m.ttrav = f32(s + tr);
    } else if (m.acs) {
        double ex = f32(m.spx - p.x), ey = f32(m.spy - p.y);
        if (m.spot_r2 >= f32(f32(ex * ex) + f32(ey * ey))) m.ttrav = 0.0;
    }
    step_world(side, p, f32(s * dx), f32(s * dy));  // [tv2-ace] world grid
    p.heading = std::atan2(dx, -dy);
    p.travelled = m.ttrav;
    double co = f32(ms.cutoff);
    if (co > 0.0 && m.ttrav >= co) {
        cutoff_now(c, side, p, task);
        terminate(c, side, p, task);
    }
}

// ---- GoToTarget (CGoToTargetMovement) ----

// CGoToTargetMovement::Process @0x1003f9b20 (engine.projectiles._move_goto; numpy float32 scalars)
static void move_goto(Ctx& c, Side& side, Projectile& p, Task& task) {
    MvState& m = p.mv;
    double wx, wy, fx, fy;
    get_wpos(side, p, &wx, &wy, &fx, &fy);
    const float px = (float)m.gpx + (float)fx, py = (float)m.gpy + (float)fy;
    const float dx = px - (float)wx, dy = py - (float)wy;
    const float xx = dx * dx, yy = dy * dy;
    const float d2 = xx + yy;
    if (0.001f >= d2) {
        on_cutoff_end(c, side, p);
        terminate(c, side, p, task);
        return;
    }
    const float ln = (float)std::sqrt((double)d2);
    const float ux = dx / ln, uy = dy / ln;
    const float sp = (float)p.node->speed, dt = (float)DT;
    const float sx = sp * ux, sy = sp * uy;
    const float tx = dt * sx, ty = dt * sy;
    const float nx = (float)wx + tx, ny = (float)wy + ty;
    const float ex = px - nx, ey = py - ny;
    const float ea = ex * ux, eb = ey * uy;
    const float dot = ea + eb;
    if (0.0f > dot) set_wpos(p, (double)px, (double)py, fx, fy);
    else set_wpos(p, (double)nx, (double)ny, fx, fy);
}

// CGoToTargetMovement::OnCollision @0x1003f98da (engine.projectiles._goto_retarget)
static void goto_retarget(Ctx& c, Side& side, Projectile& p, Task& task) {
    MvState& m = p.mv;
    if (!m.armed) return;
    const MoveSpec& ms = *p.node->mvs;
    Scratch<i64> rows_s;  // [C4a] reused buffer
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, p.x, p.y, ms.next_target_range, true, true, &rows);
    const Bloons& b = side.bloons;
    i64 best = -1;
    float best_d = 1e37f;
    const float fpx = (float)p.x, fpy = (float)p.y;
    for (i64 r : rows) {
        if (b.underground[r] || hit_before(c.d, b, p, r)) continue;
        float dx = b.x[r] - fpx, dy = b.y[r] - fpy;
        float xx = dx * dx, yy = dy * dy;
        float d2 = xx + yy;
        if (best_d > d2) {
            best = r;
            best_d = d2;
        }
    }
    if (best < 0) {
        if (ms.destroy_when_no_target) terminate(c, side, p, task);
        return;
    }
    m.gpx = (double)b.x[best];
    m.gpy = (double)b.y[best];
}

// ---- MotionCurve (CMotionCurveMovement; CCubicBezier cache of 300 samples) ----

static const double INV_2_31 = 4.656612873077393e-10;

// projectiles._bez_pt (GetValue_internal, float32)
static inline void bez_pt(const std::array<double, 8>& q, double t, double* ox, double* oy) {
    t = f32(t);
    double u = f32(1.0 - t);
    double u2 = f32(u * u), u3 = f32(u * u2), t2 = f32(t * t), t3 = f32(t2 * t);
    double out[2];
    for (int k = 0; k < 2; k++) {
        double p0 = q[k], p1 = q[2 + k], p2 = q[4 + k], p3 = q[6 + k];
        double a = f32(f32(u3 * p0) + f32(u2 * f32(t * f32(3.0 * p1))));
        a = f32(a + f32(u * f32(t2 * f32(3.0 * p2))));
        out[k] = f32(a + f32(t3 * p3));
    }
    *ox = out[0];
    *oy = out[1];
}
static inline double sample_t(i64 k) { return f32(f32((double)k) / 300.0); }

// projectiles._bez_len: the change of |B(t)| summed over the cache (not the arc length)
static double bez_len(const std::array<double, 8>& q) {
    double run = 0.0, prev = 0.0, first = 0.0;
    for (i64 i = 0; i < 300; i++) {
        double x, y;
        bez_pt(q, sample_t(i), &x, &y);
        double mag = f32(std::sqrt(f32(f32(x * x) + f32(y * y))));
        run = f32(std::fabs(f32(mag - prev)) + run);
        prev = mag;
        if (i == 0) first = run;
    }
    return f32(run - first);
}

// projectiles._rot_pt: polar rotation of a curve point (float32)
static inline void rot_pt(double x, double y, double rot, double* ox, double* oy) {
    double phi = f32(std::atan2(y, x));
    if (phi < 0.0) phi = f32(phi + TWO_PI_F);
    phi = f32(phi + rot);
    double r = f32(std::sqrt(f32(f32(x * x) + f32(y * y))));
    *ox = f32(f32(std::cos(phi)) * r);
    *oy = f32(f32(std::sin(phi)) * r);
}

// [hand] the tower's hand flag (CBaseTower+0x33e; TowerCommand switch_hand): true = left
static bool tower_left_hand(const Tower* tw) {
    if (!tw) return false;
    static const int k_hand = intern("hand");
    const Val* v = dget(tw->flags, k_hand);
    return v && ((v->t == Val::INT && v->i) || (v->t == Val::BOOL && v->b));
}

// projectiles._init_curve (CMotionCurveMovement::OnWeaponFired @0x1003fcbdc; one tower-RNG draw @0x1003fcd15)
static void init_curve(Ctx& c, Projectile& p, const MoveSpec& ms, TCtx& t) {
    MvState& m = p.mv;
    double dx = f32(std::sin(p.heading)), dy = f32(-std::cos(p.heading));
    double ang = f32(std::atan2(dy, dx));
    if (ang < 0.0) ang = f32(ang + TWO_PI_F);
    // [hand] a left-handed tower mirrors every curve (y -> -y) and negates AngleOffset (projectiles._init_curve)
    const bool left = tower_left_hand(tctx_tower(t));
    double off = f32(ms.angle_offset);
    double rot = f32(ang + (left ? f32(-off) : off));
    bool has_scale = ms.scale_by_dir;
    double scale = 1.0;
    if (has_scale && t.has_tp) scale = f32(std::hypot(f32(t.tpx) - p.x, f32(t.tpy) - p.y));
    auto cs = std::make_shared<CurveSet>();
    cs->pts.reserve(ms.curves.size());
    for (const auto& src : ms.curves) {
        std::array<double, 8> q;
        for (int k = 0; k < 4; k++) {
            double x, y;
            rot_pt(f32(src[2 * k]), left ? f32(-f32(src[2 * k + 1])) : f32(src[2 * k + 1]), rot, &x, &y);
            if (has_scale) {
                x = f32(x * scale);
                y = f32(y * scale);
            }
            q[2 * k] = x;
            q[2 * k + 1] = y;
        }
        cs->pts.push_back(q);
    }
    cs->lens.reserve(cs->pts.size());
    for (const auto& q : cs->pts) cs->lens.push_back(bez_len(q));
    // [C4a] pts_v / lens_v stay None: mv_to_val builds the tuples from pts / lens (curve_tuples)
    m.cs = cs;
    m.cox = f32(p.x);
    m.coy = f32(p.y);
    m.cidx = 0;
    m.cs_s = 0.0;
    m.cwaited = 0.0;
    i64 r = 0;
    bool has_r = tctx_tower(t) != nullptr && tower_rng_next(c, t, &r);  // drawn even without RandomDelay
    double rd = f32(ms.random_delay);
    m.cdelay = has_r ? f32(f32(f32((double)r) * f32(INV_2_31)) * rd) : 0.0;
}

// CMotionCurveMovement::Process @0x1003fcd82 (engine.projectiles._move_curve)
static void move_curve(Ctx& c, Side& side, Projectile& p, Task& task) {
    const MoveSpec& ms = *p.node->mvs;
    MvState& m = p.mv;
    const double dt = DT;
    if (m.cdelay > m.cwaited) {
        m.cwaited = f32(m.cwaited + dt);
        return;
    }
    const double spd = p.node->speed;  // f32(Speed)
    double s = f32(f32(spd * dt) + m.cs_s);
    m.cs_s = s;
    const CurveSet& cs = *m.cs;
    i64 i = m.cidx;
    if (i >= (i64)cs.pts.size()) {
        if (p.landed) return;
        cutoff_now(c, side, p, task);
        if (ms.terminate_at_end) terminate(c, side, p, task);
        return;
    }
    double ln = cs.lens[(size_t)i];
    if (ln == 0.0 || !(f32(s / ln) < 1.0)) {
        m.cs_s = 0.0;
        m.cidx = i + 1;
        return;
    }
    double t = f32(s / ln);
    const auto& q = cs.pts[(size_t)i];
    i64 k = (i64)f32(299.0 * t);
    double lx, ly;
    bez_pt(q, sample_t(k), &lx, &ly);
    double t2 = f32(f32(f32(spd * dt) + s) / ln);
    double tc = t2;  // min(max(t2, 0.0), 1.0)
    if (0.0 > tc) tc = 0.0;
    if (1.0 < tc) tc = 1.0;
    i64 k2 = (i64)f32(299.0 * tc);
    double nx2, ny2;
    bez_pt(q, sample_t(k2), &nx2, &ny2);
    if (nx2 != lx || ny2 != ly) p.heading = std::atan2(nx2 - lx, -(ny2 - ly));
    double wx0, wy0, fx, fy;
    get_wpos(side, p, &wx0, &wy0, &fx, &fy);
    double nwx = f32(f32(m.cox + fx) + lx), nwy = f32(f32(m.coy + fy) + ly);
    p.travelled = f32(p.travelled + f32(std::hypot(nwx - wx0, nwy - wy0)));
    set_wpos(p, nwx, nwy, fx, fy);
}

// ---- RotateAroundTower (CRotateAroundTowerMovement) ----

// projectiles._orbit_pos: tower + Offset * GetVector2FromAngle(angle) (float32; the angle via math.radians)
static inline void orbit_pos(double cx, double cy, double angle_deg, double off, double* ox, double* oy) {
    double a = angle_deg * DEG_TO_RAD;
    double vx = f32(std::cos(a)), vy = f32(std::sin(a));
    double o = f32(off);
    *ox = f32(f32(cx) + f32(vx * o));
    *oy = f32(f32(cy) + f32(vy * o));
}

// CRotateAroundTowerMovement::Process @0x10040fdb0 (engine.projectiles._move_rotate)
static void move_rotate(Ctx& c, Side& side, Projectile& p, Task& task) {
    const MoveSpec& ms = *p.node->mvs;
    MvState& m = p.mv;
    Tower* tw = p.owner_tower ? side.tower(p.owner_tower) : nullptr;
    if (tw) {
        m.rcx = f32(tw->x);
        m.rcy = f32(tw->y);
    }
    double step = f32(f32(ms.speed_raw * f32(DT)) * (tower_left_hand(tw) ? -1.0 : 1.0));  // [hand] -1 left
    m.rangle = f32(step + m.rangle);
    m.rturned = f32(m.rturned + std::fabs(step));
    double wx, wy, fx, fy;
    get_wpos(side, p, &wx, &wy, &fx, &fy);
    double ox, oy;
    orbit_pos(f32(m.rcx + fx), f32(m.rcy + fy), m.rangle, ms.offset, &ox, &oy);  // [verify2] world
    set_wpos(p, ox, oy, fx, fy);
    p.heading = m.rangle * DEG_TO_RAD + PI_D;  // tangent (sim frame), cosmetic
    double init = f32(ms.initial_angle);
    if (ms.terminate_on_rev && (init > m.rangle || m.rangle >= f32(init + 360.0))) terminate(c, side, p, task);
}

// ---- ReturnToSender (CReturnToSenderMovement, ES 5.8) ----

static inline void norm_f(double dx, double dy, double* ox, double* oy) {  // projectiles._norm
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) {
        *ox = f32(dx);
        *oy = f32(dy);
    } else {
        *ox = f32(dx / ln);
        *oy = f32(dy / ln);
    }
}
static void rts_return_to_origin(Projectile& p) {  // ReturnToOrigin @0x10040398c
    norm_f(f32(p.mv.rox - p.x), f32(p.mv.roy - p.y), &p.mv.rdx, &p.mv.rdy);
    p.mv.returning = true;
}

// CReturnToSenderMovement::Process @0x100403a9a (engine.projectiles._move_rts)
static void move_rts(Ctx& c, Side& side, Projectile& p, Task& task) {
    MvState& m = p.mv;
    Bloons& b = side.bloons;
    i64 r = m.has_carried ? b.row_of(m.carried) : -1;
    if (r < 0 || !b.alive[r]) {
        m.has_carried = false;
        m.carried = 0;
        p.has_target = false;
        terminate(c, side, p, task);
        return;
    }
    if (!m.returning) norm_f(f32((double)b.x[r] - p.x), f32((double)b.y[r] - p.y), &m.rdx, &m.rdy);
    const double dx = m.rdx, dy = m.rdy;
    const double spd = m.returning ? m.rret : m.rspeed;
    const double sx = f32(f32(dx * spd) * DT), sy = f32(f32(dy * spd) * DT);
    step_world(side, p, sx, sy);  // [verify2] world grid
    p.travelled = f32(p.travelled + f32(std::hypot(sx, sy)));
    const double ox = m.rox, oy = m.roy;
    if (m.returning) {
        float gox, goy;
        field_origin(side, &gox, &goy);
        // [verify2] PullTarget on the world grid
        grid_mark_moved(side.grid, r);  // [C4a] the grid's cell windows no longer bound this row
        b.x[r] = (float)f32(f32(f32((double)b.x[r] + gox) + sx) - gox);
        b.y[r] = (float)f32(f32(f32((double)b.y[r] + goy) + sy) - goy);
        double passed = f32(f32(f32(oy - p.y) * sy) + f32(f32(ox - p.x) * sx));
        if (passed <= 0.0) {
            b.x[r] = (float)ox;
            b.y[r] = (float)oy;
        }
        double reached = f32(f32(f32(oy - p.y) * dy) + f32(f32(ox - p.x) * dx));
        if (reached <= 0.0) {
            if (!m.start_on_target) cutoff_now(c, side, p, task);
            terminate(c, side, p, task);
        }
        return;
    }
    double tx = f32((double)b.x[r] - p.x), ty = f32((double)b.y[r] - p.y);
    const double rad = 10.0;  // UnknownsConfig.return_to_sender_target_radius (the bridge requires the defaults)
    if (f32(rad * rad) >= f32(f32(ty * ty) + f32(tx * tx)) || f32(f32(ty * dy) + f32(tx * dx)) <= 0.0)
        rts_return_to_origin(p);
}

// OnWeaponFired @0x100403814 (engine.projectiles._rts_fire): lock the target; StartOnTarget jumps onto it, runs the
// collision tasks at once (BloonChipperSuck) and turns back; prev keeps the launch point [seg-b]
static void rts_fire(Ctx& c, Side& side, Projectile& p, Task& task, const MoveSpec& ms, TCtx& t) {
    MvState& m = p.mv;
    m.rox = f32(p.x);
    m.roy = f32(p.y);
    m.returning = false;
    m.start_on_target = ms.start_on_target;
    m.rspeed = p.node->speed;
    m.rret = ms.return_speed;
    m.rdx = 0.0;
    m.rdy = 0.0;
    m.has_carried = false;
    m.carried = 0;
    Bloons& b = side.bloons;
    i64 r = t.has_target ? b.row_of(t.target_bloon) : -1;
    if (r < 0 || !b.alive[r]) return;
    m.has_carried = true;
    m.carried = b.id[r];
    set_bloon_flags(b, r, BF_LOCKED, 0);
    if (!m.start_on_target) return;
    p.x = f32((double)b.x[r]);
    p.y = f32((double)b.y[r]);
    on_collision(c, side, p, task, r);
    rts_return_to_origin(p);
}

// ---- RBEProjectile (CRBELimitedProjectile) ----

static int k_rbe_max = -1, k_rbe_cur = -1, k_rbe_min_trav = -1, k_rbe_filter = -1;
static void rbe_keys() {
    if (k_rbe_max >= 0) return;
    k_rbe_max = intern("rbe_max");
    k_rbe_cur = intern("rbe_cur");
    k_rbe_min_trav = intern("rbe_min_trav");
    k_rbe_filter = intern("rbe_filter");
}

// projectiles.true_rbe (CBloon::GetTrueRBE @0x1001729a0)
static i64 proj_true_rbe(const Data& d, int ti, double max_health) {
    const BloonType& bt = d.bloons[ti];
    return bt.rbe - py_int(f32(bt.initial_health)) + py_int(max_health);
}

// CRBELimitedProjectile::OnCollision @0x10038deb2 (engine.projectiles._rbe_on_collision)
static void rbe_on_collision(Ctx& c, Side& side, Projectile& p, Task& task, i64 row) {
    const TaskNode& n = *p.node;
    MvState& m = p.mv;
    Bloons& b = side.bloons;
    if (m.rbe_cur >= m.rbe_max) {
        terminate(c, side, p, task);
        return;
    }
    const std::vector<float>& lens = side.ms->lens;
    i64 ri = std::min(std::max(b.route[row], (i64)0), (i64)lens.size() - 1);
    double plen = f32((double)lens[(size_t)ri]);
    double frac = plen != 0.0 ? f32((double)b.distance[row] / plen) : 0.0;
    if (m.rbe_min_trav > frac) return;
    if (n.rbe_filter.active && !filter_accepts(b, row, n.rbe_filter)) return;
    double tr = (double)proj_true_rbe(c.d, (int)b.type_idx[row], (double)b.max_health[row]);
    i64 rbe = py_int(f32(f32(f32(tr) + (double)b.health[row]) - (double)b.max_health[row]));
    rbe = (i64)((u64)rbe & 0xFFFFFFFFull);
    i64 remaining = m.rbe_max > m.rbe_cur ? m.rbe_max - m.rbe_cur : 0;
    m.rbe_cur = (i64)((u64)(m.rbe_cur + rbe) & 0xFFFFFFFFull);
    rbe_keys();
    if (!p.lazy_priv) dset(p.priv, k_rbe_cur, Val::in(m.rbe_cur));  // [C4a] a lazy dict exports mv.rbe_cur
    run_proj_children(c, side, p, n.on_hit, true, row, p.x, p.y, true, std::min(rbe, remaining));
    if (m.rbe_cur >= m.rbe_max) {
        terminate(c, side, p, task);
        return;
    }
    if (n.collision == COLL_ONCE && c.d.bloons[b.type_idx[row]].is_moab) hit_moab_add(p, b.id[row]);
    movement_on_collision(c, side, p, task);
}

// ---- the bloon store (CBloonStore, Bloonchipper) ----

// engine.weapons.store_can_fire (CBloonStore::CanFire @0x100356196): False while a MOAB-class bloon is stored, else
// the load (Ceramic 3, other bloons 1) must be below the cap; dead bloons leave the store first
bool store_can_fire(const Data& d, Side& side, WeaponSt& ws, const WeaponSpec& w) {
    static int k_store = intern("bloon_store");
    Val* v = dget_mut(ws.priv, k_store);
    i64 load = 0;
    if (v && (v->t == Val::LIST || v->t == Val::TUPLE) && !v->l.empty()) {
        const Bloons& b = side.bloons;
        size_t w = 0;  // [C4a] in-place stable filter (no new list per tick)
        for (size_t k = 0; k < v->l.size(); k++) {
            i64 r = b.row_of(v->l[k].i);
            if (r < 0 || !b.alive[r]) continue;
            if (w != k) v->l[w] = std::move(v->l[k]);
            w++;
        }
        v->l.resize(w);
        int mi = d.type_of(K::MOAB);
        i64 moab_flag = mi >= 0 ? d.bloons[mi].flag : 0x1000;
        i64 ceramic_flag = d.ceramic_idx >= 0 ? d.bloons[d.ceramic_idx].flag : -1;
        for (auto& x : v->l) {
            i64 flag = d.bloons[b.type_idx[b.row_of(x.i)]].flag;
            if (flag >= moab_flag) return false;
            load += flag == ceramic_flag ? 3 : 1;
        }
    }
    return load < w.store_cap;
}

// ---- spec compile, import / export ----

// node_from extension for Projectile nodes (the "mvs" / "harpoon" / "rbe" keys of static.py _c_projectile)
bool move_node_from(PyObject* d, TaskNode* n) {
    if (!dk_bool(d, "harpoon", &n->harpoon)) return false;
    PyObject* rb = getk(d, "rbe");  // None or (MaxRBE, MinRequiredPathTraversal f32, filter pack, filter value)
    if (!rb) return false;
    if (rb != Py_None) {
        Seq s(rb);
        if (!s.ok() || s.size() != 4 || !as_i64(s[0], &n->rbe_max) || !as_f64(s[1], &n->rbe_min_trav) ||
            !filter_from(s[2], &n->rbe_filter))
            return false;
        n->rbe = true;
        n->rbe_filter_v = s[3] == Py_None ? Val::none() : Val::ob(s[3]);
    }
    PyObject* mo = getk(d, "mvs");
    if (!mo) return false;
    if (mo == Py_None) return true;
    auto ms = std::make_shared<MoveSpec>();
    i64 mode;
    bool ok = dk_f64(mo, "turn_speed", &ms->turn_speed) && dk_f64(mo, "target_range", &ms->target_range) &&
              dk_f64(mo, "seek_angle", &ms->seek_angle) && dk_f64(mo, "cutoff", &ms->cutoff) &&
              dk_bool(mo, "seek_new_target", &ms->seek_new_target) && dk_bool(mo, "acs", &ms->acs) &&
              dk_bool(mo, "term_no_target", &ms->term_no_target) && dk_i64(mo, "seek_mode", &mode) &&
              dk_f64(mo, "next_target_range", &ms->next_target_range) &&
              dk_bool(mo, "destroy_when_no_target", &ms->destroy_when_no_target) &&
              dk_f64(mo, "angle_offset", &ms->angle_offset) && dk_f64(mo, "random_delay", &ms->random_delay) &&
              dk_bool(mo, "scale_by_dir", &ms->scale_by_dir) && dk_bool(mo, "terminate_at_end", &ms->terminate_at_end) &&
              dk_f64(mo, "initial_angle", &ms->initial_angle) && dk_f64(mo, "offset", &ms->offset) &&
              dk_bool(mo, "terminate_on_rev", &ms->terminate_on_rev) &&
              dk_bool(mo, "start_on_target", &ms->start_on_target) && dk_f64(mo, "return_speed", &ms->return_speed) &&
              dk_f64(mo, "speed_raw", &ms->speed_raw);
    if (!ok) return false;
    ms->seek_mode = (int)mode;
    PyObject* cv = getk(mo, "curves");
    if (!cv) return false;
    Seq cs(cv);
    if (!cs.ok()) return false;
    for (Py_ssize_t i = 0; i < cs.size(); i++) {
        Seq pts(cs[i]);
        if (!pts.ok() || pts.size() != 4) { PyErr_SetString(PyExc_ValueError, "MotionCurve curve"); return false; }
        std::array<double, 8> q;
        for (int k = 0; k < 4; k++) {
            Seq xy(pts[k]);
            if (!xy.ok() || xy.size() != 2 || !as_f64(xy[0], &q[2 * k]) || !as_f64(xy[1], &q[2 * k + 1])) return false;
        }
        ms->curves.push_back(q);
    }
    n->mvs = ms;
    return true;
}

static bool pair_of(const Val* v, double* a, double* b) {
    if (!v || (v->t != Val::TUPLE && v->t != Val::LIST) || v->l.size() != 2) return false;
    const Val &x = v->l[0], &y = v->l[1];
    if ((x.t != Val::FLT && x.t != Val::INT) || (y.t != Val::FLT && y.t != Val::INT)) return false;
    *a = x.t == Val::FLT ? x.f : (double)x.i;
    *b = y.t == Val::FLT ? y.f : (double)y.i;
    return true;
}
static bool num_of(const Val* v, double* a) {
    if (!v || (v->t != Val::FLT && v->t != Val::INT)) return false;
    *a = v->t == Val::FLT ? v->f : (double)v->i;
    return true;
}
static bool opt_int_of(const Val* v, bool* has, i64* x) {
    if (!v) return false;
    if (v->t == Val::NONE) { *has = false; *x = 0; return true; }
    if (v->t != Val::INT) return false;
    *has = true;
    *x = v->i;
    return true;
}

static int k_mv_keys_ready = 0;
static int KMV_dir, KMV_target, KMV_travelled, KMV_acs, KMV_tnt, KMV_spot, KMV_spot_r2, KMV_point, KMV_armed,
    KMV_curves, KMV_lens, KMV_origin, KMV_idx, KMV_s, KMV_waited, KMV_delay, KMV_center, KMV_angle, KMV_turned,
    KMV_returning, KMV_sot, KMV_speed, KMV_rspeed, KMV_carried;
static void mv_keys() {
    if (k_mv_keys_ready) return;
    k_mv_keys_ready = 1;
    KMV_dir = intern("dir"); KMV_target = intern("target"); KMV_travelled = intern("travelled");
    KMV_acs = intern("acs"); KMV_tnt = intern("term_no_target"); KMV_spot = intern("spot");
    KMV_spot_r2 = intern("spot_r2"); KMV_point = intern("point"); KMV_armed = intern("armed");
    KMV_curves = intern("curves"); KMV_lens = intern("lens"); KMV_origin = intern("origin"); KMV_idx = intern("idx");
    KMV_s = intern("s"); KMV_waited = intern("waited"); KMV_delay = intern("delay"); KMV_center = intern("center");
    KMV_angle = intern("angle"); KMV_turned = intern("turned"); KMV_returning = intern("returning");
    KMV_sot = intern("start_on_target"); KMV_speed = intern("speed"); KMV_rspeed = intern("return_speed");
    KMV_carried = intern("carried");
}

static inline Val vpair(double a, double b) { return Val::tuple({Val::fl(a), Val::fl(b)}); }

// private["mv"] of a non-Forward movement, in Python's key order
static Val mv_to_val(const Projectile& p) {
    mv_keys();
    const MvState& m = p.mv;
    Dict d;
    d.push_back(KV{K::type, p.node->move_type_v});
    switch (p.node->move) {
        case MV_TARGET:
            d.push_back(KV{KMV_dir, vpair(m.tdx, m.tdy)});
            d.push_back(KV{KMV_target, Val::opt_int(m.has_tt, m.tt)});
            d.push_back(KV{KMV_travelled, Val::fl(m.ttrav)});
            d.push_back(KV{KMV_acs, Val::bo(m.acs)});
            d.push_back(KV{KMV_tnt, Val::bo(m.term_no_target)});
            if (m.has_spot) {
                d.push_back(KV{KMV_spot, vpair(m.spx, m.spy)});
                d.push_back(KV{KMV_spot_r2, Val::fl(m.spot_r2)});
            }
            break;
        case MV_GOTO:
            d.push_back(KV{KMV_point, vpair(m.gpx, m.gpy)});
            d.push_back(KV{KMV_armed, Val::bo(m.armed)});
            break;
        case MV_CURVE:
            if (m.cs && m.cs->pts_v.t == Val::NONE) {
                // [C4a] a native init_curve's set: ((x, y) x 4) per curve and the lengths, as floats
                std::vector<Val> cv, lv;
                for (const auto& q : m.cs->pts) {
                    std::vector<Val> pv;
                    for (int k = 0; k < 4; k++) pv.push_back(vpair(q[2 * k], q[2 * k + 1]));
                    cv.push_back(Val::tuple(std::move(pv)));
                }
                for (double ln : m.cs->lens) lv.push_back(Val::fl(ln));
                d.push_back(KV{KMV_curves, Val::tuple(std::move(cv))});
                d.push_back(KV{KMV_lens, Val::tuple(std::move(lv))});
            } else {
                d.push_back(KV{KMV_curves, m.cs ? m.cs->pts_v : Val::tuple({})});
                d.push_back(KV{KMV_lens, m.cs ? m.cs->lens_v : Val::tuple({})});
            }
            d.push_back(KV{KMV_origin, vpair(m.cox, m.coy)});
            d.push_back(KV{KMV_idx, Val::in(m.cidx)});
            d.push_back(KV{KMV_s, Val::fl(m.cs_s)});
            d.push_back(KV{KMV_waited, Val::fl(m.cwaited)});
            d.push_back(KV{KMV_delay, Val::fl(m.cdelay)});
            break;
        case MV_ROTATE:
            d.push_back(KV{KMV_center, vpair(m.rcx, m.rcy)});
            d.push_back(KV{KMV_angle, Val::fl(m.rangle)});
            d.push_back(KV{KMV_turned, Val::fl(m.rturned)});
            break;
        case MV_RTS:
            d.push_back(KV{KMV_origin, vpair(m.rox, m.roy)});
            d.push_back(KV{KMV_returning, Val::bo(m.returning)});
            d.push_back(KV{KMV_sot, Val::bo(m.start_on_target)});
            d.push_back(KV{KMV_speed, Val::fl(m.rspeed)});
            d.push_back(KV{KMV_rspeed, Val::fl(m.rret)});
            d.push_back(KV{KMV_dir, vpair(m.rdx, m.rdy)});
            d.push_back(KV{KMV_carried, Val::opt_int(m.has_carried, m.carried)});
            break;
        default: break;
    }
    return Val::dict(std::move(d));
}

// [C4a] the private dict of a natively spawned projectile (Projectile::lazy_priv): the keys spawn_projectile builds,
// in its order, from the node's constants and the typed mirrors (none of them changes after the spawn except
// rbe_cur, mirrored in mv.rbe_cur), then the keys added after "mv" (p.priv)
static Dict lazy_priv_dict(const Projectile& p) {
    const TaskNode& n = *p.node;
    Dict d;
    d.reserve(23 + p.priv.size());
    d.push_back(KV{K2::radius, Val::fl(n.radius)});
    d.push_back(KV{K2::collision, Val::in(n.collision)});
    d.push_back(KV{K2::on_hit, n.on_hit_v});
    d.push_back(KV{K2::on_term, n.on_term_v});
    d.push_back(KV{K2::dmg_type, n.dmg_type_v});
    d.push_back(KV{K2::dmg_types, n.dmg_types_v});
    d.push_back(KV{K2::only_target, Val::bo(n.only_target)});
    d.push_back(KV{K2::ignore_status, n.ignore_status_v});
    d.push_back(KV{K2::filter, n.filter_v});
    d.push_back(KV{K2::underground_ok, Val::bo(p.underground_ok)});
    d.push_back(KV{K2::lifetime, Val::opt_fl(p.has_lt, p.lt)});
    d.push_back(KV{K2::terminate_on_zero, Val::bo(n.terminate_on_zero)});
    d.push_back(KV{K2::remove_on_round_end, Val::bo(n.remove_on_round_end)});
    d.push_back(KV{K2::grows_on_round_end, Val::bo(n.grows_on_round_end)});
    d.push_back(KV{K2::term_tasks_only_at_zero, Val::bo(n.term_tasks_only_at_zero)});
    d.push_back(KV{K2::terminate_on_tower_removed, Val::bo(n.terminate_on_tower_removed)});
    d.push_back(KV{K2::only_past_cutoff, Val::bo(n.only_past_cutoff)});
    d.push_back(KV{K2::weapon_slot, Val::opt_int(p.has_weapon_slot, p.weapon_slot)});
    if (n.rbe) {
        rbe_keys();
        d.push_back(KV{k_rbe_max, Val::in(p.mv.rbe_max)});
        d.push_back(KV{k_rbe_cur, Val::in(p.mv.rbe_cur)});
        d.push_back(KV{k_rbe_min_trav, Val::fl(p.mv.rbe_min_trav)});
        d.push_back(KV{k_rbe_filter, n.rbe_filter_v});
    }
    if (n.move != MV_NONE && n.move != MV_FORWARD) {
        d.push_back(KV{K2::mv, mv_to_val(p)});
    } else {
        Dict m;
        m.push_back(KV{K::type, n.move_type_v});
        if (n.move == MV_FORWARD) {
            m.push_back(KV{K2::fdir, Val::tuple({Val::fl(p.fdx), Val::fl(p.fdy), Val::fl(p.fdh)})});
            if (p.has_cutoff) m.push_back(KV{K2::cutoff, Val::fl(p.cutoff)});
        }
        d.push_back(KV{K2::mv, Val::dict(std::move(m))});
    }
    for (auto& kv : p.priv) {
        if (p.wkey && kv.k == K2::wpos) d.push_back(KV{K2::wpos, Val::tuple({Val::fl(p.wx), Val::fl(p.wy)})});
        else d.push_back(kv);
    }
    return d;
}

// [C4a] turn a lazy private dict into the full one (the imported form): for a writer that needs a position among the
// spawn-built keys (package 8's legacy power roots put "task" first). Afterwards the projectile is handled as an
// imported one (rbe_cur and wpos written into the dict, mv rebuilt from MvState on export)
void proj_priv_materialize(Projectile& p) {
    if (!p.lazy_priv || !p.node) return;
    p.priv = lazy_priv_dict(p);
    p.lazy_priv = false;
    p.wkey = false;
}

PyObject* proj_priv_to_py(const Projectile& p) {
    if (p.lazy_priv && p.node) return dict_to_py(lazy_priv_dict(p));
    int mv = p.node ? p.node->move : MV_NONE;
    if (mv == MV_NONE || mv == MV_FORWARD) return dict_to_py(p.priv);
    Dict copy = p.priv;
    dset(copy, K2::mv, mv_to_val(p));
    return dict_to_py(copy);
}

bool proj_term_on_tower_removed(const Projectile& p) {
    if (p.lazy_priv && p.node) return p.node->terminate_on_tower_removed;
    const Val* term = dget(p.priv, K2::terminate_on_tower_removed);
    return term && term->truthy();
}

void proj_terminate(Ctx& c, Side& side, Task& task) { terminate(c, side, task.p, task); }

// private["mv"] (and the RBE keys) -> MvState; TypeError on a shape the movement does not have
bool mv_import(Projectile& p) {
    const TaskNode& n = *p.node;
    MvState& m = p.mv;
    m = MvState();
    if (n.rbe) {
        rbe_keys();
        const Val* a = dget(p.priv, k_rbe_max);
        const Val* b = dget(p.priv, k_rbe_cur);
        const Val* t = dget(p.priv, k_rbe_min_trav);
        if (!a || !b || !t || a->t != Val::INT || b->t != Val::INT || !num_of(t, &m.rbe_min_trav)) {
            PyErr_SetString(PyExc_TypeError, "RBE projectile private");
            return false;
        }
        m.rbe = true;
        m.rbe_max = a->i;
        m.rbe_cur = b->i;
    }
    if (n.move == MV_NONE || n.move == MV_FORWARD) return true;
    mv_keys();
    const Val* v = dget(p.priv, K2::mv);
    if (!v || v->t != Val::DICT) { PyErr_SetString(PyExc_TypeError, "projectile mv"); return false; }
    const Dict& d = v->d;
    bool ok = true;
    switch (n.move) {
        case MV_TARGET: {
            const Val* acs = dget(d, KMV_acs);
            const Val* tnt = dget(d, KMV_tnt);
            ok = pair_of(dget(d, KMV_dir), &m.tdx, &m.tdy) && opt_int_of(dget(d, KMV_target), &m.has_tt, &m.tt) &&
                 num_of(dget(d, KMV_travelled), &m.ttrav) && acs && tnt;
            if (ok) {
                m.acs = acs->truthy();
                m.term_no_target = tnt->truthy();
                const Val* sp = dget(d, KMV_spot);
                if (sp) {
                    m.has_spot = true;
                    ok = pair_of(sp, &m.spx, &m.spy) && num_of(dget(d, KMV_spot_r2), &m.spot_r2);
                }
            }
            break;
        }
        case MV_GOTO: {
            const Val* ar = dget(d, KMV_armed);
            ok = pair_of(dget(d, KMV_point), &m.gpx, &m.gpy) && ar;
            if (ok) m.armed = ar->truthy();
            break;
        }
        case MV_CURVE: {
            const Val* cv = dget(d, KMV_curves);
            const Val* lv = dget(d, KMV_lens);
            const Val* ix = dget(d, KMV_idx);
            ok = cv && lv && ix && ix->t == Val::INT && (cv->t == Val::TUPLE || cv->t == Val::LIST) &&
                 (lv->t == Val::TUPLE || lv->t == Val::LIST) && cv->l.size() == lv->l.size() &&
                 pair_of(dget(d, KMV_origin), &m.cox, &m.coy) && num_of(dget(d, KMV_s), &m.cs_s) &&
                 num_of(dget(d, KMV_waited), &m.cwaited) && num_of(dget(d, KMV_delay), &m.cdelay);
            if (!ok) break;
            m.cidx = ix->i;
            auto cs = std::make_shared<CurveSet>();
            for (size_t i = 0; ok && i < cv->l.size(); i++) {
                const Val& cu = cv->l[i];
                std::array<double, 8> q;
                ok = (cu.t == Val::TUPLE || cu.t == Val::LIST) && cu.l.size() == 4;
                for (int k = 0; ok && k < 4; k++) ok = pair_of(&cu.l[k], &q[2 * k], &q[2 * k + 1]);
                double len = 0.0;
                ok = ok && num_of(&lv->l[i], &len);
                if (ok) {
                    cs->pts.push_back(q);
                    cs->lens.push_back(len);
                }
            }
            cs->pts_v = *cv;
            cs->lens_v = *lv;
            m.cs = cs;
            break;
        }
        case MV_ROTATE:
            ok = pair_of(dget(d, KMV_center), &m.rcx, &m.rcy) && num_of(dget(d, KMV_angle), &m.rangle) &&
                 num_of(dget(d, KMV_turned), &m.rturned);
            break;
        case MV_RTS: {
            const Val* rt = dget(d, KMV_returning);
            const Val* so = dget(d, KMV_sot);
            ok = pair_of(dget(d, KMV_origin), &m.rox, &m.roy) && rt && so && num_of(dget(d, KMV_speed), &m.rspeed) &&
                 num_of(dget(d, KMV_rspeed), &m.rret) && pair_of(dget(d, KMV_dir), &m.rdx, &m.rdy) &&
                 opt_int_of(dget(d, KMV_carried), &m.has_carried, &m.carried);
            if (ok) {
                m.returning = rt->truthy();
                m.start_on_target = so->truthy();
            }
            break;
        }
        default: ok = false;
    }
    if (!ok) PyErr_SetString(PyExc_TypeError, "projectile mv shape");
    return ok;
}

// SideState.homing: [(bloon id, [projectile ids])]
bool homing_from_py(PyObject* o, Side& side) {
    side.homing.clear();
    Seq s(o);
    if (!s.ok()) { PyErr_SetString(PyExc_TypeError, "homing"); return false; }
    for (Py_ssize_t i = 0; i < s.size(); i++) {
        Seq e(s[i]);
        i64 bid;
        std::vector<i64> pids;
        if (!e.ok() || e.size() != 2 || !as_i64(e[0], &bid) || !ints_from(e[1], &pids)) {
            PyErr_SetString(PyExc_TypeError, "homing entry");
            return false;
        }
        side.homing.push_back({bid, std::move(pids)});
    }
    return true;
}
PyObject* homing_to_py(const Side& side) {
    PyObject* l = PyList_New((Py_ssize_t)side.homing.size());
    for (size_t i = 0; i < side.homing.size(); i++)
        PyList_SET_ITEM(l, i, Py_BuildValue("(LN)", side.homing[i].first, ints_to_list(side.homing[i].second)));
    return l;
}

// engine.projectiles._move: the movement registry (MoveToTouch stays refused by the spec compiler: no 6.24 data)
static void move(Ctx& c, Side& side, Projectile& p, Task& task) {
    switch (p.node->move) {
        case MV_NONE: return;
        case MV_FORWARD: move_forward(c, side, p, task); return;
        case MV_TARGET: move_target(c, side, p, task); return;
        case MV_GOTO: move_goto(c, side, p, task); return;
        case MV_CURVE: move_curve(c, side, p, task); return;
        case MV_ROTATE: move_rotate(c, side, p, task); return;
        case MV_RTS: move_rts(c, side, p, task); return;
        default: return;  // unreachable: refused by the spec compiler
    }
}

// CProjectile::Process (engine.projectiles.process_projectile)
void process_projectile(Ctx& c, Side& side, Task& task) {
    FS_PROF(PR_PROJ);
    Projectile& p = task.p;
    Bloons& b = side.bloons;
    if (p.has_target) {
        i64 r = b.row_of(p.target_bloon);
        if (r < 0 || !b.alive[r] || b.popped[r]) p.has_target = false;
    }
    {
        FS_PROF(PR_COLLIDE);
        collide(c, side, p, task);
    }
    // [verify1] prev = pos also when the collision killed it (the dead projectile is listed one more frame)
    p.prev_x = p.x;
    p.prev_y = p.y;
    if (!task.alive) return;
    {
        FS_PROF(PR_MOVE);
        move(c, side, p, task);
    }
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
    FS_PROF(PR_SPAWN_PROJ);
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
    // [C4a] built in place at the end of the live-task deque (add_live_task's), no Task move: nothing below runs a
    // task or reads the deques, except a ReturnToSender's StartOnTarget collision (rts_fire), whose sub-tasks are
    // appended before the projectile: that one is built aside and appended last
    const bool in_place = n.move != MV_RTS;
    std::unique_ptr<Task> aside;
    Task* tp;
    if (in_place) {
        std::deque<Task>& dq = c.in_tasks ? side.pending_tasks : side.tasks;
        dq.emplace_back();
        tp = &dq.back();
    } else {
        aside.reset(new Task());
        tp = aside.get();
    }
    Task& task = *tp;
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
    // f32(Movement.Speed) for Forward / Target / GoToTarget / ReturnToSender, else 0
    p.speed = (n.move == MV_FORWARD || n.move == MV_TARGET || n.move == MV_GOTO || n.move == MV_RTS) ? n.speed : 0.0;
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
    // [C4a] private: radius, collision, on_hit, on_term, dmg_type, dmg_types, only_target, ignore_status, filter,
    // underground_ok, lifetime, terminate_on_zero, remove_on_round_end, grows_on_round_end, term_tasks_only_at_zero,
    // terminate_on_tower_removed, only_past_cutoff, weapon_slot, [rbe_max, rbe_cur, rbe_min_trav, rbe_filter], mv
    // ({"type"}, Forward: fdir, cutoff) are not stored (Projectile::lazy_priv): proj_priv_to_py rebuilds them from `n`
    // and the typed mirrors set here; p.priv takes the keys added from here on (a StartOnTarget collision's
    // payload_fired, hid, ...) in insertion order
    p.lazy_priv = true;
    Dict& pr = p.priv;
    if (n.rbe) {
        // [WS9] CRBELimitedProjectile: MaxRBE (uint), captured RBE 0, MinRequiredPathTraversal, its own filter (the
        // generic collision filter is None: static.py compiles it so)
        p.mv.rbe = true;
        p.mv.rbe_max = n.rbe_max;
        p.mv.rbe_cur = 0;
        p.mv.rbe_min_trav = n.rbe_min_trav;
    }
    // the direction vector FireAt hands to the movement's OnWeaponFired
    auto passed_dir = [&](double* dx, double* dy) {
        if (has_sd) { *dx = sdx; *dy = sdy; }
        else if (!spread) fire_direction(t, dx, dy);
        else { *dx = f32(std::sin(p.heading)); *dy = f32(-std::cos(p.heading)); }
    };
    if (n.move == MV_TARGET) {
        // [WS9] CTargetMovement::OnWeaponFired @0x1004117c2 (ES 5.6f): dir = the passed vector / sqrtf(x*x + y*y)
        const MoveSpec& ms = *n.mvs;
        MvState& mv = p.mv;
        double hx, hy;
        passed_dir(&hx, &hy);
        double hl = f32(std::sqrt(f32(f32(hx * hx) + f32(hy * hy))));
        if (hl != 0.0) {
            mv.tdx = f32(hx / hl);
            mv.tdy = f32(hy / hl);
        } else {
            mv.tdx = hx;
            mv.tdy = hy;
        }
        mv.has_tt = false;
        mv.ttrav = 0.0;
        mv.acs = ms.acs;
        mv.term_no_target = ms.term_no_target;
        const Val* spv = tw ? dget(tw->flags, K2::spotter) : nullptr;
        Tower* sp = (spv && spv->t == Val::INT) ? side.tower(spv->i) : nullptr;
        if (mv.acs && sp) {
            mv.ttrav = -1.0;
            mv.has_spot = true;
            mv.spx = f32(sp->x);
            mv.spy = f32(sp->y);
            double rr = draw_target_range(c, *sp);
            mv.spot_r2 = f32(rr * rr);
        }
        if (t.has_target && !ms.seek_new_target) {
            i64 r = side.bloons.row_of(t.target_bloon);
            if (r >= 0 && angle_off(p, (double)side.bloons.x[r], (double)side.bloons.y[r]) <= f32(ms.seek_angle))
                homing_set(side, p, true, t.target_bloon);
        }
    } else if (n.move == MV_GOTO) {
        // [WS9] CGoToTargetMovement: the ctor's (0, 0) is the WORLD origin [verify2]; armed only with a fired-at bloon
        float gox, goy;
        field_origin(side, &gox, &goy);
        p.mv.gpx = f32(-(double)gox);
        p.mv.gpy = f32(-(double)goy);
        p.mv.armed = false;
        if (t.has_target) {
            i64 r = side.bloons.row_of(t.target_bloon);
            if (r >= 0) {
                p.mv.gpx = (double)side.bloons.x[r];
                p.mv.gpy = (double)side.bloons.y[r];
                p.mv.armed = true;
            }
        }
    } else if (n.move == MV_CURVE) {
        init_curve(c, p, *n.mvs, t);
    } else if (n.move == MV_ROTATE) {
        // [VERIFY] CRotateAroundTowerMovement::OnWeaponFired @0x10040fd06: tower + Offset * vector(InitialAngle) on
        // the world grid; [verify2] prev keeps the launch point
        const MoveSpec& ms = *n.mvs;
        double cx = tw ? tw->x : x, cy = tw ? tw->y : y;
        p.mv.rcx = f32(cx);
        p.mv.rcy = f32(cy);
        p.mv.rangle = f32(ms.initial_angle);
        if (tower_left_hand(tw)) p.mv.rangle = f32(p.mv.rangle + 360.0);  // [hand] left starts at InitialAngle + 360
        p.mv.rturned = 0.0;
        double wx, wy, fx, fy;
        get_wpos(side, p, &wx, &wy, &fx, &fy);
        double ox, oy;
        orbit_pos(f32(f32(cx) + fx), f32(f32(cy) + fy), p.mv.rangle, ms.offset, &ox, &oy);
        set_wpos(p, ox, oy, fx, fy);
        p.prev_x = f32(x);
        p.prev_y = f32(y);
    } else if (n.move == MV_RTS) {
        rts_fire(c, side, p, task, *n.mvs, t);
    }
    if (n.move == MV_FORWARD) {
        double fx, fy;
        if (n.has_direction) {
            p.heading = std::atan2(n.dir0, -n.dir1);
            fx = f32(n.dir0);
            fy = f32(n.dir1);
        } else {
            passed_dir(&fx, &fy);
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
        p.fdh = p.heading;  // private["mv"]["fdir"] = (fdx, fdy, fdh) (lazy_priv)
        if (n.has_cutoff) {  // private["mv"]["cutoff"] (lazy_priv)
            p.has_cutoff = true;
            p.cutoff = f32(snap_value(t.snap, KM::ProjectileCutOff, f32(n.cutoff_raw)));  // Mod.ProjectileCutOff
        }
    }
    if (n.random_orientation) {
        i64 r;
        tower_rng_next(c, t, &r);
    }
    if (t.has_mark) {
        p.has_hid = true;
        p.hid = t.mark_id;
        pr.push_back(KV{K2::hid, Val::in(t.mark_id)});
        if (t.has_mark_moab) hit_moab_add(p, t.mark_moab);
    }
    if (!in_place) add_live_task(c, side, std::move(*aside));
}

}  // namespace fs
