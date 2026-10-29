# Battles TV replay format (BTD Battles 1, Steam/macOS 6.24)

Static RE of `game_data/bin/BTDB-Steam` (x86_64; same sha256 as the installed app, checked by `capture.py selftest`).
All addresses are unslid VM addresses in that binary. Nothing here was observed at runtime yet. No real replay has
been captured, so every claim is from disassembly and is marked where it is inferred.

Code: `bloonsim/replay/format.py` (decoder/encoder), `bloonsim/replay/parser.py` (timing, metadata),
`bloonsim/replay/mapping.py` (sim actions). Tests: `tests/replay/` (synthetic files built with `struct` from this
document).

## 1. Where the bytes come from

| step | function | address |
|---|---|---|
| list / metadata JSON per replay | `CReplayManager::ParseReplayJSON` | 0x100317dca |
| request the file | `CReplayManager::RequestReplayData` | 0x100315814 |
| URL | `NKEndpoints::GetReplayFileUrl` = base + "/" + skuType + "/" + matchID; base for cluster 3 = `https://replays-static-api.nkstatic.com` (others are staging) | 0x10084acd0 |
| download to disk | `NKFileClient::Download`; save path `NKFileClientImpl::ConstructSavePath` = download dir + md5("url:"+...) + "/" + file name | 0x1008322b2 |
| read back | `CReplayManager::RequestReplayDataResponse` -> `CBaseFileIO::OpenFile(dir/filename)` | 0x100315ee2, 0x1003162ea |
| deliver | the `std::function` `OpenReplay` passed (`boost::bind(&DownloadedReplay, screen, _1, _2, replay)`; `__func` vtable 0x100c1b1b0, operator() at +0x30, bound `CReplay` at `__func+0x20`), called with the bytes; the recorder's `replay` feature hooks this slot (docs/live/REPLAY_DUMP_2026-10-29.md) | 0x100316215, 0x10038b556 |
| store | `CReplaySelectScreen::DownloadedReplay` copies the bytes into `CReplay+0x290` (std::vector<u8>) | 0x100388738 |
| play | `EnterPendingReplay` -> `CSpectateClient::DigestReplay(CReplay*)` -> `CGameScreen::EnterSpectateGame` | 0x1003897e2, 0x1000ef82a, 0x1004c139a |

There is no decompression or decryption between the download and `DigestReplay`. The file on disk is the container
in §2 (unless the HTTP layer stores a still-gzipped body; `parser.maybe_decompress` accepts gzip/zlib to be safe).

The download dir on this machine is `~/Library/Application Support/Steam/userdata/<steamid>/444640/local/Data/Cache/`
`com.ninjakiwi.link/<md5>/<file>` (index file `cache.files`). On 2026-10-13 it held only profile/guild/skusettings
files (DGDATA-encrypted). **No cached replay was found** (`capture.py scan`: 0). It is unknown statically whether
replay files are deleted after reading, or were simply never downloaded on this account.

`CReplay` (built by `ParseReplayJSON`): +0x0 matchID (std::string), +0x18 state, +0x30 `SMatchMetadata` (map string
at +0; starting round +0x60; starting money +0x64; players[2] at +0x160, stride 0x68, name first), +0x260 createdAt,
+0x268 updatedAt, +0x270 viewers, +0x290 data vector (begin/end at +0x290/+0x298).

## 2. Layer 1: container (`DigestReplay` @0x1000ef82a)

Little-endian:

```
u32 header_len; char header[header_len]     // read and ignored (probably a version string; unverified)
u32 header_u32                              // ignored
u32 count
count x {
    f64 time                                // seconds, recording clock shared by both clients
    u32 client                              // 0 or 1; DigestReplay skips messages with client > 1
    u32 len; u8 payload[len]                // one CNetworkMessage (§3)
}
```

For each message: `ReceiveMessage(&clients[client] (stride 0x318), msg, (float)time)`. The asserts are "Replay has no
data" (empty vector) and "Error parsing replay data" (short read). Bytes after the last message are ignored.

