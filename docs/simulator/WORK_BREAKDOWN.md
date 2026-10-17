# bloonsim wave 2: work breakdown

> **Historical (marked 2026-10-17).** The wave-2 plan below is finished: WS1-WS8 (and WS9) were merged to main.
> Kept for the record of what each workstream owned. Current plan: `docs/ROADMAP.md`.

Read first:
- `ARCHITECTURE.md` in this folder.
- `docs/simulator/engine_semantics.md` ("ES"). It is the source for engine behaviour and wins over research. It is on the engine-RE branch until merged.

The skeleton in `bloonsim/` fixes every module, type and signature listed here. Each file's docstring names its owner (`[WSn]`) and the ES/research sections it implements.

## 0. Rules for every wave-2 agent

1. **File ownership.**
   - Edit only your workstream's files plus `tests/<your folder>/`.
   - WS0 contract files may only be **appended to**: new fields with defaults, enum members, constants. Tag each addition `# [WSn]`.
   - Changes to other workstreams' files go into your PR description as proposed patches.
2. **Keep the skeleton's public signatures.** You may add optional keyword parameters.
3. **No invented behaviour.** Numbers come from `GameData`, `constants.py` (ES-confirmed) or `unknowns.py`.
   - Anything ES or research marks UNKNOWN or INFERRED-and-contested gets an `UnknownsConfig` knob (fallback + reference).
   - A value needing lldb confirmation goes into `constants.PROVISIONAL`.
4. **Engine exactness.**
   - Follow the ES tick order and container orders.
   - float32 for timers, positions, health and distances (`bloonsim.f32` or float32 numpy); float64 for cash, income and the clock.
   - dt = `constants.DT`.
5. **Determinism** (`ARCHITECTURE.md` §6): no `random`/`time`/`hash()`, no set iteration, ids from `ctx.new_id()`. Engine RNGs live in the state; non-reproducible inputs come from named streams.
6. **State is plain data** (`tests/test_smoke.py` checks it).
7. **Tests.**
   - Unit tests go in `tests/<ws>/`. They use the `gd` / `game_data_root` fixtures, which skip when the data is absent.
   - Research or ES number checks: `@pytest.mark.conformance`.
   - Values that depend on a knob or a PROVISIONAL constant: `@pytest.mark.pending` + `xfail(strict=True)`, naming it.
   - Run with `"/Users/alex/Documents/Programming Projects/bloonsBot/.venv/bin/python" -m pytest tests -q`.
   - In a worktree-isolated agent session, the equivalent is a scratchpad runner run with `python3 -I`: it adds the venv's site-packages to `sys.path` and calls `pytest.main`.
8. **Branches.** One per workstream, `sim/ws<N>-<name>`. Merge in the order of §4, and keep `tests/test_smoke.py` green.

## 1. Workstreams at a glance

| WS | Name | Owns | Needs (to merge) |
|---|---|---|---|
| WS1 | Data layer | `bloonsim/data/*` | nothing |
| WS2 | Bloons, paths, rounds, spawning | `engine/paths.py`, `engine/bloons.py`, `engine/spawning.py`, `engine/freeplay.py`, `match/rounds.py` | WS1 |
| WS3 | Towers, weapons, projectiles, damage | `engine/towers.py`, `engine/weapons.py`, `engine/targeting.py`, `engine/projectiles.py`, `engine/damage.py`, `engine/placement.py`, `engine/tasks/__init__.py`, `engine/tasks/core.py` | WS1, WS2 (bloon API) |
| WS4 | Special towers, abilities, buffs, powers | `engine/status.py`, `engine/modifiers.py`, `engine/abilities.py`, `engine/subtowers.py`, `engine/collectables.py`, `engine/tasks/special.py`, `engine/tasks/powers.py`, `match/powers.py` | WS1, WS3, WS5 |
| WS5 | Match, economy, sends, network, player API | `match/network.py`, `match/economy.py`, `match/sends.py`, `match/match.py`, `match/observation.py` (builder), `match/snapshot.py`, `match/scenario.py`, `match/parallel.py`, `match/runner.py`, `bloonsim/__main__.py`, `players/replay.py` | WS1; WS2 for rounds; WS3 for tower actions |
| WS6 | pygame human UI | `bloonsim/ui/*` | WS5 |
| WS7 | Scripted AI + bot adapter | `players/scripted.py`, `players/bot_adapter.py` | WS5, WS3, WS4 |
| WS8 | Conformance suite | `tests/conformance/*`, `tools/conformance_report.py` (new) | continuous |

