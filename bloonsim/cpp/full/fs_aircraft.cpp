// Wave 2, package 6: aircraft (docs/simulator/cpp_resync_b.md B-25, B-40 aircraft branch, B-68, B-160..B-165).
//
// Statement by statement port of bloonsim/engine/aircraft.py (flight: FollowPath on / off the unit paths, FollowPlayer
// / LockInPlace towards the movement target, Patrol, Pursuit through the strength-grid scan, avoidance, the
// UpdateRotationToTarget turn, map clamping), engine/subtowers.py _process_flying / process_aircraft (the AIRCRAFT
// phase) and match/match.py apply_cursor. Python floats = doubles here, f32() where the reference rounds, libm on
// doubles. The weapon-side aircraft branches (rotation, ForwardFiring, launch position from rotation_deg) are in
// fs_weapons.cpp. State: fs_aircraft.h (Tower::air, TowerSpec::air, Player cursor).
//
// Not native (refused by bloonsim/fast/bridge.py): launched aircraft (LaunchAircraft: carriers, Phoenix, Supply Drop;
// curve flight, custom paths), RedeployTower mode, Duration / TerminateAtEndOfPath removals.
#include "fs_decl.h"

namespace fs {

namespace KAIR {
int air, rotates_to_target, AircraftSpeed;
}

void init_keys_air() {
    KAIR::air = intern("air");
    KAIR::rotates_to_target = intern("rotates_to_target");
    KAIR::AircraftSpeed = intern("AircraftSpeed");
}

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
struct FPath {
    std::vector<double> xs, ys, cum;
    double length() const { return cum.back(); }
};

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
        double t = ll == 0.0 ? 0.0 : f32(f32(f32(f32(px - ax) * dx) + f32(f32(py - ay) * dy)) / ll);
        t = py_min(py_max(t, 0.0), 1.0);
        double cx = f32(ax + f32(dx * t)), cy = f32(ay + f32(dy * t));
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

static const FPath* path_of(const AirSt& st) {
    const auto& ps = unit_paths();
    return st.path_index >= 0 && st.path_index < (i64)ps.size() ? &ps[(size_t)st.path_index] : nullptr;
}

// ---- targets ----

// aircraft._live_row (the first-child follow reads a scratch map nothing writes: plain liveness)
static i64 live_row(const Side& side, bool has, i64 bid) {
    if (!has) return -1;
    const Bloons& b = side.bloons;
    i64 r = b.row_of(bid);
    if (r < 0 || !b.alive[r] || b.popped[r]) return -1;
    return r;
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

// aircraft._follow_path (curve flight: refused by the support check)
static void follow_path(Side& side, Tower& a, AirSt& st, const TowerSpec& ts) {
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
        follow_path(side, a, st, ts);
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
        // refused by the support check (ctx.report_unimplemented("aircraft:RedeployTower") in Python)
        avoid_other_aircraft(side, a);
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
        Scratch<i64> slots_s;  // [C4a]
        runnable_slots_into(a, ts, *slots_s);
        for (i64 slot : *slots_s) {
            if (slot < 0 || slot >= (i64)a.weapons.size()) continue;
            WeaponSt& ws = a.weapons[(size_t)slot];
            const WeaponSpec* w = ts.weapon(slot);
            if (ws.present && w) process_weapon(c, side, a, ws, *w);
            if (!side.tower(id)) return;
        }
        a.air.elapsed = f32(a.air.elapsed + DT);  // Duration > 0: refused by the support check
    }
    update_motion(c, side, a, ts);
    if (a.air.remove) remove_tower(c, side, a.id);  // TerminateAtEndOfPath (refused by the support check)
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
        if (a.kind == PA_SELL) {
            if (spec_has_status(*s.data->specs[(size_t)ch->spec]) || status_refs_tower(side, cid)) return false;
            for (auto& k : side.tasks)
                if (k.alive && k.kind == TK_PROJECTILE && k.p.owner_tower == cid &&
                    spec_has_status(*s.data->specs[(size_t)k.p.spec]))
                    return false;
        }
    }
    return true;
}

