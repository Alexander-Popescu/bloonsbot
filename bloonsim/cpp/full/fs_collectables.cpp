// Wave 2, package 5 (docs/simulator/cpp_resync_b.md B5.4, B-132, B-133, B-150..B-155): collectables (bananas,
// crates), the cursor / farmer pulls, the Monkey Bank, IncomeChange, and RandomFire (the farm's parent task).
//
// Python reference, ported bit for bit (float32 where the reference calls f32 / numpy float32, doubles elsewhere):
//   engine/collectables.py          fire_collectable, process_collectable, _collect, collect_at, hover_collect,
//                                   fire_collect_collectables, process_hover_collect, deposit_to_bank,
//                                   apply_bank_interest, withdraw_bank
//   engine/tasks/special.py         income_change (no MoneyPerRound / CopyOpponentsEco: static.py refuses those)
//   engine/tasks/core.py            random_fire, live_random_fire, _random_fire_sub_tasks, _random_point
//   match/economy.py                add_cash (non-income sources), update_income (fs_match.cpp)
// RandomFire: package 3 (fs_tasks.cpp) owns the full port (OnlyTargetPathLocations / OnlyTargetPlacementLocations
// are refused by static.py here); this is the subset the farm, Mortar-like FireFullRange users and crates need.
#include "fs_decl.h"

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// keys (interned lazily on first use: no module-init hook needed)
// ------------------------------------------------------------------------------------------------------------

namespace {
struct ColKeys {
    int ev_spawned, ev_expired, ev_collected, ev_bank_dep, ev_bank_int, ev_bank_wd;
    int value, tower, balance, before, after, lives;
    int src_collectable, src_bank;
    int k_collectable, k_hover, k_randomfire;
    int lehmer, path_only, place_only, full_range, target_bloon;
    int no_tower, bank_no_mm, mm_key;
    ColKeys() {
        ev_spawned = intern("collectable_spawned");
        ev_expired = intern("collectable_expired");
        ev_collected = intern("collected");
        ev_bank_dep = intern("bank_deposited");
        ev_bank_int = intern("bank_interest");
        ev_bank_wd = intern("bank_withdrawn");
        value = intern("value");
        tower = intern("tower");
        balance = intern("balance");
        before = intern("before");
        after = intern("after");
        lives = intern("lives");
        src_collectable = intern("collectable");
        src_bank = intern("bank");
        k_collectable = intern("collectable");
        k_hover = intern("hover_collect");
        k_randomfire = intern("randomfire");
        lehmer = intern("lehmer");
        path_only = intern("path_only");
        place_only = intern("place_only");
        full_range = intern("full_range");
        target_bloon = intern("target_bloon");
        no_tower = intern("Collectable without tower");
        bank_no_mm = intern("Collectable.Bank without MaxMoney weapon");
        mm_key = intern("RemoveOnRoundEnd");
    }
};
const ColKeys& KC() {
    static const ColKeys k;
    return k;
}

// LEHMER_TO_UNIT (constants.py, collectables.draw_unit) and the RandomFire constant (core._LEHMER_UNIT @0x100b15710)
const double DRAW_UNIT_F = (double)(float)4.656613e-10;
const double LEHMER_UNIT_F = (double)(float)4.656612873077393e-10;
const double CLICK_COLLECT_RADIUS = 50.0;  // collectables.CLICK_COLLECT_RADIUS
const double HOVER_PULL_SPEED = 600.0, HOVER_CLAIM_RANGE = 20.0, HOVER_ARRIVE_D2 = 4.0;
const double KEEP_TOP = 30.0, KEEP_INNER = 10.0;
}  // namespace

// ------------------------------------------------------------------------------------------------------------
// economy hooks (match.economy)
// ------------------------------------------------------------------------------------------------------------

// powers_sabotage.money_multiplier (CGameProfile::GetMoneyMult): [package 8] the AddCashMult profile product
static double money_mult(Ctx& c, i64 player, int source) { return pw_money_mult(c.s, player, source); }

double add_cash_source(Ctx& c, i64 player, double amount, int source) {
    Player& p = c.s.players[(size_t)player];
    double mult = money_mult(c, player, source);
    if (mult != 1.0) amount = amount * mult;
    p.cash += amount;
    p.stats.bump_float(intern("cash_" + str_of(source)), amount);
    Dict data;
    data.push_back(KV{K::amount, Val::fl(amount)});
    data.push_back(KV{K::cash, Val::fl(p.cash)});
    data.push_back(KV{K::source, Val::st(source)});
    c.emit(K::EV_CASH_CHANGED, (int)player, -1, std::move(data));
    return amount;
}

// [package 4] modifiers.effective_value on a (possibly missing) tower's stack (fs_modifiers.cpp)
static inline double tower_mod_value(const Tower* t, int stat, double base) {
    return t ? mod_value(t->mods, stat, base) : base;
}

// ------------------------------------------------------------------------------------------------------------
// RNG helpers (collectables.draw_unit / lerp_range, core._lehmer_u / _lerp)
// ------------------------------------------------------------------------------------------------------------

static double draw_unit(Tower& t) {
    t.rng_state = minstd_next(t.rng_state);
    return f32(f32((double)t.rng_state) * DRAW_UNIT_F);
}
static inline double lerp_range(double lo, double hi, double u) { return f32(lo + f32(f32(hi - lo) * u)); }
static double lehmer_u(i64* st) {
    *st = lehmer_next(*st);
    return f32(f32((double)*st) * LEHMER_UNIT_F);
}
static inline double rf_lerp(double a, double b, double t) { return f32(f32(f32(f32(b) - f32(a)) * f32(t)) + f32(a)); }

// ------------------------------------------------------------------------------------------------------------
// bank (collectables.deposit_to_bank / apply_bank_interest / withdraw_bank)
// ------------------------------------------------------------------------------------------------------------

// collectables._bank_params: the weapon with MaxMoney, `slot` first (current resolved spec)
static const BankParams* bank_params(const State& s, const Tower& t, bool has_slot, i64 slot) {
    const TowerSpec& ts = spec_of(s, t);
    if (has_slot) {
        const WeaponSpec* w = ts.weapon(slot);
        if (w && w->bank.has_max_money) return &w->bank;
    }
    for (auto& w : ts.weapons)
        if (w && w->bank.has_max_money) return &w->bank;
    return nullptr;
}
static BankSt* sync_bank(const State& s, Tower& t, bool has_slot, i64 slot) {
    const BankParams* bp = bank_params(s, t, has_slot, slot);
    if (!bp) return t.bank.present ? &t.bank : nullptr;
    if (!t.bank.present) t.bank = BankSt{true, 0.0, 0.0, 1.0, 0.0};
    t.bank.max_money = bp->max_money;
    t.bank.interest_multiplier = bp->interest_multiplier;
    return &t.bank;
}

