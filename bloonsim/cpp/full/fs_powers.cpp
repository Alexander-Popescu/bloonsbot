// Package 8 (wave 2): power activation (match.powers.activate_power) and the power-tower contexts of
// engine.tasks.powers_tower / powers_track. State structs: fs_powers.h (included by fs.h).
//
// Statement-by-statement port of the reference for the powers bloonsim/fast/powers.py compiles (every other power
// is refused there with a precise reason, so its tick runs on Python):
//  * category Tower (Tower Boost family): CGameScreen::ActivateTowerBoost -> CPowerFactory::FirePowerTasks with no
//    tower, origin (0, 0), weapon slot 0, no task reference (path () for every root task), extra["power"]; the
//    TowerModifier fire-time handler and its live task are package 4's (fs_modifiers.cpp);
//  * category Track, PlacementMode Tower (Red Hot Spikes, Bundles, Glue, Lots Of Glue, Acid): the drop point check
//    (_track_power_placement_ok: radius footprint mask test, then engine.placement.can_place), a transient power
//    tower (kind "power", MINSTD seed, not in side.towers; side.stats["power_towers"]), then
//    powers_track.power_context (task reference ("weapon", folder, file), launch position, the First / Last / Close
//    / Strong weapon target with camo and underground eligible, camo from the weapon / tower) except for the legacy
//    Red Hot Spikes context (no reference, path (), no camo, origin = the drop point, the TaskSpec embedded in
//    private["task"]); root projectiles get no bloon (powers_track.root_task_context).
// Unity build: fs_actions.cpp (mask_allows, can_place) and fs_match.cpp (make_result) are included before this file.
#include "fs_decl.h"

namespace fs {

namespace KP {
static int task, power_towers, PowerEnergyCost, R_POWER_INVALID_TARGET;
}

void init_keys_powers() {
    KP::task = intern("task");
    KP::power_towers = intern("power_towers");
    KP::PowerEnergyCost = intern("PowerEnergyCost");
    KP::R_POWER_INVALID_TARGET = intern("power_invalid_target");
}

// ------------------------------------------------------------------------------------------------------------
// static data: the "power" entry of a spec pack (bloonsim/fast/powers.py compile_power_spec; keep in sync)
// ------------------------------------------------------------------------------------------------------------

static bool pw_pair(PyObject* o, bool* has, double* a, double* b) {
    if (o == Py_None) { *has = false; return true; }
    Seq s(o);
    if (!s.ok() || s.size() != 2 || !as_f64(s[0], a) || !as_f64(s[1], b)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "power pack pair");
        return false;
    }
    *has = true;
    return true;
}

