// BTDB trace recorder: an x86_64 dylib injected with DYLD_INSERT_LIBRARIES into Bloons TD Battles 6.24 (Steam/macOS).
//
// What it does
//   Every fixed-step tick (dt = 1/60 s) and for each player slot it writes the engine state of that slot's field to a
//   compact binary trace under BTDB_TRACE_DIR (default: game_data/traces/). Records: bloons (id, type, x, y,
//   distance, health, flags, statuses), towers + weapons (timers, state, target id, ammo, shots), tasks/projectiles
//   (position, previous position, pierce, MOAB hit-list size), cash/lives/income/income timer, round state, round
//   timers, sent-wave queues, power trackers and every RNG state the engine keeps (tower, round factory, bloon
//   manager), each tower's manual target point / facing angle / launch offset and the local cursor (CInput touch 0,
//   format version 3), and every aircraft of CAircraftManager with its flight state (position, rotation, flight mode,
//   movement target = the cursor of a FollowPlayer aircraft, path / patrol / pursuit state) and weapons (format
//   version 4), and the banked balance of a bank weapon (CWeapon+0x174, format version 5). Once per slot it also writes the match setup (map name, field side, game mode, rule names, tower and
//   power loadout), so a trace is self-describing.
//   Format: docs/ground_truth/RUNBOOK.md and bloonsim/trace/format.py (the header carries the schema).
//
// How it hooks (read-only; nothing in the game's behaviour changes)
//   * vtable slot CGameScreen::Process (vtable entry 0x100c2f6c8, vptr+0x88): records the screen pointer, detects the
//     start/end of a match and classifies it (spectator / offline / live online).
//   * vtable slot FixedProcess (vptr+0x18) of the player-slot controllers (CPlayerGameController,
//     CNetworkGameController, CCommandQueueGameController, CGhostGameController, CGameController). The engine calls
//     it once per tick per slot, right after CGame::Process(slot) (CGameScreen::Process 0x1004ce8be,
//     ProcessSpectating 0x1004cbc51). The hook calls the original, then snapshots that slot: "end of tick n".
//   Only data pointers in __DATA,__const are swapped (no code is patched), so Rosetta 2 translation is untouched.
//   The layout constants come from btdb_layout.h, generated and statically verified by gen_layout.py.
//
// Safety
//   * Refuses to run unless the main image UUID equals the 6.24 build the offsets were verified on.
//   * A live online match (not spectating, CGameScreen+0x6c4 set and _g_bSkipGameConnection clear) puts the recorder
//     permanently dormant: every hooked vtable entry is restored and nothing is recorded, unless the user explicitly
//     sets BTDB_TRACE_ALLOW_ONLINE=private (only for a private match against their own second account).
//   * The recorder only reads memory. It never writes game state and never calls game code.
//
// Environment
//   BTDB_TRACE_DIR        output directory (created if missing)
//   BTDB_TRACE_EVERY      record every N-th tick (default 1)
//   BTDB_TRACE_DISABLE    any value: do nothing
//   BTDB_TRACE_ALLOW_ONLINE=private   record a live online *private* match (read-only)
//   BTDB_TRACE_ZLEVEL     zlib level 0..9 (default 1)

#include "btdb_layout.h"

#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cctype>
#include <condition_variable>
#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#ifndef BTDB_DEFAULT_TRACE_DIR
#define BTDB_DEFAULT_TRACE_DIR "/tmp/btdb_traces"
#endif

