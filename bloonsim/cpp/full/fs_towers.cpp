// Stage 2: towers, the weapon state machine, targeting and the grid, projectiles, task handlers, damage.
//
// Ports of engine.towers, engine.weapons, engine.targeting, engine.projectiles, engine.tasks (core handlers) and
// engine.damage, statement by statement. Python scalar code runs in double with f32() where the reference rounds;
// numpy float32 array code runs in float. Only what the support check (bloonsim/fast/bridge.py) accepts is
// reachable: kind "tower", no modifiers, Forward / no movement, Damage / MultiFire / AreaOfEffect / Projectile.
#include "fs.h"

namespace fs {

namespace K2 {
int radius, collision, on_hit, on_term, dmg_type, dmg_types, only_target, ignore_status, filter, underground_ok,
    lifetime, terminate_on_zero, remove_on_round_end, grows_on_round_end, term_tasks_only_at_zero,
    terminate_on_tower_removed, only_past_cutoff, weapon_slot, mv, cutoff, hid, payload_fired;
int has_aura, seq_groups, seq_pos, rotation_deg, can_rotate, facing, spotter, rounds_since_shot, can_target_camo;
int damage_by_tower, pops_by_tower;
int tower_rng_without_tower, tower_rng_detail;
int First, Last, Close, AnyInRange, Strong, Any, ManualActive, ManualPassive, Arc, None_, Submerged;
int k_tower, k_subtower, k_aircraft, k_power, Forward;
int Ice, Piercing;
}  // namespace K2

void init_keys2() {
    using namespace K2;
#define I(v, s) v = intern(s);
    I(radius, "radius") I(collision, "collision") I(on_hit, "on_hit") I(on_term, "on_term") I(dmg_type, "dmg_type")
    I(dmg_types, "dmg_types") I(only_target, "only_target") I(ignore_status, "ignore_status") I(filter, "filter")
    I(underground_ok, "underground_ok") I(lifetime, "lifetime") I(terminate_on_zero, "terminate_on_zero")
    I(remove_on_round_end, "remove_on_round_end") I(grows_on_round_end, "grows_on_round_end")
    I(term_tasks_only_at_zero, "term_tasks_only_at_zero") I(terminate_on_tower_removed, "terminate_on_tower_removed")
    I(only_past_cutoff, "only_past_cutoff") I(weapon_slot, "weapon_slot") I(mv, "mv") I(cutoff, "cutoff")
    I(hid, "hid") I(payload_fired, "payload_fired")
    I(has_aura, "has_aura") I(seq_groups, "seq_groups") I(seq_pos, "seq_pos") I(rotation_deg, "rotation_deg")
    I(can_rotate, "can_rotate") I(facing, "facing") I(spotter, "spotter") I(rounds_since_shot, "rounds_since_shot")
    I(can_target_camo, "can_target_camo")
    I(damage_by_tower, "damage_by_tower") I(pops_by_tower, "pops_by_tower")
    I(tower_rng_without_tower, "tower_rng_without_tower")
    I(tower_rng_detail, "random draw requested by a task without a tower")
    I(First, "First") I(Last, "Last") I(Close, "Close") I(AnyInRange, "AnyInRange") I(Strong, "Strong") I(Any, "Any")
    I(ManualActive, "ManualActive") I(ManualPassive, "ManualPassive") I(Arc, "Arc") I(None_, "None")
    I(Submerged, "Submerged")
    I(k_tower, "tower") I(k_subtower, "subtower") I(k_aircraft, "aircraft") I(k_power, "power") I(Forward, "Forward")
    I(Ice, "Ice") I(Piercing, "Piercing")
#undef I
}

static const double PI_D = 3.141592653589793;
static const double DEG_TO_RAD = PI_D / 180.0;  // CPython math.radians: x * (pi / 180)
static const double RAD_TO_DEG = 180.0 / PI_D;  // math.degrees
static const float CELL_W = 21.0f, CELL_H = 24.0f;  // constants.GRID_CELL_PX (512x384 layout)
static const i64 GRID_COLS = 24, GRID_ROWS = 16;
static const double SIDE_W = 240.0, SIDE_H = 320.0;
static const i64 BF_INACTIVE = 0x2;  // BF_LOCKED, HIT_MEMORY_RING: fs_bloons.cpp

// ------------------------------------------------------------------------------------------------------------
// small helpers
// ------------------------------------------------------------------------------------------------------------

static inline double heading_to(double x0, double y0, double x1, double y1) {
    return std::atan2(x1 - x0, -(y1 - y0));
}
static inline i64 clip_i(i64 v, i64 lo, i64 hi) { return v < lo ? lo : (v > hi ? hi : v); }
static inline i64 f2i(float f) {
    volatile float g = f;
    return (i64)g;
}
static inline bool contains(const std::vector<int>& v, int x) { return std::find(v.begin(), v.end(), x) != v.end(); }

const TowerSpec& spec_of(const State& s, const Tower& t) { return *s.data->specs[t.spec]; }

static u64 status_bits_of(const Bloons& b, i64 row) {
    if (!b.statuses.any || !b.statuses.has(row)) return 0;
    u64 bits = 0;
    for (auto& st : b.statuses.v[row]) bits |= st.bit;
    return bits;
}
static bool untouchable(const Bloons& b, i64 row) {
    return b.engine_flags.any && b.engine_flags.has(row) && (b.engine_flags.v[row] & (BF_LOCKED | BF_INACTIVE));
}

// engine.targeting.filter_accepts (Camo / Regen columns mirror the status names)
static bool filter_accepts(const Bloons& b, i64 row, const Filter& f) {
    if (!f.active) return true;
    i64 t = b.type_idx[row];
    auto type_in = [&](const std::vector<u8>& m) { return t >= 0 && t < (i64)m.size() && m[t]; };
    if (f.has_inc_type && !type_in(f.inc_type)) return false;
    u64 bits = (f.has_inc_st || f.has_exc_st) ? status_bits_of(b, row) : 0;
    if (f.has_inc_st) {
        bool any = (f.inc_camo && b.camo[row]) || (f.inc_regen && b.regrow[row]) || (bits & f.inc_bits);
        if (!any) return false;
    }
    if (f.has_exc_type && type_in(f.exc_type)) return false;
    if (f.has_exc_st) {
        bool any = (f.exc_camo && b.camo[row]) || (f.exc_regen && b.regrow[row]) || (bits & f.exc_bits);
        if (any) return false;
    }
    return true;
}

// any(bloon_has_status(side, row, s) for s in names), the names compiled as an Include-StatusEffect test
static bool filter_accepts_status_any(const Bloons& b, i64 row, const Filter& f) {
    if (f.inc_camo && b.camo[row]) return true;
    if (f.inc_regen && b.regrow[row]) return true;
    return (status_bits_of(b, row) & f.inc_bits) != 0;
}

// ------------------------------------------------------------------------------------------------------------
// grid (engine.targeting.build_grid / get_grid)
// ------------------------------------------------------------------------------------------------------------

// field origin (constants.FIELD_ORIGIN, carried by the side's routes): grid cells are taken on world coordinates
static inline void field_origin(const Side& side, float* ox, float* oy) {
    *ox = 0.0f;
    *oy = 0.0f;
    if (side.ms && !side.ms->routes.empty()) {
        *ox = side.ms->routes[0].ox;
        *oy = side.ms->routes[0].oy;
    }
}

static void build_grid(const Data& d, Side& side) {
    Bloons& b = side.bloons;
    float gox, goy;
    field_origin(side, &gox, &goy);
    Grid& g = side.grid;
    g.valid = true;
    g.n = b.n;
    g.rows.clear();
    g.keys.clear();
    i64 n = b.n;
    if (n == 0) return;
    const std::vector<float>& L = side.ms->lens;
    i64 nl = (i64)L.size();
    const i64 overflow_key = GRID_COLS * GRID_ROWS;
    const float cmin = std::min(CELL_W, CELL_H);
    std::vector<i64> keys(n), rk(n), idx(n);
    std::vector<float> d2e(n);
    for (i64 i = 0; i < n; i++) {
        const BloonType& bt = d.bloons[b.type_idx[i]];
        float wx = b.x[i] + gox, wy = b.y[i] + goy;
        float qx = wx / CELL_W;
        float qy = wy / CELL_H;
        i64 cx = clip_i(f2i(std::floor(qx)), 0, GRID_COLS - 1);
        i64 cy = clip_i(f2i(std::floor(qy)), 0, GRID_ROWS - 1);
        i64 k = cx * GRID_ROWS + cy;  // x_major
        if (bt.radius > cmin) k = overflow_key;
        keys[i] = k;
        i64 r = clip_i(b.route[i], 0, nl - 1);
        d2e[i] = L[r] - b.distance[i];
        rk[i] = -bt.rbe;
        idx[i] = i;
    }
    std::sort(idx.begin(), idx.end(), [&](i64 a, i64 c) {
        if (keys[a] != keys[c]) return keys[a] < keys[c];
        if (!eq_nan(d2e[a], d2e[c])) return lt_nan_last(d2e[a], d2e[c]);
        if (rk[a] != rk[c]) return rk[a] < rk[c];
        return a < c;
    });
    g.rows.resize(n);
    g.keys.resize(n);
    for (i64 j = 0; j < n; j++) {
        g.rows[j] = idx[j];
        g.keys[j] = keys[idx[j]];
    }
}

static Grid& get_grid(const Data& d, Side& side) {
    if (!side.grid.valid) build_grid(d, side);
    return side.grid;
}

// end of the BLOONS phase (engine.bloons._grid_hook)
void grid_hook(Ctx& c, Side& side) {
    side.grid.valid = false;
    if (!side.towers.empty() || !side.tasks.empty()) build_grid(c.d, side);
}

static float dist_to_end(const Side& side, i64 row) {
    const std::vector<float>& L = side.ms->lens;
    return L[clip_i(side.bloons.route[row], 0, (i64)L.size() - 1)] - side.bloons.distance[row];
}

// engine.targeting.rows_in_range (eligibility + range test, grid scan order); r = inf: no range test
static void rows_in_range(const Data& d, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                          std::vector<i64>* out, std::vector<float>* d2s = nullptr) {
    out->clear();
    if (d2s) d2s->clear();
    Grid& g = get_grid(d, side);
    const Bloons& b = side.bloons;
    const float fx = (float)x, fy = (float)y;
    const bool no_range = std::isinf(r);
    const float fr = (float)r;
    for (i64 i : g.rows) {
        if (!b.alive[i] || b.popped[i]) continue;
        if (!camo_ok && b.camo[i]) continue;
        if (!ug_ok && b.underground[i]) continue;
        if (untouchable(b, i)) continue;
        float dx = b.x[i] - fx;
        float dy = b.y[i] - fy;
        float dxx = dx * dx;
        float dyy = dy * dy;
        float dd = dxx + dyy;
        if (!no_range) {
            float rr = fr + d.bloons[b.type_idx[i]].hit_addon;
            float rr2 = rr * rr;
            if (!(dd <= rr2)) continue;
        }
        out->push_back(i);
        if (d2s) d2s->push_back(dd);
    }
}

static bool is_global_mode(int m) { return m == K2::Any || m == K2::ManualActive || m == K2::ManualPassive; }
static bool is_no_target_mode(int m) { return m == K2::None_ || m == K2::Submerged; }

// engine.targeting.find_target over eligible rows (bloon id, or -1 for None)
static i64 find_target(Ctx& c, Side& side, const std::vector<i64>& rows, int mode, double ox, double oy,
                       double facing, double arc) {
    if (rows.empty() || is_no_target_mode(mode)) return -1;
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    if (mode == K2::First || mode == K2::Last || is_global_mode(mode) || mode == K2::Strong) {
        size_t best = 0;
        std::vector<float> d2e(rows.size());
        std::vector<i64> rb(rows.size());
        for (size_t k = 0; k < rows.size(); k++) {
            d2e[k] = dist_to_end(side, rows[k]);
            rb[k] = d.bloons[b.type_idx[rows[k]]].rbe;
        }
        auto better = [&](size_t k, size_t q) -> bool {
            if (mode == K2::Last) {  // lexsort((idx, rbe, -d2e))
                float a = -d2e[k], cc = -d2e[q];
                if (!eq_nan(a, cc)) return lt_nan_last(a, cc);
                return rb[k] < rb[q];
            }
            if (mode == K2::Strong) {  // lexsort((idx, d2e, -rbe))
                if (rb[k] != rb[q]) return rb[k] > rb[q];
                if (!eq_nan(d2e[k], d2e[q])) return lt_nan_last(d2e[k], d2e[q]);
                return false;
            }
            // First / global: lexsort((idx, -rbe, d2e))
            if (!eq_nan(d2e[k], d2e[q])) return lt_nan_last(d2e[k], d2e[q]);
            return rb[k] > rb[q];
        };
        for (size_t k = 1; k < rows.size(); k++)
            if (better(k, best)) best = k;
        return b.id[rows[best]];
    }
    if (mode == K2::Close || mode == K2::AnyInRange) {
        const float fx = (float)ox, fy = (float)oy;
        size_t best = 0;
        float m = 0;
        std::vector<float> d2(rows.size());
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            float dx = b.x[i] - fx, dy = b.y[i] - fy;
            float dxx = dx * dx, dyy = dy * dy;
            d2[k] = dxx + dyy;
        }
        m = d2[0];
        for (float v : d2) m = np_min(m, v);
        for (size_t k = 0; k < d2.size(); k++)
            if (d2[k] == m) best = k;
        return b.id[rows[best]];
    }
    if (mode == K2::Arc) {
        // hs = arctan2(x - ox, -(y - oy)) (float64); off = |((hs - facing + pi) % 2pi) - pi|; ok = off < arc / 2
        bool any = false;
        size_t best = 0;
        double bo = 0;
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            double hs = std::atan2((double)b.x[i] - ox, -((double)b.y[i] - oy));
            double off = std::fabs(py_mod(hs - facing + PI_D, 2 * PI_D) - PI_D);
            if (!(off < arc / 2.0)) continue;
            if (!any || off < bo) { any = true; best = k; bo = off; }
        }
        if (!any) return -1;
        return b.id[rows[best]];
    }
    // unknown mode
    c.report(K::unimplemented, intern("target_mode:" + str_of(mode)));
    return -1;
}

