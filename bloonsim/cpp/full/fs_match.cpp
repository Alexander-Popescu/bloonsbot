// Match level: the tick driver (Match._step_one), network (match.network), income/lives (match.economy), the
// PROFILE phase (match.powers), END_CHECK, and the natively applied actions (SendBloons, Bloon Boost).
#include "fs.h"

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// keys
// ------------------------------------------------------------------------------------------------------------

namespace K {
int amount, cash, source, income, lives, delta, round, delay, reason, generated, id, type, rbe, sent, natural, bloonset,
    starts_tick, camo, regrow, accepted, posted_tick, winner, start_time, game_time, power, caster, target, category,
    uses, x, y, cost, income_change, action, seq, modifier_id, what, knob, detail, map, seed;
int spawned, pops, children, leaks, leaked_rbe, leaked_sent_rbe, regrows, cash_income, spent, income_delta,
    lives_lost, sends, send_cost, send_eco;
int EV_ROUND_STARTED, EV_ROUND_COMPLETED, EV_ROUND_SCHEDULED, EV_INCOME_PAID, EV_INCOME_CHANGED, EV_CASH_CHANGED,
    EV_SEND_QUEUED, EV_SEND_STARTED, EV_BLOON_LEAKED, EV_LIVES_LOST, EV_POWER_ACTIVATED, EV_ACTION_REJECTED,
    EV_MATCH_ENDED, EV_SEND_PURCHASED, EV_UNKNOWN_FALLBACK, EV_UNIMPLEMENTED;
int EV_LIVES_GAINED;  // [sim-lives-native] economy.give_lives (only fs_match.cpp emits it: no extern in fs.h)
int sent_wave, bloon_boost, round_complete, host_start_round, net_tick, power_effect;
int initial, host_complete, guest_complete, both_host_last, failsafe;
int Tower, Bloon, Track, Ceramic, MOAB, ZOMG, BFB, Red, empty, both_dead, lives_reason, limit, unimplemented, unknown,
    SendBloons, ActivatePower, Opponent, InstantUse, TowerMode, TargetTower, Plasma;
int R_MATCH_OVER, R_UNKNOWN_SEND, R_SEND_LOCKED, R_MODIFIER_LOCKED, R_QUEUE_FULL, R_INSUFFICIENT_CASH, R_NOT_IN_LOADOUT,
    R_POWER_NO_USES, R_POWER_LOCKED, R_POWER_NOT_READY, R_UNSUPPORTED;
}  // namespace K
// [package 8] Mega Boost's hard-coded modifier (powers_bloon.apply_mega_boost)
static int k_mega_boost, k_upgrade_bloon;
// [sim-cobra] the Cobra x/2 message kind (fs_tasks.cpp do_player_damage) and the tower flag of power cooldowns
static int k_player_damage, k_boost_reducer;

void init_keys() {
    using namespace K;
#define I(v, s) v = intern(s);
    I(amount, "amount") I(cash, "cash") I(source, "source") I(income, "income") I(lives, "lives") I(delta, "delta")
    I(round, "round") I(delay, "delay") I(reason, "reason") I(generated, "generated") I(id, "id") I(type, "type")
    I(rbe, "rbe") I(sent, "sent") I(natural, "natural") I(bloonset, "bloonset") I(starts_tick, "starts_tick")
    I(camo, "camo") I(regrow, "regrow") I(accepted, "accepted") I(posted_tick, "posted_tick") I(winner, "winner")
    I(start_time, "start_time") I(game_time, "game_time") I(power, "power") I(caster, "caster") I(target, "target")
    I(category, "category") I(uses, "uses") I(x, "x") I(y, "y") I(cost, "cost") I(income_change, "income_change")
    I(action, "action") I(seq, "seq") I(modifier_id, "modifier_id") I(what, "what") I(knob, "knob")
    I(detail, "detail") I(map, "map") I(seed, "seed")
    I(spawned, "spawned") I(pops, "pops") I(children, "children") I(leaks, "leaks") I(leaked_rbe, "leaked_rbe")
    I(leaked_sent_rbe, "leaked_sent_rbe") I(regrows, "regrows") I(cash_income, "cash_income") I(spent, "spent") I(income_delta, "income_delta")
    I(lives_lost, "lives_lost") I(sends, "sends") I(send_cost, "send_cost") I(send_eco, "send_eco")
    I(EV_ROUND_STARTED, "round_started") I(EV_ROUND_COMPLETED, "round_completed")
    I(EV_ROUND_SCHEDULED, "round_scheduled") I(EV_INCOME_PAID, "income_paid") I(EV_INCOME_CHANGED, "income_changed")
    I(EV_CASH_CHANGED, "cash_changed") I(EV_SEND_QUEUED, "send_queued") I(EV_SEND_STARTED, "send_started")
    I(EV_BLOON_LEAKED, "bloon_leaked") I(EV_LIVES_LOST, "lives_lost") I(EV_LIVES_GAINED, "lives_gained")
    I(EV_POWER_ACTIVATED, "power_activated")
    I(EV_ACTION_REJECTED, "action_rejected") I(EV_MATCH_ENDED, "match_ended") I(EV_SEND_PURCHASED, "send_purchased")
    I(EV_UNKNOWN_FALLBACK, "unknown_fallback") I(EV_UNIMPLEMENTED, "unimplemented")
    I(sent_wave, "sent_wave") I(bloon_boost, "bloon_boost") I(round_complete, "round_complete")
    I(host_start_round, "host_start_round") I(net_tick, "net_tick") I(power_effect, "power_effect")
    I(initial, "initial") I(host_complete, "host_complete") I(guest_complete, "guest_complete")
    I(both_host_last, "both_host_last") I(failsafe, "failsafe")
    I(K::Tower, "Tower") I(Bloon, "Bloon") I(Track, "Track") I(Ceramic, "Ceramic") I(MOAB, "MOAB") I(ZOMG, "ZOMG")
    I(BFB, "BFB") I(Red, "Red") I(empty, "") I(both_dead, "both_dead") I(lives_reason, "lives") I(limit, "limit")
    I(unimplemented, "unimplemented") I(unknown, "unknown") I(SendBloons, "SendBloons")
    I(ActivatePower, "ActivatePower") I(Opponent, "Opponent") I(InstantUse, "InstantUse") I(TowerMode, "Tower")
    I(TargetTower, "TargetTower") I(Plasma, "Plasma")
    I(R_MATCH_OVER, "match_over") I(R_UNKNOWN_SEND, "unknown_send") I(R_SEND_LOCKED, "send_locked")
    I(R_MODIFIER_LOCKED, "modifier_locked") I(R_QUEUE_FULL, "queue_full") I(R_INSUFFICIENT_CASH, "insufficient_cash")
    I(R_NOT_IN_LOADOUT, "not_in_loadout") I(R_POWER_NO_USES, "power_no_uses") I(R_POWER_LOCKED, "power_locked")
    I(R_POWER_NOT_READY, "power_not_ready") I(R_UNSUPPORTED, "unsupported")
#undef I
    k_mega_boost = intern("BloonPower_MegaBoost");
    k_upgrade_bloon = intern("UpgradeBloon");
    k_player_damage = intern("player_damage");
    k_boost_reducer = intern("boost_reducer");
}