WS0 (this wave) owns:
- `constants.py`, `unknowns.py`, `rng.py`, `f32.py`;
- `engine/state.py`, `engine/phases.py`;
- `match/config.py`, `match/state.py`, `match/actions.py`, `match/events.py`, and the types in `match/observation.py`;
- `players/base.py`, `players/idle.py`;
- `tests/conftest.py`, `tests/test_smoke.py`;
- `pyproject.toml`.

After wave 1, WS8 maintains `test_smoke.py`, and the engine-RE agent or WS8 updates `constants.py`/`unknowns.py` defaults when lldb checks land (§5).

---

## 2. Workstream details and acceptance tests

Tick numbers below were computed with float32 accumulation of `DT` under the ES model; `tests/test_smoke.py::test_float32_tick_boundaries` pins a few. ES gives some expectations as round numbers (e.g. "tick 900"); where float32 gives a different tick, the float32 value is what the model implies. Each such case stays `pending` until the matching ES dynamic check (§5) confirms it.

### WS1: Data layer

**Scope.**
- `jsonc`; mode/ruleset layering (`RulesInfo` filled from field metadata; `RoundFiles` appended);
- bloons, sends, rounds, towers/upgrades/weapons (`TaskSpec` trees), powers;
- maps (paths, links incl. teleport flag 0x4, routes, spawn patterns, masks);
- the mask placement test (faithful port of `tools/decode_mask.py`);
- **incremental upgrade application in purchase order** (`resolve_tower(type, seq)`), plus the research `rebuild_model` for diffing;
- `GameData` with memoization and fingerprint.

**Acceptance.**
- **Rules** for `(Assault, FreePowerups_BoostsOnly)`:
  - `files` = `Default/Default.mode, Difficulty/Medium.mode, Modes/Assault.mode, Modes/FreePowerups.mode, Modes/BoostsOnly.mode`.
  - Economy: `start_cash` 650, `start_lives` 150, `give_cash_amount` 250, `give_cash_timer` 6.0, `min_give_cash_amount` 0, `max_give_cash_amount` −1, `sell_price_modifier` 0.8.
  - Rounds: `initial_round_delay` 6, `pause_between_rounds` true, `bloon_spawn_time_mul` 0.666666.
  - Sends: `bloon_unlock_round_offset` 2, camo 12/2.2, regen 8/1.8.
  - Powers: `power_energy_cost` 0, `power_global_cooldown` 0.0 (source BoostsOnly.mode), `maximum_powers` 3; `forced_powers` = (TowerPower_Boost, BloonPower_Boost, TrackPower_RedHotSpikes); `banned_powers` = ().
  - `target_round` 43 and `speed_modifier` 0.05, each sourced from `Difficulty/Medium.mode`.
- **JSON:** every JSON-format file under `game_data/Assets/JSON` parses (0 failures). A `"//"` inside a string survives.
- **Bloons** (14, `TestBloon` excluded):
  - RBE: Red 1, Blue 2, Green 3, Yellow 4, Pink 5, Black 11, White 11, Lead 23, Zebra 23, Rainbow 47, Ceramic 104, MOAB 616, BFB 3164, ZOMG 16656. The recursion equals the file value.
  - HP: Ceramic 10, MOAB 200, BFB 700, ZOMG 4000.
  - HitAddon: MOAB 45, BFB/ZOMG 65, others 0. `Radius` defaults to `Scale × 13` when absent.
  - `bloon_order` follows the type flags Red..ZOMG.
- **Sends** (25, menu order from RedGroup1 to ZOMGGroup1):
  - RedGroup1: Red ×8, 0.1 s, $25, +1, unlock 2.
  - BlueGroup1: $42, +1.7, unlock 4.
  - CeramicGroup1: $450, −5, unlock 18.
  - ZOMGGroup1: $10000, −450, unlock 24.
