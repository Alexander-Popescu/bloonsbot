// Statuses (engine.status) and damage (engine.damage.apply_damage), bit for bit: the per-tick walk
// (tick_statuses), every status type's Apply / Process / Remove / GetCopy, ClearStatusEffects, the pop / regrow /
// delete hooks, the overkill statuses, diminishing returns, apply_status (CApplyStatusEffectTask), the
// CTowerRemovedEvent hook and the StatusEffect task (run_task TT_STATUS). Python conversion: fs_status_io.cpp.
//
// Pointer rule: a bloon's statuses live in a std::vector that grows when a status is added, so a StatusInst* is
// re-fetched (st_find) after every call that may add or remove statuses.
#include "fs_decl.h"

namespace fs {

static const double U_SCALE = f32(4.656612873e-10);  // status._U_SCALE (float32)
static const double TWO_M31 = 4.656613e-10;           // status._TWO_M31 (a Python double)
static const double CURVE_DURATION = f32(0.8);
static const double STATUS_DEFAULT_DURATION = 2.0;
static const double VAC_SPEED = 50.0, VAC_ARRIVE_D2 = 5.0;
static const double F32_0_4 = f32(0.4);
static const double SHRED_EPS = f32(-0.0001);
static const double NAPALM_RATE_EPSILON = 0.0001;
static const double CRIPPLE_ZOMG_DURATION_MULT = 0.35, STRONG_GLUE_MOAB_DURATION_MULT = 0.5;
static const u64 SHRED_CLEARS = 0xC000031ull, MTP_CLEARS = 0x43ull;
static const i64 FM_APPLY = 0x1, FM_POP = 0x2, FM_REMOVE = 0x4, FM_NORMAL = 0x8, FM_LASTPOP = 0x20,
                 FM_REMOVE_LAST = 0x40;

// ------------------------------------------------------------------------------------------------------------
// small helpers
// ------------------------------------------------------------------------------------------------------------

StatusInst* st_find(Bloons& b, i64 row, u64 bit) {
    if (!b.statuses.st[row]) return nullptr;
    for (auto& s : b.statuses.v[row])
        if (s.bit == bit) return &s;
    return nullptr;
}
static void st_erase(Bloons& b, i64 row, u64 bit) {
    auto& v = b.statuses.v[row];
    for (size_t k = 0; k < v.size(); k++)
        if (v[k].bit == bit) { v.erase(v.begin() + (long)k); return; }
}
// [C9-5] a short sorted list of u64 keys on the stack (a row's statuses are keyed by distinct bits, at most 64; the
// DiminishingReturns timers by status bits), spilling to the heap past the inline size; was a std::vector per call
struct SortedKeys {
    u64 buf[16];
    size_t n = 0;
    std::vector<u64> heap;  // every element once n > 16
    void push_back(u64 x) {
        if (n < 16) {
            buf[n++] = x;
            return;
        }
        if (n == 16) heap.assign(buf, buf + 16);
        heap.push_back(x);
        n++;
    }
    u64* begin() { return n <= 16 ? buf : heap.data(); }
    u64* end() { return begin() + n; }
    void sort() { std::sort(begin(), end()); }
};
static SortedKeys st_sorted_bits(const Bloons& b, i64 row, u64 mask = ~0ull) {
    SortedKeys out;
    if (!b.statuses.st[row]) return out;
    for (auto& s : b.statuses.v[row])
        if (s.bit & mask) out.push_back(s.bit);
    out.sort();
    return out;
}
static inline bool st_nonempty(const Bloons& b, i64 row) { return b.statuses.st[row] && !b.statuses.v[row].empty(); }
static void st_pop_entry(Bloons& b, i64 row) {  // b.statuses.pop(bid, None)
    b.statuses.st[row] = 0;
    b.statuses.v[row].clear();
}
static inline i64 bflags(const Bloons& b, i64 row) { return b.engine_flags.st[row] ? b.engine_flags.v[row] : 0; }
// status.set_bloon_flags
static void set_bloon_flags(Bloons& b, i64 row, i64 on, i64 off) {
    i64 v = (bflags(b, row) | on) & ~off;
    if (v) {
        if (!b.engine_flags.st[row]) b.engine_flags.st[row] = stamp();
        b.engine_flags.v[row] = v;
        b.engine_flags.any = true;
    } else {
        b.engine_flags.st[row] = 0;
        b.engine_flags.v[row] = 0;
    }
}
static void overflow_set(Bloons& b, i64 row, double v) {
    if (!b.overflow.st[row]) b.overflow.st[row] = stamp();
    b.overflow.v[row] = v;
    b.overflow.any = true;
}
static inline i64 type_flag(const Data& d, int name) {
    int ti = d.type_of(name);
    return ti >= 0 ? d.bloons[ti].flag : -1;
}
static inline bool is_moab_row(const Data& d, const Bloons& b, i64 row) {
    return d.bloons[b.type_idx[row]].flag >= 0x1000;
}
static const char* status_name_c(u64 bit) {
    static const char* names[] = {
        "Ice", "Glue", "GlueOnTrack", "Napalm", "MoveToPath", "TempestTornado", "Stun", "CrippleMOAB", "ViralFrost",
        "IceShards", "Regen", "Camo", "MultiLayerDamage", "Permafrost", "Slow", "Sabotage", "SignalFlare",
        "AbsoluteZero", "AbsoluteZeroPermafrost", "Foam", "BloonSpeedBoost", "BloonSpeedBoostEffect", "Freeplay",
        "ShredBloon", "MoveOnCurve", "DazeEffect", "VacStatus", "BloonChipperSuck", "DamageOverTime", "Misdirection",
        "DiminishingReturns", "RBEDamage", "HoldBloon", "DamageMultiplier", "MOABSlow", "MOABSpeedBoostEffect",
        "MOABHealthBoostEffect", "StrongGlueTop", "StrongGlueBottom"};
    for (int i = 0; i < 39; i++)
        if (bit == (1ull << i)) return names[i];
    return "?";
}
static inline double lerp_f(double a, double b, double t) { return f32(a + f32(f32(b - a) * t)); }  // MATHS::lerp
static void norm2(double dx, double dy, double* ox, double* oy) {  // status._norm2
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) { *ox = f32(dx); *oy = f32(dy); return; }
    *ox = f32(dx / ln);
    *oy = f32(dy / ln);
}

// add_instance results
enum { ADD_NO = 0, ADD_MERGED = 1, ADD_INSERTED = 2 };
// status._add_instance: one per type; with allow_override a timed new effect sets the old one's remaining
static int add_instance(Bloons& b, i64 row, StatusInst inst, bool allow_override) {
    if (!b.statuses.st[row]) { b.statuses.st[row] = stamp(); b.statuses.v[row].clear(); b.statuses.any = true; }
    auto& sts = b.statuses.v[row];
    for (auto& s : sts)
        if (s.bit == inst.bit) {
            if (allow_override && !inst.permanent) {
                s.remaining = inst.remaining;
                s.permanent = false;
                return ADD_MERGED;
            }
            return ADD_NO;
        }
    sts.push_back(std::move(inst));
    return ADD_INSERTED;
}

// the status's user tower: live, or the removed tower kept by the reference (GoneTower)
struct UserTower {
    Tower* t = nullptr;
    GoneTower* g = nullptr;
    explicit operator bool() const { return t || g; }
    double x() const { return t ? t->x : g->x; }
    double y() const { return t ? t->y : g->y; }
    i64& rng() { return t ? t->rng_state : g->rng_state; }
};
static UserTower user_tower(Side& side, const StatusInst& st) {
    UserTower u;
    if (!st.has_src_tower) return u;
    u.t = side.tower(st.source_tower);
    if (!u.t && st.gone >= 0 && st.gone < (int)side.bloons.gone.size()) u.g = &side.bloons.gone[st.gone];
    return u;
}
static double tower_u(UserTower& ut) {  // status._tower_u: one MINSTD step, u = f32(state) * 4.656612873e-10f
    ut.rng() = minstd_next(ut.rng());
    return f32(f32((double)ut.rng()) * U_SCALE);
}
// status._game_rotation: the game's +0xbc (flags["rot_game"]; an aircraft keeps it in rotation_deg)
static double game_rotation(const Tower& t) {
    const Val* rg = t.kind != K2::k_aircraft ? dget(t.flags, K2::rot_game) : nullptr;
    return f32(val_num(rg ? rg : dget(t.flags, K2::rotation_deg), 0.0));
}
static double tower_rotation_deg(UserTower& ut) {  // status._tower_rotation_deg ("face_target")
    if (ut.g) return f32(ut.g->rotation_deg);
    return game_rotation(*ut.t);
}

bool status_filter_ok(const StatusFilter& f, int type_name, u64 bits) {
    if (f.has_inc_type && !contains(f.inc_types, type_name)) return false;
    if (f.has_exc_type && contains(f.exc_types, type_name)) return false;
    if (f.has_inc_st && !(f.inc_bits & bits)) return false;
    if (f.has_exc_st && (f.exc_bits & bits)) return false;
    return true;
}