static double deposit_to_bank(Ctx& c, Side& side, Tower& t, double amount, bool has_slot, i64 slot) {
    BankSt* bank = sync_bank(c.s, t, has_slot, slot);
    if (!bank) {
        c.report(K::unimplemented, KC().bank_no_mm);
        return 0.0;
    }
    double before = bank->balance;
    bank->balance = bank->balance + amount;
    if (bank->max_money > 0 && bank->max_money < bank->balance) bank->balance = bank->max_money;  // bank_deposits_capped
    double added = bank->balance - before;
    Dict data;
    data.push_back(KV{KC().tower, Val::in(t.id)});
    data.push_back(KV{K::amount, Val::fl(added)});
    data.push_back(KV{KC().balance, Val::fl(bank->balance)});
    c.emit(KC().ev_bank_dep, (int)t.owner, (int)side.index, std::move(data));
    return added;
}

// [RE-ECO] CWeapon::HandleEvent(CRoundStartedEvent) 0x10036c9c6-0x10036ca43: balance = cvttss2si(f32(balance) *
// f32(InterestMultiplier)), capped at MaxMoney (deposit_then_interest, trunc: the default knobs)
void bank_apply_interest(Ctx& c, Side& side, Tower& t) {
    BankSt* bank = sync_bank(c.s, t, false, 0);
    if (!bank) return;
    double before = bank->balance;
    double interest = std::trunc(f32(f32(bank->balance) * f32(bank->interest_multiplier)));
    double nb = interest;
    if (bank->max_money > 0 && bank->max_money < nb) nb = bank->max_money;  // min(interest, cap)
    bank->balance = nb;
    bank->last_round_end_balance = nb;
    Dict data;
    data.push_back(KV{KC().tower, Val::in(t.id)});
    data.push_back(KV{KC().before, Val::fl(before)});
    data.push_back(KV{KC().after, Val::fl(nb)});
    c.emit(KC().ev_bank_int, (int)t.owner, (int)side.index, std::move(data));
}

double bank_withdraw(Ctx& c, i64 player, i64 tower_id) {
    Side& side = c.s.sides[(size_t)player];
    Tower* t = side.tower(tower_id);
    if (!t || t->owner != player || !t->bank.present || t->bank.balance <= 0.0) return 0.0;
    double amount = t->bank.balance;
    t->bank.balance = 0.0;
    t->bank.last_round_end_balance = 0.0;
    add_cash_source(c, player, amount, KC().src_bank);
    Dict data;
    data.push_back(KV{KC().tower, Val::in(tower_id)});
    data.push_back(KV{K::amount, Val::fl(amount)});
    c.emit(KC().ev_bank_wd, (int)player, (int)player, std::move(data));
    return amount;
}

// ------------------------------------------------------------------------------------------------------------
// collection (collectables._collect / _pay / _run_subtasks)
// ------------------------------------------------------------------------------------------------------------

// collectables._collect_amount: trunc(f32(Mod.CollectableMoney(value) * MoneyMultiplier))
static inline double collect_amount(const Tower* t, double value, double mm) {
    double v = tower_mod_value(t, KM::CollectableMoney, value);  // int stat: truncated per step
    return std::trunc(f32(v * mm));
}

static void run_collect_subtasks(Ctx& c, Side& side, ColTask& k) {
    // CCollectableTask::CreateSubTasks @0x1003b6a08: every child in list order, FireAt(nullptr, position, direction);
    // run_tasks: no DisabledTasks filter, path = the collectable's path + (i,)
    if (!k.node || k.node->children.empty()) return;
    Tower* tw = k.owner_tower ? side.tower(k.owner_tower) : nullptr;
    TCtx t;
    t.side = &side;
    t.owner_player = k.owner_player;
    t.has_tower = tw != nullptr;
    t.tower_id = tw ? tw->id : 0;
    t.has_slot = k.has_weapon_slot;
    t.weapon_slot = k.weapon_slot;
    t.ox = k.x; t.oy = k.y;
    t.has_tp = true; t.tpx = k.x; t.tpy = k.y;
    t.spec = k.spec;
    t.ref_slot = k.ref_slot;
    const TaskNode* node = k.node;
    std::vector<int> base = k.path;
    for (int i = 0; i < (int)node->children.size(); i++) {
        TCtx ct = t;
        ct.path = base;
        ct.path.push_back(i);
        run_task(c, node->children[i], ct);
    }
}

// returns the cash paid (CCollectableTask::Collect @0x1003b6650)
static double do_collect(Ctx& c, Side& side, Task& task) {
    ColTask& k = *task.c;
    if (!task.alive) return 0.0;
    task.alive = false;
    if (k.bonus_manual > 0.0 && !(k.duration < k.elapsed)) k.money_multiplier = f32(f32(k.money_multiplier) + k.bonus_manual);
    Tower* tw = side.tower(k.owner_tower);
    double amount = collect_amount(tw, k.value, k.money_multiplier);
    if (amount != 0.0) add_cash_source(c, k.owner_player, amount, KC().src_collectable);
    if (k.lives != 0) {
        // [sim-lives-native] CGiveLivesEvent: collectables.collected_lives (GetLives, 0x1003b675c-0x1003b6799:
        // trunc(f32(f32(LivesMultiplier * lives) * health_gain)), gain 0 under UseSingleLife), then
        // economy.give_lives with LimitHealth (fs_match.cpp)
        const double gain = c.d.rules.use_single_life ? 0.0 : 1.0;
        const i64 n = (i64)std::trunc(f32(f32(k.lives_multiplier * f32((double)k.lives)) * gain));
        give_lives(c, (int)k.owner_player, n, k.limit_health);
    }
    Dict data;
    data.push_back(KV{K::id, Val::in(k.id)});
    data.push_back(KV{K::amount, Val::fl(amount)});
    data.push_back(KV{K::x, Val::fl(k.x)});
    data.push_back(KV{K::y, Val::fl(k.y)});
    c.emit(KC().ev_collected, (int)k.owner_player, (int)side.index, std::move(data));
    run_collect_subtasks(c, side, k);
    return amount;
}

static Task* task_by_id(Side& side, i64 id) {  // side.tasks.get(id) (not the pending list)
    for (auto& t : side.tasks)
        if (t.id() == id) return &t;
    return nullptr;
}

