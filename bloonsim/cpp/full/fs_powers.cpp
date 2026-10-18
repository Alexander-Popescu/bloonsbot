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
static int task, power_towers, PowerEnergyCost, R_POWER_INVALID_TARGET, sabotage_power, target_tower_id, task_type,
    power_expired, sabotage_profile, DisableUIFeature, AddCashMult, UITowerCostMult, Sabotage;
// powers_sabotage.CASH_SOURCE_FLAG: economy.CashSource value -> eMoneySource flag
static std::vector<std::pair<int, i64>> cash_flags;
}

void init_keys_powers() {
    using namespace KP;
#define I(v, s) v = intern(s);
    I(task, "task") I(power_towers, "power_towers") I(PowerEnergyCost, "PowerEnergyCost")
    I(R_POWER_INVALID_TARGET, "power_invalid_target") I(sabotage_power, "sabotage_power")
    I(target_tower_id, "target_tower_id") I(task_type, "task_type") I(power_expired, "power_expired")
    I(sabotage_profile, "sabotage_profile") I(DisableUIFeature, "DisableUIFeature") I(AddCashMult, "AddCashMult")
    I(UITowerCostMult, "UITowerCostMult") I(Sabotage, "Sabotage")
#undef I
    const std::pair<const char*, i64> flags[] = {{"income", 0x4}, {"sell", 0x2}, {"collectable", 0x80}, {"bank", 0x80},
                                                 {"power", 0x8}, {"pop", 0x20}, {"tax", 0x10}, {"leak", 0x40},
                                                 {"per_leak", 0x40}, {"round", 0x100}};
    cash_flags.clear();
    for (auto& f : flags) cash_flags.emplace_back(intern(f.first), f.second);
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
              dk_bool(p, "ug", &ps->ug) && dk_bool(p, "pick_tower", &ps->pick_tower) &&
              dk_bool(p, "fire_at", &ps->fire_at) && pw_pair(pos, &ps->has_pos, &ps->pos_x, &ps->pos_y) &&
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

// the transient power tower of match.powers._fire_power_tasks: TowerState(kind="power", owner=caster,
// rng_state=_power_tower_seed) at (f32 x, f32 y), not in side.towers; side.stats["power_towers"] gets its id
static void make_power_tower(Ctx& c, Side& side, int caster, int spec, const PowSpec& ps, double x, double y,
                             Tower* pt) {
    pt->id = c.s.new_id();
    pt->type_name = ps.tower_type;
    pt->x = f32(x);
    pt->y = f32(y);
    pt->kind = K2::k_power;
    pt->owner = caster;
    pt->placed_tick = c.tick;
    pt->rng_state = ps.seed;
    pt->spec = spec;
    pt->targeting = K2::First;
    stats_list_append(side.stats, KP::power_towers, pt->id);
}

// match.powers._fire_power_tasks for a non-Track power: TaskContext(side=field, owner_player=caster, tower=power
// tower or None, weapon_slot=0, origin=(x, y) or (0, 0), target_point=origin if a tower else None,
// extra={"power"}); no reference: run_tasks passes it unchanged (path () for every root task). ``camo``: the
// can_hit_camo of powers_tower.fire_tower_power_tasks (True; False otherwise).
static void fire_power_tasks(Ctx& c, int caster, int field, int spec, const PowSpec& ps, bool at, double x, double y,
                             bool camo) {
    Side& side = c.s.sides[(size_t)field];
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    Tower pt;
    TCtx t;
    t.side = &side;
    t.owner_player = caster;
    t.has_slot = true;
    t.weapon_slot = 0;
    t.can_hit_camo = camo;
    t.power = ps.name;
    t.spec = spec;
    t.ref_slot = 0;
    if (at) {
        make_power_tower(c, side, caster, spec, ps, x, y, &pt);
        t.has_tower = true;
        t.tower_id = pt.id;
        t.ptower = &pt;
        t.ox = pt.x;
        t.oy = pt.y;
        t.has_tp = true;
        t.tpx = pt.x;
        t.tpy = pt.y;
    }
    for (const TaskNode& n : w.tasks) {
        TCtx ct = t;
        run_task(c, n, ct);
    }
}

// powers_tower.activate_tower_power / fire_tower_power_tasks: _uses_target is false for every compiled tower power
// (static refusal otherwise), so no GetStrongestBloon
static void fire_tower_power(Ctx& c, int player, int spec, const PowSpec& ps) {
    if (ps.ignore_default) return;  // rules+0x9b TowerBoostIgnoreDefaultBehaviour: no FirePowerTasks
    fire_power_tasks(c, player, player, spec, ps, false, 0.0, 0.0, true);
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

static void fire_track_placed(Ctx& c, int caster, int spec, const PowSpec& ps, double x, double y) {
    Side& side = c.s.sides[(size_t)caster];
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    Tower pt;
    make_power_tower(c, side, caster, spec, ps, x, y, &pt);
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
    // [pw-sabotage] Power Lock: CPowerButton::Process disables every power button while profile+0x364 > 0
    if (pw_ui_disabled(c.s, player, PWF_POWERS)) return make_result(c, a, false, K::R_POWER_LOCKED);
    if (t->uses >= t->max_uses) return make_result(c, a, false, K::R_POWER_NO_USES);
    if (p.global_power_lock > 0.0) return make_result(c, a, false, K::R_POWER_LOCKED);
    if (t->elapsed < cooldown_of(c.s, c.d, player, t->pidx)) return make_result(c, a, false, K::R_POWER_NOT_READY);
    const PowerDef& pd = c.d.powers[(size_t)t->pidx];
    int spec = power_spec_index(c.d, pd.name);
    const PowSpec& ps = *c.d.specs[(size_t)spec]->pw;
    PyObject* act = PyObject_GetAttrString(a.obj, "action");
    PyObject* ax = PyObject_GetAttrString(act, "x");
    PyObject* ay = PyObject_GetAttrString(act, "y");
    PyObject* att = PyObject_GetAttrString(act, "target_tower_id");
    Py_DECREF(act);
    Val vx, vy, vtt;
    val_from_py(ax, &vx);
    val_from_py(ay, &vy);
    val_from_py(att, &vtt);  // None or an int (bridge._power_action_reason)
    Py_XDECREF(ax);
    Py_XDECREF(ay);
    Py_XDECREF(att);
    double x = 0.0, y = 0.0;
    Val ttid = Val::none();
    if (ps.pick_tower) {
        // Knock Out (TargetTower): sab.knock_out_target on the victim (TargetingSide Opponent): one of its towers,
        // not an aircraft, not a transient power tower, not sold; the action's position becomes the tower's
        const Tower* tt = vtt.t == Val::INT ? c.s.sides[(size_t)(1 - player)].tower(vtt.i) : nullptr;
        const Val* sold = tt ? dget(tt->flags, K2::sold) : nullptr;
        if (!tt || tt->kind == K2::k_aircraft || tt->kind == K2::k_power || (sold && sold->truthy()))
            return make_result(c, a, false, KP::R_POWER_INVALID_TARGET);
        vx = Val::fl(tt->x);
        vy = Val::fl(tt->y);
        ttid = Val::in(tt->id);
    }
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
    int target_side = player;
    if (ps.kind == PW_TOWER) {
        fire_tower_power(c, player, spec, ps);
    } else if (ps.kind == PW_SABOTAGE) {
        // [pw-sabotage] sab.post_activation: event 51 -> FirePowerTasks on the victim's own field
        Dict pl;
        pl.push_back(KV{K::power, Val::st(pd.name)});
        pl.push_back(KV{K::caster, Val::in(player)});
        pl.push_back(KV{K::target, Val::in(1 - player)});
        pl.push_back(KV{K::x, vx});
        pl.push_back(KV{K::y, vy});
        pl.push_back(KV{KP::target_tower_id, ttid});
        post(c, player, KP::sabotage_power, std::move(pl));
        target_side = 1 - player;
    } else {
        fire_track_placed(c, player, spec, ps, x, y);  // track_power_charges_base_cost is False
    }
    Dict data;
    data.push_back(KV{K::power, Val::st(pd.name)});
    data.push_back(KV{K::category, Val::st(pd.category)});
    data.push_back(KV{K::uses, Val::in(t->uses)});
    data.push_back(KV{K::x, vx});
    data.push_back(KV{K::y, vy});
    c.emit(K::EV_POWER_ACTIVATED, player, target_side, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::power, Val::st(pd.name)});
    res.info.push_back(KV{K::uses, Val::in(t->uses)});
    return res;
}

// ------------------------------------------------------------------------------------------------------------
// arrivals (match.network handlers: powers_sabotage.on_message)
// ------------------------------------------------------------------------------------------------------------

bool pw_on_message(Ctx& c, const NetMsg& m) {
    if (m.kind != KP::sabotage_power) return false;
    const Val* pv = dget(m.payload, K::power);
    int spec = (pv && pv->t == Val::STR) ? power_spec_index(c.d, pv->s) : -1;
    if (spec < 0) return false;  // unreachable: bridge.check_supported refuses the message
    const PowSpec& ps = *c.d.specs[(size_t)spec]->pw;
    i64 target = payload_int(m.payload, K::target, 1 - m.sender);
    i64 caster = payload_int(m.payload, K::caster, m.sender);
    const Val* vx = dget(m.payload, K::x);
    const Val* vy = dget(m.payload, K::y);
    double x = 0.0, y = 0.0;
    bool at = ps.fire_at && vx && vy && num_val(*vx, &x) && num_val(*vy, &y);
    fire_power_tasks(c, (int)caster, (int)target, spec, ps, at, x, y, false);
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// the profile tasks (powers_sabotage.sabotage_profile_task / live_sabotage_profile_task) and their effects
// ------------------------------------------------------------------------------------------------------------

bool pw_node_from(PyObject* d, TaskNode* n) {
    auto s = std::make_shared<PwNode>();
    PyObject* tt = getk(d, "pw_type");
    if (!tt) return false;
    s->task_type = intern(tt);
    bool ok = dk_f64(d, "duration_time", &s->duration_time) && dk_i64(d, "duration_round", &s->duration_round) &&
              dk_bool(d, "disable_abilities", &s->disable_abilities) && dk_bool(d, "disable_powers", &s->disable_powers) &&
              dk_bool(d, "disable_selling", &s->disable_selling) && dk_f64(d, "multiplier", &s->multiplier) &&
              dk_i64(d, "source_mask", &s->source_mask);
    if (!ok) return false;
    n->pwn = std::move(s);
    return true;
}

void pw_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    const PwNode& n = *node.pwn;
    Side& side = *t.side;
    Task task;
    task.kind = TK_PW_PROFILE;
    task.pw.make();
    PwTask& s = *task.pw;
    s.id = c.s.new_id();
    task.c.id = s.id;
    s.task_type = n.task_type;
    s.player = side.index;
    s.power = t.power >= 0 ? t.power : K::empty;  // str(tctx.extra.get("power", ""))
    s.caster = t.owner_player;
    s.duration_time = n.duration_time;
    s.duration_round = n.duration_round;
    s.end_round = n.duration_round > 0 ? side.round.round + n.duration_round : 0;
    s.disable_abilities = n.disable_abilities;
    s.disable_powers = n.disable_powers;
    s.disable_selling = n.disable_selling;
    s.multiplier = n.multiplier;
    s.source_mask = n.source_mask;
    add_live_task(c, side, std::move(task));
}

static void profile_terminate(Ctx& c, Side& side, Task& task) {
    if (!task.alive) return;
    task.alive = false;
    const PwTask& s = *task.pw;
    Dict data;
    data.push_back(KV{K::power, Val::st(s.power)});
    data.push_back(KV{KP::task, Val::in(s.id)});
    data.push_back(KV{KP::task_type, Val::st(s.task_type)});
    c.emit(KP::power_expired, (int)s.caster, (int)side.index, std::move(data));
}

void pw_process_live(Ctx& c, Side& side, Task& task) {
    if (task.kind != TK_PW_PROFILE) return;
    PwTask& s = *task.pw;
    s.elapsed = f32(s.elapsed + DT);
    if (s.duration_time > 0.0 && s.elapsed >= s.duration_time) {
        profile_terminate(c, side, task);
        return;
    }
    if (s.duration_round > 0 && side.round.round == s.end_round) profile_terminate(c, side, task);
}

// alive profile tasks of a type, creation order (side.tasks, then the pending ones)
template <class F>
static void each_profile(const Side& side, int type, F f) {
    for (auto& t : side.tasks)
        if (t.kind == TK_PW_PROFILE && t.alive && t.pw->task_type == type) f(*t.pw);
    for (auto& t : side.pending_tasks)
        if (t.kind == TK_PW_PROFILE && t.alive && t.pw->task_type == type) f(*t.pw);
}

bool pw_ui_disabled(const State& s, int player, int feature) {
    bool out = false;
    each_profile(s.sides[(size_t)player], KP::DisableUIFeature, [&](const PwTask& t) {
        out = out || (feature == PWF_ABILITIES ? t.disable_abilities
                      : feature == PWF_POWERS  ? t.disable_powers
                                               : t.disable_selling);
    });
    return out;
}

double pw_money_mult(const State& s, i64 player, int source) {
    const Side& side = s.sides[(size_t)player];
    if (side.tasks.empty() && side.pending_tasks.empty()) return 1.0;
    i64 flag = 0;
    for (auto& f : KP::cash_flags)
        if (f.first == source) { flag = f.second; break; }
    double mult = 1.0;  // f32(1.0)
    if (!flag) return mult;
    each_profile(side, KP::AddCashMult, [&](const PwTask& t) {
        if (t.source_mask & flag) mult = f32(mult * t.multiplier);
    });
    return mult;
}

// powers_sabotage.ui_gate_price + match._do_place's gate: trunc(f32(f32(prototype price) * product)), refused when
// cash < it (cash_gated is True natively)
bool pw_place_gate(Ctx& c, const PendingAction& a, int player, double base, ActionRes* res) {
    bool any = false;
    double mult = 1.0;
    each_profile(c.s.sides[(size_t)player], KP::UITowerCostMult, [&](const PwTask& t) {
        any = true;
        mult = f32(mult * t.multiplier);
    });
    if (!any) return false;
    const double OFF = -1.0e6;  // match.OFF_FIELD_COORD
    double proto = tower_price(c, player, base, nullptr, OFF, OFF, -1);
    double gate = (double)py_int(f32(f32(proto) * mult));
    if (gate <= c.s.players[(size_t)player].cash) return false;
    *res = make_result(c, a, false, K::R_INSUFFICIENT_CASH);
    res->info.push_back(KV{K::cost, Val::fl(gate)});
    return true;
}

// ---- import / export (bloonsim/fast/powers.py task_pack / task_unpack; keep in sync) ----
// ("sabotage_profile", id, task_type, player, power, caster, duration_time, duration_round, end_round, elapsed,
//  disable_abilities, disable_powers, disable_selling, multiplier, source_mask, alive)

int pw_task_kind_of(const char* name) { return std::strcmp(name, "sabotage_profile") == 0 ? TK_PW_PROFILE : -1; }

bool pw_task_from(PyObject* o, Task& task) {
    Seq s(o);
    if (!s.ok() || s.size() != 16) { PyErr_SetString(PyExc_ValueError, "sabotage_profile tuple"); return false; }
    task.kind = TK_PW_PROFILE;
    task.pw.make();
    PwTask& t = *task.pw;
    bool ok = as_i64(s[1], &t.id) && as_i64(s[3], &t.player) && as_i64(s[5], &t.caster) &&
              as_f64(s[6], &t.duration_time) && as_i64(s[7], &t.duration_round) && as_i64(s[8], &t.end_round) &&
              as_f64(s[9], &t.elapsed) && as_bool(s[10], &t.disable_abilities) && as_bool(s[11], &t.disable_powers) &&
              as_bool(s[12], &t.disable_selling) && as_f64(s[13], &t.multiplier) && as_i64(s[14], &t.source_mask) &&
              as_bool(s[15], &task.alive);
    if (!ok) return false;
    t.task_type = intern(s[2]);
    t.power = intern(s[4]);
    task.c.id = t.id;
    return true;
}

PyObject* pw_task_to(const Task& task) {
    const PwTask& t = *task.pw;
    return Py_BuildValue("(OLOLOLdLLdOOOdLO)", pystr(KP::sabotage_profile), t.id, pystr(t.task_type), t.player,
                         pystr(t.power), t.caster, t.duration_time, t.duration_round, t.end_round, t.elapsed,
                         t.disable_abilities ? Py_True : Py_False, t.disable_powers ? Py_True : Py_False,
                         t.disable_selling ? Py_True : Py_False, t.multiplier, t.source_mask,
                         task.alive ? Py_True : Py_False);
}

}  // namespace fs
