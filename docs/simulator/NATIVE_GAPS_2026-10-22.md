# Native engine gaps: every tower tier the C++ engine refuses, the two live failures, the port plan (2026-10-22)

Branch `sim-native-gaps` off main `dd47972` (`_cfull` ABI 17, built once here with `tools/build_core.py --only full`).
Analysis only; no engine change. Companion to `docs/simulator/PERFORMANCE.md` §9.11 (coverage sweep), §9.14 (the
"refused on purpose" decision of 2026-10-19) and `docs/simulator/C8_C9_PLAN_2026-10-19.md` §C8-5 / §C8-6 (the designs
on file). This document supersedes the "why not now" of §9.14: a recorded human line now reaches both refused towers.

## 0. Verdict in six lines

1. **2002 (type, purchase order) pairs, 1895 accepted, 107 refused**, two towers only: **Cobra 2/x+ and x/2+ (86
   orders, 16 of 21 combos)** and **Heli Pilot x/4 (21 orders, 3 combos)**. Every other loadout tower is 91 / 91, as
   is every sub-tower, launched plane and the Ace plane. Four unported task kinds: `BloonAdjustment`, `BoostReducer`,
   `PlayerDamage` (Cobra, tower weapons), `ChangeSubtaskEnabled` (Heli x/4, the aircraft's ability weapon); behind
   them `Collectable.LivesRange` (both) and the x/4 Cobra's `TransferGame` (a report, like `RedeployTower`).
2. **The 20 live failures are one cause**: the Heli x/4 Support Chinook on *our own* board. Swamp: the recorded slot-0
   human buys, uses and sells a 0/4 Heli **43 times** between t3556 and t8769 (2,499 of 33,626 ticks with one on the
   board); 18 thinks forked inside a window and died at the first tick (`spec: HeliPilot(1, 1, 1, 1) aircraft:
   task:ChangeSubtaskEnabled`). The two `action: UpgradeTower` failures (swamp t3515, mine t20681) are **our own fork
   reactions upgrading our Heli to x/4** (the only refusable upgrade on either board), not an opponent tower.
3. Against a Chinook-farming or Cobra opponent the same thing happens on *their* board, every think, with no window.
4. **Port both** (the designs of C8-5 / C8-6 stand; ~5 agent-days in three sequential C++ branches + tests), because
   nothing cheaper is exact: the Cobra's effects are player-level (opponent spawns, power cooldowns, lives) and the
   Chinook is on the human meta's board.
5. **Live mitigation: no Python fallback in the pool.** A Python tick is 180-250x slower than native here (§5): a
   think's 64k-110k fork ticks become 2-6 minutes of engine time against a 0.5 s late-stop. A fork on a refused spec
   should cost nothing and the think should report `unsupported` (keep the last verdict), not lose the whole act.
6. Two Python-only guards remove the self-inflicted part today: filter our candidate upgrades through the bridge's
   precheck (`reactions.py`, `counters.py`), and make a `spec` / `action` `ForkPoolError` a soft think error in
   `player._collect` (owned by `c10-forks` part 2, which is editing that file).

## 1. Method (reproducible, seconds)

* Enumeration: for each of the 22 loadout types (`gd.towers` with `legal_combos`, no Plane / Aircraft / Sentry, the
  set `tests/fast/helpers.zoo_towers` uses) and each of `fast._upgrade_sequences` (91 purchase orders of the 21 legal
  combos): `bridge.spec_reason` (the tower spec), `static.compile_spec` + `_attach_aircraft` (the lifecycle reason
  `life.reason` and, for Ace / Heli, `ensure_aircraft_spec`), `bridge._upgrade_refused(prefix, last path)` (the
  1-tick `action` precheck of the UpgradeTower INTO the order), and a **planted single-tower state** per order
  (`match.scenario.build_state`, park, round 1, no waves, `trust_positions`) through `bridge.check_supported`. The
  planted verdict is the one the live fork sees (it walks towers, children aircraft, tasks, flags).
* Traces: `bloonsim.trace.reader.Trace` over `game_data/traces/**` (tower records `type` flag -> `typenames[0]`, `ul0`
  / `ul1`, `removed`); the live logs `w3_lat_{mine,swamp}.jsonl` (`error` field per act) and `w3_dec_*.jsonl.gz`
  (`decision` records: both boards; `vuln` / `kill` fork records: reaction sets).
* Scratch scripts (`ng_enum.py`, `ng_trace.py`, `ng_tasks.py`, `ng_t822.py`, `ng_logs.py`, `ng_thinks.py`,
  `ng_vuln.py`, `ng_board.py` in the session scratchpad) are not committed; `tests/fast/sweep_verdicts.json` already
  pins the compile verdicts (Heli 70 / 91, Cobra 5 / 91, HeliPilotAircraft 70 / 91) and `tests/fast/test_sweep_native.py`
  fails when they move.

## 2. The complete list of refused specs

### 2.1 Per tower type (planted single-tower state, `check_supported`; `spec` = `bridge.spec_reason` alone)

| type | native set | accepted / 91 | spec compiles | UpgradeTower refused (1-tick) | lifecycle reasons left |
|---|---|---|---|---|---|
| BananaFarm, Bloonchipper, BombTower, BoomerangThrower, DartMonkey, DartlingGun, GlueGunner, IceTower, MonkeyAce, MonkeyApprentice, MonkeyBuccaneer, MonkeyEngineer, MonkeySub, MonkeyVillage, MortarTower, NinjaMonkey, SniperMonkey, SpikeFactory, SuperMonkey, TackTower | yes | **91 / 91** | 91 | 0 | none |
| **HeliPilot** | yes | **70 / 91** | 91 (the tower spec compiles; the *aircraft* spec does not) | 21 (x/3 -> x/4) | `AircraftList` kept on the 21 x/4 orders (the aircraft spec failed, so `_attach_aircraft` cannot drop it) |
| **CobraMonkey** | yes | **5 / 91** (`-`, `0`, `1`, `01`, `10`: 0/0, 1/0, 0/1, 1/1) | 5 | 86 | none |

Every type is in `bridge.NATIVE_TOWER_TYPES`; there is no `tower_type` refusal left for a loadout tower. The sweep
table of PERFORMANCE.md §9.11 is otherwise current: Ace 91 / 91 (TimerFire native since package 3), Glue / Sub / Ice
91 / 91 (§9.12), Engineer 91 / 91 (§9.14). Non-loadout types (compile verdicts, `sweep_verdicts.json`): AcePlane
91 / 91, HeliPilotAircraft 70 / 91 (the same 21), the two Engineer sentries 91 / 91, AircraftCarrier / PhoenixPlane /
SupplyDropPlane 1 / 1, MonkeyFarmer 1 / 1; the weapon-less power track objects (Juggerlanche, Lightning Bolts, Shield,
Spike Storm, Glue Storm, Mega Pineapples) compile only inside a power weapon and never enter a Boosts Only match
(C8-7).

### 2.2 By reason class, with the exact reason strings

The reason string names the **first** unported task met in the tree walk (`static._node`, `NODE_COMPILERS` miss ->
`SpecUnsupported("task:<type>")`, `static.py:1126-1128`); a higher tier contains every lower tier's task as well. The
full weapon trees were dumped (`gd.resolved(type, seq)`, `.aircraft` for the Heli) to list everything a port needs.

**Class A: unported task kinds in a tower weapon (Cobra, 86 orders).** Detail strings `CobraMonkey<seq>: task:X`:

| combo(s) | orders | reason string | every unported node in the tree (slot: task, params) |
|---|---|---|---|
| 2/0, 2/1 | 1 + 3 = 4 | `task:BloonAdjustment` | slot 6: `BloonAdjustment` (no keys; CooldownTime 0, fires once at creation and holds `flags["bloon_adjustment"]`) |
| 0/2, 1/2, 2/2 | 1 + 3 + 6 = 10 | `task:PlayerDamage` | slot 5: `PlayerDamage {Amount 2, MinHealth 1}` (TotalAmmo 3, CooldownTime 15) with children `Collectable {LivesRange [2, 2], LimitHealth, Duration 10}` and `Collectable {MoneyRange [50, 50]}` (each with a cosmetic `TextEffect`); 2/x adds slot 6 `BloonAdjustment` |
| 3/0, 3/1, 3/2, 4/0, 4/1, 4/2 | 1 + 4 + 10 + 1 + 5 + 15 = 36 | `task:BoostReducer` | slot 3: `BoostReducer {Boost Tower, Amount 5}`; 4/x adds slot 4: `BoostReducer {Boost BloonRound, Amount 1}`; plus 2/x's `BloonAdjustment`, x/2's `PlayerDamage` |
| 0/3, 1/3, 2/3, 0/4, 1/4, 2/4 | 1 + 4 + 10 + 1 + 5 + 15 = 36 | `task:BoostReducer` | slot 3: `BoostReducer {Boost Bloon, Amount 10}`; x/4 adds slot 7 (ManuallyFired, CooldownTime 15): `AreaOfEffect > [Effect, TransferGame]` (`TransferGame` = `binary_only`: `report_unimplemented`, like `RedeployTower`); plus x/2's `PlayerDamage`, 2/x's `BloonAdjustment` |

Total 4 + 10 + 72 = 86. The CI allowlist (`tests/ci/known_fallbacks.json`) carries these three strings as
`CobraMonkey(*): task:{BloonAdjustment, BoostReducer, PlayerDamage}` plus the `tower_state` follow-ups `tower flags
['bloon_adjustment' / 'boost_reducer' / 'bloon_round_reducer']` (once the Python tick ran the task, the flag keys are
outside `static.NATIVE_TOWER_FLAGS`, `bridge.py:186-188`).

**Class B: unported task kind in a list-aircraft weapon (Heli x/4, 21 orders).** Detail string
`HeliPilot<seq> aircraft: task:ChangeSubtaskEnabled` (`bridge._aircraft_reason`, `bridge.py:385`); combos 0/4 (1 order),
1/4 (5), 2/4 (15). The aircraft body of x/4 vs x/3: slot 6 (`AreaOfEffect > StatusEffect MoveToPath`, the x/3
Downdraft) keeps its tree, slot 7 `RedeployTower` (ManuallyFired, native report), and the new slot 8 (ManuallyFired,
CooldownTime 60, `DisabledTasks [1]`):

```
0 Collectable {MoneyRange [1750, 1750], Duration 10}  > TextEffect, ChangeSubtaskEnabled {ToEnable [1], ToDisable [0]}
1 Collectable {LivesRange [50, 75], Duration 10}      > TextEffect, ChangeSubtaskEnabled {ToEnable [0], ToDisable [1]}
2 Effect
```

i.e. the Support Chinook alternates a cash crate and a lives crate by flipping the weapon's runtime disabled-task set
(`engine/tasks/special.py:280-303`, kept in `WeaponState.private["disabled_tasks"]`, read by `engine.weapons.fire`;
`fs_weapons.cpp:359` reads only the spec's `DisabledTasks` and `bridge._WPRIV_KEYS` refuses the private key). After
`ChangeSubtaskEnabled` the compile would stop at `Collectable.LivesRange` (`static.py:713-716`; `fs_collectables.cpp:231`
has the `give_lives` call site marked absent) and the bridge at `collectable children / lives`
(`bridge._col_task_reason`, line 433-434). No tower spec of the Heli fails: the x/4 *tower* compiles, so a Heli x/4
that lost its aircraft would run; the refusal is always the aircraft child (`tower NNNN` in the message is the
aircraft's id, the live loop's own ids).

**Class C: "the upgraded spec does not compile or its lifecycle is not native" (the 1-tick `action` reason,
`bridge.due_action_reason` -> `_upgrade_refused`, `bridge.py:654-673, 713-725`).** Exactly the 107 UpgradeTower steps
INTO a class-A / class-B order: Heli x/3 -> x/4 (21: the target's tower spec compiles but `life.reason` keeps
`AircraftList` because the aircraft spec fails, `_upgrade_refused` returns True on the non-empty reason), Cobra 1/x ->
2/x and x/1 -> x/2 (the first refused tier; the later Cobra steps start from an already refused tower and never reach
the precheck natively). Behaviour: in a `Match` the action tick runs on Python and the `spec` reason holds every later
tick (the allowlist note); in a strict fork the first `step` raises `NativeRequired` with this `action` reason and the
fork's verdict is `error`. No other lifecycle reason survives: `Duration` and `CanBeOverlapped` appear on no loadout
order, `AircraftList` is dropped for every Ace / Heli order whose aircraft spec compiles (91 + 70).

**Class D: tower-state follow-ups** (seen only after a Python tick on such a tower, so only in `Match` runs, never in
a strict fork): the Cobra flag keys above; `weapon private ['disabled_tasks']` after a Chinook fire (not in the
allowlist: no stream fires the ability). Both vanish with the ports.

Nothing else: no `status`, `task`, `network`, `power`, `config` or `tower_type` refusal exists for a state built from
the game's tower catalogue (`check_supported` over the 2002 planted boards returned only the 107 `spec` strings).

### 2.3 Where the refused tiers occur

* **Recorded traces** (`game_data/traces/**`, tower states reached per slot): Heli x/4 in `battles_tv/..._swamp`
  (slot 0: 0/4 bought 43 times, t3556-t8769; later 4/x only) and in the `validation/..._wattle_resorts_Sandbox` trace
  (every loadout tower at 0/0..4/2, Cobra and Heli included: the sandbox sweep). Cobra at any tier: only that sandbox
  trace. `battles_tv/..._mine` (Apprentice / Farm / Glue / Heli vs Ninja / Tack / Glue / Mortar: Heli up to 2/2),
  `battles_tv/..._park` (Boomerang / Farm / Ninja vs Dartling / Glue / Farm) and the two `btdb_2026101{6,7}` recordings
  (Apprentice / Glue; Bomb / Boomerang / Buccaneer / Super) reach no refused tier.
* **Scripted / meta loadouts**: `meta`, `bank_farmer`, `checkpoint_banker` (Chipper / Farm / Apprentice), `easy`
  (Dart / Tack / Farm), the ws7 pool `early_rush` (Dart / Tack / Ninja), `eco_rush` (Dart / Tack / Boomerang),
  `greedy_farm` (Boomerang / Farm / Chipper), `meta_v0`: none has a Heli or a Cobra. The random CI streams draw from
  the native set and do (the Cobra entries of the allowlist).
* **Human counters** (`docs/training/counters_human.json`): `camo_heli_02` (Heli 0/2) and `lead_heli_30` (3/0) are
  native; **`moab_cobra_04` (Cobra 0/4) is refused** (`BoostReducer` Bloon 10 + `PlayerDamage` + `TransferGame`).
* **The live bot's own loadout** when it replays a recording is the recording's (swamp: Ace / Farm / Heli; mine:
  Apprentice / Farm / Glue / Heli), so its own reaction candidates reach Heli x/4.

## 3. The two UpgradeTower failures and the 18 spec failures, exactly

**Swamp, fork tick 3515 (act t3549).** Decision t3478 (side 0 = the bot in the slot-0 seat): our board `HeliPilot 0/3 at
(206.0, 289.0)` (trace id 822, 0/3 since t3056) + three Monkey Farmers, cash 7,423, income 566; their board Farm 3/0,
Ninja 3/1, two farmers (all native). The only legal upgrade on either board the precheck refuses is **our Heli 822,
path 1, 0/3 -> 0/4 (Support Chinook, $7,500)**; it is a `_defence_candidates` "up:" step (`player.py:2928-2940`: one
upgrade of an existing defence tower, within `cash + fix_cash_payouts x income`), forked by the threat think due at
t3510 (`status.next_threat 3510`) as reaction `buy:up:HeliPi#822.1->04`; the fork's first due action at t3515 is that
UpgradeTower, `_upgrade_refused` is True (class C), verdict `error`, the pool raised, the act was lost. The recorded
human bought the same upgrade at t3556.

**Swamp, 18 x `spec: HeliPilot(1, 1, 1, 1) aircraft: task:ChangeSubtaskEnabled (tower NNNN)`, fork ticks 3821-7944.**
From t3556 the slot-0 human runs the Chinook farm: Heli placed, 0/1, 0/2, 0/3, 0/4 within 5-10 ticks, ability used,
sold 25-100 ticks later, again (ids 822, 834, 836, 838, 845, 849, 851, ... 966: 43 purchases of `(0, 4)`, 2,499 ticks
with one on the board, the last sold at t8769). Every think whose fork tick fell inside a window failed at its first
`step` (`check_supported` -> `_tower_reason` -> `_aircraft_reason` -> `ensure_aircraft_spec`): the thinks launched at
3821 (kill), 3902 (counter + event), 4344 (kill), 4404 (threat), 4644 (threat), 4704 (kill), 4884 (kill + threat),
5064 (kill), 5124 (threat), 5604 (threat + kill), 5844 (threat), 5964 (kill), 6084 (threat) and at 7404, 7524, 7584,
7764, 7944 (two thinks of one act surface as one error: `player._collect` keeps the first `ForkPoolError`). Thinks
between windows passed (kill@4082, 4524, 5244, 5424; threat@5364 with 28 forks).
`tower NNNN` is the belief's aircraft id (the belief re-creates towers per think: 1566, 1658, ... 3066), not the trace
id. 19 of 259 thinks (7.3 %) lost, matching the 7.4 % of ticks with a Chinook on the board; the thinks landing in the
43 windows are the ones a Chinook-farming opponent would also break, every think, if the Heli were on *their* board.

**Mine, fork tick 20681 (act t20682).** Decision t20646 (side 0): our board Glue 2/2, Apprentice 2/3, **Heli 2/2 at
(199.5, 298.2)** (trace id 946), three Farms 2/0; cash 1,294 (+ a $12,300 pending reserve), income 302; their board
Tack 3/2, Ninja 3/1, Glue 2/2 (all 91 / 91). One think was launched in the window, `threat@20640` (ready 20670), and
it is the one that failed. The only refusable upgrade on either board is **our Heli 946 on path 1 into 2/4** (2/3 at
$1,500 first, then $7,500). The generators that reach it: `counters.fix_candidates` (`counters.py:325-331`, the `up2`
label = two upgrades on one path, `up2:HeliPilot:22.1`, $9,000) wrapped as reaction `buy:up2:...` with the eco sells
it needs (three farms at trunc(3000 x 0.8) = $7,200 + cash), and the policy's later buys as the fork's cash arrives;
the think's own fork records were lost with the error, so the set key is not logged. `sell_buy` alone does not reach
it (cheapest-first from $8,494 buys Heli 3/2, Glue 2/3, Glue 2/4 and stops). The one-tick refusal is the same class C
as swamp t3515.

**Why these are a Python-side bug as much as an engine gap:** both UpgradeTower failures are forks *we* built with an
upgrade the engine told us (through `bridge._upgrade_refused`, memoised, microseconds) it cannot run. §6a removes them
without any C++.

## 4. Port plan

The semantics are the Python engine's, row by row; the exactness evidence is the same as every package since wave 1:
`tools/diff_engines.py --zoo <name> --strict --every 1 --ticks 1800` (no divergence, every tick native), the zoo added
to `tests/fast/zoos.py`, a `tests/fast/test_*_native.py` case per behaviour (digest-equal every tick, the behaviour
asserted to have happened), `tools/sweep_towers.py --towers X --write-verdicts` (`sweep_verdicts.json` moves to 91 /
91 for Heli, HeliPilotAircraft and Cobra), the existing 69 zoos unchanged (`--list-zoos`, group1 then native),
`tests/conformance` goldens untouched, `tools/diff_streams.py --preset fast` equal with the Cobra / flag entries of
`known_fallbacks.json` reported stale and removed, the r20 / r30 / dense / zoo board digests unchanged.

### 4.1 Reason class B + the shared lives path: `sim-lives-native` then `sim-heli-chinook` (C8-5)

**Branch 1, `sim-lives-native` (first, small, ~120 lines, 0.5-1 agent-day).** Everything both towers need from the
lives side, so the two tower branches stay disjoint:
* `fs_match.cpp`: `give_lives` = `match/economy.py:148-172` (nothing when `game_over`; with `limit`, the unsigned
  compare against `rules.health_limit` (150) and `n = cap - lives` (may be negative); `n >= 0x3E9 -> -2`; `lives += n`;
  `EV_LIVES_GAINED` (a new event key next to `EV_LIVES_LOST`, `fs_match.cpp:47`); the `lives` network post exactly as
  `lose_lives` does at line 393). Mirror / spectator configs are refused by `bridge.config_reason` already.
* `fs_collectables.cpp do_collect` (line 231): `if (k.lives != 0) give_lives(c, k.owner_player, lives, k.limit_health)`
  after the cash, before the collected event, as `collectables.py:398-409`; `fire_collectable` (line 350) already draws
  `lives` from `cn.lives_lo / lives_hi`; add the `lives_range_override` of `TCtx` (`fs_decl.h`, appended; the
  `PlayerDamage` branch sets it, `collectables.py:157-158` reads it before `LivesRange`).
* `static.py:713-716`: lift the `Collectable.LivesRange` refusal (`lives_lo / lives_hi` are compiled already,
  `fs_collectables.cpp:782`). `bridge._col_task_reason:433-434`: lift `gives_lives / lives` (keep `children`).
* Evidence without any new task kind: a Python-built state with a live lives crate (Chinook fired on the Python
  engine at tick T), imported and diffed strictly from T over the collection (`tools/diff_engines.py --scenario`), the
  `LimitHealth` cap (lives 140 + 50 -> 150) and the `-2` anti-cheat branch as unit tests of `give_lives` through the
  export (`tests/fast/test_collect_native.py`). ABI: the `TCtx` field is internal; the ColTask tuple is unchanged
  (`gives_lives`, `lives` are exported already) -> **no bump**.

**Branch 2, `sim-heli-chinook` (after 1, ~250 lines, 1.5 agent-days, Opus).**
* `fs.h WeaponSt`: `bool has_disabled; std::vector<int> disabled_tasks` (runtime; mirrors `ws.private["disabled_tasks"]`).
  `fs_io.cpp`: the WeaponSt tuple import / export carries the private key `disabled_tasks` after `sprite_rot` (row
  B-176 order; the *spec's* `DisabledTasks` is already read at line 752, the runtime set is new) -> **ABI bump** (pack
  change). `bridge._WPRIV_KEYS` (`static.NATIVE_WEAPON_PRIVATE`) admits the key.
* `fs_weapons.cpp fire` (line 359-366) and `fire_from_bloon` (414-419): the runtime set when present, else the spec's
  `DisabledTasks` (`engine.weapons.disabled_root_tasks`, row B-45 / B-135).
* `fs_tasks.h TaskType3` += `TT_CHANGE_SUBTASK` (next free code after 45; `NodeExt3` += `to_enable`, `to_disable`
  vectors); `fs_tasks.cpp run_task` case: on the firing tower's firing slot (`TCtx.tower_id`, `weapon_slot`; the
  aircraft is the tower here), `cur = disabled_root_tasks(ws, spec slot)`, discard `ToEnable`, add `ToDisable`, store
  sorted (`special.py:287-303`). `static.py`: `_c_change_subtask` in `NODE_COMPILERS`, drop the `WAVE2_TASK_TYPES`
  entry. The task is only ever fired by the ManuallyFired slot 8 (UseAbility on the parent Heli, routed to the aircraft
  slot as RedeployTower is).
* Note the `c10-tasks` layout (its PERFORMANCE.md §10.21): `Task::l` / `Task::c` are `Box<T>` now; this node creates no
  live task, the crates are ColTasks built by `fire_collectable` (which calls `make()`), so nothing to add there.
* Evidence: zoo `heli_chinook` (`HeliPilot@0/4`, `@2/4`, `@1/4` on both fields, prelude `abilities`, round 25, park,
  1800 ticks every tick, with the players' lives set to 100 instead of the zoo default 10**6 so the lives crate's
  50-75 and the `LimitHealth` cap at 150 are both exercised; the cash crate pays 1,750 x the collect multiplier),
  `test_aircraft_native.py` cases: the
  alternation (first fire cash, second lives, `disabled_tasks` flipping `[1] -> [0] -> [1]` in the export), a sale with
  a crate pending, a Heli x/4 placed through PlaceTower and upgraded through UpgradeTower inside the run (the class C
  refusal gone: `_upgrade_refused` False because `_attach_aircraft` now drops `AircraftList`), the Heli sweep 91 / 91
  (`tools/sweep_towers.py --towers HeliPilot`). The swamp replay's 19 errors must become 0 (`bloonsim.live` replay of
  the swamp recording, `--fast`; one run, that is the smoke run of AGENT_RULES §1).

