# Account safety for real matches (scouting report, 2026-11-01)

Question from the owner: how should the bot integrate with real Battle Arena matches so the account stays safe?
This is a report only. Nothing was changed, launched or run. Part 1 is what the repo does today (read from the
code, not from the plan docs). Part 2 is what is public about cheat detection in Bloons TD Battles 1. Parts 3 to 6
are the recommendation, a checklist, open questions and sources. Every public claim is marked **confirmed**
(a primary source), **reported** (players on forums) or **inference** (my reading).

## 1. Summary (ten lines)

1. The bot can play real matches with a moderate, not a low, chance of the account being flagged. Nothing public
   says Ninja Kiwi detects injected code or memory reading as such; what it detects is changed game values and
   changed data files, which the dylib never does.
2. The game has its own client-side detector (symbols `CEvent_FirstTimeHackerDetected`, `GetTreatPlayerAsHacker`,
   `CalculateDataHash`, encrypted `CCryptVar` fields). **Settled 2026-11-01 (`DETECTOR_STATIC_2026-11-01.md`):**
   its six triggers are a memory-edited encrypted value, profile counters above fixed caps, cash that did not
   drop after a purchase, a money change above 300000, a lives gift of 1001+, and a flag sent by the server.
   Nothing checks code, vtables, loaded libraries, frame timing or input. The read-only dylib cannot trip it.
3. Ninja Kiwi's terms forbid "autoplay" and "bot" explicitly and require an "unmodified client". A flag is
   contractually justified whatever the technique. The owner has accepted this (decisions log 2026-11-01).
4. The realistic risk, in order: (a) a human watching the match or its Battles TV replay reports the account, and
   support flags it by hand (confirmed to exist); (b) server statistics (volume, win rate, play around the clock,
   the per-action analytics stream) on an account climbing to rank 1 (no public evidence; inference). The client's
   own detector reacting to the dylib is **ruled out** by the static read (`DETECTOR_STATIC_2026-11-01.md`).
5. Input telemetry (mouse paths, click timing) is not sent to Ninja Kiwi as far as anything public says. What the
   opponent and the replay do see is the timing of every placement, upgrade, send and power, tick-exact.
6. The bot as built reacts far faster than any human: powers fire on the decision that sees the wave (about 0.1 to
   0.5 s). Pro defenders react at a median of 3.8 s, the fastest tenth at 0.4 s. A tick-exact replay of fifty such
   reactions is what gets a human to report.
7. The repo cannot play an online match today: the dylib goes dormant in every live online match, the input drain
   refuses commands while a live match runs, and the live actuator still arms the global `CGEventPost` backend,
   not the in-process ring. These are deliberate locks; opening them is the first implementation step.
8. What is at stake is the Ninja Kiwi login's Battles save: medallions, rank, purchases, access to arenas and
   events. The flag is per game, not per account; the Steam account itself is not at risk (no Valve Anti-Cheat).
9. Recommendation: in-process input with human-shaped timing (paths, hold times, reaction delays sampled from the
   measured pro distribution), bounded daily volume, a dedicated account, Training then private match then a few
   low-arena matches reviewed on Battles TV before the ladder.
10. Open: which account; whether to spend half a day on the detector's trigger analysis first; the daily cap.

## 2. What the repo does today (read from the code)

### 2.1 How the game is launched and how the dylib gets in

* `tools/trace/launch_traced.py` starts the game binary directly (`BTDB-Steam.app/Contents/MacOS/BTDB-Steam`),
  not through Steam, with `DYLD_INSERT_LIBRARIES=tools/trace/build/btdb_recorder.dylib`, `SteamAppId` and
  `SteamGameId` = 444640, plus the `BTDB_TRACE_*` variables. Steam must be running for the Steam API to come up.
  The app bundle is never modified. The binary is unsigned and has no hardened runtime, which is why the
  insertion works (`docs/ground_truth/RUNBOOK.md` §2).
* The dylib (`tools/trace/recorder.cpp`, x86_64, the game runs under Rosetta 2) refuses to arm unless the main
  image UUID equals the analysed 6.24 build. It installs hooks by **swapping data pointers in the game's vtables**
  (`__DATA,__const`); no code bytes are patched. Hooked slots: `CGameScreen::Process` (match detector),
  `FixedProcess` of the five player-slot controllers (per-tick snapshot), the `HandleGameNetTick` thunk (net tick
  record), `CBloonsTD5Game::DrawView` (screen state), the `DownloadedReplay` callback (replay files). Every hook
  calls the original and then reads memory. The dylib never writes a game value.
* **Dormant rule (today's lock).** `begin_match` classifies each match. A live online match (we are a player,
  `CGameScreen+0x6c4` set, `_g_bSkipGameConnection` clear) makes the recorder permanently dormant: every swapped
  pointer is restored, nothing is recorded, every input command is refused. The only exception is
  `BTDB_TRACE_ALLOW_ONLINE=private` (read-only recording of a private match), and even then
  `input_refusing()` returns true for the whole match (`recorder.cpp` line 1216: `g_dormant || g_live_online`).
  The planned `BTDB_MATCHMAKING_MODE` build (`docs/live/G3_PLAN_2026-10-21.md` §3.10, branch `live-armed`) does
  not exist: there is no such branch in `git branch` and no such symbol in `recorder.cpp`.
