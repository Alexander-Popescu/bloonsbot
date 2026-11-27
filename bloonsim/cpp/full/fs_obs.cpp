// [D] Native observation path (included by fullsim.cpp):
//
//   _cfull.obs_register(spec)   once per process (bloonsim/fast/obs.py): the Observation dataclasses, their slot
//                               layouts, the EventKind / RejectReason members
//   Sim.observation(player, vis, since_tick, pre_events, pre_results)
//                               match.observation.build_observation(state, gd, player, visibility, since_tick) on the
//                               live C++ state: no export, no digest. Returns the Observation, or a str (why a field
//                               is not native; the caller falls back to the Python builder)
//   Sim.outcome()               (tick, round, result | None, lives, cash, income, rejected): the reward / outcome read
//                               without an export
//
// The objects are the Python dataclasses themselves (frozen, slots=True): each is allocated with tp_alloc and its slot
// members written in place (offsets from the member descriptors, checked against the dataclass fields at
// registration), so no Python __init__ runs. Values follow build_observation field by field (same float operations
// in the same order; Python max/min tie rules); tests/fast/test_observation_native.py compares the two for every
// field. The call holds the GIL (it creates Python objects) and reads the state only.
//
// vis = (opponent_cash, opponent_income, opponent_lives, opponent_power_state, opponent_loadout, opponent_send_queue,
//        opponent_towers, opponent_tower_targeting, opponent_bloons, opponent_collectables, bloon_health,
//        opponent event mask): 0 EXACT, 1 HIDDEN, 2 NET_SYNCED; the mask has bit i set when an opponent event of
//        EventKind member i is visible (observation.OPPONENT_EVENT_VISIBILITY, computed by bloonsim/fast/obs.py).
// pre_events / pre_results: the visible events / own results of the Python mirror's logs (what the last export wrote)
//        since since_tick, already copied (or None): they precede the Sim's new events / results.
// pre_sends (optional 6th argument, for Observation.own_field_sends): (starts_tick, bloonset) of the opponent's
//        SEND_STARTED events on the observer's field in the mirror's log from since_tick - OWN_SEND_LOOKBACK_TICKS
//        (observation.own_send_starts), or None.
#include <cstring>

