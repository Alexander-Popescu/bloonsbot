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
