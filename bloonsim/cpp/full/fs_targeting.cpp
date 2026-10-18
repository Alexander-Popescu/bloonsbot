// Stage 2: targeting (engine.targeting): the 24x16 grid, eligibility, TargetingFilter, the target modes.
#include "fs_decl.h"

namespace fs {

u64 status_bits_of(const Bloons& b, i64 row) {
    if (!b.statuses.any || !b.statuses.has(row)) return 0;
    u64 bits = 0;
    for (auto& st : b.statuses.v[row]) bits |= st.bit;
    return bits;
}
bool untouchable(const Bloons& b, i64 row) {
    return b.engine_flags.any && b.engine_flags.has(row) && (b.engine_flags.v[row] & (BF_LOCKED | BF_INACTIVE));
}

// engine.targeting.filter_accepts (Camo / Regen columns mirror the status names)
bool filter_accepts(const Bloons& b, i64 row, const Filter& f) {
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
bool filter_accepts_status_any(const Bloons& b, i64 row, const Filter& f) {
    if (f.inc_camo && b.camo[row]) return true;
    if (f.inc_regen && b.regrow[row]) return true;
    return (status_bits_of(b, row) & f.inc_bits) != 0;
}

// ------------------------------------------------------------------------------------------------------------
// grid (engine.targeting.build_grid / get_grid)
// ------------------------------------------------------------------------------------------------------------

// field origin (constants.FIELD_ORIGIN, carried by the side's routes): grid cells are taken on world coordinates
void field_origin(const Side& side, float* ox, float* oy) {
    *ox = 0.0f;
    *oy = 0.0f;
    if (side.ms && !side.ms->routes.empty()) {
        *ox = side.ms->routes[0].ox;
        *oy = side.ms->routes[0].oy;
    }
}

void build_grid(const Data& d, Side& side) {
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

Grid& get_grid(const Data& d, Side& side) {
    if (!side.grid.valid) build_grid(d, side);
    return side.grid;
}

// end of the BLOONS phase (engine.bloons._grid_hook)
void grid_hook(Ctx& c, Side& side) {
    side.grid.valid = false;
    if (!side.towers.empty() || !side.tasks.empty()) build_grid(c.d, side);
}

float dist_to_end(const Side& side, i64 row) {
    const std::vector<float>& L = side.ms->lens;
    return L[clip_i(side.bloons.route[row], 0, (i64)L.size() - 1)] - side.bloons.distance[row];
}

// engine.targeting.rows_in_range (eligibility + range test, grid scan order); r = inf: no range test
void rows_in_range(const Data& d, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                   std::vector<i64>* out, std::vector<float>* d2s) {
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

bool is_global_mode(int m) { return m == K2::Any || m == K2::ManualActive || m == K2::ManualPassive; }
bool is_no_target_mode(int m) { return m == K2::None_ || m == K2::Submerged; }

// engine.targeting.find_target over eligible rows (bloon id, or -1 for None)
i64 find_target(Ctx& c, Side& side, const std::vector<i64>& rows, int mode, double ox, double oy, double facing,
                double arc) {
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
i64 scan_distance_grid(Ctx& c, Side& side, const std::vector<i64>& elig, bool last, bool glob, double x, double y,
                       double r) {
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
i64 select_target(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok, const Filter& flt,
                  int mode, double ox, double oy, double facing, double arc) {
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

}  // namespace fs