// ------------------------------------------------------------------------------------------------------------
// context helpers
// ------------------------------------------------------------------------------------------------------------

void Ctx::emit(int kind, int player, int side, Dict data) {
    EvRec e;
    e.kind = kind;
    e.tick = tick;
    e.has_player = player >= 0;
    e.player = player;
    e.has_side = side >= 0;
    e.side = side;
    e.data = std::move(data);
    s.new_events.push_back(std::move(e));
}

// StepContext.report_unimplemented / report_unknown (once per match per name); `what_kind` = K::unimplemented or
// K::unknown, `name` = what / knob. The UNKNOWN_FALLBACK detail is not modelled: reaching an UNKNOWN with the
// default knobs means the fast path has gone somewhere the support check should have refused.
void Ctx::report(int what_kind, int name, int detail) {
    std::vector<int>* set = nullptr;
    for (auto& p : s.reported.sets)
        if (p.first == what_kind) set = &p.second;
    if (!set) {
        s.reported.sets.emplace_back(what_kind, std::vector<int>());
        set = &s.reported.sets.back().second;
    }
    if (std::find(set->begin(), set->end(), name) != set->end()) return;
    set->push_back(name);
    Dict data;
    if (what_kind == K::unimplemented) {
        data.push_back(KV{K::what, Val::st(name)});
        emit(K::EV_UNIMPLEMENTED, -1, -1, std::move(data));
    } else {
        data.push_back(KV{K::knob, Val::st(name)});
        data.push_back(KV{K::detail, Val::st(detail >= 0 ? detail : K::empty)});
        emit(K::EV_UNKNOWN_FALLBACK, -1, -1, std::move(data));
    }
}

void Stats::bump_int(int key, i64 amount) {
    Stat* s = find(key);
    if (!s) {
        Stat ns;
        ns.key = key;
        ns.v = Val::in(amount);
        e.push_back(std::move(ns));
        return;
    }
    if (s->v.t == Val::FLT) s->v.f = s->v.f + (double)amount;
    else s->v.i += amount;
}
void Stats::bump_float(int key, double amount) {
    Stat* s = find(key);
    if (!s) {
        Stat ns;
        ns.key = key;
        ns.v = Val::fl(0.0 + amount);  // stats.get(key, 0) + amount -> float
        e.push_back(std::move(ns));
        return;
    }
    if (s->v.t == Val::INT) s->v = Val::fl((double)s->v.i + amount);
    else s->v.f = s->v.f + amount;
}
void Stats::map_add(int key, i64 sub, const Val& amount) {
    Stat* s = find(key);
    if (!s) {
        Stat ns;
        ns.key = key;
        ns.kind = Stat::MAP;
        e.push_back(std::move(ns));
        s = &e.back();
    }
    for (auto& kv : s->map) {
        if (kv.first == sub) {
            if (kv.second.t == Val::FLT || amount.t == Val::FLT) {
                double a = kv.second.t == Val::FLT ? kv.second.f : (double)kv.second.i;
                double b = amount.t == Val::FLT ? amount.f : (double)amount.i;
                kv.second = Val::fl(a + b);
            } else {
                kv.second.i += amount.i;
            }
            return;
        }
    }
    if (amount.t == Val::FLT) s->map.emplace_back(sub, Val::fl(0.0 + amount.f));
    else s->map.emplace_back(sub, Val::in(amount.i));
}

// ------------------------------------------------------------------------------------------------------------
// rng streams (bloonsim.rng.RngStreams / Stream)
// ------------------------------------------------------------------------------------------------------------

static u64 fnv1a64(const std::string& s) {
    u64 h = 0xCBF29CE484222325ull;
    for (unsigned char ch : s) {
        h ^= ch;
        h *= 0x100000001B3ull;
    }
    return h;
}
static u64 splitmix64(u64 x) {
    u64 z = x + 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}
u64 stream_next_u64(State& s, int name) {
    u64* st = nullptr;
    for (auto& p : s.streams)
        if (p.first == name) st = &p.second;
    if (!st) {
        s.streams.emplace_back(name, splitmix64(s.rng_seed ^ fnv1a64(str_of(name))));
        st = &s.streams.back().second;
    }
    *st = *st + 0x9E3779B97F4A7C15ull;
    u64 z = *st;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}
i64 stream_minstd_seed(State& s, int name) {
    const u64 n = (u64)(MINSTD_M - 1);
    // limit = 2^64 - (2^64 % n)
    u64 rem = (u64)(((unsigned __int128)1 << 64) % n);
    unsigned __int128 limit = ((unsigned __int128)1 << 64) - rem;
    for (;;) {
        u64 v = stream_next_u64(s, name);
        if ((unsigned __int128)v < limit) return 1 + (i64)(v % n);
    }
}