## 3. Layer 2: CNetworkMessage

A message is a list of parts: strings are `u32 len + bytes` (`CNetworkMessage::Add(string)` @0x1000e2414;
`Retrieve` @0x10005f9c0, cursor at +0x2c), and scalars are raw (`Add<T>`). The first part is the tag.

| tag | class | wire after the tag | event type (`GetEventTypeForMessage` @0x10005c2e7) |
|---|---|---|---|
| `GE` | `CGameEventNetworkMessage` (ctor @0x100060c18, Deserialize @0x100060d44) | `u32 len; body` (§4) | the body's own type |
| `GT` | `CGameNetTickMessage` (ctor @0x10022340c, Deserialize @0x100059c3c) | see below | 38 GameNetTick |
| `PD` | `CPlayerDefeatedMessage` (Deserialize @0x100060164) | `u8 reason; u8 flag` | table @0x100b0f470 {0:21, 1:22, 2:22, 3:21} |
| `RPLYD` | `CReplayedMessage` (@0x1000607ae) | `f32 time; u32 client; u32 n; inner message[n]` (live spectating) | inner's |
| `DC` / `DCD` / `DHR` / `TKR` / `SJRR` / `SSM` | connection / spectator control | not decoded | 2 / 43 / 42 / 44 / 54 / 59 |
| `FIN`, `ERPLY` | end of stream / replay error | not decoded | - |

**GT net tick**, sent by `CPlayerGameController::NetworkTick` @0x100223066, is delta-encoded:

```
f64 game_time          // CGameProfile+0x28, the sender's match clock (s)
u32 flags
[bit0] u32 ping_ms
[bit1] f32 process_multiplier   // CGameProfile+0x30
[bit2] u32 round                // CGameProfile+0x148
[bit3] f64 cash                 // CGameProfile+0xe0
[bit4] f64 income               // CGameProfile::GetBaseIncome
```

`Deserialize(msg, prev)` copies the previous tick first, so a field that is absent keeps its last value. The parser
carries values forward per client.

## 4. Layer 3: game event bodies (`GE`)

The body is `u32 type` followed by the fields of that type, read from a `std::stringstream`. Names come from
`GetNetworkEventName` @0x10005d681 (jump table @0x10005da10, types 1..66). Type -> struct is in
`NetworkMessageTranslator` @0x1000570bc (jump table @0x100059b24). Field layouts come from the `S*::Deserialise`
functions @0x100059fd0..0x10005c092 (`Serialise` @0x10005db94..0x10005f530 writes the same order). Strings inside a
body are `u32 len` (≤ 0xffff) + bytes (`SerialiseTypeHelper<string>::read` @0x10006235a). A body that is too short
leaves default values in the game; the parser reports it as `ok=False`.

