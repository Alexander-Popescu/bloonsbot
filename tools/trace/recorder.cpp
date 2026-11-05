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
//   Format version 6: every frame carries the round-ended flag (CGame+0xe17) and a wall-clock stamp
//   (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) right after the slot's FixedProcess returned), and every net-tick message
//   (CGameNetTickMessage, event 38) that reaches CGameScreen::HandleGameNetTick writes a `nettick` record.
//   v7 addition (btv-memscreen; additive, the header still says "version":6 because no existing record changed and
//   the header declares the new type, see bloonsim/trace/format.py): a `players` record (type 24) next to each `setup`
//   record, the two player names of the match's SMatchMetadata (CGame+0xe8 packet copy +0xaf8, players[2] +0x160
//   stride 0x68, name std::string first; filled by CGameScreen::EnterSpectateGame for Battles TV, empty otherwise).
//   Format version 8 (data-ingest2; 7 was the additive players record above under header version 6): the players
//   record continues with the match's arena room from the same SMatchMetadata copy (match_room_name +0x68,
//   match_room_crc +0x80, match_room_icon +0x88; optional JSON keys, empty / 0 when the replay has none).
//   Format: docs/ground_truth/RUNBOOK.md and bloonsim/trace/format.py (the header carries the schema).
//
// Channels
//   * file: <dir>/{battles_tv|validation}/btdb_*.btrace, zlib chunks written by a writer thread (>= 1 s or 1 MiB).
//   * ring (low latency): one POSIX shared-memory segment (default /btdb_live), one slot per commit_frame holding the
//     uncompressed records of that commit (the same bytes the file channel compresses), a sequence number per slot and
//     a commit counter written last (docs/live/G3_PLAN_2026-10-21.md section 4.1 = bloonsim/live/ring.py). The game
//     thread only copies into it: no lock, no allocation, no wait for a reader.
//   * screen state (btv-memscreen): a 4 KiB POSIX shared-memory segment (default /btdb_screen) holding the game's
//     screen tree as CScreenManager keeps it (top screen = the manager's last child, what GetTopScreenName returns):
//     per screen its name (CBaseScreen+0x118) and class (typeinfo through vptr[-1]), a seqlock-protected snapshot
//     rewritten only when the tree changes plus a per-frame heartbeat. Reader: bloonsim/btv/memscreen.py. Menus too:
//     it is the only part of the recorder that runs outside a match.
//   * UI widget tree (ui-tree-dylib, with the screen segment): a ~708 KiB POSIX shared-memory segment (default
//     /btdb_ui) holding, after every DrawView, every widget of every screen in the manager's tree (class, button
//     name, text, world rect in game screen units, shown / enabled / pressed / touch-target flags; at most 512 per
//     frame), an append-only class table and the window mapping (NSGLView inputScale / inputOffset / trueHeight,
//     window frame, view rect). Layout, offsets and their evidence: tools/trace/ui_walk.h; reader:
//     bloonsim/live/ui_tree.py. A recorded match also gets the tree as R_UICLASS / R_UI2 records when it changes.
//   * input commands (btv-inproc, feature `input`, off by default): a 4 KiB POSIX shared-memory segment (default
//     /btdb_input, InpSeg below) into which the Battles TV auto-recorder (bloonsim/btv/inproc.py) writes UI
//     navigation commands (mouse move / down / up / click / drag, keys). A CFRunLoopTimer on the main run loop drains
//     it every 10 ms ON THE APPKIT MAIN THREAD and calls the game view's own AppKit input handlers (-[NSGLView
//     mouseDown:] etc.) with an NSEvent built for the game window, exactly what AppKit would call for a real click
//     on that window; nothing goes through the system event tap, so no other window can receive it.
//   * replay files (replay-dump, feature `replay`, off by default): every Battles TV replay file the client downloads
//     when a card is opened (the match's whole input stream, docs/ground_truth/REPLAY_FORMAT.md) is copied from the
//     callback that hands it to the game into <dir>/replays/<matchID>.btdbreplay + .btdbreplay.meta.json, the layout
//     tools/replay/capture.py writes (docs/live/REPLAY_DUMP_2026-10-29.md). Nothing is requested: the bytes are the
//     ones the client already downloaded, copied before the game's own handler runs unchanged.
//
// Features (BTDB_TRACE_FEATURES, a comma list; unset = trace,ring,screen, today's behaviour)
//   trace   the file writer + the CGameScreen::Process / FixedProcess / net-tick hooks
//   ring    the shared-memory ring (needs trace to carry anything)
//   screen  the screen-state segment + the DrawView hook
//   input   the input segment + the main-thread drain. The CGameScreen::Process hook (the match detector and the
//           dormant rule) is installed whenever trace OR input OR replay is on: input never runs without the dormant
//           rule.
//   replay  the replay-file hook (std::function slot of CReplaySelectScreen::DownloadedReplay, below); off unless
//           listed. With the dormant rule: a live online match restores the slot (go_dormant) and a live private
//           match (BTDB_TRACE_ALLOW_ONLINE) writes nothing.
//   harvest (btv-headless) the headless Battles TV harvest, off unless listed, needs replay: a 4 KiB command segment
//           (/btdb_harvest, HrvSeg) drained on the main run loop; `list` calls the client's own
//           CReplayManager::SearchReplays and logs one `harvest entry` line per match, `fetch` calls its
//           RequestReplayData and writes the file with the replay writer. These are the only game functions the
//           recorder calls besides the input handlers; never while dormant or during a live match, at most one
//           request outstanding and one per 5 s (docs/live/BTV_HEADLESS_2026-10-29.md).
//
// How it hooks (the hooks only read; nothing in the game's behaviour changes)
//   * vtable slot CGameScreen::Process (vtable entry 0x100c2f6c8, vptr+0x88): records the screen pointer, detects the
//     start/end of a match and classifies it (spectator / offline / live online).
//   * vtable slot FixedProcess (vptr+0x18) of the player-slot controllers (CPlayerGameController,
//     CNetworkGameController, CCommandQueueGameController, CGhostGameController, CGameController). The engine calls
//     it once per tick per slot, right after CGame::Process(slot) (CGameScreen::Process 0x1004ce8be,
//     ProcessSpectating 0x1004cbc51). The hook calls the original, then snapshots that slot: "end of tick n".
//   * (v6) the INetworkEventDelegate vtable of CGameScreen (CGameScreen+0x2d8, entry 0x100c2fd40 = the non-virtual
//     thunk of CGameScreen::HandleGameNetTick): CNetworkGameController::HandleEvent(CGameNetworkEvent<38>*) calls it
//     through the controller's delegate (+0x260) with its slot (+0x250). The hook calls the original, then writes a
//     `nettick` record from the state the handler left (the slot's profile cash / income, CGameScreen+0x112c) and the
//     message (ping +0x64, sender clock +0x58). Installed and removed together with the FixedProcess hooks.
//   * (btv-memscreen) vtable slot DrawView of CBloonsTD5Game (entry 0x100be9500, vptr+0x30). CScreenManager::Tick is not
//     virtual; its only caller is CApp::DrawView, which CBloonsTD5Game::DrawView calls, which -[NSGLView drawView]
//     calls through this slot once per frame. The hook calls the original (the whole frame: Tick, every screen's
//     Process including CGameScreen's), then reads CApp+0x38 (the CScreenManager) and its screen tree. Installed at
//     load (when the screen segment opened), restored by go_dormant like every other hook.
//   * (replay-dump) vtable slot operator() of the std::function __func that CReplaySelectScreen::OpenReplay hands to
//     CReplayManager::RequestReplayData (entry 0x100c1b1e0 = address point 0x100c1b1b0 + 0x30; the function is
//     boost::bind(&CReplaySelectScreen::DownloadedReplay, screen, _1, _2, replay)). RequestReplayDataResponse calls it
//     with the downloaded vector<u8>; DownloadedReplay copies those bytes verbatim into CReplay+0x290 and calls
//     EnterPendingReplay -> CSpectateClient::DigestReplay, which parses +0x290..+0x298. DigestReplay is not virtual
//     (three direct calls), so its delivery callback is hooked instead: the hook copies the argument vector's bytes
//     and the bound CReplay's fields (matchID, SMatchMetadata map / names / room, createdAt), writes the files, then
//     calls the original with the arguments untouched. Installed at load, restored by go_dormant.
//   Only data pointers in __DATA,__const are swapped (no code is patched), so Rosetta 2 translation is untouched.
//   The layout constants come from btdb_layout.h, generated and statically verified by gen_layout.py.
//
// Safety
//   * Refuses to run unless the main image UUID equals the 6.24 build the offsets were verified on.
//   * A live online match (not spectating, CGameScreen+0x6c4 set and _g_bSkipGameConnection clear) puts the recorder
//     permanently dormant: every hooked vtable entry is restored and nothing is recorded, unless the user explicitly
//     sets BTDB_TRACE_ALLOW_ONLINE=private (only for a private match against their own second account).
//   * (live-armed) The matchmaking build (-DBTDB_MATCHMAKING_MODE=1, `build.py --matchmaking-mode`, mode file
//     build/btdb_recorder.mode = matchmaking; owner decision 2026-11-01: the bot reads memory and sends input in its
//     own real online matches) also honours BTDB_TRACE_ALLOW_ONLINE=matchmaking: a live online match the local player
//     is PLAYING (local slot 0 or 1; never spectating, never a Battles TV replay) stays armed, ring only (no trace
//     file unless BTDB_TRACE_ONLINE_FILE=1), the trace note `live online matchmaking (opt-in)`, and the input drain
//     delivers commands in that match. The harvest, the replay writer and the hidden-window pump still refuse. Any
//     other build ignores the value (logged) and goes dormant as above.
//   * The recorder only reads memory and never writes game state. It calls game code in one place only: with the
//     `input` feature on, the drain calls the game view's AppKit input handlers (mouse / key), only for a command the
//     auto-recorder issued, only for UI navigation (the commands are menu clicks, list drags and search-field keys),
//     and never during a live online match: dormant (or a live private match under BTDB_TRACE_ALLOW_ONLINE) refuses
//     every command (the one exception: the bot's own match in the matchmaking build, above). A command older than 2 s is refused (stale); at most 20 commands per 10 ms tick.
//     With the `harvest` feature it also calls two of the client's own Battles TV request functions on the app's
//     CReplayManager (SearchReplays, RequestReplayData), on the main thread between frames, only for a command the
//     harvest loop issued, with the dormant / live-match refusal, one request outstanding and one per 5 s.
//     With BTDB_HIDE (btv-hide) it hides the game window (AppKit calls on NSApp / the window only) and, with
//     `harvest` on and the game's frame stalled by the hidden window, calls the game's HTTP manager's own Process()
//     (the network update CApp::DrawView calls every frame); neither once dormant or during a live match.
//
// Environment
//   BTDB_TRACE_DIR        output directory (created if missing)
//   BTDB_TRACE_EVERY      record every N-th tick (default 1)
//   BTDB_TRACE_DISABLE    any value: do nothing
//   BTDB_TRACE_FEATURES   comma list of trace,ring,screen,input,replay,harvest (default trace,ring,screen)
//   BTDB_TRACE_HARVEST    harvest segment name (default btdb_harvest); "off" = no harvest even when the feature is on
//   BTDB_HIDE             none (default: the window as today) | policy (activation policy Prohibited + the window
//                         ordered out: this game QUITS then, 2026-10-29) | hide ([NSApp hide:]) | offscreen (the
//                         window moved far off screen, still ordered in) | invisible (still ordered in, its level
//                         below the desktop picture + moved off screen); see the "hidden game window" section
//   BTDB_TRACE_INPUT      input segment name (default btdb_input, i.e. /btdb_input); "off" = no input even when the
//                         feature is on
//   BTDB_TRACE_ALLOW_ONLINE=private   record a live online *private* match (read-only)
//   BTDB_TRACE_ALLOW_ONLINE=matchmaking  (matchmaking build only; ignored otherwise) stay armed in the bot's own live
//                         online match, ring only, input allowed (see Safety)
//   BTDB_TRACE_ONLINE_FILE=1  (matchmaking build only) also write the trace file of such a match
//   BTDB_TRACE_ZLEVEL     zlib level 0..9 (default 1)
//   BTDB_TRACE_RING       shared-memory ring name (default btdb_live, i.e. /btdb_live); "off" = file channel only
//   BTDB_TRACE_RING_SLOTS ring slot count (default 64)
//   BTDB_TRACE_RING_SLOT_KB  ring slot size in KiB (default 1024; a larger commit is written as an overflow marker)
//   BTDB_TRACE_SCREEN     screen-state segment name (default btdb_screen, i.e. /btdb_screen); "off" = no segment and
//                         no DrawView hook
//   BTDB_TRACE_UI         UI tree segment name (default btdb_ui, i.e. /btdb_ui); "off" = no UI tree (needs screen)

#include "btdb_layout.h"
#include "ui_walk.h"

#include <CommonCrypto/CommonDigest.h>
#include <malloc/malloc.h>
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <pthread.h>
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
#include <cerrno>
#include <cstdarg>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

// libobjc's autorelease pool entry points (what @autoreleasepool compiles to; exported, not in a public header)
extern "C" void* objc_autoreleasePoolPush(void);
extern "C" void objc_autoreleasePoolPop(void* pool);

#ifndef BTDB_DEFAULT_TRACE_DIR
#define BTDB_DEFAULT_TRACE_DIR "/tmp/btdb_traces"
#endif

// live-armed: 1 = the matchmaking build (tools/trace/build.py --matchmaking-mode); 0 = every other build
#ifndef BTDB_MATCHMAKING_MODE
#define BTDB_MATCHMAKING_MODE 0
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
    R_NETTICK = 23,
    R_PLAYERS = 24,
    // ui-tree-dylib: the UI widget tree (variable size; deliberately NOT declared in kSchemas, so every existing
    // reader skips them as unknown types; bloonsim/live/ui_tree.py reads them from the raw records):
    //   R_UI      (layout v1, no longer written: 80-byte screens, 240-byte records)
    //   R_UI2     <QQIIIIII frame wall_ns n_recs n_screens top_screen flags walk_ns dropped, then the 128-byte UiGeom,
    //             n_screens x UiScreen (96), n_recs x UiRec (272), u32 n_long, n_long x UiLongText (512)
    //             (tools/trace/ui_walk.h layout v2, ui-tree-2); layout 3 (ui-walk-text) appends u32 n_cut = 8, then
    //             n_cut u32: walked cut_button cut_text cut_sprite cut_other cut_unwalked folded_recs folded (the
    //             UiSlotHdr cut counts; a reader of layout 2 ignores the trailing bytes)
    //   R_UICLASS <HH id len, then len bytes: the class table entry id (Itanium typeinfo name), once per trace file
    //             before the first R_UI2 that uses it
    R_UI = 25,
    R_UICLASS = 26,
    R_UI2 = 27,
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
    {R_FRAME, "frame", "<BBBBIdffffIIIBQ",
     "slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers n_tasks round_end wall_ns  "
     "(v6: round_end = CGame+0xe17, set by HandleEvent(CRoundEndedEvent) @0x10021795b, cleared by "
     "HandleEvent(CRoundStartedEvent) @0x1002178af; wall_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) after the "
     "slot's FixedProcess returned)"},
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
    {R_NETTICK, "nettick", "<BBHIIQddffd",
     "slot source pad local_tick mirror_tick wall_ns cash income process_mul ping opp_game_time  (v6: one per "
     "CGameNetTickMessage handled by CGameScreen::HandleGameNetTick @0x1004dc122, written between frames (a reader "
     "attaches it to the next frame); slot = the mirror slot the message updated; source 0 = hook, 1 = detected; "
     "mirror_tick / local_tick = the recorder's tick counters of that slot / the other slot at arrival (the tick the "
     "slot's next frame carries); wall_ns = CLOCK_UPTIME_RAW after the handler; cash / income = that slot's "
     "CGameProfile after the handler (decrypted); process_mul = CGameScreen+0x112c after; ping = float(msg+0x64) / "
     "1000 s (the sender's ping); opp_game_time = msg+0x58 (the sender's CGameProfile+0x28 clock at send))"},
    {R_PLAYERS, "players", "<BBH",
     "slot n_players pad  (then n_players x [u16 len, bytes]; v7 addition, written right after each setup record of "
     "the slot: the SMatchMetadata player names, CGame+0xe8 packet copy +0xaf8 (SGameScreenPacket::operator= "
     "@0x100213cc7) +0x160 + 0x68 i, std::string (SPlayerMetadata name, JSON key name); set by "
     "CGameScreen::EnterSpectateGame @0x1004c139a (Battles TV), empty strings otherwise; v8: then the room, "
     "[u16 len, bytes] match_room_name (+0x68 std::string), u64 match_room_crc (+0x80), [u16 len, bytes] "
     "match_room_icon (+0x88 std::string), optional JSON keys of SMatchMetadata(json) @0x100179014: empty / 0 "
     "when absent)"},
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
std::atomic<bool> g_live_online{false};  // a live online (private) match is running: the input drain refuses
bool g_matchmaking_ignored = false;  // BTDB_TRACE_ALLOW_ONLINE=matchmaking in a build without BTDB_MATCHMAKING_MODE
#if BTDB_MATCHMAKING_MODE
bool g_allow_matchmaking = false;  // BTDB_TRACE_ALLOW_ONLINE=matchmaking (recorder_init)
bool g_online_file = false;        // BTDB_TRACE_ONLINE_FILE=1: the matchmaking match also gets a trace file
std::atomic<bool> g_live_matchmaking{false};  // the bot's own live online match is running: input is delivered
#endif
// BTDB_TRACE_FEATURES (recorder_init); unset = trace,ring,screen
bool g_feat_trace = true;
bool g_feat_ring = true;
bool g_feat_screen = true;
bool g_feat_input = false;
bool g_feat_replay = false;  // replay-dump: off unless listed
bool g_feat_harvest = false;  // btv-headless: off unless listed (needs replay)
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

// v6 net-tick hook: CGameScreen's INetworkEventDelegate vtable entry (thunk: this = delegate, CGameScreen - 0x2d8)
typedef void (*fn_nettick_t)(void*, int, const void*);
struct NetHook {
    uint64_t entry;     // unslid vtable entry address
    uint64_t fn;        // unslid original function (the non-virtual thunk)
    fn_nettick_t orig;  // slid original
    bool installed;
} g_net_hook = {VT_CGameScreen__HandleGameNetTick_thunk, FN_CGameScreen__HandleGameNetTick_thunk, nullptr, false};
pthread_t g_game_thread;        // the thread that runs FixedProcess (set on the first recorded tick)
bool g_have_game_thread = false;
uint64_t g_net_off_thread = 0;  // net ticks seen on another thread (not recorded; logged once)

inline uint64_t wall_now_ns() { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }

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

// ---------------------------------------------------------------------------------------------------------------
// shared-memory ring (docs/live/G3_PLAN_2026-10-21.md section 4.1; reader: bloonsim/live/ring.py). All little endian.
//   [0, 64)              control block RingCtrl (struct "<8sIIIIIIQQ" + 16 pad bytes)
//   [64, 65536)          the trace header JSON of the current match (header_len bytes; the JSON out_open writes)
//   65536 + k*slot_bytes slot k mod n_slots: RingSlot (struct "<QIIBBHIQ", 32 bytes) + payload
// Commit j of a match goes to slot j mod n_slots: seq = 2j+1, header + payload, seq = 2j+2, then write_seq = j+1
// (release stores). A reader accepts commit j only with seq == 2j+2 before and after its copy and a good crc32;
// write_seq - j > n_slots means the writer lapped it (overrun). begin_match writes the header, sets match_index,
// resets write_seq to 0 and sets the recording flag. The payload is the raw records of one commit_frame (g_frame).
constexpr char kRingMagic[9] = "BTDBRNG1";
constexpr uint32_t kRingVersion = 1;
constexpr uint32_t kRingCtrlSize = 64;
constexpr uint32_t kRingHeaderArea = 65472;
constexpr uint32_t kRingDataOff = 65536;
constexpr uint32_t kRingSlotHdr = 32;
constexpr uint32_t kRingDefaultSlots = 64;
constexpr uint32_t kRingDefaultSlotKB = 1024;
constexpr uint32_t kRingFlagRecording = 1u << 0;
constexpr uint32_t kRingFlagEnded = 1u << 1;
constexpr uint32_t kRingFlagDormant = 1u << 2;
constexpr uint8_t kRingKindFrame = 0;
constexpr uint8_t kRingKindOverflow = 1;  // len = the size that did not fit, no payload, crc32 0
constexpr uint8_t kRingNoSlot = 0xff;     // game_slot of a commit without a frame (begin_match's match + note)

struct RingCtrl {
    char magic[8];
    uint32_t version;
    uint32_t slot_bytes;
    uint32_t n_slots;
    uint32_t header_len;
    uint32_t match_index;
    uint32_t flags;          // bit 0 recording, bit 1 match ended, bit 2 dormant
    uint64_t write_seq;      // commits of this match; written last (release)
    uint64_t wall_ns_open;   // CLOCK_UPTIME_RAW when the ring was created
    uint8_t pad[16];
};
struct RingSlot {
    uint64_t seq;            // 2j+1 while commit j is written, 2j+2 when complete
    uint32_t len;            // payload bytes (overflow: the size that did not fit)
    uint32_t crc;            // zlib crc32 of the payload
    uint8_t game_slot;       // the frame's slot (kRingNoSlot: no frame in this commit)
    uint8_t kind;            // kRingKindFrame / kRingKindOverflow
    uint16_t pad;
    uint32_t tick;           // the recorder's slot tick of the frame
    uint64_t wall_ns;        // the frame's wall_ns (CLOCK_UPTIME_RAW)
};
static_assert(sizeof(RingCtrl) == kRingCtrlSize, "ring control block is 64 bytes");
static_assert(offsetof(RingCtrl, version) == 8 && offsetof(RingCtrl, slot_bytes) == 12 &&
                  offsetof(RingCtrl, n_slots) == 16 && offsetof(RingCtrl, header_len) == 20 &&
                  offsetof(RingCtrl, match_index) == 24 && offsetof(RingCtrl, flags) == 28 &&
                  offsetof(RingCtrl, write_seq) == 32 && offsetof(RingCtrl, wall_ns_open) == 40 &&
                  offsetof(RingCtrl, pad) == 48,
              "ring control block layout = struct <8sIIIIIIQQ + 16 pad");
static_assert(sizeof(RingSlot) == kRingSlotHdr, "ring slot header is 32 bytes");
static_assert(offsetof(RingSlot, len) == 8 && offsetof(RingSlot, crc) == 12 && offsetof(RingSlot, game_slot) == 16 &&
                  offsetof(RingSlot, kind) == 17 && offsetof(RingSlot, pad) == 18 && offsetof(RingSlot, tick) == 20 &&
                  offsetof(RingSlot, wall_ns) == 24,
              "ring slot header layout = struct <QIIBBHIQ");
static_assert(kRingCtrlSize + kRingHeaderArea == kRingDataOff, "header area ends where the slots start");

struct Ring {
    uint8_t* base = nullptr;
    size_t size = 0;
    uint32_t slot_bytes = 0;
    uint32_t n_slots = 0;
    uint64_t commits = 0;    // commits of the current match (= write_seq)
    bool recording = false;
    uint64_t overflows = 0;
    std::string name;        // without the leading '/'
} g_ring;

inline RingCtrl* ring_ctrl() { return reinterpret_cast<RingCtrl*>(g_ring.base); }
inline RingSlot* ring_slot(uint64_t k) {
    return reinterpret_cast<RingSlot*>(g_ring.base + kRingDataOff + static_cast<size_t>(k) * g_ring.slot_bytes);
}

uint32_t env_u32(const char* name, uint32_t dflt, uint32_t lo, uint32_t hi) {
    const char* v = getenv(name);
    if (!v || !*v) return dflt;
    long x = atol(v);
    return static_cast<uint32_t>(std::min<long>(hi, std::max<long>(lo, x)));
}

