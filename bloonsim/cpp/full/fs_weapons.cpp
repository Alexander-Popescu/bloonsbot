// Stage 2: the weapon state machine and Fire (engine.weapons), the round-start hook.
#include "fs_decl.h"

namespace fs {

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

void process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    process_weapon_inner(c, side, t, ws, w);
    dpop(t.flags, K2::spotter);
}

// round hooks: weapons.on_round_start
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

}  // namespace fs
