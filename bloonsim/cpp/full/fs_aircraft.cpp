// Wave 2, package 6: aircraft (docs/simulator/cpp_resync_b.md B-25, B-40 aircraft branch, B-68, B-160..B-165).
//
// Statement by statement port of bloonsim/engine/aircraft.py (flight: FollowPath on / off the unit paths, FollowPlayer
// / LockInPlace towards the movement target, Patrol, Pursuit through the strength-grid scan, avoidance, the
// UpdateRotationToTarget turn, map clamping), engine/subtowers.py _process_flying / process_aircraft (the AIRCRAFT
// phase) and match/match.py apply_cursor. Python floats = doubles here, f32() where the reference rounds, libm on
// doubles. The weapon-side aircraft branches (rotation, ForwardFiring, launch position from rotation_deg) are in
// fs_weapons.cpp. State: fs_aircraft.h (Tower::air, TowerSpec::air, Player cursor).
//
// [package 6+] LaunchAircraft and the launched planes (Phoenix, Supply Drop, Aircraft Carrier: engine.aircraft.launch,
// curve flight, custom paths), the Duration / TerminateAtEndOfPath / no-target removals, [redeploy] the RedeployTower
// flight (redeploy_motion, the "redeploy" command, air_on_remove; docs/simulator/ida/redeploy.md) and the RedeployTower
// task (binary_only: its FireAt is the owner's selection screen, the command). An aircraft removal (a Sniper x/4
// sale with its Supply Drop alive) is native, including a pending RandomFire, which keeps its removed plane as the user
// tower (ColTask::user_tower), and status-applying projectiles, which read the shared GoneTower (fs_actions.cpp
// remove_tower; cpp_resync_b.md B-11; pinned by tests/fast/test_aircraft_launched.py
// test_supply_drop_sale_with_pending_randomfire). air_action_native refuses only a child that is neither a flying list
// aircraft nor a sub-tower, which no data produces.
#include "fs_decl.h"

namespace fs {

namespace KAIR {
int air, rotates_to_target, AircraftSpeed, launched, LaunchAircraft, redeploy_mode, can_upgrade;
}

void init_keys_air() {
    KAIR::can_upgrade = intern("can_upgrade");
    KAIR::air = intern("air");
    KAIR::rotates_to_target = intern("rotates_to_target");
    KAIR::AircraftSpeed = intern("AircraftSpeed");
    KAIR::launched = intern("launched");
    KAIR::LaunchAircraft = intern("LaunchAircraft");
    KAIR::redeploy_mode = intern("aircraft:RedeployTower");
}

static const double PARENT_MODE_RANGE = 1000.0;  // FindTargetFromParentMode Last / Close radius
static const double CURVE_OUT_X = 200.0, CURVE_OUT_Y = -50.0, CURVE_SIDE = 200.0;  // GenerateCurveToTarget

// ---- constants (engine.aircraft, float32 values read from the binary) ----
static const double MOVE_TARGET_OFFSET_Y = -15.0;
static const double PURSUIT_STANDOFF = 40.0;
static const double PURSUIT_CLAMP_LO = 0.10000000149011612;
static const double PURSUIT_CLAMP_HI = 0.5;
static const double PURSUIT_FACTOR = 4.800000190734863;
static const double PATROL_REACHED_D2 = 400.0;
static const double AVOID_D2 = 7000.0, AVOID_PUSH = 100.0, AVOID_GAIN = 35.0;
static const double TURN_RATE = 4.25;
static const double OFF_NEAR = 0.019999999552965164;
static const double OFF_SLOW_DIST = 75.0;
static const double OFF_MIN_BLEND = 0.6000000238418579;
static const double OFF_TURN = 0.0533333346247673;
static const double OFF_JOIN_D2 = 1.5;
static const double OFF_JOIN_ANGLE = 0.05000000074505806;
static const double OFF_SEARCH_DEG = 45.0;

// ---- float32 helpers (engine.aircraft) ----
static inline double a_div(double a, double b) {  // _div: IEEE results for a zero divisor
    if (b == 0.0) {
        if (a == 0.0 || std::isnan(a)) return std::numeric_limits<double>::quiet_NaN();
        return std::copysign(std::numeric_limits<double>::infinity(), a) * std::copysign(1.0, b);
    }
    return f32(a / b);
}
static inline double a_sqrt(double x) { return x >= 0.0 ? f32(std::sqrt(x)) : std::numeric_limits<double>::quiet_NaN(); }
static inline double deg_to_rad_f(double d) { return f32(f32(d * PI_F) / 180.0); }
static inline double wrap_pm_pi(double a) {
    while (-PI_F > a) a = f32(a + TWO_PI_F);
    while (a > PI_F) a = f32(a - TWO_PI_F);
    return a;
}
static inline double bring_near(double x, double ref) {
    double lo = f32(-PI_F + ref);
    while (lo > x) x = f32(x + TWO_PI_F);
    double hi = f32(ref + PI_F);
    while (x > hi) x = f32(x - TWO_PI_F);
    return x;
}
static inline double sq_f(double v) { return f32(v * v); }  // f32(f32(a) ** 2)
// Python max(x, lo) / min(x, hi) (NaN in x passes through)
static inline double py_max(double x, double y) { return y > x ? y : x; }
static inline double py_min(double x, double y) { return y < x ? y : x; }

// f32.world_add: v + d on the world float32 grid when representable side-locally
static inline double wadd(double v, double d, double o) {
    if (o == 0.0) return f32(v + d);
    double w0 = f32(v + o);
    double w = f32(w0 + d);
    double h = 0.5 * o;
    if ((o > 0.0 && w0 >= h && w >= h) || (o < 0.0 && w0 <= h && w <= h)) return f32(w - o);
    return f32(v + d);
}

static inline void origin_of(const Side& side, double* ox, double* oy) {
    float fx, fy;
    field_origin(side, &fx, &fy);
    *ox = fx;
    *oy = fy;
}

// aircraft.set_rotation: flags["rotation_deg"] = rot, flags["facing"] = heading_from_rotation(rot)
static void set_rotation(Tower& a, double rot) {
    dset(a.flags, K2::rotation_deg, Val::fl(rot));
    dset(a.flags, K2::facing, Val::fl(deg_to_rad_f(f32(f32(rot) - 90.0)) + PI_D / 2.0));
}
// called by fs_weapons.cpp (RotateToFaceTarget of an aircraft)
void air_set_rotation(Tower& a, double rot) { set_rotation(a, rot); }

// ---- unit flight paths (CAircraftManager::GeneratePathPoints) ----
static void loop_pts(double start, double step, double scale, double ox, double oy, std::vector<double>& xs,
                     std::vector<double>& ys) {
    double a = f32(start);
    for (int i = 0; i < 201; i++) {
        double rad = f32(f32(a / 180.0) * PI_F);
        double s = f32(std::sin(rad)), c = f32(std::cos(rad));
        xs.push_back(f32(f32(c * scale) + ox));
        ys.push_back(f32(f32(s * scale) + oy));
        a = f32(a + step);
    }
}

static FPath make_path(std::vector<double> xs, std::vector<double> ys) {
    FPath p;
    p.cum.push_back(0.0);
    double acc = 0.0;
    for (size_t i = 0; i + 1 < xs.size(); i++) {
        double dx = f32(xs[i + 1] - xs[i]), dy = f32(ys[i + 1] - ys[i]);
        acc = f32(acc + a_sqrt(f32(f32(dx * dx) + f32(dy * dy))));
        p.cum.push_back(acc);
    }
    p.xs = std::move(xs);
    p.ys = std::move(ys);
    return p;
}

static const std::vector<FPath>& unit_paths() {
    static std::vector<FPath> paths;
    if (paths.empty()) {
        const double st = 1.7999999523162842;
        std::vector<double> x0, y0, x1, y1, x2, y2;
        loop_pts(90.0, -st, 0.5, 0.0, -0.5, x0, y0);
        loop_pts(270.0, st, 0.5, 0.0, 0.5, x0, y0);
        loop_pts(180.0, -st, 0.5, 0.5, 0.0, x1, y1);
        loop_pts(0.0, st, 0.5, -0.5, 0.0, x1, y1);
        loop_pts(0.0, st, 0.75, 0.0, 0.0, x2, y2);
        paths.push_back(make_path(x0, y0));
        paths.push_back(make_path(x1, y1));
        paths.push_back(make_path(x2, y2));
    }
    return paths;
}

// FlightPath.move (CPath::Move): (direction, position)
static void path_move(const FPath& p, double d, double* dx, double* dy, double* px, double* py) {
    size_t n = p.xs.size();
    size_t lo, hi;
    if (d > p.cum.back()) {
        lo = hi = n - 1;
    } else {
        hi = (size_t)(std::lower_bound(p.cum.begin(), p.cum.end(), d) - p.cum.begin());
        lo = hi > 0 ? hi - 1 : 0;
    }
    if (lo == hi) {
        *dx = 0.0; *dy = 0.0;
        *px = p.xs[lo]; *py = p.ys[lo];
        return;
    }
    double x0 = p.xs[lo], y0 = p.ys[lo], x1 = p.xs[hi], y1 = p.ys[hi];
    double ddx = f32(x1 - x0), ddy = f32(y1 - y0);
    double t = f32(f32(d - p.cum[lo]) / f32(p.cum[hi] - p.cum[lo]));
    *dx = ddx; *dy = ddy;
    *px = f32(x0 + f32(t * ddx));
    *py = f32(y0 + f32(t * ddy));
}

// FlightPath.nearest_by_heading (CPath::GetNearestPointOnPath with a heading window)
static void path_nearest_by_heading(const FPath& p, double px, double py, double heading_deg, double tol_deg,
                                    double* qx, double* qy, double* ndx, double* ndy) {
    double h = deg_to_rad_f(heading_deg);
    double tol = deg_to_rad_f(tol_deg);
    size_t n = p.xs.size();
    *qx = p.xs[0]; *qy = p.ys[0];
    *ndx = f32(p.xs[1] - p.xs[0]); *ndy = f32(p.ys[1] - p.ys[0]);
    double best = f32(sq_f(f32(p.xs[0] - px)) + sq_f(f32(p.ys[0] - py)));
    for (size_t i = 0; i < n; i++) {
        double xi = p.xs[i], yi = p.ys[i];
        double d2 = f32(sq_f(f32(xi - px)) + sq_f(f32(yi - py)));
        if (best >= d2) {
            size_t j1 = i != n - 1 ? i + 1 : i, j0 = i != n - 1 ? i : i - 1;
            double vx = f32(p.xs[j1] - p.xs[j0]), vy = f32(p.ys[j1] - p.ys[j0]);
            double ln = a_sqrt(f32(f32(vx * vx) + f32(vy * vy)));
            if (ln != 0.0) { vx = f32(vx / ln); vy = f32(vy / ln); }
            double a = wrap_0_2pi(atan2_f(vy, vx));
            a = bring_near(a, h);
            if (tol > std::fabs(f32(a - h))) {
                *qx = xi; *qy = yi; *ndx = vx; *ndy = vy;
                best = d2;
            }
        }
    }
}

// FlightPath.nearest_distance: the distance along the path of the closest point (a later segment wins ties)
static double path_nearest_distance(const FPath& p, double px, double py) {
    double best_d2 = 3.4028234663852886e38;
    double along = 0.0;
    for (size_t i = 0; i + 1 < p.xs.size(); i++) {
        double ax = p.xs[i], ay = p.ys[i], bx = p.xs[i + 1], by = p.ys[i + 1];
        double dx = f32(bx - ax), dy = f32(by - ay);
        double ll = f32(f32(dx * dx) + f32(dy * dy));
        float fcx, fcy;
        closest_point_on_line(F(ax), F(ay), F(bx), F(by), F(px), F(py), &fcx, &fcy);
        double cx = fcx, cy = fcy;
        double ex = f32(cx - px), ey = f32(cy - py);
        double d2 = f32(f32(ex * ex) + f32(ey * ey));
        if (best_d2 >= d2) {
            best_d2 = d2;
            double seg = a_sqrt(ll);
            double part = a_sqrt(f32(sq_f(f32(cx - ax)) + sq_f(f32(cy - ay))));
            double frac = seg != 0.0 ? f32(part / seg) : 0.0;
            along = f32(p.cum[i] + f32(f32(p.cum[i + 1] - p.cum[i]) * frac));
        }
    }
    return along;
}

// aircraft._path: the custom path (Supply Drop), else the unit path of path_index
static const FPath* path_of(const AirSt& st) {
    if (st.custom_path) return st.custom_path.get();
    const auto& ps = unit_paths();
    return st.path_index >= 0 && st.path_index < (i64)ps.size() ? &ps[(size_t)st.path_index] : nullptr;
}

// ---- targets ----

// aircraft._live_row: plain liveness (a popped pursuit target is dropped, not passed to its first child; a regrown one
// is redirected by air_on_bloon_upgraded)
static i64 live_row(const Side& side, bool has, i64 bid) {
    if (!has) return -1;
    const Bloons& b = side.bloons;
    i64 r = b.row_of(bid);
    if (r < 0 || !b.alive[r] || b.popped[r]) return -1;
    return r;
}

// [p-pursuit] aircraft.on_bloon_upgraded (SPursuitInfo::HandleEvent(CBloonUpgradedEvent) @0x1002b07d4): an aircraft
// pursuing the bloon that regrew follows the new bloon (session P tick 16809)
void air_on_bloon_upgraded(Side& side, i64 old_id, i64 new_id) {
    for (auto& t : side.towers)
        if (t.kind == K2::k_aircraft && t.air.present && t.air.has_pursuit && t.air.pursuit == old_id)
            t.air.pursuit = new_id;
}

// [fix-air] targeting.scan_strength_grid (CBloonManager::GetStrongestBloon() @0x100109400): the strength-sorted
// cell lists, ranked by the live BloonCompare_DistanceThenStrength; overflow list first. Returns a bloon id or -1.
static i64 scan_strength_grid(Ctx& c, Side& side, const std::vector<i64>& elig) {
    Grid& g = get_grid(c.d, side);
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    i64 n = g.n;
    if (g.rows.empty()) return -1;
    Scratch<u8> ok_s;  // [C4a] reused buffers
    Scratch<float> dd_s;
    Scratch<i64> rb_s;
    std::vector<u8>& ok = *ok_s;
    std::vector<float>& dd = *dd_s;
    std::vector<i64>& rb = *rb_s;
    ok.assign((size_t)n, 0);
    for (i64 i : elig)
        if (i < n) ok[(size_t)i] = 1;
    dd.resize((size_t)n);
    rb.resize((size_t)n);
    for (i64 i = 0; i < n; i++) {
        dd[(size_t)i] = dist_to_end(side, i);
        rb[(size_t)i] = d.bloons[b.type_idx[i]].rbe;
    }
    auto beats = [&](i64 a, i64 q) -> bool {
        float da = dd[(size_t)a], dq = dd[(size_t)q];
        if (da == dq) return rb[(size_t)a] > rb[(size_t)q];
        return dq > da;
    };
    auto strength = [&](size_t lo, size_t hi) {
        std::vector<i64> seq(g.rows.begin() + (long)lo, g.rows.begin() + (long)hi);
        std::stable_sort(seq.begin(), seq.end(), [&](i64 a, i64 q) { return -rb[(size_t)a] < -rb[(size_t)q]; });
        return seq;
    };
    const i64 ovk = GRID_COLS * GRID_ROWS;
    size_t ng = g.rows.size();
    size_t ncell = (size_t)(std::lower_bound(g.keys.begin(), g.keys.end(), ovk) - g.keys.begin());
    i64 best = -1;
    for (i64 j : strength(ncell, ng))
        if (b.alive[j] && ok[(size_t)j]) { best = j; break; }
    size_t lo = 0;
    while (lo < ncell) {
        size_t hi = lo;
        while (hi < ncell && g.keys[hi] == g.keys[lo]) hi++;
        for (i64 j : strength(lo, hi)) {
            if (!b.alive[j]) continue;
            if (best >= 0 && !beats(j, best)) continue;
            if (ok[(size_t)j]) { best = j; break; }
        }
        lo = hi;
    }
    return best < 0 ? -1 : b.id[best];
}

// aircraft._pursuit_target: GetStrongestBloon() through the camo / underground filter
static i64 pursuit_target(Ctx& c, Side& side, Tower& a, const TowerSpec& ts) {
    const Val* v = dget(a.flags, K2::can_target_camo);
    bool camo = mod_flag(a.mods, KM::CanTargetCamo, ts.can_target_camo || (v && v->truthy()));
    Scratch<i64> rows_s;  // [C4a]
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, a.x, a.y, std::numeric_limits<double>::infinity(), camo, false, &rows);
    if (rows.empty()) return -1;
    return scan_strength_grid(c, side, rows);
}