namespace fs {

namespace {

enum ObsClass { OC_OBS, OC_PLAYER, OC_BOARD, OC_TOWER, OC_BLOON, OC_COLL, OC_POWER, OC_SEND, OC_OPTION, OC_EVENT,
                OC_RESULT, OC_N };

const char* const OC_NAMES[OC_N] = {"Observation", "PlayerView", "BoardView", "TowerView", "BloonView",
                                    "CollectableView", "PowerView", "SendView", "SendOption", "Event", "ActionResult"};

// the fields in the order the builders below pass them (looked up by name: the declaration order may differ)
const std::vector<const char*> OC_FIELDS[OC_N] = {
    {"player", "tick", "time", "round", "round_phase", "next_round_in", "next_income_in", "me", "opponent", "my_board",
     "opponent_board", "send_menu", "events", "action_results", "match_over", "winner", "own_field_sends"},
    {"index", "cash", "income", "lives", "powers", "loadout_towers", "limited_towers"},
    {"side", "map_side", "towers", "bloons", "collectables", "incoming_sends"},
    {"id", "type_name", "x", "y", "p1", "p2", "kind", "targeting", "ability_ready", "sell_value", "angle",
     "flight_path"},
    {"id", "type_name", "camo", "regrow", "x", "y", "route", "distance", "route_length", "health"},
    {"id", "x", "y", "value", "expires_in", "owner_tower"},
    {"power", "uses_left", "ready_in"},
    {"bloonset", "camo", "regrow", "queued_tick"},
    {"bloonset", "cost", "camo_cost", "regrow_cost", "income_change", "unlocked"},
    {"kind", "tick", "player", "side", "data"},
    {"tick", "player", "seq", "action", "accepted", "reason", "info"},
};

enum Vis { V_CASH, V_INCOME, V_LIVES, V_POWER_STATE, V_LOADOUT, V_SEND_QUEUE, V_TOWERS, V_TARGETING, V_BLOONS,
           V_COLLECTABLES, V_HEALTH, V_N };
enum VisCode { VIS_EXACT = 0, VIS_HIDDEN = 1, VIS_SYNCED = 2 };

struct ObsCls {
    PyTypeObject* t = nullptr;  // owned
    std::vector<Py_ssize_t> off;
};

struct ObsReg {
    bool ok = false;
    ObsCls c[OC_N];
    PyObject* event_kind = nullptr;     // owned: EventKind (fallback lookup of a kind not registered)
    PyObject* reject_reason = nullptr;  // owned: RejectReason
    std::vector<PyObject*> ev_member;   // by interned kind value -> EventKind member (borrowed from the class)
    std::vector<int> ev_bit;            // by interned kind value -> member index (-1 unknown)
    std::vector<PyObject*> rr_member;   // by interned reason value -> RejectReason member
    PyObject* ph_over = nullptr;
    PyObject* ph_pre = nullptr;
    PyObject* ph_round = nullptr;
    PyObject* ph_between = nullptr;
    PyObject* towers_attr = nullptr;
    int boost_reducer = -1;
};
ObsReg g_obs;

inline PyObject* o_f(double x) { return PyFloat_FromDouble(x); }
inline PyObject* o_i(i64 x) { return PyLong_FromLongLong(x); }
inline PyObject* o_b(bool b) {
    PyObject* r = b ? Py_True : Py_False;
    Py_INCREF(r);
    return r;
}
inline PyObject* o_none() { Py_RETURN_NONE; }
inline PyObject* o_s(int id) {
    if (id < 0) return PyUnicode_FromString("");
    PyObject* r = pystr(id);
    Py_INCREF(r);
    return r;
}
inline PyObject* o_ref(PyObject* o) {
    Py_INCREF(o);
    return o;
}
// Python max(0.0, x) / max(a, b): the first argument unless the second is greater
inline double py_max0(double x) { return x > 0.0 ? x : 0.0; }

// a dataclass instance with every slot set (steals the references; nullptr if any is nullptr)
PyObject* mk(int c, std::initializer_list<PyObject*> vals) {
    const ObsCls& k = g_obs.c[c];
    bool bad = vals.size() != k.off.size();
    for (PyObject* v : vals)
        if (!v) bad = true;
    PyObject* o = bad ? nullptr : k.t->tp_alloc(k.t, 0);
    if (!o) {
        for (PyObject* v : vals) Py_XDECREF(v);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_SystemError, "observation: object construction failed");
        return nullptr;
    }
    size_t i = 0;
    for (PyObject* v : vals) *(PyObject**)((char*)o + k.off[i++]) = v;
    return o;
}

// a tuple of the items (steals them; nullptr if any is nullptr)
PyObject* tup(std::vector<PyObject*>& items) {
    bool bad = false;
    for (PyObject* v : items)
        if (!v) bad = true;
    PyObject* t = bad ? nullptr : PyTuple_New((Py_ssize_t)items.size());
    if (!t) {
        for (PyObject* v : items) Py_XDECREF(v);
        items.clear();
        return nullptr;
    }
    for (size_t i = 0; i < items.size(); i++) PyTuple_SET_ITEM(t, (Py_ssize_t)i, items[i]);
    items.clear();
    return t;
}

// gate(v, exact, synced): HIDDEN -> None; NET_SYNCED with a synced value -> it; else exact (steals both)
PyObject* gate(int v, PyObject* exact, PyObject* synced = nullptr) {
    if (v == VIS_HIDDEN) {
        Py_XDECREF(exact);
        Py_XDECREF(synced);
        return o_none();
    }
    if (v == VIS_SYNCED && synced) {
        Py_XDECREF(exact);
        return synced;
    }
    Py_XDECREF(synced);
    return exact;
}

// ---- builders (match.observation) ----

// powers.cooldown_of: f32(max(MaxCooldown - sum of the towers' boost_reducer[category], MinCooldown))
bool power_cooldown(const State& s, int player, const PowerDef& pd, double* out, std::string* why) {
    double red = 0.0;
    for (auto& t : s.sides[(size_t)player].towers) {
        const Val* r = dget(t.flags, g_obs.boost_reducer);
        if (!r || !r->truthy()) continue;
        if (r->t != Val::DICT) { *why = "boost_reducer flag is not a str-keyed dict"; return false; }
        const Val* v = dget(r->d, pd.category);
        if (!v) continue;  // red.get(category, 0.0)
        if (v->t == Val::FLT) red += v->f;
        else if (v->t == Val::INT) red += (double)v->i;
        else if (v->t == Val::BOOL) red += v->b ? 1.0 : 0.0;
        else { *why = "boost_reducer value is not a number"; return false; }
    }
    double a = pd.max_cooldown - red, b = pd.min_cooldown;
    *out = f32(a >= b ? a : b);
    return true;
}

PyObject* power_views(const State& s, int player, std::string* why) {
    const Player& p = s.players[(size_t)player];
    std::vector<PyObject*> out;
    for (auto& t : p.powers) {
        double cd;
        if (t.pidx < 0 || !power_cooldown(s, player, s.data->powers[(size_t)t.pidx], &cd, why)) {
            if (why->empty()) *why = "power tracker without a power definition";
            for (PyObject* o : out) Py_XDECREF(o);
            return nullptr;
        }
        i64 left = t.max_uses - t.uses;
        out.push_back(mk(OC_POWER, {o_s(t.power), o_i(left > 0 ? left : 0), o_f(py_max0(cd - t.elapsed))}));
    }
    return tup(out);
}

PyObject* loadout_towers(const Player& p) {
    if (!p.loadout) return PyTuple_New(0);
    PyObject* tw = PyObject_GetAttr(p.loadout, g_obs.towers_attr);
    if (!tw) return nullptr;
    PyObject* t = PySequence_Tuple(tw);
    Py_DECREF(tw);
    return t;
}

// [limited] PlayerView.limited_towers: ((tower, left), ...) of Player::limited
PyObject* limited_towers(const Player& p) {
    std::vector<PyObject*> out;
    for (auto& e : p.limited) out.push_back(Py_BuildValue("(OL)", pystr(e.first), e.second));
    return tup(out);
}

// abilities.ability_status: (slot, seconds left) per ManuallyFired slot of a "tower"; [sim-chinook-ability] a tower
// without one reports its aircraft's (abilities.aircraft_ability_slots; the first aircraft listing a slot)
PyObject* ability_ready(const State& s, const Tower& t, std::string* why) {
    std::vector<PyObject*> out;
    if (t.kind != K2::k_tower || t.spec < 0) return tup(out);
    std::vector<std::pair<const Tower*, size_t>> users;
    const TowerSpec& own = *s.data->specs[(size_t)t.spec];
    for (size_t slot = 0; slot < own.weapons.size(); slot++)
        if (own.weapons[slot] && own.weapons[slot]->manually_fired) users.push_back({&t, slot});
    if (users.empty()) {
        Side& side = const_cast<Side&>(s.sides[(size_t)t.owner]);  // Side::tower is a non-const lookup; nothing written
        std::vector<i64> aslots;
        for (i64 cid : t.children) {
            const Tower* ch = side.tower(cid);
            if (!ch || ch->kind != K2::k_aircraft || ch->spec < 0) continue;
            aircraft_ability_slots(*s.data->specs[(size_t)ch->spec], aslots);
            for (i64 a : aslots) {
                bool dup = false;
                for (auto& u : users) dup = dup || (i64)u.second == a;
                if (!dup) users.push_back({ch, (size_t)a});
            }
        }
    }
    for (auto& u : users) {
        const Tower& ut = *u.first;
        size_t slot = u.second;
        const WeaponSpec* w = s.data->specs[(size_t)ut.spec]->weapons[slot].get();
        if (slot >= ut.weapons.size() || !ut.weapons[slot].present) continue;
        const WeaponSt& ws = ut.weapons[slot];
        double left = 0.0;
        if (ws.phase == WP_COOLDOWN) {
            if (!w->has_cooldown_time) {
                *why = "ability CooldownTime not in the weapon pack (stale static pack)";
                for (PyObject* o : out) Py_XDECREF(o);
                return nullptr;
            }
            // abilities.ability_cooldown: the runtime CooldownTime (Misdirection's override) when there is one
            double cd = mod_value(ut.mods, KM::AbilityCooldown, ws.has_cd_override ? ws.cd_override : w->cooldown_time);
            left = py_max0(f32(cd - ws.timer));
        }
        PyObject* pair = PyTuple_New(2);
        if (pair) {
            PyTuple_SET_ITEM(pair, 0, o_i((i64)slot));
            PyTuple_SET_ITEM(pair, 1, o_f(left));
        }
        out.push_back(pair);
    }
    return tup(out);
}

PyObject* tower_views(const State& s, int side_idx, bool own, bool show_targeting, std::string* why) {
    const Side& sd = s.sides[(size_t)side_idx];
    const ActRules& R = s.data->act.rules;
    std::vector<PyObject*> out;
    out.reserve(sd.towers.size());
    for (auto& t : sd.towers) {
        i64 p1 = 0, p2 = 0;
        for (i64 p : t.upgrade_seq) {
            p1 += p == 0;
            p2 += p == 1;
        }
        PyObject* ready;
        PyObject* sell;
        if (own) {
            ready = ability_ready(s, t, why);
            if (!ready) {
                for (PyObject* o : out) Py_XDECREF(o);
                return nullptr;
            }
            // engine.towers.sell_value (raises for RoundSellPriceModifier != 0: None)
            if (t.kind == K2::k_tower && R.round_sell_price_modifier == 0.0)
                sell = o_i(py_int(f32(f32(t.total_spent) * f32(R.sell_price_modifier))));
            else
                sell = o_none();
        } else {
            ready = o_none();
            sell = o_none();
        }
        // float(t.flags.get("rotation_deg", 0.0) or 0.0) % 360.0
        double ang = 0.0;
        const Val* rv = dget(t.flags, K2::rotation_deg);
        if (rv && rv->truthy()) {
            if (rv->t == Val::FLT) ang = rv->f;
            else if (rv->t == Val::INT) ang = (double)rv->i;
            else if (rv->t == Val::BOOL) ang = 1.0;
            else {
                *why = "rotation_deg flag is not a number";
                Py_XDECREF(ready);
                Py_XDECREF(sell);
                for (PyObject* o : out) Py_XDECREF(o);
                return nullptr;
            }
        }
        // flight_path: the plane's path index is a Python-side read (observation.flight_path_of on the aircraft's
        // AirState via the importer's restore_flight); the native views carry None (the field exists so the slots
        // dataclass registers; the live Observation is built by the Python path)
        out.push_back(mk(OC_TOWER, {o_i(t.id), o_s(t.type_name), o_f(t.x), o_f(t.y), o_i(p1), o_i(p2), o_s(t.kind),
                                    show_targeting ? o_s(t.targeting) : o_none(), ready, sell,
                                    o_f(py_mod(ang, 360.0)), o_none()}));
    }
    return tup(out);
}

PyObject* bloon_views(const State& s, int side_idx, bool show_health) {
    const Side& sd = s.sides[(size_t)side_idx];
    const Bloons& b = sd.bloons;
    const Data& d = *s.data;
    const std::vector<float>* lens = sd.ms ? &sd.ms->lens : nullptr;
    std::vector<PyObject*> out;
    for (const i64 i : b.live) {  // [C10-2] the live-row list (purged rows are dead: skipped by `alive` before)
        if (!b.alive[(size_t)i]) continue;
        i64 route = b.route[(size_t)i];
        double rl = 0.0;  // lengths.get(route, 0.0)
        if (lens && route >= 0 && route < (i64)lens->size()) rl = (double)(*lens)[(size_t)route];
        i64 ti = b.type_idx[(size_t)i];
        out.push_back(mk(OC_BLOON, {o_i(b.id[(size_t)i]), o_s(d.bloons[(size_t)ti].name), o_b(b.camo[(size_t)i] != 0),
                                    o_b(b.regrow[(size_t)i] != 0), o_f((double)b.x[(size_t)i]),
                                    o_f((double)b.y[(size_t)i]), o_i(route), o_f((double)b.distance[(size_t)i]),
                                    o_f(rl), show_health ? o_f((double)b.health[(size_t)i]) : o_none()}));
    }
    return tup(out);
}

PyObject* collectable_views(const State& s, int side_idx) {
    std::vector<PyObject*> out;
    for (auto& t : s.sides[(size_t)side_idx].tasks) {
        if (t.kind != TK_COLLECTABLE || !t.alive) continue;
        const ColTask& k = *t.c;  // [C10-6] a collectable owns its box
        out.push_back(mk(OC_COLL, {o_i(k.id), o_f(k.x), o_f(k.y), o_f(k.value), o_f(py_max0(k.duration - k.elapsed)),
                                   o_i(k.owner_tower)}));
    }
    return tup(out);
}

void queue_views(const State& s, int side_idx, std::vector<PyObject*>& out) {
    for (auto& w : s.sides[(size_t)side_idx].spawner.send_queue)
        out.push_back(mk(OC_SEND, {o_s(w.bloonset), o_b(w.camo), o_b(w.regrow), o_i(w.queued_tick)}));
}

void in_flight_views(const State& s, int sender, std::vector<PyObject*>& out) {
    for (auto& m : s.network) {
        if (m.kind != K::sent_wave || m.sender != sender) continue;
        const Val* bs = dget(m.payload, K::bloonset);
        const Val* camo = dget(m.payload, K::camo);
        const Val* regrow = dget(m.payload, K::regrow);
        out.push_back(mk(OC_SEND, {bs ? val_to_py(*bs) : nullptr, o_b(camo && camo->truthy()),
                                   o_b(regrow && regrow->truthy()), o_i(m.posted_tick)}));
    }
}

// match.sends.quote for every send (cost of the plain / camo / regrow variants, eco, unlock)
PyObject* send_menu(const State& s, int player) {
    const Data& d = *s.data;
    const Rules& r = d.rules;
    const Side& side = s.sides[(size_t)player];
    i64 rnd = side.round.round;
    bool camo_ok = rnd >= r.camo_unlock_round;  // UnknownsConfig.camo_regrow_unlock_offset_applies = False
    bool regrow_ok = !r.disable_regen_bloons && rnd >= r.regen_unlock_round;
    bool mt = owns_monkey_town(s, player);
    double mul = f32(r.bloon_spawn_income_mul);
    std::vector<PyObject*> out;
    out.reserve(d.sends.size());
    for (auto& sd : d.sends) {
        i64 v = sd.unlock_round_file + r.bloon_unlock_round_offset;
        if (v < 0) v = 0;
        i64 ur = py_int(f32(f32((double)v) * f32(r.bloon_unlock_round_multiplier))) - s.players[(size_t)player].send_unlock_reducers;
        if (ur < 0) ur = 0;
        bool unlocked = r.can_send_bloons && rnd >= ur;
        bool moab = sd.moab;
        double base_cost = f32(sd.cost);
        double cost = f32(pw_send_cost_mult(side, r, false, false, moab) * base_cost);
        PyObject* camo_cost = (camo_ok && !moab) ? o_f(f32(pw_send_cost_mult(side, r, true, false, moab) * base_cost))
                                                  : o_none();
        PyObject* regrow_cost = (regrow_ok && !moab)
                                    ? o_f(f32(pw_send_cost_mult(side, r, false, true, moab) * base_cost))
                                    : o_none();
        double base = f32(sd.income_change);
        double eco;
        if (mt) {
            double m = r.monkey_town_income_multiplier;
            eco = f32((base >= 0.0 ? (1.0 + m) : (1.0 - m)) * base * mul);
        } else {
            eco = f32(mul * base);
        }
        eco = pw_send_eco(side, eco);
        out.push_back(mk(OC_OPTION, {o_s(sd.name), o_f(cost), camo_cost, regrow_cost, o_f(eco), o_b(unlocked)}));
    }
    return tup(out);
}

PyObject* event_kind(int kind) {
    if (kind >= 0 && (size_t)kind < g_obs.ev_member.size() && g_obs.ev_member[(size_t)kind])
        return o_ref(g_obs.ev_member[(size_t)kind]);
    return PyObject_CallOneArg(g_obs.event_kind, pystr(kind));
}

PyObject* reject_reason(int reason) {
    if (reason < 0) return o_none();
    if ((size_t)reason < g_obs.rr_member.size() && g_obs.rr_member[(size_t)reason])
        return o_ref(g_obs.rr_member[(size_t)reason]);
    return PyObject_CallOneArg(g_obs.reject_reason, pystr(reason));
}

// observation._visible_events over the Sim's new events (EventLog.since: the scan from the end); the mirror's part
// (pre) comes first when every new event qualified
PyObject* visible_events(const State& s, int player, u64 mask, i64 since, PyObject* pre) {
    const auto& ev = s.new_events;
    size_t i = ev.size();
    while (i > 0 && ev[i - 1].tick >= since) i--;
    std::vector<PyObject*> out;
    if (i == 0 && pre && pre != Py_None) {
        Py_ssize_t n = PyTuple_GET_SIZE(pre);
        for (Py_ssize_t j = 0; j < n; j++) out.push_back(o_ref(PyTuple_GET_ITEM(pre, j)));
    }
    for (; i < ev.size(); i++) {
        const EvRec& e = ev[i];
        bool has_owner = e.has_player || e.has_side;
        i64 owner = e.has_player ? e.player : e.side;
        if (has_owner && owner != player) {
            int bit = (e.kind >= 0 && (size_t)e.kind < g_obs.ev_bit.size()) ? g_obs.ev_bit[(size_t)e.kind] : -1;
            if (bit < 0 || bit >= 64 || !((mask >> bit) & 1ull)) continue;
        }
        out.push_back(mk(OC_EVENT, {event_kind(e.kind), o_i(e.tick), e.has_player ? o_i(e.player) : o_none(),
                                    e.has_side ? o_i(e.side) : o_none(), dict_to_py(e.data)}));
    }
    return tup(out);
}

PyObject* own_results(const State& s, int player, i64 since, PyObject* pre) {
    std::vector<PyObject*> out;
    if (pre && pre != Py_None) {
        Py_ssize_t n = PyTuple_GET_SIZE(pre);
        for (Py_ssize_t j = 0; j < n; j++) out.push_back(o_ref(PyTuple_GET_ITEM(pre, j)));
    }
    for (auto& r : s.new_results) {
        if (r.player != player || r.tick < since) continue;
        out.push_back(mk(OC_RESULT, {o_i(r.tick), o_i(r.player), o_i(r.seq), o_ref(r.action ? r.action : Py_None),
                                     o_b(r.accepted), reject_reason(r.reason), dict_to_py(r.info)}));
    }
    return tup(out);
}

PyObject* board(const State& s, int side_idx, PyObject* towers, PyObject* bloons, PyObject* colls, PyObject* sends) {
    return mk(OC_BOARD, {o_i(side_idx), o_s(s.sides[(size_t)side_idx].map_side), towers, bloons, colls, sends});
}

// ---- own_field_sends (observation.own_field_sends, exactly) ----
// observation.OWN_SEND_LOOKBACK_TICKS
const i64 OWN_SEND_LOOKBACK_TICKS = 1800;

// observation.sent_step
double own_sent_step(i64 q, double interval) {
    double iv = f32(interval);
    double dur = f32((double)q * iv);
    return q > 0 ? f32(dur / (double)q) : 0.0;
}

// observation.sent_start ([p-wave]: the fresh sent wave's timer is the raw -Interval)
double own_sent_start(double interval) { return f32(-f32(interval)); }

// observation.sent_first_delay(step, start)
i64 own_first_delay(double step, double start) {
    double t = f32(start);
    for (i64 k = 0; k < 1000000; k++) {
        t = f32(t + DT);
        if (t >= step) return k;
    }
    return 0;
}

// observation._head_ticks lookup: ticks the head has been head, or -1
i64 own_head_ticks(double step, double start, i64 q, i64 rem_now, double timer_now) {
    double t = f32(start);
    i64 rem = q, n = 0;
    while (rem > 0 && n < 10000000) {
        n++;
        t = f32(t + DT);
        if (t >= step) {
            t = f32(t - step);
            rem--;
        }
        if (rem <= 0) break;
        if (rem < q && rem == rem_now && t == timer_now) return n;
    }
    return -1;
}

// (first_tick, bloonset, bloon, spawned, quantity, new)
PyObject* own_entry(i64 f, int bloonset, int bloon, i64 spawned, i64 q, bool is_new) {
    PyObject* t = PyTuple_New(6);
    if (!t) return nullptr;
    PyTuple_SET_ITEM(t, 0, o_i(f));
    PyTuple_SET_ITEM(t, 1, o_s(bloonset));
    PyTuple_SET_ITEM(t, 2, o_s(bloon));
    PyTuple_SET_ITEM(t, 3, o_i(spawned));
    PyTuple_SET_ITEM(t, 4, o_i(q));
    PyTuple_SET_ITEM(t, 5, o_b(is_new));
    return t;
}

// observation._own_field_sends: pre = the Python mirror's (starts_tick, bloonset) part (observation.own_send_starts
// on the mirror's log, or None); the Sim's new SEND_STARTED events follow it
PyObject* own_field_sends(const State& s, int player, i64 since, PyObject* pre) {
    const Data& d = *s.data;
    int opp = 1 - player;
    i64 lo = since - OWN_SEND_LOOKBACK_TICKS;
    std::vector<std::pair<i64, int>> starts;
    if (pre && pre != Py_None) {
        Py_ssize_t n = PyTuple_GET_SIZE(pre);
        for (Py_ssize_t j = 0; j < n; j++) {
            PyObject* it = PyTuple_GET_ITEM(pre, j);
            if (!PyTuple_Check(it) || PyTuple_GET_SIZE(it) != 2) {
                PyErr_SetString(PyExc_TypeError, "observation: pre_sends items must be (starts_tick, bloonset)");
                return nullptr;
            }
            i64 st = PyLong_AsLongLong(PyTuple_GET_ITEM(it, 0));
            if (st == -1 && PyErr_Occurred()) return nullptr;
            int bs = intern(PyTuple_GET_ITEM(it, 1));
            if (bs < 0) return nullptr;
            starts.emplace_back(st, bs);
        }
    }
    const auto& ev = s.new_events;
    size_t i = ev.size();
    while (i > 0 && ev[i - 1].tick >= lo) i--;
    for (; i < ev.size(); i++) {
        const EvRec& e = ev[i];
        if (e.kind != K::EV_SEND_STARTED || !e.has_side || e.side != player || !e.has_player || e.player != opp)
            continue;
        const Val* st = dget(e.data, K::starts_tick);
        const Val* bs = dget(e.data, K::bloonset);
        starts.emplace_back(st && st->t == Val::INT ? st->i : e.tick,
                            bs && bs->t == Val::STR ? bs->s : intern(std::string("")));
    }
    const auto& sq = s.sides[(size_t)player].spawner.send_queue;
    bool has_head = !sq.empty() && sq[0].has_sender && sq[0].sender == opp;
    if (has_head && !starts.empty()) starts.pop_back();  // the head's own SEND_STARTED
    std::vector<PyObject*> out;
    for (auto& [st, bs] : starts) {
        auto it = d.send_index.find(bs);
        if (it == d.send_index.end()) continue;
        const SendDef& sd = d.sends[(size_t)it->second];
        i64 f = st + own_first_delay(own_sent_step(sd.quantity, sd.interval), own_sent_start(sd.interval));
        if (since <= f && f < s.tick) out.push_back(own_entry(f, bs, sd.bloon, sd.quantity, sd.quantity, true));
    }
    if (has_head) {
        const WaveRuntime& w = sq[0];
        auto it = d.send_index.find(w.bloonset);
        if (it != d.send_index.end()) {
            const SendDef& sd = d.sends[(size_t)it->second];
            i64 spawned = sd.quantity - w.remaining_count;
            if (spawned >= 1) {
                double st0 = own_sent_start(sd.interval);
                i64 n = own_head_ticks(w.interval, st0, sd.quantity, w.remaining_count, w.timer);
                i64 f = n >= 0 ? s.tick - n + own_first_delay(w.interval, st0) : -1;
                out.push_back(own_entry(f, w.bloonset, sd.bloon, spawned, sd.quantity, f >= since && f >= 0));
            }
        }
    }
    return tup(out);
}

}  // namespace

