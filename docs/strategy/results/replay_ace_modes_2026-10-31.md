### The Ace's event 24 is the path button: a re-path micro, now replayed as `flight_path`, 2026-10-31

Branch `replay-ace-modes`. Follows `pro_replay_fidelity_2026-10-31.md` (branch `pro-replay-fidelity`): 394 of its 601
refusals were `invalid_argument` on `flight_mode FollowPath / Patrol` sent to an Ace. Diagnosis plus a decode fix. No
evaluation was run; one record was replayed once per arm in one process.

**What event 24 is for the Ace: (b), a real player input the decoder spelled wrong.** The payload is `u32 aircraft
id, u32 value`. It carries no point. For a Heli Pilot the value is a flight-mode bit: over the 310 replays the Heli
sends only 8, 32, 2 and 4. For the Ace, the value is the **new path index** set by the upgrade panel's path button
(`ChangeFlightMode(delta)` on a FollowPath plane: `SwitchToPath((idx + delta) mod 3, false)`, `engine_semantics.md`
§6.3a). The evidence, from all 310 replays (6124 Ace event 24s, 58 records, 40 different players):
- The values are only 0, 1 and 2. A value of 0 is not a mode bit.
- The first value of each plane is 1 (54 planes) or 2 (47), never 0, which is `DefaultFlightPath` (AcePlane.tower
  has none, so 0).
- Each value is the previous one +1 (3431 times) or -1 (2592), never a repeat. That is the two arrow directions.
- Only the owner's stream sends them. The build-time event 27 (0, -15), by contrast, is sent by both clients for the
  same aircraft (an engine-side emission).
- No event 27 or 28 follows the Ace's event 24s. The micro is the path change itself, not a clicked point.

Read as mode bits, the values became `flight_mode FollowPath` (1), `flight_mode Patrol` (2), both refused because the
Ace has no `AvailableFlightModes`, plus `flight_path 0`. The sim already has the right command (`TowerCommand
flight_path <delta>`, `engine.aircraft.command`: `SwitchToPath`, then the off-path join to the nearest path point
within 45° of the heading). No engine change is needed.

**It is deliberate re-centring, as the user described.** DUDOAVB, slot 1's Ace (tower at path centre c, path 0 = the
vertical figure-8, upper loop first, unit-path loop 8.87 s at R 120 / speed 85). The player presses the button three
times within ~0.5 s (1, 2, 0: back to path 0), once every 254 ticks on average (224-317). In the replay with the new
mapping, the plane is at the **same point of its path** at each burst start: the first 22 bursts find it on path 0 at
dist 2.1-2.6 (of the upper loop's 3.14), at about (-57, -45) from c, just before the crossing into the lower loop. So
the bursts follow the plane's loop, not a clock. Each burst makes the plane leave the path and rejoin it upstream, so
it repeats the upper loop:

| DUDOAVB slot-1 Ace, micro window ticks 2396-20825 | stored inputs (main's decode) | new decode |
|---|---|---|
| share of ticks in the upper half (y < c.y) | 0.50 (plain figure-8) | **0.83** (1.00 over 2396-8200, 0.75 after) |
| mean position relative to c | (0, 0) | y -43 px |
| ticks off the path | 0 | 8036 (the rejoins) |

After tick ~8200 the open-loop clicks drift out of phase with the sim's plane: bursts then land at y ≈ 0 or below
(10 of 67). Two causes are possible: arrival-time tick jitter, or the off-path join model, which is not trace-verified
for the Ace. Then the plane sometimes crosses into the lower loop.

**No game trace can check the position directly.** None of the 17 traces under `game_data/traces` (root, `battles_tv/`,
`validation/`) has an Ace:
- The v1-v3 traces record no aircraft.
- Every FollowPath plane in the v4-v6 traces is a Phoenix plane (type flag 1 << 27, radius 150, path 2): 257 in
  each dreadbloon trace, 18 in interchange 230913 and 3 in supermonkey 231845. The other aircraft are Helis.
- No path-index change appears in any trace.

So the game-vs-sim position comparison the coordinator asked for cannot be made from existing data. The coverage
table above is the sim's model of the recorded clicks. A traced Ace re-path (one user session, e.g. Sandbox: an Ace,
the path button pressed a few times) would verify `SwitchToPath` and the off-path join.

**Fix** (`bloonsim/replay/mapping.py` [ace-path]): for a tower in `FOLLOW_PATH_TOWERS` (`MonkeyAce`), an event 24
value v in 0..2 becomes `TowerCommand(ace, "flight_path", ((v - prev) mod 3,))`. The mapping tracks prev per Ace,
starting at 0. The Heli and unknown towers keep the mode-bit decode. `trace/inputs.py` was not changed: it reads
`+0x340` (mode) and `+0x360` (path index) as separate fields, so it never had this misread.
`replay.record.REPLAY_EXTRACTOR_VERSION` 3 -> 4, so the next dataset build re-extracts the replay records. The dataset
was not rebuilt here; until it is, `inputs/*.json` still hold the old spelling.

**Refusals on DUDOAVB, before -> after**: 136 -> **2**. The 134 Ace `flight_mode invalid_argument` refusals are gone,
and the 201 `flight_path` presses are all accepted. The 2 that remain are `move_target no_such_tower`: the opponent's
stream echoes the build-time event 27 on the raw aircraft id, a separate known gap. Method: one in-process replay,
using the mirror inputs plus both players' inputs as in `trace.propos.replay_record`, run to tick 200000 (the match
did not end in the sim). Before = the dataset's stored inputs; after = the record re-extracted from
`DUDOAVB.btdbreplay` with the new mapping.

Tests: `tests/replay/test_replay_mapping.py::test_ace_event_24_is_the_path_button_as_a_path_delta` (1, 2, 0, 2 ->
deltas 1, 1, 1, 2, a second Ace tracked separately, no flight_mode) and `::test_heli_event_24_stays_a_mode_bit`.

Left open:
- Trace-verify the Ace re-path (above).
- The open-loop phase drift. A closed-loop pro player could press when its own plane reaches the recorded phase;
  that is a player-side change, not a decode change.
- The opponent-echo event 27 on raw aircraft ids. It could be dropped in the mapping when the id is not one of the
  stream's own sub-towers; it was left alone here.
- Rebuild the dataset (coordinator).