- **Rounds** (indices 0..43):
  - base RBE: r1 20, r14 545, r22 1198, r40 45648, r43 16656; the sum over 1..43 = 277593;
  - spawn windows: r1 11.675, r23 52.667, r43 0.0667.
- **Towers:**
  - DartMonkey: base 200, circle r 8, range 100, `nominal_interval` 0.95.
  - BananaFarm: base 1100, rect 39.9.
  - 21 legal combos per player tower.
  - Combo costs: BananaFarm 0/3 = 7650, 4/0 = 18700.
- **Incremental resolution:**
  - DartMonkey `(0,)` range 125; `(0,0,0)` slot 0 = `SpikeOPult.weapon`, pierce 50.
  - BananaFarm `(0,0)` MaxShots 7; `(0,0,0,0)` MaxShots 6 with MoneyRange 600; `(1,1)` MoneyMultiplier 1.5 and Duration 25.
  - **Diff report:** for every tower, every legal combo and every purchase order, diff `resolve_tower` against `rebuild_model` and against the research tables, and commit the list.
    - Known case to explain: BananaFarm 2/3 bank deposits. The wiki and rebuild model give 63, but buying More Bananas/Plantation before Monkey Bank finds no slot 1 under the incremental model. Check whether the upgrade data re-applies those ops conditionally. If not, the result goes to the ES dynamic check #29 list. Do not fudge it.
- **Powers:** 65 usable. TowerPower_Boost: count 3, max 30, min 15. BloonPower_Boost: min 10. RHS cooldowns 0/0. `has_initial_cooldown` is False only for Shield.
- **Maps:**
  - 66 maps; all 132 masks decode.
  - park left: spawn nodes (0, 1), send path 1, natural route length 1044.7 ± 0.1, sent 1046 ± 0.1.
  - `bloon_send_path`: interchange 9, shapes 6.
- **Placement** (park left):
  - Buccaneer (215, 170) allowed, DartMonkey (208, 20) rejected, RoadSpikes (208, 20) allowed.
  - Agrees with `tools/decode_mask.py` on a 4-px grid for park, hydro_dam and shipwreck.
- **Meta:** the fingerprint is stable, and `GameData.digest()` is unchanged after resolving everything.

### WS2: Bloons, paths, rounds, spawning

**Scope.**
- `RuntimeRoute`.
- `BloonTable` in vector order with stable compaction.
- The BLOONS phase:
  - spawn-modifier upkeep, then per bloon: leak check → status seam + speed + float32 Euler move (ZOMG floor, late-freeplay ramp) → pop if marked / regrow;
  - children appended with spacing and hit-memory inheritance;
  - overkill rules (MultiLayer / RBEDamage);
  - regrow at 3.0 s;
  - the Freeplay status;
  - the grid rebuild hook.
- `add_bloon` (spawn modifiers, sent half HP, natural list, pattern rotation incl. sends).
- Natural waves and the sent queue (head only; `(k+1)·Interval`).
- Round flow: start timers, start on both fields, per-field completion, host scheduling.
- The freeplay generator.

**Acceptance.**
- **Speed:**
  - `bloon_speed(Red, r)` = float32 of 70 × (1 + max(1, 1+(r−31)·0.2) × `rules.speed_modifier`): 73.5 at r ≤ 31 (pending on §14.1 of the architecture).
  - `late_speed_factor(102)` = 1.0 and `late_speed_factor(120)` ≈ 2.009 (35/115 × 6.6).
  - A ZOMG slowed to ×0.25 still moves at 0.5 × base.
- **HP:**
  - MOAB at r40 = 920; ZOMG at r43 = 23200.
  - Sent MOAB at r20 = 100. The 4 MOAB children of a sent BFB at r20 have 200 HP each (children never pass through `Add`).
  - A Freeplay Ceramic (r44+) has HP 38 and pops into one Rainbow.
