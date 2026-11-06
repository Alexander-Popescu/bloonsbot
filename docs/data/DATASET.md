# Real-match dataset from the 2026-10-27 Battles TV recordings (2026-10-28)

Branch `data-ingest`. Goal restated 2026-10-28: farm medallions in the Battle Arena ladder; Arena matches at ZOMG
arena or higher are the study material, and only player behaviour is analysed from now on (placements, upgrades,
ability uses, power uses, sends). Full traces are large (the 23:09 interchange Arena replay is 4.8 GB), so the plan
is to record every N-th tick (`BTDB_TRACE_EVERY=N`), extract the compact record right after each match
(`tools/build_dataset.py --ingest`) and delete the raw trace. This note answers four questions: does the ingest work
on the new traces, which N loses nothing, does a trace say which arena it was, and how are double recordings
handled.

Scratch scripts (session scratchpad, not committed): `subsample.py` (the N test), `wavewin.py` (send windows),
`meta.py` (header / setup / players records), `meta_layout.py` (the `SMatchMetadata` disassembly), `dupcmp.py`.

## 1. Ingest of the seven 2026-10-27 traces

`tools/build_dataset.py --ingest <trace>`, default `--out` (`game_data/datasets/real_matches`, git-ignored with
the rest of `game_data/`, so nothing of it is committed). All seven extracted without an error.

Columns: trace size (MB); record = the `matches.jsonl` line (kB); inputs = `inputs/<id>.json` (kB, every derived
input incl. the mirror inputs and the per-tick hover samples, kept for sim replays); per player
`place / upgrade / ability / power / sends / sell` (sends = the queue scan; the deriver's `SendBloons` count is the
same on every trace but 230913, see the note under the table); notes = derive notes (of them `tick ...` notes, all of the known kinds: power without a
derived target, Temple sacrifice, a power the mirror cannot apply).

| trace (btdb_...) | MB | time | record kB | inputs kB | mode/ruleset | players | rounds | p0 | p1 | notes |
|---|---:|---:|---:|---:|---|---|---:|---|---|---|
| 20261027_230748_offside_Assault | 4.8 | 2 s | 71 | 333 | Assault/Speed_Bananza (Private) | Player vs Locbolt4 | 7 | 1/3/0/0/0/0 | 56/209/27/2/1/36 | 8 (2) |
| 20261027_231710_baggage_claim_Arena | 5.0 | 1 s | 43 | 486 | Arena/FreePowerups_BoostsOnly | Twinzie vs CLOCK ITTT | 8 | 5/9/0/5/23/1 | 5/9/0/6/25/0 | 10 (5) |
| 20261027_231523_interchange_Arena | 17.1 | 4 s | 83 | 1387 | Arena/Default | Vitality vs NOOBAS | 17 | 16/28/0/5/52/6 | 10/18/0/1/30/4 | 11 (6) |
| 20261027_231845_supermonkey_Arena | 88.9 | 20 s | 224 | 10739 | Arena/FreePowerups_BoostsOnly | Anti Disfruta vs cncbunni TFD | 26 | 28/45/0/9/205/7 | 29/82/4/7/91/14 | 15 (10) |
| 20261027_152830_dreadbloon_Assault | 658.4 | 154 s | 853 | 5506 | Assault/Tournament_Assault | TheBigSensei vs Vitality | 40 | 152/785/277/7/127/46 | 69/315/4/5/831/49 | 19 (14) |
| 20261027_230343_dreadbloon_Assault | 648.5 | 159 s | 851 | 6478 | Assault/Tournament_Assault | TheBigSensei vs Vitality | 40 | 152/785/275/7/127/46 | 68/311/3/5/831/48 | 18 (13) |
| 20261027_230913_interchange_Arena | 4810.1 | 698 s | 3155 | 1240 | Arena/PlayWithFire | T4EKWONDO vs Player | 85 | 156/934/807/6/2587*/82 | 158/940/160/4/2587*/99 | 51 (46) |

Other decision types present: SetTargeting (most), TowerCommand (offside, aircraft flight state). Throughput is
0.15-0.24 s per MB of trace (one pass, single core; the 4.8 GB trace in 11.6 minutes, under the 25-minute cap).