static const StatusParams& empty_params() {
    static std::shared_ptr<const StatusParams> p = std::make_shared<StatusParams>();
    return *p;
}
static inline const StatusParams& params_of(const StatusInst& st) { return st.P ? *st.P : empty_params(); }

// ------------------------------------------------------------------------------------------------------------
// damage (engine.damage.apply_damage, float amount, DamageMultiplier)
// ------------------------------------------------------------------------------------------------------------

HitResult apply_damage_f(Ctx& c, Side& side, i64 row, double amount, int dtype, bool can_pop_all, bool has_src,
                         i64 src) {
    FS_PROF(PR_DAMAGE);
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
    double dd = amount;
    if (const StatusInst* dm = st_find(b, row, ST_DMG_MULT)) {  // status.damage_multiplier: d * m + a
        const StatusParams& P = params_of(*dm);
        dd = f32(f32(dd * P.dm_mult) + P.dm_add);
    }
    bool was_popped = b.popped[row];
    double new_health = f32((double)b.health[row] - dd);
    if (!b.last_damage_type.has(row)) b.last_damage_type.st[row] = stamp();
    b.last_damage_type.v[row] = dtype;
    b.last_damage_type.any = true;
    b.health[row] = F(new_health);  // bloons.mark_damage
    if (b.health[row] <= 0) b.popped[row] = 1;
    bool marked = new_health <= 0.0;
    if (has_src) {
        FS_PROF_ALLOC(PR_DMG_STATS);  // [C10-6]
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
// constructors and GetCopy per kind
// ------------------------------------------------------------------------------------------------------------

static void set_src(StatusInst& s, bool hs, i64 st, bool hp, i64 sp) {
    s.has_src_tower = hs; s.source_tower = st; s.has_src_player = hp; s.source_player = sp;
}
static StatusInst new_shred(double duration, double rate, i64 amount, bool multi, const StatusInst* src_of,
                            bool hs = false, i64 st = 0, bool hp = false, i64 sp = 0) {
    StatusInst s;
    s.bit = ST_SHRED; s.kind = SK_SHRED;
    s.remaining = f32(duration); s.duration = f32(duration); s.layers_left = -1; s.damage_rate = -1.0;
    if (src_of) set_src(s, src_of->has_src_tower, src_of->source_tower, src_of->has_src_player, src_of->source_player);
    else set_src(s, hs, st, hp, sp);
    s.rate0 = f32(rate); s.rate = f32(rate); s.timer = 0.0; s.elapsed = 0.0; s.layers = 0; s.amount = amount;
    s.multi = multi; s.acc = 0.0; s.expired = false;
    return s;
}
static StatusInst new_mtp(u64 bit, double lo, double hi, double speed, const StatusInst* src_of, bool hs = false,
                          i64 st = 0, bool hp = false, i64 sp = 0) {
    StatusInst s;
    s.bit = bit; s.kind = SK_MTP; s.remaining = -1.0; s.layers_left = -1; s.permanent = true;
    if (src_of) set_src(s, src_of->has_src_tower, src_of->source_tower, src_of->has_src_player, src_of->source_player);
    else set_src(s, hs, st, hp, sp);
    s.stop_path = true; s.rlo = f32(lo); s.rhi = f32(hi); s.speed = f32(speed); s.init = false;
    return s;
}
static StatusInst new_vac(double duration, i64 persists, const StatusInst* src_of, bool hs = false, i64 st = 0,
                          bool hp = false, i64 sp = 0) {
    StatusInst s;
    s.bit = ST_VAC; s.kind = SK_VAC; s.remaining = f32(duration); s.layers_left = persists; s.duration = f32(duration);
    if (src_of) set_src(s, src_of->has_src_tower, src_of->source_tower, src_of->has_src_player, src_of->source_player);
    else set_src(s, hs, st, hp, sp);
    s.stop_path = true; s.arrived = false; s.released = false; s.hold = 0.0; s.expired = false;
    return s;
}
static StatusInst new_curve(double dist, const StatusInst& src_of) {
    StatusInst s;
    s.bit = ST_CURVE; s.kind = SK_CURVE; s.remaining = CURVE_DURATION; s.layers_left = -1; s.duration = CURVE_DURATION;
    set_src(s, src_of.has_src_tower, src_of.source_tower, src_of.has_src_player, src_of.source_player);
    s.dist = f32(dist); s.elapsed = 0.0; s.has_curve = false; s.expired = false;
    return s;
}

static StatusInst shred_copy(const StatusInst& st) {
    StatusInst n = new_shred(st.duration, st.rate0, st.amount, st.multi, &st);
    n.remaining = st.remaining;
    n.layers_left = st.layers_left;
    n.gone = st.gone;
    return n;
}
static StatusInst curve_copy(const StatusInst& st) {
    StatusInst n = new_curve(0.0, st);
    n.remaining = st.remaining;
    n.elapsed = st.elapsed;
    n.layers_left = st.layers_left;
    n.gone = st.gone;
    return n;
}
static StatusInst mtp_copy(const StatusInst& st) {
    StatusInst n = new_mtp(st.bit, st.rlo, st.rhi, 0.0, &st);
    n.pos[0] = st.pos[0]; n.pos[1] = st.pos[1];
    n.target[0] = st.target[0]; n.target[1] = st.target[1];
    n.dir[0] = st.dir[0]; n.dir[1] = st.dir[1];
    n.init = st.init;
    n.gone = st.gone;
    n.layers_left = st.layers_left;
    return n;
}
static StatusInst vac_copy(const StatusInst& st) {
    StatusInst n = new_vac(st.duration, st.layers_left, &st);
    n.remaining = st.remaining;
    n.gone = st.gone;
    return n;
}
static StatusInst wse_copy(const StatusInst& st) {
    StatusInst n = st;
    n.popped_at_apply = false;
    n.expired = false;
    if (st.bit == ST_VIRAL) {
        n.delay = 0;
        n.max_re = -1;
        n.remaining = st.duration;
    }
    return n;
}

// status._copy_for_child (GetCopy)
static StatusInst copy_for_child(const StatusInst& st) {
    switch (st.kind) {
        case SK_SHRED: return shred_copy(st);
        case SK_CURVE: return curve_copy(st);
        case SK_MTP: return mtp_copy(st);
        case SK_VAC: return vac_copy(st);
        case SK_WSE: return wse_copy(st);
        default: break;
    }
    StatusInst n = st;
    // + Daze: CDazeStatusEffect::GetCopy @0x100184802 gives the copy remaining = duration
    const u64 reset = ST_SLOW | ST_PERMAFROST | ST_ABSZERO_PERMA | ST_MOABSLOW | ST_SABOTAGE | ST_DAZE;
    if ((st.bit & reset) && !st.permanent && !(st.bit == ST_SABOTAGE && params_of(st).allow_override))
        n.remaining = st.duration;
    if (st.bit == ST_ABSZERO && !st.permanent) n.remaining = st.duration;  // CAbsoluteZeroStatusEffect::GetCopy
    if (st.bit & ST_GLUE_MASK) n.dot_timer = 0.0;
    if (st.bit == ST_BLOON_SPEED_BOOST && !st.permanent) n.remaining = st.duration;  // "full_duration"
    if (st.bit == ST_SPEED_FX) n.duration = st.remaining;
    return n;
}

// ------------------------------------------------------------------------------------------------------------
// Remove / RemoveStatusEffect / Apply dispatch
// ------------------------------------------------------------------------------------------------------------

static void run_remove(Ctx& c, Side& side, i64 row, u64 bit);
static void run_apply(Ctx& c, Side& side, i64 row, u64 bit);

// status._remove_mask (CBloon::RemoveStatusEffect)
static void remove_mask(Ctx& c, Side& side, i64 row, u64 mask) {
    Bloons& b = side.bloons;
    if (!b.statuses.st[row]) return;
    for (u64 bit : st_sorted_bits(b, row, mask)) {
        if (!st_find(b, row, bit)) continue;
        run_remove(c, side, row, bit);
        if (st_find(b, row, bit)) st_erase(b, row, bit);
    }
}

// [misdir] the TransferGame task's status steps (engine.tasks.special.transfer_game / live_transfer_game)
void status_remove_mask(Ctx& c, Side& side, i64 row, u64 mask) { remove_mask(c, side, row, mask); }
void status_set_flags(Bloons& b, i64 row, i64 on, i64 off) { set_bloon_flags(b, row, on, off); }
// the Misdirection marker: StatusInstance(0x20000000, remaining -1, layers -1, permanent, duration -1, params {})
void status_add_misdirection(Bloons& b, i64 row) {
    static const std::shared_ptr<const StatusParams> empty = std::make_shared<StatusParams>();
    StatusInst st;
    st.bit = ST_MISDIRECTION;
    st.remaining = -1.0;
    st.layers_left = -1;
    st.permanent = true;
    st.duration = -1.0;
    st.P = empty;
    add_instance(b, row, std::move(st), false);
}

// CBloonLeftStoreEvent: every weapon bloon store drops the bloon
static void bloon_left_store(Side& side, i64 bid) {
    static int k_store = intern("bloon_store");
    for (auto& t : side.towers)
        for (auto& ws : t.weapons) {
            if (!ws.present) continue;
            Val* v = dget_mut(ws.priv, k_store);
            if (!v || (v->t != Val::LIST) || v->l.empty()) continue;
            bool has = false;
            for (auto& x : v->l)
                if (x.t == Val::INT && x.i == bid) has = true;
            if (!has) continue;
            std::vector<Val> keep;
            for (auto& x : v->l)
                if (!(x.t == Val::INT && x.i == bid)) keep.push_back(x);
            v->l.swap(keep);
        }
}

// status._speed_with_modifiers (CBloon::GetBloonSpeedWithModifiers)
static double speed_with_modifiers(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    double s = (double)bloon_speed(c.d, (int)b.type_idx[row], side.round.round);
    bool stop = false;
    for (u64 bit : st_sorted_bits(b, row)) {
        const StatusInst* st = st_find(b, row, bit);
        if (st->speed_scale != 1.0) s = f32(s * st->speed_scale);
        bool sp = st->kind == SK_GENERIC ? params_of(*st).stop_path
                                         : ((st->kind == SK_MTP || st->kind == SK_VAC) && st->stop_path);
        if ((bit & ST_STOP_MASK) || sp) stop = true;  // live status flag +0x10 (@0x100172a44)
    }
    return stop ? 0.0 : s;
}

// ---- MoveOnCurve ----

static void bezier(const double* c, double t, double* ox, double* oy) {  // CCubicBezier::GetValue_internal
    double u = f32(1.0 - t);
    double u2 = f32(u * u);
    double u3 = f32(u2 * u);
    double t2 = f32(t * t);
    double t3 = f32(t2 * t);
    double out[2];
    for (int k = 0; k < 2; k++) {
        double p0 = c[0 + k], p1 = c[2 + k], p2 = c[4 + k], p3 = c[4 + k];
        double s1 = f32(f32(u3 * p0) + f32(f32(f32(3.0 * p1) * t) * u2));
        double s2 = f32(f32(u * f32(t2 * f32(3.0 * p2))) + s1);
        out[k] = f32(f32(t3 * p3) + s2);
    }
    *ox = out[0];
    *oy = out[1];
}
static void curve_point(const double* c, double t, double* ox, double* oy) {  // status.curve_point
    double a = 0.0 > t ? 0.0 : t;  // max(t, 0.0)
    t = 1.0 < a ? 1.0 : a;          // min(., 1.0)
    i64 idx = py_int(f32(299.0 * t));
    bezier(c, f32(f32((double)idx) / f32(300.0)), ox, oy);
}

static void curve_apply(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_CURVE);
    UserTower ut = user_tower(side, *st);  // GoneTower allowed ("curve_from_sold_tower")
    if (ut) {
        double nd = f32((double)b.distance[row] + st->dist);
        remove_mask(c, side, row, ST_SUCK);
        st = st_find(b, row, ST_CURVE);
        const Route* r = side.ms->route(b.route[row]);
        float ex, ey;
        route_point(*r, F(nd), &ex, &ey, nullptr);
        hold_move_gap(side, row);  // [ug-hold]
        b.distance[row] = F(nd);
        grid_mark_moved(side.grid, row);  // [C4a] distance (and below the position) changed after the grid build
        ut.rng() = minstd_next(ut.rng());
        double u1 = f32(f32((double)ut.rng()) * TWO_M31);
        double r1 = f32(60.0 + f32(40.0 * u1));
        ut.rng() = minstd_next(ut.rng());
        double u2 = f32(f32((double)ut.rng()) * TWO_M31);
        double a = f32(-40.0 + f32(80.0 * u2));
        double rot = tower_rotation_deg(ut);
        // [exact] MATHS::DegToRad (f32(f32(d * pi) / 180)), cosf / sinf, (cos, sin) * r + the tower's world position;
        // the curve is in world coordinates, the bloon's local position is world - origin (status._curve_apply)
        double ang1 = f32(f32(f32(f32(f32(rot + 180.0) - 90.0) + a) * PI_F) / 180.0);
        double ang2 = f32(f32(f32(f32(rot + 180.0) - 90.0) * PI_F) / 180.0);
        double rad1 = f32(std::sqrt(f32(f32(r1 * r1) + 25.0)));
        float fox, foy;
        field_origin(side, &fox, &foy);
        double tx = f32(f32(ut.x()) + (double)fox), ty = f32(f32(ut.y()) + (double)foy);
        if (st) {
            st->curve[0] = f32(f32(f32(std::cos(ang2)) * 30.0) + tx);
            st->curve[1] = f32(f32(f32(std::sin(ang2)) * 30.0) + ty);
            st->curve[2] = f32(f32(f32(std::cos(ang1)) * rad1) + tx);
            st->curve[3] = f32(f32(f32(std::sin(ang1)) * rad1) + ty);
            st->curve[4] = f32((double)ex + (double)fox);
            st->curve[5] = f32((double)ey + (double)foy);
            st->curve[6] = st->curve[4];
            st->curve[7] = st->curve[5];
            st->has_curve = true;
            double x, y;
            curve_point(st->curve, f32(st->elapsed / CURVE_DURATION), &x, &y);
            b.x[row] = F(f32(x - (double)fox));
            b.y[row] = F(f32(y - (double)foy));
            grid_mark_moved(side.grid, row);  // [C4a] the grid's cell windows no longer bound this row
        }
    }
    set_bloon_flags(b, row, BF_NOMOVE, 0);
}
static bool curve_process(Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_CURVE);
    st->remaining = f32(st->remaining - DT);
    st->elapsed = f32(st->elapsed + DT);
    if (st->remaining < 0.0) st->expired = true;
    if (st->has_curve) {
        double x, y;
        float fox, foy;
        field_origin(side, &fox, &foy);
        curve_point(st->curve, f32(st->elapsed / CURVE_DURATION), &x, &y);
        b.x[row] = F(f32(x - (double)fox));  // world curve -> side-local (exact)
        b.y[row] = F(f32(y - (double)foy));
        grid_mark_moved(side.grid, row);  // [C4a]
    }
    return st->expired;
}
static void curve_remove(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_CURVE);
    if (b.popped[row] || !st->expired) return;
    remove_mask(c, side, row, ST_SUCK);
    set_bloon_flags(b, row, 0, BF_NOMOVE);
}

