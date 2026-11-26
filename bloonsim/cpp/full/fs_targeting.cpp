// Stage 2: targeting (engine.targeting): the 24x16 grid, eligibility, TargetingFilter, the target modes.
#include "fs_decl.h"

namespace fs {

// [C4a] fields with at least this many bloons get the per-cell start table (windowed range queries)
static const i64 GRID_TABLE_MIN = 48;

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

// [C10-2 / C10-3] test hook: BLOONSIM_GRID_CHECK=<file> (read once; tests/fast/test_grid_incremental.py). At the end
// of every BLOONS phase (grid_hook) the bloon table's live-row list is checked against the purge marks (ascending,
// n - n_purged entries, none purged); every incremental grid build is followed by a full build of the same table
// into a scratch grid and compared field by field. "inject:<file>" skips the incremental build's in-cell repair (a
// planted wrong merge the comparison must catch). The counts are written to <file> at exit as "key=value" lines. Off
// (one predictable test of a static bool per build / phase) unless the variable is set
struct GridCheck {
    bool on = false, inject = false;
    std::string path;
    std::atomic<unsigned long long> live_checks{0}, live_bad{0};
    std::atomic<unsigned long long> inc_builds{0}, full_builds{0}, fb_movers{0}, fb_count{0}, fb_repair{0},
        fb_packed{0}, checks{0}, bad{0}, bad_rows{0}, bad_keys{0}, bad_cs{0}, bad_rec{0}, bad_rkey{0}, bad_misc{0};
};
static GridCheck& grid_check_state() {
    static GridCheck* s = [] {
        GridCheck* p = new GridCheck();
        const char* e = std::getenv("BLOONSIM_GRID_CHECK");
        if (e && *e) {
            std::string v(e);
            if (v.rfind("inject:", 0) == 0) {
                p->inject = true;
                v = v.substr(7);
            }
            p->path = v;
            p->on = true;
            std::atexit([] {
                GridCheck& q = grid_check_state();
                if (FILE* f = std::fopen(q.path.c_str(), "w")) {
                    std::fprintf(f, "live_checks=%llu\nlive_bad=%llu\n", q.live_checks.load(), q.live_bad.load());
                    const std::pair<const char*, const std::atomic<unsigned long long>*> rows[] = {
                        {"inc_builds", &q.inc_builds}, {"full_builds", &q.full_builds}, {"fb_movers", &q.fb_movers},
                        {"fb_count", &q.fb_count}, {"fb_repair", &q.fb_repair}, {"fb_packed", &q.fb_packed},
                        {"checks", &q.checks}, {"bad", &q.bad}, {"bad_rows", &q.bad_rows}, {"bad_keys", &q.bad_keys},
                        {"bad_cs", &q.bad_cs}, {"bad_rec", &q.bad_rec}, {"bad_rkey", &q.bad_rkey},
                        {"bad_misc", &q.bad_misc}};
                    for (const auto& r : rows) std::fprintf(f, "%s=%llu\n", r.first, r.second->load());
                    std::fclose(f);
                }
            });
        }
        return p;
    }();
    return *s;
}
static inline bool grid_check_on() {
    static const bool on = grid_check_state().on;
    return on;
}
// the live-row list equals the rows without a purge mark, ascending
static void grid_check_live(const Bloons& b) {
    GridCheck& q = grid_check_state();
    q.live_checks++;
    bool ok = (i64)b.live.size() == b.n - b.n_purged && (i64)b.purged.size() >= b.n;
    i64 prev = -1;
    for (size_t t = 0; ok && t < b.live.size(); t++) {
        const i64 r = b.live[t];
        ok = r > prev && r < b.n && !b.purged[(size_t)r];
        prev = r;
    }
    if (!ok) q.live_bad++;
}

// [C4b] (d2e NaN last, -rbe) as one unsigned key: d2e mapped to an order-preserving 32-bit pattern (-0 as +0, every
// NaN equal and above +inf, as eq_nan / lt_nan_last order them), -rbe offset by 2^31 below it. Comparing the keys,
// then the row, is the comparator `less` of build_grid; *ok is cleared when an -rbe does not fit 32 bits
static inline u64 sort_key(float d2e, i64 rk, bool* ok) {
    u32 u;
    if (std::isnan(d2e)) u = 0xffffffffu;
    else {
        float f = d2e == 0.0f ? 0.0f : d2e;
        std::memcpy(&u, &f, 4);
        u = (u & 0x80000000u) ? ~u : (u | 0x80000000u);
    }
    if (rk < -(i64)0x80000000LL || rk > (i64)0x7fffffffLL) *ok = false;
    return ((u64)u << 32) | (u64)(u32)(rk + (i64)0x80000000LL);
}

// [C10-3] the incremental build falls back to the full one when the movers (arrivals + purged leavers) exceed a
// quarter of the rows, or when the in-cell repair shifts more than SHIFT_BUDGET rows per grid row
static const i64 GRID_INC_SHIFT_BUDGET = 4;

// [C10-3] build_grid_impl's per-row work arrays, per thread, grown and never shrunk or cleared (no zero fill per
// build). The merge buffers (nr / nk) change hands with the grid's rows / keys at the end of an incremental build;
// dc is all zero between builds
struct GridScratch {
    std::vector<u64> sk, ns;
    std::vector<i64> keys, rk, arr, nr, nk, lk, dc;
    std::vector<float> d2e;
};
static GridScratch& grid_scratch() {
    static thread_local GridScratch s;
    return s;
}
template <class T>
static inline T* grid_grow(std::vector<T>& v, size_t n) {
    if (v.size() < n) v.resize(n);
    return v.data();
}

// One grid build into `g` (the side's grid, or a scratch grid for the BLOONSIM_GRID_CHECK comparison). Returns true
// when the incremental order ran.
//
// [C10-3] Incremental order. The grid order is the strict total order (cell key, packed sort key, row): any
// permutation of the right row set in which every cell is sorted by (packed key, row) IS the full build's order. The
// previous build's order (g.rows / g.keys / g.cell_start / g.rkey) is the starting point when it had a cell table over
// the same row space (g.inc_ok, g.row_epoch == Bloons::row_epoch: compact and the import start a new row space; rows are
// only appended in between). Per build:
//  1. the key pass over the live rows (as the full build: d2e changes every tick, so every key is recomputed);
//  2. inside it, the arrivals = the live rows new since the previous build (>= its row count pn) or whose cell key
//     changed (the previous rkey); leavers = the previous grid rows that are purged now or whose cell key changed.
//     Every live row is either a retained row of its old cell (same key) or an arrival, never both: the new cell sets
//     are exact by construction;
//  3. the merge: the previous grid walked in order, leavers dropped, the arrivals (sorted by cell key) emitted before
//     the first previous row of a higher cell, so the rows come grouped by cell in key order; and
//  4. the repair, fused into it: every emitted row is inserted into its cell's tail by (packed key, row), the strict
//     total order of the full build (the retained rows' d2e moved on, the arrivals come last). Each cell is then
//     sorted, hence the order is the full build's;
//  5. cell_start = the previous table plus, per cell, arrivals minus leavers; rkey of the movers / new rows / newly
//     purged rows updated in place; the records rewritten for every row (positions change).
// Fallbacks to the full order: not packed (an -rbe beyond 32 bits), a small field (no cell table), movers above a
// quarter of the rows, a repair above the shift budget, a row count that does not add up (cannot happen while the
// invariants hold; a cheap guard). The scan side reads the same fields as before; build_id bumps on every build.
static bool build_grid_impl(const Data& d, Side& side, Grid& g, bool allow_inc) {
    Bloons& b = side.bloons;
    float gox, goy;
    field_origin(side, &gox, &goy);
    g.valid = true;
    g.n = b.n;
    // [C9-8] the moved marks (rmoved / cell_moved / col_moved) are written only by grid_mark_moved, which also sets
    // g.moved, and only this build clears g.moved: when it is still false no mark was written since the last clear
    const bool had_marks = g.moved;
    g.moved = false;
    g.build_id++;
    g.max_addon = 0.0f;
    const i64 overflow_key = GRID_COLS * GRID_ROWS;
    i64 n = b.n;  // the row space: per-row arrays (rkey, rmoved, the scans' per-row buffers) have n entries
    // [C9-1] purged rows (fs_bloons.cpp purge_dead) are not in the reference's table and are not binned: the grid
    // holds the m = n - n_purged rows the reference's grid holds (this tick's dead rows included), in the same order
    const bool any_pg = b.n_purged > 0;
    const i64 m = (i64)b.live.size();  // [C10-2] == n - n_purged
    // [C10-3] the previous order is the starting point (left untouched until the new one replaces it)
    const bool inc = allow_inc && g.inc_ok && g.row_epoch == b.row_epoch && m >= GRID_TABLE_MIN &&
                     (i64)g.rkey.size() <= n && (i64)g.cell_start.size() == overflow_key + 2;
    g.inc_ok = false;
    if (!inc) {
        g.cell_start.clear();
        g.rkey.clear();
        g.rows.resize((size_t)m);
        g.keys.resize((size_t)m);
        if (m == 0) return false;
    }
    const std::vector<float>& L = side.ms->lens;
    i64 nl = (i64)L.size();
    const float cmin = std::min(CELL_W, CELL_H);
    Scratch<i64> cur_s;
    // [C10-3] the per-row arrays of the build in per-thread buffers that only grow (no zero fill per build: every
    // entry read below is written first, by the key pass over the live rows). A build never nests in another one
    // (the check hook's full build runs after the side's build has finished with them)
    GridScratch& gs = grid_scratch();
    std::vector<u64>& sk = gs.sk;
    std::vector<i64>& keys = gs.keys;
    std::vector<i64>& rk = gs.rk;
    std::vector<float>& d2e = gs.d2e;
    grid_grow(sk, (size_t)n);
    grid_grow(keys, (size_t)n);
    grid_grow(rk, (size_t)n);
    grid_grow(d2e, (size_t)n);
    bool packed = true;  // [C4b] every -rbe fits 32 bits: (d2e, -rbe) packed into one integer sort key
    // [C9-1] with purged rows present, every pass walks the list of kept rows, in ascending row order as before;
    // [C10-2] that list is the bloon table's live-row list (no per-build list any more). keys of a purged row are
    // never read (rkey takes the overflow key for it below)
    const i64* kr = b.live.data();
    // [C10-3] the arrivals (step 2) are found by the key pass: rows new since the previous build (>= its row count
    // pn) or keyed to another cell than its rkey; rkey of every live row is set on the way
    i64 pn = 0, pm = 0, na = 0, nnew = 0;
    int* rkp = nullptr;
    i64* ap = nullptr;
    if (inc) {
        pn = (i64)g.rkey.size();
        pm = (i64)g.rows.size();
        g.rkey.resize((size_t)n, (int)overflow_key);  // rows appended since: overflow until a live one is keyed
        rkp = g.rkey.data();
        ap = grid_grow(gs.arr, (size_t)m);
    }
    auto each = [&](auto&& f) FS_INLINE {
        if (any_pg) {
            for (i64 t = 0; t < m; t++) f(kr[t]);
        } else {
            for (i64 i = 0; i < n; i++) f(i);
        }
    };
    float ma = 0.0f;  // max |hit_addon| over the rows in cells (type_idx of a grid row is fixed until the next build)
    bool ma_fin = true;
    each([&](i64 i) FS_INLINE {
        const BloonType& bt = d.bloons[b.type_idx[i]];
        float wx = b.x[i] + gox, wy = b.y[i] + goy;
        float qx = wx / CELL_W;
        float qy = wy / CELL_H;
        i64 cx = clip_i(f2i(std::floor(qx)), 0, GRID_COLS - 1);
        i64 cy = clip_i(f2i(std::floor(qy)), 0, GRID_ROWS - 1);
        i64 k = cx * GRID_ROWS + cy;  // x_major
        if (bt.radius > cmin) k = overflow_key;
        keys[i] = k;
        if (inc) {  // [C10-3] step 2 (loop-invariant test)
            const int ki = (int)k;
            const i64 fresh = i >= pn;
            const i64 mv = fresh | (i64)(rkp[i] != ki);
            rkp[i] = ki;
            ap[na] = i;
            na += mv;
            nnew += fresh;
        }
        i64 r = clip_i(b.route[i], 0, nl - 1);
        d2e[i] = L[r] - b.distance[i];
        rk[i] = -bt.rbe;
        sk[i] = sort_key(d2e[i], rk[i], &packed);
        if (k != overflow_key) {
            float a = std::fabs(bt.hit_addon);
            if (std::isinf(a)) ma_fin = false;
            else if (a > ma) ma = a;
        }
    });
    g.max_addon = ma_fin ? ma : std::numeric_limits<float>::infinity();
    auto finish = [&]() {  // [C4a] the scan's comparison keys in grid order; [C4b] + position and hit addon
        g.rec.resize((size_t)m);
        Grid::Rec* rc = g.rec.data();
        const i64* rw = g.rows.data();
        for (i64 j = 0; j < m; j++) {
            const i64 i = rw[j];
            rc[j].d2e = d2e[i];
            rc[j].x = b.x[i];
            rc[j].y = b.y[i];
            const BloonType& bt = d.bloons[b.type_idx[i]];
            rc[j].addon = bt.hit_addon;
            rc[j].rbe = -rk[i];
            rc[j].row = i;
            rc[j].radius = bt.radius;  // [C9-4]
        }
    };
    auto clear_marks = [&]() {  // [C4b] cleared moved marks (grid_mark_moved), sized per row / cell / column
        if (had_marks) {
            g.rmoved.assign((size_t)n, 0);
            g.cell_moved.assign((size_t)overflow_key + 1, 0);
            g.col_moved.assign((size_t)GRID_COLS, 0);
        } else {  // [C9-8] every entry is already 0: only the sizes (the new rows' entries are 0)
            g.rmoved.resize((size_t)n, 0);
            g.cell_moved.resize((size_t)overflow_key + 1, 0);
            g.col_moved.resize((size_t)GRID_COLS, 0);
        }
    };
    const bool chk = grid_check_on();
    if (inc && packed) {
        GridCheck& q = grid_check_state();
        const bool inject = chk && q.inject;
        const i64* kp = keys.data();
        const u64* skp = sk.data();
        const i64 gone = pm - (m - nnew);  // previous grid rows purged since (the others are the live rows below pn)
        bool ok = gone >= 0 && (na + gone) * 4 <= m;
        if (!ok && chk) q.fb_movers++;
        if (ok) {
            // the arrivals in cell-key order (stable: ascending rows inside a cell; the order inside a cell is
            // established by the insertion below anyway)
            if (na <= 32) {
                for (i64 j = 1; j < na; j++) {
                    const i64 v = ap[j];
                    const i64 kv = kp[v];
                    i64 t = j;
                    while (t > 0 && kv < kp[ap[t - 1]]) {
                        ap[t] = ap[t - 1];
                        t--;
                    }
                    ap[t] = v;
                }
            } else {
                std::stable_sort(ap, ap + na, [kp](i64 a, i64 c) { return kp[a] < kp[c]; });
            }
            // 3 + 4. the merge with the in-cell repair: every emitted row is inserted into its cell's tail by
            // (packed key, row), the packed keys carried along in grid order (ns) so the comparisons read
            // sequentially; a cell whose order did not change costs one comparison per row
            i64* nrp = grid_grow(gs.nr, (size_t)(m + 1));
            i64* nkp = grid_grow(gs.nk, (size_t)(m + 1));
            u64* nsp = grid_grow(gs.ns, (size_t)(m + 1));
            i64* lkp = grid_grow(gs.lk, (size_t)(pm + 1));
            const i64* prow = g.rows.data();
            const i64* pkey = g.keys.data();
            const u8* pg = b.purged.data();
            const i64 budget = GRID_INC_SHIFT_BUDGET * m;
            i64 w = 0, ai = 0, nlv = 0, shifts = 0;
            // the last emitted row (position w - 1) kept in registers: the common in-order case compares against
            // them instead of reloading what was just stored
            i64 last_k = -1, last_r = -1;
            u64 last_s = 0;
            auto emit = [&](i64 r, i64 k) FS_INLINE {
                const u64 s = skp[r];
                if (last_k != k || last_s < s || (last_s == s && last_r < r) || inject) {
                    // in order (inject: the planted wrong merge of the check hook appends without the repair)
                    nrp[w] = r;
                    nsp[w] = s;
                    nkp[w] = k;
                    w++;
                    last_k = k;
                    last_s = s;
                    last_r = r;
                    return;
                }
                // overtaken: shift the larger rows of the cell up by one (the cell's last row stays the last)
                i64 t = w;
                do {
                    nrp[t] = nrp[t - 1];
                    nsp[t] = nsp[t - 1];
                    nkp[t] = k;
                    t--;
                } while (t > 0 && nkp[t - 1] == k && (nsp[t - 1] > s || (nsp[t - 1] == s && nrp[t - 1] > r)));
                nrp[t] = r;
                nsp[t] = s;
                nkp[t] = k;
                shifts += w - t;
                w++;
            };
            for (i64 j = 0; j < pm && w <= m; j++) {
                const i64 r = prow[j], k = pkey[j];
                while (ai < na && kp[ap[ai]] < k && w <= m) {
                    const i64 a = ap[ai++];
                    emit(a, kp[a]);
                }
                if (w > m) break;  // a count that cannot add up (guard; the buffers hold m + 1 rows)
                if (pg[r]) {  // purged since: a leaver; the full build's rkey of a purged row
                    rkp[r] = (int)overflow_key;
                    lkp[nlv++] = k;
                } else if (kp[r] != k) {  // keyed to another cell: a leaver here, an arrival there
                    lkp[nlv++] = k;
                } else {
                    emit(r, k);
                }
            }
            while (ai < na && w <= m) {
                const i64 a = ap[ai++];
                emit(a, kp[a]);
            }
            ok = w == m && ai == na;
            if (!ok && chk) q.fb_count++;
            if (ok && shifts > budget) {  // heavy reordering: the counting sort is cheaper next time too
                ok = false;
                if (chk) q.fb_repair++;
            }
            if (ok) {
                // 5. cell_start[t] = rows with key < t: the previous value plus the arrivals minus the leavers with key
                // < t (per-cell differences, then one running sum from the lowest changed cell; the difference table
                // is left all zero again)
                i64* cs = g.cell_start.data();
                i64* dc = grid_grow(gs.dc, (size_t)overflow_key + 1);
                i64 kmin = overflow_key + 1;
                for (i64 li = 0; li < nlv; li++) {
                    dc[lkp[li]]--;
                    kmin = std::min(kmin, lkp[li]);
                }
                for (i64 aj = 0; aj < na; aj++) {
                    dc[kp[ap[aj]]]++;
                    kmin = std::min(kmin, kp[ap[aj]]);
                }
                i64 run = 0;
                for (i64 t = kmin + 1; t <= overflow_key + 1; t++) {
                    run += dc[t - 1];
                    dc[t - 1] = 0;
                    cs[t] += run;
                }
                // the new order replaces the previous one (the buffers change hands with the scratch)
                std::swap(g.rows, gs.nr);
                std::swap(g.keys, gs.nk);
                g.rows.resize((size_t)m);
                g.keys.resize((size_t)m);
                clear_marks();
                finish();
                g.inc_ok = true;
                g.row_epoch = b.row_epoch;
                if (chk) q.inc_builds++;
                return true;
            }
        }
    } else if (inc && chk) {
        grid_check_state().fb_packed++;
    }
    if (inc) {  // [C10-3] the full order after all: reset what the incremental path kept
        g.cell_start.clear();
        g.rows.resize((size_t)m);
        g.keys.resize((size_t)m);
    }
    // the order of one sort by (key, d2e NaN last, -rbe, row): a strict total order, so any exact sort gives it
    auto less = [&](i64 a, i64 c) {
        if (!eq_nan(d2e[a], d2e[c])) return lt_nan_last(d2e[a], d2e[c]);
        if (rk[a] != rk[c]) return rk[a] < rk[c];
        return a < c;
    };
    i64* rows = g.rows.data();
    i64* gk = g.keys.data();
    if (m < GRID_TABLE_MIN) {  // small fields: one sort, no cell table (the queries walk every row)
        if (any_pg) std::copy(kr, kr + m, rows);
        else
            for (i64 i = 0; i < n; i++) rows[i] = i;
        if (packed) {
            const u64* skp = sk.data();
            const i64* kp = keys.data();
            std::sort(rows, rows + m, [skp, kp](i64 a, i64 c) {
                if (kp[a] != kp[c]) return kp[a] < kp[c];
                return skp[a] != skp[c] ? skp[a] < skp[c] : a < c;
            });
        } else {
            std::sort(rows, rows + m, [&](i64 a, i64 c) {
                if (keys[a] != keys[c]) return keys[a] < keys[c];
                return less(a, c);
            });
        }
        for (i64 j = 0; j < m; j++) gk[j] = keys[rows[j]];
        finish();
        return false;
    }
    // [C4a] a counting sort by key (rows ascending), then each cell sorted by the rest of the key
    g.cell_start.assign((size_t)overflow_key + 2, 0);
    // [C4b] per-row cell keys; [C10-3] a purged row's entry is the overflow key (it is in no cell; conservative)
    g.rkey.assign((size_t)n, (int)overflow_key);
    {
        int* rkp = g.rkey.data();
        each([&](i64 i) FS_INLINE { rkp[i] = (int)keys[i]; });
    }
    clear_marks();
    i64* cs = g.cell_start.data();
    std::vector<i64>& cur = *cur_s;
    // [C9-1] the purged rows take no place in the cell lists
    each([&](i64 i) FS_INLINE { cs[keys[i] + 1]++; });
    for (i64 k = 0; k <= overflow_key; k++) cs[k + 1] += cs[k];
    cur.assign(cs, cs + overflow_key + 1);
    // [C10-3] the packed keys placed alongside (sks, grid order): the cell insertion sort compares them sequentially
    u64* sks = grid_grow(gs.ns, (size_t)m);
    {
        const u64* skp = sk.data();
        each([&](i64 i) FS_INLINE {
            const i64 p = cur[(size_t)keys[i]]++;
            rows[p] = i;
            sks[p] = skp[i];
        });
    }
    for (i64 lo = 0; lo < m;) {
        i64 k = keys[rows[lo]];
        i64 hi = cs[k + 1];
        if (hi - lo > 1) {
            if (hi - lo <= 24 && packed) {  // insertion sort (small cells), stable: the rows were placed ascending
                // [C10-3] the cell's largest key so far in a register; only an overtaken row reloads
                u64 lastk = sks[lo];
                for (i64 j = lo + 1; j < hi; j++) {
                    const u64 kv = sks[j];
                    if (kv >= lastk) {
                        lastk = kv;
                        continue;
                    }
                    const i64 v = rows[j];
                    i64 q = j;
                    do {
                        rows[q] = rows[q - 1];
                        sks[q] = sks[q - 1];
                        q--;
                    } while (q > lo && kv < sks[q - 1]);
                    rows[q] = v;
                    sks[q] = kv;
                }
            } else if (hi - lo <= 24) {
                for (i64 j = lo + 1; j < hi; j++) {
                    i64 v = rows[j];
                    i64 q = j;
                    while (q > lo && less(v, rows[q - 1])) {
                        rows[q] = rows[q - 1];
                        q--;
                    }
                    rows[q] = v;
                }
            } else if (packed) {  // [C4b] the packed key then the row: the same strict total order as `less`
                const u64* skp = sk.data();
                std::sort(rows + lo, rows + hi, [skp](i64 a, i64 c) {
                    return skp[a] != skp[c] ? skp[a] < skp[c] : a < c;
                });
            } else {
                std::sort(rows + lo, rows + hi, less);
            }
        }
        for (i64 j = lo; j < hi; j++) gk[j] = k;
        lo = hi;
    }
    finish();
    g.inc_ok = true;  // [C10-3] a cell table over this row space: the next build may start from it
    g.row_epoch = b.row_epoch;
    if (chk && allow_inc) grid_check_state().full_builds++;
    return false;
}

// [C10-3] BLOONSIM_GRID_CHECK: the incremental build against a full build of the same table into a scratch grid,
// field by field (floats compared by their bits)
static void grid_check_build(const Data& d, Side& side) {
    GridCheck& q = grid_check_state();
    const Grid& g = side.grid;
    Grid t;
    build_grid_impl(d, side, t, false);
    q.checks++;
    auto fb = [](float f) {
        u32 u;
        std::memcpy(&u, &f, 4);
        return u;
    };
    const bool rows_ok = g.rows == t.rows, keys_ok = g.keys == t.keys, cs_ok = g.cell_start == t.cell_start;
    const bool rkey_ok = g.rkey == t.rkey;
    bool rec_ok = g.rec.size() == t.rec.size();
    for (size_t j = 0; rec_ok && j < g.rec.size(); j++) {
        const Grid::Rec &a = g.rec[j], &c = t.rec[j];
        rec_ok = fb(a.d2e) == fb(c.d2e) && fb(a.x) == fb(c.x) && fb(a.y) == fb(c.y) && fb(a.addon) == fb(c.addon) &&
                 a.rbe == c.rbe && a.row == c.row && fb(a.radius) == fb(c.radius);
    }
    const bool misc_ok = fb(g.max_addon) == fb(t.max_addon) && g.n == t.n && g.valid == t.valid;
    if (!rows_ok) q.bad_rows++;
    if (!keys_ok) q.bad_keys++;
    if (!cs_ok) q.bad_cs++;
    if (!rec_ok) q.bad_rec++;
    if (!rkey_ok) q.bad_rkey++;
    if (!misc_ok) q.bad_misc++;
    if (!(rows_ok && keys_ok && cs_ok && rec_ok && rkey_ok && misc_ok)) q.bad++;
}

void build_grid(const Data& d, Side& side) {
    FS_PROF(PR_GRID);
    const bool inc = build_grid_impl(d, side, side.grid, true);
    if (inc && grid_check_on()) grid_check_build(d, side);  // [C10-3] test hook only
}

Grid& get_grid(const Data& d, Side& side) {
    if (!side.grid.valid) build_grid(d, side);
    return side.grid;
}

// end of the BLOONS phase (engine.bloons._grid_hook)
void grid_hook(Ctx& c, Side& side) {
    if (grid_check_on()) grid_check_live(side.bloons);  // [C10-2] test hook only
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
    FS_PROF(PR_ROWS);
    out->clear();
    if (d2s) d2s->clear();
    Grid& g = get_grid(d, side);
    const Bloons& b = side.bloons;
    const float fx = (float)x, fy = (float)y;
    const bool no_range = std::isinf(r);
    const float fr = (float)r;
    const i64* rows = g.rows.data();
    // [C4a] branch-light walk: every test is evaluated (no side effects, the same float32 operations), the row is
    // written unconditionally and kept when all tests pass, so the output is the reference's filtered list in order
    const u8* alive = b.alive.data();
    const u8* popped = b.popped.data();
    const u8* camo = b.camo.data();
    const u8* ug = b.underground.data();
    const float* bx = b.x.data();
    const float* by = b.y.data();
    const i64* ti = b.type_idx.data();
    const BloonType* bt = d.bloons.data();
    const bool ef_any = b.engine_flags.any;
    const u8 camo_pass = camo_ok ? 1 : 0, ug_pass = ug_ok ? 1 : 0;
    auto scan = [&](i64 lo, i64 hi) FS_INLINE {
#ifdef FS_PROFILE
        g_prof.calls[PR_FILTER] += (uint64_t)(hi - lo);  // rows visited (the table's "calls/tick" column)
#endif
        if (hi <= lo) return;
        size_t w = out->size();
        out->resize(w + (size_t)(hi - lo));
        i64* o = out->data();
        size_t w2 = 0;
        float* od = nullptr;
        if (d2s) {
            w2 = d2s->size();
            d2s->resize(w2 + (size_t)(hi - lo));
            od = d2s->data();
        }
        for (i64 j = lo; j < hi; j++) {
            i64 i = rows[j];
            bool ok = (alive[i] != 0) & (popped[i] == 0) & ((camo_pass != 0) | (camo[i] == 0)) &
                      ((ug_pass != 0) | (ug[i] == 0));
            float dx = bx[i] - fx;
            float dy = by[i] - fy;
            float dxx = dx * dx;
            float dyy = dy * dy;
            float dd = dxx + dyy;
            if (!no_range) {
                float rr = fr + bt[ti[i]].hit_addon;
                float rr2 = rr * rr;
                ok = ok & (dd <= rr2);
            }
            if (ef_any && ok && untouchable(b, i)) ok = false;
            o[w] = i;
            w += ok;
            if (od) {
                od[w2] = dd;
                w2 += ok;
            }
        }
        out->resize(w);
        if (d2s) d2s->resize(w2);
    };
    const i64 ng = (i64)g.rows.size();
    // [C4a] cell window: only the cells a bloon in range can be in (a conservative bound: |dx| <= r + |hit_addon|,
    // 1e-5 relative + 1 unit + one cell of slack against the float32 roundings), walked in grid order, then the
    // overflow list. The reference walks every row; the rows skipped here all fail the range test. Not when a bloon
    // moved since the build (its cell is stale), for an infinite / negative / NaN range or a non-finite origin.
    double R = (double)fr + (double)g.max_addon;
    if (no_range || g.moved || !(fr >= 0.0f) || !std::isfinite(R) || !std::isfinite(fx) || !std::isfinite(fy) ||
        (i64)g.cell_start.size() != GRID_COLS * GRID_ROWS + 2) {
        scan(0, ng);
        return;
    }
    R = R * (1.0 + 1e-5) + 1.0;
    float gox, goy;
    field_origin(side, &gox, &goy);
    const double wx = (double)fx + (double)gox, wy = (double)fy + (double)goy;
    auto cell_lo = [](double v, double cell, i64 hi) {
        double q = std::floor(v / cell) - 1.0;
        return q < 0.0 ? (i64)0 : (q > (double)hi ? hi : (i64)q);
    };
    i64 cx0 = cell_lo(wx - R, CELL_W, GRID_COLS - 1), cx1 = cell_lo(wx + R, CELL_W, GRID_COLS - 1) + 2;
    i64 cy0 = cell_lo(wy - R, CELL_H, GRID_ROWS - 1), cy1 = cell_lo(wy + R, CELL_H, GRID_ROWS - 1) + 2;
    if (cx1 > GRID_COLS - 1) cx1 = GRID_COLS - 1;
    if (cy1 > GRID_ROWS - 1) cy1 = GRID_ROWS - 1;
    const i64* cs = g.cell_start.data();
    for (i64 cx = cx0; cx <= cx1; cx++) scan(cs[cx * GRID_ROWS + cy0], cs[cx * GRID_ROWS + cy1 + 1]);
    scan(cs[GRID_COLS * GRID_ROWS], ng);
}

bool is_global_mode(int m) { return m == K2::Any || m == K2::ManualActive || m == K2::ManualPassive; }
bool is_no_target_mode(int m) { return m == K2::None_ || m == K2::Submerged; }

// engine.targeting.find_target over eligible rows (bloon id, or -1 for None)
i64 find_target(Ctx& c, Side& side, const std::vector<i64>& rows, int mode, double ox, double oy, double facing,
                double arc) {
    FS_PROF(PR_FIND);
    if (rows.empty() || is_no_target_mode(mode)) return -1;
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    if (mode == K2::First || mode == K2::Last || is_global_mode(mode) || mode == K2::Strong) {
        size_t best = 0;
        Scratch<float> d2e_s;
        Scratch<i64> rb_s;
        std::vector<float>& d2e = *d2e_s;
        std::vector<i64>& rb = *rb_s;
        d2e.resize(rows.size());
        rb.resize(rows.size());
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
        Scratch<float> d2_s;
        std::vector<float>& d2 = *d2_s;
        d2.resize(rows.size());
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
        // targeting.find_target Arc (CBaseTower::FindTarget @0x1002b338c, float32): best = f32(TargetingArc) * 0.5;
        // v = heading - pi/2; a = f32(atan2(dy, dx)) (+ 2pi when < 0), d = a - v wrapped by fmodf; best > |d| wins
        const float pi_f = (float)PI_D, tau_f = (float)(2.0 * PI_D);
        const float v = (float)(facing - PI_D / 2.0);
        float bd = (float)arc * 0.5f;
        const float fx = (float)ox, fy = (float)oy;
        i64 pick = -1;
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            float dy = b.y[i] - fy, dx = b.x[i] - fx;
            float a = (float)std::atan2((double)dy, (double)dx);
            if (a < 0.0f) a = a + tau_f;
            float d = a - v;
            if (d > pi_f) d = std::fmod(d + pi_f, tau_f) - pi_f;
            else if (d < -pi_f) d = std::fmod(d - pi_f, tau_f) + pi_f;
            if (bd > std::fabs(d)) { bd = std::fabs(d); pick = (i64)k; }
        }
        if (pick < 0) return -1;
        return b.id[rows[(size_t)pick]];
    }
    // unknown mode
    c.report(K::unimplemented, intern("target_mode:" + str_of(mode)));
    return -1;
}