// recorder_init: create the segment (an earlier run's stale one is unlinked first). Never fatal: on any failure the
// recorder runs with the file channel only.
void ring_open() {
    const char* e = getenv("BTDB_TRACE_RING");
    std::string name = (e && *e) ? e : "btdb_live";
    if (name == "off") {
        logf("ring off (BTDB_TRACE_RING=off): file channel only");
        return;
    }
    if (name[0] == '/') name.erase(0, 1);
    if (name.empty() || name.size() > 30 || name.find('/') != std::string::npos) {  // macOS: PSHMNAMLEN 31
        logf("ring name '%s' invalid (1-30 characters, no '/'): ring off, file channel only", name.c_str());
        return;
    }
    uint32_t n_slots = env_u32("BTDB_TRACE_RING_SLOTS", kRingDefaultSlots, 2, 4096);
    uint32_t kb = env_u32("BTDB_TRACE_RING_SLOT_KB", kRingDefaultSlotKB, 64, 16384);
    std::string shm = "/" + name;
    shm_unlink(shm.c_str());
    int fd = shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        logf("ring shm_open(%s) failed (errno %d): ring off, file channel only", shm.c_str(), errno);
        return;
    }
    size_t size = kRingDataOff + static_cast<size_t>(n_slots) * kb * 1024u;
    if (ftruncate(fd, static_cast<off_t>(size)) != 0) {
        logf("ring ftruncate(%zu) failed (errno %d): ring off, file channel only", size, errno);
        close(fd);
        shm_unlink(shm.c_str());
        return;
    }
    void* p = mmap(nullptr, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        logf("ring mmap(%zu) failed (errno %d): ring off, file channel only", size, errno);
        shm_unlink(shm.c_str());
        return;
    }
    g_ring.base = static_cast<uint8_t*>(p);  // a fresh segment is zero-filled
    g_ring.size = size;
    g_ring.slot_bytes = kb * 1024u;
    g_ring.n_slots = n_slots;
    g_ring.name = name;
    RingCtrl* c = ring_ctrl();
    c->version = kRingVersion;
    c->slot_bytes = g_ring.slot_bytes;
    c->n_slots = n_slots;
    c->header_len = 0;
    c->match_index = 0;
    c->flags = 0;
    c->write_seq = 0;
    c->wall_ns_open = wall_now_ns();
    uint64_t magic;
    memcpy(&magic, kRingMagic, 8);
    __atomic_store_n(reinterpret_cast<uint64_t*>(c->magic), magic, __ATOMIC_RELEASE);  // last: readers wait for it
    logf("ring %s armed (%u x %u KiB)", name.c_str(), n_slots, kb);
}

// Order (the reader relies on it): the recording flag is cleared FIRST, then the header is rewritten, then
// match_index (= the header's match.index) and write_seq = 0 are set, then the flag; a reader therefore never sees a
// stale write_seq or header with the flag set.
void ring_begin_match(const std::string& header_json, uint32_t match_index) {
    if (!g_ring.base) return;
    RingCtrl* c = ring_ctrl();
    g_ring.recording = false;
    __atomic_store_n(&c->flags, 0u, __ATOMIC_RELEASE);
    for (uint32_t k = 0; k < g_ring.n_slots; ++k) __atomic_store_n(&ring_slot(k)->seq, 0ull, __ATOMIC_RELAXED);
    g_ring.commits = 0;
    g_ring.overflows = 0;
    bool fits = header_json.size() <= kRingHeaderArea;
    if (fits) memcpy(g_ring.base + kRingCtrlSize, header_json.data(), header_json.size());
    __atomic_store_n(&c->header_len, fits ? static_cast<uint32_t>(header_json.size()) : 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&c->match_index, match_index, __ATOMIC_RELEASE);
    __atomic_store_n(&c->write_seq, 0ull, __ATOMIC_RELEASE);
    if (!fits) {
        logf("ring: header of match %u is %zu bytes (> %u): this match is recorded to the file only", match_index,
             header_json.size(), kRingHeaderArea);
        return;
    }
    g_ring.recording = true;
    __atomic_store_n(&c->flags, kRingFlagRecording, __ATOMIC_RELEASE);
}

// game thread, from commit_frame: copy + crc only (no lock, no allocation, no wait)
void ring_commit(const std::string& payload, uint8_t game_slot, uint32_t tick, uint64_t wall_ns) {
    if (!g_ring.recording) return;
    uint64_t j = g_ring.commits;
    RingSlot* s = ring_slot(j % g_ring.n_slots);
    __atomic_store_n(&s->seq, 2 * j + 1, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    size_t n = payload.size();
    if (n > g_ring.slot_bytes - kRingSlotHdr) {
        s->len = static_cast<uint32_t>(n);
        s->crc = 0;
        s->kind = kRingKindOverflow;
        ++g_ring.overflows;
    } else {
        memcpy(reinterpret_cast<uint8_t*>(s) + kRingSlotHdr, payload.data(), n);
        s->len = static_cast<uint32_t>(n);
        s->crc = static_cast<uint32_t>(crc32(0L, reinterpret_cast<const Bytef*>(payload.data()), static_cast<uInt>(n)));
        s->kind = kRingKindFrame;
    }
    s->game_slot = game_slot;
    s->pad = 0;
    s->tick = tick;
    s->wall_ns = wall_ns;
    __atomic_store_n(&s->seq, 2 * j + 2, __ATOMIC_RELEASE);
    g_ring.commits = j + 1;
    __atomic_store_n(&ring_ctrl()->write_seq, j + 1, __ATOMIC_RELEASE);
}

// end_match: kRingFlagEnded; go_dormant: kRingFlagEnded | kRingFlagDormant (the recording flag is cleared)
void ring_end_match(uint32_t flags) {
    if (!g_ring.base) return;
    g_ring.recording = false;
    __atomic_store_n(&ring_ctrl()->flags, flags, __ATOMIC_RELEASE);
}

// process exit: the name is removed (readers keep their mapping); the mapping itself is never unmapped, so a game
// thread still committing during exit cannot touch unmapped memory
void ring_close() {
    if (!g_ring.base) return;
    ring_end_match(kRingFlagEnded);
    shm_unlink(("/" + g_ring.name).c_str());
}

// ---------------------------------------------------------------------------------------------------------------
// screen-state segment (btv-memscreen; reader + Python writer mirror: bloonsim/btv/memscreen.py). All little endian,
// one 4096-byte segment, layout = ScrSeg below:
//   [0, 16)    magic "BTDBSCR1", version 1, size 4096
//   16  seq    u64: 2k+1 while snapshot k is written, 2k+2 when complete (release stores; a reader accepts a copy only
//              when seq is even and unchanged before and after it)
//   24  frames u64 / 32 frame_wall_ns u64: heartbeat, written after every DrawView (outside the seqlock)
//   [40, 3328) the snapshot: change_wall_ns, changes, flags, n_children (the manager's list size), n_entries,
//              top_index, top_ptr, top_name[64], top_class[64], 48 reserved bytes, entries[24] x 128 bytes
//              (depth, flags, n_children, name[56], class[64]; pre-order walk of the manager's child tree, depth 0 =
//              the manager's own children in list order, so the last depth-0 entry is the top screen)
// The snapshot is rebuilt after every frame on the game thread and published only when its content (flags onward)
// differs from the last published one. Names / classes are NUL-terminated, truncated to fit (entry flag bits).
constexpr char kScrMagic[9] = "BTDBSCR1";
constexpr uint32_t kScrVersion = 1;
constexpr uint32_t kScrSize = 4096;
constexpr uint32_t kScrMaxEntries = 24;
constexpr int kScrMaxDepth = 6;
constexpr uint32_t kScrFlagActive = 1u << 0;     // the DrawView hook is armed
constexpr uint32_t kScrFlagDormant = 1u << 1;    // go_dormant ran: hook restored, nothing more is written
constexpr uint32_t kScrFlagNoManager = 1u << 2;  // CApp+0x38 still null (before CApp::LoadContent)
constexpr uint32_t kScrFlagTruncated = 1u << 3;  // the tree had more than kScrMaxEntries screens
constexpr uint8_t kScrEntNameCut = 1u << 0;
constexpr uint8_t kScrEntClassCut = 1u << 1;
constexpr uint8_t kScrEntDepthCut = 1u << 2;     // children exist below kScrMaxDepth and are not listed
constexpr uint32_t kScrNoTop = 0xffffffffu;

struct ScrEntry {
    uint8_t depth;
    uint8_t flags;
    uint16_t n_children;
    uint32_t reserved;
    char name[56];   // CBaseScreen+0x118
    char cls[64];    // typeinfo name (Itanium mangled, e.g. 15CMainMenuScreen, N7Replays19CReplaySelectScreenE)
};
struct ScrSeg {
    char magic[8];
    uint32_t version;
    uint32_t size;
    uint64_t seq;
    uint64_t frames;
    uint64_t frame_wall_ns;
    uint64_t change_wall_ns;
    uint32_t changes;
    uint32_t flags;
    uint32_t n_children;
    uint32_t n_entries;
    uint32_t top_index;
    uint32_t pad0;
    uint64_t top_ptr;
    char top_name[64];
    char top_class[64];
    uint8_t reserved[48];
    ScrEntry entries[kScrMaxEntries];
};
static_assert(sizeof(ScrEntry) == 128, "screen entry is 128 bytes");
static_assert(offsetof(ScrSeg, seq) == 16 && offsetof(ScrSeg, frames) == 24 && offsetof(ScrSeg, frame_wall_ns) == 32 &&
                  offsetof(ScrSeg, change_wall_ns) == 40 && offsetof(ScrSeg, changes) == 48 &&
                  offsetof(ScrSeg, flags) == 52 && offsetof(ScrSeg, n_children) == 56 &&
                  offsetof(ScrSeg, n_entries) == 60 && offsetof(ScrSeg, top_index) == 64 &&
                  offsetof(ScrSeg, top_ptr) == 72 && offsetof(ScrSeg, top_name) == 80 &&
                  offsetof(ScrSeg, top_class) == 144 && offsetof(ScrSeg, entries) == 256,
              "screen segment layout = bloonsim/btv/memscreen.py");
static_assert(sizeof(ScrSeg) == 3328 && sizeof(ScrSeg) <= kScrSize, "screen snapshot fits the 4 KiB segment");
constexpr size_t kScrContentOff = offsetof(ScrSeg, flags);  // compared / published from here to the end
constexpr size_t kScrContentLen = sizeof(ScrSeg) - kScrContentOff;

struct Screen {
    ScrSeg* seg = nullptr;   // the mapped segment
    ScrSeg last{};           // the last published snapshot (content compared from flags onward)
    bool published = false;
    uint64_t snapshots = 0;
    std::string name;        // without the leading '/'
} g_scr;

// recorder_init: create the segment (a stale one is unlinked first). Never fatal: on failure there is no segment
// and no DrawView hook.
bool screen_open() {
    const char* e = getenv("BTDB_TRACE_SCREEN");
    std::string name = (e && *e) ? e : "btdb_screen";
    if (name == "off") {
        logf("screen segment off (BTDB_TRACE_SCREEN=off): no DrawView hook");
        return false;
    }
    if (name[0] == '/') name.erase(0, 1);
    if (name.empty() || name.size() > 30 || name.find('/') != std::string::npos) {  // macOS: PSHMNAMLEN 31
        logf("screen segment name '%s' invalid (1-30 characters, no '/'): screen segment off", name.c_str());
        return false;
    }
    std::string shm = "/" + name;
    shm_unlink(shm.c_str());
    int fd = shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        logf("screen shm_open(%s) failed (errno %d): screen segment off", shm.c_str(), errno);
        return false;
    }
    if (ftruncate(fd, static_cast<off_t>(kScrSize)) != 0) {
        logf("screen ftruncate failed (errno %d): screen segment off", errno);
        close(fd);
        shm_unlink(shm.c_str());
        return false;
    }
    void* p = mmap(nullptr, kScrSize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        logf("screen mmap failed (errno %d): screen segment off", errno);
        shm_unlink(shm.c_str());
        return false;
    }
    g_scr.seg = static_cast<ScrSeg*>(p);  // zero-filled
    g_scr.name = name;
    g_scr.seg->version = kScrVersion;
    g_scr.seg->size = kScrSize;
    g_scr.seg->top_index = kScrNoTop;
    uint64_t magic;
    memcpy(&magic, kScrMagic, 8);
    __atomic_store_n(reinterpret_cast<uint64_t*>(g_scr.seg->magic), magic, __ATOMIC_RELEASE);  // last
    return true;
}

// game thread: publish `s` (content from flags onward) under the seqlock when it differs from the last one
void screen_publish(const ScrSeg& s, uint64_t wall_ns) {
    if (!g_scr.seg) return;
    if (g_scr.published &&
        memcmp(reinterpret_cast<const uint8_t*>(&s) + kScrContentOff,
               reinterpret_cast<const uint8_t*>(&g_scr.last) + kScrContentOff, kScrContentLen) == 0)
        return;
    ScrSeg* d = g_scr.seg;
    uint64_t k = g_scr.snapshots;
    __atomic_store_n(&d->seq, 2 * k + 1, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    d->change_wall_ns = wall_ns;
    d->changes = static_cast<uint32_t>(k + 1);
    memcpy(reinterpret_cast<uint8_t*>(d) + kScrContentOff, reinterpret_cast<const uint8_t*>(&s) + kScrContentOff,
           kScrContentLen);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&d->seq, 2 * k + 2, __ATOMIC_RELEASE);
    g_scr.snapshots = k + 1;
    memcpy(&g_scr.last, &s, sizeof(ScrSeg));
    g_scr.published = true;
}

// NUL-terminated copy into a fixed field; true when cut
bool scr_copy(char* dst, size_t cap, const char* src, size_t n) {
    bool cut = n > cap - 1;
    if (cut) n = cap - 1;
    memcpy(dst, src, n);
    dst[n] = 0;
    return cut;
}

// one screen: name (CBaseScreen+0x118, screen.ctor_name / sm.top_name), class (typeinfo through vptr[-1], as
// ensure_class), child count (+0xf0, sm.top_count)
void scr_fill(uintptr_t screen, char* name, size_t name_cap, char* cls, size_t cls_cap, uint8_t* flags,
              uint16_t* n_children) {
    std::string nm = read_string(screen + SCREEN_NAME);
    if (scr_copy(name, name_cap, nm.data(), nm.size()) && flags) *flags |= kScrEntNameCut;
    uintptr_t vptr = rd<uintptr_t>(screen, 0);
    uintptr_t ti = vptr ? rd<uintptr_t>(vptr - 8, 0) : 0;
    uintptr_t np = ti ? (rd<uintptr_t>(ti, 8) & ~(1ULL << 63)) : 0;
    if (np) {
        const char* c = reinterpret_cast<const char*>(np);
        if (scr_copy(cls, cls_cap, c, strnlen(c, 256)) && flags) *flags |= kScrEntClassCut;
    }
    if (n_children) {
        uint64_t n = rd<uint64_t>(screen, SCREEN_N_CHILDREN);
        *n_children = static_cast<uint16_t>(std::min<uint64_t>(n, 0xffff));
    }
}

// pre-order walk of `parent`'s child list (end node +0xe0, first = +0xe8 .next, node +0x8 next / +0x10 value; the
// order GetScreenListDisplayString prints: screen.list_*)
void scr_walk(ScrSeg& s, uintptr_t parent, int depth) {
    uintptr_t end = parent + SCREEN_CHILDREN;
    uintptr_t node = rd<uintptr_t>(parent, SCREEN_CHILDREN_NEXT);
    for (int guard = 0; node && node != end && guard < 64; ++guard) {
        uintptr_t child = rd<uintptr_t>(node, LNODE_VALUE);
        if (child) {
            if (s.n_entries >= kScrMaxEntries) {
                s.flags |= kScrFlagTruncated;
                return;
            }
            uint32_t i = s.n_entries++;
            ScrEntry& e = s.entries[i];
            e.depth = static_cast<uint8_t>(depth);
            scr_fill(child, e.name, sizeof e.name, e.cls, sizeof e.cls, &e.flags, &e.n_children);
            if (depth == 0 && static_cast<uint64_t>(child) == s.top_ptr) s.top_index = i;
            if (depth + 1 < kScrMaxDepth)
                scr_walk(s, child, depth + 1);
            else if (e.n_children)
                e.flags |= kScrEntDepthCut;
        }
        node = rd<uintptr_t>(node, LNODE_NEXT);
    }
}

void ui_on_frame(uintptr_t mgr, uint64_t now);  // ui-tree-dylib (below)

// after every DrawView (game thread): heartbeat, then the snapshot of CApp+0x38's tree
void on_screen(uintptr_t app) {
    ScrSeg* d = g_scr.seg;
    if (!d || g_dormant) return;
    uint64_t now = wall_now_ns();
    __atomic_store_n(&d->frame_wall_ns, now, __ATOMIC_RELEASE);
    __atomic_store_n(&d->frames, d->frames + 1, __ATOMIC_RELEASE);
    ScrSeg s;
    memset(&s, 0, sizeof s);
    s.flags = kScrFlagActive;
    s.top_index = kScrNoTop;
    uintptr_t mgr = rp(app, APP_SCREEN_MANAGER);  // app.screen_manager_read / _store
    if (!mgr) {
        s.flags |= kScrFlagNoManager;
    } else {
        uint64_t n = rd<uint64_t>(mgr, SCREEN_N_CHILDREN);  // sm.top_count
        s.n_children = static_cast<uint32_t>(std::min<uint64_t>(n, 0xffffffffu));
        if (n) {  // GetTopScreenName: end node .prev -> last child node -> +0x10 (sm.top_last / sm.top_value)
            uintptr_t last = rd<uintptr_t>(mgr, SCREEN_CHILDREN);
            uintptr_t top = last ? rd<uintptr_t>(last, LNODE_VALUE) : 0;
            if (top) {
                s.top_ptr = static_cast<uint64_t>(top);
                scr_fill(top, s.top_name, sizeof s.top_name, s.top_class, sizeof s.top_class, nullptr, nullptr);
            }
        }
        scr_walk(s, mgr, 0);
    }
    screen_publish(s, now);
    ui_on_frame(mgr, now);  // the widget tree of the same screens (/btdb_ui)
}

// go_dormant / process exit: the flags say so (published even when nothing else changed)
void screen_mark(uint32_t set, uint32_t clear) {
    if (!g_scr.seg) return;
    ScrSeg s;
    memcpy(&s, g_scr.published ? &g_scr.last : g_scr.seg, sizeof s);
    s.flags = (s.flags & ~clear) | set;
    screen_publish(s, wall_now_ns());
}

void screen_close() {
    if (!g_scr.seg) return;
    screen_mark(0, kScrFlagActive);
    shm_unlink(("/" + g_scr.name).c_str());  // the mapping stays (a late DrawView cannot touch unmapped memory)
}

// ---------------------------------------------------------------------------------------------------------------
// input segment (btv-inproc; producer = bloonsim/btv/inproc.py, which also holds a Python mirror of this drain for
// its tests). All little endian, one 4096-byte segment, layout = InpSeg below:
//   [0, 16)  magic "BTDBINP1", version 1, size 4096
//   16 cmd_seq u64     the last command the producer published (it writes the slot, then this, release order)
//   24 done_seq u64    the last command the drain finished (its result is in the slot; written last)
//   32 flags u32       Active 1 (the drain timer is on the main run loop), Dormant 2 (every command is refused),
//                      MainThreadKnown 4 (the first tick ran on the AppKit main thread, pthread_main_np)
//   36 last_error u32 / 40 last_err_seq u64: the last refused command's result and seq
//   48 heartbeat_wall_ns u64: CLOCK_UPTIME_RAW of the drain's last tick (every 10 ms while the main run loop runs)
//   56 pid u32 (the game's pid: a reader checks the segment is this launch's), 60 n_slots u32 (60), [64, 128) reserved
//   [128, 3968) 60 commands x 64 bytes: seq u64, kind u32, button u32 (0 left, 1 right), x f32, y f32 (window points
//              of the CAPTURE frame: top-left origin, the CGWindow bounds including the title bar = the click map's
//              window points), keycode u32, hold_ms u32, chars[16] (UTF-8, key events), issued_wall_ns u64
//              (CLOCK_UPTIME_RAW), result u32 (0xffffffff while pending), crc u32 (zlib crc32 of bytes [0, 56): a
//              command whose crc does not match is not read yet; the producer runs natively on arm64, whose stores
//              may become visible out of order to this Rosetta-translated reader)
// Command n lives in slot (n - 1) % 60; the producer never runs more than 60 ahead of done_seq.
constexpr char kInpMagic[9] = "BTDBINP1";
constexpr uint32_t kInpVersion = 1;
constexpr uint32_t kInpSize = 4096;
constexpr uint32_t kInpSlots = 60;
constexpr uint32_t kInpMaxPerTick = 20;           // rate cap: commands finished per drain tick
constexpr double kInpTickS = 0.01;                // drain interval
constexpr uint64_t kInpStaleNs = 2000000000ull;   // a command issued more than 2 s ago is refused
constexpr uint32_t kInpMaxHoldMs = 100;
constexpr uint32_t kInpTornTicks = 20;            // a slot whose crc never matches is refused after 20 ticks
constexpr uint32_t kInpFlagActive = 1u << 0;
constexpr uint32_t kInpFlagDormant = 1u << 1;
constexpr uint32_t kInpFlagMainThread = 1u << 2;
constexpr uint32_t kInpPending = 0xffffffffu;
enum : uint32_t {  // command kinds (0 = an empty slot)
    kInpMove = 1,       // mouseMoved:
    kInpDown = 2,       // mouseDown: (the button stays down until UP)
    kInpUp = 3,         // mouseUp:
    kInpClick = 4,      // mouseMoved: + mouseDown:, then mouseUp: hold_ms later (a later tick: the frame runs between)
    kInpDragMove = 5,   // mouseDragged: (while the button is down)
    kInpKeyDown = 6,    // keyDown:
    kInpKeyUp = 7,      // keyUp:
    kInpKey = 8,        // keyDown:, then keyUp: hold_ms later (a later tick)
    kInpKindMax = 8,
};
enum : uint32_t {  // results
    kInpOk = 0,
    kInpStale = 1,      // older than 2 s (or from the future: another clock)
    kInpDormant = 2,    // go_dormant ran, or a live online match is running: nothing is delivered
    kInpNoWindow = 3,   // no AppDelegate / NSGLView / window / app object yet, or the handler raised
    kInpBadKind = 4,
    kInpCorrupt = 5,    // the slot never carried a matching seq + crc
};
static_assert(kInpPending > kInpCorrupt, "the producer's pending marker is no result");

struct InpCmd {
    uint64_t seq;
    uint32_t kind;
    uint32_t button;
    float x;
    float y;
    uint32_t keycode;
    uint32_t hold_ms;
    char chars[16];
    uint64_t issued_wall_ns;
    uint32_t result;
    uint32_t crc;
};
struct InpSeg {
    char magic[8];
    uint32_t version;
    uint32_t size;
    uint64_t cmd_seq;
    uint64_t done_seq;
    uint32_t flags;
    uint32_t last_error;
    uint64_t last_err_seq;
    uint64_t heartbeat_wall_ns;
    uint32_t pid;
    uint32_t n_slots;
    uint8_t reserved[64];
    InpCmd cmds[kInpSlots];
};
static_assert(sizeof(InpCmd) == 64, "input command is 64 bytes");
static_assert(offsetof(InpCmd, seq) == 0 && offsetof(InpCmd, kind) == 8 && offsetof(InpCmd, button) == 12 &&
                  offsetof(InpCmd, x) == 16 && offsetof(InpCmd, y) == 20 && offsetof(InpCmd, keycode) == 24 &&
                  offsetof(InpCmd, hold_ms) == 28 && offsetof(InpCmd, chars) == 32 &&
                  offsetof(InpCmd, issued_wall_ns) == 48 && offsetof(InpCmd, result) == 56 &&
                  offsetof(InpCmd, crc) == 60,
              "input command layout = bloonsim/btv/inproc.py");
static_assert(offsetof(InpSeg, version) == 8 && offsetof(InpSeg, size) == 12 && offsetof(InpSeg, cmd_seq) == 16 &&
                  offsetof(InpSeg, done_seq) == 24 && offsetof(InpSeg, flags) == 32 &&
                  offsetof(InpSeg, last_error) == 36 && offsetof(InpSeg, last_err_seq) == 40 &&
                  offsetof(InpSeg, heartbeat_wall_ns) == 48 && offsetof(InpSeg, pid) == 56 &&
                  offsetof(InpSeg, n_slots) == 60 && offsetof(InpSeg, cmds) == 128,
              "input segment layout = bloonsim/btv/inproc.py");
static_assert(sizeof(InpSeg) == 3968 && sizeof(InpSeg) <= kInpSize, "input ring fits the 4 KiB segment");
constexpr size_t kInpCrcLen = offsetof(InpCmd, result);  // crc32 over [seq, result)

struct NSPointX {  // NSPoint / CGPoint (two doubles: returned in xmm0:xmm1 on x86_64, plain objc_msgSend)
    double x, y;
};
struct NSRectX {   // NSRect (32 bytes: returned in memory on x86_64, objc_msgSend_stret)
    double x, y, w, h;
};

struct InputTarget {
    id view = nullptr;    // the NSGLView (AppDelegate.glView)
    id window = nullptr;  // [view window]
    long number = 0;      // [window windowNumber]
    NSRectX frame{};      // [window frame] (screen coordinates, bottom-left origin)
};