**\* Sends are wrong on Play With Fire.** `Modes/PlayWithFire.mode` sets `BloonSpawnSendToSelf: true`: every send
also enters the sender's own field. Both the deriver (`SendBloons` = a new wave in field s's queue, sender 1 - s)
and the queue scan (`_sends`, same rule) then credit every wave to both players: the two players' send lists in the
230913 record are identical (2,587 waves each, same rounds and bloonsets; the deriver gives 2,378 / 2,587). The
placements, upgrades and abilities of that match are fine; its sends and rush tables are not, until the sender is
told apart (the copy on the sender's own field arrives with no network delay, or the sender's cash drops by the
send's cost). It is the only Play With Fire match so far; it sits in its own table group `Arena/PlayWithFire`. Attribution is `no_entry` for all seven: the script's session
logs (`screen_calibration/btv/script/*.jsonl`) are not among the logs `session_log_paths` reads, and their rows carry
no `t100_player` / `rank` (the script picks Popular cards, not leaderboard players), so no record has a rank yet.

Validation path (`--validate btdb_20261027_231710_baggage_claim_Arena_m1 --max-ticks 2000`, 6 s): inputs integrity
true, sends vs queue identical for both players, re-extraction fingerprints identical; the simulator replay of the
stored and of the freshly derived inputs diverge at the same trace tick 1719 (`round.round` real 1, sim 2: the
spectator's round-2 start on field 1, one tick before field 0's), so stored and fresh inputs replay identically. The
sim was not run on the big traces.

## 2. Subsampling: which N loses nothing

Method (`subsample.py`): one decode pass over a trace feeds one deriver per N (the dataset's own `derive`,
`StateScan`, `_decisions`, `_sends`). For N > 1 a frame is kept only when its tick % N == 0 and its `recorded_every`
is set to N, exactly as the recorder does (`recorder.cpp` `hk_fixed`: `if (g_every > 1 && tick % g_every != 0)
return;`, the frame record carries `recorded_every`); the nettick records of skipped frames are carried to the next
kept frame (the recorder writes them between frames regardless of N). Decisions are matched between the full and
the subsampled run by identity (placement = player, tower, position; upgrade = the placed tower, path, tier; ability
= tower, slot; send = bloonset, camo, regen; k-th occurrence), sends of the queue scan by wave id. Trace stamps do
not depend on the tick offset (`_decisions` adds it back), so the offset is left at the full trace's value.

Traces: dreadbloon 230343 (648 MB, 123,566 frames, 2,708 decisions, 958 sends, one pass for seven N: 313 s),
supermonkey (89 MB, 557 decisions, 296 sends), interchange 231523 (17 MB, 215 decisions, 82 sends).

| N | dreadbloon | supermonkey | interchange 231523 |
|---:|---|---|---|
| 2 | 1 upgrade lost (trace end) | nothing lost | nothing lost |
| 3 | + 1 ability lost | nothing lost | nothing lost |
| 4 | same as 3 | nothing lost | nothing lost |
| 5 | same as 3 | nothing lost | not run |
| 6 | + 1 more ability; 5 sends mis-identified | 1 SetTargeting lost | 3 sends mis-identified, 1 SetTargeting lost |
| 10 | 7 sends mis-identified, 1 ability | 3 sends mis-identified, 5 SetTargeting lost | 2 sends lost, 1 mis-identified, 3 SetTargeting lost |

Every surviving action is stamped 0 to N - 1 ticks late (the next kept frame), never early; placements, sells,
upgrades and power uses are never lost before the end of the trace; round starts stay within N - 1 ticks.

The three loss mechanisms:

1. **Trace end.** An action in the last N - 1 ticks of the recording has no frame (dreadbloon: the SuperMonkey
   upgrade in tick 61783, the trace's last tick). Inherent to N > 1 unless the recorder also writes the match's
   final frame.
2. **Ability used within N ticks of its unlock.** The deriver counts an ability use as a shot-count increase of a
   ManuallyFired weapon against the previous frame's count; a weapon first seen with its shot already fired has no
   baseline. Dreadbloon player 1 (Vitality) buys a SuperMonkey, upgrades it to Technological Terror in 36 ticks,
   fires the ability 2 ticks after the tier-4 purchase and sells it 2 ticks later (ticks 61504-61544, tower 65;
   again with tower 66 at 61553, a 5-tick gap). This "buy, fire, sell" line is a real pro pattern, so it matters.
   Lost at N >= 3 (tower 65) and N >= 6 (tower 66).
3. **Fast sends read with a reduced count.** The sent queue's `count` drops when the wave starts spawning;
   `_find_send` matches (bloon, count, interval), so a wave first sampled after that drop becomes `?Pinkx2@0.05`
   (the deriver and the queue scan alike; the queue scan's wave and tick stay right). The fastest send of every
   ruleset is PinkGroup1 (3 Pinks, 0.05 s apart), then YellowGroup1 (0.06 s) (`gd.sends`). `wavewin.py` over 1,385
   sent waves of five traces: the full count is visible for at least 4 consecutive ticks (PinkGroup1 on interchange;
   5 on supermonkey and dreadbloon), every wave stays in the queue at least 7 ticks. So N <= 4 always reads the
   count; N = 5 would already fail on the interchange Pinks.
4. (Not a decision loss, listed for completeness) SetTargeting changes undone within N ticks (a player clicking
   through the modes) collapse to the final mode from N = 6 on; the per-round HoverCollect / CollectAt counts and
   the mirror-only inputs (SetCash, SetLives, HostRoundScheduled, RemoveBloon) degrade at every N > 1, so a
   subsampled trace no longer replays through the simulator. Neither matters for behaviour analysis. The sends'
   `cash_before` (StateScan looks back 7 ticks) is missing on every send at N = 10.

**Answer.** The largest N that loses no placement, upgrade, ability use or send on these traces, timing within N
ticks, is **N = 2** (the one loss is the trace's last tick). **Recommended: N = 4** together with one deriver fix:
a ManuallyFired weapon that first appears on an already tracked tower starts from 0 shots (the ability bought
since the previous frame), which removes mechanism 2; mechanism 3 is safe up to N = 4 by the measured 4-tick
window. A second fix, matching a reduced-count wave by (bloon, interval) when (bloon, count, interval) fails (every
interval is unique per bloon in `gd.sends`), would make sends safe up to the 7-tick queue lifetime. Neither fix is
made on this branch (the brief was to use the deriver, not change it); both need a unit test on a synthetic frame
stream.

Size at N (bytes scale with frames, the metadata is negligible):

| N | frames (dreadbloon) | dreadbloon 648 MB | supermonkey 89 MB | interchange 230913 4.8 GB |
|---:|---:|---:|---:|---:|
| 1 | 123,566 | 648 MB | 89 MB | 4.8 GB |
| 2 | 61,782 | 324 MB | 44 MB | 2.4 GB |
| 4 | 30,890 | 162 MB | 22 MB | 1.2 GB |

The raw trace is deleted after the ingest, so N only bounds the peak disk use and the write rate during a match; the
record kept per match is 0.04-0.85 MB plus an inputs file of 0.3-11 MB. `BTDB_TRACE_ZLEVEL` (default 1) is a second,
independent size knob that was not measured here.

## 3. Arena tier: not in the trace

No field of a trace names the arena (Yellow Stadium, MOAB Pit, BFB Colosseum, ZOMG Superdome, ...):

* header: `format, version 6, game "BTDB-Steam 6.24", uuid` (the game binary's UUID, the same in every trace),
  `pid, unix_time, slide, every, frame_semantics, match {index, local_slot, spectating, live_online}`;
* `match` record: slots, spectating, `online_flag`, screen size, rectangles, controller vtables;
* `setup` record (per slot): `side, game_mode` (0 Assault, 2 Arena), `game_type` (0 in all seven), `difficulty`
  (1 = Medium in all seven), map, rules, towers, powers. The rules name game-mode files, not rooms:
  `Default, Difficulty/Medium, Modes/Arena|Assault, Modes/FreePowerups` plus `Modes/BoostsOnly` (baggage_claim,
  supermonkey), `Modes/PlayWithFire` (interchange 230913), `Modes/Tournament` (both dreadbloon: a tournament
  match), `Modes/Speed + Modes/Bananza + Modes/Private` (offside: a private match);
* `players` record (v7): the two names only.

The arena rooms are server data (binary strings `battle_arena_rules.json`, "No Arena rooms available.", "Pay %i
medallions, winner gets %i medallions", `CRoomDataList` with `RoomInfo_Cost` / `RoomInfo_Pay`); the extracted assets
hold no arena names (`Modes/Arena.mode` sets the medallion rewards to 0: the stake comes from the room).

**Cheapest source: one more read of the struct the recorder already reads.** The replay's `SMatchMetadata` (the
copy at `SGameScreenPacket + 0xaf8`, where the v7 recorder reads the player names at `+0x160`) has the room. The
JSON constructor `SMatchMetadata::SMatchMetadata(json_spirit::mObject)` @0x100179014 reads, with
`JSON_PropertyReader::ReadIfExists`:

| JSON key | field | evidence |
|---|---|---|
| `match_game_mode_string` | std::string at +0x18 | `r14 = this + 0x18` (0x10017902e), read at 0x10017923e |
| `match_room_crc` | u64 at +0x80 | `lea rsi, [r13 + 0x80]` 0x10017926b, `ReadIfExists<unsigned long long>` |
| `match_room_name` | std::string at +0x68 | `[rbp-0xe8] = this + 0x68` (0x10017904c), read at 0x1001792bc |
| `match_room_icon` | std::string at +0x88 | `[rbp-0xe0] = this + 0x88` (0x100179067), read at 0x1001792fb |
| `starting_round` / `starting_money` | +0x60 / +0x64 | as in `docs/ground_truth/REPLAY_FORMAT.md` |

So recorder v8 can write `room_name` / `room_crc` / `room_icon` from `packet + 0xaf8 + 0x68 / 0x80 / 0x88` next to
the names (gen_layout EVIDENCE rows for the three offsets, a `players`-like record or two more strings in it). Not
verified: that Battles TV replays fill these keys (`ReadIfExists` makes them optional) and what the room names look
like; one armed recording with the field logged settles both. Fallback without a recorder change: the Battles TV
card's arena badge on the list screenshot the script already takes before each replay.

## 4. Dedupe: one match recorded twice

The two dreadbloon traces are the same replay (TheBigSensei vs Vitality) watched twice, but not byte-identical
recordings: the mirror's message timing moves events by a few ticks (most send ticks differ by 1-3, round starts by up
to 2), and the second recording misses the last placement and a few final-round upgrades and ability uses (2,717 vs
2,708 decisions, 221 vs 220 placements). A fingerprint would not match, so `dataset_tables.duplicates(recs)` compares
with tolerances:

* same `match_signature` (map, mode, ruleset, player names and loadouts by slot), both records `kind battles_tv`
  (a replay can be watched twice, a played match is recorded once) and every player named (recorder v7 traces;
  unnamed records are never folded);
* first and last recorded tick within `DUP_TICK_TOL = 600` ticks;
* the timing-free multiset of (player, placement tower + position / upgrade tower + path + tier / send bloonset +
  camo + regen) shares at least `DUP_MIN_OVERLAP = 0.95` of the larger one (the two dreadbloon records: 0.9978).

The earliest recording by the header's `unix_time` is kept; later ones stay in `matches.jsonl` but `build_tables`
skips them and lists them under `duplicates` (`TABLES_VERSION` 3); `loo_fit` skips them too (a held-out match's twin
would otherwise train its own fold); `coverage` reports them; the build and `--check` print them. On the current
dataset: `{btdb_20261027_230343_dreadbloon_Assault_m1: btdb_20261027_152830_dreadbloon_Assault_m1}`, nothing else.
Tests: `tests/trace/test_dataset_tables.py::test_duplicates_*` on synthetic records (ticks shifted, one placement
missing, the later recording first in the list; different players / map / span; unnamed and private records).
`test_rank_filter_drops_the_unranked_player_and_unranked_matches` built two identical named Battles TV records as
two matches; its second record now gets another opponent name.

## 5. Open questions

1. Recorder: N = 4 (with the ability-baseline deriver fix) or N = 2 (no deriver change)? Both deriver fixes of
   section 2 are small; who owns `bloonsim/trace/inputs.py` for them?
2. Recorder v8 room fields (section 3): approve the `packet + 0xaf8 + 0x68 / 0x80 / 0x88` read and one armed
   recording to see what Battles TV fills in? Until then the arena is unknown for every recorded match.
3. Attribution: should `session_log_paths` read `screen_calibration/btv/script/*.jsonl`, and should the script log
   the card's row text (names, map, badge) per replay? Today every record is `no_entry`, so the pro tables are empty.
4. The recorder writes no final frame when N > 1: should it force a frame at the match end (game-over flag) so the
   last N - 1 ticks are not lost?
5. Offside 230748 is a private match (`Modes/Private`) with an idle player 0 named "Player" (1 placement, 3
   upgrades in 7 rounds): keep such matches out of the study set (a filter on actions per round)?
6. Play With Fire send attribution (section 1, note under the table): fix the deriver / queue scan (sender = the
   field whose cash paid; the self copy arrives without network delay), or keep Play With Fire matches out of the
   send and rush tables until then? The ZOMG-arena rooms' rulesets are unknown (section 3), so it is not known how
   often they are Play With Fire.
7. The dedupe tolerances (600 ticks, 0.95) come from one pair; a replay recorded from a later starting point (joined
   late) would fail the first-tick test. The exact key would be the replay's match id (`CReplay + 0x0`), which the
   recorder does not read today.

## Follow-up 2026-10-28 (data-ingest2)

Branch `data-ingest2`. The two deriver fixes of section 2, the Play With Fire rule of open question 6, and the
recorder room fields of section 3 (v8). Unit tests only plus the offline subsampling check; nothing was recorded.

Scratch scripts (session scratchpad, not committed): `subsample.py` (rewritten: one decode pass, one dataset pipeline
per N on its own thread; a frame is kept when tick % N == 0 with `recorded_every = N`, the nettick records of skipped
frames go to the next kept frame; decisions compared by identity and k-th occurrence, queue sends by (sender, wave
id); the N = 1 run is also compared with the stored record of the old extractor), `dump.py` (per-tick ability weapons
of one field), `sendsuniq.py` (the interval claim), `dis.py` (the `SMatchMetadata` disassembly).

### a. What changed

1. **Ability bought and fired between two frames** (`inputs.derive_actions`, tag `[every-ab]`): a ManuallyFired
   weapon first seen on a tower that was listed in an earlier frame of its field starts from 0 shots, so a shot
   already on it is a `UseAbility`. A tower seen for the first time (a trace that starts mid-match) keeps the old rule
   (no baseline, no use). Tests: `tests/trace/test_subsampled_inputs.py` (fired between two N = 4 frames -> one use
   after the upgrade; first seen unfired -> no use until the count moves; already fired on a new tower -> none).
2. **Reduced-count sends** (`inputs._find_send`, tag `[every-send]`): when no definition has (bloon, quantity ==
   count), the wave matches (bloon, quantity > count, interval within `SEND_INTERVAL_RTOL` = 2 %). The claim holds:
   every interval is unique per bloon in `gd.sends` for the default rules and for Tournament_Assault,
   FreePowerups_BoostsOnly, Arena Default, PlayWithFire and Speed_Bananza (25 sets each, 14 bloons; the closest pair
   of one bloon is Blue 0.1 / 0.33 s, so 2 % never mixes two sets); `test_every_send_interval_is_unique_per_bloon` pins it on the
   loaded game data. The queue scan's `sends[].count` is now the definition's quantity (it was the count first seen).
   Tests: `test_find_send_falls_back_to_bloon_and_interval_when_the_count_dropped`,
   `test_sent_wave_first_seen_spawning_is_derived_with_its_definition`.
3. **Play With Fire** (tag `[pwf]`): the record gets `sends_attributed` (False when a recorded rule is
   `Modes/PlayWithFire[.mode]` or the loaded ruleset has `BloonSpawnSendToSelf`; `dataset.sends_attributed_of`). Such a
   match keeps its `sends` and `SendBloons` as recorded but `dataset_tables` leaves it out of `send_timing`, `rushes`
   (`rush_events` returns none, so `reaction`, `loo_fit`, `humanpos` rush positions and the priors' `rush_size` /
   `held` too), the reaction `baseline_gap`, the eco table's `sends` / `eco_gained` / `send_cost` columns, the
   sequences' `eco_sends` / `sends_by_round` (None) and the priors' `rush_rate` exposure; placements, upgrades,
   abilities, powers, openings and farms stay in. Each group lists `sends_unattributed`. Records without the field
   (extractor 2) are judged by their `rules`. Test: `test_play_with_fire_sends_stay_out_of_send_rush_and_reaction_tables`
   (with and without the field, and pooled with an attributed match). `SCHEMA_VERSION` 3, `EXTRACTOR_VERSION` 3
   (`--check` flags the seven stored records as old: re-ingest them), `TABLES_VERSION` 4. No cash-drop attribution.
4. **Recorder v8, room fields**: `send_players` appends to the `players` record `[u16 len, bytes]` room name
   (`SMatchMetadata` + 0x68), `u64` room crc (+0x80), `[u16 len, bytes]` room icon (+0x88), read from the same
   `CGame + 0xe8 + 0xaf8` copy as the names, and logs `room slot N: '<name>' crc 0x.. icon '<icon>'`
   (`bloonsim.btv.process` kind `room`). Header `"version":8` (`format.VERSION` 8, `SUPPORTED_VERSIONS` 1-8; 7 was
   the additive players record under header 6 and is never a header value). The fixed part of the record is
   unchanged, so the reader reads v6 / v7 traces as before: `decode_record` sets `room_name` "", `room_crc` 0,
   `room_icon` "", `has_room` False when the tail is absent; `Trace.room()` returns None for them, `{name, crc, icon}`
   for v8; `TraceSetup.room` / `describe` (`--info`) and the match record's `room` carry it. Static evidence:
   `gen_layout.py` 16 new rows (`meta.room_*`: the three `ReadIfExists` reads in `SMatchMetadata(json)` @0x100179014
   with their key strings at 0x100b60262 / 71 / 81; `meta.copy_room_*`: `SMatchMetadata::operator=` @0x1004c2768
   copies +0x68, +0x80, +0x88 into the packet), `SMETA_ROOM_NAME / CRC / ICON` in `btdb_layout.h`;
   `build.py --regen`: 469/469 static checks, dylib built with no warning (lldb_checks.py not run: it needs the game).
   Tests: `tests/btv/test_memscreen.py` (`test_v8_room_fields_recorder_and_layout_in_sync`,
   `test_v8_room_round_trip_and_older_records`), `tests/btv/test_process.py`; the version pins of the trace tests
   moved from 6 to 8.
5. **Final frame at match end: not done.** None of the seven traces ends in a game over (every record `ended:
   trace_end`, the frame `over1` / `over2` flags are never set: a Battles TV replay stops at its last tick, the loser
   alive), so a game-over trigger would not have written one frame of them; it was tried and taken out again. A real
   match-end frame needs every skipped tick snapshotted into a side buffer and committed by `end_match`, which runs
   after the game objects changed (unsafe to read then), and the metadata records the snapshot emits into the same
   buffer (type names, classes, setup, players) would have to move out of it first, or a discarded buffer drops them
   for good. Not small, so skipped (mechanism 1 stays: an action in the last N - 1 ticks is lost).

### b. Subsampling after the fixes

Same method as section 2. Lost = in the full run, not in the subsampled one (identity, k-th occurrence);
mis-identified = a `?` bloonset (deriver) or a different bloonset for the same wave (queue scan).

| N | dreadbloon 230343 (648 MB; one pass 279 s for N = 1, 3, 4, 6, 236 s for 1, 2, 5) | supermonkey (89 MB, 29 s) | interchange 231523 (17 MB, 6 s) |
|---:|---|---|---|
| 1 | 2,709 decisions: +1 ability vs the stored record (below) | identical to the stored record | identical to the stored record |
| 2 | 1 upgrade lost (trace end) | not run | not run |
| 3 | 1 upgrade lost (trace end) | not run | not run |
| 4 | 1 ability lost (buy, fire, sell inside 4 ticks), 1 upgrade lost (trace end) | nothing lost | nothing lost |
| 5 | the same ability and upgrade | not run | not run |
| 6 | 1 upgrade lost (trace end) | 1 SetTargeting lost | 1 SetTargeting lost |
| 10 | not run | not run | 2 sends lost (in the queue less than 10 ticks), 3 SetTargeting lost |

No send is mis-identified at any N on the three traces any more (before: dreadbloon 5 at N = 6, interchange 3 at N = 6
and 1 at N = 10, supermonkey 3 at N = 10); the queue scan loses no wave up to N = 6. Stamps stay 0 to N - 1 ticks
late. Placements, upgrades, sells and power uses are lost only at the trace end.

* **N = 1, the extra ability.** Dreadbloon field 0, Monkey Village 1240 (player 0's tower 143): first seen at
  tick 57382 at 0/1, at 57419 at 2/4 with its slot-2 ability weapon already at 1 shot (upgrades and the use arrive on
  the mirror in one tick). The old deriver took that 1 as the baseline and lost the first use; with `[every-ab]` it
  is a use at 57419. Nothing else changed at N = 1 on the three traces (sends identical by wave id).
* **N = 4, the lost ability**, the Technological Terror of section 2 (field 1, SuperMonkey 1511, player 1's tower
  65): tier 4 bought at 61540 (0 shots), fired at 61542, gone at 61544. The fired state is visible in two frames
  (61542, 61543), both off the N = 4 grid; the kept frames 61540 and 61544 show it unfired and sold. No frame
  carries the use, so no deriver rule can recover it. `[every-ab]` recovers it at N = 3 and N = 6 (the frame at
  61542 shows the weapon for the first time, already fired) and at N = 2 (frame 61542), not at N = 4 or 5; the
  second one (tower 1512, 61550 -> 61553) is kept at every N tried (before the fix it was lost from N = 6 on). Whether the shot is caught depends on the grid phase once N exceeds the visible
  window (here 2 ticks).

**Answer.** N = 4 is lossless on supermonkey and interchange 231523, not on dreadbloon 230343: one ability use (a
buy-fire-sell within 4 ticks) and the trace-end upgrade. The sends are now safe to the 7-tick queue lifetime
(N = 6 clean on all three; N = 10 loses waves that never stand in a kept frame). An ability whose fired state lasts
w ticks before a sale is guaranteed only for N <= w (w = 2 in the one case seen): N = 2 loses nothing but the trace
end on dreadbloon (and its frames include every N = 4 frame, which lost nothing on the other two; N = 2 was not run
on them), N = 3 and N = 6 did so on dreadbloon by grid phase, N = 4 and 5 lose that
one buy-fire-sell. Either way the trace end (mechanism 1) remains.

### c. Unverified

* The room fields have never been read from a real replay: the offsets are statically checked (the JSON reader and
  the copy into the packet), but whether Battles TV replay metadata carries `match_room_name` / `crc` / `icon` and
  what the names look like is unknown until the next armed recording (`recorder.log` `room slot` lines, then
  `Trace.room()`). Empty strings / 0 mean the replay did not fill them.
* The v8 dylib was built and statically checked only; lldb_checks.py was not run.
* The seven stored records are extractor 2 (no `sends_attributed`, no `room`, old send counts): the tables read the
  Play With Fire rule from their `rules`, but a re-ingest is needed for the deriver fixes to reach them.

## Follow-up 2026-10-31: the dataset after the overnight harvest

The default build (`tools/build_dataset.py`, no arguments) over `game_data/traces/replays/*.btdbreplay` after the
2026-10-30 watch (`docs/live/BTV_HEADLESS_2026-10-29.md` §8f): 310 replay files + 10 traces -> 320 records, no ingest
error, four duplicates left out of the tables (three replay files of traced matches, one later recording). Groups
(all human players, `tables.json`): Arena/Default 168 matches (2593 rush events, 5729 placements, 336 sequences),
Arena/FreePowerups_BoostsOnly 106 (1557 / 3860 / 212), Arena/PlayWithFire 14, Arena/Speed_Bananza 4, and small
others; Assault 7 matches in 6 rulesets; CardBattle 3, Defense 1. **Pro tables (`pro_tables.json`, rooms
`PRO_ROOM_WORDS`): 285 matches in 7 groups, 31 left out by room** (Ceramic / Lead / MOAB / White / Assault_Custom /
Card Battle / Defense rooms of the earlier plain-harvest runs). Rooms on disk: ZOMG 98, BFB_Club 92, BFB 86,
Current_Tournament 7, Boss_Dreadbloon 1, ZOMG_Club 1. Ingest cost about 1.2 s per replay file.