// ------------------------------------------------------------------------------------------------------------
// [C9-2] per-weapon range windows (WinCache, fs.h)
// ------------------------------------------------------------------------------------------------------------

static_assert(GRID_COLS <= 24 && GRID_ROWS <= 16, "WinCache (fs.h) holds 24 columns of 16 cell rows");

// engine.targeting.grid_window: the cells [wx0, wx1] x [wy0, wy1] a range scan from (x, y) walks, float32 as the
// reference (one function for scan_grid_impl and win_build, so a cached window is the computed one)
static inline void grid_window(const Side& side, double x, double y, double r, i64* wx0, i64* wx1, i64* wy0,
                               i64* wy1) {
    float gox, goy;
    field_origin(side, &gox, &goy);
    const float fx = (float)x + gox, fy = (float)y + goy, fr = (float)r;
    auto edge = [&](float p, float sign, float cell, i64 hi) -> i64 {
        float q = (p + sign * fr) / cell;
        float v = std::floor(q) + sign;
        if (v != v) return 0;
        double dv = std::min(std::max((double)v, 0.0), (double)hi);
        return (i64)dv;
    };
    *wx0 = edge(fx, -1.0f, CELL_W, GRID_COLS - 1);
    *wx1 = edge(fx, 1.0f, CELL_W, GRID_COLS - 1);
    *wy0 = edge(fy, -1.0f, CELL_H, GRID_ROWS - 1);
    *wy1 = edge(fy, 1.0f, CELL_H, GRID_ROWS - 1);
}

