// [C3] Native tower actions: PlaceTower, UpgradeTower, SellTower, SetTargeting, SetAimPoint, UseAbility (begin path),
// TowerCommand (the non-aircraft rejection) as match.match._do_place / _do_upgrade / _do_sell / _do_targeting /
// _do_aim / _do_ability / _do_command apply them in APPLY_ACTIONS, with the tower lifecycle they need
// (engine.towers.create_tower / apply_upgrade / remove_tower / draw_sort_towers / set_manual_target /
// _fire_placement_sequence), placement legality (engine.placement.can_place: data.mask.mask_allows,
// footprints_overlap) and prices (match.match.tower_price, engine.towers.sell_value).
//
// Scope (docs/simulator/cpp_resync_b.md section B7, package 0 remainder): what a native field can hold. A due action
// the C++ engine cannot apply exactly makes tower_actions_precheck() return false, so the whole tick runs on Python
// (Sim.step code 2): a placement of a tower type whose (type, ()) spec does not compile or whose lifecycle is not
// ported (TowerLife.native: lifetimes, aircraft, auras, CanBeOverlapped), an upgrade to such a spec, a sale under a
// RoundSellPriceModifier or whose GoneTower a status reads. CollectAt / HoverCollect / WithdrawBank call package 5's
// fs_collectables entry points. Everything that is
// zero on a native field is skipped with a comment: tower modifiers (Cost pairs, auras, Price Gouge), the sabotage
// UI gates (Sell Freeze, Deactivated Abilities, UITowerCostMult), money multipliers, Monkey Farmer (pack time).
#include "fs_decl.h"

namespace fs {

enum PendingKind : int {
    PA_PLACE = 3, PA_UPGRADE, PA_SELL, PA_TARGETING, PA_AIM, PA_ABILITY, PA_COMMAND, PA_COLLECT, PA_WITHDRAW, PA_HOVER,
    PA_CURSOR,  // package 6: SetCursor (fs_aircraft.cpp air_set_cursor)
    PA_COLLECT_IDS  // [collects] CollectIds (fs_collectables.cpp col_collect_ids)
};

namespace KA {
int tower_id, path, tier, upgrade_seq, value, mode, slot, why, blocking_tower, sell, cash_sell, abilities_blocked,
    bank, cash_bank;
int EV_TOWER_PLACED, EV_TOWER_UPGRADED, EV_TOWER_SOLD, EV_TARGETING_CHANGED, EV_ABILITY_USED;
int R_INVALID_PLACEMENT, R_NO_SUCH_TOWER, R_NOT_OWNER, R_MAX_TIER, R_ILLEGAL_CROSSPATH, R_UPGRADE_LOCKED,
    R_SELL_BLOCKED, R_INVALID_TARGET_MODE, R_NO_ABILITY, R_ABILITY_NOT_READY, R_ABILITIES_BLOCKED, R_INVALID_ARGUMENT,
    R_LIMITED_TOWER;
int mask, bounds, overlap, why_path, why_rng, claimed, MonkeyFarmer, BananaFarm, farmer_no_data, farmer_lobby,
    farmer_farm, RoboFarmer, robo_no_data, robo_lobby, robo_farm;
int PlaceTower, UpgradeTower, SellTower, SetTargeting, SetAimPoint, UseAbility, TowerCommand, CollectAt, WithdrawBank,
    HoverCollect, RedeployTower;
}  // namespace KA

void init_keys_actions() {
    using namespace KA;
#define I(v, s) v = intern(s);
    I(tower_id, "tower_id") I(path, "path") I(tier, "tier") I(upgrade_seq, "upgrade_seq") I(value, "value")
    I(mode, "mode") I(slot, "slot") I(why, "why") I(blocking_tower, "blocking_tower") I(sell, "sell")
    I(cash_sell, "cash_sell") I(abilities_blocked, "abilities_blocked") I(bank, "bank") I(cash_bank, "cash_bank")
    I(EV_TOWER_PLACED, "tower_placed") I(EV_TOWER_UPGRADED, "tower_upgraded") I(EV_TOWER_SOLD, "tower_sold")
    I(EV_TARGETING_CHANGED, "targeting_changed") I(EV_ABILITY_USED, "ability_used")
    I(R_INVALID_PLACEMENT, "invalid_placement") I(R_NO_SUCH_TOWER, "no_such_tower") I(R_NOT_OWNER, "not_owner")
    I(R_MAX_TIER, "max_tier") I(R_ILLEGAL_CROSSPATH, "illegal_crosspath") I(R_UPGRADE_LOCKED, "upgrade_locked")
    I(R_SELL_BLOCKED, "sell_blocked") I(R_INVALID_TARGET_MODE, "invalid_target_mode") I(R_NO_ABILITY, "no_ability")
    I(R_ABILITY_NOT_READY, "ability_not_ready") I(R_ABILITIES_BLOCKED, "abilities_blocked")
    I(R_INVALID_ARGUMENT, "invalid_argument") I(R_LIMITED_TOWER, "limited_tower")
    I(mask, "mask") I(bounds, "bounds") I(overlap, "overlap") I(why_path, "path must be 0 or 1")
    I(why_rng, "UpgradeTower.rng_state needs MatchConfig.spectator")
    I(PlaceTower, "PlaceTower") I(UpgradeTower, "UpgradeTower") I(SellTower, "SellTower")
    I(SetTargeting, "SetTargeting") I(SetAimPoint, "SetAimPoint") I(UseAbility, "UseAbility")
    I(TowerCommand, "TowerCommand") I(CollectAt, "CollectAt") I(WithdrawBank, "WithdrawBank")
    I(HoverCollect, "HoverCollect") I(RedeployTower, "RedeployTower")
    I(claimed, "claimed") I(MonkeyFarmer, "MonkeyFarmer") I(BananaFarm, "BananaFarm")
    I(farmer_no_data, "MonkeyFarmer: not in the game data")
    I(farmer_lobby, "MonkeyFarmer: LobbyRules.ShouldAllowMonkeyFarmer is false")
    I(farmer_farm, "MonkeyFarmer: needs a BananaFarm in the loadout")
    I(RoboFarmer, "RoboFarmer")
    I(robo_no_data, "RoboFarmer: not in the game data")
    I(robo_lobby, "RoboFarmer: LobbyRules.ShouldAllowMonkeyFarmer is false")
    I(robo_farm, "RoboFarmer: needs a BananaFarm in the loadout")
#undef I
}

int pending_action_name(int kind) {
    switch (kind) {
        case PA_PLACE: return KA::PlaceTower;
        case PA_UPGRADE: return KA::UpgradeTower;
        case PA_SELL: return KA::SellTower;
        case PA_TARGETING: return KA::SetTargeting;
        case PA_AIM: return KA::SetAimPoint;
        case PA_ABILITY: return KA::UseAbility;
        case PA_COMMAND: return KA::TowerCommand;
        case PA_COLLECT: return KA::CollectAt;
        case PA_WITHDRAW: return KA::WithdrawBank;
        case PA_HOVER: return KA::HoverCollect;
        case PA_CURSOR: return intern("SetCursor");
        case PA_COLLECT_IDS: return intern("CollectIds");
    }
    return K::unknown;
}

static inline bool contains_l(const std::vector<i64>& v, i64 x) { return std::find(v.begin(), v.end(), x) != v.end(); }

// ------------------------------------------------------------------------------------------------------------
// static data (bloonsim/fast/static.py: build_pack()["actions"], compile_spec()["life"], ensure_map add_mask)
// ------------------------------------------------------------------------------------------------------------

static bool doubles_from(PyObject* o, std::vector<double>* out) {
    Seq s(o);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) {
        double v;
        if (!as_f64(s[i], &v)) return false;
        out->push_back(v);
    }
    return true;
}

bool actions_data_from_pack(PyObject* pack, Data* D) {
    PyObject* ap = getk(pack, "actions");
    if (!ap) return false;
    ActData& A = D->act;
    PyObject* rules = getk(ap, "rules");
    if (!rules) return false;
    ActRules& R = A.rules;
    bool ok = dk_f64(rules, "price_modifier", &R.price_modifier) &&
              dk_f64(rules, "round_price_modifier", &R.round_price_modifier) &&
              dk_f64(rules, "sell_price_modifier", &R.sell_price_modifier) &&
              dk_f64(rules, "round_sell_price_modifier", &R.round_sell_price_modifier) &&
              dk_bool(rules, "compound_round_price", &R.compound_round_price) &&
              dk_bool(rules, "can_upgrade_towers", &R.can_upgrade_towers) &&
              dk_bool(rules, "can_sell_any_towers", &R.can_sell_any_towers) &&
              dk_bool(rules, "should_allow_monkey_farmer", &R.should_allow_monkey_farmer) &&
              dk_i64(rules, "max_upgrade_path1", &R.max_upgrade_path1) &&
              dk_i64(rules, "max_upgrade_path2", &R.max_upgrade_path2);
    if (!ok) return false;
    PyObject* tw = getk(ap, "towers");
    if (!tw) return false;
    Seq ts(tw);
    if (!ts.ok()) return false;
    for (Py_ssize_t i = 0; i < ts.size(); i++) {
        Seq t(ts[i]);
        if (!t.ok() || t.size() != 6) { PyErr_SetString(PyExc_ValueError, "action tower tuple"); return false; }
        TowerDefA td;
        td.name = intern(t[0]);
        if (!as_f64(t[1], &td.base_cost) || !doubles_from(t[2], &td.prices[0]) || !doubles_from(t[3], &td.prices[1]))
            return false;
        Seq cb(t[4]);
        if (!cb.ok()) return false;
        for (Py_ssize_t j = 0; j < cb.size(); j++) {
            Seq ab(cb[j]);
            i64 a, b;
            if (!ab.ok() || ab.size() != 2 || !as_i64(ab[0], &a) || !as_i64(ab[1], &b)) return false;
            td.combos.emplace_back(a, b);
        }
        Seq fp(t[5]);
        if (!fp.ok() || fp.size() != 9) { PyErr_SetString(PyExc_ValueError, "footprint tuple"); return false; }
        ok = as_bool(fp[0], &td.in_water) && as_bool(fp[1], &td.on_land) && as_bool(fp[2], &td.on_path) &&
             as_bool(fp[3], &td.anywhere) && as_bool(fp[4], &td.can_be_overlapped) && as_bool(fp[5], &td.use_radius) &&
             as_f64(fp[6], &td.radius) && as_f64(fp[7], &td.w) && as_f64(fp[8], &td.h);
        if (!ok) return false;
        A.tower_index[td.name] = (int)A.towers.size();
        A.towers.push_back(std::move(td));
    }
    PyObject* tm = getk(ap, "target_modes");
    if (!tm) return false;
    Seq ms(tm);
    if (!ms.ok()) return false;
    for (Py_ssize_t i = 0; i < ms.size(); i++) A.target_modes.push_back(intern(ms[i]));
    return true;
}