### 4.2 Reason class A: `sim-cobra` (C8-6; after branch 1; merges after branch 2; ~450 lines, 2.5 agent-days, Opus)

Reference `engine/tasks/special.py:368-467` and the three player-level couplings:
* **`BloonAdjustment`** (`special.py:368-377`): `flags["bloon_adjustment"] += 1` on the firing tower; the opponent's
  natural spawns read `adjustment_count` = the sum over the *other* field's towers (`spawning.py:290-295`) and run
  `apply_bloon_adjustments(counter, count, seed, bloon, camo, regrow)` (`spawning.py:304-326`: `m = counter % 5`, per
  `k < count` with `m == ((5 - k) & 0xFFFFFFFF) % 5` a MINSTD stream seeded `(counter + round_seed) & 0xFFFFFFFF`,
  `k // 5 + 1` draws, `state % 3` -> camo / regen (not Red) / rank-up table `RANK_UP`). C++: `fs_round.cpp tick_wave`
  line 36-42 (the comment at line 40 marks the spot; `spawn_counter` is already stepped there), `minstd_seeded` /
  `minstd_next` exist (`fs.h:91-93`), `round_seed` is in `State` (`fs.h:971`), the rank-up table interned. Removal:
  `remove_tower` drops the flag with the tower (the sum is recomputed per spawn, nothing to undo).
