# Replay dump in the recorder dylib (2026-10-29, branch replay-dump)

User decision 2026-10-29: capture the Battles TV replay file itself instead of playing replays back. The file the
client downloads when a card is opened is the match's input stream (both players' placements, upgrades, abilities,
sends, with times; format: `docs/ground_truth/REPLAY_FORMAT.md`, parser: `bloonsim/replay/`). The 2026-10-18 capture
(`tools/replay/_lldb_hook.py`) needed a debugger attached; the recorder dylib already runs inside the game process,
so the capture is now an in-process hook. Nothing talks to the servers, nothing is requested, the game's behaviour is
unchanged: the hook copies bytes the client already holds, logs, and calls the game's own handler.

Nothing here has run against the game yet. The first capture is the coordinator's next armed run.

## 1. What the hook does

Feature token **`replay`** in `BTDB_TRACE_FEATURES` (off unless listed; the default set stays `trace,ring,screen`).
With it the dylib, at load (after the UUID check and the dormant-rule hook):

1. swaps one vtable entry: `0x100c1b1e0` = operator() of the `std::function` that delivers a downloaded replay to
   `Replays::CReplaySelectScreen::DownloadedReplay` (section 2);
2. on every call (every Battles TV card opened whose file downloaded), before the original runs:
   * reads the downloaded bytes from the argument `std::vector<u8>` (begin +0, end +8; never modified),
   * reads from the bound `CReplay` (`__func+0x20`): matchID (`+0x0` std::string), `SMatchMetadata` (`+0x30`): map
     (`+0x0`), player names (`+0x160 + 0x68 i`), arena room name / crc / icon (`+0x68` / `+0x80` / `+0x88`), and
     createdAt (`+0x260`, u64),
   * copies the bytes once (bounded: 0 bytes or more than 64 MiB is logged and not written), computes sha256,
   * writes the files (section 3) and one log line,
   * then calls the original operator() with the arguments untouched (`DownloadedReplay` copies the same bytes into
     `CReplay+0x290` and goes on to `EnterPendingReplay` -> `CSpectateClient::DigestReplay`).
3. Dormant rule: the `CGameScreen::Process` hook (match detector) is installed whenever `trace`, `input` or `replay`
   is on. A live online match makes the recorder dormant and `go_dormant` restores this entry with every other; a live
   *private* match (only with `BTDB_TRACE_ALLOW_ONLINE=private`) writes nothing while it runs (`g_live_online`).
4. Any exception while copying (allocation) is caught and logged; the original still runs.

Source: `tools/trace/recorder.cpp` (`on_replay`, `hk_replay_cb`, `install_replay_hook`, `remove_replay_hook`).

## 2. The hook technique and its risk

`CSpectateClient::DigestReplay` (0x1000ef82a) is **not virtual**: three direct calls (`EnterPendingReplay`,
`CLobbyScreen::EnterNewPlayerGame`, `CChallengePopup::DownloadedChallenge`). Hooking it would need an inline code
patch (a trampoline over its 16-byte prologue) in a Rosetta-translated process. That was not needed: the bytes reach
`DigestReplay` on the Battles TV path only through a `std::function` call, and that call goes through a vtable entry,
the same kind of data pointer every other recorder hook swaps:

* `CReplaySelectScreen::OpenReplay` (0x100388340) builds `boost::bind(&DownloadedReplay, this, _1, _2, replay)` into a
  `std::function<void(vector<u8>, NKError const*)>`: `operator new(0x30)`, vtable `0x100c1b1b0` (address point),
  bound `shared_ptr<CReplay>` at `+0x20` (+0x28 its control block), and passes it to `RequestReplayData(matchID)`.
* `RequestReplayDataResponse` calls it with `call [rax+0x30]` (0x100316215): vtable entry `0x100c1b1e0` =
  `__func<...>::operator()(vector<u8>&&, NKError const*&&)` @0x10038b556 (rdi = the `__func`, rsi = the vector).
* `DownloadedReplay` (0x100388738): CReplay null or vector empty -> error popup; else `CReplay+0x290 =
  assign(begin, end)` (0x10038878d, the bytes verbatim) and `EnterPendingReplay` (0x1003887f7) ->
  `DigestReplay` (0x1003898c0), which parses exactly `+0x290..+0x298` (0x1000ef867).
