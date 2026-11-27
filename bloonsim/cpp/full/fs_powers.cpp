// Package 8 (wave 2): power activation (match.powers.activate_power) and the power-tower contexts of
// engine.tasks.powers_tower / powers_track. State structs: fs_powers.h (included by fs.h).
//
// Statement-by-statement port of the reference for the powers bloonsim/fast/powers.py compiles (every other power
// is refused there with a precise reason, so its tick runs on Python):
//  * category Tower (Tower Boost family): CGameScreen::ActivateTowerBoost -> CPowerFactory::FirePowerTasks with no
//    tower, origin (0, 0), weapon slot 0, no task reference (path () for every root task), extra["power"]; the
//    TowerModifier fire-time handler and its live task are package 4's (fs_modifiers.cpp);
//  * category Track, PlacementMode Tower (Red Hot Spikes, Bundles, Glue, Lots Of Glue, Acid): the drop point check
//    (_track_power_placement_ok: radius footprint mask test or a point on the path polyline, then the overlap
//    test engine.placement.overlap_check), a transient power
//    tower (kind "power", MINSTD seed, not in side.towers; side.stats["power_towers"]), then
//    powers_track.power_context (task reference ("weapon", folder, file), launch position, the First / Last / Close
//    / Strong weapon target with camo and underground eligible, camo from the weapon / tower; Red Hot Spikes too)
//    except for a power in powers_track.LEGACY_CONTEXT_POWERS (empty: no reference, path (), no camo, origin = the
//    drop point, the TaskSpec embedded in private["task"]); root projectiles get no bloon
//    (powers_track.root_task_context). [B-147] PlacementMode
//    InstantUse: the power tower at powers_track.instant_use_position; the track task types FireOverTime /
//    ScreenWipe / CreateAtPathPoint (section at the end of the file). [B-144] Bloon Snipe: strongest_bloon.
// Unity build: fs_actions.cpp (mask_allows, near_route, overlap_block) and fs_match.cpp (make_result) are included
// before this file.
#include "fs_decl.h"