* The dylib also **calls game code** in three places: the input drain (below), the Battles TV harvest
  (`CReplayManager::SearchReplays` / `RequestReplayData`, one request per 5 s, from the main menu only), and the
  HTTP manager pump of the hidden-window mode. The harvest ran overnight on 2026-10-30 on the owner's account and
  saved 273 replays. No flag was reported afterwards; that is weak evidence that steady client-side list and
  download calls are not punished.

### 2.2 How input reaches the game

Two paths exist, and they are not the same.

* **In-process ring** (`bloonsim/btv/inproc.py`, `recorder.cpp` feature `input`). Python writes 64-byte commands
  into the shared-memory segment `/btdb_input` (60 slots). A `CFRunLoopTimer` in the dylib drains it every 10 ms
  **on the AppKit main thread**, builds an `NSEvent` for the game window and calls the game view's own handlers
  (`-[NSGLView mouseDown:]`, `mouseUp:`, `mouseMoved:`, `mouseDragged:`, `keyDown:`, `keyUp:`). Nothing goes
  through the system event tap; the system cursor does not move; no other window can receive the event. A
  `CLICK` is `mouseMoved:` plus `mouseDown:` at the target point, then `mouseUp:` after `hold_ms` (default 50 ms,
  capped at 100). A `KEY` is `keyDown:` then `keyUp:`. Commands older than 2 s are refused as stale; at most 20
  per tick. Today only the Battles TV navigator uses this backend (`btv/session.py` `GuardedBackend`: stop
  file, allowlisted transitions, denylisted play / matchmaking buttons, at least 1 s between clicks plus random
  jitter, 60 clicks per match).
* **Global OS events** (`bloonsim/screen/backends.py` `QuartzBackend`). `CGEventCreateMouseEvent` +
  `CGEventPost` at the HID tap: a click is move, down, 20 ms sleep, up, at one point. Needs the Accessibility
  permission. **This is the backend `bloonsim/live/run.py` arms** (`_input_backend`: `QuartzBackend(armed=True)`
  after `OfflineGuard.check`). The live actuator (`bloonsim/live/actuate.py` `ScreenActuator`) has never been
  wired to the in-process ring. This contradicts the 2026-10-26 decision ("no system-wide mouse or keyboard
  events") for the live bot; the decision was applied to the Battles TV recorder only. (Changed the same day by
  branch `live-aim-act`: the live bot arms the in-process ring; §4.7 item 2.)
* **Guards on the live path.** `OfflineGuard` accepts only Training matches (plus a private match with
  `--allow-private` and a typed confirmation line). An Arena match is refused. The stop file
  `game_data/traces/STOP` disarms everything.

### 2.3 Mouse path and click shape

Both backends **teleport**: one `mouseMoved` at the target point, then the press. There is no path, no
acceleration, no overshoot, no hover. Hold time is a constant (20 ms Quartz, 50 ms in-process). Placement is a
click on the shop button, then a click on the field point (or press on the shop, release on the field with
`place_mode="drag"`); upgrade, sell and targeting select the tower with a click and then press a hotkey or the
panel button (`docs/io/README.md` "Actuator"). Nothing in the repo randomises positions within a button or varies
the hold.

### 2.4 Timing the bot would show

| what | value today | where |
|---|---|---|
| gap between two actions | 0.12 s fixed (`Timing.between_actions`) | `screen/actuator.py` |
| wait after a click / key | 0.08 s / 0.06 s fixed | same |
| decision cadence (live) | one decision per 6-tick frame = 0.1 s | `live/loop.py` |
| decision period / phase / reaction delay in the harness | period U{4..8} ticks, random phase, delay U{0..12} ticks (0 to 0.2 s) | `eval/harness.py` `Jitter` |
| policy pause before a reaction | 0 s (`react_delay_s = 0`): powers / sells fire on the decision that sees the wave | `decision/config.py` |
| modelled think latency | periodic 84 ticks (1.4 s), rush 60 ticks (1.0 s) | same |
| measured send-to-event-decision (replayed feed, 2 workers) | p95 425 ms (mine / park), 1.2 s swamp | ROADMAP E7 status |
| threat think wall time | 0.66 to 0.77 s mean, max 2.1 s | same |
| frame age when read (ring) | 7 to 9 ms p50 | `docs/live/results/g3_w1w2_2026-10-22.md` |

So a reaction (Tower Boost, Red Hot Spikes, an eco sell) would land about 0.1 to 0.5 s after the first bloon of a
rush spawns, every time, at the same gap, with teleporting clicks 120 ms apart. Placements and upgrades follow the
line at the tick cash allows.

### 2.5 What humans do (the measured model)

`bloonsim/decision/humanreact.py` and `human_reactions.json` (fit on 285 pro matches, 3245 rushes, pro rooms):
first spending reaction after the rush's first spawn, in ticks (60 per second):