// collectables.collectables_of: alive pickups in task order, then the pending ones (player < 0: all)
static void collectables_of(Side& side, i64 player, std::vector<Task*>* out) {
    out->clear();
    for (auto& t : side.tasks)
        if (t.kind == TK_COLLECTABLE && t.alive && (player < 0 || t.c->owner_player == player)) out->push_back(&t);
    for (auto& t : side.pending_tasks)
        if (t.kind == TK_COLLECTABLE && t.alive && (player < 0 || t.c->owner_player == player)) out->push_back(&t);
}

double col_collect_at(Ctx& c, i64 player, double x, double y) {
    Side& side = c.s.sides[(size_t)player];
    double total = 0.0;
    double px = f32(x), py = f32(y);
    double r2 = f32(CLICK_COLLECT_RADIUS * CLICK_COLLECT_RADIUS);
    std::vector<Task*> cs;
    collectables_of(side, player, &cs);
    for (Task* t : cs) {
        ColTask& k = *t->c;
        if (!k.uncollected) continue;
        double dx = f32(k.x - px), dy = f32(k.y - py);
        if (f32(f32(dx * dx) + f32(dy * dy)) <= r2) total += do_collect(c, side, *t);
    }
    return total;
}

// [collects] collectables.collect_ids: the player's own uncollected pickups whose id is listed, in task order
double col_collect_ids(Ctx& c, i64 player, const std::vector<i64>& ids) {
    Side& side = c.s.sides[(size_t)player];
    double total = 0.0;
    std::vector<Task*> cs;
    collectables_of(side, player, &cs);
    for (Task* t : cs) {
        ColTask& k = *t->c;
        if (!k.uncollected) continue;
        if (std::find(ids.begin(), ids.end(), k.id) == ids.end()) continue;
        total += do_collect(c, side, *t);
    }
    return total;
}

static Task make_hover(Ctx& c, i64 player, i64 target, double cx, double cy) {
    Task task;
    task.kind = TK_HOVER_COLLECT;
    task.c.make();  // [C10-6]
    ColTask& h = *task.c;
    h.id = c.s.new_id();
    h.owner_player = player;
    h.target = target;
    h.cx = cx; h.cy = cy;
    h.elapsed = 0.0;
    h.delay = 0.0;
    h.owner_tower = 0;
    h.remove_on_round_end = false;
    h.speed = HOVER_PULL_SPEED;
    h.follows_cursor = true;
    return task;
}

bool col_hover_collect(Ctx& c, i64 player, double x, double y, bool claim) {
    Side& side = c.s.sides[(size_t)player];
    double px = f32(x), py = f32(y);
    for (auto* dq : {&side.tasks, &side.pending_tasks})
        for (auto& t : *dq)
            if (t.kind == TK_HOVER_COLLECT && t.alive && t.c->owner_player == player && t.c->follows_cursor) {
                t.c->cx = px;
                t.c->cy = py;
            }
    if (!claim) return false;
    double r2 = f32(f32(HOVER_CLAIM_RANGE) * f32(HOVER_CLAIM_RANGE));
    for (size_t i = 0; i < side.tasks.size(); i++) {
        Task& t = side.tasks[i];
        if (t.kind != TK_COLLECTABLE) continue;
        ColTask& k = *t.c;
        if (!t.alive || !k.uncollected || k.owner_player != player) continue;
        double dx = f32(k.x - px), dy = f32(k.y - py);
        if (f32(f32(dx * dx) + f32(dy * dy)) <= r2) {
            k.uncollected = false;
            add_live_task(c, side, make_hover(c, player, k.id, px, py));
            return true;
        }
    }
    return false;
}

// ------------------------------------------------------------------------------------------------------------
// fire-time handlers
// ------------------------------------------------------------------------------------------------------------

// collectables._unit (CForwardMovement::OnWeaponFired 0x1003f4ec0-0x1003f4eef)
static void unit_vec(double dx, double dy, double* ux, double* uy) {
    dx = f32(dx);
    dy = f32(dy);
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) { *ux = dx; *uy = dy; return; }
    *ux = f32(dx / ln);
    *uy = f32(dy / ln);
}