namespace fs {

namespace KP {
static int task, power_towers, PowerEnergyCost, R_POWER_INVALID_TARGET, sabotage_power, target_tower_id, task_type,
    power_expired, sabotage_profile, DisableUIFeature, AddCashMult, UITowerCostMult, Sabotage, mega_seed0, mega_seed1,
    mega_boost_seed, stream, mega_spec, mega_boost;
// powers_sabotage.CASH_SOURCE_FLAG: economy.CashSource value -> eMoneySource flag
static std::vector<std::pair<int, i64>> cash_flags;
}

// the Economy section (below)
static void init_keys_eco();
static int eco_power_effect_key();
static void fire_mirror_tasks(Ctx& c, int caster, int spec, const PowSpec& ps);
static bool eco_on_message(Ctx& c, const NetMsg& m);

void init_keys_powers() {
    init_keys_eco();
    using namespace KP;
#define I(v, s) v = intern(s);
    I(task, "task") I(power_towers, "power_towers") I(PowerEnergyCost, "PowerEnergyCost")
    I(R_POWER_INVALID_TARGET, "power_invalid_target") I(sabotage_power, "sabotage_power")
    I(target_tower_id, "target_tower_id") I(task_type, "task_type") I(power_expired, "power_expired")
    I(sabotage_profile, "sabotage_profile") I(DisableUIFeature, "DisableUIFeature") I(AddCashMult, "AddCashMult")
    I(UITowerCostMult, "UITowerCostMult") I(Sabotage, "Sabotage") I(mega_seed0, "player0.mega_boost_seed")
    I(mega_seed1, "player1.mega_boost_seed") I(mega_boost_seed, "mega_boost_seed") I(stream, "stream")
    I(mega_spec, "power:TowerPower_MegaBoost:upgrade spec") I(mega_boost, "mega_boost")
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
              dk_bool(p, "fire_at", &ps->fire_at) && dk_f64(p, "wtr", &ps->wtr) &&
              dk_bool(p, "target", &ps->target) && dk_bool(p, "instant", &ps->instant) &&
              dk_bool(p, "fot_retarget", &ps->fot_retarget) &&
              pw_pair(pos, &ps->has_pos, &ps->pos_x, &ps->pos_y) &&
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
    PyObject* mega = getk(p, "mega");
    if (mega && mega != Py_None) {  // Tower Mega Boost
        PyObject* ex = PyDict_Check(mega) ? getk(mega, "excluded") : nullptr;
        PyObject* tp = PyDict_Check(mega) ? getk(mega, "temple") : nullptr;
        if (!ex || !tp || !dk_i64(mega, "rule", &ps->mega_rule)) return false;
        Seq se(ex), st(tp);
        if (!se.ok() || !st.ok()) return false;
        for (Py_ssize_t i = 0; i < se.size(); i++) ps->mega_excluded.push_back(intern(se[i]));
        for (Py_ssize_t i = 0; i < st.size(); i++) ps->mega_temple.push_back(intern(st[i]));
        ps->mega = true;
    }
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
                             bool camo, double wtr = HUGE_VAL, i64 target = -1) {
    Side& side = c.s.sides[(size_t)field];
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    Tower pt;
    TCtx t;
    t.wtr = wtr;
    t.side = &side;
    t.owner_player = caster;
    t.has_slot = true;
    t.weapon_slot = 0;
    t.can_hit_camo = camo;
    t.power = ps.name;
    t.spec = spec;
    t.ref_slot = 0;
    if (target >= 0) {  // fire_tower_power_tasks: tctx.target_bloon = bid; tctx.hit_row = row_of(side, bid)
        t.has_target = true;
        t.target_bloon = target;
        i64 r = side.bloons.row_of(target);
        if (r >= 0) {
            t.has_row = true;
            t.hit_row = r;
        }
    }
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

// [B-144] powers_tower.get_strongest_bloon (CBloonManager::GetStrongestBloon @0x100107fbe): eligible = alive, not
// popped, not locked / inactive, d^2 <= (r + HitAddon)^2 (float32; no camo / underground test); the overflow list
// first, then the cells of the window x-major; in each list the eligible entries in row order, the first strictly
// best ((higher RBE, smaller distance to the end)) wins, and a list's winner replaces the best only when it strictly
// beats it. A grid built here is dropped again (_grid_scope). Returns a bloon id or -1.
static i64 strongest_bloon(Ctx& c, Side& side, double x, double y, double r) {
    static const i64 CELL_PAD = 1;  // powers_tower._CELL_PAD
    bool had = side.grid.valid;
    Grid& g = get_grid(c.d, side);
    const Bloons& b = side.bloons;
    const size_t n = g.rows.size();
    i64 out = -1;
    if (n) {
        const bool inf = std::isinf(r);
        const float fx = (float)x, fy = (float)y, fr = (float)r;
        std::vector<u8> ok(n, 0);
        std::vector<i64> rbe(n);
        std::vector<float> d2e(n);
        for (size_t i = 0; i < n; i++) {
            i64 row = g.rows[i];
            rbe[i] = c.d.bloons[b.type_idx[row]].rbe;
            d2e[i] = dist_to_end(side, row);
            bool e = b.alive[row] && !b.popped[row] && !untouchable(b, row);
            if (e && !inf) {
                float dx = b.x[row] - fx, dy = b.y[row] - fy;
                float dyy = dy * dy, dxx = dx * dx;
                float d2 = dyy + dxx;
                float rr = fr + c.d.bloons[b.type_idx[row]].hit_addon;
                float rr2 = rr * rr;
                e = d2 <= rr2;
            }
            ok[i] = e;
        }
        auto beats = [&](size_t i, size_t j) -> bool {
            if (rbe[i] != rbe[j]) return rbe[i] > rbe[j];
            return d2e[j] > d2e[i];
        };
        // first_best over the grid positions [lo, hi): eligible ones in row order (stable on ties)
        std::vector<size_t> cand;
        auto first_best = [&](size_t lo, size_t hi) -> i64 {
            cand.clear();
            for (size_t i = lo; i < hi; i++)
                if (ok[i]) cand.push_back(i);
            std::stable_sort(cand.begin(), cand.end(), [&](size_t a, size_t q) { return g.rows[a] < g.rows[q]; });
            i64 top = -1;
            for (size_t i : cand)
                if (top < 0 || beats(i, (size_t)top)) top = (i64)i;
            return top;
        };
        const i64 ovk = GRID_COLS * GRID_ROWS;
        size_t ov_lo = (size_t)(std::lower_bound(g.keys.begin(), g.keys.end(), ovk) - g.keys.begin());
        size_t ov_hi = (size_t)(std::upper_bound(g.keys.begin(), g.keys.end(), ovk) - g.keys.begin());
        i64 best = first_best(ov_lo, ov_hi);
        i64 x0, x1, y0, y1;
        if (inf) {
            x0 = 0; x1 = GRID_COLS - 1; y0 = 0; y1 = GRID_ROWS - 1;
        } else {
            float gox, goy;
            field_origin(side, &gox, &goy);
            float wx = fx + gox, wy = fy + goy;
            auto cell = [](float v, float size, i64 hi, i64 pad) -> i64 {
                float q = v / size;
                i64 k = (i64)std::floor(q) + pad;
                return std::min(std::max(k, (i64)0), hi);
            };
            const float cw = (float)CELL_W, ch = (float)CELL_H;
            x0 = cell(wx - fr, cw, GRID_COLS - 1, -CELL_PAD);
            x1 = cell(wx + fr, cw, GRID_COLS - 1, CELL_PAD);
            y0 = cell(wy - fr, ch, GRID_ROWS - 1, -CELL_PAD);
            y1 = cell(wy + fr, ch, GRID_ROWS - 1, CELL_PAD);
        }
        for (i64 cx = x0; cx <= x1; cx++) {
            for (i64 cy = y0; cy <= y1; cy++) {
                i64 k = cx * GRID_ROWS + cy;  // x_major
                size_t lo = (size_t)(std::lower_bound(g.keys.begin(), g.keys.end(), k) - g.keys.begin());
                size_t hi = (size_t)(std::upper_bound(g.keys.begin(), g.keys.end(), k) - g.keys.begin());
                if (hi <= lo) continue;
                i64 top = first_best(lo, hi);
                if (top >= 0 && (best < 0 || beats((size_t)top, (size_t)best))) best = top;
            }
        }
        if (best >= 0) out = b.id[g.rows[(size_t)best]];
    }
    if (!had) side.grid.valid = false;
    return out;
}

// powers_tower.activate_tower_power / fire_tower_power_tasks: the weapon target (GetStrongestBloon((0, 0),
// TargetRange)) only when a root task reads it (_uses_target: PowSpec::target)
static void fire_tower_power(Ctx& c, int player, int spec, const PowSpec& ps) {
    if (ps.ignore_default) return;  // rules+0x9b TowerBoostIgnoreDefaultBehaviour: no FirePowerTasks
    i64 target = ps.target ? strongest_bloon(c, c.s.sides[(size_t)player], 0.0, 0.0, ps.wtr) : -1;
    fire_power_tasks(c, player, player, spec, ps, false, 0.0, 0.0, true, ps.wtr, target);
}

// ------------------------------------------------------------------------------------------------------------
// Tower Mega Boost (powers_tower.mega_boost: CGameScreen::ActivateTowerMegaBoost, UpgradeTowersFromBoostActivation)
// ------------------------------------------------------------------------------------------------------------

static i64 mega_level(const Tower& t, i64 path) {
    i64 n = 0;
    for (i64 x : t.upgrade_seq) n += x == path;
    return n;
}

// powers_tower.mega_path (GetTowerUpgradePathForTowerBoostActivation; +0x101 never set)
static i64 mega_path(const Tower& t, i64 rule, i64 fallback) {
    i64 a = mega_level(t, 0), b = mega_level(t, 1);
    i64 path;
    if (rule >= 0) path = rule;
    else if (a == 4 || b == 4) path = a > b ? 1 : 0;
    else if (a == 3 && b == 2) path = 0;
    else if (a == 2 && b == 3) path = 1;
    else if (rule == -1 || a == b) path = fallback;
    else if (rule == -2) path = a < b ? 1 : 0;
    else path = a >= b ? 1 : 0;
    if (path != 0 && path != 1) return -1;
    i64 d = path == 0 ? a : b, o = path == 0 ? b : a;
    if (d > 3) return -1;
    if (d >= 2 && o >= 3) return -1;
    return path;
}

struct MegaStep {
    i64 id, path, tier;
};

// the upgrades of the pass (selection: every tower but aircraft / power towers, Engineer sentries dropped; temple
// candidates skipped before the draw: mega_boost_temple_choice "decline"); state = seed mod (2^31 - 1) or 1, one
// MINSTD step per drawn tower, fallback = state & 1. An upgrade changes neither another tower's levels nor the
// selection (no Temple without the accept flag), so the pass is planned first.
static void mega_plan(const Data& d, const Side& side, const PowSpec& ps, i64 seed, std::vector<MegaStep>* out) {
    i64 state = seed % MINSTD_M;
    if (!state) state = 1;
    for (const Tower& t : side.towers) {
        if (t.kind == K2::k_aircraft || t.kind == K2::k_power || contains(ps.mega_excluded, t.type_name)) continue;
        if (contains(ps.mega_temple, t.type_name) && mega_level(t, 0) == 3) continue;
        state = minstd_next(state);
        i64 fallback = state & 1;
        const TowerDefA* td = d.act.tower(t.type_name);
        // _can_upgrade_flag (+0x146; 0 on a CreateTower tower; a RedeployTower flight's flags["can_upgrade"])
        if (mega_path(t, ps.mega_rule, 0) == -1 || !td || !air_can_upgrade_flag(d, t)) continue;
        i64 path = mega_path(t, ps.mega_rule, fallback);
        if (path == -1) continue;
        i64 lv[2] = {mega_level(t, 0), mega_level(t, 1)};
        lv[path] += 1;
        if (lv[path] > (i64)td->prices[path].size() ||
            std::find(td->combos.begin(), td->combos.end(), std::make_pair(lv[0], lv[1])) == td->combos.end())
            continue;  // CTowerFactory::ApplyUpgrade fails
        out->push_back(MegaStep{t.id, path, lv[path]});
    }
}

static int mega_stream(int player) { return player ? KP::mega_seed1 : KP::mega_seed0; }

// Stream.minstd_seed of `name` without drawing (a copy of its state, or the state it would be created with)
static i64 peek_minstd_seed(const State& s, int name) {
    bool found = false;
    u64 st = 0;
    for (auto& p : s.streams)
        if (p.first == name) { st = p.second; found = true; }
    if (!found) st = splitmix64(s.rng_seed ^ fnv1a64(str_of(name)));
    const u64 n = (u64)(MINSTD_M - 1);
    u64 rem = (u64)(((unsigned __int128)1 << 64) % n);
    unsigned __int128 limit = ((unsigned __int128)1 << 64) - rem;
    for (;;) {
        st = st + 0x9E3779B97F4A7C15ull;
        u64 z = st;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
        z = z ^ (z >> 31);
        if ((unsigned __int128)z < limit) return 1 + (i64)(z % n);
    }
}

bool pw_precheck(const State& s, const PendingAction& a) {
    const Data& d = *s.data;
    int spec = power_spec_index(d, a.power);
    if (spec < 0 || !d.specs[(size_t)spec]->pw->mega) return true;
    const PowSpec& ps = *d.specs[(size_t)spec]->pw;
    int p = (int)(a.player & 1);
    for (auto& b : s.pending) {  // an earlier tower action of the caster may change the pool or a tower's levels
        if (b.tick > s.tick) break;
        if (b.kind >= 3 && (int)(b.player & 1) == p) return false;
    }
    const Side& side = s.sides[(size_t)p];
    std::vector<MegaStep> plan;
    mega_plan(d, side, ps, peek_minstd_seed(s, mega_stream(p)) & 0xFFFFFFFFLL, &plan);
    for (auto& st : plan) {
        const Tower* t = nullptr;
        for (auto& x : side.towers)
            if (x.id == st.id) t = &x;
        if (!t || t->kind != K2::k_tower) return false;  // a sub-tower's upgrade: not the action path
        PendingAction up;
        up.kind = PA_UPGRADE;
        up.player = p;
        up.tower_id = st.id;
        if (!air_action_native(s, up)) return false;  // package 6: children of the upgraded tower
        std::vector<i64> nseq = t->upgrade_seq;
        nseq.push_back(st.path);
        int idx = spec_for(d, t->type_name, nseq);
        if (idx < 0 || !d.specs[(size_t)idx]->life.native) return false;
    }
    return true;
}

// mega_boost: the seed (UnknownsConfig.mega_boost_seed "stream": reported, then the player's stream), the free
// upgrades (engine.towers.apply_upgrade with price 0, TOWER_UPGRADED with "mega_boost"), then FirePowerTasks
static void mega_boost(Ctx& c, int player, int spec, const PowSpec& ps) {
    Side& side = c.s.sides[(size_t)player];
    c.report(K::unknown, KP::mega_boost_seed, KP::stream);
    i64 seed = stream_minstd_seed(c.s, mega_stream(player)) & 0xFFFFFFFFLL;
    std::vector<MegaStep> plan;
    mega_plan(c.d, side, ps, seed, &plan);
    for (auto& st : plan) {
        Tower* t = side.tower(st.id);
        std::vector<i64> nseq = t->upgrade_seq;
        nseq.push_back(st.path);
        int ns = spec_for(c.d, t->type_name, nseq);  // checked by pw_precheck
        if (ns < 0 || !c.d.specs[(size_t)ns]->life.native) {
            c.report(K::unimplemented, KP::mega_spec);
            continue;
        }
        apply_upgrade(c, side, *t, st.path, 0.0, ns);
        t = side.tower(st.id);
        Dict data;
        data.push_back(KV{KA::tower_id, Val::in(st.id)});
        data.push_back(KV{KA::path, Val::in(st.path)});
        data.push_back(KV{KA::tier, Val::in(st.tier)});
        data.push_back(KV{K::cost, Val::fl(0.0)});
        data.push_back(KV{KA::upgrade_seq, Val::int_tuple(t->upgrade_seq)});
        data.push_back(KV{KP::mega_boost, Val::bo(true)});
        c.emit(KA::EV_TOWER_UPGRADED, player, player, std::move(data));
    }
    fire_power_tasks(c, player, player, spec, ps, false, 0.0, 0.0, true, ps.wtr);
}

// ------------------------------------------------------------------------------------------------------------
// category Track, PlacementMode Tower: match.powers._fire_power_tasks + powers_track.power_context / run_root_tasks
// ------------------------------------------------------------------------------------------------------------

// [B-147] powers_track.instant_use_position: CPowerButton::FirePower's screen point (W - W * slot, H / 2) on the
// 512 x 384 layout, or with PlacementPosition the caster field's corner plus / minus the offset (side-local result)
static void instant_position(const Side& side, int player, const PowSpec& ps, double* x, double* y) {
    static const double SIDE_W = 240.0, SIDE_H = 320.0;  // constants.SIDE_WIDTH / SIDE_HEIGHT
    static const int SCREEN_W = 512, SCREEN_H = 384;     // powers_track.SCREEN_PX
    float fox, foy;
    field_origin(side, &fox, &foy);
    double ox = fox, oy = foy;
    double wx, wy;
    if (ps.has_pos) {
        double px = f32(ps.pos_x), py = f32(ps.pos_y);
        if (player == 0) {
            wx = f32(f32(ox) + px);
            wy = f32(f32(oy) + py);
        } else {
            wx = f32(f32(ox + SIDE_W) - px);
            wy = f32(f32(oy + SIDE_H) - py);
        }
    } else {
        wx = (double)(SCREEN_W - SCREEN_W * player);
        wy = (double)(SCREEN_H / 2);
    }
    *x = f32(wx - ox);
    *y = f32(wy - oy);
}

// match.powers._track_power_placement_ok (default UnknownsConfig: the PlacementRadius circle or, for a path tower, a
// point on the side's path polyline (engine.placement.track_power_mask_ok, the mask's route_eps), then the overlap
// test)
static bool placement_ok(Ctx& c, Side& side, const PowSpec& ps, double x, double y) {
    if (!ps.has_fp) return false;
    const MaskData* m = c.d.act.mask(side.map_name, side.map_side);
    if (!m) return false;
    if (!mask_allows(*m, ps.fp, x, y, side.mask_mods) && !(ps.fp.on_path && near_route(*m, x, y))) return false;
    const TowerDefA* td = c.d.act.tower(ps.tower_type);
    if (!td) return false;
    bool has_block = false;
    i64 block = 0;
    return overlap_block(c, side, *td, x, y, &has_block, &block) < 0;
}

static void fire_track_placed(Ctx& c, int caster, int spec, const PowSpec& ps, double x, double y) {
    Side& side = c.s.sides[(size_t)caster];
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    // counted: a live FireOverTime / ScreenWipe keeps this object (CWeaponTask::SetUserTower)
    std::shared_ptr<Tower> spt = std::make_shared<Tower>();
    Tower& pt = *spt;
    make_power_tower(c, side, caster, spec, ps, x, y, &pt);
    TCtx t;
    t.side = &side;
    t.owner_player = caster;
    t.has_tower = true;
    t.tower_id = pt.id;
    t.ptower = &pt;
    t.psp = &spt;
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
        // root_task_context: root projectiles get no bloon; [s-bolt] a root FireOverTime (Lightning Bolts' first
        // bolt) neither (session S trace 9321)
        if (n.type == TT_PROJECTILE || n.type == TT_PW_FOT) ct.has_target = false;
        // legacy: no reference, every root task runs with path () (exported so: the weapon ref is ()); the internal
        // path keeps the root index so an imported projectile finds its node again
        ct.path.assign(1, (int)i);
        size_t before = side.tasks.size();
        run_task(c, n, ct);
        if (ps.legacy && n.type == TT_PROJECTILE && side.tasks.size() == before + 1 && i < ps.roots.size()) {
            Task& nt = side.tasks.back();  // spawn_projectile: private["task"] = task (the first key) without a ref
            if (nt.kind == TK_PROJECTILE) {
                proj_priv_materialize(nt.p);  // [C4a] the spawn-built keys must exist to go after "task"
                nt.p.priv.insert(nt.p.priv.begin(), KV{KP::task, ps.roots[i]});
            }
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
    if (ps.kind == PW_TRACK_PLACED && !ps.instant) {  // placed = PlacementMode Tower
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
        if (ps.mega) mega_boost(c, player, spec, ps);  // powers_tower.activate_tower_power 0x1004d46f1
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
        post(c, player, KP::sabotage_power, std::move(pl), a.transit_latency());  // [send-split]
        target_side = 1 - player;
    } else if (ps.kind == PW_ECONOMY) {
        fire_power_tasks(c, player, player, spec, ps, false, 0.0, 0.0, false);  // the generic Self branch
    } else if (ps.kind == PW_ECO_OPP) {
        // [pw-eco] "power_effect" to the opponent, then the caster-side mirror copies (_fire_mirror_tasks)
        Dict pl;
        pl.push_back(KV{K::power, Val::st(pd.name)});
        pl.push_back(KV{K::caster, Val::in(player)});
        pl.push_back(KV{K::target, Val::in(1 - player)});
        pl.push_back(KV{K::x, vx});
        pl.push_back(KV{K::y, vy});
        post(c, player, eco_power_effect_key(), std::move(pl), a.transit_latency());  // [send-split]
        fire_mirror_tasks(c, player, spec, ps);
        target_side = 1 - player;
    } else {
        // [B-147] an InstantUse power tower stands at powers_track.instant_use_position
        if (ps.instant) instant_position(c.s.sides[(size_t)player], player, ps, &x, &y);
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

bool pw_message_needs_gil(const NetMsg& m) {
    return m.kind == KP::sabotage_power || m.kind == eco_power_effect_key();
}

bool pw_on_message(Ctx& c, const NetMsg& m) {
    if (eco_on_message(c, m)) return true;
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
    s->code = n->type;
    bool ok = true;
    switch (n->type) {
        case TT_PW_PROFILE:
            ok = dk_f64(d, "duration_time", &s->duration_time) && dk_i64(d, "duration_round", &s->duration_round) &&
                 dk_bool(d, "disable_abilities", &s->disable_abilities) &&
                 dk_bool(d, "disable_powers", &s->disable_powers) && dk_bool(d, "disable_selling", &s->disable_selling) &&
                 dk_f64(d, "multiplier", &s->multiplier) && dk_i64(d, "source_mask", &s->source_mask);
            break;
        case TT_PW_INCOME:
            ok = dk_f64(d, "lo", &s->lo) && dk_f64(d, "hi", &s->hi) && dk_f64(d, "money_mul", &s->money_mul) &&
                 dk_f64(d, "mpr", &s->mpr) && dk_f64(d, "bim", &s->bim) && dk_bool(d, "copy", &s->copy) &&
                 dk_f64(d, "copy_cap", &s->copy_cap) && dk_bool(d, "never_reduce", &s->never_reduce);
            break;
        case TT_PW_MONEY:
            ok = dk_f64(d, "lo", &s->lo) && dk_f64(d, "hi", &s->hi) && dk_f64(d, "money_mul", &s->money_mul) &&
                 dk_f64(d, "mpr", &s->mpr) && dk_f64(d, "money_eco", &s->money_eco) &&
                 dk_f64(d, "max_money", &s->max_money);
            break;
        case TT_PW_IOT:
            ok = dk_i64(d, "num_persists", &s->num_persists) && dk_f64(d, "duration_time", &s->duration_time) &&
                 dk_i64(d, "duration_round", &s->duration_round) && dk_f64(d, "multiplier", &s->multiplier);
            break;
        case TT_PW_CPP: ok = dk_f64(d, "amount", &s->amount) && dk_f64(d, "duration", &s->duration); break;
        case TT_PW_CFL: {
            ok = dk_i64(d, "duration_leaks", &s->duration_leaks) && dk_f64(d, "duration_time", &s->duration_time) &&
                 dk_i64(d, "duration_round", &s->duration_round);
            PyObject* v = getk(d, "cfl");
            if (!ok || !v) return false;
            Seq q(v);
            if (!q.ok() || q.size() != 6) return false;
            for (int i = 0; i < 6; i++)
                if (!as_f64(q[i], &s->cfl[i])) return false;
            break;
        }
        case TT_PW_BURST: {
            PyObject* flt = getk(d, "tower_filter");
            Val fv;
            ok = flt && dk_f64(d, "multiplier", &s->multiplier) && val_from_py_deep(flt, &fv) &&
                 tower_filter_from(fv, &s->flt);
            break;
        }
        case TT_PW_SPAWN: {
            PyObject* sp = getk(d, "sm_params");
            ok = sp && dk_f64(d, "remaining", &s->remaining) && dict_from_py(sp, &s->sm_params) &&
                 dk_i64(d, "sm_affects", &s->sm_affects) && dk_i64(d, "sm_persists", &s->sm_persists) &&
                 dk_f64(d, "sm_speed", &s->sm_speed) && dk_f64(d, "sm_interval", &s->sm_interval) &&
                 dk_f64(d, "sm_health", &s->sm_health) && dk_bool(d, "sm_children", &s->sm_children);
            break;
        }
        case TT_PW_STATUS: {
            i64 kind = 0, bit = 0;
            PyObject* so = getk(d, "spec_obj");
            PyObject* flt = getk(d, "filter");
            PyObject* np = getk(d, "num_persists_raw");
            PyObject* stp = getk(d, "status_params");
            ok = so && flt && np && stp && dk_i64(d, "ps_kind", &kind) && dk_i64(d, "root", &s->root) &&
                 dk_f64(d, "remaining", &s->remaining) && dk_bool(d, "target_all", &s->target_all) &&
                 dk_bool(d, "on_spawn", &s->on_spawn) && dk_bool(d, "for_duration", &s->for_duration) &&
                 dk_bool(d, "to_natural", &s->to_natural) && dk_bool(d, "to_sent", &s->to_sent) &&
                 dk_i64(d, "name_bit", &bit) && dk_bool(d, "can_pop_all", &s->can_pop_all) &&
                 dk_bool(d, "ignore_immunity", &s->ignore_immunity) && dk_f64(d, "dm_mult", &s->dm_mult) &&
                 dk_f64(d, "dm_add", &s->dm_add) && dk_i64(d, "layers", &s->layers) &&
                 dk_bool(d, "allow_override", &s->allow_override) && dk_bool(d, "kill", &s->kill) &&
                 dk_bool(d, "remove_on_pop", &s->remove_on_pop);
            if (!ok) break;
            s->ps_kind = (int)kind;
            s->name_bit = (u64)bit;
            s->spec_obj = Val::ob(so);
            val_from_py(np, &s->num_persists_raw);
            auto f = std::make_shared<Filter>();
            ok = filter_from(flt, f.get());
            s->filter = f;
            if (ok && stp != Py_None) {
                auto sp = std::make_shared<StatusSpec>();
                ok = status_spec_from_py(stp, sp.get());
                s->sspec = sp;
            }
            ok = ok && (s->ps_kind != PS_GENERIC || s->sspec);
            break;
        }
        case TT_PW_PATHPOINT: break;  // [B-147] CreateAtPathPoint: no fields
        case TT_PW_FOT: ok = dk_f64(d, "duration", &s->duration) && dk_f64(d, "tick", &s->tick); break;
        case TT_PW_WIPE:
            ok = dk_i64(d, "count", &s->count) && dk_f64(d, "duration", &s->duration) && dk_f64(d, "sm_lo", &s->sm_lo) &&
                 dk_f64(d, "sm_hi", &s->sm_hi) && dk_f64(d, "oob", &s->oob);
            break;
        default: ok = false;
    }
    if (!ok) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "power task node");
        return false;
    }
    n->pwn = std::move(s);
    return true;
}

static void eco_run_task(Ctx& c, const PwNode& n, TCtx& t);
static void track_run_task(Ctx& c, const TaskNode& node, TCtx& t);
static void track_process_live(Ctx& c, Side& side, Task& task);

void pw_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    const PwNode& n = *node.pwn;
    if (n.code >= TT_PW_PATHPOINT) return track_run_task(c, node, t);  // [B-147]
    if (n.code != TT_PW_PROFILE) return eco_run_task(c, n, t);
    Side& side = *t.side;
    Task task;
    task.kind = TK_PW_PROFILE;
    task.pw.make();
    PwTask& s = *task.pw;
    s.id = c.s.new_id();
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
    if (s.task_type == KP::AddCashMult || s.task_type == KP::UITowerCostMult) {
        // RemoveFromVector(..., true) @0x100247d19 (RemoveMoneyMult / CRemoveUITowerMultEvent): every entry equal to
        // the multiplier goes, so an alive task with the same multiplier loses its entries in this task's vectors
        auto strip = [&](std::deque<Task>& v) {
            for (auto& u : v)
                if (u.kind == TK_PW_PROFILE && u.alive && u.pw->task_type == s.task_type && u.pw->multiplier == s.multiplier)
                    u.pw->source_mask &= ~s.source_mask;
        };
        strip(side.tasks);
        strip(side.pending_tasks);
    }
    Dict data;
    data.push_back(KV{K::power, Val::st(s.power)});
    data.push_back(KV{KP::task, Val::in(s.id)});
    data.push_back(KV{KP::task_type, Val::st(s.task_type)});
    c.emit(KP::power_expired, (int)s.caster, (int)side.index, std::move(data));
}

static void eco_process_live(Ctx& c, Side& side, Task& task);

void pw_process_live(Ctx& c, Side& side, Task& task) {
    if (task.kind == TK_PW_FOT || task.kind == TK_PW_WIPE) return track_process_live(c, side, task);  // [B-147]
    if (task.kind != TK_PW_PROFILE) return eco_process_live(c, side, task);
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
        if (!t.source_mask) return;  // its entry was removed with an equal one (profile_terminate)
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

// ------------------------------------------------------------------------------------------------------------
// Economy (engine.tasks.powers_economy): IncomeChange (MoneyPerRound / CopyOpponentsEco), MoneyChange,
// IncomeOverTime, GrantCashPerPop, GiveCashForLeaks, TowerModifier RoundDuration, WeaponBurstFire; and the
// power-fired ApplyBloonSpawnModifier (engine.tasks.powers) with the send price / eco factors of match.sends.quote
// ------------------------------------------------------------------------------------------------------------

namespace KP {
static int copy_eco, per_leak, power_effect, opponent_bloon_leaks, leaks, pop_observers, leak_observers, cash_power,
    cash_pop, cash_per_leak, pop, income_over_time, cash_per_pop, cash_for_leaks, BloonCostMultiplier,
    CamoCostMultiplier, RegrowCostMultiplier, IncomeNegativeMultiplier, IncomePositiveMultiplier, TargetingFilter,
    UpgradeBloon, UpgradeBloonMax, ParticleEffect, CompoundEffect;
// the status params keys of powers_tower.apply_power_status
static int Duration, Status, Multiplier, Add, NumPersists, DamageMultiplier, Kill, flag_0x74, RemoveOnPop, timed,
    MultiLayerDamage;
}

static void init_keys_eco() {
    using namespace KP;
#define I(v, s) v = intern(s);
    I(copy_eco, "copy_eco") I(per_leak, "per_leak") I(power_effect, "power_effect")
    I(opponent_bloon_leaks, "opponent_bloon_leaks") I(leaks, "leaks") I(pop_observers, "pop_observers")
    I(leak_observers, "leak_observers") I(cash_power, "cash_power") I(cash_pop, "cash_pop")
    I(cash_per_leak, "cash_per_leak") I(pop, "pop") I(income_over_time, "income_over_time")
    I(cash_per_pop, "cash_per_pop") I(cash_for_leaks, "cash_for_leaks") I(BloonCostMultiplier, "BloonCostMultiplier")
    I(CamoCostMultiplier, "CamoCostMultiplier") I(RegrowCostMultiplier, "RegrowCostMultiplier")
    I(IncomeNegativeMultiplier, "IncomeNegativeMultiplier") I(IncomePositiveMultiplier, "IncomePositiveMultiplier")
    I(TargetingFilter, "TargetingFilter") I(UpgradeBloon, "UpgradeBloon") I(UpgradeBloonMax, "UpgradeBloonMax")
    I(ParticleEffect, "ParticleEffect") I(CompoundEffect, "CompoundEffect")
    I(Duration, "Duration") I(Status, "Status") I(Multiplier, "Multiplier") I(Add, "Add") I(NumPersists, "NumPersists")
    I(DamageMultiplier, "DamageMultiplier") I(Kill, "Kill") I(flag_0x74, "flag_0x74") I(RemoveOnPop, "RemoveOnPop")
    I(timed, "timed") I(MultiLayerDamage, "MultiLayerDamage")
#undef I
}

static const u64 U32 = 0xFFFFFFFFull;

// powers_economy._observe: side.stats[key] = n (n > 0) or popped
static void observe(Stats& st, int key, i64 delta) {
    Stat* s = st.find(key);
    i64 n = delta;
    if (s) n += s->v.t == Val::INT ? s->v.i : (i64)s->v.f;
    if (n > 0) {
        if (s) {
            s->v = Val::in(n);
        } else {
            Stat ns;
            ns.key = key;
            ns.kind = Stat::NUM;
            ns.v = Val::in(n);
            st.e.push_back(std::move(ns));
        }
    } else if (s) {
        st.e.erase(st.e.begin() + (s - st.e.data()));
    }
}

static bool observed(Stats& st, int key) {  // side.stats.get(key) truthy
    Stat* s = st.find(key);
    return s && s->kind == Stat::NUM && s->v.truthy();
}

static double round_factor(const Side& side) {  // powers_economy._round_factor
    i64 r = side.round.round;
    return r > 0 ? f32((double)r) : 1.0;
}

// powers_economy._set_income: a direct write of the base income (no clamp)
static void set_income(Ctx& c, i64 player, double value, int why) {
    Player& p = c.s.players[(size_t)player];
    double before = p.income;
    p.income = value;
    p.stats.bump_float(K::income_delta, p.income - before);
    Dict data;
    data.push_back(KV{K::delta, Val::fl(p.income - before)});
    data.push_back(KV{K::income, Val::fl(p.income)});
    data.push_back(KV{K::source, Val::st(why)});
    c.emit(K::EV_INCOME_CHANGED, (int)player, -1, std::move(data));
}

static void set_income_multiplier(Ctx& c, i64 player, double value) {  // SetIncomeMultiplier: stored when > 0
    double v = f32(value);
    if (v > 0.0) c.s.players[(size_t)player].income_multiplier = v;
}

template <class F>
static void each_live(Side& side, int kind, F f) {  // powers_economy._live (tasks, then the pending ones)
    std::vector<Task*> out;
    for (auto& t : side.tasks)
        if (t.kind == kind && t.alive) out.push_back(&t);
    for (auto& t : side.pending_tasks)
        if (t.kind == kind && t.alive) out.push_back(&t);
    for (Task* t : out) f(*t);
}

static Task new_pw_task(Ctx& c, int kind, const TCtx& t) {
    Task task;
    task.kind = kind;
    task.pw.make();
    PwTask& s = *task.pw;
    s.id = c.s.new_id();
    s.player = t.owner_player;
    s.power = t.power >= 0 ? t.power : K::empty;  // str(tctx.extra.get("power", ""))
    return task;
}

static void end_income_over_time(Ctx& c, Task& task) {  // _end_income_over_time (RestoreIncome)
    if (!task.alive) return;
    task.alive = false;
    PwTask& s = *task.pw;
    Player& p = c.s.players[(size_t)s.player];
    set_income_multiplier(c, s.player, f32(f32(p.income_multiplier) / s.multiplier));
}

static void cfl_try_terminate(Side& side, Task& task) {  // _cash_for_leaks_try_terminate
    PwTask& s = *task.pw;
    bool end = (s.duration_leaks > 0 && (i64)((u64)s.total_leaks & U32) >= s.duration_leaks) ||
               (s.duration_time > 0.0 && s.elapsed >= s.duration_time) ||
               (s.end_round > 0 && side.round.round == s.end_round);
    if (end && task.alive) {
        task.alive = false;
        if (s.reporter) observe(side.stats, KP::leak_observers, -1);
    }
}

static double param_f(const Dict& d, int key) {  // float(params.get(key, 1.0))
    const Val* v = dget(d, key);
    if (!v) return 1.0;
    if (v->t == Val::INT) return (double)v->i;
    if (v->t == Val::FLT) return v->f;
    return 1.0;  // unreachable: static.py SPAWN_MOD_KEYS / bridge check the types
}

// powers_economy.weapon_burst_fire: every candidate tower (filter, strict d^2 < r^2 around the fire point) fires each
// weapon trunc(MaxShotsMult * MaxShots) times with shots reset to 0, then shots restored
static void burst_fire(Ctx& c, const PwNode& n, TCtx& t) {
    Side& side = *t.side;
    double r = f32(10000.0);
    double r2 = f32(r * r);
    std::vector<i64> ids;
    for (auto& tw : side.towers)
        if (tw.kind != K2::k_aircraft && tw.kind != K2::k_power) ids.push_back(tw.id);
    for (i64 id : ids) {
        Tower* tw = side.tower(id);
        if (!tw || !filter_ok(n.flt, *tw)) continue;
        double dx = f32(tw->x - t.ox), dy = f32(tw->y - t.oy);
        if (!(f32(f32(dx * dx) + f32(dy * dy)) < r2)) continue;
        const TowerSpec& ts = spec_of(c.s, *tw);
        size_t nw = tw->weapons.size();
        for (size_t slot = 0; slot < nw; slot++) {
            tw = side.tower(id);
            if (!tw || slot >= tw->weapons.size() || !tw->weapons[slot].present) continue;
            if (slot >= ts.weapons.size() || !ts.weapons[slot]) continue;
            const WeaponSpec& w = *ts.weapons[slot];
            u64 mx = (u64)(w.has_max_shots ? w.max_shots : 0) & U32;
            i64 cnt = py_int(f32(n.multiplier * f32((double)mx)));
            i64 saved = tw->weapons[slot].shots_this_round;
            for (i64 k = 0; k < cnt; k++) {
                tw = side.tower(id);
                tw->weapons[slot].shots_this_round = 0;
                fire(c, side, *tw, tw->weapons[slot], w, true);
            }
            tw = side.tower(id);
            tw->weapons[slot].shots_this_round = saved;
        }
    }
}

// ---- broadcast StatusEffect (powers_tower.fire_status_effect / live_status_task / status_task_on_spawn) ----

// powers_tower.apply_power_status (CApplyStatusEffectTask::Apply with Mod.StatusDuration = the task time)
static void apply_power_status(Ctx& c, Side& side, i64 row, const PwNode& n, double remaining, i64 owner) {
    Bloons& b = side.bloons;
    if (n.filter->active && !filter_accepts(b, row, *n.filter)) return;  // Apply re-tests the filter
    const BloonType& bt = c.d.bloons[b.type_idx[row]];
    bool force = (n.can_pop_all && !bt.is_moab) || n.ignore_immunity;  // powers_tower._immune
    if (n.ps_kind == PS_DMG_MULT) {  // _apply_damage_multiplier
        if ((bt.status_immunity_bits & ST_DMG_MULT) && !force) return;
        auto P = std::make_shared<StatusParams>();
        P->d.push_back(KV{KP::Status, Val::st(KP::DamageMultiplier)});
        P->d.push_back(KV{KP::Multiplier, Val::fl(n.dm_mult)});
        P->d.push_back(KV{KP::Add, Val::fl(n.dm_add)});
        P->d.push_back(KV{KP::NumPersists, n.num_persists_raw});
        P->has_dm_mult = true;
        P->dm_mult = n.dm_mult;
        P->dm_add = n.dm_add;
        StatusInst s;
        s.bit = ST_DMG_MULT;
        s.remaining = f32(remaining);
        s.layers_left = n.layers;
        s.has_src_player = true;
        s.source_player = owner;
        s.duration = s.remaining;
        s.P = std::move(P);
        add_instance(b, row, std::move(s), n.allow_override);
        return;
    }
    if (n.ps_kind == PS_TIMED_MLD) {  // _apply_timed_multilayer
        if ((bt.status_immunity_bits & ST_MULTILAYER) && !force) return;
        if (st_find(b, row, ST_MULTILAYER)) return;  // one effect per type
        double rem = f32(remaining);
        double health = (double)b.health[row];
        bool expired = health >= 0.0 && 0.0 >= rem;
        auto P = std::make_shared<StatusParams>();
        P->d.push_back(KV{KP::Status, Val::st(KP::MultiLayerDamage)});
        P->d.push_back(KV{KP::Kill, Val::bo(n.kill)});
        P->d.push_back(KV{KP::flag_0x74, Val::bo(n.kill)});
        P->d.push_back(KV{KP::RemoveOnPop, Val::bo(n.remove_on_pop)});
        P->d.push_back(KV{KP::timed, Val::bo(true)});
        P->flag74 = n.kill;
        P->remove_on_pop = n.remove_on_pop;
        StatusInst s;
        s.bit = ST_MULTILAYER;
        s.remaining = expired ? 0.0 : rem;
        s.layers_left = 1;
        s.has_src_player = true;
        s.source_player = owner;
        s.duration = rem;
        s.P = std::move(P);
        add_instance(b, row, std::move(s), false);
        if (health <= 0.0 && !expired) overflow_set(b, row, -health);
        return;
    }
    // engine.status.apply_status on the task with Duration = max(remaining, 0.0), minus the broadcast keys
    double dur = std::max(remaining, 0.0);
    StatusSpec sp = *n.sspec;
    sp.permanent = false;
    sp.duration = f32(dur);
    if (dur != 0.0) sp.viral_duration = f32(dur);
    auto P = std::make_shared<StatusParams>(*sp.params);
    dset(P->d, KP::Duration, Val::fl(dur));
    sp.params = P;
    auto PA = std::make_shared<StatusParams>(*sp.params_all);
    dset(PA->d, KP::Duration, Val::fl(dur));
    sp.params_all = PA;
    apply_status(c, side, row, sp, false, 0, owner, false, -1);
}

static void status_fire(Ctx& c, const PwNode& n, TCtx& t) {  // fire_status_effect
    Side& side = *t.side;
    double remaining = n.remaining;
    if (n.target_all) {
        double rng = t.wtr;
        if (tctx_tower(t)) rng = f32(rng);  // effective_value(power tower, TargetRange): a power tower has no modifiers
        bool had = side.grid.valid;          // powers_tower._grid_scope: a grid built here is dropped again
        std::vector<i64> rows;
        rows_in_range(c.d, side, t.ox, t.oy, rng, true, true, &rows, nullptr);
        if (!had) side.grid.valid = false;
        std::vector<i64> ids;
        const Bloons& b = side.bloons;
        for (i64 r : rows)
            if (!n.filter->active || filter_accepts(b, r, *n.filter)) ids.push_back(b.id[r]);
        for (i64 id : ids) {
            i64 r = side.bloons.row_of(id);
            if (r >= 0) apply_power_status(c, side, r, n, remaining, t.owner_player);
        }
    } else if (t.has_row && side.bloons.alive[t.hit_row]) {
        apply_power_status(c, side, t.hit_row, n, remaining, t.owner_player);
    }
    if (n.for_duration || n.on_spawn) {
        Task task = new_pw_task(c, TK_PW_STATUS, t);
        PwTask& s = *task.pw;
        s.remaining = remaining;
        s.spec = t.spec;
        s.root = n.root;
        s.spec_obj = n.spec_obj;
        add_live_task(c, side, std::move(task));
    }
}

static const PwNode& status_node(const Data& d, const PwTask& s) {
    return *d.specs[(size_t)s.spec]->weapon(0)->tasks[(size_t)s.root].pwn;
}

// on_bloon_spawned (fs_tasks.cpp, subscription order) -> powers_tower.status_task_on_spawn
void pw_status_on_spawn(Ctx& c, Side& side, Task& task, i64 bid) {
    if (!task.alive) return;
    const PwTask& s = *task.pw;
    const PwNode& n = status_node(c.d, s);
    if (!n.on_spawn) return;
    Bloons& b = side.bloons;
    i64 row = b.row_of(bid);
    if (row < 0 || !b.alive[row]) return;
    if (n.filter->active && !filter_accepts(b, row, *n.filter)) return;
    bool sent = b.sent[row];
    if (sent && !n.to_sent) return;
    if (!sent && !n.to_natural) return;
    apply_power_status(c, side, row, n, s.remaining, s.player);
}

static void eco_run_task(Ctx& c, const PwNode& n, TCtx& t) {
    Side& side = *t.side;
    i64 owner = t.owner_player;
    switch (n.code) {
        case TT_PW_INCOME: {  // eco_income_change (CIncomeChangeTask::FireAt)
            Tower* tw = tctx_tower(t);
            double u = tw ? draw_unit(*tw) : 0.0;
            double d = f32(lerp_range(n.lo, n.hi, u) * n.money_mul);
            if (n.mpr > 0.0) d = f32(d + f32(n.mpr * round_factor(side)));
            d = f32(n.bim * d);
            update_income(c, (int)owner, d);
            if (!n.copy) return;
            const Player& p = c.s.players[(size_t)owner];
            // _mirror_income ("synced"): the net-tick copy of the opponent's income, else its own
            double base = p.has_sync_income ? p.synced_income : c.s.players[(size_t)(1 - owner)].income;
            double nw = n.money_mul * base > n.copy_cap ? n.copy_cap : base * n.money_mul;
            if (n.never_reduce && p.income > nw) return;
            set_income(c, owner, nw, KP::copy_eco);
            return;
        }
        case TT_PW_MONEY: {  // money_change (CMoneyChangeTask::FireAt)
            Tower* tw = tctx_tower(t);
            double u = tw ? draw_unit(*tw) : 0.0;
            double v = f32(lerp_range(n.lo, n.hi, u) * n.money_mul);
            if (n.mpr != 0.0) v = f32(v + f32(n.mpr * round_factor(side)));
            if (n.money_eco != 0.0) v = f32(c.s.players[(size_t)owner].income * n.money_eco + v);
            if (n.max_money > 0.0 && !(n.max_money > v)) v = n.max_money;
            add_cash(c, (int)owner, v, K::power, KP::cash_power);
            return;
        }
        case TT_PW_IOT: {  // income_over_time
            Task task = new_pw_task(c, TK_PW_IOT, t);
            PwTask& s = *task.pw;
            s.num_persists = n.num_persists;
            s.duration_time = n.duration_time;
            s.end_round = n.duration_round > 0 ? side.round.round + n.duration_round : 0;
            s.multiplier = n.multiplier;
            const Player& p = c.s.players[(size_t)owner];
            set_income_multiplier(c, owner, f32(s.multiplier * f32(p.income_multiplier)));
            add_live_task(c, side, std::move(task));
            return;
        }
        case TT_PW_CPP: {  // grant_cash_per_pop
            Task task = new_pw_task(c, TK_PW_CPP, t);
            PwTask& s = *task.pw;
            s.amount = n.amount;
            s.duration = n.duration;
            s.ox = t.ox;
            s.oy = t.oy;
            observe(side.stats, KP::pop_observers, 1);
            add_live_task(c, side, std::move(task));
            return;
        }
        case TT_PW_CFL: {  // give_cash_for_leaks (reporter on the victim's field, payer = the caster-side mirror copy)
            Task task = new_pw_task(c, TK_PW_CFL, t);
            PwTask& s = *task.pw;
            s.reporter = !t.mirror;
            s.duration_leaks = n.duration_leaks;
            s.duration_time = n.duration_time;
            s.end_round = n.duration_round > 0 ? side.round.round + n.duration_round : 0;
            for (int i = 0; i < 6; i++) s.cfl[i] = n.cfl[i];
            if (s.reporter) observe(side.stats, KP::leak_observers, 1);
            add_live_task(c, side, std::move(task));
            return;
        }
        case TT_PW_BURST: burst_fire(c, n, t); return;
        case TT_PW_STATUS: status_fire(c, n, t); return;
        case TT_PW_SPAWN: {  // engine.tasks.powers.apply_bloon_spawn_modifier
            SpawnModifier sm;
            sm.id = c.s.new_id();
            sm.source = t.power >= 0 ? t.power : K::empty;
            sm.owner_player = owner;
            sm.remaining = n.remaining;
            sm.affects = n.sm_affects;
            sm.speed_multiplier = n.sm_speed;
            sm.interval_multiplier = n.sm_interval;
            sm.health_multiplier = n.sm_health;
            sm.affects_children = n.sm_children;
            sm.persists = n.sm_persists;
            sm.params = n.sm_params;
            side.spawn_modifiers.push_back(sm);
            for (auto& w : side.spawner.send_queue)
                w.modifiers.push_back(WaveModifier{sm.id, sm.interval_multiplier, sm.remaining});
            return;
        }
        default: return;
    }
}

static void eco_process_live(Ctx& c, Side& side, Task& task) {
    PwTask& s = *task.pw;
    switch (task.kind) {
        case TK_PW_STATUS:  // live_status_task
            if (!(0.0 >= s.remaining)) {
                s.remaining = f32(s.remaining - f32(DT));
                return;
            }
            task.alive = false;
            return;
        case TK_PW_IOT:  // live_income_over_time
            s.elapsed = f32(s.elapsed + DT);
            if (s.duration_time > 0.0 && s.elapsed >= s.duration_time) end_income_over_time(c, task);
            if (s.end_round > 0 && side.round.round == s.end_round) end_income_over_time(c, task);
            return;
        case TK_PW_CPP:  // live_cash_per_pop (the test comes before elapsed += dt)
            if (s.elapsed >= s.duration || s.given >= s.cap) {
                task.alive = false;
                observe(side.stats, KP::pop_observers, -1);
            }
            s.elapsed = f32(s.elapsed + DT);
            return;
        case TK_PW_CFL: {  // live_cash_for_leaks
            s.elapsed = f32(s.elapsed + DT);
            if (!s.reporter) return;
            s.timer = f32(s.timer - DT);
            if (!(0.0 > s.timer)) return;
            s.timer = 1.0;  // LEAK_REPORT_PERIOD
            Dict pl;
            pl.push_back(KV{KP::leaks, Val::in(s.batch_leaks)});
            pl.push_back(KV{K::rbe, Val::in(s.batch_rbe)});
            post(c, side.index, KP::opponent_bloon_leaks, std::move(pl));
            s.batch_leaks = 0;
            s.batch_rbe = 0;
            cfl_try_terminate(side, task);
            return;
        }
        default: return;
    }
}

void pw_on_pop(Ctx& c, Side& side) {  // on_bloon_popped
    if (!observed(side.stats, KP::pop_observers)) return;
    each_live(side, TK_PW_CPP, [&](Task& task) {
        PwTask& s = *task.pw;
        if (s.capped) return;
        double a = s.amount;
        if (f32(s.given + s.amount) > s.cap) {
            a = f32(s.cap - s.given);
            s.capped = true;
        }
        add_cash(c, (int)s.player, a, KP::pop, KP::cash_pop);
        s.given = f32(s.given + a);
    });
}

void pw_on_leak(Ctx& c, Side& side, i64 row) {  // on_bloon_escaped
    if (!observed(side.stats, KP::leak_observers)) return;
    const Bloons& b = side.bloons;
    i64 rbe = (i64)((u64)true_rbe(c.d, (int)b.type_idx[row], (double)b.max_health[row]) & U32);
    each_live(side, TK_PW_CFL, [&](Task& task) {
        PwTask& s = *task.pw;
        if (!s.reporter) return;
        s.total_leaks = (i64)((u64)(s.total_leaks + 1) & U32);
        s.batch_leaks = (i64)((u64)(s.batch_leaks + 1) & U32);
        s.batch_rbe = (i64)((u64)(s.batch_rbe + rbe) & U32);
    });
}

void pw_on_cash_bonus(Ctx& c, int player) {  // on_cash_bonus_given
    Side& side = c.s.sides[(size_t)player];
    each_live(side, TK_PW_IOT, [&](Task& task) {
        PwTask& s = *task.pw;
        if (s.num_persists <= 0) return;
        s.num_persists -= 1;
        if (s.num_persists == 0) end_income_over_time(c, task);
    });
}

// powers_economy._on_leak_message on the receiving client (the caster): every payer
static void on_leak_message(Ctx& c, const NetMsg& m) {
    double leaks = (double)((u64)payload_int(m.payload, KP::leaks, 0) & U32);
    double rbe = (double)((u64)payload_int(m.payload, K::rbe, 0) & U32);
    Side& side = c.s.sides[(size_t)(1 - m.sender)];
    each_live(side, TK_PW_CFL, [&](Task& task) {
        PwTask& s = *task.pw;
        if (s.reporter) return;
        double money = f32(s.cfl[0] * f32(leaks)) + 0.0 + f32(s.cfl[1] * f32(rbe));
        if (s.cfl[2] > 0.0 && s.money_given + money > s.cfl[2]) money = f32(s.cfl[2] - s.money_given);
        double inc = f32(s.cfl[3] * f32(leaks)) + 0.0 + f32(s.cfl[4] * f32(rbe));
        if (s.cfl[5] > 0.0 && s.income_given + inc > s.cfl[5]) inc = f32(s.cfl[5] - s.income_given);
        if (money != 0.0) add_cash(c, (int)s.player, money, KP::per_leak, KP::cash_per_leak);
        if (inc != 0.0) set_income(c, s.player, c.s.players[(size_t)s.player].income + inc, KP::per_leak);
        s.money_given = f32(s.money_given + f32(money));
        s.income_given = f32(s.income_given + f32(inc));
        cfl_try_terminate(side, task);
    });
}

void pw_attach_round_duration(Ctx& c, Side& side, i64 modifier_task, const TCtx& t, i64 round_duration) {
    Task task;  // powers_economy.attach_round_duration (UnknownsConfig.eco_round_duration_anchor "cast")
    task.kind = TK_ROUND_DURATION;
    task.rd.make();
    RoundDurTask& r = *task.rd;
    r.id = c.s.new_id();
    r.modifier_task = modifier_task;
    r.end_round = side.round.round + round_duration;
    r.power = t.power >= 0 ? t.power : K::empty;
    add_live_task(c, side, std::move(task));
}

double pw_send_cost_mult(const Side& side, const Rules& r, bool camo, bool regrow, bool moab) {
    double m = 1.0;
    for (auto& x : side.spawn_modifiers) m = f32(m * f32(param_f(x.params, KP::BloonCostMultiplier)));
    if (!moab) {
        if (camo) {
            double cc = f32(r.camo_cost_mod);
            for (auto& x : side.spawn_modifiers) cc = f32(cc * f32(param_f(x.params, KP::CamoCostMultiplier)));
            m = f32(m * cc);
        }
        if (regrow) {
            double rr = f32(r.regen_cost_mod);
            for (auto& x : side.spawn_modifiers) rr = f32(rr * f32(param_f(x.params, KP::RegrowCostMultiplier)));
            m = f32(m * rr);
        }
    }
    return m;
}

double pw_send_eco(const Side& side, double eco) {
    if (side.spawn_modifiers.empty()) return eco;
    double neg = 1.0, pos = 1.0;
    for (auto& x : side.spawn_modifiers) {
        neg = f32(neg * f32(param_f(x.params, KP::IncomeNegativeMultiplier)));
        pos = f32(pos * f32(param_f(x.params, KP::IncomePositiveMultiplier)));
    }
    return f32(eco * (eco < 0.0 ? neg : pos));
}

// ------------------------------------------------------------------------------------------------------------
// Bloon powers at spawn (engine.tasks.powers_bloon.apply_at_spawn: the CBloonManager::Add modifier loop)
// ------------------------------------------------------------------------------------------------------------

// what apply_at_spawn reads from a modifier's params (immutable; built on the first spawn the modifier sees: a
// TargetingFilter is a Python dict (an OBJ value), and a field with OBJ spawn-modifier params keeps the GIL)
struct SmCache {
    bool has_filter = false;
    StatusFilter filter;
    i64 upgrade = 0;           // int(p.get("UpgradeBloon", 0) or 0)
    i64 upgrade_max = 0x4000;  // BLOON_TYPE_FLAGS[p.get("UpgradeBloonMax") or "ZOMG"]
    bool particle = false, compound = false;  // bool(p.get("ParticleEffect")), bool(p.get("CompoundEffect"))
    std::shared_ptr<const StatusParams> P;  // {"source", "modifier_id"} (+ "TargetingFilter")
};

static const u64 ST_MOAB_SPEED_FX = 1ull << 35;  // STATUS_FLAGS["MOABSpeedBoostEffect"]
static const i64 MOAB_CLASS_MIN_FLAG = 0x1000;

// apply_rank_increase_to_bloon::rank_increases (powers_bloon.RANK_INCREASES)
static i64 rank_next(i64 f) {
    switch (f) {
        case 0x2: return 0x4;
        case 0x4: return 0x8;
        case 0x8: return 0x10;
        case 0x10: return 0x20;
        case 0x20: return 0x40;
        case 0x40: return 0x200;
        case 0x80: return 0x200;
        case 0x100: return 0x400;
        case 0x200: return 0x400;
        case 0x400: return 0x800;
        case 0x800: return 0x1000;
        case 0x1000: return 0x2000;
        case 0x2000: return 0x4000;
        default: return f;
    }
}

static int type_of_flag(const Data& d, i64 f) {
    for (size_t i = 0; i < d.bloons.size(); i++)
        if (d.bloons[i].flag == f) return (int)i;
    return -1;
}

// powers_bloon.rank_increase: unchanged when flag >= max; else n table steps, then min(flag, max)
static int rank_increase(const Data& d, int ti, i64 n, i64 mx) {
    i64 cur = d.bloons[(size_t)ti].flag;
    if (cur >= mx) return ti;
    for (i64 i = 0; i < n; i++) cur = rank_next(cur);
    int r = type_of_flag(d, cur < mx ? cur : mx);
    return r >= 0 ? r : ti;  // bridge: every flag of the table is a GameData bloon type
}

static const SmCache& sm_cache(const Data& d, SpawnModifier& m) {
    if (m.cache) return *m.cache;
    auto cc = std::make_shared<SmCache>();
    const Val* f = dget(m.params, KP::TargetingFilter);
    Val fv;
    if (f && f->truthy()) {
        // a TargetingFilter dict (OBJ): status._filter_ok's view (the bridge refuses a shape it cannot read)
        if (f->t == Val::OBJ && status_filter_from_py(f->o, &cc->filter, &cc->has_filter)) fv = *f;
        else cc->has_filter = false;
    }
    if (const Val* u = dget(m.params, KP::UpgradeBloon)) {
        if (u->t == Val::INT) cc->upgrade = u->i;
        else if (u->t == Val::FLT) cc->upgrade = py_int(u->f);
        else if (u->t == Val::BOOL) cc->upgrade = u->b;
    }
    if (const Val* mx = dget(m.params, KP::UpgradeBloonMax)) {
        if (mx->t == Val::STR && !str_of(mx->s).empty()) {
            int ti = d.type_of(mx->s);
            if (ti >= 0) cc->upgrade_max = d.bloons[(size_t)ti].flag;
        }
    }
    const Val* pe = dget(m.params, KP::ParticleEffect);
    cc->particle = pe && pe->truthy();
    const Val* ce = dget(m.params, KP::CompoundEffect);
    cc->compound = ce && ce->truthy();
    auto p = std::make_shared<StatusParams>();
    p->d.push_back(KV{K::source, Val::st(m.source)});
    p->d.push_back(KV{K::modifier_id, Val::in(m.id)});
    if (cc->has_filter) {
        p->d.push_back(KV{KP::TargetingFilter, fv});
        p->has_filter = true;
        p->filter = cc->filter;
    }
    cc->P = std::move(p);
    m.cache = cc;
    return *m.cache;
}

int pw_apply_at_spawn(Ctx& c, Side& side, int ti, bool sent, double* health, std::vector<StatusInst>* statuses,
                      bool rank_up) {
    const Data& d = c.d;
    int orig = ti, cur = ti;
    auto have = [&](u64 bit) {
        for (auto& s : *statuses)
            if (s.bit == bit) return true;
        return false;
    };
    for (auto& m : side.spawn_modifiers) {
        i64 a = m.affects;
        if (!(((a & 4) && sent) || ((a & 2) && !sent))) continue;
        const SmCache& cc = sm_cache(d, m);
        if (cc.has_filter && !status_filter_ok(cc.filter, d.bloons[(size_t)cur].name, 0)) continue;
        if (m.persists != -1) {
            if (m.persists <= 0) continue;
            m.persists -= 1;
        }
        if (cc.upgrade > 0 && rank_up) cur = rank_increase(d, cur, cc.upgrade, cc.upgrade_max);
        if (m.health_multiplier != 1.0) *health = f32(*health * f32(m.health_multiplier));
        i64 layers = m.affects_children ? -1 : 1;
        double rem = f32(m.remaining);
        if (m.speed_multiplier != 1.0 && !have(ST_BLOON_SPEED_BOOST)) {  // AddStatusEffect refresh 0: the first wins
            StatusInst st;
            st.bit = ST_BLOON_SPEED_BOOST;
            st.remaining = rem;
            st.layers_left = layers;
            st.speed_scale = f32(m.speed_multiplier);
            st.has_src_player = true;
            st.source_player = m.owner_player;
            st.P = cc.P;
            st.duration = rem;
            statuses->push_back(std::move(st));
        }
        if (cc.particle && !have(ST_SPEED_FX)) {  // step 7a: CParticleEffectStatusEffect (0x200000)
            StatusInst fx;
            fx.bit = ST_SPEED_FX;
            fx.remaining = rem;
            fx.layers_left = layers;
            fx.has_src_player = true;
            fx.source_player = m.owner_player;
            fx.P = cc.P;
            fx.duration = rem;
            statuses->push_back(std::move(fx));
        }
        if (cc.compound && d.bloons[(size_t)cur].flag >= MOAB_CLASS_MIN_FLAG && !have(ST_MOAB_SPEED_FX)) {
            StatusInst fx;  // step 7b: CVisualStatusEffect(1<<35, remaining, one layer)
            fx.bit = ST_MOAB_SPEED_FX;
            fx.remaining = rem;
            fx.layers_left = 1;
            fx.has_src_player = true;
            fx.source_player = m.owner_player;
            fx.P = cc.P;
            fx.duration = rem;
            statuses->push_back(std::move(fx));
        }
    }
    if (cur != orig && sent && d.bloons[(size_t)cur].flag >= MOAB_CLASS_MIN_FLAG &&
        MOAB_CLASS_MIN_FLAG > d.bloons[(size_t)orig].flag && side.round.round < d.rules.difficulty_moab_full_strength_round)
        *health = f32(*health * 0.5);  // SENT_MOAB_HEALTH_FACTOR: the halving tests the final type (0x100109d8a)
    return cur;
}

static int eco_power_effect_key() { return KP::power_effect; }

// "power_effect" (match.powers.on_message -> _apply_power_message: InstantUse, so no position) and
// "opponent_bloon_leaks" (powers_economy._on_leak_message) arrivals
static bool eco_on_message(Ctx& c, const NetMsg& m) {
    if (m.kind == KP::opponent_bloon_leaks) {
        on_leak_message(c, m);
        return true;
    }
    if (m.kind != KP::power_effect) return false;
    const Val* pv = dget(m.payload, K::power);
    int spec = (pv && pv->t == Val::STR) ? power_spec_index(c.d, pv->s) : -1;
    if (spec < 0) return false;  // unreachable: bridge.check_supported refuses the message
    const PowSpec& ps = *c.d.specs[(size_t)spec]->pw;
    i64 target = payload_int(m.payload, K::target, 1 - m.sender);
    i64 caster = payload_int(m.payload, K::caster, m.sender);
    fire_power_tasks(c, (int)caster, (int)target, spec, ps, false, 0.0, 0.0, false);
    return true;
}

// match.powers._fire_mirror_tasks: the GiveCashForLeaks roots on the caster's field, extra["mirror"]
static void fire_mirror_tasks(Ctx& c, int caster, int spec, const PowSpec& ps) {
    const WeaponSpec& w = *c.d.specs[(size_t)spec]->weapon(0);
    for (const TaskNode& n : w.tasks) {
        if (n.type != TT_PW_CFL) continue;
        TCtx t;
        t.side = &c.s.sides[(size_t)caster];
        t.owner_player = caster;
        t.has_slot = true;
        t.weapon_slot = 0;
        t.power = ps.name;
        t.spec = spec;
        t.ref_slot = 0;
        t.mirror = true;
        run_task(c, n, t);
    }
}

// ---- import / export (bloonsim/fast/powers.py task_pack / task_unpack; keep in sync) ----
// ("sabotage_profile", id, task_type, player, power, caster, duration_time, duration_round, end_round, elapsed,
//  disable_abilities, disable_powers, disable_selling, multiplier, source_mask, alive)
// ("income_over_time", id, owner_player, num_persists, duration_time, end_round, multiplier, power, elapsed, alive,
//  remove_on_round_end)
// ("cash_per_pop", id, owner_player, amount, duration, cap, given, elapsed, capped, power, origin, alive,
//  remove_on_round_end)   [children () only]
// ("cash_for_leaks", id, owner_player, reporter, duration_leaks, duration_time, end_round, money_per_leak,
//  money_per_rbe, money_cap, income_per_leak, income_per_rbe, income_cap, power, money_given, income_given,
//  batch_leaks, batch_rbe, timer, elapsed, total_leaks, alive, remove_on_round_end)

int pw_task_kind_of(const char* name) {
    if (std::strcmp(name, "sabotage_profile") == 0) return TK_PW_PROFILE;
    if (std::strcmp(name, "income_over_time") == 0) return TK_PW_IOT;
    if (std::strcmp(name, "cash_per_pop") == 0) return TK_PW_CPP;
    if (std::strcmp(name, "cash_for_leaks") == 0) return TK_PW_CFL;
    if (std::strcmp(name, "status_on_spawn") == 0) return TK_PW_STATUS;
    return -1;
}

// ("status_on_spawn", id, owner_player, remaining, spec (TaskSpec), power, owner_tower, alive, remove_on_round_end,
//  power spec index, root index)
static bool status_task_from(PyObject* o, Task& task) {
    Seq s(o);
    task.kind = TK_PW_STATUS;
    task.pw.make();
    PwTask& t = *task.pw;
    bool rore = false;
    i64 spec = -1;
    bool ok = s.ok() && s.size() == 11 && as_i64(s[1], &t.id) && as_i64(s[2], &t.player) &&
              as_f64(s[3], &t.remaining) && as_i64(s[6], &t.owner_tower) && as_bool(s[7], &task.alive) &&
              as_bool(s[8], &rore) && as_i64(s[9], &spec) && as_i64(s[10], &t.root) && !rore;
    if (ok) {
        t.spec_obj = Val::ob(s[4]);
        t.power = intern(s[5]);
        t.spec = (int)spec;
    }
    if (!ok && !PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "status_on_spawn tuple");
    return ok;
}

static PyObject* status_task_to(const Task& task) {
    const PwTask& t = *task.pw;
    static PyObject* kind = PyUnicode_InternFromString("status_on_spawn");
    return Py_BuildValue("(OLLdNOLOOiL)", kind, t.id, t.player, t.remaining, val_to_py(t.spec_obj), pystr(t.power),
                         t.owner_tower, task.alive ? Py_True : Py_False, Py_False, t.spec, t.root);
}

static bool eco_task_from(PyObject* o, int kind, Task& task) {
    if (kind == TK_PW_STATUS) return status_task_from(o, task);
    Seq s(o);
    task.kind = kind;
    task.pw.make();
    PwTask& t = *task.pw;
    bool rore = false, ok = false;
    if (kind == TK_PW_IOT && s.ok() && s.size() == 11) {
        ok = as_i64(s[1], &t.id) && as_i64(s[2], &t.player) && as_i64(s[3], &t.num_persists) &&
             as_f64(s[4], &t.duration_time) && as_i64(s[5], &t.end_round) && as_f64(s[6], &t.multiplier) &&
             as_f64(s[8], &t.elapsed) && as_bool(s[9], &task.alive) && as_bool(s[10], &rore);
        if (ok) t.power = intern(s[7]);
    } else if (kind == TK_PW_CPP && s.ok() && s.size() == 13) {
        Seq og(s[10]);
        ok = as_i64(s[1], &t.id) && as_i64(s[2], &t.player) && as_f64(s[3], &t.amount) &&
             as_f64(s[4], &t.duration) && as_f64(s[5], &t.cap) && as_f64(s[6], &t.given) &&
             as_f64(s[7], &t.elapsed) && as_bool(s[8], &t.capped) && og.ok() && og.size() == 2 &&
             as_f64(og[0], &t.ox) && as_f64(og[1], &t.oy) && as_bool(s[11], &task.alive) && as_bool(s[12], &rore);
        if (ok) t.power = intern(s[9]);
    } else if (kind == TK_PW_CFL && s.ok() && s.size() == 23) {
        ok = as_i64(s[1], &t.id) && as_i64(s[2], &t.player) && as_bool(s[3], &t.reporter) &&
             as_i64(s[4], &t.duration_leaks) && as_f64(s[5], &t.duration_time) && as_i64(s[6], &t.end_round) &&
             as_f64(s[14], &t.money_given) && as_f64(s[15], &t.income_given) && as_i64(s[16], &t.batch_leaks) &&
             as_i64(s[17], &t.batch_rbe) && as_f64(s[18], &t.timer) && as_f64(s[19], &t.elapsed) &&
             as_i64(s[20], &t.total_leaks) && as_bool(s[21], &task.alive) && as_bool(s[22], &rore);
        for (int i = 0; ok && i < 6; i++) ok = as_f64(s[7 + i], &t.cfl[i]);
        if (ok) t.power = intern(s[13]);
    }
    if (!ok || rore) {  // remove_on_round_end True is refused by bloonsim/fast/powers.py task_reason
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "power live-task tuple");
        return false;
    }
    return true;
}

static PyObject* eco_task_to(const Task& task) {
    if (task.kind == TK_PW_STATUS) return status_task_to(task);
    const PwTask& t = *task.pw;
    PyObject* al = task.alive ? Py_True : Py_False;
    if (task.kind == TK_PW_IOT)
        return Py_BuildValue("(OLLLdLdOdOO)", pystr(KP::income_over_time), t.id, t.player, t.num_persists,
                             t.duration_time, t.end_round, t.multiplier, pystr(t.power), t.elapsed, al, Py_False);
    if (task.kind == TK_PW_CPP)
        return Py_BuildValue("(OLLdddddOO(dd)OO)",pystr(KP::cash_per_pop), t.id, t.player, t.amount, t.duration,
                             t.cap, t.given, t.elapsed, t.capped ? Py_True : Py_False, pystr(t.power), t.ox, t.oy,
                             al, Py_False);
    return Py_BuildValue("(OLLOLdLddddddOddLLddLOO)", pystr(KP::cash_for_leaks), t.id, t.player,
                         t.reporter ? Py_True : Py_False, t.duration_leaks, t.duration_time, t.end_round, t.cfl[0],
                         t.cfl[1], t.cfl[2], t.cfl[3], t.cfl[4], t.cfl[5], pystr(t.power), t.money_given,
                         t.income_given, t.batch_leaks, t.batch_rbe, t.timer, t.elapsed, t.total_leaks, al, Py_False);
}

bool pw_task_from(PyObject* o, Task& task) {
    Seq s(o);
    if (!s.ok() || s.size() < 1) { PyErr_SetString(PyExc_ValueError, "power live-task tuple"); return false; }
    PyObject* k = s[0];
    int kind = PyUnicode_Check(k) ? pw_task_kind_of(PyUnicode_AsUTF8(k)) : -1;
    if (kind != TK_PW_PROFILE) return eco_task_from(o, kind, task);
    if (s.size() != 16) { PyErr_SetString(PyExc_ValueError, "sabotage_profile tuple"); return false; }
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
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// [B-147] the track powers' task types (engine.tasks.powers_track): CreateAtPathPoint, FireOverTime, ScreenWipe
// ------------------------------------------------------------------------------------------------------------

static const float LEHMER_UNIT = 4.656612873077393e-10f;  // powers_track._LEHMER_UNIT (@0x100b15710)
static const double SIDE_WIDTH_D = 240.0;                  // constants.SIDE_WIDTH

// powers_track._live_ctx: core._ctx_from_live with the counted user tower (the power tower is not in side.towers);
// extra = {"underground_ok"}
static TCtx track_live_ctx(Side& side, PwTask& s) {
    TCtx t;
    t.side = &side;
    t.owner_player = s.player;
    if (s.owner_tower && side.tower(s.owner_tower)) {
        t.has_tower = true;
        t.tower_id = s.owner_tower;
    } else if (s.user_tower) {
        t.has_tower = true;
        t.tower_id = s.user_tower->id;
        t.ptower = s.user_tower.get();
        t.psp = &s.user_tower;
    }
    t.has_slot = s.has_slot;
    t.weapon_slot = s.weapon_slot;
    t.ox = s.ox;
    t.oy = s.oy;
    t.spec = s.spec;
    t.ref_slot = 0;
    t.path = s.path;
    t.can_hit_camo = s.can_hit_camo;
    t.snap = s.snap;
    t.ug_ok = s.ug_ok;
    return t;
}

// the live state's head (FireOverTimeState / ScreenWipeState: id, owner, task_ref, camo, underground_ok, weapon slot,
// modifier_snapshot, the counted user tower)
static Task track_task(Ctx& c, int kind, const TaskNode& node, TCtx& t) {
    Task task;
    task.kind = kind;
    task.pw.make();
    PwTask& s = *task.pw;
    s.id = c.s.new_id();
    Tower* tw = tctx_tower(t);
    s.owner_tower = tw ? tw->id : 0;
    s.player = t.owner_player;
    s.spec = t.spec;
    s.path = t.path;
    s.node = &node;
    s.can_hit_camo = t.can_hit_camo;
    s.ug_ok = t.ug_ok;
    s.has_slot = t.has_slot;
    s.weapon_slot = t.weapon_slot;
    s.snap = t.snap;
    s.timer = 0.0;
    if (tw) s.user_tower = t.psp ? *t.psp : std::make_shared<Tower>(*tw);
    return task;
}

// CFireOverTimeTask::FireSubTasks: every sub-task at (bloon, position, (0, 0)): run_children with target_bloon,
// hit_row None, origin = target_point = the position, heading None
static void fot_fire(Ctx& c, const TaskNode& node, const TCtx& t, const PwTask& s) {
    for (int i = 0; i < (int)node.children.size(); i++) {
        if (contains(node.disabled, i)) continue;
        TCtx ct = t;
        ct.path.push_back(i);
        ct.has_target = s.has_target;
        ct.target_bloon = s.target_bloon;
        ct.has_row = false;
        ct.ox = s.ox;
        ct.oy = s.oy;
        ct.has_tp = true;
        ct.tpx = s.ox;
        ct.tpy = s.oy;
        ct.has_heading = false;
        run_task(c, node.children[i], ct);
    }
}

// powers_track.fire_over_time (CFireOverTimeTask::FireAt): range / retarget from the weapon on the power tower, the
// sub-tasks at once, then the live "fireovertime" task (timer 0, elapsed 0)
static void do_fot(Ctx& c, const TaskNode& node, TCtx& t) {
    const PwNode& n = *node.pwn;
    Tower* tw = tctx_tower(t);
    double rng = 0.0;
    bool retarget = true;
    if (t.spec >= 0 && tw) {
        const TowerSpec& ts = *c.d.specs[(size_t)t.spec];
        const WeaponSpec* w = ts.weapon(t.ref_slot);
        if (w && !w->noref && ts.pw) {  // weapon_range / weapon_mode of the power tower (static.py compile)
            rng = ts.pw->target_range;
            retarget = ts.pw->fot_retarget;
        }
    }
    Task task = track_task(c, TK_PW_FOT, node, t);
    PwTask& s = *task.pw;
    s.ox = f32(t.ox);
    s.oy = f32(t.oy);
    s.duration = n.duration;
    s.tick = n.tick;
    s.elapsed = 0.0;
    s.has_target = t.has_target;
    s.target_bloon = t.target_bloon;
    s.retarget = retarget;
    s.range = f32(rng);
    fot_fire(c, node, t, s);
    add_live_task(c, *t.side, std::move(task));
}

// powers_track.live_fire_over_time (CFireOverTimeTask::Process, float32)
static void live_fot(Ctx& c, Side& side, Task& task) {
    PwTask& s = *task.pw;
    const float tick = (float)s.tick;
    if (tick > 0.0f) {
        while ((float)s.timer >= tick) {
            TCtx t = track_live_ctx(side, s);
            if (s.retarget) {  // GetClosestBloon(position, range), the manager's empty filter
                std::vector<i64> rows;
                rows_in_range(c.d, side, s.ox, s.oy, s.range, true, true, &rows);
                i64 tg = rows.empty() ? -1 : find_target(c, side, rows, K2::Close, s.ox, s.oy, 0.0, 0.0);
                s.has_target = tg >= 0;
                s.target_bloon = tg >= 0 ? tg : 0;
            }
            fot_fire(c, *s.node, t, s);
            s.timer = (double)((float)s.timer - tick);
        }
    }
    if ((float)s.elapsed >= (float)s.duration) task.alive = false;
    s.timer = (double)((float)s.timer + DT_F);
    s.elapsed = (double)((float)s.elapsed + DT_F);
}

// powers_track.screen_wipe (CScreenWipeTask::FireAt, float32): the offsets on the field's width (negated on slot 0),
// one tower-RNG multiplier per offset, the offsets shuffled with the tower RNG (std::random_shuffle as compiled: the
// one-past-the-end slot holds UnknownsConfig.screen_wipe_oob_slot_value)
static void do_wipe(Ctx& c, const TaskNode& node, TCtx& t) {
    const PwNode& n = *node.pwn;
    Side& side = *t.side;
    float fox, foy;
    field_origin(side, &fox, &foy);
    const double ox = fox, oy = foy;
    const float x0 = (float)ox, x1 = (float)(ox + SIDE_WIDTH_D), y0 = (float)oy;
    const i64 slot = side.index;
    const float lo = (float)n.sm_lo, hi = (float)n.sm_hi;
    const double sx = slot != 0 ? x0 : x1, sy = y0;
    std::vector<double> offsets, mults;
    if (n.count) {
        const float step = (x1 - x0) / (float)(n.count + 1);
        for (i64 i = 1; i <= n.count; i++) {
            float v = (float)i * step;
            if (slot == 0) v = -v;
            offsets.push_back(v);
            i64 r = 0;
            if (!tower_rng_next(c, t, &r)) r = 0;
            const float u = (float)r * LEHMER_UNIT;
            const float hl = hi - lo;
            const float m = hl * u;
            mults.push_back(m + lo);
        }
        const size_t nn = offsets.size();
        if (nn >= 2) {  // _shuffle
            std::vector<double> arr = offsets;
            arr.push_back(n.oob);
            u64 d = nn;
            for (size_t k = 0; k + 1 < nn; k++) {
                i64 r = 0;
                bool got = tower_rng_next(c, t, &r);
                u64 j = got ? ((u64)r & 0xFFFFFFFFull) % d : 0;
                std::swap(arr[k], arr[k + 1 + j]);
                d -= 1;
            }
            arr.resize(nn);
            offsets.swap(arr);
        }
    }
    Task task = track_task(c, TK_PW_WIPE, node, t);
    PwTask& s = *task.pw;
    s.ox = f32(sx - ox);
    s.oy = f32(sy - oy);
    s.duration = n.duration;
    s.offsets = std::move(offsets);
    s.mults = std::move(mults);
    s.elapsed = 0.0;
    add_live_task(c, side, std::move(task));
}

// powers_track._wipe_fire (CScreenWipeTask::FireSubTasks((offset, 0), mult)): every sub-task at start + (offset, 0)
// heading down ((0, 1)), no bloon; a projectile's speed x mult (+ 0)
static void wipe_fire(Ctx& c, const TaskNode& node, const TCtx& t, double sox, double soy, double offset, double mult) {
    Side& side = *t.side;
    float fox, foy;
    field_origin(side, &fox, &foy);
    const double ox = fox, oy = foy;
    const double wx = f32(f32(sox + ox) + f32(offset));
    const double wy = f32(f32(soy + oy) + 0.0);
    const double px = f32(wx - ox), py = f32(wy - oy);
    for (int i = 0; i < (int)node.children.size(); i++) {
        if (contains(node.disabled, i)) continue;
        TCtx ct = t;
        ct.path.push_back(i);
        ct.ox = px;
        ct.oy = py;
        ct.has_tp = true;
        ct.tpx = px;
        ct.tpy = py;
        ct.has_heading = true;
        ct.heading = PI_D;
        ct.has_target = false;
        ct.has_row = false;
        ct.has_dir = true;
        ct.dir_x = 0.0;
        ct.dir_y = 1.0;
        ct.dir_h = PI_D;
        const TaskNode& ch = node.children[i];
        if (ch.type == TT_PROJECTILE) {
            std::deque<Task>& q = c.in_tasks ? side.pending_tasks : side.tasks;
            size_t before = q.size();
            spawn_projectile(c, ch, ct);
            if (q.size() > before && q.back().kind == TK_PROJECTILE) {
                Projectile& p = q.back().p;
                p.speed = f32(f32(f32(p.speed) * f32(mult)) + 0.0);
            }
        } else {
            run_task(c, ch, ct);
        }
    }
}

// powers_track.live_screen_wipe (CScreenWipeTask::Process): one juggernaut per tick while Duration > elapsed, then
// every remaining one at once
static void live_wipe(Ctx& c, Side& side, Task& task) {
    PwTask& s = *task.pw;
    if (s.offsets.empty()) {
        task.alive = false;
        return;
    }
    TCtx t = track_live_ctx(side, s);
    if ((float)s.duration > (float)s.elapsed) {
        double off = s.offsets.front(), m = s.mults.front();
        s.offsets.erase(s.offsets.begin());
        s.mults.erase(s.mults.begin());
        wipe_fire(c, *s.node, t, s.ox, s.oy, off, m);
        s.elapsed = (double)((float)s.elapsed + DT_F);
        return;
    }
    std::vector<double> offs = s.offsets, ms = s.mults;
    size_t k = std::min(offs.size(), ms.size());
    for (size_t i = 0; i < k; i++) wipe_fire(c, *s.node, t, s.ox, s.oy, offs[i], ms[i]);
    s.offsets.clear();
    s.mults.clear();
}

// powers_track.create_at_path_point (CCreateAtPathPointTask::FireAt): every sub-task at each shield point with the
// FireAt bloon (origin = target_point = the point, hit_row None)
static void do_pathpoint(Ctx& c, const TaskNode& node, TCtx& t) {
    const MapSide* ms = t.side->ms;
    if (!ms) return;
    const std::vector<std::pair<double, double>> pts = ms->shield;
    for (auto& pt : pts) {
        const double px = f32(pt.first), py = f32(pt.second);
        for (int i = 0; i < (int)node.children.size(); i++) {
            if (contains(node.disabled, i)) continue;
            TCtx ct = t;
            ct.path.push_back(i);
            ct.ox = px;
            ct.oy = py;
            ct.has_tp = true;
            ct.tpx = px;
            ct.tpy = py;
            ct.has_row = false;
            run_task(c, node.children[i], ct);
        }
    }
}

static void track_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.pwn->code) {
        case TT_PW_PATHPOINT: do_pathpoint(c, node, t); return;
        case TT_PW_FOT: do_fot(c, node, t); return;
        default: do_wipe(c, node, t); return;
    }
}

static void track_process_live(Ctx& c, Side& side, Task& task) {
    if (task.kind == TK_PW_FOT) live_fot(c, side, task);
    else live_wipe(c, side, task);
}

// the counted power tower: (id, type_name, x, y, owner, placed_tick, rng_state); every other TowerState field has its
// default (bloonsim/fast/powers.py live_track_reason checks it)
static PyObject* power_tower_to(const std::shared_ptr<Tower>& t) {
    if (!t) Py_RETURN_NONE;
    return Py_BuildValue("(LOddLLL)", t->id, pystr(t->type_name), t->x, t->y, t->owner, t->placed_tick, t->rng_state);
}

static bool power_tower_from(PyObject* o, int spec, std::shared_ptr<Tower>* out) {
    if (o == Py_None) return true;
    Seq s(o);
    auto t = std::make_shared<Tower>();
    if (!s.ok() || s.size() != 7 || !as_i64(s[0], &t->id) || !PyUnicode_Check(s[1]) || !as_f64(s[2], &t->x) ||
        !as_f64(s[3], &t->y) || !as_i64(s[4], &t->owner) || !as_i64(s[5], &t->placed_tick) ||
        !as_i64(s[6], &t->rng_state)) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "power tower pack");
        return false;
    }
    t->type_name = intern(s[1]);
    t->kind = K2::k_power;
    t->spec = spec;
    t->targeting = K2::First;
    *out = t;
    return true;
}

