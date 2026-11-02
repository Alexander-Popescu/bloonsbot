# Ground truth runbook: recording the real game and comparing it with bloonsim

This runbook covers BTD Battles 6.24 (Steam, macOS, x86_64 under Rosetta 2). It explains how to record what the real
game computes on every tick, how to compare that recording with the simulator, and how to run the lldb checks that
answer open questions in `docs/simulator/engine_semantics.md`.

Everything here runs on your local copy of the game only. The tools never modify the app bundle. They inject a
read-only recorder dylib at launch, or attach a debugger.

## 0. Rules (read first)

**Recording policy (user decision, 2026-10-17):** every match type in section 1 except matchmaking is recorded with
the read-only recorder: Tutorial/offline, Sandbox, Battles TV, and private matches against your own second account
(allowed, read-only, with `--allow-private-match`). What to record in each is the [Phase A checklist](#9-phase-a-checklist).

* **Never** run the recorder or lldb in competitive online matches (matchmaking, ranked, arenas, events).
  **Changed 2026-11-01 (user decision, ROADMAP decisions log):** when **the bot itself plays** an online Arena
  match, the dylib is armed, read-only: it feeds the bot the game state from memory and carries the bot's inputs
  through the in-process ring (ROADMAP E8, E10; branch `live-armed`). It still never writes game memory and never
  changes gameplay. The never-rule above stays for every session where the bot is not the player (spectating,
  harvesting, a human playing). The flag or ban risk is the owner's accepted risk; use the account the owner
  designates (ROADMAP owner question 2).
  **How (branch `live-armed`, the decision: owner 2026-11-01, the bot reads memory and sends input in its own real
  online matches).** Two locks, both needed:
  1. the matchmaking build: `python3 -I tools/venv_run.py . tools/trace/build.py --regen --matchmaking-mode`
     compiles `recorder.cpp` with `-DBTDB_MATCHMAKING_MODE=1` and writes `tools/trace/build/btdb_recorder.mode` =
     `matchmaking` (the default build writes `default`; a failed build leaves no mode file). Rebuild without the flag
     to go back;
  2. the launch flag: `launch_traced.py --allow-matchmaking` refuses (exit 2) unless the mode file says
     `matchmaking`, prints these caveats and requires the typed line `I accept the ban risk`, then sets
     `BTDB_TRACE_ALLOW_ONLINE=matchmaking` (never inherited, never set without the flag). `--online-file` adds
     `BTDB_TRACE_ONLINE_FILE=1`.

  With both, a live online match that the local player **plays** (slot 0 or 1; spectating and Battles TV replays
  never qualify, in any build) stays armed: ring only (no trace file unless `BTDB_TRACE_ONLINE_FILE=1`), the trace
  note `live online matchmaking (opt-in)`, `recorder.log` `match N: live online matchmaking (opt-in): armed, input
  allowed, ring only (no trace file)`, and the in-process input drain delivers commands in that match. The harvest,
  the replay writer and the hidden-window pump still refuse during it. A default build ignores
  `BTDB_TRACE_ALLOW_ONLINE=matchmaking` (`recorder.log`: `BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored ...`) and goes
  dormant as before. Not yet confirmed on the real client: that the game accepts the in-process input during an
  online match, and that staying hooked in one causes no disconnect (the first real launch checks both). The Python
  side still refuses online input (`bloonsim/live/actuate.py` `OfflineGuard`;
  `docs/live/ACCOUNT_SAFETY_2026-11-01.md` §4.7 item 2).
* **Never** change gameplay while connected to multiplayer. Online sessions (Battles TV, or a private match against
  your own second account) are recorded read-only only; the recorder never writes game memory. It calls game code
  in one place only: with the `input` feature (`BTDB_TRACE_FEATURES`, off by default; the Battles TV
  auto-recorder's launches turn it on), it calls the game view's own AppKit input handlers on the main thread, only
  for a UI-navigation command the auto-recorder issued (menu clicks, list drags, search-field keys), and never
  during a live online match: dormant, or a live private match, refuses every command
  (`docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md` section 1g). The one exception is the bot's own match in the
  matchmaking build (above).
* **Never** unlock paid content. Sandbox needs Club membership, and the gate must not be patched or bypassed.
* The recorder enforces the online rule itself. When it sees a live online match (you are a player, not a spectator,
  `CGameScreen+0x6c4` is set, and `_g_bSkipGameConnection` is clear), it restores every pointer it swapped, goes
  dormant until the game restarts, and writes `DORMANT: ...` to `recorder.log`. The exceptions are
  `launch_traced.py --allow-private-match`, which is for a private match against your own second account and is
  still read-only, and the matchmaking build under `--allow-matchmaking` (above: the bot's own matches only).

### Ban-risk caveats

* Ninja Kiwi's terms forbid modifying or tampering with the client. Injected code, and a debugger attached to the
  game, can be detected by client-side or server-side checks even when they only read memory. **The account you use
  can be flagged or banned.** Prefer an account you can afford to lose, and stay offline whenever possible.
* The recorder sends no network traffic and changes no game state, but it does change frame timing slightly. lldb
  breakpoints pause the whole process. Online, a pause can lag, desync or disconnect you. A disconnect can count as a
  loss, and odd timing patterns may look like cheating. **Do not attach lldb while any online session is open**,
  Battles TV included, unless you accept that risk.
* Do not share traces or offsets publicly.
* If anything looks wrong, quit the game. Nothing persists after a restart: the recorder is only loaded when you
  launch through `launch_traced.py`.

## 1. Which game modes are safe

| Mode | Online? | Recorder | lldb checks | Notes |
|---|---|---|---|---|
| Tutorial / offline practice | no | records | all checks | Scripted local opponent (`CCommandQueueGameController`). Safest choice. Towers are limited by the tutorial. |
| Sandbox (Club members only) | local | records | all checks; best for `swap29` | Unlimited cash and free choice of towers and upgrades. Use it only if your account has Club; never bypass the gate. |
| Battles TV (watch replays) | streamed | records read-only (spectating, so not dormant) | read-only checks at your own risk (see caveats) | Both fields are mirrors. Good source of real players' inputs for the diff. |
| Private match vs your own second account | online | records with `--allow-private-match` (allowed since 2026-10-17; dormant without the flag) | not recommended | Read-only recording only. The only source for two-client facts (host slot, round-start rule, send latency). Never queue for matchmaking in that session. |
| Matchmaking / ranked / events | online | dormant unless **the bot is the player**: the `build.py --matchmaking-mode` dylib + `launch_traced.py --allow-matchmaking` + the typed line (section 0) keep it armed, ring only, memory read-only, in-process input allowed (user decision 2026-11-01; `live-armed`) | the bot's own live matches (ROADMAP E10) | The live target since 2026-11-01. A human playing with the recorder armed: still never. Default build: dormant, `BTDB_TRACE_ALLOW_ONLINE=matchmaking` ignored. |

## 2. One-time setup (about 1 minute)

Run every command in this runbook from the repository root (`tools/venv_run.py` runs a script or module with the project venv; the `.` argument is the checkout root):

```
python3 -I tools/venv_run.py . tools/trace/build.py --regen
```

This command:
1. Re-verifies every offset and address against the binary copy `game_data/bin/BTDB-Steam`. It expects
   `450/450 static checks passed` (377 before the screen hook of btv-memscreen, 324 before recorder v6, 310 before
   v5; section 3); UUID
   `6F1F6F1D-B5F9-3757-842F-A9EBAF662F59` is identical to the installed app.
2. Writes `tools/trace/btdb_layout.h` and `btdb_layout.json`.
3. Builds `tools/trace/build/btdb_recorder.dylib` (x86_64).

For lldb you also need Xcode (already installed) and permission to attach. Run `DevToolsSecurity -status`. If it
says disabled, either approve the macOS prompt on the first attach or run `sudo DevToolsSecurity -enable` once. The
game binary is unsigned and has no hardened runtime, so SIP does not need to change.

## 3. Record a trace (about 5 to 20 minutes, the length of the match)

**Rebuild after a recorder change.** The recorder is format **v6** (frame `round_end` / `wall_ns`, the `nettick`
record, the shared-memory ring; section 7). The dylib is not rebuilt automatically, so after pulling a recorder
change, and in particular **before G3 session E8** (`docs/live/G3_PLAN_2026-10-21.md` section 5.1), rebuild once:
```
python3 -I tools/venv_run.py . tools/trace/build.py --regen
```
Expect `450/450 static checks passed`: the 377 of v6 plus 73 for the screen hook and the `players` record of
btv-memscreen (`tools/trace/gen_layout.py`). The 377 are the 324 checks of v5 (310 before the bank rows) plus 53 new v6 checks (34
evidence rows: 3 `game.round_end*` for CGame+0xe17 and 31 `net.*` for the net-tick route and message fields; the
hooked vtable entry `CGameScreen::HandleGameNetTick_thunk`; the vtable slot "CGameScreen +0x2d8
INetworkEventDelegate vtable"; the data symbol `typeinfo for CGameScreen`; 13 function symbols (`CGame::ProcessGame`,
the two `CGame::HandleEvent` round handlers, `CGameScreen::HandleGameNetTick`, `CGameScreen::ResetGame`, the
`CNetworkGameController` constructor and event-38 handler, `CGhostGameController`'s event-38 handler,
`CPlayerGameController::NetworkTick`, the `CGameNetTickMessage` constructor, `GetPlayerPing`, `CGameProfile::SetMoney`
/ `SetIncome`); 3 constants (`nettick_ping_scale` 1000.0f, `nettick_ping_send_scale` 1000.0,
`gs_net_delegate_offset_to_top` -0x2d8)), then `OK .../btdb_recorder.dylib`. A new trace's header then says
`"version":6`; `--info` and every reader read v1-v5 traces as before.

**The ring.** With the v6 recorder every frame is also copied, uncompressed, into a POSIX shared-memory ring
(default name `btdb_live`, 64 slots of 1 MiB = 64 MiB, about 0.5 s of buffer at 120 commits per second): the live
feed reads it with a delay of 0-2 ticks instead of the file channel's 0.5-1.5 s. The file is still written (it is
the record of the match and the fallback). `launch_traced.py --ring NAME` changes the name, `--ring off` disables
it; `BTDB_TRACE_RING_SLOTS` / `BTDB_TRACE_RING_SLOT_KB` change its size. `recorder.log` says `ring btdb_live armed
(64 x 1024 KiB)` after `hooks armed`, and each `match N ended` line counts `net_ticks`, `ring_commits` and
`ring_overflows` (a commit larger than a slot is written as an overflow marker; the reader then falls back to the
file). The segment is removed when the game exits (and an earlier run's stale one when the recorder starts). The
ring follows the online rule like everything else: in a live online match the recorder is dormant and the ring
says so (flag `dormant`); in the matchmaking build's armed match (section 0) the ring is the only channel.

1. Make sure Steam is running.
2. Launch the game with the recorder:
   ```
   python3 -I tools/venv_run.py . tools/trace/launch_traced.py --wait
   ```
   Options: `--every N` records every Nth tick (smaller files; action stamps become approximate), `--dir DIR`
   changes the output directory (default `game_data/traces/`, which is git-ignored), and `--ring NAME|off` the
   shared-memory ring (default `btdb_live`; see above).
   If the game relaunches itself through Steam and the recorder is missing (no `recorder loaded` line in
   `game_data/traces/recorder.log`), set Steam's launch options for the game to
   `DYLD_INSERT_LIBRARIES="<abs path>/tools/trace/build/btdb_recorder.dylib" %command%`, launch from Steam, and remove
   the option afterwards.
3. Play a match in one of the safe modes (section 1). Nothing to note down: the trace records map, sides, mode and
   both loadouts (`setup` record, format v2); for older traces the diff fits the map from bloon positions.
4. Leave the match or quit. Each match is written to its own file:
   `game_data/traces/{battles_tv|validation}/btdb_<date>_<time>_<map>_<mode>_m<n>.btrace` (spectating goes to
   `battles_tv/`, everything else to `validation/`). Expect about 1 to 3 MB per minute.
5. Check the trace:
   ```
   python3 -I tools/venv_run.py . -m bloonsim.trace.diff game_data/traces/<file>.btrace --info
   ```
   You should see frames for both slots, increasing ticks and a non-zero round.

`recorder.log` shows what happened: `hooks armed`, `ring btdb_live armed (64 x 1024 KiB)` (or `ring off`),
`match N detected: local_slot=... online_flag=...`, `recording match N to ...`, `match N ended (...): ... net_ticks=...
ring_commits=... ring_overflows=...`, or `DORMANT: ...`. Since btv-memscreen it also says `screen btdb_screen armed
(DrawView hook, 4096 bytes)` after `hooks armed` (or a line ending `screen segment off` / `screen hook skipped|off`;
then the Battles TV navigator uses the screen detector alone) and, per match, `players slot N: '<name>' vs '<name>'`
after each `setup slot N` line: the trace then holds a `players` record (type 24, the two player names) after each
`setup` record, and the header stays `"version":6` (it declares the new record type).
Since data-ingest2 (format **v8**, header `"version":8`; `469/469 static checks passed`, the 450 plus 16 `meta.room_*`
/ `meta.copy_room_*` evidence rows and 3 key strings) the `players` record continues with the match's arena room
(`match_room_name`, `match_room_crc`, `match_room_icon` of the same `SMatchMetadata` copy, optional keys: empty / 0
when absent) and `recorder.log` prints `room slot N: '<name>' crc 0x.. icon '<icon>'` after each `players` line;
`Trace.room()` / `--info` read it, v6 / v7 traces read as before (no room). Not yet seen on a real replay.

## 4. Compare with the simulator (seconds to a few minutes)

```
python3 -I tools/venv_run.py . -m bloonsim.trace.diff game_data/traces/<file>.btrace
```

* No flags needed: map, sides, mode/ruleset and loadouts come from the trace; `--map`, `--map-sides`, `--loadoutN`,
  `--powersN`, `--mode`, `--ruleset` still override them.

* The inputs are derived from the trace (`bloonsim/trace/inputs.py` `derive_actions`): placements, upgrades,
  sells, targeting, sends, power uses (with the position for placed powers such as Red Hot Spikes), tower abilities
  (`UseAbility`, including the Overclock target tower), manual aim points (`SetAimPoint`: from the recorded target
  point in v3 traces, else from Mortar explosions and Dartling shot directions), hover banana collection
  (`HoverCollect`), the local cursor (`SetCursor`, v3, for FollowPlayer aircraft) and, in Sandbox, HUD bloon spawns
  and round starts. To inspect or
  edit them, write them out with `--derive-only inputs.json`, then pass the file back with `--actions inputs.json`.
  `--actions` also accepts a bloonsim replay log, and the `bloonsim/replay/` converter output (format
  `bloonsim-timed-actions`; see `bloonsim/trace/inputs.py`).
* Tick alignment defaults to `--tick-offset auto`, which aligns the first frame of round 1. You can pass a number
  instead.
* The output gives the **first divergent tick** (trace tick and sim tick), the slot, the entity
  (for example `tower #0 (DartMonkey, real id 7 / sim id 3) > weapon slot #0`), the field, and both values. It also
  lists every other difference in that frame, the actions the sim rejected before that point, and the sim features
  that were reached but are not implemented.
* `--ignore 'bloons.*.popped' --ignore projectiles` skips fields or sections (globs on paths such as
  `towers.*.weapons.*.timer`). `--tol 0` makes the comparison exact; the default relative tolerance is `1e-5`.
* `--coords auto` (default) maps screen positions to field-local ones through the recorded CMap rect
  `(x0, x1, y0, y1)` (verified: right field offset is exactly (256, 0)); `--coords raw` turns it off.
  `--no-sync-rng` stops copying tower RNG seeds from the game.
* `--against other.btrace` compares two traces, for example two real runs, or a real run against a sim export.

Not derived from traces (listed in the notes): click collection of bananas, bank withdrawal before recorder v5 (v5
records the bank's `balance`; a drop to 0 while the bank stays becomes `WithdrawBank`, session S), tower commands
(aircraft flight-mode changes are derived from v4 aircraft records only, see below; the Chinook redeploy never) and
the target of a power that places no tower. Expect the first divergence there when a match uses them.

Sandbox exclusions: when the mode is Sandbox (recorded, or `--mode Sandbox`), the diff adds `player.cash`,
`player.income` and `powers` to the ignore list (`SANDBOX_IGNORE`, `bloonsim/trace/diff.py`) because the sim does
not model the Sandbox HUD's cash top-up or its power trackers, and prints `sandbox: not compared ...`. In every other
mode they are compared by default; there is no flag to turn the exclusion on or off (use `--ignore` to drop fields by
hand). Lives, income timer, income multiplier, global power cooldown, round number/active/window and the sent queue
are compared in all modes. The round-start timers (`timer` records, slot 0 frames only: `{round, threshold,
elapsed}`, sorted) are compared as the `timers` section outside Sandbox and outside spectating traces (ROADMAP A0;
`SANDBOX_IGNORE` and `SPECTATOR_IGNORE` include `timers`: Sandbox has no `CGameScreen` round timers, and a mirror's
timers are the host's messages converted by latency). The sim runs with `UnknownsConfig.round_timer_list = "game"`
(the default, native in the C++ engine since `sim-a0-cpp`), the game's list (`AddTimer` drops a timer with more time left than an existing one for its round; a round start
leaves a non-due timer for that round listed for one more frame; `match/rounds.py`). Every report prints a `battles
layer compared: ...` note naming the Battles-layer paths it compared and the ones an ignore removed. A slot-qualified
`--ignore 's1:player.*'` drops a path on slot 1 only (e.g. the CPU side of a Training/Practice trace, whose controller
and rounds the sim does not model: `--ignore s1:player --ignore s1:round --ignore s1:bloons`).

A trace recorded as a **player in an online match** (match record `spectating = 0`, `local_slot` 0 or 1, the other
slot's `simtype` 1: a private match, or a public one) runs in **client mode** (`MatchConfig.local_slot`, note
`client mode (MatchConfig.local_slot N): ...`): the local field is authoritative and compared in full, the other field
is a mirror of the opponent (SetCash / SetLives / upgrade RNGs / collections from the trace; its `player.cash`,
`player.income` and `player.global_cd` are the owner's copies and are not compared unless `--keep-spectator-fields`);
the local player's sends enter the mirror's queue in the purchase tick. When the local slot is not the host (slot 0),
the guest keeps its own round-1 timer and takes every later round timer from the recorded `SHostStartingARound`
messages (`HostRoundScheduled(round, threshold)`), with no scheduling of its own. First evidence: session P
(`validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace`, guest, NO DIVERGENCE through the game-over frame,
`tests/trace_real/test_private_wattle_session_p.py`). A single-client offline trace (Tutorial / Training) is not a
client match: both fields stay authoritative with the sim's own scheduler.

Spectating traces (Battles TV, match record `spectating = 1`, both fields mirrors): the diff runs the sim with
`MatchConfig.spectator` and prints `note: spectator mode (MatchConfig.spectator): ...`. A spectator computes neither
the round schedule nor lives; they arrive from the players' clients. So instead of the host scheduler the sim gets
three extra inputs derived from the trace (`derive_actions(spectator=True)`):

* `HostStartRound(r)` at the first frame of round r on each field (the spectator's own timer firing; round 1 is its
  local StartGame timer, so the auto tick offset is unchanged). It starts the round on both fields with no fail-safe
  timer, no round seed and no tower reseed (`CGameScreen::StartRound` skips them when the local slot is not 0).
* `HostRoundScheduled` at each tick an `SHostStartingARound` arrived: every arrival reseeds all towers of both fields
  in one sequence (`HandleHostStartingARound` @0x1004dbe0f). Arrivals are found from new `timer` records and from
  tower RNG resets (a message whose timer fires later than an existing one adds no timer, `AddTimer` @0x1004d2ade).
  Example: round 1 starts at frame 360, but the towers are reseeded at the message's arrival (frame 362 on park, 367
  on swamp, 369 on mine). A reset counts only when every tower present in both frames sits on the reseed sequence
  with its index rising over slot 0's then slot 1's towers (one sequence over both fields), and towers upgraded in
  that frame are left out: an upgrade carries the owner's tower RNG (event 17), which can itself look like a reseed
  value (mine 11925, swamp 10 cases: false reseeds that shifted every tower's RNG; swamp 8399: a real reseed in the
  frame of an upgrade, missed before).
* `SetLives(n)` whenever a field's recorded lives change (network event 9): leaks and lives gifts change nothing on
  a mirror (`CGame::ApplyPlayerDamage` returns at once for simulation type 1), so `player.lives` is compared against
  the values the players' clients sent.

Further mirror rules and inputs (all only in spectator mode):

* **Cash.** A mirror's cash is a network copy, not the player's ledger: the owner's purchases are not debited when
  they arrive (mine trace: Apprentice upgrade seen at 3368, cash 1220 -> 20 only at 3390; the placement at 591 is
  debited at 611, but the upgrade at 2183 already at 2182), and click collections are not derived. So (a) purchases
  are never refused for insufficient cash (`match.economy.cash_gated`; the owner's client already checked its own
  cash), the sim still debits the price, and (b) `SetCash(cash, income)` sets the sim's cash and income to the
  recorded values whenever they change (recorded in frame t, applied at the start of tick t + 1, so the sim's own
  debits and payouts of tick t stay visible in frame t). Syncing alone is not enough: a gate would still refuse the
  2183 upgrade after the 2182 debit. `player.cash` / `player.income` still differ for the ticks between a purchase and
  its network debit; ignore them when that matters.
* **Sends.** A `SendBloons` is the owner's sent-wave message: it skips the sender-side queue check (the owner checked
  its own mirror of the receiver's queue, which the spectator does not have; mine tick 9332: the sim's queue was
  still full at the derived send tick, the real head finished one tick before the arrival). It still enters the
  receiver's queue on delivery, one tick after the stamp (= the recorded arrival tick), where `IsBloonSendQueueFull`
  applies. Sent waves are identified by wave id; the game reuses a finished wave's memory (mine: 70 sends were lost
  when keyed by pointer).
* **Collections.** On a mirror the owner's banana collection shows as a pickup (`CCollectableTask`) replaced by a
  `CTextEffectTask` at the same spot, without the hover pull: derived as `CollectAt(pickup)` (park: 17).
* **Track powers apply after the tick.** A mirror receives the power event after `CGame::Process`: the Monkey Acid
  blob is listed in frame t but first collides in t + 1 (park 1965). Track power uses are `late` timed actions; the
  diff applies them in END_CHECK of their tick (`trace.diff._LateActions`). Other categories are applied at tick
  start as before (not observed to lag: mine Tower Boosts 10817 and 18570 show their `CApplyTowerModifierTask` in the
  tracker's frame).
* **Tower and Bloon powers need player 0's loadout.** `ActivateTowerBoost` and `ActivateBloonBoost` first call
  `CGameScreen::CheckPlayerHasPower` (@0x1004d3d3c; calls at 0x1004d44d9 / 0x1004d4ecc) and on failure only
  `_NKAssert` and return: no task fires, but the tracker has already counted the use. For any player but the local
  one the check ignores the player and looks the power up in one player's list (`CGameScreen+0xa60 + i*0x330`,
  `i = (+0x308 == 0)`); on a spectator that is player 0's list. Mine: player 1's Range Boost at 21218 is not in player
  0's loadout; its tracker goes to uses 1 / elapsed 0, but no modifier task appears on either field through the end
  of the trace (21249) and the Tack keeps its recorded cooldown 1.51 and range 55 (the sim had boosted it to 1.0067 /
  88 and fired an extra shot at 21236). Player 0's Tower Boosts (not in player 1's loadout) do fire. Derived as
  `ActivatePower` with `tracker_only` (JSON `"tracker_only": true`): `trace.diff` adds the use to the tracker
  (uses + 1, elapsed 0, `use_power_tracker`) and fires nothing. The trace ends 31 ticks after the use, so "never" is
  read from the binary, not from the trace alone. Swamp (identical power loadouts) and park (only Economy uses) are
  not affected.
