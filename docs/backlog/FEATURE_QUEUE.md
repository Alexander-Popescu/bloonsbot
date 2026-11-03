# Feature queue (requested by the user 2026-10-17)

Read this at the start of a development session and pick items from it. Keep entries until they are done; mark
done items with the commit that finished them. Local file only (no cloud docs).

The order of work (phases A-E, hygiene) is in [`docs/ROADMAP.md`](../ROADMAP.md); this queue holds feature requests.
Since 2026-10-18 the bot's play comes from the always-on kill and vulnerability checks and a searched line, not from
a script (ROADMAP "Goal"; `docs/decision/DESIGN.md` "Design of record"); the entries below are updated to point at
those modules.

## 1. Live bot cursor and clicks on screen

Show, live, what the bot is doing with the mouse, so a human watching can follow it.

- Draw the bot's cursor position every frame (a distinct cursor sprite or crosshair).
- Mark every click or press: a short-lived ring or flash at the click point, with the action it belongs to
  (place / upgrade / sell / target / send / power / collect / aim).
- Show hover/drag paths too: drag-to-place, Dartling aim following the cursor, hover banana collection.
- Two places this is needed:
  - **Simulator UI** (`bloonsim/ui/`): when a bot plays (ScriptedPlayer / SearchPlayer, later the ROADMAP B11
    decision player), render its cursor and
    clicks. The actions come from `bloonsim/match/actions.py`; give the bot a cursor model (where its mouse is,
    moving between targets at a realistic speed) so the overlay matches what live play would look like.
  - **Live play on the real game** (`bloonsim/screen/`): a transparent overlay window (or the dry-run log viewer)
    that shows the planned and executed cursor positions and click times from the actuator, next to what the
    screen reader saw. Must never send input itself; display only.
