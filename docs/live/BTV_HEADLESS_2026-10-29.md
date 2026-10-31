# Headless Battles TV harvest (2026-10-29, branch btv-headless)

User decision 2026-10-29: stop clicking through the Battles TV menus. The game launches once and sits at its main menu;
the recorder dylib calls the client's own two request functions (list, download one replay) on command from Python;
the existing replay writer saves the files. No clicks, no screenshots, no request of our own.

Nothing here has run against the game. Static analysis of the 6.24 binary copy only (`game_data/bin/BTDB-Steam`, UUID
6F1F6F1D-...), every address below is a `tools/trace/gen_layout.py` evidence row (`harvest.*`, 135 rows) or a
symbol / string / constant check (27 strings, 2 selector refs, 13 Settings globals, 3 CALLS, 15 functions, the
UpdateFilter jump table); `build.py --regen`: **714/714 static checks passed**, dylib built (x86_64, no
warnings).

## 1. What the client does (static call sequence)

### a. The manager and how it is reached without any screen

* `CBloonsTD5Game::LoadContent` (0x10001d1d4, `this` = r12 -> `[rbp-0x30]`) does `operator new(0x120)` +
  `Replays::CReplayManager::CReplayManager(CBaseFileIO*)` (0x10001d990, the **only** construction in the binary) and
  passes it as the 23rd stack argument of `CGameSystemPointers::CGameSystemPointers(...)` (0x10001dafc), which stores
  it at **gsp+0x278** (0x1000c3dc1; the profile `CPlayerProfileV1*` at gsp+0x1c8, 0x1000c3d19). LoadContent then stores
  that gsp at **CBloonsTD5Game+0x298** (0x10001db0c).
* The app object is the NSGLView's `m_pAppClass` ivar (the path the input drain already uses: NSApp -> AppDelegate ->
  glView). So: `m_pAppClass -> +0x298 -> +0x278` = the client's one `CReplayManager`, reachable from the main menu.
  Every screen reaches the same object: `CReplaySelectScreen::SearchReplays` and `OpenReplay` read `screen+0x1c8`
  (its gsp) `+0x278` (0x1003857ad, 0x10038841b).
* Thread: `-[NSGLView prepareOpenGL]` adds a CFRunLoopTimer to the main run loop (0x1008b87d6, `timerFired` ->
  `setNeedsDisplay:`), `drawRect:` -> `drawView` -> the app's DrawView: **the game's frame runs on the AppKit main
  thread**. The harvest drain is a CFRunLoopTimer on the same run loop, so a request is issued between two frames on
  the thread the game itself issues them from.

### b. The list: `CReplayManager::SearchReplays` @0x100312082

`SearchReplays(this, CSearchFilter const&, std::function<void(vector<shared_ptr<CReplay>>)> const&, unsigned limit,
unsigned offset, std::string const& hint)`.

What the replay select screen does (category button -> `SelectCategory` 0x1003835da / FILTER button ->
`SelectFilter` 0x1003836be -> `UpdateFilter(category, filter)` 0x100387248, then `ChangeSubState` ->
`CReplaySelectScreen::SearchReplays(screen+0x498, hint)` 0x100385504 -> the manager):

* **filter** = the screen's `Replays::CSearchFilter` at screen+0x498 (0xd8 bytes), filled by `UpdateFilter`:

  | off | type | default | category / filter changes | query clause the manager builds |
  |---|---|---|---|---|
  | 0x00 | vector<string> | `Settings::compatibleMatchmakingVersions` (empty: `LegacyNet::GetMatchmakingVersionString()`) | | `metadata.matchmaking_version: (a OR b)` |
  | 0x18 | vector<string> | `metadata.players.host.name`, `metadata.players.guest.name` | | `_exists_: (a AND b)` |
  | 0x30 | string | `finished` | Live `running`; Trending / Popular / Followed `""` | `state:<s>` |
  | 0x48 | string | `""` | filter Assault: `Assault` | `metadata.match_game_mode_string:<s>` |
  | 0x60 | string | the search text (SelectCategory copies screen+0x570 for every category but UserSearch) | | host name / guest name / `matchID` |
  | 0x78 | vector<string> | empty | Followed: the profile's followed players (CPlayerProfileV1+0x1018) | `players: (a OR b)` |
  | 0x90 | u64 | `uMaxAgeDefaultMS` (28 d) | Live `uMaxAgeLiveMS` (30 min), Trending (1 d), Popular (7 d) | `createdAt:>now-age` |
  | 0x98 | u64 | `uMinLiveDurationMS` (60 s) | filter Long: `uMinLongLiveDurationMS` | running: `metadata.duration:>` |
  | 0xa0 | u64 | `uMinReplayDurationMS` (60 s) | filter Long: `uMinLongReplayDurationMS` | finished: `metadata.duration:>` |
  | 0xa8 | i64 | -1 | filter Prestige: `iMinPrestige` (1000) | prestige clause when >= 0 |
  | 0xb0 | bool | 1 | | `(open_id:"")` clause |
  | 0xb8 | string | `createdAt` | Trending / Popular: `metadata.likes` | `sort` option |
  | 0xd0 | bool | 1 | | `desc` (0: `asc`) |

  (defaults are the binary's static values; `Replays::Settings::ReadFromSKU` may override them at run time: the
  dylib reads the globals at request time.)
* **limit** = `Settings::uReplayLimit` (100), **offset** = 0 (the screen never pages; the message's `limit` +0x48 /
  `offset` +0x50 go to the server as-is: `NKJSON::Serialise(NKMessageUtilitySearch)`).