struct Input {
    InpSeg* seg = nullptr;
    std::string name;
    CFRunLoopTimerRef timer = nullptr;
    bool first_tick = true;
    bool on_main = false;
    bool dormant_logged = false;
    uint32_t torn_ticks = 0;
    // the second half of a CLICK / KEY (delivered by a later tick, so the game draws a frame between them)
    bool pending = false;
    uint64_t pending_seq = 0;
    uint64_t pending_due_ns = 0;
    uint32_t pending_kind = 0;
    uint32_t pending_button = 0;
    NSPointX pending_loc{};
    InpCmd pending_cmd{};
    bool left_down = false;   // DOWN without UP yet: DRAG_MOVE is mouseDragged:
    long window_logged = -1;  // windowNumber of the last input_window line
    long event_number = 0;
    uint64_t delivered = 0;
    uint64_t refused = 0;
} g_inp;

inline SEL sel(const char* s) { return sel_registerName(s); }
inline id msg_id(id o, const char* s) { return o ? reinterpret_cast<id (*)(id, SEL)>(objc_msgSend)(o, sel(s)) : nullptr; }
inline bool responds(id o, SEL s) {
    return o && reinterpret_cast<signed char (*)(id, SEL, SEL)>(objc_msgSend)(o, sel("respondsToSelector:"), s) != 0;
}
inline const char* class_of(id o) { return o ? class_getName(object_getClass(o)) : ""; }

// an ivar read through the runtime (no offset is assumed: class_getInstanceVariable resolves it at run time)
id ivar_id(id o, const char* name) {
    if (!o) return nullptr;
    Ivar iv = class_getInstanceVariable(object_getClass(o), name);
    if (!iv) return nullptr;
    id v;
    memcpy(&v, reinterpret_cast<const uint8_t*>(o) + ivar_getOffset(iv), sizeof v);
    return v;
}

void input_mark(uint32_t set, uint32_t clear) {
    if (!g_inp.seg) return;
    uint32_t f = __atomic_load_n(&g_inp.seg->flags, __ATOMIC_ACQUIRE);
    __atomic_store_n(&g_inp.seg->flags, (f & ~clear) | set, __ATOMIC_RELEASE);
}

// main thread: NSApp -> AppDelegate -> glView (NSGLView) -> window; false when any of it is missing, or when the
// view's app object / its CInput (the handlers dereference both without a check) is not there yet
bool input_target(InputTarget* t) {
    static id* p_nsapp = reinterpret_cast<id*>(dlsym(RTLD_DEFAULT, "NSApp"));  // AppKit's global; never created here
    id app = p_nsapp ? *p_nsapp : nullptr;
    id del = msg_id(app, "delegate");
    if (!del || strcmp(class_of(del), "AppDelegate") != 0) return false;
    id view = responds(del, sel("glView")) ? msg_id(del, "glView") : ivar_id(del, "m_glView");
    if (!view || strcmp(class_of(view), "NSGLView") != 0) return false;
    id cls_app = ivar_id(view, "m_pAppClass");  // CApp* (not an object; read as a pointer)
    uintptr_t capp = reinterpret_cast<uintptr_t>(cls_app);
    // m_pAppClass+0x18: the CInput object whose virtual functions the handlers call (-[NSGLView mouseDown:]
    // @0x1008b904d..0x1008b9088: m_pAppClass -> +0x18 -> vtable +0x10; mouseUp: +0x20, mouseDragged: / mouseMoved:
    // +0x18, keyDown: +0x30 / +0x40); mouseDown: does not check either pointer, so the drain does
    if (!capp || !rp(capp, 0x18)) return false;
    id win = msg_id(view, "window");
    if (!win) return false;
    t->view = view;
    t->window = win;
    t->number = reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(win, sel("windowNumber"));
    reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&t->frame, win, sel("frame"));
    if (t->number != g_inp.window_logged) {
        NSRectX c{};
        reinterpret_cast<void (*)(NSRectX*, id, SEL, NSRectX)>(objc_msgSend_stret)(
            &c, win, sel("contentRectForFrameRect:"), t->frame);
        logf("input window %ld: frame (%.1f, %.1f, %.1f, %.1f) content (%.1f, %.1f, %.1f, %.1f) view %s", t->number,
             t->frame.x, t->frame.y, t->frame.w, t->frame.h, c.x, c.y, c.w, c.h, class_of(view));
        g_inp.window_logged = t->number;
    }
    return true;
}

// capture-frame window point (top-left origin, title bar included) -> the window's base coordinates (bottom-left
// origin of the window frame, which is what -[NSEvent locationInWindow] carries; the view's own convertPoint:
// fromView: override then applies the game's flip / offset / scale)
inline NSPointX input_loc(const InputTarget& t, float x, float y) {
    return NSPointX{static_cast<double>(x), t.frame.h - static_cast<double>(y)};
}

double input_uptime() {
    id pi = msg_id(reinterpret_cast<id>(objc_getClass("NSProcessInfo")), "processInfo");
    return pi ? reinterpret_cast<double (*)(id, SEL)>(objc_msgSend)(pi, sel("systemUptime")) : 0.0;
}

// NSEventType: LeftMouseDown 1, LeftMouseUp 2, RightMouseDown 3, RightMouseUp 4, MouseMoved 5, LeftMouseDragged 6,
// RightMouseDragged 7, KeyDown 10, KeyUp 11
void input_mouse(const InputTarget& t, unsigned long type, NSPointX loc, const char* handler) {
    long clicks = (type >= 1 && type <= 4) ? 1 : 0;
    float pressure = (type == 1 || type == 3 || type == 6 || type == 7) ? 1.0f : 0.0f;
    using fn_t = id (*)(id, SEL, unsigned long, NSPointX, unsigned long, double, long, id, long, long, float);
    id ev = reinterpret_cast<fn_t>(objc_msgSend)(
        reinterpret_cast<id>(objc_getClass("NSEvent")),
        sel("mouseEventWithType:location:modifierFlags:timestamp:windowNumber:context:eventNumber:clickCount:pressure:"),
        type, loc, 0ul, input_uptime(), t.number, nullptr, ++g_inp.event_number, clicks, pressure);
    SEL h = sel(handler);
    if (ev && responds(t.view, h)) reinterpret_cast<void (*)(id, SEL, id)>(objc_msgSend)(t.view, h, ev);
}

void input_keyev(const InputTarget& t, bool down, const InpCmd& c) {
    char chars[17];
    memcpy(chars, c.chars, 16);
    chars[16] = 0;
    CFStringRef s = CFStringCreateWithCString(kCFAllocatorDefault, chars, kCFStringEncodingUTF8);
    if (!s) s = CFStringCreateWithCString(kCFAllocatorDefault, "", kCFStringEncodingUTF8);
    using fn_t = id (*)(id, SEL, unsigned long, NSPointX, unsigned long, double, long, id, id, id, signed char,
                        unsigned short);
    id str = reinterpret_cast<id>(const_cast<void*>(static_cast<const void*>(s)));  // toll-free bridged NSString
    id ev = reinterpret_cast<fn_t>(objc_msgSend)(
        reinterpret_cast<id>(objc_getClass("NSEvent")),
        sel("keyEventWithType:location:modifierFlags:timestamp:windowNumber:context:characters:"
            "charactersIgnoringModifiers:isARepeat:keyCode:"),
        down ? 10ul : 11ul, NSPointX{0, 0}, 0ul, input_uptime(), t.number, nullptr, str, str,
        static_cast<signed char>(0), static_cast<unsigned short>(c.keycode));
    SEL h = sel(down ? "keyDown:" : "keyUp:");
    if (ev && responds(t.view, h)) reinterpret_cast<void (*)(id, SEL, id)>(objc_msgSend)(t.view, h, ev);
    CFRelease(s);
}

const char* input_kind_name(uint32_t k) {
    static const char* names[] = {"none", "move", "down", "up", "click", "drag_move", "key_down", "key_up", "key"};
    return k <= kInpKindMax ? names[k] : "bad";
}

const char* input_result_name(uint32_t r) {
    static const char* names[] = {"ok", "stale", "dormant", "no window", "bad kind", "corrupt"};
    return r <= kInpCorrupt ? names[r] : "?";
}

// finish command `seq` with `res` (the slot's result first, then done_seq: a reader that sees done_seq sees it)
void input_complete(InpCmd* slot, uint64_t seq, uint32_t res) {
    InpSeg* s = g_inp.seg;
    __atomic_store_n(&slot->result, res, __ATOMIC_RELEASE);
    if (res != kInpOk) {
        ++g_inp.refused;
        __atomic_store_n(&s->last_error, res, __ATOMIC_RELEASE);
        __atomic_store_n(&s->last_err_seq, seq, __ATOMIC_RELEASE);
        logf("input %llu refused: %s", (unsigned long long)seq, input_result_name(res));
    } else {
        ++g_inp.delivered;
    }
    __atomic_store_n(&s->done_seq, seq, __ATOMIC_RELEASE);
}

bool input_refusing() {
#if BTDB_MATCHMAKING_MODE
    // live-armed: the bot's own live online match (begin_match, BTDB_TRACE_ALLOW_ONLINE=matchmaking) takes input
    if (!g_dormant && g_live_matchmaking) return false;
#endif
    return g_dormant || g_live_online;
}

// one command (main thread). CLICK / KEY leave their second half pending (g_inp.pending) and return kInpOk.
uint32_t input_deliver(const InpCmd& c, uint64_t now) {
    if (c.kind == 0 || c.kind > kInpKindMax) return kInpBadKind;
    if (input_refusing()) return kInpDormant;
    int64_t age = static_cast<int64_t>(now) - static_cast<int64_t>(c.issued_wall_ns);
    if (age < -50000000ll || age > static_cast<int64_t>(kInpStaleNs)) return kInpStale;
    InputTarget t;
    if (!input_target(&t)) return kInpNoWindow;
    NSPointX loc = input_loc(t, c.x, c.y);
    bool right = c.button == 1;
    uint32_t hold = std::min(c.hold_ms, kInpMaxHoldMs);
    try {
        switch (c.kind) {
            case kInpMove:
                input_mouse(t, 5, loc, "mouseMoved:");
                break;
            case kInpDown:
                input_mouse(t, right ? 3 : 1, loc, right ? "rightMouseDown:" : "mouseDown:");
                if (!right) g_inp.left_down = true;
                break;
            case kInpUp:
                input_mouse(t, right ? 4 : 2, loc, right ? "rightMouseUp:" : "mouseUp:");
                if (!right) g_inp.left_down = false;
                break;
            case kInpDragMove:
                input_mouse(t, right ? 7 : 6, loc, right ? "rightMouseDragged:" : "mouseDragged:");
                break;
            case kInpClick:
                input_mouse(t, 5, loc, "mouseMoved:");
                input_mouse(t, right ? 3 : 1, loc, right ? "rightMouseDown:" : "mouseDown:");
                break;
            case kInpKeyDown:
            case kInpKey:
                input_keyev(t, true, c);
                break;
            case kInpKeyUp:
                input_keyev(t, false, c);
                break;
        }
    } catch (...) {  // an Objective-C exception from a handler (64-bit ObjC exceptions unwind as C++ ones)
        logf("input %llu: the %s handler raised", (unsigned long long)c.seq, input_kind_name(c.kind));
        return kInpNoWindow;
    }
    logf("input %llu %s: window point (%.1f, %.1f) base (%.1f, %.1f) key %u", (unsigned long long)c.seq,
         input_kind_name(c.kind), c.x, c.y, loc.x, loc.y, c.keycode);
    if (c.kind == kInpClick || c.kind == kInpKey) {
        g_inp.pending = true;
        g_inp.pending_seq = c.seq;
        g_inp.pending_due_ns = now + static_cast<uint64_t>(hold) * 1000000ull;
        g_inp.pending_kind = c.kind;
        g_inp.pending_button = c.button;
        g_inp.pending_loc = loc;
        g_inp.pending_cmd = c;
    }
    return kInpOk;
}

// the second half of a pending CLICK / KEY
uint32_t input_finish_pending() {
    g_inp.pending = false;
    if (input_refusing()) return kInpDormant;  // never a release once a live match runs
    InputTarget t;
    if (!input_target(&t)) return kInpNoWindow;
    bool right = g_inp.pending_button == 1;
    try {
        if (g_inp.pending_kind == kInpClick)
            input_mouse(t, right ? 4 : 2, g_inp.pending_loc, right ? "rightMouseUp:" : "mouseUp:");
        else
            input_keyev(t, false, g_inp.pending_cmd);
    } catch (...) {
        logf("input %llu: the %s handler raised", (unsigned long long)g_inp.pending_seq,
             input_kind_name(g_inp.pending_kind));
        return kInpNoWindow;
    }
    return kInpOk;
}

// CFRunLoopTimer callback on the main run loop (common modes): heartbeat, then at most kInpMaxPerTick commands
void input_tick(CFRunLoopTimerRef, void*) {
    InpSeg* s = g_inp.seg;
    if (!s) return;
    uint64_t now = wall_now_ns();
    __atomic_store_n(&s->heartbeat_wall_ns, now, __ATOMIC_RELEASE);
    if (g_inp.first_tick) {
        g_inp.first_tick = false;
        g_inp.on_main = pthread_main_np() == 1;
        if (g_inp.on_main) input_mark(kInpFlagMainThread, 0);
        logf("input drain running: main_thread=%d", g_inp.on_main ? 1 : 0);
    }
    if (input_refusing() && !g_inp.dormant_logged) {
        g_inp.dormant_logged = true;
        input_mark(kInpFlagDormant, 0);
        logf("input off: %s, every further command is refused",
             g_dormant ? "the recorder is dormant" : "a live online match is running");
    }
    void* pool = objc_autoreleasePoolPush();
    for (uint32_t n = 0; n < kInpMaxPerTick;) {
        if (g_inp.pending) {
            if (now < g_inp.pending_due_ns && !input_refusing()) break;
            uint64_t seq = g_inp.pending_seq;
            uint32_t res = g_inp.on_main ? input_finish_pending() : kInpNoWindow;
            input_complete(&s->cmds[(seq - 1) % kInpSlots], seq, res);
            ++n;
            continue;
        }
        uint64_t done = __atomic_load_n(&s->done_seq, __ATOMIC_ACQUIRE);
        uint64_t want = __atomic_load_n(&s->cmd_seq, __ATOMIC_ACQUIRE);
        if (want <= done) break;
        uint64_t seq = done + 1;
        InpCmd* slot = &s->cmds[(seq - 1) % kInpSlots];
        InpCmd c;
        uint64_t sseq = __atomic_load_n(&slot->seq, __ATOMIC_ACQUIRE);
        memcpy(&c, slot, sizeof c);
        uint32_t crc = static_cast<uint32_t>(crc32(0L, reinterpret_cast<const Bytef*>(&c), kInpCrcLen));
        if (sseq != seq || c.seq != seq || crc != c.crc) {  // not (completely) visible yet
            if (++g_inp.torn_ticks < kInpTornTicks) break;
            g_inp.torn_ticks = 0;
            input_complete(slot, seq, kInpCorrupt);
            ++n;
            continue;
        }
        g_inp.torn_ticks = 0;
        // the drain must run on the AppKit main thread (it does by construction: CFRunLoopGetMain); if it ever did
        // not, nothing is delivered
        uint32_t res = g_inp.on_main ? input_deliver(c, now) : kInpNoWindow;
        if (res == kInpDormant) input_mark(kInpFlagDormant, 0);
        if (g_inp.pending) break;  // finished by a later tick, hold_ms from now
        input_complete(slot, seq, res);
        ++n;
    }
    objc_autoreleasePoolPop(pool);
}

// recorder_init (feature `input`): create the segment (a stale one is unlinked first) and the drain timer. Never
// fatal: on failure there is no segment and nothing is ever delivered.
void input_open() {
    const char* e = getenv("BTDB_TRACE_INPUT");
    std::string name = (e && *e) ? e : "btdb_input";
    if (name == "off") {
        logf("input segment off (BTDB_TRACE_INPUT=off)");
        return;
    }
    if (name[0] == '/') name.erase(0, 1);
    if (name.empty() || name.size() > 30 || name.find('/') != std::string::npos) {
        logf("input segment name '%s' invalid (1-30 characters, no '/'): input segment off", name.c_str());
        return;
    }
    std::string shm = "/" + name;
    shm_unlink(shm.c_str());
    int fd = shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        logf("input shm_open(%s) failed (errno %d): input segment off", shm.c_str(), errno);
        return;
    }
    if (ftruncate(fd, static_cast<off_t>(kInpSize)) != 0) {
        logf("input ftruncate failed (errno %d): input segment off", errno);
        close(fd);
        shm_unlink(shm.c_str());
        return;
    }
    void* p = mmap(nullptr, kInpSize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        logf("input mmap failed (errno %d): input segment off", errno);
        shm_unlink(shm.c_str());
        return;
    }
    InpSeg* s = static_cast<InpSeg*>(p);  // zero-filled
    s->version = kInpVersion;
    s->size = kInpSize;
    s->pid = static_cast<uint32_t>(getpid());
    s->n_slots = kInpSlots;
    CFRunLoopTimerRef t = CFRunLoopTimerCreate(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + kInpTickS, kInpTickS,
                                               0, 0, &input_tick, nullptr);
    if (!t) {
        logf("input timer could not be created: input segment off");
        munmap(p, kInpSize);
        shm_unlink(shm.c_str());
        return;
    }
    g_inp.seg = s;
    g_inp.name = name;
    g_inp.timer = t;
    CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes);  // fires on the main thread once it runs
    s->flags = kInpFlagActive;
    uint64_t magic;
    memcpy(&magic, kInpMagic, 8);
    __atomic_store_n(reinterpret_cast<uint64_t*>(s->magic), magic, __ATOMIC_RELEASE);  // last: readers wait for it
    logf("input %s armed (%u-slot command ring, %u bytes, drain every 10 ms on the main run loop)", name.c_str(),
         kInpSlots, kInpSize);
}

void input_close() {
    if (!g_inp.seg) return;
    input_mark(0, kInpFlagActive);
    if (g_inp.timer) CFRunLoopTimerInvalidate(g_inp.timer);
    shm_unlink(("/" + g_inp.name).c_str());  // the mapping stays (a late tick cannot touch unmapped memory)
}