// ------------------------------------------------------------------------------------------------------------
// network (match.network)
// ------------------------------------------------------------------------------------------------------------

void post(Ctx& c, i64 sender, int kind, Dict payload, double latency) {
    NetMsg m;
    m.deliver_at = c.s.time() + (latency < 0.0 ? c.s.network_latency : latency);
    m.seq = c.s.net_seq++;
    m.sender = sender;
    m.kind = kind;
    m.payload = std::move(payload);
    m.posted_tick = c.tick;
    auto& net = c.s.network;
    size_t pos = net.size();
    // insort(key=(deliver_at, seq)): after every key <= the new one
    for (size_t i = 0; i < net.size(); i++) {
        if (net[i].deliver_at > m.deliver_at || (net[i].deliver_at == m.deliver_at && net[i].seq > m.seq)) {
            pos = i;
            break;
        }
    }
    net.insert(net.begin() + pos, std::move(m));
}

static i64 payload_int(const Dict& d, int k, i64 dflt) {
    const Val* v = dget(d, k);
    if (!v) return dflt;
    if (v->t == Val::INT) return v->i;
    if (v->t == Val::BOOL) return v->b;
    if (v->t == Val::FLT) return py_int(v->f);
    return dflt;
}
static double payload_float(const Dict& d, int k) {
    const Val* v = dget(d, k);
    if (!v) return 0.0;
    if (v->t == Val::FLT) return v->f;
    if (v->t == Val::INT) return (double)v->i;
    if (v->t == Val::BOOL) return v->b ? 1.0 : 0.0;
    return 0.0;
}
static bool payload_bool(const Dict& d, int k) {
    const Val* v = dget(d, k);
    if (!v) return false;
    if (v->t == Val::BOOL) return v->b;
    if (v->t == Val::INT) return v->i != 0;
    if (v->t == Val::FLT) return v->f != 0.0;
    if (v->t == Val::STR) return !str_of(v->s).empty();
    return false;
}

// ApplyBloonSpawnModifier on field `target` (match.powers.on_message -> _fire_power_tasks)
static void bloon_boost_arrival(Ctx& c, const NetMsg& m) {
    const Val* pv = dget(m.payload, K::power);
    int pname = pv->s;
    const PowerDef& pd = c.d.powers[c.d.power_index.at(pname)];
    i64 target = payload_int(m.payload, K::target, 1 - m.sender);
    i64 caster = payload_int(m.payload, K::caster, m.sender);
    Side& side = c.s.sides[target];
    if (pname == k_mega_boost) {
        // [pw-bloon] ActivateBloonBoost @0x1004d4f36: the hard-coded modifier (Persists -1, remaining 10.0,
        // UpgradeBloon 1 up to ZOMG, Affects natural | sent), then ApplyModifierToWaves (affects & 4)
        SpawnModifier mb;
        mb.id = c.s.new_id();
        mb.source = pname;
        mb.owner_player = caster;
        mb.remaining = f32(10.0);
        mb.affects = 6;
        mb.params.push_back(KV{k_upgrade_bloon, Val::in(1)});
        side.spawn_modifiers.push_back(mb);
        if (mb.affects & 4)
            for (auto& w : side.spawner.send_queue)
                w.modifiers.push_back(WaveModifier{mb.id, mb.interval_multiplier, f32(mb.remaining)});
    }
    if (!pd.has_spawn_mod) return;  // _fire_power_tasks: no ApplyBloonSpawnModifier task (Mega Boost: Effect only)
    SpawnModifier sm;
    sm.id = c.s.new_id();
    sm.source = pd.name;
    sm.owner_player = caster;
    sm.remaining = f32(pd.sm_duration);
    sm.affects = pd.sm_affects;
    sm.speed_multiplier = pd.sm_speed;
    sm.interval_multiplier = pd.sm_interval;
    sm.health_multiplier = pd.sm_health;
    sm.affects_children = pd.sm_affects_children;
    sm.persists = pd.sm_persists;
    sm.params = pd.sm_params;
    side.spawn_modifiers.push_back(sm);
    for (auto& w : side.spawner.send_queue)
        w.modifiers.push_back(WaveModifier{sm.id, sm.interval_multiplier, sm.remaining});
}

static void deliver_messages(Ctx& c) {
    State& s = c.s;
    double now = s.time();
    while (!s.network.empty()) {
        NetMsg& m0 = s.network.front();
        if (m0.deliver_at > now || m0.posted_tick >= c.tick) break;
        NetMsg m = std::move(m0);
        s.network.erase(s.network.begin());
        if (m.kind == K::net_tick) {
            Player& rx = s.players[1 - m.sender];
            rx.has_sync_cash = true;
            rx.synced_cash = payload_float(m.payload, K::cash);
            rx.has_sync_income = true;
            rx.synced_income = payload_float(m.payload, K::income);
        } else if (m.kind == K::lives) {
            Player& rx = s.players[1 - m.sender];
            rx.has_sync_lives = true;
            rx.synced_lives = payload_int(m.payload, K::lives, 0);
        } else if (m.kind == K::sent_wave) {
            i64 receiver = 1 - m.sender;
            const Val* bs = dget(m.payload, K::bloonset);
            bool camo = payload_bool(m.payload, K::camo), regrow = payload_bool(m.payload, K::regrow);
            bool ok = enqueue_sent_wave(c, s.sides[receiver], bs->s, camo, regrow, m.sender);
            if (c.d.rules.bloon_spawn_send_to_self)  // [pwf] network.deliver_sent_wave: the sender's own field too
                enqueue_self_wave(c, s.sides[(size_t)m.sender], bs->s, camo, regrow, m.sender);
            Dict data;
            data.push_back(KV{K::bloonset, Val::st(bs->s)});
            data.push_back(KV{K::camo, Val::bo(camo)});
            data.push_back(KV{K::regrow, Val::bo(regrow)});
            data.push_back(KV{K::accepted, Val::bo(ok)});
            data.push_back(KV{K::posted_tick, Val::in(m.posted_tick)});
            c.emit(K::EV_SEND_QUEUED, (int)m.sender, (int)receiver, std::move(data));
        } else if (m.kind == K::bloon_boost) {
            bloon_boost_arrival(c, m);
        } else if (m.kind == K::round_complete) {
            handle_round_complete(c, m);
        } else if (m.kind == K::host_start_round) {
            // no effect (synced clocks)
        } else if (m.kind == k_player_damage) {  // [sim-cobra] special._on_player_damage: the victim is 1 - sender
            static const int k_mh = intern("min_health");
            apply_player_damage(c, 1 - m.sender, payload_int(m.payload, K::amount, 0), payload_int(m.payload, k_mh, 0));
        } else if (pw_on_message(c, m)) {  // [package 8] sabotage_power / power_effect (fs_powers.cpp)
        } else {
            c.report(K::unimplemented, intern("net:" + str_of(m.kind)));
        }
    }
}

