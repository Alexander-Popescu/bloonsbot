# Battles TV auto-recorder: unattended recording of real matches (design, 2026-10-25)

User request (verbatim): "you have to make a way for yourself to go on battles tv and record the game automatically",
then: "dont open my game automatically yet but plan a way to do it all on your own". So this design needs **no user
session at all**: every launch, discovery, calibration and recording step is a command the coordinator runs
unattended, and **nothing launches the game until the user explicitly approves** (section 7, the gates).

Goal: a loop that launches BTD Battles 1 (Steam, macOS) with the read-only recorder, walks the menus to Battles TV,
picks a match of a **top-100 leaderboard player** (default rules, long matches; never by medals, user rule
2026-10-25, section 1c), watches it to the end so the trace has a
winner, writes one trace per match under `game_data/traces/battles_tv/`, repeats for N matches or H hours, quits the
game and runs `tools/build_dataset.py` (+ `--check`). The data feed ROADMAP D5 (openings, placements, rush timing
from strong players; `docs/ROADMAP.md:871-893`) and D10 (placements against the pro reference; `docs/ROADMAP.md:909-916`).
Today 3 Battles TV traces exist (`game_data/traces/battles_tv/`: mine, swamp, park, all `_Arena_`), none ended with a
winner (`result.ended = "trace_end"`, `docs/ground_truth/RUNBOOK.md:551-552`), and every match cost the user its full
length at the screen.