// [fix-weapons2] engine.targeting.grid_window / scan_distance_grid: CBloonManager::GetFirstBloon(pos, r)
// @0x10010781c, GetFirstBloon() @0x10010837a (glob), GetLastBloon(pos, r) @0x100107be2. Cell lists in rebuild order,
// live BloonCompare_DistanceThenStrength @0x100109397 before the eligibility tests. Returns a bloon id or -1.
static i64 scan_distance_grid(Ctx& c, Side& side, const std::vector<i64>& elig, bool last, bool glob, double x,
                              double y, double r) {
    Grid& g = get_grid(c.d, side);
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    i64 n = g.n;
    std::vector<u8> ok((size_t)n, 0);
    for (i64 i : elig) ok[(size_t)i] = 1;
    std::vector<float> dd((size_t)n);
    std::vector<i64> rb((size_t)n);
    for (i64 i = 0; i < n; i++) {
        dd[(size_t)i] = dist_to_end(side, i);
        rb[(size_t)i] = d.bloons[b.type_idx[i]].rbe;
    }
    auto beats = [&](i64 a, i64 q) -> bool {
        float da = dd[(size_t)a], dq = dd[(size_t)q];
        if (da == dq) return rb[(size_t)a] > rb[(size_t)q];
        return dq > da;
    };
    i64 wx0 = 0, wx1 = 0, wy0 = 0, wy1 = 0;
    if (!glob) {
        float gox, goy;
        field_origin(side, &gox, &goy);
        float fx = (float)x + gox, fy = (float)y + goy, fr = (float)r;
        auto edge = [&](float p, float sign, float cell, i64 hi) -> i64 {
            float q = (p + sign * fr) / cell;
            float v = std::floor(q) + sign;
            if (v != v) return 0;
            double dv = std::min(std::max((double)v, 0.0), (double)hi);
            return (i64)dv;
        };
        wx0 = edge(fx, -1.0f, CELL_W, GRID_COLS - 1);
        wx1 = edge(fx, 1.0f, CELL_W, GRID_COLS - 1);
        wy0 = edge(fy, -1.0f, CELL_H, GRID_ROWS - 1);
        wy1 = edge(fy, 1.0f, CELL_H, GRID_ROWS - 1);
    }
    const i64 ovk = GRID_COLS * GRID_ROWS;
    size_t ng = g.rows.size();
    size_t ncell = (size_t)(std::lower_bound(g.keys.begin(), g.keys.end(), ovk) - g.keys.begin());
    i64 best = -1;
    size_t lo = 0;
    while (lo < ncell) {
        size_t hi = lo;
        while (hi < ncell && g.keys[hi] == g.keys[lo]) hi++;
        i64 k = g.keys[lo];
        i64 cx = k / GRID_ROWS, cy = k % GRID_ROWS;  // x_major
        if (glob || (cx >= wx0 && cx <= wx1 && cy >= wy0 && cy <= wy1)) {
            for (size_t s = 0; s < hi - lo; s++) {
                i64 j = g.rows[last ? hi - 1 - s : lo + s];
                if (!b.alive[j]) continue;
                if (best >= 0 && beats(j, best) == last) {
                    if (glob) continue;
                    break;
                }
                if (ok[(size_t)j]) { best = j; break; }
            }
        }
        lo = hi;
    }
    for (size_t s = 0; s < ng - ncell; s++) {
        i64 j = g.rows[last ? ng - 1 - s : ncell + s];
        if (!b.alive[j]) continue;
        if (best >= 0 && beats(j, best) == last) continue;
        if (ok[(size_t)j]) return b.id[j];
    }
    return best < 0 ? -1 : b.id[best];
}

