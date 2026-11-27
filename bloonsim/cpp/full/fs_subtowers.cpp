// Wave 2, package 7 (docs/simulator/cpp_resync_b.md section B7): sub-towers and abilities, ported statement by
// statement from the Python reference (see fs_subtowers.h for the files):
//   * tower lifetimes (B-13): towers.tick_lifetime / _lifetime_runs, called first by fs_towers.cpp process_tower;
//   * the TOWERS phase pending join (B-17): CreateTower sub-towers are skipped while flags["pending_add"] is set and
//     join after the loop (flag dropped, draw sort);
//   * the CreateTower task (B-21, B-131): subtowers.create_subtower + towers.create_tower(kind="subtower");
//   * RandomFire OnlyTargetPlacementLocations (core._random_fire_sub_tasks / _placement_ok, the sentry and Shadow
//     Double placement search) through fs_actions.cpp can_place (engine.placement.can_place);
//   * abilities (B-23, B-24): the OverclockTask, abilities.use_ability's tap / pick of a tower-targeted ability,
//     overclock_target_ok; fs_weapons.cpp calls sub_tap_to_idle (the COOLDOWN tap branch) and pops ability_target;
//   * remove_tower's BoostReducer flag (B-11; children / unlink: fs_aircraft.cpp air_remove_children).
//
// Unity build: included after fs_actions.cpp / fs_aircraft.cpp, so their file-static helpers (can_place, new_weapon,
// draw_sort_towers, fire_placement_sequence) and fs_weapons.cpp's reset_for_round / fs_collectables.cpp's
// random_point are visible here.
#include "fs_decl.h"