// _cfull.obs_register({"classes": {name: (cls, field names)}, "EventKind": cls, "RejectReason": cls})
PyObject* obs_register(PyObject* spec) {
    if (!PyDict_Check(spec)) {
        PyErr_SetString(PyExc_TypeError, "obs_register: dict expected");
        return nullptr;
    }
    PyObject* classes = PyDict_GetItemString(spec, "classes");
    PyObject* ek = PyDict_GetItemString(spec, "EventKind");
    PyObject* rr = PyDict_GetItemString(spec, "RejectReason");
    if (!classes || !PyDict_Check(classes) || !ek || !rr) {
        PyErr_SetString(PyExc_ValueError, "obs_register: classes / EventKind / RejectReason missing");
        return nullptr;
    }
    ObsReg reg;
    for (int c = 0; c < OC_N; c++) {
        PyObject* ent = PyDict_GetItemString(classes, OC_NAMES[c]);
        if (!ent || !PyTuple_Check(ent) || PyTuple_GET_SIZE(ent) != 2 || !PyType_Check(PyTuple_GET_ITEM(ent, 0))) {
            PyErr_Format(PyExc_ValueError, "obs_register: %s: (cls, fields) expected", OC_NAMES[c]);
            return nullptr;
        }
        PyTypeObject* t = (PyTypeObject*)PyTuple_GET_ITEM(ent, 0);
        PyObject* names = PyTuple_GET_ITEM(ent, 1);
        const auto& want = OC_FIELDS[c];
        if (t->tp_new != PyBaseObject_Type.tp_new || t->tp_dictoffset != 0 || t->tp_itemsize != 0 ||
            !PyTuple_Check(names) || PyTuple_GET_SIZE(names) != (Py_ssize_t)want.size()) {
            PyErr_Format(PyExc_ValueError, "obs_register: %s is not the expected slots dataclass", OC_NAMES[c]);
            return nullptr;
        }
        for (Py_ssize_t j = 0; j < PyTuple_GET_SIZE(names); j++) {  // the dataclass fields are exactly ours
            const char* nm = PyUnicode_AsUTF8(PyTuple_GET_ITEM(names, j));
            if (!nm) return nullptr;
            bool found = false;
            for (const char* w : want) found = found || std::strcmp(w, nm) == 0;
            if (!found) {
                PyErr_Format(PyExc_ValueError, "obs_register: %s has an unknown field %s", OC_NAMES[c], nm);
                return nullptr;
            }
        }
        reg.c[c].t = t;
        for (const char* w : want) {
            PyObject* d = PyObject_GetAttrString((PyObject*)t, w);
            if (!d) return nullptr;
            bool ok = PyObject_TypeCheck(d, &PyMemberDescr_Type) &&
                      ((PyMemberDescrObject*)d)->d_member->type == Py_T_OBJECT_EX &&
                      !(((PyMemberDescrObject*)d)->d_member->flags & Py_READONLY);
            Py_ssize_t off = ok ? ((PyMemberDescrObject*)d)->d_member->offset : 0;
            Py_DECREF(d);
            if (!ok) {
                PyErr_Format(PyExc_ValueError, "obs_register: %s.%s is not a slot member", OC_NAMES[c], w);
                return nullptr;
            }
            reg.c[c].off.push_back(off);
        }
    }
    // EventKind / RejectReason members by value
    auto members = [](PyObject* cls, std::vector<PyObject*>* by_id, std::vector<int>* bit) -> bool {
        PyObject* it = PyObject_GetIter(cls);
        if (!it) return false;
        int k = 0;
        while (PyObject* m = PyIter_Next(it)) {
            PyObject* v = PyObject_GetAttrString(m, "value");
            int id = v && PyUnicode_Check(v) ? intern(v) : -1;
            Py_XDECREF(v);
            if (id >= 0) {
                if ((size_t)id >= by_id->size()) by_id->resize((size_t)id + 1, nullptr);
                (*by_id)[(size_t)id] = m;  // borrowed: the class keeps its members
                if (bit) {
                    if ((size_t)id >= bit->size()) bit->resize((size_t)id + 1, -1);
                    (*bit)[(size_t)id] = k;
                }
            }
            Py_DECREF(m);
            k++;
        }
        Py_DECREF(it);
        return !PyErr_Occurred();
    };
    if (!members(ek, &reg.ev_member, &reg.ev_bit) || !members(rr, &reg.rr_member, nullptr)) return nullptr;
    reg.ph_over = PyUnicode_InternFromString("OVER");
    reg.ph_pre = PyUnicode_InternFromString("PRE_GAME");
    reg.ph_round = PyUnicode_InternFromString("ROUND");
    reg.ph_between = PyUnicode_InternFromString("BETWEEN");
    reg.towers_attr = PyUnicode_InternFromString("towers");
    reg.boost_reducer = intern(std::string("boost_reducer"));
    // keep the classes alive for the process (re-registration replaces them)
    for (int c = 0; c < OC_N; c++) Py_INCREF(reg.c[c].t);
    Py_INCREF(ek);
    Py_INCREF(rr);
    reg.event_kind = ek;
    reg.reject_reason = rr;
    reg.ok = true;
    ObsReg old = g_obs;
    g_obs = reg;
    if (old.ok) {
        for (int c = 0; c < OC_N; c++) Py_XDECREF(old.c[c].t);
        Py_XDECREF(old.event_kind);
        Py_XDECREF(old.reject_reason);
    }
    Py_RETURN_NONE;
}