* **`BoostReducer`** (`special.py:380-401`): Tower / Bloon -> `flags["boost_reducer"][category] = f32(Amount)`;
  BloonRound -> `flags["bloon_round_reducer"] = True` and `players[owner].send_unlock_reducers += 1` (the decrement on
  removal is native already: `fs_subtowers.cpp:82`). C++: `fs_match.cpp cooldown_of` (line 423-429, `red` fixed at 0)
  gets the reducer sum that `fs_obs.cpp power_cooldown` (line 153-169) already computes from the flags; the `send
  unlock` round already subtracts `send_unlock_reducers` (`fs_match.cpp:540`, `fs_obs.cpp:337`).
* **`PlayerDamage`** (`special.py:417-467`): `a = player_damage_amount(seen, Amount, MinHealth)` with the unsigned
  compares (403-414), `seen` = `players[owner].synced_opponent_lives` (None -> the opponent's `lives`); `a > 0`: child 0
  with `lives_range_override = (a, a)` (the lives crate for *us*: `MinHealth` guards the victim) and, default
  `UnknownsConfig.player_damage_victim_timing = "network"`, `network.post(owner, "player_damage", {amount, min_health})`
  whose handler applies `lose_lives(victim, player_damage_amount(victim.lives, ...))` on arrival (`_apply_player_damage`,
  the registered handler at 462-467); else child 1 (the cash crate). C++: `Player.synced_opponent_lives` (not in `fs.h`
  yet: an optional i64 -> pack change), a `player_damage` `NetMsg` kind + handler in `fs_match.cpp` (next to
  `bloon_boost_arrival`, line 251; `bridge._NET_KINDS` admits it), `lose_lives` exists (line 379). `can_send_bloons`
  is True in Assault, so the `idx = 0` shortcut is dead code here but ported for the rules.
* **`TransferGame`** (x/4 ability): `binary_only` -> a report node (reuse the report path `RedeployTower` takes,
  `fs_aircraft.cpp` code 61 `TT_AIR_REPORT`, or a sibling `TT_REPORT` in `fs_tasks.h`); its `AreaOfEffect` parent and
  `Effect` children compile already.
* Flags: `static.NATIVE_TOWER_FLAGS` += `bloon_adjustment` (int), `boost_reducer` (dict str -> float),
  `bloon_round_reducer` (bool); `fs_io.cpp` tower flags import / export keep them typed (the obs builder already
  reads `boost_reducer` as a dict) -> **ABI bump** (with `synced_opponent_lives` and the new NetMsg kind: one bump).
* Evidence: zoo `cobra` (both fields, `CobraMonkey@3/2`, `@2/4`, `@4/1` + fillers, round 25, park, 1800 ticks every tick:
  the opponent's natural spawns rank up / camo / regrow on the adjusted counters, the Tower Boost cooldown shortened by
  5 + 5, the Bloon Boost by 10, `send_unlock_reducers` 1 with a 4/x and 0 after its sale, the x/2's lives crate every
  15 s and the `player_damage` message landing a tick later, the x/4 ability's report), `tests/fast/test_tasks_native.py`
  cases per coupling, the Cobra sweep 5 -> 91 / 91, `known_fallbacks.json` loses its three spec entries and three
  flag entries (`--update-allowlist`), the random the_rift seed-5 stream stays equal. The sandbox validation trace
  `wattle_resorts_Sandbox` holds every Cobra tier for a trace-vs-sim check (`bloonsim.trace.diff`) if the conformance
  owner wants a real-trace row.
* **Tests that use the Cobra as "the refused example" must be rewired in this branch** (there is no refused loadout
  tier left after it): `tests/fast/test_native_gating.py` (lines 115-120, 135-148, 160-187, 254-259, 290-294, 327-334),
  `test_full_tick.py:103-108, 589`, `test_pool.py:101-109` (already uses the `BLOONSIM_NATIVE_TOWERS` override: the
  pattern to keep), `test_powers_native.py:313-335` (the Mega Boost refusal pass), `test_sweep_native.py:86-103`
  (the refused-upgrade precheck case), `test_scan_cache.py:32` `NOT_NATIVE`, `test_grid_incremental.py:104`
  (`group1` is native then), `test_status_native.py:255`; the synthetic refusal is the env override or a monkeypatched
  `SpecUnsupported` in `static.ensure_spec`.

### 4.3 Branch split, ownership, order

| branch | files (C++ `bloonsim/cpp/full/*`) | Python | est. | ABI | after |
|---|---|---|---|---|---|
| `sim-lives-native` **[x] landed 2026-10-22** (PERFORMANCE.md §9.15) | `fs_match.cpp` (give_lives, EV_LIVES_GAINED), `fs_collectables.cpp` (do_collect), `fs_decl.h` (TCtx override) | `static.py` `_c_collectable`, `bridge._col_task_reason`, `tests/fast/test_collect_native.py` | 0.5-1 d | 17 | main |
| `sim-heli-chinook` **[x] 2026-10-23, PERFORMANCE.md §9.16 (Heli and HeliPilotAircraft 91 / 91, ABI 19 after the cobra merge)** | `fs.h` (WeaponSt), `fs_io.cpp` (weapon tuple), `fs_weapons.cpp` (fire, fire_from_bloon), `fs_tasks.h` / `fs_tasks.cpp` (node + run case) | `static.py` node compiler + `NATIVE_WEAPON_PRIVATE`, `bridge.py` `_WPRIV_KEYS`, `zoos.py` `heli_chinook`, `test_aircraft_native.py`, `sweep_verdicts.json`, `tests/decision/test_native_guard.py` (synthetic refusal), PERFORMANCE.md §9.16 | 1.5 d | 18 | lives |
| `sim-cobra` **[x] 2026-10-22, PERFORMANCE.md §9.17 (Cobra 91 / 91, ABI 18 before the heli merge)** | `fs_tasks.h` / `fs_tasks.cpp` (3 nodes + report), `fs_round.cpp` (tick_wave), `fs_match.cpp` (cooldown_of, player_damage handler), `fs_io.cpp` (flags, Player field, NetMsg kind), `fs.h` (Player) | `static.py` 3 compilers, `bridge.py` flags / `_NET_KINDS`, `zoos.py` `cobra`, `test_tasks_native.py`, the test rewiring of §4.2, `known_fallbacks.json`, `sweep_verdicts.json`, PERFORMANCE.md §9.17 | 2.5 d | 19 | heli |
| `dec-native-guard` (§6a) **[x] landed 2026-10-22** | none | `reactions.py`, `counters.py`, `bridge.py` (one public helper), `tests/decision` | 0.5 d | - | main (disjoint from `c10-forks` part 2) |

**`sim-heli-chinook`, what was still open** (PERFORMANCE.md §9.16): the Chinook's crates and `ChangeSubtaskEnabled`
ran natively and exactly, but no action fired the Chinook in either engine (`UseAbility` on the Heli was
`NO_ABILITY`, an aircraft id `NO_SUCH_TOWER`). **[x] Closed by `sim-chinook-ability` (2026-10-23,
`docs/simulator/CHINOOK_ABILITY_2026-10-23.md`).** `UseAbility(parent, slot)` on a tower without abilities fires
its live aircraft's ability in both engines (the aircraft route; Ace Ground Zero too; the Redeploy slot 7 is left
out, as the client's event-25 handler does). Zoo `chinook_ability` is strict-exact over 1800 ticks. The swamp
human's 43 Chinook uses are derived from their crates and all accepted, each crate in its recorded frame, each
paying the recorded 3,500. The observation and the reaction catalogue list the aircraft's ability on the parent.
Still open: the Redeploy (`TowerCommand("redeploy")`, RedeployTower `binary_only`), and crate positions on v3 traces
(no aircraft position recorded).

**`dec-native-guard`, what landed** (DESIGN.md "Refused native specs"): `bridge.upgrade_native(gd, type, seq, path)`
and the candidate filter (`reactions.sell_buy_actions`, the catalogue's `buy:` reactions via
`reactions.upgrades_native`, `counters.fix_candidates` / `resolve_fix` / `_sell_up`, `player._defence_candidates`);
the think-level `unsupported` outcome (§5 (B): one `check_supported` plus a pending-upgrade walk on the belief before
prep, in `_vuln_think`, `_kill_step` and the anytime loop's prep; no fork, no budget, previous verdict kept, one order
line per distinct reason, `report()["thinks"]["unsupported"]`); and §6b's soft think error (`thinks.soft_native_error`
in `_collect` and the inline `act` handler; every other pool error stays hard). Not done here: the kill finder's
defender model (`killfinder._upgrades_dearest_first`, `c10-forks`' file) can still upgrade an opponent Heli into x/4
inside a kill fork; that think is now a soft error, not a lost act. Swamp replay (`bloonsim.live.loop replay ...swamp...
--fast --workers 2 --think-mode deferred --max-ticks 9000`, lockstep; every one of the 19 errors of §3 lies before
t8000): **errors 0** (was 19 on the W1 real-time run), 56 thinks finished, **23 thinks `unsupported`** (threat 10,
kill 11, event 1, counter 1; one reason: `spec: HeliPilot(1, 1, 1, 1) aircraft: task:ChangeSubtaskEnabled`), 0 soft
errors (the t3515 UpgradeTower is no longer generated).

Overlaps to know: `sim-heli-chinook` and `sim-cobra` both append to `fs_tasks.h TaskType3`, the `fs_tasks.cpp run_task`
switch, `static.NODE_COMPILERS` and `static.WAVE2_TASK_TYPES`, and both bump the ABI, so they merge in that order and
`sim-cobra` rebases once (append-only conflicts). `c10-tasks` (in flight, `wt/c10-tasks`) changed `fs_tasks.cpp` /
`fs.h` `Task` to boxed `l` / `c` members (its §10.21): neither port builds a `LiveTask`, but any reader a port adds that
can meet any kind must test the box; both ports start from main after `c10-tasks` merges (or merge it in first).
`c10-forks` part 2 is editing `bloonsim/decision/{config,declog,forkpool,killfinder,player,queries,vulnfinder}.py` and
`bloonsim/match/forks.py`: none of the four branches above touches those; the soft-error change of §6b lives in
`player.py` and therefore belongs to `c10-forks` part 2 or to a branch after it.

## 5. Live mitigation: Python fallback inside the pool, or `unresolved`?

**Numbers.** Native engine on this machine: meta r20 boards 140-150k ticks/s, r30 55-60k (PERFORMANCE.md §10.21,
plain builds), a fork of 4,200-5,500 ticks = 21-28 ms at 92-93 % `Sim.step` (`C10_PLAN` §0 / §1.4). Python reference
engine on the same boards: 575 ticks/s at r20, 302 at r30 (`step py`, §10.3), i.e. **180-250x slower**, not the 50-100x
of the question (the floor; r5 boards are ~100x). A fork with a refused tower on either field runs *every* tick on
Python (the tower stays), so one 5,000-tick fork is 8-17 s. The swamp log: a think consumes 12-34 forks and 64k-111k
ticks (`think_run_ms` p50 996 ms, p95 1,920 ms on the 8-worker pool); on Python that is 110-370 s of engine time, 15-45
s of wall on 8 workers, against the live runner's late-stop of 30 ticks (0.5 s) after `ready_tick` (`live/thinker.py`)
and the 6-tick decision period. A Python fork therefore never contributes a verdict in time and occupies a worker for
the whole think (the pool's other thinks queue behind it). Even in a non-real-time replay (`--fast`, lockstep) it turns
a 9-minute replay into hours.

**Options.**
* (A) Python fallback in the pool (`Rollout(require_native=False)` for the fork): a verdict minutes late, exact. Rejected
  for live play by the numbers above; acceptable only for offline label runs that may wait (and even there the training
  gate `fast.training_check(upgrades=True)` refuses the loadout up front by design).
* (B) `unresolved`: the finders' per-fork `unresolved` means "the horizon ran out", with an escalated re-run at twice the
  horizon when the budget allows (`DESIGN.md` "Fork horizon and the unresolved verdict"; `forkpool._follow`). A
  refused-spec fork is not that: re-running it is pointless and it must not spend budget. The right shape is a
  **think-level `unsupported` outcome with the reason**, decided before any fork: the forker constructor (or
  `thinks.py` at prep) runs `bridge.check_supported(base.state)` once (< 1 ms: it walks the towers and tasks of the
  belief) and, on a `spec` / `action` reason, returns the think result with status `unsupported`, no forks, no budget;
  the player keeps the previous verdict (threat: the last report's `safe`, `armed` set; kill: no send), logs one line
  per window, and the pool stays strict for everything else (a `NativeRequired` *inside* a fork keeps meaning a bug and
  keeps raising). That is what "fast, no verdict" should mean: the act is not lost (today `player._collect` re-raises
  the first `ForkPoolError` and `loop.py:108` records "the decision is lost; the loop goes on"), only this think is.
* (C) Substitute the refused tower by its highest native tier inside the fork (Heli x/4 -> x/3; Cobra 2/x -> 1/x) and
  mark the record `approx`. For a threat think it under-counts our defence (safe side); for a kill think it under-counts
  the opponent's (unsafe side: a kill verdict against a Chinook board would send into a 0/4 whose Downdraft is the same
  but whose lives crates heal); for the Cobra nothing is faithful (spawn rank-ups, cooldowns, lives are player-level).
  Not recommended; if ever used, kill thinks must treat `approx` as `held`.

**Recommendation.** (B) as the live rule, with two Python-only guards now and the ports as the fix:
* **6a `dec-native-guard` (now, disjoint from `c10-forks`)**: expose `bridge.upgrade_native(gd, type_name, seq, path)`
  (= `not _upgrade_refused(...)`, memoised through `ensure_spec`) and filter our own upgrade generators with it:
  `reactions.sell_buy_actions` (the cheapest-first loop, `reactions.py:140-147`), `counters.fix_candidates` `up` / `up2`
  (`counters.py:325-331`) and `_legal_steps`, `player._defence_candidates` step 2 (`player.py:2929-2940`; this one is
  `c10-forks`'s file: do it there or after), and the kill finder's defender model (`_cheapest_upgrade`,
  `_upgrades_dearest_first`, `killfinder.py:781-840`; same owner). Effect: no fork we build ever carries a refused
  UpgradeTower (swamp t3515, mine t20681 gone), at zero latency; a unit test plants a Heli x/3 and asserts the x/4
  candidate is absent while a Heli x/2 keeps its x/3. The planner / exploiter loadouts never contained these towers,
  so no verdict of record changes.
* **6b soft think error (in `c10-forks` part 2, 5-10 lines)**: in `player._collect` / `_think_error`, a `ForkPoolError`
  of kind `native` whose message carries a `spec:` or `action: UpgradeTower` reason is logged and dropped (the think
  has no verdict; flags reset as `_think_error` does) instead of being re-raised as `hard`; every other kind
  (`crash`, `extension`, `recipe`, `error`, a `tower_state` / `task` native reason) stays hard. This alone turns the 19
  lost acts into 19 lost thinks with the previous verdicts kept. The full (B) shape (`unsupported` status before any
  fork, one `check_supported` per think) follows in the same owner's next pass.
* **The ports (§4)**: the only exact answer, and the human meta needs them: the swamp opponent's loadout (Ace / Farm /
  Heli, Chinook-farmed from round 4) is a rank-5 human line, and Cobra 0/4 is a listed human MOAB counter.

## Appendix A. Commands

```
python3 -I tools/venv_run.py wt/sim-native-gaps tools/build_core.py --only full      # once (ABI 17)
python3 -I tools/venv_run.py wt/sim-native-gaps <scratchpad>/ng_enum.py              # 2002 planted boards, 1 s
python3 -I tools/venv_run.py wt/sim-native-gaps <scratchpad>/ng_trace.py             # traces: tiers reached, ids
python3 -I tools/venv_run.py wt/sim-native-gaps <scratchpad>/ng_tasks.py             # the weapon trees of §2.2
python3 -I <scratchpad>/ng_logs.py w3_lat_mine.jsonl w3_lat_swamp.jsonl ...          # the 20 error acts
python3 -I <scratchpad>/ng_thinks.py w3_lat_swamp.jsonl 3556 8000                    # thinks per window
```

## Appendix B. The 107 refused orders (purchase-order strings, `0` = path 1 tier, `1` = path 2 tier)

* HeliPilot (21, `aircraft: task:ChangeSubtaskEnabled`): `1111`; `11110 11101 11011 10111 01111`; `111100 111010
  111001 110110 110101 110011 101110 101101 101011 100111 011110 011101 011011 010111 001111`.
* CobraMonkey `task:BloonAdjustment` (4): `00`; `100 010 001`.
* CobraMonkey `task:PlayerDamage` (10): `11`; `110 101 011`; `1100 1010 1001 0110 0101 0011`.
* CobraMonkey `task:BoostReducer` (72): every other order of 3/0, 3/1, 3/2, 4/0, 4/1, 4/2, 0/3, 1/3, 2/3, 0/4, 1/4, 2/4
  (the 72 orders with three or more tiers on one path).