// ---- ShredBloon ----

static void add_multilayer(Ctx& c, Side& side, i64 row, const StatusInst& src) {  // status._add_multilayer
    Bloons& b = side.bloons;
    if (c.d.bloons[b.type_idx[row]].status_immunity_bits & ST_MULTILAYER) return;
    static std::shared_ptr<const StatusParams> P = [] {
        auto p = std::make_shared<StatusParams>();
        p->d.push_back(KV{intern("flag_0x74"), Val::bo(false)});  // shred_multilayer_flag74 (CONFIRMED False)
        p->flag74 = false;
        return p;
    }();
    StatusInst inst;
    // expired at once (Apply, health >= 0 before the damage): erased by the bloon's next walk (status._add_multilayer)
    inst.bit = ST_MULTILAYER; inst.remaining = 0.0; inst.layers_left = 1; inst.permanent = false; inst.duration = 0.0;
    set_src(inst, src.has_src_tower, src.source_tower, src.has_src_player, src.source_player);
    inst.P = P;
    add_instance(b, row, std::move(inst), false);
}
static void shred_apply(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    const Data& d = c.d;
    remove_mask(c, side, row, SHRED_CLEARS);
    bool moab = is_moab_row(d, b, row);
    set_bloon_flags(b, row, BF_NOMOVE | (moab ? 0 : BF_INACTIVE), BF_LOCKED | (moab ? BF_INACTIVE : 0));
    StatusInst* st = st_find(b, row, ST_SHRED);
    if (!st) return;
    UserTower ut = user_tower(side, *st);
    if (ut) {
        b.x[row] = F(f32(ut.x()));
        b.y[row] = F(f32(ut.y()));
        grid_mark_moved(side.grid, row);  // [C4a]
    }
    double rate0 = st->rate0;
    if (rate0 > st->remaining) { st->layers = 0; return; }
    i64 flag = d.bloons[b.type_idx[row]].flag;
    if (flag == type_flag(d, K::Ceramic)) {
        double h = (double)b.health[row];
        i64 layers = py_int(h);
        if (layers < 0) layers = 0;
        st->layers = layers;
        st->remaining = f32(f32((double)layers) * rate0);
        st->amount = 1;
    } else if (flag == type_flag(d, K::MOAB)) {
        double r = rate0;
        if (!(F32_0_4 < r)) st->rate = r = F32_0_4;
        st->layers = 2; st->amount = 100;
        st->remaining = f32(r + r);
    } else if (flag >= type_flag(d, K::BFB)) {
        double r = rate0;
        if (!(F32_0_4 <= r)) st->rate = r = F32_0_4;
        st->layers = 6; st->amount = 65;
        st->remaining = f32(r * 6.0);
    } else {
        st->remaining = rate0;
        st->layers = 1;
    }
}
static bool shred_process(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_SHRED);
    st->remaining = f32(st->remaining - DT);
    st->elapsed = f32(st->elapsed + DT);
    if (st->remaining < 0.0 && st->layers == 0) st->expired = true;
    if (st->rate >= 0.0 && !st->expired && st->layers != 0) {
        st->timer = f32(st->timer + DT);
        if (st->timer >= f32(st->rate + SHRED_EPS)) {
            st->layers -= 1;
            st->timer = f32(st->timer - st->rate);
            bool moab = is_moab_row(c.d, b, row);
            if (st->multi && !moab) {
                StatusInst copy = *st;
                add_multilayer(c, side, row, copy);
                st = st_find(b, row, ST_SHRED);
            }
            bool hs = st->has_src_tower;
            i64 src = st->source_tower;
            apply_damage_f(c, side, row, (double)st->amount, K::Plasma, false, hs, src);
            st = st_find(b, row, ST_SHRED);
            if (hs && side.tower(src) && b.popped[row] && moab) {
                st->layers = 0;
                st->remaining = 0.0;
            }
        }
    }
    double sp = speed_with_modifiers(c, side, row);
    st = st_find(b, row, ST_SHRED);
    st->acc = f32(st->acc + f32(sp * DT));
    return st->expired;
}
static void shred_remove(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    if (b.popped[row]) return;
    bloon_left_store(side, b.id[row]);
    set_bloon_flags(b, row, 0, BF_LOCKED | BF_INACTIVE);
    StatusInst* st = st_find(b, row, ST_SHRED);
    double dist = is_moab_row(c.d, b, row) ? f32(st->acc * 0.75) : 0.0;
    StatusInst curve = new_curve(dist, *st);
    curve.gone = st->gone;
    remove_mask(c, side, row, ST_SUCK);
    if (add_instance(b, row, std::move(curve), false) == ADD_INSERTED) curve_apply(c, side, row);
}