static PyObject* doubles_list(const std::vector<double>& v) {
    PyObject* l = PyList_New((Py_ssize_t)v.size());
    for (size_t i = 0; i < v.size(); i++) PyList_SET_ITEM(l, i, PyFloat_FromDouble(v[i]));
    return l;
}

// ("fireovertime", id, owner_tower, owner_player, ref, path, origin, duration, tick, timer, elapsed, target_bloon|None,
//  retarget, range, can_hit_camo, underground_ok, weapon_slot|None, modifier_snapshot, user_tower|None, alive,
//  remove_on_round_end)
// ("screenwipe", id, owner_tower, owner_player, ref, path, origin, duration, offsets, multipliers, elapsed,
//  can_hit_camo, underground_ok, weapon_slot|None, modifier_snapshot, user_tower|None, alive, remove_on_round_end)
// (import: the power spec index in place of ref)
PyObject* pw_live_to(const Data& d, const Task& task) {
    const PwTask& s = *task.pw;
    const WeaponSpec* w = d.specs[(size_t)s.spec]->weapon(0);
    std::vector<i64> path(s.path.begin(), s.path.end());
    PyObject* al = task.alive ? Py_True : Py_False;
    if (task.kind == TK_PW_FOT)
        return Py_BuildValue("(sLLLNN(dd)ddddNOdOONNNOO)", "fireovertime", s.id,
                             s.owner_tower, s.player, val_to_py(w->ref), ints_to_tuple(path), s.ox, s.oy, s.duration,
                             s.tick, s.timer, s.elapsed, opt_int_py(s.has_target, s.target_bloon),
                             s.retarget ? Py_True : Py_False, s.range, s.can_hit_camo ? Py_True : Py_False,
                             s.ug_ok ? Py_True : Py_False, opt_int_py(s.has_slot, s.weapon_slot), modsnap_to(s.snap),
                             power_tower_to(s.user_tower), al, Py_False);
    return Py_BuildValue("(sLLLNN(dd)dNNdOONNNOO)", "screenwipe", s.id, s.owner_tower, s.player, val_to_py(w->ref),
                         ints_to_tuple(path), s.ox, s.oy, s.duration, doubles_list(s.offsets), doubles_list(s.mults),
                         s.elapsed, s.can_hit_camo ? Py_True : Py_False, s.ug_ok ? Py_True : Py_False,
                         opt_int_py(s.has_slot, s.weapon_slot), modsnap_to(s.snap), power_tower_to(s.user_tower), al,
                         Py_False);
}