// engine.collectables.fire_collectable (CCollectableTask::FireAt @0x1003b6218)
static void fire_collectable(Ctx& c, const TaskNode& n, TCtx& t) {
    const ColNode& cn = n.col;
    Side& side = *t.side;
    // _values_at_fire: two tower-RNG draws always
    double lo = cn.money_lo, hi = cn.money_hi;
    if (t.has_rbe_money) lo = hi = f32(t.rbe_money);  // [C8-4] RBE terminate: MoneyRange = (cur, cur)
    if (cn.has_inc) {
        double r = f32((double)side.round.round);
        lo = f32(f32(r * cn.inc_lo) + lo);
        hi = f32(f32(r * cn.inc_hi) + hi);
    }
    Tower* tw = tctx_tower(t);
    double u1 = 0.0, u2 = 0.0;
    if (tw) {
        u1 = draw_unit(*tw);
        u2 = draw_unit(*tw);
    } else {
        c.report(K::unimplemented, KC().no_tower);
    }
    double value = std::trunc(f32(lerp_range(lo, hi, u1) * cn.income_mul));
    double llo = cn.lives_lo, lhi = cn.lives_hi;  // f32(LivesRange)
    if (t.has_lives_range_override) {  // [sim-lives-native] PlayerDamage's (a, a), read before LivesRange
        llo = f32(t.lives_range_override_lo);
        lhi = f32(t.lives_range_override_hi);
    }
    i64 lives = (i64)std::trunc(lerp_range(llo, lhi, u2));
    if (lives < 0) lives = 0;
    if (cn.bank) {
        // FireAt 0x1003b644c-0x1003b6497: AddFunds(Mod.CollectableMoney(money)) (no MoneyMultiplier), Terminate
        if (!tw) {
            c.report(K::unimplemented, intern("Collectable.Bank without tower"));
            return;
        }
        deposit_to_bank(c, side, *tw, collect_amount(tw, value, 1.0), t.has_slot, t.weapon_slot);
        return;
    }
    // _spawn_motion (collectable_heading "fire_direction")
    double x = t.ox, y = t.oy;
    double dx, dy;
    double speed = cn.speed;
    if (cn.has_mv_dir) {
        dx = cn.mv_dir0; dy = cn.mv_dir1;
    } else if (t.has_dir && t.has_heading && std::fabs(t.dir_h - t.heading) < 1e-12) {
        dx = f32(t.dir_x); dy = f32(t.dir_y);
    } else if (t.has_tp) {
        dx = f32(f32(t.tpx) - f32(x)); dy = f32(f32(t.tpy) - f32(y));
    } else {
        double h = t.has_heading ? t.heading : 0.0;
        dx = f32(std::cos(h)); dy = f32(std::sin(h));
    }
    double ux, uy;
    if (dx == 0.0 && dy == 0.0) {
        ux = 0.0; uy = 0.0;
        speed = 0.0;  // {**mv, "Speed": 0.0}
    } else {
        unit_vec(dx, dy, &ux, &uy);
    }
    double heading = (ux != 0.0 || uy != 0.0) ? f32(std::atan2(uy, ux)) : 0.0;
    Task task;
    task.kind = TK_COLLECTABLE;
    task.c.make();  // [C10-6]
    ColTask& k = *task.c;
    k.id = c.s.new_id();
    k.owner_tower = tw ? tw->id : 0;
    k.owner_player = t.owner_player;
    k.spec = t.spec;
    k.ref_slot = t.ref_slot;
    k.path = t.path;
    k.node = &n;
    k.has_weapon_slot = t.has_slot;
    k.weapon_slot = t.weapon_slot;
    k.x = f32(x);
    k.y = f32(y);
    k.value = value;
    k.money_multiplier = cn.money_multiplier;
    k.gives_lives = false;
    k.elapsed = 0.0;
    k.duration = cn.duration;
    k.collection_radius = cn.collection_radius;
    k.speed = speed;
    k.heading = heading;
    k.speed_decay = cn.speed_decay;
    k.keep_on_screen = cn.keep_on_screen;
    k.gives_cash_when_expired = cn.gives_cash_when_expired;
    k.lives = lives;
    k.lives_multiplier = cn.lives_multiplier;
    k.limit_health = cn.limit_health;
    k.bonus_manual = cn.bonus_manual;
    k.click_only = cn.click_only;
    k.dir_x = ux;
    k.dir_y = uy;
    k.uncollected = true;
    k.moving = true;
    k.remove_on_round_end = cn.remove_on_round_end;
    i64 cid = k.id, owner = k.owner_player;
    double kx = k.x, ky = k.y;
    i64 ktower = k.owner_tower;
    add_live_task(c, side, std::move(task));
    Dict data;
    data.push_back(KV{K::id, Val::in(cid)});
    data.push_back(KV{KC().value, Val::fl(value)});
    data.push_back(KV{KC().lives, Val::in(lives)});
    data.push_back(KV{K::x, Val::fl(kx)});
    data.push_back(KV{K::y, Val::fl(ky)});
    data.push_back(KV{KC().tower, Val::in(ktower)});
    c.emit(KC().ev_spawned, (int)owner, (int)side.index, std::move(data));
    if (cn.auto_collect) {
        // FireAt 0x1003b65d6-0x1003b6605: AutoCollect -> Collect() at once
        std::deque<Task>& dq = c.in_tasks ? side.pending_tasks : side.tasks;
        do_collect(c, side, dq.back());
    }
}

// engine.tasks.special.income_change (CIncomeChangeTask::FireAt @0x10062e31e); bank_income_change_cumulative.
// update_income: fs_match.cpp (same unity translation unit)
static void income_change(Ctx& c, const TaskNode& n, TCtx& t) {
    const ColNode& cn = n.col;
    Tower* tw = tctx_tower(t);
    double u = tw ? draw_unit(*tw) : 0.0;
    double delta = lerp_range(cn.ic_lo, cn.ic_hi, u) * cn.ic_mul;
    if (cn.bim != 1.0) delta = f32(f32(delta) * f32(cn.bim));  // [tv-bananza] x BonusIncomeMul
    update_income(c, (int)t.owner_player, delta);
}

// engine.collectables.fire_collect_collectables (CCollectCollectableTask::FireAt @0x1003b7936, farmer)
static void collect_collectables(Ctx& c, const TaskNode& n, TCtx& t) {
    const ColNode& cn = n.col;
    Side& side = *t.side;
    Tower* tw = tctx_tower(t);
    if (!tw) {
        c.report(K::unimplemented, intern("CollectCollectables without tower"));
        return;
    }
    double px = f32(tw->x), py = f32(tw->y);
    double rng = f32(snap_value(t.snap, KM::TargetRange, cn.cc_range));  // [package 4] the fire-time snapshot
    double r2 = f32(rng * rng);
    std::vector<Task*> cs;
    collectables_of(side, -1, &cs);
    for (Task* tp : cs) {
        ColTask& k = *tp->c;
        if (!k.uncollected || k.click_only) continue;
        double dx = f32(k.x - px), dy = f32(k.y - py);
        if (f32(f32(dx * dx) + f32(dy * dy)) <= r2) {
            k.uncollected = false;
            Task h = make_hover(c, t.owner_player, k.id, px, py);
            h.c->delay = cn.cc_delay;
            h.c->owner_tower = tw->id;
            h.c->speed = cn.cc_speed;
            h.c->follows_cursor = false;
            add_live_task(c, side, std::move(h));
            return;
        }
    }
}

// ---- RandomFire (engine.tasks.core) ----

// core._random_point (CRandomFireTask::GenerateRandomPoint @0x10041beca)
static void random_point(ColTask& st, double max_r, const ColNode& cn, double* offx, double* offy) {
    double ang = rf_lerp(0.0, 359.0, lehmer_u(&st.lehmer));
    double base;
    if (st.full_range) {
        base = f32(max_r);
    } else {
        st.lehmer = lehmer_next(st.lehmer);
        i64 m = (i64)f32(max_r);
        base = m > 0 ? f32((double)(st.lehmer % m)) : 0.0;
    }
    double r = f32(base + f32(cn.min_range));
    double rad = f32(f32(ang * PI_F) / 180.0);
    double rr = f32(std::sqrt(f32(r * r)));
    *offx = f32(f32(std::cos(rad)) * rr);
    *offy = f32(f32(std::sin(rad)) * rr);
}