// ---- MoveToPath / TempestTornado ----

static void mtp_apply(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    if (!st->init) {
        double px = f32((double)b.x[row]), py = f32((double)b.y[row]);
        double tx = px, ty = py;
        UserTower ut = user_tower(side, *st);
        if (!ut) {
            static int k_knob = intern("move_to_path_without_tower"), k_det = intern("SelectTargetLocation");
            c.report(K::unknown, k_knob, k_det);
        } else {
            double u = tower_u(ut);
            double f = lerp_f(st->rlo, st->rhi, u);
            double nd = f32(f * (double)b.distance[row]);
            hold_move_gap(side, row);  // [ug-hold]
            b.distance[row] = F(nd);
            grid_mark_moved(side.grid, row);  // [C4a]
            const Route* r = side.ms->route(b.route[row]);
            float rx, ry;
            route_point(*r, F(nd), &rx, &ry, nullptr);
            tx = f32((double)rx);
            ty = f32((double)ry);
        }
        st->pos[0] = px; st->pos[1] = py;
        st->target[0] = tx; st->target[1] = ty;
        norm2(f32(tx - px), f32(ty - py), &st->dir[0], &st->dir[1]);
        st->init = true;
        // CMoveToPathStatusEffect::Apply @0x1001e26da: RemoveStatusEffect(+0x98) only on the first Apply (a pop
        // child's copy, init set, keeps its copied Ice / Glue / Stun)
        remove_mask(c, side, row, MTP_CLEARS);
        st = st_find(b, row, bit);
    }
    b.x[row] = F(st->pos[0]);
    b.y[row] = F(st->pos[1]);
    grid_mark_moved(side.grid, row);  // [C4a]
}
static bool mtp_process(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    double sp = st->speed;
    if (sp == 0.0) st->speed = f32((double)bloon_speed(c.d, (int)b.type_idx[row], side.round.round));
    double dx = st->dir[0], dy = st->dir[1];
    double px = f32(st->pos[0] + f32(f32(dx * sp) * DT));
    double py = f32(st->pos[1] + f32(f32(dy * sp) * DT));
    st->pos[0] = px; st->pos[1] = py;
    b.x[row] = F(px);
    b.y[row] = F(py);
    grid_mark_moved(side.grid, row);  // [C4a]
    double tx = st->target[0], ty = st->target[1];
    if (f32(f32(f32(tx - px) * dx) + f32(f32(ty - py) * dy)) <= 0.0) {
        st->pos[0] = tx; st->pos[1] = ty;
        b.x[row] = F(tx);
        b.y[row] = F(ty);
        st->stop_path = false;
        return true;
    }
    return false;
}

// ---- VacStatus ----

static void vac_release(Ctx& c, Side& side, i64 row, double lo, double hi) {  // CVacStatusEffect::ReleaseBloon
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_VAC);
    StatusInst mtp = new_mtp(ST_MTP, lo, hi, VAC_SPEED, st);
    mtp.gone = st->gone;
    if (add_instance(b, row, std::move(mtp), false) == ADD_INSERTED) mtp_apply(c, side, row, ST_MTP);
    st = st_find(b, row, ST_VAC);
    if (st) {
        st->released = true;
        st->stop_path = false;
    }
}
static void vac_apply(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_VAC);
    UserTower ut = user_tower(side, *st);
    if (!ut) return;
    if (ut.g) { st->expired = true; return; }
    double pr = f32(spec_of(c.s, *ut.t).placement_radius);
    double nx, ny;
    norm2(f32((double)b.x[row] - ut.x()), f32((double)b.y[row] - ut.y()), &nx, &ny);
    double k = f32(2.0 * pr);
    st->v[0] = f32(nx * k);
    st->v[1] = f32(ny * k);
    remove_mask(c, side, row, ST_CURVE);
    st = st_find(b, row, ST_VAC);
    double timer = 0.0;
    for (auto& ws : ut.t->weapons)
        if (ws.present) timer = ws.timer;
    double rem = f32(st->duration - f32(timer));
    if (rem < 0.0) rem = 0.0;
    int tn = c.d.bloons[b.type_idx[row]].name;
    double hold = rem;
    if (tn == K::BFB) { double a = f32(0.5 * st->duration); hold = rem < a ? rem : a; }
    else if (tn == K::ZOMG) { double a = f32(0.25 * st->duration); hold = rem < a ? rem : a; }
    st->hold = f32(hold);
    if (hold == 0.0) {
        st->remaining = 0.0;
        st->expired = true;
        vac_release(c, side, row, 1.0, 1.0);
        st = st_find(b, row, ST_VAC);
        if (st) st->stop_path = false;
    } else {
        st->remaining = f32(rem + 1.0);
    }
}
static bool vac_process(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_VAC);
    if (st->expired) return true;
    st->remaining = f32(st->remaining - DT);
    st->hold = f32(st->hold - DT);
    if (st->remaining < 0.0) st->expired = true;
    if (st->released) { st->stop_path = false; return st->expired; }
    if (st->hold < 0.0) {
        vac_release(c, side, row, f32(0.95), 1.0);
        st = st_find(b, row, ST_VAC);
        return st->expired;
    }
    UserTower ut = user_tower(side, *st);
    if (!ut) return st->expired;
    grid_mark_moved(side.grid, row);  // [C4a] the bloon may move below
    double tx = f32(ut.x() + st->v[0]);
    double ty = f32(ut.y() + st->v[1]);
    if (st->arrived) {
        double u = tower_u(ut);
        double f = f32(f32(lerp_f(-1.0, 1.0, u) * VAC_SPEED) * DT);
        b.x[row] = F(f32(tx + f));
        b.y[row] = F(f32(ty + f));
    } else {
        double dx = f32(tx - (double)b.x[row]), dy = f32(ty - (double)b.y[row]);
        if (f32(f32(dx * dx) + f32(dy * dy)) > VAC_ARRIVE_D2) {
            double nx, ny;
            norm2(dx, dy, &nx, &ny);
            b.x[row] = F(f32((double)b.x[row] + f32(f32(nx * VAC_SPEED) * DT)));
            b.y[row] = F(f32((double)b.y[row] + f32(f32(ny * VAC_SPEED) * DT)));
        } else {
            st->arrived = true;
        }
    }
    return st->expired;
}

// ---- weapon statuses: IceShards / ViralFrost ----

static void remove_status_named(Ctx& c, Side& side, i64 row, u64 bit) {  // status.remove_status (Camo / Regen)
    if (bit == ST_CAMO) side.bloons.camo[row] = 0;
    else if (bit == ST_REGEN) side.bloons.regrow[row] = 0;
    remove_mask(c, side, row, bit);
}