- Optional: a click timeline strip (last ~10 s) with action labels.
- **Status 2026-10-23 (branch `ui-overlay`): simulator part done** (commits eb5a71f watch-the-bot driver, 8e56e01
  cursor and clicks, 13654a5 replay viewer). `python -m bloonsim.ui --bot search [--bot-side 0|1] --opponent
  scripted|br [--workers 4]` runs the decision player on a sim thread (`bloonsim/ui/botgame.py`) and
  `bloonsim/ui/overlay.py` `CursorOverlay` draws one cursor per programme player (`CursorModel`: 1500 canvas px per
  sim second, leaves early to click at the action's tick when it is known ahead, e.g. a `--replay`), its trail and
  a fading ring with the label (place / upgrade / sell / target / send / power / collect / aim, plus ability / bank)
  at every action of `Match.action_log`; `c` toggles. Display only. Still open: the **live-play overlay**
  (`bloonsim/screen/`, planned vs executed cursor from the actuator), drag paths beyond the trail, the click
  timeline strip.
- **Review 2026-11-01 (`docs/REVIEW_FRESH_2026-11-01.md` §7.9): deferred until ROADMAP E10** (first online matches). Display only; no bearing
  on the goal before the bot plays.
- **Live-play overlay: design and status 2026-11-02 (branch `live-overlay`; owner ask "realtime info, bot mouse pos,
  decision making, rush status, etc all as an overlay that is undetectable to the game").** `bloonsim/live/overlay.py`
  (sources, model, layout, PIL renderer, CLI) + `bloonsim/live/overlay_mac.py` (the window); tests
  `tests/live/test_overlay.py`.
  - **Read only, a separate process.** It never sends input (no `CGEventPost`, nothing into `/btdb_input`), never
    touches the game's memory, writes no segment and no log. It reads what the bot's infrastructure publishes:
    (1) `/btdb_input` mapped `PROT_READ` (`InputTap`, the `btv.inproc` layout): every MOVE / CLICK / DOWN / UP / DRAG /
    KEY command once the drain finished it, with its result: the bot's cursor and clicks, in window points (the
    capture frame, the ring's own coordinates); (2) `/btdb_screen` (`memscreen.ScreenReader`, read only): the screen
    and whether the game draws; (3) `/btdb_live` through `feed.open_live(channel="ring")` + `MemoryFeed` on a thread
    (`--state ring`, the default; the read-only path of `feed watch`): our cash / income / lives, the round, the
    opponent's cash and income **as read from memory** (the last net-synced values, `Importer.net_synced`) with the
    age of that net tick (exact on v6, an upper bound on older traces), the waves on our track and the opponent's
    queue against us; `--state logs` takes them from the decision log's `state` block instead (as the bot read them
    at its last decision record; no import in the overlay process); (4) the runner's logs, tailed as they grow
    (`--session DIR`: the newest `*latency*.jsonl`, `*decision*.jsonl`, `*actuation*.jsonl`, `*summary*.json`; or
    `--latency-log` / `--decision-log` / `--actuation-log` / `--summary`); (5) `find_game_window` every second (the
    input ring names the game's pid) and the stop file (`<trace dir>/STOP`).
  - **Drawn**, over the game window and aligned to it: the cursor (crosshair + 0.6 s trail) and every click / key as
    a ring fading over 1.6 s, labelled with its action (place / upgrade / sell / target / send / power / aim: the
    actuation row whose `[t_first_input, t_last_input]` holds the command's issue time; both clocks are
    `CLOCK_UPTIME_RAW`), red when the drain refused it or the action failed. A strip over the opponent's half
    (0.53-0.925 x 0.085-0.835 of the window: the right field of `screen_calibration/lobby/in_match.png`): a DRY RUN /
    ARMED badge; **state** (screen, round, tick, ours, the opponent's with the net-tick age, then smaller the bot's
    own projection for now from the decision record's `cash_est`; input ring health); **decision** (the newest
    latency row: act time with its p95 against `budgets.json` `loop_act`, frame age, the latest finished think's
    late ticks against `think_late` / `event_think_late`; then the analysis-table rows of `bloonsim/ui/table.py`:
    decision and why, kill head, threat head, line step, fix need, powers; dimmed after 15 s); **rush** (waves on our
    track and the queue; the newest rush event: cost, rbe, waves, threshold, the reaction and its tick, the armed
    set; the newest vulnerability think's failing plans with their leak / death tick and a countdown, the threat
    classes when the behaviour has them; the fix need with its deadline countdown, state and whether our cash covers
    it, then how it ended; the danger window; our own planned sends: kill order, pending kill, save-for-kill hold,
    counter-rush); a **timeline** of the last 15 s (actions with result and latency, opponent sends, rush events,
    option starts / ends, holds, screen changes, refused inputs), aged by game ticks. **Banners**: actuator disarmed
    (an actuation row `disarmed: ...`), stop file present, game window lost, input dormant / refused, disconnected;
    amber: run over (the summary appeared), no decision for 10 s. `--beside`: the strip right of the window (left
    when the screen has no room) with a mini view of the window carrying the cursor and rings.
  - **The window and why the game cannot see it.** A borderless AppKit `NSWindow` through ctypes / `objc_msgSend`
    (the venv has no Tk; no PyObjC): not opaque, clear background, no shadow, `setIgnoresMouseEvents: YES`
    (click-through: every human click reaches the game as if the overlay were not there), floating level, the
    frame drawn as a `CGImage` on the content view's layer. Collection behaviour **managed + full-screen auxiliary**
    (260): it stays on the one Space it is created on (start it on the game's Space) and may sit over a full-screen
    game. (The first build used canJoinAllSpaces at the status level and showed on every Space while the owner
    worked: fixed 2026-11-02, a test pins bit 0 clear and bit 2 set.) The app is an accessory (no Dock icon) that
    never activates: the game keeps the focus (`ever_active: false` in the dry run). The game cannot see it: the
    WindowServer composites it above the game; the game's GL view never contains its pixels (nor does the bot's
    capture, `CGWindowListCreateImage` of the game's window id); it gets no event from it; nothing touches the game
    process. The game binary imports no window-list API (`nm -u game_data/bin/BTDB-Steam`: no `CGWindowList*`); a
    window list would show a window "bloonsBot overlay" owned by Python. The frame is re-asserted every draw (in the
    dry run the window was found 16-18 pt right of where it was put, moved by something on this Mac).
  - **Not available yet:** the opponent's cash age in `--state logs` (not in the decision log; only the ring path
    has it); click coordinates in a dry run (no input reaches the ring: the actions appear in the timeline only);
    drag paths beyond the trail (a drag is DOWN / DRAG_MOVE / UP, drawn as the trail); the planned-but-not-yet-
    clicked cursor target (the planner's points are not logged); the decision log is block-buffered
    (`declog.JsonlWriter` does not flush per record): decision / rush panels can lag by a buffer (latency and
    actuation logs flush per row); with `--state ring` started mid-match the importer first catches up through the
    trace file (seconds to tens of seconds); the break tick and threat classes need the vulnerability think's fork
    records, which none of the three dry-run replays produced (their threat thinks were all cancelled; the panel
    lines are pinned by unit tests with fake records); no ring-gap / ring>file status beyond the channel name.
  - **Run it** next to the practice match (after the runner starts writing its logs, on the game's Space):
    `python3 -I tools/venv_run.py . -m bloonsim.live.overlay --session <dir the run's --latency-log / --decision-log /
    --actuation-log / --summary point into>` (Ctrl-C ends it; `--beside` beside the window; `--state logs` for no
    import in the overlay; `--fps 15`, about 37 ms per full 2x frame). Headless:
    `... -m bloonsim.live.overlay --session DIR --state logs --render out.png [--background shot.png]`.
    Dry run without the game: a `live.run replay TRACE --calib synthetic` writing its logs into DIR, and the overlay
    with `--window-rect x,y,w,h`.
  - **Dry test 2026-11-02:** `replay` of `battles_tv/..._mine_Arena_m1` (speed 3, ticks 17000-23000) with the
    overlay live on its logs for 45 s: 712 decisions, 34 actions, every panel filled, 88 frames at p50 37 / p95 44 ms,
    click-through on, never active; `--render` frames over `in_match.png` of three replays; `--state ring` on a ring
    replayed from the same trace (`ring replay --name btdb_live_ovtest2`): round, tick, both players' values and the
    net-tick age shown; the real `/btdb_input` and `/btdb_screen` left by the last game session read read-only (the
    stale drain hides the cursor). Not yet run next to the real game.

## 2. Remove hiding of one side's bloons / towers

Hiding bloons or towers on one side of the screen is not a feature of the game: both fields are fully visible
to both players. Check what is still hidden and remove it.

- Where to look: `bloonsim/match/observation.py` (`VisibilityConfig`, `Visibility.HIDDEN`; opponent `towers` can be
  `None` "when hidden", opponent tower targeting, bloon health), `bloonsim/ui/hud.py:735` (draws "hidden"),
  `bloonsim/ui/app.py:43` (`debug_overlay` "reveals hidden info").
- Make opponent towers, upgrades and bloons visible by default in both the observation and the UI.
- Only keep hidden what the real client actually hides from a player (check in the game / binary, don't assume).
  Likely candidates that ARE hidden in the real game: the opponent's exact cash and income, the opponent's
  pending (not yet spawned) sends, and bloon health numbers. Verify each one before keeping it hidden.
- Update the decision layer / analysis if it relied on hidden opponent towers (`bloonsim/decision/belief.py`,
  `opponent.py`).
- Status 2026-10-18: opponent lives and power activations come from the Observation (ROADMAP B4a, done); what the
  real client shows is checked in the live calibration (ROADMAP E1, the user runs it); the belief rewrite (B4b,
  branch `dec-belief`) models the hidden opponent cash as an interval.
- **Review 2026-11-01 (§7.9): closed.** Memory visibility is settled (the opponent's exact cash is the one hidden
  field; `VisibilityConfig.memory()`); what the real client shows is read in E1 when it runs.

## 3. Real-time board analysis table in a corner

A small, always-on status table in a screen corner showing the bot's live analysis, refreshed as it thinks.

- Example rows:
  - **Rushes that would kill the opponent now** (the kill finder, `decision/killfinder.py`, ROADMAP B8; today
    `analysis.find_weakness` / the kill check): cheapest robust lethal plan (composition, spacing, Bloon Boost,
    powers), its cost, and whether we can afford it now or in N seconds.
  - **Rushes that would break us** (the vulnerability finder, `decision/vulnfinder.py`, B9; today
    `analysis.coverage`): worst affordable enemy rush, held / not held, the reaction that holds it or the planned fix.
  - Opponent cash interval / income (the belief, `decision/belief.py`, B4b) and the reserve R(t) to the next
    checkpoint (`decision/checkpoints.py`, B2).
  - Our line: income, next eco send, time to the next planned buy (the planner, `decision/planner.py`, B10).
  - Power status: Tower Boost / Bloon Boost / Red Hot Spikes readiness and the plan for them.
  - Current decision and why (e.g. "saving for 12x regrow ceramics in 6 s"): `SearchPlayer.spend_trace` (one
    record per decision with a purchase or a hold: cash, bought, held + reason, the fix need, the threat status).
  - **Kill curve K(C)** (`SearchPlayer.kill_curve`): per payout level 1..N the cash, the cheapest plan not
    affordable before, its verdict; the save-for-kill hold (plan, cost, payouts, ready tick).
  - **Fix need** (`SearchPlayer._need`): the fix, its cost, the failing plans and the tick it is needed by; whether
    its money is held or it is being bought.
- Show it in the simulator UI and in the live-play overlay. Keep it small and readable; colour rows by urgency.
- Data should come from what the bot actually computed (no extra simulation just for the table), with timestamps
  so stale analysis is visible.
- **Status 2026-10-21 (branch `act-eval`, DESIGN "Harness, registry and analysis table"):** the data side is done.
  `tools/analysis_table.py LOG [--format md|text|json]` renders every row above from a decision log
  (`bloonsim/decision/declog.py`: harness `--log-dir` or live `run_trace --decision-log`), one row per decision:
  kill head, threat head, cash estimate, line step, powers, decision and why, kill curve, fix need, each head
  stamped with the tick of the think it came from and its age. No extra simulation. Open: the on-screen corner
  table (simulator UI, live overlay) that refreshes it.
- **Status 2026-10-23 (branch `ui-overlay`, commit 65f8d99): simulator corner table done.** `bloonsim/ui/table.py`
  `TableOverlay` (over the opponent's field, `t` toggles) refreshes from the bot's own decision log as it thinks
  (`UiLogSink` as the player's `log_sink`; fork records counted, not kept) with the cells of
  `tools/analysis_table.py` (pinned equal on every fixture log by `tests/ui/test_ui_table.py`): kill head (with
  "affordable / saving, ready in N s"), threat head, opponent cash interval and income, reserve to the next
  checkpoint ("off" in presets without `checkpoint_reserve`), line step and next eco send, powers, decision and
  why, kill curve, fix need; each row stamped with its source tick and its age on the sim clock, coloured by urgency,
  dimmed after 15 s. `--bot --record` also writes `<name>.decisions.jsonl`, and `--replay` shows it against the
  replay's clock (`TimelineSource`, or `--decisions LOG` for any harness log). Still open: the **live-play overlay**
  table.
- **Review 2026-11-01 (§7.9): deferred until ROADMAP E10.** The data side is done; the live overlay waits for live
  play.

## 4. Tune bounds.json from real matches (user recordings)

User decision 2026-10-19: the opponent cash bound is a reasonable estimate with named slack, "tuned through real
matches against players" (`docs/decision/DESIGN.md` §9 "Opponent cash model"). Every tunable is in
`bloonsim/decision/bounds.json`: the `lenient` preset (`rush_income_mult`, `bank_frac`, `slack_frac`, `income_pos`,
`sends_seen_lower`, `powers`, `reserve_cap_frac`, `reserve_cap_rounds`) and the per-round `leak_tolerance` table.

- Record Assault / Boosts Only matches against strong players (`docs/ground_truth/RUNBOOK.md` §10), build the
  dataset (`python tools/build_dataset.py`), then `python -m bloonsim.decision.bounds fit` (prints the fit) and
  `... fit --write` (writes `rush_income_mult` = p75 and `bank_frac` = median / 7 of the rushes' cost over the
  sender's income into `bounds.json`; `fit.source` records the dataset).
- With more matches: check `slack_frac` against how often a recorded rush cost more than the model's estimate at the
  rush's round start (DESIGN §9 "Fitting"), and the leak table against the lives humans lose to rushes they survive.
- After a refit: re-run the planner search (DESIGN §8.3) and the B5 evaluation; the stored lines are only as good as
  these numbers.
- **Review 2026-11-01 (§7.9): done.** The leave-one-out fit on the pro dataset gave multiplier 4.2 with fold spread
  0.03 (the hand value 4.0 kept, `PRO_DATA_TO_DEFAULTS` §4); the leak table's successor is the pro profile's lives
  by round (§3b), not a refit of this file.

## 5. Tower placements must be tuned correctly (user request 2026-10-19)

User: placements "are extremely important in high level play due to tower specific behaviors such as piercing
bloons into the direction of the track in parallel, etc." Today's spots are a geometric heuristic only: the opening
book (`bloonsim/maps_ai/book.json`, built by `maps_ai/book.py` from `maps_ai/spots.py` path-coverage scores and the
greedy `maps_ai/layout.py`), the k-th placement of a tower type takes the k-th book spot
(`players/scripted.py` `_choose_spot`, `decision/lines.py` `book_slot`); the planner only swaps book slots. No
line of sight, no projectile geometry, no human/pro reference. This is not good enough for high-level play.

- **Score spots by simulated damage, per tower type and upgrade path**, not by path coverage: fork the engine with
  the tower at each candidate spot against the sends that matter for it (early eco streams, the rush classes the
  vulnerability finder uses, MOAB-class later) and rank by pops / leaks / time-to-kill. Tower-specific behaviour
  must come out of the real projectile simulation: dart and tack pierce along straight track segments (a pierce
  projectile fired parallel to the track hits many bloons in a line, so the spot and the targeting mode matter),
  glue/ice slow zones placed before the main damage, Mortar and Dartling aim points, Spike Factory and Monkey
  Buccaneer footprints on the track direction, range-circle overlap with the path near the exit for MOAB-class.
- **Targeting mode is part of the placement**: evaluate first / last / strong / close per spot with the plan's
  towers, and the hand aim for Dartling (`match/actions.py` aim).
- **Per upgrade path**: a spot that is right for 0-0 may be wrong for 2-3 (range changes, Juggernaut / Ring of Fire
  / Spike Storm geometry). Store the chosen spot per step of the line, not per tower type.
- **Pro reference**: once the user's recordings exist (item 4; `docs/ground_truth/RUNBOOK.md` §10), extract the
  human placements per map / side / tower type (ROADMAP D5 opening book, DESIGN §7 `openings[map]`), compare them to
  the searched spots, and treat a disagreement as a bug in the scorer until explained.
- **Search inside the match**: the plan search (`decision/planner.py`) should mutate positions (nearby legal spots,
  not only book slots) and the vulnerability / kill forks should use the real spot, so a placement is judged by
  the same verdicts as everything else.
- Acceptance: on each competitive map, the searched spots beat the book spots in the paired B5 evaluation and
  match or beat the pro placements on the recorded games.
- Status 2026-10-19 (branch `place-sim`): v1 of the simulated scorer (first bullet) is done:
  `bloonsim/maps_ai/simscore.py`, the comparison with the book in `docs/strategy/PLACEMENT_SIMSCORE_2026-10-19.md`,
  and an opt-in `book_sim.json` (`python -m bloonsim.maps_ai.book build --simscore`). v2: the line's earlier
  towers on the board, natural-wave probe, 8 px grid, targeting search per spot (mode in `book_sim.json`),
  camo / lead probes. Not done yet: a player applying the stored targeting mode, planner position mutations,
  the pro reference.
- Status 2026-10-21 (branch `act-behaviour`, DESIGN "Behaviour"): `book_sim.json`'s placements **and targeting
  modes now reach play** through the `spot_rank` hook: a behaviour with `spot_rank.book = "simscore"` places the
  first line steps on the simulated picks and with `spot_rank.targeting = true` sets each pick's targeting mode once
  the tower stands (`maps_ai.book.assign_targeting`, `ScriptedPlayer._book_targeting_pending`; tested on
  `behaviours/test_alt.json`). The default behaviour keeps the book, so nothing changes until a behaviour is chosen
  for play (the wave's one evaluation, AGENT_RULES §1). Still open: planner position mutations, the pro reference.
- **Review 2026-11-01 (§7.9): done with the pro spot book** (`book_pro.json`, 589 spots from 285 pro-room
  matches; held-out median 33.7 px vs 38.4 px for the hand book, `results/pro_holdout_2026-10-31.md`). Planner
  position mutations are retired with ROADMAP B10.

## 6. Opponent cash belief started mid-match (found 2026-10-21, branch `live-predict`)

When the opponent belief starts after tick 0 with the opponent's cash hidden, it reads 0 and every threat fork runs
with `attacker_cash` 0, so the vulnerability finder under-estimates every threat. Cause, traced tick by tick:
`decision/belief.py` `OpponentBelief.__init__` starts the ledger at `rules.initial_cash` at tick 0;
`OpponentBelief._board` then subtracts the price of the board it first sees (the ledger goes negative);
`OpponentBelief.cash()` returns `hi = max(ledger_hi, 0) = 0`; `decision/bounds.py` `OpponentCashModel.estimate`
clips to `[max(0, lo), hi]` = 0. From round 1 the belief is right (631 / 631 rows contained, round 8: interval
[4090, 4975], true 4900), and the live memory feed bypasses the ledger (`NET_SYNCED` opponent cash). Hit by: a
screen-fallback attach mid-match, and harness or planted scenarios that start mid-match with `opponent_cash` hidden.
Fix to design: a belief that starts late must know it did (an "unknown history" start whose interval is the
round-r reachable range, e.g. `analysis/eco.max_cash_at`, never 0), with a planted mid-match test.

**Status (2026-10-21, branch `train-belief-start`, G4_PLAN §3.1): fixed.** A belief first updated at or after the
first payout tick starts late (`OpponentBelief.late_start`, `late_start_bounds`: cash `[0, reachable max]`, income
`[min, always-invest max]`, the visible farms and banks credited for the rounds before); earlier starts are
byte-equal. Pinned by `tests/decision/test_belief_late.py` (four opponent lines attached at rounds 6 / 10 / 14 / 18 /
22: true cash inside, `hi > 0`, lenient estimate > 0); the B3 fixtures re-recorded (DESIGN "Belief and checkpoints",
"Late start"). Still open: a `match.scenario` position starts at tick 0 whatever its round (`build_state` sets no
tick), so a belief bound to one is not detected as late (the spend fixtures avoid it with `p.model = None`).

## 7. Lobby and session automation (added 2026-11-01, review §6.3, §7.9)

What ROADMAP E10 needs and nothing in `bloonsim/live/` performs, **reduced 2026-11-01 to the in-match part** (the
owner: "I will worry about rank / queuing etc."): the loadout pick from the loadout table (`PRO_DATA_TO_DEFAULTS`
§1A, D5), the map skip, the power choice (normal rules), detecting the match result, reconnect and disconnect
handling inside a match, and what the bot does on an unknown screen. Queuing, matches per session, loss-streak
stops and the medallion budget are the owner's. Display nothing, send nothing without the owner's go. Depends on:
E4, E5.

- **Status 2026-11-01 (branch `live-lobby`): machine and flag reader built, dry run only; blocked on the owner's
  screenshots.** `bloonsim/live/lobby.py`: `LobbyMachine` over the Battles TV navigator's gate (`LobbyNavigator`,
  its own `STATES` / `TRANSITIONS`): the loadout row (`decision/loadouts.choice` for the offered map), one map skip
  when the map is not one of the row's maps (`loadout_maps`), the tower slots, the row's powers (no row names any
  today: none), `ready`, the `on_match_start(MatchStart)` handoff to the live runner, then no input but the
  connection-lost dialog's `ok`; result `win` / `loss` / `disconnect` / `stopped`; an unknown or out-of-place screen
  stops with a screenshot in the session dir and a log row, never a click or key. Click maps
  `screen_calibration/lobby/<state>.json` (git-ignored; `--init-maps` writes the PLACEHOLDERs, `--status` lists what
  is missing); an armed machine is refused while any map is a placeholder or unapproved. `python -m
  bloonsim.live.lobby --dry-run --screens tests/live/fixtures/lobby_happy --table tests/live/fixtures/lobby_table.json`
  prints every would-be click. `bloonsim/live/flagsign.py`: `check(texts, wait_s)` -> `FlagReport` for "No data
  found" on the leaderboard, a space in the version string, a matchmaking wait above a threshold; `--from-json`.
  Tests `tests/live/test_lobby.py`, `test_flagsign.py`. Open: the detector for the lobby states (templates or memory
  class names, from the same screenshots), the guesses listed in the `lobby.py` docstring (tower list opened from a
  slot, a `ready` button, one `ok` on the connection-lost dialog), wiring the hook into the live runner.
- **Status 2026-11-02:** `tools/take_lobby_shots.py` took the six offline shots by itself (settings, weekly board,
  the practice match's HUD, a selected Mortar, its aim screen, the end screen); the arena lobby shots wait for the
  owner's go on `--arena` (real matchmaking), the disconnect ones for the E5 private match (`--guided`).
- **Screenshots** (one window size for all; `screen_calibration/lobby/`; the same list and the run notes are
  `docs/io/LIVE_CALIBRATION.md` §9). `python3 -I tools/venv_run.py . tools/take_lobby_shots.py` (branch
  `shots-nav`) now walks the game **by itself** and quits it when done: it launches the game with the recorder
  (`trace,screen,input`, no online variable), reads the screen from the dylib's screen segment, clicks through the
  in-process ring only, and takes `settings_version.png`, `weekly_leaderboard.png` and, in an offline Training match
  (Battle School: Quick Play -> BATTLE SCHOOL -> the practice button; the Training traces carry
  `Modes/Training.mode` with a scripted local opponent; runs 3-12 2026-11-01/02: no practice entry on Quick Play's
  other modes, any BATTLE ARENAS page or the private friends lobby, which is the E5 route; see LIVE_CALIBRATION §9)
  `in_match.png`, `in_match_mortar_target.png` (when the loadout holds a Mortar), `in_match_mortar_aim_screen.png`
  (only with `--mortar-target X,Y`) and `end_training.png`. `--arena` (off by default; real matchmaking, the match
  runs with no input and is lost) adds `lobby_loadout.png`, `lobby_wait.png`, `end_loss.png`, and the two select
  screens once the lobby maps hold `slot[0]` / `power_slot[0]`; it needs `--arena-room X,Y` from an earlier run's
  `nav_arena.png` (without it the room carousel's pages are saved, paging stops when they wrap). `end_win.png` and the three disconnect screens stay `--guided` (Enter captures). Any
  unknown screen or timeout saves `unknown_<state>_<time>.png`, logs it in `nav.jsonl` and quits the game.

  | file | screen | what must be visible |
  |---|---|---|
  | `lobby_loadout.png` | arena lobby, opponent just found, nothing clicked | the offered map and its name, the map-skip button, the three tower slots, the power slots, the ready button, the countdown |
  | `lobby_tower_select.png` (+ `_2`, ... per page) | what a click on a tower slot opens | every selectable tower icon |
  | `lobby_power_select.png` | what a click on a power slot opens | Tower Boost, Bloon Boost, Red Hot Spikes |
  | `lobby_wait.png` | lobby after ready | the waiting / countdown state with ready pressed |
  | `in_match.png` | our own arena match | the HUD (cash, lives, round), no panel open |
  | `opponent_disconnected.png` | in a match (E5: drop the second account's network) | the "Your opponent has disconnected, waiting for their response" dialog |
  | `reconnecting.png` | in a match (E5: our network off a few seconds) | what the client shows while reconnecting |
  | `disconnect.png` | in a match (E5: our network off until it ends) | the connection-lost dialog and its OK button |
  | `end_win.png` | end of a won match | the victory screen, before any click |
  | `end_loss.png` | end of a lost match | the defeat screen, before any click |
  | `weekly_leaderboard.png` | Weekly Competition leaderboard (flag check) | the board as this account sees it (rows, or "No data found") |
  | `settings_version.png` | settings screen (flag check) | the version string |
  | `in_match_mortar_target.png` | a match with a Mortar placed and selected, its panel open | the target button that opens the aim screen (the aim actuator's `aim` placeholder) |
  | `in_match_mortar_aim_screen.png` | the Mortar's aim screen, before any click | the reticle over the map |
  | `end_training.png` | right after leaving a Training match through the pause menu's home | whatever the client shows then |

## 8. Ladder model (added 2026-11-01, review §6.1, §7.12; **the owner's, not a plan item, since 2026-11-01**)

`docs/strategy/LADDER_2026-11.md`: the arena tiers, medallion entry cost and reward per arena, rank points, how
matchmaking pairs players, the opponent distribution at ZOMG+ (Battles TV names and rooms), match length and
matches per hour, what a loss streak costs, and the numeric target behind "rank 1" (win rate x matches per day x
medallion delta; owner question 5). Half a day of reading the client's data files and the Battles TV listings. The
stub exists; the numbers do not.
