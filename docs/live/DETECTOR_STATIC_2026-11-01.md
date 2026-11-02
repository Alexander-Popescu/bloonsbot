# The client's cheat detector and the manual aim, read from the binary (2026-11-01)

Static analysis of the 6.24 Steam / macOS binary copy (`game_data/bin/BTDB-Steam`, UUID
`6F1F6F1D-B5F9-3757-842F-A9EBAF662F59`). No game launch, no debugger. Method: a whole-text disassembly
(`xcrun objdump -d -C --x86-asm-syntax=intel`) and the symbol table (`xcrun nm -n -C`), searched for callers and
cross-references; every address this document relies on is pinned by a row in `tools/trace/gen_layout.py`
(`EVIDENCE` rows `input.*`, `tm.*`, `am.*`, `mts.*`, `hack.*`, `hash.*`, `anal.*`; `VTABLE_SLOTS` for the `CInput`
slots; `STRINGS`; `CONSTANTS`), so `gen_layout.py --check-only` fails if a future build moves them.

Questions answered: B3 (what gesture aims the Dartling and the Mortar; does a mouse move alone steer the Heli), B1
(what the client's own hack detector looks at and what happens when it fires), B2 (what the data hash covers and
where it goes), B4 (what the client reports about input and timing). The owner's question behind them is in
`docs/live/ACCOUNT_SAFETY_2026-11-01.md`: can the read-only dylib and in-process input trip the detector?

## Verdicts in ten lines

1. **B3, known.** A plain mouse move (no button) aims every Dartling-family tower and steers a FollowPlayer Heli.
   No selection, no click, no drag. The Mortar needs its target screen: select the tower, open the target screen,
   press and release on the map point.
2. **B1, known.** The client's detector has six triggers: an encrypted value whose two copies disagree (memory
   editing), profile counters above fixed caps at the end of a match, cash that did not drop after an upgrade
   purchase, a money or income change above 300000, a lives gift of 1001 or more, and a flag the server sends in
   the account data. Nothing looks at code, vtables, loaded libraries, frame timing or input.
3. **B1, known.** The dylib changes none of these: it writes no game value, patches no code, changes no file. The
   detector cannot fire because of it. The vtable swaps in `__DATA,__const` are not inspected by anything.
4. **B1, known.** A first detection in an online match sends `CLostGameEvent` (automatic surrender), the bits go
   to Ninja Kiwi analytics (`DetectedHack`), into the profile save (`DetectedHacks`), into every matchmaking
   request (the hacker pool is client-reported) and into the version string. The server can also set the flag
   (`NK_ACCDATA` / `0x0A` in the bank data) and lift it (amnesty event).
5. **B2, known.** `CalculateDataHash` is an MD5 of `Assets/data.jet` plus two constants, computed once at start.
   A 64-bit part of it is sent with leaderboard scores, matchmaking bucket requests and tournament calls, and set
   as the `Build` key on every analytics event. The dylib does not touch `data.jet`, so the hash is the stock one.