// a run of cell rows lo..hi as (lo << 4) | hi; RUN_EMPTY (lo > hi) is the empty run
static const uint8_t RUN_EMPTY = 0xF0;
static inline uint32_t run_mask(uint8_t v) {
    const uint32_t lo = v >> 4, hi = v & 15u;
    return lo > hi ? 0u : (((2u << hi) - 1u) & ~((1u << lo) - 1u));
}
static inline uint8_t run_span(uint32_t m) {  // the smallest run holding every set bit (a superset: for keep)
    if (!m) return RUN_EMPTY;
    const uint32_t lo = (uint32_t)__builtin_ctz(m), hi = 31u - (uint32_t)__builtin_clz(m);
    return (uint8_t)((lo << 4) | hi);
}
static inline uint8_t run_first(uint32_t m) {  // the lowest run of set bits (a subset: for in)
    if (!m) return RUN_EMPTY;
    const uint32_t lo = (uint32_t)__builtin_ctz(m);
    uint32_t hi = lo;
    while (hi + 1 < 16 && ((m >> (hi + 1)) & 1u)) hi++;
    return (uint8_t)((lo << 4) | hi);
}

// the hit addons a grid cell's rows can have: the bloon types with radius <= min(CELL_W, CELL_H) (build_grid sends
// the others to the overflow list). max |addon| as build_grid's g.max_addon takes it over the rows (NaN skipped, an
// infinite one = no margin), so it bounds every build's value; min addon (a NaN or -inf one: no inside cell)
static void cell_addon_bounds(const Data& d, float* max_abs, float* min_add, bool* min_ok) {
    const float cmin = std::min(CELL_W, CELL_H);
    float ma = 0.0f, mn = 0.0f;
    bool fin = true, ok = true, any = false;
    for (const BloonType& bt : d.bloons) {
        if (bt.radius > cmin) continue;
        const float a = std::fabs(bt.hit_addon);
        if (std::isinf(a)) fin = false;
        else if (a > ma) ma = a;
        if (std::isnan(bt.hit_addon) || bt.hit_addon == -std::numeric_limits<float>::infinity()) ok = false;
        else if (!any || bt.hit_addon < mn) {
            mn = bt.hit_addon;
            any = true;
        }
    }
    *max_abs = fin ? ma : std::numeric_limits<float>::infinity();
    *min_add = mn;
    *min_ok = ok;
}

