# Live memory feed (`bloonsim/live/`)

**Decision (user, 2026-10-19):** "The bot can read the live values from the game memory to infer the simulation on
what to do." The bot plays online against real players; strength and live play are one goal. The decision layer
reads only the `Observation` (rule B4a), so the memory reader **builds** the Observation; nothing in
`bloonsim/decision/` reads memory. Screen reading (`bloonsim/screen/`) becomes a cross-check of this feed, never a
second decision path; the screen actuator (clicks, verification) stays.

Everything here was built and validated **offline** against recorded traces. No agent launched, attached to or sent
input to the client. Section 7 is what the user runs.

## 1. Pipeline

```
client memory --(read-only recorder dylib, tools/trace/recorder.cpp)--> .btrace chunks (file channel)
   --> GrowingTraceReader (complete chunks, frames grouped per tick)          bloonsim/live/feed.py
   --> LiveSnapshot (both slots' frames of one tick)                           bloonsim/live/memstate.py
   --> Importer.update: the engine MatchState, updated in place                bloonsim/live/importer.py
         + synthesised events (SEND_STARTED, ...), tick renumbering, upgrade order, send identity
   --> match.observation.build_observation(ms, gd, player, VisibilityConfig.memory(), since_tick)   (memobs.py)
   --> StampedObservation (FreshnessLog, slot_kwargs) --> the player / LiveLoop
   --> Importer.fork(): the same state, cloned, with the round's natural waves rebuilt: the finders' fork base
```

There is **one importer and no second Observation builder**: the Observation is the engine's own
`build_observation` on the imported state, the dataclass unchanged. `state_from_frame(snapshot, ctx)` imports a
single snapshot (no history); `Importer` imports a stream (the history a frame does not hold, below).

## 2. What memory gives: sources, cadences, latencies

