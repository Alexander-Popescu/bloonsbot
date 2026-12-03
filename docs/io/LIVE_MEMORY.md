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
client memory --(read-only recorder dylib, tools/trace/recorder.cpp)--+--> .btrace chunks (file channel)
                                                                      +--> shared-memory ring /btdb_live (per commit)
   --> RingReader (one slot per committed frame)                     bloonsim/live/ring.py
       FallbackReader: on an overrun / oversized frame -> GrowingTraceReader on the same match's file
       GrowingTraceReader (complete zlib chunks)                     bloonsim/live/feed.py
       both decode with RecordStream (records -> FrameAssembler -> TickGrouper: frames grouped per tick)
   --> LiveSnapshot (both slots' frames of one tick; t_source = the client's wall clock when stamped)
                                                                       bloonsim/live/memstate.py
   --> Importer.update: the engine MatchState, updated in place                bloonsim/live/importer.py
         + synthesised events (SEND_STARTED, ...), tick renumbering, upgrade order, send identity
   --> match.observation.build_observation(ms, gd, player, VisibilityConfig.memory(), since_tick)   (memobs.py)
   --> StampedObservation (FreshnessLog, slot_kwargs) --> the player / LiveLoop
   --> Importer.fork(): the same state, cloned, with the round's natural waves rebuilt: the finders' fork base