* **Empty regions (mirror-only).** The owner declares regions of its track empty (`CGame::HandleDeclaredEmptyRegions`
  0x100218e9e, ES §1.3) and the mirror deletes the bloons there: they vanish without popping, children or a leak
  (park field 1: about every 2 s from tick 2657). Derived as `RemoveBloon(type, distance)` for bloons that vanish
  unpopped (health > 0), leave no child, and did not leak (distance within 15 of the largest distance recorded on the
  bloon's own route: mine field 1 route 1 ends at 1497.82, route 0 at 1581.45, and its 11 route-1 leaks at
  21206-21246 were removals with a field-wide maximum). Rules (park survey; park now derives 604 removals, 246
  before, and compares to the end):
  - *Children.* Each new bloon is the child of the one vanished bloon whose predicted distance (last distance + its
    last step) is nearest, within 6; parents within 0.5 of that best all count (stacked parents). A DoT pop spawns the
    child at the moved position in the same frame (15856).
  - *Hitter veto, Reds only.* A Red within 60 px of a task that hit something this tick is kept: the task's hits
    increase / pierce drop / death, minus the bloons seen newly popped within 60 px of it; pickups, text effects and
    hover pulls never hit (7990: three Blues kept by such tasks gave 68 differences). A bloon with children would have
    left children, so the veto does not apply to it.
  - *Sync frame.* Leaks are taken out first (a leaking bloon also vanishes childless; mine 12222: a route-1 Blue leak
    made a glued Red's DoT death a removal). The removals of a frame count only when one of its candidates cannot have
    died of damage over time:
    any non-Red (12830, 15370), or a Red whose only statuses are Regen / Camo (11015). A frame with only statused Reds
    counts when it lies 1 or 2 declaration periods (121 ± 2 ticks; gaps 118-123 over 93 sync ticks) from the
    neighbouring sync frames of its field (14523 and 17 similar frames).
  - *Popped parents.* In a sync frame a popped non-Red bloon that vanished with no new bloon within 12 is removed too:
    the region took it before its children spawned (12106, 23116); the sim's `RemoveBloon` falls back to a popped row.
  The sim deletes the live bloon of that type nearest the distance (within 0.5), unpopped first; there is no region
  model.
* **Upgrade RNG after a shot.** An `UpgradeTower` carries the frame's tower RNG (`rng_state`, event 17). When the tower
  also fired in that frame, that RNG is already past the draws made after the upgrade, so it is derived with
  `rng_after` and `trace.diff` sets it again after the tick's phases (`_LateActions._late_rng`); the upgrade itself
  stays at tick start (park 1463: its effects show in the same tick). Park 18777-19601: farm 731 fired after its
  1/4 -> 2/4 upgrade (shots 25 -> 29) and the draws were applied twice.
* **FollowPlayer aircraft (Heli), trace v4.** A v4 trace records every aircraft each tick (`aircraft` records),
  including its movement target (`CAircraft+0x380`): on a mirror that is the cursor the owner's client sent (network
  event 27, `HandleEvent<27>` @0x10021d366). `derive_actions` then emits `SetCursor` whenever the field's first
  FollowPlayer aircraft's target changes (one tick later when the recorded step into that frame still flew toward
  the old target; `inputs._AircraftCursor`) and neither the fire-sample solver nor `heli_gap_plan` below is used for
  v4 frames. The diff prints `note: aircraft: compared ...`.