Per fixed tick (1/60 s) and per slot the recorder snapshots that slot's `CGame` right after `CGame::Process(slot)` and
the controller's `FixedProcess`: a frame is "end of tick n of slot s" = the engine state after `Match.step` with
`state.tick == n - offset + 1`. Two kinds of slot (ES §1.3): the **local** slot (simulation type 0: our authoritative
field and `CGameProfile`, exact and current) and the **mirror** slot (type 1: the client's copy of the opponent's
field, driven by the opponent's network commands one latency late; cash and income overwritten by the 2 s
`CGameNetTickMessage`, the mirror's own income timer in between; lives from event 9). A Battles TV spectator has two
mirrors (all recorded traces but the Training / Sandbox ones).

The full table (also `memstate.FIELD_TABLE`, printed by `memstate.table_markdown()`):

Latency legend: **R** = the reader's delay only (file channel: 0.5-1.5 s, section 9); **M** = the opponent's
network latency + R; **N** = the age of the last net tick (0-2 s) + network latency + R.

| engine target | record field | source | cadence | latency | notes |
|---|---|---|---|---|---|
| config (map, sides, mode, ruleset, both loadouts) | setup.* | memory | once | - | the opponent's loadout is in its CGame packet |
| slot roles, coordinates | match.local_slot / spectating / simtype, rect{0,1} | memory | once | - | screen -> side-local through the CMap rect (exact for the 1:1 rects) |
| ms.tick (engine numbering) | frame.tick | derived | tick | R | `frame tick - offset + 1` (section 4) |
| players[s].game_time | frame.clock (CGameProfile+0x28) | memory | tick | R | |
| own cash, income, income mult, lives | player.cash, income, income_mult, lives | memory | tick | R | decrypted by the recorder |
| opponent cash, income (`synced_opponent_*`) | player.cash, income (mirror) | network | 2.0 s | N | last net tick + the mirror's own payouts |
| opponent lives (`synced_opponent_lives`) | player.lives (mirror) | network | event 9 | M | sent on every change |
| own income timer | player.income_timer (CPlayerGameController+0x10, f32) | memory | tick | R | exact |
| opponent income timer | player.net_income_timer (CNetworkGameController+0x268, f64) | mirror | tick | M | rounded to f32 |
| global power lock | player.global_cd | memory | tick | R | 0 on a mirror |
| power trackers (elapsed, uses) | power.* | memory | tick | R / M | mirror: events 32/33/49/51 |
| game over / result | frame.over1/2, lives | derived | tick | R | approximation |
| round, active, spawn window | round.round, active, window | memory | tick | R | |
| round completed_at | round.spawning + tracked natural bloons | gap | tick | R | CGame+0xe17 not recorded |
| round-start timers | timer.* (slot 0 frame) | memory | tick | R | reason recorded as "recorded" |
| round RNG | round.rf_rng | memory | tick | R | round seed of freeplay rounds: gap |
| natural wave runtimes | - | gap | - | - | rebuilt for the fork from the round file |
| sent queue (both fields) | wave (queue 0): bloon_type, count, interval, timer, camo, regen, id | memory | tick | R | own field: the opponent's sends from their arrival; mirror: ours from purchase |
| send bloonset | bloon_type + first-seen count + interval | derived | per wave | - | `trace.inputs._find_send` |
| SEND_STARTED and other events | frame deltas | derived | tick | R | section 4 |
| wave modifiers (Bloon Boost) | wave.n_mods | gap | tick | - | count only |
| bloons (id, type, position, distance, health, max health) | bloon.* | memory | tick | R / M | mirror bloons follow the sends (latency) |
| camo / regrow / popped | bloon.status_mask, flags[4] | memory | tick | R | |
| bloon route | bloon.path_index + position | derived | tick | R | recorder index = order of first sight; resolved by geometry |
| other statuses, sent / natural, regrow state | status.* (type only) | gap | - | - | not imported |
| towers (type, position, order) | tower.type, x, y | memory | tick | R / M | mirror: event 15 |
| tower upgrade sequence | tower.ul0, ul1 | derived | tick | R | order from the history |
| tower total spent, targeting, RNG | tower.spent, target_mode, rng | memory | tick | R | spent is an integer in the game |
| tower aim point, facing | tower.manual_x/y, angle (v3) | memory | tick | R | |
| weapons (phase, timer, target, ammo, shots, removed slots) | weapon.* | memory | tick | R | |
| CreateTower sub-towers | tower record + `trace.inputs._created_by_tower` | derived | tick | R | kind `subtower`, parent = nearest matching tower |
| aircraft | aircraft.* (v4 only) | memory | tick | R | position, facing |
| tower modifiers, bank, store | - | gap | - | - | re-derived by the engine next tick (auras kept) |
| projectiles, other tasks | task.* (partial) | gap | - | - | not imported |
| collectables | task x, y | gap | - | - | value / expiry not recorded |
| opponent's commands in flight | - | gap | - | - | unknowable to the client |
| action_results | - | derived | per action | - | the live executor (`MemoryFeed.note_results`) |

## 3. The Observation contract (`VisibilityConfig.memory()`)

| Observation field | value from memory | equality with the engine |
|---|---|---|
| `tick`, `time` | engine numbering (`frame tick - offset + 1`), profile clock | tick exact; `time` documented (spectator replay clock) |
| `round`, `next_round_in` | round record, CGameScreen round-start timers | round exact; `next_round_in` documented (timers not compared by trace.diff) |
| `round_phase` | round active + completion (approximated, gap "round-ended flag") | documented |
| `next_income_in` | own income timer (f32, exact); a mirror's is f64 | exact for the local slot; documented for a mirror observer |
| `me.*` (cash, income, lives, powers, loadout) | own profile | exact |
| `opponent.cash`, `.income` | the mirror's values (`NET_SYNCED`: last net tick + the mirror's payouts) | documented (engine: raw net-tick value); age beside the Observation |
| `opponent.lives`, `.powers`, `.loadout_towers` | the mirror's lives (event 9), trackers, setup | exact (up to network latency) |
| `my_board.towers` | id (importer's), type, position, tiers, kind, targeting, ability timers, sell value | exact (angle documented: the game's facing vs the engine's heading) |
| `my_board.bloons` | type, camo, regrow, position, route, distance, health | exact |
| `my_board.incoming_sends` | our authoritative queue (CRoundManager+0x48) | exact |
| `opponent_board.towers` / `.bloons` | the mirror's | exact (up to network latency) |
| `opponent_board.incoming_sends` | the mirror's queue (our sends from their purchase) | documented (engine adds the sends in flight) |
| `*.collectables` | not imported (gap: value / expiry) | documented |
| aircraft (`kind == "aircraft"` towers) | v4 aircraft records (position, facing) | documented for v1-v3 traces |
| `send_menu` | engine quote on the imported state | exact |
| `events` | synthesised from frame deltas (section 4) | exact on the synthesised kinds |
| `action_results` | the live executor (`MemoryFeed.note_results`) | documented (not memory) |
| `own_field_sends` | engine `own_field_sends` on the imported queue + synthesised SEND_STARTED | exact |
| `match_over`, `winner` | over flags / lives (approximation) | documented |

The opponent's cash and income are as old as the last net tick. Their age in ticks is not an Observation field (the
dataclass is the engine's); `memobs.ages(importer, player)` returns it and `MemoryFeed` stamps it on every step
(`StampedObservation.estimate.ages`). No interpolation happens in the importer: the belief keeps the intervals.

## 4. History the importer keeps

* **Tick numbering.** `ms.tick = frame.tick - offset + 1`, the engine's numbering, so belief payouts,
  `next_income_in` and `own_field_sends` ticks line up with the headless engine. A recorded trace uses
  `trace.diff`'s round-1 alignment; live, `importer.TickAligner` estimates the offset from the local income timer
  before round 1 (it counts the ticks since the match started) and switches to the round-1 alignment once round 1
  is seen (logged in `LiveContext.notes` when they differ: equal on a match whose round 1 starts on the standard
  timer; Training delays round 1, 2 -> 552 on `btdb_20261017_163257`).
* **SEND_STARTED (behind `own_field_sends`).** A frame holds the sent queue (CRoundManager+0x48, visible from each
  wave's arrival), not the event. A wave (identified by its wave id: the game reuses a finished wave's memory) that
  becomes the queue head gets a SEND_STARTED with `starts_tick` from its timer state: `n` = timer increments since
  the fresh value (the `CBloonWave::Process` recurrence; the game starts at `-Interval`, the engine at `-step`, a
  float32 ulp apart: both are tried, within 2e-6); `n == 0` (promoted, not ticked yet): `starts_tick = T`, event
  tick `T - 1` (the step in which the previous head spawned its last bloon); `n >= 1`: `starts_tick = T - n`, event
  tick `starts_tick` for a wave that arrived into an empty queue and `starts_tick - 1` for one seen queued behind a
  head. `T` = the frame's engine tick. Under an interval spawn modifier (Bloon Boost: values not recorded) the start
  is the tick the wave was first seen as head, and the engine's own lookup lists `first_tick -1`, as headless.
* **Other events** (tick = `T - 1`, the step that produced the frame): SEND_QUEUED (a new wave id in a queue),
  TOWER_PLACED / UPGRADED / SOLD (not for CreateTower sub-towers), TARGETING_CHANGED (mode change without a tier
  change), POWER_ACTIVATED (a tracker's `uses` rising; the target side by category), ROUND_STARTED (round rising;
  per field in Sandbox), LIVES_LOST (lives falling; none on a spectator's mirrors, like the engine).
* **Upgrade order.** Tiers rise one at a time between frames, so the purchase sequence is known (path 0 first for a
  tower first seen with tiers on both paths, i.e. after a cold start).
* **Send identity.** Bloonset from the bloon type, the count when first seen and the spacing
  (`trace.inputs._find_send`).
* **Natural / sent bloons, round completion** (approximations until the recorder gaps close).
* **Natural waves for the fork.** Rebuilt from the round file and advanced by the exact recurrence
  (`engine.spawning.fast_forward_natural_waves`) for the ticks since the round start seen; equal to the engine's on
  the synthetic test.

## 5. Equality gate (`bloonsim/live/gate.py`, `tests/live/test_memobs_trace.py`)

The gate replays each recorded trace through the existing validation path (`trace.dataset.open_context` / `derive`,
`trace.diff.run_diff`'s loop: spectator mode for a Battles TV trace) and at every 6th tick compares, for both
players, `build_observation` on the imported frame with `build_observation` on the replay state, field by field
(ids aside; entities in container order). A mismatch is **builder** when the trace section it is read from
(`trace.view.canonical`: player.cash, towers, bloons, sent_queue, ...) equals the replay's at that tick (for events:
over the window since the last compared tick); **sim** when the replay itself differs from the trace there (the
sim's divergence, reported by `trace.diff`); **documented** for the fields of section 3 marked so. The gate is zero
builder mismatches.

Results (`python -m bloonsim.live.gate <trace> --every 6`, both players, every recorded trace with a usable
replay; counts are field mismatches summed over the compared observations):

| trace | mode | ticks | observations | builder | sim | documented | first sim divergence |
|---|---|---|---|---|---|---|---|
| mine 163720 | Arena (Battles TV) | 21249 | 7084 | **0** | 296156 | 36755 | trace tick 370 |
| park 170603 | Arena (Battles TV) | 23251 | 7752 | **0** | 2499 | 30958 | 368 |
| swamp 164552 | Arena (Battles TV) | 33627 | 11210 | **0** | 490233 | 462996 | 37 |
| wattle_resorts 030424 | Sandbox | 36005 | 12002 | **0** | 57236 | 42900 | 1 |
| bloon_circles 213437 | Sandbox | 4703 | 1568 | **0** | 6272 | 3489 | 1 |
| park Training 162657 | Training | 643 | 216 | **0** | 1860 | 899 | 1 |
| park Training 163257 | Training (tick offset 552) | 1818 | 606 | **0** | 1077 | 1069 | 552 |

Per field: **zero builder mismatches on every field of every trace**. The exact fields (section 3: `me.*` cash /
income / lives / powers, `round`, `opponent.lives` / powers, towers (type, position, tiers, targeting, weapons),
bloons (type, health, position, distance, route, camo, regrow), `own_field_sends`, the events TOWER_PLACED /
UPGRADED / SOLD, SEND_QUEUED / STARTED, POWER_ACTIVATED) match the replay wherever the replay matches the trace.
The **sim** column is the sim's own divergence from the recording (cash from the first divergence, bloon positions
and types after a leak or a missed pop; `trace.diff` reports the same ticks): the field the frame is read from
differs between trace and replay, so the import (which follows the trace) cannot equal the replay there. The
**documented** column, by field: `opponent.cash` / `income` (net-synced: the mirror's 2 s values, the sim's net
model differs), `next_income_in` on mirrors, `next_round_in` / `round_phase` (gap "round-ended flag"),
`action_results` (no action of ours in a recording), collectables (gap), `opponent_board.incoming_sends`,
tower / aircraft `angle` (engine heading not validated), aircraft (v3 traces carry no aircraft records), and in
Sandbox `events.lives_lost` / `round_started` / `targeting_changed` (per-field rounds and lives the engine's
Sandbox does not keep the same way); `time` / tracker-only powers on Training.

Synthetic snapshots (`test_sim_snapshots_reproduce_the_engine_observation`): a headless match (park, round 8, both
boards with a Bloonchipper 2/0 and an Apprentice 0/1, sends by both players, an upgrade and a targeting change)
exported every tick with the recorder's encoder and imported: every non-documented field equal, `own_field_sends`
and the synthesised events exactly equal, for 300 observations. `test_send_started_rules`: hand-built queue frames
(arrival into an empty queue, a wave queued behind, its promotion) give the engine's SEND_STARTED ticks.

## 6. Fork from the live state

`Importer.fork()` is a clone of the imported state (events dropped: the history never changes the future), with the
current round's natural waves rebuilt. It is a normal engine state (`Match.from_state(fork, gd).step(n)` runs;
`test_fork_steps_like_a_match`). Checked at sampled ticks of every trace (`gate.fork_check`): the fork exported with
the recorder's encoder against the trace frame itself (`trace.view.canonical`, the trace diff's tolerance), and
against the replay state (exact, side-local): a fork-vs-replay difference is explained when the fork equals the
trace there (the replay's own divergence, including sub-tolerance float32 ulps); the projection digest (sha256 of
the canonical views without projectiles and ids, explained fields masked) equals the replay's.