- **Pop timing:** a bloon damaged to ≤ 0 in tick N still exists in N (marked). In N+1 it moves once, then pops. Its children don't move in N+1. A marked bloon at the path end in N+1 leaks (lives −RBE).
- **Children:** Ceramic → 2 Rainbows at {d−s, d}; MOAB → 4 Ceramics at {d−2s, d−s, d, d+s} (s from `child_spacing_px`, `pending`). A Once projectile that hit the parent cannot hit its children.
- **Regrow:**
  - A regrow Yellow spawned as Yellow and damaged to Green regrows after 181 ticks (3.0 s float32).
  - Glued, it takes twice as long; frozen, it pauses.
  - It never goes above the spawned type.
- **Natural waves:** round 1 bloon i spawns at the first tick where the float32 wave timer reaches `i × 0.58375` (±1 tick against the float32 reference). Round 43 has a single ZOMG.
- **Sent waves:**
  - RedGroup1 becomes head on the tick after it is enqueued. Bloon k spawns at about (k+1) × 0.1 s (first at 0.2 s, last at 0.9 s), each rounded up to a tick.
  - The next queued wave becomes head on the tick after the last spawn.
  - The 6th enqueue fails.
  - Sends never use `BloonSpawnTimeMul`.
- **Round flow:**
  - Round 1 starts on tick 360.
  - Idle vs idle on park, latency 0: each field completes round 1 on the tick its last natural red leaks (T). The host's +4.5 s timer and the guest's message (arriving at T + 1 tick, +4.0 s) race, so round 2 starts about 4.0 s + 1 tick after T.
  - With a tower that clears the round on the host only, the round starts at hostDone + 4.5, or at the fail-safe `start + window + 10 + r`.
  - Sent bloons and children never hold a round open.
- **Leaks:**
  - Idle vs idle: lives 150 → 130 after round 1.
  - Both players run out of lives in round 4 (cumulative RBE 105 through round 3, 190 through round 4) → `both_dead`.
- **Freeplay:**
  - Group counts: r44 3, r53 5, r73 9.
  - `type_weights(1)` = (22, 23, 24, 24) with ZOMG 7.
  - Counts: Rainbow r44 = 44.
  - The same round seed gives the same round on both fields.

### WS3: Towers, weapons, projectiles, damage

**Scope.**
- `TowerState` lifecycle with purchase-order upgrades (swapped slot → new idle weapon), tower RNG (clock seed, upgrade step, round-start reseed via `reseed_all_towers`), placement.
- The targeting modes of ES §4: range + HitAddon, First/Last/Close/Strong/Arc, global modes, camo, spotting, grid scan order.
- The weapon state machine (ES §6.1) with float32 timers and modifier re-evaluation each tick, FiresWeaponsInSequence semantics, farm round-start cooldown.
- Projectiles as live tasks: collide-then-move, swept test, Once/Continual memory, pierce rules, the movement types, spread from the tower RNG.
- `ApplyDamage`.
- The task registries and the TASKS phase (the generic loop is already done).

**Acceptance.**
- **Attack intervals in ticks:**
  - Dart 0/0 **58** (46 cooldown + 12 wind-up); Sniper 0/0 **110**; GlueGunner 0/0 **61**.
  - The first shot of a newly placed idle Dart comes 12 ticks after it acquires a target.
- **Projectile timing:** a dart fired in tick N first tests collision in N+1 at its spawn point. A bloon hit in N+1 pops in N+2.
- **Pierce:**
  - An Explosive bomb hitting a Black bloon spends 1 pierce and does no damage.
  - A Piercing dart hitting a Lead sets its pierce to 0.
  - A Spike-O-Pult ball damages at most 50 distinct bloons.
  - A Once projectile never hits the same bloon or its descendants twice.
- **Targeting:**
  - First picks the least `pathLength − distance` (ties → higher file RBE).
  - Strong ranks a damaged Ceramic (HP 1) above a full Rainbow.
  - A MOAB 140 units from a range-100 Dart is in range (100 + 45 ≥ 140).
- **Camo:** Dart 0/0 ignores camo; DartMonkey `(0,0)` (Enhanced Eyesight) targets it.
- **Upgrade effects:**
  - Buying an upgrade advances `rng_state` one MINSTD step.
  - Swapping in Spike-O-Pult leaves that slot IDLE (ready).