// [C9-2] test hook: BLOONSIM_SCAN_CHECK=<file> (read once) makes every cached First / Last scan run again uncached,
// plus random variants (tests/fast/test_scan_cache.py); the counts are written to <file> at exit. "inject:<file>"
// plants a wrong inside mask (every interior window cell) so the test can show that the comparison catches it
struct ScanCheck {
    bool on = false, inject = false;
    std::string path;
    std::atomic<unsigned long long> real{0}, cases{0}, mismatches{0}, rng{0x9E3779B97F4A7C15ull};
};
static ScanCheck& scan_check_state() {
    static ScanCheck* s = [] {
        ScanCheck* p = new ScanCheck();
        const char* e = std::getenv("BLOONSIM_SCAN_CHECK");
        if (e && *e) {
            std::string v(e);
            if (v.rfind("inject:", 0) == 0) {
                p->inject = true;
                v = v.substr(7);
            }
            p->path = v;
            p->on = true;
            std::atexit([] {
                ScanCheck& q = scan_check_state();
                if (FILE* f = std::fopen(q.path.c_str(), "w")) {
                    std::fprintf(f, "%llu %llu %llu\n", q.real.load(), q.cases.load(), q.mismatches.load());
                    std::fclose(f);
                }
            });
        }
        return p;
    }();
    return *s;
}
static inline bool scan_check_on() {
    static const bool on = scan_check_state().on;
    return on;
}