// engine.targeting.select_target (rows_in_range + apply_filter + find_target)
static i64 select_target(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                         const Filter& flt, int mode, double ox, double oy, double facing, double arc) {
    std::vector<i64> rows;
    rows_in_range(c.d, side, x, y, r, camo_ok, ug_ok, &rows);
    const Bloons& b = side.bloons;
    if (!side.target_exclude_types.empty() || flt.active) {
        std::vector<i64> keep;
        keep.reserve(rows.size());
        for (i64 i : rows) {
            if (!side.target_exclude_types.empty() &&
                contains(side.target_exclude_types, (int)b.type_idx[i]))
                continue;
            if (flt.active && !filter_accepts(b, i, flt)) continue;
            keep.push_back(i);
        }
        rows.swap(keep);
    }
    if ((mode == K2::First || mode == K2::Last || is_global_mode(mode)) && ox == x && oy == y) {
        if (rows.empty()) return -1;
        bool glob = is_global_mode(mode) || (mode == K2::First && std::isinf(r));
        return scan_distance_grid(c, side, rows, mode == K2::Last, glob, x, y, r);
    }
    return find_target(c, side, rows, mode, ox, oy, facing, arc);
}

// ------------------------------------------------------------------------------------------------------------
// damage (engine.damage)
// ------------------------------------------------------------------------------------------------------------