bool life_from(PyObject* d, TowerSpec* ts) {
    PyObject* L = getk(d, "life");
    if (!L) return false;
    TowerLife& life = ts->life;
    PyObject* reason = getk(L, "reason");
    PyObject* targ = getk(L, "targeting");
    PyObject* tfm = getk(L, "tf_mode");
    PyObject* ps = getk(L, "placement_seq");
    PyObject* sw = getk(L, "swapped_last");
    PyObject* act = getk(L, "active_slots");
    PyObject* am = getk(L, "new_ammo");
    if (!reason || !targ || !tfm || !ps || !sw || !act || !am) return false;
    life.reason = intern(reason);
    life.native = str_of(life.reason).empty();
    life.targeting = intern(targ);
    life.has_tf_mode = tfm != Py_None;
    if (life.has_tf_mode) life.tf_mode = intern(tfm);
    bool ok = dk_strs(L, "avail", &life.avail) && dk_strs(L, "allowed", &life.allowed) && ints_from(ps, &life.placement_seq) &&
              dk_bool(L, "rotates", &life.rotates) && dk_bool(L, "has_aura", &life.has_aura) &&
              ints_from(sw, &life.swapped_last) && dk_bool(L, "sets_target_mode", &life.sets_target_mode) &&
              dk_f64(L, "placement_radius", &life.placement_radius);
    if (!ok) return false;
    Seq a(act);
    if (!a.ok()) return false;
    for (Py_ssize_t i = 0; i < a.size(); i++) {
        bool b;
        if (!as_bool(a[i], &b)) return false;
        life.active_slots.push_back(b ? 1 : 0);
    }
    Seq m(am);
    if (!m.ok()) return false;
    for (Py_ssize_t i = 0; i < m.size(); i++) {
        if (m[i] == Py_None) { life.new_ammo.emplace_back(false, 0); continue; }
        i64 v;
        if (!as_i64(m[i], &v)) return false;
        life.new_ammo.emplace_back(true, v);
    }
    return true;
}

// add_mask(map_name, side_name, width, height, px bytes[, route segment float64 bytes, route eps (< 0: off)])
bool data_add_mask(Data* D, PyObject* args) {
    PyObject *mname, *sname, *buf, *segs = nullptr;
    long long w, h;
    double eps = -1.0;
    if (!PyArg_ParseTuple(args, "UULLO|Od", &mname, &sname, &w, &h, &buf, &segs, &eps)) return false;
    MaskData m;
    m.map_name = intern(mname);
    m.side_name = intern(sname);
    m.width = w;
    m.height = h;
    Py_buffer b;
    if (PyObject_GetBuffer(buf, &b, PyBUF_C_CONTIGUOUS) < 0) return false;
    bool ok = b.len == (Py_ssize_t)(w * h);
    if (ok) {
        m.px.resize((size_t)b.len);
        if (b.len) std::memcpy(m.px.data(), b.buf, (size_t)b.len);
    }
    PyBuffer_Release(&b);
    if (!ok) { PyErr_SetString(PyExc_ValueError, "mask size"); return false; }
    if (segs && segs != Py_None) {  // float64 (ax, ay, bx, by) per segment
        Py_buffer sb;
        if (PyObject_GetBuffer(segs, &sb, PyBUF_C_CONTIGUOUS) < 0) return false;
        bool sok = sb.len % (Py_ssize_t)(4 * sizeof(double)) == 0;
        if (sok) {
            m.route_segs.resize((size_t)sb.len / sizeof(double));
            if (sb.len) std::memcpy(m.route_segs.data(), sb.buf, (size_t)sb.len);
        }
        PyBuffer_Release(&sb);
        if (!sok) { PyErr_SetString(PyExc_ValueError, "route segments"); return false; }
    }
    m.route_eps = eps;
    for (auto& e : D->act.masks)
        if (e.map_name == m.map_name && e.side_name == m.side_name) { e = std::move(m); return true; }
    D->act.masks.push_back(std::move(m));
    return true;
}

// bridge.pending_pack()[9]: the tower action's arguments (None for SendBloons / ActivatePower)
bool pending_extra_from(PyObject* e, PendingAction* a) {
    if (e == Py_None) return true;
    Seq t(e);
    if (!t.ok()) { PyErr_SetString(PyExc_ValueError, "pending extra"); return false; }
    auto need = [&](Py_ssize_t n) {
        if (t.size() == n) return true;
        PyErr_SetString(PyExc_ValueError, "pending extra size");
        return false;
    };
    switch (a->kind) {
        case 1:  // [send-split] SendBloons: (transit_ticks,)
        case 2:  // [send-split] ActivatePower: (transit_ticks,)
            return need(1) && as_i64(t[0], &a->transit);
        case PA_PLACE: {
            if (!need(4)) return false;
            a->str_arg = intern(t[0]);
            i64 spec;
            if (!as_f64(t[1], &a->x) || !as_f64(t[2], &a->y) || !as_i64(t[3], &spec)) return false;
            a->spec = (int)spec;
            return true;
        }
        case PA_UPGRADE:
            return need(3) && as_i64(t[0], &a->tower_id) && as_i64(t[1], &a->path) && as_bool(t[2], &a->has_rng);
        case PA_SELL:
        case PA_WITHDRAW:
            return need(1) && as_i64(t[0], &a->tower_id);
        case PA_TARGETING:
            if (!need(2) || !as_i64(t[0], &a->tower_id)) return false;
            a->str_arg = intern(t[1]);
            return true;
        case PA_COMMAND: {
            // (tower_id, command[, int arg]): [hand] switch_hand carries the new hand (kept in ids)
            if (t.size() != 2 && t.size() != 3) return need(2);
            if (!as_i64(t[0], &a->tower_id)) return false;
            a->str_arg = intern(t[1]);
            a->ids.clear();
            if (t.size() == 3) {
                i64 v;
                if (!as_i64(t[2], &v)) return false;
                a->ids.push_back(v);
            }
            return true;
        }
        case PA_AIM:
            return need(3) && as_i64(t[0], &a->tower_id) && as_f64(t[1], &a->x) && as_f64(t[2], &a->y);
        case PA_ABILITY:
            return need(3) && as_i64(t[0], &a->tower_id) && opt_i64(t[1], &a->has_slot, &a->slot) &&
                   opt_i64(t[2], &a->has_target_tower, &a->target_tower);
        case PA_HOVER:  // (x, y, claim)
            return need(3) && as_f64(t[0], &a->x) && as_f64(t[1], &a->y) && as_bool(t[2], &a->claim);
        case PA_COLLECT:
        case PA_CURSOR:
            return need(2) && as_f64(t[0], &a->x) && as_f64(t[1], &a->y);
        case PA_COLLECT_IDS: {  // [collects] (ids,)
            if (!need(1)) return false;
            Seq ids(t[0]);
            if (!ids.ok()) return false;
            a->ids.clear();
            for (Py_ssize_t i = 0; i < ids.size(); i++) {
                i64 v;
                if (!as_i64(ids[i], &v)) return false;
                a->ids.push_back(v);
            }
            return true;
        }
    }
    return true;
}

// static.ensure_spec through the Data's compiler callback (static._spec_compiler): the spec index of tower
// (type, seq), -1 when it does not compile
int spec_for(const Data& d, int type_name, const std::vector<i64>& seq) {
    std::string key = "tower|" + str_of(type_name) + "|";  // static.spec_key
    for (size_t i = 0; i < seq.size(); i++) {
        if (i) key += ",";
        key += std::to_string(seq[i]);
    }
    auto it = d.spec_index.find(key);
    if (it != d.spec_index.end()) return it->second;
    if (!d.act.spec_compiler) return -1;
    PyObject* tup = PyTuple_New((Py_ssize_t)seq.size());
    for (size_t i = 0; i < seq.size(); i++) PyTuple_SET_ITEM(tup, (Py_ssize_t)i, PyLong_FromLongLong(seq[i]));
    PyObject* r = PyObject_CallFunction(d.act.spec_compiler, "ON", pystr(type_name), tup);
    if (!r) {
        PyErr_WriteUnraisable(d.act.spec_compiler);
        return -1;
    }
    long v = PyLong_AsLong(r);
    Py_DECREF(r);
    if (v == -1 && PyErr_Occurred()) {
        PyErr_WriteUnraisable(d.act.spec_compiler);
        return -1;
    }
    if (v < 0 || v >= (long)d.specs.size()) return -1;
    return (int)v;
}

// ------------------------------------------------------------------------------------------------------------
// prices (match.match.tower_price, engine.towers.sell_value)
// ------------------------------------------------------------------------------------------------------------

// match.match._roundf (MATHS::roundf: halves away from zero) on a double
static inline double roundf_py(double v) { return v >= 0.0 ? std::floor(v + 0.5) : -std::floor(-v + 0.5); }

// powers_sabotage._moving_power_tasks: alive timed power TowerModifier tasks with ModifyMovingTowers (Team Tower
// Stun, Price Gouge), task order then the pending ones
static std::vector<ModTask*> moving_power_tasks(Side& side) {
    std::vector<ModTask*> out;
    auto one = [&](Task& t) {
        if (t.kind == TK_TOWER_MODIFIER && t.alive && t.m->modify_moving && !t.m->has_src && !t.m->is_aura)
            out.push_back(&*t.m);
    };
    for (auto& t : side.tasks) one(t);
    for (auto& t : side.pending_tasks) one(t);
    return out;
}

// powers_sabotage.placing_cost_pairs: the Cost pairs the tower being placed at (x, y) holds from moving power
// modifiers (stack per level, ReplacesPriorityLevel / not Stackable clear the level), (level, task order)
static std::vector<const ModPair*> placing_cost_pairs(Side& side, double x, double y, int type_name) {
    std::vector<const ModPair*> out;
    std::vector<ModTask*> tasks = moving_power_tasks(side);
    if (tasks.empty()) return out;
    Tower probe;
    probe.x = f32(x);
    probe.y = f32(y);
    probe.type_name = type_name;
    struct E {
        i64 level, n;
        const ModPair* pair;
    };
    std::vector<E> stack;
    for (size_t n = 0; n < tasks.size(); n++) {
        ModTask& t = *tasks[n];
        if (!in_range_inclusive(t, probe)) continue;
        if (t.replaces_level || !t.stackable) {
            i64 lv = t.level;
            stack.erase(std::remove_if(stack.begin(), stack.end(), [lv](const E& e) { return e.level == lv; }),
                        stack.end());
        }
        stack.push_back(E{t.level, (i64)n, t.values ? t.values->get(k_Cost) : nullptr});
    }
    std::stable_sort(stack.begin(), stack.end(), [](const E& a, const E& b) {
        return a.level != b.level ? a.level < b.level : a.n < b.n;
    });
    for (auto& e : stack)
        if (e.pair) out.push_back(e.pair);
    return out;
}