bool power_spec_from(PyObject* d, TowerSpec* ts) {
    PyObject* p = PyDict_GetItemString(d, "power");  // borrowed; absent = a tower spec
    if (!p || p == Py_None) return true;
    if (!PyDict_Check(p)) { PyErr_SetString(PyExc_TypeError, "power pack must be a dict"); return false; }
    auto ps = std::make_shared<PowSpec>();
    PyObject* name = getk(p, "name");
    PyObject* cat = getk(p, "category");
    PyObject* tt = getk(p, "tower_type");
    PyObject* fp = getk(p, "fp");
    PyObject* pos = getk(p, "pos");
    PyObject* roots = getk(p, "roots");
    PyObject* launch = getk(p, "launch");
    PyObject* mode = getk(p, "target_mode");
    if (!name || !cat || !tt || !fp || !pos || !roots || !launch || !mode) return false;
    ps->name = intern(name);
    ps->category = intern(cat);
    ps->tower_type = intern(tt);
    i64 kind;
    bool ok = dk_i64(p, "kind", &kind) && dk_bool(p, "legacy", &ps->legacy) &&
              dk_bool(p, "ignore_default", &ps->ignore_default) && dk_i64(p, "seed", &ps->seed) &&
              dk_f64(p, "target_range", &ps->target_range) && dk_bool(p, "camo", &ps->camo) &&
              dk_bool(p, "ug", &ps->ug) && pw_pair(pos, &ps->has_pos, &ps->pos_x, &ps->pos_y) &&
              pw_pair(launch, &ps->has_launch, &ps->launch_dx, &ps->launch_dy);
    if (!ok) return false;
    ps->kind = (int)kind;
    ps->target_mode = mode == Py_None ? -1 : intern(mode);
    if (fp != Py_None) {  // (in_water, on_land, on_path, anywhere, can_be_overlapped, radius, w, h); use_radius True
        Seq s(fp);
        TowerDefA& f = ps->fp;
        if (!s.ok() || s.size() != 8 || !as_bool(s[0], &f.in_water) || !as_bool(s[1], &f.on_land) ||
            !as_bool(s[2], &f.on_path) || !as_bool(s[3], &f.anywhere) || !as_bool(s[4], &f.can_be_overlapped) ||
            !as_f64(s[5], &f.radius) || !as_f64(s[6], &f.w) || !as_f64(s[7], &f.h)) {
            if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "power footprint");
            return false;
        }
        f.name = ps->tower_type;
        f.use_radius = true;
        ps->has_fp = true;
    }
    Seq rs(roots);
    if (!rs.ok()) return false;
    for (Py_ssize_t i = 0; i < rs.size(); i++) ps->roots.push_back(Val::ob(rs[i]));
    ts->pw = std::move(ps);
    return true;
}

static int power_spec_index(const Data& d, int power) {
    auto it = d.spec_index.find("power|" + str_of(power));
    if (it == d.spec_index.end()) return -1;
    const TowerSpec& ts = *d.specs[(size_t)it->second];
    return (ts.pw && ts.pw->kind != PW_NONE && ts.weapon(0)) ? it->second : -1;
}

bool pw_native(const Data& d, int power) { return power >= 0 && power_spec_index(d, power) >= 0; }

// ------------------------------------------------------------------------------------------------------------
// category Tower: powers_tower.activate_tower_power / fire_tower_power_tasks
// ------------------------------------------------------------------------------------------------------------

static void fire_tower_power(Ctx& c, int player, int spec, const PowSpec& ps) {
    if (ps.ignore_default) return;  // rules+0x9b TowerBoostIgnoreDefaultBehaviour: no FirePowerTasks
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    // TaskContext(side, owner_player=player, tower=None, weapon_slot=0, origin=(0, 0), target_point=None,
    // extra={"power", "weapon_target_range"}, can_hit_camo=True); no reference: run_tasks passes it unchanged
    // (path ()). _uses_target is false for every compiled tower power (static refusal otherwise).
    TCtx t;
    t.side = &c.s.sides[(size_t)player];
    t.owner_player = player;
    t.has_slot = true;
    t.weapon_slot = 0;
    t.can_hit_camo = true;
    t.power = ps.name;
    t.spec = spec;
    t.ref_slot = 0;
    for (const TaskNode& n : w.tasks) {
        TCtx ct = t;
        run_task(c, n, ct);
    }
}

// ------------------------------------------------------------------------------------------------------------
// category Track, PlacementMode Tower: match.powers._fire_power_tasks + powers_track.power_context / run_root_tasks
// ------------------------------------------------------------------------------------------------------------

// match.powers._track_power_placement_ok (default UnknownsConfig: the PlacementRadius circle, then the overlap test)
static bool placement_ok(Ctx& c, Side& side, const PowSpec& ps, double x, double y) {
    if (!ps.has_fp) return false;
    const MaskData* m = c.d.act.mask(side.map_name, side.map_side);
    if (!m) return false;
    if (!mask_allows(*m, ps.fp, x, y)) return false;
    const TowerDefA* td = c.d.act.tower(ps.tower_type);
    if (!td) return false;
    bool has_block = false;
    i64 block = 0;
    return can_place(c, side, *td, x, y, &has_block, &block) < 0;
}