// core._random_fire_sub_tasks (CRandomFireTask::FireSubTasks @0x10041c10a); `t` = the context the children copy
static void random_fire_sub_tasks(Ctx& c, const TaskNode& n, TCtx& t, ColTask& st, double orx, double ory) {
    const ColNode& cn = n.col;
    double rng = cn.rf_range;
    if (cn.rf_urm) rng = f32(snap_value(t.snap, KM::TargetRange, rng));  // [package 4] UseRangeModifier
    double max_r = f32(rng + f32(-15.0));
    double ox = f32(orx), oy = f32(ory);
    double offx, offy;
    random_point(st, max_r, cn, &offx, &offy);
    if (st.path_only) {  // [package 3] OnlyTargetPathLocations: snap to the track (fs_tasks.cpp rf_path_search)
        struct Redraw {
            ColTask* st;
            double max_r;
            const ColNode* cn;
        } rd{&st, max_r, &cn};
        rf_path_search(c, t, ox, oy, &offx, &offy, [](void* a, double* x, double* y) {
            Redraw* r = (Redraw*)a;
            random_point(*r->st, r->max_r, *r->cn, x, y);
        }, &rd);
    } else if (st.place_only) {
        sub_place_search(c, n, t, st, max_r, ox, oy, &offx, &offy);  // package 7 (fs_subtowers.cpp)
    }
    float wox, woy;  // the point on the WORLD float32 grid (core._random_fire_sub_tasks)
    field_origin(*t.side, &wox, &woy);
    double px = world_add_w(ox, offx, wox), py = world_add_w(oy, offy, woy);
    bool has_tb = st.has_rf_target;
    i64 tb = st.rf_target;
    for (int i = 0; i < (int)n.children.size(); i++) {
        if (contains(n.disabled, i)) continue;
        TCtx ct = t;
        ct.path.push_back(i);
        ct.has_tp = true; ct.tpx = px; ct.tpy = py;
        ct.has_target = has_tb; ct.target_bloon = tb;
        if (cn.target_is_origin) {
            ct.ox = px; ct.oy = py;
        } else {
            ct.ox = ox; ct.oy = oy;
            bool same = px == ox && py == oy;
            if (!same) {
                ct.has_heading = true;
                ct.heading = heading_to(ox, oy, px, py);
            }
            // [tv2-farm] each child gets FireAt(origin, dir = the random offset itself)
            ct.has_dir = true;
            ct.dir_x = offx; ct.dir_y = offy;
            ct.dir_h = ct.has_heading ? ct.heading : 0.0;
            if (!ct.has_heading) ct.has_dir = false;  // dir with heading None: never matched (fire_direction)
        }
        run_task(c, n.children[i], ct);
    }
}

// core.random_fire (CRandomFireTask::FireAt @0x10041bfe8)
static void random_fire(Ctx& c, const TaskNode& n, TCtx& t) {
    const ColNode& cn = n.col;
    i64 seed;
    if (!tower_rng_next(c, t, &seed)) seed = 1;
    ColTask st;
    st.lehmer = seed + (seed < 1 ? 1 : 0);
    st.path_only = cn.path_only;       // [package 3] OnlyTargetPathLocations
    st.place_only = n.sub.place_only;  // package 7: OnlyTargetPlacementLocations (fs_subtowers.cpp)
    st.full_range = cn.full_range;
    st.has_rf_target = t.has_target;
    st.rf_target = t.target_bloon;
    double wait = rf_lerp(cn.wait_lo, cn.wait_hi, lehmer_u(&st.lehmer));
    if (st.full_range && st.path_only) st.full_range = false;  // FireFullRange cleared by OnlyTargetPathLocations
    if (0.0 >= wait) {
        random_fire_sub_tasks(c, n, t, st, t.ox, t.oy);
        return;
    }
    Task task;
    task.kind = TK_RANDOMFIRE;
    task.c.make();  // [C10-6]
    ColTask& k = *task.c;
    k = st;
    k.id = c.s.new_id();
    Tower* tw = tctx_tower(t);
    k.owner_tower = tw ? tw->id : 0;
    k.owner_player = t.owner_player;
    k.spec = t.spec;
    k.ref_slot = t.ref_slot;
    k.path = t.path;
    k.node = &n;
    k.ox = t.ox;
    k.oy = t.oy;
    k.wait = wait;
    k.has_target = t.has_target;
    k.target_bloon = t.target_bloon;
    k.can_hit_camo = t.can_hit_camo;
    k.has_weapon_slot = t.has_slot;
    k.weapon_slot = t.weapon_slot;
    k.snap = t.snap;  // RandomFireState.modifier_snapshot
    k.remove_on_round_end = false;
    add_live_task(c, *t.side, std::move(task));
}

void col_run_task(Ctx& c, const TaskNode& node, TCtx& t) {
    switch (node.type) {
        case TT_RANDOMFIRE: random_fire(c, node, t); return;
        case TT_COLLECTABLE: fire_collectable(c, node, t); return;
        case TT_INCOME_CHANGE: income_change(c, node, t); return;
        case TT_COLLECT_COLLECTABLES: collect_collectables(c, node, t); return;
        default: return;
    }
}

// ------------------------------------------------------------------------------------------------------------
// live processing
// ------------------------------------------------------------------------------------------------------------

// collectables._reflect: clamp to the bound and negate that component (strict compares)
static inline void reflect(double* v, double* d, double hi, double lo) {
    if (*v < lo) { *v = f32(lo); *d = -*d; return; }
    if (*v > hi) { *v = f32(hi); *d = -*d; }
}

// engine.collectables.process_collectable (CCollectableTask::Process @0x1003b67f8)
static void process_collectable(Ctx& c, Side& side, Task& task) {
    ColTask& k = *task.c;
    if (!task.alive) return;
    if (k.duration > 0.0) {
        k.elapsed = f32(k.elapsed + DT);
        if (k.elapsed >= k.duration) {  // collectable_expiry_compare ">="
            if (k.gives_cash_when_expired && k.uncollected) do_collect(c, side, task);
            else task.alive = false;
            Dict data;
            data.push_back(KV{K::id, Val::in(k.id)});
            data.push_back(KV{KC().value, Val::fl(k.value)});
            c.emit(KC().ev_expired, (int)k.owner_player, (int)side.index, std::move(data));
            return;
        }
    }
    if (k.speed != 0.0 && k.moving) {
        if (k.dir_x == 0.0 && k.dir_y == 0.0) {
            k.dir_x = f32(std::cos(k.heading));
            k.dir_y = f32(std::sin(k.heading));
        }
        double dx = k.dir_x, dy = k.dir_y;
        k.x = f32(k.x + f32(f32(dx * k.speed) * DT));
        k.y = f32(k.y + f32(f32(dy * k.speed) * DT));
        if (k.keep_on_screen) {
            // collectables.screen_bounds: field 0 x in [0, 230], field 1 x in [10, 240], y in [30, 320]
            double x0 = side.index == 0 ? 0.0 : KEEP_INNER, x1 = side.index == 0 ? SIDE_W - KEEP_INNER : SIDE_W;
            double y0 = KEEP_TOP, y1 = SIDE_H;
            double dx2 = dx, dy2 = dy;
            reflect(&k.x, &dx2, x1, x0);
            reflect(&k.y, &dy2, y1, y0);
            if (dx2 != dx || dy2 != dy) {
                k.dir_x = dx2;
                k.dir_y = dy2;
                k.heading = f32(std::atan2(dy2, dx2));
            }
        }
        k.speed = f32(k.speed * k.speed_decay);
    }
}