// match.match.tower_price: the buying tower's own stack. Placement (`tower` null): the auras at the point for the type
// (modifiers.combine_auras, no excluded source) then Price Gouge's moving Cost pairs; upgrade: the tower's modifiers.
static double tower_price(Ctx& c, int player, double base, const Tower* tower, double x = 0.0, double y = 0.0,
                          int type_name = -1) {
    const ActRules& R = c.d.act.rules;
    double p = f32(f32(base) * f32(R.price_modifier));
    if (tower) p = f32(roundf_py(p));
    double rpm = f32(R.round_price_modifier);
    if (rpm != 0.0) {
        i64 n = std::max<i64>(c.s.sides[player].round.round, 1) - 1;
        if (R.compound_round_price) {
            for (i64 i = 0; i < n; i++) p = f32(p + f32(p * rpm));
        } else {
            p = f32(p + f32(f32((double)n) * f32(rpm * p)));
        }
    }
    std::vector<const ModPair*> pairs;
    std::vector<ModPair> aura;
    Side& side = c.s.sides[player];
    if (tower) {
        for (auto& m : tower->mods) pairs.push_back(m->values ? m->values->get(k_Cost) : nullptr);
    } else {
        aura = combine_auras(side, x, y, type_name, -1);
        const ModPair* ap = nullptr;
        for (auto& q : aura)
            if (q.stat == k_Cost) ap = &q;
        pairs.push_back(ap);
        for (const ModPair* q : placing_cost_pairs(side, x, y, type_name)) pairs.push_back(q);
    }
    for (const ModPair* q : pairs) {
        if (!q || q->flag) continue;  // modifiers.is_flag_pair
        p = f32(f32(p * f32(q->fa)) + f32(q->fb));
    }
    return (double)py_int(f32(roundf_py(f32(p / f32(5.0))) * f32(5.0)));
}

// ------------------------------------------------------------------------------------------------------------
// placement legality (engine.placement.can_place, data.mask)
// ------------------------------------------------------------------------------------------------------------

static const int MASK_BLOCK = 1, MASK_PATH = 2, MASK_WATER = 4;

static bool segment_circle(double p0x, double p0y, double p1x, double p1y, double cx, double cy, double r);

// [redeploy] data.mask modifier tests (shape: circle (x, y, r) or rect (x0, x1, y0, y1))
struct MShape {
    bool circle;
    double x, y, r, x0, x1, y0, y1;
};
static inline bool in_rect(double px, double py, double x0, double x1, double y0, double y1) {  // data.mask._in_rect
    return px > x0 && x1 > px && py > y0 && y1 > py;
}
static bool edges_cross(double x0, double x1, double y0, double y1, double cx, double cy, double r) {  // _edges_cross
    return segment_circle(x0, y0, x1, y0, cx, cy, r) || segment_circle(x0, y0, x0, y1, cx, cy, r) ||
           segment_circle(x1, y0, x1, y1, cx, cy, r) || segment_circle(x0, y1, x1, y1, cx, cy, r);
}
static inline double sqf(double v) { return f32(v * v); }
static bool mod_hit(const MaskMod& m, const MShape& s) {  // data.mask.mod_hit
    if (m.circle) {
        if (s.circle) return sqf(f32(s.r + m.a)) >= f32(sqf(f32(s.x - m.cx)) + sqf(f32(s.y - m.cy)));
        return in_rect(m.cx, m.cy, s.x0, s.x1, s.y0, s.y1) || edges_cross(s.x0, s.x1, s.y0, s.y1, m.cx, m.cy, m.a);
    }
    if (s.circle) {
        double x0 = f32(m.cx - f32(m.a * 0.5)), y0 = f32(m.cy - f32(0.5 * m.b));
        double x1 = f32(x0 + m.a), y1 = f32(y0 + m.b);
        return in_rect(s.x, s.y, x0, x1, y0, y1) || edges_cross(x0, x1, y0, y1, s.x, s.y, s.r);
    }
    if (std::fabs(f32(f32(f32(s.x0 + s.x1) * 0.5) - m.cx)) > f32(f32(f32(s.x1 - s.x0) * 0.5) + f32(m.a * 0.5)))
        return false;
    return std::fabs(f32(f32(f32(s.y0 + s.y1) * 0.5) - m.cy)) <= f32(f32(m.b * 0.5) + f32(f32(s.y1 - s.y0) * 0.5));
}
static bool mod_contain(const MaskMod& m, const MShape& s) {  // data.mask.mod_contain
    if (m.circle) {
        if (s.circle) return s.r <= m.a && sqf(f32(m.a - s.r)) >= f32(sqf(f32(s.x - m.cx)) + sqf(f32(s.y - m.cy)));
        double r2 = sqf(m.a);
        double ax = sqf(f32(s.x0 - m.cx)), bx = sqf(f32(s.x1 - m.cx)), ay = sqf(f32(s.y0 - m.cy)),
               by = sqf(f32(s.y1 - m.cy));
        return !(r2 < f32(ax + ay) || r2 < f32(ax + by) || r2 < f32(ay + bx) || r2 < f32(bx + by));
    }
    double hw = f32(m.a * 0.5), hh = f32(0.5 * m.b);
    if (s.circle) {
        if (!(s.r <= hw && s.r <= hh)) return false;
        return std::fabs(f32(s.x - m.cx)) <= f32(hw - s.r) && std::fabs(f32(s.y - m.cy)) <= f32(hh - s.r);
    }
    double rw = f32(f32(s.x1 - s.x0) * 0.5), rh = f32(f32(s.y1 - s.y0) * 0.5);
    if (hw < rw || hh < rh) return false;
    return std::fabs(f32(f32(f32(s.x0 + s.x1) * 0.5) - m.cx)) <= f32(hw - rw) &&
           std::fabs(f32(f32(f32(s.y0 + s.y1) * 0.5) - m.cy)) <= f32(hh - rh);
}
// data.mask._mods_decide: 1 true, 0 false, -1 the pixels decide
static int mods_decide(const std::vector<MaskMod>& mods, int bits, const MShape& s, bool hit) {
    for (auto& m : mods) {
        if ((m.flags & bits) && (hit ? mod_hit(m, s) : mod_contain(m, s))) return 1;
        if (hit ? mod_contain(m, s) : mod_hit(m, s)) return 0;
    }
    return -1;
}

// data.mask.mask_allows (+ the region helpers _circle_region / _rect_region, _hit / _contain); bounds = the side rect;
// mods = the side's map mask modifiers
static bool mask_allows(const MaskData& m, const TowerDefA& fp, double x, double y,
                        const std::vector<MaskMod>& mods) {
    if (fp.use_radius && fp.anywhere) return true;
    bool region = false;  // None when the bounding box leaves the mask
    std::vector<int> vals;
    bool oob;
    MShape sh{fp.use_radius, f32(x), f32(y), f32(fp.radius), 0.0, 0.0, 0.0, 0.0};
    if (!fp.use_radius) {  // data.mask.placement_aabb
        double w = f32(fp.w), h = f32(fp.h);
        sh.x0 = f32(x + f32(w * -0.5));
        sh.y0 = f32(y + f32(h * -0.5));
        sh.x1 = f32(sh.x0 + w);
        sh.y1 = f32(sh.y0 + h);
    }
    if (fp.use_radius) {
        double r = fp.radius;
        // CMapMask::HitTest / ContainTest (CVec2, r) @0x10022ab68 / @0x10022a722: all float32 (data.mask._circle_region)
        double fx = f32(x), fy = f32(y), fr = f32(r);
        double tx = (double)py_int(fx), ty = (double)py_int(fy);
        i64 x0 = py_int(f32(tx - fr)), y0 = py_int(f32(ty - fr));
        if (x0 >= 0 && y0 >= 0) {
            i64 x1 = py_int(f32(fr + tx)), y1 = py_int(f32(fr + ty));
            if (x1 < m.width && y1 < m.height) {
                region = true;
                double rr = f32(fr * fr);
                for (i64 yy = y0; yy <= y1; yy++)
                    for (i64 xx = x0; xx <= x1; xx++) {
                        double dx = f32((double)xx - fx), dy = f32((double)yy - fy);
                        if (f32(f32(dx * dx) + f32(dy * dy)) <= rr) vals.push_back(m.at(xx, yy));
                    }
            }
        }
        oob = (x + r >= SIDE_W) || (y + r >= SIDE_H) || (y - r < 0.0) || (x - r < 0.0);
    } else {
        double left = x - fp.w / 2, right = x + fp.w / 2, top = y - fp.h / 2, bottom = y + fp.h / 2;
        i64 x0 = py_int(left), y0 = py_int(top);
        if (x0 >= 0 && y0 >= 0) {
            i64 x1 = py_int(right), y1 = py_int(bottom);
            if (x1 < m.width && y1 < m.height) {
                region = true;
                for (i64 yy = y0; yy <= y1; yy++)
                    for (i64 xx = x0; xx <= x1; xx++) vals.push_back(m.at(xx, yy));
            }
        }
        oob = (left < 0.0) || (top < 0.0) || (right >= SIDE_W) || (bottom >= SIDE_H);
    }
    auto hit = [&](int bits) {
        if (!region) return false;
        int d = mods.empty() ? -1 : mods_decide(mods, bits, sh, true);
        if (d >= 0) return d == 1;
        for (int v : vals)
            if (v & bits) return true;
        return false;
    };
    auto contain = [&](int bits) {
        if (!region) return false;
        int d = mods.empty() ? -1 : mods_decide(mods, bits, sh, false);
        if (d >= 0) return d == 1;
        for (int v : vals)
            if (!(v & bits)) return false;
        return true;
    };
    if (fp.on_path) return hit(MASK_PATH);
    if (fp.on_land && fp.in_water) return !hit(MASK_BLOCK);
    if (oob) return false;
    if (fp.in_water) return contain(MASK_WATER) && !hit(MASK_BLOCK);
    if (fp.on_land) return !hit(MASK_WATER) && !hit(MASK_BLOCK);
    return false;
}

// engine.placement._out_of_bounds
static bool out_of_bounds(const TowerDefA& fp, double x, double y) {
    if (fp.use_radius) {
        double r = fp.radius;
        return (x + r >= SIDE_W) || (y + r >= SIDE_H) || (y - r < 0.0) || (x - r < 0.0);
    }
    double left = x - fp.w / 2, right = x + fp.w / 2, top = y - fp.h / 2, bottom = y + fp.h / 2;
    return (left < 0.0) || (top < 0.0) || (right >= SIDE_W) || (bottom >= SIDE_H);
}

// data.mask._sqrtf: f32(v ** 0.5) (CPython float pow), NaN below 0
static inline double sqrtf_py(double v) {
    return v >= 0.0 ? f32(std::pow(v, 0.5)) : std::numeric_limits<double>::quiet_NaN();
}

struct PBox {  // data.mask placement AABB (left, right, top, bottom)
    double left, right, top, bottom;
};