// ------------------------------------------------------------------------------------------------------------
// economy (match.economy)
// ------------------------------------------------------------------------------------------------------------

static void add_cash_income(Ctx& c, int player, double amount) {
    Player& p = c.s.players[player];
    double mult = pw_money_mult(c.s, player, K::income);  // [package 8] Eco Nerf / Eco Choke (GetMoneyMult)
    if (mult != 1.0) amount = amount * mult;
    p.cash += amount;
    p.stats.bump_float(K::cash_income, amount);
    Dict data;
    data.push_back(KV{K::amount, Val::fl(amount)});
    data.push_back(KV{K::cash, Val::fl(p.cash)});
    c.emit(K::EV_INCOME_PAID, player, -1, std::move(data));
}

static bool spend(Ctx& c, int player, double amount) {
    Player& p = c.s.players[player];
    if (!(amount <= p.cash)) return false;
    p.cash -= amount;
    p.stats.bump_float(K::spent, amount);
    return true;
}

static double clamp_income(const Data& d, double income) {
    double mn = d.rules.min_give_cash_amount;
    if (mn > income) income = mn;  // Python max(income, min)
    if (d.rules.max_give_cash_amount > 0) {
        double mx = d.rules.max_give_cash_amount;
        if (mx < income) income = mx;  // Python min(income, max)
    }
    return income;
}

static void update_income(Ctx& c, int player, double delta) {
    Player& p = c.s.players[player];
    double before = p.income;
    p.income = clamp_income(c.d, p.income + delta);
    p.stats.bump_float(K::income_delta, p.income - before);
    Dict data;
    data.push_back(KV{K::delta, Val::fl(delta)});
    data.push_back(KV{K::income, Val::fl(p.income)});
    c.emit(K::EV_INCOME_CHANGED, player, -1, std::move(data));
}

void lose_lives(Ctx& c, i64 player, i64 amount) {
    Player& p = c.s.players[player];
    p.lives -= amount;
    p.stats.bump_int(K::lives_lost, amount);
    if (p.lives <= 0) {
        p.lives = 0;
        p.game_over = true;
    }
    Dict data;
    data.push_back(KV{K::amount, Val::in(amount)});
    data.push_back(KV{K::lives, Val::in(p.lives)});
    c.emit(K::EV_LIVES_LOST, (int)player, (int)player, std::move(data));
    Dict pl;
    pl.push_back(KV{K::lives, Val::in(p.lives)});
    post(c, player, K::lives, std::move(pl));
}

// [sim-lives-native] economy.give_lives (CGame::HandleEvent(CGiveLivesEvent*) @0x100217dd0): nothing once the game
// is over (a mirror field is refused by bridge.config_reason); with `limit_health` (Collectable LimitHealth) and
// u32(lives + n) > u32(HealthLimit), n = HealthLimit - lives (negative when already above the cap); AddHealth turns
// n >= 1001 into -2 (anti-cheat); then LIVES_GAINED and network event 9 with the new total, as lose_lives. Returns n.
i64 give_lives(Ctx& c, int player, i64 amount, bool limit_health) {
    Player& p = c.s.players[(size_t)player];
    if (p.game_over) return 0;
    i64 n = amount;
    if (limit_health) {
        const i64 cap = (i64)((u64)c.d.rules.health_limit & 0xFFFFFFFFull);
        if ((i64)((u64)(p.lives + n) & 0xFFFFFFFFull) > cap) n = cap - p.lives;
    }
    if (n >= 0x3E9) n = -2;
    p.lives += n;
    Dict data;
    data.push_back(KV{K::amount, Val::in(n)});
    data.push_back(KV{K::lives, Val::in(p.lives)});
    c.emit(K::EV_LIVES_GAINED, player, player, std::move(data));
    Dict pl;
    pl.push_back(KV{K::lives, Val::in(p.lives)});
    post(c, player, K::lives, std::move(pl));
    return n;
}

static void process_income(Ctx& c) {
    int slot = c.slot;
    Player& p = c.s.players[slot];
    if (p.game_over) return;
    double period = f32(c.d.rules.give_cash_timer);
    p.income_timer = f32(p.income_timer + DT);
    if (p.income_timer >= period) {
        p.income_timer = f32(p.income_timer - period);
        add_cash_income(c, slot, p.income * p.income_multiplier);
        pw_on_cash_bonus(c, slot);  // [package 8] CCashBonusGiven: Eco Amplifier (fs_powers.cpp)
    }
    p.net_tick_timer = f32(p.net_tick_timer + DT);
    if (p.net_tick_timer >= f32(2.0)) {
        p.net_tick_timer = f32(p.net_tick_timer - f32(2.0));
        Dict pl;
        pl.push_back(KV{K::cash, Val::fl(p.cash)});
        pl.push_back(KV{K::income, Val::fl(p.income)});
        pl.push_back(KV{K::game_time, Val::fl(p.game_time)});
        pl.push_back(KV{K::round, Val::in(c.s.round.current)});
        post(c, slot, K::net_tick, std::move(pl));
    }
}