Every client stream holds the messages *that* player sent ("Opponent..." is from the receiver's point of view).

| type | name | fields (wire order) | consumer / notes |
|---|---|---|---|
| 1 | SendingPlayerInfo | 6 x str (first = name), u32, 7 x f64, u8, u8, 3 x u32, [u32, u32, str, f64, str, str, u32 n<0x23, n x str] | @0x100059fea; field meaning mostly unknown |
| 7 | ChangeMap | str map | |
| 8 | OpponentLoaded | u8 | ready flag |
| 9 | OpponentSyncRetrieved | i32 lives | @0x10021d242 sets CGameProfile+0xbc; sent on damage |
| 13 | HostStartingARound | f64 host_time, u32 round, u32 seed | `HandleHostStartingARound` @0x1004dbd36 |
| 14 | OpponentRoundComplete | u32 round | |
| 15 | OpponentBuiltATower | u32 id, u64 tower_flag, f32 x, f32 y, u32 seed, u32 value, vec<u32> subtower_ids (≤200), i8 tier_p1, i8 tier_p2 | `HandleEvent(15)` @0x10021c3dc: id -> tower+0x110; seed -> +0x330 (mod 2^31-1); value -> +0x1b4/+0x1bc; x,y relative to the field centre |
| 16 | OpponentSoldATower | u32 id | @0x10021c7e4 |
| 17 | OpponentUpgradedATower | u32 id, i16 tier_p1, i16 tier_p2, u32 unknown | @0x10021c83c; absolute tiers after the upgrade |
| 18 | OpponentSentBloonWave | u32 bloonset_flag, u32 wave_id, u8 camo, u8 regen | `CGameScreen::HandleSentBloonWave` @0x1004dcf4e -> `CRoundManager::SendBloonWave` |
| 21 / 22 / 43 | OpponentDied / Surrendered (u32) / DisconnectGone | - | game end (mask 0x80000600000 @0x1000ef6d4) |
| 23 | OpponentTowerTargetModeChanged | u32 id, u32 mode_flag | @0x10021d0b8 `SetTargetMode` |
| 24 | OpponentFlightPathChanged | u32 id, u32 path | |
| 25 | OpponentUsedAbility | u32 id, u32 ability_index, u8 aircraft | @0x10021d4b6; aircraft=1: id is a subtower |
| 26 | OpponentTargetPositionChanged | u32 id, f32 x, f32 y | @0x10021d2a6; x,y relative to the **tower** |
| 27 | OpponentMovementPositionChanged | u32 id, f32 x, f32 y | |
| 28 | OpponentPatrolPositionChanged | u32 id, f32 x1, y1, x2, y2 | |
| 29 | OpponentRedeploy | u32 id, 3 x u32 | |
| 30 | OpponentOverclock | u32 id, u32 target_id, u32 | |
| 32 / 33 | OpponentActivatedTowerBoost / BloonBoost | - | @0x10021ea44 / 0x10021eab2 (PowerUseTracker category 3 / 4) |
| 41 | OpponentLobbyLoaded | u32, str, str | ready flag |
| 49 | OpponentActivatedTowerMegaBoost | u8, u32 | @0x10021eb1e |
| 51 | OpponentPlayedAPower | u32, u64 power_index, u32 target_tower_id, f32 x, f32 y, u32 target_player | -> `FirePowerTasks` @0x10021de72; x,y relative to the field centre |
| 57 | OpponentDeclaredMonkeyFarmers | u32, u32 | ready flag |
| 59 | SpectatorStats | u32 viewers, u32 likes | |
| 60 | OpponentDeclaredLoadout | vec<str> towers (≤5), vec<str> powers (≤3) | |
| 65 | OpponentTowerSwitchedHand | u32 id, u8 hand | |

The rest (3-6, 10-12, 19, 20, 31, 34-37, 39-40, 44-48, 50, 52-56, 58, 61-64, 66) are in `format.EVENT_FIELDS`.
Their field names are positional (`u0c`, `d10`, ...) where the meaning is unknown.

### Name tables (`CFlagStringConvertor`, `FlagToString` @0x100094b0c)

Mode 0 = bit flag (name index = highest set bit); mode 1 = direct index.

* Tower types: 52 names, bit flags (`CTowerFactory` @0x10003605c, LoadCategory @0x100036c30). Bit 0 is TestTower,
  bit 1 DartMonkey, bit 14 BananaFarm, bit 15 MortarTower, and so on.
* Target modes: 11, bit flags (First=1, Last=2, Close=4, Strong=8, ...).
* Bloonsets: 26, bit flags (`<UnknownBloonSet>` bit 0, RedGroup1 bit 1, ... ZOMGGroup1 bit 25; @0x1000c1d46).
* Powers: 78, index mode (TestPower=0 ... TrackPower_RedHotSpikes=10 ... TowerPower_Boost=38 ... BLANK=77;
  `CPowerFactory` @0x1000397c8, LoadCategory(mode 1) @0x10003a91e).

The full lists are in `format.TOWER_TYPES / TARGET_MODES / BLOONSETS / POWER_TYPES`.

### Coordinates

Event 15 and 51 positions are relative to the centre of the sender's field rect (`HandleEvent(15)` @0x10021c4ac adds
the midpoint of rect +0x68..+0x74). Side-local = wire + (120, 160); Spike Storm's data placement [120,160] agrees.
Event 26 is relative to the tower, so side-local = tower position + wire.