| class | n | p10 | p25 | p50 | p75 | p90 |
|---|---|---|---|---|---|---|
| all | 3245 | 24 (0.4 s) | 91 (1.5 s) | 227 (3.8 s) | 479 (8.0 s) | 844 (14 s) |
| Blimp | 686 | 9 | 49 | 174 | 500 | 800 |
| Ceramic | 34 | 11 | 57 | 143 | 315 | 402 |
| Rainbow | 113 | 18 | 66 | 130 | 182 | 408 |
| Lead | 172 | 16 | 74 | 183 | 318 | 484 |
| BWZ | 576 | 32 | 94 | 201 | 382 | 679 |
| YP | 1059 | 30 | 109 | 243 | 465 | 970 |
| RBG | 605 | 60 | 158 | 382 | 724 | 1134 |

About 5 % of pro defenders never spent during the window. The median pro makes 7 spending actions per rush
window (14 against a blimp). The bot's reaction sits at or below the human p10 on every rush. That is the
signature a watcher sees.

### 2.6 Match synchronisation as the repo has measured it

From the recorder work (RUNBOOK §4, §7): each client simulates its own field and is authoritative for it; the
opponent's field on our screen is a mirror driven by messages; sends are messages that enter the receiver's
queue one tick after the stamp; lives changes travel as network event 9; a net tick every 2 s carries the
sender's cash, income, ping and clock; the host (slot 0) schedules round starts and the guest takes them from
`SHostStartingARound` messages. **Inference:** no server simulates the match. A desync between the two clients
is invisible to the server; each client reports its own state. This is consistent with players describing
"desync" outcomes (Part 2). It also means an impossible action by us would be judged by the opponent's client,
not a server, unless the server checks the final report against its own ledger (unknown).

### 2.7 The lobby and matchmaking

No code enters a lobby, picks a loadout, skips a map or queues (`docs/backlog/FEATURE_QUEUE.md` §7, review §6).
The owner decided that queuing, rank and session rules are theirs (decisions log 2026-11-01); the in-match lobby
steps are open items depending on E4 and E5. **Update 2026-11-01 (branch `live-lobby`):** the in-match lobby machine
(`bloonsim/live/lobby.py`: loadout, map skip, powers, handoff, result, no input under the opponent-disconnected dialog,
stop with a screenshot on any unknown screen) and the flag-sign reader of §5 item 8 (`bloonsim/live/flagsign.py`)
exist, dry run only; their click maps wait for the owner's screenshots (`FEATURE_QUEUE` §7).

## 3. Threat model

**Status 2026-11-01:** the client-side detector, the data hash and the client's telemetry were read from the binary
in `docs/live/DETECTOR_STATIC_2026-11-01.md` (addresses pinned in `tools/trace/gen_layout.py`). Result: the
"client integrity / injection" row below is **low, known** (no code, library, vtable or timing check exists; the
six triggers are values the dylib never writes or a server decision); the "input telemetry" row is **low, known**
(139 analytics events, none about mouse, clicks or reaction times; actions are reported with game time and
position, as for every human). The other rows are unchanged.

### Confirmed facts that frame every channel

* **Terms of service** (Ninja Kiwi Ltd, Steam-hosted copy dated 5 April 2024; the September 2021 version says
  the same in older words): players "will only connect to the Application, Ninja Kiwi Login, and Services
  through legitimate, unmodified clients"; "use of modified clients is tolerated for private single player use
  and private co-op games"; "any such modified activity will lead to the automated or manual segregation and/or
  suspension of your Ninja Kiwi account, which you may appeal by contacting the community management team"; the
  licence section forbids "any attempts to modify, hack, cheat, autoplay, bot, datasniff, data capture, interfere
  with, disrupt ..." and says promoting such use "through video, stream, social network, public display" leads
  to segregation or suspension. [S1][S2]
