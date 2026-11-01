### Pro replay player fidelity: refusals by input kind, 2026-10-31

Branch `pro-replay-fidelity`. `ProReplayPlayer.refused_by` is now keyed `<reason>:<input kind>` (`players/pro.py`
`input_kind`; `stats()["refused_by_kind"]`, with `refused_by` still the per-reason sum; the harness summary carries
both). Measured on 15 records (7 maps: interchange, snowy_castle, yellow_brick, the_rift, park, battle_sands,
offside), each replayed once in one process with **the pro player on both seats** (each record's two slots, their
loadouts and recorded sides, record rules), so 30 slots, 14129 inputs. Diagnosis only: no evaluation was run.
Records: DUAXCUA DUDOKEW DUDOASB DUDODGR DUDOUGM DUAGFDM DUDOMCS DUDOAVB DUDOYBF DUEKTYD DUEFRCU DUEKFTC DUEKDHC
DUDOLAP DUEKFFT (the last ten picked for aircraft, abilities and target-tower powers).

| refusal (`reason:kind`) | before | after | cause | status |
|---|---|---|---|---|
| `invalid_argument:command` | 394 | 394 | Ace `flight_mode FollowPath / Patrol` (4 records): the sim's Ace has no `AvailableFlightModes` (only `HeliPilotAircraft.tower` lists any), so `aircraft.available_modes` is empty | engine / extractor gap, left |
| `queue_full:send` | 121 | 121 | held send button past the 60-tick retry window | expected |
| `no_such_tower:command` | 61 | 61 | `move_target` on a raw recorded aircraft id (the Ace's build-time target, carrier planes, Phoenix): engine-spawned sub-towers have their own sim ids | replay-side gap, left |
| `no_such_tower:upgrade` | 6 | **0** | ordering: an upgrade recorded just before the sale of the same tower waited for cash, the free sale went first, the upgrade was then bought on a sold tower | **fixed (g)** -> `dropped_by["sold"]` 6 |
| `no_such_tower:targeting` | 7 | 7 | Engineer sentries' targeting (raw ids 11384+) | known gap, left |
| `power_invalid_target:power` | 7 | 7 | Knock Out: the recorded pick is a position in the recorded opponent's field, `target_tower_id` is the decoder's constant 48271 | needs an opponent-board pick, left |
| `no_ability:ability` | 5 | 5 | the ability's upgrades were still waiting for cash at its recorded tick | (f) makes it wait; all 5 upgrades were then dropped at the cash cap, so still refused (cash, not order) |
| `unsupported:command` | 5 | 5 | `switch_hand` | engine gap (`TowerCommand` not implemented) |
| `power_not_ready:power` | 1 | 1 | Eco Choke cooldown (timing) | left |
| **total** | **607** | **601** | | |

The 80-game run's 174 `invalid_argument` are most likely this Ace pattern (that run kept no per-game detail): no
ability, placement, targeting or power got `invalid_argument` in these 30 slots. The recorded Ace sequence repeats every ~4 s as `flight_mode FollowPath`,
`flight_mode Patrol`, `flight_path 0`; in the sim the Ace stays on FollowPath and the `flight_path 0` steps are
accepted no-ops. Even with Patrol available, the sim refuses `flight_path` outside FollowPath, so the decode of
event 24 for the Ace (path screen open / close?) is the likelier question; a trace of an Ace path change settles it.

Fixes in `players/pro.py` (no engine change):
- **(g) a sale supersedes**: when the `SellTower` of tower k is submitted, the earlier inputs on k still waiting are
  dropped (`dropped_by["sold"]`), and so is any input on k after the sale was accepted. DUDODGR slot 0: upgrade -6
  recorded at 19482 and sale at 19583; four upgrades of -11 at 19865-19905 and its sale at 19954.
- **(f) per-tower order**: an ability, a bank withdrawal, a targeting mode beyond First / Last / Close / Strong or a
  `flight_mode` on tower k waits while an earlier upgrade of k is still waiting or has no result (an upgrade may
  grant it; `dropped_by["order"]` at the cap). Aim points, aircraft move targets / patrols / paths and the tier-0
  targeting modes keep their recorded ticks. DUEKFTC slot 1: ability on -11 at 27869 after four upgrades of -11
  between 27828 and 27852.

Left open: whether the Ace flight modes are a missing engine mode set or a misread event (engine / replay owner);
Knock Out targets (the open-loop player does not read the opponent's board; it would need the nearest opponent
tower to the recorded pick, mirrored into the opponent's frame); raw aircraft and sentry ids (needs the sim's
sub-tower creation order). Tests: `tests/players/test_pro_replay_player.py` (keyed counter, (g), (f) and the
tier-0 inputs that do not wait).

#### Raw sub-tower ids: engine echoes dropped, sentry refs bound (branch `replay-subtower-ids`)

Diagnosis over all 310 replays (`.btdbreplay` messages, no sim): every aircraft / targeting event on an id the
stream never built nor listed in a 15 message's `subtower_ids`.
- **Event 27 only** (no 24 / 28 / 25 / 26 on such ids). 4415 of the 4436 ids get exactly one event 27, the other
  21 get two. That is the engine's `SetMovementTarget` at a plane's creation, which both clients send. It is not a
  player input:
  - 561 are on the other stream's 15-message sub-tower (544 of them (0, -15)). This is case 3: the opponent's echo
    of an Ace / Heli Pilot's build-time target. The owner's own copy already maps to the placed tower.
  - 3896 are on ids neither stream lists: launched planes (Aircraft Carrier, Phoenix, Supply Drop). Each client
    sends one per plane, in its own ids, at the same tower-relative point (DUEFRCU: 925 at (-237.5, -272.6) in one
    stream, 691 at (-227.5, -272.6) in the other, 1:1 over the match). The sim's `engine.aircraft.launch` sets the
    plane's move target itself.

  So case 1 (the 61 `no_such_tower:command`) is the same thing as case 3. No raw id names a player's command on a
  launched plane, so there is no parent ordinal to resolve.
- **Event 23 on Engineer sentries**: 137 events, all from Engineer owners' streams, 1 to 4 taps per sentry right
  after it spawns. A sentry is never announced on the wire, and its ids skip (10885 / 10888 / 10890,
  10931 / 10933 / 10937: the client's local counter is shared with other objects). So the replay gives neither the
  parent nor the creation ordinal, only the id order, which is the creation order.

Fix (`replay/mapping.py` [sub-ids], no engine change):
- An event 27 on such an id is dropped and counted: `move_target_echo` (case 3) or `move_target_launched`.
- An event 23 on an unknown id of a stream that built an Engineer becomes `SetTargeting(subtower_ref(raw))`
  (`trace.inputs.subtower_ref`: refs at or below -2^30; `ref_ordinal` no longer reads them as placement ordinals).
  It is counted as `sentry_targeting`.
- Event 24 / 28 on an unknown id is kept and counted as `aircraft_unresolved` (none occur).
- The counts are `ParsedReplay.mapping_counts` and a `derive_notes` line of the record.
- `players/pro.py` (h): a sub-tower ref binds to one of the player's own standing sub-towers, keeping the recorded id
  order (between the sentries bound to its recorded neighbours, the newest of them). It waits while none fits, and is
  dropped (`dropped_by["subtower"]`) at the cap or when its sentry is gone.
- `REPLAY_EXTRACTOR_VERSION` 4 -> **5**: the dataset needs re-extracting. It was not rebuilt here, so the stored
  `inputs/*.json` still hold the raw ids.

Refusals on 5 of the 15 records. Method: pro player on both seats, record rules / loadouts / sides, C++ engine,
default unknowns, one process, run to the last input + 600 ticks. Before = the dataset's stored inputs (extractor 4).
After = the record re-extracted from its `.btdbreplay`.

| record | case | mapping counts | `no_such_tower:command` before -> after | `no_such_tower:targeting` before -> after |
|---|---|---|---|---|
| DUDOAVB | 3 (Ace echo) | echo 2 | 2 -> **0** | - |
| DUDOYBF | 3 (Ace echo) | echo 7 | 1 -> **0** | - |
| DUEKFTC | 1 (Phoenix) | launched 34 | 8 -> **0** | - |
| DUEFRCU | 1 (Carrier) | launched 134 | 84 -> **0** | - |
| DUEKFFT | 2 (sentries) | sentry 7 | - | 7 -> **6** (+1 `dropped_by["subtower"]`) |

No other refusal or drop count changed on these records.

What remains:
- **Sentry targeting is an engine gap.** The 6 bound inputs go to a standing sim sentry, but
  `match._find_tower` refuses every tower whose `kind != "tower"` as `no_such_tower`, so `SetTargeting` on a
  sub-tower is refused. The game accepts it: the 137 recorded event 23s are on sentries. Allowing it means one check
  in `_do_targeting` plus its C++ counterpart (engine owner).
- The binding is a heuristic. Its order is right by construction (the counter), but which standing sentry is "the
  newest between the neighbours" is not verified against a trace. A traced Engineer match with sentry retargeting
  would check it.
- A sentry's parent is not on the wire, so with two Engineers the binding does not tell their sentries apart.
- Rebuild the dataset (coordinator), then rerun the 15-record table.

#### Phase-locked Ace re-path, sentry targeting (branch `replay-ace-phase`)

Branch `replay-ace-phase`, from `replay-subtower-ids`. Method as above: one record re-extracted from its
`.btdbreplay` (extractor 5), the pro player on both seats, record rules / loadouts / sides, C++ engine, default
unknowns, one process, run to the last input + 600 ticks. No evaluation was run.

**1. Phase-locked Ace re-path** (`players/pro.py` rule (i), spec option `ace_phase=1` default, `ace_phase=0` = the
recorded ticks; counters `phase_locked` / `phase_fallback`). The records carry no plane position, so the phase is the
sim's own:
- A burst is a run of `flight_path` presses on one tower at most 45 ticks apart. A series is a run of bursts at most
  900 ticks apart.
- The series head keeps its recorded tick. Its plane's position relative to the tower and its direction there are
  the reference.
- Each later burst fires as a whole (the presses keep their spacing) at the first tick the plane passes the reference
  point: within 12 px, flying within 45° of the reference direction, at most half a tick's flight before the point.
  The pass must fall within ±120 ticks of the burst's recorded tick and at least half the recorded gap after the
  previous burst fired.
- With no pass in the window, the burst fires at the window's end. With no plane or reference in sight, it fires at
  the recorded tick (`phase_fallback`).
- The plane is the own aircraft with the lowest id above the tower's. The list aircraft is created right after its
  tower, and the Observation has no parent id.

DUDOAVB slot 1, the Ace's 67 bursts (micro window ticks 2396-20825):

| | `ace_phase=0` (recorded ticks) | `ace_phase=1` |
|---|---|---|
| bursts locked / fallback | - | **66 / 0** (+ the head at 2396) |
| shift from the recorded tick | 0 | median -4.5, -54 to +25 ticks |
| burst start, plane relative to the tower (median) | (-58.0, -48.1) | (-59.9, -63.8); the head: (-59.9, -63.6) |
| bursts landing low (plane y > -20) | 14 (ticks 8234-11556) | **0** |
| upper-half share (y < c.y), 2396-8200 | 1.000 | 1.000 |
| upper-half share, 8200-20825 | 0.752 | **0.937** |
| upper-half share, 2396-20825 | 0.830 | **0.957** (mean y -42.8 -> -59.2 px) |

No refusal or drop count changed on either slot. Both arms run the same engine model; the off-path join is still not
trace-verified for the Ace (`replay_ace_modes_2026-10-31.md`).

**2. SetTargeting on an Engineer sentry.** `match._find_tower(..., subtower=True)` and its C++ counterpart
`fs_actions.cpp find_tower(..., subtower)` now accept a tower of kind `subtower`, for `SetTargeting` only. The
validation is unchanged. A sentry's `.tower` (`MonkeyEngineerSentry` / `...Tier4`) has `TargetingMode` First and no
`AvailableTargetModes`, so `allowed_target_modes` gives it the four basic modes; any other mode is
`invalid_target_mode`. Upgrade, sell, ability, aim point and tower command on a sentry stay `no_such_tower`.

| DUEKFFT | before (`replay-subtower-ids`) | after |
|---|---|---|
| `no_such_tower:targeting` | 6 (+1 `dropped_by["subtower"]`) | **0** (+1 `dropped_by["subtower"]`) |

The other counts after the change: slot 0 refused `power_invalid_target:power` 3 and `queue_full:send` 12; slot 1
refused nothing.

Tests:
- `tests/players/test_pro_replay_player.py::test_ace_repath_bursts_fire_on_their_planes_phase`, `::test_ace_phase_off_keeps_the_recorded_ticks` and `::test_ace_burst_without_a_pass_in_its_window_fires_at_the_window_end`. A hand-made circling plane and a decoy aircraft: bursts recorded +40 / -60 / -10 ticks off the plane's pass fire on the pass, a hidden plane falls back to the recorded tick, a burst after a long gap starts a new series.
- `tests/fast/test_subtowers_native.py::test_sentry_targeting_accepted_other_commands_refused`. Real data, Python vs C++ digest-equal every tick with no Python tick. Sentry targeting is accepted and applied, an invalid mode is refused, the other commands get `no_such_tower`, and the opponent's sentry gets `not_owner`. The upgrade on a sentry is checked with the bridge's Python fallback tick, because the sentry's upgraded spec is not compiled; it is still `no_such_tower` in both engines.

Left open:
- The phase reference is the sim's plane at the first burst, because the records hold no aircraft position. A
  traced Ace re-path would check both the reference and the off-path join.
- A burst is "fired at the window's end" when no pass comes in its window. None did on DUDOAVB; other Ace records
  (58 in the replays) were not replayed here.
- The plane binding (lowest aircraft id above the tower) assumes one list aircraft per tower. That holds for the Ace
  and the Heli.