// collectables._move_target (CCollectCollectableTask::MoveTarget @0x1003b7bbe)
static bool move_target(ColTask& st, ColTask& k) {
    double dx = f32(st.cx - k.x), dy = f32(st.cy - k.y);
    double ln = f32(std::sqrt(f32(f32(dx * dx) + f32(dy * dy))));
    if (ln == 0.0) ln = 1.0;
    double ux = f32(dx / ln), uy = f32(dy / ln);
    double sp = f32(st.speed);
    k.x = f32(k.x + f32(DT * f32(sp * ux)));
    k.y = f32(k.y + f32(DT * f32(sp * uy)));
    double ex = f32(st.cx - k.x), ey = f32(st.cy - k.y);
    if (HOVER_ARRIVE_D2 >= f32(f32(ex * ex) + f32(ey * ey)) || f32(f32(ex * ux) + f32(uy * ey)) < 0.0) {
        k.x = f32(st.cx);
        k.y = f32(st.cy);
        return true;
    }
    return false;
}

// engine.collectables.process_hover_collect (CCollectCollectableTask::Process @0x1003b7afa)
static void process_hover(Ctx& c, Side& side, Task& task) {
    ColTask& st = *task.c;
    if (!task.alive) return;
    Task* ct = task_by_id(side, st.target);
    if (!ct || !ct->alive) {
        task.alive = false;
        return;
    }
    st.elapsed = f32(st.elapsed + DT);
    if (st.elapsed < st.delay) return;
    ColTask& k = *ct->c;
    k.moving = false;
    if (move_target(st, k)) {
        do_collect(c, side, *ct);
        task.alive = false;
    }
}

// core.live_random_fire (CRandomFireTask::Process @0x10041c562)
static void process_random_fire(Ctx& c, Side& side, Task& task) {
    ColTask& st = *task.c;
    if (f32(st.wait) > 0.0) {
        st.wait = f32(f32(st.wait) - DT);
        if (0.0 >= f32(st.wait)) {
            Tower* tw = st.owner_tower ? side.tower(st.owner_tower) : nullptr;
            if (!tw) tw = st.user_tower.get();  // [package 3] the removed user tower (tv2-farm)
            if (tw) { st.ox = tw->x; st.oy = tw->y; }
        }
        return;
    }
    // _ctx_from_live: no extra (underground_ok / dir), no heading, the task's own target
    Tower* tw = st.owner_tower ? side.tower(st.owner_tower) : nullptr;
    TCtx t;
    t.side = &side;
    t.owner_player = st.owner_player;
    t.has_tower = tw != nullptr;
    t.tower_id = tw ? tw->id : 0;
    if (!tw && st.user_tower) {  // [package 3] tctx.tower = st.user_tower (a sold owner keeps firing, its RNG too)
        t.tower_ptr = st.user_tower.get();
        t.has_tower = true;
        t.tower_id = t.tower_ptr->id;
    }
    t.has_slot = st.has_weapon_slot;
    t.weapon_slot = st.weapon_slot;
    t.ox = st.ox; t.oy = st.oy;
    t.has_target = st.has_target;
    t.target_bloon = st.target_bloon;
    t.spec = st.spec;
    t.ref_slot = st.ref_slot;
    t.path = st.path;
    t.can_hit_camo = st.can_hit_camo;
    t.snap = st.snap;
    random_fire_sub_tasks(c, *st.node, t, st, st.ox, st.oy);
    task.alive = false;
}

void col_process_live(Ctx& c, Side& side, Task& task) {
    switch (task.kind) {
        case TK_COLLECTABLE: process_collectable(c, side, task); return;
        case TK_HOVER_COLLECT: process_hover(c, side, task); return;
        case TK_RANDOMFIRE: process_random_fire(c, side, task); return;
        default: return;
    }
}

void col_on_round_end(Task& task) {
    // [C10-6] also called for the TK_PW_* kinds, which own no ColTask (inline, its default was false)
    if (task.c && task.c->remove_on_round_end) task.alive = false;
}

// ------------------------------------------------------------------------------------------------------------
// import / export (bloonsim/fast/bridge.py _task_pack / _tower_pack; static.py node / weapon packs)
// ------------------------------------------------------------------------------------------------------------

bool col_weapon_from(PyObject* d, BankParams* b) {
    PyObject* v = getk(d, "bank");  // None | (MaxMoney, InterestMultiplier)
    if (!v) return false;
    *b = BankParams();
    if (v == Py_None) return true;
    Seq s(v);
    if (!s.ok() || s.size() != 2 || !as_f64(s[0], &b->max_money) || !as_f64(s[1], &b->interest_multiplier)) {
        PyErr_SetString(PyExc_ValueError, "weapon bank pack");
        return false;
    }
    b->has_max_money = true;
    return true;
}

static bool opt_pair(PyObject* d, const char* k, bool* has, double* a, double* b) {
    PyObject* v = getk(d, k);
    if (!v) return false;
    *has = false;
    if (v == Py_None) return true;
    Seq s(v);
    if (!s.ok() || s.size() != 2 || !as_f64(s[0], a) || !as_f64(s[1], b)) return false;
    *has = true;
    return true;
}