static void stats_list_append(Stats& st, int key, i64 v) {  // stats.setdefault(key, []).append(v)
    Stat* s = st.find(key);
    if (!s) {
        Stat ns;
        ns.key = key;
        ns.kind = Stat::LIST;
        st.e.push_back(std::move(ns));
        s = &st.e.back();
    }
    s->list.push_back(v);
}

static void fire_track_placed(Ctx& c, int caster, int spec, const PowSpec& ps, double x, double y) {
    Side& side = c.s.sides[(size_t)caster];
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    Tower pt;  // TowerState(kind="power", owner=caster, rng_state=_power_tower_seed): not in side.towers
    pt.id = c.s.new_id();
    pt.type_name = ps.tower_type;
    pt.x = f32(x);
    pt.y = f32(y);
    pt.kind = K2::k_power;
    pt.owner = caster;
    pt.placed_tick = c.tick;
    pt.rng_state = ps.seed;
    pt.spec = spec;
    pt.targeting = K2::First;
    stats_list_append(side.stats, KP::power_towers, pt.id);
    TCtx t;
    t.side = &side;
    t.owner_player = caster;
    t.has_tower = true;
    t.tower_id = pt.id;
    t.ptower = &pt;
    t.has_slot = true;
    t.weapon_slot = 0;
    t.ox = pt.x;
    t.oy = pt.y;
    t.has_tp = true;
    t.tpx = pt.x;
    t.tpy = pt.y;
    t.power = ps.name;
    t.spec = spec;
    t.ref_slot = 0;
    if (!ps.legacy) {
        // powers_track.power_context: launch position (world float32 sum), weapon target, camo, underground
        float fox, foy;
        field_origin(side, &fox, &foy);
        double lx = pt.x, ly = pt.y;
        if (ps.has_launch) {
            lx = world_add_w(pt.x, ps.launch_dx, (double)fox);
            ly = world_add_w(pt.y, ps.launch_dy, (double)foy);
        }
        i64 target = -1;
        if (ps.target_mode >= 0) {  // CBloonManager::Get{First,Last,Closest,Strongest}Bloon, empty filter
            std::vector<i64> rows;
            rows_in_range(c.d, side, pt.x, pt.y, ps.target_range, true, true, &rows);
            if (!rows.empty()) target = find_target(c, side, rows, ps.target_mode, pt.x, pt.y, 0.0, 0.0);
        }
        t.ug_ok = ps.ug;
        t.ox = f32(lx);
        t.oy = f32(ly);
        t.tpx = f32(lx);
        t.tpy = f32(ly);
        t.can_hit_camo = ps.camo;
        if (target >= 0) {
            t.has_target = true;
            t.target_bloon = target;
            i64 r = side.bloons.row_of(target);
            if (r >= 0) {  // CWeapon::Fire: dir = target - launch position (float32)
                double dx = f32((double)side.bloons.x[(size_t)r] - lx);
                double dy = f32((double)side.bloons.y[(size_t)r] - ly);
                double h = std::atan2(dx, -dy);
                t.has_heading = true;
                t.heading = h;
                t.has_dir = true;
                t.dir_x = dx;
                t.dir_y = dy;
                t.dir_h = h;
            }
        }
    }
    for (size_t i = 0; i < w.tasks.size(); i++) {
        const TaskNode& n = w.tasks[i];
        TCtx ct = t;
        if (n.type == TT_PROJECTILE) ct.has_target = false;  // root_task_context: root projectiles get no bloon
        // legacy: no reference, every root task runs with path () (exported so: the weapon ref is ()); the internal
        // path keeps the root index so an imported projectile finds its node again
        ct.path.assign(1, (int)i);
        size_t before = side.tasks.size();
        run_task(c, n, ct);
        if (ps.legacy && n.type == TT_PROJECTILE && side.tasks.size() == before + 1 && i < ps.roots.size()) {
            Task& nt = side.tasks.back();  // spawn_projectile: private["task"] = task (the first key) without a ref
            if (nt.kind == TK_PROJECTILE) nt.p.priv.insert(nt.p.priv.begin(), KV{KP::task, ps.roots[i]});
        }
    }
}