* **Flight-mode commands, trace v4** (`inputs._AircraftCommands`, fix-air). From the same records, per aircraft (the
  tower's first aircraft, `child_index` 0; the command names its parent's placement ordinal): a new flight mode
  (`+0x340`) in frame t -> `TowerCommand(tower, "flight_mode", (name,))` at t (the upgrade panel button,
  `CTowerUpgradeScreen_Tablet::ChangeFlightMode` @0x1006cc6a4: next entry of AvailableFlightModes, patrol points :=
  the aircraft's position, `SetFlightMode(mode, true)`, movement target kept; it runs before the tick's motion: the
  recorded patrol points at the switch are the position at the end of frame t - 1); a new LockInPlace movement target
  -> `TowerCommand(tower, "move_target", (x, y))` at t (the `AircraftPathScreen` click: `Input` @0x1004ada4e calls
  `UpdatePoint(GetPosition(0, 3), true)` @0x1004ad7b6 on the mouse release, which sets the target and closes the
  screen; the release point is not recorded, the target is; t + 1 on a mirror when the step into t still flew toward
  the old target); new Patrol points -> `patrol` (unverified); a new FollowPath path index -> `flight_path` (Ace,
  unverified). RedeployTower transitions are not commands (the Chinook pick-up; `UpdateMotion` restores `+0x344`
  itself). The notes print `aircraft (trace v4): TowerCommand from the recorded flight state: ...`. Real trace
  `validation/btdb_20261017_213437_bloon_circles_Sandbox_m1.btrace` (one Heli: FollowPlayer, LockInPlace at 3041
  with the lock point clicked at 3169, Pursuit at 3478): no divergence over all 4703 ticks at the default tolerance;
  at `--tol 0` only 1-ulp projectile positions remain (Heli darts flown past world x 128, where the side frame cannot
  hold the world value, and Quad Dart spawn y, unexplained float32 rounding).