// the window of a scan from (x, y) with range r, which of its cells the circle pruning keeps, and which lie wholly
// inside the range (scan_grid_impl says how they are used and why that is exact)
static void win_build(WinCache& wc, const Data& d, const Side& side, double x, double y, double r) {
    i64 wx0, wx1, wy0, wy1;
    grid_window(side, x, y, r, &wx0, &wx1, &wy0, &wy1);
    float gox, goy;
    field_origin(side, &gox, &goy);
    wc.x = x;
    wc.y = y;
    wc.r = r;
    wc.gox = gox;
    wc.goy = goy;
    wc.wx0 = (uint8_t)wx0;
    wc.wx1 = (uint8_t)wx1;
    wc.wy0 = (uint8_t)wy0;
    wc.wy1 = (uint8_t)wy1;
    float max_abs, min_add;
    bool min_ok;
    cell_addon_bounds(d, &max_abs, &min_add, &min_ok);
    // the pruning circle of scan_grid_impl's uncached walk, with the static addon bound (>= the build's
    // g.max_addon: the same cells kept, or more)
    const float fr = (float)r;
    const double pwx = (double)(float)x + (double)gox, pwy = (double)(float)y + (double)goy;
    const double R = (double)fr + (double)max_abs;
    double Rs = -1.0;
    if (fr >= 0.0f && std::isfinite(R) && std::isfinite(pwx) && std::isfinite(pwy)) Rs = R * (1.0 + 1e-5) + 1.0;
    wc.prune = Rs >= 0.0;
    // inside: the cell rectangle widened by M lies within thr of the world point (the proof is at scan_grid_impl)
    double thr = -1.0;
    if (min_ok && std::isfinite(pwx) && std::isfinite(pwy)) {
        const double t = ((double)fr + (double)min_add) * (1.0 - 1e-5) - 1.0;
        if (std::isfinite(t) && t > 0.0) thr = t;
    }
    const bool inject = scan_check_on() && scan_check_state().inject;
    const double CW = (double)CELL_W, CH = (double)CELL_H, M = 1e-2;
    for (i64 cx = wx0; cx <= wx1; cx++) {
        uint32_t km = 0, im = 0;
        const double lo = cx == 0 ? -INFINITY : (double)cx * CW;
        const double hi = cx == GRID_COLS - 1 ? INFINITY : (double)(cx + 1) * CW;
        const double ddx = pwx < lo ? lo - pwx : (pwx > hi ? pwx - hi : 0.0);
        const double rem = Rs * Rs - ddx * ddx;
        const bool col_out = Rs >= 0.0 && ddx > Rs;
        const bool col_inner = cx >= 1 && cx <= GRID_COLS - 2;
        const double ax = std::max(std::fabs((double)cx * CW - M - pwx), std::fabs((double)(cx + 1) * CW + M - pwx));
        for (i64 cy = wy0; cy <= wy1; cy++) {
            const double ylo = cy == 0 ? -INFINITY : (double)cy * CH;
            const double yup = cy == GRID_ROWS - 1 ? INFINITY : (double)(cy + 1) * CH;
            const double ddy = pwy < ylo ? ylo - pwy : (pwy > yup ? pwy - yup : 0.0);
            if (Rs >= 0.0 && !col_out && !(rem < 0.0 || ddy * ddy > rem)) km |= 1u << cy;
            if (col_inner && cy >= 1 && cy <= GRID_ROWS - 2) {
                const double ay =
                    std::max(std::fabs((double)cy * CH - M - pwy), std::fabs((double)(cy + 1) * CH + M - pwy));
                if (inject || (thr > 0.0 && ax * ax + ay * ay <= thr * thr)) im |= 1u << cy;
            }
        }
        wc.keep[cx] = run_span(km);
        wc.in[cx] = run_first(im);
    }
    wc.valid = true;
}

// a weapon slot's window for a scan from (x, y) with range r (built, or rebuilt when the key changed); nullptr when
// the scan cannot use one (infinite / negative / NaN range or a non-finite point: the uncached walk handles those)
static const WinCache* win_for(WinCache& wc, const Data& d, const Side& side, double x, double y, double r) {
    const float fr = (float)r;
    if (!(fr >= 0.0f) || std::isinf(fr) || !std::isfinite(x) || !std::isfinite(y)) return nullptr;
    float gox, goy;
    field_origin(side, &gox, &goy);
    if (!(wc.valid && wc.x == x && wc.y == y && wc.r == r && wc.gox == gox && wc.goy == goy))
        win_build(wc, d, side, x, y, r);
    return &wc;
}