* **No Valve Anti-Cheat.** The Steam store page of app 444640 lists Achievements, Trading Cards, In-App Purchases,
  Leaderboards, Family Sharing; no "Valve Anti-Cheat enabled" line. [S3] No third-party kernel or user-mode
  anti-cheat is named anywhere. The binary imports no `ptrace`, `task_for_pid` or `_dyld_image_count` symbol
  (grep on the repo's copy `game_data/bin/BTDB-Steam`), so it does not enumerate loaded libraries or check for a
  debugger by those routes. **Inference:** detection, where it exists, is value- and file-based.
* **The client has its own detector.** The 6.24 binary contains `CEvent_FirstTimeHackerDetected`,
  `GetTreatPlayerAsHacker`, `GetTreatPlayerAsHacker_Internal`, `bIsHacker`, `gs_bRefreshHacker`,
  `OpponentWasHacker`, `HackerAmnestyEvent`, `ProcessHackerAmnesty`, `btdb_hackerAmnesty`,
  `CalculateDataHash`, `GetDataHash`, `GetCachedFileDataHash`, `_g_DataHashPartial`, `HashHelper::MD5File`, and
  the string "Your opponent has been disconnected because they weren't playing by the rules!". Cash, income,
  lives, round, pierce, ammo and power-use counters are `CCryptVar` fields (two encrypted copies with keys,
  `tools/trace/gen_layout.py`). `CGameProfile::AddHealth` turns a lives gift of 1001 or more into -2 (the
  engine notes call this anti-cheat, `docs/simulator/engine_semantics.md` §6.4). **Inference:** the detector
  compares the two encrypted copies of a value (a memory editor changes one) and hashes the data files
  (`data.jet`); an "amnesty" path exists, so flags can be lifted by the server. What else triggers
  `FirstTimeHackerDetected` is not known; the callers were not traced in this report.
* **What a flag does** (Blooncyclopedia, which cites Ninja Kiwi's support article "Account Flagged for Hacking",
  August 2022): the flag is set "if Ninja Kiwi considers the player to be a cheater"; automatic triggers are
  "altering its files or memory at runtime, obtaining items or microtransaction-exclusive content illegitimately,
  or achieving impossible scores in events"; "The Support Team can also manually flag players reported for
  cheating"; in Battles, "If the game's cheat detection triggers in the middle of a match, the offending player
  automatically surrenders"; "Online matchmaking only matches flagged players against other flagged players";
  the Weekly Competition leaderboard shows "No data found"; the version string gains a space; "The only way to
  remove the flag through legitimate means is to request Ninja Kiwi's Support Team"; the flag "is separate for
  each game and does not affect the account as a whole". [S4] (Fan wiki quoting the official article; the
  article itself could not be fetched: support.ninjakiwi.com refused the request.)
* **Developer statements.** `samninjakiwi` (Steam, 6 Feb 2017) on autoclickers: "Yes. You're matched with mobile
  players in quick matches, so anything that gives you an unfair advantage is not encouraged." No enforcement
  statement. [S5] `samninjakiwi` (May 2016): accounts can be checked if users email their user ID through the
  support link. [S6]

### Channel by channel

| channel | what is known | what the design does | risk | reasoning |
|---|---|---|---|---|
| **Client integrity / injection** | Detector exists (above). Flag triggers named by NK: file or memory alteration. Players: editing `data.jet` flags "instantly" (reported, 2019) [S7]; "the game only verifies your file is legit when you enter a public arena/match or a tournament" (reported, 2018) [S8]; one Cheat Engine user: "the cheats themselves don't get detected by the game", flagged later by the developers (reported, 2016) [S6]. | Dylib swaps vtable pointers in the game's data segment, never a game value, never a file. Offsets are UUID-locked to 6.24. | **medium, unknown** | No value is changed, so the encrypted-copy check cannot fire. A data-segment hash would catch the swapped pointers, but no symbol suggests one; nothing public reports a flag from a read-only tool. The trigger analysis (Part 5, Q2) would settle it. |
| **Input telemetry** | Nothing public says mouse paths or click timing are sent to NK. The binary's input path (`NSGLView` handlers to `CInput`) feeds the game only. | Teleporting clicks, fixed 20/50 ms holds, 120 ms gaps. | **low** as a server channel; **medium** as a local-detector input if the detector reads input statistics (no evidence). | In-process events are indistinguishable from real ones to the game; OS events are distinguishable by the `CGEventPost` source flags only to a process that inspects them, which this game does not appear to do. |
| **Action timing and patterns** | Every placement, upgrade, send and power is a message the opponent's client receives and the replay stores tick-exact (`docs/ground_truth/REPLAY_FORMAT.md`). Battles TV publishes replays of arena matches; the harvest fetched 285 of them from the client's own list. | Reactions 0.1 to 0.5 s after the first spawn, no variance; 120 ms between actions. | **high** (for a human report) | A top-arena replay with fifty sub-p10 reactions and metronome spacing reads as a bot to any experienced viewer. This is the channel that leads to the confirmed manual flag. |
| **Match sync validation** | Each client is authoritative for its own field (repo measurement). Desync blamed by players for mismatched outcomes (reported, 2016 to 2021) [S9][S10]. A mid-match client detection makes the offender surrender (confirmed, wiki quoting NK). | The bot issues only legal actions through the game's own input handlers; the game validates each (cash, queue, placement) exactly as for a human. | **low** | Nothing we send is impossible. A disconnect counts as a loss, not a flag ("Your opponent has disconnected, waiting for their response ... you will receive a loss", binary string). |
| **Server-side statistics** | No public source. NK flags "impossible scores in events" automatically (confirmed). The Weekly Competition is an event. | Nothing today. | **low to medium** | A new account winning 90 % at ZOMG with 20 hours a day of play is an outlier a human operator could look at; there is no evidence of automatic volume flags in Battles 1. |
| **Opponent reports** | Support flags reported players by hand (confirmed). Report threads existed on NK's own forum (2016) [S11]. Players describe not being told when flagged (reported, 2021) [S12]. | Nothing today. | **high** | The combination of "unknown account, climbs fast, plays like a machine" invites reports; the replay gives the reviewer the evidence. |
| **Account age and play volume** | No public evidence of age or volume rules. Players report the hacker pool makes matches take "every 2 hours" (reported, 2023) [S13]. | Nothing today. | **medium** | Weak as a trigger on its own; strong as a multiplier for the report channel. |
| **Being in the hacker pool without knowing** | Players say you are not notified; signs: leaderboard "No data found", version string with a space, slow matchmaking, opponents who cheat openly (confirmed signs via wiki; reported experiences). | Nothing reads these. | n/a | Must be checked after every session (Part 4). |