// ------------------------------------------------------------------------------------------------------------
// powers (match.powers)
// ------------------------------------------------------------------------------------------------------------

// powers.cooldown_of: f32(max(MaxCooldown - sum of the player's towers' boost_reducer[category], MinCooldown));
// [sim-cobra] the reducers are the Cobra 3/x (Tower 5) and x/3 (Bloon 10) BoostReducer flags (fs_tasks.cpp; the
// bridge admits only a str-keyed dict of floats; fs_obs.cpp power_cooldown is the same sum)
static double cooldown_of(const State& s, const Data& d, int player, int pidx) {
    const PowerDef& pd = d.powers[pidx];
    double red = 0.0;
    for (auto& t : s.sides[(size_t)player].towers) {
        if (!t.flag_boost_reducer) continue;  // (the key is absent)
        const Val* r = dget(t.flags, k_boost_reducer);
        if (!r || r->t != Val::DICT) continue;  // `if red:` (a falsy value; a non-dict is refused by the bridge)
        const Val* v = dget(r->d, pd.category);
        if (!v) continue;  // red.get(category, 0.0)
        if (v->t == Val::FLT) red += v->f;
        else if (v->t == Val::INT) red += (double)v->i;
        else if (v->t == Val::BOOL) red += v->b ? 1.0 : 0.0;
    }
    double a = pd.max_cooldown - red, b = pd.min_cooldown;
    return f32(a >= b ? a : b);
}

static void process_profile(Ctx& c) {
    int slot = c.slot;
    Player& p = c.s.players[slot];
    for (auto& t : p.powers) {
        double cd = cooldown_of(c.s, c.d, slot, t.pidx);
        if (t.elapsed < cd) t.elapsed = f32(t.elapsed + DT);
    }
    if (p.global_power_lock > 0.0) p.global_power_lock = f32(p.global_power_lock - DT);
    p.game_time += DT;
}

// ------------------------------------------------------------------------------------------------------------
// round hooks and towers (none without towers)
// ------------------------------------------------------------------------------------------------------------

// phases.ROUND_START_HOOKS: weapons.on_round_start, powers.on_round_start (a no-op in Boosts Only)
void on_round_start_hooks(Ctx& c, int slot) {
    int prev = c.slot;
    c.slot = slot;
    weapons_on_round_start(c, slot);
    c.slot = prev;
}
// phases.ROUND_END_HOOKS: tasks.on_round_end
void on_round_end_hooks(Ctx& c, int slot) {
    int prev = c.slot;
    c.slot = slot;
    tasks_on_round_end(c, slot);
    c.slot = prev;
}
bool any_towers(const State& s) {
    for (auto& sd : s.sides)
        if (!sd.towers.empty()) return true;
    return false;
}
void reseed_all_towers(State& s) { reseed_all_towers_impl(s); }

// ------------------------------------------------------------------------------------------------------------
// END_CHECK
// ------------------------------------------------------------------------------------------------------------

static void check_match_end(Ctx& c) {
    State& s = c.s;
    if (s.result.set) return;
    std::vector<i64> dead;
    for (auto& p : s.players)
        if (p.game_over) dead.push_back(p.index);
    ResultRec r;
    if (dead.size() == 2) { r.set = true; r.has_winner = false; r.reason = K::both_dead; }
    else if (dead.size() == 1) { r.set = true; r.has_winner = true; r.winner = 1 - dead[0]; r.reason = K::lives_reason; }
    else if (s.has_max_round && s.round.current > s.max_round) { r.set = true; r.reason = K::limit; }
    else if (s.has_max_ticks && c.tick + 1 >= s.max_ticks) { r.set = true; r.reason = K::limit; }
    if (r.set) {
        r.tick = c.tick;
        r.round = s.round.current;
        s.result = r;
        Dict data;
        data.push_back(KV{K::winner, Val::opt_int(r.has_winner, r.winner)});
        data.push_back(KV{K::reason, Val::st(r.reason)});
        data.push_back(KV{K::round, Val::in(r.round)});
        c.emit(K::EV_MATCH_ENDED, -1, -1, std::move(data));
    }
}

// ------------------------------------------------------------------------------------------------------------
// natively applied actions (match.sends.buy_send, match.powers.activate_power for Bloon Boost)
// ------------------------------------------------------------------------------------------------------------

static bool native_kind(const State& s, const PendingAction& a) {
    if (a.kind == 1) return true;
    if (a.kind == 2) {
        auto it = s.data->power_index.find(a.power);
        if (it == s.data->power_index.end()) return false;
        if (s.data->powers[it->second].category == K::Bloon) return true;
        return pw_native(*s.data, a.power) && pw_precheck(s, a);  // [pkg8] fs_powers.cpp (Tower Mega Boost's pass)
    }
    return false;
}

bool due_actions_native(const State& s) {
    for (auto& a : s.pending) {
        if (a.tick > s.tick) break;
        if (a.kind >= 3) continue;  // [C3] tower actions: tower_actions_precheck (fs_actions.cpp)
        if (!native_kind(s, a)) return false;
    }
    return tower_actions_precheck(s);
}

static ActionRes make_result(Ctx& c, const PendingAction& a, bool ok, int reason) {
    ActionRes r;
    r.tick = c.tick;
    r.player = a.player;
    r.seq = a.seq;
    PyObject* act = PyObject_GetAttrString(a.obj, "action");  // new ref
    r.action = act;
    r.accepted = ok;
    r.reason = reason;
    return r;
}