// [package 6+] aircraft.find_target_from_parent_mode (CAircraft::FindTargetFromParentMode @0x10029de16): the user
// tower's mode; First -> the global by-distance grid scan, Strong -> the strength-grid scan, Last / Close -> within
// 1000 of the parent; anything else -> none. A bloon id or -1.
static i64 find_target_from_parent_mode(Ctx& c, Side& side, const Tower& a) {
    Tower* parent = a.has_parent ? side.tower(a.parent_id) : nullptr;
    if (!parent) return -1;
    int mode = parent->targeting;
    if (mode < 0 || g_empty_str(mode)) mode = K2::First;  // parent.targeting or "First"
    double px = parent->x, py = parent->y;
    std::vector<i64> rows;
    if (mode == K2::First || mode == K2::Strong) {
        double inf = std::numeric_limits<double>::infinity();
        rows_in_range(c.d, side, px, py, inf, true, true, &rows);
        if (rows.empty()) return -1;
        if (mode == K2::Strong) return scan_strength_grid(c, side, rows);
        return scan_distance_grid(c, side, rows, false, true, px, py, inf);
    }
    if (mode == K2::Last || mode == K2::Close) {
        rows_in_range(c.d, side, px, py, PARENT_MODE_RANGE, true, true, &rows);
        return find_target(c, side, rows, mode, px, py, 0.0, 0.0);
    }
    return -1;
}

// [package 6+] aircraft._bez_cache (CCubicBezier::UpdateCache @0x100705fae): B(i/300) in world coordinates moved back
// to the side frame; length = the summed change of the distance from the world origin minus its first term
static AirCurve bez_cache(const std::array<double, 8>& q, double ox, double oy) {
    AirCurve cv;
    cv.xs.reserve(300);
    cv.ys.reserve(300);
    double run = 0.0, prev = 0.0, first = 0.0;
    for (i64 i = 0; i < 300; i++) {
        double wx, wy;
        bez_pt(q, sample_t(i), &wx, &wy);
        cv.xs.push_back(f32(wx - ox));
        cv.ys.push_back(f32(wy - oy));
        double mag = a_sqrt(f32(f32(wx * wx) + f32(wy * wy)));
        run = f32(std::fabs(f32(mag - prev)) + run);
        prev = mag;
        if (i == 0) first = run;
    }
    cv.length = f32(run - first);
    return cv;
}

// [package 6+] aircraft.generate_curve_to_target (CAircraft::GenerateCurveToTarget @0x10029df00), world coordinates:
// C1 = (L, L + (200, -50), (T.x + 200, T.y), T), C2 = (T, (T.x - 200, T.y), (L.x - 200, L.y), L)
static void generate_curve_to_target(Side& side, AirSt& st, const Tower& parent, i64 tgt) {
    i64 r = side.bloons.row_of(tgt);
    if (r < 0) {
        st.curves.reset();
        return;
    }
    double ox, oy;
    origin_of(side, &ox, &oy);
    double lx = f32(f32(parent.x) + ox), ly = f32(f32(parent.y) + oy);
    double tx = f32(f32((double)side.bloons.x[r]) + ox), ty = f32(f32((double)side.bloons.y[r]) + oy);
    std::array<double, 8> c1 = {lx, ly, f32(lx + CURVE_OUT_X), f32(ly + CURVE_OUT_Y), f32(tx + CURVE_SIDE), ty, tx, ty};
    std::array<double, 8> c2 = {tx, ty, f32(tx - CURVE_SIDE), ty, f32(lx - CURVE_SIDE), ly, lx, ly};
    auto v = std::make_shared<std::vector<AirCurve>>();
    v->push_back(bez_cache(c1, ox, oy));
    v->push_back(bez_cache(c2, ox, oy));
    st.curves = std::move(v);
}

// ---- motion ----