// status._wse_tower: the live user tower (side.towers), else the reference reports the knob (a removed tower's clone
// still fires in the game; not modelled)
static Tower* wse_tower(Ctx& c, Side& side, const StatusInst& st) {
    Tower* t = st.has_src_tower ? side.tower(st.source_tower) : nullptr;
    if (!t) {
        static int k_knob = intern("weapon_status_without_tower");
        c.report(K::unknown, k_knob, intern(status_name_c(st.bit)));
    }
    return t;
}

static const double VIRAL_RADIUS = f32(8.0);  // status._VIRAL_RADIUS (GetLastBloon(position, 8.0))
static const i64 WSE_SLOT_ICESHARDS = 3, WSE_SLOT_VIRAL = 4;  // status._WEAPON_STATUS_SLOT

// [pkg1+] status._last_bloon: CBloonManager::GetLastBloon(pos, r) @0x100107be2 under the ViralFrost filter: the
// eligible rows in range (camo and underground allowed) in grid scan order, minus the types immune to ViralFrost;
// the best is replaced unless the candidate is strictly ahead (smaller distance to the end, or equal and more RBE)
static i64 last_bloon(Ctx& c, Side& side, double x, double y, double r) {
    std::vector<i64> rows;
    rows_in_range(c.d, side, x, y, r, true, true, &rows);
    const Bloons& b = side.bloons;
    i64 best = -1;
    float bd = 0.0f;
    i64 brbe = 0;
    for (i64 i : rows) {
        const BloonType& bt = c.d.bloons[b.type_idx[i]];
        if (bt.status_immunity_bits & ST_VIRAL) continue;
        float d2e = dist_to_end(side, i);
        i64 rbe = bt.rbe;
        if (best >= 0 && (d2e < bd || (d2e == bd && rbe > brbe))) continue;
        best = i;
        bd = d2e;
        brbe = rbe;
    }
    return best;
}

// [pkg1+] status._viral_fire (CViralFrostStatusEffect::FireWeapon @0x1001f8410): depth 0 -> nothing; the last bloon
// within 8 that is strictly behind; a target already carrying ViralFrost ends the chain; else slot 4's clone fires at
// it (Ice + ViralFrost), its Ice takes this remaining time (no longer permanent), its ViralFrost depth - 1 and this
// remaining time; this effect's depth = 0. A missing tower returns before the depth reset (as the reference).
static void viral_fire(Ctx& c, Side& side, i64 row) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, ST_VIRAL);
    if (st->depth == 0) return;
    i64 tgt = last_bloon(c, side, (double)b.x[row], (double)b.y[row], VIRAL_RADIUS);
    if (tgt < 0) return;
    if (!((double)b.distance[row] > (double)b.distance[tgt])) return;
    if (!st_find(b, tgt, ST_VIRAL)) {
        Tower* t = wse_tower(c, side, *st);
        if (!t) return;
        i64 depth = st->depth;
        double rem = st->remaining;  // the fire touches only the target (strictly behind: another row)
        fire_from_bloon(c, side, *t, WSE_SLOT_VIRAL, tgt, 0);
        if (StatusInst* ice = st_find(b, tgt, ST_ICE)) {
            ice->remaining = rem;
            ice->permanent = false;
        }
        if (StatusInst* vir = st_find(b, tgt, ST_VIRAL)) {
            vir->depth = depth - 1;
            vir->remaining = rem;
        }
        st = st_find(b, row, ST_VIRAL);
        if (!st) return;
    }
    st->depth = 0;
}

// status._wse_fire (FireWeapon, vtable +0x50): IceShards fires the clone of slot 3 at this bloon (its live tasks are
// marked wse_src); ViralFrost passes the freeze on
static void wse_fire(Ctx& c, Side& side, i64 row, u64 bit) {
    if (bit == ST_VIRAL) {
        viral_fire(c, side, row);
        return;
    }
    StatusInst* st = st_find(side.bloons, row, bit);
    Tower* t = wse_tower(c, side, *st);
    if (t) fire_from_bloon(c, side, *t, WSE_SLOT_ICESHARDS, row, bit);
}
static void wse_apply(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    if (!st->expired && st->max_re != 0) {
        bool popped = b.popped[row];
        st->popped_at_apply = popped;
        if (st->delay != 0) {
            st->delay -= 1;
        } else if (!popped && (st->fire_mode & FM_APPLY)) {
            wse_fire(c, side, row, bit);
            st = st_find(b, row, bit);
            if (st->max_re > 0) st->max_re -= 1;
        }
        if ((st->fire_mode & FM_REMOVE_LAST) && st->layers_left == 1) st->expired = true;
    }
    if (bit == ST_VIRAL) remove_status_named(c, side, row, ST_CAMO);
}
static bool wse_process(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    if (bit == ST_VIRAL) {
        st->remaining = f32(st->remaining - DT);
        if (st->depth == 0) { st->expired = true; return true; }
        if (st->expired) return true;
    }
    if (st->max_re == 0) st->expired = true;
    else if (st->fire_mode & FM_NORMAL) {
        wse_fire(c, side, row, bit);
        st = st_find(b, row, bit);
    }
    return st->expired;
}
static void wse_remove(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    i64 fm = st->fire_mode;
    bool popped = b.popped[row];
    bool paa = st->popped_at_apply;
    i64 layers = st->layers_left;
    if ((fm & FM_POP) && popped && !paa) wse_fire(c, side, row, bit);
    if ((fm & FM_LASTPOP) && popped && !paa && layers == 0) wse_fire(c, side, row, bit);
    if (fm & FM_REMOVE) wse_fire(c, side, row, bit);
}

// ---- DiminishingReturns ----

static bool dr_process(Side& side, i64 row) {
    StatusInst* st = st_find(side.bloons, row, ST_DR);
    SortedKeys keys;  // [C9-5] on the stack (was a std::vector per DiminishingReturns status per tick)
    for (auto& kv : st->dr_timers) keys.push_back(kv.first);
    keys.sort();
    for (u64 t : keys) {
        for (size_t k = 0; k < st->dr_timers.size(); k++) {
            if (st->dr_timers[k].first != t) continue;
            double v = f32(st->dr_timers[k].second - DT);
            st->dr_timers[k].second = v;
            if (v < 0.0) {
                st->dr_timers.erase(st->dr_timers.begin() + (long)k);
                for (size_t j = 0; j < st->dr_counts.size(); j++)
                    if (st->dr_counts[j].first == t) { st->dr_counts.erase(st->dr_counts.begin() + (long)j); break; }
            }
            break;
        }
    }
    st->remaining = f32(st->remaining - DT);
    return st->remaining <= 0.0;
}

// ---- generic CStatusEffect::Process ----

static bool process_generic(Ctx& c, Side& side, i64 row, u64 bit) {
    Bloons& b = side.bloons;
    StatusInst* st = st_find(b, row, bit);
    const StatusParams& P = params_of(*st);
    bool out_of_range = false;  // CDamageOverTimeStatusEffect::Process @0x1000900d6: marked expired, damage still runs
    if (P.has_rft && st->has_src_tower) {
        Tower* src = side.tower(st->source_tower);
        double r = f32(P.rft);
        if (src && r >= 0.0) {
            if (P.use_trm) r = f32(mod_value(src->mods, KM::TargetRange, r));  // UseTowerRangeModifier
            double dx = f32((double)b.x[row] - src->x);
            double dy = f32((double)b.y[row] - src->y);
            if (f32(f32(dx * dx) + f32(dy * dy)) > f32(r * r)) out_of_range = true;
        }
    }
    if (st->damage_rate > 0) {
        st->dot_timer = f32(st->dot_timer + DT);
        double thr = bit == ST_NAPALM ? f32(st->damage_rate - NAPALM_RATE_EPSILON) : st->damage_rate;
        if (st->dot_timer >= thr) {
            st->dot_timer = f32(st->dot_timer - st->damage_rate);
            bool hs = st->has_src_tower;
            i64 src = st->source_tower;
            apply_damage_f(c, side, row, (double)P.amount, K::empty, true, hs, src);  // status._dot_damage
            st = st_find(b, row, bit);
        }
    }
    bool expired = out_of_range;
    // [boost-stale] status._process_one: a BloonSpeedBoost made with remaining <= 0 is never stepped nor expired
    if (bit == ST_BLOON_SPEED_BOOST && !st->permanent && !(st->remaining > 0.0)) return false;
    if (!st->permanent) {
        st->remaining = f32(st->remaining - DT);
        // CParticleEffectStatusEffect and CNapalmStatusEffect (@0x1001ea00e): 0 > remaining
        if (bit == ST_SPEED_FX || bit == ST_NAPALM) expired = st->remaining < 0.0;
        else if (st->remaining <= 0.0) expired = true;
    }
    return expired;
}