// data.mask.placement_aabb
static PBox placement_aabb(const TowerDefA& fp, double x, double y) {
    double w = f32(fp.w), h = f32(fp.h);
    double left = f32(x + f32(w * -0.5));
    double top = f32(y + f32(h * -0.5));
    return PBox{left, f32(left + w), top, f32(top + h)};
}

// data.mask.segment_circle_intersects (LineCircleIntersection as a segment, float32)
static bool segment_circle(double p0x, double p0y, double p1x, double p1y, double cx, double cy, double r) {
    double dx = f32(p1x - p0x), dy = f32(p1y - p0y);
    double fx = f32(p0x - cx), fy = f32(p0y - cy);
    double a = f32(f32(dx * dx) + f32(dy * dy));
    double b = f32(f32(f32(fx * dx) + f32(fy * dy)) * 2.0);
    double c0 = f32(f32(f32(fx * fx) + f32(fy * fy)) - f32(r * r));
    double disc = f32(f32(b * b) + f32(f32(-4.0 * a) * c0));
    if (disc < 0.0) return false;
    double s = sqrtf_py(disc);
    double a2 = f32(a + a);
    auto in01 = [&](double num) {
        if (a2 == 0.0) return false;
        double t = f32(num / a2);
        return 0.0 <= t && t <= 1.0;
    };
    if (in01(f32(s - b))) return true;
    return disc > 0.0 && in01(f32(-b - s));
}

// data.mask.aabb_circle_collide (Collide(AABoundingBox2D, BoundingCircle2D), float32)
static bool aabb_circle(const PBox& bx, double cx, double cy, double r) {
    double w = f32(bx.right - bx.left), h = f32(bx.bottom - bx.top);
    double mx = f32(f32(w * 0.5) + bx.left), my = f32(f32(h * 0.5) + bx.top);
    double ddx = f32(cx - mx), ddy = f32(cy - my);
    double d = sqrtf_py(f32(f32(ddx * ddx) + f32(ddy * ddy)));
    double mxwh = w >= h ? w : h;  // Python max(w, h) (equal values: the same number)
    double mnwh = w <= h ? w : h;
    if (d > f32(f32(mxwh * 0.5) + r)) return false;
    if (f32(f32(mnwh * 0.5) + r) > d) return true;
    double l = bx.left, rt = bx.right, t = bx.top, bt = bx.bottom;
    return segment_circle(l, t, rt, t, cx, cy, r) || segment_circle(l, t, l, bt, cx, cy, r) ||
           segment_circle(rt, t, rt, bt, cx, cy, r) || segment_circle(l, bt, rt, bt, cx, cy, r);
}

// data.mask.footprints_overlap (world positions: side-local + field origin)
static bool footprints_overlap(const TowerDefA& fn, double xn, double yn, const TowerDefA& fo, double xo, double yo,
                               double ox, double oy) {
    if (fo.can_be_overlapped) return false;
    double nx = f32(f32(xn) + ox), ny = f32(f32(yn) + oy);
    double px = f32(f32(xo) + ox), py = f32(f32(yo) + oy);
    if (fn.use_radius && fo.use_radius) {
        double dx = f32(px - nx), dy = f32(py - ny);
        return f32(f32(fn.radius) + f32(fo.radius)) > sqrtf_py(f32(f32(dx * dx) + f32(dy * dy)));
    }
    if (fn.use_radius) return aabb_circle(placement_aabb(fo, px, py), nx, ny, f32(fn.radius));
    if (fo.use_radius) return aabb_circle(placement_aabb(fn, nx, ny), px, py, f32(fo.radius));
    PBox a = placement_aabb(fn, nx, ny), b = placement_aabb(fo, px, py);
    return a.right > b.left && b.right > a.left && a.bottom > b.top && b.bottom > a.top;
}

// engine.placement.near_route (the same float64 operations in the same order; route_eps < 0: false)
static bool near_route(const MaskData& m, double x, double y) {
    if (m.route_eps < 0.0) return false;
    double e2 = m.route_eps * m.route_eps;
    for (size_t i = 0; i + 3 < m.route_segs.size(); i += 4) {
        double ax = m.route_segs[i], ay = m.route_segs[i + 1], bx = m.route_segs[i + 2], by = m.route_segs[i + 3];
        double dx = bx - ax;
        double dy = by - ay;
        double ll = dx * dx + dy * dy;
        double t = ll > 0.0 ? ((x - ax) * dx + (y - ay) * dy) / ll : 0.0;
        if (t < 0.0) t = 0.0;
        else if (t > 1.0) t = 1.0;
        double ex = x - (ax + t * dx);
        double ey = y - (ay + t * dy);
        if (ex * ex + ey * ey <= e2) return true;
    }
    return false;
}

static int overlap_block(Ctx& c, Side& side, const TowerDefA& fp, double x, double y, bool* has_block, i64* block,
                         i64 skip = -1);

// engine.placement.can_place -> reason (-1 = ok) and the blocking tower; skip = a tower left out of the overlap test
static int can_place(Ctx& c, Side& side, const TowerDefA& fp, double x, double y, bool* has_block, i64* block,
                     i64 skip = -1) {
    *has_block = false;
    const MaskData* m = c.d.act.mask(side.map_name, side.map_side);
    if (!mask_allows(*m, fp, x, y, side.mask_mods)) {
        bool bounds_tested = !fp.on_path && !(fp.on_land && fp.in_water) && !(fp.use_radius && fp.anywhere);
        if (bounds_tested && out_of_bounds(fp, x, y)) return KA::bounds;
        return KA::mask;
    }
    return overlap_block(c, side, fp, x, y, has_block, block, skip);
}

// [redeploy] engine.placement.can_place(...).ok of a standing tower at (x, y), itself left out (fs_aircraft.cpp)
bool air_can_place(Ctx& c, Side& side, const Tower& t, double x, double y) {
    const TowerDefA* td = c.d.act.tower(t.type_name);
    bool has_block = false;
    i64 block = 0;
    return td && can_place(c, side, *td, x, y, &has_block, &block, t.id) < 0;
}
// [redeploy] engine.placement.footprint_of(type): (use_radius, radius, w, h)
bool air_footprint(Ctx& c, const Tower& t, bool* use_radius, double* r, double* w, double* h) {
    const TowerDefA* td = c.d.act.tower(t.type_name);
    if (!td) return false;
    *use_radius = td->use_radius;
    *r = td->radius;
    *w = td->w;
    *h = td->h;
    return true;
}

// engine.placement.overlap_check -> reason (-1 = ok) and the blocking tower
static int overlap_block(Ctx& c, Side& side, const TowerDefA& fp, double x, double y, bool* has_block, i64* block,
                         i64 skip) {
    *has_block = false;
    float fox, foy;
    field_origin(side, &fox, &foy);
    for (auto& t : side.towers) {
        if ((t.kind != K2::k_tower && t.kind != K2::k_subtower) || t.owner != side.index || t.id == skip) continue;
        // [sold-overlap] a tower sold earlier in this tick (removed in the TOWERS phase) blocks no placement
        const Val* sold = dget(t.flags, K2::sold);
        if (sold && sold->truthy()) continue;
        const TowerDefA* old = c.d.act.tower(t.type_name);
        if (!old) continue;  // unreachable: every GameData tower type is in the table
        if (footprints_overlap(fp, x, y, *old, t.x, t.y, (double)fox, (double)foy)) {
            *has_block = true;
            *block = t.id;
            return KA::overlap;
        }
    }
    return -1;
}

// ------------------------------------------------------------------------------------------------------------
// tower lifecycle (engine.towers)
// ------------------------------------------------------------------------------------------------------------

// engine.towers.set_manual_target (CBaseTower::SetManualTargetPosition): the aim point and the tower angles
static void set_manual_target(Tower& t, double x, double y) {
    t.has_aim = true;
    t.aim_x = f32(x);
    t.aim_y = f32(y);
    double dx = f32(t.aim_x - t.x), dy = f32(t.aim_y - t.y);
    dset(t.flags, K2::rot_game, Val::fl(angle_from_dir(dx, dy)));
    dset(t.flags, K2::rotation_deg, Val::fl(f32(py_mod(heading_to(0.0, 0.0, dx, dy) * RAD_TO_DEG, 360.0))));
}

// engine.towers._sync_rotates_to_target
static void sync_rotates(Tower& t, bool rotates) {
    if (!rotates) {
        dset(t.flags, K2::can_rotate, Val::bo(false));
    } else {
        const Val* v = dget(t.flags, K2::can_rotate);
        if (v && v->t == Val::BOOL && !v->b) dpop(t.flags, K2::can_rotate);
    }
}

// engine.towers._new_weapon
static void new_weapon(WeaponSt& ws, i64 slot, const WeaponSpec& w, const TowerLife& life) {
    ws = WeaponSt();
    ws.present = true;
    ws.slot = slot;
    ws.enabled = life.slot_active(slot);
    if (w.starts_on_cooldown) ws.phase = WP_COOLDOWN;
    if (slot < (i64)life.new_ammo.size() && life.new_ammo[(size_t)slot].first) {
        ws.has_ammo = true;
        ws.ammo = life.new_ammo[(size_t)slot].second;
    }
}

// engine.towers._fire_placement_sequence / _fire_slots (CBaseTower::FirePlacementSequence): each listed slot fires
// once with no target and no state change, skipped when the tower's mode is in its DisabledOnTargetModes
void fire_placement_sequence(Ctx& c, Side& side, Tower& t0, const TowerSpec& ts, const std::vector<i64>& seq) {
    i64 tid = t0.id;
    for (i64 slot : seq) {
        Tower* t = side.tower(tid);
        if (!t) return;
        if (slot < 0 || slot >= (i64)t->weapons.size() || !t->weapons[(size_t)slot].present) continue;
        const WeaponSpec* w = ts.weapon(slot);
        if (!w) continue;
        if (contains(w->disabled_on_modes, t->targeting)) continue;
        WeaponSt& ws = t->weapons[(size_t)slot];
        ws.has_target = false;
        ws.target = 0;
        fire(c, side, *t, ws, *w);
    }
}

// engine.towers.draw_sort_towers (CTowerManager::DrawSortTowers): stable sort of the non-aircraft towers, a pair of
// different types puts a CanBeOverlapped one first, else ascending y; aircraft keep their positions. A stable sort
// is exact while the comparator is a strict weak order, i.e. without two CanBeOverlapped types (TowerLife refuses
// CanBeOverlapped types).
static void draw_sort_towers(Ctx& c, Side& side) {
    auto cbo = [&](const Tower& t) {
        const TowerDefA* td = c.d.act.tower(t.type_name);
        return td && td->can_be_overlapped;
    };
    auto& T = side.towers;
    std::vector<size_t> idx;
    for (size_t i = 0; i < T.size(); i++)
        if (T[i].kind != K2::k_aircraft) idx.push_back(i);
    std::vector<size_t> sorted = idx;
    std::stable_sort(sorted.begin(), sorted.end(), [&](size_t ia, size_t ib) {
        const Tower& a = T[ia];
        const Tower& b = T[ib];
        if (a.type_name != b.type_name) {
            if (cbo(a)) return true;
            if (cbo(b)) return false;
        }
        return b.y > a.y;
    });
    if (sorted == idx) return;
    std::deque<Tower> out;
    size_t k = 0;
    for (size_t i = 0; i < T.size(); i++) {
        if (T[i].kind == K2::k_aircraft) out.push_back(std::move(T[i]));
        else out.push_back(std::move(T[sorted[k++]]));
    }
    T.swap(out);
}