// aircraft.avoid_other_aircraft (every aircraft of this field, manager order)
static void avoid_other_aircraft(Side& side, Tower& a) {
    int na = 0;
    for (auto& o : side.towers)
        if (o.kind == K2::k_aircraft) na++;
    if (na < 2) return;
    double ax_ = 0.0, ay_ = 0.0;
    i64 n = 0;
    for (auto& o : side.towers) {
        if (o.kind != K2::k_aircraft || &o == &a) continue;
        double dx = f32(a.x - o.x), dy = f32(a.y - o.y);
        double len2 = f32(f32(dx * dx) + f32(dy * dy));
        if (AVOID_D2 > len2) {
            double ln = a_sqrt(len2);
            double ux = dx, uy = dy;
            if (ln != 0.0) { ux = a_div(dx, ln); uy = a_div(dy, ln); }
            double ln2 = a_sqrt(len2);
            ax_ = f32(ax_ + a_div(f32(ux * AVOID_PUSH), ln2));
            ay_ = f32(ay_ + a_div(f32(uy * AVOID_PUSH), ln2));
            n++;
        }
    }
    if (n) {
        double cn = f32((double)n);
        double fx = f32(DT * f32(a_div(ax_, cn) * AVOID_GAIN));
        double fy = f32(DT * f32(a_div(ay_, cn) * AVOID_GAIN));
        double ox, oy;
        origin_of(side, &ox, &oy);
        a.x = wadd(a.x, fx, ox);
        a.y = wadd(a.y, fy, oy);
    }
}

// aircraft._goal_vector
static bool goal_vector(const Side& side, const Tower& a, const AirSt& st, double* vx, double* vy) {
    if (st.mode == AM_PATROL) {
        double px = st.patrol_idx != 0 ? st.pbx : st.pax, py = st.patrol_idx != 0 ? st.pby : st.pay;
        *vx = f32(px - a.x); *vy = f32(py - a.y);
        return true;
    }
    if (st.mode == AM_FOLLOW_PLAYER || st.mode == AM_LOCK_IN_PLACE) {
        *vx = f32(st.mtx - a.x); *vy = f32(st.mty - a.y);
        return true;
    }
    if (st.mode == AM_PURSUIT && st.has_pursuit) {
        i64 r = live_row(side, true, st.pursuit);
        if (r >= 0) {
            *vx = f32((double)side.bloons.x[r] - a.x);
            *vy = f32((double)side.bloons.y[r] - a.y);
            return true;
        }
    }
    return false;
}

// aircraft.update_rotation_to_target (UpdateRotationToTarget @0x10029fa6a)
static void update_rotation_to_target(const Side& side, Tower& a, const AirSt& st) {
    const Val* rt = dget(a.flags, KAIR::rotates_to_target);
    if (!rt || !rt->truthy()) return;
    double m = f32(DT * TURN_RATE);
    double vx = 0.0, vy = 0.0;
    if (!goal_vector(side, a, st, &vx, &vy)) { vx = 0.0; vy = 0.0; }
    double len2 = f32(f32(vx * vx) + f32(vy * vy));
    if (len2 < AVOID_D2) m = 0.0;
    double tgt = wrap_0_2pi(atan2_f(vy, vx));
    double rot = f32(val_num(dget(a.flags, K2::rotation_deg), 0.0));
    double cur = deg_to_rad_f(f32(rot - 90.0));
    double d = wrap_pm_pi(f32(tgt - cur));
    double neg = -m;
    d = m < d ? m : (neg > d ? neg : d);
    double nw = wrap_pm_pi(f32(cur + d));
    set_rotation(a, f32(rad_to_deg_f(nw) + 90.0));
}

// UpdateMotion 0x10029eb12: step = min(|v|^2, speed) * dt * v/|v|, clamp to the map, then the rotation
static void generic_move(Side& side, Tower& a, AirSt& st, const TowerSpec& ts, double vx, double vy) {
    double spd = ts.air.speed;
    if (st.mode == AM_PURSUIT) spd = f32(mod_value(a.mods, KAIR::AircraftSpeed, spd));
    double len2 = f32(f32(vx * vx) + f32(vy * vy));
    double s = len2 < spd ? len2 : spd;
    double ln = a_sqrt(len2);
    double dx = vx, dy = vy;
    if (ln != 0.0) { dx = a_div(vx, ln); dy = a_div(vy, ln); }
    double ox, oy;
    origin_of(side, &ox, &oy);
    double nx = wadd(a.x, f32(s * f32(DT * dx)), ox);
    double ny = wadd(a.y, f32(s * f32(DT * dy)), oy);
    a.x = py_min(py_max(nx, 0.0), SIDE_W);
    a.y = py_min(py_max(ny, 0.0), SIDE_H);
    update_rotation_to_target(side, a, st);
}

// CAircraft::UpdateMotionOnPath @0x10029f142
static void on_path(Tower& a, AirSt& st, const TowerSpec& ts, const FPath& path, double ox, double oy) {
    double r = ts.air.radius, spd = ts.air.speed;
    st.dist = f32(f32(a_div(spd, r) * DT) + st.dist);
    double dx, dy, px, py;
    path_move(path, st.dist, &dx, &dy, &px, &py);
    if (st.dist > path.length()) {
        if (st.terminate_at_end) {
            st.remove = true;
        } else {
            st.dist = f32(st.dist - path.length());
            path_move(path, st.dist, &dx, &dy, &px, &py);
        }
    }
    double ln = a_sqrt(f32(f32(dx * dx) + f32(dy * dy)));
    if (ln == 0.0) { st.vel_x = dx; st.vel_y = dy; }
    else { st.vel_x = f32(dx / ln); st.vel_y = f32(dy / ln); }
    a.x = wadd(st.cx, f32(r * px), ox);
    a.y = wadd(st.cy, f32(r * py), oy);
    double ang = wrap_pm_pi(wrap_0_2pi(atan2_f(dy, dx)));
    set_rotation(a, f32(f32(f32(ang * 180.0) / PI_F) + 90.0));
}

// CAircraft::UpdateMotionOffPath @0x10029f35c
static void off_path(Tower& a, AirSt& st, const TowerSpec& ts, const FPath& path, double ox, double oy) {
    double r = ts.air.radius, spd = ts.air.speed;
    double cx = st.cx, cy = st.cy;
    double vx = st.vel_x, vy = st.vel_y;
    double ang = wrap_0_2pi(atan2_f(vy, vx));
    double lx = a_div(f32(a.x - cx), r), ly = a_div(f32(a.y - cy), r);
    double qx, qy, dnx, dny;
    path_nearest_by_heading(path, lx, ly, rad_to_deg_f(ang), OFF_SEARCH_DEG, &qx, &qy, &dnx, &dny);
    double px = wadd(cx, f32(r * qx), ox), py = wadd(cy, f32(r * qy), oy);
    double dn2 = f32(sq_f(f32(px - a.x)) + sq_f(f32(py - a.y)));
    double tx = st.jtx, ty = st.jty;
    double do2 = f32(sq_f(f32(tx - a.x)) + sq_f(f32(ty - a.y)));
    if (0.0 >= f32(f32(f32(OFF_NEAR * do2) + dn2) - do2) ||
        (st.jtx == 0.0 && st.jty == 0.0 && st.jdx == 0.0 && st.jdy == 0.0)) {
        st.jtx = px; st.jty = py;
        st.jdx = dnx; st.jdy = dny;
    }
    double jdx = st.jdx, jdy = st.jdy;
    double ln = a_sqrt(f32(f32(jdx * jdx) + f32(jdy * jdy)));
    if (ln != 0.0) { st.jdx = f32(jdx / ln); st.jdy = f32(jdy / ln); }
    jdx = st.jdx; jdy = st.jdy;
    double b = bring_near(wrap_0_2pi(atan2_f(jdy, jdx)), ang);
    tx = st.jtx; ty = st.jty;
    double ex = f32(tx - a.x), ey = f32(ty - a.y);
    double c = bring_near(atan2_f(ey, ex), ang);
    b = bring_near(b, c);
    double d2 = f32(f32(ex * ex) + f32(ey * ey));
    double q = f32(a_sqrt(d2) / OFF_SLOW_DIST);
    double u = f32(1.0 - (q > 1.0 ? 1.0 : q));
    double w = u > OFF_MIN_BLEND ? u : OFF_MIN_BLEND;
    double h = f32(f32(f32(b - c) * w) + c);
    if (h > ang) ang = py_min(f32(ang + OFF_TURN), h);
    else if (ang > h) ang = py_max(f32(ang - OFF_TURN), h);
    double s = a_sqrt(f32(f32(vx * vx) + f32(vy * vy)));
    double nvx = f32(f32(std::cos(ang)) * s), nvy = f32(f32(std::sin(ang)) * s);
    st.vel_x = nvx; st.vel_y = nvy;
    a.x = wadd(a.x, f32(DT * f32(nvx * spd)), ox);
    a.y = wadd(a.y, f32(DT * f32(spd * nvy)), oy);
    set_rotation(a, f32(rad_to_deg_f(ang) + 90.0));
    if (OFF_JOIN_D2 > d2 && OFF_JOIN_ANGLE > std::fabs(f32(ang - h))) {
        st.on_path = true;
        st.dist = path_nearest_distance(path, a_div(f32(tx - cx), r), a_div(f32(ty - cy), r));
    }
}

// [package 6+] aircraft._curve_flight (UpdateMotion 0x10029e420-0x10029e56e / 0x10029e694 / 0x10029e917 / 0x10029e9ef):
// carriers fly their two cached curves; past the last one a new target from the parent's mode builds the next pair,
// none removes the plane
static void curve_flight(Ctx& c, Side& side, Tower& a, AirSt& st, const TowerSpec& ts) {
    st.dist = f32(f32(ts.air.speed * DT) + st.dist);
    i64 nc = st.curves ? (i64)st.curves->size() : 0;
    if (st.curve_idx < nc) {
        const AirCurve& cv = (*st.curves)[(size_t)st.curve_idx];
        double t = a_div(st.dist, cv.length);
        if (1.0 > t) {
            i64 k = (i64)f32(299.0 * py_min(py_max(t, 0.0), 1.0));  // GetPointAtValue @0x1007061f0
            double px = cv.xs[(size_t)k], py = cv.ys[(size_t)k];
            double dx = f32(px - a.x), dy = f32(py - a.y);
            a.x = px;
            a.y = py;
            set_rotation(a, angle_from_dir(dx, dy));
        } else {
            st.dist = f32(st.dist - cv.length);
            st.curve_idx += 1;
        }
        return;
    }
    i64 tgt = find_target_from_parent_mode(c, side, a);
    st.has_curve_target = tgt >= 0;
    st.curve_target = tgt >= 0 ? tgt : 0;
    Tower* parent = a.has_parent ? side.tower(a.parent_id) : nullptr;
    if (tgt >= 0 && parent) {
        st.dist = 0.0;
        st.curve_idx = 0;
        generate_curve_to_target(side, st, *parent, tgt);
    } else {
        st.remove = true;
    }
}

