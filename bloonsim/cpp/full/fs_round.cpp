// ROUND_SPAWNING (engine.spawning), round flow (match.rounds) and the freeplay generator (engine.freeplay).
#include "fs.h"

namespace fs {

// ------------------------------------------------------------------------------------------------------------
// waves
// ------------------------------------------------------------------------------------------------------------

static void emit_started(Ctx& c, Side& side, const WaveRuntime& w, i64 starts_tick) {
    Dict data;
    data.push_back(KV{K::bloonset, Val::st(w.bloonset)});
    data.push_back(KV{K::starts_tick, Val::in(starts_tick)});
    c.emit(K::EV_SEND_STARTED, w.has_sender ? (int)w.sender : -1, (int)side.index, std::move(data));
}

// [sim-cobra] engine.spawning.adjustment_count: CBloonManager+0x314c of field `field` = the opponent's live Cobra
// BloonAdjustment tasks, kept as their towers' flags["bloon_adjustment"] (fs_tasks.cpp do_bloon_adjustment; a removed
// tower takes its flag with it)
static i64 adjustment_count(const State& s, i64 field) {
    if (s.sides.size() < 2) return 0;
    static const int k_ba = intern("bloon_adjustment");
    i64 n = 0;
    for (auto& t : s.sides[(size_t)(1 - field)].towers) {
        if (!t.flag_bloon_adjustment) continue;  // (the key is absent)
        const Val* v = dget(t.flags, k_ba);
        if (!v) continue;
        if (v->t == Val::INT) n += v->i;
        else if (v->t == Val::BOOL) n += v->b;  // (the bridge admits only an int)
    }
    return n;
}

// engine.spawning.RANK_UP (apply_rank_increase @0x100b12210): interned name -> its rank-up, -1 = unchanged
static int rank_up(int bloon) {
    static const std::pair<int, int> T[] = {
        {intern("Red"), intern("Blue")},       {intern("Blue"), intern("Green")},   {intern("Green"), intern("Yellow")},
        {intern("Yellow"), intern("Pink")},    {intern("Pink"), intern("Black")},   {intern("Black"), intern("Zebra")},
        {intern("White"), intern("Zebra")},    {intern("Lead"), intern("Rainbow")}, {intern("Zebra"), intern("Rainbow")},
        {intern("Rainbow"), intern("Ceramic")}};
    for (auto& p : T)
        if (p.first == bloon) return p.second;
    return bloon;
}

// engine.spawning.apply_bloon_adjustments (CBloonManager::ApplyBloonAdjustments @0x10010d2ea): m = counter % 5; per
// k < count with m == ((5 - k) mod 2^32) % 5: MINSTD seeded (counter + seed) mod 2^32, k // 5 + 1 draws, state % 3
// picks camo / (Red ? rank-up : regrow) / rank-up
static void apply_bloon_adjustments(i64 counter, i64 count, i64 seed, int* bloon, bool* camo, bool* regrow) {
    const i64 m = counter % 5;  // counter is masked to 32 bits (non-negative)
    for (i64 k = 0; k < count; k++) {
        if (m != ((5 - k) & 0xFFFFFFFFLL) % 5) continue;
        i64 st = minstd_seeded((counter + seed) & 0xFFFFFFFFLL);
        for (i64 j = 0; j < k / 5 + 1; j++) {
            st = minstd_next(st);
            const i64 pick = st % 3;
            if (pick == 0) *camo = true;
            else if (pick == 1 && *bloon != K::Red) *regrow = true;
            else *bloon = rank_up(*bloon);
        }
    }
}

// engine.spawning.tick_wave
static void tick_wave(Ctx& c, Side& side, WaveRuntime& w) {
    w.timer = f32(w.timer + DT);
    double mult = 1.0;
    if (!w.modifiers.empty()) {
        std::vector<WaveModifier> keep;
        for (auto& m : w.modifiers) {
            if (m.remaining < 0) continue;
            mult = f32(mult * f32(m.interval_multiplier));
            m.remaining = f32(m.remaining - DT);
            keep.push_back(m);
        }
        w.modifiers.swap(keep);
    }
    double thr = f32(w.interval * mult);
    if (w.timer >= thr) {
        w.timer = f32(w.timer - thr);
        w.remaining_count -= 1;
        int bloon = w.bloon;
        bool camo = w.camo, regrow = w.regrow;
        if (!w.sent) {
            Spawner& sp = side.spawner;
            sp.spawn_counter = (sp.spawn_counter + 1) & 0xFFFFFFFFLL;
            // [sim-cobra] the opponent's Cobra 2/x adjustments (UnknownsConfig.bloon_adjustment_seed "current": the
            // round seed; the bridge runs the default knobs only)
            const i64 cnt = adjustment_count(c.s, side.index);
            if (cnt) apply_bloon_adjustments(sp.spawn_counter, cnt, c.s.round.round_seed, &bloon, &camo, &regrow);
        }
        add_bloon(c, side, bloon, w.sent, camo, regrow);
    }
}

void process_spawning(Ctx& c) {
    Side& side = c.s.sides[c.slot];
    Spawner& sp = side.spawner;
    for (auto& w : sp.natural_waves)
        if (w.remaining_count > 0) tick_wave(c, side, w);
    if (!sp.send_queue.empty()) {
        WaveRuntime& head = sp.send_queue[0];
        if (head.remaining_count > 0) tick_wave(c, side, head);
        if (sp.send_queue[0].remaining_count <= 0) {
            sp.send_queue.erase(sp.send_queue.begin());
            if (!sp.send_queue.empty()) emit_started(c, side, sp.send_queue[0], c.tick + 1);
        }
    }
    if (!sp.self_queue.empty()) {  // [pwf] engine.spawning.process_spawning: the second queue beside the first
        WaveRuntime& head = sp.self_queue[0];
        if (head.remaining_count > 0) tick_wave(c, side, head);
        if (sp.self_queue[0].remaining_count <= 0) sp.self_queue.erase(sp.self_queue.begin());
    }
}

// engine.spawning.sent_wave_runtime
static WaveRuntime sent_wave_runtime(const Data& d, const Side& side, int bloonset, bool camo, bool regrow,
                                     i64 sender) {
    const SendDef& sd = d.sends[d.send_index.at(bloonset)];
    WaveRuntime w;
    i64 q = sd.quantity;
    double iv = f32(sd.interval);
    double dur = f32((double)q * iv);
    w.interval = q > 0 ? f32(dur / (double)q) : 0.0;
    w.bloon = sd.bloon;
    w.remaining_count = q;
    // [p-wave] the timer starts at the raw -Interval, not -interval (an ulp apart for YellowGroup1; session P 14507)
    w.timer = f32(-iv);
    w.camo = camo;
    w.regrow = regrow;
    w.sent = true;
    for (auto& m : side.spawn_modifiers)
        if (m.affects & 4) w.modifiers.push_back(WaveModifier{m.id, m.interval_multiplier, f32(m.remaining)});
    w.bloonset = bloonset;
    w.has_sender = true;
    w.sender = sender;
    return w;
}

// engine.spawning.enqueue_sent_wave: the receiver never refuses a wave (HandleSentBloonWave has no queue test)
bool enqueue_sent_wave(Ctx& c, Side& side, int bloonset, bool camo, bool regrow, i64 sender) {
    WaveRuntime w = sent_wave_runtime(c.d, side, bloonset, camo, regrow, sender);
    w.queued_tick = c.tick;
    Spawner& sp = side.spawner;
    bool was_empty = sp.send_queue.empty();
    sp.send_queue.push_back(std::move(w));
    if (was_empty) emit_started(c, side, sp.send_queue.back(), c.tick);  // G4: ticks in its arrival tick
    return true;
}

// engine.spawning.enqueue_self_wave ([pwf] BloonSpawnSendToSelf: the send also enters its sender's own field)
void enqueue_self_wave(Ctx& c, Side& side, int bloonset, bool camo, bool regrow, i64 sender) {
    WaveRuntime w = sent_wave_runtime(c.d, side, bloonset, camo, regrow, sender);
    w.queued_tick = c.tick;
    side.spawner.self_queue.push_back(std::move(w));
}

// engine.spawning.wave_remaining_ticks (the exact float32 recurrence of tick_wave, modifiers included)
static i64 wave_remaining_ticks(const WaveRuntime& w) {
    i64 left = w.remaining_count;
    if (left <= 0) return 0;
    double t = w.timer;
    std::vector<double> rem, mults;
    std::vector<size_t> live;
    for (size_t i = 0; i < w.modifiers.size(); i++) {
        mults.push_back(f32(w.modifiers[i].interval_multiplier));
        rem.push_back(w.modifiers[i].remaining);
        live.push_back(i);
    }
    i64 ticks = 0;
    while (left > 0) {
        ticks++;
        t = f32(t + DT);
        double mult = 1.0;
        if (!live.empty()) {
            std::vector<size_t> keep;
            for (size_t i : live) {
                if (rem[i] < 0) continue;
                mult = f32(mult * mults[i]);
                rem[i] = f32(rem[i] - DT);
                keep.push_back(i);
            }
            live.swap(keep);
        }
        double thr = f32(w.interval * mult);
        if (t >= thr) {
            t = f32(t - thr);
            left--;
        }
        if (ticks > 50000000) break;  // defensive (Python raises)
    }
    return ticks;
}

// match.sends._arrival_tick
static i64 arrival_tick(double deliver_at, double now, i64 tick, i64 posted_tick) {
    i64 j = (i64)std::ceil((deliver_at - now) / DT - 1e-9);
    i64 a = tick + (j > 0 ? j : 0);
    return a > posted_tick + 1 ? a : posted_tick + 1;
}

// match.sends._receiver_finishes: the last-spawn tick on the receiver of each of the sender's waves it still holds
static std::vector<i64> receiver_finishes(const State& s, int sender) {
    const Side& side = s.sides[1 - sender];
    double now = s.time();
    i64 t = s.tick;
    i64 cursor = t;
    std::vector<i64> out;
    for (auto& w : side.spawner.send_queue) {
        i64 fin = cursor + wave_remaining_ticks(w) - 1;
        cursor = fin + 1;
        out.push_back(fin);
    }
    for (auto& m : s.network) {
        if (m.kind != K::sent_wave || m.sender != sender) continue;
        i64 a = arrival_tick(m.deliver_at, now, t, m.posted_tick);
        const Val* bs = dget(m.payload, K::bloonset);
        WaveRuntime w = sent_wave_runtime(*s.data, side, bs->s, false, false, sender);
        i64 fin = (a > cursor ? a : cursor) + wave_remaining_ticks(w) - 1;
        cursor = fin + 1;
        out.push_back(fin);
    }
    return out;
}

// [send-mirror] match.sends._mirror_aligned: each wave the receiver holds finishes on the sender's mirror at its
// receiver finish minus its lag (Player::mirror_lag, the receiver's newest waves; an older wave keeps lag 0)
static std::vector<i64> mirror_aligned(const State& s, int sender, const std::vector<i64>& fr, std::vector<i64>* lag_out) {
    const std::vector<i64>& lag = s.players[(size_t)sender].mirror_lag;
    size_t k = std::min(lag.size(), fr.size());
    std::vector<i64> lg(fr.size() - k, 0);
    for (size_t i = 0; i < k; i++) lg.push_back(lag[lag.size() - k + i]);
    std::vector<i64> mf(fr.size());
    for (size_t i = 0; i < fr.size(); i++) mf[i] = fr[i] - lg[i];
    if (lag_out) lag_out->swap(lg);
    return mf;
}

// [send-mirror] match.sends.queued_against ("mirror"): the sender's waves whose last bloon spawns on its mirror of the
// receiver's field after this tick (each wave entered the mirror at its purchase); latency no longer changes the count
i64 queued_against(const State& s, int sender, double latency) {
    (void)latency;
    i64 t = s.tick, alive = 0;
    for (i64 f : mirror_aligned(s, sender, receiver_finishes(s, sender), nullptr))
        if (f >= t) alive++;
    return alive > 0 ? alive - 1 : 0;  // [send-head] the spawning head is not counted (match.sends.queued_against)
}

// [send-mirror] match.sends.mirror_record: the new wave's receiver finish minus its mirror finish joins the lags
void mirror_record(State& s, int sender, int bloonset, bool camo, bool regrow, double latency) {
    std::vector<i64> fr = receiver_finishes(s, sender), lag;
    std::vector<i64> mf = mirror_aligned(s, sender, fr, &lag);
    i64 t = s.tick;
    double now = s.time();
    i64 arrive = arrival_tick(now + (latency < 0.0 ? s.network_latency : latency), now, t, t);
    WaveRuntime w = sent_wave_runtime(*s.data, s.sides[1 - sender], bloonset, camo, regrow, sender);
    i64 d = wave_remaining_ticks(w);
    i64 m_prev = t - 1, r_prev = arrive - 1;
    for (i64 f : mf) m_prev = f > m_prev ? f : m_prev;
    for (i64 f : fr) r_prev = f > r_prev ? f : r_prev;
    i64 m_fin = (m_prev + 1 > t ? m_prev + 1 : t) + d - 1;
    i64 r_fin = (r_prev + 1 > arrive ? r_prev + 1 : arrive) + d - 1;
    lag.push_back(r_fin - m_fin > 0 ? r_fin - m_fin : 0);
    s.players[(size_t)sender].mirror_lag.swap(lag);
}

// ------------------------------------------------------------------------------------------------------------
// round definitions
// ------------------------------------------------------------------------------------------------------------

// engine.spawning.wave_timing + natural_wave_runtime for a generated (freeplay) wave
static WaveRuntime generated_wave(const Data& d, int bloon, i64 count, double start_raw, double dur_raw) {
    const Rules& r = d.rules;
    double tm = f32(r.bloon_spawn_time_mul), gm = f32(r.bloon_spawn_gap_mul);
    double start = f32(f32(start_raw) * tm);
    double dd = f32(dur_raw);
    double dur = f32(dd * f32(gm * tm));  // CRoundFactory::ConstructFreeplayRound @0x100093680: one mulps by (tm, gm*tm)
    WaveRuntime w;
    w.bloon = bloon;
    w.remaining_count = count;
    w.interval = count > 0 ? f32(dur / (double)count) : 0.0;
    w.timer = f32(-start);
    bool forced = std::find(r.bloons_forced_camo.begin(), r.bloons_forced_camo.end(), bloon) != r.bloons_forced_camo.end();
    w.camo = forced;  // generated waves are never IsCamo
    w.regrow = false;
    return w;
}

// engine.freeplay.construct_freeplay_round (consumes the round RNG); also returns the spawn window
static std::vector<WaveRuntime> freeplay_round(const Data& d, i64 r, i64* rng, double* window) {
    static const char* NAMES[4] = {"Rainbow", "Ceramic", "MOAB", "BFB"};
    static const double A[4] = {11.0, 15.0, 30.0, 45.0};
    static const double B[4] = {2.27272, 1.66666, 0.83333, 0.55555};
    i64 x = r - 43;
    i64 groups = (i64)((double)x * 0.2 + 3.0);
    std::vector<WaveRuntime> out;
    double start = 0.0;
    double w = 0.0;
    const Rules& rl = d.rules;
    for (i64 k = 0; k < groups; k++) {
        *rng = minstd_next(*rng);
        i64 roll = *rng % 100;
        i64 acc = 0;
        std::string name = "ZOMG";
        for (int t = 0; t < 4; t++) {
            i64 wt = py_int(f32(f32(f32(A[t]) - f32((double)x)) * f32(B[t])));
            if (wt < 0) wt = 0;
            acc += wt;
            if (roll < acc) { name = NAMES[t]; break; }
        }
        i64 count;
        double interval;
        if (name == "MOAB") { *rng = minstd_next(*rng); count = 3 + (*rng & 3); }
        else if (name == "BFB") { *rng = minstd_next(*rng); count = 1 + (*rng & 1); }
        else if (name == "Rainbow") count = 4 * x + 40;
        else if (name == "Ceramic") count = 3 * x + 20;
        else count = 0 * x + 1;
        if (name == "Rainbow") interval = 0.15 - 0.02 * (double)x;
        else if (name == "Ceramic") interval = 0.3 - 0.02 * (double)x;
        else if (name == "MOAB") interval = 1.3 - 0.01 * (double)x;
        else if (name == "BFB") interval = 5.0 - 0.02 * (double)x;
        else interval = 0.8 - 0.0 * (double)x;
        interval = f32(interval);  // GenerateInterval @0x1000932ec returns a float
        double duration = f32((double)count * interval);
        out.push_back(generated_wave(d, intern(name), count, start, duration));
        // spawn_window: max(eff_start + eff_duration)
        double tm = f32(rl.bloon_spawn_time_mul), gm = f32(rl.bloon_spawn_gap_mul);
        double s = f32(f32(start) * tm);
        double dd = f32(duration * f32(gm * tm));
        double e = f32(s + dd);
        w = w >= e ? w : e;
        start = f32(start + duration);
    }
    *window = w;
    return out;
}

// ------------------------------------------------------------------------------------------------------------
// round flow (match.rounds)
// ------------------------------------------------------------------------------------------------------------

static i64 host(const State& s) { return s.host_slot; }

// [a0] match.rounds.add_timer, CGameScreen::AddTimer @0x1004d2ade (ES §2.4, UnknownsConfig.round_timer_list "game",
// the only mode the bridge runs natively): the new timer is dropped when an existing timer for the same round has less
// time left, f32(new.threshold - new.elapsed) > f32(old.threshold - old.elapsed) (strict: a tie is appended; NaN
// compares false and appends)
static void add_timer(RoundState& rs, const RoundTimer& t) {
    double left = f32(f32(t.threshold) - f32(t.elapsed));
    for (auto& o : rs.timers)
        if (o.round == t.round && left > f32(f32(o.threshold) - f32(o.elapsed))) return;
    rs.timers.push_back(t);
}

static void schedule(Ctx& c, i64 round_index, double delay, int reason) {
    double thr = f32(delay);
    add_timer(c.s.round, RoundTimer{thr, 0.0, round_index, reason});
    Dict data;
    data.push_back(KV{K::round, Val::in(round_index)});
    data.push_back(KV{K::delay, Val::fl(thr)});
    data.push_back(KV{K::reason, Val::st(reason)});
    c.emit(K::EV_ROUND_SCHEDULED, (int)host(c.s), -1, std::move(data));
    Dict p;
    p.push_back(KV{K::round, Val::in(round_index)});
    p.push_back(KV{K::start_time, Val::fl(c.s.time() + thr)});
    p.push_back(KV{K::reason, Val::st(reason)});
    post(c, host(c.s), K::host_start_round, std::move(p));
}

static i64 next_round_seed(Ctx& c) {  // round_seed_source "constant"
    if (!c.s.round.round_seed) c.s.round.round_seed = stream_minstd_seed(c.s, intern("host.round_seed"));
    return c.s.round.round_seed;
}

void on_round_start_hooks(Ctx& c, int slot);  // fs_match.cpp (weapons.on_round_start, powers.on_round_start)
void on_round_end_hooks(Ctx& c, int slot);    // fs_match.cpp (tasks.on_round_end)
void reseed_all_towers(State& s);             // fs_match.cpp
bool any_towers(const State& s);

// ------------------------------------------------------------------------------------------------------------
// [C10-1] shadow attacker field (docs/simulator/C10_PLAN_2026-10-21.md §2.1; PERFORMANCE.md §10.17)
// ------------------------------------------------------------------------------------------------------------
//
// A shadow fork (State::sh_slot = S) does not step S's field. What the defender L's field reads of S is: the round
// flow (S's completions schedule the next start; with pause_between_rounds a side completes only when its natural
// waves are spawned and natural_alive == 0), S's accepted purchases (fs_match.cpp do_send / do_power: exact while no
// CASH refusal), S's reseed draw count when S is host (fs_towers.cpp reseed_all_towers_impl) and the global id / seq
// counters (a monotone relabelling: audit A1). S's field in the two-field fork is a deterministic function of the
// base and of the sequence of round starts (it reads nothing else of L: audit A2; L's sends and Bloon Boosts would,
// and are shadow_bad). So while every start of the fork equals the reference's (in step), S's completions are the
// reference's and the oracle below replays them at the same point of the tick (S's REST phase). After a start that
// differs (or a reference start the fork misses), S cannot complete before all the natural waves of its current
// round have spawned: the deadline (conservatively one tick early, as a fresh bloon might be popped by AIRCRAFT in
// its spawn tick); a tick reaching it is shadow_bad ROUND. Every shadow_bad tick ends Sim.step with code 4 and the
// caller re-runs the fork on both fields.

static constexpr i64 SH_NO_DEADLINE = INT64_MAX;

// start_round, first: record the start / match it with the reference
static void shadow_on_start(Ctx& c, i64 r) {
    State& s = c.s;
    if (s.ref_slot >= 0) {
        s.ref_rec.start_round.push_back(r);
        s.ref_rec.start_tick.push_back(c.tick);
        s.ref_rec.draws.push_back(0);  // set by reseed_all_towers_impl
    }
    if (s.sh_slot < 0) return;
    s.sh_cur = -1;
    if (s.sh_off) return;
    const ShadowRef& R = *s.sh_ref;
    if (s.sh_k < R.start_tick.size() && R.start_tick[s.sh_k] == c.tick && R.start_round[s.sh_k] == r) {
        s.sh_cur = (i64)s.sh_k;
        s.sh_k++;
    } else {
        s.sh_off = true;
    }
}

// start_round, after the fresh natural waves are set: off the reference, the earliest tick S can complete
static void shadow_after_start(Ctx& c) {
    State& s = c.s;
    if (s.sh_slot < 0 || !s.sh_off) return;
    i64 m = 0;
    for (auto& w : s.sides[(size_t)s.sh_slot].spawner.natural_waves) m = std::max(m, wave_remaining_ticks(w));
    // tick_wave runs first in this tick's SPAWNING: the last spawn is at tick + m - 1
    s.sh_deadline = c.tick + m;
}

// step_tick, after ROUND_START_TIMERS: the reference's end, a reference start the fork did not make
void shadow_after_timers(Ctx& c) {
    State& s = c.s;
    if (s.sh_off) return;
    const ShadowRef& R = *s.sh_ref;
    if (c.tick >= R.t_end) {  // S's completions from here on are unknown
        s.shadow_mark(SB_REF_END);
        return;
    }
    if (s.sh_k < R.start_tick.size() && R.start_tick[s.sh_k] <= c.tick) {
        // the reference started a round here and the fork did not: S's field now differs from the reference's. S
        // cannot complete before the next start if it has already completed its current round; else it may
        s.sh_off = true;
        if (s.sides[(size_t)s.sh_slot].round.has_completed_at) s.sh_deadline = SH_NO_DEADLINE;
        else s.shadow_mark(SB_ROUND);
    }
}

static void complete_round(Ctx& c, int slot);

// process_round_end_check of the shadowed slot: the oracle
static void shadow_round_end(Ctx& c) {
    State& s = c.s;
    const int slot = c.slot;
    if (s.sh_off) {
        if (s.sh_deadline != SH_NO_DEADLINE && c.tick >= s.sh_deadline - 1) s.shadow_mark(SB_ROUND);
        return;
    }
    const ShadowRef& R = *s.sh_ref;
    if (s.sh_ci >= R.comp_tick.size() || R.comp_tick[s.sh_ci] > c.tick) return;
    const RoundSlot& sr = s.sides[(size_t)slot].round;
    if (R.comp_tick[s.sh_ci] != c.tick || R.comp_round[s.sh_ci] != sr.round || sr.has_completed_at || !sr.active) {
        s.shadow_mark(SB_ROUND);  // defensive: in step, the replay cannot disagree
        return;
    }
    s.sh_ci++;
    complete_round(c, slot);
}

static void start_round(Ctx& c, i64 r) {
    State& s = c.s;
    RoundState& rs = s.round;
    if (s.ref_slot >= 0 || s.sh_slot >= 0) shadow_on_start(c, r);  // [C10-1]
    rs.current = r;
    rs.round_started_at = s.time();
    rs.has_host_completed = false;
    rs.has_guest_completed = false;
    {
        // [a0] StartRound does not touch the list (only AddTimer below): a non-due timer for round r stays until the
        // next ROUND_START_TIMERS pass erases it; earlier rounds go (match.rounds.start_round, "game")
        size_t n = 0;
        for (size_t i = 0; i < rs.timers.size(); i++)
            if (rs.timers[i].round >= r) rs.timers[n++] = rs.timers[i];
        rs.timers.resize(n);
    }
    if (!rs.round_seed) rs.round_seed = next_round_seed(c);
    rs.round_rng = minstd_seeded(rs.round_seed);
    bool generated;
    std::vector<WaveRuntime> waves;
    double window = 0.0;
    if (r >= 0 && r < (i64)c.d.rounds.size()) {
        const RoundTemplate& rt = c.d.rounds[r];
        generated = rt.generated;
        window = rt.spawn_window;
        for (auto& wt : rt.waves) {
            WaveRuntime w;
            w.bloon = wt.bloon; w.remaining_count = wt.count; w.interval = wt.interval; w.timer = wt.timer;
            w.camo = wt.camo; w.regrow = wt.regrow; w.sent = false; w.bloonset = K::empty;
            waves.push_back(w);
        }
    } else {
        waves = freeplay_round(c.d, r, &rs.round_rng, &window);
        for (auto& w : waves) w.bloonset = K::empty;
        generated = true;
    }
    {
        Dict data;
        data.push_back(KV{K::round, Val::in(r)});
        data.push_back(KV{K::generated, Val::bo(generated)});
        c.emit(K::EV_ROUND_STARTED, -1, -1, std::move(data));
    }
    int prev = c.slot;
    for (int slot = 0; slot < 2; slot++) {
        Side& side = s.sides[slot];
        side.round.round = r;
        side.round.active = true;
        side.round.has_completed_at = false;
        side.spawner.natural_waves = waves;
        side.round.spawn_window = window;
        if (slot == s.sh_slot) continue;  // [C10-1] the shadowed field is inert (A3: its hooks touch only S)
        c.slot = slot;
        on_round_start_hooks(c, slot);
        c.slot = prev;
    }
    if (s.sh_slot >= 0) shadow_after_start(c);  // [C10-1]
    double hw = s.sides[host(s)].round.spawn_window;
    schedule(c, r + 1, f32(f32(hw + 10.0) + (double)r), K::failsafe);
    rs.round_seed = next_round_seed(c);
    rs.round_rng = minstd_seeded(rs.round_seed);
    if (any_towers(s)) reseed_all_towers(s);
}

void process_round_start_timers(Ctx& c) {
    RoundState& rs = c.s.round;
    if (c.tick == 0 && rs.current == 0) {
        bool any1 = false;
        for (auto& t : rs.timers) any1 = any1 || t.round == 1;
        if (!any1) {
            double thr = f32(c.d.rules.initial_round_delay);
            add_timer(rs, RoundTimer{thr, 0.0, 1, K::initial});
            Dict data;
            data.push_back(KV{K::round, Val::in(1)});
            data.push_back(KV{K::delay, Val::fl(thr)});
            data.push_back(KV{K::reason, Val::st(K::initial)});
            c.emit(K::EV_ROUND_SCHEDULED, -1, -1, std::move(data));
        }
    }
    if (rs.timers.empty()) return;
    // [a0] UpdateRoundStartTimer @0x1004cc506 (match.rounds, "game"): one pass, elapsed += dt on every timer; a timer
    // for a round at or below the current one is erased after its increment, a due timer above it is erased and marks
    // the start (the first one wins); StartRound runs after the loop, so a non-due timer for the round that starts
    // stays listed (advanced) this tick and goes in the next pass
    const i64 current = rs.current;
    bool have = false;
    i64 fire = 0;
    size_t n = 0;
    for (size_t i = 0; i < rs.timers.size(); i++) {
        RoundTimer& t = rs.timers[i];
        t.elapsed = f32(t.elapsed + DT);
        if (t.round <= current) continue;
        if (t.elapsed >= t.threshold) {
            if (!have) { fire = t.round; have = true; }
            continue;
        }
        rs.timers[n++] = t;
    }
    rs.timers.resize(n);
    if (have) start_round(c, fire);
}

static void complete_round(Ctx& c, int slot) {
    State& s = c.s;
    Side& side = s.sides[slot];
    RoundSlot& sr = side.round;
    // [fix-farm] CRoundManager+0x40 (active) is cleared at a round end only in Sandbox (CGame::HandleEvent(
    // CRoundEndedEvent) 0x100217994-0x1002179a0); Sandbox states run on Python, so it stays set here
    sr.has_completed_at = true;
    sr.completed_at = s.time();
    {
        Dict data;
        data.push_back(KV{K::round, Val::in(sr.round)});
        c.emit(K::EV_ROUND_COMPLETED, slot, slot, std::move(data));
    }
    if (slot == s.ref_slot) {  // [C10-1] the reference records S's completions
        s.ref_rec.comp_round.push_back(sr.round);
        s.ref_rec.comp_tick.push_back(c.tick);
    }
    int prev = c.slot;
    c.slot = slot;
    if (slot != s.sh_slot) on_round_end_hooks(c, slot);  // [C10-1] the shadowed field's tasks are inert (A3)
    c.slot = prev;
    reset_pattern_on_round_end(side);
    RoundState& rs = s.round;
    if (slot == host(s)) {
        rs.has_host_completed = true;
        rs.host_completed_at = s.time();
        schedule(c, sr.round + 1, 4.5, K::host_complete);
        if (rs.has_guest_completed) schedule(c, sr.round + 1, 2.0, K::both_host_last);
    } else {
        Dict p;
        p.push_back(KV{K::round, Val::in(sr.round)});
        // [rc-transit] match.rounds.complete_round: the guest's message after its transit (0: the network latency)
        post(c, slot, K::round_complete, std::move(p), s.rc_transit > 0 ? ((double)s.rc_transit - 0.5) * DT : -1.0);
    }
}

void process_round_end_check(Ctx& c) {
    int slot = c.slot;
    if (__builtin_expect(slot == c.s.sh_slot, 0)) {  // [C10-1] the oracle
        shadow_round_end(c);
        return;
    }
    Side& side = c.s.sides[slot];
    RoundSlot& sr = side.round;
    // [fix-farm] CGame+0xe17 (round ended, CGame::ProcessGame 0x100214828) = has_completed_at
    if (sr.round < 0 || !sr.active || sr.has_completed_at || c.s.players[slot].game_over) return;
    for (auto& w : side.spawner.natural_waves)
        if (w.remaining_count > 0) return;
    if (c.d.rules.pause_between_rounds && sr.natural_alive > 0) return;
    complete_round(c, slot);
}

void handle_round_complete(Ctx& c, const NetMsg& m) {
    const Val* v = dget(m.payload, K::round);
    i64 r = (v && v->t == Val::INT) ? v->i : -1;
    if (r != c.s.round.current) return;
    c.s.round.has_guest_completed = true;
    c.s.round.guest_completed_at = c.s.time();
    schedule(c, r + 1, 4.0, K::guest_complete);
}

}  // namespace fs