namespace {

using namespace btdb;

// ---------------------------------------------------------------------------------------------------------------
// record types (keep in sync with bloonsim/trace/format.py; the header JSON also carries the full schema)
enum : uint16_t {
    R_MATCH = 1,
    R_TYPENAMES = 2,
    R_CLASS = 3,
    R_SETUP = 4,
    R_FRAME = 10,
    R_PLAYER = 11,
    R_ROUND = 12,
    R_TIMER = 13,
    R_POWER = 14,
    R_WAVE = 15,
    R_BLOON = 16,
    R_STATUS = 17,
    R_TOWER = 18,
    R_WEAPON = 19,
    R_TASK = 20,
    R_FRAME_END = 21,
    R_AIRCRAFT = 22,
    R_NOTE = 30,
};

// Python struct formats ("<" little endian, no padding) and field names, emitted into the header.
struct Schema {
    uint16_t type;
    const char* name;
    const char* fmt;
    const char* fields;
};
const Schema kSchemas[] = {
    {R_MATCH, "match", "<IiBBBBIIQQQfffffffffQQBB",
     "match_index local_slot spectating online_flag skip_connection ghost screen_w screen_h gs game0 game1 step "
     "rect0_a rect0_b rect0_c rect0_d rect1_a rect1_b rect1_c rect1_d ctrl_vtable0 ctrl_vtable1 simtype0 simtype1"},
    {R_TYPENAMES, "typenames", "<III",
     "category count mode  (then count x [u16 len, bytes]; category 0 towers, 1 powers; mode 0: flag = 1 << i, "
     "else flag = i)"},
    {R_CLASS, "class", "<QH", "vtable name_len  (then name bytes)"},
    {R_SETUP, "setup", "<BBHiiiiHHHH",
     "slot pad0 pad1 side game_mode game_type difficulty map_len n_rules n_towers n_powers  (then map_len map bytes, "
     "then n_rules + n_towers + n_powers x [u16 len, bytes]; side 0 left 1 right; game_mode = eGameModes)"},
    {R_FRAME, "frame", "<BBBBIdffffIII",
     "slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers n_tasks"},
    {R_PLAYER, "player", "<ddfifdfBBIffffff",
     "cash income income_mult lives income_timer net_income_timer global_cd clock_started has_input touch_state "
     "touch0_x touch0_y cursor_x cursor_y touch2_x touch2_y  (v3: CInput gsp+0x18 touch 0, state mask and "
     "GetPosition types 0/1/2; type 1 = cursor; NaN when has_input = 0)"},
    {R_ROUND, "round", "<iBBHfiIIIffII",
     "round active spawning pad window rbe rf_round rf_rng bm_rng cell_w cell_h n_sent n_queue2"},
    {R_TIMER, "timer", "<ffI", "threshold elapsed round"},
    {R_POWER, "power", "<Qfq", "key elapsed uses"},
    {R_WAVE, "wave", "<BBBBIIIffIffIQ",
     "queue camo regen sent index bloon_type count raw_interval duration id interval timer n_mods ptr"},
    {R_BLOON, "bloon", "<IIfffff8sIBBHQI",
     "id type x y distance health max_health flags immunity removed n_status pad status_mask path_index"},
    {R_STATUS, "status", "<IIQQffiBBH", "bloon_id pad type vtable duration remaining layers expired pad2 pad3"},
    {R_TOWER, "tower", "<IQffIIIIIIBBBBQIffffffB",
     "id type x y ul0 ul1 spent target_mode rng shots removed hand n_slots pad vtable n_children manual_x manual_y "
     "angle launch_x launch_y launch_rot manual_dirty  (v3: +0x264/+0x268 manual target point, +0xbc angle in "
     "degrees, +0x2d8/+0x2dc launch offset, +0x2e0 launch angle offset in radians, +0x108 point-changed flag)"},
    {R_WEAPON, "weapon", "<IBBBBIfIfffiiIIQf",
     "tower_id slot slot_enabled enabled manual state timer target_id fire_delay cooldown range ammo_cap ammo_left "
     "max_shots shots vtable balance  (v5: balance = banked money, CWeapon+0x174 CCryptVar<uint> (AddFunds "
     "@0x10036e1d8, GivePlayerBankedMoney @0x10036e23c), as float; NaN when MaxMoney +0x16c is 0 (not a bank))"},
    {R_TASK, "task", "<QIBBHIffffiIIffIQ",
     "vtable owner_tower_id dead is_projectile pad id x y px py pierce hits target_id elapsed lifetime collision "
     "ptr"},
    {R_FRAME_END, "frame_end", "<BI", "slot tick"},
    {R_AIRCRAFT, "aircraft", "<IIiQQfffIIffBBBBBBBBifffffffffffiIIIffffIIQ",
     "id parent_id child_index type vtable x y angle mode prev_mode target_x target_y target_dirty on_path "
     "use_target_path removed rotates_to_target has_path n_slots pad path_index dist vel_x vel_y centre_x centre_y "
     "radius speed patrol_ax patrol_ay patrol_bx patrol_by patrol_idx pursuit_id curve_idx curve_target_id join_x "
     "join_y join_dx join_dy rng shots ptr  (v4: every CAircraft of CAircraftManager gsp+0x108, manager order, "
     "after the towers; its weapons follow as weapon records with tower_id = id. parent_id = +0x428 user tower, "
     "child_index = position in the user tower's +0x128 list (-1 absent), mode +0x340, target +0x380 (movement "
     "target: the cursor in FollowPlayer), target_dirty +0x33f, path +0x358..+0x374, radius +0x430, speed +0x434, "
     "patrol +0x3b0..+0x3c0, pursuit +0x408 / curve target +0x458 as bloon ids (0 none, 0xffffffff not a live "
     "bloon), join +0x478/+0x480)"},
    {R_NOTE, "note", "<H", "len  (then bytes)"},
};

// ---------------------------------------------------------------------------------------------------------------
// globals
uintptr_t g_slide = 0;
bool g_ok = false;
std::atomic<bool> g_dormant{false};
int g_every = 1;
int g_zlevel = 1;
bool g_allow_online = false;
std::string g_dir;
FILE* g_log = nullptr;

typedef void (*fn_process_t)(void*, const void*);
fn_process_t g_orig_gs_process = nullptr;

struct VtHook {
    uint64_t entry;     // unslid vtable entry address
    uint64_t fn;        // unslid original function
    fn_process_t orig;  // slid original
    bool installed;
};
VtHook g_fixed_hooks[] = {
    {VT_CPlayerGameController__FixedProcess, FN_CPlayerGameController__FixedProcess, nullptr, false},
    {VT_CNetworkGameController__FixedProcess, FN_CNetworkGameController__FixedProcess, nullptr, false},
    {VT_CCommandQueueGameController__FixedProcess, FN_CCommandQueueGameController__FixedProcess, nullptr, false},
    {VT_CGhostGameController__FixedProcess, FN_CGhostGameController__FixedProcess, nullptr, false},
    {VT_CGameController__FixedProcess, FN_CGameController__FixedProcess, nullptr, false},
};
const int kNumFixedHooks = sizeof(g_fixed_hooks) / sizeof(g_fixed_hooks[0]);
bool g_gs_hook_installed = false;

void logf(const char* fmt, ...) {
    if (!g_log) return;
    char ts[32];
    time_t t = time(nullptr);
    strftime(ts, sizeof ts, "%Y-%m-%d %H:%M:%S", localtime(&t));
    fprintf(g_log, "[%s] ", ts);
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    va_end(ap);
    fputc('\n', g_log);
    fflush(g_log);
}

// ---------------------------------------------------------------------------------------------------------------
// memory helpers (in-process reads; objects are only read on the game thread between ticks)
template <class T>
inline T rd(uintptr_t p, uint32_t off) {
    T v;
    memcpy(&v, reinterpret_cast<const void*>(p + off), sizeof(T));
    return v;
}
inline uintptr_t rp(uintptr_t p, uint32_t off) { return p ? rd<uintptr_t>(p, off) : 0; }
inline uintptr_t slid(uint64_t a) { return static_cast<uintptr_t>(a + g_slide); }
inline uint64_t unslid(uintptr_t a) { return a ? static_cast<uint64_t>(a - g_slide) : 0; }

// CCryptVar<T> = {T enc0; u8 key0 (at +sizeof(T) for 4-byte T, +8 for 8-byte T); T enc1; u8 key1}; value = enc0 ^ key
inline uint32_t key32(uint64_t table, uint8_t k) { return rd<uint32_t>(slid(table), 4u * (k & 15u)); }
inline uint64_t key64(uint64_t table, uint8_t k) { return rd<uint64_t>(slid(table), 8u * (k & 15u)); }
inline int32_t crypt_i32(uintptr_t p) {
    return static_cast<int32_t>(rd<uint32_t>(p, 0) ^ key32(D_CCryptStoreXORStaticRandKey_int_s_Key, rd<uint8_t>(p, 4)));
}
inline uint32_t crypt_u32(uintptr_t p) {
    return rd<uint32_t>(p, 0) ^ key32(D_CCryptStoreXORStaticRandKey_unsigned_int_s_Key, rd<uint8_t>(p, 4));
}
inline float crypt_f32(uintptr_t p) {
    uint32_t v = rd<uint32_t>(p, 0) ^ key32(D_CCryptStoreXORStaticRandKey_float_s_Key, rd<uint8_t>(p, 4));
    float f;
    memcpy(&f, &v, 4);
    return f;
}
inline double crypt_f64(uintptr_t p) {
    uint64_t v = rd<uint64_t>(p, 0) ^ key64(D_CCryptStoreXORStaticRandKey_double_s_Key, rd<uint8_t>(p, 8));
    double d;
    memcpy(&d, &v, 8);
    return d;
}
inline int64_t crypt_i64(uintptr_t p) {
    return static_cast<int64_t>(rd<uint64_t>(p, 0) ^
                                key64(D_CCryptStoreXORStaticRandKey_long_long_s_Key, rd<uint8_t>(p, 8)));
}

// libc++ std::map iteration: node {left, right, parent, is_black, key...}; end node = &map.__end_node_
inline uintptr_t tree_next(uintptr_t x) {
    uintptr_t r = rd<uintptr_t>(x, 8);
    if (r) {
        x = r;
        for (uintptr_t l; (l = rd<uintptr_t>(x, 0)) != 0;) x = l;
        return x;
    }
    for (int guard = 0; guard < 64; ++guard) {
        uintptr_t parent = rd<uintptr_t>(x, 0x10);
        if (rd<uintptr_t>(parent, 0) == x) return parent;
        x = parent;
    }
    return 0;
}

// libc++ std::string (non-alternate layout): bit0 of byte 0 = long
std::string read_string(uintptr_t s) {
    uint8_t b0 = rd<uint8_t>(s, 0);
    if (b0 & 1) {
        uint64_t n = rd<uint64_t>(s, 8);
        uintptr_t data = rd<uintptr_t>(s, 0x10);
        if (!data || n > 4096) return std::string();
        return std::string(reinterpret_cast<const char*>(data), n);
    }
    return std::string(reinterpret_cast<const char*>(s + 1), b0 >> 1);
}

template <class F>
void for_each_vec_ptr(uintptr_t vec, F f, size_t limit = 200000) {
    uintptr_t b = rd<uintptr_t>(vec, 0), e = rd<uintptr_t>(vec, 8);
    if (!b || e < b) return;
    size_t n = (e - b) / 8;
    if (n > limit) n = limit;
    for (size_t i = 0; i < n; ++i) f(i, rd<uintptr_t>(b, static_cast<uint32_t>(8 * i)));
}
inline size_t vec_len(uintptr_t vec, size_t elem) {
    uintptr_t b = rd<uintptr_t>(vec, 0), e = rd<uintptr_t>(vec, 8);
    return (b && e >= b) ? (e - b) / elem : 0;
}

// ---------------------------------------------------------------------------------------------------------------
// output: records -> raw buffer -> zlib chunks (writer thread)
struct Out {
    std::mutex mu;   // guards pending
    std::mutex fmu;  // guards f and all file I/O
    std::condition_variable cv;
    std::string pending;  // raw records not yet compressed
    FILE* f = nullptr;
    bool stop = false;
    std::thread th;
    std::chrono::steady_clock::time_point last_flush = std::chrono::steady_clock::now();
} g_out;

// caller holds g_out.fmu
void write_chunk_locked(std::string& raw) {
    if (!g_out.f || raw.empty()) return;
    uLongf cap = compressBound(raw.size());
    std::vector<uint8_t> buf(cap);
    if (compress2(buf.data(), &cap, reinterpret_cast<const Bytef*>(raw.data()), raw.size(), g_zlevel) != Z_OK) {
        logf("zlib compress failed (%zu bytes dropped)", raw.size());
        raw.clear();
        return;
    }
    uint32_t hdr[2] = {static_cast<uint32_t>(raw.size()), static_cast<uint32_t>(cap)};
    fwrite("CHNK", 1, 4, g_out.f);
    fwrite(hdr, 4, 2, g_out.f);
    fwrite(buf.data(), 1, cap, g_out.f);
    fflush(g_out.f);
    raw.clear();
}

void writer_loop() {
    for (;;) {
        std::string raw;
        {
            std::unique_lock<std::mutex> lk(g_out.mu);
            g_out.cv.wait_for(lk, std::chrono::milliseconds(500));
            if (g_out.stop) return;
            auto now = std::chrono::steady_clock::now();
            if (g_out.pending.size() >= (1u << 20) ||
                (!g_out.pending.empty() && now - g_out.last_flush > std::chrono::seconds(1))) {
                raw.swap(g_out.pending);
                g_out.last_flush = now;
            }
        }
        if (!raw.empty()) {
            std::lock_guard<std::mutex> fl(g_out.fmu);
            write_chunk_locked(raw);  // compression happens off the game thread
        }
    }
}

void out_close() {
    std::string raw;
    {
        std::lock_guard<std::mutex> lk(g_out.mu);
        raw.swap(g_out.pending);
    }
    std::lock_guard<std::mutex> fl(g_out.fmu);
    if (g_out.f) {
        write_chunk_locked(raw);
        fclose(g_out.f);
        g_out.f = nullptr;
    }
}

struct Rec {
    std::string b;
    void u8(uint8_t v) { b.push_back(static_cast<char>(v)); }
    void u16(uint16_t v) { b.append(reinterpret_cast<const char*>(&v), 2); }
    void u32(uint32_t v) { b.append(reinterpret_cast<const char*>(&v), 4); }
    void i32(int32_t v) { b.append(reinterpret_cast<const char*>(&v), 4); }
    void u64(uint64_t v) { b.append(reinterpret_cast<const char*>(&v), 8); }
    void i64(int64_t v) { b.append(reinterpret_cast<const char*>(&v), 8); }
    void f32(float v) { b.append(reinterpret_cast<const char*>(&v), 4); }
    void f64(double v) { b.append(reinterpret_cast<const char*>(&v), 8); }
    void bytes(const void* p, size_t n) { b.append(reinterpret_cast<const char*>(p), n); }
};

// frame-local buffer, appended to g_out.pending once per snapshot
std::string g_frame;
void emit(uint16_t type, const Rec& r) {
    uint16_t t = type, z = 0;
    uint32_t n = static_cast<uint32_t>(r.b.size());
    g_frame.append(reinterpret_cast<const char*>(&t), 2);
    g_frame.append(reinterpret_cast<const char*>(&z), 2);
    g_frame.append(reinterpret_cast<const char*>(&n), 4);
    g_frame.append(r.b);
}
void commit_frame() {
    std::lock_guard<std::mutex> lk(g_out.mu);
    g_out.pending.append(g_frame);
    g_frame.clear();
    if (g_out.pending.size() >= (1u << 20)) g_out.cv.notify_one();
}

void note(const std::string& s) {
    Rec r;
    r.u16(static_cast<uint16_t>(s.size()));
    r.bytes(s.data(), s.size());
    emit(R_NOTE, r);
}

std::string json_escape(const std::string& s) {
    std::string o;
    for (char c : s) {
        if (c == '"' || c == '\\') o.push_back('\\');
        if (static_cast<unsigned char>(c) < 0x20) continue;
        o.push_back(c);
    }
    return o;
}

bool out_open(const std::string& path, const std::string& extra_json) {
    std::lock_guard<std::mutex> fl(g_out.fmu);
    g_out.f = fopen(path.c_str(), "wb");
    if (!g_out.f) return false;
    std::string js = "{\"format\":\"btdb-trace\",\"version\":5,\"game\":\"BTDB-Steam 6.24\",\"uuid\":\"";
    char u[40];
    snprintf(u, sizeof u, "%02X%02X%02X%02X-%02X%02X-%02X%02X-%02X%02X-%02X%02X%02X%02X%02X%02X", kUUID[0], kUUID[1],
             kUUID[2], kUUID[3], kUUID[4], kUUID[5], kUUID[6], kUUID[7], kUUID[8], kUUID[9], kUUID[10], kUUID[11],
             kUUID[12], kUUID[13], kUUID[14], kUUID[15]);
    js += u;
    js += "\",\"pid\":" + std::to_string(getpid()) + ",\"unix_time\":" + std::to_string(time(nullptr));
    js += ",\"slide\":" + std::to_string(g_slide) + ",\"every\":" + std::to_string(g_every);
    js += ",\"frame_semantics\":\"end of tick n of one slot (after CGame::Process and the controller FixedProcess)\"";
    js += ",\"records\":[";
    bool first = true;
    for (const Schema& s : kSchemas) {
        if (!first) js += ",";
        first = false;
        js += "{\"type\":" + std::to_string(s.type) + ",\"name\":\"" + s.name + "\",\"fmt\":\"" + s.fmt +
              "\",\"fields\":\"" + json_escape(s.fields) + "\"}";
    }
    js += "]" + extra_json + "}";
    fwrite("BTDBTRC1", 1, 8, g_out.f);
    uint32_t n = static_cast<uint32_t>(js.size());
    fwrite(&n, 4, 1, g_out.f);
    fwrite(js.data(), 1, js.size(), g_out.f);
    fflush(g_out.f);
    return true;
}

// ---------------------------------------------------------------------------------------------------------------
// per-match state
struct MatchState {
    uintptr_t gs = 0;
    uintptr_t games[2] = {0, 0};
    uint32_t index = 0;
    uint32_t tick[2] = {0, 0};
    bool recording = false;
    std::unordered_set<uint64_t> classes_sent;
    std::unordered_map<uintptr_t, uint32_t> paths[2];
    size_t tower_names_sent = 0;
    size_t power_names_sent = 0;
    uintptr_t setup_profile[2] = {0, 0};  // CGameProfile the last setup record of the slot describes
} g_match;
uint32_t g_match_counter = 0;

bool is_projectile_vtable(uintptr_t vptr) {
    uint64_t u = unslid(vptr);
    return std::binary_search(kProjectileVtables, kProjectileVtables + kNumProjectileVtables, u);
}

void ensure_class(uintptr_t vptr) {
    if (!vptr) return;
    uint64_t u = unslid(vptr);
    if (!g_match.classes_sent.insert(u).second) return;
    std::string name;
    uintptr_t ti = *reinterpret_cast<const uintptr_t*>(vptr - 8);  // vptr[-1] = typeinfo
    if (ti) {
        uintptr_t np = rd<uintptr_t>(ti, 8) & ~(1ULL << 63);
        if (np) {
            const char* c = reinterpret_cast<const char*>(np);
            size_t n = strnlen(c, 256);
            name.assign(c, n);
        }
    }
    Rec r;
    r.u64(u);
    r.u16(static_cast<uint16_t>(name.size()));
    r.bytes(name.data(), name.size());
    emit(R_CLASS, r);
}

// Names of flag-string category 0 of a factory's CFlagStringConvertor. StringToFlag (0x100029c08) returns
// 1 << i when the category's mode dword (+0) is 0, else the index i.
// Trace category 0 = tower types (CTowerFactory), 1 = powers (CPowerFactory). Re-sent when the list grows.
void send_names(uint32_t trace_category, uintptr_t factory, uint32_t conv_off, size_t& sent) {
    if (!factory) return;
    uintptr_t conv = factory + conv_off;
    uintptr_t node = rd<uintptr_t>(conv, CONV_CATEGORIES);
    uintptr_t end = conv + CONV_CATEGORIES + 8;
    for (int guard = 0; node && node != end && guard < 256; ++guard) {
        if (rd<uint32_t>(node, CONV_NODE_KEY) == 0) {
            uintptr_t cat = node + CONV_NODE_VALUE;
            uintptr_t names = cat + CONV_CAT_NAMES;
            size_t n = vec_len(names, 24);
            if (n == sent || n > 4096) return;
            Rec r;
            r.u32(trace_category);
            r.u32(static_cast<uint32_t>(n));
            r.u32(rd<uint32_t>(cat, CONV_CAT_MODE));
            uintptr_t b = rd<uintptr_t>(names, 0);
            for (size_t i = 0; i < n; ++i) {
                std::string s = read_string(b + 24 * i);
                r.u16(static_cast<uint16_t>(s.size()));
                r.bytes(s.data(), s.size());
            }
            emit(R_TYPENAMES, r);
            sent = n;
            return;
        }
        node = tree_next(node);
    }
}

void send_type_names(uintptr_t gsp) {
    send_names(0, rp(gsp, GSP_TF), TF_CONVERTOR, g_match.tower_names_sent);
    send_names(1, rp(gsp, GSP_PF), PF_CONVERTOR, g_match.power_names_sent);
}

// vector<std::string> (24-byte libc++ strings); empty when implausible
std::vector<std::string> read_string_vec(uintptr_t vec, size_t limit = 64) {
    std::vector<std::string> out;
    size_t n = vec_len(vec, 24);
    if (n > limit) return out;
    uintptr_t b = rd<uintptr_t>(vec, 0);
    for (size_t i = 0; i < n; ++i) {
        std::string s = read_string(b + 24 * i);
        if (s.size() > 255) s.resize(255);
        out.push_back(s);
    }
    return out;
}

// Match configuration of one slot, sent before its first frame and again if its CGameProfile is replaced:
//   map name      CGame+0xe8 SGameScreenPacket copy, +0x350 std::string (CGame::ResetGame -> CGame::LoadMap -> CMap::Load
//                 "Assets/JSON/LevelDefinitions/" + name), field side packet+0x8 (CMap::eSide: 0 left, else right)
//   rule names    packet+0x320 vector<std::string> (CGame::LoadRules -> CGameRuleFactory::GetInfo)
//   mode etc.     CGameProfile+0x94 eGameModes, +0x90 eGameType, +0x98 eGameDifficulty (CGameProfile::StartGame)
//   loadout       CGameProfile+0x188 tower names, +0x1a0 power names (copies of SGameSetup+0x70 / +0x88)
void send_setup(int slot, uintptr_t game, uintptr_t prof) {
    if (!game || !prof || g_match.setup_profile[slot] == prof) return;
    g_match.setup_profile[slot] = prof;
    uintptr_t pk = game + GAME_PACKET;
    std::string map = read_string(pk + PACKET_MAP_NAME);
    if (map.size() > 255) map.resize(255);
    std::vector<std::string> lists[3] = {read_string_vec(pk + PACKET_RULE_NAMES), read_string_vec(prof + PROFILE_TOWERS),
                                         read_string_vec(prof + PROFILE_POWERS)};
    Rec r;
    r.u8(static_cast<uint8_t>(slot));
    r.u8(0);
    r.u16(0);
    r.i32(rd<int32_t>(pk, PACKET_SIDE));
    r.i32(rd<int32_t>(prof, PROFILE_GAME_MODE));
    r.i32(rd<int32_t>(prof, PROFILE_GAME_TYPE));
    r.i32(rd<int32_t>(prof, PROFILE_DIFFICULTY));
    r.u16(static_cast<uint16_t>(map.size()));
    for (const auto& l : lists) r.u16(static_cast<uint16_t>(l.size()));
    r.bytes(map.data(), map.size());
    for (const auto& l : lists) {
        for (const std::string& s : l) {
            r.u16(static_cast<uint16_t>(s.size()));
            r.bytes(s.data(), s.size());
        }
    }
    emit(R_SETUP, r);
    logf("setup slot %d: map=%s side=%d mode=%d rules=%zu towers=%zu powers=%zu", slot, map.c_str(),
         rd<int32_t>(pk, PACKET_SIDE), rd<int32_t>(prof, PROFILE_GAME_MODE), lists[0].size(), lists[1].size(),
         lists[2].size());
}

uint32_t bloon_id(uintptr_t b) { return b ? rd<uint32_t>(b, BLOON_ID) : 0; }
uint32_t tower_id(uintptr_t t) { return t ? rd<uint32_t>(t, TOWER_ID) : 0; }

// ---------------------------------------------------------------------------------------------------------------
// snapshot of one slot (end of tick)
void snapshot(int slot, uintptr_t ctrl, uintptr_t game) {
    uintptr_t gs = g_match.gs;
    uintptr_t gsp = rp(game, GAME_GSP);
    if (!gsp) return;
    uintptr_t bm = rp(gsp, GSP_BM), wtm = rp(gsp, GSP_WTM), tm = rp(gsp, GSP_TM), rm = rp(gsp, GSP_RM);
    uintptr_t prof = rp(gsp, GSP_PROFILE), rf = rp(gsp, GSP_RF);
    if (!bm || !wtm || !tm || !rm || !prof) return;
    uint32_t tick = g_match.tick[slot];

    send_type_names(gsp);
    send_setup(slot, game, prof);

    size_t nb = vec_len(bm + BM_BLOONS, 8), nt = vec_len(tm + TM_TOWERS, 8), nk = vec_len(wtm + WTM_TASKS, 8);
    {
        Rec r;
        r.u8(static_cast<uint8_t>(slot));
        r.u8(rd<uint8_t>(game, GAME_OVER1));
        r.u8(rd<uint8_t>(game, GAME_OVER2));
        r.u8(static_cast<uint8_t>(std::min(g_every, 255)));
        r.u32(tick);
        r.f64(rd<double>(prof, PROFILE_CLOCK));
        r.f32(gs ? rd<float>(gs, GS_STEP) : NAN);
        r.f32(gs ? rd<float>(gs, GS_ACC) : NAN);
        r.f32(gs ? rd<float>(gs, GS_SPEED) : NAN);
        r.f32(gs ? rd<float>(gs, GS_PROCMUL) : NAN);
        r.u32(static_cast<uint32_t>(nb));
        r.u32(static_cast<uint32_t>(nt));
        r.u32(static_cast<uint32_t>(nk));
        emit(R_FRAME, r);
    }
    {  // player (profile + controller income timer)
        // vtable address point = entry of slot +0x18 minus 0x18
        uint64_t cvt = unslid(rd<uintptr_t>(ctrl, 0));
        float itimer = NAN;
        double ntimer = NAN;
        if (cvt == VT_CPlayerGameController__FixedProcess - 0x18) itimer = rd<float>(ctrl, CTRL_INCOME_TIMER);
        if (cvt == VT_CNetworkGameController__FixedProcess - 0x18 ||
            cvt == VT_CCommandQueueGameController__FixedProcess - 0x18)
            ntimer = rd<double>(ctrl, CTRL_NET_INCOME_TIMER);
        Rec r;
        r.f64(crypt_f64(prof + PROFILE_CASH));
        r.f64(crypt_f64(prof + PROFILE_INCOME));
        r.f32(crypt_f32(prof + PROFILE_INCOME_MULT));
        r.i32(crypt_i32(prof + PROFILE_LIVES));
        r.f32(itimer);
        r.f64(ntimer);
        r.f32(crypt_f32(prof + PROFILE_GLOBAL_CD));
        r.u8(rd<uint8_t>(prof, PROFILE_STARTED));
        // cursor: CInput (gsp+0x18) touch 0; GetPosition type 1 = the point hover collection and manual aim use
        uintptr_t in = rp(gsp, GSP_INPUT);
        r.u8(in ? 1 : 0);
        r.u32(in ? rd<uint32_t>(in, INPUT_STATE) : 0);
        for (uint32_t k = 0; k < 6; ++k) r.f32(in ? rd<float>(in, INPUT_POS + 4 * k) : NAN);
        emit(R_PLAYER, r);
    }
    {  // round
        Rec r;
        r.i32(crypt_i32(rm + RM_ROUND));
        r.u8(rd<uint8_t>(rm, RM_ACTIVE));
        r.u8(rd<uint8_t>(rm, RM_SPAWNING));
        r.u16(0);
        r.f32(rd<float>(rm, RM_WINDOW));
        r.i32(rd<int32_t>(rm, RM_RBE));
        r.u32(rf ? rd<uint32_t>(rf, RF_ROUND) : 0);
        r.u32(rf ? rd<uint32_t>(rf, RF_RNG) : 0);
        r.u32(rd<uint32_t>(bm, BM_RNG));
        r.f32(rd<float>(bm, BM_CELL_W));
        r.f32(rd<float>(bm, BM_CELL_H));
        r.u32(static_cast<uint32_t>(vec_len(rm + RM_SENT, 8)));
        r.u32(static_cast<uint32_t>(vec_len(rm + RM_QUEUE2, 8)));
        emit(R_ROUND, r);
    }
    if (slot == 0 && gs) {  // CGameScreen round-start timers (shared)
        uintptr_t b = rd<uintptr_t>(gs, GS_TIMERS), e = rd<uintptr_t>(gs, GS_TIMERS + 8);
        size_t n = (b && e >= b) ? (e - b) / 12 : 0;
        for (size_t i = 0; i < n && i < 64; ++i) {
            Rec r;
            r.f32(rd<float>(b, static_cast<uint32_t>(12 * i)));
            r.f32(rd<float>(b, static_cast<uint32_t>(12 * i + 4)));
            r.u32(rd<uint32_t>(b, static_cast<uint32_t>(12 * i + 8)));
            emit(R_TIMER, r);
        }
    }
    {  // power trackers: map<u64, PowerUseTracker>
        uintptr_t node = rd<uintptr_t>(prof, PROFILE_TRACKERS);
        uintptr_t end = prof + PROFILE_TRACKERS + 8;
        for (int guard = 0; node && node != end && guard < 32; ++guard) {
            uintptr_t t = node + TRACKER_NODE_VALUE;
            Rec r;
            r.u64(rd<uint64_t>(node, TRACKER_NODE_KEY));
            r.f32(crypt_f32(t + TRACKER_ELAPSED));
            r.i64(crypt_i64(t + TRACKER_USES));
            emit(R_POWER, r);
            node = tree_next(node);
        }
    }
    {  // wave queues
        const uint32_t qs[2] = {RM_SENT, RM_QUEUE2};
        for (int q = 0; q < 2; ++q) {
            for_each_vec_ptr(rm + qs[q], [&](size_t i, uintptr_t w) {
                if (!w) return;
                Rec r;
                r.u8(static_cast<uint8_t>(q));
                r.u8(rd<uint8_t>(w, WAVE_CAMO));
                r.u8(rd<uint8_t>(w, WAVE_REGEN));
                r.u8(rd<uint8_t>(w, WAVE_SENT));
                r.u32(static_cast<uint32_t>(i));
                r.u32(rd<uint32_t>(w, WAVE_BLOON));
                r.u32(rd<uint32_t>(w, WAVE_COUNT));
                r.f32(rd<float>(w, WAVE_RAW_INTERVAL));
                r.f32(rd<float>(w, WAVE_DURATION));
                r.u32(rd<uint32_t>(w, WAVE_ID));
                r.f32(rd<float>(w, WAVE_INTERVAL));
                r.f32(rd<float>(w, WAVE_TIMER));
                r.u32(static_cast<uint32_t>(vec_len(w + 0x38, 12)));
                r.u64(w);  // object identity (a new pointer in the sent queue = a new send)
                emit(R_WAVE, r);
            }, 64);
        }
    }
    // aircraft (CAircraftManager, gsp+0x108): their pursuit / curve targets are matched against this frame's bloons
    uintptr_t am = rp(gsp, GSP_AIRCRAFT);
    size_t na = am ? vec_len(am + AM_LIST, 8) : 0;
    std::unordered_map<uintptr_t, uint32_t> live_bloons;
    // bloons (vector order) and their statuses
    for_each_vec_ptr(bm + BM_BLOONS, [&](size_t, uintptr_t b) {
        if (!b) return;
        if (na) live_bloons.emplace(b, rd<uint32_t>(b, BLOON_ID));
        uintptr_t info = rp(b, BLOON_INFO);
        uintptr_t path = rp(b, BLOON_PATH);
        auto& pm = g_match.paths[slot];
        uint32_t pidx;
        auto it = pm.find(path);
        if (it == pm.end()) {
            pidx = static_cast<uint32_t>(pm.size());
            pm.emplace(path, pidx);
        } else {
            pidx = it->second;
        }
        uint64_t mask = 0;
        uint8_t nst = 0;
        uintptr_t node = rd<uintptr_t>(b, BLOON_STATUSES), end = b + BLOON_STATUSES + 8;
        for (int guard = 0; node && node != end && guard < 64; ++guard) {
            mask |= rd<uint64_t>(node, 0x20);
            ++nst;
            node = tree_next(node);
        }
        Rec r;
        r.u32(rd<uint32_t>(b, BLOON_ID));
        r.u32(info ? rd<uint32_t>(info, BINFO_TYPE) : 0);
        r.f32(rd<float>(b, BLOON_POS));
        r.f32(rd<float>(b, BLOON_POS + 4));
        r.f32(rd<float>(b, BLOON_DISTANCE));
        r.f32(rd<float>(b, BLOON_HEALTH));
        r.f32(rd<float>(b, BLOON_MAX_HEALTH));
        r.bytes(reinterpret_cast<const void*>(b + BLOON_FLAGS), 8);
        r.u32(rd<uint32_t>(b, BLOON_IMMUNITY));
        r.u8(rd<uint8_t>(b, BLOON_REMOVED));
        r.u8(nst);
        r.u16(0);
        r.u64(mask);
        r.u32(pidx);
        emit(R_BLOON, r);
        node = rd<uintptr_t>(b, BLOON_STATUSES);
        for (int guard = 0; node && node != end && guard < 64; ++guard) {
            uintptr_t st = rd<uintptr_t>(node, 0x28);
            uintptr_t vt = st ? rd<uintptr_t>(st, 0) : 0;
            ensure_class(vt);
            Rec s;
            s.u32(rd<uint32_t>(b, BLOON_ID));
            s.u32(0);
            s.u64(rd<uint64_t>(node, 0x20));
            s.u64(unslid(vt));
            s.f32(st ? rd<float>(st, STATUS_DURATION) : NAN);
            s.f32(st ? rd<float>(st, STATUS_REMAINING) : NAN);
            s.i32(st ? rd<int32_t>(st, STATUS_LAYERS) : 0);
            s.u8(st ? rd<uint8_t>(st, STATUS_EXPIRED) : 0);
            s.u8(0);
            s.u16(0);
            emit(R_STATUS, s);
            node = tree_next(node);
        }
    });
    // weapon records of one CBaseTower (towers and aircraft)
    auto emit_weapons = [&](uintptr_t t) {
        for_each_vec_ptr(t + TOWER_SLOTS, [&](size_t i, uintptr_t s) {
            uintptr_t w = rp(s, SLOT_WEAPON);
            if (!s || !w) return;
            uintptr_t wvt = rd<uintptr_t>(w, 0);
            ensure_class(wvt);
            Rec q;
            q.u32(rd<uint32_t>(t, TOWER_ID));
            q.u8(static_cast<uint8_t>(i));
            q.u8(rd<uint8_t>(s, SLOT_ENABLED));
            q.u8(rd<uint8_t>(w, WEAPON_ENABLED));
            q.u8(rd<uint8_t>(w, WEAPON_MANUAL));
            q.u32(rd<uint32_t>(w, WEAPON_STATE));
            q.f32(rd<float>(w, WEAPON_TIMER));
            q.u32(bloon_id(rp(w, WEAPON_TARGET)));
            q.f32(rd<float>(w, WEAPON_FIRE_DELAY));
            q.f32(rd<float>(w, WEAPON_COOLDOWN));
            q.f32(rd<float>(w, WEAPON_RANGE));
            q.i32(crypt_i32(w + WEAPON_AMMO_CAP));
            q.i32(rd<int32_t>(w, WEAPON_AMMO_LEFT));
            q.u32(crypt_u32(w + WEAPON_MAX_SHOTS));
            q.u32(rd<uint32_t>(w, WEAPON_SHOTS));
            q.u64(unslid(wvt));
            // v5: bank balance (uint, exact in a float below 2^24); only a weapon with MaxMoney is a bank
            q.f32(rd<uint32_t>(w, WEAPON_MAX_MONEY) ? static_cast<float>(crypt_u32(w + WEAPON_BALANCE)) : NAN);
            emit(R_WEAPON, q);
        }, 64);
    };
    // towers (placement order) and weapons
    for_each_vec_ptr(tm + TM_TOWERS, [&](size_t, uintptr_t t) {
        if (!t) return;
        uintptr_t vt = rd<uintptr_t>(t, 0);
        ensure_class(vt);
        size_t nslots = vec_len(t + TOWER_SLOTS, 8);
        Rec r;
        r.u32(rd<uint32_t>(t, TOWER_ID));
        r.u64(rd<uint64_t>(t, TOWER_TYPE));
        r.f32(rd<float>(t, TOWER_POS));
        r.f32(rd<float>(t, TOWER_POS + 4));
        r.u32(crypt_u32(t + TOWER_UL0));
        r.u32(crypt_u32(t + TOWER_UL1));
        r.u32(crypt_u32(t + TOWER_SPENT));
        r.u32(rd<uint32_t>(t, TOWER_TARGET_MODE));
        r.u32(rd<uint32_t>(t, TOWER_RNG));
        r.u32(rd<uint32_t>(t, TOWER_SHOTS));
        r.u8(rd<uint8_t>(t, TOWER_REMOVED));
        r.u8(rd<uint8_t>(t, TOWER_HAND));
        r.u8(static_cast<uint8_t>(std::min<size_t>(nslots, 255)));
        r.u8(0);
        r.u64(unslid(vt));
        r.u32(static_cast<uint32_t>(vec_len(t + TOWER_CHILDREN, 8)));
        r.f32(rd<float>(t, TOWER_MANUAL_TARGET));
        r.f32(rd<float>(t, TOWER_MANUAL_TARGET + 4));
        r.f32(rd<float>(t, TOWER_ANGLE));
        r.f32(rd<float>(t, TOWER_LAUNCH_OFFSET));
        r.f32(rd<float>(t, TOWER_LAUNCH_OFFSET + 4));
        r.f32(rd<float>(t, TOWER_LAUNCH_ROT));
        r.u8(rd<uint8_t>(t, TOWER_MANUAL_DIRTY));
        emit(R_TOWER, r);
        emit_weapons(t);
    });
    // aircraft (v4): CAircraftManager order (= processing order), each followed by its weapons
    auto bloon_ref = [&](uintptr_t p) -> uint32_t {  // pointer -> id of a live bloon of this frame, never dereferenced
        if (!p) return 0;
        auto it = live_bloons.find(p);
        return it == live_bloons.end() ? 0xffffffffu : it->second;
    };
    if (na) {
        for_each_vec_ptr(am + AM_LIST, [&](size_t, uintptr_t a) {
            if (!a) return;
            uintptr_t vt = rd<uintptr_t>(a, 0);
            ensure_class(vt);
            uintptr_t user = rd<uintptr_t>(a, AIR_USER_TOWER);
            int32_t child = -1;
            if (user) {
                for_each_vec_ptr(user + TOWER_CHILDREN, [&](size_t i, uintptr_t c) {
                    if (c == a && child < 0) child = static_cast<int32_t>(i);
                }, 64);
            }
            Rec r;
            r.u32(rd<uint32_t>(a, TOWER_ID));
            r.u32(tower_id(user));
            r.i32(child);
            r.u64(rd<uint64_t>(a, TOWER_TYPE));
            r.u64(unslid(vt));
            r.f32(rd<float>(a, TOWER_POS));
            r.f32(rd<float>(a, TOWER_POS + 4));
            r.f32(rd<float>(a, TOWER_ANGLE));
            r.u32(rd<uint32_t>(a, AIR_MODE));
            r.u32(rd<uint32_t>(a, AIR_PREV_MODE));
            r.f32(rd<float>(a, AIR_TARGET));
            r.f32(rd<float>(a, AIR_TARGET + 4));
            r.u8(rd<uint8_t>(a, AIR_TARGET_DIRTY));
            r.u8(rd<uint8_t>(a, AIR_ON_PATH));
            r.u8(rd<uint8_t>(a, AIR_USE_TARGET_PATH));
            r.u8(rd<uint8_t>(a, TOWER_REMOVED));
            r.u8(rd<uint8_t>(a, AIR_ROTATES));
            r.u8(rd<uintptr_t>(a, AIR_HAS_PATH) ? 1 : 0);
            r.u8(static_cast<uint8_t>(std::min<size_t>(vec_len(a + TOWER_SLOTS, 8), 255)));
            r.u8(0);
            r.i32(rd<int32_t>(a, AIR_PATH_INDEX));
            r.f32(rd<float>(a, AIR_DIST));
            r.f32(rd<float>(a, AIR_VEL));
            r.f32(rd<float>(a, AIR_VEL + 4));
            r.f32(rd<float>(a, AIR_CENTRE));
            r.f32(rd<float>(a, AIR_CENTRE + 4));
            r.f32(rd<float>(a, AIR_RADIUS));
            r.f32(rd<float>(a, AIR_SPEED));
            for (uint32_t k = 0; k < 4; ++k) r.f32(rd<float>(a, AIR_PATROL + 4 * k));
            r.i32(rd<int32_t>(a, AIR_PATROL_IDX));
            r.u32(bloon_ref(rd<uintptr_t>(a, AIR_PURSUIT)));
            r.u32(rd<uint32_t>(a, AIR_CURVE_IDX));
            r.u32(bloon_ref(rd<uintptr_t>(a, AIR_CURVE_TARGET)));
            r.f32(rd<float>(a, AIR_JOIN_T));
            r.f32(rd<float>(a, AIR_JOIN_T + 4));
            r.f32(rd<float>(a, AIR_JOIN_D));
            r.f32(rd<float>(a, AIR_JOIN_D + 4));
            r.u32(rd<uint32_t>(a, TOWER_RNG));
            r.u32(rd<uint32_t>(a, TOWER_SHOTS));
            r.u64(a);  // object identity
            emit(R_AIRCRAFT, r);
            emit_weapons(a);
        }, 256);
    }
    // tasks (insertion order); projectile fields only for CProjectile-derived classes
    for_each_vec_ptr(wtm + WTM_TASKS, [&](size_t, uintptr_t k) {
        if (!k) return;
        uintptr_t vt = rd<uintptr_t>(k, 0);
        ensure_class(vt);
        bool proj = is_projectile_vtable(vt);
        uintptr_t w = rp(k, TASK_WEAPON);
        Rec r;
        r.u64(unslid(vt));
        r.u32(w ? tower_id(rp(w, WEAPON_TOWER)) : 0);
        r.u8(rd<uint8_t>(k, TASK_DEAD));
        r.u8(proj ? 1 : 0);
        r.u16(0);
        if (proj) {
            r.u32(rd<uint32_t>(k, PROJ_ID));
            r.f32(rd<float>(k, PROJ_POS));
            r.f32(rd<float>(k, PROJ_POS + 4));
            r.f32(rd<float>(k, PROJ_PREV));
            r.f32(rd<float>(k, PROJ_PREV + 4));
            r.i32(crypt_i32(k + PROJ_PIERCE));
            r.u32(static_cast<uint32_t>(vec_len(k + PROJ_HITS, 4)));
            r.u32(bloon_id(rp(k, PROJ_TARGET)));
            r.f32(rd<float>(k, PROJ_ELAPSED));
            r.f32(rd<float>(k, PROJ_LIFETIME));
            r.u32(rd<uint32_t>(k, PROJ_COLLISION));
        } else {
            r.u32(0);
            r.f32(rd<float>(k, PROJ_POS));
            r.f32(rd<float>(k, PROJ_POS + 4));
            r.f32(0);
            r.f32(0);
            r.i32(0);
            r.u32(0);
            r.u32(0);
            r.f32(0);
            r.f32(0);
            r.u32(0);
        }
        r.u64(k);  // object identity (task lifetime tracking, e.g. collectables)
        emit(R_TASK, r);
    });
    {
        Rec r;
        r.u8(static_cast<uint8_t>(slot));
        r.u32(tick);
        emit(R_FRAME_END, r);
    }
    commit_frame();
}

// ---------------------------------------------------------------------------------------------------------------
// hook management
bool write_ptr(uint64_t entry_unslid, uintptr_t value) {
    uintptr_t addr = slid(entry_unslid);
    long pg = sysconf(_SC_PAGESIZE);
    uintptr_t page = addr & ~static_cast<uintptr_t>(pg - 1);
    // __DATA,__const of this binary is rw (initprot 3); mprotect is a no-op safeguard.
    mprotect(reinterpret_cast<void*>(page), static_cast<size_t>(pg), PROT_READ | PROT_WRITE);
    __atomic_store_n(reinterpret_cast<uintptr_t*>(addr), value, __ATOMIC_SEQ_CST);
    return *reinterpret_cast<uintptr_t*>(addr) == value;
}

template <int I>
void hk_fixed_n(void* ctrl, const void* gt);

void install_fixed_hooks();
void remove_fixed_hooks() {
    for (int i = 0; i < kNumFixedHooks; ++i) {
        if (g_fixed_hooks[i].installed) {
            write_ptr(g_fixed_hooks[i].entry, slid(g_fixed_hooks[i].fn));
            g_fixed_hooks[i].installed = false;
        }
    }
}

void go_dormant(const char* why) {
    remove_fixed_hooks();
    if (g_gs_hook_installed) {
        write_ptr(VT_CGameScreen__Process, slid(FN_CGameScreen__Process));
        g_gs_hook_installed = false;
    }
    g_dormant = true;
    g_match.recording = false;
    out_close();
    logf("DORMANT: %s. All hooked vtable entries restored; nothing is recorded until the game restarts.", why);
}

void end_match(const char* why) {
    if (g_match.recording) {
        logf("match %u ended (%s): ticks slot0=%u slot1=%u", g_match.index, why, g_match.tick[0], g_match.tick[1]);
        out_close();
    }
    remove_fixed_hooks();
    g_match = MatchState();
}

// <dir>/battles_tv/ when spectating, else <dir>/validation/; btdb_<date>_<time>_<map>_<mode>_m<n>.btrace
// (map = SGameScreenPacket+0x350 of slot 0's CGame, mode = packet+0x54 eGameModes; "unknown" if unreadable)
std::string trace_path(uintptr_t game, bool spectating) {
    static const char* kModes[] = {"Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox"};
    char ts[64];
    time_t t = time(nullptr);
    strftime(ts, sizeof ts, "%Y%m%d_%H%M%S", localtime(&t));
    std::string map, mode = "unknown";
    if (game) {
        for (char c : read_string(game + GAME_PACKET + PACKET_MAP_NAME))
            if (isalnum(static_cast<unsigned char>(c)) || c == '_' || c == '-') map.push_back(c);
        int32_t m = rd<int32_t>(game + GAME_PACKET, PACKET_GAME_MODE);
        if (m >= 0 && m < 6) mode = kModes[m];
    }
    if (map.empty() || map.size() > 64) map = "unknown";
    std::string dir = g_dir + (spectating ? "/battles_tv" : "/validation");
    mkdir(dir.c_str(), 0755);
    return dir + "/btdb_" + ts + "_" + map + "_" + mode + "_m" + std::to_string(g_match.index) + ".btrace";
}

void begin_match(uintptr_t gs) {
    g_match = MatchState();
    g_match.gs = gs;
    g_match.games[0] = rd<uintptr_t>(gs, GS_GAMES);
    g_match.games[1] = rd<uintptr_t>(gs, GS_GAMES + 8);
    g_match.index = ++g_match_counter;
    int32_t local = rd<int32_t>(gs, GS_LOCAL_SLOT);
    uint8_t online = rd<uint8_t>(gs, GS_ONLINE);
    uint8_t skip = rd<uint8_t>(slid(D_g_bSkipGameConnection), 0);
    uint8_t ghost = rd<uint8_t>(gs, GS_GHOST);
    bool spectating = local == -1;
    bool live_online = !spectating && online && !skip;
    logf("match %u detected: local_slot=%d spectating=%d online_flag=%d skip_connection=%d ghost=%d", g_match.index,
         local, spectating, online, skip, ghost);
    if (live_online && !g_allow_online) {
        go_dormant("live online match detected (not spectating, CGameScreen+0x6c4 set, no skip-connection flag). "
                   "The recorder never runs in online matches; set BTDB_TRACE_ALLOW_ONLINE=private only for a private "
                   "match against your own second account");
        return;
    }
    std::string path = trace_path(g_match.games[0], spectating);
    uintptr_t gw = rd<uintptr_t>(slid(D_CGlobalVariables_pInstance), 0);
    std::string extra = ",\"match\":{\"index\":" + std::to_string(g_match.index) +
                        ",\"local_slot\":" + std::to_string(local) + ",\"spectating\":" + (spectating ? "true" : "false") +
                        ",\"live_online\":" + (live_online ? "true" : "false") + "}";
    if (!out_open(path, extra)) {
        logf("cannot open %s: recording disabled for this match", path.c_str());
        return;
    }
    g_match.recording = true;
    {
        Rec r;
        r.u32(g_match.index);
        r.i32(local);
        r.u8(spectating);
        r.u8(online);
        r.u8(skip);
        r.u8(ghost);
        r.u32(gw ? rd<uint32_t>(gw, 0) : 0);
        r.u32(gw ? rd<uint32_t>(gw, 4) : 0);
        r.u64(gs);
        r.u64(g_match.games[0]);
        r.u64(g_match.games[1]);
        r.f32(rd<float>(gs, GS_STEP));
        for (int s = 0; s < 2; ++s) {
            uintptr_t gsp = rp(g_match.games[s], GAME_GSP);
            uintptr_t map = rp(gsp, GSP_MAP);
            for (int k = 0; k < 4; ++k) r.f32(map ? rd<float>(map, MAP_RECT + 4 * k) : NAN);
        }
        for (int s = 0; s < 2; ++s) {
            uintptr_t c = rd<uintptr_t>(gs, GS_CONTROLLERS + 8 * s);
            r.u64(c ? unslid(rd<uintptr_t>(c, 0)) : 0);
        }
        for (int s = 0; s < 2; ++s) r.u8(g_match.games[s] ? rd<uint8_t>(g_match.games[s], GAME_SIMTYPE) : 0xff);
        emit(R_MATCH, r);
        note(live_online ? "live online private match (BTDB_TRACE_ALLOW_ONLINE=private); read-only recording"
                         : (spectating ? "spectating (both fields are mirrors)" : "offline/local match"));
        commit_frame();
    }
    install_fixed_hooks();
    logf("recording match %u to %s", g_match.index, path.c_str());
}

void hk_gs_process(void* self, const void* gt) {
    fn_process_t orig = g_orig_gs_process;
    if (!g_dormant) {
        uintptr_t gs = reinterpret_cast<uintptr_t>(self);
        uintptr_t g0 = rd<uintptr_t>(gs, GS_GAMES), g1 = rd<uintptr_t>(gs, GS_GAMES + 8);
        bool same = g_match.gs == gs && g_match.games[0] == g0 && g_match.games[1] == g1;
        if (!same) {
            if (g_match.gs) end_match("game objects changed");
            if (g0 && g1) begin_match(gs);
        }
    }
    orig(self, gt);
}

void on_fixed(void* ctrl) {
    if (g_dormant || !g_match.recording) return;
    uintptr_t c = reinterpret_cast<uintptr_t>(ctrl);
    uintptr_t game = rd<uintptr_t>(c, CTRL_GAME);
    int slot = game == g_match.games[0] ? 0 : (game == g_match.games[1] ? 1 : -1);
    if (slot < 0) return;
    uint32_t tick = g_match.tick[slot]++;
    if (g_every > 1 && (tick % static_cast<uint32_t>(g_every)) != 0) return;
    snapshot(slot, c, game);
}

template <int I>
void hk_fixed_n(void* ctrl, const void* gt) {
    g_fixed_hooks[I].orig(ctrl, gt);
    on_fixed(ctrl);
}

void install_fixed_hooks() {
    static fn_process_t fns[] = {hk_fixed_n<0>, hk_fixed_n<1>, hk_fixed_n<2>, hk_fixed_n<3>, hk_fixed_n<4>};
    for (int i = 0; i < kNumFixedHooks; ++i) {
        VtHook& h = g_fixed_hooks[i];
        if (h.installed) continue;
        uintptr_t cur = rd<uintptr_t>(slid(h.entry), 0);
        if (cur != slid(h.fn)) {
            logf("vtable entry %#llx holds %#lx, expected %#lx: hook %d skipped", (unsigned long long)h.entry,
                 (unsigned long)unslid(cur), (unsigned long)h.fn, i);
            continue;
        }
        h.orig = reinterpret_cast<fn_process_t>(slid(h.fn));
        h.installed = write_ptr(h.entry, reinterpret_cast<uintptr_t>(fns[i]));
    }
}

bool check_uuid() {
    const mach_header_64* mh = reinterpret_cast<const mach_header_64*>(_dyld_get_image_header(0));
    if (!mh || mh->magic != MH_MAGIC_64) return false;
    const uint8_t* p = reinterpret_cast<const uint8_t*>(mh) + sizeof(mach_header_64);
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
        const load_command* lc = reinterpret_cast<const load_command*>(p);
        if (lc->cmd == LC_UUID) {
            const uuid_command* uc = reinterpret_cast<const uuid_command*>(p);
            return memcmp(uc->uuid, kUUID, 16) == 0;
        }
        p += lc->cmdsize;
    }
    return false;
}