// frame-local buffer, appended to g_out.pending once per snapshot (and copied into the ring)
std::string g_frame;
void emit(uint16_t type, const Rec& r) {
    uint16_t t = type, z = 0;
    uint32_t n = static_cast<uint32_t>(r.b.size());
    g_frame.append(reinterpret_cast<const char*>(&t), 2);
    g_frame.append(reinterpret_cast<const char*>(&z), 2);
    g_frame.append(reinterpret_cast<const char*>(&n), 4);
    g_frame.append(r.b);
}
void commit_frame(uint8_t game_slot = kRingNoSlot, uint32_t tick = 0, uint64_t wall_ns = 0) {
    ring_commit(g_frame, game_slot, tick, wall_ns);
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

// The trace header JSON: written after "BTDBTRC1" + u32 length by out_open and copied into the ring's header area
// by ring_begin_match (one string for both channels).
std::string header_json(const std::string& extra_json) {
    std::string js = "{\"format\":\"btdb-trace\",\"version\":8,\"game\":\"BTDB-Steam 6.24\",\"uuid\":\"";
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
    return js;
}

bool out_open(const std::string& path, const std::string& js) {
    std::lock_guard<std::mutex> fl(g_out.fmu);
    g_out.f = fopen(path.c_str(), "wb");
    if (!g_out.f) return false;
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

// ---------------------------------------------------------------------------------------------------------------
// UI widget tree (ui-tree-dylib; walker, offsets and evidence: tools/trace/ui_walk.h; reader: bloonsim/live/ui_tree.py).
// Rides on the screen feature: when the screen segment is open, a second segment (default /btdb_ui, ~4.4 MiB) gets,
// after every DrawView, the widget tree of every screen in the manager's tree (8 snapshot slots, seqlock per slot),
// plus an append-only class table and the window mapping (UiGeom: NSGLView inputScale / inputOffset / trueHeight,
// the window frame and the view's rect, the window / app state bits, written by a 0.25 s timer on the main run loop,
// the only thread AppKit may be asked from; the Steam overlay flag from a hooked callback slot). During a recorded
// match (trace file open) the tree also goes into the .btrace as R_UICLASS / R_UI2 records when it changed
// (structure, names, texts, sprites or flags: at most every 100 ms; rects only: at most every 1 s).
// Only memory reads and AppKit getters (and the overlay callback's vtable slot); nothing else is written to the game.
extern "C" void* __dynamic_cast(const void* static_ptr, const void* static_type, const void* dst_type,
                                ptrdiff_t src2dst_offset);  // libc++abi

constexpr uint64_t kUiFileMinNs = 100000000ull;       // structure / name / text / flag change: at most every 100 ms
constexpr uint64_t kUiFileRectMinNs = 1000000000ull;  // rect-only change: at most every 1 s
constexpr double kUiGeomTickS = 0.25;
constexpr uint64_t kUiLogEveryNs = 300000000000ull;   // a cost line every 5 min (and once 10 s after the first walk)

struct Ui {
    btdb_ui::Walker* w = nullptr;
    std::string name;
    CFRunLoopTimerRef geo_timer = nullptr;
    uintptr_t ti_pos = 0, ti_btn = 0, ti_txt = 0, ti_input = 0, ti_tower = 0, ti_bloon = 0, ti_shop = 0,
              ti_toggle = 0, ti_boost = 0, ti_power = 0, ti_panel = 0, ti_sprite = 0, ti_popup = 0, ti_place = 0,
              ti_lobby = 0, ti_exploded = 0, ti_ability = 0;
    // ui-tree-2: the Steam overlay callback hook (UiGeom.overlay; written on the thread that runs Steam callbacks)
    bool overlay_hooked = false;
    uint32_t overlay = btdb_ui::kOverlayNone;
    uint32_t overlay_events = 0;
    uintptr_t abi_vt[3] = {0, 0, 0};  // libc++abi __class_type_info / __si_ / __vmi_ address points
    btdb_ui::Rtti rtti;               // ui-walk-fix: the classifier's RTTI view (abi vtables + image span)
    btdb_ui::RttiTargets targets;     // the classes it looks for
    bool geo_logged = false;
    bool geo_bad_logged = false;
    bool geo_enc_logged = false;
    uint32_t geo_method = 0;          // the last method that published (kGeom*)
    bool self_checked = false;        // the 5 s self-check of the first walks
    // trace file
    uint32_t file_match = 0xffffffffu;
    std::vector<bool> classes_sent;
    uint64_t file_sig = 0, file_rect_sig = 0, file_last_ns = 0;
    uint64_t file_records = 0;
    // cost
    uint64_t first_ns = 0, last_log_ns = 0, walks = 0, sum_ns = 0;
    uint32_t over_1ms = 0;
    bool logged_first = false;
} g_ui;

size_t ui_block_size(const void* p) { return malloc_size(p); }
uint64_t ui_now_ns() { return wall_now_ns(); }

// btdb_ui::Env::classify over the live image: the Itanium RTTI base-class descriptors (ui_walk.h classify_rtti; the
// earlier __dynamic_cast(complete object, its own typeinfo, base, -1) answered null for every proper base, so only
// plain CBasePositionableObject nodes were walked: ui-walk-fix)
int ui_classify(uintptr_t obj, uintptr_t vptr, btdb_ui::ClassInfo* out) {
    return btdb_ui::classify_rtti(g_ui.rtti, g_ui.targets, obj, vptr, out);
}

uint32_t ui_crypt_u32(uintptr_t p) { return crypt_u32(p); }

// the main image's address span (every segment but __PAGEZERO, slid)
bool ui_image_span(uintptr_t* lo, uintptr_t* hi) {
    const mach_header_64* mh = reinterpret_cast<const mach_header_64*>(_dyld_get_image_header(0));
    if (!mh || mh->magic != MH_MAGIC_64) return false;
    const uint8_t* p = reinterpret_cast<const uint8_t*>(mh) + sizeof(mach_header_64);
    uint64_t a = ~0ull, b = 0;
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
        const load_command* lc = reinterpret_cast<const load_command*>(p);
        if (lc->cmd == LC_SEGMENT_64) {
            const segment_command_64* sc = reinterpret_cast<const segment_command_64*>(p);
            if (sc->vmsize && sc->initprot != 0) {  // __PAGEZERO has no access
                a = std::min<uint64_t>(a, sc->vmaddr);
                b = std::max<uint64_t>(b, sc->vmaddr + sc->vmsize);
            }
        }
        p += lc->cmdsize;
    }
    if (a >= b) return false;
    *lo = static_cast<uintptr_t>(a + g_slide);
    *hi = static_cast<uintptr_t>(b + g_slide);
    return true;
}

// main thread (CFRunLoopTimer): the window mapping into UiGeom under its seqlock
void ui_geom_tick(CFRunLoopTimerRef, void*) {
    if (!g_ui.w || g_dormant) return;
    void* pool = objc_autoreleasePoolPush();
    btdb_ui::UiGeom g{};
    static id* p_nsapp = reinterpret_cast<id*>(dlsym(RTLD_DEFAULT, "NSApp"));
    id app = p_nsapp ? *p_nsapp : nullptr;
    id del = msg_id(app, "delegate");
    id view = nullptr;
    if (del && strcmp(class_of(del), "AppDelegate") == 0)
        view = responds(del, sel("glView")) ? msg_id(del, "glView") : ivar_id(del, "m_glView");
    id win = (view && strcmp(class_of(view), "NSGLView") == 0) ? msg_id(view, "window") : nullptr;
    const char* why = nullptr;
    if (!win) {
        why = "no game window yet";
    } else {
        // ui-walk-fix: the frames first (plain AppKit getters: always readable once the window exists), then the input
        // mapping by the first method that works (UiGeom.valid = kGeom*), logged once with the ivar encodings
        NSRectX fr{}, bounds{}, vr{};
        reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&fr, win, sel("frame"));
        reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&bounds, view, sel("bounds"));
        reinterpret_cast<void (*)(NSRectX*, id, SEL, NSRectX, id)>(objc_msgSend_stret)(
            &vr, view, sel("convertRect:toView:"), bounds, nullptr);
        g.win_x = fr.x;
        g.win_y = fr.y;
        g.win_w = fr.w;
        g.win_h = fr.h;
        g.view_x = vr.x;
        g.view_y = vr.y;
        g.view_w = vr.w;
        g.view_h = vr.h;
        g.backing_scale = responds(win, sel("backingScaleFactor"))
                              ? reinterpret_cast<double (*)(id, SEL)>(objc_msgSend)(win, sel("backingScaleFactor"))
                              : 0.0;
        SEL rf = sel("shouldUseMojaveRetinaFix");
        g.retina_fix = responds(view, rf) ? (reinterpret_cast<signed char (*)(id, SEL)>(objc_msgSend)(view, rf) != 0) : 0;
        g.window_number = static_cast<uint32_t>(reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(win, sel("windowNumber")));
        // the ivars by name (class_getInstanceVariable + ivar_getOffset). The binary's encodings (otool -ov):
        // inputScale "f", trueHeight / trueWidth "I", inputOffset / targetRes
        // {CVec2=""(?=""{?="x"f"y"f}""{?="w"f"h"f}...)} (a CVec2: an anonymous union of float pairs, 8 bytes); a struct
        // is accepted when it is a CVec2 or spells two floats and the ivar has 8 bytes of room before the next one
        Class vc = object_getClass(view);
        auto room = [vc](Ivar iv) -> ptrdiff_t {  // bytes up to the next ivar (or the instance end)
            ptrdiff_t off = ivar_getOffset(iv), next = static_cast<ptrdiff_t>(class_getInstanceSize(vc));
            unsigned n = 0;
            Ivar* all = class_copyIvarList(vc, &n);
            for (unsigned i = 0; i < n; ++i) {
                ptrdiff_t o = ivar_getOffset(all[i]);
                if (o > off && o < next) next = o;
            }
            free(all);
            return next - off;
        };
        auto get = [vc](const char* nm, const char** enc) -> Ivar {
            Ivar iv = class_getInstanceVariable(vc, nm);
            *enc = iv ? ivar_getTypeEncoding(iv) : nullptr;
            if (!*enc) *enc = iv ? "(no encoding)" : "(absent)";
            return iv;
        };
        auto is_f = [](const char* e) { return strcmp(e, "f") == 0; };
        auto is_i = [](const char* e) { return strcmp(e, "i") == 0 || strcmp(e, "I") == 0; };
        auto is_v2 = [&room](Ivar iv, const char* e) {
            return iv && e[0] == '{' && (strncmp(e, "{CVec2=", 7) == 0 || strstr(e, "=ff}")) && room(iv) >= 8;
        };
        const char *ts, *to, *th, *tw, *tr;
        Ivar iv_s = get("inputScale", &ts), iv_o = get("inputOffset", &to), iv_h = get("trueHeight", &th);
        get("trueWidth", &tw);  // logged only (the reshape formula reads the backing rect)
        Ivar iv_r = get("targetRes", &tr);
        if (!g_ui.geo_enc_logged) {
            g_ui.geo_enc_logged = true;
            logf("ui geometry: NSGLView ivar encodings inputScale '%s' inputOffset '%s' trueHeight '%s' trueWidth '%s' "
                 "targetRes '%s'", ts, to, th, tw, tr);
        }
        const uint8_t* vb = reinterpret_cast<const uint8_t*>(view);
        if (iv_s && is_f(ts) && is_v2(iv_o, to) && iv_h && is_i(th)) {
            memcpy(&g.input_scale, vb + ivar_getOffset(iv_s), 4);
            memcpy(&g.input_off_x, vb + ivar_getOffset(iv_o), 4);
            memcpy(&g.input_off_y, vb + ivar_getOffset(iv_o) + 4, 4);
            memcpy(&g.true_height, vb + ivar_getOffset(iv_h), 4);
            g.valid = btdb_ui::kGeomIvars;
        } else if (is_v2(iv_r, tr) && responds(view, sel("convertRectToBacking:"))) {
            // -[NSGLView reshape] (ui.geom_reshape_*): r = [view convertRectToBacking:[view bounds]]; W, H = r.size
            // (halved with the Mojave retina fix); inputScale = H / targetRes.y; inputOffset.x = ((W / targetRes.x) /
            // inputScale - 1) * 0.5 * inputScale * targetRes.x; trueHeight = H (inputOffset.y is not written: 0)
            NSRectX br{};
            reinterpret_cast<void (*)(NSRectX*, id, SEL, NSRectX)>(objc_msgSend_stret)(
                &br, view, sel("convertRectToBacking:"), bounds);
            uint32_t W = static_cast<uint32_t>(br.w), H = static_cast<uint32_t>(br.h);
            if (g.retina_fix) {
                W >>= 1;
                H >>= 1;
            }
            float tx = 0, ty = 0;
            memcpy(&tx, vb + ivar_getOffset(iv_r), 4);
            memcpy(&ty, vb + ivar_getOffset(iv_r) + 4, 4);
            if (tx > 0 && ty > 0 && H > 0) {
                float s = static_cast<float>(H) / ty;
                g.input_scale = s;
                g.input_off_x = ((static_cast<float>(W) / tx) / s + -1.0f) * 0.5f * s * tx;
                g.input_off_y = 0;
                g.true_height = static_cast<int32_t>(H);
                g.valid = btdb_ui::kGeomReshape;
            }
        }
        if (!g.valid && fr.w > 0 && fr.h > 0) {
            g.valid = btdb_ui::kGeomFrames;  // the frames only: no input mapping (input_scale 0)
            why = "NSGLView input ivars unreadable: frames only (no input mapping)";
        }
        // ui-tree-2: the window's state (minimised, visible, occluded, key, the app active / hidden, on the active
        // Space, on a screen). Plain AppKit getters on the main thread; each guarded by respondsToSelector:.
        auto flag = [](id o, const char* s, uint32_t bit) -> uint32_t {
            SEL q = sel(s);
            return (o && responds(o, q) && reinterpret_cast<signed char (*)(id, SEL)>(objc_msgSend)(o, q) != 0) ? bit
                                                                                                             : 0u;
        };
        uint32_t ws = btdb_ui::kWRead;
        ws |= flag(win, "isMiniaturized", btdb_ui::kWMiniaturized);
        ws |= flag(win, "isVisible", btdb_ui::kWVisible);
        ws |= flag(win, "isKeyWindow", btdb_ui::kWKey);
        ws |= flag(win, "isMainWindow", btdb_ui::kWMain);
        ws |= flag(win, "isOnActiveSpace", btdb_ui::kWActiveSpace);
        ws |= flag(app, "isActive", btdb_ui::kWAppActive);
        ws |= flag(app, "isHidden", btdb_ui::kWAppHidden);
        SEL occ = sel("occlusionState");
        if (responds(win, occ) &&
            (reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(win, occ) & (1ul << 1)))  // ...StateVisible
            ws |= btdb_ui::kWOccVisible;
        id screens = msg_id(reinterpret_cast<id>(objc_getClass("NSScreen")), "screens");
        unsigned long count =
            screens ? reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(screens, sel("count")) : 0;
        double covered = 0;
        for (unsigned long i = 0; i < count && i < 16; ++i) {
            id s = reinterpret_cast<id (*)(id, SEL, unsigned long)>(objc_msgSend)(screens, sel("objectAtIndex:"), i);
            NSRectX r{};
            reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&r, s, sel("frame"));
            double w = std::min(fr.x + fr.w, r.x + r.w) - std::max(fr.x, r.x);
            double h = std::min(fr.y + fr.h, r.y + r.h) - std::max(fr.y, r.y);
            if (w <= 0 || h <= 0) continue;
            if (w > 16 && h > 16) ws |= btdb_ui::kWOnScreen;
            covered += w * h;
        }
        if (fr.w > 0 && fr.h > 0 && covered >= 0.999 * fr.w * fr.h) ws |= btdb_ui::kWFullyOnScreen;
        g.win_state = ws;
    }
    g.overlay = __atomic_load_n(&g_ui.overlay, __ATOMIC_ACQUIRE);
    g.overlay_events = __atomic_load_n(&g_ui.overlay_events, __ATOMIC_ACQUIRE);
    objc_autoreleasePoolPop(pool);
    g.wall_ns = wall_now_ns();
    btdb_ui::UiGeom* d = &g_ui.w->hdr()->geom;
    uint64_t k = __atomic_load_n(&d->seq, __ATOMIC_ACQUIRE);
    if (k & 1) ++k;
    __atomic_store_n(&d->seq, k + 1, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    memcpy(reinterpret_cast<uint8_t*>(d) + 8, reinterpret_cast<const uint8_t*>(&g) + 8, sizeof g - 8);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&d->seq, k + 2, __ATOMIC_RELEASE);
    if (g.valid && (!g_ui.geo_logged || g.valid != g_ui.geo_method)) {  // the first publish, and a method change
        g_ui.geo_logged = true;
        g_ui.geo_method = g.valid;
        static const char* const kMethod[] = {"none", "ivars", "reshape formula", "frames only"};
        logf("ui geometry (%s): inputScale %.4f inputOffset (%.2f, %.2f) trueHeight %d window %u frame (%.1f, %.1f, "
             "%.1f, %.1f) view-in-window (%.1f, %.1f, %.1f, %.1f) backing %.1f retina_fix %u",
             g.valid < 4 ? kMethod[g.valid] : "?", g.input_scale, g.input_off_x, g.input_off_y, g.true_height,
             g.window_number, g.win_x, g.win_y, g.win_w, g.win_h, g.view_x, g.view_y, g.view_w, g.view_h,
             g.backing_scale, g.retina_fix);
        if (why) logf("ui geometry: %s", why);
    } else if (!g.valid && why && !g_ui.geo_bad_logged && strcmp(why, "no game window yet") != 0) {
        g_ui.geo_bad_logged = true;
        logf("ui geometry unavailable: %s", why);
    }
}

// ui-tree-2: the Steam overlay. CSteamInterface::OnGameOverlay is empty (the client keeps no overlay state), so the
// recorder swaps the Run(void*) slot of the callback's vtable (VTABLE_HOOKS CCallback_GameOverlayActivated::Run):
// param = GameOverlayActivated_t, byte 0 = m_bActive. Only a store and the original call; restored by go_dormant.
bool write_ptr(uint64_t entry_unslid, uintptr_t value);  // hook management (below)
typedef void (*fn_cb_run_t)(void*, void*);

void hk_overlay_run(void* self, void* param) {
    if (param) {
        uint8_t active = *reinterpret_cast<const uint8_t*>(param);
        __atomic_store_n(&g_ui.overlay, active ? btdb_ui::kOverlayActive : btdb_ui::kOverlayInactive,
                         __ATOMIC_RELEASE);
        __atomic_fetch_add(&g_ui.overlay_events, 1u, __ATOMIC_RELAXED);
    }
    reinterpret_cast<fn_cb_run_t>(slid(FN_CCallback_GameOverlayActivated__Run))(self, param);
}

void ui_install_overlay_hook() {
    if (g_ui.overlay_hooked) return;
    uintptr_t cur = rd<uintptr_t>(slid(VT_CCallback_GameOverlayActivated__Run), 0);
    if (cur != slid(FN_CCallback_GameOverlayActivated__Run)) {
        logf("ui: overlay callback slot %#llx holds %#lx, expected %#llx: no overlay flag",
             (unsigned long long)VT_CCallback_GameOverlayActivated__Run, (unsigned long)unslid(cur),
             (unsigned long long)FN_CCallback_GameOverlayActivated__Run);
        return;
    }
    g_ui.overlay_hooked =
        write_ptr(VT_CCallback_GameOverlayActivated__Run, reinterpret_cast<uintptr_t>(&hk_overlay_run));
    if (!g_ui.overlay_hooked) logf("ui: could not write the overlay callback slot: no overlay flag");
}

void ui_remove_overlay_hook() {
    if (!g_ui.overlay_hooked) return;
    write_ptr(VT_CCallback_GameOverlayActivated__Run, slid(FN_CCallback_GameOverlayActivated__Run));
    g_ui.overlay_hooked = false;
}

// recorder_init (feature screen, after screen_open): the segment, the walker and the geometry timer. Never fatal.
void ui_open() {
    const char* e = getenv("BTDB_TRACE_UI");
    std::string name = (e && *e) ? e : "btdb_ui";
    if (name == "off") {
        logf("ui segment off (BTDB_TRACE_UI=off)");
        return;
    }
    if (name[0] == '/') name.erase(0, 1);
    if (name.empty() || name.size() > 30 || name.find('/') != std::string::npos) {
        logf("ui segment name '%s' invalid (1-30 characters, no '/'): ui segment off", name.c_str());
        return;
    }
    uintptr_t lo = 0, hi = 0;
    if (!ui_image_span(&lo, &hi)) {
        logf("ui: main image span unreadable: ui segment off");
        return;
    }
    const char* abi[3] = {"_ZTVN10__cxxabiv117__class_type_infoE", "_ZTVN10__cxxabiv120__si_class_type_infoE",
                          "_ZTVN10__cxxabiv121__vmi_class_type_infoE"};
    for (int i = 0; i < 3; ++i) {
        void* s = dlsym(RTLD_DEFAULT, abi[i]);
        if (!s) {
            logf("ui: libc++abi symbol %s not found: ui segment off", abi[i]);
            return;
        }
        g_ui.abi_vt[i] = reinterpret_cast<uintptr_t>(s) + 16;  // the vtable's address point
    }
    // the four typeinfos the walker casts to must be what gen_layout.py pinned (their own vtable = libc++abi's)
    g_ui.ti_pos = slid(D_typeinfo_for_CBasePositionableObject);
    g_ui.ti_btn = slid(D_typeinfo_for_CBaseButton);
    g_ui.ti_txt = slid(D_typeinfo_for_CTextObject);
    g_ui.ti_input = slid(D_typeinfo_for_IInput);
    g_ui.ti_tower = slid(D_typeinfo_for_CTowerButton);
    g_ui.ti_bloon = slid(D_typeinfo_for_CBloonButton);
    g_ui.ti_shop = slid(D_typeinfo_for_CTowerSelectionButtons);
    g_ui.ti_toggle = slid(D_typeinfo_for_CToggleButton);
    g_ui.ti_boost = slid(D_typeinfo_for_CIncomeBoostButton);
    g_ui.ti_power = slid(D_typeinfo_for_CPowerButton);
    g_ui.ti_ability = slid(D_typeinfo_for_CAbilityButton);  // ability-icon: icon sprite + ready count
    g_ui.ti_panel = slid(D_typeinfo_for_CTowerUpgradeScreen_Tablet);
    g_ui.ti_sprite = slid(D_typeinfo_for_CSprite);
    g_ui.ti_popup = slid(D_typeinfo_for_CPopupScreenBase);
    g_ui.ti_place = slid(D_typeinfo_for_CTowerPlacementScreen);
    g_ui.ti_lobby = slid(D_typeinfo_for_CLobbyScreen);
    g_ui.ti_exploded = slid(D_typeinfo_for_CExplodedTextObject);  // ui-walk-text: per-glyph text, folded
    for (uintptr_t ti : {g_ui.ti_pos, g_ui.ti_btn, g_ui.ti_txt, g_ui.ti_input, g_ui.ti_tower, g_ui.ti_bloon,
                         g_ui.ti_shop, g_ui.ti_toggle, g_ui.ti_boost, g_ui.ti_power, g_ui.ti_panel, g_ui.ti_sprite,
                         g_ui.ti_popup, g_ui.ti_place, g_ui.ti_lobby, g_ui.ti_exploded, g_ui.ti_ability}) {
        uintptr_t tv = rd<uintptr_t>(ti, 0);
        if (tv != g_ui.abi_vt[0] && tv != g_ui.abi_vt[1] && tv != g_ui.abi_vt[2]) {
            logf("ui: typeinfo at %#lx has vtable %#lx (not libc++abi's): ui segment off", (unsigned long)unslid(ti),
                 (unsigned long)tv);
            return;
        }
    }
    // ui-walk-fix: the RTTI classifier (base-class descriptors, no __dynamic_cast)
    g_ui.rtti.vt_class = g_ui.abi_vt[0];
    g_ui.rtti.vt_si = g_ui.abi_vt[1];
    g_ui.rtti.vt_vmi = g_ui.abi_vt[2];
    g_ui.rtti.img_lo = lo;
    g_ui.rtti.img_hi = hi;
    btdb_ui::RttiTargets& T = g_ui.targets;
    T.pos = g_ui.ti_pos;
    T.btn = g_ui.ti_btn;
    T.txt = g_ui.ti_txt;
    T.input = g_ui.ti_input;
    T.sprite = g_ui.ti_sprite;
    T.popup = g_ui.ti_popup;
    T.exploded = g_ui.ti_exploded;
    const std::pair<uintptr_t, uint8_t> wk[] = {{g_ui.ti_shop, btdb_ui::kXShopCard},   {g_ui.ti_tower, btdb_ui::kXTowerButton},
                                                {g_ui.ti_bloon, btdb_ui::kXBloonButton}, {g_ui.ti_toggle, btdb_ui::kXToggle},
                                                {g_ui.ti_boost, btdb_ui::kXIncomeBoost}, {g_ui.ti_power, btdb_ui::kXPower},
                                                {g_ui.ti_ability, btdb_ui::kXAbility}};
    for (const auto& k : wk) {
        T.wkind_ti[T.n_wkind] = k.first;
        T.wkind[T.n_wkind++] = k.second;
    }
    const std::pair<uintptr_t, uint8_t> sk[] = {{g_ui.ti_panel, btdb_ui::kXTowerPanel},
                                                {g_ui.ti_place, btdb_ui::kXPlacement},
                                                {g_ui.ti_lobby, btdb_ui::kXLobby}};
    for (const auto& k : sk) {
        T.skind_ti[T.n_skind] = k.first;
        T.skind[T.n_skind++] = k.second;
    }
    std::string shm = "/" + name;
    shm_unlink(shm.c_str());
    int fd = shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        logf("ui shm_open(%s) failed (errno %d): ui segment off", shm.c_str(), errno);
        return;
    }
    if (ftruncate(fd, static_cast<off_t>(btdb_ui::kSegBytes)) != 0) {
        logf("ui ftruncate failed (errno %d): ui segment off", errno);
        close(fd);
        shm_unlink(shm.c_str());
        return;
    }
    void* p = mmap(nullptr, btdb_ui::kSegBytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        logf("ui mmap failed (errno %d): ui segment off", errno);
        shm_unlink(shm.c_str());
        return;
    }
    btdb_ui::Walker* w = new (std::nothrow) btdb_ui::Walker();
    if (!w) {
        munmap(p, btdb_ui::kSegBytes);
        shm_unlink(shm.c_str());
        logf("ui: walker allocation failed: ui segment off");
        return;
    }
    w->env.img_lo = lo;
    w->env.img_hi = hi;
    w->env.block_size = &ui_block_size;
    w->env.classify = &ui_classify;
    w->env.now_ns = &ui_now_ns;
    w->env.crypt_u32 = &ui_crypt_u32;
    g_ui.w = w;
    g_ui.name = name;
    w->init(static_cast<uint8_t*>(p));
    CFRunLoopTimerRef t = CFRunLoopTimerCreate(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + kUiGeomTickS,
                                               kUiGeomTickS, 0, 0, &ui_geom_tick, nullptr);
    if (t) {
        g_ui.geo_timer = t;
        CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes);
    } else {
        logf("ui: geometry timer could not be created: the segment has no window mapping");
    }
    logf("ui %s armed (%u bytes: %u slots x %u widgets, image %#lx-%#lx)", name.c_str(), btdb_ui::kSegBytes,
         btdb_ui::kSlots, btdb_ui::kMaxRecs, (unsigned long)lo, (unsigned long)hi);
    ui_install_overlay_hook();
}

void ui_mark(uint32_t set, uint32_t clear) {
    if (g_ui.w) g_ui.w->mark(set, clear);
}

void ui_close() {
    if (!g_ui.w) return;
    ui_mark(0, btdb_ui::kHdrActive);
    ui_remove_overlay_hook();
    if (g_ui.geo_timer) CFRunLoopTimerInvalidate(g_ui.geo_timer);
    shm_unlink(("/" + g_ui.name).c_str());  // the mapping stays (a late frame cannot touch unmapped memory)
}

inline uint64_t fnv(uint64_t h, const void* p, size_t n) {
    const uint8_t* b = static_cast<const uint8_t*>(p);
    for (size_t i = 0; i < n; ++i) h = (h ^ b[i]) * 1099511628211ull;
    return h;
}

// game thread, after a walk: R_UICLASS / R_UI2 into the trace file of the current match when the tree changed
void ui_trace_record(uint64_t now) {
    using namespace btdb_ui;
    if (!g_feat_trace || !g_match.recording || !g_out.f) return;
    const Walker& w = *g_ui.w;
    const UiSlotHdr& sh = w.last_hdr;
    if (g_ui.file_match != g_match.index) {
        g_ui.file_match = g_match.index;
        g_ui.classes_sent.assign(kMaxClasses, false);
        g_ui.file_sig = g_ui.file_rect_sig = 0;
        g_ui.file_last_ns = 0;
    }
    uint64_t sig = 1469598103934665603ull, rsig = sig;
    sig = fnv(sig, &sh.n_recs, 4);
    sig = fnv(sig, &sh.n_screens, 4);
    sig = fnv(sig, &sh.top_screen, 4);
    for (uint32_t i = 0; i < sh.n_screens; ++i) {
        const UiScreen& s = w.last_scr[i];
        sig = fnv(sig, &s.cls, 2);
        sig = fnv(sig, &s.flags, 1);
        sig = fnv(sig, &s.state, 4);
        sig = fnv(sig, s.name, sizeof s.name);
        sig = fnv(sig, &s.xval, 8);  // ui-tree-2: the panel's tower, the ghost, the lobby stage
        sig = fnv(sig, &s.xid, 4);
        sig = fnv(sig, &s.xstate, 1);
    }
    const uint16_t kSigFlags = kFVisible | kFShown | kFEnabled | kFPressed;
    for (uint32_t i = 0; i < sh.n_recs; ++i) {
        const UiRec& r = w.last_recs[i];
        uint16_t f = r.flags & kSigFlags;
        sig = fnv(sig, &r.parent, 2);
        sig = fnv(sig, &r.cls, 2);
        sig = fnv(sig, &f, 2);
        sig = fnv(sig, r.name, sizeof r.name);
        sig = fnv(sig, r.text, sizeof r.text);
        sig = fnv(sig, r.sprite, sizeof r.sprite);  // ui-tree-2: greyed textures, locks, availability
        sig = fnv(sig, &r.xstate, 1);
        sig = fnv(sig, &r.colour, 4);
        int32_t q[4] = {static_cast<int32_t>(lrintf(r.x)), static_cast<int32_t>(lrintf(r.y)),
                        static_cast<int32_t>(lrintf(r.w)), static_cast<int32_t>(lrintf(r.h))};
        rsig = fnv(rsig, q, sizeof q);
    }
    for (uint32_t i = 0; i < sh.n_long && i < kMaxLong; ++i) sig = fnv(sig, w.last_long[i].text, kLongLen);
    bool first = g_ui.file_last_ns == 0;
    uint64_t since = now - g_ui.file_last_ns;
    bool due = first || (sig != g_ui.file_sig && since >= kUiFileMinNs) ||
               (rsig != g_ui.file_rect_sig && since >= kUiFileRectMinNs);
    if (!due) return;
    std::string out;
    auto put = [&out](uint16_t type, const std::string& payload) {
        uint16_t z = 0;
        uint32_t n = static_cast<uint32_t>(payload.size());
        out.append(reinterpret_cast<const char*>(&type), 2);
        out.append(reinterpret_cast<const char*>(&z), 2);
        out.append(reinterpret_cast<const char*>(&n), 4);
        out.append(payload);
    };
    for (uint32_t i = 0; i < w.n_classes() && i < kMaxClasses; ++i) {
        if (g_ui.classes_sent[i]) continue;
        g_ui.classes_sent[i] = true;
        const char* nm = w.class_name(i);
        Rec r;
        r.u16(static_cast<uint16_t>(i));
        uint16_t n = static_cast<uint16_t>(strnlen(nm, kClassLen));
        r.u16(n);
        r.bytes(nm, n);
        put(R_UICLASS, r.b);
    }
    Rec r;
    r.u64(sh.frame);
    r.u64(sh.wall_ns);
    r.u32(sh.n_recs);
    r.u32(sh.n_screens);
    r.u32(sh.top_screen);
    r.u32(sh.flags);
    r.u32(sh.walk_ns);
    r.u32(sh.dropped);
    UiGeom geom;
    memcpy(&geom, &g_ui.w->hdr()->geom, sizeof geom);  // a torn copy is possible but harmless (seq is in it)
    r.bytes(&geom, sizeof geom);
    r.bytes(w.last_scr, sh.n_screens * sizeof(UiScreen));
    r.bytes(w.last_recs, sh.n_recs * sizeof(UiRec));
    uint32_t n_long = sh.n_long < kMaxLong ? sh.n_long : kMaxLong;
    r.u32(n_long);
    r.bytes(w.last_long, n_long * sizeof(UiLongText));
    // layout 3: the cut counts (a layout-2 reader stops after the long texts)
    r.u32(8);
    for (uint32_t v : {sh.walked, sh.cut_button, sh.cut_text, sh.cut_sprite, sh.cut_other, sh.cut_unwalked,
                       sh.folded_recs, sh.folded})
        r.u32(v);
    put(R_UI2, r.b);
    {
        std::lock_guard<std::mutex> lk(g_out.mu);
        g_out.pending.append(out);
    }
    g_ui.file_sig = sig;
    g_ui.file_rect_sig = rsig;
    g_ui.file_last_ns = now;
    ++g_ui.file_records;
}