PyObject* obs_build(const State& s, PyObject* const* args, Py_ssize_t nargs) {
    if (!g_obs.ok) {
        PyErr_SetString(PyExc_RuntimeError, "observation: call _cfull.obs_register first (bloonsim/fast/obs.py)");
        return nullptr;
    }
    if (nargs != 5 && nargs != 6) {
        PyErr_SetString(PyExc_TypeError, "observation(player, vis, since_tick, pre_events, pre_results[, pre_sends])");
        return nullptr;
    }
    PyObject* pre_sends = nargs == 6 ? args[5] : Py_None;
    if (pre_sends != Py_None && !PyTuple_Check(pre_sends)) {
        PyErr_SetString(PyExc_TypeError, "observation: pre_sends must be a tuple or None");
        return nullptr;
    }
    long pl = PyLong_AsLong(args[0]);
    if (pl == -1 && PyErr_Occurred()) return nullptr;
    if (pl != 0 && pl != 1) {
        PyErr_SetString(PyExc_ValueError, "observation: player must be 0 or 1");
        return nullptr;
    }
    int player = (int)pl, opp = 1 - player;
    PyObject* vt = args[1];
    if (!PyTuple_Check(vt) || PyTuple_GET_SIZE(vt) != V_N + 1) {
        PyErr_SetString(PyExc_ValueError, "observation: bad visibility pack");
        return nullptr;
    }
    int vis[V_N];
    for (int i = 0; i < V_N; i++) {
        vis[i] = (int)PyLong_AsLong(PyTuple_GET_ITEM(vt, i));
        if (vis[i] == -1 && PyErr_Occurred()) return nullptr;
    }
    u64 mask = PyLong_AsUnsignedLongLongMask(PyTuple_GET_ITEM(vt, V_N));
    if (PyErr_Occurred()) return nullptr;
    i64 since = PyLong_AsLongLong(args[2]);
    if (since == -1 && PyErr_Occurred()) return nullptr;
    PyObject* pre_ev = args[3];
    PyObject* pre_res = args[4];
    if ((pre_ev != Py_None && !PyTuple_Check(pre_ev)) || (pre_res != Py_None && !PyTuple_Check(pre_res))) {
        PyErr_SetString(PyExc_TypeError, "observation: pre_events / pre_results must be tuples or None");
        return nullptr;
    }
    const Player& me_p = s.players[(size_t)player];
    const Player& op_p = s.players[(size_t)opp];
    std::string why;
    auto not_native = [&](PyObject* partial) -> PyObject* {
        Py_XDECREF(partial);
        if (PyErr_Occurred()) return nullptr;
        return PyUnicode_FromString(why.empty() ? "observation field not native" : why.c_str());
    };

    PyObject* my_powers = power_views(s, player, &why);
    if (!my_powers) return not_native(nullptr);
    PyObject* me = mk(OC_PLAYER, {o_i(player), o_f(me_p.cash), o_f(me_p.income), o_i(me_p.lives), my_powers,
                                  loadout_towers(me_p), limited_towers(me_p)});
    if (!me) return nullptr;
    PyObject* op_powers = nullptr;
    if (vis[V_POWER_STATE] != VIS_HIDDEN) {
        op_powers = power_views(s, opp, &why);
        if (!op_powers) return not_native(me);
    }
    PyObject* opponent = mk(
        OC_PLAYER, {o_i(opp), gate(vis[V_CASH], o_f(op_p.cash), me_p.has_sync_cash ? o_f(me_p.synced_cash) : o_none()),
                    gate(vis[V_INCOME], o_f(op_p.income), me_p.has_sync_income ? o_f(me_p.synced_income) : o_none()),
                    gate(vis[V_LIVES], o_i(op_p.lives), me_p.has_sync_lives ? o_i(me_p.synced_lives) : o_none()),
                    op_powers ? op_powers : o_none(),
                    vis[V_LOADOUT] == VIS_HIDDEN ? o_none() : loadout_towers(op_p),
                    vis[V_LOADOUT] == VIS_HIDDEN ? o_none() : limited_towers(op_p)});
    if (!opponent) {
        Py_DECREF(me);
        return nullptr;
    }

    bool show_health = vis[V_HEALTH] != VIS_HIDDEN;
    PyObject* my_towers = tower_views(s, player, true, true, &why);
    if (!my_towers) {
        Py_DECREF(opponent);
        return not_native(me);
    }
    std::vector<PyObject*> items;
    PyObject* my_incoming;
    if (vis[V_SEND_QUEUE] == VIS_HIDDEN) {
        my_incoming = o_none();
    } else {
        queue_views(s, player, items);
        my_incoming = tup(items);
    }
    PyObject* my_board = board(s, player, my_towers, bloon_views(s, player, show_health), collectable_views(s, player),
                               my_incoming);
    PyObject* op_towers;
    if (vis[V_TOWERS] == VIS_HIDDEN) {
        op_towers = o_none();
    } else {
        op_towers = tower_views(s, opp, false, vis[V_TARGETING] != VIS_HIDDEN, &why);
        if (!op_towers) {
            Py_XDECREF(my_board);
            Py_DECREF(opponent);
            return not_native(me);
        }
    }
    queue_views(s, opp, items);
    in_flight_views(s, player, items);
    PyObject* op_incoming = tup(items);
    PyObject* opp_board = board(s, opp, op_towers,
                                vis[V_BLOONS] == VIS_HIDDEN ? o_none() : bloon_views(s, opp, show_health),
                                vis[V_COLLECTABLES] == VIS_HIDDEN ? o_none() : collectable_views(s, opp), op_incoming);

    const RoundState& rs = s.round;
    bool has_pending = false;
    double pend = 0.0;
    for (auto& t : rs.timers) {
        if (t.round <= rs.current) continue;
        double v = t.threshold - t.elapsed;
        if (!has_pending || v < pend) pend = v;  // min(): the first minimum
        has_pending = true;
    }
    PyObject* phase;
    if (s.result.set) phase = g_obs.ph_over;
    else if (rs.current == 0) phase = g_obs.ph_pre;
    else if (s.sides[(size_t)player].round.active && !s.sides[(size_t)player].round.has_completed_at) phase = g_obs.ph_round;
    else phase = g_obs.ph_between;

    return mk(OC_OBS, {o_i(player), o_i(s.tick), o_f(me_p.game_time), o_i(rs.current), o_ref(phase),
                       has_pending ? o_f(py_max0(pend)) : o_none(),
                       o_f(py_max0(s.data->rules.give_cash_timer - me_p.income_timer)), me, opponent, my_board,
                       opp_board, send_menu(s, player), visible_events(s, player, mask, since, pre_ev),
                       own_results(s, player, since, pre_res), o_b(s.result.set),
                       (s.result.set && s.result.has_winner) ? o_i(s.result.winner) : o_none(),
                       own_field_sends(s, player, since, pre_sends)});
}

// (tick, round, result | None, (lives0, lives1), (cash0, cash1), (income0, income1), rejected): result =
// (winner | None, reason, tick, round); rejected = the Sim's new action results not accepted (the caller adds the
// mirror's)
PyObject* obs_outcome(const State& s) {
    PyObject* res;
    if (s.result.set) {
        res = Py_BuildValue("(NOLL)", s.result.has_winner ? o_i(s.result.winner) : o_none(), pystr(s.result.reason),
                            s.result.tick, s.result.round);
    } else {
        res = o_none();
    }
    if (!res) return nullptr;
    i64 rejected = 0;
    for (auto& r : s.new_results) rejected += !r.accepted;
    const Player& a = s.players[0];
    const Player& b = s.players[1];
    return Py_BuildValue("(LLN(LL)(dd)(dd)L)", s.tick, s.round.current, res, a.lives, b.lives, a.cash, b.cash,
                         a.income, b.income, rejected);
}

}  // namespace fs