// [fix-weapons2] engine.targeting.grid_window / scan_distance_grid: CBloonManager::GetFirstBloon(pos, r)
// @0x10010781c, GetFirstBloon() @0x10010837a (glob), GetLastBloon(pos, r) @0x100107be2. Cell lists in rebuild order,
// live BloonCompare_DistanceThenStrength @0x100109397 before the eligibility tests. Returns a bloon id or -1.
// [C4a] the scan with the eligibility as a predicate `ok(row)` (no state changes during a scan, so testing a row when
// the walk reaches it gives the same answers as a set built before the walk)
// [C4a] prune_r >= 0: `ok` includes the range test (dx^2 + dy^2 <= (f32(r) + hit_addon)^2 from (x, y)), so a cell
// whose rectangle lies farther than f32(r) + max |hit_addon| holds no eligible row and is skipped (the walk over the
// other cells, and so the pick, is unchanged). Only while no bloon moved since the build (rows sit in their cells).
// [C9-2] `win` (a weapon slot's WinCache for this x, y, r; prune_r == r): the window, the kept cells and the inside
// cells come from it instead of being computed per scan. Kept cells: the same circle test (with an addon bound >= the
// build's), a column's run of kept rows widened to a span, so the walk visits the same cells or a few more, each of
// which the reference walks anyway; dirty cells are walked as before. Inside cells: a clean cell (no moved row) whose
// rectangle widened by M = 0.01 lies within thr = (f32(r) + min addon) * (1 - 1e-5) - 1 of the world point; `ok_in`
// (ok without the range test) decides its rows. Why every such row passes the range test dd <= rr2: the row's build
// position B = (rec.x, rec.y) put it in the cell, and an interior cell is not clipped, so qx = f32(f32(B.x + gox) /
// CELL_W) has floor cx; then B.x + gox lies in [cx CELL_W, (cx + 1) CELL_W] up to 2 float32 roundings, i.e. within
// 2.4e-4 of it on this 504 x 384 grid (well inside M), and likewise in y. So the exact distance D from (f32(x),
// f32(y)) to B is <= thr < (f32(r) + a)(1 - 1e-5) for the row's addon a >= min addon. The float32 test computes
// dd <= D^2 (1 + 2^-24)^4 and rr2 >= (f32(r) + a)^2 (1 - 2^-24)^3, and (1 - 1e-5)^2 (1 + 2^-24)^4 < (1 - 2^-24)^3,
// so dd <= rr2. NaN / infinite positions clip to a border cell (never inside); a NaN or -inf addon in the bloon
// table disables inside cells (cell_addon_bounds)
template <class OK, class OKIN>
FS_INLINE static inline i64 scan_grid_impl(Ctx& c, Side& side, const OK& ok, const OKIN& ok_in, bool last, bool glob,
                                           double x, double y, double r, double prune_r = -1.0,
                                           const WinCache* win = nullptr) {
    Grid& g = get_grid(c.d, side);
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    // distance-to-end / RBE read when a row is compared, instead of a table over every row; the best's pair is kept
    const std::vector<float>& L = side.ms->lens;
    const i64 nl = (i64)L.size();
    float best_dd = 0.0f;
    i64 best_rb = 0;
    // [C4a] keys of grid index `pos`: the build's values while the row did not move since (the same numbers).
    // [C4b] decided per cell: a cell holding no moved row (grid_mark_moved) walks the records, the others read the
    // live values as the reference does
    const bool has_rec = g.rec.size() == g.rows.size();
    const bool any_moved = g.moved;
    const bool marks = !g.rkey.empty();
    const Grid::Rec* rec = g.rec.data();
    const u8* cmoved = marks ? g.cell_moved.data() : nullptr;
    auto cell_clean = [&](i64 k) FS_INLINE { return has_rec && (!any_moved || (marks && !cmoved[k])); };
    auto beats_live = [&](i64 a) FS_INLINE -> bool {  // beats(a, best) on the live values
        float da = L[clip_i(b.route[a], 0, nl - 1)] - b.distance[a], dq = best_dd;
        if (da == dq) return d.bloons[b.type_idx[a]].rbe > best_rb;
        return dq > da;
    };
    auto set_best_live = [&](i64 j) FS_INLINE {
        best_dd = L[clip_i(b.route[j], 0, nl - 1)] - b.distance[j];
        best_rb = d.bloons[b.type_idx[j]].rbe;
    };
    i64 wx0 = 0, wx1 = 0, wy0 = 0, wy1 = 0;
    if (!glob) {
        if (win) {
            wx0 = win->wx0;
            wx1 = win->wx1;
            wy0 = win->wy0;
            wy1 = win->wy1;
        } else {
            grid_window(side, x, y, r, &wx0, &wx1, &wy0, &wy1);
        }
    }
    const i64 ovk = GRID_COLS * GRID_ROWS;
    size_t ng = g.rows.size();
    const bool table = !g.cell_start.empty();
    const i64* cs = g.cell_start.data();
    size_t ncell = table ? (size_t)cs[ovk]
                         : (size_t)(std::lower_bound(g.keys.begin(), g.keys.end(), ovk) - g.keys.begin());
    i64 best = -1;
    // one cell's list (grid order), as the reference's walk over the cells in key order
    auto cell = [&](size_t lo, size_t hi, i64 k, bool inside) FS_INLINE {
        FS_COUNT(PR_CNT_CELLS, 1);
        if (cell_clean(k)) {
            // [C4b] a cell's rows are sorted by the keys of beats, so once a row fails to beat the best every later
            // row fails too: testing the keys before the alive flag (a dead row is skipped either way) breaks at the
            // same point as the reference's walk or picks nothing in both; `ok` tests alive itself
            for (size_t s = 0; s < hi - lo; s++) {
                size_t pos = last ? hi - 1 - s : lo + s;
                const Grid::Rec& rw = rec[pos];
                FS_COUNT(PR_CNT_ROWS, 1);
                if (best >= 0) {
                    bool beats = rw.d2e == best_dd ? rw.rbe > best_rb : best_dd > rw.d2e;
                    if (beats == last) {
                        if (glob) continue;
                        break;
                    }
                }
                if (inside ? ok_in(pos, rw.row) : ok(pos, rw.row)) {  // [C9-2] a clean inside cell: no range test
                    best = rw.row;
                    best_dd = rw.d2e;
                    best_rb = rw.rbe;
                    break;
                }
            }
            return;
        }
        for (size_t s = 0; s < hi - lo; s++) {
            size_t pos = last ? hi - 1 - s : lo + s;
            i64 j = g.rows[pos];
            FS_COUNT(PR_CNT_ROWS, 1);
            if (!b.alive[j]) continue;
            if (best >= 0 && beats_live(j) == last) {
                if (glob) continue;
                break;
            }
            if (ok(pos, j)) {
                best = j;
                set_best_live(j);
                break;
            }
        }
    };
    if (!table) {  // the reference's walk over the non-empty cells in key order
        size_t lo = 0;
        while (lo < ncell) {
            size_t hi = lo;
            while (hi < ncell && g.keys[hi] == g.keys[lo]) hi++;
            i64 k = g.keys[lo];
            i64 cx = k / GRID_ROWS, cy = k % GRID_ROWS;  // x_major
            if (glob || (cx >= wx0 && cx <= wx1 && cy >= wy0 && cy <= wy1))
                cell(lo, hi, k, win && !glob && ((run_mask(win->in[cx]) >> cy) & 1u));
            lo = hi;
        }
    } else if (glob) {
        // [C4a] the non-empty cells in key order, jumping from one cell's first row to the next (g.keys per row)
        for (size_t pos = 0; pos < ncell;) {
            const i64 k = g.keys[pos];
            size_t hi = (size_t)cs[k + 1];
            cell(pos, hi, k, false);
            pos = hi;
        }
    } else if (win) {
        // [C9-2] the slot's cached window: per column, the kept cells (dirty cells always walked, as below) and the
        // inside cells, in the same key order
        const bool prune = win->prune && has_rec && (!any_moved || marks);
        const i64* gkeys = g.keys.data();
        const u8* colm = marks ? g.col_moved.data() : nullptr;
        for (i64 cx = wx0; cx <= wx1; cx++) {
            const i64 kb = cx * GRID_ROWS;  // x_major
            size_t pos = (size_t)cs[kb + wy0], end = (size_t)cs[kb + wy1 + 1];
            if (pos >= end) continue;
            const uint32_t km = prune ? run_mask(win->keep[cx]) : 0xFFFFu;
            const uint32_t im = run_mask(win->in[cx]);
            const bool col_dirty = prune && any_moved && colm[cx];
            if (km == 0 && !col_dirty) continue;
            while (pos < end) {
                const i64 k = gkeys[pos];
                const size_t hi = (size_t)cs[k + 1];
                const i64 cy = k - kb;
                if (!((km >> cy) & 1u) && !(col_dirty && cmoved[k])) {
                    pos = hi;
                    continue;
                }
                cell(pos, hi, k, ((im >> cy) & 1u) != 0);
                pos = hi;
            }
        }
    } else {
        // [C4a] the circle of radius Rs around the world point: a conservative bound (1e-5 relative + 1 unit against
        // the float32 roundings of the range test, the cell keys and the world shift); a border cell also holds the
        // bloons beyond the grid edge (keys are clipped), so its rectangle extends to infinity on that side. A
        // column's window cells are consecutive keys: their rows are one range of the grid, walked cell by cell.
        // [C4b] only cells (columns) that hold no moved row are pruned: their rows still sit in their rectangles
        double Rs = -1.0, pwx = 0.0, pwy = 0.0;
        if (prune_r >= 0.0 && has_rec && (!any_moved || marks)) {
            const float fr = (float)prune_r;
            double R = (double)fr + (double)g.max_addon;
            float gox, goy;
            field_origin(side, &gox, &goy);
            pwx = (double)(float)x + (double)gox;
            pwy = (double)(float)y + (double)goy;
            if (fr >= 0.0f && std::isfinite(R) && std::isfinite(pwx) && std::isfinite(pwy)) Rs = R * (1.0 + 1e-5) + 1.0;
        }
        const double CW = (double)CELL_W, CH = (double)CELL_H;
        const i64* gkeys = g.keys.data();
        const u8* colm = marks ? g.col_moved.data() : nullptr;
        for (i64 cx = wx0; cx <= wx1; cx++) {
            const i64 kb = cx * GRID_ROWS;  // x_major
            size_t pos = (size_t)cs[kb + wy0], end = (size_t)cs[kb + wy1 + 1];
            if (pos >= end) continue;
            double rem = -1.0;
            bool col_dirty = false;
            if (Rs >= 0.0) {
                double lo = cx == 0 ? -INFINITY : (double)cx * CW, hi = cx == GRID_COLS - 1 ? INFINITY : (double)(cx + 1) * CW;
                double ddx = pwx < lo ? lo - pwx : (pwx > hi ? pwx - hi : 0.0);
                col_dirty = any_moved && colm[cx];
                if (ddx > Rs && !col_dirty) continue;
                rem = Rs * Rs - ddx * ddx;  // negative: every clean cell of the column is out of the circle
            }
            while (pos < end) {
                const i64 k = gkeys[pos];
                const size_t hi = (size_t)cs[k + 1];
                if (Rs >= 0.0 && !(col_dirty && cmoved[k])) {
                    const i64 cy = k - kb;
                    double lo = cy == 0 ? -INFINITY : (double)cy * CH, up = cy == GRID_ROWS - 1 ? INFINITY : (double)(cy + 1) * CH;
                    double ddy = pwy < lo ? lo - pwy : (pwy > up ? pwy - up : 0.0);
                    if (rem < 0.0 || ddy * ddy > rem) {
                        pos = hi;
                        continue;
                    }
                }
                cell(pos, hi, k, false);
                pos = hi;
            }
        }
    }
    const bool ov_clean = cell_clean(ovk) || ncell == ng;
    for (size_t s = 0; s < ng - ncell; s++) {
        size_t pos = last ? ng - 1 - s : ncell + s;
        i64 j = g.rows[pos];
        if (!b.alive[j]) continue;
        if (best >= 0) {
            bool beats;
            if (ov_clean) beats = rec[pos].d2e == best_dd ? rec[pos].rbe > best_rb : best_dd > rec[pos].d2e;
            else beats = beats_live(j);
            if (beats == last) continue;
        }
        if (ok(pos, j)) return b.id[j];
    }
    return best < 0 ? -1 : b.id[best];
}

