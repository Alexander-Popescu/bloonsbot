// Stage 2: the weapon state machine and Fire (engine.weapons), launch positions, the round-start hook.
#include "fs_decl.h"

namespace fs {

// [fix-farm] weapons._round_active: CRoundManager+0x40, never cleared at a round end outside Sandbox (fs_round.cpp);
// Sandbox matches are refused by the support check
static bool round_active(const Side& side) { return side.round.active; }

// [C9-3] reads of a tower's flags shared by the weapon slots of one process_tower call (fs_towers.cpp, included after
// this file): flags["facing"] and flags["can_target_camo"] of a ground tower are written only by the import (the
// writers in fs_aircraft.cpp set them on aircraft, which process_tower never runs), so one read per tower per tick
// equals the per-slot reads. `camo` is read at the first slot that needs it (-1: not yet), so the truthiness test
// runs only when a slot would have run it
// [C10-5] `mode`: find_weapon_target's default mode (t.targeting when it names a non-empty string, else "First"), a pure
// function of t.targeting (interned strings never change), kept with the value it was computed for (`targ`)
struct TowerReads {
    double facing = 0.0;
    int camo = -1;
    int targ = std::numeric_limits<int>::min(), mode = -1;
};

// [C10-5] b.row_of(ws.target) through the slot's row hint (fs.h WeaponSt::trow): bloon ids are unique and ascending,
// so a row h < n with id[h] == target that is not purged is exactly the row row_of returns; any other hint falls back
// to row_of (which returns -1 for a purged or absent id) and keeps the row found. Pure: the same row, fewer lookups
static inline i64 target_row(const Bloons& b, WeaponSt& ws) {
    const i64 h = ws.trow;
    if (h >= 0 && h < b.n && b.id[(size_t)h] == ws.target && !b.purged[(size_t)h]) return h;
    const i64 r = b.row_of(ws.target);
    if (r >= 0) ws.trow = r;
    return r;
}

// weapons.tower_camo: CModifierStack::CalculateCanTargetCamo(tower+0x260)
static bool tower_camo(const Tower& t, const TowerSpec& ts) {
    const Val* v = dget(t.flags, K2::can_target_camo);
    return mod_flag(t.mods, KM::CanTargetCamo, ts.can_target_camo || t.spot_camo || (v && v->truthy()));
}

FS_SPLIT static bool weapon_camo(const Tower& t, const TowerSpec& ts, const WeaponSpec& w, TowerReads* tr = nullptr) {
    if (w.has_self_camo) return w.self_camo;
    if (ts.can_target_camo || t.spot_camo) return mod_flag(t.mods, KM::CanTargetCamo, true);
    bool fl;
    if (tr && tr->camo >= 0) fl = tr->camo != 0;
    else {
        const Val* v = dget(t.flags, K2::can_target_camo);
        fl = v && v->truthy();
        if (tr) tr->camo = fl ? 1 : 0;
    }
    return mod_flag(t.mods, KM::CanTargetCamo, fl);  // Mod.CanTargetCamo
}

// weapons.weapon_range / effective_fire_delay / effective_cooldown: the base values through the tower's stack
// (re-evaluated every tick: a Tower Boost shortens a running cooldown at once)
FS_SPLIT static inline double weapon_range(const Tower& t, const WeaponSpec& w) {
    return f32(mod_value(t.mods, KM::TargetRange, w.target_range));
}
FS_SPLIT static inline double effective_fire_delay(const Tower& t, const WeaponSpec& w) {
    return f32(mod_value(t.mods, KM::FireDelay, w.base_fire_delay));
}
FS_SPLIT static inline double effective_cooldown(const Tower& t, const WeaponSt& ws, const WeaponSpec& w) {
    double base = ws.has_cd_override ? ws.cd_override : w.base_cooldown;
    return f32(mod_value(t.mods, w.manually_fired ? KM::AbilityCooldown : KM::Cooldown, base));
}

// ------------------------------------------------------------------------------------------------------------
// launch positions (engine.weapons.launch_position / weapon_launch_position)
// ------------------------------------------------------------------------------------------------------------

// [verify1] CBaseTower::GetLaunchPosition @0x1002b25ac: tower position + |FirePosition| * (cosf, sinf)(rot * pi / 180
// + a0), rot = the game angle (+0xbc, flags["rot_game"]); [tv2-dart] summed on the world float32 grid
static void launch_position(const TowerSpec& ts, const Tower& t, double wox, double woy, double* lx, double* ly) {
    if (!ts.has_fire_pos) {
        *lx = t.x;
        *ly = t.y;
        return;
    }
    // [RE-AIR] an aircraft's angle is flags["rotation_deg"] (engine.weapons.launch_position)
    double rot = val_num(dget(t.flags, t.kind == K2::k_aircraft ? K2::rotation_deg : K2::rot_game), 0.0);
    // [hand-launch] after a hand switch the tower holds the mirrored FirePosition until its next upgrade
    // (flags["launch_mirror"], engine.weapons.launch_position)
    static const int k_lm = intern("launch_mirror");
    const Val* hv = dget(t.flags, k_lm);
    double a0 = (hv && val_num(hv, 0.0) != 0.0) ? ts.fp_a0_left : ts.fp_a0;
    double a = f32(f32(f32(f32(rot) * PI_F) / 180.0) + a0);
    *lx = world_add_w(t.x, f32(ts.fp_r * f32(std::cos(a))), wox);
    *ly = world_add_w(t.y, f32(ts.fp_r * f32(std::sin(a))), woy);
}

// [tv-super] CWeapon::GetLaunchPosition @0x10036da86: tower position + the weapon sprite's FirePosition rotated by
// the sprite angle (ws.private["sprite_rot"], 0 for a new sprite)
static void weapon_launch_position(const Tower& t, const WeaponSt& ws, const WeaponSpec& w, double wox, double woy,
                                   double* lx, double* ly) {
    double rot = f32(val_num(dget(ws.priv, K2::sprite_rot), 0.0));
    double a = f32(w.wfp_a0 + f32(f32(rot * PI_F) / 180.0));
    *lx = world_add_w(t.x, f32(w.wfp_r * f32(std::cos(a))), wox);
    *ly = world_add_w(t.y, f32(w.wfp_r * f32(std::sin(a))), woy);
}

static inline void field_origin_d(const Side& side, double* ox, double* oy) {
    float fx, fy;
    field_origin(side, &fx, &fy);
    *ox = fx;
    *oy = fy;
}

// ------------------------------------------------------------------------------------------------------------
// state machine helpers
// ------------------------------------------------------------------------------------------------------------

// [WS9] CWeapon::RotateToFaceTarget @0x10036cee6 (engine.weapons._rotate_to_face_target): flags["rotation_deg"] (sim
// heading in degrees) and [verify1] flags["rot_game"] (the game's +0xbc); [tv-super] a TargetsIndependently weapon
// never turns the tower
FS_SPLIT static void rotate_to_face_target(Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    if (!ws.has_target) return;
    const Val* cr = dget(t.flags, K2::can_rotate);
    if (cr && !cr->truthy()) return;
    if (t.targeting == K2::ManualActive) return;
    if (w.targets_independently) return;
    const bool air = t.kind == K2::k_aircraft;
    if (air) {  // [RE-AIR] tower+0x261 = RotatesToTarget (AcePlane false)
        const Val* rt = dget(t.flags, KAIR::rotates_to_target);
        if (rt && !rt->truthy()) return;
    }
    const Bloons& b = side.bloons;
    i64 r = target_row(b, ws);  // [C10-5] = b.row_of(ws.target)
    if (r < 0 || !b.alive[r] || b.popped[r]) return;
    double bx = (double)b.x[r], by = (double)b.y[r];
    // +0xd0 = bloon GetXY - tower GetXY (float32): CWeapon::Fire passes it when the weapon has no target at the shot
    dset(ws.priv, K2::aim_dir, Val::tuple({Val::fl(f32(bx - t.x)), Val::fl(f32(by - t.y))}));
    if (air) {  // [RE-AIR] the f32 game angle only (aircraft.set_rotation): fs_aircraft.cpp
        air_set_rotation(t, angle_from_dir(f32(bx - t.x), f32(by - t.y)));
        return;
    }
    double h = heading_to(t.x, t.y, bx, by);
    dset_fl(t.flags, K2::rotation_deg, f32(py_mod(h * RAD_TO_DEG, 360.0)));
    dset_fl(t.flags, K2::rot_game, angle_from_dir(f32(bx - t.x), f32(by - t.y)));
}

// [tv-super] engine.weapons.weapon_sprite_draw (CWeapon::Draw @0x10036d4ae, modelled before the weapon's FindTarget)
FS_SPLIT static void weapon_sprite_draw(Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    if (!w.sprite_draw) return;
    bool live = false;
    if (ws.has_target) {
        i64 r = target_row(side.bloons, ws);  // [C10-5] = row_of(ws.target)
        live = r >= 0 && side.bloons.alive[r] && !side.bloons.popped[r];
    }
    double rot;
    if (w.targets_independently && live && w.show_range) {
        double dx = 0.0, dy = -1.0;  // CWeapon ctor +0xd0 = (0, -1)
        const Val* ad = dget(ws.priv, K2::aim_dir);
        if (ad && (ad->t == Val::TUPLE || ad->t == Val::LIST) && ad->l.size() == 2) {
            dx = val_num(&ad->l[0], 0.0);
            dy = val_num(&ad->l[1], -1.0);
        }
        rot = angle_from_dir(f32(dx), f32(dy));
    } else {
        // [C9-3] flags["rot_game"] through the slot index found last time (checked: the key at that index)
        const Dict& fl = t.flags;
        const Val* rg;
        if (ws.rg_idx >= 0 && (size_t)ws.rg_idx < fl.size() && fl[(size_t)ws.rg_idx].k == K2::rot_game) {
            rg = &fl[(size_t)ws.rg_idx].v;
        } else {
            rg = nullptr;
            ws.rg_idx = -1;
            for (size_t j = 0; j < fl.size(); j++)
                if (fl[j].k == K2::rot_game) { rg = &fl[j].v; ws.rg_idx = (int)j; break; }
        }
        rot = f32(val_num(rg, 0.0));
    }
    // [C9-3] priv["sprite_rot"] = rot (dset_fl) through the slot index found last time
    Dict& pv = ws.priv;
    if (ws.sr_idx >= 0 && (size_t)ws.sr_idx < pv.size() && pv[(size_t)ws.sr_idx].k == K2::sprite_rot) {
        Val& v = pv[(size_t)ws.sr_idx].v;
        if (v.t == Val::FLT) v.f = rot;
        else v = Val::fl(rot);
        return;
    }
    dset_fl(pv, K2::sprite_rot, rot);
    for (size_t j = 0; j < pv.size(); j++)
        if (pv[j].k == K2::sprite_rot) { ws.sr_idx = (int)j; break; }
}

// engine.weapons.draw_weapon_sprites: CWeapon::Draw for every weapon of the tower before its weapon loop (also a
// FiresWeaponsInSequence slot this tick does not process)
void draw_weapon_sprites(Side& side, Tower& t, const TowerSpec& ts) {
    for (size_t s = 0; s < t.weapons.size(); s++) {
        WeaponSt& ws = t.weapons[s];
        const WeaponSpec* w = ts.weapon((i64)s);
        if (ws.present && w) weapon_sprite_draw(side, t, ws, *w);
    }
}

bool begin_firing(Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    // [fix-manual] CWeapon::BeginFiring @0x10036d284-0x10036d2de
    bool ok = ws.has_target || !w.requires_target || (w.can_fire_no_target_round && round_active(side));
    bool empty = ws.has_ammo && ws.ammo <= 0;
    if (!ok || empty) {
        // 0x10036d2ee-0x10036d30c: refused with ammo 0 and DisableSlotWhenOutOfAmmo: the slot enable flag clears
        if (empty && w.disable_slot_out_of_ammo) ws.enabled = false;
        return false;
    }
    // [tv-bucc] no MaxShots test here: the cap is in Fire
    ws.phase = WP_WINDUP;
    ws.timer = 0.0;
    rotate_to_face_target(side, t, ws, w);
    return true;
}

static void enter_cooldown(WeaponSt& ws) {
    ws.phase = WP_COOLDOWN;
    ws.timer = 0.0;
}

// CBaseTower::ProcessWeapon steps 1-3 + spotting (engine.weapons.find_weapon_target)
FS_SPLIT static i64 find_weapon_target(Ctx& c, Side& side, Tower& t, const TowerSpec& ts, const WeaponSpec& w,
                              WeaponSt& ws, TowerReads* tr) {
    int mode;
    if (w.self_target_mode >= 0) mode = w.self_target_mode;
    else if (tr && tr->targ == t.targeting) mode = tr->mode;  // [C10-5] the tower's default mode, read once
    else {
        mode = t.targeting >= 0 && !str_of(t.targeting).empty() ? t.targeting : K2::First;
        if (tr) {
            tr->targ = t.targeting;
            tr->mode = mode;
        }
    }
    if (is_no_target_mode(mode)) return -1;
    bool camo = weapon_camo(t, ts, w, tr);
    bool ug = w.can_target_underground;
    double r = is_global_mode(mode) ? std::numeric_limits<double>::infinity() : weapon_range(t, w);
    double facing = tr ? tr->facing : val_num(dget(t.flags, K2::facing), 0.0);  // [C9-3]
    double px = t.x, py = t.y;
    if (w.targets_independently && w.has_wfp) {
        // [tv-super] CBaseTower::ProcessWeapon 0x1002b2f48-0x1002b2f84: search from tower + 0.1 * (weapon launch
        // position - tower), float32 on the world grid
        double wox, woy, lx, ly;
        field_origin_d(side, &wox, &woy);
        weapon_launch_position(t, ws, w, wox, woy, &lx, &ly);
        px = world_add_w(t.x, f32(f32(lx - t.x) * TENTH_F), wox);
        py = world_add_w(t.y, f32(f32(ly - t.y) * TENTH_F), woy);
    }
    // [C9-2] the slot's own scan keeps its range window in ws.win (fs_targeting.cpp WinCache); spotter scans do not
    i64 tgt = select_target(c, side, px, py, r, camo, ug, w.filter, mode, px, py, facing, w.targeting_arc, &ws.win);
    if (tgt < 0 && w.can_spot) {
        // engine.weapons.find_weapon_target (CBaseTower::ProcessWeapon 0x1002b2fce-0x1002b31cb): towers and sub-towers
        // nearest first, enabled, not flagged for removal, CanSpotForTowers; a HeliPilot spots through its first
        // child; the spotter's position and GetDrawTargetRange; its camo detection when this weapon lacks it
        static const int k_heli = intern("HeliPilot");
        struct Sp { double d2; i64 id; };
        std::vector<Sp> spotters;
        for (auto& o : side.towers) {
            if (o.id == t.id || o.owner != t.owner || (o.kind != K2::k_tower && o.kind != K2::k_subtower)) continue;
            if (!o.enabled || !spec_of(c.s, o).can_spot_for_towers) continue;
            const Val* sold = dget(o.flags, K2::sold);
            if (sold && sold->truthy()) continue;
            // [pw-sabotage] ProcessWeapon 0x1002b309d: a disabled tower does not spot
            if (!o.mods.empty() && !functionally_enabled(o)) continue;
            double dx = o.x - t.x, dy = o.y - t.y;
            spotters.push_back(Sp{dx * dx + dy * dy, o.id});
        }
        std::stable_sort(spotters.begin(), spotters.end(), [](const Sp& a, const Sp& q) {
            if (a.d2 != q.d2) return a.d2 < q.d2;
            return a.id < q.id;
        });
        for (auto& sp : spotters) {
            Tower* o = side.tower(sp.id);
            if (o->type_name == k_heli && !o->children.empty() && side.tower(o->children[0]))
                o = side.tower(o->children[0]);
            bool sp_camo = !camo && tower_camo(*o, spec_of(c.s, *o));
            tgt = select_target(c, side, o->x, o->y, draw_target_range(c, *o), camo || sp_camo, ug, w.filter, mode,
                                o->x, o->y, facing, w.targeting_arc);
            if (tgt >= 0) {
                dset(t.flags, K2::spotter, Val::in(o->id));
                t.flag_spotter = true;  // [C9-3]
                t.spot_camo = sp_camo;
                break;
            }
        }
    }
    return tgt;
}

// ------------------------------------------------------------------------------------------------------------
// Fire (engine.weapons.fire)
// ------------------------------------------------------------------------------------------------------------

// [dec-aim] engine.weapons.wants_auto_aim / auto_aim_point / furthest_track_point: the bot's hand-aim stand-in
// (MatchConfig.hand_aim "auto"; "off" never runs natively: bridge.config_reason). A placed manual-mode tower that no
// SetAimPoint aimed (flags["hand_aimed"]) is re-aimed before each shot at the first bloon within the firing weapon's
// range, else at the reachable track vertex furthest along the track; then SetManualTargetPosition
// (fs_actions.cpp set_manual_target, repeated here: that one is static there)
static bool wants_auto_aim(const Tower& t, const WeaponSpec& w) {
    if (!(t.targeting == K2::ManualActive || t.targeting == K2::ManualPassive)) return false;
    if (t.kind != K2::k_tower || t.has_parent || w.forward_firing) return false;
    const Val* h = dget(t.flags, K2::hand_aimed);
    return !(h && h->truthy());
}

static bool auto_aim_point(Ctx& c, Side& side, const Tower& t, const TowerSpec& ts, const WeaponSpec& w, double* px,
                           double* py) {
    const double reach = weapon_range(t, w);
    i64 tgt = select_target(c, side, t.x, t.y, reach, weapon_camo(t, ts, w), w.can_target_underground, w.filter,
                            K2::First, t.x, t.y, 0.0, 0.0);
    if (tgt >= 0) {
        const Bloons& b = side.bloons;
        i64 r = b.row_of(tgt);
        if (r >= 0) {
            *px = (double)b.x[r];
            *py = (double)b.y[r];
            return true;
        }
    }
    const MapSide& m = *side.ms;
    const double rr = reach * reach;
    bool found = false;
    double best = 0.0;
    for (i64 node : m.route_nodes) {  // ascending start nodes = sorted(side_routes)
        const Route* rt = m.route(node);
        if (!rt) continue;
        const size_t n = rt->lxs.size();
        for (size_t i = 0; i < n && i < rt->cum.size(); i++) {
            double dx = (double)rt->lxs[i] - t.x, dy = (double)rt->lys[i] - t.y;
            if (dx * dx + dy * dy > rr) continue;
            double left = (double)rt->length - (double)rt->cum[i];
            if (!found || left < best) {
                found = true;
                best = left;
                *px = (double)rt->lxs[i];
                *py = (double)rt->lys[i];
            }
        }
    }
    return found;
}

static void auto_set_manual_target(Tower& t, double x, double y) {
    t.has_aim = true;
    t.aim_x = f32(x);
    t.aim_y = f32(y);
    double dx = f32(t.aim_x - t.x), dy = f32(t.aim_y - t.y);
    dset(t.flags, K2::rot_game, Val::fl(angle_from_dir(dx, dy)));
    dset(t.flags, K2::rotation_deg, Val::fl(f32(py_mod(heading_to(0.0, 0.0, dx, dy) * RAD_TO_DEG, 360.0))));
}

void fire(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w, bool count_shot) {
    FS_PROF(PR_FIRE);
    // [tv-bucc] CWeapon::Fire 0x10036dbbc-0x10036dbe1: MaxShots != 0 and shots >= MaxShots -> nothing is created or
    // counted (the caller still enters cooldown)
    if (w.has_max_shots && w.max_shots != 0 && ws.shots_this_round >= w.max_shots) return;
    const TowerSpec& ts = spec_of(c.s, t);
    if (wants_auto_aim(t, w)) {  // [dec-aim] engine.weapons.fire: re-aim before the shot
        double ax, ay;
        if (auto_aim_point(c, side, t, ts, w, &ax, &ay)) auto_set_manual_target(t, ax, ay);
    }
    const Bloons& b = side.bloons;
    i64 row = ws.has_target ? b.row_of(ws.target) : -1;
    if (row >= 0 && !b.alive[row]) row = -1;
    bool has_tp = false;
    double tpx = 0, tpy = 0;
    // [tv2-dartling] CWeapon::Fire 0x10036decb-0x10036df19: a manual-mode tower (ForwardFiring is refused) fires at
    // its manual target; the weapon's bloon target only goes to the tasks
    bool manual = (t.targeting == K2::ManualActive || t.targeting == K2::ManualPassive) && t.has_aim &&
                  !w.forward_firing;
    if (manual) {
        has_tp = true;
        tpx = t.aim_x;
        tpy = t.aim_y;
        ws.set_aim(heading_to(t.x, t.y, tpx, tpy));
    } else if (row >= 0) {
        has_tp = true;
        tpx = (double)b.x[row];
        tpy = (double)b.y[row];
        ws.set_aim(heading_to(t.x, t.y, tpx, tpy));
    } else if (t.has_aim) {
        has_tp = true;
        tpx = t.aim_x;
        tpy = t.aim_y;
        if (!(tpx == t.x && tpy == t.y)) ws.set_aim(heading_to(t.x, t.y, tpx, tpy));
    }
    // [RE-AIR] CWeapon::Fire 0x10036de4e-0x10036dec9: ForwardFiring fires along the tower rotation (+0xbc):
    // DegToRad(rot - 90) as a game angle, sim heading = that + pi/2 (aircraft.heading_from_rotation)
    double ff_rad = 0.0;
    if (w.forward_firing) {
        double rot = val_num(dget(t.flags, K2::rotation_deg), 0.0);
        ff_rad = f32(f32(f32(f32(rot) - 90.0) * PI_F) / 180.0);
        ws.set_aim(ff_rad + PI_D / 2.0);
    }
    // [verify1] CWeapon::Fire 0x10036de45: the root tasks start at CBaseTower::GetLaunchPosition, the direction to the
    // target is taken from there (0x10036e019-0x10036e024)
    double wox, woy;
    field_origin_d(side, &wox, &woy);
    double ox, oy;
    launch_position(ts, t, wox, woy, &ox, &oy);
    if ((ox != t.x || oy != t.y) && has_tp && !w.forward_firing && !manual) ws.set_aim(heading_to(ox, oy, tpx, tpy));
    bool has_mdir = false;
    double mdx = 0, mdy = 0;
    if (manual) {
        has_mdir = true;
        mdx = f32(tpx - t.x);
        mdy = f32(tpy - t.y);
        if (ts.target_is_weapon_origin) { ox = tpx; oy = tpy; }
    }
    // [tv-super] CWeapon::Fire 0x10036df1d-0x10036df89: a weapon sprite FirePosition replaces the launch position
    if (w.has_wfp) {
        weapon_launch_position(t, ws, w, wox, woy, &ox, &oy);
        if (row >= 0) {
            has_tp = true;
            tpx = (double)b.x[row];
            tpy = (double)b.y[row];
            has_mdir = false;
            ws.set_aim(heading_to(ox, oy, tpx, tpy));
            if (w.targets_independently)
                dset(ws.priv, K2::aim_dir, Val::tuple({Val::fl(f32(f32(tpx) - ox)), Val::fl(f32(f32(tpy) - oy))}));
        }
    }
    if (!manual && t.has_aim && ts.target_is_weapon_origin) { ox = t.aim_x; oy = t.aim_y; }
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
    const double aim = ws.aim();
    base.heading = aim;
    base.can_hit_camo = weapon_camo(t, ts, w);
    base.ug_ok = w.can_target_underground;
    base.snap = take_snapshot(t);  // CWeapon::Fire copies the stack
    base.snap = with_fire_modifiers(base.snap, ws);  // [package 3] + the weapon's per-fire modifiers (Temple)
    if (w.forward_firing) {
        // [verify1] CWeapon::Fire 0x10036de58-0x10036dec9: (cosf, sinf)(DegToRad(rot - 90)) * sqrtf(1)
        base.has_dir = true;
        base.dir_x = f32(std::cos(ff_rad)); base.dir_y = f32(std::sin(ff_rad)); base.dir_h = aim;
    } else if (has_mdir) {
        base.has_dir = true;
        base.dir_x = mdx; base.dir_y = mdy; base.dir_h = aim;
    } else if (has_tp) {
        // [verify1] CWeapon::Fire 0x10036e019-0x10036e024: the vector handed to the root tasks = target - launch pos
        base.has_dir = true;
        base.dir_x = f32(tpx - ox); base.dir_y = f32(tpy - oy); base.dir_h = aim;
    } else {
        // CWeapon::Fire @0x10036db8e with no target: +0xd0 (RotateToFaceTarget's last bloon - tower, ctor (0, -1))
        double dx = 0.0, dy = -1.0;
        const Val* ad = dget(ws.priv, K2::aim_dir);
        if (ad && (ad->t == Val::TUPLE || ad->t == Val::LIST) && ad->l.size() == 2) {
            dx = val_num(&ad->l[0], 0.0);
            dy = val_num(&ad->l[1], -1.0);
        }
        base.has_dir = true;
        base.dir_x = dx; base.dir_y = dy; base.dir_h = aim;
    }
    i64 tid = t.id, slot = ws.slot;
    // disabled_root_tasks, taken once before the loop (weapons.fire): [C8-5] the runtime set when present, else the
    // spec's DisabledTasks; a root task that changes the runtime set does not change this fire's
    std::vector<int> rt_dis;
    if (ws.has_disabled) rt_dis = ws.disabled_tasks;
    const std::vector<int>& dis = ws.has_disabled ? rt_dis : w.disabled_tasks;
    TCtx sub;  // [C4b] reused across the root tasks (the path buffer keeps its capacity)
    for (int i = 0; i < (int)w.tasks.size(); i++) {
        if (contains(dis, i)) continue;
        sub = base;
        sub.path.assign(1, i);
        run_task(c, w.tasks[i], sub);
    }
    if (!count_shot) return;  // [pkg7] an Overclock pick: no shot / ammo bookkeeping
    Tower* tt = side.tower(tid);  // the deque keeps `t` valid; re-fetch for clarity
    WeaponSt& wss = tt->weapons[(size_t)slot];
    wss.shots_this_round += 1;
    if (wss.has_ammo) wss.ammo -= 1;
}

// [pkg1+] engine.weapons.fire_from_bloon (CWeaponStatusEffect::FireWeapon @0x1001f918a, CViralFrostStatusEffect::
// FireWeapon @0x1001f84ab): the status effect's clone of weapon `slot` fires at bloon `row`: the root tasks start at the
// bloon, direction = bloon - CBaseTower::GetLaunchPosition (summed with no field origin, as the reference calls
// launch_position(gd, tower)), the fire-time snapshot only (no per-fire modifiers), disabled_root_tasks of the tower's
// weapon state ([C8-5] the runtime set, else the spec's DisabledTasks). The tower's weapon state is untouched. With
// `src_status` the live tasks the fire created get private["wse_src"] = (bloon id, status bit). False: no such slot.
bool fire_from_bloon(Ctx& c, Side& side, Tower& t, i64 slot, i64 row, u64 src_status) {
    const TowerSpec& ts = spec_of(c.s, t);
    const WeaponSpec* w = ts.weapon(slot);
    if (!w) return false;
    const Bloons& b = side.bloons;
    double bx = (double)b.x[row], by = (double)b.y[row];
    double lx, ly;
    launch_position(ts, t, 0.0, 0.0, &lx, &ly);
    double heading = heading_to(lx, ly, bx, by);
    i64 bid = b.id[row];
    TCtx base;
    base.side = &side;
    base.owner_player = t.owner;
    base.has_tower = true;
    base.tower_id = t.id;
    base.has_slot = true;
    base.weapon_slot = slot;
    base.ox = bx; base.oy = by;
    base.has_target = true;
    base.target_bloon = bid;
    base.has_tp = true; base.tpx = bx; base.tpy = by;
    base.has_row = true;
    base.hit_row = row;
    base.spec = t.spec;
    base.ref_slot = slot;
    base.has_heading = true;
    base.heading = heading;
    base.can_hit_camo = weapon_camo(t, ts, *w);
    base.ug_ok = w->can_target_underground;
    base.has_dir = true;
    base.dir_x = f32(f32(bx) - f32(lx)); base.dir_y = f32(f32(by) - f32(ly)); base.dir_h = heading;
    base.snap = take_snapshot(t);
    size_t n0 = side.tasks.size(), np0 = side.pending_tasks.size();
    // [C8-5] disabled_root_tasks of the tower's weapon state when it has one (the runtime set, else the spec's)
    std::vector<int> rt_dis;
    const std::vector<int>* dis = &w->disabled_tasks;
    if (slot >= 0 && slot < (i64)t.weapons.size() && t.weapons[(size_t)slot].present &&
        t.weapons[(size_t)slot].has_disabled) {
        rt_dis = t.weapons[(size_t)slot].disabled_tasks;
        dis = &rt_dis;
    }
    for (int i = 0; i < (int)w->tasks.size(); i++) {
        if (contains(*dis, i)) continue;
        TCtx sub = base;
        sub.path.assign(1, i);
        run_task(c, w->tasks[i], sub);
    }
    if (src_status) {
        // [tv2-ice] the tasks belong to the clone, deleted with the effect (~CWeaponStatusEffect @0x1001f8f23)
        static int k_wse_src = intern("wse_src");
        auto mark = [&](Task& k) {
            if (k.kind == TK_PROJECTILE)
                dset(k.p.priv, k_wse_src, Val::tuple({Val::in(bid), Val::in((i64)src_status)}));
            else
                c.report(K::unimplemented, intern("native:wse_src"));  // unreachable: IceShards fires projectiles only
        };
        for (size_t k = n0; k < side.tasks.size(); k++) mark(side.tasks[k]);
        for (size_t k = np0; k < side.pending_tasks.size(); k++) mark(side.pending_tasks[k]);
    }
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// the state machine (engine.weapons.process_weapon / _process_weapon)
// ------------------------------------------------------------------------------------------------------------

// true when the wind-up fired (CWeapon::Process returns 1 only from the Fire branch 0x10036d08f-0x10036d0a2)
FS_SPLIT static bool process_weapon_inner(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w,
                                          TowerReads* tr) {
    const TowerSpec& ts = spec_of(c.s, t);
    // [fix-weapons2] FiresOnRoundEnd (+0x160) weapons run the same machine but are begun only by the round-start
    // event: IDLE never begins firing (0x10036d0ab), a cooldown end goes IDLE even after BeginFiring (0x10036d1d7)
    bool round_start_only = w.fires_on_round_end;
    // CBaseTower::ProcessWeapon @0x1002b2d96: FindTarget for every slot. [tv2-engineer] CWeapon::Process
    // @0x10036cfd8 reads the slot enable (+0x48) only before BeginFiring: a disabled slot runs its timers
    i64 tgt;
    {
        FS_PROF(PR_FINDW);
        tgt = find_weapon_target(c, side, t, ts, w, ws, tr);
    }
    ws.has_target = tgt >= 0;
    ws.target = tgt >= 0 ? tgt : 0;
    if (ws.has_target) {
        i64 r = target_row(side.bloons, ws);  // [C10-5] = row_of(ws.target); the hint usually holds from last tick
        // [C4a] unevaluated until read (Fire, export): the same heading_to on the same values
        if (r >= 0) ws.set_aim_to(t.x, t.y, (double)side.bloons.x[r], (double)side.bloons.y[r]);
    }
    bool manual = w.manually_fired;
    if ((manual || w.starts_on_cooldown) && !round_active(side)) return false;  // timers frozen between rounds
    // [package 2] UseBloonStore (CBloonStore::Process): tower+0x261 = CanFire every tick; fires / begins only while it
    // can (fs_projectiles.cpp store_can_fire)
    bool can_store = w.use_store ? store_can_fire(c.d, side, ws, w) : true;
    if (w.use_store) {
        // CBloonStore::Process @0x100355dc3-0x100355e1d: 0 while the last slot's ManuallyFired weapon is in cooldown
        // with timer <= 8.0 (@0x100b10814; Supa-Vac)
        bool rot = can_store;
        if (rot && !t.weapons.empty()) {
            const WeaponSt& lw = t.weapons.back();
            const WeaponSpec* ls = ts.weapon((i64)t.weapons.size() - 1);
            if (lw.present && &lw != &ws && ls && ls->manually_fired && lw.phase == WP_COOLDOWN && lw.timer <= 8.0)
                rot = false;
        }
        dset_bo(t.flags, K2::can_rotate, rot);
    }
    if (ws.phase == WP_WINDUP) {
        rotate_to_face_target(side, t, ws, w);
        ws.timer = f32(ws.timer + DT);
        if (ws.timer >= effective_fire_delay(t, w) && can_store) {
            if (w.use_store && ws.has_target) {
                static int k_store = intern("bloon_store");
                Val* st = dget_mut(ws.priv, k_store);
                if (!st) {
                    ws.priv.push_back(KV{k_store, Val::list({})});
                    st = &ws.priv.back().v;
                }
                st->l.push_back(Val::in(ws.target));
            }
            fire(c, side, t, ws, w);
            enter_cooldown(ws);
            if (manual) dpop(t.flags, KS::ability_target);  // [pkg7] an Overclock pick is used by this Fire only
            return true;
        }
        return false;
    }
    if (ws.phase == WP_COOLDOWN) {
        ws.timer = f32(ws.timer + DT);
        if (sub_tap_to_idle(ws)) return false;  // [pkg7] [seg-a] a tower-targeted ability's tap: IDLE, screen open
        if (f32(effective_cooldown(t, ws, w) - ws.timer) <= 0.0) {
            // [C10-5] the empty-list test first: std::find on an int vector is a wmemchr call even when empty
            if (manual || !slot_enabled(t, ws.slot) ||
                (!w.disabled_on_modes.empty() && contains(w.disabled_on_modes, t.targeting)) ||
                !begin_firing(side, t, ws, w) || round_start_only) {
                ws.phase = WP_IDLE;
                ws.timer = 0.0;
            }
        }
        return false;
    }
    if (manual || !slot_enabled(t, ws.slot) || round_start_only) return false;
    if (!w.disabled_on_modes.empty() && contains(w.disabled_on_modes, t.targeting)) return false;  // [C10-5] as above
    if (!can_store) return false;  // CBloonStore::Process: IDLE begins firing only while CanFire
    begin_firing(side, t, ws, w);
    return false;
}

// [C9-3] `tr`: the per-tower reads of process_tower (nullptr: read per slot, e.g. for an aircraft); the spotter pop
// scans the flags only while the mirror says the key may be present
static inline bool process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w, TowerReads* tr) {
    FS_PROF(PR_WEAPON);
    bool fired = process_weapon_inner(c, side, t, ws, w, tr);
    t.spot_camo = false;
    if (t.flag_spotter) {
        dpop(t.flags, K2::spotter);
        t.flag_spotter = false;
    }
    return fired;
}

bool process_weapon(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    return process_weapon(c, side, t, ws, w, nullptr);
}

// ------------------------------------------------------------------------------------------------------------
// round hooks: weapons.on_round_start
// ------------------------------------------------------------------------------------------------------------

// engine.weapons.reset_for_round: the round-start reset (@0x10036c9b4) enters the cooldown only with
// SpreadCooldownOverRound, the spawn reset (@0x10036cbd4) always
static void reset_for_round(Side& side, WeaponSt& ws, const WeaponSpec& w, bool round_start = false) {
    if (w.reload_on_round_start && w.has_total_ammo) {
        ws.has_ammo = true;
        ws.ammo = w.total_ammo;
    }
    if (w.allow_firing_only_on_round_start) {
        ws.shots_this_round = 0;
        i64 mx = w.max_shots_or_1;
        if (w.spread_cooldown) {  // collectables.spread_cooldown
            ws.has_cd_override = true;
            ws.cd_override = f32(f32(side.round.spawn_window) / (double)std::max((i64)1, mx));
            enter_cooldown(ws);
        } else if (!round_start) {
            enter_cooldown(ws);
        }
    }
}

static void fire_on_round_start(Ctx& c, Side& side, Tower& t, WeaponSt& ws, const WeaponSpec& w) {
    if (!slot_enabled(t, ws.slot) || ws.phase != WP_IDLE) return;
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
            if (w->bank.has_max_money && t->bank.present) bank_apply_interest(c, side, *t);  // fs_collectables.cpp
            // [sim-audit r9] UnknownsConfig.fresh_round_end_weapon "skip_creation_tick": a weapon created this tick
            // (the input ran before this round-start event) does not fire at it
            if (w->fires_on_round_end &&
                std::find(c.fresh_weapons.begin(), c.fresh_weapons.end(), std::make_pair(t->id, ws.slot)) ==
                    c.fresh_weapons.end())
                fire_on_round_start(c, side, *t, ws, *w);
            ws.has_target = false;
            // [eng-cobra] engine.weapons._round_start_reload (INFERRED, pro records): an AllowFiringOnlyOnRoundStart
            // weapon with a TotalAmmo (Wired Funds) is refilled at the round-start event only, not the spawn reset
            if (w->allow_firing_only_on_round_start && w->has_total_ammo) {
                ws.has_ammo = true;
                ws.ammo = w->total_ammo;
            }
            reset_for_round(side, ws, *w, true);
        }
    }
}

}  // namespace fs