## 5. Timing and tick base

* **Spectator playback.** `ReceiveMessage` @0x1000ef6a2 translates a message immediately while that client is not
  ready yet; flags +0x80..+0x83 are set by events 1, 41, 8 and 57. During that phase it records +0x90 = time. After
  that, messages go into a deque at +0x2b8. `DigestReplay` sets both clients' start offset
  +0x8c = max(c0.+0x90, c1.+0x90).
* **Release.** `CSpectateClient::Process(dt, clock)` @0x1000eed50 (release at @0x1000eee13) releases a queued message
  when `time - offset <= clock`. Here `clock` = `CGameScreen+0x1288`, advanced by `ProcessSpectating` @0x1004cb506.
  So `t_rel = time - start_offset` is when the spectator applies a message.
* **Parser tick base (`net_tick`, default).** Each GT carries the sender's own match clock. For a message from client
  c, `game_time = time - (gt.time - gt.game_time)`, using c's latest GT at or before it (the first GT for earlier
  messages). Then `tick = floor(game_time / DT + 1e-4)` with DT = 0.016666668 (f32 step, `CGameScreen+0x1120`). This
  removes per-client relay/latency offsets. Without GTs, game_time falls back to t_rel. `tick_base="spectate"` always
  uses t_rel.
* *Inferred, not verified:* that `time` is the relay's receive time (not the sender's clock), and that GT game_time
  starts at 0 at round 1 start. Check both on the first real dump: `game_time` at the first event-13 should be about
  the round-start time.

## 6. Mapping to `bloonsim.match.actions` (`bloonsim/replay/mapping.py`)

| event | action |
|---|---|
| 15 | `PlaceTower(name, x+120, y+160)`, plus `UpgradeTower` per tier already present in the build event |
| 16 | `SellTower(id)` |
| 17 | `UpgradeTower(id, path)` for each tier step from the last known tiers to the new tiers |
| 23 | `SetTargeting(id, mode name)` |
| 26 | `SetAimPoint(id, tower_x + x, tower_y + y)` |
| 25 | `UseAbility(id or parent of subtower, ability_index)` |
| 24 / 27 / 28 / 29 / 30 / 65 | `TowerCommand(id, "flight_path" / "movement_position" / "patrol" / "redeploy" / "overclock" / "switch_hand", args)` |
| 18 | `SendBloons(bloonset name, camo, regen)` |
| 32 / 33 / 49 | `ActivatePower("TowerPower_Boost" / "BloonPower_Boost" / "TowerPower_MegaBoost")` |
| 51 | `ActivatePower(name, x+120, y+160, target_tower_id or None)` |

Tower ids are the game's ids (`CBaseTower+0x110`). `remap_tower_ids(action, {game_id: sim_id})` rewrites them.
`ReplayAction.place_ref` points at the PlaceTower that created the referenced tower.

Interface for the diff tool: `parse_replay(bytes)` / `load_replay(path)` returns a `ParsedReplay`, with:

* `.metadata`: map, players (name, loadout, ready time, final lives/round, lost), winner, end_reason,
  rounds_reached, start_offset, sha256.
* `.action_tuples()`: `[(tick, player, action)]`.
* `.stamped_actions()`, `.events(*types, client=)`, `.net_ticks(c)`, `.lives_timeline(c)`.

## 7. Open questions (need one real dump)

* Meaning of the container header string and header_u32.
* Whether the cache keeps replay files (if not, use the hook; see RUNBOOK). Since 2026-10-29 the recorder dylib's
  `replay` feature copies the bytes in-process, no debugger (docs/live/REPLAY_DUMP_2026-10-29.md).
* The exact epoch of GT game_time relative to round 1, and whether event-15 `value` is the price paid.
* Fields of SendingPlayerInfo beyond the name.