// ui-walk-fix: the self-check, 5 s after the first walk (game thread, right after a walk: the records' objects are
// the live ones of this frame). Per class: records and how many carry a name / text / sprite, and for one sample what
// __dynamic_cast(complete object, its typeinfo, CBasePositionableObject, -1) answers next to the RTTI's P (the old
// classifier's cause, kept as live evidence); then the top screen's button-like records (kFButton / kFTouch / a
// class named *Button*), loudly when there are none.
void ui_self_check() {
    using btdb_ui::kFButton;
    using btdb_ui::kFTouch;
    using btdb_ui::kFUncertain;
    using btdb_ui::kMaxClasses;
    using btdb_ui::kMaxRecs;
    using btdb_ui::kMaxScreenDepth;
    using btdb_ui::UiRec;
    const btdb_ui::Walker& w = *g_ui.w;
    const btdb_ui::UiSlotHdr& sh = w.last_hdr;
    struct Cnt {
        uint32_t recs = 0, name = 0, text = 0, sprite = 0, uncertain = 0, sample = 0;
    };
    std::vector<Cnt> per(kMaxClasses + 1);
    for (uint32_t i = 0; i < sh.n_recs && i < kMaxRecs; ++i) {
        const UiRec& r = w.last_recs[i];
        Cnt& c = per[r.cls < kMaxClasses ? r.cls : kMaxClasses];
        if (!c.recs) c.sample = i;
        ++c.recs;
        c.name += r.name[0] != 0;
        c.text += r.text[0] != 0;
        c.sprite += r.sprite[0] != 0;
        c.uncertain += (r.flags & kFUncertain) != 0;
    }
    logf("ui self-check: %u widgets on %u screens, %u classes; walked uncertain %llu, rejected %llu (cumulative)",
         sh.n_recs, sh.n_screens, w.n_classes(), (unsigned long long)w.stat_uncertain,
         (unsigned long long)w.stat_rejected);
    for (uint32_t k = 0; k <= kMaxClasses; ++k) {
        const Cnt& c = per[k];
        if (!c.recs) continue;
        const UiRec& r = w.last_recs[c.sample];
        // the old classifier on this sample: __dynamic_cast from the complete object to CBasePositionableObject
        const char* dyn = "-";
        uintptr_t vp = rd<uintptr_t>(r.obj, 0);
        // only on a record classify_rtti proved (its complete object's vtable was checked consistent this session)
        if (!(r.flags & kFUncertain) && vp >= g_ui.rtti.img_lo + 16 && vp < g_ui.rtti.img_hi && !(vp & 7)) {
            int64_t ott = rd<int64_t>(vp - 16, 0);
            uintptr_t ti = rd<uintptr_t>(vp - 8, 0);
            uintptr_t full = static_cast<uintptr_t>(static_cast<int64_t>(r.obj) + ott);
            if (ott <= 0 && ott > -0x100000 && ti >= g_ui.rtti.img_lo && ti < g_ui.rtti.img_hi &&
                btdb_ui::in_range(full)) {
                void* d = __dynamic_cast(reinterpret_cast<void*>(full), reinterpret_cast<const void*>(ti),
                                         reinterpret_cast<const void*>(g_ui.ti_pos), -1);
                dyn = !d ? "null" : reinterpret_cast<uintptr_t>(d) == r.obj ? "P" : "other";
            }
        }
        logf("ui self-check: class %-36s %4u records, name %u, text %u, sprite %u, uncertain %u; sample P = "
             "full%+lld, __dynamic_cast to CBasePositionableObject: %s",
             k < kMaxClasses ? w.class_name(k) : "(unclassified)", c.recs, c.name, c.text, c.sprite, c.uncertain,
             (long long)(vp ? -rd<int64_t>(vp - 16, 0) : 0), dyn);
    }
    if (sh.top_screen >= sh.n_screens) {
        logf("ui tree: no top screen (%u screens) -- NO BUTTONS CAN BE FOUND", sh.n_screens);
        return;
    }
    // the top screen and its child screens (the lobby is under the main menu)
    std::vector<bool> under(sh.n_screens, false);
    under[sh.top_screen] = true;
    for (uint32_t pass = 0; pass < kMaxScreenDepth; ++pass)
        for (uint32_t i = 0; i < sh.n_screens; ++i)
            if (!under[i] && w.last_scr[i].parent < sh.n_screens && under[w.last_scr[i].parent]) under[i] = true;
    uint32_t buttons = 0, named = 0;
    for (uint32_t i = 0; i < sh.n_recs && i < kMaxRecs; ++i) {
        const UiRec& r = w.last_recs[i];
        if (r.screen >= sh.n_screens || !under[r.screen]) continue;
        bool like = (r.flags & (kFButton | kFTouch)) || (r.cls < w.n_classes() && strstr(w.class_name(r.cls), "Button"));
        if (!like) continue;
        ++buttons;
        named += r.name[0] != 0;
        if (buttons <= 24)
            logf("ui self-check: button %s name '%s' text '%s' sprite '%s' rect (%.0f, %.0f, %.0f, %.0f) flags %#x",
                 r.cls < w.n_classes() ? w.class_name(r.cls) : "?", r.name, r.text, r.sprite, r.x, r.y, r.w, r.h,
                 r.flags);
    }
    const char* top = w.last_scr[sh.top_screen].name;
    if (!buttons)
        logf("ui tree: no buttons on %s -- THE UI TREE CANNOT DRIVE THIS SCREEN (%u widgets on it)", top,
             w.last_scr[sh.top_screen].n_recs);
    else
        logf("ui self-check: top screen %s: %u button-like widgets, %u named", top, buttons, named);
}

void ui_on_frame(uintptr_t mgr, uint64_t now) {
    if (!g_ui.w || g_dormant) return;
    g_ui.w->heartbeat(now);
    g_ui.w->frame(mgr);
    const btdb_ui::UiSlotHdr& sh = g_ui.w->last_hdr;
    ++g_ui.walks;
    g_ui.sum_ns += sh.walk_ns;
    if (sh.walk_ns > 1000000u) ++g_ui.over_1ms;
    if (!g_ui.first_ns) g_ui.first_ns = now;
    if (!g_ui.self_checked && now - g_ui.first_ns > 5000000000ull) {
        g_ui.self_checked = true;
        ui_self_check();
    }
    bool first_log = !g_ui.logged_first && now - g_ui.first_ns > 10000000000ull;
    if (first_log || (g_ui.last_log_ns && now - g_ui.last_log_ns > kUiLogEveryNs)) {
        g_ui.logged_first = true;
        g_ui.last_log_ns = now;
        logf("ui walk: %llu walks, mean %.1f us, max %.1f us, over 1 ms %u; last: %u widgets (walked %u) %u roots "
             "%u screens %u classes dropped %u (button %u text %u sprite %u other %u unwalked %u) folded %u texts / "
             "%u nodes, flags %#x; trace records %llu",
             (unsigned long long)g_ui.walks, g_ui.walks ? g_ui.sum_ns / 1000.0 / g_ui.walks : 0.0,
             g_ui.w->hdr()->walk_ns_max / 1000.0, g_ui.over_1ms, sh.n_recs, sh.walked, sh.n_roots, sh.n_screens,
             g_ui.w->n_classes(), sh.dropped, sh.cut_button, sh.cut_text, sh.cut_sprite, sh.cut_other,
             sh.cut_unwalked, sh.folded_recs, sh.folded, sh.flags, (unsigned long long)g_ui.file_records);
    }
    ui_trace_record(now);
}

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
// v7 addition: each setup record is followed by a `players` record (send_players).

// The match metadata's player names (v7 `players` record): SGameScreenPacket+0xaf8 SMatchMetadata (packet.meta_*,
// spectate.meta_*), players[2] at +0x160 stride 0x68, name std::string at +0 (meta.*, player.name_*). Read from the
// slot's CGame+0xe8 packet copy (game.packet_copy), the same copy the setup record's map name comes from.
void send_players(int slot, uintptr_t game) {
    uintptr_t meta = game + GAME_PACKET + SMETA_IN_PACKET;
    std::string names[SMETA_N_PLAYERS];
    for (uint32_t i = 0; i < SMETA_N_PLAYERS; ++i) {
        names[i] = read_string(meta + SMETA_PLAYERS + SMETA_PLAYER_STRIDE * i + SMETA_PLAYER_NAME);
        if (names[i].size() > 255) names[i].resize(255);
    }
    Rec r;
    r.u8(static_cast<uint8_t>(slot));
    r.u8(static_cast<uint8_t>(SMETA_N_PLAYERS));
    r.u16(0);
    for (const std::string& s : names) {
        r.u16(static_cast<uint16_t>(s.size()));
        r.bytes(s.data(), s.size());
    }
    // v8: the arena room (meta.room_*; SMatchMetadata::operator= copies all three into the packet, meta.copy_room_*)
    std::string room = read_string(meta + SMETA_ROOM_NAME), icon = read_string(meta + SMETA_ROOM_ICON);
    if (room.size() > 255) room.resize(255);
    if (icon.size() > 255) icon.resize(255);
    uint64_t crc = rd<uint64_t>(meta, SMETA_ROOM_CRC);
    r.u16(static_cast<uint16_t>(room.size()));
    r.bytes(room.data(), room.size());
    r.u64(crc);
    r.u16(static_cast<uint16_t>(icon.size()));
    r.bytes(icon.data(), icon.size());
    emit(R_PLAYERS, r);
    logf("players slot %d: '%s' vs '%s'", slot, names[0].c_str(), names[1].c_str());
    logf("room slot %d: '%s' crc %#llx icon '%s'", slot, room.c_str(), (unsigned long long)crc, icon.c_str());
}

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
    send_players(slot, game);  // v7 addition
}

uint32_t bloon_id(uintptr_t b) { return b ? rd<uint32_t>(b, BLOON_ID) : 0; }
uint32_t tower_id(uintptr_t t) { return t ? rd<uint32_t>(t, TOWER_ID) : 0; }

// ---------------------------------------------------------------------------------------------------------------
// snapshot of one slot (end of tick)
void snapshot(int slot, uintptr_t ctrl, uintptr_t game, uint64_t wall_ns) {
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
        r.u8(rd<uint8_t>(game, GAME_ROUND_END));  // v6: CGame+0xe17 round ended (game.round_end*)
        r.u64(wall_ns);                           // v6: CLOCK_UPTIME_RAW after this slot's FixedProcess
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
    commit_frame(static_cast<uint8_t>(slot), tick, wall_ns);
}