```

There is **one importer and no second Observation builder**: the Observation is the engine's own
`build_observation` on the imported state, the dataclass unchanged. `state_from_frame(snapshot, ctx)` imports a
single snapshot (no history); `Importer` imports a stream (the history a frame does not hold, below).

**Channels (branch `live-ring`, G3 §3.3; layout G3 §4.1).** The recorder writes every `commit_frame` buffer (one
slot's frame and the metadata records before it: the bytes the file compresses) twice: into the file's zlib chunks
and into a POSIX shared-memory ring (`/btdb_live`, 64 slots of 1 MiB by default; the writer is `live-recorder`'s).
`ring.RingReader` maps the segment read-only and copies commit `j` from slot `j mod n_slots`, accepting it only when
the slot's `seq` reads `2j + 2` before and after the copy and the crc32 matches (anything else is torn and retried on
the next poll). `RingGap` kinds: `overrun` (the writer lapped the reader: `write_seq - j > n_slots`, or the slot
already holds a later commit), `overflow` (a frame larger than a slot: a marker slot with no payload), `match` (a
new match index). `feed.FallbackReader` switches to a `GrowingTraceReader` on the same match's file on the first two
and resumes after the last tick it delivered (frames up to it are not decoded; whole recorder chunks before it are
only decompressed), so no tick is lost or repeated; a `match` gap goes to the caller (a new match is a new
importer). `open_live(path=None, channel="auto"|"ring"|"file")` picks the channel: `auto` = the ring when its header
records the trace's match (equal `match.index` and recorder `pid`), else the file. The importer's context (setup
records of both slots) comes from the file in every case; while `open_live` waits for it, a thread drains the ring
into the reader's backlog (the ring holds about 0.5 s of commits). Source time: a ring slot's `wall_ns` (and a v6
frame's own, `live-recorder`) is `CLOCK_UPTIME_RAW`; `ring.uptime_to_monotonic()` converts it to the reader's
`time.monotonic()` (the same clock on macOS), and `MemoryFeed` then stamps `source_kind = "wall"` (exact) instead
of `"anchored"` (the game clock anchored to the best-delivered tick) on every `MemEstimate`, beside `channel`.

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
| opponent cash, income in the state (`players[opp]`, the fork base) | player.cash, income (mirror) | network | 2.0 s | N | last net tick + the mirror's own payouts |
| Observation opponent cash, income (`synced_opponent_*`, NET_SYNCED) | v6: nettick.cash, income; v1-v5: player.cash, income (mirror) in the frame of the last detected net tick | network | 2.0 s | N | the last net tick's raw values (the engine's meaning: the belief adds the payouts since); None before the first; v6 exact, v1-v5 an invisible net tick keeps the older value (`live-netcash`) |
| opponent cash / income age (`memobs.ages`) | v6: nettick.slot, mirror_tick, source; v1-v5: mirror cash / income changes | network | 2.0 s | R | v6: exact (the `HandleGameNetTick` hook, `opponent_cash_exact`); v1-v5: detected, an upper bound |
| belief `latency_s` (`Importer.mirror_latency_s`) | v6: nettick.ping, opp_game_time | derived | 2.0 s | - | median of the last 8 pings, else our clock at arrival - the sender's clock; None without records |
| opponent lives (`synced_opponent_lives`) | player.lives (mirror) | network | event 9 | M | sent on every change |
| own income timer | player.income_timer (CPlayerGameController+0x10, f32) | memory | tick | R | exact |
| opponent income timer | player.net_income_timer (CNetworkGameController+0x268, f64) | mirror | tick | M | rounded to f32 |
| global power lock | player.global_cd | memory | tick | R | 0 on a mirror |
| power trackers (elapsed, uses) | power.* | memory | tick | R / M | mirror: events 32/33/49/51 |
| game over / result | frame.over1/2, lives | derived | tick | R | approximation |
| round, active, spawn window | round.round, active, window | memory | tick | R | |
| round completed_at | v6: frame.round_end (CGame+0xe17); v1-v5: round.spawning + tracked natural bloons | memory | tick | R | exact on v6; approximated on v1-v5 traces |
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
| `round`, `next_round_in` | round record, CGameScreen round-start timers | round exact; `next_round_in` exact on a v6 trace (the gate attributes it to the `timers` / `round` sections), documented on v1-v5 (timers not compared by trace.diff) |
| `round_phase` | round active + completion: v6 `frame.round_end` (CGame+0xe17, = the engine's `completed_at is not None`); v1-v5: approximated from `round.spawning` and the natural bloons tracked | exact on a v6 trace (the gate compares the trace's flag with the replay's); documented on v1-v5; `OVER` (the engine's MatchResult) documented with `match_over` |
| `next_income_in` | own income timer (f32, exact); a mirror's is f64 | exact for the local slot; documented for a mirror observer |
| `me.*` (cash, income, lives, powers, loadout) | own profile | exact |
| `opponent.cash`, `.income` | `NET_SYNCED`: the last net tick's raw values (`Importer.net_synced`: the v6 record's; v1-v5 the mirror's in the frame of the detected net tick), None before the first, as the engine | exact on a v6 trace once the observer's mirror has a hook record (the gate compares them; a mismatch is "sim" where the trace's last record differs from the replay's synced values: the sim's 2 s cadence); documented on v1-v5 and for the opponent's view of our local slot; age beside the Observation |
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

**Recorder v6 (branch `live-hooks`, G3 §3.7).** On a v6 trace (and the ring), two values become exact:

* `round_phase` / `completed_at`: `Importer._round_completion` follows the frame's `round_end` flag (CGame+0xe17):
  set -> `completed_at` = the match time of the first frame showing it (slot 0's profile clock, the value the
  engine's `complete_round` stamps), cleared -> None. The equality gate then compares `round_phase` and
  `next_round_in` instead of documenting them (`gate.NO_ROUND_END_DOCUMENTED` applies to v1-v5 only), and a
  mismatch is "sim" only where the trace's flag differs from the replay's (`gate.round_end_divergence`). On a
  synthetic v6 export (fresh park match, two round ends and a round start, `tests/live/test_hooks.py`): 0 builder,
  0 documented, 0 sim on both fields, and the imported `completed_at` equals the engine's at every tick (the same
  frames without the flag: the approximation disagrees with the engine on > 100 ticks; on that export it gave 992
  documented `round_phase` mismatches out of 1334).
* the opponent cash / income age: every `nettick` record (`Frame.netticks`, attached to the next frame of any slot;
  `slot` = the mirror it updated, `mirror_tick` = the tick of the first frame showing the handler's state) sets that
  mirror's net tick to the step producing that frame; a record attached before it waits for it. `ages()` then gives
  the frames since the arrival with `opponent_cash_exact = True` and `net_source = 0` (hook; `1` = detected by the
  recorder, an upper bound); once a slot has a record the importer's own detection is off for it. Without records
  (v1-v5, Training: no net ticks) the detection of section 9 stays (an upper bound, `opponent_cash_exact = False`,
  `net_source = None`). The record is kept as `Importer.net_last[slot]`; since `live-netcash` its cash / income are
  the Observation's `opponent.cash` / `.income` (`Importer.net_synced`, below).
* the opponent cash / income value (`live-netcash`): `VisibilityConfig.memory()` makes them NET_SYNCED, the engine's
  last net tick's raw value, to which `OpponentBelief.measured_cash` adds the payouts since; the mirror's current cash
  already holds them (its own income timer pays between net ticks), so handing it counted them twice. The importer
  now sets `synced_opponent_cash / income` from `Importer.net_synced`: the last record's (v6), else the mirror's
  values in the frame of the detected net tick (v1-v5: same meaning, approximate age), None before the first net
  tick (as the engine); `LiveContext.net_hook` (a v6 trace) turns the detection off, so the values wait for a record.
  The mirror's own values stay in `players[opp]` (the fork base). The opponent's view of our local slot keeps our own
  values (their mirror of us is not in our memory; documented). Test (`tests/live/test_netcash.py`): a headless
  match exported with both slots and a hook record planted at each of the engine's net-tick deliveries: at all 316
  decision ticks both observers' live `opponent.cash` / `.income` equal the harness Observation's, and
  `OpponentBelief` fed the live Observations gives the harness belief's cash / income intervals and cash age (latency
  0 and 0.1 s); the gate compares the two fields there (0 builder, 0 sim). With the old meaning on the same export:
  66 of 316 Observations differed, and the belief's cash upper bound differed on 143 of 316 ticks (up to $400) at a
  0.1 s latency. The gate compares the two fields on a v6 trace once the observer's mirror has a hook record: "sim"
  where the trace's last record differs from the replay's synced values (`gate.net_tick_divergence`), else "builder".
* `Importer.mirror_latency_s()`: the median of the last 8 record pings (`float(msg+0x64) / 1000`; a ping of 0 counts
  as not measured), else the median of our profile clock at arrival (the local frame before `local_tick`) minus the
  sender's clock (`opp_game_time`, msg+0x58; includes any offset between the two match clocks), at least 0; None
  without records. `MemoryFeed.decision_kwargs()` hands it to the belief as `latency_s` when it is not None.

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
  per field in Sandbox), LIVES_LOST (lives falling; none on a mirror field: a spectator's two, a client's other one,
  like the engine; one event per frame delta, so several leaks in one tick give one event with their sum).
* **Event order.** The log stays in nondecreasing tick order, the engine's invariant `EventLog.since` relies on (it
  scans back to the first older event): a SEND_STARTED of a wave seen queued behind and promoted with one timer
  increment, or under an interval modifier, carries `T - 2`, after the same frame's `T - 1` events. `Importer._emit`
  inserts by tick (stable), never before the current update's first event (`live.actuate` reads the log by
  position). On the recorded traces no event was out of order (mine, swamp, park, session P: 0; branch
  `live-netcash`); the case needs a promotion seen one increment late (`tests/live/test_event_order.py`).
* **Upgrade order.** Tiers rise one at a time between frames, so the purchase sequence is known (path 0 first for a
  tower first seen with tiers on both paths, i.e. after a cold start).
* **Send identity.** Bloonset from the bloon type, the count when first seen and the spacing
  (`trace.inputs._find_send`).
* **Natural / sent bloons** (an approximation until the recorder gap closes); **round completion** exact from the
  v6 flag, approximated from the natural bloons on v1-v5 traces (section 3).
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
| mine 163720 | Arena (Battles TV) | 21249 | 7084 | **0** | 296156 | 39544 | trace tick 1 |
| park 170603 | Arena (Battles TV) | 23251 | 7752 | **0** | 2499 | 32592 | 1 |
| swamp 164552 | Arena (Battles TV) | 33627 | 11210 | **0** | 490233 | 462580 | 1 |
| wattle_resorts 030424 | Sandbox | 36005 | 12002 | **0** | 43696 | 42867 | 1 |
| bloon_circles 213437 | Sandbox | 4703 | 1568 | **0** | 3756 | 3447 | 1 |
| park Training 162657 | Training | 643 | 216 | **0** | 1860 | 1037 | 1 |
| park Training 163257 | Training (tick offset 552) | 1818 | 606 | **0** | 852 | 1315 | 720 |
| park Sandbox 120854 (session S) | Sandbox | 16381 | 5462 | **0** | 26207 | 14234 | 1 |
| park Sandbox 135056 | Sandbox | 11969 | 3990 | **0** | 11094 | 9469 | 1 |
| wattle_resorts Assault 163615 (session P, guest) | Assault, client mode (`local_slot` 1) | 17973 | 5992 | **0** | 165 | 7954 | 721 |

(Re-measured on branch `live-netcash`, 2026-10-21, all ten recorded traces. Before it, main had 37 builder mismatches
on wattle_resorts 030424 and 76 on the session P trace, both fixed below; the sim column was unchanged by the branch,
the documented one changed only on `opponent.cash` / `.income` (the NET_SYNCED meaning, section 3), by 20
`events.lives_lost` on 163615 and by 4 tower angles on 030424.)

Per field: **zero builder mismatches on every field of every trace**. Two builder sets found by `live-hooks` and fixed
by `live-netcash`:

* wattle_resorts 030424, trace tick 30703 (37 mismatches, all on slot 1's tower list): Engineer 648 (4/2) is sold;
  its four sentries are listed in that frame with `removed` = 1 (remove flag +0x184) and gone in 30704. The engine
  keeps them in `side.towers` with `flags["sold"]` and the parent nulled for that tick (`engine.towers.remove_tower`;
  `sim_export` writes them `removed` = 1, so the tower sections agreed) and its Observation lists them; the importer
  dropped them. It now keeps a sub-tower listed `removed` = 1 for that frame the same way (placed towers never
  outlive their removal tick in the engine and are still dropped at once).
* session P 163615 (76 mismatches on `events.lives_lost`; not `round_started`, which had 0): 56 on the mirror field
  0, where the engine emits no LIVES_LOST in client mode (`economy.lose_lives` returns on a mirror; `match.client.
  is_mirror`): the importer now skips any mirror field, not only a spectator's. The other 20, on our field 1, are
  ticks where several bloons leaked in the same tick (tick 17769: 108 -> 100 in one frame, the engine's 5 + 3): a
  frame holds the lives total only, so the importer emits one event with the sum. Documented (`gate.MULTI_LEAK`) only
  when the tick's summed amount and the lives after it equal the engine's; no decision code reads LIVES_LOST. The exact fields (section 3: `me.*` cash /
income / lives / powers, `round`, `opponent.lives` / powers, towers (type, position, tiers, targeting, weapons),
bloons (type, health, position, distance, route, camo, regrow), `own_field_sends`, the events TOWER_PLACED /
UPGRADED / SOLD, SEND_QUEUED / STARTED, POWER_ACTIVATED) match the replay wherever the replay matches the trace.
The **sim** column is the sim's own divergence from the recording (cash from the first divergence, bloon positions
and types after a leak or a missed pop; `trace.diff` reports the same ticks): the field the frame is read from
differs between trace and replay, so the import (which follows the trace) cannot equal the replay there. The
**documented** column, by field: `opponent.cash` / `income` (both NET_SYNCED, but on these v5 traces the client's
net tick is detected, not recorded, and the sim posts its own on its own 2 s cadence; exact on v6, section 3),
`events.lives_lost` of several leaks in one tick (totals equal), `next_income_in` on mirrors, `next_round_in` / `round_phase` (gap "round-ended flag"),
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

1. Build the recorder once: `PYTHONHASHSEED=0 python3 tools/venv_run.py . tools/trace/build.py --regen` (expect `310/310 static
   checks passed`).
2. Launch the game with the recorder: `PYTHONHASHSEED=0 python3 tools/venv_run.py . tools/trace/launch_traced.py --wait`.
3. In a second terminal, start the live feed (it only reads the file the recorder writes):
   `PYTHONHASHSEED=0 python3 tools/venv_run.py . -m bloonsim.live.feed watch --dir game_data/traces --log game_data/traces/live_feed.jsonl`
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

## 8. Recorder gaps and the hooks that closed / would close them

`memstate.RECORDER_GAPS` (each with a `status`). Recorder v6 (G3 `live-recorder`: built, `N/N` static checks, never
run on the client) closed four of them; the importer consumes them since `live-hooks` (section 3). Their live test
is the user's G3 session E8 (`docs/live/G3_PLAN_2026-10-21.md` §5.1). The rest is a spec for the user or a later
agent:

| gap | needed for | hook | status | workaround (traces without it) |
|---|---|---|---|---|
| live online recording | everything (the bot plays matchmaking) | `recorder.cpp` `classify()`: a live online match (not spectating, CGameScreen+0x6c4 set, `_g_bSkipGameConnection` clear) makes the recorder DORMANT unless `BTDB_TRACE_ALLOW_ONLINE=private`. A live bot needs a mode that stays armed in matchmaking (the user's decision; RUNBOOK §0 ban-risk caveats) | open: user decision, branch `live-armed` | none: offline validation only |
| low-latency live channel | Observation age (the reaction delay) | `ring_commit()`: every `commit_frame` buffer also goes into the shared-memory ring `/btdb_live` (64 x 1 MiB, G3 §4.1), read by `live.ring.RingReader` (section 1); the file channel (0.5-1.5 s) stays the fallback | closed by recorder v6, static checks; live test: G3 session E8 | `GrowingTraceReader` reads complete chunks of the growing file |
| wall-clock stamp per frame | exact Observation age | frame v6 `wall_ns` = `clock_gettime_nsec_np(CLOCK_UPTIME_RAW)` right after the slot's `FixedProcess` returned (also each ring slot's) | closed by recorder v6, static checks; live test: G3 session E8 | the game clock anchored to the best-delivered tick (a lower bound) |
| net-tick arrival | the opponent cash / income age; the exact synced value; the mirror latency | v6 `nettick` record per `CGameNetTickMessage`: CGameScreen's `INetworkEventDelegate` vtable entry (the thunk of `HandleGameNetTick` @0x1004dc122) hooked; after the handler: slot, both tick counters, `wall_ns`, the mirror profile's cash / income, GS+0x112c, ping (msg+0x64 / 1000), the sender's clock (msg+0x58) | closed by recorder v6, static checks; live test: G3 session E8 | a net tick = a mirror cash / income change not explained by a mirror payout (an upper bound of the age) |
| round-ended flag | `round_phase`, `completed_at` | frame v6 `round_end` = CGame+0xe17 (set by `HandleEvent(CRoundEndedEvent)`, cleared by `HandleEvent(CRoundStartedEvent)`) | closed by recorder v6, static checks; live test: G3 session E8 | completed = active, natural spawning done, no natural top-level bloon left |
| natural wave runtimes | the fork's natural spawns | each CBloonWave of the current CRound of the CRoundManager (count, interval, timer; offset to locate with `gen_layout.py`) | open | rebuilt from the round file at the round's age |
| bloon natural / sent flag, regrow state | the fork's round completion (when the fork's own round ends; the current state is the v6 flag) and regrows | bloon record: natural-list membership, spawned type (CRegenStatusEffect), regrow timer | open | tracked: sent = spawned while a sent head decremented; regrow target = current type |
| status-effect parameters | the fork's slows, glue, stun, DoT | status record: the effect's parameters (speed multiplier, damage per tick, owner tower) | open | dropped in the fork (the Observation does not expose them) |
| projectile state | the fork's projectiles in flight | task record of CProjectile-derived tasks: direction / speed, damage, damage type, task-tree reference | open | dropped in the fork |
| collectable value and expiry | Observation collectables | task record of CCollectableTask: value, lifetime, elapsed | open | not imported |
| sent-wave modifiers | the fork and `own_field_sends` under a Bloon Boost | wave record: each (IntervalMult, RemainingTime, id) of the wave's +0x38 list | open | count only; `first_tick -1` as the engine |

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
belief's `latency_s`: `importer.mirror_latency_s()` when the importer has it and it returns a value (`live-hooks`,
from the net-tick record), else the value given to the feed.

**The ring channel (branch `live-ring`, offline: Python writer, recorded commits; the C++ writer and the live ages
are the user's E8 session).** Reader cost per tick, `tests/live/test_ring.py` and a late window of mine, a poll
every 6 ticks:

| commits | ticks | raw bytes per commit p50 / max | ring per tick (copy + crc + decode) | file per tick (zlib + decode) |
|---|---|---|---|---|
| park Training 163257 (whole) | 2369 | 299 / 3427 | 0.026 ms | 0.031 ms |
| mine 163720, first 34 chunks | 2006 | ~720 mean | 0.049 ms | 0.036 ms |
| mine 163720, ticks 12000-13200 (rounds 12-13) | 1200 | 2271 / 12778 | 0.156 ms | 0.174 ms |

The copy and crc of a slot are about 1 us per tick; the record decode (the same `RecordStream` on both channels) is
the cost, well under a tick. The ring removes the file channel's 0.5-1.5 s delivery delay: a tick is readable as soon
as it is committed, so the age at the Observation is the per-tick row above (0-2 ticks), with an exact source time
(`source_kind` `wall`). A switch to the file after a gap costs one decompression of the file so far (mine at tick
1500: 15 of 34 chunks skipped without decoding, 28 ms) and then the file channel's delay for the rest of the match.

Operating notes (E8): the ring holds `n_slots` commits, about 0.5 s at 120 commits per second (two slots at 60 Hz)
with the default 64 slots; a reader must poll at least that often (the feed polls on every step; `open_live` drains
it on a thread while it waits for the setup records). A watcher started after the ring lapped the match's first
commit falls back to the file at once (the importer needs the whole history): **start `watch --channel ring` before
the match starts**. The per-second `watch` line says `ring` / `file` / `ring>file` (degraded) and `wall` /
`anchored`; the summary lists the gaps. `python -m bloonsim.live.ring info` prints the control block (flags, the
newest commit and its age on the uptime clock); `python -m bloonsim.live.ring replay TRACE --speed 10 --slots 2048
--slot-kb 16` replays a recording into a ring for an offline `watch --channel ring`.

## 10. Real-time loop (`bloonsim/live/loop.py`, branch `live-loop`)

**Requirement (user, 2026-10-19):** the bot reacts in real time to a rush (upgrade / build / counter-rush) while
playing a human online, its Observation coming from this feed. `LiveLoop(feed, player, actuator, clock)` runs the
decision player (`SearchPlayer`, unchanged) against `MemoryFeed` / `ReplayFeed` with wall-clock deadlines, hands its
actions to an actuator and logs the latency of every decision.

### 10.1 Threading model

```
loop thread (LiveLoop.run)          decider thread                     fork workers (ForkPool, spawn processes)
--------------------------          --------------                     ----------------------------------------
feed.step(): import every new       one DecisionRequest at a time:     forks of the kill / vulnerability finders;
  snapshot, build the newest          DeadlineForks.arm(deadline)        the decider waits on their pipes with the
  frame's Observation               LivePlayer.decide -> player.act       GIL released