namespace fs {

namespace KS {
int pending_add, ability_target, target_screen, tap, open, bloon_round_reducer, CreateTower;
}

void init_keys_sub() {
    KS::pending_add = intern("pending_add");
    KS::ability_target = intern("ability_target");
    KS::target_screen = intern("target_screen");
    KS::tap = intern("tap");
    KS::open = intern("open");
    KS::bloon_round_reducer = intern("bloon_round_reducer");
    KS::CreateTower = intern("CreateTower");
}

// ------------------------------------------------------------------------------------------------------------
// lifetimes and the pending join (engine.towers)
// ------------------------------------------------------------------------------------------------------------

// towers._lifetime_runs: CRoundManager+0x40 (round.active) or SandboxGame (a Sandbox match is refused by the bridge)
static inline bool lifetime_runs(const Side& side) { return side.round.active; }

// towers.tick_lifetime: real-time lifetime_left always (<= 0 removes the tower, its Process is skipped), round-time
// round_lifetime_left only while the round runs (<= 0 flags it "sold")
bool sub_tick_lifetime(Ctx& c, Side& side, Tower& t) {
    i64 id = t.id;
    if (t.sub.has_life) {
        t.sub.life = f32(t.sub.life - DT);
        if (t.sub.life <= 0.0) {
            remove_tower(c, side, id);
            return false;
        }
    }
    sub_tick_round_lifetime(side, t);
    return true;
}

// towers.tick_round_lifetime: TowerLifetime (CreateTower only): CCreateTowerTask::Process @0x1003b8db4 (whether the
// tower is enabled or not) / CBaseTower::Process @0x1002b2658 set the remove flag +0x184 at <= 0; the tower's Process
// still runs, process_towers removes it after
void sub_tick_round_lifetime(Side& side, Tower& t) {
    if (t.sub.has_rlife && lifetime_runs(side)) {
        t.sub.rlife = f32(t.sub.rlife - DT);
        if (t.sub.rlife <= 0.0) dset(t.flags, K2::sold, Val::bo(true));
    }
}

bool sub_pending(const Tower& t) {
    const Val* v = dget(t.flags, KS::pending_add);
    return v && v->truthy();
}

// towers.process_towers 0x10016e000-0x10016e09f: the CreateTower towers join after the loop, then the draw sort
void sub_join_pending(Ctx& c, Side& side) {
    bool any = false;
    for (auto& t : side.towers) {
        if (!sub_pending(t)) continue;
        dpop(t.flags, KS::pending_add);
        any = true;
    }
    if (any) draw_sort_towers(c, side);
}

// towers.remove_tower: a BoostReducer tower (flags["bloon_round_reducer"]) gives its reducer back
void sub_on_remove(Ctx& c, const Tower& t) {
    const Val* v = dget(t.flags, KS::bloon_round_reducer);
    if (v && v->truthy() && t.owner >= 0 && t.owner < (i64)c.s.players.size())
        c.s.players[(size_t)t.owner].send_unlock_reducers -= 1;
}

// ------------------------------------------------------------------------------------------------------------
// CreateTower (engine.subtowers.create_subtower)
// ------------------------------------------------------------------------------------------------------------

static void create_subtower(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    Tower* parent = tctx_tower(t);
    if (!parent) {
        c.report(K::unimplemented, KS::CreateTower);
        return;
    }
    const SubNode& sn = n.sub;
    if (sn.has_parent) {
        // CCreateTowerTask::FireAt @0x1003b8980: HasParentTower and the user tower's remove flag +0x184 -> Terminate
        const Val* ps = dget(parent->flags, K2::sold);
        if (!side.tower(parent->id) || (ps && ps->truthy())) return;
    }
    // the specs static.py compiled with the node: (type, ()) and, with UseParentTowerUpgradeLevel, (type,
    // (0,)*p1 + (1,)*p2) for every legal combo of the parent types
    int base = spec_for(c.d, sn.tower_type, {});
    std::vector<i64> seq;
    int fin = base;
    if (sn.use_parent_level) {
        i64 p1 = 0, p2 = 0;
        for (i64 q : parent->upgrade_seq) {
            if (q == 0) p1++;
            if (q == 1) p2++;
        }
        for (i64 i = 0; i < p1; i++) seq.push_back(0);
        for (i64 i = 0; i < p2; i++) seq.push_back(1);
        fin = spec_for(c.d, sn.tower_type, seq);
    }
    if (base < 0 || fin < 0) {  // unreachable: static.py compiles them with the node
        c.report(K::unimplemented, intern("CreateTower:spec"));
        return;
    }
    double x = t.has_tp ? t.tpx : t.ox, y = t.has_tp ? t.tpy : t.oy;
    if (t.has_dir) {
        // [tv2-engineer] CCreateTowerTask::FireAt @0x1003b8a63: FireAt position + direction
        x = f32(f32(x) + f32(t.dir_x));
        y = f32(f32(y) + f32(t.dir_y));
    }
    x = f32(x);
    y = f32(y);
    // towers.create_tower(kind="subtower", parent_id=parent.id, price_paid=0.0)
    const TowerSpec& bs = *c.d.specs[(size_t)base];
    const TowerLife& L = bs.life;
    i64 pid = parent->id;
    Tower nt;
    nt.id = c.s.new_id();
    nt.type_name = sn.tower_type;
    nt.x = f32(x);
    nt.y = f32(y);
    nt.owner = parent->owner;
    nt.placed_tick = c.tick;
    nt.total_spent = 0.0;
    nt.kind = K2::k_subtower;
    // FireAt's SetParentTower only with HasParentTower (subtowers.create_subtower drops the link otherwise)
    nt.has_parent = sn.has_parent;
    nt.parent_id = sn.has_parent ? pid : 0;
    // [package 3] a sold parent (a pending RandomFire's user_tower): side.towers.get(parent_id) is None in
    // create_tower, which then seeds like a placed tower (a side<i>.clock_seed draw); subtowers._create still
    // appends the child to the (removed) parent's children
    if (!side.tower(pid)) stream_minstd_seed(c.s, intern("side" + std::to_string(side.index) + ".clock_seed"));
    if (sn.has_parent) parent->children.push_back(nt.id);
    nt.rng_state = parent->rng_state;  // copied to sub-objects (ES §7.1)
    nt.spec = base;
    nt.targeting = L.targeting;  // no default manual target, no RotatesToTarget sync (kind != "tower")
    if (sn.has_life) {
        nt.sub.has_life = true;
        nt.sub.life = sn.life;
    }
    nt.weapons.resize(bs.weapons.size());
    for (size_t slot = 0; slot < bs.weapons.size(); slot++) {
        const WeaponSpec* w = bs.weapon((i64)slot);
        if (!w) { nt.weapons[slot].present = false; continue; }
        new_weapon(nt.weapons[slot], (i64)slot, *w, L);
    }
    dset(nt.flags, K2::has_aura, Val::bo(L.has_aura));
    i64 id = nt.id;
    side.towers.push_back(std::move(nt));
    on_tower_spawned(c, side, id);  // CTowerManager::Add: CTowerSpawnedEvent (modifiers.on_tower_spawned)
    Tower& tb = side.towers.back();
    for (auto& ws : tb.weapons) {
        if (!ws.present) continue;
        const WeaponSpec* w = bs.weapon(ws.slot);
        if (w && w->allow_firing_only_on_round_start && side.round.active) reset_for_round(side, ws, *w);
    }
    fire_placement_sequence(c, side, tb, bs, L.placement_seq);
    Tower* tw = side.tower(id);
    if (!tw) return;
    // [tv2-engineer] the factory-built tower keeps the constructor RNG 1; pending until the TOWERS loop ends
    tw->rng_state = 1;
    dset(tw->flags, KS::pending_add, Val::bo(true));
    if (sn.use_parent_level) {
        tw->upgrade_seq = seq;
        tw->spec = fin;
        tw->modifiers_dirty = true;
    }
    if (sn.has_round_life) {
        tw->sub.has_rlife = true;
        tw->sub.rlife = sn.round_life;
    }
    // the child tasks run with the sub-tower as tower (static.py compiles cosmetic children only)
    for (const TaskNode& ch : n.children) {
        TCtx ct;
        ct.side = &side;
        ct.owner_player = t.owner_player;
        ct.has_tower = true;
        ct.tower_id = id;
        ct.ox = tw->x; ct.oy = tw->y;
        ct.has_tp = true; ct.tpx = tw->x; ct.tpy = tw->y;
        ct.ug_ok = t.ug_ok;
        ct.has_dir = t.has_dir; ct.dir_x = t.dir_x; ct.dir_y = t.dir_y; ct.dir_h = t.dir_h;
        run_task(c, ch, ct);
    }
}

// ------------------------------------------------------------------------------------------------------------
// OverclockTask (engine.tasks.special.overclock_task) and the ability actions (engine.abilities)
// ------------------------------------------------------------------------------------------------------------

// special.overclock_task: the children fire at the picked tower (flags["ability_target"]); nothing without a pick
static void overclock_task(Ctx& c, const TaskNode& n, TCtx& t) {
    Tower* tw = tctx_tower(t);
    if (!tw) return;
    const Val* v = dget(tw->flags, KS::ability_target);
    if (!v || v->t != Val::INT) return;
    Tower* tg = t.side->tower(v->i);
    if (!tg) return;
    double px = tg->x, py = tg->y;
    for (int i = 0; i < (int)n.children.size(); i++) {  // tasks.run_tasks: every child, path + (i,)
        TCtx ct = t;
        ct.path.push_back(i);
        ct.ox = px; ct.oy = py;
        ct.has_tp = true; ct.tpx = px; ct.tpy = py;
        run_task(c, n.children[i], ct);
    }
}

void sub_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_CREATE_TOWER: create_subtower(c, node, t); return;
        case TT_OVERCLOCK: overclock_task(c, node, t); return;
        default: return;
    }
}

