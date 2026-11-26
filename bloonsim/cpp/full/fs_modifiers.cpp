// Package 4 (wave 2): the tower modifier stack (engine.modifiers), the TowerModifier task (fire-time handler and the
// live kinds "tower_modifier" / "tower_modifier_round_duration"), Village auras (combine / recombine) and the
// IsFunctionallyEnabled gate (engine.tasks.powers_sabotage). State structs: fs_modifiers.h.
//
// Statement by statement port of bloonsim/engine/modifiers.py; float32 where the reference calls f32(), in the same
// order (x = f32(f32(x * a) + b), int stats truncated after each step). UnknownsConfig defaults only (the support
// check refuses any other config): apply_to_user_tower_default False, power_reactivation "stack",
// boosts_affect_aircraft True, aura_changes_stat_rule "non_identity".
#include "fs_decl.h"

namespace fs {

namespace KM {
int Cooldown, AbilityCooldown, FireDelay, TargetRange, CanTargetCamo, CanPopAllBloons, PoppingPower, Damage, FireCount,
    ProjectileLifetime, ProjectileCutOff, ProjectileSpeed, IsFunctionallyEnabled, CollectableMoney;
}
static int k_Cost, k_CashPerPop, k_task, k_power_expired, k_Include, k_Exclude, k_TowerType,
    k_tower_modifier, k_round_duration, k_power_name, k_empty_str, k_ActiveWeapon, k_TowerMinPath;
static int AURA_CARRY[9];  // constants.AURA_CARRY_STATS, in order

void init_keys_mod() {
    using namespace KM;
#define I(v, s) v = intern(s);
    I(Cooldown, "Cooldown") I(AbilityCooldown, "AbilityCooldown") I(FireDelay, "FireDelay")
    I(TargetRange, "TargetRange") I(CanTargetCamo, "CanTargetCamo") I(CanPopAllBloons, "CanPopAllBloons")
    I(PoppingPower, "PoppingPower") I(Damage, "Damage") I(FireCount, "FireCount")
    I(ProjectileLifetime, "ProjectileLifetime") I(ProjectileCutOff, "ProjectileCutOff")
    I(ProjectileSpeed, "ProjectileSpeed") I(IsFunctionallyEnabled, "IsFunctionallyEnabled")
    I(k_Cost, "Cost") I(k_CashPerPop, "CashPerPop") I(CollectableMoney, "CollectableMoney") I(k_task, "task")
    I(k_power_expired, "power_expired") I(k_Include, "Include") I(k_Exclude, "Exclude") I(k_TowerType, "TowerType")
    I(k_tower_modifier, "tower_modifier") I(k_round_duration, "tower_modifier_round_duration")
    I(k_power_name, "power") I(k_empty_str, "") I(k_ActiveWeapon, "ActiveWeapon") I(k_TowerMinPath, "TowerMinPath")
#undef I
    int carry[9] = {k_Cost, TargetRange, FireDelay, Cooldown, AbilityCooldown, k_CashPerPop, PoppingPower,
                    CanTargetCamo, CanPopAllBloons};
    for (int i = 0; i < 9; i++) AURA_CARRY[i] = carry[i];
}

// ------------------------------------------------------------------------------------------------------------
// stack evaluation (modifiers.apply_stack / apply_flag / effective_value / has_flag / snapshot)
// ------------------------------------------------------------------------------------------------------------

// constants.MODIFIER_INT_STATS
static inline bool is_int_stat(int s) {
    return s == KM::PoppingPower || s == KM::Damage || s == KM::FireCount || s == KM::CollectableMoney;
}

static double apply_stack(const ModList& mods, int stat, double base) {
    double x = base;
    const bool is_int = is_int_stat(stat);
    for (auto& m : mods) {
        const ModPair* p = m->values ? m->values->get(stat) : nullptr;
        if (!p || p->flag) continue;
        // CTowerStatModifier::Calculate*: a and b are float32 fields (modifiers.apply_stack)
        if (is_int) x = (double)py_int(f32(f32(x * f32(p->fa)) + f32(p->fb)));
        else x = f32(f32(x * f32(p->fa)) + f32(p->fb));
    }
    return x;
}

static bool apply_flag(const ModList& mods, int stat, bool base) {
    bool x = base;
    for (auto& m : mods) {
        const ModPair* p = m->values ? m->values->get(stat) : nullptr;
        if (!p) continue;
        if (p->ba) x = p->bb;  // [override, value]: CModifierStack::CalculateCanTargetCamo @0x1002b7bda
    }
    return x;
}

double mod_value(const ModList& mods, int stat, double base) { return mods.empty() ? base : apply_stack(mods, stat, base); }
double snap_value(const ModSnap& s, int stat, double base) { return (!s || s->empty()) ? base : apply_stack(*s, stat, base); }
bool mod_flag(const ModList& mods, int stat, bool base) { return mods.empty() ? base : apply_flag(mods, stat, base); }
bool snap_flag(const ModSnap& s, int stat, bool base) { return (!s || s->empty()) ? base : apply_flag(*s, stat, base); }

// powers_sabotage.functionally_enabled (CModifierStack::CalculateIsFunctionallyEnabled(true)): per modifier with an
// IsFunctionallyEnabled pair [override, value]: x = value if override else x
bool functionally_enabled(const Tower& t) {
    if (t.mods.empty()) return true;
    bool x = true;
    for (auto& m : t.mods) {
        const ModPair* p = m->values ? m->values->get(KM::IsFunctionallyEnabled) : nullptr;
        if (p && p->ba) x = p->bb;
    }
    return x;
}

// modifiers.slot_enabled: CModifierStack::CalculateWeaponSlotEnabled @0x1002b7f1a (the weapon's per-tick +0x48): the
// slot's active byte (+0x10), then per modifier the first ActiveWeapon entry (slot, bool) naming the slot
// (CTowerStatModifier::CalculateWeaponSlotEnabled @0x1002b6b3e); no weapon in the slot -> false
bool slot_enabled(const Tower& t, i64 slot) {
    if (slot < 0 || slot >= (i64)t.weapons.size() || !t.weapons[(size_t)slot].present) return false;
    bool x = t.weapons[(size_t)slot].enabled;
    for (auto& m : t.mods) {
        const ModPair* p = m->values ? m->values->get(k_ActiveWeapon) : nullptr;
        if (!p || (p->a.t != Val::LIST && p->a.t != Val::TUPLE)) continue;
        for (auto& e : p->a.l) {
            if ((e.t != Val::LIST && e.t != Val::TUPLE) || e.l.size() < 2) continue;
            if ((i64)val_num(&e.l[0], -1.0) == slot) {
                x = e.l[1].truthy();
                break;
            }
        }
    }
    return x;
}

// modifiers.snapshot: the stack as CWeapon::Fire copies it (instances are immutable and shared)
ModSnap take_snapshot(const Tower& t) {
    if (t.mods.empty()) return nullptr;
    return std::make_shared<const ModList>(t.mods);
}

// ------------------------------------------------------------------------------------------------------------
// helpers
// ------------------------------------------------------------------------------------------------------------

static inline double d2f(double ax, double ay, double bx, double by) {  // modifiers._d2
    double dx = f32(ax - bx), dy = f32(ay - by);
    return f32(f32(dx * dx) + f32(dy * dy));
}

static inline bool has_i64(const std::vector<i64>& v, i64 x) { return std::find(v.begin(), v.end(), x) != v.end(); }

// modifiers._tower_filter_ok (CTargetingFilter::Filter on a CTowerTargetingFilter): TowerType, and TowerMinPath against
// the level bit 1 << (l2 + 5 l1)
static bool filter_ok(const TowerFilter& f, int type_name, i64 l1 = 0, i64 l2 = 0) {
    if (f.has_inc && !contains(f.inc, type_name)) return false;
    if (f.has_exc && contains(f.exc, type_name)) return false;
    u32 bit = 1u << (u32)(l2 + 5 * l1);
    if (f.has_mp_inc && !(f.mp_inc & bit)) return false;
    if (f.has_mp_exc && (f.mp_exc & bit)) return false;
    return true;
}

// modifiers.tower_levels: the path levels (+0x190, +0x1a0)
static inline void tower_levels(const Tower& t, i64* l1, i64* l2) {
    *l1 = 0;
    *l2 = 0;
    for (i64 p : t.upgrade_seq) (p == 0 ? *l1 : *l2) += 1;
}

static bool filter_ok(const TowerFilter& f, const Tower& t) {
    i64 l1, l2;
    tower_levels(t, &l1, &l2);
    return filter_ok(f, t.type_name, l1, l2);
}

static void insert_mod(Tower& t, ModRef m) {  // modifiers._insert: append, stable sort by (level, insertion id)
    t.mods.push_back(std::move(m));
    std::stable_sort(t.mods.begin(), t.mods.end(), [](const ModRef& a, const ModRef& b) {
        if (a->level != b->level) return a->level < b->level;
        return a->iid < b->iid;
    });
}

static void erase_iid(Tower& t, i64 iid) {
    t.mods.erase(std::remove_if(t.mods.begin(), t.mods.end(), [iid](const ModRef& m) { return m->iid == iid; }),
                 t.mods.end());
}

static void mark_all_dirty(Side& side) {
    for (auto& t : side.towers) t.modifiers_dirty = true;
}

// modifiers._source_valid
static bool source_valid(Side& side, const ModTask& m) {
    if (!m.has_src) return true;
    Tower* s = side.tower(m.source_tower);
    if (!s) return false;
    if (m.term_upg && (i64)s->upgrade_seq.size() != m.created_upgrades) return false;
    if (m.term_tgt && s->targeting != m.created_targeting) return false;
    return true;
}

// modifiers.live_auras: alive, valid aura tasks in task (creation) order, then the pending ones
static std::vector<Task*> live_auras(Side& side) {
    std::vector<Task*> out;
    auto one = [&](Task& t) {
        if (t.kind == TK_TOWER_MODIFIER && t.alive && t.m->is_aura && source_valid(side, *t.m)) out.push_back(&t);
    };
    for (auto& t : side.tasks) one(t);
    for (auto& t : side.pending_tasks) one(t);
    return out;
}

static bool values_eq(const ModValues& a, const ModValues& b) {  // dict == of {stat: (a, b)}
    if (a.pairs.size() != b.pairs.size()) return false;
    for (auto& p : a.pairs) {
        const ModPair* q = b.get(p.stat);
        if (!q || !val_eq(p.a, q->a) || !val_eq(p.b, q->b)) return false;
    }
    return true;
}

// ------------------------------------------------------------------------------------------------------------
// live modifier tasks (modifiers.end_modifier_task / _add_to_tower / _targets_in_range)
// ------------------------------------------------------------------------------------------------------------

static void on_stack_changed(Ctx& c, Side& side, Tower& tower);

// modifiers._iter_live(side, "tower_modifier"): alive tasks, then the pending ones (a snapshot list)
static std::vector<Task*> live_modtasks(Side& side) {
    std::vector<Task*> out;
    for (auto& t : side.tasks)
        if (t.kind == TK_TOWER_MODIFIER && t.alive) out.push_back(&t);
    for (auto& t : side.pending_tasks)
        if (t.kind == TK_TOWER_MODIFIER && t.alive) out.push_back(&t);
    return out;
}

static void end_modifier_task(Ctx& c, Side& side, Task& task) {
    if (!task.alive) return;
    task.alive = false;
    ModTask& m = *task.m;
    if (m.is_aura) {
        mark_all_dirty(side);
        Tower* src = m.has_src ? side.tower(m.source_tower) : nullptr;
        if (src) {
            bool other = false;
            for (Task* a : live_auras(side))
                if (a->m->has_src && a->m->source_tower == src->id) { other = true; break; }
            if (!other) dpop(src->flags, K2::has_aura);
        }
        return;
    }
    // RemoveAllModifiers @0x100399182: per tower, its entries removed, then CTowerModifierApplied (on_stack_changed)
    std::vector<std::pair<i64, i64>> targets = m.targets;
    for (auto& tg : targets) {
        Tower* t = side.tower(tg.first);
        if (!t) continue;
        erase_iid(*t, tg.second);
        on_stack_changed(c, side, *t);
    }
    if (m.power >= 0) {
        Dict data;
        data.push_back(KV{K::power, Val::st(m.power)});
        data.push_back(KV{k_task, Val::in(m.id)});
        c.emit(k_power_expired, (int)m.owner_player, (int)side.index, std::move(data));
    }
}

// engine.towers._end_upgrade_modifiers: CApplyTowerModifierTask::HandleEvent(CTowerUpgradedEvent) @0x100399142, the
// event sent by CTowerManager::UpgradeTower after ApplyUpgrade: every TowerModifier task of the upgraded user tower with
// TerminateOnUserUpgrade (+0x259) removes its modifiers and terminates at once; live tasks first, then pending ones
void end_upgrade_modifiers(Ctx& c, Side& side, i64 tower_id) {
    auto one = [&](Task& k) {
        if (k.kind != TK_TOWER_MODIFIER || !k.alive) return;
        const ModTask& m = *k.m;
        if (m.has_src && m.source_tower == tower_id && m.term_upg) end_modifier_task(c, side, k);
    };
    for (auto& k : side.tasks) one(k);
    for (auto& k : side.pending_tasks) one(k);
}

// CApplyTowerModifierTask::AddModifier @0x100398be8: clear the level first if ReplacesPriorityLevel or not Stackable (a
// power's own entries are kept: power_reactivation "stack"); add with a fresh global insertion id; then
// CTowerModifierApplied for the tower (on_stack_changed)
// flag: FireSubTasks, CTowerModifierApplied and the NumPersists count down (false from the moved handler: move_tower's
// event flag is 0)
static void add_to_tower(Ctx& c, Side& side, ModTask& m, Tower& t, bool flag = true) {
    if (m.persists == 0) return;  // NumPersists used up
    if (m.replaces_level || !m.stackable) {
        i64 lv = m.level;
        t.mods.erase(std::remove_if(t.mods.begin(), t.mods.end(), [lv](const ModRef& x) { return x->level == lv; }),
                     t.mods.end());
    }
    auto mi = std::make_shared<ModInst>();
    mi->iid = c.s.new_id();
    mi->level = m.level;
    mi->source = "task:" + str_of(m.source_name) + ":#" + std::to_string(m.id);
    mi->values = m.values;
    mi->term_upg = m.term_upg;
    mi->term_tgt = m.term_tgt;
    mi->has_task = true;
    mi->task_id = m.id;
    i64 iid = mi->iid;
    insert_mod(t, std::move(mi));
    m.targets.emplace_back(t.id, iid);
    if (!flag) return;
    on_stack_changed(c, side, t);
    if (m.persists > 0) m.persists -= 1;
}

// CApplyTowerModifierTask::RemoveModifiers @0x100399520: the task's entries leave the tower (and its map), then
// CTowerModifierApplied for the tower
static void remove_from_tower(Ctx& c, Side& side, ModTask& m, Tower& t) {
    std::vector<i64> iids;
    for (auto& tg : m.targets)
        if (tg.first == t.id) iids.push_back(tg.second);
    if (iids.empty()) return;
    i64 tid = t.id;
    m.targets.erase(std::remove_if(m.targets.begin(), m.targets.end(),
                                   [tid](const std::pair<i64, i64>& p) { return p.first == tid; }),
                    m.targets.end());
    t.mods.erase(std::remove_if(t.mods.begin(), t.mods.end(), [&](const ModRef& x) { return has_i64(iids, x->iid); }),
                 t.mods.end());
    on_stack_changed(c, side, t);
}

// modifiers._range_now: Mod.TargetRange(Range) of the user tower's stack (the raw Range without one)
static double range_now_of(Side& side, const ModTask& m) {
    Tower* src = m.has_src ? side.tower(m.source_tower) : nullptr;
    double r = f32(m.range);
    if (m.use_range_modifier && src) r = mod_value(src->mods, KM::TargetRange, r);
    return r;
}

// CApplyTowerModifierTask::IsInRange @0x1003993b4 (modifiers._is_in_range)
static bool is_in_range(const ModTask& m, const Tower& t) {
    if (m.apply_to_user && m.has_src && t.id == m.source_tower) return true;
    double r = f32(m.range_now);
    return d2f(t.x, t.y, m.ox, m.oy) <= f32(r * r);
}

// modifiers._user_enabled: no user tower, or its CalculateIsFunctionallyEnabled
static bool user_enabled(Side& side, const ModTask& m) {
    Tower* src = m.has_src ? side.tower(m.source_tower) : nullptr;
    return !src || functionally_enabled(*src);
}

// modifiers.on_tower_spawned: CApplyTowerModifierTask::HandleEvent(CTowerSpawnedEvent) @0x10039931e (CTowerManager::Add)
void on_tower_spawned(Ctx& c, Side& side, i64 tower_id) {
    Tower* tw = side.tower(tower_id);
    if (!tw) return;
    const Tower* at = tw;
    if (tw->kind == K2::k_aircraft && tw->has_parent) {
        const Tower* p = side.tower(tw->parent_id);
        if (p) at = p;
    }
    for (Task* k : live_modtasks(side)) {
        ModTask& m = *k->m;
        if (m.is_aura || !m.modify_new || (m.has_src && m.source_tower == tower_id) || !user_enabled(side, m)) continue;
        if (!is_in_range(m, *at) || !filter_ok(m.flt, *tw)) continue;
        remove_from_tower(c, side, m, *tw);
        add_to_tower(c, side, m, *tw);
    }
}

// modifiers.on_tower_moved: CApplyTowerModifierTask::HandleEvent(CTowerMovedEvent) @0x100399746 (ModifyMovingTowers)
void on_tower_moved(Ctx& c, Side& side, i64 tower_id) {
    Tower* tw = side.tower(tower_id);
    if (!tw) return;
    for (Task* k : live_modtasks(side)) {
        ModTask& m = *k->m;
        if (m.is_aura || !m.modify_moving || (m.has_src && m.source_tower == tower_id) || !user_enabled(side, m)) continue;
        if (is_in_range(m, *tw) && filter_ok(m.flt, *tw)) {
            bool have = false;
            for (auto& tg : m.targets)
                if (tg.first == tower_id) { have = true; break; }
            if (!have) add_to_tower(c, side, m, *tw, false);  // move_tower's event flag 0
        } else {
            remove_from_tower(c, side, m, *tw);
        }
    }
}

// modifiers.on_tower_removed: CApplyTowerModifierTask::HandleEvent(CTowerRemovedEvent) @0x100399660 (the tower is
// already out of side.towers)
void on_tower_removed(Ctx& c, Side& side, i64 tower_id) {
    for (Task* k : live_modtasks(side)) {
        ModTask& m = *k->m;
        if (m.has_src && m.source_tower == tower_id) {
            end_modifier_task(c, side, *k);
            continue;
        }
        if (m.is_aura) continue;
        bool had = !m.targets.empty();
        m.targets.erase(std::remove_if(m.targets.begin(), m.targets.end(),
                                       [tower_id](const std::pair<i64, i64>& p) { return p.first == tower_id; }),
                        m.targets.end());
        if (had && m.targets.empty() && m.target_is_wto) end_modifier_task(c, side, *k);
    }
}

// modifiers.on_stack_changed: CApplyTowerModifierTask::HandleEvent(CTowerModifierApplied) @0x100399848
static void on_stack_changed(Ctx& c, Side& side, Tower& tower) {
    i64 tid = tower.id;
    for (Task* k : live_modtasks(side)) {
        ModTask& m = *k->m;
        if (m.is_aura || !m.has_src || m.source_tower != tid || !user_enabled(side, m)) continue;
        double old = f32(m.range_now), nw = range_now_of(side, m);
        m.range_now = nw;
        if (nw > old) {
            std::vector<i64> have;
            for (auto& tg : m.targets) have.push_back(tg.first);
            double r2 = f32(nw * nw);
            std::vector<i64> ids;
            for (auto& t : side.towers) {
                if (t.kind == K2::k_aircraft || t.kind == K2::k_power) continue;  // modifiers._candidate_towers
                if (t.id == tid || has_i64(have, t.id) || !(d2f(t.x, t.y, m.ox, m.oy) < r2)) continue;
                if (filter_ok(m.flt, t)) ids.push_back(t.id);
            }
            for (i64 id : ids)
                if (Tower* t = side.tower(id)) add_to_tower(c, side, m, *t);
        } else if (nw < old) {
            std::vector<i64> ids;
            for (auto& tg : m.targets)
                if (!has_i64(ids, tg.first)) ids.push_back(tg.first);
            for (i64 id : ids) {
                Tower* t = side.tower(id);
                if (t && !is_in_range(m, *t)) remove_from_tower(c, side, m, *t);
            }
        }
    }
}

// CTowerManager::GetTowersInRange (strict d^2 < r^2) plus each accepted tower's aircraft children (unfiltered);
// ApplyToUserTower adds the user tower first (unfiltered). Tower ids.
static std::vector<i64> targets_in_range(Side& side, const ModTask& m) {
    Tower* src = m.has_src ? side.tower(m.source_tower) : nullptr;
    double r = range_now_of(side, m);
    double r2 = f32(r * r);
    std::vector<i64> out;
    auto take = [&](const Tower& t, bool filtered) {
        if (has_i64(out, t.id)) return;
        if (filtered && !filter_ok(m.flt, t)) return;
        out.push_back(t.id);
    };
    if (src && m.apply_to_user) take(*src, false);
    i64 src_id = src ? src->id : 0;
    bool has_src = src != nullptr;
    for (auto& t : side.towers) {
        if (t.kind == K2::k_aircraft || t.kind == K2::k_power) continue;
        if (has_src && t.id == src_id) continue;
        if (!(d2f(t.x, t.y, m.ox, m.oy) < r2) || !filter_ok(m.flt, t)) continue;
        take(t, true);
        for (i64 cid : t.children) {
            Tower* ch = side.tower(cid);
            if (!ch || ch->kind != K2::k_aircraft) continue;
            take(*ch, false);  // UnknownsConfig.boosts_affect_aircraft (True)
        }
    }
    return out;
}

// powers_sabotage._in_range_inclusive (CApplyTowerModifierTask::IsInRange)
static bool in_range_inclusive(const ModTask& m, const Tower& t) {
    double r = f32(m.range);
    return d2f(t.x, t.y, m.ox, m.oy) <= f32(r * r) && filter_ok(m.flt, t);
}

// powers_sabotage.on_modifier_task_process (a tower-sourced task): the source's IsFunctionallyEnabled transition
// (disabled -> remove the task's modifiers, each tower's CTowerModifierApplied; re-enabled -> FireAt again at the
// task's point; an aura is re-combined)
static void on_modifier_task_process(Ctx& c, Side& side, ModTask& m) {
    Tower* src = side.tower(m.source_tower);
    if (!src) return;
    bool en = functionally_enabled(*src);
    if (en == m.src_enabled) return;
    m.src_enabled = en;
    if (m.is_aura) {
        mark_all_dirty(side);
        return;
    }
    if (!en) {
        std::vector<std::pair<i64, i64>> targets;
        targets.swap(m.targets);
        for (auto& tg : targets) {
            Tower* t = side.tower(tg.first);
            if (!t) continue;
            erase_iid(*t, tg.second);
            on_stack_changed(c, side, *t);
        }
    } else {
        m.range_now = range_now_of(side, m);
        for (i64 id : targets_in_range(side, m)) add_to_tower(c, side, m, *side.tower(id));
    }
}

// modifiers.process_tower_modifier_task (live kind "tower_modifier")
void process_tower_modifier_task(Ctx& c, Side& side, Task& task) {
    ModTask& m = *task.m;
    if (!source_valid(side, m)) {
        end_modifier_task(c, side, task);
        return;
    }
    if (m.has_src) on_modifier_task_process(c, side, m);
    if (m.is_aura || !m.has_duration) return;
    m.elapsed = f32(m.elapsed + DT);
    if (m.elapsed >= m.duration) end_modifier_task(c, side, task);
}

// powers_economy.live_round_duration (CApplyTowerModifierTask::Process 0x10039a40e-0x10039a456)
void process_round_duration(Ctx& c, Side& side, Task& task) {
    RoundDurTask& st = *task.rd;
    Task* mt = nullptr;
    for (auto& t : side.tasks)
        if (t.id() == st.modifier_task) { mt = &t; break; }
    if (!mt)
        for (auto& t : side.pending_tasks)
            if (t.id() == st.modifier_task) { mt = &t; break; }
    if (!mt || !mt->alive) {
        task.alive = false;
        return;
    }
    if (st.end_round > 0 && side.round.round >= st.end_round) {
        if (mt->kind == TK_TOWER_MODIFIER) end_modifier_task(c, side, *mt);
        task.alive = false;
    }
}

// ------------------------------------------------------------------------------------------------------------
// firing a TowerModifier task (modifiers.fire_tower_modifier, CApplyTowerModifierTask::FireAt @0x100399e68)
// ------------------------------------------------------------------------------------------------------------

void fire_tower_modifier(Ctx& c, const TaskNode& n, TCtx& t) {
    Side& side = *t.side;
    const ModNodeSpec& s = *n.mod;
    Tower* src = tctx_tower(t);
    if (src && src->kind == K2::k_power) src = nullptr;
    Task task;
    task.kind = TK_TOWER_MODIFIER;
    task.m.make();
    ModTask& m = *task.m;
    m.id = c.s.new_id();
    m.owner_player = t.owner_player;
    // source_name = power or (src.type_name if src else "power"); [package 8] the power name from extra["power"]
    m.source_name = t.power >= 0 ? t.power : (src ? src->type_name : k_power_name);
    m.has_src = src != nullptr;
    m.source_tower = src ? src->id : 0;
    m.level = s.level;
    m.values = s.values;
    m.range = s.range;
    double ox = t.ox, oy = t.oy;
    if (s.target_is_wto && t.has_tp) {
        ox = t.tpx;
        oy = t.tpy;
    } else if (src && t.ox == 0.0 && t.oy == 0.0) {
        ox = src->x;
        oy = src->y;
    }
    m.ox = ox;
    m.oy = oy;
    m.origin = Val::tuple({Val::fl(ox), Val::fl(oy)});
    m.has_duration = s.has_duration;
    m.duration = s.duration;
    m.is_aura = !s.has_duration && s.level == 0 && src != nullptr;  // constants.AURA_PRIORITY_LEVEL
    // [WS9] FireAt 0x10039a1a8-0x10039a1c3 always scales Range by the source's Mod.TargetRange
    m.use_range_modifier = true;
    m.replaces_level = s.replaces_level;
    m.stackable = s.stackable;
    m.term_upg = s.term_upg;
    m.term_tgt = s.term_tgt;
    m.modify_new = s.modify_new;
    m.apply_to_user = s.apply_to_user;
    m.modify_moving = s.modify_moving;
    m.target_is_wto = s.target_is_wto;
    m.persists = s.persists;
    m.tower_filter = s.tower_filter;
    m.flt = s.flt;
    m.has_slot = t.has_slot;
    m.weapon_slot = t.weapon_slot;
    m.task_path.assign(t.path.begin(), t.path.end());
    m.created_upgrades = src ? (i64)src->upgrade_seq.size() : 0;
    m.created_targeting = src ? src->targeting : k_empty_str;
    m.power = t.power;  // [package 8] extra["power"] (-1 = None)
    m.range_now = range_now_of(side, m);  // FireAt +0x3f0 (0x10039a1a8)
    if (m.is_aura) {
        for (Task* ot : live_auras(side)) {
            ModTask& o = *ot->m;
            if (o.has_src && o.source_tower == src->id && o.has_slot == m.has_slot &&
                (!o.has_slot || o.weapon_slot == m.weapon_slot) && o.task_path == m.task_path) {
                if (o.created_upgrades == m.created_upgrades && values_eq(*o.values, *m.values))
                    return;  // already active (the aura weapon fired again)
                end_modifier_task(c, side, *ot);
            }
        }
        i64 sid = src->id;
        add_live_task(c, side, std::move(task));
        dset(side.tower(sid)->flags, K2::has_aura, Val::bo(true));
        mark_all_dirty(side);
        return;
    }
    // FireAt subscribes to every event before the AddModifier loop: an AddModifier's CTowerModifierApplied reaches it.
    // The ModTask lives in the Box, so `m` stays valid after the move.
    i64 mid = m.id;
    add_live_task(c, side, std::move(task));
    for (i64 id : targets_in_range(side, m)) add_to_tower(c, side, m, *side.tower(id));
    if (s.round_duration > 0) pw_attach_round_duration(c, side, mid, t, s.round_duration);  // [package 8] fs_powers
}

// ------------------------------------------------------------------------------------------------------------
// Village auras (modifiers.combine_auras / _changes_stat / recombine_if_dirty)
// ------------------------------------------------------------------------------------------------------------

// [RE-UPG] CTowerManager::CombineModifiers @0x10016d59c: a modifier "changes" a numeric stat when |f(100) - 100| > 0.01
static bool changes_stat(int stat, const ModPair& p) {
    double v;
    if (is_int_stat(stat)) v = (double)py_int(f32(f32(100.0 * f32(p.fa)) + f32(p.fb)));
    else v = f32(f32(100.0 * f32(p.fa)) + f32(p.fb));
    return std::fabs(v - 100.0) > 0.01;
}

// per carried stat, the first live aura (task order) in range (d^2 <= Mod.TargetRange(Range)^2, inclusive) whose
// source is functionally enabled, passes the filter and changes the stat (flag pairs always); a source never auras
// itself unless ApplyToUserTower
static std::vector<ModPair> combine_auras(Side& side, double x, double y, int type_name, i64 exclude_source,
                                          i64 l1 = 0, i64 l2 = 0) {
    std::vector<ModPair> out;
    std::vector<Task*> auras = live_auras(side);
    if (auras.empty()) return out;
    for (Task* at : auras) {
        const ModTask& a = *at->m;
        Tower* src = a.has_src ? side.tower(a.source_tower) : nullptr;
        if (!src) continue;
        if (src->id == exclude_source && !a.apply_to_user) continue;
        if (!src->mods.empty() && !functionally_enabled(*src)) continue;  // [pw-sabotage] 0x10016db5c
        if (!filter_ok(a.flt, type_name, l1, l2)) continue;
        double r = f32(a.range);
        if (a.use_range_modifier) r = mod_value(src->mods, KM::TargetRange, r);
        if (d2f(x, y, src->x, src->y) > f32(r * r)) continue;
        for (int stat : AURA_CARRY) {
            bool have = false;
            for (auto& q : out)
                if (q.stat == stat) { have = true; break; }
            if (have) continue;
            const ModPair* p = a.values ? a.values->get(stat) : nullptr;
            if (!p) continue;
            if (!p->flag && !changes_stat(stat, *p)) continue;
            out.push_back(*p);
        }
    }
    return out;
}

// rebuild the tower's level-0 aura entry (one combined instance, insertion id 0) when modifiers_dirty
void recombine_if_dirty(Ctx& c, Side& side, Tower& t) {
    (void)c;
    if (!t.modifiers_dirty) return;
    ModList keep;
    for (auto& m : t.mods)
        if (!m->is_aura) keep.push_back(m);
    i64 l1, l2;
    tower_levels(t, &l1, &l2);
    std::vector<ModPair> comb = combine_auras(side, t.x, t.y, t.type_name, t.id, l1, l2);
    if (!comb.empty()) {
        auto vals = std::make_shared<ModValues>();
        vals->pairs = std::move(comb);
        auto mi = std::make_shared<ModInst>();
        mi->iid = 0;
        mi->level = 0;
        mi->source = "aura";
        mi->values = std::move(vals);
        mi->is_aura = true;
        keep.push_back(std::move(mi));
        std::stable_sort(keep.begin(), keep.end(), [](const ModRef& a, const ModRef& b) {
            if (a->level != b->level) return a->level < b->level;
            return a->iid < b->iid;
        });
    }
    t.mods = std::move(keep);
    t.modifiers_dirty = false;
}

// ------------------------------------------------------------------------------------------------------------
// import / export (bloonsim/fast/bridge.py _mods_pack / _modtask_pack; keep in sync)
// ------------------------------------------------------------------------------------------------------------

static bool values_from(PyObject* o, ModValuesRef* out) {
    if (!PyDict_Check(o)) { PyErr_SetString(PyExc_TypeError, "modifier values must be a dict"); return false; }
    auto vals = std::make_shared<ModValues>();
    Py_ssize_t pos = 0;
    PyObject *k, *v;
    while (PyDict_Next(o, &pos, &k, &v)) {
        if (!PyUnicode_Check(k) || !PyTuple_CheckExact(v) || PyTuple_GET_SIZE(v) != 2) {
            PyErr_SetString(PyExc_ValueError, "modifier values: {str: (a, b)} expected");
            return false;
        }
        ModPair p;
        p.stat = intern(k);
        if (!val_from_py_deep(PyTuple_GET_ITEM(v, 0), &p.a) || !val_from_py_deep(PyTuple_GET_ITEM(v, 1), &p.b))
            return false;
        p.flag = p.a.t == Val::BOOL || p.b.t == Val::BOOL;
        p.fa = val_num(&p.a, 0.0);
        p.fb = val_num(&p.b, 0.0);
        p.ba = p.a.truthy();
        p.bb = p.b.truthy();
        vals->pairs.push_back(std::move(p));
    }
    *out = std::move(vals);
    return true;
}

static PyObject* values_to(const ModValuesRef& v) {
    PyObject* d = PyDict_New();
    if (!v) return d;
    for (auto& p : v->pairs) {
        PyObject* t = PyTuple_New(2);
        PyTuple_SET_ITEM(t, 0, val_to_py(p.a));
        PyTuple_SET_ITEM(t, 1, val_to_py(p.b));
        PyDict_SetItem(d, pystr(p.stat), t);
        Py_DECREF(t);
    }
    return d;
}

static bool tower_filter_from(const Val& v, TowerFilter* f) {
    *f = TowerFilter();
    if (v.t == Val::NONE) return true;
    if (v.t != Val::DICT) return false;
    for (int which = 0; which < 2; which++) {
        const Val* s = dget(v.d, which == 0 ? k_Include : k_Exclude);
        if (!s || !s->truthy()) continue;
        if (s->t != Val::DICT) return false;
        const Val* mp = dget(s->d, k_TowerMinPath);
        if (mp && mp->t != Val::NONE) {  // modifiers.min_path_mask (CreateUpgradeLevelMaskForMinUpgrades)
            if (mp->t != Val::LIST && mp->t != Val::TUPLE) return false;
            u32 a = mp->l.size() > 0 ? (u32)(i64)val_num(&mp->l[0], 0.0) & 0xFF : 0;
            u32 b = mp->l.size() > 1 ? (u32)(i64)val_num(&mp->l[1], 0.0) & 0xFF : 0;
            u32 mask = 0;
            for (u32 i = a; i < 5; i++)
                for (u32 j = b; j < 5; j++) mask |= 1u << (j + 5 * i);
            (which == 0 ? f->mp_inc : f->mp_exc) = mask;
            (which == 0 ? f->has_mp_inc : f->has_mp_exc) = true;
        }
        const Val* tt = dget(s->d, k_TowerType);
        if (!tt || tt->t == Val::NONE) continue;
        if (tt->t != Val::LIST && tt->t != Val::TUPLE) return false;
        std::vector<int>& dst = which == 0 ? f->inc : f->exc;
        for (auto& e : tt->l) {
            if (e.t != Val::STR) return false;
            dst.push_back(e.s);
        }
        (which == 0 ? f->has_inc : f->has_exc) = true;
    }
    return true;
}

// ModifierInstance pack: (insertion_id, level, source, values, is_aura, terminate_on_upgrade,
// terminate_on_target_change, params, task_id|None)
static bool mod_from(PyObject* o, ModRef* out) {
    Seq s(o);
    if (!s.ok() || s.size() != 9) { PyErr_SetString(PyExc_ValueError, "modifier instance tuple"); return false; }
    auto mi = std::make_shared<ModInst>();
    if (!as_i64(s[0], &mi->iid) || !as_i64(s[1], &mi->level)) return false;
    if (!PyUnicode_Check(s[2])) { PyErr_SetString(PyExc_TypeError, "modifier source"); return false; }
    mi->source = PyUnicode_AsUTF8(s[2]);
    if (!values_from(s[3], &mi->values)) return false;
    if (!as_bool(s[4], &mi->is_aura) || !as_bool(s[5], &mi->term_upg) || !as_bool(s[6], &mi->term_tgt)) return false;
    Val pv;
    if (!val_from_py_deep(s[7], &pv) || pv.t != Val::DICT) { PyErr_SetString(PyExc_TypeError, "modifier params"); return false; }
    mi->params = std::move(pv.d);
    if (!opt_i64(s[8], &mi->has_task, &mi->task_id)) return false;
    *out = std::move(mi);
    return true;
}

static PyObject* mod_to(const ModInst& m) {
    PyObject* t = PyTuple_New(9);
    PyTuple_SET_ITEM(t, 0, PyLong_FromLongLong(m.iid));
    PyTuple_SET_ITEM(t, 1, PyLong_FromLongLong(m.level));
    PyTuple_SET_ITEM(t, 2, PyUnicode_FromStringAndSize(m.source.data(), (Py_ssize_t)m.source.size()));
    PyTuple_SET_ITEM(t, 3, values_to(m.values));
    PyTuple_SET_ITEM(t, 4, PyBool_FromLong(m.is_aura));
    PyTuple_SET_ITEM(t, 5, PyBool_FromLong(m.term_upg));
    PyTuple_SET_ITEM(t, 6, PyBool_FromLong(m.term_tgt));
    PyTuple_SET_ITEM(t, 7, dict_to_py(m.params));
    PyTuple_SET_ITEM(t, 8, opt_int_py(m.has_task, m.task_id));
    return t;
}

bool mods_from(PyObject* o, ModList* out) {
    out->clear();
    Seq s(o);
    if (!s.ok()) return false;
    for (Py_ssize_t i = 0; i < s.size(); i++) {
        ModRef m;
        if (!mod_from(s[i], &m)) return false;
        out->push_back(std::move(m));
    }
    return true;
}

PyObject* mods_to(const ModList& m) {
    PyObject* l = PyList_New((Py_ssize_t)m.size());
    for (size_t i = 0; i < m.size(); i++) PyList_SET_ITEM(l, (Py_ssize_t)i, mod_to(*m[i]));
    return l;
}

bool modsnap_from(PyObject* o, ModSnap* out) {
    ModList l;
    if (!mods_from(o, &l)) return false;
    if (l.empty()) *out = nullptr;
    else *out = std::make_shared<const ModList>(std::move(l));
    return true;
}

PyObject* modsnap_to(const ModSnap& s) {
    if (!s) return PyTuple_New(0);
    PyObject* t = PyTuple_New((Py_ssize_t)s->size());
    for (size_t i = 0; i < s->size(); i++) PyTuple_SET_ITEM(t, (Py_ssize_t)i, mod_to(*(*s)[i]));
    return t;
}

// compiled TowerModifier node (static.py _c_tower_modifier)
bool modnode_from(PyObject* d, TaskNode* n) {
    auto s = std::make_shared<ModNodeSpec>();
    PyObject* vals = getk(d, "values");
    PyObject* flt = getk(d, "tower_filter");
    if (!vals || !flt) return false;
    bool ok = dk_i64(d, "level", &s->level) && dk_opt_f64(d, "duration", &s->has_duration, &s->duration) &&
              values_from(vals, &s->values) && dk_f64(d, "range", &s->range) &&
              dk_bool(d, "target_is_wto", &s->target_is_wto) && dk_bool(d, "apply_to_user", &s->apply_to_user) &&
              dk_bool(d, "replaces_level", &s->replaces_level) && dk_bool(d, "stackable", &s->stackable) &&
              dk_bool(d, "term_upg", &s->term_upg) && dk_bool(d, "term_tgt", &s->term_tgt) &&
              dk_bool(d, "modify_new", &s->modify_new) && dk_i64(d, "persists", &s->persists);
    if (!ok) return false;
    if (PyObject* mm = PyDict_GetItemString(d, "modify_moving"))  // [package 8] (absent = True)
        if (!as_bool(mm, &s->modify_moving)) return false;
    if (PyObject* rd = PyDict_GetItemString(d, "round_duration"))  // [package 8] (absent = 0)
        if (!as_i64(rd, &s->round_duration)) return false;
    if (!val_from_py_deep(flt, &s->tower_filter) || !tower_filter_from(s->tower_filter, &s->flt)) {
        PyErr_SetString(PyExc_ValueError, "TowerModifier TargetingFilter shape");
        return false;
    }
    n->mod = std::move(s);
    return true;
}

// ("tower_modifier", id, owner_player, source_name, source_tower|None, level, values, range, origin,
//  duration|None, elapsed, is_aura, use_range_modifier, replaces_level, stackable, terminate_on_upgrade,
//  terminate_on_target_change, modify_new_towers, apply_to_user, tower_filter, weapon_slot|None, task_path,
//  created_upgrades, created_targeting, power|None, targets, range_now, modify_moving, src_enabled, target_is_wto,
//  alive, persists)
// ("tower_modifier_round_duration", id, modifier_task, end_round, power, alive, remove_on_round_end)
bool modtask_from(PyObject* o, Task& task) {
    Seq s(o);
    if (!s.ok() || s.size() < 1 || !PyUnicode_Check(s[0])) { PyErr_SetString(PyExc_ValueError, "task pack"); return false; }
    int kind = intern(s[0]);
    if (kind == k_round_duration) {
        if (s.size() != 7) { PyErr_SetString(PyExc_ValueError, "round duration task tuple"); return false; }
        task.kind = TK_ROUND_DURATION;
        task.rd.make();
        RoundDurTask& r = *task.rd;
        if (!as_i64(s[1], &r.id) || !as_i64(s[2], &r.modifier_task) || !as_i64(s[3], &r.end_round)) return false;
        if (!PyUnicode_Check(s[4])) { PyErr_SetString(PyExc_TypeError, "round duration power"); return false; }
        r.power = intern(s[4]);
        return as_bool(s[5], &task.alive) && as_bool(s[6], &r.remove_on_round_end);
    }
    if (kind != k_tower_modifier || s.size() != 32) {
        PyErr_SetString(PyExc_ValueError, "tower modifier task tuple");
        return false;
    }
    task.kind = TK_TOWER_MODIFIER;
    task.m.make();
    ModTask& m = *task.m;
    if (!as_i64(s[1], &m.id) || !as_i64(s[2], &m.owner_player)) return false;
    if (!PyUnicode_Check(s[3])) { PyErr_SetString(PyExc_TypeError, "source_name"); return false; }
    m.source_name = intern(s[3]);
    if (!opt_i64(s[4], &m.has_src, &m.source_tower) || !as_i64(s[5], &m.level) || !values_from(s[6], &m.values) ||
        !as_f64(s[7], &m.range))
        return false;
    if (!val_from_py_deep(s[8], &m.origin) || (m.origin.t != Val::TUPLE && m.origin.t != Val::LIST) ||
        m.origin.l.size() != 2) {
        PyErr_SetString(PyExc_ValueError, "tower modifier origin");
        return false;
    }
    m.ox = val_num(&m.origin.l[0], 0.0);
    m.oy = val_num(&m.origin.l[1], 0.0);
    bool ok = opt_f64(s[9], &m.has_duration, &m.duration) && as_f64(s[10], &m.elapsed) && as_bool(s[11], &m.is_aura) &&
              as_bool(s[12], &m.use_range_modifier) && as_bool(s[13], &m.replaces_level) &&
              as_bool(s[14], &m.stackable) && as_bool(s[15], &m.term_upg) && as_bool(s[16], &m.term_tgt) &&
              as_bool(s[17], &m.modify_new) && as_bool(s[18], &m.apply_to_user);
    if (!ok) return false;
    if (!val_from_py_deep(s[19], &m.tower_filter) || m.tower_filter.t != Val::DICT ||
        !tower_filter_from(m.tower_filter, &m.flt)) {
        PyErr_SetString(PyExc_ValueError, "tower modifier filter");
        return false;
    }
    if (!opt_i64(s[20], &m.has_slot, &m.weapon_slot) || !ints_from(s[21], &m.task_path) ||
        !as_i64(s[22], &m.created_upgrades))
        return false;
    if (!PyUnicode_Check(s[23])) { PyErr_SetString(PyExc_TypeError, "created_targeting"); return false; }
    m.created_targeting = intern(s[23]);
    if (s[24] == Py_None) m.power = -1;
    else if (PyUnicode_Check(s[24])) m.power = intern(s[24]);
    else { PyErr_SetString(PyExc_TypeError, "tower modifier power"); return false; }
    {
        Seq tg(s[25]);
        if (!tg.ok()) return false;
        for (Py_ssize_t i = 0; i < tg.size(); i++) {
            Seq p(tg[i]);
            i64 a, b;
            if (!p.ok() || p.size() != 2 || !as_i64(p[0], &a) || !as_i64(p[1], &b)) return false;
            m.targets.emplace_back(a, b);
        }
    }
    return as_f64(s[26], &m.range_now) && as_bool(s[27], &m.modify_moving) && as_bool(s[28], &m.src_enabled) &&
           as_bool(s[29], &m.target_is_wto) && as_bool(s[30], &task.alive) && as_i64(s[31], &m.persists);
}

PyObject* modtask_to(const Task& task) {
    if (task.kind == TK_ROUND_DURATION) {
        const RoundDurTask& r = *task.rd;
        return Py_BuildValue("(OLLLOOO)", pystr(k_round_duration), r.id, r.modifier_task, r.end_round, pystr(r.power),
                             task.alive ? Py_True : Py_False, r.remove_on_round_end ? Py_True : Py_False);
    }
    const ModTask& m = *task.m;
    PyObject* t = PyTuple_New(32);
    auto B = [](bool b) { return PyBool_FromLong(b); };
    auto S = [](int id) { PyObject* o = pystr(id); Py_INCREF(o); return o; };
    PyObject* targets = PyList_New((Py_ssize_t)m.targets.size());
    for (size_t i = 0; i < m.targets.size(); i++)
        PyList_SET_ITEM(targets, (Py_ssize_t)i, Py_BuildValue("(LL)", m.targets[i].first, m.targets[i].second));
    PyObject* items[32] = {
        S(k_tower_modifier), PyLong_FromLongLong(m.id), PyLong_FromLongLong(m.owner_player), S(m.source_name),
        opt_int_py(m.has_src, m.source_tower), PyLong_FromLongLong(m.level), values_to(m.values),
        PyFloat_FromDouble(m.range), val_to_py(m.origin), opt_float_py(m.has_duration, m.duration),
        PyFloat_FromDouble(m.elapsed), B(m.is_aura), B(m.use_range_modifier), B(m.replaces_level), B(m.stackable),
        B(m.term_upg), B(m.term_tgt), B(m.modify_new), B(m.apply_to_user), val_to_py(m.tower_filter),
        opt_int_py(m.has_slot, m.weapon_slot), ints_to_tuple(m.task_path), PyLong_FromLongLong(m.created_upgrades),
        S(m.created_targeting), m.power >= 0 ? S(m.power) : (Py_INCREF(Py_None), Py_None), targets,
        PyFloat_FromDouble(m.range_now), B(m.modify_moving), B(m.src_enabled), B(m.target_is_wto), B(task.alive),
        PyLong_FromLongLong(m.persists)};
    for (int i = 0; i < 32; i++) PyTuple_SET_ITEM(t, i, items[i]);
    return t;
}

}  // namespace fs