// engine.towers.create_tower for a placed top-level tower (TowerLife.native: no lifetime, aircraft, aura or
// round-start weapon); returns the new id
static i64 create_tower(Ctx& c, Side& side, int player, const TowerDefA& td, int spec, double x, double y,
                        double price) {
    State& s = c.s;
    Tower t;
    t.id = s.new_id();
    t.type_name = td.name;
    t.x = f32(x);
    t.y = f32(y);
    t.owner = player;
    t.placed_tick = c.tick;
    t.total_spent = price;
    t.kind = K2::k_tower;
    // UnknownsConfig.new_tower_seed "stream": the next MINSTD seed of side{i}.clock_seed
    t.rng_state = stream_minstd_seed(s, intern("side" + std::to_string(side.index) + ".clock_seed"));
    t.spec = spec;
    const TowerSpec& ts = *c.d.specs[(size_t)spec];
    const TowerLife& L = ts.life;
    t.targeting = L.targeting;
    // [tv2-mortar] _default_manual_target
    if (t.targeting == K2::ManualActive) set_manual_target(t, f32(t.x), f32(f32(t.y) + f32(-1.0)));
    else if (t.targeting == K2::ManualPassive) set_manual_target(t, f32(f32(t.x) + f32(1.0)), f32(f32(t.y) + f32(0.0)));
    t.weapons.resize(ts.weapons.size());
    for (size_t slot = 0; slot < ts.weapons.size(); slot++) {
        const WeaponSpec* w = ts.weapon((i64)slot);
        if (!w) { t.weapons[slot].present = false; continue; }
        new_weapon(t.weapons[slot], (i64)slot, *w, L);
        c.fresh_weapons.emplace_back(t.id, (i64)slot);
    }
    dset(t.flags, K2::has_aura, Val::bo(L.has_aura));
    sync_rotates(t, L.rotates);
    i64 id = t.id;
    side.towers.push_back(std::move(t));
    on_tower_spawned(c, side, id);  // CTowerManager::Add: CTowerSpawnedEvent (modifiers.on_tower_spawned)
    // [RE-ECO] AllowFiringOnlyOnRoundStart weapons placed while the round is active start as at a round start
    // (CWeapon::HandleEvent(CTowerSpawnedEvent)); between rounds they fire through the normal state machine
    // (farm_between_rounds "fire_immediately"). AircraftList: refused by TowerLife.
    Tower& tb = side.towers.back();
    for (auto& ws : tb.weapons) {
        if (!ws.present) continue;
        const WeaponSpec* w = ts.weapon(ws.slot);
        if (w && w->allow_firing_only_on_round_start && side.round.active) reset_for_round(side, ws, *w);
    }
    fire_placement_sequence(c, side, tb, ts, L.placement_seq);
    air_spawn_list_aircraft(c, side, id);  // package 6: AircraftList (subtowers.spawn_aircraft), fs_aircraft.cpp
    return id;
}

// weapons._round_half_up (MATHS::roundf on a float32 value; NaN / inf unchanged)
static double round_half_up(double v) {
    if (std::isnan(v) || std::isinf(v)) return v;
    double lo = std::floor(v);
    return f32(v - lo) < 0.5 ? lo : std::ceil(v);
}

// weapons._cvttss2si_u32: NaN, inf and |v| >= 2^63 -> 0, else the low 32 bits of the truncation
static i64 cvttss2si_u32(double v) {
    if (std::isnan(v) || std::isinf(v) || std::fabs(v) >= 9223372036854775808.0) return 0;
    return (i64)((unsigned long long)(i64)v & 0xFFFFFFFFull);
}

// weapons.rescale_shots
static i64 rescale_shots(i64 shots, i64 total_ammo, i64 max_shots) {
    double old = f32((double)(-total_ammo));
    double s = f32((double)(shots & 0xFFFFFFFFll));
    double q;
    if (old == 0.0) q = s == 0.0 ? std::numeric_limits<double>::quiet_NaN() : std::numeric_limits<double>::infinity();
    else q = f32(s / old);
    double v = f32(q * f32((double)(max_shots & 0xFFFFFFFFll)));
    return cvttss2si_u32(round_half_up(v));
}

// [fix-farm] weapons.on_tower_upgraded: while the round is active, AllowFiringOnlyOnRoundStart weapons rescale their
// shot count to the new MaxShots and re-spread the cooldown (phase and timer untouched)
static void on_tower_upgraded(Side& side, Tower& t, const TowerSpec& old, const TowerSpec& nw,
                              const std::vector<i64>& fresh) {
    if (!side.round.active) return;
    for (auto& ws : t.weapons) {
        if (!ws.present) continue;
        const WeaponSpec* w = nw.weapon(ws.slot);
        if (!w || !w->allow_firing_only_on_round_start) continue;
        const WeaponSpec* ow = contains_l(fresh, ws.slot) ? nullptr : old.weapon(ws.slot);
        i64 total;
        if (w->spread_cooldown && ow) total = -(ow->has_max_shots ? ow->max_shots : 0);
        else total = w->has_total_ammo ? w->total_ammo : -1;
        i64 mx = w->has_max_shots ? w->max_shots : 0;
        ws.shots_this_round = rescale_shots(ws.shots_this_round, total, mx);
        if (w->spread_cooldown) {  // collectables.spread_cooldown
            ws.has_cd_override = true;
            ws.cd_override = f32(f32(side.round.spawn_window) / (double)std::max<i64>(1, mx));
        }
    }
}

// engine.towers._detach_tasks: live projectiles of a replaced / removed weapon slot (trace export flag only)
static void detach_tasks(Side& side, i64 tower_id, const std::vector<i64>& slots) {
    if (slots.empty()) return;
    for (auto& k : side.tasks) {
        if (k.kind != TK_PROJECTILE) continue;  // only tasks with a private dict (projectiles) are marked
        Projectile& p = k.p;
        if (p.owner_tower != tower_id) continue;
        if (contains_l(slots, p.ref_slot)) dset(p.priv, K2::weapon_detached, Val::bo(true));
    }
}

// engine.towers.apply_upgrade (authoritative: one MINSTD step; children / on_tower_upgraded: refused by TowerLife and
// the support check), then FirePlacementSequence
static void apply_upgrade(Ctx& c, Side& side, Tower& t, i64 path, double price, int new_spec) {
    const TowerSpec& old = *c.d.specs[(size_t)t.spec];
    const TowerSpec& nw = *c.d.specs[(size_t)new_spec];
    t.upgrade_seq.push_back(path);
    t.total_spent += price;
    t.spec = new_spec;
    static const int k_lm = intern("launch_mirror");  // [hand-launch] SetSprite reloads the sprite's FirePosition
    dpop(t.flags, k_lm);
    // _sync_weapons (UnknownsConfig.weapon_on_swap "new_weapon_idle")
    std::vector<WeaponSt> out(nw.weapons.size());
    std::vector<i64> replaced, fresh;
    // [C8-1] [WS9] a slot emptied by CWeaponSlot::RemoveWeapon (Temple sacrifice, flags["removed_slots"], written by
    // fs_tasks.cpp sacrifice_enable_weapons) stays empty through the upgrade, like a slot the new spec leaves None
    static const int k_rs = intern("removed_slots");
    std::vector<i64> removed;
    if (const Val* r = dget(t.flags, k_rs))
        for (auto& v : r->l) removed.push_back(v.i);
    for (size_t slot = 0; slot < nw.weapons.size(); slot++) {
        const WeaponSpec* w = nw.weapon((i64)slot);
        bool has_cur = slot < t.weapons.size() && t.weapons[slot].present;
        if (!w || contains_l(removed, (i64)slot)) {
            out[slot].present = false;
            if (has_cur) replaced.push_back((i64)slot);
            continue;
        }
        const WeaponSpec* ow = old.weapon((i64)slot);
        if (!has_cur || !ow || contains_l(nw.life.swapped_last, (i64)slot)) {
            new_weapon(out[slot], (i64)slot, *w, nw.life);
            fresh.push_back((i64)slot);
            c.fresh_weapons.emplace_back(t.id, (i64)slot);
            if (has_cur) replaced.push_back((i64)slot);
            continue;
        }
        out[slot] = std::move(t.weapons[slot]);
        if (old.life.slot_active((i64)slot) != nw.life.slot_active((i64)slot)) out[slot].enabled = nw.life.slot_active((i64)slot);
    }
    for (size_t slot = nw.weapons.size(); slot < t.weapons.size(); slot++)
        if (t.weapons[slot].present) replaced.push_back((i64)slot);
    t.weapons = std::move(out);
    sync_rotates(t, nw.life.rotates);
    detach_tasks(side, t.id, replaced);
    const TowerLife& OL = old.life;
    const TowerLife& NL = nw.life;
    if (NL.has_tf_mode && (!OL.has_tf_mode || OL.tf_mode != NL.tf_mode)) t.targeting = NL.tf_mode;
    else if (!NL.avail.empty() && !contains(NL.avail, t.targeting)) t.targeting = NL.has_tf_mode ? NL.tf_mode : NL.avail[0];
    i64 tid = t.id;
    if (NL.sets_target_mode && NL.has_tf_mode) {
        // [tv2-sub] _fire_on_upgrade_target_mode: the previous PlacementFiringSequence with the new weapons
        t.targeting = NL.tf_mode;
        fire_placement_sequence(c, side, t, nw, OL.placement_seq);
    }
    Tower* tt = side.tower(tid);
    dset(tt->flags, K2::has_aura, Val::bo(NL.has_aura));
    tt->modifiers_dirty = true;
    tt->rng_state = minstd_next(tt->rng_state);
    air_on_parent_upgraded(c, side, *tt, nw);  // package 6: the child loop (fs_aircraft.cpp)
    end_upgrade_modifiers(c, side, tid);  // CTowerUpgradedEvent: TerminateOnUserUpgrade modifier tasks end
    tt = side.tower(tid);
    on_tower_upgraded(side, *tt, old, nw, fresh);  // [fix-farm] CTowerUpgradedEvent before FirePlacementSequence
    fire_placement_sequence(c, side, *tt, nw, NL.placement_seq);
}

// a status on the field whose source tower is `tower_id`
static bool status_refs_tower(const Side& side, i64 tower_id) {
    const Bloons& b = side.bloons;
    if (!b.statuses.any) return false;
    for (i64 i = 0; i < b.n; i++) {
        if (!b.statuses.st[i]) continue;
        for (auto& s : b.statuses.v[i])
            if (s.has_src_tower && s.source_tower == tower_id) return true;
    }
    return false;
}

