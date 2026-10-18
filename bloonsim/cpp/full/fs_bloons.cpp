// BLOONS phase: engine.bloons.process_bloons (+ the status seam engine.status.tick_statuses / on_pop for the
// statuses ported so far), add_bloon, pops, regrow, leaks.
#include "fs.h"

namespace fs {

constexpr u64 ST_BLOON_SPEED_BOOST = 1ull << 20;  // STATUS_FLAGS["BloonSpeedBoost"]
constexpr u64 ST_SPEED_FX = 1ull << 21;           // STATUS_FLAGS["BloonSpeedBoostEffect"] (visual, CParticleEffectStatusEffect)
constexpr u64 ST_ICE = 1ull << 0, ST_STUN = 1ull << 6, ST_MULTILAYER = 1ull << 12, ST_RBEDAMAGE = 1ull << 31;
constexpr u64 STOP_MASK = ST_ICE | ST_STUN;
constexpr u64 OVERKILL_MASK = ST_MULTILAYER | ST_RBEDAMAGE;
constexpr u64 GLUE_MASK = (1ull << 1) | (1ull << 37) | (1ull << 38);                       // Glue, StrongGlueTop/Bottom
constexpr u64 PAUSE_MASK = (1ull << 0) | (1ull << 23) | (1ull << 24) | (1ull << 26) | (1ull << 29);  // Ice Shred Curve Vac Misdir
constexpr i64 BF_LOCKED = 0x1, BF_NOMOVE = 0x4;
constexpr i64 HIT_MEMORY_RING = 20, MOAB_ANCESTOR_RING = 16;
constexpr float REGROW_INTERVAL = 3.0f;

u64 g_stamp = 0;  // global dict-insertion counter (only the relative order matters)
inline u64 stamp() { return ++g_stamp; }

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
}

template <class T>
static void sp_move(Sparse<T>& s, i64 to, i64 from) {
    s.st[to] = s.st[from];
    if (s.st[from]) s.v[to] = std::move(s.v[from]);
    else s.v[to] = T();
}

// BloonTable.compact: stable removal of dead rows (the sparse dicts drop the dead ids)
static void compact(Bloons& b) {
    if (b.n == 0) return;
    i64 w = 0;
    bool all = true;
    for (i64 i = 0; i < b.n; i++)
        if (!b.alive[i]) { all = false; break; }
    if (all) return;
    for (i64 i = 0; i < b.n; i++) {
        if (!b.alive[i]) continue;
        if (w != i) {
            b.id[w] = b.id[i]; b.alive[w] = b.alive[i]; b.popped[w] = b.popped[i]; b.type_idx[w] = b.type_idx[i];
            b.spawned_type_idx[w] = b.spawned_type_idx[i]; b.health[w] = b.health[i];
            b.max_health[w] = b.max_health[i]; b.route[w] = b.route[i]; b.distance[w] = b.distance[i];
            b.x[w] = b.x[i]; b.y[w] = b.y[i]; b.camo[w] = b.camo[i]; b.regrow[w] = b.regrow[i];
            b.regrow_timer[w] = b.regrow_timer[i]; b.sent[w] = b.sent[i]; b.natural[w] = b.natural[i];
            b.underground[w] = b.underground[i]; b.spawn_round[w] = b.spawn_round[i]; b.freeplay[w] = b.freeplay[i];
            sp_move(b.statuses, w, i); sp_move(b.hit_ring, w, i); sp_move(b.moab_ancestors, w, i);
            sp_move(b.overflow, w, i); sp_move(b.last_damage_type, w, i); sp_move(b.engine_flags, w, i);
            sp_move(b.regrow_history, w, i);
        }
        w++;
    }
    b.resize(w);
    b.n = w;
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
    u64 st_statuses = 0, st_ring = 0, st_anc = 0, st_ovf = 0, st_ldt = 0, st_ef = 0, st_hist = 0;
    std::vector<StatusInst> statuses;
    std::vector<i64> ring, anc, hist;
    double ovf = 0;
    int ldt = -1;
    i64 ef = 0;
};

static void append_row(Bloons& b, NewRow& r) {
    i64 i = b.n;
    b.resize(i + 1);
    b.n = i + 1;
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
}