// engine.towers.remove_tower: the children are removed (recursively) right after the tower leaves the vector, then
// the tower is unlinked from its parent (fs_actions.cpp remove_tower hook)
void air_remove_children(Ctx& c, Side& side, const Tower& t) {
    for (i64 cid : t.children)
        if (side.tower(cid)) remove_tower(c, side, cid);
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
        if (ch->kind != K2::k_aircraft || nw.air.child_spec < 0) continue;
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
    bool known = cmd == "flight_mode" || cmd == "move_target" || cmd == "patrol" || cmd == "flight_path";
    if (!plane || !plane->air.present || !known) return false;
    AirSt& st = plane->air;
    const TowerSpec& ts = spec_of(c.s, *plane);
    PyObject* act = PyObject_GetAttrString(a.obj, "action");
    PyObject* args0 = act ? PyObject_GetAttrString(act, "args") : nullptr;
    Py_XDECREF(act);
    PyObject* args = args0 ? PySequence_Tuple(args0) : nullptr;
    Py_XDECREF(args0);
    if (!args) { PyErr_Clear(); args = PyTuple_New(0); }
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
                if (mode != AM_PURSUIT) st.has_pursuit = false;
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
    } else {  // flight_path (custom paths / curve flight are refused by the support check)
        i64 delta;
        if (st.mode != AM_FOLLOW_PATH || st.use_target_path) {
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
    if (!r || !s || !rt || !im || !dp || !te || !md) {
        PyErr_SetString(PyExc_ValueError, "aircraft spec pack");
        return false;
    }
    a->present = true;
    return a_f64(r, &a->radius) && a_f64(s, &a->speed) && a_bool(rt, &a->rotates) && a_i64(im, &a->init_mode) &&
           a_i64(dp, &a->default_path) && a_bool(te, &a->terminate_at_end) && a_i64(md, &a->modes);
}

// (mode, prev_mode, path_index, on_path, dist, vel, centre, terminate_at_end, move_target, (patrol a, patrol b),
//  patrol_idx, pursuit|None, use_target_path, curve_idx, curve_target|None, join_t, join_d, has_path, elapsed, remove)
bool air_from(PyObject* o, Tower& t) {
    if (o == Py_None) { t.air.present = false; return true; }
    PyObject* f = PySequence_Fast(o, "air tuple");
    if (!f) return false;
    bool ok = false;
    if (PySequence_Fast_GET_SIZE(f) == 20) {
        PyObject** s = PySequence_Fast_ITEMS(f);
        AirSt& a = t.air;
        PyObject* pf = PySequence_Fast(s[9], "patrol");
        ok = pf && PySequence_Fast_GET_SIZE(pf) == 2 && a_i64(s[0], &a.mode) && a_i64(s[1], &a.prev_mode) &&
             a_i64(s[2], &a.path_index) && a_bool(s[3], &a.on_path) && a_f64(s[4], &a.dist) &&
             a_pair(s[5], &a.vel_x, &a.vel_y) && a_pair(s[6], &a.cx, &a.cy) && a_bool(s[7], &a.terminate_at_end) &&
             a_pair(s[8], &a.mtx, &a.mty) && a_pair(PySequence_Fast_GET_ITEM(pf, 0), &a.pax, &a.pay) &&
             a_pair(PySequence_Fast_GET_ITEM(pf, 1), &a.pbx, &a.pby) && a_i64(s[10], &a.patrol_idx) &&
             a_opt_i64(s[11], &a.has_pursuit, &a.pursuit) && a_bool(s[12], &a.use_target_path) &&
             a_i64(s[13], &a.curve_idx) && a_opt_i64(s[14], &a.has_curve_target, &a.curve_target) &&
             a_pair(s[15], &a.jtx, &a.jty) && a_pair(s[16], &a.jdx, &a.jdy) && a_bool(s[17], &a.has_path) &&
             a_f64(s[18], &a.elapsed) && a_bool(s[19], &a.remove);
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
    return Py_BuildValue("(LLLOd(dd)(dd)O(dd)((dd)(dd))LNOLN(dd)(dd)OdO)", a.mode, a.prev_mode, a.path_index,
                         a.on_path ? Py_True : Py_False, a.dist, a.vel_x, a.vel_y, a.cx, a.cy,
                         a.terminate_at_end ? Py_True : Py_False, a.mtx, a.mty, a.pax, a.pay, a.pbx, a.pby,
                         a.patrol_idx, opt_id(a.has_pursuit, a.pursuit), a.use_target_path ? Py_True : Py_False,
                         a.curve_idx, opt_id(a.has_curve_target, a.curve_target), a.jtx, a.jty, a.jdx, a.jdy,
                         a.has_path ? Py_True : Py_False, a.elapsed, a.remove ? Py_True : Py_False);
}

}  // namespace fs