// [package 3] the Temple upgrade (a Sacrifice weapon) removes its victims like a sale ("sold", process_towers ->
// remove_tower); [package 6+] their GoneTower is the shared Bloons::gone entry, so no sacrifice_unsafe precheck

// engine.towers.remove_tower for a native tower (no children / parent / reducer flag): every projectile of the tower
// keeps a GoneTower snapshot, the TerminateOnTowerRemoved ones are then terminated (terminate tasks run); then status.on_tower_removed (fs_status.cpp) with the same
// snapshot. A sale whose GoneTower a status or a status-applying projectile would read is refused by the precheck
// (the bridge does not carry such states either).
void remove_tower(Ctx& c, Side& side, i64 tower_id) {
    c.task_epoch++;  // [C4b] statuses / tasks change: the TOWERS scan memo is stale
    size_t idx = side.towers.size();
    for (size_t i = 0; i < side.towers.size(); i++)
        if (side.towers[i].id == tower_id) { idx = i; break; }
    if (idx == side.towers.size()) return;
    Tower t = std::move(side.towers[idx]);
    side.towers.erase(side.towers.begin() + (long)idx);
    if (t.kind == K2::k_aircraft) air_on_remove(side, t);  // [redeploy] CAircraft::OnRemove (aircraft.on_remove)
    // CApplyTowerModifierTask::HandleEvent(CTowerRemovedEvent) @0x100399660: an aura source's removal takes its
    // modifiers off every tower at once (engine.towers.remove_tower)
    const Val* aura = dget(t.flags, K2::has_aura);
    if (aura && aura->truthy())
        for (auto& o : side.towers) o.modifiers_dirty = true;
    on_tower_removed(c, side, tower_id);  // modifiers.on_tower_removed
    sub_on_remove(c, t);  // package 7: the BoostReducer flag (fs_subtowers.cpp)
    air_remove_children(c, side, t);  // package 6: aircraft children, parent unlink (fs_aircraft.cpp)
    // [package 6+] one GoneTower snapshot shared by the statuses and the surviving tasks (as the reference's single
    // object): a Bloons::gone index, in the projectiles' private["gone_tower"] too (fs_io.cpp converts it to / from
    // the shared Python object; fs_status.cpp do_status_task applies their statuses with it)
    int gidx = -1;
    auto gone_idx = [&]() {
        if (gidx < 0) gidx = status_make_gone_tower(side, t, c.d.specs[(size_t)t.spec]->placement_radius);
        return gidx;
    };
    if (status_refs_tower(side, tower_id)) status_on_tower_removed(c, side, tower_id, gone_idx());
    std::shared_ptr<Tower> ut;  // [package 3] one TowerState object for every pending RandomFire of the tower
    std::vector<Task*> terminated;  // deque elements: pointers stay valid while the terminate tasks add tasks
    auto visit = [&](Task& task) {
        // [tv2-farm] a pending RandomFire keeps a counted reference to its user tower (task.user_tower = t)
        if (task.kind == TK_RANDOMFIRE) {
            if (task.c->owner_tower == tower_id && task.alive) {  // [C10-6] a RandomFire owns its box
                if (!ut) ut = std::make_shared<Tower>(t);
                task.c->user_tower = ut;
            }
            return;
        }
        // collectables / hover pulls have no private dict
        if (task.kind != TK_PROJECTILE) return;
        Projectile& p = task.p;
        if (p.owner_tower != tower_id || !task.alive) return;
        dset(p.priv, K2::gone_tower, Val::in(gone_idx()));
        // CProjectile::HandleEvent(CTowerRemovedEvent) @0x100419ecc: TerminateOnTowerRemoved and the removed tower is
        // the user tower -> Terminate (vtable +0x1b0, CProjectile::Terminate @0x10041acea, runs the terminate tasks)
        if (proj_term_on_tower_removed(p)) terminated.push_back(&task);
    };
    for (auto& task : side.tasks) visit(task);
    for (auto& task : side.pending_tasks) visit(task);
    for (Task* task : terminated) proj_terminate(c, side, *task);
}

// ------------------------------------------------------------------------------------------------------------
// the actions (match.match._do_*)
// ------------------------------------------------------------------------------------------------------------

static ActionRes reject(Ctx& c, const PendingAction& a, int reason) { return make_result(c, a, false, reason); }

// match.match._find_tower -> the tower or nullptr with *reason; subtower: an Engineer sentry also qualifies
// ([sentry-target] SetTargeting only)
static Tower* find_tower(Ctx& c, int player, i64 id, int* reason, bool subtower = false) {
    Tower* t = c.s.sides[player].tower(id);
    if (!t) {
        *reason = c.s.sides[1 - player].tower(id) ? KA::R_NOT_OWNER : KA::R_NO_SUCH_TOWER;
        return nullptr;
    }
    if (t->owner != player) { *reason = KA::R_NOT_OWNER; return nullptr; }
    const Val* sold = dget(t->flags, K2::sold);
    bool kind_ok = t->kind == K2::k_tower || (subtower && t->kind == K2::k_subtower);
    if (!kind_ok || (sold && sold->truthy())) { *reason = KA::R_NO_SUCH_TOWER; return nullptr; }
    return t;
}

// match.economy.add_cash (money multiplier 1 on a native field)
static void add_cash(Ctx& c, int player, double amount, int source, int stat_key) {
    Player& p = c.s.players[player];
    double mult = pw_money_mult(c.s, player, source);  // [package 8] AddCashMult profile tasks (fs_powers.cpp)
    if (mult != 1.0) amount = amount * mult;
    p.cash += amount;
    p.stats.bump_float(stat_key, amount);
    Dict data;
    data.push_back(KV{K::amount, Val::fl(amount)});
    data.push_back(KV{K::cash, Val::fl(p.cash)});
    data.push_back(KV{K::source, Val::st(source)});
    c.emit(K::EV_CASH_CHANGED, player, -1, std::move(data));
}

// match.match.INVENTORY_TOWERS: the lobby inventory towers (placed without a loadout slot)
static inline bool inventory_tower(int name) { return name == KA::MonkeyFarmer || name == KA::RoboFarmer; }

// match.match.farmer_refusal -> the interned "<tower>: <why>" text, -1 = allowed
static int farmer_refusal(const Data& d, const Player& pl, int tower) {
    bool robo = tower == KA::RoboFarmer;
    if (!d.act.tower(tower)) return robo ? KA::robo_no_data : KA::farmer_no_data;
    if (!d.act.rules.should_allow_monkey_farmer) return robo ? KA::robo_lobby : KA::farmer_lobby;
    if (!contains(pl.loadout_towers, KA::BananaFarm)) return robo ? KA::robo_farm : KA::farmer_farm;
    return -1;
}

static ActionRes do_place(Ctx& c, const PendingAction& a) {
    int p = (int)a.player;
    const Player& pl = c.s.players[p];
    const TowerDefA* td = c.d.act.tower(a.str_arg);
    // a lobby inventory tower (the farmers): only when it is not a loadout tower (match.farmer_refusal; free, no
    // Price Gouge gate)
    bool farmer = inventory_tower(a.str_arg) && !contains(pl.loadout_towers, a.str_arg);
    if (farmer) {
        int why = farmer_refusal(c.d, pl, a.str_arg);
        if (why >= 0) {
            ActionRes res = reject(c, a, K::R_NOT_IN_LOADOUT);
            res.info.push_back(KV{KA::why, Val::st(why)});
            return res;
        }
    } else if (!contains(pl.loadout_towers, a.str_arg) || !td) {
        return reject(c, a, K::R_NOT_IN_LOADOUT);
    }
    // [limited] match._do_place: a limited tower with 0 left is refused (a native match is always cash-gated)
    i64* left = nullptr;
    for (auto& e : c.s.players[p].limited)
        if (e.first == a.str_arg) left = &e.second;
    if (left && *left == 0) return reject(c, a, KA::R_LIMITED_TOWER);
    double x = f32(a.x), y = f32(a.y);
    ActionRes gate;
    if (!farmer && pw_place_gate(c, a, p, td->base_cost, &gate)) return gate;  // [package 8] Price Gouge's UI gate
    double price = farmer ? 0.0 : tower_price(c, p, td->base_cost, nullptr, x, y, td->name);
    if (!(price <= pl.cash)) {  // cash before the mask (tower_placement::can_place); always gated natively
        ActionRes res = reject(c, a, K::R_INSUFFICIENT_CASH);
        res.info.push_back(KV{K::cost, Val::fl(price)});
        return res;
    }
    Side& side = c.s.sides[p];
    bool has_block;
    i64 block = 0;
    int why = can_place(c, side, *td, x, y, &has_block, &block);
    if (why >= 0) {
        ActionRes res = reject(c, a, KA::R_INVALID_PLACEMENT);
        res.info.push_back(KV{KA::why, Val::st(why)});
        res.info.push_back(KV{KA::blocking_tower, Val::opt_int(has_block, block)});
        return res;
    }
    i64 id = create_tower(c, side, p, *td, a.spec, x, y, price);
    on_tower_moved(c, side, id);  // move_tower's CTowerMovedEvent: ModifyMovingTowers modifiers reach the placing tower
    draw_sort_towers(c, side);  // [verify1] complete_placement 0x10053db6d
    spend(c, p, price);
    if (left && *left > 0) *left -= 1;  // [limited] UseLimitedTower @0x10024f07e
    Dict data;
    data.push_back(KV{KA::tower_id, Val::in(id)});
    data.push_back(KV{K::type, Val::st(td->name)});
    data.push_back(KV{K::x, Val::fl(x)});
    data.push_back(KV{K::y, Val::fl(y)});
    data.push_back(KV{K::cost, Val::fl(price)});
    c.emit(KA::EV_TOWER_PLACED, p, p, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(id)});
    res.info.push_back(KV{K::cost, Val::fl(price)});
    return res;
}

// the validation of _do_upgrade up to the combo test: -1 = valid (tier in *tier), else the reject reason
static int upgrade_check(const Data& d, int type_name, const std::vector<i64>& seq, i64 path, i64* tier) {
    if (path != 0 && path != 1) return KA::R_INVALID_ARGUMENT;
    const ActRules& R = d.act.rules;
    if (!R.can_upgrade_towers) return KA::R_UPGRADE_LOCKED;
    i64 tiers[2] = {0, 0};
    for (i64 q : seq) tiers[q == 1 ? 1 : 0] += (q == 0 || q == 1) ? 1 : 0;
    i64 tr = tiers[path] + 1;
    const TowerDefA* td = d.act.tower(type_name);
    if (!td || tr > (i64)td->prices[path].size() || td->combos.empty()) return KA::R_MAX_TIER;
    i64 cap = path == 0 ? R.max_upgrade_path1 : R.max_upgrade_path2;
    if (cap >= 0 && tr > cap) return KA::R_UPGRADE_LOCKED;
    tiers[path] = tr;
    if (std::find(td->combos.begin(), td->combos.end(), std::make_pair(tiers[0], tiers[1])) == td->combos.end())
        return KA::R_ILLEGAL_CROSSPATH;
    *tier = tr;
    return -1;
}