- **RNG reseed:** after a round start the tower states are 16807, 282475249, … in global order (host first).
- **Placement and sell:**
  - Two Darts with centres 16.0 apart: allowed; 15.9 apart: rejected.
  - Sell Dart (paid 200) → 160.
- **Robustness:** an unknown task type or live kind emits one `UNIMPLEMENTED` event and doesn't crash.

### WS4: Special towers, abilities, buffs, powers

**Scope.**
- Statuses (ES §5.7: one per type, ascending bit, override rule, freeze adds Piercing immunity, glue/DoT/napalm ticks, CrippleMOAB/StrongGlue rules, inheritance on pop).
- The modifier stack (levels, insertion order, multiplicative; village per-stat first-aura-wins; timed modifiers as live tasks counting real time).
- Abilities (AbilityCooldown only; frozen between rounds).
- Aircraft/sub-towers (ES §6.3).
- Collectables and the bank (ES §6.4).
- Power trackers / PROFILE / activation (ES §9).

Boosts Only first: Tower Boost, Bloon Boost, Red Hot Spikes, Banana Farm (incl. bank), Monkey Village, Bloonchipper. Then the rest of the 22 towers.

**Acceptance.**
- **Power trackers:**
  - Tower Boost and Bloon Boost are first ready on tick **901** (15 s initial elapsed; ES expects ~900, lldb #13).
  - The cooldown after a use is 30 s raw (`PowerCooldownMultiplier` unused).
  - RHS is ready on tick 0.
  - The 4th use → `POWER_NO_USES`.
  - Tower Boost and Bloon Boost can both activate on the same tick (global cooldown 0).
- **Tower Boost:**
  - A Dart 0/0 attacks every **33** ticks (26 + 7) while boosted.
  - A cooldown already running when the boost starts is shortened at once.
  - The boost ends after 721 ticks.
  - A Dart placed during the window keeps 58.
  - A projectile fired before the boost keeps its snapshot.
- **Bloon Boost:**
  - It reaches the opponent's field one latency after the cast.
  - A sent bloon spawning 10 s into the window gets a ×1.2 speed status for the remaining ~2 s.
  - Bloons already on track are unaffected, and when the send was bought is irrelevant.
  - A natural bloon is never affected (PlayerSent only).
- **Red Hot Spikes:**
  - Accepted only on PATH pixels: park left (208, 20) yes.
  - 25 reds → 20 pop and 5 pass.
  - A pile with pierce left survives round changes.
  - A Ceramic sitting on the pile for k ticks consumes k pierce (Continual).
- **Banana Farm:**
  - The two shots per round land at about window/2 and window after the round start, plus wind-up.
  - Each bunch is worth $60 (`trunc(lerp([60,60], u))`); a collected bunch pays $60, or $90 with Valuable Bananas.
  - An uncollected bunch vanishes after 15 s.
- **Bank:**
  - 0/3 deposits $675 per round into the balance.
  - At **this field's** round completion: income +30, interest ×1.1 (cap 5000; order per knob).
  - `WithdrawBank` moves the balance to cash.
- **Village:** two villages giving the same stat don't stack.
- **Statuses:** MOAB-class ignore Glue/Stun; White/Zebra ignore Ice; re-applying glue without `AllowTimeRemainingOverride` is discarded.

### WS5: Match, economy, sends, network, player API

**Scope.**
- `Match` (step = PRE, then per-slot phases, then POST; `ctx.slot`).
- Action application.
- The network model: post/deliver with latency; the 2 s net tick feeding `synced_opponent_*`.
- Income (float32 timer, float64 cash); lives/game over; send buying.
- The observation builder, including the `NET_SYNCED` visibility.
- Snapshot, scenario, parallel; runner/pacer (≤ 6 ticks per frame at 1×); CLI; replays.

**Acceptance.**
- **Start and income:**
  - Start: $650 / 250 income / 150 lives.
  - Income pays on ticks 360, 720, …: cash = 900 after tick 360, and 3150 after tick 3600 with no actions.
- **Sends:**
  - `SendBloons("RedGroup1")` in round 1 → `SEND_LOCKED`.
  - In round 2: cash −25 and income 251 on the purchase tick. With latency 0 the wave enters the opponent's queue on the next tick; with latency 0.25 s it enters 15–16 ticks later.
  - BlueGroup1 with camo in round 12 costs 92.4. In round 11 → `MODIFIER_LOCKED`.
  - A 6th send while 5 are queued or in flight → `QUEUE_FULL`.
  - 5× MOABGroup1 from income 250 clamps income to 0.
- **Network view:** `players[1].synced_opponent_cash` equals player 0's cash as of the last 2 s net tick.
- **Determinism:**
  - Two runs with equal config and action log give equal digests every 60 ticks.
  - A fork at tick N stepped 600 ticks alongside the original gives equal digests.
- **Observations:** `opponent.cash` is None by default and equals the synced value under `NET_SYNCED`. An Observation is immune to later steps.
- **Pacing:** `RealtimePacer(speed=1)` gives ≤ 6 ticks per frame, and a 0.25 s frame yields 6 ticks (the excess is dropped). Speeds 1 and 8 reach the same digest at the same tick.
- **Parallel:** `run_what_ifs(workers=2)` equals `workers=0`.
- **Replay:** a replay reproduces every digest.

### WS6: pygame human UI

**Scope.**
- App loop with `RealtimePacer` (1× mimics the game; 2×/4×/8× and pause are sim-only).
- `ScreenTransform` (two fields side by side).
- Rendering from the human's Observation only.
- HUD: shop, upgrade panel (purchase order matters), send menu with camo/regrow, power buttons on hotkeys 5/6/7, income and round timers.
- `HumanPlayer` input incl. hover-to-collect bananas.
- Replay recording.
- **Art:** extract textures read-only with `tools/extract_jet.py` into git-ignored `assets_local/`; decode the sprite JSON (format UNKNOWN until inspected); fall back to shapes.

**Acceptance.**
- Manual: `python -m bloonsim.ui --map park --opponent idle` works end to end (place, upgrade, sell, send, boosts, speed).
- Automated with `SDL_VIDEODRIVER=dummy`:
  - one frame renders for all 66 maps;
  - the `ScreenTransform` round trip holds within ±0.5 px;
  - synthetic clicks produce exactly the expected Actions;
  - `ui/render.py` and `ui/hud.py` don't import `bloonsim.match.state`.
- A recorded session replays to the same digest.

### WS7: Baseline scripted AI and bot adapter

**Scope.**
- `ScriptedPlayer`: data-driven build order (purchase order explicit), eco policy, rush schedule, boost use, banana collection. It uses only its Observation.
- `BotPlayer` / `BotEnv` / `SimBackend`.

**Acceptance.**
- Scripted vs idle on park, seed 1: scripted wins and idle dies in round 4.
- Scripted vs scripted on park, the_rift, offside, shipwreck and hydro_dam: ≥ 30 rounds, deterministic, < 1% rejected actions, and no access to `MatchState`.
- `BotEnv` runs a full match.
- `SimBackend.run` on 100 jobs equals the serial results.

### WS8: Conformance suite

**Scope.** `tests/conformance/`:
- rules, bloons, sends, rounds;
- towers (incremental resolution + diff report);
- **engine timing** (the ES tick numbers in this file);
- economy, Boosts Only powers, round flow, network latency;
- determinism, GameData read-only;
- the registries (PROVISIONAL only shrinks; every `UnknownsConfig` field has a reference comment);
- performance (`slow`);
- golden digests for 3 scripted matches.

Also `tools/conformance_report.py`: per tower × purchase sequence, the `UNIMPLEMENTED` task types and the `UNKNOWN_FALLBACK` knobs hit.

**Acceptance.**
- Every number in §2 has a test.
- Every pending test names its knob or constant and is `xfail(strict=True)`.
- The suite runs in < 60 s without `slow`.

---

## 3. Seams (cross-workstream calls with wave-1 defaults)

| Seam | Owner | Wave-1 default | Used by |
|---|---|---|---|
| `engine.status.tick_statuses(side, gd, ctx, row) -> StatusTick` | WS4 | `NO_EFFECT` when the bloon has no statuses | WS2 (BLOONS phase, per bloon) |
| `engine.status.regrow_rate(side, row)` | WS4 | 1.0 when no statuses | WS2 (regrow) |
| `engine.status.on_pop(side, parent_id, child_ids)` | WS4 | no-op when the parent had no statuses | WS2 (pops) |
| `engine.modifiers.effective_value` / `has_flag` / `recombine_if_dirty` / `price_multiplier` | WS4 | identity / `base` / clear flag / 1.0 for towers without modifiers or auras | WS3, WS5 |
| `engine.subtowers.process_aircraft` | WS4 | no-op without aircraft | match loop |
| `match.powers.process_profile` | WS4 | trackers advance with raw MaxCooldown, clock advances, lock counts down | match loop |
| `match.economy.lose_lives` | WS5 | subtract, `game_over` at ≤ 0, `LIVES_LOST` | WS2 (leaks) |
| `engine.tasks.process_live_tasks` / `clean_targets` / `run_task` / registries | WS3 | complete (generic loop, pending append, dead-task drop, `UNIMPLEMENTED` reporting) | everyone |
| `engine.bloons.add_bloon` / `mark_damage` / `remove_bloon` | WS2 | NotImplemented: WS3 uses a minimal fake until WS2 merges | WS3, WS4 |
| `engine.spawning.enqueue_sent_wave` | WS2 | NotImplemented | WS5 (network delivery) |
| `engine.towers.create_tower` / `apply_upgrade` / `reseed_all_towers` | WS3 | NotImplemented | WS5, WS2 (round start), scenario |
| `match.economy.add_cash` / `spend` / `update_income` | WS5 | NotImplemented | WS4 |
| `match.network.post` | WS5 | NotImplemented | WS2 (round messages), WS4 (Bloon Boost), WS5 |

## 4. Merge order and milestones

Every workstream starts on day 1 against fixtures and seams. Merges happen in this order, each leaving `pytest -q` green:

1. **WS1 data**. **M1:** `load_game_data()` loads everything, and the incremental-vs-rebuild diff report is committed.
2. **WS2 bloons/rounds**. **M2 "naked rounds":** natural rounds spawn, move and leak on both fields with ES timing; round completion and scheduling work.
3. **WS5 match/economy/network**. **M3:** idle vs idle runs to `both_dead` in round 4. Income, sends with latency, observations, clone and digest all work.
4. **WS3 towers**. **M4:** a Dart/Tack/Bomb defence holds early rounds with the ES weapon timing.
5. **WS4 special/powers**. **M5:** a full Boosts Only match (three powers, farms and bank, village).
6. **WS7 scripted AI + bot adapter**. **M6:** the headless league runs.
7. **WS6 UI**. **M7:** a human plays the scripted AI or the bot in a window.
8. **WS8 conformance**. It lands tests continuously, skipping them by fixture until the owner merges. The final merge is green except strict `pending` xfails.

## 5. Follow-up from engine RE (dynamic confirmation)

ES lists 32 lldb checks that need the user's approval and a live game. When results arrive, one PR (by the engine-RE agent or WS8):
- updates `constants.py` (and removes entries from `PROVISIONAL`);
- updates the `UnknownsConfig` defaults the checks settle;
- removes the matching `pending` markers.

Checks most relevant to wave 2:
- #13 first boost tick (900 vs 901 float32);
- #10 weapon intervals;
- #20 child spacing;
- #25 grid cell size;
- #29 banana timing and value, and the farm placed between rounds;
- #30 RHS seed;
- #8 reseed order and the host slot.

## 6. Open questions that affect the split

1. **`SpeedModifier`** 0.05 vs 0 (ARCHITECTURE §14.1): it affects every movement timing test.
2. **Incremental vs rebuild resolution:** the WS1 diff report may show wiki-confirmed numbers that the incremental model cannot reproduce (e.g. the bank 2/3 = 63 deposits). Each such case goes back to the engine-RE agent.
3. **Network latency** for training: 0 by default. The bot's analyzers should sweep it, because sends and Bloon Boost land one latency late.
4. **Art location and format:** WS6 investigates read-only.
5. **Opponent visibility in the HUD:** `VisibilityConfig` defaults stay conservative.
