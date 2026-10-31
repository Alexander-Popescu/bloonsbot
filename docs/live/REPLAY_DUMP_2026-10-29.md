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

## 7. Replay files as the dataset source (branch replay-dataset, 2026-10-29)

User decision: the replay files are the dataset source (seconds per card instead of a match-length playback), the
trace recorder is the validation tool, and the dataset holds pro games only. Input: the 16 files the dylib captured
at 18:12 (`game_data/traces/replays/`), all of which parse. Unit tests only, plus the one default build and
`--check` on the real data; the game was not launched. Scratch scripts (session scratchpad, not committed):
`sells.py` / `around.py` (sell messages by tower), `places.py` / `sendiff.py` / `tail.py` (pairing by hand),
`metas.py` / `ends.py` / `lobby.py` / `eco.py` / `rounds.py` / `rulesets.py` (what a replay says about rules,
winner and rounds), `cmprec.py` (replay record vs trace record).

### a. The SellTower overcount

Cause: **the game sends one `OpponentSoldATower` (16) per tower object it removes, not one per player sale.**
DUAHLFW slot 1 (offside, Locbolt4), sell by sell against the trace record: the 36 sales of the trace are 36 of the
70 messages, same order, same towers, ticks 4-17 apart (the clock offset). The other 34:

* 28 sells of **sub-towers**: every Heli Pilot sale is followed one or two ticks later by a sell of its aircraft (the
  id in the Heli Pilot's `subtower_ids`, e.g. Heli 1890 sold at tick 2044, aircraft 1891 at 2046);
* 6 sells of **ids never built**, one tick after a power: `OpponentPlayedAPower` (TrackPower_BestBundles x3,
  EconomyPower_GeneticallyEnhancedCrops x1) and `OpponentActivatedTowerBoost` x2 each create a temporary tower
  object on the receiving side, and the game removes it with a 16 message (ids 1876, 1878, 1880, 1884, 1889, 1949).

No duplicate message for the same id occurred. Fix (`bloonsim/replay/mapping.py`, tag `[sell-dedupe]`): a 16
message is a player's SellTower only for a tower built by a 15 message (or seen upgraded), not a registered
sub-tower, not already sold. Result: DUAHLFW 70 -> 36 (record 36), DUCURTR 114 / 173 -> 82 / 99 (record 82 / 99).
Test: `tests/replay/test_replay_mapping.py::test_sell_messages_of_sub_towers_powers_and_repeats_are_not_player_sells`.

Two cross-check fixes came out of the same comparison (`tools/replay/crosscheck.py`):

* DUAHLFW's timing failed (8 unpaired, a 106 px "placement distance") although every placement agrees in order,
  tower and position: 28 Heli Pilots placed ~40 ticks apart make every k-th neighbour delta a candidate offset, and
  the +-30 window found -15 instead of +12. The offset is now searched with +-tol and +-tol/2 and the pairing with
  fewer misses kept (DUAHLFW: offset 12, 57 pairs, residual <= 8; DUCURTR unchanged).
* **The one-send difference on DUCURTR** (slot 0, 2379 vs 2378): a ZOMGGroup1 sent at replay tick 149130, i.e. trace
  tick ~149141, after the trace's last frame (149121; the replay goes on to the death of slot 1 at 149084 + the
  last waves). Not a mapping error. The tool now leaves out replay actions whose tick + the player's offset lies
  after the record's last tick ("after end" column).

**Both cross-checked matches now agree**: `crosscheck.py` OK on DUAHLFW and DUCURTR; PlaceTower, UpgradeTower,
SellTower, SendBloons and UseAbility counts equal per player; offsets DUAHLFW 9 / 12, DUCURTR 11 / 39 ticks, p95
residual 22 / 9 ticks (slot 0 of DUCURTR has 71 of 2527 pairs more than 30 ticks off: within the 5 % share; the
clocks drift over 41 minutes). Still different (information only): TowerCommand (the replay sends every movement /
flight-path message, the deriver derives fewer and names them differently) and ActivatePower (the replay also has the
Economy / Track powers the deriver cannot see on a mirror).