Policy this design lives under: Battles TV is recorded read-only (user decision 2026-10-17, `RUNBOOK.md:12-14`); the
recorder enforces the competitive-match rule itself (`RUNBOOK.md:20-24`, `tools/trace/recorder.cpp:1298-1306`);
ban-risk caveats `RUNBOOK.md:26-37` (injected code is detectable; lldb while online is the user's risk to accept).
Agent rules: `docs/AGENT_RULES.md` (no evaluations, unit tests only, single Bash calls). Every branch below is
unit-testable without the game.

---

## 0. What exists today (facts the design is built on)

**Launcher.** `tools/trace/launch_traced.py` starts the game binary directly with `DYLD_INSERT_LIBRARIES` set to the
recorder dylib plus `BTDB_TRACE_DIR / _EVERY / _RING` and `SteamAppId=444640` (`launch_traced.py:90-104, 117-118`).
**No lldb is involved at any point**: `--wait` only waits for the process to exit and lists the new trace files
(`launch_traced.py:125-131`); the "lldb checks can attach with ..." line is a hint, not an action (`:124`).
`--no-recorder` launches without the dylib (`:75, :93`), and the dylib itself does nothing when `BTDB_TRACE_DISABLE`
is set (`recorder.cpp:51, 1451`). If Steam relaunches the game itself the dylib is missing; `recorder.log` then has no
`recorder loaded` line (`RUNBOOK.md:106-109`).

**Recorder.** The dylib swaps vtable data pointers only and never patches code (`recorder.cpp:26-39, 46`). It calls
game code in one place only (since 2026-10-26, section 1g): with the `input` feature on, it calls the game view's
own AppKit input handlers on the main thread, only on a command the auto-recorder issued, only for UI navigation,
and never during a live online match (dormant, or a live private match, refuses every command). It detects a match when `CGameScreen::Process` runs with two `CGame` pointers
(`recorder.cpp:1353-1366`), classifies it from `CGameScreen+0x1070` (local slot, -1 = spectator), `+0x6c4` (online
flag) and `_g_bSkipGameConnection` (`recorder.cpp:1294-1299`; evidence `tools/trace/gen_layout.py:65, 70-71`), goes
dormant for a live online match in which we are a player (`recorder.cpp:1302-1306`), and otherwise opens
`<dir>/battles_tv/btdb_<date>_<time>_<map>_<mode>_m<n>.btrace` for a spectator (`recorder.cpp:1266-1284`). The match
ends for the recorder when the `CGameScreen` or its game objects change ("game objects changed",
`recorder.cpp:1362-1365`), i.e. when the client leaves the game screen, not at the game-over moment. Per frame it
records the game-over flags `over1 / over2` (`CGame+0xe15/+0xe16`, `recorder.cpp:837-838`, `gen_layout.py:77, 503`),
cash / income / lives per slot (`:863-866`), the round (`:880`), the `setup` record with map, side, game mode and the
rule file names (`:785-813`) and, v6, one `nettick` per `CGameNetTickMessage` (`:1181-1208`). The shared-memory ring
mirrors every commit with a 64-byte control block whose flags say `recording / ended / dormant`
(`recorder.cpp:424-426, 550-605`; reader `bloonsim/live/ring.py:76-79, 319-324, 373-379`). `recorder.log` lines:
`recorder loaded`, `hooks armed`, `ring ... armed`, `match N detected: local_slot=... spectating=...`, `recording match N
to ...`, `setup slot ...`, `match N ended (...)`, `DORMANT: ...`, `recorder unloaded` (`recorder.cpp:544, 1255, 1300,
1350, 1463, 1488, 1497`; real sample `game_data/traces/recorder.log`).

**What memory cannot see.** The recorder has no hook outside `CGameScreen`: in the menus nothing is called and the ring
flags are simply "not recording". There is no record of the current screen, the replay list, or the post-match screen
(`bloonsim/live/memstate.py:193-268` lists every recorder gap; none covers menus). The live feed's `open_live` waits up
to `wait_s` for a recording match and otherwise raises (`bloonsim/live/feed.py:663-720`, `ring.py:350-366`).

**Screen layer.** Window capture by `CGWindowListCreateImage` (`bloonsim/screen/backends.py:192-224`) or the
`screencapture` CLI (`:227-249`), the game window found by owner / title hints (`:39, 61-67, 171-172`); the CLI
`python -m bloonsim.screen capture --out shot.png` (`bloonsim/screen/__main__.py:167-179`) and `doctor` for the two
macOS permissions (`:154-164`; Screen Recording and Accessibility, `backends.py:3-6`). Input by `CGEventPost`, refused
unless constructed `armed=True` (`backends.py:256-305`); `DryRunBackend` logs instead (`bloonsim/screen/actuator.py:74-102`).
Template matching: masked NCC, FFT based, multi-scale (`bloonsim/screen/templates.py:1-10, 186-201`); HUD anchors are
sprites of `assets_local/hud` located in a frame (`bloonsim/screen/calibrate.py:188-225`, `layout.py:34-40`). Text: the
game's own bitmap fonts from `assets_local/fonts`, any charset, plus whole-word matching (`bloonsim/screen/readers/text.py:1-7,
134-217`). No OCR library, no OpenCV: the venv holds numpy, pillow, pygame-ce, pytest only
(`.venv/lib/python3.14/site-packages`; `pyproject.toml:14, 17`). The live bot never navigates menus: every session so far
assumed the user starts the match and the tool waits for the recorder (`docs/io/LIVE_CALIBRATION.md:360-393`,
`docs/live/G3_PLAN_2026-10-21.md:631-643`).

**Nothing in the repo knows the Battles TV menu flow.** Grep for `battles tv|spectat` over `bloonsim/ tools/ docs/`
finds only the trace / replay / spectator-mode code; `tools/replay/capture.py` (cache watch + lldb hook on
`CSpectateClient::DigestReplay`) was dropped on 2026-10-18 over anti-cheat concerns (`RUNBOOK.md:433-437`).

**What the game's own assets and binary give us (new).**
* `game_data/Assets/JSON/UILayout/Main Menu/battles_tv_button.json` (sprites `large_button_tab_left`, `battles_tv_icon`,
  `button_tab_shine`, atlas `lobby_screen`; `:14, :40, :62-79`) and `back_button.json` (`back_icon`, atlas
  `lobby_screen`), `play_button.json`, `quick_play_button.json`, `home_button.json`, and the `Battles TV/` folder:
  `battles_tv_ingame_header.json` (`blue_hud_bg` at (0, 36), atlas `in_game_hud`; `:11-14, :24-25`),
  `play_pause_button.json` (`round_button`, `play_icon`, `pause_icon`, atlas `in_game_hud`; `:14-53, :77-93`),
  `fast_forward_button.json`, `home_button.json`, `restart_button.json`, `like_button.json`. The `in_game_hud` sprites
  are already extracted (`assets_local/hud/blue_hud_bg.png, play_icon.png, pause_icon.png, ff_icon.png, home_icon.png,
  restart_icon.png, like_icon.png, icon_views.png, icon_likes.png`); the `lobby_screen` atlas is **not** (only
  `GAMEPLAY_ATLASES`, `tools/extract_assets.py:52-53`): `--all-atlases` dumps every other atlas to
  `assets_local/other/<atlas>/<name>.png` and registers the names in `frame_index` (`extract_assets.py:771-788, 1089`),
  so `Art.frame("battles_tv_icon")` works after one run (`bloonsim/screen/art.py:78-81`).
* The binary copy `game_data/bin/BTDB-Steam` is unstripped. Symbols relevant here (scan of the file): `CScreenManager`
  with `GetTopScreenName()`, `PrintTree()`, `GetScreenListDisplayString(CBaseScreen*, string)`, `Tick(const SGameTime&)`,
  a vtable `__ZTV14CScreenManager` and a constructor `CScreenManager(IBasePointers*)`; the screen classes
  `CMainMenuScreen`, `Replays::CReplaySelectScreen` (the Battles TV list: `SelectCategory(eReplayCategory, bool)`,
  `SelectFilter(eReplayFilter, bool)`, `SearchReplays(CSearchFilter, string)`, `UpdateSearchText`,
  `UpdateListScroller(vector<shared_ptr<CReplay>>)`, `UIListClick(CUIList*, int)`, `OpenReplay`, `OpenReplayWithAd`,
  `EnterPendingReplay`, `ShowSignInPrompt`, `WatchAdForEntryTimedOut`), `CSpectateWaitScreen` (`CSpectateReadyEvent /
  CSpectateFailedEvent`, source `Screens/Generic/Menu/BattlesTV/SpectateWaitScreen.cpp`), `CSpectatorHudScreen`
  (`Play / Pause / Quit / ShowQuitConfirmation`, `CStopSpectatingEvent`, `CSpectatorCatchingUpEvent / CaughtUp`,
  `CPlayerDisconnectedEvent`), `CEndGameScreen`, `CWinScreen`, `CGameOverScreen`, `CDisconnectScreen`, `CAlertScreen`,
  `CConfirmationScreen`, `CTransitionScreen`, `CLoadingScreen`, `CLoginScreen`, `CAlreadyOnlineScreen`. Replay metadata
  (`SMatchMetadata`: map, starting round / money, two players, name first, createdAt, viewers) is documented in
  `docs/ground_truth/REPLAY_FORMAT.md:31-33`. A `badge_rank` string exists; whether the list shows ranks is unknown.
* Live Battles TV replays hide a player's tower and power loadout until first use (6.10;
  `research/strategy/mechanics_tips.md:74`).
* **Leaderboards and per-player replays (binary scan, same file).** `CLeaderboardScreen` (source
  `Screens/Generic/Menu/Leaderboards/LeaderboardScreen.cpp`) with `SetupLeaderboards()`, `FetchLeaderboardData()`,
  `CreateLeaderboardItem(NLeaderboard::SEntry, ...)`, `CreateBandingItem`, `ShowStatsForPlayer(std::string)`,
  `HandleEvent(NLeaderboard::CRanksReceivedEvent*)`, `ShowSignInPrompt()`; `NLeaderboard::EType` (flag names via
  `EType::FlagToString`) and `ESession`; `NLeaderboard::SLeaderboardInfo` with `GetEntryByID(string)` /
  `IsEntryPresent(string)`; the fetch tasks `CFetchTopScoresTask` / `CFetchBandingTask` and NK responses
  `NKResponseLeaderboardTop`, `...Ranks`, `...Banding`. UI strings: `Global`, `Weekly`, `Season`,
  `leaderboard_global_icon`, `leaderboard_friends_icon`, `leaderboard_local_icon`; buttons
  `UILayout/Leaderboards/global_button.json`, `friends_button.json` (atlas `lobby_screen`, `:65-77`) and the main-menu
  `leaderboards_button.json` (`weekly_icon`, atlas `lobby_screen`). No "top 100" string exists; the entry count of
  the Global board is read off the D2 screenshot. A leaderboard row opens a player's stats screen:
  `CPlayerStatsScreen` has `SearchReplays(const Replays::CSearchFilter&, const std::string&)`,
  `ReplaySearchResults(vector<shared_ptr<CReplay>>)`, `GoToReplaysScreen(Replays::CReplaySelectScreenData*)`,
  `RefreshFollowingState()`, `RefitName()`; `CReplaySelectScreenData(string, IScreenData*, eReplayCategory,
  eReplayFilter)`. The Battles TV list itself has categories `BTV_Popular` / `BTV_Recent`, a search (`BTVSearch`,
  `Replays::Session::s_sReplaySearch`, `s_bMatchSearch` for match-ID search, `s_bUserSearchSortByLikes` for a
  user search sorted by likes, `s_sHiddenSearchID`), `BTVFollowPlayer`, `BTVViewMatch`. So the client can list
  **one player's replays** two ways: from their stats screen, or by typing the name into the Battles TV search.
* **Fast forward.** `UILayout/Battles TV/fast_forward_button.json` (`round_button` at scale 0.7 + `ff_icon`, atlas
  `in_game_hud`, `:14-43, :61-77`; `ff_icon.png` is in `assets_local/hud`) and a static speed table
  `(anonymous namespace)::c_FastForwardSpeeds` at 0x100c79e10 in `__DATA` whose contents are set by a global
  constructor (the file bytes are not the values), so the speeds are not readable statically. The multiplier the
  client actually runs at is recorded per frame: `frame.speed` = `CGameScreen+0x1128` and `procmul` = `+0x112c`
  (`recorder.cpp:844-845`, `gen_layout.py:67-68`). Also `SpeedMultiplier` / `SpeedMultiplierRange` strings (rule
  keys of the Speed rulesets, not the spectator control).
* **Player names are not in the trace.** The `setup` record holds map, side, mode, type, difficulty, rule names and
  the two loadouts only (`recorder.cpp:785-813`); the `match` record holds slots, flags, rects, controller vtables
  (`:130-132`). Names exist in memory in `SMatchMetadata` (map, players[2] name first; `REPLAY_FORMAT.md:31-33`),
  which `CGameScreen::EnterSpectateGame` receives by value (its mangled symbol carries `14SMatchMetadata`), at an
  offset inside `CGameScreen` that is unknown today.

---

## 1. Components

The new code lives in one package, `bloonsim/btv/` (CLI `python3 -I tools/venv_run.py . -m bloonsim.btv <cmd>`), plus
small additions to `tools/trace/launch_traced.py` and, for the optional memory route, to the recorder.

### 1a. Launcher (`bloonsim/btv/process.py`, `tools/trace/launch_traced.py`)

* **Posture.** The least intrusive posture that still records is exactly today's: dylib injection, no debugger.
  `launch_traced.py` already does this (`:98, :117`); nothing to detach because nothing attaches. The unattended loop
  must **never** start `lldb_checks.py` or the replay hook (`RUNBOOK.md:31-34`). The `--allow-private-match` flag is
  never passed (a spectator is not dormant anyway, `recorder.cpp:1298-1299`).
* **What changes.** `launch_traced.py` gains a function API, `launch(dir, every, ring, recorder: bool) -> GameProcess`,
  that the CLI `main` calls (today everything is inline in `main`, `:69-132`). `GameProcess` (new, `btv/process.py`)
  wraps the `Popen` (`:117`): `pid`, `alive()` (`poll()`), `quit(grace_s=10)` = SIGTERM then SIGKILL (the dylib's
  destructor flushes the file and unlinks the ring on a clean exit, `recorder.cpp:1493-1498`), and a `RecorderLog`
  tailer over `<dir>/recorder.log` that yields typed events from the lines quoted in section 0 (`loaded`, `armed`,
  `ring_armed`, `match_detected{index, local_slot, spectating, online_flag}`, `recording{path}`, `setup{slot, map, mode,
  rules}`, `ended{index}`, `dormant`, `unloaded`). The loop asserts `loaded` + `armed` within 20 s of launch, else it
  quits and reports "recorder missing (Steam relaunch?)" (`RUNBOOK.md:106-109`).
* **Dry-run launch** (since 2026-10-26, section 1g) = `launch(..., recorder=True, features="screen,input")`: the dylib
  is loaded so that it can deliver the menu clicks in-process, but without the `trace` feature there is no trace file,
  no ring and no FixedProcess hook, so a dry run still cannot record anything. (Before 1g: `recorder=False`, no dylib
  at all; that posture stays for everyone else, `--no-recorder`.) Armed runs launch with `trace,ring,screen,input`.
* **Preconditions checked before launching** (all read-only): Steam running (`pgrep`-free: `GameProcess.steam_running()`
  lists processes through `ps` once; without Steam the Steam API does not initialise, `launch_traced.py:7-8`); the dylib
  built (`:94-96`; every posture needs it now); `python -m bloonsim.screen doctor` says Screen Recording is granted
  (window capture; Accessibility is not needed any more, 1g); the stop file absent (section 1f); no other `BTDB-Steam`
  process (one game at a time, `RUNBOOK.md:357`).

### 1b. Navigator (`bloonsim/btv/screenstate.py`, `clickmap.py`, `navigator.py`)

**Screen states** (named; the detector returns one of them or `UNKNOWN`):

| state | how it is recognised (screen route, section 1b.2) | memory route (1b.3) |
|---|---|---|
| `MAIN_MENU` | `battles_tv_icon` + `play_button` sprites found | top screen `CMainMenuScreen` |
| `LEADERBOARD` | `leaderboard_global_icon|leaderboard_friends_icon` tabs + `leaderboard_header` + `back_icon`; rows of `CLeaderboardUIListItem` | `CLeaderboardScreen` |
| `PLAYER_STATS` | the player name header (`RefitName`), the badge list, a replays / "view matches" button (`BTVViewMatch` word) | `CPlayerStatsScreen` |
| `REPLAY_LIST` | `back_icon` found, no field art, list rows (band structure), the `BTV_Popular` / `BTV_Recent` category tabs and the search field | `Replays::CReplaySelectScreen` |
| `SPECTATE_WAIT` | spinner / `back_icon` only; no `blue_hud_bg` | `CSpectateWaitScreen` |
| `SPECTATING` | `blue_hud_bg` at the top + `play_icon|pause_icon` + a map side located by `calibrate_fields` | `CSpectatorHudScreen` (and the ring says `recording`) |
| `END_GAME` | `winner_banner|loser_banner|defeat_text_*|victory_text_*` sprites (`assets_local/hud`) | `CEndGameScreen` / `CWinScreen` / `CGameOverScreen` |
| `POPUP` | `close_button` / `ok_button_*` / `confirmation_popup` sprite over any state | `CAlertScreen` / `CConfirmationScreen` / `CGenericInfoScreen` |
| `NEWS` | the "BATTLES NEWS" panel the client opens by itself ~3 s after the main menu appears (dry run 0, 2026-10-26): `news_title_banner_mid|news_title_banner_end` (`UILayout/Notifications/notification_title`) + `back_icon` + the title word "BATTLES NEWS" (`oetztype_30_black_stroke`), overlay priority like `POPUP`; left with `NEWS.back` (the big BACK button) wherever it appears | (not mapped yet) |
| `DISCONNECT` | `connection_broken_icon` | `CDisconnectScreen` |
| `LOADING` | `loading_spinner` / `CTransitionScreen` art | `CLoadingScreen` / `CTransitionScreen` |
| `LOGIN` | sign-in prompt art | `CLoginScreen` / `ShowSignInPrompt` |

**1b.1 Click map.** `screen_calibration/btv/click_map.json`: `{state: {button: {"x", "y", "w", "h", "template",
"score", "frame_size", "window"}}}` in **window points** (frame px divided by the capture scale, `backends.py:222-224`,
as `FrameGeometry.with_window` does for the HUD). Buttons needed: `MAIN_MENU.battles_tv`, `MAIN_MENU.leaderboards`,
`LEADERBOARD.tab[global|weekly|friends|local]`, `LEADERBOARD.row[i]`, `LEADERBOARD.scroll_down` (the list area for a
drag), `LEADERBOARD.back`, `PLAYER_STATS.replays`, `PLAYER_STATS.back`, `REPLAY_LIST.row[i]`, `REPLAY_LIST.back`,
`REPLAY_LIST.category[popular|recent]`, `REPLAY_LIST.search_field` (+ the keyboard `return`, `backends.py:35`),
`SPECTATING.home` (= quit spectating; its confirmation `POPUP.yes`), `SPECTATING.fast_forward`, `END_GAME.home|continue`,
`POPUP.ok|close`, `DISCONNECT.ok`, `NEWS.back` (discovered in dry run phase 0 on the news frames). The map is **discovered
automatically** (section 2), written for review, and loaded read-only by the navigator; the navigator refuses to run
if the window size differs from `frame_size` (same rule as `run.py:124` / `__main__.py:194-197`).

**1b.2 Detector, screen route (always available).** One screenshot (`QuartzCapture.grab`, `backends.py:198-224`),
then masked NCC of each state's template set with `templates.locate_multiscale` (`templates.py:190-201`) at scales
0.8-1.25 (the client scales UI with the window; `calibrate.py:68` uses the same set for anchors); a sprite counts as
found at score >= 0.6 (`layout.py:40`). The state is the one whose mandatory templates are all found; ties and nothing
found -> `UNKNOWN`. In `SPECTATING` the detector also runs `calibrate_fields` for the map read from the ring's `setup`
record (`calibrate.py:155-178`) so the field geometry is known (not needed for recording; it is the sanity check that we
are watching a match). Words (e.g. "Battles TV", "Back", "Watch") are read with `TextReader.match_word` on the game
fonts (`text.py:195-217`) as a second vote where a template is ambiguous. Templates: `assets_local/hud/*` today plus
`assets_local/other/lobby_screen/*` and the Battles TV list atlas after the one-off `extract_assets.py --all-atlases`
run (section 2, step D0). Latency is irrelevant here (one detection per 0.5-1 s).

**1b.3 Detector, memory route (preferred when it lands; optional).** The recorder does not call `GetTopScreenName()`
(its hooks only read; the one call into game code is the input handlers of 1g), but it can *read* what that function
reads. Branch `btv-memscreen`
(section 4) adds to `gen_layout.py` EVIDENCE rows for (a) the `CScreenManager` instance (reachable from the
`IBasePointers` the constructor takes, `__ZN14CScreenManagerC1EP13IBasePointers`, or the same global the recorder
already uses for `CGlobalVariables`, `recorder.cpp:1309`), (b) the offset of its top-screen pointer / screen list, and
(c) whether `CScreenManager::Tick` is a virtual in `__ZTV14CScreenManager`. If (c) holds, the recorder swaps that vtable
data pointer exactly like the `FixedProcess` hooks (`recorder.cpp:1396-1409`), and after each `Tick` reads the top
screen's typeinfo name through `vptr[-1]` as `ensure_class` already does (`recorder.cpp:712-719`) and writes
`{seq, wall_ns, name}` into a second tiny shared-memory segment `/btdb_screen` (4 KiB; same seq-odd/even protocol as
the ring, `recorder.cpp:412-415`). `bloonsim/btv/memscreen.py` reads it (`ring.py:136-139` shows the `_posixshmem`
pattern). The navigator then takes the memory name first and the screen vote second; a disagreement is logged and the
*screen* wins for clicking (a wrong click on the wrong screen is the risk; a wrong label is not). If (c) does not hold
there is no safe hook and the route is dropped: the design works with 1b.2 alone.

What memory **does** give without any change, once a replay is open: ring flags `recording / ended / dormant`
(`ring.py:77-79`), the header's `match.spectating` (`recorder.cpp:1311`), the `setup` record (map, mode, rule files;
`:785-813`), `frame.over1 / over2`, lives and round per slot, `nettick` pings. These drive the watch loop (1d).

**1b.4 Navigator.** A table-driven state machine `Navigator(detector, clickmap, backend, log)` with transitions
`MAIN_MENU --click leaderboards--> LEADERBOARD --read rows, scroll--> back --> MAIN_MENU` (once per session, step A of
1c), then per match `MAIN_MENU --click battles_tv--> REPLAY_LIST --search name / pick--> SPECTATE_WAIT --wait-->
SPECTATING --watch--> END_GAME --click home--> MAIN_MENU` (or, route B2, `LEADERBOARD --row--> PLAYER_STATS --replays-->
REPLAY_LIST`). Every click: detect state, assert it is the expected one, assert the target is inside that state's
click map **and not inside any denylisted region** (every match of `play_button`, `quick_play_button`, `join_battle_button`,
`create_battle_button`, `arena_button*`, `assault_mode_button*` templates from `UILayout/Main Menu/`), click once,
wait 0.3 s, re-detect; a transition that does not happen after 3 tries -> `back/escape` once -> `UNKNOWN` handling.
`UNKNOWN`: screenshot, no further clicks, back once, re-detect; still unknown -> quit the game (section 1d). Popups
(`POPUP`) are dismissed with their `ok|close` button only if the popup contains no "buy / purchase / watch ad" word
(`match_word` on `TextReader`); otherwise treat as `UNKNOWN`. The backend is `DryRunBackend` in every dry run
(`actuator.py:74-102`); the armed backend is constructed in one place only (as `run.py:84-91` does for the bot) and
only after the gates of section 7. Since 2026-10-26 it is `inproc.InProcBackend` (section 1g: input delivered inside
the game process); the auto-recorder never constructs `QuartzBackend` (global events) any more.

### 1c. Match picker (`bloonsim/btv/picker.py`): top-100 leaderboard players only

User rule (2026-10-25): "pro placements should only come from T100 players ... medals dont have to do with ranked.
there are leaderboards". So the picker selects by **leaderboard rank**, never by medal / badge / prestige art (the
`UILayout/Leaderboards/*_prestige*.json`, `local_*_flag*.json` sprites and `badge_rank` are **not** used anywhere).
Known from the binary (section 0): the leaderboard screen has Global / Weekly (Season) / Friends / Local boards, each
row is a `CLeaderboardUIListItem` built from an `NLeaderboard::SEntry`, a row opens `CPlayerStatsScreen`, and that
screen as well as the Battles TV list can search a player's replays by name. Which board "T100" means is a one-line
config (`leaderboard: global | weekly`, default `global`; the user picks after seeing both in D2).

**Step A: read the top-100 names (once per session, cached).** `MAIN_MENU.leaderboards -> LEADERBOARD`, select the
configured tab, then read the visible rows: rank (digits) and name (the full charset of the `oetztype_*` font the
client uses for names; `assets_local/fonts/` holds the oetztype 20/22/24/30/36/44 variants, `TextReader.read(roi,
font, size, charset)`, `text.py:134-182`; the font and size are fitted once with `best_size`, `:184-193`, on the D2
screenshot). Scroll by dragging the list area (`backends.py:278-285` `move`/`down`/`up`) and re-read until rank 100
is seen or the rows stop changing. Reading from memory instead: `SLeaderboardInfo` holds the entries, but its layout
is unknown and the recorder has no hook there; the screen route is the plan, memory is not. Output
`screen_calibration/btv/t100_<board>_<date>.json`: `[{rank, name, score_text, read_score}]` plus the raw row
screenshots; entries with a read score below 0.7 or a name shorter than 3 glyphs are flagged `uncertain` and still
kept (a search that returns nothing confirms a misread). The cache is refreshed at the start of every session (the
board changes daily / weekly) and never older than 24 h when used.

**Step B: find the matches of those players.** Two routes, tried in this order, both only clicking inside recognised
states:
* **B1 (search):** `REPLAY_LIST.search_field`, type the name (the `QuartzBackend.key` map holds digits and a few
  keys only, `backends.py:33-37`; branch `btv-navigator` adds letters and space to `KEYCODES`, US-ANSI), `return`
  (`UpdateSearchText` / `SearchReplays(CSearchFilter, text)` / `s_bUserSearchSortByLikes` suggest a user search sorted
  by likes); read the result rows (names on both sides, map, viewers) and pick the newest row whose two names include
  the searched one. If the search returns nothing for 3 names in a row, the search is a match-ID search on this
  client (`s_bMatchSearch`) and B1 is disabled for the session.
* **B2 (stats screen):** `LEADERBOARD.row[i] -> PLAYER_STATS` (`ShowStatsForPlayer(name)`), click the replays button
  (`GoToReplaysScreen` -> `REPLAY_LIST` filtered to that player via `CReplaySelectScreenData`), pick the newest row.
  This route needs no typing and no name reading beyond the rank column, so it is preferred when D2 shows the stats
  screen has such a button; it costs two more screens per match.
Rotation: players are visited round-robin from rank 1; a player whose list is empty or already fully recorded (match
rows read on an earlier visit, keyed by the row text) is skipped; the same match (same row text and date) is never
recorded twice.

**Step C: fallback, scan the open list.** If neither B1 nor B2 works on this client, the `REPLAY_LIST` in
`BTV_Popular` / `BTV_Recent` is scrolled and each row's two names are read and matched against the cached set
(exact after case folding, else a Levenshtein distance <= 1 for names of 6+ glyphs); only rows with a T100 name on
either side are opened. Nothing else is ever opened: with no T100 row found in 3 screens of either category the
session ends with "no T100 match available" rather than recording an arbitrary match.

**Acceptance (all routes), post hoc from the trace:** `kind = battles_tv`, `mode/ruleset = Arena/Default` (the
dataset's group; `bloonsim/trace/dataset_tables.py:3-4, 89-90`; rules resolved by `bloonsim/trace/setup.py:71-84`),
`result.ended = "lives"` with a winner (`bloonsim/trace/dataset.py:33, 502`), `final_round >= 12`. Non-default rules
are aborted early: within the first 5 s of `SPECTATING` the ring's `setup` records give the rule files
(`recorder.cpp:785-813`); anything but `Default` (`Speed_Bananza`, `Bananza`, `MegaBoosts`, `SuddenDeath*`, ... in
`game_data/Assets/JSON/GameModeDefinitions/RuleSets/`) -> quit spectating (`SPECTATING.home` -> confirm), next match;
the partial trace is deleted by the session loop (only files it created in this session, by path from the
`recording` log line). "Long matches" cannot be known before watching: the round filter stands. Live replays hide the
loadout until first use (`mechanics_tips.md:74`): if D3 shows empty `setup.towers` for a live spectate
(`recorder.log` `setup slot ... towers=0`, `recorder.cpp:811-813`), recorded replays are preferred over live ones.

**The trace cannot carry the player name** (section 0), so the attribution is a recorder requirement in two parts:
* **Mandatory (no recorder change):** the session log and a sidecar `<trace>.meta.json` next to every trace, written
  by the session loop at the moment the `recording match N to <path>` line appears: `{t100_player, rank, board,
  board_date, opponent (if read), picked_via: B1|B2|C, row_text, replay_kind: live|recorded (if shown), session_id}`.
  `tools/build_dataset.py` ignores sidecars today (it globs `*.btrace`, `build_dataset.py:10-11`); a follow-up adds
  `players[i].name` / `t100_rank` to the match record from the sidecar (`dataset.py:20-22` schema), so D5 / D10 can
  select pro placements by rank.
* **Optional (recorder v7, with `btv-memscreen`):** a `players` record (name per slot) read from the `SMatchMetadata`
  copy inside `CGameScreen` once its offset is proven statically (EVIDENCE row in `gen_layout.py`), emitted with the
  `setup` records (`recorder.cpp:830-831`). It removes the dependence on the screen read; until then the sidecar is
  the attribution.

### 1d. Watch loop (`bloonsim/btv/session.py`, per match)

1. After the pick, wait for the ring to say `recording` (`RingReader.open(wait_s=60)`, `ring.py:350-366`) **and** the
   header `match.spectating == true` (`recorder.cpp:1311`); if the recorder reports `local_slot != -1` (we would be a
   player) the loop stops everything and quits the game: that is the competitive-match guard on our side, on top of
   the recorder's own dormant rule (`recorder.cpp:1302-1306`).
2. Poll the ring at 2 Hz (`FallbackReader` / `RingReader.poll`, `ring.py:387-434`); keep per slot: last tick, lives,
   round, `over1/over2`, wall time of the last new frame.
3. **Match end** = `over1 or over2` set on either slot, or a slot's lives <= 0 (the same approximation the importer
   uses, `memstate.py:115-116`); then wait until the detector shows `END_GAME` (or 60 s), click `home`, and expect the
   ring flag `ended` (set when the client leaves the game screen, `recorder.cpp:1362-1365, 1253-1260`) and the
   `match N ended` log line. The trace is complete when the file stops growing for 3 s after `ended`.
4. **Stall**: no new ring commit for `stall_s` (default 20 s; a paused replay also looks like this) -> screenshot,
   detect: `SPECTATING` with `play_icon` visible means paused -> click play once; `DISCONNECT` -> dismiss, count the
   match as `disconnected`, go home; anything else -> `UNKNOWN` handling.
5. **Crash**: `GameProcess.alive()` false -> log `crash`, wait 10 s, relaunch (the recorder opens a fresh log and ring,
   `recorder.cpp:507, 1455`), continue the session; 3 crashes in a row end the session.
6. **Hard caps**: `max_match_s` (default 40 min; a default-rules match to round 20+ is ~7-20 min, `RUNBOOK.md:68, 556`)
   -> quit spectating and move on, trace kept (`ended = trace_end`, still useful for openings / placements).
7. **Fast forward (`--ff`, off by default until D3 measures it).** The spectator HUD has a fast-forward button
   (`fast_forward_button.json`, `ff_icon`) and a speed table `c_FastForwardSpeeds` whose values are only readable at
   run time (section 0); the client's actual multiplier is in every frame (`frame.speed`, `recorder.cpp:844`). The
   trace is tick-based: the recorder snapshots **every** fixed tick from inside the slot's `FixedProcess` hook on the
   game thread (`recorder.cpp:1371-1381`), whatever the wall-clock rate, so a faster replay yields the same frames in
   less time and is **fine for the dataset** as long as the game thread keeps up: the snapshot cost is paid per tick
   (serialisation + one memcpy into the ring, `recorder.cpp:573-598, 625-631`; compression is on the writer thread,
   `:359-378`), so at speed k the per-tick budget shrinks from 16.7 ms to 16.7/k ms and the writer's `pending` buffer
   grows if compression lags. Consequences: (a) the ring (64 x 1 MiB, ~0.5 s at 1x, `RUNBOOK.md:88-93`) overruns the
   live reader at k >= 2, which then falls back to the file channel (`ring.py:401-402`, `feed.py:268-272`): the watch
   loop only needs lives / over flags at low rate, so it reads the file channel under `--ff`; (b) a replay can be fast
   forwarded, a **live** spectate cannot (real time; the `catching up` events are the client's own). D3 measures it on
   one replay: `--ff` on, then check the trace has every tick (`bloonsim.trace.diff --info`: increasing ticks, no gaps,
   `RUNBOOK.md:115-119`), `recorder.log`'s `ring_overflows` (`recorder.cpp:1255-1257`), `frame.speed` (the k the
   client used), and a spectator-mode replay of the trace in the sim (`build_dataset.py --validate <id> --max-ticks
   6000`, `RUNBOOK.md:574-575`) with no new divergence. If all four hold, `--ff` becomes the default for recorded
   replays. Throughput numbers: section 8.

### 1e. Session loop (`python -m bloonsim.btv run`)

`run --matches N | --hours H [--min-round 12] [--rules Default] [--board global|weekly] [--route auto|B1|B2|C] [--ff]
[--out game_data/traces] [--log screen_calibration/btv/session_<ts>.jsonl] [--armed]`: preconditions (1a) -> launch ->
step A (read the T100 board, cache) -> for each match: pick (1c), watch, accept/reject, write the sidecar
-> after N useful matches or H hours: go home, quit the game (`GameProcess.quit`), wait for `recorder unloaded`, run
`tools/build_dataset.py` then `--check` (`tools/build_dataset.py:5-7, 97-115`), write a summary (`matches`, useful,
rejected by reason, crashes, stalls, bytes, dataset coverage lines). The log is JSON lines: one row per state
transition / click / detector vote / match event, with the screenshot path of every `UNKNOWN`.

`dryrun --phase 0|1` is the strict no-record mode (section 2 and 7): `--phase 0` launches the dylib with
`screen,input` only (no `trace`: nothing recorded; 1g), screenshots the first screen, runs the detector and the
discovery, quits, **no click at all**; `--phase 1` additionally walks `MAIN_MENU -> REPLAY_LIST -> (screenshot every
category / filter) -> back -> MAIN_MENU`, writes `click_map.json`, quits. Neither phase ever opens a replay; the dylib
is loaded only for the in-process input (1g), never for recording.

`replay-nav <dir>` replays a recorded session's screenshots through the detector and navigator offline (tests and
post-mortems).

### 1f. Safety

* **Never a competitive match**: the navigator clicks only inside the discovered click map of a *recognised* state and
  never inside the denylisted play / matchmaking buttons (1b.4); in `SPECTATING` the only clicks are the spectator
  controls `play/pause` and `home` (1d); the recorder's dormant rule stays untouched (`recorder.cpp:1302-1306`); the
  loop itself quits the game if the header ever says `spectating: false` (1d step 1).
* **Kill switch**: the file `game_data/traces/STOP` (the same file the live bot uses, `bloonsim/live/run.py:19-20,
  428-431`; `bloonsim/live/actuate.py:791-792`): checked before every click and every poll; when present the loop posts
  no further event, and (`--quit-on-stop`, default on) quits the game. Ctrl-C does the same. A run refuses to start
  while the file exists (as `run.py:429-431`).
* **Rate cap**: at most 1 click per second and 60 clicks per match outside the list scrolling; exceeding it disarms
  (mirrors `--max-rate / --max-actions`, `run.py:623-624`).
* **Armed only after the gate**: `--armed` is refused unless `screen_calibration/btv/click_map.json` carries
  `"approved": true` with the user's approval line (section 7); without it only `DryRunBackend` is constructed.

### 1g. In-process input (2026-10-26)

**Why.** Dry run 1 of 2026-10-26 posted its clicks with `CGEventPost` (global HID events, `QuartzBackend`) while the
game window sat behind the user's terminal: the clicks and an escape key went into the terminal. The user's decision:
"dont use generic mouse and stuff just hook into the game process and send IO updates manually like mouse position
changes and clicks". So the auto-recorder never posts a system event any more: its commands are handed to the
recorder dylib inside the game process, which calls the game view's own input handlers. No other window can receive
them, and the Accessibility permission is not needed.

**What the game does with input (static, `game_data/bin/BTDB-Steam`).** `NSGLView : NSOpenGLView` handles
`mouseDown:` (0x1008b9011), `mouseUp:` (0x1008b9155), `mouseDragged:` (0x1008b92a9), `mouseMoved:` (0x1008b933d),
`keyDown:` (0x1008b8bee), `keyUp:` (0x1008b8cf5). Each mouse handler reads only `[event locationInWindow]`, converts
it with the view's own `convertPoint:fromView:nil` override (0x1008b8f4c: super's conversion, then `y = trueHeight - y`,
minus `inputOffset`, a fullscreen scale), divides by `inputScale` and calls the `CInput` at `m_pAppClass+0x18`
(virtual +0x10 down, +0x20 up, +0x18 move / drag; `mouseDown:` dereferences both pointers unchecked). `keyDown:` reads
only the event's characters (one selector of `characters` / `charactersIgnoringModifiers`, not resolved here; the
drain sets both to the same string), requires exactly one character, looks it up in `specialkey_map` (special
keys, CInput +0x40) or types it (+0x30): **a key event without characters is ignored**, so return / escape /
backspace carry AppKit's `\r` / `\x1b` / `\x7f` (not an empty string).

**Segment `/btdb_input`** (`InpSeg` in `recorder.cpp`, mirror `bloonsim/btv/inproc.py`; 4096 bytes, mode 0600, created
by the dylib like `/btdb_screen`, magic `BTDBINP1`, version 1; `BTDB_TRACE_INPUT` renames it, `off` disables it):

| offset | field | writer |
|---|---|---|
| 0 / 8 / 12 | magic, version u32, size u32 | dylib (magic last) |
| 16 | `cmd_seq` u64: the last published command | Python |
| 24 | `done_seq` u64: the last finished command (written after its result) | dylib |
| 32 | `flags` u32: Active 1, Dormant 2, MainThreadKnown 4 | dylib |
| 36 / 40 | `last_error` u32 / `last_err_seq` u64 | dylib |
| 48 | `heartbeat_wall_ns` u64 (`CLOCK_UPTIME_RAW` of every drain tick) | dylib |
| 56 / 60 | `pid` u32 (the game's: a reader checks the segment is this launch's) / `n_slots` u32 = 60 | dylib |
| 128 | 60 commands x 64 bytes: `seq` u64, `kind` u32, `button` u32 (0 left, 1 right), `x`, `y` f32, `keycode` u32, `hold_ms` u32, `chars[16]` (UTF-8), `issued_wall_ns` u64, `result` u32 (0xffffffff pending), `crc` u32 | Python (result: dylib) |

Kinds: MOVE 1 (`mouseMoved:`), DOWN 2, UP 3, CLICK 4 (`mouseMoved:` + `mouseDown:`, then `mouseUp:` `hold_ms` later),
DRAG_MOVE 5 (`mouseDragged:`, while the button is down), KEY_DOWN 6, KEY_UP 7, KEY 8 (down, then up `hold_ms` later).
Results: Ok 0, Stale 1, Dormant 2, NoWindow 3, BadKind 4, Corrupt 5. Command n lives in slot (n-1) % 60; the producer
never runs more than 60 ahead. The `crc` (zlib crc32 of bytes 0..56) replaces any store-order assumption: Python runs
natively on arm64, the game under Rosetta; the drain reads a slot only once its seq and crc match (20 ticks of
mismatch -> Corrupt).

**Main-thread drain.** With the `input` feature the dylib adds a `CFRunLoopTimer` (10 ms, `kCFRunLoopCommonModes`) to
`CFRunLoopGetMain()` at load: its callback runs on the AppKit main thread by construction (the first tick logs
`input drain running: main_thread=1` from `pthread_main_np` and sets MainThreadKnown; a tick off the main thread
delivers nothing). Per tick: heartbeat, then up to 20 commands in order. For each: refuse (result) on a bad kind, when
dormant or while a live online match runs, when `issued_wall_ns` is more than 2 s old (or from the future), or when
there is no `NSApp` delegate of class `AppDelegate` / no `glView` of class `NSGLView` / no window / no `m_pAppClass` or
its `CInput`; otherwise build the `NSEvent` (`+[NSEvent mouseEventWithType:location:modifierFlags:timestamp:
windowNumber:context:eventNumber:clickCount:pressure:]` or `keyEventWithType:...keyCode:`, `windowNumber` from the
window, timestamp `[[NSProcessInfo processInfo] systemUptime]`) and call the view's handler with `objc_msgSend`. The
second half of a CLICK / KEY is delivered by a **later tick** once `hold_ms` (<= 100) has passed, not by sleeping in the
callback: the game's render timer runs on the same main thread, so a sleep would put down and up into one frame.

**Coordinate contract.** `x, y` are points of the capture frame of the game window, top-left origin: the CGWindow
bounds including the title bar, i.e. exactly the click map's window points. The navigator passes them as they are to a
backend with `coords == "window"` (no window origin is added or needed). The dylib converts to the window's base
coordinates, `(x, frame.h - y)` with `frame = [window frame]` (bottom-left origin of the window frame, which is what
`locationInWindow` means; for a titled window the content rect shares that origin), and logs the frame and
`contentRectForFrameRect:` of each new window (`input window ...`) so the first real run can confirm both.

**Postures** (`BTDB_TRACE_FEATURES`, comma list; unset = `trace,ring,screen`, today's behaviour for everyone else):

| command | posture | env |
|---|---|---|
| `dryrun --phase 0` / `--phase 1` | dylib, `screen,input` (nothing recorded) | `DYLD_INSERT_LIBRARIES`, `BTDB_TRACE_DIR/_EVERY/_RING`, `BTDB_TRACE_FEATURES=screen,input` |
| `run --armed` | dylib, `trace,ring,screen,input` | the same with `BTDB_TRACE_FEATURES=trace,ring,screen,input` |
| `launch_traced.py` (default) | dylib, `trace,ring,screen` | unchanged (no `BTDB_TRACE_FEATURES`) |
| `launch_traced.py --no-recorder` | no dylib | unchanged (`BTDB_TRACE_DISABLE=1`) |

`trace` = the file writer + the Process / FixedProcess / net-tick hooks, `ring` = the ring, `screen` = `/btdb_screen` +
the DrawView hook, `input` = `/btdb_input` + the drain. The `CGameScreen::Process` hook (match detection, the dormant
rule) is installed whenever `trace` **or** `input` is on: without `trace` a match is classified (and a live online one
makes the dylib dormant) but nothing is recorded. `recorder.log` adds `features ...`, `input ... armed`, `input drain
running`, `input window ...`, `input <seq> <kind>: ...`, `input <seq> refused: ...`, `input off: ...`
(`bloonsim/btv/process.py` kinds `features`, `input_on`, `input_drain`, `input_window`, `input_cmd`, `input_err`,
`input_off`).

**Safety rules.** Unchanged in front of the backend: `GuardedNavigator` (click policy by name), `GuardedBackend` (stop
file, phase, denylist rectangles, which are window points and are now compared with window points, rate cap), the
navigator's own gate. Added in the dylib: stale (2 s), dormant / live-match refusal (also for a pending release), the
20-commands-per-tick cap, main thread only, and no system event API at all (no `CGEventPost` in the dylib, no
`QuartzBackend` in `bloonsim/btv`). The session binds the backend and the capture to the launched pid after every
launch (`aim` rows) and waits for the segment to be active with a live heartbeat before the first command
(`input_ready` row, `input_wait_s` 60 s): no segment -> human item (exit 4), dormant -> disarmed (exit 5). A refused
or unanswered command ends the session the same way (`input_refused` row). Capture stays Quartz window capture, now
bound to the launched pid; a window is never matched by its title.

**Unverified until a real run** (D2 is to be rerun with this posture): that the timer's thread is the AppKit main
thread on this build (the drain checks `pthread_main_np` and refuses otherwise), that `(x, frame.h - y)` lands where
the click map says (the `input window` line gives frame and content rects; the `input <seq> click` lines give each
point), and that one tick between `mouseDown:` and `mouseUp:` (>= 50 ms) is enough for the game's UI to take a click.

### 1h. Fixed-script mode and the recording loop (2026-10-27 / 28, what actually records today)

The detector-driven navigation of 1b-1e was judged too slow and too complicated by the user after D2
("taking way too long, overcomplicating"). What records today is `python -m bloonsim.btv script`: a fixed list of
steps at window points (`session.RECORD_SCRIPT`), the detector consulted only by `expect` steps (the main menu
after launch; the news panel dismissed at the fixed point `NEWS_BACK` (68, 705); a pop-up by its NO button when
the click map has it, else the iteration ends). Every iteration is one replay: launch with the recorder, Battles TV
(743.8, 592.5), the category radio (`CATEGORY_POINTS`), optionally the search field (`SEARCH_FIELD` (521, 125)
typed through the ring, `SEARCH_BUTTON` (812, 125)) with the iteration's name from `--names FILE` (`--per-name K`
cards per name), `card // 4` page drags up the column gap (`LIST_PAGE_DRAG`, 320 pt: a 400 pt drag scrolled
~500 pt on 2026-10-27), the card click (`LIST_CARDS`), `wait_log match_detected`, three clicks on the spectator
fast-forward (544, 629) = x10, then `wait_quiet`: the trace file unchanged for 15 s means the match is over (the
recorder only writes `ended` when the game leaves the match, which the end screen never does by itself), a
screenshot, quit; the next iteration relaunches. `--every N` passes BTDB_TRACE_EVERY to the launch; `--compact`
runs `tools/build_dataset.py --ingest <trace>` after the quit and deletes the raw trace when it succeeds
(2026-10-28 decision: only placements, upgrades, ability uses and sends are studied, the simulator being verified).
Safety as before: the stop file before every event, the denylist, the rate cap, an own match disarms everything.

Runs so far: 2026-10-27 15:28 one Popular replay (ended at the end screen, user killed it); 23:03 `--matches 8`:
six replays recorded unattended (dreadbloon Assault 648 MB, offside Assault 5 MB, interchange Arena 4.8 GB (41
min), interchange Arena 17 MB, baggage_claim Arena 5 MB, supermonkey Arena 89 MB), two timeouts on an empty third
row (Popular held eight cards). Open: whether the replay keeps running when the game is not the frontmost app;
the search step is untested in the game; the arena tier is not yet known to be in the trace.

---

## 2. Automatic discovery: how the click map is filled without anyone at the screen

Requirement: no screenshots or coordinates from the user. The discovery is a command the coordinator runs after
approval; it writes files for review.

**D0 (offline, no game): sprite dump.** `python3 -I tools/venv_run.py . tools/extract_assets.py --all-atlases` dumps
every non-gameplay atlas to `assets_local/other/<atlas>/` and indexes the names (`extract_assets.py:771-788`). It reads
the Steam install's `Assets` folder read-only (`extract_assets.py:47-48`), which is outside the repo: the coordinator,
not a subagent, runs it (`AGENT_RULES.md:47` "never leave the repo"). Expected result: `battles_tv_icon`, `back_icon`,
`large_button_tab_left` from `lobby_screen`, and the Battles TV list screen's own sprites (atlas name unknown until the
dump; the scene JSONs under `UILayout/Battles TV/` only cover the in-game header). The build-time list of candidate
templates per state is derived from the scene JSONs: for each `UILayout/<folder>/<button>.json`, the `sprite` names of
its actors (`battles_tv_button.json:14, 40`) become that button's templates.

**D1 (`dryrun --phase 0`): main menu.** Launch without the recorder, wait for the window (`find_game_window`,
`backends.py:171`; up to 90 s for the title screen and any login / popup to settle), screenshot every 2 s for 30 s
(the menu animates: `_helicopter.json`, `_fire.json` in `UILayout/Main Menu/`), run the detector on each; locate every
Main Menu button template with `locate_multiscale`; write `click_map.json` (`MAIN_MENU` entries) and
`screen_calibration/btv/dryrun0/<ts>/*.png` with an annotated overlay (reuse `bloonsim/screen/annotate.py`'s drawing).
Quit. If the first screen is `LOGIN`, `POPUP` or `UNKNOWN`, the overlay shows it and the run stops: that is a human
item (section 6).

**D2 (`dryrun --phase 1`): leaderboard, stats screen, list.** Launch without the recorder (dry-run backend first to
print every point, then the armed backend for these menu clicks: this phase is the first time anything is clicked,
and it is gated, section 7). Nothing is recorded (no dylib); no replay is opened. What it must screenshot, in order,
and what each screenshot confirms for section 1c:
1. `MAIN_MENU.leaderboards -> LEADERBOARD`: the board tabs (Global / Weekly / Friends / Local), the row layout, the
   rank and name columns, how many rows one screen shows, and after one drag how the list scrolls (confirms step A's
   geometry; the name font and size are fitted on these rows with `best_size`). Rows are found by the band structure
   of the screenshot (cluster the NCC peaks of the dumped row sprite with `templates.peaks`, `templates.py:204-238`,
   or horizontal gradient bands of equal height).
2. `LEADERBOARD.row[0] -> PLAYER_STATS`: whether a replays / "view matches" button exists (confirms route B2); back.
3. `LEADERBOARD.back -> MAIN_MENU.battles_tv -> REPLAY_LIST`: the `Popular` / `Recent` category tabs, the row layout
   (two names, map, viewers / likes, live or recorded), the search field (confirms the row reader and step C).
4. Search once with the rank-1 name read in step 1: the result rows (confirms B1 is a user search; an empty result or
   a "match ID" prompt means B1 is off). Clear the field.
5. `back -> MAIN_MENU`; quit.
Output: `click_map.json` complete for `MAIN_MENU`, `LEADERBOARD`, `PLAYER_STATS`, `REPLAY_LIST`; the row rectangles
of both lists; `t100_<board>_<date>.json` from step 1 (the first real top-100 read, for review); one screenshot per
state and tab.

**D2 2026-10-27 findings (dry run 1, `screen_calibration/btv/dryrun1/dryrun1_20261027_114707.jsonl`; branch
`btv-dryrun2`).** In-process input is verified: the dylib log shows `input drain running: main_thread=1`, the click
arrived as `input 1 click: window point (1011.8, 646.2) base (1011.8, 123.8)` (the window-point / flipped-base
coordinate contract of 1g) with the 50 ms hold, and the game reacted. The run exposed four seams, fixed with tests:
1. *Relative trace directory.* `--traces game_data/traces` reached the game as a relative `BTDB_TRACE_DIR`, and the
   game's cwd is the app bundle's `Contents/MacOS`, so `recorder.log` (and in an armed run the `.btrace` files)
   landed inside the bundle while the session tailed the repo's copy (no `recorder` rows). Now
   `launch_traced.launch` / `build_env` and `SessionConfig` (traces, stop file) resolve to absolute paths.
2. *No screenshot of what a failed click opened.* The only shot was taken after the recovery escape. A failed
   transition now takes a `transition_failed` screenshot before any recovery key; the `nav_transition_failed` row
   carries its path.
3. *Double escape opened the quit prompt.* The second recovery escape (1.4 s after the first) hit the main menu while
   it was still sliding in and opened "Quit Bloons TD Battles? NO / YES". After a recovery escape the navigator now
   re-detects every `poll_s` for `RECOVER_SETTLE_S` (3 s) and stops at the first known state; only a screen still
   UNKNOWN after that gets a second escape, at most two per recovery (`MAX_RECOVERY_ESCAPES`). A recovery that lands
   on a state (POPUP included) is logged `nav_recovered` with `via: "escape"`, and the caller's POPUP handling decides.
4. *The quit prompt could not be dismissed.* `POPUP.close` is `in_game_hud/close_button` (the HUD's X button, 0.64 on
   the prompt): not on this popup. `POPUP.no` (`in_game_pop_ups/quit_icon`, the crossed hammers left of "NO") already
   existed but discovery learned it on the main menu's identical icon top-left, dimmed behind the prompt (0.91 there,
   0.79 on the NO button). The POPUP buttons now carry a region (`screenstate.POPUP_REGION`, the centred panel) and
   discovery takes the best match inside it: `POPUP.no` = (238.8, 506.6, 51 x 44.5) window points, score 0.79;
   `ok` / `yes` (the tick, which on this prompt QUITS the game) unchanged. The session leaves a popup with
   `close`, else `no`, else `ok` (`Navigator.popup_dismiss_button`, `session.home_button`), and `("POPUP", "no")` is
   in the allowlist and in phase 1's buttons. **The user's `screen_calibration/btv/click_map.json` holds the wrong
   `POPUP.no` (x 16.67, y 112.128: the menu's settings icon) from this run**: delete that entry (or replace it with
   the one above) before the next run; a rediscovery without `--overwrite` keeps the old entry as a conflict.
   (Done 2026-10-27 after the merge: the entry was removed from the local click map, with a note in its `notes`.)
   The detector never reads popup words, so the popup-word gate (`navigator._gate` rule 5) refuses every POPUP
   click; by the coordinator's decision (2026-10-27) `POPUP.no` alone is exempt, like `NEWS.back`, because "NO" is
   always the declining answer and cannot spend, buy, join or quit (`yes` / `ok` / `close` stay behind the gate).
   The Weekly Boards screen that `MAIN_MENU.leaderboards` opens is not a known state yet (it is not the
   `LEADERBOARD` layout the detector expects); the next dry run's `transition_failed` screenshot provides it.

**D3 (first armed session, after the gate): the remaining states.** `SPECTATE_WAIT`, `SPECTATING`, `END_GAME`,
`POPUP` can only be seen by opening a replay, which records (the recorder is on). The first recorded session therefore
runs with `--matches 1 --discover`: it screenshots every new state, fills their click-map entries from the
`in_game_hud` sprites already in `assets_local/hud` (`home_icon`, `play_icon`, `pause_icon`, `winner_banner`,
`loser_banner`, `close_button`, `ok_button_*`), and stops after one match. Its screenshots are reviewed like D2's.

**Hand entry is the fallback, not the plan:** `click_map.json` is plain JSON; if a template is not found the overlay
shows what was found and the coordinator (or the user, if they want to) can type a rectangle. The navigator treats a
hand-entered entry like a discovered one but logs `source: hand`.

---

## 3. Memory facts for screen state: known today, and what one traced session must find

**Known (no change needed):** `CGameScreen+0x1070` local slot, -1 when spectating (`gen_layout.py:65`); `+0x6c4` online
flag (`:70`); `+0x1074` ghost (`:89`); `CGame+0xe15/+0xe16` game-over flags (`:77`, `LAYOUT GAME OVER1/OVER2`, `:503`);
`+0xe17` round ended (`:503`); the ring flags (`recorder.cpp:424-426`); the `setup` record's mode / rules
(`recorder.cpp:779-813`); the match header (`:1310-1312`). `CGameScreen::EnterSpectateGame` = 0x1004c139a and
`CSpectateClient::DigestReplay` = 0x1000ef82a are known entry points (`REPLAY_FORMAT.md:21`). All of these exist only
while a `CGameScreen` is alive, i.e. from `SPECTATE_WAIT`'s end to `END_GAME`.

**Unknown (menu state):** the `CScreenManager` instance address or path, its top-screen / screen-list offsets, and
whether `Tick` is virtual (section 1b.3). **Discovery is static first**: an Opus agent reads the binary copy
(`game_data/bin/BTDB-Steam`, the same file `gen_layout.py` verifies, `gen_layout.py:51-52`) around
`CScreenManager::GetTopScreenName` / `PrintTree` / the constructor, and adds EVIDENCE rows the way every other offset
was added (`gen_layout.py:58-129`: an address, the instruction regex that must match there, the meaning), checked by
`tools/trace/build.py --regen` (`RUNBOOK.md:54-62`). No game run and no lldb is needed for that. **Dynamic
confirmation is the coordinator's**, inside `dryrun --phase 1` (no recorder in the game... which also means no
`/btdb_screen` segment): so the confirmation moves to D3, the first recorded session, where the recorder (v7) writes
the screen names and the session log compares them with the screen detector's votes on every transition. If they
disagree the memory route is disabled by config and the screen route stays. lldb is **not** used in this plan; if the
static route fails, `RUNBOOK.md` section 5's method (`lldb_checks.py --pid`, breakpoints that only read,
`tools/trace/lldb_checks.py:1-12`) could read `GetTopScreenName()`'s return in the **main menu before Battles TV is
opened** (a menu session is still an online session to NK, so `RUNBOOK.md:31-34` applies: the coordinator asks the
user before any attach; it is not in the default path).

---

## 4. Agent briefs (Opus, file-disjoint, 3 h cap each, unit tests only, no game)

Every brief links `docs/AGENT_RULES.md`, repeats its compute and command rules, names this document, and says: never
run the game, `launch_traced.py`, lldb or any `python -m bloonsim.screen capture|doctor|live`; all tests use fakes.
Work in `wt/<branch>`. Merge order: `btv-process`, `btv-screenstate`, `btv-navigator`, `btv-picker`, `btv-session`;
`btv-memscreen` is independent and may land last or be dropped.

| branch | files (new unless noted) | done when |
|---|---|---|
| `btv-process` | `bloonsim/btv/__init__.py`, `bloonsim/btv/process.py`; edit `tools/trace/launch_traced.py` (extract `launch()`; `main` unchanged in behaviour); `tests/btv/test_process.py` | `launch()` builds the same env as today (test: compare with the current `main` on a stub binary path via an env override of `APP_BIN`, a tiny Python script standing in for the game); `GameProcess.quit` escalates SIGTERM -> SIGKILL on the stub; `RecorderLog` parses every line kind from the real `game_data/traces/recorder.log` sample and a synthetic log with `DORMANT:`; `--no-recorder` sets no `DYLD_INSERT_LIBRARIES` and sets `BTDB_TRACE_DISABLE` |
| `btv-screenstate` | `bloonsim/btv/screenstate.py` (detector + discovery), `bloonsim/btv/clickmap.py` (schema, load/save, `approved` flag, window-size check), `bloonsim/btv/templates_index.py` (scene JSON -> sprite names per button, `UILayout/Main Menu`, `UILayout/Battles TV`); `tests/btv/test_screenstate.py`, fixtures: synthetic screenshots composed with pillow from `assets_local/hud` sprites (+ `assets_local/other/lobby_screen/*` when present, skipped otherwise) at 2-3 scales with noise | each state's synthetic screenshot is classified correctly at all scales; a frame with no known sprite is `UNKNOWN`; discovery writes a click map whose centres are within 2 px of the planted positions; the denylist regions are produced for `play_button` etc.; `clickmap.load` refuses a different `frame_size` |
| `btv-navigator` | `bloonsim/btv/navigator.py`; `tests/btv/test_navigator.py` with a `FakeDetector` (scripted state sequence) and `DryRunBackend` | the happy path emits exactly the expected click sequence; a transition that fails 3 times triggers one `back` then `UNKNOWN` handling; a click inside a denylisted region is refused before reaching the backend; the STOP file stops the next click; the armed backend is constructed only with an approved click map (source scan test like `tests/live/test_run.py:4`) |
| `btv-picker` | `bloonsim/btv/picker.py` (leaderboard row reader: rank + name with `TextReader` on the oetztype fonts, scroll-and-merge into the T100 cache file with 24 h expiry; replay-list row reader: two names, map, viewers; name matching: case fold + Levenshtein <= 1 for 6+ glyphs; routes B1 / B2 / C as a strategy object returning "search this name" / "open row i" / "none available"; sidecar `<trace>.meta.json` writer; post-hoc acceptance from a trace / dataset record; early-abort from `setup` rule names via `trace.setup.resolve_mode_ruleset`); `tests/btv/test_picker.py`, fixtures: leaderboard and list rows rendered with the extracted fonts (`render_text`, `text.py:56-83`) over a flat panel | 100 synthetic rows across 5 scrolled screens merge into exactly 100 cached entries with the right ranks; misread names are flagged `uncertain`; a list row with a cached name on either side is selected, one without is not, and with none the result is "none available" (never an arbitrary row); the sidecar holds player, rank, board, route; the three real Battles TV traces are classified `Arena/Default` x2 and `Arena/Speed_Bananza` x1 with `ended = trace_end` (not useful); planted `setup` rule lists for `Default`, `Speed_Bananza`, `SuddenDeath` give accept / abort / abort; no code path reads any medal / badge / prestige sprite (test asserts the template set) |
| `btv-session` | `bloonsim/btv/session.py`, `bloonsim/btv/__main__.py` (`run`, `dryrun`, `replay-nav`); `tests/btv/test_session.py` with fakes for `GameProcess`, `Navigator`, a `RingWriter`-driven ring (`bloonsim/live/ring.py:163-247`, as `tests/live/test_ring.py:76, 104` does) replaying a real Battles TV trace at speed 50 | one fake match: pick -> `recording` -> `over` -> `END_GAME` -> `ended` -> accepted; a stalled ring triggers the stall path; a dead `GameProcess` triggers one relaunch; `--hours` and `--matches` both end the loop; `build_dataset` is invoked once at the end (patched); `dryrun --phase 0` never constructs an input backend and sets `recorder=False`; the JSONL log holds every event |
| `btv-memscreen` (optional) | `tools/trace/gen_layout.py` (EVIDENCE rows for `CScreenManager` and for the `SMatchMetadata` copy inside `CGameScreen`), `tools/trace/recorder.cpp` (`/btdb_screen` segment, `Tick` hook, a `players` record with the two names next to the `setup` records, format v7 note), `bloonsim/btv/memscreen.py`; `tests/btv/test_memscreen.py` with a Python writer mirror; `bloonsim/trace/format.py` + `reader.py` learn the `players` record | `build.py --regen` passes all static checks (the count grows by the new rows); `recorder.cpp` compiles; the reader round-trips names through the segment; the detector merges memory + screen votes with screen winning on conflict; v1-v6 traces still read. If the static search cannot prove `Tick` is virtual or the metadata offset within the cap, the agent reports that and lands only the EVIDENCE it found; nothing else changes |
| `btv-navigator` (addition) | `bloonsim/screen/backends.py` `KEYCODES`: letters, space, `return` for the search field (US-ANSI codes) | typing a name produces the key sequence on `DryRunBackend`; characters outside the map raise before any event |

Report contents (per `AGENT_RULES.md` section 2, adapted): the test that pins each behaviour, what remains open, what
the first dry run must confirm.

---

## 5. Coordinator-run steps (only after the user's explicit approval; the user does nothing at the screen)

All from the repo root. Each step is one command; each writes files for review and stops.

| step | command | needs approval | output to review |
|---|---|---|---|
| S0 permissions | `python3 -I tools/venv_run.py . -m bloonsim.screen doctor` (`--request` shows the system dialogs so the host app is listed; `--all-windows` lists every window by owner and size, never a title) | no (read-only) | Screen Recording `True` (Accessibility is not needed since 1g); else section 6 item 1 |
| D0 sprite dump | `python3 -I tools/venv_run.py . tools/extract_assets.py --all-atlases` | yes (reads the Steam install) | `assets_local/other/lobby_screen/battles_tv_icon.png` exists |
| D1 dry run 0 | `python3 -I tools/venv_run.py . -m bloonsim.btv dryrun --phase 0 --out screen_calibration/btv/dryrun0` | **yes: launches the game** (dylib with `screen,input`: nothing recorded; no clicks) | screenshots + overlay, `click_map.json` (`MAIN_MENU`); `recorder.log` `features screen,input`, `input btdb_input armed`, `input drain running: main_thread=1` |
| D2 dry run 1 (**to be rerun** with 1g: the run of 2026-10-26 used global events) | `python3 -I tools/venv_run.py . -m bloonsim.btv dryrun --phase 1 --out screen_calibration/btv/dryrun1` | **yes: clicks in the menus** (in-process input, dylib with `screen,input`, nothing recorded) | screenshots of the leaderboard (tabs, rows), one stats screen, the list and its categories, one name search; `click_map.json` (`LEADERBOARD`, `PLAYER_STATS`, `REPLAY_LIST`); the first `t100_global_<date>.json`; `recorder.log` `input window ...` (frame vs content rect) and one `input <seq> click: window point ... base ...` per click, to confirm the coordinate contract |
| **GATE** | the user looks at the screenshots and the click map and writes `approved` (section 7) | user | `click_map.json` `"approved": true` |
| D3 first recording | `python3 -I tools/venv_run.py . -m bloonsim.btv run --matches 2 --discover --armed --ff-trial` | **yes: records two matches** (the second with fast forward) | two traces + sidecars, the remaining click-map states, the session log, the `--ff` measurement (ticks complete, `ring_overflows`, `frame.speed`, sim replay), `build_dataset.py --check` lines |
| S4 unattended | `python3 -I tools/venv_run.py . -m bloonsim.btv run --hours 3 --armed` (or `--matches 10`) | yes, per session | traces, log, dataset coverage |

Wall time: D1 ~2 min, D2 ~3 min, D3 one match (~10-25 min), S4 as configured (`RUNBOOK.md:556`: about N x 7 min plus
ingest). Disk: 25-35 MB per default-rules match (`RUNBOOK.md:560-561`). Run S4 when no evaluation is holding the
machine (the ring overruns only under load; the file channel still records, `RUNBOOK.md:91-94`).

---

## 6. What remains impossible without a human, and why

1. **macOS permission grant.** Screen Recording (the window capture) is granted per app in System Settings and
   confirmed through a system dialog (`docs/io/LIVE_CALIBRATION.md:23-39`, `backends.py:3-6`); no command can grant
   it. S0 tells whether it is already granted for the terminal that runs the coordinator. If not, the user clicks
   once. Accessibility is **not** needed any more (since 2026-10-26): the auto-recorder posts no system event, its
   input is delivered inside the game process (section 1g).
2. **Steam running and logged in; the NK account signed in.** The game needs Steam (`launch_traced.py:7-8`); Battles TV
   has a sign-in prompt (`CReplaySelectScreen::ShowSignInPrompt`, `CLoginScreen`). The dry run detects `LOGIN` and stops;
   only the user can enter credentials. Likewise `CAlreadyOnlineScreen` (the account is open elsewhere).
3. **Ads.** `OpenReplayWithAd` / `WatchAdForEntryTimedOut` exist in the binary. If the Steam client gates a replay
   behind an ad or an energy / medallion cost, the navigator does not pay or watch: it treats the popup as `UNKNOWN`
   and stops. Expectation: none on Steam (unverified until D2 / D3). The "BATTLES NEWS" panel the client opens over
   the main menu on every start (dry run 0, 2026-10-26) is not such a popup: it is the state `NEWS`, dismissed with its
   plain back button (`NEWS.back`) at the session start, before each step of the phase-1 walk and in every recovery.
4. **Window placement.** The window must be on one screen, uncovered, at a fixed size (`LIVE_CALIBRATION.md:20-22`).
   The first launch's window is wherever macOS puts it; moving it programmatically needs Automation permission for
   System Events (another human grant). The design tolerates any size (click map in window points, re-discovered when
   the size changes) but not a covered window.
5. **Approvals.** The launch, the first clicks, the first recording and every unattended session are the user's
   decisions (their instruction). The ban risk of injected code is theirs to accept (`RUNBOOK.md:28-30`).
6. **Two one-line choices after D2.** Which board "T100" means (Global or Weekly) and whether route B1, B2 or C is the
   one this client supports are read off the D2 screenshots; the picker then follows the config. No judging of players
   is involved: the leaderboard rank is the only criterion.

Everything else (discovery, calibration, navigation, watching, quitting, dataset build) runs without a human.

---

## 7. Gates (nothing starts before them)

* **Gate 0 (now):** no command of section 5 runs. This document and the branches of section 4 are the only work.
* **Gate 1:** the user approves D1 and D2 (dry runs: the dylib is loaded with `screen,input` only, nothing is
  recorded; D2 clicks in the menus only, in-process, section 1g). D1 can be approved alone (no clicks at all).
* **Gate 2:** the user reviews `screen_calibration/btv/dryrun1/*.png` and `click_map.json`, and approves the click map
  (`"approved": true, "approved_by": "<line>"`); `--armed` is refused without it (section 1f).
* **Gate 3:** the user approves the first recorded match (D3), then unattended sessions (S4). Each session is one
  command the coordinator runs; the user can stop any of them with `touch game_data/traces/STOP`.

---

## 8. Risks and the honest expectation

* **Rules mismatch.** Battles TV matches are Arena with FreePowerups (`RUNBOOK.md:553-554`); the bot's target is
  Assault / Boosts Only. The dataset keeps `Arena/Default` and other groups apart (`dataset_tables.py:3-4`) and nothing
  Assault-shaped comes out of this loop. **Transfers:** tower placements per map / side (same maps, same tower
  behaviour; D10's pro reference), opening sequences and their timing (eco vs farm, first towers), rush timing and sizes
  relative to the sender's income, defender reaction delays (the priors already read by the kill finder,
  `ROADMAP.md:887-890`). **Does not transfer:** power usage patterns (free powerups and the lottery tower,
  `setup.py:139-141`), exact cash curves where the rules differ, anything about Boosts Only boosts. Private Assault
  matches against the user's own second account stay the only source for those (`RUNBOOK.md:553-554`); this loop does
  not replace them.
* **Live replays hide loadouts** until first use (`mechanics_tips.md:74`): the `setup` record may show empty tower lists
  for a live spectate. Checked on D3 (`setup slot` log lines); if so the picker prefers recorded replays.
* **Spectator stream mirrors.** Both fields are mirrors (`RUNBOOK.md:45, 188-190`): cash is a network copy, exact only at
  net ticks; the dataset already accounts for that (`dataset.py:37-39`). Fine for openings and placements; rush *size*
  is exact (sends are messages), rush *affordability* is approximate.
* **No medal-based selection anywhere (user rule).** Medals, badges and prestige / flag art say nothing about ranked
  strength; the picker uses the leaderboard rank only (section 1c) and the `btv-picker` tests assert that no medal or
  badge sprite is in its template set. If the leaderboard cannot be read (login prompt, outage event
  `LeaderboardOutageEvent`, unreadable rows) the session records **nothing** rather than falling back to popularity,
  viewers or badges.
* **Picker dependencies.** Step A depends on reading names with the bitmap-font reader (names in a font whose glyph
  set may lack some characters: those names are flagged `uncertain` and matched by prefix); step B1 depends on the
  search being a user search on this client, B2 on a replays button in the stats screen; C on the Popular / Recent
  lists containing T100 players at all. D2 settles which route exists before anything is recorded. The post-hoc
  filter guarantees the dataset only pools default-rules, finished matches.
* **Throughput (re-derived).** Most Battles TV matches last 5-10 min of real time (user); the three recorded ones
  ran 21 249 / 23 251 / 33 627 ticks = 5.9 / 6.5 / 9.3 min of game time at 60 ticks/s (`docs/io/LIVE_MEMORY.md:231-233`),
  consistent with that. Overhead per match: list / search / pick ~30 s, `SPECTATE_WAIT` + load ~20-40 s, post-match
  screen + home + list reload ~30 s, so about 1.5 min. At 1x: 6.5-11.5 min per match = **5-9 matches per hour**,
  15-27 per 3 h, of which the rules filter keeps most (ranked T100 play is default rules; Bananza / Speed matches are
  aborted within seconds and cost only their overhead). With fast forward at speed k on recorded replays the match
  part shrinks to (5-10)/k min: at k = 2, 4-6.5 min per match = **9-15 per hour**; at k = 4, 2.75-4 min = **15-22 per
  hour**, provided D3's measurement shows the recorder keeps every tick at that k (section 1d step 7); live spectates
  stay at 1x. Ten matches per competitive map over 12 maps (`RUNBOOK.md:548-550`) is then ~120 useful matches: 14-24
  hours at 1x, 6-13 hours at 2x, unattended. The earlier figure of 8-15 matches per 3 hours assumed 10-25 min
  matches and was too low.
* **Detection brittleness.** Template thresholds are set on synthetic composites; the real client may render UI at a
  scale or with effects (shine, flash animations: `yellow_button_flash` timelines in `battles_tv_button.json:92-150`)
  that lower scores. Mitigation: multi-scale search, a mandatory-set per state, the 30 s multi-shot in D1, and the
  rule that `UNKNOWN` never clicks.
* **Ban risk.** Unchanged from today's recording (injected read-only dylib, no debugger); the loop adds synthetic mouse
  events in menus and the spectator HUD, which are indistinguishable from a user's clicks at the OS level but are a
  pattern (regular timing). Keep clicks at human pace (>= 0.3 s apart, randomised 0.3-0.9 s) and sessions to a few
  hours. The user accepts this before Gate 3.
* **Recorder change (v7) is optional.** If `btv-memscreen` cannot prove a safe vtable hook statically, the screen route
  alone carries the design; the loss is only a second vote on the state.
* **Expectation.** After D1-D3 and one 3-hour session at 1x: 15-27 T100 traces with sidecars, most default-rules and
  finished (aborted Bananza / Speed matches cost ~1.5 min each); `--check` shows the first maps with 3+ matches. The
  map mix is whatever the T100 players happened to play; a per-map target needs more sessions, not a map filter (the
  list cannot be filtered by map as far as the symbols show). Ten matches per competitive map needs 6-24 unattended
  hours depending on fast forward (above).