i64 scan_distance_grid(Ctx& c, Side& side, const std::vector<i64>& elig, bool last, bool glob, double x, double y,
                       double r) {
    FS_PROF(PR_SCAN);
    Grid& g = get_grid(c.d, side);
    Scratch<u8> ok_s;
    std::vector<u8>& ok = *ok_s;
    ok.assign((size_t)g.n, 0);
    for (i64 i : elig) ok[(size_t)i] = 1;
    const Bloons& b = side.bloons;
    auto okf = [&](size_t, i64 j) { return b.alive[j] && ok[(size_t)j] != 0; };
    return scan_grid_impl(c, side, okf, okf, last, glob, x, y, r);
}

// engine.targeting.select_target (rows_in_range + apply_filter + find_target)
static i64 select_target_impl(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                              const Filter& flt, int mode, double ox, double oy, double facing, double arc,
                              WinCache* wc);

// [C4b] the TOWERS phase scans each weapon slot every tick, and a tower's slots often ask the same question in a row
// (same point, range, camo / underground, mode, no filter). select_target is a pure function of the bloons, the grid
// and its arguments, and inside process_towers the bloons change only through run_task / remove_tower (both bump
// c.task_epoch), so the previous answer stands while the epoch, the grid build and the tick are the same. Unknown
// modes (which report) are never memoised. [C9-2] `wc`: the asking weapon slot's window cache (fs_weapons.cpp), or
// nullptr; a cached and an uncached scan give the same answer, so the memo ignores it
i64 select_target(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok, const Filter& flt,
                  int mode, double ox, double oy, double facing, double arc, WinCache* wc) {
    const bool known = mode == K2::First || mode == K2::Last || is_global_mode(mode) || mode == K2::Strong ||
                       mode == K2::Close || mode == K2::AnyInRange || mode == K2::Arc || is_no_target_mode(mode);
    if (!c.scan_memo_on || !known)
        return select_target_impl(c, side, x, y, r, camo_ok, ug_ok, flt, mode, ox, oy, facing, arc, wc);
    const void* fk = flt.active ? (const void*)&flt : nullptr;
    const u64 build = side.grid.valid ? side.grid.build_id : 0;
    ScanMemo& m = c.memo;
    if (m.valid && m.side == &side && m.epoch == c.task_epoch && build != 0 && m.build == build && m.tick == c.tick &&
        m.flt == fk && m.x == x && m.y == y && m.r == r && m.ox == ox && m.oy == oy && m.facing == facing &&
        m.arc == arc && m.camo == camo_ok && m.ug == ug_ok && m.mode == mode)
        return m.result;
    const i64 res = select_target_impl(c, side, x, y, r, camo_ok, ug_ok, flt, mode, ox, oy, facing, arc, wc);
    m.valid = side.grid.valid;
    m.side = &side;
    m.flt = fk;
    m.epoch = c.task_epoch;
    m.build = side.grid.build_id;
    m.tick = c.tick;
    m.x = x; m.y = y; m.r = r; m.ox = ox; m.oy = oy; m.facing = facing; m.arc = arc;
    m.camo = camo_ok; m.ug = ug_ok; m.mode = mode;
    m.result = res;
    return res;
}

i64 select_target(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok, const Filter& flt,
                  int mode, double ox, double oy, double facing, double arc) {
    return select_target(c, side, x, y, r, camo_ok, ug_ok, flt, mode, ox, oy, facing, arc, nullptr);
}