### b. Winner: the parser said client 0 for all 16

`bloonsim.replay.parser` took the first PD message's client as the loser. The relay sends a PD pair at the end, one
copy into each client's stream at the same time, `(reason, flag)` with flag 1 on the winner's copy, and client 1's
copy comes first in every dump, so every replay had winner 0. Checked against the lives: in all 12 deaths the flag-0
client is the one whose event-9 lives reach 0. Reason 3 = died, 2 = surrendered, 4 = sent after a disconnect (the
last messages; when it is the only PD, the dump ended with a disconnect). Fix `[pd-winner]`: the first PD with a
known reason (else reason 4) decides, flag 1 = winner; it overrides a GE end event. Winners now: DUAHLFW 1, DUAUCPT
1, DUBEVAK 1, DUBVTXL 0 (surrender), DUCLRSG 0, DUCURTR 0, DUDFDGP 0, DUDGYGY 0, DUDHBRS 0, DUDMFDF 0, DUSCEPR 1
(surrender), DUSDDCV 0, DUSDRPP 1, DUSMGEG 1, DUSOYKL 1 (disconnect), DUSSYYH 1 (disconnect). Test:
`tests/replay/test_replay_format.py::test_pd_pair_names_the_winner_by_its_flag`.

### c. The record (`bloonsim/replay/record.py`)

`tools/build_dataset.py --ingest-replay FILE ...`, and the default build now also takes every
`<traces>/replays/*.btdbreplay` (`--replays DIR`). One record per file in the same `matches.jsonl` / `inputs/` /
manifest (entry `source_kind "replay"`, the file's and the `.meta.json`'s sha256, `REPLAY_EXTRACTOR_VERSION` 1;
`--check` flags a changed file or sidecar as stale). Record fields:

| field | from |
|---|---|
| `match_id`, `kind` | the replay id (meta `match_id`, else the file stem); `"battles_tv_replay"` |
| `map`, `players` | stream / meta map (bloonsim map name); per client: loadout (event 60), name (SendingPlayerInfo / meta), no rank; slot = client, `sides` `["left", "right"]` (client c = trace slot c in both cross-checked matches) |
| `room` | meta `{name: room_name, crc: room_crc, icon: room_icon}` |
| `mode` | from the room: name / icon holds `assault` -> Assault (also `Assault_Custom_Club`, a private match), `defense` -> Defense, `cardbattle` -> CardBattle, any other room -> Arena (White, Lead_Club, Ceramic_Club, MOAB_Club, BFB); no room -> None |
| `ruleset` | inferred, `ruleset_inference` keeps the flags, candidates and notes (below) |
| `sends_attributed` | False when PlayWithFire was inferred |
| `ticks`, `tick_offset`, `recorded_every` | the senders' match clocks (GT based, 60 / s), 0, None |
| `rounds` | round r starts at the host's first `HostStartingARound` for round r + 1 (DUAHLFW 360 / 912 / 1458 / 2038, trace 360 / 911 / 1458 / 2040; DUCURTR within 1-4 ticks); both slots the same tick; the last round from the GT round field |
| `actions` | PlaceTower (ordinal, type, x, y), UpgradeTower (path, tier, tiers, upgrade name), SellTower, SetTargeting, UseAbility (`slot` = the message's ability index), TowerCommand (the replay's command names), SendBloons (bloon, count, cost, eco), ActivatePower (power, category, x, y; the boost events 32 / 33 carry no name and take the player's one Tower / Bloon power: DUCURTR TowerPower_BigBloonBeatdown / BigBloonBuster as traced); `r`, `dt` from `rounds` |
| `sends` | one row per SendBloons message: tick, p, r, dt, bloonset, bloon, count, camo, regen, cost, eco, wave_id |
| `counts` | per round: SetAimPoint, CollectAt (the collectable ids of event 31) |
| `lives` | event 9 (the sender's own lives at each change), from the ruleset's starting lives at tick 0 |
| `series`, `round_state` | each GT net tick (the sender's cash, income; about every 2 s) with lives; at each round start the latest GT (cash, income), lives, towers and farms standing |
| `result` | winner (b), `ended` lives / surrender / disconnect / replay_end, `end_reason`, final lives (event 9), final round (GT), leader |
| `inputs/<id>.json` | every mapped action (SetAimPoint included) in the timed-actions format, placement-ordinal tower refs; ids never placed stay the game's ids |
| `fingerprint`, `source` | inputs / actions / sends sha256; `source.replay`, size, game, uuid (`game_build`), `unix_time` (createdAt), `meta`, header, message count, sha256, tick base |

**Null / absent** (not in a replay; `record.NULL_FIELDS`): `actions[].cash_before` / `income_before` (2026-10-31:
filled since extractor version 3, §7g; the GT samples can be ~2 s old, a purchase in between would be missed: DUAHLFW
round 2 cash 220 vs the trace's 340),
`sends[].arrive` / `head` / `end` / `queue_pos` / `interval` / `cash_before` / `income_before` (no receiver queue;
`dataset_tables.rush_events` takes a wave to spawn the tick after it was sent), `round_state[].board_spent`,
`players[].rank` / `rank_date` / `rank_board`, `attribution` (`no_entry`), `spectating`, `local_slot`,
`recorded_every`, `rules` (no rule names; `ruleset_inference` instead), SellTower `sacrificed`. Unlike the brief's
guess, the lives series is known (event 9).

**Ruleset inference** (no rule names in a replay; each rule that changes something observable is tested):

| rule | test | seen |
|---|---|---|
| Bananza | both first GTs show >= 1.5 x the mode's starting income (500 vs 250; cash may be spent before the first GT) | 7 files (+ the CardBattle one) |
| Speed | the round-2 schedule sent at the start of round 1 is 22.7 s, not 28.66 s (`SPEED_HOST_TIME_SPLIT` 25.7) | 5 |
| PlayWithFire | eco per send on the sender's GT income / the definitions' IncomeChange, divided by 2 under Bananza, >= 1.5 (the multipliers stack: DUDHBRS 3.95, DUSMGEG 4-5; DUCURTR 2.04, its trace says PlayWithFire); untested without 3 GT intervals holding eco sends | 3 |
| MegaBoosts / BoostsOnly | both loadouts hold the forced powers (Tower + Bloon MegaBoost / exactly Boost, Boost, Red Hot Spikes) | 1 / 3 |
| RandomTrio | both players have the same three towers and the same powers | 1 |

The ruleset is the `RuleSets/*.ruleset` whose rule list (FreePowerups, Bananza_WithFire aside) equals the inferred
set (shortest name), `Default` for none, `CardBattle` in CardBattle mode. Not testable: SuddenDeath, Tournament, the
map-pool rules. Both cross-checked replays get their trace's ruleset (Speed_Bananza, PlayWithFire). Results:
DUAHLFW Assault/Speed_Bananza, DUAUCPT Defense/Default, DUBEVAK Assault/Default, DUBVTXL CardBattle/CardBattle,
DUCLRSG Arena/Bananza, DUCURTR Arena/PlayWithFire, DUDFDGP Arena/R3_Speed, DUDGYGY Arena/Default, DUDHBRS
Assault/MegaBoost_Bananza_PlayWithFire, DUDMFDF Assault/Speed_Bananza, DUSCEPR and DUSDDCV
Arena/FreePowerups_BoostsOnly, DUSDRPP Assault/FreePowerups_BoostsOnly, DUSMGEG Assault/Speed_Bananza_PlayWithFire,
DUSOYKL Arena/Bananza, DUSSYYH Arena/Speed_Bananza. The arena rooms do not fix the rules: the three Lead_Club
matches are Bananza, PlayWithFire and Bananza.

**Dedupe** (`dataset_tables.duplicates`, `replay_twin`): a replay record and a trace record of the same map with
the same two player names (normalised, any slot order) and at least `DUP_MIN_OVERLAP` (0.95) of the name-keyed
placement / upgrade / sell multiset in common are one match; the trace record is kept (the verified one), the
replay record stays in `matches.jsonl` as its duplicate and out of every table. No tick test (the clocks differ);
sends are not compared (a Play With Fire trace credits each wave to both players). A trace without a room is judged
by its twin's room in the pro filter (`known_rooms`). Validation:
`tests/replay/test_replay_record.py::test_real_replay_records_agree_with_the_trace_records` (skipped without the
files): the record built from DUAHLFW / DUCURTR passes `crosscheck.compare_records` against the trace record, the
place / upgrade / sell / send / ability counts are equal, the mode / ruleset equal the trace's, and the pair is a
duplicate (overlap 1.0 on both); synthetic tests in the same file.

### d. The pro filter

`--pro-rooms WORDS` (default `dataset_tables.PRO_ROOM_WORDS` = `bloonsim.btv.session.PRO_ROOM_WORDS`, pinned by a
test; `""` turns it off): the pro tables (`pro_tables.json` / `pro_priors.json`) take a match when its room name or
icon holds one of the words (case-insensitive), or when it has no room ("room unknown": the traces before recorder
v8); excluded ids are listed under `room_excluded` (`TABLES_VERSION` 5). The unfiltered `tables.json` keeps
everything. `--check` prints the matches per room. **Of the 16 rooms only `Ceramic_Club` (DUSSYYH) passes**; Lead_Club
x3, Assault_Custom_Club x4, BFB x2, Assault x2, MOAB_Club, White, Defense, CardBattle_Yellow_Club do not. No ZOMG
room has been seen yet (expected `ZOMG_Club` / `rules_zomg` by the pattern; "zomg" matches either).

### e. The build on the real data

Default build (10 traces up to date, 16 replays ingested in 0.1-0.5 s each, no parse or ingest failure) and
`--check` (exit 0, nothing stale): 26 records (10 battles_tv, 16 battles_tv_replay). Duplicates: DUAHLFW = the
offside trace, DUCURTR = the interchange Play With Fire trace, dreadbloon 230343 = 152830 (as before). Per room
(duplicates not counted): room unknown 7 (traces), Assault_Custom_Club 4 (3 replays + the offside trace), Lead_Club 3
(2 + the interchange trace), Assault 2, BFB 2, CardBattle_Yellow_Club 1, Ceramic_Club 1 (pro), Defense 1, MOAB_Club
1, White 1. Tables over every human player: 23 matches in 14 groups. **Pro tables: 8 matches in 4 groups** (the 7
room-unknown traces + DUSSYYH; 15 left out by room): Arena/Default 3, Arena/FreePowerups_BoostsOnly 2,
Arena/Speed_Bananza 2, Assault/Tournament_Assault 1.

### f. Open

1. The pro filter keeps every older trace as "room unknown": 7 of the 8 pro-table matches. Drop them, or keep until
   ZOMG-room replays exist?
2. `Ceramic` passes the default words though Ceramic_Club is presumably below the ZOMG Superdome: keep "ceramic" in
   `PRO_ROOM_WORDS` (bloonsim/btv/session.py, not edited here)?
3. The ruleset inference is tested on these 16 files and two traces only; a SuddenDeath or Tournament room would be
   mislabelled (no observable test). The dylib could also write the metadata's `match_game_mode_string`
   (`SMatchMetadata + 0x18`) into the meta file (recorder.cpp, not edited here), which would make the mode exact.
4. `decision.loadouts.pro_players` and `tools/pro_holdout.py` read `HUMAN_KINDS` (now with replays) but select by
   rank, so replay records (no rank) do not reach them; neither skips duplicates.

### g. cash_before / income_before from the GT series (branch replay-cash, 2026-10-31)

Before: every replay send and action had `cash_before = income_before = None`, so all 4357 rush events of the 310
replay records were unscorable (`bounds fit --loo`: "no held-out rush scored") and the pro lines had no cash gates.
Now (`record.py` [cash], `REPLAY_EXTRACTOR_VERSION` 3, so the next `build_dataset.py` re-extracts every replay): for a
decision of player p, the last GT of p before it **in message order** (a decision's tick comes from its arrival time
and can lie a few ticks past the GT that already holds it; by tick order, validation 1's no-farm row is 85.6 %
exact instead of 88.4 %), plus
p's own decisions after that GT: placements / upgrades at the GameData price (`buy_price`, x1.5 inside the
opponent's 15 s Price Gouge), sells at SellPriceModifier of the priced spend, sends' cost and eco x
BloonSpawnIncomeMul x BonusIncomeMul (income clamped), plus each payout crossed (the GiveCashTimer recurrence with its
phase fitted per player on the GT intervals, `fit_payout_shift`: shift 0 for 335 players, +1 for 252, 60-120 ticks for
13); before the first GT the ruleset's starting cash / income. A span with an unpriced purchase leaves None. Fill on
the 310 replays: 122109 of 122109 sends (121365 with a positive income), 224611 of 224632 actions; rush events
3436, of which 3249 have cash_before and a positive income_before (cash / income at the rush p25 1.2, p50 2.6, p75
4.7). Not seen: bananas and other cash from towers / powers between the GT and the decision, aura discounts,
Defense-mode eco buys, CardBattle prices.

**Validation 1, the sender's own ledger** (scratch `selfcheck2.py`): predict every GT of a player from the previous
one with the same model (the worst case of a cash_before: ~120 ticks stale), 310 replays:

| GT interval | n | exact (< $1) | within $50 | median | p90 | mean (signed) |
|---|---|---|---|---|---|---|
| players without a farm | 44090 | 88.4 % | 90.8 % | 0 | 30 | -8 |
| same, Arena / Assault only | 42405 | 89.1 % | 91.3 % | 0 | 5 | -8 |
| players with a BananaFarm / MonkeyFarmer | 93323 | 57.4 % | 58.0 % | 0 | 600 | +451 |
| income, all players | 137413 | 95.4 % | 97.8 % | 0 | 0 | +5 |

A farm player's cash_before is low by the bananas collected since the GT (+$451 per 2 s interval on average). Of
179175 priced purchases / sends, 3862 (2.2 %, 3171 of them by farm players) have a cash_before below their own price.

**Validation 2, the three traced twins** (scratch `validate.py`; sends paired by player, bloonset and tick within 40
after the crosscheck offset; place / upgrade by type, tower and tiers), |replay - trace|:

| | n | median | p90 | max | within $50 |
|---|---|---|---|---|---|
| DUAHLFW sends / place+upgrade cash | 1 / 269 | 15660 / 5950 | - / 14100 | 15660 / 21275 | 0 / 4.8 % |
| DUAXCUA sends / place+upgrade cash | 78 / 71 | 90 / 210 | 1000 / 740 | 1900 / 2400 | 46.2 / 33.8 % |
| DUCURTR sends / place+upgrade cash | 2582 / 2101 | 450 / 1700 | 6648 / 18240 | 18690 / 71100 | 12.0 / 23.0 % |
| pooled sends cash / income | 2661 | 414 / 28.8 | 6216 / 57.6 | 18690 / 93.6 | 13.0 / 74.9 % |
| pooled place+upgrade cash / income | 2441 | 1900 / 0 | 17670 / 0 | 71100 / 60 | 21.3 / 100 % |

**The trace is not the reference here**: all three are spectated (`battles_tv`), and a spectator's cash for a player
is its network copy, which shows a purchase only when the next GT arrives. Without the own-purchase correction (the
bare GT plus payouts) the replay values agree with the trace within $50 for 80.0 % of the sends and 77.1 % of the
place / upgrade actions (median 0), against 13.0 / 21.3 % corrected. Example: DUAHLFW slot 0 buys two $250 Heli
upgrades at replay ticks 855 and 893 after a GT of 700; the trace says 700 before both, the corrected values are 700
and 450, and the next GT (959) says 200 = 700 - 250 - 250. The exact check is validation 1 on the sender's own GT.

Unlocks: the opponent priors' rush threshold, `cash_over_income` and `bounds fit --loo` on replay groups; the pro
lines' cash gates (`prolines`, sequences `cash_before`). Open: banana income (no value in event 31); a nearer-sample
choice (backward from the next GT) would halve the farm bias's staleness.