static void run_remove(Ctx& c, Side& side, i64 row, u64 bit) {  // status._run_remove
    Bloons& b = side.bloons;
    switch (bit) {
        case ST_SHRED: shred_remove(c, side, row); return;
        case ST_CURVE: curve_remove(c, side, row); return;
        case ST_MTP: case ST_TORNADO: set_bloon_flags(b, row, 0, BF_NOMOVE); return;
        case ST_HOLD: set_bloon_flags(b, row, 0, BF_INACTIVE | BF_NOMOVE); return;
        case ST_ICESHARDS: case ST_VIRAL: wse_remove(c, side, row, bit); return;
        case ST_ICE: case ST_ABSZERO:  // CIceStatusEffect::Remove @0x1001db20a
            set_bloon_flags(b, row, 0, bit == ST_ICE ? BF_PIERCE_ICE : BF_PIERCE_ABSZERO);
            if (StatusInst* vir = st_find(b, row, ST_VIRAL)) vir->expired = true;
            return;
        default: return;
    }
}
static void run_apply(Ctx& c, Side& side, i64 row, u64 bit) {  // status._run_apply
    Bloons& b = side.bloons;
    switch (bit) {
        case ST_SHRED: shred_apply(c, side, row); return;
        case ST_CURVE: curve_apply(c, side, row); return;
        case ST_MTP: case ST_TORNADO: mtp_apply(c, side, row, bit); return;
        case ST_VAC: vac_apply(c, side, row); return;
        case ST_HOLD: set_bloon_flags(b, row, BF_INACTIVE | BF_NOMOVE, 0); return;
        case ST_ICESHARDS: case ST_VIRAL: wse_apply(c, side, row, bit); return;
        case ST_ICE: case ST_ABSZERO:  // CIceStatusEffect::Apply @0x1001daffa (status._run_apply)
            if (!(bflags(b, row) & (BF_PIERCE_ICE | BF_PIERCE_ABSZERO)))
                set_bloon_flags(b, row, bit == ST_ICE ? BF_PIERCE_ICE : BF_PIERCE_ABSZERO, 0);
            return;
        case ST_SIGNALFLARE: {
            bool foam = params_of(*st_find(b, row, bit)).is_foam;
            b.camo[row] = 0;
            remove_mask(c, side, row, ST_CAMO);
            if (foam) {
                b.regrow[row] = 0;
                remove_mask(c, side, row, ST_REGEN);
            }
            return;
        }
        default: return;
    }
}

// ------------------------------------------------------------------------------------------------------------
// the per-tick walk (CBloon::Process)
// ------------------------------------------------------------------------------------------------------------

StatusTick tick_statuses(Ctx& c, Side& side, i64 row) {
    FS_PROF(PR_STATUS);
    Bloons& b = side.bloons;
    StatusTick out;
    i64 fl = bflags(b, row);
    if (fl & BF_LOCKED) { out.stop = true; out.no_effect = false; return out; }
    if (!st_nonempty(b, row)) {
        if (fl & BF_NOMOVE) { out.stop = true; out.no_effect = false; }
        return out;
    }
    bool stun_seen = false;
    u64 cur = 0;
    bool first = true;
    for (;;) {
        u64 best = 0;
        bool found = false;
        for (auto& s : b.statuses.v[row])
            if ((first || s.bit > cur) && (!found || s.bit < best)) { best = s.bit; found = true; }
        if (!found) break;
        first = false;
        cur = best;
        bool expired;
        switch (cur) {
            case ST_SHRED: expired = shred_process(c, side, row); break;
            case ST_CURVE: expired = curve_process(side, row); break;
            case ST_MTP: case ST_TORNADO: expired = mtp_process(c, side, row, cur); break;
            case ST_VAC: expired = vac_process(c, side, row); break;
            case ST_DR: expired = dr_process(side, row); break;
            case ST_HOLD: expired = false; break;
            case ST_ICESHARDS: case ST_VIRAL: expired = wse_process(c, side, row, cur); break;
            default:
                expired = process_generic(c, side, row, cur);
                if (expired && (cur & ST_ICE_CLASS))
                    if (StatusInst* sh = st_find(b, row, ST_ICESHARDS)) sh->expired = true;  // RemoveIceShards
                break;
        }
        StatusInst* st = st_find(b, row, cur);
        if (st && st->speed_scale != 1.0) out.scales.push_back(st->speed_scale);
        if (cur == ST_STUN) stun_seen = true;
        if (expired && st) {
            run_remove(c, side, row, cur);
            if (st_find(b, row, cur)) st_erase(b, row, cur);
        }
    }
    auto& sts = b.statuses.v[row];
    bool stop = stun_seen;
    for (auto& s : sts)
        if (s.bit & ST_STOP_MASK) stop = true;
    if (!stop)
        for (auto& s : sts) {
            bool sp = s.kind == SK_GENERIC ? params_of(s).stop_path : ((s.kind == SK_MTP || s.kind == SK_VAC) && s.stop_path);
            if (sp) { stop = true; break; }
        }
    if (bflags(b, row) & BF_NOMOVE) stop = true;
    i64 extra = ice_piercing(c.d, b, row);
    if (sts.empty()) st_pop_entry(b, row);
    if (out.scales.empty() && !stop && !extra) return out;
    double factor = 1.0;
    for (double k : out.scales) factor = f32(factor * k);
    out.factor = factor;
    out.stop = stop;
    out.extra = extra;
    out.no_effect = false;
    return out;
}

u64 regen_high_bits(Side& side, i64 row) {  // status.regen_high_bits [regen-walk]
    Bloons& b = side.bloons;
    if (!st_nonempty(b, row)) return 0;
    u64 out = 0;
    for (auto& s : b.statuses.v[row])
        if ((u64)s.bit > (u64)ST_REGEN) out |= (u64)s.bit;
    return out;
}

float regrow_rate(Side& side, i64 row, u64 high_bits, bool split) {  // status.regrow_rate
    // [regen-walk] split: the statuses above Regen from the tick start (high_bits), the ones below from now
    Bloons& b = side.bloons;
    if (bflags(b, row) & BF_LOCKED) return 0.0f;
    u64 bits = split ? high_bits : 0;
    if (st_nonempty(b, row))
        for (auto& s : b.statuses.v[row])
            if (!split || (u64)s.bit < (u64)ST_REGEN) bits |= (u64)s.bit;
    if (!bits) return 1.0f;
    if (bits & (u64)ST_PAUSE_MASK) return 0.0f;
    if (bits & (u64)ST_GLUE_MASK) return 0.5f;
    return 1.0f;
}

bool needs_interleave(const Bloons& b) {  // status.needs_interleave (a ViralFrost anywhere)
    if (!b.statuses.any) return false;
    for (i64 i = 0; i < b.n; i++)
        if (b.statuses.st[i])
            for (auto& s : b.statuses.v[i])
                if (s.bit == ST_VIRAL) return true;
    return false;
}

// ------------------------------------------------------------------------------------------------------------
// ClearStatusEffects, pops, regrows, deletes
// ------------------------------------------------------------------------------------------------------------

// CBloon::ClearStatusEffects(keep_layers): pass 1 layers, pass 2 Remove + erase (ascending type)
static void clear_status_effects(Ctx& c, Side& side, i64 row, bool drop_all) {
    Bloons& b = side.bloons;
    if (!st_nonempty(b, row)) return;
    // [C4b] on the stack: a row's statuses are keyed by distinct bits of a u64, so at most 64
    u64 sorted[64], gone[64];
    int ns = 0, ng = 0;
    for (auto& si : b.statuses.v[row]) sorted[ns++] = si.bit;
    std::sort(sorted, sorted + ns);
    for (int q = 0; q < ns; q++) {
        const u64 bit = sorted[q];
        StatusInst* st = st_find(b, row, bit);
        if (!(bit & ST_OVERKILL_MASK) && st->layers_left != -1) {
            st->layers_left -= 1;
            if (st->layers_left <= 0) { gone[ng++] = bit; continue; }
        }
        if (drop_all) gone[ng++] = bit;
    }
    for (int q = 0; q < ng; q++) {
        const u64 bit = gone[q];
        if (!st_find(b, row, bit)) continue;
        run_remove(c, side, row, bit);
        if (st_find(b, row, bit)) st_erase(b, row, bit);
    }
}

void status_on_delete(Ctx& c, Side& side, i64 row) {  // status.on_delete (DeleteBloon)
    Bloons& b = side.bloons;
    if (st_nonempty(b, row)) clear_status_effects(c, side, row, true);
    st_pop_entry(b, row);
}

static void overkill_copy_apply(Side& side, i64 row, u64 bit) {  // status._overkill_copy_apply
    Bloons& b = side.bloons;
    double health = (double)b.health[row];
    StatusInst* st = st_find(b, row, bit);
    if (!st->permanent && st->remaining > 0.0) {
        if (health < 0.0) overflow_set(b, row, -health);
    } else if (health < 0.0) {
        st->permanent = true;
        st->remaining = -1.0;
        overflow_set(b, row, -health);
    } else {
        st->permanent = false;
        st->remaining = 0.0;
    }
}