// ------------------------------------------------------------------------------------------------------------
// activation (match.powers.activate_power)
// ------------------------------------------------------------------------------------------------------------

static bool num_val(const Val& v, double* out) {
    if (v.t == Val::FLT) { *out = v.f; return true; }
    if (v.t == Val::INT) { *out = (double)v.i; return true; }
    return false;
}

ActionRes pw_activate(Ctx& c, const PendingAction& a) {
    int player = (int)a.player;
    Player& p = c.s.players[(size_t)player];
    PowerTracker* t = nullptr;
    for (auto& tr : p.powers)
        if (tr.power == a.power) { t = &tr; break; }
    if (!t) return make_result(c, a, false, K::R_NOT_IN_LOADOUT);
    // (Power Lock: the sabotage profile counter lives in live tasks the bridge refuses)
    if (t->uses >= t->max_uses) return make_result(c, a, false, K::R_POWER_NO_USES);
    if (p.global_power_lock > 0.0) return make_result(c, a, false, K::R_POWER_LOCKED);
    if (t->elapsed < cooldown_of(c.s, c.d, player, t->pidx)) return make_result(c, a, false, K::R_POWER_NOT_READY);
    const PowerDef& pd = c.d.powers[(size_t)t->pidx];
    int spec = power_spec_index(c.d, pd.name);
    const PowSpec& ps = *c.d.specs[(size_t)spec]->pw;
    PyObject* act = PyObject_GetAttrString(a.obj, "action");
    PyObject* ax = PyObject_GetAttrString(act, "x");
    PyObject* ay = PyObject_GetAttrString(act, "y");
    Py_DECREF(act);
    Val vx, vy;
    val_from_py(ax, &vx);
    val_from_py(ay, &vy);
    Py_XDECREF(ax);
    Py_XDECREF(ay);
    double x = 0.0, y = 0.0;
    if (ps.kind == PW_TRACK_PLACED) {
        if (ps.has_pos && (vx.is_none() || vy.is_none())) {
            vx = Val::fl(ps.pos_x);
            vy = Val::fl(ps.pos_y);
        }
        if (!num_val(vx, &x) || !num_val(vy, &y) || !placement_ok(c, c.s.sides[(size_t)player], ps, x, y))
            return make_result(c, a, false, KP::R_POWER_INVALID_TARGET);
        // _limited_amount_reached: UnknownsConfig.track_power_limited_amount_cap is None
    }
    // CPowerButton::UsePower: energy, CPowerPlayedEvent, tracker.Use, global lock
    if (c.d.rules.power_energy_cost > 0.0) c.report(K::unimplemented, KP::PowerEnergyCost);
    t->uses += 1;
    t->elapsed = 0.0;
    p.global_power_lock = f32(c.d.rules.power_global_cooldown);
    if (ps.kind == PW_TOWER) fire_tower_power(c, player, spec, ps);
    else fire_track_placed(c, player, spec, ps, x, y);  // track_power_charges_base_cost is False
    Dict data;
    data.push_back(KV{K::power, Val::st(pd.name)});
    data.push_back(KV{K::category, Val::st(pd.category)});
    data.push_back(KV{K::uses, Val::in(t->uses)});
    data.push_back(KV{K::x, vx});
    data.push_back(KV{K::y, vy});
    c.emit(K::EV_POWER_ACTIVATED, player, player, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::power, Val::st(pd.name)});
    res.info.push_back(KV{K::uses, Val::in(t->uses)});
    return res;
}

}  // namespace fs