static ActionRes do_send(Ctx& c, const PendingAction& a) {
    const Data& d = c.d;
    int player = (int)a.player;
    auto it = d.send_index.find(a.bloonset);
    if (it == d.send_index.end()) return make_result(c, a, false, K::R_UNKNOWN_SEND);
    const SendDef& sd = d.sends[it->second];
    const Rules& r = d.rules;
    i64 rnd = c.s.sides[player].round.round;
    i64 v = sd.unlock_round_file + r.bloon_unlock_round_offset;
    if (v < 0) v = 0;
    i64 ur = py_int(f32(f32((double)v) * f32(r.bloon_unlock_round_multiplier))) - c.s.players[player].send_unlock_reducers;
    if (ur < 0) ur = 0;
    bool unlocked = r.can_send_bloons && rnd >= ur;
    bool moab = sd.moab;
    bool camo_ok = rnd >= r.camo_unlock_round;  // MOAB-class accepts the toggles (match.sends.quote)
    bool regrow_ok = !r.disable_regen_bloons && rnd >= r.regen_unlock_round;
    bool allowed = (!a.camo || camo_ok) && (!a.regrow || regrow_ok);
    double m = pw_send_cost_mult(c.s.sides[player], r, a.camo, a.regrow, moab);  // [package 8] Budget Bloons
    double cost = f32(m * f32(sd.cost));
    double base = f32(sd.income_change);
    double mul = f32(r.bloon_spawn_income_mul);
    double eco;
    if (owns_monkey_town(c.s, player)) {
        double mt = r.monkey_town_income_multiplier;
        eco = f32((base >= 0.0 ? (1.0 + mt) : (1.0 - mt)) * base * mul);
    } else {
        eco = f32(mul * base);
    }
    eco = pw_send_eco(c.s.sides[player], eco);  // [package 8] IncomeNegative / IncomePositiveMultiplier
    if (!unlocked) return make_result(c, a, false, K::R_SEND_LOCKED);
    if (!allowed) return make_result(c, a, false, K::R_MODIFIER_LOCKED);
    // [send-split] match.network.transit_latency: a recorded send's own transit (delivered transit ticks later)
    double lat = a.transit_latency();
    if (queued_against(c.s, player, lat) >= 5) return make_result(c, a, false, K::R_QUEUE_FULL);
    if (!spend(c, player, cost)) {
        // [C10-1] the shadowed attacker earns no field cash: its cash is at most the two-field cash, so a refusal for
        // cash may be an acceptance there (an accepted purchase is accepted there too); exact when S's field pays
        // nothing without S's actions (sh_cash_exact)
        if (player == c.s.sh_slot && !c.s.sh_cash_exact) c.s.shadow_mark(SB_CASH);
        ActionRes res = make_result(c, a, false, K::R_INSUFFICIENT_CASH);
        res.info.push_back(KV{K::cost, Val::fl(cost)});
        return res;
    }
    // [C10-1] a send of the defender lands on the attacker's field (shadow: invalid; recording: tainted reference)
    if (c.s.sh_slot >= 0 && player != c.s.sh_slot) c.s.shadow_mark(SB_L_SEND);
    else if (c.s.ref_slot >= 0 && player != c.s.ref_slot && !c.s.ref_taint) c.s.ref_taint = SB_L_SEND;
    update_income(c, player, eco);
    mirror_record(c.s, player, a.bloonset, a.camo, a.regrow, lat);  // [send-mirror]
    Dict pl;
    pl.push_back(KV{K::bloonset, Val::st(a.bloonset)});
    pl.push_back(KV{K::camo, Val::bo(a.camo)});
    pl.push_back(KV{K::regrow, Val::bo(a.regrow)});
    post(c, player, K::sent_wave, std::move(pl), lat);
    Stats& st = c.s.players[player].stats;
    st.bump_int(K::sends, 1);
    st.bump_float(K::send_cost, cost);
    st.bump_float(K::send_eco, eco);
    Dict data;
    data.push_back(KV{K::bloonset, Val::st(a.bloonset)});
    data.push_back(KV{K::camo, Val::bo(a.camo)});
    data.push_back(KV{K::regrow, Val::bo(a.regrow)});
    data.push_back(KV{K::cost, Val::fl(cost)});
    data.push_back(KV{K::income_change, Val::fl(eco)});
    c.emit(K::EV_SEND_PURCHASED, player, 1 - player, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::cost, Val::fl(cost)});
    res.info.push_back(KV{K::income_change, Val::fl(eco)});
    return res;
}

static ActionRes do_power(Ctx& c, const PendingAction& a) {
    if (pw_native(c.d, a.power)) return pw_activate(c, a);  // [package 8] Tower / Track powers: fs_powers.cpp
    int player = (int)a.player;
    Player& p = c.s.players[player];
    PowerTracker* t = nullptr;
    for (auto& tr : p.powers)
        if (tr.power == a.power) { t = &tr; break; }
    if (!t) return make_result(c, a, false, K::R_NOT_IN_LOADOUT);
    if (pw_ui_disabled(c.s, player, PWF_POWERS)) return make_result(c, a, false, K::R_POWER_LOCKED);  // Power Lock
    if (t->uses >= t->max_uses) return make_result(c, a, false, K::R_POWER_NO_USES);
    if (p.global_power_lock > 0.0) return make_result(c, a, false, K::R_POWER_LOCKED);
    if (t->elapsed < cooldown_of(c.s, c.d, player, t->pidx)) return make_result(c, a, false, K::R_POWER_NOT_READY);
    const PowerDef& pd = c.d.powers[t->pidx];
    t->uses += 1;
    t->elapsed = 0.0;
    p.global_power_lock = f32(c.d.rules.power_global_cooldown);
    int opponent = 1 - player;
    // category Bloon (native_kind): post the bloon_boost message
    Dict pl;
    pl.push_back(KV{K::power, Val::st(pd.name)});
    pl.push_back(KV{K::source, Val::st(pd.name)});
    pl.push_back(KV{K::caster, Val::in(player)});
    pl.push_back(KV{K::target, Val::in(opponent)});
    post(c, player, K::bloon_boost, std::move(pl), a.transit_latency());  // [send-split] a recorded power's transit
    PyObject* act = PyObject_GetAttrString(a.obj, "action");
    PyObject* ax = PyObject_GetAttrString(act, "x");
    PyObject* ay = PyObject_GetAttrString(act, "y");
    Py_DECREF(act);
    Val vx, vy;
    val_from_py(ax, &vx);
    val_from_py(ay, &vy);
    Py_XDECREF(ax);
    Py_XDECREF(ay);
    Dict data;
    data.push_back(KV{K::power, Val::st(pd.name)});
    data.push_back(KV{K::category, Val::st(pd.category)});
    data.push_back(KV{K::uses, Val::in(t->uses)});
    data.push_back(KV{K::x, vx});
    data.push_back(KV{K::y, vy});
    c.emit(K::EV_POWER_ACTIVATED, player, opponent, std::move(data));
    ActionRes res = make_result(c, a, true, -1);
    res.info.push_back(KV{K::power, Val::st(pd.name)});
    res.info.push_back(KV{K::uses, Val::in(t->uses)});
    return res;
}