static ActionRes do_upgrade(Ctx& c, const PendingAction& a) {
    int p = (int)a.player;
    int reason;
    Tower* t = find_tower(c, p, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    i64 tier = 0;
    int bad = upgrade_check(c.d, t->type_name, t->upgrade_seq, a.path, &tier);
    if (bad >= 0) {
        ActionRes res = reject(c, a, bad);
        if (bad == KA::R_INVALID_ARGUMENT) res.info.push_back(KV{KA::why, Val::st(KA::why_path)});
        return res;
    }
    if (a.has_rng) {  // a native match is never a spectator match
        ActionRes res = reject(c, a, K::R_UNSUPPORTED);
        res.info.push_back(KV{KA::why, Val::st(KA::why_rng)});
        return res;
    }
    const TowerDefA* td = c.d.act.tower(t->type_name);
    double price = tower_price(c, p, td->prices[a.path][(size_t)(tier - 1)], t);
    if (!(price <= c.s.players[p].cash)) {
        ActionRes res = reject(c, a, K::R_INSUFFICIENT_CASH);
        res.info.push_back(KV{K::cost, Val::fl(price)});
        return res;
    }
    std::vector<i64> nseq = t->upgrade_seq;
    nseq.push_back(a.path);
    int spec = spec_for(c.d, t->type_name, nseq);  // compiled by tower_actions_precheck
    if (spec < 0 || !c.d.specs[(size_t)spec]->life.native) {  // unreachable: the precheck covers every reachable seq
        c.report(K::unimplemented, intern("action:UpgradeTower (native spec)"));
        return reject(c, a, K::R_UNSUPPORTED);
    }
    i64 tid = t->id;
    Side& side = c.s.sides[p];
    apply_upgrade(c, side, *t, a.path, price, spec);
    spend(c, p, price);
    t = side.tower(tid);
    Dict data;
    data.push_back(KV{KA::tower_id, Val::in(tid)});
    data.push_back(KV{KA::path, Val::in(a.path)});
    data.push_back(KV{KA::tier, Val::in(tier)});
    data.push_back(KV{K::cost, Val::fl(price)});
    data.push_back(KV{KA::upgrade_seq, Val::int_tuple(t->upgrade_seq)});
    c.emit(KA::EV_TOWER_UPGRADED, p, p, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(tid)});
    res.info.push_back(KV{K::cost, Val::fl(price)});
    res.info.push_back(KV{KA::tier, Val::in(tier)});
    return res;
}

static ActionRes do_sell(Ctx& c, const PendingAction& a) {
    int p = (int)a.player;
    int reason;
    Tower* t = find_tower(c, p, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    const ActRules& R = c.d.act.rules;
    if (!R.can_sell_any_towers) return reject(c, a, KA::R_SELL_BLOCKED);
    if (pw_ui_disabled(c.s, p, PWF_SELLING)) return reject(c, a, KA::R_SELL_BLOCKED);  // [package 8] Sell Freeze
    // RoundSellPriceModifier != 0: precheck
    i64 value = py_int(f32(f32(t->total_spent) * f32(R.sell_price_modifier)));
    dset(t->flags, K2::sold, Val::bo(true));  // [verify2] removed after its Process in this tick's TOWERS phase
    i64 tid = t->id;
    int type = t->type_name;
    static const int k_uns = intern("unsellable"), k_sac = intern("sacrificed");
    const Val* uns = dget(t->flags, k_uns);
    if (uns && uns->truthy()) {
        // [sacrifice] a Temple's victim pays nothing (match.match._do_sell; reachable on a mirror only, which the
        // native engine never runs: a native field's sacrifice flags the victim sold, so find_tower refuses it)
        dset(t->flags, k_sac, Val::bo(true));
        Dict sd;
        sd.push_back(KV{KA::tower_id, Val::in(tid)});
        sd.push_back(KV{K::type, Val::st(type)});
        sd.push_back(KV{KA::value, Val::in((i64)0)});
        sd.push_back(KV{k_sac, Val::bo(true)});
        c.emit(KA::EV_TOWER_SOLD, p, p, std::move(sd));
        ActionRes res = make_result(c, a, true, -1);
        res.info.push_back(KV{KA::tower_id, Val::in(tid)});
        res.info.push_back(KV{KA::value, Val::in((i64)0)});
        return res;
    }
    add_cash(c, p, (double)value, KA::sell, KA::cash_sell);
    // [bank-sale] a bank's sale pays its balance on top of the sell value (match.match._do_sell; pro replays,
    // tools/probe_cycle.py, engine_semantics §6.4, 2026-11-12): the stored balance as is, through the bank source
    bool has_bank = t->bank.present;
    double bank = 0.0;
    if (has_bank) {
        bank = t->bank.balance;
        t->bank.balance = 0.0;
        t->bank.last_round_end_balance = 0.0;
        if (bank > 0.0) add_cash(c, p, bank, KA::bank, KA::cash_bank);
    }
    Dict data;
    data.push_back(KV{KA::tower_id, Val::in(tid)});
    data.push_back(KV{K::type, Val::st(type)});
    data.push_back(KV{KA::value, Val::in(value)});
    if (has_bank) data.push_back(KV{KA::bank, Val::fl(bank)});
    c.emit(KA::EV_TOWER_SOLD, p, p, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(tid)});
    res.info.push_back(KV{KA::value, Val::in(value)});
    if (has_bank) res.info.push_back(KV{KA::bank, Val::fl(bank)});
    return res;
}

static ActionRes do_targeting(Ctx& c, const PendingAction& a) {
    int p = (int)a.player;
    int reason;
    Tower* t = find_tower(c, p, a.tower_id, &reason, true);  // [sentry-target] a sentry's targeting too
    if (!t) return reject(c, a, reason);
    const TowerSpec& ts = spec_of(c.s, *t);
    if (!contains(c.d.act.target_modes, a.str_arg) || !contains(ts.life.allowed, a.str_arg))
        return reject(c, a, KA::R_INVALID_TARGET_MODE);
    bool changed = a.str_arg != t->targeting;
    t->targeting = a.str_arg;
    i64 tid = t->id;
    // [tv2-sub] SetTargetMode(mode, true) runs FirePlacementSequence
    if (changed) fire_placement_sequence(c, c.s.sides[t->owner], *t, ts, ts.life.placement_seq);
    Dict data;
    data.push_back(KV{KA::tower_id, Val::in(tid)});
    data.push_back(KV{KA::mode, Val::st(a.str_arg)});
    c.emit(KA::EV_TARGETING_CHANGED, p, p, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(tid)});
    return res;
}

// [aim-shared] engine.towers.aim_hit_test (CTowerManager::_HitTestTower(point, tower, d2, 1.0, 20.0))
static bool aim_hit_test(Ctx& c, const Tower& t, double x, double y) {
    const TowerDefA* td = c.d.act.tower(t.type_name);
    if (!td) return false;
    const double scale = 1.0, margin = 20.0;  // engine.towers.AIM_HIT_SCALE / AIM_HIT_MARGIN
    if (td->use_radius) {
        double pr = t.spec >= 0 ? c.d.specs[(size_t)t.spec]->placement_radius : 0.0;
        double r = f32(f32(f32(pr) * f32(scale)) + f32(margin));
        double dx = f32(f32(t.x) - f32(x)), dy = f32(f32(t.y) - f32(y));
        return f32(r * r) > f32(f32(dx * dx) + f32(dy * dy));
    }
    double hw = td->w / 2.0 + margin, hh = td->h / 2.0 + margin;
    return std::fabs(x - t.x) < hw && std::fabs(y - t.y) < hh;
}

static ActionRes do_aim(Ctx& c, const PendingAction& a) {
    int reason;
    Tower* t = find_tower(c, (int)a.player, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    if (t->targeting == K2::ManualPassive) {
        // [aim-shared] match._do_aim / engine.towers.aim_passive_towers: every ManualPassive tower of the player that
        // the point does not hit turns to it (CTowerManager::SetManualTargetPositions), in the field's tower order
        Side& side = c.s.sides[(size_t)t->owner];
        double px = f32(a.x), py = f32(a.y);
        for (auto& o : side.towers) {
            if ((o.kind != K2::k_tower && o.kind != K2::k_subtower) || o.owner != t->owner ||
                o.targeting != K2::ManualPassive)
                continue;
            if (aim_hit_test(c, o, px, py)) continue;
            set_manual_target(o, px, py);
            dset(o.flags, K2::hand_aimed, Val::bo(true));
        }
    } else {
        set_manual_target(*t, f32(a.x), f32(a.y));  // [tv2-dartling] also turns the tower
        // [dec-aim] match._do_aim under hand_aim "auto" (the only native setting): the explicit aim ends the auto-aim
        dset(t->flags, K2::hand_aimed, Val::bo(true));
    }
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(t->id)});
    return res;
}

static bool stat_truthy(Stats& st, int key) {
    Stat* s = st.find(key);
    if (!s) return false;
    if (s->kind == Stat::NUM) return s->v.truthy();
    if (s->kind == Stat::MAP) return !s->map.empty();
    return !s->list.empty();
}

// match.match._do_ability -> engine.abilities.use_ability(begin=True); tower-targeted (OverclockTask) abilities: the
// tap / pick / target branches in fs_subtowers.cpp sub_use_ability (package 7)
// [sim-chinook-ability] abilities.aircraft_ability_slots: the ManuallyFired slots of an aircraft that UseAbility on its
// parent reaches; a weapon with a RedeployTower root is left out (CNetworkGameController::HandleEvent<25> @0x10021d51e
// skips weapon types 0xcd / 0xd6: the Redeploy and Overclock have their own messages 29 / 30); fs_obs.cpp reads it too
void aircraft_ability_slots(const TowerSpec& ts, std::vector<i64>& out) {
    out.clear();
    for (size_t i = 0; i < ts.weapons.size(); i++) {
        const WeaponSpec* w = ts.weapons[i].get();
        if (!w || !w->manually_fired) continue;
        bool redeploy = false;
        for (const TaskNode& n : w->tasks)
            if (n.type_name == KA::RedeployTower) { redeploy = true; break; }
        if (!redeploy) out.push_back((i64)i);
    }
}

static bool ability_ready_c(const Tower& t, i64 slot) {
    return slot >= 0 && slot < (i64)t.weapons.size() && t.weapons[(size_t)slot].present &&
           t.weapons[(size_t)slot].phase == WP_IDLE && slot_enabled(t, slot);
}