### Reported experiences worth knowing (player accounts, not policy)

* Flags from modding in practice or private matches were lifted by support within days when the player asked
  and removed the mod first (July 2017, June 2018, December 2022) [S13][S8]. One 2020 reply claims NK never
  unbans cheaters [S14]; one 2023 player says they kept being re-flagged after a reset [S13]. Support's tolerance
  is for modding in private; nothing suggests tolerance for a bot in arenas.
* A 2017 player flagged after about 15 minutes of Cheat Engine use, noticed two weeks later via opponents [S15].
* A 2016 cheat-tool user says the money checks exist in several places ("got past one of several money
  modification checks") and that the flag came later from the developers, not from the game [S6]. Consistent with
  the `CCryptVar` design plus server-side review.
* The game is still supported in 2026 (Blooncyclopedia series page) [S16]; the Flash version is gone.

## 4. Recommended integration design before the first real match

### 4.1 Input production

**Status 2026-11-01:** the measured pro numbers for the gap, first-upgrade, eco-burst and aim items below are in
`bloonsim/decision/human_timing.json` (`tools/timing_tables.py`; tables and reading in
`docs/strategy/results/pro_timing_2026-11-01.md`); mouse path and click shape are not in the dataset.

* **In-process ring, not OS events.** Build the live actuator's backend on `btv/inproc.py` `InProcBackend`
  (window coordinates; the planner's screen points converted with the window origin). Retire `QuartzBackend` from
  `bloonsim/live/run.py` for online play. Reasons: no Accessibility permission, no stray clicks into other
  windows (the 2026-10-26 incident), events identical to real ones for the game, and the dylib is in the process
  anyway. The detection difference between the two paths is nil as far as anything public says; the
  operational difference is large.
* **Mouse path.** Before each press, send 4 to 10 `MOVE` commands along a curved path from the last point to the
  target (the drain runs every 10 ms, so a 150 to 400 ms path fits), with a small overshoot and settle. Land
  inside the button at a random offset (normal, about a quarter of the button's half-size), not at its centre.
  The game only reads `locationInWindow`, so this costs nothing in reliability.
* **Click shape.** Hold time lognormal, median 80 ms, range 50 to 160 ms (the dylib caps at 100 ms today: raise
  the cap to 200). Double actions on the same button (two upgrades) at least 180 ms apart.
* **Gaps between actions.** Replace the fixed 0.12 s with a lognormal gap, median 300 ms, p90 about 700 ms, never
  under 150 ms; a longer pause (1 to 3 s) after a placement before its first upgrade, as humans do.
* **Reaction delay.** Do not fire a reaction on the decision that sees the wave. Sample the delay from the
  measured pro distribution of the threat class (`HumanReactionModel.delay(cls, q)` with `q` drawn uniformly
  from a band), and choose the band per situation: a quantile between p10 and p40 (0.4 to 2.5 s for the pooled
  row; 0.15 to 1.5 s against a blimp) when the fork says the rush is lethal without the reaction, between p25 and
  p60 otherwise. Clamp so the reaction still lands before the fork's break tick minus a margin. This keeps the
  bot at the fast end of human play without being outside it. The finders already model the defender with this
  distribution, so the policy and the model stay one thing (B3 identity): the forks must use the same sampled
  delay (`react_stamp_ticks`).
* **Eco sends.** Humans send eco in bursts with irregular gaps (the pro eco schedule replays the recorded ticks;
  `proline-eco`). Add jitter of 0.3 to 1.5 s to every scheduled send and skip or merge about 5 % of them.
* **Idle behaviour.** A human moves the cursor between actions. Send a few slow `MOVE` commands per 10 to 20 s
  towards the field or the HUD when nothing is pending. Cheap and harmless.
* **Hotkeys.** Use them where the layout confirms them (1 to 4 towers, 5 to 7 powers, `,` `.` upgrades, Backspace
  sell, Tab targeting): fast human players use hotkeys, so hotkey use is not a tell; the timing shape above
  applies to key presses too.

### 4.2 Actions to avoid entirely

* Never a reaction under about 150 ms after the first spawn, never two reactions in the same frame.
* Never exceed the client's own rules (queue of 5 sends, cash); the planner already refuses these.
* Never act while the "opponent disconnected, waiting" dialog is up; never leave a match through the stop file in
  a way the game counts as a disconnect when a surrender button exists.
* Never run the Battles TV harvest, the hidden-window mode or any list / download call in a session that plays
  matches. One posture per launch.
* Never play with lldb attached, with the file-channel trace on (ring only, as `live-armed` designed), or with any
  other tool that pauses the process.
* Never use the main account's client with the dylib loaded. Steam launch options with `DYLD_INSERT_LIBRARIES`
  (RUNBOOK §3 step 2) must never be left set.
* No streaming or posting of the bot's matches (the terms name promotion as a separate offence).

### 4.3 Session length and daily volume

* At most 2 to 3 hours per session, 2 sessions per day with hours between them; 10 to 20 matches per day; no
  play in the same 6-hour window every day; at least one day per week off. Pro replays are 6 to 10 minutes of game
  time each; 20 matches is about 3 hours of play plus lobby time, within what a dedicated human does.
* The first week: 2 to 4 matches per day, at a low arena, every replay reviewed.
* Stop rules the owner runs anyway (loss streak, medallion floor) also serve safety: a sudden long winning streak
  on a new account is what gets watched.

### 4.4 Account choice and what is at stake

* The flag is per game and per Ninja Kiwi login (confirmed via the wiki's quote of NK). At stake: that login's
  Battles save: medallions, rank, Club pass, bought powers, access to arenas, events, clans, the leaderboard.
  Not at stake: the Steam account (no Valve Anti-Cheat; Battles is free to play), other Ninja Kiwi games on the
  same login (per the same source), and any purchase in other games.
* Recommendation: a **dedicated Ninja Kiwi login** on a dedicated Steam account, never used for anything else,
  with no Club pass until the integration has survived 50 matches. The owner's main account is never launched
  with the dylib. The owner says the account does not matter; what matters is that a flag on the dedicated
  account costs nothing but time and tells us something, while a flag on the main account costs its history.
* Be aware the terms forbid alternate logins "in any way that enables or supports tampering with other players"
  and "clone accounts"; a second account that plays its own matches is not that, but it is not blessed either.
* Know the recovery path before you need it: support@ninjakiwi.com, the user ID, the exact session log. An appeal
  that says "modding in private, removed it" has worked for players; an appeal for a bot in arenas has no
  precedent and should not be expected to work.

### 4.5 Order of play

1. **E4, Training (offline).** The dormant rule never fires; the full chain runs: ring feed, in-process input with
   the timing layer, memory verification. Measure click-to-effect and the reaction distribution actually produced.
2. **E5, private match against the second account.** Requires the dylib to deliver input in a live private match
   (today `input_refusing()` refuses). Both clients recorded; the replay of the match read back and checked for
   the human-shape metrics below.
3. **Three to five Arena matches at the lowest arena the loadout allows**, one per day, each replay fetched from
   Battles TV by match id and reviewed: reaction delays, action gaps, click-to-click cadence. Check the flag signs
   after every match (Part 5).
4. Then the ladder, with the volume limits above.

### 4.6 What to log so a flag can be explained afterwards

Per launch and per match, kept together under one session id:

* `recorder.log` of the launch (features, armed / dormant lines, every `input_cmd` / `input_err`), the ring-only
  trace header, and the exact dylib build hash and game UUID.
* The actuation log (every input event with wall time and loop clock), the decision log, the latency log; from
  these: reaction delay per rush (first spawn to first spend), action gap histogram, click hold histogram, clicks
  per minute.
* The net tick records (opponent ping and clock), disconnect and "not playing by the rules" messages if ever seen
  (a screen capture on every unknown screen).
* The match's Battles TV replay file and id, the opponent's name and room, the result, medallion change.
* A daily flag check (Part 5 item 1) with a screenshot of the leaderboard and settings version string.
* Account ledger: medallions, rank, arena, matches per day, hours per day, so volume can be shown.

**Status 2026-11-01 (branch `live-session-log`):** `bloonsim/live/run.py` makes one session id per invocation and
writes it into every latency / actuation row, the decision log's header and summary, and the summary's `session`
block (mode file, `recorder.log` path and byte range, trace header with the game UUID, map / mode / live_online / slot,
start and end wall time, actions by kind, stop reason); `tools/live_session_report.py` prints actions by kind and the
reaction delay / action gap / hold quantiles against `human_reactions.json` (and `human_timing.json` when present),
flagging every quantile below the pro p10 (docs/io/LIVE_CALIBRATION.md §7b "Session log and timing report"). Not
logged yet: click hold times (the backends do not report them), the dylib build hash, net tick records, the Battles TV replay id / opponent / result / medallions, the daily flag check
and the account ledger.

### 4.7 Code that must change before E10 (status as of the night of 2026-11-01)

1. `recorder.cpp`: a matchmaking mode behind a compile flag (G3 §3.10 design): a live online match stays armed,
   ring only, and `input_refusing()` allows commands in the bot's own live match. This inverts the safety rule
   that protected recordings; it must be a separate build with its own mode file and launch flag.
   **Done 2026-11-01 (branch `live-armed`):** `build.py --matchmaking-mode` (define `BTDB_MATCHMAKING_MODE`,
   mode file `matchmaking`; the default build writes `default` and compiles the code out), `launch_traced.py
   --allow-matchmaking` (refuses without the mode file, prints the RUNBOOK §0 caveats, needs the typed line `I
   accept the ban risk`); the armed match is ring only unless `BTDB_TRACE_ONLINE_FILE=1`; spectating and
   replays stay refused in every build. Unconfirmed until the first online match: the game accepting the
   in-process input online and no disconnect from staying hooked.
2. `bloonsim/live/actuate.py` / `run.py`: `ScreenActuator` over `InProcBackend` with a window-coordinate
   adapter; `QuartzBackend` no longer constructed for online play; `OfflineGuard` gains an explicit online mode
   that accepts Arena only with the mode file, the launch flag and a typed line.
   **Status 2026-11-01 (branch `live-aim-act`): done on the Python side.** `run.py` arms `InProcBackend` behind
   `WindowInput` (screen points minus the window origin) for every armed run, offline included; no `QuartzBackend`
   anywhere in `bloonsim/live/`. `OfflineGuard(allow_online=True)` (`--online`) accepts a live online Arena match
   only with `tools/trace/build/btdb_recorder.mode` = `matchmaking` and the typed line `I accept the ban risk`. It
   Item 1 is merged too; the main checkout's dylib is built in mode `default`, so `--online` is refused until
   the matchmaking build is made on purpose before an online session.
   **Hand aim (Dartling Gun / Mortar), same branch: wired.** One pointer move per decision to the Dartlings' shared
   hover point (no click); a Mortar is select + target button + one click (refused until the layout has the
   button); verified by the tower's `manual_x/y`. Note for this report's threat model: every aim change reaches the
   opponent as a tick-stamped network event (15) per tower, so a Dartling re-aimed on most decisions is visible in
   the replay as a stream of aim events. Measured since (`docs/strategy/results/pro_timing_2026-11-01.md`):
   47 % of pro Dartlings are ever re-aimed; those that are send a median 6.2 aim gestures per minute, 77 px per
   gesture; the actuator aims only on idle decisions, which is still more often than that.
3. A human-timing layer between the planner's steps and the backend: paths, holds, gaps, reaction sampling as in
   4.1, with its parameters in one JSON file and every sampled value logged.
   **Parked by the owner 2026-11-01 ("human timing later").** The pro numbers it will read are in
   `bloonsim/decision/human_timing.json` (gaps, upgrade delay, eco bursts, aim cadence) and
   `human_reactions.json` (reaction delays per threat class).
4. The finders' defender delay and the policy's reaction delay drawn from the same sample (B3). Parked with 3.
5. The in-match lobby steps (`FEATURE_QUEUE` §7) and the flag-sign reader (leaderboard "No data", version string).
   **Done 2026-11-01 (branch `live-lobby`), logic only:** `bloonsim/live/lobby.py` (state machine on the
   Battles TV navigator's gate; refuses armed runs while any click map is a placeholder) and
   `bloonsim/live/flagsign.py`; the twelve screenshots the click maps need are listed in `FEATURE_QUEUE` §7.
6. **Done 2026-11-01:** the static pass on `CEvent_FirstTimeHackerDetected` callers and `CalculateDataHash` inputs
   is `docs/live/DETECTOR_STATIC_2026-11-01.md` (branch `trace-detector`); the triggers are named and pinned.
   It also settles the aim gesture for item 4 (a mouse move alone aims the Dartling and steers the Heli).

## 5. Checklist: watch out for this before doing anything (in order)

1. The dylib is dormant in every live online match and the input drain refuses during any live match: the bot
   cannot play online until the matchmaking build exists. Reason: `recorder.cpp` `begin_match`, `input_refusing`.
2. `bloonsim/live/run.py` arms the global `CGEventPost` backend, not the in-process ring. Reason: `_input_backend`.
3. Reactions fire at 0.1 to 0.5 s with no variance, below the fastest tenth of pro defenders. Reason: §2.4, §2.5;
   the replay shows it tick-exact.
4. All clicks teleport with fixed hold times and a fixed 120 ms gap. Reason: `Timing`, both backends.
5. The terms name "autoplay" and "bot" as grounds for segregation or suspension; there is no technique that makes
   the bot compliant. Reason: [S1].
6. The client has its own detector with unknown triggers; nobody has read its callers. Reason: binary symbols.
7. Every arena match becomes a public replay with the whole input stream. Reason: `REPLAY_FORMAT.md`, harvest.
8. A flag is silent; you learn of it from "No data found" on the leaderboard, a space in the version string, slow
   matchmaking and opponents who cheat openly. Reason: [S4], [S12]. Check after every session.
9. A flag sticks to the Ninja Kiwi login's Battles save; use a dedicated login, never the main one with the dylib.
   Reason: [S4], the Steam launch-options footgun in RUNBOOK §3.
10. Never mix postures in one launch (harvest, hidden window, trace file, lldb) with a played match. Reason: each
    adds client calls or pauses the process; a pause online is a disconnect and a loss.
11. The 2026-10-30 overnight harvest already made hundreds of client-side download calls on the owner's account;
    check that account for the flag signs before deciding which account plays. Reason: [S4] signs; no report yet.
12. Keep the session log of 4.6 from the very first Training run; without it a flag cannot be explained or
    appealed. Reason: support asks for the user ID and what was done.

## 6. Open questions for the owner, with recommendations

1. **Which account plays?** Recommendation: a new Steam account with a new Ninja Kiwi login, no purchases until 50
   matches survived. The main account never runs with the dylib.
2. **Spend half a day on the client detector's trigger analysis before E5?** Recommendation: yes. It is the only
   item that can move the injection risk from "unknown" to "known", it uses tooling that exists (`gen_layout.py`
   evidence rows), and it needs no game launch.
3. **Daily volume cap?** Recommendation: 10 to 20 matches, two sessions, one day off per week; start with 2 to 4
   per day. The owner handles queuing, so this is the owner's rule to set.
4. **How human must the reactions be?** Recommendation: sample the delay from the measured pro distribution
   between p10 and p40 when the fork needs it, p25 to p60 otherwise, and accept the small strength cost; never
   below 150 ms. The alternative (instant) is the single most visible tell.
5. **Private match first with input (E5 option b)?** Recommendation: yes; the opponent is our own second account,
   and it is the only way to check the human-shape metrics on a real replay before strangers see one.
6. **Accept that an appeal after a bot flag is unlikely to work?** Recommendation: yes, treat the dedicated
   account as consumable; the purpose of the dedicated account is to make that acceptable.
7. **Ring-only trace in online matches (no file)?** Recommendation: yes, as the G3 design said; the file channel
   adds disk writes and a thread, and the replay is the record anyway.

## 7. Sources

Primary (confirmed):

* [S1] Ninja Kiwi Terms of Service and Privacy Policy, last updated 5 April 2024 (Steam-hosted copy):
  https://store.steampowered.com/eula/2876550_eula_0
* [S2] Ninja Kiwi Ltd Terms of Service, last updated 1 September 2021 (Steam-hosted copy for Battles 2):
  https://store.steampowered.com/eula/1276390_eula_0
* [S3] Steam store page, Bloons TD Battles (app 444640), feature list without Valve Anti-Cheat:
  https://store.steampowered.com/app/444640
* Game binary 6.24, repo copy `game_data/bin/BTDB-Steam`: symbol and string search (this report, §3).
* Repo code cited by path throughout Part 1.

Secondary (fan wiki quoting Ninja Kiwi's support article; the article itself was not reachable):

* [S4] Blooncyclopedia, "Hacker flag" (cites Ninja Kiwi support "Account Flagged for Hacking", August 2022):
  https://www.bloonswiki.com/Hacker_flag
* [S16] Blooncyclopedia, Bloons TD series page (Battles 1 supported in 2026):
  https://www.bloonswiki.com/Bloons_Tower_Defense_(series)
* Bloons Wiki (fandom) "Hacking" and "Cheating" pages (not fetchable this session, returned 402; summarised in
  search results only): https://bloons.fandom.com/wiki/Hacking , https://bloons.fandom.com/wiki/Cheating

Developer posts on Steam (confirmed statements, limited scope):

* [S5] "Are autoclickers frowned upon?" (Feb 2017, `samninjakiwi` reply):
  https://steamcommunity.com/app/444640/discussions/0/135508031957322601/
* [S6] "Cheaters..." (May 2016; `samninjakiwi` on support checks; a cheat-tool user on detection):
  https://steamcommunity.com/app/444640/discussions/0/364040961444962733/

Player reports (unverified):

* [S7] "Is modding allowed?" (2019 to 2023): https://steamcommunity.com/app/444640/discussions/0/1813170373214472563
* [S8] "Flagged for hacking" (June 2018; file check on entering a public match; unflagged by support):
  https://steamcommunity.com/app/444640/discussions/0/2788173147737252351
* [S9] "Hackers?" (June 2016; lag vs hacking): https://steamcommunity.com/app/444640/discussions/0/357288572123800063/
* [S10] "cheating" (Aug 2017; invulnerable opponent after a disconnect):
  https://steamcommunity.com/app/444640/discussions/0/1473095331497235692/
* [S11] Ninja Kiwi forums, mobile BTD Battles hacker / cheater report thread (not reachable this session, 522):
  https://forums.ninjakiwi.com/forum/mobile-games/bloons-td-battles-aa/187-mobile-btd-battles-hacker-cheater-report-thread
* [S12] Cheater complaint thread (March 2021; "you will not be notified"):
  https://steamcommunity.com/app/444640/discussions/0/3112522919517361814
* [S13] "How do I get out of hacker pool [RESOLVED]" (2017 to 2023):
  https://steamcommunity.com/app/444640/discussions/0/1458455461480566779
* [S14] Appeal thread (March 2020): https://steamcommunity.com/app/444640/discussions/0/1752401986765178841
* [S15] "Flagged Account" (Nov 2017): https://steamcommunity.com/app/444640/discussions/0/1489992080521095275/
* "Wrongly Placed In Hacker Pool?" (June 2016): https://steamcommunity.com/app/444640/discussions/0/357287935554096389/

Where nothing public exists: input telemetry sent to Ninja Kiwi; flags for bot-like timing or play volume in
Battles 1; a ban wave tied to medallion hacks; the server's role in match validation; what happened to accounts
that used injected read-only code. None of these has a public source either way.