actuator.observe(frame)               reaction actions -> early_submit
new opponent wave on our track?        -> actuator.submit (at once)
  -> pending event; a running         thinks (forks), stopped at the
     periodic decision is cancelled     deadline: partial verdict
decider idle and (event pending     returned actions -> actuator.submit
  or period_ticks since the last)   latency row -> LatencyLog
  -> build the decision's
     Observation + Importer.fork()
     -> DecisionRequest
```

* The **loop thread** is the only one that touches the importer. A decision gets its own Observation, built with
  `since_tick` = the previous decision's tick (the player sees every event and every new wave exactly once, whatever
  frames it skipped), and its own fork base (`Importer.fork()`), both taken at dispatch (0.4-1.2 ms p50, below).
  The player is bound (`bind_match`) to a view whose `state` is that fork: `belief_from_match` / `audit_from_match`
  read it, nothing else (rule B4a). Frames keep arriving while the decider works; a periodic decision is dispatched
  on the newest frame once the decider is idle and `period_ticks` (6, the player's cadence) have passed; frames in
  between are imported, not decided on (no backlog).
* The **decider thread** runs `player.act` for one request at a time. The reaction policy's actions leave through
  `SearchPlayer.early_submit` before any think spends time (DESIGN.md "Rush events and reaction cadence" step 3);
  the rest when `act` returns. `Actuator.submit` never blocks (`DryRunActuator` logs; the screen actuator
  (`screen.actuator.AsyncExecutor`) is plugged here later: it already takes `observe(frame)` on the loop thread).
* **Forks** run on `forkpool.ForkPool` processes (the measurement: 2 workers). `InProcessExecutor` also works, but its
  C++ forks then run on the decider thread holding the GIL, so the loop thread stalls for each fork (6-40 ms).

**Deadlines** (`DeadlineForks`, a wrapper around the player's fork executor). A periodic decision must return by the
next decision frame's expected arrival (its frame's build time + `period_ticks` / 60 s, i.e. 100 ms); a decision
triggered by a new send by `event_deadline_s` (0.4 s) after the send frame was built. At the deadline every open
finder session stops after its current record: the finder's fork count gets `DEADLINE_MARK`, so its own budget check
ends the search with the verdict it has (`KillResult` "none/fragile ... exhausted", `VulnReport` unresolved with the
plans not judged listed, or the failures already forked): the anytime result, made of real forks only. The decision
cycle's budget is closed (`CycleBudget.max_forks` = 0), so the cycle's other think runs at the next act and a fix
search not yet started gets no fork. After `act` the loop removes the mark from the player's records (`thinks`,
`cycle_log`, `rush_events`) and appends `[deadline]` to the think's outcome. Overrun past a deadline is bounded by the
fork in flight, the robust re-check forks of a kill found just before it, a fix grid already started (at most
`vuln_fix_forks` forks: `fix_with_reactions` does not check a budget per candidate), and the Python work before a
think's first fork (belief, lattices, reaction catalogue: 300-460 ms on the first think of a match, cold caches).

**Pre-emption.** A frame whose Observation lists a new opponent wave on our track (`own_field_sends`, `new`)
cancels the deadline of a running periodic decision (`DeadlineForks.cancel`: its think stops at the next fork
boundary) and makes the next decision an *event* decision on the newest frame: its Observation lists the wave as new,
the player's detector sees it, and `LivePlayer` forces the player's cadence (`_next_think`) so it decides on that
frame (otherwise a decision less than 6 ticks after the previous one would only ingest). A send seen during an event
decision waits for it (the detector clusters the waves). The loop triggers on `own_field_sends`, not on
`SEND_QUEUED` / `SEND_STARTED`: the player cannot see a wave before its first bloon is out (B4a).

**Determinism.** Without a deadline the loop changes no verdict: forks are counted on consumption whatever the
executor (forkpool docstring), and `DeadlineForks` without a deadline passes every record through. The "as fast as
possible" mode (`realtime=False`) replays on the trace's own tick clock (`TickClock`, moved to each snapshot's due
time: one tick per step), waits for every decision (lockstep) and sets no deadline: the same trace gives the same
decisions and actions on every run and executor (`tests/live/test_loop.py`: in-process vs a 2-worker pool, equal
action sequences, decision rows and orders). In real time, which frame a decision sees and where a deadline cuts a
think depend on wall time, by design.

**Hooks the player lacks** (implemented from outside in `LivePlayer`, wanted on `SearchPlayer` / the finders):
a deadline on `act` (or a `should_stop` callback in `KillBudget` / `VulnBudget`'s budget test and `CycleBudget`) so the
fork count is not marked; `act(obs, urgent=True)` instead of setting `_next_think`; a per-candidate budget check in
`fix_with_reactions`; a warm-up think before the match clock starts (the first think's cold caches).

**Fork bases are plain matches (branch `live-powerready`).** The importer models what our client sees: a Battles TV
trace has both fields as mirrors (`MatchConfig.spectator`), a Sandbox trace `MatchConfig.sandbox`, and an offline
Training match or an online guest is a client config (`MatchConfig.local_slot`: our field authoritative, the other a
mirror). A think's fork simulates both fields authoritatively from the belief state, and the native engine refuses all
three configs (`fast.bridge.config_reason`: `NativeRequired: ... client match (local_slot)`), so `loop.fork_base` (the
one place the live layer derives a fork base: `LiveLoop` dispatch and warm-up, for `run_trace`, `run.py replay` and
`run.py live` alike) clears them (`loop.CLIENT_ONLY_FIELDS`: spectator / sandbox False, local_slot None); the
importer and the Observation stay in client mode. Before, only the replay commands cleared spectator / sandbox and the
`live` command nothing: on the Training trace the pool warm-up failed and every forking think would have raised
(`tests/live/test_fork_config.py`). `LiveLoop(fork_config=...)` now only adds extra fields after that rule.

**One Decider for the loop and the harness (2026-10-21, branch `act-live`; DESIGN.md "One Decider for harness and
live").** `make_search_player` builds its `SearchPlayer` through `decision.decider.Decider` (behaviour, compute =
`SearchConfig`, opponent model = cash preset + priors, executor, log sink), the same object `eval.players.build_inner`
builds the harness player with: the loop only adds `DeadlineForks` around the resolved executor (an owned
`ForkPool` / `InProcessExecutor`, `shared=False`) and the `LivePlayer` hooks. `run_trace(decision_log=PATH)`
(`--decision-log`) writes the player's decision / fork log (`declog.py`); each `LatencyLog` row carries
`decision_id` (`t<tick>`, the `DecisionRecord` id of that act: the join key between the two logs) and
`decision_logged`. The warm-up item of "Hooks the player lacks" is done: `LiveLoop.run` calls
`LivePlayer.warm_up(obs, fork)` (the importer's current state, a fork base from `loop.fork_base`) before `t_start` and the
first frame (`warm_up_ms` / `warm_up_error` in the summary). `tests/live/test_decider.py` replays one recorded feed
through the loop and through the harness-built player and requires equal records per frame (93 decisions, 92
decision records, 21 fork records, 0 differences on the synthetic trace); `test_loop.py` is unchanged.

### 10.2 Latency log (`LatencyLog`, JSON lines, one row per decision)

`loop.LATENCY_FIELDS` documents every field; the ones the table uses: `frame_age_ms` = act start - the client time
of the decision's frame (the replay feed's source time is exact; live it is the anchored game clock, §9);
`think_ms` = act wall time; `issue_delay_ms` = act start -> first action handed to the actuator;
`send_to_decision_ms` = client time of the first frame that showed the new send -> the event decision complete;
`send_to_action_ms` = the same frame -> the first action of that decision (a reaction through `early_submit`, or an
order); `deadline_hit`, `overrun_ms`, `preempted`, `thinks` (kind, forks, ticks, wall ms, stopped, outcome);
`decision_id` / `decision_logged` (the decision log's record of this act, `act-live`). `LiveLoop.summary()` gives
p50 / p95 / max of each.

    python -m bloonsim.live.loop replay TRACE --workers 2 [--speed 1 | --fast] --log out.jsonl --summary out.json

### 10.3 Measured on the recorded traces

One real-time pass per trace (`run_trace`, `ReplayFeed` at speed 1 with per-tick delivery, i.e. what the
shared-memory ring of §8 would give; the file channel adds its 0.5-1.5 s to every age), the `default` preset with
`react_stamp_ticks` 11, forks on a 2-worker `ForkPool`, period 6 ticks (100 ms periodic deadline), event deadline
0.4 s, dry-run actuator, our slot = the trace's local slot (0 for Battles TV). The machine was **not idle**: other
agents' jobs held a load average of 4-8 on the 16 cores throughout (last column). Every pass kept real time (pass
wall = trace length: the loop thread never fell behind). Times in ms, p50 / p95 / max (commit `a3d1c6f`; summary
`docs/io/live_loop_summary.json`; the per-decision logs are not committed):

| trace | mode | ticks (s) | decisions periodic / event (rush events) | frame age at decision | think (all) | think, periodic | think, event | send -> decision | send -> action (n) | thinks stopped by the deadline / thinks | overrun past deadline | pre-empted | dispatch p95 | loop frame p95 | load |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mine 163720 | Arena (Battles TV) | 21248 (354) | 3332 / 132 (24) | 4.2 / 6.5 / 9.0 | 0.1 / 99 / 595 | 0.1 / 4.7 / 595 | 0.2 / 419 / 446 | 5.5 / 426 / 462 | 64 / 174 / 189 (4) | 166 / 207 | 9.6 / 52 / 496 | 4 | 1.2 | 0.9 | 7.8 |
| park 170603 | Arena (Battles TV) | 23250 (388) | 3764 / 49 (6) | 4.0 / 6.2 / 8.8 | 0.1 / 34 / 435 | 0.1 / 27 / 329 | 0.2 / 421 / 435 | 4.3 / 425 / 439 | 9 (1) | 154 / 216 | 14 / 85 / 230 | 0 | 1.4 | 0.9 | 6.2 |
| swamp 164552 | Arena (Battles TV, Speed_Bananza) | 33626 (560) | 4113 / 95 (12) | 4.7 / 8.4 / 28 | 0.1 / 140 / 10364 | 0.1 / 126 / 10364 | 0.2 / 419 / 1225 | 5.0 / 1203 / 3633 | 687 / 1239 / 1300 (2) | 247 / 259 | 370 / 1434 / 8428 | 15 | 2.0 | 1.3 | 4.2 |
| wattle_resorts 030424 | Sandbox | 36004 (600) | 5989 / 0 (0) | 4.4 / 7.5 / 13 | 0.1 / 0.2 / 1272 | 0.1 / 0.2 / 1272 | - | - | - | 1 / 87 | 1173 | 0 | 3.0 | 2.3 | 6.5 |
| bloon_circles 213437 | Sandbox | 4702 (78) | 784 / 0 (0) | 2.3 / 3.5 / 14 | 0.1 / 0.1 / 3.2 | 0.1 / 0.1 / 3.2 | - | - | - | 0 / 0 | - | 0 | 0.6 | 0.5 | 8.1 |
| park Training 162657 | Training | 642 (11) | 108 / 0 (0) | 1.8 / 3.2 / 3.8 | 0.1 / 0.1 / 3.3 | 0.1 / 0.1 / 3.3 | - | - | - | 0 / 0 | - | 0 | 0.5 | 0.5 | 6.8 |
| park Training 163257 | Training | 2368 (39) | 392 / 0 (0) | 2.2 / 3.4 / 4.4 | 0.1 / 0.1 / 460 | 0.1 / 0.1 / 460 | - | - | - | 1 / 1 | 360 | 0 | 0.6 | 0.5 | 7.3 |

"send -> decision" counts every decision triggered by a new opponent wave (most are single eco waves the player's
detector does not call a rush); "send -> action" only those where that decision issued an action. Frame age
includes the feed's import and Observation build (§9). The Sandbox and Training traces have no opponent sends;
bloon_circles and the Training matches reach no think (or one), wattle_resorts runs 87 (86 inside their 100 ms):
they measure the loop's idle cost.

**What the numbers say.**

* **The loop itself is cheap and real-time.** Frame age at decision 4-5 ms p50, under 10 ms p95 (one 28 ms max);
  dispatch (Observation + `Importer.fork`) 1.2-2.0 ms p95; the loop thread's own work per frame under 1.3 ms p95;
  no pass fell behind its trace.
* **Rush reaction, target 500 ms p95: met on mine and park, missed on swamp.** Send frame -> event decision
  complete: p95 426 / 425 ms (mine / park), at the 0.4 s event deadline (most event thinks run to it). Swamp p95
  1203 ms, max 3.6 s: late-game forks there take 1-1.5 s each (11-16k simulated ticks, BFB / ZOMG horizons, two
  workers on a loaded machine) and a fork in flight cannot be interrupted, so a pre-empted periodic think or the
  event's own last fork runs past the deadline (overrun p95 1.4 s). The reaction policy's actions do not wait for
  thinks (`early_submit`): where an event decision issued one it left 9-189 ms after the send frame on mine / park.
* **With 2 workers the deadlines cut almost every think, and the event re-check is a partial verdict.** Periodic
  threat thinks stopped at 100 ms: 68 / 69 (mine), 88 / 89 (park), 113 / 114 (swamp), with 1-5 forks of a 60-fork
  budget (p50); periodic kill thinks 77 / 96, 58 / 119, 122 / 126. Rush-event re-checks stopped at 0.4 s: 18 / 24,
  6 / 6, 8 / 12, with 12-29 forks (p50); the event's kill think (the counter-rush) ran on only 6 / 24, 0 / 6, 4 / 12
  rush events because the re-check used the whole deadline and closed the cycle. The verdicts then are what the
  finders judged in time ("unresolved: n of 12 plans unjudged", or the failing plans already forked, "no fix" since
  the fix search got no fork). This is the cost of the deadline with 2 workers, not of the loop: DESIGN.md's
  measured event thinks take 44-169 ms p50 on 8-15 workers.
* **Swamp lost 193 decisions to a hard fork failure**: from tick 3612 the opponent board's HeliPilot (aircraft
  task `ChangeSubtaskEnabled`) needs the Python engine, so the strict pool raises `ForkPoolError("native")` out of
  `act` (the player re-raises it by design) and those decisions are lost (logged as `error`; the loop goes on).
  An engine gap (`fast.bridge`), not a loop one; live it would cost every think on such a board.
* **First think of a match**: 300-600 ms before its first fork (cold caches: belief, lattices, catalogue), the
  largest overrun on mine / park / Training.

**Open.** (1) Worker count: the same passes with 8-15 workers on an idle machine would say how many thinks complete
inside 100 ms / 0.4 s (one measurement, for the coordinator's wave run). (2) Interruptible forks: a fork in flight
is the overrun floor late in a match (1-1.5 s on swamp); a per-fork tick cap at the deadline or abandoning the
worker's job would bound it. (3) The player hooks listed in 10.1. (4) Live use needs the recorder gaps of §8 closed:
"live online recording" (the recorder is dormant in matchmaking, so this loop cannot run online today),
"low-latency live channel" (the file channel's 0.5-1.5 s would dominate every number above), "wall-clock stamp per
frame" (live frame ages are a lower bound from the anchored game clock) and "net-tick arrival" (the opponent cash age).
(5) The screen actuator (`AsyncExecutor`) plans some actions from `estimate.hud`, which the memory estimate does not
have: an adapter is needed before it plugs in.

### 10.4 Asynchronous thinks (2026-10-21, branch `live-async`; G3 plan §3.1; DESIGN.md "Asynchronous thinks")

The loop's default is now `think_mode="deferred"` (`LiveLoop`, `make_search_player`, `run_trace` and the CLI;
`--think-mode inline` keeps the path of §10.1-§10.3, deadlines and pre-emption included):

```
loop thread (LiveLoop.run)        decider thread (act: 1-20 ms)             think thread (ThreadRunner)       fork workers
--------------------------        ------------------------------            ---------------------------       ------------
frames, Observation, fork base    collect: finished thinks due by the       one run stage at a time, by       the forks
decider idle and (event or          act's tick -> their finish (traces,       priority (event / survive /
  period_ticks) -> request          verdicts, the _Due) -> _apply_due         counter, periodic, loop), then
                                  reactions -> early_submit                   submit order; stop() at cancel
                                  rush event: cancel the superseded thinks    or tick_time(ready + 30 | 12)
                                  prep the due thinks -> submit (no fork)
                                  spend decision -> actions