* `EnterPendingReplay` has no other caller and `DownloadedReplay` no other reference, so every Battles TV replay that
  reaches `DigestReplay` from the replay select screen passes through the hooked slot. `OpenReplay` is reached from
  the card list (`OpenReplayWithAd`'s lambda) and from `TournamentSearchResult`.

So **no code is patched** and Rosetta translation is untouched; the recorder's statement "only data pointers in
`__DATA,__const` are swapped" still holds (`0x100c1b1e0` is in `__DATA,__const`, initprot rw). Remaining risks:

* The hook runs on whatever thread the download response runs on (not checked statically; the game's own handler
  runs there too). It writes two files synchronously (a replay is ~10 KB to a few MB: milliseconds), on the screen's
  callback, not in the sim loop.
* Not covered: replays that reach `DigestReplay` another way (`CChallengePopup`, the new-player lobby) and live
  "running" matches (`OpenReplay` sends a CReplay whose `+0x18` state is `"running"` to the spectate wait screen
  instead of downloading a file). Neither is a Battles TV replay card.
* If a future build changes the binary the UUID check keeps the whole dylib inactive (and `gen_layout.py` fails).

Static evidence: `tools/trace/gen_layout.py` rows `replay.*` (34 rows: the `__func` construction, the dispatch at
+0x30, the bound CReplay offset, `DownloadedReplay`'s copy, the call chain to `DigestReplay`, `ParseReplayJSON`'s
matchID / metadata / createdAt stores), `meta.map_*` (3), 4 strings (`map`, `matchID`, `metadata`, `createdAt`),
the VTABLE_HOOKS row (entry 0x100c1b1e0 holds 0x10038b556, symbol checked), a VTABLE_SLOTS row (the vtable's
typeinfo is that `__func`'s) and 4 FUNCTIONS. `build.py --regen`: **516/516 static checks passed**, header and json
regenerated, dylib built (x86_64, no warnings).

## 3. Files written

Under `<BTDB_TRACE_DIR>/replays/` (default `game_data/traces/replays/`, the directory is created on first use):

* `<id>.btdbreplay`: the raw bytes (temp file + rename). `<id>` = the matchID's `[A-Za-z0-9_-]` characters, else the
  sha256's first 16 hex digits. Same name with other content: `<id>_<sha8>.btdbreplay`; same content again: not
  rewritten (logged as skipped).
* `<id>.btdbreplay.meta.json`: the keys `tools/replay/capture.py` writes (`format` "btdb-replay-dump", `version` 1,
  `source` **"dylib"**, `captured_at`, `game_version` "6.24", `match_id`, `map`, `players` [{`name`}], `created_at_ms`,
  `sha256`, `size`) plus `game_build` (the binary UUID), `pid`, `hook`, `room_name`, `room_crc`, `room_icon`,
  `nk_error` (the callback's NKError was non-null). Empty strings are `null` for match_id / map / names (as the lldb
  hook wrote), the room keys are always strings / an integer (empty / 0 when the replay's metadata has none).

The `.btdbreplay` + `.btdbreplay.meta.json` naming (not `.replay` / `.meta.json`) is deliberate: it is what
`capture.py list`, `bloonsim.replay.parser.iter_dumps` and `load_replay` (sidecar = `<file>.meta.json`) read
unchanged (pinned by `tests/replay/test_crosscheck.py::test_dylib_layout_is_read_by_capture_list_and_load_replay`).

`recorder.log` lines (typed by `bloonsim/btv/process.py`, every format pinned by `tests/btv/test_process.py`):

| line | kind | fields |
|---|---|---|
| `replay hook armed (DownloadedReplay callback): files to <dir>/replays` | `replay_armed` | dir |
| `replay hook off: <reason>` | `replay_off` | reason |
| `replay <id> bytes=N map=<map> players='<p0>' vs '<p1>' room='<name>' icon='<icon>'` | `replay` | match_id, bytes, map, p0, p1, room, icon |
| `replay saved <path> sha256=<hex>` (`... (no meta file: errno N)`) | `replay_saved` | path, sha256, meta |
| `replay skipped: <reason>` | `replay_skip` | reason (empty / oversized download, already on disk, live online match, write failure, exception) |

The `replay` line comes before the write, so a `replay` without a following `replay_saved` means the file was not
written (a `replay_skip` says why).

## 4. What the loop side must do (coordinator)

* Launch with `replay` in the feature list, e.g. `screen,input,replay` (no `trace`: the replay posture does not need
  the playback recorded) or `trace,ring,screen,input,replay`.
* After opening a card, wait for the `replay` event (and `replay_saved`) instead of playing the match back; the room
  for the pro-room filter is in the `replay` line (`room`, `icon`) and in the meta file (`room_name`, `room_crc`,
  `room_icon`). In the replay posture this is the only place the arena tier comes from.
* Files: `game_data/traces/replays/<id>.btdbreplay` + `.btdbreplay.meta.json`.
* Rebuild the dylib from this branch (`tools/trace/build.py`) before the run.

## 5. Cross-check tool

`tools/replay/crosscheck.py [DUMP ...] [--dumps-dir DIR] [--dataset DIR]` pairs each dump with the real-match dataset
record of the same map and the same two player names (client -> slot by name) and compares counts per kind per
player and the time alignment of placements and sends (per-player clock offset from the pairs most actions agree
with, an order-preserving edit-distance pairing around it, residuals). Exit 0 agree, 1 mismatch or unparsable dump,
2 nothing to compare. Tolerances (documented in the tool): core kinds PlaceTower / UpgradeTower / SellTower /
SendBloons must count equal per player (`--count-tol 0`); at most 5 % of a player's timed actions may be more than
30 ticks off the offset or unpaired beyond the count difference (`--tick-tol 30 --outlier-share 0.05`). Other kinds
(targeting, abilities, powers, tower commands) are printed for information. Unit tests on the synthetic replay of
`tests/replay/synth.py` and synthetic records: `tests/replay/test_crosscheck.py`. It has not run on a real dump.

## 6. Unverified until a run

* That the hooked slot is hit for Battles TV cards (the static chain says every card download that reaches
  `DigestReplay` from the replay select screen passes it; a `replay` line per opened card will show it).
* That the vector holds the full file (statically `DownloadedReplay` copies it verbatim into `+0x290`, the range
  `DigestReplay` parses; the cache-file read in `RequestReplayDataResponse` was not traced instruction by
  instruction). A replay whose parse ends with trailing bytes or a short message count would show it.
* That `bloonsim.replay.parser` accepts a 6.24 dump (the parser was written from disassembly and synthetic files;
  REPLAY_FORMAT.md §7 lists the open questions). `capture.py list` / `crosscheck.py` print parse errors per file.
* That the CReplay's metadata (names, room) is filled for every card (it comes from the list JSON, `ReadIfExists`
  for the room keys: empty when the server omits them).
* The thread the callback runs on, and that writing a few MB there causes no visible hitch.