// the survivors' copies on a child / regrown bloon (PopBloon / UpgradeBloon); filter: PopBloon's TargetingFilter
static void copy_survivors(Ctx& c, Side& side, const std::vector<StatusInst>& survivors, i64 crow, bool filter) {
    Bloons& b = side.bloons;
    const BloonType& bt = c.d.bloons[b.type_idx[crow]];
    for (auto& st : survivors) {
        const StatusParams& P = params_of(st);
        bool force = st.kind == SK_GENERIC && P.ignore_immunity;
        if ((bt.status_immunity_bits & st.bit) && !force) continue;
        if (filter && st.kind == SK_GENERIC && P.has_filter && !status_filter_ok(P.filter, bt.name, 0)) continue;
        StatusInst n = copy_for_child(st);
        u64 bit = n.bit;
        if (add_instance(b, crow, std::move(n), false) != ADD_INSERTED) continue;
        if (bit & ST_OVERKILL_MASK) overkill_copy_apply(side, crow, bit);
        else run_apply(c, side, crow, bit);
    }
}

void status_on_pop(Ctx& c, Side& side, i64 prow, const std::vector<i64>& child_ids, bool del) {  // status.on_pop
    Bloons& b = side.bloons;
    if (!st_nonempty(b, prow)) return;
    if (StatusInst* vac = st_find(b, prow, ST_VAC))
        if (!vac->released) vac_release(c, side, prow, 1.0, 1.0);
    if (StatusInst* sh = st_find(b, prow, ST_SHRED))  // CShredBloon::HandleEvent(CBloonPoppedEvent) @0x1001be48e
        if (is_moab_row(c.d, b, prow)) { sh->layers = 0; sh->remaining = 0.0; }
    Scratch<StatusInst> surv_s;  // [C4b] a lease (copy_survivors may lease its own)
    std::vector<StatusInst>& survivors = *surv_s;
    if (!child_ids.empty()) {
        clear_status_effects(c, side, prow, false);
        if (st_nonempty(b, prow)) {
            u64 sorted[64];  // distinct bits of a u64: at most 64
            int ns = 0;
            for (auto& si : b.statuses.v[prow]) sorted[ns++] = si.bit;
            std::sort(sorted, sorted + ns);
            for (int q = 0; q < ns; q++) survivors.push_back(*st_find(b, prow, sorted[q]));
        }
    }
    b.overflow.st[prow] = 0;
    if (!survivors.empty())
        for (i64 cid : child_ids) copy_survivors(c, side, survivors, b.row_of(cid), true);
    if (del) status_on_delete(c, side, prow);
}

void status_on_regrow(Ctx& c, Side& side, i64 old_row, i64 new_row) {  // status.on_regrow
    Bloons& b = side.bloons;
    if (!st_nonempty(b, old_row)) { st_pop_entry(b, old_row); return; }
    clear_status_effects(c, side, old_row, false);
    std::vector<StatusInst> survivors;
    for (u64 bit : st_sorted_bits(b, old_row)) survivors.push_back(*st_find(b, old_row, bit));
    copy_survivors(c, side, survivors, new_row, false);
    status_on_delete(c, side, old_row);
}

void status_remove_on_pop(Side& side, const std::vector<i64>& child_ids) {  // status.remove_on_pop
    Bloons& b = side.bloons;
    for (i64 cid : child_ids) {
        i64 r = b.row_of(cid);
        if (r < 0) continue;
        StatusInst* st = st_find(b, r, ST_MULTILAYER);
        if (!st) continue;
        if (params_of(*st).remove_on_pop) {
            st_erase(b, r, ST_MULTILAYER);
            b.overflow.st[r] = 0;
            if (b.statuses.v[r].empty()) st_pop_entry(b, r);
        }
    }
}

bool status_mld_kill(const Bloons& b, i64 row, bool* has_mld, bool* has_rbe) {  // _flag74 of the MLD effect
    *has_mld = *has_rbe = false;
    bool k = false;
    if (!b.statuses.st[row]) return false;
    for (auto& s : b.statuses.v[row]) {
        if (s.bit == ST_MULTILAYER) { *has_mld = true; k = params_of(s).flag74; }
        if (s.bit == ST_RBEDAMAGE) *has_rbe = true;
    }
    return k;
}

// ------------------------------------------------------------------------------------------------------------
// CTowerRemovedEvent
// ------------------------------------------------------------------------------------------------------------

int status_make_gone_tower(Side& side, const Tower& t, double placement_radius) {  // status._gone_tower
    GoneTower g;
    g.id = t.id;
    g.x = f32(t.x);
    g.y = f32(t.y);
    g.rng_state = t.rng_state;
    g.rotation_deg = game_rotation(t);
    g.placement_radius = placement_radius;
    g.last_weapon_timer = 0.0;
    for (auto& ws : t.weapons)
        if (ws.present) g.last_weapon_timer = ws.timer;
    side.bloons.gone.push_back(g);
    return (int)side.bloons.gone.size() - 1;
}

void status_on_tower_removed(Ctx& c, Side& side, i64 tower_id, int gone_idx) {  // status.on_tower_removed
    Bloons& b = side.bloons;
    if (!b.statuses.any) return;
    std::vector<std::pair<u64, i64>> rows;
    for (i64 i = 0; i < b.n; i++)
        if (b.statuses.st[i]) rows.emplace_back(b.statuses.st[i], i);
    std::sort(rows.begin(), rows.end());
    for (auto& pr : rows) {
        i64 row = pr.second;
        std::vector<u64> bits;
        for (auto& s : b.statuses.v[row]) bits.push_back(s.bit);
        for (u64 bit : bits) {
            StatusInst* st = st_find(b, row, bit);
            if (!st || !st->has_src_tower || st->source_tower != tower_id) continue;
            if (gone_idx >= 0) st->gone = gone_idx;
            if (bit == ST_SHRED) {
                st->expired = true;
                st->layers = 0;
                st->remaining = 0.0;
            } else if (bit == ST_VAC) {
                st->expired = true;
                if (!st->released && b.alive[row]) vac_release(c, side, row, 1.0, 1.0);
            }
        }
    }
}

// ------------------------------------------------------------------------------------------------------------
// apply_status (CApplyStatusEffectTask::Apply)
// ------------------------------------------------------------------------------------------------------------

static StatusInst new_weapon_status(const StatusSpec& sp, bool hs, i64 src, bool hp, i64 player) {
    StatusInst s;
    s.bit = sp.type_bit;
    s.kind = SK_WSE;
    set_src(s, hs, src, hp, player);
    if (sp.type_bit == ST_VIRAL) {
        s.remaining = s.duration = sp.viral_duration;
        s.layers_left = -1;
        s.fire_mode = FM_NORMAL; s.delay = 0; s.max_re = -1; s.depth = sp.viral_depth;
    } else {
        s.remaining = s.duration = STATUS_DEFAULT_DURATION;
        s.layers_left = sp.num_persists;
        s.fire_mode = sp.fire_mode; s.delay = sp.apply_delay; s.max_re = sp.max_reapplies; s.depth = 0;
    }
    s.popped_at_apply = false;
    s.expired = false;
    return s;
}

static bool apply_overkill(Side& side, i64 row, const StatusSpec& sp, bool hs, i64 src, i64 player) {
    Bloons& b = side.bloons;
    u64 bit = sp.type_bit;
    double health = (double)b.health[row];
    if (StatusInst* cur = st_find(b, row, bit)) {
        if (sp.allow_override && !cur->permanent) {
            cur->permanent = true;
            cur->remaining = -1.0;
            if (health <= 0.0) overflow_set(b, row, -health);
        }
        return false;
    }
    StatusInst inst;
    inst.bit = bit;
    inst.layers_left = 1;
    set_src(inst, hs, src, true, player);
    inst.P = sp.params_all;
    if (bit == ST_MULTILAYER && health >= 0.0) {  // expired at once (visible one frame), Kill flag kept
        inst.remaining = 0.0;
        inst.duration = 0.0;
        add_instance(b, row, std::move(inst), false);
        return false;
    }
    if (health > 0.0) return false;
    overflow_set(b, row, -health);
    inst.remaining = -1.0;
    inst.permanent = true;
    add_instance(b, row, std::move(inst), false);
    return true;
}