Results (`python -m bloonsim.live.gate <trace> --forks 600,3000,6000,9000,12000,18000,24000,30000`, ticks past a
trace's end skipped):

| trace | sampled ticks | fork vs trace (diffs beyond tolerance) | unexplained fork vs replay | projection digest == replay |
|---|---|---|---|---|
| mine (Arena, Battles TV) | 600 .. 18000 (6) | 0 both slots | 0 | every tick |
| park (Arena, Battles TV) | 600 .. 18000 (6) | 0 both slots | 0 | every tick |
| swamp (Arena, Battles TV) | 600 .. 30000 (8) | 0 both slots | 0 | every tick |
| wattle_resorts (Sandbox) | 600 .. 30000 (8) | slot 0: 0; slot 1: 14-15 (below) | 0 | every tick |
| bloon_circles (Sandbox) | 600, 3000 | slot 0: 0; slot 1: 14 (below) | 0 | every tick |
| park Training 162657 / 163257 | 600 | 0 both slots | 0 | every tick |

The masked fields (fork != replay, fork == trace: the replay's own divergence) are mostly `player.income_timer`
(float32 ulps), `player.cash` / `income` (the sim's cash divergence), `player.global_cd`, and on late samples the
bloons and weapon timers where the replay had drifted. Slot 1 of the Sandbox traces: the trace holds the opponent
field's power trackers the engine never creates there (`TrackPower_*`, `BloonPower_*` with `uses=0`) and an
`EconomyPower_EcoBoost.elapsed` the engine keeps differently; the fork has the engine's set, equal to the replay.
Status losses (bloon statuses the frame does not carry, gap "status-effect parameters") were 0-46 per sample.

**What the fork loses** (the full `state_digest` never equals the replay's; the fields that differ at the sampled
ticks): projectiles and other live tasks (`sides[*].tasks`, gap "projectile state"), bloon statuses other than Camo /
Regen (gap "status-effect parameters"; counted as status losses above: Glue, Stun, Sabotage, Slow), engine-internal
per-bloon data (`hit_ring`, `regrow_timer`, `regrow_history`, `last_damage_type`, natural / sent flags), tower
flags and modifiers re-derived on the next tick, ids and stats, the RNG streams the engine keeps for its own
choices, the network messages in flight (unknowable to the client), and the round seed of freeplay rounds.

## 7. What the user runs on the client (read-only validation session)

The recorder is read-only and goes **dormant in any live online match** (RUNBOOK §0); the steps below never touch an
online match. Running the feed in matchmaking needs the recorder gap "live online recording" closed by the user's
decision (ban-risk caveats, RUNBOOK §0).

1. Build the recorder once: `python3 -I tools/venv_run.py . tools/trace/build.py --regen` (expect `310/310 static
   checks passed`).
2. Launch the game with the recorder: `python3 -I tools/venv_run.py . tools/trace/launch_traced.py --wait`.
3. In a second terminal, start the live feed (it only reads the file the recorder writes):
   `python3 -I tools/venv_run.py . -m bloonsim.live.feed watch --dir game_data/traces --log game_data/traces/live_feed.jsonl`
4. Play a **Training** (offline) match to round 5 or later: place, upgrade and sell towers, change a targeting mode,
   send bloons, use a power. The watcher prints one line per second: tick, round, phase, our cash / income / lives,
   the opponent's cash (with its age) and lives, tower and bloon counts, waves seen on our track, observation age
   in ticks and latency in ms.
5. Check that the printed values match the HUD (cash, lives, round) and that the age stays within the file
   channel's 0.5-1.5 s; quit the watcher with Ctrl-C after the match, leave the match, quit the game.
6. Optional: a Battles TV match the same way (both fields are mirrors; `watch` follows slot 0).
7. Send the agent `game_data/traces/live_feed.jsonl` and the new trace's name: the gate (`python -m
   bloonsim.live.gate <trace>`) then validates the importer on that trace offline, the latency log gives the real
   delivery delay.

## 8. Recorder gaps and the hooks that would close them

Not changed by this work (spec for the user or a later agent; `memstate.RECORDER_GAPS`):

| gap | needed for | hook (spec) | workaround today |
|---|---|---|---|
| live online recording | everything (the bot plays matchmaking) | `recorder.cpp` `classify()`: a live online match (not spectating, CGameScreen+0x6c4 set, `_g_bSkipGameConnection` clear) makes the recorder DORMANT unless `BTDB_TRACE_ALLOW_ONLINE=private`. A live bot needs a mode that stays armed in matchmaking (the user's decision; RUNBOOK §0 ban-risk caveats) | none: offline validation only |
| low-latency live channel | Observation age (the reaction delay) | `writer_loop()` flushes a zlib chunk every >= 1 s (or 1 MiB) after a 500 ms wait: 0.5-1.5 s of delay. Add a shared-memory ring (`shm_open` + `mmap`, one slot per tick holding the uncompressed records of both slots, a sequence counter written last), or flush every tick at zlevel 0 | `GrowingTraceReader` reads complete chunks of the growing file |
| wall-clock stamp per frame | exact Observation age | frame record: append `mach_absolute_time()` (u64) taken after the slot's `FixedProcess` returned | the game clock anchored to the best-delivered tick (a lower bound) |
| net-tick arrival | the opponent cash / income age; the exact synced value | hook `CGameScreen::HandleGameNetTick` (@0x1004dc122): one `nettick` record per message (game_time, cash, income, round, ping, local tick of arrival) | a net tick = a mirror cash / income change not explained by a mirror payout (an upper bound of the age) |
| round-ended flag | `round_phase`, `completed_at` | frame record: CGame+0xe17 (`process_round_end_check`'s flag) as a u8 after over2 | completed = active, natural spawning done, no natural top-level bloon left |
| natural wave runtimes | the fork's natural spawns | each CBloonWave of the current CRound of the CRoundManager (count, interval, timer; offset to locate with `gen_layout.py`) | rebuilt from the round file at the round's age |
| bloon natural / sent flag, regrow state | the fork's round completion and regrows | bloon record: natural-list membership, spawned type (CRegenStatusEffect), regrow timer | tracked: sent = spawned while a sent head decremented; regrow target = current type |
| status-effect parameters | the fork's slows, glue, stun, DoT | status record: the effect's parameters (speed multiplier, damage per tick, owner tower) | dropped in the fork (the Observation does not expose them) |
| projectile state | the fork's projectiles in flight | task record of CProjectile-derived tasks: direction / speed, damage, damage type, task-tree reference | dropped in the fork |
| collectable value and expiry | Observation collectables | task record of CCollectableTask: value, lifetime, elapsed | not imported |
| sent-wave modifiers | the fork and `own_field_sends` under a Bloon Boost | wave record: each (IntervalMult, RemainingTime, id) of the wave's +0x38 list | count only; `first_tick -1` as the engine |

## 9. Feed latency

Measured on the replay feed (`python -m bloonsim.live.feed replay <mine trace> --skip-ticks 12000 --seconds 30`,
round 12-13 boards, 10 steps per second, player 0, on a machine running the gate at the same time):

| channel | steps | import per step | Observation build | end to end (source tick -> Observation) | age at the Observation | `reaction_delay_ticks` |
|---|---|---|---|---|---|---|
| per tick (what a shared-memory ring would give) | 300 | 4.9 ms mean (about 6 snapshots, 0.8 ms each) | 0.48 ms mean, 0.71 p90 | 14.5 ms mean, 15.6 p50, 22.0 p90, 33.6 max | 0 ticks p50, 1 p90, 2 max | 2 |
| file channel emulated (1 s bursts, `--chunk-s 1`) | 31 | 25 ms mean, 49 p90 (60 snapshots, 0.42 ms each) | 0.38 ms mean | 38 ms mean, 32 p50, 66 p90 per burst | the burst's ticks are 0-1 s old when it lands: 0.5-1.5 s with the recorder's 500 ms writer wait | (governed by the burst period) |

Per snapshot: import 0.25-0.65 ms p50, 0.6-1.7 ms p90 over the gate runs (section 5), `build_observation` 0.28-0.34
ms p50. The whole path costs well under one tick; the delivery channel is what matters: per-tick delivery keeps the
Observation 0-2 ticks old, the current file channel 30-90 ticks (gap "low-latency live channel"). The opponent cash
age (ticks since the last detected net tick) is p50 64-112, p90 270-674 ticks on the Battles TV traces: an upper
bound, since a net tick that carries the values the mirror already holds (its own payouts kept it right) is
invisible without the net-tick hook.

`decision_kwargs()` gives the decision layer `react_stamp_ticks` = 11 (E2's 171 ms click-to-verified) and the
belief's `latency_s` (the mirror lag: 0 until the net-tick hook's ping is recorded; the value given to the feed
otherwise).