// aircraft._follow_path
static void follow_path(Ctx& c, Side& side, Tower& a, AirSt& st, const TowerSpec& ts) {
    if (st.use_target_path) {
        curve_flight(c, side, a, st, ts);
        return;
    }
    const FPath* path = path_of(st);
    if (!st.has_path || !path) {
        Tower* parent = a.has_parent ? side.tower(a.parent_id) : nullptr;
        if (parent) { a.x = f32(parent->x); a.y = f32(parent->y); }
        set_rotation(a, 90.0);
        return;
    }
    double ox, oy;
    origin_of(side, &ox, &oy);
    if (st.on_path) on_path(a, st, ts, *path, ox, oy);
    else off_path(a, st, ts, *path, ox, oy);
}

// ---- [redeploy] the RedeployTower flight (aircraft._redeploy_motion, tower_moved, on_remove, redeploy) ----
static const double REDEPLOY_WAIT = 0.30000001192092896;  // 0x3e99999a
static const i64 MASK_BLOCK_BIT = 1;

static void remove_mask_mod(Side& side, const AirSt& st) {  // aircraft._remove_mask_mod
    if (!st.has_mod) return;
    for (size_t i = 0; i < side.mask_mods.size(); i++)
        if (side.mask_mods[i] == st.mod) { side.mask_mods.erase(side.mask_mods.begin() + (long)i); return; }
}

static void set_can_upgrade(Tower& t, bool v) { dset(t.flags, KAIR::can_upgrade, Val::bo(v)); }

bool air_can_upgrade_flag(const Data& d, const Tower& t) {
    const Val* v = dget(t.flags, KAIR::can_upgrade);
    if (v) return v->truthy();
    const TowerDefA* td = d.act.tower(t.type_name);
    return t.kind != K2::k_subtower && td && !td->combos.empty();  // 0 on a CreateTower tower
}

// aircraft.tower_moved: CTowerMovedEvent (moved flag) -> modifiers.on_tower_moved, the tower's aircraft GeneratePath
static void tower_moved(Ctx& c, Side& side, i64 tid) {
    on_tower_moved(c, side, tid);
    Tower* t = side.tower(tid);
    if (!t) return;
    for (i64 cid : t->children) {
        Tower* ch = side.tower(cid);
        if (!ch || ch->kind != K2::k_aircraft || !ch->air.present || ch->air.custom_path) continue;
        ch->air.cx = f32(t->x);
        ch->air.cy = f32(t->y);
        ch->air.has_path = true;
    }
}

// aircraft._redeploy_motion (UpdateMotion mode 0x10, 0x10029e783-0x10029ec80): the generic move's goal vector
static void redeploy_motion(Ctx& c, Side& side, Tower& a, AirSt& st, double* vx, double* vy) {
    *vx = 0.0;
    *vy = 0.0;
    if (st.waiting) {
        st.wait = f32(st.wait - DT);
        if (st.wait <= 0.0) st.waiting = false;
        return;
    }
    Tower* t = side.tower(st.carry_id);
    if (st.carrying) {
        *vx = f32(st.dropx - a.x);
        *vy = f32(st.dropy - a.y);
        if (f32(f32(*vx * *vx) + f32(*vy * *vy)) < PATROL_REACHED_D2) {
            st.carrying = false;
            st.mode = st.prev_mode;
            if (t) {
                remove_mask_mod(side, st);
                st.has_mod = false;
                t->x = st.dropx;
                t->y = st.dropy;
                t->enabled = true;
                set_can_upgrade(*t, st.saved_flag);
                tower_moved(c, side, t->id);
            }
        }
        return;
    }
    if (!t) return;
    *vx = f32(t->x - a.x);
    *vy = f32(t->y - a.y);
    if (f32(f32(*vx * *vx) + f32(*vy * *vy)) < PATROL_REACHED_D2) {
        if (air_can_place(c, side, *t, st.dropx, st.dropy)) {
            st.carrying = st.waiting = true;
            st.wait = REDEPLOY_WAIT;
            bool ur = false;
            double r = 0.0, w = 0.0, h = 0.0;
            air_footprint(c, *t, &ur, &r, &w, &h);
            MaskMod m;
            m.circle = ur;
            m.cx = st.dropx;
            m.cy = st.dropy;
            m.a = f32(ur ? r : w);
            m.b = ur ? 0.0 : f32(h);
            m.flags = MASK_BLOCK_BIT;
            st.mod = m;
            st.has_mod = true;
            side.mask_mods.push_back(m);
            t->enabled = false;
        } else {
            st.mode = st.prev_mode;
            set_can_upgrade(*t, st.saved_flag);
        }
    }
}

void air_on_remove(Side& side, const Tower& a) {  // aircraft.on_remove (CAircraft::OnRemove @0x10029e1ce)
    const AirSt& st = a.air;
    if (!st.present || st.mode != AM_REDEPLOY || !st.carrying) return;
    Tower* t = side.tower(st.carry_id);
    if (t) {
        t->x = st.dropx;
        t->y = st.dropy;
        t->enabled = true;
        set_can_upgrade(*t, st.saved_flag);
    }
    remove_mask_mod(side, st);
}

// aircraft.update_motion (CAircraft::Process tail + UpdateMotion @0x10029e2dc)
static void update_motion(Ctx& c, Side& side, Tower& a, const TowerSpec& ts) {
    AirSt& st = a.air;
    if (st.has_curve_target && live_row(side, true, st.curve_target) < 0) st.has_curve_target = false;
    if (st.has_pursuit) {
        i64 r = live_row(side, true, st.pursuit);
        if (r < 0) st.has_pursuit = false;
        else st.pursuit = side.bloons.id[r];
    }
    i64 mode = st.mode;
    if (mode == AM_FOLLOW_PATH) {
        follow_path(c, side, a, st, ts);
        return;
    }
    double vx = 0.0, vy = 0.0;
    if (mode == AM_FOLLOW_PLAYER || mode == AM_LOCK_IN_PLACE) {
        vx = f32(st.mtx - a.x);
        vy = f32(st.mty - a.y);
        avoid_other_aircraft(side, a);
    } else if (mode == AM_PATROL) {
        i64 idx = st.patrol_idx;
        if (idx == 0 || idx == 1) {
            double px = idx ? st.pbx : st.pax, py = idx ? st.pby : st.pay;
            vx = f32(px - a.x);
            vy = f32(py - a.y);
        }
        if (PATROL_REACHED_D2 > f32(f32(vx * vx) + f32(vy * vy))) st.patrol_idx = (((idx + 1) % 2) + 2) % 2;
    } else if (mode == AM_PURSUIT) {
        i64 r = live_row(side, st.has_pursuit, st.pursuit);
        if (r >= 0) {
            double bx = (double)side.bloons.x[r], by = (double)side.bloons.y[r];
            double ux = f32(bx - a.x), uy = f32(by - a.y);
            double ln = a_sqrt(f32(f32(ux * ux) + f32(uy * uy)));
            double cc = py_min(py_max(f32(PURSUIT_STANDOFF - ln), PURSUIT_CLAMP_LO), PURSUIT_CLAMP_HI);
            double m = f32(f32(1.0 / cc) * PURSUIT_FACTOR);
            vx = f32(m + ux);
            vy = f32(m + uy);
        } else {
            i64 t = pursuit_target(c, side, a, ts);
            st.has_pursuit = t >= 0;
            st.pursuit = t >= 0 ? t : 0;
        }
        avoid_other_aircraft(side, a);
    } else if (mode == AM_REDEPLOY) {
        redeploy_motion(c, side, a, st, &vx, &vy);
        avoid_other_aircraft(side, a);
        if (st.mode == AM_FOLLOW_PATH) return;  // restored FollowPath: no generic move (0x10029eb08)
    }
    generic_move(side, a, st, ts, vx, vy);
}

// engine.subtowers._process_flying: CBaseTower::Process (weapons, elapsed), CAircraft::Process / UpdateMotion
static void process_flying(Ctx& c, Side& side, Tower& a) {
    const TowerSpec& ts = spec_of(c.s, a);
    dset(a.flags, KAIR::rotates_to_target, Val::bo(ts.air.rotates));
    if (a.enabled) {
        recombine_if_dirty(c, side, a);
        i64 id = a.id;
        // CBaseTower::ProcessWeapon 0x1002b2ddb: no weapon Process while not functionally enabled (Knock Out)
        bool functional = a.mods.empty() || functionally_enabled(a);
        Scratch<i64> slots_s;  // [C4a]
        struct Arg {
            Ctx& c;
            Side& side;
            Tower& a;
            const TowerSpec& ts;
            i64 id;
            bool functional;
        } arg{c, side, a, ts, id, functional};
        draw_weapon_sprites(side, a, ts);
        run_weapon_slots(a, ts, *slots_s, [](void* p, i64 slot) -> int {
            Arg& g = *(Arg*)p;
            int fired = 0;
            if (slot >= 0 && slot < (i64)g.a.weapons.size()) {
                WeaponSt& ws = g.a.weapons[(size_t)slot];
                const WeaponSpec* w = g.ts.weapon(slot);
                if (ws.present && w && g.functional) fired = process_weapon(g.c, g.side, g.a, ws, *w) ? 1 : 0;
            }
            return g.side.tower(g.id) ? fired : -1;
        }, &arg);
        if (!side.tower(id)) return;
        a.air.elapsed = f32(a.air.elapsed + DT);
        if (ts.air.has_duration) {  // [package 6+] Duration > 0: lifetime_left, removal at elapsed >= Duration
            a.sub.has_life = true;
            a.sub.life = f32(ts.air.duration - a.air.elapsed);
            if (a.air.elapsed >= ts.air.duration) a.air.remove = true;
        }
    }
    update_motion(c, side, a, ts);
    // [package 6+] Duration, TerminateAtEndOfPath, a carrier without a new target: removed in the same tick
    if (a.air.remove) {
        remove_tower(c, side, a.id);
        return;
    }
    const Val* sold = dget(a.flags, K2::sold);  // [air-sold] its parent was removed this tick: after this run
    if (sold && sold->truthy()) remove_tower(c, side, a.id);
}

// engine.subtowers.process_aircraft: the AIRCRAFT phase of field c.slot (aircraft in insertion order)
void process_aircraft(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    std::vector<i64> ids;
    for (auto& t : side.towers)
        if (t.kind == K2::k_aircraft) ids.push_back(t.id);
    for (i64 id : ids) {
        Tower* a = side.tower(id);
        if (!a || !a->air.present) continue;  // aircraft without flight state: refused by the support check
        process_flying(c, side, *a);
    }
}