// [C10-1] a power of category Bloon (Bloon Boost: its effect lands on the opponent's field)
static bool bloon_power(const Data& d, int power) {
    auto it = d.power_index.find(power);
    return it != d.power_index.end() && d.powers[it->second].category == K::Bloon;
}

// [C10-1] the shadow_bad marks of an action about to apply (docs/simulator/C10_PLAN_2026-10-21.md §2.1 step 1).
// The shadowed attacker S may only buy sends and Bloon Boost (its frozen field cannot apply anything else; a tower
// action or a Tower / Track power of S would change S's field and with it S's round completions). An action of the
// defender L naming a tower id created inside the fork names a relabelled id (the record would differ in its text);
// one naming a tower of S gets a reject reason that reads S's tower list (fs_actions.cpp find_tower).
// On a recording fork (Sim.record_reference) the same S rule and the L_SEND / L_BOOST marks taint the reference
// instead: its S field then followed something a shadow fork of the base may not have.
static void shadow_mark_or_taint(State& s, int why) {
    if (s.sh_slot >= 0) s.shadow_mark(why);
    else if (!s.ref_taint) s.ref_taint = why;
}
static void shadow_check_action(Ctx& c, const PendingAction& a) {
    State& s = c.s;
    const int S = s.sh_slot >= 0 ? s.sh_slot : s.ref_slot;
    if (a.player == S) {
        if (!(a.kind == 1 || (a.kind == 2 && bloon_power(c.d, a.power)))) shadow_mark_or_taint(s, SB_S_ACTION);
        return;
    }
    if (s.sh_slot < 0) return;  // the id checks concern a shadow fork's record only
    // the tower-id kinds (fs_actions.cpp PendingKind): 4 UpgradeTower, 5 SellTower, 6 SetTargeting, 7 SetAimPoint,
    // 8 UseAbility (+ target_tower), 9 TowerCommand, 11 WithdrawBank
    const int k = a.kind;
    if (!(k >= 4 && k <= 9) && k != 11) return;
    auto check = [&](i64 id) {
        if (id >= s.sh_id0) s.shadow_mark(SB_NEW_ID);
        else if (!s.sides[(size_t)a.player].tower(id) && s.sides[(size_t)S].tower(id)) s.shadow_mark(SB_L_FOREIGN);
    };
    check(a.tower_id);
    if (k == 8 && a.has_target_tower) check(a.target_tower);
}

static void apply_pending_actions(Ctx& c) {
    State& s = c.s;
    size_t n = 0;
    while (n < s.pending.size() && s.pending[n].tick <= c.tick) n++;
    if (n == 0) return;
    std::vector<PendingAction> due(s.pending.begin(), s.pending.begin() + n);
    for (auto& a : due) Py_XINCREF(a.obj);
    for (size_t i = 0; i < n; i++) Py_XDECREF(s.pending[i].obj);
    s.pending.erase(s.pending.begin(), s.pending.begin() + n);
    for (auto& a : due) {
        ActionRes res;
        if (s.result.set || s.players[a.player].game_over) res = make_result(c, a, false, K::R_MATCH_OVER);
        else {
            const int S = s.sh_slot >= 0 ? s.sh_slot : s.ref_slot;  // [C10-1] shadow / recording fork
            if (S >= 0) shadow_check_action(c, a);  // before the action applies
            if (a.kind == 1) res = do_send(c, a);
            else if (a.kind == 2) res = do_power(c, a);
            else res = apply_tower_action(c, a);  // [C3] fs_actions.cpp
            // [C10-1] an accepted Bloon-category power of the defender lands on the attacker's field
            if (S >= 0 && a.kind == 2 && res.accepted && a.player != S && bloon_power(c.d, a.power))
                shadow_mark_or_taint(s, SB_L_BOOST);
        }
        if (!res.accepted) {
            Dict data;
            data.push_back(KV{K::action, Val::st(a.kind == 1 ? K::SendBloons
                                                 : a.kind == 2 ? K::ActivatePower : pending_action_name(a.kind))});
            data.push_back(KV{K::seq, Val::in(a.seq)});
            data.push_back(KV{K::reason, res.reason >= 0 ? Val::st(res.reason) : Val::none()});
            c.emit(K::EV_ACTION_REJECTED, (int)a.player, -1, std::move(data));
        }
        s.new_results.push_back(std::move(res));
        Py_XDECREF(a.obj);
        a.obj = nullptr;
    }
}

// ------------------------------------------------------------------------------------------------------------
// the tick
// ------------------------------------------------------------------------------------------------------------