// v6 nettick record, from the net-tick hook after CGameScreen::HandleGameNetTick returned (game thread). Emitted into
// g_frame between frames: it is committed with the next frame (any slot), the reader attaches it to that frame.
uint32_t g_netticks = 0;  // per match
void on_nettick(uintptr_t delegate, int slot, uintptr_t msg, uint64_t wall_ns) {
    if (g_dormant || !g_match.recording) return;
    if (!g_have_game_thread || !pthread_equal(pthread_self(), g_game_thread)) {
        if (g_net_off_thread++ == 0) logf("net tick handled off the game thread: not recorded (counted)");
        return;
    }
    uintptr_t gs = delegate - GS_NET_DELEGATE;  // net.thunk_adjust
    if (gs != g_match.gs || slot < 0 || slot > 1 || !msg) return;
    uintptr_t gsp = rd<uintptr_t>(gs, GS_GSP + 8u * static_cast<uint32_t>(slot));  // net.slot_gsp
    uintptr_t prof = rp(gsp, GSP_PROFILE);                                          // net.slot_profile
    Rec r;
    r.u8(static_cast<uint8_t>(slot));
    r.u8(0);  // source 0: the hook
    r.u16(0);
    r.u32(g_match.tick[1 - slot]);
    r.u32(g_match.tick[slot]);
    r.u64(wall_ns);
    r.f64(prof ? crypt_f64(prof + PROFILE_CASH) : NAN);    // after SetMoney(msg+0x70)
    r.f64(prof ? crypt_f64(prof + PROFILE_INCOME) : NAN);  // after SetIncome(msg+0x78)
    r.f32(rd<float>(gs, GS_PROCMUL));                      // net.procmul
    r.f32(static_cast<float>(rd<uint32_t>(msg, NETTICK_PING)) / 1000.0f);  // net.ping, nettick_ping_scale
    r.f64(rd<double>(msg, NETTICK_GAME_TIME));                              // net.game_time
    emit(R_NETTICK, r);
    ++g_netticks;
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

// btv-memscreen screen hook: CBloonsTD5Game vtable DrawView entry (app.*; CScreenManager::Tick itself is not virtual)
typedef void (*fn_drawview_t)(void*);
struct ScreenHook {
    uint64_t entry;       // unslid vtable entry address
    uint64_t fn;          // unslid original function
    fn_drawview_t orig;   // slid original
    bool installed;
} g_scr_hook = {VT_CBloonsTD5Game__DrawView, FN_CBloonsTD5Game__DrawView, nullptr, false};

void hk_drawview(void* app) {
    fn_drawview_t orig = g_scr_hook.orig ? g_scr_hook.orig : reinterpret_cast<fn_drawview_t>(slid(g_scr_hook.fn));
    orig(app);  // the whole frame: CApp::DrawView -> CScreenManager::Tick -> every screen (CGameScreen::Process too)
    on_screen(reinterpret_cast<uintptr_t>(app));
}

void install_screen_hook() {
    ScreenHook& h = g_scr_hook;
    if (h.installed || !g_scr.seg) return;
    uintptr_t cur = rd<uintptr_t>(slid(h.entry), 0);
    if (cur != slid(h.fn)) {
        logf("DrawView vtable entry %#llx holds %#lx, expected %#lx: screen hook skipped", (unsigned long long)h.entry,
             (unsigned long)unslid(cur), (unsigned long)h.fn);
        return;
    }
    h.orig = reinterpret_cast<fn_drawview_t>(slid(h.fn));
    h.installed = write_ptr(h.entry, reinterpret_cast<uintptr_t>(&hk_drawview));
    if (h.installed) {
        screen_mark(kScrFlagActive, 0);
        logf("screen %s armed (DrawView hook, %u bytes)", g_scr.name.c_str(), kScrSize);
    } else {
        logf("could not write the DrawView vtable entry: screen hook off");
    }
}

void remove_screen_hook() {
    if (g_scr_hook.installed) {
        write_ptr(g_scr_hook.entry, slid(g_scr_hook.fn));
        g_scr_hook.installed = false;
    }
}

// ---------------------------------------------------------------------------------------------------------------
// replay dump (replay-dump, feature `replay`; docs/live/REPLAY_DUMP_2026-10-29.md). The hooked slot is operator() of
// the __func that delivers a downloaded Battles TV replay (VT_CReplaySelectScreen__DownloadedReplay_func, replay.*
// evidence): this = the __func (bound shared_ptr<CReplay> at RFUNC_REPLAY), rsi = the vector<u8>&& (begin +0, end +8),
// rdx = NKError const*&&. The hook copies the bytes and the CReplay's fields, writes
//   <dir>/replays/<id>.btdbreplay            the bytes (temp file + rename)
//   <dir>/replays/<id>.btdbreplay.meta.json  tools/replay/capture.py's sidecar keys + room_* + game_build, source "dylib"
// (<id> = the matchID's [A-Za-z0-9_-] characters, else the sha256's first 16 hex digits; the same name with other
// content gets _<sha8>; the same content again is not rewritten), logs one `replay <id> bytes=N ...` line, then calls
// the original with its arguments untouched (the vector is never modified: DownloadedReplay moves it afterwards).
typedef void (*fn_replay_cb_t)(void*, void*, void*);
struct ReplayHook {
    uint64_t entry;       // unslid vtable entry address
    uint64_t fn;          // unslid original function
    fn_replay_cb_t orig;  // slid original
    bool installed;
} g_replay_hook = {VT_CReplaySelectScreen__DownloadedReplay_func, FN_CReplaySelectScreen__DownloadedReplay_func, nullptr,
                   false};
constexpr size_t kReplayMaxBytes = 64u << 20;  // a larger (or empty) vector is logged and not written
uint64_t g_replays = 0;                        // callbacks seen

std::string sha256_hex(const void* p, size_t n) {
    unsigned char d[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(p, static_cast<CC_LONG>(n), d);
    char hex[2 * CC_SHA256_DIGEST_LENGTH + 1];
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; ++i) snprintf(hex + 2 * i, 3, "%02x", d[i]);
    return std::string(hex, 2 * CC_SHA256_DIGEST_LENGTH);
}

std::string uuid_string() {
    char u[40];
    snprintf(u, sizeof u, "%02X%02X%02X%02X-%02X%02X-%02X%02X-%02X%02X-%02X%02X%02X%02X%02X%02X", kUUID[0], kUUID[1],
             kUUID[2], kUUID[3], kUUID[4], kUUID[5], kUUID[6], kUUID[7], kUUID[8], kUUID[9], kUUID[10], kUUID[11],
             kUUID[12], kUUID[13], kUUID[14], kUUID[15]);
    return u;
}

// temp file + rename: a reader never sees a partial file under the final name
bool write_file_atomic(const std::string& path, const void* data, size_t n) {
    std::string tmp = path + ".tmp";
    FILE* f = fopen(tmp.c_str(), "wb");
    if (!f) return false;
    bool ok = fwrite(data, 1, n, f) == n;
    ok = fflush(f) == 0 && ok;
    ok = fclose(f) == 0 && ok;
    if (!ok || rename(tmp.c_str(), path.c_str()) != 0) {
        unlink(tmp.c_str());
        return false;
    }
    return true;
}

// sha256 of an existing file ("" when unreadable or larger than kReplayMaxBytes)
std::string file_sha256(const std::string& path) {
    FILE* f = fopen(path.c_str(), "rb");
    if (!f) return std::string();
    std::string buf;
    char chunk[65536];
    for (size_t k; (k = fread(chunk, 1, sizeof chunk, f)) > 0;) {
        buf.append(chunk, k);
        if (buf.size() > kReplayMaxBytes) break;
    }
    fclose(f);
    return buf.size() > kReplayMaxBytes ? std::string() : sha256_hex(buf.data(), buf.size());
}

inline std::string json_str_or_null(const std::string& s) { return s.empty() ? "null" : "\"" + json_escape(s) + "\""; }

// the fields of a Replays::CReplay (ParseReplayJSON) the replay files carry; replay = 0: all empty
struct ReplayMeta {
    std::string match_id, map, names[SMETA_N_PLAYERS], room, icon;
    uint64_t room_crc = 0, created = 0;
};

ReplayMeta replay_meta(uintptr_t replay) {
    ReplayMeta m;
    if (!replay) return m;
    // the CReplay the list entry was parsed into (ParseReplayJSON), fields as DownloadedReplay leaves them
    m.match_id = read_string(replay + REPLAY_MATCH_ID);
    uintptr_t meta = replay + REPLAY_META;
    m.map = read_string(meta + SMETA_MAP);
    for (uint32_t i = 0; i < SMETA_N_PLAYERS; ++i)
        m.names[i] = read_string(meta + SMETA_PLAYERS + SMETA_PLAYER_STRIDE * i + SMETA_PLAYER_NAME);
    m.room = read_string(meta + SMETA_ROOM_NAME);
    m.icon = read_string(meta + SMETA_ROOM_ICON);
    m.room_crc = rd<uint64_t>(meta, SMETA_ROOM_CRC);
    m.created = rd<uint64_t>(replay, REPLAY_CREATED_AT);
    return m;
}

void write_replay(ReplayMeta m, const void* b, size_t n, bool nk_error, const char* hook);

void on_replay(uintptr_t func, uintptr_t vec, uintptr_t errpp) {
    if (g_dormant) return;
    if (g_live_online) {  // a live private match (BTDB_TRACE_ALLOW_ONLINE): nothing is written while it runs
        logf("replay skipped: a live online match is running");
        return;
    }
    ++g_replays;
    uintptr_t replay = rp(func, RFUNC_REPLAY);
    uintptr_t b = vec ? rd<uintptr_t>(vec, 0) : 0, e = vec ? rd<uintptr_t>(vec, 8) : 0;
    size_t n = (b && e >= b) ? static_cast<size_t>(e - b) : 0;
    bool nk_error = errpp && rd<uintptr_t>(errpp, 0) != 0;
    if (!replay) {
        logf("replay skipped: the download callback holds no CReplay (%zu bytes)", n);
        return;
    }
    write_replay(replay_meta(replay), reinterpret_cast<const void*>(b), n, nk_error,
                 "CReplaySelectScreen::DownloadedReplay std::function (__func vtable +0x30)");
}

// the files of one downloaded replay (both callers: the DownloadedReplay hook above and the harvest fetch below);
// m.match_id empty: the file is named after the sha256
void write_replay(ReplayMeta m, const void* b, size_t n, bool nk_error, const char* hook) {
    std::string& match_id = m.match_id;
    std::string& map = m.map;
    std::string* names = m.names;
    std::string &room = m.room, &icon = m.icon;
    uint64_t room_crc = m.room_crc, created = m.created;
    for (std::string* s : {&match_id, &map, &names[0], &names[1], &room, &icon})
        if (s->size() > 255) s->resize(255);
    std::string data;
    if (b && n > 0 && n <= kReplayMaxBytes) data.assign(reinterpret_cast<const char*>(b), n);  // the only copy
    if (!b) n = 0;
    std::string sha = sha256_hex(data.data(), data.size());
    std::string id;
    for (char c : match_id)
        if (isalnum(static_cast<unsigned char>(c)) || c == '-' || c == '_') id.push_back(c);
    if (id.empty()) id = sha.substr(0, 16);
    logf("replay %s bytes=%zu map=%s players='%s' vs '%s' room='%s' icon='%s'", id.c_str(), n, map.c_str(),
         names[0].c_str(), names[1].c_str(), room.c_str(), icon.c_str());
    if (n == 0 || n > kReplayMaxBytes) {
        logf("replay skipped: %zu bytes (%s)", n, n == 0 ? "empty download" : "larger than the 64 MiB bound");
        return;
    }
    std::string dir = g_dir + "/replays";
    mkdir(dir.c_str(), 0755);
    std::string path = dir + "/" + id + ".btdbreplay";
    struct stat st;
    if (stat(path.c_str(), &st) == 0) {
        if (file_sha256(path) == sha) {
            logf("replay skipped: %s already holds these bytes", path.c_str());
            return;
        }
        path = dir + "/" + id + "_" + sha.substr(0, 8) + ".btdbreplay";
    }
    char ts[40];
    time_t now = time(nullptr);
    strftime(ts, sizeof ts, "%Y-%m-%dT%H:%M:%S%z", localtime(&now));
    std::string js = "{\"format\":\"btdb-replay-dump\",\"version\":1,\"source\":\"dylib\",";
    js += "\"hook\":\"" + json_escape(hook) + "\",";
    js += "\"captured_at\":\"" + std::string(ts) + "\",\"game_version\":\"6.24\",\"game_build\":\"" + uuid_string() +
          "\",\"pid\":" + std::to_string(getpid()) + ",";
    js += "\"match_id\":" + json_str_or_null(match_id) + ",\"map\":" + json_str_or_null(map) + ",\"players\":[";
    for (uint32_t i = 0; i < SMETA_N_PLAYERS; ++i)
        js += std::string(i ? "," : "") + "{\"name\":" + json_str_or_null(names[i]) + "}";
    js += "],\"created_at_ms\":" + std::to_string(created) + ",\"room_name\":\"" + json_escape(room) +
          "\",\"room_crc\":" + std::to_string(room_crc) + ",\"room_icon\":\"" + json_escape(icon) + "\",";
    js += "\"nk_error\":" + std::string(nk_error ? "true" : "false") + ",\"sha256\":\"" + sha +
          "\",\"size\":" + std::to_string(n) + "}\n";
    if (!write_file_atomic(path, data.data(), data.size())) {
        logf("replay skipped: cannot write %s (errno %d)", path.c_str(), errno);
        return;
    }
    if (!write_file_atomic(path + ".meta.json", js.data(), js.size())) {
        logf("replay saved %s sha256=%s (no meta file: errno %d)", path.c_str(), sha.c_str(), errno);
        return;
    }
    logf("replay saved %s sha256=%s", path.c_str(), sha.c_str());
}

void hk_replay_cb(void* func, void* vec, void* errpp) {
    try {
        on_replay(reinterpret_cast<uintptr_t>(func), reinterpret_cast<uintptr_t>(vec),
                  reinterpret_cast<uintptr_t>(errpp));
    } catch (...) {  // bad_alloc and the like: never into the game
        logf("replay skipped: exception while copying");
    }
    fn_replay_cb_t orig =
        g_replay_hook.orig ? g_replay_hook.orig : reinterpret_cast<fn_replay_cb_t>(slid(g_replay_hook.fn));
    orig(func, vec, errpp);  // the game's own handler, arguments untouched
}

void install_replay_hook() {
    ReplayHook& h = g_replay_hook;
    if (h.installed) return;
    uintptr_t cur = rd<uintptr_t>(slid(h.entry), 0);
    if (cur != slid(h.fn)) {
        logf("replay hook off: vtable entry %#llx holds %#lx, expected %#lx", (unsigned long long)h.entry,
             (unsigned long)unslid(cur), (unsigned long)h.fn);
        return;
    }
    h.orig = reinterpret_cast<fn_replay_cb_t>(slid(h.fn));
    h.installed = write_ptr(h.entry, reinterpret_cast<uintptr_t>(&hk_replay_cb));
    if (h.installed)
        logf("replay hook armed (DownloadedReplay callback): files to %s/replays", g_dir.c_str());
    else
        logf("replay hook off: could not write the vtable entry");
}

void remove_replay_hook() {
    if (g_replay_hook.installed) {
        write_ptr(g_replay_hook.entry, slid(g_replay_hook.fn));
        g_replay_hook.installed = false;
    }
}

// ---------------------------------------------------------------------------------------------------------------
// headless Battles TV harvest (btv-headless, feature `harvest`, needs `replay`; docs/live/BTV_HEADLESS_2026-10-29.md).
// The client's own request functions, on the app's own Replays::CReplayManager (the only one: CBloonsTD5Game::
// LoadContent constructs it and stores it in the app's CGameSystemPointers, CBloonsTD5Game+0x298 -> +0x278;
// harvest.* evidence), called from a CFRunLoopTimer on the main run loop, i.e. the AppKit main thread on which the
// game's frame runs too (-[NSGLView prepareOpenGL] adds a main-run-loop timer whose callback is setNeedsDisplay:,
// drawRect: calls drawView = the frame), between two frames:
//   list  = CReplayManager::SearchReplays(filter, callback, limit, offset, hint): the filter is built here exactly as
//           CReplaySelectScreen::UpdateFilter builds the screen's own (CReplaySelectScreen+0x498) for a category /
//           filter, the search text as SelectCategory copies it (+0x60), the hint as ChangeSubState passes it
//           ("category_<name>"); the callback receives the parsed vector<shared_ptr<CReplay>>.
//   fetch = CReplayManager::RequestReplayData(matchID, callback): the callback receives the downloaded bytes (what
//           OpenReplay's DownloadedReplay binding receives); they are written by write_replay, the replay hook's
//           writer (`replay <id> ...` / `replay saved ...`), with the metadata of the CReplay the list returned.
// No CReplaySelectScreen is needed or touched: the screen's only state these calls share is the manager's request-id
// list (+0xe8), which CReplaySelectScreen::Uninit clears (CancelRequests): an answer to a cancelled request is
// dropped by the manager (the request then times out here). Commands come through a 4 KiB segment (/btdb_harvest,
// HrvSeg below, producer bloonsim/btv/harvest.py) with the input ring's discipline (crc, seq, main-thread drain,
// dormant refusal). Pace: at most one request outstanding and one request per 5 s (the Python side paces slower).
constexpr char kHrvMagic[9] = "BTDBHRV1";
constexpr uint32_t kHrvVersion = 1;
constexpr uint32_t kHrvSize = 4096;
constexpr uint32_t kHrvSlots = 15;
constexpr uint32_t kHrvTextLen = 192;
constexpr double kHrvTickS = 0.05;                  // drain interval
constexpr uint64_t kHrvStaleNs = 10000000000ull;    // a command issued more than 10 s ago is refused
constexpr uint64_t kHrvMinGapNs = 5000000000ull;    // at most one request per 5 s
constexpr uint64_t kHrvTimeoutNs = 120000000000ull; // an unanswered request is given up after 120 s
constexpr uint32_t kHrvTornTicks = 20;
constexpr uint32_t kHrvMaxLimit = 100;              // entries per list request (the client's uReplayLimit is 100)
constexpr uint32_t kHrvMaxPage = 9;
constexpr size_t kHrvMaxListed = 5000;              // CReplays kept for the fetches' metadata
constexpr uint32_t kHrvFlagActive = 1u << 0;
constexpr uint32_t kHrvFlagDormant = 1u << 1;
constexpr uint32_t kHrvFlagMainThread = 1u << 2;
constexpr uint32_t kHrvFlagBusy = 1u << 3;          // a request is outstanding
constexpr uint32_t kHrvPending = 0xffffffffu;
enum : uint32_t {  // command kinds (0 = an empty slot)
    kHrvList = 1,
    kHrvFetch = 2,
    kHrvKindMax = 2,
};
enum : uint32_t {  // results (the command's; the request's answer is in recorder.log)
    kHrvOk = 0,        // the request was issued (or, a Followed list without followed players, answered empty)
    kHrvStale = 1,
    kHrvDormant = 2,   // go_dormant ran, or a live online match is running
    kHrvNotReady = 3,  // no app / manager yet, the Battles TV settings not initialised / disabled, not the main thread
    kHrvBadKind = 4,
    kHrvCorrupt = 5,
    kHrvBusy = 6,      // a request is outstanding
    kHrvTooSoon = 7,   // less than 5 s since the last request
    kHrvBadArg = 8,    // category / filter / page out of range, a match id that is not [A-Za-z0-9_-]{1,64}
    kHrvFailed = 9,    // an exception while issuing
};
static_assert(kHrvPending > kHrvFailed, "the producer's pending marker is no result");

struct HrvCmd {
    uint64_t seq;
    uint32_t kind;
    uint32_t category;  // eReplayCategory: 1 Live, 2 Trending, 3 Popular, 4 Followed
    uint32_t filter;    // eReplayFilter: 1 Any, 2 Prestige, 3 Assault, 4 Long (0 = Any)
    uint32_t page;      // offset = page x limit
    uint32_t limit;     // 0 = the client's Replays::Settings::uReplayLimit
    uint32_t reserved0;
    char text[192];     // list: the search text (player name or match id, may be empty); fetch: the match id
    uint64_t issued_wall_ns;
    uint8_t reserved1[16];
    uint32_t result;
    uint32_t crc;       // zlib crc32 of bytes [0, 232)
};
struct HrvSeg {
    char magic[8];
    uint32_t version;
    uint32_t size;
    uint64_t cmd_seq;
    uint64_t done_seq;
    uint32_t flags;
    uint32_t last_error;
    uint64_t last_err_seq;
    uint64_t heartbeat_wall_ns;
    uint32_t pid;
    uint32_t n_slots;
    uint64_t requests;              // requests issued
    uint64_t answered;              // answers received (also late ones)
    uint64_t last_request_wall_ns;  // CLOCK_UPTIME_RAW of the last request
    uint8_t reserved[40];
    HrvCmd cmds[kHrvSlots];
};
static_assert(sizeof(HrvCmd) == 256, "harvest command is 256 bytes");
static_assert(offsetof(HrvCmd, seq) == 0 && offsetof(HrvCmd, kind) == 8 && offsetof(HrvCmd, category) == 12 &&
                  offsetof(HrvCmd, filter) == 16 && offsetof(HrvCmd, page) == 20 && offsetof(HrvCmd, limit) == 24 &&
                  offsetof(HrvCmd, text) == 32 && offsetof(HrvCmd, issued_wall_ns) == 224 &&
                  offsetof(HrvCmd, result) == 248 && offsetof(HrvCmd, crc) == 252,
              "harvest command layout = bloonsim/btv/harvest.py");
static_assert(offsetof(HrvSeg, version) == 8 && offsetof(HrvSeg, size) == 12 && offsetof(HrvSeg, cmd_seq) == 16 &&
                  offsetof(HrvSeg, done_seq) == 24 && offsetof(HrvSeg, flags) == 32 &&
                  offsetof(HrvSeg, last_error) == 36 && offsetof(HrvSeg, last_err_seq) == 40 &&
                  offsetof(HrvSeg, heartbeat_wall_ns) == 48 && offsetof(HrvSeg, pid) == 56 &&
                  offsetof(HrvSeg, n_slots) == 60 && offsetof(HrvSeg, requests) == 64 &&
                  offsetof(HrvSeg, answered) == 72 && offsetof(HrvSeg, last_request_wall_ns) == 80 &&
                  offsetof(HrvSeg, cmds) == 128,
              "harvest segment layout = bloonsim/btv/harvest.py");
static_assert(sizeof(HrvSeg) == 3968 && sizeof(HrvSeg) <= kHrvSize, "harvest ring fits the 4 KiB segment");
static_assert(sizeof(HrvCmd::text) == kHrvTextLen, "text field");
constexpr size_t kHrvCrcLen = offsetof(HrvCmd, reserved1);  // crc32 over [seq, reserved1)

// The game's types, as far as the calls need them (the game links the system libc++ like this dylib: one ABI).
namespace Replays {
class CReplay;
}
struct NKError;
using HrvReplays = std::vector<std::shared_ptr<Replays::CReplay>>;
using HrvSearchCb = std::function<void(HrvReplays)>;                            // tReplaySearchCallback
using HrvDataCb = std::function<void(std::vector<unsigned char>, const NKError*)>;  // tReplayDataRequestCallback
// Replays::CSearchFilter (what CReplayManager::SearchReplays reads: SFILTER_* = harvest.filter_* evidence; the
// screen's own is CReplaySelectScreen+0x498 .. +0x570)
struct HrvFilter {
    std::vector<std::string> versions;  // "metadata.matchmaking_version: (a OR b)"
    std::vector<std::string> exists;    // "_exists_: (a AND b)"
    std::string state;                  // "state:<s>"
    std::string mode;                   // "metadata.match_game_mode_string:<s>"
    std::string search;                 // host / guest name or matchID
    std::vector<std::string> players;   // "players: (a OR b)"
    uint64_t max_age_ms = 0;            // "createdAt:>now - age" (0: uMaxAgeDefaultMS)
    uint64_t min_live_ms = 0;           // running matches: "metadata.duration:>%llu"
    uint64_t min_replay_ms = 0;         // finished matches: "metadata.duration:>%llu"
    int64_t prestige = -1;              // >= 0: the prestige bound of the Prestige filter
    bool open_id = true;
    std::string sort;                   // "<sort>:desc|asc"
    bool desc = true;
};
static_assert(offsetof(HrvFilter, versions) == SFILTER_VERSIONS && offsetof(HrvFilter, exists) == SFILTER_EXISTS &&
                  offsetof(HrvFilter, state) == SFILTER_STATE && offsetof(HrvFilter, mode) == SFILTER_MODE &&
                  offsetof(HrvFilter, search) == SFILTER_SEARCH && offsetof(HrvFilter, players) == SFILTER_PLAYERS &&
                  offsetof(HrvFilter, max_age_ms) == SFILTER_MAX_AGE &&
                  offsetof(HrvFilter, min_live_ms) == SFILTER_MIN_LIVE &&
                  offsetof(HrvFilter, min_replay_ms) == SFILTER_MIN_REPLAY &&
                  offsetof(HrvFilter, prestige) == SFILTER_PRESTIGE && offsetof(HrvFilter, open_id) == SFILTER_OPEN_ID &&
                  offsetof(HrvFilter, sort) == SFILTER_SORT && offsetof(HrvFilter, desc) == SFILTER_DESC &&
                  sizeof(HrvFilter) == SFILTER_SIZE,
              "Replays::CSearchFilter layout (gen_layout.py harvest.filter_*)");
static_assert(sizeof(std::string) == 0x18 && sizeof(std::vector<std::string>) == 0x18 && sizeof(HrvSearchCb) == 0x30 &&
                  sizeof(std::shared_ptr<Replays::CReplay>) == 0x10,
              "libc++ layouts the game uses");
typedef void (*fn_search_replays_t)(void* mgr, const HrvFilter* filter, const HrvSearchCb* cb, unsigned limit,
                                    unsigned offset, const std::string* hint);
typedef void (*fn_request_data_t)(void* mgr, const std::string* match_id, const HrvDataCb* cb);
typedef std::string (*fn_mm_version_t)();  // LegacyNet::GetMatchmakingVersionString()

struct Harvest {
    HrvSeg* seg = nullptr;
    std::string name;
    CFRunLoopTimerRef timer = nullptr;
    bool first_tick = true;
    bool on_main = false;
    bool dormant_logged = false;
    uint32_t torn_ticks = 0;
    uint64_t last_request_ns = 0;  // main thread only
    // shared with the answers (they may run on another thread): under mu
    std::mutex mu;
    uint64_t next_token = 1;
    uint64_t outstanding = 0;      // token of the request in flight (0: none)
    uint64_t outstanding_ns = 0;
    std::string outstanding_what;
    // match id -> the CReplay a list returned (kept alive for the fetch's metadata; never destroyed at exit)
    std::unordered_map<std::string, std::shared_ptr<Replays::CReplay>>* listed = nullptr;
} g_hrv;

const char* const kHrvCategory[] = {"NULL", "Live", "Trending", "Popular", "Followed"};
const char* const kHrvHint[] = {"", "category_live", "category_trending", "category_popular", "category_followed"};
const char* const kHrvFilter[] = {"NULL", "Any", "Prestige", "Assault", "Long"};

const char* harvest_result_name(uint32_t r) {
    static const char* names[] = {"ok",        "stale",    "dormant", "not ready",   "bad kind",
                                  "corrupt",   "busy",     "too soon", "bad argument", "failed"};
    return r <= kHrvFailed ? names[r] : "?";
}

void harvest_mark(uint32_t set, uint32_t clear) {
    if (!g_hrv.seg) return;
    uint32_t f = __atomic_load_n(&g_hrv.seg->flags, __ATOMIC_ACQUIRE);
    __atomic_store_n(&g_hrv.seg->flags, (f & ~clear) | set, __ATOMIC_RELEASE);
}

bool harvest_refusing() { return g_dormant || g_live_online; }

// one log-safe field: no newline / quote, at most 64 bytes
std::string hrv_field(std::string s) {
    if (s.size() > 64) s.resize(64);
    for (char& c : s)
        if (c == '\n' || c == '\r' || c == '\'') c = ' ';
    return s;
}

// main thread: NSApp -> AppDelegate -> glView -> m_pAppClass (the CBloonsTD5Game, input_target's path) -> +0x298
// the app's CGameSystemPointers -> +0x278 the Replays::CReplayManager; 0 (and *why) while any of it is missing
uintptr_t harvest_manager(const char** why) {
    static id* p_nsapp = reinterpret_cast<id*>(dlsym(RTLD_DEFAULT, "NSApp"));
    id app = p_nsapp ? *p_nsapp : nullptr;
    id del = msg_id(app, "delegate");
    if (!del || strcmp(class_of(del), "AppDelegate") != 0) return (*why = "no AppDelegate yet"), 0;
    id view = responds(del, sel("glView")) ? msg_id(del, "glView") : ivar_id(del, "m_glView");
    if (!view || strcmp(class_of(view), "NSGLView") != 0) return (*why = "no NSGLView yet"), 0;
    uintptr_t capp = reinterpret_cast<uintptr_t>(ivar_id(view, "m_pAppClass"));
    uintptr_t gsp = rp(capp, APP_GSP);  // harvest.app_gsp_store
    uintptr_t mgr = rp(gsp, GSP_REPLAY_MANAGER);  // harvest.gsp_mgr_store
    if (!mgr) return (*why = "the app's CReplayManager does not exist yet (LoadContent has not run)"), 0;
    return mgr;
}

uintptr_t harvest_profile() {
    const char* why = nullptr;
    if (!harvest_manager(&why)) return 0;
    static id* p_nsapp = reinterpret_cast<id*>(dlsym(RTLD_DEFAULT, "NSApp"));
    id del = msg_id(p_nsapp ? *p_nsapp : nullptr, "delegate");
    id view = responds(del, sel("glView")) ? msg_id(del, "glView") : ivar_id(del, "m_glView");
    uintptr_t capp = reinterpret_cast<uintptr_t>(ivar_id(view, "m_pAppClass"));
    return rp(rp(capp, APP_GSP), GSP_PLAYER_PROFILE);  // harvest.gsp_profile_store
}

// the request token's answer arrived (or not: a late one); returns true when it was the outstanding request
bool harvest_answered(uint64_t token) {
    std::lock_guard<std::mutex> lk(g_hrv.mu);
    if (g_hrv.seg) __atomic_store_n(&g_hrv.seg->answered, g_hrv.seg->answered + 1, __ATOMIC_RELEASE);
    if (token != g_hrv.outstanding) return false;
    g_hrv.outstanding = 0;
    harvest_mark(0, kHrvFlagBusy);
    return true;
}

// the answer of a list request (the manager's SearchReplaysResponse; an error answers an empty vector)
void harvest_on_list(uint64_t token, uint32_t cat, uint32_t filt, uint32_t page, const HrvReplays& v) {
    try {
        bool mine = harvest_answered(token);
        if (g_dormant || g_live_online) {
            logf("harvest list %s/%s page %u: answer ignored (dormant or a live match)", kHrvCategory[cat],
                 kHrvFilter[filt], page);
            return;
        }
        logf("harvest list %s/%s page %u: %zu entries%s", kHrvCategory[cat], kHrvFilter[filt], page, v.size(),
             mine ? "" : " (late: the request had timed out)");
        for (const auto& r : v) {
            uintptr_t p = reinterpret_cast<uintptr_t>(r.get());
            if (!p) continue;
            ReplayMeta m = replay_meta(p);
            std::string state = read_string(p + REPLAY_STATE);
            uintptr_t meta = p + REPLAY_META;
            std::string mode = read_string(meta + SMETA_MODE);
            uint64_t dur_ms = rd<uint64_t>(meta, SMETA_DURATION), views = rd<uint64_t>(meta, SMETA_VIEWS),
                     likes = rd<uint64_t>(meta, SMETA_LIKES);
            std::string id = hrv_field(m.match_id);
            for (char& c : id)
                if (c == ' ') c = '_';
            if (id.empty()) id = "-";
            logf("harvest entry %s map=%s players='%s' vs '%s' room='%s' icon='%s' mode='%s' state=%s live=%d dur=%llu "
                 "views=%llu likes=%llu created=%llu",
                 id.c_str(), hrv_field(m.map).c_str(), hrv_field(m.names[0]).c_str(), hrv_field(m.names[1]).c_str(),
                 hrv_field(m.room).c_str(), hrv_field(m.icon).c_str(), hrv_field(mode).c_str(),
                 state.empty() ? "-" : hrv_field(state).c_str(), state == "running" ? 1 : 0,
                 (unsigned long long)(dur_ms / 1000), (unsigned long long)views, (unsigned long long)likes,
                 (unsigned long long)m.created);
            std::lock_guard<std::mutex> lk(g_hrv.mu);
            if (g_hrv.listed->size() >= kHrvMaxListed) g_hrv.listed->clear();
            (*g_hrv.listed)[m.match_id] = r;
        }
    } catch (...) {
        logf("harvest list answer: exception while reading the entries");
    }
}

// the answer of a fetch (the manager's RequestReplayDataResponse: the file it downloaded, read back)
void harvest_on_data(uint64_t token, const std::string& match_id, const std::vector<unsigned char>& bytes,
                     const NKError* err) {
    try {
        bool mine = harvest_answered(token);
        if (g_dormant || g_live_online) {
            logf("harvest fetch %s: answer ignored (dormant or a live match)", match_id.c_str());
            return;
        }
        std::shared_ptr<Replays::CReplay> keep;
        {
            std::lock_guard<std::mutex> lk(g_hrv.mu);
            auto it = g_hrv.listed->find(match_id);
            if (it != g_hrv.listed->end()) keep = it->second;
        }
        ReplayMeta m = replay_meta(reinterpret_cast<uintptr_t>(keep.get()));
        if (m.match_id.empty()) m.match_id = match_id;  // not listed in this session: no metadata
        write_replay(m, bytes.empty() ? nullptr : bytes.data(), bytes.size(), err != nullptr,
                     "CReplayManager::RequestReplayData (harvest fetch)");
        logf("harvest fetch %s done: bytes=%zu nk_error=%d listed=%d%s", match_id.c_str(), bytes.size(),
             err ? 1 : 0, keep ? 1 : 0, mine ? "" : " (late: the request had timed out)");
    } catch (...) {
        logf("harvest fetch %s: exception while writing", match_id.c_str());
    }
}

bool harvest_begin(uint64_t* token, const std::string& what) {
    std::lock_guard<std::mutex> lk(g_hrv.mu);
    if (g_hrv.outstanding) return false;
    *token = g_hrv.next_token++;
    g_hrv.outstanding = *token;
    g_hrv.outstanding_ns = wall_now_ns();
    g_hrv.outstanding_what = what;
    harvest_mark(kHrvFlagBusy, 0);
    return true;
}

void harvest_issued(uint64_t now) {
    g_hrv.last_request_ns = now;
    HrvSeg* s = g_hrv.seg;
    __atomic_store_n(&s->requests, s->requests + 1, __ATOMIC_RELEASE);
    __atomic_store_n(&s->last_request_wall_ns, now, __ATOMIC_RELEASE);
}

void harvest_abort(uint64_t token) {
    std::lock_guard<std::mutex> lk(g_hrv.mu);
    if (g_hrv.outstanding == token) {
        g_hrv.outstanding = 0;
        harvest_mark(0, kHrvFlagBusy);
    }
}

uint32_t harvest_list(uintptr_t mgr, const HrvCmd& c, const std::string& text, uint64_t now) {
    uint32_t cat = c.category, filt = c.filter ? c.filter : 1;
    if (cat < 1 || cat > 4 || filt > 4 || c.page > kHrvMaxPage) return kHrvBadArg;
    // CReplaySelectScreen::UpdateFilter(category, filter) for the screen's filter (harvest.uf_* evidence)
    HrvFilter f;
    const auto* compat = reinterpret_cast<const std::vector<std::string>*>(
        slid(D_Replays_Settings_compatibleMatchmakingVersions));
    f.versions = *compat;
    if (f.versions.empty()) f.versions.push_back(reinterpret_cast<fn_mm_version_t>(slid(CALL_GetMatchmakingVersionString))());
    f.exists = {"metadata.players.host.name", "metadata.players.guest.name"};
    f.state = "finished";
    f.mode = "";
    f.search = text;  // SelectCategory: filter +0x60 = the search text (every category but UserSearch)
    f.max_age_ms = rd<uint64_t>(slid(D_Replays_Settings_uMaxAgeDefaultMS), 0);
    f.min_live_ms = rd<uint64_t>(slid(D_Replays_Settings_uMinLiveDurationMS), 0);
    f.min_replay_ms = rd<uint64_t>(slid(D_Replays_Settings_uMinReplayDurationMS), 0);
    f.sort = "createdAt";
    f.desc = true;
    f.prestige = -1;
    f.open_id = true;
    switch (cat) {
        case 1:  // Live
            f.state = "running";
            f.max_age_ms = rd<uint64_t>(slid(D_Replays_Settings_uMaxAgeLiveMS), 0);
            break;
        case 2:  // Trending
            f.sort = "metadata.likes";
            f.state = "";
            f.max_age_ms = rd<uint64_t>(slid(D_Replays_Settings_uMaxAgeTrendingMS), 0);
            break;
        case 3:  // Popular
            f.sort = "metadata.likes";
            f.state = "";
            f.max_age_ms = rd<uint64_t>(slid(D_Replays_Settings_uMaxAgePopularMS), 0);
            break;
        case 4: {  // Followed: the profile's followed players (CPlayerProfileV1+0x1018 vector<std::string>)
            f.state = "";
            uintptr_t prof = harvest_profile();
            if (prof) f.players = *reinterpret_cast<const std::vector<std::string>*>(prof + PPROF_FOLLOWED);
            break;
        }
    }
    switch (filt) {
        case 2:  // Prestige
            f.prestige = rd<int64_t>(slid(D_Replays_Settings_iMinPrestige), 0);
            break;
        case 3:  // Assault
            f.mode = "Assault";
            break;
        case 4:  // Long
            f.min_live_ms = rd<uint64_t>(slid(D_Replays_Settings_uMinLongLiveDurationMS), 0);
            f.min_replay_ms = rd<uint64_t>(slid(D_Replays_Settings_uMinLongReplayDurationMS), 0);
            break;
    }
    if (cat == 4 && f.players.empty()) {  // ChangeSubState: an empty list, no request
        logf("harvest list %s/%s page %u: %zu entries (no followed players: nothing requested)", kHrvCategory[cat],
             kHrvFilter[filt], c.page, static_cast<size_t>(0));
        return kHrvOk;
    }
    uint32_t client_limit = rd<uint32_t>(slid(D_Replays_Settings_uReplayLimit), 0);
    uint32_t cap = std::min(kHrvMaxLimit, client_limit ? client_limit : kHrvMaxLimit);
    uint32_t limit = c.limit ? std::min(c.limit, cap) : cap;
    uint32_t offset = c.page * limit;
    std::string hint = kHrvHint[cat];
    uint64_t token = 0;
    char what[96];
    snprintf(what, sizeof what, "list %s/%s page %u", kHrvCategory[cat], kHrvFilter[filt], c.page);
    if (!harvest_begin(&token, what)) return kHrvBusy;
    HrvSearchCb cb = [token, cat, filt, page = c.page](HrvReplays v) { harvest_on_list(token, cat, filt, page, v); };
    logf("harvest list %s/%s page %u requested (limit %u, offset %u, search '%s')", kHrvCategory[cat],
         kHrvFilter[filt], c.page, limit, offset, hrv_field(text).c_str());
    try {
        reinterpret_cast<fn_search_replays_t>(slid(CALL_CReplayManager_SearchReplays))(
            reinterpret_cast<void*>(mgr), &f, &cb, limit, offset, &hint);
    } catch (...) {
        harvest_abort(token);
        throw;
    }
    harvest_issued(now);
    return kHrvOk;
}

uint32_t harvest_fetch(uintptr_t mgr, const std::string& id, uint64_t now) {
    if (id.empty() || id.size() > 64) return kHrvBadArg;
    for (char ch : id)
        if (!(isalnum(static_cast<unsigned char>(ch)) || ch == '-' || ch == '_')) return kHrvBadArg;
    uint64_t token = 0;
    if (!harvest_begin(&token, "fetch " + id)) return kHrvBusy;
    HrvDataCb cb = [token, id](std::vector<unsigned char> bytes, const NKError* err) {
        harvest_on_data(token, id, bytes, err);
    };
    logf("harvest fetch %s requested", id.c_str());
    try {
        reinterpret_cast<fn_request_data_t>(slid(CALL_CReplayManager_RequestReplayData))(
            reinterpret_cast<void*>(mgr), &id, &cb);
    } catch (...) {
        harvest_abort(token);
        throw;
    }
    harvest_issued(now);
    return kHrvOk;
}

// one command (main thread): the refusals first, then the request
uint32_t harvest_exec(const HrvCmd& c, uint64_t now) {
    if (c.kind == 0 || c.kind > kHrvKindMax) return kHrvBadKind;
    if (harvest_refusing()) return kHrvDormant;
    int64_t age = static_cast<int64_t>(now) - static_cast<int64_t>(c.issued_wall_ns);
    if (age < -50000000ll || age > static_cast<int64_t>(kHrvStaleNs)) return kHrvStale;
    size_t tl = strnlen(c.text, kHrvTextLen);
    if (tl >= kHrvTextLen) return kHrvBadArg;  // not NUL-terminated
    std::string text(c.text, tl);
    {
        std::lock_guard<std::mutex> lk(g_hrv.mu);
        if (g_hrv.outstanding) {
            logf("harvest %llu: a request is outstanding (%s)", (unsigned long long)c.seq,
                 g_hrv.outstanding_what.c_str());
            return kHrvBusy;
        }
    }
    if (g_hrv.last_request_ns && now - g_hrv.last_request_ns < kHrvMinGapNs) return kHrvTooSoon;
    const char* why = nullptr;
    uintptr_t mgr = harvest_manager(&why);
    if (!mgr) {
        logf("harvest %llu: not ready: %s", (unsigned long long)c.seq, why);
        return kHrvNotReady;
    }
    // the client's Battles TV settings (Replays::Settings::ReadFromSKU) must be in, and Battles TV enabled
    if (!rd<uint8_t>(slid(D_Replays_Settings_bSettingsInitialised), 0) ||
        !rd<uint8_t>(slid(D_Replays_Settings_bFrontendEnabled), 0)) {
        logf("harvest %llu: not ready: Battles TV settings initialised=%d enabled=%d", (unsigned long long)c.seq,
             rd<uint8_t>(slid(D_Replays_Settings_bSettingsInitialised), 0),
             rd<uint8_t>(slid(D_Replays_Settings_bFrontendEnabled), 0));
        return kHrvNotReady;
    }
    try {
        return c.kind == kHrvList ? harvest_list(mgr, c, text, now) : harvest_fetch(mgr, text, now);
    } catch (...) {
        logf("harvest %llu: exception while issuing the request", (unsigned long long)c.seq);
        return kHrvFailed;
    }
}

void harvest_complete(HrvCmd* slot, uint64_t seq, uint32_t res) {
    HrvSeg* s = g_hrv.seg;
    __atomic_store_n(&slot->result, res, __ATOMIC_RELEASE);
    if (res != kHrvOk) {
        __atomic_store_n(&s->last_error, res, __ATOMIC_RELEASE);
        __atomic_store_n(&s->last_err_seq, seq, __ATOMIC_RELEASE);
        logf("harvest %llu refused: %s", (unsigned long long)seq, harvest_result_name(res));
    }
    __atomic_store_n(&s->done_seq, seq, __ATOMIC_RELEASE);
}

// CFRunLoopTimer callback on the main run loop: heartbeat, the request timeout, then at most one command
void harvest_tick(CFRunLoopTimerRef, void*) {
    HrvSeg* s = g_hrv.seg;
    if (!s) return;
    uint64_t now = wall_now_ns();
    __atomic_store_n(&s->heartbeat_wall_ns, now, __ATOMIC_RELEASE);
    if (g_hrv.first_tick) {
        g_hrv.first_tick = false;
        g_hrv.on_main = pthread_main_np() == 1;
        if (g_hrv.on_main) harvest_mark(kHrvFlagMainThread, 0);
        logf("harvest drain running: main_thread=%d", g_hrv.on_main ? 1 : 0);
    }
    if (harvest_refusing() && !g_hrv.dormant_logged) {
        g_hrv.dormant_logged = true;
        harvest_mark(kHrvFlagDormant, 0);
        logf("harvest off: %s, every further command is refused",
             g_dormant ? "the recorder is dormant" : "a live online match is running");
    }
    {
        std::lock_guard<std::mutex> lk(g_hrv.mu);
        if (g_hrv.outstanding && now - g_hrv.outstanding_ns > kHrvTimeoutNs) {
            logf("harvest %s timed out after %llu s (no answer)", g_hrv.outstanding_what.c_str(),
                 (unsigned long long)(kHrvTimeoutNs / 1000000000ull));
            g_hrv.outstanding = 0;
            harvest_mark(0, kHrvFlagBusy);
        }
    }
    uint64_t done = __atomic_load_n(&s->done_seq, __ATOMIC_ACQUIRE);
    uint64_t want = __atomic_load_n(&s->cmd_seq, __ATOMIC_ACQUIRE);
    if (want <= done) return;
    uint64_t seq = done + 1;
    HrvCmd* slot = &s->cmds[(seq - 1) % kHrvSlots];
    HrvCmd c;
    uint64_t sseq = __atomic_load_n(&slot->seq, __ATOMIC_ACQUIRE);
    memcpy(&c, slot, sizeof c);
    uint32_t crc = static_cast<uint32_t>(crc32(0L, reinterpret_cast<const Bytef*>(&c), kHrvCrcLen));
    if (sseq != seq || c.seq != seq || crc != c.crc) {  // not (completely) visible yet
        if (++g_hrv.torn_ticks < kHrvTornTicks) return;
        g_hrv.torn_ticks = 0;
        harvest_complete(slot, seq, kHrvCorrupt);
        return;
    }
    g_hrv.torn_ticks = 0;
    void* pool = objc_autoreleasePoolPush();
    uint32_t res = g_hrv.on_main ? harvest_exec(c, now) : kHrvNotReady;  // nothing off the main thread
    objc_autoreleasePoolPop(pool);
    if (res == kHrvDormant) harvest_mark(kHrvFlagDormant, 0);
    harvest_complete(slot, seq, res);
}

// recorder_init (feature `harvest`, with `replay`): the segment and the drain timer. Never fatal.
void harvest_open() {
    const char* e = getenv("BTDB_TRACE_HARVEST");
    std::string name = (e && *e) ? e : "btdb_harvest";
    if (name == "off") {
        logf("harvest segment off (BTDB_TRACE_HARVEST=off)");
        return;
    }
    if (name[0] == '/') name.erase(0, 1);
    if (name.empty() || name.size() > 30 || name.find('/') != std::string::npos) {
        logf("harvest segment name '%s' invalid (1-30 characters, no '/'): harvest segment off", name.c_str());
        return;
    }
    std::string shm = "/" + name;
    shm_unlink(shm.c_str());
    int fd = shm_open(shm.c_str(), O_CREAT | O_RDWR, 0600);
    if (fd < 0) {
        logf("harvest shm_open(%s) failed (errno %d): harvest segment off", shm.c_str(), errno);
        return;
    }
    if (ftruncate(fd, static_cast<off_t>(kHrvSize)) != 0) {
        logf("harvest ftruncate failed (errno %d): harvest segment off", errno);
        close(fd);
        shm_unlink(shm.c_str());
        return;
    }
    void* p = mmap(nullptr, kHrvSize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) {
        logf("harvest mmap failed (errno %d): harvest segment off", errno);
        shm_unlink(shm.c_str());
        return;
    }
    HrvSeg* s = static_cast<HrvSeg*>(p);  // zero-filled
    s->version = kHrvVersion;
    s->size = kHrvSize;
    s->pid = static_cast<uint32_t>(getpid());
    s->n_slots = kHrvSlots;
    CFRunLoopTimerRef t = CFRunLoopTimerCreate(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + kHrvTickS, kHrvTickS,
                                               0, 0, &harvest_tick, nullptr);
    if (!t) {
        logf("harvest timer could not be created: harvest segment off");
        munmap(p, kHrvSize);
        shm_unlink(shm.c_str());
        return;
    }
    g_hrv.listed = new std::unordered_map<std::string, std::shared_ptr<Replays::CReplay>>();
    g_hrv.seg = s;
    g_hrv.name = name;
    g_hrv.timer = t;
    CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes);  // fires on the main thread once it runs
    s->flags = kHrvFlagActive;
    uint64_t magic;
    memcpy(&magic, kHrvMagic, 8);
    __atomic_store_n(reinterpret_cast<uint64_t*>(s->magic), magic, __ATOMIC_RELEASE);  // last: readers wait for it
    logf("harvest %s armed (%u-slot command ring, %u bytes, drain every 50 ms on the main run loop)", name.c_str(),
         kHrvSlots, kHrvSize);
}

