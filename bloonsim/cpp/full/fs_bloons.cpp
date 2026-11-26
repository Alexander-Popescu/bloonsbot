// BLOONS phase: engine.bloons.process_bloons, add_bloon, pops (MultiLayerDamage / RBEDamage overkill), regrow, leaks.
// The status seams (tick_statuses, regrow_rate, on_pop / on_regrow / on_delete, remove_on_pop) are fs_status.cpp.
#include "fs.h"
#include "fs_decl.h"

namespace fs {

constexpr i64 BF_LOCKED = 0x1, BF_NOMOVE = 0x4;
constexpr i64 HIT_MEMORY_RING = 20, MOAB_ANCESTOR_RING = 16;
constexpr float REGROW_INTERVAL = 3.0f;

// global dict-insertion counter (only the relative order within one State matters). [C4a] atomic: Sims ticking in
// parallel threads draw distinct, per-thread increasing stamps, so every State's insertion order stays exact
std::atomic<u64> g_stamp{0};
inline u64 stamp() { return g_stamp.fetch_add(1, std::memory_order_relaxed) + 1; }

// ------------------------------------------------------------------------------------------------------------
// Bloons storage
// ------------------------------------------------------------------------------------------------------------

template <class T>
static void sp_resize(Sparse<T>& s, i64 m) {
    s.st.resize(m, 0);
    s.v.resize(m);
}

void Bloons::resize(i64 m) {
    id.resize(m); alive.resize(m); popped.resize(m); type_idx.resize(m); spawned_type_idx.resize(m);
    health.resize(m); max_health.resize(m); route.resize(m); distance.resize(m); x.resize(m); y.resize(m);
    camo.resize(m); regrow.resize(m); regrow_timer.resize(m); sent.resize(m); natural.resize(m);
    underground.resize(m); spawn_round.resize(m); freeplay.resize(m);
    sp_resize(statuses, m); sp_resize(hit_ring, m); sp_resize(moab_ancestors, m); sp_resize(overflow, m);
    sp_resize(last_damage_type, m); sp_resize(engine_flags, m); sp_resize(regrow_history, m);
    sp_resize(ug_hold, m);  // [ug-hold]
    sp_resize(upgrade_to, m);  // [pw-bloon]
    purged.resize(m, 0);
}

template <class T>
static void sp_move(Sparse<T>& s, i64 to, i64 from) {
    s.st[to] = s.st[from];
    if (s.st[from]) s.v[to] = std::move(s.v[from]);
    else s.v[to] = T();
}

// BloonTable.compact: stable removal of dead rows (the sparse dicts drop the dead ids)
FS_SPLIT static void compact(Bloons& b) {
    if (b.n == 0) return;
    i64 first = -1;
    for (i64 i = 0; i < b.n; i++)
        if (!b.alive[i]) { first = i; break; }
    if (first < 0) return;
    // [C9-1] timed by the caller (purge_dead), which runs it when the purged rows pass the threshold
    // [C4a] column by column: row first + k takes the k-th live row after `first` (the same moves as a row-by-row
    // pass, every column independent; sources always lie at or after their destination)
    Scratch<i64> src_s, run_s;
    std::vector<i64>& src = *src_s;
    std::vector<i64>& runs = *run_s;  // [C4b] (start, length) of each span of live rows after `first`
    const u8* alv = b.alive.data();
    for (i64 i = first; i < b.n;) {
        if (!alv[i]) { i++; continue; }
        const i64 s0 = i;
        while (i < b.n && alv[i]) src.push_back(i++);
        runs.push_back(s0);
        runs.push_back(i - s0);
    }
    const size_t m = src.size();
    const i64* sp = src.data();
    // [C4b] few long spans (a few pops per tick): one memmove per span of a trivially copyable column; many short
    // spans: row by row. The same moves either way (sources at or after their destination, spans in order)
    const size_t nruns = runs.size() / 2;
    const bool by_runs = nruns * 8 <= m;
    auto col = [&](auto& v) FS_INLINE {
        auto* p = v.data();
        if (by_runs) {
            i64 d = first;
            for (size_t q = 0; q < nruns; q++) {
                const i64 s0 = runs[2 * q], len = runs[2 * q + 1];
                if (d != s0) std::memmove((void*)(p + d), (const void*)(p + s0), (size_t)len * sizeof(*p));
                d += len;
            }
            return;
        }
        for (size_t k = 0; k < m; k++) p[first + (i64)k] = std::move(p[sp[k]]);
    };
    col(b.id); col(b.alive); col(b.popped); col(b.type_idx); col(b.spawned_type_idx); col(b.health);
    col(b.max_health); col(b.route); col(b.distance); col(b.x); col(b.y); col(b.camo); col(b.regrow);
    col(b.regrow_timer); col(b.sent); col(b.natural); col(b.underground); col(b.spawn_round); col(b.freeplay);
    auto spc = [&](auto& s) {
        if (!s.any) {  // nothing present: the stamps are all 0 and the values default (sp_move would keep them so)
            return;
        }
        // [C9-1] sp_move, without building and destroying a default list for a slot that is already empty (the
        // usual case: an absent entry holds an empty list); the values are the same
        u64* st = s.st.data();
        auto* v = s.v.data();
        for (size_t k = 0; k < m; k++) {
            const i64 to = first + (i64)k, from = sp[k];
            const u64 sf = st[from];
            st[to] = sf;
            if (sf) v[to] = std::move(v[from]);
            else if (!v[to].empty()) v[to].clear();
        }
    };
    // [C4b] trivially copyable sparse columns: the stamps and values moved as dense columns, then the absent entries
    // reset to the default value (sp_move's reset)
    auto spc_triv = [&](auto& s) {
        if (!s.any) return;
        col(s.st);
        col(s.v);
        using T = typename std::remove_reference<decltype(s.v[0])>::type;
        for (size_t k = 0; k < m; k++)
            if (!s.st[first + (i64)k]) s.v[first + (i64)k] = T();
    };
    spc(b.statuses); spc(b.hit_ring); spc(b.moab_ancestors); spc_triv(b.overflow); spc_triv(b.last_damage_type);
    spc_triv(b.engine_flags); spc(b.regrow_history); spc_triv(b.ug_hold); spc_triv(b.upgrade_to);
    i64 w = first + (i64)m;
    b.resize(w);
    b.n = w;
    // [C9-1] every dead row is gone: the purge marks with them
    if (w > 0) std::memset(b.purged.data(), 0, (size_t)w);
    b.n_purged = 0;
    // [C10-2] every row is live again, in row order
    b.live.resize((size_t)w);
    for (i64 i = 0; i < w; i++) b.live[(size_t)i] = i;
    b.row_epoch = Bloons::new_row_epoch();  // [C10-3] the row indices changed: the grid's previous order is void
}

// [C9-1] drop a dead row's sparse entries as BloonTable.compact does (the dicts lose the dead ids); the value reset
// to the default as sp_move leaves an absent entry
template <class T>
FS_INLINE static inline void sp_drop(Sparse<T>& s, i64 i) {
    if (s.st[i]) {
        s.st[i] = 0;
        s.v[i] = T();
    }
}

// [C10-2] the real compaction runs when the purged rows pass half the table or this many rows (C9-1: a quarter or
// 64; the purged rows no longer cost the per-row passes, only the row space of the per-row scratch arrays).
// Measured 64 / 128 / 256 (PERFORMANCE 10.17)
static const i64 COMPACT_ROWS = 256;

// [C9-1] lazy compaction, at the point where BloonTable.compact runs (the start of the side's BLOONS phase). The
// dead rows not yet purged are marked purged and lose their sparse entries: from here on no reader sees them (row_of,
// the grid build, the export, the observation, the counts), which is the reference's table after its compaction.
// The column move (compact above) runs only when the purged rows reach half the table or COMPACT_ROWS rows. Why the
// digest cannot change: the reference's compaction is a stable filter, and every C++ comparison between rows is
// relative (the grid's row tie-break, append order, row_of by ascending id), never on an absolute index
FS_SPLIT static void purge_dead(Bloons& b) {
    const i64 n = b.n;
    const i64 nl = (i64)b.live.size();
    if (nl == 0) return;
    const u8* alv = b.alive.data();
    u8* pg = b.purged.data();
    // [C10-2] the dead rows not yet purged are the dead rows of the live-row list; one branch-free pass splits it into
    // the rows that stay live (written back in place, ascending) and the fresh dead rows (ascending)
    Scratch<i64> fresh_s;
    std::vector<i64>& fresh = *fresh_s;
    fresh.resize((size_t)nl);
    i64* lv = b.live.data();
    i64* fr = fresh.data();
    i64 w = 0, f = 0;
    for (i64 t = 0; t < nl; t++) {
        const i64 r = lv[t];
        const i64 a = alv[r] != 0;
        lv[w] = r;
        fr[f] = r;
        w += a;
        f += a ^ 1;
    }
    if (f == 0) return;  // nothing written: w == t at every step
    fresh.resize((size_t)f);
    FS_PROF(PR_COMPACT);
    const i64 np = b.n_purged + f;
    if (np * 2 > n || np > COMPACT_ROWS) {
        compact(b);  // rebuilds the live-row list
        return;
    }
    b.live.resize((size_t)w);
    const bool st_any = b.statuses.any, hr_any = b.hit_ring.any, ma_any = b.moab_ancestors.any;
    const bool ov_any = b.overflow.any, ld_any = b.last_damage_type.any, ef_any = b.engine_flags.any;
    const bool rh_any = b.regrow_history.any, uh_any = b.ug_hold.any;
    for (i64 i : fresh) {
        pg[i] = 1;
        if (st_any) sp_drop(b.statuses, i);
        if (hr_any) sp_drop(b.hit_ring, i);
        if (ma_any) sp_drop(b.moab_ancestors, i);
        if (ov_any) sp_drop(b.overflow, i);
        if (ld_any) sp_drop(b.last_damage_type, i);
        if (ef_any) sp_drop(b.engine_flags, i);
        if (rh_any) sp_drop(b.regrow_history, i);
        if (uh_any) sp_drop(b.ug_hold, i);
        if (b.upgrade_to.any) sp_drop(b.upgrade_to, i);
    }
    b.n_purged = np;
}

// A row to append (BloonTable.append_rows), with its sparse entries (already stamped when the Python reference
// inserted them into the dicts, possibly before the row existed).
struct NewRow {
    i64 id = 0;
    bool alive = true, popped = false;
    i64 type_idx = 0, spawned = 0;
    float health = 0, max_health = 0;
    i64 route = 0;
    float distance = 0, x = 0, y = 0;
    bool camo = false, regrow = false;
    float regrow_timer = 0;
    bool sent = false, natural = false, underground = false;
    i64 spawn_round = 0;
    bool freeplay = false;
    u64 st_statuses = 0, st_ring = 0, st_anc = 0, st_ovf = 0, st_ldt = 0, st_ef = 0, st_hist = 0, st_ugh = 0;
    u64 st_up = 0;
    std::vector<StatusInst> statuses;
    std::vector<i64> ring, anc, hist;
    double ovf = 0;
    int ldt = -1;
    i64 ef = 0;
    UgHold ugh;  // [ug-hold]
    UpgradeTo up;  // [pw-bloon]
};

// row i = b.n, the columns already at least i + 1 long (append_row / flush resize)
static void fill_row(Bloons& b, NewRow& r) {
    i64 i = b.n;
    b.n = i + 1;
    b.live.push_back(i);  // [C10-2] a new row is live (the highest index: the list stays ascending)
    b.id[i] = r.id; b.alive[i] = r.alive; b.popped[i] = r.popped; b.type_idx[i] = r.type_idx;
    b.spawned_type_idx[i] = r.spawned; b.health[i] = r.health; b.max_health[i] = r.max_health; b.route[i] = r.route;
    b.distance[i] = r.distance; b.x[i] = r.x; b.y[i] = r.y; b.camo[i] = r.camo; b.regrow[i] = r.regrow;
    b.regrow_timer[i] = r.regrow_timer; b.sent[i] = r.sent; b.natural[i] = r.natural; b.underground[i] = r.underground;
    b.spawn_round[i] = r.spawn_round; b.freeplay[i] = r.freeplay;
    if (r.st_statuses) { b.statuses.st[i] = r.st_statuses; b.statuses.v[i] = std::move(r.statuses); b.statuses.any = true; }
    if (r.st_ring) { b.hit_ring.st[i] = r.st_ring; b.hit_ring.v[i] = std::move(r.ring); b.hit_ring.any = true; }
    if (r.st_anc) { b.moab_ancestors.st[i] = r.st_anc; b.moab_ancestors.v[i] = std::move(r.anc); b.moab_ancestors.any = true; }
    if (r.st_ovf) { b.overflow.st[i] = r.st_ovf; b.overflow.v[i] = r.ovf; b.overflow.any = true; }
    if (r.st_ldt) { b.last_damage_type.st[i] = r.st_ldt; b.last_damage_type.v[i] = r.ldt; b.last_damage_type.any = true; }
    if (r.st_ef) { b.engine_flags.st[i] = r.st_ef; b.engine_flags.v[i] = r.ef; b.engine_flags.any = true; }
    if (r.st_hist) { b.regrow_history.st[i] = r.st_hist; b.regrow_history.v[i] = std::move(r.hist); b.regrow_history.any = true; }
    if (r.st_ugh) { b.ug_hold.st[i] = r.st_ugh; b.ug_hold.v[i] = r.ugh; b.ug_hold.any = true; }
    if (r.st_up) { b.upgrade_to.st[i] = r.st_up; b.upgrade_to.v[i] = r.up; b.upgrade_to.any = true; }
}

static void append_row(Bloons& b, NewRow& r) {
    b.resize(b.n + 1);
    fill_row(b, r);
}

// [C4a] one resize of every column for the whole batch (the rows are written in order, as append_row would)
FS_SPLIT static void flush(Bloons& b, std::vector<NewRow>& pending) {
    if (pending.empty()) return;
    b.resize(b.n + (i64)pending.size());
    for (auto& r : pending) fill_row(b, r);
    pending.clear();
}

// ------------------------------------------------------------------------------------------------------------
// routes
// ------------------------------------------------------------------------------------------------------------

void Route::build_bucket() {
    bucket.clear();
    size_t n = cum.size();
    if (n < 2) return;
    for (size_t i = 0; i < n; i++) {
        if (!std::isfinite(cum[i])) return;
        if (i && cum[i] < cum[i - 1]) return;
    }
    if (!(cum[n - 1] >= 0.0f) || cum[n - 1] > 1e7f) return;
    size_t nb = (size_t)(cum[n - 1] / ROUTE_BUCKET_W) + 2;
    bucket.resize(nb);
    for (size_t b = 0; b < nb; b++) {
        float v = (float)b * ROUTE_BUCKET_W;
        i64 k = (i64)(std::upper_bound(cum.begin(), cum.end(), v) - cum.begin()) - 1;
        bucket[b] = (int)(k < 0 ? 0 : k);
    }
}

// RuntimeRoute.point_at: position_at + underground_mask at one distance (float32, numpy semantics). [C4b] inlined
// into the bloon move loop (route_point_inl), the exported route_point calls it
FS_INLINE static inline void route_point_inl(const Route& r, float d, float* ox, float* oy, bool* ug) {
    size_t n = r.cum.size();
    if (n == 0) { *ox = 0.0f; *oy = 0.0f; }
    else if (n == 1) { *ox = r.xs[0] - r.ox; *oy = r.ys[0] - r.oy; }
    else {
        float dc = np_min(np_max(d, 0.0f), r.cum[n - 1]);
        i64 k;
        if (std::isnan(dc)) k = (i64)n - 1;
        else if (!r.bucket.empty()) {
            // [C4a] the same index as the searchsorted below: start at a lower bound (the bucket of a distance at
            // least one bucket below dc), walk to the last cum <= dc (cum sorted and finite, dc finite)
            i64 b = (i64)(dc / ROUTE_BUCKET_W) - 1;
            if (b < 0) b = 0;
            if (b >= (i64)r.bucket.size()) b = (i64)r.bucket.size() - 1;
            k = r.bucket[(size_t)b];
            const float* cum = r.cum.data();
            while (k + 1 < (i64)n && !(dc < cum[k + 1])) k++;
        }
        else k = (i64)(std::upper_bound(r.cum.begin(), r.cum.end(), dc, [](float v, float e) { return lt_nan_last(v, e); }) -
                       r.cum.begin()) - 1;
        if (k < 0) k = 0;
        if (k > (i64)n - 2) k = (i64)n - 2;
        float c0 = r.cum[k];
        float seg = r.cum[k + 1] - c0;
        float t = (seg > 0.0f) ? (dc - c0) / seg : 0.0f;
        float x0 = r.xs[k], y0 = r.ys[k], x1 = r.xs[k + 1], y1 = r.ys[k + 1];
        float dxs = x1 - x0, dys = y1 - y0;
        float px = dxs * t, py = dys * t;
        float wx = x0 + px, wy = y0 + py;  // world (the game's arithmetic), then exactly back to side-local
        *ox = wx - r.ox;
        *oy = wy - r.oy;
    }
    if (ug) {
        bool out = false;
        if (r.ug_left_open) {
            for (auto& iv : r.ug) out = out || (d > iv.first && d <= iv.second);
        } else {
            for (auto& iv : r.ug) out = out || (d >= iv.first && d < iv.second);
        }
        *ug = out;
    }
}
void route_point(const Route& r, float d, float* ox, float* oy, bool* ug) { route_point_inl(r, d, ox, oy, ug); }

// ------------------------------------------------------------------------------------------------------------
// speed / health
// ------------------------------------------------------------------------------------------------------------

float bloon_speed(const Data& d, int ti, i64 rnd) {
    const Rules& r = d.rules;
    const BloonType& bt = d.bloons[ti];
    double ramp = f32(1.0 + f32(f32((double)(rnd - r.difficulty_bloon_speed_round)) *
                                f32(r.difficulty_bloon_speed_increase_per_round)));
    double mx = 1.0 >= ramp ? 1.0 : ramp;  // Python max(1.0, ramp) (first maximal)
    if (std::isnan(ramp)) mx = 1.0;
    double mod = f32(mx * f32(r.speed_modifier));
    return F(f32(bt.base_speed) * f32(f32(bt.speed_mult) + mod));
}

const std::vector<float>& Data::speed_table(i64 round) const {
    auto it = speed_by_round.find(round);
    if (it != speed_by_round.end()) return it->second;
    std::vector<float> v(bloons.size());
    for (size_t i = 0; i < bloons.size(); i++) v[i] = bloon_speed(*this, (int)i, round);
    return speed_by_round.emplace(round, std::move(v)).first->second;
}

static double late_speed_factor(i64 rnd) {
    double v = f32(f32(f32((double)rnd - 85.0) / f32(115.0)) * f32(6.6));
    return 1.0 >= v ? 1.0 : v;  // max(1.0, v)
}

double initial_health(const Data& d, int ti, i64 rnd, bool sent, bool freeplay) {
    const Rules& r = d.rules;
    const BloonType& bt = d.bloons[ti];
    // CBloonFactory::Instantiate: InitialHealth x GetBloonInitialHealthModifier (round factor for MOAB-class, then the
    // per-type map for any type); CBloonManager::Add halves a sent MOAB-class bloon (bloons.initial_health)
    double m = 1.0;
    if (bt.is_moab) {
        i64 over = rnd - r.difficulty_moab_health_round;
        if (over > 0) m = f32(1.0 + f32(f32((double)over) * f32(r.difficulty_moab_health_increase_per_round)));
    }
    if (bt.has_health_mod) m = f32(m * f32(bt.health_mod));
    double h = f32(f32(bt.initial_health) * m);
    if (bt.is_moab && sent && rnd < r.difficulty_moab_full_strength_round) h = f32(h * 0.5);
    if (freeplay && ti == d.ceramic_idx) h = f32(38.0);
    return h;
}

// engine.bloons.sprite_scene / sprite_bounds (the scene's bounds already scaled in static.py)
static const SpriteScene* sprite_bounds(const Data& d, int ti, double health, double max_health) {
    const BloonType& bt = d.bloons[ti];
    if (bt.has_sprite_file) return bt.sprite_file.known ? &bt.sprite_file : nullptr;
    if (bt.levels.empty()) return nullptr;
    double ih = bt.initial_health;
    i64 h;
    double m;
    if (health >= max_health) { h = py_int(ih); m = 1.0; }
    else { h = py_int(health); m = ih > 0 ? f32(max_health / ih) : 1.0; }
    // cands = [(int(f32(thr * m)), name)]; max(below) else min(cands) (tuples: int, then name)
    const SpriteScene* best = nullptr;
    i64 best_v = 0;
    bool have_below = false;
    for (auto& lv : bt.levels) {
        i64 v = py_int(f32(lv.first * m));
        bool below = v <= h;
        if (below) {
            if (!have_below || v > best_v || (v == best_v && str_of(lv.second.name) > str_of(best->name))) {
                best = &lv.second; best_v = v; have_below = true;
            }
        }
    }
    if (!have_below) {
        for (auto& lv : bt.levels) {
            i64 v = py_int(f32(lv.first * m));
            if (!best || v < best_v || (v == best_v && str_of(lv.second.name) < str_of(best->name))) {
                best = &lv.second; best_v = v;
            }
        }
    }
    return (best && best->known) ? best : nullptr;
}

// engine.bloons.child_spacing (default rule)
static double child_spacing(Ctx& c, int ti, double x, double health, double max_health) {
    const SpriteScene* bb = sprite_bounds(c.d, ti, health, max_health);
    if (!bb) {
        c.report(K::unknown, intern("child_spacing_px"));
        return 0.0;
    }
    double s = f32(f32(f32(x + bb->b[2]) - f32(x + bb->b[0])) * 0.5);
    return 20.0 <= s ? 20.0 : s;
}

// engine.bloons.true_rbe (unsigned)
static i64 true_rbe(const Data& d, int ti, double max_health) {
    const BloonType& bt = d.bloons[ti];
    return (i64)((u64)(bt.rbe - py_int(bt.initial_health) + py_int(max_health)) & 0xFFFFFFFFull);
}

// ------------------------------------------------------------------------------------------------------------
// spawn pattern, add_bloon
// ------------------------------------------------------------------------------------------------------------

static i64 natural_spawn_node(Side& side) {
    const MapSide& m = *side.ms;
    if (!m.spawn_pattern.empty()) {
        const auto& inner = m.spawn_pattern[side.round.pattern_round % (i64)m.spawn_pattern.size()];
        return m.spawn_nodes[inner[side.round.pattern_pos % (i64)inner.size()]];
    }
    return m.spawn_nodes[0];
}

static void advance_pattern(Side& side) {
    const MapSide& m = *side.ms;
    if (!m.spawn_pattern.empty()) {
        const auto& inner = m.spawn_pattern[side.round.pattern_round % (i64)m.spawn_pattern.size()];
        side.round.pattern_pos = (side.round.pattern_pos + 1) % (i64)inner.size();
    }
}

void reset_pattern_on_round_end(Side& side) {
    const MapSide& m = *side.ms;
    if (!m.spawn_pattern.empty()) {
        side.round.pattern_round = (side.round.round + 1) % (i64)m.spawn_pattern.size();
        side.round.pattern_pos = 0;
    }
}

i64 add_bloon(Ctx& c, Side& side, int type_name, bool sent, bool camo, bool regrow) {
    const Data& d = c.d;
    int ti = d.type_of(type_name);
    const BloonType& bt = d.bloons[ti];
    i64 rnd = side.round.round;
    i64 node = sent ? side.ms->send_node : natural_spawn_node(side);
    advance_pattern(side);
    bool fp = rnd > d.rules.target_round;  // freeplay_status_on_sent (True)
    double health = initial_health(d, ti, rnd, sent, fp);
    camo = camo && !bt.camo_immune;
    regrow = regrow && !bt.regen_immune;
    i64 bid = c.s.new_id();
    std::vector<StatusInst> statuses;
    bool upgraded = false;
    UpgradeTo up;
    if (!side.spawn_modifiers.empty()) {
        // [pw-bloon] the CBloonManager::Add modifier loop: filter, persists, rank-up, health, speed / visual statuses;
        // the rank-up is the pending +0x288 (engine.bloons.add_bloon: the bloon spawns as its own type)
        double h0 = health;
        int nti = pw_apply_at_spawn(c, side, ti, sent, &health, &statuses);
        upgraded = nti != ti;
        if (upgraded) {
            up.ti = nti;
            up.health = F(health);
            health = h0;
        }
    }
    const Route* r = side.ms->route(node);
    float x, y;
    bool ug_here;
    route_point(*r, 0.0f, &x, &y, &ug_here);
    NewRow nr;
    nr.id = bid; nr.type_idx = ti; nr.spawned = ti; nr.health = F(health); nr.max_health = F(health);
    nr.route = node; nr.distance = 0.0f; nr.x = x; nr.y = y; nr.camo = camo; nr.regrow = regrow;
    nr.sent = sent; nr.natural = !sent; nr.underground = d.bloons[ti].can_ug && ug_here; nr.spawn_round = rnd;
    nr.freeplay = fp;
    if (!statuses.empty()) { nr.st_statuses = stamp(); nr.statuses = std::move(statuses); }
    if (upgraded) { nr.st_up = stamp(); nr.up = up; }
    // [RE-BLOONS] CRegenStatusEffect::Apply pushes the current type; [pw-bloon] a spawn-modifier rank-up empties it
    if (regrow) {
        nr.st_hist = stamp();
        if (upgraded) nr.hist.clear();
        else nr.hist = {ti};
    }
    append_row(side.bloons, nr);
    if (!sent) side.round.natural_alive += 1;
    side.stats.bump_int(K::spawned, 1);
    // [package 3] CBloonManager::Add sends CBloonSpawnedEvent last (engine.tasks.special.on_bloon_spawned; [package 8]
    // the "status_on_spawn" power tasks in the same subscription list)
    if (!side.tasks.empty() || !side.pending_tasks.empty()) on_bloon_spawned(c, side, bid);
    return bid;
}

// ------------------------------------------------------------------------------------------------------------
// leak / pop / regrow
// ------------------------------------------------------------------------------------------------------------

static void leave_natural_list(Side& side, i64 row) {
    if (side.bloons.natural[row]) {
        side.bloons.natural[row] = 0;
        side.round.natural_alive -= 1;
    }
}

// [misdir] engine.tasks.special._transfer_bloon (CTransferGameTask::TransferGame @0x1006164f4, then
// CBloonManager::Add(b, false, false) @0x100109612 on the other field): off `src` (its natural list), on `dst` with a new
// id at distance 0 of its natural path (pattern rotation, natural spawn modifiers without the rank increase, the
// natural list, CBloonSpawnedEvent), the screen point kept; the sparse entries go with it (ug_hold dropped)
i64 transfer_bloon(Ctx& c, Side& src, i64 row, Side& dst, double wx, double wy, double* ax, double* ay) {
    const Data& d = c.d;
    Bloons& b = src.bloons;
    b.alive[row] = 0;
    leave_natural_list(src, row);
    i64 node = natural_spawn_node(dst);
    advance_pattern(dst);
    i64 nid = c.s.new_id();
    int ti = (int)b.type_idx[row];
    double health = b.health[row], mx = b.max_health[row];
    std::vector<StatusInst> sts;
    if (b.statuses.st[row]) sts = std::move(b.statuses.v[row]);
    b.statuses.st[row] = 0;
    b.statuses.v[row].clear();
    if (!dst.spawn_modifiers.empty()) {
        double h2 = mx;
        std::vector<StatusInst> nw;
        pw_apply_at_spawn(c, dst, ti, false, &h2, &nw, false);
        if (h2 != mx) health = mx = h2;  // HealthMultiplier: health = max health
        for (auto& s : nw) {
            bool have = false;
            for (auto& e : sts)
                if (e.bit == s.bit) have = true;
            if (!have) sts.push_back(std::move(s));  // AddStatusEffect refresh 0
        }
    }
    const Route* r = dst.ms->route(node);
    float lx, ly;
    bool ug_here;
    route_point(*r, 0.0f, &lx, &ly, &ug_here);
    float ox, oy;
    field_origin(dst, &ox, &oy);
    NewRow nr;
    nr.id = nid; nr.type_idx = ti; nr.spawned = b.spawned_type_idx[row]; nr.health = F(health); nr.max_health = F(mx);
    nr.route = node; nr.distance = 0.0f; nr.x = F(f32(wx - (double)ox)); nr.y = F(f32(wy - (double)oy));
    nr.camo = b.camo[row]; nr.regrow = b.regrow[row]; nr.regrow_timer = b.regrow_timer[row];
    nr.sent = false; nr.natural = true; nr.underground = d.bloons[ti].can_ug && ug_here;
    nr.spawn_round = b.spawn_round[row]; nr.freeplay = b.freeplay[row];
    if (!sts.empty()) { nr.st_statuses = stamp(); nr.statuses = std::move(sts); }
    if (b.hit_ring.st[row]) { nr.st_ring = stamp(); nr.ring = std::move(b.hit_ring.v[row]); }
    if (b.moab_ancestors.st[row]) { nr.st_anc = stamp(); nr.anc = std::move(b.moab_ancestors.v[row]); }
    if (b.overflow.st[row]) { nr.st_ovf = stamp(); nr.ovf = b.overflow.v[row]; }
    if (b.last_damage_type.st[row]) { nr.st_ldt = stamp(); nr.ldt = b.last_damage_type.v[row]; }
    if (b.engine_flags.st[row]) { nr.st_ef = stamp(); nr.ef = b.engine_flags.v[row]; }
    if (b.regrow_history.st[row]) { nr.st_hist = stamp(); nr.hist = std::move(b.regrow_history.v[row]); }
    sp_drop(b.hit_ring, row); sp_drop(b.moab_ancestors, row); sp_drop(b.overflow, row);
    sp_drop(b.last_damage_type, row); sp_drop(b.engine_flags, row); sp_drop(b.regrow_history, row);
    sp_drop(b.ug_hold, row); sp_drop(b.upgrade_to, row);
    append_row(dst.bloons, nr);
    dst.round.natural_alive += 1;
    if (!dst.tasks.empty() || !dst.pending_tasks.empty()) on_bloon_spawned(c, dst, nid);
    *ax = (double)r->xs[0];
    *ay = (double)r->ys[0];
    return nid;
}

static void do_leak(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    i64 ti = b.type_idx[row];
    i64 rbe = c.d.bloons[ti].rbe;
    bool natural = b.natural[row];
    b.alive[row] = 0;
    leave_natural_list(side, row);
    side.stats.bump_int(K::leaks, 1);
    side.stats.bump_int(K::leaked_rbe, rbe);
    if (b.sent[row]) side.stats.bump_int(K::leaked_sent_rbe, rbe);  // engine.bloons._leak: the sends' counter
    Dict data;
    data.push_back(KV{K::id, Val::in(b.id[row])});
    data.push_back(KV{K::type, Val::st(c.d.bloons[ti].name)});
    data.push_back(KV{K::rbe, Val::in(rbe)});
    data.push_back(KV{K::sent, Val::bo(b.sent[row])});
    data.push_back(KV{K::natural, Val::bo(natural)});
    c.emit(K::EV_BLOON_LEAKED, (int)side.index, (int)side.index, std::move(data));
    lose_lives(c, side.index, rbe);
    pw_on_leak(c, side, row);  // [package 8] leak_observers: Salted Wounds (fs_powers.cpp)
    // [WS9] CBloonEscapedEvent -> CTargetMovement::OnTargetLost @0x100411792 (package 2, fs_projectiles.cpp)
    if (!side.homing.empty()) homing_event(c, side, HE_ESCAPED, side.bloons.id[row], false, 0);
}

// engine.bloons._pop; returns the children ids, and whether they are already in the table
// engine.bloons._multilayer: every child takes ApplyDamage(overflow, the parent's last damage type)
static void multilayer_damage(Ctx& c, Side& side, int dtype, const std::vector<i64>& child_ids, double overflow) {
    Bloons& b = side.bloons;
    for (i64 cid : child_ids) {
        i64 crow = b.row_of(cid);
        if (!str_of(dtype).empty()) {
            if (!b.last_damage_type.st[crow]) b.last_damage_type.st[crow] = stamp();
            b.last_damage_type.v[crow] = dtype;
            b.last_damage_type.any = true;
        }
        apply_damage_f(c, side, crow, overflow, dtype, false, false, 0);
    }
}
// engine.bloons._rbe_pool (rbe_damage_spend = "true_rbe_pool")
static void rbe_pool(Ctx& c, Side& side, int dtype, const std::vector<i64>& child_ids, double overflow) {
    Bloons& b = side.bloons;
    double pool = f32(overflow);
    for (i64 cid : child_ids) {
        if (!(pool > 0.0)) break;
        i64 crow = b.row_of(cid);
        apply_damage_f(c, side, crow, pool, dtype, false, false, 0);
        if (b.health[crow] <= 0)
            pool = f32(pool - (double)true_rbe(c.d, (int)b.type_idx[crow], (double)b.max_health[crow]));
        else
            pool = 0.0;
    }
}

// [ug-hold] engine.bloons._hold_needed: whether the route mask differs from `flag` somewhere on [cd, hold] (`mask_cd`:
// the mask at cd)
static bool ug_hold_needed(const Route& r, double cd, float hold, bool flag, bool mask_cd) {
    if (cd > (double)hold || r.ug.empty()) return false;
    if (mask_cd != flag) return true;
    for (const auto& s : r.ug)
        if ((cd <= (double)s.first && s.first <= hold) || (cd <= (double)s.second && s.second <= hold)) return true;
    return false;
}

// [ug-hold] engine.bloons._apply_ug_hold (end of the BLOONS phase): a held child within its hold keeps the inherited
// flag (the move wrote the route mask); past it, or dead, the entry is dropped
static void apply_ug_hold(Ctx& c, Side& side) {
    Bloons& b = side.bloons;
    bool left = false;
    for (i64 i = 0; i < b.n; i++) {
        if (!b.ug_hold.st[i]) continue;
        if (!b.alive[i] || b.distance[i] > b.ug_hold.v[i].hold) {
            b.ug_hold.st[i] = 0;
            b.ug_hold.v[i] = UgHold();
            continue;
        }
        b.underground[i] = (b.ug_hold.v[i].flag && c.d.bloons[(size_t)b.type_idx[i]].can_ug) ? 1 : 0;
        left = true;
    }
    b.ug_hold.any = left;
}

// [C4a] the children ids go to `child_ids` (a caller's reused buffer, cleared here); returns whether the children
// are already in the table. The parent's ring / history are read in place (nothing writes them before the children
// are built), the children types from the BloonType
static bool pop_one(Ctx& c, Side& side, i64 row, std::vector<NewRow>& pending, bool top, std::vector<i64>& child_ids) {
    const Data& d = c.d;
    Bloons& b = side.bloons;
    child_ids.clear();
    i64 pid = b.id[row];
    int ti = (int)b.type_idx[row];
    const BloonType& bt = d.bloons[ti];
    b.alive[row] = 0;
    leave_natural_list(side, row);
    side.stats.bump_int(K::pops, 1);
    pw_on_pop(c, side);  // [package 8] pop_observers: Rubber to Gold (fs_powers.cpp)
    const int* ctypes = bt.children.data();
    size_t nct = bt.children.size();
    if (b.freeplay[row] && !bt.is_moab && nct > 1) nct = 1;
    bool pstat = b.statuses.st[row] && !b.statuses.v[row].empty();
    bool ml = false, rbed = false;
    bool kill74 = status_mld_kill(b, row, &ml, &rbed);
    float nhf = -b.health[row];
    double overflow = (double)(nhf > 0.0f ? nhf : 0.0f);  // float(max(F32(0.0), -health))
    if (nct == 0) {
        // [WS9] CBloonPoppedEvent without children: a homing projectile aimed at the bloon gets a null target
        if (!side.homing.empty()) homing_event(c, side, HE_POPPED, pid, false, 0);
        if (pstat) status_on_pop(c, side, row, {}, true);
        return false;
    }
    // [RE-BLOONS] no children: MultiLayer Kill (+0x74) and -h > X, or RBEDamage and -h >= X (X of the parent)
    double neg_h = f32(-(double)b.health[row]);
    double thr = f32((double)true_rbe(d, ti, (double)b.max_health[row]) - (double)b.max_health[row]);
    if ((ml && kill74 && neg_h > thr) || (rbed && neg_h >= thr)) {
        if (!side.homing.empty()) homing_event(c, side, HE_POPPED, pid, false, 0);
        if (pstat) status_on_pop(c, side, row, {}, true);
        return false;
    }
    bool pool_mode = rbed && overflow > 0;
    i64 n = (i64)nct;
    // world x (side-local + field origin, carried by the routes): GetMinX / GetMaxX are world coordinates
    float wox = (side.ms && !side.ms->routes.empty()) ? side.ms->routes[0].ox : 0.0f;
    float wx = b.x[row] + wox;
    double sp = n > 1 ? child_spacing(c, ti, (double)wx, (double)b.health[row], (double)b.max_health[row]) : 0.0;
    double dist = (double)b.distance[row];
    bool has_hist = b.regrow_history.st[row] != 0;
    const std::vector<i64>& phist = b.regrow_history.v[row];  // read only when has_hist
    i64 half = n / 2;
    i64 rnd = side.round.round;
    i64 route = b.route[row];
    const Route* r = side.ms->route(route);
    // [ug-hold] engine.bloons._path_flag: the parent's held flag within its hold, else the route mask at its distance
    float p_hold = b.distance[row];
    bool p_flag = false;
    if (b.ug_hold.st[row] && b.distance[row] <= b.ug_hold.v[row].hold) {
        p_hold = b.ug_hold.v[row].hold;
        p_flag = b.ug_hold.v[row].flag != 0;
    } else if (!r->ug.empty()) {
        float px, py;
        route_point(*r, b.distance[row], &px, &py, &p_flag);
    }
    bool child_fp = b.freeplay[row];  // freeplay_status_inherited
    bool has_ring = b.hit_ring.st[row] && !b.hit_ring.v[row].empty();
    const std::vector<i64>& ring = b.hit_ring.v[row];  // read only when has_ring
    Scratch<i64> anc_s;
    std::vector<i64>& anc = *anc_s;
    if (b.moab_ancestors.st[row]) anc.assign(b.moab_ancestors.v[row].begin(), b.moab_ancestors.v[row].end());
    if (bt.is_moab) {
        anc.push_back(pid);
        if ((i64)anc.size() > MOAB_ANCESTOR_RING) anc.erase(anc.begin(), anc.end() - MOAB_ANCESTOR_RING);
    }
    Scratch<NewRow> rows_out_s;
    std::vector<NewRow>& rows_out = *rows_out_s;
    for (i64 i = 0; i < n; i++) {
        int cti = ctypes[i];
        const BloonType& ct = d.bloons[cti];
        double cd = f32(f32(dist - f32((double)half * sp)) + f32((double)i * sp));
        double hp = initial_health(d, cti, rnd, false, child_fp);
        double hp_now = hp;
        i64 cid = c.s.new_id();
        child_ids.push_back(cid);
        bool camo = b.camo[row] && !ct.camo_immune;
        bool rg = b.regrow[row] && !ct.regen_immune;
        float x, y;
        bool ug_here;
        route_point(*r, F(cd), &x, &y, &ug_here);
        u64 ugh_st = 0;
        if (cd <= (double)p_hold) {  // [ug-hold] behind (or at) the parent's cursor: the parent's path flag
            if (ug_hold_needed(*r, cd, p_hold, p_flag, ug_here)) ugh_st = stamp();
            ug_here = p_flag;
        }
        NewRow nr;
        if (ugh_st) { nr.st_ugh = ugh_st; nr.ugh.hold = p_hold; nr.ugh.flag = p_flag ? 1 : 0; }
        nr.id = cid; nr.popped = hp_now <= 0; nr.type_idx = cti; nr.spawned = rg ? b.spawned_type_idx[row] : cti;
        nr.health = F(hp_now); nr.max_health = F(hp); nr.route = route; nr.distance = F(cd); nr.x = x; nr.y = y;
        nr.camo = camo; nr.regrow = rg; nr.regrow_timer = (rg && i == 0) ? b.regrow_timer[row] : 0.0f;
        nr.sent = b.sent[row]; nr.natural = false; nr.underground = ct.can_ug && ug_here; nr.spawn_round = rnd;
        nr.freeplay = child_fp;
        if (has_ring) {
            nr.st_ring = stamp();
            // [C9-6] the copy at ring_add's final capacity: the child's later hits do not regrow it (the same values)
            nr.ring.reserve((size_t)HIT_MEMORY_RING + 1);
            nr.ring.assign(ring.begin(), ring.end());
        }
        if (!anc.empty()) { nr.st_anc = stamp(); nr.anc = anc; }
        if (rg && has_hist) {
            nr.st_hist = stamp();
            nr.hist = phist;
            if (phist.empty() || phist.back() != cti) nr.hist.push_back(cti);  // empty (spawn rank-up): push
        }
        rows_out.push_back(std::move(nr));
    }
    side.stats.bump_int(K::children, n);
    // [WS9] CBloonPoppedEvent (PopBloon 0x10010b287) carries the first child: a homing projectile follows it
    if (!side.homing.empty()) homing_event(c, side, HE_POPPED, pid, true, child_ids[0]);
    if (pstat || ml || pool_mode) {
        // the status seam and the overkill damage need the children in the table
        flush(b, pending);
        flush(b, rows_out);
        i64 prow = b.row_of(pid);
        int dtype = b.last_damage_type.st[prow] ? b.last_damage_type.v[prow] : K::empty;
        if (ml && overflow > 0) multilayer_damage(c, side, dtype, child_ids, overflow);
        if (pool_mode) rbe_pool(c, side, dtype, child_ids, overflow);
        if (pstat) status_on_pop(c, side, prow, child_ids, !top);
        return true;
    }
    for (auto& nr : rows_out) pending.push_back(std::move(nr));
    return false;
}

// CBloonManager::RecursivePop (breadth-first), then RemoveOnPop on the surviving children and the top bloon's
// DeleteBloon. [C4a] level / next level / survivors / children ids in scratch buffers
FS_SPLIT static void pop_recursive(Ctx& c, Side& side, i64 row, std::vector<NewRow>& pending) {
    Bloons& b = side.bloons;
    Scratch<i64> level_s, nxt_s, surv_s, kids_s;
    std::vector<i64>& level = *level_s;
    std::vector<i64>& survivors = *surv_s;
    std::vector<i64>& kids = *kids_s;
    level.push_back(row);
    while (!level.empty()) {
        std::vector<i64>& nxt = *nxt_s;
        nxt.clear();
        for (i64 r : level) {
            bool in_table = pop_one(c, side, r, pending, r == row, kids);
            if (in_table) {
                for (i64 cid : kids) {
                    i64 crow = b.row_of(cid);
                    if (b.alive[crow] && b.health[crow] <= 0) nxt.push_back(crow);
                    else survivors.push_back(cid);
                }
            }
        }
        level.swap(nxt);
    }
    if (!survivors.empty()) status_remove_on_pop(side, survivors);
    if (b.statuses.st[row]) status_on_delete(c, side, row);
}

// regrow_target (graph fallback for bloons without a recorded history)
static int regrow_target(const Data& d, int cur, int spawned) {
    // parents of cur sorted by flag, filtered to spawned or its descendants; "lowest_flag" = the first
    std::vector<int> parents;
    for (size_t p = 0; p < d.bloons.size(); p++)
        for (int ch : d.bloons[p].children)
            if (ch == cur && std::find(parents.begin(), parents.end(), (int)p) == parents.end()) parents.push_back((int)p);
    std::sort(parents.begin(), parents.end(), [&](int a, int z) { return d.bloons[a].flag < d.bloons[z].flag; });
    // descendants of spawned
    std::vector<u8> desc(d.bloons.size(), 0);
    std::vector<int> stack(d.bloons[spawned].children.begin(), d.bloons[spawned].children.end());
    while (!stack.empty()) {
        int x = stack.back();
        stack.pop_back();
        if (desc[x]) continue;
        desc[x] = 1;
        for (int ch : d.bloons[x].children) stack.push_back(ch);
    }
    for (int p : parents)
        if (p == spawned || desc[p]) return p;
    return -1;
}

static void do_regrow(Ctx& c, Side& side, i64 row, std::vector<NewRow>& pending) {
    const Data& d = c.d;
    Bloons& b = side.bloons;
    int cur = (int)b.type_idx[row];
    int spawned = (int)b.spawned_type_idx[row];
    bool has_hist = b.regrow_history.st[row] != 0;
    int nxt;
    std::vector<i64> new_hist;
    bool has_new_hist = false;
    const bool up = b.upgrade_to.st[row] != 0;  // [pw-bloon] a spawn-modifier rank-up (same UpgradeBloon)
    double hp = 0.0;
    if (up) {
        nxt = (int)b.upgrade_to.v[row].ti;
        hp = b.upgrade_to.v[row].health;
        spawned = nxt;
        sp_drop(b.upgrade_to, row);
        if (has_hist) {  // the Regen copy's Apply pushes the new type (engine.bloons._regrow)
            new_hist = b.regrow_history.v[row];
            if (new_hist.empty() || new_hist.back() != nxt) new_hist.push_back(nxt);
            has_new_hist = true;
        }
    } else if (has_hist) {
        const auto& hist = b.regrow_history.v[row];
        if (hist.size() < 2) return;
        nxt = (int)hist[hist.size() - 2];
        new_hist.assign(hist.begin(), hist.end() - 1);
        has_new_hist = true;
    } else {
        if (cur == spawned) return;
        nxt = regrow_target(d, cur, spawned);
    }
    if (nxt < 0) return;
    i64 nid = c.s.new_id();
    bool fp = b.freeplay[row];
    if (!up) hp = initial_health(d, nxt, side.round.round, false, fp);
    const BloonType& nt = d.bloons[nxt];
    NewRow nr;
    nr.id = nid; nr.type_idx = nxt; nr.spawned = spawned; nr.health = F(hp); nr.max_health = F(hp);
    nr.route = b.route[row]; nr.distance = b.distance[row]; nr.x = b.x[row]; nr.y = b.y[row];
    nr.camo = b.camo[row] && !nt.camo_immune; nr.regrow = b.regrow[row]; nr.regrow_timer = 0.0f; nr.sent = b.sent[row];
    nr.natural = false; nr.underground = b.underground[row] && nt.can_ug; nr.spawn_round = b.spawn_round[row];
    nr.freeplay = fp;
    // for d in (hit_ring, moab_ancestors, last_damage_type): d[new] = d.pop(old)
    if (b.hit_ring.st[row]) { nr.st_ring = stamp(); nr.ring = std::move(b.hit_ring.v[row]); b.hit_ring.st[row] = 0; }
    if (b.moab_ancestors.st[row]) { nr.st_anc = stamp(); nr.anc = std::move(b.moab_ancestors.v[row]); b.moab_ancestors.st[row] = 0; }
    if (b.last_damage_type.st[row]) { nr.st_ldt = stamp(); nr.ldt = b.last_damage_type.v[row]; b.last_damage_type.st[row] = 0; }
    if (b.ug_hold.st[row]) {  // [ug-hold] the cursor goes along
        nr.st_ugh = stamp();
        nr.ugh = b.ug_hold.v[row];
        b.ug_hold.st[row] = 0;
        b.ug_hold.v[row] = UgHold();
    }
    b.regrow_history.st[row] = 0;
    if (has_new_hist) { nr.st_hist = stamp(); nr.hist = std::move(new_hist); }
    // engine.status.on_regrow (the new row must be in the table): ClearStatusEffects(true) on the old bloon, GetCopy
    // + AddStatusEffect (+ Apply) on the new one, then DeleteBloon of the old one
    if (b.statuses.st[row] && !b.statuses.v[row].empty()) {
        flush(b, pending);
        append_row(b, nr);
        status_on_regrow(c, side, row, b.row_of(nid));
    } else {
        pending.push_back(std::move(nr));
    }
    b.statuses.st[row] = 0;  // b.statuses.pop(old, None)
    b.statuses.v[row].clear();
    b.alive[row] = 0;
    leave_natural_list(side, row);
    if (!up) side.stats.bump_int(K::regrows, 1);
    // [WS9] CBloonUpgradedEvent: a homing projectile follows the new bloon (@0x100411686)
    if (!side.homing.empty()) homing_event(c, side, HE_UPGRADED, b.id[row], true, nid);
    // [p-pursuit] CBloonUpgradedEvent: an aircraft pursuing the old bloon follows the new one (SPursuitInfo @0x1002b07d4)
    air_on_bloon_upgraded(side, b.id[row], nid);
}

// ------------------------------------------------------------------------------------------------------------
// the phase
// ------------------------------------------------------------------------------------------------------------

// engine.tasks.powers_bloon.upkeep: persists 0 -> dropped at once; else remaining > 0 -> remaining -= dt; else dropped.
// A dropped modifier whose IntervalMult is not 1 leaves every queued sent wave (CRoundManager::RemoveModifier).
static void upkeep_spawn_modifiers(Side& side) {
    if (side.spawn_modifiers.empty()) return;
    std::vector<SpawnModifier> keep;
    std::vector<i64> dropped;
    for (auto& m : side.spawn_modifiers) {
        if (m.persists == 0) {
            if (m.interval_multiplier != 1.0) dropped.push_back(m.id);
        } else if (m.remaining > 0) {
            m.remaining = f32(m.remaining - DT);
            keep.push_back(std::move(m));
        } else if (m.interval_multiplier != 1.0) {
            dropped.push_back(m.id);
        }
    }
    side.spawn_modifiers.swap(keep);
    for (i64 id : dropped)
        for (auto& w : side.spawner.send_queue)
            w.modifiers.erase(std::remove_if(w.modifiers.begin(), w.modifiers.end(),
                                             [id](const WaveModifier& x) { return x.modifier_id == id; }),
                              w.modifiers.end());
}

void process_bloons(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    Bloons& b = side.bloons;
    upkeep_spawn_modifiers(side);
    purge_dead(b);  // [C9-1] BloonTable.compact (lazy: purge marks, the column move only past a threshold)
    i64 n0 = b.n;
    // [C10-2] the passes below walk the live-row list (ascending, the purged rows left out: they are dead, so every
    // pass skipped them by `alive` / `active` before) up to its length at the start of the phase; rows appended during
    // the phase (pops, regrows) sit at n0 and beyond, as before. The list may grow (and move) while statuses tick, so
    // it is read through b.live.data() at the start of each pass
    const i64 nl0 = (i64)b.live.size();
    if (nl0) {
        const Data& d = c.d;
        const MapSide& ms = *side.ms;
        i64 rnd = side.round.round;
        // [C4a] per-tick columns in reused scratch buffers; [C10-2] leak / active per row, written for the live rows
        // only (every reader below visits live rows only)
        Scratch<u8> leak_s, active_s;
        std::vector<u8>& leak = *leak_s;
        std::vector<u8>& active = *active_s;
        leak.resize((size_t)n0);
        active.resize((size_t)n0);
        // [C10-4] the per-row results of the status pass (factor, the scaled-speed override, stop, the regrow rate)
        // as a list in ascending row order instead of six per-tick columns over [0, n0): the move and the regrow pass
        // take them by a two-pointer merge; a row without an entry has the columns' old defaults (factor 1, no
        // override, stop 0, rate 1)
        struct SRow {
            i64 row;
            float factor, s_over, rate;
            u8 has_s, stop;
        };
        Scratch<SRow> sv_s;
        std::vector<SRow>& sv = *sv_s;
        // [C9-7] one pre-move pass: leak / active (defined on the pre-move distance), the status row list
        // (status.iter_status_ids: rows with a statuses entry or engine flags, in vector order) and any_regrow. A row's
        // regrow flag is only ever cleared after this point (new rows sit at n0 and beyond), so any_regrow taken here
        // holds whenever the post-move value would; it only gates the per-row test, which reads the flag itself
        const bool stat_pass = b.statuses.any || b.engine_flags.any;
        Scratch<i64> rows_s;  // [C4a] reused buffer (a lease: tick_statuses may lease its own)
        std::vector<i64>& rows = *rows_s;
        bool any_regrow = false;
        {
            const i64* lvp = b.live.data();
            const i64* rtp = b.route.data();
            const u8* alp = b.alive.data();
            const float* dsp = b.distance.data();
            const u8* rgp = b.regrow.data();
            const float* lut = ms.lut.data();
            const i64 nl = (i64)ms.lut.size();
            const u64* sst = b.statuses.st.data();
            const u64* est = b.engine_flags.st.data();
            u8* lkp = leak.data();
            u8* acp = active.data();
            u8 anyr = 0;
            for (i64 t = 0; t < nl0; t++) {
                const i64 i = lvp[t];
                const i64 node = rtp[i];
                const float L = (node >= 0 && node < nl) ? lut[node] : std::numeric_limits<float>::quiet_NaN();
                const u8 lk = alp[i] && (dsp[i] >= L);
                lkp[i] = lk;
                acp[i] = alp[i] && !lk;
                anyr |= rgp[i];
                if (stat_pass && (sst[i] | est[i])) rows.push_back(i);
            }
            any_regrow = anyr != 0;
        }
        const std::vector<float>& stab = d.speed_table(rnd);
        float late = F(late_speed_factor(rnd));
        // speed (float32): base * statuses (or the chain), ZOMG floor, late ramp, Euler step. [C10-2] moves the live
        // rows from the cursor `lp` up to (not including) row `hi`, in ascending order; `sp` is the status list cursor
        i64 lp = 0;
        size_t sp = 0;
        auto move = [&](i64 hi) FS_INLINE_SPLIT {
            FS_PROF(PR_BMOVE);
            // [C4b] the columns as local pointers: the u8 stores (underground) may alias anything, so member
            // vectors would be reloaded after every store
            const i64* lvp = b.live.data();
            const i64* tip = b.type_idx.data();
            const i64* rtp = b.route.data();
            float* dist = b.distance.data();
            float* bx = b.x.data();
            float* by = b.y.data();
            u8* ugp = b.underground.data();
            const float* st = stab.data();
            const SRow* svp = sv.data();
            const size_t ns = sv.size();
            const u8* act = active.data();
            const i64 zi = d.zomg_idx;
            const BloonType* bts = d.bloons.data();
            for (; lp < nl0; lp++) {
                const i64 i = lvp[lp];
                if (i >= hi) break;
                i64 ti = tip[i];
                float base = st[ti];
                float s;
                u8 stop_i = 0;
                if (sp < ns && svp[sp].row == i) {  // the status pass ticked this row (entries ascending, all live)
                    const SRow& q = svp[sp++];
                    s = q.has_s ? q.s_over : base * q.factor;
                    stop_i = q.stop;
                } else {
                    s = base * 1.0f;  // the old default factor column
                }
                if (zi >= 0 && ti == zi) s = np_max(s, base * 0.5f);
                float ls = late * s;
                float stp = ls * DT_F;
                if (act[i] && !stop_i) {
                    const float nd = dist[i] + stp;
                    dist[i] = nd;
                    const Route* r = ms.route(rtp[i]);
                    if (!r->ug.empty()) {
                        bool ug;
                        route_point_inl(*r, nd, &bx[i], &by[i], &ug);
                        ugp[i] = ug && bts[ti].can_ug;
                    } else {
                        route_point_inl(*r, nd, &bx[i], &by[i], nullptr);
                        ugp[i] = 0;
                    }
                }
            }
        };
        i64 front = 0;
        // [pop-order] engine.bloons._early_pop_rows: rows marked popped (alive, not leaking) with a MoveOnCurve status
        // pop at their place in the vector (their children's curve copies draw the chipper RNG before a later release)
        Scratch<i64> early_s;
        std::vector<i64>& early = *early_s;
        if (stat_pass)
            for (i64 i : rows)
                if (b.alive[i] && b.popped[i] && st_find(b, i, ST_CURVE)) early.push_back(i);
        // the regrow / resolution pass cursor over the live rows and the status list (shared by the early pops and the
        // pass after the move), and the children appended at the end of the phase
        i64 rt = 0;
        size_t rp_r = 0;
        Scratch<NewRow> pending_s;  // [C4a] reused buffer
        std::vector<NewRow>& pending = *pending_s;
        auto resolve_row = [&](i64 i, u8 due_i) {
            if (leak[i]) do_leak(c, side, i);
            else if (b.popped[i]) {
                // [fix-regen] engine.bloons._regen_pop_back: CRegenStatusEffect::UpgradeBloon @0x1001eac20 pops
                // the history back in CBloon::Process; PopBloon then copies the shortened history to the children
                if (due_i && b.regrow_history.st[i] && b.regrow_history.v[i].size() >= 2)
                    b.regrow_history.v[i].pop_back();
                pop_recursive(c, side, i, pending);
            }
            else if (due_i) do_regrow(c, side, i, pending);
        };
        // the regrow timers and the leak / pop / regrow of the live rows below `hi` not yet resolved, in vector order
        auto resolve_upto = [&](i64 hi) {
            // [live-realloc] b.live is read afresh for every row: resolve_row can append rows (a pop with statuses, a
            // multi-layer / RBE pop or a regrow with statuses flushes its children into the table, and fill_row
            // pushes each new row onto b.live), which may move the list; a pointer taken before the loop then reads
            // freed memory (fork-pool segfault in process_bloons, 2026-11-13: Bloonchipper MoveOnCurve early pops)
            for (; rt < nl0; rt++) {
                const i64 i = b.live[(size_t)rt];
                if (i >= hi) break;
                float rate_i = 1.0f;
                if (rp_r < sv.size() && sv[rp_r].row == i) rate_i = sv[rp_r++].rate;
                u8 due_i = 0;
                if (any_regrow && active[i] && b.regrow[i]) {
                    float inc = rate_i * DT_F;
                    b.regrow_timer[i] = b.regrow_timer[i] + inc;
                    if (b.regrow_timer[i] >= REGROW_INTERVAL) {
                        b.regrow_timer[i] = b.regrow_timer[i] - REGROW_INTERVAL;
                        due_i = 1;
                    }
                }
                if (b.upgrade_to.any && b.upgrade_to.st[i] && active[i]) due_i = 1;  // [pw-bloon] +0x288 set
                if (leak[i] || (active[i] && b.popped[i]) || due_i) resolve_row(i, due_i);
            }
        };
        if (stat_pass) {
            // [tv2-ice] a ViralFrost anywhere: moves and status ticks alternate by vector position (status.needs_interleave)
            bool interleave = needs_interleave(b) || !early.empty();
            // status.iter_status_ids (`rows`, built in the pre-move pass above); [pkg1+] a ViralFrost
            // spread gives a later row its first status in this pass, which is then processed too (only a ViralFrost
            // fire adds statuses to another bloon during the pass, so the key count runs with `interleave` only)
            auto n_keys = [&]() {
                i64 n = 0;
                for (i64 j = 0; j < b.n; j++) n += b.statuses.st[j] ? 1 : 0;
                return n;
            };
            for (size_t k = 0; k < rows.size();) {
                i64 i = rows[k++];
                bool st_ok = b.statuses.st[i] && !b.statuses.v[i].empty();
                bool ef_ok = b.engine_flags.st[i] && b.engine_flags.v[i] != 0;
                if (!st_ok && !ef_ok) continue;
                if (!active[i]) continue;
                if (interleave && i > front) {
                    move(i);  // [C10-2] the rows [front, i) (the cursor stands at front)
                    front = i;
                }
                bool had = b.statuses.st[i] != 0;
                i64 seen = interleave ? n_keys() : 0;
                u64 regen_hi = b.regrow[i] ? regen_high_bits(side, i) : 0;  // [regen-walk] before the walk
                StatusTick st = tick_statuses(c, side, i);
                if (interleave) {
                    i64 grew = n_keys() - seen + ((had && !b.statuses.st[i]) ? 1 : 0);
                    if (grew > 0) {
                        std::vector<i64> rest(rows.begin() + (long)k, rows.end());
                        size_t nr = rest.size();
                        for (i64 j = i + 1; j < n0; j++)
                            if (b.statuses.st[j] && !std::binary_search(rest.begin(), rest.begin() + (long)nr, j))
                                rest.push_back(j);
                        if (rest.size() != nr) {
                            std::sort(rest.begin(), rest.end());
                            rows.resize(k);
                            rows.insert(rows.end(), rest.begin(), rest.end());
                        }
                    }
                }
                // [C10-4] the row's entry (rows are ticked in ascending order and each at most once, always before
                // the move reaches them, so the list stays ascending)
                SRow q;
                q.row = i;
                q.factor = F(st.factor);
                q.has_s = 0;
                q.s_over = 0.0f;
                if (st.scales.size() > 1) {
                    q.has_s = 1;
                    double s = (double)stab[b.type_idx[i]];
                    for (double k : st.scales) s = f32(s * k);
                    q.s_over = F(s);
                }
                q.stop = st.stop;
                q.rate = b.regrow[i] ? regrow_rate(side, i, regen_hi, true) : 1.0f;
                sv.push_back(q);
                if (!early.empty() && active[i] && b.popped[i] && std::binary_search(early.begin(), early.end(), i)) {
                    // [pop-order] this row's CBloon::Process and PopBloon run now, after every earlier row's move,
                    // regrow timer and leak / pop / regrow (children still appended at the end of the phase)
                    move(i + 1);
                    front = i + 1;
                    resolve_upto(i + 1);
                }
            }
        }
        move(n0);
        // (any_regrow: the pre-move pass, C9-7) the regrow timers and the todo order are defined after the move.
        // [C10-4] `due` travels with the todo entry (tdue) instead of a per-row column
        Scratch<i64> todo_s;
        std::vector<i64>& todo = *todo_s;
        Scratch<u8> tdue_s;
        std::vector<u8>& tdue = *tdue_s;
        {
            const i64* lvp = b.live.data();
            const SRow* svp = sv.data();
            const size_t ns = sv.size();
            size_t rp = rp_r;  // [pop-order] past the rows the early pops resolved
            for (i64 t = rt; t < nl0; t++) {
                const i64 i = lvp[t];
                float rate_i = 1.0f;
                if (rp < ns && svp[rp].row == i) rate_i = svp[rp++].rate;
                u8 due_i = 0;
                if (any_regrow && active[i] && b.regrow[i]) {
                    float inc = rate_i * DT_F;
                    b.regrow_timer[i] = b.regrow_timer[i] + inc;
                    if (b.regrow_timer[i] >= REGROW_INTERVAL) {
                        b.regrow_timer[i] = b.regrow_timer[i] - REGROW_INTERVAL;
                        due_i = 1;
                    }
                }
                if (b.upgrade_to.any && b.upgrade_to.st[i] && active[i]) due_i = 1;  // [pw-bloon] +0x288 set
                if (leak[i] || (active[i] && b.popped[i]) || due_i) {
                    todo.push_back(i);
                    tdue.push_back(due_i);
                }
            }
        }
        if (!todo.empty() || !pending.empty()) {
            FS_PROF(PR_POP);
            for (size_t k = 0; k < todo.size(); k++) resolve_row(todo[k], tdue[k]);
            flush(b, pending);
        }
    }
    if (side.bloons.ug_hold.any) apply_ug_hold(c, side);  // [ug-hold]
    grid_hook(c, side);  // RebuildGrid at the end of the phase (only with towers or live tasks)
}

}  // namespace fs