// match.match.apply_cursor (CAircraftManager::Input): FollowPlayer aircraft of a player with a cursor fly to it
void apply_cursor(State& s) {
    for (size_t p = 0; p < s.players.size() && p < s.sides.size(); p++) {
        const Player& pl = s.players[p];
        if (!pl.has_cursor) continue;
        for (auto& t : s.sides[p].towers) {
            if (t.kind != K2::k_aircraft || !t.air.present || t.air.mode != AM_FOLLOW_PLAYER) continue;
            t.air.mtx = pl.cursor_x;
            t.air.mty = pl.cursor_y;
        }
    }
}

// fs_actions.cpp's pre-tick check for a tower with children: its upgrade (air_on_parent_upgraded) and sale
// (air_remove_children) are native when every child is a flying list aircraft; a sale whose aircraft GoneTower a
// status or a status-applying aircraft projectile would read runs on Python (as the tower's own, fs_actions.cpp). An
// aircraft id is rejected NO_SUCH_TOWER by both engines (match._find_tower); flight commands are native.
bool air_action_native(const State& s, const PendingAction& a) {
    if (a.kind != PA_SELL && a.kind != PA_UPGRADE) return true;
    const Side& side = s.sides[(size_t)(a.player & 1)];
    const Tower* t = nullptr;
    for (auto& x : side.towers)
        if (x.id == a.tower_id) t = &x;
    if (!t) return true;
    for (i64 cid : t->children) {
        const Tower* ch = nullptr;
        for (auto& x : side.towers)
            if (x.id == cid) ch = &x;
        // [pkg7] CreateTower sub-towers too: removed with the tower, skipped by the upgrade's child loop
        if (!ch || ((ch->kind != K2::k_aircraft || !ch->air.present) && ch->kind != K2::k_subtower)) return false;
        // [package 6+] a sale: the aircraft's GoneTower (statuses, status-applying projectiles) is carried natively
        // (fs_actions.cpp remove_tower), and so is [package 3] a pending RandomFire of a removed plane, which keeps
        // firing from it (ColTask::user_tower)
    }
    return true;
}

// engine.towers.remove_tower: the children are removed (recursively) right after the tower leaves the vector, then
// the tower is unlinked from its parent (fs_actions.cpp remove_tower hook). [s-sentry] a CreateTower sub-tower
// (kind "subtower") is only flagged (flags["sold"] = +0x184, parent nulled): CBaseTower::HandleEvent(CTowerRemovedEvent)
// @0x1002b2098; process_towers removes it after its next Process (session S trace 12486 / 12487)
void air_remove_children(Ctx& c, Side& side, const Tower& t) {
    for (i64 cid : t.children) {
        Tower* ch = side.tower(cid);
        if (!ch) continue;
        if (ch->kind == K2::k_subtower) {
            dset(ch->flags, K2::sold, Val::bo(true));
            ch->has_parent = false;
            ch->parent_id = 0;
        } else if (ch->kind == K2::k_aircraft && ch->air.present) {
            // [air-sold] a sold tower's aircraft runs once more in this tick's AIRCRAFT phase, then leaves
            // (process_flying); it keeps its own resolved spec (offside trace 230748 frame 2247: the darts 1940 /
            // 1941 fired by aircraft 1899 in its parent's removal tick)
            dset(ch->flags, K2::sold, Val::bo(true));
            ch->has_parent = false;
            ch->parent_id = 0;
        } else {
            remove_tower(c, side, cid);
        }
    }
    if (t.has_parent) {
        Tower* par = side.tower(t.parent_id);
        if (par) {
            auto& ch = par->children;
            auto it = std::find(ch.begin(), ch.end(), t.id);
            if (it != ch.end()) ch.erase(it);
        }
    }
}

// engine.towers.apply_upgrade's child loop (after the owner's RNG step): every child takes the RNG; a list aircraft
// takes the parent's sequence, its new spec (the new parent spec's aircraft_spec) and _sync_weapons with the new
// spec's swapped_slots_last (the resolved aircraft object always changes with the sequence), replaced weapons detach
// their live tasks, modifiers dirty
void air_on_parent_upgraded(Ctx& c, Side& side, Tower& parent, const TowerSpec& nw) {
    i64 pid = parent.id;
    std::vector<i64> kids = parent.children;
    for (i64 cid : kids) {
        Tower* ch = side.tower(cid);
        Tower* par = side.tower(pid);
        if (!ch || !par || ch->kind == K2::k_subtower) continue;
        ch->rng_state = par->rng_state;
        // [package 6+] a launched plane keeps its own .tower (no re-resolve): only the RNG copy
        const Val* lv = dget(ch->flags, KAIR::launched);
        if (ch->kind != K2::k_aircraft || nw.air.child_spec < 0 || (lv && lv->truthy())) continue;
        const TowerSpec& old = *c.d.specs[(size_t)ch->spec];
        const TowerSpec& ns = *c.d.specs[(size_t)nw.air.child_spec];
        ch->upgrade_seq = par->upgrade_seq;
        ch->spec = nw.air.child_spec;
        std::vector<WeaponSt> out(ns.weapons.size());
        std::vector<i64> replaced;
        for (size_t slot = 0; slot < ns.weapons.size(); slot++) {
            const WeaponSpec* w = ns.weapon((i64)slot);
            bool has_cur = slot < ch->weapons.size() && ch->weapons[slot].present;
            if (!w) {
                out[slot].present = false;
                if (has_cur) replaced.push_back((i64)slot);
                continue;
            }
            const WeaponSpec* ow = old.weapon((i64)slot);
            if (!has_cur || !ow || contains_l(ns.life.swapped_last, (i64)slot)) {
                new_weapon(out[slot], (i64)slot, *w, ns.life);
                if (has_cur) replaced.push_back((i64)slot);
                continue;
            }
            out[slot] = std::move(ch->weapons[slot]);
            if (old.life.slot_active((i64)slot) != ns.life.slot_active((i64)slot))
                out[slot].enabled = ns.life.slot_active((i64)slot);
        }
        for (size_t slot = ns.weapons.size(); slot < ch->weapons.size(); slot++)
            if (ch->weapons[slot].present) replaced.push_back((i64)slot);
        ch->weapons = std::move(out);
        detach_tasks(side, ch->id, replaced);
        ch->modifiers_dirty = true;
    }
}

// engine.subtowers.spawn_aircraft (AircraftList[0]; the others are reported by Python, and refused by static.py) +
// engine.towers.create_tower(kind="aircraft", parent_id) + engine.aircraft.init_list_aircraft
void air_spawn_list_aircraft(Ctx& c, Side& side, i64 parent_id) {
    Tower* parent = side.tower(parent_id);
    if (!parent) return;
    const TowerSpec& ps = spec_of(c.s, *parent);
    if (ps.air.child_spec < 0) return;
    const TowerSpec& ts = *c.d.specs[(size_t)ps.air.child_spec];
    const TowerLife& L = ts.life;
    Tower t;
    t.id = c.s.new_id();
    t.type_name = ts.type_name;
    t.x = f32(parent->x);
    t.y = f32(parent->y);
    t.owner = parent->owner;
    t.placed_tick = c.tick;
    t.total_spent = 0.0;
    t.kind = K2::k_aircraft;
    t.has_parent = true;
    t.parent_id = parent_id;
    parent->children.push_back(t.id);
    t.rng_state = parent->rng_state;  // copied to sub-objects (ES §7.1)
    t.upgrade_seq = parent->upgrade_seq;
    dset(t.flags, intern("parent_type"), Val::st(parent->type_name));
    t.spec = ps.air.child_spec;
    t.targeting = L.targeting;
    if (ts.air.has_duration) {  // [package 6+] create_tower: Duration > 0 -> lifetime_left
        t.sub.has_life = true;
        t.sub.life = ts.air.duration;
    }
    t.weapons.resize(ts.weapons.size());
    for (size_t slot = 0; slot < ts.weapons.size(); slot++) {
        const WeaponSpec* w = ts.weapon((i64)slot);
        WeaponSt& ws = t.weapons[slot];
        if (!w) { ws.present = false; continue; }
        // engine.towers._new_weapon
        ws = WeaponSt();
        ws.present = true;
        ws.slot = (i64)slot;
        ws.enabled = L.slot_active((i64)slot);
        if (w->starts_on_cooldown) ws.phase = WP_COOLDOWN;
        if (slot < L.new_ammo.size() && L.new_ammo[slot].first) {
            ws.has_ammo = true;
            ws.ammo = L.new_ammo[slot].second;
        }
    }
    dset(t.flags, K2::has_aura, Val::bo(L.has_aura));
    i64 id = t.id;
    side.towers.push_back(std::move(t));
    on_tower_spawned(c, side, id);  // CAircraftManager::Add -> CTowerManager::Add: CTowerSpawnedEvent
    Tower& a = side.towers.back();
    // AllowFiringOnlyOnRoundStart aircraft weapons: refused by static.py (no list aircraft has one)
    fire_placement_sequence(c, side, a, ts, L.placement_seq);
    Tower* ap = side.tower(id);
    parent = side.tower(parent_id);
    if (!ap || !parent) return;
    // aircraft._new_state
    AirSt& st = ap->air;
    st = AirSt();
    st.present = true;
    st.mode = ts.air.init_mode;
    st.prev_mode = st.mode;
    st.path_index = ts.air.default_path;
    st.terminate_at_end = ts.air.terminate_at_end;
    dset(ap->flags, KAIR::air, Val::none());  // placeholder: the bridge exports the AirState here
    dset(ap->flags, KAIR::rotates_to_target, Val::bo(ts.air.rotates));
    if (!dget(ap->flags, K2::rotation_deg)) dset(ap->flags, K2::rotation_deg, Val::fl(0.0));
    // init_list_aircraft
    ap->x = f32(parent->x);
    ap->y = f32(parent->y);
    set_rotation(*ap, 90.0);  // [fix-air] SetAircraftAngle(90)
    st.mtx = ap->x;
    st.mty = f32(ap->y + MOVE_TARGET_OFFSET_Y);
    if (st.mode != AM_PURSUIT) st.has_pursuit = false;  // set_flight_mode
    st.cx = f32(parent->x);
    st.cy = f32(parent->y);
    st.pax = ap->x; st.pay = ap->y; st.pbx = ap->x; st.pby = ap->y;
}

// ------------------------------------------------------------------------------------------------------------
// [package 6+] LaunchAircraft (engine.subtowers.launch_aircraft -> engine.aircraft.launch)
// ------------------------------------------------------------------------------------------------------------

// lerp_f (MATHS::lerp, aircraft._lerp): fs_status.cpp
static inline double rng_unit(i64 s) { return f32(f32((double)s) * INV_2_31); }                   // aircraft._rng_unit