```

* `make_search_player(..., think_mode=)` puts `think_mode` into the Decider's compute and installs a
  `live.thinker.ThreadRunner` (`Decider.build(think_runner=)`); `DeadlineForks` stays around the executor but is never
  armed (the act never forks: no deadline, no `deadline_hit`, no pre-emption by cancellation). A frame with a new
  opponent wave dispatches an event decision as soon as the decider is idle; the event act cancels the periodic thinks
  itself (the player's rush event).
* `LiveLoop` binds the runner: `lockstep = not realtime` (the `--fast` replay blocks each act until every think due by
  its tick has finished: the same records as the harness) and `tick_time` (engine tick -> loop clock from the newest
  stamped frame) for the time stop of a think that is `late_stop_ticks` (30 periodic, 12 event) past its ready tick.
  `LiveLoop.run` closes the runner at the end (in-flight thinks are cancelled).
* A late result is applied at the first act after it arrived; `late_ticks` = that act's tick - the first act at or
  after the ready tick.

**Latency row additions** (`LATENCY_FIELDS`): `think_mode`; `round`; `send_t_source` (event rows: the send frame's
source time on the loop clock); `thinks_launched` = `[[query_id, kind, launch_tick, ready_tick], ...]`;
`thinks_finished` = `[[query_id, kind, launch_tick, ready_tick, finish_tick, late_ticks, run_ms, wait_ms, forks,
ticks, stopped, cancelled], ...]` (a cancelled think: `finish_tick` null, `cancelled` true); `pool` = the fork
executor's `PoolStats` delta of the act's finished thinks. `think_ms` keeps its meaning (the act's wall time). The
summary adds `think_run_ms`, `think_wait_ms`, `late_ticks_periodic`, `late_ticks_event`, `thinks_late`,
`thinks_cancelled`, `pool`.

**Measured** (`tests/live/test_async.py::test_decisions_never_wait_for_thinks`: the synthetic trace in real time,
every fork 50 ms slower on a 2-worker pool; two runs, commit of the branch): 93 decisions in 539 ticks (one per
6-tick frame), act wall p50 0.19 ms, p95 2.3 ms, max 94-102 ms (one act); the thinks' run on the think thread p50
472-477 ms, p95 730-737 ms (threat thinks of 10 forks 720-740 ms); no deadline, no fork on the decider thread. The
periodic threat thinks finished 18-25 ticks late (a 730 ms run against `latency_ticks` 30 = 500 ms): the live
lateness the `late_ticks` field and `live-budgets`' `think_late` window measure. Real pool numbers (8 workers, the
recorded traces) are the coordinator's W1 measurement (G3 plan §6.1).

**Tests** (`tests/live/test_async.py`, `tests/live/test_decider.py`): decisions never wait for thinks (act wall p95 <
20 ms while the thinks run >= 300 ms, a decision on every 6-tick frame); no fork on the decider thread
(`_decider_forks_forbidden`); a result released 9 ticks after its ready tick finishes at the first act after its
arrival with its lateness in the decision record and the latency row; a rush event cancels the periodic threat think
in flight (no `ThinkRecord`, no fork row, `cancelled` in the row) and its re-check applies at its own ready tick; the
loop in lockstep and the harness path give equal records in deferred mode (`diff_records` empty, equal
`decider_hash`). The existing `test_loop.py` tests pass `think_mode="inline"` (they test the inline deadline).

**Rush events in real time (2026-11-02, branch `live-threat-check`).** What a rush event cancels: the periodic
`threat` / `kill` / `curve` / `loop` thinks in flight, and an earlier `event` think not applied yet (the newer re-check
supersedes it, as the inline path drops the `_due`). The event's own re-check is not cancelled. Measured on the real-time
replay of `battles_tv/btdb_20261027_230913_interchange_Arena_m1` (20000 ticks, `--workers 2`, the machine shared with
an 8-worker match): 33 rush events; 33 of 33 event thinks finished and applied; cancelled 20 of 61 periodic threat and
12 of 111 kill thinks (no event think); a cancelled running think returned 0-94 ms after its cancel. The gap is the time
stop, not cancellation: 27 of 33 event verdicts were `unresolved (N of 17 plans unjudged)` (the stop at ready + 12
ticks fired in 29 of 33: run p50 1.13 s against 1.2 s, and up to 2.3 s queued behind the periodic think running when
the event came). The summary now counts it: `thinks_time_stopped` and `thinks_by_kind` (finished / time_stopped /
cancelled per kind; the older `thinks_stopped` counts only the inline deadline). Pinned by
`tests/live/test_async.py::test_realtime_rush_event_think_is_not_cancelled`.