void harvest_close() {
    if (!g_hrv.seg) return;
    harvest_mark(0, kHrvFlagActive);
    if (g_hrv.timer) CFRunLoopTimerInvalidate(g_hrv.timer);
    shm_unlink(("/" + g_hrv.name).c_str());  // the mapping stays
}

// ---------------------------------------------------------------------------------------------------------------
// hidden game window (btv-hide, BTDB_HIDE; docs/live/BTV_HEADLESS_2026-10-29.md section "Hidden window").
//   none       (default) today's behaviour: nothing is touched
//   policy     [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited] (no Dock icon, no menu bar) as
//              soon as NSApp exists, then [window orderOut:nil] once the game window exists
//              2026-10-29 21:06 run: applied, and the game EXITED within the same second (this game quits when its
//              window goes away); hide_open logs a warning. Kept only for the record.
//   hide       [NSApp hide:nil] once the game window exists
//   offscreen  [window setFrameOrigin:] to (kHideOffX, kHideOffY) once it exists; the window stays ordered in. The
//              window server clamps the origin so a part stays on screen (2026-10-29 21:15: (-12000, -12000) ended at
//              (-1049, -742) for the 1089x770 window, a 40x28 px sliver at the bottom-left); a window whose part on
//              every screen is at most kHideSliverPx wide or tall counts as off screen ("sliver"), and two identical
//              clamped results end the attempts (the clamp does not change by retrying)
//   invisible  the window stays ordered in and visible to AppKit (the game neither quits nor stops drawing) but is
//              never shown: [window setLevel:] to CGWindowLevelForKey(kCGDesktopWindowLevelKey) - 1 (below the
//              desktop picture; kCGDesktopIconWindowLevelKey - 1 if that level does not hold), collection behaviour
//              CanJoinAllSpaces | Stationary | IgnoresCycle, setHidesOnDeactivate:NO, and the offscreen move as well
//              (behind the desktop AND mostly off screen); the line reports the level, the frame, the on-screen part,
//              isVisible and occlusionState (NSWindowOcclusionStateVisible). Should AppKit stop drawRect: for the
//              occluded window, the network pump below takes over (it is not mode-gated)
// All from a CFRunLoopTimer on the main run loop (the AppKit main thread), through the input drain's objc_msgSend
// conventions and its NSApp -> AppDelegate -> glView -> window path. The state is re-checked every second and
// re-applied when the game showed / moved its window again. With a mode other than none, App Nap is held off
// (-[NSProcessInfo beginActivityWithOptions:reason:]) so a hidden process keeps its timers.
// Where the Battles TV answers come from (hide.* evidence): the one IHttpRequestManager (CCurlHttpRequestManager,
// CApp+0xa0, also the NK layer's s_HttpRequestMgr) runs curl on its own thread but calls the requests' callbacks only
// from Process(), and Process() is called only from CApp::DrawView, i.e. inside the frame that drawRect: runs. A
// window AppKit does not draw (ordered out, app hidden) stops the frame and with it every answer. So, with `harvest`
// on, the timer is also the network pump: when CApp+0xfc (++ once per CApp::DrawView) has not moved for
// kHideStallNs, it calls the manager's own Process() itself (the game's network update, separable from the frame:
// no GL, no screen tick, no CApp::StartFrame barrier) every tick (60 Hz) until the game's frame runs again. Never
// while dormant or during a live match: after go_dormant the timer touches neither the windows nor the game.
enum : int { kHideNone = 0, kHidePolicy = 1, kHideHide = 2, kHideOffscreen = 3, kHideInvisible = 4 };
const char* const kHideNames[] = {"none", "policy", "hide", "offscreen", "invisible"};
constexpr int kHideNumModes = static_cast<int>(sizeof kHideNames / sizeof kHideNames[0]);
constexpr double kHideTickS = 1.0 / 60.0;              // the pump's rate = the game's frame rate (drawRect: at vsync)
constexpr uint64_t kHideStallNs = 250000000ull;        // no CApp::DrawView for 250 ms: the game's frame has stalled
constexpr uint64_t kHideCheckNs = 1000000000ull;       // the window state is re-checked every second
constexpr uint64_t kHideGiveUpNs = 300000000000ull;    // no game window after 300 s: failed
constexpr uint32_t kHideMaxReapplyLogs = 20;
constexpr uint32_t kHideMaxAttempts = 10;             // the first application: one attempt per second
constexpr double kHideOffX = -12000.0, kHideOffY = -12000.0;  // asked; the window server clamps it (see above)
constexpr double kHideSliverPx = 64.0;                 // on-screen part at most this wide or tall: off screen
constexpr uint32_t kHideSameResults = 2;               // the same clamped frame twice: no further attempts
constexpr long kHidePolicyProhibited = 2;              // NSApplicationActivationPolicyProhibited
// CGWindowLevelKey (CoreGraphics CGWindowLevel.h): kCGDesktopWindowLevelKey = 2, kCGDesktopIconWindowLevelKey = 18;
// CGWindowLevelForKey is looked up with dlsym (AppKit has CoreGraphics loaded; the dylib does not link it)
constexpr int kHideDesktopLevelKey = 2, kHideDesktopIconLevelKey = 18;
// NSWindowCollectionBehavior: CanJoinAllSpaces 1<<0 | Stationary 1<<4 | IgnoresCycle 1<<6; the bits of the same
// exclusive groups (MoveToActiveSpace 1<<1, Managed 1<<2, Transient 1<<3, ParticipatesInCycle 1<<5, FullScreenPrimary
// 1<<7, FullScreenAuxiliary 1<<8) are cleared first (AppKit raises on a contradictory combination)
constexpr unsigned long kHideBehaviorSet = (1ul << 0) | (1ul << 4) | (1ul << 6);
constexpr unsigned long kHideBehaviorClear = (1ul << 1) | (1ul << 2) | (1ul << 3) | (1ul << 5) | (1ul << 7) | (1ul << 8);
constexpr unsigned long kHideOcclusionVisible = 1ul << 1;  // NSWindowOcclusionStateVisible
constexpr unsigned long long kHideActivity = 0x00FFFFFFull & ~(1ull << 20);  // UserInitiatedAllowingIdleSystemSleep

struct Hide {
    int mode = kHideNone;
    CFRunLoopTimerRef timer = nullptr;
    uint64_t start_ns = 0;
    uint64_t next_check_ns = 0;
    bool policy_set = false;   // policy: setActivationPolicy: done
    bool applied = false;      // the mode's window step done (its line logged)
    bool failed = false;
    bool dormant_seen = false;
    uint32_t attempts = 0;
    uint32_t reapplied = 0;
    id activity = nullptr;     // the App Nap activity token (retained, never released)
    // offscreen / invisible: the last frame setFrameOrigin: left (the clamp) and how often in a row it was the same
    NSRectX last{};
    bool have_last = false;
    uint32_t same = 0;
    // invisible: the window level that held (0 = not chosen yet) and its name
    long level = 0;
    const char* level_name = "";
    // the network pump (harvest only)
    uint32_t frames = 0;
    uint64_t frame_ns = 0;
    bool frames_known = false;
    bool pumping = false;
    bool pump_broken = false;
    uint64_t pumps = 0;
} g_hide;

// main thread: NSApp and, once they exist, the game's NSGLView, its window and its app object (m_pAppClass)
bool hide_find(id* app, id* view, id* win, uintptr_t* capp) {
    static id* p_nsapp = reinterpret_cast<id*>(dlsym(RTLD_DEFAULT, "NSApp"));  // AppKit's global; never created here
    *app = p_nsapp ? *p_nsapp : nullptr;
    *view = *win = nullptr;
    *capp = 0;
    if (!*app) return false;
    id del = msg_id(*app, "delegate");
    if (!del || strcmp(class_of(del), "AppDelegate") != 0) return false;
    id v = responds(del, sel("glView")) ? msg_id(del, "glView") : ivar_id(del, "m_glView");
    if (!v || strcmp(class_of(v), "NSGLView") != 0) return false;
    *view = v;
    *capp = reinterpret_cast<uintptr_t>(ivar_id(v, "m_pAppClass"));
    *win = msg_id(v, "window");
    return *win != nullptr;
}

inline bool hide_bool(id o, const char* s) {
    return o && reinterpret_cast<signed char (*)(id, SEL)>(objc_msgSend)(o, sel(s)) != 0;
}

// App Nap off for the rest of the process (a hidden app's timers would be throttled to seconds)
void hide_hold_activity() {
    if (g_hide.activity) return;
    id pi = msg_id(reinterpret_cast<id>(objc_getClass("NSProcessInfo")), "processInfo");
    SEL s = sel("beginActivityWithOptions:reason:");
    if (!pi || !responds(pi, s)) return;
    id why = reinterpret_cast<id>(const_cast<void*>(static_cast<const void*>(
        CFSTR("btdb recorder: hidden window (BTDB_HIDE), the Battles TV harvest keeps running"))));
    id tok = reinterpret_cast<id (*)(id, SEL, unsigned long long, id)>(objc_msgSend)(pi, s, kHideActivity, why);
    if (tok) g_hide.activity = msg_id(tok, "retain");
}

inline NSRectX hide_frame(id win) {
    NSRectX f{};
    reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&f, win, sel("frame"));
    return f;
}

inline bool hide_same(const NSRectX& a, const NSRectX& b) {
    return std::fabs(a.x - b.x) < 1.0 && std::fabs(a.y - b.y) < 1.0 && std::fabs(a.w - b.w) < 1.0 &&
           std::fabs(a.h - b.h) < 1.0;
}

// is frame f off screen? Its part on each NSScreen (Cocoa coordinates, bottom-left origin) must be at most
// kHideSliverPx wide or tall. *part: "on screen WxH px (sliver | none | NOT off screen)" for the largest part. Without
// NSScreen: only the asked origin itself counts.
bool hide_is_off(const NSRectX& f, char* part, size_t n) {
    id screens = msg_id(reinterpret_cast<id>(objc_getClass("NSScreen")), "screens");
    unsigned long count = screens ? reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(screens, sel("count")) : 0;
    if (!count) {
        snprintf(part, n, "on screen unknown (no NSScreen)");
        return std::fabs(f.x - kHideOffX) < 1.0 && std::fabs(f.y - kHideOffY) < 1.0;
    }
    double bw = 0, bh = 0;
    bool sliver = true;
    for (unsigned long i = 0; i < count; ++i) {
        id s = reinterpret_cast<id (*)(id, SEL, unsigned long)>(objc_msgSend)(screens, sel("objectAtIndex:"), i);
        NSRectX r{};
        reinterpret_cast<void (*)(NSRectX*, id, SEL)>(objc_msgSend_stret)(&r, s, sel("frame"));
        double w = std::min(f.x + f.w, r.x + r.w) - std::max(f.x, r.x);
        double h = std::min(f.y + f.h, r.y + r.h) - std::max(f.y, r.y);
        if (w <= 0 || h <= 0) continue;
        if (w > kHideSliverPx && h > kHideSliverPx) sliver = false;
        if (w * h > bw * bh) {
            bw = w;
            bh = h;
        }
    }
    snprintf(part, n, "on screen %.0fx%.0f px (%s)", bw, bh, !sliver ? "NOT off screen" : bw > 0 ? "sliver" : "none");
    return sliver;
}

struct HideMove {
    NSRectX from{}, to{};
    bool moved = false;  // setFrameOrigin: was sent
    bool off = false;    // hide_is_off(to)
    char part[64] = "";
};

// offscreen / invisible: setFrameOrigin:(kHideOffX, kHideOffY) unless the window is off screen already (a clamped
// sliver included) or the same clamped frame came back kHideSameResults times in a row (moving again cannot help).
HideMove hide_move_off(id win) {
    HideMove m;
    m.from = m.to = hide_frame(win);
    m.off = hide_is_off(m.from, m.part, sizeof m.part);
    if (m.off) return m;
    if (g_hide.same >= kHideSameResults && hide_same(m.from, g_hide.last)) return m;
    reinterpret_cast<void (*)(id, SEL, NSPointX)>(objc_msgSend)(win, sel("setFrameOrigin:"), NSPointX{kHideOffX, kHideOffY});
    m.moved = true;
    m.to = hide_frame(win);
    m.off = hide_is_off(m.to, m.part, sizeof m.part);
    g_hide.same = (g_hide.have_last && hide_same(m.to, g_hide.last)) ? g_hide.same + 1 : 1;
    g_hide.last = m.to;
    g_hide.have_last = true;
    return m;
}