* **FollowPlayer aircraft (Heli), traces v1-v3.** A spectating trace records no player cursor (`cursor_x/y` is 0). The Heli
  aircraft is not a recorded tower; its position is known only where it fires (its new `CMultiFireTask`, = the
  position at the start of that tick). Between two such samples a constant cursor is solved
  (`inputs.follow_player_cursor`, bisection along the ray to the next sample) so that the FollowPlayer flight model
  (`step = min(|v|^2, speed) * dt * v/|v|`, world-unit rounding) reaches the next sample; it is emitted as `SetCursor`
  at the first sample's tick. Both fields are handled. Fire gaps of 60 ticks or more (`inputs.heli_gap_plan`):
  (b) when the samples after the gap creep toward a fixed cursor (slow approach, `|v|^2 < speed`), that cursor and the
  arrival direction are fitted; if the aircraft did not arrive straight from the gap's first sample, it came along the
  arrival ray, so the plan holds a cursor `Q` on that ray from the gap's start and sets the fitted cursor at the
  back-dated tick at which the flight from `Q` reaches the next sample exactly (when the samples after the gap are
  flown at full speed instead, the arrival direction is theirs and the cursor is that segment's: mine 12012-12638,
  hold at the bottom edge, return at 12575); (a) not firing is information: `Q` is
  the ray point (every 3 ticks of the final leg) whose flight has the fewest ticks within the aircraft weapon's
  TargetRange (78.125 for the Heli) of a bloon of the previous frame while the weapon is ready (the shortest observed
  fire interval after the gap's first shot), then the farthest. Mine 11000-11363: hold at game (99.9, 232.0), return
  at 11096 (the survey's hand fit: park from 11030, return at 11086); the sim no longer fires at 11074. Limits: the
  path between samples is still a guess; underground and camo bloons count as targets, range modifiers are ignored,
  the holding pattern is a straight flight to `Q`; with several Helis on a field one cursor drives them all and it is
  solved from one leader at a time; `AvoidOtherAircraft` pushes and map clamping are not inverted (swamp: errors up to
  30 px with 12 Helis). Trace v4 (aircraft recorded every tick, above) supersedes all of this: v4 frames use
  `_AircraftCursor` only, v1-v3 frames this solver plus `heli_gap_plan`.
* **Temple.** A placed tower that vanishes up to 2 frames after a Temple (Sacrifice) upgrade on its field is
  sacrificed, not sold (swamp: SuperMonkey 926 gone at 12250 after 924's tier 4 at 12249).
* Not handled: Dartling (ManualPassive) aim points are still derived from the shot direction after the revealing
  shot (park 3556: darts off by 0.02-0.08 px).

Two diff options help with long traces: `--ignore-label 'LABELGLOB::PATHGLOB'` ignores a field only on entities
whose label matches (e.g. `'tower #* (BananaFarm*::towers.*.rng'`), and `--scan` keeps comparing to the end and lists
the first occurrence of every distinct (slot, field, entity types) difference with counts.

Per-field round completion stays local (the round-end check in `CGame::ProcessGame` is not gated on the simulation
type), and a completed round schedules nothing. `--no-spectator` runs a spectating trace with the sim's own scheduler,
reseeds and lives. Authoritative traces never use spectator mode. Fixed since (fix-farm, ES §2.4), not specific to
spectating: the game never clears `round.active` (`CRoundManager+0x40`) at a round end outside Sandbox
(`CGame::HandleEvent(CRoundEndedEvent)` 0x100217994-0x1002179a0 clears it only when SandboxGame == 1); the sim now keeps
it set too and records the end in `completed_at` (`CGame+0xe17`). The mine trace's former first divergence (tick 1273)
is gone.

## 5. lldb checks (each needs a few minutes of play; run them offline)

Start the checker, then start or continue the game:

```
python3 -I tools/venv_run.py . tools/trace/lldb_checks.py --wait --checks swap29,grid,bloonstore,child_spacing,ray_radii,boost_tick --timeout 1800
```

You can attach to a running game with `--pid <pid>` instead (`launch_traced.py` prints the pid). The checker sets
breakpoints and only reads memory. It prints `RESULT <check>: ...` lines and detaches at the end, and the game keeps
running. While breakpoints are active the game runs slower, `boost_tick` and the swap29 sampling windows in
particular.

| Check | What to do in game | Time | Answers |
|---|---|---|---|
| `swap29` (most important) | Sandbox: buy upgrades in exactly these orders (`1` = path 1): Tack Shooter 1111, Tack Shooter 11112, Dart Monkey 222, Banana Farm 11222 and 22211, Monkey Sub 221, Bloonchipper 11. After the last upgrade of each, let the tower attack bloons for about 30 s. | 10 to 15 min | Every upgrade logs the weapons before and after (swapped or same object, class, FireDelay `+0x190`, CooldownTime `+0x194`, range, MaxShots, ammo, store cap). For the known cases it prints which `upgrade_swap_replay` policies (`none` / `replay` / `rebuild` / `rebuild_file_order`) match the measured value: Ring of Fire cooldown 1.324 vs 0.202; bank MaxShots 45 vs 63; Ring of Fire AoE range 80 vs 90 (read from `GetBloonsInRange` called by `CAreaOfEffectTask::FireAt`); Sub and Dart initial pierce 3 vs 1 and 1 vs 5 (pierce at the first `CProjectile::OnCollision`). |
| `grid` | any match | under 1 min | Cell size at `CBloonManager+0x30b8/+0x30bc` and the `CGlobalVariables` size it comes from (cell = int(w/24) x int(h/16)). The sim assumes 20 x 20. |
| `bloonstore` | place a Bloonchipper with bloons on the track (upgrade it too) | 2 min | `BloonStoreCap` (`+0x1f8`). Static result: the default is 10 (`CBloonStore` constructor at 0x100355791). |
| `child_spacing` | any round with Black, White, Zebra, Rainbow, Ceramic or MOAB-class bloons being popped | 2 to 5 min | Spacing per parent type (xmm2 at 0x10010b330). Static rule: min((maxX - minX) * 0.5, 20). |
| `ray_radii` | a tower with a RayIntersect weapon must fire | 2 to 5 min | Radius per bloon type (xmm3 at the `Intersects` call 0x10042e3f7). Static rule: sprite height + (-20 for MOAB-class, -3 for others). |
| `boost_tick` | start lldb **before** the match (in the menu), then start a match with powers and wait about 60 s | 1 to 2 min | Number of `PowerUseTracker` updates before each power first becomes ready. engine_semantics expects 900; the sim currently gives 901. |

Common problems:
* `attach failed`: enable Developer Tools access (section 2) and make sure only one BTDB-Steam is running.
* `UUID ... != verified build`: the game was updated. Re-run `build.py --regen` against a new binary copy. If static
  checks fail, the offsets need to be redone.

## 6. Results already established statically (no game needed)

* `BloonStoreCap` defaults to **10**: the `CBloonStore` constructor writes it at 0x100355791. Only
  `CWeaponFactory::ApplyUpgrade` (0x1000bbc92) reads the key, and `CBloonStore::Clone` does not copy `+0x1f8`, so a
  swapped-in clone falls back to 10. The sim knob `bloon_store_default_cap` is currently 6.
  `CBloonStore::CanFire` (0x100356196) counts stored bloons with Ceramic = 3 and every other type = 1, refuses as
  soon as it finds a MOAB-class bloon, and allows firing while the count is below the cap.
* `CWeapon+0x190` is **FireDelayTime** (wind-up) and `+0x194` is **CooldownTime**. `upgrade_diff_report.md` labels
  `+0x190` as CooldownTime, which is wrong.
* RayIntersect: the candidates are `GetBloonsInRange(pos, TargetRange)`; the radius is the compound-sprite height
  plus -20 for MOAB-class or -3 for others; underground bloons are skipped; the hit test is a standard
  segment-circle intersection (`Intersects` 0x10042e65e).
* Grid cell = (float)(int)(`CGlobalVariables.w` / 24) x (float)(int)(h / 16) (`RebuildGrid` 0x10010c1f0). It
  depends on the logical screen size, which the trace records in every `round` record (`cell_w`, `cell_h`) and in
  the `match` record.
* Child spacing = min((maxX - minX) * 0.5, 20) (0x10010b330).
* `CFlagStringConvertor::StringToFlag` returns `1 << i`, or the index `i` when the category mode dword is non-zero.
  The trace stores the mode next to each name list.

## 7. Reference

* Hooks: data pointers in `__DATA,__const` vtables are swapped; no code is patched (Rosetta-safe). The hooked
  entries are `CGameScreen::Process` (entry 0x100c2f6c8 -> 0x1004ce6fe) and `FixedProcess` (vptr+0x18) of
  `CPlayerGameController` (0x100c077f0), `CNetworkGameController` (0x100c05f30), `CCommandQueueGameController`
  (0x100c07870), `CGhostGameController` (0x100c0be98) and `CGameController` (0x100c05ee0). A frame is the state
  "at the end of tick n of slot s", which equals the sim state after `step()` with `state.tick == n + 1`.
* Format: `bloonsim/trace/format.py`. The trace header also carries the schema. The parser is
  `bloonsim/trace/reader.py`. Format v3 adds per tower the manual target point (`manual_x/y`, CBaseTower+0x264,
  so `trace.inputs` takes SetAimPoint from it directly), the facing `angle` (+0xbc) and launch offset, and per player
  the local cursor (`cursor_x/y`, CInput at gsp+0x18). v1/v2 traces still read; they just lack these fields.
  Format v4 adds the `aircraft` record: every `CAircraft` of `CAircraftManager` (gsp+0x108) per tick, in manager
  order after the towers, with position, rotation (+0xbc), flight mode (+0x340), movement target (+0x380), path /
  patrol / pursuit state, radius / speed and its parent tower, each followed by its weapons. The diff compares them
  as the `aircraft` section (position, rotation, mode, target, pursuit target, weapons) when the trace is v4 and says
  `aircraft: NOT compared` for v1-v3 traces.
  Format v5 appends `balance` to the `weapon` record: the banked money of a bank weapon, `CWeapon+0x174` (a
  `CCryptVar<unsigned int>` named `W_M`; `CWeapon::AddFunds` @0x10036e1d8 adds to it and caps it at `MaxMoney`
  +0x16c, `CWeapon::GivePlayerBankedMoney` @0x10036e23c pays it out and zeroes it, the round-start handler
  @0x10036c9b4 multiplies it by `InterestMultiplier` +0x170), written as a float, NaN when the weapon's `MaxMoney` is
  0 (not a bank). The diff compares it as `towers.*.weapons.*.balance` (ignore pattern); NaN on either side (v1-v4
  traces, non-bank weapons) counts as not recorded.
  Format v6 appends two fields to the `frame` record and adds the `nettick` record (type 23):
  * `frame.round_end` (u8) = CGame+0xe17, the round-ended flag: `CGame::HandleEvent(CRoundEndedEvent*)` sets it
    (0x10021795b), `CGame::HandleEvent(CRoundStartedEvent*)` clears it (0x1002178af) and the round-end check of
    `CGame::ProcessGame` (0x100214828) skips while it is set; the engine's `completed_at is not None`
    (`process_round_end_check`). `frame.wall_ns` (u64) = `clock_gettime_nsec_np(CLOCK_UPTIME_RAW)` taken right after
    the slot's `FixedProcess` returned (the live reader converts it to its own clock). A sim export writes
    `round_end` from `completed_at` and `wall_ns = 0`.
  * `nettick`: `slot source pad local_tick mirror_tick wall_ns cash income process_mul ping opp_game_time`, one per
    `CGameNetTickMessage` (event 38, every 2 s from the opponent) that reaches `CGameScreen::HandleGameNetTick`
    (0x1004dc122). Route (hook, `source` 0): `CNetworkGameController::HandleEvent(CGameNetworkEvent<38>*)`
    (0x10021dbbc; the ghost controller's handler forwards to it) calls its delegate (+0x260, set by the constructor to
    CGameScreen+0x2d8 in both `ResetGame` paths) at vtbl+0x48 with its slot (+0x250); that entry (0x100c2fd40) holds
    the non-virtual thunk 0x1004dc8f8 (`add rdi, -0x2d8; jmp 0x1004dc122`). The recorder swaps that data pointer
    (no code patch), calls the original, then writes the record: `slot` = the mirror slot the message updated,
    `mirror_tick` / `local_tick` = the recorder's tick counters of that slot / the other slot (the tick the slot's
    next frame carries), `cash` / `income` = that slot's CGameProfile after `SetMoney(msg+0x70)` /
    `SetIncome(msg+0x78)` (decrypted), `process_mul` = CGameScreen+0x112c after the handler, `ping` = float(msg+0x64)
    / 1000 s (the sender's `GetPlayerPing()` in ms), `opp_game_time` = msg+0x58 (the sender's CGameProfile+0x28
    clock when it sent the message). The record is written between frames; the reader attaches it to the next frame
    (`Frame.netticks`, any slot). `source` 1 (detected from the state) is reserved: the hook route exists in 6.24.
    No net ticks in an offline match (Training, Sandbox); a Battles TV or private match has them.
  v1-v5 traces read as before: their frames have no `round_end` / `wall_ns` keys and `Frame.netticks` is empty.
* Shared-memory ring (v6 recorder; layout `docs/live/G3_PLAN_2026-10-21.md` section 4.1, reader
  `bloonsim/live/ring.py`): a 64-byte control block (`BTDBRNG1`, version 1, slot size and count, header length,
  match index, flags recording / ended / dormant, commit counter, open time), the trace header JSON at offset 64, the
  slots from offset 65536. Each slot holds the raw records of one frame commit (the same bytes the file channel
  compresses) with a sequence number (odd while written, even when complete), length, crc32, slot, tick and
  `wall_ns`. The game thread only copies into it (no lock, no allocation); a slow reader is lapped and falls back to
  the file.
* Every address and offset, with the instruction that proves it: `tools/trace/gen_layout.py` (`EVIDENCE`).

## 8. Replay capture (Battles TV)

**Not used (2026-10-18):** parsing the game's own replay dumps was dropped over anti-cheat concerns. The real-match
dataset is built from recorder traces only ([section 10](#10-growing-the-real-match-dataset)). The steps below are
kept for reference.

Goal: keep a local copy of the Battles TV replays the game **already downloads** while you browse it, then turn them
into a dataset. Format and addresses: `REPLAY_FORMAT.md`.

What this does and does not do:

* It only reads. It reads files the client cached or, as a fallback, the replay bytes in the game's memory at the
  moment the game itself parses them.
* No requests to Ninja Kiwi servers, no scraping, no upload. Everything stays in `replayDumps/` (gitignored).
* The game app is never modified.

All commands are run from the main checkout. `<repo>` = `/Users/alex/Documents/Programming Projects/bloonsBot`.

### 0. Once: static self-test (game closed is fine)

```
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py selftest
```

Expect `installed_matches_analysed: true` and an lldb selftest line saying the DigestReplay prologue is OK. If the
game updated (sha differs), stop: the hook offsets are for 6.24 only. The cache scan is still safe to run.

### 1. Preferred: cache watch (no debugger)

1. Start BTD Battles normally from Steam.
2. In a terminal: `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py watch`
3. Open Battles TV and open several replays. Let each one load until the match starts playing.
4. Ctrl-C the watcher, then list what was saved:
   `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py list`

If `list` shows replays, you are done with capture; go to step 3. If it saved 0 replays, the client does not keep
replay files on disk (today's scan of the cache found none), so use step 2.

### 2. Fallback: read-only lldb hook

1. Start BTD Battles and wait for the main menu.
2. Run `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py hook`.
   macOS may ask to allow Developer Tools / enter your password the first time; this is the system debugger
   authorisation. The game binary is unsigned (no hardened runtime), so attaching is allowed after that.
3. Open replays in Battles TV as usual. Each time the game parses one, the hook writes
   `replayDumps/<matchID>.btdbreplay` and `.meta.json` (map, players, createdAt from the game's own replay object),
   then lets the game continue.
4. Ctrl-C when finished: the hook removes its breakpoint and detaches. The game keeps running.

The hook is one breakpoint at `CSpectateClient::DigestReplay` (0x1000ef82a + slide). It only reads registers and
memory; it never writes to the process. It refuses to attach if the installed binary is not the analysed 6.24 build.
It also refuses if the function prologue at that address does not match.

### 3. Build the dataset

```
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/build_dataset.py
```

Writes `replayDumps/dataset/{matches,openings,eco,rushes}.json` plus `summary.json`. The output is parquet instead of
JSON if pyarrow is installed.

### Risk notes

* **Debugger attach (step 2 only):** the game freezes for a moment on attach and on each replay load (well under a
  second). Only use it while watching replays, not during a ranked match you care about. If the game crashes, it was
  most likely the attach. Restart the game; nothing on disk was changed.
* **Terms of service:** attaching a debugger to the client is a grey area even when it is read-only. The cache watch
  is the low-risk path. The hook sends nothing anywhere, but use it sparingly and only for replays.
* **Version lock:** hook offsets are for Steam/macOS 6.24. After a game update, run `selftest` again before using
  `hook`.
* **Local only:** `replayDumps/` holds other players' names and matches. It is gitignored. Do not commit, share or
  upload it.
* **First real dump:** run `capture.py list` and check that it parses (map, both loadouts, a winner). The format is
  from static analysis. If parsing fails, keep the dump (it is saved even when parsing fails) and report the error.

## 9. Phase A checklist

Goal (`docs/ROADMAP.md` Phase A): dynamic evidence for the Battles layer (economy, rounds, sends, powers), which so
far is confirmed only by reading the binary. Record at least one v3 trace per match type, then diff it (section 4).

**Diff rule for non-Sandbox modes:** cash, income, lives, the power trackers and the round timers must be part of
the comparison. The diff already compares cash, income, income multiplier, lives, income timer, global power
cooldown and the power trackers outside Sandbox (only Sandbox drops cash, income and powers, see section 4), so do
**not** pass `--ignore` for any of them. The round-start timers are compared too (the `timers` section, ROADMAP A0),
so a round-start difference shows as the first timer that differs, before the round itself; check the `battles layer
compared:` note of the report. Ignore one side only with a slot-qualified pattern (`s1:...`), never the whole field.
First evidence: Training trace `validation/btdb_20261017_163257_park_Training_m1` (Practice): slot 0's cash, income,
income timer and lives match on every compared frame (5 payouts) and its timers match up to frame 2069; the
Practice-only `(2, 2.0)` timer at 2070 is the first divergence (`tests/trace_real/test_training_park_economy.py`).
Real traces used by tests are named in `tests/trace_real/_traces.py`; the recordings still to make are `PENDING`
entries named after the sessions of `docs/ground_truth/PHASE_A_PLAN_2026-10-19.md` §0 (S and P1 recorded 2026-10-21:
`sandbox_park_S` / `sandbox_park_S2`, `private_wattle_P1`; P2 pending).

| Match type | What to record | Mechanics to compare (ROADMAP item) | Notes |
|---|---|---|---|
| Tutorial / offline practice | A full match to the end, with at least one farm, some eco sends and every power the mode allows | Income timer carry across rounds (A2); send cost and eco (A3); queue head tick (A4); single-client round-start rule (A5); boost ready tick and Tower Boost first active tick (A6); camo and regrow unlock round (A8); farm payouts (A10) | Safest; the opponent is scripted (`CCommandQueueGameController`), the tower list may be limited |
| Sandbox | (a) a farm-first vs eco-first run of 15+ rounds on one map; (b) a 2/x farm and a bank over 5 rounds; (c) sent MOABs before round 30; (d) a Heli in FollowPlayer | Farm vs eco cash per round (A12); farm shot timing and bank deposits/interest (A10); sent-MOAB half health and full-health children (A9); queue head tick (A4, the sent queue is compared) | Cash, income and powers are excluded from the diff here (HUD top-up); read cash deltas from the real trace itself while cash stays above 300000 |
| Battles TV (spectating) | Several replays of real players, ideally ones that use all three boosts and big rushes | Send cost and eco on both fields (A3); camo and regrow unlocks (A8); the three Boosts Only powers as real players use them (A7); real action timing for the opponent model | Both fields are mirrors (spectator stream): expect mirror lag; prefer the private match for exact ticks |
| Private match vs own second account | Full matches under the Boosts Only rules if the lobby offers them, with farms, banks, eco sends, rushes (including MOAB-class) and every boost; note which account hosted | Host slot and round-start rule with two clients (A5); send arrival latency for the latency model (B4b); boost ready tick and first active tick (A6); all three powers (A7); income carry (A2); send cost/eco and queue head (A3, A4); sent-MOAB half health under the real round rule (A9); farm and bank payouts (A10); Heli under the cursor (A11) | Read-only, `launch_traced.py --allow-private-match`; never lldb; never queue for matchmaking in that session. Record from both clients if both run on this Mac. **Recorded 2026-10-21:** `validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace` (session P; recorder v5; wattle_resorts; the private lobby offered **ClassicRules + Private**, not Boosts Only: the loadouts' own three powers plus a lottery tower, global power cooldown 4.0; the recording client was the **guest**, slot 1; both slots to round 17, game over at frame 17973; NO DIVERGENCE through 17972 in client mode: A2, A3 cost, A4 on the receiver, A5 guest half, A7 under ClassicRules (Monkey Glue, Improved Bloon Boost), A8 upper bound, A10 money + cap 5000, A11, A14 R8). Still to record: the host-slot swap (P2), a Boosts Only lobby (Tower Boost / Bloon Boost / RHS twice each), a local camo send in the first lit round, a bank click outside Sandbox, a sent MOAB at round 18 |

After each trace: add the result to `docs/simulator/engine_semantics.md` "Verified against real trace", close the
matching gap or knob in `docs/simulator/CONFORMANCE.md`, and tick the ROADMAP item (A13).

## 10. Growing the real-match dataset

Goal (ROADMAP D5): opening books, rush timing and opponent priors from what strong players actually do. The dataset
is built from recorder traces only (`bloonsim/trace/dataset.py`, tables in `bloonsim/trace/dataset_tables.py`,
design in `docs/decision/DESIGN.md` §7). Each Battles TV match you watch with the recorder becomes one record.

**What to record (in this order):**

1. Battles TV matches under the **default rules** (not Speed, Bananza or other modifier modes: those are kept in a
   separate group and never pooled with the default economy). Prefer high-ranked players.
2. Maps the dataset does not cover yet. `--check` (below) lists them; today only mine and park have default-rules
   matches. Aim for about 10 matches per competitive map first, then 30 or more (the priors are per 5-round bucket,
   so a bucket needs a few dozen player-rounds before its numbers mean much).
3. Matches with big rushes, MOAB-class sends and all three boosts; long matches (round 20 or later).
4. **Watch each match to the end**, until a player's lives reach 0, so the record has a winner. The three current
   traces ended earlier (`result.ended = "trace_end"`; only the player with more lives is known).
5. Private matches against your own second account under Assault / Boosts Only (the bot's target rules; Battles TV
   matches are Arena with FreePowerups): section 1 rules apply. They land in `validation/`; add them with `--ingest`.

**How (a batch of N matches takes about N x 7 minutes plus a few seconds per match to ingest):**

1. Launch once per session: `python3 -I tools/venv_run.py . tools/trace/launch_traced.py --wait`.
2. Open Battles TV and watch matches back to back. Each match is written to its own file under
   `game_data/traces/battles_tv/` (about 25-35 MB for a 20-round match under the default rules; a Bananza match to
   round 34 was 180 MB).
3. Quit the game after the batch, then build:
   ```
   python3 -I tools/venv_run.py . tools/build_dataset.py
   python3 -I tools/venv_run.py . tools/build_dataset.py --check
   ```
   The first command ingests every new trace under `battles_tv/` and `private/` (traces already in the manifest with
   the same sha256 are skipped; about 15 s per default-rules match, 70 s for a long Bananza match) and rebuilds
   `tables.json` and `priors.json` in `game_data/datasets/real_matches/` (git-ignored, like the traces). `--check`
   prints the coverage (maps, rounds, groups, rush events, reaction samples, missing competitive maps) and stale
   entries.
4. A single trace (for example a private match from `validation/`):
   `python3 -I tools/venv_run.py . tools/build_dataset.py --ingest game_data/traces/validation/<file>.btrace`.
5. Optional check that a record reproduces its trace in the simulator (spectator mode; seconds per 1000 ticks):
   `python3 -I tools/venv_run.py . tools/build_dataset.py --validate <match_id> --max-ticks 6000`.

Do not share the dataset: it holds other players' matches (section 0).