static void flush(Bloons& b, std::vector<NewRow>& pending) {
    for (auto& r : pending) append_row(b, r);
    pending.clear();
}

// ------------------------------------------------------------------------------------------------------------
// routes
// ------------------------------------------------------------------------------------------------------------

// RuntimeRoute.point_at: position_at + underground_mask at one distance (float32, numpy semantics)
void route_point(const Route& r, float d, float* ox, float* oy, bool* ug) {
    size_t n = r.cum.size();
    if (n == 0) { *ox = 0.0f; *oy = 0.0f; }
    else if (n == 1) { *ox = r.xs[0] - r.ox; *oy = r.ys[0] - r.oy; }
    else {
        float dc = np_min(np_max(d, 0.0f), r.cum[n - 1]);
        i64 k;
        if (std::isnan(dc)) k = (i64)n - 1;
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
    double h = f32(bt.initial_health);
    if (bt.is_moab) {
        i64 over = rnd - r.difficulty_moab_health_round;
        if (over > 0) {
            double mult = f32(1.0 + f32(f32((double)over) * f32(r.difficulty_moab_health_increase_per_round)));
            h = f32(h * mult);
        }
        if (bt.has_health_mod) h = f32(h * f32(bt.health_mod));
        if (sent && rnd < r.difficulty_moab_full_strength_round) h = f32(h * 0.5);
    }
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
// statuses (engine.status): the generic CStatusEffect path
// ------------------------------------------------------------------------------------------------------------

struct StatusTick {
    double factor = 1.0;
    bool stop = false;
    i64 extra = 0;
    std::vector<double> scales;
    bool no_effect = true;
};

static void sparse_pop_statuses(Bloons& b, i64 row) {
    b.statuses.st[row] = 0;
    b.statuses.v[row].clear();
}

// engine.status._process_one (generic statuses only; DoT and RangeFromTower come with the towers stage)
static bool process_one(Ctx& c, Side& side, i64 row, StatusInst& st) {
    bool expired = false;
    if (!st.permanent) {
        st.remaining = f32(st.remaining - DT);
        if (st.bit == ST_SPEED_FX) expired = st.remaining < 0.0;  // CParticleEffectStatusEffect::Process: 0 > remaining
        else if (st.remaining <= 0.0) expired = true;
    }
    (void)c; (void)side; (void)row;
    return expired;
}

static StatusTick tick_statuses(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusTick out;
    i64 fl = b.engine_flags.st[row] ? b.engine_flags.v[row] : 0;
    if (fl & BF_LOCKED) { out.stop = true; out.no_effect = false; return out; }
    if (!b.statuses.st[row] || b.statuses.v[row].empty()) {
        if (fl & BF_NOMOVE) { out.stop = true; out.no_effect = false; }
        return out;
    }
    bool stun_seen = false;
    long long cur = -1;
    bool first = true;
    for (;;) {
        auto& sts = b.statuses.v[row];
        // nxt = min(k for k in sts if k > cur)
        bool found = false;
        u64 best = 0;
        for (auto& s : sts)
            if ((first || s.bit > (u64)cur) && (!found || s.bit < best)) { best = s.bit; found = true; }
        if (!found) break;
        first = false;
        cur = (long long)best;
        size_t idx = 0;
        while (sts[idx].bit != best) idx++;
        StatusInst& st = sts[idx];
        bool expired = process_one(c, side, row, st);
        if (st.speed_scale != 1.0) out.scales.push_back(st.speed_scale);
        if (best == ST_STUN) stun_seen = true;
        if (expired) {
            // _run_remove: nothing for the generic statuses; then erase
            auto& sts2 = b.statuses.v[row];
            for (size_t k = 0; k < sts2.size(); k++)
                if (sts2[k].bit == best) { sts2.erase(sts2.begin() + k); break; }
        }
    }
    auto& sts = b.statuses.v[row];
    bool stop = stun_seen;
    for (auto& s : sts)
        if (s.bit & STOP_MASK) stop = true;
    if (!stop) {
        static int k_stop_path = intern("stop_path");
        for (auto& s : sts) {
            const Val* v = dget(s.params, k_stop_path);
            if (v && ((v->t == Val::BOOL && v->b) || (v->t == Val::INT && v->i))) { stop = true; break; }
        }
    }
    fl = b.engine_flags.st[row] ? b.engine_flags.v[row] : 0;
    if (fl & BF_NOMOVE) stop = true;
    i64 extra = 0;
    for (auto& s : sts)
        if (s.bit == ST_ICE) extra = 0x1;  // DAMAGE_TYPE_FLAGS["Piercing"]
    if (sts.empty()) sparse_pop_statuses(b, row);
    if (out.scales.empty() && !stop && !extra) return out;
    double factor = 1.0;
    for (double k : out.scales) factor = f32(factor * k);
    out.factor = factor;
    out.stop = stop;
    out.extra = extra;
    out.no_effect = false;
    return out;
}

// engine.status.regrow_rate
static float regrow_rate(Side& side, i64 row) {
    Bloons& b = side.bloons;
    if (b.engine_flags.st[row] && (b.engine_flags.v[row] & BF_LOCKED)) return 0.0f;
    if (!b.statuses.st[row] || b.statuses.v[row].empty()) return 1.0f;
    auto& sts = b.statuses.v[row];
    for (auto& s : sts)
        if (s.bit & PAUSE_MASK) return 0.0f;
    for (auto& s : sts)
        if (s.bit & GLUE_MASK) return 0.5f;
    return 1.0f;
}

static bool status_immune(const BloonType& bt, u64 bit) { return (bt.status_immunity_bits & bit) != 0; }

// _add_instance(allow_override=False) on a row
static bool add_instance(Bloons& b, i64 row, StatusInst inst) {
    if (!b.statuses.st[row]) { b.statuses.st[row] = stamp(); b.statuses.v[row].clear(); b.statuses.any = true; }
    auto& sts = b.statuses.v[row];
    for (auto& s : sts)
        if (s.bit == inst.bit) return false;
    sts.push_back(std::move(inst));
    return true;
}

// engine.status.on_pop for the generic statuses (survivors lose a layer and are copied to the children)
static void on_pop(Ctx& c, Side& side, i64 prow, const std::vector<i64>& child_ids) {
    Bloons& b = side.bloons;
    if (!b.statuses.st[prow] || b.statuses.v[prow].empty()) return;
    std::vector<StatusInst> sts = b.statuses.v[prow];
    std::sort(sts.begin(), sts.end(), [](const StatusInst& a, const StatusInst& z) { return a.bit < z.bit; });
    std::vector<StatusInst> survivors;
    for (auto& st : sts) {
        if (st.bit & OVERKILL_MASK) continue;
        if (st.layers_left == -1) survivors.push_back(st);
        else if (st.layers_left - 1 > 0) {
            StatusInst s2 = st;
            s2.layers_left = st.layers_left - 1;
            survivors.push_back(s2);
        }
    }
    b.statuses.st[prow] = 0;
    b.statuses.v[prow].clear();
    b.overflow.st[prow] = 0;
    if (survivors.empty()) return;
    static int k_ignore = intern("IgnoreImmunity");
    for (i64 cid : child_ids) {
        i64 crow = b.row_of(cid);
        const BloonType& bt = c.d.bloons[b.type_idx[crow]];
        for (auto& st : survivors) {
            const Val* ig = dget(st.params, k_ignore);
            bool force = ig && ((ig->t == Val::BOOL && ig->b) || (ig->t == Val::INT && ig->i != 0));
            if (status_immune(bt, st.bit) && !force) continue;
            // TargetingFilter on statuses: none of the ported statuses carry one (support check)
            StatusInst nw = st;
            if (st.bit == ST_BLOON_SPEED_BOOST && !st.permanent) nw.remaining = st.duration;  // full_duration
            if (st.bit == ST_SPEED_FX) nw.duration = st.remaining;  // GetCopy: duration = the parent's remaining
            add_instance(b, crow, std::move(nw));
        }
    }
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
    static int k_spawn_affects = intern("spawn_modifier_affects:");
    for (auto& m : side.spawn_modifiers) {
        if (!sent) {
            if (m.affects & ~4LL) c.report(K::unimplemented, intern(str_of(k_spawn_affects) + std::to_string(m.affects)));
            continue;
        }
        if (!(m.affects & 4) || m.persists == 0) continue;
        if (m.speed_multiplier != 1.0) {
            StatusInst st;
            st.bit = ST_BLOON_SPEED_BOOST;
            st.remaining = f32(m.remaining);
            st.layers_left = m.affects_children ? -1 : 1;
            st.speed_scale = f32(m.speed_multiplier);
            st.has_src_player = true;
            st.source_player = m.owner_player;
            st.params.push_back(KV{K::source, Val::st(m.source)});
            st.params.push_back(KV{K::modifier_id, Val::in(m.id)});
            st.duration = f32(m.remaining);
            bool replaced = false;
            for (auto& s : statuses)
                if (s.bit == st.bit) { s = st; replaced = true; }
            if (!replaced) statuses.push_back(st);
        }
        // engine.tasks.powers_bloon step 7a: the ParticleEffect visual status (remaining, layers; first one wins)
        static int k_particle = intern("ParticleEffect");
        const Val* pe = dget(m.params, k_particle);
        if (pe && pe->t == Val::STR && !str_of(pe->s).empty()) {
            bool have = false;
            for (auto& s : statuses)
                if (s.bit == ST_SPEED_FX) have = true;
            if (!have) {
                StatusInst fx;
                fx.bit = ST_SPEED_FX;
                fx.remaining = f32(m.remaining);
                fx.layers_left = m.affects_children ? -1 : 1;
                fx.has_src_player = true;
                fx.source_player = m.owner_player;
                fx.params.push_back(KV{K::source, Val::st(m.source)});
                fx.params.push_back(KV{K::modifier_id, Val::in(m.id)});
                fx.duration = f32(m.remaining);
                statuses.push_back(fx);
            }
        }
        if (m.health_multiplier != 1.0) health = f32(health * f32(m.health_multiplier));
        if (m.persists > 0) m.persists -= 1;
    }
    const Route* r = side.ms->route(node);
    float x, y;
    bool ug_here;
    route_point(*r, 0.0f, &x, &y, &ug_here);
    NewRow nr;
    nr.id = bid; nr.type_idx = ti; nr.spawned = ti; nr.health = F(health); nr.max_health = F(health);
    nr.route = node; nr.distance = 0.0f; nr.x = x; nr.y = y; nr.camo = camo; nr.regrow = regrow;
    nr.sent = sent; nr.natural = !sent; nr.underground = bt.can_ug && ug_here; nr.spawn_round = rnd; nr.freeplay = fp;
    if (!statuses.empty()) { nr.st_statuses = stamp(); nr.statuses = std::move(statuses); }
    if (regrow) { nr.st_hist = stamp(); nr.hist = {ti}; }
    append_row(side.bloons, nr);
    if (!sent) side.round.natural_alive += 1;
    side.stats.bump_int(K::spawned, 1);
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

static void do_leak(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    i64 ti = b.type_idx[row];
    i64 rbe = c.d.bloons[ti].rbe;
    bool natural = b.natural[row];
    b.alive[row] = 0;
    leave_natural_list(side, row);
    side.stats.bump_int(K::leaks, 1);
    side.stats.bump_int(K::leaked_rbe, rbe);
    Dict data;
    data.push_back(KV{K::id, Val::in(b.id[row])});
    data.push_back(KV{K::type, Val::st(c.d.bloons[ti].name)});
    data.push_back(KV{K::rbe, Val::in(rbe)});
    data.push_back(KV{K::sent, Val::bo(b.sent[row])});
    data.push_back(KV{K::natural, Val::bo(natural)});
    c.emit(K::EV_BLOON_LEAKED, (int)side.index, (int)side.index, std::move(data));
    lose_lives(c, side.index, rbe);
}

// engine.bloons._pop; returns the children ids, and whether they are already in the table
static std::pair<std::vector<i64>, bool> pop_one(Ctx& c, Side& side, i64 row, std::vector<NewRow>& pending) {
    const Data& d = c.d;
    Bloons& b = side.bloons;
    i64 pid = b.id[row];
    int ti = (int)b.type_idx[row];
    const BloonType& bt = d.bloons[ti];
    b.alive[row] = 0;
    leave_natural_list(side, row);
    side.stats.bump_int(K::pops, 1);
    std::vector<int> ctypes = bt.children;
    if (b.freeplay[row] && !bt.is_moab && ctypes.size() > 1) ctypes.resize(1);
    bool pstat = b.statuses.st[row] && !b.statuses.v[row].empty();
    if (ctypes.empty()) {
        if (pstat) on_pop(c, side, row, {});
        return {{}, false};
    }
    // MultiLayerDamage / RBEDamage: not carried by the statuses ported so far (support check)
    i64 n = (i64)ctypes.size();
    // world x (side-local + field origin, carried by the routes): GetMinX / GetMaxX are world coordinates
    float wox = (side.ms && !side.ms->routes.empty()) ? side.ms->routes[0].ox : 0.0f;
    float wx = b.x[row] + wox;
    double sp = n > 1 ? child_spacing(c, ti, (double)wx, (double)b.health[row], (double)b.max_health[row]) : 0.0;
    double dist = (double)b.distance[row];
    bool has_hist = b.regrow_history.st[row] != 0;
    std::vector<i64> phist = has_hist ? b.regrow_history.v[row] : std::vector<i64>();
    i64 half = n / 2;
    i64 rnd = side.round.round;
    i64 route = b.route[row];
    const Route* r = side.ms->route(route);
    bool child_fp = b.freeplay[row];  // freeplay_status_inherited
    bool has_ring = b.hit_ring.st[row] && !b.hit_ring.v[row].empty();
    std::vector<i64> ring = has_ring ? b.hit_ring.v[row] : std::vector<i64>();
    std::vector<i64> anc = b.moab_ancestors.st[row] ? b.moab_ancestors.v[row] : std::vector<i64>();
    if (bt.is_moab) {
        anc.push_back(pid);
        if ((i64)anc.size() > MOAB_ANCESTOR_RING) anc.erase(anc.begin(), anc.end() - MOAB_ANCESTOR_RING);
    }
    std::vector<i64> child_ids;
    std::vector<NewRow> rows_out;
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
        NewRow nr;
        nr.id = cid; nr.popped = hp_now <= 0; nr.type_idx = cti; nr.spawned = rg ? b.spawned_type_idx[row] : cti;
        nr.health = F(hp_now); nr.max_health = F(hp); nr.route = route; nr.distance = F(cd); nr.x = x; nr.y = y;
        nr.camo = camo; nr.regrow = rg; nr.regrow_timer = (rg && i == 0) ? b.regrow_timer[row] : 0.0f;
        nr.sent = b.sent[row]; nr.natural = false; nr.underground = ct.can_ug && ug_here; nr.spawn_round = rnd;
        nr.freeplay = child_fp;
        if (has_ring) { nr.st_ring = stamp(); nr.ring = ring; }
        if (!anc.empty()) { nr.st_anc = stamp(); nr.anc = anc; }
        if (rg && has_hist) {
            nr.st_hist = stamp();
            nr.hist = phist;
            if (phist.back() != cti) nr.hist.push_back(cti);
        }
        rows_out.push_back(std::move(nr));
    }
    side.stats.bump_int(K::children, n);
    if (pstat) {
        flush(b, pending);
        for (auto& nr : rows_out) append_row(b, nr);
        i64 prow = b.row_of(pid);
        on_pop(c, side, prow, child_ids);
        return {child_ids, true};
    }
    for (auto& nr : rows_out) pending.push_back(std::move(nr));
    return {child_ids, false};
}

static void pop_recursive(Ctx& c, Side& side, i64 row, std::vector<NewRow>& pending) {
    Bloons& b = side.bloons;
    std::vector<i64> level{row};
    while (!level.empty()) {
        std::vector<i64> nxt;
        for (i64 r : level) {
            auto res = pop_one(c, side, r, pending);
            if (res.second) {
                for (i64 cid : res.first) {
                    i64 crow = b.row_of(cid);
                    if (b.alive[crow] && b.health[crow] <= 0) nxt.push_back(crow);
                }
            }
        }
        level.swap(nxt);
    }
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
    if (has_hist) {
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
    double hp = initial_health(d, nxt, side.round.round, false, fp);
    const BloonType& nt = d.bloons[nxt];
    NewRow nr;
    nr.id = nid; nr.type_idx = nxt; nr.spawned = spawned; nr.health = F(hp); nr.max_health = F(hp);
    nr.route = b.route[row]; nr.distance = b.distance[row]; nr.x = b.x[row]; nr.y = b.y[row];
    nr.camo = b.camo[row] && !nt.camo_immune; nr.regrow = true; nr.regrow_timer = 0.0f; nr.sent = b.sent[row];
    nr.natural = false; nr.underground = b.underground[row] && nt.can_ug; nr.spawn_round = b.spawn_round[row];
    nr.freeplay = fp;
    // for d in (hit_ring, moab_ancestors, last_damage_type): d[new] = d.pop(old)
    if (b.hit_ring.st[row]) { nr.st_ring = stamp(); nr.ring = std::move(b.hit_ring.v[row]); b.hit_ring.st[row] = 0; }
    if (b.moab_ancestors.st[row]) { nr.st_anc = stamp(); nr.anc = std::move(b.moab_ancestors.v[row]); b.moab_ancestors.st[row] = 0; }
    if (b.last_damage_type.st[row]) { nr.st_ldt = stamp(); nr.ldt = b.last_damage_type.v[row]; b.last_damage_type.st[row] = 0; }
    b.regrow_history.st[row] = 0;
    if (has_new_hist) { nr.st_hist = stamp(); nr.hist = std::move(new_hist); }
    // engine.status.on_regrow: ClearStatusEffects(true) (a layer lost, 0 -> dropped), then GetCopy + AddStatusEffect
    // on the new bloon (StatusImmunity, no TargetingFilter). Natively only BloonSpeedBoost (bridge check_supported):
    // its GetCopy restores the full duration (full_duration) and it has no Apply/Remove.
    if (b.statuses.st[row]) {
        std::vector<StatusInst> sts = std::move(b.statuses.v[row]);
        b.statuses.st[row] = 0;
        b.statuses.v[row].clear();
        std::sort(sts.begin(), sts.end(), [](const StatusInst& a, const StatusInst& z) { return a.bit < z.bit; });
        std::vector<StatusInst> out;
        static int k_ignore = intern("IgnoreImmunity");
        for (auto& st : sts) {
            if (!(st.bit & OVERKILL_MASK) && st.layers_left != -1) {
                if (st.layers_left - 1 <= 0) continue;
                st.layers_left -= 1;
            }
            const Val* ig = dget(st.params, k_ignore);
            bool force = ig && ((ig->t == Val::BOOL && ig->b) || (ig->t == Val::INT && ig->i != 0));
            if (status_immune(nt, st.bit) && !force) continue;
            if (st.bit == ST_BLOON_SPEED_BOOST && !st.permanent) st.remaining = st.duration;  // full_duration
            if (st.bit == ST_SPEED_FX) st.duration = st.remaining;  // GetCopy: duration = the parent's remaining
            out.push_back(std::move(st));
        }
        if (!out.empty()) { nr.st_statuses = stamp(); nr.statuses = std::move(out); }
    }
    pending.push_back(std::move(nr));
    b.alive[row] = 0;
    leave_natural_list(side, row);
    side.stats.bump_int(K::regrows, 1);
}

// ------------------------------------------------------------------------------------------------------------
// the phase
// ------------------------------------------------------------------------------------------------------------

static void upkeep_spawn_modifiers(Side& side) {
    if (side.spawn_modifiers.empty()) return;
    std::vector<SpawnModifier> keep;
    for (auto& m : side.spawn_modifiers) {
        if (m.remaining > 0) {
            m.remaining = f32(m.remaining - DT);
            keep.push_back(m);
        }
    }
    side.spawn_modifiers.swap(keep);
}

void process_bloons(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    Bloons& b = side.bloons;
    upkeep_spawn_modifiers(side);
    compact(b);
    i64 n0 = b.n;
    if (n0) {
        const Data& d = c.d;
        const MapSide& ms = *side.ms;
        i64 rnd = side.round.round;
        std::vector<u8> leak(n0), active(n0), stop(n0, 0), due(n0, 0);
        std::vector<float> factor(n0, 1.0f), rate(n0, 1.0f), s_over(n0, 0.0f);
        std::vector<u8> has_s(n0, 0);
        for (i64 i = 0; i < n0; i++) {
            i64 node = b.route[i];
            float L = (node >= 0 && node < (i64)ms.lut.size()) ? ms.lut[node] : std::numeric_limits<float>::quiet_NaN();
            leak[i] = b.alive[i] && (b.distance[i] >= L);
            active[i] = b.alive[i] && !leak[i];
        }
        const std::vector<float>& stab = d.speed_table(rnd);
        if (b.statuses.any || b.engine_flags.any) {
            std::vector<i64> rows;
            for (i64 i = 0; i < n0; i++)
                if (b.statuses.st[i] || b.engine_flags.st[i]) rows.push_back(i);
            for (i64 i : rows) {
                bool st_ok = b.statuses.st[i] && !b.statuses.v[i].empty();
                bool ef_ok = b.engine_flags.st[i] && b.engine_flags.v[i] != 0;
                if (!st_ok && !ef_ok) continue;
                if (!active[i]) continue;
                StatusTick st = tick_statuses(c, side, i);
                factor[i] = F(st.factor);
                if (st.scales.size() > 1) {
                    has_s[i] = 1;
                    double s = (double)stab[b.type_idx[i]];
                    for (double k : st.scales) s = f32(s * k);
                    s_over[i] = F(s);
                }
                stop[i] = st.stop;
                if (b.regrow[i]) rate[i] = regrow_rate(side, i);
            }
        }
        float late = F(late_speed_factor(rnd));
        bool any_regrow = false;
        for (i64 i = 0; i < n0; i++) any_regrow = any_regrow || b.regrow[i];
        std::vector<i64> todo;
        for (i64 i = 0; i < n0; i++) {
            i64 ti = b.type_idx[i];
            float base = stab[ti];
            float s = has_s[i] ? s_over[i] : base * factor[i];
            if (d.zomg_idx >= 0 && ti == d.zomg_idx) s = np_max(s, base * 0.5f);
            float ls = late * s;
            float stp = ls * DT_F;
            if (active[i] && !stop[i]) {
                b.distance[i] = b.distance[i] + stp;
                const Route* r = ms.route(b.route[i]);
                if (!r->ug.empty()) {
                    bool ug;
                    route_point(*r, b.distance[i], &b.x[i], &b.y[i], &ug);
                    b.underground[i] = ug && d.bloons[ti].can_ug;
                } else {
                    route_point(*r, b.distance[i], &b.x[i], &b.y[i], nullptr);
                    b.underground[i] = 0;
                }
            }
            if (any_regrow && active[i] && b.regrow[i]) {
                float inc = rate[i] * DT_F;
                b.regrow_timer[i] = b.regrow_timer[i] + inc;
                if (b.regrow_timer[i] >= REGROW_INTERVAL) {
                    b.regrow_timer[i] = b.regrow_timer[i] - REGROW_INTERVAL;
                    due[i] = 1;
                }
            }
            if (leak[i] || (active[i] && b.popped[i]) || due[i]) todo.push_back(i);
        }
        if (!todo.empty()) {
            std::vector<NewRow> pending;
            for (i64 i : todo) {
                if (leak[i]) do_leak(c, side, i);
                else if (b.popped[i]) {
                    // [fix-regen] engine.bloons._regen_pop_back: CRegenStatusEffect::UpgradeBloon @0x1001eac20 pops
                    // the history back in CBloon::Process; PopBloon then copies the shortened history to the children
                    if (due[i] && b.regrow_history.st[i] && b.regrow_history.v[i].size() >= 2)
                        b.regrow_history.v[i].pop_back();
                    pop_recursive(c, side, i, pending);
                }
                else if (due[i]) do_regrow(c, side, i, pending);
            }
            flush(b, pending);
        }
    }
    grid_hook(c, side);  // RebuildGrid at the end of the phase (only with towers or live tasks)
}

}  // namespace fs