// one attempt at the mode's window step (main thread); true when it is in effect. *note: what was done / seen.
bool hide_apply(id app, id win, char* note, size_t n, bool again) {
    long num = reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(win, sel("windowNumber"));
    switch (g_hide.mode) {
        case kHidePolicy: {
            if (!hide_bool(win, "isVisible")) {
                if (!again) snprintf(note, n, "window %ld already not visible", num);
                return true;
            }
            reinterpret_cast<void (*)(id, SEL, id)>(objc_msgSend)(win, sel("orderOut:"), nullptr);
            bool vis = hide_bool(win, "isVisible");
            snprintf(note, n, "window %ld ordered out: visible=%d", num, vis ? 1 : 0);
            return !vis;
        }
        case kHideHide: {
            if (hide_bool(app, "isHidden")) {
                if (!again) snprintf(note, n, "app already hidden (window %ld)", num);
                return true;
            }
            reinterpret_cast<void (*)(id, SEL, id)>(objc_msgSend)(app, sel("hide:"), nullptr);
            bool hid = hide_bool(app, "isHidden");
            snprintf(note, n, "[NSApp hide:nil] window %ld: hidden=%d visible=%d", num, hid ? 1 : 0,
                     hide_bool(win, "isVisible") ? 1 : 0);
            return hid;
        }
        case kHideOffscreen: {
            HideMove m = hide_move_off(win);
            if (!m.moved && m.off) {
                if (!again)
                    snprintf(note, n, "window %ld already off screen at frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d",
                             num, m.to.x, m.to.y, m.to.w, m.to.h, m.part, hide_bool(win, "isVisible") ? 1 : 0);
                return true;
            }
            if (!m.moved) {  // the same clamp twice already: moving again cannot help
                snprintf(note, n, "window %ld stays at the clamped frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d",
                         num, m.to.x, m.to.y, m.to.w, m.to.h, m.part, hide_bool(win, "isVisible") ? 1 : 0);
                return false;
            }
            snprintf(note, n, "window %ld moved from (%.1f, %.1f) to frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d",
                     num, m.from.x, m.from.y, m.to.x, m.to.y, m.to.w, m.to.h, m.part,
                     hide_bool(win, "isVisible") ? 1 : 0);
            return m.off;
        }
        case kHideInvisible: {
            // 1. the level: below the desktop picture (or, if that does not hold, below the desktop icons)
            long cur = reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(win, sel("level"));
            bool changed = false;
            if (!g_hide.level || cur != g_hide.level) {
                using level_fn = int32_t (*)(int32_t);
                static level_fn for_key = reinterpret_cast<level_fn>(dlsym(RTLD_DEFAULT, "CGWindowLevelForKey"));
                if (!for_key) {
                    snprintf(note, n, "window %ld: CGWindowLevelForKey not found (level %ld left as it is)", num, cur);
                    return false;
                }
                const long want[2] = {static_cast<long>(for_key(kHideDesktopLevelKey)) - 1,
                                      static_cast<long>(for_key(kHideDesktopIconLevelKey)) - 1};
                const char* names[2] = {"desktop - 1", "desktop icon - 1"};
                long got = cur;
                for (int i = 0; i < 2; ++i) {
                    if (g_hide.level && want[i] != g_hide.level) continue;  // re-apply: the level that held before
                    reinterpret_cast<void (*)(id, SEL, long)>(objc_msgSend)(win, sel("setLevel:"), want[i]);
                    got = reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(win, sel("level"));
                    if (got == want[i]) {
                        g_hide.level = want[i];
                        g_hide.level_name = names[i];
                        break;
                    }
                }
                if (got != g_hide.level || !g_hide.level) {
                    snprintf(note, n, "window %ld: setLevel: %ld / %ld did not hold (level %ld)", num, want[0],
                             want[1], got);
                    return false;
                }
                changed = true;
            }
            // 2. never in Mission Control / the window cycle, the same on every Space, never hidden on deactivation
            unsigned long beh = reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(win, sel("collectionBehavior"));
            unsigned long want_beh = (beh & ~kHideBehaviorClear) | kHideBehaviorSet;
            if (beh != want_beh) {
                reinterpret_cast<void (*)(id, SEL, unsigned long)>(objc_msgSend)(win, sel("setCollectionBehavior:"),
                                                                                 want_beh);
                beh = reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(win, sel("collectionBehavior"));
                changed = true;
            }
            if (hide_bool(win, "hidesOnDeactivate")) {
                reinterpret_cast<void (*)(id, SEL, signed char)>(objc_msgSend)(win, sel("setHidesOnDeactivate:"), 0);
                changed = true;
            }
            // 3. belt and braces: also (mostly) off screen
            HideMove m = hide_move_off(win);
            if (again && !changed && !m.moved) return true;  // a re-check, all still in place: nothing to log
            unsigned long occ = reinterpret_cast<unsigned long (*)(id, SEL)>(objc_msgSend)(win, sel("occlusionState"));
            snprintf(note, n,
                     "window %ld level %ld (%s), behavior %#lx, frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d, "
                     "occlusion %#lx (visible bit %d)",
                     num, g_hide.level, g_hide.level_name, beh, m.to.x, m.to.y, m.to.w, m.to.h, m.part,
                     hide_bool(win, "isVisible") ? 1 : 0, occ, (occ & kHideOcclusionVisible) ? 1 : 0);
            return true;  // the level held (the off-screen part is reported, not required)
        }
    }
    return true;
}

// the network pump: the game's own HTTP update while its frame has stalled (harvest on, never dormant / live match)
void hide_pump(uintptr_t capp, uint64_t now) {
    if (!g_feat_harvest || !g_hrv.seg || g_hide.pump_broken || !capp || harvest_refusing()) return;
    uint32_t frames = rd<uint32_t>(capp, APP_FRAMES);  // hide.frame_count
    if (!g_hide.frames_known || frames != g_hide.frames) {
        g_hide.frames = frames;
        g_hide.frame_ns = now;
        g_hide.frames_known = true;
        if (g_hide.pumping) {
            g_hide.pumping = false;
            logf("hide pump off: the game's frame runs again (CApp::DrawView %u), %llu pumped updates", frames,
                 (unsigned long long)g_hide.pumps);
        }
        return;
    }
    if (now - g_hide.frame_ns < kHideStallNs || frames == 0) return;  // (0: no frame ran yet, nothing to pump)
    uintptr_t http = rp(capp, APP_HTTP);  // hide.http_store (CApp::LoadContent creates it before the first frame)
    if (!http) return;
    uintptr_t vt = rp(http, 0);
    if (rp(capp, 0) != slid(D_vtable_for_CBloonsTD5Game) + 0x10 ||
        vt != slid(D_vtable_for_CCurlHttpRequestManager) + 0x10 ||
        rd<uintptr_t>(vt, 0x20) != slid(CALL_CCurlHttpRequestManager_Process)) {
        g_hide.pump_broken = true;
        logf("hide pump off: not the verified objects (app vtable %#lx, HTTP manager %#lx vtable %#lx): no pump",
             (unsigned long)unslid(rp(capp, 0)), (unsigned long)http, (unsigned long)unslid(vt));
        return;
    }
    if (!g_hide.pumping) {
        g_hide.pumping = true;
        logf("hide pump on: no CApp::DrawView for %llu ms (frame %u): CCurlHttpRequestManager::Process at 60 Hz",
             (unsigned long long)((now - g_hide.frame_ns) / 1000000ull), frames);
    }
    try {
        reinterpret_cast<void (*)(void*)>(slid(CALL_CCurlHttpRequestManager_Process))(reinterpret_cast<void*>(http));
        ++g_hide.pumps;
    } catch (...) {
        g_hide.pump_broken = true;
        logf("hide pump off: Process raised an exception: no pump");
    }
}

// CFRunLoopTimer callback on the main run loop (common modes)
void hide_tick(CFRunLoopTimerRef, void*) {
    if (g_dormant || g_live_online) {  // dormant rule: no window, no game call (a live private match: none either)
        if (g_dormant && !g_hide.dormant_seen) {
            g_hide.dormant_seen = true;
            if (g_hide.pumping) logf("hide pump off: the recorder is dormant");
            g_hide.pumping = false;
        }
        return;
    }
    if (pthread_main_np() != 1) return;
    uint64_t now = wall_now_ns();
    void* pool = objc_autoreleasePoolPush();
    id app = nullptr, view = nullptr, win = nullptr;
    uintptr_t capp = 0;
    bool have = hide_find(&app, &view, &win, &capp);
    const char* mode = kHideNames[g_hide.mode];
    try {
        if (!g_hide.applied && !g_hide.failed) {
            if (g_hide.mode == kHidePolicy && app && !g_hide.policy_set) {
                SEL s = sel("setActivationPolicy:");
                bool ok = responds(app, s) &&
                          reinterpret_cast<signed char (*)(id, SEL, long)>(objc_msgSend)(app, s, kHidePolicyProhibited);
                g_hide.policy_set = true;
                long pol = responds(app, sel("activationPolicy"))
                               ? reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(app, sel("activationPolicy"))
                               : -1;
                if (!ok) logf("hide policy: failed (setActivationPolicy:Prohibited returned NO, policy now %ld)", pol);
            }
            if (have && now >= g_hide.next_check_ns) {  // one attempt per second until it holds
                char note[512] = "";
                bool ok = hide_apply(app, win, note, sizeof note, false);
                hide_hold_activity();
                ++g_hide.attempts;
                if (ok) {
                    g_hide.applied = true;
                    long pol = responds(app, sel("activationPolicy"))
                                   ? reinterpret_cast<long (*)(id, SEL)>(objc_msgSend)(app, sel("activationPolicy"))
                                   : -1;
                    logf("hide %s: applied (%s; activation policy %ld; App Nap %s)", mode, note, pol,
                         g_hide.activity ? "held off" : "not held off");
                } else if (g_hide.attempts >= kHideMaxAttempts ||
                           (g_hide.mode == kHideOffscreen && g_hide.same >= kHideSameResults)) {
                    // 10 attempts, one per second; offscreen: the same clamped frame twice (retrying cannot change it)
                    g_hide.failed = true;
                    logf("hide %s: failed (%s; after %u attempts)", mode, note, g_hide.attempts);
                }
                g_hide.next_check_ns = now + kHideCheckNs;
            } else if (!have && now - g_hide.start_ns > kHideGiveUpNs) {
                g_hide.failed = true;
                logf("hide %s: failed (no game window after %llu s)", mode,
                     (unsigned long long)(kHideGiveUpNs / 1000000000ull));
            }
        } else if (g_hide.applied && have && now >= g_hide.next_check_ns) {
            g_hide.next_check_ns = now + kHideCheckNs;
            char note[512] = "";
            bool ok = hide_apply(app, win, note, sizeof note, true);
            if (note[0] && g_hide.reapplied < kHideMaxReapplyLogs) {  // the game showed / moved its window again
                ++g_hide.reapplied;
                if (ok)
                    logf("hide %s: applied (re-applied %u: %s)", mode, g_hide.reapplied, note);
                else
                    logf("hide %s: failed (re-applied %u: %s)", mode, g_hide.reapplied, note);
            }
        }
        hide_pump(capp, now);
    } catch (...) {
        g_hide.failed = true;
        logf("hide %s: failed (an exception in the AppKit calls; nothing further is tried)", mode);
    }
    objc_autoreleasePoolPop(pool);
}

// recorder_init: BTDB_HIDE = none (default) | policy | hide | offscreen | invisible. Never fatal.
void hide_open() {
    const char* e = getenv("BTDB_HIDE");
    std::string v = (e && *e) ? e : "none";
    int mode = -1;
    for (int i = 0; i < kHideNumModes; ++i)
        if (v == kHideNames[i]) mode = i;
    if (mode < 0) {
        logf("hide none: failed (BTDB_HIDE '%s' is not none, policy, hide, offscreen or invisible: the window is left as "
             "it is)",
             v.c_str());
        return;
    }
    g_hide.mode = mode;
    if (mode == kHideNone) {  // today's behaviour; a line only when it was asked for explicitly
        if (e && *e) logf("hide none: applied (BTDB_HIDE none: the window is left as it is)");
        return;
    }
    if (mode == kHidePolicy)  // still applied as asked (the record of 2026-10-29 21:06)
        logf("hide policy: warning (this game quits when its window is ordered out: on 2026-10-29 21:06 it exited "
             "within the second of the order-out; use invisible)");
    g_hide.start_ns = wall_now_ns();
    CFRunLoopTimerRef t = CFRunLoopTimerCreate(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + kHideTickS,
                                               kHideTickS, 0, 0, &hide_tick, nullptr);
    if (!t) {
        logf("hide %s: failed (the timer could not be created)", kHideNames[mode]);
        return;
    }
    g_hide.timer = t;
    CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes);  // fires on the main thread once it runs
}

void hide_close() {
    if (g_hide.timer) CFRunLoopTimerInvalidate(g_hide.timer);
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
    if (g_net_hook.installed) {
        write_ptr(g_net_hook.entry, slid(g_net_hook.fn));
        g_net_hook.installed = false;
    }
}

void go_dormant(const char* why) {
    remove_fixed_hooks();
    if (g_gs_hook_installed) {
        write_ptr(VT_CGameScreen__Process, slid(FN_CGameScreen__Process));
        g_gs_hook_installed = false;
    }
    remove_screen_hook();  // btv-memscreen: the DrawView entry is restored like every other hooked entry
    remove_replay_hook();  // replay-dump: so is the DownloadedReplay callback slot
    screen_mark(kScrFlagDormant, kScrFlagActive);
    ui_mark(btdb_ui::kHdrDormant, btdb_ui::kHdrActive);  // ui-tree-dylib: no further walk (ui_on_frame checks)
    ui_remove_overlay_hook();  // ui-tree-2: the overlay callback slot too
    g_dormant = true;
    input_mark(kInpFlagDormant, 0);  // btv-inproc: the drain refuses every command from now on (input_refusing)
    harvest_mark(kHrvFlagDormant, 0);  // btv-headless: so does the harvest drain (harvest_refusing)
    g_match.recording = false;
    g_frame.clear();
    ring_end_match(kRingFlagEnded | kRingFlagDormant);
    out_close();
    logf("DORMANT: %s. All hooked vtable entries restored; nothing is recorded until the game restarts.", why);
}

void end_match(const char* why) {
    if (g_match.recording) {
        logf("match %u ended (%s): ticks slot0=%u slot1=%u net_ticks=%u ring_commits=%llu ring_overflows=%llu",
             g_match.index, why, g_match.tick[0], g_match.tick[1], g_netticks, (unsigned long long)g_ring.commits,
             (unsigned long long)g_ring.overflows);
        ring_end_match(kRingFlagEnded);
        out_close();
    }
    remove_fixed_hooks();
    g_frame.clear();  // a net tick emitted after the last frame belongs to no frame of the next match
    g_match = MatchState();
    g_live_online = false;
#if BTDB_MATCHMAKING_MODE
    g_live_matchmaking = false;
#endif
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
    g_frame.clear();
    g_netticks = 0;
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
        go_dormant(g_matchmaking_ignored
                       ? "live online match detected (not spectating, CGameScreen+0x6c4 set, no skip-connection "
                         "flag). BTDB_TRACE_ALLOW_ONLINE=matchmaking is ignored: this dylib was built without "
                         "-DBTDB_MATCHMAKING_MODE=1 (tools/trace/build.py --matchmaking-mode)"
                       : "live online match detected (not spectating, CGameScreen+0x6c4 set, no skip-connection flag). "
                         "The recorder never runs in online matches; set BTDB_TRACE_ALLOW_ONLINE=private only for a "
                         "private match against your own second account");
        return;
    }
    bool to_file = true;  // the trace file (every match but the matchmaking build's ring-only live match)
#if BTDB_MATCHMAKING_MODE
    // live-armed: the bot's own live online match (the local player is playing slot 0 or 1; spectating and Battles
    // TV replays are never live_online) stays armed with BTDB_TRACE_ALLOW_ONLINE=matchmaking; input is delivered
    bool mm = live_online && g_allow_matchmaking && (local == 0 || local == 1);
    if (mm) {
        to_file = g_online_file;
        logf("match %u: live online matchmaking (opt-in): armed, input allowed, %s", g_match.index,
             to_file ? "ring + trace file (BTDB_TRACE_ONLINE_FILE=1)" : "ring only (no trace file)");
    }
    g_live_matchmaking = mm;
#endif
    g_live_online = live_online;  // a private match: the input drain refuses while it runs (matchmaking: above)
    if (!g_feat_trace) return;    // features without `trace`: the match is classified (the dormant rule), not recorded
    std::string path = to_file ? trace_path(g_match.games[0], spectating) : std::string();
    uintptr_t gw = rd<uintptr_t>(slid(D_CGlobalVariables_pInstance), 0);
    std::string extra = ",\"match\":{\"index\":" + std::to_string(g_match.index) +
                        ",\"local_slot\":" + std::to_string(local) + ",\"spectating\":" + (spectating ? "true" : "false") +
                        ",\"live_online\":" + (live_online ? "true" : "false") + "}";
    std::string js = header_json(extra);
    if (to_file && !out_open(path, js)) {
        logf("cannot open %s: recording disabled for this match", path.c_str());
        return;
    }
    ring_begin_match(js, g_match.index);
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
        const char* what =
            live_online ? "live online private match (BTDB_TRACE_ALLOW_ONLINE=private); read-only recording"
                        : (spectating ? "spectating (both fields are mirrors)" : "offline/local match");
#if BTDB_MATCHMAKING_MODE
        if (mm) what = "live online matchmaking (opt-in)";
#endif
        note(what);
        commit_frame(kRingNoSlot, 0, wall_now_ns());
    }
    install_fixed_hooks();
    if (to_file)
        logf("recording match %u to %s", g_match.index, path.c_str());
    else
        logf("match %u recorded to the ring only (no trace file)%s", g_match.index,
             g_ring.recording ? "" : ": the ring is not recording, nothing is recorded");
}

void hk_gs_process(void* self, const void* gt) {
    fn_process_t orig = g_orig_gs_process;
    if (!g_have_game_thread) {  // CGameScreen::Process runs on the game thread (the net-tick hook checks it)
        g_game_thread = pthread_self();
        g_have_game_thread = true;
    }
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
    uint64_t wall_ns = wall_now_ns();  // v6: right after the original FixedProcess returned, before the snapshot
    uintptr_t c = reinterpret_cast<uintptr_t>(ctrl);
    uintptr_t game = rd<uintptr_t>(c, CTRL_GAME);
    int slot = game == g_match.games[0] ? 0 : (game == g_match.games[1] ? 1 : -1);
    if (slot < 0) return;
    uint32_t tick = g_match.tick[slot]++;
    if (g_every > 1 && (tick % static_cast<uint32_t>(g_every)) != 0) return;
    snapshot(slot, c, game, wall_ns);
}

template <int I>
void hk_fixed_n(void* ctrl, const void* gt) {
    g_fixed_hooks[I].orig(ctrl, gt);
    on_fixed(ctrl);
}

// v6: entered with this = CGameScreen+0x2d8 (the INetworkEventDelegate), from CNetworkGameController::HandleEvent<38>
void hk_nettick(void* delegate, int slot, const void* msg) {
    fn_nettick_t orig = g_net_hook.orig ? g_net_hook.orig : reinterpret_cast<fn_nettick_t>(slid(g_net_hook.fn));
    orig(delegate, slot, msg);
    on_nettick(reinterpret_cast<uintptr_t>(delegate), slot, reinterpret_cast<uintptr_t>(msg), wall_now_ns());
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
    NetHook& n = g_net_hook;
    if (!n.installed) {
        uintptr_t cur = rd<uintptr_t>(slid(n.entry), 0);
        if (cur != slid(n.fn)) {
            logf("net-tick vtable entry %#llx holds %#lx, expected %#lx: net-tick hook skipped",
                 (unsigned long long)n.entry, (unsigned long)unslid(cur), (unsigned long)n.fn);
        } else {
            n.orig = reinterpret_cast<fn_nettick_t>(slid(n.fn));
            n.installed = write_ptr(n.entry, reinterpret_cast<uintptr_t>(&hk_nettick));
        }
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

// BTDB_TRACE_FEATURES: a comma list of trace, ring, screen, input, replay (blanks ignored); unset or empty =
// trace,ring,screen.
// Returns the enabled set as a comma list (fixed order); unknown names are collected in `unknown`.
std::string parse_features(std::string* unknown) {
    const char* e = getenv("BTDB_TRACE_FEATURES");
    if (e && *e) {
        g_feat_trace = g_feat_ring = g_feat_screen = g_feat_input = g_feat_replay = g_feat_harvest = false;
        std::string tok;
        for (const char* p = e;; ++p) {
            if (*p == ',' || *p == 0) {
                if (tok == "trace") g_feat_trace = true;
                else if (tok == "ring") g_feat_ring = true;
                else if (tok == "screen") g_feat_screen = true;
                else if (tok == "input") g_feat_input = true;
                else if (tok == "replay") g_feat_replay = true;
                else if (tok == "harvest") g_feat_harvest = true;
                else if (!tok.empty()) *unknown += (unknown->empty() ? "" : ",") + tok;
                tok.clear();
                if (*p == 0) break;
            } else if (!isspace(static_cast<unsigned char>(*p))) {
                tok.push_back(*p);
            }
        }
    }
    std::string out;
    const std::pair<bool, const char*> all[] = {
        {g_feat_trace, "trace"}, {g_feat_ring, "ring"}, {g_feat_screen, "screen"}, {g_feat_input, "input"},
        {g_feat_replay, "replay"}, {g_feat_harvest, "harvest"}};
    for (const auto& f : all)
        if (f.first) out += (out.empty() ? "" : ",") + std::string(f.second);
    return out.empty() ? "none" : out;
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
#if BTDB_MATCHMAKING_MODE
    // live-armed: the matchmaking build honours =matchmaking (the bot's own live online match, ring only, input)
    g_allow_matchmaking = ao && strcmp(ao, "matchmaking") == 0;
    const char* of = getenv("BTDB_TRACE_ONLINE_FILE");
    g_online_file = of && strcmp(of, "1") == 0;
    g_allow_online = ao && (strcmp(ao, "private") == 0 || g_allow_matchmaking);
#else
    g_allow_online = ao && strcmp(ao, "private") == 0;
    g_matchmaking_ignored = ao && strcmp(ao, "matchmaking") == 0;
#endif
    std::string unknown;
    std::string features = parse_features(&unknown);
    const char* img = _dyld_get_image_name(0);
    logf("recorder loaded into pid %d image %s", getpid(), img ? img : "?");
#if BTDB_MATCHMAKING_MODE
    logf("matchmaking build (BTDB_MATCHMAKING_MODE=1): %s", g_allow_matchmaking
             ? (g_online_file ? "BTDB_TRACE_ALLOW_ONLINE=matchmaking honoured: the bot's own live online match stays "
                                "armed, input allowed, ring + trace file (BTDB_TRACE_ONLINE_FILE=1)"
                              : "BTDB_TRACE_ALLOW_ONLINE=matchmaking honoured: the bot's own live online match stays "
                                "armed, input allowed, ring only")
             : "BTDB_TRACE_ALLOW_ONLINE is not matchmaking: a live online match is handled as in the default build");
#else
    if (g_matchmaking_ignored)
        logf("BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored: this dylib was built without -DBTDB_MATCHMAKING_MODE=1 "
             "(a live online match makes the recorder dormant)");
#endif
    logf("features %s (BTDB_TRACE_FEATURES %s)", features.c_str(), getenv("BTDB_TRACE_FEATURES") ? "set" : "unset");
    if (!unknown.empty()) logf("features: unknown name(s) '%s' ignored", unknown.c_str());
    if (!img || !strstr(img, "BTDB-Steam")) {
        logf("main image is not BTDB-Steam: recorder inactive");
        return;
    }
    if (!check_uuid()) {
        logf("main image UUID differs from the verified 6.24 build: recorder inactive (re-run gen_layout.py)");
        return;
    }
    g_slide = static_cast<uintptr_t>(_dyld_get_image_vmaddr_slide(0));
    // the match detector (CGameScreen::Process): recording needs it, and so do input and replay (the dormant rule
    // must be armed before the first command is ever delivered or the first replay file written)
    if (g_feat_trace || g_feat_input || g_feat_replay || g_feat_harvest) {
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
    }
    g_ok = true;
    if (g_feat_trace) {
        g_out.th = std::thread(writer_loop);
        g_out.th.detach();
    }
    logf("hooks armed: slide=%#lx every=%d zlevel=%d allow_online=%d dir=%s", (unsigned long)g_slide, g_every,
         g_zlevel, g_allow_online, g_dir.c_str());
    if (g_feat_ring) ring_open();
    if (g_feat_screen && screen_open()) {  // btv-memscreen: menus run before any match
        ui_open();                         // ui-tree-dylib: the widget tree rides on the same DrawView hook
        install_screen_hook();
    }
    if (g_feat_input) input_open();                              // btv-inproc
    if (g_feat_replay) install_replay_hook();                    // replay-dump
    if (g_feat_harvest && !g_feat_replay)                        // btv-headless: the fetches use the replay writer
        logf("harvest segment off: the harvest feature needs the replay feature");
    else if (g_feat_harvest)
        harvest_open();
    hide_open();  // btv-hide: BTDB_HIDE (default none: nothing)
}

__attribute__((destructor)) void recorder_fini() {
    if (!g_ok) return;
    out_close();
    ring_close();
    screen_close();
    ui_close();
    input_close();
    harvest_close();
    hide_close();
    logf("recorder unloaded (net ticks off the game thread: %llu)", (unsigned long long)g_net_off_thread);
}

// Declared last, so C++ initialises it after every other global in this file (in-file declaration order).
struct RecorderInit {
    RecorderInit() { recorder_init(); }
} g_recorder_init;

}  // namespace