6. **B4, known.** The client sends 139 analytics event names. None concerns the mouse, clicks, input timing or
   reaction times. What it does send per match: `startGame`, `towerPlaced` (position, cost, money before / after),
   `towerUpgraded`, `towerSold`, `sendBloon`, `receivedBloonWave` (type, count, round, send offset, opponent id),
   `usedPowerUp`, `roundStarted`, `roundTimeCheck` (both players' round and game clock at configured rounds),
   `gameTimeCheck` (duration), `endGame`, `disconnectedGame`.
7. **B4, known.** The opponent's client reports our impossible actions to Ninja Kiwi: `opponentInvalidTowerPlacement`,
   `opponentPlayedPowerNotInLoadout`, `opponentPlayedPowerWrongSide`, `opponentPowerOveruse`,
   `opponentTowerUpgradeFailed`. The bot never does these (it issues real input the client validates), so none fires.
8. **B4, known.** `roundTimeCheck` and `gameTimeCheck` compare game clocks and wall time; the bot runs the real
   client at real speed, so they are consistent. The dylib's hooks add microseconds per frame; the clocks it
   compares are the game's own.
9. **Unknown, outside the binary.** What the server does with the analytics, the data hash and the hack bits
   (manual review, automatic flags on win rate or volume) cannot be read from the client. The public evidence on
   that is in the account-safety report.
10. **What changes in the account-safety report.** Channel "client integrity / injection" moves from "medium,
    unknown" to **low, known**: the client has no code or library integrity check, and the only client-side
    detector looks at values the dylib never writes. The human-report channel stays the main risk.

## B3. The manual aim and the cursor

### What sets the aim point

`CBaseTower::SetManualTargetPosition(CVec2, bool)` @0x1002b2430 is called from seven places: `CTowerManager::Input`
@0x10016e33e (the live cursor, below), `CManualTargetScreen::Input` @0x1004e4d43 (the Mortar's target screen),
`CTowerManager::SetManualTargetPositions` @0x10016e21b (every ManualPassive tower at once, used by the mirror),
two network handlers (event 15 per tower, event 26 for all; the opponent's mirror of our towers),
`CGameProfile::Load` (restoring a save) and `tower_placement::set_tower_position` (placement).

`CTowerManager::Input(SGameTime const&, IBasePointers*)` @0x10016e238, every frame:

```
10016e253  mov edx, 0x1 ; call CInput::GetPosition(0, 1)        point = the pressed / dragged point (type 1)
10016e281  mov edx, 0x4 ; call CInput::IsTouch(0, 4)            touch 0 in hover state?
10016e295  mov edx, 0x2 ; call CInput::GetPosition(0, 2)        if so: point = the hover point (type 2),
10016e29f  movlps [rbp-0x28], xmm0                              written over the same stack slot
10016e2e0  call CMap::IsOutOfBounds(point, 1.0)                 outside the map: nothing
10016e306  cmp dword ptr [rsi+0x244], 0x80                      for every tower in mode 0x80 (ManualPassive)
10016e32a  call CTowerManager::_HitTestTower(point, tower, ..)  not when the point is on the tower itself
10016e33e  call CBaseTower::SetManualTargetPosition(point, 0)   aim it
```

There is no selection check and no button check: all ManualPassive towers (the Dartling Gun family) follow the
point every frame. `CAircraftManager::Input` @0x100101ebc uses the same two reads (0x100101edc, 0x100101ef4,
0x100101f0c) for FollowPlayer (mode 4) aircraft and calls `SetMovementTarget`.

### Where the point comes from

`CInput` keeps six touch records of 0x58 bytes: `+0x8` id, `+0xc` state bits (1 pressed this frame, 2 held, 4
hover, 8 released), positions `+0x10 + 8 t` for type `t` (0 first, 1 current held, 2 hover, 3 release), `+0x54`
pointer type (1 = mouse). The game view's handlers map onto the `CInput` vtable (0x100c55d30):

| handler | CInput slot | effect |
|---|---|---|
| `-[NSGLView mouseDown:]` 0x1008b9011 | +0x10 `SetFirstTouch(0, x, y, 0xff, 1, 1.0)` @0x1008b9088 | state = 1 \| 2, hover cleared; point to types 0 and 1 (0x100850d03, 0x100850d15) |
| `-[NSGLView mouseDragged:]` 0x1008b92a9 | +0x18 `SetContinuedTouch` @0x1008b930e | held (bit 2): point to type 1 |
| `-[NSGLView mouseMoved:]` 0x1008b933d | +0x18 `SetContinuedTouch` @0x1008b93ba (same slot) | not held and pointer type 1: state \|= 4, point to type 2 (0x100850e5d, 0x100850e62) |
| `-[NSGLView mouseUp:]` 0x1008b9155 | +0x20 `SetReleasedTouch` | state 8; `EndOfFrame` then sets a mouse touch back to hover 4 (0x100851484) |
| `-[NSGLView rightMouseDown:]` 0x1008b9149 | none | the function is empty (0x1008b914d `pop rbp; ret`) |

The coordinates are the view's `convertPoint:fromView:` result divided by `inputScale`, exactly what the dylib's
in-process `mouseMoved:` delivers (`tools/trace/recorder.cpp` input drain; the `MOVE` command).

### What this settles for the aim actuator

* `SetAimPoint` for a Dartling = ring `MOVE` commands (`mouseMoved:`) to the field point while no button is down.
  The Heli follows the same moves. Nothing to select, nothing to click. The point must be inside the map, and a
  move that lands on a Dartling's own footprint does not re-aim that Dartling.
* Verification: `CBaseTower+0x264/+0x268` (`manual_x/y` in the trace, format v3) in the next frame.
* The Mortar (ManualActive 0x40): `CManualTargetScreen::Input` @0x1004e4cd2 waits until touch 0 is neither held
  (state 2) nor hovering (state 4) after it saw one (+0x200 latch), sets the screen's reticle point and unloads
  itself (0x1004e4d43 .. 0x1004e4d4f). So: select the Mortar, open its target screen, press and release on the
  point. The screen opens from the upgrade panel's target button (not traced here).
* The opponent sees our aim moves: `CBaseTower::NetworkTick` @0x1002b448a sends the point as a network event
  whenever the dirty flag +0x108 is set, and the mirror applies it (events 15 / 26). A cursor that teleports once
  per decision shows in the opponent's replay as such; the actuator should move it in human-like steps.

### What it does not settle

* The game's `inputScale` / `inputOffset` on the real window (the view's ivars): the first Training run measures
  them (the dylib logs the window frame already).
* Whether a hover move is delivered while the game window is not the key window: AppKit sends `mouseMoved:` only
  to the first responder of the key window when tracking is on; the dylib calls the handler directly, so this does
  not apply to the ring, but it does to a human's mouse.

## B1. The client's hack detector

### The event chain

Every detection constructs `CEvent_HackDetected(int bits, string name, string "unknown")` @0x10024fb2c and sends
or queues it. `CBloonsTD5Game::HandleEvent(CEvent_HackDetected*)` @0x10002c3fa ORs the bits into the heap int
`*_hackPointer` (0x10002c471; the global pointer is at 0x100d71d00, allocated by `InitHackPointer`), sends the
analytics event `DetectedHack` with `Hacks` = the mask and `varname` = the name (0x10002c4ca .. 0x10002c4fc), and,
for a bit not seen before, raises `CEvent_FirstTimeHackerDetected` (0x10002c887). `CGameScreen::HandleEvent
(CEvent_FirstTimeHackerDetected*)` @0x1004db0e0: if the local slot is set (+0x1070 != -1) and the match is online
(+0x6c4), it sends `CLostGameEvent` (0x1004db139): the automatic surrender the fan wiki describes.

### The six triggers

| # | where | condition | bits / name | can the dylib cause it? |
|---|---|---|---|---|
| 1 | `CCryptVar<T>::Get` (e.g. int @0x1000105d8): two XOR-keyed copies compared at 0x1000105fd; mismatch -> `CryptVar_HackDetected(name)` @0x10074e5c5 | a value changed in memory without going through `Set` (a memory editor) | 8, the variable's name; at most 3 events per process (0x10074e5d2) | **No.** The dylib reads the copies and decrypts them itself; it never writes one. |
| 2 | `CBloonsTD5Game::DataSpotCheck(int&)` @0x1000354ba, called from `CEndGameScreen::Init` @0x1001de2b9 and `CWinScreen::Init` @0x1005471e8 | profile `CCryptVar<u64>` values (profile object +0x40, +0x60, +0xe0, +0x100) above fixed caps (0x5571c795 .. 0x5571c7a3 + arg, 0x35671cbc8); gated by `gs_bShouldCheck` and only while no bit is set yet; the `int&` is mixed with a pseudo-random so the caller can tell the function ran (0x331 / 0x147 compare: an anti-patch of this one function) | 0x100, `InvalidData1` / `InvalidData2` / `InvalidData3` | **No.** The caps are on account counters; the dylib does not write them and does not patch the function. |
| 3 | `CTowerUpgradeScreen_Phone/_Tablet::ButtonPressed` (0x10066a01e, 0x1006cb30e and two more sites each) | after `CGameProfile::RemoveMoney(price)` the cash `CCryptVar<double>` still equals the cash before (frozen cash); and a value of 300001 or more at 0x10066aa15 | 0x100, `unknown` / `tu_p` / `tu_t` | **No.** The bot buys through the real button; the cash drops. |
| 4 | `CMoneyChangeTask::FireAt` 0x1005976c6, `CIncomeChangeTask::FireAt` 0x10062e47b | a money / income change above 300000 (constant 0x100b246f0) | 0x100, `ic` | **No.** Game-generated amounts only. |
| 5 | `CGameProfile::AddHealth` @0x100247fb9 | 1001 or more lives at once | 0x100, `AddHealth` | **No.** |
| 6 | `CBloonsTD5Game::HandleEvent(CBankDataAvailable*)` @0x10002ac75 | the server's bank data carries hack bits | from the server | **Not by the client.** This is the server's decision (manual flags by support, server-side checks). |

Nothing in the binary hashes its own code, walks the loaded images (`_dyld_image_count`, `_dyld_get_image_name`,
`ptrace`, `task_for_pid`, `sysctl KERN_PROC` are not imported), inspects vtables, or measures frame or input
timing for detection. The anti-patch on `DataSpotCheck` is the only code-integrity device, and it covers that
function alone.

### Where the flag lives and who reads it

* **Runtime:** `*_hackPointer` (bits). `ClearDetectedHacks()` / `ClearDetectedHacks(mask)` @0x1000eca55 /
  0x1000eca68 clear it; `CMainMenuScreen::ProcessHackerAmnesty` @0x1005bd455 calls them from the server's amnesty
  event (`HackerAmnestyEvent`, analytics `hackerGivenAmnesty`).
* **Save:** `CPlayerProfileV1::Save` @0x10026a983 writes `DetectedHacks` = the bits into the profile JSON;
  `CPlayerProfileV1::Apply` @0x10027f03e ORs a saved `CCryptVar<uint>` (profile +0x1150) back in. The flag
  therefore survives a restart and travels with the cloud save.
* **Server:** `GetTreatPlayerAsHacker_Internal` @0x10002ce76 first asks the bank data for `NK_ACCDATA` / `0x0A`
  (0x10002cec5): a negative value means "not a hacker" (amnesty), a positive one "hacker"; only without a server
  value does it fall back to `*_hackPointer != 0` (0x10002cf08). The result is cached per frame
  (`gs_bRefreshHacker`, cleared in `DrawView` 0x100021ed7).
* **Matchmaking:** `CLiNKMatchmakingScreen::LookForQuickMatch` @0x1002927d8, `RequestPrivateMatch`, `JoinMatch`,
  `Tournament::BuildMatchBlueprint`, `Invites::Listener::BuildPrivateMatchmakingBlueprint`,
  `CLobbyScreen::InviteOpponent` all copy `*_hackPointer` into the `CMatchmakingBlueprint`: the hacker pool is
  requested by the client itself.
* **Visible signs:** `UpdateVersionString` @0x10002cf97 changes the version text when bit 0x20 is set;
  `CReportPlayerScreen::HandleButton` and `SendStartSessionEvent` @0x1005c35d2 attach the bits to the
  `reportPlayer` and `startSession` analytics events.

### What this settles for the bot

* The read-only dylib cannot trip the client's detector: every trigger is a value the dylib never writes or a
  server decision. This closes the "client integrity / injection" channel of the account-safety report as **low**.
* In-process input is indistinguishable from real input to every check above: the upgrade-screen check sees the
  cash drop, the placement goes through `TryPlaceTower`, powers through `CPowerButton::UsePower`.
* The hacker pool and the flag are driven by the server's `NK_ACCDATA` value and by manual flags; the client only
  reports. That is where a human report lands (`reportPlayer` carries `metaData`), which is why the report channel
  stays the main risk.

### What it does not settle

* The server side: what Ninja Kiwi does with `DetectedHack`, `roundTimeCheck`, the data hash, `reportPlayer`, win
  rates and volume. Not readable from the client.
* The exact meaning of bits 0x20 and 0x40 (0x40 is handled specially by the amnesty code: `cmp ebx, 0x40`
  0x1005bd463) and of the server-set bits.

## B2. The data file hash

`CBloonsTD5Game::CalculateDataHash()` @0x10001ca5c opens `Assets/data.jet` (0x10001caff), MD5s the whole file in
1 KiB reads (0x10001cb53), turns the digest into hex, appends the hex of the constants `0xbaadf00d` and
`0x11797c280815fb56` (0x10001cbd7) and hashes the result again; `GetDataHash` returns it. `LoadContent` calls both
at start (0x10001d3df, 0x10001d3ee), converts a slice of the hash to a 64-bit number and stores it with
`SetDataHashPartial` (0x10001d5a8) in `_g_DataHashPartial` (0x100d71ec8), then sets it as the analytics key `Build`
(0x10001d5e6). `GetDataHashPartial` is read by `MatchmakingBuckets::CExpansionSchedule::GetBucketsAtTime`
@0x10007ec08, `NLeaderboard::SubmitScore` @0x1006d3d2d, `CInGameState::ApplyConfiguration` @0x10057aef6, the
tournament screens and services (6 sites) and `PowerUnlockPopupScreen::HandleButton`.

`NKFileClient::GetCachedFileDataHash` (0x10080b1f4) is a different thing: the hash of a downloaded settings file
(`NKSKUSettingsImpl`), used for cache validation.

What it settles: a modified `data.jet` changes a value the server sees on the first leaderboard submission,
matchmaking bucket request or tournament call, which fits the player report "flagged when entering a public
match". The dylib does not touch `data.jet`; the hash the bot's client sends is the stock one. Not settled: whether
the server compares it (it is sent; the comparison, if any, is server-side).

## B4. What the client reports about input and timing

The 139 analytics event names (all `DGAnalyticsData` constructions, resolved from the disassembly; scratch tool
`anal.py`) contain nothing about the mouse, clicks, input timing or reaction delays. The match-related events and
their keys, where read:

| event | sent by | keys |
|---|---|---|
| `startGame`, `powerLoadout`, `highTierPlay` | `CGameScreen::Init` | not read |
| `towerPlaced` | `CTowerPlacementScreen::TryPlaceTower` | `loc_x`, `loc_y`, `energy_cost`, `use_count`, `game_time`, `towerID`, `free`, `cost`, `round`, `moneyBefore`, `moneyAfter`, `playerProfileInventoryCount`, `gameProfileInventoryCount` |
| `towerUpgraded`, `towerSold` | the upgrade screens | not read |
| `sendBloon` | `CBloonSpawningScreen::SendBloons` | not read |
| `receivedBloonWave` | `CGameScreen::SendSentWaveAnalytic` @0x1004dd54e | `start_game_timestamp`, `type`, `count`, `camo`, `regen`, `current_round`, `wave_unlock_round`, `bloon_round_reducers`, `camo_unlock_round`, `regen_unlock_round`, `game_mode`, `ruleset`, `send_offset`, `opponent_id` |
| `usedPowerUp` | `CPowerButton::UsePower`, placement screen | `powerup`, `loc_x`, `loc_y`, `energy_cost`, `use_count`, `game_time` |
| `roundStarted` | `CGameScreen::StartRound` | not read |
| `roundTimeCheck` | `CGameScreen::HandleGameNetTick` @0x1004dc3d2, when the local round (a `CCryptVar<int>`) equals the next entry of a configured round list (+0x1220 / +0x1228) | `start_game_timestamp`, `start_game_server`, `game_duration` (local ms since start), `myRound`, `myGameTime`, `opponentRound`, `opponentGameTime` |
| `gameTimeCheck` | `CGameScreen::FinaliseGame` @0x1004d80d1 | `battletime`, `duration`, `start` |
| `endGame`, `disconnectedGame`, `applyPlayerDamage`, `incomeTax`, `towerForceSold` | game screen / game | not read |
| `opponentInvalidTowerPlacement`, `opponentPlayedPowerNotInLoadout`, `opponentPlayedPowerWrongSide`, `opponentPowerOveruse`, `opponentTowerUpgradeFailed` | `CGame::HandleEvent`, `CNetworkGameController::HandleEvent`, `CGameScreen::ActivateTowerBoost` | the receiving client reports the opponent's impossible actions |
| `reportPlayer` | `CReportPlayerScreen::HandleButton` | `metaData` + the reporter's hack bits |
| `startSession` | `CMainMenuScreen::SendStartSessionEvent` | the hack bits, among others |

The match result itself goes through the LiNK game server (`CGameScreen::SendBattleScore` / `SendWins` post to
`battlescore_btdbattles` / `battlewins_btdbattles` with `CCryptVar<u64>` counters; the lobby's pay-out module), not
through analytics; its fields were not traced further.

What it settles: there is no input telemetry; timing is reported at the level of rounds and match duration, which a
bot on the real client at real speed matches exactly. Every action the bot takes is reported with its game time and
position (as every human's is); the opponent's client would report impossible actions, and the bot makes none.

What it does not settle: whether Ninja Kiwi analyses the per-action `game_time` stream for machine-like regularity.
Nothing in the client suggests it, and the public record has no case of it; the account-safety report's
recommendation (human-shaped timing) stands on the replay channel, not on this one.

## Pinned addresses

Every row added to `tools/trace/gen_layout.py` for this document (names `input.*`, `tm.*`, `am.*`, `mts.*`,
`hack.*`, `hash.*`, `anal.*`, the three `CInput` vtable slots, 17 strings, one constant) passes
`gen_layout.py --check-only` on the 6.24 copy together with the existing checks (826/826 on 2026-11-01). The scratch tools used
(`dump.py`, `fn.py`, `xref.py`, `ctx.py`, `vt.py`, `str.py`, `anal.py`) live in the session scratchpad, not in the
repo; they are four short Python files over the objdump text and are easy to recreate.