bool col_node_from(PyObject* d, TaskNode* n) {
    ColNode& cn = n->col;
    switch (n->type) {
        case TT_COLLECTABLE: {
            PyObject* pv = getk(d, "params");
            if (!pv) return false;
            if (!val_from_py_deep(pv, &cn.params) || cn.params.t != Val::DICT) {
                PyErr_SetString(PyExc_TypeError, "collectable params");
                return false;
            }
            return dk_f64(d, "money_lo", &cn.money_lo) && dk_f64(d, "money_hi", &cn.money_hi) &&
                   opt_pair(d, "inc", &cn.has_inc, &cn.inc_lo, &cn.inc_hi) &&
                   dk_f64(d, "lives_lo", &cn.lives_lo) && dk_f64(d, "lives_hi", &cn.lives_hi) &&
                   dk_f64(d, "income_mul", &cn.income_mul) && dk_f64(d, "money_multiplier", &cn.money_multiplier) &&
                   dk_bool(d, "bank", &cn.bank) && dk_bool(d, "auto_collect", &cn.auto_collect) &&
                   dk_f64(d, "duration", &cn.duration) && dk_f64(d, "collection_radius", &cn.collection_radius) &&
                   dk_f64(d, "speed", &cn.speed) && dk_f64(d, "speed_decay", &cn.speed_decay) &&
                   dk_bool(d, "keep_on_screen", &cn.keep_on_screen) &&
                   dk_bool(d, "gives_cash_when_expired", &cn.gives_cash_when_expired) &&
                   dk_bool(d, "limit_health", &cn.limit_health) && dk_bool(d, "click_only", &cn.click_only) &&
                   opt_pair(d, "mv_dir", &cn.has_mv_dir, &cn.mv_dir0, &cn.mv_dir1) &&
                   dk_f64(d, "lives_multiplier", &cn.lives_multiplier) && dk_f64(d, "bonus_manual", &cn.bonus_manual) &&
                   dk_bool(d, "remove_on_round_end", &cn.remove_on_round_end);
        }
        case TT_RANDOMFIRE:
            return dk_f64(d, "rf_range", &cn.rf_range) && dk_f64(d, "wait_lo", &cn.wait_lo) &&
                   dk_f64(d, "wait_hi", &cn.wait_hi) && dk_bool(d, "full_range", &cn.full_range) &&
                   dk_bool(d, "target_is_origin", &cn.target_is_origin) && dk_f64(d, "min_range", &cn.min_range) &&
                   dk_bool(d, "path_only", &cn.path_only) &&  // [package 3] OnlyTargetPathLocations
                   dk_bool(d, "use_range_modifier", &cn.rf_urm);
        case TT_INCOME_CHANGE:
            return dk_f64(d, "ic_lo", &cn.ic_lo) && dk_f64(d, "ic_hi", &cn.ic_hi) && dk_f64(d, "ic_mul", &cn.ic_mul) &&
                   dk_f64(d, "bim", &cn.bim);
        case TT_COLLECT_COLLECTABLES:
            return dk_f64(d, "cc_range", &cn.cc_range) && dk_f64(d, "cc_speed", &cn.cc_speed) &&
                   dk_f64(d, "cc_delay", &cn.cc_delay);
        default: return true;
    }
}

bool col_bank_from(PyObject* o, Tower& t) {
    t.bank = BankSt();
    if (o == Py_None) return true;
    Seq s(o);
    BankSt& b = t.bank;
    if (!s.ok() || s.size() != 4 || !as_f64(s[0], &b.balance) || !as_f64(s[1], &b.max_money) ||
        !as_f64(s[2], &b.interest_multiplier) || !as_f64(s[3], &b.last_round_end_balance)) {
        PyErr_SetString(PyExc_ValueError, "bank tuple");
        return false;
    }
    b.present = true;
    return true;
}

PyObject* col_bank_to(const Tower& t) {
    if (!t.bank.present) Py_RETURN_NONE;
    const BankSt& b = t.bank;
    return Py_BuildValue("(dddd)", b.balance, b.max_money, b.interest_multiplier, b.last_round_end_balance);
}

static bool path_from(PyObject* o, std::vector<int>* out) {
    std::vector<i64> xs;
    if (!ints_from(o, &xs)) return false;
    out->clear();
    for (i64 x : xs) out->push_back((int)x);
    return true;
}

static bool ref_node(const Data& d, ColTask& k, int want) {
    k.node = node_at(d, k.spec, k.ref_slot, k.path);
    if (!k.node || k.node->type != want) {
        PyErr_SetString(PyExc_LookupError, "collectable / randomfire task path");
        return false;
    }
    return true;
}

// import tuples (the export ones carry the task reference instead of spec/slot, plus params / rf dicts: see
// col_task_to and bridge._task_unpack):
// ("collectable", id, owner_tower, owner_player, spec, slot, path, x, y, value, money_multiplier, gives_lives,
//  elapsed, duration, collection_radius, speed, heading, alive, speed_decay, keep_on_screen, gives_cash_when_expired,
//  lives, lives_multiplier, limit_health, bonus_manual, click_only, weapon_slot|None, dir_x, dir_y, uncollected,
//  moving)
// ("hover_collect", id, owner_player, target, cx, cy, elapsed, delay, owner_tower, alive, remove_on_round_end,
//  speed, follows_cursor)
// ("randomfire", id, owner_tower, owner_player, spec, slot, path, ox, oy, lehmer, path_only, place_only,
//  full_range, rf_target|None, wait, target_bloon|None, can_hit_camo, weapon_slot|None, alive, remove_on_round_end,
//  modifier_snapshot)
bool col_task_from(const Data& d, PyObject* o, Task& task) {
    Seq s(o);
    int kind = intern(s[0]);
    task.c.make();  // [C10-6] (an unknown kind raises below; the task is then discarded)
    ColTask& k = *task.c;
    const ColKeys& kc = KC();
    if (kind == kc.k_collectable) {
        if (s.size() != 31) { PyErr_SetString(PyExc_ValueError, "collectable tuple"); return false; }
        task.kind = TK_COLLECTABLE;
        i64 spec;
        bool ok = as_i64(s[1], &k.id) && as_i64(s[2], &k.owner_tower) && as_i64(s[3], &k.owner_player) &&
                  as_i64(s[4], &spec) && as_i64(s[5], &k.ref_slot) && path_from(s[6], &k.path) &&
                  as_f64(s[7], &k.x) && as_f64(s[8], &k.y) && as_f64(s[9], &k.value) &&
                  as_f64(s[10], &k.money_multiplier) && as_bool(s[11], &k.gives_lives) && as_f64(s[12], &k.elapsed) &&
                  as_f64(s[13], &k.duration) && as_f64(s[14], &k.collection_radius) && as_f64(s[15], &k.speed) &&
                  as_f64(s[16], &k.heading) && as_bool(s[17], &task.alive) && as_f64(s[18], &k.speed_decay) &&
                  as_bool(s[19], &k.keep_on_screen) && as_bool(s[20], &k.gives_cash_when_expired) &&
                  as_i64(s[21], &k.lives) && as_f64(s[22], &k.lives_multiplier) && as_bool(s[23], &k.limit_health) &&
                  as_f64(s[24], &k.bonus_manual) && as_bool(s[25], &k.click_only) &&
                  opt_i64(s[26], &k.has_weapon_slot, &k.weapon_slot) && as_f64(s[27], &k.dir_x) &&
                  as_f64(s[28], &k.dir_y) && as_bool(s[29], &k.uncollected) && as_bool(s[30], &k.moving);
        if (!ok) return false;
        k.spec = (int)spec;
        if (!ref_node(d, k, TT_COLLECTABLE)) return false;
        k.remove_on_round_end = k.node->col.remove_on_round_end;
        return true;
    }
    if (kind == kc.k_hover) {
        if (s.size() != 13) { PyErr_SetString(PyExc_ValueError, "hover_collect tuple"); return false; }
        task.kind = TK_HOVER_COLLECT;
        return as_i64(s[1], &k.id) && as_i64(s[2], &k.owner_player) && as_i64(s[3], &k.target) &&
               as_f64(s[4], &k.cx) && as_f64(s[5], &k.cy) && as_f64(s[6], &k.elapsed) && as_f64(s[7], &k.delay) &&
               as_i64(s[8], &k.owner_tower) && as_bool(s[9], &task.alive) && as_bool(s[10], &k.remove_on_round_end) &&
               as_f64(s[11], &k.speed) && as_bool(s[12], &k.follows_cursor);
    }
    if (kind == kc.k_randomfire) {
        if (s.size() != 22) { PyErr_SetString(PyExc_ValueError, "randomfire tuple"); return false; }
        task.kind = TK_RANDOMFIRE;
        if (!modsnap_from(s[20], &k.snap)) return false;  // [package 4] modifier_snapshot
        if (s[21] != Py_None) {  // [package 3] user_tower: the removed owner's tower tuple (shared: fs_io side_from)
            auto ut = std::make_shared<Tower>();
            if (!tower_from(d, s[21], *ut)) return false;
            k.user_tower = ut;
        }
        i64 spec;
        bool ok = as_i64(s[1], &k.id) && as_i64(s[2], &k.owner_tower) && as_i64(s[3], &k.owner_player) &&
                  as_i64(s[4], &spec) && as_i64(s[5], &k.ref_slot) && path_from(s[6], &k.path) &&
                  as_f64(s[7], &k.ox) && as_f64(s[8], &k.oy) && as_i64(s[9], &k.lehmer) &&
                  as_bool(s[10], &k.path_only) && as_bool(s[11], &k.place_only) && as_bool(s[12], &k.full_range) &&
                  opt_i64(s[13], &k.has_rf_target, &k.rf_target) && as_f64(s[14], &k.wait) &&
                  opt_i64(s[15], &k.has_target, &k.target_bloon) && as_bool(s[16], &k.can_hit_camo) &&
                  opt_i64(s[17], &k.has_weapon_slot, &k.weapon_slot) && as_bool(s[18], &task.alive) &&
                  as_bool(s[19], &k.remove_on_round_end);
        if (!ok) return false;
        k.spec = (int)spec;
        return ref_node(d, k, TT_RANDOMFIRE);
    }
    PyErr_SetString(PyExc_ValueError, "unknown live task kind");
    return false;
}