void mkdirs(const std::string& d) {
    std::string cur;
    for (size_t i = 0; i < d.size(); ++i) {
        cur.push_back(d[i]);
        if (d[i] == '/' && cur.size() > 1) mkdir(cur.c_str(), 0755);
    }
    mkdir(d.c_str(), 0755);
}

// Run from a C++ static initializer declared after every global (see the end of this file), not from
// __attribute__((constructor)): dyld can run constructor functions before this file's C++ globals are initialised,
// which then reset g_dir to "" and every trace path became "/btdb_...".
void recorder_init() {
    if (getenv("BTDB_TRACE_DISABLE")) return;
    const char* d = getenv("BTDB_TRACE_DIR");
    g_dir = d && *d ? d : BTDB_DEFAULT_TRACE_DIR;
    mkdirs(g_dir);
    g_log = fopen((g_dir + "/recorder.log").c_str(), "a");
    const char* ev = getenv("BTDB_TRACE_EVERY");
    g_every = ev ? std::max(1, atoi(ev)) : 1;
    const char* zl = getenv("BTDB_TRACE_ZLEVEL");
    g_zlevel = zl ? std::min(9, std::max(0, atoi(zl))) : 1;
    const char* ao = getenv("BTDB_TRACE_ALLOW_ONLINE");
    g_allow_online = ao && strcmp(ao, "private") == 0;
    const char* img = _dyld_get_image_name(0);
    logf("recorder loaded into pid %d image %s", getpid(), img ? img : "?");
    if (!img || !strstr(img, "BTDB-Steam")) {
        logf("main image is not BTDB-Steam: recorder inactive");
        return;
    }
    if (!check_uuid()) {
        logf("main image UUID differs from the verified 6.24 build: recorder inactive (re-run gen_layout.py)");
        return;
    }
    g_slide = static_cast<uintptr_t>(_dyld_get_image_vmaddr_slide(0));
    uintptr_t cur = rd<uintptr_t>(slid(VT_CGameScreen__Process), 0);
    if (cur != slid(FN_CGameScreen__Process)) {
        logf("CGameScreen vtable entry holds %#lx (expected %#llx): recorder inactive", (unsigned long)unslid(cur),
             (unsigned long long)FN_CGameScreen__Process);
        return;
    }
    g_orig_gs_process = reinterpret_cast<fn_process_t>(cur);
    g_gs_hook_installed = write_ptr(VT_CGameScreen__Process, reinterpret_cast<uintptr_t>(&hk_gs_process));
    if (!g_gs_hook_installed) {
        logf("could not write the CGameScreen vtable entry: recorder inactive");
        return;
    }
    g_ok = true;
    g_out.th = std::thread(writer_loop);
    g_out.th.detach();
    logf("hooks armed: slide=%#lx every=%d zlevel=%d allow_online=%d dir=%s", (unsigned long)g_slide, g_every,
         g_zlevel, g_allow_online, g_dir.c_str());
}

__attribute__((destructor)) void recorder_fini() {
    if (!g_ok) return;
    out_close();
    logf("recorder unloaded");
}

// Declared last, so C++ initialises it after every other global in this file (in-file declaration order).
struct RecorderInit {
    RecorderInit() { recorder_init(); }
} g_recorder_init;

}  // namespace