// abilities._tower_targeted: a root OverclockTask
static bool tower_targeted(const WeaponSpec& w) {
    for (auto& n : w.tasks)
        if (n.type == TT_OVERCLOCK) return true;
    return false;
}

// abilities.overclock_target_ok (CTowerTargetScreen::GetValidTowers @0x1004a193c): any own non-aircraft tower
static bool overclock_target_ok(const Tower& caster, const Tower* t) {
    return t && t->owner == caster.owner && (t->kind == K2::k_tower || t->kind == K2::k_subtower);
}

int sub_use_ability(Ctx& c, const PendingAction& a, Tower& t, i64 slot) {
    const TowerSpec& ts = spec_of(c.s, t);
    const WeaponSpec* w = ts.weapon(slot);
    if (!w || !tower_targeted(*w)) return -2;
    Side& side = c.s.sides[(size_t)t.owner];
    WeaponSt& ws = t.weapons[(size_t)slot];
    if (!a.has_target_tower) {
        // [seg-a] the button tap: fires like any ability (COverclockTowerTask::FireAt only opens the screen)
        if (!begin_firing(side, t, ws, *w)) return KA::R_ABILITY_NOT_READY;
        dset(ws.priv, KS::target_screen, Val::st(KS::tap));
        return -1;
    }
    const Val* scr = dget(ws.priv, KS::target_screen);
    Tower* tgt = side.tower(a.target_tower);
    if (scr && scr->t == Val::STR && scr->s == KS::open) {
        // [seg-a] the pick on the open screen: EnterCooldown without a counted Fire, the modifiers at the picked tower
        if (!overclock_target_ok(t, tgt)) return KA::R_INVALID_ARGUMENT;
        dpop(ws.priv, KS::target_screen);
        dset(t.flags, KS::ability_target, Val::in(a.target_tower));
        i64 tid = t.id;
        fire(c, side, t, ws, *w, false);
        Tower* tt = side.tower(tid);
        dpop(tt->flags, KS::ability_target);
        WeaponSt& wss = tt->weapons[(size_t)slot];
        wss.phase = WP_COOLDOWN;
        wss.timer = 0.0;
        return -1;
    }
    if (!overclock_target_ok(t, tgt)) return KA::R_INVALID_ARGUMENT;
    if (!begin_firing(side, t, ws, *w)) return KA::R_ABILITY_NOT_READY;
    dset(t.flags, KS::ability_target, Val::in(a.target_tower));  // read by the Fire
    return -1;
}