static PyObject* ints_tuple(const std::vector<int>& p) {
    std::vector<i64> xs(p.begin(), p.end());
    return ints_to_tuple(xs);
}

PyObject* col_task_to(const Data& d, const Task& task) {
    const ColTask& k = *task.c;
    const ColKeys& kc = KC();
    auto B = [](bool b) { PyObject* o = b ? Py_True : Py_False; Py_INCREF(o); return o; };
    if (task.kind == TK_COLLECTABLE) {
        const WeaponSpec* w = d.specs[k.spec]->weapon(k.ref_slot);
        PyObject* t = PyTuple_New(31);
        int i = 0;
        auto put = [&](PyObject* x) { PyTuple_SET_ITEM(t, i++, x); };
        put(val_to_py(Val::st(kc.k_collectable)));
        put(PyLong_FromLongLong(k.id));
        put(PyLong_FromLongLong(k.owner_tower));
        put(PyLong_FromLongLong(k.owner_player));
        put(val_to_py(w->ref));
        put(ints_tuple(k.path));
        put(PyFloat_FromDouble(k.x));
        put(PyFloat_FromDouble(k.y));
        put(PyFloat_FromDouble(k.value));
        put(PyFloat_FromDouble(k.money_multiplier));
        put(B(k.gives_lives));
        put(PyFloat_FromDouble(k.elapsed));
        put(PyFloat_FromDouble(k.duration));
        put(PyFloat_FromDouble(k.collection_radius));
        put(PyFloat_FromDouble(k.speed));
        put(PyFloat_FromDouble(k.heading));
        put(B(task.alive));
        put(val_to_py(k.node->col.params));
        put(PyFloat_FromDouble(k.speed_decay));
        put(B(k.keep_on_screen));
        put(B(k.gives_cash_when_expired));
        put(PyLong_FromLongLong(k.lives));
        put(PyFloat_FromDouble(k.lives_multiplier));
        put(B(k.limit_health));
        put(PyFloat_FromDouble(k.bonus_manual));
        put(B(k.click_only));
        put(opt_int_py(k.has_weapon_slot, k.weapon_slot));
        put(PyFloat_FromDouble(k.dir_x));
        put(PyFloat_FromDouble(k.dir_y));
        put(B(k.uncollected));
        put(B(k.moving));
        return t;
    }
    if (task.kind == TK_HOVER_COLLECT) {
        return Py_BuildValue("(OLLLddddLNNdN)", pystr(kc.k_hover), k.id, k.owner_player, k.target, k.cx, k.cy,
                             k.elapsed, k.delay, k.owner_tower, B(task.alive), B(k.remove_on_round_end), k.speed,
                             B(k.follows_cursor));
    }
    // randomfire: (kind, id, owner_tower, owner_player, ref, path, (ox, oy), rf dict, wait, target_bloon|None,
    //              can_hit_camo, weapon_slot|None, alive, remove_on_round_end)
    const WeaponSpec* w = d.specs[k.spec]->weapon(k.ref_slot);
    Dict rf;
    rf.push_back(KV{kc.lehmer, Val::in(k.lehmer)});
    rf.push_back(KV{kc.path_only, Val::bo(k.path_only)});
    rf.push_back(KV{kc.place_only, Val::bo(k.place_only)});
    rf.push_back(KV{kc.full_range, Val::bo(k.full_range)});
    rf.push_back(KV{kc.target_bloon, Val::opt_int(k.has_rf_target, k.rf_target)});
    PyObject* ut = k.user_tower ? tower_to(*k.user_tower) : (Py_INCREF(Py_None), Py_None);  // [package 3]
    return Py_BuildValue("(OLLLNN(dd)NdNNNNNNN)", pystr(kc.k_randomfire), k.id, k.owner_tower, k.owner_player,
                         val_to_py(w->ref), ints_tuple(k.path), k.ox, k.oy, dict_to_py(rf), k.wait,
                         opt_int_py(k.has_target, k.target_bloon), B(k.can_hit_camo),
                         opt_int_py(k.has_weapon_slot, k.weapon_slot), B(task.alive), B(k.remove_on_round_end),
                         modsnap_to(k.snap), ut);
}

}  // namespace fs