// aircraft.switch_to_path (CAircraft::SwitchToPath @0x10029f014; the path distance is kept)
static void switch_to_path(AirSt& st, i64 idx, bool on_path) {
    st.path_index = idx;
    st.on_path = on_path;
    st.jtx = st.jty = st.jdx = st.jdy = 0.0;
    st.has_path = true;
}

// CLaunchAircraftTask::FireAt @0x1003e49d8 + InitialiseAircraft @0x1003e4b90: towers.create_tower(kind="aircraft",
// own_definition=True) of the Aircraft type at the user tower, then _new_state, the user tower's camo, the world-origin
// start, one MINSTD step copied to the plane, the custom path (two user-tower draws per entry) / curve flight / unit
// path at the task position
static void launch_aircraft(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Tower* parent = tctx_tower(t);
    if (!parent || !n.launch) {
        c.report(K::unimplemented, KAIR::LaunchAircraft);
        return;
    }
    const AirLaunch& L = *n.launch;
    const double xmin = 0.0, xmax = SIDE_W, ymin = 0.0, ymax = SIDE_H;  // aircraft.map_rect
    double posx, posy;
    if (L.has_origin) {
        posx = lerp_f(xmin, xmax, f32(L.origin_x));
        posy = lerp_f(ymin, ymax, f32(L.origin_y));
    } else {
        posx = f32(t.ox);
        posy = f32(t.oy);
    }
    // MaxAircraft counts every aircraft of the user tower (+0x128 size), any type
    i64 n_air = 0;
    for (i64 cid : parent->children) {
        Tower* ch = side.tower(cid);
        if (ch && ch->kind == K2::k_aircraft) n_air++;
    }
    if (L.max_aircraft != -1 && L.max_aircraft <= n_air) return;
    // towers.create_tower(type, parent.x, parent.y, owner, price_paid=0.0, kind="aircraft", parent_id, own_definition)
    const TowerSpec& ts = *c.d.specs[(size_t)L.spec];
    const TowerLife& TL = ts.life;
    i64 pid = parent->id;
    Tower nt;
    nt.id = c.s.new_id();
    nt.type_name = ts.type_name;
    nt.x = f32(parent->x);
    nt.y = f32(parent->y);
    nt.owner = parent->owner;
    nt.placed_tick = c.tick;
    nt.total_spent = 0.0;
    nt.kind = K2::k_aircraft;
    nt.has_parent = true;
    nt.parent_id = pid;
    parent->children.push_back(nt.id);
    nt.rng_state = parent->rng_state;  // copied to sub-objects (ES §7.1)
    dset(nt.flags, KAIR::launched, Val::bo(true));
    nt.spec = L.spec;
    nt.targeting = TL.targeting;
    if (ts.air.has_duration) {
        nt.sub.has_life = true;
        nt.sub.life = ts.air.duration;
    }
    nt.weapons.resize(ts.weapons.size());
    for (size_t slot = 0; slot < ts.weapons.size(); slot++) {
        const WeaponSpec* w = ts.weapon((i64)slot);
        if (!w) { nt.weapons[slot].present = false; continue; }
        new_weapon(nt.weapons[slot], (i64)slot, *w, TL);
    }
    dset(nt.flags, K2::has_aura, Val::bo(TL.has_aura));
    i64 id = nt.id;
    side.towers.push_back(std::move(nt));
    on_tower_spawned(c, side, id);  // CAircraftManager::Add -> CTowerManager::Add: CTowerSpawnedEvent
    Tower& tb = side.towers.back();
    for (auto& ws : tb.weapons) {
        if (!ws.present) continue;
        const WeaponSpec* w = ts.weapon(ws.slot);
        if (w && w->allow_firing_only_on_round_start && side.round.active) reset_for_round(side, ws, *w);
    }
    fire_placement_sequence(c, side, tb, ts, TL.placement_seq);
    Tower* ap = side.tower(id);
    parent = side.tower(pid);
    if (!ap || !parent) return;
    // aircraft._new_state
    AirSt& st = ap->air;
    st = AirSt();
    st.present = true;
    st.mode = ts.air.init_mode;
    st.prev_mode = st.mode;
    st.path_index = ts.air.default_path;
    st.terminate_at_end = ts.air.terminate_at_end;
    dset(ap->flags, KAIR::air, Val::none());  // placeholder: the bridge exports the AirState here
    dset(ap->flags, KAIR::rotates_to_target, Val::bo(ts.air.rotates));
    if (!dget(ap->flags, K2::rotation_deg)) dset(ap->flags, K2::rotation_deg, Val::fl(0.0));
    // +0x260: the plane inherits the user tower's camo detection (FireAt 0x1003e4a4b)
    const TowerSpec& ps = spec_of(c.s, *parent);
    if (mod_flag(parent->mods, KM::CanTargetCamo, ps.can_target_camo)) dset(ap->flags, K2::can_target_camo, Val::bo(true));
    // UnknownsConfig.aircraft_launch_position "world_origin": the plane starts at world (0, 0)
    double lx, ly;
    origin_of(side, &lx, &ly);
    ap->x = f32(-lx);
    ap->y = f32(-ly);
    st.mtx = ap->x;
    st.mty = f32(ap->y + MOVE_TARGET_OFFSET_Y);
    // one MINSTD step on the user tower, copied to the plane (+1 if 0) (0x1003e4c2f)
    parent->rng_state = minstd_next(parent->rng_state);
    ap->rng_state = parent->rng_state != 0 ? parent->rng_state : 1;
    if (L.has_path) {
        std::vector<double> xs, ys;
        for (auto& e : L.path) {  // GeneratePathNode @0x1003e509e: two user-tower draws per entry
            parent->rng_state = minstd_next(parent->rng_state);
            double u1 = rng_unit(parent->rng_state);
            parent->rng_state = minstd_next(parent->rng_state);
            double u2 = rng_unit(parent->rng_state);
            double fx = lerp_f(f32(e[0]), f32(e[1]), u1), fy = lerp_f(f32(e[2]), f32(e[3]), u2);
            xs.push_back(f32(f32(fx * f32(xmax - xmin)) + xmin));
            ys.push_back(f32(f32(fy * f32(ymax - ymin)) + ymin));
        }
        st.custom_path = std::make_shared<FPath>(make_path(std::move(xs), std::move(ys)));
        st.cx = 0.0;
        st.cy = 0.0;
    } else if (L.use_target_path) {
        st.use_target_path = true;
    } else {
        st.cx = posx;  // GeneratePath(task.GetXY())
        st.cy = posy;
    }
    if (st.mode != AM_PURSUIT) st.has_pursuit = false;  // set_flight_mode (Init @0x10029dc5a)
    if (st.use_target_path) {
        i64 tgt = find_target_from_parent_mode(c, side, *ap);
        st.has_curve_target = tgt >= 0;
        st.curve_target = tgt >= 0 ? tgt : 0;
        if (tgt >= 0) generate_curve_to_target(side, st, *parent, tgt);
    }
    if (!L.has_path && !L.use_target_path) switch_to_path(st, L.path_index, true);
}

void air_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_LAUNCH_AIRCRAFT: launch_aircraft(c, node, t); return;
        case TT_AIR_REPORT: c.report(K::unimplemented, node.type_name); return;  // tasks.special.binary_only
        default: return;
    }
}


// match.match._do_set_cursor: the player's cursor (f32); apply_cursor hands it to FollowPlayer aircraft
ActionRes air_set_cursor(Ctx& c, const PendingAction& a) {
    Player& p = c.s.players[(size_t)a.player];
    p.has_cursor = true;
    p.cursor_x = f32(a.x);
    p.cursor_y = f32(a.y);
    return make_result(c, a, true, -1);
}

// Python float(v) / int(v) / str(v) of a command argument (TypeError / ValueError -> false)
static bool arg_float(PyObject* args, Py_ssize_t i, double* out) {
    if (i >= PyTuple_Size(args)) return false;
    PyObject* f = PyNumber_Float(PyTuple_GET_ITEM(args, i));
    if (!f) { PyErr_Clear(); return false; }
    *out = PyFloat_AS_DOUBLE(f);
    Py_DECREF(f);
    return true;
}
static bool arg_int(PyObject* args, Py_ssize_t i, i64* out) {
    if (i >= PyTuple_Size(args)) return false;
    PyObject* v = PyNumber_Long(PyTuple_GET_ITEM(args, i));
    if (!v) { PyErr_Clear(); return false; }
    long long x = PyLong_AsLongLong(v);
    Py_DECREF(v);
    if (x == -1 && PyErr_Occurred()) { PyErr_Clear(); return false; }
    *out = x;
    return true;
}