* **hint** = `FlagToString(1, category)` of the screen's convertor = `category_live` / `category_trending` /
  `category_popular` / `category_followed` (the message's `hint` key).
* **callback** = `bind(&ReplaySearchResults, screen)`. The answer: `SearchReplaysResponse` (0x1003148d0) drops it when
  the request id is no longer pending (`CancelRequests`, called by `CReplaySelectScreen::Uninit`), parses each JSON
  match with `ParseReplayJSON` and calls the callback with the `vector<shared_ptr<CReplay>>` (vtable +0x30,
  0x100314b34); an NKError calls it with an empty vector.
* Enums (`Replays::sReplayCategory` / `sReplayFilter` string tables): **category** 1 Live, 2 Trending, 3 Popular,
  4 Followed, 5 MyReplays, 7 UserSearch; **filter** 1 Any, 2 Prestige, 3 Assault, 4 Long (the FILTER button cycles
  these).

### c. One entry (`Replays::CReplay`, ParseReplayJSON 0x100317dca)

`+0x0` matchID, `+0x18` state (`running` / `finished`), `+0x30` SMatchMetadata (`+0x0` map, `+0x18`
match_game_mode_string, `+0x68` room name, `+0x80` room crc, `+0x88` room icon, `+0x110` views, `+0x118` likes,
`+0x158` duration (ms), `+0x160 + 0x68 i` player i name), `+0x260` createdAt (ms), `+0x268` updatedAt, `+0x270`
viewers (u32), `+0x278` vector<string> player ids, `+0x290` the replay bytes (after a download).

### d. The fetch: `CReplayManager::RequestReplayData` @0x100315814

`RequestReplayData(this, std::string const& matchID, std::function<void(vector<u8>, NKError const*)> const&)`:
OpenReplay passes `CReplay+0` and `bind(&DownloadedReplay, screen, _1, _2, replay)` (0x1003884bf). The manager pushes a
request id, builds `NKEndpoints::GetReplayFileUrl(cluster, ..., matchID)` and downloads through its `NKFileClient`;
`RequestReplayDataResponse` (0x100315ee2) reads the file back and calls the callback with the bytes (vtable +0x30,
0x100316215). **The callback is ours to choose: the bytes come to us without the screen and without the
DownloadedReplay hook.** A `running` match has no file (OpenReplay sends it to the spectate wait screen instead).

## 2. What the dylib does (feature `harvest`, needs `replay`)

`tools/trace/recorder.cpp` section "headless Battles TV harvest" (`harvest_*`):

* **Segment** `/btdb_harvest` (`BTDB_TRACE_HARVEST`, "off" = none), 4 KiB, `HrvSeg` / `HrvCmd` (15 slots x 256 bytes:
  seq, kind 1 list / 2 fetch, category, filter, page, limit, text[192], issued_wall_ns, result, crc32 of [0, 232)),
  the input ring's discipline: the producer writes the slot then cmd_seq, the drain reads it only when seq + crc
  match, finishes it with a result, done_seq last; flags ACTIVE / DORMANT / MAIN_THREAD / BUSY, a heartbeat, counters
  of requests and answers.
* **Drain**: CFRunLoopTimer on the main run loop every 50 ms, one command per tick, nothing off the main thread
  (`pthread_main_np`). Refusals in this order: bad kind, **dormant / live match** (`g_dormant || g_live_online`),
  stale (> 10 s), bad text, **busy** (a request outstanding), **too soon** (< 5 s after the last request), not
  ready (no app / manager yet; `Replays::Settings::bSettingsInitialised` or `bFrontendEnabled` clear), bad argument
  (category not 1-4, filter > 4, page > 9, a match id not `[A-Za-z0-9_-]{1,64}`), failed (an exception). Every
  refusal is logged (`harvest <seq> refused: <why>`). An unanswered request is given up after 120 s (`harvest <what>
  timed out after 120 s (no answer)`), so a dropped answer cannot wedge the loop.
* **list**: builds the `CSearchFilter` exactly as `UpdateFilter` (+ the search text as `SelectCategory`), limit =
  min(command limit, `uReplayLimit`, 100), offset = page x limit, hint `category_<name>`, and a `std::function` of
  ours; logs `harvest list <Cat>/<Filter> page N requested (limit L, offset O, search '...')`. The answer logs
  `harvest list <Cat>/<Filter> page N: K entries` and one line per match:
  `harvest entry <id> map=<map> players='<p0>' vs '<p1>' room='<room>' icon='<icon>' mode='<mode>' state=<state>
  live=<0|1> dur=<s> views=<n> likes=<n> created=<ms>` (fields cut to 64 bytes, quotes / newlines blanked), and keeps
  the `shared_ptr<CReplay>` (at most 5000) for the fetch's metadata. Followed with no followed players answers
  `0 entries (no followed players: nothing requested)` without a request, as `ChangeSubState` does.
* **fetch**: `RequestReplayData(matchID, our std::function)`; logs `harvest fetch <id> requested`; the answer goes
  through `write_replay` (the replay hook's writer, factored out of `on_replay`: same `replay <id> bytes=...` /
  `replay saved <path> sha256=...` / `replay skipped: ...` lines, same `<traces>/replays/<id>.btdbreplay` +
  `.meta.json`, meta `hook` = `CReplayManager::RequestReplayData (harvest fetch)`, metadata from the listed CReplay;
  an id not listed in this session gets `match_id` only), then `harvest fetch <id> done: bytes=N nk_error=0|1
  listed=0|1`.
* Answers arriving while dormant / during a live match write nothing (`answer ignored`). `go_dormant` marks the
  segment dormant. The CGameScreen::Process hook (dormant rule) is armed for `harvest` too.
* What it never does: no HTTP of its own (the source has no socket / URL API; a test pins it), no screen object, no
  click, no change to any game object except what the two client functions themselves do (the manager's request-id
  list and counter).

ABI notes: the game links the system `libc++.1.dylib` (otool -L) like the dylib, so `std::string`,
`std::vector<std::string>`, `std::shared_ptr` and `std::function` are the same types (sizes static_asserted; the
game calls a std::function's `operator()` at vtable +0x30, the libc++ `__base` layout). The game imports
`operator new` / `delete` (no override), so freeing the game-allocated vectors / CReplays from the dylib is safe.

## 3. Python (`bloonsim/btv/harvest.py`, `python -m bloonsim.btv harvest`)

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest [--lists popular,trending] [--pages 1] [--limit 0]
    [--search NAME] [--pace-s 25] [--list-pace-s 10] [--max-fetches N] [--rooms pro|WORDS] [--include-live] [--dry]
    [--ready-wait-s 240] [--traces game_data/traces] [--stop-file F] [--log L.jsonl] [--quiet]
```

* Launch: `process.launch(dir=traces, recorder=True, features="replay,harvest")` (**no `screen`, no `input`**: the
  request path finds the app itself and nothing is clicked; `replay` arms the writer and the dormant rule). Waits for
  the recorder's `loaded` + `hooks armed`, `replay hook armed`, `harvest btdb_harvest armed`; attaches the segment
  (pid checked).
* For each `category[/filter]` of `--lists`: list pages 0..`--pages`-1 (stops at a short page), `--list-pace-s`
  between list requests; `not ready` is retried every 5 s up to `--ready-wait-s` (the game loading / signing in),
  `too soon` / `busy` retried.
* Candidates: every new id, skipping running matches (`live=1`, unless `--include-live`), ids already under
  `<traces>/replays/` (`<id>.btdbreplay` or `<id>_*.btdbreplay`), and with `--rooms` entries whose room / icon holds
  none of the words (`pro` = `session.PRO_ROOM_WORDS`; entries without a room are kept).
* Fetch each at `--pace-s` (default 25 s, floor 6 s), wait for `harvest fetch <id> done` (timeout 130 s, logged,
  continue), record the `replay saved` path or the `replay skipped` reason. `--dry` lists only.
* The stop file (`<traces>/STOP`) is checked before every command and while waiting; the game is quit at the end, on
  the stop file, after `--max-fetches`, or on an error. JSONL rows: launched, recorder (every harvest / replay_saved
  / replay_skip / dormant line), refused, list, skip, candidates, fetch, list_timeout, stop, error, quit, summary.
* Exit codes: 0 done (also after the stop file), 1 failed (recorder / segment not armed, dormant, the game exited),
  2 usage, 3 refused (preconditions: binary, dylib built, Steam, no other game, no stop file).

Tests (offline): `tests/btv/test_harvest.py` (15: segment layout = recorder.cpp static_asserts, the drain's rules
from its source, every `harvest` log format typed, a real shm round trip with the pace rules, refusals, the loop
against a fake game: dry, paced fetches with the room filter and the cap, fetch timeouts, stop file / unarmed
segment, not-ready retries, the CLI). `tests/btv` + `tests/trace` + `tests/replay`: 594 passed, 6 skipped.

## 4. Verified statically vs only by the run

Statically verified: the manager object and its path from the app (one construction, two stores), the main-thread
frame, both request functions' signatures and argument order (the screen's own calls), the filter layout and every
value UpdateFilter puts in it, the limit / offset / hint message fields, the answer dispatch (+0x30) and its
pending-id drop, the CReplay / SMatchMetadata fields printed.

Only the run can verify:

1. **That a request works from the main menu without the replay select screen ever opened.** Statically nothing
   in the request path reads the screen; but the server session (NK login), `Replays::Settings::ReadFromSKU`
   (bSettingsInitialised) and the file client may only be ready once the game finished signing in. The dylib answers
   `not ready` until the settings are in; if the server answers an error the list comes back with 0 entries and the
   game logs `Error getting replays` to its own log (not ours). If lists stay empty from the menu, the fallback is one
   click on the main menu's Battles TV button (the screen's Init then runs its own first search) and the harvest
   from there; nothing else changes.
2. Whether the server accepts `offset > 0` (the client never sends one) and the Prestige / Assault / Long filters
   from a list it did not open through the UI (they are the same strings the UI sends).
3. The entry fields' contents (room / mode / duration filled for every match; the units: duration ms -> `dur` s).
4. The thread the answers arrive on (written thread-safe; the game's own handlers touch UI, so the main thread is
   likely) and that `RequestReplayData`'s file is the full replay (as with the DownloadedReplay hook).
5. That the replay files parse (`capture.py list`), as for the hook's files.

## 5. The coordinator's first run (after the user's go; game never launched by this branch)

Rebuild first (`python3 -I tools/venv_run.py <checkout> tools/trace/build.py --regen`), then a dry list:

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --dry --lists popular,trending,live
```

Expected in `recorder.log`: `features replay,harvest`, `replay hook armed`, `harvest btdb_harvest armed`, `harvest drain
running: main_thread=1`, then per list `... requested` and `... K entries` with K `harvest entry` lines. Then a small
fetch run:

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --lists popular,trending --max-fetches 5 --pace-s 25
```

then `--rooms pro` for the dataset harvest. Pacing: lists >= 10 s apart, fetches 25 s apart (the dylib refuses
anything faster than one request per 5 s and a second request while one is outstanding): at 25 s, 144 replays per
hour at most, far below a person browsing the list.

## 6. Open

* `--search NAME` searches host / guest name and matchID like the search box; UserSearch (category 7, a player id) and
  MyReplays are not offered.
* The fetch of an id not listed in the session writes a meta file without map / players / room (the list is the
  only metadata source): list first.

## 7. Hidden window (branch btv-hide, 2026-10-29)

User complaint after the first headless runs: the game window still appears with its main menu. `BTDB_HIDE` (set by
`launch_traced.build_env` from `--hide`, never inherited) selects how the dylib hides it. Static analysis only, as
above; `build.py --regen`: **753/753 static checks passed** (39 new `hide.*` rows / symbols / slots / one constant),
dylib built (x86_64, no warnings). The game was not launched.

### a. Where the Battles TV answers are delivered (the finding that decides everything else)

The answers are delivered **from inside the frame**, not from a run-loop source of their own:

1. There is one HTTP client for the whole NK layer: `CApp::LoadContent` calls `CreateHttpRequestManager()` (a
   `CCurlHttpRequestManager`) and stores it at **CApp+0xa0** (`hide.http_create` / `hide.http_store`);
   `CBloonsTD5Game::LoadContent` hands the same pointer to `nk_set_http_interface`, which makes it
   `STUFF_TO_REFACTOR::s_HttpRequestMgr` (`hide.http_nk_*`). `NKEndpoints::sendMessage` sends every request through
   that global (`hide.http_send`): the list (`NKModuleUtility::Search` -> `NKModule::Request` ->
   `NKRequestFactory::GenerateRequest` -> sendMessage, `hide.list_send`) and the fetch (`NKFileClient::Download` ->
   the behaviour tree's `BA_FileWebRequest::Start` -> sendMessage, `hide.file_send`).
2. The transfer itself runs on the manager's own thread (`CCurlHttpRequestManager::ConsumerThread`:
   `curl_multi_perform`, `curl_multi_info_read`, then it only marks the request done; `hide.curl_thread`). No callback
   is called there.
3. The callbacks are called only by `CCurlHttpRequestManager::Process()` (vtable +0x20): for each finished request
   (state 4) `IHttpCallback::HttpComplete`, for a failed one (state 5) `HttpFailed` (`hide.process_complete` /
   `_failed`). The list's callback is an `HttpCallbackFunctor` whose function is `NKModule::ProcessResponse` ->
   `NKModuleUtility::SearchResponse` -> `CReplayManager::SearchReplaysResponse` -> our `std::function`
   (`hide.list_*`); the fetch's is `BA_FileWebRequest::HttpComplete`, which advances the download's behaviour tree
   (`NKFileClientImpl::ProcessBHTree`, `hide.file_complete`) up to `RequestReplayDataResponse` -> our callback.
4. `Process()` has one call site: **`CApp::DrawView`** (`++CApp+0xfc`, `cmd_buffer::execute_buffer()`,
   `[CApp+0xa0]->Process()`, `CScreenManager::Tick`, input, `CEventManager::ProcessQueue`; `hide.frame_*`), called by
   `CBloonsTD5Game::DrawView` (`hide.frame_capp`), called by `-[NSGLView drawView]` (between `CApp::StartFrame`, which
   waits on a `boost::barrier` with another thread, and `CApp::EndFrame`; `hide.drawview_app`,
   `hide.startframe_barrier`), called by `-[NSGLView drawRect:]` (only while `NSGLView.animating`,
   `hide.drawrect_animating`), which AppKit calls after the 2 ms frame timer's `setNeedsDisplay:YES`
   (`frame_timer_interval` = 0.002).

So **a window AppKit does not draw stops the game's frame, and with it every Battles TV answer**: the request goes out
and the bytes arrive on the curl thread, but nobody calls the callback; the harvest would see `harvest ... timed out
after 120 s (no answer)`. AppKit displays (drawRect:) only the views of windows that are on screen: an ordered-out
window and the windows of a hidden app are not displayed (their `setNeedsDisplay:` waits until they are ordered in
again). A window that is ordered in but off every screen, or fully covered, is still displayed (occlusion is only a
hint, `NSWindowOcclusionState`), but App Nap may throttle the timers of an app none of whose windows is visible.

The network update is separable from the frame: `Process()` is its own virtual function on its own object, it needs
no GL context, no screen tick and no `CApp::StartFrame` barrier. Running a whole frame of our own (`[view drawView]`)
is not done: it would also meet the other thread's barrier and render into a window that is not shown.

### b. What the dylib does (`tools/trace/recorder.cpp`, section "hidden game window")

A CFRunLoopTimer on the main run loop at 60 Hz (only when `BTDB_HIDE` is not `none`), all AppKit calls through the
file's `objc_msgSend` conventions and the input drain's NSApp -> AppDelegate -> glView -> window path:

| mode | what it does | log line |
|---|---|---|
| `none` (default) | nothing; no timer (`hide none: applied (...)` only when `BTDB_HIDE=none` is set explicitly) | |
| `policy` | `[NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited]` at the first tick (NSApp exists then; the dylib's constructor runs before `NSApplicationMain`, so it never creates NSApp itself), then `[window orderOut:nil]` once the game window exists: no window, no Dock icon, no menu bar. **The game quits then** (section e); `hide_open` logs a warning first | `hide policy: warning (this game quits when its window is ordered out: ...; use invisible)`, `hide policy: applied (window N ordered out: visible=0; activation policy 2; App Nap held off)` |
| `hide` | `[NSApp hide:nil]` once the window exists | `hide hide: applied ([NSApp hide:nil] window N: hidden=1 visible=0; ...)` |
| `offscreen` | `[window setFrameOrigin:(-12000, -12000)]` once it exists; the window stays ordered in. The window server clamps the origin (section e): a window whose part on every screen is at most 64 px wide or tall counts as off screen ("sliver"); the same clamped frame twice ends the attempts | `hide offscreen: applied (window N moved from (x, y) to frame (-1049.0, -742.0, 1089.0, 770.0): on screen 40x28 px (sliver), visible=1; ...)` |
| `invisible` (harvest default, branch btv-invisible) | the window stays **ordered in and visible to AppKit** (the game neither quits nor stops drawing) but is never shown: `[window setLevel:CGWindowLevelForKey(kCGDesktopWindowLevelKey) - 1]` (below the desktop picture; if that level does not read back, `kCGDesktopIconWindowLevelKey - 1`), collection behaviour CanJoinAllSpaces + Stationary + IgnoresCycle (the exclusive-group bits cleared first), `setHidesOnDeactivate:NO`, and the `offscreen` move as well (behind the desktop AND mostly off screen). Success = the level reads back; the off-screen part is reported, not required. The 1 s re-check restores the level / behaviour / position silently when they still hold, with a `re-applied` line when the game changed one | see section f |

* Every second the state is re-checked and re-applied when the game showed / moved its window again
  (`hide <mode>: applied (re-applied K: ...)`, at most 20 lines). A step that does not take effect within 10 s
  (`offscreen`: or the same clamped frame twice in a row), or no game window within 300 s, logs `hide <mode>: failed
  (...)`; an unknown value logs `hide none: failed (BTDB_HIDE '..' is not ...)` and touches nothing.
* With any mode but `none`: `-[NSProcessInfo beginActivityWithOptions:NSActivityUserInitiatedAllowingIdleSystemSleep
  reason:]` (token retained for the process's life), so App Nap does not throttle the hidden process's timers (the
  harvest drain, the pump, the game's own frame timer).
* **The network pump** (only with `harvest` on and its segment armed): each tick reads CApp+0xfc
  (`APP_FRAMES`, ++ per `CApp::DrawView`). While it moves the pump does nothing. When it has not moved for 250 ms
  (and at least one frame ran), the dylib checks the objects (the app's vtable is CBloonsTD5Game's, CApp+0xa0's vtable
  is `CCurlHttpRequestManager`'s and its +0x20 slot holds `CCurlHttpRequestManager::Process`) and then calls
  `CCurlHttpRequestManager::Process(CApp+0xa0)` itself every tick (60 Hz, the game's frame rate) until the counter
  moves again: `hide pump on: no CApp::DrawView for N ms (frame F): ...` / `hide pump off: the game's frame runs
  again (...), K pumped updates`. The pump is not mode-gated: it arms for every mode with a timer, `invisible`
  included (AppKit may stop drawRect: for the occluded window). A failed object check or an exception stops it for
  good (`hide pump off: ...: no
  pump`). This is the game's own network update, called on the thread and between the same frames as the game calls
  it; the dylib still makes no request of its own.
* Dormant rule: once `go_dormant` ran, and during a live (private) match, the tick returns before any AppKit or game
  call: no window is touched, nothing is pumped (`harvest_refusing()` guards the pump too).

Python: `python -m bloonsim.btv harvest --hide {none,policy,hide,offscreen,invisible}` (default `invisible` since
branch btv-invisible; it was `policy`) ->
`HarvestConfig.hide` -> `process.launch(..., hide=)` -> `launch_traced.build_env(hide=)` -> `BTDB_HIDE`
(`launch_traced.py --hide` too). `process.parse_line`: kind `hide` (mode, ok, note; for `offscreen` / `invisible`
also the window state of the note: level, level_name, frame, on_screen, off_screen, visible, occlusion,
occlusion_visible), `hide_pump` (on, note) and `hide_warning` (mode, note); the harvest session logs all three as
`recorder` rows, and its summary carries `hide` (mode asked, the last line's ok / note, the line count, `window` = that
line's parsed window state, `warnings`) and `pump_on` / `pump_off`. Tests: `tests/btv/test_harvest.py` (the log lines, every `hide` format
typed, the dormant / pump guards and the verified layout from the source, the launcher env (never inherited, refused
without the recorder), the real harvester's launch arguments, a session against the fake game); tests/btv +
tests/trace + tests/replay: 600 passed, 6 skipped.

### c. Expected behaviour per mode (unverified: the run decides)

| mode | window | the game's frame (drawRect:) | answers |
|---|---|---|---|
| `none` | visible main menu (today) | runs | from the frame (today) |
| `policy` | none, no Dock icon | expected to stop (ordered out) | from the pump (`hide pump on` within about 0.3 s of the order-out) |
| `hide` | none (the app hidden; it shows again if someone clicks its Dock icon, then the 1 s re-check hides it again) | expected to stop | from the pump |
| `offscreen` | ordered in, off screen; Dock icon and menu bar stay | expected to keep running (App Nap held off) | from the frame; the pump only if the frame stalls anyway |

(Written before the first run; section e has what the game actually did, section f the new default `invisible`.)

### d. What the coordinator's dry run must show (as planned for `policy`; superseded by section f)

Rebuild (`python3 -I tools/venv_run.py <checkout> tools/trace/build.py --regen`), then:

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --dry --lists popular,trending --hide policy
```

`recorder.log` (and the session JSONL `recorder` rows) must show, in order: `features replay,harvest`, `harvest
btdb_harvest armed`, `hide policy: applied (window N ordered out: visible=0; activation policy 2; App Nap held off)`,
then `hide pump on: ...`, then per list `harvest list ... requested` followed by `harvest list ...: K entries` with K
> 0 and the entry lines. No game window and no Dock icon during the run. The summary's `hide.ok` is true and
`pump_on` >= 1. Then the same with `--max-fetches 2` (two `replay saved` lines while hidden).

How to read the outcomes:
* `hide pump on` and the lists answered: the hidden harvest works (the expected case).
* `hide policy: applied` but no `hide pump on` and the lists answered: the ordered-out window still draws (frames
  keep counting); fine too.
* lists `timed out` with `hide pump on`: the pump does not deliver (some answer path needs more of the frame than
  `Process()`); then `--hide offscreen` (the frame keeps running) is the fallback to try next.
* `hide policy: failed (...)` or the window still visible: read the note; `--hide hide` / `offscreen` are the
  alternatives.

Only the run can verify: that AppKit stops drawRect: for the ordered-out / hidden window (and keeps it for the
off-screen one); that Prohibited at run time leaves the process and its Steam session alone; that the game never
re-shows its window faster than the 1 s re-check; that the server-side answers and the file download complete through
the pump alone (the behaviour tree may also wait on the `CEventManager` queue, which only the frame drains; nothing in
the static path found needs it); that `setFrameOrigin:` to -12000 is not constrained back on screen.

### e. What each mode did in the game (2026-10-29 evening, main checkout's `game_data/traces/recorder.log`)

| mode | run | recorder.log | result |
|---|---|---|---|
| `policy` | 21:06 (pid 16053) | `21:06:17 hide policy: applied (window 72374 ordered out: visible=0; activation policy 2; App Nap held off)`, then `harvest 1: not ready ...` and `recorder unloaded` in the same second | **the game exited cleanly** right after its window was ordered out: this game quits when its window goes away (no pump, no list). `policy` is unusable; it is kept for the record and now logs `hide policy: warning (...)` first |
| `hide` | not run | | (an app hidden with `[NSApp hide:]` also has no window on screen; not tried after the `policy` exit) |
| `offscreen` | 21:15 (pid 17603) | the lists answered (`harvest list Popular/Any page 0: 30 entries` at 21:15:54, Trending at 21:16:06, no `hide pump on`: the frame kept running), but `21:15:58 hide offscreen: failed (window 72497 moved from (-1049.0, -742.0) to frame (-1049.0, -742.0, 1089.0, 770.0), visible=1; after 10 attempts)` | the game kept running and answering; macOS **clamped** the origin: (-12000, -12000) ended at (-1049, -742) for the 1089x770 window, so a 40x28 px sliver stayed on screen at the bottom-left, and the old check (origin == -12000) called that a failure 10 times. The overnight run of 2026-10-30 shows the same clamp (`18:45:04 hide offscreen: failed (window 73024 ...)`) |

Consequences (branch btv-invisible): the window must stay ordered in (`invisible`, section f); `offscreen` now
judges the clamp honestly (a part at most 64 px wide or tall on every screen is off screen, logged as `on screen WxH
px (sliver)`), and two identical clamped results end the attempts instead of ten.

### f. `invisible` (branch btv-invisible, 2026-10-30; the harvest default)

What it does (`hide_apply` case `kHideInvisible`, once the game window exists, then the 1 s re-check):
1. `[window setLevel:]` to `CGWindowLevelForKey(kCGDesktopWindowLevelKey) - 1` (the function from `dlsym`: AppKit has
   CoreGraphics loaded, the dylib does not link it), read back with `[window level]`; if it does not hold,
   `CGWindowLevelForKey(kCGDesktopIconWindowLevelKey) - 1` (below the desktop icons: hidden by every window but not by
   the desktop picture, so only the fallback). Desktop - 1 is below the desktop picture: nothing of the window is
   composited where the user looks.
2. `setCollectionBehavior:` = the current behaviour with MoveToActiveSpace / Managed / Transient / ParticipatesInCycle /
   FullScreenPrimary / FullScreenAuxiliary cleared and CanJoinAllSpaces | Stationary | IgnoresCycle set (`0x51` from a
   default window): the same on every Space, untouched by Mission Control / Exposé, never in the Cmd-` cycle.
3. `setHidesOnDeactivate:NO`.
4. the `offscreen` move (`setFrameOrigin:(-12000, -12000)`, clamped to the sliver): behind the desktop AND mostly off
   screen.
Never `orderOut:`, never `[NSApp hide:]`, never the activation policy: the window stays ordered in and `isVisible`, so
the game neither quits nor (presumably) stops drawing. Success = the level reads back; the off-screen part is reported.
The Dock icon and the menu bar (while the game is the active app) stay.

The expected log line (window number, level value and occlusion state are the run's):

```
hide invisible: applied (window 72497 level -2147483628 (desktop - 1), behavior 0x51, frame (-1049.0, -742.0, 1089.0, 770.0): on screen 40x28 px (sliver), visible=1, occlusion 0 (visible bit 0); activation policy 0; App Nap held off)
```

`occlusion` is `[window occlusionState]`, `visible bit` its NSWindowOcclusionStateVisible bit (expected 0 behind the
desktop). If AppKit then stops drawRect: for the occluded window, `hide pump on: ...` follows within about 0.3 s and the
answers come from the pump; if it keeps drawing, no pump line and the answers come from the frame (both fine). The
session summary's `hide.window` carries the parsed state (`level`, `frame`, `on_screen`, `off_screen`, `visible`,
`occlusion_visible`).

Built and checked statically only (`build.py --regen`: 753/753 static checks, dylib without warnings; tests/btv 337
passed, 6 skipped; tests/trace + tests/replay 272 passed). The game was not launched by this branch.

What the next run must show (coordinator, after the user's go):

```
python3 -I tools/venv_run.py <checkout> tools/trace/build.py --regen
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --dry --lists popular,trending
```

* `hide invisible: applied (window N level L (desktop - 1), ..., on screen WxH px (sliver|none), visible=1, ...)`;
  `visible=1` (still ordered in) and the level `desktop - 1` (a `desktop icon - 1` level means the first one did not
  hold: the window is then hidden only by other windows; report it).
* the game does **not** exit (no `recorder unloaded` before the harvest's own quit) and the lists answer
  (`harvest list ...: K entries`, K > 0), with or without `hide pump on`;
* the user sees no game window during the run (not on the desktop, not in Mission Control, not on another Space) and
  no sliver at the bottom-left; the Dock icon is expected;
* no `hide invisible: applied (re-applied ...)` lines, or only a few (the game re-setting its level / frame);
* then the same with `--max-fetches 2`: two `replay saved` lines while invisible.

Unverified until that run: that the window server accepts a level below the desktop for an ordinary app window (if it
does not, the fallback level and the line say so); that the desktop picture covers it on this macOS version (the
wallpaper is drawn by the Dock / WallpaperAgent at the desktop level); whether AppKit keeps calling drawRect: for the
fully occluded window (either way the pump covers the answers); that the game never quits or misbehaves with a window
it cannot see (it kept running ordered in and off screen at 21:15, which is the closest evidence).

## 8. Live watch (branch btv-livewatch, 2026-10-29)

Why: the 2026-10-29 runs (`screen_calibration/btv/harvest_20261029_204152.jsonl`, `..._204500.jsonl`) showed the pro
play is in the Live list (Live/Any: 30 running matches per answer, three of them in Ceramic / Ceramic_Club arena rooms
at 20:24 and again at 20:42, next to Card Battle rooms named after arenas; Popular / Trending are mostly low arenas). A running match has no replay file, so the watch keeps its id and fetches it once the
match is over. Python only (`bloonsim/btv/harvest.py` `Harvester.watch`); no dylib change. Not run against the game.

### a. The loop

`harvest --watch-live` runs until `--watch-s` (default 3600), the stop file or `--max-fetches`, then quits the game as a
plain harvest does. Each turn does the first of these that is due:

1. **Live poll** every `--live-poll-s` (default 120, floor 30): page 0 of Live/Any, plus every `live/<filter>` named in
   `--lists` (e.g. `live/prestige`; whether the server accepts a filtered Live list is for the run to show). Every new
   entry that passes the filters becomes **pending** (`live_seen`): a valid id, not on disk, and with `--rooms` a room
   holding one of the words **and** a mode other than Card Battle / Defense (`harvest.NON_PRO_MODES` = the pro tables'
   `dataset_tables.NON_PRO_MODES`, pinned; `mode_ok` also refuses a room named `CardBattle_*` / `Defense*`). Without
   `--rooms` every live entry is pending (far over the budget below: use `--rooms pro`). Filtered-out ids are
   remembered for the session and counted in the poll's `live_poll` row, not logged one by one.
   A pending id that is absent from every list that held it, when at least one of those lists answered this poll
   with entries, has **ended** (`live_ended`); its first fetch is due at `max(now + --settle-s, first seen +
   --live-min-s)` (defaults 90 s and 0). A list that timed out or answered 0 entries (an NK error answers an empty
   list) is no news: nothing ends on it. An ended id that is listed as running again goes back to waiting
   (`live_back`).
2. **The other lists** (the non-live entries of `--lists`, default `popular,trending`) every `--every-s` (default 900,
   floor 60): listed and filtered as in a plain harvest; new candidates are queued (an id that is pending live is left
   to the live path, `skip ... why=live pending`). With `--rooms` the plain harvest now also skips Card Battle / Defense
   entries (`why=mode`).
3. **A due pending id** (earliest due first): one fetch (`live_fetch`: id, attempt, result). `ok` = a file saved (or
   the same bytes already on disk): the id leaves the pending set. Anything else (`nk_error`, `empty` = 0 bytes,
   `timeout`, `skipped: ...`, `no file`) is retried after `--live-retry-s` (default `120,300,900`: 2, 5, 15 min, so 4
   attempts), then dropped (`live_dropped`, why = the attempts and the last result). An id already on disk before its
   first attempt (fetched from another list) is closed without a request (`result=on disk`).
4. **The next queued candidate** of the other lists.
5. Otherwise wait (1 s steps: the stop file, a dormant recorder and the game's exit are seen within a second) until the
   next poll, the next re-list, the next due id or the end.

`--dry` lists and keeps the pending set but fetches nothing.

### b. The pacing budget

In watch mode **every request, list or fetch, is at least `--pace-s` (default 25 s) after the previous one**, and only
one is ever outstanding (each command waits for its answer or its timeout; the dylib refuses a second one anyway). At
25 s that is at most 144 requests per hour:

| requests per hour (defaults) | count |
|---|---|
| Live/Any lists (every 120 s) | 30 |
| + Live/Prestige when named in `--lists` | +30 |
| Popular + Trending (every 900 s, 2 lists) | 8 |
| fetches (the rest) | <= 106 (one live list) / <= 76 (two) |

Poll times are start to start; a poll can start up to one request late (a fetch in flight plus the pace). A pending id
costs 1 to 4 fetches. When more ids are due than the budget holds, they wait (earliest due first); a late fetch is
more likely to find the file, and the server keeps replays for 28 days (`uMaxAgeDefaultMS`), so the backlog carries
over to the next run through the pending file. The plain lists' candidates wait behind the live ids.

**What the real Live list implies for the defaults** (the recorder.log of the 20:24 and 20:42 lists): the 30 Live/Any
entries all started within **about 45 s** of each other (`created` 1793320765882 .. 1793320809126 ms) and `dur` is 0
for a running match. The list is the 30 newest running matches, not all running matches, so almost every id leaves it
at the next poll because newer matches pushed it out, not because it ended (`live_ended` logs `pushed_out=true` when
the list was full and every entry it held started after this id). Two consequences: a 120 s poll sees about 45 s of
every 120 s of match starts (about a third of the pro matches; ~3 Ceramic-room arena matches per poll, ~90 pro ids an
hour), and with `--live-min-s 0` the first attempt comes about 3.5 min after the start, usually before the match is
over (spent attempts). The settings for an overnight run below therefore wait 15 min from first sight before the first
attempt and retry at 10 / 15 / 20 min (attempts at about 15, 25, 40 and 60 min after the start). A sparser list
(Live/Prestige, if the server accepts it) may hold ids until they really end, which is the case the spec'd
disappearance rule is right for.

### c. The files

* `<traces>/replays/pending_live.json`: `{"version": 1, "updated": ..., "pending": {<id>: {map, p0, p1, room, icon,
  mode, created_ms, first_seen, last_seen, ended_at, next_at, attempts, lists, last_result}}}`, wall-clock seconds,
  written (tmp + rename) after every poll that saw anything and after every live fetch. A restart loads it
  (`live_resume`): an id that was still running is marked ended at the first poll that does not list it; due ids are
  fetched. A file that does not parse is kept as `pending_live.json.bad` (`live_pending_bad`) and the watch starts empty.
* The replays as in a plain harvest (`<id>.btdbreplay` + `.meta.json`).
* The session JSONL: the plain harvest's rows plus `watch` (the settings), `live_poll` (lists answered, entries, new,
  ended, skipped by reason, pending), `live_seen` (id, room, players, map, mode, created_ms, lists), `live_ended` (id,
  seconds_live = first to last seen, since_created_s, pushed_out, fetch_in_s, room), `live_back`, `live_fetch` (id,
  attempt, result, bytes, saved, room), `live_dropped` (id, why, room, first_seen), `live_resume`, `watch_end` (why:
  `watch time` / `max fetches`; the stop file ends with the usual `stop` row). The summary adds `live_polls`,
  `live_seen`, `live_ended`, `live_fetched`, `live_dropped`, `live_pending`.

### d. Command line

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --watch-live [--watch-s 3600] [--live-poll-s 120]
    [--every-s 900] [--settle-s 90] [--live-min-s 0] [--live-retry-s 120,300,900] [--lists popular,trending[,live/prestige]]
    [--rooms pro] [--pace-s 25] [--max-fetches N] [--dry] [--hide policy] [--traces game_data/traces] [--log L.jsonl]
```

First a short dry watch (lists only, about 35 requests in 30 min: shows whether Live/Prestige answers and how long ids
stay listed):

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --watch-live --dry --watch-s 1800 --rooms pro \
    --lists popular,trending,live/prestige
```

Overnight (8 h; `touch game_data/traces/STOP` ends it cleanly, the pending file carries on to the next run):

```
python3 -I tools/venv_run.py <checkout> -m bloonsim.btv harvest --watch-live --watch-s 28800 --rooms pro \
    --lists popular,trending,live/prestige --live-poll-s 120 --every-s 900 --settle-s 90 --live-min-s 900 \
    --live-retry-s 600,900,1200 --pace-s 25
```

### e. Tests and open items

Tests (`tests/btv/test_harvest.py`, the fake game with a Live list that changes over time and per-attempt fetch
answers): a pending id fetched only after it left the list + the settle delay, with an empty answer in between that
ends nothing and the room / mode filters; the retry delays (2, 5, 15 min) then the drop, and an id that succeeds on
its second attempt; the pending set across two Harvester instances (and a corrupt file); the stop file ending the
watch with the pending set kept; `--max-fetches`, two live lists and a dry watch; the CLI flags. A bug the watch would
have hit is fixed: `list_page` found its answer with `list.index`, which compares by value, so a list re-listed with
the same count read the previous answer's entries; it now finds it by identity from its own request on.
tests/btv + tests/trace + tests/replay: 607 passed, 6 skipped.

Only the run can tell:
* what a fetch of a running match returns (expected `nk_error=1` or 0 bytes: a retry); if the server returned a partial
  file it would be saved and the id closed (`capture.py list` on the watch's files would show short replays);
* the dylib saves any non-empty download even with `nk_error=1` (`write_replay` does not look at it): an error body
  would land as `<id>.btdbreplay`; the watch still counts that attempt as failed and retries, and the real file then
  lands as `<id>_<sha8>.btdbreplay` (the error body is left for a cleanup);
* whether Live/Prestige (or Live/Long) is accepted and how long its ids stay listed (`seconds_live`, `pushed_out` in
  the `live_ended` rows);
* how long pro matches last, i.e. the right `--live-min-s` / `--live-retry-s` (the `attempt` of each `ok` row).

### f. The overnight run (2026-10-30 18:44 to 2026-10-31 03:12, `screen_calibration/btv/harvest_20261030_184454.jsonl`)

The command of section d (overnight settings, `--hide offscreen`, stopped early by the user with the game's quit:
`quit how=term`). What it answered:

* **Live/Prestige is accepted** (11 to 23 entries per answer, Live/Any always 30). 116 polls of both lists, 17 rounds of
  Popular + Trending. One refusal in the whole run (the first list, 1 s after launch: `not ready`, retried itself).
* **Pro matches seen live: 266** (ZOMG 93, BFB_Club 92, BFB 81); 3516 non-pro entries skipped by room, 1 by mode
  (Card Battle / Defense). Maps: snowy_castle 14, interchange 13, the_rift 13, offside 11, yellow_brick 11, park 10, ...
* **Fetches: 288, 273 saved, 15 empty.** The 15 empty answers (`nk_error=1`, 0 bytes, attempt 1 = the replay not
  uploaded yet) were all saved on attempt 2 ten minutes later. No partial file, no error body on disk, no id dropped.
  Of the live ids 258 were fetched (243 on the first attempt), 9 were still pending at the end (carried over in
  `pending_live.json`). So `--live-min-s 900 --live-retry-s 600,900,1200` is right: a 5 % first-attempt miss, nothing
  lost.
* An id left the Live lists at a median match age of 510 s (p10 300 s, p90 1025 s); 88 of 265 were pushed out by
  newer matches rather than ended. Its file was fetched a median 524 s after it left (p10 90 s, p90 775 s).
* **The machine slept.** The log's monotonic clock advanced 4.1 h over 8.5 h of wall time: 16 sleep stretches of 5 to
  34 min between 21:53 and 02:24 (`python3 -I <scratch>/harvest_gaps.py <log>`: wall gap vs monotonic gap per row).
  While awake the watch saved about 70 replays an hour (65 / 79 / 68 / 45 in the four full hours). Since 2026-10-31
  the harvest itself starts `caffeinate -i -w <game pid>` after the launch (`HarvestConfig.awake`, row `awake`
  ok / pid; `--no-awake` turns it off), so the Mac cannot idle-sleep while the game runs; the display may still sleep.
* The replays folder after the run: 310 files, 35 MB (ZOMG 98, BFB_Club 92, BFB 86, Current_Tournament 7,
  Boss_Dreadbloon 1, ZOMG_Club 1 = 285 pro; 25 non-pro from the earlier plain-harvest runs). A pro match's replay
  file is 85 to 340 KB.
* `offscreen` behaved as in section 7e (the hide row says `ok=false ... visible=1` because the frame stays 1089 x 770
  at (-1049, -742): clamped, but off the user's way). `invisible` is the default now and is still unverified in the game.