void step_tick(State& s, bool skip_apply) {
    FS_PROF(PR_TICK);
#ifdef FS_PROFILE
    const uint64_t prof_t0 = prof_now();  // [C10-1 step 0] per-slot accumulators (fs_prof.h)
#endif
    Ctx c(s, s.tick);
    for (auto& sd : s.sides) sd.grid.valid = false;  // StepContext.scratch is per tick
    {
        FS_PROF(PR_APPLY);
        if (!skip_apply) apply_pending_actions(c);
        apply_cursor(s);  // match.match.apply_cursor (end of APPLY_ACTIONS; idempotent): fs_aircraft.cpp
    }
    {
        FS_PROF(PR_NETWORK);
        deliver_messages(c);
    }
    {
        FS_PROF(PR_ROUND_TIMERS);
        process_round_start_timers(c);
        if (s.sh_slot >= 0) shadow_after_timers(c);  // [C10-1] a missed reference start, the reference's end
    }
    for (int slot = 0; slot < 2; slot++) {
        if (s.players[slot].game_over) continue;
        c.slot = slot;
        if (__builtin_expect(slot == s.sh_slot, 0)) {
            // [C10-1] the shadowed attacker field: BLOONS .. CLEAN_TARGETS are not run (the fork reads only the
            // defender's field); the profile (power timers, game time), the round-end oracle (fs_round.cpp) and the
            // income (payouts, net_tick) run as for any slot, at the same point of the tick
            FS_PROF(PR_REST);
            process_profile(c);
            process_round_end_check(c);
            process_income(c);
            continue;
        }
#ifdef FS_PROFILE
        const uint64_t prof_s0 = prof_now();
#endif
        {
            FS_PROF(PR_BLOONS);
            process_bloons(c);
        }
        {
            FS_PROF(PR_TASKS);
            process_live_tasks(c);
        }
        {
            FS_PROF(PR_TOWERS);
            process_towers(c);
        }
        {
            FS_PROF(PR_SPAWNING);
            process_spawning(c);
        }
        {
            FS_PROF(PR_AIRCRAFT);
            process_aircraft(c);  // AIRCRAFT (engine.subtowers.process_aircraft): fs_aircraft.cpp
        }
        {
            FS_PROF(PR_CLEAN);
            clean_targets(c);
        }
#ifdef FS_PROFILE
        const uint64_t prof_s1 = prof_now();
        g_prof.slot_field_ns[slot] += (double)(prof_s1 - prof_s0);
#endif
        FS_PROF(PR_REST);
        process_profile(c);
        process_round_end_check(c);
        process_income(c);
#ifdef FS_PROFILE
        g_prof.slot_rest_ns[slot] += (double)(prof_now() - prof_s1);
#endif
    }
    c.slot = -1;
    check_match_end(c);
    s.tick += 1;
#ifdef FS_PROFILE
    g_prof.ticks++;
    g_prof.tick_ns += (double)(prof_now() - prof_t0);
#endif
}

// ------------------------------------------------------------------------------------------------------------
// State lifetime (owned Python references)
// ------------------------------------------------------------------------------------------------------------

State::State(const State& o)
    : data(o.data), players(o.players), sides(o.sides), rng_seed(o.rng_seed), streams(o.streams), tick(o.tick),
      round(o.round), next_id(o.next_id), pending(o.pending), action_seq(o.action_seq), new_results(o.new_results),
      network(o.network), net_seq(o.net_seq), new_events(o.new_events), result(o.result), reported(o.reported),
      max_round(o.max_round), max_ticks(o.max_ticks), has_max_round(o.has_max_round),
      has_max_ticks(o.has_max_ticks), network_latency(o.network_latency), host_slot(o.host_slot), rc_transit(o.rc_transit),
      // [C10-1] a clone of a recording fork records on (its own copy); a clone of a shadow fork stays a shadow fork
      // (the kill `income` lookahead sub-forks) with the same reference and progress
      ref_slot(o.ref_slot), ref_rec(o.ref_rec), sh_slot(o.sh_slot), sh_ref(o.sh_ref), sh_bad(o.sh_bad),
      sh_off(o.sh_off), sh_k(o.sh_k), sh_ci(o.sh_ci), sh_cur(o.sh_cur), sh_deadline(o.sh_deadline),
      sh_id0(o.sh_id0), sh_static(o.sh_static), ref_taint(o.ref_taint), sh_cash_exact(o.sh_cash_exact) {
    for (auto& p : players) Py_XINCREF(p.loadout);
    for (auto& sd : sides) { Py_XINCREF(sd.target_exclude); Py_XINCREF(sd.damage_exclude); }
    for (auto& a : pending) Py_XINCREF(a.obj);
    for (auto& r : new_results) Py_XINCREF(r.action);
    // [package 3] a clone owns its own copies of the removed user towers of pending RandomFires (shared per tower
    // within the side, as the Python clone's pickle keeps one object)
    for (auto& sd : sides) {
        std::vector<std::pair<const Tower*, std::shared_ptr<Tower>>> m;
        auto fix = [&](Task& k) {
            if ((k.kind == TK_PW_FOT || k.kind == TK_PW_WIPE) && k.pw->user_tower) {  // [B-147] one task per tower
                k.pw->user_tower = std::make_shared<Tower>(*k.pw->user_tower);
                return;
            }
            if (k.kind != TK_RANDOMFIRE || !k.c->user_tower) return;  // [C10-6] a RandomFire owns its box
            const Tower* old = k.c->user_tower.get();
            for (auto& p : m)
                if (p.first == old) { k.c->user_tower = p.second; return; }
            auto n = std::make_shared<Tower>(*old);
            m.emplace_back(old, n);
            k.c->user_tower = n;
        };
        for (auto& k : sd.tasks) fix(k);
        for (auto& k : sd.pending_tasks) fix(k);
    }
}

State::~State() {
    for (auto& p : players) Py_XDECREF(p.loadout);
    for (auto& sd : sides) { Py_XDECREF(sd.target_exclude); Py_XDECREF(sd.damage_exclude); }
    for (auto& a : pending) Py_XDECREF(a.obj);
    for (auto& r : new_results) Py_XDECREF(r.action);
}

}  // namespace fs