// (doubles_from: fs_actions.cpp, appends to an empty vector)
bool pw_live_from(const Data& d, PyObject* o, Task& task) {
    Seq s(o);
    if (!s.ok() || s.size() < 1 || !PyUnicode_Check(s[0])) {
        PyErr_SetString(PyExc_ValueError, "track live-task tuple");
        return false;
    }
    bool fot = PyUnicode_CompareWithASCIIString(s[0], "fireovertime") == 0;
    task.kind = fot ? TK_PW_FOT : TK_PW_WIPE;
    task.pw.make();
    PwTask& t = *task.pw;
    i64 spec = -1;
    std::vector<i64> path;
    bool rore = false;
    bool ok = s.size() == (fot ? 21 : 18) && as_i64(s[1], &t.id) && as_i64(s[2], &t.owner_tower) &&
              as_i64(s[3], &t.player) && as_i64(s[4], &spec) && ints_from(s[5], &path);
    if (ok) {
        Seq og(s[6]);
        ok = og.ok() && og.size() == 2 && as_f64(og[0], &t.ox) && as_f64(og[1], &t.oy) && as_f64(s[7], &t.duration);
    }
    if (ok && fot) {
        ok = as_f64(s[8], &t.tick) && as_f64(s[9], &t.timer) && as_f64(s[10], &t.elapsed) &&
             opt_i64(s[11], &t.has_target, &t.target_bloon) && as_bool(s[12], &t.retarget) &&
             as_f64(s[13], &t.range) && as_bool(s[14], &t.can_hit_camo) && as_bool(s[15], &t.ug_ok) &&
             opt_i64(s[16], &t.has_slot, &t.weapon_slot) && modsnap_from(s[17], &t.snap) &&
             power_tower_from(s[18], (int)spec, &t.user_tower) && as_bool(s[19], &task.alive) && as_bool(s[20], &rore);
    } else if (ok) {
        ok = doubles_from(s[8], &t.offsets) && doubles_from(s[9], &t.mults) && as_f64(s[10], &t.elapsed) &&
             as_bool(s[11], &t.can_hit_camo) && as_bool(s[12], &t.ug_ok) &&
             opt_i64(s[13], &t.has_slot, &t.weapon_slot) && modsnap_from(s[14], &t.snap) &&
             power_tower_from(s[15], (int)spec, &t.user_tower) && as_bool(s[16], &task.alive) && as_bool(s[17], &rore);
    }
    if (ok) {
        t.spec = (int)spec;
        for (i64 x : path) t.path.push_back((int)x);
        t.node = node_at(d, t.spec, 0, t.path);
        ok = t.node && t.node->pwn && t.node->pwn->code == (fot ? TT_PW_FOT : TT_PW_WIPE) && !rore;
    }
    if (!ok) {
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ValueError, "track live-task tuple");
        return false;
    }
    return true;
}

PyObject* pw_task_to(const Task& task) {
    if (task.kind != TK_PW_PROFILE) return eco_task_to(task);
    const PwTask& t = *task.pw;
    return Py_BuildValue("(OLOLOLdLLdOOOdLO)", pystr(KP::sabotage_profile), t.id, pystr(t.task_type), t.player,
                         pystr(t.power), t.caster, t.duration_time, t.duration_round, t.end_round, t.elapsed,
                         t.disable_abilities ? Py_True : Py_False, t.disable_powers ? Py_True : Py_False,
                         t.disable_selling ? Py_True : Py_False, t.multiplier, t.source_mask,
                         task.alive ? Py_True : Py_False);
}

}  // namespace fs