struct HitResult {
    bool damaged = false, marked = false, bounce = false;
};

static bool is_frozen(const Data& d, const Bloons& b, i64 row) {
    auto it = d.status_bits.find(K2::Ice);
    if (it == d.status_bits.end()) return false;
    return (status_bits_of(b, row) & it->second) != 0;
}
static i64 immunity_mask(const Data& d, const Bloons& b, i64 row) {
    i64 m = d.bloons[b.type_idx[row]].immunity;
    if (is_frozen(d, b, row)) m |= d.damage_flag(K2::Piercing);  // FREEZE_EXTRA_IMMUNITY
    return m;
}
static bool task_can_damage_bloon(const Data& d, const Bloons& b, i64 row, int dtype) {
    i64 flag = d.damage_flag(dtype);
    if (flag == 0 || flag == d.juggernaut_flag) return true;
    bool lead = d.bloons[b.type_idx[row]].is_lead;
    if (!(lead || is_frozen(d, b, row))) return true;
    return !(flag & immunity_mask(d, b, row));
}

static inline u64 stamp_next() { return stamp(); }  // fs_bloons.cpp (dict insertion stamps)

static HitResult apply_damage(Ctx& c, Side& side, i64 row, i64 amount, int dtype, bool can_pop_all, bool has_src,
                              i64 src) {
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
// task context (engine.tasks.TaskContext)
// ------------------------------------------------------------------------------------------------------------

struct TCtx {
    Side* side = nullptr;
    i64 owner_player = 0;
    bool has_tower = false;
    i64 tower_id = 0;
    bool has_slot = false;
    i64 weapon_slot = 0;
    double ox = 0, oy = 0;
    bool has_target = false;
    i64 target_bloon = 0;
    bool has_tp = false;
    double tpx = 0, tpy = 0;
    bool has_row = false;
    i64 hit_row = 0;
    int spec = -1;  // task reference (weapon of spec `spec`, slot ref_slot)
    i64 ref_slot = 0;
    std::vector<int> path;
    bool has_heading = false;
    double heading = 0;
    bool can_hit_camo = false;
    // extra
    bool ug_ok = false;
    bool has_mark = false;
    i64 mark_id = 0;
    bool has_mark_moab = false;
    i64 mark_moab = 0;
};

static void run_task(Ctx& c, const TaskNode& node, TCtx& t);

static Tower* tctx_tower(TCtx& t) { return t.has_tower ? t.side->tower(t.tower_id) : nullptr; }

// engine.projectiles.tower_rng_next: one MINSTD step of the firing tower's RNG; false when there is no tower
static bool tower_rng_next(Ctx& c, TCtx& t, i64* out) {
    Tower* tw = tctx_tower(t);
    if (!tw) {
        c.report(K::unknown, K2::tower_rng_without_tower, K2::tower_rng_detail);
        return false;
    }
    tw->rng_state = minstd_next(tw->rng_state);
    *out = tw->rng_state;
    return true;
}

static void add_live_task(Ctx& c, Side& side, Task&& task) {
    if (c.in_tasks) side.pending_tasks.push_back(std::move(task));
    else side.tasks.push_back(std::move(task));
}

// ------------------------------------------------------------------------------------------------------------
// projectiles (engine.projectiles)
// ------------------------------------------------------------------------------------------------------------

static void ring_add(Bloons& b, i64 row, i64 hid) {
    if (!b.hit_ring.has(row)) {
        b.hit_ring.st[row] = stamp_next();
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

static void move_forward(Ctx& c, Side& side, Projectile& p, Task& task) {
    const TaskNode& n = *p.node;
    double spd = f32(p.speed);  // snap_value_p: identity without a modifier snapshot
    if (spd != 0.0) {
        double dx = f32(std::sin(p.heading)), dy = f32(-std::cos(p.heading));
        double sx = f32(f32(spd * dx) * DT), sy = f32(f32(spd * dy) * DT);
        // [tv2-dart] engine.projectiles._step_world: the game steps the WORLD position (side-local + field
        // origin) on the world float32 grid; the exact world position is shadowed in wx/wy
        float gox, goy;
        field_origin(side, &gox, &goy);
        if (gox == 0.0f && goy == 0.0f) {
            p.x = f32(p.x + sx);
            p.y = f32(p.y + sy);
        } else {
            const double ox = gox, oy = goy;
            if (!p.has_w || f32(p.wx - ox) != p.x || f32(p.wy - oy) != p.y) {
                p.wx = f32(p.x + ox);
                p.wy = f32(p.y + oy);
            }
            p.wx = f32(p.wx + sx);
            p.wy = f32(p.wy + sy);
            p.has_w = true;
            p.x = f32(p.wx - ox);
            p.y = f32(p.wy - oy);
        }
        if (n.keep_on_screen) keep_on_screen(p);
        p.travelled = f32(p.travelled + f32(std::sqrt(f32(f32(sx * sx) + f32(sy * sy)))));
    }
    cutoff_check(c, side, p, task);
    if (!task.alive) return;
    if (n.has_speed_decay) p.speed = f32(p.speed * f32(n.speed_decay));
}

void process_projectile(Ctx& c, Side& side, Task& task) {
    Projectile& p = task.p;
    Bloons& b = side.bloons;
    if (p.has_target) {
        i64 r = b.row_of(p.target_bloon);
        if (r < 0 || !b.alive[r] || b.popped[r]) p.has_target = false;
    }
    collide(c, side, p, task);
    if (!task.alive) return;
    p.prev_x = p.x;
    p.prev_y = p.y;
    if (p.node->move == MV_FORWARD) move_forward(c, side, p, task);
    if (!task.alive) return;
    p.elapsed = f32(p.elapsed + DT);
    if (p.node->has_lifetime && p.elapsed > p.node->lifetime) terminate(c, side, p, task);
}

// engine.projectiles.on_round_ended (CProjectile::HandleEvent(CRoundEndedEvent))
static void on_round_ended(Ctx& c, Side& side, Task& task) {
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

// engine.projectiles.spawn_projectile (Projectile task, Forward / no movement)
static void spawn_projectile(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    double x = f32(t.ox), y = f32(t.oy);
    bool has_h = t.has_heading;
    double heading = t.heading;
    if (!has_h && t.has_tp) { heading = heading_to(x, y, t.tpx, t.tpy); has_h = true; }
    if (!has_h) heading = 0.0;
    if (n.has_spread && n.spread != 0.0) {
        i64 r;
        if (tower_rng_next(c, t, &r)) {
            double s = f32(n.spread);
            double deg = f32(f32(f32((double)r) / f32(2147483648.0 / s)) + f32(-0.5 * s));
            heading = heading + deg * DEG_TO_RAD;
        }
    }
    i64 np = n.num_persists;
    if (np != -1) {
        if (!n.force_persists) np = std::max(np, (i64)1);
    }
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
    pr.push_back(KV{K2::lifetime, Val::opt_fl(n.has_lifetime, n.lifetime)});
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
        if (n.has_direction) p.heading = std::atan2(n.dir0, -n.dir1);
        if (n.has_cutoff) {
            p.has_cutoff = true;
            p.cutoff = f32(f32(n.cutoff_raw));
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

static void run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_PROJECTILE: spawn_projectile(c, node, t); return;
        case TT_DAMAGE: do_damage(c, node, t); return;
        case TT_MULTIFIRE: do_multifire(c, node, t); return;
        case TT_AOE: do_aoe(c, node, t); return;
        default: return;  // cosmetic, empty StatusEffect
    }
}

// ------------------------------------------------------------------------------------------------------------
// towers and weapons (engine.towers, engine.weapons)
// ------------------------------------------------------------------------------------------------------------

static bool round_active(const Side& side) { return side.round.active; }

static bool weapon_camo(const Tower& t, const TowerSpec& ts, const WeaponSpec& w) {
    if (w.has_self_camo) return w.self_camo;
    const Val* v = dget(t.flags, K2::can_target_camo);
    return ts.can_target_camo || (v && v->truthy());  // Mod.CanTargetCamo: identity without modifiers
}

static void rotate_to_face_target(Side& side, Tower& t, WeaponSt& ws) {
    if (!ws.has_target) return;
    const Val* cr = dget(t.flags, K2::can_rotate);
    if (cr && !cr->truthy()) return;
    if (t.targeting == K2::ManualActive) return;
    const Bloons& b = side.bloons;
    i64 r = b.row_of(ws.target);
    if (r < 0 || !b.alive[r] || b.popped[r]) return;
    double h = heading_to(t.x, t.y, (double)b.x[r], (double)b.y[r]);
    dset(t.flags, K2::rotation_deg, Val::fl(f32(py_mod(h * RAD_TO_DEG, 360.0))));
}

static bool begin_firing(Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    bool ok = ws.has_target || !w.requires_target || (w.can_fire_no_target_round && round_active(side));
    if (!ok) return false;
    if (ws.has_ammo && ws.ammo <= 0) return false;
    // [tv2-engineer] port of [tv-bucc]: CWeapon::BeginFiring @0x10036d284 has no MaxShots test; the cap is in Fire
    ws.phase = WP_WINDUP;
    ws.timer = 0.0;
    rotate_to_face_target(side, t, ws);
    return true;
}

static void enter_cooldown(WeaponSt& ws) {
    ws.phase = WP_COOLDOWN;
    ws.timer = 0.0;
}

static i64 find_weapon_target(Ctx& c, Side& side, Tower& t, const TowerSpec& ts, const WeaponSpec& w) {
    int mode = w.self_target_mode >= 0 ? w.self_target_mode
                                       : (t.targeting >= 0 && !str_of(t.targeting).empty() ? t.targeting : K2::First);
    if (is_no_target_mode(mode)) return -1;
    bool camo = weapon_camo(t, ts, w);
    bool ug = w.can_target_underground;
    double r = is_global_mode(mode) ? std::numeric_limits<double>::infinity() : w.target_range;
    const Val* fv = dget(t.flags, K2::facing);
    double facing = 0.0;
    if (fv) facing = fv->t == Val::FLT ? fv->f : (double)fv->i;
    i64 tgt = select_target(c, side, t.x, t.y, r, camo, ug, w.filter, mode, t.x, t.y, facing, w.targeting_arc);
    if (tgt < 0 && w.can_spot) {
        struct Sp { double d2; i64 id; };
        std::vector<Sp> spotters;
        for (auto& o : side.towers) {
            if (o.id == t.id || o.owner != t.owner || o.kind != K2::k_tower) continue;
            if (!spec_of(c.s, o).can_spot_for_towers) continue;
            double dx = o.x - t.x, dy = o.y - t.y;
            spotters.push_back(Sp{dx * dx + dy * dy, o.id});
        }
        std::stable_sort(spotters.begin(), spotters.end(), [](const Sp& a, const Sp& q) {
            if (a.d2 != q.d2) return a.d2 < q.d2;
            return a.id < q.id;
        });
        for (auto& sp : spotters) {
            Tower* o = side.tower(sp.id);
            const TowerSpec& os = spec_of(c.s, *o);
            const WeaponSpec* w0 = nullptr;
            for (auto& wp : os.weapons)
                if (wp) { w0 = wp.get(); break; }
            if (!w0) continue;
            tgt = select_target(c, side, o->x, o->y, w0->target_range, camo, ug, w.filter, mode, o->x, o->y, facing,
                                w.targeting_arc);
            if (tgt >= 0) {
                dset(t.flags, K2::spotter, Val::in(o->id));
                break;
            }
        }
    }
    return tgt;
}

static void advance_sequence(Tower& t, i64 slot) {
    Val* groups = dget_mut(t.flags, K2::seq_groups);
    if (!groups || !groups->truthy()) return;
    Val* pos = dget_mut(t.flags, K2::seq_pos);
    if (!pos) {
        std::vector<Val> z(groups->l.size(), Val::in(0));
        t.flags.push_back(KV{K2::seq_pos, Val::list(std::move(z))});
        pos = &t.flags.back().v;
        groups = dget_mut(t.flags, K2::seq_groups);
    }
    for (size_t g = 0; g < groups->l.size(); g++) {
        const auto& grp = groups->l[g].l;
        if (grp.empty()) continue;
        i64 n = (i64)grp.size();
        i64 p = pos->l[g].i;
        i64 m = ((p % n) + n) % n;
        if (grp[m].i == slot) pos->l[g] = Val::in((((p + 1) % n) + n) % n);
    }
}

static std::vector<i64> runnable_slots(Tower& t, const TowerSpec& ts) {
    std::vector<i64> slots;
    for (auto& ws : t.weapons)
        if (ws.present) slots.push_back(ws.slot);
    if (!ts.fires_in_sequence) {
        dpop(t.flags, K2::seq_groups);
        return slots;
    }
    std::vector<Val> groups;
    for (auto& g : ts.firing_sequence) groups.push_back(Val::int_tuple(g));
    Val gv = Val::list(groups);
    const Val* cur = dget(t.flags, K2::seq_groups);
    if (!cur || !val_eq(*cur, gv)) {
        dset(t.flags, K2::seq_groups, gv);
        std::vector<Val> z(groups.size(), Val::in(0));
        dset(t.flags, K2::seq_pos, Val::list(std::move(z)));
    }
    const Val* pos = dget(t.flags, K2::seq_pos);
    std::vector<i64> current, listed;
    for (size_t g = 0; g < ts.firing_sequence.size(); g++) {
        const auto& grp = ts.firing_sequence[g];
        for (i64 s : grp) listed.push_back(s);
        if (grp.empty()) continue;
        i64 n = (i64)grp.size();
        i64 p = pos->l[g].i;
        i64 s = grp[(size_t)(((p % n) + n) % n)];
        if (std::find(current.begin(), current.end(), s) == current.end()) current.push_back(s);
    }
    std::vector<i64> out;
    for (i64 s : slots) {
        if (std::find(current.begin(), current.end(), s) != current.end()) out.push_back(s);
        else if (std::find(listed.begin(), listed.end(), s) == listed.end()) {
            const WeaponSpec* w = ts.weapon(s);
            if (w && w->manually_fired) out.push_back(s);
        }
    }
    return out;
}

static void fire(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    // [tv-bucc] CWeapon::Fire 0x10036dbbc-0x10036dbe1: MaxShots != 0 and shots >= MaxShots -> nothing is created or
    // counted (the caller still enters cooldown); mirrors engine.weapons.fire
    if (w.has_max_shots && w.max_shots != 0 && ws.shots_this_round >= w.max_shots) return;
    const TowerSpec& ts = spec_of(c.s, t);
    const Bloons& b = side.bloons;
    i64 row = ws.has_target ? b.row_of(ws.target) : -1;
    if (row >= 0 && !b.alive[row]) row = -1;
    bool has_tp = false;
    double tpx = 0, tpy = 0;
    if (row >= 0) {
        has_tp = true;
        tpx = (double)b.x[row];
        tpy = (double)b.y[row];
        ws.aim_angle = heading_to(t.x, t.y, tpx, tpy);
    } else if (t.has_aim) {
        has_tp = true;
        tpx = t.aim_x;
        tpy = t.aim_y;
        if (!(tpx == t.x && tpy == t.y)) ws.aim_angle = heading_to(t.x, t.y, tpx, tpy);
    }
    double ox = t.x, oy = t.y;
    if (t.has_aim && ts.target_is_weapon_origin) { ox = t.aim_x; oy = t.aim_y; }
    TCtx base;
    base.side = &side;
    base.owner_player = t.owner;
    base.has_tower = true;
    base.tower_id = t.id;
    base.has_slot = true;
    base.weapon_slot = ws.slot;
    base.ox = ox; base.oy = oy;
    base.has_target = row >= 0;
    base.target_bloon = ws.target;
    base.has_tp = has_tp; base.tpx = tpx; base.tpy = tpy;
    base.has_row = row >= 0;
    base.hit_row = row;
    base.spec = t.spec;
    base.ref_slot = ws.slot;
    base.has_heading = true;
    base.heading = ws.aim_angle;
    base.can_hit_camo = weapon_camo(t, ts, w);
    base.ug_ok = w.can_target_underground;
    i64 tid = t.id, slot = ws.slot;
    for (int i = 0; i < (int)w.tasks.size(); i++) {
        if (contains(w.disabled_tasks, i)) continue;
        TCtx sub = base;
        sub.path.assign(1, i);
        run_task(c, w.tasks[i], sub);
    }
    Tower* tt = side.tower(tid);  // the deque keeps `t` valid; re-fetch for clarity
    WeaponSt& wss = tt->weapons[(size_t)slot];
    wss.shots_this_round += 1;
    if (wss.has_ammo) wss.ammo -= 1;
    advance_sequence(*tt, slot);
}

static void process_weapon_inner(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    const TowerSpec& ts = spec_of(c.s, t);
    i64 tgt = find_weapon_target(c, side, t, ts, w);
    ws.has_target = tgt >= 0;
    ws.target = tgt >= 0 ? tgt : 0;
    // CBaseTower::ProcessWeapon @0x1002b2d96: FindTarget for every slot. [tv2-engineer] CWeapon::Process
    // @0x10036cfd8 reads the slot enable (+0x48) only before BeginFiring: a disabled slot runs its timers (idle, and
    // at the cooldown end -> idle). Mirrors engine.weapons._process_weapon.
    // [fix-weapons2] FiresOnRoundEnd (+0x160) weapons run the same machine but are begun only by the round-start
    // event: IDLE never begins firing (0x10036d0ab), a cooldown end goes IDLE even after BeginFiring (0x10036d1d7)
    bool round_start_only = w.fires_on_round_end;
    if (ws.has_target) {
        i64 r = side.bloons.row_of(ws.target);
        if (r >= 0) ws.aim_angle = heading_to(t.x, t.y, (double)side.bloons.x[r], (double)side.bloons.y[r]);
    }
    bool manual = w.manually_fired;
    if ((manual || w.starts_on_cooldown) && !round_active(side)) return;
    if (ws.phase == WP_WINDUP) {
        rotate_to_face_target(side, t, ws);
        ws.timer = f32(ws.timer + DT);
        if (ws.timer >= w.base_fire_delay) {  // Mod.FireDelay: identity
            fire(c, side, t, ws, w);
            enter_cooldown(ws);
        }
        return;
    }
    if (ws.phase == WP_COOLDOWN) {
        ws.timer = f32(ws.timer + DT);
        double cd = ws.has_cd_override ? ws.cd_override : w.base_cooldown;  // Mod.Cooldown: identity
        if (f32(f32(cd) - ws.timer) <= 0.0) {
            if (manual || !ws.enabled || contains(w.disabled_on_modes, t.targeting) || !begin_firing(side, t, ws, w) ||
                round_start_only) {
                ws.phase = WP_IDLE;
                ws.timer = 0.0;
            }
        }
        return;
    }
    if (manual || !ws.enabled || round_start_only) return;
    if (contains(w.disabled_on_modes, t.targeting)) return;
    begin_firing(side, t, ws, w);
}

static void process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    process_weapon_inner(c, side, t, ws, w);
    dpop(t.flags, K2::spotter);
}

static void process_tower(Ctx& c, Side& side, Tower& t) {
    // tick_lifetime: towers with lifetimes are refused by the support check
    if (!t.enabled) return;
    if (t.modifiers_dirty) t.modifiers_dirty = false;  // recombine_if_dirty: no auras on a supported field
    const TowerSpec& ts = spec_of(c.s, t);
    for (i64 slot : runnable_slots(t, ts)) {
        if (slot < 0 || slot >= (i64)t.weapons.size()) continue;
        WeaponSt& ws = t.weapons[(size_t)slot];
        const WeaponSpec* w = ts.weapon(slot);
        if (!ws.present || !w) continue;
        process_weapon(c, side, t, ws, *w);
    }
}

void process_towers(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    std::vector<i64> ids;
    for (auto& t : side.towers) ids.push_back(t.id);
    for (i64 id : ids) {
        Tower* t = side.tower(id);
        if (!t) continue;
        if (t->kind == K2::k_aircraft || t->kind == K2::k_power) continue;
        process_tower(c, side, *t);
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

// round hooks: weapons.on_round_start, tasks.on_round_end
static void reset_for_round(Side& side, WeaponSt& ws, const WeaponSpec& w) {
    if (w.reload_on_round_start && w.has_total_ammo) {
        ws.has_ammo = true;
        ws.ammo = w.total_ammo;
    }
    if (w.allow_firing_only_on_round_start) {
        ws.shots_this_round = 0;
        i64 mx = w.max_shots_or_1;
        if (w.spread_cooldown) {
            ws.has_cd_override = true;
            ws.cd_override = f32(f32(side.round.spawn_window) / (double)std::max((i64)1, mx));
        }
        enter_cooldown(ws);
    }
}

static void fire_on_round_start(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    if (!ws.enabled || ws.phase != WP_IDLE) return;
    const Val* v = dget(ws.priv, K2::rounds_since_shot);
    i64 n = (v ? v->i : 0) + 1;
    dset(ws.priv, K2::rounds_since_shot, Val::in(n));
    if (n < w.rounds_between_shots) return;
    if (begin_firing(side, t, ws, w)) {
        i64 tid = t.id, slot = ws.slot;
        fire(c, side, t, ws, w);
        Tower* tt = side.tower(tid);
        enter_cooldown(tt->weapons[(size_t)slot]);  // [fix-weapons2] 0x10036ca9e
    }
    dset(ws.priv, K2::rounds_since_shot, Val::in(0));
}

void weapons_on_round_start(Ctx& c, int slot) {
    Side& side = c.s.sides[slot];
    std::vector<i64> ids;
    for (auto& t : side.towers) ids.push_back(t.id);
    for (i64 id : ids) {
        Tower* t = side.tower(id);
        if (!t) continue;
        const TowerSpec& ts = spec_of(c.s, *t);
        for (size_t k = 0; k < t->weapons.size(); k++) {
            WeaponSt& ws = t->weapons[k];
            if (!ws.present) continue;
            const WeaponSpec* w = ts.weapon(ws.slot);
            if (!w) continue;
            if (w->fires_on_round_end) fire_on_round_start(c, side, *t, ws, *w);
            ws.has_target = false;
            reset_for_round(side, ws, *w);
        }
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

// engine.towers.reseed_all_towers (rng.tower_reseed_states)
void reseed_all_towers_impl(State& s) {
    std::vector<int> order;
    order.push_back((int)s.host_slot);
    for (int i = 0; i < (int)s.sides.size(); i++)
        if (i != (int)s.host_slot) order.push_back(i);
    i64 x = 1;
    for (int si : order) {
        Side& side = s.sides[si];
        for (auto& t : side.towers) {
            if (t.kind != K2::k_tower && t.kind != K2::k_subtower) continue;
            x = lehmer_next(x);
            if (x < 2) x = 1;
            t.rng_state = x;
            for (i64 cid : t.children) {
                x = lehmer_next(x);
                if (x < 2) x = 1;
                Tower* ch = side.tower(cid);
                if (ch && ch->kind != K2::k_tower && ch->kind != K2::k_subtower) ch->rng_state = x;
            }
        }
    }
}

// sends.owns_monkey_town (UnknownsConfig.monkey_town_upgrade)
bool owns_monkey_town(const State& s, int player) {
    const Data& d = *s.data;
    for (auto& t : s.sides[player].towers) {
        if (t.type_name != d.mt_type) continue;
        i64 n = 0;
        for (i64 p : t.upgrade_seq) n += p == d.mt_path;
        if (n >= d.mt_tier) return true;
    }
    return false;
}

}  // namespace fs