// engine.subtowers.tower_command -> engine.aircraft.command on the tower's first aircraft (+0x128[0])
bool air_tower_command(Ctx& c, const PendingAction& a, Tower& t, ActionRes* out) {
    Side& side = c.s.sides[(size_t)a.player];
    Tower* plane = nullptr;
    for (i64 cid : t.children) {
        Tower* ch = side.tower(cid);
        if (ch && ch->kind == K2::k_aircraft) { plane = ch; break; }
    }
    const std::string& cmd = str_of(a.str_arg);
    bool known = cmd == "flight_mode" || cmd == "move_target" || cmd == "patrol" || cmd == "flight_path" ||
                 cmd == "redeploy";
    if (!plane || !plane->air.present || !known) return false;
    AirSt& st = plane->air;
    const TowerSpec& ts = spec_of(c.s, *plane);
    PyObject* act = PyObject_GetAttrString(a.obj, "action");
    PyObject* args0 = act ? PyObject_GetAttrString(act, "args") : nullptr;
    PyObject* tgt0 = act ? PyObject_GetAttrString(act, "target_tower_id") : nullptr;  // [redeploy]
    Py_XDECREF(act);
    PyObject* args = args0 ? PySequence_Tuple(args0) : nullptr;
    Py_XDECREF(args0);
    if (!args) { PyErr_Clear(); args = PyTuple_New(0); }
    bool has_tgt = false;
    i64 tgt = 0;
    if (tgt0 && tgt0 != Py_None) {
        long long v = PyLong_AsLongLong(tgt0);
        if (v == -1 && PyErr_Occurred()) PyErr_Clear();
        else { has_tgt = true; tgt = v; }
    }
    if (!tgt0) PyErr_Clear();
    Py_XDECREF(tgt0);
    if (cmd == "redeploy") {  // [redeploy] subtowers.tower_command -> aircraft.redeploy
        double x, y;
        int why = -1;
        if (!arg_float(args, 0, &x) || !arg_float(args, 1, &y)) why = KA::R_INVALID_ARGUMENT;
        Py_DECREF(args);
        i64 slot = -1;
        if (why < 0) {
            for (size_t i = 0; i < ts.weapons.size() && slot < 0; i++) {  // aircraft.redeploy_slot
                const WeaponSpec* w = ts.weapons[i].get();
                if (!w || !w->manually_fired) continue;
                for (const TaskNode& n : w->tasks)
                    if (n.type_name == KA::RedeployTower) { slot = (i64)i; break; }
            }
            int p = (int)a.player;
            if (slot < 0) why = KA::R_NO_ABILITY;
            else if (pw_ui_disabled(c.s, p, PWF_ABILITIES) || stat_truthy(c.s.players[(size_t)p].stats, KA::abilities_blocked))
                why = KA::R_ABILITIES_BLOCKED;
            else if (!plane->enabled || !ability_ready_c(*plane, slot)) why = KA::R_ABILITY_NOT_READY;
        }
        Tower* t = (why < 0 && has_tgt) ? side.tower(tgt) : nullptr;
        if (why < 0) {
            static const int k_village = intern("MonkeyVillage"), k_farm = intern("BananaFarm"),
                             k_super = intern("SuperMonkey");
            if (!t || t->owner != plane->owner || (t->kind != K2::k_tower && t->kind != K2::k_subtower)) {
                why = KA::R_INVALID_ARGUMENT;
            } else {
                i64 p1 = 0;  // TowerState.p1: upgrade_seq.count(0)
                for (auto u : t->upgrade_seq) p1 += u == 0 ? 1 : 0;
                if (t->type_name == k_village || t->type_name == k_farm || (t->type_name == k_super && p1 >= 4))
                    why = KA::R_INVALID_ARGUMENT;  // aircraft.REDEPLOY_EXCLUDED
                else if (!air_can_place(c, side, *t, f32(x), f32(y)))
                    why = KA::R_INVALID_ARGUMENT;
            }
        }
        if (why >= 0) {
            *out = make_result(c, a, false, why);
            return true;
        }
        WeaponSt& ws = plane->weapons[(size_t)slot];
        ws.phase = WP_COOLDOWN;  // CWeapon::EnterCooldown
        ws.timer = 0.0;
        st.prev_mode = st.mode;
        st.carry_id = t->id;
        st.dropx = f32(x);
        st.dropy = f32(y);
        st.carrying = st.waiting = false;
        st.wait = 0.0;
        st.has_mod = false;
        st.saved_flag = true;
        st.mode = AM_REDEPLOY;  // set_flight_mode(REDEPLOY): the pursuit target is kept, +0x146 saved and cleared
        st.saved_flag = air_can_upgrade_flag(c.d, *t);
        set_can_upgrade(*t, false);
        *out = make_result(c, a, true, -1);
        out->info.push_back(KV{KA::tower_id, Val::in(a.tower_id)});
        return true;
    }
    int err = 0;  // 0 ok, 1 "mode", 2 "args"
    if (cmd == "flight_mode") {
        if (PyTuple_Size(args) < 1) {
            err = 2;
        } else {
            PyObject* s = PyObject_Str(PyTuple_GET_ITEM(args, 0));
            i64 mode = 0;
            if (s) {
                const char* m = PyUnicode_AsUTF8(s);
                std::string ms = m ? m : "";
                if (ms == "FollowPath") mode = AM_FOLLOW_PATH;
                else if (ms == "Patrol") mode = AM_PATROL;
                else if (ms == "FollowPlayer") mode = AM_FOLLOW_PLAYER;
                else if (ms == "LockInPlace") mode = AM_LOCK_IN_PLACE;
                else if (ms == "RedeployTower") mode = AM_REDEPLOY;
                else if (ms == "Pursuit") mode = AM_PURSUIT;
                Py_DECREF(s);
            } else {
                PyErr_Clear();
            }
            if (mode == 0 || !(ts.air.modes & mode)) {
                err = 1;
            } else {
                st.pax = plane->x; st.pay = plane->y; st.pbx = plane->x; st.pby = plane->y;
                st.patrol_idx = 0;
                st.mode = mode;
                if (mode != AM_PURSUIT && mode != AM_REDEPLOY) st.has_pursuit = false;
                Tower* ct = mode == AM_REDEPLOY ? side.tower(st.carry_id) : nullptr;  // set_flight_mode
                if (ct) {
                    st.saved_flag = air_can_upgrade_flag(c.d, *ct);
                    set_can_upgrade(*ct, false);
                }
            }
        }
    } else if (cmd == "move_target") {
        double x, y;
        if (arg_float(args, 0, &x) && arg_float(args, 1, &y)) { st.mtx = f32(x); st.mty = f32(y); }
        else err = 2;
    } else if (cmd == "patrol") {
        if (!(ts.air.modes & AM_PATROL)) {
            err = 1;
        } else {
            st.mode = AM_PATROL;  // set_flight_mode before the arguments are read (as Python)
            st.has_pursuit = false;
            double v[4];
            bool ok = true;
            for (int i = 0; i < 4 && ok; i++) ok = arg_float(args, i, &v[i]);
            if (ok) {
                st.pax = f32(v[0]); st.pay = f32(v[1]); st.pbx = f32(v[2]); st.pby = f32(v[3]);
                st.patrol_idx = 0;
            } else {
                err = 2;
            }
        }
    } else {  // flight_path
        i64 delta;
        if (st.mode != AM_FOLLOW_PATH || st.use_target_path || st.custom_path) {
            err = 1;
        } else if (!arg_int(args, 0, &delta)) {
            err = 2;
        } else {
            i64 n = (i64)unit_paths().size();
            st.path_index = (((st.path_index + delta) % n) + n) % n;  // switch_to_path(..., on_path=False)
            st.on_path = false;
            st.jtx = st.jty = st.jdx = st.jdy = 0.0;
            st.has_path = true;
        }
    }
    Py_DECREF(args);
    if (err) {
        *out = make_result(c, a, false, KA::R_INVALID_ARGUMENT);
        return true;
    }
    *out = make_result(c, a, true, -1);
    out->info.push_back(KV{KA::tower_id, Val::in(a.tower_id)});
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// import / export
// ------------------------------------------------------------------------------------------------------------

static bool a_f64(PyObject* o, double* out) {
    double v = PyFloat_AsDouble(o);
    if (v == -1.0 && PyErr_Occurred()) return false;
    *out = v;
    return true;
}
static bool a_i64(PyObject* o, i64* out) {
    long long v = PyLong_AsLongLong(o);
    if (v == -1 && PyErr_Occurred()) return false;
    *out = v;
    return true;
}
static bool a_bool(PyObject* o, bool* out) {
    int t = PyObject_IsTrue(o);
    if (t < 0) return false;
    *out = t != 0;
    return true;
}
static bool a_pair(PyObject* o, double* x, double* y) {
    PyObject* f = PySequence_Fast(o, "pair");
    if (!f) return false;
    bool ok = PySequence_Fast_GET_SIZE(f) == 2 && a_f64(PySequence_Fast_GET_ITEM(f, 0), x) &&
              a_f64(PySequence_Fast_GET_ITEM(f, 1), y);
    Py_DECREF(f);
    if (!ok && !PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "aircraft pair");
    return ok;
}
static bool a_opt_i64(PyObject* o, bool* has, i64* out) {
    if (o == Py_None) { *has = false; *out = 0; return true; }
    *has = true;
    return a_i64(o, out);
}

bool air_spec_from(PyObject* d, AirSpec* a) {
    PyObject* cs = PyDict_GetItemString(d, "aircraft_spec");  // a placed tower: its list aircraft's spec index
    if (cs && cs != Py_None) {
        i64 v;
        if (!a_i64(cs, &v)) return false;
        a->child_spec = (int)v;
    }
    PyObject* v = PyDict_GetItemString(d, "air");  // borrowed; absent = not an aircraft spec
    if (!v || v == Py_None) return true;
    PyObject* r = PyDict_GetItemString(v, "radius");
    PyObject* s = PyDict_GetItemString(v, "speed");
    PyObject* rt = PyDict_GetItemString(v, "rotates");
    PyObject* im = PyDict_GetItemString(v, "init_mode");
    PyObject* dp = PyDict_GetItemString(v, "default_path");
    PyObject* te = PyDict_GetItemString(v, "terminate_at_end");
    PyObject* md = PyDict_GetItemString(v, "modes");
    PyObject* du = PyDict_GetItemString(v, "duration");  // [package 6+] None | f32(Duration)
    if (!r || !s || !rt || !im || !dp || !te || !md || !du) {
        PyErr_SetString(PyExc_ValueError, "aircraft spec pack");
        return false;
    }
    a->present = true;
    a->has_duration = du != Py_None;
    if (a->has_duration && !a_f64(du, &a->duration)) return false;
    return a_f64(r, &a->radius) && a_f64(s, &a->speed) && a_bool(rt, &a->rotates) && a_i64(im, &a->init_mode) &&
           a_i64(dp, &a->default_path) && a_bool(te, &a->terminate_at_end) && a_i64(md, &a->modes);
}

// [package 6+] the node pack's "launch" dict (static._c_launch_aircraft); absent for every other node
bool air_node_from(PyObject* d, TaskNode* n) {
    PyObject* l = PyDict_GetItemString(d, "launch");  // borrowed
    if (!l || l == Py_None) return true;
    auto L = std::make_shared<AirLaunch>();
    i64 spec;
    if (!dk_i64(l, "spec", &spec) || !dk_i64(l, "max_aircraft", &L->max_aircraft) ||
        !dk_bool(l, "use_target_path", &L->use_target_path) || !dk_i64(l, "path_index", &L->path_index))
        return false;
    L->spec = (int)spec;
    PyObject* po = getk(l, "path_origin");
    PyObject* pt = getk(l, "path");
    if (!po || !pt) return false;
    if (po != Py_None) {
        if (!a_pair(po, &L->origin_x, &L->origin_y)) return false;
        L->has_origin = true;
    }
    if (pt != Py_None) {
        Seq ps(pt);
        if (!ps.ok()) return false;
        L->has_path = true;
        for (Py_ssize_t i = 0; i < ps.size(); i++) {
            Seq e(ps[i]);
            std::array<double, 4> q;
            if (!e.ok() || e.size() != 4) {
                if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "launch path entry");
                return false;
            }
            for (int k = 0; k < 4; k++)
                if (!as_f64(e[k], &q[(size_t)k])) return false;
            L->path.push_back(q);
        }
    }
    n->launch = L;
    return true;
}

