// Stage 2: tower lifecycle (engine.towers): the TOWERS phase, firing sequences, the round-start reseed; the stage-2
// interned keys.
//
// Ports of engine.towers, engine.weapons, engine.targeting, engine.projectiles, engine.tasks (core handlers) and
// engine.damage, statement by statement, split over fs_targeting / fs_tasks / fs_projectiles / fs_weapons /
// fs_towers (declarations: fs_decl.h). Python scalar code runs in double with f32() where the reference rounds;
// numpy float32 array code runs in float. Only what the support check accepts is reachable (bloonsim/fast/static.py
// compiles the specs and refuses what is not ported).
#include "fs_decl.h"

namespace fs {

namespace K2 {
int radius, collision, on_hit, on_term, dmg_type, dmg_types, only_target, ignore_status, filter, underground_ok,
    lifetime, terminate_on_zero, remove_on_round_end, grows_on_round_end, term_tasks_only_at_zero,
    terminate_on_tower_removed, only_past_cutoff, weapon_slot, mv, cutoff, hid, payload_fired;
int has_aura, seq_groups, seq_pos, rotation_deg, can_rotate, facing, spotter, rounds_since_shot, can_target_camo;
int damage_by_tower, pops_by_tower;
int tower_rng_without_tower, tower_rng_detail;
int First, Last, Close, AnyInRange, Strong, Any, ManualActive, ManualPassive, Arc, None_, Submerged;
int k_tower, k_subtower, k_aircraft, k_power, Forward;
int Ice, Piercing;
int rot_game, sprite_rot, aim_dir, wpos, fdir, hand_aimed;
int sold, gone_tower, weapon_detached;
int disabled_tasks;
}  // namespace K2

void init_keys2() {
    using namespace K2;
#define I(v, s) v = intern(s);
    I(radius, "radius") I(collision, "collision") I(on_hit, "on_hit") I(on_term, "on_term") I(dmg_type, "dmg_type")
    I(dmg_types, "dmg_types") I(only_target, "only_target") I(ignore_status, "ignore_status") I(filter, "filter")
    I(underground_ok, "underground_ok") I(lifetime, "lifetime") I(terminate_on_zero, "terminate_on_zero")
    I(remove_on_round_end, "remove_on_round_end") I(grows_on_round_end, "grows_on_round_end")
    I(term_tasks_only_at_zero, "term_tasks_only_at_zero") I(terminate_on_tower_removed, "terminate_on_tower_removed")
    I(only_past_cutoff, "only_past_cutoff") I(weapon_slot, "weapon_slot") I(mv, "mv") I(cutoff, "cutoff")
    I(hid, "hid") I(payload_fired, "payload_fired")
    I(has_aura, "has_aura") I(seq_groups, "seq_groups") I(seq_pos, "seq_pos") I(rotation_deg, "rotation_deg")
    I(can_rotate, "can_rotate") I(facing, "facing") I(spotter, "spotter") I(rounds_since_shot, "rounds_since_shot")
    I(can_target_camo, "can_target_camo")
    I(damage_by_tower, "damage_by_tower") I(pops_by_tower, "pops_by_tower")
    I(tower_rng_without_tower, "tower_rng_without_tower")
    I(tower_rng_detail, "random draw requested by a task without a tower")
    I(First, "First") I(Last, "Last") I(Close, "Close") I(AnyInRange, "AnyInRange") I(Strong, "Strong") I(Any, "Any")
    I(ManualActive, "ManualActive") I(ManualPassive, "ManualPassive") I(Arc, "Arc") I(None_, "None")
    I(Submerged, "Submerged")
    I(k_tower, "tower") I(k_subtower, "subtower") I(k_aircraft, "aircraft") I(k_power, "power") I(Forward, "Forward")
    I(Ice, "Ice") I(Piercing, "Piercing")
    I(rot_game, "rot_game") I(sprite_rot, "sprite_rot") I(aim_dir, "aim_dir") I(wpos, "wpos") I(fdir, "fdir")
    I(hand_aimed, "hand_aimed")
    I(sold, "sold") I(gone_tower, "gone_tower") I(weapon_detached, "weapon_detached")
    I(disabled_tasks, "disabled_tasks")
#undef I
}

const TowerSpec& spec_of(const State& s, const Tower& t) { return *s.data->specs[t.spec]; }

// ------------------------------------------------------------------------------------------------------------
// TOWERS phase (engine.towers.process_towers)
// ------------------------------------------------------------------------------------------------------------

// engine.towers.run_weapon_slots (CBaseTower::Process @0x1002b2658 weapon loop): `run(slot)` is one ProcessWeapon,
// 1 fired, 0 not, -1 the tower is gone (stop). A FiringSequence group's index advances after its slot ran when it
// fired, its enabled flag (+0x48, read before the call) was clear, or it is out of ammo (0x1002b2778-0x1002b27f0)
void run_weapon_slots(Tower& t, const TowerSpec& ts, std::vector<i64>& res, int (*run_fn)(void*, i64), void* arg) {
    auto run = [&](i64 s) { return run_fn(arg, s); };
    runnable_slots_into(t, ts, res);
    if (!ts.fires_in_sequence) {
        for (i64 s : res)
            if (run(s) < 0) return;
        return;
    }
    size_t ng = ts.firing_sequence.size();
    for (size_t g = 0; g < ng; g++) {
        const auto& grp = ts.firing_sequence[g];
        if (grp.empty()) continue;
        i64 n = (i64)grp.size();
        i64 p = dget(t.flags, K2::seq_pos)->l[g].i;
        i64 s = grp[(size_t)(((p % n) + n) % n)];
        if (s < 0 || s >= (i64)t.weapons.size() || !t.weapons[(size_t)s].present) continue;
        bool enabled = slot_enabled(t, s);
        int fired = run(s);
        if (fired < 0) return;
        const WeaponSt& ws = t.weapons[(size_t)s];
        if (fired || !enabled || (ws.has_ammo && ws.ammo <= 0))
            dget_mut(t.flags, K2::seq_pos)->l[g] = Val::in((((p % n) + n) % n + 1) % n);
    }
    for (i64 s : res)
        if (run(s) < 0) return;
}

// [C4a] into a caller's (scratch) vector: every slot with a weapon (no FiresWeaponsInSequence), else the
// ManuallyFired slots (run after the groups); keeps flags["seq_groups"] / ["seq_pos"] in step with the spec
void runnable_slots_into(Tower& t, const TowerSpec& ts, std::vector<i64>& res) {
    res.clear();
    if (!ts.fires_in_sequence) {
        for (auto& ws : t.weapons)
            if (ws.present) res.push_back(ws.slot);
        if (t.flag_seq_groups) {  // [C9-3] the dict scan only while the key may be present
            dpop(t.flags, K2::seq_groups);
            t.flag_seq_groups = false;
        }
        return;
    }
    std::vector<i64> slots;
    for (auto& ws : t.weapons)
        if (ws.present) slots.push_back(ws.slot);
    const Val* cur = dget(t.flags, K2::seq_groups);
    // [C4a] flags["seq_groups"] already the spec's list of int tuples (the common case): nothing to rebuild
    bool same = cur && cur->t == Val::LIST && cur->l.size() == ts.firing_sequence.size();
    for (size_t g = 0; same && g < ts.firing_sequence.size(); g++) {
        const Val& gi = cur->l[g];
        const auto& sg = ts.firing_sequence[g];
        same = gi.t == Val::TUPLE && gi.l.size() == sg.size();
        for (size_t q = 0; same && q < sg.size(); q++) same = gi.l[q].t == Val::INT && gi.l[q].i == sg[q];
    }
    if (!same) {
        std::vector<Val> groups;
        for (auto& g : ts.firing_sequence) groups.push_back(Val::int_tuple(g));
        Val gv = Val::list(groups);
        if (!cur || !val_eq(*cur, gv)) {
            dset(t.flags, K2::seq_groups, gv);
            t.flag_seq_groups = true;  // [C9-3]
            std::vector<Val> z(groups.size(), Val::in(0));
            dset(t.flags, K2::seq_pos, Val::list(std::move(z)));
        }
    }
    for (i64 s : slots) {
        const WeaponSpec* w = ts.weapon(s);
        if (w && w->manually_fired) res.push_back(s);
    }
}

// [C10-5] `slots`: process_towers' buffer for the runnable slots (one scratch lease per phase instead of one per tower;
// runnable_slots_into clears it, and nothing but this call writes it while the slots run: process_tower is called only
// from the process_towers loop, and nested scratch users lease their own vectors)
FS_SPLIT static void process_tower(Ctx& c, Side& side, Tower& t, std::vector<i64>& slots) {
    if (!t.enabled) {  // [redeploy] CBaseTower::Process: nothing while disabled; the CreateTower task's countdown runs
        sub_tick_round_lifetime(side, t);
        return;
    }
    if (!sub_tick_lifetime(c, side, t)) return;  // package 7 tick_lifetime (fs_subtowers.cpp): removed, `t` is gone
    recombine_if_dirty(c, side, t);  // fs_modifiers.cpp (Village auras)
    // [pw-sabotage] CBaseTower::ProcessWeapon 0x1002b2ddb: no weapon Process while not functionally enabled
    // (ProcessWeapon returns 0; the sequence loop still runs)
    bool functional = t.mods.empty() || functionally_enabled(t);
    const TowerSpec& ts = spec_of(c.s, t);
    TowerReads tr;  // [C9-3] flags["facing"] once per tower (fs_weapons.cpp TowerReads: no slot writes it)
    tr.facing = val_num(dget(t.flags, K2::facing), 0.0);
    struct Arg {
        Ctx& c;
        Side& side;
        Tower& t;
        const TowerSpec& ts;
        TowerReads& tr;
        bool functional;
    } arg{c, side, t, ts, tr, functional};
    draw_weapon_sprites(side, t, ts);
    run_weapon_slots(t, ts, slots, [](void* p, i64 slot) -> int {
        Arg& a = *(Arg*)p;
        if (!a.functional || slot < 0 || slot >= (i64)a.t.weapons.size()) return 0;
        WeaponSt& ws = a.t.weapons[(size_t)slot];
        const WeaponSpec* w = a.ts.weapon(slot);
        if (!ws.present || !w) return 0;
        return process_weapon(a.c, a.side, a.t, ws, *w, &a.tr) ? 1 : 0;
    }, &arg);
}

void process_towers(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    // [C4b] repeated weapon scans answered from the memo while no task ran (fs_targeting.cpp select_target)
    struct MemoScope {
        Ctx& c;
        explicit MemoScope(Ctx& cc) : c(cc) {
            c.scan_memo_on = true;
            c.memo.valid = false;
        }
        ~MemoScope() {
            c.scan_memo_on = false;
            c.memo.valid = false;
        }
    } memo_scope(c);
    Scratch<i64> ids_s;  // [C4a] reused buffer
    std::vector<i64>& ids = *ids_s;
    for (auto& t : side.towers) ids.push_back(t.id);
    Scratch<i64> slots_s;  // [C10-5] process_tower's runnable-slot buffer, one lease for the phase
    // [C10-5] side.tower(id) through a position hint: tower ids are unique in a side (the reference's dict keys), so
    // the tower at the hinted position with that id is the one the linear search returns; the ids were collected in
    // deque order, so the next tower sits one past the last one found unless the deque changed (then the search)
    size_t pos = 0;
    auto tower_at = [&](i64 id) -> Tower* {
        if (pos < side.towers.size() && side.towers[pos].id == id) return &side.towers[pos];
        for (size_t k = 0; k < side.towers.size(); k++)
            if (side.towers[k].id == id) {
                pos = k;
                return &side.towers[k];
            }
        return nullptr;
    };
    for (i64 id : ids) {
        Tower* t = tower_at(id);
        if (!t) continue;
        if (t->kind == K2::k_aircraft || t->kind == K2::k_power || sub_pending(*t)) {  // [pkg7] pending_add
            pos++;
            continue;
        }
        process_tower(c, side, *t, *slots_s);
        // [verify2] CTowerManager::Process 0x10016dede: a tower flagged for removal (SellTower: flags["sold"]) still
        // ran its Process this tick, then CTowerRemovedEvent and removal ([C3] fs_actions.cpp remove_tower)
        t = tower_at(id);
        pos++;
        if (t) {
            const Val* sold = dget(t->flags, K2::sold);
            if (sold && sold->truthy()) remove_tower(c, side, id);
        }
    }
    sub_join_pending(c, side);  // [pkg7] CreateTower towers join after the loop, then the draw sort (fs_subtowers.cpp)
}

// ------------------------------------------------------------------------------------------------------------
// round start reseed, Monkey Town
// ------------------------------------------------------------------------------------------------------------

// engine.towers.reseed_all_towers (rng.tower_reseed_states). [tv2-engineer] CreateTower sub-towers are not in the
// +0x128 list: a child whose kind is "subtower" takes no step (it is reseeded as a tower of the vector)
void reseed_all_towers_impl(State& s) {
    std::vector<int> order;
    order.push_back((int)s.host_slot);
    for (int i = 0; i < (int)s.sides.size(); i++)
        if (i != (int)s.host_slot) order.push_back(i);
    i64 x = 1;
    for (int si : order) {
        Side& side = s.sides[si];
        if (si == s.sh_slot && !(s.sh_off && s.sh_static)) {
            // [C10-1] the shadowed slot S: its frozen towers are not S's two-field towers. S guest: its draws come
            // after the defender's, skip them. S host: advance the sequence by S's draw count, from the reference in
            // step with it, else (off the reference) only when S's count provably equals the frozen field's
            // (sh_static: the loop below runs on S's frozen towers), else the defender's seeds are unknown
            if (si != (int)s.host_slot) continue;
            i64 n = 0;
            if (!s.sh_off && s.sh_cur >= 0) n = s.sh_ref->draws[(size_t)s.sh_cur];
            else if (!s.sides[(size_t)(1 - si)].towers.empty()) s.shadow_mark(SB_RESEED);
            for (i64 k = 0; k < n; k++) {
                x = lehmer_next(x);
                if (x < 2) x = 1;
            }
            continue;
        }
        i64 draws = 0;  // [C10-1] the reference records S's count
        for (auto& t : side.towers) {
            if (t.kind != K2::k_tower && t.kind != K2::k_subtower) continue;
            x = lehmer_next(x);
            if (x < 2) x = 1;
            t.rng_state = x;
            draws++;
            for (i64 cid : t.children) {
                Tower* ch = side.tower(cid);
                if (ch && ch->kind == K2::k_subtower) continue;
                x = lehmer_next(x);
                if (x < 2) x = 1;
                if (ch && ch->kind != K2::k_tower && ch->kind != K2::k_subtower) ch->rng_state = x;
                draws++;
            }
        }
        if (si == s.ref_slot && !s.ref_rec.draws.empty()) s.ref_rec.draws.back() = draws;
    }
}

// sends.owns_monkey_town (UnknownsConfig.monkey_town_upgrade)
bool owns_monkey_town(const State& s, int player) {
    const Data& d = *s.data;
    for (auto& t : s.sides[player].towers) {
        if (t.type_name != d.mt_type) continue;
        i64 n = 0;
        for (i64 p : t.upgrade_seq) n += p == d.mt_path;
        if (n >= d.mt_tier) return true;
    }
    return false;
}

}  // namespace fs