static bool diminishing_returns(Ctx& c, Side& side, i64 row, StatusInst& inst, const StatusSpec& sp) {
    Bloons& b = side.bloons;
    StatusInst* existing = st_find(b, row, inst.bit);
    StatusInst* dr = st_find(b, row, ST_DR);
    i64 n = 0;
    if (dr)
        for (auto& kv : dr->dr_counts)
            if (kv.first == inst.bit) n = kv.second;
    if (n >= sp.dr_max) return false;
    if (!inst.permanent) inst.remaining = f32(inst.remaining * f32(std::pow(sp.dr_mult, (double)n)));
    if (existing && existing->remaining >= inst.remaining) return false;
    remove_mask(c, side, row, inst.bit);
    if (!st_find(b, row, ST_DR)) {
        StatusInst d;
        d.bit = ST_DR; d.kind = SK_DR; d.remaining = sp.dr_dur; d.layers_left = 1; d.duration = sp.dr_dur;
        add_instance(b, row, std::move(d), false);
    }
    dr = st_find(b, row, ST_DR);
    bool found = false;
    for (auto& kv : dr->dr_timers)
        if (kv.first == inst.bit) {
            found = true;
            if (sp.dr_dur > kv.second) kv.second = sp.dr_dur;
        }
    if (!found) dr->dr_timers.emplace_back(inst.bit, sp.dr_dur);
    found = false;
    for (auto& kv : dr->dr_counts)
        if (kv.first == inst.bit) { kv.second += 1; found = true; }
    if (!found) dr->dr_counts.emplace_back(inst.bit, 1);
    if (sp.dr_dur > dr->remaining) dr->remaining = sp.dr_dur;
    if (sp.dr_dur > dr->duration) dr->duration = sp.dr_dur;
    return true;
}

static bool apply_move_to_path(Ctx& c, Side& side, i64 row, const StatusSpec& sp, bool hs, i64 src, i64 player,
                               bool force, bool immune) {
    Tower* t = hs ? side.tower(src) : nullptr;
    if (!t) {
        static int k_knob = intern("move_to_path_without_tower");
        c.report(K::unknown, k_knob, intern(status_name_c(sp.type_bit)));
        return false;
    }
    UserTower ut;
    ut.t = t;
    double u = tower_u(ut);
    if (!(sp.chance >= u)) return false;
    if (immune && !force) return false;
    double lo = sp.type_bit == ST_MTP ? f32(0.6) : f32(0.4), hi = sp.type_bit == ST_MTP ? f32(0.9) : f32(0.7);
    StatusInst inst = new_mtp(sp.type_bit, lo, hi, 0.0, nullptr, hs, src, true, player);
    int added = add_instance(side.bloons, row, std::move(inst), false);
    if (added == ADD_INSERTED) run_apply(c, side, row, sp.type_bit);
    return added != ADD_NO;
}

bool apply_status(Ctx& c, Side& side, i64 row, const StatusSpec& sp, bool hs, i64 src, i64 player,
                  bool snapshot_can_pop_all, int gone_idx) {
    const Data& d = c.d;
    Bloons& b = side.bloons;
    if (sp.name < 0 || str_of(sp.name).empty()) return false;
    if (sp.type_bit == 0) {
        c.report(K::unimplemented, intern("status:" + str_of(sp.name)));
        return false;
    }
    if (sp.no_branch) return false;
    if (sp.kill && !(sp.type_bit & ST_OVERKILL_MASK)) {
        static int k_kill = intern("StatusEffect.Kill");
        c.report(K::unimplemented, k_kill);
        return false;
    }
    const BloonType& bt = d.bloons[b.type_idx[row]];
    bool can_pop_all = sp.can_pop_all || snapshot_can_pop_all;
    bool force = (can_pop_all && !bt.is_moab) || sp.ignore_immunity;
    if (sp.has_filter && !status_filter_ok(sp.filter, bt.name, status_bits_of(b, row))) return false;
    bool immune_name = (bt.status_immunity_bits & sp.name_bit) != 0;
    if (sp.type_bit == ST_MTP || sp.type_bit == ST_TORNADO)
        return apply_move_to_path(c, side, row, sp, hs, src, player, force, immune_name);
    bool immune = immune_name && !force;
    if (immune && !sp.has_dr) return false;
    if (sp.type_bit == ST_ICESHARDS || sp.type_bit == ST_VIRAL) {
        if (immune) return false;
        StatusInst inst = new_weapon_status(sp, hs, src, true, player);
        int added = add_instance(b, row, std::move(inst), sp.allow_override);
        if (added == ADD_INSERTED) run_apply(c, side, row, sp.type_bit);
        return added != ADD_NO;
    }
    if (sp.type_bit & ST_OVERKILL_MASK) return apply_overkill(side, row, sp, hs, src, player);
    bool permanent = sp.permanent;
    double duration = permanent ? -1.0 : sp.duration;
    double speed = sp.speed;
    static int k_cripple = intern("CrippleMOAB"), k_sgt = intern("StrongGlueTop"), k_sgb = intern("StrongGlueBottom"),
               k_foam = intern("Foam");
    bool strong = sp.name == k_sgt || sp.name == k_sgb;
    if (!permanent) {
        if (sp.name == k_cripple && bt.name == K::ZOMG) duration = f32(duration * CRIPPLE_ZOMG_DURATION_MULT);
        if (strong && bt.is_moab) duration = f32(duration * STRONG_GLUE_MOAB_DURATION_MULT);
    }
    if (strong && bt.is_moab) speed = f32(speed * (sp.name == k_sgt ? f32(1.33) : f32(1.2)));
    if (sp.type_bit == ST_DAZE) speed = f32(0.5);  // CDazeStatusEffect ctor @0x1001844b4: speed 0.5, SpeedScale unused
    StatusInst inst;
    inst.bit = sp.type_bit;
    inst.remaining = duration;
    inst.layers_left = sp.num_persists;
    inst.speed_scale = speed;
    inst.damage_rate = sp.damage_rate;
    inst.dot_timer = sp.initial_timer;
    set_src(inst, hs, src, true, player);
    inst.P = sp.params;
    inst.permanent = permanent;
    inst.duration = duration;
    if (sp.type_bit == ST_SHRED) {
        inst = new_shred(duration, sp.shred_rate, sp.amount, sp.shreds_multi, nullptr, hs, src, true, player);
    } else if (sp.type_bit == ST_VAC) {
        inst = new_vac(duration, sp.num_persists, nullptr, hs, src, true, player);
    } else if (sp.type_bit == ST_HOLD) {
        inst.permanent = true;
    } else if (sp.name == k_foam) {
        inst.bit = ST_SIGNALFLARE;
        inst.remaining = 2.0;
        inst.duration = 2.0;
        inst.permanent = true;
        inst.layers_left = -1;
    }
    // CCrippleMOABEffect::Apply @0x1001d6a8c: remaining = minss(remaining, 2.0 on a BFB / 0.5 on a ZOMG)
    if (sp.name == k_cripple && (bt.name == K::BFB || bt.name == K::ZOMG)) {
        double cap = bt.name == K::BFB ? 2.0 : 0.5;
        if (!(inst.remaining < cap)) inst.remaining = cap;
    }
    if (gone_idx >= 0) inst.gone = gone_idx;
    if (sp.has_dr && !diminishing_returns(c, side, row, inst, sp)) return false;
    if (immune) return false;
    // CApplyStatusEffectTask::Apply: RemoveStatusEffect(0x80) before the new CrippleMOAB (0x10039613d)
    if (sp.name == k_cripple) remove_mask(c, side, row, sp.type_bit);
    u64 bit = inst.bit;
    int added = add_instance(b, row, std::move(inst), sp.allow_override);
    if (added == ADD_INSERTED) run_apply(c, side, row, bit);
    return added != ADD_NO;
}

// engine.tasks.core.status_effect (run_task TT_STATUS); the TargetAll / ApplyOnSpawn / ApplyForDuration branches
// are refused by the spec compiler
void do_status_task(Ctx& c, const TaskNode& node, TCtx& t) {
    FS_PROF_ALLOC(PR_STATUS_TASK);  // [C10-6]
    if (!node.status || !t.has_row) return;
    Side& side = *t.side;
    if (!side.bloons.alive[t.hit_row]) return;
    if (node.filter.active && !filter_accepts(side.bloons, t.hit_row, node.filter)) return;
    Tower* tw = tctx_tower(t);
    // [package 6+] a removed tower's projectile applies its statuses with the GoneTower remove_tower left on it
    // (source_tower = gone.id, params["gone_tower"]); private["gone_tower"] is a Bloons::gone index natively
    int gidx = -1;
    if (!tw && t.proj_priv) {
        const Val* g = dget(*t.proj_priv, K2::gone_tower);
        if (g && g->t == Val::INT && g->i >= 0 && g->i < (i64)side.bloons.gone.size()) gidx = (int)g->i;
    }
    i64 src = tw ? tw->id : (gidx >= 0 ? side.bloons.gone[(size_t)gidx].id : 0);
    // [package 4] status.apply_status reads CanPopAllBloons on the fire-time snapshot (flag_from_snapshot)
    apply_status(c, side, t.hit_row, *node.status, tw != nullptr || gidx >= 0, src, t.owner_player,
                 snap_flag(t.snap, KM::CanPopAllBloons, false), gidx);
}

}  // namespace fs