// weapons._process_weapon COOLDOWN: the tap's weapon turns IDLE (timer 0) on its next Process, the screen open
bool sub_tap_to_idle(WeaponSt& ws) {
    Val* scr = dget_mut(ws.priv, KS::target_screen);
    if (!scr || scr->t != Val::STR || scr->s != KS::tap) return false;
    *scr = Val::st(KS::open);
    ws.phase = WP_IDLE;
    ws.timer = 0.0;
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// RandomFire OnlyTargetPlacementLocations (engine.tasks.core._random_fire_sub_tasks, _placement_ok)
// ------------------------------------------------------------------------------------------------------------

// core._placement_ok -> engine.placement.can_place(side, gd, map, PlacementTowerType, x, y).ok
static bool placement_ok(Ctx& c, Side& side, int type_name, double x, double y) {
    if (type_name < 0) return true;
    const TowerDefA* td = c.d.act.tower(type_name);
    if (!td || !c.d.act.mask(side.map_name, side.map_side)) return true;  // unreachable: every map side has a mask
    bool has_block;
    i64 block;
    return can_place(c, side, *td, x, y, &has_block, &block) < 0;
}

void sub_place_search(Ctx& c, const TaskNode& n, TCtx& t, ColTask& st, double max_r, double ox, double oy,
                      double* offx, double* offy) {
    Side& side = *t.side;
    int pt = n.sub.place_type;
    bool ok = placement_ok(c, side, pt, f32(*offx + ox), f32(*offy + oy));
    int tries = 0;
    while (!ok && tries < 30) {
        random_point(st, max_r, n.col, offx, offy);
        ok = placement_ok(c, side, pt, f32(*offx + ox), f32(*offy + oy));
        tries++;
    }
}

// ------------------------------------------------------------------------------------------------------------
// import / export
// ------------------------------------------------------------------------------------------------------------

// node pack "sub": {"place_type": str|None} (RandomFire) | {"tower_type", "use_parent_level", "round_life",
// "life"} (CreateTower); absent for every other node
bool sub_node_from(PyObject* d, TaskNode* n) {
    PyObject* s = PyDict_GetItemString(d, "sub");
    if (!s || s == Py_None) return true;
    SubNode& sn = n->sub;
    if (n->type == TT_CREATE_TOWER) {
        PyObject* tt = getk(s, "tower_type");
        if (!tt) return false;
        sn.tower_type = intern(tt);
        return dk_bool(s, "use_parent_level", &sn.use_parent_level) && dk_bool(s, "has_parent", &sn.has_parent) &&
               dk_opt_f64(s, "round_life", &sn.has_round_life, &sn.round_life) &&
               dk_opt_f64(s, "life", &sn.has_life, &sn.life);
    }
    PyObject* pt = getk(s, "place_type");
    if (!pt) return false;
    sn.place_only = true;
    sn.place_type = pt == Py_None ? -1 : intern(pt);
    return true;
}

bool sub_life_from(PyObject* o, Tower& t) {
    Seq s(o);
    if (!s.ok() || s.size() != 2) { PyErr_SetString(PyExc_ValueError, "tower lifetimes"); return false; }
    return opt_f64(s[0], &t.sub.has_life, &t.sub.life) && opt_f64(s[1], &t.sub.has_rlife, &t.sub.rlife);
}

PyObject* sub_life_to(const Tower& t) {
    return Py_BuildValue("(NN)", opt_float_py(t.sub.has_life, t.sub.life), opt_float_py(t.sub.has_rlife, t.sub.rlife));
}

}  // namespace fs