static PyObject* pts_tuple(const std::vector<double>& xs, const std::vector<double>& ys) {
    PyObject* out = PyTuple_New((Py_ssize_t)xs.size());
    if (!out) return nullptr;
    for (size_t i = 0; i < xs.size(); i++) {
        PyObject* p = Py_BuildValue("(dd)", xs[i], ys[i]);
        if (!p) { Py_DECREF(out); return nullptr; }
        PyTuple_SET_ITEM(out, (Py_ssize_t)i, p);
    }
    return out;
}

// [package 6+] AirState.curves: ((300 points, length), ...) | (); custom_path: None | (pts, cum)
static PyObject* curves_to(const AirSt& a) {
    size_t n = a.curves ? a.curves->size() : 0;
    PyObject* out = PyTuple_New((Py_ssize_t)n);
    if (!out) return nullptr;
    for (size_t i = 0; i < n; i++) {
        const AirCurve& cv = (*a.curves)[i];
        PyObject* pts = pts_tuple(cv.xs, cv.ys);
        PyObject* c = pts ? Py_BuildValue("(Nd)", pts, cv.length) : nullptr;
        if (!c) { Py_DECREF(out); return nullptr; }
        PyTuple_SET_ITEM(out, (Py_ssize_t)i, c);
    }
    return out;
}
static PyObject* custom_path_to(const AirSt& a) {
    if (!a.custom_path) Py_RETURN_NONE;
    const FPath& p = *a.custom_path;
    PyObject* pts = pts_tuple(p.xs, p.ys);
    if (!pts) return nullptr;
    PyObject* cum = PyTuple_New((Py_ssize_t)p.cum.size());
    if (!cum) { Py_DECREF(pts); return nullptr; }
    for (size_t i = 0; i < p.cum.size(); i++) PyTuple_SET_ITEM(cum, (Py_ssize_t)i, PyFloat_FromDouble(p.cum[i]));
    return Py_BuildValue("(NN)", pts, cum);
}
static bool pts_from(PyObject* o, std::vector<double>* xs, std::vector<double>* ys) {
    PyObject* f = PySequence_Fast(o, "points");
    if (!f) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(f);
    bool ok = true;
    for (Py_ssize_t i = 0; i < n && ok; i++) {
        double x, y;
        ok = a_pair(PySequence_Fast_GET_ITEM(f, i), &x, &y);
        if (ok) { xs->push_back(x); ys->push_back(y); }
    }
    Py_DECREF(f);
    return ok;
}
static bool curves_from(PyObject* o, AirSt& a) {
    PyObject* f = PySequence_Fast(o, "curves");
    if (!f) return false;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(f);
    auto v = std::make_shared<std::vector<AirCurve>>();
    bool ok = true;
    for (Py_ssize_t i = 0; i < n && ok; i++) {
        PyObject* c = PySequence_Fast(PySequence_Fast_GET_ITEM(f, i), "curve");
        ok = c && PySequence_Fast_GET_SIZE(c) == 2;
        AirCurve cv;
        if (ok) ok = pts_from(PySequence_Fast_GET_ITEM(c, 0), &cv.xs, &cv.ys) &&
                     a_f64(PySequence_Fast_GET_ITEM(c, 1), &cv.length);
        Py_XDECREF(c);
        if (ok) v->push_back(std::move(cv));
    }
    Py_DECREF(f);
    if (!ok) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "aircraft curves");
        return false;
    }
    if (n) a.curves = std::move(v);
    else a.curves.reset();
    return true;
}
static bool custom_path_from(PyObject* o, AirSt& a) {
    if (o == Py_None) { a.custom_path.reset(); return true; }
    PyObject* f = PySequence_Fast(o, "custom path");
    if (!f) return false;
    auto p = std::make_shared<FPath>();
    bool ok = PySequence_Fast_GET_SIZE(f) == 2 && pts_from(PySequence_Fast_GET_ITEM(f, 0), &p->xs, &p->ys);
    if (ok) {
        PyObject* cf = PySequence_Fast(PySequence_Fast_GET_ITEM(f, 1), "cum");
        ok = cf != nullptr;
        for (Py_ssize_t i = 0; ok && i < PySequence_Fast_GET_SIZE(cf); i++) {
            double v;
            ok = a_f64(PySequence_Fast_GET_ITEM(cf, i), &v);
            if (ok) p->cum.push_back(v);
        }
        Py_XDECREF(cf);
    }
    Py_DECREF(f);
    ok = ok && !p->cum.empty() && p->cum.size() == p->xs.size();
    if (!ok) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "aircraft custom path");
        return false;
    }
    a.custom_path = std::move(p);
    return true;
}

// (mode, prev_mode, path_index, on_path, dist, vel, centre, terminate_at_end, move_target, (patrol a, patrol b),
//  patrol_idx, pursuit|None, use_target_path, curve_idx, curve_target|None, join_t, join_d, has_path, elapsed, remove,
//  [package 6+] curves, custom_path|None)
bool air_from(PyObject* o, Tower& t) {
    if (o == Py_None) { t.air.present = false; return true; }
    PyObject* f = PySequence_Fast(o, "air tuple");
    if (!f) return false;
    bool ok = false;
    if (PySequence_Fast_GET_SIZE(f) == 23) {
        PyObject** s = PySequence_Fast_ITEMS(f);
        AirSt& a = t.air;
        {  // [redeploy] (carry_id, drop, carrying, waiting, wait, mask_mod | None, saved_flag)
            Seq r(s[22]);
            if (!r.ok() || r.size() != 7 || !a_i64(r[0], &a.carry_id) || !a_pair(r[1], &a.dropx, &a.dropy) ||
                !a_bool(r[2], &a.carrying) || !a_bool(r[3], &a.waiting) || !a_f64(r[4], &a.wait) ||
                !a_bool(r[6], &a.saved_flag)) {
                Py_DECREF(f);
                if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "air redeploy tuple");
                return false;
            }
            a.has_mod = r[5] != Py_None;
            if (a.has_mod && !mask_mod_from(r[5], &a.mod)) { Py_DECREF(f); return false; }
        }
        PyObject* pf = PySequence_Fast(s[9], "patrol");
        ok = pf && PySequence_Fast_GET_SIZE(pf) == 2 && a_i64(s[0], &a.mode) && a_i64(s[1], &a.prev_mode) &&
             a_i64(s[2], &a.path_index) && a_bool(s[3], &a.on_path) && a_f64(s[4], &a.dist) &&
             a_pair(s[5], &a.vel_x, &a.vel_y) && a_pair(s[6], &a.cx, &a.cy) && a_bool(s[7], &a.terminate_at_end) &&
             a_pair(s[8], &a.mtx, &a.mty) && a_pair(PySequence_Fast_GET_ITEM(pf, 0), &a.pax, &a.pay) &&
             a_pair(PySequence_Fast_GET_ITEM(pf, 1), &a.pbx, &a.pby) && a_i64(s[10], &a.patrol_idx) &&
             a_opt_i64(s[11], &a.has_pursuit, &a.pursuit) && a_bool(s[12], &a.use_target_path) &&
             a_i64(s[13], &a.curve_idx) && a_opt_i64(s[14], &a.has_curve_target, &a.curve_target) &&
             a_pair(s[15], &a.jtx, &a.jty) && a_pair(s[16], &a.jdx, &a.jdy) && a_bool(s[17], &a.has_path) &&
             a_f64(s[18], &a.elapsed) && a_bool(s[19], &a.remove) && curves_from(s[20], a) &&
             custom_path_from(s[21], a);
        Py_XDECREF(pf);
        a.present = ok;
    }
    Py_DECREF(f);
    if (!ok && !PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "air tuple");
    return ok;
}

static PyObject* opt_id(bool has, i64 v) {
    if (!has) Py_RETURN_NONE;
    return PyLong_FromLongLong(v);
}

PyObject* air_to(const Tower& t) {
    if (!t.air.present) Py_RETURN_NONE;
    const AirSt& a = t.air;
    PyObject* cv = curves_to(a);
    if (!cv) return nullptr;
    PyObject* cp = custom_path_to(a);
    if (!cp) { Py_DECREF(cv); return nullptr; }
    PyObject* mo = a.has_mod ? mask_mod_to(a.mod) : (Py_INCREF(Py_None), Py_None);
    PyObject* rd = Py_BuildValue("(L(dd)OOdNO)", a.carry_id, a.dropx, a.dropy, a.carrying ? Py_True : Py_False,
                                 a.waiting ? Py_True : Py_False, a.wait, mo, a.saved_flag ? Py_True : Py_False);
    return Py_BuildValue("(LLLOd(dd)(dd)O(dd)((dd)(dd))LNOLN(dd)(dd)OdONNN)", a.mode, a.prev_mode, a.path_index,
                         a.on_path ? Py_True : Py_False, a.dist, a.vel_x, a.vel_y, a.cx, a.cy,
                         a.terminate_at_end ? Py_True : Py_False, a.mtx, a.mty, a.pax, a.pay, a.pbx, a.pby,
                         a.patrol_idx, opt_id(a.has_pursuit, a.pursuit), a.use_target_path ? Py_True : Py_False,
                         a.curve_idx, opt_id(a.has_curve_target, a.curve_target), a.jtx, a.jty, a.jdx, a.jdy,
                         a.has_path ? Py_True : Py_False, a.elapsed, a.remove ? Py_True : Py_False, cv, cp, rd);
}

// [redeploy] data.mask modifier tuples
bool mask_mod_from(PyObject* o, MaskMod* m) {
    Seq t(o);
    if (!t.ok() || t.size() < 5) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "mask modifier");
        return false;
    }
    const char* k = PyUnicode_Check(t[0]) ? PyUnicode_AsUTF8(t[0]) : nullptr;
    m->circle = k && std::string(k) == "circle";
    if ((m->circle && t.size() != 5) || (!m->circle && t.size() != 6)) {
        PyErr_SetString(PyExc_ValueError, "mask modifier");
        return false;
    }
    if (!a_f64(t[1], &m->cx) || !a_f64(t[2], &m->cy) || !a_f64(t[3], &m->a)) return false;
    if (!m->circle && !a_f64(t[4], &m->b)) return false;
    return a_i64(t[t.size() - 1], &m->flags);
}

PyObject* mask_mod_to(const MaskMod& m) {
    if (m.circle) return Py_BuildValue("(sdddL)", "circle", m.cx, m.cy, m.a, m.flags);
    return Py_BuildValue("(sddddL)", "area", m.cx, m.cy, m.a, m.b, m.flags);
}

}  // namespace fs