// [sim-chinook-ability] abilities.aircraft_user: a tower whose own spec has no ability fires the ability of its live
// aircraft (children order); the first aircraft whose slot is ready, else the first that has the slot; nullptr = none
static Tower* aircraft_user(Ctx& c, const Tower& t, bool has_slot, i64 want, i64* slot_out) {
    Side& side = c.s.sides[(size_t)t.owner];
    Tower* first = nullptr;
    i64 first_slot = -1;
    std::vector<i64> aslots;
    for (i64 cid : t.children) {
        Tower* ch = side.tower(cid);
        if (!ch || ch->kind != K2::k_aircraft) continue;
        aircraft_ability_slots(spec_of(c.s, *ch), aslots);
        if (aslots.empty()) continue;
        i64 s = has_slot ? want : aslots[0];
        if (!contains_l(aslots, s)) continue;
        if (ch->enabled && ability_ready_c(*ch, s)) { *slot_out = s; return ch; }
        if (!first) { first = ch; first_slot = s; }
    }
    *slot_out = first_slot;
    return first;
}

static ActionRes do_ability(Ctx& c, const PendingAction& a) {
    int p = (int)a.player;
    int reason;
    Tower* t = find_tower(c, p, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    if (pw_ui_disabled(c.s, p, PWF_ABILITIES)) return reject(c, a, KA::R_ABILITIES_BLOCKED);  // [pkg8] Deactivated Abilities
    const TowerSpec* tsp = &spec_of(c.s, *t);
    std::vector<i64> slots;
    for (size_t i = 0; i < tsp->weapons.size(); i++)
        if (tsp->weapons[i] && tsp->weapons[i]->manually_fired) slots.push_back((i64)i);
    i64 slot;
    if (slots.empty()) {
        // [sim-chinook-ability] the aircraft's ability (Heli x/4 Vital Supplies, Ace Ground Zero): the user is the aircraft
        Tower* air = aircraft_user(c, *t, a.has_slot, a.slot, &slot);
        if (!air) return reject(c, a, KA::R_NO_ABILITY);
        t = air;
        tsp = &spec_of(c.s, *t);
    } else {
        slot = a.has_slot ? a.slot : slots[0];
        if (!contains_l(slots, slot)) return reject(c, a, KA::R_NO_ABILITY);
    }
    const TowerSpec& ts = *tsp;
    if (stat_truthy(c.s.players[p].stats, KA::abilities_blocked)) return reject(c, a, KA::R_ABILITIES_BLOCKED);
    bool ready = ability_ready_c(*t, slot);
    if (!t->enabled || !ready) return reject(c, a, KA::R_ABILITY_NOT_READY);
    int sub = sub_use_ability(c, a, *t, slot);  // package 7: Overclock tap / pick / target (fs_subtowers.cpp)
    if (sub >= 0) return reject(c, a, sub);
    if (sub == -2 && !begin_firing(c.s.sides[p], *t, t->weapons[(size_t)slot], *ts.weapon(slot)))
        return reject(c, a, KA::R_ABILITY_NOT_READY);
    Dict data;
    data.push_back(KV{KA::tower_id, Val::in(a.tower_id)});
    data.push_back(KV{KA::slot, Val::opt_int(a.has_slot, a.slot)});
    c.emit(KA::EV_ABILITY_USED, p, p, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::tower_id, Val::in(a.tower_id)});
    return res;
}

// match.match._do_command -> engine.subtowers.tower_command: a native tower has no aircraft, so every command is
// reported unimplemented and rejected UNSUPPORTED (flight commands: package 6)
static ActionRes do_command(Ctx& c, const PendingAction& a) {
    int reason;
    Tower* t = find_tower(c, (int)a.player, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    static const int k_switch_hand = intern("switch_hand"), k_hand = intern("hand");
    if (a.str_arg == k_switch_hand) {  // [hand] subtowers.tower_command: CBaseTower+0x33e (0 right, 1 left)
        const Val* cur = dget(t->flags, k_hand);
        bool was_left = cur && ((cur->t == Val::INT && cur->i) || (cur->t == Val::BOOL && cur->b));
        i64 hand = a.ids.empty() ? (was_left ? 0 : 1) : (a.ids[0] ? 1 : 0);
        if ((hand != 0) != was_left) {  // [hand-launch2] the switch sets the FirePosition mirror by the new hand
            static const int k_lm = intern("launch_mirror");  // (subtowers.tower_command)
            dset(t->flags, k_lm, Val::in(hand ? 1 : 0));
        }
        dset(t->flags, k_hand, Val::in(hand));
        ActionRes res = make_result(c, a, true, -1);
        res.info.push_back(KV{KA::tower_id, Val::in(a.tower_id)});
        return res;
    }
    ActionRes air_res;
    if (air_tower_command(c, a, *t, &air_res)) return air_res;  // package 6 flight commands: fs_aircraft.cpp
    c.report(K::unimplemented, intern("TowerCommand:" + str_of(a.str_arg)));
    return reject(c, a, K::R_UNSUPPORTED);
}

// match.match._do_collect / _do_hover / _do_withdraw through package 5's fs_collectables entry points
static ActionRes do_collect(Ctx& c, const PendingAction& a) {
    double gained = col_collect_at(c, a.player, f32(a.x), f32(a.y));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::cash, Val::fl(gained)});
    return res;
}

static ActionRes do_collect_ids(Ctx& c, const PendingAction& a) {  // [collects] match.match._do_collect_ids
    double gained = col_collect_ids(c, a.player, a.ids);
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::cash, Val::fl(gained)});
    return res;
}

static ActionRes do_hover(Ctx& c, const PendingAction& a) {
    bool claimed = col_hover_collect(c, a.player, f32(a.x), f32(a.y), a.claim);
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{KA::claimed, Val::bo(claimed)});
    return res;
}

static ActionRes do_withdraw(Ctx& c, const PendingAction& a) {
    int reason;
    Tower* t = find_tower(c, (int)a.player, a.tower_id, &reason);
    if (!t) return reject(c, a, reason);
    double gained = bank_withdraw(c, a.player, a.tower_id);
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::cash, Val::fl(gained)});
    return res;
}

ActionRes apply_tower_action(Ctx& c, const PendingAction& a) {
    switch (a.kind) {
        case PA_PLACE: return do_place(c, a);
        case PA_UPGRADE: return do_upgrade(c, a);
        case PA_SELL: return do_sell(c, a);
        case PA_TARGETING: return do_targeting(c, a);
        case PA_AIM: return do_aim(c, a);
        case PA_ABILITY: return do_ability(c, a);
        case PA_COMMAND: return do_command(c, a);
        case PA_COLLECT: return do_collect(c, a);
        case PA_WITHDRAW: return do_withdraw(c, a);
        case PA_HOVER: return do_hover(c, a);
        case PA_CURSOR: return air_set_cursor(c, a);  // package 6: fs_aircraft.cpp
        case PA_COLLECT_IDS: return do_collect_ids(c, a);
    }
    return reject(c, a, K::R_UNSUPPORTED);  // unreachable: the precheck refuses unknown kinds
}

// ------------------------------------------------------------------------------------------------------------
// the pre-tick check (Sim.step code 2 when it fails)
// ------------------------------------------------------------------------------------------------------------

static const Tower* find_tower_c(const State& s, int player, i64 id) {
    for (auto& t : s.sides[player].towers)
        if (t.id == id) return &t;
    return nullptr;
}

bool tower_actions_precheck(const State& s) {
    const Data& d = *s.data;
    // the purchase sequences an upgraded tower may have reached earlier in this tick (an earlier upgrade of it may
    // be accepted or rejected)
    struct Ov {
        int player;
        i64 id;
        std::vector<std::vector<i64>> seqs;
    };
    std::vector<Ov> ov;
    bool placed[2] = {false, false};
    for (auto& a : s.pending) {
        if (a.tick > s.tick) break;
        if (a.kind < 3) continue;
        if (!air_action_native(s, a)) return false;  // package 6 fs_aircraft.cpp
        int p = (int)(a.player & 1);
        switch (a.kind) {
            case PA_PLACE: {
                if (a.spec < 0 || a.spec >= (int)d.specs.size() || !d.specs[(size_t)a.spec]->life.native) {
                    // a type fs_actions.cpp cannot create: native only when rejected NOT_IN_LOADOUT
                    const Player& pl = s.players[p];
                    bool in_lo = contains(pl.loadout_towers, a.str_arg);
                    bool farmer_ok = inventory_tower(a.str_arg) && !in_lo && farmer_refusal(d, pl, a.str_arg) < 0;
                    if (d.act.tower(a.str_arg) && (in_lo || farmer_ok)) return false;
                    break;
                }
                const Side& side = s.sides[p];
                if (!d.act.mask(side.map_name, side.map_side)) return false;
                placed[p] = true;
                break;
            }
            case PA_UPGRADE: {
                const Tower* t = find_tower_c(s, p, a.tower_id);
                if (!t) {
                    if (placed[p]) return false;  // may name the tower placed earlier in this tick
                    break;
                }
                if (a.has_rng) break;
                // [C8-1] a Temple whose sacrifice removed weapon slots (flags["removed_slots"]): native, apply_upgrade
                // keeps the listed slots None as towers._sync_weapons does
                Ov* o = nullptr;
                for (auto& e : ov)
                    if (e.player == p && e.id == t->id) o = &e;
                if (!o) {
                    ov.push_back(Ov{p, t->id, {t->upgrade_seq}});
                    o = &ov.back();
                }
                std::vector<std::vector<i64>> add;
                for (auto& sq : o->seqs) {
                    i64 tier;
                    if (upgrade_check(d, t->type_name, sq, a.path, &tier) >= 0) continue;
                    std::vector<i64> nseq = sq;
                    nseq.push_back(a.path);
                    int idx = spec_for(d, t->type_name, nseq);
                    if (idx < 0 || !d.specs[(size_t)idx]->life.native) return false;
                    // [package 3] the Temple upgrade: its Sacrifice (MaxShots 1, this tick's TOWERS phase) removes
                    // the victims like a sale; [package 6+] their GoneTower is native (remove_tower)
                    add.push_back(nseq);
                }
                for (auto& n : add) o->seqs.push_back(n);
                break;
            }
            case PA_SELL: {
                if (d.act.rules.round_sell_price_modifier != 0.0) return false;  // sell_value raises in Python
                const Tower* t = find_tower_c(s, p, a.tower_id);
                if (!t) break;
                // [package 6+] the GoneTower a status or a status-applying projectile reads after the sale is carried
                // natively (one Bloons::gone entry shared by the statuses and the projectiles, remove_tower)
                // [package 3] a RandomFire pending at the removal keeps firing from the removed tower: native
                // (ColTask::user_tower, remove_tower)
                break;
            }
            case PA_TARGETING:
            case PA_AIM:
            case PA_ABILITY:
            case PA_COMMAND:
            case PA_COLLECT:
            case PA_WITHDRAW:
            case PA_HOVER:
            case PA_CURSOR:
            case PA_COLLECT_IDS:
                break;
            default:
                return false;
        }
    }
    return true;
}

}  // namespace fs