// [C4a] the grid scan tests a row's eligibility (rows_in_range's tests + apply_filter) when it reaches the row, instead
// of building the eligible list first: the same predicate on the same state, so the same pick; an empty eligible list
// makes the scan find nothing (-1), as the reference's early return. [C9-2] `win`: the slot's window, or nullptr
static i64 scan_first_last(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                           const Filter& flt, int mode, bool glob, const WinCache* win) {
    const Bloons& b = side.bloons;
    {
        const Data& d = c.d;
        const float fx = (float)x, fy = (float)y;
        const bool no_range = std::isinf(r);
        const float fr = (float)r;
        const bool excl = !side.target_exclude_types.empty();
        Grid& g = get_grid(d, side);
        // [C4b] the build's records hold row i's live position unless it moved since (per-row marks)
        const bool has_rec = g.rec.size() == g.rows.size();
        const bool any_moved = g.moved;
        const bool marks = !g.rkey.empty();
        const u8* rmoved = marks ? g.rmoved.data() : nullptr;
        const Grid::Rec* rec = g.rec.data();
        auto elig = [&](size_t pos, i64 i) FS_INLINE -> bool {
            FS_COUNT(PR_CNT_ELIG, 1);
            if (!no_range && has_rec && (!any_moved || (marks && !rmoved[i]))) {
                // [C4b] the range test first, on the build's copies (equal to b.x / b.y / hit_addon while !moved);
                // the tests are pure, so their order does not change the answer
                const Grid::Rec& r = rec[pos];
                float dx = r.x - fx;
                float dy = r.y - fy;
                float dxx = dx * dx;
                float dyy = dy * dy;
                float dd = dxx + dyy;
                float rr = fr + r.addon;
                float rr2 = rr * rr;
                if (!(dd <= rr2)) { FS_COUNT(PR_FIND, 1); return false; }
                if (!b.alive[i] || b.popped[i]) return false;
                if (!camo_ok && b.camo[i]) return false;
                if (!ug_ok && b.underground[i]) return false;
                if (untouchable(b, i)) return false;
                if (excl && contains(side.target_exclude_types, (int)b.type_idx[i])) return false;
                if (flt.active && !filter_accepts(b, i, flt)) return false;
                return true;
            }
            if (!b.alive[i] || b.popped[i]) return false;
            if (!camo_ok && b.camo[i]) return false;
            if (!ug_ok && b.underground[i]) return false;
            if (untouchable(b, i)) return false;
            if (!no_range) {
                float dx = b.x[i] - fx;
                float dy = b.y[i] - fy;
                float dxx = dx * dx;
                float dyy = dy * dy;
                float dd = dxx + dyy;
                float rr = fr + d.bloons[b.type_idx[i]].hit_addon;
                float rr2 = rr * rr;
                if (!(dd <= rr2)) { FS_COUNT(PR_FIND, 1); return false; }
            }
            if (excl && contains(side.target_exclude_types, (int)b.type_idx[i])) return false;
            if (flt.active && !filter_accepts(b, i, flt)) return false;
            return true;
        };
        // [C9-2] a row of a clean inside cell: the same tests without the range test, which every such row passes
        // (scan_grid_impl); only called with a window, which needs a finite range
        auto elig_in = [&](size_t, i64 i) FS_INLINE -> bool {
            FS_COUNT(PR_CNT_ELIG, 1);
            if (!b.alive[i] || b.popped[i]) return false;
            if (!camo_ok && b.camo[i]) return false;
            if (!ug_ok && b.underground[i]) return false;
            if (untouchable(b, i)) return false;
            if (excl && contains(side.target_exclude_types, (int)b.type_idx[i])) return false;
            if (flt.active && !filter_accepts(b, i, flt)) return false;
            return true;
        };
        FS_PROF(PR_SCAN);
        return scan_grid_impl(c, side, elig, elig_in, mode == K2::Last, glob, x, y, r, no_range ? -1.0 : r, win);
    }
}

// [C9-2] BLOONSIM_SCAN_CHECK: the cached scan against the uncached one, then three random variants around it (point
// moved up to 40 units, range 0 / 1 / 300 or scaled 0.1x-3x, First or Last, camo / underground flipped), each with a
// fresh window and without one. Pure scans: nothing in the state changes
static void scan_check_case(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                            const Filter& flt, int mode, i64 res) {
    ScanCheck& s = scan_check_state();
    s.real++;
    s.cases++;
    if (scan_first_last(c, side, x, y, r, camo_ok, ug_ok, flt, mode, false, nullptr) != res) s.mismatches++;
    auto next = [&]() {  // splitmix64
        unsigned long long z = (s.rng += 0x9E3779B97F4A7C15ull);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
        return z ^ (z >> 31);
    };
    auto unit = [&]() { return (double)(next() >> 11) * (1.0 / 9007199254740992.0); };
    for (int v = 0; v < 3; v++) {
        const unsigned long long z = next();
        const double x2 = x + (unit() * 80.0 - 40.0), y2 = y + (unit() * 80.0 - 40.0);
        double r2;
        switch ((z >> 8) % 8) {
            case 0: r2 = 0.0; break;
            case 1: r2 = 1.0; break;
            case 2: r2 = 300.0; break;
            default: r2 = r * (0.1 + 2.9 * unit());
        }
        const int m2 = (z & 1) ? K2::Last : K2::First;
        const bool camo2 = ((z >> 1) & 1) ? !camo_ok : camo_ok, ug2 = ((z >> 2) & 1) ? !ug_ok : ug_ok;
        WinCache tmp;
        const WinCache* w2 = win_for(tmp, c.d, side, x2, y2, r2);
        if (!w2) continue;
        s.cases++;
        if (scan_first_last(c, side, x2, y2, r2, camo2, ug2, flt, m2, false, w2) !=
            scan_first_last(c, side, x2, y2, r2, camo2, ug2, flt, m2, false, nullptr))
            s.mismatches++;
    }
}

// engine.targeting.scan_strength_window: CBloonManager::GetStrongestBloon(pos, r) @0x100107fbe over the eligible rows
// `elig`: the RBE-sorted overflow list first (first eligible node, no compare), then the window cells x outer, y inner:
// a node beating the best by the live BloonCompare_StrengthThenDistance @0x100109525 and eligible becomes the best
// and ends the cell. Returns a bloon id or -1.
static i64 scan_strength_window(Ctx& c, Side& side, const std::vector<i64>& elig, double x, double y, double r) {
    Grid& g = get_grid(c.d, side);
    const Bloons& b = side.bloons;
    const Data& d = c.d;
    i64 n = g.n;
    if (g.rows.empty() || elig.empty()) return -1;
    Scratch<u8> ok_s;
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
    auto beats = [&](i64 a, i64 q) -> bool {  // BloonCompare_StrengthThenDistance(a, q)
        if (rb[(size_t)a] == rb[(size_t)q]) return dd[(size_t)q] > dd[(size_t)a];
        return rb[(size_t)a] > rb[(size_t)q];
    };
    std::vector<i64> seq;
    auto strength = [&](size_t lo, size_t hi) {  // stable: First order within equal RBE
        seq.assign(g.rows.begin() + (long)lo, g.rows.begin() + (long)hi);
        std::stable_sort(seq.begin(), seq.end(), [&](i64 a, i64 q) { return rb[(size_t)a] > rb[(size_t)q]; });
    };
    const i64 ovk = GRID_COLS * GRID_ROWS;
    size_t ng = g.rows.size();
    auto kb = g.keys.begin();
    size_t ncell = (size_t)(std::lower_bound(kb, g.keys.end(), ovk) - kb);
    i64 best = -1;
    strength(ncell, ng);
    for (i64 j : seq)
        if (b.alive[j] && ok[(size_t)j]) { best = j; break; }
    i64 wx0, wx1, wy0, wy1;
    grid_window(side, x, y, r, &wx0, &wx1, &wy0, &wy1);
    for (i64 cx = wx0; cx <= wx1; cx++)
        for (i64 cy = wy0; cy <= wy1; cy++) {
            const i64 k = cx * GRID_ROWS + cy;  // x_major
            size_t lo = (size_t)(std::lower_bound(kb, kb + (long)ncell, k) - kb);
            size_t hi = (size_t)(std::upper_bound(kb, kb + (long)ncell, k) - kb);
            strength(lo, hi);
            for (i64 j : seq)
                if (b.alive[j] && (best < 0 || beats(j, best)) && ok[(size_t)j]) { best = j; break; }
        }
    return best < 0 ? -1 : b.id[best];
}

static i64 select_target_impl(Ctx& c, Side& side, double x, double y, double r, bool camo_ok, bool ug_ok,
                              const Filter& flt, int mode, double ox, double oy, double facing, double arc,
                              WinCache* wc) {
    FS_PROF(PR_SELECT);
    const Bloons& b = side.bloons;
    if ((mode == K2::First || mode == K2::Last || is_global_mode(mode)) && ox == x && oy == y) {
        const bool glob = is_global_mode(mode) || (mode == K2::First && std::isinf(r));
        const WinCache* win = (wc && !glob) ? win_for(*wc, c.d, side, x, y, r) : nullptr;  // [C9-2]
        const i64 res = scan_first_last(c, side, x, y, r, camo_ok, ug_ok, flt, mode, glob, win);
        if (win && scan_check_on()) scan_check_case(c, side, x, y, r, camo_ok, ug_ok, flt, mode, res);
        return res;
    }
    Scratch<i64> rows_s;
    std::vector<i64>& rows = *rows_s;
    rows_in_range(c.d, side, x, y, r, camo_ok, ug_ok, &rows);
    if (!side.target_exclude_types.empty() || flt.active) {
        size_t w = 0;  // in-place filter (order kept)
        for (size_t k = 0; k < rows.size(); k++) {
            i64 i = rows[k];
            if (!side.target_exclude_types.empty() &&
                contains(side.target_exclude_types, (int)b.type_idx[i]))
                continue;
            if (flt.active && !filter_accepts(b, i, flt)) continue;
            rows[w++] = i;
        }
        rows.resize(w);
    }
    if (mode == K2::Strong) return scan_strength_window(c, side, rows, x, y, r);
    return find_target(c, side, rows, mode, ox, oy, facing, arc);
}

}  // namespace fs
